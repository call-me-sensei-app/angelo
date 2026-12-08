# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The coding agents' grant key: one per sign-in, shared by its Angelo windows through the OS store.

A grant key (``agk_…``, ``POST /api/oauth/grant-key``, 12 hours) is the API
key a Codex or Claude Code child process starts with; its environment is fixed
for its lifetime, so a 10-minute access token can't work there (contract
2026-10-08). The console keeps at most 8 unexpired keys per grant and revokes
the oldest when a ninth is issued, so every window and restart issuing its own
key could revoke a key a long-running agent still uses. Instead the current key
is kept in the OS credential store next to the refresh token
(``team_token_store``, service ``studio.hyperbond.angelo.team-grant-key``) and
reused while it has more than ``RENEW_BEFORE`` left: one key per sign-in about
every 10 hours. Issuing and adopting happen under the team lock
(``team_lock``), so two windows never issue at once.

Each sign-in's key is in its own item (account ``<account>#<sign-in id>``,
``team_signins``), which no other sign-in writes: ending a sign-in deletes its
item by name, and a key is never adopted or shared for another sign-in. The
fixed item (no sign-in id) is the one builds before 2.3.0 share; this build never
writes it and erases it only with a Sign Out (nothing else proves whose it is). The stored value is
``v1 <expires epoch> <org id> <user id> <key>``; a key of another person or
organization is never adopted. Without a usable store the key lives in this
process's memory only.

Standard library only; no bpy. Called on the account's worker thread.
"""

import re
import threading
import time

from .key_store import KeyStoreError
from .team_access_share import fingerprint

RENEW_BEFORE = 2 * 3600    # seconds: renew at an idle point with less left (a 12-hour key: after about 10 hours)
MUST_RENEW = 20 * 60       # seconds: renew even mid-turn (a running agent keeps its key until it expires)
USABLE_FOR = 60            # seconds: a key with less left is not handed to a new runtime
KEY = re.compile(r"agk_[A-Za-z0-9_-]{20,200}")
_FORMAT = "v1"


def encode(key, expires, owner):
    return " ".join((_FORMAT, "%d" % expires, owner[0], owner[1], key))


def decode(value):
    """``(key, expires, owner)`` of a stored value, or None when it isn't one."""
    parts = value.split(" ") if isinstance(value, str) else []
    if len(parts) != 5 or parts[0] != _FORMAT or not KEY.fullmatch(parts[4]) or not parts[1].isdigit():
        return None
    return parts[4], float(parts[1]), (parts[2], parts[3])


class GrantKeys:
    """The current key in memory, and the shared copy in ``vault`` (a ``TokenVault``, or None)."""

    def __init__(self, vault=None, clock=time.time):
        self._vault, self._clock = vault, clock
        self._lock = threading.Lock()
        self._key, self._expires, self._owner = "", 0.0, ("", "")

    def current(self, owner, now=None):
        """The key for ``owner`` with at least ``USABLE_FOR`` seconds left, or ""."""
        now = self._clock() if now is None else now
        with self._lock:
            usable = self._key and self._owner == owner and self._expires - now > USABLE_FOR
            return self._key if usable else ""

    def expires(self, owner):
        with self._lock:
            return self._expires if self._key and self._owner == owner else None

    def due(self, owner, idle, now=None):
        """Whether to renew: no key, under ``MUST_RENEW`` left, or under ``RENEW_BEFORE`` at an idle point."""
        now = self._clock() if now is None else now
        with self._lock:
            remaining = self._expires - now if self._key and self._owner == owner else 0
        return remaining <= MUST_RENEW or (idle and remaining <= RENEW_BEFORE)

    def secret(self):
        with self._lock:
            return self._key

    def forget(self):
        """Drop the key from memory (sign-out, another person, a key the gateway refused)."""
        with self._lock:
            self._key, self._expires, self._owner = "", 0.0, ("", "")

    @property
    def vault(self):
        return self._vault

    def _named(self, sid):
        """The sign-in's own key item (``<account>#<sid>``); None without a store or a sign-in id."""
        if self._vault is None or not sid or not hasattr(self._vault, "named"):
            return None
        return self._vault.named(sid)

    def read_shared(self, owner, sid, now=None):
        """``(key, expires)`` of sign-in ``sid``'s own stored key when it is ``owner``'s with more than
        ``RENEW_BEFORE`` left and not already the one in memory, else None. Store I/O only; the caller installs it
        (``install``) while its own state still shows that sign-in. Caller holds the team lock."""
        now = self._clock() if now is None else now
        vault = self._named(sid)
        if vault is None:
            return None
        try:
            stored = decode(vault.read())
        except KeyStoreError:
            return None
        if stored is None or stored[2] != owner or stored[1] - now <= RENEW_BEFORE:
            return None
        with self._lock:
            if stored[0] == self._key:
                return None  # Already ours: nothing newer was shared.
        return stored[0], stored[1]

    def install(self, owner, key, expires):
        """Keep ``key`` in memory. The caller holds its account lock and checked the sign-in it is for."""
        with self._lock:
            self._key, self._expires, self._owner = key, expires, owner

    def publish(self, owner, sid, key, expires):
        """Share a freshly issued key in sign-in ``sid``'s own item, which no other sign-in writes. Caller holds the
        team lock; a failure means only that other windows of this sign-in issue their own."""
        vault = self._named(sid)
        if vault is not None:
            try:
                vault.write(encode(key, expires, owner))
            except KeyStoreError:
                pass

    def erase_named(self, sid):
        """Delete sign-in ``sid``'s own key item. True when none is left (or nothing can be checked)."""
        vault = self._named(sid)
        if vault is None:
            return True
        try:
            vault.delete()
        except KeyStoreError:
            return False
        return True

    def fixed_fingerprint(self, problems=None):
        """The fingerprint of the key in the fixed item older builds share (``GRANT_SERVICE``), or "" (none, or
        unreadable: then ``problems``, a list, gets "grant"). A Sign Out reads it to erase only what it covers."""
        if self._vault is None:
            return ""
        try:
            value = self._vault.read()
        except KeyStoreError:
            if problems is not None:
                problems.append("grant")
            return ""
        return fingerprint(value) if isinstance(value, str) and value else ""   # A damaged value is an item too.

    def erase_fixed(self):
        """Delete the fixed item (an ended sign-in's key an older build shared). True when it is gone."""
        if self._vault is None:
            return True
        try:
            self._vault.delete()
        except KeyStoreError:
            return False
        return True
