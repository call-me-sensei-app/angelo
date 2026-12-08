# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Workstation journal and wire proof for the Studio signing transfer interface."""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid


sys.path.insert(0, str(Path(__file__).resolve().parent))
from gcp_windows_signing_request import LABELS, TOKEN, check_signer_seal, context, local, read, sha, unique, validate_request
from gcp_windows_signing_witness import DIGEST, GENERATION, log_witness, require, validate_output

NO_MATCH = b"ERROR: (gcloud.storage.ls) One or more URLs matched no objects.\n"


class Absent(Exception):
    """The exact operation or readable generation is authoritatively absent."""


class Pending(ValueError):
    """The producing operation may still finish, or its outcome lacks evidence."""


def exists(path):
    return os.path.lexists(path)


def sync(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(source, target):
    sync(source)
    os.link(source, target, follow_symlinks=False)
    sync(target.parent)


def encoded(data):
    return json.dumps(data, sort_keys=True).encode() + b"\n"


def store(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent) as staged:
        staged.write(encoded(data))
        staged.flush()
        publish(Path(staged.name), path)


def qualified(uri, canonical):
    return isinstance(uri, str) and re.fullmatch(re.escape(canonical) + "#" + GENERATION, uri)


def run_cloud(project, *args, **options):
    # The kit's local publication and signing guards follow every child that
    # can still send a storage operation after its parent exits.
    fds = tuple(int(fd) for fd in os.environ["CUT220_SIGN_LOCK_FDS"].split(",") if fd)
    require(fds, "missing Studio guard descriptors")
    return subprocess.run(["gcloud", f"--project={project}", *map(str, args)], pass_fds=fds, **options)


def cloud(project, *args):
    return run_cloud(project, "storage", *args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def require_sealed_iam():
    launcher = Path(__file__).with_name("gcp_windows_validate.sh")
    status = subprocess.run(["bash", "-c", """
source "$1"
source "$ROOT/scripts/angelo/gcp_windows_signing_hold.sh"
hold_setup && hold_read_intent && hold_scope &&
  [[ "$HOLD_RECEIPT_SHA" == "$HOLD_VALIDATED_RECEIPT_SHA" ]] && hold_sealed_iam
""", "signing-iam", str(launcher)], stdin=subprocess.DEVNULL)
    require(status.returncode == 0, "the originating hold's sealed IAM check refused")


def checked(result):
    require(result.returncode == 0, result.stderr.decode(errors="replace").strip() or "storage command failed")
    return result.stdout


def listing(project, uri):
    result = cloud(project, "ls", uri)
    if result.returncode == 1 and not result.stdout and result.stderr == NO_MATCH:
        raise Absent(uri)
    require(checked(result).splitlines() == [uri.encode()] and not result.stderr,
            f"storage did not return the exact object at {uri}")


def describe(project, uri):
    result = json.loads(checked(cloud(project, "objects", "describe", uri, "--format=json")),
                        object_pairs_hook=unique)
    bucket, key = uri.removeprefix("gs://").split("/", 1)
    name, _, generation = key.partition("#")
    found = str(result["generation"])
    require((result["bucket"], result["name"]) == (bucket, name) and re.fullmatch(GENERATION, found)
            and (not generation or found == generation), f"wrong object description for {uri}")
    return result


def get(project, uri, path):
    checked(cloud(project, "cp", "--quiet", uri, path))
    local(path, private=False).chmod(0o600)
    return sha(local(path))


def snapshot(source, target):
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as incoming:
        require(stat.S_ISREG(os.fstat(incoming.fileno()).st_mode), "expected a regular transfer input")
        with target.open("xb") as outgoing:
            shutil.copyfileobj(incoming, outgoing)
    sync(target)


def metadata_for(req, digest, token):
    return {"angelo-signing-transfer": req["transfer"], "angelo-signing-request": digest,
            "angelo-signing-submission": token}


def owned(project, uri, metadata):
    info = describe(project, uri)
    require(str(info["metageneration"]) == "1" and info.get("custom_fields") == metadata,
            f"object generation has no original transfer metadata: {uri}")
    return str(info["generation"])


def originating_version(project, uri, metadata):
    result = cloud(project, "ls", "--all-versions", uri)
    if result.returncode == 1 and not result.stdout and result.stderr == NO_MATCH:
        raise Absent(uri)
    versions = checked(result).decode().splitlines()
    require(versions and not result.stderr and len(versions) == len(set(versions))
            and all(qualified(version, uri) for version in versions), f"incomplete version listing for {uri}")
    matches = []
    for version in versions:
        info = describe(project, version)
        custom = info.get("custom_fields") or {}
        if str(info["metageneration"]) == "1" and all(custom.get(k) == v for k, v in metadata.items()):
            matches.append((version, custom))
    require(len(matches) == 1, f"no unique originating generation for {uri}")
    return matches[0]


def check_upload_seal(attempt, identity, project, bucket, name, signed, wanted=None):
    seal = read(attempt / "work2" / f"{name}.sha256.json")
    hold, transfer, uri = seal["hold"], seal["transfer"], seal["object"]
    require(re.fullmatch(TOKEN, hold) and re.fullmatch(TOKEN, transfer) and seal["sha256"] == signed
            and (wanted is None or wanted == uri), "signed MSI differs from the kit's sealed transfer")
    origin = attempt / f"hold-{hold}"
    receipt = origin / "ownership.json"
    request = origin / f"transfer-{transfer}.json"
    proof = request.with_suffix(".proof.json")
    other_hold = dict(identity, hold=hold)
    require(read(origin / "signing-interface-3") == other_hold, "signed MSI origin is outside this attempt")
    receipt_bytes = local(receipt).read_bytes()
    original, original_name, raw = validate_request(
        origin, request, proof, other_hold, hashlib.sha256(receipt_bytes).hexdigest(), bucket)
    request_sha = hashlib.sha256(raw).hexdigest()
    commit = read(origin / f"signing-transfer-{transfer}.json")
    journal = evidence_dir(origin, transfer, commit)
    transfer_proof = {"request_sha256": request_sha, "object": uri, "sha256": signed,
                      "submission": {"id": transfer, "result": "created"}}
    require(original["operation"] == "put" and original_name == name and original["signed_msi_sha256"] == signed
            and qualified(uri, original["uri"])
            and read(proof) == transfer_proof and seal["proof_sha256"] == sha(proof)
            and commit["request_sha256"] == request_sha
            and read(journal / "result.json") == transfer_proof
            and local(journal / "request.json").read_bytes() == raw
            and local(journal / "ownership.json").read_bytes() == receipt_bytes
            and sha(local(journal / "input")) == signed,
            "signed MSI seal lacks the original upload proof")
    owned(project, uri, metadata_for(original, request_sha, commit["token"]))


def reserve_upload(project, directory, filename, url, metadata, response):
    args = ["cp", "--quiet", "--if-generation-match=0", "--print-created-message"]
    if metadata:
        args.append("--custom-metadata=" + ",".join(f"{key}={value}" for key, value in metadata.items()))
    # Spool the response before interpreting it. A surviving child can leave
    # the original response here even when the caller dies mid-operation.
    with (directory / response).open("xb") as output:
        sync(directory)
        result = run_cloud(project, "storage", *args, directory / filename, url, stdout=subprocess.DEVNULL, stderr=output)
        output.flush()
        os.fsync(output.fileno())
    store(directory / (response + ".exit"), result.returncode)
    return result.returncode


def created(directory, response, url):
    response_path = directory / response
    if not exists(response_path):
        return None
    matches = [line.removeprefix("Created: ") for line in local(response_path).read_text().splitlines()
               if line.startswith("Created: ")]
    if not matches:
        return None
    require(len(matches) == 1 and qualified(matches[0], url), f"conflicting create response for {url}")
    return matches[0]


def capture(project, directory, key, uri, metadata):
    marker = directory / (key + ".json")
    if exists(marker):
        evidence = read(marker)
        raw = local(directory / evidence["file"])
        require(qualified(evidence["uri"], uri) and sha(raw) == evidence["sha256"],
                f"sealed queue evidence changed for {uri}")
        return evidence, raw
    pinned, origin = originating_version(project, uri, metadata)
    generation = pinned.rsplit("#", 1)[1]
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        incoming = Path(scratch) / key
        digest = get(project, pinned, incoming)
        raw = directory / f"{key}-{generation}"
        try:
            publish(incoming, raw)
        except FileExistsError:
            require(sha(local(raw)) == digest, f"conflicting bytes at {pinned}")
    evidence = dict(uri=pinned, sha256=digest, file=raw.name, metadata=origin)
    try:
        store(marker, evidence)
    except FileExistsError:
        require(read(marker) == evidence, f"conflicting queue generations at {uri}")
    return evidence, raw


def wrap(script, target, req, token, receipt):
    values = dict(req, token=token, nonce=receipt["source_nonce"], filename=LABELS[req["label"]],
                  script=base64.b64encode(script.read_bytes()).decode())
    template = Path(__file__).with_name("gcp_windows_signing_wrapper.ps1").read_text()
    rendered = re.sub(r"@@([a-z0-9_]+)@@", lambda match: str(values[match[1]]), template)
    target.write_bytes(rendered.replace("\n", "\r\n").encode("ascii"))
    sync(target)


def complete(project, directory, record, req, name, uris):
    response = "create.response"
    token = record["token"]
    metadata = metadata_for(req, record["request_sha256"], token)
    require(sha(local(directory / "input")) == req["input_sha256"], "submitted input bytes changed")
    if req["operation"] == "put":
        uri = req["uri"]
        seal = directory / "result.json"
        pinned = read(seal)["object"] if exists(seal) else created(directory, response, uri)
        if pinned is None:
            try:
                pinned, _ = originating_version(project, uri, metadata)
            except Absent as error:
                raise Pending("submitted upload has neither a create response nor an owned object") from error
        digest = req["input_sha256"]
        require(qualified(pinned, uri), "sealed upload object differs from the request")
        owned(project, pinned, metadata)
        submission = {"id": req["transfer"], "result": "created"}
    else:
        command, log, status = uris
        observed = {}
        failures = []
        for key, uri in (("log", log), ("status", status), ("consumed", log + ".consumed")):
            try:
                observed[key] = capture(project, directory, key, uri, metadata)
            except Absent:
                pass
            except (OSError, KeyError, TypeError, ValueError) as error:
                failures.append(error)
        if failures:
            raise failures[0]
        if len(observed) != 3:
            raise Pending("original queue result or command consumption is incomplete")
        command_digest = sha(local(directory / "command.ps1"))
        require(command_digest == record["command_sha256"], "local copy of the original command changed")
        log_evidence, log_raw = observed["log"]
        status_evidence, status_raw = observed["status"]
        consumed, consumed_raw = observed["consumed"]
        origin = log_evidence["metadata"]
        command_generation = origin["angelo-signing-command-generation"]
        expected = dict(metadata, **{
            "angelo-signing-command-generation": command_generation,
            "angelo-signing-command-sha256": command_digest,
            "angelo-signing-log-sha256": log_evidence["sha256"],
            "angelo-signing-status-sha256": status_evidence["sha256"],
        })
        status_bytes = status_raw.read_bytes()
        require(origin == status_evidence["metadata"] == consumed["metadata"] == expected
                and re.fullmatch(GENERATION, command_generation) and consumed_raw.read_bytes() == status_bytes,
                "queue result and consumption lack matching original command provenance")
        pinned_command = f"{command}#{command_generation}"
        require(created(directory, response, command) in (None, pinned_command),
                "guest command generation conflicts with the original create response")
        try:
            listing(project, command)
        except Absent:
            pass
        else:
            raise Pending("queue input is still live at the command name")
        pinned, digest = log_witness(log_raw.read_bytes(), status_bytes, req, name, token)
        owned(project, pinned, {"angelo-signing-transfer": req["transfer"]})
        submission = dict(id=command.rsplit("/", 1)[1][:-4], command=pinned_command, command_sha256=command_digest,
                          log=log_evidence["uri"], log_sha256=log_evidence["sha256"],
                          status=status_evidence["uri"], status_sha256=status_evidence["sha256"],
                          exit=0, verdict=f"PASS {req['label']}")
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        incoming = Path(scratch) / "artifact"
        require(get(project, pinned, incoming) == digest, "exact artifact generation has different bytes")
        if req["label"]:
            validate_output(read(incoming), req, name, record["gated"])
    return dict(request_sha256=record["request_sha256"], object=pinned, sha256=digest, submission=submission)


def unused(project, uri):
    try:
        listing(project, uri)
    except Absent:
        return
    raise ValueError(f"create-only object already exists: {uri}")


def evidence_dir(hold, transfer, record):
    require(record["state"] == "submitted" and re.fullmatch(TOKEN, record["token"])
            and re.fullmatch(DIGEST, record["gated"])
            and re.fullmatch(rf"signing-evidence-{transfer}\.[a-z0-9_]{{8}}", record["evidence"]),
            "invalid durable transfer claim")
    directory = hold / record["evidence"]
    require(directory == directory.resolve() and directory.is_dir(), "transfer has no local evidence directory")
    return directory


def main():
    action, receipt_arg, cut, project, bucket, name, gated, signed, seconds, *args = sys.argv[1:]
    os.umask(0o077)
    receipt = Path(receipt_arg)
    identity = context(receipt, cut)
    hold = receipt.parent
    if action == "bind":
        store(hold / "signing-interface-3", identity)
        return
    receipt_bytes = local(receipt).read_bytes()
    receipt_sha = hashlib.sha256(receipt_bytes).hexdigest()
    require(receipt_sha == os.environ["HOLD_VALIDATED_RECEIPT_SHA"], "validated receipt bytes changed")
    require(read(hold / "signing-interface-3") == identity, "hold was not acquired for this Studio attempt")
    require_sealed_iam()
    if action == "tie":
        check_signer_seal(hold.parent, name, signed)
        check_upload_seal(hold.parent, identity, project, bucket, name, signed)
        return
    request, proof = map(Path, args[:2])
    req, request_name, raw = validate_request(hold, request, proof, identity, receipt_sha, bucket)
    check_signer_seal(hold.parent, request_name, req["signed_msi_sha256"])
    if req["operation"] == "run":
        check_upload_seal(hold.parent, identity, project, bucket, request_name,
                          req["signed_msi_sha256"], req["signed_msi_object"])
    digest = hashlib.sha256(raw).hexdigest()
    claim = hold / f"signing-transfer-{req['transfer']}.json"
    queue_id = f"cut220-{req['hold']}-{req['label']}-{req['transfer']}"
    log = f"gs://{bucket}/cmd-out/cmd-cmd-{queue_id}.log"
    uris = (f"gs://{bucket}/cmd/{queue_id}.ps1", log, log + ".exit")
    if action == "recover" and not exists(claim):
        # A create-only negative claim wins against any delayed local dispatcher.
        require(not exists(proof), "proof exists without submission evidence")
        try:
            store(claim, {"request_sha256": digest, "state": "unsubmitted"})
        except FileExistsError:
            pass
    may_wait = False
    if action != "recover":
        require(action == req["operation"] and name == request_name and re.fullmatch(DIGEST, gated)
                and (not signed or req["signed_msi_sha256"] == signed)
                and not exists(proof) and not exists(claim), "operation differs from live hold or transfer ID is used")
        source = local(Path(args[2]), private=False)
        require((action == "run" and source.name == LABELS[req["label"]] and signed)
                or (action == "put" and source.is_relative_to(hold.parent)), "wrong input script or attempt source")
        directory = Path(tempfile.mkdtemp(prefix=f"signing-evidence-{req['transfer']}.", dir=hold))
        for filename, data in (("request.json", raw), ("ownership.json", receipt_bytes)):
            path = directory / filename
            path.write_bytes(data)
            sync(path)
        snapshot(source, directory / "input")
        require(sha(directory / "input") == req["input_sha256"], "transfer source bytes differ from the request")
        unused(project, req["uri"])
        token = uuid.uuid4().hex
        record = dict(state="submitted", request_sha256=digest, evidence=directory.name, token=token, gated=gated)
        if action == "run":
            for uri in (*uris, log + ".consumed"):
                unused(project, uri)
            wrap(directory / "input", directory / "command.ps1", req, token, json.loads(receipt_bytes))
            record["command_sha256"] = sha(directory / "command.ps1")
        sync(directory)
        store(claim, record)
        metadata = metadata_for(req, digest, token)
        if action == "put":
            reserve_upload(project, directory, "input", req["uri"], metadata, "create.response")
        else:
            may_wait = reserve_upload(project, directory, "command.ps1", uris[0], metadata, "create.response") == 0
    record = read(claim)
    require(record["request_sha256"] == digest, "transfer ID was acquired for other request bytes")
    if record["state"] == "unsubmitted":
        require(not exists(proof), "unsubmitted transfer has a conflicting proof")
        raise Absent(str(request))
    directory = evidence_dir(hold, req["transfer"], record)
    require(local(directory / "request.json").read_bytes() == raw
            and local(directory / "ownership.json").read_bytes() == receipt_bytes,
            "current request or ownership receipt differs from the submitted bytes")
    deadline = time.monotonic() + int(seconds)
    while True:
        try:
            result = complete(project, directory, record, req, request_name, uris)
            break
        except Pending:
            if not may_wait or time.monotonic() >= deadline:
                raise
            vm = json.loads(receipt_bytes)
            status = run_cloud(project, "compute", "instances", "describe", vm["vm"], f"--zone={vm['zone']}",
                               "--format=value(status)", capture_output=True)
            if checked(status).strip() != b"RUNNING":
                raise
            time.sleep(max(1, float(os.environ.get("ANGELO_GCP_POLL_SECONDS", "15"))))
            require_sealed_iam()
    require_sealed_iam()
    for path in (directory / "result.json", proof):
        try:
            store(path, result)
        except FileExistsError:
            require(local(path).read_bytes() == encoded(result), f"conflicting create-only proof at {path}")


if __name__ == "__main__":
    try:
        main()
    except Absent:
        sys.exit(4)
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as error:
        print(f"REFUSED signing transfer: {error}", file=sys.stderr)
        sys.exit(3)
