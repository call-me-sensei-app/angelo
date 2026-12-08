# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's own private folders and files, checked before anything is made or read.

``make_private_dir`` makes a folder only after the path to it is proved: every level that exists is walked from the
root, a held directory at a time, and must be a directory the person or the system owns that no other account can
write (or a sticky one, whose next level is then the person's own). A link is followed only where only the person or
the system could have made it, and its target is walked by the same rule. Each missing level is made inside the held,
proved parent (``mkdir`` with ``dir_fd``) and opened without following links, so a link another account plants
meanwhile is refused, never followed. A ``..`` anywhere in the path is refused: a suffix never climbs back into
storage the walk did not prove. Nothing is made when the path is refused.

``open_regular`` opens a file Angelo reads or locks without following a link and without blocking (a FIFO planted
where a file belongs would otherwise hold the caller in ``open`` before any check), then refuses anything that is not
a regular file. Contract: doc/angelo/script_confinement.rst, "Angelo's own I/O".

Windows has no ``dir_fd``: there the folder is made a level at a time, refusing ``..`` and any existing level that is
a link or junction; the per-user data folder's access lists are the system's (``LOCALAPPDATA``).
"""

from contextlib import contextmanager
import errno
import os
from pathlib import Path, PurePath
import stat
import sys
import uuid

LINK_DEPTH = 40   # As the system's own limit on links in one path (ELOOP): a cycle is refused, never walked forever.


class PrivatePathRefused(OSError):
    """The path to a private folder or file is not one only the person (or the system) controls. Nothing was made."""

    def __init__(self, code, path):
        super().__init__(errno.EPERM, "Angelo's private folder is not safe to use (%s)" % code, str(path))
        self.code = code


def _trusted(info, me):
    """A directory only the person or the system can change, or a sticky one (``/tmp``). On Linux the person's own
    private group may write the person's folder too (``_private_group``: umask 002 desktops such as Ubuntu make
    ``~/.local/state`` group-writable for it alone)."""
    if info.st_uid not in (0, me):
        return False
    if not info.st_mode & 0o022 or info.st_mode & stat.S_ISVTX:
        return True
    return (sys.platform.startswith("linux") and info.st_uid == me and not info.st_mode & 0o002
            and _private_group(info.st_gid, me))


def _private_group(gid, me):
    """The person's own group: their primary group, named as they are, with no other member, supplementary
    (``gr_mem``) or primary (another account's ``pw_gid``), as Ubuntu and Fedora create for every account. An account
    directory that doesn't list the person (SSSD without enumeration) can't show the group has no one else in it: such
    a group is refused, so the person's group-writable folder then refuses too."""
    try:
        import grp
        import pwd
        group, person = grp.getgrgid(gid), pwd.getpwuid(me)
        if gid != person.pw_gid or group.gr_name != person.pw_name or not set(group.gr_mem) <= {person.pw_name}:
            return False
        accounts = pwd.getpwall()
    except (ImportError, KeyError, OSError):
        return False
    if not any(entry.pw_uid == me for entry in accounts):
        return False
    return not any(entry.pw_gid == gid and entry.pw_uid != me for entry in accounts)


def _parts(path):
    path = PurePath(path)
    if not path.is_absolute():
        raise PrivatePathRefused("NOT_ABSOLUTE", path)
    if ".." in path.parts:
        raise PrivatePathRefused("PARENT_REFERENCE", path)
    return path.parts


def _walk(fd, names, me, depth, create, where, check_access=None, follow=False, top=True):
    """Own the current descriptor until it is replaced or returned to the caller. With ``check_access`` (Fab's
    folders) a link is refused unless ``follow``, and always at the path's own last level: the Fab folder itself is
    the actual directory throughout its life, never an alias (review MUST 4); ``_follow``'s rule otherwise."""
    try:
        parent = os.fstat(fd)
        if check_access is not None and (not _trusted(parent, me) or check_access(fd)):
            raise PrivatePathRefused("NOT_PRIVATE", where)
        remaining = sum(1 for level in names if level not in ("", "."))   # Levels left; 0 at the path's last.
        for name in names:
            if name in ("", "."):
                continue
            remaining -= 1
            try:
                if create:
                    try:
                        child = _open_directory_at(fd, name)
                    except FileNotFoundError:
                        try:
                            os.mkdir(name, 0o700, dir_fd=fd)
                        except FileExistsError:
                            pass   # Judge the object made meanwhile by the same rule.
                        child = _open_directory_at(fd, name)
                else:
                    child = _open_directory_at(fd, name)
            except FileNotFoundError:
                raise PrivatePathRefused("MISSING", where) from None
            except OSError as error:
                if error.errno not in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
                    raise
                if check_access is not None and (not follow or (top and remaining == 0)):
                    raise PrivatePathRefused("LINK", where) from None
                child = _follow(fd, name, parent, me, depth, where, check_access, follow)
            old, fd = fd, child
            os.close(old)
            info = os.fstat(fd)
            if (not stat.S_ISDIR(info.st_mode) or not _trusted(info, me) or
                    (parent.st_mode & stat.S_ISVTX and parent.st_mode & 0o002 and info.st_uid != me) or
                    (check_access is not None and check_access(fd))):
                raise PrivatePathRefused("NOT_PRIVATE", where)
            parent = info
        result, fd = fd, None
        return result
    finally:
        if fd is not None:
            os.close(fd)


def _open_directory_at(parent, name):
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)


def _require_directory_identity(info, identity, name):
    if not stat.S_ISDIR(info.st_mode) or not info.st_ino or (info.st_dev, info.st_ino) != identity:
        raise PrivatePathRefused("DIRECTORY_CHANGED", name)


def _posix_entry_name(name):
    if not name or name in (".", "..") or "/" in name or "\0" in name:
        raise PrivatePathRefused("DIRECTORY_NAME", name)
    return name


@contextmanager
def checked_directory_at(parent, name, identity):
    """Hold one child of an anchored directory and verify the descriptor before yielding it."""
    fd = _open_directory_at(parent, _posix_entry_name(name))
    try:
        _require_directory_identity(os.fstat(fd), identity, name)
        yield fd
    finally:
        os.close(fd)


def require_directory_at(parent, name, identity):
    """Observe the current name without following links. A later name-based call is a separate operation."""
    info = os.stat(_posix_entry_name(name), dir_fd=parent, follow_symlinks=False)
    _require_directory_identity(info, identity, name)


def _follow(fd, name, parent, me, depth, where, check_access=None, follow=False):
    """A link at ``name`` in the held directory ``fd``: followed only where only the person or the system could have
    made it, by walking its target with the same rule."""
    link = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if not stat.S_ISLNK(link.st_mode):
        raise PrivatePathRefused("NOT_A_DIRECTORY", where)
    if depth >= LINK_DEPTH or link.st_uid not in (0, me) or (parent.st_mode & 0o022 and not (
            parent.st_mode & stat.S_ISVTX and link.st_uid == me)):
        raise PrivatePathRefused("LINK", where)
    if check_access is not None and parent.st_mode & stat.S_ISVTX:
        # Fab: never a link in a shared sticky folder. Its owner (who may be the person, through a hard link of their
        # own link where the file system allows it) does not show who put the name there (review MUST 4).
        raise PrivatePathRefused("LINK", where)
    target = os.readlink(name, dir_fd=fd)
    if PurePath(target).is_absolute():
        names, start = _parts(target)[1:], os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    else:
        if ".." in PurePath(target).parts:
            raise PrivatePathRefused("PARENT_REFERENCE", where)
        names, start = PurePath(target).parts, os.dup(fd)
    return _walk(start, names, me, depth + 1, False, where, check_access, follow, top=False)


def make_private_dir(path):
    """Make ``path`` (and any missing level) as a private folder of this account, proving the path first; returns
    ``path``. ``PrivatePathRefused`` (nothing made) when any level is not the person's or the system's alone."""
    parts = _parts(path)
    if os.name == "nt":
        return _make_windows(Path(path), parts)
    fd = _walk(os.open(parts[0], os.O_RDONLY | os.O_DIRECTORY), parts[1:], os.getuid(), 0, True, path)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise PrivatePathRefused("NOT_PRIVATE", path)
    finally:
        os.close(fd)
    return Path(path)


@contextmanager
def fab_directory(path, *, create=False, identity=None, alias=False):
    """Hold the exact Fab directory after proving every ancestor and owner-only access at the leaf. With ``alias``
    (a folder Fab only reads, such as the Wayland socket's) the leaf may itself be a link _follow admits; Fab's own
    folders never pass it."""
    if os.name == "nt":
        raise PrivatePathRefused("PLATFORM", path)
    grant, follow = _fab_rules(path)
    uid = os.getuid()
    parts = _parts(path)
    fd = _walk(os.open(parts[0], os.O_RDONLY | os.O_DIRECTORY), parts[1:], uid, 0, create, path, grant, follow,
               top=not alias)
    try:
        info = os.fstat(fd)
        if (info.st_uid != uid or info.st_mode & 0o077 or
                (identity is not None and identity != (info.st_dev, info.st_ino))):
            raise PrivatePathRefused("NOT_PRIVATE", path)
        yield fd
    finally:
        os.close(fd)


def _fab_rules(where):
    """(foreign-grant check, follow links) for Fab's folders. macOS: an ACL entry for anyone else refuses at every
    level. Linux: a named user or group that may write refuses at every level (``linux_foreign_write``); at the leaf
    a folder whose group and other bits are 0 has no other grant (its POSIX ACL's mask is those bits:
    fab_browser_privacy). On both a link is followed only above the Fab folder, never in a shared sticky folder, and
    only where only the person or the system could have made it (``_follow``: macOS's /var, an ostree system's /home
    -> var/home, a home an administrator moved), its target walked by the same rules; the Fab folder itself is never
    a link. Before 2.2.0 any link refused. Elsewhere: refused."""
    if sys.platform == "darwin":
        from .fab_browser_privacy import macos_foreign_grant
        return macos_foreign_grant, True
    if sys.platform.startswith("linux"):
        return linux_foreign_write, True
    raise PrivatePathRefused("PLATFORM", where)


ACL_USER, ACL_GROUP, ACL_MASK = 0x02, 0x08, 0x10   # linux/posix_acl_xattr.h tags.


def linux_foreign_write(fd):
    """Whether the folder's POSIX access ACL lets a named user other than the person, or a named group, write into it,
    which the mode bits never show on a folder others may otherwise not write (an ACL that can't be read refuses).
    Read and search grants are bounded by the mask, which is the mode's group bits: the owner-only leaf check
    (``mode & 0o077 == 0``) leaves them nothing (fab_browser_privacy)."""
    try:
        raw = os.getxattr(fd, "system.posix_acl_access")
    except OSError as error:
        return error.errno not in (errno.ENODATA, errno.ENOTSUP, errno.EOPNOTSUPP)
    if len(raw) < 4 or (len(raw) - 4) % 8:
        return True
    import struct
    entries = [struct.unpack_from("<HHI", raw, offset) for offset in range(4, len(raw), 8)]
    mask = next((perm for tag, perm, _id in entries if tag == ACL_MASK), 0x7)
    me = os.getuid() if hasattr(os, "getuid") else None
    return any(perm & mask & 0x2 and (tag == ACL_GROUP or (tag == ACL_USER and ident != me))
               for tag, perm, ident in entries)


def unleased_directory_gone(descriptor, identity):
    """Prune an ordinary private hold only when its platform reports the directory gone."""
    try:
        if sys.platform.startswith("linux"):
            return os.fstat(descriptor).st_nlink == 0
        if sys.platform == "darwin":
            import fcntl
            where = os.fsdecode(fcntl.fcntl(descriptor, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0])
            try:
                info = os.stat(where)
            except FileNotFoundError:
                return True
            return (info.st_dev, info.st_ino) != identity
    except (OSError, ValueError, AttributeError):
        return False
    return False


def make_fab_profile_fallback(parent, parent_fd, prefix):
    """Allocate the exact leaf when native allocation reported that it made nothing."""
    from . import owned_paths

    for _ in range(32):
        name = _posix_entry_name(prefix + uuid.uuid4().hex[:16])
        owned_paths.require_writable(parent / name)
        try:
            os.mkdir(name, 0o700, dir_fd=parent_fd)
        except FileExistsError:
            continue
        break
    else:
        raise FileExistsError("Could not allocate a private Fab directory")
    named = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    fd = _open_directory_at(parent_fd, name)
    try:
        result = name, fd
        _require_directory_identity(os.fstat(fd), (named.st_dev, named.st_ino), name)
        return result
    except BaseException:
        os.close(fd)
        raise


@contextmanager
def fab_directory_at(parent, name, identity):
    """Hold a Fab leaf of an already checked private parent, with the same owner and ACL rules."""
    _fab_rules(name)
    with checked_directory_at(parent, name, identity) as fd:
        require_fab_leaf(fd, os.fstat(fd), name)
        yield fd


def require_fab_leaf(fd, info, name):
    if os.name == "nt":
        raise PrivatePathRefused("PLATFORM", name)
    grant, _follow_links = _fab_rules(name)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or grant(fd):
        raise PrivatePathRefused("NOT_PRIVATE", name)


def _make_windows(path, parts):
    current = Path(parts[0])
    for name in parts[1:]:
        current = current / name
        try:
            os.mkdir(current)
        except FileExistsError:
            pass
        info = os.lstat(current)
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:   # A reparse point.
            raise PrivatePathRefused("LINK", path)
    return path


def open_regular(path, flags=os.O_RDONLY, mode=0o600, dir_fd=None):
    """A descriptor of the regular file ``path``: never through a link and never blocking in ``open`` (a FIFO or a
    device planted there is refused after a non-blocking open, before any read). ``PrivatePathRefused`` otherwise."""
    from . import nofollow
    fd = nofollow.open(path, flags | getattr(os, "O_NONBLOCK", 0), mode, dir_fd=dir_fd)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PrivatePathRefused("NOT_A_FILE", path)
    except BaseException:
        os.close(fd)
        raise
    return fd
