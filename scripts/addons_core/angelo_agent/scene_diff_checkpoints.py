# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Semantic scene diffs (``SCENE_DIFF``, ``angelo diff``) and named checkpoints.

Gives coding agents Git-like binary observability and branching over ``.blend`` scenes:
* ``checkpoint: "before_weathering"`` saves a lightweight named checkpoint (semantic snapshot +
  fast private ``.blend`` copy inside the worker's temp directory, bounded to 16 checkpoints).
* ``restore_checkpoint: "before_weathering"`` instantaneously branches/rolls back to that state.
* ``angelo_query(kind="SCENE_DIFF", against="before_weathering")`` computes a concise semantic
  diff (added/removed objects, transform deltas, vert/tri deltas, material property changes).
"""

import math
import os
import re
import tempfile
import time
from pathlib import Path

_CHECKPOINT_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
MAX_CHECKPOINTS = 16
_CHECKPOINTS = {}  # name -> {"snapshot": dict, "blend_path": str, "saved_at": float}
_BASELINE_SNAPSHOT = None


def validate_checkpoint_name(name):
    text = str(name or "").strip()
    if not _CHECKPOINT_NAME_RE.fullmatch(text):
        raise ValueError("checkpoint name must be 1-64 characters from [A-Za-z0-9._-]")
    return text


def _round_vec(vals, digits=4):
    return [round(float(v), digits) for v in vals]


def _material_signature(mat):
    if mat is None:
        return None
    sig = {"name": mat.name}
    nt = getattr(mat, "node_tree", None)
    if nt is not None:
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            for key in ("Base Color", "Metallic", "Roughness", "Transmission Weight", "Emission Strength"):
                sock = bsdf.inputs.get(key)
                if sock is not None and not sock.is_linked:
                    val = sock.default_value
                    sig[key] = _round_vec(val, 3) if hasattr(val, "__len__") else round(float(val), 3)
    return sig


def capture_scene_snapshot(window):
    """Capture a lightweight, deterministic semantic snapshot of the active Blender scene."""
    import mathutils
    scene = window.scene
    depsgraph = window.view_layer.depsgraph
    depsgraph.update()
    objs = {}
    for obj in scene.objects:
        ev = obj.evaluated_get(depsgraph)
        mw = ev.matrix_world
        loc = _round_vec(mw.translation, 4)
        rot = _round_vec([math.degrees(a) for a in mw.to_euler()], 2)
        scl = _round_vec(mw.to_scale(), 4)
        entry = {"type": obj.type, "loc": loc, "rot_deg": rot, "scale": scl}
        if obj.type == "MESH":
            me = getattr(ev, "data", None)
            if me is not None:
                entry["verts"] = len(me.vertices)
                entry["polys"] = len(me.polygons)
            corners = [mw @ mathutils.Vector(c) for c in ev.bound_box]
            if corners:
                lo = [min(c[i] for c in corners) for i in range(3)]
                hi = [max(c[i] for c in corners) for i in range(3)]
                entry["dims"] = _round_vec([hi[i] - lo[i] for i in range(3)], 4)
            entry["materials"] = [m.name for m in (getattr(obj.data, "materials", ()) or ()) if m is not None]
        elif obj.type == "LIGHT" and getattr(obj, "data", None):
            entry["light_type"] = obj.data.type
            entry["energy"] = round(float(obj.data.energy), 2)
        elif obj.type == "CAMERA" and getattr(obj, "data", None):
            entry["lens"] = round(float(obj.data.lens), 2)
        objs[obj.name] = entry

    mats = {}
    import bpy
    for mat in bpy.data.materials:
        mats[mat.name] = _material_signature(mat)

    return {
        "scene": scene.name,
        "engine": scene.render.engine,
        "frame": int(scene.frame_current),
        "resolution": [int(scene.render.resolution_x), int(scene.render.resolution_y)],
        "object_count": len(objs),
        "objects": objs,
        "materials": mats,
    }


def ensure_baseline(window):
    global _BASELINE_SNAPSHOT
    if _BASELINE_SNAPSHOT is None:
        _BASELINE_SNAPSHOT = capture_scene_snapshot(window)
    return _BASELINE_SNAPSHOT


def diff_snapshots(snap_a, snap_b):
    """Compute a concise, coding-agent-friendly semantic diff between two scene snapshots."""
    oa = (snap_a or {}).get("objects") or {}
    ob = (snap_b or {}).get("objects") or {}
    keys_a, keys_b = set(oa), set(ob)
    added = sorted(keys_b - keys_a)
    removed = sorted(keys_a - keys_b)
    transformed = []
    geometry_changed = []
    for name in sorted(keys_a & keys_b):
        a, b = oa[name], ob[name]
        if a.get("loc") != b.get("loc") or a.get("rot_deg") != b.get("rot_deg") or a.get("scale") != b.get("scale"):
            transformed.append({
                "name": name,
                **({"loc": [a.get("loc"), b.get("loc")]} if a.get("loc") != b.get("loc") else {}),
                **({"rot_deg": [a.get("rot_deg"), b.get("rot_deg")]} if a.get("rot_deg") != b.get("rot_deg") else {}),
                **({"scale": [a.get("scale"), b.get("scale")]} if a.get("scale") != b.get("scale") else {}),
            })
        if (a.get("verts") != b.get("verts") or a.get("polys") != b.get("polys")
                or a.get("materials") != b.get("materials")):
            geometry_changed.append({
                "name": name,
                **({"verts": [a.get("verts"), b.get("verts")]} if a.get("verts") != b.get("verts") else {}),
                **({"polys": [a.get("polys"), b.get("polys")]} if a.get("polys") != b.get("polys") else {}),
                **({"materials": [a.get("materials"), b.get("materials")]} if a.get("materials") != b.get("materials") else {}),
            })

    ma = (snap_a or {}).get("materials") or {}
    mb = (snap_b or {}).get("materials") or {}
    mats_added = sorted(set(mb) - set(ma))
    mats_removed = sorted(set(ma) - set(mb))
    mats_modified = [m for m in sorted(set(ma) & set(mb)) if ma[m] != mb[m]]

    settings_changed = {}
    for k in ("engine", "frame", "resolution"):
        if (snap_a or {}).get(k) != (snap_b or {}).get(k):
            settings_changed[k] = [(snap_a or {}).get(k), (snap_b or {}).get(k)]

    changed = bool(added or removed or transformed or geometry_changed or mats_added or mats_removed or mats_modified or settings_changed)
    return {
        "ok": True,
        "changed": changed,
        "counts": {
            "before_objects": len(oa),
            "after_objects": len(ob),
            "added": len(added),
            "removed": len(removed),
            "transformed": len(transformed),
            "geometry_changed": len(geometry_changed),
            "materials_changed": len(mats_added) + len(mats_removed) + len(mats_modified),
        },
        **({"added": added[:32]} if added else {}),
        **({"removed": removed[:32]} if removed else {}),
        **({"transformed": transformed[:24]} if transformed else {}),
        **({"geometry_changed": geometry_changed[:24]} if geometry_changed else {}),
        **({"materials_added": mats_added[:16]} if mats_added else {}),
        **({"materials_removed": mats_removed[:16]} if mats_removed else {}),
        **({"materials_modified": mats_modified[:16]} if mats_modified else {}),
        **({"settings_changed": settings_changed} if settings_changed else {}),
    }


def _checkpoint_dir():
    base = Path(tempfile.gettempdir()) / f"angelo_ckpt_{os.getpid()}"
    base.mkdir(parents=True, exist_ok=True)
    return base


def save_checkpoint(window, name):
    """Save a named checkpoint (semantic snapshot + fast private .blend copy)."""
    import bpy
    clean = validate_checkpoint_name(name)
    ckpt_dir = _checkpoint_dir()
    blend_path = ckpt_dir / f"{clean}.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path), copy=True, compress=False)
    snap = capture_scene_snapshot(window)
    if clean not in _CHECKPOINTS and len(_CHECKPOINTS) >= MAX_CHECKPOINTS:
        oldest = min(_CHECKPOINTS.items(), key=lambda kv: kv[1]["saved_at"])[0]
        old_rec = _CHECKPOINTS.pop(oldest, None)
        if old_rec and os.path.exists(old_rec["blend_path"]):
            try:
                os.unlink(old_rec["blend_path"])
            except OSError:
                pass
    _CHECKPOINTS[clean] = {"snapshot": snap, "blend_path": str(blend_path), "saved_at": time.time()}
    return {"ok": True, "checkpoint": clean, "object_count": snap["object_count"], "checkpoints": sorted(_CHECKPOINTS)}


def restore_checkpoint(window, name):
    """Restore a named checkpoint instantaneously."""
    import bpy
    clean = validate_checkpoint_name(name)
    rec = _CHECKPOINTS.get(clean)
    if rec is None or not os.path.isfile(rec["blend_path"]):
        raise ValueError(f"Checkpoint {clean!r} not found (available: {sorted(_CHECKPOINTS)})")
    orig_fp = bpy.data.filepath
    try:
        from . import ui
    except Exception:  # noqa: BLE001
        ui = None
    prev_restoring = bool(getattr(ui, "_restoring_snapshot", False)) if ui is not None else False
    if ui is not None:
        ui._restoring_snapshot = True
    try:
        bpy.ops.wm.open_mainfile(filepath=rec["blend_path"], load_ui=False)
        if orig_fp:
            try:
                bpy.ops.wm.save_as_mainfile(filepath=orig_fp, compress=False)
            except Exception:  # noqa: BLE001
                pass
    finally:
        if ui is not None:
            ui._restoring_snapshot = prev_restoring
    if ui is not None:
        try:
            shown = ui.document_key()
            for target in tuple(getattr(ui, "_controllers", {}).values()):
                target.document = shown
                target.document_invalid = False
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "restored_checkpoint": clean, "object_count": len(bpy.context.scene.objects)}


def query_scene_diff(window, against=None):
    """Diff live scene against a named checkpoint or initial baseline snapshot."""
    current = capture_scene_snapshot(window)
    if against:
        clean = validate_checkpoint_name(against)
        rec = _CHECKPOINTS.get(clean)
        if rec is None:
            return {"ok": False, "error": f"Unknown checkpoint {clean!r}", "available_checkpoints": sorted(_CHECKPOINTS)}
        diff = diff_snapshots(rec["snapshot"], current)
        diff["against"] = clean
        return diff
    base = ensure_baseline(window)
    diff = diff_snapshots(base, current)
    diff["against"] = "session_start"
    return diff


def list_checkpoints():
    return sorted(_CHECKPOINTS.keys())


def clear_checkpoints():
    global _BASELINE_SNAPSHOT
    for rec in _CHECKPOINTS.values():
        try:
            if os.path.exists(rec["blend_path"]):
                os.unlink(rec["blend_path"])
        except OSError:
            pass
    _CHECKPOINTS.clear()
    _BASELINE_SNAPSHOT = None
