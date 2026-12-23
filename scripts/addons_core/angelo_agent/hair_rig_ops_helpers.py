# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Armature bone-building, vertex-weight application, and Verlet sway simulation helpers for ``hair_rig_ops``."""

import json
import math

import bpy
from mathutils import Quaternion, Vector

from . import (
    hair_rig_math as rmath,
    vrm_spring_solver as spring,
)


def _find_bone_name(arm_obj, candidates):
    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.data is None:
        return None
    low_map = {b.name.lower(): b.name for b in arm_obj.data.bones}
    for cand in candidates:
        if cand.lower() in low_map:
            return low_map[cand.lower()]
    for b in arm_obj.data.bones:
        bl = b.name.lower()
        for cand in candidates:
            if cand.lower() in bl:
                return b.name
    return None


def _extract_avatar_bone_positions(arm_obj):
    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.data is None:
        return {}
    mw = arm_obj.matrix_world
    slots = {
        "Head": ("head", "j_bip_c_head"),
        "Neck": ("neck", "j_bip_c_neck"),
        "Chest": ("chest", "upperchest", "spine2", "j_bip_c_chest", "j_bip_c_upperchest"),
        "UpperArm_L": ("upperarm.l", "upper_arm.l", "leftupperarm", "j_bip_l_upperarm"),
        "UpperArm_R": ("upperarm.r", "upper_arm.r", "rightupperarm", "j_bip_r_upperarm"),
        "Forearm_L": ("lowerarm.l", "forearm.l", "leftlowerarm", "j_bip_l_lowerarm"),
        "Forearm_R": ("lowerarm.r", "forearm.r", "rightlowerarm", "j_bip_r_lowerarm"),
    }
    out = {}
    for key, cands in slots.items():
        bname = _find_bone_name(arm_obj, cands)
        if bname:
            b = arm_obj.data.bones[bname]
            out[key] = (tuple(mw @ b.head_local), tuple(mw @ b.tail_local))
    return out


def _load_rig_store(target_armature, hair_obj_name, asset_id, resolved_head):
    """Parse existing multi-asset rig metadata so only bones owned by ``asset_id`` are replaced."""
    rig_store = {"schema_version": 2, "assets": {}}
    raw_meta = target_armature.get(rmath.HAIR_RIG_META_PROP)
    if isinstance(raw_meta, str):
        try:
            parsed = json.loads(raw_meta)
            if isinstance(parsed.get("assets"), dict):
                rig_store["assets"] = dict(parsed["assets"])
            elif parsed.get("chains"):
                legacy_key = parsed.get("asset_id") or parsed.get("hair_object") or "legacy"
                legacy_bones = [b["name"] for ch in parsed.get("chains", ()) for b in ch.get("bones", ())]
                rig_store["assets"][legacy_key] = {
                    "hair_object": parsed.get("hair_object", ""),
                    "head_bone": parsed.get("head_bone", resolved_head),
                    "bone_names": legacy_bones,
                    "chains": parsed.get("chains", ()),
                    "colliders": parsed.get("colliders", ()),
                }
        except (ValueError, TypeError):
            pass

    owned_prior_bones = set((rig_store["assets"].get(asset_id) or {}).get("bone_names", ()))
    # Also support upgrading a legacy single-asset record for the same hair_obj cleanly
    if not owned_prior_bones and hair_obj_name in rig_store["assets"]:
        owned_prior_bones = set(rig_store["assets"].pop(hair_obj_name).get("bone_names", ()))
    return rig_store, owned_prior_bones


def _build_armature_hair_bones(
    context, target_armature, analysis, rig_plan, resolved_head, asset_id, owned_prior_bones,
):
    """Create/update hair EditBones with parallel-transport roll while preserving unowned bones."""
    arm_inv = target_armature.matrix_world.inverted()
    arm_rot_inv = arm_inv.to_3x3()
    sc = context.scene
    vl = context.view_layer
    prev_active = vl.objects.active
    prev_sel = [o for o in vl.objects if o.select_get()]
    renamed_map = {}

    try:
        for o in prev_sel:
            o.select_set(False)
        target_armature.select_set(True)
        vl.objects.active = target_armature
        with bpy.context.temp_override(scene=sc, view_layer=vl, active_object=target_armature, object=target_armature):
            bpy.ops.object.mode_set(mode="EDIT")
            ebones = target_armature.data.edit_bones

            # Ensure Head root bone exists if missing
            head_eb = ebones.get(resolved_head)
            if head_eb is None:
                hc = Vector(analysis.head_center)
                hr = analysis.head_radii
                head_eb = ebones.new(resolved_head)
                head_eb.head = arm_inv @ (hc - Vector((0.0, 0.0, hr[2] * 0.5)))
                head_eb.tail = arm_inv @ (hc + Vector((0.0, 0.0, hr[2] * 0.8)))

            # Remove ONLY bones proven owned by THIS hair asset_id!
            for oname in owned_prior_bones:
                eb = ebones.get(oname)
                if eb is not None:
                    ebones.remove(eb)

            for chain in rig_plan["chains"]:
                parent_eb = ebones.get(resolved_head)
                for bspec in chain["bones"]:
                    wanted = bspec["name"]
                    # Never delete an unowned artist or sibling-hair bone on name collision!
                    if ebones.get(wanted) is not None:
                        idx_s = 1
                        cand = f"{wanted}_{asset_id[:4]}"
                        while ebones.get(cand) is not None:
                            idx_s += 1
                            cand = f"{wanted}_{asset_id[:4]}_{idx_s}"
                        renamed_map[wanted] = cand
                        bspec["name"] = cand
                        wanted = cand
                    eb = ebones.new(wanted)
                    eb.head = arm_inv @ Vector(bspec["head"])
                    eb.tail = arm_inv @ Vector(bspec["tail"])
                    eb.parent = parent_eb
                    eb.use_connect = (parent_eb is not None and parent_eb.name != resolved_head)
                    # Project outward axis strictly orthogonal to local bone tangent before align_roll!
                    b_dir = (eb.tail - eb.head)
                    out_z_local = arm_rot_inv @ Vector(bspec["outward_z"])
                    if b_dir.length > 1e-6:
                        b_u = b_dir.normalized()
                        out_z_local = out_z_local - b_u * out_z_local.dot(b_u)
                    if out_z_local.length > 1e-5:
                        eb.align_roll(out_z_local.normalized())
                    parent_eb = eb
                if chain["bones"]:
                    chain["root_bone"] = chain["bones"][0]["name"]

            bpy.ops.object.mode_set(mode="OBJECT")
    finally:
        if target_armature.mode != "OBJECT":
            try:
                with bpy.context.temp_override(scene=sc, view_layer=vl, active_object=target_armature, object=target_armature):
                    bpy.ops.object.mode_set(mode="OBJECT")
            except RuntimeError:
                pass
        for o in vl.objects:
            o.select_set(o in prev_sel)
        if prev_active is not None and prev_active.name in vl.objects:
            vl.objects.active = prev_active
    return renamed_map


def _apply_hair_vertex_weights(
    hair_obj, target_armature, analysis, rig_plan, weight_res, resolved_head, owned_prior_bones, renamed_map,
):
    """Write normalized <=4-influence hair vertex weights without wiping accessory weights."""
    chain_bone_names = {b["name"] for ch in rig_plan["chains"] for b in ch["bones"]}
    all_written_groups = chain_bone_names | {resolved_head}
    strand_verts = sorted({
        vi for s in analysis.strands
        if s.region != "accessory" and s.topology != "UNRESOLVED"
        for vi in s.vertex_indices
    })
    for gname in sorted(all_written_groups):
        vg = hair_obj.vertex_groups.get(gname)
        if vg is None:
            vg = hair_obj.vertex_groups.new(name=gname)
        elif gname in chain_bone_names:
            vg.remove(list(range(len(hair_obj.data.vertices))))
        elif strand_verts:
            # Only clear Head weights on resolved hair strand vertices we are actively rewriting
            vg.remove(strand_verts)

    # Also remove stale prior hair-chain vertex groups belonging strictly to this asset_id
    for stale_g in owned_prior_bones - chain_bone_names:
        vg_old = hair_obj.vertex_groups.get(stale_g)
        if vg_old is not None:
            hair_obj.vertex_groups.remove(vg_old)

    vg_map = {gname: hair_obj.vertex_groups[gname] for gname in all_written_groups}
    strand_vert_set = set(strand_verts)
    for vi, wdict in enumerate(weight_res["weights"]):
        if strand_vert_set and vi not in strand_vert_set:
            continue
        for raw_bname, val in wdict.items():
            bname = renamed_map.get(raw_bname, raw_bname)
            if val > 1e-6 and bname in vg_map:
                vg_map[bname].add([vi], float(val), "REPLACE")

    # Enforce <= 4 total deform-bone influences and normalized sum==1.0 across ALL deform groups on written verts!
    deform_bone_names = {b.name for b in target_armature.data.bones if b.use_deform}
    vg_by_idx = {vg.index: vg for vg in hair_obj.vertex_groups}
    for vi in strand_verts:
        v = hair_obj.data.vertices[vi]
        deform_pairs = [
            (vg_by_idx[g.group], float(g.weight))
            for g in v.groups
            if g.group in vg_by_idx and vg_by_idx[g.group].name in deform_bone_names and g.weight > 1e-6
        ]
        if len(deform_pairs) > 4:
            deform_pairs.sort(key=lambda p: p[1], reverse=True)
            for drop_vg, _w in deform_pairs[4:]:
                drop_vg.remove([vi])
            kept = deform_pairs[:4]
            s_w = sum(w for _vg, w in kept)
            if s_w > 1e-8:
                for k_vg, w in kept:
                    k_vg.add([vi], w / s_w, "REPLACE")
    return chain_bone_names


def _simulate_hair_sway_world(arm_obj, payload, motion_u, n_frames):
    """Run deterministic Verlet SpringBone sway against colliders and apply resulting PoseBone rotations."""
    world = spring.SpringBoneWorld()
    for c in payload.get("colliders", ()):
        world.add_collider(spring.SpringCollider(
            shape=c["shape"], head=c["head"], tail=c["tail"],
            radius=c["radius"], group=c["group"], bone=c.get("bone", ""),
        ))

    mw = arm_obj.matrix_world
    joint_map = {}
    for ch in payload.get("chains", ()):
        phys = ch.get("physics") or {}
        stiff = float(phys.get("stiffness", 0.22)) * 2.5
        drag = float(phys.get("momentum", 0.24))
        grav = float(phys.get("gravity", 0.80)) * 0.4
        rad = float(phys.get("radius", 0.015))
        for b in ch.get("bones", ()):
            j = spring.SpringJoint(
                b["name"], b["head"], b["tail"],
                stiffness=stiff, drag_force=drag, gravity_power=grav,
                gravity_dir=(0.0, 0.0, -1.0), hit_radius=rad,
            )
            world.add_joint(j)
            joint_map[b["name"]] = (j, Vector(b["head"]), Vector(b["tail"]))

    dt = 1.0 / 60.0
    unstable = 0
    max_angle_deg = 0.0

    # Apply synthetic excitation & step Verlet world
    import numpy as np
    for f_i in range(n_frames):
        phase = 2.0 * math.pi * (f_i / max(1.0, float(n_frames)))
        if motion_u == "HEAD_TURN":
            ext_f = np.array([math.sin(phase) * 0.45, math.cos(phase) * 0.25, -0.35], dtype=np.float64)
        elif motion_u == "ARM_RAISE":
            ext_f = np.array([math.sin(phase) * 0.60, 0.35, 0.15], dtype=np.float64)
        else:
            ext_f = np.array([math.sin(phase) * 0.55, 0.22 * math.cos(phase), -0.30], dtype=np.float64)

        for j in world.joints:
            _j, h_vec, _t_vec = joint_map[j.bone_name]
            h_np = np.array([h_vec.x, h_vec.y, h_vec.z], dtype=np.float64)
            # Verlet step with stiffness, drag, external sway, and collider resolution
            vel = (j.curr_tail - j.prev_tail) * (1.0 - j.drag_force)
            next_t = j.curr_tail + vel + (j.rest_dir * j.stiffness + ext_f) * (dt * dt * 18.0)
            # Resolve length constraint around head
            delta = next_t - h_np
            dlen = float(np.linalg.norm(delta))
            if not math.isfinite(dlen) or dlen < 1e-9:
                unstable += 1
                next_t = h_np + j.rest_dir * j.length
            else:
                next_t = h_np + (delta / dlen) * j.length
            # Resolve sphere & capsule colliders
            for col in world.colliders:
                next_t = col.resolve(next_t, j.hit_radius)
            delta2 = next_t - h_np
            dlen2 = float(np.linalg.norm(delta2))
            if dlen2 > 1e-9:
                next_t = h_np + (delta2 / dlen2) * j.length
            j.prev_tail = j.curr_tail.copy()
            j.curr_tail = next_t

    # Apply resulting pose rotations cleanly onto PoseBones so artist inspects weights live!
    for ch in payload.get("chains", ()):
        max_lim = float((ch.get("physics") or {}).get("max_angle", 45.0))
        for b in ch.get("bones", ()):
            pb = arm_obj.pose.bones.get(b["name"])
            if pb is None or b["name"] not in joint_map:
                continue
            j, h_vec, _t_vec = joint_map[b["name"]]
            cur_dir = Vector((j.curr_tail[0] - h_vec.x, j.curr_tail[1] - h_vec.y, j.curr_tail[2] - h_vec.z)).normalized()
            rest_dir = Vector((j.rest_dir[0], j.rest_dir[1], j.rest_dir[2])).normalized()
            q_world = rest_dir.rotation_difference(cur_dir)
            ang = math.degrees(q_world.angle)
            if ang > max_lim and ang > 1e-4:
                q_world = Quaternion(q_world.axis, math.radians(max_lim))
                ang = max_lim
            if ang > max_angle_deg:
                max_angle_deg = ang
            # Convert world-space delta to bone-local rotation cleanly
            bone_rot = (mw.to_3x3() @ pb.bone.matrix_local.to_3x3()).to_quaternion()
            q_local = bone_rot.inverted() @ q_world @ bone_rot
            pb.rotation_mode = "QUATERNION"
            pb.rotation_quaternion = q_local

    return len(world.joints), len(world.colliders), max_angle_deg, unstable
