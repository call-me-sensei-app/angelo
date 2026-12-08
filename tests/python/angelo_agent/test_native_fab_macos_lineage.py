# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""macOS Fab browser ownership from kernel facts alone (review MUST 3).

The leader is proved by Angelo's own spawn and helpers by parentage; no environment entry, argument or group proves
anything. Modeled rows only (no OS reads, no signals, no browser) on every platform; KernelFactsTests reads macOS's
real kernel facts.
"""
import suite_isolation  # noqa: F401

import ctypes
import errno
import os
from pathlib import Path, PurePosixPath
import posixpath
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
from angelo_agent import fab_browser_ownership as owned
from angelo_agent import fab_browser_macos_procs as procs

from host_test_policy import environment_skip  # noqa: E402
import host_waits  # noqa: E402

BUNDLE = '/Applications/LineageFixture.app/Contents/'
CHROME = BUNDLE + 'MacOS/Chrome'
HELPER = BUNDLE + 'Frameworks/Chrome Framework.framework/Helpers/Chrome Helper.app/Contents/MacOS/Chrome Helper'
PROFILE = '/private/fixture-lineage-profile'
LEADER = 801
T0, LATER, EARLIER = '1795692750000000', '1795692751000000', '1795692749999999'   # The kernel's start, in µs.
CRASHPAD = BUNDLE + 'Frameworks/Chrome Framework.framework/Helpers/chrome_crashpad_handler'


def row(pid, parent, *, group=LEADER, start=T0, program=HELPER, zombie=False):
    return dict(pid=pid, parent=parent, group=group, start=start, program=program, zombie=zombie)


def leader_row(**fields):
    return row(LEADER, os.getpid(), **{'program': CHROME, **fields})


class Clock:
    """A drain's clock: sleeping advances it, so an 8-second drain runs at once."""
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Facts:
    """Snapshots and argument text: a ``named`` process's arguments mention the profile, though not as an exact
    ``--flag=PROFILE`` (that one is waited for: give it in ``arguments``); ``arguments`` overrides."""
    def __init__(self, rows, named=(), arguments=None):
        self.rows, self.named = {item['pid']: item for item in rows}, set(named)
        self.arguments = arguments or {}

    def arguments_text(self, pids, deadline):
        # Readable argv and a readable kernel executable are independent observations.
        return {pid: self.arguments.get(pid, 'fixture-command' + (' --note ' + PROFILE if pid in self.named else ''))
                for pid in pids}

    def snapshot(self, deadline):
        return dict(self.rows)


class FixturePosixPath(PurePosixPath):
    def resolve(self):
        # Synthetic kernel paths have no on-disk symlinks to resolve.
        return PurePosixPath(posixpath.normpath(self))


class LineageTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(owned, 'Path', FixturePosixPath))
        # Signal delivery is mocked below. Supply Darwin's signal values on every host.
        self.enterContext(patch.object(owned, 'signal', SimpleNamespace(SIGTERM=15, SIGKILL=9)))
        # The macOS owner's rules on every host (Linux's have their own tests: test_native_fab_linux_owners).
        self.enterContext(patch.object(owned, '_linux', return_value=False))

    def owner(self, *, pinned=True):
        owner = owned.ProcessOwner(LEADER, CHROME, PROFILE)
        if pinned:
            self.assertTrue(owner.pin_spawned(leader_row()))
        return owner

    def run_inspect(self, owner, facts):
        with patch.object(owned, 'snapshot', facts.snapshot), \
                patch.object(owned, 'process', lambda pid, deadline: facts.snapshot(deadline).get(pid)), \
                patch.object(owned, 'arguments_text', facts.arguments_text):
            return owner.inspect(owned.time.monotonic() + 8)

    def test_spawn_pin_needs_the_leader_as_our_child_running_the_bundle(self):
        owner = self.owner(pinned=False)
        for refused in (row(LEADER + 1, os.getpid(), program=CHROME), row(LEADER, 1, program=CHROME),
                        leader_row(program='/usr/bin/other'), leader_row(zombie=True), None):
            with self.subTest(row=refused):
                self.assertFalse(owner.pin_spawned(refused))
                self.assertEqual(owner.proven, {})
        self.assertTrue(owner.pin_spawned(leader_row()))
        self.assertEqual(owner.proven, {LEADER: owned.identity(leader_row())})

    def test_cleanup_recheck_pins_only_the_original_unreaped_child(self):
        owner = self.owner(pinned=False)
        unavailable = owned.OwnershipUnavailable('Browser helper inspection unknown')
        with patch.object(owned, 'time', Clock()), \
                patch.object(owned, 'process', side_effect=[unavailable, leader_row()]) as probe:
            with self.assertRaises(owned.OwnershipUnavailable):
                owner.pin_for_cleanup(LEADER + 1)
            self.assertEqual(owner.pin_for_cleanup(LEADER), owned.identity(leader_row()))
        self.assertEqual([call.args[0] for call in probe.call_args_list], [LEADER, LEADER])
        self.assertEqual(owner.proven, {LEADER: owned.identity(leader_row())})

    def test_exited_cleanup_pin_requires_the_exact_child_and_stays_wait_only(self):
        owner = self.owner(pinned=False)
        exited = leader_row(program='', zombie=True)
        for refused in (None, dict(exited, parent=1), dict(exited, group=LEADER + 1)):
            with self.subTest(row=refused), patch.object(owned, 'process', return_value=refused):
                with self.assertRaisesRegex(owned.OwnershipUnavailable, 'Refusing unproved browser PID'):
                    owner.pin_for_cleanup(LEADER)
        with patch.object(owned, 'process', return_value=exited):
            self.assertIsNone(owner.pin_for_cleanup(LEADER))
        self.assertIsNone(owner.spawned)
        self.assertEqual(owner.proven, {})
        self.assertFalse(owner.pin_spawned(leader_row()))
        with self.assertRaisesRegex(owned.OwnershipUnavailable, 'Refusing reused browser PID'):
            self.run_inspect(owner, Facts([dict(exited, start=LATER)]))

    def test_unreadable_program_is_ignorable_only_with_earlier_unrelated_kernel_facts(self):
        foreign = row(920, 1, group=920, start=EARLIER, program=None)
        for observed, named, allowed in ((foreign, False, True), (foreign, True, False),
                                         (dict(foreign, group=LEADER), False, False),
                                         (dict(foreign, start=LATER), False, False)):
            with self.subTest(observed=observed, named=named):
                facts = Facts([leader_row(), observed], named={920} if named else set())
                owner = self.owner()
                with patch.object(owned, 'snapshot', facts.snapshot), \
                        patch.object(owned, 'process', lambda pid, deadline, **kwargs: facts.rows.get(pid)), \
                        patch.object(owned, 'arguments_text', facts.arguments_text):
                    if allowed:
                        self.assertEqual(owner.inspect(owned.time.monotonic() + 8), [leader_row()])
                    else:
                        with self.assertRaisesRegex(owned.OwnershipUnavailable, 'inspection unknown'):
                            owner.inspect(owned.time.monotonic() + 8)
                self.assertNotIn(920, owner.proven)

    def test_pid_only_and_blank_arguments_cannot_clear_an_unreadable_program(self):
        foreign = row(920, 1, group=920, start=EARLIER, program=None)
        rows = {LEADER: leader_row(), 920: foreign}
        for line in ('920', ' 920 \t '):
            with self.subTest(line=line), patch.object(owned, '_run', return_value=f'{LEADER} {CHROME}\n{line}\n'), \
                    patch.object(owned, 'snapshot', return_value=rows), \
                    patch.object(owned, 'process', side_effect=lambda pid, deadline, **kwargs: rows.get(pid)):
                deadline = owned.time.monotonic() + 8
                self.assertEqual(owned.arguments_text(set(rows), deadline), {LEADER: CHROME})
                with self.assertRaisesRegex(owned.OwnershipUnavailable, 'inspection unknown'):
                    self.owner().inspect(deadline)

    def test_pinned_leader_and_its_helpers_are_owned_without_a_marker(self):
        later = LATER
        facts = Facts([leader_row(), row(802, LEADER, start=later), row(803, 802, start=later),
                       row(804, 802, start=later, group=804),   # A helper in a group of its own (crashpad-like).
                       row(901, 900, group=900, program=CHROME)],   # The person's own Chrome: never owned.
                      named={LEADER, 804})
        owner = self.owner()
        self.assertEqual([item['pid'] for item in self.run_inspect(owner, facts)], [LEADER, 802, 803, 804])
        self.assertEqual(set(owner.proven), {LEADER, 802, 803, 804})

    def test_proved_helper_stays_proved_after_reparenting_to_launchd(self):
        later = LATER
        owner = self.owner()
        self.run_inspect(owner, Facts([leader_row(), row(802, LEADER, start=later)]))
        facts = Facts([row(802, 1, start=later)], named={802})   # The leader exited first.
        self.assertEqual([item['pid'] for item in self.run_inspect(owner, facts)], [802])

    def test_unproved_browser_processes_refuse(self):
        earlier = EARLIER
        cases = {
            'leader never pinned': (False, [leader_row()]),
            'helper older than its parent (a reused PID)': (True, [leader_row(), row(802, LEADER, start=earlier)]),
            'child running a program outside the bundle': (True, [leader_row(), row(802, LEADER, program='/bin/sh')]),
            'orphan naming the profile, never seen with a parent': (True, [leader_row(), row(805, 1, group=805)]),
        }
        for name, (pinned, rows) in cases.items():
            with self.subTest(name):
                with self.assertRaises(owned.OwnershipUnavailable) as failure:
                    self.run_inspect(self.owner(pinned=pinned), Facts(rows, named={LEADER, 805}))
                self.assertEqual(failure.exception.code, 'HELPER_OWNERSHIP_UNKNOWN')

    def test_crashpad_reparented_before_first_sight_is_waited_for_never_proved(self):
        handler = row(807, 1, group=807, start=LATER, program=CRASHPAD)
        exact = CRASHPAD + ' --monitor-self --database=' + PROFILE + '/Crashpad --url=https://fixture'
        facts = Facts([leader_row(), handler], named={LEADER, 807}, arguments={807: exact})
        owner = self.owner()
        self.assertEqual([item['pid'] for item in self.run_inspect(owner, facts)], [LEADER])
        self.assertEqual([item['pid'] for item in owner.waiting], [807])
        self.assertNotIn(807, owner.proven)

    def test_a_forger_with_the_exact_argument_is_never_signaled(self):
        # Break-it review, part 2, MUST-1: an argument is a claim. A same-user process running Chrome's own program,
        # orphaned and in a group of its own, naming the profile exactly (also inside one joined argument), is only
        # waited for. The drain signals the proved leader alone and ends HELPERS_SURVIVED while the forger lives.
        for argument in ('--anything=' + PROFILE + '/x', '--note=a b --x=' + PROFILE):
            with self.subTest(argument=argument):
                forger = row(990, 1, group=990, start=LATER, program=CRASHPAD)
                facts = Facts([leader_row(), forger], named={LEADER, 990}, arguments={990: CRASHPAD + ' ' + argument})
                owner, clock, killed = self.owner(), Clock(), []
                with patch.object(owned, 'snapshot', facts.snapshot), \
                        patch.object(owned, 'process', lambda pid, deadline: facts.snapshot(deadline).get(pid)), \
                        patch.object(owned, 'arguments_text', facts.arguments_text), \
                        patch.object(owned, 'time', clock), \
                        patch.object(owned.os, 'kill', side_effect=lambda pid, sig: killed.append(pid)):
                    with self.assertRaises(owned.OwnershipUnavailable) as failure:
                        owner.drain()
                self.assertEqual(failure.exception.code, 'HELPERS_SURVIVED')
                self.assertTrue(killed)
                self.assertEqual(set(killed), {LEADER})

    def test_a_waited_process_that_exits_ends_the_drain_without_a_signal(self):
        handler = row(807, 1, group=807, start=LATER, program=CRASHPAD)
        facts = Facts([], named={807}, arguments={807: CRASHPAD + ' --database=' + PROFILE + '/Crashpad'})
        snapshots = iter([[leader_row(), handler]] * 4)
        owner, clock, killed = self.owner(), Clock(), []

        def snapshot(deadline):
            return {item['pid']: item for item in next(snapshots, [])}   # Both exit by themselves after a moment.
        with patch.object(owned, 'snapshot', snapshot), \
                patch.object(owned, 'process', lambda pid, deadline: snapshot(deadline).get(pid)), \
                patch.object(owned, 'arguments_text', facts.arguments_text), \
                patch.object(owned, 'time', clock), \
                patch.object(owned.os, 'kill', side_effect=lambda pid, sig: killed.append(pid)):
            owner.drain()
        self.assertEqual(killed, [])

    def test_a_proved_helper_surviving_the_leader_is_waited_for_without_signaling(self):
        helper = row(802, LEADER, start=LATER)
        facts = Facts([leader_row(), helper])
        owner, clock = self.owner(), Clock()

        def end_leader(pid, sig):
            self.assertEqual(pid, LEADER)
            del facts.rows[pid]

        with patch.object(owned, 'snapshot', facts.snapshot), \
                patch.object(owned, 'process', lambda pid, deadline: facts.rows.get(pid)), \
                patch.object(owned, 'arguments_text', facts.arguments_text), \
                patch.object(owned, 'time', clock), patch.object(owned.os, 'kill', side_effect=end_leader) as kill:
            with self.assertRaises(owned.OwnershipUnavailable) as caught:
                owner.drain()
            self.assertEqual(caught.exception.code, 'HELPERS_SURVIVED')
            kill.assert_called_once()
        self.assertIn(802, owner.proven)

    def test_look_alike_arguments_and_earlier_processes_are_neither_waited_for_nor_signaled(self):
        cases = {
            'a longer profile path': (LATER, '--database=' + PROFILE + '0/Crashpad', True),
            'the profile inside another path': (LATER, '--database=/x' + PROFILE + '/C', True),
            'a bare path, no --flag=': (LATER, PROFILE + '/Crashpad', True),
            'started before the spawned leader': (EARLIER, '--database=' + PROFILE + '/C', True),
        }
        for name, (start, argument, pinned) in cases.items():
            with self.subTest(name):
                program = CRASHPAD
                facts = Facts([leader_row(), row(807, 1, group=807, start=start, program=program)],
                              named={807},
                              arguments={807: program + ' ' + argument})
                owner = self.owner(pinned=pinned)
                with self.assertRaises(owned.OwnershipUnavailable) as failure:
                    self.run_inspect(owner, facts)
                self.assertEqual(failure.exception.code, 'HELPER_OWNERSHIP_UNKNOWN')
                self.assertEqual(owner.last_refusal['pid'], 807)

    def test_a_program_outside_the_bundle_is_never_a_candidate(self):
        # The forger of the break-it PoC (perl, orphaned, its own group, the exact argument): not Chrome's program by
        # the kernel's path, so it is neither inspected, waited for nor signaled.
        forger = row(990, 1, group=990, start=LATER, program='/usr/bin/perl')
        facts = Facts([leader_row(), forger], named={990}, arguments={990: '/usr/bin/perl --anything=' + PROFILE + '/x'})
        owner = self.owner()
        self.assertEqual([item['pid'] for item in self.run_inspect(owner, facts)], [LEADER])
        self.assertEqual(owner.waiting, [])

    def test_an_owner_marker_and_the_exact_arguments_together_prove_nothing(self):
        # Review MUST 3: before 2.2.0 an ANGELO_FAB_PROCESS_OWNER entry proved a process, and ps eww printed the
        # environment after the arguments. A same-user process can carry any such text. Running Chrome's own
        # program, orphaned, in a group of its own, with the marker text and the exact profile argument, it is at most
        # waited for, never proved or signaled; started before the leader, it refuses the drain.
        text = CRASHPAD + ' --user-data-dir=' + PROFILE + ' ANGELO_FAB_PROCESS_OWNER=' + 'e' * 32
        for start, waited in ((LATER, True), (EARLIER, False)):
            with self.subTest(start=start):
                forger = row(990, 1, group=990, start=start, program=CRASHPAD)
                facts = Facts([leader_row(), forger], named={990}, arguments={990: text})
                owner, clock, killed = self.owner(), Clock(), []
                with patch.object(owned, 'snapshot', facts.snapshot), \
                        patch.object(owned, 'process', lambda pid, deadline: facts.snapshot(deadline).get(pid)), \
                        patch.object(owned, 'arguments_text', facts.arguments_text), \
                        patch.object(owned, 'time', clock), \
                        patch.object(owned.os, 'kill', side_effect=lambda pid, sig: killed.append(pid)):
                    with self.assertRaises(owned.OwnershipUnavailable) as failure:
                        owner.drain()
                self.assertEqual(failure.exception.code, 'HELPERS_SURVIVED' if waited else 'HELPER_OWNERSHIP_UNKNOWN')
                self.assertNotIn(990, owner.proven)
                self.assertNotIn(990, killed)
                self.assertLessEqual(set(killed), {LEADER})

    def test_no_marker_is_given_to_the_browser_or_taken_by_the_owner(self):
        import ast
        import inspect
        root = Path(owned.__file__).resolve().parent
        self.assertEqual(list(inspect.signature(owned.ProcessOwner).parameters), ['leader', 'program', 'profile'])
        self.assertFalse(hasattr(owned, 'marker_and_profile'))
        self.assertFalse(hasattr(owned, 'OWNER_ENV'))
        tree = ast.parse((root / 'fab_browser_process.py').read_text(encoding='utf-8'))
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == 'browser_environment']
        self.assertTrue(calls)
        self.assertEqual([[keyword.arg for keyword in call.keywords] for call in calls], [[] for _ in calls])

    def test_reused_pid_of_a_proved_identity_refuses(self):
        owner = self.owner()
        self.run_inspect(owner, Facts([leader_row()]))
        with self.assertRaises(owned.OwnershipUnavailable) as failure:
            self.run_inspect(owner, Facts([leader_row(start='1795693000000000')]))
        self.assertEqual(failure.exception.code, 'TRACKED_IDENTITY_CHANGED')

    def test_signal_needs_the_proved_identity(self):
        facts = Facts([leader_row()])
        with patch.object(owned, 'snapshot', facts.snapshot), \
                patch.object(owned, 'process', lambda pid, deadline: facts.snapshot(deadline).get(pid)), \
                patch.object(owned.os, 'kill') as kill:
            with self.assertRaises(owned.OwnershipUnavailable) as failure:
                self.owner(pinned=False).signal_leader(leader_row(), 15, owned.time.monotonic() + 8)
            self.assertEqual(failure.exception.code, 'PID_UNPROVED')
            kill.assert_not_called()
            self.owner().signal_leader(leader_row(), 15, owned.time.monotonic() + 8)
            kill.assert_called_once_with(LEADER, 15)


class InspectionResultTests(unittest.TestCase):
    def result(self, status):
        def pidinfo(pid, flavor, arg, buf, size):
            struct.pack_into('I', buf, 4, status)
            struct.pack_into('2I', buf, 12, pid, 1)
            struct.pack_into('I', buf, 28, 100)
            struct.pack_into('I', buf, 100, pid)
            struct.pack_into('2Q', buf, 120, 1795692750, 1)
            return size
        return pidinfo

    def test_denied_or_short_bsdinfo_is_unknown_and_only_esrch_is_absence(self):
        for code, size in ((errno.EPERM, 0), (0, 16), (errno.ESRCH, 0)):
            with self.subTest(code=code, size=size):
                def failed(*args):
                    ctypes.set_errno(code)
                    return size
                lib = Mock(proc_pidinfo=failed)
                with patch.object(procs, '_libproc', return_value=lib):
                    if code == errno.ESRCH:
                        self.assertIsNone(procs.process(LEADER))
                    else:
                        with self.assertRaisesRegex(LookupError, 'inspection unknown'):
                            procs.process(LEADER)

    def test_unreadable_live_executable_is_unknown_and_zombie_needs_no_path(self):
        for status in (2, procs.SZOMB):
            with self.subTest(status=status):
                lib = Mock(proc_pidinfo=self.result(status), proc_pidpath=Mock(return_value=0))
                with patch.object(procs, '_libproc', return_value=lib), \
                        patch.object(procs.os, 'getuid', create=True, return_value=100):
                    if status == procs.SZOMB:
                        self.assertTrue(procs.process(LEADER)['zombie'])
                        lib.proc_pidpath.assert_not_called()
                    else:
                        with self.assertRaisesRegex(LookupError, 'inspection unknown'):
                            procs.process(LEADER)
                        lib.proc_pidpath.assert_called_once()

    def test_start_times_compare_as_integers(self):
        self.assertLess(owned._start_key(EARLIER), owned._start_key(T0))
        self.assertLess(owned._start_key('999999'), owned._start_key('1000000'))   # Never compared as text.
        with self.assertRaises(owned.OwnershipUnavailable) as failure:
            owned._start_key('Thu Nov 26 09:59:59 2026')
        self.assertEqual(failure.exception.code, 'IDENTITY_UNAVAILABLE')


@unittest.skipUnless(sys.platform == 'darwin', environment_skip("macOS's kernel facts (libproc)"))
class KernelFactsTests(unittest.TestCase):
    """The real kernel: a process can't choose the program or start Fab reads (break-it review, part 2, SHOULD-1)."""

    def setUp(self):
        from angelo_agent import fab_browser_macos_procs
        self.procs = fab_browser_macos_procs

    def spawn(self, argv0, program='/bin/sleep', *args):
        pid = os.posix_spawn(program, [argv0, *args], {})

        def reap():
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass
        self.addCleanup(reap)
        return pid

    def test_the_program_is_the_executable_not_argv0(self):
        pid = self.spawn('/Applications/Google Chrome.app/Contents/Frameworks/Forged Helper', '/bin/sleep', '5')
        row = self.procs.process(pid)
        self.assertEqual(row['program'], '/bin/sleep')
        self.assertEqual(row['parent'], os.getpid())
        self.assertGreaterEqual(int(row['start']), int(self.procs.process(os.getpid())['start']))
        self.assertIn(pid, self.procs.snapshot(owned.time.monotonic() + 5, owned.time.monotonic))

    def test_a_bundle_program_is_spelled_as_browser_bundle_spells_it(self):
        # Round 2, NIT-3: the kernel's path and Path.resolve() must agree, or no pin would ever hold.
        # A copied platform binary (/bin/sleep) won't run from a new path on macOS: build one, as the Chromium suite does.
        import shutil
        import subprocess
        import tempfile
        if not shutil.which('clang'):
            self.skipTest(environment_skip('clang builds the stand-in program'))
        with tempfile.TemporaryDirectory() as name:
            program = Path(name) / 'Fixture.app' / 'Contents' / 'MacOS' / 'Chrome'
            program.parent.mkdir(parents=True)
            source = Path(name) / 'main.c'
            source.write_text('#include <unistd.h>\nint main(void) { sleep(5); return 0; }\n')
            subprocess.run(['clang', '-o', str(program), str(source)], check=True)
            pid = self.spawn(str(program), str(program))
            row = self.procs.process(pid)
            self.assertTrue(row['program'].startswith(owned.browser_bundle(str(program))), row['program'])

    def test_an_unreaped_zombie_is_no_longer_a_writer(self):
        pid = os.posix_spawn('/usr/bin/true', ['/usr/bin/true'], {})
        def exited():
            try:
                row = self.procs.process(pid)
            except LookupError:
                return False
            return row is None or row['zombie']
        try:
            host_waits.until(exited, what='direct child exiting before it is reaped')
        finally:
            reaped, status = os.waitpid(pid, 0)
        self.assertEqual((reaped, os.waitstatus_to_exitcode(status)), (pid, 0))


if __name__ == '__main__':
    unittest.main()
