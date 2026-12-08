# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The launcher's side of a hidden-window session (doc/angelo/mcp_headless_window.rst): the real Angelo app on a
working copy of the file, its window kept off screen, reached as the person's window is (its CLI endpoint), its life
owned through one pipe. No bpy.

* ``HiddenWindow.open``: refused while the person's own Angelo window runs (the app uses that window); starts the app
  on a working copy beside the source with the session's environment (``hidden_environment``); waits until the app's
  endpoint answers as this session's (``ANGELO_HIDDEN_SESSION``).
* The pipe: the app reads it; its end (the launcher exited or died, or ``close``) makes the app save beside the source
  and quit. ``show`` travels on it too: the app brings its window up for the person (a waiting approval is theirs to
  answer) and is from then on the person's window; the launcher lets it go.
* ``close``: asks the app to save and quit, waits, then ends it. A session past its time cap is ended here too
  (``overdue``), whatever the app does.
"""

import json
import os
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

from .headless_window_launch import (   # noqa: F401  (re-exported: how the app is started, and what is checked first)
    CREATE_BREAKAWAY_FROM_JOB, CREATE_NEW_PROCESS_GROUP, CREATE_NO_WINDOW, STARTF_FORCEOFFFEEDBACK, _allow_foreground,
    _desktop, _others_running, _popen_windows, launch_options, pipe_descriptor, start_warden)
from .headless_window_reveal import fail_visible  # noqa: E402,F401  (re-exported: a failed start's window)
from .headless_window_ending import Ending  # noqa: E402


START_SECONDS = 120.0   # A cold start of the app (the person's add-ons included) answers well within this.
QUIT_SECONDS = 45.0     # A stop that settles (STOP_WAIT), a save beside the source and a clean quit.
TERMINATE_SECONDS = 20.0   # After END the app still saves and quits (its handler); then it is killed.
SHOWN_SECONDS = 3.0   # How long show waits for the app to say its window is up and in front (headless_window_reveal).
UNCLAIMED_SECONDS = 5.0   # An app that never ran its session reads no close line: this long, then it is killed.
HIDES_FROM_START = ("win32",)   # GHOST creates the windows hidden there; a macOS app shows until Python hides it.
DEFAULT_CAPS = {"minutes": 60, "usd": 10.0, "tokens": None}
ENV_FLAG, ENV_PIPE, ENV_SESSION, ENV_SOURCE, ENV_CAPS, ENV_CLIENT = (
    "ANGELO_HIDDEN_AGENT", "ANGELO_HIDDEN_PIPE", "ANGELO_HIDDEN_SESSION", "ANGELO_HIDDEN_SOURCE", "ANGELO_HIDDEN_CAPS",
    "ANGELO_HIDDEN_CLIENT")
WINDOW_RUNNING = ("Another Angelo is running on this computer (the person's window, or another app's session without "
                  "it), so none starts here: work through the open Angelo instead, under the person's approvals, or "
                  "ask the person to close it to work on a file without its window.")
ENDED_AT_START = ("Angelo ended as it started without its window. Either access for external apps is off in Angelo "
                  "(the person turns on Preferences > AI Providers > External AI apps > \"Allow apps on this computer "
                  "to reach Angelo\"), or another Angelo started meanwhile and holds its folder; then work through "
                  "that one.")
IN_JOB = ("This app runs its programs in a Windows job that Angelo can't leave, so Angelo's window may close when this "
          "app quits, with unsaved changes. Tell the person to save in Angelo before quitting this app.")
PROCESS_LIST_UNREADABLE = ("Angelo couldn't read this computer's list of running programs (%s), so it can't tell "
                           "whether the person's Angelo is open, and starts nothing without its window. Ask the person "
                           "to open the file in Angelo, or try again.")
NO_DESKTOP = ("This app runs where Windows shows no desktop (an SSH or service session), so Angelo started from it "
              "could never show its window or ask the person for approval. Run the app in the person's own Windows "
              "session.")
TAKEN_AT_START = ("The person opened Angelo while this file was still loading, so it came up as their window: it is "
                  "theirs now, under their approvals. Calls go to Angelo's window.")
HANDOVER_SECONDS = 5.0   # How long show waits for the app's pipe thread to decide (it decides on reading the line).
SHOW_REJECTED = ("Angelo was already ending this session (its time cap, a close, or the person's End) when the show "
                 "arrived, so its window won't come up: it saves its edits next to the file and quits.")
SHOW_RECOVERED = ("Angelo was ending this session when the show arrived, and its final save failed, so its window is up "
                  "for the person with the unsaved work instead: it is their window now; calls go to it.")
SHOW_EXITED = ("Angelo ended this session (it was idle, at its cap, or closed) before it could show its window; its edits "
               "up to its last save are next to the file. Open the file again to go on.")
SHOW_PENDING = ("Angelo hasn't taken the request to show its window yet (it is busy). Its window comes up when it does, "
                "and it is then the person's; call angelo_file_status to see whether it is still hidden.")
# Never Python a .blend file brings: the app chose this file, not the person (break-it review S6).
APP_FLAGS = ("--disable-autoexec",)


class HeadlessUnavailable(RuntimeError):
    """A hidden-window session that can't start or act; ``code`` is the MCP-facing code."""

    def __init__(self, message, code="unavailable"):
        super().__init__(message)
        self.code = code


def hidden_start(environ):
    """Whether ``environ`` starts an app's hidden-window session: the flag and a session id as the launcher makes it
    (32 lowercase hex). GHOST hides the app's windows by the same rule (``GHOST_SystemWin32``), so it never hides a
    process whose Python would not run it as a session (break-it MUST-1)."""
    session = environ.get(ENV_SESSION)
    return (environ.get(ENV_FLAG) == "1" and isinstance(session, str) and len(session) == 32
            and all(c in "0123456789abcdef" for c in session))


def supported(platform=None):
    """Whether Angelo can work without its window on this platform: macOS (AppKit hides it, POSIX signals and a flock
    hand it over) and Windows (GHOST creates its windows hidden, named events and a LockFileEx byte hand it over;
    ``headless_window_win32``). Elsewhere neither the launcher nor the add-on ever starts a hidden session."""
    return (platform or sys.platform) in ("darwin", "win32")


def windows_executable_name(identity=None):
    """Angelo's Windows executable (``Angelo.exe``), from the one identity source (``angelo_identity.json``)."""
    try:
        data = identity or json.loads((Path(__file__).resolve().parents[2] / "modules" / "angelo_identity.json")
                                      .read_text(encoding="utf-8"))
        return data["windows"]["exe_stem"] + ".exe"
    except (OSError, ValueError, KeyError, TypeError):
        raise HeadlessUnavailable("Angelo's identity file was not found next to this launcher") from None


def angelo_binary(executable=None, platform=None):
    """Angelo's own executable, found from the bundled Python that runs the launcher (``<app>/.../python/bin``;
    Windows: ``<install>/<version>/python/bin/python.exe``, the executable in ``<install>``)."""
    executable = Path(executable or sys.executable).resolve()
    platform = platform or sys.platform
    if platform == "darwin":
        contents = next((parent for parent in executable.parents if parent.name == "Contents"), None)
        folder, names = (contents / "MacOS" if contents else None), ("Angelo",)
    elif platform == "win32":
        folder = executable.parents[3] if len(executable.parents) > 3 else None
        names = (windows_executable_name(),)
    else:
        folder, names = (executable.parents[3] if len(executable.parents) > 3 else None), ("angelo", "Angelo")
    for name in names:
        candidate = folder / name if folder else None
        if candidate is not None and candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise HeadlessUnavailable("Angelo's executable was not found next to this launcher's Python")


def hidden_environment(environ, pipe, session, source, caps, client, state_override=None):
    """The app's environment: the person's own (their state folder, connections and preferences: it is the window's
    app), plus the session's facts. Never a credential. ``state_override``: the state folder the launcher was given
    (``--state-dir``, as Copy Setup writes it), which the app must use too: its endpoint is the one the launcher waits
    on (Codex b54b5e18e7b MUST 6). Without one the app finds its folder as the launcher did (the same environment)."""
    environment = dict(environ)
    if state_override is not None:
        environment["ANGELO_STATE_DIR"] = str(state_override)   # product_env: wins over any deprecated spelling.
    environment.update({ENV_FLAG: "1", ENV_PIPE: str(pipe), ENV_SESSION: session, ENV_SOURCE: str(source),
                        ENV_CAPS: json.dumps(caps, sort_keys=True), ENV_CLIENT: client})
    return environment


def caps_from(value):
    """The session's caps: the defaults, narrowed by what the app asked (never widened past them)."""
    caps = dict(DEFAULT_CAPS)
    value = value if isinstance(value, dict) else {}
    for key in ("minutes", "usd", "tokens"):
        asked = value.get(key)
        if type(asked) in (int, float) and asked > 0 and (caps[key] is None or asked <= caps[key]):
            caps[key] = asked
    return caps


def display(platform=None):
    """The module that hides and shows this app's windows: ``hide_app``, ``show_app``, ``hidden_state``,
    ``end_activity``, ``on_reopen``, the same calls on macOS (AppKit) and Windows (Win32)."""
    if (platform or sys.platform) == "win32":
        from . import headless_window_win32 as module
    else:
        from . import headless_window_appkit as module
    return module


def _quit_alone(child, seconds=1.0):
    """Whether the app exits on its own within ``seconds`` of its show line failing to go."""
    try:
        return child is not None and child.wait(timeout=seconds) is not None
    except subprocess.TimeoutExpired:
        return False


def _drop(pipe):
    """Close a pipe whose app has gone without a second failing flush: its finalizer would print one (Windows
    answers a write to a pipe nobody reads with EINVAL, a Windows test machine 2026-11-26)."""
    try:
        pipe.close()   # Flushes again and fails, but closes the descriptor on the way out.
    except OSError:
        pass


class HiddenWindow(Ending):
    """One hidden app per launcher session (its waits, signals and endings: ``headless_window_ending.Ending``). Tool
    calls run on threads of their own: every change happens under ``lifecycle``, held for the change only, and a call
    acts only on the session its ``ticket`` names (doc: "One session per call on the launcher")."""

    def __init__(self, client, state_directory, *, status=None, binary=None, environ=None, platform=None,
                 popen=subprocess.Popen, clock=time.monotonic, sleep=time.sleep, others_running=None, desktop=None,
                 state_override=None, warden=None):
        self.client, self.state, self.state_override = client, Path(state_directory), state_override
        # The session's warden (headless_window_warden), for a real process only: a test's stand-in child has none.
        self.warden = warden if warden is not None else (start_warden if popen is subprocess.Popen else None)
        self.status = status   # status() -> the endpoint's status dict, or None when nothing answers.
        self.binary, self.environ = binary, dict(os.environ if environ is None else environ)
        self.platform = platform or sys.platform
        self.popen, self.clock, self.sleep = popen, clock, sleep
        self.others_running = others_running or _others_running
        self.desktop = desktop or _desktop   # desktop(platform): whether a window started here can show to anyone.
        self.child = self.pipe = self.session = self.source = self.working = self.warden_process = None
        self.started, self.caps, self.seen = None, dict(DEFAULT_CAPS), False   # seen: its app answered as the session.
        self.in_job = False   # Started inside the client's job: it may end when the client quits.
        self.released = []   # Windows ``show`` gave the person: still this user's Angelo while they run.
        self.binary_used = binary
        self.writing, self.timer = threading.Lock(), None   # The pipe's writers; the time cap's own timer.
        # phase: None, "starting" (reserved, then installed, not yet answering) or "ready"; ``ready`` is the current
        # attempt's own event (a new one for each attempt: one attempt's end never wakes or marks another's waiters).
        self.lifecycle, self.epoch, self.phase, self.ready = threading.RLock(), 0, None, threading.Event()
        self.taken = None   # (file, process) of a session the person took over: reported while that window runs.
        # Detached sessions not yet ended, and the threads opening, closing and reaping (a new start waits for the
        self.closing, self.openers, self.closers, self.reapers = [], set(), set(), []   # first, shutdown for all).
        self.shutting_down = False

    def _running(self):
        """Under ``lifecycle``: whether a ready session runs and is still hidden. One whose lock record now names no
        session for that very process is the person's (their launch, a file they opened, a failed final save brought
        it up): let go here, never reported or reused as hidden. An unreadable record is not a take-over."""
        if self.phase != "ready" or self.child is None or self.child.poll() is not None:
            return False
        if self.seen and self.session and self.taken_by_person(self.child):
            self._let_go()
            return False
        return True

    @property
    def opened(self):
        with self.lifecycle:
            return self._running()

    def ticket(self, starting=False):
        """``(epoch, file)`` of the session running now, or None: what a tool call binds itself to. ``starting``:
        also a start not answering yet (a close cancels it; a status says it is starting)."""
        with self.lifecycle:
            if self._running() or (starting and self.phase == "starting"):
                return self.epoch, self.source
            return None

    @property
    def taken_over(self):
        """The file of a session the person took over, while its window runs (then None)."""
        taken = self.taken
        if taken is not None and taken[1].poll() is not None:
            self.taken = taken = None
        return taken[0] if taken else None

    def _let_go(self):
        """Under ``lifecycle``: the session is the person's window now; nothing here ends it or removes its file."""
        with self.writing:
            if self.pipe is not None:
                _drop(self.pipe)   # Its end is no end for a shown session (headless_window_pipe).
        self._stop_timer()
        self._stop_warden()
        self.released.append(self.child)
        self.taken = (self.source, self.child)
        self._clear()   # An accepted show's decision stays: the app removes it when it ends (MUST 6).

    def _clear(self):
        """Under ``lifecycle``: no session now; the attempt that was is done (its own waiters wake)."""
        self.child = self.pipe = self.working = self.session = self.warden_process = None
        self.phase = None
        self.ready.set()
        self.ready = threading.Event()
        self.epoch += 1

    def _send(self, message):
        with self.writing:
            if self.pipe is None:
                raise HeadlessUnavailable("No file is open without Angelo's window.", code="no_file")
            self.pipe.write(json.dumps(message) + "\n")
            self.pipe.flush()

    def open(self, path, caps=None):
        """``_open`` from a thread the launcher's end waits for (``shutdown``), so its cleanup always runs."""
        if self.shutting_down:
            raise HeadlessUnavailable("This app's connection to Angelo is ending.", code="unavailable")
        self.openers.add(threading.current_thread())
        try:
            return self._open(path, caps)
        finally:
            self.openers.discard(threading.current_thread())

    def _open(self, path, caps=None):
        """Start the hidden app on ``path`` (an absolute ``.blend``); refused while the person's window runs. An open
        reserves its start in one step (``phase`` starting): a second open of that file joins it (waits on that
        attempt's own event); another file replaces it, after the person's take-over of a ready one is read back (a
        window the person has is never detached as hidden)."""
        if not supported(self.platform):
            raise HeadlessUnavailable("The agent without Angelo's window is available on macOS and Windows.")
        from . import hidden_copy as working_copy
        source = working_copy.check_source(path)
        replaced = join = None
        with self.lifecycle:
            if self.shutting_down:   # Read under the lock shutdown sets it under: no start after its close (r8 M1).
                raise HeadlessUnavailable("This app's connection to Angelo is ending.", code="unavailable")
            if self.phase is not None and str(source) == str(self.source):
                if self._running():
                    return self._reused(source)
                if self.phase == "starting":
                    join = (self.epoch, self.ready)
            if join is None:
                if self.phase == "ready" and self.child is not None and self.seen \
                        and self.taken_by_person(self.child):
                    self._let_go()   # The person's window: kept as theirs; the start below is refused.
                elif self.phase is not None:
                    replaced = self._detach()
                self.epoch += 1
                self.phase, self.source, self.ready = "starting", source, threading.Event()
                mine = (self.epoch, self.ready)
        if join is not None:   # That very start is under way: its outcome is this call's too.
            join[1].wait(START_SECONDS + QUIT_SECONDS)
            with self.lifecycle:
                if self.epoch == join[0] and self._running():
                    return self._reused(source)
            raise HeadlessUnavailable("Angelo did not start without its window for this file.", code="unavailable")
        if replaced is not None:
            self._end(replaced)
        try:   # Outside the lock (a large file's copy on a slow volume): status and close still answer meanwhile.
            self._await_closing()   # One Angelo per state folder: a session still saving and quitting goes first.
            prepared = self._prepare(source, caps, working_copy, mine[0])
        except BaseException:
            with self.lifecycle:
                if self.epoch == mine[0]:
                    self._clear()   # The reservation goes; its waiters wake and fail with it.
            raise
        with self.lifecycle:
            installed = self.epoch == mine[0] and self.phase == "starting"
            if installed:
                self._install(prepared)
        if not installed:   # Closed or replaced meanwhile: its pipe closes first so it ends, then its copy goes.
            _drop(prepared["pipe"])
            self._end(prepared["detached"])
            raise HeadlessUnavailable("Another call closed or replaced this file while it was opening.",
                                      code="unavailable")
        return self._come_up(mine[0], mine[1], prepared["session"], prepared["child"], source)

    def _prepare(self, source, caps, working_copy, epoch):
        """Outside ``lifecycle``: the checks, the working copy and the app's process. Each resource is released on a
        failure from the moment it is taken (the copy, the pipe's ends, the app)."""
        binary = self.binary or angelo_binary(platform=self.platform)
        with self.lifecycle:   # The person's Angelo, whether or not it listens to apps: one process writes their
            # state folder at a time. A window ``show`` released is the person's now, though still this launcher's child.
            self.released = [child for child in self.released if child.poll() is None]   # Reaps the ended ones.
            released = bool(self.released)
        if released or self.others_running(binary):
            raise HeadlessUnavailable(WINDOW_RUNNING, code="window_running")
        if not self.desktop(self.platform):
            raise HeadlessUnavailable(NO_DESKTOP, code="no_desktop")
        copy, identity = working_copy.claim(source)
        if copy is None:   # A read-only folder: the app would open the source itself, and its saves go beside it.
            raise HeadlessUnavailable("The file's folder can't be written, so Angelo can't work on it without its "
                                      "window (its changes are saved next to it).", code="read_only")
        with self.lifecycle:   # Closed or replaced while the file was copied: nothing is started (MUST 1).
            if self.epoch != epoch or self.phase != "starting":
                working_copy.discard(copy, source, identity)
                raise HeadlessUnavailable("Another call closed or replaced this file while it was opening.",
                                          code="unavailable")
        session, caps, read, write, output = secrets.token_hex(16), caps_from(caps), None, None, subprocess.DEVNULL
        try:
            read, write = os.pipe()
            # ANGELO_HIDDEN_APP_LOG: where the hidden app's own output goes, for a proof or a support case.
            log = self.environ.get("ANGELO_HIDDEN_APP_LOG")
            output = open(log, "ab") if log else subprocess.DEVNULL
            options, token = launch_options(read, self.platform)
            options.update(stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                           env=hidden_environment(self.environ, token, session, source, caps, self.client,
                                                  self.state_override))
            command = [str(binary), *APP_FLAGS, str(copy)]
            child, in_job = (_popen_windows(self.popen, command, options) if self.platform == "win32"
                             else (self.popen(command, **options), False))
            pipe = os.fdopen(write, "w", buffering=1, encoding="utf-8")
        except (OSError, ValueError) as error:
            if write is not None:
                os.close(write)
            working_copy.discard(copy, source, identity)
            raise HeadlessUnavailable("Angelo could not start without its window (%s)" % error) from None
        finally:
            if read is not None:
                os.close(read)
            if output is not subprocess.DEVNULL:
                output.close()   # The child holds its own descriptor.
        return {"binary": binary, "child": child, "session": session, "working": (copy, identity), "in_job": in_job,
                "caps": caps, "pipe": pipe, "detached": {"child": child, "session": session, "source": source,
                                                        "working": (copy, identity), "warden": None, "seen": False}}

    def _reused(self, source):   # Every successful open says what the first one said about the client's job.
        reused = {"ok": True, "reused": True, "file": str(source)}
        return dict(reused, ends_with_app=True, warning=IN_JOB) if self.in_job else reused

    def _install(self, prepared):
        """Under ``lifecycle``, for the reservation still current: the prepared app is the session (not answering)."""
        self.binary_used = prepared["binary"]
        self.child, self.session, self.working = prepared["child"], prepared["session"], prepared["working"]
        self.in_job, self.caps, self.started, self.seen = prepared["in_job"], prepared["caps"], self.clock(), False
        self.pipe = prepared["pipe"]
        self._start_warden()

    def _come_up(self, epoch, event, session, child, source):
        """Outside ``lifecycle``: the handshake and readiness of the start ``epoch``. Any failure on the way (the app
        exiting during its load, before it read a line, included) ends that start and discards its untouched copy."""
        try:
            with self.writing:   # The app acts only on a pipe whose first line names its session.
                if self.epoch != epoch or self.pipe is None:
                    raise HeadlessUnavailable("The file was closed while Angelo started.", code="unavailable")
                self.pipe.write(json.dumps({"session": session}) + "\n")
                self.pipe.flush()
            deadline = self.clock() + START_SECONDS
            while self.clock() < deadline and child.poll() is None and self.epoch == epoch:
                if self.taken_by_person(child):   # The person's launch brought it up while it loaded (MUST 3).
                    with self.lifecycle:
                        if self.epoch == epoch:
                            self.seen = True
                            self._let_go()   # Theirs: let go with its file; this attempt's waiters wake.
                    event.set()
                    raise HeadlessUnavailable(TAKEN_AT_START, code="window_running")
                status = self.status() if self.status else None
                if isinstance(status, dict) and status.get("hidden_session") == session:
                    with self.lifecycle:
                        if self.epoch != epoch:
                            break
                        # The time cap on a timer of its own (break-it review 2, S4), counted from readiness: a short
                        # cap never ends a start that is still coming up; ``overdue`` counts from here too.
                        self.seen, self.started, self.phase = True, self.clock(), "ready"
                        self.timer = threading.Timer(self.caps["minutes"] * 60 + QUIT_SECONDS, self._expire, (epoch,))
                        self.timer.daemon = True
                        self.timer.start()
                        event.set()
                        caps, in_job = self.caps, self.in_job
                    ready = {"ok": True, "file": str(source), "hidden": True, "caps": caps}
                    return dict(ready, ends_with_app=True, warning=IN_JOB) if in_job else ready
                self.sleep(0.5)
        except OSError:
            pass   # The app went before it read its first line: the start failed (below).
        ended = child.poll() is not None
        self.close(epoch)
        event.set()   # This attempt's own waiters fail with it.
        if ended:
            raise HeadlessUnavailable(ENDED_AT_START, code="unavailable")
        raise HeadlessUnavailable("Angelo did not start without its window in time.", code="unavailable")

    def _bound(self, epoch):
        """Under ``lifecycle``: the running session, and the one ``epoch`` names when given; else no_file."""
        if not self._running() or (epoch is not None and epoch != self.epoch):
            raise HeadlessUnavailable("No file is open without Angelo's window.", code="no_file")

    def decline(self, card, epoch=None):
        """The app's decline of the card ``card`` (``headless_window_relay.card_id``): the one answer an app gives."""
        if type(card) is not str or len(card) != 16 or any(c not in "0123456789abcdef" for c in card):
            raise ValueError("card is the 16-character card from angelo_read's state.approval")
        with self.lifecycle:
            self._bound(epoch)
            self._send({"decline": card})

    def show(self, epoch=None):
        """Bring the app's window up for the person (``angelo_show``) and let it go: from now on it is the person's
        window, their approvals and their file; nothing here ends it or removes its file. The app decides on its
        pipe's thread (``headless_window_handover``): accepted, the warden goes, the pipe closes and the window comes
        up (``{"file", "shown", "front"}`` as the app reports them); rejected (its end had begun: its cap, a close,
        the person's End), it ends with its edits saved and nothing is promised; no decision within
        ``HANDOVER_SECONDS`` (its Python is held), the session stays as it is and the caller is told so. A show line
        the app never read is a failed hand-over."""
        from . import headless_window_handover as handover
        failed = None
        with self.lifecycle:
            self._bound(epoch)
            source, session, in_job, child = self.source, self.session, self.in_job, self.child
            if not _allow_foreground(child, self.platform) and self.platform == "win32":   # Before the line.
                print("Angelo: Windows did not let this app pass the foreground to Angelo; it may come up behind.")
            try:
                self._send({"show": True})
                decision = self._decision(session)
            except (OSError, HeadlessUnavailable):   # Its pipe closed: it quit on its own as the line went (nothing
                decision = "exited" if _quit_alone(child) else "unsent"   # ended it yet), or the line failed.
            if decision == handover.ACCEPTED:
                self._stop_warden()
                with self.writing:
                    if self.pipe is not None:
                        _drop(self.pipe)   # After an accepted show the app no longer ends with the pipe.
                        self.pipe = None
                self._stop_timer()   # The person's window now: no cap of the app's ends it. Its decision stays
                self.released.append(child)   # on disk for the app's life (every forced end reads it).
                self.taken = (source, child)   # Reported as the person's while it runs.
                self._clear()
            elif decision in (handover.REJECTED, handover.ENDING, "unsent", "exited"):
                failed = self._detach()   # The decision stays as written for the app's life (r8 MUST 2).
        if failed is not None:   # It ends with its edits saved next to the file, as a close does.
            outcome = self._end(failed)
            if outcome == "kept":   # Its final save failed: its window is up with the unsaved work (MUST 5).
                raise HeadlessUnavailable(SHOW_RECOVERED, code="not_closed")
            if decision in (handover.REJECTED, handover.ENDING):
                raise HeadlessUnavailable(SHOW_REJECTED, code="ending")
            if decision == "exited":   # Before a decision, or as the line was written (Codex 2ec8adf5408 SHOULD).
                raise HeadlessUnavailable(SHOW_EXITED, code="ended")
            raise HeadlessUnavailable("Angelo's window could not be handed to the person: the hidden Angelo did not "
                                      "take the request and ends with its edits saved next to the file.",
                                      code="handoff_failed")
        if decision is None:
            raise HeadlessUnavailable(SHOW_PENDING, code="show_pending")
        shown = dict(self.shown_fact(session), file=source)
        return dict(shown, ends_with_app=True, warning=IN_JOB) if in_job else shown
