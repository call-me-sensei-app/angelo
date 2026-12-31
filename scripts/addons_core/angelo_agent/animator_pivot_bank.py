# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Persistent per-controller Multi-Pivot Bank & Pose-Mode interactive rotate/surface-pick (NO_NUMPY_OK).

Keeps the v4.0.0 temporary helper-session API (``animator_pivot_session.py``) intact while
adding a persistent, zero-mode-switch Pivot Bank stored per object instance on
``obj["angelo_pivot_bank_v1"]`` (up to 12 named local pivots per Pose Bone or Object).
"""

import json
import math
import uuid

from . import anim_offset_math as om, animator_pivot_math as pmath
from .refusal_codes import RefusalError

BANK_PROP = "angelo_pivot_bank_v1"
BANK_VERSION = 1
MAX_BANK_PIVOTS = 12
MAX_BANK_JSON_BYTES = 128 * 1024

PIVOT_KINDS = ("heel", "ball", "toe", "outer_edge", "inner_edge", "floor_center", "edge", "corner", "custom")
PROVENANCE_KINDS = ("MESH_SOLE", "BONE_GEOMETRY", "MANUAL")


# ---------------------------------------------------------------------------
# Pure-Python Bank Codec & Exact Pivot Transform Math (no bpy, no numpy)
# ---------------------------------------------------------------------------

def _finite_vec3(val, default=(0.0, 0.0, 0.0)):
    if not isinstance(val, (list, tuple)) or len(val) != 3:
        return [float(c) for c in default]
    out = []
    for c, d in zip(val, default):
        try:
            f = float(c)
        except (TypeError, ValueError):
            f = float(d)
        if not math.isfinite(f):
            f = float(d)
        out.append(round(f, 6))
    return out


def target_key_for(bone_name=""):
    bn = str(bone_name or "").strip()
    return f"bone:{bn}" if bn else "object"


def default_bank_doc():
    return {"version": BANK_VERSION, "targets": {}}


def load_pivot_bank_doc(raw_json):
    """Parse ``obj['angelo_pivot_bank_v1']`` defensively with strict bounds."""
    if not raw_json:
        return default_bank_doc()
    if isinstance(raw_json, str) and len(raw_json.encode("utf-8")) > MAX_BANK_JSON_BYTES:
        return default_bank_doc()
    try:
        data = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
    except Exception:
        return default_bank_doc()
    if not isinstance(data, dict) or not isinstance(data.get("targets"), dict):
        return default_bank_doc()
    clean_targets = {}
    for tkey, tval in list(data["targets"].items())[:128]:
        if not isinstance(tkey, str) or not isinstance(tval, dict):
            continue
        seen_names = set()
        clean_pivs = []
        for pv in (tval.get("pivots") or ())[:MAX_BANK_PIVOTS]:
            if not isinstance(pv, dict):
                continue
            nm = str(pv.get("name") or "").strip()[:32]
            if not nm or nm.lower() in seen_names:
                continue
            seen_names.add(nm.lower())
            kind = str(pv.get("kind") or "custom").strip().lower()
            if kind not in PIVOT_KINDS:
                kind = "custom"
            prov = str(pv.get("provenance") or "MANUAL").strip().upper()
            if prov not in PROVENANCE_KINDS:
                prov = "MANUAL"
            clean_pivs.append({
                "id": str(pv.get("id") or uuid.uuid4().hex[:10])[:24],
                "name": nm,
                "kind": kind,
                "provenance": prov,
                "at_local": _finite_vec3(pv.get("at_local"), (0.0, 0.0, 0.0)),
                "axes_local_deg": _finite_vec3(pv.get("axes_local_deg"), (0.0, 0.0, 0.0)),
            })
        act = str(tval.get("active_pivot") or "").strip()[:32]
        if act and not any(p["name"] == act for p in clean_pivs):
            act = clean_pivs[0]["name"] if clean_pivs else ""
        elif not act and clean_pivs:
            act = clean_pivs[0]["name"]
        clean_targets[tkey[:80]] = {"active_pivot": act, "pivots": clean_pivs}
    return {"version": BANK_VERSION, "targets": clean_targets}


def dump_pivot_bank_doc(doc):
    raw = json.dumps(doc, separators=(",", ":"), ensure_ascii=False)
    if len(raw.encode("utf-8")) > MAX_BANK_JSON_BYTES:
        raise ValueError("Pivot Bank exceeds maximum serialized size")
    return raw


def world_to_local_pivot(w0_rigid, world_pt):
    """Convert a world-space point into target-local rigid coordinates ``W0^-1 @ p_world``."""
    inv = pmath.rigid_inv(w0_rigid)
    pt = pmath.rigid_transform_point(inv, tuple(float(c) for c in world_pt))
    return [round(float(c), 6) for c in pt]


def local_to_world_pivot(w0_rigid, at_local):
    """Convert a stored target-local pivot ``at_local`` into world coordinates ``W0 @ p_local``."""
    pt = pmath.rigid_transform_point(w0_rigid, tuple(float(c) for c in at_local))
    return (float(pt[0]), float(pt[1]), float(pt[2]))


def rotate_rigid_around_local_pivot(w0_rigid, at_local, axes_local_deg, delta_rot_deg):
    """Compute exact rigid transform ``W' = T(p) A R A^-1 T(-p) W0`` holding ``W' @ at_local == p``.

    ``w0_rigid`` is ``(pos_xyz, quat_wxyz)``; ``axes_local_deg`` & ``delta_rot_deg`` are XYZ Euler degrees.
    """
    p_world = local_to_world_pivot(w0_rigid, at_local)
    q_axes_local = pmath.euler_xyz_deg_to_quat(axes_local_deg or (0.0, 0.0, 0.0))
    q_a = om.quat_normalize(om.quat_mul(w0_rigid[1], q_axes_local))
    q_r = pmath.euler_xyz_deg_to_quat(delta_rot_deg or (0.0, 0.0, 0.0))
    # World-space rotation about pivot axes: R_world = A @ R @ A^-1
    q_world_delta = om.quat_normalize(om.quat_mul(q_a, om.quat_mul(q_r, om.quat_conj(q_a))))
    # Apply rotation around p_world: pos' = p + R_world @ (pos0 - p), q' = R_world @ q0
    rel = (w0_rigid[0][0] - p_world[0], w0_rigid[0][1] - p_world[1], w0_rigid[0][2] - p_world[2])
    rel_rot = pmath.quat_rotate_vec(q_world_delta, rel)
    new_pos = (p_world[0] + rel_rot[0], p_world[1] + rel_rot[1], p_world[2] + rel_rot[2])
    new_q = om.quat_normalize(om.quat_mul(q_world_delta, w0_rigid[1]))
    return (new_pos, new_q)


def select_sparse_seed_frames(frames, knot_frames=None):
    """Build sorted initial sparse frame list containing range ends plus all pivot knot frames."""
    if not frames:
        return []
    fset = {int(frames[0]), int(frames[-1])}
    f0, f1 = int(frames[0]), int(frames[-1])
    for kf in (knot_frames or ()):
        ik = int(round(float(kf)))
        if f0 <= ik <= f1:
            fset.add(ik)
    return sorted(fset)


def choose_midpoint_refinements(
    frames,
    current_keys,
    errors_whole,
    errors_half,
    *,
    max_pos_mm=0.5,
    max_rot_deg=0.5,
):
    """Pick at most one worst-error integer frame per violating inter-key segment for adaptive SPARSE_FIT.

    ``errors_whole[f] = (pos_mm, rot_deg)``, ``errors_half[f] = (pos_mm, rot_deg)`` at ``f + 0.5``.
    Returns sorted list of newly added integer frames (empty when converged).
    """
    keys = sorted(set(int(k) for k in current_keys))
    if len(keys) < 2:
        return []
    frame_set = set(int(f) for f in frames)
    added = []
    for i in range(len(keys) - 1):
        a, b = keys[i], keys[i + 1]
        if b - a <= 1:
            continue
        worst_score = 0.0
        worst_f = None
        for f in range(a, b):
            # Check whole frame f (interior only) and half frame f + 0.5.
            if f > a and f in errors_whole:
                pm, rd = errors_whole[f]
                sc = max(pm / max(max_pos_mm, 1e-6), rd / max(max_rot_deg, 1e-6))
                if sc > 1.0 and sc > worst_score:
                    worst_score, worst_f = sc, f
            if f in errors_half:
                pm, rd = errors_half[f]
                sc = max(pm / max(max_pos_mm, 1e-6), rd / max(max_rot_deg, 1e-6))
                if sc > 1.0 and sc > worst_score:
                    # Pick nearest interior integer frame to f + 0.5
                    cand = f if (f > a and (f + 1 == b or abs(f - 0.5 * (a + b)) <= abs((f + 1) - 0.5 * (a + b)))) else (f + 1)
                    if a < cand < b and cand in frame_set:
                        worst_score, worst_f = sc, cand
        if worst_f is not None and worst_f not in keys:
            added.append(worst_f)
    return sorted(set(added))


# ---------------------------------------------------------------------------
# Blender Runtime Operations (Zero Mode Switch — Stays in Pose / Object Mode)
# ---------------------------------------------------------------------------

def _read_bank(obj):
    if obj is None:
        return default_bank_doc()
    return load_pivot_bank_doc(obj.get(BANK_PROP))


def _write_bank(obj, doc):
    if obj.library is not None or getattr(obj, "override_library", None) is not None:
        raise RefusalError(
            f"Object {obj.name!r} is linked or a library override and cannot store a Pivot Bank",
            code="UNSUPPORTED",
        )
    obj[BANK_PROP] = dump_pivot_bank_doc(doc)


def next_unique_pivot_name(pivots, prefix="pivot"):
    """Allocate the first unused ``{prefix}_{n}`` name without colliding with surviving pivots after deletion."""
    pfx = str(prefix or "pivot").rstrip("_") or "pivot"
    used = {
        (str(p.get("name") or "") if isinstance(p, dict) else str(p or "")).strip().lower()
        for p in (pivots or ())
    }
    idx = 1
    while f"{pfx}_{idx}".lower() in used:
        idx += 1
    return f"{pfx}_{idx}"


def read_target_bank(obj, bone_name=""):
    """Return ``(active_pivot_name, pivots_list)`` for ``(obj, bone_name)``."""
    doc = _read_bank(obj)
    entry = doc["targets"].get(target_key_for(bone_name)) or {"active_pivot": "", "pivots": []}
    return entry["active_pivot"], list(entry["pivots"])


def find_bank_pivot(obj, pivot_name, *, bone_name=""):
    """Look up a named pivot entry in ``(obj, bone_name)``'s bank (case-insensitive fallback)."""
    _, pivs = read_target_bank(obj, bone_name=bone_name)
    want = str(pivot_name or "").strip()
    for p in pivs:
        if p["name"] == want:
            return p
    low = want.lower()
    for p in pivs:
        if p["name"].lower() == low:
            return p
    return None


def inspect_pivot_bank(scene, obj, *, bone_name="", view_layer=None):
    """Read-only inspection of persistent bank pivots (with live world positions)."""
    from . import animator_pivot_core as pcore
    vl = view_layer or (scene.view_layers[0] if scene is not None else None)
    if vl is not None:
        vl.update()
    w0 = pcore._read_world_rigid(obj, bone_name=bone_name)
    active_name, pivs = read_target_bank(obj, bone_name=bone_name)
    out_pivs = []
    for p in pivs:
        pw = local_to_world_pivot(w0, p["at_local"])
        out_pivs.append({
            **p,
            "at_world": [round(c, 5) for c in pw],
            "active": p["name"] == active_name,
        })
    return {
        "target_object": obj.name,
        "bone_name": bone_name or "",
        "active_pivot": active_name,
        "pivot_count": len(out_pivs),
        "pivots": out_pivs,
    }


def upsert_bank_pivot(
    scene,
    obj,
    *,
    bone_name="",
    name="pivot",
    at_local=None,
    at_world=None,
    axes_local_deg=(0.0, 0.0, 0.0),
    kind="custom",
    provenance="MANUAL",
    activate=True,
    view_layer=None,
):
    """Create or update a persistent local rotation pivot on ``(obj, bone_name)`` without mode switching."""
    from . import animator_pivot_core as pcore
    vl = view_layer or (scene.view_layers[0] if scene is not None else None)
    if vl is not None:
        vl.update()
    if obj.type == "ARMATURE" and bone_name and bone_name not in obj.pose.bones:
        raise ValueError(f"Bone {bone_name!r} not found on armature {obj.name!r}")
    nm = str(name or "").strip()[:32]
    if not nm:
        raise ValueError("Pivot name cannot be empty")
    w0 = pcore._read_world_rigid(obj, bone_name=bone_name)
    if at_local is not None:
        loc = _finite_vec3(at_local)
    elif at_world is not None:
        loc = world_to_local_pivot(w0, at_world)
    else:
        loc = world_to_local_pivot(w0, tuple(scene.cursor.location))

    k_clean = str(kind or "custom").strip().lower()
    if k_clean not in PIVOT_KINDS:
        k_clean = "custom"
    p_clean = str(provenance or "MANUAL").strip().upper()
    if p_clean not in PROVENANCE_KINDS:
        p_clean = "MANUAL"

    doc = _read_bank(obj)
    tkey = target_key_for(bone_name)
    entry = doc["targets"].setdefault(tkey, {"active_pivot": "", "pivots": []})
    pivs = entry["pivots"]
    existing = next((p for p in pivs if p["name"].lower() == nm.lower()), None)
    if existing is not None:
        existing["name"] = nm
        existing["kind"] = k_clean
        existing["provenance"] = p_clean
        existing["at_local"] = loc
        existing["axes_local_deg"] = _finite_vec3(axes_local_deg)
        rec = existing
    else:
        if len(pivs) >= MAX_BANK_PIVOTS:
            raise RefusalError(f"Pivot Bank limit ({MAX_BANK_PIVOTS} pivots per target) reached", code="LIMIT_EXCEEDED")
        rec = {
            "id": uuid.uuid4().hex[:10],
            "name": nm,
            "kind": k_clean,
            "provenance": p_clean,
            "at_local": loc,
            "axes_local_deg": _finite_vec3(axes_local_deg),
        }
        pivs.append(rec)
    if activate or not entry.get("active_pivot"):
        entry["active_pivot"] = rec["name"]
    _write_bank(obj, doc)
    return {
        "pivot": {**rec, "at_world": [round(c, 5) for c in local_to_world_pivot(w0, loc)]},
        "active_pivot": entry["active_pivot"],
        "pivot_count": len(pivs),
    }


def remove_bank_pivot(obj, *, bone_name="", name=""):
    """Remove one named pivot (or clear all pivots for target when ``name == '*'``)."""
    doc = _read_bank(obj)
    tkey = target_key_for(bone_name)
    entry = doc["targets"].get(tkey)
    if not entry:
        return {"removed": 0, "active_pivot": "", "pivot_count": 0}
    if str(name).strip() == "*":
        removed = len(entry["pivots"])
        doc["targets"].pop(tkey, None)
        _write_bank(obj, doc)
        return {"removed": removed, "active_pivot": "", "pivot_count": 0}
    want = str(name or "").strip().lower()
    before = len(entry["pivots"])
    entry["pivots"] = [p for p in entry["pivots"] if p["name"].lower() != want]
    removed = before - len(entry["pivots"])
    if entry["active_pivot"].lower() == want:
        entry["active_pivot"] = entry["pivots"][0]["name"] if entry["pivots"] else ""
    if not entry["pivots"]:
        doc["targets"].pop(tkey, None)
    _write_bank(obj, doc)
    return {
        "removed": removed,
        "active_pivot": entry["active_pivot"] if entry["pivots"] else "",
        "pivot_count": len(entry["pivots"]),
    }


def set_active_bank_pivot(obj, *, bone_name="", name=""):
    """Switch the active rotation pivot in ``(obj, bone_name)``'s bank with zero transform pop."""
    doc = _read_bank(obj)
    tkey = target_key_for(bone_name)
    entry = doc["targets"].get(tkey)
    if not entry or not entry["pivots"]:
        raise ValueError(f"No Pivot Bank entries found for {bone_name or obj.name!r}")
    want = str(name or "").strip()
    match = next((p for p in entry["pivots"] if p["name"].lower() == want.lower()), None)
    if match is None:
        raise ValueError(f"Pivot {want!r} not found in Pivot Bank for {bone_name or obj.name!r}")
    entry["active_pivot"] = match["name"]
    _write_bank(obj, doc)
    return {"active_pivot": match["name"], "pivot": dict(match)}


def _mesh_aware_foot_presets(scene, arm, bone_name):
    """Derive anatomical foot sole pivots (heel, ball, toe, outer_edge, inner_edge) from evaluated skin mesh.

    Constructs an anatomical foot frame (forward = ankle->toe, up = character +Z, lateral = side chirality)
    rather than relying on global X so mirrored or rotated characters never swap inner/outer edges.
    Returns ``(presets_world_list, 'MESH_SOLE')`` or ``(None, None)`` when no reliable mesh weights exist.
    """
    import bpy
    from mathutils import Vector
    from .game_rig import role_map

    roles = {}
    fwd_hint = Vector((0.0, -1.0, 0.0))
    try:
        roles, mapping, _ = role_map(arm)
        if getattr(mapping, "forward", None) is not None:
            fwd_hint = Vector(mapping.forward).normalized()
    except Exception:
        roles = {}

    low_bn = str(bone_name or "").lower()
    side = None
    # 1. Resolve via semantic role map first (robust for custom/non-English bone names).
    for s in ("Left", "Right"):
        f_bn = roles.get(s + "Foot")
        t_bn = roles.get(s + "Toes")
        if f_bn and (bone_name == f_bn or bone_name == t_bn or bone_name.endswith("_" + f_bn)):
            side = s
            break
    # 2. Fallback to name tokens only when role map did not match directly.
    if side is None:
        is_foot_ctrl = any(tok in low_bn for tok in ("foot", "ankle", "toe", "leg", "足"))
        if not is_foot_ctrl:
            return None, None
        if any(t in low_bn for t in (".l", "_l", "left", "左")):
            side = "Left"
        elif any(t in low_bn for t in (".r", "_r", "right", "右")):
            side = "Right"
    if side is None:
        return None, None

    foot_deform = roles.get(side + "Foot")
    toe_deform = roles.get(side + "Toes")
    group_names = {n for n in (foot_deform, toe_deform, bone_name) if n}
    if not group_names:
        return None, None

    # Aggregate ALL visible skinned meshes bound to this armature that hold matching foot vertex groups.
    skin_meshes = []
    for o in getattr(scene, "objects", ()):
        if o.type != "MESH":
            continue
        try:
            vis = o.visible_get()
        except Exception:
            vis = not o.hide_viewport
        if not vis:
            continue
        if any(m.type == "ARMATURE" and m.object == arm for m in o.modifiers):
            if any(vg.name in group_names for vg in o.vertex_groups):
                skin_meshes.append(o)
    if not skin_meshes:
        return None, None
    # Prefer dedicated footwear meshes if present alongside full body; otherwise aggregate all visible bound meshes.
    shoe_meshes = [o for o in skin_meshes if any(t in o.name.lower() for t in ("shoe", "boot", "foot", "sole", "sneaker"))]
    chosen_meshes = shoe_meshes if shoe_meshes else skin_meshes

    depsgraph = bpy.context.evaluated_depsgraph_get() if getattr(bpy.context, "scene", None) == scene else None
    pts = []
    for sm in chosen_meshes:
        vg_indices = {vg.index for vg in sm.vertex_groups if vg.name in group_names}
        if not vg_indices:
            continue
        if depsgraph is not None:
            eval_obj = sm.evaluated_get(depsgraph)
            mesh = eval_obj.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
            mw_m = eval_obj.matrix_world
            try:
                for v in mesh.vertices:
                    w_tot = sum(g.weight for g in v.groups if g.group in vg_indices)
                    if w_tot >= 0.35:
                        pts.append(mw_m @ v.co)
            finally:
                eval_obj.to_mesh_clear()
        else:
            mw_m = sm.matrix_world
            for v in sm.data.vertices:
                w_tot = sum(g.weight for g in v.groups if g.group in vg_indices)
                if w_tot >= 0.35:
                    pts.append(mw_m @ v.co)
    if len(pts) < 12:
        return None, None

    # Build posed anatomical foot frame (handles tilted/lifted feet AND negative mirrored armature scale).
    mw_a = arm.matrix_world
    arm_up = mw_a.to_3x3() @ Vector((0.0, 0.0, 1.0))
    base_up = arm_up.normalized() if arm_up.length > 1e-6 else Vector((0.0, 0.0, 1.0))
    up = base_up
    if foot_deform and foot_deform in arm.pose.bones and foot_deform in arm.data.bones:
        pb_f = arm.pose.bones[foot_deform]
        db_f = arm.data.bones[foot_deform]
        r_pose = (mw_a @ pb_f.matrix).to_3x3().normalized()
        r_rest = (mw_a @ db_f.matrix_local).to_3x3().normalized()
        posed_up = (r_pose @ r_rest.inverted_safe()) @ base_up
        if posed_up.length > 1e-6:
            up = posed_up.normalized()
    if foot_deform and toe_deform and foot_deform in arm.pose.bones and toe_deform in arm.pose.bones:
        f_vec = (mw_a @ arm.pose.bones[toe_deform].head) - (mw_a @ arm.pose.bones[foot_deform].head)
    elif foot_deform and foot_deform in arm.pose.bones:
        pb_f = arm.pose.bones[foot_deform]
        f_vec = (mw_a @ pb_f.tail) - (mw_a @ pb_f.head)
    else:
        f_vec = mw_a.to_3x3() @ fwd_hint
    f_vec = f_vec - up * f_vec.dot(up)
    if f_vec.length > 1e-4:
        fwd = f_vec.normalized()
    else:
        fb = Vector((0.0, -1.0, 0.0)) - up * Vector((0.0, -1.0, 0.0)).dot(up)
        fwd = fb.normalized() if fb.length > 1e-4 else Vector((1.0, 0.0, 0.0))
    chirality = -1.0 if mw_a.to_3x3().determinant() < 0.0 else 1.0
    right_vec = fwd.cross(up).normalized() * chirality
    outer_vec = (-right_vec) if side == "Left" else right_vec

    # Origin at centroid of weighted foot vertices; project along character-space up axis with scale-relative sole band.
    origin = sum(pts, Vector((0.0, 0.0, 0.0))) / float(len(pts))
    hs = sorted((p - origin).dot(up) for p in pts)
    sole_h = hs[max(0, int(0.05 * len(hs)))]  # 5th percentile avoids stray heel/lace outliers
    foot_height = max(hs[-1] - hs[0], 1e-4)
    sole_tol = max(0.004, min(0.12 * foot_height, 0.35 * foot_height))
    sole_band = [p for p in pts if (p - origin).dot(up) <= sole_h + sole_tol] or pts

    fs = sorted((p - origin).dot(fwd) for p in sole_band)
    os_ = sorted((p - origin).dot(outer_vec) for p in sole_band)
    f_min, f_max = fs[max(0, int(0.03 * len(fs)))], fs[min(len(fs) - 1, int(0.97 * len(fs)))]
    o_min, o_max = os_[max(0, int(0.03 * len(os_)))], os_[min(len(os_) - 1, int(0.97 * len(os_)))]
    f_mid = 0.5 * (f_min + f_max)
    o_mid = 0.5 * (o_min + o_max)
    f_ball = f_min + 0.72 * (f_max - f_min)

    def _pt(f_c, o_c):
        p = origin + fwd * f_c + outer_vec * o_c + up * sole_h
        return (float(p.x), float(p.y), float(p.z))

    presets = [
        ("heel", "heel", _pt(f_min, o_mid)),
        ("ball", "ball", _pt(f_ball, o_mid)),
        ("toe", "toe", _pt(f_max, o_mid)),
        ("outer_edge", "outer_edge", _pt(f_mid, o_max)),
        ("inner_edge", "inner_edge", _pt(f_mid, o_min)),
    ]
    return presets, "MESH_SOLE"


def _mesh_aware_hand_presets(scene, arm, bone_name):
    """Extract palm_heel, fingertips, thumb_edge, ulnar_edge, wrist_pivot from evaluated hand skin."""
    import bpy
    from mathutils import Vector
    from .game_rig import role_map

    try:
        roles, _, _ = role_map(arm)
    except Exception:
        roles = {}
    low_bn = str(bone_name or "").lower()
    side = None
    for s in ("Left", "Right"):
        h_bn = roles.get(s + "Hand")
        if h_bn and (bone_name == h_bn or bone_name.endswith("_" + h_bn)):
            side = s
            break
    if side is None:
        if not any(tok in low_bn for tok in ("hand", "wrist", "palm", "手")):
            return None, None
        if any(t in low_bn for t in (".l", "_l", "left", "左")):
            side = "Left"
        elif any(t in low_bn for t in (".r", "_r", "right", "右")):
            side = "Right"
    if side is None:
        return None, None

    hand_deform = roles.get(side + "Hand") or (bone_name if bone_name in arm.pose.bones else None)
    if not hand_deform or hand_deform not in arm.pose.bones:
        return None, None
    # Collect hand + descendant finger bone names for vertex-group scan.
    group_names = {hand_deform, bone_name}
    stack = [arm.data.bones[hand_deform]]
    while stack:
        cur_b = stack.pop()
        group_names.add(cur_b.name)
        stack.extend(cur_b.children)

    depsgraph = bpy.context.evaluated_depsgraph_get() if getattr(bpy.context, "scene", None) == scene else None
    pts = []
    for o in getattr(scene, "objects", ()):
        if o.type != "MESH":
            continue
        try:
            vis = o.visible_get()
        except Exception:
            vis = not o.hide_viewport
        if not vis:
            continue
        if not any(m.type == "ARMATURE" and m.object == arm for m in o.modifiers):
            continue
        vg_indices = {vg.index for vg in o.vertex_groups if vg.name in group_names}
        if not vg_indices:
            continue
        if depsgraph is not None:
            eval_obj = o.evaluated_get(depsgraph)
            mesh = eval_obj.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
            mw_m = eval_obj.matrix_world
            try:
                for v in mesh.vertices:
                    if sum(g.weight for g in v.groups if g.group in vg_indices) >= 0.35:
                        pts.append(mw_m @ v.co)
            finally:
                eval_obj.to_mesh_clear()
        else:
            mw_m = o.matrix_world
            for v in o.data.vertices:
                if sum(g.weight for g in v.groups if g.group in vg_indices) >= 0.35:
                    pts.append(mw_m @ v.co)
    mw_a = arm.matrix_world
    pb_h = arm.pose.bones[hand_deform]
    m_h = (mw_a @ pb_h.matrix).to_3x3().normalized()
    fwd = m_h.col[1].normalized()
    lat = m_h.col[0].normalized()
    nrm = m_h.col[2].normalized()
    wrist_w = mw_a @ pb_h.head
    tail_w = mw_a @ pb_h.tail
    if len(pts) < 10:
        span = max((tail_w - wrist_w).length, 0.08)
        mid_w = wrist_w + fwd * (0.5 * span)
        half_w = 0.35 * span
        thumb_w = mid_w + lat * (-half_w if side == "Left" else half_w)
        ulnar_w = mid_w + lat * (half_w if side == "Left" else -half_w)
        heel_w = wrist_w + fwd * (0.25 * span)
        presets = [
            ("palm_heel", "palm", (float(heel_w.x), float(heel_w.y), float(heel_w.z))),
            ("fingertips", "tip", (float(tail_w.x), float(tail_w.y), float(tail_w.z))),
            ("thumb_edge", "inner_edge", (float(thumb_w.x), float(thumb_w.y), float(thumb_w.z))),
            ("ulnar_edge", "outer_edge", (float(ulnar_w.x), float(ulnar_w.y), float(ulnar_w.z))),
            ("wrist_pivot", "custom", (float(wrist_w.x), float(wrist_w.y), float(wrist_w.z))),
        ]
        return presets, "BONE_GEOMETRY"
    origin = sum(pts, Vector((0.0, 0.0, 0.0))) / float(len(pts))
    fs = sorted((p - origin).dot(fwd) for p in pts)
    ls = sorted((p - origin).dot(lat) for p in pts)
    ns = sorted((p - origin).dot(nrm) for p in pts)
    f_min, f_max = fs[max(0, int(0.05 * len(fs)))], fs[min(len(fs) - 1, int(0.97 * len(fs)))]
    l_min, l_max = ls[max(0, int(0.05 * len(ls)))], ls[min(len(ls) - 1, int(0.95 * len(ls)))]
    n_palm = ns[max(0, int(0.15 * len(ns)))]
    f_mid, l_mid = 0.5 * (f_min + f_max), 0.5 * (l_min + l_max)
    f_heel = f_min + 0.18 * (f_max - f_min)

    def _pt(fc, lc, nc=n_palm):
        p = origin + fwd * fc + lat * lc + nrm * nc
        return (float(p.x), float(p.y), float(p.z))

    presets = [
        ("palm_heel", "palm", _pt(f_heel, l_mid)),
        ("fingertips", "tip", _pt(f_max, l_mid)),
        ("thumb_edge", "inner_edge", _pt(f_mid, l_min if side == "Left" else l_max)),
        ("ulnar_edge", "outer_edge", _pt(f_mid, l_max if side == "Left" else l_min)),
        ("wrist_pivot", "custom", (float(wrist_w.x), float(wrist_w.y), float(wrist_w.z))),
    ]
    return presets, "MESH_SOLE"


def auto_populate_contact_presets(scene, obj, *, bone_name="", view_layer=None, overwrite_manual=False):
    """Populate heel/ball/toe/outer/inner (or hand/floor/edge) presets into ``(obj, bone_name)``'s Pivot Bank."""
    from . import animator_pivot_apply as papply

    vl = view_layer or (scene.view_layers[0] if scene is not None else None)
    if vl is not None:
        vl.update()

    presets_world = None
    provenance = "BONE_GEOMETRY"
    if obj.type == "ARMATURE" and bone_name:
        presets_world, prov = _mesh_aware_foot_presets(scene, obj, bone_name)
        if presets_world is None:
            presets_world, prov = _mesh_aware_hand_presets(scene, obj, bone_name)
        if presets_world is not None:
            provenance = prov

    if presets_world is None:
        corners, pos = papply._target_bounds_world(obj, bone_name=bone_name)
        low_bn = str(bone_name or "").lower()
        is_foot = any(tok in low_bn for tok in ("foot", "ankle", "toe", "leg", "足"))
        sug = pmath.suggest_contact_pivots(corners, pos, is_foot=is_foot)
        presets_world = [(s["name"], s["name"] if s["name"] in PIVOT_KINDS else "edge", tuple(s["at"])) for s in sug]
        provenance = "BONE_GEOMETRY"

    from . import animator_pivot_core as pcore
    if obj.type == "ARMATURE" and bone_name and bone_name not in obj.pose.bones:
        raise ValueError(f"Bone {bone_name!r} not found on armature {obj.name!r}")
    w0 = pcore._read_world_rigid(obj, bone_name=bone_name)
    doc = _read_bank(obj)
    tkey = target_key_for(bone_name)
    entry = doc["targets"].setdefault(tkey, {"active_pivot": "", "pivots": []})
    pivs = entry["pivots"]
    existing_lower = {p["name"].lower() for p in pivs}
    batch = list(presets_world[:MAX_BANK_PIVOTS])
    new_needed = sum(1 for nm, _k, _w in batch if str(nm or "").strip()[:32].lower() not in existing_lower)
    if len(pivs) + new_needed > MAX_BANK_PIVOTS:
        raise RefusalError(
            f"Pivot Bank capacity exceeded ({len(pivs)} existing + {new_needed} new > {MAX_BANK_PIVOTS}); remove pivots first",
            code="LIMIT_EXCEEDED",
        )

    added = []
    preserved_manual = []
    for idx, (nm_raw, kind_raw, wpt) in enumerate(batch):
        nm = str(nm_raw or "").strip()[:32]
        if not nm:
            continue
        k_clean = str(kind_raw or "custom").strip().lower()
        if k_clean not in PIVOT_KINDS:
            k_clean = "custom"
        loc = world_to_local_pivot(w0, wpt)
        existing = next((p for p in pivs if p["name"].lower() == nm.lower()), None)
        if existing is not None:
            if not overwrite_manual and str(existing.get("provenance", "")).upper() == "MANUAL":
                preserved_manual.append(existing["name"])
                rec = existing
            else:
                existing["name"] = nm
                existing["kind"] = k_clean
                existing["provenance"] = provenance
                existing["at_local"] = loc
                existing["axes_local_deg"] = [0.0, 0.0, 0.0]
                rec = existing
        else:
            rec = {
                "id": uuid.uuid4().hex[:10],
                "name": nm,
                "kind": k_clean,
                "provenance": provenance,
                "at_local": loc,
                "axes_local_deg": [0.0, 0.0, 0.0],
            }
            pivs.append(rec)
        if idx == 0 or not entry.get("active_pivot"):
            entry["active_pivot"] = rec["name"]
        added.append({**rec, "at_world": [round(c, 5) for c in local_to_world_pivot(w0, rec["at_local"])]})

    _write_bank(obj, doc)
    return {
        "target_object": obj.name,
        "bone_name": bone_name or "",
        "provenance": provenance,
        "pivots_added": len(added),
        "preserved_manual": preserved_manual,
        "pivots": added,
        "active_pivot": entry.get("active_pivot", ""),
    }


def _check_rigid_target_matrix(obj, bone_name=""):
    """Guard against unsupported shear or extreme non-uniform scale that breaks rigid pivot invariance."""
    mat = (obj.matrix_world @ obj.pose.bones[bone_name].matrix) if (obj.type == "ARMATURE" and bone_name) else obj.matrix_world
    m3 = mat.to_3x3()
    cols = [m3.col[0], m3.col[1], m3.col[2]]
    lens = [c.length for c in cols]
    if min(lens) < 1e-6:
        raise RefusalError(f"Target {bone_name or obj.name!r} has degenerate zero scale", code="UNSUPPORTED")
    # Check orthogonality (shear).
    for i in range(3):
        for j in range(i + 1, 3):
            cos_ij = abs(cols[i].dot(cols[j]) / (lens[i] * lens[j]))
            if cos_ij > 0.05:
                raise RefusalError(
                    f"Target {bone_name or obj.name!r} has sheared world transform; apply scale/shear before Pivot Bank rotation",
                    code="UNSUPPORTED",
                )


def _solve_pose_or_object_world(obj, goal_mat, *, bone_name="", key_location=True, key_rotation=True):
    """Set target channels to achieve ``goal_mat`` using Blender's ``convert_space`` for bones when available."""
    from . import animator_pivot_core as pcore
    ent = obj.pose.bones[bone_name] if (obj.type == "ARMATURE" and bone_name) else obj
    prev_q = tuple(float(v) for v in ent.rotation_quaternion) if ent.rotation_mode == "QUATERNION" else None
    if obj.type == "ARMATURE" and bone_name:
        pb = obj.pose.bones[bone_name]
        # Preserve current pose scale while solving exact local basis via convert_space (handles inherit_location/scale).
        cur_scl = pb.scale.copy()
        goal_arm = obj.matrix_world.inverted_safe() @ goal_mat
        if hasattr(obj, "convert_space"):
            basis = obj.convert_space(pose_bone=pb, matrix=goal_arm, from_space="POSE", to_space="LOCAL")
            loc, rot_q, _scl = basis.decompose()
            if key_location:
                pb.location = loc
            if key_rotation:
                if pb.rotation_mode == "QUATERNION":
                    pb.rotation_quaternion = rot_q
                elif pb.rotation_mode == "AXIS_ANGLE":
                    ax_v, ang_v = rot_q.to_axis_angle()
                    pb.rotation_axis_angle = (float(ang_v), float(ax_v.x), float(ax_v.y), float(ax_v.z))
                else:
                    pb.rotation_euler = rot_q.to_euler(pb.rotation_mode, pb.rotation_euler)
            pb.scale = cur_scl
        else:
            pcore._solve_local_basis_for_world(
                obj, goal_mat, bone_name=bone_name, key_location=key_location, key_rotation=key_rotation,
            )
    else:
        pcore._solve_local_basis_for_world(
            obj, goal_mat, bone_name="", key_location=key_location, key_rotation=key_rotation,
        )
    # Preserve quaternion hemisphere sign continuity against previous pose value.
    if key_rotation and prev_q is not None and ent.rotation_mode == "QUATERNION":
        cur_q = tuple(float(v) for v in ent.rotation_quaternion)
        if sum(a * b for a, b in zip(prev_q, cur_q)) < 0.0:
            ent.rotation_quaternion = tuple(-v for v in cur_q)


def rotate_around_active_pivot(
    scene,
    obj,
    delta_rot_deg,
    *,
    bone_name="",
    pivot_name="",
    keyframe=False,
    key_location=None,
    key_rotation=None,
    view_layer=None,
):
    """Rotate ``(obj, bone_name)`` live in Pose/Object Mode around its active bank pivot with zero mode switch."""
    from mathutils import Matrix, Quaternion, Vector
    from . import animator_pivot_core as pcore

    vl = view_layer or (scene.view_layers[0] if scene is not None else None)
    if vl is not None:
        vl.update()
    pcore._guard_pivot_target(obj, bone_name=bone_name)
    _check_rigid_target_matrix(obj, bone_name=bone_name)

    if pivot_name:
        piv = find_bank_pivot(obj, pivot_name, bone_name=bone_name)
        if piv is None:
            raise ValueError(
                f"Pivot {pivot_name!r} not found in Pivot Bank for {bone_name or obj.name!r}. "
                "Run MULTI_PIVOT_INSPECT or PIVOT_BANK_PRESETS first."
            )
    else:
        act_nm, _ = read_target_bank(obj, bone_name=bone_name)
        piv = find_bank_pivot(obj, act_nm, bone_name=bone_name) if act_nm else None
        if piv is None:
            raise ValueError(
                f"No active pivot in Pivot Bank for {bone_name or obj.name!r}. "
                "Run PIVOT_BANK_PRESETS or PIVOT_BANK_SET first."
            )

    w0 = pcore._read_world_rigid(obj, bone_name=bone_name)
    anchor_before = local_to_world_pivot(w0, piv["at_local"])
    w_new = rotate_rigid_around_local_pivot(w0, piv["at_local"], piv.get("axes_local_deg"), delta_rot_deg)
    goal_mat = Matrix.LocRotScale(Vector(w_new[0]), Quaternion(w_new[1]), Vector((1.0, 1.0, 1.0)))

    ent = obj.pose.bones[bone_name] if (obj.type == "ARMATURE" and bone_name) else obj
    rot_path = pcore._rot_data_path(ent)
    saved_loc = tuple(float(v) for v in ent.location)
    saved_rot = tuple(float(v) for v in getattr(ent, rot_path))
    saved_scl = tuple(float(v) for v in ent.scale)

    _solve_pose_or_object_world(obj, goal_mat, bone_name=bone_name, key_location=True, key_rotation=True)
    if vl is not None:
        vl.update()
    w_after = pcore._read_world_rigid(obj, bone_name=bone_name)
    anchor_after = local_to_world_pivot(w_after, piv["at_local"])
    slip_mm = math.sqrt(
        (anchor_after[0] - anchor_before[0]) ** 2
        + (anchor_after[1] - anchor_before[1]) ** 2
        + (anchor_after[2] - anchor_before[2]) ** 2
    ) * 1000.0
    if slip_mm > 2.0:
        # Roll back immediately if an active constraint/ChildOf prevented rigid anchor invariance.
        ent.location = saved_loc
        setattr(ent, rot_path, saved_rot)
        ent.scale = saved_scl
        if vl is not None:
            vl.update()
        raise RefusalError(
            f"Pivot Bank rotation anchor slipped {slip_mm:.2f} mm (likely an active constraint or unsupported space on {bone_name or obj.name!r})",
            code="CHECK_FAILED",
        )

    do_key_loc = bool(keyframe) if key_location is None else bool(key_location)
    do_key_rot = bool(keyframe) if key_rotation is None else bool(key_rotation)
    keyed = False
    created_action = None
    if (do_key_loc or do_key_rot) and scene is not None:
        import bpy
        from . import anim_channels
        action, created_action = pcore._ensure_action_slot(obj)
        layers = list(getattr(action, "layers", ()))
        if anim_channels.solo_set(layers):
            ent.location = saved_loc
            setattr(ent, rot_path, saved_rot)
            ent.scale = saved_scl
            if created_action is not None and created_action.users <= 1:
                obj.animation_data.action = None
                bpy.data.actions.remove(created_action)
            if vl is not None:
                vl.update()
            raise RefusalError(
                "An Animation Layer is soloed on this Action; un-solo layers before keying Pivot Bank rotation",
                code="VALIDATION",
            )
        f = float(getattr(scene, "frame_current_final", scene.frame_current))
        ok_l = bool(ent.keyframe_insert(data_path="location", frame=f)) if do_key_loc else True
        ok_r = bool(ent.keyframe_insert(data_path=rot_path, frame=f)) if do_key_rot else True
        if not (ok_l and ok_r):
            # Atomic rollback: restore pose and clear any partial new action on failure.
            ent.location = saved_loc
            setattr(ent, rot_path, saved_rot)
            ent.scale = saved_scl
            if created_action is not None:
                try:
                    obj.animation_data.action = None
                    if created_action.users == 0:
                        bpy.data.actions.remove(created_action)
                except Exception:
                    pass
            if vl is not None:
                vl.update()
            raise RefusalError(
                f"Failed to insert keyframe(s) on {bone_name or obj.name!r} at frame {f}",
                code="CHECK_FAILED",
            )
        keyed = True

    return {
        "target_object": obj.name,
        "bone_name": bone_name or "",
        "pivot_name": piv["name"],
        "delta_rotation_deg": [round(float(c), 4) for c in delta_rot_deg],
        "anchor_slip_mm": round(slip_mm, 4),
        "keyed": keyed,
        "created_action": created_action,
    }


def resolve_bank_pivots_for_chain(obj, pivots, *, bone_name=""):
    """Expand any pivot spec with ``bank_name`` into concrete local-space pivot specs for ``MULTI_PIVOT_APPLY``."""
    out = []
    for idx, pv in enumerate(pivots or ()):
        b_nm = str(pv.get("bank_name") or "").strip()
        if b_nm:
            entry = find_bank_pivot(obj, b_nm, bone_name=bone_name)
            if entry is None:
                raise ValueError(
                    f"PIVOT_NOT_FOUND: pivots[{idx}] references unknown Pivot Bank entry {b_nm!r} on {bone_name or obj.name!r}. "
                    "Run MULTI_PIVOT_INSPECT or PIVOT_BANK_PRESETS first."
                )
            merged = dict(pv)
            merged["name"] = merged.get("name") or entry["name"]
            merged["at"] = list(entry["at_local"])
            merged["space"] = "LOCAL"
            if merged.get("axes_deg") is None:
                merged["axes_deg"] = list(entry.get("axes_local_deg") or (0.0, 0.0, 0.0))
            out.append(merged)
        else:
            if pv.get("at") is None:
                raise ValueError(f"pivots[{idx}] requires either 'at' [x, y, z] or 'bank_name'")
            out.append(dict(pv))
    return out
