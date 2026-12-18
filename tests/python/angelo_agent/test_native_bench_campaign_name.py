# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Windows bench request may name its own campaign (``ANGELO_BENCH_CAMPAIGN``; doc/angelo/final_runs.rst, "One
campaign per run"), so two runs or A/B arms of one candidate never share the machine's campaign folder. No machine.

Why: the campaign folder was named by the candidate MSI alone. Both arms of a before/after comparison on the published
MSI shared it, and the second arm resumed the first run's STATE.json, whose steps were all done (their trials had
stopped before sending anything): it ended "finished" with nothing measured (ref-attach, 2026-11-26).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest

from host_test_policy import environment_skip

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts/angelo"
PATTERN = "[a-z0-9][a-z0-9-]{0,47}"


def inputs(campaign, **named):
    """``(exit code, EXTRA_META, stderr)`` of the bench inputs helper, sourced as the launcher's bench stage does;
    ``named``: other ANGELO_BENCH_* inputs (``connections`` is ANGELO_BENCH_CONNECTIONS)."""
    script = ('f() { local BUCKET=bucket EXTRA_META=""; source "$1"; printf %s "$EXTRA_META"; }; f "$1"')
    env = {key: value for key, value in os.environ.items() if not key.startswith("ANGELO_BENCH_")}
    if campaign is not None:
        env["ANGELO_BENCH_CAMPAIGN"] = campaign
    env.update({"ANGELO_BENCH_" + key.upper(): value for key, value in named.items()})
    done = subprocess.run([shutil.which("bash"), "-c", script, "inputs",
                           str(SCRIPTS / "gcp_windows_bench_inputs.sh")], env=env, capture_output=True, text=True)
    return done.returncode, done.stdout, done.stderr


@unittest.skipIf(os.name == "nt" or not shutil.which("bash"), environment_skip(
    "gcp_windows_validate.sh and its bench inputs are bash, run on the workstation (macOS or Linux)"))
class LauncherTests(unittest.TestCase):
    def test_the_name_is_written_on_every_send_and_empty_when_unset(self):
        code, meta, _ = inputs(None)
        self.assertEqual(code, 0)
        self.assertIn(",angelo-bench-campaign=", meta)
        self.assertRegex(meta, ",angelo-bench-campaign=(,|$)")   # An earlier send's name never carries over.
        code, meta, _ = inputs("ref-attach-before-20261126b")
        self.assertEqual(code, 0)
        self.assertIn(",angelo-bench-campaign=ref-attach-before-20261126b", meta)

    def test_a_name_that_could_leave_the_folder_or_the_metadata_is_refused(self):
        for name in ("Before", "a_b", "../x", "a,b", "a=b", "-a", "a b", "x" * 49):
            with self.subTest(name=name):
                code, meta, said = inputs(name)
                self.assertEqual(code, 2)
                self.assertIn("ANGELO_BENCH_CAMPAIGN", said)


    def test_the_store_is_written_on_every_send_and_only_a_connections_folder_name_passes(self):
        """A second sign-in kept in a store of its own (angelo-win-ab-opus's claude2-connections, 2026-11-26): a
        request names it, and an earlier send's store never carries over."""
        code, meta, _ = inputs(None)
        self.assertEqual(code, 0)
        self.assertRegex(meta, ",angelo-bench-connections=(,|$)")
        code, meta, _ = inputs(None, connections="claude2-connections")
        self.assertEqual(code, 0)
        self.assertIn(",angelo-bench-connections=claude2-connections", meta)
        for name in ("Claude2-connections", "claude2", "../connections", "a,connections", "a=connections",
                     "-connections", "a b-connections", "connections-x", "x" * 37 + "-connections"):
            with self.subTest(name=name):
                code, _, said = inputs(None, connections=name)
                self.assertEqual(code, 2)
                self.assertIn("ANGELO_BENCH_CONNECTIONS", said)


class MachineTests(unittest.TestCase):
    def test_the_machine_names_the_campaign_with_it_and_checks_it_the_same_way(self):
        source = (SCRIPTS / "windows_final_runs.ps1").read_text(encoding="utf-8")
        self.assertIn("$named = \"$(Get-Meta 'angelo-bench-campaign' '')\".Trim()", source)
        check = re.search(r"if \(\$named -cnotmatch '\^\((.+?)\)\?\$'\) \{ throw", source)
        self.assertIsNotNone(check)   # Case-sensitive (-match ignores case), and empty allowed.
        self.assertEqual(check.group(1), PATTERN)
        shell = (SCRIPTS / "gcp_windows_bench_inputs.sh").read_text(encoding="utf-8")
        self.assertIn('=~ ^%s$ ]]' % PATTERN, shell)
        # The candidate's own name first, the run's after it, before facts.json (which the session reads) is written.
        named = source.index('    if ($named) { $facts.campaign += "-$named" }')
        self.assertLess(source.index('campaign = (Join-Path $bench ("campaign-" + (Split-Path $candidate -Leaf)'), named)
        self.assertLess(named, source.index('$json = $facts | ConvertTo-Json -Depth 6'))   # Both receipts are written from it.
        self.assertIn('Set-Content (Join-Path $state "facts.json") $json; Write-BenchFacts $json', source)
        # The bucket copy and the facts file follow the folder's own name.
        self.assertIn("$short = Split-Path $campaign -Leaf", source)


if __name__ == "__main__":
    unittest.main()
