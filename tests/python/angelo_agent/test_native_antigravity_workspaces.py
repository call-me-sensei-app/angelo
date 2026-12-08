"""Each Antigravity launch's own id and workspace, and the home's settings trusting only the live launches' workspaces
(``antigravity_cli.launch_id``, ``antigravity_workspaces``). The model-facing server name stays "angelo" (coordinator
ruling, 2026-12-02: a random one cost ~1,800 input tokens per session); a foreign server is kept out by isolation."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import host_waits  # noqa: E402
import machine_clock  # noqa: E402
from angelo_agent import antigravity_cli as cli
from angelo_agent import antigravity_session as session
from angelo_agent import antigravity_workspaces as workspaces
from angelo_agent.antigravity_home import Unsafe

LISTED = ["angelo_create_cube", "angelo_inspect_scene"]


class Names(unittest.TestCase):
    def test_the_server_name_is_fixed_and_each_launch_has_its_own_random_id(self):
        """Coordinator ruling, 2026-12-02: a random server name cost ~1,800 input tokens per session, so the model
        reads "angelo"; each launch's workspace and lease still get their own id, which the model never sees."""
        self.assertEqual(cli.SERVER, "angelo")
        ids = {cli.launch_id() for _ in range(200)}
        self.assertEqual(len(ids), 200)
        for launch in ids:
            self.assertRegex(launch, r"\Aangelo[0-9a-f]{12}\Z")
            self.assertTrue(workspaces.NAME.match(launch))

    def test_the_allow_rule_is_angelos_server_only_and_only_while_a_launch_is_live(self):
        self.assertEqual(cli.settings([("/w", cli.launch_id())])["permissions"]["allow"], ["mcp(angelo/*)"])
        self.assertEqual(cli.settings([])["permissions"]["allow"], [])
        rule = re.compile(re.escape("mcp(angelo/*)").replace(re.escape("*"), ".*"))
        for other in ("angelo_angelo", "angelox", "angel"):
            self.assertFalse(rule.fullmatch("mcp(%s/create_cube)" % other), other)


class Leases(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="angelo home "))
        os.chmod(self.home, 0o700)
        self.addCleanup(lambda: __import__("shutil").rmtree(self.home, ignore_errors=True))

    def settings(self):
        return json.loads((self.home / ".gemini" / "antigravity-cli" / "settings.json").read_text("utf-8"))

    def open(self):
        lease = workspaces.open_launch(self.home, cli.launch_id())
        self.addCleanup(lambda: (lease.release(), lease.done.wait(host_waits.CAP_S)))
        return lease

    def end(self, lease):
        lease.release()
        self.assertTrue(lease.done.wait(host_waits.CAP_S))

    def hold_settings(self):
        """Another Angelo process holding the home's settings lock (its own open file: POSIX flock and Windows
        locking both conflict with this process's)."""
        folder = self.home / "launches"
        folder.mkdir(mode=0o700, exist_ok=True)
        descriptor = os.open(folder / "settings.lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        self.assertTrue(workspaces._try_lock(descriptor))
        held = [descriptor]

        def let_go():
            if held:
                workspaces._unhold(held.pop())
        self.addCleanup(let_go)
        return let_go

    def test_a_release_never_waits_for_another_process_and_is_bounded(self):
        """r38 SHOULD 2: a process's end can run on Angelo's UI thread; its release returns at once whatever another
        Angelo holds, finishes once that lets go, and a launch of this process meanwhile sees it live (ordering)."""
        first, second = self.open(), self.open()
        let_go = self.hold_settings()
        started = machine_clock.start(self)
        caller = threading.Thread(target=first.release)
        caller.start()
        caller.join(host_waits.CAP_S)
        self.assertFalse(caller.is_alive())
        started.assert_within(0.5)   # The caller's own wait: none (the work waits on its own thread).
        self.assertFalse(first.done.is_set())   # Still waiting for the other process, off the caller's thread.
        opened = []
        opener = threading.Thread(target=lambda: opened.append(workspaces.open_launch(self.home, cli.launch_id())))
        opener.start()
        time.sleep(0.2)   # window: the opener reaches the settings lock this test's other process holds.
        let_go()
        opener.join(host_waits.CAP_S)
        self.assertTrue(first.done.wait(host_waits.CAP_S))
        self.addCleanup(lambda: (opened[0].release(), opened[0].done.wait(host_waits.CAP_S)))
        self.assertEqual(sorted(self.settings()["trustedWorkspaces"]),
                         sorted(str(lease.workspace) for lease in (second, opened[0])))
        self.assertFalse(first.workspace.exists())

    def test_a_release_that_timed_out_is_pruned_by_the_next_launch(self):
        lease = self.open()
        let_go = self.hold_settings()
        with patch.object(workspaces, "LOCK_SECONDS", 0.3):
            lease.release()
            self.assertTrue(lease.done.wait(host_waits.CAP_S))
        self.assertTrue(lease.workspace.exists())   # Left as it was: the other process held the settings.
        self.assertIn(str(lease.workspace), self.settings()["trustedWorkspaces"])
        with patch.object(workspaces, "LOCK_SECONDS", 0.3), self.assertRaises(TimeoutError):
            workspaces.open_launch(self.home, cli.launch_id())   # A launch, too, waits only so long.
        let_go()
        later = self.open()
        self.assertEqual(self.settings()["trustedWorkspaces"], [str(later.workspace)])
        self.assertFalse(lease.workspace.exists())

    def test_a_launch_gets_a_new_empty_workspace_and_the_settings_allow_only_it(self):
        lease = self.open()
        self.assertEqual(lease.workspace, self.home / "workspaces" / lease.launch)
        self.assertEqual(os.listdir(lease.workspace), [])
        self.assertEqual(self.settings()["trustedWorkspaces"], [str(lease.workspace)])
        self.assertEqual(self.settings()["permissions"]["allow"], ["mcp(angelo/*)"])
        self.assertEqual(set(self.settings()["permissions"]["deny"]), set(cli.DENY))

    def test_overlapping_launches_keep_each_others_rules_and_an_ended_one_goes(self):
        first, second = self.open(), self.open()
        self.assertEqual(sorted(self.settings()["trustedWorkspaces"]),
                         sorted([str(first.workspace), str(second.workspace)]))
        self.end(first)
        self.assertEqual(self.settings()["trustedWorkspaces"], [str(second.workspace)])
        self.assertEqual(self.settings()["trustedWorkspaces"], [str(second.workspace)])
        self.assertFalse(first.workspace.exists())
        first.release()   # Once: a second end changes nothing.
        self.assertEqual(self.settings()["trustedWorkspaces"], [str(second.workspace)])
        self.end(second)
        self.assertEqual(self.settings()["permissions"]["allow"], [])

    def test_a_launch_whose_angelo_ended_without_releasing_is_pruned_by_the_next(self):
        crashed = self.open()
        workspaces._unhold(crashed._handle)   # Its process ended: the OS let its lock go, nothing else.
        crashed._handle = None
        crashed._released.acquire()   # Never released by this test's cleanup: as if its Angelo had died.
        crashed.done.set()
        later = self.open()
        self.assertEqual(self.settings()["trustedWorkspaces"], [str(later.workspace)])
        self.assertFalse(crashed.workspace.exists())
        self.assertFalse((self.home / "launches" / (crashed.launch + ".lock")).exists())

    def test_a_name_in_use_or_not_a_launch_name_is_refused(self):
        lease = self.open()
        with self.assertRaises(Unsafe):
            workspaces.open_launch(self.home, lease.launch)
        squatted = cli.launch_id()
        (self.home / "workspaces" / squatted).mkdir()
        (self.home / "workspaces" / squatted / "planted").write_text("x")
        with self.assertRaises(Unsafe):
            workspaces.open_launch(self.home, squatted)
        for bad in ("angelo", "angelo_angelo", "../angelo0123456789ab", "angelo0123456789AB"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                workspaces.open_launch(self.home, bad)
        self.assertEqual(self.settings()["trustedWorkspaces"], [str(lease.workspace)])

    def test_a_folder_that_is_not_a_live_launch_is_never_allowed(self):
        (self.home / "workspaces").mkdir(mode=0o700)
        for stray in ("angelo_angelo", "angelo", cli.launch_id()):   # The last: a launch name nobody holds.
            (self.home / "workspaces" / stray).mkdir()
        lease = self.open()
        self.assertEqual(self.settings()["trustedWorkspaces"], [str(lease.workspace)])
        self.assertEqual(sorted(os.listdir(self.home / "workspaces")), [lease.launch])


if __name__ == "__main__":
    unittest.main()
