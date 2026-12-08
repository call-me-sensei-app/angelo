# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Producer-bound ordinary Windows evidence. The shell owns the VM operation guard."""

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import uuid
from pathlib import Path

CONTEXT = ("mode", "request", "boot_nonce", "boot_id", "source_commit",
           "lease_generation", "candidate_commit", "candidate_sha256")
GEN = r"[1-9][0-9]*"
TICKET = r"[0-9a-f]{32}"
SHA = r"[0-9a-f]{64}"
REV = r"[0-9a-f]{40}"
NONCE = rf"[0-9]+-[0-9]+-{TICKET}"
BOOT = r"[1-9][0-9]{14,18}"
PIN = rf"{BOOT}\|{GEN}\|{TICKET}\|{SHA}"
MODE = {"release": "release", "t4-desktop": "gui", "t4-system": "none"}
REVISION_KEY = "angelo-ordinary-terminal-schema"
RELEASE_ARTIFACTS = ("release_manifest", "release_results", "msi")
T4_FILES = ("gui-summary.json", "gui-summary.txt", "summary.json", "summary.txt", "gpu-backend.json")
EVIDENCE_ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.CalledProcessError)


class Unavailable(ValueError):
    pass


class Pending(Unavailable):
    pass


def require(condition, message):
    if not condition:
        raise Unavailable(message)


def matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def unique(pairs):
    record = dict(pairs)
    require(len(record) == len(pairs), "duplicate JSON key")
    return record


def canonical(record):
    return json.dumps(record, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def decode(raw):
    record = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(record, dict) and canonical(record) == raw, "noncanonical proof record")
    return record


def hash_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def read_file(path, *, digest=False):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), f"not a regular file: {path.name}")
        if digest:
            sha = hashlib.sha256()
            for block in iter(lambda: stream.read(8 << 20), b""):
                sha.update(block)
            return sha.hexdigest()
        return stream.read()


def retain(path, raw):
    if path.exists() or path.is_symlink():
        require(read_file(path) == raw, f"retained {path.name} differs")
        return
    with tempfile.TemporaryDirectory(dir=path.parent) as temporary:
        staged = Path(temporary) / "capture"
        with staged.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(staged, path)


def descriptor(record):
    require(isinstance(record, dict) and tuple(record) == ("generation", "ticket", "sha256")
            and matches(GEN, record["generation"]) and matches(TICKET, record["ticket"])
            and matches(SHA, record["sha256"]), "invalid publication descriptor")
    return record


class Proof:
    def __init__(self, project, zone, vm, bucket, lock, lease, nonce, commit, directory, call=None, *,
                 authority=None):
        self.zone, self.vm, self.bucket = zone, vm, bucket
        self.directory = Path(directory)
        self.call = call or (lambda *args: subprocess.check_output(
            ("gcloud", f"--project={project}", *args),
            stderr=subprocess.STDOUT if args[:2] in {("storage", "ls"), ("storage", "cp")} else None))
        require(matches(NONCE, nonce) and matches(REV, commit) and matches(GEN, lease)
                and matches(r"[a-z0-9._-]+", bucket)
                and matches(r"cut220-[A-Za-z0-9._-]{1,53} [0-9]+ [^\s|]+", lock), "invalid owner identity")
        instance = json.loads(self.call("compute", "instances", "describe", vm, f"--zone={zone}", "--format=json"),
                              object_pairs_hook=unique)
        rows = instance["metadata"]["items"]
        items = {row["key"]: row["value"] for row in rows}
        require(len(items) == len(rows) and instance["name"] == vm
                and instance["zone"].endswith(f"/zones/{zone}")
                and instance["selfLink"].endswith(f"/projects/{project}/zones/{zone}/instances/{vm}")
                and (items.get("angelo-bucket") or f"{project}-{vm}") == bucket
                and items.get("angelo-lock") == lock and items.get("angelo-lock-generation") == lease
                and items.get("angelo-src-nonce") == nonce and items.get("angelo-src-commit") == commit
                and not items.get("angelo-dispatch-failed") and not items.get("angelo-named-t4-command"),
                "wrong live ordinary owner")
        mode, candidate, sha = items.get("angelo-ordinary-proof", "").split("|")
        require(mode in MODE and items.get("angelo-stages") == MODE[mode]
                and items.get("enable-guest-attributes") == "TRUE" and matches(REV, candidate)
                and ((mode == "release" and candidate == commit and sha == "-")
                     or (mode != "release" and matches(SHA, sha))), "wrong ordinary boot profile")
        self.expected = {"mode": mode, "request": lock.split(" ")[0], "boot_nonce": nonce,
                         "source_commit": commit, "lease_generation": lease, "candidate_commit": candidate}
        self.candidate_sha, self.status, self.items = sha, instance["status"], items
        revision = items.get(REVISION_KEY, "-")
        require(revision in ("-", "2"), "unknown ordinary terminal revision")
        self.revision = 2 if revision == "2" else 1
        self.identity, self.authority = (project, zone, vm, str(instance.get("id", "")), bucket, lock), authority
    def authenticate(self, operation, *evidence):
        require(self.revision == 2 and self.authority is not None and matches(GEN, self.identity[3]),
                "revised terminal and independent authority are unavailable")
        scope = (*self.identity, tuple(self.context.items()), self.revision)
        result = self.authority(operation, scope, *evidence)
        if operation == "finish_anchor":
            require(isinstance(result, bytes), "durable finish anchor is unavailable")
        else:
            require(result is True, f"unproven {operation}")
        return result

    def save(self, name, raw):
        self.directory.mkdir(mode=0o700, exist_ok=True)
        require(not self.directory.is_symlink() and self.directory.is_dir(), "invalid capture directory")
        retain(self.directory / name, raw)
    def saved(self, name):
        require(self.directory.is_dir() and not self.directory.is_symlink(), "invalid capture directory")
        return read_file(self.directory / name)
    def attribute(self, kind):
        key = self.expected["boot_nonce"] + "-" + kind
        rows = json.loads(self.call("compute", "instances", "get-guest-attributes", self.vm,
                                    f"--zone={self.zone}", f"--query-path=angelo-ordinary-v1/{key}", "--format=json"),
                          object_pairs_hook=unique)
        if rows == []:
            raise Pending(f"producer {kind} is not yet available")
        require(isinstance(rows, list) and len(rows) == 1 and rows[0]["namespace"] == "angelo-ordinary-v1"
                and rows[0]["key"] == key and isinstance(rows[0]["value"], str), "invalid producer attribute")
        return rows[0]["value"].encode("ascii")
    def ready(self, live, *, authenticate=False):
        raw = self.attribute("ready") if live else self.saved("ready.json")
        record = decode(raw)
        require(tuple(record) == ("schema", "kind", *CONTEXT) and type(record["schema"]) is int
                and record["schema"] == 1 and record["kind"] == "ready"
                and all(record[key] == value for key, value in self.expected.items())
                and matches(BOOT, record["boot_id"]) and matches(SHA, record["candidate_sha256"])
                and (self.candidate_sha == "-" or record["candidate_sha256"] == self.candidate_sha),
                "readiness is for a different owner, candidate or boot")
        if live:
            self.save("ready.json", raw)
        self.context = {key: record[key] for key in CONTEXT}
        self.root = f'gs://{self.bucket}/ordinary-proof/v1/{record["boot_nonce"]}/{record["boot_id"]}'
        if authenticate:
            self.authenticate("producer", "ready", None, raw)
        return raw.decode("ascii")
    def header(self, kind, raw, keys, *, schema=1):
        record = decode(raw)
        expected = {"schema": schema, "kind": kind, **self.context}
        require(tuple(record) == (*expected, *keys) and type(record["schema"]) is int
                and all(record[name] == value for name, value in expected.items()), f"wrong {kind} context")
        return record
    def describe(self, uri):
        raw = self.call("storage", "objects", "describe", uri, "--raw", "--format=json")
        record = json.loads(raw, object_pairs_hook=unique)
        exact = f'gs://{record["bucket"]}/{record["name"]}'
        generation = str(record["generation"])
        require(matches(GEN, generation) and uri in (exact, f"{exact}#{generation}")
                and record.get("contentEncoding", "") in ("", "identity"), "wrong object description")
        return record, generation
    def ticket_generation(self, uri, ticket):
        record, generation = self.describe(uri)
        require(str(record["metageneration"]) == "1" and record["metadata"].get("angelo-proof-ticket") == ticket,
                "publication origin did not match")
        return generation
    def object(self, name, pin, *, uri=None, ticketed=True, download=None):
        uri = uri or f"{self.root}/{name}"
        generation = pin["generation"]
        if not ticketed:
            require(matches(GEN, generation) and matches(SHA, pin["sha256"]), "invalid legacy manifest pin")
            describe = lambda url: self.describe(url)[1]
        else:
            descriptor(pin)
            describe = lambda url: self.ticket_generation(url, pin["ticket"])
        qualified = f"{uri}#{generation}"
        require(describe(uri) == describe(qualified) == generation, "live publication changed")
        if download is None:
            raw = self.call("storage", "cat", qualified)
            digest = hash_bytes(raw)
        else:
            self.call("storage", "cp", "--quiet", qualified, str(download))
            raw, digest = None, read_file(download, digest=True)
        require(digest == pin["sha256"] and describe(uri) == generation, "publication readback changed")
        return raw
    def pin_text(self, record):
        descriptor(record)
        return "|".join((self.context["boot_id"], *record.values()))
    def parse_pin(self, value):
        require(matches(PIN, value) and value.split("|")[0] == self.context["boot_id"], "wrong producer boot pin")
        return dict(zip(("generation", "ticket", "sha256"), value.split("|")[1:]))

    def anchored(self, kind, live, *, authenticate=False, recovered=None):
        name = f"{kind}.anchor"
        raw = recovered if recovered is not None else self.attribute(kind) if live else self.saved(name)
        pin = self.parse_pin(raw.decode("ascii"))
        body = self.object(f"{kind}.json", pin)
        if live:
            try:
                same = self.attribute(kind) == raw
            except Pending as error:
                raise Unavailable("producer anchor disappeared during readback") from error
            require(same, "producer anchor changed during readback")
        if live or recovered is not None:
            self.save(name, raw)
        self.save(f"{kind}.json", body)
        if authenticate:
            self.authenticate("producer", kind, raw, body)
        return pin, body

    def send(self, file, reconcile):
        self.authenticate("controller", "angelo-ordinary-command", None)
        current = self.items.get("angelo-ordinary-command")
        require(current == "-" or (reconcile and matches(PIN, current)), "the boot already has an admission")
        uri = f"{self.root}/command.ps1"
        if reconcile:
            raw = self.saved("submitted-command.ps1")
            intent = decode(self.saved("command.intent"))
            require(tuple(intent) == ("uri", "ticket", "sha256") and intent["uri"] == uri
                    and matches(TICKET, intent["ticket"]) and intent["sha256"] == hash_bytes(raw),
                    "wrong command intent for reconciliation")
            ticket = intent["ticket"]
            try:
                generation = self.saved("command.generation").decode("ascii")
            except FileNotFoundError as error:
                raise Unavailable("original command creation is unconfirmed") from error
        else:
            require(not (self.directory / "command.intent").exists(), "reconcile the existing command intent")
            raw = read_file(Path(file))
            self.save("submitted-command.ps1", raw)
            ticket = uuid.uuid4().hex
            self.save("command.intent", canonical({"uri": uri, "ticket": ticket, "sha256": hash_bytes(raw)}))
            output = self.call("storage", "cp", "--quiet", "--if-generation-match=0", "--print-created-message",
                               f"--custom-metadata=angelo-proof-ticket={ticket}",
                               str(self.directory / "submitted-command.ps1"), uri)
            creates = [line for line in output.decode("utf-8").splitlines() if line.startswith("Created:")]
            match = re.fullmatch(rf"Created: {re.escape(uri)}#({GEN})", creates[0]) if len(creates) == 1 else None
            require(match is not None, "ambiguous create. Reconcile the original command intent")
            generation = match[1]
            self.save("command.generation", generation.encode("ascii"))
        pin = {"generation": generation, "ticket": ticket, "sha256": hash_bytes(raw)}
        require(self.object("command.ps1", pin) == raw, "submitted command bytes changed")
        require(current in ("-", self.pin_text(pin)), "existing admission differs from the original write")
        self.authenticate("controller", "angelo-ordinary-command", self.pin_text(pin))
        self.save("command.admission", self.pin_text(pin).encode("ascii"))
        return self.pin_text(pin)

    def execution(self, live, *, authenticate=False, archive_only=False):
        pin, raw = self.anchored("execution", live, authenticate=authenticate)
        record = self.header("execution", raw, ("command", "log", "exit", "exit_code", "timed_out", "freeze"))
        command = descriptor(record["command"])
        admission = self.pin_text(command)
        log = self.object("command.log", record["log"])
        self.save("command.log", log)
        result = self.object("command.exit", record["exit"])
        self.save("command.exit", result)
        submitted = self.object("command.ps1", command)
        if archive_only:
            self.save("command.ps1", submitted)
        else:
            require(self.items.get("angelo-ordinary-command") == admission
                    and self.saved("command.admission") == admission.encode("ascii")
                    and self.saved("submitted-command.ps1") == submitted, "different command admission or bytes")
        if authenticate:
            self.authenticate("controller", "angelo-ordinary-command", admission)
        require(type(record["exit_code"]) is int and type(record["timed_out"]) is bool
                and result == f'{record["exit_code"]}\n'.encode("ascii"), "invalid raw child exit")
        require(record["exit_code"] == 0 and not record["timed_out"], "checked child failed or timed out")
        if self.context["mode"] == "release":
            self.freeze(record["freeze"], command, log)
        else:
            require(record["freeze"] is None, "T4 supplied release freeze evidence")
        return pin

    def freeze(self, pin, command, log):
        raw = self.object("freeze.json", pin)
        record = self.header("freeze", raw, ("command", "manifest", "raw_manifest"))
        manifest = record["manifest"]
        require(descriptor(record["command"]) == command and isinstance(manifest, dict)
                and tuple(manifest) == ("generation", "sha256"), "wrong freeze command or manifest")
        returned = self.object("freeze-manifest.json", record["raw_manifest"])
        self.save("freeze.json", raw)
        self.save("freeze-manifest.json", returned)
        if self.revision == 2:
            self.check_freeze_transcript(log, manifest)
        legacy = f'gs://{self.bucket}/frozen/{self.context["source_commit"]}/manifest.json'
        require(self.object("manifest.json", manifest, uri=legacy, ticketed=False) == returned,
                "returned manifest differs from the freeze")
        parsed = json.loads(returned, object_pairs_hook=unique)
        require(parsed["commit"] == self.context["source_commit"]
                and parsed["msi"]["sha256"] == self.context["candidate_sha256"], "wrong frozen candidate")
    def check_freeze_transcript(self, raw, manifest):
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        lines = raw.decode(encoding, errors="replace").splitlines()
        labels = (r"sum (.*)  manifest\.json", r"freeze manifest (.*)", r"PASS freeze: (.*)")
        matches_by_label = [[(i, match[1]) for i, line in enumerate(lines)
                             if (match := re.fullmatch(rf"\[[0-9:]+\] {label}", line))]
                            for label in labels]
        require(all(len(found) == 1 for found in matches_by_label), "ambiguous freeze transcript")
        (sum_at, digest), (manifest_at, pin), (pass_at, returned) = (found[0] for found in matches_by_label)
        require(sum_at < manifest_at < pass_at and digest == manifest["sha256"]
                and pin == f'{manifest["generation"]} {digest}'
                and returned == f'gs://{self.bucket}/frozen/{self.context["source_commit"]}/',
                "freeze transcript does not bind the shared generation and digest")

    def terminal(self, live, execution, *, authenticate=False):
        pin, raw = self.anchored("terminal", live, authenticate=authenticate)
        fields = ("validate_exit", "desktop", "release_confirmed", "execution", "done")
        if self.revision == 2:
            fields += ("artifacts",)
        record = self.header("terminal", raw, fields, schema=self.revision)
        desktop = "complete" if self.context["mode"] == "t4-desktop" else "not-requested"
        committed = descriptor(record["execution"])
        require(type(record["validate_exit"]) is int and record["validate_exit"] == 0
                and record["desktop"] == desktop and record["release_confirmed"] is True
                and ((execution is None and not authenticate) or committed == execution)
                and self.items.get("angelo-ordinary-release") == self.pin_text(committed),
                "bootstrap or desktop did not settle")
        if authenticate:
            self.authenticate("controller", "angelo-ordinary-release", self.pin_text(committed))
        done = self.object("DONE", record["done"], uri=f"gs://{self.bucket}/result/DONE")
        self.save("DONE", done)
        require(done == b"validate exit code: 0\r\n", "bootstrap DONE failed")
        if self.revision == 2:
            self.artifacts(record["artifacts"])
        return self.pin_text(pin)

    def artifacts(self, artifacts):
        mode = self.context["mode"]
        require(isinstance(artifacts, dict) and tuple(artifacts) ==
                (RELEASE_ARTIFACTS if mode == "release" else ("t4_inventory",)), "wrong terminal artifact set")
        if mode == "release":
            root = f"gs://{self.bucket}/result/release"
            name = "angelo-release-build.json"
            manifest = self.object(name, artifacts["release_manifest"], uri=f"{root}/{name}")
            self.save(name, manifest)
            build = json.loads(manifest, object_pairs_hook=unique)
            msi = build["msi"]
            require(build["source_commit"] == self.context["source_commit"]
                    and matches(r"[A-Za-z0-9_][A-Za-z0-9._-]*\.msi", msi["name"])
                    and msi["sha256"] == self.context["candidate_sha256"] == artifacts["msi"]["sha256"],
                    "release artifacts do not bind the candidate")
            name = "release-results.json"
            self.save(name, self.object(name, artifacts["release_results"], uri=f"{root}/{name}"))
            self.save_msi(root, msi["name"], artifacts["msi"])
            return
        tag = f't4-gpu-{self.context["request"]}'
        root = f'gs://{self.bucket}/cmd-out/{tag}-{self.context["source_commit"][:12]}'
        name = "t4-artifacts.json"
        raw = self.object(name, artifacts["t4_inventory"], uri=f"{root}/{name}")
        self.save(name, raw)
        inventory = json.loads(raw, object_pairs_hook=unique)
        files = inventory["files"]
        require(type(inventory["schema"]) is int and inventory["schema"] == 1
                and inventory["commit"] == self.context["source_commit"] and inventory["tag"] == tag
                and isinstance(files, dict) and set(files) == set(T4_FILES)
                and all(matches(SHA, sha) for sha in files.values()), "wrong T4 inventory")
        for name in T4_FILES:
            uri = f"{root}/{name}"
            raw = self.object(name, {"generation": self.describe(uri)[1], "sha256": files[name]},
                              uri=uri, ticketed=False)
            self.save(name, raw)
            if name == "gpu-backend.json":
                require(json.loads(raw, object_pairs_hook=unique)["backend"] == "VULKAN", "T4 did not draw with Vulkan")
    def save_msi(self, root, name, pin):
        path = self.directory / name
        with tempfile.TemporaryDirectory(dir=self.directory) as temporary:
            staged = Path(temporary) / name
            self.object(name, pin, uri=f"{root}/{name}", download=staged)
            if path.exists() or path.is_symlink():
                require(read_file(path, digest=True) == pin["sha256"], "retained MSI differs")
            else:
                os.link(staged, path)
    def finish_consumed(self, live, terminal, *, authenticate=False):
        recovered = None
        if authenticate and not live and not (self.directory / "finish_consumed.anchor").exists():
            recovered = self.authenticate("finish_anchor", terminal)
        pin, raw = self.anchored("finish_consumed", live, authenticate=authenticate, recovered=recovered)
        record = self.header("finish_consumed", raw, ("terminal", "authorization"), schema=2)
        require(self.pin_text(record["terminal"]) == terminal == record["authorization"]
                and self.items.get("angelo-ordinary-finish") == terminal, "wrong finish consumption")
        if authenticate:
            self.authenticate("controller", "angelo-ordinary-finish", terminal)
        return self.pin_text(pin)
    def final(self):
        require(not self.failed(), "bootstrap FAILED is present")
        terminal = self.terminal(False, self.execution(False, authenticate=True), authenticate=True)
        consumed = self.finish_consumed(False, terminal, authenticate=True)
        self.authenticate("shutdown", terminal, consumed)
        require(not self.failed(), "bootstrap FAILED is present")
        return terminal
    def failed(self):
        uri = f"gs://{self.bucket}/result/FAILED"
        try:
            listed = self.call("storage", "ls", uri)
        except subprocess.CalledProcessError as error:
            if error.output == b"ERROR: (gcloud.storage.ls) One or more URLs matched no objects.\n":
                return False
            raise
        require(listed.splitlines() == [uri.encode()], "invalid FAILED listing")
        return True


def archive(proof, live):
    issues = []
    try:
        proof.ready(live)
    except EVIDENCE_ERRORS:
        issues.append("ready")
    operations = (
        ("execution", lambda: proof.execution(live, archive_only=True)),
        ("terminal", lambda: proof.terminal(live, None)),
        ("finish_consumed", lambda: proof.finish_consumed(live, proof.items["angelo-ordinary-finish"])),
    )
    for name, operation in (() if issues else operations[:2] if proof.revision == 1 else operations):
        try:
            operation()
        except EVIDENCE_ERRORS:
            issues.append(name)
    for name in ("DONE", "FAILED"):
        uri = f"gs://{proof.bucket}/result/{name}"
        try:
            generation = proof.describe(uri)[1]
            raw = proof.call("storage", "cat", f"{uri}#{generation}")
            require(proof.describe(uri)[1] == generation, "diagnostic generation changed")
            proof.save(f"observed-{name}.{generation}", raw)
        except EVIDENCE_ERRORS:
            if name == "DONE" and "terminal" not in issues:
                issues.append(name)
    return "held ordinary archive" + (f' (incomplete: {", ".join(issues)})' if issues else "")


def main(args, *, authority=None, instance=None):
    action, project, zone, vm, bucket, lock, lease, nonce, commit, directory, *rest = args
    require(action == "archive" or authority is not None, "independent authority is unavailable")
    proof = Proof(project, zone, vm, bucket, lock, lease, nonce, commit, directory, authority=authority)
    if action == "archive":
        require(proof.status in ("RUNNING", "TERMINATED", "STOPPED"), "wrong VM power state")
        return archive(proof, proof.status == "RUNNING")
    live = action != "verify"
    require(proof.status == "RUNNING" if live else proof.status in ("TERMINATED", "STOPPED"), "wrong VM power state")
    if instance is not None:
        require(matches(GEN, instance) and instance == proof.identity[3] and proof.revision == 2,
                "guarded instance or negotiated terminal revision changed")
        authority.bind(proof)
    ready = proof.ready(live, authenticate=True)
    if action == "ready":
        return ready
    if action in ("send", "reconcile-send"):
        return proof.send(rest[0] if rest else None, action == "reconcile-send")
    if action == "verify":
        return proof.final()
    execution = proof.execution(True, authenticate=True)
    if action in ("execution", "release"):
        pin = proof.pin_text(execution)
    else:
        require(action in ("terminal", "ack", "consumed") and not proof.failed(), "terminal operation unavailable")
        pin = proof.terminal(True, execution, authenticate=True)
        if action == "consumed":
            return proof.finish_consumed(True, pin, authenticate=True)
    if key := {"release": "angelo-ordinary-release", "ack": "angelo-ordinary-finish"}.get(action):
        proof.authenticate("controller", key, pin)
    return pin
