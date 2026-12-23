#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Publishes the optional Human Base Meshes into the ``angelo-downloads`` bucket.

Every optional asset in ``scripts/addons_core/angelo_agent/human_base_meshes.json``
(the high-Multires assets of Blender's CC0 Human Base Meshes bundle) is served
immutably from::

    https://downloads.angelo.studio/base-meshes/v<version>/<file>.blend
    https://downloads.angelo.studio/base-meshes/v<version>/LICENSE.txt
    https://downloads.angelo.studio/base-meshes/v<version>/SHA256SUMS

First generate the staged folder from Blender's official zip::

    Blender -b --factory-startup --disable-autoexec \\
        --python tests/python/angelo_agent/make_human_base_meshes.py \\
        -- human-base-meshes-bundle-v1.4.1.zip --optional-out DIR --optional-only

Then check what was staged (no credentials)::

    scripts/angelo/publish_base_meshes.sh --stage DIR

And upload to Cloudflare R2 + verify every object over the public domain::

    ANGELO_KEYCHAIN_SERVICE=<service> scripts/angelo/publish_base_meshes.sh --stage DIR --upload

Uploads use ``If-None-Match: *``; an object already present is accepted only
when its ``x-amz-meta-sha256`` and length match, and any other content is
refused and never overwritten. Standard library only.
"""

import argparse
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TABLE = ROOT / "scripts/addons_core/angelo_agent/human_base_meshes.json"
LICENSE_SRC = ROOT / "scripts/addons_core/angelo_agent/human_base_meshes/LICENSE.txt"
PREFIX = "base-meshes"
BLOCK = 1 << 20

sys.path.insert(0, str(HERE))
import r2_client  # noqa: E402
import release_downloads as layout  # noqa: E402


class PublishError(Exception):
    pass


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()


def _request(url):
    return urllib.request.Request(url, headers={"User-Agent": "angelo-publish-base-meshes/1"})


def load_table(table_path=TABLE):
    data = json.loads(Path(table_path).read_text(encoding="utf-8"))
    version = str(data.get("source", {}).get("version") or "").strip()
    if not version:
        raise PublishError("%s has no source.version" % table_path)
    optional = [asset for asset in data.get("assets", ())
                if isinstance(asset.get("download"), dict) and asset["download"].get("url")]
    if not optional:
        raise PublishError("%s lists no optional downloadable assets" % table_path)
    return version, optional


def verify_staged(stage_dir, optional, license_src=LICENSE_SRC):
    """Verify every staged optional ``.blend`` against its pinned size and SHA-256; write LICENSE.txt & SHA256SUMS."""
    stage_dir = Path(stage_dir)
    if not stage_dir.is_dir():
        raise PublishError("stage folder does not exist: %s" % stage_dir)
    files = {}
    for asset in optional:
        name = asset["file"]
        path = stage_dir / name
        if not path.is_file():
            raise PublishError("missing staged file: %s" % name)
        size = path.stat().st_size
        digest = _sha256(path)
        if size != asset["bytes"]:
            raise PublishError("%s: size %d != pinned %d" % (name, size, asset["bytes"]))
        if digest != asset["sha256"]:
            raise PublishError("%s: sha256 %s != pinned %s" % (name, digest, asset["sha256"]))
        files[name] = (size, digest)
    license_path = stage_dir / "LICENSE.txt"
    if not license_path.is_file():
        if not Path(license_src).is_file():
            raise PublishError("missing LICENSE.txt in stage folder and %s" % license_src)
        license_path.write_bytes(Path(license_src).read_bytes())
    license_bytes = license_path.read_bytes()
    files["LICENSE.txt"] = (len(license_bytes), hashlib.sha256(license_bytes).hexdigest())
    sums_bytes = layout.sums_text({name: digest for name, (_, digest) in files.items()}).encode("utf-8")
    (stage_dir / layout.SUMS).write_bytes(sums_bytes)
    files[layout.SUMS] = (len(sums_bytes), hashlib.sha256(sums_bytes).hexdigest())
    return files


def content_type(name):
    if name in ("LICENSE.txt", layout.SUMS):
        return "text/plain; charset=utf-8"
    return "application/octet-stream"


def key_of(version, name):
    return "%s/v%s/%s" % (PREFIX, version, name)


def upload(version, files, stage_dir, bucket):
    """Upload every verified staged file immutably, SHA256SUMS last; returns [(key, size, sha256)]."""
    stage_dir = Path(stage_dir)
    order = sorted(n for n in files if n != layout.SUMS) + [layout.SUMS]
    sent = []
    for name in order:
        size, digest = files[name]
        key = key_of(version, name)
        status, headers = bucket.head(key)
        if status == 200:
            if headers.get("x-amz-meta-sha256") == digest and int(headers.get("content-length", -1)) == size:
                print("present %s" % key, file=sys.stderr)
                sent.append((key, size, digest))
                continue
            raise PublishError("%s exists with other content: never overwritten" % key)
        if status != 404:
            raise PublishError("HEAD %s answered %d" % (key, status))
        object_headers = {
            "Content-Type": content_type(name),
            "Cache-Control": layout.CACHE_CONTROL,
            "Content-Disposition": layout.CONTENT_DISPOSITION,
            "x-amz-meta-sha256": digest,
            "If-None-Match": "*",
        }
        print("uploading %s (%.2f MB)" % (key, size / 1e6), file=sys.stderr)
        answer = bucket.put_file(key, stage_dir / name, size, digest, object_headers)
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--stage", required=True, type=Path, help="folder written by make_human_base_meshes --optional-out")
    parser.add_argument("--upload", action="store_true", help="upload to R2 angelo-downloads and verify publicly")
    args = parser.parse_args(argv)
    try:
        version, optional = load_table()
        files = verify_staged(args.stage, optional)
        result = {"version": version, "staged": {name: list(val) for name, val in files.items()}}
        if args.upload:
            from publish_installers import credentials_from
            account, credentials = credentials_from(os.environ)
            bucket = r2_client.Bucket("https://%s.r2.cloudflarestorage.com" % account, layout.BUCKET, credentials,
                                      context=r2_client.tls_context())
            sent = upload(version, files, args.stage, bucket)
            verify_public(sent)
            result["published"] = [{"key": k, "size": s, "sha256": d} for k, s, d in sent]
    except (PublishError, r2_client.R2Error) as error:
        print("publish_base_meshes: %s" % error, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
