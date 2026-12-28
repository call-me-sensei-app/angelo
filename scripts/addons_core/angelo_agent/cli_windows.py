# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the official CLIs live on Windows, and how to start an npm shim without cmd.exe.

``cli_runtime.find_executable`` on Windows tries, in order: the configured file,
PATH, the ChatGPT app's bundled ``codex``, the well-known directories below
(nothing is spawned) and the PATH Windows saved for this user and machine (the
registry, which holds directories installed after Angelo started).

npm, pnpm and Yarn install a CLI as a ``.cmd`` batch shim. CreateProcess runs a
batch file through cmd.exe, which parses every argument again (quotes, ``%``,
``^``, ``&``: the "BatBadBut" class of bugs), and Angelo's arguments carry JSON.
So a shim is never run: ``launch_command`` reads the script it names and starts
``node.exe <script>`` (or the ``.exe`` it names) directly. A batch file that is
not a recognised shim runs through cmd.exe only when every argument is a plain
token; anything else is refused with what to do instead.

Claude Code on Windows runs its commands through Git Bash (Git for Windows);
``git_bash`` finds it as Claude Code does (CLAUDE_CODE_GIT_BASH_PATH, then the
``git`` on PATH) and in Git's standard install folders.
"""

import ntpath
import os
import re
import subprocess
import threading
from pathlib import Path

from .ui_text import n_   # No bpy at import: the message is translated where it is shown.

VERSION_DIRECTORIES = 6
NO_CURRENT_FOLDER = {"NoDefaultCurrentDirectoryInExePath": "1"}


def no_current_folder_search(environ=None, windows=None):
    """Windows: no program lookup searches the current folder first (``CreateProcess``, cmd.exe and Python 3.12+'s
    ``shutil.which`` all do unless this is set), here and in every child. A folder an archive was unpacked to, or
    one Explorer started Angelo in, is no place Angelo finds programs (the break-it delta review of 68aabaf8d8d,
    SHOULD-1). Set at startup (``register``) and when this module loads."""
    if os.name == "nt" if windows is None else windows:
        (os.environ if environ is None else environ).update(NO_CURRENT_FOLDER)


no_current_folder_search()
SHIM_BYTES = 65536
_TARGET = re.compile(r'"%~?dp0%?\\([^"%\r\n]+)"\s+%\*')
_NODE_PATH = re.compile(r'SET\s+"NODE_PATH=([^"\r\n]*)"', re.IGNORECASE)
_PLAIN = re.compile(r"[A-Za-z0-9_\-+=.:/\\@]+")
_SCRIPTS = {".js", ".cjs", ".mjs"}
GIT_BASH_MISSING = ("Claude Code on Windows runs its commands through Git Bash, which comes with Git for Windows. "
                    "Install Git for Windows (https://git-scm.com/downloads/win, or run: winget install Git.Git), "
                    "then reconnect. If Git is installed in another folder, set CLAUDE_CODE_GIT_BASH_PATH to its "
                    "bash.exe and restart Angelo.")
INSTALL = {"opencode": "npm install -g @opencode/cli", "claude": "npm install -g @anthropic-ai/claude-code", "codex": "npm install -g @openai/codex",
           "agy": "irm https://antigravity.google/cli/install.ps1 | iex",
           "dsh": "npm install -g @deepseek-ai/dsh", "qwen": "npm install -g @qwen-code/qwen-code",
           "mcode": "npm install -g @minimax-ai/code", "kimi": "irm https://code.kimi.com/kimi-code/install.ps1 | iex"}


def _variable(environ, name):
    """Windows variables are case-insensitive; host tests pass plain dicts."""
    for key, value in environ.items():
        if key.upper() == name.upper() and value:
            return value
    return ""


def _version_key(name):
    return tuple(int(part) for part in re.findall(r"\d+", name)[:3])


def _newest(root, relative=""):
    try:
        names = sorted((entry.name for entry in os.scandir(root) if entry.is_dir()), key=_version_key, reverse=True)
    except OSError:
        return []
    return [Path(root, name, relative) if relative else Path(root, name) for name in names[:VERSION_DIRECTORIES]]


def known_directories(environ, home, trusted=None):
    """Existing directories where npm, pnpm, Volta, Scoop, WinGet, Chocolatey or a native installer put CLIs, each one
    Angelo may run programs from (``windows_private.program_place_trusted``; ``trusted`` replaces it in tests)."""
    place = _placer(trusted)
    get = lambda name: _variable(environ, name)
    candidates = []
    for name, relative in (("NPM_CONFIG_PREFIX", ""), ("VOLTA_HOME", "bin"), ("PNPM_HOME", ""), ("BUN_INSTALL", "bin"),
                           ("NVM_SYMLINK", ""), ("SCOOP", "shims"), ("ChocolateyInstall", "bin")):
        if get(name) and os.path.isabs(get(name)):
            candidates.append(Path(get(name), relative) if relative else Path(get(name)))
    appdata, local = get("APPDATA"), get("LOCALAPPDATA")
    if appdata:
        candidates.append(Path(appdata, "npm"))
    if local:
        candidates += [Path(local, "Microsoft", "WindowsApps"), Path(local, "Microsoft", "WinGet", "Links"),
                       Path(local, "Volta", "bin"), Path(local, "pnpm"),
                       Path(local, "agy", "bin")]   # The Antigravity CLI's own installer (install.ps1 / install.cmd).
    candidates += [Path(home, ".local", "bin"), Path(home, ".bun", "bin"), Path(home, "scoop", "shims"),
                   Path(home, ".cargo", "bin")]
    for name in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        if get(name):
            candidates.append(Path(get(name), "nodejs"))
    if get("ProgramData"):
        candidates.append(Path(get("ProgramData"), "chocolatey", "bin"))
    if appdata:
        candidates += _newest(Path(appdata, "fnm", "node-versions"), "installation")
    if get("NVM_HOME"):
        candidates += _newest(Path(get("NVM_HOME")))
    unique = []
    for directory in candidates:
        judged = place(directory) if directory.is_dir() else None   # The exact path judged (resolved through a link).
        if judged is not None and str(judged) not in unique:
            unique.append(str(judged))
    return unique


# Why a CLI Angelo found was not run, in words the person can act on (break-it review 3): translated where shown.
SKIPPED = n_("{program} was found in {folder}, which any account on this computer can change, so Angelo won't run "
             "it. Install {program} for your user only, or ask an administrator to restrict that folder, then try "
             "again.")


def skipped_text(program, path):
    """``SKIPPED`` for the first copy skipped (``which_trusted``'s ``skipped``), naming its folder."""
    from .display_text import Text
    return Text(SKIPPED, program=program, folder=os.path.dirname(os.fspath(path)))


def which_trusted(name, directories, trusted=None, skipped=None, changed=None):
    """The first ``name`` program in ``directories`` (searched one at a time, in order) that Angelo may run, else None:
    a file another user could have changed is skipped even in a folder that passed (break-it review 1, finding 2;
    review 2, finding 3 for PATH and the registry's PATH). Each one skipped is appended to ``skipped``.

    A name an agent script made, moved or re-pointed, or one under a folder a script made, is skipped too, before
    anything is resolved: the trust rule returns a link's target, which carries none of the link's record, so a link
    a script re-pointed would otherwise be run through its new target (VM CI, test_native_program_vouch,
    2026-11-26). Each one is appended to ``changed``, for the caller to say why."""
    import shutil
    place = _placer(trusted)
    for directory in directories:
        if not directory or not ntpath.isabs(directory) and not os.path.isabs(directory):
            continue   # A relative entry names wherever Angelo happens to be running (SHOULD-1).
        found = shutil.which(os.path.join(directory, name))   # This folder alone: never the current one first.
        judged = _judge(on_disk_name(found) if found else None, place, skipped, changed)
        if judged is not None:
            return judged
    return None


def on_disk_name(found, windows=None):
    """``found`` with its file name spelled as it is on disk. On Windows names match whatever their case, and
    ``shutil.which`` adds the extension as PATHEXT spells it (``claude.EXE`` for ``claude.exe``: VM CI win-3,
    2026-11-28), so the name compared, recorded and shown is the folder's own entry. Unchanged elsewhere, when the
    exact name is there, or when the folder can't be listed."""
    if not (os.name == "nt" if windows is None else windows):
        return found
    folder, wanted = os.path.split(found)
    try:
        with os.scandir(folder or ".") as entries:
            names = [entry.name for entry in entries if ntpath.normcase(entry.name) == ntpath.normcase(wanted)]
    except OSError:
        return found
    return found if wanted in names or not names else os.path.join(folder, names[0])


def _judge(found, place, skipped, changed):
    """``found`` as ``place`` judged it (the exact file, never a link that could be re-pointed), else None: appended
    to ``changed`` when an agent script changed it (never resolved), to ``skipped`` when another account could."""
    if found and script_changed(found):
        if changed is not None and found not in changed:
            changed.append(found)
        return None
    judged = place(found) if found else None
    if judged is not None:
        return str(judged)
    if found and skipped is not None and found not in skipped:
        skipped.append(found)
    return None


def find_trusted(name, which, environ, skipped=None, changed=None, path=None):
    """Connect's search for an app's CLI on Windows (``external_setup.find_cli``): PATH, installers' folders, then the
    PATH saved in the registry, each copy judged as ``which_trusted`` judges one. With no ``which`` each folder of
    ``path`` (default: the process's PATH) is searched by itself, never the current folder first (SHOULD-1); a
    caller's own ``which`` (a test's stand-in) is asked for the name alone."""
    if which is None:
        path = os.environ.get("PATH") if path is None else path
        found = which_trusted(name, (path or "").split(os.pathsep), skipped=skipped, changed=changed)
    else:
        found = _judge(which(name), _placer(None), skipped, changed)
    found = found or which_trusted(name, known_directories(environ, Path.home()), skipped=skipped, changed=changed)
    if found or os.name != "nt":
        return found
    return which_trusted(name, registry_path(), skipped=skipped, changed=changed)


def script_changed(path):
    """Whether an agent script made, moved or linked ``path`` or a folder above it (C's change record)."""
    from . import owned_paths
    path = Path(os.path.abspath(os.fspath(path)))
    return any(owned_paths.script_made(str(step)) for step in (path, *path.parents) if step != Path(step.anchor))


def _placer(trusted):
    """``path -> the path to run, or None``: ``windows_private.program_place``, or for tests a ``trusted`` verdict."""
    if trusted is None:
        from .windows_private import program_place
        return program_place
    return lambda path: os.fspath(path) if trusted(path) else None


def chatgpt_codex(environ, trusted=None):
    """The ChatGPT app's bundled codex, where its Windows installer puts it (a bounded list of files), each one Angelo
    may run (``windows_private.program_place_trusted``)."""
    place = _placer(trusted)
    get = lambda name: _variable(environ, name)
    roots = [Path(get("LOCALAPPDATA"), "Programs", "ChatGPT")] if get("LOCALAPPDATA") else []
    roots += [Path(get(name), "ChatGPT") for name in ("ProgramFiles", "ProgramW6432") if get(name)]
    if get("LOCALAPPDATA"):
        roots += _newest(Path(get("LOCALAPPDATA"), "ChatGPT"))   # Versioned app-x.y.z folders.
    found = []
    for root in roots:   # Each copy judged as which_trusted judges one: one a script changed is never resolved.
        for relative in (("resources", "codex-cli", "codex.exe"), ("resources", "codex-cli", "bin", "codex.exe")):
            judged = _judge(str(Path(root, *relative)), place, None, None) if Path(root, *relative).is_file() else None
            if judged is not None:
                found.append(judged)
    return found


def registry_path(read=None):
    """The user's and the machine's saved PATH directories (new installs reach them before Angelo restarts)."""
    if read is None:
        read = _read_registry_path
    directories = []
    for value in read():
        for directory in value.split(";"):
            directory = directory.strip().strip('"')
            if os.path.isabs(directory) and directory not in directories and os.path.isdir(directory):
                directories.append(directory)
    return directories[:64]


def _read_registry_path():
    import winreg
    values = []
    for root, key in ((winreg.HKEY_CURRENT_USER, "Environment"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(root, key) as handle:
                value, kind = winreg.QueryValueEx(handle, "Path")
        except OSError:
            continue
        if isinstance(value, str):
            values.append(winreg.ExpandEnvironmentStrings(value) if kind == winreg.REG_EXPAND_SZ else value)
    return values


class PlaceRefused(PermissionError):
    """A program or folder an npm shim names that another account could change or add to: ``args[0]`` is
    ``skipped_text``, naming it and what to do (translated where shown)."""

    def __init__(self, program, path):
        from .display_text import Text
        folder = os.fspath(path) if os.path.isdir(path) else os.path.dirname(os.fspath(path))   # A folder: itself.
        super().__init__(Text(SKIPPED, program=program, folder=folder))
        self.refusal_code = "READ_ONLY"


def _judged_part(path, program, trusted):
    """The string ``program_place`` judged for ``path``, a part of a shim's launch; else ``PlaceRefused``. A part an
    agent script changed is refused first, before resolving could hide its record (as ``which_trusted`` does)."""
    if script_changed(path):
        from . import owned_paths
        raise owned_paths.agent_change_refusal(path)
    judged = _placer(trusted)(path)
    if judged is None:
        raise PlaceRefused(program, path)
    return str(judged)


def resolve_shim(path, find_node, depth=0, trusted=None):
    """``([program, ...], extra environment)`` for an npm/pnpm/Yarn ``.cmd`` shim, else None.

    npm also writes an extensionless shell script and a ``.ps1`` beside the
    ``.cmd``; choosing either resolves through the ``.cmd``. What the shim names is
    judged where it lies, as a program Angelo finds is (``program_place``), and run
    as judged: node.exe beside the shim (npm prefers it, so a refused one is never
    replaced by another), its script, its ``.exe`` and a nested shim. A refused part
    raises ``PlaceRefused`` (the break-it delta review of 68aabaf8d8d, MUST-1).
    """
    path = Path(path)
    if path.suffix.lower() in {"", ".ps1"} and path.with_suffix(".cmd").is_file():
        path = path.with_suffix(".cmd")
    if path.suffix.lower() not in {".cmd", ".bat"} or depth > 2:
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read(SHIM_BYTES)
    except OSError:
        return None
    targets = _TARGET.findall(text)
    if not targets:
        return None
    target = Path(os.path.normpath(path.parent.joinpath(*targets[-1].split("\\"))))
    if not target.is_file():
        return None
    environment = {}
    node_path = _NODE_PATH.search(text)
    if node_path and os.path.isabs(node_path.group(1).split(";")[0]):
        environment["NODE_PATH"] = node_path.group(1)
    suffix = target.suffix.lower()
    if suffix in _SCRIPTS:
        node = path.parent / "node.exe"
        node = _judged_part(node, "Node.js", trusted) if node.is_file() else find_node()
        return [node, _judged_part(target, target.name, trusted)], environment
    if suffix == ".exe":
        return [_judged_part(target, target.name, trusted)], environment
    if suffix in {".cmd", ".bat"}:
        return resolve_shim(_judged_part(target, target.name, trusted), find_node, depth + 1, trusted)
    return None


def shim_script(path):
    """The script an npm/pnpm/Yarn shim at ``path`` has node run, else None (``resolve_shim``; None when refused)."""
    parts = shim_parts(path)
    return parts[-1] if len(parts) == 2 else None


def shim_parts(path, find_node=lambda: None):
    """What a shim at ``path`` starts (``resolve_shim``'s program list, None where node is looked up), or [] for no
    shim or a refused part."""
    try:
        resolved = resolve_shim(path, find_node)
    except PermissionError:
        return []
    return resolved[0] if resolved is not None else []


def vouch_found(program, windows=None):
    """``owned_paths.vouch_program`` of a program Angelo found by its fixed rules and, for an npm shim, of what it
    starts as judged: node.exe beside it, its script or its ``.exe`` (``launch_command`` requires each to be runnable
    as the program is, and node.exe beside a shim found through the saved PATH is in no folder C knows)."""
    from . import owned_paths
    owned_paths.vouch_program(program)
    for part in shim_parts(program) if (os.name == "nt" if windows is None else windows) else ():
        if part:
            owned_paths.vouch_program(part)


def _require_shim_parts(program, environment):
    """``environment`` with the NODE_PATH node may load from, after a shim's script and its NODE_PATH folders are
    checked as the program is (break-it review of d0287cc5aa6, finding 2): none an agent script made or sits under a
    folder one made, and the script runnable by C's rules. Raises ``PermissionError``.

    A NODE_PATH folder is kept only when no other account could change it: one that exists is judged as a program's
    folder is (MUST-1), one that doesn't yet by the nearest folder above it, so nobody can make it later. Any other is
    left out of NODE_PATH, never refusing the launch: Node then never reads it and the preload never allows it, so
    the CLI loads its packages from its own judged tree. pnpm's shims name every folder up to the drive's root,
    ``C:\\node_modules`` included, which any standard account may create, or a stray ``npm install`` in ``C:\\``
    leaves open: refusing those refused every pnpm install (a real pnpm 9.15 global install on Windows, 2026-11-26;
    SHOULD-R2-2, and the final-head review of d4bc8a7db11, SHOULD-1)."""
    from . import owned_paths
    folders = [folder for folder in environment.get("NODE_PATH", "").split(";") if folder]
    for part in list(program) + folders:   # program[0] too: node.exe or the .exe the shim starts (NIT 2).
        if script_changed(part):
            raise owned_paths.agent_change_refusal(part)
    kept, place = [], _placer(None)
    for folder in folders:
        if not Path(folder).exists():
            if place(_existing(folder)) is not None:
                kept.append(folder)
        elif (judged := place(folder)) is not None:
            kept.append(os.fspath(judged))
    for script in program[1:]:
        owned_paths.require_runnable(script)
    if "NODE_PATH" not in environment:
        return dict(environment)
    return dict(environment, NODE_PATH=";".join(kept))


def _existing(folder):
    """``folder``, or the nearest folder above it that exists: who may add there could make it later (pnpm's shims
    name NODE_PATH folders that need not exist, and Node skips a missing one)."""
    folder = Path(folder)
    while not folder.exists() and folder.parent != folder:
        folder = folder.parent
    return folder


PRELOAD = Path(__file__).resolve().parent / "assets" / "node_scope.cjs"


_NODE_HOOKS, _NODE_HOOKS_LOCK = {}, threading.Lock()


def node_has_hooks(node):
    """Whether ``node`` has ``module.register`` (Node 20.6+): asked once per program file (path, size and time),
    then remembered for the process; None when there is no such program (the launch then fails as it would). C's
    refusal of it is raised as it is; an answer it could not give raises ``NodeUnchecked`` and is not remembered,
    so the next start asks again."""
    try:
        info = os.stat(node)
    except (OSError, TypeError, ValueError):
        return None
    key = (os.path.normcase(os.fspath(node)), info.st_size, info.st_mtime_ns)
    with _NODE_HOOKS_LOCK:
        if key in _NODE_HOOKS:
            return _NODE_HOOKS[key]
    from . import owned_paths
    owned_paths.require_runnable(node)
    try:
        env = {name: value for name, value in os.environ.items() if name.upper() != "NODE_OPTIONS"}
        done = subprocess.run([os.fspath(node), "-p", "typeof require('node:module').register"], capture_output=True,
                              text=True, timeout=30, env=env, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        raise NodeUnchecked(node) from error
    if done.returncode != 0:
        raise NodeUnchecked(node)
    answer = done.stdout.strip() == "function"
    with _NODE_HOOKS_LOCK:
        _NODE_HOOKS[key] = answer
    return answer


def _scoped(program, environment, environ):
    """``node.exe <script>`` started with Angelo's preload (``assets/node_scope.cjs``): Node then loads packages only
    from the package tree, judged as a folder (entries it passes on included: vendor programs and nested
    ``node_modules`` too), and the NODE_PATH folders judged above, never from a ``node_modules`` above the tree that
    another account may create, such as ``C:\\node_modules`` (the break-it delta review of c3d6a15188e, SHOULD-R2-1).
    NODE_OPTIONS names it too, after the person's own options, so the CLI's worker threads, forks and any Node it
    starts on a script inside the tree are scoped as well; the preload acts only there (SHOULD-R3-1). A Node that
    can't keep ``import`` to the tree is refused (``NodeTooOld``)."""
    node, script = program
    root = _judged_part(package_root(script), Path(script).name, None)
    preload = _judged_part(PRELOAD, "Angelo", None)
    if node_has_hooks(node) is False:
        raise NodeTooOld(node)
    folders = [folder for folder in environment.get("NODE_PATH", "").split(";") if folder]
    options = " ".join(part for part in (_variable(environ, "NODE_OPTIONS"),
                                         '--require "%s"' % preload.replace("\\", "/")) if part)
    return [node, "--require", preload, script], dict(environment, ANGELO_NODE_SCOPE=";".join([root, *folders]),
                                                      NODE_OPTIONS=options)


# launch_command's own line: neither path holds a quote.
_SHELL_LINE = re.compile(r'"([^"]+)" /d /v:off /s /c ""([^"]+)" ')


def started_programs(argv):
    """Every program starting ``argv`` (``launch_command``'s result, or any other argv) runs, for C's start check: its
    first item, or for the ``cmd.exe`` line of a plain batch file the shell and the batch file. A shim's rewrite
    starts node.exe or the shim's .exe, never the file found, so a check of the found name alone ran another program
    unchecked (the Connect route) and the line's first character was checked as a path. A string of another
    shape is returned whole, which no start check accepts."""
    if isinstance(argv, str):
        match = _SHELL_LINE.match(argv)
        return list(match.groups()) if match else [argv]
    return [argv[0]]


def launch_command(command, find_node, environ):
    """``(args, extra environment)`` that start ``command`` without cmd.exe re-parsing its arguments.

    ``args`` is a list, or for a non-shim batch file with only plain tokens, the
    exact ``cmd.exe /d /v:off /s /c`` command line as a string. The shell is always
    Windows' own cmd.exe: the child's ``environ`` (and its ComSpec) chooses nothing.
    """
    executable = command[0]
    resolved = resolve_shim(executable, find_node)
    if resolved is not None:
        program, environment = resolved
        environment = _require_shim_parts(program, environment)
        if len(program) == 2:   # node.exe <script>
            program, environment = _scoped(program, environment, environ)
        return program + list(command[1:]), environment
    if Path(executable).suffix.lower() not in {".cmd", ".bat"}:
        return list(command), {}
    if '"' in executable or "%" in executable or any(not _PLAIN.fullmatch(argument) for argument in command[1:]):
        raise UnsafeBatchArguments(executable)
    # Windows' own cmd.exe, never ComSpec (any program can be named there); /v:off: a `!name!` in the path is never
    # expanded into another; no current-folder search for what the batch file runs (delta review of 68aabaf8d8d).
    root = os.environ.get("SystemRoot") or ""
    shell = ntpath.join(root if ntpath.isabs(root) else "C:\\Windows", "System32", "cmd.exe")
    return '"%s" /d /v:off /s /c ""%s" %s"' % (shell, executable, " ".join(command[1:])), dict(NO_CURRENT_FOLDER)


from .cli_windows_git import find_git, git_bash  # noqa: E402,F401  Git for Windows, found as a CLI is.
from .cli_windows_package import package_root  # noqa: E402,F401  The folder an npm CLI is scoped to.
from .cli_windows_refusals import (  # noqa: E402,F401  Its refusals, in words the person can act on.
    BATCH_UNSAFE, NODE_TOO_OLD, NODE_UNCHECKED, NodeTooOld, NodeUnchecked, UnsafeBatchArguments)
