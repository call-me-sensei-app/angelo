# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runtime mesh-calibrated collision resolution, AAOS ROM clamping & live Blender LIMIT_ROTATION constraints.

Cross-platform (macOS/Windows/Linux), pure Python + NumPy + Blender ``mathutils``/``BVHTree`` — zero external deps.
"""

from __future__ import annotations

import math
from typing import Any

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from ... import rig_pose_write
from .pose_bank_math import (
    CANONICAL_HIP_HEIGHT_M,
    CANONICAL_REST_DIRS,
    _CAPSULES,
    _LEAF_TIPS,
    _seg_seg_dist,
)

CONSTRAINT_NAME = "Angelo_PoseROM"
ROM_BONES_PROP = "angelo_pose_rom_bones"

# Roles whose vertices represent movable upper limbs (excluded when building core torso/pelvis/head blockers)
_ARM_ROLES = frozenset({
    "LeftUpperArm", "LeftLowerArm", "LeftHand",
    "RightUpperArm", "RightLowerArm", "RightHand",
})
_ARM_NAME_TOKENS = (
    "arm", "hand", "wrist", "elbow", "finger", "thumb", "index", "middle", "ring", "pinky", "palm", "metacarpal",
)
_CORE_BLOCKER_TAGS = frozenset({"pelvis", "torso", "head", "thigh_l", "thigh_r", "shin_l", "shin_r"})
_BODY_SURFACE_TAGS = frozenset({"pelvis", "torso", "head"})
_MESH_CORE_TOPOLOGY_CACHE: dict[tuple, tuple[np.ndarray, list[tuple[int, ...]]]] = {}

# Role -> canonical parent role for rig-agnostic relative ROM measurement
_ROM_PARENT_ROLE = {
    "Spine": "Hips",
    "Chest": "Spine",
    "UpperChest": "Chest",
    "Neck": "UpperChest",
    "Head": "Neck",
    "LeftShoulder": "UpperChest",
    "RightShoulder": "UpperChest",
    "LeftUpperArm": "LeftShoulder",
    "RightUpperArm": "RightShoulder",
    "LeftLowerArm": "LeftUpperArm",
    "RightLowerArm": "RightUpperArm",
    "LeftHand": "LeftLowerArm",
    "RightHand": "RightLowerArm",
    "LeftUpperLeg": "Hips",
    "RightUpperLeg": "Hips",
    "LeftLowerLeg": "LeftUpperLeg",
    "RightLowerLeg": "RightUpperLeg",
    "LeftFoot": "LeftLowerLeg",
    "RightFoot": "RightLowerLeg",
}

# Anatomical local Euler limits in canonical space (deg): (x_min, x_max, y_min, y_max, z_min, z_max)
# Canonical convention: +X = character left (hinge pitch), +Y = back (roll), +Z = up (yaw/twist).
# Installed on hinge & bounded-range joints (excludes high-mobility UpperArm/UpperLeg to avoid Euler gimbal lock).
_CONSTRAINT_ROM_DEG: dict[str, tuple[float, float, float, float, float, float]] = {
    "LeftLowerArm": (-156.0, 8.0, -18.0, 18.0, -98.0, 98.0),
    "RightLowerArm": (-156.0, 8.0, -18.0, 18.0, -98.0, 98.0),
    "LeftLowerLeg": (-6.0, 152.0, -14.0, 14.0, -28.0, 28.0),
    "RightLowerLeg": (-6.0, 152.0, -14.0, 14.0, -28.0, 28.0),
    "Neck": (-48.0, 48.0, -36.0, 36.0, -65.0, 65.0),
    "Head": (-58.0, 58.0, -42.0, 42.0, -78.0, 78.0),
    "Spine": (-42.0, 52.0, -32.0, 32.0, -48.0, 48.0),
    "Chest": (-58.0, 72.0, -42.0, 42.0, -68.0, 68.0),
    "UpperChest": (-42.0, 52.0, -32.0, 32.0, -48.0, 48.0),
    "LeftHand": (-48.0, 48.0, -82.0, 82.0, -38.0, 38.0),
    "RightHand": (-48.0, 48.0, -82.0, 82.0, -38.0, 38.0),
    "LeftFoot": (-78.0, 86.0, -46.0, 46.0, -42.0, 42.0),
    "RightFoot": (-78.0, 86.0, -46.0, 46.0, -42.0, 42.0),
}


def _clamp(v: float, lo: float, hi: float) -> float:
    return float(max(lo, min(hi, float(v))))


def _bound_meshes(scene, arm_obj) -> list:
    out = []
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        is_bound = obj.parent == arm_obj
        if not is_bound:
            for mod in obj.modifiers:
                if mod.type == "ARMATURE" and mod.object == arm_obj:
                    is_bound = True
                    break
        if is_bound:
            out.append(obj)
    return out


def _rest_align_map(arm_obj, roles: dict[str, str], r_face: Matrix) -> dict[str, Matrix]:
    from .pose_bank_apply import GROUND_ROLES, _rest_turn

    mw_rot = arm_obj.matrix_world.to_3x3().normalized()
    out: dict[str, Matrix] = {}
    for rname, bname in roles.items():
        rb = arm_obj.data.bones.get(bname)
        if rb is None:
            continue
        t_dir = mw_rot @ (rb.tail_local - rb.head_local)
        s_dir = r_face @ Vector(CANONICAL_REST_DIRS[rname].tolist())
        out[rname] = _rest_turn(t_dir, s_dir, rname in GROUND_ROLES)
    for side in ("Left", "Right"):
        if f"{side}LowerArm" in out and f"{side}Hand" in roles:
            out[f"{side}Hand"] = out[f"{side}LowerArm"].copy()
    return out


def _role_world_segment(arm_obj, roles: dict[str, str], r0: str, r1: str | None, hip_scale: float):
    mw = arm_obj.matrix_world
    b0 = roles.get(r0)
    if not b0 or b0 not in arm_obj.pose.bones:
        return None
    pb0 = arm_obj.pose.bones[b0]
    p0 = np.array((mw @ pb0.head)[:], dtype=np.float64)
    if r1 is not None:
        b1 = roles.get(r1)
        if b1 and b1 in arm_obj.pose.bones:
            p1 = np.array((mw @ arm_obj.pose.bones[b1].head)[:], dtype=np.float64)
            return p0, p1
    p1 = np.array((mw @ pb0.tail)[:], dtype=np.float64)
    if float(np.linalg.norm(p1 - p0)) < 1e-4 and r0 in _LEAF_TIPS:
        p1 = p0 + np.asarray(_LEAF_TIPS[r0], dtype=np.float64) * hip_scale
    return p0, p1


def _pt_seg_dist_vec(pts: np.ndarray, a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized point-to-segment perpendicular distances and projection t in [0, 1]."""
    ab = b - a
    ab2 = float(np.dot(ab, ab))
    if ab2 < 1e-10:
        d = np.linalg.norm(pts - a[None, :], axis=1)
        return d, np.zeros(len(pts), dtype=np.float64)
    t = np.clip(((pts - a[None, :]) @ ab) / ab2, 0.0, 1.0)
    proj = a[None, :] + t[:, None] * ab[None, :]
    return np.linalg.norm(pts - proj, axis=1), t


def _refresh_live_segments(arm_obj, roles: dict[str, str], meas: dict[str, Any], tags: tuple[str, ...]) -> None:
    """Fast O(1) update of movable limb capsule endpoints without rebuilding deformed mesh BVHTree."""
    hip_scale = float(meas["hip_scale"])
    caps = meas["capsules"]
    base_caps = meas["base_capsules"]
    tag_set = set(tags)
    for tag, r0, r1, base_rad in _CAPSULES:
        if tag not in tag_set:
            continue
        seg = _role_world_segment(arm_obj, roles, r0, r1, hip_scale)
        if seg is not None:
            rad = caps[tag][2] if tag in caps else float(base_rad) * hip_scale
            caps[tag] = (seg[0], seg[1], float(rad))
            base_caps[tag] = (seg[0], seg[1], float(base_rad) * hip_scale)


def measure_character_capsules(
    scene,
    arm_obj,
    roles: dict[str, str],
    *,
    view_layer=None,
    build_bvh: bool = True,
) -> dict[str, Any]:
    """Measure live world capsules calibrated to the target character's actual deformed mesh + core BVHTree."""
    from .pose_bank_apply import _measure_target_hip_height

    if view_layer is not None:
        view_layer.update()
    hip_scale = max(0.35, _measure_target_hip_height(arm_obj, roles) / CANONICAL_HIP_HEIGHT_M)

    raw_segs: dict[str, tuple[np.ndarray, np.ndarray, float]] = {}
    for tag, r0, r1, base_rad in _CAPSULES:
        seg = _role_world_segment(arm_obj, roles, r0, r1, hip_scale)
        if seg is not None:
            raw_segs[tag] = (seg[0], seg[1], float(base_rad) * hip_scale)

    # Fallback torso if UpperChest isn't mapped
    if "torso" not in raw_segs and "Spine" in roles and ("Chest" in roles or "Neck" in roles):
        end_r = "Neck" if "Neck" in roles else "Chest"
        seg = _role_world_segment(arm_obj, roles, "Spine", end_r, hip_scale)
        if seg is not None:
            raw_segs["torso"] = (seg[0], seg[1], 0.118 * hip_scale)

    arm_bone_names = frozenset(roles[r] for r in _ARM_ROLES if r in roles)
    meshes = _bound_meshes(scene, arm_obj)
    deps = bpy.context.evaluated_depsgraph_get() if meshes else None

    core_verts_list: list[np.ndarray] = []
    bvh_verts: list[tuple[float, float, float]] = []
    bvh_polys: list[tuple[int, ...]] = []
    torso_z_floor = None
    if "pelvis" in raw_segs:
        torso_z_floor = float(min(raw_segs["pelvis"][0][2], raw_segs["pelvis"][1][2])) - 0.14 * hip_scale

    for obj in meshes:
        eo = obj.evaluated_get(deps)
        me = eo.to_mesh()
        try:
            n_v = len(me.vertices)
            if n_v == 0:
                continue
            n_p = len(me.polygons)
            cache_key = (id(obj.data), obj.data.name, n_v, n_p, len(obj.vertex_groups), arm_bone_names)
            cached = _MESH_CORE_TOPOLOGY_CACHE.get(cache_key)
            if cached is None:
                arm_vg_idx: set[int] = set()
                for vg in obj.vertex_groups:
                    low = vg.name.lower()
                    if vg.name in arm_bone_names or any(tok in low for tok in _ARM_NAME_TOKENS):
                        arm_vg_idx.add(vg.index)
                is_core = np.ones(n_v, dtype=bool)
                if arm_vg_idx:
                    for i, v in enumerate(me.vertices):
                        arm_w = sum(g.weight for g in v.groups if g.group in arm_vg_idx)
                        if arm_w >= 0.35:
                            is_core[i] = False
                core_poly_list: list[tuple[int, ...]] = []
                for poly in me.polygons:
                    vids = tuple(poly.vertices)
                    if len(vids) >= 3 and all(is_core[idx] for idx in vids):
                        core_poly_list.append(vids)
                if len(_MESH_CORE_TOPOLOGY_CACHE) > 64:
                    _MESH_CORE_TOPOLOGY_CACHE.clear()
                _MESH_CORE_TOPOLOGY_CACHE[cache_key] = (is_core, core_poly_list)
            else:
                is_core, core_poly_list = cached

            # Vectorized world vertex extraction via foreach_get (40x faster than Python loop)
            flat = np.empty(n_v * 3, dtype=np.float32)
            me.vertices.foreach_get("co", flat)
            local_pts = flat.reshape(n_v, 3).astype(np.float64)
            mw_np = np.array(eo.matrix_world, dtype=np.float64)
            coords = local_pts @ mw_np[:3, :3].T + mw_np[:3, 3]

            core_pts = coords[is_core]
            if len(core_pts) > 0:
                core_verts_list.append(core_pts)

            if build_bvh and core_poly_list:
                base_off = len(bvh_verts)
                bvh_verts.extend(coords.tolist())
                zs = coords[:, 2]
                if torso_z_floor is not None:
                    z_ok = zs >= torso_z_floor
                    for vids in core_poly_list:
                        if any(z_ok[idx] for idx in vids):
                            bvh_polys.append(tuple(base_off + idx for idx in vids))
                else:
                    for vids in core_poly_list:
                        bvh_polys.append(tuple(base_off + idx for idx in vids))
        finally:
            eo.to_mesh_clear()

    calibrated: dict[str, tuple[np.ndarray, np.ndarray, float]] = {}
    base_capsules: dict[str, tuple[np.ndarray, np.ndarray, float]] = dict(raw_segs)
    all_core = np.vstack(core_verts_list) if core_verts_list else None
    # Assign each core vertex to its nearest core segment so seated thighs never inflate pelvis!
    core_tags = [t for t in _CORE_BLOCKER_TAGS if t in raw_segs]
    seg_dists: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    owner_idx: np.ndarray | None = None
    if all_core is not None and len(all_core) >= 24 and core_tags:
        d_stack = np.empty((len(core_tags), len(all_core)), dtype=np.float64)
        for ci, ctag in enumerate(core_tags):
            p0, p1, _br = raw_segs[ctag]
            ds, ts = _pt_seg_dist_vec(all_core, p0, p1)
            seg_dists[ctag] = (ds, ts)
            d_stack[ci] = ds
        owner_idx = np.argmin(d_stack, axis=0)
    tag_to_ci = {ctag: ci for ci, ctag in enumerate(core_tags)}

    for tag, (p0, p1, base_r) in raw_segs.items():
        rad = base_r
        if owner_idx is not None and tag in seg_dists:
            dists, ts = seg_dists[tag]
            ci = tag_to_ci[tag]
            band = (owner_idx == ci) & (ts >= 0.08) & (ts <= 0.92) & (dists <= base_r * 3.0)
            if int(np.count_nonzero(band)) >= 12:
                d_band = dists[band]
                # 92nd percentile captures chest/armor/curvy thickness while ignoring single-vertex spikes
                meas = float(np.percentile(d_band, 92))
                rad = max(base_r, min(base_r * 2.6, meas))
        calibrated[tag] = (p0, p1, float(rad))

    core_bvh = BVHTree.FromPolygons(bvh_verts, bvh_polys) if (build_bvh and bvh_polys) else None
    return {
        "capsules": calibrated,
        "base_capsules": base_capsules,
        "core_bvh": core_bvh,
        "hip_scale": hip_scale,
        "has_mesh": len(meshes) > 0,
    }


def _bvh_point_is_inside(bvh: BVHTree, pv: Vector, to_loc: Vector) -> bool:
    """Rotation-invariant 6-ray back-face test: immune to open armhole / waist / neck boundary normals."""
    d0 = to_loc.normalized() if to_loc.length > 1e-6 else Vector((0.0, 1.0, 0.0))
    ref = Vector((1.0, 0.0, 0.0)) if abs(float(d0.x)) < 0.85 else Vector((0.0, 1.0, 0.0))
    d1 = d0.cross(ref).normalized()
    d2 = d0.cross(d1).normalized()
    back_hits = 0
    for rdir in (d0, -d0, d1, -d1, d2, -d2):
        h_loc, h_nrm, _h_idx, _h_dist = bvh.ray_cast(pv, rdir, 0.55)
        if h_loc is not None and h_nrm is not None and h_nrm.length > 1e-6:
            if float(h_nrm.normalized().dot(rdir)) > 0.05:
                back_hits += 1
    return back_hits >= 3


def _check_bvh_penetration(bvh: BVHTree | None, pt: np.ndarray, limb_rad: float, margin: float) -> tuple[float, np.ndarray]:
    """Return ``(penetration_m, outward_normal)`` against the target character's deformed core surface."""
    if bvh is None:
        return 0.0, np.zeros(3, dtype=np.float64)
    pv = Vector(pt.tolist())
    loc, nrm, _idx, dist = bvh.find_nearest(pv)
    if loc is None or nrm is None:
        return 0.0, np.zeros(3, dtype=np.float64)
    n_arr = np.array((nrm.x, nrm.y, nrm.z), dtype=np.float64)
    n_len = float(np.linalg.norm(n_arr))
    if n_len < 1e-6:
        return 0.0, np.zeros(3, dtype=np.float64)
    n_arr /= n_len
    delta = pt - np.array((loc.x, loc.y, loc.z), dtype=np.float64)
    signed = float(np.dot(delta, n_arr))
    if signed < 0.0:
        if _bvh_point_is_inside(bvh, pv, loc - pv):
            # Point is genuinely INSIDE the deformed character surface!
            pen = abs(signed) + limb_rad + margin
            return max(0.0, float(pen)), n_arr
        # Outside near an open armhole/waist rim edge: push only if actually closer than limb_rad + margin
        if dist < limb_rad + margin:
            out = delta / max(float(np.linalg.norm(delta)), 1e-6)
            return float(limb_rad + margin - dist), out
        return 0.0, n_arr
    # Outside surface but closer than limb_rad + margin
    if dist < limb_rad + margin:
        return float(limb_rad + margin - dist), n_arr
    return 0.0, n_arr


def _closest_pts_seg_seg(a0: np.ndarray, a1: np.ndarray, b0: np.ndarray, b1: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    """Return ``(distance, closest_on_a, closest_on_b)`` between two 3D segments."""
    u = a1 - a0
    v = b1 - b0
    w = a0 - b0
    a = float(np.dot(u, u))
    b = float(np.dot(u, v))
    c = float(np.dot(v, v))
    d = float(np.dot(u, w))
    e = float(np.dot(v, w))
    denom = a * c - b * b
    if denom < 1e-12:
        sc = 0.0
        tc = (e / c) if c > 1e-12 else 0.0
    else:
        sc = _clamp((b * e - c * d) / denom, 0.0, 1.0)
        tc = _clamp((a * e - b * d) / denom, 0.0, 1.0)
    if tc <= 0.0:
        tc = 0.0
        sc = _clamp(-d / a, 0.0, 1.0) if a > 1e-12 else 0.0
    elif tc >= 1.0:
        tc = 1.0
        sc = _clamp((b - d) / a, 0.0, 1.0) if a > 1e-12 else 0.0
    if sc <= 0.0:
        sc = 0.0
        tc = _clamp(e / c, 0.0, 1.0) if c > 1e-12 else 0.0
    elif sc >= 1.0:
        sc = 1.0
        tc = _clamp((e + b) / c, 0.0, 1.0) if c > 1e-12 else 0.0
    pa = a0 + sc * u
    pb = b0 + tc * v
    return float(np.linalg.norm(pa - pb)), pa, pb


def audit_armature_collisions(
    scene,
    arm_obj,
    roles: dict[str, str],
    *,
    partner_armature=None,
    partner_roles: dict[str, str] | None = None,
    exempt_pairs: tuple[tuple[str, str], ...] = (),
    shared_hand_link: tuple[str, str] | None = None,
    view_layer=None,
    precomputed_meas_a: dict[str, Any] | None = None,
    precomputed_meas_b: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read-only mesh-calibrated capsule + BVHTree collision audit for single or Duo armatures."""
    from .pose_bank_math import _ADJACENT_CAPSULES

    meas_a = precomputed_meas_a or measure_character_capsules(scene, arm_obj, roles, view_layer=view_layer, build_bvh=True)
    caps_a = meas_a["capsules"]
    base_a = meas_a["base_capsules"]
    bvh_a = meas_a["core_bvh"]
    exempt = _ADJACENT_CAPSULES | {frozenset((x, y)) for x, y in exempt_pairs}

    self_hits: list[dict[str, Any]] = []
    # When exact deformed BVHTree exists, use base core capsules for torso/pelvis/head self-check
    # (exact BVHTree below catches true deformed surface & armor penetration without cylindrical hip/chest over-estimation!)
    audit_caps_a = {
        t: (base_a[t] if (bvh_a is not None and t in _BODY_SURFACE_TAGS and t in base_a) else caps_a[t])
        for t in caps_a
    }
    tags_a = list(audit_caps_a.keys())
    for i in range(len(tags_a)):
        ta = tags_a[i]
        a0, a1, ra = audit_caps_a[ta]
        for j in range(i + 1, len(tags_a)):
            tb = tags_a[j]
            if frozenset((ta, tb)) in exempt:
                continue
            b0, b1, rb = audit_caps_a[tb]
            sa0, sa1, sb0, sb1 = a0, a1, b0, b1
            # If a hand intentionally touches a body part (e.g. hand-on-hip), trim only the distal 32% wrist junction of its forearm
            if ta in ("forearm_l", "forearm_r") and tb in _BODY_SURFACE_TAGS:
                h_tag = "hand_l" if ta == "forearm_l" else "hand_r"
                if frozenset((h_tag, tb)) in exempt:
                    sa1 = a0 + 0.68 * (a1 - a0)
            elif tb in ("forearm_l", "forearm_r") and ta in _BODY_SURFACE_TAGS:
                h_tag = "hand_l" if tb == "forearm_l" else "hand_r"
                if frozenset((h_tag, ta)) in exempt:
                    sb1 = b0 + 0.68 * (b1 - b0)
            d = _seg_seg_dist(sa0, sa1, sb0, sb1)
            pen = (ra + rb) - d
            if pen > 0.015:
                self_hits.append({"pair": (ta, tb), "penetration_mm": round(pen * 1000.0, 1)})

    # Exact ray-verified BVHTree inside-surface check on wrists & forearms against deformed torso/pelvis/head mesh
    mesh_hits: list[dict[str, Any]] = []
    if bvh_a is not None:
        for _side_tag, f_tag, h_tag in (("L", "forearm_l", "hand_l"), ("R", "forearm_r", "hand_r")):
            if f_tag not in caps_a:
                continue
            f0, f1, _fr = caps_a[f_tag]
            is_hand_exempt = any(frozenset((h_tag, bt)) in exempt for bt in _BODY_SURFACE_TAGS)
            samples = [(f_tag, f0 + 0.55 * (f1 - f0))]
            if not is_hand_exempt:
                samples.append((h_tag, f1))
            for s_tag, pt in samples:
                pv = Vector(pt.tolist())
                loc, nrm, _idx, _dist = bvh_a.find_nearest(pv)
                if loc is not None and nrm is not None and nrm.length > 1e-6:
                    delta = pt - np.array((loc.x, loc.y, loc.z), dtype=np.float64)
                    n_arr = np.array((nrm.x, nrm.y, nrm.z), dtype=np.float64) / float(nrm.length)
                    signed = float(np.dot(delta, n_arr))
                    if signed < -0.012 and _bvh_point_is_inside(bvh_a, pv, loc - pv):
                        mesh_hits.append({"pair": (s_tag, "body_mesh"), "penetration_mm": round(abs(signed) * 1000.0, 1)})

    duo_hits: list[dict[str, Any]] = []
    if partner_armature is not None and partner_armature != arm_obj and partner_roles:
        meas_b = precomputed_meas_b or measure_character_capsules(scene, partner_armature, partner_roles, view_layer=view_layer, build_bvh=True)
        caps_b = meas_b["capsules"]
        bvh_b = meas_b["core_bvh"]
        clasp_exempt: set[tuple[str, str]] = set()
        trim_fa: set[tuple[str, str]] = set()
        if shared_hand_link:
            ha, hb = shared_hand_link
            fa = "forearm_l" if ha == "hand_l" else "forearm_r"
            fb = "forearm_l" if hb == "hand_l" else "forearm_r"
            clasp_exempt.update({(ha, hb), (fa, hb), (ha, fb)})
            trim_fa.add((fa, fb))
        for ta, (a0, a1, ra) in caps_a.items():
            for tb, (b0, b1, rb) in caps_b.items():
                if (ta, tb) in clasp_exempt:
                    continue
                sa0, sa1, sb0, sb1 = a0, a1, b0, b1
                if (ta, tb) in trim_fa:
                    sa1 = a0 + 0.68 * (a1 - a0)
                    sb1 = b0 + 0.68 * (b1 - b0)
                d = _seg_seg_dist(sa0, sa1, sb0, sb1)
                pen = (ra + rb) - d
                if pen > 0.015:
                    duo_hits.append({"pair": (f"A:{ta}", f"B:{tb}"), "penetration_mm": round(pen * 1000.0, 1)})
        # Exact BVH penetration check of Actor A's forearms/wrists inside Partner B's deformed core mesh (and vice versa)
        for label_a, cur_caps, other_bvh in (("A", caps_a, bvh_b), ("B", caps_b, bvh_a)):
            if other_bvh is None:
                continue
            for f_tag, h_tag in (("forearm_l", "hand_l"), ("forearm_r", "hand_r")):
                if f_tag not in cur_caps:
                    continue
                f0, f1, _fr = cur_caps[f_tag]
                for s_tag, pt in ((f_tag, f0 + 0.55 * (f1 - f0)), (h_tag, f1)):
                    pv = Vector(pt.tolist())
                    loc, nrm, _idx, _dist = other_bvh.find_nearest(pv)
                    if loc is not None and nrm is not None and nrm.length > 1e-6:
                        delta = pt - np.array((loc.x, loc.y, loc.z), dtype=np.float64)
                        n_arr = np.array((nrm.x, nrm.y, nrm.z), dtype=np.float64) / float(nrm.length)
                        signed = float(np.dot(delta, n_arr))
                        if signed < -0.012 and _bvh_point_is_inside(other_bvh, pv, loc - pv):
                            mesh_hits.append({"pair": (f"{label_a}:{s_tag}", "partner_mesh"), "penetration_mm": round(abs(signed) * 1000.0, 1)})

    all_hits = self_hits + mesh_hits + duo_hits
    max_pen = max((h["penetration_mm"] for h in all_hits), default=0.0)
    return {
        "self_collision_count": len(self_hits),
        "mesh_penetration_count": len(mesh_hits),
        "duo_collision_count": len(duo_hits),
        "total_collision_count": len(all_hits),
        "max_penetration_mm": round(float(max_pen), 1),
        "collisions": all_hits[:16],
    }


def _rot_between_vec(v_from: Vector, v_to: Vector) -> Matrix:
    a = v_from.normalized() if v_from.length > 1e-6 else Vector((0.0, 0.0, -1.0))
    b = v_to.normalized() if v_to.length > 1e-6 else a
    dot = max(-1.0, min(1.0, float(a.dot(b))))
    if dot > 0.999999:
        return Matrix.Identity(3)
    if dot < -0.999999:
        orth = a.cross(Vector((1.0, 0.0, 0.0)))
        if orth.length < 1e-4:
            orth = a.cross(Vector((0.0, 1.0, 0.0)))
        return Quaternion(orth.normalized(), math.pi).to_matrix()
    axis = a.cross(b).normalized()
    return Quaternion(axis, math.acos(dot)).to_matrix()


def _write_bone_world_rot(arm_obj, bname: str, desired_w_rot: Matrix, view_layer=None) -> None:
    pb = arm_obj.pose.bones[bname]
    rb = arm_obj.data.bones[bname]
    mw_rot = arm_obj.matrix_world.to_3x3().normalized()
    r_rest_local = rig_pose_write.rest_in_parent(rb).to_3x3()
    if rb.parent and rb.use_inherit_rotation and rb.parent.name in arm_obj.pose.bones:
        p_arm_rot = arm_obj.pose.bones[rb.parent.name].matrix.to_3x3().normalized()
    else:
        p_arm_rot = Matrix.Identity(3)
    desired_arm = (mw_rot.inverted() @ desired_w_rot).normalized()
    ref_rot = p_arm_rot @ r_rest_local
    basis_rot = (ref_rot.inverted() @ desired_arm).normalized()
    rig_pose_write._set_rotation(pb, basis_rot.to_quaternion().normalized())
    if view_layer is not None:
        view_layer.update()


def _solve_live_2bone_arm_ik(
    arm_obj,
    roles: dict[str, str],
    side: str,
    target_world: Vector,
    *,
    pole_bias: Vector | None = None,
    view_layer=None,
) -> bool:
    """Analytical 2-bone arm IK directly on live Blender pose bones (preserves roll & elbow plane)."""
    bu = roles.get(f"{side}UpperArm")
    bl = roles.get(f"{side}LowerArm")
    bh = roles.get(f"{side}Hand")
    if not (bu and bl and bu in arm_obj.pose.bones and bl in arm_obj.pose.bones):
        return False
    pbu = arm_obj.pose.bones[bu]
    pbl = arm_obj.pose.bones[bl]
    mw = arm_obj.matrix_world
    mw_rot = mw.to_3x3().normalized()

    sh = mw @ pbu.head
    el = mw @ pbl.head
    wr = (mw @ arm_obj.pose.bones[bh].head) if (bh and bh in arm_obj.pose.bones) else (mw @ pbl.tail)
    l1 = float((el - sh).length)
    l2 = float((wr - el).length)
    if l1 < 1e-4 or l2 < 1e-4:
        return False

    to_t = target_world - sh
    dist = float(to_t.length)
    if dist < 1e-5:
        return False
    d_clamped = _clamp(dist, abs(l1 - l2) + 0.035, (l1 + l2) * 0.985)
    dir_t = to_t / dist

    cur_v = wr - sh
    cur_dir = cur_v.normalized() if cur_v.length > 1e-5 else dir_t
    pole = (el - sh) - cur_dir * float((el - sh).dot(cur_dir))
    if pole_bias is not None and pole_bias.length > 1e-5:
        pole = (pole.normalized() * 0.65 + pole_bias.normalized() * 0.35) if pole.length > 1e-4 else pole_bias.copy()
    pole = pole - dir_t * float(pole.dot(dir_t))
    if pole.length < 1e-4:
        pole = dir_t.cross(Vector((0.0, 0.0, 1.0)))
    if pole.length < 1e-4:
        pole = Vector((1.0 if side == "Left" else -1.0, 0.5, 0.0))
    pole.normalize()

    cos_a = _clamp((l1 * l1 + d_clamped * d_clamped - l2 * l2) / (2.0 * l1 * d_clamped), -1.0, 1.0)
    sin_a = math.sqrt(max(0.0, 1.0 - cos_a * cos_a))
    new_el = sh + (dir_t * cos_a + pole * sin_a) * l1
    new_wr = sh + dir_t * d_clamped

    wu_cur = (mw_rot @ pbu.matrix.to_3x3()).normalized()
    wl_cur = (mw_rot @ pbl.matrix.to_3x3()).normalized()

    du = _rot_between_vec(el - sh, new_el - sh)
    new_wu = (du @ wu_cur).normalized()

    # Align UpperArm humeral axial roll so its anatomical elbow hinge (+X in canonical frame)
    # matches the live IK bend plane -(new_u x new_l), guaranteeing 0.0 deg sideways elbow valgus!
    from .pose_bank_apply import _facing_rot_z, resolve_armature_roles

    _, fwd_local = resolve_armature_roles(arm_obj)
    r_face = _facing_rot_z((mw_rot @ fwd_local).normalized())
    r_face_inv = r_face.inverted()
    rest_align = _rest_align_map(arm_obj, roles, r_face)
    u_role, l_role = f"{side}UpperArm", f"{side}LowerArm"

    u_dir_new = (new_el - sh).normalized()
    l_dir_new = (new_wr - new_el).normalized()
    if u_role in rest_align and l_role in rest_align:
        r_rest_u_w = (mw_rot @ arm_obj.data.bones[bu].matrix_local.to_3x3()).normalized()
        r_rest_l_w = (mw_rot @ arm_obj.data.bones[bl].matrix_local.to_3x3()).normalized()
        a_u = (rest_align[u_role] @ r_rest_u_w).normalized()
        a_l = (rest_align[l_role] @ r_rest_l_w).normalized()

        # Preserve forearm pronation/supination twist from the pre-IK pose
        r_cu_old = (r_face_inv @ wu_cur @ a_u.transposed() @ r_face).normalized()
        r_cl_old = (r_face_inv @ wl_cur @ a_l.transposed() @ r_face).normalized()
        e_loc_old = (r_cu_old.transposed() @ r_cl_old).normalized().to_euler("ZYX")
        twist_z = _clamp(float(e_loc_old.z), math.radians(-92.0), math.radians(92.0))

        # Roll UpperArm around u_dir_new to align canonical +X hinge axis with bend plane normal,
        # strictly clamped to physiological shoulder axial rotation so the deltoid mesh NEVER candy-wrapper twists!
        hinge_des = -u_dir_new.cross(l_dir_new)
        if hinge_des.length > 0.10:
            hinge_des.normalize()
            cur_hinge = (new_wu @ a_u.transposed() @ (r_face @ Vector((1.0, 0.0, 0.0)))).normalized()
            c_p = cur_hinge - u_dir_new * float(cur_hinge.dot(u_dir_new))
            d_p = hinge_des - u_dir_new * float(hinge_des.dot(u_dir_new))
            if c_p.length > 1e-4 and d_p.length > 1e-4:
                c_p.normalize()
                d_p.normalize()
                roll_ang = math.atan2(float(u_dir_new.dot(c_p.cross(d_p))), float(c_p.dot(d_p)))
                roll_ang = _clamp(roll_ang, math.radians(-65.0), math.radians(65.0))
                new_wu = (Quaternion(u_dir_new, roll_ang).to_matrix() @ new_wu).normalized()

        # Also guard total UpperArm axial twist relative to its parent so no candy-wrapper pinch can accumulate
        r_cu_new = (r_face_inv @ new_wu @ a_u.transposed() @ r_face).normalized()
        p_role = _ROM_PARENT_ROLE.get(u_role)
        while p_role and p_role not in roles:
            p_role = _ROM_PARENT_ROLE.get(p_role)
        if p_role and p_role in rest_align and roles[p_role] in arm_obj.pose.bones:
            pbn = roles[p_role]
            r_pw = (mw_rot @ arm_obj.pose.bones[pbn].matrix.to_3x3()).normalized()
            r_pr = (mw_rot @ arm_obj.data.bones[pbn].matrix_local.to_3x3()).normalized()
            r_cp = (r_face_inv @ r_pw @ (rest_align[p_role] @ r_pr).transposed() @ r_face).normalized()
            r_u_loc = (r_cp.transposed() @ r_cu_new).normalized()
            r_u_cl, u_delta = _clamp_swing_twist_z(r_u_loc, 165.0, -95.0, 95.0)
            if u_delta >= 0.5:
                r_cu_new = (r_cp @ r_u_cl).normalized()
                new_wu = (r_face @ r_cu_new @ r_face_inv @ a_u).normalized()

        # Build exact zero-valgus LowerArm canonical rotation: R_x(-flexion) @ R_z(pronation)
        l_canon = (r_face_inv @ l_dir_new).normalized()
        l_in_u = (r_cu_new.transposed() @ l_canon).normalized()
        flex_ang = _clamp(math.atan2(max(0.0, -float(l_in_u.y)), -float(l_in_u.z)), 0.0, math.radians(152.0))
        r_loc_new = Matrix.Rotation(-flex_ang, 3, "X") @ Matrix.Rotation(twist_z, 3, "Z")
        r_cl_new = (r_cu_new @ r_loc_new).normalized()
        new_wl = (r_face @ r_cl_new @ r_face_inv @ a_l).normalized()
    else:
        dl = _rot_between_vec(du @ (wr - el), new_wr - new_el)
        new_wl = (dl @ (du @ wl_cur)).normalized()

    _write_bone_world_rot(arm_obj, bu, new_wu, view_layer=view_layer)
    _write_bone_world_rot(arm_obj, bl, new_wl, view_layer=view_layer)
    return True


def _clamp_swing_twist_z(rot_mat: Matrix, max_swing_deg: float, min_twist_deg: float, max_twist_deg: float) -> tuple[Matrix, float]:
    """Decompose ``rot_mat`` into swing * twist about canonical Z (0,0,1) and clamp cleanly without gimbal lock."""
    q = rot_mat.to_quaternion().normalized()
    # Project quaternion onto Z twist axis
    q_tw = Quaternion((q.w, 0.0, 0.0, q.z))
    if q_tw.magnitude < 1e-6:
        q_tw = Quaternion((1.0, 0.0, 0.0, 0.0))
    else:
        q_tw.normalize()
    q_sw = (q @ q_tw.inverted()).normalized()

    tw_ang = math.degrees(2.0 * math.atan2(q_tw.z, q_tw.w))
    if tw_ang > 180.0:
        tw_ang -= 360.0
    elif tw_ang < -180.0:
        tw_ang += 360.0
    tw_cl = _clamp(tw_ang, min_twist_deg, max_twist_deg)

    sw_ang = math.degrees(q_sw.angle)
    sw_cl = _clamp(sw_ang, 0.0, max_swing_deg)
    delta_deg = abs(tw_cl - tw_ang) + abs(sw_cl - sw_ang)
    if delta_deg < 0.25:
        return rot_mat, 0.0

    q_tw_new = Quaternion(Vector((0.0, 0.0, 1.0)), math.radians(tw_cl))
    if sw_ang > 1e-4:
        q_sw_new = Quaternion(q_sw.axis.normalized(), math.radians(sw_cl))
    else:
        q_sw_new = Quaternion((1.0, 0.0, 0.0, 0.0))
    return (q_sw_new @ q_tw_new).normalized().to_matrix(), delta_deg


def clamp_armature_pose_rom(
    arm_obj,
    roles: dict[str, str],
    *,
    pose_scope: str = "FULL",
    bone_filter: set[str] | None = None,
    view_layer=None,
) -> dict[str, float]:
    """Clamp all mapped joints on ``arm_obj`` to AAOS anatomical ROM in rig-agnostic canonical space."""
    from .pose_bank_apply import _facing_rot_z, resolve_armature_roles

    if not roles:
        roles, forward = resolve_armature_roles(arm_obj)
    else:
        _, forward = resolve_armature_roles(arm_obj)
    if not roles:
        return {}

    if view_layer is not None:
        view_layer.update()

    mw_rot = arm_obj.matrix_world.to_3x3().normalized()
    forward_w = (mw_rot @ forward).normalized()
    r_face = _facing_rot_z(forward_w)
    r_face_inv = r_face.inverted()
    rest_align = _rest_align_map(arm_obj, roles, r_face)

    has_uc = "UpperChest" in roles
    scope = str(pose_scope or "FULL").upper()
    clamped: dict[str, float] = {}

    def _canon_world(rname: str) -> Matrix | None:
        bn = roles.get(rname)
        if not bn or bn not in arm_obj.pose.bones or rname not in rest_align:
            return None
        pb = arm_obj.pose.bones[bn]
        rb = arm_obj.data.bones[bn]
        r_cur_w = (mw_rot @ pb.matrix.to_3x3()).normalized()
        r_rest_w = (mw_rot @ rb.matrix_local.to_3x3()).normalized()
        return (r_face_inv @ r_cur_w @ (rest_align[rname] @ r_rest_w).inverted() @ r_face).normalized()

    # Walk parent-first so clamping an upper bone updates child reference cleanly
    ordered_roles = (
        "Spine", "Chest", "UpperChest", "Neck", "Head",
        "LeftUpperArm", "LeftLowerArm", "LeftHand",
        "RightUpperArm", "RightLowerArm", "RightHand",
        "LeftUpperLeg", "LeftLowerLeg", "LeftFoot",
        "RightUpperLeg", "RightLowerLeg", "RightFoot",
    )
    upper_set = {"Spine", "Chest", "UpperChest", "Neck", "Head", "LeftUpperArm", "LeftLowerArm", "LeftHand", "RightUpperArm", "RightLowerArm", "RightHand"}
    lower_set = {"LeftUpperLeg", "LeftLowerLeg", "LeftFoot", "RightUpperLeg", "RightLowerLeg", "RightFoot"}

    for rname in ordered_roles:
        if scope == "UPPER" and rname not in upper_set:
            continue
        if scope == "LOWER" and rname not in lower_set:
            continue
        bn = roles.get(rname)
        if not bn or bn not in arm_obj.pose.bones:
            continue
        if bone_filter and bn not in bone_filter:
            continue

        p_role = _ROM_PARENT_ROLE.get(rname)
        # Fallback parent when Chest/UpperChest/Shoulder/Neck is missing on minimal rigs
        while p_role and p_role not in roles:
            p_role = _ROM_PARENT_ROLE.get(p_role)
        if not p_role:
            continue

        r_p = _canon_world(p_role)
        r_c = _canon_world(rname)
        if r_p is None or r_c is None:
            continue

        r_loc = (r_p.transposed() @ r_c).normalized()
        r_new = r_loc
        corr_deg = 0.0

        if rname in ("LeftLowerArm", "RightLowerArm"):
            # True 3D hinge vector check in parent's canonical frame (neutral limb = (0, 0, -1)):
            # Elbow bends toward -Y; backward hyperextension has v.y > +0.08, severe lateral snap has |v.x| > 0.34.
            v = (r_loc @ Vector((0.0, 0.0, -1.0))).normalized()
            bend_deg = math.degrees(math.acos(_clamp(-float(v.z), -1.0, 1.0)))
            if float(v.y) > 0.08 or abs(float(v.x)) > 0.34 or bend_deg > 154.0:
                vx = _clamp(float(v.x), -0.30, 0.30)
                vy = min(float(v.y), 0.04)
                vz = float(v.z)
                v_cl = Vector((vx, vy, vz))
                if v_cl.length < 1e-4:
                    v_cl = Vector((0.0, 0.0, -1.0))
                else:
                    v_cl.normalize()
                if math.degrees(math.acos(_clamp(-float(v_cl.z), -1.0, 1.0))) > 154.0:
                    ang_r = math.radians(154.0)
                    v_cl = Vector((0.0, -math.sin(ang_r), -math.cos(ang_r)))
                d_rot = _rot_between_vec(v, v_cl)
                corr_deg = math.degrees(v.angle(v_cl))
                r_new = (d_rot @ r_loc).normalized()
        elif rname in ("LeftLowerLeg", "RightLowerLeg"):
            # Knee bends toward +Y; backward hyperextension has v.y < -0.08, severe lateral snap has |v.x| > 0.28.
            v = (r_loc @ Vector((0.0, 0.0, -1.0))).normalized()
            bend_deg = math.degrees(math.acos(_clamp(-float(v.z), -1.0, 1.0)))
            if float(v.y) < -0.08 or abs(float(v.x)) > 0.28 or bend_deg > 150.0:
                vx = _clamp(float(v.x), -0.24, 0.24)
                vy = max(float(v.y), -0.04)
                vz = float(v.z)
                v_cl = Vector((vx, vy, vz))
                if v_cl.length < 1e-4:
                    v_cl = Vector((0.0, 0.0, -1.0))
                else:
                    v_cl.normalize()
                if math.degrees(math.acos(_clamp(-float(v_cl.z), -1.0, 1.0))) > 150.0:
                    ang_r = math.radians(150.0)
                    v_cl = Vector((0.0, math.sin(ang_r), -math.cos(ang_r)))
                d_rot = _rot_between_vec(v, v_cl)
                corr_deg = math.degrees(v.angle(v_cl))
                r_new = (d_rot @ r_loc).normalized()
        elif rname in ("LeftUpperArm", "RightUpperArm"):
            # Allow full physiological shoulder reach & elevated geodesic twist; only stop extreme inversions
            r_new, corr_deg = _clamp_swing_twist_z(r_loc, 178.0, -172.0, 172.0)
        elif rname in ("LeftUpperLeg", "RightUpperLeg"):
            r_new, corr_deg = _clamp_swing_twist_z(r_loc, 148.0, -125.0, 125.0)
        elif rname in ("LeftHand", "RightHand"):
            e = r_loc.to_euler("ZYX")
            ax, ay, az = math.degrees(e.x), math.degrees(e.y), math.degrees(e.z)
            nx = _clamp(ax, -48.0, 48.0)
            ny = _clamp(ay, -82.0, 82.0)
            nz = _clamp(az, -38.0, 38.0)
            corr_deg = abs(nx - ax) + abs(ny - ay) + abs(nz - az)
            if corr_deg >= 0.5:
                r_new = Euler((math.radians(nx), math.radians(ny), math.radians(nz)), "ZYX").to_matrix()
        elif rname in ("Neck", "Head", "Spine", "Chest", "UpperChest", "LeftFoot", "RightFoot"):
            lo_x, hi_x, lo_y, hi_y, lo_z, hi_z = _CONSTRAINT_ROM_DEG[rname]
            if rname == "Chest" and not has_uc:
                lo_x, hi_x, lo_y, hi_y, lo_z, hi_z = -58.0, 72.0, -42.0, 42.0, -68.0, 68.0
            e = r_loc.to_euler("XYZ")
            ax, ay, az = math.degrees(e.x), math.degrees(e.y), math.degrees(e.z)
            nx, ny, nz = _clamp(ax, lo_x, hi_x), _clamp(ay, lo_y, hi_y), _clamp(az, lo_z, hi_z)
            corr_deg = abs(nx - ax) + abs(ny - ay) + abs(nz - az)
            if corr_deg >= 0.5:
                r_new = Euler((math.radians(nx), math.radians(ny), math.radians(nz)), "XYZ").to_matrix()

        if corr_deg >= 0.5:
            r_clamped_canon = (r_p @ r_new).normalized()
            rb = arm_obj.data.bones[bn]
            r_rest_w = (mw_rot @ rb.matrix_local.to_3x3()).normalized()
            r_desired_w = (r_face @ r_clamped_canon @ r_face_inv @ rest_align[rname] @ r_rest_w).normalized()
            _write_bone_world_rot(arm_obj, bn, r_desired_w, view_layer=view_layer)
            clamped[bn] = round(float(corr_deg), 1)

    return clamped


def audit_armature_rom(
    arm_obj,
    roles: dict[str, str],
    *,
    view_layer=None,
) -> list[str]:
    """Read-only signed canonical ROM audit: catches backward knees/elbows, lateral joint snaps & owl-neck inversions."""
    from .pose_bank_apply import _facing_rot_z, resolve_armature_roles

    if not roles:
        roles, forward = resolve_armature_roles(arm_obj)
    else:
        _, forward = resolve_armature_roles(arm_obj)
    if not roles:
        return []
    if view_layer is not None:
        view_layer.update()

    mw_rot = arm_obj.matrix_world.to_3x3().normalized()
    r_face = _facing_rot_z((mw_rot @ forward).normalized())
    r_face_inv = r_face.inverted()
    rest_align = _rest_align_map(arm_obj, roles, r_face)

    def _canon_w(rname: str) -> Matrix | None:
        bn = roles.get(rname)
        if not bn or bn not in arm_obj.pose.bones or rname not in rest_align:
            return None
        r_cur = (mw_rot @ arm_obj.pose.bones[bn].matrix.to_3x3()).normalized()
        r_rest = (mw_rot @ arm_obj.data.bones[bn].matrix_local.to_3x3()).normalized()
        return (r_face_inv @ r_cur @ (rest_align[rname] @ r_rest).inverted() @ r_face).normalized()

    issues: list[str] = []
    for rname in ("LeftLowerArm", "RightLowerArm", "LeftLowerLeg", "RightLowerLeg", "Neck", "Head"):
        if rname not in roles:
            continue
        p_role = _ROM_PARENT_ROLE.get(rname)
        while p_role and p_role not in roles:
            p_role = _ROM_PARENT_ROLE.get(p_role)
        if not p_role:
            continue
        r_p, r_c = _canon_w(p_role), _canon_w(rname)
        if r_p is None or r_c is None:
            continue
        r_loc = (r_p.transposed() @ r_c).normalized()
        if rname in ("LeftLowerArm", "RightLowerArm"):
            v = (r_loc @ Vector((0.0, 0.0, -1.0))).normalized()
            bend = math.degrees(math.acos(_clamp(-float(v.z), -1.0, 1.0)))
            if float(v.y) > 0.12:
                issues.append(f"{rname}:hyperextended_backward({round(math.degrees(math.asin(_clamp(float(v.y), -1.0, 1.0))), 1)}deg)")
            elif abs(float(v.x)) > 0.42:
                issues.append(f"{rname}:lateral_valgus({round(math.degrees(math.asin(_clamp(abs(float(v.x)), 0.0, 1.0))), 1)}deg)")
            elif bend > 158.0:
                issues.append(f"{rname}:overflexed({round(bend, 1)}deg)")
        elif rname in ("LeftLowerLeg", "RightLowerLeg"):
            v = (r_loc @ Vector((0.0, 0.0, -1.0))).normalized()
            bend = math.degrees(math.acos(_clamp(-float(v.z), -1.0, 1.0)))
            if float(v.y) < -0.12:
                issues.append(f"{rname}:hyperextended_backward({round(math.degrees(math.asin(_clamp(-float(v.y), -1.0, 1.0))), 1)}deg)")
            elif abs(float(v.x)) > 0.36:
                issues.append(f"{rname}:lateral_snap({round(math.degrees(math.asin(_clamp(abs(float(v.x)), 0.0, 1.0))), 1)}deg)")
            elif bend > 154.0:
                issues.append(f"{rname}:overflexed({round(bend, 1)}deg)")
        elif rname in ("Neck", "Head"):
            lo_x, hi_x, lo_y, hi_y, lo_z, hi_z = _CONSTRAINT_ROM_DEG[rname]
            e = r_loc.to_euler("XYZ")
            ax, ay, az = math.degrees(e.x), math.degrees(e.y), math.degrees(e.z)
            if ax < lo_x - 6.0 or ax > hi_x + 6.0:
                issues.append(f"{rname}:pitch_out_of_rom({round(ax, 1)}deg)")
            if ay < lo_y - 6.0 or ay > hi_y + 6.0:
                issues.append(f"{rname}:roll_out_of_rom({round(ay, 1)}deg)")
            if az < lo_z - 6.0 or az > hi_z + 6.0:
                issues.append(f"{rname}:yaw_out_of_rom({round(az, 1)}deg)")
    return issues


def resolve_armature_collisions(
    scene,
    arm_obj,
    roles: dict[str, str],
    *,
    partner_armature=None,
    partner_roles: dict[str, str] | None = None,
    exempt_pairs: tuple[tuple[str, str], ...] = (),
    shared_hand_link: tuple[str, str] | None = None,
    pose_scope: str = "FULL",
    bone_filter: set[str] | None = None,
    max_iters: int = 6,
    view_layer=None,
) -> dict[str, Any]:
    """Resolve limb-vs-body & Duo inter-character clipping using mesh-calibrated capsules + BVHTree + 2-bone IK."""
    from .pose_bank_apply import resolve_armature_roles

    if not roles:
        roles, forward = resolve_armature_roles(arm_obj)
    else:
        _, forward = resolve_armature_roles(arm_obj)
    if not roles:
        return {"pushes": 0, "partner_shifted_mm": 0.0, "remaining_collisions": 0, "max_penetration_mm": 0.0}

    scope = str(pose_scope or "FULL").upper()
    mw_rot = arm_obj.matrix_world.to_3x3().normalized()
    fwd_w = (mw_rot @ forward).normalized()
    right_w = fwd_w.cross(Vector((0.0, 0.0, 1.0))).normalized()  # Character's anatomical right (+X is left -> check sign)
    # In canonical space: forward=(0,-1,0), up=(0,0,1), forward x up = (-1,0,0) = Right! So -right_w = Left!
    left_w = -right_w

    partner_shifted_mm = 0.0
    # Step A: If Duo partners have bulky meshes whose torsos/pelvises overlap, separate partner smoothly in XY!
    if partner_armature is not None and partner_armature != arm_obj and partner_roles:
        meas_a = measure_character_capsules(scene, arm_obj, roles, view_layer=view_layer, build_bvh=False)
        meas_b = measure_character_capsules(scene, partner_armature, partner_roles, view_layer=view_layer, build_bvh=False)
        max_core_pen = 0.0
        sep_dir = np.array((0.0, -1.0, 0.0), dtype=np.float64)
        for ta in ("pelvis", "torso", "head"):
            if ta not in meas_a["capsules"]:
                continue
            a0, a1, ra = meas_a["capsules"][ta]
            for tb in ("pelvis", "torso", "head"):
                if tb not in meas_b["capsules"]:
                    continue
                b0, b1, rb = meas_b["capsules"][tb]
                dist, pa, pb = _closest_pts_seg_seg(a0, a1, b0, b1)
                pen = (ra + rb + 0.010) - dist
                if pen > max_core_pen:
                    max_core_pen = pen
                    diff = pb - pa
                    diff[2] = 0.0
                    n = float(np.linalg.norm(diff))
                    if n > 1e-4:
                        sep_dir = diff / n
                    else:
                        ca = np.array(arm_obj.matrix_world.translation[:], dtype=np.float64)
                        cb = np.array(partner_armature.matrix_world.translation[:], dtype=np.float64)
                        d2 = cb - ca
                        d2[2] = 0.0
                        sep_dir = (d2 / np.linalg.norm(d2)) if np.linalg.norm(d2) > 1e-4 else np.array((0.0, -1.0, 0.0))
        if max_core_pen > 0.006:
            shift = sep_dir * (max_core_pen + 0.008)
            partner_armature.location.x += float(shift[0])
            partner_armature.location.y += float(shift[1])
            partner_shifted_mm = round(float(np.linalg.norm(shift)) * 1000.0, 1)
            if view_layer is not None:
                view_layer.update()

    # Step B: Iterative limb push-out against target mesh-calibrated capsules, deformed core BVHTree, & partner capsules!
    exempt_set = {frozenset((a, b)) for a, b in exempt_pairs}
    pushes = 0

    def _resolve_actor_arms(cur_arm, cur_roles, cur_exempt, cur_meas, other_meas, clasp_hand_tag: str | None) -> int:
        nonlocal pushes
        local_pushes = 0
        if scope == "LOWER":
            return 0
        cur_mw_rot = cur_arm.matrix_world.to_3x3().normalized()
        _, cur_fwd = resolve_armature_roles(cur_arm)
        cfwd = (cur_mw_rot @ cur_fwd).normalized()
        cright = cfwd.cross(Vector((0.0, 0.0, 1.0))).normalized()
        cleft = -cright

        caps = cur_meas["capsules"]
        base_caps = cur_meas["base_capsules"]
        bvh = cur_meas["core_bvh"]
        other_caps = other_meas["capsules"] if other_meas else {}
        other_bvh = other_meas["core_bvh"] if other_meas else None

        for _it in range(max_iters):
            if _it > 0:
                if view_layer is not None:
                    view_layer.update()
                _refresh_live_segments(cur_arm, cur_roles, cur_meas, ("arm_l", "forearm_l", "hand_l", "arm_r", "forearm_r", "hand_r"))
            any_moved = False

            for side, s_lat, u_tag, f_tag, h_tag in (
                ("Left", cleft, "arm_l", "forearm_l", "hand_l"),
                ("Right", cright, "arm_r", "forearm_r", "hand_r"),
            ):
                bu = cur_roles.get(f"{side}UpperArm")
                bl = cur_roles.get(f"{side}LowerArm")
                bh = cur_roles.get(f"{side}Hand")
                if not (bu and bl and bu in cur_arm.pose.bones and bl in cur_arm.pose.bones):
                    continue
                if bone_filter and (bu not in bone_filter and bl not in bone_filter):
                    continue
                if f_tag not in caps:
                    continue

                f0, f1, fr = caps[f_tag]
                h_r = caps[h_tag][2] if h_tag in caps else (fr * 0.85)
                hand_end = caps[h_tag][1] if h_tag in caps else f1
                hand_exempt_body = any(frozenset((h_tag, bt)) in cur_exempt for bt in _BODY_SURFACE_TAGS)
                forearm_exempt_body = any(frozenset((f_tag, bt)) in cur_exempt for bt in _BODY_SURFACE_TAGS)

                # Build list of blocker capsules (when exact BVHTree exists, use base core capsules for torso/pelvis/head
                # so BVHTree enforces the EXACT deformed/armored surface without circular hip/shoulder over-inflation!)
                blockers: list[tuple[str, np.ndarray, np.ndarray, float, bool]] = []
                for bt in _CORE_BLOCKER_TAGS:
                    if bt in caps:
                        is_ex = (frozenset((f_tag, bt)) in cur_exempt) or (frozenset((h_tag, bt)) in cur_exempt)
                        src = base_caps[bt] if (bvh is not None and bt in _BODY_SURFACE_TAGS and bt in base_caps) else caps[bt]
                        blockers.append((bt, src[0], src[1], src[2], is_ex))
                for ot, (o0, o1, orad) in other_caps.items():
                    if clasp_hand_tag and h_tag == clasp_hand_tag and ot in ("hand_l", "hand_r", "forearm_l", "forearm_r"):
                        continue
                    blockers.append((f"partner:{ot}", o0, o1, orad, False))

                # Evaluate worst penetration along elbow, forearm midpoints, wrist, and hand tip
                worst_pen = 0.0
                worst_push = np.zeros(3, dtype=np.float64)
                elbow_pen = 0.0
                elbow_push = np.zeros(3, dtype=np.float64)

                # 1. Capsule checks on forearm segment + hand tip
                for bt, b0, b1, br, is_ex in blockers:
                    # Exempt intentional contact touches (hand-on-hip/head/chin) only push if penetrating deep INSIDE core
                    eff_margin = -0.012 if is_ex else 0.006
                    eff_r = 0.0 if is_ex else fr
                    sf1 = (f0 + 0.68 * (f1 - f0)) if is_ex else f1
                    dist, pa, pb = _closest_pts_seg_seg(f0, sf1, b0, b1)
                    pen = (eff_r + br + eff_margin) - dist
                    if pen > worst_pen:
                        diff = pa - pb
                        n = float(np.linalg.norm(diff))
                        out_dir = (diff / n) if n > 1e-4 else np.array((s_lat.x, s_lat.y, 0.15), dtype=np.float64)
                        # Bias away from routing backward through torso centerline
                        if bt in ("torso", "pelvis") and float(np.dot(out_dir, np.array((cfwd.x, cfwd.y, cfwd.z)))) < -0.25:
                            out_dir = np.array((s_lat.x * 0.75 + cfwd.x * 0.65, s_lat.y * 0.75 + cfwd.y * 0.65, 0.1), dtype=np.float64)
                        out_dir /= max(float(np.linalg.norm(out_dir)), 1e-6)
                        worst_pen = pen
                        worst_push = out_dir * (pen + 0.006)
                        # Track if elbow end itself is penetrating
                        if float(np.linalg.norm(pa - f0)) < 0.09:
                            elbow_pen = pen
                            elbow_push = worst_push.copy()

                    # Hand tip check
                    if h_tag in caps:
                        h_dist, hpa, hpb = _closest_pts_seg_seg(f1, hand_end, b0, b1)
                        h_pen = ((0.0 if is_ex else h_r) + br + eff_margin) - h_dist
                        if h_pen > worst_pen:
                            diff = hpa - hpb
                            n = float(np.linalg.norm(diff))
                            out_dir = (diff / n) if n > 1e-4 else np.array((s_lat.x, s_lat.y, 0.15), dtype=np.float64)
                            out_dir /= max(float(np.linalg.norm(out_dir)), 1e-6)
                            worst_pen = h_pen
                            worst_push = out_dir * (h_pen + 0.006)

                # 2. Exact ray-verified BVHTree deformed surface check against own torso/pelvis/head & partner mesh!
                fwd_np = np.array((cfwd.x, cfwd.y, cfwd.z), dtype=np.float64)
                lat_np = np.array((s_lat.x, s_lat.y, s_lat.z), dtype=np.float64)
                for bvh_cur, is_self in ((bvh, True), (other_bvh, False)):
                    if bvh_cur is None:
                        continue
                    for s_pt, s_r, s_ex in (
                        (f0 + 0.45 * (f1 - f0), fr * 0.65, is_self and (forearm_exempt_body or hand_exempt_body)),
                        (f0 + 0.75 * (f1 - f0), fr * 0.65, is_self and (forearm_exempt_body or hand_exempt_body)),
                        (f1, h_r * 0.60, is_self and hand_exempt_body),
                        (hand_end, h_r * 0.35, is_self and hand_exempt_body),
                    ):
                        # Exempt surface touches stay flush on the surface; push ONLY if buried > 12 mm INSIDE mesh!
                        b_pen, b_nrm = _check_bvh_penetration(
                            bvh_cur, s_pt, 0.0 if s_ex else s_r, -0.012 if s_ex else 0.004,
                        )
                        if b_pen > worst_pen:
                            out_n = b_nrm
                            # Never push an own-body buried arm backward out the spine; steer smoothly lateral-forward!
                            if is_self and float(np.dot(out_n, fwd_np)) < -0.25:
                                out_n = lat_np * 0.72 + fwd_np * 0.58 + np.array((0.0, 0.0, 0.08), dtype=np.float64)
                                out_n /= max(float(np.linalg.norm(out_n)), 1e-6)
                            worst_pen = b_pen
                            worst_push = out_n * (b_pen + 0.006)

                if worst_pen > 0.006:
                    # Push wrist target smoothly outward and solve live 2-bone arm IK with posterior-lateral elbow pole
                    wr_cur = Vector(f1.tolist())
                    new_wr = wr_cur + Vector(worst_push.tolist())
                    base_pole = s_lat * 0.68 - cfwd * 0.52 + Vector((0.0, 0.0, -0.22))
                    pole_b = Vector((
                        base_pole.x + elbow_push[0] * 3.0,
                        base_pole.y + elbow_push[1] * 3.0,
                        base_pole.z + elbow_push[2] * 3.0,
                    )) if elbow_pen > 0.005 else base_pole
                    if _solve_live_2bone_arm_ik(cur_arm, cur_roles, side, new_wr, pole_bias=pole_b, view_layer=view_layer):
                        local_pushes += 1
                        pushes += 1
                        any_moved = True

            if not any_moved:
                break
        return local_pushes

    meas_a_live = measure_character_capsules(scene, arm_obj, roles, view_layer=view_layer, build_bvh=True)
    meas_b_live = (
        measure_character_capsules(scene, partner_armature, partner_roles, view_layer=view_layer, build_bvh=True)
        if (partner_armature is not None and partner_armature != arm_obj and partner_roles)
        else None
    )
    ha_clasp = shared_hand_link[0] if shared_hand_link else None
    hb_clasp = shared_hand_link[1] if shared_hand_link else None
    if _resolve_actor_arms(arm_obj, roles, exempt_set, meas_a_live, meas_b_live, ha_clasp):
        if view_layer is not None:
            view_layer.update()
        _refresh_live_segments(arm_obj, roles, meas_a_live, ("arm_l", "forearm_l", "hand_l", "arm_r", "forearm_r", "hand_r"))

    if partner_armature is not None and partner_armature != arm_obj and partner_roles and meas_b_live is not None:
        if _resolve_actor_arms(partner_armature, partner_roles, set(), meas_b_live, meas_a_live, hb_clasp):
            if view_layer is not None:
                view_layer.update()
            _refresh_live_segments(partner_armature, partner_roles, meas_b_live, ("arm_l", "forearm_l", "hand_l", "arm_r", "forearm_r", "hand_r"))

        # Step C: If thick-character separation shifted partner on a shared_hand_link pose, re-lock clasp if reachable!
        if shared_hand_link and partner_shifted_mm > 1.0:
            side_a = "Left" if ha_clasp == "hand_l" else "Right"
            side_b = "Left" if hb_clasp == "hand_l" else "Right"
            ba, bb = roles.get(f"{side_a}Hand"), partner_roles.get(f"{side_b}Hand")
            if ba and bb and ba in arm_obj.pose.bones and bb in partner_armature.pose.bones:
                pa_w = arm_obj.matrix_world @ arm_obj.pose.bones[ba].head
                pb_w = partner_armature.matrix_world @ partner_armature.pose.bones[bb].head
                mid = (pa_w + pb_w) * 0.5
                _solve_live_2bone_arm_ik(arm_obj, roles, side_a, mid, view_layer=view_layer)
                _solve_live_2bone_arm_ik(partner_armature, partner_roles, side_b, mid, view_layer=view_layer)
                _refresh_live_segments(arm_obj, roles, meas_a_live, ("arm_l", "forearm_l", "hand_l", "arm_r", "forearm_r", "hand_r"))
                _refresh_live_segments(partner_armature, partner_roles, meas_b_live, ("arm_l", "forearm_l", "hand_l", "arm_r", "forearm_r", "hand_r"))

    # Also check leg-vs-leg crossing push-out (shin-vs-shin AND shin-vs-opposite-thigh on bulky/curvy thighs!)
    if scope in ("FULL", "LOWER"):
        caps_l = meas_a_live["capsules"]
        for pair_a, pair_b, move_sides in (
            ("shin_l", "shin_r", (("Left", 1.0), ("Right", -1.0))),
            ("shin_l", "thigh_r", (("Left", 1.0),)),
            ("shin_r", "thigh_l", (("Right", -1.0),)),
        ):
            if frozenset((pair_a, pair_b)) in exempt_set or pair_a not in caps_l or pair_b not in caps_l:
                continue
            la0, la1, lra = caps_l[pair_a]
            ra0, ra1, rra = caps_l[pair_b]
            d_sh, _pa, _pb = _closest_pts_seg_seg(la0, la1, ra0, ra1)
            pen_sh = (lra + rra + 0.008) - d_sh
            if pen_sh > 0.012:
                ang = _clamp(math.degrees(pen_sh / max(0.35, float(np.linalg.norm(la1 - la0)))) * 0.85, 3.0, 22.0)
                for s_side, sgn in move_sides:
                    ul = roles.get(f"{s_side}UpperLeg")
                    if ul and ul in arm_obj.pose.bones:
                        pb_u = arm_obj.pose.bones[ul]
                        w_cur = (mw_rot @ pb_u.matrix.to_3x3()).normalized()
                        rot_out = Quaternion(fwd_w, math.radians(-sgn * ang)).to_matrix()
                        _write_bone_world_rot(arm_obj, ul, (rot_out @ w_cur).normalized(), view_layer=view_layer)
                        pushes += 1
                if view_layer is not None:
                    view_layer.update()
                _refresh_live_segments(arm_obj, roles, meas_a_live, ("thigh_l", "shin_l", "thigh_r", "shin_r"))

    post = audit_armature_collisions(
        scene, arm_obj, roles,
        partner_armature=partner_armature, partner_roles=partner_roles,
        exempt_pairs=exempt_pairs, shared_hand_link=shared_hand_link,
        view_layer=view_layer,
        precomputed_meas_a=meas_a_live,
        precomputed_meas_b=meas_b_live,
    )
    return {
        "pushes": pushes,
        "partner_shifted_mm": partner_shifted_mm,
        "remaining_collisions": post["total_collision_count"],
        "max_penetration_mm": post["max_penetration_mm"],
    }


def _map_canonical_limits_to_local(a_mat: Matrix, lim_deg: tuple[float, float, float, float, float, float]):
    """Map canonical (X,Y,Z) limits onto bone-local (X,Y,Z) axes + canon->local axis letter map when |dot| >= 0.70."""
    canon_lims = ((lim_deg[0], lim_deg[1]), (lim_deg[2], lim_deg[3]), (lim_deg[4], lim_deg[5]))
    ax_letters = ("X", "Y", "Z")
    local_lims: list[tuple[float, float]] = []
    canon_to_local: dict[int, str] = {}
    for col_i in range(3):
        col = [float(a_mat[row_j][col_i]) for row_j in range(3)]
        best_j = max(range(3), key=lambda j: abs(col[j]))
        dot = col[best_j]
        if abs(dot) < 0.70 or best_j in canon_to_local:
            return None, None
        canon_to_local[best_j] = ax_letters[col_i]
        lo, hi = canon_lims[best_j]
        local_lims.append((lo, hi) if dot > 0.0 else (-hi, -lo))
    return local_lims, canon_to_local


def set_rom_constraints_muted(arm_obj, muted: bool) -> None:
    """Temporarily mute/unmute ``Angelo_PoseROM`` constraints while solving IK or writing bone poses."""
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return
    for pb in arm_obj.pose.bones:
        for c in pb.constraints:
            if c.name == CONSTRAINT_NAME:
                c.mute = bool(muted)


def install_pose_rom_constraints(arm_obj, roles: dict[str, str] | None = None) -> dict[str, Any]:
    """Install strictly namespaced ``Angelo_PoseROM`` LIMIT_ROTATION & IK limits on mapped humanoid bones."""
    from .pose_bank_apply import _facing_rot_z, resolve_armature_roles

    if not roles:
        roles, forward = resolve_armature_roles(arm_obj)
    else:
        _, forward = resolve_armature_roles(arm_obj)
    if not roles:
        return {"installed": 0, "bones": []}

    mw_rot = arm_obj.matrix_world.to_3x3().normalized()
    forward_w = (mw_rot @ forward).normalized()
    r_face = _facing_rot_z(forward_w)
    r_face_inv = r_face.inverted()
    rest_align = _rest_align_map(arm_obj, roles, r_face)
    has_uc = "UpperChest" in roles

    installed_bones: list[str] = []
    for rname, lim_deg in _CONSTRAINT_ROM_DEG.items():
        bn = roles.get(rname)
        if not bn or bn not in arm_obj.pose.bones or rname not in rest_align:
            continue
        pb = arm_obj.pose.bones[bn]
        rb = arm_obj.data.bones[bn]
        r_rest_w = (mw_rot @ rb.matrix_local.to_3x3()).normalized()
        a_mat = (r_face_inv @ rest_align[rname] @ r_rest_w).normalized()
        eff_lim = (-58.0, 72.0, -42.0, 42.0, -68.0, 68.0) if (rname == "Chest" and not has_uc) else lim_deg
        mapped, c2l = _map_canonical_limits_to_local(a_mat, eff_lim)
        if mapped is None or c2l is None:
            continue

        # Remove any stale Angelo_PoseROM before recreating cleanly (idempotent)
        for c in list(pb.constraints):
            if c.name == CONSTRAINT_NAME:
                pb.constraints.remove(c)

        con = pb.constraints.new("LIMIT_ROTATION")
        con.name = CONSTRAINT_NAME
        con.owner_space = "LOCAL"
        # Match Blender Euler order (outermost = last letter) so flexion & pronation never spill into valgus!
        if hasattr(con, "euler_order"):
            if rname in ("LeftLowerArm", "RightLowerArm", "LeftLowerLeg", "RightLowerLeg"):
                con.euler_order = c2l[2] + c2l[1] + c2l[0]  # R_hinge @ R_valgus @ R_twist
            elif rname in ("LeftHand", "RightHand"):
                con.euler_order = c2l[2] + c2l[0] + c2l[1]  # R_flex @ R_dev @ R_twist
            else:
                con.euler_order = c2l[0] + c2l[1] + c2l[2]  # R_yaw @ R_roll @ R_pitch
        con.use_transform_limit = True
        con.use_limit_x = True
        con.use_limit_y = True
        con.use_limit_z = True
        con.min_x, con.max_x = math.radians(mapped[0][0]), math.radians(mapped[0][1])
        con.min_y, con.max_y = math.radians(mapped[1][0]), math.radians(mapped[1][1])
        con.min_z, con.max_z = math.radians(mapped[2][0]), math.radians(mapped[2][1])

        # Mirror limits onto Blender's native PoseBone IK limits for IK chains
        pb.use_ik_limit_x = True
        pb.use_ik_limit_y = True
        pb.use_ik_limit_z = True
        pb.ik_min_x, pb.ik_max_x = con.min_x, con.max_x
        pb.ik_min_y, pb.ik_max_y = con.min_y, con.max_y
        pb.ik_min_z, pb.ik_max_z = con.min_z, con.max_z
        installed_bones.append(bn)

    arm_obj[ROM_BONES_PROP] = ",".join(installed_bones)
    return {"installed": len(installed_bones), "bones": installed_bones}


def remove_pose_rom_constraints(arm_obj) -> dict[str, Any]:
    """Remove ONLY Angelo's ``Angelo_PoseROM`` constraints & recorded IK limits (leaves user constraints intact)."""
    recorded = set(str(arm_obj.get(ROM_BONES_PROP) or "").split(",")) - {""}
    removed = 0
    for pb in arm_obj.pose.bones:
        had_ours = False
        for c in list(pb.constraints):
            if c.name == CONSTRAINT_NAME:
                pb.constraints.remove(c)
                removed += 1
                had_ours = True
        if had_ours or pb.name in recorded:
            pb.use_ik_limit_x = False
            pb.use_ik_limit_y = False
            pb.use_ik_limit_z = False
    if ROM_BONES_PROP in arm_obj:
        del arm_obj[ROM_BONES_PROP]
    return {"removed": removed}


def count_pose_rom_constraints(arm_obj) -> int:
    return sum(1 for pb in arm_obj.pose.bones for c in pb.constraints if c.name == CONSTRAINT_NAME)
