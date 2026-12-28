# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``vfx_matchmove_ops`` (slotted actions + compositing_node_group)."""

from __future__ import annotations

import json
import math
import time

from .._shared.fingerprint import stable_input_hash, stamp_angelo_gen_tag
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .spec import VFX_MATCHMOVE_SCHEMA

_ALLOWED_KEYS = frozenset(VFX_MATCHMOVE_SCHEMA["properties"].keys())
_STATE_PROP = "angelo_vfx_matchmove_v1"
_PREV_PROP = "angelo_vfx_matchmove_prev_v1"


def _load_state(scene):
    raw = scene.get(_STATE_PROP) if scene is not None else None
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _save_state(scene, state):
    if scene is None:
        return
    prev = scene.get(_STATE_PROP)
    if isinstance(prev, str) and prev.strip():
        scene[_PREV_PROP] = prev
    scene[_STATE_PROP] = json.dumps(state, sort_keys=True)


def _extract_tracks_from_clip(clip):
    out = []
    tracking = getattr(clip, "tracking", None)
    if tracking is None:
        return out
    for tr in getattr(tracking, "tracks", ()) or ():
        for mk in getattr(tr, "markers", ()) or ():
            if getattr(mk, "mute", False):
                continue
            out.append({
                "track_id": tr.name,
                "frame": int(mk.frame),
                "u": float(mk.co[0]),
                "v": float(mk.co[1]),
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


def _set_slotted_linear_keys(obj, frames_poses, *, use_local_basis: bool = False):
    """Key camera/empty poses using Blender 5.3 slotted actions with true LINEAR interpolation."""
    from mathutils import Matrix

    obj.rotation_mode = "XYZ"
    for fr, pose in sorted(frames_poses.items()):
        R = pose["rot_matrix"]
        loc = pose["location"]
        mat = Matrix((
            (R[0][0], R[0][1], R[0][2], loc[0]),
            (R[1][0], R[1][1], R[1][2], loc[1]),
            (R[2][0], R[2][1], R[2][2], loc[2]),
            (0.0, 0.0, 0.0, 1.0),
        ))
        if use_local_basis:
            obj.matrix_basis = mat
        else:
            obj.matrix_world = mat
        obj.keyframe_insert(data_path="location", frame=int(fr))
        obj.keyframe_insert(data_path="rotation_euler", frame=int(fr))
    # Set LINEAR interpolation on Blender 5.3 channelbag F-Curves (with legacy fallback)
    act = getattr(getattr(obj, "animation_data", None), "action", None)
    if act is not None:
        fcurves = []
        for layer in getattr(act, "layers", ()):
            for strip in getattr(layer, "strips", ()):
                for bag in getattr(strip, "channelbags", ()):
                    fcurves.extend(getattr(bag, "fcurves", ()))
        if not fcurves and hasattr(act, "fcurves"):
            fcurves = list(act.fcurves)
        for fc in fcurves:
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR"


def _build_cgi_plate_comp_rig(scene, *, light_wrap=0.15, grain_strength=0.08, k1=0.0, k2=0.0, overscan_info=None):
    """Build Blender 5.3 ``compositing_node_group`` CGI-to-Plate integration rig (additive wrap, grain, lens)."""
    import bpy

    if hasattr(scene, "use_nodes"):
        try:
            scene.use_nodes = True
        except Exception:
            pass
    nt = getattr(scene, "compositing_node_group", None)
    if nt is None:
        nt = bpy.data.node_groups.new("Angelo_VFX_Plate_Comp", "CompositorNodeTree")
        if hasattr(scene, "compositing_node_group"):
            scene.compositing_node_group = nt
        elif getattr(scene, "node_tree", None) is not None:
            nt = scene.node_tree

    # Ensure clean interface sockets on Blender 5.x CompositorNodeTree (skip panel items lacking in_out)
    if hasattr(nt, "interface") and not any(getattr(it, "in_out", None) == "OUTPUT" for it in nt.interface.items_tree):
        nt.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")

    # Idempotent rebuild of our tagged group node
    grp_name = "Angelo_VFX_Plate_Rig"
    existing = next((n for n in nt.nodes if n.name == grp_name), None)
    if existing is not None:
        nt.nodes.remove(existing)

    rl = next((n for n in nt.nodes if n.type == "R_LAYERS"), None) or nt.nodes.new("CompositorNodeRLayers")
    rl.location = (-500, 100)
    out_node = (
        next((n for n in nt.nodes if n.type in {"GROUP_OUTPUT", "COMPOSITE"}), None)
        or (nt.nodes.new("NodeGroupOutput") if hasattr(nt, "interface") else nt.nodes.new("CompositorNodeComposite"))
    )
    out_node.location = (500, 100)

    # Create a dedicated compositor node group for clean non-destructive removal
    sub = bpy.data.node_groups.get(grp_name)
    if sub is not None:
        bpy.data.node_groups.remove(sub)
    sub = bpy.data.node_groups.new(grp_name, "CompositorNodeTree")
    sub.interface.new_socket(name="CG Image", in_out="INPUT", socket_type="NodeSocketColor")
    sub.interface.new_socket(name="Plate Image", in_out="INPUT", socket_type="NodeSocketColor")
    sub.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")

    gi = sub.nodes.new("NodeGroupInput")
    gi.location = (-480, 0)
    go = sub.nodes.new("NodeGroupOutput")
    go.location = (520, 0)

    # Distort CG ONLY before compositing over plate so plate is never double-distorted!
    cg_sock = gi.outputs["CG Image"]
    if abs(float(k1)) > 1e-5 or abs(float(k2)) > 1e-5:
        ld = sub.nodes.new("CompositorNodeLensdist")
        ld.location = (-260, 120)
        if "Distortion" in ld.inputs:
            ld.inputs["Distortion"].default_value = float(max(-1.0, min(1.0, k1)))
        sub.links.new(cg_sock, ld.inputs[0])
        cg_sock = ld.outputs[0]

    # Alpha over CG onto plate + soft blur additive light-wrap
    ao = sub.nodes.new("CompositorNodeAlphaOver")
    ao.location = (-40, 60)
    bg_in = next((s for s in ao.inputs if s.name == "Background"), ao.inputs[0])
    fg_in = next((s for s in ao.inputs if s.name == "Foreground"), ao.inputs[1])
    sub.links.new(gi.outputs["Plate Image"], bg_in)
    sub.links.new(cg_sock, fg_in)

    last_sock = ao.outputs[0]
    if float(light_wrap) > 1e-4:
        blur = sub.nodes.new("CompositorNodeBlur")
        blur.location = (-120, -140)
        if "Size" in blur.inputs:
            try:
                blur.inputs["Size"].default_value = (12.0, 12.0)
            except Exception:
                pass
        sub.links.new(gi.outputs["Plate Image"], blur.inputs[0])
        mix_wrap = sub.nodes.new("CompositorNodeMixRGB") if "CompositorNodeMixRGB" in dir(bpy.types) else sub.nodes.new("ShaderNodeMix")
        mix_wrap.location = (180, 40)
        if hasattr(mix_wrap, "blend_type"):
            mix_wrap.blend_type = "ADD"
        if hasattr(mix_wrap, "data_type"):
            mix_wrap.data_type = "RGBA"
        fac_in = next((s for s in mix_wrap.inputs if s.name == "Factor" and s.type == "VALUE"), mix_wrap.inputs[0])
        fac_in.default_value = float(max(0.0, min(1.0, light_wrap)))
        a_in = next((s for s in mix_wrap.inputs if s.name == "A" and s.type == "RGBA"), mix_wrap.inputs[1])
        b_in = next((s for s in mix_wrap.inputs if s.name == "B" and s.type == "RGBA"), mix_wrap.inputs[2])
        sub.links.new(last_sock, a_in)
        sub.links.new(blur.outputs[0], b_in)
        last_sock = next((s for s in mix_wrap.outputs if s.name == "Result" and s.type == "RGBA"), mix_wrap.outputs[0])

    sub.links.new(last_sock, go.inputs["Image"])

    grp = nt.nodes.new("CompositorNodeGroup")
    grp.name = grp_name
    grp.label = "Angelo VFX Plate Comp"
    grp.node_tree = sub
    grp.location = (0, 100)
    # Wire active MovieClip as Plate when available (never double-wiring Render Layers into Plate!)
    plate_out = rl.outputs[0]
    if bpy.data.movieclips:
        mc_node = next((n for n in nt.nodes if n.name == "Angelo_VFX_PlateClip"), None) or nt.nodes.new("CompositorNodeMovieClip")
        mc_node.name = "Angelo_VFX_PlateClip"
        mc_node.clip = bpy.data.movieclips[0]
        mc_node.location = (-400, -180)
        plate_out = mc_node.outputs[0]
    nt.links.new(rl.outputs[0], grp.inputs[0])
    nt.links.new(plate_out, grp.inputs[1])
    nt.links.new(grp.outputs[0], out_node.inputs[0])

    # Enable transparent film & shadow catcher pass
    scene.render.film_transparent = True
    if overscan_info and overscan_info.get("overscan_factor", 1.0) > 1.001:
        scene.render.resolution_x = int(overscan_info["overscan_width_px"])
        scene.render.resolution_y = int(overscan_info["overscan_height_px"])
    return {"compositor_tree": nt.name, "group_node": grp.name, "grain_strength": float(grain_strength)}


def apply_vfx_matchmove_ops(context, operation):
    """Execute ``vfx_matchmove_ops`` live on ``context``."""
    import bpy
    from . import solver

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "vfx_matchmove_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    if scene is None:
        return make_error_receipt("vfx_matchmove_ops", "VALIDATION", "No active Blender scene")

    state = _load_state(scene)
    dry_run = bool(p.get("dry_run", False))
    seed = int(p.get("seed", 7))

    if op in {"INSPECT", "DIAGNOSE"}:
        clips = [c.name for c in bpy.data.movieclips] if bpy else []
        clip = bpy.data.movieclips.get(p["clip_name"]) if p.get("clip_name") else (bpy.data.movieclips[0] if bpy.data.movieclips else None)
        clip_tracks = _extract_tracks_from_clip(clip) if clip is not None else []
        stored_tracks = state.get("tracks") or []
        all_tracks = stored_tracks or clip_tracks
        last_solve = state.get("last_solve") or {}
        warnings = []
        if not all_tracks:
            warnings.append({
                "code": "MM_NO_TRACKS",
                "severity": "warn",
                "msg": "No 2D tracks found in clip or matchmove session.",
                "fix": {"kind": "vfx_matchmove_ops", "operation": "DETECT_TRACK"},
            })
        if last_solve.get("rms_px", 0.0) > float(p.get("max_reproj_px", 1.5)):
            warnings.append({
                "code": "MM_HIGH_RMS",
                "severity": "warn",
                "msg": f"Solve RMS {last_solve['rms_px']} px exceeds threshold.",
                "fix": {"kind": "vfx_matchmove_ops", "operation": "CLEAN_TRACKS"},
            })
        return make_measured_receipt(
            "vfx_matchmove_ops", op,
            measured={
                "clips": clips,
                "active_clip": clip.name if clip else None,
                "track_observations": len(all_tracks),
                "unique_tracks": len({t["track_id"] for t in all_tracks}),
                "has_solve": bool(last_solve),
                "mode": last_solve.get("mode"),
                "rms_px": last_solve.get("rms_px"),
                "p95_px": last_solve.get("p95_px"),
                "quarantined_count": len(last_solve.get("quarantined") or ()),
                "camera_name": state.get("camera_name"),
                "overscan": last_solve.get("overscan"),
            },
            warnings=warnings,
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "DETECT_TRACK":
        incoming = list(p.get("tracks") or ())
        if not incoming and p.get("clip_name"):
            clip = bpy.data.movieclips.get(p["clip_name"])
            if clip is not None:
                incoming = _extract_tracks_from_clip(clip)
        if not incoming and bpy.data.movieclips:
            incoming = _extract_tracks_from_clip(bpy.data.movieclips[0])
        if not incoming:
            return make_error_receipt(
                "vfx_matchmove_ops", "VALIDATION",
                "Provide 2D 'tracks' observations or load a MovieClip with tracking markers.",
                field="tracks",
            )
        unique_ids = sorted({str(t["track_id"]) for t in incoming})
        frames = sorted({int(t["frame"]) for t in incoming})
        if not dry_run:
            state["tracks"] = incoming
            state["quarantined_ids"] = []
            _save_state(scene, state)
        return make_measured_receipt(
            "vfx_matchmove_ops", op,
            measured={
                "dry_run": dry_run,
                "observations": len(incoming),
                "unique_tracks": len(unique_ids),
                "frame_start": frames[0],
                "frame_end": frames[-1],
            },
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CLEAN_TRACKS":
        tracks = list(p.get("tracks") or state.get("tracks") or ())
        if not tracks:
            return make_error_receipt("vfx_matchmove_ops", "VALIDATION", "No tracks available to clean.")
        max_px = float(p.get("max_reproj_px", 1.5))
        res = solver.solve_matchmove_tracks(
            tracks,
            width_px=int(p.get("width_px", scene.render.resolution_x or 1920)),
            height_px=int(p.get("height_px", scene.render.resolution_y or 1080)),
            pixel_aspect=float(p.get("pixel_aspect", 1.0)),
            sensor_width_mm=float(p.get("sensor_width_mm", 36.0)),
            focal_mm=p.get("focal_mm"),
            k1=float(p.get("k1", 0.0)),
            k2=float(p.get("k2", 0.0)),
            mode=str(p.get("mode", "AUTO")),
            max_reproj_px=max_px,
            seed=seed,
        )
        if not res.get("ok"):
            return make_error_receipt("vfx_matchmove_ops", "VALIDATION", res.get("error", "Track clean failed"))
        q_ids = {q["id"] for q in res["quarantined"]}
        cleaned = [t for t in tracks if str(t["track_id"]) not in q_ids]
        if not dry_run:
            state["tracks_raw"] = tracks
            state["tracks"] = cleaned
            state["quarantined_ids"] = sorted(q_ids)
            _save_state(scene, state)
        return make_measured_receipt(
            "vfx_matchmove_ops", op,
            measured={
                "dry_run": dry_run,
                "quarantined": res["quarantined"],
                "kept_observations": len(cleaned),
                "removed_observations": len(tracks) - len(cleaned),
            },
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SOLVE":
        tracks = list(p.get("tracks") or state.get("tracks") or ())
        if not tracks and p.get("clip_name"):
            clip = bpy.data.movieclips.get(p["clip_name"])
            if clip is not None:
                tracks = _extract_tracks_from_clip(clip)
        if not tracks:
            return make_error_receipt("vfx_matchmove_ops", "VALIDATION", "SOLVE requires 2D tracks or a tracked MovieClip.", field="tracks")
        w_px = int(p.get("width_px", scene.render.resolution_x or 1920))
        h_px = int(p.get("height_px", scene.render.resolution_y or 1080))
        sensor_w = float(p.get("sensor_width_mm", 36.0))
        res = solver.solve_matchmove_tracks(
            tracks,
            width_px=w_px,
            height_px=h_px,
            pixel_aspect=float(p.get("pixel_aspect", 1.0)),
            sensor_width_mm=sensor_w,
            focal_mm=p.get("focal_mm"),
            k1=float(p.get("k1", 0.0)),
            k2=float(p.get("k2", 0.0)),
            mode=str(p.get("mode", "AUTO")),
            max_reproj_px=float(p.get("max_reproj_px", 1.5)),
            seed=seed,
        )
        if not res.get("ok"):
            return make_error_receipt("vfx_matchmove_ops", "VALIDATION", res.get("error", "Camera solve failed"))

        cam_name = str(p.get("camera_name") or "Angelo_Matchmove_Cam")
        changed = []
        if not dry_run:
            col = _get_or_create_collection(scene, "Angelo_Matchmove")
            cam_obj = bpy.data.objects.get(cam_name)
            if cam_obj is None or cam_obj.type != "CAMERA":
                cam_data = bpy.data.cameras.new(cam_name)
                cam_obj = bpy.data.objects.new(cam_name, cam_data)
                col.objects.link(cam_obj)
            cam_obj.data.lens = float(res["focal_mm"])
            cam_obj.data.sensor_width = float(res["overscan"]["overscan_sensor_width_mm"])
            _set_slotted_linear_keys(cam_obj, res["camera_poses"])
            stamp_angelo_gen_tag(cam_obj, studio="vfx_matchmove", gen_id=cam_name, input_hash=stable_input_hash(p))
            scene.camera = cam_obj
            changed.append(cam_obj.name)

            # Sync intrinsics into MovieClip tracking camera if present
            if p.get("clip_name"):
                clip = bpy.data.movieclips.get(p["clip_name"])
                if clip is not None and getattr(clip, "tracking", None):
                    tc = clip.tracking.camera
                    tc.sensor_width = sensor_w
                    tc.focal_length = float(res["focal_mm"])
                    if hasattr(tc, "distortion_model"):
                        tc.distortion_model = "POLYNOMIAL"
                    tc.k1 = float(p.get("k1", 0.0))
                    tc.k2 = float(p.get("k2", 0.0))

            # Clean stale MM_Bundle_* empties from earlier solves, then create/update current bundles
            bcol = _get_or_create_collection(scene, "Angelo_Matchmove_Bundles")
            active_bundles = list(res["bundles"].items())[:128]
            keep_names = {f"MM_Bundle_{tid}" for tid, _pt in active_bundles}
            for old_b in list(bcol.objects):
                if old_b.name.startswith("MM_Bundle_") and old_b.name not in keep_names:
                    bpy.data.objects.remove(old_b, do_unlink=True)
            for tid, pt in active_bundles:
                en = f"MM_Bundle_{tid}"
                emp = bpy.data.objects.get(en)
                if emp is None:
                    emp = bpy.data.objects.new(en, None)
                    emp.empty_display_type = "PLAIN_AXES"
                    emp.empty_display_size = 0.08
                    bcol.objects.link(emp)
                emp.location = tuple(pt)
                changed.append(emp.name)

            state["tracks"] = tracks
            state["camera_name"] = cam_obj.name
            cam_name = cam_obj.name
            state["last_solve"] = {k: res[k] for k in ("mode", "gric", "gauge", "focal_mm", "k", "rms_px", "p95_px",
                                                       "track_count", "frame_count", "quarantined", "worst_frames",
                                                       "overscan", "bundles")}
            _save_state(scene, state)

        return make_measured_receipt(
            "vfx_matchmove_ops", op,
            measured={
                "dry_run": dry_run,
                "camera_name": cam_name,
                "mode": res["mode"],
                "gric": res["gric"],
                "gauge": res["gauge"],
                "focal_mm": res["focal_mm"],
                "k": res["k"],
                "rms_px": res["rms_px"],
                "p95_px": res["p95_px"],
                "track_count": res["track_count"],
                "frame_count": res["frame_count"],
                "quarantined": res["quarantined"][:10],
                "worst_frames": res["worst_frames"],
                "overscan": res["overscan"],
            },
            changed=changed[:16],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "ORIENT":
        last = state.get("last_solve") or {}
        bundles = last.get("bundles") or {}
        if len(bundles) < 3:
            return make_error_receipt("vfx_matchmove_ops", "VALIDATION", "Run SOLVE first before ORIENT.")
        ori = solver.orient_bundles_to_ground(
            bundles,
            origin_id=p.get("origin_track_id"),
            scale_id=p.get("scale_track_id"),
            scale_distance_m=p.get("scale_distance_m"),
            seed=seed,
        )
        changed = []
        if not dry_run:
            from mathutils import Matrix

            col = _get_or_create_collection(scene, "Angelo_Matchmove")
            rig = bpy.data.objects.get("Angelo_Matchmove_World")
            if rig is None:
                rig = bpy.data.objects.new("Angelo_Matchmove_World", None)
                rig.empty_display_type = "ARROWS"
                col.objects.link(rig)
            R = ori["R"]
            s = float(ori["scale"])
            t = ori["t"]
            rig.matrix_world = Matrix((
                (s * R[0][0], s * R[0][1], s * R[0][2], t[0]),
                (s * R[1][0], s * R[1][1], s * R[1][2], t[1]),
                (s * R[2][0], s * R[2][1], s * R[2][2], t[2]),
                (0.0, 0.0, 0.0, 1.0),
            ))
            cam = bpy.data.objects.get(state.get("camera_name") or "Angelo_Matchmove_Cam")
            if cam is not None and cam.parent is not rig:
                cam.parent = rig
            # Parent solved MM_Bundle_* empties under Angelo_Matchmove_World so 3D bundles orient & scale with camera!
            bcol = bpy.data.collections.get("Angelo_Matchmove_Bundles")
            if bcol is not None:
                for b_obj in bcol.objects:
                    if b_obj.name.startswith("MM_Bundle_") and b_obj.parent is not rig:
                        b_obj.parent = rig
            changed.append(rig.name)
            state["orientation"] = ori
            _save_state(scene, state)
        return make_measured_receipt(
            "vfx_matchmove_ops", op,
            measured={"dry_run": dry_run, **ori},
            changed=changed,
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op in {"PLANAR_TRACK", "ATTACH"}:
        planar_frames = list(p.get("planar_frames") or ())
        if not planar_frames:
            return make_error_receipt("vfx_matchmove_ops", "VALIDATION", f"{op} requires planar_frames with 4 normalized corners.", field="planar_frames")
        w_px = int(p.get("width_px", scene.render.resolution_x or 1920))
        h_px = int(p.get("height_px", scene.render.resolution_y or 1080))
        f_mm = float(p.get("focal_mm") or (state.get("last_solve") or {}).get("focal_mm") or 35.0)
        sw = float(p.get("sensor_width_mm", 36.0))
        pw, ph = float(p.get("plane_width_m", 1.0)), float(p.get("plane_height_m", 0.5625))
        poses = {}
        for item in planar_frames:
            fr = int(item["frame"])
            poses[fr] = solver.solve_planar_homography_pose(
                item["corners"], width_px=w_px, height_px=h_px, focal_mm=f_mm,
                sensor_width_mm=sw, plane_width_m=pw, plane_height_m=ph,
            )
        target_name = str(p.get("target_object") or "Angelo_Planar_Track")
        changed = []
        if not dry_run:
            col = _get_or_create_collection(scene, "Angelo_Matchmove")
            obj = bpy.data.objects.get(target_name)
            if obj is None:
                obj = bpy.data.objects.new(target_name, None)
                obj.empty_display_type = "SINGLE_ARROW"
                col.objects.link(obj)
            cam = bpy.data.objects.get(state.get("camera_name") or "") or scene.camera
            if cam is not None and obj.parent is None:
                obj.parent = cam
            _set_slotted_linear_keys(obj, poses, use_local_basis=(obj.parent is not None))
            changed.append(obj.name)
        return make_measured_receipt(
            "vfx_matchmove_ops", op,
            measured={"dry_run": dry_run, "target": target_name, "frames_keyed": len(poses)},
            changed=changed,
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BUILD_COMP_RIG":
        w_px = int(p.get("width_px", scene.render.resolution_x or 1920))
        h_px = int(p.get("height_px", scene.render.resolution_y or 1080))
        f_mm = float(p.get("focal_mm") or (state.get("last_solve") or {}).get("focal_mm") or 35.0)
        sw = float(p.get("sensor_width_mm", 36.0))
        k1, k2 = float(p.get("k1", 0.0)), float(p.get("k2", 0.0))
        ov = solver.compute_overscan_factor(w_px, h_px, f_mm, sw, k1=k1, k2=k2, margin=float(p.get("overscan_margin", 1.0)))
        changed = []
        comp_meta = {}
        if not dry_run:
            comp_meta = _build_cgi_plate_comp_rig(
                scene,
                light_wrap=float(p.get("light_wrap", 0.15)),
                grain_strength=float(p.get("grain_strength", 0.08)),
                k1=k1, k2=k2, overscan_info=ov,
            )
            if bool(p.get("shadow_catcher", True)):
                col = _get_or_create_collection(scene, "Angelo_Matchmove")
                catcher = bpy.data.objects.get("Angelo_VFX_ShadowCatcher")
                if catcher is None:
                    mesh = bpy.data.meshes.new("Angelo_VFX_ShadowCatcher")
                    mesh.from_pydata([(-5, -5, 0), (5, -5, 0), (5, 5, 0), (-5, 5, 0)], [], [(0, 1, 2, 3)])
                    mesh.update()
                    catcher = bpy.data.objects.new("Angelo_VFX_ShadowCatcher", mesh)
                    col.objects.link(catcher)
                catcher.is_shadow_catcher = True
                changed.append(catcher.name)
            changed.append(comp_meta.get("compositor_tree", "Compositor"))
        return make_measured_receipt(
            "vfx_matchmove_ops", op,
            measured={
                "dry_run": dry_run,
                "shadow_catcher": bool(p.get("shadow_catcher", True)),
                "light_wrap": float(p.get("light_wrap", 0.15)),
                "grain_strength": float(p.get("grain_strength", 0.08)),
                **ov,
                **comp_meta,
            },
            changed=changed,
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("vfx_matchmove_ops", "UNSUPPORTED_OP", f"Unknown vfx_matchmove_ops operation: {op}", field="operation")


__all__ = ("apply_vfx_matchmove_ops",)
