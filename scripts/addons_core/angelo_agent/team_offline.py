# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the Angelo team section says while the team is offline (AI Providers' Preferences page and its own page):
how often Angelo retries, and what happens to personal connections meanwhile, by the one eligibility rule
(``connection_access.personal_allowed``). 2.2.0 final audit: "Personal connections keep working." was said while a
required team sign-in (offline is not signed in) hid and refused them.

Split from ``team_account_ui`` (its 500-line limit), which imports ``offline_retry``."""

from .display_text import Text
from .ui_text import n_

OFFLINE_RETRY = n_("Retrying every minute. Personal connections keep working.")
OFFLINE_WAIT = n_("Retrying every minute. New personal use needs a successful team sign-in "
                  "(offline can also mean another Angelo window holds an unsaved sign-in).")


def offline_retry(policy):
    """The offline team's second line (a ``Text``), or None: personal connections keep working; they wait, under a
    required team sign-in; or nothing when ``policy`` turns them off (that has its own line, ``off_reason``)."""
    from . import connection_access
    if connection_access.personal_allowed():
        return Text(OFFLINE_RETRY)
    # Off only until the required sign-in (the organization's policy not known yet: managed_policy.until_signed_in)
    # is waiting, not off.
    waiting = "allow_personal_connections" in getattr(policy, "awaiting_sign_in", ())
    return Text(OFFLINE_WAIT) if policy.allow_personal_connections or waiting else None
