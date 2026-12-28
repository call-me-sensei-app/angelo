# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Automated Game-Ready Corrective-Bone Builder: surface BVH placement, donor-only carving & exact REMOVE."""

from __future__ import annotations

import hashlib
import json
import math

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from .drivers import install_corrective_drivers
from .hierarchy import (
    TAG_META,
    TAG_ROLE,
    TAG_TOPO_HASH,
    TAG_WEIGHT_SNAP,
    _enter_edit_mode,
    _exit_edit_mode,
    compute_body_frame,
    detect_hinge_bend_direction,
    driver_bone_name,
    ensure_reader_bone,
    find_existing_twist_chain,
    insert_before_side_suffix,
    read_bone_meta,
    resolve_org_or_role_bone,
    rest_matrix_hash,
    safe_role_map,
    write_bone_meta,
)
from .ramp_math import (
    MIN_PRUNE_WEIGHT,
    chain_aware_cap_weights,
    compute_corrective_carve_weights,
    v_add,
    v_cross,
    v_dot,
    v_len,
    v_norm,
    v_scale,
    v_sub,
)

ALL_ANATOMICAL_PRESETS = (
    "ELBOW",
    "KNEE",
    "WRIST",
    "HIP_GLUTE",
    "HIP_FRONT_CROTCH",
    "SHOULDER_DELTOID",
    "SHOULDER_AXILLA",
)


def _mesh_in_arm_space(mesh_obj, arm_obj):
    """Return ``(verts_arm, normals_arm, edges, bvh_arm)`` for ``mesh_obj`` in ``arm_obj`` rest space."""
    to_arm = arm_obj.matrix_world.inverted_safe() @ mesh_obj.matrix_world
    rot3 = to_arm.to_3x3()
    try:
        nrm_mat = rot3.inverted_safe().transposed()
    except Exception:
        nrm_mat = rot3

    mesh = mesh_obj.data
    verts = [tuple(to_arm @ v.co) for v in mesh.vertices]
    normals = []
    for v in mesh.vertices:
        nv = nrm_mat @ v.normal
        normals.append(tuple(nv.normalized()) if nv.length > 1e-8 else (0.0, 0.0, 1.0))
    edges = [(e.vertices[0], e.vertices[1]) for e in mesh.edges]

    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.transform(bm, matrix=to_arm, verts=bm.verts)
    bm.verts.ensure_lookup_table()
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bvh = BVHTree.FromBMesh(bm)
    bm.free()
    return verts, normals, edges, bvh


def _estimate_joint_radius(verts, center, axis_hat, seg_len, candidate_verts=None):
    """Median radial distance of vertices within ``±0.15 * seg_len`` axially of ``center`` (unit-agnostic).

    Prefers ``candidate_verts`` (vertices weighted to donor/proximal/distal) when >= 4 samples lie in the band,
    so neighboring limbs or torso geometry never skew joint radius estimates.
    """
    band = max(0.15 * seg_len, 1e-4)

    def _collect(pts):
        rads = []
        for p in pts:
            rel = v_sub(p, center)
            along = v_dot(rel, axis_hat)
            if abs(along) <= band:
                perp = v_sub(rel, v_scale(axis_hat, along))
                r = v_len(perp)
                if 1e-5 * max(seg_len, 1e-3) < r < seg_len * 1.2:
                    rads.append(r)
        return rads

    if candidate_verts:
        rads = _collect(candidate_verts)
        if len(rads) >= 4:
            rads.sort()
            return float(rads[len(rads) // 2])
    rads = _collect(verts)
    if not rads:
        return max(0.14 * seg_len, 1e-4)
    rads.sort()
    return float(rads[len(rads) // 2])


def _raycast_surface_anchor(bvhs, origin, direction, fallback_radius):
    """Cast ray from joint ``origin`` along ``direction`` across ALL bound mesh BVHs (nearest hit wins)."""
    o = Vector(origin)
    d = Vector(v_norm(direction))
    max_d = max(fallback_radius * 4.0, 1e-3)
    eps = max(fallback_radius * 1e-3, 1e-5)
    bvh_list = bvhs if isinstance(bvhs, (list, tuple)) else ([bvhs] if bvhs is not None else [])
    best_out = None
    best_in = None
    for bvh in bvh_list:
        if bvh is None:
            continue
        loc, nrm, _idx, dist = bvh.ray_cast(o + d * eps, d, max_d)
        if loc is not None and dist > eps:
            if best_out is None or dist < best_out[2]:
                nv = nrm.normalized() if nrm.length > 1e-8 else d
                if nv.dot(d) < 0.0:
                    nv = -nv
                best_out = (tuple(loc), tuple(nv), float(dist))
        far = o + d * max_d
        loc2, nrm2, _idx2, _d2 = bvh.ray_cast(far, -d, max_d * 1.5)
        if loc2 is not None:
            d_in = float((loc2 - o).length)
            if best_in is None or d_in < best_in[2]:
                nv = nrm2.normalized() if nrm2.length > 1e-8 else d
                if nv.dot(d) < 0.0:
                    nv = -nv
                best_in = (tuple(loc2), tuple(nv), d_in)
    if best_out is not None:
        return best_out
    if best_in is not None:
        return best_in
    return v_add(origin, v_scale(tuple(d), fallback_radius)), tuple(d), float(fallback_radius)


def _node_at_end(arm_obj, seg_bone_name, end="PROXIMAL"):
    """Return the deform bone in ``seg_bone_name``'s twist chain sitting at u=0 (PROXIMAL) or u=1 (DISTAL)."""
    info = find_existing_twist_chain(arm_obj, seg_bone_name)
    bones = info.get("bones") or [seg_bone_name]
    return bones[0] if end == "PROXIMAL" else bones[-1]


def _vec_to_bone_local(arm_obj, bone_name, vec_arm):
    """Convert unit direction ``vec_arm`` in armature space into ``bone_name``'s rest local frame."""
    rot = arm_obj.data.bones[bone_name].matrix_local.to_3x3().normalized()
    loc = rot.transposed() @ Vector(vec_arm)
    return v_norm((float(loc.x), float(loc.y), float(loc.z)))


def _make_corr_name(preset_tag, side, naming="AUTO"):
    if not side:
        return f"corr_{preset_tag}"
    s_lo = side.lower()
    if str(naming or "AUTO").upper() == "UE5":
        return f"corr_{preset_tag}_{s_lo}"
    return f"corr_{preset_tag}.{side.upper()}"


def _make_safe_corr_name(arm_obj, base_name, preset, sub, side):
    """Avoid clobbering untagged user bones or other presets; keep Blender L/R side suffix at the end."""
    bones = arm_obj.data.bones
    cand = base_name
    for attempt in range(32):
        existing = bones.get(cand)
        if existing is None:
            return cand
        if existing.get(TAG_ROLE) == "corrective":
            emeta = read_bone_meta(existing) or {}
            if preset == "CUSTOM" and emeta.get("preset") == "CUSTOM":
                return cand
            if (
                emeta.get("preset") == preset
                and emeta.get("sub") == sub
                and emeta.get("side") == side
            ):
                return cand
        if preset == "CUSTOM" and attempt == 0:
            raise ValueError(
                f"CUSTOM corrective bone name {base_name!r} collides with existing bone in {arm_obj.name!r}; "
                "choose a distinct name."
            )
        tag = "_tc" if attempt == 0 else f"_tc{attempt + 1}"
        cand = insert_before_side_suffix(base_name, tag)
    return cand


def _plan_preset_items(arm_obj, roles, body_frame, preset, side, strength, naming="AUTO", plan_warnings=None):
    """Build exact anatomical corrective specifications for ``(preset, side)`` without touching scene data."""
    side_prefix = "Left" if side == "L" else "Right"
    lat_side = body_frame["lat"] if side == "L" else v_scale(body_frame["lat"], -1.0)
    up = body_frame["up"]
    fwd = body_frame["forward"]
    bones = arm_obj.data.bones
    items = []

    def _r(role_base):
        r = role_base if role_base in ("Hips", "Chest", "UpperChest") else (side_prefix + role_base)
        bn = roles.get(r)
        return bn if bn and bn in bones else None

    if preset == "ELBOW":
        p_def, c_def = _r("UpperArm"), _r("LowerArm")
        if not (p_def and c_def):
            return []
        p_org, c_org = resolve_org_or_role_bone(arm_obj, p_def), resolve_org_or_role_bone(arm_obj, c_def)
        n_arm, k_arm, beta_rest, _ = detect_hinge_bend_direction(arm_obj, p_org, c_org, fwd, body_frame)
        a0 = max(0.05, math.radians(30.0) - beta_rest)
        a1 = max(a0 + 0.25, math.radians(120.0) - beta_rest)
        # Outer olecranon cap: parent = forearm node at u=0; Inner crease: parent = upper_arm node at u=1
        items.append({
            "preset": "ELBOW", "sub": "elbow_out", "side": side,
            "bone": _make_corr_name("elbow_out", side, naming),
            "donor": _node_at_end(arm_obj, c_def, "PROXIMAL"), "end": "PROXIMAL",
            "proximal": p_org, "distal": c_org,
            "origin": tuple(bones[c_def].head_local),
            "ray_dir": v_scale(n_arm, -1.0),
            "push_dir": v_scale(n_arm, -1.0),
            "k_arm": k_arm, "n_arm": n_arm,
            "trigger_kind": "PLANAR", "a0_rad": a0, "a1_rad": a1,
            "push_r": 0.18 * strength, "scale_xz": 0.0, "out_of_plane": False,
        })
        items.append({
            "preset": "ELBOW", "sub": "elbow_in", "side": side,
            "bone": _make_corr_name("elbow_in", side, naming),
            "donor": _node_at_end(arm_obj, p_def, "DISTAL"), "end": "DISTAL",
            "proximal": p_org, "distal": c_org,
            "origin": tuple(bones[c_def].head_local),
            "ray_dir": n_arm,
            "push_dir": None,  # Use surface normal outward
            "k_arm": k_arm, "n_arm": n_arm,
            "trigger_kind": "PLANAR", "a0_rad": a0, "a1_rad": a1,
            "push_r": 0.10 * strength, "scale_xz": 0.08 * strength, "out_of_plane": False,
        })

    elif preset == "KNEE":
        p_def, c_def = _r("UpperLeg"), _r("LowerLeg")
        if not (p_def and c_def):
            return []
        p_org, c_org = resolve_org_or_role_bone(arm_obj, p_def), resolve_org_or_role_bone(arm_obj, c_def)
        n_arm, k_arm, beta_rest, _ = detect_hinge_bend_direction(arm_obj, p_org, c_org, v_scale(fwd, -1.0), body_frame)
        a0 = max(0.05, math.radians(30.0) - beta_rest)
        a1 = max(a0 + 0.25, math.radians(120.0) - beta_rest)
        items.append({
            "preset": "KNEE", "sub": "knee_out", "side": side,
            "bone": _make_corr_name("knee_out", side, naming),
            "donor": _node_at_end(arm_obj, p_def, "DISTAL"), "end": "DISTAL",
            "proximal": p_org, "distal": c_org,
            "origin": tuple(bones[c_def].head_local),
            "ray_dir": v_scale(n_arm, -1.0),
            "push_dir": v_scale(n_arm, -1.0),
            "k_arm": k_arm, "n_arm": n_arm,
            "trigger_kind": "PLANAR", "a0_rad": a0, "a1_rad": a1,
            "push_r": 0.15 * strength, "scale_xz": 0.0, "out_of_plane": False,
        })
        items.append({
            "preset": "KNEE", "sub": "knee_in", "side": side,
            "bone": _make_corr_name("knee_in", side, naming),
            "donor": _node_at_end(arm_obj, c_def, "PROXIMAL"), "end": "PROXIMAL",
            "proximal": p_org, "distal": c_org,
            "origin": tuple(bones[c_def].head_local),
            "ray_dir": n_arm,
            "push_dir": None,
            "k_arm": k_arm, "n_arm": n_arm,
            "trigger_kind": "PLANAR", "a0_rad": a0, "a1_rad": a1,
            "push_r": 0.10 * strength, "scale_xz": 0.05 * strength, "out_of_plane": False,
        })

    elif preset == "WRIST":
        p_def, c_def = _r("LowerArm"), _r("Hand")
        if not (p_def and c_def):
            return []
        last_fore = _node_at_end(arm_obj, p_def, "DISTAL")
        p_org = resolve_org_or_role_bone(arm_obj, p_def)
        c_org = resolve_org_or_role_bone(arm_obj, c_def)
        # Use p_org as proximal reference so wrist drivers read hand relative to forearm directly (no twist-parented reader!)
        n_arm, k_arm, beta_rest, _ = detect_hinge_bend_direction(arm_obj, p_org, c_org, v_scale(up, -1.0), body_frame)
        a0 = max(0.05, math.radians(25.0) - beta_rest)
        a1 = max(a0 + 0.2, math.radians(75.0) - beta_rest)
        for sub, sign in (("wrist_palmar", 1.0), ("wrist_dorsal", -1.0)):
            n_dir = v_scale(n_arm, sign)
            k_dir = v_scale(k_arm, sign)
            items.append({
                "preset": "WRIST", "sub": sub, "side": side,
                "bone": _make_corr_name(sub, side, naming),
                "donor": last_fore, "end": "DISTAL",
                "proximal": p_org, "distal": c_org,
                "origin": tuple(bones[c_def].head_local),
                "ray_dir": v_scale(n_dir, -1.0),
                "push_dir": v_scale(n_dir, -1.0),
                "k_arm": k_dir, "n_arm": n_dir,
                "trigger_kind": "PLANAR", "a0_rad": a0, "a1_rad": a1,
                "push_r": 0.10 * strength, "scale_xz": 0.0, "out_of_plane": False,
            })

    elif preset in ("HIP_GLUTE", "HIP_FRONT_CROTCH"):
        p_def, c_def = _r("Hips"), _r("UpperLeg")
        if not (p_def and c_def):
            return []
        p_org, c_org = resolve_org_or_role_bone(arm_obj, p_def), resolve_org_or_role_bone(arm_obj, c_def)
        b_dir = v_norm(v_sub(tuple(bones[c_org].tail_local), tuple(bones[c_org].head_local)))
        # Sagittal flexion direction (thigh swinging forward toward fwd)
        n_perp = v_sub(fwd, v_scale(b_dir, v_dot(fwd, b_dir)))
        n_arm = v_norm(n_perp, fwd)
        k_arm = v_norm(v_cross(b_dir, n_arm))
        if preset == "HIP_GLUTE":
            # Posterior-inferior glute volume anchor
            tilt = math.radians(15.0)
            glute_dir = v_norm(v_add(v_scale(fwd, -math.cos(tilt)), v_scale(up, -math.sin(tilt))))
            items.append({
                "preset": "HIP_GLUTE", "sub": "hip_glute", "side": side,
                "bone": _make_corr_name("hip_glute", side, naming),
                "donor": p_def,
                "proximal": p_org, "distal": c_org,
                "origin": tuple(bones[c_def].head_local),
                "ray_dir": glute_dir,
                "push_dir": glute_dir,
                "k_arm": k_arm, "n_arm": n_arm,
                "trigger_kind": "PLANAR",
                "a0_rad": math.radians(20.0), "a1_rad": math.radians(100.0),
                "push_r": 0.20 * strength, "scale_xz": 0.06 * strength, "out_of_plane": True,
            })
        else:
            # Anterior hip / groin crease on proximal thigh node
            front_dir = v_norm(v_add(v_scale(fwd, 0.85), v_scale(lat_side, -0.35)))
            items.append({
                "preset": "HIP_FRONT_CROTCH", "sub": "hip_front", "side": side,
                "bone": _make_corr_name("hip_front", side, naming),
                "donor": _node_at_end(arm_obj, c_def, "PROXIMAL"), "end": "PROXIMAL",
                "proximal": p_org, "distal": c_org,
                "origin": tuple(bones[c_def].head_local),
                "ray_dir": front_dir,
                "push_dir": None,  # Outward surface normal
                "k_arm": k_arm, "n_arm": n_arm,
                "trigger_kind": "PLANAR",
                "a0_rad": math.radians(30.0), "a1_rad": math.radians(110.0),
                "push_r": 0.12 * strength, "scale_xz": 0.04 * strength, "out_of_plane": True,
            })

    elif preset in ("SHOULDER_DELTOID", "SHOULDER_AXILLA"):
        ua_def = _r("UpperArm")
        if not ua_def:
            return []
        ua_org = resolve_org_or_role_bone(arm_obj, ua_def)
        b_dir = v_norm(v_sub(tuple(bones[ua_org].tail_local), tuple(bones[ua_org].head_local)))
        # Target direction for arm elevation: straight up (+up)
        # Ensure rest angle to +up is large enough for strict rest identity (angle > outer_rad)
        cos_rest = max(-1.0, min(1.0, v_dot(b_dir, up)))
        rest_angle = math.acos(cos_rest)
        if rest_angle < math.radians(28.0):
            if plan_warnings is not None:
                plan_warnings.append(
                    f"Skipped {preset} ({side}): upper arm rest angle to +up is {math.degrees(rest_angle):.1f} deg (< 28 deg); "
                    "rest identity cannot be guaranteed."
                )
            return []
        if preset == "SHOULDER_DELTOID":
            clav = _r("Shoulder") or _r("UpperChest") or _r("Chest")
            if not clav:
                return []
            clav_org = resolve_org_or_role_bone(arm_obj, clav)
            # Trigger cone centered near +up: outer/inner adapted safely below rest_angle
            outer = min(math.radians(65.0), max(math.radians(20.0), rest_angle - math.radians(15.0)))
            inner = max(math.radians(5.0), outer - math.radians(40.0))
            delt_dir = v_norm(v_add(v_scale(up, 0.75), v_scale(lat_side, 0.65)))
            k_arm = v_norm(v_cross(b_dir, up), fwd)
            items.append({
                "preset": "SHOULDER_DELTOID", "sub": "deltoid", "side": side,
                "bone": _make_corr_name("deltoid", side, naming),
                "donor": clav,
                "proximal": clav_org, "distal": ua_org,
                "origin": tuple(bones[ua_def].head_local),
                "ray_dir": delt_dir,
                "push_dir": delt_dir,
                "k_arm": k_arm, "n_arm": up,
                "trigger_kind": "CONE", "target_arm": up,
                "outer_rad": outer, "inner_rad": inner,
                "push_r": 0.18 * strength, "scale_xz": 0.05 * strength,
            })
        else:
            chest = _r("UpperChest") or _r("Chest") or _r("Spine")
            if not chest:
                return []
            chest_org = resolve_org_or_role_bone(arm_obj, chest)
            outer = min(math.radians(55.0), max(math.radians(18.0), rest_angle - math.radians(18.0)))
            inner = max(math.radians(5.0), outer - math.radians(35.0))
            ax_dir = v_norm(v_add(v_scale(up, -0.55), v_scale(lat_side, 0.80)))
            k_arm = v_norm(v_cross(b_dir, up), fwd)
            items.append({
                "preset": "SHOULDER_AXILLA", "sub": "axilla", "side": side,
                "bone": _make_corr_name("axilla", side, naming),
                "donor": chest,
                "proximal": chest_org, "distal": ua_org,
                "origin": tuple(bones[ua_def].head_local),
                "ray_dir": ax_dir,
                "push_dir": None,  # Outward normal
                "k_arm": k_arm, "n_arm": up,
                "trigger_kind": "CONE", "target_arm": up,
                "outer_rad": outer, "inner_rad": inner,
                "push_r": 0.12 * strength, "scale_xz": 0.0,
            })

    return items


def _plan_custom_item(arm_obj, custom_cfg, strength):
    bones = arm_obj.data.bones
    parent_b = str(custom_cfg["parent"])
    prox_b = str(custom_cfg["proximal"])
    dist_b = str(custom_cfg["distal"])
    for bn in (parent_b, prox_b, dist_b):
        if bn not in bones:
            raise ValueError(f"CUSTOM corrective bone reference {bn!r} not found in armature {arm_obj.name!r}")

    b_dir = v_norm(v_sub(tuple(bones[dist_b].tail_local), tuple(bones[dist_b].head_local)))
    if custom_cfg.get("use_current_pose") and dist_b in arm_obj.pose.bones:
        pb_d = arm_obj.pose.bones[dist_b]
        pb_p = arm_obj.pose.bones[prox_b]
        rel_m = pb_p.matrix.inverted_safe() @ pb_d.matrix
        rel_rest = bones[prox_b].matrix_local.inverted_safe() @ bones[dist_b].matrix_local
        delta_m = rel_rest.inverted_safe() @ rel_m
        t_loc = delta_m.to_3x3() @ Vector((0.0, 1.0, 0.0))
        t_arm = tuple(bones[dist_b].matrix_local.to_3x3().normalized() @ t_loc.normalized())
    elif custom_cfg.get("trigger_vector"):
        t_arm = v_norm(tuple(float(c) for c in custom_cfg["trigger_vector"]))
    else:
        raise ValueError("CUSTOM corrective requires trigger_vector or use_current_pose=True")

    outer_rad = math.radians(float(custom_cfg.get("outer_deg", 25.0)))
    inner_rad = math.radians(float(custom_cfg.get("inner_deg", 90.0)))
    if inner_rad >= outer_rad:
        # Schema defaults (outer_deg=25, inner_deg=90) are flexion bend angles; convert to cone angles from target
        outer_rad, inner_rad = max(outer_rad, inner_rad), min(outer_rad, inner_rad)
    # Clamp outer_rad below rest separation so rest identity holds strictly
    rest_sep = math.acos(max(-1.0, min(1.0, v_dot(b_dir, t_arm))))
    if rest_sep <= 0.15:
        raise ValueError("CUSTOM trigger_vector is too close to rest pose direction (< 9 deg); rest identity would fail")
    outer_rad = min(outer_rad, rest_sep - 0.08)
    inner_rad = min(inner_rad, max(0.05, outer_rad - 0.12))

    push_dir = v_norm(tuple(float(c) for c in custom_cfg["push_direction"])) if custom_cfg.get("push_direction") else t_arm
    k_arm = v_norm(v_cross(b_dir, t_arm), (1.0, 0.0, 0.0))
    return [{
        "preset": "CUSTOM",
        "sub": "custom",
        "side": "",
        "bone": str(custom_cfg.get("name") or f"corr_{dist_b}"),
        "donor": parent_b,
        "proximal": prox_b,
        "distal": dist_b,
        "origin": tuple(bones[dist_b].head_local),
        "ray_dir": push_dir,
        "push_dir": push_dir,
        "k_arm": k_arm,
        "n_arm": t_arm,
        "trigger_kind": "CONE",
        "target_arm": t_arm,
        "outer_rad": outer_rad,
        "inner_rad": inner_rad,
        "push_r": float(custom_cfg.get("push", 0.15)) * strength,
        "scale_xz": float(custom_cfg.get("push_scale", 0.0)) * strength,
        "explicit_radius": custom_cfg.get("radius_m"),
    }]


def build_corrective_bones(
    view_layer,
    arm_obj,
    meshes,
    *,
    presets=("FULL_BODY",),
    sides=("L", "R"),
    strength=1.0,
    max_influences=4,
    naming="AUTO",
    custom=None,
):
    """Build anatomical game-ready corrective bones, native C drivers, and donor-only geodesic weights."""
    roles = safe_role_map(arm_obj)
    body_frame = compute_body_frame(arm_obj, roles)
    if body_frame.get("swapped_lr"):
        raise ValueError("L/R labels appear swapped relative to foot/toe facing direction; fix rig L/R labels first")

    expanded = []
    for pr in presets or ("FULL_BODY",):
        u = str(pr).upper()
        if u == "FULL_BODY":
            for ap in ALL_ANATOMICAL_PRESETS:
                if ap not in expanded:
                    expanded.append(ap)
        elif u not in expanded:
            expanded.append(u)

    side_list = ["L", "R"] if ("BOTH" in [s.upper() for s in sides] or not sides) else [s.upper() for s in sides]
    planned = []
    build_warnings = []
    for pr in expanded:
        if pr == "CUSTOM":
            if custom is None:
                raise ValueError("CUSTOM preset requires custom={parent, proximal, distal, ...}")
            planned.extend(_plan_custom_item(arm_obj, custom, float(strength)))
        else:
            for sfx in side_list:
                planned.extend(
                    _plan_preset_items(
                        arm_obj, roles, body_frame, pr, sfx, float(strength),
                        naming=naming, plan_warnings=build_warnings,
                    )
                )

    if not planned:
        raise ValueError("No eligible joints found on armature for requested corrective presets")

    # Resolve collision-safe corrective bone names before any armature mutation
    for item in planned:
        item["bone"] = _make_safe_corr_name(arm_obj, item["bone"], item["preset"], item["sub"], item["side"])

    # Precompute mesh data in armature space (once per mesh!)
    mesh_cache = [(_m, *_mesh_in_arm_space(_m, arm_obj)) for _m in (meshes or ())]
    all_verts = [v for (_m, vs, _ns, _es, _bvh) in mesh_cache for v in vs]
    all_bvhs = [bvh for (_m, _vs, _ns, _es, bvh) in mesh_cache if bvh is not None]

    # Cache twist chains once per build so carving doesn't rediscover chains per bone x mesh
    cached_chains = []
    for b in arm_obj.data.bones:
        if b.get(TAG_ROLE) == "twist":
            meta = read_bone_meta(b) or {}
            seg = meta.get("segment")
            if seg:
                info = find_existing_twist_chain(arm_obj, seg)
                if len(info["bones"]) >= 2 and info["bones"] not in cached_chains:
                    cached_chains.append(info["bones"])

    built = []
    for item in planned:
        dist_b = arm_obj.data.bones[item["distal"]]
        seg_vec = v_sub(tuple(dist_b.tail_local), tuple(dist_b.head_local))
        seg_len = max(v_len(seg_vec), 1e-4)
        seg_hat = v_norm(seg_vec)
        cand_verts = []
        joint_bones = {item["donor"], item["proximal"], item["distal"]}
        for mobj, vs_m, _ns_m, _es_m, _bvh_m in mesh_cache:
            gids = {mobj.vertex_groups[bn].index for bn in joint_bones if bn in mobj.vertex_groups}
            if not gids:
                continue
            for v in mobj.data.vertices:
                if any(g.group in gids and g.weight > 0.05 for g in v.groups):
                    cand_verts.append(vs_m[v.index])
        r_joint = float(
            item.get("explicit_radius")
            or _estimate_joint_radius(all_verts, item["origin"], seg_hat, seg_len, candidate_verts=cand_verts)
        )

        if all_bvhs:
            anchor, surf_nrm, _dist = _raycast_surface_anchor(all_bvhs, item["origin"], item["ray_dir"], r_joint)
        else:
            anchor = v_add(item["origin"], v_scale(v_norm(item["ray_dir"]), r_joint))
            surf_nrm = v_norm(item["ray_dir"])

        push_dir = v_norm(item["push_dir"]) if item.get("push_dir") is not None else v_norm(surf_nrm)
        head_pt = v_sub(anchor, v_scale(push_dir, 0.30 * r_joint))
        bone_len = max(0.45 * r_joint, 0.05 * seg_len, 1e-4)
        tail_pt = v_add(head_pt, v_scale(push_dir, bone_len))
        push_m = float(item["push_r"]) * r_joint

        # Ensure reader bone when distal's Blender parent is not proximal
        read_bone = item["distal"]
        reader_created = None
        reader_name = f"TC_READ_{item['bone']}"
        reader_existed = reader_name in arm_obj.data.bones
        bone_existed = item["bone"] in arm_obj.data.bones
        try:
            if dist_b.parent is None or dist_b.parent.name != item["proximal"]:
                reader_created = ensure_reader_bone(
                    view_layer, arm_obj, item["proximal"], item["distal"], reader_name, owner="corrective",
                )
                read_bone = reader_created

            # Create/update deform corrective bone parented to donor
            state = _enter_edit_mode(view_layer, arm_obj)
            try:
                eb = arm_obj.data.edit_bones
                donor_eb = eb.get(item["donor"])
                if donor_eb is None:
                    raise ValueError(f"Corrective donor bone {item['donor']!r} missing")
                cb = eb.get(item["bone"]) or eb.new(item["bone"])
                cb.head = Vector(head_pt)
                cb.tail = Vector(tail_pt)
                cb.align_roll(Vector(item["k_arm"]))
                cb.parent = donor_eb
                cb.use_connect = False
                cb.use_deform = True
                cb.bbone_segments = 1
            finally:
                _exit_edit_mode(view_layer, arm_obj, state)

            rest_deps = sorted({item["donor"], item["proximal"], item["distal"], read_bone})
            rhash = rest_matrix_hash(arm_obj, rest_deps)
            meta_payload = {
                "preset": item["preset"],
                "sub": item["sub"],
                "side": item["side"],
                "donor": item["donor"],
                "proximal": item["proximal"],
                "distal": item["distal"],
                "reader": reader_created,
                "rest_deps": rest_deps,
                "rest_hash": rhash,
            }
            if item.get("end"):
                meta_payload["end"] = item["end"]
            write_bone_meta(arm_obj.data.bones[item["bone"]], "corrective", meta_payload)

            # Express trigger vectors in read_bone's rest frame (roll-invariant!)
            driver_spec = {
                "bone": item["bone"],
                "read_bone": read_bone,
                "pose_probe_bone": item["distal"],
                "trigger_kind": item["trigger_kind"],
                "push_m": push_m,
                "scale_xz": float(item.get("scale_xz", 0.0)),
                "k_probe_local": _vec_to_bone_local(arm_obj, item["distal"], item["k_arm"]),
                "n_arm": item["n_arm"],
            }
            if item["trigger_kind"] == "PLANAR":
                n_c = _vec_to_bone_local(arm_obj, read_bone, item["n_arm"])
                # Project strictly to XZ of read_bone rest frame
                n_c = v_norm((n_c[0], 0.0, n_c[2]), (0.0, 0.0, 1.0))
                driver_spec["n_c"] = n_c
                driver_spec["a0_rad"] = item["a0_rad"]
                driver_spec["a1_rad"] = item["a1_rad"]
                driver_spec["probe_test_rad"] = 0.5 * (item["a0_rad"] + item["a1_rad"]) + 0.35 * (item["a1_rad"] - item["a0_rad"])
                if item.get("out_of_plane"):
                    driver_spec["out_of_plane_k"] = (n_c[2], 0.0, -n_c[0])
            else:
                t_c = _vec_to_bone_local(arm_obj, read_bone, item["target_arm"])
                driver_spec["t_c"] = t_c
                driver_spec["outer_rad"] = item["outer_rad"]
                driver_spec["inner_rad"] = item["inner_rad"]
                # Rotate toward target_arm to enter the active cone
                rest_sep = math.acos(max(-1.0, min(1.0, t_c[1])))
                driver_spec["probe_test_rad"] = max(0.2, rest_sep - item["inner_rad"])

            drv_out = install_corrective_drivers(view_layer, arm_obj, driver_spec)
        except Exception:
            # Roll back newly created corrective/reader bones & any partial drivers so rig stays clean
            if arm_obj.animation_data and arm_obj.animation_data.drivers:
                for fc in list(arm_obj.animation_data.drivers):
                    if driver_bone_name(fc.data_path) == item["bone"]:
                        arm_obj.animation_data.drivers.remove(fc)
            to_del = []
            if not bone_existed and item["bone"] in arm_obj.data.bones:
                to_del.append(item["bone"])
            if reader_created and not reader_existed and reader_created in arm_obj.data.bones:
                to_del.append(reader_created)
            if to_del:
                rstate = _enter_edit_mode(view_layer, arm_obj)
                try:
                    eb = arm_obj.data.edit_bones
                    for nm in to_del:
                        b = eb.get(nm)
                        if b is not None:
                            eb.remove(b)
                finally:
                    _exit_edit_mode(view_layer, arm_obj, rstate)
            raise

        # Donor-only localized geodesic weight carving on every bound mesh
        ax0 = seg_hat
        ax1 = v_norm(v_cross(push_dir, ax0), item["k_arm"])
        ax2 = v_norm(v_cross(ax0, ax1), push_dir)
        radii = (0.60 * r_joint, 0.80 * r_joint, 0.50 * r_joint)
        carved_verts_total = 0
        for mobj, verts_m, norms_m, edges_m, _bvh_m in mesh_cache:
            cnt_m, warn_m = _carve_donor_weights_on_mesh(
                mobj, arm_obj, item["bone"], item["donor"],
                verts_m, norms_m, edges_m, anchor, push_dir, (ax0, ax1, ax2), radii,
                max_influences=max_influences, chains=cached_chains,
            )
            carved_verts_total += cnt_m
            if warn_m:
                build_warnings.append(warn_m)

        built.append({
            "bone": item["bone"],
            "preset": item["preset"],
            "donor": item["donor"],
            "read_bone": read_bone,
            "joint_radius_m": round(r_joint, 4),
            "push_m": round(push_m, 4),
            "carved_vertices": carved_verts_total,
            "drivers": drv_out["drivers"],
            "probe": drv_out["probe"],
        })

    return built, build_warnings


def _carve_donor_weights_on_mesh(
    mesh_obj, arm_obj, corr_bone, donor_bone, verts, normals, edges, anchor, push_dir, axes, radii,
    *, max_influences=4, chains=None,
):
    """Carve corrective weights strictly from ``donor_bone`` (idempotent on re-run: folds existing corr back first)."""
    mesh = mesh_obj.data
    deform = {b.name for b in arm_obj.data.bones if b.use_deform}
    vg_donor = mesh_obj.vertex_groups.get(donor_bone)
    if vg_donor is None:
        return 0, f"Mesh {mesh_obj.name!r} has no vertex group for donor bone {donor_bone!r} (skipped {corr_bone!r})"
    vg_corr = mesh_obj.vertex_groups.get(corr_bone)

    # Fold any pre-existing corr_bone weights back onto donor_bone on the actual mesh so re-runs never leave stale weights!
    if vg_corr is not None:
        c_gid = vg_corr.index
        d_gid = vg_donor.index
        stale_vids = []
        for v in mesh.vertices:
            cw = next((g.weight for g in v.groups if g.group == c_gid), 0.0)
            if cw > 0.0:
                dw = next((g.weight for g in v.groups if g.group == d_gid), 0.0)
                vg_donor.add([v.index], min(1.0, dw + cw), "REPLACE")
                stale_vids.append(v.index)
        if stale_vids:
            vg_corr.remove(stale_vids)

    dg = {g.index: g.name for g in mesh_obj.vertex_groups if g.name in deform}
    vw = []
    donor_map = {}
    for v in mesh.vertices:
        row = {dg[g.group]: float(g.weight) for g in v.groups if g.group in dg and g.weight > 1e-7}
        vw.append(row)
        dw = row.get(donor_bone, 0.0)
        if dw > 1e-6:
            donor_map[v.index] = dw

    carve_phi = compute_corrective_carve_weights(
        verts, normals, edges, anchor, push_dir, axes, radii, donor_map, max_carve=0.85,
    )
    if not carve_phi:
        return 0, None

    # Snapshot original deform weights of vertices about to be modified (first edit only -> exact REMOVE round-trip)
    snapshot_mesh_weights(mesh_obj, arm_obj, vertex_indices=carve_phi.keys())

    if vg_corr is None:
        vg_corr = mesh_obj.vertex_groups.new(name=corr_bone)
        dg[vg_corr.index] = corr_bone
    name_to_vg = {g.name: g for g in mesh_obj.vertex_groups if g.name in deform}

    # Use cached twist chains if provided; otherwise collect once so chain-aware cap protects them
    if chains is None:
        chains = []
        for b in arm_obj.data.bones:
            if b.get(TAG_ROLE) == "twist":
                meta = read_bone_meta(b) or {}
                seg = meta.get("segment")
                if seg:
                    info = find_existing_twist_chain(arm_obj, seg)
                    if len(info["bones"]) >= 2 and info["bones"] not in chains:
                        chains.append(info["bones"])

    affected = 0
    for vi, phi in carve_phi.items():
        row = vw[vi]
        dw = row.get(donor_bone, 0.0)
        if dw <= 1e-6:
            continue
        # Respect max_influences: if already at cap, skip weak carve (< 0.2)
        if len(row) >= max_influences and phi < 0.20:
            continue
        wc = phi * dw
        if wc < MIN_PRUNE_WEIGHT:
            continue
        rem = dw - wc
        if rem < MIN_PRUNE_WEIGHT:
            wc = dw
            rem = 0.0
        row[corr_bone] = wc
        if rem > 0.0:
            row[donor_bone] = rem
        else:
            row.pop(donor_bone, None)
        capped = chain_aware_cap_weights(
            row, chains=chains, max_influences=max_influences, protected=(donor_bone, corr_bone),
        )
        # Apply only deform groups for this vertex (copy integer group IDs BEFORE mutating C MDeformWeight array!)
        cur_gids = [g.group for g in mesh.vertices[vi].groups]
        for gid in cur_gids:
            bn = dg.get(gid)
            if bn is not None and bn not in capped:
                name_to_vg[bn].remove([vi])
        for bn, w in capped.items():
            name_to_vg[bn].add([vi], float(w), "REPLACE")
        if corr_bone in capped:
            affected += 1
    return affected, None


def _mesh_topology_hash(mesh):
    n_v = len(mesh.vertices)
    n_e = len(mesh.edges)
    n_p = len(mesh.polygons)
    loop_sum = sum(p.loop_total for p in mesh.polygons)
    step = max(1, n_e // 128)
    sample = [(mesh.edges[i].vertices[0], mesh.edges[i].vertices[1]) for i in range(0, n_e, step)]
    return hashlib.sha256(f"{n_v}:{n_e}:{n_p}:{loop_sum}:{sample}".encode("ascii")).hexdigest()[:16]


def _read_mesh_snap(mesh_obj):
    """Read weight snapshot & topology hash from ``mesh_obj.data`` (falling back to legacy ``mesh_obj`` storage)."""
    data = mesh_obj.data
    if data is not None and TAG_WEIGHT_SNAP in data:
        return data.get(TAG_WEIGHT_SNAP), str(data.get(TAG_TOPO_HASH, ""))
    if TAG_WEIGHT_SNAP in mesh_obj:
        return mesh_obj.get(TAG_WEIGHT_SNAP), str(mesh_obj.get(TAG_TOPO_HASH, ""))
    return None, ""


def _clear_mesh_snap(mesh_obj):
    for holder in (mesh_obj.data, mesh_obj):
        if holder is None:
            continue
        if TAG_WEIGHT_SNAP in holder:
            del holder[TAG_WEIGHT_SNAP]
        if TAG_TOPO_HASH in holder:
            del holder[TAG_TOPO_HASH]


def snapshot_mesh_weights(mesh_obj, arm_obj_or_groups, vertex_indices=None):
    """Store exact per-vertex deform weight snapshot on ``mesh_obj.data`` before first modification so REMOVE restores identically.

    Preserves 5+ influences, unnormalized weights, and non-chain deform groups for every vertex written by
    BUILD_TWIST, ADOPT_TWIST, SMOOTH_RAMP, or BUILD_CORRECTIVES. Never overwrites already-snapshotted vertices.
    """
    mesh = mesh_obj.data
    if hasattr(arm_obj_or_groups, "data") and hasattr(arm_obj_or_groups.data, "bones"):
        deform = {b.name for b in arm_obj_or_groups.data.bones if b.use_deform}
        idx_to_name = {g.index: g.name for g in mesh_obj.vertex_groups if g.name in deform}
    else:
        gset = set(arm_obj_or_groups)
        idx_to_name = {g.index: g.name for g in mesh_obj.vertex_groups if g.name in gset}
    if not idx_to_name:
        return
    topo_h = _mesh_topology_hash(mesh)

    existing = {}
    raw, _ = _read_mesh_snap(mesh_obj)
    if raw:
        try:
            existing = json.loads(str(raw))
        except Exception:
            existing = {}

    # v2 format stores per-vertex exact deform rows {"v2": {"<vid>": [[gname, w], ...]}}
    snap_v2 = existing.get("v2", {})
    vids = (range(len(mesh.vertices)) if vertex_indices is None else vertex_indices)
    changed = False
    for vi in vids:
        key = str(int(vi))
        if key in snap_v2:
            continue  # Preserve original pre-op weights across repeated passes!
        v = mesh.vertices[int(vi)]
        pairs = [[idx_to_name[g.group], float(g.weight)] for g in v.groups if g.group in idx_to_name and g.weight > 0.0]
        snap_v2[key] = pairs
        changed = True

    if changed or TAG_TOPO_HASH not in mesh:
        mesh[TAG_TOPO_HASH] = topo_h
        mesh[TAG_WEIGHT_SNAP] = json.dumps({"v2": snap_v2}, separators=(",", ":"))
        # Clean legacy object-level duplicate if migrating to mesh.data
        if TAG_WEIGHT_SNAP in mesh_obj:
            del mesh_obj[TAG_WEIGHT_SNAP]
        if TAG_TOPO_HASH in mesh_obj:
            del mesh_obj[TAG_TOPO_HASH]


def remove_twist_and_correctives(view_layer, arm_obj, meshes, *, scope="ALL", force_merge_back=False, scene=None):
    """Reversible removal: atomic topology preflight -> drivers -> constraints -> fold/restore weights -> bones -> metadata.

    Refuses any untagged bone. Always discovers and cleans every mesh deformed by ``arm_obj`` in ``scene``
    in addition to ``meshes``.
    """
    from .hierarchy import find_skinned_meshes

    sc = str(scope or "ALL").upper()
    want_roles = {"twist", "corrective", "reader"} if sc == "ALL" else (
        {"twist", "reader"} if sc == "TWIST" else {"corrective", "reader"}
    )

    # Always include every mesh in scene referencing arm_obj via an Armature modifier
    all_meshes = list(meshes or ())
    seen_m = {m.name for m in all_meshes}
    if scene is not None:
        for m in find_skinned_meshes(scene, arm_obj):
            if m.name not in seen_m:
                all_meshes.append(m)
                seen_m.add(m.name)

    to_remove = []
    for b in arm_obj.data.bones:
        role = b.get(TAG_ROLE)
        if role not in want_roles:
            continue
        meta = read_bone_meta(b) or {}
        if role == "reader" and sc != "ALL":
            owner = meta.get("owner")
            if owner is not None:
                want_owner = "twist" if sc == "TWIST" else "corrective"
                if owner != want_owner:
                    continue
            else:
                if sc == "TWIST" and "_child" not in b.name:
                    continue
                if sc == "CORRECTIVES" and "_child" in b.name:
                    continue
        to_remove.append((b.name, role, meta))

    # Sort so correctives ALWAYS fold back into their donor (which may be a twist bone) BEFORE twist bones fold into segments!
    _role_order = {"corrective": 0, "twist": 1, "reader": 2}
    to_remove.sort(key=lambda item: (_role_order.get(item[1], 3), item[0]))
    rm_names = {nm for nm, _, _ in to_remove}

    surviving_corrs = []
    surviving_twists = []
    for b in arm_obj.data.bones:
        if b.name in rm_names:
            continue
        role = b.get(TAG_ROLE)
        if role == "corrective":
            cmeta = read_bone_meta(b) or {}
            surviving_corrs.append((b.name, cmeta.get("donor")))
        elif role == "twist":
            surviving_twists.append(b.name)

    will_restore_snap = (
        (sc == "ALL")
        or (sc == "TWIST")
        or (sc == "CORRECTIVES" and not surviving_twists)
    )

    # 0. ATOMIC TOPOLOGY PREFLIGHT before deleting any drivers, constraints, groups, or bones
    if will_restore_snap and not force_merge_back:
        checked_data = set()
        for mobj in all_meshes:
            if mobj.data is None or id(mobj.data) in checked_data:
                continue
            checked_data.add(id(mobj.data))
            raw, saved_topo = _read_mesh_snap(mobj)
            if raw is not None and saved_topo:
                cur_topo = _mesh_topology_hash(mobj.data)
                if cur_topo != saved_topo:
                    raise ValueError(
                        f"Mesh {mobj.name!r} topology changed since weight snapshot; "
                        "pass force_merge_back=True to fold weights without restoring snapshot"
                    )

    # 1. Remove drivers on targeted bones (uses safe parser for escaped bone names)
    removed_drivers = 0
    if arm_obj.animation_data and arm_obj.animation_data.drivers:
        for fc in list(arm_obj.animation_data.drivers):
            if driver_bone_name(fc.data_path) in rm_names:
                arm_obj.animation_data.drivers.remove(fc)
                removed_drivers += 1

    # 2. Remove constraints on targeted bones
    removed_constraints = 0
    for nm, _role, _meta in to_remove:
        pb = arm_obj.pose.bones.get(nm)
        if pb is not None:
            for con in list(pb.constraints):
                pb.constraints.remove(con)
                removed_constraints += 1

    # 3. Fold carved/twist weights back & restore exact pre-op snapshot across ALL skinned meshes
    restored_groups = 0
    removed_twist_seg = {nm: (meta.get("segment") or meta.get("donor")) for nm, role, meta in to_remove if role == "twist"}
    deform_all = {b.name for b in arm_obj.data.bones if b.use_deform}
    restored_mesh_data = set()
    for mobj in all_meshes:
        # First fold created bones back into their donor bone (once per shared mesh datablock, removing vg on each object)
        data_id = id(mobj.data) if mobj.data is not None else id(mobj)
        first_for_data = data_id not in restored_mesh_data
        for nm, role, meta in to_remove:
            if role not in ("twist", "corrective"):
                continue
            donor = meta.get("donor") or meta.get("segment")
            vg_src = mobj.vertex_groups.get(nm)
            if vg_src is None:
                continue
            if first_for_data and donor and donor != nm:
                vg_dst = mobj.vertex_groups.get(donor) or mobj.vertex_groups.new(name=donor)
                src_id = vg_src.index
                dst_id = vg_dst.index
                for v in mobj.data.vertices:
                    sw = next((g.weight for g in v.groups if g.group == src_id), 0.0)
                    if sw > 0.0:
                        dw = next((g.weight for g in v.groups if g.group == dst_id), 0.0)
                        vg_dst.add([v.index], min(1.0, dw + sw), "REPLACE")
            mobj.vertex_groups.remove(vg_src)
            restored_groups += 1

        # Restore exact per-vertex deform snapshot when topology matches (deduplicated per mesh datablock)
        raw, saved_topo = _read_mesh_snap(mobj)
        if first_for_data and will_restore_snap and raw is not None:
            cur_topo = _mesh_topology_hash(mobj.data)
            if not saved_topo or cur_topo == saved_topo:
                try:
                    snap_obj = json.loads(str(raw))
                except Exception:
                    snap_obj = {}
                if "v2" in snap_obj:
                    snap_v2 = snap_obj["v2"]
                    surv_map = {}
                    if sc == "TWIST" and surviving_corrs:
                        for cname, cdonor in surviving_corrs:
                            vg_c = mobj.vertex_groups.get(cname)
                            if vg_c is None:
                                continue
                            eff_donor = removed_twist_seg.get(cdonor, cdonor)
                            cid = vg_c.index
                            for v in mobj.data.vertices:
                                cw = next((g.weight for g in v.groups if g.group == cid), 0.0)
                                if cw > 0.0:
                                    surv_map.setdefault(v.index, []).append((cname, eff_donor, cw))
                    dg_now = {g.index: g.name for g in mobj.vertex_groups if g.name in deform_all}
                    vg_by_name = {g.name: g for g in mobj.vertex_groups}
                    for vkey, pairs in snap_v2.items():
                        vi = int(vkey)
                        if not (0 <= vi < len(mobj.data.vertices)):
                            continue
                        target_row = {}
                        for gname, w in pairs:
                            if gname not in rm_names:
                                target_row[gname] = float(w)
                        if vi in surv_map:
                            for cname, eff_donor, cw in surv_map[vi]:
                                if eff_donor and eff_donor in target_row:
                                    target_row[eff_donor] = max(0.0, target_row[eff_donor] - cw)
                                    if target_row[eff_donor] <= 1e-7:
                                        del target_row[eff_donor]
                                elif target_row and cw > 0.0:
                                    # Scale remaining weights proportionally so sum stays <= 1.0 when donor wasn't in snapshot
                                    cur_s = sum(target_row.values())
                                    if cur_s + cw > 1.0 + 1e-5 and cur_s > 1e-7:
                                        scale_f = max(0.0, (1.0 - cw) / cur_s)
                                        for k in list(target_row.keys()):
                                            target_row[k] *= scale_f
                                target_row[cname] = cw
                        # Replace deform groups on vertex vi only (copy integer group IDs BEFORE mutating C MDeformWeight array!)
                        cur_gids = [g.group for g in mobj.data.vertices[vi].groups]
                        for gid in cur_gids:
                            bn = dg_now.get(gid)
                            if bn is not None and bn not in target_row:
                                vg_by_name[bn].remove([vi])
                        for bn, w in target_row.items():
                            vg = vg_by_name.get(bn)
                            if vg is None:
                                vg = mobj.vertex_groups.new(name=bn)
                                vg_by_name[bn] = vg
                                dg_now[vg.index] = bn
                            vg.add([vi], float(w), "REPLACE")
                    restored_groups += 1
                elif "groups" in snap_obj:
                    all_vids = list(range(len(mobj.data.vertices)))
                    for gname, pairs in snap_obj["groups"].items():
                        vg = mobj.vertex_groups.get(gname) or mobj.vertex_groups.new(name=gname)
                        if all_vids:
                            vg.remove(all_vids)
                        for vi, w in pairs:
                            if 0 <= int(vi) < len(mobj.data.vertices):
                                vg.add([int(vi)], float(w), "REPLACE")
                        restored_groups += 1
        restored_mesh_data.add(data_id)
        if not surviving_corrs and not surviving_twists:
            _clear_mesh_snap(mobj)

    # 4. Remove tagged bones from armature (if scope=='TWIST' leaves surviving correctives or their readers parented
    #    to a removed twist bone, reparent them to the twist bone's segment and refresh donor/rest_hash metadata!)
    removed_bones = [nm for nm, _, _ in to_remove]
    surviving_reparent = []
    if sc == "TWIST" and removed_twist_seg:
        for b in arm_obj.data.bones:
            if b.name in rm_names:
                continue
            role = b.get(TAG_ROLE)
            if role in ("corrective", "reader") and b.parent is not None and b.parent.name in removed_twist_seg:
                new_par = removed_twist_seg[b.parent.name]
                if new_par and new_par in arm_obj.data.bones:
                    surviving_reparent.append((b.name, role, new_par))
    if removed_bones:
        state = _enter_edit_mode(view_layer, arm_obj)
        try:
            eb = arm_obj.data.edit_bones
            for cname, _role, new_par in surviving_reparent:
                cb = eb.get(cname)
                pb_new = eb.get(new_par)
                if cb is not None and pb_new is not None:
                    cb.parent = pb_new
            for nm in removed_bones:
                b = eb.get(nm)
                if b is not None:
                    eb.remove(b)
        finally:
            _exit_edit_mode(view_layer, arm_obj, state)
        for cname, role, new_par in surviving_reparent:
            cb = arm_obj.data.bones.get(cname)
            if cb is None:
                continue
            cmeta = read_bone_meta(cb) or {}
            if role == "corrective":
                cmeta["donor"] = new_par
                if cmeta.get("proximal") in removed_twist_seg:
                    cmeta["proximal"] = new_par
                deps = sorted(
                    d for d in (cmeta.get("donor"), cmeta.get("proximal"), cmeta.get("distal"), cmeta.get("reader"))
                    if d and d in arm_obj.data.bones
                )
                cmeta["rest_deps"] = deps
                if deps:
                    cmeta["rest_hash"] = rest_matrix_hash(arm_obj, deps)
                write_bone_meta(cb, "corrective", cmeta)
            else:
                cmeta["frame_parent"] = new_par
                deps = sorted(d for d in (new_par, cmeta.get("target")) if d and d in arm_obj.data.bones)
                cmeta["rest_deps"] = deps
                if deps:
                    cmeta["rest_hash"] = rest_matrix_hash(arm_obj, deps)
                write_bone_meta(cb, "reader", cmeta)

    return {
        "removed_bones": removed_bones,
        "removed_drivers": removed_drivers,
        "removed_constraints": removed_constraints,
        "restored_groups": restored_groups,
        "meshes_cleaned": [m.name for m in all_meshes],
    }


__all__ = (
    "ALL_ANATOMICAL_PRESETS",
    "build_corrective_bones",
    "remove_twist_and_correctives",
    "snapshot_mesh_weights",
)
