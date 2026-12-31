# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``cine_camera_ops`` (Full 3-Track Weighted Cinematic Camera Studio)."""

from __future__ import annotations

import json
import math
import time
import numpy as np

from .._shared.fcurve_io import remove_fcurve, write_fcurve_samples
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .critic import audit_camera_trace, audit_cut_continuity, auto_fix_shot
from .proxies import find_gear_proxy, remove_gear_proxy, spawn_gear_proxy
from .solver import compile_weighted_shot, compute_framing_camera_pose
from .spec import (
    CINE_AUDIT_PROP,
    CINE_CAMERA_SCHEMA,
    CINE_FOOTSTEPS_PROP,
    CINE_LENS_PROP,
    CINE_ORIG_PROP,
    CINE_PROXY_PROP,
    CINE_RIG_PROP,
    CINE_SHOT_PROP,
    LENS_KITS,
    SHOT_PRESETS,
    SUPPORT_PROFILES,
    list_catalog_payload,
    min_t_stop_for_focal,
    snap_focal_to_kit,
)

_ALLOWED_KEYS = frozenset(CINE_CAMERA_SCHEMA["properties"].keys())
_MARKER_PREFIX = "Angelo_CamStep_"
_MARKERS_PROP = "angelo_cine_step_markers_v1"


def _measure_subject_bounds(obj):
    """Return ``(base_xyz, height_m, forward_xy)`` in Blender world space for declarative shot framing."""
    from mathutils import Vector

    mw = obj.matrix_world
    if getattr(obj, "bound_box", None):
        pts = [mw @ Vector(c) for c in obj.bound_box]
        xs = [p.x for p in pts]
        ys = [p.y for p in pts]
        zs = [p.z for p in pts]
        cx = 0.5 * (min(xs) + max(xs))
        cy = 0.5 * (min(ys) + max(ys))
        z0 = min(zs)
        height = max(0.35, max(zs) - z0)
    else:
        loc = mw.translation
        cx, cy, z0, height = float(loc.x), float(loc.y), float(loc.z), 1.75
    fwd_w = (mw.to_3x3() @ Vector((0.0, -1.0, 0.0)))
    return (cx, cy, z0), height, (float(fwd_w.x), float(fwd_w.y))


def _resolve_camera(context, name=None, *, create_if_missing=False, create_name="Angelo_Cine_Camera"):
    import bpy

    scene = context.scene
    if name:
        obj = scene.objects.get(name)
        return obj if (obj is not None and obj.type == "CAMERA") else None
    if getattr(scene, "camera", None) is not None and scene.camera.type == "CAMERA":
        return scene.camera
    act = getattr(context, "active_object", None)
    if act is not None and act.type == "CAMERA":
        return act
    cam = next((o for o in scene.objects if o.type == "CAMERA"), None)
    if cam is not None or not create_if_missing:
        return cam
    cdata = bpy.data.cameras.new(create_name)
    cobj = bpy.data.objects.new(create_name, cdata)
    scene.collection.objects.link(cobj)
    scene.camera = cobj
    return cobj


def _find_cine_rig(cam_obj):
    cur = getattr(cam_obj, "parent", None)
    while cur is not None:
        if cur.get(CINE_RIG_PROP) or cur.get(CINE_ORIG_PROP):
            return cur
        cur = getattr(cur, "parent", None)
    return None


def _scene_fps(scene, override=None):
    if override is not None:
        return max(1.0, float(override))
    return float(getattr(scene.render, "fps", 24.0)) / max(1e-6, float(getattr(scene.render, "fps_base", 1.0)))


def _scene_aspect(scene):
    rx = max(1.0, float(scene.render.resolution_x) * float(scene.render.pixel_aspect_x))
    ry = max(1.0, float(scene.render.resolution_y) * float(scene.render.pixel_aspect_y))
    return rx / ry


def _sample_object_world_positions(scene, obj, frame_start, frame_end, *, return_end_axis=False):
    """Evaluate ``obj`` world center across ``[frame_start..frame_end]`` cleanly, restoring exact frame + subframe."""
    saved_f = scene.frame_current
    saved_sf = scene.frame_subframe
    f0 = int(frame_start)
    f1 = max(f0 + 1, int(frame_end))
    pts = np.zeros((f1 - f0 + 1, 3), dtype=np.float64)
    end_axis = (0.0, -1.0)
    try:
        for idx, fr in enumerate(range(f0, f1 + 1)):
            scene.frame_set(fr, subframe=0.0)
            w = obj.matrix_world.translation
            pts[idx] = (float(w.x), float(w.y), float(w.z))
            if return_end_axis and fr == f1:
                _b, _h, end_axis = _measure_subject_bounds(obj)
    finally:
        scene.frame_set(saved_f, subframe=saved_sf)
    if return_end_axis:
        return pts, end_axis
    return pts


def _sample_camera_trace(scene, cam_obj, frame_start, frame_end, fps, *, subframe_audit=False):
    """Sample ANY Blender camera's evaluated world pose, focal length, and focus distance (with optional 96 Hz subframes)."""
    saved_f = scene.frame_current
    saved_sf = scene.frame_subframe
    f0 = int(frame_start)
    f1 = max(f0 + 1, int(frame_end))
    fps_val = max(1.0, float(fps))
    substeps = max(1, min(6, int(math.ceil(96.0 / fps_val)))) if subframe_audit else 1
    total_frames = f1 - f0
    n = total_frames * substeps + 1
    t_arr = np.arange(n, dtype=np.float64) / (fps_val * float(substeps))
    pos = np.zeros((n, 3), dtype=np.float64)
    eul = np.zeros((n, 3), dtype=np.float64)
    focals = np.zeros(n, dtype=np.float64)
    focus = np.zeros(n, dtype=np.float64)
    prev_e = None
    try:
        for idx in range(n):
            f_exact = float(f0) + float(idx) / float(substeps)
            whole = int(math.floor(f_exact))
            frac = f_exact - float(whole)
            scene.frame_set(whole, subframe=frac)
            mw = cam_obj.matrix_world.copy()
            loc, quat, _scl = mw.decompose()
            e = quat.to_euler("XYZ", prev_e) if prev_e is not None else quat.to_euler("XYZ")
            prev_e = e.copy()
            pos[idx] = (float(loc.x), float(loc.y), float(loc.z))
            eul[idx] = (float(e.x), float(e.y), float(e.z))
            focals[idx] = float(cam_obj.data.lens)
            fobj = getattr(cam_obj.data.dof, "focus_object", None)
            if fobj is not None:
                d_val = float((fobj.matrix_world.translation - loc).length)
            else:
                d_val = float(cam_obj.data.dof.focus_distance)
            focus[idx] = max(0.05, d_val)
    finally:
        scene.frame_set(saved_f, subframe=saved_sf)
    return {
        "t": t_arr,
        "positions": pos,
        "eulers_xyz": eul,
        "focals_mm": focals,
        "focus_m": focus,
        "substeps": substeps,
    }


def _build_bvh_collision_fn(context, cam_obj, exclude_names=()):
    """Build a native Blender ``BVHTree`` swept collision callback against visible evaluated scene meshes."""
    import bpy
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    scene = context.scene
    view_layer = getattr(context, "view_layer", None)
    depsgraph = getattr(context, "evaluated_depsgraph_get", None)
    dg = depsgraph() if callable(depsgraph) else bpy.context.evaluated_depsgraph_get()
    excl = set(exclude_names or ())
    if cam_obj is not None:
        excl.add(cam_obj.name)
        rig_p = _find_cine_rig(cam_obj)
        if rig_p is not None:
            excl.add(rig_p.name)

    trees = []
    for obj in scene.objects:
        if obj.type != "MESH" or obj.name in excl:
            continue
        try:
            visible = obj.visible_get(view_layer=view_layer) if view_layer is not None else obj.visible_get()
        except Exception:
            visible = not bool(obj.hide_viewport)
        if not visible or obj.get(CINE_PROXY_PROP):
            continue
        try:
            eval_obj = obj.evaluated_get(dg)
            if eval_obj.data is None or len(eval_obj.data.polygons) == 0:
                continue
            bvh = BVHTree.FromObject(obj, dg)
            mw = eval_obj.matrix_world.copy()
            inv_mw = mw.inverted()
            s_vec = mw.to_scale()
            min_s = max(1e-4, min(abs(s_vec.x), abs(s_vec.y), abs(s_vec.z)))
            trees.append((obj.name, bvh, mw, inv_mw, min_s))
        except Exception:
            continue

    if not trees:
        return None

    def _check_segment(p0, p1, radius_m):
        v0 = Vector((float(p0[0]), float(p0[1]), float(p0[2])))
        v1 = Vector((float(p1[0]), float(p1[1]), float(p1[2])))
        seg = v1 - v0
        seg_len = float(seg.length)
        n_steps = max(1, int(math.ceil(seg_len / max(0.05, 0.5 * float(radius_m)))))
        best = None

        for name, bvh, mw, inv_mw, min_s in trees:
            if seg_len > 1e-6:
                lo0 = inv_mw @ v0
                lo1 = inv_mw @ v1
                ldir = lo1 - lo0
                llen = float(ldir.length)
                if llen > 1e-7:
                    hit_co, _hit_n, _idx, _dist = bvh.ray_cast(lo0, ldir / llen, llen)
                    if hit_co is not None:
                        w_hit = mw @ hit_co
                        return {"hit_object": name, "distance_m": 0.0, "point": [float(w_hit.x), float(w_hit.y), float(w_hit.z)]}
            local_r = (float(radius_m) + 0.05) / min_s
            for s_i in range(n_steps + 1):
                u = float(s_i) / float(n_steps)
                wp = v0.lerp(v1, u)
                lp = inv_mw @ wp
                loc, _nrm, _idx, _ld = bvh.find_nearest(lp, local_r)
                if loc is not None:
                    w_near = mw @ loc
                    d_world = float((w_near - wp).length)
                    if best is None or d_world < best["distance_m"]:
                        best = {"hit_object": name, "distance_m": d_world, "point": [float(w_near.x), float(w_near.y), float(w_near.z)]}
        return best

    return _check_segment


def _build_preset_shot(preset_id, center_xyz, params):
    """Build grounded Z-up marks, passes, whips & pulls for all 10 built-in shot presets."""
    pid = str(preset_id).upper()
    if pid not in SHOT_PRESETS:
        raise ValueError(f"Unknown preset {preset_id!r}")
    pinfo = SHOT_PRESETS[pid]
    cx, cy, cz = float(center_xyz[0]), float(center_xyz[1]), float(center_xyz[2])
    dur = float(params.get("duration_s") or pinfo["duration_s"])
    spec = {
        "support": str(params.get("support") or pinfo["support"]).upper(),
        "duration_s": dur,
        "lens_kit": params.get("lens_kit") or pinfo["lens_kit"],
        "focal_mm": params.get("focal_mm") or pinfo["focal_mm"],
        "snap_focal": bool(params.get("snap_focal", True)),
        "head_late_s": params.get("head_late_s"),
        "kerb_smooth": params.get("kerb_smooth"),
        "seed": int(params.get("seed", 42)),
        "passes": list(params.get("passes") or pinfo["passes"]),
        "whips": list(params.get("whips") or []),
        "pulls": list(params.get("pulls") or []),
        "zooms": list(params.get("zooms") or []),
    }
    if pid == "STREET_HANDOFF":
        spec["marks"] = [
            {"t": 0.0, "position": [cx - 1.2, cy - 6.0, cz + 0.6], "look_at": [cx, cy, cz + 0.5]},
            {"t": dur * 0.25, "position": [cx + 0.8, cy - 3.5, cz + 0.7], "look_at": [cx + 1.5, cy + 2.0, cz + 0.6]},
            {"t": dur * 0.50, "position": [cx + 2.0, cy + 2.5, cz + 1.4], "look_at": [cx + 2.5, cy + 8.0, cz + 1.2]},
            {"t": dur * 0.72, "position": [cx + 3.5, cy + 9.0, cz + 5.2], "look_at": [cx + 1.0, cy + 14.0, cz + 1.5]},
            {"t": dur, "position": [cx + 0.4, cy + 15.0, cz + 1.5], "look_at": [cx, cy + 18.0, cz + 1.0]},
        ]
    elif pid == "SHOULDER_FOLLOW":
        spec["marks"] = [
            {"t": 0.0, "position": [cx - 0.6, cy - 4.8, cz + 0.65], "look_at": [cx, cy, cz + 0.5]},
            {"t": dur * 0.55, "position": [cx + 0.5, cy - 2.6, cz + 0.62], "look_at": [cx, cy + 0.4, cz + 0.5]},
            {"t": dur, "position": [cx + 0.9, cy - 1.8, cz + 0.6], "look_at": [cx, cy + 0.6, cz + 0.55]},
        ]
    elif pid == "WHIP_REVEAL":
        spec["marks"] = [
            {"t": 0.0, "position": [cx - 2.2, cy - 4.2, cz + 0.55], "look_at": [cx - 1.5, cy, cz + 0.5]},
            {"t": dur, "position": [cx + 1.6, cy - 3.6, cz + 0.55], "look_at": [cx - 1.5, cy, cz + 0.5]},
        ]
        if not spec["whips"]:
            spec["whips"] = [
                {"at_s": round(dur * 0.48, 2), "duration_s": 0.35, "look_at": [cx + 2.4, cy + 0.5, cz + 0.6], "kind": "WHIP", "overshoot_deg": 0.85, "settle_s": 0.55},
            ]
    elif pid == "CRANE_RISER":
        spec["marks"] = [
            {"t": 0.0, "position": [cx, cy - 5.2, cz + 0.45], "look_at": [cx, cy, cz + 0.6]},
            {"t": dur * 0.5, "position": [cx + 1.4, cy - 4.2, cz + 2.4], "look_at": [cx, cy, cz + 0.9]},
            {"t": dur, "position": [cx + 2.2, cy - 3.2, cz + 5.2], "look_at": [cx, cy + 0.5, cz + 1.0]},
        ]
    elif pid == "FPV_CHASE":
        spec["marks"] = [
            {"t": 0.0, "position": [cx - 5.5, cy - 9.0, cz + 4.8], "look_at": [cx, cy, cz + 1.0]},
            {"t": dur * 0.45, "position": [cx + 2.5, cy - 4.5, cz + 2.2], "look_at": [cx, cy + 2.0, cz + 0.8]},
            {"t": dur * 0.78, "position": [cx - 1.8, cy + 2.0, cz + 1.8], "look_at": [cx + 1.0, cy + 7.0, cz + 0.8]},
            {"t": dur, "position": [cx + 1.5, cy + 7.5, cz + 3.2], "look_at": [cx + 2.0, cy + 12.0, cz + 1.0]},
        ]
    elif pid == "STEADICAM_ORBIT":
        spec["arm"] = {"pivot": [cx, cy, cz + 0.5]}
        spec["marks"] = [
            {"t": 0.0, "position": [cx, cy - 4.0, cz + 0.6], "look_at": [cx, cy, cz + 0.5]},
            {"t": dur * 0.5, "position": [cx + 4.0, cy, cz + 0.75], "look_at": [cx, cy, cz + 0.5]},
            {"t": dur, "position": [cx, cy + 4.0, cz + 0.6], "look_at": [cx, cy, cz + 0.5]},
        ]
    elif pid == "LOW_CHASE_STABILIZER":
        spec["marks"] = [
            {"t": 0.0, "position": [cx - 0.8, cy - 5.0, cz - 0.55], "look_at": [cx, cy, cz + 0.45]},
            {"t": dur * 0.5, "position": [cx + 0.4, cy - 2.6, cz - 0.40], "look_at": [cx, cy + 0.6, cz + 0.55]},
            {"t": dur, "position": [cx + 1.0, cy - 0.8, cz - 0.35], "look_at": [cx, cy + 1.5, cz + 0.60]},
        ]
    elif pid == "TRINITY_STAIR_TRANSITION":
        spec["marks"] = [
            {"t": 0.0, "position": [cx, cy - 4.8, cz - 0.55], "look_at": [cx, cy, cz + 0.45]},
            {"t": dur * 0.45, "position": [cx + 0.6, cy - 2.6, cz + 0.55], "look_at": [cx, cy + 0.8, cz + 0.90]},
            {"t": dur, "position": [cx + 1.1, cy - 0.5, cz + 1.85], "look_at": [cx, cy + 2.0, cz + 1.40]},
        ]
    elif pid == "ARM_CAR_PURSUIT":
        spec["marks"] = [
            {"t": 0.0, "position": [cx - 3.5, cy - 12.0, cz + 0.55], "look_at": [cx, cy - 4.0, cz + 0.5]},
            {"t": dur * 0.5, "position": [cx - 2.2, cy + 0.0, cz + 0.95], "look_at": [cx, cy + 6.0, cz + 0.6]},
            {"t": dur, "position": [cx - 1.2, cy + 14.0, cz + 1.60], "look_at": [cx, cy + 20.0, cz + 0.6]},
        ]
    else:  # DOLLY_PUSH
        spec["marks"] = [
            {"t": 0.0, "position": [cx, cy - 5.2, cz + 0.55], "look_at": [cx, cy, cz + 0.5]},
            {"t": dur, "position": [cx, cy - 2.3, cz + 0.55], "look_at": [cx, cy, cz + 0.5]},
        ]
        if not spec["pulls"]:
            spec["pulls"] = [{"at_s": round(dur * 0.35, 2), "duration_s": 0.9, "focus_m": 2.3}]
    return spec


def _ensure_managed_rig(scene, cam_obj):
    """Create or reuse non-destructive parent Empty ``Angelo_CineRig_<cam>``, saving full pre-rig baseline & actions."""
    import bpy
    from mathutils import Matrix

    rig_empty = _find_cine_rig(cam_obj)
    if rig_empty is not None:
        return rig_empty

    orig_parent = cam_obj.parent
    orig_world = cam_obj.matrix_world.copy()
    cam = cam_obj.data

    # Protect shared camera datablocks from being silently mutated on other camera objects!
    orig_cam_data_name = None
    if cam.users > 1:
        orig_cam_data_name = cam.name
        cam = cam.copy()
        cam_obj.data = cam

    # Snapshot original camera data Action (lens/focus F-Curves!) cleanly before any optical write
    orig_cam_action_name = None
    orig_cam_action_fake = False
    if cam.animation_data is not None and cam.animation_data.action is not None:
        orig_act = cam.animation_data.action
        orig_cam_action_name = orig_act.name
        orig_cam_action_fake = bool(orig_act.use_fake_user)
        orig_act.use_fake_user = True

    orig_state = {
        "orig_parent": orig_parent.name if orig_parent is not None else None,
        "orig_parent_type": str(cam_obj.parent_type),
        "orig_parent_bone": str(cam_obj.parent_bone),
        "orig_world": [list(row) for row in orig_world],
        "orig_loc": list(cam_obj.location),
        "orig_rot_mode": str(cam_obj.rotation_mode),
        "orig_rot_euler": list(cam_obj.rotation_euler),
        "orig_rot_quat": list(cam_obj.rotation_quaternion),
        "orig_parent_inv": [list(row) for row in cam_obj.matrix_parent_inverse],
        "orig_lens": float(cam.lens),
        "orig_sensor_width": float(cam.sensor_width),
        "orig_sensor_height": float(cam.sensor_height),
        "orig_sensor_fit": str(cam.sensor_fit),
        "orig_dof_use": bool(cam.dof.use_dof),
        "orig_dof_dist": float(cam.dof.focus_distance),
        "orig_dof_fstop": float(cam.dof.aperture_fstop),
        "orig_dof_blades": int(cam.dof.aperture_blades),
        "orig_dof_ratio": float(cam.dof.aperture_ratio),
        "orig_cam_action": orig_cam_action_name,
        "orig_cam_action_fake": orig_cam_action_fake,
        "orig_cam_data": orig_cam_data_name,
    }

    rig_empty = bpy.data.objects.new(f"Angelo_CineRig_{cam_obj.name}", None)
    rig_empty.empty_display_type = "ARROWS"
    rig_empty.empty_display_size = 0.45
    scene.collection.objects.link(rig_empty)
    rig_empty.rotation_mode = "XYZ"
    rig_empty.matrix_world = orig_world.copy()

    cam_obj.parent = rig_empty
    cam_obj.parent_type = "OBJECT"
    cam_obj.matrix_parent_inverse = Matrix.Identity(4)
    cam_obj.location = (0.0, 0.0, 0.0)
    cam_obj.rotation_mode = "XYZ"
    cam_obj.rotation_euler = (0.0, 0.0, 0.0)
    rig_empty[CINE_ORIG_PROP] = json.dumps(orig_state)
    rig_empty[CINE_RIG_PROP] = json.dumps({"camera": cam_obj.name, "initialized": True})
    return rig_empty


def _clear_footstep_markers(scene, cam_name):
    """Delete ONLY timeline markers owned by ``cam_name`` (never deleting other cameras' or character markers!)."""
    try:
        registry = json.loads(scene.get(_MARKERS_PROP, "{}") or "{}")
        if not isinstance(registry, dict):
            registry = {}
    except Exception:
        registry = {}
    owned = set(registry.pop(cam_name, ()) or ())
    removed = 0
    if owned:
        for mk in list(getattr(scene, "timeline_markers", ())):
            if mk.name in owned:
                scene.timeline_markers.remove(mk)
                removed += 1
        scene[_MARKERS_PROP] = json.dumps(registry)
    return removed


def _sync_footstep_markers(scene, cam_name, footsteps):
    removed = _clear_footstep_markers(scene, cam_name)
    try:
        registry = json.loads(scene.get(_MARKERS_PROP, "{}") or "{}")
        if not isinstance(registry, dict):
            registry = {}
    except Exception:
        registry = {}
    safe_cam = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in str(cam_name))[:16] or "Cam"
    created = []
    for idx, fs in enumerate(footsteps, start=1):
        side = "L" if str(fs.get("foot", "LEFT")).upper() == "LEFT" else "R"
        gait = "Run" if str(fs.get("gait", "WALK")).upper() == "RUN" else "Walk"
        mname = f"{_MARKER_PREFIX}{safe_cam}_{side}_{gait}_{idx:03d}"
        scene.timeline_markers.new(mname, frame=int(fs["frame"]))
        created.append(mname)
    registry[cam_name] = created
    scene[_MARKERS_PROP] = json.dumps(registry)
    return len(created), removed


def _write_compiled_shot_to_blender(scene, cam_obj, compiled, shot_spec, *, emit_footsteps=False, create_markers=True):
    """Write compiled frame-rate curves onto managed rig Empty + isolated owned camera-optics Action."""
    import bpy

    rig_empty = _ensure_managed_rig(scene, cam_obj)
    for dp in ("location", "rotation_euler"):
        remove_fcurve(rig_empty, dp)

    frames = compiled["frame_numbers"]
    pos_f = compiled["frames"]["positions"]
    eul_f = compiled["frames"]["eulers_xyz"]
    foc_f = compiled["frames"]["focals_mm"]
    fus_f = compiled["frames"]["focus_m"]

    rig_empty.rotation_mode = "XYZ"
    act_name = f"{rig_empty.name}_CineShot"
    for ax in range(3):
        write_fcurve_samples(
            rig_empty, "location", ax,
            [(fr, float(pos_f[i, ax])) for i, fr in enumerate(frames)],
            interpolation="LINEAR", action_name=act_name,
        )
        write_fcurve_samples(
            rig_empty, "rotation_euler", ax,
            [(fr, float(eul_f[i, ax])) for i, fr in enumerate(frames)],
            interpolation="LINEAR", action_name=act_name,
        )

    rig_empty.location = tuple(float(v) for v in pos_f[0])
    rig_empty.rotation_euler = tuple(float(v) for v in eul_f[0])

    # Isolate camera optical curves in a dedicated owned Action so user's original lens/focus F-Curves are untouched!
    cam = cam_obj.data
    focal_span = float(np.max(foc_f) - np.min(foc_f))
    focus_span = float(np.max(fus_f) - np.min(fus_f))
    cam_act_name = f"Angelo_CineOptics_{cam_obj.name}"

    if focal_span > 0.05 or focus_span > 0.01:
        ad = cam.animation_data or cam.animation_data_create()
        opt_act = bpy.data.actions.get(cam_act_name) or bpy.data.actions.new(cam_act_name)
        ad.action = opt_act
        if focal_span > 0.05:
            write_fcurve_samples(
                cam, "lens", 0,
                [(fr, float(foc_f[i])) for i, fr in enumerate(frames)],
                interpolation="LINEAR", action_name=cam_act_name,
            )
        else:
            remove_fcurve(cam, "lens", 0)
            cam.lens = float(foc_f[0])
        cam.dof.use_dof = True
        if focus_span > 0.01:
            write_fcurve_samples(
                cam, "dof.focus_distance", 0,
                [(fr, float(fus_f[i])) for i, fr in enumerate(frames)],
                interpolation="LINEAR", action_name=cam_act_name,
            )
        else:
            remove_fcurve(cam, "dof.focus_distance", 0)
            cam.dof.focus_distance = float(fus_f[0])
    else:
        # Static optics: unbind any previous action cleanly (original action is preserved in CINE_ORIG_PROP!)
        if cam.animation_data is not None:
            cam.animation_data.action = None
        cam.lens = float(foc_f[0])
        cam.dof.use_dof = True
        cam.dof.focus_distance = float(fus_f[0])

    rig_meta = {
        "camera": cam_obj.name,
        "rig_empty": rig_empty.name,
        "optics_action": cam_act_name,
        "support": compiled["support"],
        "legs": compiled["legs"],
        "frame_start": compiled["frame_start"],
        "frame_end": compiled["frame_end"],
        "duration_s": compiled["duration_s"],
        "fps": compiled["fps"],
        "lens_kit": compiled["lens_kit"],
    }
    rig_empty[CINE_RIG_PROP] = json.dumps(rig_meta)
    cam[CINE_SHOT_PROP] = json.dumps(shot_spec)
    cam[CINE_FOOTSTEPS_PROP] = json.dumps(compiled["footsteps"])

    markers_added, markers_removed = (0, 0)
    if emit_footsteps and create_markers:
        markers_added, markers_removed = _sync_footstep_markers(scene, cam_obj.name, compiled["footsteps"])

    return {
        "rig_empty": rig_empty.name,
        "keyframes_written": len(frames) * 6 + (len(frames) if focal_span > 0.05 else 0) + (len(frames) if focus_span > 0.01 else 0),
        "lens_animated": focal_span > 0.05,
        "focus_animated": focus_span > 0.01,
        "footstep_markers_added": markers_added,
        "footstep_markers_removed": markers_removed,
    }


def _apply_lens_kit_to_camera(scene, cam_obj, kit_id, *, focal_mm=None, fstop=None, snap_focal=True, apply_camera_look=False, enable_breathing=True):
    """Apply one of the 7 Cinema Lens Kits to ``cam_obj`` with optional ``camera_look`` focus breathing."""
    lk = str(kit_id).upper()
    if lk not in LENS_KITS:
        raise ValueError(f"Unknown lens_kit {kit_id!r}")
    kit = LENS_KITS[lk]
    cam = cam_obj.data

    target_f = float(focal_mm if focal_mm is not None else cam.lens or kit["default_focal_mm"])
    if snap_focal:
        target_f = snap_focal_to_kit(lk, target_f)
    t_floor = min_t_stop_for_focal(lk, target_f)
    target_stop = max(t_floor, float(fstop if fstop is not None else max(t_floor, cam.dof.aperture_fstop)))

    cam.sensor_fit = "HORIZONTAL"
    cam.sensor_width = float(kit["gate_width_mm"])
    cam.sensor_height = float(kit["gate_height_mm"])
    cam.lens = float(target_f)
    cam.dof.use_dof = True
    cam.dof.aperture_fstop = float(target_stop)
    cam.dof.aperture_blades = int(kit["blades"])
    cam.dof.aperture_ratio = float(kit["squeeze"])

    look_applied = False
    breathing_applied = False
    look_note = ""
    if apply_camera_look:
        from ... import look_system

        has_action = bool(cam.animation_data and cam.animation_data.action is not None)
        breath_val = float(kit["breathing"]) if (enable_breathing and not has_action) else 0.0
        cam_vals = {"aperture_blades": int(kit["blades"]), "aperture_ratio": float(kit["squeeze"])}
        try:
            look_system.apply(
                scene, cam_obj,
                preset=str(kit["look_preset"]),
                camera_values=cam_vals,
                breathing=breath_val,
            )
            look_applied = True
            breathing_applied = breath_val > 0.0
        except Exception as err:
            if breath_val > 0.0:
                try:
                    look_system.apply(
                        scene, cam_obj,
                        preset=str(kit["look_preset"]),
                        camera_values=cam_vals,
                        breathing=0.0,
                    )
                    look_applied = True
                    breathing_applied = False
                    look_note = f"Applied Camera Look without breathing driver ({err})"
                except Exception as err2:
                    look_note = str(err2)
            else:
                look_note = str(err)

    meta = {
        "camera": cam_obj.name,
        "lens_kit": lk,
        "label": kit["label"],
        "gate_width_mm": float(kit["gate_width_mm"]),
        "gate_height_mm": float(kit["gate_height_mm"]),
        "focal_mm": round(float(target_f), 3),
        "t_stop": round(float(target_stop), 3),
        "min_t_stop": round(float(t_floor), 3),
        "blades": int(kit["blades"]),
        "squeeze": float(kit["squeeze"]),
        "look_preset": kit["look_preset"],
        "camera_look_applied": look_applied,
        "breathing_applied": breathing_applied,
        "look_note": look_note,
    }
    cam[CINE_LENS_PROP] = json.dumps(meta)
    return meta


def _remove_cine_shot(scene, cam_obj, *, restore_original=True):
    import bpy
    from mathutils import Matrix

    rig_empty = _find_cine_rig(cam_obj)
    proxy_res = remove_gear_proxy(cam_obj)
    markers_removed = _clear_footstep_markers(scene, cam_obj.name)
    cam = cam_obj.data

    if rig_empty is None:
        for prop in (CINE_SHOT_PROP, CINE_FOOTSTEPS_PROP, CINE_AUDIT_PROP):
            if prop in cam:
                del cam[prop]
        return {
            "removed": bool(proxy_res["removed"] or markers_removed),
            "camera": cam_obj.name,
            "removed_proxies": proxy_res["removed_objects"],
            "markers_removed": markers_removed,
            "restored_original_state": False,
        }

    world_mat = cam_obj.matrix_world.copy()
    orig_raw = rig_empty.get(CINE_ORIG_PROP)
    rig_meta = json.loads(rig_empty[CINE_RIG_PROP]) if CINE_RIG_PROP in rig_empty else {}
    opt_act_name = rig_meta.get("optics_action") or f"Angelo_CineOptics_{cam_obj.name}"
    rig_act = rig_empty.animation_data.action if rig_empty.animation_data else None

    restored = False
    if restore_original and orig_raw:
        try:
            st = json.loads(orig_raw)
            op_name = st.get("orig_parent")
            orig_parent = bpy.data.objects.get(op_name) if op_name else None
            cam_obj.parent = orig_parent
            cam_obj.parent_type = st.get("orig_parent_type", "OBJECT")
            if orig_parent is not None and st.get("orig_parent_bone"):
                cam_obj.parent_bone = st["orig_parent_bone"]
            cam_obj.matrix_parent_inverse = Matrix(st["orig_parent_inv"])
            cam_obj.location = tuple(st["orig_loc"])
            cam_obj.rotation_mode = st.get("orig_rot_mode", "XYZ")
            cam_obj.rotation_euler = tuple(st["orig_rot_euler"])
            if "orig_rot_quat" in st:
                cam_obj.rotation_quaternion = tuple(st["orig_rot_quat"])

            # Restore duplicated shared camera datablock if applicable
            if st.get("orig_cam_data"):
                orig_cd = bpy.data.cameras.get(st["orig_cam_data"])
                if orig_cd is not None:
                    dup_cd = cam_obj.data
                    cam_obj.data = orig_cd
                    cam = orig_cd
                    if dup_cd is not orig_cd and dup_cd.users == 0:
                        bpy.data.cameras.remove(dup_cd)

            # Rebind preserved original optical Action (zero loss of artist lens/focus F-Curves!)
            orig_act_name = st.get("orig_cam_action")
            orig_act = bpy.data.actions.get(orig_act_name) if orig_act_name else None
            if orig_act is not None:
                ad = cam.animation_data or cam.animation_data_create()
                ad.action = orig_act
                orig_act.use_fake_user = bool(st.get("orig_cam_action_fake", False))
            elif cam.animation_data is not None and cam.animation_data.action is not None:
                if cam.animation_data.action.name == opt_act_name:
                    cam.animation_data.action = None

            cam.lens = float(st.get("orig_lens", cam.lens))
            cam.sensor_width = float(st.get("orig_sensor_width", cam.sensor_width))
            cam.sensor_height = float(st.get("orig_sensor_height", cam.sensor_height))
            cam.sensor_fit = str(st.get("orig_sensor_fit", cam.sensor_fit))
            cam.dof.use_dof = bool(st.get("orig_dof_use", cam.dof.use_dof))
            cam.dof.focus_distance = float(st.get("orig_dof_dist", cam.dof.focus_distance))
            cam.dof.aperture_fstop = float(st.get("orig_dof_fstop", cam.dof.aperture_fstop))
            cam.dof.aperture_blades = int(st.get("orig_dof_blades", cam.dof.aperture_blades))
            cam.dof.aperture_ratio = float(st.get("orig_dof_ratio", cam.dof.aperture_ratio))
            if CINE_LENS_PROP in cam:
                del cam[CINE_LENS_PROP]
            restored = True
        except Exception:
            restored = False
    if not restored:
        cam_obj.parent = None
        cam_obj.matrix_world = world_mat

    rig_name = rig_empty.name
    bpy.data.objects.remove(rig_empty, do_unlink=True)
    if rig_act is not None and rig_act.users == 0:
        bpy.data.actions.remove(rig_act)
    if restore_original:
        opt_act = bpy.data.actions.get(opt_act_name)
        if opt_act is not None and opt_act.users == 0:
            bpy.data.actions.remove(opt_act)

    for prop in (CINE_SHOT_PROP, CINE_FOOTSTEPS_PROP, CINE_AUDIT_PROP):
        if prop in cam:
            del cam[prop]
    return {
        "removed": True,
        "camera": cam_obj.name,
        "removed_rig": rig_name,
        "removed_proxies": proxy_res["removed_objects"],
        "markers_removed": markers_removed,
        "restored_original_state": restored,
    }


def _collect_keep_trajectories(scene, names, frame_start, frame_end):
    out = {}
    for nm in names or ():
        obj = scene.objects.get(nm)
        if obj is not None:
            out[nm] = _sample_object_world_positions(scene, obj, frame_start, frame_end)
    return out


def apply_cine_camera_ops(context, operation):
    """Execute ``cine_camera_ops`` live inside Blender 5.3."""
    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    bad = validate_allowed_keys(p, _ALLOWED_KEYS, "cine_camera_ops", op)
    if bad is not None:
        return bad
    scene = context.scene
    dry_run = bool(p.get("dry_run", False))

    # 1. LIST_CATALOG (read-only)
    if op == "LIST_CATALOG":
        return make_measured_receipt(
            "cine_camera_ops", op,
            measured=list_catalog_payload(),
            scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 2. INSPECT (read-only)
    if op == "INSPECT":
        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_measured_receipt(
                "cine_camera_ops", op,
                measured={"has_camera": False, "camera": None},
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        rig_empty = _find_cine_rig(cam_obj)
        proxy_obj = find_gear_proxy(cam_obj)
        cam = cam_obj.data
        measured = {
            "has_camera": True,
            "camera": cam_obj.name,
            "has_cine_rig": rig_empty is not None,
            "rig_empty": rig_empty.name if rig_empty is not None else None,
            "has_proxy": proxy_obj is not None,
            "proxy_object": proxy_obj.name if proxy_obj is not None else None,
            "rig_meta": json.loads(rig_empty[CINE_RIG_PROP]) if (rig_empty and CINE_RIG_PROP in rig_empty) else None,
            "shot_spec": json.loads(cam[CINE_SHOT_PROP]) if CINE_SHOT_PROP in cam else None,
            "lens_kit_meta": json.loads(cam[CINE_LENS_PROP]) if CINE_LENS_PROP in cam else None,
            "last_audit": json.loads(cam[CINE_AUDIT_PROP]) if CINE_AUDIT_PROP in cam else None,
            "footstep_count": len(json.loads(cam[CINE_FOOTSTEPS_PROP])) if CINE_FOOTSTEPS_PROP in cam else 0,
            "lens_mm": round(float(cam.lens), 3),
            "sensor_width_mm": round(float(cam.sensor_width), 3),
            "sensor_height_mm": round(float(cam.sensor_height), 3),
            "aperture_fstop": round(float(cam.dof.aperture_fstop), 3),
            "focus_distance_m": round(float(cam.dof.focus_distance), 3),
        }
        return make_measured_receipt(
            "cine_camera_ops", op,
            measured=measured, scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 3. APPLY_LENS_KIT
    if op == "APPLY_LENS_KIT":
        explicit_cam = p.get("camera_object")
        cam_obj = _resolve_camera(context, explicit_cam, create_if_missing=False)
        if explicit_cam and cam_obj is None:
            return make_error_receipt("cine_camera_ops", "NOT_FOUND", f"Camera object {explicit_cam!r} not found", field="camera_object")
        kit_id = str(p.get("lens_kit") or "CLASSIC_S35").upper()
        if kit_id not in LENS_KITS:
            return make_error_receipt("cine_camera_ops", "VALIDATION", f"Unknown lens_kit {kit_id!r}", field="lens_kit")
        if dry_run:
            kit = LENS_KITS[kit_id]
            tf = float(p.get("focal_mm") or (cam_obj.data.lens if cam_obj else kit["default_focal_mm"]))
            if bool(p.get("snap_focal", True)):
                tf = snap_focal_to_kit(kit_id, tf)
            t_fl = min_t_stop_for_focal(kit_id, tf)
            return make_measured_receipt(
                "cine_camera_ops", op,
                measured={
                    "dry_run": True,
                    "camera": cam_obj.name if cam_obj else str(p.get("camera_name") or "Angelo_Cine_Camera"),
                    "lens_kit": kit_id,
                    "focal_mm": round(tf, 3),
                    "t_stop": round(max(t_fl, float(p.get("fstop") or t_fl)), 3),
                },
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        if cam_obj is None:
            cam_obj = _resolve_camera(context, None, create_if_missing=True, create_name=str(p.get("camera_name") or "Angelo_Cine_Camera"))
        try:
            meta = _apply_lens_kit_to_camera(
                scene, cam_obj, kit_id,
                focal_mm=p.get("focal_mm"),
                fstop=p.get("fstop"),
                snap_focal=bool(p.get("snap_focal", True)),
                apply_camera_look=bool(p.get("apply_camera_look", False)),
                enable_breathing=bool(p.get("enable_breathing", True)),
            )
        except ValueError as err:
            return make_error_receipt("cine_camera_ops", "VALIDATION", str(err), field="lens_kit")
        return make_measured_receipt(
            "cine_camera_ops", op,
            measured=meta, changed=[{"name": cam_obj.name, "type": "CAMERA"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 4. COMPILE_SHOT (strictly read-only when dry_run=True — zero Blender allocations!)
    if op == "COMPILE_SHOT":
        explicit_cam = p.get("camera_object")
        cam_obj = _resolve_camera(context, explicit_cam, create_if_missing=False)
        if explicit_cam and cam_obj is None:
            return make_error_receipt("cine_camera_ops", "NOT_FOUND", f"Camera object {explicit_cam!r} not found", field="camera_object")

        fps = _scene_fps(scene, p.get("fps"))
        f0 = int(p.get("frame_start") if p.get("frame_start") is not None else scene.frame_start)
        f1_param = p.get("frame_end")
        if f1_param is not None and int(f1_param) < f0:
            return make_error_receipt("cine_camera_ops", "VALIDATION", f"frame_end ({f1_param}) must be >= frame_start ({f0})", field="frame_end")

        target_name = p.get("target_object")
        target_obj = scene.objects.get(target_name) if target_name else None
        if target_name and target_obj is None:
            return make_error_receipt("cine_camera_ops", "NOT_FOUND", f"Target object {target_name!r} not found", field="target_object")
        subj_name = p.get("subject_object")
        subj_obj = scene.objects.get(subj_name) if subj_name else None
        if subj_name and subj_obj is None:
            return make_error_receipt("cine_camera_ops", "NOT_FOUND", f"Subject object {subj_name!r} not found", field="subject_object")
        framing_obj = subj_obj or target_obj

        # Virtual optical baseline when dry_run on a camera-less scene
        virt_lens = float(cam_obj.data.lens) if cam_obj is not None else 35.0
        virt_sw = float(cam_obj.data.sensor_width) if cam_obj is not None else 36.0
        virt_sh = float(cam_obj.data.sensor_height) if cam_obj is not None else 20.25
        virt_fit = str(cam_obj.data.sensor_fit) if cam_obj is not None else "AUTO"
        virt_fstop = float(cam_obj.data.dof.aperture_fstop) if cam_obj is not None else 2.8

        # Build shot spec from preset or explicit marks/framing/follow (respecting nullable support!)
        if p.get("preset"):
            center = tuple(framing_obj.matrix_world.translation) if framing_obj is not None else (0.0, 0.0, 1.0)
            shot_spec = _build_preset_shot(p["preset"], center, p)
        else:
            shot_spec = {
                "support": str(p.get("support") or "SHOULDER").upper(),
                "marks": list(p.get("marks") or []),
                "passes": list(p.get("passes") or []),
                "whips": list(p.get("whips") or []),
                "pulls": list(p.get("pulls") or []),
                "zooms": list(p.get("zooms") or []),
                "operator": dict(p.get("operator") or {}),
                "follow_mode": str(p.get("follow_mode") or "NONE").upper(),
                "follow_offset": p.get("follow_offset"),
                "duration_s": p.get("duration_s"),
                "head_late_s": p.get("head_late_s"),
                "lens_kit": p.get("lens_kit"),
                "focal_mm": p.get("focal_mm"),
                "snap_focal": bool(p.get("snap_focal", True)),
                "kerb_smooth": p.get("kerb_smooth"),
                "seed": int(p.get("seed", 42)),
            }
            if p.get("framing") and framing_obj is not None and not shot_spec["marks"]:
                base_xyz, subj_h, subj_fwd = _measure_subject_bounds(framing_obj)
                # Resolve FINAL optics FIRST (kit + snap + fit + squeeze) so framing & compiler agree 100%!
                lk_key = str(p.get("lens_kit") or "").upper()
                if lk_key in LENS_KITS:
                    kit_d = LENS_KITS[lk_key]
                    f_mm = float(p.get("focal_mm") or kit_d["default_focal_mm"])
                    if bool(shot_spec.get("snap_focal", True)):
                        f_mm = snap_focal_to_kit(lk_key, f_mm)
                    gw_mm = float(kit_d["gate_width_mm"])
                    gh_mm = float(kit_d["gate_height_mm"])
                    s_fit = "HORIZONTAL"
                    sq = float(kit_d["squeeze"])
                else:
                    f_mm = float(p.get("focal_mm") or virt_lens or 35.0)
                    gw_mm = float(virt_sw or 36.0)
                    gh_mm = float(virt_sh or 20.25)
                    s_fit = virt_fit
                    sq = 1.0
                shot_spec["focal_mm"] = f_mm
                fg_base = None
                if subj_obj is not None and target_obj is not None and subj_obj is not target_obj:
                    fg_base, _, _ = _measure_subject_bounds(target_obj)
                fr_pose = compute_framing_camera_pose(
                    base_xyz,
                    subject_height_m=subj_h,
                    subject_forward_xy=subj_fwd,
                    framing=p["framing"],
                    focal_mm=f_mm,
                    gate_width_mm=gw_mm,
                    gate_height_mm=gh_mm,
                    sensor_fit=s_fit,
                    squeeze=sq,
                    aspect_ratio=_scene_aspect(scene),
                    azimuth_deg=p.get("framing_azimuth_deg"),
                    foreground_base_xyz=fg_base,
                )
                dur_fr = float(shot_spec.get("duration_s") or 3.0)
                if shot_spec["follow_mode"] in ("FOLLOW", "TRAIL") and shot_spec.get("follow_offset") is None:
                    # Offset relative to object origin (not look_at!) + aim_z_offset so camera frames head/chest height!
                    obj_orig = framing_obj.matrix_world.translation
                    shot_spec["follow_offset"] = [
                        round(fr_pose["camera_position"][0] - float(obj_orig.x), 4),
                        round(fr_pose["camera_position"][1] - float(obj_orig.y), 4),
                        round(fr_pose["camera_position"][2] - float(obj_orig.z), 4),
                    ]
                    shot_spec["aim_z_offset"] = round(fr_pose["look_at"][2] - float(obj_orig.z), 4)
                else:
                    shot_spec["marks"] = [
                        {"t": 0.0, "position": fr_pose["camera_position"], "look_at": fr_pose["look_at"], "focus_m": fr_pose["focus_m"]},
                        {"t": dur_fr, "position": fr_pose["camera_position"], "look_at": fr_pose["look_at"], "focus_m": fr_pose["focus_m"]},
                    ]
                shot_spec["framing"] = fr_pose["framing"]
            if p.get("arm"):
                arm = dict(p["arm"])
                if arm.get("pivot") is None and arm.get("target_object"):
                    ao = scene.objects.get(arm["target_object"])
                    if ao is not None:
                        arm["pivot"] = [float(v) for v in ao.matrix_world.translation]
                shot_spec["arm"] = arm

        if p.get("operator"):
            shot_spec["operator"] = dict(p["operator"])
        if shot_spec.get("duration_s") is None and f1_param is not None and int(f1_param) > f0:
            shot_spec["duration_s"] = (int(f1_param) - f0) / fps

        # Persist target/subject/keep references inside shot_spec so AUTO_FIX preserves full shot intent!
        track_obj = framing_obj or target_obj
        if track_obj is not None:
            shot_spec["target_object"] = track_obj.name
        if subj_obj is not None:
            shot_spec["subject_object"] = subj_obj.name
        keep_names = list(p.get("keep_objects") or ())
        if not keep_names and track_obj is not None:
            keep_names = [track_obj.name]
        if keep_names:
            shot_spec["keep_objects"] = list(keep_names)

        # Sample live animated target trajectory & dynamic pull targets
        target_traj = None
        est_f1 = int(f1_param) if f1_param is not None else (f0 + int(round(float(shot_spec.get("duration_s") or 5.0) * fps)))
        if track_obj is not None:
            target_traj = _sample_object_world_positions(scene, track_obj, f0, max(f0 + 1, est_f1))

        resolved_pulls = {}
        for idx, pl in enumerate(sorted(shot_spec.get("pulls") or (), key=lambda q: float(q["at_s"]))):
            pt_name = pl.get("target_object")
            if pt_name and pt_name in scene.objects:
                resolved_pulls[idx] = _sample_object_world_positions(scene, scene.objects[pt_name], f0, max(f0 + 1, est_f1))

        try:
            compiled = compile_weighted_shot(
                shot_spec, fps=fps, frame_start=f0,
                target_trajectory=target_traj, resolved_pull_targets=resolved_pulls,
            )
        except ValueError as err:
            return make_error_receipt("cine_camera_ops", "VALIDATION", str(err))

        # Immediate 96 Hz self-audit summary (read-only — never mutates scene)
        keep_trajs = _collect_keep_trajectories(scene, keep_names, compiled["frame_start"], compiled["frame_end"]) if bool(p.get("check_framing", True)) else {}
        excl_names = list(p.get("exclude_objects") or ()) + keep_names
        coll_fn = _build_bvh_collision_fn(context, cam_obj, excl_names) if bool(p.get("check_collisions", True)) else None
        audit = audit_camera_trace(
            compiled["trace"],
            support=compiled["support"],
            legs=compiled["legs"],
            plan_trace=compiled["plan_trace"],
            hold_spans=compiled["hold_spans"],
            whip_events=compiled["whip_events"],
            lens_kit=compiled["lens_kit"],
            fstop=float(p.get("fstop") or virt_fstop or 2.8),
            gate_width_mm=compiled["gate_width_mm"],
            aspect_ratio=_scene_aspect(scene),
            keep_trajectories=keep_trajs,
            collision_fn=coll_fn,
            clearance_radius_m=float(p.get("clearance_radius_m", 0.22)),
            arm_pivot=(shot_spec.get("arm") or {}).get("pivot") if isinstance(shot_spec.get("arm"), dict) else None,
            fps=fps,
        )

        if dry_run:
            return make_measured_receipt(
                "cine_camera_ops", op,
                measured={
                    "dry_run": True,
                    "camera": cam_obj.name if cam_obj is not None else str(p.get("camera_name") or "Angelo_Cine_Camera"),
                    "support": compiled["support"],
                    "legs": compiled["legs"],
                    "frame_start": compiled["frame_start"],
                    "frame_end": compiled["frame_end"],
                    "duration_s": compiled["duration_s"],
                    "footstep_count": len(compiled["footsteps"]),
                    "audit": audit,
                },
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # Live commit: create default camera only AFTER validation & compilation succeeded
        if cam_obj is None:
            cam_obj = _resolve_camera(context, None, create_if_missing=True, create_name=str(p.get("camera_name") or "Angelo_Cine_Camera"))

        # CRITICAL: snapshot original camera baseline & optical action BEFORE applying any lens kit!
        _ensure_managed_rig(scene, cam_obj)

        lens_meta = None
        if shot_spec.get("lens_kit"):
            lens_meta = _apply_lens_kit_to_camera(
                scene, cam_obj, shot_spec["lens_kit"],
                focal_mm=float(compiled["frames"]["focals_mm"][0]),
                fstop=p.get("fstop"),
                snap_focal=bool(shot_spec.get("snap_focal", True)),
                apply_camera_look=bool(p.get("apply_camera_look", False)),
                enable_breathing=bool(p.get("enable_breathing", True)),
            )

        write_res = _write_compiled_shot_to_blender(
            scene, cam_obj, compiled, shot_spec,
            emit_footsteps=bool(p.get("emit_footsteps", False)),
            create_markers=bool(p.get("create_markers", True)),
        )
        cam_obj.data[CINE_AUDIT_PROP] = json.dumps({
            "passed": audit["passed"], "fault_count": audit["fault_count"],
            "look_count": audit["look_count"], "summary": audit["summary"],
            "faults": audit["faults"][:12], "looks": audit["looks"][:12],
        })

        proxy_meta = None
        if bool(p.get("spawn_gear_proxy", False)):
            proxy_meta = spawn_gear_proxy(scene, cam_obj, compiled["support"], viewport_only=bool(p.get("viewport_only_proxy", True)))

        changed = [{"name": write_res["rig_empty"], "type": "EMPTY"}, {"name": cam_obj.name, "type": "CAMERA"}]
        if proxy_meta:
            changed.append({"name": proxy_meta["proxy_object"], "type": "MESH"})

        return make_measured_receipt(
            "cine_camera_ops", op,
            measured={
                "camera": cam_obj.name,
                "support": compiled["support"],
                "legs": compiled["legs"],
                "frame_start": compiled["frame_start"],
                "frame_end": compiled["frame_end"],
                "duration_s": compiled["duration_s"],
                "fps": compiled["fps"],
                "footstep_count": len(compiled["footsteps"]),
                "lens_kit": lens_meta,
                "proxy": proxy_meta,
                "audit": audit,
                **write_res,
            },
            changed=changed,
            next_ops=[{"kind": "cine_camera_ops", "operation": "AUTO_FIX", "camera_object": cam_obj.name}] if not audit["passed"] else [],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 5. AUDIT_CAMERA (read-only — true subframe 96 Hz evaluation on ANY Blender camera!)
    if op == "AUDIT_CAMERA":
        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_error_receipt("cine_camera_ops", "NOT_FOUND", "No camera found in scene", field="camera_object")
        fps = _scene_fps(scene, p.get("fps"))
        rig_empty = _find_cine_rig(cam_obj)
        rig_meta = json.loads(rig_empty[CINE_RIG_PROP]) if (rig_empty and CINE_RIG_PROP in rig_empty) else {}
        lens_meta = json.loads(cam_obj.data[CINE_LENS_PROP]) if CINE_LENS_PROP in cam_obj.data else {}
        shot_spec = json.loads(cam_obj.data[CINE_SHOT_PROP]) if CINE_SHOT_PROP in cam_obj.data else {}

        f0 = int(p.get("frame_start") if p.get("frame_start") is not None else rig_meta.get("frame_start", scene.frame_start))
        f1 = int(p.get("frame_end") if p.get("frame_end") is not None else rig_meta.get("frame_end", scene.frame_end))
        if f1 <= f0:
            f1 = f0 + max(1, int(round(fps)))

        sup = str(p.get("support") or rig_meta.get("support") or shot_spec.get("support") or "SHOULDER").upper()
        trace = _sample_camera_trace(scene, cam_obj, f0, f1, fps, subframe_audit=True)
        keep_names = list(p.get("keep_objects") or shot_spec.get("keep_objects") or ())
        if not keep_names and (p.get("target_object") or shot_spec.get("target_object")):
            keep_names = [p.get("target_object") or shot_spec.get("target_object")]
        keep_trajs = _collect_keep_trajectories(scene, keep_names, f0, f1) if bool(p.get("check_framing", True)) else {}
        excl = list(p.get("exclude_objects") or ()) + keep_names
        coll_fn = _build_bvh_collision_fn(context, cam_obj, excl) if bool(p.get("check_collisions", True)) else None

        audit = audit_camera_trace(
            trace,
            support=sup,
            legs=rig_meta.get("legs"),
            whip_events=shot_spec.get("whips"),
            lens_kit=p.get("lens_kit") or lens_meta.get("lens_kit"),
            fstop=float(p.get("fstop") or cam_obj.data.dof.aperture_fstop or 2.8),
            gate_width_mm=float(cam_obj.data.sensor_width),
            aspect_ratio=_scene_aspect(scene),
            keep_trajectories=keep_trajs,
            collision_fn=coll_fn,
            clearance_radius_m=float(p.get("clearance_radius_m", 0.22)),
            arm_pivot=(shot_spec.get("arm") or {}).get("pivot") if isinstance(shot_spec.get("arm"), dict) else None,
            fps=fps,
        )
        audit["camera"] = cam_obj.name
        audit["support"] = sup
        audit["frame_start"] = f0
        audit["frame_end"] = f1
        audit["evaluated_substeps"] = int(trace.get("substeps", 1))
        return make_measured_receipt(
            "cine_camera_ops", op,
            measured=audit, scene_changed=False, undo_steps=0,
            next_ops=[{"kind": "cine_camera_ops", "operation": "AUTO_FIX", "camera_object": cam_obj.name}] if not audit["passed"] else [],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 6. AUTO_FIX (verified bisection timing relaxation preserving FOLLOW/TRAIL & dynamic focus pulls)
    if op == "AUTO_FIX":
        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_error_receipt("cine_camera_ops", "NOT_FOUND", "No camera found in scene", field="camera_object")
        fps = _scene_fps(scene, p.get("fps"))
        rig_empty = _find_cine_rig(cam_obj)
        rig_meta = json.loads(rig_empty[CINE_RIG_PROP]) if (rig_empty and CINE_RIG_PROP in rig_empty) else {}
        f0 = int(p.get("frame_start") if p.get("frame_start") is not None else rig_meta.get("frame_start", scene.frame_start))

        if CINE_SHOT_PROP in cam_obj.data:
            shot_spec = json.loads(cam_obj.data[CINE_SHOT_PROP])
            if p.get("support"):
                shot_spec["support"] = str(p["support"]).upper()
        else:
            f1 = int(p.get("frame_end") if p.get("frame_end") is not None else scene.frame_end)
            tr = _sample_camera_trace(scene, cam_obj, f0, max(f0 + 2, f1), fps)
            idxs = np.unique(np.linspace(0, len(tr["t"]) - 1, min(8, len(tr["t"])), dtype=int))
            from .critic import euler_xyz_to_basis
            _r, _u, fwds = euler_xyz_to_basis(tr["eulers_xyz"])
            marks = []
            for idx in idxs:
                ep = tr["positions"][idx]
                lk = ep + fwds[idx] * max(1.0, float(tr["focus_m"][idx]))
                marks.append({"t": round(float(tr["t"][idx]), 4), "position": ep.tolist(), "look_at": lk.tolist()})
            shot_spec = {"support": str(p.get("support") or rig_meta.get("support") or "SHOULDER").upper(), "marks": marks}

        # Live trajectory callbacks so FOLLOW/TRAIL, dynamic pulls, and keep_objects stay synced across stretched durations!
        tgt_name = p.get("target_object") or shot_spec.get("target_object")
        tgt_obj = scene.objects.get(tgt_name) if tgt_name else None
        keep_names = list(p.get("keep_objects") or shot_spec.get("keep_objects") or ())
        if not keep_names and tgt_obj is not None:
            keep_names = [tgt_obj.name]
        excl = list(p.get("exclude_objects") or ()) + keep_names
        coll_fn = _build_bvh_collision_fn(context, cam_obj, excl) if bool(p.get("check_collisions", True)) else None

        def _tgt_traj_fn(fa, fb):
            if tgt_obj is None:
                return None
            return _sample_object_world_positions(scene, tgt_obj, fa, max(fa + 1, fb))

        def _pull_targs_fn(spec_c, fa, fb):
            out_p = {}
            for idx, pl in enumerate(sorted(spec_c.get("pulls") or (), key=lambda q: float(q["at_s"]))):
                pn = pl.get("target_object")
                if pn and pn in scene.objects:
                    out_p[idx] = _sample_object_world_positions(scene, scene.objects[pn], fa, max(fa + 1, fb))
            return out_p

        def _keep_trajs_fn(fa, fb):
            if not bool(p.get("check_framing", True)) or not keep_names:
                return {}
            return _collect_keep_trajectories(scene, keep_names, fa, max(fa + 1, fb))

        res = auto_fix_shot(
            shot_spec,
            fps=fps,
            frame_start=f0,
            max_rounds=int(p.get("max_fix_rounds", 8)),
            collision_fn=coll_fn,
            clearance_radius_m=float(p.get("clearance_radius_m", 0.22)),
            keep_trajectories_fn=_keep_trajs_fn,
            target_trajectory_fn=_tgt_traj_fn if tgt_obj is not None else None,
            pull_targets_fn=_pull_targs_fn,
            fstop=float(p.get("fstop") or cam_obj.data.dof.aperture_fstop or 2.8),
            aspect_ratio=_scene_aspect(scene),
        )

        if dry_run or not res["fixed"]:
            return make_measured_receipt(
                "cine_camera_ops", op,
                measured={
                    "camera": cam_obj.name,
                    "dry_run": dry_run,
                    "fixed": res["fixed"],
                    "verified": res["verified"],
                    "reason": res["reason"],
                    "scale_applied": res["scale_applied"],
                    "trials": res["trials"],
                    "before_faults": res["before"]["fault_count"],
                    "after_faults": res["after"]["fault_count"],
                    "before_looks": res["before"]["look_count"],
                    "after_looks": res["after"]["look_count"],
                    "after_audit": res["after"],
                },
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        write_res = _write_compiled_shot_to_blender(
            scene, cam_obj, res["compiled"], res["fixed_spec"],
            emit_footsteps=bool(p.get("emit_footsteps", False)),
            create_markers=bool(p.get("create_markers", True)),
        )
        cam_obj.data[CINE_AUDIT_PROP] = json.dumps({
            "passed": res["after"]["passed"], "fault_count": res["after"]["fault_count"],
            "look_count": res["after"]["look_count"], "summary": res["after"]["summary"],
            "faults": res["after"]["faults"][:12], "looks": res["after"]["looks"][:12],
        })
        return make_measured_receipt(
            "cine_camera_ops", op,
            measured={
                "camera": cam_obj.name,
                "fixed": True,
                "verified": res["verified"],
                "reason": res["reason"],
                "scale_applied": res["scale_applied"],
                "trials": res["trials"],
                "before_faults": res["before"]["fault_count"],
                "after_faults": res["after"]["fault_count"],
                "before_looks": res["before"]["look_count"],
                "after_looks": res["after"]["look_count"],
                "frame_start": res["compiled"]["frame_start"],
                "frame_end": res["compiled"]["frame_end"],
                "duration_s": res["compiled"]["duration_s"],
                "after_audit": res["after"],
                **write_res,
            },
            changed=[{"name": write_res["rig_empty"], "type": "EMPTY"}, {"name": cam_obj.name, "type": "CAMERA"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 7. EXPORT_FOOTSTEPS
    if op == "EXPORT_FOOTSTEPS":
        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_error_receipt("cine_camera_ops", "NOT_FOUND", "No camera found in scene", field="camera_object")
        footsteps = json.loads(cam_obj.data[CINE_FOOTSTEPS_PROP]) if CINE_FOOTSTEPS_PROP in cam_obj.data else []
        markers_added, markers_removed = (0, 0)
        mutated = False
        if bool(p.get("create_markers", True)) and not dry_run:
            markers_added, markers_removed = _sync_footstep_markers(scene, cam_obj.name, footsteps)
            mutated = (markers_added > 0 or markers_removed > 0)
        return make_measured_receipt(
            "cine_camera_ops", op,
            measured={
                "camera": cam_obj.name,
                "dry_run": dry_run,
                "footstep_count": len(footsteps),
                "markers_added": markers_added,
                "markers_removed": markers_removed,
                "footsteps": footsteps,
            },
            scene_changed=mutated, undo_steps=1 if mutated else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 8. SPAWN_GEAR_PROXY / REMOVE_GEAR_PROXY
    if op == "SPAWN_GEAR_PROXY":
        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_error_receipt("cine_camera_ops", "NOT_FOUND", "No camera found in scene", field="camera_object")
        rig_empty = _find_cine_rig(cam_obj)
        rig_meta = json.loads(rig_empty[CINE_RIG_PROP]) if (rig_empty and CINE_RIG_PROP in rig_empty) else {}
        sup = str(p.get("support") or rig_meta.get("support") or "SHOULDER").upper()
        if dry_run:
            return make_measured_receipt(
                "cine_camera_ops", op,
                measured={"dry_run": True, "camera": cam_obj.name, "support": sup},
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        meta = spawn_gear_proxy(scene, cam_obj, sup, viewport_only=bool(p.get("viewport_only_proxy", True)))
        return make_measured_receipt(
            "cine_camera_ops", op,
            measured=meta, changed=[{"name": meta["proxy_object"], "type": "MESH"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "REMOVE_GEAR_PROXY":
        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_error_receipt("cine_camera_ops", "NOT_FOUND", "No camera found in scene", field="camera_object")
        if dry_run:
            px = find_gear_proxy(cam_obj)
            return make_measured_receipt(
                "cine_camera_ops", op,
                measured={"dry_run": True, "camera": cam_obj.name, "would_remove": [px.name] if px else []},
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        res = remove_gear_proxy(cam_obj)
        return make_measured_receipt(
            "cine_camera_ops", op,
            measured=res, scene_changed=bool(res["removed"]), undo_steps=1 if res["removed"] else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 9. BAKE_SHOT (standalone continuous F-Curves directly on cam_obj; parent-safe & dry-run safe!)
    if op == "BAKE_SHOT":
        from mathutils import Euler, Matrix

        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_error_receipt("cine_camera_ops", "NOT_FOUND", "No camera found in scene", field="camera_object")
        rig_empty = _find_cine_rig(cam_obj)
        rig_meta = json.loads(rig_empty[CINE_RIG_PROP]) if (rig_empty and CINE_RIG_PROP in rig_empty) else {}
        f0 = int(p.get("frame_start") if p.get("frame_start") is not None else rig_meta.get("frame_start", scene.frame_start))
        f1 = int(p.get("frame_end") if p.get("frame_end") is not None else rig_meta.get("frame_end", scene.frame_end))
        if f1 <= f0:
            f1 = f0 + 1
        if dry_run:
            return make_measured_receipt(
                "cine_camera_ops", op,
                measured={
                    "dry_run": True, "camera": cam_obj.name,
                    "has_managed_rig": rig_empty is not None,
                    "frame_start": f0, "frame_end": f1,
                },
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        fps = _scene_fps(scene, p.get("fps"))
        tr = _sample_camera_trace(scene, cam_obj, f0, f1, fps)
        frames = list(range(f0, f1 + 1))

        # Preserve any retained external parent space (never bake world coords into local channels under an external parent!)
        ext_parent = None if rig_empty is not None else cam_obj.parent
        local_pos = np.zeros_like(tr["positions"])
        local_eul = np.zeros_like(tr["eulers_xyz"])
        if ext_parent is not None:
            saved_f, saved_sf = scene.frame_current, scene.frame_subframe
            prev_e = None
            try:
                for i, fr in enumerate(frames):
                    scene.frame_set(fr, subframe=0.0)
                    w_mat = Matrix.Translation(tr["positions"][i]) @ Euler(tr["eulers_xyz"][i], "XYZ").to_matrix().to_4x4()
                    p_inv = (ext_parent.matrix_world @ cam_obj.matrix_parent_inverse).inverted()
                    l_mat = p_inv @ w_mat
                    loc, quat, _s = l_mat.decompose()
                    e = quat.to_euler("XYZ", prev_e) if prev_e is not None else quat.to_euler("XYZ")
                    prev_e = e.copy()
                    local_pos[i] = (float(loc.x), float(loc.y), float(loc.z))
                    local_eul[i] = (float(e.x), float(e.y), float(e.z))
            finally:
                scene.frame_set(saved_f, subframe=saved_sf)
        else:
            local_pos = tr["positions"]
            local_eul = tr["eulers_xyz"]

        had_managed_rig = rig_empty is not None
        if had_managed_rig:
            _remove_cine_shot(scene, cam_obj, restore_original=False)
        cam_obj.rotation_mode = "XYZ"
        act_name = f"{cam_obj.name}_BakedCineShot"
        for ax in range(3):
            write_fcurve_samples(
                cam_obj, "location", ax,
                [(fr, float(local_pos[i, ax])) for i, fr in enumerate(frames)],
                interpolation="LINEAR", action_name=act_name,
            )
            write_fcurve_samples(
                cam_obj, "rotation_euler", ax,
                [(fr, float(local_eul[i, ax])) for i, fr in enumerate(frames)],
                interpolation="LINEAR", action_name=act_name,
            )
        return make_measured_receipt(
            "cine_camera_ops", op,
            measured={
                "camera": cam_obj.name,
                "baked": True,
                "rig_detached": had_managed_rig,
                "preserved_external_parent": ext_parent.name if ext_parent is not None else None,
                "frame_start": f0,
                "frame_end": f1,
                "keyframes_written": len(frames) * 6,
            },
            changed=[{"name": cam_obj.name, "type": "CAMERA"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 10. REMOVE_SHOT (lossless restore)
    if op == "REMOVE_SHOT":
        cam_obj = _resolve_camera(context, p.get("camera_object"))
        if cam_obj is None:
            return make_error_receipt("cine_camera_ops", "NOT_FOUND", "No camera found in scene", field="camera_object")
        if dry_run:
            rig_e = _find_cine_rig(cam_obj)
            return make_measured_receipt(
                "cine_camera_ops", op,
                measured={"dry_run": True, "camera": cam_obj.name, "would_remove_rig": rig_e.name if rig_e else None},
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        res = _remove_cine_shot(scene, cam_obj, restore_original=True)
        return make_measured_receipt(
            "cine_camera_ops", op,
            measured=res,
            changed=[{"name": cam_obj.name, "type": "CAMERA"}] if res["removed"] else [],
            scene_changed=bool(res["removed"]), undo_steps=1 if res["removed"] else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 11. AUDIT_STORYBOARD (read-only bridge to storyboard_previs_ops with full cut-adjacency & lens/framing context)
    if op == "AUDIT_STORYBOARD":
        from ..storyboard_previs import ops as sb_ops, solver as sb_solver

        shots = sb_ops._load_shots(scene)
        fps_i = int(scene.render.fps or 24)
        fps_b = float(scene.render.fps_base or 1.0)
        fps_eff = float(fps_i) / max(1e-6, fps_b)
        origin = max(1, int(getattr(scene, "frame_start", 1) or 1))
        tl = sb_solver.compute_shot_timeline(shots, fps=fps_i, fps_base=fps_b, start_frame=origin)

        per_shot = []
        cut_inputs = []
        total_faults = 0
        total_looks = 0
        missing_cameras = 0
        subj_obj = None
        if p.get("subject_object"):
            subj_obj = scene.objects.get(p["subject_object"])
        elif p.get("target_object"):
            subj_obj = scene.objects.get(p["target_object"])
        elif p.get("keep_objects"):
            subj_obj = scene.objects.get(p["keep_objects"][0])

        for sh in tl["shots"]:
            cname = sh.get("camera_name")
            cobj = scene.objects.get(cname) if cname else None
            if cobj is None or cobj.type != "CAMERA":
                missing_cameras += 1
                per_shot.append({"shot_id": sh["shot_id"], "camera": cname, "status": "MISSING_CAMERA", "fault_count": 0, "look_count": 0})
                cut_inputs.append({"shot_id": sh["shot_id"], "camera": cname, "status": "MISSING_CAMERA"})
                continue
            rig_e = _find_cine_rig(cobj)
            rmeta = json.loads(rig_e[CINE_RIG_PROP]) if (rig_e and CINE_RIG_PROP in rig_e) else {}
            lmeta = json.loads(cobj.data[CINE_LENS_PROP]) if CINE_LENS_PROP in cobj.data else {}
            sspec = json.loads(cobj.data[CINE_SHOT_PROP]) if CINE_SHOT_PROP in cobj.data else {}
            sup = str(p.get("support") or rmeta.get("support") or sspec.get("support") or "SHOULDER").upper()
            f0_s = int(sh["frame_start"])
            f1_s = max(f0_s + 1, int(sh["frame_end"]))
            tr = _sample_camera_trace(scene, cobj, f0_s, f1_s, fps_eff, subframe_audit=True)
            k_names = list(p.get("keep_objects") or sspec.get("keep_objects") or ())
            if not k_names and subj_obj is not None:
                k_names = [subj_obj.name]
            k_trajs = _collect_keep_trajectories(scene, k_names, f0_s, f1_s) if bool(p.get("check_framing", True)) else {}
            excl_s = list(p.get("exclude_objects") or ()) + k_names
            coll_fn = _build_bvh_collision_fn(context, cobj, excl_s) if bool(p.get("check_collisions", True)) else None
            aud = audit_camera_trace(
                tr,
                support=sup,
                legs=rmeta.get("legs"),
                whip_events=sspec.get("whips"),
                lens_kit=p.get("lens_kit") or lmeta.get("lens_kit"),
                fstop=float(cobj.data.dof.aperture_fstop or 2.8),
                gate_width_mm=float(cobj.data.sensor_width),
                aspect_ratio=_scene_aspect(scene),
                keep_trajectories=k_trajs,
                collision_fn=coll_fn,
                clearance_radius_m=float(p.get("clearance_radius_m", 0.22)),
                arm_pivot=(sspec.get("arm") or {}).get("pivot") if isinstance(sspec.get("arm"), dict) else None,
                fps=fps_eff,
            )
            total_faults += aud["fault_count"]
            total_looks += aud["look_count"]
            per_shot.append({
                "shot_id": sh["shot_id"],
                "title": sh.get("title", ""),
                "camera": cobj.name,
                "support": sup,
                "frame_start": f0_s,
                "frame_end": f1_s,
                "passed": aud["passed"],
                "fault_count": aud["fault_count"],
                "look_count": aud["look_count"],
                "faults": aud["faults"][:8],
                "looks": aud["looks"][:8],
                "summary": aud["summary"],
            })

            cut_item = {
                "shot_id": sh["shot_id"],
                "camera": cobj.name,
                "frame_start": f0_s,
                "frame_end": f1_s,
                "start_pos": tr["positions"][0].tolist(),
                "end_pos": tr["positions"][-1].tolist(),
                "start_euler_xyz": tr["eulers_xyz"][0].tolist(),
                "end_euler_xyz": tr["eulers_xyz"][-1].tolist(),
                "start_focal_mm": float(tr["focals_mm"][0]),
                "end_focal_mm": float(tr["focals_mm"][-1]),
                "start_focus_m": float(tr["focus_m"][0]),
                "end_focus_m": float(tr["focus_m"][-1]),
                "gate_width_mm": float(cobj.data.sensor_width),
            }
            if subj_obj is not None:
                # Sample subject trajectory AND its facing axis AT shot end f1_s (never at stale current playhead!)
                s_pts, end_axis = _sample_object_world_positions(scene, subj_obj, f0_s, f1_s, return_end_axis=True)
                dt_sb = 1.0 / max(1.0, fps_eff)
                cut_item["subject_id"] = subj_obj.name
                cut_item["subject_start_pos"] = s_pts[0].tolist()
                cut_item["subject_end_pos"] = s_pts[-1].tolist()
                cut_item["subject_start_vel"] = ((s_pts[min(1, len(s_pts) - 1)] - s_pts[0]) / dt_sb).tolist()
                cut_item["subject_end_vel"] = ((s_pts[-1] - s_pts[max(0, len(s_pts) - 2)]) / dt_sb).tolist()
                cut_item["subject_axis_xy"] = list(end_axis)
            cut_inputs.append(cut_item)

        continuity = audit_cut_continuity(cut_inputs) if bool(p.get("check_continuity", True)) else {"cut_count": 0, "look_count": 0, "looks": [], "cuts": []}
        total_looks += int(continuity["look_count"])

        return make_measured_receipt(
            "cine_camera_ops", op,
            measured={
                "shot_count": len(tl["shots"]),
                "audited_shots": len(per_shot),
                "missing_cameras": missing_cameras,
                "status": "INCOMPLETE" if missing_cameras > 0 else ("PASSED" if total_faults == 0 else "FAULTS"),
                "passed": (total_faults == 0 and missing_cameras == 0),
                "total_faults": total_faults,
                "total_looks": total_looks,
                "shots": per_shot,
                "continuity": continuity,
            },
            scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("cine_camera_ops", "UNSUPPORTED_OP", f"Unknown cine_camera_ops operation {op!r}", field="operation")
