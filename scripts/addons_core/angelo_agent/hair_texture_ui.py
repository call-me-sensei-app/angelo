# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hair Texture sidebar, layer dialogs and brush settings. The material owns all persistent paint."""

import bpy
from bpy.props import EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty

from . import hair_texture_ops as paint, hair_texture_tool as tool, live_windows
from .ui_text import iface_, n_, rpt_

TAB = n_("Hair")
MODES = (
    ("TIP", n_("Tip"), n_("Fill from the stroke to the tip")),
    ("ROOT", n_("Root"), n_("Fill from the stroke to the root")),
    ("LOOP", n_("Loop"), n_("Close the stroke and fill inside it")),
    ("LINE", n_("Brush"), n_("Paint along the stroke")),
)
TARGETS = (
    ("COLOR", n_("Color"), n_("Paint on the selected Marks layer")),
    ("ERASE", n_("Erase"), n_("Erase color on the selected Marks layer")),
    ("REVEAL", n_("Reveal"), n_("Paint white on the layer mask")),
    ("HIDE", n_("Hide"), n_("Paint black on the layer mask")),
)
LAYER_TYPES = (
    ("MARKS", n_("Marks"), n_("Draw filled shapes and brush strokes")),
    ("GRADIENT", n_("Gradient"), n_("Blend two colors along or across each strand")),
    ("FILL", n_("Fill"), n_("Color every strand in this material slot")),
)
RESOLUTIONS = (("512", "512", ""), ("1024", "1024", ""), ("2048", "2048", ""))


class ANGELO_PG_hair_brush(bpy.types.PropertyGroup):
    bl_description = ""
    layer: StringProperty(name="Active Layer", maxlen=48)
    resolution: EnumProperty(name="Atlas Size", items=RESOLUTIONS, default="1024")
    mode: EnumProperty(name="Stroke", items=MODES)
    target: EnumProperty(name="Paint", items=TARGETS)
    color: FloatVectorProperty(name="Color", subtype="COLOR", size=4, min=0, max=1, default=(1, 1, 1, 1))
    radius: FloatProperty(name="Brush Radius", min=0.002, max=0.25, default=0.04)
    softness: FloatProperty(name="Softness", subtype="FACTOR", min=0, max=1, default=0.15)
    fade_start: FloatProperty(name="Fade at Stroke", subtype="FACTOR", min=0, max=1)
    fade_end: FloatProperty(name="Fade at Edge", subtype="FACTOR", min=0, max=1)


def _selection(context):
    layers = paint.layer_summary(context.active_object.active_material)
    name = context.window_manager.angelo_hair_brush.layer
    index = next((i for i, layer in enumerate(layers) if layer["name"] == name), len(layers) - 1)
    return layers, index


def show(window, area):
    from . import sidebar_tab
    sidebar_tab.show(window, area, TAB)


class ANGELO_OT_hair_texture_show(bpy.types.Operator):
    bl_idname = "angelo.hair_texture_show"
    bl_label = "Hair Texture"
    bl_description = "Show strand fills, brush strokes, masks and gradients in the Hair sidebar"

    def execute(self, context):
        area = context.area if context.area and context.area.type == "VIEW_3D" else live_windows.largest_area(context.window)
        if not area:
            self.report({"WARNING"}, rpt_("Open a 3D Viewport to paint hair"))
            return {"CANCELLED"}
        show(context.window, area)
        return {"FINISHED"}


class ANGELO_OT_hair_texture_select(bpy.types.Operator):
    bl_idname = "angelo.hair_texture_select"
    bl_label = "Select Hair Texture Layer"
    bl_description = "Make this the active hair texture layer"
    layer: StringProperty(name="Layer", maxlen=48)

    def execute(self, context):
        context.window_manager.angelo_hair_brush.layer = self.layer
        return {"FINISHED"}


class ANGELO_OT_hair_texture_layer(bpy.types.Operator):
    bl_idname = "angelo.hair_texture_layer"
    bl_label = "Hair Texture Layer"
    bl_description = "Edit an individual hair texture layer and regenerate the packed texture"
    bl_options = {"UNDO"}

    action: StringProperty(options={"SKIP_SAVE"}, default="ADD")
    layer: StringProperty(name="Layer", maxlen=48, options={"SKIP_SAVE"})
    anchor: StringProperty(name="Anchor", maxlen=48, options={"SKIP_SAVE"})
    layer_type: EnumProperty(name="Type", items=LAYER_TYPES, options={"SKIP_SAVE"})
    color: FloatVectorProperty(name="Color", size=4, subtype="COLOR", min=0, max=1, default=(0.04, 0.02, 0.12, 1))
    end_color: FloatVectorProperty(name="End Color", size=4, subtype="COLOR", min=0, max=1,
                                   default=(0.42, 0.16, 0.68, 1))
    axis: EnumProperty(name="Direction", items=(("STRAND", n_("Root to Tip"), ""), ("ACROSS", n_("Across"), ""),
                                               ("HEIGHT", n_("Height"), n_("Top to bottom in local Z"))))
    start: FloatProperty(name="Start", subtype="FACTOR", min=0, max=1, default=0)
    end: FloatProperty(name="End", subtype="FACTOR", min=0, max=1, default=1)
    variation: FloatProperty(name="Vary per Strand", subtype="FACTOR", min=0, max=1, default=0)
    hue: FloatProperty(name="Hue", subtype="FACTOR", min=0, max=1, default=1)
    saturation: FloatProperty(name="Saturation", subtype="FACTOR", min=0, max=1, default=0.2)
    value: FloatProperty(name="Value", subtype="FACTOR", min=0, max=1, default=0.5)
    seed: IntProperty(name="Seed", min=0, max=65535)
    opacity: FloatProperty(name="Opacity", subtype="FACTOR", min=0, max=1, default=1)
    mask: EnumProperty(name="Base Mask", items=(("WHITE", n_("White"), n_("Start fully revealed")),
                                                ("BLACK", n_("Black"), n_("Start fully hidden"))))

    @classmethod
    def poll(cls, context):
        return tool.identity(context) is not None

    def invoke(self, context, event):
        self._binding = tool.identity(context)
        layers, index = _selection(context)
        if self.action == "ADD":
            names = {layer["name"] for layer in layers}
            base = iface_(next(name for key, name, _ in LAYER_TYPES if key == self.layer_type))
            self.layer = base
            number = 2
            while self.layer in names:
                self.layer = f"{base} {number}"
                number += 1
        elif self.action == "UPDATE" and index >= 0:
            self.layer = layers[index]["name"]
            for key, value in layers[index]["settings"].items():
                if key not in {"visible", "anchor"}:
                    setattr(self, key, value)
        elif self.action == "REMOVE":
            return context.window_manager.invoke_confirm(self, event)
        else:
            return self.execute(context)
        return context.window_manager.invoke_props_dialog(self, width=340)

    def draw(self, context):
        box = self.layout
        box.use_property_split = True
        box.use_property_decorate = False
        if self.action == "ADD":
            box.prop(self, "layer")
        else:
            box.label(text=self.layer, translate=False, icon="TEXTURE")
        box.prop(self, "opacity")
        box.prop(self, "mask", expand=True)
        if self.layer_type != "MARKS":
            box.prop(self, "color")
            if self.layer_type == "GRADIENT":
                box.prop(self, "end_color")
                box.prop(self, "axis")
                box.prop(self, "start")
                box.prop(self, "end")
            box.prop(self, "variation")
            if self.variation:
                box.prop(self, "hue")
                box.prop(self, "saturation")
                box.prop(self, "value")
                box.prop(self, "seed")

    def execute(self, context):
        if hasattr(self, "_binding") and self._binding != tool.identity(context):
            self.report({"WARNING"}, rpt_("The hair target changed. Select the layer again"))
            return {"CANCELLED"}
        brush = context.window_manager.angelo_hair_brush
        obj = context.active_object
        layers, index = _selection(context)
        name = self.layer or (layers[index]["name"] if layers else "")
        params = {"slot_index": obj.active_material_index, "layer": name, "operation": self.action}
        if self.action in {"ADD", "UPDATE"}:
            params["settings"] = {
                "layer_type": self.layer_type, "color": list(self.color), "end_color": list(self.end_color),
                "axis": self.axis, "start": self.start, "end": self.end, "variation": self.variation,
                "hue": self.hue, "saturation": self.saturation, "value": self.value,
                "seed": self.seed, "opacity": self.opacity, "mask": self.mask,
            }
            if not layers:
                params["resolution"] = int(brush.resolution)
        elif self.action == "ANCHOR":
            params.update(operation="UPDATE", settings={"anchor": self.anchor or None})
        elif self.action == "TOGGLE":
            layer = next((item for item in layers if item["name"] == name), None)
            if not layer:
                return {"CANCELLED"}
            params.update(operation="UPDATE", settings={"visible": not layer["settings"]["visible"]})
        elif self.action in {"UP", "DOWN"}:
            params.update(operation="MOVE", to_index=index + (1 if self.action == "UP" else -1))
        try:
            receipt = paint.apply_texture(obj, params)
        except (ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if self.action == "ADD":
            brush.layer = name
            brush.target = "REVEAL" if self.mask == "BLACK" else "COLOR" if self.layer_type == "MARKS" else "HIDE"
        elif self.action == "REMOVE":
            brush.layer = (receipt["layer_names"] or [""])[-1]
        tool.preview(context)
        return {"FINISHED"}


def _button(layout, action, label, *, icon="NONE", name=""):
    op = layout.operator("angelo.hair_texture_layer", text=iface_(label) if label else "", translate=False, icon=icon)
    op.action, op.layer = action, name
    return op


class ANGELO_MT_hair_texture_anchor(bpy.types.Menu):
    bl_label = "Clip to Layer"
    bl_description = "Use the opacity of a lower layer as a live mask"

    def draw(self, context):
        layers, index = _selection(context)
        _button(self.layout, "ANCHOR", n_("None"), icon="UNLINKED")
        for item in reversed(layers[:index]):
            op = self.layout.operator("angelo.hair_texture_layer", text=item["name"], translate=False, icon="LINKED")
            op.action, op.anchor = "ANCHOR", item["name"]


class ANGELO_PT_hair_texture(bpy.types.Panel):
    bl_label = "Hair Texture"
    bl_description = "Paint each UV strand separately using editable layers"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = TAB

    def draw(self, context):
        layout = self.layout
        layout.use_property_decorate = False
        if tool.identity(context) is None:
            layout.label(text="Select a hair mesh in Object Mode", icon="INFO")
            return
        obj = context.active_object
        if not obj.data.uv_layers:
            layout.label(text="Unwrap the hair mesh first", icon="INFO")
            return
        brush = context.window_manager.angelo_hair_brush
        layers, index = _selection(context)
        if len(obj.material_slots) > 1:
            layout.template_list("MATERIAL_UL_matslots", "", obj, "material_slots", obj, "active_material_index", rows=2)
        if not layers:
            layout.prop(brush, "resolution")
        row = layout.row(align=True)
        for key, label, _ in LAYER_TYPES:
            _button(row, "ADD", label, icon="ADD").layer_type = key
        if layers:
            stack = layout.box()
            for i in reversed(range(len(layers))):
                item = layers[i]
                cfg = item["settings"]
                row = stack.row(align=True)
                _button(row, "TOGGLE", "", name=item["name"], icon="HIDE_OFF" if cfg["visible"] else "HIDE_ON")
                row.operator("angelo.hair_texture_select", text=item["name"], translate=False,
                             depress=i == index, icon="LINKED" if cfg["anchor"] else "TEXTURE").layer = item["name"]
                row.label(text=f"{cfg['opacity']:.0%}", translate=False)
            row = layout.row(align=True)
            _button(row, "UPDATE", n_("Settings"), icon="SETTINGS")
            up, down = row.row(align=True), row.row(align=True)
            up.enabled, down.enabled = index < len(layers) - 1, index > 0
            _button(up, "UP", "", icon="TRIA_UP")
            _button(down, "DOWN", "", icon="TRIA_DOWN")
            _button(row, "REMOVE", "", icon="X")
            cfg = layers[index]["settings"]
            if index > 0:
                row = layout.row(align=True)
                row.label(text="Clip to")
                row.menu("ANGELO_MT_hair_texture_anchor", text=cfg["anchor"] or iface_("None"),
                         icon="LINKED" if cfg["anchor"] else "UNLINKED", translate=False)
        layout.separator()
        layout.prop(brush, "target", expand=True)
        if brush.target == "COLOR":
            layout.prop(brush, "color")
        layout.prop(brush, "mode", expand=True)
        if brush.mode == "LINE":
            layout.prop(brush, "radius", slider=True)
        layout.prop(brush, "softness", slider=True)
        if brush.mode in {"TIP", "ROOT"}:
            row = layout.row(align=True)
            row.prop(brush, "fade_start", slider=True)
            row.prop(brush, "fade_end", slider=True)
        can_paint = (brush.target == "COLOR" if not layers else
                     cfg["visible"] and (cfg["layer_type"] == "MARKS" or brush.target in {"REVEAL", "HIDE"}))
        if not can_paint:
            layout.label(text="Select visible Marks or paint a mask", icon="INFO")
        row = layout.row()
        row.enabled = can_paint
        row.operator_context = "INVOKE_REGION_WIN"
        row.scale_y = 1.35
        row.operator("angelo.hair_texture_draw", icon="BRUSH_DATA")
        if layers and layers[index]["marks"]:
            row = layout.row(align=True)
            if layers[index]["flippable"]:
                _button(row, "FLIP_LAST", n_("Flip Last"), icon="ARROW_LEFTRIGHT")
            _button(row, "UNDO_LAST", n_("Undo Last"), icon="LOOP_BACK")


CLASSES = (ANGELO_PG_hair_brush, ANGELO_OT_hair_texture_show, ANGELO_OT_hair_texture_select,
           ANGELO_OT_hair_texture_layer, ANGELO_MT_hair_texture_anchor, ANGELO_PT_hair_texture,
           tool.ANGELO_OT_hair_texture_draw)
