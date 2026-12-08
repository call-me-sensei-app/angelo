# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A stored token, or the access item issued with it, is erased as an older rotation's only once the console consumed it.

Contract: doc/angelo/ai_providers.rst, "A rotated token the store refuses" (review r1 of the team credential work,
MUST 5). The mark set before a token is presented guards against presenting it twice; it stays on a live token when
the console never used it and the record can't say so (a failed ``unmark``: that window keeps the token and waits for
nobody). A newer sign-in whose save then failed deleted that live stored token, and the access item issued with it,
because they were marked. Erasure now needs ``used``: the console answered a refresh of that token with a new one.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent.team_access_share import fingerprint  # noqa: E402
from angelo_agent.team_errors import NotSent, TeamError  # noqa: E402
from angelo_agent.team_http import http_transport  # noqa: E402
from angelo_agent.team_refresh_marks import RecordError  # noqa: E402
from fake_team_console import FakeVault  # noqa: E402
from test_native_team_account import AccountCase, wait_for  # noqa: E402
import test_native_team_token_edges as edges  # noqa: E402  The module only: its tests aren't collected here twice.


def unsent_refreshes(method, url, headers=None, body=None, timeout=20, *args, **kwargs):
    if body and b"grant_type=refresh_token" in body:
        raise NotSent("connection refused")
    return http_transport(method, url, headers, body, timeout)


class ConfirmedUseTests(AccountCase):
    def window(self, store, access, **failing):
        vault = edges.Window(store)
        for name, value in failing.items():
            setattr(vault, name, value)
        account = self.account(vault=vault, access_vault=access, record=True)
        return account, vault

    def test_a_live_token_kept_marked_is_never_deleted_by_another_windows_failed_save(self):
        store, access = FakeVault(), FakeVault()
        older, _ = self.window(store, access)
        self.sign_in(older)
        wait_for(lambda: store.token is not None and not older._pending_gen and access.token is not None)
        live, item = store.token, access.token
        # The older window presents its token; the request never leaves, and the record can't take the mark off.
        older._transport = unsent_refreshes

        def unmark_fails(token):
            raise RecordError("io", "OSError")
        older._record.unmark = unmark_fails
        with self.assertRaises(TeamError):
            older.access_token(stale=older._access)
        self.assertEqual(older._kept_marked, live, "the live token is kept, marked")
        # A newer sign-in in another window: recorded, its saves fail, its deletes work; it renews.
        newer, newer_vault = self.window(store, access, failing=True, kind="approval", deletes=True)
        self.sign_in(newer)
        self.assertTrue(newer._unsaved)
        newer.access_token(stale=newer._access)
        self.assertEqual(store.token, live, "the older window's live stored token was deleted as used")
        self.assertEqual(access.token, item, "the access item issued with it was erased")
        self.assertEqual(json.loads(access.token)["fp"], fingerprint(live))

    def test_held_out_a_consumed_predecessor_and_its_access_item_still_go(self):
        store, access = FakeVault(), FakeVault()
        window, vault = self.window(store, access)
        self.sign_in(window)
        wait_for(lambda: store.token is not None and not window._pending_gen and access.token is not None)
        vault.failing, vault.kind, vault.deletes = True, "approval", True
        window.access_token(stale=window._access)   # Presented and rotated by the console; the save fails.
        self.assertTrue(window._unsaved)
        self.assertIsNone(store.token, "the consumed stored token stayed for an older build to present")
        self.assertIsNone(access.token, "the consumed token's access item stayed")


if __name__ == "__main__":
    unittest.main()
