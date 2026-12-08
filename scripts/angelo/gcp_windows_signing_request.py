# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local request and signer snapshot bindings for the Studio transfer interface."""

import hashlib
import json
import os
from pathlib import Path
import re
import stat

from gcp_windows_signing_witness import DIGEST, GENERATION, require


TOKEN = r"[0-9a-f]{32}"
MSI = r"[A-Za-z0-9][A-Za-z0-9._-]*\.msi"
LABELS = {"verify": "verify_signed.ps1", "bp": "bp_signed.ps1", "rec": "rec_signed.ps1"}


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def local(path, *, private=True):
    info = path.lstat()
    require(path.is_absolute() and path == path.resolve() and stat.S_ISREG(info.st_mode)
            and (not private or (info.st_uid == os.getuid() and not info.st_mode & 0o077)),
            f"unsafe local input {path}")
    return path


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate JSON keys")
    return result


def read(path):
    return json.loads(local(path).read_bytes(), object_pairs_hook=unique)


def context(receipt, cut):
    hold = receipt.parent.name
    attempt = os.environ["CUT220_SIGN_ATTEMPT"]
    payload = os.environ["CUT220_SIGN_PAYLOAD"]
    run = Path(os.environ["CUT220_SIGN_RUN"])
    require(re.fullmatch(f"{TOKEN}/{TOKEN}", attempt) and re.fullmatch(f"{TOKEN}/{TOKEN}", payload)
            and attempt.split("/")[0] == payload.split("/")[0]
            and re.fullmatch(f"hold-{TOKEN}", hold)
            and run.is_absolute() and run == run.resolve()
            and receipt.parent.parent == run / "sign220" / f"msi-{attempt.split('/')[1]}"
            and cut == os.environ["CUT220_SIGN_CUT"] == os.environ["ANGELO_GCP_EXPECTED_SOURCE"],
            "transfer differs from the guarded Studio cut, attempt or hold path")
    return {"cut": cut, "attempt": attempt, "payload_attempt": payload, "hold": hold[5:]}


def validate_request(hold, path, proof, identity, receipt_sha, bucket):
    raw = local(path).read_bytes()
    req = json.loads(raw, object_pairs_hook=unique)
    transfer = req["transfer"]
    require(re.fullmatch(TOKEN, transfer) and path == hold / f"transfer-{transfer}.json"
            and proof == path.with_suffix(".proof.json"), "wrong request or proof path")
    expected = dict(identity, kind="angelo-signing-transfer-1", transfer=transfer,
                    ownership_sha256=receipt_sha)
    keys = {"operation", "uri", "label", "signed_msi_object", "signed_msi_sha256", "input_sha256"}
    require(set(req) == expected.keys() | keys and all(req[k] == v for k, v in expected.items())
            and all(re.fullmatch(DIGEST, req[k]) for k in ("input_sha256", "signed_msi_sha256")),
            "request does not match the exact receipt, cut and attempts")
    frozen = f"gs://{bucket}/frozen/{identity['cut']}"
    signed = f"{frozen}/signed/"
    label = req["label"]
    if req["operation"] == "put":
        require(label == "" and req["signed_msi_object"] is None
                and req["input_sha256"] == req["signed_msi_sha256"]
                and re.fullmatch(re.escape(signed) + MSI, req["uri"]), "invalid signed MSI upload request")
        name = req["uri"].rsplit("/", 1)[-1]
    else:
        match = re.fullmatch(re.escape(signed) + f"({MSI})#{GENERATION}", req["signed_msi_object"] or "")
        require(req["operation"] == "run" and label in LABELS and match, "invalid witness command request")
        name = match[1]
        outputs = {"verify": f"{frozen}/verify/verify.json",
                   "bp": f"{frozen}/builder-paths/{name}.builder-paths.json",
                   "rec": f"{signed}{name}.signing.json"}
        require(req["uri"] == outputs[label], "wrong witness output URI")
    return req, name, raw


def check_signer_seal(attempt, name, signed):
    # The kit seals the signer invocation and its outputs before any builder upload.
    seal = read(attempt / "signed.json")
    claim = seal["claim"]
    require(re.fullmatch(rf"kms-{TOKEN}\.json", claim), "invalid signer snapshot claim")
    msi = f"msi-job/signed-msi/{name}"
    checksum = "msi-job/signed-msi.sha256"
    attestation = local(attempt / checksum, private=False).read_bytes()
    snapshot = {msi: sha(local(attempt / msi, private=False)), checksum: hashlib.sha256(attestation).hexdigest(),
                claim: sha(local(attempt / claim))}
    require(seal == {"claim": claim, "files": snapshot} and snapshot[msi] == signed
            and attestation.strip() == signed.encode("ascii"), "signed MSI differs from the kit's signer snapshot")
