# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""test_blender_render_deadline's stack sample: started only by a hold that reaches its cap unfired, never waited on.

The suite holds Blender's main thread until a job's own break check fires. The 2.2.0 R2 Mac bake was held for the
whole cap and its check never fired; the same code passed on the next runs, so a hold that reaches its cap unfired now
starts ``/usr/bin/sample`` on Blender (``start_sample``), holds on while it records, and reports its outcome
(``sample_result``): the next such red names the wait. The suite's own code runs here, outside Blender, from its AST,
on a simulated clock with a fake sampler (that can fire the deadline while it records):

* a passing hold (fired early, just after the minimum hold, late, one poll before the cap) never starts a sampler;
* an unfired hold starts one sampler at the cap, recording for 2 s, and holds 3 s more; the check and the report take
  the cap's reading, even when the deadline fires while the sampler records (``hold_and_check``, which both of the
  suite's holds use, as its AST shows);
* nothing waits on the sampler: one still writing is left to finish and named as pending; another system, a sampler
  that cannot start, exits nonzero, writes nothing or an unreadable file is a note, never an error; an earlier run's
  file is never reported;
* the suite's own thresholds (HOLD_S, FIRE_CAP_S from its AST, with a budget given): a fire seen on the cap's own poll
  passes and never samples; the step function takes a hold's result only through hold_and_check and starts or reads
  no sample itself.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import subprocess
import tempfile
import types
import unittest
from pathlib import Path

SUITE = Path(__file__).resolve().with_name("test_blender_render_deadline.py")
NAMES = ("start_sample", "sample_result", "hold_main_thread", "hold_and_check")
CONSTANTS = ("SAMPLE_SECONDS", "HOLD_S", "FIRE_CAP_S")
STARTED = 1000.0
BUDGET = 6.0   # BUDGET_S comes from the add-on's job spec; the thresholds are the suite's own definitions on it.


def suite_threshold(name):
    namespace = {"BUDGET_S": BUDGET}
    node = next(node for node in ast.parse(SUITE.read_text(encoding="utf-8")).body
                if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(SUITE), "exec"), namespace)
    return namespace[name]


HOLD_S, FIRE_CAP_S = suite_threshold("HOLD_S"), suite_threshold("FIRE_CAP_S")
CHECK, STATE = "bake_stopped_by_its_own_break_check", "bake_fired_while_main_thread_held"


def suite_tree():
    return ast.parse(SUITE.read_text(encoding="utf-8"))


class FakeProcess:
    def __init__(self, code):
        self.code, self.killed = code, False

    def poll(self):
        return self.code

    def kill(self):
        self.killed = True


class Fixture:
    """The suite's hold, check and sample code with a simulated clock, a deadline that fires ``fire_at`` seconds after
    the job's start (None: never), and a fake ``subprocess.Popen``."""

    def __init__(self, test, platform="darwin", fire_at=None):
        nodes = [node for node in suite_tree().body if (isinstance(node, ast.FunctionDef) and node.name in NAMES)
                 or (isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in CONSTANTS)]
        found = sorted(getattr(node, "name", None) or node.targets[0].id for node in nodes)
        test.assertEqual(found, sorted(NAMES + CONSTANTS), "the suite's hold or sample code moved")
        folder = tempfile.TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        self.test, self.out, self.now, self.fire_at = test, Path(folder.name), STARTED, fire_at
        self.spawned, self.process, self.checks, self.unreadable = [], None, [], False
        self.behaviour = {"code": 0, "write": True, "error": None, "fire_while_recording": False, "finished": True}
        self.namespace = {
            "time": types.SimpleNamespace(time=lambda: self.now, sleep=lambda seconds: self.advance(seconds)),
            "_angelo_jobs": types.SimpleNamespace(deadline_fired=self.fired),
            "harness": types.SimpleNamespace(out=self.out, state={},
                                             check=lambda name, value: self.checks.append((name, value))),
            "subprocess": types.SimpleNamespace(Popen=self.popen, DEVNULL=subprocess.DEVNULL,
                                                SubprocessError=subprocess.SubprocessError),
            "sys": types.SimpleNamespace(platform=platform),
            "os": types.SimpleNamespace(getpid=lambda: 4242),
            "open": self.open,
            "BUDGET_S": BUDGET,
        }
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SUITE), "exec"), self.namespace)

    def advance(self, seconds):
        self.now += seconds
        if self.process is not None and self.behaviour["fire_while_recording"] and self.fire_at is None:
            self.fire_at = self.now - STARTED   # The job's check fires while the sampler records.

    def fired(self):
        return self.fire_at is not None and self.now - STARTED >= self.fire_at

    def popen(self, argv, **kwargs):
        self.spawned.append(argv)
        if self.behaviour["error"]:
            raise self.behaviour["error"]
        if self.behaviour["write"] is not None:
            Path(argv[argv.index("-file") + 1]).write_bytes(b"stacks" if self.behaviour["write"] else b"")
        self.process = FakeProcess(self.behaviour["code"] if self.behaviour["finished"] else None)
        return self.process

    def open(self, path, mode="r"):
        if self.unreadable:
            raise PermissionError(13, "Permission denied", str(path))
        return open(path, mode)

    def hold_and_check(self):
        return self.namespace["hold_and_check"]({"started": STARTED}, "bake", CHECK, STATE)

    @property
    def state(self):
        return self.namespace["harness"].state


class RenderDeadlineSampleTests(unittest.TestCase):
    def test_a_passing_hold_never_starts_a_sampler(self):
        for fire_at in (3, HOLD_S + 0.5, 60, FIRE_CAP_S - 0.05, FIRE_CAP_S):   # The last: seen on the cap's own poll.
            with self.subTest(fire_at=fire_at):
                fixture = Fixture(self, fire_at=fire_at)
                held = fixture.hold_and_check()
                self.assertEqual(fixture.spawned, [])
                self.assertEqual(fixture.checks, [(CHECK, True)])
                self.assertIs(fixture.state[STATE], True)
                self.assertNotIn("bake_sample", fixture.state)
                self.assertGreaterEqual(held, max(fire_at, HOLD_S))
                self.assertLess(held, max(fire_at, HOLD_S) + 0.1, "released at the first poll that sees the fire")

    def test_an_unfired_hold_starts_one_sampler_at_its_cap_and_holds_while_it_records(self):
        fixture = Fixture(self)
        held = fixture.hold_and_check()
        self.assertEqual(len(fixture.spawned), 1)
        argv = fixture.spawned[0]
        self.assertEqual(argv[:3], ["/usr/bin/sample", "4242", "2"], "2 s of stacks of Blender's own process")
        self.assertEqual(Path(argv[4]).parent, fixture.out)
        self.assertEqual(fixture.checks, [(CHECK, False)])
        self.assertIs(fixture.state[STATE], False)
        self.assertEqual(fixture.state["bake_sample"], Path(argv[4]).name)
        self.assertGreaterEqual(held, FIRE_CAP_S + 3.0, "held on while the sampler records, counted")
        self.assertLess(held, FIRE_CAP_S + 3.1)

    def test_a_fire_while_the_sampler_records_does_not_turn_the_failure_into_a_pass(self):
        fixture = Fixture(self)
        fixture.behaviour["fire_while_recording"] = True
        fixture.hold_and_check()
        self.assertTrue(fixture.fired(), "the deadline did fire while it recorded")
        self.assertEqual(fixture.checks, [(CHECK, False)], "the cap's reading decides the check")
        self.assertIs(fixture.state[STATE], False)

    def test_notes_instead_of_a_sample(self):
        cases = [
            ("linux", {}, "no stack sample: not macOS", False),
            ("win32", {}, "no stack sample: not macOS", False),
            ("darwin", {"error": FileNotFoundError(2, "No such file", "/usr/bin/sample")}, "no stack sample: ", True),
            ("darwin", {"finished": False}, "stack sample still being written: bake-sample-4242.txt", True),
            ("darwin", {"code": 1}, "no stack sample: sample exited 1", True),
            ("darwin", {"write": False}, "no stack sample: sample wrote nothing", True),
            ("darwin", {"write": None}, "no stack sample: ", True),   # No file at all.
        ]
        for platform, behaviour, note, spawned in cases:
            with self.subTest(platform=platform, behaviour=behaviour):
                fixture = Fixture(self, platform=platform)
                fixture.behaviour.update(behaviour)
                fixture.hold_and_check()
                self.assertTrue(fixture.state["bake_sample"].startswith(note), fixture.state["bake_sample"])
                self.assertEqual(bool(fixture.spawned), spawned)
                self.assertEqual(fixture.checks, [(CHECK, False)])
                if behaviour.get("finished") is False:
                    self.assertFalse(fixture.process.killed, "a sampler still writing is left to finish")

    def test_an_unreadable_sample_is_a_note(self):
        fixture = Fixture(self)
        fixture.unreadable = True
        fixture.hold_and_check()
        self.assertTrue(fixture.state["bake_sample"].startswith("no stack sample: "), fixture.state["bake_sample"])

    def test_an_earlier_runs_file_is_never_reported(self):
        fixture = Fixture(self)
        (fixture.out / "bake-sample-4242.txt").write_text("an earlier run's stacks", encoding="utf-8")
        fixture.behaviour["write"] = None   # This run's sampler writes nothing.
        fixture.hold_and_check()
        self.assertTrue(fixture.state["bake_sample"].startswith("no stack sample: "), fixture.state["bake_sample"])

    def test_both_holds_report_and_check_through_hold_and_check(self):
        step = next(node for node in suite_tree().body if isinstance(node, ast.FunctionDef) and node.name == "step")
        calls = [node for node in ast.walk(step) if isinstance(node, ast.Call)]
        holds = sorted(tuple(arg.value for arg in node.args[1:]) for node in calls
                       if getattr(node.func, "id", None) == "hold_and_check")
        self.assertEqual(holds, sorted([
            ("bake", "bake_stopped_by_its_own_break_check", "bake_fired_while_main_thread_held"),
            ("still", "the_jobs_own_break_check_stopped_it_while_the_main_thread_was_held",
             "fired_while_main_thread_held")]))
        names = {node.args[0].value for node in calls if getattr(node.func, "id", None) == "check" and node.args
                 and isinstance(node.args[0], ast.Constant)}
        self.assertFalse(names & {holds[0][1], holds[1][1]}, "step checks a hold's result only through hold_and_check")
        direct = {"hold_main_thread", "start_sample", "sample_result"}
        self.assertFalse([node.func.id for node in calls if getattr(node.func, "id", None) in direct],
                         "step starts, reads or holds for a sample only through hold_and_check")


if __name__ == "__main__":
    unittest.main()
