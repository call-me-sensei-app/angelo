# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Held-directory texture reads for the Python FBX importer's FOLDER policy.

The native importer uses the same rules in ``fbx_import_texture_folder.cc``.
Only the importer-selected root is opened by its volume path. FBX references
are checked as text, then opened a single name at a time beneath that root.
"""

import ctypes
import ntpath
import os
import stat
import sys
from contextlib import ExitStack, contextmanager
from functools import cache
from pathlib import Path

from . import anchored_windows
from .untrusted_paths import local_form

MAX_PACKED_BYTES = (1 << 31) - 1  # Blender's PackedFile.size.
_FILE_MAX = 1024  # FILE_MAX includes the terminator.
_AT_EMPTY_PATH = 0x1000  # Linux <linux/fcntl.h>.
_STATX_MNT_ID = 0x1000  # Linux <linux/stat.h>, the same mount ID as fdinfo.
# macOS (11 and later) refuses a symbolic link in *any* component of one open with this flag: the guarantee of the
# per-component walk, in one lookup that needs no read access to the root's ancestors. The Fab converter's macOS
# sandbox lets it look those up but not open them (fab_convert.py), so the walk lost every FOLDER texture there.
# Other platforms keep the walk (Linux's equivalent, openat2, is not in Python). As checkpoint_filesystem does.
_NOFOLLOW_ANY = getattr(os, 'O_NOFOLLOW_ANY', 0) if sys.platform == 'darwin' else 0


class _Statx(ctypes.Structure):
    # Linux's 256-byte struct statx, with stx_mask at 0x00 and stx_mnt_id at 0x90.
    _fields_ = (('stx_mask', ctypes.c_uint32),
                ('_before_mount_id', ctypes.c_uint8 * (0x90 - 4)),
                ('stx_mnt_id', ctypes.c_uint64),
                ('_after_mount_id', ctypes.c_uint8 * (0x100 - 0x98)))


@cache
def _linux_statx():
    try:
        statx = ctypes.CDLL(None).statx
    except (OSError, AttributeError):
        return None
    statx.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.POINTER(_Statx))
    statx.restype = ctypes.c_int
    return statx


def _path_text(text, *, allow_foreign=False):
    if not text or len(os.fsencode(text)) >= _FILE_MAX:
        return None
    normalized = text.replace('\\', '/')
    drive, tail = ntpath.splitdrive(normalized)
    if normalized.startswith('//'):
        server, _, share = drive[2:].partition('/')
        if (not allow_foreign or server in ('', '.', '..') or share in ('', '.', '..')
                or not tail.startswith('/')):
            return None
        tail = normalized[2:]  # Check server and share too. The UNC path is only used as text.
    elif text.startswith('\\'):
        return None
    elif drive:
        if (len(drive) != 2 or not ('a' <= drive[0].lower() <= 'z') or not tail.startswith('/')
                or not allow_foreign and os.name != 'nt'):
            return None
    elif tail.startswith('/') and os.name == 'nt' and not allow_foreign:
        return None
    if ':' in tail or '\x7f' in tail or any(part == '..' or ntpath.isreserved(part) for part in tail.split('/')):
        return None
    return normalized


def _local_path(text):
    normalized = _path_text(text)
    return Path(normalized) if normalized is not None else None


def _mount_identity(descriptor):
    if sys.platform != 'linux':
        return os.fstat(descriptor).st_dev
    # Like workspace I/O, distinguish Linux bind mounts of the same device. The mount ID of the
    # held entry also covers file mounts and remains valid if the name is moved or unmounted.
    if statx := _linux_statx():
        info = _Statx()
        if (statx(descriptor, b'', _AT_EMPTY_PATH, _STATX_MNT_ID, ctypes.byref(info)) == 0
                and info.stx_mask & _STATX_MNT_ID):
            return info.stx_mnt_id
    with open(f'/proc/self/fdinfo/{descriptor}', 'rb') as info:
        for line in info:
            key, _, value = line.partition(b':')
            if key == b'mnt_id':
                return int(value)
    raise OSError('Could not identify the texture mount')


def _identity_text(info):
    """A numbered folder's ``device:low:high`` (``engine_link_held.identity_text``); None for an unnumbered one."""
    if not info.st_ino:
        return None
    mask = (1 << 64) - 1
    return "%d:%d:%d" % (info.st_dev & mask, info.st_ino & mask, info.st_ino >> 64)


class TextureFolder:
    """``expected``: the root's identity as a check found it (``engine_link_held.identity_text``), or None. The root
    held must be that very folder: another (or one that can't be held or identified) holds nothing and sets
    ``refused``, which the importer turns into an error (nothing imported)."""

    def __init__(self, basedir, root, recursive, expected=None):
        self.basedir = _local_path(str(Path(basedir).absolute()))
        selected = _local_path(root) if root else self.basedir
        self.root = _local_path(str(selected.absolute())) if self.basedir and selected else None
        self.recursive = recursive
        self.api = None
        self.fd = None
        self.mount = None
        self.expected = expected
        self.refused = expected is not None   # Until the root is held and is the folder expected.

    def _open_at(self, parent, name, *, directory):
        if self.api is not None:
            return anchored_windows.open_plain_read_at(self.api, parent, name, directory=directory)
        flags = os.O_RDONLY | os.O_NOFOLLOW
        flags |= os.O_DIRECTORY if directory else os.O_NONBLOCK | os.O_NOCTTY
        if parent is None:
            return os.open(name, flags)
        descriptor = os.open(name, flags, dir_fd=parent)
        if self.mount is not None:
            try:
                if _mount_identity(descriptor) != self.mount:
                    raise OSError('Texture entry is on a different mount')
            except BaseException:
                os.close(descriptor)
                raise
        return descriptor

    @contextmanager
    def _directory(self, parent, parts):
        """Borrow the given parent and own each successive child until the next opens."""
        folder = parent
        try:
            for part in parts:
                child = self._open_at(folder, part, directory=True)
                if folder is not None and folder != parent:
                    os.close(folder)
                folder = child
            yield folder
        finally:
            if folder is not None and folder != parent:
                os.close(folder)

    @contextmanager
    def held(self):
        """Hold the root for one import. An unavailable root leaves external textures out."""
        from . import script_confinement

        if script_confinement.confined():
            yield self
            return
        self.api = anchored_windows.default_api()
        with ExitStack() as stack:
            if self.root is not None and (self.api is not None or
                                         os.open in os.supports_dir_fd and hasattr(os, 'O_NOFOLLOW')):
                try:
                    if self.api is None and _NOFOLLOW_ANY:
                        descriptor = os.open(str(self.root), os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW_ANY
                                             | getattr(os, 'O_CLOEXEC', 0))
                        stack.callback(os.close, descriptor)
                    else:
                        descriptor = stack.enter_context(self._directory(None, self.root.parts))
                    if self.api is None:
                        self.mount = _mount_identity(descriptor)
                    if self.expected is None or _identity_text(os.fstat(descriptor)) == self.expected:
                        self.fd, self.refused = descriptor, False
                except (OSError, ValueError):
                    pass
            try:
                yield self
            finally:
                self.fd = None
                self.api = None
                self.mount = None

    def _read(self, folder, name):
        try:
            descriptor = self._open_at(folder, name, directory=False)
            try:
                info = os.fstat(descriptor)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= MAX_PACKED_BYTES:
                    return None
                with os.fdopen(descriptor, 'rb', closefd=False) as handle:
                    data = handle.read(info.st_size + 1)
                if len(data) == info.st_size:
                    return name, data
            finally:
                os.close(descriptor)
        except (OSError, ValueError):
            pass
        return None

    def _names(self, folder):
        if self.api is not None:
            # The handle API enumerates names. Opening with the directory flag
            # below is how the search distinguishes folders on this backend.
            for name in self.api.list_names(folder):
                yield name, True
        else:
            with os.scandir(folder) as entries:
                for entry in entries:
                    yield entry.name, entry.is_dir(follow_symlinks=False)

    def _search(self, name):
        pending, visited = [()], set()
        while pending:
            parts = pending.pop()
            try:
                with self._directory(self.fd, parts) as folder:
                    info = os.fstat(folder)
                    identity = info.st_dev, info.st_ino
                    if identity in visited:
                        continue
                    visited.add(identity)
                    for entry, maybe_directory in self._names(folder):
                        path = _local_path(entry)
                        if path is None or path.parts != (entry,):
                            continue
                        if entry.lower() == name and (result := self._read(folder, entry)) is not None:
                            return result
                        if maybe_directory:
                            pending.append((*parts, entry))
            except (OSError, ValueError):
                continue
        return None

    def read(self, reference):
        """Return the checked entry's name and bytes, with no pathname for the image loader."""
        if self.fd is None:
            return None
        path = _local_path(reference)
        if path is None:
            foreign = _path_text(reference, allow_foreign=True)
            name = foreign.rpartition('/')[2] if foreign is not None else ''
            if not name or name == '.' or not local_form(name):
                return None
            candidates = (self.basedir / name,)
        else:
            candidates = self.basedir / path, self.basedir / path.name
        # As written, then by its file name beside the FBX (the standard search's own fallback, which finds a
        # texture an author's absolute path names when it travelled with the file). Foreign paths get only the
        # beside-FBX retry. Each candidate stays beneath the held root.
        relative = None
        for candidate in candidates:
            # Compare names as written, including on case-sensitive Windows folders.
            root_parts, parts = self.root.parts, candidate.parts
            if len(parts) <= len(root_parts) or parts[:len(root_parts)] != root_parts:
                continue
            relative = parts[len(root_parts):]
            try:
                with self._directory(self.fd, relative[:-1]) as folder:
                    result = self._read(folder, relative[-1])
                    if result is not None:
                        return result
            except (OSError, ValueError):
                pass
        return self._search(relative[-1].lower()) if self.recursive and relative and path is not None else None
