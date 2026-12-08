# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The team account at quit and across an add-on reload, a part of ``team_account.TeamAccount`` in its own module.

Contract: doc/angelo/ai_providers.rst, "A rotated token the store refuses".

``_save_at_quit`` lets a token being presented be stored and tries once more to save an unsaved one; ``_hand_off``
gives a token only this process holds (with its sign-in id, the consumed predecessor it replaced and the holder lock)
to the next account in this process (an add-on reload), which ``_take_handoff`` adopts at restore (``_task_restore``).
Memory only, never stored.

Standard library only; no bpy.
"""

import contextlib
import threading
import time

from .display_text import Text
from .team_account_refresh import HOLDER_TRIES, QUIT_LOCK_WAIT
from .team_errors import HELD_ELSEWHERE
from .team_refresh_marks import RecordError
from .team_token_store import STORE_UNREAD
from .team_view import END_NONE, OFFLINE, SIGNED_OUT

_handoff, _handoff_lock = {}, threading.Lock()  # An unsaved token for the next account in this process (memory only).


class QuitTasks:
    def _save_at_quit(self, timeout):
        """At quit: wait up to ``timeout`` s while a token is being presented, then try once more to save an unsaved
        token (``QUIT_LOCK_WAIT`` for the locks). Never raises."""
        start = time.monotonic()
        while not self._refresh_lock.acquire(timeout=0.05):
            held = self._unsaved or self._pending_gen or self._kept_marked
            limit = timeout if self._presenting or self._committing else QUIT_LOCK_WAIT if held else 0
            if time.monotonic() - start >= limit:
                return
        try:
            if not (self._unsaved or self._pending_gen or self._kept_marked):
                return
            with self._lock:
                epoch, kept = self._epoch, self._kept_marked
            with self._process_lock(QUIT_LOCK_WAIT):
                if kept and not self._sid_ended_now(self._kept_sid or self._sid):   # Unused: the others may present it later (never a
                    # sign-in that ended, its ending folded or not, a Sign Out covering it: that mark is the ending's).
                    with contextlib.suppress(RecordError):
                        self._record.unmark(kept)
                        with self._lock:
                            if self._kept_marked == kept:
                                self._kept_marked = ""
                        self._release_holder_if_free()
                if self._unsaved or self._pending_gen:
                    self._settle(epoch, quitting=True)
        except Exception:  # noqa: BLE001 - quitting never fails here; the hand-off still runs (``close``).
            return
        finally:
            self._refresh_lock.release()

    def _take_holder(self):
        """Hold ``team-unsaved.lock``; another process's ``held_elsewhere`` probe holds it for a moment, so retry."""
        holder = self._record.holder
        for _attempt in range(HOLDER_TRIES):
            try:
                if holder is None or holder.take():
                    break
            except OSError:
                return  # The others then can't tell this window is alive; they still never present a marked token.
            time.sleep(0.01)
        self._release_holder_if_free()  # A sign-out or a save meanwhile cleared what it was taken for.

    def _release_holder_if_free(self):
        with self._lock:  # Checked and released together: a token unsaved meanwhile on another thread keeps it.
            holder = self._record.holder  # ``_hand_off`` may detach it.
            if not self._unsaved and not self._kept_marked and holder is not None:
                try:
                    holder.release()
                except OSError:
                    pass  # The OS releases it when this process ends.

    def _hand_off(self):
        """After ``close``: a token only this process holds goes to the next account here (an add-on reload), with
        the holder lock, its sign-in id and acceptance time, instead of being lost; so does work still in flight (endings
        and sweeps the lock held up, revokes never sent, a repair waiting, endings of a record in memory). At quit it
        ends with the process. Memory only, never stored."""
        with self._lock:
            token = self._refresh_token
            # Also one whose stored item can't be read back: the next account here couldn't restore it from the store.
            keep = bool(token) and (self._unsaved or self._kept_marked == token or self._pending_gen
                                    or self._view.stored == "unreadable")
            work = {"cleanup": list(self._cleanup or []), "revoke_later": list(self._revoke_later),
                    "repair": self._repair_pending, "ended_memory": dict(self._ended_memory),
                    "ended_gens": dict(self._ended_gens)}
            entry = {"token": token, "generation": self._generation, "unsaved": self._unsaved,
                     "kept": self._kept_marked == token, "pending": self._pending_gen,
                     "shared": self._shared_sign_in, "holder": self._record.holder, "sid": self._kept_sid or self._sid,
                     "accepted_at": self._accepted_at, "accepted_seen": self._accepted_seen, "stored": self._view.stored,
                     "used": list(self._used_preds)} if keep else None
            if entry is not None or any(work.values()):
                entry = dict(entry or {"token": "", "holder": None}, work=work)
            if keep:  # First: the next account owns it now; nothing this closed one does releases it.
                self._record.holder = None
                self._unsaved, self._kept_marked, self._pending_gen = False, "", False
            # Else a token being presented keeps its flags: its late answer is stored, or handed off, by their rules.
            self._handed_off = True  # An answer that arrives after this hands its unsaved token off too.
        if entry is None:
            self._release_holder_if_free()
            return
        if not entry["token"]:
            self._release_holder_if_free()
        with _handoff_lock:
            _handoff[(self.console_url, str(self._record.path))] = entry

    def _take_handoff(self, epoch):
        """At restore: adopt a token the previous account in this process handed off. True when one was adopted."""
        with _handoff_lock:
            entry = _handoff.pop((self.console_url, str(self._record.path)), None)
            stale = [_handoff.pop(key) for key in list(_handoff)]  # One account per process: the others are gone.
        for other in stale:
            with contextlib.suppress(OSError):
                if other["holder"] is not None:
                    other["holder"].release()
        if entry is None:
            return False
        work = entry.get("work") or {}
        with self._lock:   # Work in flight is computer-wide: adopted whatever this account shows.
            self._cleanup = (self._cleanup or []) + [r for r in work.get("cleanup", ()) if r not in (self._cleanup or [])] \
                or self._cleanup
            self._revoke_later.extend(t for t in work.get("revoke_later", ()) if t not in self._revoke_later)
            self._repair_pending = self._repair_pending or work.get("repair", False)
            for key, value in work.get("ended_memory", {}).items():
                self._ended_memory.setdefault(key, value)
            for key, value in work.get("ended_gens", {}).items():
                self._ended_gens.setdefault(key, value)
        if not entry["token"]:
            return False
        if entry["holder"] is not None:
            self._record.holder = entry["holder"]  # Still held by this process.
        with self._lock:
            stale = epoch != self._epoch
            if not stale:
                self._refresh_token, self._generation = entry["token"], entry["generation"]
                self._unsaved, self._pending_gen = entry["unsaved"], entry["pending"]
                self._shared_sign_in, self._kept_marked = entry["shared"], entry["token"] if entry["kept"] else ""
                self._sid, self._used_preds = entry["sid"], list(entry["used"])
                # A Sign Out after it still ends it before it commits (what it saw then decides, ``covers``).
                self._accepted_at, self._accepted_seen = entry["accepted_at"], entry["accepted_seen"]
        if not stale and entry.get("stored"):   # Its save state too ("unreadable": landed, never read back).
            self._update_if(epoch, stored=entry["stored"])
        self._take_holder()  # Taken again: the old account may have handed it off before it took it.
        return not stale

    def _task_restore(self, epoch):
        if self._take_handoff(epoch):  # This process's previous account (an add-on reload) held an unsaved token.
            self._task_refresh(epoch)
            return
        stored, problem = self._stored.read()
        status, message = (None, "") if stored else self._restore_message(problem)
        with self._lock:
            if epoch != self._epoch:
                return
            if not stored:  # Signed out, or waiting for another window that holds an unsaved token (OFFLINE).
                # Nothing was lost that Angelo knows of: a store it couldn't read is said plainly (STORE_UNREAD).
                self._update(status=status or SIGNED_OUT, message=message, ended=END_NONE)
                return
            self._refresh_token, self._shared_sign_in = stored, True
        self._task_refresh(epoch)

    def _restore_message(self, problem):
        """A restore found no stored token: wait for a window holding an unsaved one, else say what Angelo knows.

        A store that couldn't be read can't tell whether a sign-in was ever saved in it (a first launch, one after a
        sign-out, and one whose saved sign-in is locked away look the same), so Angelo says only that: the store
        couldn't be read, and to sign in again if they had signed in here before (``STORE_UNREAD``). It never says a
        team sign-in was lost or signed out: nothing lost is flagged (``ended`` stays END_NONE).
        """
        # A window holding a sign-in the store doesn't have yet is waited for (OFFLINE retries) when the store could be
        # read; after a failed read nothing, a lock included, tells what was saved (the neutral line instead).
        if not problem and (self._record.holder_elsewhere() or self._indoubt_live()):   # Or a store call in doubt.
            return OFFLINE, Text(HELD_ELSEWHERE)
        return None, Text(STORE_UNREAD, problem=problem) if problem else ""
