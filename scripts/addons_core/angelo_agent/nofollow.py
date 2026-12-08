# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Opening a file never through a link, on every platform. Standard library only.

POSIX refuses a symbolic link at the name with ``O_NOFOLLOW`` (``ELOOP``). Windows' ``os.open`` has no such flag
(``getattr(os, "O_NOFOLLOW", 0)`` is 0 there) and ``CreateFileW`` follows a symbolic link unless asked not to, so an
open that refused a link on POSIX followed one on Windows (2.3.0's R3 release run on Windows: a shape key preset
loaded through a symbolic link, test_blender_w25_shapekeys ``preset_symlink_blocked_save_and_load``). Every open
that must not follow a link goes through here, never through a bare ``O_NOFOLLOW`` (test_native_nofollow_opens):

* POSIX (the flag exists): exactly ``os.open(path, flags | O_NOFOLLOW, ...)``, as callers wrote it before.
* Windows: two looks at the final component (``lstat``), one before and one after the open. A link at either
  look (a symbolic link, or a name-surrogate reparse point: junction, mount point) is refused with ``ELOOP``, the
  descriptor closed. Otherwise the descriptor is kept when it is the plain file seen at the first look (a writer's
  atomic replace since then leaves the reader its file, as on POSIX) or the plain file at the name now; anything
  else is refused. Data reparse points (OneDrive placeholders, deduplicated files) are files, as in
  ``anchored_windows``. A file identity is (volume serial, file index) and is unknown where a file system reports a zero
  (some SMB or NAS servers). Two rules decide: with a known identity the descriptor is kept when it matches the plain
  file of the first look or of the second; with none known on either side, only when the second look succeeded and saw a
  plain file. A name missing at the second look leaves the first look's identity to decide; a second look that fails
  otherwise (Windows answers "access denied" for a name whose delete is pending, which can hide what is there) is no
  observation, and the open is refused.

Limits (Windows), each the two looks': a transient link that leads to the very file seen plain at the first look and is
gone by the second look (the name missing, or another plain file there) passes, as the descriptor is that first file; a
link followed by the open and gone again by the second look passes when no identity is known, or when the plain file
then at the name is the very file the link led to; an open that creates or truncates (``O_CREAT`` without ``O_EXCL``,
``O_TRUNC``) has by the second look acted on a link's target, and closing the descriptor cannot undo it; ancestor
folders are not looked at (as with POSIX's ``O_NOFOLLOW``). A caller that judges the file opened (its owner, its access
list) judges the descriptor, never the name: the name may lead elsewhere by then. On Windows a symbolic link is made
only by a process allowed to (an administrator, or Developer Mode). ``O_CREAT | O_EXCL`` follows nothing on any platform
(CREATE_NEW fails on an existing link), so such opens need no help. Paths relative to an open directory (``dir_fd``) are
POSIX's alone.
"""

import errno
import os
import stat

FLAG = getattr(os, "O_NOFOLLOW", 0)   # 0 where the platform has none (Windows): the identity check below instead.
_REPARSE_POINT = 0x400        # FILE_ATTRIBUTE_REPARSE_POINT
_NAME_SURROGATE = 0x20000000  # IsReparseTagNameSurrogate: symbolic links, junctions, mount points
REFUSED = "Angelo does not follow links, junctions or mount points"


def is_link(info):
    """Whether an ``lstat`` result is a link: a symbolic link, or on Windows a name-surrogate reparse point."""
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT
                and getattr(info, "st_reparse_tag", 0) & _NAME_SURROGATE)


def _refused(path):
    return OSError(errno.ELOOP, REFUSED, os.fspath(path))


def _look(path):
    """``os.lstat``: one look at the name (host tests stage what a second look sees)."""
    return os.lstat(path)


def _identity(info):
    """``(st_dev, st_ino)``, or None where the file system reports none (a zero serial or index)."""
    return (info.st_dev, info.st_ino) if info.st_dev and info.st_ino else None


def _same(first, second):
    """True or False for two known identities; None when either is unknown or missing."""
    if first is None or second is None:
        return None
    known = _identity(first), _identity(second)
    return None if None in known else known[0] == known[1]


def guarded(path, opener, *, flag=None):
    """``opener()`` (an open of ``path`` returning a descriptor), never through a link at ``path``. Where ``flag``
    (default ``FLAG``) is set the caller's open carries it (POSIX): ``opener()`` as it is. Otherwise the two looks
    above. Host tests set ``FLAG`` to 0 to take Windows' path on any platform."""
    if FLAG if flag is None else flag:
        return opener()
    try:
        before = _look(path)
    except FileNotFoundError:
        before = None   # A create: decided by the second look.
    if before is not None and is_link(before):
        raise _refused(path)
    fd = opener()
    try:
        opened = os.fstat(fd)
        try:
            named = _look(path)
        except FileNotFoundError:
            named = None   # Removed since the open: the first look decides.
        # Any other failure of the second look (Windows: "access denied" for a name whose delete is pending, which can
        # hide what is there now) is no observation: it propagates and the descriptor is closed (a refusal).
        if named is not None and is_link(named):
            raise _refused(path)
        verdicts = (_same(opened, before), _same(opened, named))
        if True in verdicts or (named is not None and verdicts == (None, None)):
            return fd
        raise _refused(path)
    except BaseException:
        os.close(fd)
        raise


def open(path, flags, mode=0o777, *, dir_fd=None):   # noqa: A001  Named as the call it replaces: ``nofollow.open``.
    """``os.open(path, flags, mode)`` that never follows a link at ``path`` (module docstring)."""
    if dir_fd is not None:
        return os.open(path, flags | FLAG, mode, dir_fd=dir_fd)   # POSIX only, as os.open's dir_fd is.
    flag = FLAG
    return guarded(path, lambda: os.open(path, flags | flag, mode), flag=flag)
