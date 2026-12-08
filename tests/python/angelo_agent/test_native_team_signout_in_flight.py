# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Signing out while a refresh is in flight (review r1 of the team credential work, MUST 4).

Contract: doc/angelo/ai_providers.rst, "Team account and team connections". A token is taken out of the window while
it is presented, so Sign Out had none to revoke; when the refresh then came back unused (refused unprocessed, or never
sent) the token was dropped unrevoked and the grant stayed live on the console. And a sign-in signed out between
adopting a rotated token and storing it wrote that token to the store, over another sign-in's.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from host_waits import CAP_S  # noqa: E402  A completion wait's cap: only a hang reaches it.

import sys
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent.team_errors import NotSent  # noqa: E402
from angelo_agent.team_http import http_transport  # noqa: E402
from angelo_agent.team_refresh_marks import RecordError  # noqa: E402
from fake_team_console import FakeVault  # noqa: E402
from test_native_team_account import AccountCase, wait_for  # noqa: E402
import test_native_team_token_edges as edges  # noqa: E402  The module only: its tests aren't collected here twice.


class InFlightSignOutTests(AccountCase):
    def test_a_token_presented_when_the_person_signs_out_is_revoked_when_it_comes_back_unsent(self):
        account = self.account()
        self.sign_in(account)
        token = account._refresh_token
        presented, gate = threading.Event(), threading.Event()
        self.addCleanup(gate.set)

        def held_then_unsent(method, url, headers=None, body=None, timeout=20, *args, **kwargs):
            if body and b"grant_type=refresh_token" in body:
                presented.set()
                gate.wait(CAP_S)
                raise NotSent("connection refused")
            return http_transport(method, url, headers, body, timeout)
        account._transport = held_then_unsent
        refresh = threading.Thread(target=lambda: self.assertRaises(Exception, account.access_token,
                                                                    stale=account._access))
        refresh.start()
        self.assertTrue(presented.wait(CAP_S))
        account.sign_out()   # Nothing to revoke now: the token is out being presented (its cleanup waits for the lock).
        gate.set()
        refresh.join(CAP_S)
        account._transport = http_transport
        wait_for(lambda: not account._pending)
        with self.console.lock:
            grant = self.console.refresh[token]["grant"]
        wait_for(lambda: grant in self.console.revoked)
        self.assertEqual(account.view().status, "signed_out")

    def test_held_out_a_token_back_unsent_while_still_signed_in_is_kept_not_revoked(self):
        account = self.account()
        self.sign_in(account)
        token = account._refresh_token

        def unsent(method, url, headers=None, body=None, timeout=20, *args, **kwargs):
            if body and b"grant_type=refresh_token" in body:
                raise NotSent("connection refused")
            return http_transport(method, url, headers, body, timeout)
        account._transport = unsent
        with self.assertRaises(Exception):
            account.access_token(stale=account._access)
        wait_for(lambda: not account._pending)
        self.assertEqual(account._refresh_token, token)
        with self.console.lock:
            self.assertNotIn(self.console.refresh[token]["grant"], self.console.revoked)

    def test_a_sign_in_signed_out_before_its_rotated_token_is_stored_never_writes_it(self):
        store = FakeVault()
        older = self.account(vault=edges.Window(store), record=True)
        self.sign_in(older)
        wait_for(lambda: store.token is not None and not older._pending_gen)
        written = []
        newer_vault = edges.Window(store)
        write = newer_vault.write
        newer_vault.write = lambda token: (written.append(token), write(token))[1]
        newer = self.account(vault=newer_vault, record=True)

        def no_record(*args, **kwargs):   # Its generation can't be recorded: it stays a pending new sign-in.
            raise RecordError("io", "OSError")
        newer._record.bump = no_record
        self.sign_in(newer)
        self.assertTrue(newer._pending_gen)
        accept, rotated = newer._accept, []

        def accept_then_sign_out(tokens, epoch, **kwargs):
            current = accept(tokens, epoch, **kwargs)
            if current and not rotated:
                rotated.append(tokens["refresh"])
                newer.sign_out()   # Between adopting the rotated token and storing it.
            return current
        newer._accept = accept_then_sign_out
        try:
            newer.access_token(stale=newer._access)
        except Exception:  # noqa: BLE001 - signed out meanwhile
            pass
        self.assertTrue(rotated, "the sign-in's token wasn't rotated")
        self.assertNotIn(rotated[0], written, "a signed-out sign-in's rotated token was written to the store")


if __name__ == "__main__":
    unittest.main()
