# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One lock order for the team account: the refresh lock, then the team lock, never the other way round.

Contract: doc/angelo/ai_providers.rst, "Grant keys" (review r1 of the team credential ownership work, MUST 9; review r1
of this fix). Grant-key issuance took the team lock and then, with an expired or refused access token, the refresh
lock (through ``_authorized``'s refresh), while a refresh on another thread (a library or Media Studio request) held
the refresh lock and waited for the team lock: both waited until the team lock's wait ran out (60 s in Angelo; the
refresh then failed with LOCKED), and a 401 under the lock waited on the process's own lock. Now the issuer checks
the shared key first, uses the token as it is under the lock (``BearerStale`` otherwise), renews after releasing the
lock, and checks and issues again: a 401 gets one renewal, a local expiry miss doesn't use it up, and an account that
changed meanwhile abandons the issue.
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
from angelo_agent import team_errors  # noqa: E402
from angelo_agent.team_http import http_transport  # noqa: E402
from test_native_team_account import AccountCase  # noqa: E402

# R3 had no such signal: the tests still reach their assertions there (the red control), never fail on the import.
BearerStale = getattr(team_errors, "BearerStale", RuntimeError)
REFUSED = b'{"error": {"code": "UNAUTHENTICATED", "message": "expired"}}'


class LockOrderTests(AccountCase):
    def expire_access(self, account):
        with account._lock:
            left = account._access_expiry - self.clock.monotonic()
        self.clock.advance(left + 1)

    def recording(self, account, refusals=0):
        """``account``'s grant-key POSTs, recorded by bearer; the first ``refusals`` are answered 401."""
        posts = []

        def transport(method, url, headers=None, body=None, timeout=20):
            if url.endswith("/api/oauth/grant-key"):
                posts.append(headers["Authorization"])
                if len(posts) <= refusals:
                    return 401, {}, REFUSED
            return http_transport(method, url, headers, body, timeout)
        account._transport = transport
        return posts

    def test_a_grant_key_issue_and_a_refresh_on_another_thread_never_wait_for_each_other(self):
        account = self.account(lock_timeout=5)
        self.sign_in(account)
        inside, release, contending = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)
        adopt, lock = account._grants.read_shared, account._process_lock
        refresher_thread = []

        def adopt_once_the_refresh_waits(owner, sid, now=None):   # The issuer holds the team lock here.
            if not inside.is_set():
                inside.set()
                release.wait(CAP_S)
            return adopt(owner, sid, now)

        def watched_lock(*args, **kwargs):
            if refresher_thread and threading.current_thread() is refresher_thread[0]:
                contending.set()   # The refresh holds the refresh lock and now waits for the team lock.
            return lock(*args, **kwargs)
        account._grants.read_shared, account._process_lock = adopt_once_the_refresh_waits, watched_lock
        errors = {}

        def run(name, call):
            try:
                call()
            except Exception as error:  # noqa: BLE001 - reported by the assertion below
                errors[name] = error
        issuer = threading.Thread(target=run, args=("issuer", account._task_grant_key))
        issuer.start()
        self.assertTrue(inside.wait(CAP_S), "the issuer never took the team lock")
        self.expire_access(account)   # Now the issuer's token and the refresher's need renewing.
        refresher = threading.Thread(target=run, args=("refresher", account.access_token))
        refresher_thread.append(refresher)
        refresher.start()
        self.assertTrue(contending.wait(CAP_S), "the refresh never reached the team lock")
        release.set()
        issuer.join(CAP_S)
        refresher.join(CAP_S)
        self.assertFalse(issuer.is_alive() or refresher.is_alive(), "still waiting for each other")
        self.assertEqual(errors, {}, "a refresh or the issue failed (LOCKED: they waited for each other)")
        self.assertTrue(account.grant_key(), "no key was issued")

    def test_a_key_refused_with_401_under_the_lock_is_renewed_outside_it_and_issued(self):
        account = self.account(lock_timeout=5)
        self.sign_in(account)
        before = len(self.console.refresh_requests())
        posts = self.recording(account, refusals=1)
        account._task_grant_key()
        self.assertEqual(len(posts), 2, "one refused POST, one retry")
        self.assertNotEqual(posts[0], posts[1], "the retry reused the refused bearer")
        self.assertEqual(len(self.console.refresh_requests()) - before, 1, "one renewal between them")
        self.assertTrue(account.grant_key(), "the issue wasn't retried with a renewed token")
        self.assertEqual(account.view().status, "signed_in")

    def test_refused_again_after_the_renewal_the_sign_in_ends_as_for_any_request(self):
        account = self.account(lock_timeout=5)
        self.sign_in(account)
        before = len(self.console.refresh_requests())
        posts = self.recording(account, refusals=2)
        account._task_grant_key()
        self.assertEqual(len(posts), 2, "the first 401 ended the sign-in without its renewal")
        self.assertNotEqual(posts[0], posts[1])
        self.assertEqual(len(self.console.refresh_requests()) - before, 1)
        self.assertEqual(account.view().status, "signed_out")
        self.assertFalse(account.grant_key())

    def test_a_local_expiry_miss_does_not_use_up_the_401_retry(self):
        account = self.account(lock_timeout=5)
        self.sign_in(account)
        posts = self.recording(account, refusals=1)
        real, misses = account._bearer_now, []

        def misses_once(owner=None, context=None):
            if not misses:
                misses.append(True)
                raise BearerStale()   # Expired between the renewal and the lock: no POST was made.
            return real(owner, context)
        account._bearer_now = misses_once
        account._task_grant_key()
        self.assertEqual(len(posts), 2, "a local miss consumed the 401's retry")
        self.assertTrue(account.grant_key())
        self.assertEqual(account.view().status, "signed_in")

    def test_an_account_that_changed_during_the_renewal_abandons_the_issue(self):
        account = self.account(lock_timeout=5)
        self.sign_in(account)
        posts = self.recording(account, refusals=1)
        renew = account.access_token

        def renew_as_another_account(stale="", owner=None, context=None):
            with account._lock:   # The renewal adopted another account's sign-in (another window's).
                account._update(org_id="org_other", user_id="user_other")
            return renew(stale=stale, owner=owner, context=context)
        account.access_token = renew_as_another_account
        account._task_grant_key()
        self.assertEqual(len(posts), 1, "a key was asked for with another account's bearer")
        self.assertEqual(account._grants.secret(), "", "a key was kept for the account it didn't start for")


if __name__ == "__main__":
    unittest.main()
