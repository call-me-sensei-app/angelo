# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Content-addressed shared pose-bank builder for built-in & custom rigged/static actors.

Each pose is a static Mesh object in an unlinked hidden Collection named with zero-padded
indices so Blender's alphabetical ``Collection Info`` ordering matches exact flat slot IDs.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import numpy as np

from ...refusal_codes import RefusalError
from .actors import BUILTIN_VARIANTS, CLIP_SPECS, generate_builtin_actor_poses
from .look import clone_and_tint_actor_materials, ensure_builtin_crowd_materials
from .spec import (
    CLIP_POSE_COUNTS,
    CROWD_BANK_META_PROP,
    CROWD_BANK_PREFIX,
    CROWD_SPEC_PROP,
    MAX_BANK_OBJECTS,
)

MAX_BANK_TOTAL_VERTS = 12_000_000

# Forward-axis correction to align actor +Y forward cleanly in bank local space.
_FORWARD_YAW_RAD = {
    "POS_Y": 0.0,
    "NEG_Y": math.pi,
    "POS_X": math.pi * 0.5,
    "NEG_X": -math.pi * 0.5,
}

_TOKEN_RE = re.compile(r"[^a-z0-9]+")


def _bank_content_hash(source_key, clips, actor_forward):
    payload = json.dumps(
        {"v": 2, "src": source_key, "clips": list(clips), "fwd": str(actor_forward)},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _make_pose_mesh(name, base_mesh, verts_v3):
    """Copy ``base_mesh`` (sharing topology/UVs/materials) and overwrite vertex positions."""
    me = base_mesh.copy()
    me.name = name
    me.vertices.foreach_set("co", np.ascontiguousarray(verts_v3, dtype=np.float32).ravel())
    me.update()
    return me


def _build_base_blender_mesh(name, verts_v3, faces, mat_indices, uvs, materials, *, uvs_per_loop=False):
    import bpy

    me = bpy.data.meshes.new(name)
    me.from_pydata(verts_v3.tolist(), [], faces)
    for m in materials:
        me.materials.append(m)
    if mat_indices and len(mat_indices) == len(me.polygons):
        me.polygons.foreach_set("material_index", list(mat_indices))
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    if uvs and len(me.loops) > 0:
        uv_layer = me.uv_layers.new(name="UVMap")
        if uvs_per_loop and len(uvs) == len(me.loops):
            uv_layer.data.foreach_set("uv", np.ascontiguousarray(uvs, dtype=np.float32).ravel())
        else:
            loop_uv = np.empty(len(me.loops) * 2, dtype=np.float32)
            n_uv = len(uvs)
            for li, lp in enumerate(me.loops):
                u, v = uvs[lp.vertex_index] if lp.vertex_index < n_uv else (0.0, 0.0)
                loop_uv[li * 2 + 0] = u
                loop_uv[li * 2 + 1] = v
            uv_layer.data.foreach_set("uv", loop_uv)
    me.update()
    return me


def _rotate_z_verts(verts_k_v_3, yaw_rad):
    if abs(yaw_rad) < 1e-6:
        return verts_k_v_3
    c, s = math.cos(yaw_rad), math.sin(yaw_rad)
    rot = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
    return np.einsum("ij,kvj->kvi", rot, verts_k_v_3).astype(np.float32)


def _crossfade_loop(poses_k_v_3, closing_verts=None, fade_frac=0.20):
    """Smoothly crossfade the last ``fade_frac`` poses toward pose 0 ONLY if the closing pose differs from pose 0."""
    k = len(poses_k_v_3)
    if k < 4:
        return poses_k_v_3
    ref_end = closing_verts if closing_verts is not None and closing_verts.shape == poses_k_v_3[0].shape else poses_k_v_3[-1]
    gap = float(np.linalg.norm(ref_end - poses_k_v_3[0], axis=1).max())
    if gap < 0.015:
        return poses_k_v_3
    n_fade = max(2, int(round(k * fade_frac)))
    out = poses_k_v_3.copy()
    start_idx = k - n_fade
    for i in range(n_fade):
        w = float(i + 1) / float(n_fade + 1)
        w = w * w * (3.0 - 2.0 * w)  # smoothstep
        out[start_idx + i] = (1.0 - w) * poses_k_v_3[start_idx + i] + w * poses_k_v_3[0]
    return out


def _assign_action_with_slot(anim_data, action):
    """Assign a Blender 5.3 Action along with a compatible OBJECT slot so rigs never evaluate T-pose."""
    anim_data.action = action
    if action is None or not hasattr(anim_data, "action_slot"):
        return
    suitable = list(getattr(anim_data, "action_suitable_slots", ()) or ())
    if suitable:
        try:
            anim_data.action_slot = suitable[0]
            return
        except Exception:
            pass
    slots = list(getattr(action, "slots", ()) or ())
    obj_slots = [s for s in slots if getattr(s, "target_id_type", "") == "OBJECT"]
    chosen = obj_slots[0] if obj_slots else (slots[0] if slots else None)
    if chosen is not None:
        try:
            anim_data.action_slot = chosen
        except Exception:
            pass


def _resolve_custom_actor_groups(actors_ref, scene):
    """Collect ``[(label, armature_or_None, [mesh_objs])]`` from a Collection or Object name."""
    import bpy

    if not actors_ref:
        return []
    col = bpy.data.collections.get(actors_ref)
    if col is not None:
        raw_objs = list(col.all_objects)
    else:
        obj = (scene.objects.get(actors_ref) if scene else None) or bpy.data.objects.get(actors_ref)
        if obj is None:
            raise RefusalError(f"Actor collection or object '{actors_ref}' not found.", code="VALIDATION")
        raw_objs = [obj]
        if obj.type == "ARMATURE":
            raw_objs.extend([c for c in obj.children_recursive if c.type == "MESH"])

    arm_groups: dict[int, tuple[object, list]] = {}
    loose_meshes = []
    for o in raw_objs:
        if o.type == "ARMATURE":
            arm_groups.setdefault(o.as_pointer(), (o, []))
    for o in raw_objs:
        if o.type != "MESH":
            continue
        arm = o.find_armature()
        if arm is None and o.parent is not None and o.parent.type == "ARMATURE":
            arm = o.parent
        if arm is not None:
            arm_groups.setdefault(arm.as_pointer(), (arm, []))[1].append(o)
        else:
            loose_meshes.append(o)

    groups = []
    for arm, meshes in sorted(arm_groups.values(), key=lambda pair: pair[0].name):
        if meshes:
            groups.append((arm.name, arm, sorted(meshes, key=lambda m: m.name)))
    for m in sorted(loose_meshes, key=lambda obj: obj.name):
        groups.append((m.name, None, [m]))

    if not groups:
        raise RefusalError(
            f"Actor source '{actors_ref}' contains no mesh or rigged character objects.",
            code="VALIDATION",
        )
    return groups


def _action_tokens(name):
    return set(tok for tok in _TOKEN_RE.split(str(name or "").casefold()) if tok)


def _action_compatible_with_armature(act, arm_obj):
    """Best-effort check that an action targets OBJECT/armature data (avoids picking unrelated material/other-rig actions)."""
    if act is None:
        return False
    slots = list(getattr(act, "slots", ()) or ())
    if slots and not any(getattr(s, "target_id_type", "OBJECT") == "OBJECT" for s in slots):
        return False
    # Check if action bone names intersect the armature's bones when layers/fcurves exist
    bone_names = {b.name for b in getattr(getattr(arm_obj, "data", None), "bones", ()) or ()}
    if not bone_names:
        return True
    try:
        layers = getattr(act, "layers", None)
        if layers:
            for lay in layers:
                for strip in getattr(lay, "strips", ()) or ():
                    for cb in getattr(strip, "channelbags", ()) or ():
                        for fc in getattr(cb, "fcurves", ()) or ():
                            dp = str(getattr(fc, "data_path", "") or "")
                            if 'pose.bones["' in dp:
                                bname = dp.split('pose.bones["', 1)[1].split('"]', 1)[0]
                                if bname in bone_names:
                                    return True
    except Exception:
        return True
    # Also accept object-transform actions or actions with no bone paths on single-armature scenes
    return True


def _match_action_for_clip(arm_obj, clip_name):
    """Match an existing Action by whole-word clip token, or fall back to the rig's active action with a warning."""
    import bpy

    target = str(clip_name or "").casefold()
    ad = getattr(arm_obj, "animation_data", None)
    active_act = getattr(ad, "action", None) if ad is not None else None
    if active_act is not None and target and target in _action_tokens(active_act.name):
        return active_act, None
    # Prefer actions mentioning both the rig name token and the clip token, then any compatible action with clip token
    rig_tokens = _action_tokens(arm_obj.name)
    candidates = [
        act for act in bpy.data.actions
        if target and target in _action_tokens(act.name) and _action_compatible_with_armature(act, arm_obj)
    ]
    if candidates:
        candidates.sort(key=lambda a: (0 if (rig_tokens & _action_tokens(a.name)) else 1, a.name))
        return candidates[0], None
    if active_act is not None:
        return active_act, f"Actor '{arm_obj.name}': no '{clip_name}' Action matched; reused active Action '{active_act.name}'."
    return None, None


def _group_has_anim(arm_obj, mesh_objs, clip_name):
    if arm_obj is not None:
        act, _w = _match_action_for_clip(arm_obj, clip_name)
        if act is not None:
            fr = getattr(act, "frame_range", (1.0, 24.0))
            return (float(fr[1]) - float(fr[0])) > 0.5
        return False
    for m in mesh_objs:
        sk_ad = getattr(getattr(m.data, "shape_keys", None), "animation_data", None)
        if sk_ad is not None and sk_ad.action is not None:
            fr = sk_ad.action.frame_range
            if (float(fr[1]) - float(fr[0])) > 0.5:
                return True
    return False


def _custom_groups_content_digest(scene, actors_ref, groups, clips):
    """Content hash covering vertex coordinates, world transforms, materials, action keyframes, and scene FPS."""
    h = hashlib.sha256()
    fps = float(getattr(scene.render, "fps", 24) or 24) / float(getattr(scene.render, "fps_base", 1.0) or 1.0)
    h.update(f"ref={actors_ref}|fps={fps:.4f}|".encode("utf-8"))
    for lbl, arm_o, mesh_os in groups:
        h.update(f"g={lbl}|".encode("utf-8"))
        if arm_o is not None:
            mw = tuple(round(float(v), 5) for row in arm_o.matrix_world for v in row)
            h.update(f"arm={arm_o.name_full}:{mw}|".encode("utf-8"))
            for cname in clips:
                act, _ = _match_action_for_clip(arm_o, cname)
                if act is not None:
                    fr = tuple(round(float(x), 3) for x in getattr(act, "frame_range", (0.0, 0.0)))
                    kf_acc = [act.name_full, fr]
                    try:
                        for lay in getattr(act, "layers", ()) or ():
                            for strip in getattr(lay, "strips", ()) or ():
                                for cb in getattr(strip, "channelbags", ()) or ():
                                    for fc in getattr(cb, "fcurves", ()) or ():
                                        kps = [(round(float(kp.co.x), 3), round(float(kp.co.y), 4)) for kp in fc.keyframe_points[:16]]
                                        kf_acc.append((fc.data_path, int(fc.array_index), len(fc.keyframe_points), kps))
                    except Exception:
                        pass
                    h.update(json.dumps(kf_acc, separators=(",", ":")).encode("utf-8"))
        for m in mesh_os:
            mw = tuple(round(float(v), 5) for row in m.matrix_world for v in row)
            mats = [getattr(sl.material, "name_full", "") if sl.material else "" for sl in m.material_slots]
            nv = len(m.data.vertices)
            co = np.empty(nv * 3, dtype=np.float32)
            if nv:
                m.data.vertices.foreach_get("co", co)
            h.update(f"m={m.name_full}:{nv}:{mw}:{mats}:".encode("utf-8"))
            h.update(co.tobytes())
    return h.hexdigest()[:16]


def _sample_user_actor_clip(scene, label, arm_obj, mesh_objs, clip_name, *, actor_forward, lod=0, bank_tag="user"):
    """Bake one user actor (rigged or static) for ``clip_name`` in a clean temporary copy."""
    import bmesh
    import bpy

    yaw_fix = _FORWARD_YAW_RAD.get(str(actor_forward or "POS_Y").upper(), 0.0)
    k_target = int(CLIP_POSE_COUNTS.get(clip_name, 24))
    dur_default, _base_stride = CLIP_SPECS.get(clip_name, (1.5, 0.0))
    fps = float(getattr(scene.render, "fps", 24) or 24) / float(getattr(scene.render, "fps_base", 1.0) or 1.0)

    has_anim = False
    act = None
    act_warn = None
    f_lo, f_hi = 1.0, 24.0
    if arm_obj is not None:
        act, act_warn = _match_action_for_clip(arm_obj, clip_name)
        if act is not None:
            fr = getattr(act, "frame_range", (1.0, 24.0))
            f_lo, f_hi = float(fr[0]), float(fr[1])
            has_anim = (f_hi - f_lo) > 0.5
    else:
        for m in mesh_objs:
            sk_ad = getattr(getattr(m.data, "shape_keys", None), "animation_data", None)
            if sk_ad is not None and sk_ad.action is not None:
                fr = sk_ad.action.frame_range
                f_lo, f_hi = float(fr[0]), float(fr[1])
                has_anim = (f_hi - f_lo) > 0.5
                break

    k_poses = k_target if has_anim else 1
    decimate_ratio = (1.0, 0.45, 0.18)[min(2, max(0, int(lod)))]

    tmp_scene = bpy.data.scenes.new(f"_AngeloCrowdBakeTmp_{bank_tag}")
    tmp_scene.render.fps = scene.render.fps
    tmp_scene.render.fps_base = scene.render.fps_base
    created_objs = []
    created_meshes = []
    created_arms = []
    try:
        tmp_arm = None
        if arm_obj is not None:
            tmp_arm = arm_obj.copy()
            tmp_arm.data = arm_obj.data.copy()
            created_arms.append(tmp_arm.data)
            tmp_scene.collection.objects.link(tmp_arm)
            created_objs.append(tmp_arm)
            if act is not None:
                if tmp_arm.animation_data is None:
                    tmp_arm.animation_data_create()
                _assign_action_with_slot(tmp_arm.animation_data, act)

        tmp_meshes = []
        for src_m in mesh_objs:
            tm = src_m.copy()
            tm.data = src_m.data.copy()
            created_meshes.append(tm.data)
            if tmp_arm is not None:
                if tm.parent == arm_obj:
                    orig_mpi = src_m.matrix_parent_inverse.copy()
                    tm.parent = tmp_arm
                    tm.matrix_parent_inverse = orig_mpi
                for mod in tm.modifiers:
                    if mod.type == "ARMATURE" and mod.object == arm_obj:
                        mod.object = tmp_arm
            if decimate_ratio < 0.99 and len(tm.data.polygons) > 24:
                dec = tm.modifiers.new("_CrowdLODDecimate", "DECIMATE")
                dec.ratio = decimate_ratio
                arm_idx = next((idx for idx, m in enumerate(tm.modifiers) if m.type == "ARMATURE"), -1)
                if arm_idx >= 0:
                    tm.modifiers.move(len(tm.modifiers) - 1, arm_idx)
            tmp_scene.collection.objects.link(tm)
            created_objs.append(tm)
            tmp_meshes.append(tm)

        # Sample k_poses at j/K plus one closing sample at f_hi when animated to measure loop seam accurately!
        frames = (
            [f_lo + (f_hi - f_lo) * (j / float(k_poses)) for j in range(k_poses)] + [f_hi]
            if has_anim
            else [float(scene.frame_current)]
        )

        pose_verts_list = []
        base_faces = None
        base_mats_list = None
        base_mat_idx = None
        base_loop_uvs = None
        constant_topology = True
        root_xy = []

        for fr in frames:
            tmp_scene.frame_set(int(math.floor(fr)), subframe=float(fr - math.floor(fr)))
            tmp_scene.view_layers[0].update()
            eval_dg = tmp_scene.view_layers[0].depsgraph

            bm_comb = bmesh.new()
            uv_lay = bm_comb.loops.layers.uv.new("UVMap")
            mats_comb = []
            mat_map = {}
            for tm in tmp_meshes:
                eval_m = tm.evaluated_get(eval_dg)
                me_eval = eval_m.to_mesh()
                try:
                    # Resolve original Main materials (never evaluated depsgraph copies!)
                    slot_remap = []
                    n_slots = max(len(eval_m.material_slots), len(me_eval.materials))
                    for si in range(n_slots):
                        sl_m = None
                        if si < len(eval_m.material_slots) and eval_m.material_slots[si].material is not None:
                            sl_m = eval_m.material_slots[si].material
                        elif si < len(me_eval.materials):
                            sl_m = me_eval.materials[si]
                        if sl_m is not None:
                            sl_m = getattr(sl_m, "original", sl_m)
                        if sl_m is None:
                            slot_remap.append(0)
                            continue
                        key = sl_m.as_pointer()
                        if key not in mat_map:
                            mat_map[key] = len(mats_comb)
                            mats_comb.append(sl_m)
                        slot_remap.append(mat_map[key])

                    bm_sub = bmesh.new()
                    bm_sub.from_mesh(me_eval)
                    bmesh.ops.transform(bm_sub, matrix=eval_m.matrix_world, verts=bm_sub.verts)
                    sub_uv = bm_sub.loops.layers.uv.active
                    v_offset = {}
                    for v in bm_sub.verts:
                        v_offset[v.index] = bm_comb.verts.new(v.co)
                    for f in bm_sub.faces:
                        try:
                            nf = bm_comb.faces.new([v_offset[v.index] for v in f.verts])
                            nf.smooth = f.smooth
                            if slot_remap and 0 <= f.material_index < len(slot_remap):
                                nf.material_index = slot_remap[f.material_index]
                            if sub_uv is not None:
                                for lp_src, lp_dst in zip(f.loops, nf.loops):
                                    lp_dst[uv_lay].uv = lp_src[sub_uv].uv
                        except ValueError:
                            pass
                    bm_sub.free()
                finally:
                    eval_m.to_mesh_clear()

            bm_comb.verts.index_update()
            bm_comb.faces.index_update()
            bm_comb.verts.ensure_lookup_table()
            v_np = np.array([(v.co.x, v.co.y, v.co.z) for v in bm_comb.verts], dtype=np.float32)
            if v_np.size == 0:
                bm_comb.free()
                raise RefusalError(f"Actor '{label}' evaluated to zero vertices.", code="VALIDATION")
            root_xy.append((float(v_np[:, 0].mean()), float(v_np[:, 1].mean())))
            if base_faces is None:
                base_faces = [tuple(v.index for v in f.verts) for f in bm_comb.faces]
                base_mat_idx = [int(f.material_index) for f in bm_comb.faces]
                base_mats_list = mats_comb
                # Preserve exact per-loop UVs so UV seams never smear!
                base_loop_uvs = [
                    (float(lp[uv_lay].uv.x), float(lp[uv_lay].uv.y))
                    for f in bm_comb.faces
                    for lp in f.loops
                ]
            elif len(v_np) != len(pose_verts_list[0]):
                constant_topology = False
                ref_n = len(pose_verts_list[0])
                fixed = np.zeros((ref_n, 3), dtype=np.float32)
                take = min(ref_n, len(v_np))
                fixed[:take] = v_np[:take]
                if take < ref_n and take > 0:
                    fixed[take:] = v_np[0]
                v_np = fixed
            pose_verts_list.append(v_np)
            bm_comb.free()

        closing_verts = pose_verts_list.pop() if has_anim else None
        closing_xy = root_xy.pop() if has_anim else None
        poses = np.stack(pose_verts_list, axis=0)

        if has_anim and k_poses >= 2:
            motion_span = float(np.linalg.norm(poses - poses[0:1], axis=2).max())
            if motion_span < 1e-4:
                raise RefusalError(
                    f"Actor '{label}' clip '{clip_name}' produced zero vertex motion (silent T-pose / missing action slot). "
                    "Verify the armature has an assigned Action with valid slot/keyframes.",
                    code="VALIDATION",
                )

        stride_m = 0.0
        if has_anim and len(root_xy) >= 2:
            r0 = np.array(root_xy[0], dtype=np.float64)
            r_arr = np.array(root_xy, dtype=np.float64)
            r_end = np.array(closing_xy, dtype=np.float64) if closing_xy is not None else r_arr[-1]
            travel = float(np.linalg.norm(r_end - r0))
            if travel > 0.15:
                stride_m = travel
                for ki in range(k_poses):
                    poses[ki, :, 0] -= float(r_arr[ki, 0] - r0[0])
                    poses[ki, :, 1] -= float(r_arr[ki, 1] - r0[1])
                if closing_verts is not None:
                    closing_verts = closing_verts.copy()
                    closing_verts[:, 0] -= float(r_end[0] - r0[0])
                    closing_verts[:, 1] -= float(r_end[1] - r0[1])

        c0_x = float(poses[0, :, 0].mean())
        c0_y = float(poses[0, :, 1].mean())
        min_z = float(poses[:, :, 2].min())
        poses[:, :, 0] -= c0_x
        poses[:, :, 1] -= c0_y
        poses[:, :, 2] -= min_z
        if closing_verts is not None:
            closing_verts = closing_verts.copy()
            closing_verts[:, 0] -= c0_x
            closing_verts[:, 1] -= c0_y
            closing_verts[:, 2] -= min_z

        poses = _rotate_z_verts(poses, yaw_fix)
        if closing_verts is not None:
            closing_verts = _rotate_z_verts(closing_verts[None, :, :], yaw_fix)[0]
        if has_anim:
            poses = _crossfade_loop(poses, closing_verts=closing_verts, fade_frac=0.20)

        dur_s = max(0.1, (f_hi - f_lo) / max(1.0, fps)) if has_anim else dur_default
        rate_hz = 1.0 / dur_s
        reach_m = float(np.linalg.norm(poses, axis=2).max())
        return {
            "name": label,
            "clip": clip_name,
            "lod": int(lod),
            "poses": poses,
            "faces": base_faces or [],
            "mat_indices": base_mat_idx or [],
            "uvs": base_loop_uvs or [],
            "uvs_per_loop": True,
            "materials": base_mats_list or [],
            "stride_m": float(stride_m),
            "rate_hz": float(rate_hz),
            "reach_m": float(reach_m),
            "constant_topology": bool(constant_topology),
            "warning": act_warn,
        }
    finally:
        for o in created_objs:
            if o.name in bpy.data.objects:
                bpy.data.objects.remove(o, do_unlink=True)
        for m in created_meshes:
            if m.name in bpy.data.meshes and m.users == 0:
                bpy.data.meshes.remove(m)
        for a in created_arms:
            if a.name in bpy.data.armatures and a.users == 0:
                bpy.data.armatures.remove(a)
        if tmp_scene.name in bpy.data.scenes:
            bpy.data.scenes.remove(tmp_scene)


def ensure_pose_bank(scene, *, actors_ref="", clips=("IDLE",), actor_forward="POS_Y", force_rebake=False):
    """Build or reuse a content-addressed shared pose-bank collection (3 LODs x actors x active clips).

    When ``force_rebake=True`` and an existing bank shares the same name, the old bank is renamed to
    ``<name>_stale`` and kept alive until the caller swaps all crowds referencing it, then removes it.
    Returns ``(bank_collection, bank_meta_dict)``.
    """
    import bpy

    uniq_clips = []
    for c in clips:
        cu = str(c or "IDLE").upper()
        if cu not in uniq_clips:
            uniq_clips.append(cu)
    if not uniq_clips:
        uniq_clips = ["IDLE"]

    is_builtin = not str(actors_ref or "").strip()
    if is_builtin:
        src_key = "builtin_v2"
        n_actors = len(BUILTIN_VARIANTS)
        est_poses_per_lod = sum(CLIP_POSE_COUNTS.get(c, 24) for c in uniq_clips) * n_actors
        est_total_verts = est_poses_per_lod * 3 * 520
    else:
        groups = _resolve_custom_actor_groups(actors_ref, scene)
        n_actors = len(groups)
        src_digest = _custom_groups_content_digest(scene, actors_ref, groups, uniq_clips)
        src_key = f"custom:{src_digest}"
        est_poses_per_lod = 0
        est_total_verts = 0
        for _lbl, arm_o, ms in groups:
            actor_verts = sum(len(m.data.vertices) for m in ms)
            for c in uniq_clips:
                kp = CLIP_POSE_COUNTS.get(c, 24) if _group_has_anim(arm_o, ms, c) else 1
                est_poses_per_lod += kp
                est_total_verts += int(kp * actor_verts * (1.0 + 0.45 + 0.18))

    est_total = est_poses_per_lod * 3
    if est_total > MAX_BANK_OBJECTS:
        raise RefusalError(
            f"Pose bank requires {est_total} objects ({n_actors} actors x {len(uniq_clips)} clips x 3 LODs), "
            f"exceeding the {MAX_BANK_OBJECTS} object cap. Reduce active clips or actor count.",
            code="LIMIT_EXCEEDED",
        )
    if est_total_verts > MAX_BANK_TOTAL_VERTS:
        raise RefusalError(
            f"Pose bank estimated {est_total_verts:,} total vertices exceeds {MAX_BANK_TOTAL_VERTS:,} budget. "
            "Decimate custom actors or reduce active clips.",
            code="LIMIT_EXCEEDED",
        )

    bhash = _bank_content_hash(src_key, uniq_clips, actor_forward)
    col_name = f"{CROWD_BANK_PREFIX}{bhash}"
    existing = bpy.data.collections.get(col_name)
    if existing is not None and not force_rebake and isinstance(existing.get(CROWD_BANK_META_PROP), str):
        try:
            meta = json.loads(existing[CROWD_BANK_META_PROP])
            if meta.get("hash") == bhash and len(existing.objects) == int(meta.get("total_objects", -1)):
                return existing, meta
        except (ValueError, TypeError):
            pass

    stale_bank = None
    if existing is not None:
        stale_bank = existing
        stale_bank.name = f"{col_name}_stale"

    col = bpy.data.collections.new(col_name)
    col.use_fake_user = False  # Lifetime tied strictly to crowd modifier references
    # Mark bank collection immediately so cleanup on mid-build error is authorized by remove_bank_collection
    col[CROWD_BANK_META_PROP] = json.dumps({"version": 1, "hash": bhash, "building": True})

    try:
        builtin_mats = ensure_builtin_crowd_materials() if is_builtin else None
        actor_entries = []
        bank_warnings = []
        max_reach = 1.0
        max_pose_verts = 64
        slot_cursor = 0
        lod_strides = []

        for lod in (0, 1, 2):
            lod_start = slot_cursor
            for a_idx in range(n_actors):
                for c_idx, cname in enumerate(uniq_clips):
                    if is_builtin:
                        baked = generate_builtin_actor_poses(a_idx, cname, lod=lod)
                        mats = builtin_mats
                    else:
                        lbl, arm_o, mesh_os = groups[a_idx]
                        baked = _sample_user_actor_clip(
                            scene, lbl, arm_o, mesh_os, cname,
                            actor_forward=actor_forward, lod=lod, bank_tag=bhash,
                        )
                        mats = baked.get("materials") or ()
                        if lod == 0 and baked.get("warning"):
                            bank_warnings.append(baked["warning"])

                    poses = baked["poses"]
                    k_poses = int(len(poses))
                    if lod == 0:
                        max_reach = max(max_reach, float(baked["reach_m"]))
                        max_pose_verts = max(max_pose_verts, int(poses.shape[1]))
                        actor_entries.append({
                            "actor_idx": a_idx,
                            "name": baked["name"],
                            "clip": cname,
                            "bank_offset": int(slot_cursor - lod_start),
                            "poses": k_poses,
                            "stride_m": round(float(baked["stride_m"]), 5),
                            "rate_hz": round(float(baked["rate_hz"]), 5),
                            "constant_topology": bool(baked["constant_topology"]),
                            "vert_count": int(poses.shape[1]),
                        })

                    base_me = _build_base_blender_mesh(
                        f"_ACM_{bhash}_L{lod}_A{a_idx:02d}_C{c_idx:02d}_P000",
                        poses[0], baked["faces"], baked["mat_indices"], baked["uvs"], mats,
                        uvs_per_loop=bool(baked.get("uvs_per_loop", False)),
                    )
                    if not is_builtin:
                        clone_and_tint_actor_materials(base_me, bhash)

                    for p_idx in range(k_poses):
                        obj_name = f"{slot_cursor:04d}_L{lod}_A{a_idx:02d}_C{c_idx:02d}_P{p_idx:03d}"
                        me = base_me if p_idx == 0 else _make_pose_mesh(f"_ACM_{bhash}_{obj_name}", base_me, poses[p_idx])
                        ob = bpy.data.objects.new(obj_name, me)
                        col.objects.link(ob)
                        slot_cursor += 1
            lod_strides.append(slot_cursor - lod_start)

        bank_stride = lod_strides[0]
        if any(st != bank_stride for st in lod_strides):
            raise RefusalError("Internal bank error: LOD bank strides diverged.", code="INTERNAL_ERROR")

        sorted_names = sorted(o.name for o in col.objects)
        if len(sorted_names) != slot_cursor or any(not nm.startswith(f"{i:04d}_") for i, nm in enumerate(sorted_names)):
            raise RefusalError("Internal bank error: Collection Info alphabetical order verification failed.", code="INTERNAL_ERROR")

        meta = {
            "version": 1,
            "hash": bhash,
            "collection": col.name,
            "is_builtin": is_builtin,
            "actors_ref": str(actors_ref or ""),
            "actor_forward": str(actor_forward or "POS_Y"),
            "actor_count": n_actors,
            "clips": uniq_clips,
            "lod_levels": 3,
            "bank_stride": int(bank_stride),
            "total_objects": int(slot_cursor),
            "max_reach_m": round(float(max_reach), 4),
            "max_pose_verts": int(max_pose_verts),
            "entries": actor_entries,
            "warnings": bank_warnings,
        }
        col[CROWD_BANK_META_PROP] = json.dumps(meta, sort_keys=True, separators=(",", ":"))
        out_meta = dict(meta)
        if stale_bank is not None:
            out_meta["_stale_bank_name"] = stale_bank.name
        return col, out_meta
    except Exception:
        remove_bank_collection(col)
        if stale_bank is not None and stale_bank.name in bpy.data.collections:
            stale_bank.name = col_name
        raise


def _crowd_mod_bank_collection(obj):
    """Return the Actor Bank collection pointer from ``obj``'s crowd modifier (supports both 5.3 inputs & fallback)."""
    for mod in obj.modifiers:
        if mod.type != "NODES" or mod.node_group is None:
            continue
        for it in mod.node_group.interface.items_tree:
            if getattr(it, "socket_type", "") == "NodeSocketCollection" and getattr(it, "name", "") == "Actor Bank":
                ent = getattr(getattr(mod, "properties", None), "inputs", None)
                val = getattr(getattr(ent, it.identifier, None), "value", None) if ent is not None else None
                if val is not None:
                    return val
                try:
                    fb = mod.get(it.identifier)
                    if fb is not None:
                        return fb
                except Exception:
                    pass
    return None


def is_bank_used_by_other_crowd(bank_col, exclude_crowd_obj=None):
    """Return True if any other crowd modifier or spec references ``bank_col``."""
    import bpy

    if bank_col is None:
        return False
    bname = getattr(bank_col, "name", "")
    for obj in bpy.data.objects:
        if obj == exclude_crowd_obj:
            continue
        raw_spec = obj.get(CROWD_SPEC_PROP)
        if not raw_spec:
            continue
        if _crowd_mod_bank_collection(obj) == bank_col:
            return True
        if isinstance(raw_spec, str) and bname:
            try:
                if json.loads(raw_spec).get("bank_collection") == bname:
                    return True
            except (ValueError, TypeError):
                pass
    return False


def remove_bank_collection(bank_col):
    """Remove an Angelo-owned pose-bank collection and its static pose objects, meshes, and copied materials."""
    import bpy

    if bank_col is None:
        return
    meta_raw = bank_col.get(CROWD_BANK_META_PROP)
    # Fail closed: never delete any collection that lacks Angelo's pose-bank metadata stamp!
    if not isinstance(meta_raw, str):
        return
    bhash = ""
    try:
        bhash = str(json.loads(meta_raw).get("hash") or "")
    except (ValueError, TypeError):
        pass
    objs = list(bank_col.objects)
    meshes = [o.data for o in objs if o.data is not None]
    for o in objs:
        if o.name in bpy.data.objects:
            bpy.data.objects.remove(o, do_unlink=True)
    if bank_col.name in bpy.data.collections:
        bpy.data.collections.remove(bank_col)
    for me in meshes:
        if me.name in bpy.data.meshes and me.users == 0:
            bpy.data.meshes.remove(me)
    if bhash:
        for mat in list(bpy.data.materials):
            if mat.get("angelo_crowd_bank_mat") == bhash and mat.users == 0:
                bpy.data.materials.remove(mat)
