# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene settings, Properties > Render panel, and worker controls for the Unreal 5.9 render engine.

Contract: doc/angelo/unreal_render.rst. Kept separate from ``unreal_render_engine.py`` so every module stays
well under Angelo's 500-line limit and UI definitions stay cohesive.
"""

from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from bpy.types import Operator, Panel, PropertyGroup

from . import unreal_render_math as umath, unreal_render_session as usession
from .ui_text import iface_, n_, rpt_

ENGINE_ID = "ANGELO_UNREAL"
ENGINE_LABEL = "Unreal 5.9"   # i18n: render engine product name, never translated

STATUS_STOPPED = n_("Stopped (starts automatically on render)")
STATUS_STARTING = n_("Starting Unreal 5.9 worker…")
STATUS_READY = n_("Ready (PID {pid})")
STATUS_ERROR = n_("Worker error: {error}")
STATUS_NO_BINARY = n_("Unreal 5.9 binary not found")
BINARY_AUTO = n_("Detected ({source}): {name}")
BINARY_MISSING = n_("Install or build call-me-sensei-app/unreal-engine, or set the binary path below.")
WORKER_RESTARTED = n_("Unreal 5.9 worker restarted")
WORKER_STOPPED = n_("Unreal 5.9 worker stopped")

class AngeloUnrealRenderSettings(PropertyGroup):
    bl_description = ""
    quality_mode: EnumProperty(
        name="Quality",
        description="Unreal Engine 5.9 lighting and rendering pipeline",
        items=(
            ("LUMEN_REALTIME", "Lumen Real-Time", "Fast real-time Lumen global illumination and reflections"),
            ("LUMEN_HIGH", "Lumen High", "Higher-quality Lumen GI, reflections, and Virtual Shadow Maps"),
            ("PATH_TRACER", "Path Tracer", "Unbiased Unreal Engine 5.9 hardware ray-traced path tracer"),
        ),
        default="LUMEN_REALTIME",
    )
    view_mode: EnumProperty(
        name="View Mode",
        description="Unreal Engine 5.9 viewport shading mode",
        items=(
            ("LIT", "Lit", "Full Lumen / lighting and post-processing"),
            ("DETAIL_LIGHTING", "Detail Lighting", "Neutral diffuse lighting inspection with normal maps"),
            ("LIGHTING_ONLY", "Lighting Only", "Direct and indirect lighting without albedo textures"),
            ("UNLIT", "Unlit", "Base colour without scene lighting"),
            ("WIREFRAME", "Wireframe", "Unreal wireframe shading"),
        ),
        default="LIT",
    )
    viewport_scale: FloatProperty(
        name="Viewport Scale",
        description="Resolution scale factor for interactive Rendered viewport frames",
        default=0.75,
        min=0.25,
        max=1.0,
        subtype="FACTOR",
    )
    viewport_settle_frames: IntProperty(
        name="Viewport Settle Frames",
        description="Temporal accumulation frames Unreal renders per viewport update",
        default=2,
        min=1,
        max=16,
    )
    final_settle_frames: IntProperty(
        name="Final Settle Frames",
        description="Temporal accumulation frames Unreal renders for F12 and animation frames",
        default=16,
        min=1,
        max=128,
    )
    path_tracer_samples: IntProperty(
        name="Path Tracer Samples",
        description="Samples per pixel when Quality is set to Path Tracer",
        default=32,
        min=1,
        max=4096,
    )
    use_hardware_ray_tracing: BoolProperty(
        name="Hardware Ray Tracing",
        description="Enable Lumen hardware ray tracing on supported GPUs",
        default=False,
    )
    low_memory: BoolProperty(
        name="Low-Memory Mode",
        description="Launch AgentEditor with -AgentEditorLowMem and a bounded texture pool",
        default=True,
    )
    texture_pool_mb: IntProperty(
        name="Texture Pool (MB)",
        description="VRAM texture streaming pool cap passed via -AgentEditorTexturePoolMB",
        default=1024,
        min=256,
        max=16384,
    )
    graphics_rhi: EnumProperty(
        name="Graphics RHI",
        description="Unreal Engine graphics backend",
        items=(
            ("AUTO", "Automatic", "Metal on macOS, Direct3D 12 on Windows, Vulkan on Linux"),
            ("METAL", "Apple Metal", "Apple Metal RHI (macOS)"),
            ("D3D12", "Direct3D 12", "Direct3D 12 RHI (Windows)"),
            ("VULKAN", "Vulkan", "Vulkan RHI (Linux / Windows)"),
        ),
        default="AUTO",
    )
    executable_path: StringProperty(
        name="Unreal 5.9 Binary",
        description="Path to AgentEditor / UnrealEditor binary or engine root folder (blank auto-detects)",
        default="",
        subtype="FILE_PATH",
    )
    project_path: StringProperty(
        name="Project Override",
        description="Optional .uproject file (leave blank to use Angelo's temporary scratch host project)",
        default="",
        subtype="FILE_PATH",
    )


def settings_dict(scene):
    """Plain dict copy of ``scene.angelo_unreal_render`` safe to pass across threads."""
    cfg = getattr(scene, "angelo_unreal_render", None)
    return {
        "quality_mode": getattr(cfg, "quality_mode", "LUMEN_REALTIME"),
        "view_mode": getattr(cfg, "view_mode", "LIT"),
        "viewport_scale": float(getattr(cfg, "viewport_scale", 0.75)),
        "viewport_settle_frames": int(getattr(cfg, "viewport_settle_frames", 2)),
        "final_settle_frames": int(getattr(cfg, "final_settle_frames", 16)),
        "path_tracer_samples": int(getattr(cfg, "path_tracer_samples", 32)),
        "use_hardware_ray_tracing": bool(getattr(cfg, "use_hardware_ray_tracing", False)),
        "low_memory": bool(getattr(cfg, "low_memory", True)),
        "texture_pool_mb": int(getattr(cfg, "texture_pool_mb", 1024)),
        "graphics_rhi": getattr(cfg, "graphics_rhi", "AUTO"),
        "executable_path": getattr(cfg, "executable_path", ""),
        "project_path": getattr(cfg, "project_path", ""),
    }


class ANGELO_OT_unreal_render_restart(Operator):
    bl_idname = "angelo.unreal_render_restart"
    bl_label = "Restart Unreal 5.9 Worker"
    bl_description = "Restart the background Unreal Engine 5.9 AgentEditor render worker"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        usession.default_session().stop(keep_workspace=False)
        self.report({"INFO"}, rpt_(WORKER_RESTARTED))
        return {"FINISHED"}


class ANGELO_OT_unreal_render_stop(Operator):
    bl_idname = "angelo.unreal_render_stop"
    bl_label = "Stop Unreal 5.9 Worker"
    bl_description = "Shut down the background Unreal Engine 5.9 AgentEditor render worker"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        usession.default_session().stop(keep_workspace=False)
        self.report({"INFO"}, rpt_(WORKER_STOPPED))
        return {"FINISHED"}


class ANGELO_PT_unreal_render(Panel):
    bl_label = "Unreal 5.9"
    bl_description = ""
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "render"
    COMPAT_ENGINES = {ENGINE_ID}

    @classmethod
    def poll(cls, context):
        return getattr(getattr(context, "scene", None), "render", None) is not None and \
            context.scene.render.engine == ENGINE_ID

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        cfg = context.scene.angelo_unreal_render
        snap = usession.default_session().status_snapshot()
        exe, source, _err = umath.resolve_executable(cfg.executable_path)

        box = layout.box()
        if not exe:
            box.label(text=iface_(STATUS_NO_BINARY), translate=False, icon="ERROR")
            box.label(text=iface_(BINARY_MISSING), translate=False)
        else:
            box.label(text=iface_(BINARY_AUTO, source=source, name=Path(exe).name), translate=False, icon="CHECKMARK")
            if snap["state"] == "ready" and snap["pid"]:
                box.label(text=iface_(STATUS_READY, pid=snap["pid"]), translate=False)
            elif snap["state"] == "starting":
                box.label(text=iface_(STATUS_STARTING), translate=False)
            elif snap["last_error"]:
                box.label(text=iface_(STATUS_ERROR, error=snap["last_error"][:100]), translate=False, icon="ERROR")
            else:
                box.label(text=iface_(STATUS_STOPPED), translate=False)

        layout.prop(cfg, "quality_mode")
        layout.prop(cfg, "view_mode")
        layout.prop(cfg, "viewport_scale")
        layout.prop(cfg, "viewport_settle_frames")
        layout.prop(cfg, "final_settle_frames")
        if cfg.quality_mode == "PATH_TRACER":
            layout.prop(cfg, "path_tracer_samples")
        else:
            layout.prop(cfg, "use_hardware_ray_tracing")
        layout.separator()
        layout.prop(cfg, "low_memory")
        if cfg.low_memory:
            layout.prop(cfg, "texture_pool_mb")
        layout.prop(cfg, "graphics_rhi")
        layout.prop(cfg, "executable_path")
        layout.prop(cfg, "project_path")
        col = layout.column(align=True)
        col.operator("angelo.unreal_render_restart", icon="FILE_REFRESH")
        col.operator("angelo.unreal_render_stop", icon="CANCEL")


_COMPAT_EXTRA_PANELS = frozenset({
    "EEVEE_MATERIAL_PT_context_material",
    "EEVEE_MATERIAL_PT_surface",
    "EEVEE_WORLD_PT_surface",
})
_COMPAT_EXCLUDE_PANELS = frozenset({
    "RENDER_PT_freestyle",
    "VIEWLAYER_PT_filter",
    "VIEWLAYER_PT_layer_passes",
    "VIEWLAYER_PT_freestyle",
})
_ADDED_COMPAT_PANELS = []


def _iter_compat_panels():
    for panel in bpy.types.Panel.__subclasses__():
        compat = getattr(panel, "COMPAT_ENGINES", None)
        if not isinstance(compat, set):
            continue
        name = panel.__name__
        if name in _COMPAT_EXCLUDE_PANELS or name.startswith("VIEWLAYER_PT_freestyle"):
            continue
        if "BLENDER_RENDER" in compat or name in _COMPAT_EXTRA_PANELS:
            yield panel


CLASSES = (
    AngeloUnrealRenderSettings,
    ANGELO_OT_unreal_render_restart,
    ANGELO_OT_unreal_render_stop,
    ANGELO_PT_unreal_render,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.angelo_unreal_render = PointerProperty(type=AngeloUnrealRenderSettings)
    _ADDED_COMPAT_PANELS.clear()
    for panel in _iter_compat_panels():
        if ENGINE_ID not in panel.COMPAT_ENGINES:
            panel.COMPAT_ENGINES.add(ENGINE_ID)
            _ADDED_COMPAT_PANELS.append(panel)


def unregister():
    for panel in _ADDED_COMPAT_PANELS:
        compat = getattr(panel, "COMPAT_ENGINES", None)
        if isinstance(compat, set):
            compat.discard(ENGINE_ID)
    _ADDED_COMPAT_PANELS.clear()
    if hasattr(bpy.types.Scene, "angelo_unreal_render"):
        del bpy.types.Scene.angelo_unreal_render
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
