# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Validate the signing witness bytes independently of queue transport."""

import re

DIGEST = r"[0-9a-f]{64}"
GENERATION = r"[1-9][0-9]*"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def log_witness(log, status, req, name, token):
    def decode(raw):
        return raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig", errors="replace")

    require(decode(status) in ("0", "0\n", "0\r\n"), "original queue exit was not zero")
    lines = [re.sub(r"^\[[0-9]{2}:[0-9]{2}:[0-9]{2}\] ", "", line)
             for line in decode(log).splitlines()]
    begins = [i for i, line in enumerate(lines) if line.startswith("TRANSFER ")]
    ends = [i for i, line in enumerate(lines) if line.startswith("TRANSFER-EXIT ")]
    passes = [i for i, line in enumerate(lines) if line.startswith("PASS ")]
    artifacts = [i for i, line in enumerate(lines) if line.startswith("ARTIFACT ")]
    require(all(len(items) == 1 for items in (begins, ends, passes, artifacts))
            and begins[0] < artifacts[0] < passes[0] < ends[0]
            and lines[begins[0]] == f"TRANSFER {token} {req['input_sha256']}"
            and lines[ends[0]] == f"TRANSFER-EXIT {token} 0"
            and not any(line.startswith(("FAIL ", "FAIL:", "TIMED OUT ", "NOT RUN:")) for line in lines),
            "original queue log lacks one ordered, successful transfer witness")
    match = re.fullmatch(r"ARTIFACT (" + re.escape(req["uri"]) + f"#{GENERATION}) sha256 ({DIGEST})",
                         lines[artifacts[0]])
    require(match, "ARTIFACT does not name the exact output generation and digest")
    artifact, digest = match.groups()
    signed = req["signed_msi_sha256"]
    verdicts = {
        "bp": f"PASS bp: {name} {signed} receipt -> {artifact} sha256 {digest}",
        "rec": f"PASS rec: {name} {signed} signing record -> {req['uri']}",
        "verify": "PASS verify: the signed MSI differs from the gated unsigned MSI by signatures alone",
    }
    require(lines[passes[0]] == verdicts[req["label"]], "producer verdict differs from the exact signing witness")
    return artifact, digest


def validate_output(doc, req, name, gated):
    label, signed = req["label"], req["signed_msi_sha256"]
    if label == "verify":
        require(doc["commit"] == req["cut"] and doc["unsigned_msi_sha256"] == gated
                and doc["signed_msi_sha256"] == signed and gated != signed
                and all(key in doc for key in ("files", "tables", "summary", "streams")),
                "verify.json does not bind the cut, gated MSI and signed MSI")
    else:
        require(doc["sha256"] == signed and doc["installer"] == name, "witness describes different MSI bytes")
        if label == "bp":
            require(doc["kind"] == "angelo-builder-paths" and type(doc["hits"]) is int and doc["hits"] == 0
                    and type(doc["files"]) is int and doc["files"] > 0 and re.fullmatch(DIGEST, doc["allow_sha256"]),
                    "builder paths witness does not prove a clean scan")
        else:
            require(doc["kind"] == "angelo-msi-signing-1" and doc["signing"] == "signed",
                    "incorrect publisher signing witness")
