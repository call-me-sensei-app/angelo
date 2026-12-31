# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged Blender 5.3 runtime executor for Game Level Design & Greybox Blockout Toolkit (``level_blockout_ops``)."""

import json
import math

import bpy

from ...action_budget import _update_stage
from ...action_context import _readback
from ...program_names import name_created
from ...refusal_codes import RefusalError
from . import booleans, grid_shader, shapes, viewport
from .traversal import evaluate_traversal, resolve_player_metrics

SCENE_METRICS_PROP = "angelo_ld_player_metrics_v1"
MARKER_PROP = "angelo_ld_marker"


def _get_scene_metrics(scene, profile=None, metrics_json=None):
    base = None
    if profile and str(profile).upper() != "CUSTOM":
        base = resolve_player_metrics(profile)
    elif scene is not None and scene.get(SCENE_METRICS_PROP):
        try:
            base = resolve_player_metrics(json.loads(scene[SCENE_METRICS_PROP]))
        except Exception:
            base = resolve_player_metrics("FPS_STANDARD")
    else:
        base = resolve_player_metrics(profile or "FPS_STANDARD")
    if metrics_json:
        overrides = json.loads(metrics_json)
        if isinstance(overrides, dict):
            base = resolve_player_metrics(base, overrides=overrides)
    return base


def _spawn_scale_dummy(scene, name, metrics, location):
    """Spawn a clean metric human capsule + eye-height/cover/doorway clearance gauge."""
    verts, faces, uvs = [], [], []
    r = float(metrics["player_radius"])
    h = float(metrics["player_height"])
    eye = float(metrics["eye_height"])
    cov_lo = float(metrics["cover_low_height"])
    # Capsule body proxy (8-sided prism from z=0..h) + eye-line bar + low-cover shelf bar
    seg = 12
    for iz, z in enumerate((0.0, h)):
        for i in range(seg):
            a = 2.0 * math.pi * i / float(seg)
            verts.append((r * math.cos(a), r * math.sin(a), z))
    for i in range(seg):
        j = (i + 1) % seg
        faces.append((i, j, seg + j, seg + i))
        uvs.append(((0, 0), (1, 0), (1, 1), (0, 1)))
    faces.append(tuple(range(seg - 1, -1, -1)))
    uvs.append(tuple((0, 0) for _ in range(seg)))
    faces.append(tuple(range(seg, 2 * seg)))
    uvs.append(tuple((0, 0) for _ in range(seg)))
    # Eye-height visor bar & cover-height reference bar
    shapes._add_box(verts, faces, uvs, -r * 0.8, r * 0.8, -r * 1.15, -r * 0.85, eye - 0.03, eye + 0.03)
    shapes._add_box(verts, faces, uvs, r + 0.15, r + 0.55, -0.05, 0.05, 0.0, cov_lo)

    mesh = bpy.data.meshes.new(name)
    shapes.write_geometry_to_mesh(mesh, verts, faces, uvs)
    obj = bpy.data.objects.new(name, mesh)
    obj.location = tuple(float(v) for v in location)
    obj["angelo_ld_scale_dummy"] = True
    obj["angelo_ld_player_profile"] = str(metrics.get("profile", "FPS_STANDARD"))
    scene.collection.objects.link(obj)
    grid_shader.apply_ld_grid_material(obj, "LANDMARK", unit_scale=1.0)
    return obj


def _place_marker(scene, name, marker_type, tag, location, rot_z_deg, meta_json):
    """Spawn a non-renderable Empty tagged with canonical ``angelo_ld_marker`` JSON for Engine Link glTF extras."""
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_type = "ARROWS" if marker_type == "PLAYER_SPAWN" else "CUBE"
    obj.empty_display_size = 0.45
    obj.location = tuple(float(v) for v in location)
    obj.rotation_euler = (0.0, 0.0, math.radians(float(rot_z_deg)))
    obj.hide_render = True
    extra = json.loads(meta_json) if meta_json else {}
    payload = {
        "schema": "angelo_ld_marker_v1",
        "type": str(marker_type).upper(),
        "tag": str(tag or ""),
        "meta": extra if isinstance(extra, dict) else {},
    }
    obj[MARKER_PROP] = json.dumps(payload, separators=(",", ":"))
    scene.collection.objects.link(obj)
    return obj, payload


def _create_flow_path(scene, name, path_points, tag, meta_json):
    """Create a directional non-renderable Flow Path curve tagged with ``angelo_ld_marker`` for glTF export."""
    pts = path_points if (path_points and len(path_points) >= 2) else [[0.0, 0.0, 0.2], [0.0, 6.0, 0.2], [4.0, 10.0, 0.2]]
    cdata = bpy.data.curves.new(name, type="CURVE")
    cdata.dimensions = "3D"
    cdata.bevel_depth = 0.04
    sp = cdata.splines.new("POLY")
    sp.points.add(len(pts) - 1)
    for i, p in enumerate(pts):
        sp.points[i].co = (float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 0.2, 1.0)
    obj = bpy.data.objects.new(name, cdata)
    obj.hide_render = True
    obj["angelo_ld_flow_path"] = True
    extra = json.loads(meta_json) if meta_json else {}
    payload = {
        "schema": "angelo_ld_marker_v1",
        "type": "FLOW_PATH",
        "tag": str(tag or ""),
        "waypoints": [[round(float(c), 4) for c in (p[:3] if len(p) >= 3 else [p[0], p[1], 0.2])] for p in pts],
        "meta": extra if isinstance(extra, dict) else {},
    }
    obj[MARKER_PROP] = json.dumps(payload, separators=(",", ":"))
    scene.collection.objects.link(obj)
    return obj, payload


def _extract_recipe(params):
    path_pts = json.loads(params["path_points_json"]) if params.get("path_points_json") else None
    return {
        "shape": str(params.get("shape") or "RAMP").upper(),
        "width": float(params.get("width", 3.0)),
        "depth": float(params.get("depth", 4.0)),
        "height": float(params.get("height", 2.0)),
        "thickness": float(params.get("thickness", 0.30)),
        "radius": float(params.get("radius", 2.5)),
        "inner_radius": float(params.get("inner_radius", 0.8)),
        "arc_deg": float(params.get("arc_deg", 180.0)),
        "segments": int(params.get("segments", 16)),
        "step_count": int(params.get("step_count", 0)),
        "lock_to_max_slope": bool(params.get("lock_to_max_slope", True)),
        "generate_ramp_collision": bool(params.get("generate_ramp_collision", True)),
        "cut_floor_above": bool(params.get("cut_floor_above", False)),
        "hollow": bool(params.get("hollow", True)),
        "path_points": path_pts,
        "location": [float(v) for v in (params.get("location") or [0.0, 0.0, 0.0])],
        "rotation_z_deg": float(params.get("rotation_z_deg", 0.0)),
        "category": str(params.get("category") or "FLOOR").upper(),
    }


def _resolve_live_obj(context, scene, ref):
    if hasattr(context, "resolve"):
        return context.resolve(ref)
    obj = (scene.objects.get(str(ref)) if scene is not None else None) or bpy.data.objects.get(str(ref))
    if obj is None:
        raise RefusalError(f"Unknown level blockout target object {ref!r}", code="VALIDATION")
    return obj


def _commit_created(context, obj, wanted, alias=None):
    if hasattr(context, "add_object") and hasattr(context, "extras"):
        context.add_object(obj, alias)
        return name_created(context, obj, wanted, None, bpy.data.objects.get)
    return obj.name


def _refresh_view(context):
    if getattr(context, "is_live_card", False) or not hasattr(context, "extras"):
        vl = getattr(context, "view_layer", None)
        if vl is not None:
            vl.update()
        return
    _update_stage(context)


def _lb_readback(obj, operation, **kw):
    op_env = operation if ("kind" in operation and "target" in operation) else {
        "kind": operation.get("kind", "level_blockout_ops"),
        "target": operation.get("target", "$scene"),
    }
    return _readback(obj, op_env, **kw)


def apply_level_blockout_ops(context, operation):
    """Execute any ``level_blockout_ops`` action cleanly inside Angelo's live/staged transaction."""
    params = operation.get("parameters") if isinstance(operation.get("parameters"), dict) else operation
    act = str(params["action"]).upper()
    scene = context.scene

    if act == "INSPECT":
        metrics = _get_scene_metrics(scene)
        shapes_list = [o.name for o in scene.objects if o.get(shapes.LD_SHAPE_PROP)]
        solids = [o.name for o in scene.objects if o.get(booleans.VOLUME_ROLE_PROP) == "SOLID"]
        cutters = [o.name for o in scene.objects if o.get(booleans.VOLUME_ROLE_PROP) in ("CUTTER", "ROOM")]
        markers = [o.name for o in scene.objects if o.get(MARKER_PROP)]
        return {
            "action": act,
            "player_metrics": metrics,
            "parametric_shapes": shapes_list,
            "solids": solids,
            "cutters": cutters,
            "markers": markers,
        }

    if act == "SET_PLAYER_METRICS":
        metrics = _get_scene_metrics(scene, params.get("player_profile"), params.get("metrics_json"))
        scene[SCENE_METRICS_PROP] = json.dumps(metrics, separators=(",", ":"))
        return {"action": act, "player_metrics": metrics}

    if act == "SPAWN_SCALE_DUMMY":
        metrics = _get_scene_metrics(scene, params.get("player_profile"), params.get("metrics_json"))
        obj = _spawn_scale_dummy(scene, params.get("name", "LD_ScaleDummy"), metrics, params.get("location", [0.0, 0.0, 0.0]))
        committed = _commit_created(context, obj, params.get("name", "LD_ScaleDummy"), params.get("alias"))
        _refresh_view(context)
        return _lb_readback(obj, operation, created=True, object=committed, name=committed, player_metrics=metrics)

    if act == "CHECK_TRAVERSAL":
        metrics = _get_scene_metrics(scene, params.get("player_profile"), params.get("metrics_json"))
        if params.get("point_a") is not None:
            pa, pb = params["point_a"], params["point_b"]
        else:
            oa = _resolve_live_obj(context, scene, params["target"])
            ob = _resolve_live_obj(context, scene, params["target_b"]) if params.get("target_b") is not None else None
            pa = [float(c) for c in oa.matrix_world.translation]
            pb = [float(c) for c in ob.matrix_world.translation] if ob is not None else params["point_b"]
        res = evaluate_traversal(
            pa, pb, metrics,
            sprinting=bool(params.get("sprinting", False)),
            ceiling_z=params.get("ceiling_z"),
            continuous_surface=bool(params.get("continuous_surface", False)),
        )
        return {"action": act, **res}

    if act == "CREATE_SHAPE":
        metrics = _get_scene_metrics(scene, params.get("player_profile"), params.get("metrics_json"))
        recipe = _extract_recipe(params)
        nm = params.get("name", "LD_Blockout")
        obj, extras, info = shapes.build_or_update_ld_shape_object(scene, nm, recipe, metrics)
        cat = "CLIMBABLE" if recipe["shape"] == "LADDER" else recipe["category"]
        grid_shader.apply_ld_grid_material(obj, cat, unit_scale=float(params.get("unit_scale", 1.0)))
        booleans.set_volume_role(obj, params.get("volume_role", "SOLID"))
        committed = _commit_created(context, obj, nm, params.get("alias"))
        extra_names = [_commit_created(context, ex, ex.name, None) for ex in extras]
        _refresh_view(context)
        return _lb_readback(
            obj, operation, created=True, object=committed, name=committed,
            shape=recipe["shape"], category=cat, companions=extra_names, **info,
        )

    if act == "UPDATE_SHAPE":
        obj = _resolve_live_obj(context, scene, params["target"])
        if not obj.get(shapes.LD_SHAPE_PROP):
            raise RefusalError(f"Object {obj.name!r} is not a live parametric LD shape", code="VALIDATION")
        metrics = _get_scene_metrics(scene, params.get("player_profile"), params.get("metrics_json"))
        cur = json.loads(obj[shapes.LD_SHAPE_PROP])
        cur.update(_extract_recipe(params))
        obj, extras, info = shapes.build_or_update_ld_shape_object(scene, obj.name, cur, metrics, target_obj=obj)
        for ex in extras:
            _commit_created(context, ex, ex.name, None)
        _refresh_view(context)
        return _lb_readback(obj, operation, created=False, object=obj.name, name=obj.name, shape=cur["shape"], **info)

    if act == "BAKE_SHAPE":
        obj = _resolve_live_obj(context, scene, params["target"])
        raw = obj.get(shapes.LD_SHAPE_PROP)
        if not raw:
            raise RefusalError(f"Object {obj.name!r} has no live LD shape recipe to bake", code="VALIDATION")
        obj[shapes.LD_SHAPE_BAKED_PROP] = raw
        del obj[shapes.LD_SHAPE_PROP]
        return _lb_readback(obj, operation, created=False, object=obj.name, baked=True, restorable=True)

    if act == "RESTORE_LIVE_SHAPE":
        obj = _resolve_live_obj(context, scene, params["target"])
        raw = obj.get(shapes.LD_SHAPE_BAKED_PROP) or obj.get(shapes.LD_SHAPE_PROP)
        if not raw:
            raise RefusalError(f"Object {obj.name!r} has no archived LD shape recipe to restore", code="VALIDATION")
        metrics = _get_scene_metrics(scene, params.get("player_profile"), params.get("metrics_json"))
        recipe = json.loads(raw)
        obj, extras, info = shapes.build_or_update_ld_shape_object(scene, obj.name, recipe, metrics, target_obj=obj)
        for ex in extras:
            _commit_created(context, ex, ex.name, None)
        _refresh_view(context)
        return _lb_readback(obj, operation, created=False, object=obj.name, restored=True, shape=recipe["shape"], **info)

    if act == "SET_VOLUME_ROLE":
        objs = [_resolve_live_obj(context, scene, r) for r in (params.get("targets") or ())]
        if params.get("target") is not None:
            objs.insert(0, _resolve_live_obj(context, scene, params["target"]))
        role = str(params.get("volume_role") or "SOLID").upper()
        for o in objs:
            booleans.set_volume_role(o, role)
        sync_res = booleans.sync_scene_booleans(scene)
        _refresh_view(context)
        return {"action": act, "volume_role": role, "targets": [o.name for o in objs], "boolean_sync": sync_res}

    if act == "SYNC_BOOLEANS":
        sync_res = booleans.sync_scene_booleans(scene)
        _refresh_view(context)
        return {"action": act, **sync_res}

    if act == "APPLY_GRID_MATERIAL":
        objs = [_resolve_live_obj(context, scene, r) for r in (params.get("targets") or ())]
        if params.get("target") is not None:
            objs.insert(0, _resolve_live_obj(context, scene, params["target"]))
        if not objs:
            raise RefusalError("APPLY_GRID_MATERIAL requires target or targets", code="VALIDATION")
        cat = str(params.get("category") or "FLOOR").upper()
        sc = float(params.get("unit_scale", 1.0))
        mats = []
        for o in objs:
            mat = grid_shader.apply_ld_grid_material(o, cat, unit_scale=sc)
            if mat.name not in mats:
                mats.append(mat.name)
        return {"action": act, "category": cat, "unit_scale": sc, "materials": mats, "targets": [o.name for o in objs]}

    if act == "PLACE_MARKER":
        nm = params.get("name", "LD_Marker")
        obj, payload = _place_marker(
            scene, nm, params["marker_type"], params.get("marker_tag") or "",
            params.get("location", [0.0, 0.0, 0.0]), params.get("rotation_z_deg", 0.0), params.get("marker_meta_json"),
        )
        committed = _commit_created(context, obj, nm, params.get("alias"))
        _refresh_view(context)
        return _lb_readback(obj, operation, created=True, object=committed, name=committed, marker=payload)

    if act == "CREATE_FLOW_PATH":
        nm = params.get("name", "LD_FlowPath")
        pts = json.loads(params["path_points_json"]) if params.get("path_points_json") else None
        obj, payload = _create_flow_path(scene, nm, pts, params.get("marker_tag") or "", params.get("marker_meta_json"))
        committed = _commit_created(context, obj, nm, params.get("alias"))
        _refresh_view(context)
        return _lb_readback(obj, operation, created=True, object=committed, name=committed, flow_path=payload)

    if act == "CALIBRATE_FLOORPLAN":
        obj = _resolve_live_obj(context, scene, params["target"])
        pa, pb = params["point_a"], params["point_b"]
        measured = math.hypot(float(pb[0]) - float(pa[0]), float(pb[1]) - float(pa[1]))
        if measured < 1e-5:
            raise RefusalError("CALIBRATE_FLOORPLAN points must be distinct", code="VALIDATION")
        factor = float(params["target_distance_m"]) / measured
        obj.scale = (obj.scale.x * factor, obj.scale.y * factor, obj.scale.z * factor)
        obj.location.z = 0.0
        _refresh_view(context)
        return _lb_readback(
            obj, operation, created=False, object=obj.name,
            measured_m=round(measured, 4), target_distance_m=float(params["target_distance_m"]),
            scale_factor=round(factor, 5),
        )

    if act == "TOGGLE_OVERLAY":
        res = viewport.set_overlay_mode(params.get("overlay_mode", "WALKABILITY"), scene=scene)
        return {"action": act, **res}

    raise RefusalError(f"Unsupported level_blockout_ops action: {act!r}", code="VALIDATION")
