# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Windows' answer to "mode 0700 / 0600": a file or folder only this user (and the machine's own administrators) can
use, read from its access list, and how to make a folder so.

POSIX asks the mode bits; Windows ``stat`` has none (a folder reads 0o777 whatever its access list says), so the local
CLI's private-folder checks (``external_cli_protocol``) ask ``private`` here instead, and its endpoint record and an
app's key file ``private_descriptor``: the file read, judged on its own handle, never by name. Private means:

* the owner is this user (``file_owner.owned_by_this_user``: its user SID, or its token's default owner);
* it is not a link of any kind (a symbolic link, a junction or any other reparse point);
* its access list (DACL) exists, and every entry that applies to the object itself and allows anything allows it to
  this user, the token's default owner, ``SYSTEM``, the machine's ``Administrators``, ``OWNER RIGHTS`` or
  ``CREATOR OWNER``; anyone else may be allowed at most to read its attributes and permissions (``SYNCHRONIZE``,
  ``READ_CONTROL``, ``FILE_READ_ATTRIBUTES``). Entries a folder only passes on to what it holds count too. An allow
  entry of another kind (object or conditional entries a file never carries) fails closed.

``SYSTEM`` and ``Administrators`` are what a POSIX ``root`` is: they can take any file, so admitting them is what
mode 0700 admits. A user's profile folders carry exactly these entries by default, so ``%APPDATA%`` passes; a folder a
policy shares with ``Users`` or ``Everyone`` does not. ``make_private`` gives a folder Angelo creates a protected
access list of this user and ``SYSTEM`` only, inherited by what it holds.

What cannot be read is not private. Standard library only; no ``bpy``; ``ctypes`` loads on Windows only.
"""

import os
import stat
from pathlib import Path

from . import file_owner

WINDOWS = file_owner.WINDOWS
_SE_FILE_OBJECT = 1
_OWNER, _DACL, _PROTECTED_DACL = 0x00000001, 0x00000004, 0x80000000
_ALLOWED, _ALLOWED_CALLBACK = 0x0, 0x9
_ALLOW_TYPES = {_ALLOWED, 0x5, _ALLOWED_CALLBACK, 0xB}   # Every "allow" ACE kind; only 0x0/0x9 have the plain layout.
# What anyone may be allowed without making the object less private than mode 0700: its attributes and permissions.
HARMLESS = 0x00100000 | 0x00020000 | 0x00000080   # SYNCHRONIZE | READ_CONTROL | FILE_READ_ATTRIBUTES
# Root's equivalents and the owner-relative SIDs (``OWNER RIGHTS`` and ``CREATOR OWNER`` mean the owner, this user).
TRUSTED = frozenset({"S-1-5-18", "S-1-5-32-544", "S-1-3-4", "S-1-3-0"})
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_SDDL_REVISION_1 = 1


class NotPrivate(OSError):
    """A folder Angelo needed private could not be made so."""


_prototyped = []


def _api():
    """``file_owner._api()`` with this module's prototypes added, once."""
    if _prototyped:
        return _prototyped[0]
    ctypes, wintypes, advapi32, kernel32 = file_owner._api()
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p)
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    advapi32.GetSecurityDescriptorDacl.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL),
                                                   ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL))
    advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
    advapi32.SetNamedSecurityInfoW.argtypes = (wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
                                               ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.SetSecurityInfo.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
                                         ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    advapi32.SetSecurityInfo.restype = wintypes.DWORD
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    advapi32.GetAce.argtypes = (ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))
    advapi32.GetAce.restype = wintypes.BOOL
    advapi32.GetSecurityInfo.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.DWORD) + (
        ctypes.POINTER(ctypes.c_void_p),) * 5
    advapi32.GetSecurityInfo.restype = wintypes.DWORD
    _prototyped.append((ctypes, wintypes, advapi32, kernel32))
    return _prototyped[0]


def link_or_reparse(info):
    """True for a symbolic link, a junction or any other reparse point (``info`` from ``os.lstat``)."""
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def entries(path):
    """``[(ace type, flags, mask, SID text or None)]`` of the DACL at ``path``; None for a NULL DACL (everyone may do
    anything). Raises ``OSError``."""
    api = _api()
    ctypes, wintypes, advapi32, kernel32 = api
    dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
    status = advapi32.GetNamedSecurityInfoW(os.fspath(path), _SE_FILE_OBJECT, _DACL, None, None,
                                            ctypes.byref(dacl), None, ctypes.byref(descriptor))
    if status:
        raise ctypes.WinError(status)
    try:
        return _ace_list(api, dacl)
    finally:
        kernel32.LocalFree(descriptor)


def _ace_list(api, dacl):
    """The entries of the DACL at ``dacl`` (a pointer that stays valid while its descriptor does), or None for NULL."""
    ctypes, _wintypes, advapi32, _kernel32 = api
    if not dacl.value:
        return None
    count = ctypes.c_uint16.from_address(dacl.value + 4).value   # ACL: revision, sbz1, size (2), count (2).
    found = []
    for index in range(count):
        ace = ctypes.c_void_p()
        if not advapi32.GetAce(dacl, index, ctypes.byref(ace)):
            raise ctypes.WinError(ctypes.get_last_error())
        kind = ctypes.c_uint8.from_address(ace.value).value
        flags = ctypes.c_uint8.from_address(ace.value + 1).value
        mask = ctypes.c_uint32.from_address(ace.value + 4).value
        sid = file_owner._sid_text(api, ace.value + 8) if kind in (_ALLOWED, _ALLOWED_CALLBACK) else None
        found.append((kind, flags, mask, sid))
    return found


def dacl_private(found, own):
    """Whether DACL entries ``found`` (``entries``) keep the object to ``own`` (this user's SIDs) and ``TRUSTED``."""
    if found is None:
        return False
    for kind, flags, mask, sid in found:
        if kind not in _ALLOW_TYPES:
            continue   # A deny entry never widens access.
        # An inheritable entry counts as well, inherit-only included: what a folder passes on is what a file made in
        # it gets (break-it review 1, finding 5: a token written into a folder with (A;OIIO;FR;;;BU) was readable).
        if sid is None:
            return False   # An allow entry of a kind no file carries: never read as harmless.
        if sid in own or sid in TRUSTED:
            continue
        if mask & ~HARMLESS:
            return False
    return True


def private(path, info=None):
    """Windows: ``path`` is this user's, not a link and private by its access list (module docstring). False on any
    error. ``info``: its ``os.lstat`` when the caller has one."""
    try:
        info = os.lstat(path) if info is None else info
        if link_or_reparse(info) or not file_owner.owned_by_this_user(path):
            return False
        return dacl_private(entries(path), set(file_owner._windows_own()))
    except OSError:
        return False


def private_descriptor(fd):
    """Windows: the file open at descriptor ``fd`` is this user's and private by its access list, both read from that
    very handle (``GetSecurityInfo``), never through a name another process could point elsewhere. False on any
    error."""
    try:
        import msvcrt
        api = _api()
        ctypes, _wintypes, advapi32, kernel32 = api
        owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        status = advapi32.GetSecurityInfo(msvcrt.get_osfhandle(fd), _SE_FILE_OBJECT, _OWNER | _DACL,
                                          ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if status:
            return False
        try:
            own = set(file_owner._windows_own())
            return file_owner._sid_text(api, owner.value) in own and dacl_private(_ace_list(api, dacl), own)
        finally:
            kernel32.LocalFree(descriptor)
    except (OSError, ValueError, AttributeError, ImportError):
        return False


def private_sddl(user_sid, directory):
    """A protected DACL granting full access to ``user_sid`` and ``SYSTEM`` only (inherited by children of a folder)."""
    if not user_sid.startswith("S-") or any(ch not in "S-0123456789" for ch in user_sid):
        raise ValueError("Not a SID")
    inherit = "OICI" if directory else ""
    return "D:P(A;%s;FA;;;%s)(A;%s;FA;;;SY)" % (inherit, user_sid, inherit)


def make_private(path, directory=True):
    """Give ``path`` (this user's own, just created or healed) the protected DACL of ``private_sddl``.

    Applies the DACL through a no-reparse handle (``CreateFileW`` + ``SetSecurityInfo``) after checking
    the handle's own attributes and owner so a symlink/junction swap cannot redirect the ACL write.
    Raises ``NotPrivate``.
    """
    ctypes, wintypes, advapi32, kernel32 = _api()
    own_sids = file_owner._windows_own()
    user_sid = own_sids[0]
    descriptor = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            private_sddl(user_sid, directory), _SDDL_REVISION_1, ctypes.byref(descriptor), None):
        raise NotPrivate(ctypes.get_last_error(), "Cannot build a private access list")
    try:
        present, defaulted, dacl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        if not advapi32.GetSecurityDescriptorDacl(descriptor, ctypes.byref(present), ctypes.byref(dacl),
                                                  ctypes.byref(defaulted)) or not present.value:
            raise NotPrivate(ctypes.get_last_error(), "Cannot read the private access list")
        # Open without following reparse points so junction/symlink swaps fail closed on the handle itself.
        write_dac = 0x00040000
        handle = kernel32.CreateFileW(
            os.fspath(path), _READ_CONTROL | write_dac, _SHARE_ALL, None, _OPEN_EXISTING, _OPEN_REPARSE, None,
        )
        if handle in (None, 0, ctypes.c_void_p(-1).value):
            raise NotPrivate(ctypes.get_last_error(), "Cannot open %s without following links" % os.fspath(path))
        try:
            owner_ptr, owner_desc = ctypes.c_void_p(), ctypes.c_void_p()
            q_status = advapi32.GetSecurityInfo(handle, _SE_FILE_OBJECT, _OWNER, ctypes.byref(owner_ptr),
                                                None, None, None, ctypes.byref(owner_desc))
            if q_status:
                raise NotPrivate(q_status, "Cannot verify owner of %s" % os.fspath(path))
            try:
                owner_sid = file_owner._sid_text((ctypes, wintypes, advapi32, kernel32), owner_ptr.value)
            finally:
                kernel32.LocalFree(owner_desc)
            if owner_sid not in set(own_sids):
                raise NotPrivate(5, "Refusing to change permissions on %s: owned by another account" % os.fspath(path))
            # Verify via lstat-free handle info (FILE_ATTRIBUTE_REPARSE_POINT check via GetFileInformationByHandle).
            class _ByHandleInfo(ctypes.Structure):
                _fields_ = [("dwFileAttributes", wintypes.DWORD), ("ftCreationTime", wintypes.FILETIME),
                            ("ftLastAccessTime", wintypes.FILETIME), ("ftLastWriteTime", wintypes.FILETIME),
                            ("dwVolumeSerialNumber", wintypes.DWORD), ("nFileSizeHigh", wintypes.DWORD),
                            ("nFileSizeLow", wintypes.DWORD), ("nNumberOfLinks", wintypes.DWORD),
                            ("nFileIndexHigh", wintypes.DWORD), ("nFileIndexLow", wintypes.DWORD)]
            bh_info = _ByHandleInfo()
            if not kernel32.GetFileInformationByHandle(handle, ctypes.byref(bh_info)):
                raise NotPrivate(ctypes.get_last_error(), "Cannot verify handle attributes of %s" % os.fspath(path))
            if bh_info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT:
                raise NotPrivate(5, "Refusing to change permissions on a link or junction: %s" % os.fspath(path))
            status = advapi32.SetSecurityInfo(handle, _SE_FILE_OBJECT, _DACL | _PROTECTED_DACL, None, None, dacl, None)
            if status:
                raise NotPrivate(status, "Cannot make %s private to this user" % os.fspath(path))
        finally:
            kernel32.CloseHandle(handle)
    finally:
        kernel32.LocalFree(descriptor)


# Folders and programs Angelo finds on its own (cli_windows.known_directories) and then runs: their owner must be one
# Windows trusts for program files, and nobody else may change them (break-it review 1, finding 2: where Chocolatey is
# not installed, any standard user can create %ProgramData%\chocolatey\bin and plant claude.exe or node.exe there).
def service_sid(name):
    """The SID Windows gives the service ``name`` (``NT SERVICE\\<name>``): ``S-1-5-80-`` and the SHA-1 of its upper-case
    name in UTF-16LE, read as five little-endian 32-bit numbers. Derived, never typed in: a mistyped literal here
    (61d1e4dbf99) matched no real owner, so every program under ``C:\\``, ``C:\\Windows`` or ``Program Files`` (all
    TrustedInstaller's) read as untrusted on a Windows test machine, 2026-11-26."""
    import hashlib
    import struct
    digest = hashlib.sha1(name.upper().encode("utf-16-le")).digest()
    return "S-1-5-80-" + "-".join(str(part) for part in struct.unpack("<5I", digest))


TRUSTED_INSTALLER = service_sid("TrustedInstaller")
PROGRAM_OWNERS = frozenset({"S-1-5-18", "S-1-5-32-544", TRUSTED_INSTALLER})
# Any right that changes a file or what a folder holds: write and append data (add file and subfolder), write
# extended attributes and attributes, delete a child, delete, change permissions or owner, and the generic ones.
CHANGE = (0x0002 | 0x0004 | 0x0010 | 0x0040 | 0x0100 | 0x00010000 | 0x00040000 | 0x00080000 | 0x02000000
          | 0x10000000 | 0x40000000)


_OPEN_REPARSE = 0x00200000 | 0x02000000   # FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS
_READ_CONTROL, _OPEN_EXISTING, _SHARE_ALL = 0x00020000, 3, 0x7
# What lets another account replace a folder's entries from above: delete a child, delete (or rename) the folder
# itself, re-permission it or take it over (break-it review 3, finding 2: DELETE on the folder let one that inherits
# Modify be renamed away and recreated).
_PARENT_CHANGE = 0x0040 | 0x00010000 | 0x00040000 | 0x00080000 | 0x02000000 | 0x10000000 | 0x40000000


def link_security(path):
    """``(owner SID, DACL entries)`` of the link or other reparse point at ``path`` itself, read through a handle that
    does not follow it (a name-based query reads its target, and an app execution alias can't be opened that way at
    all). Raises ``OSError``."""
    api = _api()
    ctypes, wintypes, advapi32, kernel32 = api
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    advapi32.GetSecurityInfo.restype = wintypes.DWORD
    advapi32.GetSecurityInfo.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.DWORD,
                                         ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                                         ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                                         ctypes.POINTER(ctypes.c_void_p))
    handle = kernel32.CreateFileW(os.fspath(path), _READ_CONTROL, _SHARE_ALL, None, _OPEN_EXISTING, _OPEN_REPARSE,
                                  None)
    if handle in (None, 0, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        status = advapi32.GetSecurityInfo(handle, _SE_FILE_OBJECT, _OWNER | _DACL, ctypes.byref(owner), None,
                                          ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if status:
            raise ctypes.WinError(status)
        try:
            return file_owner._sid_text(api, owner.value), _ace_list(api, dacl)
        finally:
            kernel32.LocalFree(descriptor)
    finally:
        kernel32.CloseHandle(handle)


def link_owner(path):
    """The owner SID of the link at ``path`` itself (``link_security``)."""
    return link_security(path)[0]


def domain_admins(user_sid):
    """The Domain Admins (-512) and Enterprise Admins (-519) of the user's own domain, which own the share root of an
    AppData redirected to a domain share (break-it review 3, finding 4; not validated on a domain-joined machine). A
    local account's SID prefix is the machine's, where neither exists, so this widens nothing there."""
    if not user_sid.startswith("S-1-5-21-") or user_sid.count("-") != 7:
        return set()
    prefix = user_sid.rsplit("-", 1)[0]
    return {prefix + "-512", prefix + "-519"}


_APPEXECLINK = 0x8000001B   # IO_REPARSE_TAG_APPEXECLINK: a Microsoft Store / MSIX execution alias.


def _judged(owner, found, trusted, mask_of_interest, applies_here_only):
    """Owner ``trusted`` and no other SID holding ``mask_of_interest`` in ``found`` (entries a folder only passes on are
    skipped when ``applies_here_only``: they reach what it holds, which is judged itself)."""
    if owner not in trusted or found is None:
        return False
    for kind, flags, mask, sid in found:
        if kind not in _ALLOW_TYPES or not mask & mask_of_interest:
            continue
        if applies_here_only and flags & 0x08:   # INHERIT_ONLY_ACE
            continue
        if sid is None or sid not in trusted | {"S-1-3-0", "S-1-3-4"}:
            return False
    return True


def _unchangeable(place, trusted, mask_of_interest, applies_here_only):
    return _judged(file_owner._windows_owner(place), entries(place), trusted, mask_of_interest, applies_here_only)


def program_place(path):
    """The exact path Angelo may run for ``path`` (a folder, or a program file) it found by itself, or None. Callers run
    the string returned, which is the one judged: it is resolved once, here, never again (break-it review 3,
    finding 1).

    * Every link or other reparse point on the way is judged by itself, through a handle that does not follow it: a
      trusted owner, no other account holding ``CHANGE`` on it, and its folder giving no other account the right to
      delete, rename or re-permission it. A path with a link on the way is returned resolved, so re-pointing that
      link afterwards changes nothing.
    * A Microsoft Store / MSIX execution alias (``%LOCALAPPDATA%\\Microsoft\\WindowsApps``) is run as the alias, which
      Windows itself follows to the installed package; it is judged by its own owner and access list as above (a
      name-based query can't open one, so every alias used to read as changeable by others: review 3, finding 3).
    * The place itself is owned by this user, SYSTEM, Administrators or TrustedInstaller (or the user's domain's
      admins), and no other account may change it (``CHANGE``, entries it passes on included).
    * A program file's own folder has such an owner and lets no other account change it or even add to it
      (``CHANGE`` on the folder itself): a file planted there beside the program runs as it does (a ``node.exe`` an
      npm shim prefers, a DLL the program loads, a ``node_modules`` that shadows a package). ProgramData's default
      list lets Users add files to every folder below it (the break-it delta review of 68aabaf8d8d, MUST-1).
    * Every folder above that, up to its drive's root, has such an owner and lets no other account delete, rename,
      re-permission or take over what it holds (adding is allowed there: a drive's root lets every user add folders).

    Always the path as given off Windows (POSIX callers have their own rules); None on any error."""
    if not WINDOWS:
        return os.fspath(path)
    try:
        own = set(file_owner._windows_own())
        trusted = PROGRAM_OWNERS | own | domain_admins(file_owner._windows_own()[0])
        given = Path(os.path.abspath(os.fspath(path)))
        linked = alias = False
        for step in [given, *given.parents]:
            if step == Path(step.anchor):
                continue
            info = os.lstat(step)
            if not link_or_reparse(info):
                continue
            owner, found = link_security(step)
            if not _judged(owner, found, trusted, CHANGE, False):
                return None
            if not _unchangeable(step.parent, trusted, _PARENT_CHANGE, True):
                return None
            if step == given and getattr(info, "st_reparse_tag", 0) == _APPEXECLINK:
                alias = True   # Judged above, by itself; never resolved: CreateProcess follows it.
            else:
                linked = True
        place = Path(os.path.realpath(given)) if linked else given   # The one resolution.
        if not alias and not _unchangeable(place, trusted, CHANGE, False):
            return None
        own = None if os.path.isdir(place) else place.parent   # A folder place is judged with CHANGE itself.
        if own is not None and not _unchangeable(own, trusted, CHANGE, True):
            return None
        if not all(_unchangeable(parent, trusted, _PARENT_CHANGE, True) for parent in place.parents if parent != own):
            return None
        return str(place)   # Exactly what was judged: never a relative path a later current folder would resolve.
    except (OSError, ValueError):
        return None


def program_place_trusted(path):
    """Whether ``program_place`` accepts ``path`` (callers that run it use ``program_place``'s string instead)."""
    return program_place(path) is not None
