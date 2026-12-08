# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The first failure stays the cause when the cleanup after it is unproved.

Opening Fab's browser cleans up after any failure. When that cleanup cannot be proved (a drain that cannot prove
ownership, a profile that cannot be released), the person and the diagnostics still need the failure that started
it: the cleanup's refusal used to replace it (published 2.1.0 on macOS 26: a start TIMEOUT surfaced only as
DRAIN_UNPROVED). The kept error carries the first code, the cleanup's code and reason, and the owner that still
holds the browser or profile, so the host retains it and cleans up later exactly as it did for the cleanup refusal.
"""
from .fab_browser_process import BrowserUnavailable


def kept_cause(first, cleanup, owner, *, code=None, fallback='CONNECTION_FAILED'):
    """``code`` overrides (a start refusal decided before the failure); ``fallback`` names a first failure that is
    not a closed ``BrowserUnavailable``."""
    if code is None:
        code = first.code if isinstance(first, BrowserUnavailable) else fallback
    cleanup_code = getattr(cleanup, 'code', None)
    cleanup_reason = getattr(cleanup, 'reason', None)
    reason = getattr(first, 'reason', None) if isinstance(first, BrowserUnavailable) else None
    if reason is None:
        reason = cleanup_reason   # Why the cleanup is unproved: the detail the refusal used to carry.
    kept = BrowserUnavailable(code, reason=reason)
    kept.cleanup_code = cleanup_code if type(cleanup_code) is str else 'CLEANUP_UNPROVED'
    kept.cleanup_reason = cleanup_reason
    kept.owner = owner
    for source in (cleanup, first):
        failure = getattr(source, 'operation_failure', None)
        if failure is not None:
            kept.operation_failure = failure
            break
    return kept
