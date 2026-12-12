# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Claude Code's settings documents that hold deny-read rules, as ``policy_sources.Source`` (policy_deny_read).

Sources (https://code.claude.com/docs/en/settings, .../permissions, .../managed-settings):

* managed: ``managed-settings.json`` and ``managed-settings.d/*.json`` in the system folder (macOS
  ``/Library/Application Support/ClaudeCode``, Linux ``/etc/claude-code``, Windows
  ``C:\\Program Files\\ClaudeCode``); Windows' policy value ``Settings`` under ``HKLM`` and ``HKCU``
  ``SOFTWARE\\Policies\\ClaudeCode`` (machine-only ``REG_EXPAND_SZ`` expansion); macOS managed preferences
  ``com.anthropic.claudecode`` (machine and current user in ``/Library/Managed Preferences``); WSL inherited Windows
  settings and registry;
* server-managed: ``remote-settings.json`` (beside its signature/consent traces) in Claude Code's config folder;
* the person's: ``settings.json`` in ``CLAUDE_CONFIG_DIR`` (else ``~/.claude``) and the launch folder when different;
* project and local: ``.claude/settings.json`` and ``.claude/settings.local.json`` in the working and context folders.

From each: ``permissions.deny`` entries for ``Read``/``Grep``/``Glob``/``LS``/``NotebookRead`` and
``sandbox.filesystem.denyRead`` paths. Claude's gitignore spelling maps ``//path`` absolute (``//c/...`` Windows
drive), ``~/path`` home, ``/path`` and ``./path`` project-relative, bare name without ``/`` any depth in project.
A ``!`` carve-out is not applied (Angelo denies wider); bare tool denial (every file) and explicit null/bad types
are reported as problems (fail closed). Standard library only; no bpy.
"""

import os
import subprocess
import sys
from pathlib import Path

from .policy_sources import (PLACE_FILE, PLACE_GROUP_POLICY, PLACE_PROFILE, PREFERENCE_UNREADABLE, REGISTRY_TYPE,
                             REGISTRY_UNREADABLE, Source, home as startup_home, listing, organization, personal_file,
                             registry_text, text_file)
from .ui_text import n_

PLACE_SERVER = n_("the {runtime} settings your organization's server sent ({name})")
SERVER_MISSING = n_("Claude Code kept a record of them but not the settings themselves")
EVERYTHING = n_("the rule denies reading every file")
UNREADABLE = n_("the file can't be read or isn't valid JSON")

SYSTEM = {"darwin": "/Library/Application Support/ClaudeCode", "linux": "/etc/claude-code",
          "win32": r"C:\Program Files\ClaudeCode"}
MDM_FOLDER = "/Library/Managed Preferences"
MDM_DOMAIN = "com.anthropic.claudecode"
POLICY_KEY = r"SOFTWARE\Policies\ClaudeCode"
POLICY_VALUE = "Settings"
RUNTIME = "Claude Code"
CLAUDE_READ_TOOLS = frozenset({"read", "grep", "glob", "ls", "notebookread"})
SERVER_MANAGED = "remote-settings.json"
SERVER_TRACES = (SERVER_MANAGED + ".signature.json", SERVER_MANAGED + ".signature-iat.json",
                 "remote-settings-consent.json", "remote-settings-helper-consent")
WSL_SYSTEM = "/mnt/c/Program Files/ClaudeCode"   # Windows' C:\Program Files\ClaudeCode through DrvFs.
_said = set()


def _system(platform):
    return Path(SYSTEM.get(platform, SYSTEM["linux"]))


def _registry(hive, registry=None):
    label = "%s\\%s (%s)" % (hive, POLICY_KEY, POLICY_VALUE)
    value, problem = registry_text(hive, POLICY_KEY, POLICY_VALUE, registry=registry)
    if problem is not None:
        return organization(Source(label, RUNTIME, "json", "claude", SYSTEM["win32"], None, problem),
                            PLACE_GROUP_POLICY)
    if value is None:
        return None
    return organization(Source(label, RUNTIME, "json", "claude", SYSTEM["win32"], value), PLACE_GROUP_POLICY)


def _plist(path):
    import plistlib
    from . import policy_owner
    try:
        data = policy_owner.read(path)
    except FileNotFoundError:
        if os.path.lexists(path):
            return organization(Source(str(path), RUNTIME, "data", "claude", "/", None, (PREFERENCE_UNREADABLE, {})),
                                PLACE_PROFILE)
        return None
    except OSError:
        return organization(Source(str(path), RUNTIME, "data", "claude", "/", None, (PREFERENCE_UNREADABLE, {})),
                            PLACE_PROFILE)
    try:
        loaded = plistlib.loads(data)
    except (ValueError, plistlib.InvalidFileException, OverflowError):
        return organization(Source(str(path), RUNTIME, "data", "claude", "/", None, (PREFERENCE_UNREADABLE, {})),
                            PLACE_PROFILE)
    if not isinstance(loaded, dict):
        return organization(Source(str(path), RUNTIME, "data", "claude", "/", None, (PREFERENCE_UNREADABLE, {})),
                            PLACE_PROFILE)
    return organization(Source(str(path), RUNTIME, "data", "claude", "/", loaded), PLACE_PROFILE)


def _user_name():
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_name
    except (ImportError, KeyError, OSError):
        return os.environ.get("USER") or ""


def server_managed(folder):
    """The server-managed settings Claude Code keeps in ``folder``, an organization's source: None when it left no
    trace of any; unreadable when it left a trace but no body Angelo can read."""
    body = organization(text_file(Path(folder) / SERVER_MANAGED, RUNTIME, "json", "claude"), PLACE_SERVER)
    if body is not None:
        return body
    traces = [name for name in SERVER_TRACES if os.path.lexists(Path(folder) / name)]
    if not traces:
        return None
    return organization(Source(str(Path(folder) / SERVER_MANAGED), RUNTIME, "json", "claude", str(folder), None,
                               (SERVER_MISSING, {})), PLACE_SERVER)


def wsl(environ=None):
    """Whether this Linux is WSL, where Claude Code can inherit the Windows policy chain (review MUST 5)."""
    environ = os.environ if environ is None else environ
    if environ.get("WSL_DISTRO_NAME") or environ.get("WSL_INTEROP"):
        return True
    try:
        with open("/proc/sys/kernel/osrelease", "rb") as handle:
            return b"microsoft" in handle.read(256).lower()
    except OSError:
        return False


def _wsl_registry(hive, run=None):
    """The Windows policy value seen from WSL through ``reg.exe``: None when absent; unreadable when Windows can't be
    asked or answers in a way Angelo can't read."""
    label = "%s\\%s (%s)" % (hive, POLICY_KEY, POLICY_VALUE)
    short = {"HKEY_LOCAL_MACHINE": "HKLM", "HKEY_CURRENT_USER": "HKCU"}[hive]
    try:
        if run is None:
            from .child_process import run
        done = run(["reg.exe", "query", "%s\\%s" % (short, POLICY_KEY), "/v", POLICY_VALUE], capture_output=True,
                   timeout=10, stdin=subprocess.DEVNULL)
    except Exception:
        return organization(Source(label, RUNTIME, "json", "claude", WSL_SYSTEM, None, (REGISTRY_UNREADABLE, {})),
                            PLACE_GROUP_POLICY)
    out = done.stdout or ""
    if isinstance(out, bytes):
        out = out.decode("utf-8", "replace")
    err = getattr(done, "stderr", None) or ""
    if isinstance(err, bytes):
        err = err.decode("utf-8", "replace")
    err_low = err.lower()
    if done.returncode != 0:
        if (done.returncode == 1 and not out.strip() and "access is denied" not in err_low
                and ("unable to find" in err_low or "cannot find" in err_low)):
            return None
        return organization(Source(label, RUNTIME, "json", "claude", WSL_SYSTEM, None, (REGISTRY_UNREADABLE, {})),
                            PLACE_GROUP_POLICY)
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3 and parts[0] == POLICY_VALUE:
            if parts[1] not in ("REG_SZ", "REG_EXPAND_SZ"):
                return organization(Source(label, RUNTIME, "json", "claude", WSL_SYSTEM, None, (REGISTRY_TYPE, {})),
                                    PLACE_GROUP_POLICY)
            return organization(Source(label, RUNTIME, "json", "claude", WSL_SYSTEM, parts[2]), PLACE_GROUP_POLICY)
    return organization(Source(label, RUNTIME, "json", "claude", WSL_SYSTEM, None, (REGISTRY_UNREADABLE, {})),
                        PLACE_GROUP_POLICY)


def _managed_files(system):
    found = [organization(text_file(system / "managed-settings.json", RUNTIME, "json", "claude"), PLACE_FILE)]
    names, problem = listing(system / "managed-settings.d", lambda name: name.endswith(".json"), RUNTIME)
    if problem is not None:
        found.append(organization(problem._replace(form="json", kind="claude"), PLACE_FILE))
    for name in names:
        found.append(organization(text_file(system / "managed-settings.d" / name, RUNTIME, "json", "claude",
                                            listed=True), PLACE_FILE))
    return found


def personal_folder(environ=None):
    environ = os.environ if environ is None else environ
    return environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")


def claude_sources(workspace=None, launch_folder=None, platform=None, environ=None):
    """Every Claude Code source for a launch in ``workspace`` whose ``CLAUDE_CONFIG_DIR`` is ``launch_folder``."""
    platform = platform or sys.platform
    environ = os.environ if environ is None else environ
    system = _system(platform)
    found = _managed_files(system)
    if platform.startswith("linux") and wsl(environ):
        found += _managed_files(Path(WSL_SYSTEM)) + [_wsl_registry(hive) for hive in ("HKEY_LOCAL_MACHINE",
                                                                                      "HKEY_CURRENT_USER")]
    if platform == "win32":
        found += [_registry(hive) for hive in ("HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER")]
    if platform == "darwin":
        found.append(_plist(Path(MDM_FOLDER) / (MDM_DOMAIN + ".plist")))
        user = _user_name()
        if user and "/" not in user and user not in {".", ".."}:
            found.append(_plist(Path(MDM_FOLDER) / user / (MDM_DOMAIN + ".plist")))
    default = Path.home() / ".claude" / "settings.json"
    folders = [personal_folder(environ)]
    if launch_folder and os.path.normcase(os.path.abspath(launch_folder)) != os.path.normcase(
            os.path.abspath(folders[0])):
        folders.append(str(launch_folder))
    for folder in folders:
        path = Path(folder) / "settings.json"
        found.append(text_file(path, RUNTIME, "json", "claude",
                               personal_file(path, default, environ.get("CLAUDE_CONFIG_DIR"))))
        found.append(server_managed(folder))
    if workspace:
        found += [text_file(Path(workspace) / ".claude" / name, RUNTIME, "json", "claude")
                  for name in ("settings.json", "settings.local.json")]
    return [source for source in found if source is not None]


def signature_paths(workspace=None, launch_folder=None, projects=(), platform=None, environ=None):
    """The files ``claude_sources`` reads (for ``policy_sources.signature``)."""
    platform = platform or sys.platform
    environ = os.environ if environ is None else environ
    system = _system(platform)
    systems = [system] + ([Path(WSL_SYSTEM)] if platform.startswith("linux") and wsl(environ) else [])
    paths = []
    for base in systems:
        paths.append(base / "managed-settings.json")
        try:
            paths += sorted((base / "managed-settings.d").glob("*.json"))
        except OSError:
            pass
    if platform == "darwin":
        paths.append(Path(MDM_FOLDER) / (MDM_DOMAIN + ".plist"))
        user = _user_name()
        if user and "/" not in user and user not in {".", ".."}:
            paths.append(Path(MDM_FOLDER) / user / (MDM_DOMAIN + ".plist"))
    folders = [personal_folder(environ)]
    if launch_folder and launch_folder not in folders:
        folders.append(str(launch_folder))
    for folder in folders:
        paths += [Path(folder) / "settings.json", Path(folder) / SERVER_MANAGED]
        paths += [Path(folder) / name for name in SERVER_TRACES]
    for folder in (workspace, *projects):
        if folder:
            paths += [Path(folder) / ".claude" / "settings.json", Path(folder) / ".claude" / "settings.local.json"]
    return [str(p) for p in paths]


def extract(settings, bad_value_template):
    """``(patterns, problems)`` of one Claude Code settings dict. Explicit ``null`` or wrong type is a problem
    (review MUST 7), never silent absence."""
    found, problems = [], []
    if "permissions" in settings:
        permissions = settings["permissions"]
        if not isinstance(permissions, dict):
            return found, [(bad_value_template, {"key": "permissions"})]
        if "deny" in permissions:
            deny = permissions["deny"]
            if not isinstance(deny, list) or not all(isinstance(entry, str) for entry in deny):
                problems.append((bad_value_template, {"key": "permissions.deny"}))
            else:
                for raw in deny:
                    entry = raw.strip()
                    head, sep, rest = entry.partition("(")
                    if head.strip().casefold() not in CLAUDE_READ_TOOLS:
                        continue
                    if not sep:
                        found.append(("everything", entry))
                    elif rest.endswith(")"):
                        inner = rest[:-1].strip()
                        found.append(("everything", entry) if not inner else ("rule", inner))
                    else:
                        problems.append((bad_value_template, {"key": "permissions.deny"}))
    if "sandbox" in settings:
        sandbox = settings["sandbox"]
        if not isinstance(sandbox, dict):
            problems.append((bad_value_template, {"key": "sandbox"}))
            return found, problems
        if "filesystem" in sandbox:
            filesystem = sandbox["filesystem"]
            if not isinstance(filesystem, dict):
                problems.append((bad_value_template, {"key": "sandbox.filesystem"}))
            elif "denyRead" in filesystem:
                deny_read = filesystem["denyRead"]
                if not isinstance(deny_read, list) or not all(isinstance(p, str) and p.strip() for p in deny_read):
                    problems.append((bad_value_template, {"key": "sandbox.filesystem.denyRead"}))
                else:
                    found += [("sandbox", p.strip()) for p in deny_read]
    return found, problems


def to_rule(kind, text, platform, home=None):
    """One Claude pattern as ``(where, text)`` (``"absolute"`` or ``"workspace"``), or None for a ``!`` carve-out.
    ``//`` absolute (``//c/...`` Windows drive), ``~/`` home, ``/`` or ``./`` project-relative, no ``/`` any depth."""
    if text.startswith("!"):
        return None
    home = startup_home() if home is None else home
    if kind == "sandbox":
        if text == "~" or text.startswith("~/") or (platform == "win32" and text.startswith("~\\")):
            return "absolute", home + text[1:]
        if text.startswith("/") or (len(text) > 2 and text[1] == ":") or text.startswith("\\\\"):
            return "absolute", text
        return "workspace", (text[2:] if text.startswith("./") else text).rstrip("/")
    if text.startswith("//"):
        rest = text[2:]
        if platform == "win32" and len(rest) >= 1 and rest[0].isalpha() and (len(rest) == 1 or rest[1] == "/"):
            return "absolute", rest[0].upper() + ":" + rest[1:]
        return "absolute", "/" + rest
    if text == "~" or text.startswith("~/") or (platform == "win32" and text.startswith("~\\")):
        return "absolute", home + text[1:]
    if text.startswith("./"):
        return "workspace", text[2:].rstrip("/")
    if text.startswith("/"):
        return "workspace", text[1:].rstrip("/")
    stripped = text.rstrip("/")
    return "workspace", stripped if "/" in stripped else "**/" + stripped


def registry_stamp():
    """Windows' policy values as text, for ``policy_sources.signature`` (a registry change has no file time)."""
    found = []
    for hive in ("HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER"):
        item = _registry(hive)
        found.append(None if item is None else (item.text, item.detail))
    return tuple(found)


def wsl_registry_stamp(run=None):
    """Windows' policy values seen from WSL through ``reg.exe``, for ``policy_sources.signature``."""
    found = []
    for hive in ("HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER"):
        item = _wsl_registry(hive, run=run)
        found.append(None if item is None else (item.text, item.detail))
    return tuple(found)


def say_once(message):
    if message not in _said:
        _said.add(message)
        print("Angelo: " + message)
