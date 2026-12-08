# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Operator-side authority transport for the guarded ordinary proof CLI."""

import base64
from importlib.util import module_from_spec, spec_from_file_location
import os
import socket
import sys
from pathlib import Path

# The shell uses isolated Python. Load the one sibling without adding a module search path.
spec = spec_from_file_location("windows_ordinary_proof", Path(__file__).with_name("windows_ordinary_proof.py"))
wire = module_from_spec(spec)
spec.loader.exec_module(wire)

CONTROLLER_KEYS = ("angelo-ordinary-command", "angelo-ordinary-release", "angelo-ordinary-finish")
RESPONSE_LIMIT = 1 << 20


def encoded(raw):
    return None if raw is None else base64.b64encode(raw).decode("ascii")


def decoded(value):
    wire.require(isinstance(value, str) and value, "empty ordinary authority evidence")
    raw = base64.b64decode(value, validate=True)
    wire.require(encoded(raw) == value, "noncanonical ordinary authority evidence")
    return raw


class AuthorityPeer:
    def __init__(self, channel, action=None):
        self.channel = channel
        self.action = action
        self.proof = None

    def request(self, operation, **fields):
        query = wire.canonical({"schema": 1, "operation": operation, **fields}) + b"\n"
        try:
            self.channel.sendall(query)
            with self.channel.makefile("rb", buffering=0) as stream:
                raw = stream.readline(RESPONSE_LIMIT + 1)
            wire.require(len(raw) <= RESPONSE_LIMIT and raw.endswith(b"\n"), "incomplete ordinary authority response")
            response = wire.decode(raw[:-1])
            wire.require(tuple(response) == ("schema", "accepted", "evidence") and type(response["schema"]) is int
                         and response["schema"] == 1 and type(response["accepted"]) is bool,
                         "invalid ordinary authority response")
        except wire.EVIDENCE_ERRORS:
            # Invalidate all inherited copies so a late reply cannot authorize a later request.
            try:
                self.channel.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            raise
        wire.require(response["accepted"], f"ordinary authority peer refused {operation}")
        return response["evidence"]

    def accept(self, operation, **fields):
        wire.require(self.request(operation, **fields) is None, "unexpected ordinary authority response")

    def bind(self, proof):
        project, zone, vm, instance_id, bucket, lock = proof.identity
        owner = {"project": project, "zone": zone, "vm": vm, "lock": lock,
                 "commit": proof.expected["source_commit"], "source_nonce": proof.expected["boot_nonce"]}
        self.scope = {"owner": owner, "bucket": bucket, "instance_id": instance_id,
                      "terminal_schema": proof.revision}
        self.accept("bind", scope=self.scope, action=self.action, expected=proof.expected,
                    candidate_sha256=proof.candidate_sha)
        self.proof = proof

    def statement(self, kind, **commitment):
        return wire.canonical({"schema": 1, "kind": kind, **self.scope, **self.proof.context, **commitment})

    def attest(self, kind, statement, *, anchor=None, record=None):
        name = f"{kind}.attestation"
        operands = {"scope": self.scope, "kind": kind, "statement": encoded(statement),
                    "anchor": encoded(anchor), "record": encoded(record), "live": self.action != "verify"}
        try:
            raw = self.proof.saved(name)
        except FileNotFoundError:
            wire.require(self.action != "verify" or kind in ("finish_producer", "finish_consumed"),
                         f"missing original ordinary {kind} attestation")
            raw = decoded(self.request("collect", **operands))
        wire.require(raw, f"empty ordinary {kind} attestation")
        self.accept("verify", **operands, evidence=encoded(raw))
        self.proof.save(name, raw)
        return raw

    def controller(self, key, value):
        wire.require(key in CONTROLLER_KEYS, "unknown ordinary controller key")
        kind = key.removeprefix("angelo-ordinary-") + ("_authority" if value is None else "_authorized")
        commitment = {"metadata_key": key, "metadata_value": value}
        if key == CONTROLLER_KEYS[2]:
            commitment = {"terminal": value, **commitment}
        self.attest(kind, self.statement(kind, **commitment))

    def producer(self, kind, anchor, record):
        if kind == "ready":
            self.attest("controller", self.statement("controller", keys=list(CONTROLLER_KEYS)))
            commitment = {"sha256": wire.hash_bytes(record)}
        else:
            commitment = {kind: anchor.decode("ascii")}
        claim = "finish_producer" if kind == "finish_consumed" else kind
        self.attest(claim, self.statement(claim, **commitment), anchor=anchor, record=record)
        if kind == "ready":
            self.proof.save("instance-id", self.scope["instance_id"].encode("ascii"))

    def shutdown(self, terminal, consumed):
        finish = {"terminal": terminal, "metadata_key": CONTROLLER_KEYS[2], "metadata_value": terminal}
        authorization = self.statement("finish_authorized", **finish)
        evidence = self.proof.saved("finish_authorized.attestation")
        raw = self.proof.saved("finish_consumed.json")
        anchor = self.proof.saved("finish_consumed.anchor")
        wire.require(anchor == consumed.encode("ascii") and wire.hash_bytes(raw) == self.proof.parse_pin(consumed)["sha256"],
                     "native shutdown differs from the verified finish bytes")
        statement = self.statement("finish_consumed", terminal=terminal, finish_consumed=consumed,
                                   finish_consumed_sha256=wire.hash_bytes(raw), metadata_key=CONTROLLER_KEYS[2],
                                   metadata_value=terminal, authorization_sha256=wire.hash_bytes(authorization),
                                   authority_evidence_sha256=wire.hash_bytes(evidence))
        witness = self.attest("finish_consumed", statement, anchor=anchor, record=raw)
        wire.require(witness != evidence, "native shutdown reused the controller authorization witness")

    def __call__(self, operation, scope, *evidence):
        wire.require(scope == (*self.proof.identity, tuple(self.proof.context.items()), self.proof.revision),
                     "ordinary authority scope changed")
        if operation == "finish_anchor":
            return decoded(self.request("recover_finish_anchor", scope=self.scope,
                                        context=self.proof.context, terminal=evidence[0]))
        checks = {"producer": self.producer, "controller": self.controller, "shutdown": self.shutdown}
        checks[operation](*evidence)
        return True


def channel_descriptor(value):
    wire.require(wire.matches(r"[1-9][0-9]*", value) and int(value) >= 3, "invalid ordinary authority descriptor")
    fd = int(value)
    os.set_inheritable(fd, False)
    channel = socket.socket(fileno=fd)
    try:
        wire.require(channel.family == socket.AF_UNIX and channel.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE)
                     == socket.SOCK_STREAM, "ordinary authority needs a connected local stream")
        channel.getpeername()
        channel.settimeout(10)
        return channel
    except wire.EVIDENCE_ERRORS:
        channel.close()
        raise


def main(args):
    if args[:1] == ["--authority-preflight"]:
        _, fd = args
        with channel_descriptor(fd) as channel:
            AuthorityPeer(channel).accept("preflight")
        return
    if args[:1] == ["archive"]:
        print(wire.main(args))
        return
    option, fd, instance, action, *owner = args
    wire.require(option == "--authority-fd" and action in
                 ("ready", "send", "reconcile-send", "execution", "release", "terminal", "ack", "consumed", "verify"),
                 "explicit ordinary authority and a proof action are required")
    with channel_descriptor(fd) as channel:
        peer = AuthorityPeer(channel, action)
        print(wire.main([action, *owner], authority=peer, instance=instance))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except wire.Pending as error:
        print(f"Pending: {error}", file=sys.stderr)
        sys.exit(4)
    except wire.EVIDENCE_ERRORS as error:
        print(f"Ordinary Windows proof unavailable: {error}", file=sys.stderr)
        sys.exit(3)
