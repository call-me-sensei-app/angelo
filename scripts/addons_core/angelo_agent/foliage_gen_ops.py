# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Photo-to-Foliage 5-step job runner and real Angelo AI provider dispatch.

Worker threads NEVER touch ``bpy`` or register Blender timers; they post completion payloads to a
``queue.Queue`` drained on the main thread by an ``edit_tool_hold.guarded`` polling timer.
"""

import itertools
import json
from pathlib import Path
import queue
import threading
import time

import bpy

from . import edit_tool_hold, foliage_gen_build as gen_build, foliage_gen_spec as gen_spec
from . import foliage_library, foliage_system, live_windows, scatter_spec
from .ui_text import iface_, n_
from .foliage_gen_build import (  # noqa: F401
    ASSET_META_KEY,
    FLUTTER_MODIFIER,
    WIND_MASK_ATTR,
    attach_wind_flutter_modifier,
    build_foliage_lods,
    build_foliage_material,
    build_plant_object,
    build_stem_material,
    load_image_rgba,
)

RECEIPT_KEY = "angelo_foliage_receipt"
ALREADY_RUNNING = n_("A Photo-to-Foliage job is already running")
CANCELLED_BY_USER = n_("Cancelled by user")
SCENE_CHANGED = n_("Scene changed while generating foliage")
_JOB_LOCK = threading.Lock()
_JOB_COUNTER = itertools.count(1)
_ACTIVE_JOB_ID = [0]
_CANCELLED_JOBS = set()
_CANCEL_SIGNALS = {}
_RESULT_QUEUE = queue.Queue()
_CANCEL_SIGNAL = [None]
_POLL_REGISTERED = [False]
_JOB = {
    "running": False, "job_id": 0, "step": "", "step_index": -1, "timings": {}, "error": "",
    "result_object": "", "tris": 0, "height_m": 0.0, "width_m": 0.0,
    "asset_path": "", "thumb_path": "", "mode": "LOCAL", "receipt": {},
    "task_id": "", "task_ids": {}, "progress": 0,
}


def job_snapshot():
    with _JOB_LOCK:
        return dict(_JOB, timings=dict(_JOB["timings"]), receipt=dict(_JOB["receipt"]),
                    task_ids=dict(_JOB.get("task_ids") or {}))


def _set_job(job_id=None, **updates):
    with _JOB_LOCK:
        if job_id is not None and job_id != _ACTIVE_JOB_ID[0]:
            return False
        _JOB.update(updates)
        return True


def _is_job_stale(job_id):
    with _JOB_LOCK:
        return job_id != _ACTIVE_JOB_ID[0] or job_id in _CANCELLED_JOBS


def cancel_generation():
    """Cancel an in-flight AI Photo-to-Foliage job cleanly via its StopSignal."""
    with _JOB_LOCK:
        jid = _ACTIVE_JOB_ID[0]
        was_running = bool(_JOB["running"])
        sig = _CANCEL_SIGNALS.pop(jid, None) or _CANCEL_SIGNAL[0]
        _CANCEL_SIGNAL[0] = None
        if jid:
            _CANCELLED_JOBS.add(jid)
            if len(_CANCELLED_JOBS) > 256:
                _CANCELLED_JOBS.difference_update(sorted(_CANCELLED_JOBS)[:-128])
        if was_running or sig is not None:
            _JOB.update(running=False, step="CANCELLED", error=str(iface_(CANCELLED_BY_USER)))
    if sig is not None:
        try:
            sig.remote = True
        except Exception:
            pass
        try:
            sig.set()
        except Exception:
            pass
    _redraw_all()
    return bool(sig is not None or was_running)


def discover_providers():
    """Return ``(image_model_dict_or_None, mesh_model_dict_or_None)`` from Angelo's connected AI providers."""
    try:
        from . import connection_access, studio_state, ui
        records = ui.generation_connections()
        health = connection_access.generation_health()
        image_models = [m for m in studio_state.model_options("IMAGE", records, health)
                        if m.get("ready") and m.get("mode") != "magnific_api"]
        mesh_models = [m for m in studio_state.model_options("3D", records, health) if m.get("ready")]
    except Exception:
        return None, None
    img_pick = next((m for m in image_models if "nano-banana" in m.get("id", "") or "gemini-3" in m.get("id", "")), None)
    if img_pick is None:
        img_pick = next((m for m in image_models if "seedream" in m.get("id", "")), None)
    if img_pick is None:
        img_pick = next((m for m in image_models if "gpt-image" in m.get("id", "")), None)
    if img_pick is None and image_models:
        img_pick = image_models[0]
    mesh_pick = next((m for m in mesh_models if str(m.get("id", "")).startswith("meshy-t3")), None)
    if mesh_pick is None:
        mesh_pick = next((m for m in mesh_models if "P2-" in str(m.get("id", "")) or "tripo" in str(m.get("id", ""))), None)
    if mesh_pick is None and mesh_models:
        mesh_pick = mesh_models[0]
    return img_pick, mesh_pick


def _record_provider_event(job_id, kind, data):
    if not isinstance(data, dict):
        return
    with _JOB_LOCK:
        if job_id is not None and job_id != _ACTIVE_JOB_ID[0]:
            return
        tid = data.get("task_id")
        if tid:
            _JOB["task_id"] = str(tid)
            _JOB.setdefault("task_ids", {})[kind] = str(tid)
        prev_tid = data.get("preview_task_id")
        if prev_tid:
            _JOB.setdefault("task_ids", {})[f"{kind}_preview"] = str(prev_tid)
        if "progress" in data:
            try:
                _JOB["progress"] = int(data["progress"])
            except (ValueError, TypeError):
                pass


def _run_provider_job(kind, model_info, prompt, options, photo_path, out_dir, cancel, *, job_id=None, on_event=None):
    """Run one real Angelo Media Studio provider job (sync or async) using credential-scoped GenerationBinding."""
    from . import connection_access, studio_generation, studio_service_routes
    conn_id = model_info.get("connection")
    model_id = model_info.get("id")
    if not conn_id or not model_id:
        return None
    binding = connection_access.generation_binding(conn_id)
    studio_generation.require_route(kind, binding)
    asset = {"kind": kind, "model_id": model_id, "prompt": prompt}
    refs = [{"path": str(photo_path)}]
    work = studio_service_routes.start_work(asset, binding, options, refs, studio_generation.request_bytes)

    def emit(data):
        if job_id is not None:
            _record_provider_event(job_id, kind, data)
        if callable(on_event):
            on_event(data)

    try:
        if work is not None:
            result = work(out_dir, emit, cancel)
        else:
            result = studio_generation.generate(
                binding, model_id, prompt, dict(options), refs, out_dir, emit, cancel,
                studio_generation.request_bytes)
    except Exception as err:
        raise RuntimeError(binding.redact(str(err))[:300]) from None
    if isinstance(result, dict) and result.get("task_id"):
        emit({"task_id": result["task_id"]})
    files = result.get("files") or [] if isinstance(result, dict) else []
    if not files:
        return None
    candidate = out_dir / files[0]
    return candidate if candidate.is_file() else None


def _redraw_all():
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return
    for _win, area in live_windows.window_areas(wm):
        try:
            area.tag_redraw()
        except Exception:
            pass


def _has_ground_surface(context, exclude_obj):
    return any(o.type == "MESH" and o != exclude_obj and not o.hide_viewport for o in context.scene.objects)


def _finalize_on_main(context, plant_name, recipe, atlas_rgba, budget, seed, add_to_palette, add_lods,
                      save_asset, used_provider, timings, bud_glb=None, push_undo=False, job_id=None):
    """Run Steps 3-5 (Cutout, Build, Buds, LODs, Save Asset, Add to Palette) on Blender's main thread."""
    _set_job(job_id=job_id, step="CUTOUT", step_index=2, timings=timings)
    t2 = time.perf_counter()
    defringed = gen_spec.extract_alpha_and_defringe(atlas_rgba, bg_mode="AUTO")
    parts = gen_spec.segment_atlas_parts(defringed)
    pbr_maps = gen_spec.derive_pbr_maps(defringed)
    timings["CUTOUT"] = round(time.perf_counter() - t2, 2)

    _set_job(job_id=job_id, step="BUILD", step_index=3, timings=timings)
    t3 = time.perf_counter()
    assembled = gen_spec.assemble_botanical_plant(recipe, parts, budget=budget, seed=seed)
    mat = gen_build.build_foliage_material(plant_name, defringed, pbr_maps)
    stem_mat = gen_build.build_stem_material(plant_name, recipe.get("stem_color", (0.22, 0.38, 0.16)))
    has_ground = _has_ground_surface(context, None)
    hide_src = bool(add_to_palette and has_ground)
    plant_obj, meta, _ = gen_build.build_plant_object(
        context, plant_name, assembled, mat, stem_material=stem_mat,
        add_wind_flutter=False, save_asset=False, hide_source=hide_src)
    meta["shape"] = recipe.get("shape", "FLOWER")
    buds_attached = gen_build.attach_volumetric_buds(plant_obj, bud_glb, assembled["bud_anchors"], meta["height_m"])
    if buds_attached:
        meta["tris"] = sum(max(0, len(p.vertices) - 2) for p in plant_obj.data.polygons)
    lod_info = gen_build.build_foliage_lods(context, plant_obj) if add_lods else None
    if lod_info and lod_info.get("levels"):
        meta["lods"] = lod_info["levels"]
    plant_obj[ASSET_META_KEY] = json.dumps(meta, sort_keys=True)
    saved = foliage_library.save_plant_asset(plant_obj, meta, preview_rgba=defringed) if save_asset else {}
    asset_path = saved.get("blend_path", "")
    thumb_path = saved.get("thumb_path", "")
    timings["BUILD"] = round(time.perf_counter() - t3, 2)

    _set_job(job_id=job_id, step="PALETTE", step_index=4, timings=timings)
    t4 = time.perf_counter()
    system_name = ""
    if add_to_palette:
        target_sys = foliage_system.find_target_system(context)
        if target_sys is not None:
            foliage_system.add_species(
                context, target_sys, [plant_obj], name=plant_obj.name,
                density=meta["default_density"], spacing=meta["default_spacing"], wind=meta["default_wind"])
            system_name = target_sys.name
        else:
            ground = next((o for o in context.scene.objects
                           if o.type == "MESH" and o != plant_obj and not o.hide_viewport), None)
            if ground is not None:
                sys_obj = foliage_system.create_foliage_system(context, ground, [plant_obj])
                system_name = sys_obj.name
            else:
                plant_obj.hide_viewport = False
                plant_obj.hide_render = False
    timings["PALETTE"] = round(time.perf_counter() - t4, 2)

    snap = job_snapshot()
    receipt = {
        "object": plant_obj.name, "system": system_name, "shape": recipe["shape"],
        "tris": meta["tris"], "height_m": meta["height_m"], "width_m": meta["width_m"],
        "parts_detected": len(parts), "buds_attached": buds_attached,
        "asset_path": asset_path, "thumb_path": thumb_path,
        "mode": used_provider, "timings": dict(timings), "lods": lod_info,
        "task_id": snap.get("task_id", ""), "task_ids": dict(snap.get("task_ids") or {}),
    }
    plant_obj[RECEIPT_KEY] = json.dumps(receipt, sort_keys=True)
    _set_job(job_id=job_id, running=False, step="DONE", step_index=5, timings=timings, error="",
             result_object=plant_obj.name, tris=meta["tris"], height_m=meta["height_m"],
             width_m=meta["width_m"], asset_path=asset_path, thumb_path=thumb_path,
             mode=used_provider, receipt=receipt)
    if push_undo and not bpy.app.background:
        try:
            bpy.ops.ed.undo_push(message="Generate Foliage Plant")  # i18n: undo history entry, named in English
        except Exception:
            pass
    _redraw_all()
    return receipt


def _drain_result_queue():
    """Main-thread polling timer (wrapped in ``edit_tool_hold.guarded``) draining completed AI jobs."""
    processed_active = False
    while True:
        try:
            payload = _RESULT_QUEUE.get_nowait()
        except queue.Empty:
            break
        pid = payload.get("job_id")
        if pid is None or _is_job_stale(pid):
            # Drop stale payload from a previously cancelled or superseded worker without touching the active job.
            continue
        with _JOB_LOCK:
            _CANCEL_SIGNALS.pop(pid, None)
            if _ACTIVE_JOB_ID[0] == pid:
                _CANCEL_SIGNAL[0] = None
        processed_active = True
        if payload.get("error"):
            _set_job(job_id=pid, running=False, step="ERROR", error=payload["error"])
            _redraw_all()
            break
        ctx = bpy.context
        if getattr(ctx, "scene", None) is None or ctx.scene.session_uid != payload.get("scene_uid"):
            _set_job(job_id=pid, running=False, step="ERROR", error=str(iface_(SCENE_CHANGED)))
            _redraw_all()
            break
        try:
            atlas_path = payload.get("atlas_path")
            atlas_rgba = gen_build.load_image_rgba(str(atlas_path), max_side=2048) if atlas_path else payload["fallback_rgba"]
            _finalize_on_main(
                ctx, payload["plant_name"], payload["recipe"], atlas_rgba, payload["budget"], payload["seed"],
                payload["add_to_palette"], payload["add_lods"], payload["save_asset"],
                payload["used_provider"], payload["timings"], bud_glb=payload.get("bud_glb"),
                push_undo=True, job_id=pid)
        except Exception as err:
            _set_job(job_id=pid, running=False, step="ERROR", error=str(err))
            _redraw_all()
        break

    if not processed_active and job_snapshot()["running"]:
        return 0.15
    if job_snapshot()["running"]:
        return 0.15
    _POLL_REGISTERED[0] = False
    return None


def _ensure_poll_timer():
    if _POLL_REGISTERED[0]:
        return
    _POLL_REGISTERED[0] = True
    bpy.app.timers.register(edit_tool_hold.guarded(_drain_result_queue), first_interval=0.15)


def start_generation(context, photo_path, name="", shape_hint="AUTO", budget="MEDIUM",
                     use_ai=False, use_volumetric=False, add_to_palette=True, add_lods=False,
                     save_asset=True, seed=0, sync=False, providers=None):
    """Run Photo-to-Foliage (Steps 1-5). Local mode is synchronous & instant; AI mode runs on a background thread."""
    timings = {}
    with _JOB_LOCK:
        if _JOB["running"]:
            raise scatter_spec.refusal(ALREADY_RUNNING, code="WRITER_BUSY")
        job_id = next(_JOB_COUNTER)
        _ACTIVE_JOB_ID[0] = job_id
        _JOB.update(running=True, job_id=job_id, step="ANALYZE", step_index=0, timings=timings, error="",
                    result_object="", asset_path="", thumb_path="", receipt={},
                    task_id="", task_ids={}, progress=0)
    launched_async = False
    try:
        t0 = time.perf_counter()
        rgba = gen_build.load_image_rgba(photo_path, max_side=1024)
        plant_name = (name or Path(bpy.path.abspath(str(photo_path))).stem or "Plant").strip()
        recipe = gen_spec.analyze_photo_locally(rgba, name=plant_name, shape_hint=shape_hint)
        timings["ANALYZE"] = round(time.perf_counter() - t0, 2)

        if use_ai:
            img_model, mesh_model = providers if providers is not None else discover_providers()
        else:
            img_model, mesh_model = None, None
        want_vol = bool(use_volumetric and recipe.get("shape") == "FLOWER" and mesh_model is not None)
        run_ai = bool(use_ai and (img_model is not None or want_vol))
        if not run_ai:
            timings["ATLAS"] = 0.0
            return _finalize_on_main(
                context, plant_name, recipe, rgba, budget, seed, add_to_palette, add_lods,
                save_asset, "LOCAL", timings, bud_glb=None, push_undo=False, job_id=job_id)

        from .studio_generation import StopSignal
        cancel = StopSignal()
        with _JOB_LOCK:
            _CANCEL_SIGNALS[job_id] = cancel
            _CANCEL_SIGNAL[0] = cancel
        scene_uid = context.scene.session_uid
        work_dir = foliage_library.cache_dir(plant_name)
        transparent_bg = bool(img_model and img_model.get("mode") == "openai_images_api")
        prompt = gen_spec.atlas_generation_prompt(plant_name, recipe, transparent_bg=transparent_bg)
        polycount = int(gen_spec.BUDGET_PARAMS.get(budget, gen_spec.BUDGET_PARAMS["MEDIUM"])["mesh_polys"])
        used_label = " + ".join(x for x in (
            img_model.get("id") if img_model else "", mesh_model.get("id") if want_vol else "") if x) or "LOCAL"
        _set_job(job_id=job_id, step="ATLAS", step_index=1, timings=timings, mode=used_label)

        def _run_ai_steps():
            t1 = time.perf_counter()
            atlas_path = None
            bud_glb = None
            if img_model is not None and not cancel.is_set() and not _is_job_stale(job_id):
                opts = {"aspect": "1:1", "resolution": "2K"}
                if transparent_bg:
                    opts["background"] = "transparent"
                atlas_path = _run_provider_job(
                    "IMAGE", img_model, prompt, opts, photo_path, work_dir, cancel, job_id=job_id)
            if want_vol and not cancel.is_set() and not _is_job_stale(job_id):
                bud_dir = foliage_library.cache_dir(f"{plant_name}_bud")
                bud_glb = _run_provider_job(
                    "3D", mesh_model,
                    f"Low-poly clean-quad flower bud of {plant_name}",  # i18n: AI 3D model prompt
                    {"polycount": polycount, "texture": True}, photo_path, bud_dir, cancel, job_id=job_id)
            timings["ATLAS"] = round(time.perf_counter() - t1, 2)
            return atlas_path, bud_glb

        if sync:
            atlas_path, bud_glb = _run_ai_steps()
            if cancel.is_set() or _is_job_stale(job_id):
                raise scatter_spec.refusal(CANCELLED_BY_USER, code="CANCELLED")
            atlas_rgba = gen_build.load_image_rgba(str(atlas_path), max_side=2048) if atlas_path else rgba
            return _finalize_on_main(
                context, plant_name, recipe, atlas_rgba, budget, seed, add_to_palette, add_lods,
                save_asset, used_label, timings, bud_glb=bud_glb, push_undo=False, job_id=job_id)

        _ensure_poll_timer()

        def _worker():
            try:
                atlas_path, bud_glb = _run_ai_steps()
                if cancel.is_set() or _is_job_stale(job_id):
                    return
                _RESULT_QUEUE.put({
                    "job_id": job_id,
                    "scene_uid": scene_uid, "plant_name": plant_name, "recipe": recipe,
                    "atlas_path": str(atlas_path) if atlas_path else "", "fallback_rgba": rgba,
                    "budget": budget, "seed": seed, "add_to_palette": add_to_palette, "add_lods": add_lods,
                    "save_asset": save_asset, "used_provider": used_label, "timings": dict(timings),
                    "bud_glb": str(bud_glb) if bud_glb else None,
                })
            except Exception as err:
                if cancel.is_set() or _is_job_stale(job_id):
                    return
                _RESULT_QUEUE.put({"job_id": job_id, "error": str(err)})

        threading.Thread(target=_worker, daemon=True, name="AngeloFoliageGen").start()
        launched_async = True
        return {"status": "RUNNING", "mode": used_label, "job_id": job_id}
    except Exception as err:
        step = "CANCELLED" if _is_job_stale(job_id) else "ERROR"
        _set_job(job_id=job_id, running=False, step=step, error=str(err))
        raise
    finally:
        if not launched_async:
            with _JOB_LOCK:
                if _ACTIVE_JOB_ID[0] == job_id:
                    _JOB["running"] = False
                    _CANCEL_SIGNAL[0] = None
                _CANCEL_SIGNALS.pop(job_id, None)
