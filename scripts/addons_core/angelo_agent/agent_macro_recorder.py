# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lightweight verified-turn recorder for Zero-Token Reusable Agent Macros.

Hooks cleanly into desktop ``tool_finalization.complete_result`` and headless
``server_session.HeadlessSession.chat`` so any verified AI-assisted sequence can be
saved as a deterministic, parameterizable Angelo pipeline button in one click.
Pure Python (zero Blender dependency).
"""

import copy
import json
import threading
import time

from . import agent_macro_library as lib

_LOCK = threading.RLock()
_MAX_SESSIONS = 16
_MAX_STEPS_PER_TURN = 64
_MAX_STEP_JSON_BYTES = 262144  # 256 KiB cap prevents multi-MB deep-copy bloat in RAM.


def _result_succeeded(tool_name, result):
    if not isinstance(result, dict):
        return False
    if result.get("error_code") or result.get("interrupted") or result.get("serialization_failed"):
        return False
    if result.get("ok") is False or result.get("success") is False:
        return False
    if tool_name == "angelo_scene_program":
        # Only record APPLY programs that actually committed (never dry-run/preview or refused runs).
        if result.get("committed") is False or result.get("program_committed") is False:
            return False
        if result.get("preview_only") or result.get("mode") == "PREVIEW":
            return False
    return True


def _extract_step(tool_name, arguments, result):
    if tool_name not in lib.RECORDABLE_TOOLS:
        return None
    if not _result_succeeded(tool_name, result):
        return None
    args = arguments if isinstance(arguments, dict) else {}
    if tool_name == "angelo_scene_program":
        prog = args.get("program") if isinstance(args.get("program"), dict) else args
        if not isinstance(prog, dict):
            return None
        mode = str(prog.get("mode") or "APPLY").upper()
        if mode != "APPLY":
            return None
        ops = prog.get("operations")
        if not isinstance(ops, list) or not ops:
            return None
        try:
            raw = json.dumps(prog, separators=(",", ":"))
        except (TypeError, ValueError):
            return None
        if len(raw.encode("utf-8")) > _MAX_STEP_JSON_BYTES:
            return None
        return {
            "tool": tool_name,
            "program": json.loads(raw),
            "ts": time.time(),
        }
    try:
        raw = json.dumps(args, separators=(",", ":"))
    except (TypeError, ValueError):
        return None
    if len(raw.encode("utf-8")) > _MAX_STEP_JSON_BYTES:
        return None
    return {
        "tool": tool_name,
        "arguments": json.loads(raw),
        "ts": time.time(),
    }


class TurnMacroRecorder:
    """Thread-safe bounded recorder keeping recent verified mutating steps per session."""

    def __init__(self):
        self._sessions = {}  # session_key -> {"prompt": str, "steps": [...], "updated": float}
        self._latest_key = None

    def begin_turn(self, session_key, prompt=""):
        key = str(session_key or "default")
        with _LOCK:
            self._sessions[key] = {
                "prompt": str(prompt or "")[:512],
                "steps": [],
                "updated": time.time(),
            }
            self._latest_key = key
            self._trim()

    def record_call(self, session_key, tool_name, arguments, result, *, prompt=""):
        step = _extract_step(tool_name, arguments, result)
        if step is None:
            return False
        key = str(session_key or "default")
        with _LOCK:
            entry = self._sessions.get(key)
            if entry is None:
                entry = {"prompt": str(prompt or "")[:512], "steps": [], "updated": time.time()}
                self._sessions[key] = entry
            elif prompt and not entry["prompt"]:
                entry["prompt"] = str(prompt)[:512]
            if len(entry["steps"]) < _MAX_STEPS_PER_TURN:
                entry["steps"].append(step)
            entry["updated"] = time.time()
            self._latest_key = key
            self._trim()
            return True

    def get_sequence(self, session_key=None):
        with _LOCK:
            key = str(session_key) if session_key else self._latest_key
            if not key or key not in self._sessions:
                # Fall back to most recently updated non-empty session.
                non_empty = [
                    (v["updated"], k, v)
                    for k, v in self._sessions.items()
                    if v.get("steps")
                ]
                if not non_empty:
                    return {"prompt": "", "steps": [], "session_key": None}
                non_empty.sort(reverse=True)
                _, key, entry = non_empty[0]
            else:
                entry = self._sessions[key]
            return {
                "session_key": key,
                "prompt": entry.get("prompt", ""),
                "steps": copy.deepcopy(entry.get("steps") or []),
            }

    def clear(self, session_key=None):
        with _LOCK:
            if session_key is None:
                self._sessions.clear()
                self._latest_key = None
            else:
                self._sessions.pop(str(session_key), None)
                if self._latest_key == str(session_key):
                    self._latest_key = None

    def _trim(self):
        while len(self._sessions) > _MAX_SESSIONS:
            oldest = min(self._sessions.items(), key=lambda kv: kv[1]["updated"])[0]
            self._sessions.pop(oldest, None)


_RECORDER = TurnMacroRecorder()


def begin_turn(session_key, prompt=""):
    _RECORDER.begin_turn(session_key, prompt=prompt)


def record_verified_call(session_key, tool_name, arguments, result, *, prompt=""):
    """Hook called by desktop tool finalization & headless server sessions after a verified tool call."""
    try:
        return _RECORDER.record_call(session_key, tool_name, arguments, result, prompt=prompt)
    except Exception:
        return False


def get_last_sequence(session_key=None):
    return _RECORDER.get_sequence(session_key=session_key)


def save_last_sequence_as_macro(name, *, session_key=None, description="", tags=(), auto_parameterize=True):
    seq = get_last_sequence(session_key=session_key)
    if not seq["steps"]:
        raise lib.MacroError("No verified AI tool sequence recorded in this session yet")
    return lib.save_macro(
        name,
        seq["steps"],
        description=description or seq["prompt"][:240],
        tags=tags,
        source_prompt=seq["prompt"],
        auto_parameterize=auto_parameterize,
    )


def clear_recorded(session_key=None):
    _RECORDER.clear(session_key=session_key)
