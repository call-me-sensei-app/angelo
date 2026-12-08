# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Refuse work on a shared machine while another run holds its benchmark lock (standard library only).

A machine that runs timed or billed benchmark trials marks each run with a lock directory, ``/tmp/angelo-billed.lock``
(``ANGELO_BILLED_LOCK`` names another), whose ``owner`` file holds the holder's token, by convention
``NAME-PID-...``. Work started beside such a run skews it, so the suite runners, every host test process
(``suite_isolation`` imports this first, however the file is started: run_host_tests.py, ``python -m unittest``, the
file itself) and the build scripts ask this guard first:

* No lock: every check passes and nothing is written (machines that run no benchmarks, CI, VMs, Windows).
* The holder's own work passes: ``ANGELO_BILLED_TOKEN`` equals the owner token (slot scripts export it), or the
  caller descends from a process whose PID the token names (a slot script's children).
* A machine that keeps a queue for the lock (``/tmp/angelo-billed.order``, ``ANGELO_BILLED_ORDER`` names another)
  runs every test in a slot of its own. There anyone else's work is refused while another run holds the lock, one
  test file as much as a suite, and the refusal names the owner and the slot command to run the same command with
  (the slot script is SLOT_RUN_ENV, else the one a running slot uses). The queue file is what marks such a machine:
  nothing here names a user, a host or a home folder.
* On a machine with the lock and no queue, anyone else's heavy work (a whole suite, a build) is refused; light work
  (test files named one by one) passes while this machine's light runs stay within LIGHT_FILES files per
  LIGHT_WINDOW seconds, counted for every caller in a ledger beside the lock.
* The maintainer may go ahead anyway: OVERRIDE_ENV set to the reason, from a terminal (an agent's command runs
  without one, and the override is then ignored). Every override is logged beside the lock (``<lock>.overrides``).

A run that went ahead while the lock was free stops when another run takes it on a queued machine (``Watch``:
run_host_tests.py asks after every test), so a long run never overlaps a slot that started after it.

From a shell script, before the heavy part::

    python3 scripts/angelo/load_guard.py "macOS release build" || exit $?
    python3 scripts/angelo/load_guard.py --files 2 "host test files" || exit $?

The exit status is 0 to go ahead, or REFUSED (75, EX_TEMPFAIL: try again later) with the reason on stderr.
"""

import argparse
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

LOCK_ENV = "ANGELO_BILLED_LOCK"
DEFAULT_LOCK = "/tmp/angelo-billed.lock"
TOKEN_ENV = "ANGELO_BILLED_TOKEN"
ORDER_ENV = "ANGELO_BILLED_ORDER"
DEFAULT_ORDER = "/tmp/angelo-billed.order"
OVERRIDE_ENV = "ANGELO_LOAD_GUARD_OVERRIDE"   # the maintainer's reason, typed in a terminal
SLOT_RUN_ENV = "ANGELO_SLOT_RUN"              # the slot script a refusal names, where no running slot shows it
SLOT_SCRIPT = "slot_run.zsh"
LIGHT_FILES = 10      # test files per window on the machine, every caller together
LIGHT_WINDOW = 600    # seconds
REFUSED = 75


def lock_path(environ):
    return Path(environ.get(LOCK_ENV) or DEFAULT_LOCK)


def order_path(environ):
    return Path(environ.get(ORDER_ENV) or DEFAULT_ORDER)


def queued(environ):
    """Whether this machine keeps a queue for the lock, so that every test run on it goes through a slot."""
    return order_path(environ).is_file()


def lock_owner(lock):
    """The holder's token; '' while the holder has not written it yet; None when nobody holds the lock."""
    if not lock.is_dir():
        return None
    try:
        return (lock / "owner").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def ancestor_pids(pid=None, run=subprocess.run):
    """This process and its ancestors below PID 1, from one ``ps`` listing; empty when ``ps`` fails."""
    try:
        listing = run(["ps", "-Ao", "pid=,ppid="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    parents = {}
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[0].isdigit() and fields[1].isdigit():
            parents[int(fields[0])] = int(fields[1])
    pid, chain = os.getpid() if pid is None else pid, set()
    while pid > 1 and pid not in chain:
        chain.add(pid)
        pid = parents.get(pid, 0)
    return chain


def ledger_path(lock):
    return lock.with_name(lock.name + ".light-runs")


def recent_files(ledger, now, window=LIGHT_WINDOW):
    """Test files the ledger records in the last ``window`` seconds."""
    try:
        lines = ledger.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return 0
    total = 0
    for line in lines:
        fields = line.split("\t")
        try:
            stamp, files = float(fields[0]), int(fields[1])
        except (IndexError, ValueError):
            continue
        if now - window <= stamp <= now + 60:
            total += files
    return total


def record(ledger, now, files, owner, what):
    try:
        with open(ledger, "a", encoding="utf-8") as stream:
            stream.write("%d\t%d\t%d\t%s\t%s\n" % (now, files, os.getpid(), owner, what.replace("\t", " ")))
    except OSError:
        pass   # An unwritable ledger only loses the count; the lock itself stays authoritative.


def holds(owner, environ, ancestors=ancestor_pids):
    """Whether the caller is the lock's holder: its token, or a descendant of a process the token names."""
    if owner and environ.get(TOKEN_ENV) == owner:
        return True
    token_pids = {int(part) for part in owner.split("-") if part.isascii() and part.isdigit() and int(part) > 1}
    return bool(token_pids and token_pids & ancestors())


def process_command():
    """This process's own command line, as typed, for the slot command a refusal suggests."""
    return shlex.join(getattr(sys, "orig_argv", None) or [sys.executable] + sys.argv)


def slot_script(environ, lock, run=subprocess.run):
    """The slot script a refusal names: SLOT_RUN_ENV, else the one the lock's holder (then any other waiting slot)
    runs, by an absolute path that exists, else its bare name."""
    if environ.get(SLOT_RUN_ENV):
        return environ[SLOT_RUN_ENV]
    try:
        holder = (lock / "holder").read_text(encoding="utf-8", errors="replace").split()[0]
    except (OSError, IndexError):
        holder = ""
    try:
        listing = run(["ps", "-Ao", "pid=,command="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        listing = ""
    found = []
    for line in listing.splitlines():
        pid, _, command = line.strip().partition(" ")
        scripts = [word for word in command.split() if word.endswith("/" + SLOT_SCRIPT) and os.path.isabs(word)]
        if scripts and os.path.isfile(scripts[0]):
            found.append((pid != holder, scripts[0]))   # The holder's own first.
    return min(found)[1] if found else SLOT_SCRIPT


def terminal():
    """Whether a person could have typed this command: standard input is a terminal."""
    try:
        return os.isatty(0)
    except (OSError, ValueError):
        return False


def overridden(environ, lock, owner, what, command, now, typed=terminal):
    """True, logged beside the lock and said on stderr, when the maintainer overrides the guard from a terminal."""
    reason = " ".join((environ.get(OVERRIDE_ENV) or "").split())
    if not reason:
        return False
    if not typed():
        print("load_guard: %s is the maintainer's, typed in a terminal; this process has no terminal, so it is "
              "ignored." % OVERRIDE_ENV, file=sys.stderr, flush=True)
        return False
    log = lock.with_name(lock.name + ".overrides")
    try:
        with open(log, "a", encoding="utf-8") as stream:
            stream.write("%d\t%d\t%s\t%s\t%s\t%s\n" % (now, os.getpid(), owner, what.replace("\t", " "), reason,
                                                     command.replace("\t", " ")))
    except OSError as error:
        print("load_guard: the override could not be logged in %s (%s), so it is refused." % (log, error),
              file=sys.stderr, flush=True)
        return False
    print("load_guard: OVERRIDE (%s): %s goes ahead beside %s; logged in %s." % (reason, what, owner or "a new holder",
                                                                                 log), file=sys.stderr, flush=True)
    return True


def check(files=None, what="this work", environ=None, now=None, ancestors=ancestor_pids, command=None, script=None,
          typed=terminal):
    """None to go ahead, or the refusal to print. ``files`` None is heavy work; a number is that many test files.

    ``command`` is what the refusal suggests running in a slot (default: this process's command line); ``script``
    the slot script it names (default: ``slot_script``)."""
    environ = os.environ if environ is None else environ
    lock = lock_path(environ)
    owner = lock_owner(lock)
    if owner is None or holds(owner, environ, ancestors):
        return None
    now = time.time() if now is None else now
    command = process_command() if command is None else command
    if queued(environ):
        reason = ("This machine keeps a queue for the lock (%s), so every test run on it goes through a slot of its "
                  "own, however short: a single test file too." % order_path(environ))
        ways = ("Run it in a slot instead. The slot waits for its turn in the queue, then runs the command in the "
                "folder you start it from (%s):\n    zsh %s --name NAME --cap 15m --note 'LANE: WHAT, ~N min, not "
                "billed' -- %s\nNAME is one word for your lane and step; set --cap a little above the run's length. "
                "Or run it on CI or a VM, which hold no such lock."
                % (os.getcwd(), shlex.quote(script or slot_script(environ, lock)), command))
    else:
        if files is None:
            reason = "A whole suite or a build is heavy work."
        else:
            ledger = ledger_path(lock)
            used = recent_files(ledger, now)
            if used + files <= LIGHT_FILES:
                record(ledger, now, files, owner, what)
                return None
            reason = ("%d test file(s) already ran on this machine in the last %d minutes; %d more would go over the "
                      "limit of %d, and a loop over test files is a suite."
                      % (used, LIGHT_WINDOW // 60, files, LIGHT_FILES))
        ways = ("Go ahead only by waiting until the lock is free or for your own slot in its queue, by running on a "
                "machine without this lock, or by running a few test files by name (at most %d per %d minutes on "
                "this machine)." % (LIGHT_FILES, LIGHT_WINDOW // 60))
    if overridden(environ, lock, owner, what, command, now, typed):
        return None
    try:
        held = "held %d min" % ((now - lock.stat().st_mtime) // 60)
    except OSError:
        held = "just released"
    return ("Refused: %s, because another run holds %s (owner %s, %s). Work beside a timed or billed run skews "
            "it.\n%s\n%s\nNever copy the owner token into %s: it belongs to the holder's slot.\n"
            % (what, lock, owner or "not written yet", held, reason, ways, TOKEN_ENV))


def refused(what, files=None, stream=None, **options):
    """REFUSED after printing the reason to ``stream`` (stderr), or 0 to go ahead."""
    reason = check(files, what, **options)
    if reason is None:
        return 0
    print(reason, end="", file=stream or sys.stderr, flush=True)
    return REFUSED


_PROCESS = None   # This process's refusal once guard_process has asked: "" to go ahead.


def guard_process(what="host tests", stream=None, **options):
    """Refuse this whole process (SystemExit REFUSED) on a queued machine while another run holds the lock.

    Asks once per process and says it once: ``suite_isolation`` calls it as every host test file starts, so a file
    run alone, a ``python -m unittest`` call over many and run_host_tests.py all stop before any test runs."""
    global _PROCESS
    if _PROCESS is None:
        environ = options.get("environ")
        _PROCESS = (check(what=what, **options) or "") if queued(os.environ if environ is None else environ) else ""
        if _PROCESS:
            print(_PROCESS, end="", file=stream or sys.stderr, flush=True)
    if _PROCESS:
        raise SystemExit(REFUSED)


class Watch:
    """Stops a run that went ahead when another run takes the lock later, on a queued machine.

    ``refusal()`` re-reads only the owner token while it is unchanged, so a runner may ask after every test; when
    another run has taken the lock it is ``check``'s refusal."""

    def __init__(self, what, environ=None, **options):
        self.environ = os.environ if environ is None else environ
        self.what, self.options = what, options
        self.owner = lock_owner(lock_path(self.environ))

    def refusal(self):
        owner = lock_owner(lock_path(self.environ))
        if owner == self.owner:
            return None
        self.owner = owner
        if owner is None or not queued(self.environ):
            return None
        return check(what=self.what, environ=self.environ, **self.options)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Exit %d while another run holds this machine's benchmark lock."
                                     % REFUSED, epilog="On a machine that keeps a queue for the lock, run tests and "
                                     "builds in a slot of your own (slot_run.zsh); the refusal gives the command.")
    parser.add_argument("what", help="the work, for the message (for example \"macOS release build\")")
    parser.add_argument("--files", type=int, default=None, metavar="N",
                        help="light work: N test files named one by one (default: heavy work)")
    parser.add_argument("--command", default="COMMAND", help="the command a refusal suggests running in a slot")
    args = parser.parse_args(argv)
    if args.files is not None and args.files < 1:
        parser.error("--files must be at least 1")
    return refused(args.what, args.files, command=args.command)


if __name__ == "__main__":
    sys.exit(main())
