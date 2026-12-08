# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline admission checks for a Windows signing hold."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
import json
import os
import shutil
import subprocess
import unittest
from urllib.parse import parse_qs, urlsplit

from gcp_windows_dry_run_fixture import SigningHoldFixture
from gcp_windows_fake_iam import ANALYSIS_ACTION
from gcp_windows_fake_storage import objects, seed
from host_test_policy import environment_skip


@unittest.skipIf(os.name == "nt" or not shutil.which("bash") or not shutil.which("git"), environment_skip(
    "the Windows signing hold launcher requires Bash and Git on the workstation"))
class SigningAdmission(SigningHoldFixture):
    builder = "serviceAccount:vm-build@proj.iam.gserviceaccount.com"
    writer = "serviceAccount:automation@tenant-project.iam.gserviceaccount.com"
    organization = "967537515409"
    cross_project_constraint = "constraints/iam.disableCrossProjectServiceAccountUsage"
    resources = {
        "bucket": "//storage.googleapis.com/projects/_/buckets/proj-vm",
        "account": "//iam.googleapis.com/projects/proj/serviceAccounts/vm-build@proj.iam.gserviceaccount.com",
        "vm": "//compute.googleapis.com/projects/proj/zones/us-central1-a/instances/vm",
        "project": "//cloudresourcemanager.googleapis.com/projects/proj",
    }

    def test_boot_readback_checks_staged_blobs_with_a_clean_filtered_checkout(self):
        self.prepare_signing()
        paths = ("scripts/angelo/windows_cloud_bootstrap.ps1", "scripts/angelo/windows_queue_loader.ps1")
        (self.work / ".gitattributes").write_text("".join(f"{path} ident\n" for path in paths))
        for path in paths:
            with (self.work / path).open("ab") as script:
                script.write(b"\n# $Id$\n")
        git = ["git", "-C", str(self.work), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        for args in (["add", "-A"], ["commit", "-qm", "fixture boot filter"]):
            subprocess.run(git + args, check=True, capture_output=True)
        for path in paths:
            (self.work / path).unlink()
        subprocess.run(git + ["checkout", "--", *paths], check=True, capture_output=True)
        for path in paths:
            self.assertIn(b"# $Id: ", (self.work / path).read_bytes())
        self.assertEqual(subprocess.check_output(git + ["status", "--porcelain"]), b"")

        cut = subprocess.check_output(git + ["rev-parse", "HEAD"], text=True).strip()
        self.signing_call("redo", "--signing-hold", ANGELO_GCP_EXPECTED_SOURCE=cut)
        nonce = json.loads(self.receipt.read_bytes())["source_nonce"]
        bootstrap, loader = (subprocess.check_output(git + ["cat-file", "blob", f"{cut}:{path}"]) for path in paths)
        bootstrap = f"$script:SigningQueueExpectedNonce = '{nonce}'\n".encode("ascii") + bootstrap
        readback = json.loads(self.metadata.read_bytes())
        self.assertEqual(readback["windows-startup-script-ps1"].encode(), bootstrap)
        self.assertEqual(readback["angelo-queue-loader"].encode(), loader)
        self.assertEqual((self.hold / "signing-boot-sha").read_text(),
                         f"{hashlib.sha256(bootstrap).hexdigest()}|{hashlib.sha256(loader).hexdigest()}\n")
        self.assertEqual((self.hold / "signing-queue-sha").read_text(), readback["angelo-queue-sha256"] + "\n")
        queue = objects(self.calls.parent)[f"{self.bucket}/tools/windows_command_queue.ps1"]["body"].encode("latin-1")
        self.assertEqual(hashlib.sha256(queue).hexdigest(), readback["angelo-queue-sha256"])

    def test_boot_readback_refuses_a_changed_startup_script_before_receipt(self):
        self.prepare_signing()
        key = "windows-startup-script-ps1"
        done = self.signing_call("redo", "--signing-hold", code=3, FAKE_CHANGE=key)
        self.assertIn(f"readback differs from the staged {key}", done.stderr)
        self.assertFalse(self.receipt.exists())
        self.assertNotIn("instances start", self.calls.read_text())

    def test_boot_readback_refuses_a_missing_queue_digest_before_start(self):
        self.prepare_signing()
        key = "angelo-queue-sha256"
        done = self.signing_call("redo", "--signing-hold", code=3, FAKE_SIGNING_DROP_ON_SCHEDULE=key)
        self.assertIn(f"readback differs from the staged {key}", done.stderr)
        self.assertTrue(self.receipt.is_file())
        self.assertFalse((self.hold / "signing-start-pending").exists())
        self.assertNotIn("instances start", self.calls.read_text())

    def policy_read(self, **fault):
        launcher = self.work / "scripts/angelo/gcp_windows_validate.sh"
        script = '''
source "$1"
source "$ROOT/scripts/angelo/gcp_windows_signing_hold.sh"
VM_JOURNAL="$2"
HOLD_DIR="$(mktemp -d "$2/policy-hold.XXXXXXXX")" || exit 3
GCP_SIGNING_ACCOUNT="$SA_EMAIL"
hold_iam_snapshot "$HOLD_DIR/snapshot" || exit 3
'''
        return subprocess.run(["bash", "-c", script, "signing-policy", str(launcher), str(self.work2)],
                              env={**self.env, **fault}, capture_output=True, text=True, timeout=60)

    @staticmethod
    def iam(*bindings):
        return json.dumps({"etag": "CAE=", "bindings": [
            {"role": role, "members": list(members)} for role, members in bindings]})

    def test_only_an_owned_bucket_and_recognized_iam_members_admit_the_builder(self):
        self.prepare_signing()
        bucket = self.iam(("roles/storage.objectAdmin", [self.builder]),
                          ("roles/storage.legacyBucketOwner", ["projectOwner:proj", "projectEditor:proj"]),
                          ("roles/storage.legacyBucketReader", ["projectViewer:123456789012"]))
        self.signing_call("redo", "--signing-hold", FAKE_SIGNING_BUCKET_IAM=bucket)
        self.assertTrue(self.receipt.is_file())

    def test_a_foreign_bucket_cannot_publish_boot_authority(self):
        self.prepare_signing()
        foreign = json.dumps(dict(name="proj-vm", projectNumber="678901234567",
                                  iamConfiguration=dict(uniformBucketLevelAccess={"enabled": True},
                                                        publicAccessPrevention="enforced")))
        done = self.refuse_signing_admission(FAKE_SIGNING_BUCKET_INFO=foreign)
        self.assertIn("does not belong to the builder project", done.stderr)

    def test_bucket_iam_refuses_every_principal_outside_the_builder_project_allowlist(self):
        self.prepare_signing()
        for member in ("group:release@example.invalid", "user:operator@example.invalid", "domain:example.invalid",
                       "serviceAccount:another@proj.iam.gserviceaccount.com",
                       "serviceAccount:123456789012@cloudservices.gserviceaccount.com",
                       "allUsers", "allAuthenticatedUsers", "projectOwner:other", "projectViewer:678901234567"):
            with self.subTest(member=member):
                done = self.policy_read(FAKE_SIGNING_BUCKET_IAM=self.iam(
                    ("roles/storage.objectAdmin", [self.builder]), ("roles/storage.objectViewer", [member])))
                self.assertEqual(done.returncode, 3, done.stderr)
                self.assertIn("bucket IAM includes a principal outside", done.stderr)

    def test_bucket_iam_requires_an_unconditional_builder_grant(self):
        self.prepare_signing()
        binding = {"role": "roles/storage.objectAdmin", "members": [self.builder],
                   "condition": {"expression": "true", "title": "conditional"}}
        done = self.policy_read(FAKE_SIGNING_BUCKET_IAM=json.dumps({"bindings": [binding]}))
        self.assertEqual(done.returncode, 3, done.stderr)
        self.assertIn("must grant the builder unconditional Storage Object Admin", done.stderr)

    def test_unreadable_bucket_authority_is_refused(self):
        self.prepare_signing()
        for kind in ("BUCKET_INFO", "BUCKET_IAM", "PROJECT_INFO"):
            with self.subTest(kind=kind, fault="denied"):
                denied = self.policy_read(FAKE_SIGNING_POLICY_DENIED=kind)
                self.assertEqual(denied.returncode, 3, denied.stderr)
                self.assertIn("signing authority read denied", denied.stderr)
            with self.subTest(kind=kind, fault="malformed"):
                malformed = self.policy_read(**{f"FAKE_SIGNING_{kind}": "{"})
                self.assertEqual(malformed.returncode, 3, malformed.stderr)
                self.assertIn("REFUSED: signing IAM policy:", malformed.stderr)

    def grant(self, kind, identity, permission, role, *, attached=None, member=None, conditional=False):
        target = self.resources[kind]
        binding = {"role": role, "members": [member or identity]}
        acl = {"accesses": [{"permission": permission}], "resources": [{"fullResourceName": target}]}
        if conditional:
            binding["condition"] = {"expression": 'resource.matchTag("123/tag", "restricted")', "title": "tag"}
            acl["conditionEvaluation"] = {"evaluationValue": "FALSE"}
        return {"attachedResourceFullName": attached or target, "fullyExplored": True, "iamBinding": binding,
                "identityList": {"identities": [{"name": identity}]}, "accessControlLists": [acl]}

    def analysis_calls(self):
        return [line.split() for line in self.calls.read_text().splitlines() if ANALYSIS_ACTION in line]

    def analysis_permissions(self, scope, *, through="project"):
        calls = self.analysis_calls()
        order = tuple(self.resources)
        self.assertEqual(len(calls), order.index(through) + 1, calls)
        permissions = {}
        for kind, (method, target) in zip(order, calls):
            self.assertEqual(method, "GET")
            url = urlsplit(target)
            self.assertEqual(url.path, f"/v1/{scope}:analyzeIamPolicy")
            query = parse_qs(url.query)
            self.assertEqual(query["analysisQuery.resourceSelector.fullResourceName"], [self.resources[kind]])
            self.assertEqual(query["analysisQuery.options.expandGroups"], ["true"])
            permissions[kind] = query["analysisQuery.accessSelector.permissions"]
        return permissions

    def assert_grant_refused(self, kind, permission, role, *, identity=None, attached=None, member=None,
                             conditional=False, **env):
        identity = identity or self.writer
        attached = attached or self.resources[kind]
        grant = self.grant(kind, identity, permission, role, attached=attached, member=member, conditional=conditional)
        self.prepare_signing()
        env[f"FAKE_SIGNING_ANALYSIS_{kind.upper()}"] = json.dumps([grant])
        done = self.refuse_signing_admission(**env)
        expected = role + " (conditional)" if conditional else role
        self.assertIn(f"{identity} can {permission} on {attached} through {expected};", done.stderr)
        self.assertIn(permission, self.analysis_permissions(f"organizations/{self.organization}", through=kind)[kind])

    def test_effective_bucket_write_refuses_an_unreviewed_writer(self):
        self.assert_grant_refused("bucket", "storage.objects.create", "roles/storage.objectCreator",
                                  attached=self.resources["project"])

    def test_effective_builder_account_act_as_refuses_an_unreviewed_writer(self):
        self.assert_grant_refused("account", "iam.serviceAccounts.actAs", "roles/iam.serviceAccountUser")

    def test_effective_builder_account_key_upload_refuses_an_unreviewed_writer(self):
        self.assert_grant_refused("account", "iam.serviceAccountKeys.upload", "roles/iam.serviceAccountKeyAdmin")

    def test_effective_vm_metadata_refuses_an_unreviewed_writer(self):
        self.assert_grant_refused("vm", "compute.instances.setMetadata", "roles/compute.instanceAdmin.v1")

    def test_effective_project_policy_refuses_an_unreviewed_writer(self):
        self.assert_grant_refused("project", "resourcemanager.projects.setIamPolicy",
                                  "roles/resourcemanager.projectIamAdmin")

    def test_soft_delete_restore_authority_refuses_an_unreviewed_writer(self):
        self.assert_grant_refused("bucket", "storage.objects.restore", "roles/storage.objectAdmin")

    def test_inherited_vm_disk_detach_refuses_an_unreviewed_writer(self):
        self.assert_grant_refused("vm", "compute.instances.detachDisk", "roles/compute.instanceAdmin.v1",
                                  attached=self.resources["project"])

    def test_project_administration_inherited_from_organization_refuses_an_unreviewed_writer(self):
        organization = f"//cloudresourcemanager.googleapis.com/organizations/{self.organization}"
        self.assert_grant_refused("project", "resourcemanager.projects.setIamPolicy",
                                  "roles/resourcemanager.projectIamAdmin", attached=organization)

    def test_even_a_condition_evaluated_false_refuses_an_unreviewed_writer(self):
        self.assert_grant_refused("vm", "compute.instances.attachDisk", "roles/compute.instanceAdmin.v1",
                                  conditional=True)

    def test_reviewed_conditional_grant_stands_for_the_hold(self):
        self.prepare_signing()
        attached = self.resources["project"]
        grant = self.grant("bucket", self.writer, "storage.objects.restore", "roles/storage.objectAdmin",
                           attached=attached, conditional=True)
        self.env.update(FAKE_SIGNING_ANALYSIS_BUCKET=json.dumps([grant]), ANGELO_GCP_SIGNING_ACCEPTED_WRITERS=self.writer)
        self.signing_call("redo", "--signing-hold")
        self.assertEqual((self.hold / "signing-writer-exceptions").read_text(),
                         f"{self.writer}|{attached}|roles/storage.objectAdmin (conditional)\n")
        self.signing_call("request", "ready")
        self.assertEqual(len(self.analysis_calls()), 4)

    def test_effective_analysis_refuses_a_group_expanded_grant_inherited_from_the_organization(self):
        ancestors = f"project\tproj\nfolder\t13579\norganization\t{self.organization}\n"
        self.assert_grant_refused("bucket", "storage.objects.delete", "roles/storage.objectAdmin",
                                  attached=f"//cloudresourcemanager.googleapis.com/organizations/{self.organization}",
                                  member="group:release-automation@example.invalid",
                                  FAKE_SIGNING_ANCESTORS=ancestors)

    def test_operator_service_agent_requires_a_google_managed_host(self):
        self.assert_grant_refused("bucket", "storage.objects.create", "roles/storage.objectCreator",
                                  identity="serviceAccount:service-123456789012@tenant-project.iam.gserviceaccount.com",
                                  attached=self.resources["project"])

    def test_operator_service_agent_requires_this_projects_number(self):
        self.assert_grant_refused("vm", "compute.instances.setMetadata", "roles/compute.instanceAdmin.v1",
                                  identity="serviceAccount:service-678901234567@compute-system.iam.gserviceaccount.com")

    def test_this_projects_google_managed_agents_are_operators(self):
        self.prepare_signing()
        agents = ("serviceAccount:service-123456789012@compute-system.iam.gserviceaccount.com",
                  "serviceAccount:123456789012@cloudservices.gserviceaccount.com")
        grants = [self.grant("bucket", agent, "storage.objects.create", "roles/storage.objectCreator",
                             attached=self.resources["project"]) for agent in agents]
        self.signing_call("redo", "--signing-hold", FAKE_SIGNING_ANALYSIS_BUCKET=json.dumps(grants))
        self.assertTrue(self.receipt.is_file())
        self.assertEqual((self.hold / "signing-writer-exceptions").read_bytes(), b"-\n")

    def test_a_gcp_sa_agent_is_refused_by_name_unless_reviewed(self):
        # Review r3: service-<number>@gcp-sa-* is an address pattern, not proof of a Google-managed identity.
        agent = "serviceAccount:service-123456789012@gcp-sa-aiplatform.iam.gserviceaccount.com"
        grant = [self.grant("bucket", agent, "storage.objects.create", "roles/aiplatform.serviceAgent",
                            attached=self.resources["project"])]
        self.prepare_signing()
        done = self.refuse_signing_admission(FAKE_SIGNING_ANALYSIS_BUCKET=json.dumps(grant))
        self.assertIn(agent, done.stderr)
        self.assertIn("a Google service agent address, not exempt by pattern", done.stderr)
        self.assertFalse(self.receipt.exists())

    def test_a_reviewed_gcp_sa_agent_is_admitted_and_sealed_as_an_exception(self):
        agent = "serviceAccount:service-123456789012@gcp-sa-aiplatform.iam.gserviceaccount.com"
        grant = [self.grant("bucket", agent, "storage.objects.create", "roles/aiplatform.serviceAgent",
                            attached=self.resources["project"])]
        self.prepare_signing()
        self.signing_call("redo", "--signing-hold", FAKE_SIGNING_ANALYSIS_BUCKET=json.dumps(grant),
                          ANGELO_GCP_SIGNING_ACCEPTED_WRITERS=agent)
        self.assertTrue(self.receipt.is_file())
        exceptions = (self.hold / "signing-writer-exceptions").read_text()
        self.assertTrue(exceptions.startswith(f"{agent}|"), exceptions)

    def assert_cross_project_policy_refused(self, constraint, *, enforced):
        self.prepare_signing()
        policy = json.dumps({"constraint": constraint, "booleanPolicy": {"enforced": enforced}})
        done = self.refuse_signing_admission(FAKE_SIGNING_ORG_POLICY=policy)
        self.assertIn("cross-project service account use is not prohibited for the builder project", done.stderr)
        self.assertEqual(self.analysis_calls(), [])

    def test_cross_project_service_account_use_must_be_prohibited(self):
        self.assert_cross_project_policy_refused(self.cross_project_constraint, enforced=False)

    def test_an_unrelated_enforced_org_policy_does_not_prohibit_cross_project_use(self):
        self.assert_cross_project_policy_refused("constraints/iam.disableServiceAccountKeyCreation", enforced=True)

    def test_a_partial_analysis_refuses_even_with_readable_acls(self):
        self.prepare_signing()
        done = self.refuse_signing_admission(FAKE_SIGNING_ANALYSIS_PARTIAL="vm")
        self.assertIn("vm IAM analysis was not fully explored", done.stderr)
        self.assertEqual(len(self.analysis_calls()), 3)

    def test_an_unreadable_analysis_refuses(self):
        self.prepare_signing()
        done = self.refuse_signing_admission(FAKE_SIGNING_POLICY_DENIED="ANALYSIS_ACCOUNT")
        self.assertIn("HTTP 403 (PERMISSION_DENIED)", done.stderr)
        self.assertEqual(len(self.analysis_calls()), 2)

    def test_a_malformed_analysis_refuses_even_if_fully_explored(self):
        self.prepare_signing()
        done = self.refuse_signing_admission(FAKE_SIGNING_ANALYSIS_BUCKET="{")
        self.assertIn("REFUSED: signing IAM policy: bucket query:", done.stderr)
        self.assertEqual(len(self.analysis_calls()), 1)

    def test_valid_json_from_an_unsuccessful_http_status_stops_immediately(self):
        self.prepare_signing()
        done = self.refuse_signing_admission(FAKE_SIGNING_ANALYSIS_HTTP_ERROR="account")
        self.assertIn("IAM analysis HTTP 503", done.stderr)
        self.assertEqual(len(self.analysis_calls()), 2)

    def test_valid_json_from_a_failed_transport_stops_immediately(self):
        self.prepare_signing()
        done = self.refuse_signing_admission(FAKE_SIGNING_ANALYSIS_TRANSPORT_FAILURE="bucket")
        self.assertIn("IAM analysis transport failed", done.stderr)
        self.assertEqual(len(self.analysis_calls()), 1)

    def test_missing_binding_evidence_stops_immediately(self):
        self.prepare_signing()
        grant = self.grant("account", self.builder, "iam.serviceAccounts.actAs", "roles/owner")
        del grant["identityList"]
        done = self.refuse_signing_admission(FAKE_SIGNING_ANALYSIS_ACCOUNT=json.dumps([grant]))
        self.assertIn("account query:", done.stderr)
        self.assertEqual(len(self.analysis_calls()), 2)

    def test_only_service_accounts_can_be_named_for_review(self):
        self.prepare_signing()
        for accepted in ("user:someone@example.invalid", f"{self.writer},allUsers"):
            with self.subTest(accepted=accepted):
                done = self.policy_read(ANGELO_GCP_SIGNING_ACCEPTED_WRITERS=accepted)
                self.assertEqual(done.returncode, 3, done.stderr)
                self.assertIn("ANGELO_GCP_SIGNING_ACCEPTED_WRITERS names something other than service accounts", done.stderr)

    def test_review_of_another_account_does_not_admit_the_writer(self):
        other = "serviceAccount:other@tenant-project.iam.gserviceaccount.com"
        self.assert_grant_refused("bucket", "storage.objects.create", "roles/storage.objectCreator",
                                  attached=self.resources["project"], ANGELO_GCP_SIGNING_ACCEPTED_WRITERS=other)

    def test_reviewed_writer_grants_are_sealed_for_the_life_of_the_hold(self):
        self.prepare_signing()
        resource = self.resources["project"]
        role = "roles/storage.objectCreator"
        grant = self.grant("bucket", self.writer, "storage.objects.create", role, attached=resource)
        self.env.update(FAKE_SIGNING_ANALYSIS_BUCKET=json.dumps([grant]),
                        ANGELO_GCP_SIGNING_ACCEPTED_WRITERS=self.writer)
        self.signing_call("redo", "--signing-hold")
        self.assertTrue(self.receipt.is_file())
        self.assertTrue((self.hold / "signing-scope").is_file())
        seal = self.hold / "signing-writer-exceptions"
        expected = f"{self.writer}|{resource}|{role}\n".encode()
        self.assertEqual(seal.read_bytes(), expected)
        self.signing_call("request", "ready")
        self.calls.write_text("")

        extra = self.grant("account", self.writer, "iam.serviceAccounts.getAccessToken",
                           "roles/iam.serviceAccountTokenCreator")
        # A new grant changes an IAM policy etag: the hold refuses instead of analysing again.
        expanded = self.signing_call("request", "ready", code=3, FAKE_SIGNING_ANALYSIS_ACCOUNT=json.dumps([extra]),
                                     FAKE_SIGNING_ETAG_ACCOUNT="BwGranted=")
        self.assertIn("IAM policies changed since this hold's admission", expanded.stderr)
        self.assertEqual(seal.read_bytes(), expected)
        seal.unlink()
        missing = self.signing_call("request", "ready", code=3)
        self.assertIn("this hold has no sealed writer exceptions", missing.stderr)
        self.assertFalse(seal.exists())
        self.assertEqual(self.shared_writes(), [])

        self.status.write_text("TERMINATED")
        self.signing_call("request", "close", code=5)
        closed = (self.hold / "signing-closed").read_bytes()
        self.assertIn(b"|off-incomplete|", closed)
        self.assertTrue((self.hold / "signing-settled").is_file())
        self.calls.write_text("")
        self.signing_call("request", "close", code=5, FAKE_SIGNING_POLICY_DENIED="ANALYSIS_BUCKET")
        self.assertEqual((self.hold / "signing-closed").read_bytes(), closed)
        self.assertFalse(seal.exists())
        self.assertEqual(self.analysis_calls(), [])
        self.assertEqual(self.shared_writes(), [])

    def test_analysis_uses_highest_reported_folder_without_an_organization(self):
        self.prepare_signing()
        ancestors = "project\tproj\nfolder\t24680\nfolder\t13579\n"
        self.signing_call("redo", "--signing-hold", FAKE_SIGNING_ANCESTORS=ancestors)
        self.assertTrue(self.receipt.is_file())
        self.analysis_permissions("folders/13579")

    def test_analysis_uses_project_scope_without_ancestors(self):
        self.prepare_signing()
        self.signing_call("redo", "--signing-hold", FAKE_SIGNING_ANCESTORS="project\tproj\n")
        self.assertTrue(self.receipt.is_file())
        permissions = self.analysis_permissions("projects/proj")
        self.assertIn("storage.objects.restore", permissions["bucket"])
        self.assertLessEqual({"resourcemanager.folders.setIamPolicy", "resourcemanager.organizations.setIamPolicy",
                              "resourcemanager.projects.move"}, set(permissions["project"]))
        self.assertLessEqual({"compute.instances.attachDisk", "compute.instances.detachDisk", "compute.disks.setIamPolicy",
                              "compute.disks.update", "compute.disks.use", "compute.disks.useReadOnly",
                              "compute.disks.createSnapshot", "compute.snapshots.create", "compute.images.create"},
                             set(permissions["vm"]))

    def seed_predecessor(self):
        results = {"DONE": b"done\r\n\xff\x00", "FAILED": b"failed\r\n\xfe\r\n\r\n"}
        for name, raw in results.items():
            seed(self.calls.parent, f"{self.bucket}/result/{name}", raw.decode("latin-1"))
        return results

    def test_predecessor_results_are_saved_byte_for_byte_before_cleanup(self):
        self.prepare_signing()
        results = self.seed_predecessor()
        self.signing_call("redo", "--signing-hold", code=3, FAKE_CHANGE="angelo-queue-sha256")
        journal, = self.hold.glob("angelo-win-ownership.*")
        for name, expected in results.items():
            self.assertEqual((journal / f"predecessor-{name}").read_bytes(), expected)
            self.assertNotIn(f"{self.bucket}/result/{name}", objects(self.calls.parent))

    def test_unreadable_predecessor_result_prevents_cleanup(self):
        self.prepare_signing()
        results = self.seed_predecessor()
        before = objects(self.calls.parent)
        done = self.refuse_signing_admission(FAKE_SIGNING_DENY_PREDECESSOR="FAILED")
        self.assertIn("predecessor result read denied", done.stderr)
        after = objects(self.calls.parent)
        for name in results:
            uri = f"{self.bucket}/result/{name}"
            self.assertEqual(after[uri], before[uri])
        self.assertFalse(any("/result/" in line for line in self.writes()))


if __name__ == "__main__":
    unittest.main()
