# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How the launcher reads and ends a hidden-window session (``headless_window.HiddenWindow``'s other half): what
the app says once shown, whether a process is still that session (the lock record, the one authority before any
signal), whether a start never ran its session, and the end of a detached session outside the lifecycle lock. No
bpy. The timings are ``headless_window``'s (read at call time: it imports this module)."""

import json
import subprocess
import threading


class Ending:
    def shown_fact(self, session):
        """``{"shown", "front"}`` as the app reports them for ``session``, waiting up to ``SHOWN_SECONDS`` for it to
        come to the front; unknown is never claimed."""
        from . import headless_window as hw
        deadline, fact = self.clock() + hw.SHOWN_SECONDS, None
        while True:
            try:
                status = self.status() if self.status else None
            except Exception:   # noqa: BLE001 - an endpoint that doesn't answer confirms nothing.
                status = None
            found = status.get("shown") if isinstance(status, dict) else None
            if isinstance(found, dict) and found.get("session") == session:
                fact = found
                if fact.get("front"):
                    break
            if self.clock() >= deadline:
                break
            self.sleep(0.25)
        return {"shown": bool(fact and fact.get("visible")), "front": bool(fact and fact.get("front"))}

    def live(self, session, child):
        """Whether ``child`` is still this hidden session, by the one authority: the state folder's lock record names
        ``session`` and the child's pid, verified (``headless_window_lock.live_session``). The person's window (after
        show), an unreadable record or an unverified pid are not: never signalled (review 4, M-A)."""
        from . import headless_window_lock
        try:
            return headless_window_lock.live_session(self.state, session, child.pid, self.binary_used)
        except Exception:   # noqa: BLE001 - unknown is never a hidden session.
            return False

    def unclaimed(self, child, seen=None):
        """``child`` never answered as this session and no window of it shows: its app never ran the session (a
        blocked start, an add-on's register() that never returns, a desktop nobody sees), so nothing else owns or
        shows it. Windows only: GHOST hides from the start there, while a macOS app shows until its Python hides it."""
        from . import headless_window as hw
        if (self.seen if seen is None else seen) or self.platform not in hw.HIDES_FROM_START:
            return False
        if self.taken_by_person(child):   # The person's launch brought it up before it answered: theirs (MUST 3).
            return False
        try:
            return not self.shows(child)
        except Exception:   # noqa: BLE001 - unknown is never ended.
            return False

    def shows(self, child):
        """Whether any GHOST window of ``child`` is visible (Windows)."""
        from . import headless_window_win32
        _ctypes, _wintypes, user32 = headless_window_win32._user32()
        return any(user32.IsWindowVisible(hwnd) for hwnd in headless_window_win32.own_windows(child.pid))

    def close(self, epoch=None):
        """Ask the app to stop, save beside the source and quit (``close`` on the pipe); while the lock record still
        names this session, wait for it and end it if it hangs, re-checking before each signal. Anything else (the
        person took it over, or it can't be told) is let go, never signalled. ``epoch``: only that session (a tool
        call's ticket, the cap's timer). Returns ``ended`` (the app quit), ``kept`` (it runs on as the person's
        window, its record says so: a final save that failed brought it up with the unsaved work, or the person took
        it over), ``unknown`` (it still runs and its record can't tell), or None (nothing of that session to close)."""
        with self.lifecycle:
            if epoch is not None and epoch != self.epoch:
                return None
            detached = self._detach()
        return None if detached is None else self._end(detached)

    def _detach(self):
        """Under ``lifecycle``: take the session out (its close line written, its pipe closed); ``_end`` follows it."""
        from .headless_window import _drop
        if self.phase is None:   # Nothing running or reserved.
            return None
        with self.writing:
            pipe = self.pipe
            if pipe is not None:
                try:
                    pipe.write(json.dumps({"close": True}) + "\n")
                    pipe.close()
                except OSError:
                    _drop(pipe)
        self._stop_timer()
        self.closers.add(threading.current_thread())   # Its _end follows in this thread: waited for from now (r8).
        detached = {"child": self.child, "session": self.session, "source": self.source, "working": self.working,
                    "warden": self.warden_process, "seen": self.seen}
        self.warden_process = None   # Kept running until the app ended: a launcher dying meanwhile is still covered.
        if self.child is not None:
            self.closing.append(self.child)   # Still this launcher's until its end is known (MUST 2).
        self._clear()   # The attempt's own waiters wake and fail with it.
        return detached

    def _end(self, detached):
        """Outside ``lifecycle``: wait for a detached session to quit, end it if it hangs while it is still this
        session, and discard its copy only once it ended unedited. The launcher's end waits for it (``closers``)."""
        import threading
        self.closers.add(threading.current_thread())
        try:
            return self._ending(detached)
        finally:
            self.closers.discard(threading.current_thread())

    def _ending(self, detached):
        from . import headless_window as hw
        child, session = detached["child"], detached["session"]
        ended = child is None or child.poll() is not None
        if child is not None and not ended and self.live(session, child):
            try:
                child.wait(timeout=hw.QUIT_SECONDS)
                ended = True
            except subprocess.TimeoutExpired:
                from . import headless_window_signal as requests
                from . import headless_window_handover as handover
                for request in (requests.END, requests.KILL):
                    if not self.live(session, child) or not handover.claim_end(self.state, session):
                        break   # The person's window meanwhile (a show accepted first), or can't be told: let go.
                    try:
                        if request == requests.END:   # Its handler still stops, saves and quits.
                            requests.send(child.pid, request, session, platform=self.platform,
                                          kill=lambda _pid, number: child.send_signal(number))
                        else:
                            child.kill()   # Through the child's own handle: never another process.
                        child.wait(timeout=hw.TERMINATE_SECONDS)
                        ended = True
                        break
                    except (subprocess.TimeoutExpired, ProcessLookupError):
                        continue
        if child is not None and not ended and not self.taken_by_person(child) and not self.live(session, child):
            try:   # Not this session's record yet (closed before it claimed it) nor the person's: its pipe is closed,
                child.wait(timeout=hw.QUIT_SECONDS)   # so it ends; its untouched copy goes once it has (MUST 3).
                ended = True
            except subprocess.TimeoutExpired:
                pass
        if child is not None and not ended and self.unclaimed(child, detached["seen"]):
            try:   # Its Python never ran the session (break-it MUST-1): still this launcher's own, and nobody sees it.
                child.wait(timeout=hw.UNCLAIMED_SECONDS)   # The close line, if it reads it after all.
                ended = True
            except subprocess.TimeoutExpired:
                # Read again after the grace (break-it delta2 NIT-2): a window that came up meanwhile, or a session
                # that started after all, is someone's now and is never ended this way.
                from . import headless_window_handover as handover
                if self.unclaimed(child, detached["seen"]) and not self.live(session, child) \
                        and handover.claim_end(self.state, session):   # Never past a hand-over (r8 MUST 4).
                    child.kill()   # Through the child's own handle: never another process.
                    try:
                        child.wait(timeout=hw.TERMINATE_SECONDS)
                        ended = True
                    except subprocess.TimeoutExpired:
                        pass
        verified = False
        if not ended:   # Still running and not ours to end: the person's (its record says so), or unknown.
            verified = self.taken_by_person(child)
            with self.lifecycle:
                self.released.append(child)
                if verified:   # Reported as theirs while it runs (Codex 3cacfe467e4 MUST 4).
                    self.taken = (detached["source"], child)
        if detached["working"] is not None and ended:
            from . import hidden_copy as working_copy
            copy, identity = detached["working"]
            working_copy.discard(copy, detached["source"], identity)   # Only while it is the copy the launcher made.
        if ended and detached["warden"] is not None:
            try:
                detached["warden"].terminate()
            except OSError:
                pass
        if not ended and not verified and detached["working"] is not None:
            self._reap_later(child, detached)   # Its untouched copy goes once it does end (MUST 2).
        with self.lifecycle:
            if child in self.closing:
                self.closing.remove(child)
        return "ended" if ended else "kept" if verified else "unknown"

    def _reap_later(self, child, detached):
        """A detached session that runs on, neither this session's nor the person's by its record: a thread waits
        for it to end and discards its copy if that is still the untouched one (``hidden_copy.discard`` checks)."""
        import threading

        def reap():
            try:
                child.wait()
            except Exception:   # noqa: BLE001 - nothing to discard after.
                return
            from . import hidden_copy as working_copy
            copy, identity = detached["working"]
            working_copy.discard(copy, detached["source"], identity)
        thread = threading.Thread(target=reap, daemon=True, name="AngeloHiddenReap")
        self.reapers.append(thread)
        thread.start()

    def taken_by_person(self, child):
        """Whether the lock record, readable, names ``child``'s pid with no session: shown as the person's window."""
        from . import headless_window_lock
        try:
            record = headless_window_lock.holder(self.state)
        except Exception:   # noqa: BLE001 - unknown is never a take-over.
            return False
        return isinstance(record, dict) and record.get("pid") == child.pid and not record.get("session")

    def _stop_warden(self):
        process, self.warden_process = self.warden_process, None
        if process is not None:
            try:
                process.terminate()   # The launcher's own child: nothing else is ever signalled this way.
            except OSError:
                pass

    def _start_warden(self):
        if self.warden is not None and self.child is not None:   # Ends it if this launcher dies and it can't.
            self.warden_process = self.warden(self.child, self.session, self.state, self.binary_used, self.platform)

    def session_of(self, epoch):
        with self.lifecycle:
            return self.session if self.epoch == epoch else None

    def phase_of(self, epoch):
        """The phase of the attempt ``epoch`` (starting, ready), or None once it is gone: read in one step."""
        with self.lifecycle:
            return self.phase if self.epoch == epoch else None

    def _decision(self, session):
        """The app's hand-over decision on the show line just sent, waited for up to ``HANDOVER_SECONDS``. Its
        record stays for the app's life; a session whose record already names that very process with no session has
        been handed over, whatever this read missed (Codex 08a6c51b8bd MUST 3)."""
        from . import headless_window_handover as handover
        from . import headless_window as hw
        deadline = self.clock() + hw.HANDOVER_SECONDS
        while True:
            decision = handover.read(self.state, session)
            if decision is None and self.child is not None and self.taken_by_person(self.child):
                decision = handover.ACCEPTED
            if decision is None and self.child is not None and self.child.poll() is not None:
                return "exited"   # It ended before deciding (an idle end or a cap finishing): terminal (MUST 5).
            if decision is not None or self.clock() >= deadline:
                return decision
            self.sleep(0.1)

    def overdue(self):
        """Past the session's time cap and the app's own quit: the launcher's backstop (break-it review S8)."""
        from . import headless_window as hw
        with self.lifecycle:
            return (self._running() and self.started is not None
                    and self.clock() - self.started > self.caps["minutes"] * 60 + hw.QUIT_SECONDS)

    def close_if_overdue(self):
        """Close the session only if it is past its cap, checked and taken out in one step."""
        from . import headless_window as hw
        with self.lifecycle:
            if not (self._running() and self.clock() - self.started > self.caps["minutes"] * 60 + hw.QUIT_SECONDS):
                return None
            detached = self._detach()
        return self._end(detached)

    def shutdown(self, seconds=120.0):
        """The launcher ends (its client quit): its session ends as a close ends it, and every open and reaper under
        way finishes its cleanup first, within ``seconds``, so no placeholder or untouched copy outlives a launcher
        that ended in order (Codex 15a03d118e6 MUST 1). A launcher killed outright gets the warden instead."""
        import threading
        import time
        with self.lifecycle:   # No open reserves from now on: each reads this under the lock (Codex 9b6d1312725
            self.shutting_down = True   # MUST 1); one that reserved before is the close's below.
        self.close()
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:   # Again until none is left: a close's end can start a reaper late.
            busy = [thread for thread in list(self.openers) + list(self.closers) + list(self.reapers)
                    if thread is not threading.current_thread() and thread.is_alive()]
            if not busy:
                return
            busy[0].join(max(0.0, min(1.0, deadline - time.monotonic())))

    def _await_closing(self):
        """Wait (bounded) for every session a close took out to end or be let go; else this open is refused."""
        from . import headless_window as hw
        deadline = self.clock() + hw.QUIT_SECONDS + hw.TERMINATE_SECONDS + hw.UNCLAIMED_SECONDS
        while True:
            with self.lifecycle:
                self.closing = [child for child in self.closing if child.poll() is None]
                if not self.closing:
                    return
            if self.clock() >= deadline:
                raise hw.HeadlessUnavailable("The file this app had open is still saving and closing; try again in a "
                                          "moment.", code="busy")
            self.sleep(0.2)

    def _stop_timer(self):
        if self.timer is not None and self.timer is not threading.current_thread():
            self.timer.cancel()

    def _expire(self, epoch):
        """The time cap's timer: ends only the session it was started for."""
        self.close(epoch)

    def ours(self, status):
        """Whether an endpoint's ``status`` is this session's hidden app, not the person's window."""
        found = bool(self.session) and isinstance(status, dict) and status.get("hidden_session") == self.session
        self.seen = self.seen or found
        return found
