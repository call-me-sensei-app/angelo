# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the agent state (chats, snapshots, task memory, telemetry) lives.

The default is the ``angelo-agent`` folder in Blender's user config folder.
``ANGELO_STATE_DIR`` (or a deprecated spelling, see ``product_env``) selects an
isolated state folder instead; nothing is then migrated or aliased.

Before the 2026-10-07 rename the default folder was ``toonlab-agent``.
``state_migration`` moves it once; ``legacy_sibling`` names it for the readers
that must recognize identities recorded there (task-memory profile scope,
retained native CLI profiles, file-journal roots).

Blender keeps one user folder per version (``<product>/5.2/config/angelo-agent``);
``version_carry_over`` moves the state into a newer version's folder on its first
launch, and ``earlier_state_folders`` names every earlier folder the state may
have lived in, for the same readers.

Standard library only: the external CLI client resolves the same folder
without Blender.
"""

import json
import os
import re
import sys
from pathlib import Path

from . import product_env

STATE_FOLDER = "angelo-agent"
LEGACY_STATE_FOLDER = "toonlab-agent"
NATIVE_PROFILES = ("claude-profile", "codex-profile")
# In a version's ``config`` folder, beside the state folder: where its state was carried over from
# (``version_carry_over``). Never inside the state folder, so it does not travel with the state.
CARRY_OVER_RECORD = "angelo-carry-over.json"
DEFAULT_SERVER = "angelo"
SERVER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}\Z")


# This process's own state folder when it is not this version's default: a launch that found the earlier version's
# state in use (``version_carry_over``) works on that folder in place. In-process only, so it never reaches a child
# or an updated app, and the folder keeps the default folder's behaviour (it is no isolated one).
session_redirect = None


def resolve_server_name(server_name=None, environ=None):
    """Validated MCP server / side-by-side profile slug (default ``angelo``).

    Precedence: explicit ``server_name``, then ``ANGELO_MCP_SERVER_NAME``, then ``ANGELO_PROFILE``
    (normalized to ``angelo-<profile>`` unless it already starts with ``angelo-`` / ``angelo_`` or equals ``angelo``).
    """
    if server_name is not None and str(server_name).strip():
        raw = str(server_name).strip().lower()
    else:
        env = os.environ if environ is None else environ
        raw = str(env.get("ANGELO_MCP_SERVER_NAME") or "").strip().lower()
        if not raw:
            prof = str(env.get("ANGELO_PROFILE") or "").strip().lower()
            if not prof:
                return DEFAULT_SERVER
            raw = (prof if (prof == DEFAULT_SERVER or prof.startswith((DEFAULT_SERVER + "-", DEFAULT_SERVER + "_")))
                   else f"{DEFAULT_SERVER}-{prof}")
    if not SERVER_NAME_RE.fullmatch(raw):
        raise ValueError(f"Invalid MCP server name {raw!r}: use 1-32 lowercase [a-z0-9_-] starting with a letter or digit")
    return raw


def _profile_env_source(environ=None):
    """``(slug, variable)`` when ``ANGELO_MCP_SERVER_NAME`` or ``ANGELO_PROFILE`` selects a non-default profile."""
    env = os.environ if environ is None else environ
    if str(env.get("ANGELO_MCP_SERVER_NAME") or "").strip():
        variable = "ANGELO_MCP_SERVER_NAME"
    elif str(env.get("ANGELO_PROFILE") or "").strip():
        variable = "ANGELO_PROFILE"
    else:
        return None, None
    slug = resolve_server_name(None, env)
    return (slug, variable) if slug != DEFAULT_SERVER else (None, None)


def default_config_directory(environ=None, platform=None, home=None):
    """Cross-platform Angelo user ``config`` directory (macOS, Windows, Linux), matching Blender and ``cli_client``."""
    env = os.environ if environ is None else environ
    plat = sys.platform if platform is None else platform
    user_home = Path.home() if home is None else Path(home)
    if env.get("BLENDER_USER_CONFIG"):
        return Path(env["BLENDER_USER_CONFIG"])
    if env.get("BLENDER_USER_RESOURCES"):
        return Path(env["BLENDER_USER_RESOURCES"]) / "config"
    if environ is None and platform is None and home is None:
        bpy_mod = sys.modules.get("bpy")
        if bpy_mod is not None:
            try:
                cfg = bpy_mod.utils.user_resource("CONFIG")
                if cfg:
                    return Path(cfg)
            except Exception:  # noqa: BLE001
                pass
    from .blender_release import RELEASE
    identity = Path(__file__).resolve().parents[2] / "modules" / "angelo_identity.json"
    names = json.loads(identity.read_text(encoding="utf-8"))["paths"]
    if plat == "darwin":
        return user_home / "Library/Application Support" / names["user_dir_name"] / RELEASE / "config"
    if plat == "win32":
        base = Path(env.get("APPDATA") or user_home / "AppData/Roaming")
        return base / names["user_dir_name"] / RELEASE / "config"
    base = Path(env.get("XDG_CONFIG_HOME") or user_home / ".config")
    return base / names["user_dir_name_unix"] / RELEASE / "config"


def state_override(environ=None, *, platform=None, home=None):
    """``(path, variable)`` for an explicit ``ANGELO_STATE_DIR`` or side-by-side profile/server-name folder,
    else ``(None, None)``."""
    value, variable = product_env.lookup("STATE_DIR", environ)
    if value:
        return Path(value), variable
    slug, profile_var = _profile_env_source(environ)
    if slug is not None:
        return default_config_directory(environ=environ, platform=platform, home=home) / f"{STATE_FOLDER}-{slug}", profile_var
    return None, None


def resolve_state_directory(state_directory=None, *, server_name=None, environ=None, platform=None, home=None):
    """Unified state directory resolver shared by Angelo's app, CLI, MCP launcher, and external setup.

    Explicit ``state_directory`` wins, then explicit ``ANGELO_STATE_DIR``, then ``<config>/angelo-agent-<slug>``
    when ``server_name`` / ``ANGELO_MCP_SERVER_NAME`` / ``ANGELO_PROFILE`` resolves to a non-default slug,
    else ``<config>/angelo-agent``.
    """
    if state_directory is not None and str(state_directory).strip():
        return Path(state_directory)
    env = os.environ if environ is None else environ
    explicit, _var = product_env.lookup("STATE_DIR", env)
    if explicit:
        return Path(explicit)
    server = resolve_server_name(server_name, env)
    config = default_config_directory(environ=env, platform=platform, home=home)
    if server != DEFAULT_SERVER:
        return config / f"{STATE_FOLDER}-{server}"
    return config / STATE_FOLDER


def legacy_sibling(state_directory, environ=None):
    """The pre-rename folder beside a default-named state folder, or None.

    Pure path arithmetic on the resolved folder; the result may not exist. An
    explicit ``ANGELO_STATE_DIR`` (any spelling) has no pre-rename sibling.
    """
    if state_override(environ)[0] is not None:
        return None
    directory = Path(state_directory).absolute().resolve()
    if directory.name != STATE_FOLDER:
        return None
    return directory.parent / LEGACY_STATE_FOLDER


def version_key(name):
    """``(major, minor)`` of a per-version folder name (``"5.3"``), or None."""
    parts = name.split(".")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        return None
    return int(parts[0]), int(parts[1])


def per_version(state_directory):
    """``(product folder, (major, minor))`` when ``state_directory`` is ``<product>/<major.minor>/config/<STATE>``."""
    path = Path(state_directory).absolute()
    key = version_key(path.parent.parent.name)
    if path.name != STATE_FOLDER or path.parent.name != "config" or key is None:
        return None, None
    return path.parent.parent.parent, key


def earlier_version_folders(state_directory, strict=False):
    """The same state folder in every earlier version's folder that exists, newest first (one listing). An
    unreadable product folder gives none, or raises ``OSError`` with ``strict``."""
    product, current = per_version(state_directory)
    if product is None:
        return []
    try:
        # With ``strict`` a link to something not there is listed too, so the caller finds it in order.
        names = [(version_key(entry.name), entry.name) for entry in product.iterdir()
                 if entry.is_dir() or (strict and entry.is_symlink())]
    except FileNotFoundError:
        return []
    except OSError:
        if strict:
            raise
        return []
    earlier = sorted((item for item in names if item[0] is not None and item[0] < current), reverse=True)
    return [product / name / "config" / STATE_FOLDER for _key, name in earlier]


def same_place(first, second):
    """Whether two absolute paths name one folder, through any link in either (string-equal paths always do)."""
    if str(first) == str(second):
        return True
    try:
        return Path(first).resolve() == Path(second).resolve()
    except (OSError, RuntimeError):
        return False


def carry_over_record(state_directory):
    """The finished carry-over record beside ``state_directory`` (``version_carry_over``) that moved state into it,
    or None (none, unreadable, still moving, or another folder's)."""
    folder = Path(state_directory).absolute()
    try:
        value = json.loads((folder.parent / CARRY_OVER_RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    if (not isinstance(value, dict) or value.get("status") != "done" or not isinstance(value.get("into"), str)
            or not isinstance(value.get("from"), str) or not Path(value["from"]).is_absolute()
            or not same_place(value["into"], folder)):
        return None
    return value


def carried_chats(state_directory):
    """``{chat id: when}`` of the chats carried into ``state_directory`` from an earlier version. A native context
    such a chat saved before then started in the old working folder, to which a native CLI keys its sessions, and is
    never resumed (``sessions``); chats that were already here keep theirs."""
    record = carry_over_record(state_directory)
    at, chats = (record.get("at"), record.get("chats")) if record else (None, None)
    if not isinstance(at, (int, float)) or not isinstance(chats, list):
        return {}
    found = {chat: float(at) for chat in chats if isinstance(chat, str)}
    returned = record.get("returned")   # Chats brought over again, after a return to the earlier version.
    if isinstance(returned, dict):
        found.update((chat, float(when)) for chat, when in returned.items()
                     if isinstance(chat, str) and isinstance(when, (int, float)))
    return found


def carried_from(state_directory):
    """Every folder the state was carried over from, newest first: the record beside a folder names its source,
    and that source's own record the one before."""
    found, folder = [], Path(state_directory).absolute()
    while len(found) < 32:
        record = carry_over_record(folder)
        if record is None or Path(record["from"]) in found:
            break
        found.append(Path(record["from"]))
        folder = Path(record["from"])
    return found


def earlier_state_folders(state_directory, environ=None):
    """Every folder this profile's state may have lived in before, newest first: the folders it was carried over
    from, the same folder in every earlier version's folder, and the pre-rename sibling of each and of this one.
    Path arithmetic, one listing and small record reads; the folders may not exist. An explicit
    ``ANGELO_STATE_DIR`` has none."""
    if state_override(environ)[0] is not None:
        return []
    found = []
    for folder in [Path(state_directory).absolute()] + carried_from(state_directory) + earlier_version_folders(
            state_directory):
        for candidate in (folder, folder.parent / LEGACY_STATE_FOLDER):
            if candidate not in found and candidate != Path(state_directory).absolute():
                found.append(candidate)
    return found


def relocate(path, legacy, current):
    """``path`` moved from inside ``legacy`` to the same place inside ``current``; else unchanged.

    String-based on purpose: recorded paths may no longer exist.
    """
    text, old = str(path), str(legacy)
    if text == old:
        return str(current)
    if text.startswith(old + "/") or text.startswith(old + "\\"):
        return str(current) + text[len(old):]
    return text
