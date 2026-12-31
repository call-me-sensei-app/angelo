# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stateless Blender compute operations for ``server_worker`` (scene program, cloth, blockout, rig, hair)."""

import base64
from pathlib import Path

from .server_worker_session import (
    OBSERVATION_SESSION_ID,
    _collect_confined_images,
    confine_input_path,
    confine_output_path,
    first_live_window,
    vet_glb_file,
    vet_opened_blend,
)


def _export_ext(fmt, default="glb"):
    from . import worker_export
    key = {"STP": "STEP", "IGS": "IGES"}.get(str(fmt or "").upper(), str(fmt or "").upper())
    return worker_export.FORMAT_EXTENSIONS.get(key, f".{default}").lstrip(".")


def load_input_blend_if_any(bpy, payload, job_dir, allowed_roots):
    blend_b64 = payload.get("blend_b64")
    if blend_b64:
        raw = base64.b64decode(str(blend_b64).encode("ascii"))
        tmp_blend = confine_output_path("_input_scene.blend", job_dir, "_input_scene.blend")
        tmp_blend.write_bytes(raw)
        res = bpy.ops.wm.open_mainfile(filepath=str(tmp_blend), load_ui=False, use_scripts=False)
        if "FINISHED" not in res:
            raise RuntimeError("Failed to open inline base64 .blend payload")
        vet_opened_blend(bpy, job_dir, allowed_roots)
        return
    in_path = confine_input_path(payload.get("input_blend"), job_dir, allowed_roots)
    if in_path is not None:
        res = bpy.ops.wm.open_mainfile(filepath=str(in_path), load_ui=False, use_scripts=False)
        if "FINISHED" not in res:
            raise RuntimeError(f"Failed to open input .blend: {in_path}")
        vet_opened_blend(bpy, job_dir, allowed_roots)


def export_scene_file(bpy, fmt, out_path, *, selection_only=False, warnings_out=None):
    from . import worker_export
    fmt_u = {"STP": "STEP", "IGS": "IGES"}.get(str(fmt or "NONE").upper(), str(fmt or "NONE").upper())
    if fmt_u in {"NONE", ""}:
        return ""
    sel = bool(selection_only)
    res = None
    if fmt_u == "BLEND":
        if sel:
            raise ValueError("selection_only is not supported for BLEND export (saves the whole .blend file)")
        res = bpy.ops.wm.save_as_mainfile(
            filepath=str(out_path), check_existing=False, relative_remap=False, copy=True,
        )
    else:
        from .engine_export_state import suppress_camera_flatten
        with suppress_camera_flatten():
            if fmt_u in {"GLB", "GLTF"}:
                g_fmt = "GLTF_SEPARATE" if (fmt_u == "GLTF" and str(out_path).lower().endswith(".gltf")) else "GLB"
                apply_mods, sk_objs, all_mods = worker_export._analyze_export_modifiers_and_shape_keys(
                    bpy, fmt_u, selection_only=sel,
                )
                res = bpy.ops.export_scene.gltf(
                    filepath=str(out_path), export_format=g_fmt, use_selection=sel, export_apply=apply_mods,
                )
                worker_export._append_shape_key_warning(apply_mods, sk_objs, all_mods, "export_apply", warnings_out)
            elif fmt_u in {"USD", "USDC", "USDA", "USDZ"}:
                res = bpy.ops.wm.usd_export(filepath=str(out_path), selected_objects_only=sel)
            elif fmt_u == "ABC":
                res = bpy.ops.wm.alembic_export(filepath=str(out_path), selected=sel)
            elif fmt_u == "FBX":
                if not hasattr(bpy.types, "EXPORT_SCENE_OT_fbx"):
                    import addon_utils
                    addon_utils.enable("io_scene_fbx", default_set=False, persistent=False)
                apply_mods, sk_objs, all_mods = worker_export._analyze_export_modifiers_and_shape_keys(
                    bpy, fmt_u, selection_only=sel,
                )
                res = bpy.ops.export_scene.fbx(
                    filepath=str(out_path), check_existing=False, use_selection=sel, use_mesh_modifiers=apply_mods,
                )
                worker_export._append_shape_key_warning(apply_mods, sk_objs, all_mods, "use_mesh_modifiers", warnings_out)
            elif fmt_u == "OBJ":
                res = bpy.ops.wm.obj_export(filepath=str(out_path), export_selected_objects=sel, apply_modifiers=True)
            elif fmt_u == "STL":
                res = bpy.ops.wm.stl_export(filepath=str(out_path), export_selected_objects=sel, apply_modifiers=True)
            elif fmt_u == "PLY":
                res = bpy.ops.wm.ply_export(filepath=str(out_path), export_selected_objects=sel, apply_modifiers=True)
            elif fmt_u in {"3MF", "DAE", "DXF", "X3D", "PMX", "VRM", "VRM0", "VRMA"}:
                from . import worker_export
                worker_export._run_extra_export(first_live_window(bpy), fmt_u, out_path, selection_only=sel)
            elif fmt_u in {"STEP", "IGES", "3DM"}:
                from . import worker_export
                worker_export._run_cad_export(bpy, first_live_window(bpy), fmt_u, out_path, selection_only=sel)
            else:
                raise ValueError(f"Unsupported export format: {fmt_u!r}")
    if isinstance(res, set) and "FINISHED" not in res:
        raise RuntimeError(f"Blender {fmt_u} export did not finish cleanly: {sorted(res)}")
    out_p = Path(out_path)
    if not out_p.is_file() or out_p.stat().st_size <= 0:
        raise RuntimeError(f"Blender {fmt_u} export produced no file at {out_p.name}")
    return str(out_p)


def enforce_cpu_cycles(bpy, environ=None):
    """Force Cycles onto CPU and disable GPU compute backends when ``ANGELO_CPU_ONLY=1``."""
    import os
    env = os.environ if environ is None else environ
    if str(env.get("ANGELO_CPU_ONLY") or "").strip().lower() not in {"1", "true", "yes"}:
        return
    try:
        scene = getattr(getattr(bpy, "context", None), "scene", None)
        cycles = getattr(scene, "cycles", None)
        if cycles is not None and hasattr(cycles, "device"):
            cycles.device = "CPU"
    except Exception:  # noqa: BLE001
        pass
    try:
        prefs = getattr(getattr(bpy, "context", None), "preferences", None)
        addons = getattr(prefs, "addons", None)
        cyc_addon = addons.get("cycles") if addons is not None else None
        cprefs = getattr(cyc_addon, "preferences", None)
        if cprefs is not None and hasattr(cprefs, "compute_device_type"):
            cprefs.compute_device_type = "NONE"
    except Exception:  # noqa: BLE001
        pass


def ensure_cycles_enabled(bpy):
    if not hasattr(bpy.context.scene, "cycles"):
        try:
            import addon_utils
            addon_utils.enable("cycles", default_set=False, persistent=False)
        except Exception:  # noqa: BLE001
            pass
    enforce_cpu_cycles(bpy)


def create_mesh_object(bpy, scene, spec, default_name):
    name = str(spec.get("name") or default_name)
    mesh = bpy.data.meshes.new(name + "_Mesh")
    mesh.from_pydata(spec["vertices"], [], spec["faces"])
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    pin_indices = spec.get("pin_indices") or ()
    if pin_indices:
        vg = obj.vertex_groups.new(name="AngeloPin")
        vg.add([int(i) for i in pin_indices], 1.0, "REPLACE")
        return obj, vg.name
    return obj, ""


def import_glb_meshes(bpy, glb_path):
    from . import gltf_morph
    vet_glb_file(glb_path)
    before = set(bpy.data.objects)
    res = bpy.ops.import_scene.gltf(filepath=str(glb_path), **gltf_morph.import_options(glb_path))
    if "FINISHED" not in res:
        raise RuntimeError(f"Failed to import glTF/GLB: {glb_path}")
    return [o for o in bpy.data.objects if o not in before and o.type == "MESH"]


def op_scene_program(bpy, window, payload, job_dir, allowed_roots):
    from . import native_programs, program_context
    load_input_blend_if_any(bpy, payload, job_dir, allowed_roots)
    prog = dict(payload.get("program") or {})
    if "operations" not in prog:
        raise ValueError("scene_program payload requires program.operations")
    if str(prog.get("mode") or "APPLY").upper() != "APPLY":
        raise ValueError("scene_program on headless server only supports mode='APPLY'")
    prog["mode"] = "APPLY"
    prog.setdefault("read_set", [])
    prog.setdefault("write_set", [])
    job = native_programs.begin(window, "angelo_scene_program", prog)
    committed = []

    def _direct_commit():
        program_context.settle(window)
        committed.append(native_programs.commit_job(job.id, window))

    while not job.ready_to_commit and not job.closed:
        try: job.poll(commit_if_ready=_direct_commit, yield_budget=30.0)
        except TypeError: job.poll()
    if committed: result = committed[0]
    elif job.closed:
        res = dict(job.result or {"success": False, "error": "Program closed before commit"})
        res.setdefault("success", False); return res
    else:
        program_context.settle(window)
        result = native_programs.commit_job(job.id, window)
    commit_ok = (
        isinstance(result, dict)
        and result.get("success") is not False
        and result.get("ok") is not False
        and not result.get("error")
    )
    export_fmt = str(payload.get("export_format") or "NONE").upper()
    exported_path = ""
    if commit_ok and export_fmt not in {"NONE", ""}:
        out_p = confine_output_path(payload.get("output_path"), job_dir, f"scene_output.{_export_ext(export_fmt)}")
        exported_path = export_scene_file(bpy, export_fmt, out_p)
    objects = [
        {"name": obj.name, "type": obj.type,
         "vertices": len(obj.data.vertices) if obj.type == "MESH" and obj.data else 0}
        for obj in bpy.context.scene.objects
    ]
    if not commit_ok:
        err = (result.get("error") if isinstance(result, dict) else None) or "scene_program commit failed"
        return {
            "success": False, "error": str(err), "program_result": result,
            "exported_path": "", "scene_objects": objects,
        }
    out = {"program_result": result, "exported_path": exported_path, "scene_objects": objects}
    if (prog.get("post") and not prog.get("rollback") and not payload.get("_skip_post")
            and isinstance(result, dict) and result.get("status") == "committed"):
        from . import post_review, program_run
        from .references import ReferenceStore
        obs_dir = Path(job_dir).resolve() / "_obs"
        obs_dir.mkdir(parents=True, exist_ok=True)
        store = ReferenceStore(str(obs_dir), OBSERVATION_SESSION_ID)
        out["post"] = post_review.run_post(
            prog["post"],
            window=window,
            workspace_root=str(job_dir),
            references=store,
            alias_map=program_run.extract_created_aliases(result),
        )
        obs_roots = [Path(job_dir).resolve(), Path(store.directory).resolve()]
        out = _collect_confined_images(out, store, obs_roots)
    return out


def op_cloth_sim(bpy, payload, job_dir, allowed_roots):
    from . import deformable_solver_ops
    load_input_blend_if_any(bpy, payload, job_dir, allowed_roots)
    scene = bpy.context.scene
    colliders = []
    pin_group = str(payload.get("pin_group") or "")
    if payload.get("cloth_mesh"):
        target, auto_pin = create_mesh_object(bpy, scene, payload["cloth_mesh"], "AngeloCloth")
        if not pin_group and auto_pin:
            pin_group = auto_pin
        for idx, c_spec in enumerate(payload.get("colliders") or ()):
            colliders.append(create_mesh_object(bpy, scene, c_spec, f"Collider_{idx}")[0])
    else:
        target_name = str(payload.get("target_name") or "")
        target = scene.objects.get(target_name) if target_name else next(
            (o for o in scene.objects if o.type == "MESH"), None
        )
        if target is None or target.type != "MESH":
            raise ValueError("cloth_sim requires target_name in loaded scene or cloth_mesh payload")
        for cname in payload.get("collider_names") or ():
            co = scene.objects.get(str(cname))
            if co is not None and co.type == "MESH" and co != target:
                colliders.append(co)
    cache_dir = confine_output_path("_cloth_cache", job_dir, "_cloth_cache")
    frames = int(payload.get("frames") or 12)
    substeps = int(payload.get("substeps") or 4)
    iterations = int(payload.get("iterations") or 40)
    if not (1 <= frames <= 240):
        raise ValueError(f"cloth_sim frames must be in [1, 240], got {frames}")
    if not (1 <= substeps <= 16):
        raise ValueError(f"cloth_sim substeps must be in [1, 16], got {substeps}")
    if not (1 <= iterations <= 200):
        raise ValueError(f"cloth_sim iterations must be in [1, 200], got {iterations}")
    res = deformable_solver_ops.run_deformable_simulation(
        target, scene,
        role=str(payload.get("role") or "CLOTH"),
        colliders=colliders, pin_group=pin_group,
        fabric_preset=str(payload.get("fabric_preset") or "COTTON_POPLIN"),
        soft_body_preset=str(payload.get("soft_body_preset") or "SQUISHY_RUBBER"),
        frames=frames, substeps=substeps, iterations=iterations,
        self_collision=bool(payload.get("self_collision", True)),
        enable_dat=bool(payload.get("enable_dat", True)),
        wind_strength=float(payload.get("wind_strength") or 0.0),
        wind_dir=tuple(payload.get("wind_dir") or (0.0, 1.0, 0.0)),
        bake_mode=str(payload.get("bake_mode") or "APPLY_FRAME"),
        cache_dir=str(cache_dir),
        compute_backend=str(payload.get("compute_backend") or "AUTO"),
    )
    export_fmt = str(payload.get("export_format") or "NONE").upper()
    exported_path = ""
    if export_fmt not in {"NONE", ""}:
        out_p = confine_output_path(payload.get("output_path"), job_dir, f"cloth_sim.{_export_ext(export_fmt)}")
        exported_path = export_scene_file(bpy, export_fmt, out_p)
    out = dict(res)
    out["exported_path"] = exported_path
    if payload.get("return_vertices"):
        mw = target.matrix_world
        out["vertices"] = [[round(c, 6) for c in (mw @ v.co)] for v in target.data.vertices]
    return out


def op_blockout_render(bpy, payload, job_dir, allowed_roots):
    from . import blockout_video_ops
    ensure_cycles_enabled(bpy)
    load_input_blend_if_any(bpy, payload, job_dir, allowed_roots)
    req = dict(payload)
    req.pop("frame_store_dir", None)
    out_dir = confine_output_path(req.get("output_dir"), job_dir, "blockout_guides")
    req["output_dir"] = str(out_dir)
    return blockout_video_ops.render_blockout_video(bpy.context.scene, bpy.context.view_layer, req)


def op_batch_rig_export(bpy, payload, job_dir, allowed_roots):
    load_input_blend_if_any(bpy, payload, job_dir, allowed_roots)
    scene = bpy.context.scene
    arm_name = str(payload.get("armature") or "")
    mesh_names = list(payload.get("meshes") or ())
    if arm_name and mesh_names:
        arm_obj = scene.objects.get(arm_name)
        if arm_obj is None or arm_obj.type != "ARMATURE":
            raise ValueError(f"Armature {arm_name!r} not found")
        bpy.ops.object.select_all(action="DESELECT")
        for mn in mesh_names:
            mo = scene.objects.get(str(mn))
            if mo is None or mo.type != "MESH":
                raise ValueError(f"Mesh {mn!r} not found")
            mo.select_set(True)
        arm_obj.select_set(True)
        bpy.context.view_layer.objects.active = arm_obj
        bind_mode = str(payload.get("bind_mode") or "ARMATURE_AUTO").upper()
        if bind_mode == "GEODESIC_VOXEL":
            from . import skin_voxel_ops
            for mn in mesh_names:
                skin_voxel_ops.bind_geodesic_voxel_weights(scene.objects.get(str(mn)), arm_obj)
        else:
            bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    fmt = str(payload.get("export_format") or "GLB").upper()
    out_p = confine_output_path(payload.get("output_path"), job_dir, f"rig_export.{_export_ext(fmt)}")
    return {"exported_path": export_scene_file(bpy, fmt, out_p), "export_format": fmt, "objects": len(scene.objects)}


def _render_mesh_hair_preview(bpy, scene, focus_obj, out_png, width=640, height=640, samples=24, *,
                              preserve_scene=False):
    ensure_cycles_enabled(bpy)
    from mathutils import Vector
    saved = None
    if preserve_scene:
        saved = {
            "camera": scene.camera, "world": scene.world, "engine": scene.render.engine,
            "res_x": scene.render.resolution_x, "res_y": scene.render.resolution_y,
            "res_pct": scene.render.resolution_percentage, "filepath": scene.render.filepath,
            "view_transform": scene.view_settings.view_transform,
        }
    deps = bpy.context.evaluated_depsgraph_get()
    eval_obj = focus_obj.evaluated_get(deps)
    corners = [eval_obj.matrix_world @ Vector(c) for c in eval_obj.bound_box] if eval_obj.bound_box else [Vector((0, 0, 0.2))]
    bmin = Vector((min(v.x for v in corners), min(v.y for v in corners), min(v.z for v in corners)))
    bmax = Vector((max(v.x for v in corners), max(v.y for v in corners), max(v.z for v in corners)))
    ctr, diag = 0.5 * (bmin + bmax), max(0.25, (bmax - bmin).length)

    temp_world = None
    if preserve_scene or scene.world is None:
        temp_world = bpy.data.worlds.new("_SrvHairPreviewWorld")
        temp_world.use_nodes = True
        scene.world = temp_world
    elif scene.world.node_tree is None:
        scene.world.use_nodes = True
    bg = next((n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND"), None)
    if bg is not None:
        bg.inputs["Color"].default_value = (0.045, 0.05, 0.065, 1.0)
        bg.inputs["Strength"].default_value = 0.75

    e_scale = max(0.08, diag * diag)
    temp_objs = []
    for lname, off, base_e in (
        ("_SrvHairKey", Vector((0.85, -1.65, 0.90)) * diag, 34.0),
        ("_SrvHairFill", Vector((-1.20, -1.15, 0.45)) * diag, 14.0),
        ("_SrvHairRim", Vector((0.20, 1.35, 0.95)) * diag, 42.0),
    ):
        ld = bpy.data.lights.new(lname, type="AREA")
        ld.energy, ld.size = base_e * e_scale, max(0.35, diag * 0.9)
        lo = bpy.data.objects.new(lname, ld)
        lo.location = ctr + off
        lo.rotation_euler = (ctr - lo.location).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(lo)
        temp_objs.append(lo)

    cam_d = bpy.data.cameras.new("_SrvHairCam")
    cam_d.lens = 55.0
    cam_o = bpy.data.objects.new("_SrvHairCam", cam_d)
    cam_o.location = ctr + Vector((0.35, -1.65, 0.12)) * diag
    cam_o.rotation_euler = (ctr - cam_o.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(cam_o)
    scene.camera = cam_o
    temp_objs.append(cam_o)

    scene.render.engine = "CYCLES"
    scene.cycles.samples = max(4, min(128, int(samples)))
    scene.cycles.use_denoising = True
    scene.cycles.transparent_max_bounces = 12
    scene.view_settings.view_transform = "AgX"
    scene.render.resolution_x = max(64, min(2048, int(width)))
    scene.render.resolution_y = max(64, min(2048, int(height)))
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(out_png)
    try:
        bpy.ops.render.render(write_still=True)
    finally:
        scene.camera = saved["camera"] if saved is not None else None
        if saved is not None:
            scene.world = saved["world"]
            scene.render.engine = saved["engine"]
            scene.render.resolution_x = saved["res_x"]
            scene.render.resolution_y = saved["res_y"]
            scene.render.resolution_percentage = saved["res_pct"]
            scene.render.filepath = saved["filepath"]
            scene.view_settings.view_transform = saved["view_transform"]
        if temp_world is not None and temp_world.users == 0:
            bpy.data.worlds.remove(temp_world)
        for to in temp_objs:
            data = to.data
            bpy.data.objects.remove(to, do_unlink=True)
            if data is not None and data.users == 0:
                for col in (bpy.data.cameras, bpy.data.lights):
                    if data.name in col:
                        col.remove(data)
                        break
    return str(out_png)


def op_mesh_to_hair(bpy, payload, job_dir, allowed_roots, *, preserve_scene=False):
    from . import action_catalog, mesh_to_hair_ops as m2h, v260_card_ctx
    from .v27_char_spec import MESH_TO_HAIR_SCHEMA
    load_input_blend_if_any(bpy, payload, job_dir, allowed_roots)
    scene, layer = bpy.context.scene, bpy.context.view_layer
    imported_hair, imported_scalp = [], []
    if payload.get("glb_b64"):
        tmp_glb = confine_output_path("_input_hair.glb", job_dir, "_input_hair.glb")
        tmp_glb.write_bytes(base64.b64decode(str(payload["glb_b64"]).encode("ascii")))
        imported_hair = import_glb_meshes(bpy, tmp_glb)
    elif payload.get("input_glb"):
        imported_hair = import_glb_meshes(bpy, confine_input_path(payload["input_glb"], job_dir, allowed_roots))
    elif payload.get("hair_mesh"):
        imported_hair = [create_mesh_object(bpy, scene, payload["hair_mesh"], "AngeloInputHair")[0]]
    if payload.get("scalp_glb_b64"):
        tmp_s = confine_output_path("_input_scalp.glb", job_dir, "_input_scalp.glb")
        tmp_s.write_bytes(base64.b64decode(str(payload["scalp_glb_b64"]).encode("ascii")))
        imported_scalp = import_glb_meshes(bpy, tmp_s)
    elif payload.get("scalp_glb"):
        imported_scalp = import_glb_meshes(bpy, confine_input_path(payload["scalp_glb"], job_dir, allowed_roots))
    elif payload.get("scalp_mesh"):
        imported_scalp = [create_mesh_object(bpy, scene, payload["scalp_mesh"], "AngeloInputScalp")[0]]

    target_name = str(payload.get("target_name") or "")
    target = scene.objects.get(target_name) if target_name else None
    if target is None:
        if len(imported_hair) > 1 and not payload.get("scalp_object") and not imported_scalp:
            bpy.ops.object.select_all(action="DESELECT")
            for o in imported_hair:
                o.select_set(True)
            layer.objects.active = imported_hair[0]
            bpy.ops.object.join()
            target = layer.objects.active
        elif imported_hair:
            target = imported_hair[0]
        else:
            target = next((o for o in scene.objects if o.type == "MESH" and o not in imported_scalp), None)
    if target is None or target.type != "MESH":
        raise ValueError("mesh_to_hair requires input_glb, glb_b64, input_blend, blend_b64, or hair_mesh")

    raw_params = dict(payload.get("parameters") or {})
    for k in MESH_TO_HAIR_SCHEMA["properties"]:
        if k in payload and k not in raw_params:
            raw_params[k] = payload[k]
    if not raw_params.get("scalp_object") and imported_scalp:
        raw_params["scalp_object"] = imported_scalp[0].name
        raw_params.setdefault("collision_object", imported_scalp[0].name)
    params = action_catalog.validate_operation({
        "kind": "mesh_to_hair_groom", "target": "obj:" + "0" * 32 + ":0", "parameters": raw_params,
    })["parameters"]
    res = m2h.apply_mesh_to_hair_groom(
        v260_card_ctx.LiveCardContext(scene, layer), target,
        {"kind": "mesh_to_hair_groom", "target": None, "parameters": params},
    )
    groom_name = res["mesh_to_hair"]["groom_name"]
    groom_obj = scene.objects.get(groom_name)
    preview_path = ""
    if bool(payload.get("render_preview", False)) and groom_obj is not None:
        prev_p = confine_output_path(payload.get("preview_path"), job_dir, f"{groom_name}_preview.png")
        preview_path = _render_mesh_hair_preview(
            bpy, scene, groom_obj, prev_p,
            width=int(payload.get("preview_width", 640)),
            height=int(payload.get("preview_height", 640)),
            samples=int(payload.get("preview_samples", 24)),
            preserve_scene=preserve_scene,
        )
    default_fmt = "GLB" if params["output_mode"] == "HAIR_CARDS" else "USDC"
    export_fmt = str(payload.get("export_format") or default_fmt).upper()
    exported_path = ""
    if export_fmt not in {"NONE", ""}:
        out_p = confine_output_path(payload.get("output_path"), job_dir, f"{groom_name}.{_export_ext(export_fmt, 'usdc')}")
        exported_path = export_scene_file(bpy, export_fmt, out_p)
    return {
        "mesh_to_hair": res["mesh_to_hair"], "exported_path": exported_path,
        "export_format": export_fmt, "preview_path": preview_path,
        "scene_objects": [{"name": o.name, "type": o.type} for o in scene.objects if not o.name.startswith("_SrvHair")],
    }
