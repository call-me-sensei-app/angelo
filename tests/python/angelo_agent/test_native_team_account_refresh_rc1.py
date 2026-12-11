# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Targeted regression tests for OP1-18 in team_account_refresh."""

import suite_isolation  # noqa: F401  First: no real provider logins.
from host_waits import CAP_S  # noqa: E402

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import managed_policy, team_lock, team_signins  # noqa: E402
from angelo_agent.key_store import KeyStoreError  # noqa: E402
from angelo_agent.managed_policy import Policy  # noqa: E402
from angelo_agent.team_account import END_SIGNED_OUT, TeamAccount  # noqa: E402
from angelo_agent.team_errors import SignInRequired  # noqa: E402
from angelo_agent.team_http import http_transport  # noqa: E402
from angelo_agent.team_refresh_marks import fingerprint  # noqa: E402
from fake_team_console import FakeConsole, FakeVault  # noqa: E402


class _Clock:
    def __init__(self):
        self.wall, self.mono = 1_800_000_000.0, 1000.0

    def time(self):
        return self.wall

    def monotonic(self):
        return self.mono


class _RefusingAfterReadVault(FakeVault):
    """Starts working so sign-in succeeds, then fails reads so ``shares`` flips to False."""

    def __init__(self):
        super().__init__()
        self.refuse = False

    def read(self):
        if self.refuse:
            raise KeyStoreError("denied", "vault access denied")
        return super().read()


class TeamAccountRefreshOP118Tests(unittest.TestCase):
    def setUp(self):
        self.console = FakeConsole()
        self.addCleanup(self.console.close)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.clock = _Clock()
        self.vault = FakeVault()
        self.policy = Policy()
        managed_policy.reset(Policy())
        self.addCleanup(managed_policy.reset)

    def _stop(self, acc):
        acc.close()
        self.assertTrue(acc.join(CAP_S))

    def _make_account(self, vault=None):
        acc = TeamAccount(
            self.console.url,
            vault=self.vault if vault is None else vault,
            transport=http_transport,
            process_lock=team_lock.factory(self.folder.name, 5),
            clock=self.clock.time,
            monotonic=self.clock.monotonic,
            policy=lambda: self.policy,
            record_directory=self.folder.name,
        )
        self.addCleanup(self._stop, acc)
        return acc

    def _seed_signed_in_account(self, vault=None):
        acc = self._make_account(vault=vault)
        sid = "sid-op1-18-test"
        tok = "rt-op1-18-initial"
        fp = fingerprint(tok)
        self.vault.write(tok)
        if vault is not None and vault is not self.vault:
            vault.write(tok)

        def _seed(entry):
            team_signins.create(entry, entry.get("gen", ""), self.clock.wall, sid=sid)
            team_signins.add(entry, sid, fp, self.clock.wall)
            return None, True

        acc._record.transact(_seed)
        with acc._lock:
            acc._refresh_token = tok
            acc._kept_marked = tok
            acc._sid = ""  # Unadopted sign-in id (first refresh after startup)
            acc._kept_sid = ""
            acc._shared_sign_in = True
            acc._access = "old-access"
        return acc, sid, tok

    def test_op1_18_choose_drops_kept_marked_token_when_sid_empty_and_peer_signed_out(self):
        acc, sid, tok = self._seed_signed_in_account()
        # Peer records Sign Out for sid in team-ended/.
        team_signins.write_ended(self.folder.name, self.console.url, "signout-peer-1",
                                 self.clock.wall + 1.0, sign_out=True, sid=sid)

        with self.assertRaises(SignInRequired) as caught:
            acc._choose(acc._epoch)
        self.assertEqual(caught.exception.ended, END_SIGNED_OUT)
        self.assertEqual(acc._refresh_token, "", "OP1-18: mine must be dropped when ledger_ended is True")
        self.assertEqual(acc._kept_marked, "")

    def test_op1_18_choose_drops_mine_when_vault_refusal_flips_shares_false_after_peer_signout(self):
        vault = _RefusingAfterReadVault()
        acc, sid, tok = self._seed_signed_in_account(vault=vault)
        # Peer records Sign Out for sid, and vault refuses reads so shares becomes False mid-_choose.
        team_signins.write_ended(self.folder.name, self.console.url, "signout-peer-2",
                                 self.clock.wall + 1.0, sign_out=True, sid=sid)
        vault.refuse = True

        with self.assertRaises(SignInRequired) as caught:
            acc._choose(acc._epoch)
        self.assertEqual(caught.exception.ended, END_SIGNED_OUT)
        self.assertEqual(acc._refresh_token, "",
                         "OP1-18: mine must be dropped even when shares flips False on vault refusal")
        self.assertEqual(acc._kept_marked, "")

    def test_op1_18_refresh_locked_refuses_borrowed_access_token_if_sid_ended_now(self):
        acc, sid, tok = self._seed_signed_in_account()
        with acc._lock:
            acc._sid = sid

        borrowed_payload = {"access": "borrowed-fresh-access", "expires_in": 3600}
        accept_calls = []

        def spy_accept(*args, **kwargs):
            accept_calls.append((args, kwargs))
            return True

        # Peer signs out right between _choose returning (tok, sid) and borrowed-token adoption.
        def choose_then_peer_signout(_epoch):
            team_signins.write_ended(self.folder.name, self.console.url, "signout-peer-3",
                                     self.clock.wall + 2.0, sign_out=True, sid=sid)
            return tok, sid

        with patch.object(acc, "_choose", side_effect=choose_then_peer_signout), \
                patch.object(acc._shared, "read", return_value=borrowed_payload), \
                patch.object(acc, "_accept", side_effect=spy_accept), \
                patch.object(acc, "_present", side_effect=AssertionError("must not present after sign-out")):
            with self.assertRaises(SignInRequired) as caught:
                acc._refresh_locked(acc._epoch)

        self.assertEqual(caught.exception.ended, END_SIGNED_OUT)
        self.assertEqual(accept_calls, [], "OP1-18: must NOT adopt borrowed access token after sid ended")


if __name__ == "__main__":
    unittest.main()
