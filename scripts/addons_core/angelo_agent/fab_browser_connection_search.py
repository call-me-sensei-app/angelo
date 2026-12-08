# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fab public search on the browser connection (``fab_browser_connection.Connection`` inherits it): navigate to the
search page and read listing links as public metadata only, never entitlement or an import-ready variant. Split from
fab_browser_connection by responsibility (module size); its callers and names are unchanged."""
import time
from urllib.parse import quote

from .fab_browser_listing_page import MAX_LISTINGS, ORIGIN, normalize_links, _search_script
from .fab_browser_process import BrowserUnavailable


class _DeadlineStop:
    def __init__(self, stop, deadline):
        self.stop, self.deadline = stop, deadline
    def is_set(self):
        return ((self.stop is not None and self.stop.is_set()) or time.monotonic() >= self.deadline)


class PublicSearch:
    """Search methods of ``Connection``; they use its lock, browser, session, query and stops."""

    def start_search(self, query, stop=None):
        if type(query) is not str or not 0 < len(query) <= 200 or any(ord(c) < 32 for c in query):
            raise BrowserUnavailable('QUERY_LIMIT')
        with self._lock:
            if getattr(self, '_user_auth_active', False):
                raise BrowserUnavailable('USER_SIGN_IN_PENDING')
            if self._browser is None:
                raise BrowserUnavailable('CLOSED')
            if getattr(self, '_selected_transfer', None) is not None:raise BrowserUnavailable('BUSY')
            self._assert_download_clean()
            from .fab_browser_navigation import navigate
            reply = navigate(self._browser, ORIGIN + '/search?q=' + quote(query, safe=''), session=self._session,
                             stop=self._combined_stop(stop))
            if reply.get('errorText'):
                raise BrowserUnavailable('NAVIGATION_FAILED')
            self._query = query
        # Navigation/loading is asynchronous. The UI pump can poll public_results; do not block for user input.
        return dict(state='search_loading', scene_changed=False)

    def public_results(self, limit=8, stop=None):
        if type(limit) is not int or not 1 <= limit <= MAX_LISTINGS:
            raise BrowserUnavailable('METADATA_LIMIT')
        if self._query is None:
            raise BrowserUnavailable('SEARCH_REQUIRED')
        value = self._evaluate(_search_script(limit, self._query), stop)
        if value.get('state') != 'public_metadata':
            raise BrowserUnavailable('SITE_CHANGED')
        rows = normalize_links(value.get('links'), limit)
        return dict(items=[row.compact() for row in rows], metadata_only=True, import_ready=False,
                    account_verified=False, scene_changed=False)

    def public_search(self, query, limit=8, stop=None):
        """One worker-owned, bounded metadata-only search through the existing browser operations."""
        if type(limit) is not int or not 1 <= limit <= MAX_LISTINGS:
            raise BrowserUnavailable('METADATA_LIMIT')
        with self._lock:
            from .fab_browser_background import restore_layout
            try:   # Angelo's layout, acknowledged, before the page is searched (review 90317a40893 MUST 3).
                restore_layout(self)
            except Exception:
                raise BrowserUnavailable('PROTOCOL') from None
            deadline = time.monotonic() + 15
            bounded = _DeadlineStop(self._combined_stop(stop), deadline)
            self.start_search(query, stop=bounded)
            last = None
            while not bounded.is_set():
                try:last = self.public_results(limit=limit, stop=bounded)
                except BrowserUnavailable as error:
                    if error.code != 'SITE_CHANGED':raise
                if last is not None and last['items']:return last
                time.sleep(min(0.1, max(0, deadline - time.monotonic())))
            if self._combined_stop(stop) is not None and self._combined_stop(stop).is_set():
                raise BrowserUnavailable('CANCELLED')
            if last is not None:return last
            raise BrowserUnavailable('SEARCH_NOT_READY')
