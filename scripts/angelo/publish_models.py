#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mirrors the motion models Angelo downloads into the ``angelo-downloads`` bucket (doc/angelo/ai_motion.rst, "The
mirror"). Exact upstream files only, at the revisions ``motion_models.MODELS`` pins, under
``models/<model id>/<revision[:12]>/<upstream path>`` (served at https://downloads.angelo.studio/models/...).

    # Fetch and check every file into a staging folder (no credentials but the gated repositories' token):
    scripts/angelo/publish_models.sh --stage DIR [--model ID ...]

    # Upload what was staged, then download every object again over the public domain and compare:
    scripts/angelo/publish_models.sh --stage DIR --upload [--model ID ...]

Every file is checked against upstream's own record before it is staged: the digest pinned in ``motion_models``, or,
where none is pinned yet (a gated repository pinned when its mirror copy is made), the SHA-256 Hugging Face keeps for
an LFS file or the git blob SHA-1 for a small one; the pins it found are printed for ``motion_models``. Each folder
gets ``LICENSE`` (the licence's full text: the upstream file, or ``model_licences/``), ``NOTICE`` where the licence
asks for one, and ``SHA256SUMS`` (every other object in the folder). A folder without its LICENSE, or without the
NOTICE its licence requires, is refused before anything is sent.

Staging keeps ``FLOOR_GB`` free on its disk, checked before each file. Uploads use ``If-None-Match: *``; an object
already there is accepted only when its stored ``x-amz-meta-sha256`` is the file's (a cut-off run resumes), any other
is refused and never overwritten. Credentials come from the environment only (``publish_models.sh`` reads
``R2_ACCOUNT_ID``, ``R2_DOWNLOADS_ACCESS_KEY_ID``, ``R2_DOWNLOADS_SECRET_ACCESS_KEY`` and ``HF_READ_TOKEN`` from the
Keychain); nothing here prints, logs or stores one. Standard library only.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import r2_client  # noqa: E402
import release_downloads as layout  # noqa: E402

FLOOR_GB = 30.0
PREFIX = "models"
BLOCK = 1 << 20
LICENCE_FILES = {
    "nvidia-open-model-agreement": "nvidia-open-model-agreement.txt",
    "mit": "mit-llm2vec.txt",
    "apache-2.0": "apache-2.0.txt",
}
UPSTREAM_LICENCE = {"nvidia-open-model-license": "LICENSE", "llama3": "LICENSE"}   # The repository's own file.
GATED = {"meta-llama/Meta-Llama-3-8B-Instruct"}
TEXT_TYPES = {".json": "application/json", ".md": "text/markdown; charset=utf-8", ".txt": "text/plain; charset=utf-8",
              ".yaml": "text/plain; charset=utf-8"}


class PublishError(Exception):
    pass


def catalogue():
    path = HERE.parent / "addons_core" / "angelo_agent" / "motion_models.py"
    spec = importlib.util.spec_from_file_location("motion_models", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["motion_models"] = module   # dataclasses resolve the module by name.
    spec.loader.exec_module(module)
    return module


class _SameHostAuth(urllib.request.HTTPRedirectHandler):
    """Redirects that keep the Hugging Face token only on the host it was sent to (as huggingface_hub does): a gated
    file redirects to a signed CDN address, which must never receive it (2.2.0 break-it NIT9)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            new.remove_header("Authorization")
        return new


_opener = urllib.request.build_opener(_SameHostAuth)


def _open(request, timeout):
    return _opener.open(request, timeout=timeout)


def _request(url, token=None):
    headers = {"User-Agent": "angelo-publish-models/1"}
    if token:
        headers["Authorization"] = "Bearer " + token
    return urllib.request.Request(url, headers=headers)


LFS_POINTER = b"version https://git-lfs.github.com/spec/"


def upstream_urls(model, file):
    """Where upstream serves the file, in order: GitHub serves a regular file raw and an LFS file from its media
    host (the raw address then holds the pointer, which ``fetch`` recognizes and moves past)."""
    if model.kind == "github":
        where = (model.repo, model.revision, model.root, file.path)
        return ["https://raw.githubusercontent.com/%s/%s/%s/%s" % where,
                "https://media.githubusercontent.com/media/%s/%s/%s/%s" % where]
    if model.kind == "gcs":
        prefix = (model.root.strip("/") + "/") if getattr(model, "root", "") else ""
        return ["https://storage.googleapis.com/%s/%s%s" % (model.repo, prefix, file.path)]
    return ["https://huggingface.co/%s/resolve/%s/%s" % (model.repo, model.revision, file.path)]


def upstream_records(model, token):
    """{path: (size, kind, digest)} from Hugging Face's tree at the revision: ("sha256", oid) for LFS files,
    ("git-sha1", blob oid) for the rest. Empty for GitHub/GCS models (their digests are pinned)."""
    if model.kind in ("github", "gcs"):
        return {}
    url = "https://huggingface.co/api/models/%s/tree/%s?recursive=true" % (model.repo, model.revision)
    try:
        with _open(_request(url, token if model.repo in GATED else None), timeout=60) as answer:
            entries = json.load(answer)
    except (OSError, ValueError) as error:
        raise PublishError("could not list %s at %s (%s)" % (model.repo, model.revision[:12],
                                                            type(error).__name__)) from None
    out = {}
    for entry in entries:
        if entry.get("type") != "file":
            continue
        lfs = entry.get("lfs")
        out[entry["path"]] = (lfs["size"], "sha256", lfs["oid"]) if lfs else (entry["size"], "git-sha1", entry["oid"])
    return out


def _free_gb(folder):
    return shutil.disk_usage(folder).free / 1e9


def fetch(model, file, record, target, token):
    """Download one upstream file to ``target`` and check it; returns (size, sha256)."""
    expected_size = file.size if file.size is not None else (record[0] if record else None)
    if expected_size is None:
        raise PublishError("%s/%s: no pinned size and no upstream record" % (model.id, file.path))
    if _free_gb(target.parent) - expected_size / 1e9 < FLOOR_GB:
        raise PublishError("staging %s/%s would leave less than %g GB free: stopped" % (model.id, file.path, FLOOR_GB))
    if target.exists() and target.stat().st_size == expected_size:
        digest = _sha256(target)
        if file.sha256 is None or digest == file.sha256:
            return expected_size, digest
    part = target.with_name(target.name + ".part")
    for url in upstream_urls(model, file):
        sha256, sha1 = hashlib.sha256(), hashlib.sha1()
        sha1.update(b"blob %d\0" % expected_size)
        size, head = 0, b""
        try:
            with _open(_request(url, token if model.repo in GATED else None),
                                       timeout=120) as answer, open(part, "wb") as out:
                while True:
                    block = answer.read(BLOCK)
                    if not block:
                        break
                    if not head:
                        head = block[:len(LFS_POINTER)]
                    size += len(block)
                    if size > expected_size:
                        raise PublishError("%s/%s: larger than %d bytes" % (model.id, file.path, expected_size))
                    sha256.update(block)
                    sha1.update(block)
                    out.write(block)
        except urllib.error.HTTPError as error:
            part.unlink(missing_ok=True)
            raise PublishError("%s/%s: upstream answered HTTP %d" % (model.id, file.path, error.code)) from None
        except OSError as error:
            part.unlink(missing_ok=True)
            raise PublishError("%s/%s: download failed (%s)" % (model.id, file.path, type(error).__name__)) from None
        if not (head == LFS_POINTER and size != expected_size):
            break   # The file itself (an LFS pointer only moves on to the media host).
    digest = sha256.hexdigest()
    problems = []
    if size != expected_size:
        problems.append("size %d, expected %d" % (size, expected_size))
    if file.sha256 is not None and digest != file.sha256:
        problems.append("sha256 is not the pinned one")
    if file.sha256 is None:
        if record is None:
            problems.append("no upstream record to check it against")
        elif record[1] == "sha256" and digest != record[2]:
            problems.append("sha256 is not upstream's LFS digest")
        elif record[1] == "git-sha1" and sha1.hexdigest() != record[2]:
            problems.append("git blob digest is not upstream's")
    if problems:
        part.unlink(missing_ok=True)
        raise PublishError("%s/%s: %s" % (model.id, file.path, "; ".join(problems)))
    os.replace(part, target)
    return size, digest


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()


def folder_extras(models, model):
    """(name, bytes) of the LICENSE and NOTICE files this folder adds; LICENSE from the upstream file when the repo
    has one (staged with the model's files), else from ``model_licences``."""
    licence = models.LICENCES[model.licence]
    extras = []
    if model.licence in LICENCE_FILES:
        extras.append(("LICENSE", (HERE / "model_licences" / LICENCE_FILES[model.licence]).read_bytes()))
    if licence.notice:
        lines = [licence.notice]
        if licence.attribution:
            lines.append(licence.attribution)
        lines += ["", "%s: %s" % (licence.title, licence.url),
                  "Mirrored unchanged by Angelo from %s at %s." % (model.repo, model.revision)]
        extras.append(("NOTICE", ("\n".join(lines) + "\n").encode()))
    return extras


def stage(models, ids, root, token):
    """Fetch and check every file of ``ids`` into ``root``; returns {model id: {name: (size, sha256)}}."""
    staged = {}
    for model_id in ids:
        model = models.MODELS[model_id]
        if model.repo in GATED and not token:
            raise PublishError("%s is gated: HF_READ_TOKEN is not set (publish_models.sh reads it from the Keychain)"
                               % model.repo)
        records = upstream_records(model, token)
        folder = root / model.id / model.revision[:12]
        folder.mkdir(parents=True, exist_ok=True)
        extras = dict(folder_extras(models, model))
        pinned_by_path = {f.path: f for f in model.files}
        files = {}
        for file in model.files:
            if file.path in extras:
                continue   # Mirror-supplied LICENSE/NOTICE written & verified against pin below.
            target = folder.joinpath(*file.path.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            size, digest = fetch(model, file, records.get(file.path), target, token)
            files[file.path] = (size, digest)
            print("staged %s/%s (%.1f MB)%s" % (model.id, file.path, size / 1e6,
                                                 "" if file.sha256 else "  pin: %d %s" % (size, digest)),
                  file=sys.stderr)
        for name, data in extras.items():
            digest = hashlib.sha256(data).hexdigest()
            pin = pinned_by_path.get(name)
            if pin is not None:
                if pin.size is not None and len(data) != pin.size:
                    raise PublishError("%s/%s: local licence size %d != pinned %d" % (model.id, name, len(data), pin.size))
                if pin.sha256 is not None and digest != pin.sha256:
                    raise PublishError("%s/%s: local licence sha256 != pinned" % (model.id, name))
            (folder / name).write_bytes(data)
            files[name] = (len(data), digest)
        licence = models.LICENCES[model.licence]
        if "LICENSE" not in files or (licence.notice and "NOTICE" not in files):
            raise PublishError("%s: a mirror folder needs LICENSE%s" % (model.id, " and NOTICE" if licence.notice
                                                                       else ""))
        sums = layout.sums_text({name: digest for name, (_, digest) in files.items()}).encode()
        (folder / "SHA256SUMS").write_bytes(sums)
        files["SHA256SUMS"] = (len(sums), hashlib.sha256(sums).hexdigest())
        staged[model.id] = files
    return staged


def content_type(name):
    if name in ("LICENSE", "NOTICE", "SHA256SUMS"):
        return "text/plain; charset=utf-8"
    return TEXT_TYPES.get(Path(name).suffix, "application/octet-stream")


def key_of(model, name):
    return "%s/%s/%s/%s" % (PREFIX, model.id, model.revision[:12], name)


def upload(models, staged, root, bucket):
    """Every staged object, SHA256SUMS last per folder; returns [(key, size, sha256)]."""
    sent = []
    for model_id, files in staged.items():
        model = models.MODELS[model_id]
        folder = root / model.id / model.revision[:12]
        order = sorted(n for n in files if n != "SHA256SUMS") + ["SHA256SUMS"]
        for name in order:
            size, digest = files[name]
            key = key_of(model, name)
            status, headers = bucket.head(key)
            if status == 200:
                if headers.get("x-amz-meta-sha256") == digest and int(headers.get("content-length", -1)) == size:
                    print("present %s" % key, file=sys.stderr)
                    sent.append((key, size, digest))
                    continue
                raise PublishError("%s exists with other content: never overwritten" % key)
            if status != 404:
                raise PublishError("HEAD %s answered %d" % (key, status))
            object_headers = {"Content-Type": content_type(name), "Cache-Control": layout.CACHE_CONTROL,
                              "Content-Disposition": layout.CONTENT_DISPOSITION, "x-amz-meta-sha256": digest,
                              "If-None-Match": "*"}
            print("uploading %s (%.1f MB)" % (key, size / 1e6), file=sys.stderr)
            answer = bucket.put_file(key, folder.joinpath(*name.split("/")), size, digest, object_headers)
            if answer == 412:
                raise PublishError("%s appeared while publishing (HTTP 412): not overwritten" % key)
            if answer != 200:
                raise PublishError("PUT %s answered %d" % (key, answer))
            sent.append((key, size, digest))
    return sent


def verify_public(sent):
    """Download every object over the public domain and compare size and SHA-256."""
    bad = []
    for key, size, digest in sent:
        url = "https://%s/%s" % (layout.HOST, key)
        got, have = hashlib.sha256(), 0
        try:
            with urllib.request.urlopen(_request(url), timeout=120) as answer:
                for block in iter(lambda: answer.read(BLOCK), b""):
                    got.update(block)
                    have += len(block)
        except OSError as error:
            bad.append("%s (%s)" % (key, type(error).__name__))
            continue
        if have != size or got.hexdigest() != digest:
            bad.append(key)
    if bad:
        raise PublishError("public copies that don't match: " + ", ".join(bad))


def check_mirror(models, ids):
    """HEAD-check every expected object on https://downloads.angelo.studio/models for ``ids``."""
    present, missing = [], []
    for model_id in ids:
        model = models.MODELS[model_id]
        licence = models.LICENCES[model.licence]
        expected = [f.path for f in model.files]
        if "LICENSE" not in expected:
            expected.append("LICENSE")
        if licence.notice and "NOTICE" not in expected:
            expected.append("NOTICE")
        expected.append("SHA256SUMS")
        expected_sizes = {f.path: f.size for f in model.files if f.size is not None}
        for name in expected:
            key = key_of(model, name)
            url = "https://%s/%s" % (layout.HOST, key)
            req = _request(url)
            req.method = "HEAD"
            try:
                with urllib.request.urlopen(req, timeout=30) as answer:
                    clen = answer.headers.get("Content-Length")
                    want = expected_sizes.get(name)
                    if want is not None and clen is not None and int(clen) != want:
                        missing.append({"key": key, "reason": "size %s != %d" % (clen, want)})
                    else:
                        present.append({"key": key, "status": int(getattr(answer, "status", 200))})
            except urllib.error.HTTPError as error:
                missing.append({"key": key, "status": int(error.code)})
            except OSError as error:
                missing.append({"key": key, "reason": type(error).__name__})
    return {"ok": not missing, "host": layout.HOST, "present": present, "missing": missing}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--stage", type=Path)
    parser.add_argument("--model", action="append", help="model id (default: every model in the catalogue)")
    parser.add_argument("--upload", action="store_true")
    parser.add_argument("--check-mirror", action="store_true",
                        help="HEAD-check published objects on downloads.angelo.studio without staging")
    args = parser.parse_args(argv)
    models = catalogue()
    ids = args.model or list(models.MODELS)
    unknown = [i for i in ids if i not in models.MODELS]
    if unknown:
        parser.error("unknown model: " + ", ".join(unknown))
    if args.check_mirror:
        report = check_mirror(models, ids)
        print(json.dumps(report, indent=1))
        return 0 if report["ok"] else 1
    if args.stage is None:
        parser.error("--stage is required unless --check-mirror is given")
    args.stage.mkdir(parents=True, exist_ok=True)
    token = os.environ.get("HF_READ_TOKEN", "").strip() or None
    try:
        staged = stage(models, ids, args.stage, token)
        result = {"staged": {m: {n: list(v) for n, v in f.items()} for m, f in staged.items()}}
        if args.upload:
            from publish_installers import credentials_from
            account, credentials = credentials_from(os.environ)
            bucket = r2_client.Bucket("https://%s.r2.cloudflarestorage.com" % account, layout.BUCKET, credentials,
                                      context=r2_client.tls_context())
            sent = upload(models, staged, args.stage, bucket)
            verify_public(sent)
            result["published"] = [{"key": k, "size": s, "sha256": d} for k, s, d in sent]
    except (PublishError, r2_client.R2Error) as error:
        print("publish_models: %s" % error, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
