# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unreal Engine 5.9 RenderEngine (``ANGELO_UNREAL``) for Angelo v3.0.0.

Replaces EEVEE in Rendered viewport mode and drives F12 / Render Animation using an out-of-process
``call-me-sensei-app/unreal-engine`` ``-AgentEditor`` worker over JSON-RPC 2.0 stdin/stdout pipes.
Contract: doc/angelo/unreal_render.rst.

Threading contract:
* All ``bpy`` reads and ``.glb`` exports execute on Blender's main thread inside ``view_update`` / ``render``.
* Viewport captures and PNG decoding run on a single coalescing worker thread using pure-Python/NumPy
  ``unreal_render_io.decode_png_linear_rgba`` (zero ``bpy``/``imbuf`` calls off the main thread).
* ``view_draw`` performs zero disk I/O and never blocks on the worker; it uploads ready linear float32 pixels
  to a cached ``gpu.types.GPUTexture`` and draws a fullscreen quad beneath Blender's native overlays.
"""

import threading
import weakref

import bpy
from bpy.types import RenderEngine

from . import app_hooks, grant_guard, owned_paths, render_extensions
from . import unreal_render_io as uio, unreal_render_math as umath
from . import unreal_render_scene as uscene, unreal_render_session as usession, unreal_render_ui as uui
from .ui_text import iface_, n_

ENGINE_ID = uui.ENGINE_ID
ENGINE_LABEL = uui.ENGINE_LABEL
SYNCING_STATUS = n_("Syncing scene to Unreal 5.9…")
RENDERING_STATUS = n_("Rendering in Unreal 5.9…")


def _vouch_trusted_executable(exe):
    if exe and not grant_guard.inside_agent_code():
        owned_paths.vouch_program(exe)


def _decode_viewport_pixels(png_path, color_management_mode="UNREAL_DIRECT", view_transform="Standard"):
    """Decode Unreal sRGB PNG to linear RGBA16F floats for ``bind_display_space_shader`` without double tonemapping."""
    mode = str(color_management_mode or "UNREAL_DIRECT").upper()
    vt = str(view_transform or "Standard")
    if mode == "SCENE_DISPLAY":
        return uio.decode_png_linear_rgba(png_path)
    if vt == "Raw":
        return uscene.decode_png_srgb_rgba(png_path)
    w, h, pixels = uio.decode_png_linear_rgba(png_path)
    if vt != "Standard":
        pixels = uscene.compensate_for_view_transform(pixels, vt)
    return w, h, pixels


def _assign_pass_pixels(render_pass, pixels):
    if hasattr(render_pass.rect, "foreach_set"):
        render_pass.rect.foreach_set(pixels)
    else:
        n = len(pixels)
        render_pass.rect = [(pixels[i], pixels[i + 1], pixels[i + 2], pixels[i + 3]) for i in range(0, n, 4)]


class _ViewportState:
    """Plain-Python per-viewport state stored outside Blender's C-backed ``StructRNA``."""

    __slots__ = (
        "lock", "pending", "running", "last_key", "frame_seq", "drawn_seq",
        "frame", "error", "scene_cache", "texture", "tex_size", "tex_cm_mode", "closed",
    )

    def __init__(self):
        self.lock = threading.Lock()
        self.pending = None
        self.running = False
        self.last_key = None
        self.frame_seq = 0
        self.drawn_seq = 0
        self.frame = None   # (width, height, flat_float32, color_management_mode)
        self.error = ""
        self.scene_cache = None   # (state, geo_hash, delta_hash, glb_path, cfg, vp_png)
        self.texture = None
        self.tex_size = (0, 0)
        self.tex_cm_mode = "UNREAL_DIRECT"
        self.closed = False


_VP_STATES = {}
_VP_STATES_LOCK = threading.Lock()


def _release_vp_state(key):
    with _VP_STATES_LOCK:
        st = _VP_STATES.pop(key, None)
    if st is not None:
        with st.lock:
            st.closed = True
            st.pending = None
            st.texture = None


def _vp_state_for(engine):
    key = engine.as_pointer() if hasattr(engine, "as_pointer") else id(engine)
    with _VP_STATES_LOCK:
        st = _VP_STATES.get(key)
        if st is None:
            st = _ViewportState()
            _VP_STATES[key] = st
            try:
                weakref.finalize(engine, _release_vp_state, key)
            except TypeError:
                pass
        return st


class ANGELO_RENDER_UNREAL(RenderEngine):
    bl_idname = ENGINE_ID
    bl_label = ENGINE_LABEL
    bl_description = "Real-time Lumen and Path Tracer rendering via a local Unreal Engine 5.9 AgentEditor worker"
    bl_use_preview = False
    # Final render() runs Unreal out-of-process and writes CPU pixels into render_pass.rect without
    # using Blender's GPU context (allowing headless / background F12 renders on GPU-less hosts);
    # view_draw() uses the active 3D viewport GPU context directly, just like Cycles.
    bl_use_gpu_context = False
    bl_use_eevee_workbench_preview = False

    def render(self, depsgraph):
        """Final render (F12 / Render Animation) through the local UE 5.9 ``-AgentEditor`` worker."""
        scene = depsgraph.scene_eval if hasattr(depsgraph, "scene_eval") else depsgraph.scene
        cfg = uui.settings_dict(scene)
        exe, _source, error = umath.resolve_executable(cfg["executable_path"])
        if not exe:
            self.report({"ERROR"}, error)
            return
        _vouch_trusted_executable(exe)
        try:
            mat_map = uscene.resolve_material_override_map(cfg["material_override_map"])
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return
        scale = float(scene.render.resolution_percentage) / 100.0
        width = max(64, int(round(scene.render.resolution_x * scale)))
        height = max(64, int(round(scene.render.resolution_y * scale)))
        if self.test_break():
            return
        self.update_stats(ENGINE_LABEL, iface_(SYNCING_STATUS))
        self.update_progress(0.1)

        session = usession.default_session()
        state, geo_hash, delta_hash = uscene.snapshot_scene(depsgraph)
        camera = uscene.extract_final_camera(depsgraph, width, height)
        ws = session.ensure_workspace()
        glb_path = ws["glb"]
        if session.needs_glb_export(geo_hash, glb_path):
            uscene.export_scene_glb(glb_path)
            session.mark_glb_exported(geo_hash)
        if self.test_break():
            return
        self.update_stats(ENGINE_LABEL, iface_(RENDERING_STATUS))
        self.update_progress(0.45)

        try:
            capture = session.sync_and_capture(
                executable=exe,
                project_path=cfg["project_path"],
                camera=camera,
                width=width,
                height=height,
                settle_frames=cfg["final_settle_frames"],
                view_mode=cfg["view_mode"],
                quality_mode=cfg["quality_mode"],
                use_hardware_ray_tracing=cfg["use_hardware_ray_tracing"],
                path_tracer_samples=cfg["path_tracer_samples"],
                low_memory=cfg["low_memory"],
                texture_pool_mb=cfg["texture_pool_mb"],
                rhi=cfg["graphics_rhi"],
                glb_path=glb_path,
                geo_hash=geo_hash,
                scene_state=state,
                delta_hash=delta_hash,
                output_png_path=ws["final_png"],
                use_project_look=cfg["use_project_look"],
                material_override_map=mat_map,
            )
            if self.test_break():
                return
            vt = getattr(getattr(scene, "view_settings", None), "view_transform", "Standard")
            fmt = getattr(getattr(scene.render, "image_settings", None), "file_format", "PNG")
            w, h, pixels = uscene.load_render_pass_rgba(
                capture["path"], width, height,
                color_management_mode=cfg["color_management_mode"],
                view_transform=vt, file_format=fmt,
            )
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return

        result = self.begin_result(0, 0, w, h)
        try:
            _assign_pass_pixels(result.layers[0].passes["Combined"], pixels)
        finally:
            self.end_result(result)
        self.update_progress(1.0)

    def view_update(self, context, depsgraph):
        """Main-thread scene delta capture for interactive Rendered 3D Viewport."""
        vp = _vp_state_for(self)
        scene = depsgraph.scene_eval if hasattr(depsgraph, "scene_eval") else depsgraph.scene
        cfg = uui.settings_dict(scene)
        try:
            cfg["material_override_map"] = uscene.resolve_material_override_map(cfg["material_override_map"])
        except Exception as exc:
            with vp.lock:
                vp.error = str(exc)
            return
        session = usession.default_session()
        state, geo_hash, delta_hash = uscene.snapshot_scene(depsgraph)
        ws = session.ensure_workspace()
        glb_path = ws["glb"]
        if session.needs_glb_export(geo_hash, glb_path):
            try:
                uscene.export_scene_glb(glb_path)
                session.mark_glb_exported(geo_hash)
            except Exception as exc:
                with vp.lock:
                    vp.error = str(exc)
                return
        with vp.lock:
            vp.scene_cache = (state, geo_hash, delta_hash, glb_path, cfg, ws["viewport_png"])
            vp.last_key = None

    def _enqueue_viewport_job(self, vp, job):
        engine_ref = weakref.ref(self)
        with vp.lock:
            vp.pending = job
            if vp.running:
                return
            vp.running = True

        def _worker():
            while True:
                with vp.lock:
                    if vp.closed:
                        vp.running = False
                        return
                    current = vp.pending
                    vp.pending = None
                    if current is None:
                        vp.running = False
                        return
                try:
                    capture = usession.default_session().sync_and_capture(**current["args"])
                    cm_mode = str(current.get("color_management_mode", "UNREAL_DIRECT")).upper()
                    vt = str(current.get("view_transform", "Standard") or "Standard")
                    w, h, pixels = _decode_viewport_pixels(capture["path"], cm_mode, vt)
                    with vp.lock:
                        vp.frame = (w, h, pixels, cm_mode)
                        vp.frame_seq += 1
                        vp.error = ""
                except Exception as exc:
                    with vp.lock:
                        vp.error = str(exc)
                engine = engine_ref()
                if engine is None:
                    return
                try:
                    engine.tag_redraw()
                except ReferenceError:
                    return

        thread = threading.Thread(target=_worker, daemon=True, name="AngeloUE59Viewport")   # i18n: thread name
        thread.start()

    def _draw_cached_texture(self, vp, context, depsgraph, frame_seq, frame_data):
        import gpu
        from gpu_extras.presets import draw_texture_2d

        if frame_data is not None:
            if len(frame_data) >= 4:
                w, h, pixels, cm_mode = frame_data[0], frame_data[1], frame_data[2], str(frame_data[3]).upper()
            else:
                w, h, pixels, cm_mode = frame_data[0], frame_data[1], frame_data[2], "UNREAL_DIRECT"
            if vp.texture is None or vp.tex_size != (w, h) or vp.drawn_seq != frame_seq:
                buf = gpu.types.Buffer("FLOAT", len(pixels), pixels)
                vp.texture = gpu.types.GPUTexture((w, h), format="RGBA16F", data=buf)
                vp.tex_size = (w, h)
                vp.tex_cm_mode = cm_mode
                vp.drawn_seq = frame_seq
            # v3.1.0: Drop duplicate CPU float32 copy once uploaded to GPU texture!
            with vp.lock:
                if vp.frame_seq == frame_seq:
                    vp.frame = None
        if vp.texture is None:
            return
        region = context.region
        gpu.state.blend_set("ALPHA_PREMULT")
        self.bind_display_space_shader(depsgraph.scene)
        draw_texture_2d(vp.texture, (0, 0), region.width, region.height)
        self.unbind_display_space_shader()
        gpu.state.blend_set("NONE")

    def view_draw(self, context, depsgraph):
        """Non-blocking viewport draw: schedules coalesced UE 5.9 capture and draws the latest GPU frame."""
        vp = _vp_state_for(self)
        region = context.region
        region_data = context.region_data
        with vp.lock:
            cache = vp.scene_cache
            frame_seq = vp.frame_seq
            frame_data = vp.frame
            error = vp.error
            last_key = vp.last_key
        if cache is not None and region is not None and region_data is not None:
            state, geo_hash, delta_hash, glb_path, cfg, vp_png = cache
            scene = depsgraph.scene_eval if hasattr(depsgraph, "scene_eval") else depsgraph.scene
            view_transform = str(getattr(getattr(scene, "view_settings", None), "view_transform", "Standard") or "Standard")
            exe, _src, resolve_err = umath.resolve_executable(cfg["executable_path"])
            if not exe:
                self.update_stats(ENGINE_LABEL, resolve_err)
            else:
                _vouch_trusted_executable(exe)
                scale = max(0.25, min(1.0, cfg["viewport_scale"]))
                w = max(64, int(round(region.width * scale)))
                h = max(64, int(round(region.height * scale)))
                camera = uscene.extract_viewport_camera(region_data, w, h)
                mat_map = cfg["material_override_map"]
                mat_key = tuple(sorted(mat_map.items())) if isinstance(mat_map, dict) else str(mat_map)
                cam_key = (
                    tuple(round(v, 2) for v in camera["location"]),
                    tuple(round(v, 2) for v in camera["rotation"]),
                    round(camera["fov"], 2),
                    w, h, geo_hash, delta_hash, cfg["quality_mode"], cfg["view_mode"],
                    cfg["color_management_mode"], view_transform, cfg["use_project_look"], mat_key,
                )
                if cam_key != last_key:
                    with vp.lock:
                        vp.last_key = cam_key
                    self._enqueue_viewport_job(vp, {
                        "color_management_mode": cfg["color_management_mode"],
                        "view_transform": view_transform,
                        "args": {
                            "executable": exe,
                            "project_path": cfg["project_path"],
                            "camera": camera,
                            "width": w,
                            "height": h,
                            "settle_frames": cfg["viewport_settle_frames"],
                            "view_mode": cfg["view_mode"],
                            "quality_mode": cfg["quality_mode"],
                            "use_hardware_ray_tracing": cfg["use_hardware_ray_tracing"],
                            "path_tracer_samples": cfg["path_tracer_samples"],
                            "low_memory": cfg["low_memory"],
                            "texture_pool_mb": cfg["texture_pool_mb"],
                            "rhi": cfg["graphics_rhi"],
                            "glb_path": glb_path,
                            "geo_hash": geo_hash,
                            "scene_state": state,
                            "delta_hash": delta_hash,
                            "output_png_path": vp_png,
                            "use_project_look": cfg["use_project_look"],
                            "material_override_map": mat_map,
                        },
                    })
        if error:
            self.update_stats(ENGINE_LABEL, error)
        elif frame_data is None and vp.texture is None:
            self.update_stats(ENGINE_LABEL, iface_(RENDERING_STATUS))
        else:
            self.update_stats("", "")
        if frame_data is not None or vp.texture is not None:
            self._draw_cached_texture(vp, context, depsgraph, frame_seq, frame_data)


_persistent = getattr(getattr(getattr(bpy, "app", None), "handlers", None), "persistent", lambda fn: fn)


@_persistent
@render_extensions.host_handler
def _on_load_pre(*_args):
    usession.default_session().stop(keep_workspace=True)


CLASSES = (ANGELO_RENDER_UNREAL,)


def register():
    uui.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    handlers = getattr(bpy.app, "handlers", None)
    load_pre = getattr(handlers, "load_pre", None)
    if load_pre is not None:
        app_hooks.add_handler(load_pre, _on_load_pre)
    # v3.1.0: Reclaim stale crashed Unreal scratch workspaces (>24h) off the main thread (interactive only).
    if not getattr(getattr(bpy, "app", None), "background", False):
        threading.Thread(target=uio.sweep_orphaned_scratch_dirs, daemon=True, name="AngeloUEScratchSweep").start()


def unregister():
    usession.stop_default_session()
    handlers = getattr(bpy.app, "handlers", None)
    load_pre = getattr(handlers, "load_pre", None)
    if load_pre is not None:
        app_hooks.remove_handler(load_pre, _on_load_pre)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    uui.unregister()
