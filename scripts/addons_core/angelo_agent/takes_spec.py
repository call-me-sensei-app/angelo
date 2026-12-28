# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schema, pure data model, and batch-render planning for Takes & Render Overrides (no bpy, no numpy)."""

import json
from pathlib import Path
import re
import tempfile

from types import MappingProxyType

from .action_schema_types import (
    NULLABLE_POINTER, POINTER, array, boolean, enum, integer, nullable, number, obj, text,
)

TAKES_PROP = "angelo_takes_v1"
CLAY_MATERIAL_TOKEN = "CLAY_OVERRIDE"
CLAY_MATERIAL_TITLE = "Angelo_Take_Clay"

TAKE_ACTIONS = (
    "CREATE", "UPDATE", "ACTIVATE", "DELETE", "LIST", "MARK", "CAPTURE_CURRENT", "RESTORE_BASE",
)
RENDER_ENGINES = ("KEEP", "CYCLES", "BLENDER_EEVEE", "BLENDER_WORKBENCH")
COLOR_PRESETS = ("KEEP", "AGX_NONE", "AGX_PUNCHY", "AGX_HIGH_CONTRAST", "STANDARD")
RULE_ACTIONS = ("HIDE", "SHOW", "MATERIAL")
RULE_OBJECT_TYPES = ("ANY", "MESH", "LIGHT", "CAMERA", "CURVE", "EMPTY", "ARMATURE")

COLOR_PRESET_TARGETS = MappingProxyType({
    "AGX_NONE": ("AgX", "None"),
    "AGX": ("AgX", "None"),
    "AGX_PUNCHY": ("AgX", "AgX - Punchy"),
    "AGX_HIGH_CONTRAST": ("AgX", "AgX - High Contrast"),
    "HIGH_CONTRAST": ("AgX", "AgX - High Contrast"),
    "STANDARD": ("Standard", "None"),
})

RULE_PRESET_SPECS = {
    "HIDE_LIGHTS": [{"pattern": "*", "object_type": "LIGHT", "collection": None, "action": "HIDE", "material_name": None}],
    "HIDE_BACKDROP": [{"pattern": "*Backdrop*", "object_type": "ANY", "collection": None, "action": "HIDE", "material_name": None}],
    "CLAY_MESHES": [{"pattern": "*", "object_type": "MESH", "collection": None, "action": "MATERIAL", "material_name": CLAY_MATERIAL_TOKEN}],
}

_SAFE_SLUG = re.compile(r"[^\w-]+", re.UNICODE)
_WINDOWS_RESERVED = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})


def sanitize_take_name(name):
    """Return a clean bounded take name."""
    cleaned = " ".join(str(name or "").strip().split())[:63]
    if not cleaned or cleaned.lower() == "base":
        raise ValueError("Take name must be non-empty and cannot be 'Base'")
    return cleaned


def sanitize_output_suffix(suffix, fallback="take"):
    """Return a filesystem-safe suffix for batch render outputs (preserves Unicode word chars, no path separators)."""
    raw = str(suffix or "").strip()
    slug = _SAFE_SLUG.sub("_", raw).strip("_.")[:48]
    if not slug:
        slug = _SAFE_SLUG.sub("_", str(fallback or "take")).strip("_.")[:48] or "take"
    if slug.casefold() in _WINDOWS_RESERVED:
        slug = f"take_{slug}"[:48]
    return slug


def default_batch_output_root():
    """Return the confined default batch-render directory under the system temp directory."""
    return (Path(tempfile.gettempdir()) / "angelo-takes").resolve()


def confine_batch_output_dir(output_dir="", blend_filepath="", default_root=None):
    """Confine batch-render ``output_dir`` under temp ``angelo-takes`` or the saved ``.blend`` directory."""
    temp_root = Path(default_root).resolve() if default_root else default_batch_output_root()
    allowed_roots = [temp_root]
    blend_str = str(blend_filepath or "").strip()
    blend_dir = Path(blend_str).resolve().parent if blend_str else None
    if blend_dir is not None:
        allowed_roots.append(blend_dir)

    raw = str(output_dir or "").strip()
    if not raw:
        return str(temp_root)

    normalized_raw = raw.replace("\\", "/")
    if ".." in Path(normalized_raw).parts:
        raise ValueError("Batch render output_dir cannot contain '..' traversal segments")

    if normalized_raw.startswith("//"):
        if blend_dir is None:
            raise ValueError("Relative '//' output_dir requires a saved .blend file")
        cand = (blend_dir / normalized_raw[2:]).resolve()
    else:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            base = blend_dir if blend_dir is not None else temp_root
            cand = (base / p).resolve()
        else:
            cand = p.resolve()

    for root in allowed_roots:
        if cand == root or root in cand.parents:
            return str(cand)
    raise ValueError(
        f"Batch render output_dir {raw!r} must be inside {temp_root} or the saved .blend folder"
    )


def normalize_override_rules(raw_rules):
    """Normalize and validate rule-based override definitions."""
    if not isinstance(raw_rules, (list, tuple)):
        return []
    out = []
    for item in list(raw_rules)[:32]:
        if not isinstance(item, dict):
            continue
        action = str(item.get("action") or item.get("rule_action") or "").upper()
        if action not in RULE_ACTIONS:
            continue
        obj_type = str(item.get("object_type") or "ANY").upper()
        if obj_type not in RULE_OBJECT_TYPES:
            obj_type = "ANY"
        pattern = str(item.get("pattern") or "*").strip()[:63] or "*"
        collection = str(item["collection"]).strip()[:64] if item.get("collection") else None
        mat_name = str(item["material_name"]).strip()[:63] if item.get("material_name") else None
        if action == "MATERIAL" and not mat_name:
            continue
        out.append({
            "pattern": pattern,
            "object_type": obj_type,
            "collection": collection,
            "action": action,
            "material_name": mat_name,
        })
    return out


def normalize_light_overrides(raw_lights):
    """Normalize per-light energy/color overrides from a dict or schema entry list."""
    out = {}
    if isinstance(raw_lights, dict):
        items = ((k, v) for k, v in raw_lights.items() if isinstance(v, dict))
    elif isinstance(raw_lights, (list, tuple)):
        items = (
            (entry.get("light") or entry.get("name"), entry)
            for entry in raw_lights if isinstance(entry, dict)
        )
    else:
        return out
    for raw_name, spec in list(items)[:64]:
        name = str(raw_name or "").strip()[:63]
        if not name:
            continue
        energy = spec.get("energy")
        color = spec.get("color")
        norm_e = round(float(energy), 6) if energy is not None else None
        norm_c = (
            [round(max(0.0, min(1.0, float(c))), 6) for c in color[:3]]
            if isinstance(color, (list, tuple)) and len(color) >= 3 else None
        )
        if norm_e is not None or norm_c is not None:
            out[name] = {"energy": norm_e, "color": norm_c}
    return out


def normalize_object_visibility(raw_vis):
    """Normalize per-object visibility overrides ``{name: [hide_viewport, hide_render]}``."""
    if not isinstance(raw_vis, dict):
        return {}
    out = {}
    for name, pair in raw_vis.items():
        clean = str(name or "").strip()[:63]
        if clean and isinstance(pair, (list, tuple)) and len(pair) >= 2:
            out[clean] = [bool(pair[0]), bool(pair[1])]
    return out


def match_color_preset(view_transform, look):
    """Return matching COLOR_PRESETS key for ``(view_transform, look)``, or ``'KEEP'``."""
    vt, lk = str(view_transform or ""), str(look or "")
    for key in COLOR_PRESETS:
        target = COLOR_PRESET_TARGETS.get(key)
        if target and target == (vt, lk):
            return key
    return "KEEP"


def format_unknown_take(store, take_name):
    """Format an informative ``Unknown take`` error message listing available takes."""
    avail = list((store or {}).get("order") or ())
    if avail:
        return f"Unknown take: {take_name!r}. Available: {', '.join(avail)}"
    return f"Unknown take: {take_name!r}. No takes exist yet."


def diff_scene_snapshots(base, cur):
    """Compute a clean overrides dict representing differences from ``base`` to ``cur``."""
    ov = {}
    for key in ("camera", "world_strength", "world_color", "exposure", "frame_start", "frame_end", "samples"):
        if cur.get(key) != base.get(key) and (key != "camera" or cur.get("camera")):
            ov[key] = cur[key]
    cur_eng = str(cur.get("render_engine") or "")
    base_eng = str(base.get("render_engine") or "")
    if cur_eng and cur_eng != base_eng:
        ov["render_engine"] = "BLENDER_EEVEE" if cur_eng == "BLENDER_EEVEE_NEXT" else cur_eng
    cur_vt, cur_lk = cur.get("view_transform"), cur.get("look")
    if cur_vt != base.get("view_transform") or cur_lk != base.get("look"):
        preset = match_color_preset(cur_vt, cur_lk)
        if preset != "KEEP":
            ov["color_preset"] = preset
        if cur_vt:
            ov["view_transform"] = str(cur_vt)
        if cur_lk is not None:
            ov["look"] = str(cur_lk)
    base_cols = base.get("collection_visibility") or {}
    hidden_cols = [
        cname for cname, vis in (cur.get("collection_visibility") or {}).items()
        if (vis[0] or vis[1]) and (cname not in base_cols or base_cols[cname] != vis)
    ]
    if hidden_cols:
        ov["hidden_collections"] = sorted(hidden_cols)
    base_vis = base.get("object_visibility") or {}
    vis_diff = {
        oname: [bool(pair[0]), bool(pair[1])]
        for oname, pair in (cur.get("object_visibility") or {}).items()
        if isinstance(pair, (list, tuple)) and len(pair) >= 2 and base_vis.get(oname) != [bool(pair[0]), bool(pair[1])]
    }
    if vis_diff:
        ov["object_visibility"] = vis_diff
    base_lights = base.get("lights") or {}
    light_diff = {}
    for lname, lspec in (cur.get("lights") or {}).items():
        if not isinstance(lspec, dict):
            continue
        bspec = base_lights.get(lname) or {}
        entry = {}
        if lspec.get("energy") != bspec.get("energy"):
            entry["energy"] = lspec.get("energy")
        if lspec.get("color") != bspec.get("color"):
            entry["color"] = lspec.get("color")
        if entry:
            light_diff[lname] = {"energy": entry.get("energy"), "color": entry.get("color")}
    if light_diff:
        ov["light_overrides"] = light_diff
    return ov


def summarize_take_overrides(take):
    """Return a concise non-empty summary string describing a take's active overrides."""
    parts = []
    if take.get("camera"):
        parts.append(f"camera={take['camera']}")
    if take.get("world_strength") is not None or take.get("world_color") is not None:
        parts.append("world")
    if take.get("light_overrides"):
        parts.append(f"lights={len(take['light_overrides'])}")
    if take.get("override_material"):
        parts.append(f"material={take['override_material']}")
    if take.get("override_rules"):
        parts.append(f"rules={len(take['override_rules'])}")
    if take.get("hidden_collections"):
        parts.append(f"hidden_cols={len(take['hidden_collections'])}")
    if take.get("object_visibility"):
        parts.append(f"obj_vis={len(take['object_visibility'])}")
    if take.get("color_preset", "KEEP") != "KEEP" or take.get("view_transform") or take.get("exposure") is not None:
        parts.append(f"color={take.get('color_preset') if take.get('color_preset', 'KEEP') != 'KEEP' else (take.get('view_transform') or 'exposure')}")
    if take.get("render_engine") and take["render_engine"] != "KEEP":
        parts.append(f"engine={take['render_engine']}")
    if take.get("samples") is not None:
        parts.append(f"samples={take['samples']}")
    if take.get("frame_start") is not None or take.get("frame_end") is not None:
        parts.append(f"frames={take.get('frame_start', '')}-{take.get('frame_end', '')}")
    return ", ".join(parts) if parts else "base"


def default_store():
    """Fresh non-destructive takes store payload."""
    return {
        "version": 1,
        "active_take": None,
        "base": None,
        "takes": {},
        "order": [],
        "material_touched": [],
        "material_added_slots": [],
        "last_review": None,
    }


def _normalize_last_review(raw):
    if not isinstance(raw, dict):
        return None
    html_path = str(raw.get("html") or "").strip()[:1024]
    json_path = str(raw.get("json") or "").strip()[:1024]
    out_dir = str(raw.get("output_dir") or "").strip()[:1024]
    if not html_path:
        return None
    try:
        take_count = max(0, int(raw.get("take_count") or 0))
    except (TypeError, ValueError):
        take_count = 0
    return {
        "html": html_path,
        "json": json_path,
        "output_dir": out_dir,
        "take_count": take_count,
    }


def parse_store(raw):
    """Parse a JSON string or dict into a valid normalized takes store."""
    if isinstance(raw, dict):
        data = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return default_store()
    else:
        return default_store()
    if not isinstance(data, dict):
        return default_store()
    takes = data.get("takes") if isinstance(data.get("takes"), dict) else {}
    order = [n for n in (data.get("order") or []) if isinstance(n, str) and n in takes]
    for name in takes:
        if name not in order:
            order.append(name)
    active = data.get("active_take")
    if active not in takes:
        active = None
    base = data.get("base") if isinstance(data.get("base"), dict) else None
    mat_touched = list(dict.fromkeys(str(n) for n in (data.get("material_touched") or ()) if isinstance(n, str) and n))
    mat_added = list(dict.fromkeys(str(n) for n in (data.get("material_added_slots") or ()) if isinstance(n, str) and n))
    return {
        "version": 1,
        "active_take": active,
        "base": base,
        "takes": {k: dict(v) for k, v in takes.items() if isinstance(v, dict)},
        "order": order,
        "material_touched": mat_touched,
        "material_added_slots": mat_added,
        "last_review": _normalize_last_review(data.get("last_review")),
    }


def serialize_store(store):
    """Deterministic compact JSON serialization for scene IDProperty storage."""
    norm = parse_store(store)
    return json.dumps(norm, sort_keys=True, separators=(",", ":"))


def build_take_record(name, overrides=None, marked=True, output_suffix=""):
    """Construct a normalized take definition dict."""
    clean_name = sanitize_take_name(name)
    ov = dict(overrides or {})
    exp = ov.get("exposure")
    return {
        "name": clean_name,
        "marked": bool(marked),
        "output_suffix": sanitize_output_suffix(output_suffix or clean_name, clean_name),
        "camera": ov.get("camera"),
        "world_strength": ov.get("world_strength"),
        "world_color": list(ov["world_color"]) if ov.get("world_color") is not None else None,
        "color_preset": ov.get("color_preset", "KEEP"),
        "view_transform": ov.get("view_transform"),
        "look": ov.get("look"),
        "exposure": float(exp) if exp is not None else None,
        "hidden_collections": list(dict.fromkeys(str(c) for c in (ov.get("hidden_collections") or []) if c)),
        "object_visibility": normalize_object_visibility(ov.get("object_visibility")),
        "light_overrides": normalize_light_overrides(ov.get("light_overrides")),
        "override_material": ov.get("override_material"),
        "override_objects": list(dict.fromkeys(str(o) for o in (ov.get("override_objects") or []) if o)),
        "override_rules": normalize_override_rules(ov.get("override_rules") or ()),
        "frame_start": ov.get("frame_start"),
        "frame_end": ov.get("frame_end"),
        "render_engine": ov.get("render_engine", "KEEP"),
        "samples": ov.get("samples"),
    }


def plan_batch_render(store, base_stem="render"):
    """Build deterministic ordered render plan with guaranteed unique case-normalized output stems (pure Python)."""
    norm = parse_store(store)
    base = norm.get("base") or {}
    stem = sanitize_output_suffix(base_stem, "render")
    plan = []
    seen_stems = set()
    for name in norm["order"]:
        take = norm["takes"][name]
        if not take.get("marked", False):
            continue
        suffix = sanitize_output_suffix(take.get("output_suffix") or name, name)
        candidate = f"{stem}_{suffix}"
        if candidate.casefold() in seen_stems:
            idx = 2
            while f"{candidate}_{idx}".casefold() in seen_stems:
                idx += 1
            candidate = f"{candidate}_{idx}"
        seen_stems.add(candidate.casefold())
        f_start = take.get("frame_start")
        if f_start is None:
            f_start = int(base.get("frame_start", 1))
        f_end = take.get("frame_end")
        if f_end is None:
            f_end = int(base.get("frame_end", max(f_start, 250)))
        engine = take.get("render_engine", "KEEP")
        if engine == "KEEP":
            engine = str(base.get("render_engine", "CYCLES"))
        plan.append({
            "take": name,
            "output_stem": candidate,
            "camera": take.get("camera") or base.get("camera"),
            "frame_start": int(f_start),
            "frame_end": int(f_end),
            "frame_count": max(1, int(f_end) - int(f_start) + 1),
            "render_engine": engine,
            "samples": take.get("samples") if take.get("samples") is not None else base.get("samples"),
        })
    return plan


OVERRIDE_RULE_SCHEMA = obj({
    "pattern": text(63, "*"),
    "object_type": enum(RULE_OBJECT_TYPES, "ANY"),
    "collection": nullable(text(64)),
    "rule_action": enum(RULE_ACTIONS, "HIDE"),
    "material_name": nullable(text(63)),
}, ["rule_action"])

LIGHT_OVERRIDE_SCHEMA = obj({
    "light": POINTER,
    "energy": nullable(number(0.0, 1000000.0)),
    "color": nullable(array(number(0.0, 1.0), 3, 3)),
}, ["light"])

SCENE_TAKE_MANAGE_SCHEMA = obj({
    "operation": enum(TAKE_ACTIONS, "CREATE"),
    "take_name": nullable(text(63)),
    "marked": nullable({"type": "boolean"}),
    "output_suffix": nullable(text(48)),
    "camera": NULLABLE_POINTER,
    "world_strength": nullable(number(0.0, 1000.0)),
    "world_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "light_overrides": array(LIGHT_OVERRIDE_SCHEMA, 0, 64, []),
    "color_preset": enum(COLOR_PRESETS, "KEEP"),
    "exposure": nullable(number(-10.0, 10.0)),
    "hidden_collections": array(text(63), 0, 64, []),
    "override_material": nullable(text(63)),
    "targets": dict(array(POINTER, 0, 64, []), uniqueItems=True),
    "override_rules": array(OVERRIDE_RULE_SCHEMA, 0, 32, []),
    "frame_start": nullable(integer(0, 100000)),
    "frame_end": nullable(integer(0, 100000)),
    "render_engine": enum(RENDER_ENGINES, "KEEP"),
    "samples": nullable(integer(1, 4096)),
    "activate": boolean(False),
}, ["operation"])

TAKES_SCHEMAS = {"scene_take_manage": SCENE_TAKE_MANAGE_SCHEMA}
TAKES_SCENE_KINDS = frozenset({"scene_take_manage"})
TAKES_MUTATIONS = {"scene_take_manage": ("scene",)}
TAKES_CREATES = {"scene_take_manage": ["material_if_clay"]}
TAKES_NOTES = {
    "scene_take_manage": (
        "scene_take_manage: targets the bound scene handle (auto-bound when omitted) to manage non-destructive "
        "scene Takes & Render Overrides (CREATE, UPDATE, ACTIVATE, DELETE, LIST, MARK, CAPTURE_CURRENT, "
        "RESTORE_BASE). Supports camera, world_strength/world_color, color_preset, hidden_collections, "
        "override_material (existing material name or 'CLAY_OVERRIDE') on targets, frame_start/frame_end, "
        "render_engine, samples, and marked batch-render selection. Switching takes always restores the Base "
        "snapshot cleanly first so overrides never bleed across takes."
    ),
}


def canonical_scene_take_manage(result, _raw):
    params = result["parameters"]
    op_mode = params["operation"]
    if op_mode in ("CREATE", "UPDATE", "ACTIVATE", "DELETE", "MARK", "CAPTURE_CURRENT"):
        if not params.get("take_name"):
            raise ValueError(f"scene_take_manage operation {op_mode} requires a non-empty take_name")
        params["take_name"] = sanitize_take_name(params["take_name"])
    f_start, f_end = params.get("frame_start"), params.get("frame_end")
    if f_start is not None and f_end is not None and f_end < f_start:
        raise ValueError("scene_take_manage frame_end must be >= frame_start")
    if params.get("targets") and not params.get("override_material") and op_mode in ("CREATE", "UPDATE"):
        raise ValueError("scene_take_manage targets require override_material (material name or 'CLAY_OVERRIDE')")
    for rule in params.get("override_rules") or ():
        act = rule.get("rule_action") or rule.get("action")
        if act == "MATERIAL" and not rule.get("material_name"):
            raise ValueError("scene_take_manage MATERIAL override_rule requires material_name")
    for lo in params.get("light_overrides") or ():
        if lo.get("energy") is None and lo.get("color") is None:
            raise ValueError("scene_take_manage light_overrides entry requires energy or color")


def takes_spec_rules():
    return {"scene_take_manage": canonical_scene_take_manage}


def takes_references(operation):
    if operation.get("kind") != "scene_take_manage":
        return []
    params = operation.get("parameters") or {}
    refs = []
    if params.get("camera"):
        refs.append(params["camera"])
    refs.extend(params.get("targets") or ())
    for lo in params.get("light_overrides") or ():
        if isinstance(lo, dict) and lo.get("light"):
            refs.append(lo["light"])
    return refs


def takes_work_counts(_kind, _params, base_counts):
    return base_counts
