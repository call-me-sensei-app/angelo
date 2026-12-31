# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 Geometry Nodes live anisotropic strain & per-zone pure-C SWING_TWIST_Y drivers.

Fixes all Neon XHigh + Opus 5.6 XHigh P0/P1 findings:
- Derives rest edge length dynamically from ``angelo_ff_rest_pos`` via ``FieldAtIndex`` and inserts
  ``Angelo_FlexFolds_GN`` immediately AFTER the last deform modifier (BEFORE Subsurf/Solidify/Bevel!).
- True per-zone multi-joint isolation: ONE pure-C ``SWING_TWIST_Y`` ``ROT_W`` driver per zone bone
  (twist excluded, gimbal-free, exact swing angle ``2*acos(min(1,abs(w)))``) routed via
  ``GeometryNodeIndexSwitch`` indexed by ``angelo_ff_zone_slot`` — zero 4-bone cap, zero cross-joint bleed!
- Metric-scaled bone-aligned rest coordinates (``angelo_ff_coord``) + skin-weight zone isolation
  (zero 0.01-scale FBX mismatch, zero crease swimming, zero Z-axis singularity, zero waist->arm bleed).
- Multi-rig humanoid bone map covering Mixamo (``mixamorig:LeftLeg``), UE5 (``calf_l``/``spine_01``),
  VRM/VRoid (``J_Bip_L_LowerLeg``), Rigify, and GNM, excluding ``eyeball``/``thumb``/``finger``.
- No zone miss fallback to 1.0 everywhere: empty/missed zones stay 0.0 with explicit ``ZONE_MISS`` warnings.
"""

from __future__ import annotations

import hashlib
import math
import re

import bpy
import numpy as np
from mathutils import Euler, Matrix, Vector

from .math_core import evaluate_zones_detailed
from .spec import (
    ATTR_COMPRESS,
    ATTR_FOLD_COORD,
    ATTR_REST_POS,
    ATTR_STRETCH,
    ATTR_STRETCH_ZONE,
    ATTR_ZONE_BEND_ONLY,
    ATTR_ZONE_DENSITY,
    ATTR_ZONE_MASK,
    ATTR_ZONE_SLOT,
    ATTR_ZONE_STRENGTH,
    FLEX_GN_GROUP_PREFIX,
    FLEX_MOD_NAME,
    JOINT_DEFAULTS,
)

# Multi-rig humanoid bone patterns (Mixamo, UE5, VRM/VRoid, Rigify, GNM, Unity Humanoid)
# paired with explicit negative filters so ``ball`` never matches ``eyeball`` and ``hand`` never matches ``thumb``.
_JOINT_RULES = {
    "KNEES": (
        re.compile(r"(^mixamorig:(left|right)leg$|^j_bip_[lr]_lowerleg$|lower.?leg|shin|calf|knee)", re.IGNORECASE),
        re.compile(r"(up.?leg|thigh|ik|pole|target|mch|twist)", re.IGNORECASE),
    ),
    "ANKLES": (
        re.compile(r"(^mixamorig:(left|right)foot$|^j_bip_[lr]_foot$|foot|ankle)", re.IGNORECASE),
        re.compile(r"(toe|ball|heel|ik|pole|target|mch|roll)", re.IGNORECASE),
    ),
    "TOES": (
        re.compile(r"(toe.?base|toe|foot.?ball|^ball[._\-][lr]$)", re.IGNORECASE),
        re.compile(r"(eye|eyeball|head|ik|mch|end$)", re.IGNORECASE),
    ),
    "HIPS": (
        re.compile(r"(^mixamorig:(left|right)upleg$|^j_bip_[lr]_upperleg$|upper.?leg|upleg|thigh)", re.IGNORECASE),
        re.compile(r"(lower|shin|calf|ik|pole|target|mch|twist)", re.IGNORECASE),
    ),
    "WAIST": (
        re.compile(r"(^mixamorig:spine1?$|^j_bip_c_spine$|spine[._\-]?0*1$|spine[._\-]?0*2$|waist|abdomen|^spine$)", re.IGNORECASE),
        re.compile(r"(ik|fk|mch|org|chest|neck)", re.IGNORECASE),
    ),
    "CHEST": (
        re.compile(r"(^mixamorig:spine2$|^j_bip_c_(upper)?chest$|spine[._\-]?0*3$|upper.?chest|chest|torso)", re.IGNORECASE),
        re.compile(r"(ik|fk|mch|org|breast|bust)", re.IGNORECASE),
    ),
    "ELBOWS": (
        re.compile(r"(^mixamorig:(left|right)forearm$|^j_bip_[lr]_lowerarm$|forearm|lower.?arm|elbow)", re.IGNORECASE),
        re.compile(r"(upper|ik|pole|target|mch|twist)", re.IGNORECASE),
    ),
    "WRISTS": (
        re.compile(r"(^mixamorig:(left|right)hand$|^j_bip_[lr]_hand$|hand|wrist)", re.IGNORECASE),
        re.compile(r"(thumb|index|middle|ring|pinky|little|finger|meta|ik|mch|twist)", re.IGNORECASE),
    ),
}

_LEFT_RE = re.compile(r"([._\-\s:]l$|[:._\-\s]left|^left|left[._\-\s]|j_bip_l_|^l[._\-])", re.IGNORECASE)
_RIGHT_RE = re.compile(r"([._\-\s:]r$|[:._\-\s]right|^right|right[._\-\s]|j_bip_r_|^r[._\-])", re.IGNORECASE)

_DEFORM_MOD_TYPES = frozenset({"ARMATURE", "CORRECTIVE_SMOOTH", "SURFACE_DEFORM", "MESH_DEFORM", "LATTICE", "HOOK"})


def _sock(sockets, name, fallback_idx=0):
    s = sockets.get(name)
    return s if s is not None else sockets[fallback_idx]


def _short_uid(seed_str):
    return hashlib.sha256(str(seed_str).encode("utf-8")).hexdigest()[:8]


def _world_scale_tuple(obj):
    sc = obj.matrix_world.to_scale()
    return (max(abs(float(sc.x)), 1e-6), max(abs(float(sc.y)), 1e-6), max(abs(float(sc.z)), 1e-6))


def compute_topology_hash(mesh):
    """Deterministic topology digest so ``INSPECT`` detects stale rest attributes after mesh edits."""
    return hashlib.sha256(
        f"{len(mesh.vertices)}:{len(mesh.edges)}:{len(mesh.polygons)}".encode("ascii")
    ).hexdigest()[:12]


def find_armature_for_mesh(obj):
    if obj is None:
        return None
    for mod in getattr(obj, "modifiers", ()):
        if mod.type == "ARMATURE" and mod.object is not None and mod.object.type == "ARMATURE":
            return mod.object
    if obj.parent is not None and obj.parent.type == "ARMATURE":
        return obj.parent
    return None


def match_joint_bones(arm_obj, joint_key):
    """Match humanoid joint bones across Mixamo, UE5, VRM/VRoid, Rigify, and GNM armatures."""
    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.data is None:
        return []
    rule = _JOINT_RULES.get(str(joint_key or "").upper())
    if rule is None:
        return []
    inc_re, exc_re = rule
    deform_hits, all_hits = [], []
    for b in arm_obj.data.bones:
        if inc_re.search(b.name) and not exc_re.search(b.name):
            all_hits.append(b.name)
            if b.use_deform:
                deform_hits.append(b.name)
    chosen = deform_hits or all_hits
    if str(joint_key).upper() in ("WAIST", "CHEST"):
        return chosen[:1]
    left = [n for n in chosen if _LEFT_RE.search(n)]
    right = [n for n in chosen if _RIGHT_RE.search(n)]
    if left or right:
        out = []
        if left:
            out.append(left[0])
        if right:
            out.append(right[0])
        return out
    return chosen[:2]


def _bone_zone_euler_deg(obj, arm_obj, bone):
    """Derive object-space XYZ Euler orientation aligning local +Z along the bone's limb axis."""
    if bone is None or arm_obj is None:
        return [0.0, 0.0, 0.0]
    mw_arm = arm_obj.matrix_world.to_3x3()
    mw_obj_inv = obj.matrix_world.to_3x3().inverted()
    b_rot = mw_obj_inv @ mw_arm @ bone.matrix_local.to_3x3()
    # Blender bone local Y runs head->tail (limb axis). Map limb axis -> zone local Z!
    limb_z = b_rot.col[1].normalized()
    limb_x = b_rot.col[0].normalized()
    limb_y = limb_z.cross(limb_x)
    if limb_y.length < 1e-5:
        fb = Vector((1.0, 0.0, 0.0)) if abs(limb_z.z) > 0.85 else Vector((0.0, 0.0, 1.0))
        limb_y = limb_z.cross(fb).normalized()
    else:
        limb_y.normalize()
    limb_x = limb_y.cross(limb_z).normalized()
    rot_m = Matrix((limb_x, limb_y, limb_z)).transposed()
    eul = rot_m.to_euler("XYZ")
    return [round(math.degrees(float(eul.x)), 2), round(math.degrees(float(eul.y)), 2), round(math.degrees(float(eul.z)), 2)]


def _mesh_rest_arrays(obj):
    mesh = obj.data
    n_v = len(mesh.vertices)
    if n_v == 0:
        return np.zeros((0, 3), dtype=np.float64)
    co = np.empty(n_v * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    return co.reshape(n_v, 3).astype(np.float64)


def _extract_skin_masks(obj, zones):
    """Build per-zone skin-weight masks from anchor/moving bone vertex groups to prevent cross-limb bleed."""
    vgroups = getattr(obj, "vertex_groups", None)
    mesh = getattr(obj, "data", None)
    if not vgroups or mesh is None or not len(mesh.vertices):
        return {}
    n_v = len(mesh.vertices)
    vg_by_name = {vg.name: vg.index for vg in vgroups}
    masks = {}
    for z in zones or ():
        zid = str(z.get("zone_id") or "")
        names = [b for b in (z.get("moving_bone"), z.get("anchor_bone")) if b and b in vg_by_name]
        if not zid or not names:
            continue
        target_ids = {vg_by_name[n] for n in names}
        w_arr = np.zeros(n_v, dtype=np.float64)
        for v in mesh.vertices:
            acc = 0.0
            for g in v.groups:
                if g.group in target_ids:
                    acc += float(g.weight)
            w_arr[v.index] = min(1.0, acc * 1.4)
        if float(w_arr.max()) > 0.05:
            masks[zid] = w_arr
    return masks


def resolve_joint_zone_spec(obj, arm_obj, joint_key, *, fabric_cfg=None, zone_id_prefix="zone"):
    """Auto-resolve bone(s), rest center, bone-aligned orientation & angle range for one canonical joint."""
    jkey = str(joint_key or "AUTO").upper()
    jdef = JOINT_DEFAULTS.get(jkey, JOINT_DEFAULTS["KNEES"])
    cfg = fabric_cfg or {}
    pts = _mesh_rest_arrays(obj)
    sc = _world_scale_tuple(obj)
    if len(pts) == 0:
        return []
    pts_m = pts * np.asarray(sc)[None, :]
    lo_m, hi_m = pts_m.min(axis=0), pts_m.max(axis=0)
    mid = 0.5 * (pts.min(axis=0) + pts.max(axis=0))
    span_m = np.maximum(hi_m - lo_m, 0.05)

    inv_obj = obj.matrix_world.inverted()
    bones = match_joint_bones(arm_obj, jkey) if (arm_obj is not None and jkey in JOINT_DEFAULTS) else []
    out = []
    for idx, bname in enumerate(bones):
        bone = arm_obj.data.bones.get(bname)
        if bone is None:
            continue
        head_l = inv_obj @ (arm_obj.matrix_world @ bone.head_local)
        head_m = np.array([head_l.x * sc[0], head_l.y * sc[1], head_l.z * sc[2]], dtype=np.float64)
        margin_m = 0.14
        if np.any(head_m < (lo_m - margin_m)) or np.any(head_m > (hi_m + margin_m)):
            continue
        side = "_l" if _LEFT_RE.search(bname) else ("_r" if _RIGHT_RE.search(bname) else "")
        out.append({
            "zone_id": f"{zone_id_prefix}_{jkey.lower()}{side}_{idx + 1}",
            "joint": jkey,
            "behavior": "SOFT_TISSUE" if jkey == "TOES" else str(cfg.get("behavior", "DYNAMIC_CREASES")).upper(),
            "shape": str(cfg.get("shape", "PINCH_POINTS")).upper(),
            "anchor_bone": bone.parent.name if bone.parent is not None else None,
            "moving_bone": bname,
            "center": [round(float(head_l.x), 4), round(float(head_l.y), 4), round(float(head_l.z), 4)],
            "rotation_deg": _bone_zone_euler_deg(obj, arm_obj, bone),
            "along_cm": float(jdef["along_cm"]),
            "across_cm": float(jdef["across_cm"]),
            "strength_mm": float(cfg.get("strength_mm", 3.0)),
            "density": float(cfg.get("density", jdef["density"])),
            "pinch": float(cfg.get("pinch", 0.75)),
            "uneven_height": float(cfg.get("uneven_height", 0.70)),
            "softness": float(cfg.get("softness", 0.50)),
            "thin_lines": float(cfg.get("thin_lines", 0.0)),
            "start_deg": float(jdef["start_deg"]),
            "full_deg": float(jdef["full_deg"]),
            "sensitivity_pct": 100.0,
            "grow_from_bend": True,
            "wrap": bool(jdef["wrap"]),
            "all_round": bool(jdef["all_round"]),
            "mirror": False,
            "enabled": True,
        })
    if not out and arm_obj is None:
        out.append({
            "zone_id": f"{zone_id_prefix}_{jkey.lower()}_1",
            "joint": jkey,
            "behavior": str(cfg.get("behavior", "DYNAMIC_CREASES")).upper(),
            "shape": str(cfg.get("shape", "PINCH_POINTS")).upper(),
            "anchor_bone": None,
            "moving_bone": None,
            "center": [round(float(mid[0]), 4), round(float(mid[1]), 4), round(float(mid[2]), 4)],
            "rotation_deg": [0.0, 0.0, 0.0],
            "along_cm": round(max(8.0, min(40.0, float(span_m[0]) * 100.0 * 0.85)), 2),
            "across_cm": round(max(6.0, min(30.0, float(span_m[2]) * 100.0 * 0.55)), 2),
            "strength_mm": float(cfg.get("strength_mm", 3.0)),
            "density": float(cfg.get("density", jdef["density"])),
            "pinch": float(cfg.get("pinch", 0.75)),
            "uneven_height": float(cfg.get("uneven_height", 0.70)),
            "softness": float(cfg.get("softness", 0.50)),
            "thin_lines": float(cfg.get("thin_lines", 0.0)),
            "start_deg": float(jdef["start_deg"]),
            "full_deg": float(jdef["full_deg"]),
            "sensitivity_pct": 100.0,
            "grow_from_bend": True,
            "wrap": bool(jdef["wrap"]),
            "all_round": bool(jdef["all_round"]),
            "mirror": False,
            "enabled": True,
        })
    return out


def auto_detect_humanoid_zones(obj, arm_obj, joints=None, *, fabric_cfg=None, include_sheer_stretch=False):
    """Auto-place bone-aligned fold zones (+ optional opposite-side stretched zones) onto ``obj``."""
    req_joints = [str(j).upper() for j in (joints or ())]
    unsupported = [j for j in req_joints if j in ("OWN_BONES", "FX_FLOAT", "PROXIMITY_CONTACT")]
    if unsupported:
        raise ValueError(
            f"QUICK_SETUP joints={unsupported} require explicit bone/param specs; use ADD_ZONE with "
            "anchor_bone/moving_bone or fx_value instead."
        )
    if not req_joints or "AUTO" in req_joints or "ALL_BODY" in req_joints:
        target_joints = ["KNEES", "ELBOWS", "WAIST", "HIPS", "WRISTS", "ANKLES", "CHEST", "TOES"]
    else:
        target_joints = [j for j in req_joints if j in JOINT_DEFAULTS]

    cfg = fabric_cfg or {}
    sheer = bool(include_sheer_stretch or cfg.get("enable_sheer_stretch", False))
    sc = _world_scale_tuple(obj)
    zones = []
    seq = 0
    for jkey in target_joints:
        found = resolve_joint_zone_spec(obj, arm_obj, jkey, fabric_cfg=cfg, zone_id_prefix="z")
        for z in found:
            seq += 1
            z["zone_id"] = f"{jkey.lower()}_{seq}"
            zones.append(z)
            if sheer and jkey in ("KNEES", "ELBOWS", "HIPS"):
                seq += 1
                sc_c = list(z["center"])
                # Offset front-of-knee / outer-elbow by ~4.5 cm in object local space (scaled cleanly!).
                off_y = (-0.045 if jkey == "KNEES" else 0.035) / sc[1]
                sc_c[1] = round(sc_c[1] + off_y, 4)
                sz = dict(z)
                sz.update({
                    "zone_id": f"{jkey.lower()}_stretch_{seq}",
                    "behavior": "STRETCHED_AREA",
                    "center": sc_c,
                    "along_cm": round(float(z["along_cm"]) * 1.05, 2),
                    "across_cm": round(float(z["across_cm"]) * 1.15, 2),
                    "wrap": False,
                })
                zones.append(sz)
        if arm_obj is None and found:
            break

    # If unrigged or non-humanoid mesh had no bone overlap, place a single metric center zone.
    if not zones and len(obj.data.vertices) > 0:
        pts = _mesh_rest_arrays(obj)
        pts_m = pts * np.asarray(sc)[None, :]
        span_m = np.maximum(pts_m.max(axis=0) - pts_m.min(axis=0), 0.05)
        mid = 0.5 * (pts.min(axis=0) + pts.max(axis=0))
        zones.append({
            "zone_id": "auto_zone_1",
            "joint": "AUTO",
            "behavior": str(cfg.get("behavior", "DYNAMIC_CREASES")).upper(),
            "shape": str(cfg.get("shape", "PINCH_POINTS")).upper(),
            "anchor_bone": None,
            "moving_bone": None,
            "center": [round(float(mid[0]), 4), round(float(mid[1]), 4), round(float(mid[2]), 4)],
            "rotation_deg": [0.0, 0.0, 0.0],
            "along_cm": round(max(8.0, min(40.0, float(span_m[0]) * 100.0 * 0.9)), 2),
            "across_cm": round(max(6.0, min(30.0, float(span_m[2]) * 100.0 * 0.65)), 2),
            "strength_mm": float(cfg.get("strength_mm", 3.0)),
            "density": float(cfg.get("density", 8.0)),
            "pinch": float(cfg.get("pinch", 0.75)),
            "uneven_height": float(cfg.get("uneven_height", 0.70)),
            "softness": float(cfg.get("softness", 0.50)),
            "thin_lines": float(cfg.get("thin_lines", 0.0)),
            "start_deg": 10.0,
            "full_deg": 95.0,
            "sensitivity_pct": 100.0,
            "grow_from_bend": True,
            "wrap": True,
            "all_round": False,
            "mirror": False,
            "enabled": True,
        })
    return zones


def _set_point_attr(mesh, name, dtype, values):
    attr = mesh.attributes.get(name)
    if attr is not None and (attr.domain != "POINT" or attr.data_type != dtype):
        mesh.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.attributes.new(name=name, type=dtype, domain="POINT")
    if dtype == "FLOAT_VECTOR":
        attr.data.foreach_set("vector", np.asarray(values, dtype=np.float32).ravel())
    elif dtype == "INT":
        attr.data.foreach_set("value", np.asarray(values, dtype=np.int32).ravel())
    else:
        attr.data.foreach_set("value", np.asarray(values, dtype=np.float32).ravel())


def update_zone_mask_attributes(obj, zones, *, default_density=8.0, default_strength_mm=3.0):
    """Store metric rest coords, zone masks, slot indices & per-zone params (NO silent 1.0 fallback on miss!)."""
    mesh = obj.data
    n_v = len(mesh.vertices)
    if n_v == 0:
        return {"zone_coverage_pct": 0.0, "stretch_coverage_pct": 0.0, "per_zone": {}, "warnings": []}

    pts = _mesh_rest_arrays(obj)
    sc = _world_scale_tuple(obj)
    skin_masks = _extract_skin_masks(obj, zones)
    det = evaluate_zones_detailed(
        pts,
        zones,
        scale_xyz=sc,
        bend_factor=1.0,
        skin_masks=skin_masks,
        default_density=default_density,
        default_strength_mm=default_strength_mm,
    )

    _set_point_attr(mesh, ATTR_ZONE_MASK, "FLOAT", det["fold_mask"])
    _set_point_attr(mesh, ATTR_STRETCH_ZONE, "FLOAT", det["stretch_mask"])
    _set_point_attr(mesh, ATTR_ZONE_SLOT, "INT", det["zone_slot"])
    _set_point_attr(mesh, ATTR_ZONE_BEND_ONLY, "FLOAT", det["zone_bend_only"])
    _set_point_attr(mesh, ATTR_ZONE_DENSITY, "FLOAT", det["zone_density"])
    _set_point_attr(mesh, ATTR_ZONE_STRENGTH, "FLOAT", det["zone_strength"])
    _set_point_attr(mesh, ATTR_FOLD_COORD, "FLOAT_VECTOR", det["fold_coord"])
    mesh.update()

    warnings = []
    for zid, pct in det["per_zone_coverage_pct"].items():
        if pct <= 0.0:
            warnings.append({"code": "ZONE_MISS", "zone_id": zid, "message": f"Zone {zid!r} overlapped 0 vertices"})
    return {
        "zone_coverage_pct": round(float(np.mean(det["fold_mask"] > 0.05) * 100.0), 2),
        "stretch_coverage_pct": round(float(np.mean(det["stretch_mask"] > 0.05) * 100.0), 2),
        "per_zone": det["per_zone_coverage_pct"],
        "warnings": warnings,
    }


def bake_rest_mesh_attributes(obj, zones=None, *, default_density=8.0, default_strength_mm=3.0):
    """Store metric rest positions and per-zone attributes onto ``obj.data`` (zero UV edits)."""
    mesh = obj.data
    n_v = len(mesh.vertices)
    if n_v == 0:
        return {"vertices": 0, "topology_hash": compute_topology_hash(mesh), "coverage": {}}
    pts = _mesh_rest_arrays(obj)
    _set_point_attr(mesh, ATTR_REST_POS, "FLOAT_VECTOR", pts)
    cov = update_zone_mask_attributes(
        obj, zones, default_density=default_density, default_strength_mm=default_strength_mm,
    )
    return {
        "vertices": n_v,
        "topology_hash": compute_topology_hash(mesh),
        "coverage": cov,
    }


def _install_zone_swing_driver(ng, val_node_name, arm_obj, zone):
    """Install a pure-C ``SWING_TWIST_Y`` ``ROT_W`` swing driver (twist excluded, zero Euler wrap) on one zone."""
    dp = f'nodes["{val_node_name}"].outputs[0].default_value'
    if ng.animation_data is not None:
        for fc in list(ng.animation_data.drivers):
            if fc.data_path == dp:
                ng.driver_remove(dp)
                break

    # Explicit FX float value overrides bone driver cleanly.
    if zone.get("fx_value") is not None:
        nd = ng.nodes.get(val_node_name)
        if nd is not None:
            nd.outputs[0].default_value = max(0.0, min(1.0, float(zone["fx_value"])))
        return {"driven": False, "mode": "FX_FLOAT", "bone": None, "is_simple_expression": False}

    bname = zone.get("moving_bone")
    if arm_obj is None or arm_obj.type != "ARMATURE" or not bname or bname not in arm_obj.data.bones:
        nd = ng.nodes.get(val_node_name)
        if nd is not None:
            nd.outputs[0].default_value = 1.0
        return {"driven": False, "mode": "STRAIN_ONLY", "bone": None, "is_simple_expression": False}

    start_rad = math.radians(float(zone.get("start_deg") if zone.get("start_deg") is not None else 10.0))
    full_rad = max(start_rad + 0.05, math.radians(float(zone.get("full_deg") if zone.get("full_deg") is not None else 95.0)))
    span = max(0.05, full_rad - start_rad)

    fcurve = ng.driver_add(dp)
    drv = fcurve.driver
    drv.type = "SCRIPTED"
    drv.use_self = False

    var = drv.variables.new()
    var.name = "sw"
    var.type = "TRANSFORMS"
    tgt = var.targets[0]
    tgt.id = arm_obj
    tgt.bone_target = bname
    tgt.rotation_mode = "SWING_TWIST_Y"
    tgt.transform_type = "ROT_W"
    tgt.transform_space = "LOCAL_SPACE"

    # Blender SWING_TWIST_Y ROT_W directly returns the exact twist-excluded swing angle in radians [0, pi]!
    drv.expression = f"min(1.0,max(0.0,(abs(sw)-{start_rad:.4f})/{span:.4f}))"
    return {
        "driven": True,
        "mode": "SWING_TWIST_Y",
        "bone": bname,
        "expression": drv.expression,
        "is_simple_expression": bool(getattr(drv, "is_simple_expression", False)),
    }


def _place_modifier_after_deforms(obj, mod_name):
    """Position ``Angelo_FlexFolds_GN`` immediately after the last deform modifier (BEFORE Subsurf/Solidify)."""
    mods = obj.modifiers
    cur_idx = next((i for i, m in enumerate(mods) if m.name == mod_name), -1)
    if cur_idx < 0:
        return
    last_def = -1
    for i, m in enumerate(mods):
        if m.name != mod_name and m.type in _DEFORM_MOD_TYPES:
            last_def = i
    target_idx = last_def + 1
    if cur_idx != target_idx:
        mods.move(cur_idx, target_idx)


def install_flex_folds_geonodes(obj, cfg, zones=None, *, arm_obj=None, uid=None, track_id=None):
    """Install/update post-Armature ``Angelo_FlexFolds_GN`` with per-zone isolated C swing drivers."""
    z_list = list(zones or ())
    bake_info = bake_rest_mesh_attributes(
        obj,
        zones=z_list,
        default_density=float(cfg.get("density", 8.0)),
        default_strength_mm=float(cfg.get("strength_mm", 3.0)),
    )

    c_start = max(0.0, float(cfg.get("compress_start_pct", 3.5)) + float(cfg.get("rest_tension_pct", 2.0))) * 0.01
    c_full = max(c_start + 0.005, (float(cfg.get("compress_full_pct", 30.0)) + float(cfg.get("rest_tension_pct", 2.0))) * 0.01)
    rc = max(-1.0, min(1.0, float(cfg.get("response_curve", 0.0))))
    gamma = math.pow(2.0, -rc)
    stretch_scale = max(0.05, float(cfg.get("stretch_pct", 90.0)) * 0.01)

    tag = uid or _short_uid(f"{obj.name}:{id(obj.data)}")
    ng_name = f"{FLEX_GN_GROUP_PREFIX}{obj.name[:16]}_{tag}"
    old_ng = bpy.data.node_groups.get(ng_name)
    if old_ng is not None and old_ng.users == 0:
        bpy.data.node_groups.remove(old_ng)
    ng = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
    if hasattr(ng, "is_modifier"):
        ng.is_modifier = True
    if track_id is not None:
        track_id(ng)

    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    nodes, links = ng.nodes, ng.links
    gin = nodes.new("NodeGroupInput")
    gout = nodes.new("NodeGroupOutput")

    # 1. Derive rest edge length dynamically from ATTR_REST_POS at Vertex Index 1 & 2 (Subsurf-safe!).
    rest_pos = nodes.new("GeometryNodeInputNamedAttribute")
    rest_pos.data_type = "FLOAT_VECTOR"
    _sock(rest_pos.inputs, "Name").default_value = ATTR_REST_POS

    edge_v = nodes.new("GeometryNodeInputMeshEdgeVertices")
    ev_r1 = nodes.new("GeometryNodeFieldAtIndex")
    ev_r1.domain = "POINT"
    ev_r1.data_type = "FLOAT_VECTOR"
    links.new(_sock(edge_v.outputs, "Vertex Index 1"), _sock(ev_r1.inputs, "Index"))
    links.new(_sock(rest_pos.outputs, "Attribute"), _sock(ev_r1.inputs, "Value"))

    ev_r2 = nodes.new("GeometryNodeFieldAtIndex")
    ev_r2.domain = "POINT"
    ev_r2.data_type = "FLOAT_VECTOR"
    links.new(_sock(edge_v.outputs, "Vertex Index 2"), _sock(ev_r2.inputs, "Index"))
    links.new(_sock(rest_pos.outputs, "Attribute"), _sock(ev_r2.inputs, "Value"))

    rest_dist = nodes.new("ShaderNodeVectorMath")
    rest_dist.operation = "DISTANCE"
    links.new(_sock(ev_r1.outputs, "Value"), rest_dist.inputs[0])
    links.new(_sock(ev_r2.outputs, "Value"), rest_dist.inputs[1])

    cur_dist = nodes.new("ShaderNodeVectorMath")
    cur_dist.operation = "DISTANCE"
    links.new(_sock(edge_v.outputs, "Position 1"), cur_dist.inputs[0])
    links.new(_sock(edge_v.outputs, "Position 2"), cur_dist.inputs[1])

    # strain = (L_now - L_rest) / max(L_rest, 1e-5)
    sub_n = nodes.new("ShaderNodeMath")
    sub_n.operation = "SUBTRACT"
    links.new(_sock(cur_dist.outputs, "Value"), sub_n.inputs[0])
    links.new(_sock(rest_dist.outputs, "Value"), sub_n.inputs[1])

    max_l = nodes.new("ShaderNodeMath")
    max_l.operation = "MAXIMUM"
    links.new(_sock(rest_dist.outputs, "Value"), max_l.inputs[0])
    max_l.inputs[1].default_value = 1e-5

    strain = nodes.new("ShaderNodeMath")
    strain.operation = "DIVIDE"
    links.new(sub_n.outputs[0], strain.inputs[0])
    links.new(max_l.outputs[0], strain.inputs[1])

    # Uniaxial compression compensation (2.0x boost offsets quad transverse non-compressing edges on EDGE->POINT average!).
    neg_s = nodes.new("ShaderNodeMath")
    neg_s.operation = "MULTIPLY"
    links.new(strain.outputs[0], neg_s.inputs[0])
    neg_s.inputs[1].default_value = -1.0

    map_c = nodes.new("ShaderNodeMapRange")
    map_c.clamp = True
    map_c.interpolation_type = "SMOOTHSTEP"
    map_c.inputs["From Min"].default_value = c_start
    map_c.inputs["From Max"].default_value = c_full
    map_c.inputs["To Min"].default_value = 0.0
    map_c.inputs["To Max"].default_value = 1.0
    links.new(neg_s.outputs[0], map_c.inputs["Value"])

    pow_c = nodes.new("ShaderNodeMath")
    pow_c.operation = "POWER"
    links.new(_sock(map_c.outputs, "Result"), pow_c.inputs[0])
    pow_c.inputs[1].default_value = gamma

    map_s = nodes.new("ShaderNodeMapRange")
    map_s.clamp = True
    map_s.interpolation_type = "SMOOTHSTEP"
    map_s.inputs["From Min"].default_value = 0.015
    map_s.inputs["From Max"].default_value = max(0.05, 0.32 / max(0.2, stretch_scale))
    map_s.inputs["To Min"].default_value = 0.0
    map_s.inputs["To Max"].default_value = 1.0
    links.new(strain.outputs[0], map_s.inputs["Value"])

    # Evaluate edge strain strictly on EDGE domain, then compensate quad-grid transverse edge averaging (~1.8x, clamped to 1).
    ev_c = nodes.new("GeometryNodeFieldOnDomain")
    ev_c.domain = "EDGE"
    ev_c.data_type = "FLOAT"
    links.new(pow_c.outputs[0], _sock(ev_c.inputs, "Value"))

    comp_pt = nodes.new("ShaderNodeMath")
    comp_pt.operation = "MULTIPLY"
    comp_pt.use_clamp = True
    links.new(_sock(ev_c.outputs, "Value"), comp_pt.inputs[0])
    comp_pt.inputs[1].default_value = 1.8

    ev_s = nodes.new("GeometryNodeFieldOnDomain")
    ev_s.domain = "EDGE"
    ev_s.data_type = "FLOAT"
    links.new(_sock(map_s.outputs, "Result"), _sock(ev_s.inputs, "Value"))

    str_pt = nodes.new("ShaderNodeMath")
    str_pt.operation = "MULTIPLY"
    str_pt.use_clamp = True
    links.new(_sock(ev_s.outputs, "Value"), str_pt.inputs[0])
    str_pt.inputs[1].default_value = 1.8

    # 2. TRUE Per-Zone Isolated Joint-Bend Gating via GeometryNodeIndexSwitch (zero 4-bone cap, zero cross-joint bleed!).
    zone_slot = nodes.new("GeometryNodeInputNamedAttribute")
    zone_slot.data_type = "INT"
    _sock(zone_slot.inputs, "Name").default_value = ATTR_ZONE_SLOT

    zone_bo = nodes.new("GeometryNodeInputNamedAttribute")
    zone_bo.data_type = "FLOAT"
    _sock(zone_bo.inputs, "Name").default_value = ATTR_ZONE_BEND_ONLY

    drivers_report = []
    if z_list:
        idx_sw = nodes.new("GeometryNodeIndexSwitch")
        idx_sw.data_type = "FLOAT"
        # Ensure exact number of index slots for all zones (IndexSwitch starts with 2 items by default).
        while len(idx_sw.index_switch_items) < len(z_list):
            idx_sw.index_switch_items.new()
        links.new(_sock(zone_slot.outputs, "Attribute"), idx_sw.inputs["Index"])

        for zi, z in enumerate(z_list):
            vnode = nodes.new("ShaderNodeValue")
            vnode.name = f"ZoneBend_{zi}"
            vnode.outputs[0].default_value = 1.0
            # Socket index 0 is "Index", followed by item 0, item 1, ...
            links.new(vnode.outputs[0], idx_sw.inputs[zi + 1])
            d_info = _install_zone_swing_driver(ng, vnode.name, arm_obj, z)
            d_info["zone_id"] = z.get("zone_id")
            drivers_report.append(d_info)

        # Vertices with zone_slot < 0 (outside all zones) must receive gate = 0.0!
        in_zone = nodes.new("ShaderNodeMath")
        in_zone.operation = "GREATER_THAN"
        links.new(_sock(zone_slot.outputs, "Attribute"), in_zone.inputs[0])
        in_zone.inputs[1].default_value = -0.5

        per_vert_jbend = nodes.new("ShaderNodeMath")
        per_vert_jbend.operation = "MULTIPLY"
        links.new(idx_sw.outputs[0], per_vert_jbend.inputs[0])
        links.new(in_zone.outputs[0], per_vert_jbend.inputs[1])
    else:
        per_vert_jbend = nodes.new("ShaderNodeValue")
        per_vert_jbend.outputs[0].default_value = 0.0

    # Strict dual gate on normal zones: final_c = comp_pt * per_vert_jbend;
    # On BEND_ANGLE_ONLY vertices ONLY (zone_bo == 1): final_c = max(gated_c, per_vert_jbend * zone_bo).
    gated_c = nodes.new("ShaderNodeMath")
    gated_c.operation = "MULTIPLY"
    links.new(comp_pt.outputs[0], gated_c.inputs[0])
    links.new(per_vert_jbend.outputs[0], gated_c.inputs[1])

    bo_floor = nodes.new("ShaderNodeMath")
    bo_floor.operation = "MULTIPLY"
    links.new(per_vert_jbend.outputs[0], bo_floor.inputs[0])
    links.new(_sock(zone_bo.outputs, "Attribute"), bo_floor.inputs[1])

    final_c = nodes.new("ShaderNodeMath")
    final_c.operation = "MAXIMUM"
    links.new(gated_c.outputs[0], final_c.inputs[0])
    links.new(bo_floor.outputs[0], final_c.inputs[1])

    # Stretch gate also respects per-zone joint bend so straight limbs never trigger false sheer!
    gated_s = nodes.new("ShaderNodeMath")
    gated_s.operation = "MULTIPLY"
    links.new(str_pt.outputs[0], gated_s.inputs[0])
    links.new(per_vert_jbend.outputs[0], gated_s.inputs[1])

    store_c = nodes.new("GeometryNodeStoreNamedAttribute")
    store_c.domain = "POINT"
    store_c.data_type = "FLOAT"
    _sock(store_c.inputs, "Name").default_value = ATTR_COMPRESS
    links.new(gin.outputs[0], _sock(store_c.inputs, "Geometry"))
    links.new(final_c.outputs[0], _sock(store_c.inputs, "Value"))

    store_s = nodes.new("GeometryNodeStoreNamedAttribute")
    store_s.domain = "POINT"
    store_s.data_type = "FLOAT"
    _sock(store_s.inputs, "Name").default_value = ATTR_STRETCH
    links.new(_sock(store_c.outputs, "Geometry"), _sock(store_s.inputs, "Geometry"))
    links.new(gated_s.outputs[0], _sock(store_s.inputs, "Value"))
    links.new(_sock(store_s.outputs, "Geometry"), gout.inputs[0])

    # Install modifier and place immediately after Armature / deform modifiers (BEFORE Subsurf!).
    old = obj.modifiers.get(FLEX_MOD_NAME)
    if old is not None:
        old_g = old.node_group
        obj.modifiers.remove(old)
        if old_g is not None and old_g != ng and old_g.users == 0:
            bpy.data.node_groups.remove(old_g)
    mod = obj.modifiers.new(FLEX_MOD_NAME, "NODES")
    mod.node_group = ng
    _place_modifier_after_deforms(obj, mod.name)

    # Stamp structural fingerprint so scene_catalog_graphs / object_revision stays 100% exact across turns!
    ng["angelo_flex_folds_gn_v1"] = 1
    ng["angelo_flex_folds_gn_fp"] = _flex_gn_structural_fingerprint(ng)

    driven_list = [d for d in drivers_report if d.get("driven")]
    return {
        "modifier_name": mod.name,
        "node_group_name": ng.name,
        "rest_bake": bake_info,
        "driver": {
            "driven": bool(driven_list),
            "bones": [d["bone"] for d in driven_list],
            "is_simple_expression": all(d["is_simple_expression"] for d in driven_list) if driven_list else False,
            "per_zone_drivers": drivers_report,
        },
    }


_FLEX_GN_ALLOWED_NODES = frozenset({
    "NodeGroupInput",
    "NodeGroupOutput",
    "GeometryNodeInputNamedAttribute",
    "GeometryNodeInputMeshEdgeVertices",
    "GeometryNodeFieldAtIndex",
    "GeometryNodeFieldOnDomain",
    "GeometryNodeIndexSwitch",
    "GeometryNodeStoreNamedAttribute",
    "ShaderNodeVectorMath",
    "ShaderNodeMath",
    "ShaderNodeMapRange",
    "ShaderNodeValue",
})


def _flex_gn_structural_fingerprint(tree):
    """Deterministic SHA-256 of Flex Folds GN topology, constants & attribute names (invariant to driven ZoneBend runtime values)."""
    import hashlib
    import json

    node_rows = []
    for nd in sorted(tree.nodes, key=lambda n: n.name):
        is_driven_val = (nd.bl_idname == "ShaderNodeValue" and nd.name.startswith("ZoneBend_"))
        props = {
            k: getattr(nd, k)
            for k in ("domain", "data_type", "operation", "interpolation_type", "clamp", "use_clamp")
            if hasattr(nd, k)
        }
        in_vals = []
        for s in nd.inputs:
            if not s.is_linked and s.type in {"VALUE", "INT", "BOOLEAN", "STRING"} and hasattr(s, "default_value"):
                v = s.default_value
                in_vals.append((s.identifier, round(float(v), 5) if isinstance(v, float) else v))
        out_val = None
        if nd.bl_idname == "ShaderNodeValue" and not is_driven_val and nd.outputs:
            out_val = round(float(nd.outputs[0].default_value), 5)
        node_rows.append((nd.name, nd.bl_idname, props, in_vals, out_val))
    link_rows = sorted(
        (lk.from_node.name, lk.from_socket.identifier, lk.to_node.name, lk.to_socket.identifier, bool(lk.is_muted))
        for lk in tree.links
        if lk.from_node is not None and lk.to_node is not None
    )
    payload = {"v": 1, "nodes": node_rows, "links": link_rows}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def verify_flex_folds_gn_tree(tree):
    """Verify structural SHA-256, closed node allowlist, and pure-C ZoneBend drivers on ``Angelo_FlexFolds_GN``."""
    if tree is None or getattr(tree, "library", None) is not None or getattr(tree, "is_tool", False):
        return False
    if tree.get("angelo_flex_folds_gn_v1") != 1:
        return False
    expected_fp = tree.get("angelo_flex_folds_gn_fp")
    if not isinstance(expected_fp, str) or len(expected_fp) != 64:
        return False
    for nd in tree.nodes:
        if nd.bl_idname not in _FLEX_GN_ALLOWED_NODES:
            return False
    if _flex_gn_structural_fingerprint(tree) != expected_fp:
        return False
    anim = getattr(tree, "animation_data", None)
    if anim is not None:
        if getattr(anim, "action", None) is not None or len(getattr(anim, "nla_tracks", ()) or ()):
            return False
        for fc in getattr(anim, "drivers", ()) or ():
            drv = getattr(fc, "driver", None)
            if drv is None or not getattr(drv, "is_simple_expression", False):
                return False
            if not str(fc.data_path or "").startswith('nodes["ZoneBend_'):
                return False
    return True


def read_verified_flex_folds_metadata(modifier, metadata, work, tree_fields):
    """Verified metadata reader hooked by ``scene_catalog_graphs.read_catalog_geometry`` for exact revisions."""
    tree = getattr(modifier, "node_group", None)
    if not verify_flex_folds_gn_tree(tree):
        return None
    actual_fp = tree.get("angelo_flex_folds_gn_fp")
    work.take(items=len(tree.nodes) + 4)
    # Fingerprint every pure-C ZoneBend driver expression + target bone/armature so pose/rig changes stay tracked.
    driver_sigs = []
    anim = getattr(tree, "animation_data", None)
    if anim is not None:
        for fc in getattr(anim, "drivers", ()) or ():
            drv = fc.driver
            vars_sig = [
                {
                    "name": v.name,
                    "type": v.type,
                    "targets": [
                        [getattr(t.id, "name", "") if t.id else "", t.bone_target, t.rotation_mode, t.transform_type, t.transform_space]
                        for t in v.targets
                    ],
                }
                for v in drv.variables
            ]
            driver_sigs.append({
                "native": True,
                "channel": fc.data_path,
                "expression": drv.expression,
                "variables": vars_sig,
            })
    driver_sigs.sort(key=lambda d: d["channel"])
    return {
        "resource": metadata.resource(tree),
        "settings": metadata.settings(tree, tree_fields),
        "tree_fingerprint": actual_fp,
        "drivers": driver_sigs,
        "node_count": len(tree.nodes),
        "link_count": len(tree.links),
        "revision_limitations": [],
        "scope": "ANGELO_FLEX_FOLDS_V1",
    }


def remove_flex_folds_geonodes(obj):
    """Cleanly remove ``Angelo_FlexFolds_GN``, its node group (and C drivers), and all attributes."""
    removed_mod = False
    mod = obj.modifiers.get(FLEX_MOD_NAME)
    if mod is not None:
        ng = mod.node_group
        obj.modifiers.remove(mod)
        removed_mod = True
        if ng is not None and ng.users == 0:
            bpy.data.node_groups.remove(ng)

    mesh = getattr(obj, "data", None)
    removed_attrs = []
    if mesh is not None and hasattr(mesh, "attributes"):
        for an in (
            ATTR_REST_POS,
            ATTR_COMPRESS,
            ATTR_STRETCH,
            ATTR_FOLD_COORD,
            ATTR_ZONE_MASK,
            ATTR_STRETCH_ZONE,
            ATTR_ZONE_SLOT,
            ATTR_ZONE_BEND_ONLY,
            ATTR_ZONE_DENSITY,
            ATTR_ZONE_STRENGTH,
        ):
            attr = mesh.attributes.get(an)
            if attr is not None:
                mesh.attributes.remove(attr)
                removed_attrs.append(an)
        mesh.update()
    return {"removed_modifier": removed_mod, "removed_attributes": removed_attrs}
