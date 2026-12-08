# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The sign-in ledger and binding (design v3, gap-autofocus-220.noindex/team/DESIGN-team-signin-id-v3.md).

Contract: doc/angelo/ai_providers.rst, "Whose credentials a window erases". Codex r5 and the Claude confirming review
of f0b7cbeb36c, and the v3 design review: a Sign Out is one cutoff ordered by what each sign-in saw when it was
accepted (``team_signins.covers``), never by when a fold runs or what the clock says; a browser sign-in waiting for its
first commit has its id and is refused at every handout once a Sign Out covers it, across an add-on reload; a Sign Out
labels only the sign-ins it covers; replacement evidence lives through a chain and collection; the grant key is
withdrawn only on a definite ending; an unreadable macOS slot never blocks a save; consumed-token evidence is kept per
slot; a request is sent only with a bearer of the account its path names. Held-out variants: the same instant, a clock
moved back, a retry after the fold, the chain three deep.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from host_waits import CAP_S  # noqa: E402  A completion wait's cap: only a hang reaches it.

import json
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import key_store, team_lock, team_signins, team_token_store  # noqa: E402
from angelo_agent.key_store import KeyStoreError  # noqa: E402
from angelo_agent.keychain_macos import KeychainError, MacKeychain  # noqa: E402
from angelo_agent.saved_keys import SavedKeys  # noqa: E402
from angelo_agent.team_account_owned import OwnedSignIn  # noqa: E402
from angelo_agent.team_errors import SignInRequired, TeamError  # noqa: E402
from angelo_agent.team_library_client import TeamLibraryClient  # noqa: E402
from angelo_agent.team_refresh_marks import NAME as RECORD_NAME, RecordError  # noqa: E402
from angelo_agent.team_usage_buffer import LOCK as USAGE_LOCK, UsageBuffer  # noqa: E402
from test_native_saved_keys import FakeFramework  # noqa: E402
from test_native_team_account import wait_for  # noqa: E402
from test_native_team_credential_ownership import Shared  # noqa: E402
from test_native_team_signin_ids import SignInIdCase  # noqa: E402
from test_native_team_usage_reports import receipt  # noqa: E402
import test_native_team_token_edges as edges  # noqa: E402


class Foreign(edges.Window):
    """macOS with an item another app identity made: reading needs approval; a write lands but can't be read back."""

    def read(self):
        raise KeyStoreError("approval", "Allow Angelo to use this item")

    def write(self, token):
        self.shared.write(token)
        return False


class LedgerCase(SignInIdCase):
    def stored_sid(self, window):
        return window._record.entry()["signins"].get(window._sid)

    def pending_window(self, shared):
        """A browser sign-in accepted whose first commit can't be recorded yet (a record write that fails)."""
        window = self.window(shared)
        failing = mock.patch.object(window, "_new_sign_in", side_effect=RecordError("io"))
        failing.start()
        self.sign_in(window)
        wait_for(lambda: window.view().status == "signed_in")
        self.assertTrue(window._pending_gen and window._sid, "accepted with its id, not committed")
        return window, failing


class CutoffTests(LedgerCase):
    def test_a_late_fold_never_ends_a_sign_in_made_after_the_sign_out(self):
        shared = Shared()
        first = self.signed_in(shared)
        other = self.window(shared)
        other._write_ended("", True, "late-op", at=self.clock.time())   # Written; its fold is held up.
        self.clock.advance(5)
        later = self.signed_in(shared)
        later.access_token(stale=later._access)   # Its renewal folds the old Sign Out.
        self.assertEqual(later.view().status, "signed_in")
        self.assertEqual(shared.store.token, later._refresh_token, "the later sign-in's token was erased")
        self.assertIsNone(self.stored_sid(later)["ended"])
        self.assertIsNotNone(self.stored_sid(first)["ended"], "the Sign Out still ends what it covers")

    def test_held_out_the_same_instant_goes_by_what_each_sign_in_saw(self):
        shared = Shared()
        first = self.signed_in(shared)
        first.sign_out()   # No clock step anywhere in this test.
        self.drained(first)
        later = self.signed_in(shared)
        later.access_token(stale=later._access)
        self.assertEqual(later.view().status, "signed_in")
        self.assertIsNotNone(shared.store.token)

    def test_held_out_a_clock_moved_back_never_ends_a_later_sign_in(self):
        shared = Shared()
        first = self.signed_in(shared)
        first.sign_out()
        self.drained(first)
        self.clock.wall -= 600   # An NTP step back after the Sign Out.
        later = self.signed_in(shared)
        later.access_token(stale=later._access)
        self.assertEqual(later.view().status, "signed_in")
        self.assertIsNotNone(shared.store.token)

    def test_held_out_a_retry_after_the_fold_never_moves_the_cutoff(self):
        shared = Shared()
        first = self.signed_in(shared)
        sid, at = first._sid, self.clock.time()
        first._write_ended(sid, True, "op1", at=at)
        peer = self.window(shared)
        peer._task_cleanup()   # Folds it, erases, removes its file.
        self.clock.advance(5)
        later = self.signed_in(shared)
        self.clock.advance(5)
        first._task_sign_out("", sid, "op1", True, at)   # The initiator's worker gets to it only now.
        later.access_token(stale=later._access)
        self.assertEqual(later.view().status, "signed_in")
        self.assertEqual(shared.store.token, later._refresh_token)


class PendingSignInTests(LedgerCase):
    def test_a_pending_browser_sign_in_gets_no_bearer_after_a_sign_out_elsewhere(self):
        shared = Shared()
        first = self.signed_in(shared)
        newer, failing = self.pending_window(shared)
        self.addCleanup(failing.stop)
        self.clock.advance(5)
        first.sign_out()
        self.drained(first)
        with self.assertRaises(SignInRequired):   # At once: no minute task ran.
            newer.access_token()

    def test_a_reloaded_pending_sign_in_still_ends_at_a_later_sign_out(self):
        shared = Shared()
        first = self.signed_in(shared)
        newer, failing = self.pending_window(shared)
        newer.close()   # An add-on reload: the pending sign-in is handed off.
        failing.stop()
        reloaded = self.window(shared)
        held = mock.patch.object(reloaded, "_new_sign_in", side_effect=RecordError("io"))   # Still held up.
        held.start()
        reloaded.restore()
        wait_for(lambda: reloaded.view().status != "restoring" and not reloaded._pending)
        self.assertTrue(reloaded._pending_gen)
        self.assertEqual(reloaded._accepted_at, newer._accepted_at, "acceptance time carried")
        self.clock.advance(5)
        first.sign_out()
        self.drained(first)
        held.stop()
        reloaded._task_save(reloaded._epoch)
        self.assertIsNone(shared.store.token, "a sign-in accepted before the Sign Out was stored after it")
        self.assertEqual(reloaded.view().status, "signed_out")


class ReasonTests(LedgerCase):
    def test_a_lingering_sign_out_never_labels_a_later_loss(self):
        shared = Shared()
        self.signed_in(shared)
        with mock.patch.object(OwnedSignIn, "_remove_ended", lambda self, key: None):   # Its file never goes.
            other = self.window(shared)
            other._write_ended("", True, "old-op", at=self.clock.time())
            self.clock.advance(5)
            later = self.signed_in(shared)
            peer = self.restored(shared)   # Another window on the later sign-in.
            self.assertEqual(peer._sid, later._sid)
            self.console.revoke_all("signed out")   # The console ends the later sign-in.
            with self.assertRaises(SignInRequired):
                later.access_token(stale=later._access)
            self.drained(later)
            peer._task_ended(peer._epoch)   # It learns of the ending from the ledger.
        self.assertEqual(peer.view().status, "signed_out")
        self.assertNotEqual(peer.view().ended, "signed_out", "a loss reported as the earlier Sign Out")


class ChainTests(unittest.TestCase):
    def test_a_replacement_chain_keeps_its_evidence_and_its_reason(self):
        entry = team_signins.sanitize({"gen": "g1", "spent": {}})
        s1, s2, s3 = (team_signins.create(entry, "g1", float(n)) for n in (1, 2, 3))
        for n, sid in enumerate((s1, s2, s3), 1):
            team_signins.confirm(entry, "refresh", sid, float(n))
        self.assertEqual(entry["signins"][s1]["replaced_by"], s3, "the chain collapses to its head")
        for sid in (s1, s2):
            entry["signins"][sid]["named_gone"] = True
        team_signins.collect(entry, set(), 1000.0)
        self.assertIn(s1, entry["signins"], "S1's windows still wait for S3")
        team_signins.end(entry, s3, 1001.0, why="sign_out")
        team_signins.collect(entry, set(), 2000.0)
        self.assertNotIn(s1, entry["signins"])
        self.assertEqual(team_signins.why_ended(entry, s1), "sign_out", "its reason outlives collection")

    def test_held_out_two_hundred_replacements_stay_bounded(self):
        entry = team_signins.sanitize({"gen": "g1", "spent": {}})
        first = team_signins.create(entry, "g1", 0.0)
        team_signins.confirm(entry, "refresh", first, 0.0)
        for n in range(1, 201):
            sid = team_signins.create(entry, "g1", float(n))
            for fp in range(40):
                team_signins.add(entry, sid, "fp-%d-%d" % (n, fp), float(n))
            team_signins.confirm(entry, "refresh", sid, float(n))
            previous = [s for s, v in entry["signins"].items() if v["replaced"] and v["ended"] is not None]
            for old in previous:
                entry["signins"][old]["named_gone"] = True
                team_signins.left(entry, old, float(n), False)
        live = [s for s, v in entry["signins"].items() if v["ended"] is None]
        self.assertEqual(entry["signins"][first]["replaced_by"], live[0], "S1 still resolves to the head")
        held = sum(len(v["fps"]) for s, v in entry["signins"].items() if v["ended"] is not None)
        self.assertLessEqual(held, team_signins.KEEP_COMPACT * len(entry["signins"]))


class GrantKeyTests(LedgerCase):
    def install(self, window):
        with window._lock:
            owner = (window.view().org_id, window.view().user_id)
            window._grants.install(owner, "agk_" + "k" * 30, self.clock.time() + 3600)

    def test_a_key_stays_through_routine_writes_and_goes_at_a_definite_ending(self):
        shared = Shared()
        first = self.signed_in(shared)
        self.install(first)
        second = self.restored(shared)
        second.access_token(stale=second._access)   # A rotation elsewhere: marks, write-ahead, confirmation.
        self.assertTrue(first.grant_key(), "a routine record write withdrew the key (running turns would end)")
        second.sign_out()
        self.drained(second)
        self.assertEqual(first.grant_key(), "", "an ended sign-in's key was handed out until the minute check")


class UnreadableSlotTests(LedgerCase):
    def test_an_item_another_app_made_never_blocks_a_save(self):
        shared = Shared()
        window = self.account(vault=Foreign(shared.store), access_vault=shared.access, grant_vault=shared.grants,
                              record=True)
        self.sign_in(window)
        wait_for(lambda: not window._pending_gen)
        self.assertEqual(shared.store.token, window._refresh_token, "the first commit wrote")
        entry = window._record.entry()
        self.assertEqual(entry["slots"]["refresh"]["sid"], window._sid, "a landed unreadable write confirms")
        window.access_token(stale=window._access)   # A rotation.
        self.assertEqual(shared.store.token, window._refresh_token, "the rotation wrote")
        newest = window._refresh_token
        window.close()
        self.assertEqual(shared.store.token, newest)

    def test_held_out_an_unreadable_slot_never_displaces_another_live_pending_sign_in(self):
        shared = Shared()
        window = self.signed_in(shared)

        def other_pending(entry):
            sid = team_signins.create(entry, entry["gen"], self.clock.time())
            team_signins.pending(entry, "refresh", sid, self.clock.time())
            return None, True
        with window._process_lock():
            window._record.transact(other_pending)
            self.assertIsNone(window._write_ahead(window._sid, "token-x", "", unreadable=True))
            self.assertIs(window._write_ahead(window._sid, "token-y", window._refresh_token), True)


class EvidenceTests(LedgerCase):
    def test_consumed_token_evidence_stays_while_the_access_item_cannot_be_read(self):
        shared = Shared()
        window = self.signed_in(shared)
        used = "consumed-token"
        window._used_preds[:] = [used]

        def unreadable():
            raise KeyStoreError("timeout", "The key store didn't respond")
        with mock.patch.object(shared.access, "read", unreadable), window._process_lock():
            window._erase_used(window._sid, "newest-token")
        self.assertEqual(window._used_preds, [used], "evidence retired on a read failure")

    def test_an_unreadable_sign_out_file_still_counts_as_a_sign_out(self):
        shared = Shared()
        window = self.signed_in(shared)
        folder = window._folder() / team_signins.ENDED_DIR
        folder.mkdir(exist_ok=True)
        name = team_signins.write_ended.__globals__["_console_key"](window.console_url) + "-signout-broken"
        (folder / name).write_bytes(b"\x00not json")
        ops = window._ending_ops()
        self.assertTrue(ops["signout-broken"][1], "read as no Sign Out")
        self.assertGreater(ops["signout-broken"][0], 0)


class BindingTests(LedgerCase):
    def test_a_library_client_never_sends_another_accounts_bearer(self):
        shared = Shared()
        window = self.signed_in(shared)
        client = TeamLibraryClient(window, transport=lambda *args: self.fail("sent with another account's bearer"))
        window._update(org_id="another-organization")   # Another account adopted since the client was made.
        with self.assertRaises(TeamError):
            client.call("GET", client._org("library"))

    def test_a_request_built_for_one_account_waits_for_its_bearer(self):
        shared = Shared()
        window = self.signed_in(shared)
        with window._lock:
            expect = {"epoch": window._epoch, "sid": window._sid, "org": "another-organization",
                      "user": window.view().user_id}
        window._transport = lambda *args: self.fail("sent with another account's bearer")
        with self.assertRaises(TeamError):
            window._authorized("GET", "/api/orgs/another-organization/members", expect=expect)


class RoundSixTests(LedgerCase):
    """Codex r6 of df49de173e0, the normal-use MUSTs: a replaced window after its successor signed out; a second Sign
    Out from a window still on an ended sign-in; a rate-limited renewal across a replacement; an unreadable save across
    an add-on reload."""

    def test_a_replaced_window_hands_out_no_bearer_once_its_successor_signed_out(self):
        shared = Shared()
        older = self.signed_in(shared)
        self.clock.advance(1)
        newer = self.signed_in(shared)   # Signs in again in another window: replaces the older sign-in.
        newer.sign_out()
        self.drained(newer)
        with self.assertRaises(SignInRequired):
            older.access_token()   # Its cached bearer is still fresh.
        self.assertEqual(older.view().ended, "signed_out")

    def test_a_second_sign_out_from_a_window_still_on_an_ended_sign_in_is_seen_at_once(self):
        shared = Shared()
        first = self.signed_in(shared)
        with mock.patch.object(OwnedSignIn, "_remove_ended", lambda self, key: None):   # Both files linger.
            other = self.window(shared)
            other._write_ended(first._sid, True, "op1", at=self.clock.time())
            self.clock.advance(5)
            later = self.signed_in(shared)
            later.access_token()   # Live: the answer is cached.
            self.clock.advance(5)
            other._write_ended(first._sid, True, "op2", at=self.clock.time())   # Same id, a newer operation.
            with self.assertRaises(SignInRequired):
                later.access_token()

    def test_a_rate_limited_renewal_keeps_the_installed_account_until_it_adopts_the_new_one(self):
        shared = Shared()
        older = self.signed_in(shared)
        first = older._sid
        self.clock.advance(1)
        newer = self.signed_in(shared)   # The store now holds the newer sign-in's token.
        shared.access.token = None   # No answer of another window to borrow: this window renews itself.
        self.console.fail_next_refresh = 429
        with self.assertRaises(TeamError):
            older.access_token(stale=older._access)
        self.assertEqual((older._sid, older._kept_sid), (first, newer._sid), "installed before it was adopted")
        older.access_token()
        self.assertEqual(older._sid, newer._sid)
        wait_for(lambda: older.view().providers is not None)   # The new sign-in's providers read was queued.

    def test_an_unreadable_save_survives_an_add_on_reload(self):
        shared = Shared()
        window = self.account(vault=Foreign(shared.store), access_vault=shared.access, grant_vault=shared.grants,
                              record=True)
        self.sign_in(window)
        wait_for(lambda: not window._pending_gen)
        self.assertEqual(window.view().stored, "unreadable")
        window.close()
        reloaded = self.account(vault=Foreign(shared.store), access_vault=shared.access, grant_vault=shared.grants,
                                record=True)
        reloaded.restore()
        wait_for(lambda: reloaded.view().status != "restoring" and not reloaded._pending)
        self.assertEqual(reloaded.view().status, "signed_in")


class RoundSevenTests(LedgerCase):
    """Codex r7 of ee25e0bfd01, MUSTs 1-2: a first save that failed for certain, then quit, never blocks a later
    sign-in's save over an unreadable item (one that may have landed still does); the quit-time usage report never
    sends the bearer of a sign-in that ended in another window."""

    def first_save_fails(self, shared, kind):
        window = self.window(shared)
        window._stored.vault.failing, window._stored.vault.kind = True, kind
        self.sign_in(window)
        wait_for(lambda: not window._pending_gen and not window._pending)   # Recorded; its store write failed.
        self.assertIsNone(shared.store.token)
        window.close()   # Quit with it unsaved.
        later = self.account(vault=Foreign(shared.store), access_vault=shared.access, grant_vault=shared.grants,
                             record=True)
        self.sign_in(later)
        wait_for(lambda: not later._pending and later.view().status == "signed_in")
        return later

    def test_a_first_save_that_failed_before_a_quit_never_blocks_the_next_sign_in(self):
        shared = Shared()
        later = self.first_save_fails(shared, "approval")
        self.assertEqual(shared.store.token, later._refresh_token, "the next sign-in's save was blocked")

    def test_held_out_a_first_save_that_may_have_landed_still_blocks(self):
        shared = Shared()
        self.first_save_fails(shared, "timeout")
        self.assertIsNone(shared.store.token, "an unreadable item that may be the pending sign-in's was written over")

    def test_the_quit_report_never_sends_an_ended_sign_ins_bearer(self):
        shared = Shared()
        older = self.signed_in(shared)
        self.clock.advance(1)
        newer = self.signed_in(shared)   # Replaces it; then signs the computer out.
        newer.sign_out()
        self.drained(newer)
        sent = []
        batch = {"batchId": "b1", "events": []}
        with mock.patch.object(older, "_save_usage", return_value=True), \
                mock.patch.object(older, "_usage_buffer", mock.Mock(take=lambda *a, **k: batch)), \
                mock.patch.object(older, "_send_usage", lambda *args: sent.append(args)):
            older._report_at_exit()
        self.assertEqual(sent, [], "a quit report went out with an ended sign-in's bearer")


class RoundEightTests(LedgerCase):
    """Codex r8 of 569795364cf, MUSTs 1-2: a first save that may have landed stays a reservation across an unreadable
    refused retry; a refusal's outcome survives a peer's cleanup of the slot record."""

    def failed_window(self, shared, kinds, unreadable_at_quit=False):
        window = self.window(shared)
        window._stored.vault.failing, window._stored.vault.kind = True, kinds[0]
        self.sign_in(window)
        wait_for(lambda: not window._pending_gen and not window._pending)
        window._stored.vault.kind = kinds[-1]   # The quit's last try meets this.
        window._stored.vault.unreadable = unreadable_at_quit
        window.close()
        return window

    def later(self, shared):
        window = self.account(vault=Foreign(shared.store), access_vault=shared.access, grant_vault=shared.grants,
                              record=True)
        self.sign_in(window)
        wait_for(lambda: not window._pending and window.view().status == "signed_in")
        return window

    def test_a_write_that_may_have_landed_stays_reserved_after_a_refused_retry(self):
        shared = Shared()
        self.failed_window(shared, ("timeout", "approval"), unreadable_at_quit=True)
        self.later(shared)
        self.assertIsNone(shared.store.token, "an item that may be the earlier sign-in's was written over")

    def test_a_refusal_survives_a_peers_cleanup_of_the_slot(self):
        shared = Shared()
        first = self.signed_in(shared)
        first.sign_out()
        self.drained(first)
        self.clock.advance(5)
        failed = self.failed_window(shared, ("approval",))
        self.clock.advance(team_signins.COLLECT_AFTER + 10)
        peer = self.window(shared)
        peer._task_cleanup()   # Collects the ended sign-in; the slot record is rewritten around the pending one.
        mark = peer._record.entry()["slots"]["refresh"]
        self.assertEqual((mark["sid"], mark["pending"], mark["outcome"]), ("", failed._sid, team_signins.FAILED))
        later = self.later(shared)
        self.assertEqual(shared.store.token, later._refresh_token, "the next sign-in's save was blocked")


class RoundNineTests(LedgerCase):
    """Codex r9 of c397686b1ac: MUST-1 (mutation certainty across STORE_CALLS contention vs post-dispatch timeout,
    conclusive slot observation once writes settle, rotation and reload), SHOULD-1 (preserve confirmed mutation across
    read-back failures), SHOULD-2 (quit report rechecks admission after UsageBuffer.take), SHOULD-3 (shared files-first
    admission/reason snapshot and folded receipt precedence), SHOULD-4 (r8 failed bit requires slot confirmation)."""

    def mac_window(self, framework, *, timeout=1.0, **extra):
        backend = MacKeychain(framework, service=team_token_store.ACCOUNT_SERVICE)
        vault = team_token_store.TokenVault(backend, self.console.url, "p1", timeout=timeout)
        return self.account(vault=vault, record=True, **extra)

    def test_must1_load_saved_key_contention_timeout_before_dispatch_never_blocks_later_save(self):
        framework = FakeFramework()
        prompt_entered, prompt_release = threading.Event(), threading.Event()
        self.addCleanup(prompt_release.set)

        class PromptBackend:
            def read(self, account, interactive=False):
                prompt_entered.set()
                prompt_release.wait(CAP_S)
                raise KeychainError(-128, interactive=True)

            def write(self, *args, **kwargs):
                return True

            def delete(self, *args, **kwargs):
                return True

        saved_keys = SavedKeys(PromptBackend(), "p1")
        self.addCleanup(saved_keys.close)
        saved_keys.load("11111111-1111-1111-1111-111111111111", interactive=True)
        self.assertTrue(prompt_entered.wait(CAP_S), "Load Saved Key never acquired STORE_CALLS")

        first = self.mac_window(framework, timeout=0.15)
        self.sign_in(first)
        wait_for(lambda: not first._pending_gen and not first._pending)
        self.assertEqual(first._record.entry()["slots"]["refresh"]["outcome"], team_signins.FAILED,
                         "a write cancelled before reaching Keychain recorded MAYBE")

        prompt_release.set()
        saved_keys.close()
        wait_for(lambda: not key_store.STORE_CALLS.locked())
        framework.add_status = framework.update_status = -25308   # Quit while Keychain is still locked.
        first.close()
        self.assertTrue(first.join(CAP_S))
        self.assertEqual(first._record.entry()["slots"]["refresh"]["outcome"], team_signins.FAILED)

        # Unlock Keychain, seed an item owned by build-1, and sign in with build-2 (needs read approval).
        framework.add_status = framework.update_status = None
        seed = MacKeychain(framework, service=team_token_store.ACCOUNT_SERVICE)
        seed.write(first._stored.vault.account, "older-build-token", "seed")
        framework.build = "build-2"
        later = self.mac_window(framework, timeout=1.0)
        self.sign_in(later)
        wait_for(lambda: not later._pending and later.view().status == "signed_in")
        framework.build = "build-1"
        self.assertEqual(seed.read(first._stored.vault.account), later._refresh_token,
                         "an unlocked build needing read approval was blocked by a write that never started")

    def test_must1_timeout_after_dispatch_stays_reserved_until_settled_and_conclusively_observed(self):
        framework = FakeFramework()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        self.addCleanup(team_token_store.STALLED.update, reason="")
        orig_add = framework.add
        hang_once = [True]

        def hanging_add(attributes):
            if hang_once[0]:
                hang_once[0] = False
                entered.set()
                release.wait(CAP_S)
                return -25308   # Settled late without mutating Keychain.
            return orig_add(attributes)

        framework.add = hanging_add
        first = self.mac_window(framework, timeout=0.15)
        with mock.patch.object(team_signins, "FENCE_CAP", 0.05):
            self.sign_in(first)
            wait_for(lambda: not first._pending_gen and not first._pending)
        self.assertTrue(entered.is_set(), "backend write never started")
        self.assertEqual(first._record.entry()["slots"]["refresh"]["outcome"], team_signins.MAYBE)

        # While the hung write is still running, a slot read cannot resolve MAYBE.
        self.assertTrue(first._indoubt_live())
        entry = first._record.entry()
        self.assertFalse(team_signins.confirmed_by_store(entry, "", self.clock.time(), settled=False))
        self.assertEqual(entry["slots"]["refresh"]["outcome"], team_signins.MAYBE)

        # Hung write finishes without storing; clear process-wide stall and simulate locked quit retry.
        release.set()
        team_token_store.STALLED["reason"] = ""
        wait_for(lambda: not first._indoubt_live() and not team_token_store._stalled())
        orig_copy = framework.copy_data
        framework.copy_data = lambda query: (-25308, None)   # Locked Keychain: unreadable and unwriteable at quit.
        framework.add_status = framework.update_status = -25308
        first.close()
        self.assertTrue(first.join(CAP_S))
        self.assertEqual(first._record.entry()["slots"]["refresh"]["outcome"], team_signins.MAYBE,
                         "genuine uncertainty was dropped by an unreadable refused quit retry")

        # Unlock Keychain, seed foreign item; build-2 (unreadable) stays blocked behind MAYBE.
        framework.copy_data = orig_copy
        framework.add_status = framework.update_status = None
        seed = MacKeychain(framework, service=team_token_store.ACCOUNT_SERVICE)
        seed.write(first._stored.vault.account, "foreign-seed", "seed")
        framework.build = "build-2"
        blocked = self.mac_window(framework, timeout=1.0)
        self.sign_in(blocked)
        wait_for(lambda: not blocked._pending and blocked.view().status == "signed_in")
        blocked.close()
        self.assertTrue(blocked.join(CAP_S))
        framework.build = "build-1"
        self.assertEqual(seed.read(first._stored.vault.account), "foreign-seed",
                         "an unreadable peer overwrote behind an unresolved MAYBE")

        # A readable peer conclusively observes the slot once writes have settled -> resolves MAYBE to FAILED.
        peer = self.mac_window(framework, timeout=1.0)
        with peer._process_lock():
            peer._reconcile(seed.read(first._stored.vault.account), readable=True, settled=True)
        self.assertEqual(peer._record.entry()["slots"]["refresh"]["outcome"], team_signins.FAILED)

        # Now build-2 (unreadable) saves without being blocked.
        framework.build = "build-2"
        later = self.mac_window(framework, timeout=1.0)
        self.sign_in(later)
        wait_for(lambda: not later._pending and later.view().status == "signed_in")
        framework.build = "build-1"
        self.assertEqual(seed.read(first._stored.vault.account), later._refresh_token)

    def test_must1_rotation_and_reload_follow_the_same_mutation_certainty_rule(self):
        # 1. Rotation skipping write (ahead is None) must never inherit a stale timeout/MAYBE.
        shared = Shared()
        window = self.window(shared)
        window._stored.vault.failing, window._stored.vault.kind = True, "approval"
        self.sign_in(window)
        wait_for(lambda: not window._pending_gen and not window._pending)
        self.assertEqual(window._record.entry()["slots"]["refresh"]["outcome"], team_signins.FAILED)
        window._stored.failure_kind = "timeout"   # Stale field from an unrelated earlier error.
        window._stored.last_mutation = key_store.MUTATION_MAYBE
        with window._refresh_lock, window._process_lock():
            window._observed = None   # Forces ahead is None in _save_rotated (no store call made).
            window._save_rotated({"refresh": "rt_rot", "access": "at", "expires_in": 600}, window._epoch)
        self.assertEqual(window._record.entry()["slots"]["refresh"]["outcome"], team_signins.FAILED,
                         "skipped rotation write inherited stale MAYBE")
        window.close()
        self.assertTrue(window.join(CAP_S))

        # 2. Add-on reload in the same process still sees an unsettled mutation from the prior account's vault.
        done = threading.Event()
        team_token_store.STALLED["mutations"].append(done)
        self.addCleanup(done.set)
        reloaded = self.window(shared)
        self.assertTrue(reloaded._indoubt_live(), "reloaded account missed an unsettled mutation in the same process")
        done.set()
        self.assertFalse(reloaded._indoubt_live())

    def test_should1_post_write_read_back_failure_preserves_confirmed_save(self):
        for read_status in (-1, -128):   # failed, denied after SecItemAdd succeeded
            with self.subTest(read_status=read_status):
                framework = FakeFramework()
                orig_copy = framework.copy_data
                fail_read = [True]

                def copy_data(query, s=read_status):
                    return (s, None) if fail_read[0] else orig_copy(query)

                framework.copy_data = copy_data
                first = self.mac_window(framework, timeout=1.0)
                self.sign_in(first)
                wait_for(lambda: not first._pending_gen and not first._pending)
                s1, t1 = first._sid, first._refresh_token
                self.assertEqual(first.view().stored, "unreadable")
                slot = first._record.entry()["slots"]["refresh"]
                self.assertEqual((slot["sid"], slot["pending"]), (s1, ""), "confirmed write was not recorded")
                first.close()
                self.assertTrue(first.join(CAP_S))

                # Peer needing read approval tries to sign in, then its own write is refused.
                fail_read[0] = False
                framework.build = "build-2"
                framework.update_status = -25308
                peer = self.mac_window(framework, timeout=1.0)
                self.sign_in(peer)
                wait_for(lambda: not peer._pending and peer.view().status == "signed_in")
                entry = peer._record.entry()
                self.assertEqual(team_signins.state(entry, s1), team_signins.CURRENT,
                                 "confirmed sign-in was tombstoned after read-back failure")
                framework.build = "build-1"
                reader = MacKeychain(framework, service=team_token_store.ACCOUNT_SERVICE)
                self.assertEqual(reader.read(first._stored.vault.account), t1)
                peer.close()
                self.assertTrue(peer.join(CAP_S))

        # Read-back value mismatch preserves uncertainty (MAYBE, never FAILED), so unreadable peer does not tombstone.
        framework = FakeFramework()
        orig_copy = framework.copy_data
        framework.copy_data = lambda query: (orig_copy(query)[0], b"different")
        mismatch = self.mac_window(framework, timeout=1.0)
        self.sign_in(mismatch)
        wait_for(lambda: not mismatch._pending_gen and not mismatch._pending)
        self.assertEqual(mismatch._record.entry()["slots"]["refresh"]["outcome"], team_signins.MAYBE)

    def test_should2_quit_report_rechecks_admission_after_usage_buffer_take(self):
        shared = Shared()
        buf = UsageBuffer(self.folder.name)
        first = self.window(shared)
        first._usage_buffer = buf
        self.sign_in(first)
        self.assertTrue(first.count_agent_task(receipt()))
        self.assertTrue(first._save_usage())
        peer = self.restored(shared)

        # Hold team-usage.lock while _report_at_exit waits in UsageBuffer.take(); peer signs out during the lock wait.
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        orig_take = buf.take

        def locked_take(*args, **kwargs):
            entered.set()
            release.wait(CAP_S)
            return orig_take(*args, **kwargs)

        buf.take = locked_take
        sent = []
        orig_transport = first._transport

        def spy_transport(method, url, *args, **kwargs):
            if "/usage/app-reports" in url:
                sent.append(url)
            return orig_transport(method, url, *args, **kwargs)

        first._transport = spy_transport
        worker = threading.Thread(target=first._report_at_exit)
        worker.start()
        self.assertTrue(entered.wait(CAP_S))
        with team_lock.held(self.folder.name, 5, name=USAGE_LOCK):
            peer.sign_out()
            self.drained(peer)
            release.set()
        worker.join(CAP_S)
        self.assertEqual(sent, [], "quit report sent bearer after peer Sign Out published during take()")
        owner = (self.console.url, first.view().org_id, first.view().user_id)
        _counts, queued = UsageBuffer(self.folder.name).pending(owner, self.clock.time())
        self.assertIsNotNone(queued, "batch was dropped instead of left queued for the next sign-in")

    def test_should3_pending_sign_in_uses_admission_snapshot_across_fold_and_unlink(self):
        shared = Shared()
        first = self.signed_in(shared)
        pending, failing = self.pending_window(shared)
        self.addCleanup(failing.stop)
        self.clock.advance(5)
        first._write_ended(first._sid, True, "op-fold-race", at=self.clock.time())

        # Admission and reason share one files-first snapshot: if reason tried a second record-first read and a fold
        # + unlink happened after that read, it would miss both the receipt and the unlinked file and report "lost".
        orig_entry = pending._record.entry
        calls = [0]

        def fold_on_second_record_read():
            calls[0] += 1
            result = orig_entry()
            if calls[0] == 2:
                with first._process_lock():
                    first._sweep()
            return result

        pending._record.entry = fold_on_second_record_read
        with self.assertRaises(SignInRequired) as caught:
            pending.access_token()
        self.assertEqual(calls[0], 1, "reason lookup re-read the record instead of reusing the admission snapshot")
        self.assertEqual(pending.view().ended, "signed_out", "pending sign-in misreported Sign Out as lost")
        self.assertEqual(caught.exception.ended, "signed_out")

        # Direct _signed_out_reason() also reads files first, then the record: a fold+unlink between them still sees it.
        pending2, failing2 = self.pending_window(shared)
        self.addCleanup(failing2.stop)
        self.clock.advance(5)
        first._write_ended("", True, "op-direct-reason", at=self.clock.time())
        orig_files = pending2._ended_files

        def fold_after_files():
            found = orig_files()
            with first._process_lock():
                first._sweep()
            return found

        with mock.patch.object(pending2, "_ended_files", fold_after_files):
            self.assertTrue(pending2._signed_out_reason(pending2._sid))

    def test_should3_folded_receipt_takes_precedence_for_duplicate_operation_id(self):
        shared = Shared()
        first = self.signed_in(shared)
        op_time = self.clock.time()
        first._write_ended(first._sid, True, "dup-op", at=op_time)
        with first._process_lock():
            first._sweep()   # Folded into entry["signouts"]["signout-dup-op"] with t=op_time.

        # Recreate a damaged/lingering file with the same operation id and a much newer mtime.
        folder = first._folder() / team_signins.ENDED_DIR
        folder.mkdir(exist_ok=True)
        path = folder / (team_signins.write_ended.__globals__["_console_key"](first.console_url) + "-signout-dup-op")
        path.write_bytes(b"\x00corrupt")
        newer_mtime = op_time + 200.0
        os.utime(path, (newer_mtime, newer_mtime))

        # A legacy/unseen sign-in accepted after op_time (but before the file's corrupt mtime) is NOT covered.
        later_value = {"t": op_time + 50.0, "seen": None}
        entry = first._record.entry()
        files = first._ended_files()
        self.assertFalse(first._signed_out_since(later_value, entry, files.get("*", ())),
                         "lingering file mtime overrode folded receipt timestamp")
        legacy = team_signins.create(entry, entry["gen"], op_time + 50.0, legacy=True, seen=None)
        self.assertFalse(team_signins.ended(entry, legacy, files),
                         "ended() let lingering file override folded receipt")

    def test_should4_r8_failed_bit_needs_conclusive_slot_observation(self):
        shared = Shared()
        first = self.window(shared)
        first._stored.vault.failing, first._stored.vault.kind = True, "approval"
        self.sign_in(first)
        wait_for(lambda: not first._pending_gen and not first._pending)
        s1 = first._sid
        first.close()
        self.assertTrue(first.join(CAP_S))

        # Rewrite slot on disk in r8 format (failed="1", no outcome field).
        path = Path(self.folder.name, RECORD_NAME)
        data = json.loads(path.read_text())
        data["accounts"][self.console.url]["slots"]["refresh"] = {
            "sid": "", "gen": "", "pending": s1, "prior": "", "prior_sid": "", "failed": "1"}
        path.write_text(json.dumps(data))

        # Unreadable Foreign peer does NOT blindly trust r8's failed="1" without independent confirmation.
        blocked = self.account(vault=Foreign(shared.store), access_vault=shared.access, grant_vault=shared.grants,
                               record=True)
        self.sign_in(blocked)
        wait_for(lambda: not blocked._pending and blocked.view().status == "signed_in")
        self.assertIsNone(shared.store.token, "r8 failed bit unblocked unreadable peer without confirmation")
        blocked.close()
        self.assertTrue(blocked.join(CAP_S))

        # Readable peer conclusively observes the empty slot with writes settled -> resolves to FAILED -> unblocks.
        peer = self.window(shared)
        with peer._process_lock():
            peer._reconcile("", readable=True, settled=True)
        self.assertEqual(peer._record.entry()["slots"]["refresh"]["outcome"], team_signins.FAILED)
        later = self.account(vault=Foreign(shared.store), access_vault=shared.access, grant_vault=shared.grants,
                             record=True)
        self.sign_in(later)
        wait_for(lambda: not later._pending and later.view().status == "signed_in")
        self.assertEqual(shared.store.token, later._refresh_token)


if __name__ == "__main__":
    unittest.main()
