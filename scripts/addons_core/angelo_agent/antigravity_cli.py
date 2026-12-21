# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The official Antigravity CLI for a Gemini subscription connection: which file runs, and with what environment.

Contract: doc/angelo/ai_providers.rst, "Gemini subscription". No bpy. The connection's home folder is
``antigravity_home``'s.

* **Discovery**: ``cli_runtime.find_executable("agy")``, the same fixed rules as Claude Code and Codex (PATH, then the
  CLI's documented install folders: ``~/.local/bin`` on macOS and Linux, ``%LOCALAPPDATA%\\agy\\bin`` on Windows, among
  the known folders), and C's ``may_run`` when it starts (``cli_runtime.launch``).
* **Provenance** (``require_provenance``): the name is resolved to its real file, and that file is what runs. On macOS
  and Linux the file must be a regular file owned by this user or root, and neither it nor any folder above it may be
  changeable by another account (group or other write, except a root-owned sticky folder such as /tmp). On macOS its
  code signature must be valid and Google's own (``MAC_REQUIREMENT``: Developer ID, team EQHXZ8M8AV, as Google signs
  the CLI); on Windows its Authenticode signature must be valid and Google LLC's (``windows_signer``), on top of
  ``cli_windows.which_trusted``'s folder checks. Linux has no vendor signature for the CLI: there the file system
  checks are the whole rule (doc: "Known limits"). Then ``version`` reads ``agy --version``, with the launch's own
  environment, and a version below the floor in ``cli_runtime.RUNTIMES["agy"]`` is refused.
* **Environment** (``environment``): no API key, Application Default Credentials, Cloud project or endpoint variable
  reaches the child (``DROPPED``), no dynamic-loader variable (``runtime_environment.without_loader``), every
  folder the CLI could read a profile from points into the connection's home (``HOME``, the XDG folders, and on
  Windows ``USERPROFILE``, ``APPDATA`` and ``LOCALAPPDATA``), and ``AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1`` forces
  ``agy`` (1.5.16+) to keep OAuth tokens in that private home instead of the shared OS keyring (Windows Credential
  Manager, macOS Keychain, Linux Secret Service), so the only way it can authenticate is a Google sign-in kept for
  that home.
"""

import os
import re
import stat
import subprocess
import sys
from pathlib import Path

from .cli_runtime import RUNTIMES, chosen, find_executable, run_cli, with_runtime_path
from .protocol import RpcError

NAME = "agy"
SERVER = "angelo"   # Angelo's MCP server's name in every session and in the allow rule (the model reads it).


def launch_id():
    """A launch's own id for its workspace and lease (``antigravity_workspaces``), never shown to the model:
    ``angelo`` and 12 random lowercase hex digits. The server's name stays ``SERVER``: a random one cost ~1,800 input
    tokens per session (coordinator ruling, 2026-12-02); a foreign server is kept out by isolation instead (the home
    holds only Angelo's settings and each workspace starts empty)."""
    import secrets
    return SERVER + secrets.token_hex(6)
GOOGLE_TEAM = "EQHXZ8M8AV"   # Google LLC's Apple Developer ID team (``codesign -dv`` of the CLI, 2026-11-30).
MAC_REQUIREMENT = 'anchor apple generic and certificate leaf[subject.OU] = "%s"' % GOOGLE_TEAM
WINDOWS_SIGNER = "Google LLC"
# Variables that would give the child another way to authenticate, another endpoint or another profile (Google's
# Antigravity install guide, read 2026-11-30: GEMINI_API_KEY with modelProvider, AGY_ADC_AUTH with Application Default
# Credentials, GOOGLE_CLOUD_PROJECT / _LOCATION / _QUOTA_PROJECT, GOOGLE_GEMINI_BASE_URL), and the ones Google's other
# SDKs read for the same purposes. The profile folders are set to the home (``environment``).
DROPPED = frozenset({"GEMINI_API_KEY", "GOOGLE_API_KEY", "AGY_ADC_AUTH", "GOOGLE_APPLICATION_CREDENTIALS",
                     "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "GOOGLE_CLOUD_QUOTA_PROJECT",
                     "GOOGLE_CLOUD_REGION", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GEMINI_BASE_URL",
                     "GEMINI_BASE_URL", "CLOUDSDK_CONFIG", "CLOUDSDK_CORE_PROJECT", "GCLOUD_PROJECT",
                     "GOOGLE_OAUTH_ACCESS_TOKEN", "USERPROFILE", "HOME", "HOMEDRIVE", "HOMEPATH", "APPDATA",
                     "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
                     "XDG_RUNTIME_DIR_OVERRIDE", "NODE_OPTIONS", "PYTHONPATH", "PYTHONHOME", "BASH_ENV", "ENV"})
DROPPED_PREFIXES = ("ANTIGRAVITY_", "AGY_", "GEMINI_", "VERTEX", "CLOUDSDK_")


def find():
    """The real file to run (``cli_runtime.find_executable``), its provenance checked; RpcError when there is none."""
    return require_provenance(find_executable(NAME, chosen(NAME)))


def _changeable_by_others(mode):
    return bool(mode & (stat.S_IWGRP | stat.S_IWOTH))


def require_provenance(executable, platform=None, uid=None, signature=None):
    """The real file ``executable`` names, when it passes the module docstring's rules; else RpcError.
    ``signature`` replaces the platform's signature check (tests)."""
    platform = platform or sys.platform
    try:
        real = os.path.realpath(executable)
    except (TypeError, ValueError) as error:
        raise _refusal(executable) from error
    if platform != "win32":
        uid = os.getuid() if uid is None else uid
        try:
            info = os.stat(real)
        except OSError as error:
            raise _refusal(executable) from error
        if not stat.S_ISREG(info.st_mode) or info.st_uid not in (uid, 0) or _changeable_by_others(info.st_mode):
            raise _refusal(real)
        folder = os.path.dirname(real)
        while True:
            try:
                parent = os.stat(folder)
            except OSError as error:
                raise _refusal(real) from error
            sticky_root = parent.st_uid == 0 and parent.st_mode & stat.S_ISVTX
            if parent.st_uid not in (uid, 0) or (_changeable_by_others(parent.st_mode) and not sticky_root):
                raise _refusal(real)
            above = os.path.dirname(folder)
            if above == folder:
                break
            folder = above
    check = signature or {"darwin": mac_signed, "win32": windows_signed}.get(platform)
    if check is not None and not check(real):
        raise _unsigned(real)
    return real


def signature_environment(**values):
    """A signature check's environment: the variables every child keeps (``essential_environment``), then
    ``values``; nothing else of Angelo's environment."""
    from . import essential_environment
    return essential_environment.environment(**values)


def mac_signed(path):
    """Whether ``path``'s code signature is valid and Google's (``MAC_REQUIREMENT``), by Apple's own codesign."""
    try:
        from . import child_process
        result = child_process.run(["/usr/bin/codesign", "--verify", "--strict", "-R=" + MAC_REQUIREMENT, path],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=60, env=signature_environment(PATH="/usr/bin:/bin"))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def windows_signed(path):
    """Whether ``path``'s Authenticode signature is valid and Google LLC's, read by Windows PowerShell's
    ``Get-AuthenticodeSignature`` (the path passed in the environment, never in the command text)."""
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    shell = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    script = ("$s = Get-AuthenticodeSignature -LiteralPath $env:ANGELO_SIGNED_FILE; "
              "if ($s.Status -eq 'Valid') { $s.SignerCertificate.Subject }")
    try:
        from . import child_process
        result = child_process.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                                   env=signature_environment(SYSTEMROOT=root, ANGELO_SIGNED_FILE=path),
                                   capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and windows_signer(result.stdout)


def windows_signer(subject):
    """Whether a certificate subject (``CN=Google LLC, O=Google LLC, ...``) names Google LLC as its organization."""
    fields = [part.strip() for part in (subject or "").strip().split(",")]
    return "O=" + WINDOWS_SIGNER in fields


def _refusal(path):
    from . import gemini_subscription
    return gemini_subscription.failure(gemini_subscription.UNTRUSTED_FILE, path=os.fspath(path))


def _unsigned(path):
    from . import gemini_subscription
    return gemini_subscription.failure(gemini_subscription.UNSIGNED, path=os.fspath(path))


# ``1.5.12``, optionally with a pre-release or build suffix (``1.6.0-rc.1``), which counts as its release.
VERSION_PATTERN = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.\-]+)?")


def parse_version(text):
    """``(major, minor, patch)`` of ``agy --version``'s output: one line whose last word is the version (``1.5.12``
    alone, as 1.3.5 prints it, or after the program's name), else None."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if len(lines) != 1:
        return None
    match = VERSION_PATTERN.fullmatch(lines[0].split()[-1])
    return tuple(int(part) for part in match.groups()) if match else None


def version(executable, env):
    """The CLI's version, at or above the floor; RpcError otherwise (never a sign-in, session or model call). ``env``
    is the launch's own (``environment``)."""
    from .cli_runtime import note_newer, too_old_message
    try:
        probe = run_cli([executable, "--version"], env=env, capture_output=True, text=True, timeout=15)
    except PermissionError as error:
        raise RpcError(str(error)) from error
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RpcError(too_old_message(NAME)) from error
    found = parse_version(probe.stdout) if probe.returncode == 0 else None
    if found is None or found < RUNTIMES[NAME]["floor"]:
        raise RpcError(too_old_message(NAME, found))
    note_newer(NAME, found)
    return found


def environment(base, home, executable, platform=None):
    """The child's environment: ``base`` (``runtime_launch.child_environment``) without ``DROPPED`` or loader
    variables, with every profile folder in ``home`` (module docstring)."""
    from .runtime_environment import without_loader
    platform = platform or sys.platform
    env = without_loader({name: value for name, value in base.items()
                          if name.upper() not in DROPPED and not name.upper().startswith(DROPPED_PREFIXES)})
    home = Path(home)
    env["HOME"] = str(home)
    if platform == "win32":
        env.update(USERPROFILE=str(home), APPDATA=str(home / "AppData" / "Roaming"),
                   LOCALAPPDATA=str(home / "AppData" / "Local"))
    else:
        env.update(XDG_CONFIG_HOME=str(home / ".config"), XDG_DATA_HOME=str(home / ".local" / "share"),
                   XDG_CACHE_HOME=str(home / ".cache"), XDG_STATE_HOME=str(home / ".local" / "state"))
    # Force per-home file-based OAuth token storage (<home>/.gemini/antigravity-cli/antigravity-oauth-token)
    # so agy 1.5.16+ never reads or writes the shared OS keyring (Windows Credential Manager, macOS Keychain,
    # Linux Secret Service). Ambient values (including case-insensitive Windows aliases) were stripped above.
    env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] = "1"
    return with_runtime_path(env, executable, windows=platform == "win32")


def launch_options(sign_in=False):
    """How an ACP child starts (``cli_runtime.launch``): binary pipes; a session or check in a process group of its
    own (POSIX) or a job kept past its leader's exit (Windows, ``child_process.ChildProcess.drain_job``), ended whole;
    a sign-in's keeps the browser it opened (``keep_gui_programs``), so only its own process is ended."""
    import subprocess as _subprocess
    options = {"stdin": _subprocess.PIPE, "stdout": _subprocess.PIPE, "stderr": _subprocess.PIPE, "bufsize": 0}
    if sign_in:
        return dict(options, keep_gui_programs=True)
    return dict(options, start_new_session=True) if os.name != "nt" else dict(options, retain_job=True)


def acp_command(executable):
    """``agy acp`` with the terminal sandbox on: never ``--dangerously-skip-permissions``."""
    return [executable, "acp", "--sandbox"]


def settings(launches):
    """The CLI's ``settings.json`` for a connection's home: every native action denied (Google's "Agent permissions"
    page, read 2026-11-30: deny > ask > allow, and deny rules apply in every mode and preset); allowed, only Angelo's
    MCP server (``SERVER``) while the home has a live launch (``launches``: ``[(workspace, launch id)]``,
    ``antigravity_workspaces.live``); default mode, prompts on, no AI credits spent without the person, no access
    outside those launches' own fresh, empty workspaces."""
    return {"agentMode": "", "toolPermission": "request-review", "allowNonWorkspaceAccess": False,
            "enableTerminalSandbox": True, "artifactReviewPolicy": "asks-for-review", "useG1Credits": False,
            "notifications": False, "showFeedbackSurvey": False,
            "trustedWorkspaces": [str(workspace) for workspace, _launch in launches],
            "permissions": {"deny": list(DENY), "ask": [], "allow": ["mcp(%s/*)" % SERVER] if launches else []}}


DENY = ("read_file(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "command(*)", "unsandboxed(*)")
