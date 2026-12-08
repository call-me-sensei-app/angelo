# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline contracts for Windows request reservations and legacy lock markers."""

import suite_isolation  # noqa: F401

import datetime
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from gcp_windows_fake_storage import FAKE_MODULES, install_fake_modules, objects, seed, transaction
from host_test_policy import environment_skip

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SCRIPTS = ROOT / "scripts/angelo"
BUCKET = "gs://proj-vm/"
LEASE = BUCKET + "angelo-windows-lease"
GUARD = BUCKET + "angelo-windows-operation"


@unittest.skipIf(os.name == "nt" or not shutil.which("bash"), environment_skip(
    "gcp_windows_validate.sh and its lock run with Bash on the workstation"))
class VmLock(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="angelo-vm-lock-")
        self.addCleanup(temp.cleanup)
        self.fake = Path(temp.name)
        bin_dir = self.fake / "bin"
        bin_dir.mkdir()
        install_fake_modules(bin_dir)
        gcloud = bin_dir / "gcloud"
        shutil.copy(HERE / "gcp_windows_fake_cloud.py", gcloud)
        gcloud.chmod(0o755)
        self.metadata = self.fake / "metadata.json"
        self.calls = self.fake / "calls"
        self.confirmed = self.fake / "confirmed"
        self.env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}", TMPDIR=str(self.fake),
                        FAKE_CALLS=str(self.calls), FAKE_CONFIRMED=str(self.confirmed),
                        ANGELO_GCP_NAME="vm", ANGELO_GCP_PROJECT="proj", ANGELO_GCP_ZONE="zone-a", ANGELO_GCP_DRY_RUN="0")
        self.status("TERMINATED")

    def status(self, state):
        (self.fake / "status").write_text(state)

    def held(self):
        return json.loads(self.metadata.read_text()).get("angelo-lock", "") if self.metadata.exists() else ""

    def launcher(self, slug, *command, **extra):
        return subprocess.run(["/bin/bash", str(SCRIPTS / "gcp_windows_validate.sh"), *command],
                              env={**self.env, "ANGELO_VM_LOCK_SLUG": slug, **extra},
                              capture_output=True, text=True, timeout=45)

    def acquire(self, slug, **extra):
        command = ('set -euo pipefail; source "$1"; vm_lock_take; '
                   'if [[ "${LOCAL_FAIL:-0}" == 1 ]]; then exit 5; fi')
        return subprocess.run(["/bin/bash", "-c", command, "lock-fixture", str(SCRIPTS / "gcp_windows_validate.sh")],
                              env={**self.env, "ANGELO_VM_LOCK_SLUG": slug, **extra},
                              capture_output=True, text=True, timeout=45)

    @staticmethod
    def iso(minutes_ago, fmt):
        tz = datetime.timezone(datetime.timedelta(hours=9))
        when = datetime.datetime.now(tz) - datetime.timedelta(minutes=minutes_ago)
        return when.strftime(fmt)

    def test_legacy_hold_keeps_the_exact_lock_and_guard_generation(self):
        lock = "lane-a 1234567890 fixture-host"
        self.metadata.write_text(json.dumps({"angelo-lock": lock}))
        seed(self.fake, BUCKET + "LOCK-lane-a", lock + "\n")  # old MCP form
        self.status("RUNNING")
        adopted = self.acquire("lane-a")
        self.assertEqual(adopted.returncode, 0, adopted.stderr)
        self.assertEqual(self.held(), lock)
        lease = objects(self.fake)[LEASE]
        self.assertEqual(self.acquire("lane-a").returncode, 0)
        self.assertEqual(objects(self.fake)[LEASE], lease)
        self.assertNotIn(GUARD, objects(self.fake))
        other = self.acquire("lane-b")
        self.assertEqual(other.returncode, 3)
        self.assertEqual(self.launcher("lane-b", "unlock", "--force").returncode, 3)
        self.status("TERMINATED")
        self.assertEqual(self.launcher("lane-b", "unlock", "--force").returncode, 0)
        self.assertEqual(self.held(), "")
        self.assertFalse(objects(self.fake))

    def test_legacy_staleness_checks_time_formats_and_power(self):
        for fmt in ("%Y-%m-%dT%H:%M%z", "%Y-%m-%dT%H:%M:%S%z"):
            with self.subTest(fmt=fmt):
                marker = BUCKET + "LOCK-lane-a"
                fresh = f"lane-a {self.iso(4, fmt)}"
                self.metadata.write_text(json.dumps({"angelo-lock": fresh}))
                seed(self.fake, marker, fresh + "\n")
                self.assertEqual(self.acquire("lane-b").returncode, 3)
                self.assertEqual(self.held(), fresh)
                stale = f"lane-a {self.iso(60, fmt)}"
                self.metadata.write_text(json.dumps({"angelo-lock": stale}))
                seed(self.fake, marker, stale + "\n")
                self.status("STAGING")
                self.assertEqual(self.acquire("lane-b").returncode, 3)
                self.status("TERMINATED")
                acquired = self.acquire("lane-b")
                self.assertEqual(acquired.returncode, 0, acquired.stderr)
                self.assertNotIn(marker, objects(self.fake))
                self.assertIn(BUCKET + "LOCK-lane-b", objects(self.fake))
                self.assertEqual(self.launcher("lane-b", "unlock").returncode, 0)
        seed(self.fake, marker, "lane-a unreadable\n")
        self.assertEqual(self.acquire("lane-b").returncode, 3)
        self.assertIn(marker, objects(self.fake))

    def test_stale_markers_are_conditional_and_require_all_readers_off(self):
        marker = BUCKET + "LOCK-other"
        original = seed(self.fake, marker, f"other {int(time.time()) - 7200} host borrower\n")
        other_zone = [{"name": "vm", "zone": "zone-b", "status": "RUNNING"}]
        refused = self.acquire("lane-a", FAKE_SHARERS=json.dumps(other_zone))
        self.assertEqual(refused.returncode, 3)
        self.assertEqual(objects(self.fake)[marker]["generation"], original)
        raced = self.acquire("lane-a", FAKE_REPLACE_AT_DELETE="LOCK-other")
        self.assertEqual(raced.returncode, 3)
        self.assertEqual(objects(self.fake)[marker]["body"], "replacement owner\n")
        self.assertIn(f"--if-generation-match={original} {marker}", self.calls.read_text())
        self.assertIn(GUARD, objects(self.fake))
        self.assertEqual(self.held(), "")

    def test_incomplete_vm_or_marker_listing_cannot_create_a_request(self):
        marker = BUCKET + "LOCK-other"
        generation = seed(self.fake, marker, f"other {int(time.time()) - 7200} host borrower\n")
        for flag in ("FAKE_VM_LIST_FAIL", "FAKE_MARKER_LIST_FAIL"):
            with self.subTest(flag=flag):
                refused = self.acquire("lane-a", **{flag: "1"})
                self.assertEqual(refused.returncode, 3)
                self.assertEqual(self.held(), "")
                self.assertFalse(LEASE in objects(self.fake))
                self.assertEqual(objects(self.fake)[marker]["generation"], generation)

    def test_cloud_sdk_partial_success_cannot_admit_a_sender(self):
        refused = self.acquire("lane-a", FAKE_VM_LIST_PARTIAL="1", CLOUDSDK_COMPUTE_ALLOW_PARTIAL_ERROR="true")
        self.assertEqual(refused.returncode, 3, refused.stderr)
        self.assertIn("could not list every VM", refused.stderr)
        self.assertEqual(self.held(), "")
        self.assertEqual(objects(self.fake), {})

    def test_reader_found_in_second_bucket_check_prevents_publishing(self):
        rows = [{"name": "borrower", "zone": "zone-b", "status": "RUNNING",
                 "metadata": {"items": [{"key": "angelo-bucket", "value": "proj-vm"}]}}]
        refused = self.acquire("lane-a", FAKE_SHARERS_AFTER_LOCK=json.dumps(rows))
        self.assertEqual(refused.returncode, 3)
        self.assertEqual(self.held(), "")
        self.assertFalse(objects(self.fake))

    def test_fresh_local_failure_cleans_up_and_same_owner_retry_failure_keeps_the_hold(self):
        refused = self.acquire("lane-a", LOCAL_FAIL="1")
        self.assertEqual(refused.returncode, 5, refused.stderr)
        self.assertFalse(objects(self.fake))
        self.assertEqual(self.held(), "")
        self.assertEqual(self.acquire("lane-a").returncode, 0)
        lease = objects(self.fake)[LEASE]
        refused = self.acquire("lane-a", LOCAL_FAIL="1")
        self.assertEqual(refused.returncode, 5, refused.stderr)
        self.assertEqual(objects(self.fake)[LEASE], lease)

    def test_unknown_claim_is_not_reclaimed(self):
        unknown = self.acquire("lane-a", FAKE_UNCERTAIN_CREATE="angelo-windows-operation")
        self.assertEqual(unknown.returncode, 3)
        operation = objects(self.fake)[GUARD]
        self.assertIn("pending create", next(self.fake.glob("angelo-win-ownership.*/recovery")).read_text())
        self.assertEqual(self.acquire("lane-a").returncode, 3)
        self.assertEqual(objects(self.fake)[GUARD], operation)
        self.assertEqual(self.held(), "")

    def test_normal_stop_and_ambiguous_stop_preserve_different_authority(self):
        self.assertEqual(self.acquire("lane-a").returncode, 0)
        self.status("RUNNING")
        stopped = self.launcher("lane-a", "stop")
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertFalse(objects(self.fake))
        self.assertEqual(self.acquire("lane-a").returncode, 0)
        self.status("RUNNING")
        ambiguous = self.launcher("lane-a", "stop", FAKE_STOP_FAIL="1")
        self.assertEqual(ambiguous.returncode, 3)
        self.assertTrue(self.held().startswith("lane-a "))
        self.assertIn(GUARD, objects(self.fake))
        self.assertIn(LEASE, objects(self.fake))

    def test_cleanup_precondition_protects_a_new_generation_of_the_lease(self):
        self.assertEqual(self.acquire("lane-a").returncode, 0)
        old = objects(self.fake)[LEASE]["generation"]
        refused = self.launcher("lane-a", "stop", FAKE_REPLACE_AT_DELETE="angelo-windows-lease")
        self.assertEqual(refused.returncode, 3)
        self.assertEqual(objects(self.fake)[LEASE]["body"], "replacement owner\n")
        self.assertIn(f"--if-generation-match={old} {LEASE}", self.calls.read_text())

    def test_teardown_resumes_from_one_proof_after_the_vm_and_firewall_are_gone(self):
        proof_url = BUCKET + "angelo-windows-teardown"
        payload = BUCKET + "result/artifact"
        self.metadata.write_text(json.dumps({"angelo-workstation-created": "proj/zone-a/vm/" + "e" * 32}))
        identity = self.fake / "instance-id"
        identity.write_text("1234")
        resources = self.fake / "resources"
        for kind, name, number in (("firewall-rules", "vm-iap-rdp", "100"), ("subnets", "vm-subnet", "101"),
                                   ("networks", "vm-net", "102"), ("service-accounts", "vm-build@proj.iam.gserviceaccount.com", "103")):
            (resources / kind).mkdir(parents=True)
            (resources / kind / name).write_text(json.dumps(
                {"name": name, "id": number, "region": "zone", "email": name, "uniqueId": number}))
        old_payload = seed(self.fake, payload, "approved bytes")
        failed = self.launcher("lane-a", "down", "--disposable", "1234", FAKE_FAIL_DELETE="subnets", FAKE_PROVISION="1")
        self.assertEqual(failed.returncode, 3, failed.stderr)
        self.assertFalse(identity.exists())
        self.assertFalse((resources / "firewall-rules/vm-iap-rdp").exists())
        rows = objects(self.fake)
        self.assertIn(f"{payload}#{old_payload}", rows[proof_url]["body"])
        with transaction(self.fake) as state:
            # The fake has evidence that the pending subnet delete had no effect.
            self.assertEqual(state["objects"].pop(GUARD), rows[GUARD])
        self.assertNotEqual(seed(self.fake, payload, "unapproved bytes"), old_payload)
        self.calls.write_text("")
        self.assertEqual(self.launcher("lane-a", "down", "--disposable", "5678", FAKE_PROVISION="1").returncode, 3)
        self.assertEqual(objects(self.fake)[proof_url], rows[proof_url])
        identity.write_text("5678")
        replaced = self.launcher("lane-a", "down", "--disposable", "1234", FAKE_PROVISION="1")
        self.assertEqual(replaced.returncode, 3, replaced.stderr)
        self.assertEqual(identity.read_text(), "5678")
        identity.unlink()  # The simulated replacement is retired outside this teardown.
        resumed = self.launcher("lane-a", "down", "--disposable", "1234", FAKE_PROVISION="1")
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertNotIn("instances delete", self.calls.read_text())
        self.assertNotIn("firewall-rules delete", self.calls.read_text())
        self.assertIn("subnets delete", self.calls.read_text())
        self.assertEqual(set(objects(self.fake)), {payload})

    def test_teardown_refuses_absent_adopted_or_retained_machines(self):
        for metadata in (None, {}, {"angelo-workstation-created": "proj/zone-a/vm/" + "e" * 32,
                                     "angelo-workstation-retain": "bench"}):
            with self.subTest(metadata=metadata):
                if metadata is not None:
                    (self.fake / "instance-id").write_text("1234")
                    self.metadata.write_text(json.dumps(metadata))
                self.calls.write_text("")
                failed = self.launcher("lane-a", "down", "--disposable", "1234", FAKE_PROVISION="1")
                self.assertEqual(failed.returncode, 3, failed.stderr)
                self.assertNotIn("instances delete", self.calls.read_text())
                self.assertNotIn(BUCKET + "angelo-windows-teardown", objects(self.fake))


class Wiring(unittest.TestCase):
    def test_source_publishers_use_the_common_acquisition(self):
        for filename, name, write in (
            ("gcp_windows_validate.sh", "redo", "send_source"),
            ("gcp_windows_validate.sh", "send", 'vm_mutate "queue PowerShell command"'),
            ("gcp_windows_source.sh", "sync", "send_source"),
            ("gcp_windows_wait.sh", "bench_deliver", "upload_candidate"),
        ):
            with self.subTest(function=name):
                content = (SCRIPTS / filename).read_text()
                body = content.split(name + "() {", 1)[1].split("\n}\n", 1)[0]
                first = {"bench_deliver": "require_owned_wait", "redo": "vm_lock_take"}.get(name, "vm_continue_or_take")
                self.assertLess(body.index(first), body.index(write))
        provision = (SCRIPTS / "gcp_windows_provision.sh").read_text()
        reserve = provision[provision.index("reserve_new_vm()"):provision.index("vm_provision_backout()")]
        self.assertLess(reserve.index("vm_provision_guard"), reserve.index("ensure_windows_bucket"))
        self.assertLess(provision.index('reserve_new_vm "$head_sha" "$nonce"'), provision.index("send_source"))
        self.assertIn("$VM_GENERATION_KEY=$VM_LEASE_GENERATION", provision)
        live = (SCRIPTS / "gcp_windows_mcp_live.sh").read_text()
        self.assertIn("gcp_windows_validate.sh", live)
        self.assertLess(live.index("vm_lock_take "), live.index("upload_candidate "))


class AnyShell(unittest.TestCase):
    """Run as `zsh gcp_windows_validate.sh ...`, the launcher once reported a finished stage as failed and kept the VM's
    lock (zsh has no BASH_REMATCH and a read-only `status`): any shell but bash starts it again under bash."""

    @unittest.skipUnless(shutil.which("sh") and shutil.which("bash"), environment_skip("needs sh and bash"))
    def test_another_shell_runs_the_launcher_under_bash(self):
        script = str(SCRIPTS / "gcp_windows_validate.sh")
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tempfile.gettempdir()}
        # sh is dash on Linux CI (no BASH_VERSION, so the guard runs there); zsh where a host has it.
        shells = ["bash", "sh"] + (["zsh"] if shutil.which("zsh") else [])
        ran = {shell: subprocess.run([shell, script, "status"], env=env, capture_output=True, text=True, timeout=30)
               for shell in shells}
        self.assertNotEqual(ran["bash"].returncode, 0)   # no project named: the launcher's own refusal, before any call
        for shell in shells[1:]:
            with self.subTest(shell):
                self.assertEqual((ran[shell].returncode, ran[shell].stderr),
                                 (ran["bash"].returncode, ran["bash"].stderr))
        text = (SCRIPTS / "gcp_windows_validate.sh").read_text(encoding="utf-8")
        self.assertLess(text.index('exec bash "$0" "$@"'), text.index("set -euo pipefail"))


class FakeModuleSet(unittest.TestCase):
    """Fixtures install the fake gcloud's modules as one set (a hand-copied set once missed a newly split module)."""

    def test_the_set_covers_every_fake_module_a_fake_imports(self):
        imported = set()
        for path in HERE.glob("gcp_windows_fake_*.py"):
            imported |= {f"{name}.py" for name in re.findall(r"^\s*from (gcp_windows_fake_\w+) import",
                                                              path.read_text(encoding="utf-8"), re.M)}
        self.assertTrue(imported)
        self.assertLessEqual(imported, set(FAKE_MODULES))

    def test_no_fixture_copies_a_fake_module_by_hand(self):
        pattern = re.compile(r"shutil\.copy\w*\([^\n]*(" + "|".join(map(re.escape, FAKE_MODULES)) + ")")
        offenders = [f"{path.name}:{text[:match.start()].count(chr(10)) + 1}"
                     for path in sorted(HERE.glob("*.py"))
                     for text in [path.read_text(encoding="utf-8")]
                     for match in pattern.finditer(text)]
        self.assertEqual(offenders, [], "use gcp_windows_fake_storage.install_fake_modules")


@unittest.skipIf(os.name == "nt", environment_skip("the lock fake's state lock uses fcntl, which Windows Python lacks"))
class FakeSdkStreams(unittest.TestCase):
    """The lock fake prints the Cloud SDK's progress on stderr when a write succeeds (review r4: a reader that refused
    stderr on a successful guard delete would otherwise pass the fixtures and fail on a real builder)."""

    def run_fake(self, root, *args, stdin=""):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from gcp_windows_fake_storage import handle_locks; "
                "from pathlib import Path; handle_locks(Path(sys.argv[2]), sys.argv[3:])")
        return subprocess.run([sys.executable, "-c", code, str(HERE), str(root), *args], input=stdin,
                              capture_output=True, text=True, env=dict(os.environ, FAKE_SIGNING=""))

    def test_successful_guard_create_and_delete_print_progress_on_stderr(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            created = self.run_fake(root, "storage", "cp", "--quiet", "--if-generation-match=0", "-", GUARD, stdin="op\n")
            self.assertEqual(created.returncode, 0, created.stderr)
            self.assertIn(f"Copying file://- to {GUARD}", created.stderr)
            generation = objects(root)[GUARD]["generation"]
            removed = self.run_fake(root, "storage", "rm", "--quiet", f"--if-generation-match={generation}", GUARD)
            self.assertEqual(removed.returncode, 0, removed.stderr)
            self.assertEqual(removed.stdout, "")
            self.assertTrue(removed.stderr.startswith("Removing objects:\n"), removed.stderr)
            self.assertIn(f"Removing {GUARD}...", removed.stderr)
            self.assertNotIn(GUARD, objects(root))

    def test_refused_writes_report_progress_and_the_sdk_precondition_error(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.run_fake(root, "storage", "cp", "--quiet", "--if-generation-match=0", "-", GUARD, stdin="op\n")
            generation = objects(root)[GUARD]["generation"]
            stale = str(int(generation) + 1)
            for refused in (
                    self.run_fake(root, "storage", "cp", "--quiet", "--if-generation-match=0", "-", GUARD, stdin="x\n"),
                    self.run_fake(root, "storage", "rm", "--quiet", f"--if-generation-match={stale}", GUARD)):
                with self.subTest(stderr=refused.stderr):
                    self.assertNotEqual(refused.returncode, 0)
                    self.assertEqual(refused.stdout, "")
                    self.assertIn(GUARD, refused.stderr.split("ERROR:")[0], "progress precedes the error")
                    self.assertIn("ERROR: HTTPError 412: ", refused.stderr)
            pinned = self.run_fake(root, "storage", "rm", "--quiet", f"{GUARD}#{generation}")
            self.assertEqual(pinned.returncode, 0, pinned.stderr)
            self.assertIn(f"Removing {GUARD}#{generation}...", pinned.stderr)

if __name__ == "__main__":
    unittest.main()
