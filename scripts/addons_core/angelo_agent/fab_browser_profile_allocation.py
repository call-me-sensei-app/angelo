# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact POSIX Fab allocation and binding entry checks."""

from contextlib import contextmanager
import fcntl
import json
import os
import re
import stat
import uuid

from . import owned_paths, private_io, private_roots

BINDING = 'fab-browser-profile.json'
PROFILE_LOCK = '.angelo-fab-profile.lock'


class ProfileUnavailable(RuntimeError):
    def __init__(self, code, owner=None):
        self.code, self.owner = code, owner
        super().__init__(code)


def _replace_at(directory_fd, name, payload, *, allocation=None, pin=False):
    """Publish flushed metadata atomically; a pin always comes from the file we wrote."""
    temporary = '.fab-metadata-' + uuid.uuid4().hex
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory_fd)
    if allocation is not None:
        allocation.binding_fd = fd
    try:
        with os.fdopen(fd, 'wb', closefd=allocation is None and not pin) as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
    except BaseException:
        try:
            os.unlink(temporary, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
        finally:
            if pin:
                os.close(fd)
        raise
    return fd if pin else None


def parse_binding(payload, uid):
    try:
        row = json.loads(payload)
    except (ValueError, UnicodeError):
        raise ProfileUnavailable('PROFILE_METADATA_SHAPE') from None
    keys = {'version', 'uid', 'path', 'device', 'inode', 'token', 'state'}
    if (type(row) is not dict or set(row) != keys or type(row['version']) is not int or row['version'] != 1
            or type(row['uid']) is not int or row['uid'] != uid
            or any(type(row[k]) is not int or row[k] <= 0 for k in ('device', 'inode'))
            or type(row['path']) is not str or type(row['token']) is not str
            or not re.fullmatch('[0-9a-f]{32}', row['token'])
            or row['state'] not in ('pending', 'retained', 'cleanup_required')):
        raise ProfileUnavailable('PROFILE_METADATA_SHAPE')
    return row


def require_lease_entry(folder, name, expected):
    # Canonical lookup uses this volume's spelling rules, even if enumeration returns another spelling.
    try:
        named = os.stat(name, dir_fd=folder, follow_symlinks=False)
        current = named.st_dev, named.st_ino
    except FileNotFoundError:
        current = None
    if current != expected:
        raise private_io.PrivatePathRefused('PROFILE_LEASE_ENTRY_CHANGED', name)


@contextmanager
def checked_cleanup_binding(lease):
    """Verify the published cleanup row against the descriptor held since publication."""
    try:
        with lease.store._directory() as folder:
            if lease._cleanup_binding_fd is None:
                raise ProfileUnavailable('PROFILE_METADATA_CHANGED', lease)
            pinned = os.fstat(lease._cleanup_binding_fd)
            expected = pinned.st_dev, pinned.st_ino
            row, identity = lease.store._binding_entry(folder)
            if row is None or row != lease._row or row['state'] != 'cleanup_required' or identity != expected:
                raise ProfileUnavailable('PROFILE_METADATA_CHANGED', lease)
            require_lease_entry(folder, BINDING, expected)
            yield folder
    except (OSError, ProfileUnavailable):
        raise ProfileUnavailable('PROFILE_METADATA_CHANGED', lease) from None


def unlink_cleanup_binding(lease):
    """Remove the verified fixed entry from the metadata descriptor under the store lock."""
    with checked_cleanup_binding(lease) as folder:
        os.unlink(BINDING, dir_fd=folder)
        fd, lease._cleanup_binding_fd = lease._cleanup_binding_fd, None
        os.close(fd)


class ProfileAllocation:
    """Keep the original descriptor reachable even before privacy, marker and lock checks pass."""

    def __init__(self):
        self.opened = None
        self.marker_fd = None
        self.marker_close_uncertain = False
        self.binding_fd = None
        self.binding_close_uncertain = False
        self.lock_ready = False
        self.registry_attempted = False

    def create(self, lease, token):
        store = lease.store
        prefix = private_roots.FAB_BROWSER_PREFIX
        private_roots.declare(prefix, store.scratch)
        with private_io.fab_directory(store.scratch, identity=store.scratch_identity) as parent:
            try:
                self.opened = owned_paths.make_fab_directory(store.scratch, prefix, parent)
            except OSError as error:
                if not error.filename:
                    raise   # Nothing was made.
                self.opened = (error.filename, None)   # Made, its rollback unproved: kept with its owner.
                raise ProfileUnavailable('PROFILE_CREATION_INCOMPLETE', lease) from None
            native = self.opened is not None
            if not native:
                self.opened = private_io.make_fab_profile_fallback(store.scratch, parent, prefix)
            fd = self._adopt(lease)
            private_io.require_directory_at(parent, lease.path.name, lease.identity)
            private_io.require_fab_leaf(fd, os.fstat(fd), lease.path.name)
            owned_paths.require_writable(lease.path)
            self.marker_fd = self.create_entry(fd, private_roots.OWNER)
            payload = token.encode('ascii')
            if os.write(self.marker_fd, payload) != len(payload):
                raise ProfileUnavailable('PROFILE_CREATION_INCOMPLETE', lease)
            private_roots.mark_fab_profile(lease.identity, token)
            if not native:
                owned_paths.own_fab_directory(lease.path, lease.identity)   # Checked by _require_native_hold.

    def _adopt(self, lease):
        name, fd = self.opened
        if fd is None:   # A leaf whose native rollback failed: what is at its name now may not be what was made, and
            # nothing proves its identity, so it is never adopted or removed; the owner stays (Fab needs attention
            # until Angelo restarts). Review 16549a8fe9b / 9586101ad4b MUST 5, a stated limit made to fail closed.
            raise ProfileUnavailable('PROFILE_CREATION_INCOMPLETE', lease)
        if lease.identity is None:
            info = os.fstat(fd)
            lease.path, lease.identity = lease.store.scratch / name, (info.st_dev, info.st_ino)
        if not private_roots.adopt_fab_profile(lease.path, fd, lease.identity):
            raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED', lease)
        return fd

    @staticmethod
    def create_entry(directory, name):
        # O_EXCL establishes that we made it. Keep the file descriptor to pin it until admission or rollback.
        return os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)

    def close_marker(self):
        if self.marker_fd is None:
            return
        fd, self.marker_fd = self.marker_fd, None
        self.marker_close_uncertain = True
        os.close(fd)
        self.marker_close_uncertain = False

    def close_binding(self, lease):
        if self.binding_fd is None:
            return
        fd, self.binding_fd = self.binding_fd, None
        self.binding_close_uncertain = True
        try:
            os.close(fd)
        except OSError:
            raise ProfileUnavailable('PROFILE_METADATA_CLOSE_UNPROVED', lease) from None
        self.binding_close_uncertain = False

    def finish_checks(self, lease):
        self.lock_ready = True
        self._require_only_entries(self.opened[1], lease)

    def cancel(self, lease, program):
        """Undo only this attempt's metadata and the empty allocation under the store lock."""
        if self.binding_close_uncertain:
            raise ProfileUnavailable('PROFILE_METADATA_CLOSE_UNPROVED', lease)
        if lease._fd_uncertain or self.marker_close_uncertain:
            raise ProfileUnavailable('PROFILE_LOCK_CLOSE_UNPROVED', lease)
        store = lease.store
        try:
            with store._transaction():
                with store._directory() as folder:
                    binding_identity = self._binding_identity(folder, lease)
                prune = store._prepare_registry_prune(lease) if self.registry_attempted else None
                if not lease._profile_removed:
                    self._remove(lease, program)
                if not lease._profile_retired:
                    if not private_roots.retire_fab_profile(lease.path, lease.identity):
                        raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED', lease)
                    lease._profile_retired = True
                if prune is not None:
                    lease._prune_registry(prune)
                with store._directory() as folder:
                    self._remove_binding(folder, lease, binding_identity)
            self.close_binding(lease)
            self.close_marker()
            if lease._fd is not None:
                lease._release_lock()
            lease._released = True
            lease._allocation = None
        except private_io.PrivatePathRefused:
            raise ProfileUnavailable('PROFILE_CHANGED', lease) from None
        except (OSError, ValueError):
            raise ProfileUnavailable('PROFILE_REMOVE_UNPROVED', lease) from None

    def _binding_identity(self, folder, lease):
        try:
            row, identity = lease.store._binding_entry(folder)
        except ProfileUnavailable as error:
            raise ProfileUnavailable(error.code, lease) from None
        if row is None:
            return None
        if row == lease._row and self.binding_fd is not None:
            pinned = os.fstat(self.binding_fd)
            if (pinned.st_dev, pinned.st_ino) == identity:
                return identity
        raise ProfileUnavailable('PROFILE_METADATA_CHANGED', lease)

    def _remove_binding(self, folder, lease, identity):
        if self._binding_identity(folder, lease) != identity:
            raise ProfileUnavailable('PROFILE_METADATA_CHANGED', lease)
        try:
            require_lease_entry(folder, BINDING, identity)
        except private_io.PrivatePathRefused:
            raise ProfileUnavailable('PROFILE_METADATA_CHANGED', lease) from None
        if identity is not None:
            os.unlink(BINDING, dir_fd=folder)

    def _remove(self, lease, program):
        fd = self._adopt(lease)
        store, name = lease.store, lease.path.name
        owned_paths.require_writable(lease.path)
        if lease._fd is not None and not self.lock_ready:
            fcntl.flock(lease._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if self.lock_ready:
            lease.validate()
            if program is None:
                from .fab_browser_process import chrome_program
                program = chrome_program()
            lease._inactive(program)
        with private_io.fab_directory(store.scratch, identity=store.scratch_identity) as parent:
            info = os.fstat(fd)
            private_io._require_directory_identity(info, lease.identity, name)
            private_io.require_directory_at(parent, name, lease.identity)
            private_io.require_fab_leaf(fd, info, name)
            remaining = self._require_only_entries(fd, lease)
            if self.lock_ready:
                lease._require_native_hold(retry_allocation=True)
            elif not owned_paths.fab_directory_owned(lease.path, lease.identity):
                if (not owned_paths.own_fab_directory(lease.path, lease.identity) or
                        not owned_paths.fab_directory_owned(lease.path, lease.identity)):
                    raise ProfileUnavailable('PROFILE_PRIVACY_REGISTRATION_FAILED', lease)
            for entry, identity in remaining.items():
                require_lease_entry(fd, entry, identity)
                os.unlink(entry, dir_fd=fd)
                lease._removed_lease_entries.add(entry)
            private_io.require_directory_at(parent, name, lease.identity)
            os.rmdir(name, dir_fd=parent)  # A newly occupied directory refuses removal in the kernel.
            lease._profile_removed = True

    def _require_only_entries(self, fd, lease):
        entries = {private_roots.OWNER: self.marker_fd, PROFILE_LOCK: lease._fd}
        remaining = {}
        for entry, pinned in entries.items():
            if pinned is not None:
                info = os.fstat(pinned)
                identity = info.st_dev, info.st_ino
                if entry == PROFILE_LOCK and lease._lock_identity is None:
                    lease._lock_identity = identity
                if entry not in lease._removed_lease_entries:
                    if info.st_nlink != 1:
                        raise ProfileUnavailable('PROFILE_REMOVE_UNPROVED', lease)
                    remaining[entry] = identity
            require_lease_entry(fd, entry, remaining.get(entry))
        # Canonical lookups prove the devices above. Enumeration only needs the directory's inode numbers.
        unseen = {identity[1] for identity in remaining.values()}
        with os.scandir(fd) as entries:
            for entry in entries:
                inode = entry.inode()
                if inode not in unseen:
                    break
                unseen.remove(inode)
            else:
                if not unseen:
                    return remaining
        raise ProfileUnavailable('PROFILE_REMOVE_UNPROVED', lease)


LEASE_ENTRIES = private_roots.OWNER, PROFILE_LOCK
UNFINISHED = 'fab-sign-in-unfinished'   # A quit erased a sign-in the person had open: said once at the next launch.


def note_unfinished(store):
    """Leave the note for the next launch (best effort: True when written). Nothing of the sign-in is in it."""
    try:
        owned_paths.require_writable(store.directory)
        with store._directory() as folder:
            _replace_at(folder, UNFINISHED, b'1')
        return True
    except Exception:   # A note only, written at quit: never a reason a shutdown fails.
        return False


def take_unfinished(store):
    """Whether a quit left that note, which this read removes (so it is said once)."""
    try:
        owned_paths.require_writable(store.directory)
        with store._directory() as folder:
            os.unlink(UNFINISHED, dir_fd=folder)
        return True
    except (OSError, ValueError, ProfileUnavailable):
        return False


def _clear_profile_directory(folder, device, *, lease_entries=None):
    """Empty a checked directory through its descriptor, staying on the profile's filesystem."""
    for name in os.listdir(folder):
        entry = os.stat(name, dir_fd=folder, follow_symlinks=False)
        if lease_entries is not None:
            for reserved in LEASE_ENTRIES:
                require_lease_entry(folder, reserved, lease_entries.get(reserved))
            if (entry.st_dev, entry.st_ino) in lease_entries.values():
                continue
        if entry.st_dev != device:
            raise private_io.PrivatePathRefused('PROFILE_FILESYSTEM_CHANGED', name)
        if stat.S_ISDIR(entry.st_mode):
            identity = entry.st_dev, entry.st_ino
            with private_io.checked_directory_at(folder, name, identity) as child:
                _clear_profile_directory(child, device)
                private_io.require_directory_at(folder, name, identity)
                os.rmdir(name, dir_fd=folder)
        else:
            os.unlink(name, dir_fd=folder)


def own_profile(path, identity):
    """Pin a resumed lease's exact profile folder in C's Fab registry (``own_fab_directory``: the open directory of
    this identity), so Angelo's own writes into it and its retirement (``retire_owned_directory``, by identity) can
    prove it on macOS and Linux alike. Called under the lease's acquired lock. True outside the app (no guard)."""
    if owned_paths._GUARD is None or not owned_paths.FAB_NATIVE_HOLDS:
        return True
    # One checked native call: it opens the exact directory and records that descriptor, or records nothing. No second
    # reopen to confirm it, which could fail (EMFILE) after the record was made and leave it unowned (review MUST 1).
    return owned_paths.fab_directory_owned(path, identity) or owned_paths.own_fab_directory(path, identity)


def release_profile(identity):
    """A kept profile's per-process holds end with its lease, while it still holds the lease's lock (reviews
    b44c1731c16 and 91a73cd70ae MUST 1): the Python hold and C's record, both by exact identity (never a name), so
    another Angelo may purge it next without this process still pinning the folder. False when a close result is
    lost: the caller keeps the lease (and its lock) as the owner to retry. A resumed lease takes both again under
    its lock."""
    if not private_roots.drop_fab_hold(identity):
        return False
    if owned_paths._GUARD is None or not owned_paths.FAB_NATIVE_HOLDS:
        return True
    release = getattr(owned_paths._GUARD, 'release_owned_directory', None)
    return release is not None and release(*identity) is True
