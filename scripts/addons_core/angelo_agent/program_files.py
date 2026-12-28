# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""File-based scene programs, modular ``$include`` composition, and ``program dump`` (NO_NUMPY_OK).

Lets coding agents edit scene-as-code files on disk (``.ang.json`` / ``.json``) with standard
``edit_file`` / ``git diff`` workflows instead of resending 100-line JSON arrays inline on every
MCP/CLI call. Supports recursive ``{"$include": "rel.ang.json", "vars": {...}}`` composition with
cycle detection, variable substitution, and strict path confinement across macOS/Windows/Linux.
"""

import copy
import datetime
import json
import os
import re
from pathlib import Path

from . import external_background_paths as bg_paths

MAX_PROGRAM_FILE_BYTES = 2 * 1024 * 1024
MAX_INCLUDE_DEPTH = 8
MAX_TOTAL_INCLUDES = 32
_ALLOWED_EXTS = frozenset({".json", ".ang.json"})
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _is_allowed_program_file(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith(".ang.json") or name.endswith(".json")


def _resolve_confined_program_path(raw_path, *, base_dir=None, workspace_root=None,
                                   state_directory=None, environ=None, must_exist=True):
    if isinstance(raw_path, os.PathLike):
        raw_path = os.fspath(raw_path)
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("program file path must be a non-empty string")
    text = raw_path.strip()
    if "\x00" in text or any(ord(c) < 32 for c in text):
        raise ValueError("program file path must not contain control characters")
    if text.startswith("//"):
        text = text[2:]
    p = Path(text)
    if not p.is_absolute():
        anchor = Path(base_dir) if base_dir is not None else (Path(workspace_root) if workspace_root is not None else None)
        if anchor is None:
            raise ValueError(f"relative program file path requires a workspace root: {raw_path!r}")
        p = anchor / p
    bg_paths.check_no_link_ancestors(p, include_leaf=True, label="program file")
    resolved = p.resolve(strict=False)
    if not _is_allowed_program_file(resolved):
        raise ValueError(f"program file must end with .ang.json or .json: {resolved.name!r}")
    if workspace_root is not None:
        ws = Path(workspace_root).resolve()
        if not bg_paths._within(resolved, ws):
            raise ValueError(f"program file escapes workspace root: {raw_path!r}")
    if bg_paths._is_private_path(resolved, state_directory=state_directory, environ=environ):
        raise ValueError("program file may not access Angelo's private state folder")
    if must_exist:
        if not resolved.is_file():
            raise FileNotFoundError(f"program file does not exist: {raw_path!r}")
        size = resolved.stat().st_size
        if size > MAX_PROGRAM_FILE_BYTES:
            raise ValueError(f"program file exceeds {MAX_PROGRAM_FILE_BYTES} bytes ({size} bytes)")
    return resolved


def _substitute_vars(node, variables):
    if not variables:
        return node
    if isinstance(node, str):
        exact = _VAR_RE.fullmatch(node)
        if exact and exact.group(1) in variables:
            return copy.deepcopy(variables[exact.group(1)])
        return _VAR_RE.sub(lambda m: str(variables[m.group(1)]) if m.group(1) in variables else m.group(0), node)
    if isinstance(node, list):
        return [_substitute_vars(item, variables) for item in node]
    if isinstance(node, dict):
        return {k: _substitute_vars(v, variables) for k, v in node.items()}
    return node


def _expand_ops(ops, *, current_dir, workspace_root, state_directory, environ, stack, counter, variables):
    out = []
    for item in ops:
        if isinstance(item, dict) and "$include" in item:
            if len(stack) >= MAX_INCLUDE_DEPTH:
                raise ValueError(f"$include depth exceeds limit ({MAX_INCLUDE_DEPTH})")
            counter[0] += 1
            if counter[0] > MAX_TOTAL_INCLUDES:
                raise ValueError(f"$include count exceeds limit ({MAX_TOTAL_INCLUDES})")
            inc_raw = item["$include"]
            inc_vars = dict(variables)
            if isinstance(item.get("vars"), dict):
                inc_vars.update(_substitute_vars(item["vars"], variables))
            inc_path = _resolve_confined_program_path(
                inc_raw, base_dir=current_dir, workspace_root=workspace_root,
                state_directory=state_directory, environ=environ, must_exist=True,
            )
            key = str(inc_path)
            if key in stack:
                raise ValueError(f"cyclic $include detected: {inc_path.name}")
            data = _load_json(inc_path)
            if isinstance(data, list):
                sub_ops = data
            elif isinstance(data, dict) and isinstance(data.get("operations"), list):
                sub_ops = data["operations"]
            else:
                raise ValueError(f"included program {inc_path.name!r} must be an operations list or object with 'operations'")
            sub_ops = _substitute_vars(sub_ops, inc_vars)
            stack.add(key)
            try:
                out.extend(_expand_ops(
                    sub_ops, current_dir=inc_path.parent, workspace_root=workspace_root,
                    state_directory=state_directory, environ=environ,
                    stack=stack, counter=counter, variables=inc_vars,
                ))
            finally:
                stack.discard(key)
        else:
            out.append(_substitute_vars(item, variables))
    return out


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as err:
        raise ValueError(f"invalid JSON in program file {path.name!r}: {err}") from None


def load_program_file(file_path, *, workspace_root=None, state_directory=None, environ=None, overrides=None):
    """Load a ``.ang.json`` / ``.json`` scene program file, expanding recursive ``$include`` modules."""
    resolved = _resolve_confined_program_path(
        file_path, workspace_root=workspace_root, state_directory=state_directory,
        environ=environ, must_exist=True,
    )
    raw = _load_json(resolved)
    if not isinstance(raw, dict):
        raise ValueError(f"program file {resolved.name!r} must contain a JSON object")
    program = copy.deepcopy(raw)
    variables = dict(program.pop("vars", {}) or {})
    if isinstance(overrides, dict):
        if isinstance(overrides.get("vars"), dict):
            variables.update(overrides["vars"])
        for k, v in overrides.items():
            if k not in ("file", "vars") and v is not None:
                program[k] = copy.deepcopy(v)
    program.setdefault("mode", "APPLY")
    stack = {str(resolved)}
    counter = [0]
    if isinstance(program.get("operations"), list):
        program["operations"] = _expand_ops(
            program["operations"], current_dir=resolved.parent, workspace_root=workspace_root,
            state_directory=state_directory, environ=environ,
            stack=stack, counter=counter, variables=variables,
        )
    if isinstance(program.get("programs"), list):
        expanded_progs = []
        for sub in program["programs"]:
            if isinstance(sub, dict) and "$include" in sub:
                loaded_sub = load_program_file(
                    sub["$include"], workspace_root=workspace_root,
                    state_directory=state_directory, environ=environ,
                    overrides={"vars": sub.get("vars")} if isinstance(sub.get("vars"), dict) else None,
                )
                expanded_progs.append(loaded_sub)
            elif isinstance(sub, dict) and isinstance(sub.get("operations"), list):
                sub_copy = copy.deepcopy(sub)
                sub_copy["operations"] = _expand_ops(
                    sub_copy["operations"], current_dir=resolved.parent, workspace_root=workspace_root,
                    state_directory=state_directory, environ=environ,
                    stack=stack, counter=counter, variables=variables,
                )
                expanded_progs.append(sub_copy)
            else:
                expanded_progs.append(_substitute_vars(sub, variables))
        program["programs"] = expanded_progs
    return program


def expand_inline_includes(arguments, *, workspace_root=None, state_directory=None, environ=None):
    """Expand ``file`` or inline ``$include`` entries on an ``angelo_scene_program`` call."""
    if not isinstance(arguments, dict):
        return arguments
    if "file" in arguments and arguments["file"] is not None:
        overrides = {k: v for k, v in arguments.items() if k != "file"}
        return load_program_file(
            arguments["file"], workspace_root=workspace_root,
            state_directory=state_directory, environ=environ, overrides=overrides,
        )
    ops = arguments.get("operations")
    progs = arguments.get("programs")
    has_inc = (
        (isinstance(ops, list) and any(isinstance(x, dict) and "$include" in x for x in ops))
        or (isinstance(progs, list) and any(isinstance(x, dict) and "$include" in x for x in progs))
    )
    if not has_inc:
        return arguments
    out = copy.deepcopy(arguments)
    variables = dict(out.pop("vars", {}) or {})
    stack, counter = set(), [0]
    anchor = Path(workspace_root).resolve() if workspace_root else None
    if isinstance(ops, list):
        out["operations"] = _expand_ops(
            ops, current_dir=anchor, workspace_root=workspace_root,
            state_directory=state_directory, environ=environ,
            stack=stack, counter=counter, variables=variables,
        )
    if isinstance(progs, list):
        expanded = []
        for sub in progs:
            if isinstance(sub, dict) and "$include" in sub:
                expanded.append(load_program_file(
                    sub["$include"], workspace_root=workspace_root,
                    state_directory=state_directory, environ=environ,
                    overrides={"vars": sub.get("vars")} if isinstance(sub.get("vars"), dict) else None,
                ))
            else:
                expanded.append(sub)
        out["programs"] = expanded
    return out


def dump_program_journal(entries, out_path=None, *, scene_name="", workspace_root=None,
                         state_directory=None, environ=None):
    """Serialize committed session scene-program operations into a clean replayable ``.ang.json``."""
    ops = []
    for entry in entries or ():
        if isinstance(entry, dict):
            if isinstance(entry.get("operations"), list):
                ops.extend(copy.deepcopy(entry["operations"]))
            elif "kind" in entry:
                ops.append(copy.deepcopy(entry))
    doc = {
        "$schema": "angelo-scene-program/v4",
        "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        **({"scene": str(scene_name)} if scene_name else {}),
        "mode": "APPLY",
        "operations": ops,
    }
    if out_path is not None:
        resolved = _resolve_confined_program_path(
            out_path, workspace_root=workspace_root, state_directory=state_directory,
            environ=environ, must_exist=False,
        )
        resolved.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
        resolved.write_text(payload, encoding="utf-8")
        return {"ok": True, "path": str(resolved), "operations": len(ops), "bytes": len(payload.encode("utf-8"))}
    return doc
