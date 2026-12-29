# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""External AI apps connected over MCP: who they are and their keys.

Pure standard library and no ``bpy``: the listener's connection threads read a
published snapshot of this registry, and the main thread changes it only on a
person's click (Preferences > AI Providers > External AI apps).

``<state>/mcp/clients.json`` (owner-only, atomic replace) records each app
by its client name (a CLI label: ``claude-code``, ``codex``...), the app kind
and when it was connected. Each app's 32-byte key lives in its own owner-only
file, ``<state>/mcp/keys/<name>``; the app's own MCP configuration carries only
``--client <name>``, so a key never lands in a configuration file that an editor
may sync or a dotfile repository may hold. The stdio launcher reads the key
(same user) and proves it in the handshake (``external_cli_protocol.app_proof``).
Disconnecting deletes the key; the app's configuration entry then gets "this app
was disconnected in Angelo".

A connected app talks to Angelo's agent and never calls a tool (``external_agent``). 2.0.0's per-app levels are gone;
a record that still carries them reads the same.

The threat model is the CLI's: same user, local machine. A same-user process
can read the key, so it buys revocation, attribution and no accidental use;
approvals in Angelo stay the boundary (doc/angelo/external_mcp.rst).
"""

import contextlib
import json
import os
import secrets
import threading
import time
import uuid
from pathlib import Path

from . import owned_paths, shared_replace, team_lock, windows_private
# The apps Angelo knows how to set up (external_setup); any other MCP client connects as "other". The same ids are the
# organization policy's ExternalApps (app_policy). Their names: external_app_names, the one naming rule.
from .app_policy import APPS
from .external_app_names import APP_NAMES, DEFAULT_CLIENT  # noqa: F401  (re-exported)
from .external_cli_protocol import read_key, valid_label
from .external_settings import stricter
from .team_org_policy import read_regular
from . import grant_guard as _grant_guard  # noqa: E402  (the entry behind a grant: grant_guard.entry)

APPROVAL_FLOORS = ("AUTO_BOUNDED", "ASK", "READ_ONLY")   # chat_settings' approval modes.
CLIENTS_LOCK = "clients.lock"   # Cross-platform OS file lock serializing load-modify-save of clients.json.
LOCK_TIMEOUT = 10.0
_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS = {}


def _load_tool_sets():
    """Populate MCP tool-set frozensets on first use so importing ``external_clients`` avoids loading ``tool_specs``."""
    from .tool_specs import READ_ONLY_TOOLS, TOOL_MAP
    # Families Angelo's agent never reaches in an app's External conversation (``RuntimeContext.begin`` narrows its
    # allowed tools): workspace files, task-memory updates, Media Studio, the team library, Generation Flows, parallel
    # workers, delegation and the person's workspace mode. ``angelo_attachment_file`` is admitted only for files in a
    # human-granted context folder (``{path, folder?}``); chat ``{reference}`` ids are refused up front.
    NEVER_FOR_APPS = frozenset(name for name in TOOL_MAP if name.startswith(("angelo_studio_", "angelo_team_",
                                                                             "angelo_flow_", "angelo_workers_"))
                               or name in {"angelo_write_file", "angelo_delete_file", "angelo_read_file", "angelo_list_files",
                                           "angelo_context_folder_write",   # The person's folder: never an app's to write.
                                           "angelo_memory_update", "angelo_delegate", "angelo_set_workspace_mode",
                                           "angelo_read_reference",   # The chat's own private references.
                                           # Turning on the engine link lets an engine connect: the person's call only.
                                           "angelo_app_feature",
                                           # Plan mode's card and Go are the person's own chat's (plan_mode.rst; an
                                           # External conversation's START is refused too: planning_controls).
                                           "angelo_plan"})
    # Direct typed-tool calls from an external MCP app or CLI (2.4.0): every Angelo tool outside ``NEVER_FOR_APPS`` and
    # in-app chat-only goal/coach tools. Read-only calls run even under ``AllowExternalAppSteering: false``; job cancel
    # stops running work so it is excluded from ``DIRECT_READ_TOOLS``.
    excluded = NEVER_FOR_APPS | frozenset({"angelo_goal", "angelo_coach_guide"})
    direct = frozenset(TOOL_MAP) - excluded
    direct_read = frozenset((direct & READ_ONLY_TOOLS) - {"angelo_job_cancel"})
    # angelo_goal is offered (2.0.1, maintainer: "same benefit, no handicaps"): a goal held from the app's words follows the
    # person's-words rule (goal_mode.rst); its Start under Ask, Resume and the budget stay the person's presses.
    values = {"NEVER_FOR_APPS": NEVER_FOR_APPS, "DIRECT_EXCLUDED": excluded, "DIRECT_TOOLS": direct,
              "DIRECT_READ_TOOLS": direct_read}
    globals().update(values)
    return values


_LAZY_TOOL_SETS = frozenset({"NEVER_FOR_APPS", "DIRECT_EXCLUDED", "DIRECT_TOOLS", "DIRECT_READ_TOOLS"})


def __getattr__(name):
    if name in _LAZY_TOOL_SETS:
        return _load_tool_sets()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _write_new(temporary, encoding, write, target):
    """Fill the new owner-only file ``temporary`` with ``write(handle)``, then replace ``target`` with it (readers
    share delete, ``shared_replace``); on any failure the temporary file is removed and the error raised."""
    owned_paths.require_writable(target), owned_paths.require_writable(temporary)   # C first, for both names.
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding=encoding) as handle:
            write(handle)
            handle.flush()
            os.fsync(handle.fileno())
        shared_replace.replace(temporary, target)
    except BaseException:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


REPORTED_LIMIT = 40   # Characters of an app's own name its card row shows.


def clean_reported(value):
    """An app's own name as its MCP handshake gave it, safe to show: no control, format or private-use characters
    (direction overrides included), runs of space folded, at most ``REPORTED_LIMIT`` characters; "" for none."""
    import unicodedata
    text = " ".join("".join(ch for ch in str(value or "") if not unicodedata.category(ch).startswith("C")).split())
    return text[:REPORTED_LIMIT].strip()


def _reported_path(state_directory, client):
    return Path(state_directory) / "mcp" / "reported" / (client + ".json")


def reported(state_directory, client):
    """The name ``client`` gave for itself (``record_reported``), "" when none: display only, never trusted."""
    if not valid_label(client):
        return ""
    try:
        raw = json.loads(read_regular(_reported_path(state_directory, client)))
    except (OSError, ValueError):
        return ""
    return clean_reported(raw.get("name")) if isinstance(raw, dict) else ""


def record_reported(state_directory, client, info):
    """Keep the name an app gives in its MCP ``initialize`` (``clientInfo``: its title, else its name) for its row on
    the External AI apps card (UI audit 2.2.0, MW-5: two rows both read "MCP app"). Written by the app's launcher
    beside the registry, never into it; nothing is kept for a name that is empty once cleaned."""
    name = clean_reported(info.get("title") or info.get("name")) if isinstance(info, dict) else ""
    if not name or not valid_label(client) or reported(state_directory, client) == name:
        return
    path = _reported_path(state_directory, client)
    owned_paths.require_writable(path.parent).mkdir(parents=True, exist_ok=True, mode=0o700)
    _make_private(path.parent)
    temporary = path.with_name(client + "." + uuid.uuid4().hex + ".tmp")
    _write_new(temporary, "utf-8", lambda handle: json.dump({"name": name}, handle, ensure_ascii=False), path)


def _make_private(folder):
    """Owner-only: mode 0700, or on Windows this user's protected access list (``windows_private``), where chmod
    sets only the read-only flag. Raises ``OSError``."""
    if windows_private.WINDOWS:
        windows_private.make_private(folder)
    else:
        os.chmod(folder, 0o700)


class AppRegistry:
    """``<state>/mcp/clients.json`` plus one key file per app (module docstring)."""

    def __init__(self, state_directory):
        self.root = Path(state_directory) / "mcp"
        self.path = self.root / "clients.json"
        self.keys = self.root / "keys"

    def load(self):
        """name -> record, skipping anything malformed (a damaged file never grants more)."""
        try:
            raw = json.loads(read_regular(self.path))   # Never waits on a FIFO there (break-it review FR-L2).
        except (OSError, ValueError):
            return {}
        apps = raw.get("apps") if isinstance(raw, dict) else None
        output = {}
        for name, record in (apps or {}).items() if isinstance(apps, dict) else ():
            if not valid_label(name) or not isinstance(record, dict) or record.get("app") not in APPS:
                continue
            stamp = record.get("connected_at")
            output[name] = {"app": record["app"], "connected_at": stamp if isinstance(stamp, (int, float)) else None}
            if record.get("approval") in APPROVAL_FLOORS:   # The person's mode a new conversation never loosens.
                output[name]["approval"] = record["approval"]
            if record.get("goal_ended") is True:   # The person ended a goal of the app's: the next is only proposed.
                output[name]["goal_ended"] = True
        return output

    @contextlib.contextmanager
    def _locked(self, *, create_root=False):
        if create_root:
            owned_paths.require_writable(self.root).mkdir(parents=True, exist_ok=True, mode=0o700)
            _make_private(self.root)
        key = os.path.normcase(os.path.abspath(os.fspath(self.root)))
        with _THREAD_LOCKS_GUARD:
            thread_lock = _THREAD_LOCKS.setdefault(key, threading.RLock())
        with thread_lock, team_lock.held(self.root, timeout=LOCK_TIMEOUT, name=CLIENTS_LOCK):
            yield

    def _save(self, apps):
        owned_paths.require_writable(self.root).mkdir(parents=True, exist_ok=True, mode=0o700)
        _make_private(self.root)
        temporary = self.path.with_name("clients." + uuid.uuid4().hex + ".tmp")
        _write_new(temporary, "utf-8", lambda handle: json.dump(
            {"version": 1, "apps": {name: _saved(record) for name, record in apps.items()}}, handle), self.path)

    def connect(self, app, name=None, *, approval=None):
        """Record an app and write a fresh key; returns its client name.

        A reconnect rotates the key, refuses to hijack a label already registered for a different ``app`` kind,
        retains the stricter approval floor (never weakening e.g. ``READ_ONLY`` -> ``ASK``), and preserves
        ``goal_ended`` from the existing record.
        """
        if app not in APPS:
            raise ValueError("Unknown app")
        if approval is not None and approval not in APPROVAL_FLOORS:
            raise ValueError("Unsupported approval floor")
        name = name or DEFAULT_CLIENT[app]
        if not valid_label(name):
            raise ValueError("Use a client name of 1-32 characters from [A-Za-z0-9._-]")
        with self._locked(create_root=True):
            apps = self.load()
            existing = apps.get(name)
            if existing is not None and existing.get("app") != app:
                raise PermissionError(
                    f"Client label '{name}' is already registered for app '{existing['app']}', not '{app}'"
                )
            owned_paths.require_writable(self.keys).mkdir(parents=True, exist_ok=True, mode=0o700)
            _make_private(self.keys)
            key = self.keys / name
            temporary = key.with_name("." + name + "." + uuid.uuid4().hex + ".tmp")
            _write_new(temporary, "ascii", lambda handle: handle.write(secrets.token_hex(32)), key)
            record = {"app": app, "connected_at": round(time.time())}
            existing_approval = existing.get("approval") if existing is not None else None
            if existing_approval in APPROVAL_FLOORS and approval is not None:
                record["approval"] = stricter(existing_approval, approval)
            elif existing_approval in APPROVAL_FLOORS:
                record["approval"] = existing_approval
            elif approval is not None:
                record["approval"] = approval
            if existing is not None and existing.get("goal_ended") is True:
                record["goal_ended"] = True
            apps[name] = record
            try:
                self._save(apps)
            except BaseException:
                if existing is None:
                    try:
                        key.unlink()
                    except OSError:
                        pass
                raise
            return name

    def record_end(self, name, mode, goal_ended=False):
        """What the app's conversation that ends (a move, a new chat, the person's delete) leaves for its next one:
        ``mode``, its approval, as the floor the next starts from (``ExternalHost.create_conversation``), and
        ``goal_ended`` when the person stopped its goal or its budget ran out, so the app's next goal is only
        proposed (``goal_controls``) until the person starts one. Neither is a grant: both only narrow."""
        if not self.root.exists():
            return
        with self._locked():
            apps = self.load()
            if name not in apps:
                return
            record = dict(apps[name])
            if mode in APPROVAL_FLOORS:
                record["approval"] = mode
            if goal_ended:
                record["goal_ended"] = True
            if record != apps[name]:
                apps[name] = record
                self._save(apps)

    def goal_started(self, name):
        """The person's Start on a goal in the app's conversation: its next goals follow the chat's own rule again."""
        if not self.root.exists():
            return
        with self._locked():
            apps = self.load()
            if apps.get(name, {}).pop("goal_ended", None):
                self._save(apps)

    def disconnect(self, name):
        """Forget the app and delete its key; True when it was connected."""
        if not valid_label(name) or not self.root.exists():
            return False
        with self._locked():
            apps = self.load()
            known = apps.pop(name, None) is not None
            try:
                owned_paths.require_writable(self.keys)
                (self.keys / name).unlink()
            except FileNotFoundError:
                pass
            if known:
                self._save(apps)
            return known

    def key(self, name):
        """The app's 32-byte key, or None (missing, unsafe or malformed: never a weaker check)."""
        return read_key(self.keys / name) if valid_label(name) else None

    def snapshot(self):
        """name -> key for the listener; immutable, read off the main thread."""
        output = {}
        for name in self.load():
            key = self.key(name)
            if key is not None:
                output[name] = key
        return output


def _saved(record):
    saved = {"app": record["app"], "connected_at": record.get("connected_at")}
    if record.get("approval") in APPROVAL_FLOORS:
        saved["approval"] = record["approval"]
    if record.get("goal_ended") is True:
        saved["goal_ended"] = True
    return saved


_grant_guard.entry_methods(AppRegistry, "connect")
_grant_guard.entry_methods(AppRegistry, "disconnect")   # Never a script's: ACCOUNT_OPERATORS.
