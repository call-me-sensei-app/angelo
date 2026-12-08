# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Fab panel's problems and waits, as Angelo's notice (``ui_kit_status.notice``).

Each one is a notice with a specific title, one sentence, and the one action that moves the person on. Before 2.2.0
each was a small plain line under a generic "Fab needs attention", with "Type what you need, then press Enter." still
below it, and its button sat in the search row (UI/UX audit FB-2..FB-4). The buttons keep their actions and values,
and their hits join the overlay's own (the consent regions of ``grant_guard.canvas_regions``). Draw-only: no browser
or file work.
"""
from . import fab_ui, library_overlay_draw as look, ui_kit_status
from .ui_text import iface_, n_

# Reason -> (notice kind, title). A reason not listed here is a problem: the error kind, the generic title.
NOTICES = {
    'BROWSER_REQUIRED': ('warn', n_('Fab needs Google Chrome')),
    'SIGN_IN_REQUIRED': ('info', n_('Finish signing in to Fab')),
    'ACCOUNT_UNVERIFIED': ('info', n_("You're not signed in to Fab yet")),
    'CANCELLED': ('info', n_('Fab stopped')),
    'SIGN_IN_WINDOW_CLOSED': ('info', n_('The Fab sign-in window closed')),
    'SIGN_IN_UNFINISHED': ('info', n_("Your Fab sign-in wasn't finished")),
    'SIGN_IN_FIRST': ('info', n_('Search to sign in to Fab')),
    'CLEANUP_REQUIRED': ('error', n_('Fab could not finish disconnecting')),
    'CONNECT_CLICK_REQUIRED': ('info', n_('Connect Fab to search')),
}
GENERIC = n_('Fab needs attention')


def code(view, state):
    """The reason the panel shows as a notice, or None. Waiting for the person to sign in is one (no spinner)."""
    reason = fab_ui.shown_reason(view)
    if reason in ('ACQUISITION_REQUIRED', 'PURCHASE_REQUIRED') and state.get('fab_detail'):
        return None   # The details footer's own action and its note say it; no second message above (r9 #8).
    if reason is None and (view or {}).get('status') == 'sign_in_required':
        return 'SIGN_IN_REQUIRED'
    return reason


def actions(view, reason):
    """The one action for ``reason``, as ``ui_kit_status.notice`` actions: ``[(action, value, label, style)]``."""
    view = view or {}
    expected = fab_ui.epoch(view)
    if reason == 'BROWSER_REQUIRED':
        # Copy: the download address on the clipboard, for a machine where opening a link does nothing (no default
        # browser: wm.url_open reports success either way). Review SHOULD.
        return [('fab_get_browser', 'chrome', iface_('Get Google Chrome'), 'primary'),
                ('fab_copy_browser_link', 'chrome', iface_('Copy'), 'secondary')]
    if (reason == 'SIGN_IN_REQUIRED' and view.get('status') == 'sign_in_required' and view.get('can_connect') is True
            and expected is not None):
        return [('fab_connect', fab_ui.connection_request('fab_connect', expected),
                 iface_(fab_ui.connect_label(view)), 'primary')]
    if reason == 'ACCOUNT_UNVERIFIED' and fab_ui.expired(view) and expected is not None:
        return [('fab_signin', expected, iface_('Sign in to Fab'), 'primary')]
    if reason and reason != 'SIGN_IN_FIRST' and expected is not None and fab_ui._retry_view(view):
        # A recoverable failed open (a timeout, the browser closing first) and Enter's click request: one ticketed
        # click retries, as Preferences' Connect does (review SHOULD: the notice had no action).
        label = {'CONNECT_CLICK_REQUIRED': n_('Connect Fab'),
                 'SIGN_IN_WINDOW_CLOSED': n_('Sign in to Fab'),
                 'SIGN_IN_UNFINISHED': n_('Sign in to Fab')}.get(reason, n_('Try Again'))
        return [('fab_connect', fab_ui.connection_request('fab_connect', expected), iface_(label), 'primary')]
    return []


def draw(paint, state, rects, view):
    """Draw the notice at the top of the results space; returns the rects with that space reduced by its height."""
    reason = code(view, state)
    if not reason:
        return rects
    x, y, w, h = rects['grid']
    kind, title = NOTICES.get(reason, ('error', GENERIC))
    ui = {'hover': state.get('hover'), 'pressed': state.get('pressed'), 'focus': state.get('fab_focus')}
    height, hits = ui_kit_status.notice(paint.canvas, x, y + h, w, paint.s, ui, True, kind=kind, title=iface_(title),
                                        body=fab_ui.reason(reason), actions=actions(view, reason))
    for rect, action, value in hits:
        look.hit(state, rect, action, value)
    reserve = min(h, height + 12 * paint.s)
    adjusted = dict(rects)
    adjusted['grid'] = (x, y, w, max(0.0, h - reserve))
    return adjusted
