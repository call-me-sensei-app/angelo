# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local ordinary Windows proof contracts with separate fake Compute and storage transports."""

import suite_isolation  # noqa: F401

import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from host_test_policy import environment_skip, required_skip

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2] / "scripts/angelo"
READY = HERE / "fixtures/windows_ordinary_proof/ready.json"
SPEC = importlib.util.spec_from_file_location("windows_ordinary_proof", SCRIPTS / "windows_ordinary_proof.py")
WIRE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WIRE)
MISSING = b"ERROR: (gcloud.storage.ls) One or more URLs matched no objects.\n"


class FakeCloud:
    def __init__(self):
        self.ready = json.loads(READY.read_bytes())
        r = self.ready
        self.project, self.zone, self.vm, self.bucket = "sample-project", "zone-a", "gpu-vm", "sample-bucket"
        self.lock = r["request"] + " 10 sender"
        self.objects = {}
        self.attrs = {"ready": READY.read_bytes()}
        self.status = "RUNNING"
        self.create_calls = 0
        self.lost_create_reply = False
        self.fail_qualified_read = False
        self.attestations = set()
        self.controller = True
        self.native_shutdown = None
        self.finish_anchor = None
        self.metadata = {
            "angelo-bucket": self.bucket, "angelo-lock": self.lock, "angelo-lock-generation": r["lease_generation"],
            "angelo-src-commit": r["source_commit"], "angelo-src-nonce": r["boot_nonce"],
            "enable-guest-attributes": "TRUE", "angelo-stages": "gui",
            "angelo-ordinary-proof": f't4-desktop|{r["candidate_commit"]}|{r["candidate_sha256"]}',
            "angelo-ordinary-command": "-", "angelo-ordinary-release": "-", "angelo-ordinary-finish": "-",
            "angelo-ordinary-terminal-schema": "2",
        }

    def proof(self, directory, *, authenticated=True):
        r = self.ready
        return WIRE.Proof(self.project, self.zone, self.vm, self.bucket, self.lock, r["lease_generation"],
                          r["boot_nonce"], r["source_commit"], directory, self,
                          authority=self.authority if authenticated else None)

    def authority(self, operation, scope, *evidence):
        if scope != (self.project, self.zone, self.vm, "819", self.bucket, self.lock,
                     tuple((key, self.ready[key]) for key in WIRE.CONTEXT), 2):
            return False
        if operation == "producer":
            return evidence in self.attestations
        if operation == "controller":
            return self.controller
        if operation == "finish_anchor":
            return self.finish_anchor
        if operation == "shutdown":
            return evidence == self.native_shutdown
        raise AssertionError(operation)

    def publication(self, uri, raw, generation=None, ticket=None):
        generation = generation or str(len(self.objects) + 50)
        ticket = ticket or f"{int(generation):032x}"
        self.objects[uri] = (generation, ticket, raw)
        return dict(generation=generation, ticket=ticket, sha256=WIRE.hash_bytes(raw))

    def __call__(self, *args):
        if args[:3] == ("compute", "instances", "describe"):
            return WIRE.canonical({"name": self.vm, "zone": f"/zones/{self.zone}",
                                   "selfLink": f"/projects/{self.project}/zones/{self.zone}/instances/{self.vm}",
                                   "id": "819",
                                   "status": self.status, "metadata": {"items": [
                                       {"key": key, "value": value} for key, value in self.metadata.items()]}})
        if args[:3] == ("compute", "instances", "get-guest-attributes"):
            namespace, key = args[5].split("=", 1)[1].split("/")
            raw = self.attrs.get(key.removeprefix(self.ready["boot_nonce"] + "-"))
            return json.dumps([] if raw is None else [
                {"namespace": namespace, "key": key, "value": raw.decode("ascii")}]).encode()
        if args[:2] == ("storage", "cp") and "--if-generation-match=0" in args:
            self.create_calls += 1
            uri = args[-1]
            if uri in self.objects:
                raise AssertionError("attempted a second create")
            ticket = next(a.rsplit("=", 1)[1] for a in args if a.startswith("--custom-metadata="))
            pin = self.publication(uri, Path(args[-2]).read_bytes(), ticket=ticket)
            if self.lost_create_reply:
                raise subprocess.CalledProcessError(1, args)
            return f'Created: {uri}#{pin["generation"]}\n'.encode()
        if args[:2] == ("storage", "ls"):
            if args[-1] not in self.objects:
                raise subprocess.CalledProcessError(1, args, output=MISSING)
            return (args[-1] + "\n").encode()
        url = args[3] if args[1] in ("objects", "cp") else args[2]
        uri, _, selected = url.partition("#")
        if uri not in self.objects:
            raise WIRE.Unavailable("missing object")
        generation, ticket, raw = self.objects[uri]
        if selected and selected != generation:
            raise subprocess.CalledProcessError(1, args)
        if args[:3] == ("storage", "objects", "describe"):
            bucket, name = uri.removeprefix("gs://").split("/", 1)
            return WIRE.canonical(dict(bucket=bucket, name=name, generation=generation, metageneration="1",
                                       metadata={"angelo-proof-ticket": ticket}))
        if args[:2] == ("storage", "cp"):
            Path(args[-1]).write_bytes(raw)
            return b""
        if args[:2] == ("storage", "cat"):
            if self.fail_qualified_read:
                raise subprocess.CalledProcessError(1, args)
            return raw
        raise AssertionError(args)


@unittest.skipUnless(os.name == "posix",
                     environment_skip("the ordinary controller uses POSIX no-follow file descriptors"))
class HostProof(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.capture = self.root / "evidence"
        self.command = self.root / "candidate.ps1"
        self.command.write_bytes(b"exit 0\r\n")
        self.cloud = FakeCloud()

    def record(self, producer, kind, *, schema=1, **fields):
        return WIRE.canonical({"schema": schema, "kind": kind, **producer.context, **fields})

    def anchor(self, producer, kind, raw, *, attest=True):
        pin = self.cloud.publication(f"{producer.root}/{kind}.json", raw)
        anchor = producer.pin_text(pin).encode()
        self.cloud.attrs[kind] = anchor
        if attest:
            self.cloud.attestations.add((kind, anchor, raw))
        return pin

    def ready(self):
        producer = self.cloud.proof(self.capture)
        producer.ready(True)
        return producer

    def admit(self):
        admission = self.ready().send(self.command, False)
        self.cloud.metadata["angelo-ordinary-command"] = admission
        return self.ready()

    def execution(self, code=0, timed_out=False, freeze=None, *, transcript=b"native checks\n"):
        producer = self.admit()
        publish = self.cloud.publication
        command = producer.parse_pin(self.cloud.metadata["angelo-ordinary-command"])
        log = publish(producer.root + "/command.log", transcript)
        result = publish(producer.root + "/command.exit", f"{code}\n".encode())
        freeze = freeze(producer, command) if freeze else None
        raw = self.record(producer, "execution", command=command, log=log, exit=result,
                          exit_code=code, timed_out=timed_out, freeze=freeze)
        return producer, self.anchor(producer, "execution", raw)

    def terminal(self, desktop="complete", *, revision=2):
        producer, execution = self.execution()
        self.cloud.metadata["angelo-ordinary-release"] = producer.pin_text(execution)
        done = self.cloud.publication(f"gs://{self.cloud.bucket}/result/DONE", b"validate exit code: 0\r\n")
        fields = dict(validate_exit=0, desktop=desktop, release_confirmed=True, execution=execution, done=done)
        if revision == 2:
            r = producer.context
            tag = f't4-gpu-{r["request"]}'
            prefix = f'gs://{self.cloud.bucket}/cmd-out/{tag}-{r["source_commit"][:12]}'
            files = {name: self.cloud.publication(f"{prefix}/{name}", b'{"backend":"VULKAN"}'
                     if name == "gpu-backend.json" else name.encode())["sha256"] for name in WIRE.T4_FILES}
            raw = WIRE.canonical(dict(schema=1, commit=r["source_commit"], tag=tag, files=files))
            fields["artifacts"] = {"t4_inventory": self.cloud.publication(f"{prefix}/t4-artifacts.json", raw)}
        return self.anchor(producer, "terminal", self.record(producer, "terminal", schema=revision, **fields))

    def test_missing_or_wrong_context_readiness_refuses_to_submit(self):
        del self.cloud.attrs["ready"]
        with self.assertRaises(WIRE.Pending):
            self.admit()
        self.cloud.attrs["ready"] = WIRE.canonical(dict(self.cloud.ready, candidate_sha256="b" * 64))
        with self.assertRaises(WIRE.Unavailable):
            self.admit()
        self.cloud.metadata["angelo-lock"] = "cut220-other 10 sender"
        with self.assertRaises(WIRE.Unavailable):
            self.admit()
        self.assertEqual(self.cloud.create_calls, 0)

    def test_unconfirmed_create_does_not_accept_a_first_observed_generation(self):
        producer = self.ready()
        self.cloud.lost_create_reply = True
        with self.assertRaises(subprocess.CalledProcessError):
            producer.send(self.command, False)
        with self.assertRaisesRegex(WIRE.Unavailable, "reconcile"):
            producer.send(self.command, False)
        with self.assertRaisesRegex(WIRE.Unavailable, "original command creation is unconfirmed"):
            producer.send(None, True)
        self.assertEqual(self.cloud.create_calls, 1)

    def test_reconciliation_reuses_the_acknowledged_generation_after_a_read_error(self):
        producer = self.ready()
        self.cloud.fail_qualified_read = True
        with self.assertRaises(subprocess.CalledProcessError):
            producer.send(self.command, False)
        self.cloud.fail_qualified_read = False
        pin = producer.send(None, True)
        self.assertEqual(self.cloud.create_calls, 1)
        self.assertEqual(producer.parse_pin(pin)["sha256"], WIRE.hash_bytes(self.command.read_bytes()))

    def test_same_bytes_from_a_foreign_first_generation_do_not_authorize_release(self):
        producer, _ = self.execution()
        uri = producer.root + "/execution.json"
        raw = self.cloud.objects[uri][2]
        self.cloud.publication(uri, raw, generation="99")
        with self.assertRaises(WIRE.Unavailable):
            producer.execution(True)

    def test_raw_child_failure_and_timeout_preserve_diagnostics(self):
        producer, _ = self.execution(code=124, timed_out=True)
        with self.assertRaisesRegex(WIRE.Unavailable, "failed or timed out"):
            producer.execution(True)
        self.assertEqual((self.capture / "command.exit").read_bytes(), b"124\n")

    def test_typed_terminal_requires_desktop_settlement(self):
        self.terminal(desktop="failed")
        consumer = self.ready()
        with self.assertRaisesRegex(WIRE.Unavailable, "desktop did not settle"):
            consumer.terminal(True, consumer.execution(True))

    def test_final_verification_uses_retained_anchor_and_requires_positive_done(self):
        terminal = self.terminal()
        consumer = self.ready()
        ack = consumer.terminal(True, consumer.execution(True))
        self.assertEqual(ack, consumer.pin_text(terminal))
        self.cloud.metadata["angelo-ordinary-finish"] = ack
        self.cloud.attrs.clear()
        self.cloud.status = "TERMINATED"
        stopped = self.cloud.proof(self.capture)
        stopped.ready(False)
        done = f"gs://{self.cloud.bucket}/result/DONE"
        original = self.cloud.objects.pop(done)
        with self.assertRaisesRegex(WIRE.Unavailable, "missing object"):
            stopped.final()
        self.cloud.publication(done, original[2], generation="99")
        with self.assertRaisesRegex(WIRE.Unavailable, "origin"):
            stopped.final()
        self.cloud.objects[done] = original
        with self.assertRaisesRegex(WIRE.Unavailable, "durable finish anchor"):
            stopped.final()
        raw = self.record(consumer, "finish_consumed", schema=2, terminal=terminal, authorization=ack)
        self.anchor(consumer, "finish_consumed", raw)
        self.cloud.finish_anchor = self.cloud.attrs.pop("finish_consumed")
        with self.assertRaisesRegex(WIRE.Unavailable, "unproven shutdown"):
            stopped.final()
        self.cloud.native_shutdown = (ack, self.cloud.finish_anchor.decode("ascii"))
        self.assertEqual(stopped.final(), ack)
        self.cloud.publication(f"gs://{self.cloud.bucket}/result/FAILED", b"teardown failed")
        with self.assertRaisesRegex(WIRE.Unavailable, "FAILED is present"):
            stopped.final()

    def test_guest_attributes_and_metadata_alone_cannot_authorize(self):
        terminal = self.terminal()
        reader = self.cloud.proof(self.capture, authenticated=False)
        reader.ready(True)
        self.cloud.metadata["angelo-ordinary-finish"] = reader.pin_text(terminal)
        self.assertEqual(reader.terminal(True, reader.execution(True)), reader.pin_text(terminal))
        with self.assertRaisesRegex(WIRE.Unavailable, "independent authority"):
            reader.execution(True, authenticate=True)
        guarded = self.ready()
        self.cloud.attestations.clear()
        with self.assertRaisesRegex(WIRE.Unavailable, "unproven producer"):
            guarded.terminal(True, guarded.execution(True), authenticate=True)

    def test_historical_terminal_can_be_archived_but_cannot_verify(self):
        self.terminal(revision=1)
        del self.cloud.metadata["angelo-ordinary-terminal-schema"]
        reader = self.ready()
        self.assertEqual(WIRE.archive(reader, True), "held ordinary archive")
        self.assertEqual((self.capture / "DONE").read_bytes(), b"validate exit code: 0\r\n")
        with self.assertRaisesRegex(WIRE.Unavailable, "revised terminal"):
            reader.final()

    def test_release_artifacts_require_all_three_exact_generations(self):
        self.cloud.ready["mode"] = "release"
        self.cloud.ready["candidate_commit"] = self.cloud.ready["source_commit"]
        self.cloud.ready["candidate_sha256"] = WIRE.hash_bytes(b"candidate MSI")
        self.cloud.attrs["ready"] = WIRE.canonical(self.cloud.ready)
        self.cloud.metadata.update({"angelo-stages": "release",
                                    "angelo-ordinary-proof": f'release|{self.cloud.ready["source_commit"]}|-'})
        reader = self.ready()
        root = f"gs://{self.cloud.bucket}/result/release"
        msi = dict(name="Angelo-sample.msi", sha256=self.cloud.ready["candidate_sha256"])
        build = WIRE.canonical(dict(source_commit=self.cloud.ready["source_commit"], msi=msi))
        report = b'\xef\xbb\xbf[{"Status":"PASS"}]\r\n'
        pins = dict(release_manifest=self.cloud.publication(f"{root}/angelo-release-build.json", build),
                    release_results=self.cloud.publication(f"{root}/release-results.json", report),
                    msi=self.cloud.publication(f'{root}/{msi["name"]}', b"candidate MSI"))
        reader.artifacts(pins)
        self.assertEqual((self.capture / "release-results.json").read_bytes(), report)
        self.assertEqual((self.capture / msi["name"]).read_bytes(), b"candidate MSI")
        self.cloud.publication(f'{root}/{msi["name"]}', b"candidate MSI", generation="199")
        with self.assertRaises(WIRE.Unavailable):
            reader.artifacts(pins)

    def test_freeze_reads_exact_raw_bytes_and_is_restart_safe_after_partial_capture(self):
        r = self.cloud.ready
        r.update(mode="release", candidate_commit=r["source_commit"])
        self.cloud.attrs["ready"] = WIRE.canonical(r)
        self.cloud.metadata.update({"angelo-stages": "release",
                                    "angelo-ordinary-proof": f'release|{r["source_commit"]}|-'})
        manifest_uri = f'gs://{self.cloud.bucket}/frozen/{r["source_commit"]}/manifest.json'
        manifest_bytes = f'{{ "commit": "{r["source_commit"]}", "msi": {{"sha256": "{r["candidate_sha256"]}"}} }}\r\n'.encode()

        def freeze(producer, command):
            manifest = self.cloud.publication(manifest_uri, manifest_bytes, generation="73")
            del manifest["ticket"]
            raw_manifest = self.cloud.publication(producer.root + "/freeze-manifest.json", manifest_bytes)
            freeze_raw = self.record(producer, "freeze", command=command, manifest=manifest, raw_manifest=raw_manifest)
            return self.cloud.publication(producer.root + "/freeze.json", freeze_raw)

        digest = WIRE.hash_bytes(manifest_bytes)
        transcript = (f"[12:34:56] sum {digest}  manifest.json\r\n"
                      f"[12:34:56] freeze manifest 73 {digest}\r\n"
                      f"[12:34:57] PASS freeze: {manifest_uri.removesuffix('manifest.json')}\r\n").encode()
        producer, pin = self.execution(freeze=freeze, transcript=transcript)
        original = self.cloud.objects[manifest_uri]
        self.cloud.objects[manifest_uri] = (*original[:2], manifest_bytes.replace(b"\r\n", b"\n"))
        with self.assertRaises(WIRE.Unavailable):
            producer.execution(True)
        self.cloud.objects[manifest_uri] = original
        restarted = self.ready()
        self.assertEqual(restarted.execution(True), pin)
        self.assertEqual((self.capture / "freeze-manifest.json").read_bytes(), manifest_bytes)
        with self.assertRaisesRegex(WIRE.Unavailable, "shared generation"):
            restarted.check_freeze_transcript(transcript.replace(b"manifest 73 ", b"manifest 74 "),
                                              {"generation": "73", "sha256": digest})


class GuestWire(unittest.TestCase):
    def powershell(self, script, **variables):
        shell = shutil.which("pwsh") or shutil.which("powershell.exe")
        if not shell:
            if os.name == "nt":
                self.skipTest(required_skip("PowerShell is required to check producer wire bytes on Windows"))
            self.skipTest(environment_skip("this host has no PowerShell; Windows CI runs the guest producer fixture"))
        # Expected exceptions can leave the command status false after all assertions succeed.
        run = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", f"{script}\nexit 0"], capture_output=True,
                             text=True, timeout=30, env={**os.environ, "ANGELO_TEST_ORDINARY_READY": str(READY),
                                                        "ANGELO_TEST_ORDINARY_SCRIPTS": str(SCRIPTS), **variables})
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_powershell_producer_matches_canonical_readiness_fixture(self):
        source = r'''
$ErrorActionPreference = 'Stop'
. (Join-Path $env:ANGELO_TEST_ORDINARY_SCRIPTS 'windows_ordinary_proof.ps1')
$expected = [IO.File]::ReadAllText($env:ANGELO_TEST_ORDINARY_READY)
$c = ConvertFrom-Json -InputObject $expected
$context = [ordered]@{
    mode = $c.mode; request = $c.request; boot_nonce = $c.boot_nonce; boot_id = $c.boot_id
    source_commit = $c.source_commit; lease_generation = $c.lease_generation
    candidate_commit = $c.candidate_commit; candidate_sha256 = $c.candidate_sha256
}
$raw = Get-OrdinaryJson (Get-OrdinaryRecord @{ Context = $context } 'ready')
if ($raw -cne $expected) { throw "Unexpected producer bytes: $raw" }
'''
        self.powershell(source)

    def test_guest_keeps_original_create_intent_after_lost_reply(self):
        source = r'''
$ErrorActionPreference = 'Stop'
. (Join-Path $env:ANGELO_TEST_ORDINARY_SCRIPTS 'windows_ordinary_proof.ps1')
function Assert-OrdinaryOwner($Proof) {}
function Assert-OrdinaryPath($Path, $Directory, $Private) {}
function Invoke-NativeCapture($Gcloud, $Arguments) {
    $script:creates++
    if (-not (Test-Path -LiteralPath (Join-Path $env:ANGELO_TEST_ORDINARY_TEMP 'command.log.intent'))) {
        throw 'create attempted without durable intent'
    }
    @{ Code = 1; Lines = @(); Text = 'lost reply' }
}
function Get-OrdinaryTicket($Proof, $Uri, $Ticket) { throw 'unexpected live observation' }
$script:creates = 0
$proof = @{ Dir = $env:ANGELO_TEST_ORDINARY_TEMP; Url = 'gs://unused/ordinary'; Gcloud = 'fake' }
$file = Join-Path $proof.Dir 'source.log'
[IO.File]::WriteAllText($file, 'raw log')
foreach ($message in 'Unconfirmed publication', 'Original creation is unconfirmed') {
    try { $null = Publish-OrdinaryObject $proof 'command.log' $file }
    catch { if ($_.Exception.Message -notlike "*$message*") { throw }; continue }
    throw 'unconfirmed create was credited'
}
if ($script:creates -ne 1) { throw 'attempted more than one create' }
'''
        with tempfile.TemporaryDirectory() as directory:
            self.powershell(source, ANGELO_TEST_ORDINARY_TEMP=directory)

    def test_failed_desktop_teardown_never_marks_boot_complete(self):
        source = r'''
$ErrorActionPreference = 'Stop'
. (Join-Path $env:ANGELO_TEST_ORDINARY_SCRIPTS 'windows_ordinary_proof.ps1')
. (Join-Path $env:ANGELO_TEST_ORDINARY_SCRIPTS 'windows_ordinary_desktop.ps1')
function Start-OrdinaryReady($Proof, $State) {}
function Assert-OrdinarySystem {}
function Initialize-OrdinaryDirectory($Proof) {}
function Confirm-OrdinaryAuthority($Proof, $Operation, $Name, $Value, $Record) {}
function Publish-OrdinaryAttribute($Proof, $Kind, $Body, $Record) {}
function Wait-SessionStarted($Path, $Minutes, $Done) { $true }
function Get-LocalUser($Name) { @{ SID = @{ Value = 'test-sid' } } }
function Get-OrdinaryDesktopAccount($Proof) { 'test-sid' }
function Wait-OrdinaryDesktopMarker($Proof, $Kind, $Sid, $Minutes) { Get-OrdinaryDesktopMarker $Proof $Kind $Sid }
function Get-Meta($Key, $Default) { if ($Key -eq 'angelo-ordinary-release') { $anchor } else { $Default } }
function Get-OrdinaryDesktopMarker($Proof, $Kind, $Sid) { @{ session_id = 7; execution = $pin } }
function Get-OrdinaryTicket($Proof, $Uri, $Ticket) { $pin.generation }
function Read-OrdinaryObject($Proof, $Uri, $Generation, $Hash, $Path, [switch]$CheckAcl) {
    [IO.File]::WriteAllText($Path, 'mock checked execution')
}
function Remove-OrdinaryDesktop($User, $Winlogon, $SessionId, $Sid) { throw 'profile still loaded' }
$proof = @{ Dir = $env:ANGELO_TEST_ORDINARY_TEMP; Context = @{boot_id = '639315360000000000'} }
$pin = [ordered]@{ generation = '123'; ticket = ('a' * 32); sha256 = ('b' * 64) }
$anchor = Format-OrdinaryPin $proof $pin
[IO.File]::WriteAllText((Join-Path $proof.Dir 'desktop.json'), 'fake')
try { Invoke-OrdinaryDesktopStage $proof $proof.Dir 'test-user' 'test-winlogon' 1 }
catch { if ($_.Exception.Message -ne 'profile still loaded') { throw } }
if (-not $proof.Execution -or $proof.DesktopSettled) { throw 'failed teardown was credited' }
'''
        with tempfile.TemporaryDirectory() as directory:
            self.powershell(source, ANGELO_TEST_ORDINARY_TEMP=directory)


if __name__ == "__main__":
    unittest.main()
