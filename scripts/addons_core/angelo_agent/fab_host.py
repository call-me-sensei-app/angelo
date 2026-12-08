# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The process's real Fab connection, shared Session and cached public UI state.

Only explicit person commands open a browser. Browser/profile/metadata/download work
runs through one worker. The main-thread pump alone publishes public snapshots and
creates the Session from a verified transport. A human Done acknowledgement is not
account proof; missing account/download/native producers remain unavailable."""
from functools import partial
import sys
import threading
import uuid

from . import fab_failure_report, fab_host_state as records, grant_gestures, grant_guard
from .fab_browser_account import AccountObservation
from .fab_catalog import FabError
from .fab_host_driver import Activation, CloseDisposition, Driver
from .fab_host_jobs import Job, Worker
from .fab_host_wiring import (native_ready as _native_ready, observe as _observe, session as _session,
                              set_hint as _set_hint, startup_notice as _startup_notice)


def _main():
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError('Fab UI ownership requires the main thread')


def _reason(error):
    if getattr(error, 'fab_reason', None) == 'UNDO_REQUIRED':
        return 'UNDO_REQUIRED'  # A known preference refusal, never a build/account claim.
    code = getattr(error, 'code', None)
    if code in {'AUTH_REQUIRED', 'ACCOUNT_PROOF_PENDING'}:
        return 'ACCOUNT_UNVERIFIED'
    if code in {'LISTING_PROOF_PENDING', 'INVALID_METADATA'}:
        return 'METADATA_UNAVAILABLE'
    if code == 'DOWNLOAD_PROOF_PENDING':
        return 'IMPORT_UNAVAILABLE'
    if code == 'PROFILE_UNAVAILABLE' and getattr(error, 'reason', None) in ('PROFILE_IN_USE', 'PROFILE_RECOVERY_REQUIRED'):
        # Fab's profile is still held (a browser naming it, a lock that isn't stale) or needs recovery: the support
        # message, never the generic one (coordinator ruling 12-01, after a force quit showed only the generic one).
        return fab_failure_report.reported(error, code, 'PROFILE_RECOVERY_REQUIRED')
    return fab_failure_report.reported(error, code, records.REASONS.get(code, 'SERVICE_UNAVAILABLE'))


def _with_hint(work, driver):
    """``work``, then the kept-sign-in hint read on the worker and published as the newest (even when it raised)."""
    from .fab_host_wiring import kept_hint

    def run(cancel):
        try:
            return work(cancel)
        finally:
            driver.publish_hint(kept_hint())
    return run


def _revoked(result):   # A connect job's cleanup once its result is no longer wanted.
    return result['transport'].revoke() if result and result.get('transport') else None


class Host:
    def __init__(self, factory, *, session_factory=_session, observe=_observe, native_ready=_native_ready,
                 state_root=None):
        self.driver = Driver(factory, observe, windows=sys.platform == 'win32')
        self.worker = Worker(idle=self.driver.service_idle)
        if session_factory is _session:
            self.session_factory = partial(_session, root=state_root)
        else:
            self.session_factory = session_factory
        self.native_ready = native_ready
        self.session = self.transport = self.selection = None
        self._activation = self._disconnect_retry = self._quit_activation = None
        self.view = records.initial(uuid.uuid4().hex, available=True)
        self.job = self.import_pending = self.retired_import = self.active_import = None
        self.closed = False
        self.dirty = True

    def snapshot(self):
        _main()
        return records.public(self.view)

    def _clear(self):
        self.selection = None
        self.view.update(selected_item_id=None, selected_item=None, selected_variant_id=None,
                         lookup_status='idle', variants=[], import_ready=False)

    def _revoke(self):
        self._activation = None
        if self.transport is not None:
            self.transport.revoke()  # In-memory revocation, not a browser operation.
        if self.session is not None:
            self.session.disconnect()
        self.transport = self.session = None
        self._clear()

    def _current_activation(self):
        activation = self._activation
        if (activation is not None and activation.session is self.session and self.session.active is True
                and activation.transport is self.transport and activation.owns(self.driver)
                and not self.driver.lifetime.is_set()):
            return activation
        return None

    def _install_session(self, transport, job):
        try:
            session = self.session_factory(transport)
            if self.driver.is_windows:
                if (self.closed or job.cancel.is_set() or self.driver.lifetime.is_set()
                        or job.request != self.view['request_id']):
                    raise FabError('CANCELLED')
                if getattr(session, 'active', False) is not True:
                    raise FabError('AUTH_REQUIRED')
        except BaseException:
            if self.driver.is_windows:
                transport.revoke()
            raise
        self.session, self.transport = session, transport
        connection = getattr(transport, '_owner', None)
        account = getattr(transport, '_account', None)
        if (self.driver.is_windows and connection is not None and connection is self.driver.connection
                and transport is self.driver.transport and type(account) is AccountObservation):
            self._activation = Activation(session, transport, connection, account)

    def _next(self):
        self.view['request_id'] += 1  # Never reset on account changes, cancellation or a new Session.
        self.dirty = True
        return self.view['request_id']

    def _start(self, kind, work, *, cleanup=None, replace=True):
        _main()
        request = self.view['request_id'] + 1
        if kind in ('connect', 'close'):   # Each may erase or keep a sign-in: the hint is read after it, here.
            work = _with_hint(work, self.driver)
        job = Job(request, kind, work, cleanup=cleanup)
        previous = self.job if replace else None
        if self.retired_import is not None and self.retired_import.job is previous:
            previous = None  # The exact retired slot owns failed result cleanup; do not skip browser close.
        self.worker.submit(job, replace=replace, previous=previous)
        self.view['request_id'] = request
        self.dirty = True
        self.job = job
        return job

    def connect(self):
        _main()
        drawn = self.ticket()   # What the click saw: an idle closure this pump applies makes it stale (16549 M1).
        self.pump()
        if (self.closed or self.ticket() != drawn or self.active_import is not None or self.retired_import is not None
                or self.view['can_connect'] is not True or records.expired(self.view)):
            return None
        acknowledge = self.view['status'] == 'sign_in_required'
        self._disconnect_retry = None
        self._revoke()
        if acknowledge:
            self.view['generation'] = uuid.uuid4().hex  # Old UI/approval tickets cannot cross a login transition.
        self.view.update(status='verifying' if acknowledge else 'connecting', reason_code=None,
                         can_connect=False, can_disconnect=True, can_search=False)
        return self._start('connect', lambda cancel: self.driver.connect(cancel, acknowledge), cleanup=_revoked).request

    def reconnect(self):
        """The expired connection closes and a fresh sign-in opens in the same ticketed action."""
        _main()
        drawn = self.ticket()
        self.pump()
        if self.closed or self.ticket() != drawn or not records.expired(self.view):
            return None
        self._disconnect_retry = None
        return self._close(reopen=True)

    def disconnect(self):
        """Explicit Disconnect is the sole caller allowed to start or retry a retained purge."""
        _main()
        if self.closed:
            return None
        current = self._current_activation()
        activation = current or self._disconnect_retry
        self._disconnect_retry = activation if activation is not None and activation.owns(self.driver) else None
        return self._close(CloseDisposition.DISCONNECT, activation=self._disconnect_retry, retry=current is None)

    def _close(self, disposition=CloseDisposition.CLEANUP, *, activation=None, retry=False, reopen=False):
        job = self.job
        starting = job if job is not None and job.kind == 'connect' and not job.done.is_set() else None
        self.driver.cancel(disposition is CloseDisposition.QUIT and self.driver.user_quit, starting)   # Cause first.
        self._revoke()
        if self.active_import is not None:
            self.active_import.cancel()
        if self.import_pending is not None:
            self.import_pending.cancel()
        if reopen:
            self.view.update(generation=uuid.uuid4().hex, items=[], query='', search_status='idle')
        self.view.update(status='connecting' if reopen else 'disconnecting', reason_code=None, can_connect=False,
                         can_disconnect=reopen, can_search=False, expired_sign_in=False)
        if reopen:
            return self._start('connect', self.driver.reopen, cleanup=_revoked).request
        return self._start('close', lambda _cancel: self.driver.close(disposition, activation=activation, retry=retry)).request

    def search(self, query, limit=8):
        _main()
        self.pump()
        if self.active_import is not None or self.retired_import is not None:
            return None
        if (self.closed or not self.view['can_search'] or type(query) is not str
                or not 0 < len(query) <= 200 or not query.isprintable() or type(limit) is not int or not 1 <= limit <= 20):
            return None
        self._clear()
        self.view.update(query=query, search_status='searching', reason_code=None)
        return self._start('search', lambda cancel: self.driver.search(query, limit, cancel)).request

    def current_session(self):
        _main()
        if self.session is None or not self.session.active or self.driver.lifetime.is_set():
            raise FabError('AUTH_REQUIRED')
        return self.session

    def lookup(self, item_id, show=False):   # show: the person adds it on Fab next.
        _main()
        self.pump()
        if self.active_import is not None or self.retired_import is not None:
            return None
        records.identity(item_id)
        if self.closed or not any(row['id'] == item_id for row in self.view['items']):
            return None
        try:
            session = self.current_session()
        except FabError:
            self.view['reason_code'] = 'AUTH_REQUIRED'
            self.dirty = True
            return None
        self._clear()
        self.view.update(selected_item_id=item_id, lookup_status='loading', reason_code=None)
        return self._start('lookup', lambda cancel: session.lookup(item_id, cancel, show)).request

    def select(self, item_id, variant_id, *, expected_generation, expected_request_id):
        _main()
        self.pump()
        if self.active_import is not None or self.retired_import is not None:
            return False
        if (self.closed or (expected_generation, expected_request_id) != self.ticket()
                or item_id != self.view['selected_item_id'] or not (self.view.get('selected_item') or {}).get('import_ready')):
            return False
        try:
            session = self.current_session()
            selection = session.selection(item_id, variant_id)
            records.reviewed(self.view, selection[0])   # The record the open details show, or EXPIRED (a refresh).
        except FabError as error:
            self.view.update(import_ready=False, reason_code=_reason(error))
            self.dirty = True
            return False
        self._next()
        self.selection = selection
        self.view.update(selected_variant_id=variant_id, import_ready=(ready := self.native_ready()),
                         reason_code=None if ready else 'IMPORT_UNAVAILABLE')
        return True

    def ticket(self):
        return self.view['generation'], self.view['request_id']

    def claim_import(self, pending):
        _main()
        if self.active_import is not None or self.retired_import is not None:
            raise FabError('UNAVAILABLE')
        self.active_import = pending
        self.view['import_ready'] = False
        self.dirty = True

    def release_import(self, pending):
        _main()
        if self.active_import is pending:
            self.active_import = None
        elif self.active_import is not None:
            raise RuntimeError('Another exact Fab import owns this facade')

    def retire_import(self, retired):
        _main()
        if self.retired_import is not None and self.retired_import is not retired:
            raise RuntimeError('The previous Fab import still owns cleanup')
        self.retired_import = retired
        self.view.update(import_ready=False, reason_code='IMPORT_CLEANUP_REQUIRED')
        self.dirty = True

    def submit_agent(self, work, *, cleanup=None, import_owner=None):
        _main()
        # Continuations may enqueue from the current pump; never recursively poll imports.
        if (self.retired_import is not None
                or self.active_import is not None and self.active_import is not import_owner):
            raise FabError('UNAVAILABLE')
        session = self.current_session()
        self._publish()   # A finished human lookup's result first, never lost under agent work (review cbdf2457b24);
        if self.job is not None and self.job.kind != 'agent':   # one still unpublished: agent work waits (c20323b5aa7).
            raise FabError('UNAVAILABLE')
        return self._start('agent', lambda cancel: work(session, cancel), cleanup=cleanup, replace=False)

    def use(self, window, area, region, item_id, variant_id, *, expected_generation, expected_request_id, at=None):
        _main()
        self.pump()
        if ((expected_generation, expected_request_id) != self.ticket() or not self.view['import_ready']
                or self.import_pending is not None or self.retired_import is not None or item_id != self.view['selected_item_id']
                or variant_id != self.view['selected_variant_id'] or not self.native_ready()):
            return None
        session = self.current_session()
        if session.selection(item_id, variant_id) != self.selection:
            raise FabError('EXPIRED')
        from . import fab_library_agent
        self.import_pending = fab_library_agent.human_use(self, window, area, region, item_id, variant_id, at=at)
        self.view['import_ready'] = False
        return self._next()

    def pump(self):
        _main()
        changed, self.dirty = self.dirty, False
        idle_failure = self.driver.take_idle_failure()
        if idle_failure is not None:
            self._revoke()
            if self.active_import is not None:
                self.active_import.cancel()
            self._next()  # Actual taint invalidates hits; routine no-event idle service never changes this nonce.
            cause = getattr(self.driver, '_idle_cause', None)   # Reported; its closed code shown when known.
            reason = _reason(cause) if isinstance(cause, Exception) else 'SERVICE_UNAVAILABLE'
            self.view.update(status='cleanup_required' if idle_failure else 'error',
                             reason_code='CLEANUP_REQUIRED' if idle_failure else reason,
                             can_connect=not idle_failure, can_disconnect=idle_failure, can_search=False, expired_sign_in=False)
            changed = True
        if self.retired_import is not None:
            try:
                if self.retired_import.poll():
                    self.retired_import = None
                    if self.view['reason_code'] == 'IMPORT_CLEANUP_REQUIRED':
                        self.view['reason_code'] = None
                    changed = True
            except Exception:
                self.view.update(import_ready=False, reason_code='IMPORT_CLEANUP_REQUIRED')
        if self.session is not None and not self.session.active:
            self._revoke()
            self._next()
            self.view.update(status='error', reason_code='ACCOUNT_CHANGED', can_connect=True)
            changed = True
        changed = self._publish() or changed
        if self.import_pending is not None:
            result = self.import_pending.poll()
            if result is not None:
                grant_gestures.landed()   # A Fab import came into the scene.
                self.import_pending.cancel()
                self.import_pending = None
                self.view['reason_code'] = None if result.get('success') is True else 'IMPORT_FAILED'
                changed = True
        if self.driver.cleanup_reason == 'PROFILE_RECOVERY_REQUIRED':
            self.view.update(status='cleanup_required', reason_code=self.driver.cleanup_reason, expired_sign_in=False,
                             can_connect=False, can_disconnect=False, can_search=False, import_ready=False)
        elif self.driver.cleanup_required or self.driver.partial is not None:
            self.view.update(import_ready=False, reason_code='CLEANUP_REQUIRED')
        elif self.retired_import is not None:
            self.view.update(import_ready=False, reason_code='IMPORT_CLEANUP_REQUIRED')
        hint = self.driver.take_hint()   # The worker's newest reading, after the job or failure it followed.
        if hint is not None:
            _set_hint(hint)
            changed = True
        return changed

    def _publish(self):
        """The finished human job's result into the view (once), or its cleanup when a newer request replaced it."""
        job, changed = self.job, False
        if job is not None and job.kind != 'agent' and job.done.is_set():
            self.job = None
            if job.request != self.view['request_id']:
                if job.value is not None and job.cleanup is not None:
                    job.cleanup(job.value)
                    job.value = None
            else:
                try:
                    value = job.take()
                    if job.kind == 'connect':
                        transport = value['transport']
                        if transport is not None:
                            self._install_session(transport, job)
                        self.view.update(status=value['status'], reason_code=value['reason_code'],
                                         expired_sign_in=value['reason_code'] == 'ACCOUNT_UNVERIFIED',
                                         can_connect=transport is None, can_disconnect=True,
                                         can_search=value['can_search'])
                    elif job.kind == 'close':
                        self._disconnect_retry = None
                        self.view = dict(records.initial(self.view['generation'], available=True),
                                         request_id=self.view['request_id'])
                    elif job.kind == 'search':
                        self.view.update(items=records.discoveries(value), search_status='ready')
                    elif job.kind == 'lookup':
                        item, variants, reason = records.lookup(value)
                        if item['id'] != self.view['selected_item_id']:
                            raise FabError('EXPIRED')
                        self.view.update(selected_item=item, variants=variants, lookup_status='ready', reason_code=reason)
                except Exception as error:
                    reason = _reason(error)   # Reported (fab_failure_report) even when cleanup is also unresolved.
                    cleanup = self.driver.partial is not None or job.kind == 'close' or self.driver.cleanup_required
                    self.view.update(reason_code='CLEANUP_REQUIRED' if cleanup else reason,
                                     status='cleanup_required' if cleanup else 'error' if job.kind == 'connect' else self.view['status'],
                                     can_connect=not cleanup, can_disconnect=self.driver.connection is not None or cleanup)
                    if job.kind == 'search':
                        self.view['search_status'] = 'error'
                    if job.kind == 'lookup':
                        self.view['lookup_status'] = 'error'
                changed = True
        return changed

    def busy(self):
        return (self.worker.busy() or self.import_pending is not None or self.retired_import is not None
                or self.active_import is not None)


_host = None


def _exit_pre(user_exit):
    """Blender supplies one bool before its window teardown and add-on disable: True for the person's own Quit, which
    alone may leave the unfinished-sign-in note (macOS, Linux; never an add-on disable: review 16549a8fe9b MUST 3)."""
    if _host is not None:
        _host.driver.user_quit = user_exit is True
        if _host.driver.is_windows:
            _host._quit_activation = _host._current_activation() if user_exit is True else None


def register():
    global _host
    _main()
    if _host is None:
        try:
            create_owned_connection = records.browser_owner()   # ImportError where Fab's browser is not built.
        except ImportError:
            return False  # No producer installed: the cached initial state stays honestly unavailable.
        from . import fab_preferences, fab_provider, ui  # noqa: F401 - preload before any draw/pump can need them.
        _host = Host(create_owned_connection, state_root=ui.state_directory())  # Existing startup preparation only.
        from .fab_browser_signature import remember_at_startup
        remember_at_startup()   # macOS: the installed Chrome's version, the floor a Chrome may not go below.
        from .fab_browser_presence import missing
        missing()   # Starts finding Fab's browser off the main thread, so the panel knows before any Search.
        _startup_notice(_host)
    from bpy.app import handlers
    if _exit_pre not in handlers.exit_pre:
        handlers.exit_pre.append(handlers.persistent(_exit_pre))
    return True


def snapshot():
    return _host.snapshot() if _host is not None else records.initial()


def owner():
    _main()
    if _host is None or _host.closed:
        raise FabError('AUTH_REQUIRED')
    return _host


def pump():
    return _host.pump() if _host is not None else False


def busy():
    return _host.busy() if _host is not None else False


def needs_pump():
    """Keep Main's timer for a cached live/cleanup owner, without making idle service UI-busy."""
    return _host is not None and (_host.busy() or (_host.job is not None and _host.job.kind != 'agent')
                                  or _host.view['can_disconnect'] is True)


def unregister():
    global _host
    _main()
    if _host is not None:
        activation = _host._quit_activation
        disposition = CloseDisposition.QUIT
        from bpy.app import handlers
        if _exit_pre in handlers.exit_pre:
            handlers.exit_pre.remove(_exit_pre)
        if _host.driver.is_windows:
            _host._quit_activation = None
            if activation is None or activation is not _host._current_activation():
                disposition = CloseDisposition.CLEANUP
        _host.closed = True
        _host._close(disposition, activation=activation)
        if not _host.worker.join(10):
            raise RuntimeError('Fab browser cleanup remains pending; exact owner retained')
        _host.pump()
        if (_host.driver.connection is not None or _host.driver.partial is not None
                or _host.retired_import is not None or _host.active_import is not None):
            raise RuntimeError('Fab browser cleanup was not proved; exact owner retained')
        _host = None


@grant_guard.entry   # A person's action only: refused while agent code runs, so a script never drives the Fab worker.
def human(method, *args, **kwargs):
    """Main-thread action boundary: only closed reason codes reach cached public UI."""
    _main()
    try:
        return getattr(owner(), method)(*args, **kwargs)
    except Exception as error:
        if _host is not None:
            _host.view['reason_code'] = _reason(error)
            _host.dirty = True
        return None
