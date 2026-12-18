# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Windows live harness writes only into a bucket no other machine reads, read on any host.

A clone VM (angelo-win-aids-astra-a-c1, 2026-11-27) keeps its parent's bucket in its ``angelo-bucket`` metadata. First
the driver assumed ``gs://<project>-<vm>``, which did not exist for it; then it followed the metadata into the PARENT's
bucket (final-head review of b62dfc4c7b7, SHOULD-2), where its redo deletes ``result/``, ``live/`` and the pending
``input/send-*``, replaces ``tools/``, and queues commands any machine polling that bucket runs. The run uses the
machine's own ``<project>-<vm>`` bucket, kept private, and refuses one another machine reads. The review of
ae43d0016b2 found the restore of the old bucket unsafe: an interrupt ran the restore and the script carried on to start
the machine on the parent's bucket (MUST-1), and a clone put back on its parent's bucket publishes its own tree there
at its next boot (SHOULD-1). A machine is moved back only when it is TERMINATED and no other machine reads its old
bucket, and a run holds the machine's lock (metadata ``angelo-lock`` and ``<bucket>/LOCK-<slug>``) until it is off.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import base64  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from gcp_windows_fake_storage import install_fake_modules  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
DRIVER = ROOT / "scripts/angelo/gcp_windows_mcp_live.sh"
READERS = ROOT / "scripts/angelo/gcp_bucket_readers.py"
sys.path.insert(0, str(READERS.parent))
import gcp_bucket_readers  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from host_test_policy import environment_skip, required_skip  # noqa: E402
from gcp_windows_fake_storage import objects, seed  # noqa: E402

P, Z, VM, PARENT = "proj", "us-central1-f", "win-a-c1", "win-a"
ZONE_URL = f"https://www.googleapis.com/compute/v1/projects/{P}/zones/"


def instance(name, status="TERMINATED", bucket=None, zone=Z):
    items = [{"key": "windows-startup-script-ps1", "value": "Write-Host"}]
    if bucket is not None:
        items.append({"key": "angelo-bucket", "value": bucket})
    return {"name": name, "status": status, "zone": ZONE_URL + zone, "metadata": {"items": items}}


class ReadersTests(unittest.TestCase):
    def test_every_other_machine_reading_the_bucket_is_named_whatever_its_state(self):
        machines = [instance(VM, bucket=f"{P}-{PARENT}"), instance(PARENT, "RUNNING", bucket=f"{P}-{PARENT}"),
                    instance("win-a-c2", bucket=f"{P}-{PARENT}"), instance("other", bucket=f"{P}-other")]
        self.assertEqual(gcp_bucket_readers.other_readers(machines, P, Z, VM, f"{P}-{PARENT}"),
                         ["win-a (RUNNING)", "win-a-c2 (TERMINATED)"])   # Off is still a reader: it boots from it.
        self.assertEqual(gcp_bucket_readers.other_readers(machines, P, Z, VM, f"{P}-{VM}"), [])

    def test_a_machine_without_bucket_metadata_reads_the_vm_tools_default(self):
        machines = [instance(VM), instance(PARENT)]
        self.assertEqual(gcp_bucket_readers.other_readers(machines, P, Z, VM, f"{P}-{PARENT}"), ["win-a (TERMINATED)"])
        self.assertEqual(gcp_bucket_readers.other_readers(machines, P, Z, VM, f"{P}-{VM}"), [])
        empty = [{"name": "bare", "status": "RUNNING"}]   # No metadata at all.
        self.assertEqual(gcp_bucket_readers.other_readers(empty, P, Z, VM, f"{P}-bare"), ["bare (RUNNING)"])

    def test_the_same_name_in_another_zone_is_another_machine(self):
        """NIT-2 (review of ae43d0016b2): every instance named VM was skipped, whatever its zone."""
        twin = instance(VM, "RUNNING", zone="europe-west1-b")
        self.assertEqual(gcp_bucket_readers.other_readers([instance(VM), twin], P, Z, VM, f"{P}-{VM}"),
                         [f"{VM} (RUNNING)"])

    def test_the_command_line_reads_gclouds_json(self):
        out = subprocess.run([sys.executable, "-I", str(READERS), P, Z, VM, f"{P}-{PARENT}"], capture_output=True,
                             text=True, input=json.dumps([instance(PARENT, "RUNNING", bucket=f"{P}-{PARENT}")]))
        self.assertEqual((out.returncode, out.stdout), (0, "win-a (RUNNING)\n"))
        bad = subprocess.run([sys.executable, "-I", str(READERS), P, Z, VM, "b"], capture_output=True, text=True,
                             input="")
        self.assertNotEqual(bad.returncode, 0)   # No listing is never "nobody reads it".


class LiveGuestUploadTests(unittest.TestCase):
    def test_powershell_reads_only_created_generations_for_the_two_exact_urls(self):
        shell = shutil.which("pwsh") or shutil.which("powershell.exe")
        if not shell:
            self.skipTest(required_skip("needs PowerShell to exercise the actual MCP upload receipt parser"))
        fixture = r"""
$ErrorActionPreference = 'Stop'
$tokens = $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:ANGELO_TEST_MCP_GUEST, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }
$helper = $ast.Find({ param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -ceq 'New-ResultCreatedPattern'
}, $false)
if (-not $helper) { throw 'MCP upload parser is missing' }
. ([scriptblock]::Create($helper.Extent.Text))
foreach ($url in @('gs://fixture.bucket/mcpwin/run/steps.log', 'gs://fixture.bucket/mcpwin/run/suites/runner/summary.json')) {
    $pattern = New-ResultCreatedPattern $url
    $ref = $url + '#12345'
    if (('Created: ' + $ref) -cnotmatch $pattern -or $Matches[1] -cne $ref) { throw 'exact creation was rejected' }
    foreach ($line in @(('Created: ' + $url), ('Created: ' + $url + '#012345'),
                         ('Created: ' + $ref + ' extra'), ('Created: ' + $ref.Replace('fixture.bucket', 'fixtureXbucket')))) {
        if ($line -cmatch $pattern) { throw ('invalid creation was accepted: ' + $line) }
    }
}
"""
        done = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", fixture], text=True,
                              capture_output=True, timeout=30,
                              env={**os.environ, "ANGELO_TEST_MCP_GUEST": str(DRIVER.with_name("windows_mcp_live.ps1"))})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


WORKSTATION_HELPERS = (
    "gcp_windows_validate.sh", "gcp_windows_source.sh", "gcp_vm_lock.sh", "gcp_vm_bucket.sh",
    "gcp_windows_wait.sh", "gcp_windows_provision.sh", "gcp_windows_mcp_live.sh",
    "gcp_metadata_restore.py", "windows_cloud_bootstrap.ps1", "windows_command_queue.ps1", "windows_queue_loader.ps1",
    "windows_mcp_live.ps1", "windows_mcp_hidden.ps1", "gcp_windows_ordinary_proof.sh",
)
SUITE_SELECTION = "test_blender_external_mcp test_blender_bake_auto_smooth"


@unittest.skipIf(os.name == "nt" or not shutil.which("bash") or not shutil.which("git"),
                 environment_skip("the workstation launcher needs Bash and Git"))
class DriverRunTests(unittest.TestCase):
    """Run the real driver and lifecycle with fake cloud and a simulated guest, bypassing archive packaging."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.repo = self.tmp / "repo"
        tools = self.repo / "scripts/angelo"
        tools.mkdir(parents=True)
        for name in WORKSTATION_HELPERS:
            shutil.copy(DRIVER.parent / name, tools)
        with (tools / "gcp_windows_source.sh").open("a") as source:
            source.write("\nneed_real_files() { :; }\nsend_source() { :; }\n")
        (tools / "install_rule.py").write_text("import sys\nsys.stdin.read()\n")
        cmake = self.repo / "source/creator/CMakeLists.txt"
        cmake.parent.mkdir(parents=True)
        cmake.write_text("# fixture install configuration\n")
        self.driver = tools / DRIVER.name
        self.state = self.tmp / "instances" / P / Z / VM
        self.state.mkdir(parents=True)
        self.meta_file = self.state / "metadata.json"
        (self.state / "instance-id").write_text("3456")
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        fixtures = Path(__file__).resolve().parent
        install_fake_modules(bin_dir)
        shutil.copy(fixtures / "gcp_windows_fake_cloud.py", bin_dir / "gcloud")
        (bin_dir / "gcloud").chmod(0o755)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(self.repo)]
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "fixture"]):
            subprocess.run(git + args, check=True, capture_output=True)
        self.msi = self.tmp / "app.msi"
        self.msi.write_bytes(b"msi")
        self.calls = self.tmp / "calls"
        self.env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "TMPDIR": str(self.tmp),
                    "FAKE_CALLS": str(self.calls), "FAKE_CONFIRMED": str(self.tmp / "confirmed"),
                    "VM": VM, "MSI": str(self.msi), "BASE": "HEAD", "ONLY": "", "SUITES": "",
                    "ANGELO_GCP_PROJECT": P, "ANGELO_GCP_ZONE": Z, "ANGELO_GCP_NAME": VM, "OUT": str(self.tmp / "out"),
                    "ANGELO_GCP_DRY_RUN": "0", "ANGELO_MIN_FREE_GB": "0", "ANGELO_LOCK_SLUG": "lane-x"}
        for name in ("ANGELO_GCP_BUCKET", "ANGELO_GCP_OWNERSHIP_RECEIPT", "ANGELO_GCP_EXPECTED_SOURCE",
                     "ANGELO_MCP_GUEST_SCRIPT", "ANGELO_TEST_CODEX_ACCOUNT", "ANGELO_TEST_CLAUDE_ACCOUNT",
                     "BASH_ENV", "BASHOPTS", "PS1", "SHELLOPTS"):
            self.env.pop(name, None)

    def run_driver(self, metadata=None, others=(), interrupt=None, shell=None, **extra):
        self.meta_file.write_text(json.dumps(metadata or {}))
        self.calls.write_text("")
        env = {**self.env, "FAKE_SHARERS": json.dumps(others), **extra}
        if shell is None:
            shell = (shutil.which("zsh") or "bash",)
        command = [*shell, str(self.driver)]
        if interrupt is None:
            done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)
            return done.returncode, done.stdout + done.stderr, self.calls.read_text()
        return self.interrupt_driver(command, env, interrupt)

    def case_insensitive_startup(self, commands=""):
        startup = self.tmp / "bash-startup"
        startup.write_text("shopt -s nocasematch\n" + commands)
        return str(startup)

    @staticmethod
    def signal_driver_group(proc, sent):
        # Popen owns the wait. An unreaped leader keeps its PID from being reused between the checks and killpg.
        if proc.returncode is not None:
            return False
        try:
            if os.getpgid(proc.pid) != proc.pid or os.getsid(proc.pid) != proc.pid:
                return False
            os.killpg(proc.pid, sent)
        except ProcessLookupError:
            return False
        return True

    def interrupt_driver(self, command, env, interrupt):
        shasum = shutil.which("shasum", path=env["PATH"])
        self.assertIsNotNone(shasum, "the workstation launcher needs shasum")
        with tempfile.TemporaryDirectory(dir=self.tmp) as folder:
            gate = Path(folder)
            shim = gate / "shasum"
            shim.write_text('''#!/usr/bin/env python3
import os
import signal
import sys
import time
from pathlib import Path

gate = Path(__file__).parent
signal.signal(signal.SIGINT, signal.SIG_DFL)
(gate / "hash-ready").touch()
deadline = time.monotonic() + 30
while not (gate / "hash-release").exists():
    if time.monotonic() >= deadline:
        sys.exit("timed out waiting to release fixture shasum")
    time.sleep(0.01)
os.execv(os.environ["FAKE_REAL_SHASUM"], ["shasum", *sys.argv[1:]])
''')
            shim.chmod(0o755)
            env = {**env, "PATH": f"{gate}{os.pathsep}{env['PATH']}", "FAKE_REAL_SHASUM": os.path.abspath(shasum)}
            with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, start_new_session=True) as proc:
                ready = gate / "hash-ready"
                deadline = time.monotonic() + 30
                try:
                    while not ready.exists():
                        exited = os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                        if exited is not None or time.monotonic() >= deadline:
                            self.fail(f"Launcher stopped or timed out before the hash gate:\n{self.calls.read_text()}")
                        time.sleep(0.01)
                    # Foreground Ctrl-C reaches the shell and its active hash pipeline.
                    self.assertTrue(self.signal_driver_group(proc, interrupt), "lost the original launcher group")
                    (gate / "hash-release").touch()
                    out, _ = proc.communicate(timeout=30)
                finally:
                    if proc.returncode is None:
                        self.signal_driver_group(proc, signal.SIGKILL)
                return proc.returncode, out, self.calls.read_text()

    def metadata(self):
        return json.loads(self.meta_file.read_text())

    def test_a_clone_uses_its_own_bucket_when_its_parent_still_reads_the_old_one(self):
        parent, target = f"{P}-{PARENT}", f"{P}-{VM}"
        code, out, calls = self.run_driver({"angelo-bucket": parent}, [instance(PARENT, bucket=parent)])
        self.assertEqual(code, 0, out)
        old_bucket_calls = [line for line in calls.splitlines() if f"gs://{parent}/" in line]
        self.assertTrue(old_bucket_calls)
        self.assertTrue(all("angelo-windows-" in line or "LOCK-*" in line for line in old_bucket_calls), old_bucket_calls)
        self.assertLess(calls.index(f"--metadata=angelo-bucket={target}"), calls.index("instances start"))
        self.assertEqual(self.metadata(), {"angelo-bucket": target})
        self.assertIn(f"keeps reading gs://{target}", out)
        self.assertFalse(any("angelo-windows-" in url for url in objects(self.tmp)))

    def test_an_unused_old_bucket_and_original_metadata_are_restored(self):
        original = {"angelo-bucket": f"{P}-old", "angelo-bench-mode": "dry",
                    "angelo-bench-stock-url": "https://x/a,b.zip", "angelo-stages": "none", "angelo-hold-minutes": "40"}
        code, out, calls = self.run_driver(original)
        self.assertEqual(code, 0, out)
        self.assertIn("--keys=angelo-bench-mode,angelo-bench-stock-url", calls)
        self.assertEqual(self.metadata(), original)

    def test_command_failure_can_still_confirm_shutdown_and_restoration(self):
        original = {"angelo-bucket": f"{P}-old", "angelo-stages": "none"}
        cases = {"FAKE_MCP_EXIT": ("fetch-failed", "7", "missing"), "FAKE_MCP_NOT_RUN": ("1",),
                 "FAKE_MCP_NO_RESULT": ("1",), "FAKE_MCP_WRONG_SCOPE": ("a" * 32,),
                 "FAKE_MCP_LOG_MISSING": ("1",), "FAKE_MCP_STEPS_MISSING": ("1",), "FAKE_MCP_BAD_DIGEST": ("1",)}
        for key, values in cases.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    code, out, calls = self.run_driver(original, **{key: value})
                    self.assertEqual(code, 1, out)
                    self.assertIn("Cleanup verified", out)
                    self.assertNotIn("DONE: every step passed", out)
                    self.assertEqual(self.metadata(), original)
                    self.assertEqual((self.state / "status").read_text(), "TERMINATED")
                    self.assertFalse(any("angelo-windows-" in url for url in objects(self.tmp)))

    def test_an_exact_generation_with_two_newlines_after_zero_still_fails(self):
        original = {"angelo-bucket": f"{P}-old", "angelo-stages": "none"}
        code, out, calls = self.run_driver(original, FAKE_MCP_RAW_EXIT="0\n\n")
        self.assertEqual(code, 1, out)
        self.assertEqual((self.tmp / "out/command.exit").read_bytes(), b"0\n\n")
        self.assertRegex(calls, r"storage cat gs://[^\n]+\.log\.exit#[1-9][0-9]*\n")
        self.assertIn("STOP: queue command failed", out)
        self.assertIn("Cleanup verified", out)
        self.assertNotIn("DONE: every step passed", out)
        self.assertEqual(self.metadata(), original)

    def test_collected_mcp_suites_pass_only_with_the_exact_primary_witness(self):
        requested = SUITE_SELECTION
        code, said, calls = self.run_driver(SUITES=requested)
        self.assertEqual(code, 0, said)
        output = self.tmp / "out"
        summary, = (output / "mcpwin").glob("*/suites/angelo-native-suites-*/summary.json")
        raw = summary.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        self.assertIn(b"\r\n", raw)
        self.assertIn(digest, said)
        summary_data = json.loads(raw)
        self.assertEqual(summary_data["includes"], requested.split())
        self.assertTrue(summary_data["success"])
        queued = (self.state / "queued-guest.ps1").read_text()
        self.assertIn(f'[string]$Suites = "{requested}"', queued)
        self.assertIn(f'[string]$SourceCommit = "{summary_data["source_revision"]}"', queued)
        self.assertLess(calls.index("storage rsync"), calls.index("remove-metadata", calls.index("storage rsync")))
        self.assertEqual((output / "command.exit").read_bytes(), b"0\r\n")
        steps = summary.parents[2] / "steps.log"
        rows = objects(self.tmp)
        refs = (output / "evidence.generations").read_text().splitlines()
        self.assertEqual(len(refs), 4, refs)
        for ref, local in zip(refs, (output / "command.exit", output / "command.log", steps, summary)):
            url, generation = ref.split("#")
            self.assertEqual(generation, rows[url]["generation"])
            self.assertEqual(local.read_bytes(), base64.b64decode(rows[url]["body"]))
            self.assertLess(calls.index(f"storage objects describe {url} "), calls.index(f"storage cat {ref}\n"))
        self.assertEqual((steps.parent / "install.log").read_bytes(), b"simulated installation\r\n")

    def test_exit_zero_and_a_valid_steps_seal_cannot_pass_invalid_suite_evidence(self):
        failures = {"missing-summary": "exact primary runner summary", "modified": "collected summary digest differs",
                    "missing-suite": "exact requested suite names", "skipped": "requested suites skipped",
                    "source": "runner source revision differs", "binary": "runner executable", "interrupted": "must pass",
                    "runner-exit": "runner exit did not pass"}
        for witness, reason in failures.items():
            with self.subTest(witness=witness):
                code, said, calls = self.run_driver(SUITES=SUITE_SELECTION, FAKE_MCP_SUITE_WITNESS=witness)
                self.assertEqual(code, 1, said)
                self.assertIn(reason, said)
                self.assertEqual("storage rsync" in calls, witness != "missing-summary")
                self.assertIn("Cleanup verified", said)
                self.assertNotIn("DONE: every step passed", said)

    def test_same_byte_replacements_and_short_reads_cannot_pass_collection(self):
        cases = (
            ("FAKE_MCP_REPLACE_ON_READ", "exit", "queue command exit changed"),
            ("FAKE_MCP_REPLACE_ON_READ", "log", "queue command log changed"),
            ("FAKE_MCP_REPLACE_ON_READ", "summary", "runner summary changed"),
            ("FAKE_MCP_REPLACE_DURING_RSYNC", "exit", "queue or step evidence changed"),
            ("FAKE_MCP_REPLACE_DURING_RSYNC", "steps", "steps.log changed"),
            ("FAKE_MCP_SHORT_READ", "exit", "queue command exit changed"),
            ("FAKE_MCP_SHORT_READ", "summary", "runner summary changed"),
        )
        for fault, target, reason in cases:
            with self.subTest(fault=fault, target=target):
                code, said, calls = self.run_driver(SUITES=SUITE_SELECTION, **{fault: target})
                self.assertEqual(code, 1, said)
                self.assertIn(reason, said)
                self.assertIn("Cleanup verified", said)
                self.assertNotIn("DONE: every step passed", said)
                self.assertRegex(calls, r"storage cat gs://[^\n]+#[1-9][0-9]*")

    def test_live_objects_do_not_substitute_for_stale_or_absent_guest_upload_references(self):
        for fault in ("FAKE_MCP_STALE_UPLOAD", "FAKE_MCP_NO_UPLOAD_REF"):
            for target, reason in (("steps", "steps.log generation differs"),
                                   ("summary", "runner summary generation differs" if fault == "FAKE_MCP_STALE_UPLOAD"
                                    else "exact primary runner summary")):
                with self.subTest(fault=fault, target=target):
                    code, said, calls = self.run_driver(SUITES=SUITE_SELECTION, **{fault: target})
                    self.assertEqual(code, 1, said)
                    self.assertIn(reason, said)
                    self.assertIn("Cleanup verified", said)
                    self.assertNotIn("storage rsync", calls)
                    self.assertNotRegex(calls, r"storage cat gs://[^\n]+/mcpwin/")

    def test_nonzero_no_suite_exit_is_preserved_for_ordinary_and_hidden_proofs(self):
        startup = self.case_insensitive_startup('PS1="$FAKE_LEGACY_PROMPT"\n')
        ordinary, hidden = "windows_mcp_live.ps1", "windows_mcp_hidden.ps1"
        for script, legacy, only in ((ordinary, hidden, ""), (hidden, ordinary, "unbilled")):
            with self.subTest(script=script):
                code, said, _ = self.run_driver(ANGELO_MCP_GUEST_SCRIPT=script, ONLY=only, FAKE_MCP_EXIT="17",
                                               BASH_ENV=startup, FAKE_LEGACY_PROMPT=legacy)
                self.assertEqual(code, 1, said)
                queued = (self.state / "queued-guest.ps1").read_text()
                self.assertEqual("function Test-ProofReport" in queued, script == hidden, said)
                self.assertEqual((self.tmp / "out/command.exit").read_bytes(), b"17\r\n")
                self.assertIn("queue command failed", said)
                self.assertIn("Cleanup verified", said)
                self.assertNotIn("DONE: every step passed", said)

    def test_native_failure_keeps_the_runner_summary_and_queue_exit(self):
        code, said, _ = self.run_driver(SUITES=SUITE_SELECTION, FAKE_MCP_SUITE_WITNESS="native-fail", FAKE_MCP_EXIT="2")
        self.assertEqual(code, 1, said)
        output = self.tmp / "out"
        self.assertEqual((output / "command.exit").read_bytes(), b"2\r\n")
        self.assertIn(b'FAIL native_suites: {"exit": 7,', (output / "command.log").read_bytes())
        summary, = (output / "mcpwin").glob("*/suites/*/summary.json")
        self.assertFalse(json.loads(summary.read_bytes())["success"])
        self.assertIn("Cleanup verified", said)
        self.assertNotIn("DONE: every step passed", said)

    def test_hidden_proof_rejects_suite_selection_without_any_cloud_calls(self):
        code, said, calls = self.run_driver(SUITES="test_blender_external_mcp", ANGELO_GCP_PROJECT="",
                                           ANGELO_MCP_GUEST_SCRIPT="windows_mcp_hidden.ps1")
        self.assertEqual(code, 2, said)
        self.assertIn("hidden MCP proof does not run native suites", said)
        self.assertEqual(calls, "")

    def test_guest_selector_rejects_alternate_spellings_before_cloud_setup(self):
        startup = self.case_insensitive_startup("PS1=windows_mcp_live.ps1\n")
        for script in ("./windows_mcp_hidden.ps1", "WINDOWS_MCP_HIDDEN.PS1", "Windows_MCP_Live.ps1",
                       "windows_mcp_live.ps1 "):
            with self.subTest(script=script):
                code, said, calls = self.run_driver(ANGELO_MCP_GUEST_SCRIPT=script, BASH_ENV=startup,
                                                   ANGELO_GCP_PROJECT="")
                self.assertEqual(code, 2, said)
                self.assertIn(f"Unknown live MCP script: {script}", said)
                self.assertEqual(calls, "")

    def test_bash_startup_checks_exact_legacy_tokens_and_leaves_other_prompts_alone(self):
        startup = self.case_insensitive_startup('PS1="$FAKE_LEGACY_PROMPT"\n')
        for prompt, expected in (("windows_mcp_live.ps1", 2), ("windows_mcp_hidden.ps1", 2),
                                 ("WINDOWS_MCP_HIDDEN.PS1", 1), ("%n windows_mcp_hidden.ps1 %# ", 1)):
            with self.subTest(prompt=prompt):
                code, said, calls = self.run_driver(shell=("bash",), ANGELO_MCP_GUEST_SCRIPT="",
                                                   BASH_ENV=startup, FAKE_LEGACY_PROMPT=prompt, ANGELO_GCP_PROJECT="")
                self.assertEqual(code, expected, said)
                self.assertIn(f"set ANGELO_MCP_GUEST_SCRIPT={prompt} instead" if expected == 2
                              else "set ANGELO_GCP_PROJECT", said)
                self.assertEqual(calls, "")

    @unittest.skipUnless(Path("/bin/zsh").is_file(), environment_skip("direct workstation launch needs /bin/zsh"))
    def test_direct_launch_checks_legacy_ps1_before_bash_can_discard_it(self):
        for script in ("windows_mcp_live.ps1", "windows_mcp_hidden.ps1"):
            with self.subTest(script=script):
                code, said, calls = self.run_driver(shell=(), PS1=script, ANGELO_GCP_PROJECT="")
                self.assertEqual(code, 2, said)
                self.assertIn(f"set ANGELO_MCP_GUEST_SCRIPT={script} instead", said)
                self.assertEqual(calls, "")

    def test_hidden_smoke_keeps_its_unbilled_proof_without_selected_suites(self):
        code, said, _ = self.run_driver(ONLY="unbilled", ANGELO_MCP_GUEST_SCRIPT="windows_mcp_hidden.ps1")
        self.assertEqual(code, 0, said)
        queued = (self.state / "queued-guest.ps1").read_text()
        self.assertIn("function Test-ProofReport", queued)
        self.assertIn('[string]$Only = "unbilled"', queued)
        steps, = (self.tmp / "out/mcpwin").glob("*/steps.log")
        self.assertIn(b"PASS hidden_proof_unbilled:", steps.read_bytes())
        self.assertFalse((steps.parent / "suites").exists())

    def launcher(self, *args, shell_code=None, **extra):
        launcher = str(self.driver.with_name("gcp_windows_validate.sh"))
        command = ["bash", launcher, *args]
        if shell_code is not None:
            command = ["bash", "-c", 'source "$1"; ' + shell_code, "fixture", launcher]
        env = {**self.env, "ANGELO_VM_LOCK_SLUG": "lane-x", "ANGELO_GCP_POLL_SECONDS": "0", **extra}
        return subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)

    def preboot(self, **extra):
        ran = self.launcher(shell_code='EXTRA_META=",angelo-bench-mode=prep"; redo redo', **extra)
        self.assertEqual(ran.returncode, 0, (ran.stdout, ran.stderr))
        ready = self.launcher("wait-preboot", **extra)
        self.assertEqual(ready.returncode, 0, (ready.stdout, ready.stderr))
        return next(line.removeprefix("PREBOOT REQUEST: ") for line in ready.stdout.splitlines()
                    if line.startswith("PREBOOT REQUEST: "))

    def test_delayed_legacy_delivery_cannot_adopt_same_slug_and_same_commit_successor(self):
        old = self.preboot()
        (self.state / "status").write_text("TERMINATED")
        new = self.preboot()
        self.assertNotEqual(old, new)
        self.assertEqual(old.split("|")[7:], new.split("|")[7:], "same full commit and lock")
        self.calls.write_text("")
        for args in ((), (old,)):
            ran = self.launcher("bench", "deliver", str(self.msi), *args)
            self.assertEqual(ran.returncode, 3, ran.stderr)
        self.assertNotIn("/bench/candidate/", self.calls.read_text())
        self.assertNotIn("angelo-bench-candidate-msi=", self.calls.read_text())

    def test_delivery_rechecks_after_upload_and_can_retry_the_same_ready_request(self):
        request = self.preboot()
        ready = self.state / "preboot-ready"
        ran = self.launcher("bench", "deliver", str(self.msi), request, FAKE_DROP_PREBOOT_ON_UPLOAD=str(ready))
        self.assertEqual(ran.returncode, 3, ran.stderr)
        self.assertEqual((self.tmp / "uploaded-candidate").read_bytes(), self.msi.read_bytes())
        self.assertFalse(self.metadata().get("angelo-bench-candidate-msi"))
        ready.touch()
        ran = self.launcher("bench", "deliver", str(self.msi), request)
        self.assertEqual(ran.returncode, 0, (ran.stdout, ran.stderr))
        self.assertIn("confirmed powered off", ran.stdout)

    def test_receipt_caller_requires_current_full_readiness_without_legacy_token(self):
        receipt = self.tmp / "ownership.json"
        env = {"ANGELO_GCP_OWNERSHIP_RECEIPT": str(receipt), "ANGELO_VM_LOCK_SLUG": "cut220-fixture"}
        self.preboot(**env)
        record = self.state / "preboot-record"
        correct = record.read_bytes()
        nonce, commit = correct.decode().strip().split("|")[1:]
        for stale in (f"ready-v1|1-2-{'a' * 32}|{commit}\n", f"ready-v1|{nonce}|{commit[:12]}\n"):
            record.write_bytes(stale.encode())
            ran = self.launcher("bench", "deliver", str(self.msi), **env)
            self.assertEqual(ran.returncode, 3, ran.stderr)
            self.assertIn("readiness does not match", ran.stderr)
        self.assertFalse((self.tmp / "uploaded-candidate").exists())
        record.write_bytes(correct)
        ran = self.launcher("bench", "deliver", str(self.msi), **env)
        self.assertEqual(ran.returncode, 0, (ran.stdout, ran.stderr))

    def test_an_interrupt_ends_the_run_without_starting_the_machine(self):
        parent, target = f"{P}-{PARENT}", f"{P}-{VM}"
        ownership_urls = (f"gs://{parent}/angelo-windows-operation", f"gs://{target}/angelo-windows-operation",
                          f"gs://{target}/angelo-windows-lease", f"gs://{target}/LOCK-lane-x")
        for sent, expected in ((signal.SIGINT, 130), (signal.SIGTERM, 143)):
            with self.subTest(signal=sent.name):
                code, out, calls = self.run_driver({"angelo-bucket": parent}, [instance(PARENT, "RUNNING", parent)],
                                                   interrupt=sent)
                self.assertEqual(code, expected, out)
                self.assertNotIn("instances start", calls)
                self.assertEqual(self.metadata(), {"angelo-bucket": target})
                rows = objects(self.tmp)
                for url in ownership_urls:
                    self.assertIn(f"storage cp --quiet --if-generation-match=0 - {url}\n", calls)
                    self.assertNotIn(url, rows)

    def test_a_held_machine_or_public_bucket_refuses_before_metadata_writes(self):
        lock = "other-lane 1 host"
        for metadata, privacy in (({"angelo-lock": lock}, "True\tenforced"), ({}, "False\tinherited")):
            with self.subTest(privacy=privacy):
                code, out, calls = self.run_driver(metadata, FAKE_BUCKET_PRIVACY=privacy)
                self.assertNotEqual(code, 0, out)
                self.assertNotIn("add-metadata", calls)
                self.assertNotIn("storage cp", calls)
                self.assertEqual(self.metadata(), metadata)

    def test_a_live_guard_or_unreadable_marker_list_prevents_dispatch(self):
        guard = f"gs://{P}-{VM}/angelo-windows-operation"
        for env in ({'FAKE_MARKER_LIST_FAIL': '1'}, {}):
            if not env:
                seed(self.tmp, guard, "other requester\n")
            code, out, calls = self.run_driver(**env)
            self.assertNotEqual(code, 0, out)
            self.assertNotIn("add-metadata", calls)
            self.assertNotIn("instances start", calls)

    def test_a_bucket_another_machine_reads_is_refused_before_metadata_writes(self):
        code, out, calls = self.run_driver(others=[instance("intruder", "RUNNING", f"{P}-{VM}")])
        self.assertNotEqual(code, 0, out)
        self.assertIn("intruder (RUNNING)", out)
        self.assertNotIn("add-metadata", calls)
        self.assertNotIn("instances start", calls)


if __name__ == "__main__":
    unittest.main()
