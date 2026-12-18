# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Carry the engine read-back's byte witness to the workspace or file browser publication."""

import errno
import hashlib
import os
import stat
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import anchored_windows, change_clock, checkpoint_filesystem as cf
from . import job_output_links, owned_paths
from .engine_export_errors import ExportFailure, diagnostic
from .job_outputs import Staging


@dataclass
class _ReadbackReceipt:
    started: bool = False
    digest: bytes | None = None
    hold: ExitStack | None = None
    payload: tuple | None = None

    def require_digest(self):
        if self.digest is None:
            raise ExportFailure("readback_changed")
        return self.digest


_readback_receipts = {}


@contextmanager
def _readback_receipt(path, *, hold=None):
    # Both routes pass the scratch name to export(). The chat and web share a staging
    # interface, so the receipt belongs to that private name for the life of its stage.
    if path in _readback_receipts:
        raise ValueError("The export scratch file already has a read-back receipt")
    receipt = _ReadbackReceipt(hold=hold)
    _readback_receipts[path] = receipt
    try:
        yield receipt
    finally:
        del _readback_receipts[path]


class StagedExport(Staging):
    """A single-file exporter writes in private scratch and publishes through the workspace anchor."""

    def create(self):
        from . import private_roots
        super().create()
        try:
            root = self._chain.enter_context(private_roots.TemporaryDirectory("angelo-preflight-"))
            self.writer = Path(root).resolve(strict=True)
            self._readback = self._chain.enter_context(_readback_receipt(self.writer / self.output.name))
            return self
        except BaseException:
            self.discard()
            raise

    def publish_file(self, main):
        owned_paths.entry_name(main)
        self.verify()
        owned_paths.require_writable(self.path / main)
        owned_paths.require_writable(self.writer / main)
        digest = self._readback.require_digest() if self._readback.started else None
        with cf._private_directory(self.writer) as source:
            _publish_new(source, main, self.folder, main)
            cf.remove_entry(source, main)   # The workspace stage requires single-link payloads.
        if digest is None:   # Web exports compare a snapshot of the published file.
            return super().publish_file(main)
        with _open_payload(self.folder, main) as (descriptor, witness):
            if _read_bytes(descriptor, witness) != digest:
                raise ExportFailure("readback_changed")
            _require_copied_file(self.folder, main, witness)
            published = super().publish_file(main)
            try:
                self.verify()
                with cf._private_directory(published.parent, within=self.root) as folder:
                    _verify_placed(folder, published.name, descriptor, digest, links=None)
            except (OSError, ValueError) as error:
                diagnostic("readback_changed", error)
                removed = self.unpublish(record_unconfirmed=True)
                raise ExportFailure("readback_changed" if removed else "unpublish_unconfirmed") from None
        return published


def _parent(stack, path):
    # The file pick authorizes the file, so opening its parent gives no authority to write other entries.
    cf.require_anchored_files()
    api = cf._windows_api()
    if api is not None:
        return stack.enter_context(anchored_windows.open_directory(path, api=api))
    descriptor = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            child = cf._open_directory_at(descriptor, part)
            os.close(descriptor)
            descriptor = child
    except BaseException:
        os.close(descriptor)
        raise
    stack.callback(os.close, descriptor)
    return descriptor


def _entry(folder, name):
    try:
        info = cf.entry_info(folder, name)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("The export name does not identify a regular file")
    return info


def _stamp(info):
    if info is None:
        return None
    fields = (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_nlink)
    return (*fields, getattr(info, "st_change_time", info.st_ctime_ns))


def _discard(folder, staged, identity, *, descriptor=None):
    if identity is None:
        return
    try:
        info = cf.entry_info(folder, staged)
    except FileNotFoundError:
        return
    if not cf.same_file(identity, info):
        return
    job_output_links._destination_free(folder, staged)
    if descriptor is not None and isinstance(folder, anchored_windows.WindowsDirectory):
        folder.remove_opened(descriptor)
    else:
        cf.remove_entry(folder, staged)


def _copy_new(source, name, folder, destination, finish):
    """Fill the file returned by exclusive creation, even if its directory entry changes."""
    descriptor = cf._open_file(folder, destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    identity = None
    completed = False
    try:
        with os.fdopen(descriptor, "wb") as handle:
            identity = os.fstat(handle.fileno())
            cf.copy_stable_file(source, name, handle)
            handle.flush()
            finish(os.fstat(handle.fileno()))
        completed = True
    finally:
        if not completed:
            try:
                _discard(folder, destination, identity)
            except (OSError, ValueError) as error:
                diagnostic("cleanup", error)


def _require_entry(folder, name, expected):
    if _stamp(_entry(folder, name)) != _stamp(expected):
        raise ValueError("The export file or destination changed")


def _open_target_write(stack, folder, name, before):
    """Hold the picked file open for writing without truncating it."""
    try:
        windows = isinstance(folder, anchored_windows.WindowsDirectory)
        flags = os.O_WRONLY | getattr(os, "O_NONBLOCK", 0)
        descriptor = (folder.open(name, flags, provider_data_writes=True) if windows
                      else cf._open_file(folder, name, flags))
        stack.callback(os.close, descriptor)
        if not cf.same_file(before, os.fstat(descriptor)):
            raise ValueError("The export destination changed while opening it")
        if windows and folder.api.attributes(descriptor)[0] & anchored_windows.FILE_ATTRIBUTE_READONLY:
            raise PermissionError(errno.EACCES, "The chosen file is read-only", name)
        return descriptor
    except PermissionError as error:
        diagnostic("destination_write", error)
        raise ExportFailure("destination_write") from None


def _set_posix_mode(descriptor, mode):
    os.fchmod(descriptor, mode)
    if stat.S_IMODE(os.fstat(descriptor).st_mode) != mode:
        raise PermissionError("The export copy could not set its permissions")


def _require_copied_file(folder, name, written):
    info = _entry(folder, name)
    if info is None or not cf.same_file(written, info) or info.st_size != written.st_size or info.st_nlink != 1:
        raise ValueError("The export staging file changed")


def _publish_new(source, name, folder, destination):
    cf._file_info(source, name)
    try:
        cf.link_into(source, name, folder, destination)
    except OSError as error:
        if error.errno not in job_output_links.NO_LINKS | {errno.EXDEV}:
            raise
        _copy_new(source, name, folder, destination,
                  lambda info: _require_copied_file(folder, destination, info))


def _read_bytes(descriptor, witness, destination=None):
    """Hash the whole held file, optionally copying it, with a bound from its initial size."""
    digest = hashlib.sha256()
    os.lseek(descriptor, 0, os.SEEK_SET)
    size = witness.st_size
    while size and (chunk := os.read(descriptor, min(size, 1024 * 1024))):
        digest.update(chunk)
        if destination is not None:
            destination.write(chunk)
        size -= len(chunk)
    if size or os.read(descriptor, 1) or _stamp(cf.descriptor_witness(descriptor)) != _stamp(witness):
        raise ValueError("The export bytes changed while being read")
    return digest.digest()


@contextmanager
def _open_payload(folder, name):
    named = cf._file_info(folder, name)
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(cf._open_file(folder, name, flags), "rb") as handle:
        descriptor = handle.fileno()
        witness = cf.descriptor_witness(descriptor)
        if not cf.same_file(named, witness) or witness.st_nlink != 1:
            raise ValueError("The export file changed while opening it")
        yield descriptor, witness


def _check_readback_file(path, folder, descriptor, witness, directory):
    # Blender's importers open a filename. Tie that name to the held file on both sides of the read-back.
    cf.assert_directory_identity(path.parent, folder)
    _require_copied_file(folder, path.name, witness)
    if (_stamp(cf.descriptor_witness(descriptor)) != _stamp(witness)
            or _stamp(cf.directory_info(folder)) != _stamp(directory)):
        raise ValueError("The export file changed during read-back")


@contextmanager
def witness_readback(path, size):
    """Hash the private export file at read-back time and retain the digest for its publisher."""
    path = Path(path)
    receipt = _readback_receipts.get(path)
    if receipt is None:   # Direct callers that write the final file have no second publication step.
        yield
        return
    receipt.started, receipt.digest = True, None
    try:
        with cf._private_directory(path.parent) as folder, ExitStack() as opened:
            descriptor, witness = opened.enter_context(_open_payload(folder, path.name))
            if witness.st_size != size:
                raise ValueError("The completed export file changed size")
            directory = cf.directory_info(folder)
            change_clock.settle_all((witness, directory))
            digest = _read_bytes(descriptor, witness)
            _check_readback_file(path, folder, descriptor, witness, directory)
            yield
            _check_readback_file(path, folder, descriptor, witness, directory)
            if receipt.hold is not None:
                # The browser publishes from this open file, even after the importer closes its own handle.
                receipt.hold.enter_context(opened.pop_all())
                receipt.payload = descriptor, witness
    except (OSError, ValueError) as error:
        diagnostic("readback_changed", error)
        raise ExportFailure("readback_changed") from None
    receipt.digest = digest


def _published_entry(folder, name, descriptor):
    info = _entry(folder, name)
    if info is None or not cf.same_file(info, os.fstat(descriptor)):
        raise ValueError("The export name does not identify the written file")
    return info


def _verify_placed(folder, name, descriptor, digest, *, links=1):
    witness = cf.descriptor_witness(descriptor)
    first = _published_entry(folder, name, descriptor)
    if ((links is not None and witness.st_nlink != links) or _read_bytes(descriptor, witness) != digest
            or _stamp(_published_entry(folder, name, descriptor)) != _stamp(first)):
        raise ValueError("The published export bytes changed")


def _verify_overwrite(folder, name, target, digest):
    # The write open requires write access only, as in Blender's exporters.
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(cf._open_file(folder, name, flags), "rb") as handle:
        descriptor = handle.fileno()
        if not cf.same_file(os.fstat(target), os.fstat(descriptor)):
            raise ValueError("The export name changed before verification")
        _verify_placed(folder, name, descriptor, digest, links=None)


def _copy_readback(scratch, witness, digest, destination=None):
    try:
        if _read_bytes(scratch, witness, destination) != digest:
            raise ValueError("The scratch export differs from the read-back")
    except ValueError as error:
        diagnostic("readback_changed", error)
        raise ExportFailure("readback_changed") from None


def _record_cleanup(cleanup_error, phase, remove, **details):
    try:
        remove()
    except Exception as error:
        diagnostic(phase, error)
        cleanup_error[phase] = details


def _publish_browser_new(stack, folder, name, payload, digest, check_destination, cleanup_error):
    scratch, witness = payload
    # Renaming the temporary entry can also move or replace an AppleDouble companion.
    job_output_links._destination_free(folder, name)
    temporary = ".angelo-engine-" + uuid.uuid4().hex + ".tmp"
    windows = isinstance(folder, anchored_windows.WindowsDirectory)
    job_output_links._destination_free(folder, temporary)
    if windows:
        # This new file inherits the destination folder's ACL and carries it through the same-folder rename.
        access = anchored_windows.FILE_GENERIC_READ | anchored_windows.FILE_GENERIC_WRITE | anchored_windows.DELETE
        descriptor = folder.api.open_at(folder.fd, anchored_windows.check_name(temporary), access,
                                        anchored_windows.FILE_CREATE, anchored_windows.FILE_NON_DIRECTORY_FILE)
    else:
        descriptor = cf._open_file(folder, temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o666)
    stack.callback(os.close, descriptor)
    renamed = False
    try:
        if not windows:
            # Take the creation mode (including a POSIX ACL mask) from the destination's own policy.
            created_mode = stat.S_IMODE(os.fstat(descriptor).st_mode)
            _set_posix_mode(descriptor, 0o600)
        with os.fdopen(descriptor, "wb", closefd=False) as copied:
            _copy_readback(scratch, witness, digest, copied)

        check_destination()
        written = cf.descriptor_witness(descriptor)
        if written.st_nlink != 1 or written.st_size != witness.st_size or _read_bytes(descriptor, written) != digest:
            raise ValueError("The export staging bytes changed")

        check_destination()
        job_output_links._destination_free(folder, name)
        job_output_links._destination_free(folder, temporary)
        _require_copied_file(folder, temporary, written)
        if (_stamp(cf.descriptor_witness(descriptor)) != _stamp(written)
                or _stamp(cf.descriptor_witness(scratch)) != _stamp(witness)):
            raise ValueError("The export bytes changed before publication")
        if windows:
            folder.api.rename_at(descriptor, folder.fd, name, replace=False)
        else:
            _set_posix_mode(descriptor, created_mode)
            os.rename(temporary, name, src_dir_fd=folder, dst_dir_fd=folder)
        renamed = True
        return descriptor
    finally:
        if not renamed:
            _record_cleanup(cleanup_error, "temporary_cleanup",
                            lambda: _discard(folder, temporary, os.fstat(descriptor), descriptor=descriptor),
                            file=temporary)


def export_chosen(window, path, request):
    """Write in private scratch, then publish through the parent held for the file browser pick."""
    from . import engine_export, engine_preflight, private_roots
    phase = "prepare"
    cleanup_error = {}
    try:
        path = Path(path).absolute()
        owned_paths.entry_name(path.name)
        owned_paths.require_writable(path)
        path = path.parent.resolve(strict=True) / path.name
        with ExitStack() as stack:
            folder = _parent(stack, path.parent)
            before = _entry(folder, path.name)
            target = None
            if before is not None:
                target = _open_target_write(stack, folder, path.name, before)
                change_clock.settle(before)
            scratch_dir = private_roots.TemporaryDirectory("angelo-preflight-")
            stack.callback(_record_cleanup, cleanup_error, "staging_cleanup", scratch_dir.cleanup)
            root = Path(scratch_dir.name).resolve(strict=True)
            raw_fmt = request.get("format", "AUTO")
            fmt = ("ZIP" if raw_fmt == "PROCEDURAL" else
                   "VRM" if raw_fmt in ("VRM", "VRM0") else
                   engine_preflight.resolve_format(request["target"], raw_fmt))
            main = "export." + fmt.lower()
            phase = "write"
            scratch_path = root / main
            receipt = stack.enter_context(_readback_receipt(scratch_path, hold=stack))
            report = engine_export.export(window, str(scratch_path), request)
            phase = "publish"

            def check_destination(*, placed=False):
                with ExitStack() as current:
                    opened = _parent(current, path.parent)
                    if not os.path.samestat(cf.directory_info(folder), cf.directory_info(opened)):
                        raise ValueError("The export folder changed")
                if not placed:
                    owned_paths.require_writable(path)
                    _require_entry(folder, path.name, before)
                    if target is not None and _stamp(os.fstat(target)) != _stamp(before):
                        raise ValueError("The held export destination changed")

            check_destination()
            digest = receipt.require_digest()
            if target is None:
                installed = _publish_browser_new(stack, folder, path.name, receipt.payload, digest,
                                                 check_destination, cleanup_error)
            else:
                scratch, witness = receipt.payload
                _copy_readback(scratch, witness, digest)
                check_destination()
                if _stamp(cf.descriptor_witness(scratch)) != _stamp(witness):
                    raise ExportFailure("readback_changed")
                with os.fdopen(target, "wb", closefd=False) as output:
                    phase = "destination_copy"
                    os.ftruncate(target, 0)
                    copied_digest = _read_bytes(scratch, witness, output)
                    output.flush()
                    os.fsync(target)

            phase = "published_unverified"
            check_destination(placed=True)
            if target is None:
                _verify_placed(folder, path.name, installed, digest)
            else:
                if copied_digest != digest:
                    raise ValueError("The scratch bytes changed during the in-place write")
                _verify_overwrite(folder, path.name, target, digest)
            phase = "published"
    except ExportFailure as error:
        error.cleanup_error.update(cleanup_error)
        raise
    except Exception as error:
        diagnostic(phase, error)
        raise ExportFailure(phase, cleanup_error=cleanup_error) from None
    if cleanup_error:
        raise ExportFailure(phase, cleanup_error=cleanup_error)
    return report
