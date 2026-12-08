# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keeping or giving up a refresh token this window holds (``TeamAccount`` mixin, with ``team_account_refresh``).

Contract: doc/angelo/ai_providers.rst, "A rotated token the store refuses" and "Whose credentials a window erases".

``_erase_used`` and ``_erase_tokens_of`` erase what is provably this window's own; ``_keep`` takes back a token that
came back unused (with the sign-in id it was chosen with); ``_unmark`` takes its
presentation mark off (never an ending's); ``_give_up`` stops keeping an unsaved one; ``_tag`` names the sign-in a
store write is for (``TokenVault.context``).

Standard library only; no bpy.
"""

import contextlib

from .team_access_share import fingerprint
from .team_refresh_marks import RecordError


class TokenKeeping:
    _kept_sid = ""   # The sign-in of a token kept for another sign-in than the installed one, until it is adopted.

    def binding(self):
        """The installed sign-in and its account, read in one hold (a client made for it sends nothing for another)."""
        with self._lock:
            return {"epoch": self._epoch, "sid": self._sid, "org": self._view.org_id, "user": self._view.user_id}

    def _keep(self, token, epoch, sid=None):
        """A token that came back unused stays this window's, with the sign-in id it was chosen with. One chosen for
        another sign-in (the installed one was replaced) is kept apart from the installed account, which stays as it is
        until ``_accept`` adopts the new one (its whole binding, and its providers read, then); the replaced one's
        bearer and key go now, so nothing is sent for it meanwhile."""
        with self._lock:
            if epoch == self._epoch and not self._refresh_token:
                self._refresh_token = token
                if sid is not None and sid != self._sid:
                    self._kept_sid, self._access, self._access_expiry = sid, "", 0.0
                    self._grants.forget()
                    self._affinity = None
                    self._update(grant_key_expires=None)
                return
        self._revoke_if_signed_out(token, epoch, sid)

    def _unmark(self, token, epoch, sid=""):
        """The console didn't use ``token``. If the record can't say so, this process keeps it as the one token it
        may still present, and holds the holder lock so the other windows wait rather than end the sign-in. A sign-in
        that ended (its ending folded or not, a Sign Out covering it: the ledger's one rule) keeps its mark."""
        if self._sid_ended_now(sid or self._sid):
            self._release_holder_if_free()
            return
        try:
            self._record.unmark(token)
        except RecordError:
            with self._lock:
                if epoch != self._epoch:  # Signed out meanwhile: nothing of it is kept.
                    return
                self._kept_marked = token
            self._take_holder()
            return
        if self._kept_marked == token:
            self._kept_marked = ""
        self._release_holder_if_free()

    def _give_up(self, token, epoch, revoke):
        """Stop keeping an unsaved ``token``: it was used elsewhere, or belongs to an ended or replaced sign-in."""
        with self._lock:
            if epoch != self._epoch:  # Of an ended sign-in: the current one's state stays.
                return
            if self._refresh_token == token:
                self._refresh_token, self._kept_sid = "", ""
            self._unsaved, self._used_preds[:] = False, []
        self._release_holder_if_free()
        self._update(save_problem="")
        if revoke:
            self._enqueue("revoke", token, unique=False)

    def _tag(self, sid, fp=""):
        """What the next store mutation is for (``TokenVault.context``), on every shared item's vault, set before it
        starts: an in-doubt record then names its sign-in (and fingerprint, when known)."""
        for vault in (self._stored.vault, self._shared.vault, self._grants.vault):
            if hasattr(vault, "context"):
                vault.context = {"sid": sid or "", "fp": fp}

    def _erase_used(self, sid, newest, uncertain=False):
        """Caller holds the team lock; the newest token ``newest`` wasn't saved. So that an older build launched
        meanwhile finds no consumed token: delete the stored token when it is exactly one of the tokens the console
        consumed for this window's unsaved rotations (``_used_preds``: its answers are the evidence, kept until a read
        shows the token gone), unless this store write's mutation was uncertain (it may land later, over the newer one);
        erase the access item when it was issued with one of them or an older token of this sign-in. Never another's
        item, and nothing while another process's store call is in doubt."""
        if not self._used_preds or self._indoubt_live(others_only=True):
            return
        stored, problem = self._stored.read()
        if not problem and stored in self._used_preds and not uncertain:
            self._tag(sid)
            if self._stored.delete():
                stored = None
        unread = []
        issued = self._shared.issued_with(unread)
        if issued and issued != fingerprint(newest):
            older = set()
            with contextlib.suppress(RecordError):
                older = set(self._record.entry()["signins"].get(sid, {}).get("fps", ()))
            if issued in {fingerprint(used) for used in self._used_preds} | older and self._shared.erase():
                issued = ""
        # Evidence per slot: a consumed token is retired only once both slots were read and neither still holds it
        # (or an item issued with it); a slot that can't be read keeps it for the next retry, quit and hand-off.
        if not problem and not unread:
            self._used_preds[:] = [used for used in self._used_preds if used == stored or fingerprint(used) == issued]

    def _erase_tokens_of(self, token):
        """Caller holds the team lock. The stored token when it is ``token``, and the access item issued with it."""
        if not token or self._indoubt_live(others_only=True):
            return
        stored, problem = self._stored.read()
        if stored == token and not problem:
            self._stored.delete()
        if self._shared.issued_with() == fingerprint(token):
            self._shared.erase()
