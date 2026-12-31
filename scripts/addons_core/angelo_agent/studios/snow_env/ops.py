# SPDX-FileCopyrightText: 2026 David Xu (dxu/wobble-fx, MIT reference math)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender execution kernels for ``snow_env_ops`` (12-layer winter system, tracks, refill & caps)."""

from __future__ import annotations

import json
import math
import numpy as np

from .drifts import evaluate_aeolian_drifts
from .spec import DEFAULT_LAYERS, SNOW_LAYER_NAMES, resolve_snow_env_config

SNOW_STATE_PROP = "angelo_snow_env_v1"
TRACK_IMAGE_PREFIX = "Angelo_SnowTracks_"
SNOW_MAT_NAME = "Angelo_WinterSnow_Mat"


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


def _load_scene_state(scene):
    raw = scene.get(SNOW_STATE_PROP)
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:  # noqa: BLE001
            pass
    return {}


def _save_scene_state(scene, data):
    scene[SNOW_STATE_PROP] = json.dumps(data, sort_keys=True)


def _ensure_snow_terrain(scene, terrain_obj, area_size_m, grid_subdiv=64):
    """Return existing terrain mesh or create a clean subdivided snow field plane."""
    import bmesh
    import bpy
    if terrain_obj is not None and terrain_obj.type == "MESH":
        return terrain_obj
    obj = bpy.data.objects.get("Angelo_SnowField")
    if obj is not None and obj.type == "MESH":
        return obj
    bm = bmesh.new()
    bmesh.ops.create_grid(
        bm, x_segments=max(16, int(grid_subdiv)), y_segments=max(16, int(grid_subdiv)),
        size=0.5 * float(area_size_m),
    )
    mesh = bpy.data.meshes.new("Angelo_SnowField")
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    obj = bpy.data.objects.new("Angelo_SnowField", mesh)
    scene.collection.objects.link(obj)
    return obj


def _apply_aeolian_drifts_to_mesh(obj, *, wind_angle_deg, amplitude_m, obstacles, seed):
    """Apply wind-aligned asymmetric snowdrifts + sastrugi + tree-wells onto ``obj`` Z vertices."""
    mesh = obj.data
    n = len(mesh.vertices)
    if n < 4:
        return {"vertices": n, "max_drift_m": 0.0}
    co = np.empty(n * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    pts = co.reshape(n, 3)
    mw = obj.matrix_world
    # Transform XY to world space for consistent wind alignment.
    wx = pts[:, 0] * float(mw[0][0]) + pts[:, 1] * float(mw[0][1]) + float(mw[0][3])
    wy = pts[:, 0] * float(mw[1][0]) + pts[:, 1] * float(mw[1][1]) + float(mw[1][3])
    xy = np.stack([wx, wy], axis=-1)

    attr = mesh.attributes.get("angelo_snow_drift")
    prev = np.zeros(n, dtype=np.float32)
    if attr is not None and len(attr.data) == n:
        attr.data.foreach_get("value", prev)
    else:
        attr = mesh.attributes.new("angelo_snow_drift", "FLOAT", "POINT")

    dz = evaluate_aeolian_drifts(
        xy, wind_angle_deg=wind_angle_deg, amplitude_m=amplitude_m, obstacles=obstacles, seed=seed,
    )
    # Replace previous drift offset cleanly so re-running SETUP is idempotent.
    pts[:, 2] = pts[:, 2] - prev + dz
    mesh.vertices.foreach_set("co", pts.ravel())
    attr.data.foreach_set("value", dz)
    mesh.update()
    return {"vertices": n, "max_drift_m": round(float(np.max(np.abs(dz))), 4)}


def _build_winter_snow_material(cfg, track_image=None):
    """Build or update unified optical Snow material (ShaderNodeTexAngeloSnow + Glossy Glints + track modulation)."""
    import bpy
    from ...matsynth_pbr import build_matsynth_preset_graph, native_matsynth_nodes_available
    mat = bpy.data.materials.get(SNOW_MAT_NAME) or bpy.data.materials.new(SNOW_MAT_NAME)
    mat.use_nodes = True
    layers = cfg["layers"]
    avail = native_matsynth_nodes_available()
    preset_key = {
        "POWDER": "ANGELO_SNOW_POWDER",
        "PACKED": "ANGELO_SNOW_PACKED",
        "GLACIAL_ICE": "ANGELO_GLACIAL_ICE",
    }.get(cfg["snow_preset"], "ANGELO_SNOW_POWDER")

    if avail["nodes"].get("ShaderNodeTexAngeloSnow"):
        build_matsynth_preset_graph(None, mat, {
            "preset": preset_key,
            "snow_preset": cfg["snow_preset"],
            "density": cfg["density"],
            "wetness": cfg["wetness"],
            "wind": min(1.0, cfg["wind_speed"] / 15.0),
            "wind_angle": math.radians(cfg["wind_angle_deg"]),
            "thickness": cfg["snow_thickness_m"],
            "glint_scale": cfg["glint_scale"],
            "sss_weight": 0.65 if layers.get("subsurface", True) else 0.0,
        })
        nt = mat.node_tree
        glint_mix = nt.nodes.get("Snow_Glint_Mix")
        if glint_mix is not None and not layers.get("glints", True):
            for lk in list(glint_mix.inputs["Fac"].links):
                nt.links.remove(lk)
            glint_mix.inputs["Fac"].default_value = 0.0
        if track_image is not None:
            # Attach non-color RGBA track state texture for subtle shading modulation (compaction & wetness).
            ti = nt.nodes.new("ShaderNodeTexImage")
            ti.name, ti.label, ti.image = "Snow_TrackState_Tex", "Snow Track State (RGBA)", track_image
            ti.extension = "EXTEND"
            ti.location = (-740, -460)
    else:
        # Fallback pure Principled BSDF if run on an older binary without compiled Matsynth nodes.
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.inputs["Base Color"].default_value = (0.93, 0.96, 0.98, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.45 if cfg["wetness"] < 0.3 else 0.16
        if "Subsurface Weight" in bsdf.inputs:
            bsdf.inputs["Subsurface Weight"].default_value = 0.65 if layers.get("subsurface", True) else 0.0
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _normalize_stamps(raw_stamps):
    out = []
    for item in raw_stamps or ():
        kind = str(item.get("kind") or "SPHERE").upper()
        rad = float(item.get("radius", 0.22))
        if kind == "BOOT_RIGHT":
            rad = -1.0
        elif kind == "BOOT_LEFT":
            rad = -2.0
        start = [float(v) for v in (item.get("start") or (0.0, 0.0, 0.15))[:3]]
        end = [float(v) for v in (item.get("end") or start)[:3]]
        out.append({
            "start_xyz": start,
            "end_xyz": end,
            "radius": rad,
            "yaw_rad": math.radians(float(item.get("yaw_deg", 0.0))),
            "pressure": float(item.get("pressure", 1.0)),
        })
    return out


def _read_track_state(img_name, res):
    import bpy
    img = bpy.data.images.get(img_name)
    if img is not None and img.size[0] == res and img.size[1] == res:
        buf = np.empty(res * res * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return buf.reshape((res, res, 4))
    return np.zeros((res, res, 4), dtype=np.float32)


def _apply_layer_visibility(scene, state):
    import bpy
    layers = state.get("layers") or DEFAULT_LAYERS
    for obj_name, layer_key in (("Angelo_Snowfall_Volume", "snowfall"), ("Angelo_Spindrift_Layer", "spindrift")):
        ob = bpy.data.objects.get(obj_name)
        if ob is not None:
            hide = not bool(layers.get(layer_key, True))
            ob.hide_viewport = hide
            ob.hide_render = hide
    terrain = bpy.data.objects.get(state.get("terrain_object") or "")
    if terrain is not None:
        mod = terrain.modifiers.get("Angelo Snow Tracks")
        if mod is not None:
            mod.show_viewport = bool(layers.get("deformation", True))
            mod.show_render = bool(layers.get("deformation", True))
    mat = bpy.data.materials.get(SNOW_MAT_NAME)
    if mat is not None and mat.node_tree is not None:
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        if bsdf is not None and "Subsurface Weight" in bsdf.inputs:
            bsdf.inputs["Subsurface Weight"].default_value = 0.65 if layers.get("subsurface", True) else 0.0
        gmix = nt.nodes.get("Snow_Glint_Mix")
        snow_n = next((n for n in nt.nodes if getattr(n, "bl_idname", "") == "ShaderNodeTexAngeloSnow"), None)
        if gmix is not None and snow_n is not None:
            for lk in list(gmix.inputs["Fac"].links):
                nt.links.remove(lk)
            if layers.get("glints", True):
                nt.links.new(snow_n.outputs["Glint Mask"], gmix.inputs["Fac"])
            else:
                gmix.inputs["Fac"].default_value = 0.0


def _refresh_view(context):
    vl = getattr(context, "view_layer", None)
    if vl is not None:
        vl.update()


def apply_snow_env_ops(context, operation):
    """Transactional ``angelo_scene_program`` kernel for ``snow_env_ops``."""
    import bpy
    from ...gpu_sim_v41_bridge import (
        attach_snow_track_gn_displacement,
        run_snow_tracks_native,
        snow_tracks_native_available,
        sync_snow_track_image,
    )
    from .airborne_gn import attach_snow_cap_modifier, ensure_snowfall_object, ensure_spindrift_object

    scene = context.scene
    p = operation["parameters"]
    op = str(p.get("operation") or "SETUP").upper()
    state = _load_scene_state(scene)

    if op == "INSPECT":
        return {
            "operation": "INSPECT",
            "configured": bool(state),
            "native_gpu_tracks": snow_tracks_native_available(),
            "state": state,
        }

    if op == "TOGGLE_LAYERS":
        layers = dict(state.get("layers") or DEFAULT_LAYERS)
        for k, v in (p.get("layers") or {}).items():
            if k in SNOW_LAYER_NAMES:
                layers[k] = bool(v)
        state["layers"] = layers
        _apply_layer_visibility(scene, state)
        _save_scene_state(scene, state)
        _refresh_view(context)
        return {"operation": "TOGGLE_LAYERS", "layers": layers}

    cfg = resolve_snow_env_config(p)
    terrain_ref = p.get("terrain_object") or state.get("terrain_object")
    terrain = _resolve_obj(context, scene, terrain_ref)

    if op == "SETUP":
        terrain = _ensure_snow_terrain(scene, terrain, cfg["area_size_m"])
        res = cfg["track_resolution"]
        obs_list = []
        for ref in p.get("obstacle_objects") or ():
            ob = _resolve_obj(context, scene, ref)
            if ob is not None:
                rad = max(0.15, 0.5 * max(float(ob.dimensions.x), float(ob.dimensions.y), 0.3))
                obs_list.append((float(ob.location.x), float(ob.location.y), rad))

        drift_info = {"vertices": len(terrain.data.vertices), "max_drift_m": 0.0}
        if cfg["layers"].get("snowdrifts", True) and cfg["drift_amplitude_m"] > 1e-4:
            drift_info = _apply_aeolian_drifts_to_mesh(
                terrain, wind_angle_deg=cfg["wind_angle_deg"],
                amplitude_m=cfg["drift_amplitude_m"], obstacles=obs_list, seed=cfg["seed"],
            )

        img_name = f"{TRACK_IMAGE_PREFIX}{terrain.name}"
        track_arr = np.zeros((res, res, 4), dtype=np.float32)
        track_arr[..., 3] = float(cfg["wetness"])
        img = sync_snow_track_image(img_name, track_arr)
        attach_snow_track_gn_displacement(
            terrain, img,
            area_center_xy=(float(terrain.location.x), float(terrain.location.y)),
            area_size_m=cfg["area_size_m"],
        )

        mat = _build_winter_snow_material(cfg, track_image=img)
        if not terrain.data.materials:
            terrain.data.materials.append(mat)
        else:
            terrain.data.materials[0] = mat

        # Optional sky setup with ice_halo / WHITEOUT look.
        sky_applied = False
        if cfg["layers"].get("skylight", True):
            try:
                from ... import sky_nodes, sky_spec
                halo = cfg["ice_halo"] if cfg["layers"].get("ice_halo", True) else 0.0
                sky_res = sky_spec.resolve({
                    "sun": {"elevation": 16.0, "azimuth": 215.0},
                    "look": cfg["sky_look"],
                    "ice_halo": halo,
                })
                if scene.world is None:
                    scene.world = bpy.data.worlds.new("Angelo_WinterWorld")
                sky_nodes.build_world(scene.world, sky_res, scene=scene)
                sky_applied = True
            except Exception:  # noqa: BLE001
                sky_applied = False

        # Zero-bake Scene-Time GN Snowfall & Spindrift.
        sf_obj = ensure_snowfall_object(
            scene, area_size_m=cfg["area_size_m"], density=max(0.05, cfg["snowfall_density"]),
            wind_speed=cfg["wind_speed"], wind_angle_deg=cfg["wind_angle_deg"], seed=cfg["seed"],
        )
        sp_obj = ensure_spindrift_object(
            scene, area_size_m=cfg["area_size_m"], strength=max(0.05, cfg["spindrift_strength"]),
            wind_speed=cfg["wind_speed"], wind_angle_deg=cfg["wind_angle_deg"], seed=cfg["seed"] + 6,
        )

        # Optional Snow Caps on target prop objects.
        capped = []
        if cfg["layers"].get("accumulation", True):
            for ref in p.get("target_objects") or ():
                ob = _resolve_obj(context, scene, ref)
                if ob is not None and ob.type == "MESH" and ob != terrain:
                    attach_snow_cap_modifier(
                        ob, snow_material=mat,
                        thickness_m=cfg["snow_cap_thickness_m"], slope_max_deg=cfg["slope_max_deg"],
                    )
                    capped.append(ob.name)

        state = {
            "terrain_object": terrain.name,
            "track_image": img.name,
            "track_resolution": res,
            "area_size_m": cfg["area_size_m"],
            "area_center_xy": [float(terrain.location.x), float(terrain.location.y)],
            "wind_angle_deg": cfg["wind_angle_deg"],
            "wetness": cfg["wetness"],
            "preset": cfg["preset"],
            "layers": cfg["layers"],
        }
        _apply_layer_visibility(scene, state)
        _save_scene_state(scene, state)
        _refresh_view(context)
        return {
            "operation": "SETUP",
            "preset": cfg["preset"],
            "terrain_object": terrain.name,
            "material": mat.name,
            "track_image": img.name,
            "drift": drift_info,
            "sky_applied": sky_applied,
            "snowfall_object": sf_obj.name,
            "spindrift_object": sp_obj.name,
            "capped_objects": capped,
            "layers": cfg["layers"],
        }

    if op == "SNOW_CAP":
        mat = bpy.data.materials.get(SNOW_MAT_NAME) or _build_winter_snow_material(cfg)
        capped = []
        for ref in p.get("target_objects") or ():
            ob = _resolve_obj(context, scene, ref)
            if ob is not None and ob.type == "MESH":
                attach_snow_cap_modifier(
                    ob, snow_material=mat,
                    thickness_m=cfg["snow_cap_thickness_m"], slope_max_deg=cfg["slope_max_deg"],
                )
                capped.append(ob.name)
        _refresh_view(context)
        return {"operation": "SNOW_CAP", "capped_objects": capped, "thickness_m": cfg["snow_cap_thickness_m"]}

    # STAMP_TRACKS & STEP_REFILL operate on the 32-bit float RGBA track heightfield image.
    res = int(state.get("track_resolution") or cfg["track_resolution"])
    img_name = state.get("track_image") or f"{TRACK_IMAGE_PREFIX}{(terrain.name if terrain else 'Field')}"
    area_m = float(state.get("area_size_m") or cfg["area_size_m"])
    center = tuple(state.get("area_center_xy") or ((float(terrain.location.x), float(terrain.location.y)) if terrain else (0.0, 0.0)))
    ang = math.radians(float(p.get("wind_angle_deg") if p.get("wind_angle_deg") is not None else state.get("wind_angle_deg", 22.0)))
    wind_xy = (math.cos(ang), math.sin(ang))

    st_arr = _read_track_state(img_name, res)
    stamps = _normalize_stamps(p.get("stamps")) if op == "STAMP_TRACKS" else []
    refill = float(p.get("refill_amount", 0.18 if op == "STEP_REFILL" else 0.0))
    slump = int(p.get("slump_steps", 2 if op == "STAMP_TRACKS" else 0))

    out_arr, backend = run_snow_tracks_native(
        st_arr, stamps,
        area_center_xy=center, area_size_m=area_m, wind_xy=wind_xy,
        slump_steps=slump, refill_amount=refill,
        snow_wetness=float(state.get("wetness", 0.0)),
    )
    img = sync_snow_track_image(img_name, out_arr)
    if terrain is not None:
        attach_snow_track_gn_displacement(terrain, img, area_center_xy=center, area_size_m=area_m)
    _refresh_view(context)
    return {
        "operation": op,
        "backend": backend,
        "track_image": img.name,
        "stamp_count": len(stamps),
        "refill_amount": refill,
        "min_depth_m": round(float(out_arr[..., 0].min()), 5),
        "max_rim_m": round(float(out_arr[..., 0].max()), 5),
        "max_compaction": round(float(out_arr[..., 1].max()), 4),
    }
