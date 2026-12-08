# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The enabled wrapped kinds' time costs are what the grid measured (wrapped_op_cost; break-it M1-R3, M1-R4, S2-R4).

* The committed grid runs (``wrapped_cost_runs/``, ``wrapped_cost_fit.PLATFORMS``) come from quiet machines
  (``wrapped_cost_fit.contended``: rule (b) drops each burst, the run keeps ``KEEP`` of its trials and what it keeps
  is quiet), record their
  commit and time window, and cover every axis each kind's time grows with: bones up to the armature cap on every written rig, dense and sparse clips for the bakes,
  the written rig's constraint stack (none, the IK controls, heavy), a heavy stage for Pose Body and a large file for
  every kind; every cell keeps every trial the bench took and its warm-up.
* ``rigging_wrapped_ops.COSTS`` equals ``wrapped_cost_fit.fit`` of those runs: terms, bound and margin, the margin
  being the worst cell the fit never saw (each left out in turn) and every warm-up.
* On every cell and machine the prediction covers the p95 of the operation's own time.
* Every trial of every machine, the validation machines the fit never saw included (Mac 1, wrapped_cost_runs/
  validation/), is within its kind's margin under the declared costs at its own probe's factor (break-it M1-R5).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import rigging_wrapped_ops, skeleton_profiles, wrapped_op_cost  # noqa: E402
from angelo_agent.action_schema_types import MAX_EVALUATED_BONES  # noqa: E402
from angelo_agent.wrapped_op_budget import MIN_TRIALS  # noqa: E402
from angelo_agent.wrapped_op_modules import AGENT_KINDS  # noqa: E402
import wrapped_cost_fit as fit  # noqa: E402

RUNS = fit.load()
VALIDATION = fit.load_validation()


class Coverage(unittest.TestCase):
    def test_every_enabled_kind_with_a_cost_is_fitted(self):
        self.assertEqual(sorted(set(AGENT_KINDS) & set(rigging_wrapped_ops.COSTS)), sorted(fit.KINDS))
        self.assertEqual(fit.MIN_MARGIN, wrapped_op_cost.MIN_MARGIN)

    def test_a_vertex_system_singular_up_to_rounding_has_no_solution(self):
        self.assertEqual(fit._solve([[2.0, 0.0], [0.0, 4.0]], [2.0, 2.0]), [1.0, 0.5])
        self.assertIsNone(fit._solve([[1.0, 1.0], [1.0, 1.0 + 1e-15]], [1.0, 2.0]))
        self.assertIsNone(fit._solve([[3e-4, 3e-4], [6e-4, 6e-4 + 1e-19]], [1.0, 2.0]))

    def test_a_busy_machine_is_a_streak_or_a_share_of_slowed_trials(self):
        def run(slowed, trials=40):
            rows = [{"at": index, "workload_s": 2.0 if index in slowed else 1.0} for index in range(trials)]
            return {"workload_s": [1.0], "cells": {"kind": [{"cell": "a", "trials": rows[::2]},
                                                            {"cell": "b", "trials": rows[1::2]}]}}
        self.assertIsNone(fit.contended(run(set())))
        self.assertIsNone(fit.contended(run({3, 20})))              # Isolated blips stay in the data.
        self.assertIsNone(fit.contended(run({3, 4})))
        self.assertIn("in a row", fit.whole_run(run({3, 4, 5})))   # The earlier rule: consecutive in time, across cells.
        self.assertIn("bursts drop 5 of 40", fit.contended(run({3, 4, 5})))   # Rule (b): 5 of 40 is past 1 - KEEP.
        self.assertIn("of 40", fit.contended(run({1, 9, 17})))      # Past one in twenty.
        self.assertEqual(len(fit.busy(run({3, 20}))), 2)

    def test_a_burst_is_dropped_with_its_neighbours_and_the_rest_is_fitted(self):
        """Rule (b) (2026-11-28): a burst's trials and one on either side leave the data; the run is fitted when it
        keeps KEEP of its trials and every cell CELL_KEEP of its own, with the whole run's probe median."""
        def run(slowed, trials=100, cells=2):
            rows = [{"at": index, "workload_s": 2.0 if index in slowed else 1.0} for index in range(trials)]
            return {"workload_s": [1.0], "cells": {"kind": [{"cell": str(n), "trials": rows[n::cells]}
                                                            for n in range(cells)]}}
        whole = run({40, 41, 42, 70})
        self.assertEqual(fit.bursts(whole), [(39, 43)])
        kept, report = fit.screen(whole)
        self.assertEqual(report, {"trials": 100, "kept": 95, "dropped": 5, "bursts": 1})
        self.assertEqual(sorted(row["at"] for cell in kept["cells"]["kind"] for row in cell["trials"]),
                         [n for n in range(100) if not 39 <= n <= 43])   # The isolated blip at 70 stays.
        self.assertEqual(fit.probe_median(kept), fit.probe_median(whole))
        self.assertIsNone(fit.contended(whole))
        self.assertIn("in a row", fit.whole_run(whole))
        self.assertEqual(fit.screen(run({0, 1, 2}))[1]["dropped"], 4)   # At the start: one neighbour only.
        self.assertIn("bursts drop 10 of 100", fit.contended(run({10, 11, 12, 50, 51, 52})))   # Past 1 - KEEP.
        narrow = run({40, 41, 42}, trials=100, cells=20)   # Five trials per cell: the burst takes one from each of five.
        self.assertIsNone(fit.contended(narrow))
        one_cell = {"workload_s": [1.0], "cells": {"kind": [
            {"cell": "a", "trials": [{"at": n, "workload_s": 2.0 if 1 <= n <= 3 else 1.0} for n in range(8)]},
            {"cell": "b", "trials": [{"at": 100 + n, "workload_s": 1.0} for n in range(200)]}]}}
        self.assertEqual(fit.screen(one_cell)[1]["dropped"], 5)   # 203 of 208 kept, but cell a keeps 3 of 8.
        self.assertIn("bursts drop 5 of 8 trials of kind a", fit.contended(one_cell))

    def test_a_busy_machine_shows_in_its_operations_too(self):   # Break-it S2-R5: the probe is 0.3% of the run.
        def run(seconds, steal=None):
            rows = [{"at": index, "workload_s": 1.0, "operation_s": value, "steal_s": steal}
                    for index, value in enumerate(seconds)]
            return {"workload_s": [1.0], "cells": {"kind": [{"cell": "a", "trials": rows}]}}
        flat = [1.0, 1.02, 0.99, 1.01] * 10
        self.assertIsNone(fit.contended(run(flat)))
        self.assertIsNone(fit.contended(run(flat[:39] + [3.0])))                    # One slow operation: a blip.
        self.assertIn("past", fit.contended(run([3.0 if i % 10 == 0 else 1.0 for i in range(40)])))
        self.assertIn("creeps", fit.contended(run([1.0 + i / 40 for i in range(40)])))
        self.assertIsNone(fit.contended(run([1.0 + i / 400 for i in range(40)])))  # A drift under QUIET.
        self.assertIn("steal", fit.contended(run(flat, steal=0.2)))
        self.assertIsNone(fit.contended(run(flat, steal=0.001)))

    def test_the_runs_are_complete_quiet_and_recorded(self):
        self.assertEqual(sorted(RUNS), sorted(fit.PLATFORMS))
        for name, run in RUNS.items():
            with self.subTest(machine=name):
                self.assertTrue(run["success"], run.get("error"))
                self.assertFalse(run["quick"])
                self.assertGreaterEqual(run["trials_per_cell"], MIN_TRIALS)
                self.assertRegex(run.get("commit", ""), "^[0-9a-f]{40}$")
                self.assertTrue(run.get("started") and run.get("ended"))
                self.assertIsNone(fit.contended(run), fit.busy(run)[:5])
                self.assertGreaterEqual(fit.screen(run)[1]["kept"], fit.KEEP * fit.screen(run)[1]["trials"])
                for kind in fit.KINDS:
                    for cell in run["cells"][kind]:
                        expected = 1 if cell.get("over_budget_warmup") else run["trials_per_cell"]
                        self.assertEqual(len(cell["trials"]), expected, (kind, cell["cell"]))
                        self.assertIn("warmup", cell)
                        self.assertTrue(all("workload_s" in row for row in cell["trials"]))

    def test_every_axis_is_on_the_grid(self):
        for name, run in RUNS.items():
            for kind, steps in fit.KINDS.items():
                names = {cell["cell"] for cell in run["cells"][kind]}   # Measured: never a refused cell.
                bones = max(cell["trials"][0]["work"]["bones"] for cell in run["cells"][kind])
                with self.subTest(machine=name, kind=kind):
                    self.assertIn("large_main", names)
                    per_rig = bones // (2 if kind == "rig_retarget" else 1)
                    self.assertGreaterEqual(per_rig, MAX_EVALUATED_BONES)   # Up to the armature cap.
                    self.assertTrue(any(" stack=heavy" in cell for cell in names), names)
                    if kind == "rig_retarget":   # Every role the mapper pairs (break-it S3-R5): all but Root, which
                        # the layout mapper never assigns (retarget moves the root bone itself, root_motion="ROOT").
                        paired = max(cell.get("pairs") or 0 for cell in run["cells"][kind])
                        self.assertEqual(paired, len(set(skeleton_profiles.ROLE_PARENT) - {"Root"}))
                    if steps:
                        self.assertTrue(any(" dense=" in cell for cell in names), names)
                        self.assertTrue(any(" sparse=" in cell for cell in names), names)
                        self.assertTrue(any(" stack=none" in cell for cell in names), names)
                    else:
                        self.assertIn("heavy_stage", names)


class Fit(unittest.TestCase):
    def test_the_declared_costs_are_the_fit(self):
        self.assertEqual(fit.fit(RUNS, fit.KINDS), rigging_wrapped_ops.COSTS)

    def test_every_cell_is_covered_on_every_machine(self):
        reference = max(fit.probe_median(run) for run in RUNS.values())
        for kind in fit.KINDS:
            cost = rigging_wrapped_ops.COSTS[kind]["cost"]
            for name, run in fit.screened(RUNS).items():   # What the fit saw: rule (b)'s kept trials.
                factor = max(0.25, fit.probe_median(run) / cost["reference_s"])
                self.assertGreaterEqual(factor, fit.probe_median(run) / reference)
                for cell in run["cells"][kind]:
                    trials = cell["trials"]
                    predicted = [wrapped_op_cost.predict(cost, row["work"], row["live"], factor) for row in trials]
                    over = [row["operation_s"] - p for row, p in zip(trials, predicted)]
                    with self.subTest(kind=kind, machine=name, cell=cell["cell"]):
                        self.assertLessEqual(fit.p95(over), 1e-6)

    def test_every_trial_on_every_machine_is_within_the_margin(self):
        """M1-R5, N1, N3: each trial at its own probe's factor, the fit's machines and the ones it never saw."""
        self.assertEqual(sorted(VALIDATION), sorted(fit.VALIDATION), "a validation grid of every machine family the "
                         "fit leaves out (Mac 1) is committed")
        for name, run in sorted(fit.screened({**RUNS, **VALIDATION}).items()):
            with self.subTest(machine=name):
                if name in VALIDATION:
                    self.assertIsNone(fit.contended(VALIDATION[name]), fit.busy(VALIDATION[name])[:5])
                    self.assertFalse(run["quick"])
                    self.assertGreaterEqual(run["trials_per_cell"], MIN_TRIALS)
                self.assertEqual(fit.validate(run, rigging_wrapped_ops.COSTS), [])

    def test_the_margin_covers_what_the_fit_never_saw(self):
        """S2-R4, M1-R5: each cell left out on every machine, each machine left out whole, every warm-up."""
        for kind, steps in fit.KINDS.items():
            data, reference = fit.rows(RUNS, kind)
            active = (0, 1, 2, 3) if steps else (0, 1)
            vertices = fit._vertices(data, active, spare=len(RUNS))
            terms = fit._best(data, active, vertices)
            worst = fit.held_out(data, active, vertices, terms, fit.down(reference))
            with self.subTest(kind=kind, worst=worst):
                self.assertGreater(worst["machine"], 0.0)   # Two machines or more: one is always left out.
                self.assertLessEqual(max(worst.values()), rigging_wrapped_ops.COSTS[kind]["cost"]["margin"])


if __name__ == "__main__":
    unittest.main()
