# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Direct Geometry ('Selection-Less') Surface Posing: cached evaluated BVH -> dominant bone/role -> IK/FK/Twist."""

from __future__ import annotations

import math

import bpy
import numpy as np
from mathutils import Quaternion, Vector
from mathutils.bvhtree import BVHTree

from ... import puppet_pose_core as pcore, puppet_pose_helpers as phelpers
from ...game_rig import role_map

# Per-(mesh, frame, pose_sig) evaluated BVH + per-vertex dominant bone cache for 60+ FPS hover picking.
_BVH_CACHE: dict[str, dict] = {}


def invalidate_bvh_cache(mesh_name: str | None = None) -> None:
    if mesh_name is None:
        _BVH_CACHE.clear()
    else:
        _BVH_CACHE.pop(mesh_name, None)


def find_bound_meshes(scene, armature):
    """Return visible meshes deformed by ``armature`` (via ARMATURE modifier or parent)."""
    if scene is None or armature is None:
        return []
    out = []
    for obj in scene.objects:
        if obj.type != "MESH" or obj.hide_viewport:
            continue
        is_bound = any(m.type == "ARMATURE" and m.object == armature and m.show_viewport for m in obj.modifiers)
        if not is_bound and obj.parent == armature:
            is_bound = True
        if is_bound and len(obj.data.vertices) > 0:
            out.append(obj)
    return out


def _bone_to_role_lookup(armature, roles):
    """Build bone_name -> mapped role lookup, traversing ancestors so twist/helper bones map to their limb role."""
    rev = {bname: role for role, bname in (roles or {}).items() if bname}
    out = {}
    for bone in armature.data.bones:
        cur = bone
        while cur is not None:
            if cur.name in rev:
                out[bone.name] = rev[cur.name]
                break
            cur = cur.parent
    return out


def _armature_pose_signature(armature, frame: int) -> tuple:
    if armature is None or armature.type != "ARMATURE":
        return (int(frame),)
    # Lightweight full-rig signature over all pose bones so any bone edit immediately refreshes the surface BVH.
    vals = [int(frame), tuple(round(float(x), 4) for row in armature.matrix_world for x in row)]
    for pb in armature.pose.bones:
        vals.append((
            pb.name,
            round(pb.head.x, 4), round(pb.head.y, 4), round(pb.head.z, 4),
            round(pb.tail.x, 4), round(pb.tail.y, 4), round(pb.tail.z, 4),
        ))
    return tuple(vals)


def _barycentric_tri(p, a, b, c):
    v0, v1, v2 = b - a, c - a, p - a
    d00, d01, d11 = v0.dot(v0), v0.dot(v1), v1.dot(v1)
    d20, d21 = v2.dot(v0), v2.dot(v1)
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-12:
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    return (max(0.0, u), max(0.0, v), max(0.0, w))


def _get_cached_eval_mesh(depsgraph, mesh_obj, armature, frame: int, *, force_refresh: bool = False):
    """Build or reuse evaluated world-space BVH + evaluated deform vertex weights (H4 + H24 fix)."""
    vg_sig = tuple(vg.name for vg in mesh_obj.vertex_groups)
    # Sample a lightweight weight digest on the base mesh so repainting weights invalidates the modal pick cache.
    n_base = len(mesh_obj.data.vertices)
    w_step = max(1, n_base // 32)
    w_digest = tuple(
        (i, round(g.weight, 3), g.group)
        for i in range(0, n_base, w_step)
        for g in mesh_obj.data.vertices[i].groups
    )
    sig = (
        _armature_pose_signature(armature, frame),
        tuple(round(float(x), 4) for row in mesh_obj.matrix_world for x in row),
        len(mesh_obj.modifiers),
        tuple(m.show_viewport for m in mesh_obj.modifiers),
        vg_sig,
        w_digest,
    )
    cached = _BVH_CACHE.get(mesh_obj.name)
    if not force_refresh and cached is not None and cached.get("sig") == sig:
        return cached

    ev = mesh_obj.evaluated_get(depsgraph)
    em = ev.to_mesh()
    try:
        n = len(em.vertices)
        if n == 0:
            return None
        em.calc_loop_triangles()
        nt = len(em.loop_triangles)
        if nt == 0:
            return None
        co_local = np.empty((n, 3), dtype=np.float32)
        em.vertices.foreach_get("co", co_local.ravel())
        mw = np.array(mesh_obj.matrix_world, dtype=np.float32)
        verts_w_np = (co_local @ mw[:3, :3].T) + mw[:3, 3]
        tri_buf = np.empty(nt * 3, dtype=np.int32)
        em.loop_triangles.foreach_get("vertices", tri_buf)
        tris = tri_buf.reshape((nt, 3)).tolist()
        verts_w = [Vector((float(x), float(y), float(z))) for x, y, z in verts_w_np.tolist()]
        bvh = BVHTree.FromPolygons(verts_w, tris)

        # Read deform weights directly from the EVALUATED mesh ``em`` so Subsurf/Mirror/Bevel indices always match!
        deform_set = {b.name for b in armature.data.bones if b.use_deform} if armature is not None else None
        idx_to_name = {
            vg.index: vg.name
            for vg in mesh_obj.vertex_groups
            if deform_set is None or vg.name in deform_set
        }
        dom_bone_per_v: list[str | None] = [None] * n
        dom_w_per_v = np.zeros(n, dtype=np.float32)
        if idx_to_name:
            for i, v in enumerate(em.vertices):
                best_bn, best_w = None, 0.0
                for g in v.groups:
                    bn = idx_to_name.get(g.group)
                    if bn and g.weight > best_w:
                        best_bn, best_w = bn, float(g.weight)
                if best_bn is not None and best_w > 1e-5:
                    dom_bone_per_v[i] = best_bn
                    dom_w_per_v[i] = best_w

        entry = {
            "sig": sig,
            "bvh": bvh,
            "verts_w": verts_w,
            "verts_w_np": verts_w_np,
            "tris": tris,
            "dom_bone": dom_bone_per_v,
            "dom_w": dom_w_per_v,
        }
        _BVH_CACHE[mesh_obj.name] = entry
        return entry
    finally:
        ev.to_mesh_clear()


def _dominant_bone_from_cache(entry: dict, tri: list[int], bary: tuple[float, float, float]):
    dom_bone = entry["dom_bone"]
    dom_w = entry["dom_w"]
    n = len(dom_bone)
    totals: dict[str, float] = {}
    for vi, bw in zip(tri, bary):
        if 0 <= vi < n:
            bn = dom_bone[vi]
            if bn is not None:
                totals[bn] = totals.get(bn, 0.0) + float(dom_w[vi]) * float(bw)
    if not totals:
        return None, 0.0
    best = max(totals.items(), key=lambda kv: kv[1])
    return best[0], float(best[1])


def pick_surface_hit(
    scene,
    view_layer,
    armature,
    roles,
    *,
    ray_origin=None,
    ray_direction=None,
    world_point=None,
    target_mesh=None,
    force_refresh: bool = False,
):
    """Raycast or nearest-point query bound deformed mesh(es) using cached BVH & evaluated deform weights."""
    meshes = [target_mesh] if (target_mesh is not None and target_mesh.type == "MESH") else find_bound_meshes(scene, armature)
    if not meshes:
        return None
    if ray_origin is not None and ray_direction is not None:
        rd = Vector(ray_direction)
        if rd.length < 1e-8:
            raise ValueError("ray_direction must be a non-zero vector")
        rd_norm = rd.normalized()
    else:
        rd_norm = None

    if force_refresh:
        view_layer.update()
    deps = view_layer.depsgraph
    frame = int(scene.frame_current)
    bone_to_role = _bone_to_role_lookup(armature, roles)

    best_hit = None
    best_dist = float("inf")
    for mo in meshes:
        entry = _get_cached_eval_mesh(deps, mo, armature, frame, force_refresh=force_refresh)
        if entry is None:
            continue
        bvh = entry["bvh"]
        if ray_origin is not None and rd_norm is not None:
            loc, nrm, tri_idx, dist = bvh.ray_cast(Vector(ray_origin), rd_norm)
        elif world_point is not None:
            loc, nrm, tri_idx, dist = bvh.find_nearest(Vector(world_point))
        else:
            continue
        if loc is None or tri_idx is None or dist is None or dist >= best_dist:
            continue
        tri = entry["tris"][tri_idx]
        vw = entry["verts_w"]
        bary = _barycentric_tri(loc, vw[tri[0]], vw[tri[1]], vw[tri[2]])
        dom_bone, weight = _dominant_bone_from_cache(entry, tri, bary)
        if dom_bone is None:
            # Fallback to nearest DEFORM pose bone (never control/pole bones).
            mw_a = armature.matrix_world
            deform_pbs = [pb for pb in armature.pose.bones if pb.bone.use_deform] or list(armature.pose.bones)
            pb_best = min(deform_pbs, key=lambda pb: ((mw_a @ (0.5 * (pb.head + pb.tail))) - loc).length, default=None)
            dom_bone = pb_best.name if pb_best is not None else None
            weight = 0.0
        mapped_role = bone_to_role.get(dom_bone) if dom_bone else None
        handle_map = {
            "LeftUpperArm": "LeftHand", "LeftLowerArm": "LeftHand", "LeftShoulder": "LeftHand",
            "RightUpperArm": "RightHand", "RightLowerArm": "RightHand", "RightShoulder": "RightHand",
            "LeftUpperLeg": "LeftFoot", "LeftLowerLeg": "LeftFoot", "LeftToes": "LeftFoot",
            "RightUpperLeg": "RightFoot", "RightLowerLeg": "RightFoot", "RightToes": "RightFoot",
            "Spine": "Chest", "UpperChest": "Chest", "Neck": "Head",
        }
        best_dist = float(dist)
        best_hit = {
            "mesh": mo,
            "mesh_name": mo.name,
            "world_hit": loc,
            "world_normal": nrm,
            "bone": dom_bone,
            "role": mapped_role,
            "handle_role": handle_map.get(mapped_role, mapped_role) if mapped_role else None,
            "weight": round(float(weight), 4),
            "distance": round(float(dist), 6),
        }
    return best_hit


def collect_bone_highlight_points(view_layer, mesh_obj, bone_name, *, armature=None, frame: int = 1, max_points=320, force_refresh: bool = False):
    """Collect evaluated world-space vertex positions heavily influenced by ``bone_name`` using the cached mesh."""
    if mesh_obj is None or not bone_name:
        return []
    entry = _get_cached_eval_mesh(view_layer.depsgraph, mesh_obj, armature, frame, force_refresh=force_refresh)
    if entry is None:
        return []
    dom_b = entry["dom_bone"]
    dom_w = entry["dom_w"]
    verts_np = entry["verts_w_np"]
    idxs = [i for i, bn in enumerate(dom_b) if bn == bone_name and dom_w[i] >= 0.30]
    if not idxs:
        return []
    step = max(1, len(idxs) // max(1, int(max_points)))
    picked = idxs[::step]
    return [tuple(float(c) for c in verts_np[i]) for i in picked]


def _evaluated_armature(armature, depsgraph=None):
    """Return the depsgraph-evaluated armature copy so driver-driven constraint influences (e.g. IK/FK props) are live."""
    if armature is None:
        return None
    dg = depsgraph
    if dg is None:
        try:
            dg = bpy.context.evaluated_depsgraph_get()
        except Exception:
            dg = None
    if dg is not None:
        try:
            ev = armature.evaluated_get(dg)
            if ev is not None:
                return ev
        except Exception:
            pass
    return armature


def _same_armature(target_obj, armature) -> bool:
    if target_obj is None or armature is None:
        return False
    return target_obj == armature or getattr(target_obj, "original", None) == armature


def find_active_ik_target(armature, bone_name: str, *, depsgraph=None) -> str | None:
    """Return the active IK control target bone actually driving ``bone_name`` (strictly respecting ``chain_count``)."""
    if armature is None or not bone_name:
        return None
    eval_arm = _evaluated_armature(armature, depsgraph)
    pb = eval_arm.pose.bones.get(bone_name)
    if pb is None:
        return None
    # 1. If pb itself carries an active COPY_ROTATION targeting an active IK control (e.g. Hand.L -> IK_Hand.L).
    copy_rot_targets = {
        con.subtarget
        for con in pb.constraints
        if con.type == "COPY_ROTATION" and not con.mute and con.influence > 0.5 and _same_armature(con.target, armature) and con.subtarget
    }
    for cand in eval_arm.pose.bones:
        for con in cand.constraints:
            if con.type != "IK" or con.mute or con.influence <= 0.5 or not _same_armature(con.target, armature) or not con.subtarget:
                continue
            if con.subtarget not in armature.pose.bones:
                continue
            # Check if pb is the end effector following this IK control via Copy Rotation.
            if con.subtarget in copy_rot_targets:
                return con.subtarget
            # Walk strictly `chain_count` bones up from `cand` (0 means all ancestors to root).
            limit = int(con.chain_count)
            cur = cand
            depth = 0
            while cur is not None:
                depth += 1
                if cur == pb:
                    return con.subtarget
                if limit > 0 and depth >= limit:
                    break
                cur = cur.parent
    return None


def resolve_twist_bone(armature, bone_name: str, *, depsgraph=None) -> str:
    """If ``bone_name`` is rotation-locked via an active COPY_ROTATION constraint (e.g. Hand/Foot -> IK ctrl), twist its controller."""
    if armature is None or not bone_name:
        return bone_name
    eval_arm = _evaluated_armature(armature, depsgraph)
    pb = eval_arm.pose.bones.get(bone_name)
    if pb is None:
        return bone_name
    for con in pb.constraints:
        if (
            con.type == "COPY_ROTATION"
            and not con.mute
            and con.influence > 0.05
            and _same_armature(con.target, armature)
            and con.subtarget
            and con.subtarget in armature.pose.bones
        ):
            return con.subtarget
    return bone_name


def twist_bone_local_axis(view_layer, armature, bone_name, twist_deg):
    """Apply direct local-Y axial twist (roll) onto ``bone_name`` (or its active COPY_ROTATION controller)."""
    target_name = resolve_twist_bone(armature, bone_name, depsgraph=view_layer.depsgraph)
    pb = armature.pose.bones.get(target_name)
    if pb is None or abs(float(twist_deg)) < 1e-4:
        return False
    q_delta = Quaternion(Vector((0.0, 1.0, 0.0)), math.radians(float(twist_deg)))
    cur = phelpers._read_local_quat(pb)
    phelpers._write_local_quat(pb, (cur @ q_delta).normalized())
    view_layer.update()
    return True


def apply_direct_mesh_pose(scene, view_layer, armature, params, *, target_mesh=None):
    """Headless & agent entry point for Direct Geometry Surface Posing with active-IK bridging & grab-delta safety."""
    if params.get("frame") is not None and int(params["frame"]) != int(scene.frame_current):
        scene.frame_set(int(params["frame"]))
    roles = {}
    try:
        roles, _m, _f = role_map(armature)
    except Exception:
        roles = {}

    hit = pick_surface_hit(
        scene, view_layer, armature, roles,
        ray_origin=params.get("ray_origin"),
        ray_direction=params.get("ray_direction"),
        world_point=params.get("world_point"),
        target_mesh=target_mesh,
        force_refresh=True,
    )
    if hit is None:
        raise ValueError(f"Direct surface pick did not hit any mesh bound to armature {armature.name!r}")

    mode = str(params.get("pose_mode", "AUTO_IK")).upper()
    twist = float(params.get("twist_deg", 0.0))
    explicit_target = params.get("target_world")
    explicit_delta = params.get("delta_xyz")
    delta_vec = Vector(explicit_delta) if explicit_delta is not None else None
    tgt_world = Vector(explicit_target) if explicit_target is not None else (hit["world_hit"] + delta_vec if delta_vec is not None else None)

    applied_mode = mode
    residual_mm = 0.0
    twisted = False
    warnings: list[str] = []
    driven_bone = hit["bone"]

    if abs(twist) >= 1e-4 and (mode == "FK_TWIST" or tgt_world is None):
        if hit["bone"]:
            actual_twist_bone = resolve_twist_bone(armature, hit["bone"], depsgraph=view_layer.depsgraph)
            twist_bone_local_axis(view_layer, armature, hit["bone"], twist)
            applied_mode = "FK_TWIST"
            driven_bone = actual_twist_bone
            twisted = True

    if tgt_world is not None:
        mw = armature.matrix_world
        mw_inv = mw.inverted()
        role_to_drive = hit["handle_role"] or hit["role"]
        # Compute handle-relative target when caller supplied delta_xyz (H3: clicking upper arm drags by delta without snapping hand to hit!).
        active_ik_ctrl = (
            find_active_ik_target(armature, hit["bone"], depsgraph=view_layer.depsgraph)
            if mode in ("AUTO_IK", "LOCAL_2BONE_IK", "FULL_BODY_PUPPET")
            else None
        )

        if active_ik_ctrl is not None and mode in ("AUTO_IK", "LOCAL_2BONE_IK"):
            pb_ik = armature.pose.bones[active_ik_ctrl]
            cur_ik_w = mw @ pb_ik.head
            desired_w = (cur_ik_w + delta_vec) if delta_vec is not None else tgt_world
            pb_ik.matrix.translation = mw_inv @ desired_w
            view_layer.update()
            applied_mode = "ACTIVE_IK_CTRL"
            driven_bone = active_ik_ctrl
            residual_mm = round(((mw @ pb_ik.head) - desired_w).length * 1000.0, 3)
        elif mode == "FULL_BODY_PUPPET" and role_to_drive and roles:
            handle_bn = roles.get(role_to_drive, "")
            pb_h = armature.pose.bones.get(handle_bn)
            desired_w = ((mw @ pb_h.head) + delta_vec) if (delta_vec is not None and pb_h is not None) else tgt_world
            try:
                pcore.solve_puppet_pose(
                    scene, view_layer, armature,
                    constraints=[{"role": role_to_drive, "kind": "POSITION", "target_xyz": list(desired_w)}],
                    foot_contact_mode="AUTO",
                )
                applied_mode = "FULL_BODY_PUPPET"
                driven_bone = handle_bn or hit["bone"]
                if pb_h is not None:
                    residual_mm = round(((mw @ pb_h.head) - desired_w).length * 1000.0, 3)
            except Exception as puppet_exc:
                # If limbs already carry native IK constraints, bridge transparently onto the active IK control bone.
                if active_ik_ctrl is not None and active_ik_ctrl in armature.pose.bones:
                    pb_ik = armature.pose.bones[active_ik_ctrl]
                    cur_ik_w = mw @ pb_ik.head
                    ik_tgt = (cur_ik_w + delta_vec) if delta_vec is not None else tgt_world
                    pb_ik.matrix.translation = mw_inv @ ik_tgt
                    view_layer.update()
                    applied_mode = "ACTIVE_IK_CTRL"
                    driven_bone = active_ik_ctrl
                    residual_mm = round(((mw @ pb_ik.head) - ik_tgt).length * 1000.0, 3)
                    warnings.append(f"Rig limbs already carry active IK constraints ({puppet_exc}); bridged directly to {active_ik_ctrl!r}")
                else:
                    raise
        elif role_to_drive and roles and mode in ("AUTO_IK", "LOCAL_2BONE_IK"):
            handle_bn = roles.get(role_to_drive, "")
            pb_h = armature.pose.bones.get(handle_bn)
            desired_w = ((mw @ pb_h.head) + delta_vec) if (delta_vec is not None and pb_h is not None) else tgt_world
            ok = phelpers.solve_local_limb_handle_ik(view_layer, armature, roles, role_to_drive, desired_w)
            if ok:
                applied_mode = "LOCAL_2BONE_IK"
                driven_bone = handle_bn or hit["bone"]
                if pb_h is not None:
                    residual_mm = round(((mw @ pb_h.head) - desired_w).length * 1000.0, 3)
            else:
                applied_mode = "FK_AIM"
                warnings.append(f"LOCAL_2BONE_IK unavailable for role {role_to_drive!r}; fell back to FK_AIM on {hit['bone']!r}")
                pb = armature.pose.bones.get(hit["bone"]) if hit["bone"] else None
                if pb is not None:
                    phelpers._rotate_bone_world_delta(armature, pb, (mw @ pb.tail) - (mw @ pb.head), tgt_world - (mw @ pb.head))
                    view_layer.update()
                    residual_mm = round(((mw @ pb.tail) - tgt_world).length * 1000.0, 3)
        elif hit["bone"]:
            pb = armature.pose.bones.get(hit["bone"])
            if pb is not None:
                phelpers._rotate_bone_world_delta(armature, pb, (mw @ pb.tail) - (mw @ pb.head), tgt_world - (mw @ pb.head))
                view_layer.update()
                applied_mode = "FK_AIM"
                residual_mm = round(((mw @ pb.tail) - tgt_world).length * 1000.0, 3)

        if abs(twist) >= 1e-4 and not twisted and hit["bone"]:
            twist_bone_local_axis(view_layer, armature, hit["bone"], twist)
            twisted = True

    invalidate_bvh_cache(hit["mesh_name"])

    if bool(params.get("keyframe", False)):
        pcore._keyframe_armature_bones(armature, scene.frame_current)

    return {
        "armature": armature.name,
        "mesh": hit["mesh_name"],
        "hit_bone": hit["bone"],
        "driven_bone": driven_bone,
        "mapped_role": hit["role"],
        "driven_role": hit["handle_role"] or hit["role"],
        "influence_weight": hit["weight"],
        "pose_mode": applied_mode,
        "world_hit": [round(c, 5) for c in hit["world_hit"]],
        "residual_mm": residual_mm,
        "keyframed": bool(params.get("keyframe", False)),
        "warnings": warnings,
    }
