# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Worker checks for a real native allocation whose lease is refused before publication."""

from contextlib import ExitStack, contextmanager
import errno
import fcntl
from functools import partial
import os
from pathlib import Path
import sys
import threading
from unittest.mock import patch


class AdmittedConnection:
    """The native factory hands off and claims a real lease without spawning a browser."""

    login_mode = 'manual'
    _pid = None
    _closed = False

    def __init__(self, lease, program, _store, _stop, *, manual, startup_stop):
        assert manual and not startup_stop.is_set()
        self.lease = lease
        assert lease.claim(self, program) == lease.path

    def begin_login(self, _stop):
        pass

    def close(self, *, retain_profile):
        assert not retain_profile
        self._closed = True
        self.lease.finish_drained(self)


@contextmanager
def connection_driver(store, program, *, keep_failed_open=False):
    """``keep_failed_open``: the worker's immediate close of a failed open (fab_host_state.closed_now) is skipped, so
    the fixture reaches Disconnect's close of a kept owner with its own faults; that close is the same one, and the
    immediate close itself is checked where it is left to run (``metadata_failures``)."""
    from angelo_agent import fab_browser_connection, fab_browser_process, fab_host, fab_host_state

    factory = partial(fab_browser_connection.create_owned_connection, store=store)
    driver = fab_host.Driver(factory, None)
    with ExitStack() as stack:
        stack.enter_context(patch.object(fab_browser_connection, 'chrome_program', return_value=program))
        stack.enter_context(patch.object(fab_browser_process, 'chrome_program', return_value=program))
        start = stack.enter_context(patch.object(fab_browser_connection, '_open_profile_connection',
                                                 side_effect=AdmittedConnection))
        if keep_failed_open:
            kept = patch.object(fab_host_state, 'closed_now', side_effect=lambda owner, first=None: owner)
            stack.enter_context(kept)
        yield driver, start


def refused_connect(driver, program, start, *, reason='PROFILE_CREATION_INCOMPLETE', kept=True):
    """A Connect refused before publication. ``kept``: its exact owner is left for Disconnect (the immediate close was
    refused or skipped); otherwise the worker closed it at once and retired everything."""
    from angelo_agent import fab_browser_process, fab_browser_profile

    try:
        driver.connect(threading.Event(), False)
    except fab_browser_process.BrowserUnavailable as error:
        lease = error.owner
        assert error.reason == reason and driver.partial is (lease if kept else None)
        assert type(lease) is fab_browser_profile.ProfileLease and driver.connection is None
    else:
        raise AssertionError('Incomplete allocation reached Connect')
    start.assert_not_called()
    if not kept:
        assert lease._released and not lease.path.exists()
        return lease
    try:
        lease.claim(object(), program)
    except fab_browser_profile.ProfileUnavailable as error:
        assert error.code == 'PROFILE_BUSY' and error.owner is lease
    else:
        raise AssertionError('Incomplete allocation reached claim')
    return lease


def refused_close(driver, lease, code, *, shutdown=False):
    from angelo_agent import fab_browser_profile, fab_host

    try:
        driver.close(fab_host.CloseDisposition.QUIT if shutdown else fab_host.CloseDisposition.CLEANUP)
    except fab_browser_profile.ProfileUnavailable as error:
        assert error.owner is lease and error.code == code
    else:
        raise AssertionError('Cleanup proceeded without exact removal proof')
    assert driver.partial is lease and driver.cleanup_required


def check_native_hold(guard, lease, opened, directory_descriptors):
    from angelo_agent import private_roots

    path, identity, fd = opened
    assert (lease.path, lease.identity) == (path, identity)
    assert private_roots._held[identity].descriptor == fd and private_roots.alive(identity)
    assert guard.fab_directory_owned(str(path), *identity) is True
    descriptors = directory_descriptors(identity)
    assert len(descriptors) == 2 and fd in descriptors
    return descriptors


def check_retired(driver, store, lease, directory_descriptors):
    from angelo_agent import private_roots

    assert driver.partial is None and not driver.cleanup_required
    assert lease._released and not lease.path.exists() and store._binding() is None
    assert not private_roots.alive(lease.identity) and not directory_descriptors(lease.identity)
    for name in (private_roots.RETAINED_PROFILES, private_roots.LAST_GOOD):
        assert str(lease.path) not in private_roots.retained_profiles(store.directory, name)


def binding_write_refused(*, after_replace):
    from angelo_agent import fab_browser_profile

    replace = fab_browser_profile._replace_at

    def fail_binding(folder, name, payload, *, allocation=None):
        if allocation is None:
            return replace(folder, name, payload)
        if after_replace:
            replace(folder, name, payload, allocation=allocation)
        raise OSError(errno.EIO, 'Fixture binding write refused')

    return patch.object(fab_browser_profile, '_replace_at', side_effect=fail_binding)


def acl_refusal(store, guard, program, directory_descriptors, checks):
    from angelo_agent import fab_browser_privacy, fab_host, owned_paths, private_io
    from angelo_agent.fab_catalog import FabError

    # The leaf's foreign-grant rule: macOS's ACL entries, Linux's POSIX ACL write grants (private_io._fab_rules).
    rule = ((fab_browser_privacy, 'macos_foreign_grant') if sys.platform == 'darwin'
            else (private_io, 'linux_foreign_write'))
    real_acl = getattr(*rule)
    for acl_error in (False, True):
        allocations = []

        def allocate(parent, prefix, parent_fd):
            name, fd = guard.make_fab_directory(parent, prefix, parent_fd)
            info = os.fstat(fd)
            allocations.append((Path(parent) / name, (info.st_dev, info.st_ino), fd))
            return name, fd

        def refuse_leaf_acl(fd):
            info = os.fstat(fd)
            if allocations and (info.st_dev, info.st_ino) == allocations[0][1]:
                if acl_error:
                    raise OSError(errno.EIO, 'Fixture leaf ACL read failed')
                return True
            return real_acl(fd)

        with connection_driver(store, program) as (driver, start):
            with patch.object(owned_paths, '_MAKE_FAB_DIR', side_effect=allocate) as make, \
                 patch.object(*rule, side_effect=refuse_leaf_acl):
                lease = refused_connect(driver, program, start)
                descriptors = check_native_hold(guard, lease, allocations[0], directory_descriptors)
                assert store._binding() is None and not list(lease.path.iterdir())
                refused_close(driver, lease, 'PROFILE_REMOVE_UNPROVED' if acl_error else 'PROFILE_CHANGED')
                refused_close(driver, lease, 'PROFILE_REMOVE_UNPROVED' if acl_error else 'PROFILE_CHANGED',
                              shutdown=True)
                assert directory_descriptors(lease.identity) == descriptors
                try:
                    driver.connect(threading.Event(), False)
                except FabError as error:
                    assert error.code == 'UNAVAILABLE'
                else:
                    raise AssertionError('Connect bypassed the pending cleanup owner')
                make.assert_called_once()

            moved = lease.path.with_name(lease.path.name + '-moved')
            bystander = lease.path.with_name(lease.path.name + '-bystander')
            lease.path.rename(moved)
            lease.path.mkdir(mode=0o700)
            other_fd = os.open(lease.path, os.O_RDONLY | os.O_DIRECTORY)
            try:
                other = os.fstat(other_fd)
                refused_close(driver, lease, 'PROFILE_CHANGED')
                assert directory_descriptors(lease.identity) == descriptors and moved.is_dir()
                assert os.path.samestat(lease.path.stat(), other)
                lease.path.rename(bystander)
                moved.rename(lease.path)
                sentinel = lease.path / 'foreign-entry'
                sentinel.write_bytes(b'fixture')
                refused_close(driver, lease, 'PROFILE_REMOVE_UNPROVED')
                assert sentinel.read_bytes() == b'fixture' and directory_descriptors(lease.identity) == descriptors
                sentinel.unlink()
                driver.close(fab_host.CloseDisposition.QUIT if acl_error else fab_host.CloseDisposition.CLEANUP)
                check_retired(driver, store, lease, directory_descriptors)
                assert os.path.samestat(bystander.stat(), other)
                assert os.path.samestat(os.fstat(other_fd), other)
            finally:
                os.close(other_fd)
                if bystander.is_dir():
                    bystander.rmdir()

            result = driver.connect(threading.Event(), False)
            assert result['status'] == 'sign_in_required' and driver.connection.lease.path != lease.path
            start.assert_called_once()
            admitted = driver.connection.lease
            driver.close()
            check_retired(driver, store, admitted, directory_descriptors)
    checks['native_leaf_acl_refusal_preserves_exact_disconnect_owner'] = True
    checks['unadmitted_replacement_and_occupied_allocation_survive'] = True
    checks['native_leaf_acl_cleanup_allows_next_connect'] = True


def metadata_failures(store, program, directory_descriptors, checks):
    from angelo_agent import fab_browser_profile, fab_host, private_roots
    from angelo_agent.fab_browser_profile_allocation import ProfileAllocation

    open_entry, write, flock = ProfileAllocation.create_entry, os.write, fcntl.flock
    for failure in ('marker_open', 'marker_write', 'lock_open', 'lock_acquire',
                    'binding_before_replace', 'binding_after_replace'):
        def create_entry(fd, name):
            if ((failure == 'marker_open' and name == private_roots.OWNER) or
                    (failure == 'lock_open' and name == fab_browser_profile.PROFILE_LOCK)):
                raise OSError(errno.EIO, 'Fixture entry open refused')
            return open_entry(fd, name)

        def fail_lease_lock(fd, flags):
            owner = store._metadata_partial_owner
            if owner is not None and owner._fd == fd:
                raise BlockingIOError(errno.EWOULDBLOCK, 'Fixture lease lock was busy')
            return flock(fd, flags)

        with connection_driver(store, program) as (driver, start):
            with ExitStack() as faults:
                if failure == 'marker_write':
                    faults.enter_context(patch.object(os, 'write', side_effect=lambda fd, data: write(fd, data[:1])))
                elif failure == 'lock_acquire':
                    faults.enter_context(patch.object(fcntl, 'flock', side_effect=fail_lease_lock))
                elif failure.startswith('binding_'):
                    faults.enter_context(binding_write_refused(after_replace=failure == 'binding_after_replace'))
                else:
                    faults.enter_context(patch.object(ProfileAllocation, 'create_entry', side_effect=create_entry))
                # The worker closes the failed open at once, under the same fault. Only a busy lease lock refuses
                # that close (rollback must hold the lock first), so its owner is kept for Disconnect.
                kept = failure == 'lock_acquire'
                lease = refused_connect(driver, program, start, kept=kept)
            if kept:
                assert private_roots.alive(lease.identity) and len(directory_descriptors(lease.identity)) == 2
                assert store._binding() is None
                driver.close(fab_host.CloseDisposition.QUIT)
            check_retired(driver, store, lease, directory_descriptors)
    checks['unpublished_metadata_failures_close_at_once_or_keep_exact_shutdown_owner'] = True


def transaction_close_error(store, guard, program, directory_descriptors, checks):
    from angelo_agent.fab_catalog import FabError

    # The connections-lock close really succeeds in this fixture, but the store cannot prove that.
    store = type(store)(store.directory / 'transaction-close-fixture', scratch=store.scratch)
    real_close, real_fstat = os.close, os.fstat
    lock = store.directory / 'connections.lock'
    sentinel = os.open(store.directory, os.O_RDONLY | os.O_DIRECTORY)
    reused = None

    def close_then_report_error(fd):
        nonlocal reused
        owner = store._metadata_partial_owner
        if reused is None and owner is not None and os.path.samestat(real_fstat(fd), lock.stat()):
            assert owner._allocation is not None and owner._unpublished
            real_close(fd)
            reused = fcntl.fcntl(sentinel, fcntl.F_DUPFD_CLOEXEC, fd)
            assert reused == fd
            raise OSError(errno.EIO, 'Fixture connections lock closed before reporting error')
        real_close(fd)

    def verify_access(operation, fd):
        assert fd != reused, 'Cleanup touched the reused connections-lock descriptor number'
        return operation(fd)

    try:
        with connection_driver(store, program) as (driver, start):
            with patch.object(os, 'close', side_effect=close_then_report_error):
                lease = refused_connect(driver, program, start, reason='PROFILE_METADATA_CLOSE_UNPROVED')
            assert reused is not None and store._metadata_uncertain and store._metadata_partial_owner is lease
            assert lease._allocation is not None and lease._unpublished and lease._browser is None
            name, fd = lease._allocation.opened
            descriptors = check_native_hold(guard, lease, (store.scratch / name, lease.identity, fd),
                                            directory_descriptors)
            assert store._binding() == lease._row
            with patch.object(os, 'close', side_effect=partial(verify_access, real_close)), \
                 patch.object(os, 'fstat', side_effect=partial(verify_access, real_fstat)):
                refused_close(driver, lease, 'PROFILE_METADATA_CLOSE_UNPROVED')
                refused_close(driver, lease, 'PROFILE_METADATA_CLOSE_UNPROVED', shutdown=True)
                try:
                    driver.connect(threading.Event(), False)
                except FabError as error:
                    assert error.code == 'UNAVAILABLE'
                else:
                    raise AssertionError('Connect bypassed the uncertain metadata close owner')
            assert os.path.samestat(real_fstat(sentinel), real_fstat(reused))
            assert directory_descriptors(lease.identity) == descriptors and lease.path.is_dir()
            assert store._binding() == lease._row
            start.assert_not_called()
    finally:
        if reused is not None:
            real_close(reused)
        real_close(sentinel)
    checks['uncertain_transaction_close_keeps_allocation_unclaimable_and_preserves_reused_fd'] = True


def binding_replacement(store, program, directory_descriptors, checks):
    from angelo_agent.fab_browser_profile import BINDING

    binding = store.directory / BINDING
    saved = store.directory / 'fixture-original-binding'
    for same_row in (False, True):
        with connection_driver(store, program, keep_failed_open=True) as (driver, start):
            with binding_write_refused(after_replace=True):
                lease = refused_connect(driver, program, start)
            original = binding.stat()
            prune = lease._prune_registry
            read_binding = store._binding_entry
            replacement_row = dict(lease._row) if same_row else dict(lease._row, state='retained')

            def replace_binding():
                assert lease._profile_removed and lease._profile_retired
                binding.rename(saved)
                store._write(replacement_row)

            def prune_then_replace(plan):
                prune(plan)
                if not same_row:
                    replace_binding()

            def replace_after_final_read(folder):
                entry = read_binding(folder)
                if same_row and lease._profile_retired:
                    replace_binding()
                return entry

            with patch.object(lease, '_prune_registry', side_effect=prune_then_replace) as pruned, \
                 patch.object(store, '_binding_entry', side_effect=replace_after_final_read):
                refused_close(driver, lease, 'PROFILE_METADATA_CHANGED')
            pruned.assert_called_once()
            replacement = binding.stat()
            assert not os.path.samestat(replacement, original) and os.path.samestat(saved.stat(), original)
            assert store._binding() == replacement_row and lease._allocation is not None and not lease._released
            refused_close(driver, lease, 'PROFILE_METADATA_CHANGED', shutdown=True)
            assert os.path.samestat(binding.stat(), replacement)
            saved.replace(binding)
            driver.close()
            check_retired(driver, store, lease, directory_descriptors)
    checks['unpublished_rollback_preserves_replacement_binding_and_allows_exact_retry'] = True


def populated_allocation(store, program, directory_descriptors, checks):
    with connection_driver(store, program, keep_failed_open=True) as (driver, start):
        with binding_write_refused(after_replace=False):
            lease = refused_connect(driver, program, start)
        allocation_fd = lease._allocation.opened[1]
        pinned = {os.fstat(fd).st_ino for fd in (lease._allocation.marker_fd, lease._fd)}
        extras = [lease.path / f'fixture-entry-{index}' for index in range(24)]
        for extra in extras:
            extra.write_bytes(b'fixture')
        scandir, listdir = os.scandir, os.listdir
        observed = []

        @contextmanager
        def track_entries():
            def observe(entries):
                for entry in entries:
                    inode = entry.inode()
                    observed.append(inode)
                    yield entry
                    if inode not in pinned:
                        raise AssertionError('Cleanup requested another entry after observing excess content')

            with scandir(allocation_fd) as entries:
                yield observe(entries)

        def reject_listdir(folder):
            assert folder != allocation_fd, 'Cleanup tried to materialize all allocation entries'
            return listdir(folder)

        with patch.object(os, 'scandir', side_effect=lambda fd: track_entries() if fd == allocation_fd else scandir(fd)), \
             patch.object(os, 'listdir', side_effect=reject_listdir):
            refused_close(driver, lease, 'PROFILE_REMOVE_UNPROVED')
        assert observed and observed[-1] not in pinned and len(observed) <= len(pinned) + 1
        assert not lease._removed_lease_entries and not lease._profile_removed
        assert all(extra.read_bytes() == b'fixture' for extra in extras)
        for extra in extras:
            extra.unlink()
        driver.close()
        check_retired(driver, store, lease, directory_descriptors)
    checks['unpublished_rollback_stops_inspection_at_first_unexpected_entry'] = True
