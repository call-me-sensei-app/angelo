# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ending a team sign-in erases only that sign-in's shared credentials (``team_account_owned``).

Contract: doc/angelo/ai_providers.rst, "Whose credentials a window erases". Review rel9 of
bugfix/v2.3.0-team-signed-out-first-launch, MUSTs 1-4: Sign Out in a window that never shared the sign-in, the end of
an unsaved sign-in, a delayed 401 after another window signed in, and a failed save after a rotation each erased
another window's stored token, shared access item or grant key. Two ``TeamAccount`` objects stand for two Angelo
windows: one key store every window shares (``edges.Window``), one shared access item and grant key (``FakeVault``),
one sign-in record and one team lock in the test folder. Held-out cases: the owner's own sign-out and end still erase
all three, at once or (the lock held) on the next minute's retry.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import team_grants, team_lock  # noqa: E402
from angelo_agent.team_access_share import fingerprint  # noqa: E402
from angelo_agent.team_errors import SignInRequired  # noqa: E402
from angelo_agent.team_http import http_transport  # noqa: E402
from angelo_agent.team_view import END_SIGNED_OUT  # noqa: E402
from fake_team_console import FakeVault  # noqa: E402
from test_native_team_account import ORG_ID, AccountCase, wait_for  # noqa: E402
import test_native_team_token_edges as edges  # noqa: E402  The module only: its tests aren't collected here twice.


class Shared:
    """What every window here shares: the key store, the access item and the grant key."""

    def __init__(self):
        self.store, self.access, self.grants = FakeVault(), FakeVault(), FakeVault()

    def items(self):
        return self.store.token, self.access.token, self.grants.token


class OwnershipCase(AccountCase):
    def window(self, shared, **extra):
        return self.account(vault=edges.Window(shared.store), access_vault=shared.access, grant_vault=shared.grants,
                            record=True, **extra)

    def signed_in(self, shared):
        """A window signed in and stored, with a shared access item and a stored grant key of its own."""
        window = self.window(shared)
        self.sign_in(window)
        wait_for(lambda: shared.store.token is not None and not window._pending_gen and not window._unsaved)
        if shared.access.token is None:   # Shared when saved; written here if the commit's path didn't.
            with window._process_lock():
                window._shared.write(dict(window._rotated or {}, **self.answer(window)))
        owner = (window.view().org_id, window.view().user_id)
        shared.grants.token = team_grants.encode("grant-of-" + window._refresh_token[:6], self.clock.time() + 3600,
                                                 owner)
        return window

    def answer(self, window):
        view = window.view()
        return {"access": window._access, "refresh": window._refresh_token, "expires_in": 600, "org_id": view.org_id,
                "org_name": view.org_name, "user_id": view.user_id, "email": view.email, "seat": view.seat,
                "scopes": view.scopes, "org_policy": view.org_policy, "role": getattr(view, "role", "")}

    def generation(self, window):
        with window._process_lock():
            return window._record.state()[0]

    def drained(self, window):
        """Wait until the window's worker finished what was queued (a sign-out runs there)."""
        wait_for(lambda: not window._pending)


class NeverSharedWindowTests(OwnershipCase):
    """MUST 1: a window that never shared the stored sign-in signs out."""

    def test_sign_out_in_a_window_that_read_an_empty_store_leaves_the_peers_sign_in(self):
        shared = Shared()
        waiting = self.window(shared)
        waiting.restore()   # The store is empty: nothing of a sign-in is this window's.
        wait_for(lambda: waiting.view().status == "signed_out")
        peer = self.signed_in(shared)
        before, generation = shared.items(), self.generation(peer)
        waiting.sign_out()
        self.drained(waiting)
        self.assertEqual(shared.items(), before, "a window that never shared the sign-in erased it")
        self.assertEqual(self.generation(peer), generation, "it signed the other windows out")
        peer.access_token(stale=peer._access)
        self.assertEqual(peer.view().status, "signed_in")

    def test_its_sign_out_while_the_lock_is_held_erases_nothing(self):
        shared = Shared()
        waiting = self.window(shared, lock_timeout=0.2)
        peer = self.signed_in(shared)
        before = shared.items()
        with team_lock.held(self.folder.name):   # Another process holds the team lock for longer than the wait.
            waiting.sign_out()
            self.drained(waiting)
            self.assertEqual(shared.items(), before, "erased without the lock")
        self.assertIsNone(waiting._cleanup, "nothing of the peer's was ever this window's to erase later")
        peer.access_token(stale=peer._access)
        self.assertEqual(peer.view().status, "signed_in")


class OwnSignOutTests(OwnershipCase):
    """Held out: the owner's own sign-out still erases all three and signs the sharing windows out."""

    def test_sign_out_of_a_shared_sign_in_erases_it_for_every_window(self):
        shared = Shared()
        first = self.signed_in(shared)
        second = self.window(shared)
        second.restore()
        wait_for(lambda: second.view().status == "signed_in")
        generation = self.generation(first)
        second.sign_out()   # The window that restored it shares it: its sign-out is the person's.
        self.drained(second)
        self.assertEqual(shared.items(), (None, None, None))
        self.assertNotEqual(self.generation(first), generation, "the sharing windows weren't told")
        with self.assertRaises(SignInRequired):
            first.access_token(stale=first._access)
        self.assertEqual(first.view().ended, END_SIGNED_OUT)

    def test_a_sign_out_the_lock_held_up_erases_on_the_next_minutes_retry(self):
        shared = Shared()
        owner = self.signed_in(shared)
        owner._process_lock = team_lock_wrapper(owner, 0.2)
        before = shared.items()
        with team_lock.held(self.folder.name):
            owner.sign_out()
            self.drained(owner)
            self.assertEqual(shared.items(), before)
        self.clock.advance(61)
        owner.tick(idle=True)   # The minute's retry, with the lock free now.
        wait_for(lambda: owner._cleanup is None and not owner._pending)
        self.assertEqual(shared.items(), (None, None, None))


class UnsavedEndTests(OwnershipCase):
    """MUST 2: a sign-in that ends unsaved leaves the older sign-in's grant key (and token and access item)."""

    def test_a_new_sign_in_ending_unsaved_leaves_the_older_ones_grant_key(self):
        shared = Shared()
        older = self.signed_in(shared)
        before = shared.items()
        newer_vault = edges.Window(shared.store)
        newer_vault.failing, newer_vault.kind, newer_vault.deletes = True, "approval", True
        newer = self.account(vault=newer_vault, access_vault=shared.access, grant_vault=shared.grants, record=True)
        self.sign_in(newer)
        self.assertTrue(newer._unsaved)
        with self.console.lock:   # The console signs the new sign-in's device out.
            self.console.revoked[self.console.refresh[newer._refresh_token]["grant"]] = "signed out"
        with self.assertRaises(SignInRequired):
            newer.access_token(stale=newer._access)
        self.assertEqual(shared.items(), before, "the unsaved sign-in's end erased the older one's credentials")
        older.access_token(stale=older._access)
        self.assertEqual(older.view().status, "signed_in")

    def test_held_out_the_owners_end_still_erases_its_token_and_access(self):
        shared = Shared()
        owner = self.signed_in(shared)
        with self.console.lock:
            self.console.revoked[self.console.refresh[owner._refresh_token]["grant"]] = "signed out"
        with self.assertRaises(SignInRequired):
            owner.access_token(stale=owner._access)
        self.assertEqual(shared.items()[:2], (None, None))   # The fixed grant key goes only with a Sign Out.


class DelayedRefusalTests(OwnershipCase):
    """MUST 3: a request's second 401 arrives after another window stored a different sign-in."""

    def refusing(self, window, between):
        """``window``'s console API calls answer 401; ``between`` runs while the retry is in flight."""
        calls = []

        def transport(method, url, headers=None, body=None, timeout=20):
            if url.endswith("/api/orgs/%s/library/stats" % ORG_ID):
                calls.append(url)
                if len(calls) == 2:
                    between()
                return 401, {}, b'{"error": {"code": "UNAUTHENTICATED", "message": "expired"}}'
            return http_transport(method, url, headers, body, timeout)
        window._transport = transport
        return calls

    def test_a_late_401_never_erases_a_sign_in_saved_meanwhile(self):
        shared = Shared()
        first = self.signed_in(shared)
        replacement = {}

        def another_window_signs_in():   # While the first window's retry is in flight.
            second = self.signed_in(shared)
            replacement["items"], replacement["window"] = shared.items(), second
        self.refusing(first, another_window_signs_in)
        with self.assertRaises(SignInRequired):
            first.api_get("/api/orgs/%s/library/stats" % ORG_ID)
        self.assertEqual(shared.items(), replacement["items"], "the late 401 erased the new sign-in")
        second = replacement["window"]
        second.access_token(stale=second._access)
        self.assertEqual(second.view().status, "signed_in")

    def test_a_requests_401_ends_this_window_only(self):
        """Design review MUST 6: a request's refusal can come while the grant still works, so it signs this window out
        and ends no sign-in: the stored items stay for the windows that renew them."""
        shared = Shared()
        window = self.signed_in(shared)
        self.refusing(window, lambda: None)
        with self.assertRaises(SignInRequired):
            window.api_get("/api/orgs/%s/library/stats" % ORG_ID)   # Its first 401 renewed the token once.
        self.drained(window)
        self.assertEqual(window.view().status, "signed_out")
        self.assertTrue(all(shared.items()), "a request's 401 erased the shared sign-in")
        other = self.window(shared)
        other.restore()
        wait_for(lambda: other.view().status == "signed_in")   # Another window renews it as before.

    def test_held_out_the_console_ending_the_grant_erases_it_for_every_window(self):
        """The console refusing the refresh token (the grant is over) is an authoritative ending: its token and access
        item go. The fixed grant key, which only older builds write, goes only with a Sign Out (nothing else proves
        whose it is; the gateway refuses it once its grant ended)."""
        shared = Shared()
        window = self.signed_in(shared)
        self.console.revoke_all("signed out")
        with self.assertRaises(SignInRequired):
            window.access_token(stale=window._access)
        self.drained(window)
        self.assertEqual(window.view().status, "signed_out")
        self.assertEqual(shared.items()[:2], (None, None))


class FailedRotationSaveTests(OwnershipCase):
    """MUST 4: a rotation whose save fails erases only an access item of a spent token, never another's live one."""

    def test_a_failed_save_after_a_rotation_leaves_the_older_windows_access_item(self):
        shared = Shared()
        older = self.signed_in(shared)
        older_access = shared.access.token
        newer_vault = edges.Window(shared.store)
        newer_vault.failing, newer_vault.kind = True, "approval"
        newer = self.account(vault=newer_vault, access_vault=shared.access, grant_vault=shared.grants, record=True)
        self.sign_in(newer)
        newer.access_token(stale=newer._access)   # Rotated; the save fails again.
        self.assertEqual(shared.access.token, older_access, "the older window's live access item was erased")
        self.assertEqual(json.loads(shared.access.token)["fp"], fingerprint(shared.store.token))

    def test_held_out_its_own_older_answer_still_goes(self):
        shared = Shared()
        window = self.signed_in(shared)
        own_access = shared.access.token
        self.assertEqual(json.loads(own_access)["fp"], fingerprint(shared.store.token))
        window._stored.vault.failing, window._stored.vault.kind = True, "approval"
        window.access_token(stale=window._access)   # Its stored token was marked and presented; the save fails.
        self.assertIsNone(shared.access.token, "the answer of the spent token stayed")


def team_lock_wrapper(window, timeout):
    """``window``'s process lock with a shorter wait (as a lock held elsewhere would time out)."""
    from angelo_agent.team_account_owned import reentrant
    return reentrant(team_lock.factory(window._record.path.parent, timeout))


if __name__ == "__main__":
    unittest.main()
