# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Render the Studio queue and drive the real Wait-QueuedCommands polling loop."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
import json
import os
import shutil
import subprocess
import unittest

from gcp_windows_dry_run_fixture import SCRIPTS, SigningHoldFixture
from gcp_windows_fake_storage import objects, put, transaction
from host_test_policy import environment_skip


@unittest.skipUnless(os.name != "nt" and shutil.which("bash") and shutil.which("git") and shutil.which("pwsh"),
                     environment_skip("the offline rendered queue fixture requires Bash, Git and PowerShell on the host"))
class SigningQueue(SigningHoldFixture):
    def setUp(self):
        super().setUp()
        self.prepare_signing(interface3=True)
        self.fixture = self.calls.parent.resolve()
        self.queue = self.fixture / "queue.ps1"
        self.driver = self.fixture / "wait.ps1"
        self.native_capture = self.fixture / "native-capture.ps1"
        capture = (SCRIPTS / "windows_native_call.ps1").read_text()
        exit_line = "        $code = $LASTEXITCODE"
        self.assertEqual(capture.count(exit_line), 1)
        self.native_capture.write_text(capture.replace(exit_line, exit_line + """
        if ($Arguments[1] -ceq 'rm' -and $Arguments[-1] -ceq $env:FAKE_QUEUE_MISSING_DELETE_CODE) { $code = $null }
"""))
        self.nonce = "1234-5678-" + "9" * 32
        self.slug = self.env["ANGELO_VM_LOCK_SLUG"]
        self.shell = shutil.which("pwsh")
        self.journal = self.fixture / "journal"
        self.journal.mkdir()
        subprocess.run(["bash", "-c", '''
ROOT="$1"
source "$ROOT/scripts/angelo/gcp_windows_signing_hold.sh"
hold_record() { :; }
hold_transfer_bound() { return 0; }
fixture_slug="$5"
vm_lock_slug() { printf '%s' "$fixture_slug"; }
HOLD_INSTANCE_ID=974210
hold_render_queue "$2" "$3" "$4" "$ROOT/scripts/angelo"
''', "render-queue", str(self.work), str(self.queue), self.commit, self.nonce, self.slug],
                       check=True, capture_output=True, timeout=60)
        self.driver.write_text('''
param($Queue, $Gcloud, $Bucket, $Fixture, $Shell, $NativeCall)
. $NativeCall
. $Queue
function Get-AngeloSigningQueueJournal($Work) {
    if (-not $env:FAKE_QUEUE_NO_AUTHORITY) { Join-Path $Fixture 'journal' }
}
$script:Poll = 0
function Get-Date([string]$Format) {
    $now = ([datetime]'2026-09-18T08:00:00Z').AddSeconds(15 * $script:Poll)
    if ($Format) { return $now.ToString($Format) }
    return $now
}
function Start-Sleep([int]$Seconds) {
    Copy-Item -LiteralPath (Join-Path $Fixture 'objects.json') (Join-Path $Fixture "poll-$script:Poll.json")
    $script:Poll++
    if ($env:FAKE_QUEUE_SEQUENCE) {
        $env:FAKE_SIGNING_PAUSE_WRITE = ''
        $env:FAKE_SIGNING_PAUSE_DELETE = ''
        $env:FAKE_SIGNING_LOST_DELETE = ''
        switch ($script:Poll) {
            1 { $env:FAKE_SIGNING_PAUSE_DELETE = $env:FAKE_QUEUE_LEAF }
            2 {
                $env:FAKE_SIGNING_LOST_DELETE = $env:FAKE_QUEUE_LEAF
                $env:FAKE_SIGNING_PAUSE_WRITE = $env:FAKE_QUEUE_LOG + '.consumed'
            }
            3 { $env:FAKE_SIGNING_PAUSE_WRITE = 'drained' }
            4 { $env:FAKE_SIGNING_LOST_WRITE = 'drained' }
        }
    }
}
$global:PSNativeCommandUseErrorActionPreference = $false
Wait-QueuedCommands $Gcloud $Bucket 'cmd' (Join-Path $Fixture 'logs') $Fixture 2 -Shell $Shell
''')
        self.marker = f"{self.bucket}/cmd-release"
        self.prefix = f"{self.bucket}/signing-releases/{self.nonce}"
        self.counter = self.fixture / "executions"
        self.name = f"{self.slug}-verify-{'7' * 32}"
        self.command = f"{self.bucket}/cmd/{self.name}.ps1"
        self.log = f"{self.bucket}/cmd-out/cmd-cmd-{self.name}.log"

    def offer_release(self, *, nonce=None, replacement=False):
        nonce = nonce or self.nonce
        boot = "2026-09-18T07:00:00Z"
        token = "4" * 32
        body = (f"proj|us-central1-a|vm|proj-vm|{self.slug}|{'a' * 64}|{'b' * 64}|{'c' * 64}|"
                f"drain-v1|{self.commit}|{nonce}|974210|{boot}|{token}|1790000000\n")
        digest = hashlib.sha256(body.encode()).hexdigest()
        metadata = {"angelo-signing-release": token, "angelo-signing-plan-sha256": digest}
        with transaction(self.fixture) as state:
            generation = put(state, self.marker, body, metadata)
            permit = f"drain-v1|{nonce}|{self.commit}|974210|{boot}|{token}|{generation}|{digest}"
            permit_gen = put(state, self.prefix + "/permit", permit + "\n", metadata)
            if replacement:
                put(state, self.marker, body, metadata)
        return f"{permit}|{permit_gen}|queue-empty\n"

    def offer_command(self):
        script = "Add-Content -LiteralPath $env:FAKE_QUEUE_EXECUTIONS 'ran'\nWrite-Output 'native result'\nexit 7\n"
        with transaction(self.fixture) as state:
            return put(state, self.command, script, {
                "angelo-signing-transfer": "7" * 32, "angelo-signing-request": "8" * 64,
                "angelo-signing-submission": "9" * 32,
            })

    def wait_queue(self, **faults):
        gcloud = self.fixture / "bin" / "gcloud"
        done = subprocess.run([self.shell, "-NoProfile", "-NonInteractive", "-File", str(self.driver), str(self.queue),
                               str(gcloud), self.bucket.removeprefix("gs://"), str(self.fixture), self.shell,
                               str(self.native_capture)],
                              capture_output=True, text=True, timeout=60, env={
                                  **self.env, "FAKE_QUEUE_EXECUTIONS": str(self.counter), **faults,
                              })
        self.assertEqual(done.returncode, 0, (done.stdout, done.stderr))
        return done.stdout, objects(self.fixture)

    def assert_incomplete(self, **faults):
        before = objects(self.fixture)[self.marker]
        output, after = self.wait_queue(**faults)
        self.assertIn("== signing queue retired incomplete:", output)
        self.assertNotIn("== cmd released", output)
        self.assertNotIn(self.prefix + "/drained", after)
        return before, after

    def test_wait_reconciles_all_partial_results_before_consuming_release_once(self):
        witness = self.offer_release()
        generation = self.offer_command()
        log_leaf = self.log.split("/")[-1]
        output, final = self.wait_queue(FAKE_QUEUE_SEQUENCE="1", FAKE_QUEUE_LEAF=self.name + ".ps1",
                                        FAKE_QUEUE_LOG=log_leaf, FAKE_SIGNING_PAUSE_WRITE=log_leaf + ".exit")
        self.assertIn("== cmd released", output)
        self.assertNotIn("retired incomplete", output)
        self.assertEqual(self.counter.read_text().splitlines(), ["ran"])
        first, second, third, fourth = (
            json.loads((self.fixture / f"poll-{index}.json").read_text())["objects"] for index in range(4)
        )
        self.assertIn("native result", first[self.log]["body"])
        self.assertNotIn(self.log + ".exit", first)
        self.assertEqual(first[self.command]["generation"], generation)
        self.assertEqual(second[self.log + ".exit"]["body"].strip(), "7")
        self.assertIn(self.command, second)
        self.assertNotIn(self.command, third)
        self.assertNotIn(self.log + ".consumed", third)
        self.assertTrue(all(self.marker in state for state in (first, second, third)))
        self.assertNotIn(self.marker, fourth)
        self.assertNotIn(self.prefix + "/drained", fourth)
        self.assertEqual(final[self.log], first[self.log])
        self.assertEqual(final[self.log + ".exit"], second[self.log + ".exit"])
        self.assertEqual(final[self.log + ".consumed"]["body"], final[self.log + ".exit"]["body"])
        self.assertTrue((self.journal / f"{self.name}.done").is_file())
        self.assertEqual(final[self.prefix + "/drained"]["body"], witness)

    def test_wait_releases_after_a_successful_delete_that_reports_progress_on_stderr(self):
        # Found on a Windows test VM: `gcloud storage rm` exits 0 and writes "Removing objects:" to stderr. The guest
        # refused any stderr, so every successful marker delete counted as a failure and the hold never drained.
        witness = self.offer_release()
        output, final = self.wait_queue()
        self.assertIn("== cmd released", output)
        self.assertNotIn(self.marker, final)
        self.assertEqual(final[self.prefix + "/drained"]["body"], witness)
        self.assertEqual((self.journal / "release-deleted").read_text(), witness)

    def test_wait_keeps_release_incomplete_after_a_lost_delete_reply(self):
        # Only an acknowledged delete permits the drain proof; a lost reply leaves the marker's fate unproven.
        self.offer_release()
        output, after = self.wait_queue(FAKE_SIGNING_LOST_DELETE="cmd-release")
        self.assertIn("== signing queue retired incomplete:", output)
        self.assertNotIn(self.marker, after)
        self.assertNotIn(self.prefix + "/drained", after)
        self.assertFalse((self.journal / "release-deleted").exists())

    def test_missing_marker_delete_exit_code_cannot_earn_a_witness_even_after_absence(self):
        self.offer_release()
        _, after = self.assert_incomplete(FAKE_QUEUE_MISSING_DELETE_CODE=self.marker)
        self.assertNotIn(self.marker, after)
        self.assertFalse((self.journal / "release-deleted").exists())

    def test_missing_queue_input_delete_exit_code_cannot_publish_consumption(self):
        self.offer_release()
        self.offer_command()
        _, after = self.assert_incomplete(FAKE_QUEUE_MISSING_DELETE_CODE=self.command)
        self.assertNotIn(self.command, after)
        self.assertIn(self.log + ".exit", after)
        self.assertNotIn(self.log + ".consumed", after)
        self.assertFalse((self.journal / f"{self.name}.done").exists())

    def test_storage_job_requires_completed_state_and_an_explicit_integer_exit(self):
        driver = self.driver.read_text().split("Wait-QueuedCommands $Gcloud", 1)[0]
        self.driver.write_text(driver + """
$ErrorActionPreference = 'Stop'
function No-Native-Process { 'PowerShell output without a native process' }
$global:LASTEXITCODE = 0
if (Read-AngeloSigningStorage 'No-Native-Process' @('storage', 'rm')) { throw 'inherited exit status accepted' }
function Start-Job {
    [CmdletBinding()] param($ScriptBlock, $ArgumentList)
    [pscustomobject]@{ State = $script:StorageJobState }
}
function Wait-Job { [CmdletBinding()] param($Job, $Timeout) $Job }
function Receive-Job { [CmdletBinding()] param($Job) $script:StorageJobOutput }
function Remove-Job { [CmdletBinding()] param($Job, [switch]$Force) }
$script:StorageJobState = 'Completed'
foreach ($result in @(
    @(), @([pscustomobject]@{ Lines = @('unexpected native output') }),
    @([pscustomobject]@{ Code = $null }), @([pscustomobject]@{ Code = '0' }),
    @([pscustomobject]@{ Code = 0 }, [pscustomobject]@{ Code = 0 })
)) {
    $script:StorageJobOutput = $result
    if (Invoke-AngeloSigningStorage $Gcloud @('storage', 'rm')) { throw 'invalid job output accepted' }
}
$script:StorageJobOutput = [pscustomobject]@{ Code = 0; Err = @('SDK progress') }
foreach ($state in @($null, 'Failed', 'Stopped')) {
    $script:StorageJobState = $state
    if (Invoke-AngeloSigningStorage $Gcloud @('storage', 'rm')) { throw 'unfinished job accepted' }
}
$script:StorageJobState = 'Completed'
foreach ($code in @(0, 7)) {
    $script:StorageJobOutput.Code = $code
    $read = Invoke-AngeloSigningStorage $Gcloud @('storage', 'rm')
    if (-not $read -or $read.Code -ne $code -or $read.Err[0] -cne 'SDK progress') {
        throw 'a genuine exit status was lost'
    }
}
""")
        self.wait_queue()

    def test_wait_never_releases_a_marker_that_vanished_before_any_delete_attempt(self):
        self.offer_release()
        with transaction(self.fixture) as state:
            del state["objects"][self.marker]
        output, after = self.wait_queue()
        self.assertIn("== signing queue retired incomplete:", output)
        self.assertNotIn(self.prefix + "/drained", after)
        self.assertFalse((self.journal / "release-deleted").exists())

    def test_wait_refuses_stale_nonce(self):
        self.offer_release(nonce="1111-2222-" + "3" * 32)
        before, after = self.assert_incomplete()
        self.assertEqual(after[self.marker], before)

    def test_wait_refuses_same_bytes_at_a_generation_other_than_the_permit(self):
        self.offer_release(replacement=True)
        before, after = self.assert_incomplete()
        self.assertEqual(after[self.marker], before)

    def test_wait_refuses_replacement_between_read_and_conditional_delete(self):
        self.offer_release()
        before, after = self.assert_incomplete(FAKE_SIGNING_REPLACE_AT_DELETE="cmd-release")
        self.assertNotEqual(after[self.marker]["generation"], before["generation"])
        self.assertEqual(after[self.marker]["body"], before["body"])
        self.assertIn(f"--if-generation-match={before['generation']} {self.marker}", self.calls.read_text())

    def test_wait_refuses_failed_listing_even_when_queue_is_empty(self):
        self.offer_release()
        before, after = self.assert_incomplete(FAKE_SIGNING_PARTIAL_LIST="")
        self.assertEqual(after[self.marker], before)

    def test_wait_refuses_unknown_or_foreign_objects(self):
        self.offer_release()
        with transaction(self.fixture) as state:
            put(state, f"{self.bucket}/cmd/nested/unowned.ps1", "exit 0")
        before, after = self.assert_incomplete()
        self.assertEqual(after[self.marker], before)
        self.assertFalse(self.counter.exists())

    def test_wait_refuses_claim_without_native_result_even_when_command_is_gone(self):
        self.offer_release()
        (self.journal / f"{self.name}.started").touch()
        before, after = self.assert_incomplete()
        self.assertEqual(after[self.marker], before)
        self.assertFalse(self.counter.exists())

    def test_wait_refuses_replaced_command_and_does_not_replay_native_work(self):
        self.offer_release()
        generation = self.offer_command()
        _, after = self.assert_incomplete(FAKE_SIGNING_REPLACE_AT_DELETE=self.name + ".ps1")
        self.assertEqual(self.counter.read_text().splitlines(), ["ran"])
        self.assertNotEqual(after[self.command]["generation"], generation)
        self.assertIn(self.log + ".exit", after)
        self.assertNotIn(self.log + ".consumed", after)

    def test_wait_requires_live_hold_authority(self):
        self.offer_release()
        self.offer_command()
        before, after = self.assert_incomplete(FAKE_QUEUE_NO_AUTHORITY="1")
        self.assertEqual(after[self.marker], before)
        self.assertIn(self.command, after)
        self.assertFalse(self.counter.exists())


if __name__ == "__main__":
    unittest.main()
