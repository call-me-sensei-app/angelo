# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every shared team credential belongs to a sign-in id; only an ended one's items are erased (``team_signins``).

Contract: doc/angelo/ai_providers.rst, "Whose credentials a window erases". Design review of the sign-in id
(review-team-signin-id-design-claude.md), each case one of its interleavings: a late store write after the sweep, a
writer that missed the tombstone, an older build's rotation under this build's sign-in, an upgrade from a record
without sign-in ids, a Sign Out the team lock held up across a quit, a store call that outlives the fence, an older
build reading and replacing a record this build wrote. Held-out cases: the rules of ``attribute`` on their own, a live
sign-in's items never erased by another's ending, a window renewing its stored token after another sign-in's save
failed.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import team_lock, team_signins, team_token_store  # noqa: E402
from angelo_agent.key_store import KeyStoreError  # noqa: E402
from angelo_agent.team_access_share import fingerprint  # noqa: E402
from angelo_agent.team_errors import NotSent, SignInRequired, TeamError  # noqa: E402
from angelo_agent.team_http import http_transport  # noqa: E402
from angelo_agent.team_refresh_marks import NAME, RefreshRecord  # noqa: E402
from fake_team_console import FakeVault  # noqa: E402
from test_native_team_account import AccountCase, wait_for  # noqa: E402
from test_native_team_credential_ownership import OwnershipCase, Shared  # noqa: E402
import test_native_team_token_edges as edges  # noqa: E402  The module only: its tests aren't collected here twice.


def entry_of(window):
    with window._process_lock():
        return window._record.entry()


class AttributionRuleTests(unittest.TestCase):
    """``team_signins.attribute`` on a record entry alone."""

    def entry(self, generation="g1"):
        return team_signins.sanitize({"gen": generation, "spent": {}})

    def test_a_recorded_fingerprint_is_its_sign_ins(self):
        entry = self.entry()
        sid = team_signins.create(entry, "g1", 1.0)
        team_signins.add(entry, sid, "fp-a", 1.0)
        self.assertEqual(team_signins.attribute(entry, "refresh", "fp-a", 2.0, mint=False), sid)

    def test_an_older_builds_rotation_belongs_to_the_slots_confirmed_sign_in(self):
        entry = self.entry()
        sid = team_signins.create(entry, "g1", 1.0)
        team_signins.confirm(entry, "refresh", sid, 1.0)
        self.assertEqual(team_signins.attribute(entry, "refresh", "fp-r2", 2.0, mint=False), sid)
        self.assertIn("fp-r2", entry["signins"][sid]["fps"], "recorded: the next sweep knows it")

    def test_after_an_older_builds_generation_an_unknown_item_is_nobodys_to_erase(self):
        entry = self.entry("g2")   # An older build signed in (or out) since this build's write.
        sid = team_signins.create(entry, "g1", 1.0)
        team_signins.confirm(entry, "refresh", sid, 1.0)
        self.assertTrue(team_signins.moved_by_older_build(entry))
        self.assertEqual(team_signins.attribute(entry, "refresh", "fp-x", 2.0, mint=False), "")

    def test_an_older_builds_rotation_after_the_sign_out_stays_the_ended_sign_ins(self):
        """Design v2 review MUST 1: the ending's own generation names no sign-in; what lands under it is the ended
        one's (spent at once), never a new legacy sign-in."""
        entry = self.entry("g1")
        sid = team_signins.create(entry, "g1", 1.0)
        team_signins.confirm(entry, "refresh", sid, 1.0)
        entry["gen"] = "g-out"
        team_signins.end(entry, sid, 2.0, out="g-out")
        self.assertFalse(team_signins.moved_by_older_build(entry))
        self.assertEqual(team_signins.attribute(entry, "refresh", "fp-r2-late", 3.0), sid)
        self.assertIn("fp-r2-late", entry["spent"])

    def test_a_pending_first_write_of_another_sign_in_takes_nothing_it_did_not_write(self):
        entry = self.entry("g2")
        old = team_signins.create(entry, "g1", 1.0)
        team_signins.confirm(entry, "refresh", old, 1.0)
        new = team_signins.create(entry, "g2", 2.0)
        team_signins.pending(entry, "refresh", new)   # Its write not confirmed yet; an older build rotated meanwhile.
        self.assertEqual(team_signins.attribute(entry, "refresh", "fp-t2", 3.0, mint=False), old, "the rotation's")
        self.assertNotIn("fp-t2", entry["signins"][new]["fps"])
        self.assertEqual(team_signins.state(entry, old), team_signins.CURRENT, "a pending sign-in keeps it current")
        team_signins.confirm(entry, "refresh", new, 4.0)
        self.assertEqual(team_signins.state(entry, old), team_signins.ENDED, "replaced once the new one landed")

    def test_the_fixed_grant_item_there_at_confirmation_stays_its_earlier_owners(self):
        entry = self.entry()
        first = team_signins.attribute(entry, "refresh", "fp-old", 1.0)
        team_signins.confirm(entry, "grant", first, 1.0, held_fp="")
        second = team_signins.create(entry, "g1", 2.0)
        team_signins.confirm(entry, "grant", second, 2.0, held_fp="key-of-the-first")
        self.assertEqual(team_signins.attribute(entry, "grant", "key-of-the-first", 3.0, mint=False), first)
        self.assertEqual(team_signins.attribute(entry, "grant", "key-issued-later", 3.0, mint=False), second)

    def test_an_upgrade_mints_a_legacy_sign_in_for_the_refresh_slot_only(self):
        entry = self.entry()
        sid = team_signins.attribute(entry, "refresh", "fp-old", 1.0)
        self.assertTrue(entry["signins"][sid]["legacy"])
        self.assertEqual(entry["slots"]["refresh"]["sid"], sid)
        self.assertNotIn("grant", entry["slots"], "a key found there is nobody's until evidence says whose")

    def test_an_ended_sign_in_spends_what_it_had_and_anything_added_later(self):
        entry = self.entry()
        sid = team_signins.create(entry, "g1", 1.0)
        team_signins.add(entry, sid, "fp-a", 1.0)
        team_signins.end(entry, sid, 2.0)
        self.assertIn("fp-a", entry["spent"])
        self.assertFalse(team_signins.add(entry, sid, "fp-late", 3.0), "a writer that missed it writes nothing")
        self.assertIn("fp-late", entry["spent"])

    def test_a_tombstone_backs_off_and_is_collected_once_nothing_refers_to_it(self):
        entry = self.entry()
        sid = team_signins.create(entry, "g1", 1.0)
        team_signins.end(entry, sid, 1.0)
        team_signins.left(entry, sid, 10.0, True)
        self.assertEqual(team_signins.due(entry, 20.0), [])
        self.assertEqual(team_signins.due(entry, 71.0), [sid])
        team_signins.left(entry, sid, 71.0, True)
        self.assertEqual(entry["signins"][sid]["retry"] - 71.0, 120.0, "doubled")
        team_signins.left(entry, sid, 200.0, False)
        team_signins.collect(entry, set(), 200.0)
        self.assertIn(sid, entry["signins"], "its own grant item may still be there")
        entry["signins"][sid]["named_gone"] = True
        team_signins.collect(entry, set(), 200.0, slots_read=False)
        self.assertIn(sid, entry["signins"], "a slot that couldn't be read keeps it")
        team_signins.collect(entry, set(), 200.0)
        self.assertNotIn(sid, entry["signins"])


class SignInIdCase(OwnershipCase):
    def window(self, shared, **extra):
        extra.setdefault("record", True)
        return self.account(vault=edges.Window(shared.store), access_vault=shared.access, grant_vault=shared.grants,
                            **extra)

    def restored(self, shared):
        window = self.window(shared)
        window.restore()
        wait_for(lambda: window.view().status not in {"restoring"})
        return window


class LateWriteTests(SignInIdCase):
    """Design review MUST 1 and 2: whatever lands after an ending is never presented and is erased."""

    def test_a_write_that_lands_after_the_sweep_is_never_presented_and_is_swept(self):
        shared = Shared()
        first = self.signed_in(shared)
        sid = first._sid
        with first._process_lock():   # A second window's rotation: recorded first, then its store write times out.
            self.assertTrue(first._write_ahead(sid, "late-token-of-the-ended-sign-in"))
        first.sign_out()
        self.drained(first)
        self.assertEqual(shared.items(), (None, None, None))
        shared.store.token = "late-token-of-the-ended-sign-in"   # The timed-out write lands now.
        before = len(self.console.refresh_requests())
        later = self.restored(shared)
        with self.assertRaises((SignInRequired, TeamError)):
            later.access_token()
        self.assertEqual(len(self.console.refresh_requests()), before, "an ended sign-in's token was presented")
        self.assertIsNone(shared.store.token, "the late write was swept")

    def test_a_writer_that_missed_the_ending_stores_nothing(self):
        shared = Shared()
        first = self.signed_in(shared)
        second = self.restored(shared)
        self.assertEqual(second._sid, first._sid, "both windows on one sign-in id")
        first.sign_out()
        self.drained(first)
        with second._process_lock():
            self.assertFalse(second._write_ahead(second._sid, "rotated-after-the-ending"))
            self.assertIn(fingerprint("rotated-after-the-ending"), second._record.state()[1], "spent at once")
        self.assertIsNone(shared.store.token)


class OlderBuildTests(SignInIdCase):
    """Design review MUST 4: items an older build wrote are attributed, never orphaned or taken from another."""

    def test_an_older_builds_rotation_under_this_sign_in_goes_with_its_sign_out(self):
        shared = Shared()
        window = self.signed_in(shared)
        shared.store.token = "rotated-by-an-older-build"   # Same generation: an older build renews, never bumps.
        window.sign_out()
        self.drained(window)
        self.assertIsNone(shared.store.token, "an older build's rotation of the signed-out sign-in stayed")

    def test_an_upgrade_restores_without_signing_in_again_and_signs_out_cleanly(self):
        shared = Shared()
        first = self.signed_in(shared)
        first.close()
        path = Path(self.folder.name, NAME)   # As an older build left it: no sign-in ids at all.
        value = json.loads(path.read_text())
        for entry in value["accounts"].values():
            for key in ("signins", "slots", "indoubt"):
                entry.pop(key, None)
        path.write_text(json.dumps(value))
        upgraded = self.restored(shared)
        upgraded.access_token(stale=upgraded._access)
        self.assertEqual(upgraded.view().status, "signed_in", "an upgrade asked for a new sign-in")
        self.assertTrue(entry_of(upgraded)["signins"][upgraded._sid]["legacy"])
        upgraded.sign_out()
        self.drained(upgraded)
        self.assertEqual(shared.items(), (None, None, None), "Sign Out is computer-wide, as in every older build")

    def test_an_older_build_reads_marks_and_replaces_a_record_with_sign_in_ids(self):
        older = importlib.import_module("team_refresh_marks_v210")
        shared = Shared()
        window = self.signed_in(shared)
        sid = window._sid
        record = older.RefreshRecord(self.folder.name, window.console_url)
        with team_lock.held(self.folder.name):
            generation, _spent = record.state()
            record.mark("presented-by-an-older-build")
            self.assertEqual(generation, entry_of_record(window)["gen"])
            self.assertIn(sid, entry_of_record(window)["signins"], "an older build's mark kept the sign-in ids")
            record.bump()   # Its sign-out.
            self.assertIn(sid, entry_of_record(window)["signins"], "its new generation kept them too")


def entry_of_record(window):
    return RefreshRecord(window._record.path.parent, window.console_url).entry()


class DurableEndingTests(SignInIdCase):
    """Design review MUST 3: a Sign Out the team lock held up survives a quit."""

    def test_a_sign_out_that_could_not_take_the_lock_ends_the_sign_in_at_the_next_launch(self):
        shared = Shared()

        def offline_revoke(method, url, headers=None, body=None, timeout=20, *args, **kwargs):
            if url.endswith("/api/oauth/revoke"):   # Offline when it signs out: the console never hears of it.
                raise NotSent("offline")
            return http_transport(method, url, headers, body, timeout)
        window = self.window(shared, lock_timeout=0.2, transport=offline_revoke)
        self.sign_in(window)
        wait_for(lambda: shared.store.token is not None and not window._pending_gen and not window._unsaved)
        with team_lock.held(self.folder.name):   # Another process holds the team lock past the wait.
            window.sign_out()
            self.drained(window)
            self.assertIsNotNone(shared.store.token, "erased without the lock")
            self.assertTrue(team_signins.read_ended(self.folder.name, window.console_url), "no durable ending")
            window.close()   # Quit before the minute's retry.
        later = self.restored(shared)
        with self.assertRaises((SignInRequired, TeamError)):
            later.access_token()
        self.drained(later)
        self.assertIsNone(shared.store.token, "the next launch restored a signed-out sign-in")
        self.assertEqual(team_signins.read_ended(self.folder.name, later.console_url), {}, "folded")


class LiveSignInTests(SignInIdCase):
    """Held out: another sign-in's per-grant ending never takes a live sign-in's items; a Sign Out is computer-wide
    from whichever window it is clicked in, a replaced one too (Codex r3 MUST 1; both older baselines erase)."""

    def test_a_replaced_window_moves_to_the_newer_sign_in_whatever_its_own_grant_says(self):
        shared = Shared()
        older = self.signed_in(shared)
        token = older._refresh_token
        newer = self.signed_in(shared)   # Replaces the stored sign-in.
        self.assertNotEqual(older._sid, newer._sid)
        with self.console.lock:   # Only the older grant ends: its token is never presented again anyway.
            self.console.revoked[self.console.refresh[token]["grant"]] = "signed out"
        older.access_token(stale=older._access)
        self.assertEqual((older.view().status, older._sid), ("signed_in", newer._sid))
        self.assertIsNotNone(shared.store.token)
        newer.access_token(stale=newer._access)
        self.assertEqual(newer.view().status, "signed_in")

    def test_sign_out_in_a_replaced_window_signs_the_computer_out(self):
        shared = Shared()
        older = self.signed_in(shared)
        newer = self.signed_in(shared)
        older.sign_out()
        self.drained(older)
        self.assertEqual(shared.items()[:2], (None, None))
        with self.assertRaises(SignInRequired):
            newer.access_token(stale=newer._access)
        self.assertEqual(newer.view().ended, "signed_out")


class FenceTests(AccountCase):
    """Design review MUST 5: a store write that outlives the fence is recorded in doubt and stops the store."""

    def test_a_write_past_the_cap_is_recorded_in_doubt(self):
        release = threading.Event()

        class Hanging:
            service = comment = ""

            def write(self, account, token, label, interactive=False):
                release.wait(30)
                return True

            def read(self, account, interactive=False):
                return None

            def delete(self, account, interactive=False):
                return True
        vault = team_token_store.TokenVault(Hanging(), "https://console.test", "default", timeout=0.1)
        account = self.account(vault=vault, record=True)
        self.addCleanup(release.set)
        self.addCleanup(team_token_store.STALLED.update, reason="")   # Process-wide: the next test's store works.
        with mock.patch.object(team_signins, "FENCE_CAP", 0.2):
            with account._process_lock():
                with self.assertRaises(KeyStoreError):
                    vault.write("a-token")
            entry = account._record.entry()
        self.assertEqual([value["slot"] for value in entry["indoubt"].values()], ["refresh"])
        self.assertTrue(team_token_store.STALLED["reason"], "the store is used no more this session")
        release.set()
        wait_for(lambda: not vault.settle())


if __name__ == "__main__":
    unittest.main()
