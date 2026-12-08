# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""load_guard refuses heavy work beside another run's timed benchmark trial, and the runners and builds ask it first.

Three sessions on 2026-10-23 loaded the benchmark Mac during timed trials although their briefs forbade it: a loop
over 30 to 179 test files run one at a time, a Codex release build with a host suite, and one unittest call over 161
modules. On 2026-11-25/26 three more lanes, of unrelated work, ran host files there outside a slot (direct
``python -m unittest`` runs, a 49-file loop that a slot's lock overtook, about 40 and 45 files): rationed files and
``python -m unittest`` passed the guard. So on a machine that keeps a queue for its lock, every test process asks it
as it starts (``suite_isolation``) and is refused outside its slot, and a run stops when another run takes the lock.
Every case here uses a fake lock and queue (``ANGELO_BILLED_LOCK``, ``ANGELO_BILLED_ORDER``), never the machine's.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import io
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
import load_guard as guard  # noqa: E402
from host_test_policy import environment_skip, required_skip  # noqa: E402

HOLDER = "timed-trial-999999999"   # NAME-PID; no process has PID 999999999.
SCRIPT = "/queue tools/slot_run.zsh"   # A slot script path with a space: the refusal quotes it.


class LockCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lock = Path(folder.name) / "billed.lock"
        self.order = Path(folder.name) / "billed.order"   # No queue until queue(): a machine with the lock only.
        self.env = {guard.LOCK_ENV: str(self.lock), guard.ORDER_ENV: str(self.order), guard.SLOT_RUN_ENV: SCRIPT}

    def hold(self, owner=HOLDER):
        self.lock.mkdir()
        (self.lock / "owner").write_text(owner + "\n", encoding="utf-8")

    def queue(self):
        self.order.write_text("# queue\n%s  # a timed trial\n" % HOLDER.rsplit("-", 1)[0], encoding="utf-8")

    def check(self, files=None, env=None, now=1000000.0, ancestors=lambda: {4321, 4322}, typed=lambda: False):
        return guard.check(files, "test work", environ=self.env if env is None else env, now=now, ancestors=ancestors,
                           command="python3 run_host_tests.py test_native_x.py", typed=typed)


class CheckTests(LockCase):
    def test_no_lock_passes_and_writes_nothing(self):
        self.assertIsNone(self.check())
        self.assertIsNone(self.check(files=50))
        self.assertEqual(list(self.lock.parent.iterdir()), [])

    def test_heavy_work_is_refused_with_the_owner_and_the_ways_forward(self):
        self.hold()
        refusal = self.check()
        self.assertIn("Refused: test work", refusal)
        self.assertIn(HOLDER, refusal)
        self.assertIn(str(self.lock), refusal)
        self.assertIn("heavy work", refusal)
        self.assertIn("Never copy the owner token", refusal)

    def test_a_lock_whose_owner_is_not_written_yet_still_refuses(self):
        self.lock.mkdir()
        self.assertIn("not written yet", self.check())

    def test_the_holders_token_passes(self):
        self.hold()
        self.assertIsNone(self.check(env=dict(self.env, **{guard.TOKEN_ENV: HOLDER})))
        self.assertIsNotNone(self.check(env=dict(self.env, **{guard.TOKEN_ENV: "someone-else-1"})))

    def test_a_descendant_of_the_process_the_token_names_passes(self):
        self.hold("slot-4321-777")
        self.assertIsNone(self.check())
        self.assertIsNotNone(self.check(ancestors=lambda: {5000}))

    def test_pid_one_in_a_token_is_never_an_ancestor_match(self):
        self.hold("slot-1-0")
        self.assertIsNotNone(self.check(ancestors=lambda: {1, 0}))


class LightWorkTests(LockCase):
    def test_a_loop_of_single_files_is_refused_once_the_window_is_spent(self):
        self.hold()
        for index in range(guard.LIGHT_FILES):
            self.assertIsNone(self.check(files=1, now=1000000.0 + index), index)
        refusal = self.check(files=1, now=1000000.0 + guard.LIGHT_FILES)
        self.assertIn("a loop over test files is a suite", refusal)
        self.assertIn("%d test file(s) already ran" % guard.LIGHT_FILES, refusal)

    def test_one_call_over_many_modules_is_refused_at_once(self):
        self.hold()
        self.assertIsNotNone(self.check(files=guard.LIGHT_FILES + 1))
        self.assertIsNone(self.check(files=guard.LIGHT_FILES))

    def test_runs_older_than_the_window_no_longer_count(self):
        self.hold()
        self.assertIsNone(self.check(files=guard.LIGHT_FILES, now=1000000.0))
        self.assertIsNotNone(self.check(files=1, now=1000000.0 + guard.LIGHT_WINDOW - 1))
        self.assertIsNone(self.check(files=1, now=1000000.0 + guard.LIGHT_WINDOW + 1))

    def test_the_ledger_sits_beside_the_lock_and_skips_unreadable_lines(self):
        self.hold()
        ledger = guard.ledger_path(self.lock)
        ledger.write_text("garbage\n\n999\tx\n", encoding="utf-8")
        self.assertIsNone(self.check(files=3))
        self.assertEqual(ledger.parent, self.lock.parent)
        self.assertEqual(guard.recent_files(ledger, 1000000.0), 3)
        self.assertIn(HOLDER, ledger.read_text(encoding="utf-8").splitlines()[-1])


class QueuedMachineTests(LockCase):
    """A machine that keeps a queue for the lock: every test run goes through a slot of its own."""

    def setUp(self):
        super().setUp()
        self.queue()

    def test_a_single_file_is_refused_like_a_suite_with_the_owner_and_the_slot_command(self):
        self.hold()
        for files in (None, 1):
            with self.subTest(files=files):
                refusal = self.check(files=files)
                self.assertIn("Refused: test work", refusal)
                self.assertIn(HOLDER, refusal)
                self.assertIn(str(self.order), refusal)
                self.assertIn("zsh '%s' --name NAME --cap 15m --note" % SCRIPT, refusal)
                self.assertIn("-- python3 run_host_tests.py test_native_x.py\n", refusal)
                self.assertIn(os.getcwd(), refusal, "the folder the slot must start from")
                self.assertIn("Never copy the owner token", refusal)
        self.assertFalse(guard.ledger_path(self.lock).exists(), "nothing is rationed here")

    def test_a_free_lock_passes_and_writes_nothing(self):
        self.assertIsNone(self.check(files=1))
        self.assertIsNone(self.check())
        self.assertEqual(sorted(path.name for path in self.lock.parent.iterdir()), [self.order.name])

    def test_inside_the_holders_slot_it_passes(self):
        self.hold("slot-4321-777")
        self.assertIsNone(self.check(env=dict(self.env, **{guard.TOKEN_ENV: "slot-4321-777"}), ancestors=set))
        self.assertIsNone(self.check(files=1))   # A child of the slot script, PID 4321.
        self.assertIsNotNone(self.check(files=1, ancestors=lambda: {5000}))

    def test_the_maintainers_override_from_a_terminal_passes_and_is_logged(self):
        self.hold()
        env = dict(self.env, **{guard.OVERRIDE_ENV: "measuring the\tlock  myself"})
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertIsNone(self.check(files=1, env=env, typed=lambda: True))
        self.assertIn("OVERRIDE (measuring the lock myself)", said.getvalue())
        logged = self.lock.with_name(self.lock.name + ".overrides").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(logged), 1)
        stamp, pid, owner, what, reason, command = logged[0].split("\t")
        self.assertEqual((stamp, pid, owner, what, reason), ("1000000", str(os.getpid()), HOLDER, "test work",
                                                             "measuring the lock myself"))
        self.assertEqual(command, "python3 run_host_tests.py test_native_x.py")

    def test_the_override_is_ignored_without_a_terminal(self):
        self.hold()
        env = dict(self.env, **{guard.OVERRIDE_ENV: "an agent's own reason"})
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertIsNotNone(self.check(files=1, env=env))
        self.assertIn("is the maintainer's, typed in a terminal", said.getvalue())
        self.assertFalse(self.lock.with_name(self.lock.name + ".overrides").exists())

    def test_the_process_guard_asks_once_and_refuses_every_later_import(self):
        self.hold()
        self.addCleanup(setattr, guard, "_PROCESS", guard._PROCESS)
        guard._PROCESS, stream = None, io.StringIO()
        for _ in range(3):
            with self.assertRaises(SystemExit) as raised:
                guard.guard_process("host tests", stream=stream, environ=self.env, ancestors=set, typed=lambda: False)
            self.assertEqual(raised.exception.code, guard.REFUSED)
        self.assertEqual(stream.getvalue().count("Refused: host tests"), 1)

    def test_the_process_guard_passes_where_no_queue_is_kept(self):
        self.hold()
        self.order.unlink()
        self.addCleanup(setattr, guard, "_PROCESS", guard._PROCESS)
        guard._PROCESS = None
        guard.guard_process("host tests", environ=self.env, ancestors=set)   # run_host_tests.py rations there.
        self.assertEqual(guard._PROCESS, "")

    def test_a_run_that_went_ahead_stops_when_another_run_takes_the_lock(self):
        watch = guard.Watch("the rest of the run", environ=self.env, ancestors=set, typed=lambda: False)
        self.assertIsNone(watch.refusal())
        self.hold()
        refusal = watch.refusal()
        self.assertIn("Refused: the rest of the run", refusal)
        self.assertIn(HOLDER, refusal)
        self.assertIsNone(watch.refusal(), "said once, for that owner")

    def test_its_own_slot_is_never_stopped_and_a_machine_without_a_queue_never_is(self):
        self.hold("slot-4321-777")
        self.assertIsNone(guard.Watch("run", environ=self.env, ancestors=set).refusal())
        shutil.rmtree(self.lock)
        self.order.unlink()
        watch = guard.Watch("run", environ=self.env, ancestors=set)
        self.hold()
        self.assertIsNone(watch.refusal())


@unittest.skipIf(sys.platform == "win32", environment_skip("no ps on Windows; no machine there holds the lock"))
class SlotScriptTests(LockCase):
    def listing(self, text):
        return lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, stdout=text)

    def test_the_variable_names_it_first(self):
        self.assertEqual(guard.slot_script(self.env, self.lock, run=self.listing("")), SCRIPT)

    def test_the_holders_own_running_slot_script_is_preferred(self):
        env = {key: value for key, value in self.env.items() if key != guard.SLOT_RUN_ENV}
        mine, other = Path(self.lock.parent) / "b" / guard.SLOT_SCRIPT, Path(self.lock.parent) / "a" / guard.SLOT_SCRIPT
        for path in (mine, other):
            path.parent.mkdir()
            path.write_text("", encoding="utf-8")
        self.hold()
        (self.lock / "holder").write_text("200\tstart\tname\t%s\n" % HOLDER, encoding="utf-8")
        listing = (" 100 /bin/zsh %s --name x -- true\n 150 zsh slot_run.zsh --name relative\n"
                   " 180 /bin/zsh /gone/slot_run.zsh --name gone\n 200 /bin/zsh %s --name y -- true\n" % (other, mine))
        self.assertEqual(guard.slot_script(env, self.lock, run=self.listing(listing)), str(mine))
        self.assertEqual(guard.slot_script(env, self.lock, run=self.listing(listing.replace(" 200 ", " 201 "))),
                         str(other), "no holder among them: any running slot's script that exists")
        self.assertEqual(guard.slot_script(env, self.lock, run=self.listing(" 150 zsh slot_run.zsh\n")),
                         guard.SLOT_SCRIPT, "a relative path names no folder: the bare name")



class RunnerStopTests(LockCase):
    """run_host_tests.py asks the watch after every test: a slot that takes the lock stops the run there."""

    def test_no_later_test_starts(self):
        import run_host_tests as runner
        self.queue()
        ran, case = [], self

        def test(self):
            ran.append(type(self).__module__)
            if len(ran) == 1:
                case.hold()   # A slot takes the lock during the first file's test.
        first = type("First", (unittest.TestCase,), {"__module__": "test_native_first", "test_it": test,
                                                     "test_later": test})   # The same file's next test too.
        second = type("Second", (unittest.TestCase,), {"__module__": "test_native_second", "test_it": test})
        watch = guard.Watch("the rest of this run", environ=self.env, ancestors=set, typed=lambda: False)
        result_class = type("Watched", (runner.IsolatedResult,), {"watch": watch})   # As main sets it.
        stream = io.StringIO()
        with contextlib.redirect_stderr(stream):
            result = unittest.TextTestRunner(stream=stream, resultclass=result_class).run(
                unittest.TestSuite([first("test_it"), second("test_it")]))
        self.assertEqual(ran, ["test_native_first"])
        self.assertTrue(result.refused)
        self.assertIn("Refused: the rest of this run", stream.getvalue())


class NativeRunnerStopTests(LockCase):
    """run_native_suites.py asks the watch before every suite: a slot that takes the lock part-way through a GUI run
    starts no further suite (the suite already running ends as it would), and the run exits REFUSED."""

    def plan(self, name, serial=False):
        suite = type("Suite", (), {"name": name, "serial": serial, "kind": "gui"})()
        return {"suite": suite, "window": True, "log": Path(name + ".log"), "report": None, "qa": Path(name),
                "command": ["app", name]}

    def test_no_later_suite_starts_in_parallel_or_serial_order(self):
        import native_suite_process as process
        self.queue()
        started, case = [], self

        def run_plan(plan, launch, reports):
            started.append(plan["suite"].name)
            case.hold()   # A slot takes the lock while the first suite runs.
            return {"name": plan["suite"].name, "class": "gui", "mode": "gui", "status": "passed",
                    "duration_seconds": 1.0, "exit_code": 0, "reasons": []}
        self.addCleanup(setattr, process, "run_plan", process.run_plan)
        process.run_plan = run_plan
        watch = guard.Watch("the rest of this native suite run", environ=self.env, ancestors=set, typed=lambda: False)
        lines, stream = [], io.StringIO()
        plans = [self.plan("first"), self.plan("second"), self.plan("alone", serial=True)]
        with contextlib.redirect_stderr(stream):
            results = process.run_all(plans, 1, progress=lines.append, stop=watch.refusal)
        self.assertEqual(started, ["first"])
        self.assertEqual([item["status"] for item in results], ["passed", "refused", "refused"])
        self.assertIn("not started", results[1]["reasons"][0])
        self.assertEqual(stream.getvalue().count("Refused: the rest of this native suite run"), 1, stream.getvalue())
        self.assertIn(HOLDER, stream.getvalue())
        self.assertEqual(len(lines), 3, "every suite is accounted for in the progress lines")

    def test_the_run_exits_refused_and_says_which_suites_never_started(self):
        import native_suite_summary as summary_module
        results = [{"name": "first", "mode": "gui", "status": "passed", "duration_seconds": 1.0, "reasons": []},
                   {"name": "second", "mode": "gui", "status": "refused", "duration_seconds": 0.0,
                    "reasons": ["not started: another run took the lock"]}]
        summary = summary_module.summarize(results, [], {"jobs": 1, "output": "out"})
        self.assertFalse(summary["success"])
        self.assertEqual(summary["counts"]["refused"], 1)
        self.assertIn("1 refused", summary_module.human_summary(summary))
        import run_native_suites as runner
        self.assertEqual(runner.exit_status(summary, interrupted=False), guard.REFUSED)
        summary["suites"][1]["status"] = "failed"
        self.assertEqual(runner.exit_status(summary, interrupted=False), 1)


class AncestorTests(unittest.TestCase):
    def test_the_chain_walks_parents_up_to_pid_one(self):
        listing = " 1 0\n 10 1\n 20 10\n 30 20\n 99 1\n"
        run = lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, stdout=listing)  # noqa: E731
        self.assertEqual(guard.ancestor_pids(30, run=run), {30, 20, 10})

    def test_a_failing_ps_means_no_ancestors(self):
        def run(*args, **kwargs):
            raise OSError("no ps")
        self.assertEqual(guard.ancestor_pids(30, run=run), set())

    def test_this_process_is_its_own_first_ancestor(self):
        if sys.platform == "win32":
            self.skipTest(environment_skip("no ps on Windows; no machine there holds the lock"))
        self.assertIn(os.getpid(), guard.ancestor_pids())


class NeverShippedTests(unittest.TestCase):
    def test_the_guard_stays_in_the_source_tree(self):
        text = (ROOT / "source/creator/CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn('REGEX "/scripts/angelo$" EXCLUDE', text, "scripts/angelo is development tooling")
        shipped = text.split("set(ANGELO_RUNTIME_SCRIPTS", 1)[1].split(")", 1)[0].split()
        self.assertTrue(shipped)
        self.assertNotIn("load_guard.py", shipped)


class CommandLineTests(LockCase):
    def test_exit_status_and_message(self):
        stream = io.StringIO()
        self.assertEqual(guard.refused("build", stream=stream, environ=self.env), 0)
        self.hold()
        self.assertEqual(guard.refused("build", stream=stream, environ=self.env), guard.REFUSED)
        self.assertIn("Refused: build", stream.getvalue())

    def test_files_must_be_positive(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            guard.main(["host tests", "--files", "0"])


class EntryPointTests(LockCase):
    """The real entry points, run as a person or agent would, against a fake lock."""

    def run_entry(self, *command, cwd=ROOT, env=None):
        environ = {key: value for key, value in os.environ.items()
                   if key not in (guard.TOKEN_ENV, guard.OVERRIDE_ENV)}
        environ.update(self.env, **(env or {}))
        return subprocess.run(list(command), cwd=str(cwd), env=environ, capture_output=True, text=True, timeout=120)

    def assert_refused(self, result):
        self.assertEqual(result.returncode, guard.REFUSED, result.stdout + result.stderr)
        self.assertIn(HOLDER, result.stderr)

    def test_on_a_queued_machine_every_way_of_starting_a_host_file_is_refused_outside_the_slot(self):
        self.hold()
        self.queue()
        name = "test_native_qa_waits"
        for command in ([sys.executable, str(HERE / "run_host_tests.py"), name + ".py"],
                        [sys.executable, "-m", "unittest", name],
                        [sys.executable, str(HERE / (name + ".py"))]):
            with self.subTest(command=command[1:]):
                result = self.run_entry(*command, cwd=HERE)
                self.assert_refused(result)
                self.assertEqual(result.stderr.count("Refused: host tests"), 1, result.stderr)
                self.assertIn("-- " + shlex.join(command), result.stderr, "the same command, in a slot")
        inside = self.run_entry(sys.executable, str(HERE / "run_host_tests.py"), name + ".py",
                                env={guard.TOKEN_ENV: HOLDER})
        self.assertEqual(inside.returncode, 0, inside.stdout + inside.stderr)

    def test_the_whole_host_suite_is_refused_and_a_named_file_runs(self):
        self.hold()
        runner = str(HERE / "run_host_tests.py")
        self.assert_refused(self.run_entry(sys.executable, runner))
        too_many = ["test_native_qa_waits.py"] * (guard.LIGHT_FILES + 1)
        self.assert_refused(self.run_entry(sys.executable, runner, *too_many))
        # Exercise named admission with the small dependency-free wait helpers, not product size regressions.
        single = self.run_entry(sys.executable, runner, "tests/python/angelo_agent/test_native_qa_waits.py")
        self.assertEqual(single.returncode, 0, single.stdout + single.stderr)
        self.assertIn("OK", single.stderr)

    def test_an_unknown_file_is_a_usage_error_not_a_ration(self):
        self.hold()
        result = self.run_entry(sys.executable, str(HERE / "run_host_tests.py"), "nothing_here.py")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(guard.ledger_path(self.lock).exists())

    def test_native_suites_are_refused_but_listing_them_is_not(self):
        self.hold()
        runner = str(HERE / "run_native_suites.py")
        self.assert_refused(self.run_entry(sys.executable, runner, "--binary", sys.executable))
        self.assertEqual(self.run_entry(sys.executable, runner, "--list").returncode, 0)

    @unittest.skipIf(sys.platform == "win32", environment_skip("the build scripts are bash scripts for macOS"))
    def test_build_scripts_are_refused_first(self):
        bash = shutil.which("bash")
        if not bash or not shutil.which("python3"):
            self.skipTest(required_skip("needs bash and python3 on PATH"))
        self.hold()
        for script in ("build_native.sh", "build_release_macos.sh", "build_agent_runtime_macos.sh"):
            with self.subTest(script=script):
                self.assert_refused(self.run_entry(bash, str(ROOT / "scripts/angelo" / script), "fork", "out"))


if __name__ == "__main__":
    unittest.main()
