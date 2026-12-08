# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Effective owner-only access to Fab's private folders: what the system lets anyone else do, not only the mode.

Fab's sign-in profile holds the person's Fab session. Before 2.2.0 its checks read the mode bits alone: the profile
had to be ``0700`` and its stores (the connection folder holding the binding, the scratch folder holding the profile)
only "not writable by others", so a ``0755`` store passed, and on macOS an access-control entry was never read
(review MUST 2). A macOS ACL is checked before the mode bits and is not limited by them: an entry inherited from a
managed Mac's folder, or one left on a kept profile after the folder above lost it, can let another account list,
traverse, read or write a profile that still reads ``0700``.

``owner_only(path)`` is True only when, without following a link, ``path`` is a folder the person owns, its mode
gives the group and others nothing (``mode & 0o077 == 0``), and nothing else grants anyone else access:

* macOS: no ``allow`` entry in its extended ACL names anyone but the person (by their member UUID), whatever the
  permissions and whether it applies here, is inherited or only inherited by what is made inside (``only_inherit``):
  Chrome makes the profile's files and those would inherit it. Deny entries only take access away. An ACL that can't
  be read refuses.
* Linux: a POSIX access ACL can't widen a folder whose group bits are 0: those bits are the ACL's mask, which bounds
  every named user and group entry, so the mode is the whole answer. Its default ACL only shapes new entries inside,
  which no one else can reach through a folder they can't search.

A file inside an owner-only folder is out of everyone else's reach whatever its own entries say: every lookup searches
the folder first. So the checks are on the profile folder (at allocation, resume, every validation and the browser's
claim) and on its two stores, never a walk of the browser's files.
"""
import ctypes
import errno
import os
import stat
import sys

ACL_TYPE_EXTENDED = 0x00000100
ACL_FIRST_ENTRY, ACL_NEXT_ENTRY = 0, -1
ACL_EXTENDED_ALLOW, ACL_EXTENDED_DENY = 1, 2
MAX_ENTRIES = 128   # ACL_MAX_ENTRIES: macOS never stores more.
_lib = None


def _libc():
    global _lib
    if _lib is None:
        lib = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
        lib.acl_get_link_np.restype = ctypes.c_void_p
        lib.acl_get_link_np.argtypes = (ctypes.c_char_p, ctypes.c_int)
        lib.acl_get_fd_np.restype = ctypes.c_void_p
        lib.acl_get_fd_np.argtypes = (ctypes.c_int, ctypes.c_int)
        lib.acl_get_entry.restype = ctypes.c_int
        lib.acl_get_entry.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))
        lib.acl_get_tag_type.restype = ctypes.c_int
        lib.acl_get_tag_type.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_int))
        lib.acl_get_qualifier.restype = ctypes.c_void_p
        lib.acl_get_qualifier.argtypes = (ctypes.c_void_p,)
        lib.acl_free.restype = ctypes.c_int
        lib.acl_free.argtypes = (ctypes.c_void_p,)
        lib.mbr_uid_to_uuid.restype = ctypes.c_int
        lib.mbr_uid_to_uuid.argtypes = (ctypes.c_uint32, ctypes.c_char_p)
        _lib = lib
    return _lib


def _member(lib, uid):
    """The person's member UUID, which their own ACL entries name; None when the system can't say."""
    found = ctypes.create_string_buffer(16)
    return found.raw if lib.mbr_uid_to_uuid(uid, found) == 0 else None


def macos_foreign_grant(directory):
    """True if this directory's ACL grants foreign access or cannot be read. Prefer a held descriptor."""
    try:
        lib = _libc()
    except (OSError, AttributeError):
        return True
    ctypes.set_errno(0)
    acl = (lib.acl_get_fd_np(directory, ACL_TYPE_EXTENDED) if isinstance(directory, int)
           else lib.acl_get_link_np(os.fsencode(directory), ACL_TYPE_EXTENDED))
    if not acl:
        return ctypes.get_errno() != errno.ENOENT   # ENOENT: no extended ACL at all.
    try:
        me = _member(lib, os.getuid())
        entry, which = ctypes.c_void_p(), ACL_FIRST_ENTRY
        for _ in range(MAX_ENTRIES + 1):
            if lib.acl_get_entry(acl, which, ctypes.byref(entry)) != 0:
                return False   # No more entries.
            which = ACL_NEXT_ENTRY
            tag = ctypes.c_int()
            if lib.acl_get_tag_type(entry, ctypes.byref(tag)) != 0:
                return True
            if tag.value == ACL_EXTENDED_DENY:
                continue
            if tag.value != ACL_EXTENDED_ALLOW or me is None:
                return True
            qualifier = lib.acl_get_qualifier(entry)
            if not qualifier:
                return True
            try:
                who = ctypes.string_at(qualifier, 16)
            finally:
                lib.acl_free(qualifier)
            if who != me:
                return True
        return True   # More entries than macOS stores: not an ACL this check understands.
    finally:
        lib.acl_free(acl)


def owner_only(path):
    """Whether only the person (and root) can reach ``path`` at all (module docstring)."""
    try:
        info = os.lstat(path)
    except (OSError, ValueError):
        return False
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        return False
    if sys.platform == 'darwin':
        return not macos_foreign_grant(path)
    return True
