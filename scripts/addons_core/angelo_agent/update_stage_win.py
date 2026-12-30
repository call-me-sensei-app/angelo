# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Windows: whether this install can update itself, and the checks on a downloaded installer.

Contract: doc/angelo/updates_and_reports.rst, "Installing updates". Angelo
updates itself only where Windows Installer installed it **for this user**
(the MSI's default: ``%LOCALAPPDATA%\\Programs\\Angelo``, no administrator
prompt). Windows Installer is asked through ``msi.dll``: the products that
share Angelo's upgrade code, each one's install context (``AssignmentType``:
0 per user, 1 per machine) and folder (``InstallLocation``, which the MSI
records). A per-machine install (``ALLUSERS=1``, how studios deploy it) needs
an administrator for every change, so it keeps the notify-only behaviour, as
does anything Windows Installer did not install (a development build, a copied
folder).

The installer's SHA-256 is checked against the signed feed when it is
downloaded (``update_download``). When the running ``Angelo.exe`` carries a
valid Authenticode signature, the installer must carry a valid one from the
same publisher too (read with PowerShell's ``Get-AuthenticodeSignature``), so a
signed install never takes an unsigned or differently signed package. Only a
running app that reads as ``NotSigned`` (a development build, a preview) skips
the comparison; any other state, including a signature that cannot be read
(PowerShell blocked or timed out), refuses the installer, so the update falls
back to the notify card instead of installing unchecked.

The publisher is the certificate subject's validated legal name and country
(``publisher``), never the issuing CA or the certificate itself: a valid status
already means a chain to a trusted root, and the issuer changes legitimately
when Angelo's certificate comes from another CA, another intermediate, or a
service that issues short-lived certificates (Azure Artifact Signing's last three
days). Comparing the issuer refused those updates; comparing the name keeps
every other publisher out, because a CA validates the legal name it writes.
Folding is ASCII only (letter case, runs of spaces and tabs): any other
difference, a non-ASCII look-alike included, stays a difference. Releases hold
the name to ``angelo_identity.json``'s ``windows.authenticode_publisher`` with
``release_checks.py authenticode-publisher``, so two CAs writing it differently
fail the release, not every user's update.

Standard library only; no bpy. Blocking: call it from a worker thread.
"""

import ctypes
import json
import os
import re
import stat
import subprocess
from pathlib import Path

ERROR_SUCCESS, ERROR_MORE_DATA, ERROR_NO_MORE_ITEMS = 0, 234, 259
PER_USER, PER_MACHINE = "0", "1"
CREATE_NO_WINDOW = 0x08000000
SIGNATURE_SCRIPT = ("$s = Get-AuthenticodeSignature -LiteralPath $env:ANGELO_SIGNATURE_PATH; "
                    "[pscustomobject]@{status = [string]$s.Status; "
                    "subject = [string]$s.SignerCertificate.Subject; "
                    "issuer = [string]$s.SignerCertificate.Issuer} | ConvertTo-Json -Compress")


class InstallerError(Exception):
    """``code``: signature, missing."""

    def __init__(self, code, message=""):
        super().__init__(message or code)
        self.code = code


def _product_info(msi, product, name):
    size = ctypes.c_uint(512)
    buffer = ctypes.create_unicode_buffer(size.value)
    status = msi.MsiGetProductInfoW(product, name, buffer, ctypes.byref(size))
    if status == ERROR_MORE_DATA:
        size.value += 1
        buffer = ctypes.create_unicode_buffer(size.value)
        status = msi.MsiGetProductInfoW(product, name, buffer, ctypes.byref(size))
    return buffer.value if status == ERROR_SUCCESS else ""


def related_products(upgrade_code, msi=None):
    """``[(product code, assignment type, install location)]`` of every installed product with ``upgrade_code``."""
    if msi is None:
        msi = ctypes.WinDLL("msi")
    code = upgrade_code if upgrade_code.startswith("{") else "{%s}" % upgrade_code
    products, index = [], 0
    while index < 64:
        buffer = ctypes.create_unicode_buffer(39)
        status = msi.MsiEnumRelatedProductsW(code, 0, index, buffer)
        if status != ERROR_SUCCESS:
            break
        product = buffer.value
        products.append((product, _product_info(msi, product, "AssignmentType"),
                         _product_info(msi, product, "InstallLocation")))
        index += 1
    return products


def _same_folder(a, b):
    if not a or not b:
        return False
    id_a, id_b = _identity(a), _identity(b)
    if id_a is not None and id_b is not None:
        return id_a == id_b
    def norm(path):
        return os.path.normcase(os.path.abspath(str(path))).rstrip("\\/")
    return norm(a) == norm(b)


def _can_modify_folder(root):
    """Real NTFS write/delete permission check on Windows via Win32 ``CreateFileW`` (``os.access(..., W_OK)``
    ignores NTFS ACLs on Windows directories). Uses ``os.access`` only on non-Windows host tests."""
    if os.name != "nt":
        return os.access(root, os.W_OK)
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                           ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        create.restype = ctypes.c_void_p
        close = kernel.CloseHandle
        close.argtypes = [ctypes.c_void_p]
        close.restype = ctypes.c_int
    except (OSError, AttributeError):
        return False
    share_all = 0x7  # FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE
    invalid = ctypes.c_void_p(-1).value
    # FILE_ADD_FILE (0x2), OPEN_EXISTING (3), FILE_FLAG_BACKUP_SEMANTICS (0x02000000).
    h_dir = create(str(root), 0x2, share_all, None, 3, 0x02000000, None)
    if h_dir in (None, invalid):
        return False
    close(h_dir)
    # Check any existing version subfolder and .angelo_bytecode.pak without modifying them.
    try:
        entries = list(os.scandir(str(root)))
    except OSError:
        return False
    for entry in entries:
        if not entry.is_dir(follow_symlinks=False):
            continue
        pak = os.path.join(entry.path, ".angelo_bytecode.pak")
        try:
            pak_stat = os.lstat(pak)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return False   # Attribute/access error on pak: never treat an inaccessible archive as absent.
        if not stat.S_ISREG(pak_stat.st_mode):
            return False   # Non-regular path (e.g. directory/symlink) occupying .angelo_bytecode.pak cannot be replaced safely.
        h_sub = create(entry.path, 0x2, share_all, None, 3, 0x02000000, None)
        if h_sub in (None, invalid):
            return False
        close(h_sub)
        # Windows permits deletion via DELETE (0x00010000) on the file OR FILE_DELETE_CHILD (0x40) on parent.
        # ERROR_SHARING_VIOLATION (32) indicates a live lock rather than an ACL permission failure.
        h_pak = create(pak, 0x00010000, share_all, None, 3, 0x80, None)
        if h_pak not in (None, invalid):
            close(h_pak)
            continue
        err = ctypes.get_last_error()
        if err == 32:
            continue
        if err == 5:  # ERROR_ACCESS_DENIED: accept only if parent grants FILE_DELETE_CHILD.
            h_del = create(entry.path, 0x40, share_all, None, 3, 0x02000000, None)
            if h_del in (None, invalid):
                return False
            close(h_del)
            continue
        return False
    return True


def support(binary, upgrade_code, products=related_products):
    """``(reason, install folder)``: reason "" when this install can update itself, else ``machine``
    (installed for all users), ``location`` (not installed by Windows Installer, or not found) or
    ``permission``."""
    root = Path(binary).parent
    try:
        found = products(upgrade_code)
    except (OSError, AttributeError):
        return "location", root
    match = [p for p in found if _same_folder(p[2], root)]
    if not match:
        return "location", root
    if match[0][1] != PER_USER:
        return "machine", root
    if not _can_modify_folder(root):
        return "permission", root
    return "", root


def _powershell():
    system = os.environ.get("SystemRoot", r"C:\Windows")
    return os.path.join(system, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


def _subject_attributes(subject):
    """``{KEY: [values]}`` of an X.500 subject as .NET writes it ("CN=A, O=\"B, Inc.\", C=SG"): RDNs split on commas
    and plus signs outside double quotes, a quoted value's doubled quotes made single. Keys are upper case."""
    parts, current, quoted, index = [], [], False, 0
    while index < len(subject):
        char = subject[index]
        if char == '"':
            if quoted and subject[index + 1:index + 2] == '"':
                current.append('"')
                index += 1
            else:
                quoted = not quoted
        elif char in ",+" and not quoted:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
        index += 1
    parts.append("".join(current))
    attributes = {}
    for part in parts:
        key, sep, value = part.partition("=")
        if sep:
            attributes.setdefault(key.strip(" \t").upper(), []).append(value.strip(" \t"))
    return attributes


def publisher(subject):
    """The publisher a subject names: ``(kind, legal name, country)``, case and spacing folded, or ``None`` when it
    names none. An organization's certificate names it in O (kind "O"); a certificate without O names a person in CN
    (kind "CN"), so a person's certificate never matches an organization's of the same name. A subject with two
    values for one of them (no CA issues one) names no publisher."""
    attributes = _subject_attributes(subject or "")
    kind = "O" if "O" in attributes else "CN"
    names = attributes.get(kind) or []
    countries = attributes.get("C") or [""]
    if len(names) != 1 or len(countries) != 1 or not names[0]:
        return None
    return kind, _fold(names[0]), _fold(countries[0])


def publisher_named(name, country):
    """The publisher ``publisher`` returns for an organization's certificate with this legal name and country."""
    return "O", _fold(name), _fold(country)


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _fold(text):
    """ASCII letter case and runs of ASCII spaces and tabs only; every other character stays itself."""
    return re.sub(r"[ \t]+", " ", text.strip(" \t")).translate(_ASCII_LOWER)


def authenticode(path, runner=subprocess.run):
    """``{"status", "subject", "issuer"}`` of ``path``'s Authenticode signature (status "Unknown" when unreadable)."""
    env = dict(os.environ, ANGELO_SIGNATURE_PATH=str(path))
    try:
        result = runner([_powershell(), "-NoProfile", "-NonInteractive", "-Command", SIGNATURE_SCRIPT],
                        capture_output=True, text=True, timeout=120, env=env, creationflags=CREATE_NO_WINDOW)
        document = json.loads(result.stdout or "{}") if result.returncode == 0 else {}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        document = {}
    if not isinstance(document, dict):
        document = {}
    return {"status": str(document.get("status") or "Unknown"), "subject": str(document.get("subject") or ""),
            "issuer": str(document.get("issuer") or "")}


def check_installer(msi, running_exe, signature=authenticode):
    """Raise ``InstallerError`` unless ``msi`` may replace the running install (see the module text)."""
    if not Path(msi).is_file():
        raise InstallerError("missing", "The installer is gone")
    running = signature(running_exe)
    if running["status"] == "NotSigned":
        return   # An unsigned build: the signed feed's SHA-256 is the whole check, as for the download itself.
    if running["status"] != "Valid":
        raise InstallerError("signature", "Angelo could not confirm its own signature (%s)" % running["status"])
    package = signature(msi)
    expected = publisher(running["subject"])
    if expected is None or package["status"] != "Valid" or publisher(package["subject"]) != expected:
        raise InstallerError("signature", "The installer is not signed by Angelo's publisher")


def _image_paths():
    """``[(pid, path)]`` of the processes this user may query, each named by the file Windows runs for it
    (``QueryFullProcessImageNameW``); None when the process list cannot be read (not Windows)."""
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi_ids = (ctypes.c_ulong * 4096)()
        needed = ctypes.c_ulong()
        if not ctypes.WinDLL("psapi").EnumProcesses(psapi_ids, ctypes.sizeof(psapi_ids), ctypes.byref(needed)):
            return None
    except (OSError, AttributeError):
        return None
    found = []
    for pid in psapi_ids[:needed.value // ctypes.sizeof(ctypes.c_ulong)]:
        handle = kernel.OpenProcess(0x1000, False, pid) if pid else None   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            continue
        try:
            size = ctypes.c_ulong(1024)
            buffer = ctypes.create_unicode_buffer(size.value)
            if kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                found.append((pid, buffer.value))
        finally:
            kernel.CloseHandle(handle)
    return found


def _identity(path):
    try:
        status = os.stat(path)   # The volume and file index, links and junctions followed.
    except (OSError, ValueError):
        return None
    return status.st_dev, status.st_ino


def other_instances(executable_path, own_pid, processes=_image_paths):
    """Process ids of other copies of this install's ``Angelo.exe`` (Windows only; [] when it cannot tell).

    Compared as files, not as spellings: the path Angelo was started from may be a short (8.3) name, a junction or
    symbolic link to the install folder, a substituted drive or another letter case, and Windows names the other
    process by the path it opened. Every process is looked at, whatever its file is called (one ``stat`` each, a
    few tens of milliseconds once per Restart to Update): a link of another name to Angelo.exe is still Angelo."""
    listed = processes()
    if not listed:
        return []
    wanted, real = _identity(executable_path), os.path.realpath(str(executable_path))
    found = []
    for pid, path in listed:
        if pid == own_pid or not path:
            continue
        if wanted is not None:
            same = _identity(path) == wanted
        else:   # The running file cannot be read: its final spelling.
            same = _same_folder(os.path.realpath(path), real)
        if same:
            found.append(pid)
    return found
