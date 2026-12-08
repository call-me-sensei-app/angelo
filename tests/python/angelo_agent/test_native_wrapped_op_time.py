# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a wrapped call is measured as and predicted to take (rigging_wrapped_ops measures, wrapped_op_cost; break-it
M1-R3, S1-R3, M1-R4, S1-R4, N1-N4-R4).

* The measures read what the bakes iterate: every staged rig's bones and constraints, every played Action (NLA strips
  refused), and a program holding any other object is refused; inputs past the grid are refused.
* Every staged object is tagged before the live evaluation, as the call's writes tag a retarget's target, so what
  the target evaluates every frame is in the per-frame term (M1-R4).
* The prediction adds every term: the fixed one, the evaluations around the call (two timing runs, the one after and
  the frame set back), this poll's residency and the probe (N1, N2).
* The machine factor is measured at every admission through the clock and workload bound when the module loaded: a
  rebound module name cannot lower it, and a slower machine is measured slower (S1-R4).
* A call too long alone is refused as TURN_BUDGET even after earlier operations (N3).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
import host_waits  # noqa: E402
from angelo_agent import rigging_wrapped_ops, wrapped_op_budget, wrapped_op_cost, wrapped_op_kinds  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402


class Bone:
    def __init__(self, deform):
        self.use_deform = deform


class Action:
    def __init__(self, start, end):
        self.frame_range = (start, end)


class Strip:
    def __init__(self, action):
        self.action = action


class Track:
    def __init__(self, *actions):
        self.strips = [Strip(action) for action in actions]


class Animation:
    def __init__(self, action=None, tracks=()):
        self.action, self.nla_tracks = action, list(tracks)


class Data:
    def __init__(self, bones):
        self.bones = bones


class Constraint:
    def __init__(self, kind, iterations=500, chain=2):
        self.type, self.iterations, self.chain_count = kind, iterations, chain


class PoseBone:
    def __init__(self, constraints):
        self.constraints = constraints


class Pose:
    def __init__(self, constraints=()):
        self.bones = [PoseBone(list(constraints))]


class Rig:
    type = "ARMATURE"
    constraints = ()

    def __init__(self, bones, animation=None, name="Rig", constraints=()):
        self.data, self.animation_data, self.name = Data(bones), animation, name
        self.pose = Pose(constraints)


class Mesh:
    type, name = "MESH", "Body"



class Measures(unittest.TestCase):
    def view(self, rig, *stage, handles=None, parameters=None):
        handles = dict(handles or {})
        staged = [rig, *handles.values()]
        return {"target": rig, "handles": handles, "staged": staged, "stage": staged + list(stage),
                "parameters": parameters or {}}

    def test_bones_and_constraints_are_summed_over_every_staged_rig(self):
        """M1-R3, M1-R4: a source onto a target is both rigs' bones and constraints of work, not the larger rig's."""
        source = Rig([Bone(True)] * 1024, Animation(Action(1, 5)), name="Src", constraints=[Constraint("IK")] * 3)
        target = Rig([Bone(True)] * 1024, None, name="Dst", constraints=[Constraint("COPY_ROTATION")] * 7)
        measured = rigging_wrapped_ops.bake_measure(self.view(target, handles={"Src": source},
                                                              parameters={"source": "Src"}))
        self.assertEqual(measured, {"bones": 2048, "frames": 5, "constraints": 10})
        bound = wrapped_op_kinds.declaration("rig_retarget")["input_bound"]
        self.assertEqual(bound, rigging_wrapped_ops.COSTS["rig_retarget"]["bound"])   # The grid's largest cell.
        self.assertEqual(set(bound), {"bones", "frames", "constraints"})
        self.assertEqual(rigging_wrapped_ops.pose_measure(self.view(Rig([Bone(True)] * 32), handles={
            "Big": Rig([Bone(False)] * 1024, name="Big")})), {"bones": 1056, "frames": 0, "constraints": 0})

    def test_a_target_heavier_than_the_grid_is_refused(self):
        """M1-R4: constraints past the grid's heaviest stack are refused, as bones and frames past it are."""
        item = wrapped_op_kinds.declaration("rig_retarget")
        heavy = {"bones": 100, "frames": 10, "constraints": item["input_bound"]["constraints"] + 1}
        with self.assertRaises(RefusalError) as caught:
            wrapped_op_budget.admit(item, heavy)
        self.assertEqual(caught.exception.code, "LIMIT_EXCEEDED")

    def test_retarget_steps_the_source_clip_only_times_its_passes(self):
        source = Rig([Bone(True)] * 2, Animation(Action(1, 10)), name="Src")
        target = Rig([Bone(True)] * 3, Animation(Action(1, 400)), name="Dst")   # N6: never stepped.
        view = self.view(target, handles={"Src": source}, parameters={"source": "Src", "plant_feet": True})
        # PB-02 checks target IK via Blender's ik_controls/game_rig; stub as a rig with IK (plain Python, no bpy).
        with mock.patch.object(rigging_wrapped_ops, "_lacks_ik", return_value=False):
            self.assertEqual(rigging_wrapped_ops.bake_measure(view), {"bones": 5, "frames": 3 * 10, "constraints": 0})

    def test_root_motion_counts_every_played_frame_and_refuses_nla_strips(self):
        rig = Rig([Bone(False)] * 3, Animation(Action(-10000, 100000)))   # Far keys on control bones (M1).
        measured = rigging_wrapped_ops.root_motion_measure(self.view(rig))
        self.assertEqual(measured, {"bones": 3, "frames": 110001, "constraints": 0})
        item = wrapped_op_kinds.declaration("root_motion_extract")
        with self.assertRaises(RefusalError) as caught:   # Past the grid's largest clip: refused, not extrapolated.
            wrapped_op_budget.admit(item, measured)
        self.assertEqual(caught.exception.code, "LIMIT_EXCEEDED")
        stashed = Rig([Bone(True)], Animation(Action(1, 10), [Track(Action(1, 5))]))
        with self.assertRaises(ValueError) as caught:
            rigging_wrapped_ops.root_motion_measure(self.view(stashed))
        self.assertIn("remove or bake the NLA strips", str(caught.exception))
        self.assertEqual(rigging_wrapped_ops.root_motion_measure(self.view(Rig([], None))),
                         {"bones": 1, "frames": 0, "constraints": 0})

    def test_another_object_in_a_bake_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            rigging_wrapped_ops.bake_measure(self.view(Rig([Bone(True)]), Mesh()))
        self.assertIn("program of its own", str(caught.exception))

    def test_pose_body_is_bounded_by_its_bones_constraints_and_its_vectors(self):
        item = wrapped_op_kinds.declaration("body_pose")
        self.assertEqual(set(item["input_bound"]), {"bones", "constraints"})
        vector = item["parameters"]["properties"]["right_hand"]["items"]
        self.assertEqual((vector["minimum"], vector["maximum"]), (-100000, 100000))


class Tagged:
    def __init__(self, log):
        self.log = log

    def update_tag(self):
        self.log.append("tag")


class Scene:
    frame_current = 7

    def __init__(self, log):
        self.log = log

    def frame_set(self, frame):
        self.log.append(("frame", frame))


class Context:
    def __init__(self, log):
        self.scene = Scene(log)
        self.view_layer = type("ViewLayer", (), {"depsgraph": type("Depsgraph", (), {
            "update": lambda graph: log.append("update")})()})()


class LiveEvaluation(unittest.TestCase):
    def test_every_staged_object_is_tagged_before_each_timed_evaluation(self):
        """M1-R4: a retarget's target has no Action of its own, so a plain frame set never evaluated it; its writes
        tag it every frame. Tagged first, it is in the time of each stepped frame."""
        for steps in (True, False):
            log = []
            worst, total = wrapped_op_cost.evaluation_seconds(Context(log), steps, [Tagged(log), Tagged(log)])
            step = ("frame", 7) if steps else "update"
            self.assertEqual(log, ["tag", "tag", step, "tag", "tag", step])
            self.assertLessEqual(worst, total)


    def test_a_stepping_kind_is_timed_at_the_first_middle_and_last_frame(self):
        """S1-R5: a constraint keyed or driven to 0 influence at the current frame is timed at another."""
        log = []
        context = Context(log)

        def frame_set(frame):
            log.append(("frame", frame))
            context.scene.frame_current = frame
        context.scene.frame_set = frame_set
        context.scene.frame_current = 7
        worst, total = wrapped_op_cost.evaluation_seconds(context, True, [Tagged(log)], [1, 20, 40])
        self.assertEqual(log, ["tag", ("frame", 1), "tag", ("frame", 20), "tag", ("frame", 40), ("frame", 7)])
        self.assertEqual(context.scene.frame_current, 7)
        self.assertLessEqual(worst, total)

    def test_the_stepped_range_is_every_animation_the_stage_plays(self):
        from types import SimpleNamespace as N
        strip = N(frame_start=-10.0, frame_end=5.0)
        objects = [N(animation_data=N(action=Action(1, 40), nla_tracks=[])), N(animation_data=None),
                   N(animation_data=N(action=None, nla_tracks=[N(strips=[strip])]))]
        context = N(scene=N(frame_current=3))
        self.assertEqual(wrapped_op_cost.stepped_frames(context, objects), [-10, 15, 40])
        self.assertEqual(wrapped_op_cost.stepped_frames(context, objects[:1]), [1, 20, 40])
        self.assertEqual(wrapped_op_cost.stepped_frames(context, [N(animation_data=None)]), [3])


class Deadline(unittest.TestCase):
    """S1-R5: past its margin times its prediction a call stops at its next frame (the runner discards its stage)."""

    def test_a_stepping_loop_stops_at_its_deadline(self):
        with wrapped_op_cost.deadline(0.0):
            with self.assertRaises(wrapped_op_cost.DeadlinePassed):
                wrapped_op_cost.frame_check()
        self.assertGreater(wrapped_op_cost.passed(), 0.0)
        wrapped_op_cost.frame_check()   # Outside a call (the operator's menu): nothing.

    def test_no_deadline_never_stops(self):
        with wrapped_op_cost.deadline(None):
            wrapped_op_cost.frame_check()
        self.assertIsNone(wrapped_op_cost.passed())
        with wrapped_op_cost.deadline(60.0):
            wrapped_op_cost.frame_check()
        self.assertIsNone(wrapped_op_cost.passed())

    def test_the_operators_check_every_frame(self):
        root = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
        for name, loops in (("retarget.py", 1), ("root_motion.py", 2)):
            with self.subTest(module=name):
                self.assertEqual((root / name).read_text(encoding="utf-8").count("frame_check()"), loops)


class Probe(unittest.TestCase):
    def test_a_busy_script_thread_slows_the_probe(self):
        """S2-R5: a thread a script left running takes its share of the probe, as of the operator's Python work;
        the probe never fits inside one switch interval of its own. Checked by what the probe does, never by a
        wall-clock ratio: "busy 2.68 ms > 1.3 x quiet 3.33 ms" failed on a loaded Windows runner (W-25; machine_clock's
        W-5 class)."""
        import threading
        interval = sys.getswitchinterval()
        seen = []

        def work(loops):   # The probe's own workload, its switch interval read while it runs.
            seen.append(sys.getswitchinterval())
            return wrapped_op_cost._workload(loops)
        seconds, _factor = wrapped_op_cost._machine(work=work)
        seconds()
        # Every run of the workload hands the GIL over within a fraction of itself, and the interval comes back after.
        self.assertEqual(len(seen), 3)
        self.assertTrue(all(value <= wrapped_op_cost.PROBE_SWITCH_S for value in seen), seen)
        # Under a quarter of the workload's fastest run seen (about 0.9 ms, wrapped_op_cost.PROBE_SWITCH_S's note).
        self.assertLessEqual(wrapped_op_cost.PROBE_SWITCH_S, 0.0009 / 4)
        self.assertEqual(sys.getswitchinterval(), interval)

        stop, running, spun = threading.Event(), threading.Event(), [0]   # The spinner's rounds, counted.

        def spin():
            total = 0
            while not stop.is_set():
                for index in range(100):
                    total += index
                spun[0] += 1
                running.set()
        thread = threading.Thread(target=spin, daemon=True)
        thread.start()
        inside = []

        def counted(loops):   # The probe's own workload; the spinner's rounds counted inside the runs only.
            before = spun[0]
            total = wrapped_op_cost._workload(loops)
            inside.append(spun[0] - before)
            return total
        probe, _factor = wrapped_op_cost._machine(work=counted)
        try:
            self.assertTrue(running.wait(host_waits.CAP_S))   # Running before the first probe starts.
            for _ in range(5):
                probe()
        finally:
            stop.set()
            thread.join()
        # The other thread had turns inside the workload's runs. Not every run: the OS schedules the handover, and
        # one run can end before it comes ([0, 0, 166] on a Linux VM); the interval each run holds is checked above.
        self.assertEqual(len(inside), 15)
        self.assertGreater(sum(inside), 0, inside)
        self.assertEqual(sys.getswitchinterval(), interval)


class ProbeTiming(unittest.TestCase):
    def test_the_estimate_is_the_median_of_the_workload_runs_it_times(self):
        """W-25 sweep review: each run's own time, around the workload only, and the median of three (a fake clock
        the workload advances by a distinct duration each run)."""
        for runs, median in (((0.002, 0.009, 0.001), 0.002), ((0.009, 0.001, 0.004), 0.004),
                             ((0.003, 0.0035, 0.03), 0.0035)):   # Never the mean, the first or the last alone.
            now, steps = [0.0], iter(runs)

            def work(_loops):
                now[0] += next(steps)
            seconds, _factor = wrapped_op_cost._machine(clock=lambda: now[0], work=work)
            with self.subTest(runs=runs):
                self.assertAlmostEqual(seconds(), median)


class Prediction(unittest.TestCase):
    """The fixed work around every call is measured and charged, and the program's earlier operations count against
    the same turn."""

    LIVE = {"snapshot": 0.2, "ids": 0.05, "evaluation": 0.01, "timing": 0.02, "residency": 0.03, "probe": 0.004}
    COST = {"fixed": 0.05, "per_bone": 0.001, "per_frame": 0.002, "per_bone_frame": 0.0001, "reference_s": 1.0,
            "margin": 1.5}

    def test_the_prediction_adds_every_term(self):
        got = wrapped_op_cost.predict(self.COST, {"bones": 10, "frames": 100}, self.LIVE, 2.0)
        # The two claims after the boundary (the fit's ``_live_s`` charges the same); two evaluations after a stepping
        # call.
        around = 2 * 0.2 + 2 * 0.05 + 0.02 + 2 * 0.01 + 0.03 + 0.004
        self.assertAlmostEqual(got, around + 0.01 * 100 + 2.0 * (0.05 + 0.01 + 0.2 + 0.1))
        still = wrapped_op_cost.predict(self.COST, {"bones": 10, "frames": 0}, self.LIVE, 2.0)
        self.assertAlmostEqual(still, around - 0.01 + 2.0 * (0.05 + 0.01))   # One after a call that steps none.
        parts = wrapped_op_cost.terms(self.COST, {"bones": 10, "frames": 100}, self.LIVE, 2.0)
        self.assertAlmostEqual(parts["around_s"] + parts["frames_s"] + parts["operator_s"], got, places=3)

    def test_a_declared_price_is_added_unscaled(self):
        """A declaration's ``price`` (seconds on this machine) adds to the prediction as it is, whatever the factor,
        and is named in the terms a refusal reports."""
        base = wrapped_op_cost.predict(self.COST, {"bones": 10, "frames": 100}, self.LIVE, 2.0)
        priced = dict(self.LIVE, declared=3.5)
        for factor in (0.25, 2.0):
            with self.subTest(factor=factor):
                plain = wrapped_op_cost.predict(self.COST, {"bones": 10, "frames": 100}, self.LIVE, factor)
                self.assertAlmostEqual(wrapped_op_cost.predict(self.COST, {"bones": 10, "frames": 100}, priced,
                                                               factor) - plain, 3.5)
        self.assertAlmostEqual(wrapped_op_cost.predict(self.COST, {"bones": 10, "frames": 100}, priced, 2.0),
                               base + 3.5)
        self.assertEqual(wrapped_op_cost.terms(self.COST, {"bones": 10, "frames": 100}, priced, 2.0)["declared_s"], 3.5)

    def test_the_factor_is_measured_at_every_call_never_below_a_quarter(self):
        ticks = iter(range(1000))
        seconds, factor = wrapped_op_cost._machine(clock=lambda: next(ticks) * 0.001, work=lambda loops: None)
        self.assertEqual(factor(1.0)[0], 0.25)
        self.assertAlmostEqual(factor(0.0005)[0], 2.0)
        slow = iter(range(0, 100000, 10))   # The machine slows: the next admission sees it.
        _, factor = wrapped_op_cost._machine(clock=lambda: next(slow) * 0.001, work=lambda loops: None)
        self.assertAlmostEqual(factor(0.001)[0], 10.0)

    def test_rebinding_the_module_cannot_lower_the_factor(self):
        """S1-R4: the clock and workload are bound when the module loads; a script that rebinds the module's names
        (a fake clock, an empty workload) reaches neither, and nothing is cached for it to pin."""
        honest = wrapped_op_cost.machine_factor(1e-9)[0]
        saved = wrapped_op_cost.time, wrapped_op_cost._workload, wrapped_op_cost.workload_seconds
        try:
            wrapped_op_cost._workload = lambda loops: None
            wrapped_op_cost.workload_seconds = lambda: 1e-12
            wrapped_op_cost.time = type("Clock", (), {"perf_counter": staticmethod(lambda: 0.0)})
            self.assertGreater(wrapped_op_cost.machine_factor(1e-9)[0], 0.25)
            self.assertGreater(wrapped_op_cost.machine_factor(1e-9)[0], honest / 10)
        finally:
            wrapped_op_cost.time, wrapped_op_cost._workload, wrapped_op_cost.workload_seconds = saved

    def test_the_cost_shape_is_checked_at_registration(self):
        item = dict(wrapped_op_kinds.declaration("body_pose"))
        for broken in ({"per_bone": 1}, dict(item["cost"], per_bone=-1.0), dict(item["cost"], per_bone=1),
                       dict(item["cost"], reference_s=0.0), dict(item["cost"], margin=1.2)):
            with self.subTest(cost=broken), self.assertRaises(ValueError):
                wrapped_op_cost.check_cost(dict(item, cost=broken))
        for bound in ({"bone_frames": 5}, {"bones": 5}):   # A stack the grid never bounded is never admitted.
            with self.subTest(bound=bound), self.assertRaises(ValueError):
                wrapped_op_cost.check_cost(dict(item, input_bound=bound))

    def admit(self, item, live, spent):
        real = wrapped_op_cost.machine_factor   # This machine as fast as the fit machine.
        wrapped_op_cost.machine_factor = lambda reference: (1.0, 0.0)
        try:
            return wrapped_op_cost.admit(item, {"bones": 32, "frames": 0, "constraints": 0}, live, spent)
        finally:
            wrapped_op_cost.machine_factor = real

    def test_admission_charges_what_the_program_spent(self):
        item = wrapped_op_kinds.declaration("body_pose")
        live = dict(self.LIVE, timing=0.0, residency=0.0, probe=0.0)
        parts = self.admit(item, live, 0.0)
        self.assertLessEqual(parts["predicted_s"] * parts["margin"], wrapped_op_budget.TURN_BUDGET_S)
        with self.assertRaises(RefusalError) as caught:
            self.admit(item, live, wrapped_op_budget.TURN_BUDGET_S - 0.1)
        self.assertEqual(caught.exception.details["reason"], "PROGRAM_BUDGET")
        self.assertIn("fits in a program of its own", str(caught.exception))
        for spent in (0.0, 3.0):   # N3-R4: too long alone is TURN_BUDGET, whatever ran before.
            with self.subTest(spent=spent), self.assertRaises(RefusalError) as caught:
                self.admit(item, dict(live, snapshot=wrapped_op_budget.TURN_BUDGET_S), spent)
            self.assertEqual(caught.exception.details["reason"], "TURN_BUDGET")


class Deadline(unittest.TestCase):
    """The deadline protects the turn (r6/r7 S3): the margin or the slack share of the turn, whichever is more, never past
    what the turn has left; the same rule for every kind."""
    TURN = wrapped_op_budget.TURN_BUDGET_S
    SLACK = wrapped_op_cost.SLACK_SHARE * wrapped_op_budget.TURN_BUDGET_S

    def test_a_short_call_gets_the_slack_a_long_one_its_margin(self):
        short = wrapped_op_cost.deadline_seconds({"predicted_s": 0.03, "margin": 1.5}, 0.0)
        self.assertAlmostEqual(short, 0.03 + self.SLACK)
        long = wrapped_op_cost.deadline_seconds({"predicted_s": 4.0, "margin": 1.5}, 0.0)
        self.assertAlmostEqual(long, 6.0)

    def test_the_turn_left_clips_it(self):
        spent = self.TURN - 0.1   # Earlier operations and this call's own preparation.
        clipped = wrapped_op_cost.deadline_seconds({"predicted_s": 0.05, "margin": 1.5}, spent)
        self.assertAlmostEqual(clipped, 0.1)

    def test_no_deadline_when_admission_was_lifted(self):
        self.assertIsNone(wrapped_op_cost.deadline_seconds({"predicted_s": None, "margin": None}, 0.0))


if __name__ == "__main__":
    unittest.main()
