# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dry runs and request ownership, using the real workstation launchers and a fake gcloud."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import base64
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from host_test_policy import environment_skip  # noqa: E402
from gcp_windows_fake_storage import objects, seed  # noqa: E402

from gcp_windows_dry_run_fixture import DryRunFixture, SCRIPTS  # noqa: E402

REFUSED = ("up", "stop", "unlock", "send", "sync", "tools", "release", "release-signing", "toolkits",
           "agent-runtime", "down", "oneshot-sources", "proof")
GUARD = "gs://proj-vm/angelo-windows-operation"
LEASE = "gs://proj-vm/angelo-windows-lease"


@unittest.skipIf(os.name == "nt" or not shutil.which("bash") or not shutil.which("git"), environment_skip(
    "gcp_windows_validate.sh is a bash launcher run from the macOS workstation, with git, not on Windows"))
class DryRun(DryRunFixture):
    def test_redo_says_what_it_would_send_and_changes_nothing(self):
        full = subprocess.run(["git", "-C", str(self.work), "rev-parse", "HEAD"], capture_output=True, text=True).stdout
        for args, confirmed, says in ((("redo",), None, "(all of HEAD)"),   # The machine proved no commit we have.
                                      (("redo",), full, "(the delta since %s)" % self.head),
                                      (("redo", "--full"), full, "(all of HEAD)")):
            with self.subTest(args=args, confirmed=bool(confirmed)):
                if confirmed:
                    self.confirmed.write_text(confirmed)
                elif self.confirmed.exists():
                    self.confirmed.unlink()
                self.calls.write_text("")
                done = self.run_script(*args)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn("dry run: would send %s %s" % (self.head, says), done.stdout)
                self.assertIn("nothing was changed", done.stdout)
                self.assertEqual(self.writes(), [])

    def test_expected_source_refuses_a_different_or_short_sender_before_control_plane_calls(self):
        for expected in ("9" * 40, self.head, ""):
            with self.subTest(expected=expected):
                refused = self.run_script("redo", ANGELO_GCP_DRY_RUN="0", ANGELO_GCP_EXPECTED_SOURCE=expected)
                self.assertEqual(refused.returncode, 3, (refused.stdout, refused.stderr))
                self.assertIn("expected full cut commit", refused.stderr)
                self.assertEqual(self.calls.read_text(), "")

    def test_release_build_stops_with_its_dry_run(self):
        done = self.run_script("release-build")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("dry run: would send %s" % self.head, done.stdout)
        self.assertIn("(stages release)", done.stdout)
        self.assertEqual(self.writes(), [])

    def test_release_build_watches_with_release_policy_under_bench_override(self):
        self.prepare_bench()
        # Give the watcher a run old enough to have stale output but a fresh heartbeat.
        clock = self.bin_dir / "date"
        clock.write_text('''#!/bin/sh
if [ "$1" = "+%s" ]; then
  echo "$(( $(/bin/date +%s) - 7200 ))"
else
  exec /bin/date "$@"
fi
''')
        clock.chmod(0o755)
        done = self.run_script("release-build", ANGELO_GCP_STAGES="bench", ANGELO_GCP_STALL_MINUTES="1",
                               ANGELO_GCP_STALL_CONFIRM="1", ANGELO_GCP_POLL_SECONDS="0", FAKE_RELEASE_WAIT="1")
        self.assertEqual(done.returncode, 0, (done.stdout, done.stderr))
        self.assertEqual(json.loads(self.metadata.read_text())["angelo-stages"], "release")
        self.assertIn("storage cat gs://proj-vm/live/HEARTBEAT", self.calls.read_text())
        self.assertIn("run ended: DONE (stage exit code: 0)", done.stdout)
        self.assertNotIn("STALLED", done.stderr)
        self.assertFalse(any("instances stop" in line for line in self.writes()))
        self.assertFalse(objects(self.calls.parent))

    def test_release_signing_checksums_cover_first_and_second_pass(self):
        self.prepare_bench()
        inputs = self.calls.parent / "signed inputs"
        (inputs / "payload").mkdir(parents=True)
        files = {"certificate.crt": b"public certificate", "payload/plugin name.dll": b"signed payload"}
        for name, raw in files.items():
            (inputs / name).write_bytes(raw)
        for pass_number in (1, 2):
            with self.subTest(pass_number=pass_number):
                if pass_number == 2:
                    (inputs / "signed-msi").mkdir()
                    name = "signed-msi/installer.msi"
                    files[name] = b"signed installer"
                    (inputs / name).write_bytes(files[name])
                self.calls.write_text("")
                done = self.run_script("release-signing", str(inputs))
                self.assertEqual(done.returncode, 0, (done.stdout, done.stderr))
                sums = (self.calls.parent / "signing-checksums").read_text().splitlines()
                self.assertEqual(sums, [f"{hashlib.sha256(files[name]).hexdigest()}  {name}" for name in sorted(files)])
                uploads = [line for line in self.shared_writes() if line.endswith("/release-signing/")]
                self.assertEqual(len(uploads), pass_number)
                self.assertEqual(any(f"{inputs}/signed-msi " in line for line in uploads), pass_number == 2)

    def test_release_signing_aborts_on_partial_enumeration_before_publication(self):
        self.prepare_bench()
        inputs = self.calls.parent / "incoming"
        (inputs / "payload").mkdir(parents=True)
        (inputs / "signed-msi").mkdir()
        for name in ("certificate.crt", "payload/library.dll", "signed-msi/installer.msi"):
            (inputs / name).write_text("fixture")
        find = self.bin_dir / "find"
        find.write_text('''#!/bin/sh
if [ "$1" = "$FAKE_FAIL_FIND_ROOT" ]; then
  command -p find "$@"
  echo "fixture enumeration failed" >&2
  exit 1
fi
command -p find "$@"
''')
        find.chmod(0o755)
        for root in ("certificate.crt", str(inputs / "signed-msi")):
            with self.subTest(root=root):
                self.calls.write_text("")
                done = self.run_script("release-signing", str(inputs), FAKE_FAIL_FIND_ROOT=root)
                self.assertEqual(done.returncode, 1, (done.stdout, done.stderr))
                self.assertIn("fixture enumeration failed", done.stderr)
                self.assertEqual(self.writes(), [])
                self.assertFalse((self.calls.parent / "signing-checksums").exists())

    def test_every_other_changing_command_refuses_and_calls_nothing(self):
        for command in REFUSED:
            with self.subTest(command=command):
                self.calls.write_text("")
                done = self.run_script(command)
                self.assertEqual(done.returncode, 2, (done.stdout, done.stderr))
                self.assertIn("ANGELO_GCP_DRY_RUN=1: '%s' has no dry run, so nothing was done" % command, done.stderr)
                self.assertEqual(self.calls.read_text(), "")

    def race(self, command, environments):
        barrier = self.calls.parent / "claim-barrier"
        barrier.mkdir()
        procs = []
        try:
            for i, config in enumerate(environments):
                env = {**self.env, **config, "FAKE_CLAIM_BARRIER": str(i), "FAKE_CLAIM_URL": GUARD}
                procs.append(subprocess.Popen(self.command(*command), env=env, cwd=self.work,
                                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
            outputs = [p.communicate(timeout=45) for p in procs]
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
                    p.communicate()
        self.assertEqual(sorted(p.returncode for p in procs), [0, 3], outputs)
        return next(i for i, p in enumerate(procs) if p.returncode == 0)

    def test_two_overlapping_writers_for_one_bucket(self):
        self.prepare_bench()
        secondary = self.calls.parent / "instances/proj/us-central1-a/borrower"
        secondary.mkdir(parents=True)
        (secondary / "metadata.json").write_text(json.dumps({"angelo-bucket": "proj-vm"}))
        requests = [self.request("alpha"), self.request("beta")]
        winner = self.race(("bench", "prepdry"), [requests[0][0],
                           {**requests[1][0], "ANGELO_GCP_NAME": "borrower", "ANGELO_GCP_BUCKET": "proj-vm"}])
        self.assertTrue(requests[winner][1].exists())
        self.assertFalse(requests[1 - winner][1].exists())
        self.assertEqual(len([line for line in self.writes() if "instances start" in line]), 1)
        self.assertEqual(len([line for line in self.writes() if "/bench/mcp-runtime.tar.gz" in line]), 1)

    def test_two_new_vm_requests_use_one_guard_across_data_buckets(self):
        self.prepare_bench()
        buckets = ("custom-alpha", "custom-beta")
        winner = self.race(("up",), [{"ANGELO_GCP_BUCKET": bucket, "FAKE_PROVISION": "1"} for bucket in buckets])
        self.assertEqual(json.loads(self.metadata.read_text())["angelo-bucket"], buckets[winner])
        self.assertEqual(sum("instances create" in line for line in self.writes()), 1)
        self.assertFalse(any(buckets[1 - winner] in line for line in self.calls.read_text().splitlines()))

    def test_ambiguous_create_absent_from_listing_blocks_cross_bucket_retry(self):
        self.prepare_bench()
        failed = self.run_script("up", ANGELO_GCP_BUCKET="original-custom", FAKE_PROVISION="1", FAKE_CREATE_FAIL="1")
        self.assertEqual(failed.returncode, 3, failed.stderr)
        generation = objects(self.calls.parent)[GUARD]
        self.assertTrue((self.calls.parent / "accepted-create").is_file())
        self.assertFalse((self.calls.parent / "instance-id").exists())
        self.calls.write_text("")
        refused = self.run_script("up", ANGELO_GCP_BUCKET="changed-setting", FAKE_PROVISION="1")
        self.assertEqual(refused.returncode, 3, refused.stderr)
        self.assertEqual(self.writes(), [])
        self.assertEqual(objects(self.calls.parent)[GUARD], generation)

    def test_stop_and_release_with_a_receipt_from_fresh_processes(self):
        self.prepare_bench()
        first, _ = self.bench("fresh")
        self.assertEqual(first.returncode, 0, first.stderr)
        request, _ = self.request("fresh")
        released = self.run_script("release", **request)
        self.assertEqual(released.returncode, 0, released.stderr)
        self.assertEqual(self.status.read_text(), "RUNNING")
        stopped = self.run_script("stop", **request)
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertEqual(self.status.read_text(), "TERMINATED")
        self.assertNotIn(LEASE, objects(self.calls.parent))
        self.assertTrue(any(line.endswith("/cmd-release") for line in self.writes()))

    def test_same_slug_waiter_cannot_stop_a_later_dispatch(self):
        self.prepare_bench()
        initial = self.run_script("redo")
        self.assertEqual(initial.returncode, 0, initial.stderr)
        before = json.loads(self.metadata.read_text())
        refused = self.run_script("redo")
        self.assertEqual(refused.returncode, 3, refused.stderr)
        self.assertEqual(json.loads(self.metadata.read_text()), before)
        queued = self.calls.parent / "held.ps1"
        queued.write_text("# held command")
        sent = self.run_script("send", str(queued))
        self.assertEqual(sent.returncode, 0, sent.stderr)
        self.assertEqual(json.loads(self.metadata.read_text()), before)
        env = {**self.env, "FAKE_PAUSE_RESULT": "1", "ANGELO_GCP_WAIT_HOURS": "-1"}
        with subprocess.Popen(self.command("wait-off"), env=env, cwd=self.work, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as waiter:
            try:
                deadline = time.monotonic() + 20
                while not (self.calls.parent / "polling").exists() and waiter.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue((self.calls.parent / "polling").exists())
                self.status.write_text("TERMINATED")
                later = self.run_script("redo")
                self.assertEqual(later.returncode, 0, later.stderr)
                (self.calls.parent / "continue-poll").touch()
                _, errors = waiter.communicate(timeout=30)
                self.assertEqual(waiter.returncode, 3, errors)
            finally:
                if waiter.poll() is None:
                    waiter.kill()
        current = json.loads(self.metadata.read_text())
        self.assertEqual(current["angelo-lock"], before["angelo-lock"])
        for key in ("angelo-lock-generation", "angelo-src-nonce"):
            self.assertNotEqual(current[key], before[key])
        self.assertEqual(self.status.read_text(), "RUNNING")
        self.assertFalse(any("instances stop" in line for line in self.writes()))

    def test_request_resumes_in_new_shell_before_delivery_and_wait(self):
        self.prepare_bench()
        self.metadata.write_text(json.dumps({"angelo-bench-ab-arm-a": "stale", "unrelated": "kept"}))
        first, receipt = self.bench("resume")
        self.assertEqual(first.returncode, 0, (first.stdout, first.stderr))
        request, _ = self.request("resume")
        existing = json.loads(receipt.read_text())
        initial = json.loads(self.metadata.read_text())
        self.assertEqual(existing, {"vm": "vm", "zone": "us-central1-a", "project": "proj", "commit": self.commit,
                                    "lock": initial["angelo-lock"], "source_nonce": initial["angelo-src-nonce"]})
        self.assertEqual(stat.S_IMODE(receipt.stat().st_mode), 0o600)
        self.assertEqual(initial["unrelated"], "kept")
        self.assertNotIn("angelo-bench-ab-arm-a", initial)
        writes = self.shared_writes()
        claim = next(i for i, line in enumerate(writes) if "add-metadata" in line and "angelo-lock=" in line)
        clear = next(i for i, line in enumerate(writes) if "--keys=angelo-bench-ab-arm-a" in line)
        upload = next(i for i, line in enumerate(writes) if line.endswith("/bench/mcp-runtime.tar.gz"))
        start = next(i for i, line in enumerate(writes) if "instances start" in line)
        self.assertEqual([claim, clear, upload, start], sorted([claim, clear, upload, start]))
        shell = shutil.which("zsh") or shutil.which("sh") or "/bin/bash"
        ready = self.run_script("wait-preboot", shell=shell, **request)
        self.assertEqual(ready.returncode, 0, (ready.stdout, ready.stderr))
        self.assertIn("PREBOOT READY:", ready.stdout)
        msi = self.calls.parent / "candidate MSI.msi"
        msi.write_bytes(b"ready candidate")
        ready_marker = self.calls.parent / "preboot-ready"
        ready_marker.unlink()
        too_early = self.run_script("bench", "deliver", str(msi), **request)
        self.assertEqual(too_early.returncode, 3, too_early.stderr)
        self.assertFalse((self.calls.parent / "uploaded-candidate").exists())
        ready_marker.touch()
        delivered = self.run_script("bench", "deliver", msi.name, cwd=msi.parent, **request)
        self.assertEqual(delivered.returncode, 0, (delivered.stdout, delivered.stderr))
        items = json.loads(self.metadata.read_text())
        self.assertEqual(items["angelo-src-nonce"], existing["source_nonce"])
        self.assertEqual(items["angelo-bench-candidate-sha256"], hashlib.sha256(msi.read_bytes()).hexdigest())
        self.assertEqual((self.calls.parent / "uploaded-candidate").read_bytes(), msi.read_bytes())
        self.assertNotIn("angelo-lock", items)
        self.assertEqual(list(objects(self.calls.parent)), [f"gs://proj-vm/bench/candidate/{hashlib.sha256(msi.read_bytes()).hexdigest()}.msi"])
        repeated = self.run_script("bench", "wait", **request)
        self.assertEqual(repeated.returncode, 3)

    def test_receipt_and_metadata_mismatch_refuse_every_resumed_entry(self):
        self.prepare_bench()
        first, receipt = self.bench("mismatch")
        self.assertEqual(first.returncode, 0, first.stderr)
        request, _ = self.request("mismatch")
        original = json.loads(self.metadata.read_text())
        msi = self.calls.parent / "candidate.msi"
        msi.write_bytes(b"bytes")
        for key, value in (("angelo-lock", original["angelo-lock"] + "-other"),
                           ("angelo-src-nonce", "1-2-" + "b" * 32),
                           ("angelo-src-commit", "a" * 40)):
            self.metadata.write_text(json.dumps({**original, key: value}))
            for command in (("bench", "deliver", str(msi)), ("bench", "wait"), ("wait-off",),
                            ("wait-preboot",), ("stop",), ("release",), ("unlock",)):
                with self.subTest(key=key, command=command):
                    self.calls.write_text("")
                    refused = self.run_script(*command, **request)
                    self.assertEqual(refused.returncode, 3, (refused.stdout, refused.stderr))
                    self.assertEqual(self.shared_writes(), [])
        self.metadata.write_text(json.dumps(original))
        valid = receipt.read_text()
        receipt.write_text(valid.replace('"vm":', '"vm": "duplicate", "vm":'))
        refused = self.run_script("stop", **request)
        self.assertEqual(refused.returncode, 3)

    def test_receipt_cannot_attach_to_same_record_in_another_generation(self):
        self.prepare_bench()
        first, _ = self.bench("generation")
        self.assertEqual(first.returncode, 0, first.stderr)
        request, _ = self.request("generation")
        url = "gs://proj-vm/angelo-windows-lease"
        old = objects(self.calls.parent)[url]
        self.assertNotEqual(seed(self.calls.parent, url, old["body"]), old["generation"])
        self.calls.write_text("")
        refused = self.run_script("wait-preboot", **request)
        self.assertEqual(refused.returncode, 3)
        self.assertEqual(self.shared_writes(), [])

    def test_legacy_relative_msi_from_outside_checkout(self):
        self.prepare_bench()
        msi = self.calls.parent / "relative.msi"
        msi.write_bytes(b"caller bytes")
        (self.work / msi.name).write_bytes(b"different checkout bytes")
        # Untracked decoy is harmless to the archive, which intentionally uses committed HEAD.
        ready = self.run_script("bench", "prepdry", cwd=msi.parent, ANGELO_BENCH_CANDIDATE_WAIT_MINUTES="0",
                                ANGELO_BENCH_CANDIDATE_MSI=msi.name, ANGELO_BENCH_MCP_RUNTIME="fixture",
                                FAKE_COMPLETE_ON_START="1")
        self.assertEqual(ready.returncode, 0, (ready.stdout, ready.stderr))
        self.assertEqual((self.calls.parent / "uploaded-candidate").read_bytes(), msi.read_bytes())

    def test_legacy_release_stop_and_wait_require_the_callers_slug(self):
        self.prepare_bench()
        owner = {"ANGELO_VM_LOCK_SLUG": "legacy-owner"}
        started = self.run_script("redo", **owner)
        self.assertEqual(started.returncode, 0, (started.stdout, started.stderr))
        original = objects(self.calls.parent)
        for command in ("release", "stop", "wait-off"):
            with self.subTest(command=command):
                self.calls.write_text("")
                refused = self.run_script(command, ANGELO_VM_LOCK_SLUG="legacy-owner-other",
                                          ANGELO_GCP_WAIT_HOURS="0", ANGELO_GCP_POLL_SECONDS="0")
                self.assertEqual(refused.returncode, 3, (refused.stdout, refused.stderr))
                self.assertIn("is held by legacy-owner.", refused.stderr)
                self.assertEqual(self.shared_writes(), [])
                self.assertEqual(self.status.read_text(), "RUNNING")
                self.assertEqual(objects(self.calls.parent), original)
        self.calls.write_text("")
        released = self.run_script("release", **owner)
        self.assertEqual(released.returncode, 0, (released.stdout, released.stderr))
        self.assertTrue(any(line.endswith(" gs://proj-vm/cmd-release") for line in self.shared_writes()))
        stopped = self.run_script("stop", **owner)
        self.assertEqual(stopped.returncode, 0, (stopped.stdout, stopped.stderr))
        self.assertEqual(self.status.read_text(), "TERMINATED")
        self.assertFalse(objects(self.calls.parent))
        finished = self.run_script("redo", **owner, FAKE_COMPLETE_ON_START="1")
        self.assertEqual(finished.returncode, 0, (finished.stdout, finished.stderr))
        waited = self.run_script("wait-off", **owner)
        self.assertEqual(waited.returncode, 0, (waited.stdout, waited.stderr))
        self.assertIn("run ended: DONE", waited.stdout)
        self.assertFalse(objects(self.calls.parent))

    def test_candidate_changing_between_selection_and_upload_is_refused(self):
        self.prepare_bench()
        msi = self.calls.parent / "candidate.msi"
        msi.write_bytes(b"original")
        refused = self.run_script("bench", "prepdry", cwd=msi.parent, ANGELO_BENCH_CANDIDATE_WAIT_MINUTES="0",
                                  ANGELO_BENCH_CANDIDATE_MSI=msi.name, ANGELO_BENCH_MCP_RUNTIME="fixture",
                                  FAKE_CHANGE_CANDIDATE=str(msi))
        self.assertEqual(refused.returncode, 3)
        self.assertIn("candidate changed", refused.stderr)
        self.assertFalse((self.calls.parent / "uploaded-candidate").exists())
        self.assertFalse(objects(self.calls.parent))

    def test_cached_candidate_needs_exact_bytes_and_an_unchanged_generation(self):
        self.prepare_bench()
        msi = self.calls.parent / "cache.msi"
        msi.write_bytes(b"matching bytes\x00\xff")
        digest = hashlib.sha256(msi.read_bytes()).hexdigest()
        url = f"gs://proj-vm/bench/candidate/{digest}.msi"
        for payload, replace, expected in ((b"wrong bytes", "", 3), (msi.read_bytes(), "1", 3), (msi.read_bytes(), "", 0)):
            with self.subTest(replace=replace, expected=expected):
                seed(self.calls.parent, url, base64.b64encode(payload).decode())
                self.calls.write_text("")
                result = self.run_script("bench", "prepdry", ANGELO_BENCH_CANDIDATE_WAIT_MINUTES="0",
                                         ANGELO_BENCH_CANDIDATE_MSI=str(msi), ANGELO_BENCH_MCP_RUNTIME="fixture",
                                         FAKE_REPLACE_CANDIDATE_ON_READ=replace, FAKE_COMPLETE_ON_START="1")
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(any("instances start" in line for line in self.writes()), expected == 0)
                self.assertFalse(any("storage cp" in line and url in line for line in self.writes()))

    def test_uncertain_lock_write_and_readback_hold_recovery_authority(self):
        for option_name in ("FAKE_READBACK_FAIL", "FAKE_LOCK_WRITE_FAIL"):
            with self.subTest(failure=option_name):
                # Separate simulated clouds for independent unresolved operations.
                if not hasattr(self, "commit"):
                    self.prepare_bench()
                self.calls.write_text("")
                failed, receipt = self.bench("lock", **{option_name: "1"})
                self.assertEqual(failed.returncode, 3, failed.stderr)
                self.assertFalse(receipt.exists())
                self.assertIn("Windows ownership recovery record:", failed.stderr)
                self.assertFalse(any("input/send-" in line for line in self.shared_writes()))
                self.assertTrue(any(url.endswith("/angelo-windows-operation") for url in objects(self.calls.parent)))
                self.assertIn("angelo-lock", json.loads(self.metadata.read_text()))
                # Fixture teardown only, simulating reconciled control-plane state before the next case.
                (self.calls.parent / "objects.json").unlink()
                self.metadata.unlink()

    def test_ambiguous_start_retains_receipt_and_never_restores_or_stops(self):
        self.prepare_bench()
        failed, receipt = self.bench("start", FAKE_START_FAIL="off")
        self.assertEqual(failed.returncode, 3, (failed.stdout, failed.stderr))
        self.assertTrue(receipt.exists())
        self.assertTrue(any(url.endswith("/angelo-windows-operation") for url in objects(self.calls.parent)))
        self.assertTrue(any(url.endswith("/angelo-windows-lease") for url in objects(self.calls.parent)))
        self.assertEqual(sum("set-scheduling" in line for line in self.writes()), 1)
        request, _ = self.request("start")
        self.calls.write_text("")
        refused = self.run_script("wait-off", **request)
        self.assertEqual(refused.returncode, 3)
        self.assertEqual(self.shared_writes(), [])
        # The accepted start becomes visible after the off observation.
        self.status.write_text("RUNNING")
        self.assertEqual(self.run_script("stop", **request).returncode, 3)
        self.assertEqual(self.shared_writes(), [])

    def test_confirmed_safe_failure_releases_the_fresh_request(self):
        self.prepare_bench()
        failed, receipt = self.bench("safe", FAKE_RECEIPT_RACE="1")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("Could not publish ANGELO_GCP_OWNERSHIP_RECEIPT", failed.stderr)
        self.assertEqual(receipt.read_text(), "already here")
        self.assertNotIn("angelo-lock", json.loads(self.metadata.read_text()))
        self.assertFalse(objects(self.calls.parent))
        self.assertFalse(any("instances start" in line for line in self.writes()))
        self.assertFalse(self.runtime.exists())

    def guarded_bench_failure(self, expected_code, **failure):
        self.prepare_bench()
        request, receipt = self.request("guarded")
        workspace = self.calls.parent / "bench workspace"
        workspace.mkdir()
        sentinel = workspace / "other work"
        sentinel.touch()
        launcher = self.work / "scripts/angelo/gcp_windows_validate.sh"
        # Match the adapter's order, including its explicit exit on success.
        script = """
source "$1"
GCP_KEEP_GUARD=1
vm_lock_enter
same_commit_still "$ANGELO_GCP_EXPECTED_SOURCE"
bench bench prepdry
vm_exit 0
"""
        failed = subprocess.run(
            ["bash", "-c", script, "studio-bench-fixture", str(launcher)],
            env={**self.env, **request, **failure, "ANGELO_GCP_EXPECTED_SOURCE": self.commit, "TMPDIR": workspace.name},
            cwd=workspace.parent, capture_output=True, text=True, timeout=60)
        output = failed.stdout + failed.stderr
        self.assertEqual(failed.returncode, expected_code, output)
        self.assertTrue(receipt.is_file(), output)
        self.assertEqual(list(workspace.iterdir()), [sentinel], failed.stderr)
        journals = list(workspace.parent.glob("angelo-win-ownership.*"))
        self.assertEqual(len(journals), 1, failed.stderr)
        self.assertIn("Windows ownership recovery record:", failed.stderr)
        self.assertIn(f"/{journals[0].name}.", failed.stderr)
        recovery = (journals[0] / "recovery").read_text()
        generations = [row.split()[1] for row in recovery.splitlines()
                       if row.startswith("generation ") and row.endswith(f" {GUARD}")]
        self.assertEqual(len(generations), 1, recovery)
        return failed, receipt, recovery, generations[0]

    def test_sourced_bench_backs_out_definite_failure_under_the_preheld_guard(self):
        failed, receipt, recovery, guard_generation = self.guarded_bench_failure(1, FAKE_RECEIPT_RACE="1")
        self.assertIn("Could not publish ANGELO_GCP_OWNERSHIP_RECEIPT", failed.stderr)
        self.assertEqual(receipt.read_text(), "already here")
        metadata = json.loads(self.metadata.read_text())
        self.assertIn("angelo-dispatch-failed", metadata)
        self.assertNotIn("angelo-lock", metadata)
        self.assertNotIn("angelo-lock-generation", metadata)
        self.assertFalse(objects(self.calls.parent))
        self.assertIn(f"confirmed remove {GUARD} generation {guard_generation}", recovery)
        self.assertFalse(any("instances start" in line for line in self.writes()))
        self.assertFalse(self.runtime.exists())

    def test_sourced_bench_retains_the_preheld_guard_on_an_ambiguous_start(self):
        failed, receipt, recovery, guard_generation = self.guarded_bench_failure(3, FAKE_START_FAIL="off")
        self.assertEqual(json.loads(receipt.read_text())["commit"], self.commit)
        self.assertIn("pending start VM", recovery.splitlines()[-1], failed.stdout + failed.stderr)
        retained = objects(self.calls.parent)
        self.assertEqual(retained[GUARD]["generation"], guard_generation)
        self.assertIn(LEASE, retained)
        self.assertFalse(any("storage rm" in line and GUARD in line for line in self.writes()))
        self.assertFalse(any("instances stop" in line for line in self.writes()))
        self.assertEqual(sum("set-scheduling" in line for line in self.writes()), 1)
        other, other_receipt = self.request("other")
        self.calls.write_text("")
        refused = self.run_script("bench", "prepdry", **other, ANGELO_GCP_EXPECTED_SOURCE=self.commit)
        self.assertEqual(refused.returncode, 3, refused.stderr)
        self.assertEqual(self.writes(), [])
        self.assertFalse(other_receipt.exists())
        self.assertEqual(objects(self.calls.parent), retained)

    def test_commit_mismatch_during_dispatch_prevents_receipt_and_runtime(self):
        self.prepare_bench()
        refused, receipt = self.bench("moved", FAKE_CHANGE="angelo-src-commit")
        self.assertEqual(refused.returncode, 3)
        self.assertIn("did not confirm this request and its metadata", refused.stderr)
        self.assertEqual(json.loads(self.metadata.read_text())["angelo-src-commit"], "other-request")
        self.assertFalse(receipt.exists())
        self.assertFalse(self.runtime.exists())
        self.assertFalse(any("instances start" in line for line in self.writes()))

    def run_live_mcp(self, **extra):
        self.prepare_bench()
        scripts = self.work / "scripts/angelo"
        for name in ("gcp_windows_mcp_live.sh", "gcp_metadata_restore.py", "windows_mcp_live.ps1"):
            shutil.copy(SCRIPTS / name, scripts)
        (scripts / "install_rule.py").write_text("import sys\nsys.stdin.read()\n")
        cmake = self.work / "source/creator/CMakeLists.txt"
        cmake.parent.mkdir(parents=True, exist_ok=True)
        cmake.write_text("# fixture install configuration\n")
        git = ["git", "-C", str(self.work), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(git + ["add", "-A"], check=True, capture_output=True)
        subprocess.run(git + ["commit", "-qm", "MCP fixture"], check=True, capture_output=True)
        head = subprocess.check_output(git + ["rev-parse", "HEAD"], text=True).strip()
        msi = self.calls.parent / "fixture.msi"
        msi.write_bytes(b"fixture")
        original = {"angelo-bucket": "original-bucket", "angelo-bench-ab-arm-a": "previous", "unrelated": "kept"}
        self.metadata.write_text(json.dumps(original))
        env = dict(self.env, VM="vm", BASE=head, MSI=msi.name, ONLY="", ANGELO_MIN_FREE_GB="0",
                   ANGELO_MCP_GUEST_SCRIPT="", OUT=str(self.calls.parent / "mcp-out"), **extra)
        done = subprocess.run(["/bin/bash", str(scripts / "gcp_windows_mcp_live.sh")], cwd=msi.parent,
                              capture_output=True, text=True, env=env, timeout=60)
        return done, original

    def assert_mcp_cleanup(self, expected, stopped, **failure):
        done, original = self.run_live_mcp(**failure)
        self.assertEqual(done.returncode, expected, (done.stdout, done.stderr))
        self.assertEqual(sum("instances stop" in line for line in self.writes()), stopped)
        rows = objects(self.calls.parent)
        if expected == 3:
            self.assertEqual(json.loads(self.metadata.read_text())["angelo-bucket"], "proj-vm")
            self.assertTrue({GUARD, LEASE, "gs://original-bucket/angelo-windows-operation"} <= rows.keys())
            self.assertIn("Windows ownership recovery record:", done.stderr)
        else:
            self.assertEqual(json.loads(self.metadata.read_text()), original)
            self.assertFalse(any("angelo-windows-" in url for url in rows))
            self.assertIn("Cleanup verified", done.stdout)
        if not failure.get("FAKE_START_FAIL"):
            sent = (self.calls.parent / "queued-guest.ps1").read_bytes()
            self.assertEqual(sent, (self.calls.parent / "mcp-out/windows_mcp_live.ps1").read_bytes())
            self.assertNotIn(b"@@", sent)
            self.assertEqual((self.calls.parent / "mcp-out/command.exit").read_bytes(), b"0\r\n")
            self.assertIn("results-steps: gs://", (self.calls.parent / "mcp-out/command.log").read_text())
        self.assertEqual("DONE: every step passed" in done.stdout, expected == 0)

    def test_live_mcp_normal_cleanup(self):
        self.assert_mcp_cleanup(0, 0)

    def test_live_mcp_ambiguous_start(self):
        self.assert_mcp_cleanup(3, 0, FAKE_START_FAIL="off")

    def test_live_mcp_tries_its_own_stop_after_result_polling_fails(self):
        self.assert_mcp_cleanup(0, 1, FAKE_POLL_FAIL="1")

    def test_live_mcp_returns_raw_uncertain_stop_status(self):
        self.assert_mcp_cleanup(3, 1, FAKE_POLL_FAIL="1", FAKE_STOP_FAIL="1")

    def test_live_mcp_rejects_a_stale_nonce_before_the_stop_fallback(self):
        self.assert_mcp_cleanup(3, 0, FAKE_POLL_FAIL="1", FAKE_STALE_DURING_POLL="1")

    def test_optional_result_listing_failure_prevents_dispatch(self):
        self.prepare_bench()
        refused, receipt = self.bench("listing", FAKE_RESULT_LIST_FAIL="1")
        self.assertEqual(refused.returncode, 3)
        self.assertFalse(receipt.exists())
        self.assertFalse(self.runtime.exists())
        self.assertNotIn("angelo-lock", json.loads(self.metadata.read_text()))

if __name__ == "__main__":
    unittest.main()
