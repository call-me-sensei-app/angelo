# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline signing create-only writes with an ambiguous Cloud SDK retry."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import os
import shutil
import unittest

from gcp_windows_dry_run_fixture import SigningHoldFixture
from gcp_windows_fake_iam import ANALYSIS_ACTION
from gcp_windows_fake_storage import finish_signing_release, objects, put, transaction
from host_test_policy import environment_skip


@unittest.skipIf(os.name == "nt" or not shutil.which("bash") or not shutil.which("git"), environment_skip(
    "the Windows signing hold launcher requires Bash and Git on the workstation"))
class SigningCreates(SigningHoldFixture):
    def assert_late_release_create(self, leaf):
        self.prepare_signing()
        self.ready_signing()
        nonce = json.loads(self.receipt.read_text())["source_nonce"]
        marker = f"{self.bucket}/cmd-release"
        uri = marker if leaf == "cmd-release" else f"{self.bucket}/signing-releases/{nonce}/permit"
        guard = f"{self.bucket}/angelo-windows-operation"
        self.calls.write_text("")
        self.signing_call("request", "close", "--force-stop", code=3, FAKE_SIGNING_412_LATE_CREATE=leaf)
        before = objects(self.calls.parent)
        self.assertNotIn(uri, before)
        self.assertIn(guard, before)
        self.signing_call("request", "close", "--force-stop", code=3)
        self.assertEqual(objects(self.calls.parent), before)
        self.assertFalse((self.hold / "signing-closed").exists())
        self.assertNotIn("instances stop", self.calls.read_text())

        with transaction(self.calls.parent) as state:
            pending = state["pending_creates"].pop(uri)
            generation = put(state, uri, **pending)
            if leaf == "permit":
                finish_signing_release(self.calls.parent, state, marker, json.loads(self.metadata.read_text()))
            del state["objects"][guard]  # Control-plane reconciliation of the now-completed original write.
        self.signing_call("request", "close")
        self.assertIn(b"|guest-release|", (self.hold / "signing-closed").read_bytes())
        pin = "signing-release-submitted" if leaf == "cmd-release" else "signing-release-authorized"
        self.assertTrue((self.hold / pin).read_bytes().endswith(f"|{generation}\n".encode()))
        calls = self.calls.read_text().splitlines()
        self.assertEqual(sum("--if-generation-match=0" in line and line.endswith(f" {uri}") for line in calls), 1)
        self.assertFalse(any(ANALYSIS_ACTION in line for line in calls))

    def test_marker_retry_412_with_absent_readback_leaves_the_original_pending(self):
        self.assert_late_release_create("cmd-release")

    def test_permit_retry_412_with_absent_readback_leaves_the_original_pending(self):
        self.assert_late_release_create("permit")

    def assert_pending_identical_put(self, fault, *, foreign):
        self.prepare_signing()
        self.ready_signing()
        leaf = "signed-payload.json"
        uri = f"{self.frozen}/{leaf}"
        done = self.signing_call("request", "put-identical", str(self.payload_map), uri, code=3, **{fault: leaf})
        self.assertIn("HTTPError 412:", done.stderr)
        rows = objects(self.calls.parent)
        self.assertEqual(uri in rows, foreign)
        if foreign:
            self.assertEqual(rows[uri]["body"].encode(), self.payload_map.read_bytes())
        self.assertIn(f"{self.bucket}/angelo-windows-operation", rows)
        self.signing_call("request", "close", "--force-stop", code=3)
        self.assertEqual(objects(self.calls.parent), rows)

    def test_binary_retry_412_with_absent_readback_keeps_the_operation_pending(self):
        self.assert_pending_identical_put("FAKE_SIGNING_412_LATE_CREATE", foreign=False)

    def test_binary_retry_412_cannot_reuse_the_competitors_identical_bytes(self):
        self.assert_pending_identical_put("FAKE_SIGNING_412_CONFLICT", foreign=True)

    def test_create_only_signing_lease_conflict_leaves_the_operation_guard(self):
        self.prepare_signing()
        done = self.refuse_signing_admission(FAKE_SIGNING_412_CONFLICT="angelo-windows-lease")
        self.assertIn("HTTPError 412:", done.stderr)
        before = objects(self.calls.parent)
        self.assertIn(f"{self.bucket}/angelo-windows-operation", before)
        self.signing_call("request", "close", code=3)
        self.assertEqual(objects(self.calls.parent), before)
        self.assertNotIn(ANALYSIS_ACTION, self.calls.read_text())

    def test_fence_retry_412_cannot_claim_the_competitors_matching_record(self):
        self.prepare_signing()
        slug = self.env["ANGELO_VM_LOCK_SLUG"]
        self.signing_call("request", "close", code=3, FAKE_SIGNING_412_CONFLICT=slug)
        before = objects(self.calls.parent)
        self.assertIn(f"{self.bucket}/angelo-windows-operation", before)
        self.assertEqual(before[f"{self.bucket}/signing-fences/{slug}"]["body"],
                         f"proj|us-central1-a|vm|proj-vm|{slug}|never-acquire\n")
        self.assertFalse((self.hold / "signing-closing").exists())
        self.signing_call("request", "close", code=3)
        self.assertEqual(objects(self.calls.parent), before)


if __name__ == "__main__":
    unittest.main()
