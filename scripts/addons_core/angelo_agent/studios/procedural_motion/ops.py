# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged Blender 5.3 runtime kernels for ``proc_motion_ops`` (Entry #3 Ajian MIT + Entry #13 Traversal)."""

import json

import bpy
from mathutils import Quaternion, Vector
import numpy as np

from ... import motion_clip, motion_plant
from ...motion_steps import drain
from ...procedural_motion import bank as pm_bank
from ...procedural_motion import clip_bridge, compose as pm_compose, gait as pm_gait, sparse_solver, traversal as pm_trav
from ...procedural_motion.rig import JOINT_NAMES
from ...refusal_codes import RefusalError
from .spec import PROC_MOTION_TERRAIN_MODES, PROC_MOTION_TRAVERSAL_SEGMENTS

_STEP_MARKER_PREFIX = "Angelo_CharStep_"
_STEP_MARKERS_PROP = "angelo_proc_step_markers_v1"


def _require_armature(scene, name, label):
    nm = str(name or "")
    obj = scene.objects.get(nm)
    if obj is None:
        other = bpy.data.objects.get(nm)
        if other is not None:
            raise RefusalError(
                f"{label} target armature {nm!r} exists in file but is not linked in active scene {scene.name!r}",
                code="VALIDATION",
            )
        raise RefusalError(f"{label} requires an existing ARMATURE in scene (got {name!r})", code="VALIDATION")
    if obj.type != "ARMATURE" or obj.data is None:
        raise RefusalError(f"{label} requires an ARMATURE target (got {obj.type} {name!r})", code="VALIDATION")
    if obj.library or getattr(obj, "override_library", None):
        raise RefusalError(f"{label} cannot edit linked armature '{obj.name}'", code="UNSUPPORTED")
    return obj


def _normalize_root_motion(raw_root_motion, in_place):
    """Map legacy bool or string root_motion + in_place flag into canonical ``retarget.py`` mode."""
    if bool(in_place):
        return "IN_PLACE"
    if isinstance(raw_root_motion, str):
        rm = raw_root_motion.strip().upper()
        if rm in ("KEEP", "IN_PLACE", "ROOT"):
            return rm
    if raw_root_motion is None:
        return "KEEP"
    return "KEEP" if bool(raw_root_motion) else "IN_PLACE"


def _collect_character_mesh_exclusions(scene, target_arm):
    """Return mesh object names deformed by or parented to ``target_arm`` so terrain BVH never hits the character."""
    excl = set()
    if target_arm is None:
        return excl
    excl.add(target_arm.name)
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        if obj.parent == target_arm:
            excl.add(obj.name)
            continue
        for mod in getattr(obj, "modifiers", ()):
            if mod.type == "ARMATURE" and getattr(mod, "object", None) == target_arm:
                excl.add(obj.name)
                break
    return excl


def _build_scene_terrain_callbacks(context, *, terrain_mode="FLAT", ground_objects=None, exclude_objects=None, target_arm=None):
    """Build multi-hit Blender ``BVHTree`` terrain callbacks for ``TerrainField`` and ``retarget_feet.plant_steps``."""
    from mathutils.bvhtree import BVHTree

    mode = str(terrain_mode or "FLAT").upper()
    if mode == "FLAT":
        return None, None, []

    scene = context.scene
    view_layer = getattr(context, "view_layer", None)
    dg_fn = getattr(context, "evaluated_depsgraph_get", None)
    dg = dg_fn() if callable(dg_fn) else bpy.context.evaluated_depsgraph_get()

    excl = set(exclude_objects or ()) | _collect_character_mesh_exclusions(scene, target_arm)
    explicit = list(ground_objects or ())
    if mode == "OBJECTS":
        objs = [scene.objects.get(nm) for nm in explicit if nm in scene.objects]
    else:
        objs = [scene.objects.get(nm) for nm in explicit if nm in scene.objects] if explicit else list(scene.objects)

    trees = []
    used_names = []
    for obj in objs:
        if obj is None or obj.type != "MESH" or obj.name in excl:
            continue
        try:
            visible = obj.visible_get(view_layer=view_layer) if view_layer is not None else obj.visible_get()
        except Exception:
            visible = not bool(obj.hide_viewport)
        if not visible:
            continue
        if obj.get("angelo_cine_proxy_v1") or obj.name.startswith(("Angelo_LD_Marker_", "UCX_", "UBX_", "UCP_", "USP_")):
            continue
        try:
            eval_obj = obj.evaluated_get(dg)
            if eval_obj.data is None or len(eval_obj.data.polygons) == 0:
                continue
            bvh = BVHTree.FromObject(obj, dg)
            mw = eval_obj.matrix_world.copy()
            inv_mw = mw.inverted()
            det_sign = -1.0 if mw.determinant() < 0.0 else 1.0
            n_mat = inv_mw.to_3x3().transposed()
            trees.append((obj.name, bvh, mw, inv_mw, n_mat, det_sign))
            used_names.append(obj.name)
        except Exception:
            continue

    if not trees:
        return None, None, []

    def _query_xy(x, y, z_hint=None):
        """Return ALL walkable upward-facing hits along vertical ray (passing cleanly through ceilings/backfaces)."""
        z_top = (float(z_hint) + 1.15) if z_hint is not None else 50.0
        ray_len = 3.5 if z_hint is not None else 120.0
        origin_w = Vector((float(x), float(y), z_top))
        end_w = Vector((float(x), float(y), z_top - ray_len))
        hits = []
        for _name, bvh, mw, inv_mw, n_mat, det_sign in trees:
            lo = inv_mw @ origin_w
            le = inv_mw @ end_w
            ldir = le - lo
            llen = float(ldir.length)
            if llen < 1e-7:
                continue
            ldir_u = ldir / llen
            cur_lo = lo
            rem = llen
            # Advance past ceiling undersides / multiple stories (up to 8 hits per mesh)
            for _step in range(8):
                if rem <= 1e-5:
                    break
                hit_co, hit_n, _idx, dist = bvh.ray_cast(cur_lo, ldir_u, rem)
                if hit_co is None:
                    break
                w_co = mw @ hit_co
                w_n = (n_mat @ hit_n) * det_sign
                if w_n.length > 1e-8:
                    w_n.normalize()
                if w_n.z >= 0.35:
                    hits.append((float(w_co.z), (float(w_n.x), float(w_n.y), float(w_n.z))))
                advance = float(dist) + 1e-4
                cur_lo = cur_lo + ldir_u * advance
                rem -= advance
        return hits if hits else None

    def _retarget_surface(point_xyz, _normal_xyz, max_dist):
        hits = _query_xy(point_xyz[0], point_xyz[1], point_xyz[2])
        if not hits:
            return None
        pz = float(point_xyz[2])
        tol = max(0.35, float(max_dist) * 1.5)
        in_range = [h for h in hits if abs(h[0] - pz) <= tol]
        if not in_range:
            return None
        hz, hn = min(in_range, key=lambda h: abs(h[0] - pz))
        return ((float(point_xyz[0]), float(point_xyz[1]), hz), hn)

    return _query_xy, _retarget_surface, used_names


def _resolve_point_or_object(scene, val, label="point"):
    """Resolve either an ``[x, y]`` / ``[x, y, z]`` coordinate list or a Blender scene object name."""
    if isinstance(val, str):
        obj = scene.objects.get(val)
        if obj is None:
            raise RefusalError(f"{label} references missing scene object {val!r}", code="VALIDATION")
        loc = obj.matrix_world.translation
        return [float(loc.x), float(loc.y), float(loc.z)]
    if isinstance(val, (list, tuple)) and len(val) in (2, 3):
        return [float(v) for v in val]
    raise RefusalError(f"{label} must be [x, y], [x, y, z], or a scene object name (got {val!r})", code="VALIDATION")


def _resolve_stair_spec(scene, st, label="stairs"):
    if not isinstance(st, dict):
        return st
    out = dict(st)
    for key in ("start", "end"):
        if out.get(key) is not None:
            out[key] = _resolve_point_or_object(scene, out[key], f"{label}.{key}")
    return out


def _resolve_platform_spec(scene, pl, label="platforms"):
    if not isinstance(pl, dict):
        return pl
    out = dict(pl)
    if out.get("center") is not None:
        out["center"] = _resolve_point_or_object(scene, out["center"], f"{label}.center")
    return out


def _resolve_ramp_spec(scene, rp, label="ramps"):
    if not isinstance(rp, dict):
        return rp
    out = dict(rp)
    for key in ("start", "end"):
        if out.get(key) is not None:
            out[key] = _resolve_point_or_object(scene, out[key], f"{label}.{key}")
    return out


def _resolve_traversal_segments(scene, raw_segments):
    """Resolve scene object/marker names inside traversal segment dicts into numeric Blender coordinates."""
    resolved = []
    for idx, seg in enumerate(raw_segments or ()):
        if not isinstance(seg, dict):
            raise RefusalError(f"segments[{idx}] must be an object", code="VALIDATION")
        s = dict(seg)
        if s.get("waypoints") is not None:
            s["waypoints"] = [_resolve_point_or_object(scene, wp, f"segments[{idx}].waypoints") for wp in s["waypoints"]]
        for key in ("target", "landing", "start", "position", "look_at"):
            if s.get(key) is not None:
                s[key] = _resolve_point_or_object(scene, s[key], f"segments[{idx}].{key}")
        if isinstance(s.get("stairs"), dict):
            s["stairs"] = _resolve_stair_spec(scene, s["stairs"], f"segments[{idx}].stairs")
        elif isinstance(s.get("stairs"), list):
            s["stairs"] = [_resolve_stair_spec(scene, st, f"segments[{idx}].stairs[{j}]") for j, st in enumerate(s["stairs"])]
        if isinstance(s.get("platform"), dict):
            s["platform"] = _resolve_platform_spec(scene, s["platform"], f"segments[{idx}].platform")
        if isinstance(s.get("ramp"), dict):
            s["ramp"] = _resolve_ramp_spec(scene, s["ramp"], f"segments[{idx}].ramp")
        resolved.append(s)
    return resolved


def _sync_step_markers(scene, footsteps, owner_key="default"):
    """Write owned ``Angelo_CharStep_*`` Blender Timeline Markers without deleting other studios' or actors' markers."""
    try:
        registry = json.loads(scene.get(_STEP_MARKERS_PROP, "{}") or "{}")
        if not isinstance(registry, dict):
            registry = {}
    except Exception:
        registry = {}
    old_owned = set(registry.get(owner_key) or ())
    removed = 0
    for mk in list(getattr(scene, "timeline_markers", ())):
        if mk.name in old_owned:
            scene.timeline_markers.remove(mk)
            removed += 1
    safe_owner = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in str(owner_key))[:16] or "Char"
    new_names = []
    for idx, fs in enumerate(footsteps or (), start=1):
        foot_s = str(fs.get("foot", "L")).upper()
        side = "L" if foot_s == "LEFT" else ("R" if foot_s == "RIGHT" else "B")
        kind_s = str(fs.get("kind", "STEP")).upper().title().replace("_", "")
        mk_name = f"{_STEP_MARKER_PREFIX}{safe_owner}_{side}_{kind_s}_{idx:03d}"
        scene.timeline_markers.new(mk_name, frame=int(fs["frame"]))
        new_names.append(mk_name)
    registry[owner_key] = new_names
    scene[_STEP_MARKERS_PROP] = json.dumps(registry)
    return len(new_names), removed


def _create_prop_empties(scene, collection, props_bl, start_frame, fps_src, prefix):
    """Create keyed Empty objects for MIT motion bank prop trajectories (cup, tray, case, seat, knife)."""
    created = []
    scene_fps = float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)
    for pname, pinfo in props_bl.items():
        pos = pinfo["positions"]
        quats = pinfo["quats_wxyz"]
        emp = bpy.data.objects.new(f"{prefix}_{pname}", None)
        emp.empty_display_type = "ARROWS"
        emp.empty_display_size = max(0.06, float(pinfo.get("parameter", 0.0)) * 0.25 or 0.12)
        emp.rotation_mode = "QUATERNION"
        emp["angelo_proc_motion_prop_shape"] = str(pinfo.get("shape", "box"))
        collection.objects.link(emp)
        n = len(pos)
        for i in range(n):
            frame = int(round(start_frame + i * (scene_fps / max(fps_src, 1.0))))
            emp.location = Vector(pos[i].tolist())
            emp.rotation_quaternion = Quaternion(quats[i].tolist())
            emp.keyframe_insert(data_path="location", frame=frame)
            emp.keyframe_insert(data_path="rotation_quaternion", frame=frame)
        created.append(emp.name)
    return created


def _apply_facial_shape_keys(scene, mesh_name, facial_arr, start_frame, fps_src):
    """Drive matching ARKit 52 / GNM Head shape keys from the preserved 7 procedural facial channels."""
    if facial_arr is None or not mesh_name:
        return []
    mesh_obj = scene.objects.get(str(mesh_name)) or bpy.data.objects.get(str(mesh_name))
    if mesh_obj is None or mesh_obj.type != "MESH" or not getattr(mesh_obj.data, "shape_keys", None):
        return []
    kb = mesh_obj.data.shape_keys.key_blocks
    arkit = clip_bridge.facial_channels_to_arkit_dict(facial_arr)
    scene_fps = float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)
    driven = []
    for key_name, series in arkit.items():
        block = kb.get(key_name)
        if block is None:
            continue
        for i, val in enumerate(series):
            frame = int(round(start_frame + i * (scene_fps / max(fps_src, 1.0))))
            block.value = float(val)
            block.keyframe_insert(data_path="value", frame=frame)
        driven.append(key_name)
    return driven


def _push_nla_layer(target_obj, action_name, layer_mode, prev_action=None):
    """Optionally push the retargeted action onto an NLA track (REPLACE or OFFSET preserving prior action)."""
    ad = target_obj.animation_data
    if ad is None or ad.action is None:
        return None
    act = ad.action
    if action_name:
        act.name = str(action_name)
    if layer_mode == "OFFSET":
        track = ad.nla_tracks.new()
        track.name = f"Angelo_ProcMotion_{act.name}"
        f0 = int(round(act.frame_range[0])) if act.frame_range else 1
        strip = track.strips.new(act.name, f0, act)
        strip.blend_type = "COMBINE"
        ad.action = prev_action
        return track.name
    return None


def _retarget_clip_to_scene(
    context,
    clip,
    *,
    target_name="",
    start_frame=1,
    root_motion_mode="KEEP",
    plant_feet=True,
    layer_mode="REPLACE",
    action_name="",
    source_label="ProcMotion",
    surface=None,
    preserve_elevation=False,
    world_space=False,
):
    scene = context.scene
    col = scene.collection
    is_source_only = (layer_mode == "SOURCE_ONLY") or (not target_name)

    # Validate target armature in active scene BEFORE allocating any temporary source objects!
    target_arm = None
    prev_action = None
    if not is_source_only:
        target_arm = _require_armature(scene, target_name, "proc_motion_ops")
        if target_arm.animation_data is not None:
            prev_action = target_arm.animation_data.action

    src_name = f"Angelo_{source_label}_Src"
    # Drain generator cleanly to capture the EXACT newly created Object reference (never bpy.data.objects.get!)
    source_arm = drain(motion_clip.build_source_steps(clip, src_name, col, scene, start_frame=start_frame))
    if source_arm is None:
        raise RefusalError("Failed to construct procedural motion source armature", code="INTERNAL_ERROR")

    if is_source_only:
        return {"source_armature": source_arm.name, "target_armature": None, "retargeted": False}

    src_data = source_arm.data
    src_action = source_arm.animation_data.action if source_arm.animation_data else None
    try:
        retarget_receipt = drain(motion_plant.retarget_planted_steps(
            source_arm,
            target_arm,
            root_motion_mode,
            bool(plant_feet),
            surface=surface,
            preserve_elevation=bool(preserve_elevation),
            world_space=bool(world_space),
        ))
    finally:
        bpy.data.objects.remove(source_arm, do_unlink=True)
        if src_data is not None and src_data.users == 0:
            bpy.data.armatures.remove(src_data)
        if src_action is not None and src_action.users == 0:
            bpy.data.actions.remove(src_action)

    nla_track = _push_nla_layer(target_arm, action_name, layer_mode, prev_action=prev_action)
    out = {
        "source_armature": None,
        "target_armature": target_arm.name,
        "retargeted": True,
        "nla_track": nla_track,
    }
    if isinstance(retarget_receipt, dict):
        out["planted_runs"] = int(retarget_receipt.get("planted", 0))
        out["paired_roles"] = len(retarget_receipt.get("paired", ()))
        if retarget_receipt.get("action") is not None:
            out["action"] = retarget_receipt["action"].name
    return out


def _sample_armature_keys_to_lh_poses(scene, target_arm, key_frames):
    """Sample 3..21 keyed frames on a target armature into LH neutral-rig [K, 207] poses for sparse solve."""
    from ... import skeleton_roles

    roles = skeleton_roles.detect(target_arm)
    role_to_bone = {k.lower(): v for k, v in (roles.get("roles") or {}).items()} if isinstance(roles, dict) else {}
    saved_frame = scene.frame_current
    saved_subframe = scene.frame_subframe
    poses = np.zeros((len(key_frames), 207), dtype=np.float64)
    try:
        for row_i, frame in enumerate(key_frames):
            scene.frame_set(int(frame), subframe=0.0)
            bpy.context.view_layer.update()
            hips_name = role_to_bone.get("hips") or (target_arm.pose.bones[0].name if target_arm.pose.bones else None)
            if hips_name and hips_name in target_arm.pose.bones:
                pb_h = target_arm.pose.bones[hips_name]
                h_bl = target_arm.matrix_world @ pb_h.matrix.to_translation()
                poses[row_i, :3] = [-float(h_bl.x), max(0.2, float(h_bl.z)), -float(h_bl.y)]
            else:
                poses[row_i, :3] = [0.0, 0.91, 0.0]

            for j_idx, j_name in enumerate(JOINT_NAMES):
                bname = role_to_bone.get(j_name.lower())
                if bname and bname in target_arm.pose.bones:
                    pb = target_arm.pose.bones[bname]
                    q_bl = pb.matrix_basis.to_quaternion()  # WXYZ
                    q_xyzw = np.array([q_bl.x, q_bl.z, -q_bl.y, q_bl.w], dtype=np.float64)
                    q_xyzw /= max(float(np.linalg.norm(q_xyzw)), 1e-12)
                    poses[row_i, 3 + 4 * j_idx : 7 + 4 * j_idx] = q_xyzw
                else:
                    poses[row_i, 3 + 4 * j_idx : 7 + 4 * j_idx] = [0.0, 0.0, 0.0, 1.0]
    finally:
        scene.frame_set(saved_frame, subframe=saved_subframe)
    return poses


def apply_proc_motion_ops(context, operation):
    """Staged kernel entrypoint for ``proc_motion_ops``."""
    scene = context.scene
    env_target = operation.get("target") if isinstance(operation, dict) else None
    if isinstance(operation.get("parameters"), dict):
        operation = operation["parameters"]
    op = str(operation.get("operation") or "").upper()
    if op == "INSPECT":
        meta = pm_bank.catalog_metadata()
        return {
            "ok": True,
            "scene_changed": False,
            "undo_steps": 0,
            "operation": op,
            "metadata": meta,
            "event_kinds": sorted(pm_compose.EVENT_PARAMS.keys()),
            "traversal_segment_kinds": list(PROC_MOTION_TRAVERSAL_SEGMENTS),
            "terrain_modes": list(PROC_MOTION_TERRAIN_MODES),
            "pose_connector_solver": "procedural_lite",
        }
    if op == "LIST_BANK":
        res = pm_bank.search_bank(
            query=operation.get("query", ""),
            group=operation.get("group", "ALL"),
            clip_id=operation.get("clip_id"),
            with_props_only=bool(operation.get("with_props_only", False)),
        )
        return {"ok": True, "scene_changed": False, "undo_steps": 0, "operation": op, **res}

    scene_fps = float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)
    start_frame = int(operation.get("start_frame")) if operation.get("start_frame") is not None else int(scene.frame_current or 1)
    fps = float(operation.get("fps", 60.0))
    target_name = str(operation.get("target") or "")
    # Preserve outer operation["target"] when caller passed an armature name there instead of inside parameters
    if not target_name and isinstance(env_target, str) and env_target and not env_target.startswith("scn:") and env_target != scene.name:
        cand_obj = scene.objects.get(env_target)
        if cand_obj is not None and cand_obj.type == "ARMATURE":
            target_name = env_target
    target_arm_obj = scene.objects.get(target_name) if target_name else None
    in_place_flag = bool(operation.get("in_place", False))
    root_motion_mode = _normalize_root_motion(operation.get("root_motion"), in_place_flag)
    plant_feet = bool(operation.get("plant_feet", True))
    layer_mode = str(operation.get("layer_mode") or "REPLACE").upper()
    action_name = str(operation.get("action_name") or "")
    create_props = bool(operation.get("create_props", False))
    apply_facial = bool(operation.get("apply_facial", False))
    facial_mesh = str(operation.get("facial_mesh") or "")
    emit_footsteps = bool(operation.get("emit_footsteps", False))
    dry_run = bool(operation.get("dry_run", False))

    props_lh = {}
    facial_arr = None
    contacts = None
    footsteps_out = None
    traversal_critic = None
    traversal_segments = None
    terrain_meshes_used = []
    retarget_surface = None
    preserve_elevation = False
    world_space = False
    settle_clip = True

    try:
        # Resolve top-level parametric terrain specs if present
        top_stairs = [_resolve_stair_spec(scene, st, f"stairs[{i}]") for i, st in enumerate(operation.get("stairs") or ())]
        top_platforms = [_resolve_platform_spec(scene, pl, f"platforms[{i}]") for i, pl in enumerate(operation.get("platforms") or ())]
        top_ramps = [_resolve_ramp_spec(scene, rp, f"ramps[{i}]") for i, rp in enumerate(operation.get("ramps") or ())]

        if op == "COMPOSE_TRAVERSAL":
            raw_segs = operation.get("segments")
            if not raw_segs:
                raise RefusalError("COMPOSE_TRAVERSAL requires non-empty 'segments'", code="VALIDATION")
            t_mode = str(operation.get("terrain_mode") or ("OBJECTS" if operation.get("ground_objects") else "AUTO_SCENE")).upper()
            q_xy, retarget_surface, terrain_meshes_used = _build_scene_terrain_callbacks(
                context,
                terrain_mode=t_mode,
                ground_objects=operation.get("ground_objects"),
                exclude_objects=operation.get("exclude_objects"),
                target_arm=target_arm_obj,
            )
            segs = _resolve_traversal_segments(scene, raw_segs)
            start_pos = operation.get("start_position")
            if start_pos is None and target_arm_obj is not None:
                loc = target_arm_obj.matrix_world.translation
                first_s = segs[0]
                if not first_s.get("waypoints") and not first_s.get("start") and not first_s.get("stairs"):
                    start_pos = [float(loc.x), float(loc.y), float(loc.z)]
            res = pm_trav.compose_traversal(
                segs,
                stairs=top_stairs,
                platforms=top_platforms,
                ramps=top_ramps,
                base_z=float(operation.get("base_z", 0.0)),
                surface_fn=q_xy,
                fps=fps,
                scene_fps=scene_fps,
                seed=int(operation.get("seed", 42)),
                player_profile=str(operation.get("player_profile") or "THIRD_PERSON"),
                start_position=start_pos,
                start_heading_deg=operation.get("start_heading_deg"),
                start_frame=start_frame,
            )
            poses, contacts, facial_arr = res["poses"], res["contacts"], res["facial"]
            fps_out, label = res["fps"], str(operation.get("label") or "traversal")
            footsteps_out = res["footsteps"]
            traversal_critic = res["critic"]
            traversal_segments = res["segments"]
            preserve_elevation = True
            world_space = True
            settle_clip = False

        elif op == "GENERATE_GAIT":
            waypoints = operation.get("waypoints")
            curve_pts = operation.get("curve_points")
            t_mode = str(operation.get("terrain_mode") or ("OBJECTS" if operation.get("ground_objects") else "FLAT")).upper()
            use_trav = bool(
                waypoints
                or operation.get("arrival_seconds") is not None
                or t_mode != "FLAT"
                or top_stairs
                or top_platforms
                or top_ramps
            )
            if use_trav:
                if not waypoints and curve_pts:
                    waypoints = [_resolve_point_or_object(scene, pt, "curve_points") for pt in curve_pts]
                elif not waypoints:
                    dur_w = float(operation.get("seconds") or 4.0)
                    spd_w = float(operation.get("speed") or (3.1 if str(operation.get("gait", "walk")).lower() == "run" else 1.25))
                    dist_w = max(0.8, dur_w * spd_w)
                    p0 = [float(v) for v in target_arm_obj.matrix_world.translation] if target_arm_obj is not None else [0.0, 0.0, float(operation.get("base_z", 0.0))]
                    waypoints = [p0, [p0[0], p0[1] - dist_w, p0[2]]]
                else:
                    waypoints = [_resolve_point_or_object(scene, wp, "waypoints") for wp in waypoints]
                q_xy, retarget_surface, terrain_meshes_used = _build_scene_terrain_callbacks(
                    context,
                    terrain_mode=t_mode,
                    ground_objects=operation.get("ground_objects"),
                    exclude_objects=operation.get("exclude_objects"),
                    target_arm=target_arm_obj,
                )
                res = pm_trav.generate_arrival_gait(
                    waypoints,
                    arrival_seconds=operation.get("arrival_seconds", operation.get("seconds")),
                    gait=operation.get("gait", "auto"),
                    speed=operation.get("speed"),
                    stop_at_end=bool(operation.get("stop_at_end", True)),
                    stairs=top_stairs,
                    platforms=top_platforms,
                    ramps=top_ramps,
                    base_z=float(operation.get("base_z", 0.0)),
                    surface_fn=q_xy,
                    fps=fps,
                    scene_fps=scene_fps,
                    seed=int(operation.get("seed", 42)),
                    start_frame=start_frame,
                )
                poses, contacts, facial_arr = res["poses"], res["contacts"], res["facial"]
                fps_out, label = res["fps"], f"arrive_{operation.get('gait', 'auto')}"
                footsteps_out = res["footsteps"]
                traversal_critic = res["critic"]
                traversal_segments = res["segments"]
                preserve_elevation = True
                world_space = True
                settle_clip = False
            else:
                gait_arg = str(operation.get("gait") or "walk").lower()
                if gait_arg == "auto":
                    gait_arg = "walk"
                res = pm_gait.generate_gait(
                    gait_arg,
                    speed=operation.get("speed"),
                    seconds=operation.get("seconds"),
                    fps=fps,
                    seed=abs(int(operation.get("seed", 342))),
                    in_place=(root_motion_mode == "IN_PLACE"),
                    loop=bool(operation.get("loop", False)),
                    curve_points=curve_pts,
                )
                poses, contacts, facial_arr = res["poses"], res["contacts"], res["facial"]
                fps_out, label = res["fps"], res["controller"]

        elif op == "COMPOSE_GESTURE":
            spec = {
                "label": str(operation.get("label") or "gesture"),
                "seconds": float(operation.get("seconds", 3.5)),
                "events": list(operation.get("events") or []),
            }
            res = pm_compose.compose_gesture(
                spec,
                fps=fps,
                auto_blink=bool(operation.get("auto_blink", True)),
                in_place=(root_motion_mode == "IN_PLACE"),
                curve_points=operation.get("curve_points"),
            )
            poses, contacts, facial_arr = res["poses"], res["contacts"], res["facial"]
            fps_out, label = res["fps"], f"compose_{res['label']}"

        elif op == "APPLY_BANK_CLIP":
            cid = operation.get("clip_id")
            if not cid:
                raise RefusalError("APPLY_BANK_CLIP requires 'clip_id'", code="VALIDATION")
            res = pm_bank.decode_bank_clip(cid)
            poses = res["poses"]
            if root_motion_mode == "IN_PLACE" or operation.get("loop") or operation.get("curve_points"):
                poses = pm_gait.apply_path_modifiers(
                    poses,
                    in_place=(root_motion_mode == "IN_PLACE"),
                    loop=bool(operation.get("loop", False)),
                    curve_points=operation.get("curve_points"),
                )
            props_lh = res.get("props") or {}
            fps_out, label = res["fps"], f"bank_{res['key']}"

        elif op == "SOLVE_SPARSE_POSES":
            target_arm = _require_armature(scene, target_name, "SOLVE_SPARSE_POSES")
            kf = sorted(set(int(f) for f in (operation.get("key_frames") or [])))
            if not 3 <= len(kf) <= 21:
                raise RefusalError("SOLVE_SPARSE_POSES requires 3..21 distinct key_frames", code="VALIDATION")
            dur = float(operation.get("seconds") or max(0.1, (kf[-1] - kf[0]) / max(scene_fps, 1.0)))
            norm_t = [(f - kf[0]) / float(kf[-1] - kf[0]) for f in kf]
            key_poses = _sample_armature_keys_to_lh_poses(scene, target_arm, kf)
            res = sparse_solver.solve_sparse_poses(
                key_poses,
                norm_t,
                dur,
                fps=fps,
                strength=float(operation.get("strength", 1.0)),
                use_network=bool(operation.get("use_network", True)),
            )
            poses, contacts = res["poses"], res["contacts"]
            fps_out, label = res["fps"], "sparse_solve"
            start_frame = kf[0]
        else:
            raise RefusalError(f"Unsupported proc_motion_ops operation {op!r}", code="VALIDATION")

        # Honor IN_PLACE for source-only traversal clips too so source_only and retargeted match identically
        if world_space and root_motion_mode == "IN_PLACE" and len(poses) > 0:
            poses = poses.copy()
            poses[:, 0] = poses[0, 0]
            poses[:, 2] = poses[0, 2]

        # Validate clip construction BEFORE dry_run returns so dry_run and live commit enforce identical Clip limits!
        clip = clip_bridge.poses_to_motion_clip(
            poses, fps=fps_out, contacts=contacts, source=f"angelo_proc:{label}", settle=settle_clip,
        )
    except (ValueError, KeyError, motion_clip.ClipError) as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc

    # Universal pure read-only dry_run boundary (zero Blender ID allocations across ALL mutating ops!)
    if dry_run:
        preview = {
            "ok": True,
            "scene_changed": False,
            "undo_steps": 0,
            "operation": op,
            "dry_run": True,
            "label": label,
            "frames": int(clip.frames),
            "fps": float(clip.fps),
            "duration_s": round((clip.frames - 1) / max(clip.fps, 1.0), 4),
            "root_motion": root_motion_mode,
            "feasible": bool(traversal_critic["passed"]) if traversal_critic is not None else True,
            "verification_stage": "PLANNED",
        }
        if footsteps_out is not None:
            preview["footsteps"] = footsteps_out
            preview["footstep_count"] = len(footsteps_out)
        if traversal_segments is not None:
            preview["segments"] = traversal_segments
        if terrain_meshes_used:
            preview["terrain_meshes"] = terrain_meshes_used
        if traversal_critic is not None:
            preview["critic"] = traversal_critic
        return preview

    ret = _retarget_clip_to_scene(
        context,
        clip,
        target_name=target_name,
        start_frame=start_frame,
        root_motion_mode=root_motion_mode,
        plant_feet=plant_feet,
        layer_mode=layer_mode,
        action_name=action_name or label,
        source_label=label,
        surface=retarget_surface,
        preserve_elevation=preserve_elevation,
        world_space=world_space,
    )
    created_props = []
    if create_props and props_lh:
        props_bl = clip_bridge.convert_props_to_blender(props_lh)
        created_props = _create_prop_empties(scene, scene.collection, props_bl, start_frame, fps_out, label)
    driven_facial = []
    if apply_facial and facial_arr is not None and facial_mesh:
        driven_facial = _apply_facial_shape_keys(scene, facial_mesh, facial_arr, start_frame, fps_out)
    owner_key = target_name or ret.get("source_armature") or label
    markers_added, markers_removed = (
        _sync_step_markers(scene, footsteps_out, owner_key=owner_key)
        if (emit_footsteps and footsteps_out)
        else (0, 0)
    )

    out = {
        "ok": True,
        "scene_changed": True,
        "undo_steps": 1,
        "operation": op,
        "label": label,
        "frames": int(clip.frames),
        "fps": float(clip.fps),
        "duration_s": round((clip.frames - 1) / max(clip.fps, 1.0), 4),
        "root_motion": root_motion_mode,
        "world_space": world_space,
        "contact_frames_left": int(clip.contacts[:, 0].sum()) if clip.contacts is not None else 0,
        "contact_frames_right": int(clip.contacts[:, 1].sum()) if clip.contacts is not None else 0,
        "created_props": created_props,
        "driven_facial_keys": driven_facial,
        "feasible": bool(traversal_critic["passed"]) if traversal_critic is not None else True,
        **ret,
    }
    if footsteps_out is not None:
        out["footsteps"] = footsteps_out
        out["footstep_count"] = len(footsteps_out)
        out["footstep_markers_added"] = markers_added
        out["footstep_markers_removed"] = markers_removed
    if traversal_segments is not None:
        out["segments"] = traversal_segments
    if terrain_meshes_used:
        out["terrain_meshes"] = terrain_meshes_used
    if traversal_critic is not None:
        out["critic"] = traversal_critic
    return out
