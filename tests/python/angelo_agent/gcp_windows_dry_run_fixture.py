# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared fake-cloud launcher fixture for the Windows workstation tests."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from gcp_windows_fake_storage import install_fake_modules  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from gcp_windows_fake_storage import seed

SCRIPTS = HERE.parents[2] / "scripts/angelo"
FILES = ("gcp_windows_validate.sh", "gcp_windows_source.sh", "shipped_sources.py", "gcp_vm_lock.sh", "gcp_vm_bucket.sh",
         "gcp_windows_wait.sh", "gcp_windows_provision.sh", "gcp_windows_bench_inputs.sh",
         "gcp_windows_ordinary_proof.sh",
         "gcp_windows_signing_hold.sh", "gcp_windows_signing_objects.sh", "gcp_windows_signing_close.sh",
         "gcp_windows_signing_boot.sh", "gcp_windows_signing_policy.py",
         "gcp_windows_signing_transfer.py", "gcp_windows_signing_request.py", "gcp_windows_signing_witness.py",
         "gcp_windows_signing_wrapper.ps1",
         "gcp_windows_signing_queue.ps1", "gcp_windows_signing_release.ps1", "gcp_windows_signing_release.sh",
         "windows_cloud_bootstrap.ps1", "windows_queue_loader.ps1", "windows_command_queue.ps1",
         "windows_bootstrap_stages.ps1", "windows_session_start.ps1", "windows_native_call.ps1")
WRITES = ("storage cp", "storage rm", "storage rsync", "add-metadata", "remove-metadata", "instances start",
          "instances reset", "instances stop", "set-scheduling", "instances create", "instances delete")


class DryRunFixture(unittest.TestCase):
    def setUp(self):
        # The signing tools refuse group-writable directories. Model an operator workstation (umask 022) instead of
        # inheriting the runner's umask (Ubuntu users default to 002).
        self.addCleanup(os.umask, os.umask(0o022))
        temp = tempfile.TemporaryDirectory(prefix="angelo-gcp-dry-")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name) / "repo"   # A throwaway repository holding a copy of the script, never the tree under test.
        missing = [name for name in FILES if not (SCRIPTS / name).is_file()]
        self.assertFalse(missing, f"Missing launcher fixture files under {SCRIPTS}: {', '.join(missing)}")
        scripts = self.work / "scripts/angelo"
        scripts.mkdir(parents=True)
        for name in FILES:
            shutil.copy(SCRIPTS / name, scripts / name)
        self.bin_dir = Path(temp.name) / "bin"
        self.bin_dir.mkdir()
        install_fake_modules(self.bin_dir)
        shutil.copy(HERE / "gcp_windows_fake_cloud.py", self.bin_dir / "gcloud")
        (self.bin_dir / "gcloud").chmod(0o755)
        curl = self.bin_dir / "curl"
        curl.write_text("#!/usr/bin/env python3\nfrom gcp_windows_fake_iam import run_analysis_http\nrun_analysis_http()\n")
        curl.chmod(0o755)
        self.confirmed = Path(temp.name) / "confirmed"   # The machine's input/confirmed-commit, when it has one.
        self.calls = Path(temp.name) / "calls"
        self.calls.write_text("")
        git = ["git", "-C", str(self.work), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "fixture"]):
            subprocess.run(git + args, check=True, capture_output=True)
        self.head = subprocess.run(git + ["rev-parse", "--short=11", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.env = dict(os.environ, PATH="%s:%s" % (self.bin_dir, os.environ["PATH"]), FAKE_CALLS=str(self.calls), FAKE_CONFIRMED=str(self.confirmed),
                        ANGELO_GCP_PROJECT="proj", ANGELO_GCP_ZONE="us-central1-a", ANGELO_GCP_NAME="vm",
                        ANGELO_GCP_DRY_RUN="1", ANGELO_VM_LOCK_SLUG="test", ANGELO_GCP_OUT=str(Path(temp.name) / "out"))

    def command(self, *args, shell="bash"):
        return [shell, str(self.work / "scripts/angelo/gcp_windows_validate.sh"), *args]

    def run_script(self, *args, cwd=None, shell="bash", **env):
        return subprocess.run(self.command(*args, shell=shell), capture_output=True, text=True,
                              env={**self.env, **env}, cwd=cwd or self.work, timeout=60)

    def writes(self):
        return [line for line in self.calls.read_text().splitlines() if any(word in line for word in WRITES)]

    def prepare_bench(self, *, signing=False):
        # Keep the real launcher, lock, metadata, upload and preboot paths. This fixture only replaces packaging.
        scripts = self.work / "scripts/angelo"
        if signing:
            for name in ("source_tree.py", "source_extract.py", "source_send.py", "shipped_sources.py",
                         "windows_source_send.ps1"):
                shutil.copy(SCRIPTS / name, scripts / name)
        with (scripts / "gcp_windows_source.sh").open("a") as source:
            source.write('\nneed_real_files() { :; }\n')
            if signing:
                source.write('''
pack_lfs() {
  : > "$1/angelo-lfs-real.txt"
  tar -czf "$1/angelo-lfs.tar.gz" -T "$1/angelo-lfs-real.txt"
}
''')
            else:
                source.write('''
send_source() {
  printf '%s\\n' "$4" > "$1/send.json"
  g storage cp "$1/send.json" "gs://$BUCKET/input/send-$2/send.json"
}
''')
        bundle = self.work / "tests/python/angelo_agent/final_runs_mcp.py"
        bundle.parent.mkdir(parents=True)
        bundle.write_text('from pathlib import Path\nimport sys\nPath(sys.argv[-1]).write_text(sys.argv[3])\n')
        git = ["git", "-C", str(self.work), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(git + ["add", "-A"], check=True, capture_output=True)
        subprocess.run(git + ["commit", "-qm", "bench fixture"], check=True, capture_output=True)
        self.commit = subprocess.check_output(git + ["rev-parse", "HEAD"], text=True).strip()
        self.env.update(ANGELO_GCP_DRY_RUN="0", ANGELO_BENCH_CLAUDE_VERSION="fixture", ANGELO_BENCH_CODEX_VERSION="fixture",
                        ANGELO_TEST_CODEX_ACCOUNT="fixture-account", ANGELO_BENCH_CANDIDATE_WAIT_MINUTES="5",
                        TMPDIR=str(self.calls.parent))
        self.metadata = self.calls.parent / "metadata.json"
        self.status = self.calls.parent / "status"
        self.runtime = self.calls.parent / "uploaded-runtime"

    def request(self, attempt):
        receipt = self.calls.parent / f"{attempt} ownership.json"
        return {"ANGELO_VM_LOCK_SLUG": f"cut220-{attempt}", "ANGELO_GCP_OWNERSHIP_RECEIPT": str(receipt),
                "ANGELO_BENCH_MCP_RUNTIME": attempt}, receipt

    def bench(self, attempt, **env):
        request, receipt = self.request(attempt)
        return self.run_script("bench", "prepdry", **{**request, **env}), receipt

    def shared_writes(self):
        return [line for line in self.writes() if "/angelo-windows-operation" not in line]


class SigningHoldFixture(DryRunFixture):
    """Studio builder lifecycle with the offline Windows launcher fixture."""

    def prepare_signing(self, *, interface3=False):
        self.prepare_bench(signing=True)
        self.env.update(FAKE_SIGNING="1", ANGELO_GCP_POLL_SECONDS="0", ANGELO_GCP_EXPECTED_SOURCE=self.commit)
        self.env.pop("ANGELO_GCP_BUILDER_ACCOUNT", None)
        self.env.pop("ANGELO_GCP_SIGNING_ACCEPTED_WRITERS", None)
        run = self.calls.parent.resolve() / "installer-attempt"
        attempt = run
        if interface3:
            generation, signing, payload = ("a" * 32, "b" * 32, "c" * 32)
            attempt = run / "sign220" / f"msi-{signing}"
            self.env.update(CUT220_SIGN_RUN=str(run), CUT220_SIGN_ATTEMPT=f"{generation}/{signing}",
                            CUT220_SIGN_PAYLOAD=f"{generation}/{payload}", CUT220_SIGN_CUT=self.commit,
                            CUT220_SIGN_LOCK_FDS="0")
        attempt.mkdir(parents=True)
        self.work2 = attempt / "work2"
        self.work2.mkdir()
        token = "a6423d9682f04c9f9e102fcc81acb540"
        self.hold = attempt / f"hold-{token}"
        self.hold.mkdir(mode=0o700)
        self.receipt = self.hold / "ownership.json"
        self.env.update(ANGELO_VM_LOCK_SLUG=f"cut220-{token}", ANGELO_GCP_OWNERSHIP_RECEIPT=str(self.receipt))
        self.bucket = "gs://proj-vm"
        self.frozen = f"{self.bucket}/frozen/{self.commit}"
        self.msi_name = "Candidate-8.3.14-win-amd64.msi"
        self.gated = hashlib.sha256(b"frozen unsigned package").hexdigest()
        self.payload_map = attempt / "signed-payload.json"
        self.payload_map.write_bytes(b'{"app/plugin.dll":"fixture digest map"}')
        self.payload = hashlib.sha256(self.payload_map.read_bytes()).hexdigest()
        self.metadata.write_text(json.dumps({"angelo-bucket": "proj-vm", "angelo-release-sign-set-sha256": "stale",
                                            "angelo-stock-blender-url": "stale", "unrelated": "kept"}))
        seed(self.calls.parent, f"{self.bucket}/input/confirmed-commit", self.commit)
        manifest = dict(commit=self.commit, msi={"name": self.msi_name, "sha256": self.gated})
        seed(self.calls.parent, f"{self.frozen}/manifest.json", json.dumps(manifest))

    def signing_call(self, *args, code=0, **env):
        done = self.run_script(*args, **env)
        self.assertEqual(done.returncode, code, (args, done.stdout, done.stderr))
        return done

    def refuse_signing_admission(self, **env):
        done = self.run_script("redo", "--signing-hold", **env)
        self.assertFalse(self.receipt.exists())
        self.assertEqual([line for line in self.writes() if "instances start" in line or "/tools/" in line], [])
        self.assertEqual(done.returncode, 3, (done.stdout, done.stderr))
        return done

    def ready_signing(self):
        self.signing_call("redo", "--signing-hold")
        self.signing_call("request", "ready")
        self.signing_call("request", "ties", f"angelo-release-gated-msi-sha256={self.gated}",
                          f"angelo-release-signed-payload-sha256={self.payload}")
