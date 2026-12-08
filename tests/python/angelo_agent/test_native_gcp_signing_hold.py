# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Signing hold ownership and evidence through the workstation CLI and a fake guest."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from host_test_policy import environment_skip  # noqa: E402
from gcp_windows_fake_storage import objects, seed, transaction  # noqa: E402

from gcp_windows_dry_run_fixture import SigningHoldFixture  # noqa: E402
from gcp_windows_fake_iam import ANALYSIS_ACTION  # noqa: E402


def admitted_certificate(result, receipt, uri, leaf_sha):
    """Model the paired Kit's stdout and receipt admission in this offline fixture."""
    match = re.fullmatch(rb"BUILDER_CERTIFICATE_RECEIPT\t([0-9a-f]{64})\n", result.stdout)
    if result.returncode or not match:
        raise ValueError("no exact successful Builder reply")
    raw = receipt.read_bytes()
    if hashlib.sha256(raw).hexdigest().encode("ascii") != match[1]:
        raise ValueError("receipt digest differs from the Builder reply")

    def unique_object(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("duplicate receipt field")
        return fields

    fields = json.loads(raw, object_pairs_hook=unique_object)
    generation = fields.get("generation") if isinstance(fields, dict) else None
    if (not isinstance(generation, str) or not re.fullmatch(r"[1-9][0-9]*", generation)
            or fields != {"uri": uri, "generation": generation, "sha256": leaf_sha}):
        raise ValueError("receipt does not bind the selected certificate")
    return generation


@unittest.skipIf(os.name == "nt" or not shutil.which("bash") or not shutil.which("git"), environment_skip(
    "gcp_windows_validate.sh is a bash launcher run from the macOS workstation, with git, not on Windows"))
class SigningHold(SigningHoldFixture):
    def test_signing_refuses_other_readers_and_stale_same_commit_confirmation(self):
        self.prepare_signing()
        sharer = {"name": "other", "zone": "southamerica-east1-b", "status": "TERMINATED",
                  "serviceAccounts": [{"email": "vm-build@proj.iam.gserviceaccount.com"}]}
        self.signing_call("redo", "--signing-hold", code=3, FAKE_SHARERS=json.dumps([sharer]))
        self.assertFalse(self.receipt.exists())
        self.signing_call("redo", "--signing-hold", FAKE_SIGNING_STALE_CONFIRMATION="1")
        self.signing_call("request", "ready", code=3, FAKE_SIGNING_STALE_CONFIRMATION="1")
        self.assertFalse((self.hold / "signing-ready").exists())
        self.assertNotIn(f"{self.bucket}/cmd-release", objects(self.calls.parent))
        self.signing_call("request", "close", code=5)
        self.assertIn("|off-incomplete|", (self.hold / "signing-closed").read_text())

    def test_signing_fetch_and_put_require_exact_paths_and_stable_generation(self):
        self.prepare_signing()
        self.ready_signing()
        witness = f"{self.frozen}/verify/verify.json"
        local = self.hold / "incoming.json"
        self.signing_call("request", "fetch", witness, str(local), code=4)
        self.signing_call("request", "fetch", witness, str(local), code=3, FAKE_SIGNING_PARTIAL_LIST="verify.json")
        self.signing_call("request", "fetch", witness + "#9", str(local), code=4)
        self.signing_call("request", "fetch", witness + "#9", str(local), code=3,
                          FAKE_SIGNING_PARTIAL_LIST="verify.json")
        self.signing_call("request", "fetch", witness, str(self.hold.parent / "escape.json"), code=3)
        self.assertFalse(local.exists())
        remote = f"{self.frozen}/signed-payload.json"
        self.signing_call("request", "put-identical", str(self.payload_map), remote)
        generation = objects(self.calls.parent)[remote]["generation"]
        self.signing_call("request", "put-identical", str(self.payload_map), remote)
        self.assertEqual(objects(self.calls.parent)[remote]["generation"], generation)
        self.signing_call("request", "put-identical", str(self.payload_map), remote, code=3,
                          FAKE_SIGNING_REPLACE_READ="signed-payload.json")

    def ready_through_replaced_confirmation(self, when):
        # Found natively on c5: the guest rewrote input/confirmed-commit between ready's generation read and its pinned
        # copy, the copy failed (no old generations are kept) and ready refused. A replaced confirmation is not settled
        # yet, so ready polls again and binds the generation it finally read whole.
        self.prepare_signing()
        self.signing_call("redo", "--signing-hold")
        self.signing_call("request", "ready", FAKE_SIGNING_REPLACE_ONCE=f"confirmed-commit:{when}")
        self.assertTrue((self.calls.parent / "replaced-once-confirmed-commit").exists())
        live = objects(self.calls.parent)[f"{self.bucket}/input/confirmed-commit"]["generation"]
        self.assertEqual((self.hold / "signing-ready").read_text().rstrip("\n").rsplit("|", 1)[1], live)

    def test_ready_polls_when_the_confirmation_is_replaced_before_its_pinned_copy(self):
        self.ready_through_replaced_confirmation("before")

    def test_ready_refuses_a_confirmation_replaced_during_every_read(self):
        # Only a generation-pinned read counts, and the re-reads are bounded and logged.
        self.prepare_signing()
        self.signing_call("redo", "--signing-hold")
        done = self.signing_call("request", "ready", code=3, FAKE_SIGNING_REPLACE_ONCE="confirmed-commit:always")
        self.assertEqual(done.stderr.count("confirmation replaced during its read (generation "), 4)
        self.assertIn("the guest kept replacing its confirmation during reads", done.stderr)
        self.assertFalse((self.hold / "signing-ready").exists())

    def test_ready_polls_when_the_confirmation_is_replaced_after_its_pinned_copy(self):
        self.ready_through_replaced_confirmation("after")
        # Only the waiting reader polls: an evidence read of a replaced object still refuses.
        remote = f"{self.frozen}/signed-payload.json"
        self.signing_call("request", "ties", f"angelo-release-gated-msi-sha256={self.gated}",
                          f"angelo-release-signed-payload-sha256={self.payload}")
        self.signing_call("request", "put-identical", str(self.payload_map), remote)
        self.signing_call("request", "put-identical", str(self.payload_map), remote, code=3,
                          FAKE_SIGNING_REPLACE_ONCE="signed-payload.json:before")

    def prepare_certificate(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        return f"{self.frozen}/certificate.cer", b"\x00\xffpublic certificate fixture\r\n"

    def put_certificate(self, attempt, uri, leaf, **env):
        import fcntl

        folder = self.work2 / f".certificate-repack-{attempt}"
        folder.mkdir(mode=0o700)
        certificate, receipt = folder / "certificate.cer", folder / "leaf.json"
        certificate.write_bytes(leaf)
        certificate.chmod(0o400)
        command = self.command("request", "put-certificate", str(certificate), uri,
                               hashlib.sha256(leaf).hexdigest(), str(receipt))
        with (self.hold / "fixture-studio-guard").open("a") as guard:
            fcntl.flock(guard.fileno(), fcntl.LOCK_EX)
            child_env = {**self.env, **env, "CUT220_SIGN_LOCK_FDS": str(guard.fileno())}
            result = subprocess.run(command, cwd=self.work, env=child_env, pass_fds=(guard.fileno(),),
                                    capture_output=True, timeout=60)
        return result, receipt

    def test_certificate_reply_binds_the_exact_receipt_bytes(self):
        uri, leaf = self.prepare_certificate()
        leaf_sha = hashlib.sha256(leaf).hexdigest()
        first, original = self.put_certificate("create", uri, leaf)
        self.assertEqual(first.returncode, 0, first.stderr)
        created = objects(self.calls.parent)[uri]["generation"]
        raw = f'{{"uri":"{uri}","generation":"{created}","sha256":"{leaf_sha}"}}\n'.encode("ascii")
        self.assertEqual(original.read_bytes(), raw)
        self.assertEqual(first.stdout, b"BUILDER_CERTIFICATE_RECEIPT\t" +
                         hashlib.sha256(raw).hexdigest().encode("ascii") + b"\n")
        self.assertEqual(admitted_certificate(first, original, uri, leaf_sha), created)

        self.calls.write_text("")
        replay, repeated = self.put_certificate("replay", uri, leaf)
        self.assertEqual(admitted_certificate(replay, repeated, uri, leaf_sha), created)
        self.assertEqual(replay.stdout, first.stdout)

        # The same leaf bytes and URI can validly belong to a different generation.
        successor = seed(self.calls.parent, uri, leaf.decode("latin-1"))
        second, replacement = self.put_certificate("successor", uri, leaf)
        self.assertNotEqual(successor, created)
        self.assertEqual(admitted_certificate(second, replacement, uri, leaf_sha), successor)
        self.assertNotEqual(second.stdout, first.stdout)
        self.assertFalse(any(line.endswith(f" {uri}") and "storage cp" in line for line in self.writes()))
        replacement.replace(original)
        with self.assertRaisesRegex(ValueError, "receipt digest differs"):
            admitted_certificate(first, original, uri, leaf_sha)

        for status, stdout in ((0, b""), (0, second.stdout * 2), (0, second.stdout[:-1]),
                               (0, b"unrelated output\n" + second.stdout), (0, second.stdout + b"extra\n"),
                               (0, second.stdout.replace(b"\t", b" ")), (3, second.stdout)):
            with self.subTest(status=status, stdout=stdout):
                unrelated = subprocess.CompletedProcess(second.args, status, stdout, second.stderr)
                with self.assertRaisesRegex(ValueError, "no exact successful Builder reply"):
                    admitted_certificate(unrelated, original, uri, leaf_sha)

    def test_certificate_lost_creation_reply_withholds_handoff_without_unique_readback(self):
        uri, leaf = self.prepare_certificate()
        result, receipt = self.put_certificate("lost-create", uri, leaf, FAKE_SIGNING_LOST_WRITE="certificate.cer",
                                               FAKE_SIGNING_PARTIAL_VERSIONS="certificate.cer")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertFalse(receipt.exists())
        rows = objects(self.calls.parent)
        self.assertEqual(rows[uri]["body"].encode("latin-1"), leaf)
        self.assertIn(f"{self.bucket}/angelo-windows-operation", rows)
        self.assertIn(f"storage ls --all-versions {uri}", self.calls.read_text())
        journal, = self.hold.glob("angelo-win-ownership.*/recovery")
        self.assertIn(f"pending create {uri}", journal.read_text())

    def test_certificate_412_after_creation_recovers_exact_bytes_and_metadata(self):
        uri, leaf = self.prepare_certificate()
        result, receipt = self.put_certificate("retry", uri, leaf, FAKE_SIGNING_412_AFTER_CREATE="certificate.cer")
        row = objects(self.calls.parent)[uri]
        self.assertEqual(admitted_certificate(result, receipt, uri, hashlib.sha256(leaf).hexdigest()), row["generation"])
        self.assertIn("angelo-signing-upload", row["metadata"])

    def test_a_competing_certificate_with_the_same_bytes_lacks_our_creation_metadata(self):
        uri, leaf = self.prepare_certificate()
        result, receipt = self.put_certificate("conflict", uri, leaf, FAKE_SIGNING_412_CONFLICT="certificate.cer")
        self.assertEqual(result.returncode, 3)
        self.assertFalse(receipt.exists())
        rows = objects(self.calls.parent)
        self.assertEqual(rows[uri]["body"].encode("latin-1"), leaf)
        self.assertIn(f"{self.bucket}/angelo-windows-operation", rows)
        self.signing_call("request", "close", code=3)

    def test_certificate_generation_change_withholds_handoff(self):
        uri, leaf = self.prepare_certificate()
        result, receipt = self.put_certificate("replaced", uri, leaf, FAKE_SIGNING_REPLACE_READ="certificate.cer")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertFalse(receipt.exists())
        with transaction(self.calls.parent) as state:
            rows = state["objects"]
            previous, = (row for pin, row in state["versions"].items() if pin.startswith(f"{uri}#"))
            self.assertNotEqual(rows[uri]["generation"], previous["generation"])
            self.assertEqual(rows[uri]["body"].encode("latin-1"), leaf)
            self.assertEqual(previous["body"].encode("latin-1"), leaf)
            self.assertIn(f"{self.bucket}/angelo-windows-operation", rows)

    def test_signing_repack_and_verify_bind_frozen_source_and_signed_bytes(self):
        self.prepare_signing()
        self.ready_signing()
        repack = self.hold / "repack_signed.ps1"
        repack.touch()
        self.signing_call("request", "run", str(repack), "repack")
        self.signing_call("request", "fetch", f"{self.frozen}/repacked/{self.msi_name}", str(self.work2 / self.msi_name))
        signed = self.hold / self.msi_name
        signed.write_bytes(b"\x00\xffdifferent, signed package bytes\r\n")
        digest = hashlib.sha256(signed.read_bytes()).hexdigest()
        remote = f"{self.frozen}/signed/{self.msi_name}"
        self.signing_call("request", "put-new", str(signed), remote)
        self.signing_call("request", "put-new", str(signed), remote, code=3)
        self.signing_call("request", "ties", f"angelo-release-signed-msi-sha256={self.gated}", code=3)
        self.signing_call("request", "ties", f"angelo-release-signed-msi-sha256={digest}")
        downloaded = self.work2 / "signed.msi"
        self.signing_call("request", "fetch", remote, str(downloaded))
        self.assertEqual(downloaded.read_bytes(), signed.read_bytes())
        verify = self.hold / "verify_signed.ps1"
        verify.touch()
        self.signing_call("request", "run", str(verify), "verify", code=3, FAKE_SIGNING_RESULT="wrong-signed")
        self.assertEqual(list(self.hold.glob("signing-verify.*/*.log.exit"))[0].read_bytes(), b"0\r\n")
        subprocess.run(["git", "-C", str(self.work), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "--allow-empty", "-qm", "later workstation checkout"], check=True)
        self.signing_call("request", "close")
        items = json.loads(self.metadata.read_text())
        self.assertEqual(items["unrelated"], "kept")
        self.assertEqual(items["angelo-src-commit"], self.commit)
        self.assertIn("|guest-release|", (self.hold / "signing-closed").read_text())
        self.assertTrue(any("/cmd-release" in line for line in self.writes()))
        self.assertFalse(any("instances stop" in line for line in self.writes()))
        archive, = self.hold.glob("signing-archives.*")
        self.assertEqual((archive / "DONE").read_bytes(), b"validate exit code: 0\r\n")
        self.assertIn(b"== cmd released", next(archive.glob("bootstrap-*.log")).read_bytes())
        proof = self.receipt.read_bytes()
        self.calls.write_text("")
        self.signing_call("request", "close")
        self.assertEqual(self.receipt.read_bytes(), proof)
        self.assertEqual(self.shared_writes(), [])

    def builder_paths_inputs(self):
        self.prepare_signing()
        self.ready_signing()
        signed = self.hold / self.msi_name
        signed.write_bytes(b"signed fixture with new bytes")
        digest = hashlib.sha256(signed.read_bytes()).hexdigest()
        self.signing_call("request", "put-new", str(signed), f"{self.frozen}/signed/{self.msi_name}")
        self.signing_call("request", "ties", f"angelo-release-signed-msi-sha256={digest}")
        script = self.hold / "bp_signed.ps1"
        script.write_text("# The fake guest supplies the kit PASS and real queue exit contract.\n")
        destination = self.work2 / f"{self.msi_name}.builder-paths.json"
        return script, destination, f"{self.frozen}/builder-paths/{destination.name}"

    def test_builder_paths_publishes_only_the_queued_create_generation(self):
        script, destination, uri = self.builder_paths_inputs()
        self.signing_call("request", "run", str(script), "bp", code=3)
        self.signing_call("request", "run", str(script), "bp", str(self.hold.parent / "escape"), code=3)
        self.assertEqual(list(self.hold.glob("signing-bp.*")), [])
        self.signing_call("request", "run", str(script), "bp", str(destination))
        row = objects(self.calls.parent)[uri]
        evidence, = self.hold.glob("signing-bp.*")
        self.assertEqual(destination.read_bytes(), row["body"].encode())
        self.assertEqual(destination.read_bytes(), (evidence / destination.name).read_bytes())
        self.assertEqual((evidence / "result-generation").read_text().split(),
                         [row["generation"], hashlib.sha256(destination.read_bytes()).hexdigest(), uri])
        self.assertEqual(next(evidence.glob("*.log.exit")).read_bytes(), b"0\r\n")
        self.signing_call("request", "fetch", uri, str(self.work2 / "fetched.json"), code=3)
        self.signing_call("request", "run", str(script), "bp", str(self.work2 / "again.json"), code=3)
        self.assertEqual(list(self.hold.glob("signing-bp.*")), [evidence])

    def test_builder_paths_rejects_local_only_pass_and_competing_receipts(self):
        script, destination, uri = self.builder_paths_inputs()
        previous = set()
        for outcome in ("legacy-pass", "upload-conflict", "replaced-creation", "wrong-receipt", "wrong-digest", "wrong-uri"):
            with self.subTest(outcome=outcome):
                self.signing_call("request", "run", str(script), "bp", str(destination), code=3, FAKE_SIGNING_RESULT=outcome)
                self.assertFalse(destination.exists())
                evidence, = set(self.hold.glob("signing-bp.*")) - previous
                previous.add(evidence)
                self.assertEqual(next(evidence.glob("*.log.exit")).read_bytes(),
                                 b"7\r\n" if outcome == "upload-conflict" else b"0\r\n")
                self.assertIn(b" bp:", next(evidence.glob("*.log")).read_bytes())
                with transaction(self.calls.parent) as state:
                    state["objects"].pop(uri, None)

    def test_signing_incomplete_command_preserves_raw_log_and_guard(self):
        self.prepare_signing()
        self.ready_signing()
        repack = self.hold / "repack_signed.ps1"
        repack.touch()
        self.signing_call("request", "run", str(repack), "repack", code=3, FAKE_SIGNING_RESULT="missing-exit")
        self.assertIn(b"PASS repack:", list(self.hold.glob("signing-repack.*/*.log"))[0].read_bytes())
        self.assertIn(f"{self.bucket}/angelo-windows-operation", objects(self.calls.parent))
        self.signing_call("request", "close", code=3)

    def test_signing_close_refuses_recreated_vm_and_retains_unknown_stop(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close", code=3, FAKE_SIGNING_INSTANCE_ID="5081127")
        self.assertEqual(self.status.read_text(), "RUNNING")
        self.signing_call("request", "close", "--force-stop", code=3, FAKE_SIGNING_RELEASE="hang",
                          ANGELO_GCP_OFF_GRACE_MINUTES="0", FAKE_STOP_FAIL="1")
        self.assertEqual(self.status.read_text(), "TERMINATED")
        self.assertIn("angelo-lock-generation", json.loads(self.metadata.read_text()))
        self.signing_call("request", "close", code=3)

    def test_signing_close_records_forced_shutdown_without_archive_credit(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close", code=3, FAKE_SIGNING_RELEASE="hang", ANGELO_GCP_OFF_GRACE_MINUTES="0")
        self.assertNotIn("instances stop", self.calls.read_text())
        self.assertFalse((self.hold / "signing-closed").exists())
        self.signing_call("request", "ready", code=3)
        self.signing_call("request", "close", "--force-stop", code=5)
        self.assertIn("|forced-stop|", (self.hold / "signing-closed").read_text())
        self.assertNotIn(f"{self.bucket}/cmd-release", objects(self.calls.parent))
        self.signing_call("request", "close", code=5)

    def test_signing_close_refuses_another_boots_archives(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close", code=3, FAKE_SIGNING_RELEASE="wrong-boot")
        self.assertFalse((self.hold / "signing-closed").exists())
        self.assertIn(f"{self.bucket}/angelo-windows-lease", objects(self.calls.parent))
        self.assertNotIn("instances stop", self.calls.read_text())

    def test_signing_close_resumes_after_lock_and_lease_removal(self):
        self.prepare_signing()
        self.ready_signing()
        guard = f"{self.bucket}/angelo-windows-operation"
        lease = f"{self.bucket}/angelo-windows-lease"
        self.signing_call("request", "close", code=3, FAKE_LOST_METADATA_REMOVE="angelo-lock")
        plan = (self.hold / "signing-closing").read_bytes()
        self.assertIn(b"|guest-release|", plan)
        self.assertNotIn("angelo-lock", json.loads(self.metadata.read_text()))
        self.assertIn(lease, objects(self.calls.parent))
        self.signing_call("request", "close", code=3)
        with transaction(self.calls.parent) as state:
            del state["objects"][guard]  # Control-plane reconciliation of the exact fake operation.
        self.signing_call("request", "close", code=3, FAKE_LOST_DELETE="angelo-windows-lease")
        self.assertNotIn(lease, objects(self.calls.parent))
        with transaction(self.calls.parent) as state:
            del state["objects"][guard]
        self.calls.write_text("")
        self.signing_call("request", "close")
        self.assertEqual((self.hold / "signing-closed").read_bytes(), plan)
        self.assertEqual(self.shared_writes(), [])

    def test_signing_start_requires_expected_source_and_closes_pre_receipt(self):
        self.prepare_signing()
        for expected in ("", self.commit[:12], "a" * 40):
            self.signing_call("redo", "--signing-hold", code=3, ANGELO_GCP_EXPECTED_SOURCE=expected)
        self.assertEqual(self.calls.read_text(), "")
        self.signing_call("redo", "--signing-hold", code=3, FAKE_SIGNING_MOVE_SOURCE="1")
        head = subprocess.check_output(["git", "-C", str(self.work), "rev-parse", "HEAD"], text=True).strip()
        self.assertNotEqual(head, self.commit)
        self.assertFalse(self.receipt.exists())
        self.assertFalse(any("input/send-" in line or "instances start" in line for line in self.writes()))
        self.signing_call("request", "close")
        self.assertIn("|never-started|", (self.hold / "signing-closed").read_text())
        self.assertNotIn("angelo-lock", json.loads(self.metadata.read_text()))
        self.assertEqual(json.loads(self.metadata.read_text())["unrelated"], "kept")

    def test_signing_close_checks_guard_and_foreign_authority_before_any_receipt(self):
        self.prepare_signing()
        marker = f"{self.bucket}/LOCK-other-request"
        generation = seed(self.calls.parent, marker, "other-request 1 host vm\n")
        self.signing_call("request", "close", code=3)
        self.assertEqual(objects(self.calls.parent)[marker]["generation"], generation)
        self.assertFalse((self.hold / "signing-closed").exists())
        with transaction(self.calls.parent) as state:
            del state["objects"][marker]
        self.signing_call("request", "close")
        self.assertFalse(self.receipt.exists())
        self.assertIn("|never-started|", (self.hold / "signing-closed").read_text())
        self.signing_call("redo", "--signing-hold", code=3)
        self.assertFalse(any("instances start" in line for line in self.writes()))

    def test_signing_lost_start_keeps_the_six_field_receipt_and_operation_guard(self):
        self.prepare_signing()
        self.signing_call("redo", "--signing-hold", code=3, FAKE_START_FAIL="off")
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(set(receipt), {"vm", "zone", "project", "commit", "lock", "source_nonce"})
        self.assertEqual(receipt["commit"], self.commit)
        self.assertIn(f"{self.bucket}/angelo-windows-operation", objects(self.calls.parent))
        self.signing_call("request", "close", code=3)
        with transaction(self.calls.parent) as state:
            del state["objects"][f"{self.bucket}/angelo-windows-operation"]
        self.signing_call("request", "close", "--force-stop", code=3)
        self.assertFalse(any("instances stop" in line for line in self.writes()))

    def test_pre_receipt_close_fences_the_same_slug_at_another_path(self):
        self.prepare_signing()
        self.signing_call("request", "close")
        replacement = self.hold.parent / "relocated"
        replacement.mkdir()
        delayed = replacement / self.hold.name
        delayed.mkdir(mode=0o700)
        self.calls.write_text("")
        self.signing_call("redo", "--signing-hold", code=3,
                          ANGELO_GCP_OWNERSHIP_RECEIPT=str(delayed / "ownership.json"))
        self.assertFalse((delayed / "ownership.json").exists())
        self.assertEqual(self.shared_writes(), [])

    def test_signing_hold_uses_a_pinned_dedicated_builder_account(self):
        # A release builder runs as its own dedicated account, not the provisioned <VM>-build@ (2.2.0's build5).
        self.prepare_signing()
        account = "win-release-builder@proj.iam.gserviceaccount.com"
        self.env.update(ANGELO_GCP_BUILDER_ACCOUNT=account, FAKE_SIGNING_ACCOUNT=account)
        self.signing_call("redo", "--signing-hold")
        self.assertTrue(self.receipt.exists())
        self.assertEqual((self.hold / "signing-account").read_text(), f"{account}\n")
        intent = (self.hold / "signing-intent").read_text().rstrip("\n").split("|")
        self.assertEqual(len(intent), 9, "the kit reads nine fields")
        self.assertNotIn(account, intent)
        # Effective-IAM analysis runs once, at admission, for the pinned account (analyzer quota: once per hold).
        resource = quote(f"//iam.googleapis.com/projects/proj/serviceAccounts/{account}", safe="")
        self.assertIn(f"analysisQuery.resourceSelector.fullResourceName={resource}", self.calls.read_text())
        self.env.pop("ANGELO_GCP_BUILDER_ACCOUNT")
        self.calls.write_text("")
        for args in (("ready",), ("artifact", "recover", "unused-request", "unused-proof"), ("close",)):
            with self.subTest(args=args):
                refused = self.signing_call("request", *args, code=3,
                                            ANGELO_GCP_BUILDER_ACCOUNT="other-builder@proj.iam.gserviceaccount.com")
                self.assertIn("ANGELO_GCP_BUILDER_ACCOUNT differs from the account", refused.stderr)
        self.assertEqual(self.shared_writes(), [])
        self.assertNotIn("compute instances", self.calls.read_text())
        self.signing_call("request", "ready")
        # Later requests re-read the recorded account's policy etag against the seal; they never re-analyze.
        ready_calls = self.calls.read_text()
        self.assertIn(f"iam service-accounts get-iam-policy {account} --format=value(etag)", ready_calls)
        self.assertNotIn(ANALYSIS_ACTION, ready_calls)
        self.signing_call("request", "close")
        self.assertIn("|guest-release|", (self.hold / "signing-closed").read_text())

    def test_signing_hold_refuses_an_unpinned_or_invalid_builder_account(self):
        self.prepare_signing()
        cases = (
            ("", "win-release-builder@proj.iam.gserviceaccount.com", "expected the dedicated builder service account"),
            ("win-release-builder@proj.iam.gserviceaccount.com", "", "expected the dedicated builder service account"),
            ("win-release-builder@other.iam.gserviceaccount.com", "", "dedicated service account of project proj"),
            ("win-release-builder@proj.iam.gserviceaccount.com.evil", "", "dedicated service account of project proj"),
            ("x@proj.iam.gserviceaccount.com", "", "dedicated service account of project proj"),
        )
        for pinned, actual, why in cases:
            with self.subTest(pinned=pinned, actual=actual):
                env = dict(ANGELO_GCP_BUILDER_ACCOUNT=pinned)
                if actual:
                    env["FAKE_SIGNING_ACCOUNT"] = actual
                done = self.refuse_signing_admission(**env)
                self.assertIn(why, done.stderr)

    def test_signing_hold_refuses_a_builder_account_another_vm_runs_as(self):
        self.prepare_signing()
        account = "win-release-builder@proj.iam.gserviceaccount.com"
        other = dict(name="other-builder", zone="projects/proj/zones/us-central1-a", status="TERMINATED",
                     metadata={"items": [{"key": "angelo-bucket", "value": "proj-other-builder"}]},
                     serviceAccounts=[{"email": account}])
        done = self.refuse_signing_admission(ANGELO_GCP_BUILDER_ACCOUNT=account, FAKE_SIGNING_ACCOUNT=account,
                                           FAKE_SHARERS=json.dumps([other]))
        self.assertIn("signing-hold builder account is also used by other-builder", done.stderr)

if __name__ == "__main__":
    unittest.main()
