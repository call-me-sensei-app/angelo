# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged same-folder output publication and paired PNG rollback for Pixel Art export."""

import os
import secrets
import threading
from contextlib import contextmanager

from . import bake_maps_encode, owned_paths, shared_replace, sibling_files


class RecoveryFailed(OSError):
    def __init__(self, outputs, failures):
        super().__init__("Pixel Art export recovery failed")   # i18n: RECOVERY_FAILED or CLEANUP_FAILED is shown.
        self.paths = tuple(dict.fromkeys((*outputs, *failures)))
        self.failures = failures


def _temporary(picked):
    path = os.path.join(os.path.dirname(picked.path), ".angelo-pixel-" + secrets.token_hex(8) + ".part")
    return sibling_files.beside(picked, path)


_RETIRE_FILES = getattr(owned_paths._GUARD, "retire_owned_files", None)
_OWNED_LOCK = threading.Lock()
_OWNED_IDENTITIES = set()


def _track_owned_identity(identity):
    if _RETIRE_FILES is not None and os.name != "nt" and identity is not None:
        with _OWNED_LOCK:
            _OWNED_IDENTITIES.add(identity)


def _reap_owned_identities():
    """Retire tracked Pixel Art native file records whose last link is gone in one native pass."""
    if _RETIRE_FILES is None or os.name == "nt":
        return
    with _OWNED_LOCK:
        if not _OWNED_IDENTITIES:
            return
        candidates = list(_OWNED_IDENTITIES)
    try:
        retired = _RETIRE_FILES(candidates)
    except (TypeError, ValueError, OverflowError):
        return
    if retired:
        with _OWNED_LOCK:
            _OWNED_IDENTITIES.difference_update(retired)


class _Output:
    """A same-folder temporary for staged outputs, or an exclusive destination for a new palette."""

    def __init__(self, destination, *, stage_new=False):
        self.destination = destination
        self.stage_new = stage_new
        self.part = None
        self.written = None
        self.published = False

    @contextmanager
    def prepare(self, picked):
        self.destination.verify()
        entry = _temporary(picked) if self.stage_new or self.destination.file is not None else self.destination
        descriptor, self.part = sibling_files.reserve(entry, picked)
        try:
            self.part.entry()
            owned_now = owned_paths.own(self.part.path)
            if owned_now:
                _track_owned_identity(self.part.identity)
            if not owned_now and not owned_paths.owned(self.part.path):
                raise PermissionError(self.part.path)
            self.part.entry()
            with os.fdopen(descriptor, "wb", closefd=False) as out:
                yield out
        finally:
            os.close(descriptor)
        self.written = self.part.entry()

    def verify_ready(self):
        self.written.verify()
        if self.stage_new or self.destination.file is not None:
            self.destination.verify()

    def publish(self, also_verify=None):
        def verify():
            if also_verify is not None:
                also_verify()
            self.verify_ready()

        if self.destination.file is None:
            if self.stage_new:
                try:
                    new_identity = shared_replace.publish_new(
                        self.part.path, self.destination.path, told=True, verify=verify)
                except FileExistsError as error:
                    raise sibling_files.EntryChanged(self.destination.path) from error
                if new_identity is not None:
                    _track_owned_identity(new_identity)
                    self.part = sibling_files.Reservation(
                        self.destination.path, self.destination.directory, new_identity)
                    self.written = self.part.entry()
            else:
                verify()
        else:
            shared_replace.replace(self.part.path, self.destination.path, told=True, verify=verify)
        self.published = True

    def installed(self):
        installed = sibling_files.Reservation(self.destination.path, self.destination.directory,
                                              self.part.identity).entry()
        given, written = installed.file, self.written.file
        if (given.mode, given.size, given.modified) != (written.mode, written.size, written.modified):
            raise sibling_files.EntryChanged(installed.path)
        return installed


def _copy_previous(picture, backup):
    """Keep a streaming before-image of the PNG while its palette is still to be published."""
    previous = picture.destination
    previous.verify()
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    source = shared_replace.open_shared(previous.path, flags=flags, nofollow=True)
    try:
        original = os.fdopen(source, "rb")
    except BaseException:
        os.close(source)
        raise
    with original, backup.prepare(previous) as out:
        info = os.fstat(original.fileno())
        if sibling_files.FileStamp.from_stat(info) != previous.file:
            raise sibling_files.EntryChanged(previous.path)
        remaining = info.st_size
        while remaining:
            chunk = original.read(min(remaining, bake_maps_encode.BAND_BYTES))
            if not chunk:
                raise sibling_files.EntryChanged(previous.path)
            out.write(chunk)
            remaining -= len(chunk)
        if original.read(1):
            raise sibling_files.EntryChanged(previous.path)
        if sibling_files.FileStamp.from_stat(os.fstat(original.fileno())) != previous.file:
            raise sibling_files.EntryChanged(previous.path)
        previous.verify()
        out.flush()
        if hasattr(os, "fchmod"):
            try:
                os.fchmod(out.fileno(), info.st_mode & 0o777)
            except OSError:
                pass
        if os.utime in os.supports_fd:
            try:
                os.utime(out.fileno(), ns=(info.st_atime_ns, info.st_mtime_ns))
            except OSError:
                pass


def _reconcile_staged_link(output, failures):
    """Reconcile destination and staging names if POSIX os.link succeeded before os.unlink failed (RC1-15)."""
    if (output is None or not output.stage_new or output.destination.file is not None
            or output.part is None or output.published):
        return False, False
    try:
        dest = sibling_files.observe(output.destination.path)
    except OSError as error:
        failures[output.destination.path] = error
        return False, False
    if (dest.directory != output.destination.directory or dest.file is None
            or dest.file.identity != output.part.identity):
        return False, False
    output.published = True
    dest_removed = False
    try:
        shared_replace.remove(dest.path, told=False, verify=dest.verify)
        dest_removed = True
    except OSError as error:
        failures[dest.path] = error
    try:
        staged = sibling_files.observe(output.part.path)
        if (staged.directory == output.part.directory and staged.file is not None
                and staged.file.identity == output.part.identity):
            shared_replace.remove(staged.path, told=False, verify=staged.verify)
    except OSError as error:
        failures[output.part.path] = error
    return True, dest_removed


def _discard(outputs):
    failures = {}
    for output in outputs:
        if output is not None and output.part is not None and not output.published:
            try:
                output.part.remove(output.written)
            except OSError as error:
                failures[output.part.path] = error
    return failures


def _restore(picture, palette, backup, published, *, was_owned):
    failures = {}
    rolled_back = False
    pic_reconciled = False
    if picture.published:
        try:
            # Refuse to restore or remove over somebody else's intervening edit at the PNG's name.
            published = published if published is not None else picture.installed()
            if picture.destination.file is None:
                shared_replace.remove(picture.destination.path, told=False, verify=published.verify)
                rolled_back = True
            elif backup is not None:
                def verify():
                    published.verify()
                    backup.written.verify()

                shared_replace.replace(backup.part.path, picture.destination.path, told=False, verify=verify)
                backup.published = True
                rolled_back = True
                if not was_owned:
                    try:
                        restored = sibling_files.observe(picture.destination.path)
                        if restored.file is not None and restored.file.identity == backup.part.identity:
                            owned_paths.disown(picture.destination.path)
                            with _OWNED_LOCK:
                                _OWNED_IDENTITIES.discard(backup.part.identity)
                    except OSError:
                        pass
            else:
                raise sibling_files.EntryChanged(picture.destination.path)
        except OSError as error:
            failures[picture.destination.path] = error
            if backup is not None and backup.part is not None:
                failures[backup.part.path] = error
                backup = None   # Keep the old bytes under their temporary name for manual recovery.
    else:
        pic_reconciled, rolled_back = _reconcile_staged_link(picture, failures)
    pal_reconciled, _pal_removed = _reconcile_staged_link(palette, failures)
    failures.update(_discard((None if pic_reconciled else picture, None if pal_reconciled else palette, backup)))
    return failures, rolled_back
