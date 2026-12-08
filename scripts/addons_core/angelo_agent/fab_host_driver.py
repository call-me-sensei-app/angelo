# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Serialized Fab browser work and exact cleanup dispositions."""
from dataclasses import dataclass
from enum import Enum, auto
import threading

from . import fab_host_state as records
from . import fab_login_transition as login
from .fab_browser_account import AccountObservation
from .fab_catalog import FabError
from .fab_host_jobs import Stop


class CloseDisposition(Enum):
    CLEANUP = auto()
    DISCONNECT = auto()
    QUIT = auto()


@dataclass(frozen=True, eq=False)
class Activation:
    """The Main-installed Session and its exact worker-side transport and Connection."""
    session: object
    transport: object
    connection: object
    account: AccountObservation

    def owns(self, driver):
        return self.connection is driver.connection and self.transport is driver.transport


def _window_closed():
    from .fab_browser_process import BrowserUnavailable
    return BrowserUnavailable('MANUAL_WINDOW_CLOSED')   # The Library: SIGN_IN_WINDOW_CLOSED (fab_host_state).


class Driver:
    """Worker-owned browser references, including an exact partial cleanup owner."""
    def __init__(self, factory, observe, *, windows=False):
        self.factory, self.observe = factory, observe
        self.is_windows = windows
        self.connection = self.partial = self.transport = None
        self.cleanup_required = False
        self.cleanup_reason = None
        self._idle_lock, self._idle_failure, self._idle_cause = threading.Lock(), None, None
        self._cause_lock = threading.Lock()   # A cancellation's cause, its job and lifetime set as one (cancel).
        self.lifetime = threading.Event()
        self.user_quit = False   # The person's own Quit (fab_host._exit_pre), never an add-on disable.
        self.quit_cancelled = False   # Whether that Quit is what first cancelled this lifetime (cancel).
        self._hint = None   # The newest kept-sign-in hint the worker read (publish_hint), taken by Main (take_hint).

    def connect(self, cancel, acknowledge, *, resume=True):
        stop = Stop(cancel, self.lifetime, seconds=120)
        if self.partial is not None:
            raise FabError('UNAVAILABLE')
        if acknowledge and self.connection is None:   # Check Sign-in names the open attempt; idle already closed it.
            raise _window_closed()   # Never a fresh browser (review 16549a8fe9b MUST 1).
        if self.connection is None:
            with self._cause_lock:   # Main's cancel is atomic with this: its cause lands on whichever lifetime runs.
                self.lifetime = threading.Event()
                if cancel.is_set():   # Cancelled before this start: the cause Main recorded stands.
                    self.lifetime.set()
                else:
                    self.quit_cancelled = False
            stop = Stop(cancel, self.lifetime, seconds=120)
            stop.check()
            try:
                self.connection = self.factory(stop=self.lifetime, startup_stop=stop, resume=resume, login_mode="manual")
            except Exception as error:
                self.partial = getattr(error, 'owner', None)
                if self.is_windows and getattr(error, 'reason', None) == 'PROFILE_RECOVERY_REQUIRED':
                    self._record_cleanup_failure(error)
                else:   # The same close Disconnect runs, now: Search can run again (fab_host_state.closed_now).
                    self.partial = records.closed_now(self.partial, error)
                    if self.partial is None:   # Quit while a fresh sign-in window was starting (erased already).
                        self._note_quit(error, getattr(error, 'manual_store', None))
                raise
        stop.check()
        try:
            if not acknowledge and login.mode(self.connection) == 'manual':
                try:
                    self.connection.begin_login(stop)  # Actual owned foreground proof, no DOM/account reads.
                except Exception as error:   # Closed now on this worker, else kept for Disconnect; never reused.
                    failed, self.connection = self.connection, None
                    self.partial = records.closed_now(failed, error)
                    if self.partial is None:   # Quit while its window was opening: said at the next launch.
                        self._note_quit(error, getattr(failed, '_store', None))
                    raise
                return dict(transport=None, status='sign_in_required', reason_code='SIGN_IN_REQUIRED', can_search=False)
            if acknowledge:
                self.connection = login.acknowledge(self.connection, self.transport, stop)
                self.transport = None
        except login.TransitionFailed as error:
            if error.cause_code == 'MANUAL_WINDOW_UNPROVED' and error.owner is self.connection:
                # The window couldn't be seen open now (the display didn't answer): nothing was handed over or
                # erased, so the same sign-in stays open and Check Sign-in can run again (review 9586101ad4b MUST 1).
                return dict(transport=None, status='sign_in_required', reason_code='SIGN_IN_REQUIRED', can_search=False)
            if error.cause_code == 'MANUAL_WINDOW_CLOSED' and error.owner is self.connection:
                # Closed before the hand-off began: erased as a failed open, and the Library says so.
                failed, self.connection = self.connection, None
                self.partial = records.closed_now(failed, error)
                published = _window_closed()
                for name in login.DETAIL:   # Why its cleanup is unproved reaches the console too (review SHOULD).
                    if hasattr(error, name):
                        setattr(published, name, getattr(error, name))
                raise published from None
            self.partial, self.connection, self.cleanup_required = error.owner, None, True
            raise
        stop.check()
        try:
            transport = self.observe(self.connection, stop)
            stop.check()
            self.transport = transport
            return dict(transport=transport, status='connected', reason_code=None, can_search=True)
        except FabError as error:
            if error.code != 'AUTH_REQUIRED':
                raise
            # Retained managed auth failure is closed: no automatic CDP login, purge or old-runtime loop.
            return dict(transport=None, status='error', reason_code='ACCOUNT_UNVERIFIED', can_search=True)

    def search(self, query, limit, cancel):
        if self.connection is None:
            raise FabError('AUTH_REQUIRED')
        return self.connection.public_search(query, limit, Stop(cancel, self.lifetime, seconds=120))

    def _record_cleanup_failure(self, error):
        self.cleanup_required = True
        if self.is_windows and getattr(error, 'reason', None) == 'PROFILE_RECOVERY_REQUIRED':
            self.cleanup_reason = 'PROFILE_RECOVERY_REQUIRED'

    def close(self, disposition=CloseDisposition.CLEANUP, *, activation=None, retry=False):
        self.lifetime.set()  # Cleanup deliberately does not use this canceled stop.
        try:
            if self.partial is not None:
                self.partial.close()  # A failed factory owns its own cancellation policy.
                self.partial = None
            if self.connection is not None:
                exact = type(activation) is Activation and activation.owns(self)
                method = None
                options = {}
                if disposition is CloseDisposition.QUIT and (exact or not self.is_windows):
                    method = 'close_normal_shutdown'
                    if self.is_windows:
                        options['activated_account'] = activation.account
                    elif getattr(self.connection, 'login_mode', None) == 'manual':
                        options['user_quit'] = self.quit_cancelled
                elif disposition is CloseDisposition.DISCONNECT and exact:
                    method = '_disconnect'
                    options.update(activated_account=activation.account, retry=retry)
                close = getattr(self.connection, method, None) if method else None
                if callable(close):
                    close(**options)
                else:
                    self.connection.close(retain_profile=False)
                self.connection = None
        except (Exception, SystemExit, KeyboardInterrupt) as error:
            self._record_cleanup_failure(error)
            raise
        self.transport, self.cleanup_required = None, False
        self.cleanup_reason = None

    def cancel(self, quit_, job=None):
        """Ends this lifetime (and ``job``, an unfinished connect), keeping the first cause: whether the person's own
        Quit did it. The cause is recorded before either stop can be seen, under the lock a starting attempt takes,
        so no erasure runs before its cause is known (reviews 4dcb6bc8026 MUST 1, f9a96a81c71 MUST 1, 1e91 MUST 1)."""
        with self._cause_lock:
            if not self.lifetime.is_set():
                self.quit_cancelled = quit_ is True
            if job is not None:
                job.cancel.set()
            self.lifetime.set()

    def _note_quit(self, error, store):
        """The note for the next launch when the person's own Quit (exit_pre; never an add-on disable) cancelled a
        manual sign-in whose window was showing or starting (``store``: only such an attempt carries one), written
        once its erasure is proved; never for another failure that overlaps the Quit (review 9586101ad4b MUST 2)."""
        if (self.quit_cancelled and not self.is_windows and store is not None
                and getattr(error, 'code', None) == 'CANCELLED'):
            from .fab_browser_profile_allocation import note_unfinished
            note_unfinished(store)

    def reopen(self, cancel):
        # A held reservation refuses ordinary cleanup, so no replacement can open over it.
        self.close()
        return self.connect(cancel, False, resume=False)

    def service_idle(self):
        connection = self.connection
        service = getattr(connection, 'service_idle', None)
        if connection is None or not callable(service) or self.partial is not None:
            return False
        try:
            service(Stop(self.lifetime, seconds=1), seconds=0.25)
        except (Exception, SystemExit, KeyboardInterrupt) as failure:
            # A sign-in window that closed is erased like any failed open, and the Library says so
            # (SIGN_IN_WINDOW_CLOSED): an unconfirmed sign-in is never kept (coordinator ruling, 12-01).
            return self._idle_failed(connection, failure)
        return not self.lifetime.is_set()

    def _idle_failed(self, connection, failure):
        # The tainted connection serves no other job: revoke its transport even before Main binds a Session.
        try:
            if self.transport is not None:
                self.transport.revoke()
        except (Exception, SystemExit, KeyboardInterrupt):
            pass  # Browser cleanup still runs; lifetime cancellation independently blocks new work.
        self.lifetime.set()
        try:
            connection.close(retain_profile=False)  # Same worker as observer; cleanup ignores stop.
        except (Exception, SystemExit, KeyboardInterrupt) as error:
            self._record_cleanup_failure(error)
            records.note_cleanup(failure, error)   # The cleanup's code and reason join the first failure.
        else:
            self.connection = self.transport = None
            self.cleanup_required = False
            self.cleanup_reason = None
        from .fab_host_wiring import kept_hint
        self.publish_hint(kept_hint())   # Read here on the worker after the closure (review 4dcb6bc8026 MUST 2).
        with self._idle_lock:
            if self._idle_failure is None:
                self._idle_failure = self.cleanup_required
                self._idle_cause = failure  # Exact private cause; never placed in public/model records.
        return False

    def take_idle_failure(self):
        with self._idle_lock:
            value, self._idle_failure = self._idle_failure, None
            return value

    def publish_hint(self, hint):
        """The worker's newest reading wins: the worker is serial, so the last write is the latest state (review
        f9a96a81c71 MUST 3: an older job's reading overwrote a newer idle one)."""
        if hint is not None:
            with self._idle_lock:
                self._hint = hint

    def take_hint(self):
        with self._idle_lock:
            value, self._hint = self._hint, None
            return value
