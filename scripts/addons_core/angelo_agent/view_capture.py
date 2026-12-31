# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main-thread native capture for the read-only ``angelo_view`` tool.

Pixels come from ``GPUOffScreen.draw_view3d`` and a direct GPU texture read; ``view_png`` encodes
them off the main thread. No Blender Image, Undo step, or Main ID is created. MATERIAL/LIT draw
EEVEE; RENDERED delegates to ``view_render``; WEIGHT/DEPTH draw isolated targets; optional
``annotate``/``crop`` apply agent-native HUD overlays via ``view_diagnostics``.
"""

import datetime
import os
import time

import bpy
from mathutils import Matrix, Vector

from . import (object_bounds, scene_queries, view_cache, view_capture_pool, view_compare,
               view_free_camera, view_policy, view_warm)
from .input_policy import tool_running
from .view_framing import (AXIS_DIRECTIONS, axis_basis, basis_from_view_matrix, camera_matrix,
                           equalize_turnaround_cameras, orthographic_fit, orthographic_projection, output_size,
                           render_aspect, view_matrix)
from .view_blur import EEVEE_LOOKS, NOT_DRAWN, own_offscreen_per_draw, scene_blurs
from .view_looks import (BACKGROUND, EEVEE_SHADINGS, OVERLAY, SHADING, UV_CHECKER, UV_CHECKER_OFF,  # noqa: F401
                         display_keys)
from .view_png import encode_png, encode_scanlines, pack_rgb_scanlines
from .view_spec import (ATTRIBUTE, DEPTH, FIT, LIT, MAX_PAIRS, RENDERED, SCENE_CAMERA, SILHOUETTE,
                        TOOL_NAME, WEIGHT, framing_kind, validate_view)
from .refusal_codes import coded
# The drawing viewport (view_viewport); view_motion, view_warm and web_compare reach these through this module.
from .view_viewport import DisplayOverrides, _draw_area, _view3d_areas, _viewport_state, window_region
from . import owned_paths

DRAWABLE = frozenset({"MESH", "CURVE", "SURFACE", "FONT", "META", "CURVES", "GREASEPENCIL",
                      "POINTCLOUD", "VOLUME"})
MAX_FRAMING_INSTANCES = 50000


def _targets(window, handles):
    """Resolve handles and read each production revision (None when unsupported)."""
    objects, records = [], []
    for handle in handles:
        obj = scene_queries.resolve_object(window, handle)
        record = {"object": handle, "name": obj.name[:128], "type": obj.type,
                  "visible": bool(obj.visible_get(view_layer=window.view_layer))}
        try:
            record.update(revision=scene_queries.object_revision(window, obj), revision_exact=True)
        except scene_queries.SceneQueryError as error:
            record.update(revision=None, revision_exact=False, revision_limitation=str(error)[:240])
        objects.append(obj)
        records.append(record)
    return objects, records


def _hair_reach(evaluated, matrix):
    """How far an object's particle hair may reach past its bounds (its longest hair length, scaled; 0 for none)."""
    lengths = [system.settings.hair_length for system in getattr(evaluated, "particle_systems", ())
               if system.settings.type == "HAIR"]
    return max(lengths) * max(matrix.to_scale()) * 1.25 if lengths else 0.0   # A quarter more for children's kinks.


def _framing_points(window, objects):
    """World-space bounds of visible drawn geometry, including instances.

    Targets without drawable geometry (empties, lights, cameras) contribute
    their origin, unless they instance a collection whose instances were read.
    An object showing only instances adds none of its own: its evaluated box is
    Blender's all-zero "none", which read as its origin
    (``object_bounds.InstanceFacts``). Instance iteration is bounded; a truncated
    scan is reported.
    """
    import numpy as np
    layer = window.view_layer
    wanted = {obj.session_uid for obj in objects}
    native = view_capture_pool.native_framing_points(layer, wanted, MAX_FRAMING_INSTANCES)
    if native is not None:
        raw_bytes, point_count, truncated, contributed = native
        chunks = []
        if point_count > 0:
            chunks.append(np.frombuffer(raw_bytes, dtype=np.float64).reshape(-1, 3))
        extra = [tuple(obj.matrix_world.translation) for obj in objects
                 if obj.type not in DRAWABLE and obj.session_uid not in contributed]
        if extra:
            chunks.append(np.asarray(extra, dtype=np.float64).reshape(-1, 3))
        if not chunks:
            raise coded(RuntimeError("The targets are hidden or have no visible geometry, so there is nothing to frame. "
                                     "Choose visible targets, or SCENE_CAMERA or an earlier view_id"), "VALIDATION")
        points = chunks[0] if len(chunks) == 1 else np.vstack(chunks)
        return points, bool(truncated)
    boxes, mats, reaches, extra, truncated, instances = [], [], [], [], False, object_bounds.InstanceFacts(layer.depsgraph)
    for index, instance in enumerate(layer.depsgraph.object_instances):
        if index >= MAX_FRAMING_INSTANCES:
            truncated = True
            break
        owner = (instance.parent if instance.is_instance else instance.object).original
        if (wanted and owner.session_uid not in wanted) or not instance.show_self:
            continue
        evaluated = instance.object
        if evaluated.type not in DRAWABLE:
            continue
        if not instance.is_instance and (not owner.visible_get(view_layer=layer)
                                         or not object_bounds.states_own_box(instances.of(owner))):
            continue
        matrix = instance.matrix_world.copy()
        boxes.append([tuple(c) for c in evaluated.bound_box])
        mats.append(matrix if hasattr(matrix, "__len__") else list(matrix))
        reach = 0.0 if instance.is_instance else _hair_reach(evaluated, matrix)
        if reach:   # Particle hair is drawn beyond its emitter's bounds, up to its length away.
            reaches.append((len(boxes) - 1, reach))
    for obj in objects:   # An empty instancing a collection frames its instances; its origin only if unread.
        if obj.type not in DRAWABLE and not (instances.of(obj) or {}).get("bounds"):
            extra.append(tuple(obj.matrix_world.translation))
    if not boxes and not extra:
        raise coded(RuntimeError("The targets are hidden or have no visible geometry, so there is nothing to frame. "
                                 "Choose visible targets, or SCENE_CAMERA or an earlier view_id"), "VALIDATION")
    chunks = []
    if boxes:
        box_arr = np.asarray(boxes, dtype=np.float64)    # (K, 8, 3)
        mat_arr = np.asarray(mats, dtype=np.float64)     # (K, 4, 4)
        world = np.einsum("kij,kcj->kci", mat_arr[:, :3, :3], box_arr) + mat_arr[:, None, :3, 3]
        for idx, reach in reaches:
            low = world[idx].min(axis=0) - reach
            high = world[idx].max(axis=0) + reach
            world[idx] = np.array([[x, y, z] for x in (low[0], high[0]) for y in (low[1], high[1])
                                   for z in (low[2], high[2])], dtype=np.float64)
        chunks.append(world.reshape(-1, 3))
    if extra:
        chunks.append(np.asarray(extra, dtype=np.float64).reshape(-1, 3))
    points = chunks[0] if len(chunks) == 1 else np.vstack(chunks)
    return points, truncated


def _fitted_camera(points, basis, source, epoch, scene_uid):
    center, half, distance, depth = orthographic_fit(points, basis)
    world = camera_matrix(center, basis, distance)
    return {"epoch": epoch, "scene_uid": scene_uid, "source": source, "projection": "ORTHOGRAPHIC",
            "matrix_world": world, "view_matrix": view_matrix(world),
            "projection_matrix": orthographic_projection(half, half, depth), "aspect": 1.0,
            "details": {"ortho_scale": half * 2, "clip_start": 0.0, "clip_end": depth,
                        "center_world": list(center), "direction_world": list(basis[2])}}


def _scene_camera(window, epoch, resolution):
    scene, depsgraph = window.scene, window.view_layer.depsgraph
    obj = scene.camera
    if obj is None or obj.type != "CAMERA":
        raise coded(RuntimeError("The scene has no active camera object; choose an axis or FIT view instead"),
                    "VALIDATION")
    data = obj.data
    if data.type == "PANO":
        raise coded(RuntimeError("Panoramic scene cameras are not supported by native views"), "UNSUPPORTED")
    aspect = render_aspect(scene.render)
    evaluated = obj.evaluated_get(depsgraph)
    world = evaluated.matrix_world.normalized()
    # Square output pixels: the aspect already includes the render pixel
    # aspect, so the camera matrix uses scale 1 at the actual output size.
    width, height = output_size(resolution, aspect)
    projection = evaluated.calc_matrix_camera(depsgraph, x=width, y=height, scale_x=1, scale_y=1)
    details = {"camera_object": scene_queries.object_handle(obj), "camera_name": obj.name[:128],
               "clip_start": data.clip_start, "clip_end": data.clip_end,
               "shift": [data.shift_x, data.shift_y], "sensor_fit": data.sensor_fit}
    if data.type == "ORTHO":
        details["ortho_scale"] = data.ortho_scale
    else:
        details.update(lens_mm=data.lens, sensor_width_mm=data.sensor_width, sensor_height_mm=data.sensor_height)
    return {"epoch": epoch, "scene_uid": scene.session_uid, "source": SCENE_CAMERA,
            "projection": "ORTHOGRAPHIC" if data.type == "ORTHO" else "PERSPECTIVE",
            "matrix_world": [list(row) for row in world], "view_matrix": [list(row) for row in world.inverted()],
            "projection_matrix": [list(row) for row in projection], "aspect": width / height, "details": details}


def _camera(window, primary, item, points, epoch, resolution):
    """The exact camera for one validated views item."""
    scene_uid = window.scene.session_uid
    kind = framing_kind(item)
    if kind == "REUSE":
        camera = view_cache.cameras.resolve(item, epoch=epoch, scene_uid=scene_uid)
        camera["reused_from"] = item
        return camera
    if kind == SCENE_CAMERA:
        return _scene_camera(window, epoch, resolution)
    if kind == FIT:
        rows = [list(row) for row in primary.spaces.active.region_3d.view_matrix]
        return _fitted_camera(points, basis_from_view_matrix(rows), FIT, epoch, scene_uid)
    return _fitted_camera(points, axis_basis(AXIS_DIRECTIONS[item]), "AXIS:" + item, epoch, scene_uid)


def _plan_views(window, primary, checked, objects, targets, epoch, viewport, references, *, explicit_resolution=False):
    """Cameras, sizes, cache keys and cache hits; returns (plans, truncated). Free cameras: view_free_camera."""
    from . import view_isolate
    locked_sheet_cams = view_isolate.resolve_locked_sheet_cameras(checked, epoch, window.scene.session_uid)
    points, truncated, shared = None, False, {}
    if locked_sheet_cams is None and any(framing_kind(item) in ("AXIS", FIT) or (type(item) is dict and "axis" in item) for item in checked["views"]):
        points, truncated = _framing_points(window, objects)
        shared["target_points"] = points
    plans = []
    for index, item in enumerate(checked["views"]):
        if locked_sheet_cams is not None:
            camera, facts = locked_sheet_cams[index], {}
        else:
            camera, facts = view_free_camera.plan(window, references, index, item, shared, epoch, checked["resolution"],
                                                  explicit_resolution=explicit_resolution)
            camera = camera or _camera(window, primary, item, points, epoch, checked["resolution"])
        locked_sz = camera.pop("locked_tile_size", None)
        if locked_sz is not None:
            width, height = locked_sz
        else:
            from .view_diag_math import sheet_tile_size
            width, height = (sheet_tile_size(checked["resolution"], camera["aspect"], len(checked["views"]))
                             if checked.get("sheet") else output_size(camera.get("output_resolution", checked["resolution"]), camera["aspect"]))
        if facts.get("pair") is not None:   # Side by side: halves fitted to a deliverable picture.
            width, height = view_compare.fitted(width, height, item)
        plans.append(dict(facts, item=item, camera=camera, width=width, height=height, key=None, cached=None))
    if checked.get("sheet") and locked_sheet_cams is None:
        equalize_turnaround_cameras(plans)
    for plan in plans:
        uncached = bool(plan.get("pair") or checked.get("isolate") or checked.get("against"))
        plan["key"] = None if uncached else view_cache.image_key(  # Pair/isolate/against always draw live scene pixels.
            scene_uid=window.scene.session_uid, epoch=epoch, view_layer=window.view_layer.angelo_lifetime,
            frame=window.scene.frame_current, viewport=viewport, targets=checked["targets"],
            revisions=[target["revision"] for target in targets], shading=checked["shading"],
            size=(plan["width"], plan["height"]), camera=plan["camera"])
        plan["cached"] = view_cache.images.get(plan["key"])
    view_compare.prepare(plans, window, objects, references=references)  # Each pair's image (and OUTLINE's silhouettes) before drawing.
    return plans, truncated


def _draw_all(window, area, shading, jobs, pool):
    """Draw every (index, camera, width, height, encode) job; return encode futures."""
    import gpu
    space, region = area.spaces.active, window_region(area)
    scene, layer = window.scene, window.view_layer
    overrides, offscreens, futures, failed = DisplayOverrides(), {}, {}, False
    fresh = own_offscreen_per_draw(scene, layer, shading)  # No earlier draw to blur toward (view_blur).
    try:
        overrides.apply(space.shading, SHADING[shading])
        overrides.apply(space.overlay, OVERLAY.get(shading, (("show_overlays", False),)))
        overrides.apply(space.uv_checker, UV_CHECKER.get(shading, UV_CHECKER_OFF))
        for view_region in (tuple(space.region_quadviews) or (space.region_3d,)):
            overrides.apply(view_region, (("use_clip_planes", False),))
        for index, camera, width, height, encode in jobs:
            if fresh and (width, height) in offscreens:
                view_capture_pool.release_offscreen(offscreens.pop((width, height)), width, height, fresh=True)
            offscreen = offscreens.get((width, height))
            if offscreen is None:
                offscreen = offscreens[(width, height)] = view_capture_pool.acquire_offscreen(
                    gpu, width, height, fresh=fresh, key=view_capture_pool.pool_key(window, width, height))
            offscreen.draw_view3d(scene, layer, space, region, Matrix(camera["view_matrix"]),
                                  Matrix(camera["projection_matrix"]), do_color_management=True)
            buffer = offscreen.texture_color.read()
            buffer.dimensions = width * height * 4
            raw = memoryview(buffer).cast("B").tobytes()
            if encode is encode_png:
                futures[index] = pool.submit(encode_png, raw, width, height, bottom_up=True)
            else:
                futures[index] = pool.submit(encode, raw, width, height)
    except Exception:
        failed = True
        raise
    finally:
        for (width, height), offscreen in offscreens.items():
            view_capture_pool.release_offscreen(offscreen, width, height, fresh=fresh, broken=failed,
                                                key=view_capture_pool.pool_key(window, width, height))
        overrides.restore()
    return futures, overrides.unavailable


def _public_camera(camera):
    def rounded(matrix):
        return [[round(float(value), 7) for value in row] for row in matrix]
    result = {"source": camera["source"], "projection": camera["projection"],
              "matrix_world": rounded(camera["matrix_world"]),
              "projection_matrix": rounded(camera["projection_matrix"])}
    result.update(camera["details"])
    if camera.get("reused_from"):
        result["reused_from"] = camera["reused_from"]
    return result


def _capture(window, area, shading, plans):
    """Draw cache misses and wait for their PNGs; the artist display is restored first."""
    jobs = [(index, plan["camera"], plan["width"], plan["height"], plan.get("encode", encode_png))
            for index, plan in enumerate(plans) if plan["cached"] is None]
    capture = {"encoded": {}, "unavailable": [], "compiling": False, "draw_wall_ms": 0.0,
               "encode_wait_wall_ms": 0.0}
    if not jobs:
        return capture
    started = time.perf_counter()
    pool = view_capture_pool.png_pool()
    with view_capture_pool.draw_context():   # Background: allocate, draw, read and release under one GPU context.
        futures, capture["unavailable"] = _draw_all(window, area, shading, jobs, pool)
    capture["compiling"] = shading in EEVEE_SHADINGS and _shaders_pending(window, area)
    drawn = time.perf_counter()
    capture["encoded"] = {index: future.result() for index, future in futures.items()}
    capture["draw_wall_ms"] = (drawn - started) * 1000
    capture["encode_wait_wall_ms"] = (time.perf_counter() - drawn) * 1000
    return capture


def cleanup():
    """Free pooled GPUOffScreens and shut down the persistent PNG worker pool."""
    view_capture_pool.cleanup()


def _shaders_pending(window, area):
    """Whether a material the scene draws through ``area`` has no shader yet or one still queued once a view is drawn
    (the picture may show its placeholder): the scene's own shader state, which an agent's view waits on before it
    draws (``view_warm.state``). Blender's ``SHADER_COMPILATION`` flag decides only where that state cannot be read:
    it is also up for another scene's or an optimization compile and, on Vulkan, for every pipeline a draw since the
    last redraw built, this view's own included, each complete once its draw returns."""
    found = view_warm.state(window, area)
    if found is not None:
        return bool(found[1] or found[2])
    return bool(bpy.app.is_job_running("SHADER_COMPILATION"))


def _remember(plans, views, encoded, cacheable, sheet_cameras=None):
    """Admit REUSE cameras for every view; cache only certain, fresh drawings."""
    for vid, cam in (sheet_cameras or {}).items():
        view_cache.cameras.remember(vid, cam)
    if sheet_cameras:
        for index, plan in enumerate(plans):
            if plan["key"] is not None and plan["cached"] is None and cacheable:
                camera = {k: v for k, v in plan["camera"].items() if k not in ("reused_from", "output_resolution")}
                view_cache.images.put(plan["key"], encoded[index], plan["width"], plan["height"], camera)
        return
    for index, (plan, view) in enumerate(zip(plans, views)):
        camera = {key: value for key, value in plan["camera"].items()
                  if key not in ("reused_from", "output_resolution")}
        view_cache.cameras.remember(view["view_id"], camera)
        if plan["key"] is not None and plan["cached"] is None and cacheable:
            view_cache.images.put(plan["key"], encoded[index], plan["width"], plan["height"], camera)


def execute(window, args, references, controller=None, wait_shaders=False):
    """Capture 1-3 views, or up to six reference pairs; never edits scene data, selection, mode or frame.

    RENDERED is not drawn here: ``view_render`` renders it as a background job and returns a pending result
    (``controller`` is the conversation that waits for it); with other cameras too, ``view_split``. With
    ``wait_shaders`` (the agent's tool), MATERIAL and LIT never compile the scene's new shaders on the main thread
    (``view_warm``); other callers draw at once as before."""
    wall, cpu = time.perf_counter(), time.process_time()
    checked = validate_view(TOOL_NAME, args)
    if references is None:
        raise coded(RuntimeError("Bind a conversation reference store before capturing views"), "OWNERSHIP")
    if checked["shading"] == RENDERED:
        from . import view_render, view_split
        if checked["views"] != [SCENE_CAMERA]:   # The others drawn LIT (view_spec.rendered_split).
            return view_split.begin(window, args, references, controller, wait_shaders)
        return view_render.begin(window, checked, references, controller)
    if wait_shaders and checked["shading"] in EEVEE_SHADINGS and not tool_running(window) and not getattr(bpy.app, "background", False):
        pending = view_warm.view(window, args, references, controller, checked["shading"] == "LIT")
        if pending is not None:
            return pending
    if "frames" in checked:  # A strip over several frames (view_motion, doc/angelo/view_sources.rst).
        from . import view_motion
        return view_motion.execute(window, checked, references, controller)
    if tool_running(window):
        raise coded(RuntimeError("Finish the current Blender interaction before capturing a view"), "WRITER_BUSY")
    areas = _view3d_areas(window)
    area = _draw_area(areas)
    region = window_region(area)
    with bpy.context.temp_override(window=window, area=area, region=region):
        # Evaluate already-tagged edits so bounds and pixels show current state.
        window.view_layer.update()
        # Read before any handle/revision work: an ID replacement detected while
        # observing rotates the epoch, which the final check below rejects.
        epoch = scene_queries.document_epoch()
        objects, targets = _targets(window, checked["targets"])
        viewport, uncertainty = _viewport_state(area.spaces.active, checked["shading"])
        if any(not target["visible"] for target in targets):
            uncertainty.append({"code": "target_hidden", "detail": "A target is hidden in this view layer and is not drawn"})
        plans, truncated = _plan_views(window, areas[0], checked, objects, targets, epoch, viewport, references,
                                       explicit_resolution="resolution" in args)
        if truncated:
            uncertainty.append({"code": "framing_bounds_truncated",
                                "detail": "Instance bounds exceeded the scan budget; the frame may crop content"})
        uncertainty.extend(view_free_camera.notes(plans))
        python = None  # Add-on Python the display writes let run (view_policy); WEIGHT, DEPTH, SILHOUETTE, cache hits write none.
        if checked["shading"] in (WEIGHT, DEPTH, SILHOUETTE):   # The host draws the targets itself (view_weights, view_depth, view_isolate).
            from . import view_depth, view_isolate, view_weights
            handler = view_weights if checked["shading"] == WEIGHT else (view_depth if checked["shading"] == DEPTH else view_isolate)
            capture = (handler.capture_silhouette if checked["shading"] == SILHOUETTE else handler.capture)(
                window, plans, objects, checked)
            uncertainty.extend(capture["uncertainty"])
        else:
            isolate = bool(checked.get("isolate"))
            if any(plan["cached"] is None for plan in plans):
                from . import view_isolate
                extra_k = view_isolate.ISOLATE_KEYS if isolate else ()
                python = view_policy.admit_display(area.spaces.active, checked["shading"], controller,
                                                   force_dirties=isolate, extra_keys=extra_k)
            if isolate:
                from . import view_isolate
                with view_isolate.isolate_targets(window, objects):
                    capture = _capture(window, area, checked["shading"], plans)
            else:
                capture = _capture(window, area, checked["shading"], plans)
        uncertainty.extend(view_compare.notes(plans))  # OUTLINE's, known once its pictures are made.
        uncertainty.extend(view_warm.notes(window, checked["shading"]))   # Materials Blender failed to compile.
        if capture["unavailable"]:
            uncertainty.append({"code": "studio_light_unavailable",
                                "detail": "The built-in studio light is not installed; the artist's selection was used"})
        if capture["compiling"]:
            uncertainty.append({"code": "shaders_compiling",
                                "detail": "Shader compilation was still pending after capture; some materials may show placeholders"})
        if scene_queries.document_epoch() != epoch:
            raise coded(RuntimeError("Document IDs were replaced during capture; search the scene and view again"),
                        "STALE_REVISION")
    provenance, provenance_error = None, None
    try:
        from . import review_provenance
        provenance = review_provenance.capture_scene_provenance(
            window.scene, objects=objects if objects else None,
        )
    except Exception as exc:  # noqa: BLE001 - capture never fails due to optional provenance metadata.
        provenance_error = f"{type(exc).__name__}: {exc}"
    from . import view_isolate
    views, sheet_cams, prov_embedded = view_isolate.finalize_diagnostic_views(
        references, plans, capture["encoded"], checked, public_camera_fn=_public_camera,
        provenance=provenance, window=window, objects=objects, epoch=epoch, scene_uid=window.scene.session_uid,
    )
    prov_summary = (
        {
            "input_digest": provenance["input_digest"], "frame": provenance["inputs"].get("frame"),
            "meshes": len(provenance["inputs"].get("meshes") or ()),
            "atlases": len(provenance["inputs"].get("atlases") or ()),
            "where": "png_itxt" if prov_embedded else "receipt_only",
        }
        if provenance is not None else None
    )
    # LIT/WEIGHT/DEPTH/SILHOUETTE/isolate/against are never cached as raw static images.
    _remember(plans, views, capture["encoded"],
              cacheable=not uncertainty and not checked.get("isolate") and not checked.get("against") and checked["shading"] not in (LIT, WEIGHT, DEPTH, SILHOUETTE),
              sheet_cameras=sheet_cams)
    side_effects = []
    if viewport.rendered and capture["encoded"]:
        # Only reachable when every 3D Viewport in the window is in Rendered shading.
        side_effects.append({"code": "rendered_viewport_progress_reset",
                             "detail": "Temporarily changing the Rendered viewport's shading restarts its render progress"})
    resolutions = {plan["camera"].get("output_resolution", checked["resolution"]) for plan in plans}
    result = {
        "success": True, "read_only": True, "scene_changed": False, "document_epoch": epoch,
        "scene": window.scene.name[:128], "frame": window.scene.frame_current,
        "coverage": "TARGETS" if targets else "VISIBLE_SCENE", "targets": targets, "views": views,
        "shading": checked["shading"],
        "resolution": next(iter(resolutions), checked["resolution"]) if len(resolutions) == 1 else checked["resolution"],
        "captured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds"),
        "uncertain": bool(uncertainty), "uncertainty": uncertainty, "side_effects": side_effects,
        "timing": {"capture_wall_ms": round((time.perf_counter() - wall) * 1000, 3),
                   "process_cpu_ms": round((time.process_time() - cpu) * 1000, 3),
                   "draw_wall_ms": round(capture["draw_wall_ms"], 3),
                   "encode_wait_wall_ms": round(capture["encode_wait_wall_ms"], 3)},
        "cache": view_cache.images.stats(),
        "provenance": prov_summary,
        "provenance_error": provenance_error,
        "note": ("Actual native pixels. Visible neighbors may appear; nearer geometry is cut away for fitted views. "
                 "Not a final render, and not authority for edits or sculpt pixel targeting."),
    }
    if checked["shading"] == WEIGHT:
        from .view_weights import NOTE
        result.update(weights=capture["weights"], note=NOTE)
    elif checked["shading"] == DEPTH:
        from .view_depth import NOTE
        result["note"] = NOTE
    elif checked["shading"] == SILHOUETTE:
        result["note"] = view_isolate.SILHOUETTE_NOTE
    elif checked["shading"] == ATTRIBUTE:
        result["note"] = ("Workbench solid colours from each mesh's active colour attribute (uniform where a mesh "
                          "has none), viewport data. " + result["note"])
    if checked["shading"] == "MATERIAL":
        result["material_preview"] = {"engine": "EEVEE", "lighting": "BUILTIN_HDRI",
                                      "hdri": "artist selection" if capture["unavailable"] else "forest.exr",
                                      "shader_compilation": "SYNCHRONOUS_VIEWPORT_IMAGE_RENDER"}
    elif checked["shading"] == LIT:
        engine = window.scene.render.engine
        result["lit_preview"] = {"engine": "EEVEE", "lighting": "SCENE_LIGHTS_AND_WORLD", "scene_engine": engine,
                                 "approximation": not engine.startswith("BLENDER_EEVEE")}
        result["note"] = ("Actual native pixels drawn by EEVEE with the scene's own lights and world, on viewport "
                          "data (viewport modifier levels, no compositing)%s. Visible neighbors may appear; nearer "
                          "geometry is cut away for fitted views. RENDERED renders the scene camera exactly." % (
                              "" if engine.startswith("BLENDER_EEVEE") else
                              ": an approximation of this %s scene, whose volumes, displacement and light "
                              "transport EEVEE draws differently" % engine))
        if window.scene.render.film_transparent:
            # The viewport read is opaque: where a render is transparent, this draw is black.
            result["lit_preview"]["transparent_film"] = True
            result["note"] += (" The scene's film is transparent: its world is not drawn, and the black background "
                               "here is transparent in a render (RENDERED shows it over a checkerboard).")
    if checked["shading"] in EEVEE_LOOKS and scene_blurs(window.scene, window.view_layer):
        # The scene renders with motion blur; this viewport look shows none, by design (view_blur).
        result["material_preview" if checked["shading"] == "MATERIAL" else "lit_preview"]["motion_blur"] = NOT_DRAWN
    result["note"] += view_compare.note(plans)
    if checked.get("isolate"):
        result["isolated"] = True
        result["note"] += " Isolated to targets (non-target geometry temporarily hidden; scene lights/world kept; occlusion/emission from hidden meshes omitted)."
    if checked.get("sheet"):
        result["sheet"] = True
    return view_policy.disclose(result, python)
