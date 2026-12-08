# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fab's Linux browser owners: /proc process facts, parentage proof, exact signals, Chrome install rules.

The parentage and signal models run on every system (stand-in rows); the /proc reads run on Linux against this test's
own child processes. No browser, display, network or account. Live Chrome evidence: fab_linux_live.py (doc/angelo/
fab.rst, "Linux").
"""
import suite_isolation  # noqa: F401
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import host_test_policy  # noqa: E402
import host_waits  # noqa: E402
if sys.platform == 'win32':   # Fab's Linux owners (and macOS's stand-ins): POSIX processes, Unix sockets, uids.
    raise unittest.SkipTest(host_test_policy.environment_skip("Fab's POSIX browser owners; Windows has its own"))
from angelo_agent import fab_browser_linux as linux, fab_browser_ownership as ownership  # noqa: E402
from angelo_agent import fab_browser_process as process_owner, platform_features  # noqa: E402
from angelo_agent import fab_browser_platform as platform_owner  # noqa: E402
from angelo_agent.fab_browser_ownership import OwnershipUnavailable  # noqa: E402

LINUX = sys.platform.startswith('linux')
PROGRAM, BUNDLE, PROFILE = '/opt/google/chrome/chrome', '/opt/google/chrome/', '/p/angelo-fab-x'


def row(pid, parent, start, *, group=10, program=PROGRAM, zombie=False):
    return dict(pid=pid, parent=parent, group=group, start=str(start), zombie=zombie, program=program)


class ParentageTests(unittest.TestCase):
    """The probed Chrome tree (2026-11-26, three distributions): a leader Angelo spawned, zygotes, GPU, utility and
    renderer helpers below it, and a crashpad handler Chrome detaches (parent 1, its own group) that names the
    profile (its database is there). Proof is the spawn pin and kernel parentage only (review MUST 3): no environment
    entry or argument proves anything."""

    def owner(self, rows, named=(11,), *, pinned=True):
        """``named``: processes whose arguments name the profile (the crashpad handler: its database is in it)."""
        self.rows = rows
        patches = [patch.object(ownership, '_linux', return_value=True),
                   patch.object(ownership, 'browser_bundle', return_value=BUNDLE),
                   patch.object(ownership, 'snapshot', side_effect=lambda deadline: dict(self.rows)),
                   patch.object(ownership, 'process', side_effect=lambda pid, deadline, **_: self.rows.get(pid)),
                   patch.object(linux, 'arguments', side_effect=lambda pid: (
                       ['x', '--database=' + PROFILE + '/Crash Reports'] if pid in named else ['x'])),
                   # A proved helper's pidfd, opened with its proof (modeled: fd 1000 + pid; never really closed).
                   patch.object(linux, 'open_exact', side_effect=lambda pid, row: 1000 + pid),
                   # Signal 0 through a held pidfd: whether the process it was opened on still runs.
                   patch.object(linux, 'send', side_effect=lambda fd, sig: self.running(fd - 1000)),
                   # A held pidfd turns readable when its process exits (zombie included).
                   patch.object(linux, 'exited', side_effect=lambda fd: not self.running(fd - 1000)),
                   patch('angelo_agent.fab_browser_ownership_linux._close')]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        owner = ownership.ProcessOwner(10, PROGRAM, PROFILE)
        if pinned:
            owner.proven[10] = owner.spawned = ownership.identity(rows[10])
        return owner

    def running(self, pid):
        return pid in self.rows and not self.rows[pid]['zombie'] and pid not in getattr(self, 'ended', ())

    def chrome(self):
        return {10: row(10, 1, 100), 11: row(11, 1, 101, group=11, program=BUNDLE + 'chrome_crashpad_handler'),
                12: row(12, 10, 102), 13: row(13, 12, 103), 14: row(14, 13, 104), 15: row(15, 10, 105),
                99: row(99, 1, 50, group=99)}   # 99: the person's own Chrome, same install, another profile.

    def pids(self, owner):
        return sorted(item['pid'] for item in owner.inspect(time.monotonic() + 5))

    def test_the_leader_is_pinned_only_as_the_program_angelo_launched(self):
        """Review 16549a8fe9b MUST 6 (a stated limit, made to fail closed): a leader that ran another program of the
        installation by its first read was pinned as that program; now the start is refused (START_FAILED, retry)."""
        owner = self.owner({10: row(10, 1, 100)}, pinned=False)
        exec_ed = row(10, os.getpid(), 100, program=BUNDLE + 'chrome_crashpad_handler')
        self.assertFalse(owner.pin_spawned(exec_ed))
        self.assertIsNone(owner.spawned)
        self.assertTrue(owner.pin_spawned(row(10, os.getpid(), 100)))
        self.assertEqual(owner.spawned, (10, '100', PROGRAM))

    def test_helpers_descending_from_the_pinned_leader_are_owned_and_the_crash_handler_is_only_waited_for(self):
        owner = self.owner(self.chrome())
        self.assertEqual(self.pids(owner), [10, 12, 13, 14, 15])
        self.assertEqual([item['pid'] for item in owner.waiting], [11])
        self.assertNotIn(11, owner.proven)
        self.assertNotIn(99, owner.proven, "another profile's Chrome is foreign: inspected, never signaled")

    def test_nothing_is_owned_without_the_spawn_pin(self):
        rows = self.chrome()
        with self.assertRaises(OwnershipUnavailable) as caught:
            self.owner(rows, pinned=False).inspect(time.monotonic() + 5)
        self.assertEqual(caught.exception.code, 'HELPER_OWNERSHIP_UNKNOWN')

    def test_a_proved_identity_stays_owned_after_its_parent_exits(self):
        owner = self.owner(self.chrome())
        owner.inspect(time.monotonic() + 5)
        self.rows = {10: self.rows[10], 14: row(14, 1, 104)}   # The zygote died; the renderer was reparented.
        self.assertEqual(self.pids(owner), [10, 14])

    def test_an_unproved_process_in_the_group_that_is_no_child_refuses(self):
        rows = self.chrome()
        rows[20] = row(20, 1, 120)   # Joined the leader's group (same session) without being its descendant.
        with self.assertRaises(OwnershipUnavailable) as caught:
            self.owner(rows).inspect(time.monotonic() + 5)
        self.assertEqual(caught.exception.code, 'HELPER_OWNERSHIP_UNKNOWN')

    def test_a_child_older_than_its_parent_or_outside_the_install_is_not_proved(self):
        for changed in (row(12, 10, 99), row(12, 10, 102, program='/usr/bin/python3')):
            with self.subTest(changed=changed):
                rows = self.chrome()
                rows[12] = changed
                with self.assertRaises(OwnershipUnavailable):
                    self.owner(rows).inspect(time.monotonic() + 5)

    def test_the_profile_argument_holds_when_chromium_rewrites_its_title(self):
        """Debian's Chromium rewrites its process title after start: one space-joined string replaces the arguments."""
        title = PROGRAM + ' --user-data-dir=' + PROFILE + ' --no-first-run --new-window https://www.fab.com/'
        cases = [([PROGRAM, '--user-data-dir=' + PROFILE, '--new-window'], True), ([title], True),
                 ([title + ' --user-data-dir=/elsewhere'], False), ([title.replace(PROFILE, PROFILE + '-2')], False),
                 ([PROGRAM, '--user-data-dir=' + PROFILE + '-2', '--x'], False), (None, None)]
        with patch.object(ownership, '_linux', return_value=True):
            for named, expected in cases:
                with self.subTest(named=named), patch.object(linux, 'arguments', return_value=named):
                    self.assertIs(ownership.profile_argument(10, PROFILE, time.monotonic() + 5), expected)

    def test_a_proved_pid_with_a_new_start_time_is_a_reused_pid(self):
        owner = self.owner(self.chrome())
        owner.inspect(time.monotonic() + 5)
        self.rows[13] = row(13, 12, 200)
        with self.assertRaises(OwnershipUnavailable) as caught:
            owner.inspect(time.monotonic() + 5)
        self.assertEqual(caught.exception.code, 'TRACKED_IDENTITY_CHANGED')

    def test_matching_arguments_and_a_copied_marker_give_a_process_outside_the_tree_no_signal(self):
        """Review MUST 3: a same-user process that copies Fab's old marker into its environment and names the profile
        exactly in its arguments, running a program of the installation, outside the spawned tree. Before 2.2.0 the
        marker proved it. Now it is waited for at most, and never signaled."""
        rows = self.chrome()
        rows[40] = row(40, 1, 140, group=40, program=BUNDLE + 'chrome')
        owner = self.owner(rows, named={11, 40})
        self.assertEqual(self.pids(owner), [10, 12, 13, 14, 15])
        self.assertEqual(sorted(item['pid'] for item in owner.waiting), [11, 40])
        with patch.object(linux, 'send') as send, patch('os.kill') as kill:
            with self.assertRaises(OwnershipUnavailable) as caught:
                owner._signal_owned(rows[40], signal.SIGKILL, time.monotonic() + 5)
            self.assertEqual(caught.exception.code, 'PID_UNPROVED')
            for sig in (signal.SIGTERM, signal.SIGKILL):
                for item in owner._observe(time.monotonic() + 5):
                    if item['pid'] != 10:
                        owner._signal_owned(item, sig, time.monotonic() + 5)
        self.assertNotIn(1040, [call.args[0] for call in send.call_args_list])
        kill.assert_not_called()

    def test_a_profile_user_started_before_the_leader_refuses(self):
        """Held out: the same claim from a process that already ran when Angelo started the browser is no helper of
        it at all: the drain refuses (the profile is kept for Disconnect) rather than wait for or signal it."""
        rows = self.chrome()
        rows[41] = row(41, 1, 60, group=41, program=BUNDLE + 'chrome')
        with self.assertRaises(OwnershipUnavailable) as caught:
            self.owner(rows, named={11, 41}).inspect(time.monotonic() + 5)
        self.assertEqual(caught.exception.code, 'HELPER_OWNERSHIP_UNKNOWN')

    def test_what_the_browser_launches_is_foreign_and_never_proved(self):
        """Break-it round 1, finding 1: an external handler (xdg-open and the app it starts) is in the leader's group.
        A program from outside the installation is never proved, signaled or a reason to refuse; an installation
        program started by it (the person's own Chrome as a handler) is no proved descendant and refuses."""
        rows = self.chrome()
        rows[30] = row(30, 10, 130, program='/usr/bin/thunderbird')     # A mailto handler.
        rows[31] = row(31, 30, 131, program='/usr/lib/thunderbird/thunderbird')
        owner = self.owner(rows)
        self.assertEqual(self.pids(owner), [10, 12, 13, 14, 15])
        self.assertNotIn(30, owner.proven)
        rows[32] = row(32, 30, 132)   # The person's own Chrome, started through the handler: same install.
        with self.assertRaises(OwnershipUnavailable) as caught:   # drain() signals only what inspect returns.
            self.owner(rows).inspect(time.monotonic() + 5)
        self.assertEqual(caught.exception.code, 'HELPER_OWNERSHIP_UNKNOWN')

    def test_an_exec_in_place_is_the_same_process_judged_by_its_new_program(self):
        owner = self.owner(self.chrome())
        owner.inspect(time.monotonic() + 5)
        self.rows[15] = row(15, 10, 105, program='/usr/bin/xdg-open')   # Same PID and start: an exec, not a reuse.
        self.assertEqual(self.pids(owner), [10, 12, 13, 14])
        with patch.object(linux, 'send') as send, self.assertRaises(OwnershipUnavailable):
            owner._signal_owned(row(15, 10, 105), signal.SIGTERM, time.monotonic() + 5)
        send.assert_not_called()

    def test_the_persons_own_chrome_is_not_even_a_candidate(self):
        from angelo_agent import fab_browser_ownership_linux
        owner = self.owner(self.chrome())
        self.assertNotIn(99, fab_browser_ownership_linux._candidates(owner, self.rows, time.monotonic() + 5))

    def test_helper_signals_go_through_the_descriptor_opened_with_their_proof(self):
        """Review d7e47a601cb MUST 2: the pidfd was opened at signal time, after the proof, so a PID recycled within
        the same start tick in between could be named. It is now opened as part of the proof and kept."""
        owner = self.owner(self.chrome())
        owner.inspect(time.monotonic() + 5)
        with patch.object(linux, 'send') as send, patch.object(linux, 'signal_exact') as by_pid:
            owner._signal_owned(self.rows[14], signal.SIGTERM, time.monotonic() + 5)
            send.assert_called_once_with(1014, signal.SIGTERM)
            with self.assertRaises(OwnershipUnavailable) as caught:
                owner._signal_owned(self.rows[99], signal.SIGTERM, time.monotonic() + 5)
            self.assertEqual(caught.exception.code, 'PID_UNPROVED')
            self.rows[14] = row(14, 13, 300)   # Its PID reused: the held descriptor still names the original.
            owner._signal_owned(row(14, 13, 104), signal.SIGTERM, time.monotonic() + 5)
            self.assertEqual(send.call_args_list[-1].args, (1014, signal.SIGTERM))
            by_pid.assert_not_called()
        self.assertEqual(sorted(owner._pidfds), [12, 13, 14, 15])
        from angelo_agent import fab_browser_ownership_linux
        fab_browser_ownership_linux.release(owner)
        self.assertEqual(owner._pidfds, {})

    def test_a_helper_without_an_exact_handle_is_only_waited_for(self):
        owner = self.owner(self.chrome())
        with patch.object(linux, 'open_exact', return_value=None):
            self.assertEqual(self.pids(owner), [10])
        self.assertEqual(sorted(item['pid'] for item in owner.waiting), [11, 12, 13, 14, 15])
        with patch.object(linux, 'send') as send, self.assertRaises(OwnershipUnavailable):
            owner._signal_owned(self.rows[14], signal.SIGTERM, time.monotonic() + 5)
        send.assert_not_called()

    def test_a_remembered_helper_whose_pid_moved_to_another_tree_never_gets_a_descriptor(self):
        """Review d15df002ae7 MUST 2: a helper whose pidfd open failed was still remembered as proved; the next pass
        seeded proof from that row, so an unrelated Chrome reusing its PID within the same start tick got a pidfd
        and a signal. Remembered rows now only count for waiting; a descriptor needs a live anchor in that pass."""
        owner = self.owner(self.chrome())
        with patch.object(linux, 'open_exact', side_effect=lambda pid, row: None if pid == 12 else 1000 + pid):
            self.assertEqual(self.pids(owner), [10, 15])
        self.assertEqual(sorted(item['pid'] for item in owner.waiting), [11, 12, 13, 14])
        self.rows[77] = row(77, 1, 40, group=77)                     # The person's own Chrome ...
        self.rows[12] = row(12, 77, 102, group=77)                   # ... now holds PID 12, same tick and program.
        for pid in (13, 14):
            del self.rows[pid]
        with patch.object(linux, 'open_exact', side_effect=lambda pid, row: 1000 + pid) as opened:
            owned = self.pids(owner)
        self.assertNotIn(12, owned)
        self.assertNotIn(12, [call.args[0] for call in opened.call_args_list], 'never opened from a remembered row')
        self.assertIn(12, [item['pid'] for item in owner.waiting], 'still waited for, as before')
        with patch.object(linux, 'send') as send, self.assertRaises(OwnershipUnavailable):
            owner._signal_owned(self.rows[12], signal.SIGTERM, time.monotonic() + 5)
        send.assert_not_called()

    def test_a_child_keeps_its_descriptor_only_while_its_parents_anchor_still_runs(self):
        """The parent's anchor is checked again after the child's row was read with its descriptor held, so that
        row's parent was that very process; a lost anchor takes its descendants' descriptors with it."""
        owner = self.owner(self.chrome())
        self.ended = set()

        def open_then_parent_ends(pid, row):
            if pid == 13:
                self.ended.add(12)   # Helper 12 exits while 13's row is being proved.
            return 1000 + pid
        with patch.object(linux, 'open_exact', side_effect=open_then_parent_ends):
            self.assertEqual(self.pids(owner), [10, 15])
        self.assertEqual(sorted(owner._pidfds), [15], 'the departed parent keeps no descriptor either')
        self.assertEqual(sorted(item['pid'] for item in owner.waiting), [11, 12, 13, 14])

    def test_a_leader_that_executed_another_program_anchors_nothing(self):
        """Review b44c1731c16 MUST 2: the leader seeded authority on its PID and start alone; after an exec in place
        into a foreign program it keeps both, and an installation process it starts could get a descriptor."""
        rows = self.chrome()
        owner = self.owner(rows)
        self.rows[10] = row(10, 1, 100, program='/usr/bin/other')
        with patch.object(linux, 'open_exact', side_effect=lambda pid, row: 1000 + pid) as opened, \
                self.assertRaises(OwnershipUnavailable):   # Its group's helpers are then unproved: the drain keeps it.
            owner.inspect(time.monotonic() + 5)
        opened.assert_not_called()
        self.assertEqual(getattr(owner, '_pidfds', None) or {}, {})

    def test_a_parent_that_executes_another_program_during_the_proof_gives_its_child_none(self):
        """Review 91a73cd70ae MUST 2: the parent's recheck after the child's open read only exit readiness, so an exec
        in place (same PID and start, another program) still anchored the child. Its facts are read again now."""
        owner = self.owner(self.chrome())

        def open_then_parent_execs(pid, row):
            if pid == 13:
                self.rows[12] = dict(self.rows[12], program=BUNDLE + 'chrome-sandbox')
            return 1000 + pid
        with patch.object(linux, 'open_exact', side_effect=open_then_parent_execs):
            owner.inspect(time.monotonic() + 5)
        self.assertNotIn(13, owner._pidfds)
        self.assertNotIn(14, owner._pidfds, 'nor its descendants')

    def test_a_leader_running_another_installation_program_anchors_nothing(self):
        rows = self.chrome()
        owner = self.owner(rows)
        self.rows[10] = row(10, 1, 100, program=BUNDLE + 'chrome-sandbox')   # Same folder, not what was spawned.
        with patch.object(linux, 'open_exact', side_effect=lambda pid, row: 1000 + pid) as opened:
            try:
                owner.inspect(time.monotonic() + 5)
            except OwnershipUnavailable:
                pass
        opened.assert_not_called()

    def test_a_parent_without_a_live_handle_gives_its_children_none(self):
        """Parents first: a child is opened only under a live anchor; never opened and then judged."""
        owner = self.owner(self.chrome())
        with patch.object(linux, 'open_exact', side_effect=lambda pid, row: None if pid == 12 else 1000 + pid) as opened:
            owner.inspect(time.monotonic() + 5)
        self.assertEqual(sorted(call.args[0] for call in opened.call_args_list), [12, 15])
        self.assertEqual(sorted(owner._pidfds), [15])

    def test_a_helper_now_running_an_unreadable_or_foreign_program_is_never_signaled(self):
        owner = self.owner(self.chrome())
        owner.inspect(time.monotonic() + 5)
        for program in ('', '/usr/bin/other'):
            with self.subTest(program=program), patch.object(linux, 'send') as send:
                self.rows[14] = row(14, 13, 104, program=program)
                owner._signal_owned(row(14, 13, 104), signal.SIGTERM, time.monotonic() + 5)
                send.assert_not_called()

    def test_every_drain_ending_closes_the_helpers_descriptors(self):
        """Review d15df002ae7 MUST 2: a managed shutdown that waited (wait_for_exit) and timed out kept them open."""
        owner = self.owner(self.chrome())
        owner.inspect(time.monotonic() + 5)
        self.assertEqual(sorted(owner._pidfds), [12, 13, 14, 15])
        with self.assertRaises(OwnershipUnavailable):
            owner.wait_for_exit(time.monotonic() - 1)
        self.assertEqual(owner._pidfds, {})
        owner.inspect(time.monotonic() + 5)
        with patch.object(owner, '_left', side_effect=OSError('inspection failed')), self.assertRaises(OSError):
            owner.wait_for_exit(time.monotonic() + 5)
        self.assertEqual(owner._pidfds, {})

    def test_the_leader_is_signaled_only_as_angelos_own_unreaped_child(self):
        rows = self.chrome()
        rows[10] = row(10, os.getpid(), 100, group=10)
        owner = self.owner(rows)
        with patch.object(linux, 'signal_exact') as exact:
            owner._signal_owned(rows[10], signal.SIGTERM, time.monotonic() + 5)
            exact.assert_called_once_with(10, '100', signal.SIGTERM, own_child=True)
            self.rows[10] = row(10, 1, 100, group=10)   # Reparented: no longer Angelo's child, so not that process.
            with self.assertRaises(OwnershipUnavailable) as caught:
                owner._signal_owned(rows[10], signal.SIGTERM, time.monotonic() + 5)
            self.assertEqual(caught.exception.code, 'PID_REUSED')


@unittest.skipUnless(LINUX, host_test_policy.environment_skip('/proc process facts are Linux'))
class ProcTests(unittest.TestCase):
    def child(self, *args, env=None):
        child = subprocess.Popen([sys.executable, '-c', 'import sys,time; time.sleep(30)', *args], env=env)
        self.addCleanup(lambda: (child.poll() is None and child.kill(), child.wait()))
        expected = [sys.executable, '-c', 'import sys,time; time.sleep(30)', *args]
        host_waits.until(lambda: linux.arguments(child.pid) == expected, what='the child has executed')
        return child

    def test_rows_carry_this_users_identity_and_real_program(self):
        child = self.child()
        found = linux.snapshot(time.monotonic() + 5)
        self.assertIn(os.getpid(), found)
        item = found[child.pid]
        self.assertEqual((item['parent'], item['zombie']), (os.getpid(), False))
        self.assertEqual(item['program'], os.path.realpath(sys.executable))
        self.assertEqual(linux.process(child.pid), item)
        self.assertIsNone(linux.process(1) if os.getuid() != 0 else None, "another user's process is not listed")

    def test_the_profile_is_an_argument_and_no_environment_is_read(self):
        child = self.child('--user-data-dir=' + PROFILE)
        self.assertFalse(hasattr(linux, 'marker_and_profile'), "no other process's environment is read (MUST 3)")
        self.assertIs(ownership.profile_argument(child.pid, PROFILE, time.monotonic() + 5), True)
        text = ownership.arguments_text([child.pid, 2 ** 22 + 7], time.monotonic() + 5)   # A gone PID is missing.
        self.assertEqual(list(text), [child.pid])
        self.assertIn('--user-data-dir=' + PROFILE, text[child.pid])

    def test_proc_from_another_pid_namespace_refuses_facts_and_signals(self):
        """Break-it round 1, finding 5: /proc of another PID namespace names other processes by these numbers."""
        self.assertTrue(linux.same_namespace())
        with patch.object(linux, 'same_namespace', return_value=False):
            with self.assertRaises(LookupError):
                linux.snapshot(time.monotonic() + 5)
            with self.assertRaises(LookupError):
                linux.process(os.getpid())
            with self.assertRaises(PermissionError):
                linux.signal_exact(os.getpid(), '1', 0)
            with patch.object(ownership, '_linux', return_value=True), self.assertRaises(OwnershipUnavailable):
                ownership.process(os.getpid(), time.monotonic() + 5)

    def test_an_exited_unreaped_child_is_a_zombie_and_a_reaped_one_is_gone(self):
        child = subprocess.Popen([sys.executable, '-c', 'pass'])
        host_waits.until(lambda: (linux.process(child.pid) or {}).get('zombie'), what='the child has exited')
        child.wait()
        self.assertIsNone(linux.process(child.pid))

    def test_exact_signal_refuses_a_different_start_and_signals_the_same_process(self):
        child = self.child()
        start = linux.process(child.pid)['start']
        with self.assertRaises(PermissionError):
            linux.signal_exact(child.pid, str(int(start) + 1), signal.SIGTERM)
        self.assertIsNone(child.poll())
        self.assertTrue(linux.signal_exact(child.pid, start, signal.SIGTERM))
        self.assertEqual(child.wait(host_waits.CAP_S), -signal.SIGTERM)
        self.assertFalse(linux.signal_exact(child.pid, start, signal.SIGTERM), 'gone (reaped): nothing signaled')

    def test_a_helpers_descriptor_names_only_the_process_its_proof_read(self):
        child = self.child()
        found = linux.process(child.pid)
        for opener in (None, 'native'):   # Blender's bundled Python has no os.pidfd_open: the system call.
            with self.subTest(opener=opener), patch.object(linux.os, 'pidfd_open', None, create=True) \
                    if opener is None else patch.object(linux.os, 'pidfd_open', getattr(os, 'pidfd_open', linux._pidfd_open), create=True):
                descriptor = linux.open_exact(child.pid, found)
                self.assertIsNotNone(descriptor)
                os.close(descriptor)
                self.assertIsNone(linux.open_exact(child.pid, dict(found, start=str(int(found['start']) + 1))))
        descriptor = linux.open_exact(child.pid, found)
        self.addCleanup(os.close, descriptor)
        self.assertTrue(linux.send(descriptor, signal.SIGTERM))
        self.assertEqual(child.wait(host_waits.CAP_S), -signal.SIGTERM)
        self.assertFalse(linux.send(descriptor, signal.SIGTERM), 'gone: nothing signaled')

    def test_a_descriptor_is_closed_when_its_recheck_fails_and_none_is_opened_without_a_sender(self):
        """Review d15df002ae7 MUST 2: the descriptor opened for a helper leaked when re-reading its row raised; and a
        Python without pidfd_send_signal opened descriptors it could never signal through."""
        import errno
        import signal as signals
        child = self.child()
        found = linux.process(child.pid)

        def open_descriptors():
            return len(os.listdir('/proc/self/fd'))
        before = open_descriptors()
        with patch.object(linux, 'process', side_effect=OSError(errno.EIO, 'modeled')), self.assertRaises(OSError):
            linux.open_exact(child.pid, found)
        self.assertEqual(open_descriptors(), before)
        with patch.object(signals, 'pidfd_send_signal', None, create=True):
            self.assertIsNone(linux.open_exact(child.pid, found))
        self.assertEqual(open_descriptors(), before)

    def test_a_pidfd_the_kernel_refuses_to_signal_through_is_never_kept(self):
        """Review b44c1731c16 MUST 2: a sender present in Python but denied by the kernel (ptrace or an LSM) made a
        helper look signalable until delivery failed; the open now probes it and keeps the helper passive."""
        import errno
        import signal as signals
        child = self.child()
        found = linux.process(child.pid)
        before = len(os.listdir('/proc/self/fd'))
        with patch.object(signals, 'pidfd_send_signal', side_effect=PermissionError(errno.EPERM, 'modeled')):
            self.assertIsNone(linux.open_exact(child.pid, found))
        self.assertEqual(len(os.listdir('/proc/self/fd')), before)
        descriptor = linux.open_exact(child.pid, found)
        self.addCleanup(os.close, descriptor)
        self.assertFalse(linux.exited(descriptor))
        child.kill()
        child.wait(host_waits.CAP_S)
        self.assertTrue(linux.exited(descriptor), 'readable once the process exited')

    def test_the_native_opener_failing_leaves_a_helper_only_waited_for(self):
        """Blender's bundled Python has no os.pidfd_open, so the system call itself is the opener there."""
        import errno
        child = self.child()
        found = linux.process(child.pid)
        for code in (errno.ENOSYS, errno.EMFILE, errno.EPERM):
            def refuse(pid, code=code):
                raise OSError(code, 'modeled')
            with self.subTest(errno=code), patch.object(linux.os, 'pidfd_open', None, create=True), \
                    patch.object(linux, '_pidfd_open', side_effect=refuse):
                self.assertIsNone(linux.open_exact(child.pid, found))
        self.assertIsNone(child.poll())

    def test_no_exact_handle_never_falls_back_to_a_bare_pid_signal(self):
        """Review MUST 2: without a pidfd (an old kernel, or descriptor pressure) the PID was signaled after the check,
        leaving a reuse window. Now a helper is never signaled then; only Angelo's own unreaped child is, where the
        kernel itself keeps its PID from reuse, and only when the kernel lacks pidfds (not under EMFILE)."""
        import errno
        child = self.child()
        start = linux.process(child.pid)['start']
        def failing(code):
            def opener(pid):
                raise OSError(code, 'modeled')
            return opener
        for code in (errno.EMFILE, errno.ENOSYS):
            with self.subTest(errno=code), patch.object(linux.os, 'pidfd_open', failing(code), create=True):
                with self.assertRaises(PermissionError):
                    linux.signal_exact(child.pid, start, signal.SIGTERM)
        with patch.object(linux.os, 'pidfd_open', failing(errno.EMFILE), create=True), self.assertRaises(PermissionError):
            linux.signal_exact(child.pid, start, signal.SIGTERM, own_child=True)
        self.assertIsNone(child.poll(), 'nothing was signaled')
        with patch.object(linux.os, 'pidfd_open', failing(errno.ENOSYS), create=True):
            self.assertTrue(linux.signal_exact(child.pid, start, signal.SIGTERM, own_child=True))
        self.assertEqual(child.wait(host_waits.CAP_S), -signal.SIGTERM)


class InstallTests(unittest.TestCase):
    def test_only_root_controlled_elf_programs_in_fixed_folders(self):
        with tempfile.TemporaryDirectory() as folder:
            fake = Path(folder) / 'chrome'
            fake.write_bytes(b'\x7fELF' + b'\0' * 60)
            fake.chmod(0o755)
            self.assertIsNone(linux.installed_program(folder, 'chrome'), 'a folder this user owns')
            (Path(folder) / 'link').symlink_to(fake)
            self.assertIsNone(linux.installed_program(folder, 'link'))
        self.assertIsNone(linux.browser_bundle('/tmp/chrome'))
        self.assertIsNone(linux.browser_bundle('/usr/bin/google-chrome'), 'the launcher script is never the program')
        for folder, name in linux.INSTALLS:
            self.assertTrue(folder.startswith(('/opt/', '/usr/lib')) and '/' not in name)

    def test_a_link_along_the_folder_counts_only_when_root_owns_it(self):
        """Review r1, F8: an ostree system's /opt is root's link to /var/opt; a person's link is never followed."""
        with tempfile.TemporaryDirectory() as folder:
            real = Path(folder) / 'real'
            real.mkdir()
            (Path(folder) / 'link').symlink_to(real)
            self.assertIsNone(linux._resolved_folder(str(Path(folder) / 'link')), 'a link this user owns')
            self.assertEqual(linux._resolved_folder(str(real)), os.path.realpath(real))

    def test_only_this_users_processes_count_toward_the_limit(self):
        names = [str(n) for n in range(2, 40)]
        with patch.object(linux.os, 'listdir', return_value=names), patch.object(linux, 'same_namespace', return_value=True), \
                patch.object(linux, 'MAX_PROCESSES', 5), \
                patch.object(linux, 'process', side_effect=lambda pid: row(pid, 1, pid) if pid % 10 == 0 else None):
            self.assertEqual(sorted(linux.snapshot(time.monotonic() + 5)), [10, 20, 30])
        with patch.object(linux.os, 'listdir', return_value=names), patch.object(linux, 'same_namespace', return_value=True), \
                patch.object(linux, 'MAX_PROCESSES', 2), \
                patch.object(linux, 'process', side_effect=lambda pid: row(pid, 1, pid) if pid % 10 == 0 else None):
            with self.assertRaises(LookupError):
                linux.snapshot(time.monotonic() + 5)

    @unittest.skipUnless(LINUX and os.path.isfile('/usr/bin/env'), host_test_policy.environment_skip(
        'a root-owned ELF program (/usr/bin/env) exists on Linux'))
    def test_a_root_owned_elf_program_passes(self):
        if os.stat('/usr/bin/env').st_uid != 0 or os.path.islink('/usr/bin/env'):
            self.skipTest(host_test_policy.environment_skip('/usr/bin/env is not a root-owned file here'))
        self.assertEqual(linux.installed_program('/usr/bin', 'env'), '/usr/bin/env')

    def test_linux_chrome_is_found_by_the_install_rule_and_never_vouched(self):
        with patch.object(process_owner.sys, 'platform', 'linux'), \
                patch.object(linux, 'chrome_program', return_value=PROGRAM), \
                patch.object(process_owner.owned_paths, 'vouch_program') as vouch:
            self.assertEqual(process_owner.chrome_program(), PROGRAM)
        vouch.assert_not_called()
        with patch.object(process_owner.sys, 'platform', 'linux'), patch.object(linux, 'chrome_program', return_value=None):
            with self.assertRaises(process_owner.BrowserUnavailable) as caught:
                process_owner.chrome_program()
        self.assertEqual(caught.exception.code, 'CHROME_REQUIRED')


class AdmissionTests(unittest.TestCase):
    """Break-it round 2, item 1: C's may_run keeps the facts it captured before the first script, so an in-place
    update (Keystone, weekly) or a late install was refused until a restart. Fab also admits what is verified now:
    Google's signature on macOS, the root-only installation on Linux."""

    def admitted(self, platform, may_run, verified):
        from angelo_agent import fab_browser_verdict   # Google's signature, the full check reused while unchanged.
        with patch.object(process_owner.sys, 'platform', platform), \
                patch.object(process_owner.owned_paths, 'may_run', return_value=may_run), \
                patch.object(linux, 'browser_bundle', return_value=BUNDLE if verified else None), \
                patch.object(fab_browser_verdict, 'google_signed', return_value=verified):
            return process_owner.program_admitted(PROGRAM)

    def test_what_may_run_admits_or_what_is_verified_now(self):
        for platform in ('linux', 'darwin'):
            with self.subTest(platform=platform):
                self.assertTrue(self.admitted(platform, True, False))
                self.assertTrue(self.admitted(platform, False, True))
                self.assertFalse(self.admitted(platform, False, False))
        self.assertFalse(self.admitted('win32', False, True))

    def test_the_refusal_says_what_happened(self):
        with patch.object(process_owner.sys, 'platform', 'darwin'):
            self.assertEqual(process_owner.refusal_for_unadmitted(), 'CHROME_UNVERIFIED')
        with patch.object(process_owner.sys, 'platform', 'linux'):
            self.assertEqual(process_owner.refusal_for_unadmitted(), 'CHROME_REQUIRED')

    def test_macos_finds_google_chrome_first_and_never_vouches_it(self):
        with patch.object(process_owner.sys, 'platform', 'darwin'), \
                patch.object(process_owner.Path, 'is_file', lambda path: True), \
                patch.object(process_owner.os, 'access', return_value=True), \
                patch.object(process_owner.owned_paths, 'vouch_program') as vouch:
            self.assertEqual(process_owner.chrome_program(), process_owner.MACOS_CHROME)
        vouch.assert_not_called()

    @unittest.skipUnless(LINUX, host_test_policy.environment_skip('the Linux browser start (posix_spawn, /proc)'))
    def test_an_unadmitted_program_is_refused_before_anything_starts(self):
        from angelo_agent import fab_browser_launch
        with tempfile.TemporaryDirectory() as folder:
            profile = Path(folder) / 'angelo-fab-browser-x'
            profile.mkdir(mode=0o700)   # Private, as allocate makes it: the start holds it (private_io).
            with patch.object(process_owner.private_roots, 'scratch_root', return_value=Path(folder)), \
                    patch.object(process_owner.private_roots, 'allocate', return_value=profile), \
                    patch.object(process_owner.private_roots, 'prune'), \
                    patch.object(process_owner, 'browser_bundle', return_value=BUNDLE), \
                    patch.object(process_owner.Path, 'is_file', return_value=True), \
                    patch.object(process_owner, 'write_record'), \
                    patch.object(process_owner, 'linux_display', return_value=(True, False)), \
                    patch.object(fab_browser_launch, 'program_admitted', return_value=False), \
                    patch.object(process_owner.os, 'posix_spawn') as spawn:
                with self.assertRaises(process_owner.BrowserUnavailable) as caught:
                    process_owner.BrowserProcess(program=PROGRAM)
        self.assertEqual(caught.exception.code, 'CHROME_REQUIRED')
        spawn.assert_not_called()


class SignatureTests(unittest.TestCase):
    """fab_browser_signature against a stand-in Security framework: the fixed requirement and flags, the verdict, and
    every object created released."""

    def run_check(self, validity, program='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'):
        from angelo_agent import fab_browser_signature as signature
        calls, released = {}, []

        class Foundation:
            def CFURLCreateFromFileSystemRepresentation(self, _allocator, path, size, directory):
                calls['url'] = (path, size, directory)
                return 101

            def CFStringCreateWithCString(self, _allocator, text, encoding):
                calls['requirement'] = (text, encoding)
                return 102

            def CFRelease(self, item):
                released.append(item)

        class Security:
            def SecStaticCodeCreateWithPath(self, url, flags, out):
                out._obj.value = 103
                return 0

            def SecRequirementCreateWithString(self, text, flags, out):
                out._obj.value = 104
                return 0

            def SecStaticCodeCheckValidity(self, code, flags, requirement):
                calls['check'] = (code, flags, requirement)
                return validity

        version = None if program.startswith(tempfile.gettempdir()) or '/var/' in program else (131, 0, 1, 2)
        # The version the validated signature seals (_signed_version); a temporary bundle's comes from its Info.plist.
        sealed = ((lambda *_code: signature.version(signature.application(program))) if version is None
                  else (lambda *_code: version))
        with patch.object(signature.sys, 'platform', 'darwin'), \
                patch.object(signature, '_frameworks', return_value=(Security(), Foundation())), \
                patch.object(signature, '_signed_version', side_effect=sealed), \
                patch.object(signature, '_code_flags', return_value=0x12000):   # Its own stand-in test: the verdict suite.
            verdict = signature.google_signed(program)
        return verdict, calls, released

    def test_google_signed_only_on_success_with_the_fixed_requirement(self):
        verdict, calls, released = self.run_check(0)
        self.assertTrue(verdict)
        self.assertEqual(calls['url'][0], b'/Applications/Google Chrome.app')
        self.assertIn(b'EQHXZ8M8AV', calls['requirement'][0])
        self.assertEqual(calls['check'], (103, (1 << 0) | (1 << 3) | (1 << 4), 104))
        self.assertEqual(sorted(released), [101, 102, 103, 104])
        verdict, _calls, released = self.run_check(-67050)   # errSecCSReqFailed: another signer.
        self.assertFalse(verdict)
        self.assertEqual(len(released), 4)

    def test_the_requirement_pins_chromes_identifier_developer_id_and_google(self):
        """Review final check, item 1: Chrome's identifier, Developer ID's intermediate and leaf markers, Google's team."""
        from angelo_agent import fab_browser_signature as signature
        for part in (b'identifier "com.google.Chrome"', b'anchor apple generic',
                     b'certificate 1[field.1.2.840.113635.100.6.2.6] exists',
                     b'certificate leaf[field.1.2.840.113635.100.6.1.13] exists',
                     b'certificate leaf[subject.OU] = "EQHXZ8M8AV"'):
            self.assertIn(part, signature.REQUIREMENT)
        self.assertEqual(signature.REQUIREMENT.count(b' and '), 4)

    def test_an_older_signed_chrome_than_the_floor_is_refused(self):
        """Review final check, item 1: a validly signed older Chrome swapped in (a downgrade) is refused."""
        import plistlib
        from angelo_agent import fab_browser_signature as signature
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder) / 'Google Chrome.app'
            (app / 'Contents' / 'MacOS').mkdir(parents=True)
            program = str(app / 'Contents' / 'MacOS' / 'Google Chrome')

            def install(version):
                with open(app / 'Contents' / 'Info.plist', 'wb') as handle:
                    plistlib.dump({'CFBundleShortVersionString': version}, handle)
            with patch.object(signature, '_floor', None):
                install('131.0.6778.86')
                self.assertEqual(signature.remember_installed(program), (131, 0, 6778, 86))
                install('132.0.1.2')
                self.assertTrue(self.run_check(0, program)[0], 'a newer verified version raises the floor')
                install('131.0.6778.86')
                self.assertFalse(self.run_check(0, program)[0], 'below the floor: a downgrade')
                install('not a version')
                self.assertFalse(self.run_check(0, program)[0])

    def test_the_running_leader_is_checked_with_the_same_requirement(self):
        """Review final check, item 2: SecCodeCopyGuestWithAttributes by PID, then SecCodeCheckValidity."""
        from angelo_agent import fab_browser_signature as signature
        calls, released = {}, []

        class Foundation:
            def CFNumberCreate(self, _allocator, kind, pointer):
                calls['pid'] = (kind, pointer._obj.value)   # byref(c_int32(pid))
                return 201

            def CFDictionaryCreate(self, _allocator, keys, values, count, *_callbacks):
                calls['attributes'] = (keys[0], values[0], count)
                return 202

            def CFStringCreateWithCString(self, _allocator, text, _encoding):
                calls['requirement'] = text
                return 203

            def CFRelease(self, item):
                released.append(item)

        class Security:
            def __init__(self, validity):
                self.validity = validity

            def SecCodeCopyGuestWithAttributes(self, host, attributes, flags, out):
                calls['guest'] = (host, attributes)
                out._obj.value = 204
                return 0

            def SecRequirementCreateWithString(self, text, flags, out):
                out._obj.value = 205
                return 0

            def SecCodeCheckValidity(self, code, flags, requirement):
                calls['check'] = (code, requirement)
                return self.validity
        import ctypes as C
        callbacks = C.c_char(0)
        for validity, expected in ((0, True), (-67050, False)):
            with self.subTest(validity=validity), patch.object(signature.sys, 'platform', 'darwin'), \
                    patch.object(signature, '_floor', None), \
                    patch.object(signature, '_signed_version', return_value=(131, 0, 1, 2)), \
                    patch.object(signature, '_frameworks', return_value=(Security(validity), Foundation())), \
                    patch.object(signature.C.c_void_p, 'in_dll', return_value=C.c_void_p(206)), \
                    patch.object(signature.C.c_char, 'in_dll', return_value=callbacks):
                released.clear()
                self.assertIs(signature.running_signed(4321), expected)
                self.assertEqual(calls['pid'], (3, 4321))
                self.assertEqual(calls['attributes'], (206, 201, 1))
                self.assertEqual(calls['requirement'], signature.REQUIREMENT)
                self.assertEqual(calls['check'], (204, 205))
                self.assertEqual(sorted(released), [201, 202, 203, 204, 205])
        self.assertFalse(signature.running_signed(1))

    def test_no_application_or_another_system_is_never_signed(self):
        from angelo_agent import fab_browser_signature as signature
        self.assertFalse(self.run_check(0, '/usr/bin/chrome')[0])
        with patch.object(signature.sys, 'platform', 'linux'):
            self.assertFalse(signature.google_signed('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'))


class EnvironmentTests(unittest.TestCase):
    def test_the_browser_gets_the_display_and_its_authority_and_no_session_bus(self):
        environ = dict(PATH='/usr/bin', HOME='/h', DISPLAY=':0', XAUTHORITY='/run/user/1/gdm/Xauthority',
                       WAYLAND_DISPLAY='wayland-0', XDG_RUNTIME_DIR='/run/user/1', DBUS_SESSION_BUS_ADDRESS='unix:x',
                       SSH_AUTH_SOCK='/s', XDG_SESSION_TYPE='wayland')
        with patch.object(process_owner.sys, 'platform', 'linux'):
            kept = process_owner.browser_environment(False, environ)
        self.assertEqual(kept, dict(PATH='/usr/bin', HOME='/h', DISPLAY=':0', XAUTHORITY='/run/user/1/gdm/Xauthority',
                                    WAYLAND_DISPLAY='wayland-0', XDG_RUNTIME_DIR='/run/user/1'))

    def test_the_browser_finds_programs_only_in_its_own_installation(self):
        """Break-it round 1, findings 1 and 4: no xdg-open on its PATH (no external handler starts) and
        no folder the person or a script can write."""
        kept = process_owner.linux_environment(dict(PATH='/home/p/.local/bin:/usr/bin', HOME='/h'), PROGRAM, '/p/x')
        self.assertEqual(kept['PATH'], '/opt/google/chrome')

    def test_the_crash_database_is_inside_the_private_profile(self):
        """Chrome on Linux keeps crash dumps in the person's own Chrome folder whatever --user-data-dir says."""
        kept = process_owner.linux_environment(dict(HOME='/h'), PROGRAM, '/p/x')
        self.assertEqual(kept['BREAKPAD_DUMP_LOCATION'], '/p/x/Crash Reports')

    def test_the_browser_reaches_no_session_bus(self):
        """Break-it round 1, finding 3: XDG_RUNTIME_DIR alone would lead libdbus to the person's bus."""
        kept = process_owner.linux_environment(dict(XDG_RUNTIME_DIR='/run/user/1'), PROGRAM, '/p/x')
        self.assertEqual(kept['DBUS_SESSION_BUS_ADDRESS'], 'disabled:')

    def test_x11_whenever_a_verified_display_exists_and_the_profile_keeps_its_own_keys_and_cache(self):
        self.assertEqual(process_owner.linux_arguments('/p/x', True),
                         ['--ozone-platform=x11', '--password-store=basic', '--disk-cache-dir=/p/x/Cache'])
        self.assertEqual(process_owner.linux_arguments('/p/x', False)[0], '--ozone-platform=wayland')

    def test_no_usable_display_refuses_before_the_browser_starts_with_a_clear_code(self):
        """Review r2, item 4: manual sign-in needs the verified X display; managed browsing either display."""
        refusal = process_owner.display_refusal
        self.assertIsNone(refusal((True, False), True, {}))
        self.assertIsNone(refusal((False, True), False, {}))
        self.assertEqual(refusal((False, True), True, {}), 'X11_DISPLAY_REQUIRED')
        self.assertEqual(refusal((False, True), True, dict(DISPLAY=':0')), 'DISPLAY_UNSAFE')
        self.assertEqual(refusal((False, False), False, dict(DISPLAY=':1')), 'DISPLAY_UNSAFE')
        self.assertEqual(refusal((False, False), False, {}), 'X11_DISPLAY_REQUIRED')
        # Review SHOULD: a named Wayland display that fails its checks is unsafe for managed browsing, not missing;
        # manual sign-in still needs X (XWayland) whatever Wayland says.
        self.assertEqual(refusal((False, False), False, dict(WAYLAND_DISPLAY='wayland-0')), 'DISPLAY_UNSAFE')
        self.assertEqual(refusal((False, False), True, dict(WAYLAND_DISPLAY='wayland-0')), 'X11_DISPLAY_REQUIRED')

    @unittest.skipUnless(LINUX, host_test_policy.environment_skip('Unix sockets for an absolute WAYLAND_DISPLAY'))
    def wayland_folder(self):
        import socket
        folder = tempfile.mkdtemp(prefix='wl-')
        self.addCleanup(lambda: (os.chmod(folder, 0o700), __import__('shutil').rmtree(folder)))
        os.chmod(folder, 0o700)
        server = socket.socket(socket.AF_UNIX)
        server.bind(os.path.join(folder, 'wl-0'))
        self.addCleanup(server.close)
        return folder

    def test_an_absolute_wayland_socket_must_be_this_users_in_a_private_folder(self):
        from angelo_agent import fab_browser_x11
        folder = self.wayland_folder()
        path = os.path.join(folder, 'wl-0')
        with patch.object(fab_browser_x11, 'verified', return_value=False):
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY=path)), (False, True))
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY=path + '-gone')), (False, False))
            os.chmod(folder, 0o755)
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY=path)), (False, False))
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY='a/b', XDG_RUNTIME_DIR=folder)),
                             (False, False), 'a relative name with a folder')

    def test_an_absolute_socket_never_carries_an_unverified_runtime_folder(self):
        """Review SHOULD (Wayland): an accepted socket forwarded XDG_RUNTIME_DIR unchecked."""
        from angelo_agent import fab_browser_x11
        folder, other = self.wayland_folder(), tempfile.mkdtemp(prefix='rt-')
        self.addCleanup(os.rmdir, other)
        path = os.path.join(folder, 'wl-0')
        with patch.object(fab_browser_x11, 'verified', return_value=False):
            os.chmod(other, 0o777)
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY=path, XDG_RUNTIME_DIR=other)),
                             (False, False))
            os.chmod(other, 0o700)
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY=path, XDG_RUNTIME_DIR=other)),
                             (False, True))

    @unittest.skipUnless(LINUX, host_test_policy.environment_skip('the Linux browser start (posix_spawn, /proc)'))
    def test_the_browser_is_refused_before_it_starts_without_a_usable_display(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = Path(folder) / 'angelo-fab-browser-x'
            profile.mkdir(mode=0o700)   # Private, as allocate makes it: the start holds it (private_io).
            with patch.object(process_owner.private_roots, 'scratch_root', return_value=Path(folder)), \
                    patch.object(process_owner.private_roots, 'allocate', return_value=profile), \
                    patch.object(process_owner.private_roots, 'prune'), \
                    patch.object(process_owner, 'browser_bundle', return_value=BUNDLE), \
                    patch.object(process_owner.Path, 'is_file', return_value=True), \
                    patch.object(process_owner, 'write_record'), \
                    patch.object(process_owner, 'linux_display', return_value=(False, False)), \
                    patch.dict(os.environ, {'DISPLAY': ''}), \
                    patch.object(process_owner.os, 'posix_spawn') as spawn:
                with self.assertRaises(process_owner.BrowserUnavailable) as caught:
                    process_owner.BrowserProcess(program=PROGRAM)
        self.assertEqual(caught.exception.code, 'X11_DISPLAY_REQUIRED')
        spawn.assert_not_called()

    def test_wayland_only_from_a_real_socket_in_this_users_private_runtime_folder(self):
        """Review SHOULD (Wayland): a relative name passed when the runtime folder was 0700, with no socket there."""
        from angelo_agent import fab_browser_x11
        folder = self.wayland_folder()
        with patch.object(fab_browser_x11, 'verified', return_value=False):
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY='wl-0', XDG_RUNTIME_DIR=folder)),
                             (False, True))
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY='wl-1', XDG_RUNTIME_DIR=folder)),
                             (False, False), 'no socket by that name')
            os.mkdir(os.path.join(folder, 'wl-2'))
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY='wl-2', XDG_RUNTIME_DIR=folder)),
                             (False, False), 'not a socket')
            os.chmod(folder, 0o755)
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY='wl-0', XDG_RUNTIME_DIR=folder)),
                             (False, False))
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY='wl-0', XDG_RUNTIME_DIR='rel')),
                             (False, False))

    def test_a_runtime_folder_under_a_folder_others_may_write_refuses(self):
        """Held out: checking the immediate folder alone missed a replaceable ancestor."""
        from angelo_agent import fab_browser_x11
        shared = tempfile.mkdtemp(prefix='shared-')
        self.addCleanup(lambda: __import__('shutil').rmtree(shared))
        runtime = os.path.join(shared, 'run')
        os.mkdir(runtime, 0o700)
        import socket
        server = socket.socket(socket.AF_UNIX)
        server.bind(os.path.join(runtime, 'wl-0'))
        self.addCleanup(server.close)
        os.chmod(shared, 0o777)   # Writable by everyone and not sticky: anyone could swap 'run' for their own.
        with patch.object(fab_browser_x11, 'verified', return_value=False):
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY='wl-0', XDG_RUNTIME_DIR=runtime)),
                             (False, False))
            os.chmod(shared, 0o700)
            self.assertEqual(process_owner.linux_display(dict(WAYLAND_DISPLAY='wl-0', XDG_RUNTIME_DIR=runtime)),
                             (False, True))


class PlatformTests(unittest.TestCase):
    def test_linux_uses_the_posix_owners(self):
        from angelo_agent.fab_browser_process import BrowserProcess
        from angelo_agent.fab_browser_profile import ProfileStore, ProfileLease
        from angelo_agent.fab_browser_download_file import Landing, CompletedFile
        self.assertTrue(platform_features.supported('fab_browser', 'linux'))
        with patch.object(platform_owner.sys, 'platform', 'linux'):
            self.assertEqual(platform_owner._platform_name(), 'linux')
            self.assertIs(platform_owner.browser_type(), BrowserProcess)
            self.assertEqual(platform_owner.profile_types()[:2], (ProfileStore, ProfileLease))
            self.assertEqual(platform_owner.file_types(), (Landing, CompletedFile))
        with patch.object(platform_owner.sys, 'platform', 'freebsd14'):
            with self.assertRaises(process_owner.BrowserUnavailable):
                platform_owner.browser_type()


if __name__ == '__main__':
    unittest.main()
