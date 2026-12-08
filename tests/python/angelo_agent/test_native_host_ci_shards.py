# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""CI's host-test shards are balanced by measured time and sized with room to grow, and a run that reaches its time
limit says so.

Evidence: 2.1.0's public run (2026-11-25) cancelled its single Linux job at the 35-minute cap with about a third of the
suite's ~20,500 tests still to run, reported only as "The operation was canceled", and its round-robin Windows shards
took 15, 15, 15 and 23 minutes. ``host_shards`` balances the shards from ``host_test_seconds.json``; this test holds
every job of ``.github/workflows/host-tests.yml`` to half its own time limit by that record (scaled by the files added
since), its time limit under the job cap with room for set-up, and its shard count the same everywhere it is written.
Dependency-free.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import host_shards  # noqa: E402
import run_host_tests  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/host-tests.yml"
SETUP_MINUTES = 5   # Check-out, LFS, Python and the test dependencies before the suite starts (about 1 on GitHub).


def jobs(text):
    """``{job id: its block of lines}`` of the workflow's ``jobs:`` (two-space indented ids)."""
    body = text.split("\njobs:\n", 1)[1]
    found, current = {}, None
    for line in body.splitlines():
        heading = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if heading:
            current = found.setdefault(heading.group(1), [])
        elif current is not None:
            current.append(line)
    return {name: "\n".join(lines) for name, lines in found.items()}


def field(block, name):
    match = re.search(r"^\s+%s:\s*(.+?)\s*$" % re.escape(name), block, re.MULTILINE)
    return match.group(1).strip('"') if match else None


class WorkflowShardTests(unittest.TestCase):
    def setUp(self):
        self.record = host_shards.load()
        self.names = host_shards.suite_files()
        self.jobs = {name: block for name, block in jobs(WORKFLOW.read_text(encoding="utf-8")).items()
                     if "run_host_tests.py" in block}

    def test_both_platforms_run_the_suite_in_shards(self):
        self.assertEqual(sorted(field(block, "runs-on") for block in self.jobs.values()),
                         ["ubuntu-latest", "windows-latest"])
        for name, block in self.jobs.items():
            with self.subTest(job=name):
                self.assertIn("--shard ${{ matrix.shard }}/", block)
                self.assertIn("fail-fast: false", block)

    def test_every_job_states_one_shard_count_and_stops_itself_before_its_cap(self):
        for name, block in self.jobs.items():
            with self.subTest(job=name):
                shards = [int(value) for value in re.findall(r"\d+", field(block, "shard"))]
                count = len(shards)
                self.assertEqual(shards, list(range(1, count + 1)))
                self.assertEqual(set(re.findall(r"\$\{\{ matrix\.shard \}\}/(\d+)", block)), {str(count)},
                                 "the job name and the --shard argument name the matrix's own shard count")
                limit, cap = int(field(block, "HOST_TESTS_LIMIT_MINUTES")), int(field(block, "timeout-minutes"))
                self.assertIn("--timeout $((HOST_TESTS_LIMIT_MINUTES * 60))", block)
                self.assertLessEqual(limit + SETUP_MINUTES, cap, "the run must say it ran out of time before "
                                     "GitHub cancels the job, which reports only 'The operation was canceled'")
                self.assertIn('--durations-out "$RUNNER_TEMP/host-test-seconds.json"', block)
                self.assertIn("if: always()", block, "the shard's file times are kept even when it fails")

    def test_every_shard_is_predicted_to_take_at_most_half_its_time_limit(self):
        for name, block in self.jobs.items():
            runner, limit = field(block, "runs-on"), int(field(block, "HOST_TESTS_LIMIT_MINUTES"))
            count = len(re.findall(r"\d+", field(block, "shard")))
            with self.subTest(job=name, runner=runner):
                predicted = host_shards.predicted_minutes(runner, count, self.names, self.record)
                self.assertIsNotNone(predicted, "host_test_seconds.json has no measured suite time for %s: "
                                                "host_shards.py update --runner %s ..." % (runner, runner))
                self.assertLessEqual(
                    predicted, host_shards.HEADROOM * limit,
                    "%s's slowest of %d shards is predicted at %.1f of its %d minutes: add a shard to %s's matrix "
                    "(host_shards.py show --count N --runner %s), then raise nothing else" % (
                        runner, count, predicted, limit, name, runner))

    def test_the_record_measures_the_suite_it_shards_on_every_runner(self):
        for name, block in self.jobs.items():
            runner = field(block, "runs-on")
            with self.subTest(runner=runner):
                # A deleted file's entry weighs nothing; the next update leaves it out.
                measured = set(self.record["runners"].get(runner, {}).get("seconds", {}))
                self.assertGreaterEqual(len(measured & set(self.names)), 0.8 * len(self.names),
                                        "most of the suite is unmeasured on %s, so its shards balance by the median: "
                                        "refresh host_test_seconds.json from a green run (host_shards.py update)"
                                        % runner)


class PlanTests(unittest.TestCase):
    SECONDS = {"test_native_a": 100.0, "test_native_b": 60.0, "test_native_c": 50.0, "test_native_d": 10.0,
               "test_native_e": 5.0}
    RECORD = {"runners": {"ubuntu-latest": {"suite_minutes": 45.0, "files": 5, "seconds": SECONDS},
                          "windows-latest": {"suite_minutes": 60.0, "files": 5,
                                             "seconds": dict(SECONDS, test_native_a=1.0)}}}

    def plan(self, names, count, runner="ubuntu-latest"):
        return host_shards.plan(names, count, self.RECORD, runner)

    def test_every_file_runs_once_and_the_shards_finish_together(self):
        names = sorted(self.SECONDS) + ["test_native_new"]
        for runner in ("ubuntu-latest", "windows-latest"):
            for count in range(1, 8):
                with self.subTest(runner=runner, count=count):
                    parts = self.plan(names, count, runner)
                    self.assertEqual(len(parts), count)
                    self.assertEqual(sorted(name for part in parts for name in part), names)
                    weight = host_shards.weights(names, self.RECORD, runner)
                    totals = [sum(weight[name] for name in part) for part in parts]
                    if count <= len(names):
                        self.assertLessEqual(max(totals) - min(totals), max(weight.values()))

    def test_an_unmeasured_file_weighs_the_median_and_the_plan_is_stable(self):
        self.assertEqual(host_shards.weights(["test_native_new"], self.RECORD, "ubuntu-latest"),
                         {"test_native_new": 50.0})
        names = sorted(self.SECONDS)
        self.assertEqual(self.plan(names, 2), self.plan(list(reversed(names)), 2))
        self.assertEqual(self.plan(names, 2),
                         [["test_native_a", "test_native_d", "test_native_e"], ["test_native_b", "test_native_c"]])

    def test_each_platform_balances_by_its_own_times(self):
        names = sorted(self.SECONDS)
        self.assertEqual(self.plan(names, 2, "windows-latest"),
                         [["test_native_b", "test_native_e"], ["test_native_a", "test_native_c", "test_native_d"]])
        self.assertEqual(host_shards.weights(["test_native_a"], self.RECORD, "macos-latest"),
                         {"test_native_a": 100.0}, "a runner the record lacks borrows another's times")
        self.assertEqual(host_shards.host_runner(), "windows-latest" if os.name == "nt" else "ubuntu-latest")

    def test_the_prediction_scales_with_the_slowest_share_and_the_files_added(self):
        names = sorted(self.SECONDS)
        self.assertAlmostEqual(host_shards.predicted_minutes("ubuntu-latest", 2, names, self.RECORD),
                               45.0 * 115 / 225)
        grown = names + ["test_native_f%d" % index for index in range(5)]   # Twice the files, each the median.
        self.assertGreater(host_shards.predicted_minutes("ubuntu-latest", 2, grown, self.RECORD),
                           host_shards.predicted_minutes("ubuntu-latest", 2, names, self.RECORD))
        self.assertIsNone(host_shards.predicted_minutes("macos-latest", 2, names, self.RECORD))

    def test_an_update_measures_one_runner_and_keeps_the_others(self):
        names = host_shards.suite_files()[:2]
        outputs = [{"wall_seconds": 30.0, "files": {names[0]: 2.0}},
                   {"wall_seconds": 36.0, "files": {names[1]: 4.0, "test_native_gone": 3.0}}]
        updated = host_shards.update(self.RECORD, outputs, "ubuntu-latest", "a run")
        self.assertEqual(updated["runners"]["ubuntu-latest"],
                         {"suite_minutes": 1.1, "files": 3, "source": "a run",
                          "seconds": {names[0]: 2.0, names[1]: 4.0}})
        self.assertEqual(updated["runners"]["windows-latest"], self.RECORD["runners"]["windows-latest"])


class TimeLimitTests(unittest.TestCase):
    def test_a_run_past_its_limit_says_so_and_fails(self):
        script = ("import sys, time; sys.path.insert(0, %r); import run_host_tests as r; "
                  "r.PROGRESS.update(test='test_native_b.Slow.test_it', file='test_native_b', seconds={'test_native_a': 1.0}); "
                  "r._limit(0.5, 'Shard 2/4 of the host suite', ['test_native_a', 'test_native_b', 'test_native_c']); "
                  "time.sleep(60)" % str(Path(run_host_tests.__file__).parent))
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60,
                                env=dict(os.environ, GITHUB_ACTIONS="true"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("Shard 2/4 of the host suite stopped at its time limit of 0 minutes while running "
                      "test_native_b.Slow.test_it; 1 of its 3 files never started (test_native_c)", result.stderr)
        self.assertIn("::error title=Host tests ran out of time::Shard 2/4", result.stdout)
        self.assertIn("Thread", result.stderr, "every thread's stack follows, so a hung test names itself")

    def test_each_file_is_timed_from_its_first_test_to_the_next_files(self):
        saved = dict(run_host_tests.PROGRESS, seconds=dict(run_host_tests.PROGRESS["seconds"]))
        self.addCleanup(run_host_tests.PROGRESS.update, saved)
        run_host_tests.PROGRESS.update(test=None, file=None, opened=0.0, seconds={})

        def test_in(module):
            return type("Case", (unittest.TestCase,), {"__module__": module, "test_it": lambda self: None})("test_it")

        for now, module in ((10.0, "test_native_x"), (12.0, "test_native_x"), (15.0, "test_native_y"),
                            (16.0, "run_host_tests"), (20.0, "test_native_x")):
            run_host_tests._entered(test_in(module), now)
        run_host_tests._close_file(21.0)
        self.assertEqual(run_host_tests.PROGRESS["seconds"], {"test_native_x": 6.0, "test_native_y": 1.0})


if __name__ == "__main__":
    unittest.main()
