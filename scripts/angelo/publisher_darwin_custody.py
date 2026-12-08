# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-side checks for the root custodian's named APFS inputs."""

import ctypes
import os
import stat
import struct
import sys
from contextlib import ExitStack, contextmanager
from functools import lru_cache
from os import fstat
from pathlib import Path
from typing import NamedTuple
from uuid import UUID

from published_files import PublishError

MANIFEST_NAME = "publisher-inputs.json"
F_FULLFSYNC = 51
SF_IMMUTABLE = 0x00020000
MNT_RDONLY, MNT_LOCAL, MNT_IGNORE_OWNERSHIP = 0x1, 0x1000, 0x00200000
# Darwin O_NOFOLLOW_ANY covers every path component. Combining it with O_NOFOLLOW returns EINVAL.
ABSOLUTE_NOFOLLOW = 0x20000000 if sys.platform == "darwin" else os.O_NOFOLLOW


def require_qualified():
    # Only a reviewed source change following host qualification can enable this path.
    raise PublishError("Darwin bound publishing is disabled pending native custody and recovery qualification")


def require_native_arm64():
    if (sys.platform != "darwin" or os.uname().machine != "arm64"
            or sys.implementation.name != "cpython" or struct.calcsize("P") != 8):
        raise PublishError("Darwin publisher filesystem queries require native arm64 CPython")


def publisher_uid():
    uid = os.getuid()
    if uid == 0 or os.geteuid() != uid:
        raise PublishError("Darwin bound publishing requires a non-root publisher identity")
    return uid


class _StatFS(ctypes.Structure):
    # Darwin 64-bit-inode struct statfs in sys/mount.h.
    _fields_ = [
        ("block_size", ctypes.c_uint32), ("io_size", ctypes.c_int32),
        ("blocks", ctypes.c_uint64), ("blocks_free", ctypes.c_uint64), ("blocks_available", ctypes.c_uint64),
        ("files", ctypes.c_uint64), ("files_free", ctypes.c_uint64),
        ("fsid", ctypes.c_int32 * 2), ("owner", ctypes.c_uint32), ("type", ctypes.c_uint32),
        ("flags", ctypes.c_uint32), ("subtype", ctypes.c_uint32), ("type_name", ctypes.c_char * 16),
        ("mount_point", ctypes.c_char * 1024), ("mount_source", ctypes.c_char * 1024),
        ("extended_flags", ctypes.c_uint32), ("reserved", ctypes.c_uint32 * 7),
    ]


@lru_cache(maxsize=1)
def _libc():
    require_native_arm64()
    library = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    header = library._NSGetMachExecuteHeader
    header.argtypes = []
    header.restype = ctypes.POINTER(ctypes.c_uint32)
    executable = header()
    # mach-o/loader.h MH_MAGIC_64 and mach/machine.h CPU_TYPE_ARM64.
    if not executable or (executable[0], executable[1]) != (0xFEEDFACF, 0x0100000C):
        raise PublishError("Darwin publisher is not executing the native arm64 Mach-O slice")
    return library


class MountIdentity(NamedTuple):
    fsid: tuple
    filesystem: bytes
    subtype: int
    point: bytes
    source: bytes
    owner: int
    flags: int
    extended_flags: int


def mount_identity(fd):
    query = _libc().fstatfs
    query.argtypes = [ctypes.c_int, ctypes.POINTER(_StatFS)]
    query.restype = ctypes.c_int
    filesystem = _StatFS()
    if query(fd, ctypes.byref(filesystem)) != 0:
        raise PublishError("cannot verify the filesystem of a publisher descriptor")
    fsid = tuple(filesystem.fsid)
    if fsid == (0, 0) or not filesystem.mount_point.startswith(b"/") or not filesystem.mount_source:
        raise PublishError("publisher descriptor has incomplete mount identity")
    return MountIdentity(fsid, filesystem.type_name, filesystem.subtype, filesystem.mount_point,
                         filesystem.mount_source, filesystem.owner, filesystem.flags, filesystem.extended_flags)


def _apfs_mount(fd):
    mount = mount_identity(fd)
    if (mount.filesystem != b"apfs" or mount.owner != 0
            or not mount.flags & MNT_LOCAL or mount.flags & MNT_IGNORE_OWNERSHIP):
        raise PublishError("custody requires local root-mounted APFS with ownership enforced")
    return mount


def _attributes(fd, size, *, common=0, volume=0):
    request = ctypes.create_string_buffer(struct.pack("=HH5I", 5, 0, common, volume, 0, 0, 0))
    result = ctypes.create_string_buffer(size)
    query = _libc().fgetattrlist
    query.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong]
    query.restype = ctypes.c_int
    if query(fd, request, result, len(result), 0) != 0:
        return None
    return result


def volume_uuid(fd):
    # ATTR_VOL_INFO | ATTR_VOL_UUID returns a length followed by a uuid_t.
    result = _attributes(fd, 20, volume=0x80040000)
    if result is None or struct.unpack_from("=I", result)[0] != len(result):
        raise PublishError("cannot verify the volume UUID of a publisher descriptor")
    return _uuid(str(UUID(bytes=result.raw[4:])))


def _uuid(value):
    try:
        pin = UUID(value)
        if pin.int and str(pin) == value:
            return value
    except (ValueError, TypeError, AttributeError):
        pass
    raise PublishError("Darwin custody requires canonical nonzero volume UUIDs")


def _no_acl(fd):
    # The ATTR_CMN_EXTENDED_SECURITY attrreference is relative to itself and
    # points to a kauth_filesec from sys/kauth.h.
    result = _attributes(fd, 4096, common=0x00400000)
    if result is None:
        return False
    total, offset, size = struct.unpack_from("=IiI", result)
    if not 12 <= total <= len(result):
        return False
    if size == 0:
        return True
    start = 4 + offset
    if size != 44 or start < 12 or start + size > total:
        return False
    magic, _, _, count, _ = struct.unpack_from("=I16s16sII", result, start)
    return magic == 0x012cc16d and count in (0, 0xffffffff)


def require_frozen_file(fd, name):
    import fcntl

    if (fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE) != os.O_RDONLY:
        raise PublishError("%s requires an inherited read-only descriptor" % name)
    _apfs_mount(fd)
    entry = fstat(fd)
    if (not stat.S_ISREG(entry.st_mode) or entry.st_uid != 0 or entry.st_nlink != 1
            or not getattr(entry, "st_flags", 0) & SF_IMMUTABLE):
        raise PublishError("%s requires a root-owned, single-link system-immutable object" % name)
    return entry


def _check_directory(fd, label, *, frozen=False, owner=0):
    mount = _apfs_mount(fd)
    entry = fstat(fd)
    if not stat.S_ISDIR(entry.st_mode) or entry.st_uid != owner:
        raise PublishError("unexpected owner or type for custody directory %s" % label)
    immutable = getattr(entry, "st_flags", 0) & SF_IMMUTABLE
    if frozen and not immutable:
        raise PublishError("staging directory must be system-immutable: %s" % label)
    if owner != 0:
        if stat.S_IMODE(entry.st_mode) != 0o700 or not _no_acl(fd) or immutable or mount.flags & MNT_RDONLY:
            raise PublishError("recovery workspace must be private and writable: %s" % label)
    elif not mount.flags & MNT_RDONLY and not immutable:
        if entry.st_mode & (stat.S_IWGRP | stat.S_IWOTH) or not _no_acl(fd):
            raise PublishError("custody ancestor grants discretionary mutation: %s" % label)
    return identity(entry), mount


def _absolute_directory(value):
    if not isinstance(value, str) or "\0" in value:
        raise PublishError("Darwin custody requires an absolute, normalized directory")
    path = Path(value)
    if path.anchor != "/" or len(path.parts) < 2 or ".." in path.parts or str(path) != value:
        raise PublishError("Darwin custody requires an absolute, normalized directory")
    return path


def identity(entry):
    return entry.st_dev, entry.st_ino


def _directory(stack, path, *, frozen=False, owner=0):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root = Path("/")
    fd = os.open(root, flags)
    stack.callback(os.close, fd)
    ancestry = [_check_directory(fd, root)]
    for part in path.parts[1:]:
        root /= part
        fd = os.open(part, flags, dir_fd=fd)
        stack.callback(os.close, fd)
        ancestry.append(_check_directory(fd, root, frozen=frozen and root == path, owner=owner if root == path else 0))
    if identity(os.stat(path, follow_symlinks=False)) != ancestry[-1][0]:
        raise PublishError("custody directory differs from its absolute path: %s" % path)
    return fd, tuple(ancestry)


class Custody:
    def __init__(self, record):
        fields = {"staging_directory", "recovery_workspace", "staging_volume_uuid", "workspace_volume_uuid",
                  "payload_volume_uuid", "mount_owner"}
        if not isinstance(record, dict) or set(record) != fields:
            raise PublishError("Darwin manifest needs an exact custody record")
        self.staging = _absolute_directory(record["staging_directory"])
        self.workspace = _absolute_directory(record["recovery_workspace"])
        self.uid = publisher_uid()
        self.mount_owner = record["mount_owner"]
        if type(self.mount_owner) is not int or self.mount_owner not in (0, self.uid):
            raise PublishError("DMG mount owner must declare root or the isolated publisher UID")
        self.staging_uuid = _uuid(record["staging_volume_uuid"])
        self.workspace_uuid = _uuid(record["workspace_volume_uuid"])
        self.payload_uuid = _uuid(record["payload_volume_uuid"])
        with ExitStack() as stack:
            staging, self.staging_ancestry = _directory(stack, self.staging, frozen=True)
            workspace, self.workspace_ancestry = _directory(stack, self.workspace, owner=self.uid)
            _check_volume(staging, self.staging_uuid)
            _check_volume(workspace, self.workspace_uuid)

    @contextmanager
    def open_workspace(self):
        with ExitStack() as stack:
            fd, ancestry = _directory(stack, self.workspace, owner=self.uid)
            if ancestry != self.workspace_ancestry:
                raise PublishError("Darwin recovery workspace changed")
            _check_volume(fd, self.workspace_uuid)
            yield fd

    def check_workspace(self):
        with self.open_workspace():
            pass

    def check_subject(self, subject):
        name = subject.name
        path = self.staging / name
        with ExitStack() as stack:
            directory, ancestry = _directory(stack, self.staging, frozen=True)
            if ancestry != self.staging_ancestry:
                raise PublishError("Darwin staging ancestry changed")
            _check_volume(directory, self.staging_uuid)
            if name not in os.listdir(directory):
                raise PublishError("%s is missing its exact canonical staging name" % name)
            fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
            stack.callback(os.close, fd)
            absolute_fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | ABSOLUTE_NOFOLLOW)
            stack.callback(os.close, absolute_fd)
            (device, _), mount = ancestry[-1]
            for candidate in (subject.fd, fd, absolute_fd):
                entry = require_frozen_file(candidate, name)
                if (identity(entry), entry.st_size) != (subject.identity, subject.size):
                    raise PublishError("%s named or retained subject differs from the captured identity" % name)
                if (entry.st_mtime_ns, entry.st_ctime_ns) != subject.timestamps:
                    raise PublishError("%s metadata changed after capture" % name)
                if entry.st_dev != device or mount_identity(candidate) != mount:
                    raise PublishError("%s must be a file on the staging directory's pinned APFS mount" % name)
        return path


def _check_volume(fd, expected):
    if volume_uuid(fd) != expected:
        raise PublishError("Darwin custody directory differs from its pinned APFS volume UUID")


def sync_event(fd):
    import fcntl

    fcntl.fcntl(fd, F_FULLFSYNC)
