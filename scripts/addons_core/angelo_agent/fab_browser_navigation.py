# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fab's page navigations, through one helper that rides out Chrome's own transient restarts of a navigation.

Chrome answers a navigation with ``net::ERR_CERT_VERIFIER_CHANGED`` when it reconfigures its certificate verifier (its
root store loads or updates just after a profile starts), and ``net::ERR_NETWORK_CHANGED`` when the network changes
under it; the next navigation succeeds. Seen as the first search after the manual sign-in hand-off failing with
NAVIGATION_FAILED (1 in 6 hand-offs on Ubuntu 24.04, Chrome 158, 2026-11-26), on any system. Only those two errors
are retried, at most twice, within the caller's one deadline and never past its stop; every other error is returned
as is.
"""
import time

TRANSIENT = frozenset({'net::ERR_CERT_VERIFIER_CHANGED', 'net::ERR_NETWORK_CHANGED'})
ATTEMPTS = 3
DEFAULT_SECONDS = 15   # BrowserProcess.call's own default for one call.


def navigate(browser, url, *, seconds=DEFAULT_SECONDS, **options):
    """``browser.call('Page.navigate', {'url': url}, **options)``, again after a transient error. All attempts share
    one deadline (``seconds`` from now), each given only what is left, and nothing sleeps between them: callers may
    hold the connection's lock (break-it review final check, nit 3). A navigation started after the change succeeds."""
    stop = options.get('stop')
    deadline = time.monotonic() + seconds
    reply = None
    for _attempt in range(ATTEMPTS):
        remaining = deadline - time.monotonic()
        if reply is not None and (remaining <= 0 or (stop is not None and stop.is_set())):
            return reply
        reply = browser.call('Page.navigate', {'url': url}, seconds=max(remaining, 0.01), **options)
        if reply.get('errorText') not in TRANSIENT:
            return reply
    return reply


# Fab's pages lay out by the window's width: below its desktop breakpoint (between 958 and 1280 CSS pixels, Chrome 158,
# 2026-12-01) the account button and the header controls fold into a menu. The Fab browser's window is as wide as the
# person's screen allows (a 1024x768 desktop gives 958), so the account proof, which looks for the visible account
# button, timed out there as AUTH_REQUIRED on an account that was signed in (QA 12-01). Every page Angelo drives
# itself is given Fab's desktop layout, whatever the window or screen size; the person's own sign-in window is not.
DESKTOP_VIEWPORT = {'width': 1440, 'height': 900, 'deviceScaleFactor': 0, 'mobile': False}


def desktop_viewport(browser, session, **options):
    """The desktop layout for Angelo's own page ``session`` (``Emulation.setDeviceMetricsOverride``). A zero
    ``deviceScaleFactor`` keeps the display's own scale; width and height still set the page's size."""
    browser.call('Emulation.setDeviceMetricsOverride', dict(DESKTOP_VIEWPORT), session=session, **options)


def window_viewport(browser, session, **options):
    """The window's own layout again, while that page is in front for the person (a listing to buy or add): the
    desktop size in a narrower window would clip it."""
    browser.call('Emulation.clearDeviceMetricsOverride', {}, session=session, **options)
