# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Windows live harness brings back results, never installers, and never fills the machine that drives it.

On 2026-11-26 Mac 1 filled up and stopped every lane: each run's uploaded folder carried the ~550 MB MSI it installed,
and the driver downloaded the whole ``gs://<bucket>/mcpwin/`` prefix, every earlier run included (173 MSI copies,
~90 GB). The contract, read from the two scripts on any host:

- ``windows_mcp_live.ps1`` downloads the MSI outside the run folder it uploads (the install step records its SHA-256),
  into a folder it empties first and removes after the run, so MSIs never pile up on the machine either;
- ``gcp_windows_mcp_live.sh`` fetches only the run its ``results:`` line names, leaves out installers and packages
  whatever their case, and checks a free-space floor before the machine starts and again before it downloads.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402

from host_test_policy import environment_skip  # noqa: E402

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts/angelo"
INSTALLERS = ("Angelo-2.2.0-windows-x64.msi", "SETUP.MSI", "Angelo.exe", "app.MSIX", "bundle.zip", "pkg.WHL")
RESULTS = ("report.json", "command.log", "external-apps-connected-de_DE-1024x700.png", "install.log", "msi-notes.txt")


def text(name):
    return (SCRIPTS / name).read_text(encoding="utf-8")


def driver_fetches():
    """Every ``gcloud storage cp|rsync`` in the driver that copies from the bucket to this machine."""
    return [line for line in text("gcp_windows_mcp_live.sh").splitlines()
            if re.search(r"\bg storage (cp|rsync)\b", line) and not line.lstrip().startswith("#")]


class LiveHarnessDiskTests(unittest.TestCase):
    def test_the_msi_lands_outside_the_uploaded_run_folder(self):
        ps1 = text("windows_mcp_live.ps1")
        work = re.search(r'(?m)^\$work = "([^"]+)"', ps1).group(1)
        msi_dir = re.search(r'(?m)^\s*\$msiDir = "([^"]+)"', ps1).group(1)
        self.assertFalse(msi_dir.lower().startswith(work.split("$")[0].lower().rstrip("\\") + "\\"),
                         f"the MSI folder {msi_dir} lies inside the uploaded run folder {work}")
        self.assertRegex(ps1, r'(?m)^\s*\$msi = Join-Path \$msiDir ')   # The download lands there, nowhere else.
        download = ps1.index("$MsiUrl $msi")
        emptied = [m.start() for m in re.finditer(r"(?m)^\s*Remove-Item -Recurse -Force \$msiDir\b", ps1)]
        self.assertTrue(any(at < download for at in emptied), "the MSI folder is not emptied before the download")
        finally_block = ps1[ps1.index("} finally {"):]
        self.assertRegex(finally_block, r"Remove-Item -Recurse -Force \$msiDir\b")   # Gone after the run.
        upload = [line for line in ps1.splitlines() if "storage cp" in line and "--recursive" in line]
        self.assertEqual(len(upload), 1, upload)
        self.assertIn("$work", upload[0])   # The run folder is what goes up; the MSI folder never does.
        self.assertNotIn("$msiDir", upload[0])

    def test_only_the_named_run_comes_back_and_never_an_installer(self):
        fetches = driver_fetches()
        # gcloud's own recursive flag: never another command's -r on the line (the lock's `print -r --`).
        recursive = [line for line in fetches if re.search(r"\bg storage (cp|rsync)\b.*(--recursive| -r )", line)]
        self.assertEqual(len(recursive), 1, recursive)
        line = recursive[0]
        self.assertIn('"${run%/}"', line)   # The run named on the "results:" line, never the mcpwin/ prefix.
        self.assertNotRegex(line, r"mcpwin/[\"' ]")
        pattern = re.search(r"(?m)^\s*inputs='([^']+)'", text("gcp_windows_mcp_live.sh")).group(1)
        self.assertIn('--exclude="$inputs"', line)
        for name in INSTALLERS:   # gcloud matches --exclude with Python's re against the path under the run.
            self.assertTrue(re.match(pattern, f"sub/{name}"), f"{name} would come back")
        for name in RESULTS:
            self.assertFalse(re.match(pattern, f"sub/{name}"), f"{name} would be left behind")

    def test_the_free_space_floor_is_checked_before_the_machine_starts_and_before_the_download(self):
        sh = text("gcp_windows_mcp_live.sh")
        self.assertRegex(sh, r"MIN_FREE_GB=\$\{ANGELO_MIN_FREE_GB:-30\}")
        start = re.search(r'(?m)^redo redo .* "\$live_commit"', sh)
        self.assertIsNotNone(start)
        floors = [m.start() for m in re.finditer(r'(?m)^\s*floor "', sh)]
        self.assertTrue(any(at < start.start() for at in floors), "no floor check before the machine starts")
        download = sh.index('--exclude="$inputs"')
        self.assertTrue(any(start.start() < at < download for at in floors), "no floor check before the download")


    @unittest.skipUnless(shutil.which("bash"), environment_skip("bash is not installed on this host"))
    def test_the_floor_stops_under_its_free_space_and_lets_a_run_through_above_it(self):
        """The floor itself, run with a stand-in ``df``: a check that never compares would pass the placement test."""
        sh = text("gcp_windows_mcp_live.sh")
        floor = re.search(r"(?ms)^floor\(\) \{.*?^\}", sh).group(0)
        for free_gb, verdict in ((29, "STOP"), (30, "PASSED"), (500, "PASSED")):
            script = (f'OUT=.; MIN_FREE_GB=30\ndie() {{ echo "STOP: $*"; exit 1; }}\n'
                      f'df() {{ printf "Filesystem 1K-blocks Used Available\\nx 0 0 {free_gb * 1048576}\\n"; }}\n'
                      f'{floor}\nfloor results && echo PASSED\n')
            done = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            with self.subTest(free_gb=free_gb):
                self.assertTrue(done.stdout.startswith(verdict), done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
