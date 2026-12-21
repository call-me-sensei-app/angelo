# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-Token Reusable Agent Macros: canonical storage, parameterization, and deterministic instantiation.

Saves any verified AI-assisted tool sequence (e.g. mesh cleanup -> quad retopology -> UV pack -> 4K bake
-> rig transfer -> game LODs) outside any .blend under ``<library>/agent-macros/<sha256[:24]>.json``
so artists and batch pipelines can replay the exact sequence on 100+ assets at zero LLM token cost.
Pure Python (zero Blender dependency).
"""

import copy
import hashlib
import json
import re
import time

from . import owned_paths
from .studio_state import atomic_json, library_directory, read_json

FORMAT = "angelo.agent-macro/1"
MAX_MACROS = 200
MAX_STEPS = 64
MAX_PARAMS = 32

# Operation parameter keys automatically lifted into user-tweakable macro parameters.
_TUNABLE_KEYS = {
    "target_faces": ("int", 100, 500000),
    "resolution": ("int", 64, 8192),
    "decimate_ratio": ("float", 0.02, 1.0),
    "max_triangles": ("int", 100, 2000000),
    "margin": ("float", 0.0, 64.0),
    "padding": ("float", 0.0, 0.25),
    "texel_density": ("float", 1.0, 4096.0),
    "samples": ("int", 1, 1024),
    "lod_count": ("int", 1, 8),
    "voxel_size": ("float", 0.0005, 1.0),
    "iterations": ("int", 1, 200),
    "scale": ("float", 0.001, 1000.0),
    "strength": ("float", 0.0, 10.0),
    "frames": ("int", 1, 240),
    "substeps": ("int", 1, 32),
    "export_format": ("str", None, None),
    "packing": ("str", None, None),
    "target_engine": ("str", None, None),
    "output_dir": ("str", None, None),
    "material_name": ("str", None, None),
}

# Tools that represent deterministic mutating pipeline steps (read-only observations are pruned).
RECORDABLE_TOOLS = frozenset({
    "angelo_scene_program",
    "angelo_apply_recipe",
    "angelo_bake_maps",
})

_OBJ_HANDLE_RE = re.compile(r"^(?:obj|ob|handle):[A-Za-z0-9_.:-]+$")
_PARAM_REF_RE = re.compile(r"^\$([a-zA-Z_][a-zA-Z0-9_]*)$")


class MacroError(ValueError):
    """Validation or storage error for an Agent Macro."""


def directory():
    return library_directory() / "agent-macros"


def _macro_path(name):
    clean = str(name or "").strip()
    if not clean:
        raise MacroError("Macro name must not be empty")
    digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:24]
    return directory() / f"{digest}.json"


def _sanitize_name(name):
    clean = " ".join(str(name or "").strip().split())
    if not clean or len(clean) > 96:
        raise MacroError("Macro name must be 1..96 characters")
    return clean


def _strip_ephemeral_program_fields(program):
    """Remove scene-specific revisions & stale read/write fences so replay binds fresh revisions."""
    out = copy.deepcopy(program)
    if not isinstance(out, dict):
        return out
    out["mode"] = "APPLY"
    out.pop("read_set", None)
    out.pop("write_set", None)
    out.pop("expected_revisions", None)
    out.pop("request_id", None)
    out.pop("preview_id", None)
    return out


def _detect_primary_targets(steps):
    """Find concrete object handles/names referenced across steps in order of first appearance."""
    seen = []

    def _add(val):
        if isinstance(val, str) and val.strip() and not val.startswith("$"):
            if val not in seen:
                seen.append(val)

    for st in steps:
        tool = st.get("tool")
        if tool == "angelo_scene_program":
            prog = st.get("program") or st.get("arguments") or {}
            for op in prog.get("operations") or ():
                if not isinstance(op, dict):
                    continue
                _add(op.get("target"))
                params = op.get("parameters") or {}
                for k in ("target_object", "source_object", "active_object", "mesh_object"):
                    _add(params.get(k))
        elif tool == "angelo_apply_recipe":
            args = st.get("arguments") or {}
            _add(args.get("target"))
            for t in args.get("targets") or ():
                _add(t)
    return seen


def _replace_targets_in_obj(value, target_map):
    if isinstance(value, str):
        return target_map.get(value, value)
    if isinstance(value, list):
        return [_replace_targets_in_obj(v, target_map) for v in value]
    if isinstance(value, dict):
        return {k: _replace_targets_in_obj(v, target_map) for k, v in value.items()}
    return value


def parameterize_sequence(steps, *, auto_parameterize=True):
    """Convert verified raw tool calls into a deterministic, parameterizable macro body.

    Returns ``(clean_steps, parameters)``.
    """
    clean_steps = []
    for raw in steps or ():
        if not isinstance(raw, dict):
            continue
        tool = str(raw.get("tool") or "").strip()
        if tool not in RECORDABLE_TOOLS:
            continue
        if tool == "angelo_scene_program":
            prog = raw.get("program") or raw.get("arguments") or {}
            if not isinstance(prog, dict):
                continue
            ops = prog.get("operations")
            if not isinstance(ops, list) or not ops:
                continue
            clean_steps.append({
                "tool": tool,
                "program": _strip_ephemeral_program_fields(prog),
            })
        else:
            args = copy.deepcopy(raw.get("arguments") or {})
            if isinstance(args, dict):
                args.pop("request_id", None)
                clean_steps.append({"tool": tool, "arguments": args})

    if not clean_steps:
        raise MacroError("No deterministic mutating steps found to save as a macro")
    if len(clean_steps) > MAX_STEPS:
        clean_steps = clean_steps[:MAX_STEPS]

    params = []
    if not auto_parameterize:
        return clean_steps, params

    targets = _detect_primary_targets(clean_steps)
    target_map = {}
    for idx, concrete in enumerate(targets[:4]):
        pname = "target" if idx == 0 else f"target_{idx + 1}"
        target_map[concrete] = f"${pname}"
        params.append({
            "name": pname,
            "type": "target_object",
            "default": "$active" if idx == 0 else concrete,
            "description": "Primary target object" if idx == 0 else f"Additional target object #{idx + 1}",
        })

    if target_map:
        clean_steps = [_replace_targets_in_obj(st, target_map) for st in clean_steps]

    seen_param_names = {p["name"] for p in params}
    for s_idx, st in enumerate(clean_steps):
        if st["tool"] != "angelo_scene_program":
            continue
        for op in st["program"].get("operations") or ():
            if not isinstance(op, dict):
                continue
            op_params = op.get("parameters")
            if not isinstance(op_params, dict):
                continue
            kind = str(op.get("kind") or "op")
            for k, val in list(op_params.items()):
                if len(params) >= MAX_PARAMS:
                    break
                spec = _TUNABLE_KEYS.get(k)
                if spec is None or val is None or isinstance(val, (list, dict)):
                    continue
                if isinstance(val, str) and val.startswith("$"):
                    continue
                ptype, lo, hi = spec
                pname = k if k not in seen_param_names else f"{kind}_{k}"
                if pname in seen_param_names:
                    pname = f"s{s_idx + 1}_{k}"
                if pname in seen_param_names:
                    continue
                seen_param_names.add(pname)
                pdef = {
                    "name": pname,
                    "type": ptype,
                    "default": val,
                    "description": f"{kind}.{k}",
                }
                if lo is not None:
                    pdef["min"] = lo
                if hi is not None:
                    pdef["max"] = hi
                params.append(pdef)
                op_params[k] = f"${pname}"

    return clean_steps, params


def _substitute_params(value, bindings):
    if isinstance(value, str):
        m = _PARAM_REF_RE.match(value)
        if m and m.group(1) in bindings:
            return copy.deepcopy(bindings[m.group(1)])
        return value
    if isinstance(value, list):
        return [_substitute_params(v, bindings) for v in value]
    if isinstance(value, dict):
        return {k: _substitute_params(v, bindings) for k, v in value.items()}
    return value


def instantiate_macro(macro, *, param_values=None, target_handle=None, target_name=None):
    """Deterministically materialize a saved macro into concrete executable tool calls (zero LLM tokens)."""
    if not isinstance(macro, dict) or not isinstance(macro.get("steps"), list):
        raise MacroError("Invalid macro definition")
    bindings = {}
    for pdef in macro.get("parameters") or ():
        if not isinstance(pdef, dict) or not pdef.get("name"):
            continue
        pname = str(pdef["name"])
        val = (param_values or {}).get(pname, pdef.get("default"))
        ptype = pdef.get("type")
        if ptype == "int" and val is not None:
            val = int(val)
            if "min" in pdef:
                val = max(int(pdef["min"]), val)
            if "max" in pdef:
                val = min(int(pdef["max"]), val)
        elif ptype == "float" and val is not None:
            val = float(val)
            if "min" in pdef:
                val = max(float(pdef["min"]), val)
            if "max" in pdef:
                val = min(float(pdef["max"]), val)
        elif ptype == "bool" and val is not None:
            val = bool(val)
        bindings[pname] = val

    if target_handle is not None:
        bindings["target"] = target_handle
    elif target_name is not None and bindings.get("target") in (None, "", "$active"):
        bindings["target"] = target_name

    # Keep any extra ad-hoc overrides passed by caller.
    for k, v in (param_values or {}).items():
        if k not in bindings:
            bindings[k] = v

    resolved_steps = []
    for st in macro["steps"]:
        inst = _substitute_params(st, bindings)
        # Keep object-name parameters consistent when a handle is supplied alongside object name.
        if target_name and inst.get("tool") == "angelo_scene_program":
            for op in (inst.get("program") or {}).get("operations") or ():
                if isinstance(op, dict) and isinstance(op.get("parameters"), dict):
                    for nk in ("target_object", "active_object", "mesh_object"):
                        if op["parameters"].get(nk) == target_handle:
                            op["parameters"][nk] = target_name
        resolved_steps.append(inst)
    return resolved_steps


def normalize_macro(record):
    if not isinstance(record, dict) or record.get("format") != FORMAT:
        raise MacroError("Unrecognized agent macro format")
    name = _sanitize_name(record.get("name"))
    steps = record.get("steps")
    if not isinstance(steps, list) or not steps:
        raise MacroError("Agent macro has no steps")
    params = record.get("parameters") if isinstance(record.get("parameters"), list) else []
    tags = [str(t)[:32] for t in (record.get("tags") or ()) if isinstance(t, str) and t.strip()][:12]
    return {
        "format": FORMAT,
        "name": name,
        "description": str(record.get("description") or "")[:300],
        "tags": tags,
        "saved": float(record.get("saved") or time.time()),
        "source_prompt": str(record.get("source_prompt") or "")[:512],
        "parameters": copy.deepcopy(params[:MAX_PARAMS]),
        "steps": copy.deepcopy(steps[:MAX_STEPS]),
        "zero_token": True,
    }


def macro_digest(macro):
    canonical = json.dumps(
        {"steps": macro.get("steps"), "parameters": macro.get("parameters")},
        sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()[:16]


def save_macro(name, steps, *, description="", tags=(), source_prompt="",
               parameters=None, auto_parameterize=True):
    """Save or overwrite a canonical zero-token Agent Macro under ``name``."""
    clean_name = _sanitize_name(name)
    if parameters is None:
        clean_steps, auto_params = parameterize_sequence(steps, auto_parameterize=auto_parameterize)
    else:
        clean_steps, _ = parameterize_sequence(steps, auto_parameterize=False)
        auto_params = list(parameters)
    record = normalize_macro({
        "format": FORMAT,
        "name": clean_name,
        "description": description,
        "tags": list(tags or ()),
        "saved": time.time(),
        "source_prompt": source_prompt,
        "parameters": auto_params,
        "steps": clean_steps,
    })
    record["digest"] = macro_digest(record)
    path = _macro_path(clean_name)
    existing = list(directory().glob("*.json")) if directory().exists() else []
    if not path.exists() and len(existing) >= MAX_MACROS:
        raise MacroError(f"Agent macro library holds at most {MAX_MACROS} macros; delete one first")
    owned_paths.require_writable(path)
    atomic_json(path, record)
    return record


def load_macro(name):
    path = _macro_path(name)
    record = read_json(path, None)
    if record is None:
        raise MacroError(f"No saved agent macro named '{name}'")
    macro = normalize_macro(record)
    macro["digest"] = macro_digest(macro)
    return macro


def list_macros():
    """Return ``{name: normalized_macro}`` of all valid saved macros sorted by name."""
    out = {}
    root = directory()
    if not root.exists():
        return out
    for path in sorted(root.glob("*.json"))[:MAX_MACROS]:
        record = read_json(path, None)
        if not isinstance(record, dict) or record.get("format") != FORMAT:
            continue
        try:
            macro = normalize_macro(record)
        except MacroError:
            continue
        if path == _macro_path(macro["name"]):
            macro["digest"] = macro_digest(macro)
            out[macro["name"]] = macro
    return dict(sorted(out.items(), key=lambda kv: kv[0].lower()))


def delete_macro(name):
    path = _macro_path(name)
    if not path.exists():
        raise MacroError(f"No saved agent macro named '{name}'")
    owned_paths.require_writable(path)
    path.unlink()
    return True
