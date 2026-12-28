# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender dispatch for ``camera_studio_ops`` (Perspective Match, Relighting, Physical Exposure & Rigs)."""

from __future__ import annotations

import json
import math
from pathlib import Path
import time

from ...v300_path_guard import require_read_path
from .._shared.image_io import probe_image_header, read_bpy_image_rgba
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .exposure import PHYS_CAM_PROP, apply_physical_exposure, compute_level_verticals
from .relight import estimate_light_from_pixels, estimate_light_from_shadow_cue
from .rigs import RIG_META_PROP, add_camera_rig, bake_camera_rig, remove_camera_rig
from .solve import solve_perspective_camera
from .spec import CAMERA_STUDIO_SCHEMA

MATCH_META_PROP = "angelo_camera_match_v1"


def _resolve_camera(context, name=None):
    scene = context.scene
    if name:
        obj = scene.objects.get(name)
        if obj is not None and obj.type == "CAMERA":
            return obj
        return None
    if getattr(scene, "camera", None) is not None and scene.camera.type == "CAMERA":
        return scene.camera
    act = getattr(context, "active_object", None)
    if act is not None and act.type == "CAMERA":
        return act
    return next((o for o in scene.objects if o.type == "CAMERA"), None)


def _solve_from_params(p):
    w, h = int(p.get("image_width_px", 1920)), int(p.get("image_height_px", 1080))
    if p.get("image_path"):
        resolved = require_read_path(p["image_path"], forbid_symlinks=True)
        pw, ph, _fmt = probe_image_header(resolved)
        if pw > 0 and ph > 0:
            w, h = pw, ph
    return solve_perspective_camera(
        p.get("lines") or [],
        w,
        h,
        sensor_width_mm=float(p.get("sensor_width_mm", 36.0)),
        focal_mm=p.get("focal_mm"),
        principal_point_px=p.get("principal_point_px"),
        axis_signs=p.get("axis_signs") or (1, 1, 1),
        camera_height_m=float(p.get("camera_height_m", 1.6)),
        reference=p.get("reference"),
    ), w, h


def apply_camera_studio_ops(context, operation):
    """Execute ``camera_studio_ops`` live (read-only ops also execute directly without mutating scene)."""
    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    bad = validate_allowed_keys(p, CAMERA_STUDIO_SCHEMA["properties"].keys(), "camera_studio_ops")
    if bad is not None:
        return bad
    op = str(p.get("operation") or "INSPECT").upper()
    scene = context.scene

    if op == "INSPECT":
        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_measured_receipt(
                "camera_studio_ops", op,
                measured={"has_camera": False, "camera": None},
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        vs = scene.view_settings
        cam = cam_obj.data
        measured = {
            "has_camera": True,
            "camera": cam_obj.name,
            "lens_mm": round(float(cam.lens), 3),
            "sensor_width_mm": round(float(cam.sensor_width), 3),
            "sensor_fit": str(cam.sensor_fit),
            "shift_x": round(float(cam.shift_x), 5),
            "shift_y": round(float(cam.shift_y), 5),
            "location": [round(float(v), 4) for v in cam_obj.matrix_world.translation],
            "rotation_euler_rad": [round(float(v), 5) for v in cam_obj.rotation_euler],
            "scene_exposure": round(float(getattr(vs, "exposure", 0.0)), 4),
            "white_balance_enabled": bool(getattr(vs, "use_white_balance", False)),
            "white_balance_temperature": round(float(getattr(vs, "white_balance_temperature", 6500.0)), 1),
            "dof_enabled": bool(cam.dof.use_dof),
            "aperture_fstop": round(float(cam.dof.aperture_fstop), 3),
            "has_match_meta": MATCH_META_PROP in cam,
            "has_phys_meta": PHYS_CAM_PROP in cam,
            "has_rig": bool(cam_obj.parent and RIG_META_PROP in cam_obj.parent),
        }
        return make_measured_receipt(
            "camera_studio_ops", op,
            measured=measured, scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "MATCH_SOLVE":
        try:
            sol, w, h = _solve_from_params(p)
        except Exception as err:
            return make_error_receipt("camera_studio_ops", "VALIDATION", str(err), field="lines")
        sol["image_width_px"] = w
        sol["image_height_px"] = h
        return make_measured_receipt(
            "camera_studio_ops", op,
            measured=sol, warnings=sol.get("warnings", ()),
            next_ops=[{"kind": "camera_studio_ops", "operation": "MATCH_APPLY"}],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "MATCH_APPLY":
        import bpy
        import bmesh

        try:
            sol, w, h = _solve_from_params(p)
        except Exception as err:
            return make_error_receipt("camera_studio_ops", "VALIDATION", str(err), field="lines")

        cam_name = str(p.get("camera_name") or "Angelo_Matched_Camera")
        if p.get("camera_object"):
            cam_obj = _resolve_camera(context, p.get("camera_object"))
            if cam_obj is None:
                return make_error_receipt("camera_studio_ops", "NOT_FOUND", f"Camera {p['camera_object']!r} not found", field="camera_object")
            created_cam = False
        else:
            cam_obj = scene.objects.get(cam_name)
            created_cam = False
            if cam_obj is None or cam_obj.type != "CAMERA":
                cam_data = bpy.data.cameras.new(cam_name)
                cam_obj = bpy.data.objects.new(cam_name, cam_data)
                scene.collection.objects.link(cam_obj)
                created_cam = True
        cam = cam_obj.data
        cam.sensor_fit = "HORIZONTAL"
        cam.sensor_width = float(sol["sensor_width_mm"])
        cam.lens = float(sol["focal_mm"])
        cam.shift_x = float(sol["shift_x"])
        cam.shift_y = float(sol["shift_y"])
        cam_obj.location = tuple(sol["camera_location"])
        cam_obj.rotation_mode = "XYZ"
        cam_obj.rotation_euler = tuple(sol["camera_rotation_euler_rad"])
        scene.camera = cam_obj
        scene.render.resolution_x = int(w)
        scene.render.resolution_y = int(h)
        cam[MATCH_META_PROP] = json.dumps(sol)

        changed = [{"name": cam_obj.name, "type": "CAMERA", "created": created_cam}]
        warnings = list(sol.get("warnings", ()))

        # Optional backplate attachment on camera background_images
        if bool(p.get("attach_backplate", True)) and p.get("image_path"):
            img_path = str(require_read_path(p["image_path"], forbid_symlinks=True))
            img = bpy.data.images.load(img_path, check_existing=True)
            cam.show_background_images = True
            bg = cam.background_images[0] if len(cam.background_images) else cam.background_images.new()
            bg.source = "IMAGE"
            bg.image = img
            bg.display_depth = "BACK"
            bg.frame_method = "FIT"
            bg.alpha = 0.85

        # Optional calibrated floor plane + shadow catcher
        floor_name = None
        if bool(p.get("create_floor", True)):
            floor_name = "Angelo_Matched_Floor"
            floor_obj = scene.objects.get(floor_name)
            if floor_obj is None or floor_obj.type != "MESH":
                me = bpy.data.meshes.new(floor_name)
                floor_obj = bpy.data.objects.new(floor_name, me)
                scene.collection.objects.link(floor_obj)
            sz = float(p.get("floor_size_m", 12.0)) * 0.5
            bm = bmesh.new()
            v0 = bm.verts.new((-sz, -sz, 0.0))
            v1 = bm.verts.new((sz, -sz, 0.0))
            v2 = bm.verts.new((sz, sz, 0.0))
            v3 = bm.verts.new((-sz, sz, 0.0))
            bm.faces.new((v0, v1, v2, v3))
            bm.to_mesh(floor_obj.data)
            bm.free()
            floor_obj.data.update()
            if bool(p.get("shadow_catcher", True)) and hasattr(floor_obj, "is_shadow_catcher"):
                floor_obj.is_shadow_catcher = True
                if str(scene.render.engine).upper() != "CYCLES":
                    warnings.append({
                        "code": "SHADOW_CATCHER_CYCLES_ONLY",
                        "hint": "Shadow Catcher renders transparently in Cycles; switch engine to CYCLES for compositing.",
                    })
            changed.append({"name": floor_obj.name, "type": "MESH"})

        sol["camera"] = cam_obj.name
        sol["floor_object"] = floor_name
        sol["image_width_px"] = w
        sol["image_height_px"] = h
        return make_measured_receipt(
            "camera_studio_ops", op,
            measured=sol, changed=changed, warnings=warnings,
            next_ops=[{"kind": "camera_studio_ops", "operation": "RELIGHT_ESTIMATE"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op in {"RELIGHT_ESTIMATE", "RELIGHT_APPLY"}:
        import bpy
        import numpy as np
        from mathutils import Vector

        if p.get("camera_object"):
            cam_obj = _resolve_camera(context, p.get("camera_object"))
            if cam_obj is None:
                return make_error_receipt("camera_studio_ops", "NOT_FOUND", f"Camera {p['camera_object']!r} not found", field="camera_object")
        else:
            cam_obj = _resolve_camera(context, None)
        sol = None
        if p.get("lines"):
            try:
                sol, _, _ = _solve_from_params(p)
            except Exception as err:
                return make_error_receipt("camera_studio_ops", "VALIDATION", str(err), field="lines")
        elif cam_obj is not None and MATCH_META_PROP in cam_obj.data:
            try:
                sol = json.loads(cam_obj.data[MATCH_META_PROP])
            except Exception:
                sol = None

        if p.get("shadow_cue") is not None:
            if sol is None:
                return make_error_receipt(
                    "camera_studio_ops", "VALIDATION",
                    "RELIGHT with shadow_cue requires either prior MATCH_APPLY on camera or lines[] in parameters",
                    field="shadow_cue",
                )
            try:
                est = estimate_light_from_shadow_cue(p["shadow_cue"], sol)
            except Exception as err:
                return make_error_receipt("camera_studio_ops", "VALIDATION", str(err), field="shadow_cue")
        else:
            # Low-confidence fallback from backplate pixels (works in BOTH RELIGHT_ESTIMATE and RELIGHT_APPLY!)
            rgba = None
            tmp_img = None
            try:
                if cam_obj is not None and len(cam_obj.data.background_images):
                    bg_img = cam_obj.data.background_images[0].image
                    if bg_img is not None:
                        rgba = read_bpy_image_rgba(bg_img, max_dim=256, top_down=True)
                if rgba is None and p.get("image_path"):
                    img_path = str(require_read_path(p["image_path"], forbid_symlinks=True))
                    probe_image_header(img_path)
                    existed = any(Path(getattr(im, "filepath", "")).resolve() == Path(img_path).resolve() for im in bpy.data.images if getattr(im, "filepath", ""))
                    img = bpy.data.images.load(img_path, check_existing=True)
                    if op == "RELIGHT_ESTIMATE" and not existed:
                        tmp_img = img
                    rgba = read_bpy_image_rgba(img, max_dim=256, top_down=True)
            except Exception as err:
                return make_error_receipt("camera_studio_ops", "VALIDATION", f"Failed to load backplate image: {err}", field="image_path")
            finally:
                if tmp_img is not None:
                    try:
                        bpy.data.images.remove(tmp_img)
                    except Exception:
                        pass
            if rgba is None:
                est = {
                    "method": "FALLBACK_DEFAULT",
                    "confidence": "LOW",
                    "to_sun_world": [0.5, -0.5, 0.70711],
                    "elevation_deg": 45.0,
                    "azimuth_deg": -45.0,
                    "key_to_fill_ratio": 3.0,
                    "sun_color_linear": [1.0, 0.96, 0.9],
                    "fill_color_linear": [0.6, 0.74, 0.95],
                    "warnings": [{"code": "NO_SHADOW_CUE_OR_BACKPLATE", "hint": "Supply shadow_cue {base,top,tip} or image_path for accurate relighting"}],
                }
            else:
                R_c2w = np.asarray(cam_obj.matrix_world.to_3x3(), dtype=np.float64) if cam_obj is not None else None
                est = estimate_light_from_pixels(rgba, R_c2w=R_c2w)

        if op == "RELIGHT_ESTIMATE":
            return make_measured_receipt(
                "camera_studio_ops", op,
                measured=est, warnings=est.get("warnings", ()),
                next_ops=[{"kind": "camera_studio_ops", "operation": "RELIGHT_APPLY"}],
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # RELIGHT_APPLY: create/update key SUN light + world ambient fill tint balanced by key_to_fill_ratio
        lname = str(p.get("light_name") or "Angelo_Backplate_Sun")
        lobj = scene.objects.get(lname)
        if lobj is None or lobj.type != "LIGHT":
            ldata = bpy.data.lights.new(lname, type="SUN")
            lobj = bpy.data.objects.new(lname, ldata)
            scene.collection.objects.link(lobj)
        lobj.data.type = "SUN"
        sun_energy = float(p.get("sun_energy", 4.0))
        lobj.data.energy = sun_energy
        lobj.data.color = tuple(est["sun_color_linear"])
        to_sun = Vector(est["to_sun_world"]).normalized()
        # Blender SUN shines along local -Z -> point local +Z toward sun
        lobj.rotation_mode = "XYZ"
        lobj.rotation_euler = to_sun.to_track_quat("Z", "Y").to_euler("XYZ")

        world = scene.world
        if world is None:
            world = bpy.data.worlds.new("Angelo_Backplate_World")
            scene.world = world
        if getattr(world, "node_tree", None) is None and hasattr(world, "use_nodes"):
            world.use_nodes = True
        bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None) if getattr(world, "node_tree", None) else None
        if bg is not None:
            fc = est["fill_color_linear"]
            bg.inputs["Color"].default_value = (fc[0], fc[1], fc[2], 1.0)
            ktf = max(0.25, float(est.get("key_to_fill_ratio", 3.0)))
            fill_str = float(p["fill_strength"]) if "fill_strength" in p and p["fill_strength"] is not None else max(0.1, min(4.0, sun_energy / (ktf * 2.0)))
            bg.inputs["Strength"].default_value = fill_str

        est["light_object"] = lobj.name
        return make_measured_receipt(
            "camera_studio_ops", op,
            measured=est, changed=[{"name": lobj.name, "type": "LIGHT"}],
            warnings=est.get("warnings", ()),
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SET_EXPOSURE":
        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_error_receipt("camera_studio_ops", "NOT_FOUND", "No camera found in scene", field="camera_object")
        meta = apply_physical_exposure(scene, cam_obj, p)
        return make_measured_receipt(
            "camera_studio_ops", op,
            measured=meta, changed=[{"name": cam_obj.name, "type": "CAMERA"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "LEVEL_VERTICALS":
        from mathutils import Euler, Matrix

        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_error_receipt("camera_studio_ops", "NOT_FOUND", "No camera found in scene", field="camera_object")
        vl = getattr(context, "view_layer", None) or getattr(bpy.context, "view_layer", None)
        if vl is not None:
            vl.update()
        loc_w, quat_w, scl_w = cam_obj.matrix_world.decompose()
        world_eul = quat_w.to_euler("XYZ")
        # Compute effective Blender sensor dimension (matches camera.cc:535-545) so FOV is preserved on portrait/vertical fit!
        cam_d = cam_obj.data
        rx = max(1.0, float(scene.render.resolution_x) * float(scene.render.pixel_aspect_x))
        ry = max(1.0, float(scene.render.resolution_y) * float(scene.render.pixel_aspect_y))
        fit = str(cam_d.sensor_fit).upper()
        if fit == "VERTICAL" or (fit == "AUTO" and ry > rx):
            eff_sensor = float(cam_d.sensor_height) if fit == "VERTICAL" else float(cam_d.sensor_width)
            scale_ratio = rx / ry
            lens_for_h = float(cam_d.lens) * (float(cam_d.sensor_width) / max(1e-3, eff_sensor)) * (1.0 if fit == "AUTO" else scale_ratio)
        else:
            lens_for_h = float(cam_d.lens)
        try:
            lvl = compute_level_verticals(
                world_eul, lens_for_h, cam_d.sensor_width,
                max_pitch_deg=float(p.get("max_pitch_deg", 55.0)),
            )
        except ValueError as err:
            return make_error_receipt("camera_studio_ops", "VALIDATION", str(err), field="max_pitch_deg")
        prev_shift_y = float(cam_d.shift_y)
        if fit != "HORIZONTAL":
            cam_d.sensor_fit = "HORIZONTAL"
            cam_d.lens = float(lens_for_h)
        new_rot_m = Euler(lvl["leveled_euler_rad"], "XYZ").to_matrix().to_4x4()
        new_mw = Matrix.Translation(loc_w) @ new_rot_m @ Matrix.Diagonal((scl_w.x, scl_w.y, scl_w.z, 1.0))
        cam_obj.matrix_world = new_mw
        cam_d.shift_y = prev_shift_y + float(lvl["shift_y"])
        lvl["camera"] = cam_obj.name
        lvl["shift_y_total"] = round(float(cam_d.shift_y), 5)
        return make_measured_receipt(
            "camera_studio_ops", op,
            measured=lvl, changed=[{"name": cam_obj.name, "type": "CAMERA"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "RIG_ADD":
        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_error_receipt("camera_studio_ops", "NOT_FOUND", "No camera found in scene", field="camera_object")
        try:
            meta = add_camera_rig(scene, cam_obj, p)
        except ValueError as err:
            return make_error_receipt("camera_studio_ops", "VALIDATION", str(err), field="rig_type")
        meta["baked"] = False
        return make_measured_receipt(
            "camera_studio_ops", op,
            measured=meta, changed=[{"name": meta["rig_empty"], "type": "EMPTY"}, {"name": cam_obj.name, "type": "CAMERA"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "RIG_BAKE":
        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_error_receipt("camera_studio_ops", "NOT_FOUND", "No camera found in scene", field="camera_object")
        try:
            meta = bake_camera_rig(scene, cam_obj, p)
        except ValueError as err:
            return make_error_receipt("camera_studio_ops", "VALIDATION", str(err), field="rig_type")
        return make_measured_receipt(
            "camera_studio_ops", op,
            measured=meta, changed=[{"name": cam_obj.name, "type": "CAMERA"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "RIG_REMOVE":
        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_error_receipt("camera_studio_ops", "NOT_FOUND", "No camera found in scene", field="camera_object")
        res = remove_camera_rig(cam_obj)
        return make_measured_receipt(
            "camera_studio_ops", op,
            measured=res, changed=[{"name": cam_obj.name, "type": "CAMERA"}] if res["removed"] else [],
            scene_changed=bool(res["removed"]), undo_steps=1 if res["removed"] else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("camera_studio_ops", "UNSUPPORTED_OP", f"Unknown camera_studio_ops op: {op}", field="operation")
