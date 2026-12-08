# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A signing hold analyses effective IAM exactly once, at admission, and refuses when IAM changes afterwards.

Found natively: Policy Analyzer allows 20 analyses a day per project, and four ran on every hold request, so one
cut's requests spent the day's quota. The hold now seals the IAM fingerprint its analysis read (every ancestor's
policy etag, the bucket, builder account and VM policies, and the custom roles they can name); later requests only
re-read that fingerprint, and nothing ever re-queries the analyzer.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import os
import re
import shutil
import unittest

from gcp_windows_dry_run_fixture import SigningHoldFixture
from gcp_windows_fake_iam import ANALYSIS_ACTION
from host_test_policy import environment_skip


@unittest.skipIf(os.name == "nt" or not shutil.which("bash") or not shutil.which("git"), environment_skip(
    "the Windows signing hold launcher requires Bash and Git on the workstation"))
class SigningIamSeal(SigningHoldFixture):
    writer = "serviceAccount:automation@tenant-project.iam.gserviceaccount.com"
    project_resource = "//cloudresourcemanager.googleapis.com/projects/proj"
    key = {"name": "projects/proj/serviceAccounts/vm-build@proj.iam.gserviceaccount.com/keys/fixture",
           "keyType": "USER_MANAGED"}

    def analyses(self):
        return sum(ANALYSIS_ACTION in line for line in self.calls.read_text().splitlines())

    def reviewed_grant(self, kind="bucket", permission="storage.objects.create", role="roles/storage.objectCreator"):
        resource = {"bucket": "//storage.googleapis.com/projects/_/buckets/proj-vm",
                    "account": "//iam.googleapis.com/projects/proj/serviceAccounts/vm-build@proj.iam.gserviceaccount.com"}
        return json.dumps([{"attachedResourceFullName": self.project_resource, "fullyExplored": True,
                            "iamBinding": {"role": role, "members": [self.writer]},
                            "identityList": {"identities": [{"name": self.writer}]},
                            "accessControlLists": [{"accesses": [{"permission": permission}],
                                                    "resources": [{"fullResourceName": resource[kind]}]}]}])

    def admit(self, **env):
        self.prepare_signing()
        self.env.update(env)
        self.signing_call("redo", "--signing-hold")
        self.assertTrue((self.hold / "signing-iam-fingerprint").is_file())
        self.assertEqual(self.analyses(), 4)
        self.calls.write_text("")

    def test_requests_after_admission_reuse_the_sealed_analysis(self):
        self.admit()
        self.signing_call("request", "ready")
        self.signing_call("request", "ties", f"angelo-release-gated-msi-sha256={self.gated}",
                          f"angelo-release-signed-payload-sha256={self.payload}")
        self.assertEqual(self.analyses(), 0)
        # The cheap reads still run on every request.
        calls = self.calls.read_text()
        for read in ("storage buckets get-iam-policy", "org-policies describe", "organizations get-iam-policy",
                     "iam roles list --organization=967537515409", "storage managed-folders list",
                     "iam service-accounts keys list --iam-account=vm-build@proj.iam.gserviceaccount.com --managed-by=user"):
            self.assertIn(read, calls)

    def test_each_changed_iam_input_refuses_the_hold_without_analysing(self):
        ancestors = "project\tproj\nfolder\t13579\norganization\t967537515409\n"
        changes = {"organization": dict(FAKE_SIGNING_ETAG_ORGANIZATION="BwNew="),
                   "folder": dict(FAKE_SIGNING_ETAG_FOLDER="BwNew="),
                   "project": dict(FAKE_SIGNING_ETAG_PROJECT="BwNew="),
                   "account": dict(FAKE_SIGNING_ETAG_ACCOUNT="BwNew="),
                   "vm": dict(FAKE_SIGNING_ETAG_VM="BwNew="),
                   "organization role": dict(FAKE_SIGNING_ROLES_ORGANIZATION="organizations/967537515409/roles/x\tBw="),
                   "project role": dict(FAKE_SIGNING_ROLES_PROJECT="projects/proj/roles/fixtureOperator\tBwEdited="),
                   "bucket": dict(FAKE_SIGNING_BUCKET_IAM=json.dumps({"etag": "CAF=", "bindings": [
                       {"role": "roles/storage.objectAdmin",
                        "members": ["serviceAccount:vm-build@proj.iam.gserviceaccount.com"]}]}))}
        self.admit(FAKE_SIGNING_ANCESTORS=ancestors)
        self.signing_call("request", "ready")
        ready = (self.hold / "signing-ready").read_bytes()
        for name, change in changes.items():
            with self.subTest(change=name):
                self.calls.write_text("")
                done = self.signing_call("request", "ties", f"angelo-release-gated-msi-sha256={self.gated}",
                                         f"angelo-release-signed-payload-sha256={self.payload}", code=3, **change)
                self.assertIn("IAM policies changed since this hold's admission", done.stderr)
                self.assertEqual(self.analyses(), 0)
                self.assertEqual((self.hold / "signing-ready").read_bytes(), ready)

    def test_a_whole_hold_makes_exactly_four_analyses(self):
        self.prepare_signing()
        self.ready_signing()
        self.signing_call("request", "put-identical", str(self.payload_map), f"{self.frozen}/signed-payload.json")
        self.status.write_text("TERMINATED")
        self.signing_call("request", "close", code=5)
        self.assertEqual(self.analyses(), 4)

    def test_a_quota_answer_refuses_admission_without_asking_again(self):
        self.prepare_signing()
        done = self.refuse_signing_admission(FAKE_SIGNING_ANALYSIS_QUOTA="account")
        self.assertIn("RESOURCE_EXHAUSTED", done.stderr)
        calls = [line for line in self.calls.read_text().splitlines() if ANALYSIS_ACTION in line]
        self.assertEqual(len(calls), 2, calls)   # bucket, then the refused account query: never repeated
        self.assertIn("%2FserviceAccounts%2F", calls[-1])
        self.signing_call("redo", "--signing-hold", code=3)
        self.assertEqual(self.analyses(), 2)

    def test_a_narrowed_review_refuses_without_analysing(self):
        self.admit(FAKE_SIGNING_ANALYSIS_BUCKET=self.reviewed_grant(), ANGELO_GCP_SIGNING_ACCEPTED_WRITERS=self.writer)
        done = self.signing_call("request", "ready", code=3, ANGELO_GCP_SIGNING_ACCEPTED_WRITERS="")
        self.assertIn(f"sealed exception {self.writer}|", done.stderr)
        self.assertIn("is no longer an accepted writer", done.stderr)
        self.assertEqual(self.analyses(), 0)
        self.assertFalse((self.hold / "signing-ready").exists())

    def test_the_cross_project_policy_is_checked_on_every_request(self):
        self.admit()
        policy = json.dumps({"constraint": "constraints/iam.disableCrossProjectServiceAccountUsage",
                             "booleanPolicy": {"enforced": False}})
        done = self.signing_call("request", "ready", code=3, FAKE_SIGNING_ORG_POLICY=policy)
        self.assertIn("cross-project service account use is not prohibited", done.stderr)
        self.assertFalse((self.hold / "signing-ready").exists())

    def refuses_second_snapshot(self, **change):
        self.prepare_signing()
        done = self.refuse_signing_admission(**change)
        self.assertIn("IAM policies changed during the writer analysis", done.stderr)
        self.assertFalse((self.hold / "signing-iam-fingerprint").exists())
        self.assertFalse((self.hold / "signing-writer-exceptions").exists())
        self.assertEqual(self.analyses(), 4)
        return done

    def test_vm_policy_change_during_analysis_refuses_admission(self):
        self.refuses_second_snapshot(FAKE_SIGNING_NEXT_ETAG_VM="BwChanged=")

    def test_ancestors_are_relisted_after_analysis(self):
        self.refuses_second_snapshot(FAKE_SIGNING_ANCESTORS="project\tproj\nfolder\t23456\n",
                                     FAKE_SIGNING_NEXT_ANCESTORS="project\tproj\nfolder\t73469\n")
        self.assertIn("folders get-iam-policy 73469", self.calls.read_text())

    def test_bucket_policy_is_read_again_after_analysis(self):
        self.refuses_second_snapshot(FAKE_SIGNING_NEXT_BUCKET_IAM=json.dumps({"bindings": [
            {"role": "roles/storage.objectAdmin", "members": ["serviceAccount:vm-build@proj.iam.gserviceaccount.com"]},
            {"role": "roles/storage.legacyBucketReader", "members": ["projectViewer:proj"]}], "etag": "CAF="}))

    def test_bucket_settings_are_read_again_after_analysis(self):
        self.refuses_second_snapshot(FAKE_SIGNING_NEXT_BUCKET_INFO=json.dumps(dict(
            name="proj-vm", projectNumber="123456789012", softDeletePolicy={"retentionDurationSeconds": "0"},
            iamConfiguration=dict(uniformBucketLevelAccess={"enabled": True}, publicAccessPrevention="enforced"))))

    def test_disabling_cross_project_policy_during_analysis_refuses(self):
        done = self.refuses_second_snapshot(FAKE_SIGNING_NEXT_ORG_POLICY=json.dumps({
            "constraint": "constraints/iam.disableCrossProjectServiceAccountUsage", "booleanPolicy": {"enforced": False}}))
        self.assertIn("cross-project service account use is not prohibited", done.stderr)

    def test_managed_folder_added_during_analysis_refuses(self):
        done = self.refuses_second_snapshot(FAKE_SIGNING_NEXT_MANAGED_FOLDERS='[{"name":"managed"}]')
        self.assertIn("the builder bucket has managed folders", done.stderr)

    def test_every_live_input_is_read_on_both_sides_of_analysis(self):
        self.prepare_signing()
        self.signing_call("redo", "--signing-hold", FAKE_SIGNING_ANCESTORS="project\tproj\nfolder\t8135\norganization\t7135")
        lines = self.calls.read_text().splitlines()
        indices = [index for index, line in enumerate(lines) if ANALYSIS_ACTION in line]
        self.assertEqual(len(indices), 4)
        live_snapshots = [index for index in range(indices[-1] + 1, len(lines)) if "storage buckets describe " in lines[index]]
        after_analysis = lines[live_snapshots[0]:live_snapshots[1]]
        for command in ("storage buckets describe", "storage buckets get-iam-policy", "projects describe",
                        "projects get-ancestors", "projects get-iam-policy", "folders get-iam-policy",
                        "organizations get-iam-policy", "roles list --project", "roles list --organization",
                        "org-policies describe", "managed-folders list", "service-accounts get-iam-policy",
                        "service-accounts keys list", "instances get-iam-policy"):
            with self.subTest(command=command):
                self.assertEqual(sum(command in line for line in lines[:indices[0]]), 1)
                self.assertEqual(sum(command in line for line in after_analysis), 1)

    def refuse_before_analysis(self, **fault):
        self.prepare_signing()
        done = self.refuse_signing_admission(**fault)
        self.assertEqual(self.analyses(), 0)
        return done

    def test_managed_folders_refuse_admission(self):
        done = self.refuse_before_analysis(FAKE_SIGNING_MANAGED_FOLDERS='[{"name":"input/"}]')
        self.assertIn("the builder bucket has managed folders", done.stderr)

    def test_an_unreadable_vm_policy_refuses_admission(self):
        done = self.refuse_before_analysis(FAKE_SIGNING_POLICY_DENIED="ETAG_VM")
        self.assertIn("PERMISSION_DENIED: getIamPolicy", done.stderr)

    def test_an_unreadable_organization_policy_refuses_admission(self):
        done = self.refuse_before_analysis(FAKE_SIGNING_POLICY_DENIED="ETAG_ORGANIZATION")
        self.assertIn("PERMISSION_DENIED: getIamPolicy", done.stderr)

    def test_an_empty_fingerprint_input_refuses_before_analysis(self):
        done = self.refuse_before_analysis(FAKE_SIGNING_ETAG_ACCOUNT="")
        self.assertIn("account.etag has no valid IAM etag", done.stderr)

    def test_an_existing_user_managed_builder_key_refuses_before_analysis(self):
        done = self.refuse_before_analysis(FAKE_SIGNING_ACCOUNT_KEYS=json.dumps([self.key]))
        self.assertIn("has user-managed keys", done.stderr)

    def test_a_disabled_user_managed_builder_key_also_refuses(self):
        done = self.refuse_before_analysis(FAKE_SIGNING_ACCOUNT_KEYS=json.dumps([dict(self.key, disabled=True)]))
        self.assertIn("has user-managed keys", done.stderr)

    def test_unreadable_builder_key_inventory_refuses_before_analysis(self):
        done = self.refuse_before_analysis(FAKE_SIGNING_POLICY_DENIED="ACCOUNT_KEYS")
        self.assertIn("could not list user-managed keys", done.stderr)

    def test_a_key_appearing_during_analysis_refuses_the_second_snapshot(self):
        done = self.refuses_second_snapshot(FAKE_SIGNING_NEXT_ACCOUNT_KEYS=json.dumps([self.key]))
        self.assertIn("has user-managed keys", done.stderr)

    def test_ready_refuses_new_keys_and_unusable_inventories_without_analysing(self):
        self.admit()
        cases = (
            ({"FAKE_SIGNING_ACCOUNT_KEYS": json.dumps([self.key])}, "has user-managed keys"),
            ({"FAKE_SIGNING_ACCOUNT_KEYS": "{}"}, "the list is invalid"),
            ({"FAKE_SIGNING_ACCOUNT_KEYS": "["}, "REFUSED: signing IAM policy"),
            ({"FAKE_SIGNING_POLICY_DENIED": "ACCOUNT_KEYS"}, "could not list user-managed keys"),
        )
        for env, message in cases:
            with self.subTest(env=env):
                done = self.signing_call("request", "ready", code=3, **env)
                self.assertIn(message, done.stderr)
                self.assertFalse((self.hold / "signing-ready").exists())
        self.signing_call("request", "ready")
        self.assertEqual(self.analyses(), 0)

    def assert_boot_drift_refuses(self, after, blocked, *, receipt=False):
        self.prepare_signing()
        done = self.signing_call("redo", "--signing-hold", code=3, FAKE_SIGNING_IAM_DRIFT_AFTER=after)
        self.assertIn("IAM policies changed since this hold's admission", done.stderr)
        self.assertTrue(any(re.search(after, line) for line in self.writes()))
        self.assertFalse(any(re.search(blocked, line) for line in self.writes()))
        self.assertNotIn("instances start", self.calls.read_text())
        self.assertFalse((self.hold / "signing-start-pending").exists())
        self.assertEqual(self.receipt.is_file(), receipt)
        self.assertEqual(self.analyses(), 4)

    def test_drift_after_admission_blocks_the_first_source_write(self):
        self.assert_boot_drift_refuses(r"remove-metadata .*--keys=.*angelo-release-sign-set-sha256", r"storage cp .*/input/")

    def test_drift_after_pending_commit_blocks_the_source_bundle(self):
        self.assert_boot_drift_refuses(r"storage cp .*/input/pending-commit$", r"storage cp .*/input/send-")

    def test_drift_after_the_source_bundle_blocks_its_manifest(self):
        self.assert_boot_drift_refuses(r"storage cp .*/input/send-[^ ]+/$", r"storage cp .*/send\.json$")

    def test_drift_after_the_source_manifest_blocks_guest_tools(self):
        self.assert_boot_drift_refuses(r"storage cp .*/send\.json$", r"storage cp .*/tools/$")

    def test_drift_after_guest_tools_blocks_boot_metadata(self):
        self.assert_boot_drift_refuses(r"storage cp .*/tools/$", r"add-metadata .*--metadata-from-file=")

    def test_drift_after_boot_metadata_blocks_the_receipt_and_scheduling(self):
        self.assert_boot_drift_refuses(r"add-metadata .*--metadata-from-file=", r"set-scheduling .*--max-run-duration=150m")

    def test_drift_after_scheduling_blocks_start(self):
        self.assert_boot_drift_refuses(r"set-scheduling .*--max-run-duration=150m", r"instances start", receipt=True)

    def test_the_selected_account_must_be_attached_before_analysis(self):
        done = self.refuse_before_analysis(ANGELO_GCP_BUILDER_ACCOUNT="unattached-builder@proj.iam.gserviceaccount.com")
        self.assertIn("expected the dedicated builder service account", done.stderr)

    def test_invalid_access_token_spends_no_analysis_requests(self):
        done = self.refuse_before_analysis(FAKE_SIGNING_ACCESS_TOKEN="malformed\nfixture-token")
        self.assertIn("could not obtain an access token", done.stderr)
        self.assertNotIn("fixture-token", done.stderr)

    def test_managed_folders_created_after_admission_refuse_the_next_request(self):
        self.admit()
        done = self.signing_call("request", "ready", code=3, FAKE_SIGNING_MANAGED_FOLDERS='[{"name":"input/"}]')
        self.assertIn("the builder bucket has managed folders", done.stderr)
        self.assertFalse((self.hold / "signing-ready").exists())

    def test_even_canonical_alterations_to_the_reviewed_exceptions_refuse(self):
        other = "serviceAccount:backup@tenant-project.iam.gserviceaccount.com"
        self.admit(FAKE_SIGNING_ANALYSIS_BUCKET=self.reviewed_grant(),
                   ANGELO_GCP_SIGNING_ACCEPTED_WRITERS=f"{self.writer},{other}")
        path = self.hold / "signing-writer-exceptions"
        original = path.read_bytes()
        path.chmod(0o600)
        for replacement in (b"", b"-\n", original[:-1], original.replace(self.writer.encode(), other.encode())):
            with self.subTest(replacement=replacement):
                path.write_bytes(replacement)
                self.signing_call("request", "ready", code=3)
                self.assertFalse((self.hold / "signing-ready").exists())
        path.write_bytes(original)
        self.signing_call("request", "ready")
        self.assertEqual(self.analyses(), 0)

    def test_no_exceptions_requires_its_exact_canonical_bytes(self):
        self.admit()
        path = self.hold / "signing-writer-exceptions"
        self.assertEqual(path.read_bytes(), b"-\n")
        path.chmod(0o600)
        path.write_bytes(b"")
        self.signing_call("request", "ready", code=3)
        path.write_bytes(b"-\n")
        self.signing_call("request", "ready")
        self.assertEqual(self.analyses(), 0)


    def test_admission_records_the_stated_custody_limits_and_requests_require_them(self):
        self.admit()
        path = self.hold / "signing-custody-limits"
        original = path.read_bytes()
        self.assertTrue(original.startswith(b"custody-v1|L1 "))
        self.assertEqual([field[:3] for field in original.decode().rstrip("\n").split("|")[1:]], ["L1 ", "L2 ", "L3 "])
        path.chmod(0o600)
        for replacement in (None, b"", original[:-1], original.replace(b"L3 ", b"L4 ")):
            with self.subTest(replacement=replacement):
                if replacement is None:
                    path.unlink()
                else:
                    path.write_bytes(replacement)
                    path.chmod(0o600)  # Private, so only the bytes can refuse.
                done = self.signing_call("request", "ready", code=3)
                self.assertIn("custody limits", done.stderr)
                self.assertFalse((self.hold / "signing-ready").exists())
        path.write_bytes(original)
        path.chmod(0o400)
        self.signing_call("request", "ready")
        self.assertEqual(self.analyses(), 0)

if __name__ == "__main__":
    unittest.main()
