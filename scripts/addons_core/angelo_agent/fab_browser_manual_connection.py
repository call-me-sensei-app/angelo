# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Worker-only manual-to-managed ownership transition; user Done never authenticates an account."""
import threading

from .fab_browser_process import BrowserUnavailable
from . import fab_browser_platform as platform_owner


class ManualConnection:
    """One ordinary browser owner. No page, account, listing, or download observer exists in this mode."""

    def __init__(self, browser, store, stop=None):
        if type(browser) is not platform_owner.browser_type() or not browser._manual_login:
            raise BrowserUnavailable('MANUAL_OWNER_UNPROVED')
        self._browser = browser
        self._store = store
        self._profile_store = store if platform_owner._platform_name() == 'win32' else None
        self._stop = stop
        self._lock = threading.RLock()
        self._acknowledged = False
        self._transition_started = False
        self._replacement = None
        self._closed = False

    @property
    def login_mode(self):
        return 'manual'

    def _refused(self, code):
        error = BrowserUnavailable(code)
        error.owner = self
        return error

    def _check(self, stop=None):
        if self._closed or self._transition_started:
            raise self._refused('CLOSED')
        if ((self._stop is not None and self._stop.is_set()) or
                (stop is not None and stop.is_set())):
            raise self._refused('CANCELLED')

    def begin_login(self, stop=None):
        with self._lock:
            self._check(stop)
            from .fab_browser_connection import _CombinedStop
            ready = platform_owner.begin_manual_auth(self._browser, stop=_CombinedStop(self._stop, stop))
            self._check(stop)
            self._window = ready.get('native_window_id') if isinstance(ready, dict) else None
            return dict(state='user_sign_in_pending', account_verified=False,
                        downloads_enabled=False, owned_window=ready)

    def acknowledge_user_login(self, *, completed):
        if type(completed) is not bool:
            raise ValueError('completed must be boolean')
        with self._lock:
            self._check()
            if not self._browser._manual_auth_active:
                raise BrowserUnavailable('MANUAL_HANDOFF_NOT_STARTED')
            self._acknowledged = completed
            return dict(state='user_reported_complete' if completed else 'user_cancelled',
                        account_verified=False, downloads_enabled=False)

    def finish_manual_login(self, *, stop=None):
        """Drain and reopen the same profile with a NEW native runtime; caller must then observe actual account."""
        with self._lock:
            self._check(stop)
            if not self._acknowledged or not self._browser._manual_auth_active:
                raise self._refused('MANUAL_COMPLETION_REQUIRED')
            from .fab_browser_launch import display_changed
            refusal = display_changed(self._browser)   # Never retain or hand off a sign-in after the display changed.
            if refusal is not None:
                raise self._refused(refusal)
            try:   # Only a window proved open is handed over (review 16549a8fe9b MUST 1, 9586101ad4b MUST 1); macOS
                # and Linux, which read it: Windows keeps its own sign-in hand-off (2.1.0's, maintainer ruling).
                state = self._window_state(.5) if platform_owner._posix() else 'open'
            except BrowserUnavailable as error:
                raise self._refused(error.code) from None
            if state != 'open':   # Closed: erased and said; unknown: nothing changes, Check Sign-in can run again.
                raise self._refused('MANUAL_WINDOW_CLOSED' if state == 'closed' else 'MANUAL_WINDOW_UNPROVED')
            self._transition_started = True
            old = self._browser
            lease = old._profile_lease
            expected_identity = lease.identity
            expected_token = lease._row['token']
            old_runtime = platform_owner.runtime_identity(old)
            try:
                # Cleanup ignores caller cancellation. No new runtime until positive graceful drain/retain.
                old.close(retain_profile=True)
                if ((self._stop is not None and self._stop.is_set()) or
                        (stop is not None and stop.is_set())):
                    raise self._refused('CANCELLED')
                from .fab_browser_connection import _resume_managed_expected
                expected_retained = dict(lease._row)
                # Publish immediately before inspecting the returned owner's fields.
                self._replacement = _resume_managed_expected(self._store, expected_retained,
                                                            stop=self._stop, startup_stop=stop)
                new = self._replacement
                if platform_owner._platform_name() == 'win32':
                    if getattr(new, '_profile_store', None) is not self._profile_store:
                        raise BrowserUnavailable('MANUAL_TRANSITION_UNPROVED')
                    self._profile_store = None  # The already published replacement owns this SAME Store.
                native = new._browser
                current = native._profile_lease
                platform_owner.validate_lease(current)
                if (new.login_mode != 'managed' or native is old or native._manual_login or
                        native._closed or (platform_owner._posix() and native._pid is None)
                        or current.identity != expected_identity or
                        current._row['token'] != expected_token or platform_owner.runtime_identity(native) == old_runtime):
                    raise BrowserUnavailable('MANUAL_TRANSITION_UNPROVED')
                if platform_owner._platform_name() == 'win32':
                    platform_owner.account_binding(native)  # Actual retained-Job/profile proof, not getVersion.
                if ((self._stop is not None and self._stop.is_set()) or
                        (stop is not None and stop.is_set())):
                    raise self._refused('CANCELLED')
                self._closed = True
                self._replacement = None
                return new
            except BaseException as error:
                partial = getattr(error, 'owner', None)
                if partial is not None and partial is not self:
                    self._replacement = partial
                refused = BrowserUnavailable(getattr(error, 'code', 'MANUAL_TRANSITION_FAILED'),
                                             reason=getattr(error, 'reason', None))
                for kept in ('cleanup_code', 'cleanup_reason', 'operation_failure', 'producer_diagnostic'):
                    if hasattr(error, kept):   # The first failure's cleanup detail reaches the host's report too.
                        setattr(refused, kept, getattr(error, kept))
                refused.owner = self
                raise refused from None

    def current_account(self, stop=None):
        raise BrowserUnavailable('AUTH_REQUIRED')

    def public_search(self, *args, **kwargs):
        raise BrowserUnavailable('AUTH_REQUIRED')

    def listing(self, *args, **kwargs):
        raise BrowserUnavailable('AUTH_REQUIRED')

    def open_selected(self, *args, **kwargs):
        raise BrowserUnavailable('AUTH_REQUIRED')

    def service_idle(self, stop=None, *, seconds=.25):
        """Human auth has no RPC/event channel; the serialized host owns cancellation/close. On macOS and Linux only
        the leader's kernel facts and the recorded window's existence are read (never a page, cookie or credential):
        a browser or window that closed while "Finish signing in" shows says so (MANUAL_WINDOW_CLOSED)."""
        with self._lock:
            if self._closed or self._transition_started:
                return None
            if self._window_state(seconds) == 'closed':
                raise BrowserUnavailable('MANUAL_WINDOW_CLOSED')
            return None

    def _window_state(self, seconds):
        """'closed' when proved (its leader exited, or the display says the recorded window is gone and the browser
        has no other window left: X through the relay on Linux, the window server on macOS); 'open' when proved (the
        recorded window is there and the browser's, or it went and another window of the same browser is there, which
        is followed as the sign-in window from then on); 'unknown' otherwise (unreadable, no window recorded, or the
        browser's other windows can't be read whole). Raises the display
        change: a sign-in after it is closed, never kept. Under the lock. Check Sign-in hands over only on 'open'
        (review 9586101ad4b MUST 1)."""
        pid = getattr(self._browser, '_pid', None)
        if pid is None or not platform_owner._posix():
            return 'unknown'
        from .fab_browser_launch import display_changed
        refusal = display_changed(self._browser)   # Its relay met another display server: closed, never kept.
        if refusal is not None:
            raise BrowserUnavailable(refusal)
        from . import fab_browser_ownership as ownership
        import time
        try:
            row = ownership.process(pid, time.monotonic() + 1)
        except ownership.OwnershipUnavailable:
            return 'unknown'
        if row is None:
            return 'unknown'   # Unreadable now: the leader is Angelo's unreaped child, so an exit reads as a zombie.
        if row['zombie']:
            return 'closed'
        window = getattr(self, '_window', None)
        if type(window) is not int:
            return 'unknown'   # No recorded window to read (review 4dcb6bc8026 MUST 4).
        relay, environ = getattr(self._browser, '_relay', None), getattr(self._browser, '_x11_environ', None)
        if ownership._linux():   # Chrome may outlive its last window: ask the display, not the process.
            from .fab_browser_manual_window_linux import browser_windows, window_present
            present = window_present(pid, window, seconds=seconds, relay=relay, environ=environ)
            others = (browser_windows(pid, seconds=seconds, relay=relay, environ=environ, gone=window)
                      if present is False else None)
            refusal = display_changed(self._browser)   # After the observation too: only then does it count.
            if refusal is not None:
                raise BrowserUnavailable(refusal)
        else:
            from .fab_browser_manual_window import browser_windows_macos, window_present_macos
            present = window_present_macos(pid, window)
            listed = browser_windows_macos(pid) if present is False else None
            others = None if listed is None else [number for number in listed if number != window]
        if present is False:   # The recorded window went; the sign-in may go on in another window of the same
            if others is None:   # browser (QA 12-01: a Google sign-in on Epic ended "closed" a minute in).
                return 'unknown'
            if others:
                self._window = others[0]   # Followed: that window is the sign-in window now.
                return 'open'
        return {True: 'open', False: 'closed'}.get(present, 'unknown')

    def close_normal_shutdown(self, *, user_quit=True):
        """No account witness can exist on a manual runtime: ordinary shutdown always erases it (an unconfirmed
        sign-in is never kept: coordinator ruling, 12-01). When the person's own Quit (``user_quit``; never an add-on
        disable) closed the sign-in window they had in front, the next launch's Library says once that the unfinished
        sign-in wasn't kept (macOS, Linux: QA 12-01, a sign-in lost without a word), after its erasure is proved."""
        browser = self._browser   # Its window shown, or a Chrome started for it (review 4dcb6bc8026 MUST 1).
        shown = ((getattr(browser, '_manual_auth_active', False) is True or getattr(browser, '_spawn_attempted', False)
                  is True) and not self._transition_started)
        result = self.close()
        if shown and user_quit is True and platform_owner._posix():
            from .fab_browser_profile_allocation import note_unfinished
            note_unfinished(self._store)   # Best effort, never a reason to keep anything.
        return result

    def close(self, *, retain_profile=False):
        """Unconditional cleanup even with a cancelled lifetime; failures retain this exact composite owner."""
        if retain_profile is not False:
            raise BrowserUnavailable('PROFILE_RETENTION_UNAVAILABLE')
        with self._lock:
            platform_owner.refuse_unknown_store_close(self, store=self._store)
            self._closed = True
            try:
                if self._replacement is not None:
                    self._replacement.close()
                    self._replacement = None
                self._browser.close()
                # A cancelled transition may have already retained/released the old lease before spawning.
                # Reclaim the exact retained profile through its existing store owner, then purge it.
                binding = None if platform_owner.store_known_closed(self._store) else self._store._binding()
                if binding is not None:
                    old_lease = self._browser._profile_lease
                    if binding != old_lease._row or binding['state'] != 'retained':
                        raise BrowserUnavailable('MANUAL_TRANSITION_CLEANUP_UNPROVED')
                    cleanup_lease = self._store.resume_expected(dict(old_lease._row))
                    self._replacement = cleanup_lease
                    if platform_owner._posix():
                        cleanup_lease.purge_retained()
                    else:
                        cleanup_lease.close()
                    self._replacement = None
                platform_owner.close_profile_store(self)
            except BaseException as error:
                refused = BrowserUnavailable('MANUAL_TRANSITION_CLEANUP_UNPROVED',
                                             reason=getattr(error, 'reason', None))
                refused.owner = self
                raise refused from None
