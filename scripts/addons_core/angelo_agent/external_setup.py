# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Adding Angelo to an AI app's MCP settings, on the person's click (Preferences > AI Providers).
Standard library only; no ``bpy``."""

import json, os, re, shutil, subprocess, sys, tomllib, uuid
from pathlib import Path

from . import cli_windows, external_setup_harnesses as _harnesses, nofollow, owned_paths, shared_replace, state_paths
from . import external_setup_text as said
from .display_text import DETAILS, Text, console_detail, os_reason
from .external_clients import APP_NAMES, DEFAULT_CLIENT
from . import grant_guard as _grant_guard  # noqa: E402  (the entry behind a grant: grant_guard.entry)

SERVER = state_paths.DEFAULT_SERVER
SERVER_NAME_RE = state_paths.SERVER_NAME_RE
CODEX_TOOL_TIMEOUT = 900   # external_mcp.CALL_DEADLINE: a call may wait that long for the person.
CLI_TIMEOUT = 30.0


class SetupError(RuntimeError):
    """Why an app's settings were not changed; the person gets the snippet instead."""


def launcher_path():
    """The shipped launcher next to the add-on: ``<scripts>/angelo/angelo_mcp.py``."""
    return Path(__file__).resolve().parents[2] / "angelo" / "angelo_mcp.py"


resolve_server_name = state_paths.resolve_server_name
resolve_state_directory = state_paths.resolve_state_directory


def server_command(app, python, state_directory, name=None, *, mode=None, server_name=None, environ=None):
    """(command, args) an app runs: bundled Python, isolated, launcher, app name, state, and optional --mode."""
    resolve_server_name(server_name, environ)
    state = resolve_state_directory(state_directory, server_name=server_name, environ=environ)
    args = ["-I", str(launcher_path()), "--client", name or DEFAULT_CLIENT[app], "--state-dir", str(state)]
    if mode is not None:
        clean = str(mode).strip().lower()
        if clean not in ("full", "deferred"):
            raise ValueError(f"Unsupported MCP mode: {mode!r} (expected 'full' or 'deferred')")
        args += ["--mode", clean]
    return str(python), args


def snippet(app, python, state_directory, name=None, *, mode=None, server_name=None, environ=None):
    """What to paste into the app's MCP settings (Codex TOML, VS Code stdio, DeepSeek YAML, or mcpServers JSON)."""
    server = resolve_server_name(server_name, environ)
    command, args = server_command(app, python, state_directory, name, mode=mode, server_name=server, environ=environ)
    if (custom := _harnesses.snippet(app, command, args, server=server)) is not None:
        return custom
    if app == "codex":
        return _codex_with("", command, args, server=server)
    if app == "vscode":
        return json.dumps({"servers": {server: {"type": "stdio", "command": command, "args": args}}}, indent=2)
    return json.dumps({"mcpServers": {server: {"command": command, "args": args}}}, indent=2)


def _home(home): return Path(home) if home is not None else Path.home()
def _local_app_data(home, environ): return Path(environ.get("LOCALAPPDATA") or _home(home) / "AppData" / "Local")


def _claude_desktop_package(home, environ):
    """Claude Desktop's MSIX package folder (``Claude_<publisher id>``) when that build is installed, else None."""
    try: found = sorted(e for e in (_local_app_data(home, environ) / "Packages").glob("Claude_*") if e.is_dir())
    except OSError: return None
    return found[0] if found else None


def _app_support(home, platform, environ):
    """The folder apps keep their settings in, from the environment given (Angelo's own, or a test's)."""
    if platform == "darwin": return _home(home) / "Library" / "Application Support"
    if platform == "win32": return Path(environ.get("APPDATA") or _home(home) / "AppData" / "Roaming")
    return Path(environ.get("XDG_CONFIG_HOME") or _home(home) / ".config")


def settings_file(app, home=None, environ=None, platform=None):
    """Where the app keeps its MCP servers (None for Claude Code, whose own CLI edits them). The process's own (no
    ``home``/``environ`` given: the operating system's home folder and Angelo's environment, never Python state) is
    vouched for (``owned_paths.vouch``): Connect may write it, and the file a link there leads to unless a script
    made that link (C's change record)."""
    if home is None and environ is None:
        found = settings_file(app, None, os.environ, platform)
        if found is not None:
            owned_paths.vouch(found)
            if found.is_symlink() and not owned_paths.script_made(found):   # The person's link (dotfiles), never
                owned_paths.vouch(found.resolve())                          # one a script put there.
        return found
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    if app == "codex":
        return Path(environ.get("CODEX_HOME") or _home(home) / ".codex") / "config.toml"
    if app == "claude_desktop":
        package = _claude_desktop_package(home, environ) if platform == "win32" else None
        if package is not None:   # The MSIX build reads only its virtualized copy of %APPDATA%.
            return package / "LocalCache" / "Roaming" / "Claude" / "claude_desktop_config.json"
        return _app_support(home, platform, environ) / "Claude" / "claude_desktop_config.json"
    if app == "cursor":
        return _home(home) / ".cursor" / "mcp.json"
    if app == "vscode":
        return _app_support(home, platform, environ) / "Code" / "User" / "mcp.json"
    return _harnesses.settings_file(app, home, environ)


def _windows_programs(app, home, environ):
    """Where each app's Windows installer puts it (per user first, then per machine)."""
    local = _local_app_data(home, environ)
    places = {"claude_desktop": [local / "AnthropicClaude"],
              "cursor": [local / "Programs" / "cursor"],
              "vscode": [local / "Programs" / "Microsoft VS Code"]}.get(app, [])
    if app == "vscode":
        places += [Path(environ[name]) / "Microsoft VS Code" for name in ("ProgramFiles", "ProgramW6432")
                   if environ.get(name)]
    if app == "claude_desktop" and _claude_desktop_package(home, environ) is not None:
        places.append(_claude_desktop_package(home, environ))
    return places


def find_cli(name, which=None, environ=None, platform=None, skipped=None, changed=None):
    """Find an app's CLI on PATH, well-known install folders, or Windows trusted installers/registry."""
    if (sys.platform if platform is None else platform) != "win32":
        if which is not None:
            return which(name)
        from . import cli_runtime
        if environ is not None:
            return shutil.which(name, path=environ.get("PATH", ""))
        dirs = cli_runtime.known_directories()
        return (shutil.which(name, path=cli_runtime._process_path())
                or (cli_runtime.CODEX_BUNDLE if name == "codex" and cli_runtime._is_executable(cli_runtime.CODEX_BUNDLE) else None)
                or (shutil.which(name, path=os.pathsep.join(dirs)) if dirs else None)
                or ((p := cli_runtime.login_shell_path()) and shutil.which(name, path=p)) or None)
    return cli_windows.find_trusted(name, which, os.environ if environ is None else environ, skipped, changed)


def installed(app, home=None, environ=None, platform=None, which=None):
    """Whether the app looks installed: its settings folder exists, its program is where its installer puts it, or
    its CLI is found."""
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    if app == "claude_code":
        return bool(find_cli("claude", which, environ, platform)) or (_home(home) / ".claude").is_dir()
    if app == "other":
        return True
    if app in _harnesses.HARNESS_APPS:
        return _harnesses.installed(app, home, environ, platform, which, find_cli)
    path = settings_file(app, home, environ, platform)
    if platform == "win32":
        programs = _windows_programs(app, home, environ)
    else:
        applications = {"claude_desktop": "Claude.app", "cursor": "Cursor.app", "vscode": "Visual Studio Code.app"}
        programs = [Path("/Applications") / applications[app]] if app in applications else []
    return (path.parent.is_dir() or any(place.exists() for place in programs)
            or (app == "codex" and bool(find_cli("codex", which, environ, platform))))


def _entry(app, home=None, environ=None, platform=None, *, server_name=None):
    """The app's server entry (``server_name`` or ``angelo``) as its settings hold it (read-only), or None."""
    server = resolve_server_name(server_name, environ)
    if app == "claude_code":
        environ = os.environ if environ is None else environ   # An explicit (empty) environment is the one meant.
        path = Path(environ.get("CLAUDE_CONFIG_DIR") or _home(home)) / ".claude.json"
        data = _read_json(path, missing={})
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        return servers.get(server) if isinstance(servers, dict) and server in servers else None
    path = settings_file(app, home, environ, platform)
    if path is None: return None
    if app == "codex":
        try: servers = tomllib.loads(shared_replace.read_text(path)).get("mcp_servers") or {}
        except (OSError, UnicodeError, tomllib.TOMLDecodeError): return None
        return servers.get(server) if isinstance(servers, dict) and server in servers else None
    if app == "deepseek_harness":
        return None   # Cordis YAML patch: user-managed via Copy Setup, never rewritten automatically.
    data = _read_json(path, missing={})
    key = "servers" if app == "vscode" else "mcpServers"
    servers = data.get(key) if isinstance(data, dict) else None
    return servers.get(server) if isinstance(servers, dict) and server in servers else None


def has_entry(app, home=None, environ=None, platform=None, *, server_name=None):
    """Whether the app's settings already name ``server_name``/``angelo`` (read-only), whichever Angelo it starts."""
    return _entry(app, home, environ, platform, server_name=server_name) is not None


def _same_file(left, right):
    if str(left) == str(right): return True
    try: return os.path.samefile(left, right)
    except (OSError, ValueError, TypeError): return False


def _base_args(args):
    """Strip an optional valid ``--mode full|deferred`` pair when checking whether an entry targets this Angelo."""
    out, i = [], 0
    while i < len(args):
        if args[i] == "--mode" and i + 1 < len(args) and args[i + 1] in ("full", "deferred"):
            i += 2; continue
        out.append(args[i]); i += 1
    return out


def elsewhere(app, python, state_directory, name=None, home=None, environ=None, platform=None, *, server_name=None):
    """Where the app's server entry starts its server when that is not this Angelo's, else "" (read-only)."""
    server = resolve_server_name(server_name, environ)
    entry = _entry(app, home, environ, platform, server_name=server)
    if entry is None: return ""
    entry = entry if isinstance(entry, dict) else {}
    command, args = server_command(app, python, state_directory, name, server_name=server, environ=environ)
    theirs = [str(arg) for arg in entry["args"]] if isinstance(entry.get("args"), list) else []
    base = _base_args(theirs)
    if (_same_file(str(entry.get("command", "")), command) and len(base) == len(args)
            and _same_file(base[1], args[1]) and base[2:] == args[2:]):
        return ""
    launcher = next((arg for arg in theirs if arg.endswith(".py")), "") or str(entry.get("command", "") or server)
    bundle = next((parent for parent in Path(launcher).parents if parent.suffix == ".app"), None)
    return str(bundle) if bundle is not None else launcher


def failure_line(app, error, not_changed):
    """``(False, template, fields)``, the card's line for a Connect that failed: a ``Text`` reason (a sentence of its
    own, translated where shown, such as a CLI refused as changeable by others) is the whole line; any other error
    fills ``not_changed`` (external_ui.NOT_CHANGED) with a translated reason (``os_reason``), its own words in the
    system console, never on the card (UI audit 2.2.0, MW-4b)."""
    reason = error.args[0] if error.args else None
    if isinstance(reason, Text):
        return False, reason.template, dict(reason.fields, app=APP_NAMES[app])
    return False, not_changed, {"app": APP_NAMES[app], "reason": os_reason(error)}


# Writing --------------------------------------------------------------------------------------------

def connect(app, python, state_directory, *, name=None, mode=None, server_name=None, home=None, environ=None,
            platform=None, run=subprocess.run, which=None):
    """Add (or replace) the ``server_name``/``angelo`` entry in the app's settings; returns a short English line."""
    server = resolve_server_name(server_name, environ)
    command, args = server_command(app, python, state_directory, name, mode=mode, server_name=server, environ=environ)
    if app == "claude_code":
        skipped, changed = [], []
        claude = find_cli("claude", which, environ, platform, skipped, changed)
        if not claude and changed:
            raise SetupError(said.refused_start(owned_paths.agent_change_refusal(changed[0]), changed[0]))
        if not claude:
            raise SetupError(cli_windows.skipped_text("Claude Code", skipped[0]) if skipped
                             else Text(said.CLI_MISSING))
        _run(run, [claude, "mcp", "remove", "--scope", "user", server], check=False, environ=environ, platform=platform)
        _run(run, [claude, "mcp", "add", "--scope", "user", server, "--", command, *args], environ=environ,
             platform=platform)
        return "Added Angelo to Claude Code (user scope). Start a new Claude Code session to use it."
    path = settings_file(app, home, environ, platform)
    if app == "codex":
        text = _read_text(path)
        _write(path, _checked_toml(_codex_with(text, command, args, server=server), command, text, server=server))
        return "Added Angelo to Codex (%s). Start a new Codex session to use it." % path.name
    if app == "deepseek_harness":
        raise SetupError(Text(said.SETTINGS_FORM, app=APP_NAMES[app]))
    key = "servers" if app == "vscode" else "mcpServers"
    entry = (_harnesses.json_entry(app, command, args) if app in _harnesses.JSON_HARNESS_APPS else
             {"type": "stdio", "command": command, "args": args} if app == "vscode" else
             {"command": command, "args": args})
    data = _read_json(path, missing={})
    if not isinstance(data, dict) or (key in data and not isinstance(data[key], dict)):
        raise SetupError(Text(said.SETTINGS_FORM, app=APP_NAMES[app]))
    data = dict(data)
    data[key] = dict(data.get(key) or {}, **{server: entry})
    _write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return "Added Angelo to %s. Restart %s to load it." % (APP_NAMES[app], APP_NAMES[app])


connect = _grant_guard.entry(connect)


def disconnect(app, *, server_name=None, home=None, environ=None, platform=None, run=subprocess.run, which=None):
    """Remove only the ``server_name``/``angelo`` entry; True when one was removed."""
    server = resolve_server_name(server_name, environ)
    if app == "claude_code":
        claude = find_cli("claude", which, environ, platform)
        if not claude: return False
        return _run(run, [claude, "mcp", "remove", "--scope", "user", server], check=False, environ=environ,
                    platform=platform) == 0
    path = settings_file(app, home, environ, platform)
    if path is None or not path.exists(): return False
    if app == "codex":
        text = _read_text(path)
        if _codex_table(text, server=server) is None: return False
        _write(path, _checked_toml(_codex_without(text, server=server), None, text, server=server))
        return True
    if app == "deepseek_harness": return False   # Cordis YAML patch is user-managed; Disconnect revokes Angelo's key.
    key = "servers" if app == "vscode" else "mcpServers"
    data = _read_json(path, missing={})
    if not isinstance(data, dict) or not isinstance(data.get(key), dict) or server not in data[key]:
        return False
    data = dict(data)
    data[key] = {name: value for name, value in data[key].items() if name != server}
    _write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return True


disconnect = _grant_guard.entry(disconnect)   # Never a script's: ACCOUNT_OPERATORS.


def _find_node(environ):
    skipped = []
    found = cli_windows.which_trusted("node.exe", [*(environ.get("PATH") or environ.get("Path") or "").split(os.pathsep),
                                                   *cli_windows.known_directories(environ, Path.home()),
                                                   *(cli_windows.registry_path() if os.name == "nt" else ())],
                                      skipped=skipped)
    if not found and skipped:
        raise SetupError(cli_windows.skipped_text("Node.js", skipped[0]))
    if not found:
        raise SetupError(Text(said.NODE_MISSING))
    return found


def _run(run, argv, *, check=True, environ=None, platform=None):
    env, extra = dict(environ) if environ else None, {}
    options, program = {}, Path(argv[0]).name   # Named as found, also when a shim starts node.exe.
    try:   # Found by find_cli's fixed rules: vouched as cli_runtime's are, started only as C allows (review 4, 1).
        cli_windows.vouch_found(argv[0])
        owned_paths.require_runnable(argv[0])
        if (sys.platform if platform is None else platform) == "win32":
            base = dict(environ) if environ else dict(os.environ)
            argv, extra = cli_windows.launch_command(argv, lambda: _find_node(base), base)   # Shim: node.exe <script>.
            owned_paths.runnable_argv(argv)   # What the rewrite starts (node.exe, a shim's .exe, cmd.exe).
    except (cli_windows.UnsafeBatchArguments, PermissionError) as error:   # A Text names a refused part's folder.
        if error.args and isinstance(error.args[0], Text):
            raise SetupError(error.args[0]) from None
        raise SetupError(said.refused_start(error, argv[0]) or os_reason(error)) from None
    if (sys.platform if platform is None else platform) == "win32":
        if extra:
            env = dict(base, **extra)
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # No console window flashes up.
    else:
        from . import cli_runtime
        env = cli_runtime.with_runtime_path(dict(os.environ if environ is None else environ), argv[0], windows=False)
    completed = run(argv, capture_output=True, text=True, timeout=CLI_TIMEOUT, env=env, **options)
    if check and completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        console_detail(RuntimeError("%s exited %s: %s" % (program, completed.returncode, detail[-1][:200] if detail
                                                                                    else "")))
        raise SetupError(Text(said.PROGRAM_FAILED, program=program, details=Text(DETAILS)))
    return completed.returncode


def _read_text(path):
    try:
        return shared_replace.read_text(path)   # Sharing delete: never refuses a save of the app's settings.
    except FileNotFoundError:
        return ""
    except OSError as error:
        raise SetupError(os_reason(error)) from error
    except UnicodeError as error:
        console_detail(error)
        raise SetupError(Text(said.FILE_FORM, file=path.name)) from error


def _unique(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)): raise ValueError("duplicate key")
    return dict(pairs)


def _finite(text):
    value = float(text)
    if value in (float("inf"), float("-inf")): raise ValueError("number out of range")
    return value


def _not_a_number(name): raise ValueError(name)


def _read_json(path, missing):
    text = _read_text(path) if path is not None else ""
    if not text.strip(): return missing
    try: return json.loads(text, object_pairs_hook=_unique, parse_float=_finite, parse_constant=_not_a_number)
    except ValueError: return None   # Comments, duplicate keys, out-of-range numbers or another format: never rewritten.


def _write(path, text):
    """Atomic replace, keeping the previous content as ``<name>.angelo-backup``; owner-only when new.

    A settings file that is a link (a dotfiles checkout) is written through it, so the link stays a link.
    """
    if path.is_symlink():
        path = path.resolve()
    owned_paths.require_writable(path)   # The file really written (a link's target), before anything is made beside it.
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = path.stat().st_mode & 0o777 if path.exists() else 0o600
    if path.exists():   # The app may be reading it: read sharing delete, so neither refuses the other.
        # A new file renamed onto the backup's name: a rename never writes through a link (or a hard link a script
        # put at that name), where writing the name in place would truncate whatever it leads to.
        copy = Path(owned_paths.create_beside(path, "." + path.name + "." + uuid.uuid4().hex + ".backup"))
        try:
            copy.write_bytes(shared_replace.read_bytes(path))
            shutil.copystat(path, copy)
            os.replace(copy, path.with_name(path.name + ".angelo-backup"))
        finally:
            copy.unlink(missing_ok=True)
    temporary = Path(owned_paths.create_beside(path, "." + path.name + "." + uuid.uuid4().hex + ".tmp"))
    os.chmod(temporary, previous)
    descriptor = nofollow.open(temporary, os.O_WRONLY | getattr(os, "O_BINARY", 0))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        shared_replace.replace(temporary, path)   # The app itself may be reading it: tried again, else raised.
    except BaseException:
        temporary.unlink(missing_ok=True)   # Never a stray file left in the app's settings folder.
        raise


# Codex's TOML: only the [mcp_servers.<server>] table (and its sub-tables) is ever touched -----------

_TABLE = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(#.*)?$")


def _codex_table(text, server=SERVER):
    """(start, end) line indexes of ``[mcp_servers.<server>]`` and its sub-tables, or None."""
    lines, start, end = text.splitlines(), None, None
    for index, line in enumerate(lines):
        match = _TABLE.match(line)
        if not match: continue
        name = match.group(1).replace('"', "").replace("'", "")
        ours = name == "mcp_servers." + server or name.startswith("mcp_servers." + server + ".")
        if ours and start is None: start = index
        elif start is not None and end is None and not ours:
            end = index
            while end - 1 > start and lines[end - 1].lstrip().startswith("#"): end -= 1
    return None if start is None else (start, len(lines) if end is None else end)


def _toml_string(value): return json.dumps(str(value), ensure_ascii=False)


def _codex_without(text, server=SERVER):
    span = _codex_table(text, server=server)
    if span is None: return text
    lines = text.splitlines()
    kept = lines[:span[0]] + lines[span[1]:]
    while kept and not kept[-1].strip(): kept.pop()
    return "\n".join(kept) + ("\n" if kept else "")


def _without_ours(data, server=SERVER):
    servers = dict(data.get("mcp_servers") or {})
    servers.pop(server, None)
    return dict(data, mcp_servers=servers)


def _checked_toml(text, command, before, server=SERVER):
    """The new config.toml, refused unless it parses, holds exactly our entry (or, removing, none) and differs from
    the old file in nothing else, as parsed (so a look-alike line inside a string or table is never edited)."""
    try: data, old = tomllib.loads(text), tomllib.loads(before)
    except tomllib.TOMLDecodeError as error:
        console_detail(error)
        raise SetupError(Text(said.SETTINGS_FORM, app=APP_NAMES["codex"])) from error
    entry = (data.get("mcp_servers") or {}).get(server)
    if ((command is None) != (entry is None) or (command is not None and entry.get("command") != command)
            or _without_ours(data, server=server) != _without_ours(old, server=server)):
        raise SetupError(Text(said.SETTINGS_FORM, app=APP_NAMES["codex"]))
    return text


def _codex_with(text, command, args, server=SERVER):
    block = ["[mcp_servers.%s]" % server, "command = " + _toml_string(command),
             "args = [" + ", ".join(_toml_string(arg) for arg in args) + "]",
             "startup_timeout_sec = 30", "tool_timeout_sec = %d" % CODEX_TOOL_TIMEOUT]
    base = _codex_without(text, server=server)
    return base + ("\n" if base else "") + "\n".join(block) + "\n"
