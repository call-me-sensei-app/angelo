# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pro Animation Polish & Precision Skin Weight Toolkit: Euler Gimbal Filter, Motion Arcs, Pose Library, Weight Hammer/Prune/Lock."""

import json
import math

import bmesh
import bpy
from mathutils import Quaternion, Vector

from .action_budget import _update_stage
from .refusal_codes import RefusalError

_POSE_LIBRARY = {}  # {armature_name: {pose_name: {bone_name: {"loc":..., "rot_q":..., "rot_e":..., "scale":...}}}}


def clear_pose_library():
    """Clear process-local pose library cache (used between isolated server worker jobs)."""
    _POSE_LIBRARY.clear()


def _iter_action_fcurves(action):
    """Blender 5.3 layered Action compatible F-Curve iterator."""
    if action is None:
        return []
    if hasattr(action, "fcurves") and action.fcurves:
        return list(action.fcurves)
    out = []
    for layer in getattr(action, "layers", ()):
        for strip in getattr(layer, "strips", ()):
            for bag in getattr(strip, "channelbags", ()):
                out.extend(list(getattr(bag, "fcurves", ())))
    return out


def _euler_gimbal_filter(obj, undo_journal=None):
    """Unwrap 2*pi discontinuities across all Euler rotation F-curves (preserving Bezier handles + Undo)."""
    ad = obj.animation_data
    if ad is None or ad.action is None:
        return {"filtered_curves": 0, "unwrapped_keys": 0}
    curves = [fc for fc in _iter_action_fcurves(ad.action) if "rotation_euler" in fc.data_path]
    unwrapped = 0
    snapshots = []
    for fc in curves:
        kps = sorted(fc.keyframe_points, key=lambda k: k.co.x)
        if len(kps) < 2:
            continue
        prev_y = float(kps[0].co.y)
        if not math.isfinite(prev_y):
            continue
        curve_snap = []
        for kp in kps[1:]:
            orig_y = float(kp.co.y)
            if not math.isfinite(orig_y):
                continue
            y = orig_y
            while y - prev_y > math.pi:
                y -= 2.0 * math.pi
                unwrapped += 1
            while y - prev_y < -math.pi:
                y += 2.0 * math.pi
                unwrapped += 1
            delta = y - orig_y
            if abs(delta) > 1e-9:
                curve_snap.append((float(kp.co.x), orig_y, float(kp.handle_left.y), float(kp.handle_right.y)))
                kp.co.y = y
                kp.handle_left.y += delta
                kp.handle_right.y += delta
            prev_y = y
        if curve_snap:
            snapshots.append((fc.data_path, fc.array_index, curve_snap))
        fc.update()
    if undo_journal is not None and snapshots:
        oname = obj.name
        def _rb_egf(nm=oname, snaps=snapshots):
            o = bpy.data.objects.get(nm)
            if o is None or not o.animation_data or not o.animation_data.action:
                return
            by_key = {(fc.data_path, fc.array_index): fc for fc in _iter_action_fcurves(o.animation_data.action)}
            for dp, idx, k_list in snaps:
                fc = by_key.get((dp, idx))
                if fc is None:
                    continue
                for kx, oy, hl, hr in k_list:
                    for kp in fc.keyframe_points:
                        if abs(float(kp.co.x) - kx) < 1e-4:
                            kp.co.y, kp.handle_left.y, kp.handle_right.y = oy, hl, hr
                            break
                fc.update()
        undo_journal.append(_rb_egf)
    return {"filtered_curves": len(curves), "unwrapped_keys": unwrapped}


def _build_motion_arc_trail(scene, obj, f0, f1, step, undo_journal=None):
    """Bake 3D motion arc trajectory curve + keyframe bead markers for animation arc review."""
    prev_f = scene.frame_current
    pts = []
    try:
        for fr in range(int(f0), int(f1) + 1, max(1, int(step))):
            scene.frame_set(fr)
            pts.append(obj.matrix_world.translation.copy())
    finally:
        scene.frame_set(prev_f)

    cd = bpy.data.curves.new(f"{obj.name}_MotionArc_Data", type="CURVE")
    cd.dimensions = "3D"
    cd.bevel_depth = 0.015
    sp = cd.splines.new("POLY")
    if len(pts) > 1:
        sp.points.add(len(pts) - 1)
    for pt, cp in zip(pts, sp.points):
        cp.co = (pt.x, pt.y, pt.z, 1.0)
    arc_ob = bpy.data.objects.new(f"{obj.name}_MotionArc", cd)
    scene.collection.objects.link(arc_ob)
    if undo_journal is not None:
        anm = arc_ob.name
        def _rb_arc(nm=anm):
            o = bpy.data.objects.get(nm)
            if o is not None:
                c = o.data
                bpy.data.objects.remove(o, do_unlink=True)
                if c is not None and c.users == 0 and c.name in bpy.data.curves:
                    bpy.data.curves.remove(c)
        undo_journal.append(_rb_arc)
    arc_len = sum((pts[i + 1] - pts[i]).length for i in range(len(pts) - 1))
    return {"arc_object": arc_ob.name, "samples": len(pts), "arc_length_m": round(arc_len, 4)}


def _pose_save(arm_obj, pose_name, undo_journal=None):
    if arm_obj.type != "ARMATURE" or not arm_obj.pose:
        raise RefusalError("POSE_LIBRARY_SAVE requires an Armature object", code="VALIDATION")
    snap = {}
    for pb in arm_obj.pose.bones:
        snap[pb.name] = {
            "loc": [float(x) for x in pb.location],
            "rot_q": [float(x) for x in pb.rotation_quaternion],
            "rot_e": [float(x) for x in pb.rotation_euler],
            "scale": [float(x) for x in pb.scale],
        }
    pk = f"angelo_pose_{pose_name}"
    had_lib = pose_name in _POSE_LIBRARY.get(arm_obj.name, {})
    prev_lib = _POSE_LIBRARY.get(arm_obj.name, {}).get(pose_name)
    had_prop, prev_prop = pk in arm_obj, arm_obj.get(pk)
    _POSE_LIBRARY.setdefault(arm_obj.name, {})[pose_name] = snap
    arm_obj[pk] = json.dumps(snap)
    if undo_journal is not None:
        anm = arm_obj.name
        def _rb_ps(nm=anm, pn=pose_name, pkey=pk, hl=had_lib, pl=prev_lib, hp=had_prop, pp=prev_prop):
            if hl:
                _POSE_LIBRARY.setdefault(nm, {})[pn] = pl
            elif nm in _POSE_LIBRARY:
                _POSE_LIBRARY[nm].pop(pn, None)
            o = bpy.data.objects.get(nm)
            if o is not None:
                if hp:
                    o[pkey] = pp
                else:
                    o.pop(pkey, None)
        undo_journal.append(_rb_ps)
    return {"pose_name": pose_name, "bones_saved": len(snap)}


def _pose_apply(arm_obj, pose_name, blend=1.0, undo_journal=None):
    if arm_obj.type != "ARMATURE" or not arm_obj.pose:
        raise RefusalError("POSE_LIBRARY_APPLY requires an Armature object", code="VALIDATION")
    snap = _POSE_LIBRARY.get(arm_obj.name, {}).get(pose_name)
    if snap is None and f"angelo_pose_{pose_name}" in arm_obj:
        snap = json.loads(arm_obj[f"angelo_pose_{pose_name}"])
    if snap is None:
        raise RefusalError(f"Pose {pose_name!r} not found on {arm_obj.name}", code="VALIDATION")
    t = max(0.0, min(1.0, float(blend)))
    applied = 0
    prev_bones = {}
    for pb in arm_obj.pose.bones:
        rec = snap.get(pb.name)
        if not rec:
            continue
        prev_bones[pb.name] = (tuple(pb.location), tuple(pb.rotation_euler), tuple(pb.rotation_quaternion), tuple(pb.scale))
        for i in range(3):
            pb.location[i] = pb.location[i] * (1.0 - t) + rec["loc"][i] * t
            pb.rotation_euler[i] = pb.rotation_euler[i] * (1.0 - t) + rec["rot_e"][i] * t
            pb.scale[i] = pb.scale[i] * (1.0 - t) + rec["scale"][i] * t
        q0 = Quaternion(pb.rotation_quaternion).normalized()
        q1 = Quaternion(rec["rot_q"]).normalized()
        pb.rotation_quaternion = q0.slerp(q1, t)
        applied += 1
    if undo_journal is not None and prev_bones:
        anm = arm_obj.name
        def _rb_pa(nm=anm, old=prev_bones):
            o = bpy.data.objects.get(nm)
            if o is None or not o.pose:
                return
            for bn, (lo, re, rq, sc) in old.items():
                pb = o.pose.bones.get(bn)
                if pb is not None:
                    pb.location, pb.rotation_euler, pb.rotation_quaternion, pb.scale = lo, re, rq, sc
        undo_journal.append(_rb_pa)
    return {"pose_name": pose_name, "bones_applied": applied, "blend": t}


def _skin_weight_tool(mesh_obj, mode, prune_thr=0.01, max_inf=4, hammer_iters=2, undo_journal=None):
    """Precision Skin Weight Hammer (ring-1 Laplacian smoothing), Prune & Max-Influences Lock, or Normalize All."""
    if mesh_obj.type != "MESH" or not mesh_obj.vertex_groups:
        raise RefusalError("SKIN_WEIGHT_TOOL requires a mesh with vertex groups", code="VALIDATION")
    nv = len(mesh_obj.data.vertices)
    ng = len(mesh_obj.vertex_groups)
    orig_w = [[0.0] * ng for _ in range(nv)]
    for v in mesh_obj.data.vertices:
        for g in v.groups:
            if 0 <= g.group < ng:
                orig_w[v.index][g.group] = float(g.weight)
    orig_locks = [bool(vg.lock_weight) for vg in mesh_obj.vertex_groups]
    wmat = [row[:] for row in orig_w]

    changed = 0
    if mode == "HAMMER":
        adj = [[] for _ in range(nv)]
        for e in mesh_obj.data.edges:
            a, b = e.vertices[0], e.vertices[1]
            adj[a].append(b)
            adj[b].append(a)
        for _ in range(max(1, int(hammer_iters))):
            nxt = [row[:] for row in wmat]
            for vi in range(nv):
                nbs = adj[vi]
                if not nbs:
                    continue
                for gi in range(ng):
                    nxt[vi][gi] = sum(wmat[nb][gi] for nb in nbs) / float(len(nbs))
            wmat = nxt
            changed = nv

    for vi in range(nv):
        row = wmat[vi]
        if mode == "PRUNE_AND_LOCK":
            pairs = [(gi, w) for gi, w in enumerate(row) if w >= prune_thr]
            if not pairs:
                nz = [(gi, w) for gi, w in enumerate(row) if w > 0.0]
                if nz:
                    pairs = [max(nz, key=lambda x: x[1])]
            pairs.sort(key=lambda x: -x[1])
            keep = dict(pairs[:max_inf])
            if len(keep) < sum(1 for w in row if w > 0.0):
                changed += 1
            row = [keep.get(gi, 0.0) for gi in range(ng)]
        s = sum(row)
        if s > 1e-7:
            row = [w / s for w in row]
        wmat[vi] = row

    for gi, vg in enumerate(mesh_obj.vertex_groups):
        for vi in range(nv):
            w = wmat[vi][gi]
            if w > 1e-6:
                vg.add([vi], w, "REPLACE")
            else:
                vg.remove([vi])
        if mode == "PRUNE_AND_LOCK":
            vg.lock_weight = True
    if undo_journal is not None:
        mnm = mesh_obj.name
        def _rb_sw(nm=mnm, ow=orig_w, ol=orig_locks):
            o = bpy.data.objects.get(nm)
            if o is None or o.type != "MESH" or len(o.data.vertices) != len(ow):
                return
            for gi, vg in enumerate(o.vertex_groups):
                if gi < len(ol):
                    vg.lock_weight = ol[gi]
                if ow and gi < len(ow[0]):
                    for vi in range(len(ow)):
                        w = ow[vi][gi]
                        if w > 1e-6:
                            vg.add([vi], w, "REPLACE")
                        else:
                            vg.remove([vi])
        undo_journal.append(_rb_sw)
    return {"weight_mode": mode, "vertices_processed": nv, "modified_vertices": changed, "max_influences": max_inf}


def execute_anim_polish_live(scene, tgt, p, undo_journal=None):
    """Execute animation polish operation live in ``scene``."""
    op = p["operation"]
    if tgt is None:
        raise RefusalError(f"anim_polish_ops {op}: target_object not found", code="VALIDATION")
    if op == "EULER_GIMBAL_FILTER":
        return _euler_gimbal_filter(tgt, undo_journal=undo_journal)
    if op == "MOTION_ARC_TRAIL":
        return _build_motion_arc_trail(scene, tgt, p["frame_start"], p["frame_end"], p["step"], undo_journal=undo_journal)
    if op == "POSE_LIBRARY_SAVE":
        return _pose_save(tgt, p["pose_name"], undo_journal=undo_journal)
    if op == "POSE_LIBRARY_APPLY":
        return _pose_apply(tgt, p["pose_name"], p["pose_blend"], undo_journal=undo_journal)
    return _skin_weight_tool(tgt, p["weight_mode"], float(p["prune_threshold"]),
                             int(p["max_influences"]), int(p["hammer_iterations"]), undo_journal=undo_journal)


def apply_anim_polish_ops(context, operation):
    p = operation["parameters"]
    t_ref = p["target_object"]
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_anim_polish", []).append({"target_ref": t_ref, "params": dict(p)})
        _update_stage(context)
        return {"planned": True, "operation": p["operation"], "target_object": t_ref}
    tgt = context.scene.objects.get(t_ref)
    res = execute_anim_polish_live(context.scene, tgt, p)
    _update_stage(context)
    return {"operation": p["operation"], **res}
