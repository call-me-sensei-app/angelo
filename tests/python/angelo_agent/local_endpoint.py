# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the external-app GUI fixtures ask about the local connection, on every platform (no Blender; stdlib only).

The listener is a Unix socket on macOS and Linux and a named pipe on Windows (doc/angelo/external_cli.rst), so a
fixture asks here instead of reading a socket file's mode bits or running ``lsof``:

* ``address(record)``: the endpoint record's socket path or pipe name; ``present(address)``: whether it still exists
  (a socket file; a pipe is looked up in the pipe namespace's listing, which never connects to it).
* ``private_facts(endpoint, record)``: the owner-only checks as booleans (POSIX: modes 0600/0700 and the runtime
  folder; Windows: the access lists of the record and its folder, and the pipe's name).
* ``listening(pid)`` and ``inet_text(pid)``: a process's listening TCP/UDP sockets (``lsof`` on POSIX, ``netstat
  -ano`` on Windows), as ``127.0.0.1:52345`` / ``[::1]:80`` / ``*:8080`` names, and every inet socket as text.
* ``private_home(folders)``: the variables Windows programs take their home and temp folders from (``USERPROFILE``,
  ``APPDATA``, ``LOCALAPPDATA``, ``TEMP``, ``TMP``), pointed into the fixture's private folders; empty elsewhere,
  where ``HOME`` and ``TMPDIR`` already are. Without them an app's settings would be written to the real profile.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

WINDOWS = os.name == "nt"
_NETSTAT = re.compile(r"^\s*(TCP|UDP)\s+(\S+)\s+(\S+)\s+(?:(\S+)\s+)?(\d+)\s*$")


def address(record):
    return record.get("pipe") or record.get("socket")


def present(name):
    """Whether the socket file or pipe ``name`` exists, without connecting to it."""
    if name.startswith("\\\\.\\pipe\\"):
        try:
            return name[len("\\\\.\\pipe\\"):] in os.listdir("\\\\.\\pipe\\")
        except OSError:
            return False
    return Path(name).exists()


def private_facts(endpoint, record, runtime_directory=None):
    """``{check name: bool}`` for the endpoint record and the address it names, as each platform keeps them private."""
    endpoint = Path(endpoint)
    if WINDOWS:
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
        from angelo_agent import external_cli_protocol, windows_private
        pipe = record.get("pipe") or ""
        return {"endpoint_owner_only": windows_private.private(endpoint),
                "cli_folder_owner_only": windows_private.private(endpoint.parent),
                "pipe_named_in_the_local_namespace": bool(external_cli_protocol.PIPE_NAME.fullmatch(pipe))
                and "socket" not in record,
                "pipe_listening": present(pipe)}
    socket_path = Path(record["socket"])
    return {"endpoint_owner_only": os.stat(endpoint).st_mode & 0o777 == 0o600,
            "runtime_directory_private_and_isolated": os.stat(socket_path.parent).st_mode & 0o777 == 0o700
            and (runtime_directory is None or socket_path.parent == Path(runtime_directory)),
            "socket_owner_only": os.stat(socket_path).st_mode & 0o777 == 0o600}


def _netstat(pid):
    text = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, timeout=30,
                          encoding="utf-8", errors="replace").stdout
    rows = []
    for line in text.splitlines():
        match = _NETSTAT.match(line)
        if match and match.group(5) == str(pid):
            rows.append(match.groups())
    return rows


def listening(pid=None):
    """``pid``'s listening sockets (this process by default), sorted."""
    pid = os.getpid() if pid is None else pid
    if WINDOWS:
        return sorted(local for kind, local, _remote, state, _pid in _netstat(pid)
                      if (kind == "TCP" and state == "LISTENING"))
    text = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-i", "-FfnT"], capture_output=True, text=True,
                          timeout=30).stdout
    found, name, is_listening = [], None, False
    for line in text.splitlines() + ["f"]:
        if line.startswith("f"):
            if is_listening and name:
                found.append(name)
            name, is_listening = None, False
        elif line.startswith("n"):
            name = line[1:]
        elif line == "TST=LISTEN":
            is_listening = True
    return sorted(found)


def inet_text(pid=None):
    """Every inet socket of ``pid`` as text, for a report (a listening TCP one says LISTEN on every platform)."""
    pid = os.getpid() if pid is None else pid
    if WINDOWS:
        return "\n".join(" ".join(part for part in row if part).replace("LISTENING", "LISTEN") for row in _netstat(pid))
    return subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-i"], capture_output=True, text=True,
                          timeout=30).stdout.strip()


def private_home(folders):
    """Windows' home and temp variables inside the fixture's private ``home`` and ``tmp`` folders."""
    if not WINDOWS:
        return {}
    home, tmp = Path(folders["home"]), Path(folders["tmp"])
    for path in (home / "AppData" / "Roaming", home / "AppData" / "Local"):
        path.mkdir(parents=True, exist_ok=True)
    return {"USERPROFILE": str(home), "APPDATA": str(home / "AppData" / "Roaming"),
            "LOCALAPPDATA": str(home / "AppData" / "Local"), "TEMP": str(tmp), "TMP": str(tmp)}


def make_private(folder):
    """A folder only this user can use: mode 0700, or this user's access list on Windows."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if WINDOWS:
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
        from angelo_agent import windows_private
        windows_private.make_private(folder)
    else:
        os.chmod(folder, 0o700)


def program_root(prefix):
    """A new folder for a suite's stand-in programs that Angelo's own search may run them from on every machine.

    Off Windows: a fresh temporary folder, as before. On Windows the trust rule (``windows_private.program_place``)
    refuses programs in a folder another account can change, under one whose folders above let others delete or
    re-permission what they hold, or under one whose access list this account cannot read. No one base suits every
    machine: a suite's output root under ``C:\\angelo`` (a release VM's) inherits Authenticated Users: Modify from the
    drive's root and TEMP is often moved into it; ``%SystemRoot%\\Temp`` lets a standard user add a folder but not
    read its access list (only administrators pass there). So the bases are tried in turn, each with a new folder
    given this account's protected access list, and the first that passes the rule is used: the profile's own Local
    AppData (the profile Windows records for this account, so a fixture's variables never move it),
    ``%SystemRoot%\\Temp``, then TEMP.
    When none passes the suite stops naming, for each, the folder that failed and why."""
    import shutil
    import tempfile
    if not WINDOWS:
        return Path(tempfile.mkdtemp(prefix=prefix))
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
    from angelo_agent import windows_private
    reasons = []
    for base in _program_bases():
        try:
            folder = Path(tempfile.mkdtemp(prefix=prefix, dir=base))
        except OSError as error:
            reasons.append("%s: cannot make a folder there (%s)" % (base, error))
            continue
        windows_private.make_private(folder)
        if windows_private.program_place_trusted(folder):
            return folder
        reasons.append(_refusal(folder))
        shutil.rmtree(folder, ignore_errors=True)
    raise RuntimeError("no folder passes Angelo's trust rule for programs (windows_private.program_place): "
                       + "; ".join(reasons))


def _program_bases():
    """Where ``program_root`` may make its folder on Windows, in the order tried (existing folders, no repeats)."""
    import tempfile
    import winreg
    from angelo_agent import file_owner
    bases = []
    try:   # The profile Windows keeps for this account's SID: no variable a fixture sets can move it.
        key = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList" + "\\" + file_owner._windows_own()[0]
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as opened:
            profile = winreg.QueryValueEx(opened, "ProfileImagePath")[0]
        bases.append(Path(winreg.ExpandEnvironmentStrings(profile)) / "AppData" / "Local")
    except OSError:
        pass
    bases += [Path(os.environ.get("SystemRoot") or "C:\\Windows") / "Temp", Path(tempfile.gettempdir())]
    seen, kept = set(), []
    for base in bases:
        key = os.path.normcase(str(base))
        if key not in seen and base.is_dir():
            seen.add(key)
            kept.append(base)
    return kept


def _refusal(folder):
    """Which folder on ``folder``'s way the trust rule refused, and why: its owner, another account's entry, or the
    error reading it (the rule itself only answers None)."""
    from angelo_agent import file_owner, windows_private
    own = set(file_owner._windows_own())
    trusted = windows_private.PROGRAM_OWNERS | own | windows_private.domain_admins(file_owner._windows_own()[0])
    for place, mask, here_only in [(folder, windows_private.CHANGE, False),
                                   *((parent, windows_private._PARENT_CHANGE, True) for parent in folder.parents)]:
        try:
            owner, found = file_owner._windows_owner(place), windows_private.entries(place)
        except OSError as error:
            return "%s: cannot read its owner or access list (%s)" % (place, error)
        if not windows_private._judged(owner, found, trusted, mask, here_only):
            others = sorted({sid for _kind, flags, granted, sid in found or ()
                             if granted & mask and not (here_only and flags & 0x08) and sid not in trusted})
            return "%s: owner %s, others who may change it %s" % (place, owner, others or "none")
    return "%s: refused (a link on the way?)" % folder
