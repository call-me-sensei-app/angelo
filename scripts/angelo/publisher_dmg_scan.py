# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Descriptor-only builder-path scan of the bound read-only Darwin DMG mount."""

import os
import re
import stat
import struct
from contextlib import ExitStack, closing

import builder_paths
import publisher_darwin_custody as darwin
from published_files import PublishError

# Darwin sys/mount.h.
MNT_NOSUID, MNT_NODEV, MNT_DONTBROWSE = 0x8, 0x10, 0x00100000
MNT_UNION, MNT_EXPORTED, MNT_ROOTFS, MNT_AUTOMOUNTED = 0x20, 0x100, 0x4000, 0x00400000
REQUIRED_FLAGS = darwin.MNT_RDONLY | darwin.MNT_LOCAL | MNT_NOSUID | MNT_NODEV | MNT_DONTBROWSE
FORBIDDEN_FLAGS = darwin.MNT_IGNORE_OWNERSHIP | MNT_UNION | MNT_EXPORTED | MNT_ROOTFS | MNT_AUTOMOUNTED


def _entry_state(entry):
    return (entry.st_dev, entry.st_ino, entry.st_mode, entry.st_nlink, entry.st_size,
            entry.st_mtime_ns, entry.st_ctime_ns)


def _slice_entry(fd):
    import fcntl

    darwin.require_native_arm64()
    entry = os.fstat(fd)
    if (not stat.S_ISCHR(entry.st_mode) or not entry.st_rdev
            or (fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE) != os.O_RDONLY):
        raise PublishError("DMG slice is not an open read-only raw device")
    # sys/disk.h DKIOCISWRITABLE, _IOR('d', 29, uint32_t).
    if fcntl.ioctl(fd, 0x4004641D, bytes(4)) != struct.pack("=I", 0):
        raise PublishError("DMG slice reports writable media")
    return entry


def _check_slice(fd, path):
    entry = _slice_entry(fd)
    raw = os.stat(_raw_slice(path), follow_symlinks=False)
    block = os.stat(path, follow_symlinks=False)
    if (_entry_state(entry) != _entry_state(raw) or raw.st_rdev != entry.st_rdev
            or not stat.S_ISBLK(block.st_mode) or block.st_dev != raw.st_dev or block.st_rdev != raw.st_rdev):
        raise PublishError("named DMG block and raw slices differ from the held raw device")
    return entry


def _raw_slice(path):
    match = re.fullmatch(r"/dev/(disk[0-9]+(?:s[0-9]+)+)", path)
    if match is None:
        raise PublishError("DMG mount source is not a Darwin disk slice")
    return "/dev/r" + match[1]


def _open_slice(path):
    # Darwin refuses opening the block node once it is mounted. IOMedia creates
    # its corresponding raw character node with the same device number.
    return os.open(_raw_slice(path), os.O_RDONLY | os.O_NONBLOCK | darwin.ABSOLUTE_NOFOLLOW)


def _check_root(fd, mount_path, slice_path, media, custody, original):
    entry = os.fstat(fd)
    mount = darwin.mount_identity(fd)
    if (not stat.S_ISDIR(entry.st_mode) or entry.st_dev != media.st_rdev or entry.st_dev == original.st_dev
            or mount.source != os.fsencode(slice_path) or mount.point != os.fsencode(mount_path)
            or mount.filesystem != b"hfs" or mount.owner != custody.mount_owner
            or (mount.flags & REQUIRED_FLAGS) != REQUIRED_FLAGS or mount.flags & FORBIDDEN_FLAGS):
        raise PublishError("DMG root does not match the exact local read-only HFS mount and declared owner")
    if darwin.volume_uuid(fd) != custody.payload_uuid:
        raise PublishError("DMG root differs from the pinned payload volume UUID")
    return entry, mount


def _files(directory, prefix, device, mount, seen):
    open_directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    open_file = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    names = os.listdir(directory)
    if len(names) != len(set(names)):
        raise PublishError("DMG directory enumeration returned duplicate names")
    for name in sorted(names):
        if not name or name in (".", "..") or "/" in name or "\0" in name:
            raise PublishError("DMG directory enumeration returned an invalid entry name")
        relative = prefix + name
        named = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if named.st_dev != device:
            raise PublishError("DMG payload crosses a filesystem at %s" % relative)
        if stat.S_ISLNK(named.st_mode):
            # Preserve scan policy for links, including the image's Applications link.
            # The link's target is never a traversal or read input.
            continue
        is_directory = stat.S_ISDIR(named.st_mode)
        if not is_directory and not stat.S_ISREG(named.st_mode):
            raise PublishError("DMG payload has an unsupported entry at %s" % relative)
        fd = os.open(name, open_directory if is_directory else open_file, dir_fd=directory)
        try:
            _check_entry(fd, named, mount, relative)
            if is_directory:
                if named.st_ino in seen:
                    raise PublishError("DMG payload has a repeated directory at %s" % relative)
                seen.add(named.st_ino)
                yield from _files(fd, relative + "/", device, mount, seen)
            else:
                with os.fdopen(fd, "rb", closefd=False) as stream:
                    data = stream.read(named.st_size)
                    extra = stream.read(1)
                if len(data) != named.st_size or extra:
                    raise PublishError("DMG payload read differs from the recorded size at %s" % relative)
            _check_entry(fd, named, mount, relative)
            if _entry_state(os.stat(name, dir_fd=directory, follow_symlinks=False)) != _entry_state(named):
                raise PublishError("DMG payload entry changed during the scan at %s" % relative)
        finally:
            os.close(fd)
        if not is_directory:
            yield relative, data, None


def _check_entry(fd, named, mount, label):
    if _entry_state(os.fstat(fd)) != _entry_state(named) or darwin.mount_identity(fd) != mount:
        raise PublishError("DMG payload entry changed or crosses a mount at %s" % label)


def scan(custody, mount_path, slice_path, original):
    """Hold the slice and mount root for the entire walk, then close both."""
    open_directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        workspace = stack.enter_context(custody.open_workspace())
        slice_fd = _open_slice(slice_path)
        stack.callback(os.close, slice_fd)
        media = _check_slice(slice_fd, slice_path)
        root = os.open(mount_path.name, open_directory, dir_fd=workspace)
        stack.callback(os.close, root)
        entry, mount = _check_root(root, mount_path, slice_path, media, custody, original)
        with closing(_files(root, "", entry.st_dev, mount, {entry.st_ino})) as files:
            report = builder_paths.scan_payload(mount_path, files)
        # Confirm that the current namespace still reaches the descriptor-rooted view.
        current = os.open(mount_path, os.O_RDONLY | os.O_DIRECTORY | darwin.ABSOLUTE_NOFOLLOW)
        stack.callback(os.close, current)
        after = _check_slice(slice_fd, slice_path)
        if _entry_state(after) != _entry_state(media) or after.st_rdev != media.st_rdev:
            raise PublishError("DMG slice changed during the scan")
        for fd in (root, current):
            _check_entry(fd, entry, mount, str(mount_path))
        if darwin.volume_uuid(current) != custody.payload_uuid:
            raise PublishError("named DMG root differs from the pinned payload volume UUID")
        custody.check_workspace()
    return report
