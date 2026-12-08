# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Kernel-fact drain of Fab's own browser, including Chrome helpers outside the original process group.

On macOS only the pinned, unreaped child can be signaled (review MUST 3); Linux also signals a helper proved from a live
anchor, through the pidfd opened with that proof (below, and fab_browser_ownership_linux):

* the leader is pinned at spawn (``pin_spawned``): Angelo's own unreaped child, running a program of the browser's
  bundle. Cleanup can recheck that child after an inconclusive startup observation. Its PID can't be reused before
  Angelo reaps it, which happens only after the drain. A child first identified after exit supplies a start time
  and a process group for passive cleanup, with no live launch pin or signal authority.
* a helper is proved by parentage: in the same inspection its parent is proved, it started no earlier, and it runs a
  program of the same bundle. A proved identity (PID, start, program) stays proved after it is reparented, for
  waiting. On macOS helpers are wait-only: its signal can't be tied to the inspected helper instance.

Process facts come from the kernel (``fab_browser_macos_procs``: ``proc_pidpath`` and the microsecond start), never
``ps``'s argv[0] or its one-second local time. Before 2.2.0 an ``ANGELO_FAB_PROCESS_OWNER`` marker in the browser's
environment proved a helper. Anything running as the person can copy an environment entry into another process, and
``ps eww`` printed the environment after the arguments, so argument text could match it too; macOS 26 shows no other
process's environment at all. No marker is given to the browser now, and none proves anything.

An argument is a claim, never a proof. A process of the bundle that nothing proves (reparented to launchd before it was
first seen) and that names the private profile in an exact ``--flag=PROFILE[/...]`` argument is only waited for: never
signaled, never a reason to refuse (``_waited_by_argument``). Chrome 158's macOS crash handler names no profile (its
database is the person's own Chrome folder), so it is a foreign process, neither waited for nor signaled; it exits by
itself once the browser is gone. Any other unproved process of the leader's group, or naming the profile, refuses the
drain (fail closed: the profile is kept for Disconnect). Process inspection returns identities and booleans, never
raw argument text; no cookie or browser storage is opened. This is not a security boundary against another program
running as the same OS user: it only never signals what it can't prove is the browser it started.

Linux reads the same facts from ``/proc`` (``fab_browser_linux``), in Angelo's own PID namespace only, with the same
two proofs and no marker: the leader pinned at spawn, and kernel parentage from a process proved in the same
inspection. Candidates are the leader's group, pinned identities, their descendants, and the installation's programs
that name the profile, so the person's own Chrome is never inspected or counted. A readable program from outside the
installation (anything the browser launched, such as a handler ``xdg-open`` starts) is foreign: never proved, never
signaled, and no reason to refuse. An exec in place (same PID and start) is the same process, judged again by its new
program. Unlike macOS, a Linux signal names the exact process through a pidfd, so a helper proved by parentage from a
live anchor of the same pass may be signaled too (fab_browser_ownership_linux has the rules). The crash handler, which
Chrome detaches from its parent before Angelo can see it and which names the profile (its database is there), is
proved by nothing: it is only waited for (``_waited_by_argument``), as on macOS.
"""
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

MAX_PROCESSES, MAX_CANDIDATES, MAX_OUTPUT = 8192, 128, 2 * 1024 * 1024


class OwnershipUnavailable(RuntimeError):
    """Fixed safe reason codes; process text and environment never enter exceptions."""
    CODES = {
        'Process inspection deadline': 'INSPECTION_DEADLINE',
        'Process inspection unavailable': 'INSPECTION_UNAVAILABLE',
        'Process inspection timeout': 'INSPECTION_TIMEOUT',
        'Process inspection denied': 'INSPECTION_DENIED',
        'Process inspection oversized': 'INSPECTION_OVERSIZED',
        'Process inspection limit': 'INSPECTION_LIMIT',
        'Process identity unavailable': 'IDENTITY_UNAVAILABLE',
        'Browser helper layout unverified': 'HELPER_LAYOUT',
        'Invalid process owner': 'OWNER_INVALID',
        'Browser process limit': 'HELPER_LIMIT',
        'Tracked browser identity changed': 'TRACKED_IDENTITY_CHANGED',
        'Browser identity changed during inspection': 'IDENTITY_CHANGED',
        'Browser helper inspection unknown': 'HELPER_UNREADABLE',
        'Browser helper ownership unknown': 'HELPER_OWNERSHIP_UNKNOWN',
        'Refusing reused browser PID': 'PID_REUSED',
        'Refusing unproved browser PID': 'PID_UNPROVED',
        'Browser processes did not drain': 'HELPERS_SURVIVED',
    }

    def __init__(self, message):
        self.code = self.CODES.get(message, 'OWNERSHIP_UNAVAILABLE') if type(message) is str else 'OWNERSHIP_UNAVAILABLE'
        super().__init__(message if type(message) is str and message in self.CODES else 'Browser ownership unavailable')


def _run(args, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise OwnershipUnavailable('Process inspection deadline')
    try:
        result = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=min(1, remaining), check=False, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
    except subprocess.TimeoutExpired:
        raise OwnershipUnavailable('Process inspection timeout') from None
    except OSError:
        raise OwnershipUnavailable('Process inspection denied') from None
    except subprocess.SubprocessError:
        raise OwnershipUnavailable('Process inspection unavailable') from None
    if result.returncode not in (0, 1):
        raise OwnershipUnavailable('Process inspection denied')
    if len(result.stdout) > MAX_OUTPUT:
        raise OwnershipUnavailable('Process inspection oversized')
    return result.stdout


def _linux():
    return sys.platform.startswith('linux')


def snapshot(deadline):
    """Same-user process identities from the kernel, with no command arguments or environment in the rows."""
    if time.monotonic() >= deadline:
        raise OwnershipUnavailable('Process inspection deadline')
    try:
        if _linux():
            from . import fab_browser_linux
            return fab_browser_linux.snapshot(deadline)
        from . import fab_browser_macos_procs
        return fab_browser_macos_procs.snapshot(deadline, time.monotonic)
    except LookupError as error:
        raise OwnershipUnavailable(str(error.args[0]) if error.args else '') from None


def process(pid, deadline, *, allow_unknown_program=False):
    """One same-user process's row, or None when it is gone (reads only that process). Linux rows carry ``''`` as
    the program the kernel won't name (a non-dumpable process); the Linux inspection judges those itself."""
    if time.monotonic() >= deadline:
        raise OwnershipUnavailable('Process inspection deadline')
    try:
        if _linux():
            from . import fab_browser_linux
            return fab_browser_linux.process(pid)
        from . import fab_browser_macos_procs
        return fab_browser_macos_procs.process(pid, allow_unknown_program=allow_unknown_program)
    except LookupError as error:
        raise OwnershipUnavailable(str(error.args[0]) if error.args else '') from None


def identity(row):
    return row['pid'], row['start'], row['program']


def _start_key(start):
    """A comparable start, a decimal string: macOS the kernel's wall-clock start in microseconds; Linux /proc's start
    in clock ticks since boot. Only starts from one system and one boot are ever compared."""
    try:
        return int(start)
    except (TypeError, ValueError):
        raise OwnershipUnavailable('Process identity unavailable') from None


def arguments_text(pids, deadline):
    """``{pid: argument text}`` for each live readable process among ``pids``, from one ``ps -o command=``: the
    arguments only, never the environment (no ``e``). A process missing from the result is gone or unreadable; the
    caller tells which. The text is for exact comparisons and is discarded after them. Linux: ``/proc/PID/cmdline``,
    the arguments joined by spaces (Chromium may rewrite its title into one joined string anyway)."""
    if not pids:
        return {}
    if _linux():
        from . import fab_browser_linux
        found = {}
        for pid in sorted(pids):
            if time.monotonic() >= deadline:
                raise OwnershipUnavailable('Process inspection deadline')
            named = fab_browser_linux.arguments(pid)
            if named is not None:
                found[pid] = ' '.join(named)
        return found
    raw = _run(['/bin/ps', '-o', 'pid=,command=', '-p', ','.join(str(pid) for pid in sorted(pids))], deadline)
    found = {}
    for line in raw.splitlines():
        fields = line.split(maxsplit=1)
        if len(fields) == 2 and fields[0].isdigit() and int(fields[0]) in pids:
            found[int(fields[0])] = fields[1]
    return found


def profile_argument(pid, profile, deadline):
    """True when the pinned leader's arguments name exactly one ``--user-data-dir``, and it is ``profile``; None when
    the process is gone. A check of the leader Angelo spawned (manual sign-in), never a proof of another process.
    macOS: ``ps``'s arguments (never the environment); Linux: ``/proc/PID/cmdline``, joined."""
    if _linux():
        text = arguments_text({pid}, deadline).get(pid)
    else:
        text = _run(['/bin/ps', '-p', str(pid), '-o', 'command='], deadline)
    if text is None or not text.strip():
        return None
    return (len(re.findall(r'(?:^|\s)--user-data-dir=', text)) == 1 and
            re.search(r'(?:^|\s)--user-data-dir=' + re.escape(profile) + r'(?=\s--|$)', text) is not None)


def names_profile(text, profile):
    """Whether argument text mentions the private profile at all (a reason to refuse or wait, never a proof)."""
    return ('--user-data-dir=' + profile) in text or profile in text


def browser_bundle(program):
    if _linux():
        from . import fab_browser_linux
        folder = fab_browser_linux.browser_bundle(program)   # The root-only installation folder, with a '/'.
        if folder is None:
            raise OwnershipUnavailable('Browser helper layout unverified')
        return folder
    program = Path(program).resolve().as_posix()
    anchor = '.app/Contents/'
    if anchor not in program:
        raise OwnershipUnavailable('Browser helper layout unverified')
    return program.split(anchor, 1)[0] + anchor


class ProcessOwner:
    """Track exact kernel identities (PID, start, program) proved by spawn or parentage, never a group or a text."""
    def __init__(self, leader, program, profile):
        if type(leader) is not int or leader <= 1 or type(profile) is not str or not profile:
            raise OwnershipUnavailable('Invalid process owner')
        # The browser's helpers run programs of the same bundle (macOS) or installation folder (Linux).
        self.bundle = browser_bundle(program)
        # Linux: the exact program Angelo launched, the only one the leader may be pinned as (review 16549a8fe9b
        # MUST 6, a stated limit made to fail closed: an exec to another installed program before the first read
        # refuses the start, and the person sees the normal "try again").
        self.launched = os.path.realpath(program) if _linux() else None
        self.leader, self.profile = leader, profile
        self.known = {}
        self.proven = {}      # Identities proved by spawn or parentage (never by a group, an argument or a marker).
        self.spawned = None   # The leader's identity at spawn (pin_spawned).
        self._exited_child = None  # Cleanup-only kernel identity of the unreaped leader.
        self.waiting = []     # Processes the last inspection waits for and never signals (_waited_by_argument).
        self.last_refusal = None

    def _is_child(self, row):
        return (row is not None and row['pid'] == self.leader and row['parent'] == os.getpid()
                and row['group'] == self.leader)

    def pin_spawned(self, row):
        """Prove the leader from Angelo's own spawn: ``row`` is its first observation, taken after posix_spawn
        returned (the exec is done). It must be the leader, Angelo's child, and run a program of the bundle. True
        when pinned. An unreaped child's PID is never reused, so the pin needs no environment."""
        if (self._exited_child is not None or not self._is_child(row) or row['zombie']
                or not (row['program'] or '').startswith(self.bundle)
                or (self.launched is not None and row['program'] != self.launched)):
            return False
        self.proven[self.leader] = self.spawned = identity(row)
        return True

    def pin_for_cleanup(self, unreaped_pid):
        """Recheck the exact unreaped posix_spawn child. Return its live pin if one can be established."""
        if unreaped_pid != self.leader:
            raise OwnershipUnavailable('Refusing unproved browser PID')
        deadline = time.monotonic() + 2
        while self.spawned is None and self._exited_child is None:
            try:
                row = process(unreaped_pid, deadline)
            except OwnershipUnavailable as error:
                if error.code != 'HELPER_UNREADABLE' or time.monotonic() + .05 >= deadline:
                    raise
            else:
                if self.pin_spawned(row):
                    break
                if self._is_child(row) and row['zombie']:
                    _start_key(row['start'])
                    self._exited_child = identity(row)
                    break
                raise OwnershipUnavailable('Refusing unproved browser PID')
            time.sleep(.05)
        return self.spawned

    def _waited_by_argument(self, facts, proven, texts, leader):
        """A program of the bundle that nothing proves, started no earlier than the identified leader and naming the
        private profile in an exact ``--flag=PROFILE[/...]`` argument: only *waited for*, never signaled, never a
        reason to refuse. A drain ends once it exits by itself, else ``HELPERS_SURVIVED``."""
        if leader is None:
            return set()
        exact = re.compile(r'(?:^|\s)--[A-Za-z0-9-]+=' + re.escape(self.profile) + r'(?:/|\s|$)')
        return {pid for pid, (row, named) in facts.items()
                if pid not in proven and named and row['program'].startswith(self.bundle)
                and _start_key(row['start']) >= _start_key(leader[1]) and exact.search(texts.get(pid, ''))}

    def _grow(self, facts, proven):
        """Parentage proof: a bundle program whose parent is proved in this inspection and started no later."""
        grown = True
        while grown:
            grown = False
            for pid, (row, _named) in facts.items():
                parent = row['parent']
                if (pid not in proven and parent in proven and parent in facts
                        and _start_key(row['start']) >= _start_key(facts[parent][0]['start'])
                        and row['program'].startswith(self.bundle)):
                    proven.add(pid)
                    grown = True
        return proven

    def inspect(self, deadline):
        rows = snapshot(deadline)
        if _linux():
            from . import fab_browser_ownership_linux
            return fab_browser_ownership_linux.inspect(self, rows, deadline)
        if self._exited_child is not None:
            child = rows.get(self.leader) or process(self.leader, deadline)
            if not self._is_child(child) or not child['zombie'] or identity(child) != self._exited_child:
                raise OwnershipUnavailable('Refusing reused browser PID')
            rows[self.leader] = child
        leader = self.spawned or self._exited_child
        candidates = {pid for pid, row in rows.items() if (row['program'] or '').startswith(self.bundle)
                      or row['group'] == self.leader or pid == self.leader or pid in self.known or pid in self.proven}
        # Follow children while their parent identity is visible. Reparented bundle helpers are scanned
        # independently, so reparenting into launchd does not hide them.
        for _ in range(MAX_CANDIDATES):
            children = {pid for pid, row in rows.items() if row['parent'] in candidates}
            if children <= candidates:
                break
            candidates |= children
        unknown = {pid for pid, row in rows.items() if row['program'] is None and pid != os.getpid()}
        if len(candidates | unknown) > MAX_CANDIDATES:
            raise OwnershipUnavailable('Browser process limit')
        live = {pid for pid in candidates | unknown if not rows[pid]['zombie']}
        for pid in live:   # A reused PID of a pinned identity refuses before anything of it is read.
            pinned = self.known.get(pid) or self.proven.get(pid)
            if pinned is not None and pinned != identity(rows[pid]):
                raise OwnershipUnavailable('Tracked browser identity changed')
        texts = arguments_text(live, deadline) if live else {}
        facts = {}
        for pid in sorted(live):
            row = rows[pid]
            if pid in unknown:
                # An older process outside every tracked lineage/group cannot be a spawned helper.
                # Still require stable facts and readable arguments to rule out an existing profile user.
                fresh = process(pid, deadline, allow_unknown_program=True)
                if fresh is None or fresh['zombie']:
                    continue
                if (pid in candidates or leader is None or row != fresh
                        or _start_key(row['start']) >= _start_key(leader[1])
                        or pid not in texts or names_profile(texts[pid], self.profile)):
                    raise OwnershipUnavailable('Browser helper inspection unknown')
                continue
            fresh = process(pid, deadline)   # One process's record, not the whole table.
            if fresh is None or fresh['zombie']:
                continue
            if identity(fresh) != identity(row):
                raise OwnershipUnavailable('Browser identity changed during inspection')
            if pid not in texts:
                self._refused(row, None, 'HELPER_UNREADABLE')
                raise OwnershipUnavailable('Browser helper inspection unknown')
            facts[pid] = (row, names_profile(texts[pid], self.profile))
        proven = self._grow(facts, {pid for pid, (row, _named) in facts.items()
                                    if self.proven.get(pid) == identity(row)})
        waited = self._waited_by_argument(facts, proven, texts, leader)
        owned, self.waiting = [], []
        for pid, (row, profile_named) in sorted(facts.items()):
            if pid in proven:
                self.known[pid] = self.proven[pid] = identity(row)
                owned.append(row)
            elif pid in waited:
                self.waiting.append(row)   # Waited for, never signaled (_waited_by_argument).
            elif pid == self.leader or pid in self.known or row['group'] == self.leader or profile_named:
                self._refused(row, profile_named, 'HELPER_OWNERSHIP_UNKNOWN')
                raise OwnershipUnavailable('Browser helper ownership unknown')
            # Other Chrome profiles are foreign: inspected for their kernel facts, never signaled.
        return owned

    def _refused(self, row, profile_named, reason):
        # Closed private observations only. They do not turn unknown ownership into signal authority. The record's
        # marker fields stay for its readers: no marker exists since 2.2.0, so "readable" says whether the arguments
        # could be read and "present" is always False.
        self.last_refusal = dict(pid=row['pid'], parent=row['parent'], group=row['group'],
                                 start=row['start'], program=row['program'], reason=reason,
                                 marker_readable=profile_named is not None, marker_present=False,
                                 profile_named=profile_named is True)

    def _observe(self, deadline):
        """An unknown live helper prevents signals; it may still exit cooperatively before this same deadline."""
        while True:
            try:
                return self.inspect(deadline)
            except OwnershipUnavailable as error:
                # A candidate may exit or exec between the two reads in inspect(). Discard that observation and retry
                # within the SAME deadline; it grants no empty result, changed identity pin or signal authority.
                # Tracked identity changes remain immediate refusals.
                if error.code not in ('HELPER_UNREADABLE', 'HELPER_OWNERSHIP_UNKNOWN', 'IDENTITY_CHANGED'):
                    raise
                if time.monotonic() + 0.05 >= deadline:
                    raise
                time.sleep(0.05)

    def signal_leader(self, row, sig, deadline):
        """The spawning BrowserProcess holds the child unreaped through this call."""
        if self.spawned is None or self.spawned != identity(row):
            raise OwnershipUnavailable('Refusing unproved browser PID')
        fresh = process(self.leader, deadline)
        if fresh is None or fresh['zombie']:
            return
        if identity(fresh) != self.spawned or fresh['parent'] != os.getpid():
            raise OwnershipUnavailable('Refusing reused browser PID')
        if _linux():
            from . import fab_browser_ownership_linux
            return fab_browser_ownership_linux.signal_exact(fresh, sig, own_child=True)   # Checked above.
        try:
            os.kill(self.leader, sig)
        except ProcessLookupError:
            pass

    def _signal_owned(self, row, sig, deadline):
        """The leader through ``signal_leader``; on Linux also a helper proved by parentage, through its pidfd."""
        if row['pid'] == self.leader:
            return self.signal_leader(row, sig, deadline)
        if _linux():
            from . import fab_browser_ownership_linux
            return fab_browser_ownership_linux.signal_helper(self, row, sig, deadline)

    def _left(self, deadline):
        """What still runs: proved processes and argument-associated helpers."""
        return self._observe(deadline) or list(self.waiting)

    def drain(self, *, graceful_only=False):
        """Eight seconds total, including cooperative exit and unknown-helper observations. Never signal unknowns."""
        try:
            return self._drain(graceful_only=graceful_only)
        finally:
            if _linux():   # The helpers' exact descriptors live only as long as one drain.
                from . import fab_browser_ownership_linux
                fab_browser_ownership_linux.release(self)

    def _drain(self, *, graceful_only=False):
        deadline = time.monotonic() + 8
        if self._exited_child is not None:
            return self.wait_for_exit(deadline)
        if graceful_only:
            # Ask ONLY the pinned leader to perform normal Chrome shutdown. Never kill helpers to manufacture a
            # retained-profile proof, and never signal unknown identities.
            row = process(self.leader, deadline)
            if row is not None and not row['zombie']:
                self.signal_leader(row, signal.SIGTERM, deadline)
            return self.wait_for_exit(deadline)
        grace = min(deadline, time.monotonic() + 2)
        while time.monotonic() < grace:
            if not self._left(deadline) and not self._left(deadline):
                return
            time.sleep(0.05)
        for sig, seconds in ((signal.SIGTERM, 2), (signal.SIGKILL, 3)):
            phase = min(deadline, time.monotonic() + seconds)
            for row in self._observe(deadline):
                self._signal_owned(row, sig, deadline)
            while time.monotonic() < phase:
                if not self._left(deadline) and not self._left(deadline):
                    return
                time.sleep(0.05)
        if self._left(deadline) or self._left(deadline):
            raise OwnershipUnavailable('Browser processes did not drain')

    def wait_for_exit(self, deadline):
        """Passively prove leader and helper exit within the existing cleanup deadline. Every drain entry ends here or
        in ``drain``, and both close the helpers' descriptors however they end."""
        try:
            return self._wait_for_exit(deadline)
        finally:
            if _linux():
                from . import fab_browser_ownership_linux
                fab_browser_ownership_linux.release(self)

    def _wait_for_exit(self, deadline):
        while time.monotonic() < deadline:
            if not self._left(deadline) and not self._left(deadline):
                return
            time.sleep(.05)
        raise OwnershipUnavailable('Browser processes did not drain')
