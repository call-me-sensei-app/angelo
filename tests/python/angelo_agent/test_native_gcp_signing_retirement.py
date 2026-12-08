# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline retirement tests for the originating operation guard and grace deadline."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

from concurrent.futures import ThreadPoolExecutor
import os
import shutil
import unittest

from gcp_windows_dry_run_fixture import SigningHoldFixture
from gcp_windows_fake_iam import ANALYSIS_ACTION
from gcp_windows_fake_storage import objects, seed, transaction
from host_test_policy import environment_skip


@unittest.skipIf(os.name == "nt" or not shutil.which("bash") or not shutil.which("git"), environment_skip(
    "the Windows signing hold launcher requires Bash and Git on the workstation"))
class SigningRetirement(SigningHoldFixture):
    def test_close_reconciles_the_exact_guard_before_publishing_success(self):
        self.prepare_signing()
        self.ready_signing()
        leaf = "angelo-windows-operation"
        guard = f"{self.bucket}/{leaf}"
        finished, closed = (self.hold / name for name in ("signing-guard-finished", "signing-closed"))
        self.signing_call("request", "close", code=3, FAKE_PAUSE_DELETE=leaf)
        pin = (self.hold / "signing-close-guard").read_text()
        origin = objects(self.calls.parent)[guard]
        self.assertTrue(pin.endswith(f"|{origin['generation']}|{origin['body']}"))
        self.assertTrue((self.hold / "signing-settled").is_file())
        for fault in ({"FAKE_PAUSE_DELETE": leaf}, {"FAKE_LOCK_LIST_FAIL": leaf}):
            self.signing_call("request", "close", code=3, **fault)
            self.assertEqual(objects(self.calls.parent)[guard], origin)
            self.assertFalse(finished.exists())
            self.assertFalse(closed.exists())

        self.calls.write_text("")
        self.signing_call("request", "close")
        self.assertNotIn(guard, objects(self.calls.parent))
        self.assertIn(f"storage rm --quiet --if-generation-match={origin['generation']} {guard}", self.calls.read_text())
        self.assertNotIn("compute instances", self.calls.read_text())
        self.assertEqual(finished.read_text(), pin)
        self.assertIn(b"|guest-release|", closed.read_bytes())
        self.calls.write_text("")
        finished.chmod(0o600)
        finished.write_text(pin.rstrip("\n"))
        self.signing_call("request", "close", code=3)
        self.assertEqual(self.calls.read_text(), "")

    def test_lost_guard_delete_reply_can_be_reconciled_during_a_successor_boot(self):
        self.prepare_signing()
        self.ready_signing()
        leaf = "angelo-windows-operation"
        guard = f"{self.bucket}/{leaf}"
        self.signing_call("request", "close", code=3, FAKE_LOST_DELETE=leaf)
        self.assertNotIn(guard, objects(self.calls.parent))
        prior_env, prior_hold = self.env.copy(), self.hold
        self.assertFalse((prior_hold / "signing-guard-finished").exists())
        self.assertFalse((prior_hold / "signing-closed").exists())

        successor = "3" * 32
        self.hold = prior_hold.parent / f"hold-{successor}"
        self.hold.mkdir(mode=0o700)
        self.receipt = self.hold / "ownership.json"
        self.env.update(ANGELO_VM_LOCK_SLUG=f"cut220-{successor}", ANGELO_GCP_OWNERSHIP_RECEIPT=str(self.receipt))
        self.ready_signing()
        seed(self.calls.parent, guard, f"proj|us-central1-a|vm|cut220-{successor}|{'7' * 32}\n")
        before = objects(self.calls.parent), self.metadata.read_bytes(), self.status.read_bytes()
        self.assertEqual(before[2], b"RUNNING")

        self.calls.write_text("")
        self.signing_call("request", "close", **prior_env)
        self.assertIn(b"|guest-release|", (prior_hold / "signing-closed").read_bytes())
        self.assertEqual((objects(self.calls.parent), self.metadata.read_bytes(), self.status.read_bytes()), before)
        self.assertIn(f"storage ls {guard}", self.calls.read_text())
        self.assertEqual(self.writes(), [])
        self.assertNotIn("compute instances", self.calls.read_text())
        self.calls.write_text("")
        self.signing_call("request", "close", **prior_env)
        self.assertEqual(self.calls.read_text(), "")

    def test_close_replay_accepts_concurrent_identical_publications(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "close")
        closed = self.hold / "signing-closed"
        expected = closed.read_bytes()
        closed.unlink()
        self.calls.write_text("")
        with ThreadPoolExecutor(max_workers=2) as threads:
            attempts = [threads.submit(self.run_script, "request", "close") for _ in range(2)]
            for attempt in attempts:
                done = attempt.result(timeout=60)
                self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(closed.read_bytes(), expected)
        self.assertEqual(self.calls.read_text(), "")
        closed.unlink()
        closed.write_bytes(b"conflicting plan\n")
        closed.chmod(0o600)
        self.signing_call("request", "close", code=3)
        self.assertEqual(closed.read_bytes(), b"conflicting plan\n")

    def test_older_settled_bytes_require_authoritative_guard_absence(self):
        self.prepare_signing()
        self.signing_call("request", "close")
        (self.hold / "signing-close-guard").unlink()
        finished = self.hold / "signing-guard-finished"
        finished.unlink()
        closed = self.hold / "signing-closed"
        guard = f"{self.bucket}/angelo-windows-operation"
        seed(self.calls.parent, guard, "another operation\n")
        before = objects(self.calls.parent)
        self.calls.write_text("")
        self.signing_call("request", "close", code=3)
        self.assertFalse(finished.exists())
        self.assertEqual(objects(self.calls.parent), before)
        self.assertEqual(self.writes(), [])
        with transaction(self.calls.parent) as state:
            del state["objects"][guard]
        closed.unlink()
        self.signing_call("request", "close")
        self.assertTrue(finished.read_text().startswith("guard-absent-v1|"))
        self.assertIn(b"|never-started|", closed.read_bytes())

    def test_force_preserves_an_authorized_grace_after_iam_drift(self):
        self.prepare_signing()
        self.ready_signing()
        sleeper = self.bin_dir / "sleep"
        sleeper.write_text('#!/bin/bash\nkill -TERM "$PPID"\n')
        sleeper.chmod(0o755)
        self.signing_call("request", "close", code=143, FAKE_SIGNING_RELEASE="hang", ANGELO_GCP_OFF_GRACE_MINUTES="5")
        plan = self.hold / "signing-release"
        stored = plan.read_bytes()
        pin = self.hold / "signing-release-authorized"
        authorized = pin.read_bytes()
        self.assertEqual(self.status.read_text(), "RUNNING")

        sleeper.write_text('#!/bin/bash\nprintf TERMINATED > "$SIGNING_FIXTURE_STATUS"\n')
        self.calls.write_text("")
        self.signing_call("request", "close", "--force-stop", code=5, FAKE_SIGNING_ETAG_PROJECT="Changed=",
                          SIGNING_FIXTURE_STATUS=str(self.status), ANGELO_GCP_OFF_GRACE_MINUTES="0")
        self.assertIn(b"|off-incomplete|", (self.hold / "signing-closed").read_bytes())
        self.assertEqual((plan.read_bytes(), pin.read_bytes()), (stored, authorized))
        self.assertFalse((self.hold / "signing-force-stop").exists())
        self.assertFalse((self.hold / "signing-drained").exists())
        calls = self.calls.read_text()
        self.assertNotIn("instances stop", calls)
        self.assertNotIn("/drained", calls)
        self.assertNotIn(ANALYSIS_ACTION, calls)

    def test_iam_drift_after_marker_creation_blocks_a_new_permit(self):
        self.prepare_signing()
        self.ready_signing()
        self.calls.write_text("")
        done = self.signing_call("request", "close", code=3, FAKE_SIGNING_IAM_DRIFT_ON_COPY="cmd-release")
        self.assertIn("IAM policies changed since this hold's admission", done.stderr)
        self.assertTrue((self.hold / "signing-release-submitted").is_file())
        self.assertFalse((self.hold / "signing-release-authorizing").exists())
        self.assertFalse(any(line.endswith("/permit") for line in self.writes()))
        self.assertNotIn(ANALYSIS_ACTION, self.calls.read_text())


if __name__ == "__main__":
    unittest.main()
