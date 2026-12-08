# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""macOS: whether the Fab browser is Google Chrome exactly as Google signed it, or Chromium exactly as it was when
Angelo started (Security framework, through ctypes).

The whole application is checked against a fixed requirement, nested code included (frameworks and helper apps), with
strict validation: Chrome's own identifier, signed with a Developer ID certificate (Apple's Developer ID intermediate
and leaf markers) of Google's team (EQHXZ8M8AV) under Apple's anchor. No script can produce that signature, so a
Chrome that passes is Google's, whatever changed it since Angelo started: Keystone's weekly in-place update keeps
working, and a file an agent script altered fails. A validly signed older Chrome swapped in is refused: its version
must be no older than the one installed when Angelo started, or the newest verified since (``remember_installed``).
After the browser starts, the running leader is checked against the same requirement and the same floor
(``running_signed``), so the check covers what runs, not only the file. The version compared with the floor is the
one the validated signature seals (``_signed_version``), never a second read of Info.plist by path. The requirement is
this module's constant, never an argument.

Chromium (``/Applications/Chromium.app``) has no publisher signature to check, and the common builds (chromium.org's
snapshots) carry only the linker's ad hoc signature, with no seal over the bundle. So it is trusted only as it was when
Angelo started, before any script could run (``remember_chromium``): C records its executable (``vouch_program``) and
this module the whole bundle's ``fab_browser_verdict.bundle_snapshot`` (every entry's identity, size and times) and
each architecture's code hash of its executable. A start admits it only while the snapshot is equal and C's
``may_run`` still holds (``chromium_refusal``); the running leader must carry a recorded code hash. Any update,
reinstall or rewrite after Angelo started refuses it until Angelo restarts. Google Chrome keeps priority when both are
installed. Limit: the running check pins Chromium's executable only, and Chromium asks for no library validation, so
a framework or helper swapped while it runs is outside the check (doc/angelo/fab.rst).
"""
import ctypes as C
import os
import plistlib
import sys
import threading
from pathlib import Path

REQUIREMENT = (b'identifier "com.google.Chrome" and anchor apple generic'
               b' and certificate 1[field.1.2.840.113635.100.6.2.6] exists'
               b' and certificate leaf[field.1.2.840.113635.100.6.1.13] exists'
               b' and certificate leaf[subject.OU] = "EQHXZ8M8AV"')
# kSecCSCheckAllArchitectures | kSecCSCheckNestedCode | kSecCSStrictValidate.
FLAGS = (1 << 0) | (1 << 3) | (1 << 4)
SIGNING_INFORMATION = 1 << 1   # kSecCSSigningInformation.
DYNAMIC_INFORMATION = 1 << 3   # kSecCSDynamicInformation: a running guest's status flags.
UTF8 = 0x08000100   # kCFStringEncodingUTF8
_floor_lock = threading.Lock()
_floor = None   # The newest Chrome version installed at startup or verified since; never lowered.
MACOS_CHROMIUM = '/Applications/Chromium.app/Contents/MacOS/Chromium'
ARCHITECTURES = (b'arm64', b'x86_64')
_chromium_lock = threading.Lock()
_chromium = None   # The Chromium recorded as Angelo started (``chromium_identity``), or None.


def _parse_version(text):
    """'131.0.6778.86' -> (131, 0, 6778, 86), or None."""
    try:
        parts = tuple(int(part) for part in str(text).split('.'))
        return parts if parts and len(parts) <= 6 else None
    except (ValueError, TypeError):
        return None


def version(app):
    """The application's CFBundleShortVersionString read from its Info.plist file, or None. Startup's floor only
    (``remember_installed``); what is admitted is judged by the version its signature seals (``_signed_version``)."""
    from . import private_io
    try:   # Never through a final link, never blocking in open (a FIFO there is refused), at most 1 MiB read.
        fd = private_io.open_regular(Path(app) / 'Contents' / 'Info.plist')
        with os.fdopen(fd, 'rb') as handle:
            data = handle.read(1 << 20 | 1)
        if len(data) > 1 << 20:
            return None
        return _parse_version(plistlib.loads(data).get('CFBundleShortVersionString'))
    except (OSError, ValueError, AttributeError, plistlib.InvalidFileException):
        return None


def remember_installed(program):
    """As Angelo starts (fab_host.register): the installed Chrome's version, the floor no Chrome may go below. A plist
    read only; a forged higher version can only refuse Chrome, never admit one."""
    global _floor
    app = application(program)
    found = version(app) if app is not None else None
    if found is not None:
        with _floor_lock:
            _floor = found if _floor is None else max(_floor, found)
    return found


def remember_at_startup():
    """fab_host.register on macOS, as Angelo starts: the installed Chrome's version as the floor, and the installed
    Chromium's identity (``remember_chromium``). Never raises; without a Chrome the first verified one sets the
    floor."""
    if sys.platform != 'darwin':
        return None
    try:
        from . import parallel_access
        if not parallel_access.in_worker():   # A worker Blender never opens Fab's browser.
            remember_chromium(MACOS_CHROMIUM)
    except Exception:
        pass
    try:
        from .fab_browser_process import MACOS_CHROME
        return remember_installed(MACOS_CHROME)
    except Exception:
        return None


def _above_floor(found):
    """Whether a verified version (from the signature) is no older than the floor, which it then raises."""
    global _floor
    if found is None:
        return False
    with _floor_lock:
        if _floor is not None and found < _floor:
            return False
        _floor = found if _floor is None else max(_floor, found)
    return True


def _frameworks():
    security = C.CDLL('/System/Library/Frameworks/Security.framework/Security')
    foundation = C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    foundation.CFURLCreateFromFileSystemRepresentation.argtypes = [C.c_void_p, C.c_char_p, C.c_long, C.c_bool]
    foundation.CFURLCreateFromFileSystemRepresentation.restype = C.c_void_p
    foundation.CFStringCreateWithCString.argtypes = [C.c_void_p, C.c_char_p, C.c_uint32]
    foundation.CFStringCreateWithCString.restype = C.c_void_p
    foundation.CFRelease.argtypes = [C.c_void_p]
    foundation.CFRelease.restype = None
    security.SecStaticCodeCreateWithPath.argtypes = [C.c_void_p, C.c_uint32, C.POINTER(C.c_void_p)]
    security.SecStaticCodeCreateWithPath.restype = C.c_int32
    security.SecRequirementCreateWithString.argtypes = [C.c_void_p, C.c_uint32, C.POINTER(C.c_void_p)]
    security.SecRequirementCreateWithString.restype = C.c_int32
    security.SecStaticCodeCheckValidity.argtypes = [C.c_void_p, C.c_uint32, C.c_void_p]
    security.SecStaticCodeCheckValidity.restype = C.c_int32
    security.SecCodeCopyGuestWithAttributes.argtypes = [C.c_void_p, C.c_void_p, C.c_uint32, C.POINTER(C.c_void_p)]
    security.SecCodeCopyGuestWithAttributes.restype = C.c_int32
    security.SecCodeCheckValidity.argtypes = [C.c_void_p, C.c_uint32, C.c_void_p]
    security.SecCodeCheckValidity.restype = C.c_int32
    foundation.CFNumberCreate.argtypes = [C.c_void_p, C.c_long, C.c_void_p]
    foundation.CFNumberCreate.restype = C.c_void_p
    foundation.CFDictionaryCreate.argtypes = [C.c_void_p, C.c_void_p, C.c_void_p, C.c_long, C.c_void_p, C.c_void_p]
    foundation.CFDictionaryCreate.restype = C.c_void_p
    security.SecStaticCodeCreateWithPathAndAttributes.argtypes = [C.c_void_p, C.c_uint32, C.c_void_p,
                                                                   C.POINTER(C.c_void_p)]
    security.SecStaticCodeCreateWithPathAndAttributes.restype = C.c_int32
    security.SecCodeCopySigningInformation.argtypes = [C.c_void_p, C.c_uint32, C.POINTER(C.c_void_p)]
    security.SecCodeCopySigningInformation.restype = C.c_int32
    foundation.CFDictionaryGetValue.argtypes = [C.c_void_p, C.c_void_p]
    foundation.CFDictionaryGetValue.restype = C.c_void_p
    foundation.CFDataGetLength.argtypes = [C.c_void_p]
    foundation.CFDataGetLength.restype = C.c_long
    foundation.CFDataGetBytePtr.argtypes = [C.c_void_p]
    foundation.CFDataGetBytePtr.restype = C.c_void_p
    foundation.CFGetTypeID.argtypes = [C.c_void_p]
    foundation.CFGetTypeID.restype = C.c_ulong
    foundation.CFStringGetTypeID.argtypes = []
    foundation.CFStringGetTypeID.restype = C.c_ulong
    foundation.CFStringGetCString.argtypes = [C.c_void_p, C.c_char_p, C.c_long, C.c_uint32]
    foundation.CFStringGetCString.restype = C.c_bool
    foundation.CFNumberGetValue.argtypes = [C.c_void_p, C.c_long, C.c_void_p]
    foundation.CFNumberGetValue.restype = C.c_bool
    return security, foundation


def _code_flags(security, foundation, code, dynamic=False):
    """The code directory's flags of ``code`` (kSecCodeInfoFlags), or with ``dynamic`` a running guest's own status
    flags only (kSecCodeInfoStatus: what the kernel enforces on it now; static flags are never or'ed in, so a
    signature that only asks for the hardened runtime can't stand in for a process running without it: review
    MUST 5); 0 when they can't be read."""
    info = C.c_void_p()
    asked = SIGNING_INFORMATION | (DYNAMIC_INFORMATION if dynamic else 0)
    if security.SecCodeCopySigningInformation(code, asked, C.byref(info)) != 0 or not info.value:
        return 0
    try:
        found = 0
        for name in ('kSecCodeInfoStatus',) if dynamic else ('kSecCodeInfoFlags',):
            number = foundation.CFDictionaryGetValue(info.value, C.c_void_p.in_dll(security, name).value)
            value = C.c_int64(0)
            if number and foundation.CFNumberGetValue(number, 4, C.byref(value)):   # kCFNumberSInt64Type
                found |= value.value
        return found
    finally:
        foundation.CFRelease(info.value)


def _signed_version(security, foundation, code):
    """The CFBundleShortVersionString of the Info.plist the signature of ``code`` (static or running) carries, as
    integers, or None: the version of what was just validated, never a second read of a file by path (break-it
    closing pass, part 1, item 2)."""
    info = C.c_void_p()
    if security.SecCodeCopySigningInformation(code, SIGNING_INFORMATION, C.byref(info)) != 0 or not info.value:
        return None
    key = None
    try:
        plist = foundation.CFDictionaryGetValue(info.value, C.c_void_p.in_dll(security, 'kSecCodeInfoPList').value)
        if not plist:
            return None
        key = foundation.CFStringCreateWithCString(None, b'CFBundleShortVersionString', UTF8)
        value = foundation.CFDictionaryGetValue(plist, key) if key else None   # Borrowed from ``info``.
        if not value or foundation.CFGetTypeID(value) != foundation.CFStringGetTypeID():
            return None
        text = C.create_string_buffer(64)
        if not foundation.CFStringGetCString(value, text, 64, UTF8):
            return None
        return _parse_version(text.value.decode('ascii', 'replace'))
    finally:
        if key:
            foundation.CFRelease(key)
        foundation.CFRelease(info.value)


def application(program):
    """The ``.app`` folder that holds ``program``, or None."""
    for folder in Path(program).parents:
        if folder.suffix == '.app':
            return folder
    return None


def _static(app, requirement_text):
    """``(passed, version)``: whether the application ``app`` passes ``requirement_text`` now (whole bundle, nested
    code, strict), and when it does, the version its signature seals (``_signed_version``), from that same code
    object. ``(False, None)`` on any failure; never raises."""
    return _static_facts(app, requirement_text)[:2]


def _static_facts(app, requirement_text):
    """``(passed, version, flags)``: ``_static`` with the code directory's flags (``_code_flags``) of that same code
    object, for fab_browser_verdict. ``(False, None, 0)`` on any failure; never raises."""
    owned, foundation = [], None
    try:
        security, foundation = _frameworks()
        path = str(app).encode('utf-8')
        url = foundation.CFURLCreateFromFileSystemRepresentation(None, path, len(path), True)
        if not url:
            return False, None, 0
        owned.append(url)
        code, requirement = C.c_void_p(), C.c_void_p()
        if security.SecStaticCodeCreateWithPath(url, 0, C.byref(code)) != 0 or not code.value:
            return False, None, 0
        owned.append(code.value)
        text = foundation.CFStringCreateWithCString(None, requirement_text, UTF8)
        if not text:
            return False, None, 0
        owned.append(text)
        if security.SecRequirementCreateWithString(text, 0, C.byref(requirement)) != 0 or not requirement.value:
            return False, None, 0
        owned.append(requirement.value)
        if security.SecStaticCodeCheckValidity(code.value, FLAGS, requirement.value) != 0:
            return False, None, 0
        return (True, _signed_version(security, foundation, code.value),
                _code_flags(security, foundation, code.value))
    except (OSError, AttributeError, TypeError, ValueError):
        return False, None, 0
    finally:
        for item in reversed(owned):
            foundation.CFRelease(item)


def google_signed(program):
    """True only when the application holding ``program`` passes Google's requirement now and the version its
    signature seals is no older than the floor. Never raises."""
    if sys.platform != 'darwin':
        return False
    app = application(program)
    if app is None:
        return False
    passed, found = _static(app, REQUIREMENT)
    return passed and _above_floor(found)


def running_signed(pid, program=None, hardened=False):
    """True only when the running process ``pid`` (the browser's leader, Angelo's own unreaped child, so the PID
    names no other process) passes the requirement of the browser it was started from now: Google's for Chrome (and
    the floor on its sealed version), the recorded code hash for Chromium (``running_requirement``), through
    SecCodeCopyGuestWithAttributes by PID and SecCodeCheckValidity. With ``hardened`` (Chrome admitted by the kept
    verdict, fab_browser_verdict), it must also run with the hardened runtime and library validation. Never
    raises."""
    if sys.platform != 'darwin' or type(pid) is not int or pid <= 1:
        return False
    owned, foundation = [], None
    try:
        security, foundation = _frameworks()
        key = C.c_void_p.in_dll(security, 'kSecGuestAttributePid').value
        keys_callbacks = C.addressof(C.c_char.in_dll(foundation, 'kCFTypeDictionaryKeyCallBacks'))
        values_callbacks = C.addressof(C.c_char.in_dll(foundation, 'kCFTypeDictionaryValueCallBacks'))
        number = C.c_int32(pid)
        value = foundation.CFNumberCreate(None, 3, C.byref(number))   # kCFNumberSInt32Type
        if not value:
            return False
        owned.append(value)
        keys, values = (C.c_void_p * 1)(key), (C.c_void_p * 1)(value)
        attributes = foundation.CFDictionaryCreate(None, keys, values, 1, keys_callbacks, values_callbacks)
        if not attributes:
            return False
        owned.append(attributes)
        guest, requirement = C.c_void_p(), C.c_void_p()
        if security.SecCodeCopyGuestWithAttributes(None, attributes, 0, C.byref(guest)) != 0 or not guest.value:
            return False
        owned.append(guest.value)
        wanted = running_requirement(program)
        if wanted is None:
            return False
        text = foundation.CFStringCreateWithCString(None, wanted, UTF8)
        if not text:
            return False
        owned.append(text)
        if security.SecRequirementCreateWithString(text, 0, C.byref(requirement)) != 0 or not requirement.value:
            return False
        owned.append(requirement.value)
        if security.SecCodeCheckValidity(guest.value, 0, requirement.value) != 0:
            return False
        if wanted != REQUIREMENT:   # Chromium: the recorded code hashes pin the very build; no version applies.
            return True
        if not _above_floor(_signed_version(security, foundation, guest.value)):   # The floor, on what runs.
            return False
        hardening = 0x2000 | 0x10000   # CS_REQUIRE_LV | CS_RUNTIME (fab_browser_verdict.HARDENED).
        return not hardened or _code_flags(security, foundation, guest.value, dynamic=True) & hardening == hardening
    except (OSError, AttributeError, TypeError, ValueError):
        return False
    finally:
        for item in reversed(owned):
            foundation.CFRelease(item)


def _code_hashes(app):
    """Each architecture's code directory hash (kSecCodeInfoUnique, hex) of the signed application ``app``, as a
    sorted tuple; empty when it carries no signature. Reads the signature only; nothing is validated here."""
    found = set()
    try:
        security, foundation = _frameworks()
    except (OSError, AttributeError):
        return ()
    for architecture in ARCHITECTURES:
        owned = []
        try:
            path = str(app).encode('utf-8')
            url = foundation.CFURLCreateFromFileSystemRepresentation(None, path, len(path), True)
            if not url:
                continue
            owned.append(url)
            name = foundation.CFStringCreateWithCString(None, architecture, UTF8)
            if not name:
                continue
            owned.append(name)
            key = C.c_void_p.in_dll(security, 'kSecCodeAttributeArchitecture').value
            keys_callbacks = C.addressof(C.c_char.in_dll(foundation, 'kCFTypeDictionaryKeyCallBacks'))
            values_callbacks = C.addressof(C.c_char.in_dll(foundation, 'kCFTypeDictionaryValueCallBacks'))
            keys, values = (C.c_void_p * 1)(key), (C.c_void_p * 1)(name)
            attributes = foundation.CFDictionaryCreate(None, keys, values, 1, keys_callbacks, values_callbacks)
            if not attributes:
                continue
            owned.append(attributes)
            code, info = C.c_void_p(), C.c_void_p()
            if (security.SecStaticCodeCreateWithPathAndAttributes(url, 0, attributes, C.byref(code)) != 0
                    or not code.value):
                continue
            owned.append(code.value)
            if security.SecCodeCopySigningInformation(code.value, 0, C.byref(info)) != 0 or not info.value:
                continue
            owned.append(info.value)
            unique_key = C.c_void_p.in_dll(security, 'kSecCodeInfoUnique').value
            data = foundation.CFDictionaryGetValue(info.value, unique_key)   # Borrowed from ``info``.
            if not data:
                continue
            size = foundation.CFDataGetLength(data)
            if 0 < size <= 64:
                found.add(C.string_at(foundation.CFDataGetBytePtr(data), size).hex())
        except (OSError, AttributeError, TypeError, ValueError):
            continue
        finally:
            for item in reversed(owned):
                foundation.CFRelease(item)
    return tuple(sorted(found))


def chromium_identity(program, *, settled=False):
    """What identifies the Chromium at ``program`` now: its bundle's ``fab_browser_verdict.bundle_snapshot``. None
    when ``program`` isn't a file inside a ``.app`` reached without a link, the bundle can't be read whole, or (with
    ``settled``, for the record) its times are still in their clock step."""
    from .fab_browser_verdict import bundle_snapshot
    program = str(program)
    app = application(program)
    if app is None or os.path.realpath(program) != program or not os.path.isfile(program):
        return None
    snapshot = bundle_snapshot(app, settled=settled)
    return None if snapshot is None else {'program': program, 'snapshot': snapshot}


def remember_chromium(program):
    """As Angelo starts, before any script region (fab_host.register): record the installed Chromium, in C
    (``owned_paths.vouch_program``: may run only while unchanged) and here (``chromium_identity``, and its executable's
    code hashes for the running check). Never re-recorded later in the process; nothing is recorded without one.
    Returns the record."""
    global _chromium
    from . import owned_paths
    found = chromium_identity(program, settled=True)   # So that every later write shows (fab_browser_verdict).
    if found is None:
        return None
    found['code_hashes'] = _code_hashes(application(program))
    with _chromium_lock:
        if _chromium is not None:
            return _chromium
        owned_paths.vouch_program(program)
        _chromium = found
    return found


def is_chromium(program):
    return sys.platform == 'darwin' and str(program) == MACOS_CHROMIUM


def _hash_requirement(code_hashes):
    return b' or '.join(b'cdhash H"%s"' % value.encode('ascii') for value in code_hashes)


def chromium_refusal(program):
    """None when Fab may start the Chromium at ``program`` now; otherwise the closed code why not:
    CHROMIUM_NOT_RECORDED (none was installed when Angelo started), CHROMIUM_UNVERIFIED (its executable carries no
    code signature at all, so what runs can't be pinned) or CHROMIUM_CHANGED (any entry of its bundle differs from
    the record, or C no longer admits it). Never raises."""
    from . import owned_paths
    with _chromium_lock:
        recorded = _chromium
    if recorded is None or recorded['program'] != str(program):
        return 'CHROMIUM_NOT_RECORDED'
    if not recorded['code_hashes']:
        return 'CHROMIUM_UNVERIFIED'
    try:
        found = chromium_identity(program)
    except Exception:   # noqa: BLE001 - refused, never raised.
        found = None
    if not owned_paths.may_run(program) or found is None or found['snapshot'] != recorded['snapshot']:
        return 'CHROMIUM_CHANGED'
    return None


def running_requirement(program):
    """The requirement the running browser must pass: the recorded code hashes for Chromium (None without a record),
    Google's requirement for Chrome."""
    if program is not None and is_chromium(program):
        with _chromium_lock:
            recorded = _chromium
        if recorded is None or recorded['program'] != str(program) or not recorded['code_hashes']:
            return None
        return _hash_requirement(recorded['code_hashes'])
    return REQUIREMENT


def running_refusal(program):
    """The closed code when the running leader fails ``running_signed``."""
    return 'CHROMIUM_CHANGED' if is_chromium(program) else 'CHROME_UNVERIFIED'
