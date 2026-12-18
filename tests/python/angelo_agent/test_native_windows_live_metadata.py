# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Windows live run leaves the VM's metadata as its owner left it, its own bucket and lock aside.

The Codex run on angelo-win-aids-astra-a-c1 (2026-11-27, ea08c55d383) removed 14 ``angelo-bench-*`` keys (by design:
a bench's leftovers must never turn the run's hold into a billed bench) and left the send's ``angelo-stages=gui``,
``angelo-src-commit``, ``angelo-src-nonce`` and ``angelo-hold-minutes`` behind, so the machine's next start would have
run this run's stage. gcp_windows_mcp_live.sh now snapshots the metadata once it holds the lock and, once the machine
is TERMINATED and before the lock goes, puts back every key the run set, changed or removed (gcp_metadata_restore.py),
then checks a second plan is empty.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "scripts" / "angelo"
sys.path.insert(0, str(SCRIPTS))
import gcp_metadata_restore as restore  # noqa: E402

DRIVER = SCRIPTS / "gcp_windows_mcp_live.sh"
LEAVE = {"angelo-bucket", "angelo-lock", "angelo-lock-generation"}


def describe(**items):
    return {"name": "vm", "metadata": {"items": [{"key": key.replace("_", "-"), "value": value}
                                                for key, value in items.items()]}}


BEFORE = describe(angelo_bench_mode="dry", angelo_bench_stock_url="https://x/a,b.zip", angelo_stages="none",
                  angelo_hold_minutes="40", angelo_bucket="parent", angelo_bench_codex_account="a@b")
AFTER = describe(angelo_stages="gui", angelo_hold_minutes="0", angelo_bucket="own", angelo_lock="mcp-win 1 host",
                 angelo_lock_generation="8",
                 angelo_bench_codex_account="a@b", angelo_src_nonce="17-1")


class Plan(unittest.TestCase):
    def test_removed_and_changed_keys_come_back_added_ones_go(self):
        to_set, to_remove = restore.plan(BEFORE, AFTER, LEAVE)
        self.assertEqual({"angelo-bench-mode": "dry", "angelo-bench-stock-url": "https://x/a,b.zip",
                          "angelo-stages": "none", "angelo-hold-minutes": "40"}, to_set)
        self.assertEqual(["angelo-src-nonce"], to_remove)

    def test_the_bucket_and_lock_the_driver_hands_back_itself_are_left_alone(self):
        to_set, to_remove = restore.plan(BEFORE, AFTER, LEAVE)
        self.assertFalse(LEAVE & (set(to_set) | set(to_remove)))

    def test_metadata_as_before_needs_nothing(self):
        self.assertEqual(({}, []), restore.plan(BEFORE, BEFORE, LEAVE))
        self.assertEqual(({}, []), restore.plan({"metadata": {}}, {}, LEAVE))

    def test_a_key_that_would_break_the_lists_is_refused(self):
        with self.assertRaises(ValueError):
            restore.plan(describe(), {"metadata": {"items": [{"key": "a,b", "value": "1"}]}}, LEAVE)


class Command(unittest.TestCase):
    def run_plan(self, before, now, values):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            json.dump(before, handle)
        said = subprocess.run([sys.executable, "-I", str(SCRIPTS / "gcp_metadata_restore.py"), handle.name, values,
                               "--leave", ",".join(sorted(LEAVE))], input=json.dumps(now), capture_output=True,
                              text=True, timeout=30)
        Path(handle.name).unlink()
        self.assertEqual(0, said.returncode, said.stderr)
        return said.stdout.splitlines()

    def test_each_value_is_its_own_file_so_a_comma_survives(self):
        with tempfile.TemporaryDirectory() as folder:
            sets, removes = self.run_plan(BEFORE, AFTER, folder)
            pairs = dict(item.split("=", 1) for item in sets[len("set "):].split(","))
            self.assertEqual("https://x/a,b.zip", Path(pairs["angelo-bench-stock-url"]).read_text(encoding="utf-8"))
            self.assertEqual("remove angelo-src-nonce", removes)

    def test_nothing_to_do_prints_exactly_what_the_driver_checks(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(["set", "remove"], self.run_plan(BEFORE, BEFORE, folder))
        self.assertIn("== $'set\\nremove'", DRIVER.read_text(encoding="utf-8"))


class Driver(unittest.TestCase):
    def setUp(self):
        self.text = DRIVER.read_text(encoding="utf-8")

    def test_the_snapshot_is_taken_under_both_guards_and_before_metadata_writes(self):
        snapshot = self.text.index('> "$VM_JOURNAL/metadata-before.json"')
        self.assertLess(self.text.index('vm_guard_enter "$OLD_BUCKET" && vm_guard_enter "$BUCKET"'), snapshot)
        for write in ('--metadata="angelo-bucket=$BUCKET"', '--keys="$keys"',
                      '--metadata="angelo-bench-$kind-account=$value"', "live_claimed=1\n"):
            self.assertLess(snapshot, self.text.index(write), write)

    def test_the_restore_runs_only_when_off_and_before_the_lock_is_released(self):
        cleanup = self.text[self.text.index("live_cleanup() {"):self.text.index("vm_exit_hook() {")]
        self.assertLess(cleanup.index('&& vm_off "$VM_STATUS" || return 3'), cleanup.index("restore_metadata"))
        self.assertLess(cleanup.index("restore_metadata"), cleanup.index("vm_lock_clear"))

    def test_the_restore_leaves_the_bucket_and_lock_and_checks_its_own_result(self):
        body = self.text[self.text.index("restore_metadata() {"):self.text.index("live_cleanup() {")]
        self.assertEqual(2, body.count("--leave angelo-bucket,angelo-lock,angelo-lock-generation"))
        self.assertIn("--metadata-from-file=", body)


if __name__ == "__main__":
    unittest.main()
