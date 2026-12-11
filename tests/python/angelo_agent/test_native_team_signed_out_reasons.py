# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Why the team account is signed out (``AccountView.ended``), against the in-process fake console.

2.1.0 kept one free-text ``message`` for every reason and the chat read "signed out + any text" as *Signed out of your
team*, so a first launch whose key store couldn't be read told a person who never had a team that they were signed
out of one. Each transition to SIGNED_OUT now states its kind (team_view.ENDS); a first launch has none, whatever the
key store does. A store that can't be read at startup can't tell a first launch from a saved sign-in, a sign-out or an
end, so it is said plainly (team_token_store.STORE_UNREAD, one sentence) and nothing lost is claimed.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest
from unittest import mock

import host_waits

from angelo_agent.key_store import KeyStoreError
from angelo_agent.managed_policy import Policy
from angelo_agent.team_errors import SignInRequired
from fake_team_console import OTHER_ORG_ID, FakeVault
from test_native_team_account import AccountCase, browse, wait_for

UNAVAILABLE = "The default keyring isn't set up"


class Failing(FakeVault):
    """A key store whose reads fail with ``kind`` (no Secret Service, a locked or slow store), after ``good`` reads
    that succeed. "unavailable" holds for the session, as TokenVault's ``reason`` does (``shares`` turns False)."""

    def __init__(self, kind, message="", good=0):
        super().__init__()
        self.kind, self.message, self.good = kind, message, good

    def read(self):
        if self.good:
            self.good -= 1
            return super().read()
        self.calls.append("read")
        if self.kind == "unavailable":
            self.reason = self.message or UNAVAILABLE
        raise KeyStoreError(self.kind, self.message)


def settled(account):
    return account.view().status not in {"restoring", "signing_in"}


NEUTRAL = ("Angelo couldn't check for a saved team sign-in (%s). If you signed in to your Angelo team on this computer "
           "before, sign in again.")


class FirstLaunchTests(AccountCase):
    """A store that can't be read can't tell a first launch from a saved sign-in, a sign-out or an end (Codex reviews
    of v15-v17: every way of remembering which it was raced or went stale). So Angelo never says a sign-in was lost
    or signed out then: it says the store couldn't be read, the same on every launch, and flags nothing."""

    STORES = (("unavailable", UNAVAILABLE, "the key store is unavailable"), ("timeout", "", "the key store didn't respond"),
              ("approval", "Keychain needs your approval", "the key store needs your approval"),
              ("denied", "", "access was denied"), ("failed", "Key store error", "Key store error"))

    def relaunch(self, vault, memory_only=False):
        account = self.account(vault=vault, record=True, memory_only=memory_only)
        account.restore()
        wait_for(lambda: settled(account))
        return account.view()

    def assert_neutral_everywhere(self, when):
        for kind, message, problem in self.STORES:
            with self.subTest(when=when, store=kind):
                view = self.relaunch(Failing(kind, message))
                self.assertEqual((view.status, view.ended), ("signed_out", ""), "nothing lost is ever claimed")
                self.assertEqual(str(view.message), NEUTRAL % problem, "one sentence, never a sentence inside another")

    def test_a_store_that_reads_or_none_at_all_says_nothing(self):
        view = self.relaunch(FakeVault())
        self.assertEqual((view.status, view.ended, view.message), ("signed_out", "", ""))
        view = self.relaunch(None, memory_only=True)
        self.assertEqual((view.status, view.ended, view.message), ("signed_out", "", ""))
        self.assertEqual(self.console.requests, [])

    def test_a_store_that_cant_be_read_says_only_that_on_a_first_launch(self):
        self.assert_neutral_everywhere("first launch")
        self.assertEqual(self.console.requests, [])

    def test_a_failed_startup_read_never_asks_whether_another_window_holds_a_sign_in(self):
        """Review of rel5, SHOULD: after a failed read nothing, a live holder included, tells what was saved (rel4
        waited on the lock and reported a holder on a fresh profile); the neutral line, never OFFLINE."""
        account = self.account(vault=Failing("timeout"), record=True)
        with mock.patch.object(account._record.holder, "held_elsewhere", return_value=True) as probe:
            account.restore()
            wait_for(lambda: settled(account))
        probe.assert_not_called()
        view = account.view()
        self.assertEqual((view.status, view.ended, str(view.message)),
                         ("signed_out", "", NEUTRAL % "the key store didn't respond"))


    def test_and_the_same_after_a_saved_sign_in_a_sign_out_or_an_end(self):
        first = self.account(record=True)
        self.sign_in(first)
        first.close()
        self.assertTrue(first.join(host_waits.CAP_S))
        self.assert_neutral_everywhere("saved")
        out = self.account(record=True)
        self.sign_in(out)
        out.sign_out()
        out.close()
        self.assertTrue(out.join(host_waits.CAP_S))
        self.assert_neutral_everywhere("signed out")
        ended = self.account(record=True)
        self.sign_in(ended)
        self.console.revoke_all("signed out")
        with self.assertRaises(SignInRequired):
            ended.access_token(stale=ended._access)
        ended.close()
        self.assertTrue(ended.join(host_waits.CAP_S))
        self.assert_neutral_everywhere("ended")


class RetryReadTests(AccountCase):
    """Review of rel5, MUST 2: a read that fails on a retry is no more a sign-out than one at startup. Window B read
    an empty store and waited for A, which held an unsaved sign-in; then B's store became unreadable for the session
    (``shares`` False). B used to conclude another window had signed out, say so and erase the stored sign-in, the
    shared access token and the grant keys that A renews from. Now B signs out neutrally (STORE_UNREAD) and erases
    nothing; a store B can still share (a timeout) keeps waiting (READ_LATER)."""

    def waiting_window(self, vault, grants):
        account = self.account(vault=vault, grant_vault=grants, record=True)
        with mock.patch.object(account._record.holder, "held_elsewhere", return_value=True):
            account.restore()
            wait_for(lambda: settled(account))
            self.assertEqual(account.view().status, "offline", "an empty store and A's unsaved sign-in: B waits")
        return account

    def shared_erasures(self, account):
        """Mocks on the two shared items' erasers (the stored token's is the vault's own ``delete``)."""
        access = mock.patch.object(account._shared, "erase").start()
        grants = mock.MagicMock(return_value=True)   # Either grant-key eraser: an older build's item or a sign-in's.
        mock.patch.object(account._grants, "erase_fixed", grants).start()
        mock.patch.object(account._grants, "erase_named", grants).start()
        self.addCleanup(mock.patch.stopall)
        return access, grants

    def test_a_store_unreadable_for_the_session_signs_this_window_out_and_erases_nothing(self):
        vault, grants = Failing("unavailable", UNAVAILABLE, good=1), FakeVault("grant")
        account = self.waiting_window(vault, grants)
        access, erased = self.shared_erasures(account)
        with self.assertRaises(SignInRequired):
            account.access_token()
        access.assert_not_called()
        erased.assert_not_called()
        view = account.view()
        self.assertEqual((view.status, view.ended, str(view.message)),
                         ("signed_out", "", NEUTRAL % "the key store is unavailable"))
        self.assertNotIn("delete", vault.calls, "the stored sign-in stays for the windows that can read it")
        self.assertNotIn("delete", grants.calls, "and so do the grant keys")
        self.assertEqual(self.console.requests, [])

    def test_an_unreadable_store_never_ends_a_sign_in_another_window_holds(self):
        """Review of 6a60e573f12, MUST: A holds the live sign-in in memory (its save failed) and B's store becomes
        unreadable for the session. B used to settle as signed out before asking whether another window holds the
        token, so it stopped applying the organization's policy (personal connections allowed) while A was still
        signed in. While a holder exists, B waits (offline, HELD_ELSEWHERE), whatever it could read; only with no
        holder does an unreadable store sign it out neutrally (the test above). Held out: a store that only timed out."""
        from angelo_agent.team_errors import HELD_ELSEWHERE
        for vault in (Failing("unavailable", UNAVAILABLE, good=1), Failing("timeout", good=1)):
            with self.subTest(vault.kind):
                account = self.waiting_window(vault, FakeVault("grant"))
                access, erased = self.shared_erasures(account)
                with mock.patch.object(account._record.holder, "held_elsewhere", return_value=True):
                    with self.assertRaises(Exception) as caught:
                        account.access_token()
                self.assertNotIsInstance(caught.exception, SignInRequired, "never signed out while A holds it")
                view = account.view()
                self.assertEqual(view.status, "offline")
                if vault.kind == "unavailable":
                    self.assertEqual(getattr(view.message, "template", None), HELD_ELSEWHERE)
                access.assert_not_called()
                erased.assert_not_called()
                self.assertNotIn("delete", vault.calls)

    def test_a_store_still_shared_keeps_waiting(self):
        vault = Failing("timeout", good=1)
        account = self.waiting_window(vault, FakeVault())
        with self.assertRaises(Exception) as caught:
            account.access_token()
        self.assertNotIsInstance(caught.exception, SignInRequired)
        from angelo_agent.team_errors import READ_LATER
        view = account.view()
        self.assertEqual((view.status, getattr(view.message, "template", None)), ("offline", READ_LATER),
                         "waits, saying why: the retry's own reason, not the startup wait's")
        self.assertNotIn("delete", vault.calls)

    def test_a_window_that_never_held_a_sign_in_ends_with_nothing_to_flag(self):
        """Review of rel7, MUST 2: B waited for A's unsaved sign-in; A quit without saving or signing out. An empty
        store and no holder tell B only that it has nothing to resume: never *Signed out of your team*, and nothing
        of anyone's is erased."""
        vault = FakeVault()
        account = self.waiting_window(vault, FakeVault("grant"))
        access, erased = self.shared_erasures(account)
        with self.assertRaises(SignInRequired):
            account.access_token()
        view = account.view()
        self.assertEqual((view.status, view.ended), ("signed_out", ""))
        self.assertNotIn("delete", vault.calls)
        access.assert_not_called()
        erased.assert_not_called()

    def test_a_window_whose_store_failed_erases_nothing_when_its_own_sign_in_ends(self):
        """Review of rel7, MUST 1: A's store became unusable for the session; another window may have saved a newer
        sign-in since, so when the console refuses A's own token, A forgets its sign-in and erases nothing shared."""
        vault = FakeVault()
        account = self.account(vault=vault, grant_vault=FakeVault(), record=True)
        self.sign_in(account)
        vault.reason = UNAVAILABLE   # As TokenVault does once the store proves unusable: ``shares`` turns False.
        vault.read = lambda: (_ for _ in ()).throw(KeyStoreError("unavailable", UNAVAILABLE))
        access, erased = self.shared_erasures(account)
        self.console.revoke_all("signed out")
        with self.assertRaises(SignInRequired):
            account.access_token(stale=account._access)
        self.assertEqual(account.view().status, "signed_out")
        self.assertNotIn("delete", vault.calls)
        access.assert_not_called()
        erased.assert_not_called()

class PeerSignOutTests(AccountCase):
    """Review of rel9, MUST 5: B restored the sign-in A saved and renewed it; A signed out. B still held its renewed
    token (not usable: the sign-in changed since), so it skipped the sign-out kind and reported a loss (LOST, flagged).
    A peer's sign-out of the sign-in this window shared is a sign-out, whatever this window still holds of it."""

    def test_a_peers_sign_out_is_a_sign_out_whatever_this_window_still_holds(self):
        vault = FakeVault()
        first = self.account(vault=vault, record=True)
        self.sign_in(first)
        second = self.account(vault=vault, record=True)
        second.restore()
        wait_for(lambda: second.view().signed_in)
        self.assertTrue(second._refresh_token, "B holds its own renewed token")
        first.sign_out()
        wait_for(lambda: vault.token is None)
        with self.assertRaises(SignInRequired):
            second.access_token(stale=second._access)
        self.assertEqual((second.view().status, second.view().ended), ("signed_out", "signed_out"))


class _LockedWindowVault(FakeVault):
    """A vault view of the same underlying shared store whose reads fail once ``locked`` is True (simulating one
    window whose OS key store needs approval or is locked while another window still reads/writes the store)."""

    def __init__(self, shared, kind="approval", message="Keychain needs your approval"):
        self._shared = shared
        self.kind, self.message = kind, message
        self.locked = False
        self.reason, self.calls, self.items = "", [], {}

    @property
    def token(self):
        return self._shared.token

    @token.setter
    def token(self, value):
        self._shared.token = value

    def read(self):
        self.calls.append("read")
        if self.locked:
            raise KeyStoreError(self.kind, self.message)
        return self._shared.read()

    def write(self, token):
        self.calls.append("write")
        if self.locked:
            raise KeyStoreError(self.kind, self.message)
        return self._shared.write(token)

    def delete(self):
        self.calls.append("delete")
        if self.locked:
            raise KeyStoreError(self.kind, self.message)
        return self._shared.delete()


class ReadLaterCrossWindowSignOutTests(AccountCase):
    """2.4.0 fix (doc/angelo/ai_providers.rst): a window already offline in READ_LATER (key store locked or needs
    approval) reads the shared ledger without touching the locked key store, signs out and drops the organization's
    policy when another window signs out of its sign-in (or its replacement chain), and never erases items whose
    ownership cannot be proven or signs out an unrelated window that never held a sign-in."""

    def _enter_read_later(self, shared_vault, kind="approval"):
        """Sign in on window A, rotate on window B so A must read the store, then lock A's store -> A enters
        OFFLINE (READ_LATER) while keeping the organization's policy."""
        from angelo_agent.team_errors import READ_LATER
        self.console.policy = {"allowPersonalConnections": False}
        a_vault = _LockedWindowVault(shared_vault, kind=kind)
        window_a = self.account(vault=a_vault, record=True)
        self.sign_in(window_a)
        self.assertIsNotNone(window_a.view().org_policy)
        window_b = self.account(vault=shared_vault, record=True)
        window_b.restore()
        wait_for(lambda: window_b.view().signed_in)
        # B rotates the refresh token so A's in-memory copy is marked spent and A must read the store to renew.
        window_b.access_token(stale=window_b._access)
        a_vault.locked = True
        with self.assertRaises(Exception) as caught:
            window_a.access_token(stale=window_a._access)
        self.assertNotIsInstance(caught.exception, SignInRequired)
        view = window_a.view()
        self.assertEqual((view.status, getattr(view.message, "template", None)), ("offline", READ_LATER))
        self.assertIsNotNone(view.org_policy)
        return window_a, a_vault, window_b

    def test_tick_signs_out_read_later_window_when_peer_signs_out(self):
        shared_vault = FakeVault()
        window_a, a_vault, window_b = self._enter_read_later(shared_vault)
        window_b.sign_out()
        wait_for(lambda: shared_vault.token is None)
        calls_before = list(a_vault.calls)
        window_a._last.clear()
        window_a.tick(idle=True)
        wait_for(lambda: window_a.view().status == "signed_out")
        view = window_a.view()
        self.assertEqual((view.status, view.ended), ("signed_out", "signed_out"))
        self.assertIsNone(view.org_policy, "organization policy must be cleared once signed out")
        self.assertEqual(a_vault.calls, calls_before, "ledger sign-out check must not need the locked key store")

    def test_refresh_and_access_token_see_unfolded_peer_sign_out_while_read_later(self):
        """Even before the peer's Sign Out file in team-ended/ is folded into team-refresh.json, a window in
        READ_LATER signs out on either _task_refresh (via _choose) or access_token without reading the locked store."""
        for trigger in ("refresh", "access_token"):
            with self.subTest(trigger=trigger):
                shared_vault = FakeVault()
                window_a, _a_vault, window_b = self._enter_read_later(shared_vault)
                # Write an unfolded Sign Out ending file directly (as sign_out does before its worker takes the lock).
                self.assertTrue(window_b._write_ended(window_b._sid, True, op="unfolded-" + trigger))
                if trigger == "refresh":
                    window_a._task_refresh(window_a._epoch)
                else:
                    with self.assertRaises(SignInRequired) as caught:
                        window_a.access_token()
                    self.assertEqual(caught.exception.ended, "signed_out")
                view = window_a.view()
                self.assertEqual((view.status, view.ended), ("signed_out", "signed_out"))
                self.assertIsNone(view.org_policy)

    def test_replacement_stays_read_later_while_live_then_signs_out_when_successor_signs_out(self):
        from angelo_agent.team_errors import READ_LATER
        shared_vault = FakeVault()
        window_a, _a_vault, window_b = self._enter_read_later(shared_vault)
        # Window B signs in as a newer sign-in replacing A's sid1 (still live): A must stay offline in READ_LATER.
        window_c = self.account(vault=shared_vault, record=True)
        self.sign_in(window_c)
        window_a._last.clear()
        window_a.tick(idle=True)
        wait_for(lambda: "ended" not in window_a._pending and "refresh" not in window_a._pending)
        view = window_a.view()
        self.assertEqual((view.status, getattr(view.message, "template", None)), ("offline", READ_LATER))
        self.assertIsNotNone(view.org_policy)
        # Now C signs out (unfolded file first): successor chain has no live sign-in -> A signs out!
        self.assertTrue(window_c._write_ended(window_c._sid, True, op="successor-signout"))
        window_a._task_refresh(window_a._epoch)
        view = window_a.view()
        self.assertEqual((view.status, view.ended), ("signed_out", "signed_out"))
        self.assertIsNone(view.org_policy)

    def test_read_later_sign_out_never_erases_newer_sign_ins_credentials(self):
        """A's store refuses reads while B signs out and C then signs in with a new token: A signs out of its old
        sign-in and never erases C's token even if A's store allows deletes."""
        shared_vault = FakeVault()
        window_a, a_vault, window_b = self._enter_read_later(shared_vault)
        # B writes a Sign Out file (not swept yet) and then C signs in, putting C's live token in the shared vault.
        self.assertTrue(window_b._write_ended(window_b._sid, True, op="before-c"))
        window_c = self.account(vault=shared_vault, record=True)
        self.sign_in(window_c)
        c_token = shared_vault.token
        self.assertTrue(c_token)
        # Simulate a store (like macOS Keychain for another build's item) that refuses read() but would allow delete().
        a_vault.delete = lambda: (a_vault.calls.append("delete"), shared_vault.delete())[1]
        window_a._last.clear()
        window_a.tick(idle=True)
        wait_for(lambda: window_a.view().status == "signed_out")
        self.assertEqual((window_a.view().status, window_a.view().ended), ("signed_out", "signed_out"))
        self.assertIsNone(window_a.view().org_policy)
        self.assertEqual(shared_vault.token, c_token, "newer sign-in's token must never be erased")
        self.assertNotIn("delete", a_vault.calls)

    def test_locked_store_with_no_sign_out_stays_read_later(self):
        from angelo_agent.team_errors import READ_LATER
        shared_vault = FakeVault()
        window_a, a_vault, _window_b = self._enter_read_later(shared_vault, kind="timeout")
        window_a._last.clear()
        window_a.tick(idle=True)
        wait_for(lambda: "ended" not in window_a._pending and "refresh" not in window_a._pending)
        with self.assertRaises(Exception) as caught:
            window_a.access_token(stale=window_a._access)
        self.assertNotIsInstance(caught.exception, SignInRequired)
        view = window_a.view()
        self.assertEqual((view.status, getattr(view.message, "template", None)), ("offline", READ_LATER))
        self.assertIsNotNone(view.org_policy)
        self.assertNotIn("delete", a_vault.calls)

    def test_unrelated_window_that_never_held_sign_in_stays_read_later_on_peer_sign_out(self):
        from angelo_agent.team_errors import READ_LATER
        shared_vault = FakeVault()
        window_b = self.account(vault=shared_vault, record=True)
        self.sign_in(window_b)
        # Unrelated window U started with an empty store while a holder was live (HELD_ELSEWHERE -> READ_LATER),
        # never held a sign-in or org policy of its own.
        u_vault = Failing("approval", "Keychain needs your approval", good=1)
        window_u = self.account(vault=u_vault, record=True)
        with mock.patch.object(window_u._record.holder, "held_elsewhere", return_value=True):
            window_u.restore()
            wait_for(lambda: settled(window_u))
            self.assertEqual(window_u.view().status, "offline")
        with self.assertRaises(Exception) as caught:
            window_u.access_token()
        self.assertNotIsInstance(caught.exception, SignInRequired)
        self.assertEqual(getattr(window_u.view().message, "template", None), READ_LATER)
        self.assertIsNone(window_u.view().org_policy)
        # Now B signs out: U never held a sign-in so it must NOT claim "signed_out" or delete anything.
        window_b.sign_out()
        wait_for(lambda: shared_vault.token is None)
        window_u._last.clear()
        window_u.tick(idle=True)
        wait_for(lambda: "ended" not in window_u._pending and "refresh" not in window_u._pending)
        view = window_u.view()
        self.assertEqual((view.status, view.ended, getattr(view.message, "template", None)),
                         ("offline", "", READ_LATER))
        self.assertNotIn("delete", u_vault.calls)


class EndKindTests(unittest.TestCase):
    def test_the_gateways_unauthenticated_is_an_expiry_as_a_bare_401_is(self):
        from angelo_agent import team_errors
        error = team_errors.gateway_error(401, b'{"error": {"code": "UNAUTHENTICATED", "message": "expired"}}',
                                          console=True)
        self.assertIsInstance(error, SignInRequired)
        self.assertEqual(error.ended, "expired")
        self.assertEqual(team_errors.api_error(401, b"").ended, "expired")

    def test_the_account_aware_label_reads_the_account(self):
        """``team_connections.current_view`` is the account's view while the account exists (both policy controls
        draw ``sign_in_label``/``sign_in_short`` of it), None before it or outside Blender."""
        from types import SimpleNamespace
        from angelo_agent.team_view import AccountView
        from blender_stand_in import StandIn
        # Its own import caches (review of rel5, MUST 3: an earlier file's team_account_ui left as the package's
        # attribute made current_view import another copy than the one given the account).
        with StandIn(("team_account_ui", "team_connections")) as modules:
            team_account_ui, team_connections = modules["team_account_ui"], modules["team_connections"]
            team_account_ui._account = SimpleNamespace(view=lambda: AccountView(ended="removed"))
            view = team_connections.current_view()
            self.assertEqual(view.ended, "removed")
            self.assertEqual(team_connections.sign_in_label(view), team_connections.SIGN_IN_OTHER)
            self.assertEqual(team_connections.sign_in_short(view), team_connections.SIGN_IN_OTHER)
            team_account_ui._account = None
            self.assertIsNone(team_connections.current_view())

    def test_no_team_sign_in_control_writes_its_own_label(self):
        """Every team sign-in control takes team_connections' account-aware label (Codex review of v15: two 2.2.0
        controls drew a label of their own, one of them untranslated)."""
        import re
        from pathlib import Path
        from angelo_agent import team_connections
        folder = Path(team_connections.__file__).parent
        literal = re.compile(r"""(iface_|text=)\(?\s*["']Sign [Ii]n["'\)]|TEAM_SIGN_IN\b(?!\s*=)""")
        found = []
        for path in sorted(folder.rglob("*.py")):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if "sign_in" in line and literal.search(line):
                    found.append("%s:%d" % (path.name, number))
        self.assertEqual(found, [])


class TransitionTests(AccountCase):
    def refresh_fails(self, account):
        with self.assertRaises(SignInRequired):
            account.access_token(stale=account._access)
        return account.view()

    def test_each_end_of_a_sign_in_has_its_own_kind(self):
        def expire():
            with self.console.lock:
                for entry in self.console.refresh.values():
                    entry["expires"] = 0.0
        for reasons in (True, False):   # The console's ``error_reason``, and one without it (descriptions only).
            for change, kind in ((expire, "expired" if reasons else "console"),
                                 (self.console.remove_member, "removed"),
                                 (lambda: self.console.revoke_all("signed out"), "console"),
                                 (lambda: self.console.revoke_all("refresh token reuse"), "console")):
                with self.subTest(reasons=reasons, kind=kind):
                    self.console.error_reasons, self.console.member = reasons, True
                    self.console.revoked.clear()
                    account = self.account()
                    self.sign_in(account)
                    self.assertEqual(account.view().ended, "")
                    change()
                    view = self.refresh_fails(account)
                    self.assertEqual((view.status, view.ended), ("signed_out", kind))
                    self.assertTrue(view.message)

    def test_the_persons_own_actions_and_unfinished_sign_ins(self):
        account = self.account()
        self.sign_in(account)
        account.sign_out()
        self.assertEqual((account.view().status, account.view().ended), ("signed_out", "signed_out"))
        account.begin_sign_in(device="Test computer")
        self.assertEqual(account.view().ended, "", "a status other than signed out never keeps a reason")
        account.cancel_sign_in()
        wait_for(lambda: settled(account))
        self.assertEqual(account.view().ended, "", "the person canceled: nothing to flag")
        url = account.begin_sign_in(device="Test computer")
        browse(self.console.callback(url, decision="deny"))
        wait_for(lambda: settled(account))
        self.assertEqual(account.view().ended, "", "denied in the browser by the person: nothing to flag")
        url = account.begin_sign_in(device="Test computer")
        browse(self.console.callback(url, decision="deny").replace("error=access_denied", "error=server_error"))
        wait_for(lambda: settled(account))
        self.assertEqual((account.view().ended, str(account.view().message)),
                         ("unfinished", "The console refused the sign-in; choose Sign in to try again."))

    def test_a_policy_refusal_and_a_removal_during_sign_in(self):
        self.policy = Policy(organization=OTHER_ORG_ID)
        account = self.account()
        browse(self.console.callback(account.begin_sign_in(device="Test computer")))
        wait_for(lambda: settled(account) and account.view().ended)
        self.assertEqual((account.view().status, account.view().ended), ("signed_out", "refused"))
        self.policy = Policy()
        self.console.remove_member()
        account._login_hint = "member@example.com"   # Kept from an earlier expiry: no hint once removed.
        browse(self.console.callback(account.begin_sign_in(device="Test computer")))
        wait_for(lambda: settled(account) and account.view().ended == "removed")
        self.assertEqual(account.view().status, "signed_out")
        self.assertEqual(account._login_hint, "", "the same account can't come back: its email is no hint")


class SignInLabelTests(unittest.TestCase):
    """Every sign-in control offers another account exactly where the same one can't come back (audit TS-3)."""

    def test_the_label_follows_the_kind(self):
        from angelo_agent import team_connections
        from angelo_agent.team_view import ENDS, OTHER_ACCOUNT_ENDS, AccountView
        self.assertEqual(OTHER_ACCOUNT_ENDS, {"removed", "refused"})
        for ended in ENDS:
            with self.subTest(ended=ended):
                other = ended in OTHER_ACCOUNT_ENDS
                self.assertEqual(team_connections.sign_in_label(AccountView(ended=ended)),
                                 team_connections.SIGN_IN_OTHER if other else team_connections.SIGN_IN_TEAM)
                self.assertEqual(team_connections.sign_in_short(AccountView(ended=ended)),
                                 team_connections.SIGN_IN_OTHER if other else team_connections.SIGN_IN_SHORT)
        self.assertEqual(team_connections.sign_in_label(None), team_connections.SIGN_IN_TEAM)

    def test_the_operator_and_the_plus_menu_say_it_word_for_word(self):
        import ast
        from pathlib import Path
        from angelo_agent import chat_destinations, team_connections
        source = Path(team_connections.__file__).with_name("team_account_ui.py").read_text(encoding="utf-8")
        labels = {node.targets[0].id: node.value.value for cls in ast.walk(ast.parse(source))
                  if isinstance(cls, ast.ClassDef) and cls.name == "ANGELO_OT_team_sign_in"
                  for node in cls.body if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)}
        self.assertEqual(labels["bl_label"], team_connections.SIGN_IN_TEAM)
        self.assertEqual(chat_destinations.TEAM_SIGN_IN, team_connections.SIGN_IN_TEAM)


class AtFixTests(unittest.TestCase):
    """AI Providers shows the account's messages without pointing to itself (team_errors.at_fix)."""

    def test_every_message_that_names_ai_providers_has_a_wording_for_that_page(self):
        from angelo_agent import team_errors
        pointing = {value for name, value in vars(team_errors).items()
                    if name.isupper() and isinstance(value, str) and "AI Providers" in value}
        self.assertTrue(pointing)
        self.assertEqual(set(team_errors._AT_FIX), pointing, "a new message naming the page needs its at_fix wording")
        for message, here in team_errors._AT_FIX.items():
            with self.subTest(message=message):
                self.assertNotIn("AI Providers", here)
                self.assertNotIn("Preferences", here)
                self.assertTrue(here.endswith("."), "a full sentence, like the message it stands for")

    def test_at_fix_swaps_only_those_messages(self):
        from angelo_agent import team_errors
        from angelo_agent.display_text import Text
        here = team_errors.at_fix(Text(team_errors.LOST))
        self.assertIsInstance(here, Text)
        self.assertEqual(here.template, team_errors._AT_FIX[team_errors.LOST])
        for other in (Text(team_errors.REMOVED), Text(team_errors.LIMITED, seconds=3), "Signed out.", "", None):
            self.assertIs(team_errors.at_fix(other), other)


if __name__ == "__main__":
    unittest.main()
