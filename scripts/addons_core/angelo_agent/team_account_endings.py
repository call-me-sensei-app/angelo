# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Revokes and endings seen across windows (``TeamAccount`` mixin, with ``team_account_owned``).

Contract: doc/angelo/ai_providers.rst, "Whose credentials a window erases".

``_task_revoke`` revokes a token, retried every minute while Angelo runs when it never reached the console;
``_write_ending`` makes a Sign Out durable at once, on its own thread (``close`` and ``drain`` wait for it);
``_task_ended`` signs this window out each minute when its sign-in ended in another window.

Standard library only; no bpy.
"""

import threading

from . import net_integrity, team_signin, team_signins
from .display_text import Text
from .team_errors import LOST, SIGN_IN, SIGNED_OUT_NOTE, NotSent, SignInRequired, Unanswered
from .team_http import form_body
from .team_refresh_marks import RecordError
from .team_view import END_CONSOLE, END_SIGNED_OUT

ENDING_WAIT = 2.0   # seconds ``close`` waits for a Sign Out's ended file to be written


class EndingTasks:
    def _task_revoke(self, token):
        """Best effort. One that never reached the console (or that it couldn't process: 5xx) is tried again every
        minute while Angelo runs (``_revoke_later``, memory only); the person can also sign the device out in the
        console (Your devices)."""
        body, headers = form_body({"token": token, "client_id": team_signin.CLIENT_ID})
        try:
            status, _answer, _data = self._transport("POST", net_integrity.checked(self.console_url)
                                                     + "/api/oauth/revoke", headers, body)
        except (NotSent, Unanswered):
            status = 0
        if (status == 0 or status >= 500) and token:
            with self._lock:
                if token not in self._revoke_later:
                    self._revoke_later.append(token)

    def _task_revoke_later(self):
        with self._lock:
            tokens, self._revoke_later[:] = list(self._revoke_later), []
        for token in tokens:
            self._task_revoke(token)

    # Endings across windows ----------------------------------------------------

    def _write_ending(self, sid, held, op, at=None):
        """``sign_out`` (main thread): write the Sign Out's operation file at once on its own thread, never waiting for
        the account's worker (a request it runs could hold it until quit); ``close`` and ``drain`` wait for it
        (``_join_endings``). ``held``: whether this window held a sign-in (an id, or a token still waiting for one)."""
        if not held:   # Written whatever the OS store can do now: the folder holds the ledger.
            return
        thread = threading.Thread(target=self._write_ended, args=(sid, True, op, at), daemon=True,
                                  name="AngeloTeamEnding")
        try:
            thread.start()
        except RuntimeError:   # No thread: the worker's ``_task_sign_out`` writes it.
            return
        with self._lock:
            self._endings = [t for t in self._endings if t.is_alive()] + [thread]

    def _join_endings(self, timeout=ENDING_WAIT):
        with self._lock:
            threads = list(self._endings)
        for thread in threads:
            thread.join(timeout)

    def _task_ended(self, epoch):
        """Every minute while signed in: a sign-in ended in another window signs this window out; one a newer sign-in
        replaced drops its grant key at once (its own item is swept; the window moves on at its next renewal)."""
        with self._lock:
            sid = self._sid if epoch == self._epoch else ""
        if not sid:
            return
        if self._ended_elsewhere(epoch, sid):
            self._task_cleanup()   # Its items are swept from here too (the ending window's store may fail).
        elif self._sid_ended_now(sid, replaced=True):   # Replaced (a legacy replacement too): its key goes now,
            with self._lock:                               # and the window moves to the sign-in that replaced it:
                current = epoch == self._epoch and sid == self._sid   # its bearer too, so the refresh reselects.
                if current:
                    self._grants.forget()
                    self._access, self._access_expiry = "", 0.0
                    self._update(grant_key_expires=None)
            if current:
                self._enqueue("refresh", epoch)

    def _ended_elsewhere(self, epoch, sid):
        """When ``sid`` ended in another window (a replaced one excepted: it moves on), sign this window out with the
        reason its admission snapshot gives (a Sign Out, followed through replacements, says signed out; the console or a
        lost answer says lost) and return the ``SignInRequired`` to raise; else None."""
        if not sid:
            return None
        ended, signed_out = self._sid_status_now(sid)
        if not ended:
            return None
        message, reason = (Text(SIGNED_OUT_NOTE), END_SIGNED_OUT) if signed_out else (Text(LOST), END_CONSOLE)
        self._end(epoch, message, ended=reason, erase=False, sid=sid)
        return SignInRequired(Text(SIGN_IN), ended=END_SIGNED_OUT) if signed_out else SignInRequired(Text(LOST))

    def _signed_out_reason(self, sid):
        """Whether sign-in ``sid``'s windows were signed out (else it was lost): a Sign Out that covers it
        (``team_signins.covers``: made at or after its acceptance; one made before it says nothing about it), or one
        that ended it or the sign-in that replaced it (``why_ended``, which outlives collection). Files are read first,
        then the record, so a fold and unlink between reads can't hide a Sign Out."""
        with self._lock:
            pending = self._pending_gen and sid == self._sid
            pending_value = {"t": self._accepted_at, "seen": self._accepted_seen} if pending else None
        files = self._ended_files()
        try:
            entry = self._record.entry()
        except RecordError:
            entry = None
        if sid in files and files[sid][1]:
            return True
        if entry is None:
            return False
        value = entry["signins"].get(sid)
        value = value if value is not None else pending_value
        if value is not None and self._signed_out_since(value, entry, files.get("*", ())):
            return True
        return team_signins.why_ended(entry, sid) == "sign_out"

    def _ending_error(self, sid, older=False):
        """What a window whose sign-in ``sid`` ended says: signed out (a Sign Out covering it or its successor, or an
        older build's move), else lost."""
        if older or (sid and self._signed_out_reason(sid)):
            return SignInRequired(Text(SIGN_IN), ended=END_SIGNED_OUT, erase=False)
        return SignInRequired(Text(LOST), erase=False)

    def _pending_value(self):
        """The browser sign-in waiting for its first commit, as ``team_signins.covers`` reads a sign-in."""
        with self._lock:
            return {"t": self._accepted_at, "seen": self._accepted_seen}

    def _ops_seen(self):
        """The Sign Outs visible now (written or folded): a sign-in accepted now came after each of them. None when
        the record can't be read (its time decides then). The files are read first: a fold between the two reads moves
        an operation from its file to its receipt, never out of both."""
        written = {key for key, (_at, flag, _sid) in self._ending_ops().items() if flag}
        try:
            return written | set(self._record.entry()["signouts"])
        except RecordError:
            return None

    def _signed_out_since(self, value, entry=None, written=None):
        """Whether a Sign Out (written or folded) came after sign-in ``value`` (``{"t", "seen"}``, its record entry or a
        pending one's, ``team_signins.covers``). ``written``: the Sign Out files ``[(key, time)]`` read before
        ``entry`` (one files-first snapshot: a fold and unlink between reads can't hide one; folded receipts take
        precedence for duplicate operation IDs). Raises ``RecordError`` when ``entry`` isn't given and can't be read."""
        if not value or (not value.get("t") and value.get("seen") is None):
            return False
        if written is None:   # Files first, then record: a fold+unlink moves an op into receipts, never out of both.
            written = [(key, at) for key, (at, flag, _sid) in self._ending_ops().items() if flag]
        entry = self._record.entry() if entry is None else entry
        ops = dict(written)
        for key, receipt in entry["signouts"].items():   # Folded receipts take precedence for duplicate op IDs.
            ops[key] = receipt["t"]
        items = list(ops.items())
        if value.get("seen") is None and entry["signed_out_at"]:   # Kept past the receipts (a repair, an old record).
            items.append(("", entry["signed_out_at"]))
        return any(team_signins.covers(key, at, value) for key, at in items)

    def _abandon_sign_in(self, token, epoch):
        """A browser sign-in accepted before a Sign Out and not committed yet: never stored, revoked, signed out."""
        with self._lock:
            self._pending_gen = False
        self._give_up(token, epoch, revoke=True)
        self._end(epoch, Text(SIGNED_OUT_NOTE), ended=END_SIGNED_OUT, erase=False)
