# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One GUI Angelo per state folder while a hidden-window session runs (doc/angelo/mcp_headless_window.rst,
"Hand-over"). No bpy at import; used where hidden sessions exist (``headless_window.supported``).

Every GUI Angelo there takes ``LOCK`` in the state folder at register and holds it for its life, a lock the kernel
releases when the process ends however it ends, so it is never stale: an exclusive ``flock`` on macOS, and on Windows a
``LockFileEx`` byte (``msvcrt.locking``) far past the record, so other processes still read the record (Windows locks
are mandatory: a locked byte can't be read). The file holds its
holder's record: pid, start identity, and its hidden session's id and app (none for a window).

**The record is the one authority for "still a hidden session"** (review 4, M-A): every signal to a hidden app, from
its launcher (``signal_allowed``), the person's launch or End it, goes only after re-reading the record and finding
that very session there with a verified pid (``live_session``). Anything else, unreadable or unverified included,
means never signal.

* A hidden session that can't take the lock at once ends before it does anything (``take`` fails closed).
* The person's own launch (``hand_over``) while a hidden session holds it **reveals** that session
  (``headless_window_signal.REVEAL``: it comes up as the person's window, as it is) and then ends itself. A session
  that hasn't come up within ``REVEAL_SECONDS`` is asked about, never killed on a timer: the person chooses End it
  (``END``: it stops, saves and quits; after ``END_SECONDS`` still the same session, ``KILL``) or Quit this launch
  (``ask``; ``CANCEL``). The requests are POSIX signals or, on Windows, the session's named events.
"""

import errno
import json
import os
import sys
import time
from pathlib import Path

from .ui_text import n_

LOCK = "gui.lock"
REVEAL_SECONDS = 10.0
# The two choices, on Angelo's card (headless_busy_card) and the platform dialog alike. Each names what it acts on:
# Blender's bare "Quit" (German "Beenden") read as the same action as ending the work in some languages
# (test_native_card_choice_labels).
END_LABEL, QUIT_LABEL = n_("End That Work"), n_("Quit This Launch")
END_SECONDS = 45.0        # End it: a stop, a save beside the source and a quit, before anything harder.
VERIFY_SECONDS = 2.0      # A record is re-read this long while its pid doesn't verify (its holder may be writing it).
WINDOWS_LOCK_OFFSET = 0x7FFFFFFF   # The byte Windows locks: past any record, inside a 32-bit offset.
_HELD_ERRNOS = (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES, getattr(errno, "EDEADLOCK", errno.EDEADLK))
_held = {}   # The descriptor this process holds the lock with.


def started(pid):
    """The process's start identity: its start time as ``ps -o lstart=`` prints it in the C locale and UTC whatever
    the caller's LANG, LC_* or TZ (review 3, M-1); with its pid it names one process. Read from the kernel
    (``process_identity``): every launch reads it, and a launch never starts a process to (2.0.1 final 12484412217)."""
    from . import process_identity
    return process_identity.started(pid)


def verified(pid, binary, start, started_of=started, name_of=None):
    """Whether ``pid`` is still the process the record names: started at ``start`` and running this Angelo binary.
    Anything that can't be read or compared (a record anyone could have written) is "not verified", never a raise."""
    try:
        if not isinstance(start, str) or not start or not binary or started_of(pid) != start:
            return False
        if name_of is None:
            from . import process_identity
            name_of = process_identity.executable_name
        name = name_of(pid)
        return isinstance(name, str) and bool(name) and name.lower() == Path(binary).name.lower()
    except Exception:   # noqa: BLE001  Never verified on doubt: no signal follows.
        return False


def _lock(descriptor, platform=None):
    """An exclusive lock without waiting (raises ``OSError``): ``flock``, or on Windows the byte at
    ``WINDOWS_LOCK_OFFSET`` (``msvcrt.locking``: ``LockFile``), released when the handle closes or the process ends."""
    if (platform or sys.platform) == "win32":
        import msvcrt
        os.lseek(descriptor, WINDOWS_LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        return
    import fcntl
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _try(path, lock=_lock):
    """The lock's descriptor, or None while another process holds it; any other failure raises (never "held")."""
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    descriptor = os.open(path, flags | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0), 0o600)
    try:
        lock(descriptor)
    except OSError as error:
        os.close(descriptor)
        if error.errno in _HELD_ERRNOS:
            return None
        raise
    return descriptor


def _write(descriptor, session, app, start, kind=None):
    record = json.dumps({"pid": os.getpid(), "start": start, "session": session, "app": app,
                         "kind": kind}).encode("utf-8")
    if hasattr(os, "pwrite"):
        os.pwrite(descriptor, record, 0)
    else:   # Windows: no pwrite; the record starts the file, far from the locked byte.
        os.lseek(descriptor, 0, os.SEEK_SET)
        os.write(descriptor, record)
    os.ftruncate(descriptor, len(record))


def take(state_directory, session=None, wait=0.0, clock=time.monotonic, sleep=time.sleep, started_of=started,
         app=None, kind=None):
    """Take the lock (waiting up to ``wait``) and write this process's record; False when another holds it. The
    identity is read before the lock is taken, so the record is written at once (review 4, S-2). ``app`` is the
    connection's label and ``kind`` its registry app, so the person's launch names it as its conversation does."""
    start = started_of(os.getpid())
    if _held.get("fd") is not None:
        _write(_held["fd"], session, app, start, kind)
        return True
    path = Path(state_directory) / LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = clock() + wait
    while True:
        descriptor = _try(path)
        if descriptor is not None:
            break
        if clock() >= deadline:
            return False
        sleep(0.25)
    _held["fd"], _held["start"] = descriptor, start
    if sys.platform == "win32":   # This user and SYSTEM only: a session's record names its events' secret.
        try:
            from . import windows_private
            windows_private.make_private(path, directory=False)
        except OSError:
            if session:   # A hidden session never writes its id where others could read it.
                release()
                raise
    _write(descriptor, session, app, start, kind)
    return True


def mark(session, app=None):
    """Rewrite this holder's record (``show``: a hidden session becomes the person's window, ``session`` None)."""
    if _held.get("fd") is not None:
        _write(_held["fd"], session, app, _held.get("start"))


def release():
    """Clear the record and release the lock (closing the descriptor releases the flock)."""
    descriptor = _held.pop("fd", None)
    _held.pop("start", None)
    if descriptor is not None:
        try:
            os.ftruncate(descriptor, 0)
        finally:
            os.close(descriptor)


def holder(state_directory):
    """The holder's record (``{pid, start, session, app}``), or None when unreadable."""
    try:
        record = json.loads((Path(state_directory) / LOCK).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def read_verified(state_directory, check, clock=time.monotonic, sleep=time.sleep):
    """The holder's record once its pid verifies (re-read for up to ``VERIFY_SECONDS``: its holder may be writing
    it), else None: an unverified record is never acted on."""
    deadline = clock() + VERIFY_SECONDS
    while True:
        record = holder(state_directory) or {}
        pid = record.get("pid")
        if type(pid) is int and pid != os.getpid() and check(pid, record.get("start")):
            return record
        if clock() >= deadline:
            return None
        sleep(0.2)


def live_session(state_directory, session, pid, binary, started_of=started, is_verified=None):
    """Whether the record names hidden session ``session`` held by ``pid``, and that pid is still that very
    process: the one test before any signal to a hidden app (review 4, M-A). A session whose app accepted a show is
    the person's from that decision, before its record catches up, so no forced end (the launcher's, End That Work's,
    the warden's) reaches it (``headless_window_handover``; Codex 75588369fc2 MUST 1)."""
    record = holder(state_directory) or {}
    if not session or record.get("session") != session or record.get("pid") != pid:
        return False
    from . import headless_window_handover
    if headless_window_handover.read(state_directory, session) == headless_window_handover.ACCEPTED:
        return False
    check = is_verified or (lambda candidate, start: verified(candidate, binary, start, started_of))
    return bool(check(pid, record.get("start")))


def _escape(text):
    return str(text).replace("\\", "\\\\").replace('"', '\\"')


def ask(app, busy=False, run=None, platform=None, dialog=None, failed=False):
    """The person's choice when a hidden session holds the folder and doesn't come up: True to end it (``busy``),
    else only told; never a signal without their choice. ``failed``: End That Work was chosen and the work couldn't
    be ended (the card's own words). macOS asks with ``osascript``, Windows with a task dialog
    (``headless_window_win32.ask``); elsewhere nothing is started and the answer is "quit this launch"."""
    from .external_app_names import display_name
    from .ui_text import iface_
    import subprocess
    platform = platform or sys.platform
    name = display_name(app) or iface_("an app")   # "Claude Code", never its label (break-it delta2 NIT-3).
    end, keep = iface_(END_LABEL), iface_(QUIT_LABEL)
    busy = busy and not failed
    if failed:   # The card says the same (headless_busy_card.FAILED_BODY; break-it delta2 NIT-4).
        text = iface_("Angelo is still working for {app}. Quit this launch, wait a moment, then open Angelo again.",
                      app=name)
    elif busy:
        text = iface_("Angelo is busy working for {app} without its window and hasn't come up yet. End that work now "
                      "(it stops and saves first), or quit this launch and leave it running?", app=name)
    elif platform == "win32":
        text = iface_("Angelo is working for {app} without its window, and this launch can't reach it. End it "
                      "in Task Manager, or wait for it to finish, then open Angelo again.", app=name)
    else:
        text = iface_("Angelo is working for {app} without its window, and this launch can't reach it. Quit it "
                      "from Activity Monitor, or wait for it to finish, then open Angelo again.", app=name)
    if platform == "win32" and run is None:
        if dialog is None:
            from .headless_window_win32 import ask as dialog
        try:
            return bool(dialog(text, keep, end if busy else None)) and bool(busy)
        except Exception:   # noqa: BLE001  A dialog that can't show is "quit this launch".
            return False
    if run is None and platform != "darwin":
        return False
    run = run or subprocess.run
    buttons = '{"%s", "%s"}' % (_escape(keep), _escape(end)) if busy else '{"%s"}' % _escape(keep)
    # i18n: the AppleScript below carries text translated above.
    script = ('display dialog "%s" buttons %s default button "%s" with title "Angelo" with icon caution'  # i18n: code
              % (_escape(text), buttons, _escape(keep)))
    try:
        answer = run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(busy) and answer.returncode == 0 and answer.stdout.strip() == "button returned:" + end


def _named(record):
    """The holder's app as the person reads it: its conversation's name (``external_app_names.display_name``)."""
    from .external_app_names import display_name
    record = record or {}
    return display_name(record.get("app"), record.get("kind")) or None


class Choice:
    """The person's choice still to make about the session holding the folder: ``busy`` (it was asked to come up and
    hasn't: End it or Quit) or not (an unverified holder: the person is only told, Quit). Asked by Angelo's card in
    the person's launch (``headless_window_busy``) or, when that can't show, the platform's dialog (``ask``).
    ``end()`` then ``step()`` until it answers ``ended`` (the lock is this launch's) or ``kept`` (it couldn't be
    ended); never a signal without the person's choice, and each re-checks the holder first."""

    def __init__(self, app, busy, live=None, send=None, take=None, clock=time.monotonic, revealed=None,
                 reveal_until=None, accepted=None, claim=None):
        self.app, self.busy = app, busy
        self._live, self._send, self._take, self._clock = live, send, take, clock
        self._phase, self._deadline = None, None
        self._revealed, self._reveal_until = revealed, reveal_until
        self._accepted = accepted   # () -> whether the app accepted a show: its window is coming up (follow it).
        self._claim = claim or (lambda: True)   # () -> this end holds over a show (headless_window_handover).

    @property
    def revealing(self):
        """Whether this launch still waits for the reveal it asked for (or for the folder to free) before asking."""
        return self._reveal_until is not None

    def reveal_step(self):
        """While the reveal is awaited: ``free`` (the folder is this launch's: it ended instead), ``revealed`` (the
        session's window is the person's: this launch ends), None (still waiting), then ``ask`` once
        ``REVEAL_SECONDS`` have passed. Followed on a timer: the launch's window never waits on its main thread."""
        if self._take():
            return "free"
        if self._revealed is not None and self._revealed():
            return "revealed"
        if self._clock() < self._reveal_until:
            return None
        if self._accepted is not None and self._accepted():   # An app's accepted show: still coming up, however
            return None   # long its main thread takes; Quit This Launch stays offered (Codex 15a03d118e6 MUST 4).
        self._reveal_until = None
        return "free" if self._take() else "ask"   # Never a "busy" card for a session that has just ended.

    def _follow_show(self):
        """An app's show won over End That Work: this launch follows that window up as it followed its own reveal,
        with Quit This Launch (``revealing`` again; Codex 9b6d1312725 and 87119c412a9 SHOULD)."""
        self._phase, self._reveal_until = None, self._clock()

    def quit(self):
        """Quit this launch: the reveal it asked for is withdrawn (CANCEL), the session keeps working."""
        from . import headless_window_signal as requests
        if self.busy and self._live():
            self._send(requests.CANCEL)

    def end(self):
        """End it: the session stops, saves beside its source and quits (END); ``step`` follows it."""
        from . import headless_window_signal as requests
        if not (self.busy and self._live()):
            if self.busy and self._accepted is not None and self._accepted():
                self._follow_show()   # Not live because the app accepted a show: its window is coming up.
            else:
                self._phase = "done"
        elif not self._claim():   # The app accepted a show first: its window comes up.
            self._follow_show()
        elif self._send(requests.END):
            self._phase, self._deadline = "ending", self._clock() + END_SECONDS
        else:
            self._phase = "done"

    def step(self):
        """``None`` while the session is still ending; then ``ended`` (taken), ``revealed`` (it came up as the
        person's window instead: a final save that failed brings it up with the unsaved work; Codex 5c943aa4dd4
        MUST 5) or ``kept``. A session that hasn't ended in ``END_SECONDS`` is ended harder (KILL, checked on its
        start identity) for ``REVEAL_SECONDS``."""
        from . import headless_window_signal as requests
        if self._take():
            return "ended"
        if self._revealed is not None and self._revealed():   # In any phase: END unsent because it was already
            self._phase = "done"                              # up counts too (Codex 3cacfe467e4 MUST 6).
            return "revealed"
        if self.revealing:   # A show that won over this end: followed as a reveal again (``reveal_step``).
            waited = self.reveal_step()
            if waited is None:
                return None
            if waited in ("free", "revealed"):
                return "ended" if waited == "free" else "revealed"
            self._phase = "done"   # The show no longer holds and its window isn't up.
            return "ended" if self._take() else "kept"
        if self._phase in {"ending", "killing"} and self._clock() < self._deadline:
            return None
        if self._phase == "ending" and self._live():
            if not self._claim():
                self._follow_show()
                return None
            if self._send(requests.KILL):
                self._phase, self._deadline = "killing", self._clock() + REVEAL_SECONDS
                return None
        self._phase = "done"
        return "ended" if self._take() else "kept"


def hand_over(state_directory, binary, clock=time.monotonic, sleep=time.sleep, kill=os.kill, started_of=started,
              is_verified=None, asked=ask, say=print, platform=None, windows=None, defer=False):
    """The person's own launch: take the lock, or reveal the hidden session that holds it. Returns what happened:
    ``free`` (taken), ``held`` (the person's own other window), ``revealed`` (this launch ends; the hidden session's
    window is the person's now), ``ended`` (the person chose End it; taken), ``kept`` (this launch quits). With
    ``defer``, where the person must choose it returns a ``Choice`` instead of asking here."""
    if take(state_directory, wait=0, clock=clock, sleep=sleep, started_of=started_of):
        return "free"
    check = is_verified or (lambda pid, start: verified(pid, binary, start, started_of))
    record = read_verified(state_directory, check, clock, sleep)
    if record is None:   # Unverified: never acted on; the person is told and this launch quits.
        if take(state_directory, wait=0, clock=clock, sleep=sleep, started_of=started_of):
            return "free"   # It ended meanwhile.
        app = _named(holder(state_directory))
        if defer:
            return Choice(app, False)
        asked(app, busy=False)
        return "kept"
    session, pid, app = record.get("session"), record["pid"], _named(record)
    if not session:
        return "held"   # The person's own other window: theirs to run, as two Blender windows are.
    from . import headless_window_signal as requests

    def live():
        return live_session(state_directory, session, pid, binary, started_of, is_verified)

    def send(request):
        return requests.send(pid, request, session, record.get("start"), platform, kill, windows)

    say("Angelo: bringing up the window of the work Angelo is doing for %s." % (app or "an app"))  # i18n: log line
    # An app's show the session already accepted is a reveal under way (its window comes up on its next step): this
    # launch waits for it as for its own, never "can't reach it" (Codex 08a6c51b8bd MUST 4).
    from . import headless_window_handover as handover
    accepted = handover.read(state_directory, session) == handover.ACCEPTED
    sent = accepted or (live() and send(requests.REVEAL))

    def revealed():
        current = holder(state_directory) or {}
        return current.get("pid") == pid and not current.get("session") and check(pid, current.get("start"))

    # Not delivered (its events can't be opened from here, say): never a silent exit, the person is told (break-it
    # SHOULD-2) unless the folder frees meanwhile. Delivered: End it or Quit if it hasn't come up in time.
    choice = Choice(app, sent, live, send, lambda: take(state_directory, wait=0, clock=clock, sleep=sleep,
                                                        started_of=started_of), clock, revealed,
                    clock() + REVEAL_SECONDS,
                    lambda: handover.read(state_directory, session) == handover.ACCEPTED,
                    lambda: handover.claim_end(state_directory, session))
    if defer:
        return choice
    while (waited := choice.reveal_step()) is None:
        sleep(0.25)
    if waited != "ask":
        return waited
    if not asked(app, busy=choice.busy):   # It hasn't come up: never ended on a timer, only by the person's choice.
        choice.quit()
        return "kept"
    choice.end()
    while (outcome := choice.step()) is None:
        sleep(0.25)
    return outcome
