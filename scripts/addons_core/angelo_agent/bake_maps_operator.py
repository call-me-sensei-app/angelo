# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lightweight registration module for ``bpy.ops.angelo.bake_maps``.

Kept free of NumPy, baking pipeline, and UI-card imports so ``scripts/startup/angelo_headless_bake.py``
can register ``ANGELO_OT_bake_maps`` during headless ``--background`` startup in ~1 ms instead of
loading the full baking stack (~1.5 s) before any script runs.
"""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator

DEFAULT_MARGIN = 16

_PACKING_ITEMS = (
    ("GLTF", "glTF (ORM)", "BaseColor, OcclusionRoughnessMetallic, and Normal"),
    ("UNITY", "Unity (MaskMap)", "BaseMap, MaskMap, and Normal"),
    ("UNREAL", "Unreal (ORM, DirectX)", "BaseColor, ORM, and DirectX Normal"),
    ("SEPARATE", "Separate Maps", "One image file per baked PBR channel"),
)
_FORMAT_ITEMS = (
    ("PNG", "PNG", "PNG image files"),
    ("OPEN_EXR", "OpenEXR", "OpenEXR floating-point image files"),
)
_DEPTH_ITEMS = (
    ("AUTO", "Auto", "Automatic bit depth per map"),
    ("8", "8-bit", "8-bit integer"),
    ("16", "16-bit", "16-bit integer / half-float"),
    ("32", "32-bit", "32-bit float (OpenEXR)"),
)
_SCRIPT_TRIGGER_PROPS = (
    "output", "resolution", "resolution_y", "packing", "maps", "format", "depth", "samples", "margin",
    "use_selected_to_active", "cage_object", "extrusion", "ray_distance", "create_material",
    "assign_material", "atlas", "incremental", "send_to_server", "run_now",
)


class BakeMapsProps:
    """RNA properties shared by ``ANGELO_OT_bake_maps`` for headless and scripted runs."""

    output: StringProperty(
        name="Output Folder", default="", subtype='DIR_PATH', options={'SKIP_SAVE'},
        description="Folder to write baked map files (empty in headless mode packs baked images internally)",
    )
    resolution: IntProperty(
        name="Resolution", default=1024, min=16, max=16384, options={'SKIP_SAVE'},
        description="Texture width in pixels (and height when Resolution Y is 0)",
    )
    resolution_y: IntProperty(
        name="Resolution Y", default=0, min=0, max=16384, options={'SKIP_SAVE'},
        description="Optional texture height in pixels (0 uses Resolution)",
    )
    packing: EnumProperty(
        name="Packing", items=_PACKING_ITEMS, default="GLTF", options={'SKIP_SAVE'},
        description="Channel packing preset for the exported texture set",
    )
    maps: StringProperty(
        name="Maps", default="", options={'SKIP_SAVE'},
        description="Comma-separated map names (empty auto-detects every map used by the materials)",
    )
    format: EnumProperty(
        name="Format", items=_FORMAT_ITEMS, default="PNG", options={'SKIP_SAVE'},
        description="Image file format for baked maps",
    )
    depth: EnumProperty(
        name="Depth", items=_DEPTH_ITEMS, default="AUTO", options={'SKIP_SAVE'},
        description="Bit depth per channel (AUTO selects per map)",
    )
    samples: IntProperty(
        name="Samples", default=0, min=0, max=4096, options={'SKIP_SAVE'},
        description="Cycles bake sample count (0 uses automatic defaults)",
    )
    margin: IntProperty(
        name="Margin", default=DEFAULT_MARGIN, min=0, max=512, options={'SKIP_SAVE'},
        description="UV island margin dilation in pixels",
    )
    use_selected_to_active: BoolProperty(
        name="Selected to Active", default=False, options={'SKIP_SAVE'},
        description="Bake other selected meshes onto the active mesh (high-to-low)",
    )
    cage_object: StringProperty(
        name="Cage Object", default="", options={'SKIP_SAVE'},
        description="Optional cage mesh object name for Selected to Active",
    )
    extrusion: FloatProperty(
        name="Extrusion", default=-1.0, min=-1.0, options={'SKIP_SAVE'},
        description="Ray cage extrusion (-1 measures automatically)",
    )
    ray_distance: FloatProperty(
        name="Max Ray Distance", default=-1.0, min=-1.0, options={'SKIP_SAVE'},
        description="Maximum ray distance (-1 measures automatically)",
    )
    create_material: BoolProperty(
        name="Create Material", default=True, options={'SKIP_SAVE'},
        description="Create a Principled baked material wired to the baked maps",
    )
    assign_material: BoolProperty(
        name="Assign Material", default=False, options={'SKIP_SAVE'},
        description="Replace each target mesh's materials with the newly created baked material",
    )
    atlas: BoolProperty(
        name="Shared Atlas", default=False, options={'SKIP_SAVE'},
        description="Bake all selected targets into one shared texture set",
    )
    incremental: BoolProperty(
        name="Dirty Tiles Only", default=True, options={'SKIP_SAVE'},
        description="Rebake only touched/changed UDIM tiles and keep clean tiles on disk",
    )
    send_to_server: BoolProperty(
        name="Send to Server", default=False, options={'SKIP_SAVE'},
        description="Offload this bake to the configured studio/cloud angelo-server in the background",
    )
    run_now: BoolProperty(
        name="Run Synchronously", default=False, options={'SKIP_SAVE'},
        description="Run synchronously without opening the interactive Bake Maps card",
    )


def attach_props(cls):
    """Copy RNA property annotations from ``BakeMapsProps`` onto ``cls`` without multiple inheritance
    (avoids metaclass conflicts when host tests import ``bake_maps_card`` with a mocked ``Operator``)."""
    annotations = dict(getattr(cls, "__annotations__", {}))
    annotations.update(BakeMapsProps.__annotations__)
    cls.__annotations__ = annotations
    return cls


def wants_headless(operator, *, background=None) -> bool:
    """Return True when ``angelo.bake_maps`` should execute synchronously rather than opening the GUI card."""
    is_bg = bpy.app.background if background is None else bool(background)
    if is_bg or getattr(operator, "run_now", False):
        return True
    if getattr(operator, "output", "").strip():
        return True
    props = getattr(operator, "properties", None)
    return props is not None and any(props.is_property_set(name) for name in _SCRIPT_TRIGGER_PROPS)


@attach_props
class ANGELO_OT_bake_maps(Operator):
    bl_idname = "angelo.bake_maps"
    bl_label = "Bake Maps"
    bl_description = ("Bake every PBR map the selected objects' materials use (base color, metallic, roughness, "
                      "normal, emission, alpha, AO, height) into a texture set")

    def execute(self, context):
        if getattr(self, "send_to_server", False):
            import json
            params = {
                "resolution": int(self.resolution),
                "resolution_y": int(self.resolution_y),
                "packing": str(self.packing),
                "maps": str(self.maps),
                "format": str(self.format),
                "depth": str(self.depth),
                "samples": int(self.samples),
                "margin": int(self.margin),
                "incremental": bool(self.incremental),
                "atlas": bool(self.atlas),
                "use_selected_to_active": bool(self.use_selected_to_active),
                "cage_object": str(self.cage_object),
                "extrusion": float(self.extrusion),
                "ray_distance": float(self.ray_distance),
            }
            if getattr(bpy.app, "background", False):
                self.report({"ERROR"}, "Remote compute server offload requires interactive human confirmation.")
                return {"CANCELLED"}
            return bpy.ops.angelo.server_offload_run(
                "INVOKE_DEFAULT",
                job_kind="BAKE",
                output_dir=str(self.output or ""),
                params_json=json.dumps(params),
            )
        if wants_headless(self):
            from . import bake_maps_headless
            return bake_maps_headless.execute_operator(self, context)
        from . import bake_maps_card
        return bake_maps_card.open_card_for_operator(self, context)
