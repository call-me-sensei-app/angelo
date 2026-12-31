# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Realistic Hair/Fur/Feather Grooming stack & Non-Humanoid Creature Auto-Rigging with terrain-adapting locomotion."""

import math
import random

import bmesh
import bpy
from mathutils import Euler, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .groom_rig_live import (
    animate_wings_and_spine,
    apply_groom_brush_stroke,
    attach_child_strands_geonodes,
    fit_creature_bounds_from_mesh,
    gait_phase_offset,
)
from .gpu_sim_ext_bridge import run_xpbd_strands_native
from .multiphysics_ops import _step_strand_xpbd
from .refusal_codes import RefusalError


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


def _sample_roots_by_area(obj, count, seed):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    bm.normal_update()
    tris = []
    areas = []
    mw = obj.matrix_world
    if abs(mw.determinant()) < 1e-12:
        bm.free()
        raise RefusalError("groom_stack_ops: scalp object has singular (zero-scale) transform", code="VALIDATION")
    nmat = mw.to_3x3().inverted().transposed()
    for f in bm.faces:
        if len(f.verts) != 3:
            continue
        p0, p1, p2 = mw @ f.verts[0].co, mw @ f.verts[1].co, mw @ f.verts[2].co
        area = 0.5 * (p1 - p0).cross(p2 - p0).length
        if area > 1e-8:
            nrm = (nmat @ f.normal).normalized()
            tris.append((p0, p1, p2, nrm))
            areas.append(area)
    bm.free()
    if not tris:
        return []
    cdf = np.cumsum(areas)
    cdf /= cdf[-1]
    rng = random.Random(int(seed))
    roots = []
    for _ in range(int(count)):
        idx = int(np.searchsorted(cdf, rng.random()))
        idx = min(idx, len(tris) - 1)
        p0, p1, p2, nrm = tris[idx]
        r1, r2 = math.sqrt(rng.random()), rng.random()
        pos = p0 * (1.0 - r1) + p1 * (r1 * (1.0 - r2)) + p2 * (r1 * r2)
        roots.append((pos, nrm))
    return roots


def _build_groom_splines(obj, p):
    gtype = p["groom_type"]
    count, segs = int(p["strand_count"]), int(p["segments_per_strand"])
    length = float(p["length"])
    part_x = float(p["parting_x"])
    clump_s, clump_n = float(p["clump_strength"]), int(p["clump_count"])
    curl_a, curl_f = float(p["curl_amplitude"]), float(p["curl_frequency"])
    frizz = float(p["frizz_strength"])
    cut_n = float(p["cut_mask_noise"])
    rng = random.Random(int(p["seed"]))

    roots = _sample_roots_by_area(obj, count, p["seed"])
    if not roots:
        return []

    mw = obj.matrix_world
    inv_mw = mw.inverted()
    mw_rot = mw.to_3x3()
    strands = []
    for pos, nrm in roots:
        # Head-local parting seam splits drape symmetrically regardless of head world transform!
        local_pos = inv_mw @ pos
        side = -1.0 if local_pos.x < part_x else 1.0
        part_local = Vector((side * 0.55, -0.15, -0.75))
        part_dir_raw = mw_rot @ part_local
        part_dir = part_dir_raw.normalized() if part_dir_raw.length > 1e-6 else Vector((side * 0.55, -0.15, -0.75)).normalized()
        l_var = length * max(0.2, 1.0 - cut_n * rng.random())
        pts = []
        t1 = nrm.orthogonal().normalized()
        t2 = nrm.cross(t1).normalized()
        phase = rng.uniform(0.0, 2.0 * math.pi)
        for k in range(segs):
            t = k / float(max(1, segs - 1))
            raw_d = nrm * (1.0 - t * 0.7) + part_dir * (t * 0.85)
            dir_v = raw_d.normalized() if raw_d.length > 1e-6 else part_dir
            pt = pos + dir_v * (t * l_var)
            if curl_a > 1e-6 and k > 0:
                ang = phase + t * curl_f * 2.0 * math.pi
                pt += (t1 * math.cos(ang) + t2 * math.sin(ang)) * (curl_a * t)
            if frizz > 1e-6 and k > 0:
                pt += Vector((rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0, 1))) * (frizz * t)
            pts.append(pt)
        strands.append(pts)

    # Hierarchical Clump Layer: pull each strand smoothly toward nearest guide clump
    if clump_s > 1e-4 and len(strands) > clump_n:
        guides = strands[:clump_n]
        kdt = KDTree(len(guides))
        for gi, g in enumerate(guides):
            kdt.insert(g[0], gi)
        kdt.balance()
        for si in range(clump_n, len(strands)):
            _co, gi, _d = kdt.find(strands[si][0])
            gpts = guides[gi]
            for k in range(1, segs):
                t = k / float(max(1, segs - 1))
                w = clump_s * (t ** 1.4)
                strands[si][k] = strands[si][k].lerp(gpts[k], w)

    # Optional coupled XPBD hair dynamics pass BEFORE procedural feather barbule attachment!
    if p.get("simulate_dynamics") and strands:
        grav = (0.0, 0.0, -9.81)
        wind = (0.4, 0.0, 0.0)
        sim_f = int(p.get("sim_frames", 8))
        npts = len(strands[0])
        if 2 <= npts <= 128 and all(len(s) == npts for s in strands):
            pos_b = np.array([[[v.x, v.y, v.z] for v in s] for s in strands], dtype=np.float32)
            vel_b = np.zeros_like(pos_b)
            rl_b = np.linalg.norm(pos_b[:, 1:, :] - pos_b[:, :-1, :], axis=2).astype(np.float32)
            nat = run_xpbd_strands_native(
                pos_b, vel_b, rl_b, frames=sim_f, substeps=2, iters=4, dt=1.0 / 24.0,
                compliance_stretch=1e-4, compliance_bend=4e-3, damping=0.5,
                gravity=grav, wind=wind, floor_z=-1e6,
            )
            if nat is not None:
                out_p, _out_v, _bk = nat
                strands = [[Vector(row) for row in out_p[i]] for i in range(len(strands))]
                sim_f = 0
        if sim_f > 0:
            grav_v = np.array(grav, dtype=np.float64)
            wind_v = np.array(wind, dtype=np.float64)
            for idx, pts in enumerate(strands):
                arr = np.array([tuple(v) for v in pts], dtype=np.float64)
                segs_l = np.linalg.norm(arr[1:] - arr[:-1], axis=1)
                inv_m = np.ones(len(arr), dtype=np.float64)
                inv_m[0] = 0.0
                st = {"pos": arr, "vel": np.zeros_like(arr), "rest": segs_l, "inv_m": inv_m}
                for _ in range(sim_f):
                    _step_strand_xpbd(st, 1.0 / 48.0, grav_v, wind_v, 0.92, 0.25, -1e6, [])
                strands[idx] = [Vector(row) for row in st["pos"]]

    # Procedural Feathers: attach paired angled barbule splines along post-dynamics rachis shaft!
    if gtype == "PROCEDURAL_FEATHERS":
        feather_splines = []
        for pts in strands[:max(4, min(len(strands), 48))]:
            feather_splines.append(pts)
            for k in range(1, len(pts) - 1):
                t = k / float(len(pts) - 1)
                seg_v = pts[k] - pts[k - 1]
                tang = seg_v.normalized() if seg_v.length > 1e-6 else Vector((0.0, 0.0, -1.0))
                side_v = tang.cross(Vector((0.0, 1.0, 0.0)))
                if side_v.length < 1e-5:
                    side_v = tang.cross(Vector((1.0, 0.0, 0.0)))
                side_v.normalize()
                vane_w = length * 0.22 * (math.sin(math.pi * t) ** 0.65)
                for sgn in (-1.0, 1.0):
                    tip = pts[k] + (side_v * sgn + tang * 0.55).normalized() * vane_w
                    feather_splines.append([pts[k].copy(), tip])
        strands = feather_splines

    return [[tuple(v) for v in s] for s in strands]


def materialize_groom_curve(scene, name, splines_pts, bevel_r=0.004, reuse_obj=None,
                            child_multiplier=1, brush_cfg=None, seed=19):
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = float(bevel_r)
    for pts in splines_pts:
        if len(pts) < 2:
            continue
        sp = cu.splines.new("POLY")
        sp.points.add(len(pts) - 1)
        n = len(pts)
        for i, co in enumerate(pts):
            sp.points[i].co = (float(co[0]), float(co[1]), float(co[2]), 1.0)
            sp.points[i].radius = max(0.12, 1.0 - 0.85 * (i / float(max(1, n - 1))))
    if reuse_obj is not None:
        reuse_obj.data = cu
        obj = reuse_obj
    else:
        obj = bpy.data.objects.new(name, cu)
        scene.collection.objects.link(obj)
    if brush_cfg and brush_cfg.get("brush_mode", "NONE") != "NONE":
        apply_groom_brush_stroke(
            obj, brush_cfg["brush_mode"], brush_cfg.get("brush_origin", [0, 0, 0]),
            brush_cfg.get("brush_direction", [0, 0, -1]),
            radius=brush_cfg.get("brush_radius", 0.18), strength=brush_cfg.get("brush_strength", 0.65),
        )
    if int(child_multiplier) > 1:
        attach_child_strands_geonodes(obj, child_multiplier=int(child_multiplier), seed=seed)
    return obj


def apply_groom_stack_ops(context, obj, operation):
    """Generate layered hair/fur/feather splines, fit a Prefab Quad Scalp, or export existing CURVES to Maya XGen."""
    p = operation["parameters"]
    gtype = str(p.get("groom_type") or "REALISTIC_HAIR").upper()
    if gtype == "FIT_PREFAB_SCALP":
        _mesh(context, obj, readonly=True)
        from .studios.anyhair.prefab_scalp import fit_prefab_scalp_to_mesh
        gname = p.get("groom_name") or f"{obj.name[:36]}_PrefabScalp"
        preset = str(p.get("prefab_preset") or "AUTO").upper()
        res = int(p.get("prefab_resolution", 32))
        axis = str(p.get("facing_axis") or "-Y").upper()
        axis = "-Y" if axis == "AUTO" else axis
        try:
            if hasattr(context, "track_id") and hasattr(context, "extras"):
                # Compute & validate BVH fit on staged mesh with zero staged object mutation; materialize on live commit.
                dg = context.depsgraph() if hasattr(context, "depsgraph") else None
                _s_obj, info = fit_prefab_scalp_to_mesh(
                    context.scene, obj, head_obj=obj, preset=preset, resolution=res,
                    forward_axis=axis, name=gname, depsgraph=dg, materialize=False,
                )
                payload = info.pop("_payload")
                context.extras.setdefault("v300_prefab_scalp_builds", []).append(payload)
            else:
                _s_obj, info = fit_prefab_scalp_to_mesh(
                    context.scene, obj, head_obj=obj, preset=preset, resolution=res,
                    forward_axis=axis, name=gname,
                )
        except ValueError as exc:
            raise RefusalError(f"groom_stack_ops FIT_PREFAB_SCALP: {exc}", code="VALIDATION") from exc
        _update_stage(context)
        return _readback(obj, operation, groom={"groom_type": gtype, **info})

    if gtype == "EXPORT_XGEN":
        if obj is None or obj.type != "CURVES":
            raise RefusalError("groom_stack_ops EXPORT_XGEN requires a Blender CURVES target", code="VALIDATION")
        from .studios.anyhair.xgen_io import xgen_bundle_paths
        from .studios.anyhair.export_xgen import export_groom_xgen
        raw_p = str(p.get("export_xgen_path") or "").strip()
        surf = getattr(obj.data, "surface", None)
        if surf is None and obj.get("angelo_scalp_object"):
            surf = bpy.data.objects.get(str(obj["angelo_scalp_object"]))
        has_scalp = bool(surf is not None and surf.type == "MESH" and surf.data is not None and len(surf.data.polygons) > 0)
        abs_abc, scalp_p, script_p = xgen_bundle_paths(raw_p, include_scalp=has_scalp, include_script=True, enforce_path_guard=True)
        prof = str(p.get("xgen_profile") or "GUIDES").upper()
        smode = str(p.get("xgen_scale_mode") or "SCENE_METERS_TO_CM").upper()
        scm = float(p.get("xgen_scale_cm", 100.0))
        if hasattr(context, "track_id") and hasattr(context, "extras"):
            context.extras.setdefault("v330_pending_groom_xgens", []).append({
                "object_ref": operation.get("target"), "object_name": obj.name,
                "object_uid": int(getattr(obj, "session_uid", -1)), "filepath": abs_abc,
                "profile": prof, "scale_mode": smode, "custom_scale_cm": scm,
            })
            return _readback(obj, operation, groom={
                "groom_type": gtype, "deferred_export": True, "profile": prof,
                "filepath": abs_abc, "scalp_path": scalp_p, "script_path": script_p,
            })
        res = export_groom_xgen(obj, abs_abc, profile=prof, scale_mode=smode, custom_scale_cm=scm)
        return _readback(obj, operation, groom={"groom_type": gtype, **res})

    _mesh(context, obj)
    splines = _build_groom_splines(obj, p)
    gname = p.get("groom_name") or "Angelo_Groom"
    bevel_r = 0.002 if p["groom_type"] == "FUR_COAT" else (0.005 if p["groom_type"] == "PROCEDURAL_FEATHERS" else 0.0035)
    cmult = int(p.get("child_multiplier", 1))
    bcfg = {
        "brush_mode": p.get("brush_mode", "NONE"),
        "brush_origin": p.get("brush_origin", [0, 0, 0]),
        "brush_direction": p.get("brush_direction", [0, 0, -1]),
        "brush_radius": p.get("brush_radius", 0.18),
        "brush_strength": p.get("brush_strength", 0.65),
    }
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_groom_builds", []).append({
            "name": gname, "splines": splines, "bevel_r": bevel_r,
            "child_multiplier": cmult, "brush_cfg": bcfg, "seed": int(p.get("seed", 19)),
        })
    else:
        materialize_groom_curve(context.scene, gname, splines, bevel_r=bevel_r,
                                child_multiplier=cmult, brush_cfg=bcfg, seed=int(p.get("seed", 19)))
    _update_stage(context)
    return _readback(obj, operation, groom={
        "groom_name": gname, "groom_type": p["groom_type"],
        "strand_count": len(splines), "child_multiplier": cmult,
        "effective_strands": len(splines) * max(1, cmult),
        "points_total": sum(len(s) for s in splines),
    })


def _terrain_height_normal(bvh, x, y, default_z=0.0):
    if bvh is None:
        return default_z, Vector((0.0, 0.0, 1.0))
    loc, nrm, _idx, _dist = bvh.ray_cast(Vector((x, y, 500.0)), Vector((0.0, 0.0, -1.0)), 1000.0)
    if loc is not None:
        return float(loc.z), (nrm.normalized() if nrm.length > 1e-6 else Vector((0.0, 0.0, 1.0)))
    return default_z, Vector((0.0, 0.0, 1.0))


def materialize_creature_rig(scene, p, terrain_obj=None, target_mesh=None):
    """Build articulated non-humanoid Armature with mesh-fit bounds & multi-gait terrain locomotion."""
    ctype = p["creature_type"]
    gait = str(p.get("gait") or "WALK").upper()
    rname = p.get("rig_name") or "Angelo_CreatureRig"
    blen, bhgt, fit_origin = fit_creature_bounds_from_mesh(target_mesh, p["body_length"], p["body_height"])
    legs = int(p["leg_count"])
    if ctype == "ARACHNID":
        legs = max(6, legs if legs >= 6 else 8)
    elif ctype == "HEXAPOD":
        legs = 6
    elif ctype == "SERPENTINE":
        legs = 0
    elif ctype == "QUADRUPED":
        legs = 4
    elif ctype == "WINGED_CREATURE":
        legs = max(2, min(4, legs))

    arm_data = bpy.data.armatures.new(f"{rname}_Data")
    arm_obj = bpy.data.objects.new(rname, arm_data)
    arm_obj.location = fit_origin
    scene.collection.objects.link(arm_obj)
    vl = scene.view_layers[0]
    prev_act = vl.objects.active
    leg_names = []
    with bpy.context.temp_override(scene=scene, view_layer=vl, active_object=arm_obj, object=arm_obj):
        vl.objects.active = arm_obj
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            eb = arm_data.edit_bones
            root = eb.new("Root")
            root.head, root.tail = (0.0, 0.0, bhgt), (0.0, 0.25 * blen, bhgt)
            spine_n = 8 if ctype == "SERPENTINE" else 4
            prev_b = root
            for s in range(spine_n):
                sb = eb.new(f"Spine_{s:02d}")
                y0 = -0.5 * blen + (s / float(spine_n)) * blen
                y1 = -0.5 * blen + ((s + 1) / float(spine_n)) * blen
                sb.head, sb.tail = (0.0, y0, bhgt), (0.0, y1, bhgt)
                sb.parent = prev_b
                prev_b = sb
            head_b = eb.new("Head")
            head_b.head, head_b.tail = (0.0, 0.5 * blen, bhgt), (0.0, 0.72 * blen, bhgt + 0.1 * bhgt)
            head_b.parent = prev_b

            pairs = max(0, legs // 2)
            for pi in range(pairs):
                y_hip = -0.35 * blen + (pi / float(max(1, pairs - 1))) * (0.7 * blen) if pairs > 1 else 0.0
                for side_s, sx in (("L", -1.0), ("R", 1.0)):
                    x_hip = sx * (0.28 * blen)
                    x_foot = sx * (0.48 * blen if ctype in {"ARACHNID", "HEXAPOD"} else 0.26 * blen)
                    upper = eb.new(f"Leg_{pi}_{side_s}_Upper")
                    upper.head, upper.tail = (x_hip, y_hip, bhgt), (0.5 * (x_hip + x_foot), y_hip - 0.06 * blen, 0.52 * bhgt)
                    upper.parent = root
                    lower = eb.new(f"Leg_{pi}_{side_s}_Lower")
                    lower.head, lower.tail = upper.tail.copy(), (x_foot, y_hip, 0.08 * bhgt)
                    lower.parent = upper
                    foot = eb.new(f"Foot_{pi}_{side_s}")
                    foot.head, foot.tail = (x_foot, y_hip, 0.08 * bhgt), (x_foot, y_hip + 0.12 * blen, 0.0)
                    foot.parent = lower
                    l1 = max(1e-3, (upper.tail - upper.head).length)
                    l2 = max(1e-3, (lower.tail - lower.head).length)
                    leg_names.append((pi, side_s, upper.name, lower.name, foot.name, x_foot, y_hip, l1, l2))

            if ctype == "WINGED_CREATURE":
                for side_s, sx in (("L", -1.0), ("R", 1.0)):
                    w1 = eb.new(f"Wing_{side_s}_Inner")
                    w1.head, w1.tail = (sx * 0.2 * blen, 0.1 * blen, bhgt), (sx * 0.9 * blen, 0.0, bhgt + 0.2 * bhgt)
                    w1.parent = root
                    w2 = eb.new(f"Wing_{side_s}_Outer")
                    w2.head, w2.tail = w1.tail.copy(), (sx * 1.65 * blen, -0.1 * blen, bhgt + 0.1 * bhgt)
                    w2.parent = w1
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
            if prev_act is not None and prev_act.name in vl.objects:
                vl.objects.active = prev_act

    min_foot_clearance = 0.0
    if p.get("generate_walk_cycle"):
        bvh = None
        if terrain_obj is not None and terrain_obj.type == "MESH":
            bm = bmesh.new()
            bm.from_mesh(terrain_obj.data)
            bmesh.ops.transform(bm, matrix=terrain_obj.matrix_world, verts=bm.verts)
            bvh = BVHTree.FromBMesh(bm)
            bm.free()

        n_frames = int(p["cycle_frames"])
        stride, step_h = float(p["stride_length"]), float(p["step_height"])
        for f in range(1, n_frames + 1):
            phase = (f - 1) / float(max(1, n_frames))
            y_prog = phase * stride
            gz, gn = _terrain_height_normal(bvh, 0.0, y_prog, 0.0)
            pb_root = arm_obj.pose.bones["Root"]
            pb_root.rotation_mode = "XYZ"
            root_z_off = gz + 0.04 * math.sin(phase * 4.0 * math.pi)
            pb_root.location = (0.0, y_prog, root_z_off)
            pb_root.rotation_euler = Euler((math.atan2(-gn.y, max(1e-4, gn.z)), math.atan2(gn.x, max(1e-4, gn.z)), 0.0), "XYZ")
            pb_root.keyframe_insert("location", frame=f)
            pb_root.keyframe_insert("rotation_euler", frame=f)

            for pi, side_s, u_name, l_name, f_name, xf, yf, l1, l2 in leg_names:
                p_off = gait_phase_offset(gait, pi, side_s)
                g_t = (phase + p_off) % 1.0
                swing = g_t < 0.45
                lift = step_h * math.sin(math.pi * (g_t / 0.45)) if swing else 0.0
                fwd = (g_t / 0.45 - 0.5) * stride if swing else (0.5 - (g_t - 0.45) / 0.55) * stride
                fgz, _fn = _terrain_height_normal(bvh, xf, yf + y_prog + fwd, gz)
                foot_z = fgz + lift
                # Analytical 2-bone IK (law of cosines) for upper/lower leg pitch
                hip_z = bhgt + root_z_off
                dz = max(0.05, hip_z - foot_z)
                d_reach = min(l1 + l2 - 1e-3, max(abs(l1 - l2) + 1e-3, math.hypot(fwd, dz)))
                cos_knee = max(-1.0, min(1.0, (l1 * l1 + l2 * l2 - d_reach * d_reach) / (2.0 * l1 * l2)))
                knee_bend = math.pi - math.acos(cos_knee)
                cos_hip = max(-1.0, min(1.0, (l1 * l1 + d_reach * d_reach - l2 * l2) / (2.0 * l1 * d_reach)))
                hip_pitch = math.atan2(fwd, dz) + math.acos(cos_hip) - 0.25
                pb_u = arm_obj.pose.bones[u_name]
                pb_u.rotation_mode = "XYZ"
                pb_u.rotation_euler = Euler((hip_pitch * 0.5, 0.0, 0.0), "XYZ")
                pb_u.keyframe_insert("rotation_euler", frame=f)
                pb_l = arm_obj.pose.bones[l_name]
                pb_l.rotation_mode = "XYZ"
                pb_l.rotation_euler = Euler((-knee_bend * 0.45, 0.0, 0.0), "XYZ")
                pb_l.keyframe_insert("rotation_euler", frame=f)
                pb_f = arm_obj.pose.bones[f_name]
                pb_f.location = (0.0, 0.0, max(0.0, foot_z - gz))
                pb_f.keyframe_insert("location", frame=f)
            animate_wings_and_spine(arm_obj, gait, f, phase)

        # Measure REAL evaluated world-space foot clearance against terrain BVH (non-tautological!)
        orig_f = scene.frame_current
        clearances = []
        try:
            for f in range(1, n_frames + 1):
                scene.frame_set(f)
                vl.update()
                for _pi, _ss, _un, _ln, f_name, _xf, _yf, _l1, _l2 in leg_names:
                    fw_pos = arm_obj.matrix_world @ arm_obj.pose.bones[f_name].tail
                    tgz, _tn = _terrain_height_normal(bvh, fw_pos.x, fw_pos.y, 0.0)
                    clearances.append(float(fw_pos.z - tgz))
        finally:
            scene.frame_set(orig_f)
        min_foot_clearance = min(clearances) if clearances else 0.0

    return arm_obj, len(arm_data.bones), round(float(min_foot_clearance), 5)


def apply_creature_rig_locomotion(context, operation):
    """Build articulated non-humanoid creature rig & terrain-adapting walk cycle."""
    p = operation["parameters"]
    terrain = _resolve_obj(context, context.scene, p.get("terrain_object"))
    tmesh = _resolve_obj(context, context.scene, p.get("target_mesh"))
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_creature_rigs", []).append({
            "params": dict(p), "terrain_ref": p.get("terrain_object"), "mesh_ref": p.get("target_mesh"),
        })
        _update_stage(context)
        return {"planned": True, "rig_name": p["rig_name"], "creature_type": p["creature_type"], "gait": p.get("gait", "WALK")}
    arm_obj, b_cnt, min_clr = materialize_creature_rig(context.scene, p, terrain_obj=terrain, target_mesh=tmesh)
    _update_stage(context)
    return {"rig_name": arm_obj.name, "creature_type": p["creature_type"], "gait": p.get("gait", "WALK"),
            "bone_count": b_cnt, "min_foot_clearance": min_clr}
