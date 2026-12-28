# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``crowd_studio_ops`` with stage-dirty selective recomputation."""

from __future__ import annotations

import hashlib
import json
import math
import time
import numpy as np

from ...refusal_codes import RefusalError
from ...v330_live_gn_registry import verify_tree_manifest
from .._shared.fingerprint import stable_input_hash, stamp_angelo_gen_tag
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .bank import (
    _crowd_mod_bank_collection,
    ensure_pose_bank,
    is_bank_used_by_other_crowd,
    remove_bank_collection,
)
from .export import export_crowd_package, extract_curve_lanes, realize_crowd_agents
from .formations import bake_march_surface_trajectory, solve_formation_layout
from .host import (
    build_agent_attributes,
    build_owned_path_curve,
    build_trajectory_object,
    pick_agent_at_location,
    populate_host_mesh,
    read_crowd_spec,
    read_host_ids,
    read_overrides,
    update_look_attributes_only,
    write_crowd_spec,
    write_overrides,
)
from .navsim import run_rvo2_navmesh_simulation
from .nodes import ensure_crowd_modifier, set_crowd_modifier_inputs
from .spec import (
    ATTR_SCALE,
    CREATE_DEFAULTS,
    CROWD_BANK_META_PROP,
    CROWD_MAX_POSE_VERTS_PROP,
    CROWD_MODIFIER_NAME,
    CROWD_STUDIO_SCHEMA,
    DEFAULT_ACCENT_FOR_FORMATION,
    DEFAULT_CLIP_FOR_FORMATION,
    MAX_CROWD_AGENTS,
    MAX_RVO_AGENTS,
    MOTION_PATH,
    MOTION_STATIC,
    MOTION_TRAJECTORY,
    STAGE_BY_PARAM,
    clean_crowd_name,
)

_ALLOWED_KEYS = frozenset(CROWD_STUDIO_SCHEMA["properties"].keys())
_ROAD_NET_PROP = "angelo_road_network_v1"
_CLEARABLE_REF_KEYS = frozenset({"actors", "surface", "weight_group", "path", "focus", "obstacles", "cull_camera"})
_GRID_FORMATIONS = frozenset({"AUDIENCE", "STADIUM", "MARCH"})


def _resolve_obj(context, scene, ref):
    if not ref or not str(ref).strip():
        return None
    import bpy

    r = str(ref).strip()
    objs = getattr(context, "objects", None) or {}
    aliases = getattr(context, "aliases", None) or {}
    ak = r[1:] if r.startswith("$") else None
    return (
        objs.get(r)
        or aliases.get(r)
        or (aliases.get(ak) if ak else None)
        or (scene.objects.get(r) if scene is not None else None)
        or bpy.data.objects.get(r)
    )


def _find_crowd_obj(context, scene, name_ref, *, mutating=False):
    """Resolve target crowd object. Mutating ops never guess when multiple crowds exist and active isn't one."""
    import bpy

    if name_ref:
        o = _resolve_obj(context, scene, name_ref)
        if o is not None and read_crowd_spec(o) is not None:
            return o
        return None
    act = getattr(bpy.context, "active_object", None)
    if act is not None and read_crowd_spec(act) is not None:
        return act
    crowds = [o for o in (scene.objects if scene is not None else ()) if read_crowd_spec(o) is not None]
    if len(crowds) == 1:
        return crowds[0]
    if mutating and len(crowds) > 1:
        names = ", ".join(o.name for o in crowds[:8])
        raise RefusalError(
            f"Multiple crowds exist ({names}); specify 'crowd' explicitly for this operation.",
            code="VALIDATION",
        )
    return crowds[0] if crowds else None


def _scene_fps(scene):
    r = getattr(scene, "render", None)
    return float(getattr(r, "fps", 24) or 24) / float(getattr(r, "fps_base", 1.0) or 1.0)


def _shutter_bias(scene):
    r = getattr(scene, "render", None)
    pos = str(getattr(r, "motion_blur_position", "CENTER") or "CENTER").upper()
    shutter = max(0.0, min(1.0, float(getattr(r, "motion_blur_shutter", 0.5) or 0.5)))
    if pos == "START":
        return -0.5 * shutter
    if pos == "END":
        return 0.5 * shutter
    return 0.0


def _mod_input_value(mod, sock_name):
    tree = getattr(mod, "node_group", None)
    if tree is None:
        return None
    for it in tree.interface.items_tree:
        if getattr(it, "item_type", "SOCKET") == "SOCKET" and getattr(it, "in_out", "") == "INPUT" and it.name == sock_name:
            ent = getattr(getattr(mod, "properties", None), "inputs", None)
            if ent is not None and hasattr(ent, it.identifier):
                return getattr(ent, it.identifier).value
            try:
                return mod.get(it.identifier)
            except Exception:
                return None
    return None


def _is_internal_obj_shared(target_obj, *, exclude_crowd_obj=None):
    """Return True if another crowd object references ``target_obj`` (protects Shift+D duplicates)."""
    import bpy

    if target_obj is None:
        return False
    tname = target_obj.name
    for obj in bpy.data.objects:
        if obj == exclude_crowd_obj:
            continue
        sp = read_crowd_spec(obj)
        if not sp:
            continue
        if sp.get("traj_object") == tname or sp.get("owned_path_object") == tname:
            return True
        mod = obj.modifiers.get(CROWD_MODIFIER_NAME)
        if mod is not None:
            if _mod_input_value(mod, "Trajectory") == target_obj or _mod_input_value(mod, "Path") == target_obj:
                return True
    return False


def _remove_internal_obj_if_owned(obj, expected_tag, *, exclude_crowd_obj=None):
    """Delete an Angelo-owned internal helper object strictly if stamped and unused by other crowds."""
    import bpy

    if obj is None or obj.name not in bpy.data.objects:
        return False
    if obj.get("angelo_crowd_internal") != expected_tag:
        return False
    if _is_internal_obj_shared(obj, exclude_crowd_obj=exclude_crowd_obj):
        return False
    data = obj.data
    dtype = obj.type
    bpy.data.objects.remove(obj, do_unlink=True)
    if data is not None and data.users == 0:
        if dtype == "MESH" and data.name in bpy.data.meshes:
            bpy.data.meshes.remove(data)
        elif dtype == "CURVE" and data.name in bpy.data.curves:
            bpy.data.curves.remove(data)
    return True


def _extract_surface_triangles(surface_obj, depsgraph, *, target_matrix_inv=None, weight_group="", max_slope_deg=28.0):
    """Extract evaluated triangles in ``target_matrix_inv`` space (or world space) with area * weight probabilities."""
    import bmesh

    eval_o = surface_obj.evaluated_get(depsgraph) if depsgraph is not None else surface_obj
    me = eval_o.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        xform = (target_matrix_inv @ eval_o.matrix_world) if target_matrix_inv is not None else eval_o.matrix_world
        bmesh.ops.transform(bm, matrix=xform, verts=bm.verts)
        if xform.determinant() < 0.0:
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        bm.normal_update()

        vg_idx = -1
        if weight_group and hasattr(surface_obj, "vertex_groups"):
            vg = surface_obj.vertex_groups.get(weight_group)
            if vg is None:
                raise RefusalError(f"Weight vertex group '{weight_group}' not found on '{surface_obj.name}'.", code="VALIDATION")
            vg_idx = vg.index
        deform_lay = bm.verts.layers.deform.active if vg_idx >= 0 else None

        max_cos = math.cos(math.radians(float(max_slope_deg)))
        v0_l, v1_l, v2_l, w_l = [], [], [], []
        for f in bm.faces:
            if len(f.verts) != 3 or f.normal.z < max_cos:
                continue
            area = float(f.calc_area())
            if area <= 1e-8:
                continue
            fw = 1.0
            if deform_lay is not None and vg_idx >= 0:
                vals = [float(v[deform_lay].get(vg_idx, 0.0)) for v in f.verts]
                fw = sum(vals) / 3.0
                if fw <= 1e-4:
                    continue
            v0_l.append(tuple(f.verts[0].co))
            v1_l.append(tuple(f.verts[1].co))
            v2_l.append(tuple(f.verts[2].co))
            w_l.append(area * fw)
        bm.free()
    finally:
        eval_o.to_mesh_clear()

    if not v0_l:
        return (
            np.zeros((0, 3), dtype=np.float32),
            np.zeros((0, 3), dtype=np.float32),
            np.zeros((0, 3), dtype=np.float32),
            np.zeros(0, dtype=np.float64),
        )
    return (
        np.asarray(v0_l, dtype=np.float32),
        np.asarray(v1_l, dtype=np.float32),
        np.asarray(v2_l, dtype=np.float32),
        np.asarray(w_l, dtype=np.float64),
    )


def _make_surface_raycaster(surface_obj, depsgraph, *, host_matrix=None):
    """Build a downward local-step-safe BVH raycaster operating in host-local coordinates."""
    import bmesh
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    eval_o = surface_obj.evaluated_get(depsgraph) if depsgraph is not None else surface_obj
    me = eval_o.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bmesh.ops.transform(bm, matrix=eval_o.matrix_world, verts=bm.verts)
        zs = [v.co.z for v in bm.verts]
        z_top = (max(zs) if zs else 0.0) + 5.0
        z_span = max(25.0, (z_top - (min(zs) if zs else 0.0)) + 10.0)
        bvh = BVHTree.FromBMesh(bm)
        bm.free()
    finally:
        eval_o.to_mesh_clear()

    mw = host_matrix
    mw_inv = host_matrix.inverted() if host_matrix is not None else None

    def _raycast(x, y, hint_z=None):
        hz_f = float(hint_z) if hint_z is not None else 0.0
        if mw is not None:
            wp = mw @ Vector((float(x), float(y), hz_f))
            wx, wy, wz = wp.x, wp.y, wp.z
        else:
            wx, wy, wz = float(x), float(y), hz_f
        loc = None
        if hint_z is not None:
            loc, _n, _i, _d = bvh.ray_cast(Vector((wx, wy, wz + 1.5)), Vector((0.0, 0.0, -1.0)), 4.0)
        if loc is None:
            loc, _n, _i, _d = bvh.ray_cast(Vector((wx, wy, z_top)), Vector((0.0, 0.0, -1.0)), z_span)
        if loc is None:
            return None
        if mw_inv is not None:
            return float((mw_inv @ loc).z)
        return float(loc.z)

    return _raycast


def _extract_road_solved(path_obj):
    """Read ``roads_facades`` metadata on ``path_obj`` and run ``solve_road_network`` with saved fillet/spacing."""
    if path_obj is None or not isinstance(path_obj.get(_ROAD_NET_PROP), str):
        return None
    from ..roads_facades.solver import solve_road_network

    raw = json.loads(path_obj[_ROAD_NET_PROP])
    nodes = raw.get("nodes") or []
    edges = raw.get("edges") or []
    if not nodes or not edges:
        return None
    mw = path_obj.matrix_world
    from mathutils import Vector

    wnodes = []
    for n in nodes:
        p = mw @ Vector((float(n["position"][0]), float(n["position"][1]), float(n["position"][2])))
        wn = dict(n)
        wn["position"] = [float(p.x), float(p.y), float(p.z)]
        wnodes.append(wn)
    return solve_road_network(
        wnodes,
        edges,
        fillet_radius_m=float(raw.get("fillet_radius_m", 4.0)),
        spacing_m=float(raw.get("spacing_m", 2.0)),
    )


def _active_clips_for_params(formation, raw_clip, raw_accent):
    fm = str(formation or "AUDIENCE").upper()
    primary = str(raw_clip or DEFAULT_CLIP_FOR_FORMATION.get(fm, "IDLE")).upper()
    accent = str(raw_accent or DEFAULT_ACCENT_FOR_FORMATION.get(fm, primary)).upper()
    clips = [primary]
    if accent and accent not in clips:
        clips.append(accent)
    if fm in ("RVO2_SIM", "FOLLOW_CURVE", "SIDEWALK", "MARCH") and "IDLE" not in clips:
        clips.append("IDLE")
    return primary, accent, clips


def _trajectory_hash(traj_pos):
    arr = np.ascontiguousarray(traj_pos, dtype=np.float32)
    step = max(1, arr.size // 4096)
    return hashlib.sha256(arr.ravel()[::step].tobytes() + str(arr.shape).encode("utf-8")).hexdigest()[:16]


def _resolve_camera(context, scene, params):
    cam_ref = str(params.get("cull_camera") or "").strip()
    if cam_ref:
        c = _resolve_obj(context, scene, cam_ref)
        if c is None or c.type != "CAMERA":
            raise RefusalError(f"Cull camera '{cam_ref}' not found or is not a CAMERA object.", code="VALIDATION")
        return c
    return getattr(scene, "camera", None)


def _max_agent_scale(host_obj, params):
    me = getattr(host_obj, "data", None)
    if me is not None and len(me.vertices) > 0:
        attr = me.attributes.get(ATTR_SCALE)
        if attr is not None:
            buf = np.empty(len(me.vertices), dtype=np.float32)
            attr.data.foreach_get("value", buf)
            if len(buf) > 0:
                return max(1.0, float(buf.max()))
    return 1.0 + float(params.get("scale_jitter", 0.08))


def _apply_view_inputs(scene, host_obj, mod, spec, bank_col, bank_meta, traj_obj, path_obj, focus_obj, cam_obj, fps):
    params = spec["params"]
    n_agents = max(1, len(host_obj.data.vertices))
    t_frames = max(1, int(spec.get("traj_frames", 1)))
    path_end_int = 1 if str(params.get("path_end", "WRAP")).upper() == "STOP" else 0
    max_scale = _max_agent_scale(host_obj, params)
    reach_r = max(0.5, float(bank_meta.get("max_reach_m", 1.8)) * max_scale)

    set_crowd_modifier_inputs(
        mod,
        {
            "Actor Bank": bank_col,
            "Cull Camera": cam_obj,
            "Trajectory": traj_obj,
            "Path": path_obj,
            "Focus": focus_obj,
            "Motion Mode": int(spec.get("motion_mode", MOTION_STATIC)),
            "Start Frame": float(params.get("frame_start", 1)),
            "FPS": float(fps),
            "Frame Step": float(spec.get("frame_step", 1)),
            "Traj Frames": t_frames,
            "Agent Count": n_agents,
            "Bank Stride": max(1, int(bank_meta.get("bank_stride", 1))),
            "Path End Mode": path_end_int,
            "March Axis": tuple(float(c) for c in spec.get("march_axis", (0.0, 1.0, 0.0))),
            "Cull Viewport": bool(params.get("cull", True)),
            "Cull Render": bool(params.get("cull_render", False)),
            "Cull Distance": float(params.get("cull_distance", 0.0)),
            "Cull Frame": True,
            "LOD Near": float(params.get("lod_near", 25.0)),
            "LOD Far": float(params.get("lod_far", 65.0)),
            "Viewport Display": float(params.get("viewport_fraction", 1.0)),
            "Reach Radius": reach_r,
            "Has Focus": focus_obj is not None,
            "Has Camera": cam_obj is not None,
            "Shutter Bias": float(_shutter_bias(scene)),
        },
    )


def _validate_merged_params(params, grid_from_count=False):
    """Enforce merged cross-field bounds and agent count ceilings BEFORE allocating any bank or datablocks."""
    formation = str(params.get("formation") or "AUDIENCE").upper()
    cnt = int(params.get("count", 80))
    rows = int(params.get("rows", 8))
    cols = int(params.get("columns", 10))
    eff_n = cnt if (formation not in _GRID_FORMATIONS or grid_from_count) else (rows * cols)
    if formation == "RVO2_SIM" and eff_n > MAX_RVO_AGENTS:
        raise RefusalError(f"RVO2_SIM count {eff_n} exceeds max {MAX_RVO_AGENTS}.", code="LIMIT_EXCEEDED")
    if eff_n > MAX_CROWD_AGENTS:
        raise RefusalError(f"Crowd agent count {eff_n} exceeds max {MAX_CROWD_AGENTS}.", code="LIMIT_EXCEEDED")
    fs = int(params.get("frame_start", 1))
    fe = int(params.get("frame_end", 120))
    if fe < fs:
        raise RefusalError(f"frame_end ({fe}) must be >= frame_start ({fs}).", code="VALIDATION")
    ln = float(params.get("lod_near", 25.0))
    lf = float(params.get("lod_far", 65.0))
    if lf < ln:
        raise RefusalError(f"lod_far ({lf}) must be >= lod_near ({ln}).", code="VALIDATION")


def _swap_crowds_from_stale_bank(scene, stale_bank, new_bank, new_meta, exclude_crowd_obj=None):
    """Rebind every other crowd still pointing at ``stale_bank`` before deleting ``stale_bank`` (P0-1)."""
    import bpy

    if stale_bank is None:
        return
    fps = _scene_fps(scene)
    for obj in bpy.data.objects:
        if obj == exclude_crowd_obj:
            continue
        sp = read_crowd_spec(obj)
        if not sp:
            continue
        mod = obj.modifiers.get(CROWD_MODIFIER_NAME)
        uses_stale = (_crowd_mod_bank_collection(obj) == stale_bank) or (sp.get("bank_collection") == stale_bank.name)
        if not uses_stale:
            continue
        ids = read_host_ids(obj)
        ovs = read_overrides(obj)
        look_attrs = build_agent_attributes(ids, new_meta, sp.get("params") or {}, overrides=ovs)
        update_look_attributes_only(obj, ids, look_attrs, bank_meta=new_meta)
        sp["bank_collection"] = new_bank.name
        sp["bank_hash"] = new_meta["hash"]
        if mod is not None and mod.type == "NODES" and mod.node_group is not None:
            max_scale = _max_agent_scale(obj, sp.get("params") or {})
            set_crowd_modifier_inputs(
                mod,
                {
                    "Actor Bank": new_bank,
                    "Bank Stride": max(1, int(new_meta.get("bank_stride", 1))),
                    "Reach Radius": max(0.5, float(new_meta.get("max_reach_m", 1.8)) * max_scale),
                    "FPS": float(fps),
                },
            )
        write_crowd_spec(obj, sp)


def _build_or_update_crowd(
    context,
    scene,
    host_obj,
    params,
    *,
    raw_clip,
    raw_accent_clip,
    grid_from_count,
    dirty_stages,
    force_rebake=False,
):
    """Execute only the dirty stages (`BANK`, `LAYOUT`, `SIM`, `LOOK`, `VIEW`) and swap pointers atomically."""
    import bpy

    dg = bpy.context.evaluated_depsgraph_get()
    fps = _scene_fps(scene)
    formation = str(params["formation"]).upper()
    primary_clip, accent_clip, active_clips = _active_clips_for_params(formation, raw_clip, raw_accent_clip)
    params = dict(params)
    params["clip"] = primary_clip
    params["accent_clip"] = accent_clip
    dirty_stages = set(dirty_stages)

    # Preflight 1: validate caps & merged parameter constraints BEFORE building any bank or datablocks!
    _validate_merged_params(params, grid_from_count=grid_from_count)

    # Preflight 2: resolve & validate ALL non-empty object/collection references strictly (never silently ignore typos!)
    surf_ref = str(params.get("surface") or "").strip()
    surface_obj = _resolve_obj(context, scene, surf_ref) if surf_ref else None
    if surf_ref and (surface_obj is None or surface_obj.type != "MESH"):
        raise RefusalError(f"Surface mesh '{surf_ref}' not found or is not a MESH object.", code="VALIDATION")
    if surface_obj is not None:
        params["surface"] = surface_obj.name

    path_ref = str(params.get("path") or "").strip()
    path_ref_obj = _resolve_obj(context, scene, path_ref) if path_ref else None
    if path_ref and path_ref_obj is None:
        raise RefusalError(f"Path/road object '{path_ref}' not found.", code="VALIDATION")
    if path_ref_obj is not None:
        params["path"] = path_ref_obj.name

    focus_ref = str(params.get("focus") or "").strip()
    focus_obj = _resolve_obj(context, scene, focus_ref) if focus_ref else None
    if focus_ref and focus_obj is None:
        raise RefusalError(f"Focus target object '{focus_ref}' not found.", code="VALIDATION")
    if focus_obj is not None:
        params["focus"] = focus_obj.name

    cam_obj = _resolve_camera(context, scene, params)
    if str(params.get("cull_camera") or "").strip() and cam_obj is not None:
        params["cull_camera"] = cam_obj.name

    goal_objs = []
    resolved_goal_names = []
    for g_ref in (params.get("goals") or ()):
        gs = str(g_ref or "").strip()
        if not gs:
            continue
        go = _resolve_obj(context, scene, gs)
        if go is None:
            raise RefusalError(f"Goal object '{gs}' not found.", code="VALIDATION")
        goal_objs.append(go)
        resolved_goal_names.append(go.name)
    params["goals"] = resolved_goal_names

    obs_ref = str(params.get("obstacles") or "").strip()
    obstacle_objs = []
    if obs_ref:
        obs_col = bpy.data.collections.get(obs_ref)
        if obs_col is not None:
            obstacle_objs = [o for o in obs_col.all_objects if o.type == "MESH"]
        else:
            single_obs = _resolve_obj(context, scene, obs_ref)
            if single_obs is None:
                raise RefusalError(f"Obstacle collection or object '{obs_ref}' not found.", code="VALIDATION")
            params["obstacles"] = single_obs.name
            if single_obs.type == "MESH":
                obstacle_objs = [single_obs]

    if formation == "RVO2_SIM" and surface_obj is None:
        raise RefusalError("RVO2_SIM requires a terrain mesh in 'surface'.", code="VALIDATION")
    if formation == "FOLLOW_CURVE" and path_ref_obj is not None and path_ref_obj.type != "CURVE":
        raise RefusalError(f"FOLLOW_CURVE path '{path_ref_obj.name}' is not a CURVE object.", code="VALIDATION")

    road_solved = None
    if formation == "SIDEWALK":
        road_solved = _extract_road_solved(path_ref_obj)
        if road_solved is None and not path_ref:
            auto_road = scene.objects.get("Angelo_Road_Network") if scene else None
            road_solved = _extract_road_solved(auto_road)
            if auto_road is not None and road_solved is not None:
                path_ref_obj = auto_road
                params["path"] = auto_road.name
        if road_solved is None:
            raise RefusalError(
                "SIDEWALK formation requires a roads_facades road network ('path': 'Angelo_Road_Network').",
                code="VALIDATION",
            )

    prev_spec = read_crowd_spec(host_obj) or {}
    overrides = read_overrides(host_obj)
    warnings = []

    # Check if existing bank covers active_clips; if formation changed clips, mark BANK + LOOK dirty!
    old_bank = bpy.data.collections.get(str(prev_spec.get("bank_collection") or ""))
    if old_bank is not None and isinstance(old_bank.get(CROWD_BANK_META_PROP), str):
        try:
            old_clips = list(json.loads(old_bank[CROWD_BANK_META_PROP]).get("clips") or ())
            if any(c not in old_clips for c in active_clips):
                dirty_stages.update({"BANK", "LOOK"})
        except (ValueError, TypeError):
            dirty_stages.update({"BANK", "LOOK"})

    # Track newly allocated datablocks so ANY mid-way exception rolls back cleanly with zero leaks!
    newly_created_bank = None
    newly_created_traj = None
    newly_created_path = None
    stale_bank = None

    try:
        # Stage 1: BANK
        if "BANK" in dirty_stages or old_bank is None or force_rebake:
            pre_banks = {c.as_pointer() for c in bpy.data.collections}
            bank_col, bank_meta = ensure_pose_bank(
                scene,
                actors_ref=params.get("actors", ""),
                clips=active_clips,
                actor_forward=params.get("actor_forward", "POS_Y"),
                force_rebake=force_rebake,
            )
            if bank_col.as_pointer() not in pre_banks:
                newly_created_bank = bank_col
            stale_name = bank_meta.pop("_stale_bank_name", None)
            if stale_name:
                stale_bank = bpy.data.collections.get(stale_name)
            warnings.extend(bank_meta.get("warnings") or ())
        else:
            bank_col = old_bank
            bank_meta = json.loads(bank_col[CROWD_BANK_META_PROP])

        # Reuse existing internal trajectory / owned path objects ONLY if NOT shared with another (Shift+D) crowd!
        old_traj_obj = bpy.data.objects.get(str(prev_spec.get("traj_object") or ""))
        old_owned_path = bpy.data.objects.get(str(prev_spec.get("owned_path_object") or ""))
        reuse_traj = old_traj_obj if (
            old_traj_obj is not None
            and old_traj_obj.get("angelo_crowd_internal") == "TRAJECTORY"
            and not _is_internal_obj_shared(old_traj_obj, exclude_crowd_obj=host_obj)
        ) else None
        reuse_path = old_owned_path if (
            old_owned_path is not None
            and old_owned_path.get("angelo_crowd_internal") == "PATH"
            and not _is_internal_obj_shared(old_owned_path, exclude_crowd_obj=host_obj)
        ) else None

        traj_obj = old_traj_obj
        owned_path_obj = old_owned_path
        active_path_obj = old_owned_path or (path_ref_obj if (path_ref_obj and path_ref_obj.type == "CURVE") else None)

        motion_mode = int(prev_spec.get("motion_mode", MOTION_STATIC))
        frame_step = int(prev_spec.get("frame_step", 1))
        traj_frames = int(prev_spec.get("traj_frames", 1))
        traj_hash = str(prev_spec.get("traj_hash", ""))
        march_axis = tuple(prev_spec.get("march_axis", (0.0, 1.0, 0.0)))
        rvo_info = dict(prev_spec.get("rvo_info") or {})

        # Stage 2 & 3: LAYOUT / SIM
        need_layout = "LAYOUT" in dirty_stages or len(host_obj.data.vertices) == 0
        need_sim = ("SIM" in dirty_stages) and (formation == "RVO2_SIM" or (formation == "MARCH" and surface_obj is not None))
        if "SIM" in dirty_stages and formation in ("FOLLOW_CURVE", "SIDEWALK", "MARCH"):
            need_layout = True

        host_mw = host_obj.matrix_world.copy()
        host_mw_inv = host_mw.inverted()
        host_mw_inv_np = np.array(host_mw_inv, dtype=np.float64)
        host_yaw = float(host_mw.to_euler("XYZ").z)

        if need_layout or need_sim:
            if formation == "RVO2_SIM":
                sim = run_rvo2_navmesh_simulation(
                    surface_obj,
                    params,
                    scene=scene,
                    depsgraph=dg,
                    goal_objs=goal_objs,
                    obstacle_objs=obstacle_objs,
                )
                warnings.extend(sim["warnings"])
                # Transform world-space simulation trajectory into host-local space (P1-17)
                t_pos_w = sim["traj_pos"].astype(np.float64)
                t_pos_loc = (t_pos_w @ host_mw_inv_np[:3, :3].T + host_mw_inv_np[:3, 3]).astype(np.float32)
                t_yaw_loc = (sim["traj_yaw"] - host_yaw).astype(np.float32)

                n_ag = len(sim["ids"])
                layout = {
                    "ids": sim["ids"],
                    "positions": t_pos_loc[0],
                    "yaws": t_yaw_loc[0],
                    "lane": np.zeros(n_ag, dtype=np.int32),
                    "lane_cyclic": np.ones(n_ag, dtype=bool),
                    "u0": np.zeros(n_ag, dtype=np.float32),
                    "lateral": np.zeros(n_ag, dtype=np.float32),
                    "pace": np.full(n_ag, float(params.get("speed", 1.35)), dtype=np.float32),
                    "face": np.zeros(n_ag, dtype=np.float32),
                    "motion_mode": MOTION_TRAJECTORY,
                    "owned_lanes": None,
                    "march_axis": (0.0, 1.0, 0.0),
                }
                traj_obj = build_trajectory_object(
                    f"_{host_obj.name}_Traj",
                    t_pos_loc, t_yaw_loc, sim["traj_dist"], sim["traj_rest"],
                    existing_obj=reuse_traj,
                )
                if traj_obj != reuse_traj:
                    newly_created_traj = traj_obj
                motion_mode = MOTION_TRAJECTORY
                frame_step = int(sim["frame_step"])
                traj_frames = int(t_pos_loc.shape[0])
                traj_hash = _trajectory_hash(t_pos_loc)
                rvo_info = {
                    "backend": sim["backend"],
                    "walkable_faces": sim["walkable_faces"],
                    "obstacle_circles": sim["obstacle_circles"],
                    "min_separation_m": sim["min_separation_m"],
                    "sim_fps": sim["fps"],
                }
            else:
                surface_tris = None
                ray_fn = None
                if surface_obj is not None and surface_obj.type == "MESH":
                    if formation in ("SURFACE", "WEIGHT_PAINT", "GROUPS"):
                        wg = params.get("weight_group", "") if formation == "WEIGHT_PAINT" else ""
                        surface_tris = _extract_surface_triangles(
                            surface_obj, dg, target_matrix_inv=host_mw_inv,
                            weight_group=wg, max_slope_deg=params.get("max_slope_deg", 28.0),
                        )
                        if len(surface_tris[0]) == 0:
                            raise RefusalError(
                                f"{formation} refused: surface '{surface_obj.name}' has zero eligible faces "
                                f"(slope <= {params.get('max_slope_deg', 28.0)}°, weight_group={wg!r}).",
                                code="VALIDATION",
                            )
                    ray_fn = _make_surface_raycaster(surface_obj, dg, host_matrix=host_mw)

                # Extract curve lanes in world space for owned curves (SIDEWALK/UTURN/projected), or host-local for live user curves
                curve_lanes = extract_curve_lanes(path_ref_obj) if (formation == "FOLLOW_CURVE" and path_ref_obj is not None) else None
                world_ray_fn = _make_surface_raycaster(surface_obj, dg, host_matrix=None) if (surface_obj is not None and formation == "FOLLOW_CURVE") else ray_fn

                layout_params = dict(params)
                if grid_from_count:
                    layout_params["_grid_from_count"] = True
                try:
                    layout = solve_formation_layout(
                        layout_params,
                        surface_tris=surface_tris,
                        surface_raycast_fn=(world_ray_fn if formation == "FOLLOW_CURVE" else ray_fn),
                        curve_lanes=curve_lanes,
                        road_solved=road_solved,
                        focus_pos=focus_obj.matrix_world.translation if focus_obj else None,
                    )
                except ValueError as exc:
                    raise RefusalError(str(exc), code="VALIDATION") from exc
                warnings.extend(layout.get("warnings") or ())
                motion_mode = int(layout["motion_mode"])
                march_axis = tuple(layout.get("march_axis", (0.0, 1.0, 0.0)))

                if layout.get("owned_lanes"):
                    owned_path_obj = build_owned_path_curve(
                        f"_{host_obj.name}_Path", layout["owned_lanes"], existing_obj=reuse_path,
                    )
                    if owned_path_obj != reuse_path:
                        newly_created_path = owned_path_obj
                    active_path_obj = owned_path_obj
                elif motion_mode == MOTION_PATH and path_ref_obj is not None and path_ref_obj.type == "CURVE":
                    active_path_obj = path_ref_obj
                    if reuse_path is not None:
                        _remove_internal_obj_if_owned(reuse_path, "PATH", exclude_crowd_obj=host_obj)
                    owned_path_obj = None
                else:
                    active_path_obj = None
                    if reuse_path is not None:
                        _remove_internal_obj_if_owned(reuse_path, "PATH", exclude_crowd_obj=host_obj)
                    owned_path_obj = None

                if formation == "MARCH" and surface_obj is not None and ray_fn is not None:
                    t_pos, t_yaw, t_dist, t_rest, m_step = bake_march_surface_trajectory(
                        layout["positions"], layout["yaws"], layout["pace"],
                        surface_raycast_fn=ray_fn,
                        frame_start=params.get("frame_start", 1),
                        frame_end=params.get("frame_end", 120),
                        fps=fps,
                        march_axis=march_axis,
                    )
                    traj_obj = build_trajectory_object(
                        f"_{host_obj.name}_Traj", t_pos, t_yaw, t_dist, t_rest, existing_obj=reuse_traj,
                    )
                    if traj_obj != reuse_traj:
                        newly_created_traj = traj_obj
                    motion_mode = MOTION_TRAJECTORY
                    frame_step = int(m_step)
                    traj_frames = int(t_pos.shape[0])
                    traj_hash = _trajectory_hash(t_pos)
                elif reuse_traj is not None and motion_mode != MOTION_TRAJECTORY:
                    _remove_internal_obj_if_owned(reuse_traj, "TRAJECTORY", exclude_crowd_obj=host_obj)
                    traj_obj = None
                    traj_frames = 1
                    frame_step = 1
                    traj_hash = ""
                elif motion_mode != MOTION_TRAJECTORY:
                    traj_obj = None
                    traj_frames = 1
                    frame_step = 1
                    traj_hash = ""

            look_attrs = build_agent_attributes(layout["ids"], bank_meta, params, overrides=overrides)
            populate_host_mesh(host_obj, layout, look_attrs, bank_meta)
        elif "LOOK" in dirty_stages or "BANK" in dirty_stages:
            ids = read_host_ids(host_obj)
            look_attrs = build_agent_attributes(ids, bank_meta, params, overrides=overrides)
            update_look_attributes_only(host_obj, ids, look_attrs, bank_meta=bank_meta)
        else:
            ids = read_host_ids(host_obj)
            id_set = {str(int(v)) for v in ids}
            look_attrs = {
                "active_overrides": sum(1 for k in overrides if str(k) in id_set),
                "dormant_overrides": sum(1 for k in overrides if str(k) not in id_set),
            }
            host_obj[CROWD_MAX_POSE_VERTS_PROP] = int(bank_meta.get("max_pose_verts", 512))

        # Stage 5: VIEW / Modifier swap
        mod = ensure_crowd_modifier(host_obj)
        spec_record = {
            "version": 1,
            "params": params,
            "raw_clip": raw_clip,
            "raw_accent_clip": raw_accent_clip,
            "grid_from_count": bool(grid_from_count),
            "motion_mode": int(motion_mode),
            "march_axis": list(march_axis),
            "bank_collection": bank_col.name,
            "bank_hash": bank_meta["hash"],
            "traj_object": traj_obj.name if traj_obj is not None else "",
            "traj_frames": int(traj_frames),
            "frame_step": int(frame_step),
            "traj_hash": traj_hash,
            "owned_path_object": owned_path_obj.name if owned_path_obj is not None else "",
            "active_path_object": active_path_obj.name if active_path_obj is not None else "",
            "rvo_info": rvo_info,
            "built_fps": round(float(fps), 4),
        }
        _apply_view_inputs(scene, host_obj, mod, spec_record, bank_col, bank_meta, traj_obj, active_path_obj, focus_obj, cam_obj, fps)
        write_crowd_spec(host_obj, spec_record)
        stamp_angelo_gen_tag(
            host_obj,
            studio="crowd_studio",
            gen_id=host_obj.name,
            input_hash=stable_input_hash({"params": params, "bank": bank_meta["hash"], "traj": traj_hash}),
        )

        # P0-1: Rebind every other crowd pointing at stale_bank BEFORE deleting stale_bank!
        if stale_bank is not None and stale_bank != bank_col:
            _swap_crowds_from_stale_bank(scene, stale_bank, bank_col, bank_meta, exclude_crowd_obj=host_obj)
            remove_bank_collection(stale_bank)
        elif old_bank is not None and old_bank != bank_col and old_bank.name in bpy.data.collections:
            if not is_bank_used_by_other_crowd(old_bank, exclude_crowd_obj=host_obj):
                remove_bank_collection(old_bank)

        return {
            "crowd_object": host_obj.name,
            "formation": formation,
            "agent_count": len(host_obj.data.vertices),
            "motion_mode": int(motion_mode),
            "bank_collection": bank_col.name,
            "bank_hash": bank_meta["hash"],
            "bank_objects": int(bank_meta["total_objects"]),
            "actor_count": int(bank_meta["actor_count"]),
            "clips": list(bank_meta["clips"]),
            "active_overrides": int(look_attrs.get("active_overrides", 0)),
            "dormant_overrides": int(look_attrs.get("dormant_overrides", 0)),
            "dirty_stages": sorted(dirty_stages),
            "rvo": rvo_info if rvo_info else None,
            "warnings": warnings,
        }
    except Exception:
        # Roll back any newly created internal datablocks on failure so aborted calls leak zero objects!
        if newly_created_traj is not None:
            _remove_internal_obj_if_owned(newly_created_traj, "TRAJECTORY", exclude_crowd_obj=host_obj)
        if newly_created_path is not None:
            _remove_internal_obj_if_owned(newly_created_path, "PATH", exclude_crowd_obj=host_obj)
        if newly_created_bank is not None and not is_bank_used_by_other_crowd(newly_created_bank, exclude_crowd_obj=host_obj):
            remove_bank_collection(newly_created_bank)
        raise


def apply_crowd_studio_ops(context, operation):
    """Execute ``crowd_studio_ops`` live inside Blender 5.3."""
    import bpy

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "crowd_studio_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or bpy.context.scene
    dry_run = bool(p.get("dry_run", False))
    crowd_ref = p.get("crowd") or operation.get("target")
    if isinstance(crowd_ref, str) and crowd_ref.startswith("scn:"):
        crowd_ref = None

    try:
        # 1. INSPECT
        if op == "INSPECT":
            host_obj = _find_crowd_obj(context, scene, crowd_ref, mutating=False)
            if host_obj is None:
                crowds = [o.name for o in scene.objects if read_crowd_spec(o) is not None]
                return make_measured_receipt(
                    "crowd_studio_ops", op,
                    measured={"crowd_exists": False, "scene_crowds": crowds},
                    scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )
            spec = read_crowd_spec(host_obj) or {}
            overrides = read_overrides(host_obj)
            ids = {str(int(v)) for v in read_host_ids(host_obj)}
            mod = host_obj.modifiers.get(CROWD_MODIFIER_NAME)
            gn_ok = False
            if mod is not None and mod.node_group is not None:
                gn_ok, _m, _d = verify_tree_manifest(mod.node_group)
            bank_col = bpy.data.collections.get(str(spec.get("bank_collection") or ""))
            fps_now = round(_scene_fps(scene), 4)
            stale = {
                "bank": bank_col is None,
                "fps": abs(fps_now - float(spec.get("built_fps", fps_now))) > 1e-3,
                "path": bool(spec.get("params", {}).get("path")) and _resolve_obj(context, scene, spec["params"]["path"]) is None,
                "simulation": spec.get("params", {}).get("formation") == "RVO2_SIM" and not bpy.data.objects.get(str(spec.get("traj_object") or "")),
            }
            return make_measured_receipt(
                "crowd_studio_ops", op,
                measured={
                    "crowd_exists": True,
                    "crowd_object": host_obj.name,
                    "formation": spec.get("params", {}).get("formation"),
                    "agent_count": len(host_obj.data.vertices),
                    "gn_manifest_verified": gn_ok,
                    "bank_collection": spec.get("bank_collection", ""),
                    "bank_hash": spec.get("bank_hash", ""),
                    "rvo_backend": (spec.get("rvo_info") or {}).get("backend"),
                    "active_overrides": sum(1 for k in overrides if k in ids),
                    "dormant_overrides": sum(1 for k in overrides if k not in ids),
                    "stale": stale,
                    "params": spec.get("params", {}),
                },
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 2. CREATE_CROWD
        if op == "CREATE_CROWD":
            params = dict(CREATE_DEFAULTS)
            for k, v in p.items():
                if k in CREATE_DEFAULTS:
                    if v is not None:
                        params[k] = v
                    elif k in _CLEARABLE_REF_KEYS:
                        params[k] = ""
            raw_clip = p.get("clip")
            raw_accent = p.get("accent_clip")
            grid_from_count = (
                p.get("count") is not None
                and p.get("rows") is None
                and p.get("columns") is None
            )
            if str(params["formation"]).upper() == "MARCH" and p.get("phase_jitter") is None:
                params["phase_jitter"] = 0.08
            _validate_merged_params(params, grid_from_count=grid_from_count)
            if dry_run:
                return make_measured_receipt(
                    "crowd_studio_ops", op,
                    measured={"dry_run": True, "formation": params["formation"], "count": params["count"]},
                    scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )
            cname = clean_crowd_name(p.get("crowd_name") or p.get("crowd") or f"Angelo_Crowd_{params['formation'].title()}")
            me = bpy.data.meshes.new(f"{cname}_Mesh")
            host_obj = bpy.data.objects.new(cname, me)
            scene.collection.objects.link(host_obj)
            try:
                res = _build_or_update_crowd(
                    context, scene, host_obj, params,
                    raw_clip=raw_clip,
                    raw_accent_clip=raw_accent,
                    grid_from_count=grid_from_count,
                    dirty_stages={"BANK", "LAYOUT", "SIM", "LOOK", "VIEW"},
                )
            except Exception:
                mod = host_obj.modifiers.get(CROWD_MODIFIER_NAME)
                ng = mod.node_group if mod is not None else None
                if host_obj.name in bpy.data.objects:
                    bpy.data.objects.remove(host_obj, do_unlink=True)
                if me.name in bpy.data.meshes and me.users == 0:
                    bpy.data.meshes.remove(me)
                if ng is not None and ng.users == 0 and ng.name in bpy.data.node_groups:
                    bpy.data.node_groups.remove(ng)
                raise
            return make_measured_receipt(
                "crowd_studio_ops", op,
                measured=res,
                warnings=[{"code": "CROWD_NOTE", "message": w} for w in res.get("warnings", ())],
                scene_changed=True, undo_steps=1, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 3. UPDATE_CROWD / SIMULATE_RVO / BAKE_ANIMATION_BANK
        if op in ("UPDATE_CROWD", "SIMULATE_RVO", "BAKE_ANIMATION_BANK"):
            host_obj = _find_crowd_obj(context, scene, crowd_ref, mutating=True)
            if host_obj is None:
                return make_error_receipt("crowd_studio_ops", "VALIDATION", f"Crowd object {crowd_ref!r} not found.")
            spec = read_crowd_spec(host_obj)
            params = dict(spec.get("params") or CREATE_DEFAULTS)
            raw_clip = spec.get("raw_clip", None)
            raw_accent = spec.get("raw_accent_clip", None)
            grid_from_count = bool(spec.get("grid_from_count", False))
            dirty = set()
            for k, v in p.items():
                if k not in STAGE_BY_PARAM:
                    continue
                if k in _CLEARABLE_REF_KEYS:
                    nv = "" if v is None else str(v)
                    if params.get(k) != nv:
                        params[k] = nv
                        dirty.add(STAGE_BY_PARAM[k])
                elif k == "clip":
                    if raw_clip != v:
                        raw_clip = v
                        dirty.update({"BANK", "LOOK"})
                elif k == "accent_clip":
                    if raw_accent != v:
                        raw_accent = v
                        dirty.update({"BANK", "LOOK"})
                elif v is not None:
                    if params.get(k) != v:
                        params[k] = v
                        dirty.add(STAGE_BY_PARAM[k])
                        if k == "agent_radius":
                            dirty.add("LAYOUT")
            if p.get("rows") is not None or p.get("columns") is not None:
                grid_from_count = False
            elif p.get("count") is not None:
                grid_from_count = True

            if op == "SIMULATE_RVO":
                if str(params.get("formation") or "").upper() != "RVO2_SIM":
                    params["formation"] = "RVO2_SIM"
                    dirty.add("LAYOUT")
                dirty.update({"SIM", "VIEW"})
            elif op == "BAKE_ANIMATION_BANK":
                dirty.update({"BANK", "LOOK", "VIEW"})
            if not dirty:
                dirty.add("VIEW")
            _validate_merged_params(params, grid_from_count=grid_from_count)
            if dry_run:
                return make_measured_receipt(
                    "crowd_studio_ops", op,
                    measured={"dry_run": True, "crowd_object": host_obj.name, "dirty_stages": sorted(dirty)},
                    scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )
            res = _build_or_update_crowd(
                context, scene, host_obj, params,
                raw_clip=raw_clip,
                raw_accent_clip=raw_accent,
                grid_from_count=grid_from_count,
                dirty_stages=dirty,
                force_rebake=(op == "BAKE_ANIMATION_BANK"),
            )
            return make_measured_receipt(
                "crowd_studio_ops", op,
                measured=res,
                warnings=[{"code": "CROWD_NOTE", "message": w} for w in res.get("warnings", ())],
                scene_changed=True, undo_steps=1, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 4. OVERRIDE_INSTANCE
        if op == "OVERRIDE_INSTANCE":
            host_obj = _find_crowd_obj(context, scene, crowd_ref, mutating=True)
            if host_obj is None:
                return make_error_receipt("crowd_studio_ops", "VALIDATION", f"Crowd object {crowd_ref!r} not found.")
            spec = read_crowd_spec(host_obj) or {}
            bank_col = bpy.data.collections.get(str(spec.get("bank_collection") or ""))
            if bank_col is None or not isinstance(bank_col.get(CROWD_BANK_META_PROP), str):
                raise RefusalError(
                    f"Crowd '{host_obj.name}' pose bank is missing; run BAKE_ANIMATION_BANK before overriding.",
                    code="VALIDATION",
                )
            bank_meta = json.loads(bank_col[CROWD_BANK_META_PROP])

            aid = p.get("agent_id")
            pick_dist = None
            if aid is None:
                at_loc = p.get("at_location")
                if not at_loc or len(at_loc) != 3:
                    return make_error_receipt(
                        "crowd_studio_ops", "VALIDATION",
                        "OVERRIDE_INSTANCE requires 'agent_id' or 'at_location' [x, y, z].",
                    )
                dg = bpy.context.evaluated_depsgraph_get()
                aid, pick_dist = pick_agent_at_location(
                    host_obj, at_loc, dg, max_distance=float(p.get("max_pick_distance") or 1.5),
                )
                if aid is None:
                    return make_error_receipt(
                        "crowd_studio_ops", "VALIDATION",
                        f"No crowd agent found within {float(p.get('max_pick_distance') or 1.5):.2f} m of {at_loc}.",
                    )

            overrides = read_overrides(host_obj)
            key = str(int(aid))
            if bool(p.get("clear_override", False)):
                overrides.pop(key, None)
            else:
                ov = dict(overrides.get(key) or {})
                for fk in ("actor_index", "rotation_deg", "scale", "hidden", "team", "top_color"):
                    if p.get(fk) is not None:
                        ov[fk] = p[fk]
                overrides[key] = ov

            if not dry_run:
                ids = read_host_ids(host_obj)
                look_attrs = build_agent_attributes(ids, bank_meta, spec["params"], overrides=overrides)
                update_look_attributes_only(host_obj, ids, look_attrs, bank_meta=bank_meta)
                write_overrides(host_obj, overrides)
                # Refresh Reach Radius in case a scale override grew past scale_jitter (P2)
                mod = host_obj.modifiers.get(CROWD_MODIFIER_NAME)
                if mod is not None and mod.type == "NODES" and mod.node_group is not None:
                    max_s = _max_agent_scale(host_obj, spec.get("params") or {})
                    set_crowd_modifier_inputs(
                        mod,
                        {"Reach Radius": max(0.5, float(bank_meta.get("max_reach_m", 1.8)) * max_s)},
                    )

            return make_measured_receipt(
                "crowd_studio_ops", op,
                measured={
                    "crowd_object": host_obj.name,
                    "agent_id": int(aid),
                    "pick_distance_m": round(pick_dist, 4) if pick_dist is not None else None,
                    "override": overrides.get(key),
                    "total_overrides": len(overrides),
                },
                scene_changed=not dry_run, undo_steps=(0 if dry_run else 1), elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 5. EXPORT_CROWD
        if op == "EXPORT_CROWD":
            host_obj = _find_crowd_obj(context, scene, crowd_ref, mutating=True)
            if host_obj is None:
                return make_error_receipt("crowd_studio_ops", "VALIDATION", f"Crowd object {crowd_ref!r} not found.")
            spec = read_crowd_spec(host_obj) or {}
            mod = host_obj.modifiers.get(CROWD_MODIFIER_NAME)
            bank_col = _crowd_mod_bank_collection(host_obj) or bpy.data.collections.get(str(spec.get("bank_collection") or ""))
            traj_obj = (_mod_input_value(mod, "Trajectory") if mod else None) or bpy.data.objects.get(str(spec.get("traj_object") or ""))
            path_obj = (_mod_input_value(mod, "Path") if mod else None) or bpy.data.objects.get(str(spec.get("active_path_object") or ""))
            focus_obj = (_mod_input_value(mod, "Focus") if mod else None) or _resolve_obj(context, scene, (spec.get("params") or {}).get("focus"))
            if dry_run:
                return make_measured_receipt(
                    "crowd_studio_ops", op,
                    measured={"dry_run": True, "crowd_object": host_obj.name, "output_dir": p.get("output_dir")},
                    scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )
            exp = export_crowd_package(
                scene, host_obj, bank_col, traj_obj, path_obj,
                focus_obj=focus_obj,
                output_dir=p.get("output_dir"),
                engine=p.get("engine") or "ALL",
                include_vat=True if p.get("include_vat") is None else bool(p.get("include_vat")),
                overwrite=bool(p.get("overwrite", False)),
            )
            dj = getattr(context, "disk_journal", None)
            if isinstance(dj, list):
                dj.extend(exp.get("written_paths", ()))
            return make_measured_receipt(
                "crowd_studio_ops", op,
                measured=exp,
                artifacts=exp.get("written_paths", ()),
                warnings=[{"code": "CROWD_NOTE", "message": w} for w in exp.get("warnings", ())],
                scene_changed=False,
                undo_steps=0,
                external_effects=(f"write_dir:{exp['output_dir']}",),
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 6. REALIZE
        if op == "REALIZE":
            host_obj = _find_crowd_obj(context, scene, crowd_ref, mutating=True)
            if host_obj is None:
                return make_error_receipt("crowd_studio_ops", "VALIDATION", f"Crowd object {crowd_ref!r} not found.")
            spec = read_crowd_spec(host_obj) or {}
            bank_col = _crowd_mod_bank_collection(host_obj) or bpy.data.collections.get(str(spec.get("bank_collection") or ""))
            dg = bpy.context.evaluated_depsgraph_get()
            aids = p.get("agent_ids")
            if aids is None and p.get("agent_id") is not None:
                aids = [int(p["agent_id"])]
            if dry_run:
                return make_measured_receipt(
                    "crowd_studio_ops", op,
                    measured={"dry_run": True, "crowd_object": host_obj.name, "selected_ids": len(aids) if aids else len(host_obj.data.vertices)},
                    scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )
            created, count_r, missing_ids = realize_crowd_agents(scene, host_obj, bank_col, dg, agent_ids=aids)
            warns = (
                [{"code": "CROWD_NOTE", "message": f"{len(missing_ids)} requested agent_ids were not found or already hidden: {missing_ids[:16]}"}]
                if missing_ids
                else []
            )
            return make_measured_receipt(
                "crowd_studio_ops", op,
                measured={
                    "crowd_object": host_obj.name,
                    "realized_count": count_r,
                    "realized_objects": [o.name for o in created[:32]],
                    "missing_ids": missing_ids[:32],
                },
                warnings=warns,
                scene_changed=count_r > 0, undo_steps=(1 if count_r > 0 else 0), elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 7. REMOVE
        if op == "REMOVE":
            host_obj = _find_crowd_obj(context, scene, crowd_ref, mutating=True)
            if host_obj is None:
                return make_error_receipt("crowd_studio_ops", "VALIDATION", f"Crowd object {crowd_ref!r} not found.")
            spec = read_crowd_spec(host_obj) or {}
            if dry_run:
                return make_measured_receipt(
                    "crowd_studio_ops", op,
                    measured={"dry_run": True, "crowd_object": host_obj.name},
                    scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )
            cname = host_obj.name
            mod = host_obj.modifiers.get(CROWD_MODIFIER_NAME)
            # P1-12: Prefer live modifier pointers (never blindly trust spec strings!) and require ownership tags!
            bank_col = _crowd_mod_bank_collection(host_obj) or bpy.data.collections.get(str(spec.get("bank_collection") or ""))
            traj_obj = (_mod_input_value(mod, "Trajectory") if mod else None) or bpy.data.objects.get(str(spec.get("traj_object") or ""))
            owned_path = (_mod_input_value(mod, "Path") if mod else None) or bpy.data.objects.get(str(spec.get("owned_path_object") or ""))
            ng = mod.node_group if mod is not None else None
            host_me = host_obj.data

            bpy.data.objects.remove(host_obj, do_unlink=True)
            if host_me is not None and host_me.users == 0 and host_me.name in bpy.data.meshes:
                bpy.data.meshes.remove(host_me)
            if ng is not None and ng.users == 0 and ng.name in bpy.data.node_groups:
                bpy.data.node_groups.remove(ng)

            # P1-11 & P1-12: Only delete internal helper objects that carry angelo_crowd_internal AND aren't shared!
            _remove_internal_obj_if_owned(traj_obj, "TRAJECTORY")
            _remove_internal_obj_if_owned(owned_path, "PATH")

            bank_removed = False
            if bank_col is not None and isinstance(bank_col.get(CROWD_BANK_META_PROP), str):
                if not is_bank_used_by_other_crowd(bank_col):
                    remove_bank_collection(bank_col)
                    bank_removed = True

            return make_measured_receipt(
                "crowd_studio_ops", op,
                measured={"removed_crowd": cname, "bank_removed": bank_removed},
                scene_changed=True, undo_steps=1, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        return make_error_receipt("crowd_studio_ops", "UNSUPPORTED", f"Unknown crowd_studio_ops op: {op}")
    except RefusalError as exc:
        return make_error_receipt("crowd_studio_ops", exc.code or "VALIDATION", str(exc))
