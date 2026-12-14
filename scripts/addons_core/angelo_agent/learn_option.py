# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Learn Mode state per chat and persistent default across new chats. No Blender at import.

Three modes (``MODES``):
* ``MODE_OFF`` ("OFF", default): strictly opt-in; no how-to cards and zero prompt/context overhead.
* ``MODE_WATCH`` ("WATCH"): "Teach me as you work" — how-to cards open under typed edits in the chat.
* ``MODE_COACH`` ("COACH"): "Guide me step-by-step" — read-only interactive coaching with 3D viewport
  reference guides (``angelo_coach_guide``) and scene-verified progression.

Kept in one small file of the state folder, ``learn.json``:
``{"version": 1, "teach": [...]}`` (with optional ``"coach"``, ``"off"``, and ``"default"`` keys omitted
when empty/``OFF`` so older builds and existing callers remain 100% compatible). Not in a chat's options
(``chat_settings.stored_options``), which travel to workers and into cache keys.

``load`` reads the file once (at register); ``teaching``, ``teaching_now``, ``mode``, ``enabled``, and
``coaching`` answer from memory only, so transcript drawing never performs disk work. Writes go through a
temporary file and ``shared_replace``; a failed or refused write raises ``OSError`` and leaves memory
unchanged. Main thread only.
"""

import json
import os
import sys
from pathlib import Path

from . import owned_paths, shared_replace

NAME = "learn.json"
VERSION = 1
MAX_CHATS = 512
MAX_ID = 128

MODE_OFF = "OFF"
MODE_WATCH = "WATCH"
MODE_COACH = "COACH"
MODES = (MODE_OFF, MODE_WATCH, MODE_COACH)

_CYCLE_NEXT = {MODE_OFF: MODE_COACH, MODE_COACH: MODE_WATCH, MODE_WATCH: MODE_OFF}

_teach = {}      # State folder (str) -> chat ids with WATCH on, oldest first.
_coach = {}      # State folder (str) -> chat ids with COACH on, oldest first.
_off = {}        # State folder (str) -> chat ids explicitly set OFF (overrides non-OFF default).
_defaults = {}   # State folder (str) -> default mode for new chats in that folder.
_chat_dirs = {}  # chat_id -> state folder (str) for O(1) lookup by chat_id (bounded).
_current = ""    # The state folder the running app uses (``use``): what ``teaching_now`` answers for.


def _clean(found):
    ids = [item for item in found if isinstance(item, str) and 0 < len(item) <= MAX_ID] if isinstance(found, list) else []
    return list(dict.fromkeys(ids))[-MAX_CHATS:]


def _clean_mode(value):
    return value if isinstance(value, str) and value in MODES else MODE_OFF


def _remember_chat_dir(chat_id, directory):
    if not chat_id:
        return
    if chat_id in _chat_dirs:
        del _chat_dirs[chat_id]
    _chat_dirs[chat_id] = directory
    while len(_chat_dirs) > MAX_CHATS:
        _chat_dirs.pop(next(iter(_chat_dirs)))


def _chat_id_of(controller):
    if controller is None:
        return ""
    if isinstance(controller, str):
        return controller if 0 < len(controller) <= MAX_ID else ""
    state = getattr(controller, "state", None)
    cid = state.get("id", "") if isinstance(state, dict) else ""
    return cid if isinstance(cid, str) and 0 < len(cid) <= MAX_ID else ""


def _directory_of(controller):
    if controller is not None and not isinstance(controller, str):
        store = getattr(controller, "store", None)
        directory = getattr(store, "directory", None)
        if directory is not None:
            return str(directory)
    return _current


def _mode_for(directory, chat_id):
    if not chat_id:
        return _defaults.get(directory, MODE_OFF)
    if chat_id in _coach.get(directory, ()):
        return MODE_COACH
    if chat_id in _teach.get(directory, ()):
        return MODE_WATCH
    if chat_id in _off.get(directory, ()):
        return MODE_OFF
    return _defaults.get(directory, MODE_OFF)


def _write(directory, teach_ids, coach_ids, off_ids, default_mode):
    owned_paths.require_writable(directory)
    payload = {"version": VERSION, "teach": teach_ids}
    if coach_ids:
        payload["coach"] = coach_ids
    if off_ids:
        payload["off"] = off_ids
    if default_mode != MODE_OFF:
        payload["default"] = default_mode
    path = Path(directory) / NAME
    temporary = path.with_name("%s.%d.tmp" % (NAME, os.getpid()))
    try:
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        shared_replace.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def _clear_viewport_guide():
    """Safely clear any active 3D viewport trace overlay when leaving Coach Mode."""
    mod = sys.modules.get(__package__ + ".learn_viewport_guide")
    if mod is None:
        try:
            from . import learn_viewport_guide as mod
        except ImportError:
            return
    clear = getattr(mod, "clear", None)
    if callable(clear):
        try:
            clear()
        except Exception:
            pass


def _ensure_manual_workspace():
    """Switch out of Director Mode into Manual layout so menus & Properties are visible for Learn/Coach."""
    mod = sys.modules.get(__package__ + ".director_layout")
    if mod is None:
        try:
            from . import director_layout as mod
        except ImportError:
            return False
    ensure = getattr(mod, "ensure_manual_for_learn", None)
    if not callable(ensure):
        return False
    try:
        return bool(ensure())
    except Exception:
        return False


def load(directory):
    """Read the choices of ``directory`` (the state folder). A missing or unreadable file is "off everywhere"."""
    key = str(directory)
    try:
        record = json.loads(shared_replace.read_text(Path(directory) / NAME))
    except (OSError, ValueError):
        record = {}
    if not isinstance(record, dict):
        record = {}
    coach_ids = _clean(record.get("coach"))
    coach_set = set(coach_ids)
    teach_ids = [cid for cid in _clean(record.get("teach")) if cid not in coach_set]
    active_set = coach_set | set(teach_ids)
    off_ids = [cid for cid in _clean(record.get("off")) if cid not in active_set]
    default_mode = _clean_mode(record.get("default"))
    _teach[key] = teach_ids
    _coach[key] = coach_ids
    _off[key] = off_ids
    _defaults[key] = default_mode
    for cid in coach_ids + teach_ids + off_ids:
        _remember_chat_dir(cid, key)


def use(directory):
    """Read ``directory`` and make it the folder ``teaching_now`` answers for (``learn_ui.register``)."""
    global _current
    load(directory)
    _current = str(directory)


def teaching_now(chat_id):
    """Whether ``chat_id`` has Learn Mode on in the running app's state folder (memory only, no Blender)."""
    return bool(_current) and _mode_for(_current, chat_id) != MODE_OFF


def teaching(directory, chat_id):
    """Whether ``chat_id`` has Learn Mode on in ``directory`` (memory only: False until ``load`` read it)."""
    return _mode_for(str(directory), chat_id) != MODE_OFF


def set_teaching(directory, chat_id, on):
    """Turn Watch mode on or off for ``chat_id`` and save. Raises ``OSError`` when the file cannot be written."""
    owned_paths.require_writable(directory)
    if not isinstance(chat_id, str) or not 0 < len(chat_id) <= MAX_ID:
        raise ValueError("A chat id is a short string")
    key = str(directory)
    if key not in _teach:
        load(directory)
    default_mode = _defaults.get(key, MODE_OFF)
    teach_ids = [item for item in _teach.get(key, ()) if item != chat_id]
    coach_ids = [item for item in _coach.get(key, ()) if item != chat_id]
    off_ids = [item for item in _off.get(key, ()) if item != chat_id]
    if on:
        teach_ids.append(chat_id)
    elif default_mode != MODE_OFF:
        off_ids.append(chat_id)
    teach_ids, coach_ids, off_ids = teach_ids[-MAX_CHATS:], coach_ids[-MAX_CHATS:], off_ids[-MAX_CHATS:]
    _write(directory, teach_ids, coach_ids, off_ids, default_mode)
    _teach[key], _coach[key], _off[key] = teach_ids, coach_ids, off_ids
    _remember_chat_dir(chat_id, key)


def mode(controller=None) -> str:
    """Return ``"OFF"``, ``"WATCH"``, or ``"COACH"`` for ``controller`` (or persistent default if None)."""
    return _mode_for(_directory_of(controller), _chat_id_of(controller))


def enabled(controller=None) -> bool:
    """Whether Learn Mode (``WATCH`` or ``COACH``) is active for ``controller``."""
    return mode(controller) != MODE_OFF


def coaching(controller=None) -> bool:
    """Whether interactive read-only Coach Mode is active for ``controller``."""
    return mode(controller) == MODE_COACH


def coaching_id(chat_id) -> bool:
    """Whether ``chat_id`` is currently in Coach Mode (memory only, for ``turn_context``)."""
    if not isinstance(chat_id, str) or not chat_id:
        return False
    ui = sys.modules.get(__package__ + ".ui")
    if ui is not None:
        controllers = getattr(ui, "_controllers", None) or {}
        controller = controllers.get(chat_id)
        if controller is None:
            shown = getattr(ui, "_controller", None)
            if shown is not None and _chat_id_of(shown) == chat_id:
                controller = shown
        if controller is not None:
            return coaching(controller)
    directory = _chat_dirs.get(chat_id, _current)
    return _mode_for(directory, chat_id) == MODE_COACH


def set_mode(controller, new_mode: str, *, persist: bool = True) -> str:
    """Set Learn Mode (``OFF`` / ``WATCH`` / ``COACH``) for ``controller`` and return the active mode.

    * When ``persist=True``, updates the default mode across new chats (and writes ``learn.json`` when
      bound to a state directory).
    * Leaving ``COACH`` clears any active 3D viewport trace overlay (``learn_viewport_guide.clear``).
    * Entering ``COACH`` revokes pending non-read-only tool calls on ``controller``.
    * Entering ``WATCH`` or ``COACH`` while in Director Mode transitions to Manual layout via
      ``director_layout.ensure_manual_for_learn``.
    """
    if not isinstance(new_mode, str) or new_mode not in MODES:
        raise ValueError("Learn mode must be one of %r" % (MODES,))
    previous = mode(controller)
    directory = _directory_of(controller)
    chat_id = _chat_id_of(controller)
    if persist and directory and directory not in _teach:
        load(directory)
    teach_ids = list(_teach.get(directory, ()))
    coach_ids = list(_coach.get(directory, ()))
    off_ids = list(_off.get(directory, ()))
    default_mode = new_mode if persist or not chat_id else _defaults.get(directory, MODE_OFF)
    if chat_id:
        teach_ids = [item for item in teach_ids if item != chat_id]
        coach_ids = [item for item in coach_ids if item != chat_id]
        off_ids = [item for item in off_ids if item != chat_id]
        if new_mode == MODE_WATCH:
            teach_ids.append(chat_id)
        elif new_mode == MODE_COACH:
            coach_ids.append(chat_id)
        elif default_mode != MODE_OFF:
            off_ids.append(chat_id)
    teach_ids, coach_ids, off_ids = teach_ids[-MAX_CHATS:], coach_ids[-MAX_CHATS:], off_ids[-MAX_CHATS:]
    if persist and directory:
        _write(directory, teach_ids, coach_ids, off_ids, default_mode)
    _teach[directory], _coach[directory], _off[directory] = teach_ids, coach_ids, off_ids
    _defaults[directory] = default_mode
    if chat_id:
        _remember_chat_dir(chat_id, directory)
    if previous == MODE_COACH and new_mode != MODE_COACH:
        _clear_viewport_guide()
    if new_mode == MODE_COACH and controller is not None and not isinstance(controller, str):
        from . import coach_controls
        coach_controls.revoke_pending_mutations(controller)
    if new_mode in (MODE_WATCH, MODE_COACH):
        _ensure_manual_workspace()
    return new_mode


def toggle(controller=None) -> bool:
    """Backward-compatible toggle: ``OFF <-> WATCH``, or ``COACH -> OFF``. Returns ``enabled(controller)``."""
    target = MODE_WATCH if mode(controller) == MODE_OFF else MODE_OFF
    set_mode(controller, target)
    return enabled(controller)


def cycle(controller=None) -> str:
    """Cycle modes: ``OFF -> COACH -> WATCH -> OFF``. Returns the new mode."""
    return set_mode(controller, _CYCLE_NEXT[mode(controller)])


def forget():
    """Drop all cached state (unregister / test isolation)."""
    global _current
    _teach.clear()
    _coach.clear()
    _off.clear()
    _defaults.clear()
    _chat_dirs.clear()
    _current = ""


def reset():
    """Clean test isolation hook: reset all in-memory Learn Mode state."""
    forget()


def clear_caches():
    """Clean test/unregister isolation hook: clear all in-memory Learn Mode state."""
    forget()
