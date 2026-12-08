# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the builder guest publishes in the offline signing fixtures: transfer and signing command results, builder
paths and the release drain proof. Split from gcp_windows_fake_storage.py, which re-exports these names.
"""

import base64
import hashlib
import json
import os
import re

from gcp_windows_fake_storage import put


PRODUCER_VERDICTS = {
    "verify": 'Say "PASS verify: the signed MSI differs from the gated unsigned MSI by signatures alone"',
    "bp": 'Say "PASS bp: $name $sha receipt -> $artifact sha256 $artifactSha"',
    "rec": 'Say "PASS rec: $name $sha signing record -> gs://$bucket/frozen/$commit/signed/$name.signing.json"',
}


def finish_transfer_command(state, url, command, settings):
    bucket, leaf = url.rsplit("/cmd/", 1)
    cmd = leaf.removesuffix(".ps1")
    label = cmd.rsplit("-", 2)[-2]
    frozen = f"{bucket}/frozen/{settings['angelo-src-commit']}"
    name = json.loads(state["objects"][f"{frozen}/manifest.json"]["body"])["msi"]["name"]
    pins = command["metadata"]
    body = command["body"]
    nonce = settings["angelo-signing-hold"]
    assert f"-cne '{nonce}'" in body
    assert f"-cne '{settings['angelo-src-commit']}'" in body
    source = re.search(r"ANGELO_SIGNED_MSI_OBJECT = '([^']+)'", body)[1]
    assert source.startswith(f"{frozen}/signed/{name}#")
    assert f"ANGELO_SIGNING_TRANSFER_ID = '{pins['angelo-signing-transfer']}'" in body
    script = base64.b64decode(re.search(r"@'\r\n([A-Za-z0-9+/=]+)\r\n'@", body)[1], validate=True)
    script_sha = hashlib.sha256(script).hexdigest()
    assert f"-cne '{script_sha}'" in body and f"'{label}_signed.ps1'" in body
    assert PRODUCER_VERDICTS[label].encode() in script
    msi = state["objects"].get(source.split("#")[0])
    if not msi or msi["generation"] != source.split("#")[1]:
        msi = state["versions"][source]
    signed = settings["angelo-release-signed-msi-sha256"]
    assert hashlib.sha256(msi["body"].encode("latin-1")).hexdigest() == signed
    outcome = os.environ.get("FAKE_TRANSFER_RESULT")
    if label == "verify":
        output = f"{frozen}/verify/verify.json"
        record = dict(commit=settings["angelo-src-commit"],
                      unsigned_msi_sha256=settings["angelo-release-gated-msi-sha256"],
                      signed_msi_sha256=signed, files={}, tables={}, summary="same", streams="same")
    elif label == "bp":
        output = f"{frozen}/builder-paths/{name}.builder-paths.json"
        record = dict(kind="angelo-builder-paths", installer=name, sha256=signed, files=3, hits=0, allow_sha256="a" * 64)
    else:
        output = f"{frozen}/signed/{name}.signing.json"
        record = dict(kind="angelo-msi-signing-1", installer=name, sha256=signed, signing="signed")
    if outcome == "wrong-signed":
        record["signed_msi_sha256" if label == "verify" else "sha256"] = "e" * 64
    raw = json.dumps(record)
    output_meta = {"angelo-signing-transfer": pins["angelo-signing-transfer"]} if outcome != "foreign-artifact" else {}
    if outcome == "failed-producer":
        generation = None
    else:
        assert output not in state["objects"]
        generation = put(state, output, raw, output_meta)
    digest = hashlib.sha256(raw.encode()).hexdigest()
    artifact = f"ARTIFACT {output}#{generation} sha256 {digest}"
    if label == "verify":
        artifact = "[08:13:00] " + artifact
    verdict = {
        "verify": "PASS verify: the signed MSI differs from the gated unsigned MSI by signatures alone",
        "bp": f"PASS bp: {name} {signed} receipt -> {output}#{generation} sha256 {digest}",
        "rec": f"PASS rec: {name} {signed} signing record -> {output}",
    }[label]
    verdict = {
        "generic-pass": f"PASS {label}", "wrong-verdict-name": verdict.replace(name, "Other.msi", 1),
        "wrong-verdict-signed": verdict.replace(signed, "f" * 64, 1),
        "wrong-verdict-uri": verdict.replace(output, output + ".wrong", 1),
        "wrong-verdict-generation": verdict.replace(f"#{generation}", f"#{int(generation or 0) + 1}"),
        "wrong-verdict-digest": verdict.replace(digest, "f" * 64, 1),
    }.get(outcome, verdict)
    token = pins["angelo-signing-submission"]
    start = f"TRANSFER {token} {script_sha}"
    assert start in body and f"TRANSFER-EXIT {token} $code" in body
    rows = [start, artifact, f"[08:13:01] {verdict}", f"TRANSFER-EXIT {token} 0"]
    if outcome == "duplicate-pass":
        rows.insert(3, f"PASS {label}")
    if outcome == "missing-artifact":
        rows.remove(artifact)
    if outcome == "reversed-verdict":
        rows[1], rows[2] = rows[2], rows[1]
    if outcome == "failed-producer":
        rows = [start, f"[08:13:00] FAIL {label}: primary upload failed", f"TRANSFER-EXIT {token} 7"]
    raw_log = ("\r\n".join(rows) + "\r\n").encode("utf-8").decode("latin-1")
    raw_status = "7\r\n" if outcome in ("nonzero", "failed-producer") else "0\r\n"
    output_meta = dict(pins, **{
        "angelo-signing-command-generation": command["generation"],
        "angelo-signing-command-sha256": hashlib.sha256(body.encode()).hexdigest(),
        "angelo-signing-log-sha256": hashlib.sha256(raw_log.encode("latin-1")).hexdigest(),
        "angelo-signing-status-sha256": hashlib.sha256(raw_status.encode()).hexdigest(),
    })
    pending = state.setdefault("transfer_outcomes", {})
    assert url not in pending
    pending[url] = dict(nonce=nonce, generation=command["generation"], metadata=output_meta,
                        log=raw_log, status=raw_status)
    publish_transfer_result(state, url, nonce, fault=outcome)


def publish_transfer_result(state, url, nonce, *, fault=None):
    """Advance the fake guest using the saved native result and exact delete precondition."""
    saved = state["transfer_outcomes"][url]
    if saved["nonce"] != nonce:
        return
    bucket, leaf = url.rsplit("/cmd/", 1)
    log = f"{bucket}/cmd-out/cmd-cmd-{leaf.removesuffix('.ps1')}.log"
    rows, metadata = state["objects"], saved["metadata"]

    def publish(uri, body, fields):
        if uri not in rows:
            put(state, uri, body, fields)
        return rows[uri]["body"] == body and rows[uri]["metadata"] == metadata

    if fault != "missing-log":
        log_ready = publish(log, saved["log"], metadata)
    else:
        log_ready = False
    if fault != "missing-exit":
        status_ready = publish(log + ".exit", saved["status"], {} if fault == "foreign-exit" else metadata)
    else:
        status_ready = False
    if not (log_ready and status_ready) or fault == "copy-readback-pending":
        return
    if fault == "replace-at-delete":
        put(state, url, "new generation between fetch and delete")
    if url in rows:
        if rows[url]["generation"] != saved["generation"] or fault == "delete-pending":
            return
        del rows[url]
    if fault != "lost-delete-readback-pending":
        publish(log + ".consumed", saved["status"], metadata)


def finish_signing_command(root, state, url, metadata):
    bucket, leaf = url.rsplit("/cmd/", 1)
    command = leaf.removesuffix(".ps1")
    label = command.rsplit("-", 2)[-2]
    log = f"{bucket}/cmd-out/cmd-cmd-{command}.log"
    commit = metadata["angelo-src-commit"]
    nonce = metadata["angelo-src-nonce"]
    frozen = f"{bucket}/frozen/{commit}"
    outcome = os.environ.get("FAKE_SIGNING_RESULT")
    exit_code = "7" if outcome == "nonzero" else "0"
    if label == "ready":
        instance = os.environ.get("FAKE_SIGNING_INSTANCE_ID", "974210")
        witness = f"PASS ready: {commit} {nonce} {instance}"
    else:
        manifest = json.loads(state["objects"][f"{frozen}/manifest.json"]["body"])
        name = manifest["msi"]["name"]
        gated = metadata["angelo-release-gated-msi-sha256"]
        payload = metadata["angelo-release-signed-payload-sha256"]
        signed = metadata.get("angelo-release-signed-msi-sha256")
        if label == "repack":
            repacked = "offline fixture repacked package"
            digest = hashlib.sha256(repacked.encode()).hexdigest()
            put(state, f"{frozen}/repacked/{name}", repacked)
            put(state, f"{frozen}/repacked/repack.json", json.dumps(dict(commit=commit, mode="all",
                frozen_msi_sha256=gated, signer_list_sha256=payload, repacked_msi=name, repacked_msi_sha256=digest)))
            witness = f"PASS repack: {name} {digest} -> {frozen}/repacked/"
        elif label == "verify":
            put(state, f"{frozen}/verify/verify.json", json.dumps(dict(commit=commit, unsigned_msi_sha256=gated,
                signed_msi_sha256=gated if outcome == "wrong-signed" else signed)))
            witness = "PASS verify: the signed MSI differs from the gated unsigned MSI by signatures alone"
        elif label == "bp":
            witness, exit_code = finish_builder_paths(state, frozen, name, signed, outcome)
        else:
            witness = f"PASS rec: {name} {signed} signing record -> {frozen}/signed/{name}.signing.json"
    if outcome == "wrong-pass":
        witness += " (unrelated artifact)"
    put(state, log, f"[08:13:00] {witness}\r\n")
    if outcome == "missing-exit":
        (root / "status").write_text("TERMINATED")
    else:
        put(state, f"{log}.exit", f"{exit_code}\r\n")
        put(state, f"{log}.consumed", f"{exit_code}\r\n")


def finish_builder_paths(state, frozen, name, signed, outcome):
    uri = f"{frozen}/builder-paths/{name}.builder-paths.json"
    if outcome == "legacy-pass":
        return f"PASS bp: {name} {signed} receipt -> {frozen}/builder-paths/", "0"
    receipt = json.dumps(dict(kind="angelo-builder-paths", installer=name, sha256=signed, files=3,
                              hits=1 if outcome == "wrong-receipt" else 0, allow_sha256="a" * 64)) + "\r\n"
    generation = put(state, uri, receipt)
    if outcome == "upload-conflict":
        # This exact receipt is the competitor's. The guest's conditional upload fails.
        return "FAIL bp: receipt upload precondition failed", "7"
    if outcome == "replaced-creation":
        put(state, uri, receipt)  # Even byte-identical replacement has a different generation.
    digest = hashlib.sha256(receipt.encode()).hexdigest() if outcome != "wrong-digest" else "e" * 64
    if outcome == "wrong-uri":
        uri = uri.replace("/builder-paths/", "/other/")
    return f"PASS bp: {name} {signed} receipt -> {uri}#{generation} sha256 {digest}", "0"


def finish_signing_release(root, state, url, metadata):
    outcome = os.environ.get("FAKE_SIGNING_RELEASE")
    if outcome == "hang":
        return
    rows = state["objects"]
    bucket = url.removesuffix("/cmd-release")
    nonce = metadata["angelo-src-nonce"]
    prefix = f"{bucket}/signing-releases/{nonce}"
    permit = rows[f"{prefix}/permit"]
    marker = rows[url]
    _, _, _, _, _, token, pin, digest = permit["body"].strip().split("|")
    if outcome == "replace-marker":
        put(state, url, marker["body"], marker["metadata"])
        outcome = "timeout"
    if outcome not in ("timeout", "archive-only"):
        assert not any(key.startswith(f"{bucket}/cmd/") for key in rows)
        assert pin == marker["generation"] and digest == hashlib.sha256(marker["body"].encode()).hexdigest()
        assert marker["metadata"] == permit["metadata"] == {
            "angelo-signing-release": token, "angelo-signing-plan-sha256": digest,
        }
        del rows[url]
        proof = f"{permit['body'].strip()}|{permit['generation']}|queue-empty\n"
        put(state, f"{prefix}/drained", proof, permit["metadata"])
        if outcome == "replace-drained":
            put(state, f"{prefix}/drained", proof, permit["metadata"])
    elif outcome == "archive-only":
        del rows[url]
    if outcome == "wrong-boot":
        nonce = "foreign"
    put(state, f"{bucket}/result/DONE", "validate exit code: 0\r\n")
    if outcome != "missing-archive":
        put(state, f"{bucket}/logs/bootstrap-20260918-080445.log",
            f"== stage: receive source (send {nonce})\r\n== cmd released\r\n== stage: results\r\n"
            "**********************\r\nWindows PowerShell transcript end\r\n")
    (root / "status").write_text("TERMINATED")
