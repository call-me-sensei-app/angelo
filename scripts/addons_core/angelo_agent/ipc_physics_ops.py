# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Public IPC simulation, modifier baking and inspection entry points."""

import numpy as np
from .deformable_solver_helpers import concat_coupled_cloth
from .ipc_physics_bridge import (
    IpcClothSession, IpcPhysicsError, cloth_gpu_unsupported_reason, ipc_backend_info, ipc_count_crossings,
    ipc_detect_solid_interior, ipc_recommended_subdivisions, resolve_ipc_device,
)
from .ipc_physics_materials import (
    MEASURED_IPC_FABRICS, catalog_summary, resolve_ipc_fabric, translate_blender_cloth_pressure,
)
from .ipc_geometry import (
    _detect_scene_wind, _discover_modifier_colliders, _extract_colliders_with_props, _mesh_topology_diagnostics,
)
from .ipc_cloth_simulation import run_ipc_deformable_simulation
from .ipc_pointcache import (  # noqa: F401
    _PREV_CACHE_PROP, _attach_blender_modifier_cache, free_ipc_modifier_cache, restore_previous_ipc_cache,
)
from .ipc_hair_playback import _COSSERAT_HANDLER_TAG, _install_cosserat_playback_handler, reset_ipc_cosserat_hair  # noqa: F401
from .ipc_hair_simulation import run_ipc_cosserat_hair  # noqa: F401
from .ipc_geometry import _make_floor_mesh, _merge_body_meshes  # noqa: F401


def require_certified_ipc_pass(meta, *, positions=None, strict_crossings=True, context_label="IPC pass"):
    """Fail loudly if an IPC pass has non-finite positions, unsolved steps, penetrations, or crossings."""
    if not isinstance(meta, dict):
        raise IpcPhysicsError(f"{context_label} failed certification: missing simulation receipt")
    if positions is not None:
        arr = np.asarray(positions)
        if arr.size > 0 and not bool(np.all(np.isfinite(arr))):
            raise IpcPhysicsError(f"{context_label} failed certification: non-finite vertex positions detected")
    unsolved = int(meta.get("ipc_unsolved_steps", 0) or 0)
    if unsolved > 0:
        raise IpcPhysicsError(f"{context_label} failed certification: {unsolved} unsolved IPC steps")
    max_pen = int(meta.get("ipc_max_body_penetrations", meta.get("ipc_body_penetrations", 0)) or 0)
    if max_pen > 0:
        raise IpcPhysicsError(f"{context_label} failed certification: {max_pen} body penetrations detected")
    if strict_crossings:
        max_cr = meta.get("ipc_max_crossing_pairs")
        fin_cr = meta.get("ipc_crossing_pairs_final")
        if max_cr is None or fin_cr is None:
            raise IpcPhysicsError(f"{context_label} failed certification: crossing telemetry missing (None)")
        if int(max_cr) != 0 or int(fin_cr) != 0:
            raise IpcPhysicsError(
                f"{context_label} failed certification: crossings detected (peak={max_cr}, final={fin_cr})"
            )
    return True


def inspect_modifier_mapping(obj, scene=None, modifier_kind="AUTO"):
    """Return a structured preflight mapping (mapped / approximated / unsupported) for Cloth/Soft Body modifiers."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return None
    want = str(modifier_kind or "AUTO").upper()
    cloth_mod = next((m for m in obj.modifiers if m.type == "CLOTH"), None)
    soft_mod = next((m for m in obj.modifiers if m.type == "SOFT_BODY"), None)
    mod = cloth_mod if want == "CLOTH" else (soft_mod if want == "SOFT_BODY" else (cloth_mod or soft_mod))
    if mod is None:
        return None

    mapped, approx, unsupported = [], [], []
    pc = mod.point_cache
    start_f = int(getattr(pc, "frame_start", getattr(scene, "frame_start", 1) if scene else 1))
    end_f = int(getattr(pc, "frame_end", start_f + 23))
    mapped.append(f"frame_range ({start_f}-{end_f})")

    # Check if any generative modifier sits above the physics modifier.
    gen_above = []
    for m in obj.modifiers:
        if m == mod:
            break
        if getattr(m, "show_viewport", True) and m.type in ("SUBSURF", "MIRROR", "SOLIDIFY", "ARRAY", "BEVEL", "BOOLEAN", "REMESH"):
            gen_above.append(m.name)
    if gen_above:
        unsupported.append(f"pre_modifier_topology_change ({', '.join(gen_above)})")

    if mod.type == "CLOTH":
        s = mod.settings
        cs = mod.collision_settings
        mapped.extend(["mass", "air_damping", "tension_stiffness", "shear_stiffness", "bending_stiffness", "shrink_min"])
        if getattr(s, "vertex_group_mass", ""):
            mapped.append(f"pin_group ({s.vertex_group_mass})")
        if getattr(s, "use_pressure", False):
            mapped.append("pressure (SIM_mass_spring SI conversion)")
        if getattr(s, "use_sewing_springs", False):
            mapped.append("sewing_springs")
        if getattr(cs, "use_collision", True):
            mapped.extend(["collision_friction", "collision_distance"])
        if getattr(cs, "use_self_collision", True):
            mapped.append("self_collision (exact IPC barrier)")
        else:
            approx.append("self_collision=OFF (IPC always enforces exact non-intersection)")
        if float(getattr(s, "compression_stiffness", 15.0)) != float(getattr(s, "tension_stiffness", 15.0)):
            approx.append("compression_stiffness (isotropic tension/compression)")
        if getattr(s, "vertex_group_shrink", ""):
            unsupported.append(f"vertex_group_shrink ({s.vertex_group_shrink})")
    else:
        sb = mod.settings
        mapped.extend(["mass", "pull", "friction", "damping", "bend"])
        if getattr(sb, "use_goal", False) and getattr(sb, "vertex_group_goal", ""):
            mapped.append(f"goal_group ({sb.vertex_group_goal})")
        if float(getattr(sb, "push", 0.5)) != float(getattr(sb, "pull", 0.5)):
            approx.append("push (approximated via Finite-Cell Poisson/Young modulus)")
        if float(getattr(sb, "aero", 0.0)) > 0.0:
            approx.append("aero (mapped to air drag)")

    if scene is not None:
        other_fields = [
            getattr(o.field, "type", "")
            for o in scene.objects
            if getattr(o, "field", None) and getattr(o.field, "type", "NONE") not in ("NONE", "WIND")
            and abs(float(getattr(o.field, "strength", 0.0))) > 1e-6
        ]
        if other_fields:
            unsupported.append(f"force_fields ({', '.join(sorted(set(other_fields)))})")

    return {
        "modifier_name": mod.name,
        "modifier_type": mod.type,
        "frame_start": start_f,
        "frame_end": end_f,
        "mapped": mapped,
        "approximated": approx,
        "unsupported": unsupported,
    }


def bake_blender_modifier_ipc(
    obj,
    scene,
    *,
    modifier_kind="AUTO",
    frames=None,
    compute_backend="AUTO",
    bake_mode="MODIFIER_CACHE",
    cache_dir=None,
    track_id=None,
    view_layer=None,
    go_on=None,
    go_on_flag=None,
    progress_cb=None,
    resolver=None,
):
    """Drop-in Exact IPC baker reading an object's existing Blender Cloth or Soft Body modifier settings."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("Modifier IPC bake requires a MESH object")

    want = str(modifier_kind or "AUTO").upper()
    cloth_mod = next((m for m in obj.modifiers if m.type == "CLOTH"), None)
    soft_mod = next((m for m in obj.modifiers if m.type == "SOFT_BODY"), None)
    if want == "CLOTH":
        mod, role = cloth_mod, "CLOTH"
    elif want == "SOFT_BODY":
        mod, role = soft_mod, "SOFT_BODY"
    else:
        mod = cloth_mod or soft_mod
        role = "CLOTH" if mod is cloth_mod else "SOFT_BODY"
    if mod is None:
        raise ValueError(f"Object {obj.name!r} has no matching Blender Cloth or Soft Body modifier ({want})")

    mapping_report = inspect_modifier_mapping(obj, scene, modifier_kind=role)
    pc = mod.point_cache
    start_f = int(getattr(pc, "frame_start", getattr(scene, "frame_start", 1) if scene else 1))
    end_f = int(getattr(pc, "frame_end", start_f + 23))
    n_frames = int(frames) if frames is not None else max(1, min(240, end_f - start_f + 1))

    # Respect scene.use_gravity and scene.gravity vector + modifier effector_weights.
    if scene is not None and bool(getattr(scene, "use_gravity", True)):
        g_raw = getattr(scene, "gravity", (0.0, 0.0, -9.80665))
        base_grav = np.array([float(g_raw[0]), float(g_raw[1]), float(g_raw[2])], dtype=np.float64)
    else:
        base_grav = np.zeros(3, dtype=np.float64)
    scene_wind = _detect_scene_wind(scene)

    if role == "CLOTH":
        s = mod.settings
        cs = mod.collision_settings
        ew = getattr(s, "effector_weights", None)
        ew_all = float(getattr(ew, "all", 1.0)) if ew is not None else 1.0
        ew_grav = float(getattr(ew, "gravity", 1.0)) if ew is not None else 1.0
        ew_wind = float(getattr(ew, "wind", 1.0)) if ew is not None else 1.0
        grav_vec = tuple((base_grav * ew_all * ew_grav).tolist())
        eff_wind = scene_wind * ew_all * ew_wind
        wind_mag = float(np.linalg.norm(eff_wind))
        wind_dir = tuple((eff_wind / wind_mag).tolist()) if wind_mag > 1e-6 else (0.0, 1.0, 0.0)

        pin_group = str(getattr(s, "vertex_group_mass", "") or "")
        use_col = bool(getattr(cs, "use_collision", True))
        col_coll = getattr(cs, "collection", None)
        colliders = _discover_modifier_colliders(obj, scene, col_coll) if use_col else []
        p_pa, g_pa = translate_blender_cloth_pressure(s)

        bend_v = float(getattr(s, "bending_stiffness", 0.5))
        tens_v = float(getattr(s, "tension_stiffness", 15.0))
        shear_v = float(getattr(s, "shear_stiffness", 5.0))
        if bend_v >= 80.0:
            fab_key = "MEASURED_LEATHER"
        elif bend_v >= 8.0 and tens_v >= 30.0:
            fab_key = "MEASURED_DENIM"
        elif bend_v <= 0.12 and tens_v <= 10.0:
            fab_key = "MEASURED_SILK"
        elif bend_v <= 0.20:
            fab_key = "MEASURED_JERSEY"
        else:
            fab_key = "MEASURED_COTTON"

        # Translate Blender Cloth mass (kg per vertex -> estimated areal density kg/m^2), friction & self thickness.
        fab_ov = {}
        try:
            mesh_area = sum(float(p.area) for p in obj.data.polygons)
            nv = max(1, len(obj.data.vertices))
            if mesh_area > 1e-6:
                v_mass = float(getattr(s, "mass", 0.3))
                # Blender default mass=0.3 kg/vert is a coarse heuristic; scale relative to 0.3 around preset density.
                base_d = float(MEASURED_IPC_FABRICS[fab_key]["density"])
                fab_ov["density"] = max(0.03, min(3.0, base_d * (v_mass / 0.3)))
        except Exception:
            pass
        col_fric = float(getattr(cs, "friction", 5.0))
        fab_ov["friction"] = max(0.02, min(1.2, col_fric * 0.05))
        self_dist = float(getattr(cs, "self_distance_min", 0.015))
        if self_dist > 0.0:
            fab_ov["thickness"] = max(0.0002, min(0.01, self_dist * 0.2))
        if shear_v > 0.0:
            fab_ov["shear"] = max(2.0, min(3000.0, shear_v * 10.0))

        body_thick_mm = max(0.5, min(25.0, float(getattr(cs, "distance_min", 0.015)) * 1000.0))
        shrink_min = float(getattr(s, "shrink_min", 0.0))
        sew_stiff = max(40.0, float(getattr(s, "sewing_force_max", 0.0)) * 50.0) if bool(getattr(s, "use_sewing_springs", False)) else 400.0

        res = run_ipc_deformable_simulation(
            obj, scene,
            role="CLOTH",
            colliders=colliders,
            pin_group=pin_group,
            fabric_preset=fab_key,
            fabric_overrides=fab_ov,
            pressure_pa=p_pa,
            gas_stiffness_pa=g_pa,
            frames=n_frames,
            start_frame=start_f,
            gravity_vec=grav_vec,
            air_damping=float(getattr(s, "air_damping", 1.0)) * 0.12,
            wind_strength=wind_mag,
            wind_dir=wind_dir,
            body_thickness_mm=body_thick_mm,
            stitch_stiffness=sew_stiff,
            shrink_factor=shrink_min,
            bake_mode=bake_mode,
            has_floor="OFF" if colliders else "AUTO",
            cache_dir=cache_dir,
            compute_backend=compute_backend,
            track_id=track_id,
            view_layer=view_layer,
            solver_routing_reason="BAKE_MODIFIER_CLOTH -> IPC_EXACT",
            go_on=go_on,
            go_on_flag=go_on_flag,
            progress_cb=progress_cb,
            modifier_ref=mod,
        )
        res["modifier_mapping"] = mapping_report
        return res

    sb = mod.settings
    ew = getattr(sb, "effector_weights", None)
    ew_all = float(getattr(ew, "all", 1.0)) if ew is not None else 1.0
    ew_grav = float(getattr(ew, "gravity", 1.0)) if ew is not None else 1.0
    ew_wind = float(getattr(ew, "wind", 1.0)) if ew is not None else 1.0
    grav_vec = tuple((base_grav * ew_all * ew_grav).tolist())
    eff_wind = scene_wind * ew_all * ew_wind
    wind_mag = float(np.linalg.norm(eff_wind))
    wind_dir = tuple((eff_wind / wind_mag).tolist()) if wind_mag > 1e-6 else (0.0, 1.0, 0.0)

    col_coll = getattr(sb, "collision_collection", None)
    colliders = _discover_modifier_colliders(obj, scene, col_coll)
    pin_group = str(getattr(sb, "vertex_group_goal", "") or "") if bool(getattr(sb, "use_goal", False)) else ""
    pull = float(getattr(sb, "pull", 0.5))
    sb_preset = "BOUNCY_BALL" if pull >= 0.92 else ("SQUISHY_RUBBER" if pull >= 0.7 else "GUMMY_BEAR")
    sb_ov = {
        "friction": max(0.05, min(1.2, float(getattr(sb, "friction", 0.5)) * 0.1)),
        "damping": max(0.001, min(0.08, float(getattr(sb, "damping", 0.5)) * 0.015)),
        "drag": max(0.0, min(5.0, float(getattr(sb, "aero", 0.0)) * 0.05 + 0.1)),
    }
    goal_stiff = max(50.0, float(getattr(sb, "goal_spring", 0.5)) * 1200.0)
    res = run_ipc_deformable_simulation(
        obj, scene,
        role="SOFT_BODY",
        colliders=colliders,
        pin_group=pin_group,
        soft_attach=bool(pin_group),
        attach_stiffness=goal_stiff,
        soft_body_preset=sb_preset,
        solid_overrides=sb_ov,
        frames=n_frames,
        start_frame=start_f,
        gravity_vec=grav_vec,
        wind_strength=wind_mag,
        wind_dir=wind_dir,
        bake_mode=bake_mode,
        has_floor="OFF" if colliders else "AUTO",
        cache_dir=cache_dir,
        compute_backend=compute_backend,
        track_id=track_id,
        view_layer=view_layer,
        solver_routing_reason="BAKE_MODIFIER_SOFT_BODY -> IPC_EXACT",
        go_on=go_on,
        go_on_flag=go_on_flag,
        progress_cb=progress_cb,
        modifier_ref=mod,
    )
    res["modifier_mapping"] = mapping_report
    return res


def inspect_ipc_physics(obj=None, *, scene=None, colliders=(), fabric_preset="COTTON_POPLIN", role="CLOTH"):
    """Read-only IPC readiness & comprehensive mesh/modifier/crossing pre-flight diagnostic report.

    Supports ``obj=None`` so agents can query hardware availability, per-solver devices
    (cloth/solid vs hair), and presets before creating geometry.
    """
    info = ipc_backend_info()
    # Keep raw local filesystem paths out of agent-facing payloads.
    public_info = {k: v for k, v in info.items() if k != "library_path"}
    out = {
        "read_only": True,
        "ipc_backend": public_info,
        "catalog": catalog_summary(),
    }
    if obj is not None and getattr(obj, "type", "") == "MESH" and getattr(obj, "data", None) is not None:
        topo = _mesh_topology_diagnostics(obj)
        verts, tris, _e, _le, _p, _pt, _sm, _dm, _bm, _sl = concat_coupled_cloth([obj], "", "", "", "", None)
        tris_a = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
        blockers = []
        if topo["singular_scale"]:
            blockers.append({"code": "SINGULAR_SCALE", "recovery": "Apply non-zero object scale"})
        if topo["negative_scale"]:
            blockers.append({"code": "NEGATIVE_SCALE", "recovery": "Winding auto-corrected; apply scale recommended"})
        diag = {
            "object": obj.name,
            "verts": int(len(verts)),
            "triangles": int(len(tris_a)),
            **topo,
            "has_cloth_modifier": any(m.type == "CLOTH" for m in obj.modifiers),
            "has_soft_body_modifier": any(m.type == "SOFT_BODY" for m in obj.modifiers),
            "hair_device": public_info.get("recommended_hair_device", "cpu"),
        }
        if "angelo_cloth_sweep_meta" in obj.data:
            from .studios.yarn_tailoring.cloth_sweep import inspect_cloth_sweep
            out["cloth_sweep"] = inspect_cloth_sweep(obj, scene=scene)
        if len(tris_a) > 0 and info["available"]:
            fab = resolve_ipc_fabric(fabric_preset)
            full_mask, vol, n_full = ipc_detect_solid_interior(verts, tris_a)
            init_cross = int(ipc_count_crossings(verts, tris_a))
            if init_cross > 0:
                blockers.append({
                    "code": "INITIAL_INTERSECTIONS",
                    "count": init_cross,
                    "recovery": "Resolve overlapping starting triangles before draping",
                })
            has_solid = bool(n_full > 0 and str(role or "CLOTH").upper() == "SOFT_BODY")
            unsup = cloth_gpu_unsupported_reason(fab, {"rest": verts, "triangle": tris_a})
            pred_dev, pred_reason = resolve_ipc_device(
                "AUTO", num_points=len(verts), has_solid=has_solid, gpu_unsupported_reason=unsup,
            )
            tangled_count = 0
            if colliders:
                try:
                    col_v, col_t, _cf, _cl = _extract_colliders_with_props(colliders)
                    if col_v is not None and col_t is not None and len(col_t) > 0:
                        with IpcClothSession(
                            rest=verts, triangle=tris_a, fabric=fab,
                            body=col_v, body_triangle=col_t, device="cpu", count_crossings=False,
                        ) as tmp_s:
                            tangled_count, _tmask = tmp_s.tangled_triangles()
                except Exception:
                    tangled_count = -1
            if tangled_count > 0:
                blockers.append({
                    "code": "TANGLED_WITH_COLLIDERS",
                    "count": int(tangled_count),
                    "recovery": "Increase clearance or refit garment outside collider before simulation",
                })
            if str(role or "CLOTH").upper() == "SOFT_BODY" and n_full == 0:
                blockers.append({
                    "code": "NO_SOLID_INTERIOR",
                    "recovery": "Close openings for volumetric soft-body or switch role to CLOTH",
                })
            diag.update({
                "initial_self_crossings": init_cross,
                "tangled_with_colliders": int(tangled_count),
                "recommended_subdivisions": int(ipc_recommended_subdivisions(verts, tris_a, fab)),
                "is_volumetric_solid": bool(n_full > 0),
                "solid_interior_faces": int(n_full),
                "solid_volume_m3": round(float(vol), 6),
                "predicted_device": pred_dev,
                "predicted_device_reason": pred_reason or f"SELECTED_{pred_dev.upper()}",
            })
        mod_map = inspect_modifier_mapping(obj, scene=scene)
        if mod_map is not None:
            diag["active_modifier_mapping"] = mod_map
        diag["blockers"] = blockers
        diag["ready"] = bool(info["available"] and not any(b["code"] in ("SINGULAR_SCALE", "INITIAL_INTERSECTIONS") for b in blockers))
        out["mesh_diagnostics"] = diag
    return out
