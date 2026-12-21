# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless server compute ops for desktop 1-click offload: Bake Maps & Fluid Simulation (v3.1.0)."""

from pathlib import Path

from .server_worker_ops import (
    ensure_cycles_enabled,
    export_scene_file,
    load_input_blend_if_any,
)
from .server_worker_session import confine_output_path


def _relative_artifacts(job_dir, paths):
    root = Path(job_dir).resolve()
    rels = []
    for raw in paths:
        if not raw:
            continue
        p = Path(str(raw)).resolve()
        try:
            rel = p.relative_to(root).as_posix()
        except ValueError:
            continue
        if p.is_file() and rel not in rels:
            rels.append(rel)
    return rels


def op_bake_maps(bpy, payload, job_dir, allowed_roots):
    """Run Angelo texture-set baking headlessly on the server GPU/CPU and return confined artifacts."""
    from . import bake_maps_headless

    load_input_blend_if_any(bpy, payload, job_dir, allowed_roots)
    ensure_cycles_enabled(bpy)

    scene = bpy.context.scene
    layer = bpy.context.view_layer
    target_names = [str(n) for n in (payload.get("targets") or ()) if n]
    if target_names:
        bpy.ops.object.select_all(action="DESELECT")
        chosen = []
        for nm in target_names:
            ob = scene.objects.get(nm)
            if ob is not None and ob.type == "MESH":
                ob.select_set(True)
                chosen.append(ob)
        if chosen:
            layer.objects.active = chosen[0]
    elif not [o for o in bpy.context.selected_objects if o.type == "MESH"]:
        first_mesh = next((o for o in scene.objects if o.type == "MESH"), None)
        if first_mesh is not None:
            first_mesh.select_set(True)
            layer.objects.active = first_mesh

    out_dir = confine_output_path(payload.get("output_subdir") or "baked", job_dir, "baked")
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = bake_maps_headless.bake_headless(
        bpy.context,
        output=str(out_dir),
        resolution=int(payload.get("resolution", 2048)),
        resolution_y=int(payload.get("resolution_y", 0)),
        packing=str(payload.get("packing") or "GLTF"),
        maps=str(payload.get("maps") or ""),
        image_format=str(payload.get("format") or "PNG"),
        depth=str(payload.get("depth") or "AUTO"),
        samples=int(payload.get("samples", 0)),
        margin=int(payload.get("margin", 16)),
        use_selected_to_active=bool(payload.get("use_selected_to_active", False)),
        cage_object=str(payload.get("cage_object") or ""),
        extrusion=float(payload.get("extrusion", -1.0)),
        ray_distance=float(payload.get("ray_distance", -1.0)),
        create_material=bool(payload.get("create_material", True)),
        assign_material=bool(payload.get("assign_material", False)),
        atlas=bool(payload.get("atlas", False)),
        incremental=bool(payload.get("incremental", True)),
    )
    written = sorted(p for p in out_dir.rglob("*") if p.is_file() and not p.name.startswith("."))
    return {
        "ok": True,
        "targets": summary.get("targets", []),
        "materials": summary.get("materials", []),
        "entries": summary.get("entries", []),
        "artifacts": _relative_artifacts(job_dir, written),
        "output_dir": str(out_dir),
    }


def op_fluid_sim(bpy, payload, job_dir, allowed_roots):
    """Run Angelo GPU/C++ Smoke/Fire or Liquid simulation headlessly on server & export results."""
    from . import fluid_sim_ops as fl, v260_card_ctx

    load_input_blend_if_any(bpy, payload, job_dir, allowed_roots)
    scene = bpy.context.scene
    layer = bpy.context.view_layer
    ctx = v260_card_ctx.LiveCardContext(scene, layer)

    kind = str(payload.get("sim_kind") or "SMOKE_FIRE").upper()
    params = dict(payload.get("parameters") or {})
    written_files = []

    if kind == "LIQUID":
        liq_params = {
            "particle_count": int(params.get("particle_count", 512)),
            "frames": int(params.get("frames", 24)),
            "substeps": int(params.get("substeps", 2)),
            "rest_density": float(params.get("rest_density", 1000.0)),
            "viscosity": float(params.get("viscosity", 0.04)),
            "smoothing_radius": float(params.get("smoothing_radius", 0.24)),
            "domain_bounds": list(params.get("domain_bounds") or [-1.2, -1.2, 0.0, 1.2, 1.2, 2.4]),
            "collider_objects": list(params.get("collider_objects") or []),
            "coupled_rigid_objects": list(params.get("coupled_rigid_objects") or []),
            "surface_mesh": bool(params.get("surface_mesh", True)),
            "liquid_name": str(params.get("liquid_name") or "Angelo_Liquid"),
        }
        res = fl.apply_fluid_liquid_sim(ctx, {"kind": "fluid_liquid_sim", "target": None, "parameters": liq_params})
    else:
        vdb_path = None
        if bool(payload.get("export_vdb", True)):
            vdb_p = confine_output_path(payload.get("vdb_name") or "fluid/angelo_smoke_fire.vdb", job_dir, "fluid/angelo_smoke_fire.vdb")
            vdb_path = str(vdb_p)
        smoke_params = {
            "sim_mode": str(params.get("sim_mode") or "FIRE_AND_SMOKE"),
            "grid_res": int(params.get("grid_res", 32)),
            "domain_size_m": float(params.get("domain_size_m", 2.4)),
            "frames": int(params.get("frames", 24)),
            "buoyancy": float(params.get("buoyancy", 3.2)),
            "vorticity": float(params.get("vorticity", 1.4)),
            "fuel_rate": float(params.get("fuel_rate", 1.4)),
            "cooling_rate": float(params.get("cooling_rate", 0.25)),
            "emitter_pos": list(params.get("emitter_pos") or [0.0, 0.0, 0.35]),
            "emitter_radius": float(params.get("emitter_radius", 0.4)),
            "domain_name": str(params.get("domain_name") or "Angelo_SmokeFire"),
            "material_blackbody": bool(params.get("material_blackbody", True)),
            "vdb_export_path": vdb_path,
        }
        res = fl.apply_fluid_smoke_fire_sim(ctx, {"kind": "fluid_smoke_fire_sim", "target": None, "parameters": smoke_params})
        if vdb_path and Path(vdb_path).is_file():
            written_files.append(vdb_path)

    export_fmt = str(payload.get("export_format") or "BLEND").upper()
    exported = ""
    if export_fmt not in {"NONE", ""}:
        ext = {"BLEND": "blend", "GLB": "glb", "USD": "usdc", "USDC": "usdc", "ABC": "abc"}.get(export_fmt, "blend")
        out_p = confine_output_path(payload.get("output_path") or f"fluid/fluid_result.{ext}", job_dir, f"fluid/fluid_result.{ext}")
        exported = export_scene_file(bpy, export_fmt, out_p)
        if exported:
            written_files.append(exported)

    return {
        "ok": True,
        "sim_kind": kind,
        "sim_result": res,
        "exported_path": exported,
        "artifacts": _relative_artifacts(job_dir, written_files),
    }
