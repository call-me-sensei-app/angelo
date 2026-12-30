# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The notify-only update check: when to look, what the feed says, what the person is told.

Contract: doc/angelo/updates_and_reports.rst. The app **never downloads or
installs anything**; the most it does is open the download link in the
person's browser when they click it.

Schedule: once shortly after launch (not when one succeeded within the last
hour, nor when the last try was under 5 minutes ago) and about every 24 hours
while Angelo stays open (plus or minus 10 percent, so installs don't all call
at once). A failed try is retried after 1, 2, 4, 8 and then 24 hours. A
manual check ("Check for Updates…") always runs. The request is one GET of a
small JSON file; it carries a User-Agent with the product version, OS family
and CPU (``app_http.user_agent``), the ETag from the last answer, and nothing
else: no identifier, no account, no scene data. Like any web request it shows
the server the computer's address; angelo.studio counts these requests without
logging the address (doc/angelo/updates_and_reports.rst, "What the server keeps").

Where: ``https://angelo.studio/updates/v1/stable.json``, or the machine policy's
``UpdateFeedURL`` (an organization's https mirror of the same signed file), or
``ANGELO_UPDATE_FEED_URL`` for development and tests. The signature is required
whichever address served the file. An unusable ``UpdateFeedURL`` stops the
check instead of falling back to the public address.

Switches, strongest first: the machine policy ``DisableUpdateCheck`` (no
request at all, not even a manual one), an explicit ``--offline-mode``, and the
person's own "Check for updates automatically" (manual checks still work).

Pure logic over injected functions (clock, fetch, keys) so every branch is
host-tested; ``update_ui`` supplies the worker thread and the drawing. No bpy.
"""

import random
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from urllib.parse import urlsplit

from . import app_http, app_version, managed_policy, product_env, update_feed, update_state
from .app_http import NetworkError

FEED_URL = "https://angelo.studio/updates/v1/stable.json"
FEED_VARIABLE = "UPDATE_FEED_URL"   # ANGELO_UPDATE_FEED_URL: development and tests; the signature is still required.
DAY = 24 * 3600
LAUNCH_AFTER_SUCCESS = 3600
LAUNCH_AFTER_ATTEMPT = 300
RETRY_AFTER_FAILURE = (3600, 7200, 14400, 28800, DAY)
SNOOZE = 3 * DAY
SNOOZE_CRITICAL = DAY
_LOCK = threading.Lock()   # Load-change-save of the state file: the worker and the main thread both write it.

# Outcomes (``Result.kind``).
UPDATE, CURRENT, DISABLED, OFFLINE, UNAVAILABLE, FAILED = "update", "current", "disabled", "offline", "unavailable", "failed"


@dataclass(frozen=True)
class Result:
    kind: str
    offer: object = None    # update_feed.Offer for UPDATE
    detail: str = ""        # Stable code for logs and tests, never shown as is.
    skipped: bool = False   # UPDATE the person chose to skip: no notice, no status-bar item.
    snoozed: bool = False   # UPDATE the person chose "Later" for: no notice yet, the status-bar item stays.
    declined: object = None  # The newer line (Offer) the person stays off: not in the notice, kept in Preferences.
    untrusted_origin: str = ""   # The feed's origin when its certificate was not verified: the notice says so.


def feed_url(policy, environ=None):
    """The feed to read: the machine policy's mirror, else the development override, else Angelo's own."""
    if policy.update_feed_url:
        return policy.update_feed_url
    return product_env.get(FEED_VARIABLE, environ) or FEED_URL


def disabled_reason(policy, state, manual, explicit_offline=False):
    """Why a check must not run now, or "": ``policy``, ``offline_mode`` or ``automatic_off``."""
    if policy.disable_update_check or policy.update_feed_url == managed_policy.INVALID:
        return "policy"
    if explicit_offline:
        return "offline_mode"
    if not manual and not state.automatic:
        return "automatic_off"
    return ""


def due(state, now, launch=False, rng=random.random):
    """True when an automatic check should run now."""
    if not state.last_attempt:
        return True
    if launch:
        recent_success = state.last_success and now - state.last_success < LAUNCH_AFTER_SUCCESS
        return not recent_success and now - state.last_attempt >= LAUNCH_AFTER_ATTEMPT
    return now >= next_due(state, rng)


def next_due(state, rng=random.random):
    """Epoch time of the next automatic check (a day after a success, else the failure backoff)."""
    if state.failures:
        return state.last_attempt + RETRY_AFTER_FAILURE[min(state.failures, len(RETRY_AFTER_FAILURE)) - 1]
    return state.last_success + DAY * (0.9 + 0.2 * rng())


def _stayed(state, choice):
    """The person chose to stay off this newer line or a newer one, and nothing has changed that: turning the feed's
    recommendation on asks once more."""
    stayed = update_feed.line_key(state.skipped_line)
    line = update_feed.line_key(update_feed.line_of(choice.release.version))
    return (bool(stayed and line and line <= stayed) and not choice.critical
            and (state.skipped_recommended or not choice.release.recommended))


def _reached(current, line):
    """The running version is on ``line`` or past it."""
    running, wanted = app_version.parse(current), app_version.parse(line + ".0")
    return running is None or wanted is None or running[:2] >= wanted[:2]


def cached_feed(state, keys, now_utc=None):
    """The last good feed, verified again now against the rollback floor; None when none or it no longer verifies."""
    if not state.envelope:
        return None
    try:
        return update_feed.open_feed(state.envelope.encode("utf-8"), keys, now_utc, last_sequence=state.last_sequence)
    except update_feed.FeedError:
        return None


def _decision(state):
    return (state.decision_revision, state.skipped_version, state.skipped_line, state.skipped_recommended,
            state.accepted_line, state.snoozed_version, state.snoozed_until)


class Checker:
    """One check against the feed. Create per use; all state lives in ``update_state``."""

    def __init__(self, directory, *, fetch=app_http.request, clock=time.time, keys=None, current=None, platform=None,
                 policy=None, explicit_offline=False, environ=None):
        self.directory, self.fetch, self.clock = directory, fetch, clock
        self.keys = update_feed.load_keys() if keys is None else keys
        self.current = current or app_version.current()
        self.platform = update_feed.platform_key() if platform is None else platform
        self.policy = policy or managed_policy.current()
        self.explicit_offline, self.environ = explicit_offline, environ
        self._initial_state = None
        self._last_saved_revision = -1

    def state(self):
        return update_state.load(self.directory)

    def strict_state(self):
        return update_state.load_strict(self.directory)

    def _change(self, *, decision=False, expected_revision=None, **fields):
        """Apply field changes to the freshly loaded state under the lock (never overwrites a newer choice)."""
        self._last_saved_revision = -1
        try:
            with _LOCK, update_state.state_lock(self.directory):
                state = self.strict_state()
                if expected_revision is not None and state.decision_revision != expected_revision:
                    return False
                for name, value in fields.items():
                    setattr(state, name, value)
                if decision:
                    state.decision_revision += 1
                if not update_state.save(self.directory, state):
                    return False
                self._last_saved_revision = state.decision_revision
                return True
        except (update_state.LockBusyError, update_state.StateReadError, PermissionError):
            return False

    def _result(self, feed, state, manual, now):
        offer = update_feed.offer_for(feed, self.current, self.platform, state.accepted_line)
        if offer is None:
            return Result(CURRENT)
        if manual:
            return Result(UPDATE, offer)
        declined = offer.newer_line
        if declined is None or not _stayed(state, declined):
            declined = None
        else:
            rest = update_feed.offer_for(feed, self.current, self.platform, state.accepted_line, state.skipped_line)
            if rest is None:
                return Result(UPDATE, offer, skipped=True, snoozed=state.snoozed(offer.release.version, now),
                              declined=declined)
            offer = rest
        version = offer.release.version
        skipped = not offer.choice and state.skipped(version, offer.critical)
        if skipped and offer.later is not None:   # A skip never hides the newer line beside it.
            offer, skipped = replace(offer, own_skipped=True), False
        return Result(UPDATE, offer, skipped=skipped, snoozed=state.snoozed(version, now), declined=declined)

    def pending(self):
        """The stored offer without any network (the status bar after a restart): a ``Result``."""
        try:
            state = self.strict_state()
        except update_state.StateReadError:
            return Result(CURRENT)
        if disabled_reason(self.policy, state, True):
            return Result(DISABLED, detail="policy")
        feed = cached_feed(state, self.keys)
        return self._result(feed, state, False, self.clock()) if feed else Result(CURRENT)

    def check(self, manual=False, *, initial_state=None):
        """Fetch, verify and decide. Blocking; call it from a worker thread. Never raises."""
        baseline = initial_state if initial_state is not None else self._initial_state
        self._initial_state = None
        try:
            state = self.strict_state()
        except update_state.StateReadError:
            return Result(FAILED, detail="state_unreadable")
        reason = disabled_reason(self.policy, state, manual, self.explicit_offline)
        if reason:
            return Result(OFFLINE if reason == "offline_mode" else DISABLED, detail=reason)
        if not self.keys:
            return Result(UNAVAILABLE, detail="no_keys")
        before = _decision(baseline if baseline is not None else state)
        now = self.clock()
        result, changes, feed = self._fetch_and_decide(state, now, manual)
        failed = result.kind not in {UPDATE, CURRENT}
        try:
            with _LOCK, update_state.state_lock(self.directory):
                latest = self.strict_state()
                raced = _decision(latest) != before
                stale_feed = feed is not None and feed.sequence < latest.last_sequence
                if latest.accepted_line and _reached(self.current, latest.accepted_line):
                    changes["accepted_line"] = ""   # That yes is spent: going back later asks again.
                changes.update(last_attempt=now, failures=latest.failures + 1 if failed else 0)
                if stale_feed:
                    for key in ("envelope", "etag", "last_sequence", "last_success"):
                        changes.pop(key, None)
                elif manual and result.kind == UPDATE and not raced:
                    # A manual look starts over unless the person made a newer decision while it was in flight.
                    changes.update(skipped_version="", skipped_line="", skipped_recommended=False, snoozed_version="",
                                   snoozed_until=0.0)
                for name, value in changes.items():
                    setattr(latest, name, value)
                update_state.save(self.directory, latest)
                if stale_feed:
                    fresh = cached_feed(latest, self.keys)
                    result = self._result(fresh, latest, False, now) if fresh is not None else Result(FAILED, detail="rollback")
                elif feed is not None and raced:
                    result = self._result(feed, latest, False, now)
        except (update_state.LockBusyError, update_state.StateReadError, PermissionError):
            return Result(FAILED, detail="busy")
        return result

    def _fetch_and_decide(self, state, now, manual):
        """``(Result, state fields to store, verified Feed or None)``."""
        headers = {"Accept": "application/json"}
        if state.etag and state.envelope:
            headers["If-None-Match"] = state.etag
        try:
            response = self.fetch("GET", feed_url(self.policy, self.environ), headers=headers)
        except NetworkError as error:
            kind = OFFLINE if error.kind in {app_http.OFFLINE, app_http.TIMEOUT} else FAILED
            feed = urlsplit(feed_url(self.policy, self.environ))
            return Result(kind, detail=error.kind, untrusted_origin="%s://%s" % (feed.scheme, feed.netloc)
                          if getattr(error, "untrusted", False) else ""), {}, None
        if response.status == 304 and state.envelope:
            raw, etag = state.envelope.encode("utf-8"), state.etag
        elif response.status == 200:
            raw, etag = response.body, response.headers.get("etag", "")[:200]
        else:
            return Result(FAILED, detail="http_%d" % response.status), {}, None
        try:
            feed = update_feed.open_feed(raw, self.keys, datetime.fromtimestamp(now, timezone.utc), state.last_sequence)
        except update_feed.FeedError as error:
            return Result(FAILED, detail=error.code), {}, None
        stored = dict(last_success=now, last_sequence=max(state.last_sequence, feed.sequence), etag=etag,
                      envelope=raw.decode("utf-8", "replace"))
        return self._result(feed, state, manual, now), stored, feed

    def snooze(self, offer):
        """"Later": the notice returns in 3 days (a critical release, in 1)."""
        seconds = SNOOZE_CRITICAL if offer.critical else SNOOZE
        return self._change(decision=True, snoozed_version=offer.release.version, snoozed_until=self.clock() + seconds)

    def skip(self, offer):
        """"Skip this version", or "Stay on Angelo 1.0" for a newer line: that line's later releases stay quiet too.
        A critical release can't be skipped: it is snoozed for a day instead."""
        if offer.critical:
            return self.snooze(offer)
        if offer.choice:
            self._last_saved_revision = -1
            line = update_feed.line_of(offer.release.version)
            try:
                with _LOCK, update_state.state_lock(self.directory):
                    state = self.strict_state()
                    lk, sk = update_feed.line_key(line), update_feed.line_key(state.skipped_line)
                    if lk and (not sk or lk > sk):
                        state.skipped_line, state.skipped_recommended = line, offer.release.recommended
                    else:
                        state.skipped_recommended = state.skipped_recommended or offer.release.recommended
                    state.accepted_line = ""
                    state.decision_revision += 1
                    if not update_state.save(self.directory, state):
                        return False
                    self._last_saved_revision = state.decision_revision
                    return True
            except (update_state.LockBusyError, update_state.StateReadError, PermissionError):
                return False
        return self._change(decision=True, skipped_version=offer.release.version)

    def accept(self, offer, *, expected_revision=None):
        """The person chose to move to a newer line: from here on Angelo prepares its updates like any other."""
        return self._change(decision=True, expected_revision=expected_revision,
                            accepted_line=update_feed.line_of(offer.release.version), skipped_line="",
                            skipped_recommended=False, snoozed_version="", snoozed_until=0.0)

    def tell_line(self, news):
        return self._change(told_line=news)

    def set_automatic(self, enabled):
        return self._change(automatic=bool(enabled))

    def last_seen(self):
        """The version whose What's New was last handled ("" before the first launch)."""
        return self.state().last_seen_version

    def mark_seen(self, version):
        return self._change(last_seen_version=version)

    def crash_report_url(self):
        """The crash-report endpoint the signed feed announced; "" when none or when the check is disabled by policy."""
        if disabled_reason(self.policy, self.state(), True):
            return ""
        feed = cached_feed(self.state(), self.keys)
        return feed.crash_reports_url if feed else ""
