# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Private Windows browser profile retention using the shared privacy registry and connection lock."""
import ctypes
from contextlib import contextmanager
from pathlib import Path
import time
import uuid

from . import fab_browser_profile_finish_windows as finish, private_profile_registry, private_roots, storage, win32_replace
from .child_process import ChildProcess
from .fab_browser_profile_metadata_windows import ProfileUnavailable, _ProfileBinding, check_binding_shape, read_binding
from .fab_browser_profile_metadata_windows import _retain, read_registry_copy
from .fab_browser_windows_store_setup import _PinnedRoot, _SetupRoots

BINDING = 'fab-browser-profile-windows.json'
PROFILE_LOCK = '.angelo-fab-profile.lock'
OWNER_MARKER = '.angelo-fab-profile-owner'


class WindowsProfileStore:
    """One Windows binding and the held directories the worker uses for profile metadata."""
    def __init__(self, directory=None, scratch=None, *, _root_factory=None):
        self.directory = self.binding_directory = self.scratch = None
        self._factory = _PinnedRoot if _root_factory is None else _root_factory
        self._metadata = self._scratch = self._partial = None
        self._setup = self._global_context = None
        self._handles = []
        self._registry_replace = win32_replace.CheckedReplace()
        self._uncertain = False
        self._closed = self._close_failed = False
        self._ready = False
        try:
            self.directory = Path(directory) if directory is not None else storage.connection_directory()
            scratch_parent = Path(scratch) if scratch is not None else storage.data_directory() / private_roots.SCRATCH
            roots = _SetupRoots.__new__(_SetupRoots)
            if type(roots) is not _SetupRoots or getattr(roots, '_store_owner', None) is not None:
                raise ProfileUnavailable('PROFILE_STORE_OWNER_REQUIRED', owner=self)
            self._setup = roots  # Before setup can acquire native parents/roots or lose its return.
            _SetupRoots.__init__(roots, self.directory, scratch_parent)
            self._adopt_setup(roots)
            private_roots.declare(private_roots.FAB_BROWSER_PREFIX, self.scratch)
            with self._transaction():
                self._setup.refuse_legacy(reader=self._registry_reader)
            self._ready = True
        except BaseException as error:
            if self._setup is not None:
                self._adopt_setup(self._setup)
            _retain(error, self)
            raise

    def _adopt_setup(self, roots):
        # Adopt the published objects, never reopened names or recreated roots.
        roots._store_owner = self
        self._metadata, self._scratch = roots._metadata, roots._scratch
        self.directory, self.binding_directory, self.scratch = roots.directory, roots.binding_directory, roots.scratch

    def _current(self):
        if self._closed:
            raise ProfileUnavailable('PROFILE_STORE_CLOSED', owner=self)
        if self._close_failed:
            raise ProfileUnavailable('PROFILE_STORE_CLOSE_UNPROVED', owner=self)
        if self._uncertain or self._registry_replace.uncertain:
            raise ProfileUnavailable('PROFILE_METADATA_CLOSE_UNPROVED', owner=self._partial or self)
        if self._setup is None or self._setup._store_owner is not self:
            raise ProfileUnavailable('PROFILE_STORE_OWNER_REQUIRED', owner=self)
        self._setup.verify()

    @contextmanager
    def _file(self, root, name, *, create=False, write=False, shared=False, private=True, observe=False, delete=True):
        output = ctypes.c_void_p()
        self._handles.append((root, output))  # Publish before native open/return allocation can fail.
        primary = None
        try:
            opened = root._api.file_into(root._handles[-1], name, root._sid, output,
                                         create=create, write=write, shared=shared,
                                         delete=delete and private and not observe and name != 'connections.lock',
                                         share_delete=observe)
            if opened and private:
                root._api.file_identity(output, root._sid)
            yield output if opened else None
        except BaseException as error:
            primary = error
            _retain(error, self._partial or self)
            raise
        finally:
            try:
                root._api.known()
                if output.value is not None:
                    root._api.close(output)
                self._handles.remove((root, output))
            except BaseException as cleanup:
                self._uncertain = True
                if primary is None:
                    _retain(cleanup, self._partial or self)
                    raise
                # Preserve cancellation/the operation's original exception; also publish cleanup uncertainty.
                _retain(primary, self._partial or self)
                primary.cleanup_error = cleanup

    @contextmanager
    def _transaction(self):
        from .connections import metadata_lock
        self._current()
        context = metadata_lock(self.directory)
        self._global_context = context
        primary = None
        try:
            with context:
                try:
                    with self._private_transaction():
                        yield
                except BaseException as error:
                    primary = error
                    raise
        except BaseException as error:
            if error is not primary:
                self._uncertain = True
                if primary is not None:
                    primary.cleanup_error = error
                    _retain(primary, self._partial or self)
                    raise primary from error
            _retain(error, self._partial or self)
            raise
        finally:
            if not self._uncertain:
                self._global_context = None

    @contextmanager
    def _private_transaction(self):
        self._current()
        with self._file(self._metadata, 'connections.lock', write=True, shared=True) as handle:
            if handle is None:
                with self._file(self._metadata, 'connections.lock', create=True, write=True, shared=True) as made:
                    if made is None:
                        raise ProfileUnavailable('PROFILE_BUSY', owner=self)
                    self._metadata._api.lock_first_byte(made)
                    self._current()
                    yield
            else:
                self._metadata._api.lock_first_byte(handle)
                self._current()
                yield

    def _binding(self, handle=None):
        if handle is None:
            self._current()
            with self._file(self._metadata, BINDING, observe=True) as opened:
                return self._binding(opened) if opened is not None else None
        return read_binding(self._metadata, self.scratch, handle, private_roots.FAB_BROWSER_PREFIX)

    def _registry_writer(self, name, payload):
        self._current()
        private_profile_registry.write_windows_copy(self.directory, name, payload, self._registry_replace)

    def _registry_reader(self, name):
        self._current()
        global_store = self._setup._parents[0]
        with self._file(global_store, name, private=False) as handle:
            if handle is None:
                raise FileNotFoundError(name)
            return read_registry_copy(global_store._api, handle, private_roots.RETAINED_LIMIT)

    def _remember(self, path):
        if not private_roots.remember_profiles(self.directory, [{'native_profile': str(path)}], locked=True,
                                               reader=self._registry_reader, writer=self._registry_writer):
            raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED', owner=self._partial or self)

    def _require_registered_profile(self, path):
        for name in (private_profile_registry.RETAINED_PROFILES, private_profile_registry.LAST_GOOD):
            try:
                saved = private_profile_registry._read_profiles(self.directory, name, self._registry_reader)
            except OSError as error:
                raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED', owner=self._partial) from error
            if saved is None or str(path) not in saved:
                raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED', owner=self._partial)

    def create(self):
        if not self._ready:
            raise ProfileUnavailable('PROFILE_STORE_SETUP_UNAVAILABLE', owner=self)
        with self._transaction():
            self._require_idle()
            if self._binding() is not None:
                raise ProfileUnavailable('PROFILE_EXISTS')
            finish.require_no_finish(self)
            token = uuid.uuid4().hex
            lease = WindowsProfileLease.__new__(WindowsProfileLease)
            lease._initialize(self, token)
            self._partial = lease  # Before native acquisition.
            try:
                lease._open(create=True)
                lease._binding.publish(lease._row)
                self._remember(lease.path)
                return lease
            except BaseException as error:
                _retain(error, lease)
                raise

    def _require_idle(self):
        if self._partial is not None and not self._partial._released:
            raise ProfileUnavailable('PROFILE_LEASE_STILL_OWNED', owner=self._partial)

    def resume(self):
        return self._resume()

    def resume_expected(self, expected):
        """Reopen only this detached retained row under the existing metadata transaction."""
        check_binding_shape(expected)
        if expected['state'] != 'retained':
            raise ProfileUnavailable('PROFILE_METADATA_SHAPE')
        return self._resume(dict(expected))

    def _resume(self, expected=None):
        if not self._ready:
            raise ProfileUnavailable('PROFILE_STORE_SETUP_UNAVAILABLE', owner=self)
        with self._transaction():
            self._require_idle()
            try:
                row = self._binding()
            except ProfileUnavailable as error:
                if error.code != 'PROFILE_METADATA_SHAPE':
                    raise
                raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED', owner=self) from error
            if row is None:
                finish.require_no_finish(self)
                raise ProfileUnavailable('PROFILE_MISSING')
            if expected is not None and row != expected:
                raise ProfileUnavailable('PROFILE_CHANGED')
            previous = self._partial
            if row['state'] != 'retained':
                raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')
            if previous is not None:
                # A renewed cold reservation needs its own published witness before another admission.
                if previous._row != row or previous._reserved_attempt is not None or previous._legacy_recovery:
                    raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')
                previous._binding.check(row)
            elif row['version'] == 1 and expected is not None:
                # The explicit manual handoff still requires its own live Store.
                raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED')
            lease = WindowsProfileLease.__new__(WindowsProfileLease)
            lease._initialize(self, row['token'], row, binding=previous._binding if previous else None)
            lease._cold_unadmitted = previous is None
            self._partial = lease  # The old owner stays published until the handoff is reachable here.
            try:
                if lease._cold_unadmitted:
                    if row['version'] == 1:
                        finish.admit_legacy(self, lease)
                    else:
                        finish.admit_finish(self, lease)
                else:
                    lease._open(create=False)
                    lease._transition('pending')
            except BaseException as error:
                _retain(error, lease)
                raise
        lease._cold_unadmitted = False  # Only after both admission locks have settled.
        return lease

    def close(self):
        if self._closed:
            return
        if self._close_failed:
            raise ProfileUnavailable('PROFILE_STORE_CLOSE_UNPROVED', owner=self)
        if self._uncertain or self._registry_replace.uncertain:
            raise ProfileUnavailable('PROFILE_METADATA_CLOSE_UNPROVED', owner=self)
        if self._partial is not None and (type(self._partial) is not WindowsProfileLease or not self._partial._released):
            raise ProfileUnavailable('PROFILE_LEASE_STILL_OWNED', owner=self._partial)
        try:
            if self._partial is not None and self._partial._row['state'] == 'retained':
                if not self._partial._cold_unadmitted:
                    finish.close_retained_binding(self, self._partial)
            if self._setup is not None:
                if self._setup._store_owner is not self:
                    raise ProfileUnavailable('PROFILE_STORE_OWNER_REQUIRED', owner=self)
                self._setup.release()
        except BaseException as error:
            self._close_failed = True
            _retain(error, self)
            raise
        self._closed = True


class WindowsProfileLease:
    def _initialize(self, store, token, row=None, *, binding=None):
        self.store, self.generation = store, token
        self.path = store.scratch / (private_roots.FAB_BROWSER_PREFIX + token)
        self.identity = None
        self._root = self._browser = None
        self._binding = _ProfileBinding(store, BINDING) if binding is None else binding
        self._handles = []
        self._lock_identity = self._marker_identity = None
        self._released = False
        self._cold_unadmitted, self._reserved_attempt = False, None
        self._legacy_recovery = False
        self._root_released = self._profile_removed = self._purging = False
        self._row = dict(row) if row is not None else None

    def _hold(self, name, *, create, write=False):
        handle = ctypes.c_void_p()
        self._handles.append(handle)
        api = self._root._api
        if not api.file_into(self._root._handles[-1], name, self._root._sid, handle,
                             create=create, write=write, shared=name == PROFILE_LOCK, delete=False):
            raise ProfileUnavailable('PROFILE_MARKER_OR_LOCK_MISSING', owner=self)
        identity = api.file_identity(handle, self._root._sid)
        return handle, identity

    def _open(self, *, create):
        self._root = self.store._factory.__new__(self.store._factory)
        self.store._factory.__init__(self._root, self.path, create=create)
        identity = self._root.identity
        if self._row is None:
            self._row = dict(version=1, sid=self._root._sid, path=str(self.path), volume=identity[0],
                             file_id=identity[1].hex(), token=self.generation, state='pending')
        elif (identity != (self._row['volume'], bytes.fromhex(self._row['file_id'])) or
                str(self._root.path) != self._row['path']):
            raise ProfileUnavailable('PROFILE_CHANGED', owner=self)
        self.identity = identity
        lock, lock_identity = self._hold(PROFILE_LOCK, create=create, write=True)
        self._root._api.lock_first_byte(lock)
        marker, marker_identity = self._hold(OWNER_MARKER, create=create, write=create)
        if self._lock_identity is None:
            self._lock_identity, self._marker_identity = lock_identity, marker_identity
        if create:
            self._root._api.write(marker, self.generation.encode('ascii'))
            self._root._api.rewind(marker)
        if self._root._api.read(marker, 65) != self.generation.encode('ascii'):
            raise ProfileUnavailable('PROFILE_MARKER_CHANGED', owner=self)
        self.verify()

    def verify(self):
        if self._released or self._root is None or self.identity is None:
            raise ProfileUnavailable('PROFILE_UNAVAILABLE', owner=self)
        self.store._current()
        self._root.verify()
        if self._root.identity != self.identity or self._root._sid != self._row['sid'] or len(self._handles) != 2:
            raise ProfileUnavailable('PROFILE_CHANGED', owner=self)
        for handle, expected in zip(self._handles, (self._lock_identity, self._marker_identity)):
            if self._root._api.file_identity(handle, self._root._sid) != expected:
                raise ProfileUnavailable('PROFILE_CHANGED', owner=self)
        marker = self._handles[1]
        if self._root._api.file_information(marker)[1] != 32:
            raise ProfileUnavailable('PROFILE_MARKER_CHANGED', owner=self)
        self._root._api.rewind(marker)
        if self._root._api.read(marker, 65) != self.generation.encode('ascii'):
            raise ProfileUnavailable('PROFILE_MARKER_CHANGED', owner=self)
        return True

    def claim(self, browser):
        from .fab_browser_process_windows import WindowsBrowserProcess
        self.verify()
        if type(browser) is not WindowsBrowserProcess or self._browser is not None:
            raise ProfileUnavailable('PROFILE_BUSY', owner=self)
        if getattr(browser, '_profile_lease', None) is not self:
            raise ProfileUnavailable('PROFILE_BROWSER_BINDING_UNPROVED', owner=self)
        if self.store._partial is not self or self._cold_unadmitted or self._row['state'] != 'pending':
            raise ProfileUnavailable('PROFILE_METADATA_OWNER_REQUIRED', owner=self)
        self._binding.check(self._row)
        self._inactive_observation(require_absent=self._legacy_recovery)
        # This does not prove arbitrary external inactivity. DRV must additionally establish exact initial
        # retained-Job/CDP/path ownership after spawn before any account/approval or retained reuse is accepted.
        self._browser = browser
        return self.path

    def _inactive_observation(self, *, require_absent=False):
        if self._root._api.observed_busy(self.path):
            raise ProfileUnavailable('PROFILE_IN_USE', owner=self)
        # Chrome holds its own lockfile GENERIC_WRITE/FILE_SHARE_READ/DELETE_ON_CLOSE. A nonmutating
        # held-relative read+DELETE open conflicts with that live owner. Never create its lockfile/mutex,
        # retry a sharing violation, notify another browser, or treat absence as a future inactivity guarantee.
        with self.store._file(self._root, 'lockfile') as handle:
            if require_absent and handle is not None:
                raise ProfileUnavailable('PROFILE_IN_USE', owner=self)

    def _release_files(self):
        api = self._root._api
        api.known()
        while self._handles:
            api.close(self._handles[-1])
            self._handles.pop()

    def finish_drained(self, browser, *, retain=False):
        from .fab_browser_process_windows import WindowsBrowserProcess
        if (type(retain) is not bool or type(browser) is not WindowsBrowserProcess or self._browser is not browser or
                getattr(browser, '_profile_lease', None) is not self or browser._closed is not True or
                browser._pipes is not None or type(browser._process) is not ChildProcess or browser._drained is not True):
            raise ProfileUnavailable('PROFILE_DRAIN_UNPROVED', owner=self)
        if retain and browser._retention_revoked is not False:
            raise ProfileUnavailable('PROFILE_RETENTION_POLICY', owner=self)
        self._finish(retain, cold=retain and browser._manual_login is False)

    def _transition(self, state, *, cold=False):
        updated = dict(self._row, state=state, version=2 if cold else 1)
        updated.pop('finish_attempt', None)
        if cold:
            updated['finish_attempt'] = uuid.uuid4().hex
            if updated['finish_attempt'] == self._reserved_attempt:
                raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED', owner=self)
        self._binding.transition(self._row, updated)
        self._row = updated
        self._binding.check(updated)

    def _finish(self, retain, *, cold=False, unspawned=False):
        if self._released or self.store._partial is not self or self._row is None:
            raise ProfileUnavailable('PROFILE_METADATA_OWNER_REQUIRED', owner=self)
        # Generic cleanup of a cold reservation must keep the profile and both registry copies intact.
        if not retain and (self._reserved_attempt is not None or self._legacy_recovery) and not self._purging:
            raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED', owner=self)
        with self.store._transaction():
            self._binding.check(self._row)
            state = self._row['state']
            # A same-Store admission can fail before writing pending. Its
            # pre-spawn cleanup still requires the new lease's verified root.
            starting = state == 'pending' or (state == 'retained' and not retain and not self._root_released)
            if starting:
                self.verify()
            elif state != 'cleanup_required' and not (state == 'retained' and retain and self._root_released):
                raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED', owner=self)
            if unspawned:
                finish.check_unspawned_reservation(self)
            if retain:
                if self._purging:
                    raise ProfileUnavailable('PROFILE_RETENTION_POLICY', owner=self)
            else:
                # The binding pin cannot reacquire authority over a released profile root.
                if self._root_released:
                    raise ProfileUnavailable('PROFILE_RECOVERY_REQUIRED', owner=self)
                self._purging = True
                try:
                    prune_registry = private_roots.prepare_profile_prune(
                        self.store.directory, self.path, reader=self.store._registry_reader,
                        writer=self.store._registry_writer)
                except private_roots.RetainedUnknown:
                    raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED', owner=self) from None
            if starting:
                self._transition('cleanup_required')
            elif not retain:
                self._binding.check(self._row)
            if not self._profile_removed:
                self._release_files()
            if retain:
                if not self._root_released:
                    self._root.release()
                    self._root_released = True
                if state != 'retained':
                    self._transition('retained', cold=cold)
                self._binding.retain()
            else:
                if not self._profile_removed:
                    self._root.remove(time.monotonic() + 5)
                    self._profile_removed = True
                self._binding.check(self._row)
                try:
                    prune_registry()
                except OSError as error:
                    raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED', owner=self) from error
                self._binding.check(self._row)
                self.store._metadata._api.mark_binding_delete(self._binding.handle)
                self._binding.close()
                if self.store._binding() is not None:
                    raise ProfileUnavailable('PROFILE_METADATA_CHANGED', owner=self)
        self._browser, self._released = None, True

    def abort_claim_before_spawn(self, browser):
        from .fab_browser_process_windows import WindowsBrowserProcess
        if (type(browser) is not WindowsBrowserProcess or self._browser is not browser or
                getattr(browser, '_profile_lease', None) is not self or
                getattr(browser, '_spawn_attempted', None) is not False or browser._process is not None or
                browser._closed is not True or browser._pipes is not None):
            raise ProfileUnavailable('PROFILE_PRE_SPAWN_UNPROVED', owner=self)
        self._cancel_before_spawn()

    def cancel_pending(self):
        if self._browser is not None:
            raise ProfileUnavailable('PROFILE_BUSY', owner=self)
        self._cancel_before_spawn()

    def _cancel_before_spawn(self):
        if self._reserved_attempt is not None or self._legacy_recovery:
            self._finish(True, cold=not self._legacy_recovery, unspawned=True)
            return
        if self._cold_unadmitted:
            finish.release_unadmitted(self)
            return
        # Definitely pre-spawn only. A claimed/failed native launch belongs to its browser cleanup owner.
        if self._row is not None and self._row['state'] in ('pending', 'retained') and not self._root_released:
            self.verify()
            self._inactive_observation()
        self._finish(False)

    def close(self):
        if self._released:
            return
        if self._browser is not None:
            self._browser.close()  # Stop never skips the existing independent pipe/Job drain.
            return
        self.cancel_pending()
