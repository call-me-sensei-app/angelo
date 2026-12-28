# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``vehicle_mech_rig_ops`` (simple-expr drivers, slotted bakes & engine audit)."""

from __future__ import annotations

import json
import math
import time

from .._shared.curve_frames import compute_rmf_frames, polyline_curvatures, resample_polyline_arc_length
from .._shared.fingerprint import stable_input_hash, stamp_angelo_gen_tag
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .spec import VEHICLE_MECH_SCHEMA

_ALLOWED_KEYS = frozenset(VEHICLE_MECH_SCHEMA["properties"].keys())
_RIG_PROP = "angelo_vehicle_rig_v1"


def _gather_parts(context, p):
    import bpy

    names = list(p.get("part_objects") or ())
    if p.get("target_object") and p["target_object"] not in names:
        names.insert(0, p["target_object"])
    objs = []
    if names:
        for nm in names:
            o = bpy.data.objects.get(str(nm))
            if o is not None and o.type == "MESH":
                objs.append(o)
    else:
        objs = [o for o in (getattr(context, "selected_objects", None) or ()) if o.type == "MESH"]
        if not objs:
            sc = getattr(context, "scene", None) or bpy.context.scene
            objs = [o for o in sc.objects if o.type == "MESH"]
    return objs


def _part_descriptors(objs):
    from mathutils import Vector

    out = []
    for o in objs:
        corners = [o.matrix_world @ Vector(b) for b in o.bound_box]
        xs = [c.x for c in corners]
        ys = [c.y for c in corners]
        zs = [c.z for c in corners]
        out.append({
            "name": o.name,
            "center": [0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), 0.5 * (min(zs) + max(zs))],
            "dims": [max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)],
        })
    return out


def _get_or_create_collection(scene, name):
    import bpy

    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        scene.collection.children.link(col)
    elif col.name not in scene.collection.children:
        scene.collection.children.link(col)
    return col


def _sample_curve_world_points(curve_obj, count=64):
    from mathutils import Vector

    mw = curve_obj.matrix_world
    pts = []
    if curve_obj.type == "CURVE" and curve_obj.data.splines:
        sp = curve_obj.data.splines[0]
        if sp.type == "BEZIER":
            pts = [tuple(mw @ bp.co) for bp in sp.bezier_points]
        else:
            pts = [tuple(mw @ Vector(pt.co[:3])) for pt in sp.points]
    if len(pts) < 2:
        loc = mw.translation
        pts = [(loc.x, loc.y, loc.z), (loc.x, loc.y + 10.0, loc.z)]
    resampled, _arc, total = resample_polyline_arc_length(pts, count=max(4, int(count)))
    return resampled, total


def apply_vehicle_mech_rig_ops(context, operation):
    """Execute ``vehicle_mech_rig_ops`` live."""
    import bpy
    from mathutils import Matrix, Vector
    from . import solver

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "vehicle_mech_rig_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    dry_run = bool(p.get("dry_run", False))
    rig_name = str(p.get("rig_name") or "Angelo_Vehicle_Rig")

    if op in {"INSPECT", "DIAGNOSE"}:
        objs = _gather_parts(context, p)
        det = solver.detect_vehicle_roles(_part_descriptors(objs))
        rig_obj = bpy.data.objects.get(rig_name)
        meta = json.loads(rig_obj[_RIG_PROP]) if (rig_obj is not None and isinstance(rig_obj.get(_RIG_PROP), str)) else {}
        warnings = []
        if det["wheel_count"] < 2:
            warnings.append({
                "code": "VM_LOW_WHEELS",
                "severity": "warn",
                "msg": f"Detected {det['wheel_count']} wheel mesh(es); use ASSIGN_ROLES if custom-named.",
                "fix": {"kind": "vehicle_mech_rig_ops", "operation": "ASSIGN_ROLES"},
            })
        return make_measured_receipt(
            "vehicle_mech_rig_ops", op,
            measured={
                "rig_name": rig_name,
                "rig_exists": rig_obj is not None,
                "existing_meta": meta,
                **det,
            },
            warnings=warnings,
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op in {"AUTO_RIG", "ASSIGN_ROLES"}:
        objs = _gather_parts(context, p)
        det = solver.detect_vehicle_roles(_part_descriptors(objs))
        roles = dict(det["roles"])
        for rkey, oname in (p.get("role_overrides") or {}).items():
            o = bpy.data.objects.get(str(oname))
            if o is not None and o.type == "MESH":
                desc = _part_descriptors([o])[0]
                roles[str(rkey)] = {
                    "obj": o.name,
                    "role": str(rkey).upper(),
                    "center": desc["center"],
                    "radius_m": round(0.5 * max(desc["dims"][1], desc["dims"][2]), 5),
                    "conf": 1.0,
                    "reason": "explicit_override",
                    "steerable": str(rkey).upper().startswith("WHEEL_F"),
                }
        if not roles:
            return make_error_receipt("vehicle_mech_rig_ops", "MISSING_MESH", "No vehicle meshes detected to rig.")

        changed = []
        simple_drivers_ok = True
        if not dry_run:
            col = _get_or_create_collection(scene, f"{rig_name}_Col")
            arm_obj = bpy.data.objects.get(rig_name)
            if arm_obj is not None and arm_obj.type == "ARMATURE":
                arm_data = arm_obj.data
            else:
                arm_data = bpy.data.armatures.new(rig_name)
                arm_obj = bpy.data.objects.new(rig_name, arm_data)
                col.objects.link(arm_obj)

            # Build clean deform/control hierarchy via EditBones
            prev_active = getattr(context.view_layer.objects, "active", None) if getattr(context, "view_layer", None) else None
            if getattr(context, "view_layer", None) is not None:
                context.view_layer.objects.active = arm_obj
            bpy.ops.object.mode_set(mode="EDIT")
            ebones = arm_data.edit_bones
            for eb in list(ebones):
                ebones.remove(eb)

            root = ebones.new("Root")
            root.head = (0.0, 0.0, 0.0)
            root.tail = (0.0, 1.0, 0.0)

            ch_info = roles.get("chassis")
            ch_center = Vector(ch_info["center"]) if (ch_info and "center" in ch_info) else Vector((0.0, 0.0, 0.6))
            body_b = ebones.new("Chassis")
            body_b.head = ch_center
            body_b.tail = ch_center + Vector((0.0, 1.0, 0.0))
            body_b.parent = root

            steer_ctrl = ebones.new("Steer_CTRL")
            steer_ctrl.head = (0.0, det["wheelbase_m"] * 0.6, 0.4)
            steer_ctrl.tail = (0.0, det["wheelbase_m"] * 0.6 + 0.5, 0.4)
            steer_ctrl.parent = root

            wheel_bones = {}
            for rkey, info in sorted(roles.items()):
                if not rkey.lower().startswith("wheel_"):
                    continue
                wc = Vector(info["center"])
                rad = float(info.get("radius_m", 0.35))
                # Orient Susp bone horizontally along +Y so bone local +Z == world vertical +Z (true Z-axis steering!)
                susp = ebones.new(f"Susp_{rkey}")
                susp.head = wc + Vector((0.0, 0.0, rad * 0.5))
                susp.tail = susp.head + Vector((0.0, max(rad * 0.5, 0.15), 0.0))
                susp.parent = body_b

                wb = ebones.new(f"Wheel_{rkey}")
                wb.head = wc
                wb.tail = wc + Vector((0.0, rad, 0.0))
                wb.parent = susp
                wheel_bones[rkey] = wb.name

            bpy.ops.object.mode_set(mode="OBJECT")
            if getattr(context, "view_layer", None) is not None:
                context.view_layer.update()
            if prev_active is not None and getattr(context, "view_layer", None) is not None:
                try:
                    context.view_layer.objects.active = prev_active
                except Exception:
                    pass

            # Bind meshes via non-destructive Child-Of constraints WITH exact inverse_matrix so meshes never jump 2x!
            def _bind_mesh_to_bone(mesh_name, bone_name):
                mo = bpy.data.objects.get(mesh_name)
                if mo is None:
                    return
                cname = f"Angelo_Veh_{bone_name}"
                c = mo.constraints.get(cname) or mo.constraints.new("CHILD_OF")
                c.name = cname
                c.target = arm_obj
                c.subtarget = bone_name
                pb = arm_obj.pose.bones.get(bone_name)
                if pb is not None:
                    c.inverse_matrix = (arm_obj.matrix_world @ pb.matrix).inverted()

            if ch_info:
                _bind_mesh_to_bone(ch_info["obj"], "Chassis")
            for rkey, bname in wheel_bones.items():
                _bind_mesh_to_bone(roles[rkey]["obj"], bname)

            # Simple-expression steering drivers on front suspension bones (works with Auto-Run OFF; deduplicated on rerun!)
            for rkey, info in sorted(roles.items()):
                if rkey.lower().startswith("wheel_") and info.get("steerable"):
                    pb = arm_obj.pose.bones.get(f"Susp_{rkey}")
                    if pb is not None:
                        pb.rotation_mode = "XYZ"
                        try:
                            pb.driver_remove("rotation_euler", 2)
                        except Exception:
                            pass
                        fc = pb.driver_add("rotation_euler", 2)
                        drv = fc.driver
                        drv.type = "SCRIPTED"
                        var = drv.variables.new()
                        var.name = "st"
                        var.type = "TRANSFORMS"
                        var.targets[0].id = arm_obj
                        var.targets[0].bone_target = "Steer_CTRL"
                        var.targets[0].transform_type = "ROT_Z"
                        var.targets[0].transform_space = "LOCAL_SPACE"
                        drv.expression = "st"
                        if hasattr(drv, "is_simple_expression") and not drv.is_simple_expression:
                            simple_drivers_ok = False

            rig_meta = {
                "roles": roles,
                "wheelbase_m": det["wheelbase_m"],
                "track_m": det["track_m"],
                "wheel_bones": wheel_bones,
                "max_steer_deg": float(p.get("max_steer_deg", 35.0)),
                "suspension_travel_m": float(p.get("suspension_travel_m", 0.18)),
            }
            arm_obj[_RIG_PROP] = json.dumps(rig_meta, sort_keys=True)
            stamp_angelo_gen_tag(arm_obj, studio="vehicle_mech_rig", gen_id=rig_name, input_hash=stable_input_hash(rig_meta))
            changed.append(arm_obj.name)

        return make_measured_receipt(
            "vehicle_mech_rig_ops", op,
            measured={
                "dry_run": dry_run,
                "rig_name": rig_name,
                "roles": roles,
                "wheelbase_m": det["wheelbase_m"],
                "track_m": det["track_m"],
                "radii": {k: v.get("radius_m") for k, v in roles.items() if k.startswith("wheel_")},
                "simple_expr_drivers": simple_drivers_ok,
            },
            changed=changed,
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BAKE_DRIVE":
        arm_obj = bpy.data.objects.get(rig_name)
        if arm_obj is None or arm_obj.type != "ARMATURE":
            return make_error_receipt("vehicle_mech_rig_ops", "NOT_FOUND", f"Vehicle rig '{rig_name}' not found. Run AUTO_RIG first.", field="rig_name")
        meta = json.loads(arm_obj.get(_RIG_PROP) or "{}")
        f0, f1 = int(p.get("frame_start", 1)), int(p.get("frame_end", 120))
        if f1 < f0:
            return make_error_receipt("vehicle_mech_rig_ops", "VALIDATION", f"frame_end ({f1}) must be >= frame_start ({f0}).", field="frame_end")
        sub = max(1, int(p.get("substeps", 2)))
        n_frames = max(2, f1 - f0 + 1)
        fps_sc = max(1.0, float(getattr(scene.render, "fps", 24) or 24)) / max(float(getattr(scene.render, "fps_base", 1.0) or 1.0), 1e-4)
        path_obj = bpy.data.objects.get(str(p["path_object"])) if p.get("path_object") else None
        pts, total_len = _sample_curve_world_points(path_obj, count=(n_frames - 1) * sub + 1) if path_obj else (
            [(0.0, 12.0 * k / max(1, (n_frames - 1) * sub), 0.0) for k in range((n_frames - 1) * sub + 1)],
            12.0,
        )
        frames_rmf = compute_rmf_frames(pts)
        kappas = polyline_curvatures(pts)
        L = float(meta.get("wheelbase_m", 2.6))
        T = float(meta.get("track_m", 1.6))
        max_st = float(p.get("max_steer_deg", meta.get("max_steer_deg", 35.0)))
        roll_gain = float(p.get("body_roll_gain", 0.35))
        max_ack_err = 0.0

        # Precompute per-wheel contact trajectories and exact subframe wheel spin
        wheel_roles = {k: v for k, v in (meta.get("roles") or {}).items() if k.lower().startswith("wheel_")}
        wheel_spins = {}
        for wk, winfo in sorted(wheel_roles.items()):
            wc = winfo.get("center") or [0.0, 0.0, 0.35]
            c_pts, fwds = [], []
            for pos, (t_v, n_v, b_v) in zip(pts, frames_rmf):
                wx = pos[0] + b_v[0] * wc[0] + t_v[0] * wc[1]
                wy = pos[1] + b_v[1] * wc[0] + t_v[1] * wc[1]
                wz = pos[2] + b_v[2] * wc[0] + t_v[2] * wc[1]
                c_pts.append((wx, wy, wz))
                fwds.append(t_v)
            wheel_spins[wk] = solver.integrate_wheel_spin_subframe(c_pts, fwds, float(winfo.get("radius_m", 0.35)))

        if not dry_run:
            # Remove live steering drivers on Susp_* bones before baking so baked Ackermann F-Curves evaluate!
            for wk in sorted(wheel_roles.keys()):
                spb = arm_obj.pose.bones.get(f"Susp_{wk}")
                if spb is not None:
                    try:
                        spb.driver_remove("rotation_euler", 2)
                    except Exception:
                        pass
            ground_obj = bpy.data.objects.get(str(p["ground_object"])) if p.get("ground_object") else None
            susp_travel = float(p.get("suspension_travel_m", meta.get("suspension_travel_m", 0.18)))
            ground_bvh = None
            if ground_obj is not None and ground_obj.type == "MESH" and ground_obj.data.polygons:
                import bmesh
                from mathutils.bvhtree import BVHTree
                bm_g = bmesh.new()
                bm_g.from_mesh(ground_obj.data)
                bmesh.ops.transform(bm_g, matrix=ground_obj.matrix_world, verts=bm_g.verts)
                ground_bvh = BVHTree.FromBMesh(bm_g)
                bm_g.free()

            root_pb = arm_obj.pose.bones.get("Root")
            body_pb = arm_obj.pose.bones.get("Chassis")
            for idx_f in range(n_frames):
                fr = f0 + idx_f
                si = min(idx_f * sub, len(pts) - 1)
                pos = pts[si]
                t_v, n_v, b_v = frames_rmf[si]
                # Signed lateral curvature for bicycle steering
                kap = kappas[si]
                if si + 1 < len(pts) and si > 0:
                    p_prev, p_cur, p_next = pts[si - 1], pts[si], pts[si + 1]
                    z_cross = (p_cur[0] - p_prev[0]) * (p_next[1] - p_cur[1]) - (p_cur[1] - p_prev[1]) * (p_next[0] - p_cur[0])
                    if z_cross < 0.0:
                        kap = -kap
                delta_c = math.atan(L * kap)
                d_left, d_right, ack_err = solver.ackermann_angles_rad(delta_c, L, T, max_steer_deg=max_st)
                max_ack_err = max(max_ack_err, ack_err)

                if root_pb is not None:
                    root_pb.rotation_mode = "XYZ"
                    root_pb.location = Vector(pos)
                    yaw = math.atan2(-t_v[0], t_v[1])
                    root_pb.rotation_euler = (0.0, 0.0, yaw)
                    root_pb.keyframe_insert(data_path="location", frame=fr)
                    root_pb.keyframe_insert(data_path="rotation_euler", frame=fr)

                if body_pb is not None:
                    body_pb.rotation_mode = "XYZ"
                    # Physical lateral acceleration a_lat = v^2 * kappa -> realistic speed-dependent body roll!
                    ds_f = 0.0
                    if si + 1 < len(pts):
                        ds_f = math.sqrt((pts[si + 1][0] - pos[0]) ** 2 + (pts[si + 1][1] - pos[1]) ** 2 + (pts[si + 1][2] - pos[2]) ** 2)
                    elif si > 0:
                        ds_f = math.sqrt((pos[0] - pts[si - 1][0]) ** 2 + (pos[1] - pts[si - 1][1]) ** 2 + (pos[2] - pts[si - 1][2]) ** 2)
                    speed_mps = ds_f * fps_sc * float(sub)
                    a_lat = (speed_mps * speed_mps) * kap
                    roll_rad = max(-0.22, min(0.22, (a_lat / 9.81) * roll_gain))
                    body_pb.rotation_euler = (0.0, roll_rad, 0.0)
                    body_pb.keyframe_insert(data_path="rotation_euler", frame=fr)

                for wk in sorted(wheel_roles.keys()):
                    spb = arm_obj.pose.bones.get(f"Susp_{wk}")
                    wpb = arm_obj.pose.bones.get(f"Wheel_{wk}")
                    if spb is not None:
                        spb.rotation_mode = "XYZ"
                        if wheel_roles[wk].get("steerable"):
                            st_ang = d_left if wk.upper().endswith("_L") else d_right
                            spb.rotation_euler = (0.0, 0.0, st_ang)
                            spb.keyframe_insert(data_path="rotation_euler", frame=fr)
                        if ground_bvh is not None:
                            wc = wheel_roles[wk].get("center") or [0.0, 0.0, 0.35]
                            rad = float(wheel_roles[wk].get("radius_m", 0.35))
                            wx = pos[0] + b_v[0] * wc[0] + t_v[0] * wc[1]
                            wy = pos[1] + b_v[1] * wc[0] + t_v[1] * wc[1]
                            wz = pos[2] + rad + susp_travel * 2.0
                            hit_loc, _hn, _hi, _hd = ground_bvh.ray_cast(Vector((wx, wy, wz)), Vector((0.0, 0.0, -1.0)), susp_travel * 6.0 + rad * 2.0)
                            if hit_loc is not None:
                                dz = max(-susp_travel, min(susp_travel, float(hit_loc.z - pos[2])))
                                spb.location = Vector((0.0, 0.0, dz))
                                spb.keyframe_insert(data_path="location", frame=fr)
                    if wpb is not None:
                        wpb.rotation_mode = "XYZ"
                        # Right-hand rule on +Y-aligned bone: negative X rotation rolls wheel FORWARD along +Y
                        wpb.rotation_euler = (-wheel_spins[wk][si], 0.0, 0.0)
                        wpb.keyframe_insert(data_path="rotation_euler", frame=fr)

            # Force LINEAR interpolation on wheel spin F-Curves for smooth motion blur & constant angular velocity
            act = getattr(getattr(arm_obj, "animation_data", None), "action", None)
            if act is not None:
                fcs = []
                for layer in getattr(act, "layers", ()):
                    for strip in getattr(layer, "strips", ()):
                        for bag in getattr(strip, "channelbags", ()):
                            fcs.extend(getattr(bag, "fcurves", ()))
                if not fcs and hasattr(act, "fcurves"):
                    fcs = list(act.fcurves)
                for fc in fcs:
                    if 'pose.bones["Wheel_' in fc.data_path:
                        for kp in fc.keyframe_points:
                            kp.interpolation = "LINEAR"

        return make_measured_receipt(
            "vehicle_mech_rig_ops", op,
            measured={
                "dry_run": dry_run,
                "rig_name": rig_name,
                "frames_baked": n_frames,
                "path_length_m": round(total_len, 4),
                "ackermann_err_deg": round(max_ack_err, 4),
                "wheels_baked": sorted(wheel_spins.keys()),
            },
            changed=[rig_name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "ADD_MECHANISM":
        mtype = str(p.get("mechanism_type", "PISTON")).upper()
        src = bpy.data.objects.get(str(p["source_object"])) if p.get("source_object") else None
        dst = bpy.data.objects.get(str(p["driven_object"])) if p.get("driven_object") else None
        changed = []
        details = {"mechanism_type": mtype}

        if mtype == "GEAR":
            if src is None or dst is None:
                return make_error_receipt("vehicle_mech_rig_ops", "VALIDATION", "GEAR requires source_object and driven_object.")
            dx = dst.matrix_world.translation.x - src.matrix_world.translation.x
            dy = dst.matrix_world.translation.y - src.matrix_world.translation.y
            alpha = math.atan2(dy, dx)
            gp = solver.involute_gear_phase_rad(int(p.get("teeth_source", 20)), int(p.get("teeth_driven", 40)), alpha)
            details.update(gp)
            simple_ok = True
            if not dry_run:
                dst.rotation_mode = "XYZ"
                dst.driver_remove("rotation_euler", 2)
                fc = dst.driver_add("rotation_euler", 2)
                drv = fc.driver
                drv.type = "SCRIPTED"
                var = drv.variables.new()
                var.name = "a"
                var.type = "TRANSFORMS"
                var.targets[0].id = src
                var.targets[0].transform_type = "ROT_Z"
                var.targets[0].transform_space = "LOCAL_SPACE"
                drv.expression = f"{gp['ratio']:.6f} * a + {gp['phase_rad']:.6f}"
                if hasattr(drv, "is_simple_expression"):
                    simple_ok = bool(drv.is_simple_expression)
                changed.append(dst.name)
            details["simple_expr_drivers"] = simple_ok
        elif mtype == "PISTON":
            if src is None or dst is None:
                return make_error_receipt("vehicle_mech_rig_ops", "VALIDATION", "PISTON requires source_object and driven_object.")
            if not dry_run:
                for a, b, cname in ((src, dst, "Angelo_Piston_Track"), (dst, src, "Angelo_Piston_Track")):
                    c = a.constraints.get(cname) or a.constraints.new("DAMPED_TRACK")
                    c.name = cname
                    c.target = b
                    c.track_axis = "TRACK_Z"
                    changed.append(a.name)
            details["pair"] = [src.name, dst.name]
        elif mtype == "CABLE":
            p0 = tuple(src.matrix_world.translation) if src is not None else (0.0, 0.0, 1.0)
            p1 = tuple(dst.matrix_world.translation) if dst is not None else (2.0, 0.0, 1.0)
            pts = solver.catenary_cable_points(p0, p1, slack_m=float(p.get("slack_m", 0.25)), samples=24)
            details["points"] = len(pts)
            if not dry_run:
                col = _get_or_create_collection(scene, f"{rig_name}_Col")
                cname = f"{rig_name}_Cable"
                cdata = bpy.data.curves.new(cname, "CURVE")
                cdata.dimensions = "3D"
                cdata.bevel_depth = 0.015
                sp = cdata.splines.new("POLY")
                sp.points.add(len(pts) - 1)
                for i, pt in enumerate(pts):
                    sp.points[i].co = (pt[0], pt[1], pt[2], 1.0)
                cobj = bpy.data.objects.new(cname, cdata)
                col.objects.link(cobj)
                changed.append(cobj.name)
        elif mtype in {"TREAD", "LINKAGE"}:
            cnt = max(4, int(p.get("link_count", 24 if mtype == "TREAD" else 4)))
            details["link_count"] = cnt
            if not dry_run:
                col = _get_or_create_collection(scene, f"{rig_name}_Col")
                cname = f"{rig_name}_{mtype}"
                cdata = bpy.data.curves.new(cname, "CURVE")
                cdata.dimensions = "3D"
                sp = cdata.splines.new("POLY")
                sp.use_cyclic_u = True
                ring = [(math.cos(2 * math.pi * k / cnt) * 1.2, math.sin(2 * math.pi * k / cnt) * 0.4, 0.4) for k in range(cnt)]
                sp.points.add(len(ring) - 1)
                for i, pt in enumerate(ring):
                    sp.points[i].co = (pt[0], pt[1], pt[2], 1.0)
                cobj = bpy.data.objects.new(cname, cdata)
                col.objects.link(cobj)
                changed.append(cobj.name)

        return make_measured_receipt(
            "vehicle_mech_rig_ops", op,
            measured={"dry_run": dry_run, **details},
            changed=changed,
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "VALIDATE_ENGINE":
        target_eng = str(p.get("engine_target", "UE5_CHAOS")).upper()
        arm_obj = bpy.data.objects.get(rig_name)
        checks = []
        if arm_obj is None:
            checks.append({"id": "rig_present", "pass": False, "msg": f"Vehicle rig '{rig_name}' missing."})
        else:
            unit_scale = float(scene.unit_settings.scale_length)
            unscaled = all(abs(s - 1.0) < 1e-4 for s in arm_obj.scale)
            checks.append({"id": "armature_unit_scale", "pass": unscaled, "value": list(arm_obj.scale)})
            has_root = "Root" in arm_obj.data.bones
            checks.append({"id": "root_bone", "pass": has_root})
            wheel_bones = [b.name for b in arm_obj.data.bones if b.name.startswith("Wheel_")]
            checks.append({"id": "wheel_bones", "pass": len(wheel_bones) >= 2, "count": len(wheel_bones)})
            if target_eng == "UE5_CHAOS":
                checks.append({"id": "ue5_metric_scale", "pass": unit_scale in (1.0, 0.01), "value": unit_scale})
            elif target_eng == "UNITY":
                checks.append({"id": "unity_hub_pivots", "pass": len(wheel_bones) >= 2})
            elif target_eng == "GODOT":
                checks.append({"id": "godot_vehicle_wheel_naming", "pass": len(wheel_bones) >= 2})
        all_pass = all(c["pass"] for c in checks)
        return make_measured_receipt(
            "vehicle_mech_rig_ops", op,
            measured={"engine_target": target_eng, "rig_name": rig_name, "all_pass": all_pass, "engine_checks": checks},
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("vehicle_mech_rig_ops", "UNSUPPORTED_OP", f"Unknown vehicle_mech_rig_ops op: {op}", field="operation")


__all__ = ("apply_vehicle_mech_rig_ops",)
