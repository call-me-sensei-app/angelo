# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The team account's grant-key work, a part of ``team_account.TeamAccount`` kept in its own module.

When to fetch or renew the coding agents' key, handing it out, dropping one the
gateway refused, and issuing or adopting the key every window shares
(``team_grants``) under the team lock. ``TeamAccount`` provides ``_grants``,
``_lock``, ``_epoch``, ``_view``, ``_owner``, ``_update``, ``_update_if``,
``_authorized`` and ``_process_lock``.

Standard library only; no bpy.
"""

from . import team_reads
from .display_text import Text
from .provider_registry import CODING, SPECS, TEAM
from .team_errors import BAD_GRANT_KEY, LOCKED, BearerStale, OwnerChanged, SignInRequired, TeamError
from .team_lock import LockTimeout

CODING_PROVIDERS = frozenset(s["team_provider"] for s in SPECS.values() if s["method"] == TEAM and s["group"] == CODING)


class GrantKeyTasks:
    def grant_key_due(self, idle, now=None):
        """Whether to fetch a grant key: none, expiring soon, or within two hours at an idle point."""
        with self._lock:
            view = self._view
        if not view.can_generate or not (set(view.providers or ()) & CODING_PROVIDERS):
            return False
        return self._grants.due(self._owner(view), idle, now)

    def grant_key(self, now=None):
        """The current grant key, or "" when there is none with at least a minute left, or its sign-in ended or was
        replaced in any window (read from the ledger at each change of it, ``_sid_ended_now``: never only by the
        minute's check). Then the worker drops it and moves the window on (``_task_ended``)."""
        with self._lock:
            epoch, sid = self._epoch, self._sid
        key = self._grants.current(self._owner(), now)
        if key and sid and self._sid_ended_now(sid, replaced=True):
            self._enqueue("ended", epoch)
            return ""
        return key

    def refused_grant_key(self, key):
        """The gateway refused ``key`` (UNAUTHENTICATED): drop it so the next tick issues another."""
        if key and key == self._grants.secret():
            self._grants.forget()
            self._update(grant_key_expires=None)

    def _task_grant_key(self):
        """Adopt or issue this sign-in's shared key under the team lock, for the sign-in and account it started for.

        No refresh starts under the team lock: a refresh takes the refresh lock, then the team lock, and taking them
        the other way round here made a refresh on another thread and this issuer wait for each other until the lock
        timed out (60 s), or, on a 401, this issuer wait for its own lock. So the shared key is checked first; to
        issue, the access token is used as it is (``_authorized(refresh=False)``), and one that needs renewing is
        renewed after the lock is released, then the key is checked and issued again. An HTTP 401 gets its one
        renewal; the retry's 401 ends the sign-in in this window. A token that expires again between a renewal and the
        lock (a local miss, never a refusal) stops the try at the second such miss; the next minute's tick tries again.

        The sign-in it is for (epoch, sign-in id, account) is read once; a key is kept in memory only while the
        account still shows that sign-in (checked under the account lock with the assignment), and shared only in
        that sign-in's own item (``team_grants``)."""
        with self._lock:
            epoch, sid, owner = self._epoch, self._sid, self._owner()
        scope = self.owner_scope()
        refused, misses = "", 0
        while True:
            try:
                with self._process_lock():  # One issuer at a time; a key another window just issued is reused.
                    if not self._still(epoch, sid, owner) or self._sid_ended_now(sid, replaced=True):
                        return  # Another sign-in or account now, or it ended elsewhere: this issue was for it.
                    shared = self._grants.read_shared(owner, sid)
                    if shared is None or not self._install_key(epoch, sid, owner, *shared):
                        self._issue_grant_key(epoch, sid, owner, scope, bool(refused))
                break
            except LockTimeout:
                self._update_if(epoch, grant_error=Text(LOCKED))
                return
            except OwnerChanged:
                return
            except BearerStale as stale:
                if stale.token:
                    refused = stale.token   # Refused by the console: renewed once below.
                elif refused or misses:   # A second local miss after a renewal: the tick tries again, and an
                    self._update_if(epoch, grant_error="")   # older error no longer applies.
                    return
                else:
                    misses += 1   # The first freshness check missed: renewed once below.
            try:
                self.access_token(stale=refused, owner=scope)   # Outside the team lock: one lock order.
            except OwnerChanged:
                return
            except TeamError as error:
                if not isinstance(error, SignInRequired):
                    self._update_if(epoch, grant_error=error.message)
                return
        with self._lock:
            if epoch == self._epoch and self._sid == sid and self._owner() == owner:
                self._update(grant_key_expires=self._grants.expires(owner))

    def _still(self, epoch, sid, owner):
        with self._lock:
            return epoch == self._epoch and self._sid == sid and self._owner() == owner

    def _install_key(self, epoch, sid, owner, key, expires):
        """Keep ``key`` only while this window still shows the sign-in it was read or issued for. True when kept."""
        if self._sid_ended_now(sid, replaced=True):   # Ended (or replaced) in another window since: never kept.
            return False
        with self._lock:
            if epoch != self._epoch or self._sid != sid or self._owner() != owner:
                return False
            self._grants.install(owner, key, expires)
            self._update(grant_error="")   # Any earlier failure is over: a usable key is here.
            return True

    def _issue_grant_key(self, epoch, sid, owner, scope, refreshed):
        try:
            # Bearer POSTs to the console API send JSON (contract update 2026-10-08). Under the team lock: the token
            # is never renewed here (``_task_grant_key``); after a renewal for a 401, its 401 is final.
            value = self._authorized("POST", "/api/oauth/grant-key", b"{}", {"Content-Type": "application/json"},
                                     refresh=False, owner=scope, refreshed=refreshed,
                                     expect={"epoch": epoch, "sid": sid})   # Only this sign-in's bearer is sent.
        except OwnerChanged:
            raise
        except TeamError as error:
            if not isinstance(error, SignInRequired):
                self._update_if(epoch, grant_error=error.message)
            return
        issued = team_reads.grant_key(value)
        if issued is None:
            self._update_if(epoch, grant_error=Text(BAD_GRANT_KEY))
            return
        key, lifetime = issued
        expires = self._clock() + lifetime
        if self._install_key(epoch, sid, owner, key, expires) and not self._indoubt_live(others_only=True):
            self._tag(sid)   # Named before it starts (an in-doubt record then says whose).
            self._grants.publish(owner, sid, key, expires)   # Not while another process's store call is in doubt.
