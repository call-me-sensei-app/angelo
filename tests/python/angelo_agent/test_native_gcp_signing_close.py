# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline signing close at submission and retirement interruption boundaries."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
import json
import os
import shutil
import subprocess
import unittest

from gcp_windows_dry_run_fixture import SigningHoldFixture
from gcp_windows_fake_iam import ANALYSIS_ACTION
from gcp_windows_fake_storage import finish_signing_release, objects, put, seed, transaction
from host_test_policy import environment_skip


@unittest.skipIf(os.name == "nt" or not shutil.which("bash") or not shutil.which("git"), environment_skip(
    "gcp_windows_validate.sh is a bash launcher run from the macOS workstation, with git, not on Windows"))
class SigningClose(SigningHoldFixture):
    def reconcile_fake_guard(self):
        with transaction(self.calls.parent) as state:
            del state["objects"][f"{self.bucket}/angelo-windows-operation"]

    def test_storage_fake_distinguishes_creation_absence_rejection_and_lost_reply(self):
        self.prepare_signing()
        uri = f"{self.frozen}/input.bin"
        destination = self.work2 / "received"

        def storage(*args, **faults):
            return subprocess.run([self.bin_dir / "gcloud", "storage", *args], env={**self.env, **faults},
                                  capture_output=True, text=True, timeout=30)

        result = storage("cp", "--if-generation-match=0", "--print-created-message", str(self.payload_map), uri)
        generation = objects(self.calls.parent)[uri]["generation"]
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertIn(f"Created: {uri}#{generation}\n", result.stderr)
        rejected = storage("rm", "--if-generation-match=987645", uri)
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("HTTPError 412:", rejected.stderr)
        self.assertIn(uri, objects(self.calls.parent))
        lost = storage("rm", f"--if-generation-match={generation}", uri, FAKE_SIGNING_LOST_DELETE="input.bin")
        self.assertEqual(lost.returncode, 1)
        self.assertIn("reply lost after object removal", lost.stderr)
        self.assertNotIn(uri, objects(self.calls.parent))
        for verb, target, args in (("rm", uri, (f"--if-generation-match={generation}", uri)),
                                   ("cp", f"{uri}#{generation}", (f"{uri}#{generation}", str(destination)))):
            absent = storage(verb, *args)
            self.assertEqual((absent.returncode, absent.stdout), (1, ""))
            heading = "Removing objects:\n" if verb == "rm" else ""
            self.assertEqual(absent.stderr, f"{heading}ERROR: (gcloud.storage.{verb}) "
                             f"The following URLs matched no objects or files:\n{target}\n")

    def test_planned_release_retries_after_interruption_before_create(self):
        self.prepare_signing()
        self.ready_signing()
        self.calls.write_text("")
        self.signing_call("request", "close", code=3, FAKE_SIGNING_RELEASE_UPLOAD="before-submit")
        plan = self.hold / "signing-release"
        expected = plan.read_bytes()
        self.assertFalse((self.hold / "signing-release-submitting").exists())
        self.assertEqual(self.shared_writes(), [])

        self.signing_call("request", "close")
        self.assertEqual(plan.read_bytes(), expected)
        self.assertEqual((self.hold / "signing-release-submitting").read_bytes(), expected)
        submitted = (self.hold / "signing-release-submitted").read_text()
        self.assertRegex(submitted, r"\|[1-9][0-9]*\n$")
        marker = f"{self.bucket}/cmd-release"
        generation = submitted.rstrip("\n").rsplit("|", 1)[1]
        nonce = json.loads(self.receipt.read_text())["source_nonce"]
        prefix = f"{self.bucket}/signing-releases/{nonce}"
        copies = [line.split() for line in self.writes() if " storage cp " in line]
        for destination in (marker, f"{prefix}/permit"):
            creates = [call for call in copies if call[-1] == destination]
            self.assertEqual(len(creates), 1, creates)
            self.assertIn("--if-generation-match=0", creates[0])
        self.assertEqual(sum(f"{marker}#{generation}" in call[:-1] for call in copies), 2)

        rows = objects(self.calls.parent)
        self.assertNotIn(marker, rows)
        drained = rows[f"{prefix}/drained"]
        raw = (self.hold / "signing-drained").read_bytes()
        self.assertEqual(raw, drained["body"].encode())
        closed = (self.hold / "signing-closed").read_text()
        self.assertIn("|guest-release|", closed)
        self.assertTrue(closed.endswith(f"|drain-v1:{drained['generation']}:{hashlib.sha256(raw).hexdigest()}\n"))
        self.assertNotIn("instances stop", self.calls.read_text())

    def test_lost_release_reply_reconciles_exact_live_marker_generation(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close", code=3, FAKE_SIGNING_RELEASE_UPLOAD="lost-live",
                          ANGELO_GCP_OFF_GRACE_MINUTES="0")
        uri = f"{self.bucket}/cmd-release"
        live = objects(self.calls.parent)[uri]
        self.assertEqual(live["body"].encode(), (self.hold / "signing-release").read_bytes())
        self.assertTrue((self.hold / "signing-release-submitted").read_text().endswith(f"|{live['generation']}\n"))
        self.assertEqual(self.status.read_text(), "RUNNING")
        self.assertFalse((self.hold / "signing-closed").exists())
        with transaction(self.calls.parent) as state:
            finish_signing_release(self.calls.parent, state, uri, json.loads(self.metadata.read_text()))
        self.calls.write_text("")
        self.signing_call("request", "close")
        self.assertIn(b"|guest-release|", (self.hold / "signing-closed").read_bytes())
        self.assertFalse(any("/cmd-release" in line for line in self.writes()))
        self.assertNotIn("instances stop", self.calls.read_text())

    def test_lost_permit_reply_recovers_exact_durable_drain(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close", FAKE_SIGNING_RELEASE_UPLOAD="lost-consumed")
        nonce = json.loads(self.receipt.read_text())["source_nonce"]
        rows = objects(self.calls.parent)
        self.assertNotIn(f"{self.bucket}/cmd-release", rows)
        drained = rows[f"{self.bucket}/signing-releases/{nonce}/drained"]
        raw = (self.hold / "signing-drained").read_bytes()
        self.assertEqual(drained["body"].encode(), raw)
        digest = hashlib.sha256(raw).hexdigest()
        self.assertTrue((self.hold / "signing-closed").read_text().endswith(
            f"|drain-v1:{drained['generation']}:{digest}\n"))
        self.assertNotIn(f"{self.bucket}/angelo-windows-operation", rows)
        (self.hold / "signing-writer-exceptions").unlink()
        self.calls.write_text("")
        self.signing_call("request", "close", FAKE_SIGNING_POLICY_DENIED="ANALYSIS_BUCKET")
        self.assertEqual(self.calls.read_text(), "")
        self.assertEqual(self.shared_writes(), [])

    def release_upload_after_retry(self, leaf):
        self.prepare_signing()
        self.ready_signing()
        self.calls.write_text("")
        self.signing_call("request", "close", FAKE_SIGNING_412_AFTER_CREATE=leaf)
        self.assertIn("|guest-release|", (self.hold / "signing-closed").read_text())
        nonce = json.loads(self.receipt.read_text())["source_nonce"]
        uri = f"{self.bucket}/cmd-release" if leaf == "cmd-release" else f"{self.bucket}/signing-releases/{nonce}/permit"
        calls = self.calls.read_text().splitlines()
        self.assertEqual(sum(" --if-generation-match=0 " in line and line.endswith(f" {uri}") for line in calls), 1)
        self.assertTrue(any(f" {uri}#" in line for line in calls))
        self.assertNotIn(ANALYSIS_ACTION, self.calls.read_text())

    def test_marker_create_that_committed_before_the_sdk_returned_412(self):
        self.release_upload_after_retry("cmd-release")

    def test_permit_create_that_committed_and_drained_before_the_sdk_returned_412(self):
        self.release_upload_after_retry("permit")

    def assert_drifted_close_is_incomplete(self, leaf, *, read_drain):
        self.prepare_signing()
        self.ready_signing()
        self.calls.write_text("")
        done = self.signing_call("request", "close", code=5, FAKE_SIGNING_IAM_DRIFT_ON_COPY=leaf)
        self.assertIn("IAM policies changed since this hold's admission", done.stderr)
        calls = self.calls.read_text()
        self.assertEqual("/drained#" in calls, read_drain)
        self.assertNotIn(ANALYSIS_ACTION, calls)
        self.assertFalse((self.hold / "signing-drained").exists())
        self.assertIn("|off-incomplete|", (self.hold / "signing-closed").read_text())

    def test_iam_change_as_the_guest_powers_off_prevents_fresh_drain_collection(self):
        self.assert_drifted_close_is_incomplete("permit", read_drain=False)

    def test_iam_change_during_archive_collection_prevents_fresh_positive_records(self):
        self.assert_drifted_close_is_incomplete("DONE", read_drain=True)

    def test_close_with_an_invalidated_seal_can_force_exact_retirement(self):
        self.prepare_signing()
        self.ready_signing()
        uri = f"{self.bucket}/cmd-release"
        self.signing_call("request", "close", code=3, FAKE_SIGNING_RELEASE="hang", ANGELO_GCP_OFF_GRACE_MINUTES="0")
        self.assertIn(uri, objects(self.calls.parent))
        self.calls.write_text("")
        self.signing_call("request", "close", "--force-stop", code=5, FAKE_SIGNING_ETAG_PROJECT="Changed=")
        self.assertIn("|forced-stop|", (self.hold / "signing-closed").read_text())
        self.assertNotIn(uri, objects(self.calls.parent))
        self.assertNotIn("/drained", self.calls.read_text())
        self.assertNotIn(ANALYSIS_ACTION, self.calls.read_text())

    def test_archive_and_absence_without_drain_retire_incomplete(self):
        # An already-off guest that lost its marker-delete reply has this evidence, with no drain witness.
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close", code=5, FAKE_SIGNING_RELEASE="archive-only")
        rows = objects(self.calls.parent)
        self.assertNotIn(f"{self.bucket}/cmd-release", rows)
        self.assertIn(f"{self.bucket}/result/DONE", rows)
        self.assertFalse((self.hold / "signing-drained").exists())
        self.assertIn(b"|off-incomplete|", (self.hold / "signing-closed").read_bytes())
        self.signing_call("request", "close", code=5)
        self.assertNotIn("instances stop", self.calls.read_text())

    def test_close_keeps_origin_live_until_partial_result_is_consumed(self):
        self.prepare_signing()
        self.ready_signing()
        command = f"{self.bucket}/cmd/{self.env['ANGELO_VM_LOCK_SLUG']}-rec-{'4' * 32}.ps1"
        log = f"{self.bucket}/cmd-out/{command.split('/')[-1]}.log"
        uri = f"{self.bucket}/cmd-release"
        seed(self.calls.parent, command, "saved input")
        seed(self.calls.parent, log, "saved result")
        self.signing_call("request", "close", code=3, FAKE_SIGNING_RELEASE="hang", ANGELO_GCP_OFF_GRACE_MINUTES="0")
        self.assertEqual(self.status.read_text(), "RUNNING")
        self.assertFalse((self.hold / "signing-closed").exists())
        self.assertIn(command, objects(self.calls.parent))
        with transaction(self.calls.parent) as state:
            put(state, log + ".exit", "7\n")
            del state["objects"][command]
            put(state, log + ".consumed", "7\n")
            finish_signing_release(self.calls.parent, state, uri, json.loads(self.metadata.read_text()))
        self.calls.write_text("")
        self.signing_call("request", "close")
        self.assertIn(b"|guest-release|", (self.hold / "signing-closed").read_bytes())
        self.assertFalse(any("/cmd-release" in line for line in self.writes()))

    def test_timed_out_origin_retires_incomplete_preserving_live_input(self):
        self.prepare_signing()
        self.ready_signing()
        command = f"{self.bucket}/cmd/{self.env['ANGELO_VM_LOCK_SLUG']}-verify-{'6' * 32}.ps1"
        seed(self.calls.parent, command, "pending original")
        self.signing_call("request", "close", code=5, FAKE_SIGNING_RELEASE="timeout")
        rows = objects(self.calls.parent)
        self.assertIn(command, rows)
        self.assertNotIn(f"{self.bucket}/cmd-release", rows)
        self.assertNotIn(f"{self.bucket}/angelo-windows-lease", rows)
        self.assertIn(b"|off-incomplete|", (self.hold / "signing-closed").read_bytes())
        self.assertFalse((self.hold / "signing-drained").exists())
        self.assertNotIn("instances stop", self.calls.read_text())

    def test_replaced_marker_survives_even_with_archive_and_explicit_force(self):
        self.prepare_signing()
        self.ready_signing()
        uri = f"{self.bucket}/cmd-release"
        self.signing_call("request", "close", code=3, FAKE_SIGNING_RELEASE="replace-marker")
        replacement = objects(self.calls.parent)[uri]
        self.assertEqual(replacement["body"].encode(), (self.hold / "signing-release").read_bytes())
        self.signing_call("request", "close", "--force-stop", code=3)
        self.assertEqual(objects(self.calls.parent)[uri], replacement)
        self.assertFalse((self.hold / "signing-closed").exists())

    def test_replaced_drain_generation_cannot_earn_guest_release(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close", code=3, FAKE_SIGNING_RELEASE="replace-drained")
        self.assertEqual(self.status.read_text(), "TERMINATED")
        self.assertFalse((self.hold / "signing-drained").exists())
        self.assertFalse((self.hold / "signing-closed").exists())
        self.signing_call("request", "close", code=3)

    def test_matching_bytes_with_foreign_metadata_do_not_recover_release(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close", code=3, FAKE_SIGNING_RELEASE_UPLOAD="conflict")
        self.signing_call("request", "close", "--force-stop", code=3)
        self.assertFalse((self.hold / "signing-release-submitted").exists())
        self.assertFalse((self.hold / "signing-closed").exists())
        uri = f"{self.bucket}/cmd-release"
        self.assertEqual(objects(self.calls.parent)[uri]["body"], (self.hold / "signing-release").read_text())
        self.assertTrue((self.hold / "signing-release-submitting-output").is_file())
        with transaction(self.calls.parent) as state:
            del state["objects"][uri]
        self.signing_call("request", "close", "--force-stop", code=3)
        self.reconcile_fake_guard()  # The fixture's rejected upload has no attempt left in flight.
        self.signing_call("request", "close", "--force-stop", code=5)
        self.assertIn("|forced-stop|", (self.hold / "signing-closed").read_text())

    def test_foreign_permit_requires_reconciliation_before_forced_retirement(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close", code=3, FAKE_SIGNING_412_CONFLICT="permit")
        nonce = json.loads(self.receipt.read_text())["source_nonce"]
        uri = f"{self.bucket}/signing-releases/{nonce}/permit"
        foreign = objects(self.calls.parent)[uri]
        self.assertFalse((self.hold / "signing-release-authorized").exists())
        self.signing_call("request", "close", "--force-stop", code=3)
        self.reconcile_fake_guard()
        self.signing_call("request", "close", "--force-stop", code=5)
        rows = objects(self.calls.parent)
        self.assertEqual(rows[uri], foreign)
        self.assertNotIn(f"{self.bucket}/cmd-release", rows)
        self.assertIn("|forced-stop|", (self.hold / "signing-closed").read_text())

    def test_successor_admission_keeps_a_foreign_release_marker(self):
        self.prepare_signing()
        marker = f"{self.bucket}/cmd-release"
        generation = seed(self.calls.parent, marker, "foreign previous marker\n")
        self.refuse_signing_admission()
        self.assertEqual(objects(self.calls.parent)[marker]["generation"], generation)
        self.assertNotIn(ANALYSIS_ACTION, self.calls.read_text())

    def test_close_replay_validates_local_witness_and_rejects_legacy_positive(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close")
        self.calls.write_text("")
        witness = self.hold / "signing-drained"
        raw = witness.read_bytes()
        witness.chmod(0o600)
        witness.write_bytes(raw.replace(b"queue-empty", b"queue-pending"))
        self.signing_call("request", "close", code=3)
        witness.write_bytes(raw)
        self.signing_call("request", "close")
        closed = self.hold / "signing-closed"
        legacy = closed.read_bytes().rsplit(b"|", 1)[0] + b"\n"
        for name in ("signing-closing", "signing-closed"):
            path = self.hold / name
            path.chmod(0o600)
            path.write_bytes(legacy)
        settled = self.hold / "signing-settled"
        old = settled.read_bytes()
        settled.chmod(0o600)
        settled.write_bytes(hashlib.sha256(legacy).hexdigest().encode() + b"|" + old.split(b"|", 1)[1])
        self.signing_call("request", "close", code=3)
        self.assertNotIn("compute instances", self.calls.read_text())
        self.assertEqual(self.shared_writes(), [])

    def test_unconfirmed_release_upload_and_stale_done_leave_live_hold_unresolved(self):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        self.signing_call("request", "close", code=3, FAKE_SIGNING_RELEASE_UPLOAD="unconfirmed")
        self.assertTrue((self.hold / "signing-release-submitting").is_file())
        self.assertFalse((self.hold / "signing-release-submitted").exists())
        self.assertNotIn(f"{self.bucket}/cmd-release", objects(self.calls.parent))
        self.signing_call("request", "close", code=3)  # The unknown write still owns the guard.
        self.reconcile_fake_guard()
        seed(self.calls.parent, f"{self.bucket}/result/DONE", "validate exit code: 0\r\n")
        self.calls.write_text("")
        before = objects(self.calls.parent)
        self.signing_call("request", "close", code=3)
        self.assertEqual(self.status.read_text(), "RUNNING")
        self.assertEqual(objects(self.calls.parent), before)
        self.assertEqual(self.shared_writes(), [])
        self.assertFalse((self.hold / "signing-closing").exists())

    def test_retirement_guard_survives_deleted_lease_and_failed_settlement_publication(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close", code=3, FAKE_SIGNING_BLOCK_CLOSE_RECORD="signing-settled")
        rows = objects(self.calls.parent)
        self.assertNotIn(f"{self.bucket}/angelo-windows-lease", rows)
        self.assertIn(f"{self.bucket}/angelo-windows-operation", rows)
        self.assertNotIn("angelo-signing-hold", json.loads(self.metadata.read_text()))
        self.assertEqual((self.calls.parent / "signing-duration").read_text(), "28800")
        self.assertFalse((self.hold / "signing-closed").exists())
        self.signing_call("request", "close", code=3)
        (self.hold / "signing-settled").rmdir()
        self.reconcile_fake_guard()
        self.signing_call("request", "close")
        self.assertTrue((self.hold / "signing-settled").is_file())

    def test_a_pending_positive_plan_retires_incomplete_if_iam_changes_before_settlement(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close", code=3, FAKE_SIGNING_BLOCK_CLOSE_RECORD="signing-settled")
        closing = self.hold / "signing-closing"
        self.assertIn("|guest-release|", closing.read_text())
        (self.hold / "signing-settled").rmdir()
        self.reconcile_fake_guard()
        self.calls.write_text("")
        self.signing_call("request", "close", code=5, FAKE_SIGNING_ETAG_VM="Changed=")
        self.assertIn("|off-incomplete|", closing.read_text())
        self.assertNotIn(ANALYSIS_ACTION, self.calls.read_text())
        self.assertNotIn("/drained", self.calls.read_text())
        raw = closing.read_bytes()
        self.assertEqual(raw, (self.hold / "signing-closed").read_bytes())
        self.assertTrue((self.hold / "signing-settled").read_text().startswith(hashlib.sha256(raw).hexdigest() + "|"))

    def assert_settled_close_after_successor(self, *, successor_off):
        self.prepare_signing(interface3=True)
        self.ready_signing()
        prior_env, prior_hold = self.env.copy(), self.hold
        old_boot = (prior_hold / "signing-start").read_text()
        closed = prior_hold / "signing-closed"
        self.signing_call("request", "close", code=3, FAKE_SIGNING_BLOCK_CLOSE_RECORD="signing-closed")
        plan = (prior_hold / "signing-closing").read_bytes()
        self.assertIn(b"|guest-release|", plan)
        self.assertTrue((prior_hold / "signing-settled").is_file())
        self.assertNotIn(f"{self.bucket}/angelo-windows-lease", objects(self.calls.parent))
        closed.rmdir()

        token = "d" * 32
        self.hold = prior_hold.parent / f"hold-{token}"
        self.hold.mkdir(mode=0o700)
        self.receipt = self.hold / "ownership.json"
        self.env.update(ANGELO_VM_LOCK_SLUG=f"cut220-{token}", ANGELO_GCP_OWNERSHIP_RECEIPT=str(self.receipt))
        self.ready_signing()
        self.assertNotEqual((self.hold / "signing-start").read_text(), old_boot)
        if successor_off:
            self.signing_call("request", "close")
        else:
            seed(self.calls.parent, f"{self.bucket}/result/DONE", "validate exit code: 0\r\n")
        before = objects(self.calls.parent), self.metadata.read_bytes(), self.status.read_bytes()
        self.assertEqual(before[2], b"TERMINATED" if successor_off else b"RUNNING")
        self.calls.write_text("")
        self.signing_call("request", "close", **prior_env)
        self.assertEqual(closed.read_bytes(), plan)
        self.signing_call("request", "close", **prior_env)
        self.assertEqual((objects(self.calls.parent), self.metadata.read_bytes(), self.status.read_bytes()), before)
        self.assertEqual(self.shared_writes(), [])
        self.assertNotIn("compute instances", self.calls.read_text())

    def test_settled_close_publishes_while_successor_is_live(self):
        self.assert_settled_close_after_successor(successor_off=False)

    def test_settled_close_publishes_after_successor_finishes(self):
        self.assert_settled_close_after_successor(successor_off=True)

    def interrupt_after_lease_create(self):
        self.prepare_signing()
        account = "retirement-builder@proj.iam.gserviceaccount.com"
        self.env.update(ANGELO_GCP_BUILDER_ACCOUNT=account, FAKE_SIGNING_ACCOUNT=account)
        self.refuse_signing_admission(FAKE_UNCERTAIN_CREATE="angelo-windows-lease")
        self.assertEqual((self.hold / "signing-account").read_text(), f"{account}\n")
        self.assertTrue((self.hold / "signing-intent").is_file())
        self.assertNotIn("angelo-lock", json.loads(self.metadata.read_text()))
        self.assertNotIn("angelo-lock-generation", json.loads(self.metadata.read_text()))
        del self.env["ANGELO_GCP_BUILDER_ACCOUNT"]
        self.signing_call("request", "close", code=3)
        self.reconcile_fake_guard()
        return f"{self.bucket}/angelo-windows-lease"

    def test_pre_receipt_close_retires_exact_cold_lease_before_vm_lock_write(self):
        lease = self.interrupt_after_lease_create()
        row = objects(self.calls.parent)[lease]
        self.calls.write_text("")
        self.signing_call("request", "close")
        closed = (self.hold / "signing-closed").read_text()
        self.assertIn(f"|never-started|untouched|{row['body'].split('|')[-1].strip()}|{row['generation']}|-|", closed)
        self.assertNotIn(lease, objects(self.calls.parent))
        self.assertIn(f"{self.bucket}/signing-fences/{self.env['ANGELO_VM_LOCK_SLUG']}", objects(self.calls.parent))
        self.assertTrue(any(f"--if-generation-match={row['generation']} {lease}" in line for line in self.shared_writes()))
        self.assertFalse(any("compute instances" in line for line in self.writes()))

    def test_pre_receipt_scope_cannot_retire_a_recreated_lease_with_the_same_record(self):
        self.prepare_signing()
        self.signing_call("redo", "--signing-hold", code=3, FAKE_SIGNING_MOVE_SOURCE="1")
        self.assertFalse(self.receipt.exists())
        lease = f"{self.bucket}/angelo-windows-lease"
        original = objects(self.calls.parent)[lease]
        self.assertTrue((self.hold / "signing-scope").read_text().startswith(original["generation"] + "|"))
        replacement = seed(self.calls.parent, lease, original["body"])
        self.assertNotEqual(replacement, original["generation"])
        metadata = json.loads(self.metadata.read_text())
        metadata["angelo-lock-generation"] = replacement
        self.metadata.write_text(json.dumps(metadata))
        before = objects(self.calls.parent), self.metadata.read_bytes()
        self.calls.write_text("")

        done = self.signing_call("request", "close", code=3)
        self.assertIn("lease generation differs from the saved signing scope", done.stderr)
        self.assertEqual((objects(self.calls.parent), self.metadata.read_bytes()), before)
        self.assertFalse((self.hold / "signing-closing").exists())
        self.assertEqual(self.shared_writes(), [])

    def test_pre_receipt_close_refuses_mixed_metadata_and_changed_cold_identity(self):
        lease = self.interrupt_after_lease_create()
        original = self.metadata.read_text()
        row = objects(self.calls.parent)[lease]
        self.calls.write_text("")
        for key, value in (("angelo-lock-generation", row["generation"]), ("angelo-lock", "")):
            with self.subTest(key=key):
                self.metadata.write_text(json.dumps(json.loads(original) | {key: value}))
                self.signing_call("request", "close", code=3)
        self.metadata.write_text(original)
        self.signing_call("request", "close", code=3, FAKE_SIGNING_INSTANCE_ID="8074551")
        (self.calls.parent / "signing-start").write_text("2026-09-18T08:09:41Z")
        self.signing_call("request", "close", code=3)
        self.assertEqual(objects(self.calls.parent)[lease], row)
        self.assertFalse((self.hold / "signing-closed").exists())
        self.assertEqual(self.shared_writes(), [])

    def test_pre_receipt_close_refuses_foreign_nonce_at_same_slug(self):
        lease = self.interrupt_after_lease_create()
        fields = objects(self.calls.parent)[lease]["body"].split("|")
        fields[-2] = "12-34-" + "f" * 32
        seed(self.calls.parent, lease, "|".join(fields))
        before = objects(self.calls.parent)
        self.calls.write_text("")
        self.signing_call("request", "close", code=3)
        self.assertEqual(objects(self.calls.parent), before)
        self.assertEqual(self.shared_writes(), [])

    def test_pre_receipt_close_refuses_lease_replaced_at_conditional_delete(self):
        lease = self.interrupt_after_lease_create()
        original = objects(self.calls.parent)[lease]
        self.signing_call("request", "close", code=3, FAKE_REPLACE_AT_DELETE="angelo-windows-lease")
        current = objects(self.calls.parent)[lease]
        self.assertNotEqual(current["generation"], original["generation"])
        self.assertEqual(current["body"], "replacement owner\n")
        self.assertFalse((self.hold / "signing-settled").exists())
        self.assertFalse((self.hold / "signing-closed").exists())


if __name__ == "__main__":
    unittest.main()
