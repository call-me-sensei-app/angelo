# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform Cycles GPU prewarm & single-sync persistent multi-camera batch renderer (NO_NUMPY_OK).

Gated behind ``perf_flags.p2_cycles_prewarm()``. Zero top-level ``bpy`` import so both host and worker
processes run identically across macOS (Metal), Windows (OptiX/CUDA/HIP/oneAPI), and Linux (OptiX/CUDA/HIP/oneAPI)
with graceful CPU fallback.
"""

import base64, sys, threading, time, uuid  # noqa: E401
from pathlib import Path

from . import external_background_paths as bg_paths, job_spec, perf_flags, worker_export, worker_render

MIN_BATCH_SHOTS, MAX_BATCH_SHOTS, STRICT_SAMPLES_THRESHOLD = 1, 8, 64
_AETHER_ALLOWED_PURPOSES = frozenset({"VIEW", "HYDRA_CONTACT_SHEET", "DIFF_LOOKDEV"})
_MACOS_BACKENDS, _DESKTOP_BACKENDS = ("METAL",), ("OPTIX", "CUDA", "HIP", "ONEAPI")
_PREWARM_LOCK, _PREWARM_CACHE = threading.Lock(), {}


def _backend_order(platform=None):
    return _MACOS_BACKENDS if (sys.platform if platform is None else str(platform)) == "darwin" else _DESKTOP_BACKENDS


def reset_prewarm_cache():
    """Clear the process-level Cycles prewarm cache (tests / GPU kernel-pack updates)."""
    with _PREWARM_LOCK:
        _PREWARM_CACHE.clear()


def _get_cycles_prefs(bpy_module):
    prefs_root = getattr(getattr(bpy_module, "context", None), "preferences", None)
    addons = getattr(prefs_root, "addons", None)
    if addons is None: return prefs_root, None
    for probe in (lambda: addons.get("cycles"), lambda: addons["cycles"]):
        try:
            if (addon := probe()) is not None: return prefs_root, getattr(addon, "preferences", None)
        except Exception: pass  # noqa: BLE001
    return prefs_root, None


def _select_backend_devices(prefs, order, cpu_only_reason):
    """Refresh Cycles devices and enable highest-priority GPU backend (disabling CPU), else CPU."""
    if not cpu_only_reason:
        for name in ("refresh_devices", "get_devices"):
            if callable(fn := getattr(prefs, name, None)):
                try: fn()
                except Exception: pass  # noqa: BLE001
                break
        if not list(getattr(prefs, "devices", ()) or ()) and callable(ft := getattr(prefs, "get_devices_for_type", None)):
            for b in order:
                try: ft(b)
                except Exception: pass  # noqa: BLE001
    devices = list(getattr(prefs, "devices", ()) or ())
    if not cpu_only_reason:
        for backend in order:
            matching = [d for d in devices if str(getattr(d, "type", "")).upper() == backend
                        and bool(getattr(d, "meets_driver_requirement", True))]
            if not matching: continue
            try: prefs.compute_device_type = backend
            except (TypeError, ValueError, RuntimeError): continue
            match_ids = {id(d) for d in matching}
            for dev in devices:
                try: dev.use = id(dev) in match_ids
                except Exception: pass  # noqa: BLE001
            return backend, True, [str(getattr(d, "name", "") or getattr(d, "id", "") or backend) for d in matching]
    cpu_names = []
    for dev in devices:
        is_cpu = str(getattr(dev, "type", "")).upper() == "CPU"
        try: dev.use = is_cpu
        except Exception: pass  # noqa: BLE001
        if is_cpu: cpu_names.append(str(getattr(dev, "name", "") or getattr(dev, "id", "") or "CPU"))
    try:
        if getattr(prefs, "compute_device_type", "NONE") != "NONE": prefs.compute_device_type = "NONE"
    except (TypeError, ValueError, RuntimeError): pass
    return "CPU", False, cpu_names


def prewarm_cycles_gpu(bpy_module=None, *, environ=None, platform=None):
    """Auto-enable highest-priority Cycles GPU backend cross-platform and cache result (never raises)."""
    if not perf_flags.p2_cycles_prewarm(environ):
        return {"ready": False, "disabled": True, "backend": "NONE", "gpu": False, "devices": [], "prewarm_ms": 0.0}
    t0, plat = time.perf_counter(), (sys.platform if platform is None else str(platform))

    def _fail(backend, **extra):
        ms = round((time.perf_counter() - t0) * 1000.0, 3)
        perf_flags.record_trace("cycles_prewarm", ms, extra={"backend": backend, "gpu": False, **extra}, environ=environ)
        return {"ready": False, "backend": backend, "gpu": False, "devices": [], "prewarm_ms": ms}

    try:
        if bpy_module is None: import bpy as bpy_module  # noqa: PLC0415
    except Exception: return _fail("NONE", reason="no_bpy")  # noqa: BLE001
    try:
        preferences, prefs = _get_cycles_prefs(bpy_module)
        if prefs is None: return _fail("CPU", reason="no_cycles_prefs")
        from . import headless_gpu_probe
        cpu_only = headless_gpu_probe.cpu_only_override(environ)
        cache_key = (id(prefs), plat, bool(cpu_only))
        with _PREWARM_LOCK:
            if (cached := _PREWARM_CACHE.get(cache_key)) is not None: return dict(cached, cached=True)
        props = getattr(getattr(preferences, "bl_rna", None), "properties", None)
        dirty_ok = (preferences is not None and hasattr(preferences, "is_dirty")
                    and not (props is not None and "is_dirty" in props and bool(props["is_dirty"].is_readonly)))
        saved_dirty = getattr(preferences, "is_dirty", False) if dirty_ok else None
        try: backend, is_gpu, names = _select_backend_devices(prefs, _backend_order(plat), cpu_only)
        finally:
            if dirty_ok:
                try: preferences.is_dirty = saved_dirty
                except Exception: pass  # noqa: BLE001
        ms = round((time.perf_counter() - t0) * 1000.0, 3)
        result = {"ready": True, "backend": backend, "gpu": is_gpu, "devices": names, "prewarm_ms": ms,
                  **({"reason": cpu_only} if cpu_only else {})}
        with _PREWARM_LOCK: _PREWARM_CACHE[cache_key] = dict(result)
        perf_flags.record_trace("cycles_prewarm", ms, extra={"backend": backend, "gpu": is_gpu, "device_count": len(names)}, environ=environ)
        return result
    except Exception as exc: return _fail("CPU", error=type(exc).__name__)  # noqa: BLE001


def prepare_batch_shots(workspace_dir, shots, *, state_directory=None, environ=None):
    """Host-side fail-fast validation & lexical confinement for 1-8 batch still shots (zero ``bpy``)."""
    if not isinstance(shots, list) or not (MIN_BATCH_SHOTS <= len(shots) <= MAX_BATCH_SHOTS):
        raise job_spec.JobRequestError(f"shots must be a list of {MIN_BATCH_SHOTS} to {MAX_BATCH_SHOTS} render shot objects", code="VALIDATION")
    prepared = []
    for idx, shot in enumerate(shots):
        if not isinstance(shot, dict): raise job_spec.JobRequestError(f"shots[{idx}] must be an object", code="VALIDATION")
        raw_out = shot.get("relative_output") or shot.get("output") or shot.get("output_path")
        rel_out, fmt = worker_render.prepare_background_render_output(
            workspace_dir, raw_out, shot.get("format", "PNG"), state_directory=state_directory, environ=environ)
        prepared.append(dict(shot, relative_output=rel_out, format=fmt))
    return prepared


def _resolve_shot_camera(window, scene, camera_ref):
    """Resolve optional camera handle (``scn:...``) or exact ``scene.objects`` camera name."""
    if camera_ref is None:
        if getattr(scene, "camera", None) is None: raise job_spec.JobRequestError("The scene has no active camera to render from", code="VALIDATION")
        return scene.camera
    if not isinstance(camera_ref, str) or not camera_ref.strip():
        raise job_spec.JobRequestError("camera must be a non-empty object handle or camera name", code="VALIDATION")
    ref, obj = camera_ref.strip(), None
    if ref.startswith("scn:"):
        try:
            from . import scene_queries
            obj = scene_queries.resolve_object(window, ref)
        except AttributeError:
            parts = ref.split(":")
            uid = int(parts[2]) if len(parts) == 3 and parts[2].isdigit() else None
            obj = next((c for c in getattr(scene, "objects", ()) if getattr(c, "handle", None) == ref
                        or (uid is not None and getattr(c, "session_uid", None) == uid)), None)
        except Exception as exc:  # noqa: BLE001
            raise job_spec.JobRequestError(f"Camera handle {ref!r} could not be resolved: {exc}", code="VALIDATION") from None
    else:
        objects = getattr(scene, "objects", ())
        obj = (objects.get(ref) if callable(getattr(objects, "get", None)) else None) or next((c for c in objects if getattr(c, "name", None) == ref), None)
    if obj is None: raise job_spec.JobRequestError(f"Camera {ref!r} does not exist in the scene", code="VALIDATION")
    if getattr(obj, "type", None) != "CAMERA":
        raise job_spec.JobRequestError(f"Object {ref!r} is a {getattr(obj, 'type', None) or 'non-camera'}, not a CAMERA", code="VALIDATION")
    return obj


def _shot_override_values(window, scene, plan, tmp_path, base, originals, *, environ=None):
    """Complete per-shot Overrides dict so shots never leak prior resolution/format/early-stop."""
    from . import job_render_samples, job_render_scene
    from .job_runners import SAMPLES as SAMPLE_PATHS

    engine, res = base["engine"], plan["resolution"]
    values = {
        "render.filepath": job_render_scene.escape(tmp_path), "render.use_file_extension": False,
        "render.resolution_x": res[0] if res else base["res_x"],
        "render.resolution_y": res[1] if res else base["res_y"],
        "render.resolution_percentage": 100 if res else base["res_pct"],
    }
    if engine in SAMPLE_PATHS and (ts := plan["samples"] if plan["samples"] is not None else base["scene_samples"]) is not None:
        values[SAMPLE_PATHS[engine]] = int(ts)
        values.update(job_render_samples.settings(window, int(ts), look=False))
    if engine == "CYCLES" and hasattr(getattr(scene, "cycles", None), "time_limit"):
        values["cycles.time_limit"] = max(1.0, min(worker_render.MAX_STILL_TIMEOUT_SECONDS, plan["budget_seconds"]))
    if base["has_early_stop"]:
        values["cycles.use_denoise_early_stop"] = False if plan["strict_samples"] else base["orig_early_stop"]
    purpose = plan.get("purpose") or ""
    if (engine == "CYCLES" and not plan["strict_samples"] and purpose in _AETHER_ALLOWED_PURPOSES
            and perf_flags.mars_aether_preview(environ) and callable(getattr(job_render_samples, "aether_look_settings", None))):
        values.update(job_render_samples.aether_look_settings(
            scene, quality=plan.get("aether_quality", "FAST"), purpose=purpose,
            preserve_samples=(plan["samples"] is not None), environ=environ,
        ))
    if plan["fmt"] == "SCENE":
        for k in sorted(originals, key=lambda p: (0 if p.endswith(".media_type") else 1 if p.endswith(".file_format") else 2, p)):
            if k.startswith("render.image_settings."): values[k] = originals[k]
    else:
        values.update(worker_render._format_settings(scene, plan["fmt"]))
        if hasattr(scene.render.image_settings, "use_preview"): values["render.image_settings.use_preview"] = False
    for attr in ("use_render_cache", "use_auto_generate_texture_cache"):
        if hasattr(scene.render, attr): values["render." + attr] = False
    comp = getattr(scene, "compositing_node_group", None) or (getattr(scene, "node_tree", None) if getattr(scene, "use_nodes", False) else None)
    if getattr(scene.render, "use_compositing", False) and (comp is None or not len(getattr(comp, "nodes", ()))):
        values["render.use_compositing"] = False
    if getattr(scene.render, "use_sequencer", False) and not len(getattr(getattr(scene, "sequence_editor", None), "strips_all", ())):
        values["render.use_sequencer"] = False
    return values


def _check_confined_target(path, part_dir, part_path, prefix="Render output"):
    if worker_export._is_link(path): raise ValueError(f"{prefix} path must not be a symbolic link")
    if not bg_paths._within(path.resolve(strict=False), part_dir): raise ValueError(f"{prefix} path escapes the worker's document folder")
    if worker_export._same_file_or_path(path, part_path): raise ValueError(f"{prefix} path must not target the open working .blend file")


def _plan_batch_shots(window, scene, part_path, part_dir, request, *, environ=None):
    """Run admission ONCE and fail-fast validate ALL shots (paths, cameras, bounds) before shot 0."""
    from . import job_render_samples, job_render_scene, render_extensions, render_reach
    from .job_runners import SAMPLES as SAMPLE_PATHS
    from .view_render_restore import written_keys
    from .view_render_runner import OTHER_WRITES

    shots = request.get("shots")
    if not isinstance(shots, list) or not (MIN_BATCH_SHOTS <= len(shots) <= MAX_BATCH_SHOTS):
        raise job_spec.JobRequestError(f"shots must be a list of {MIN_BATCH_SHOTS} to {MAX_BATCH_SHOTS} render shot objects", code="VALIDATION")
    render_extensions.refuse_headless(scene)
    if getattr(scene.render, "use_multiview", False):
        raise job_spec.JobRequestError("Stereoscopy writes several images per frame; turn it off for a background render", code="UNSUPPORTED")
    try: render_reach.admit_look(scene)
    except job_spec.JobRequestError as exc: raise job_spec.JobRequestError(worker_render._decircularize_refusal(exc), code=exc.code) from None

    engine, cycles = scene.render.engine, getattr(scene, "cycles", None)
    has_early = engine == "CYCLES" and cycles is not None and hasattr(cycles, "use_denoise_early_stop")
    base = {
        "engine": engine, "res_x": int(scene.render.resolution_x), "res_y": int(scene.render.resolution_y),
        "res_pct": int(scene.render.resolution_percentage),
        "scene_samples": int(job_render_samples.scene_samples(window) or 1) if engine in SAMPLE_PATHS else None,
        "has_early_stop": has_early, "orig_early_stop": bool(getattr(cycles, "use_denoise_early_stop", False)) if has_early else False,
    }
    def_budget = float(request.get("budget_seconds") or (worker_render.DEFAULT_STILL_MINUTES * 60.0))
    def_ow, def_thumb = bool(request.get("overwrite", False)), bool(request.get("attach_thumbnail", False))
    plans, all_written = [], set(OTHER_WRITES)

    for idx, shot in enumerate(shots):
        if not isinstance(shot, dict): raise job_spec.JobRequestError(f"shots[{idx}] must be an object", code="VALIDATION")
        raw_rel = shot.get("relative_output") or shot.get("output_path") or shot.get("output")
        rel_clean, fmt = worker_render._validate_relative_render_output(raw_rel, str(shot.get("format") or "PNG").upper())
        scene_ext = None
        if fmt == "SCENE":
            file_fmt, scene_ext = job_render_scene.scene_format(scene)
            aliases = {".tif": (".tif", ".tiff"), ".jpg": (".jpg", ".jpeg")}.get(scene_ext, (scene_ext,))
            if not rel_clean.lower().endswith(aliases):
                if "." in rel_clean.rsplit("/", 1)[-1]: raise job_spec.JobRequestError(f"The scene writes {file_fmt} files; name the output with {scene_ext}", code="VALIDATION")
                rel_clean += scene_ext
        _check_confined_target(worker_export._check_lexical_no_links(part_dir, rel_clean), part_dir, part_path, f"shots[{idx}] render output")
        cam, res, samples = _resolve_shot_camera(window, scene, shot.get("camera")), shot.get("resolution"), shot.get("samples")
        if res is not None:
            if not isinstance(res, (list, tuple)) or len(res) != 2 or any(type(s) is not int or s < 1 for s in res):
                raise job_spec.JobRequestError(f"shots[{idx}].resolution must be [width, height] positive integers", code="VALIDATION")
            eff_w, eff_h = int(res[0]), int(res[1])
        else: eff_w, eff_h = max(1, base["res_x"] * base["res_pct"] // 100), max(1, base["res_y"] * base["res_pct"] // 100)
        job_spec.check_resolution(eff_w, eff_h, f"shots[{idx}]" if res is not None else "the scene")
        if samples is not None:
            if type(samples) is not int or samples < 1: raise job_spec.JobRequestError(f"shots[{idx}].samples must be a positive integer", code="VALIDATION")
            if engine not in SAMPLE_PATHS: raise job_spec.JobRequestError(f"The {engine} engine has no sample count; leave samples out", code="VALIDATION")
        eff_samples = int(samples) if samples is not None else int(base["scene_samples"] or 1)
        if engine in SAMPLE_PATHS: job_spec.check_samples(eff_samples, f"shots[{idx}]" if samples is not None else "the scene")
        job_spec.check_work({"kind": "RENDER_STILL"}, eff_w, eff_h, eff_samples, 1)
        fstart = shot.get("frame_start")
        if fstart is not None and type(fstart) is not int: raise job_spec.JobRequestError(f"shots[{idx}].frame_start must be an integer", code="VALIDATION")
        budget = float(shot["budget_seconds"]) if shot.get("budget_seconds") is not None else def_budget
        if budget <= 0: raise job_spec.JobRequestError(f"shots[{idx}].budget_seconds must be positive", code="VALIDATION")
        trel = Path(rel_clean)
        suffix = trel.suffix or scene_ext or (worker_render._FORMAT_EXTS.get(fmt, (".png",))[0])
        plan = {
            "index": idx, "rel_clean": rel_clean, "target_rel": trel, "suffix": suffix, "fmt": fmt, "camera": cam,
            "resolution": [eff_w, eff_h] if res is not None else None, "eff_w": eff_w, "eff_h": eff_h,
            "samples": int(samples) if samples is not None else None, "eff_samples": eff_samples, "frame_start": fstart,
            "budget_seconds": budget, "overwrite": bool(shot["overwrite"]) if "overwrite" in shot else def_ow,
            "attach_thumbnail": bool(shot["attach_thumbnail"]) if "attach_thumbnail" in shot else def_thumb,
            "strict_samples": bool(has_early and (bool(shot.get("exact_samples")) or (samples is not None and int(samples) >= STRICT_SAMPLES_THRESHOLD))),
            "purpose": str(shot.get("purpose") or "").strip().upper(),
            "aether_quality": str(shot.get("aether_quality") or "FAST").strip().upper(),
        }
        plans.append(plan)
        all_written |= written_keys(scene, _shot_override_values(window, scene, plan, part_dir / ("_probe" + suffix), base, {}, environ=environ))

    try: render_extensions.refuse_look(scene, "AUTO_BOUNDED", all_written)
    except job_spec.JobRequestError as exc: raise job_spec.JobRequestError(worker_render._decircularize_refusal(exc), code=exc.code) from None
    return plans, base


def _scene_revision(scene):
    try:
        from . import scene_settings
        return scene_settings.settings_revision(scene) if scene is not None else None
    except Exception: return None  # noqa: BLE001

def _batch_envelope(host, scene, renders, batch_started, persistent_reused, prewarm_info=None):
    verdict = getattr(host, "gpu_verdict", None)
    out = {"renders": renders, "total_seconds": round(time.monotonic() - batch_started, 3),
           "persistent_reused": bool(persistent_reused),
           "gpu_verdict": list(verdict) if verdict is not None else None,
           "scene_revision": _scene_revision(scene)}
    if prewarm_info is not None: out["prewarm"] = prewarm_info
    return out


def _safe_call(fn, *args, **kwargs):
    try: fn(*args, **kwargs)
    except Exception: pass  # noqa: BLE001


def _finalize_shot(tmp_path, part_path, part_dir, plan, scene, engine, cycles_mark, elapsed, prev_frame, persistent, environ):
    from . import render_device, render_device_session
    from .job_runners import SAMPLES as SAMPLE_PATHS

    parent_dir = worker_render._ensure_confined_dirs(part_dir, plan["target_rel"].parent)
    bg_paths.check_no_link_ancestors(parent_dir, include_leaf=True, label="render folder")
    raw_out = parent_dir / plan["target_rel"].name
    _check_confined_target(raw_out, part_dir, part_path)
    out_path = raw_out if plan["overwrite"] else worker_render._next_free_path(raw_out)
    worker_render._publish_staged_still(tmp_path, out_path, overwrite=plan["overwrite"])
    facts = {"engine": engine}
    if engine == "CYCLES":
        used = render_device_session.used_since(cycles_mark, getattr(scene, "session_uid", None))
        if used and isinstance(used[0], dict) and used[0].get("device"): facts["device"] = used[0]["device"]
        else: render_device.describe(scene, facts)
    png_w, png_h = worker_render._image_dimensions(out_path)
    w, h = (png_w, png_h) if (png_w and png_h) else (plan["eff_w"], plan["eff_h"])
    cam_name = getattr(plan["camera"], "name", None)
    report = {"ok": True, "status": "done", "kind": "RENDER_STILL", "output_path": str(out_path), "format": plan["fmt"],
              "width": int(w), "height": int(h), "bytes": int(out_path.stat().st_size), "engine": engine,
              "frame": int(plan["frame_start"]) if plan["frame_start"] is not None else int(prev_frame),
              "seconds": round(elapsed, 3), "scene_changed": False}
    try: report["relative_path"] = out_path.resolve().relative_to(part_dir).as_posix()
    except (OSError, ValueError): pass
    if cam_name: report["camera"] = cam_name
    if engine in SAMPLE_PATHS: report["samples"] = plan["eff_samples"]
    if plan["strict_samples"]: report["exact_samples"] = True
    if engine == "CYCLES" and elapsed >= plan["budget_seconds"] * 0.98: report["time_limited"] = True
    if facts.get("device"): report["device"] = facts["device"]
    if plan["attach_thumbnail"] and out_path.suffix.lower() in (".png", ".jpg", ".jpeg"):
        from . import worker_pictures
        jpg_bytes, tw, th = worker_pictures.encode_jpeg_bytes(out_path, max_side=512, quality=85)
        if jpg_bytes is not None: report.update(thumbnail_jpeg_b64=base64.b64encode(jpg_bytes).decode("ascii"), thumbnail_size=[int(tw), int(th)])
    perf_flags.record_trace("cycles_batch_shot", round(elapsed * 1000.0, 3), extra={
        "shot_index": plan["index"], "camera": cam_name, "width": int(w), "height": int(h),
        "samples": plan["eff_samples"], "engine": engine, "persistent": bool(persistent)}, environ=environ)
    return report


def _run_legacy_fallback_batch(host, scene, plans, base, batch_started):
    """Fallback when ``ANGELO_P2_CYCLES_PREWARM=0``: sequential single-shot renders with camera/sample restore."""
    from . import view_render_runner as _vrr
    orig_cam, orig_early, renders = scene.camera, base["orig_early_stop"], []
    try:
        for p in plans:
            scene.camera = p["camera"]
            if base["has_early_stop"]: scene.cycles.use_denoise_early_stop = False if p["strict_samples"] else orig_early
            rep = worker_render.render_still_in_worker(host, {
                "relative_output": p["rel_clean"], "format": p["fmt"], "resolution": p["resolution"],
                "samples": p["samples"], "frame_start": p["frame_start"], "budget_seconds": p["budget_seconds"],
                "overwrite": p["overwrite"], "attach_thumbnail": p["attach_thumbnail"], "_skip_prewarm": True,
            })
            if getattr(p["camera"], "name", None): rep["camera"] = p["camera"].name
            if p["strict_samples"]: rep["exact_samples"] = True
            renders.append(rep); _vrr.release_look_persistent(scene)
    finally:
        scene.camera = orig_cam
        if base["has_early_stop"]:
            try: scene.cycles.use_denoise_early_stop = orig_early
            except Exception: pass  # noqa: BLE001
    return _batch_envelope(host, scene, renders, batch_started, False)


def render_stills_batch_in_worker(host, request, *, environ=None):
    """Render 1-8 multi-camera stills inside a background worker with single-sync persistent Cycles reuse."""
    bpy, window = host.bpy, host.ui.main_window()
    scene, part_path = window.scene, Path(host.part).resolve()
    part_dir = part_path.parent
    bg_paths.check_no_link_ancestors(part_dir, include_leaf=True, label="render folder")
    plans, base = _plan_batch_shots(window, scene, part_path, part_dir, request, environ=environ)
    batch_started = time.monotonic()
    if not perf_flags.p2_cycles_prewarm(environ):
        return _run_legacy_fallback_batch(host, scene, plans, base, batch_started)

    from . import job_render_scene, owned_paths, render_device_session, view_render_runner as _vrr
    from .job_settings import DisplayNone, Overrides
    from .view_render_restore import ResultSlot

    engine = base["engine"]
    prewarm_info = prewarm_cycles_gpu(bpy, environ=environ) if engine == "CYCLES" else None
    if engine != "CYCLES": host.gpu(request)
    stage_root = Path(host.ui.state_directory()).resolve() / "_bg_render_stage"
    stage_root.mkdir(parents=True, exist_ok=True)
    orig_cam, prev_frame = scene.camera, scene.frame_current
    overrides, slot = Overrides(scene, f"bg-batch-{uuid.uuid4().hex[:8]}"), ResultSlot()
    renders, unrestored, h_armed, p_armed, all_ok = [], [], False, False, False
    try:
        slot.enter()
        if engine == "CYCLES": h_armed, p_armed = _vrr.arm_cycles_fast_session(scene)
        with DisplayNone(), owned_paths.angelo_writes(str(stage_root)), bpy.context.temp_override(window=window):
            for plan in plans:
                tmp_path = stage_root / f"still_{uuid.uuid4().hex[:12]}{plan['suffix']}"
                vouched, shot_t0 = False, time.monotonic()
                try:
                    owned_paths.vouch(tmp_path, persist=False); vouched = True
                    overrides.apply(_shot_override_values(window, scene, plan, tmp_path, base, overrides.originals, environ=environ),
                                    also_record=job_render_scene.FORMAT_DEPENDENTS)
                    if scene.camera != plan["camera"]: scene.camera = plan["camera"]
                    tframe = plan["frame_start"] if plan["frame_start"] is not None else prev_frame
                    if scene.frame_current != tframe: scene.frame_set(int(tframe))
                    cmark = render_device_session.count() if engine == "CYCLES" else None
                    if "FINISHED" not in set(bpy.ops.render.render("EXEC_DEFAULT", write_still=True, use_viewport=False)):
                        raise RuntimeError(f"Blender did not finish still render for shots[{plan['index']}]")
                    if not tmp_path.is_file() or tmp_path.stat().st_size == 0:
                        raise RuntimeError(f"Blender finished shots[{plan['index']}] without writing an output image")
                    renders.append(_finalize_shot(tmp_path, part_path, part_dir, plan, scene, engine, cmark,
                                                  time.monotonic() - shot_t0, prev_frame, p_armed, environ))
                finally:
                    if tmp_path.exists() or worker_export._is_link(tmp_path): _safe_call(tmp_path.unlink)
                    if vouched: _safe_call(owned_paths.unvouch, tmp_path, transient_only=True)
        all_ok = True
    finally:
        _safe_call(setattr, scene, "camera", orig_cam)
        if scene.frame_current != prev_frame: _safe_call(scene.frame_set, prev_frame)
        try: unrestored = overrides.restore() or []
        finally:
            slot.leave()
            if h_armed or p_armed: _vrr.disarm_cycles_fast_session(scene, h_armed, p_armed, succeeded=all_ok)

    if unrestored and renders: renders[-1].update(scene_changed=True, unrestored=unrestored[:8])
    return _batch_envelope(host, scene, renders, batch_started, p_armed, prewarm_info)

handle_worker_render_stills_batch = render_stills_batch_in_worker
