# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hair Texture sidebar, layer dialogs and brush settings. The material owns all persistent paint."""

import bpy
from bpy.props import EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty

from . import hair_hm_ops as hm_ops, hair_texture_ops as paint, hair_texture_tool as tool, live_windows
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
    ("ADJUSTMENT", n_("Adjust"), n_("Non-destructive Hue / Saturation / Value adjustment layer")),
    ("IMAGE", n_("Image"), n_("Sample a loaded image across each strand")),
)
BLEND_MODES = (
    ("NORMAL", n_("Normal"), n_("Standard alpha over compositing")),
    ("MULTIPLY", n_("Multiply"), n_("Darken base hair with layer color")),
    ("SCREEN", n_("Screen"), n_("Brighten hair softly")),
    ("OVERLAY", n_("Overlay"), n_("Boost contrast across strands")),
    ("ADD", n_("Add"), n_("Additive sheen or highlight tint")),
)
CHANNELS = (
    ("COLOR", n_("Base Color"), n_("Paint hair albedo / color layers")),
    ("HM", n_("HM Shadow"), n_("Shape dynamic cel hair shadow & highlight thresholds")),
)
HM_ROLES = (
    ("SHADOW", n_("Shadow"), n_("Push painted strand area into cel shadow earlier")),
    ("HIGHLIGHT", n_("Highlight"), n_("Keep painted strand area lit / bright longer")),
    ("NEUTRAL", n_("Neutral"), n_("Reset HM shadow threshold back to 0.5")),
)
OUTPUT_MODES = (
    ("EMISSION_OVERLAY", n_("Overlay"), n_("Preview painted hair color directly over the shader")),
    ("ALBEDO_FEED", n_("Feed Shader"), n_("Route painted hair color into Principled / HM Cel Base Color")),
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
    hm_role: EnumProperty(name="HM Role", items=HM_ROLES, default="SHADOW")
    tilt: FloatProperty(name="Tilt", subtype="FACTOR", min=-1, max=1, default=0.0)
    jagged: FloatProperty(name="Jagged", subtype="FACTOR", min=0, max=1, default=0.0)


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
    channel: EnumProperty(name="Channel", items=CHANNELS, default="COLOR", options={"SKIP_SAVE"})
    blend_mode: EnumProperty(name="Blend", items=BLEND_MODES, default="NORMAL", options={"SKIP_SAVE"})
    output_mode: EnumProperty(name="Output", items=OUTPUT_MODES, default="EMISSION_OVERLAY", options={"SKIP_SAVE"})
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
    hue_shift: FloatProperty(name="Hue Shift", min=-0.5, max=0.5, default=0.0)
    sat_scale: FloatProperty(name="Saturation", min=0.0, max=2.5, default=1.0)
    val_scale: FloatProperty(name="Value", min=0.0, max=2.5, default=1.0)
    image_name: StringProperty(name="Image", maxlen=63, options={"SKIP_SAVE"})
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
            base = (iface_("HM Shadow") if self.channel == "HM" and self.layer_type == "MARKS"
                    else iface_(next(name for key, name, _ in LAYER_TYPES if key == self.layer_type)))
            self.layer = base
            number = 2
            while self.layer in names:
                self.layer = f"{base} {number}"
                number += 1
        elif self.action == "UPDATE" and index >= 0:
            self.layer = layers[index]["name"]
            for key, value in layers[index]["settings"].items():
                if key not in {"visible", "anchor"} and hasattr(self, key):
                    setattr(self, key, "" if value is None else value)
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
            box.prop(self, "channel", expand=True)
        else:
            box.label(text=self.layer, translate=False, icon="TEXTURE")
        if self.layer_type != "ADJUSTMENT":
            box.prop(self, "blend_mode")
        box.prop(self, "opacity")
        box.prop(self, "mask", expand=True)
        if self.layer_type == "ADJUSTMENT":
            box.prop(self, "hue_shift", slider=True)
            box.prop(self, "sat_scale", slider=True)
            box.prop(self, "val_scale", slider=True)
        elif self.layer_type == "IMAGE":
            box.prop_search(self, "image_name", bpy.data, "images")
        elif self.layer_type != "MARKS":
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
        if self.action == "SET_OUTPUT":
            params["output_mode"] = self.output_mode
        elif self.action in {"ADD", "UPDATE"}:
            params["settings"] = {
                "layer_type": self.layer_type, "channel": self.channel, "blend_mode": self.blend_mode,
                "color": list(self.color), "end_color": list(self.end_color),
                "axis": self.axis, "start": self.start, "end": self.end, "variation": self.variation,
                "hue": self.hue, "saturation": self.saturation, "value": self.value,
                "hue_shift": self.hue_shift, "sat_scale": self.sat_scale, "val_scale": self.val_scale,
                "image_name": self.image_name or None,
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
        cur_channel = layers[index]["settings"].get("channel", "COLOR") if 0 <= index < len(layers) else "COLOR"
        _button(self.layout, "ANCHOR", n_("None"), icon="UNLINKED")
        for item in reversed(layers[:index]):
            if item["settings"].get("channel", "COLOR") != cur_channel:
                continue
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
        for key, label in (("MARKS", n_("Marks")), ("GRADIENT", n_("Gradient")), ("FILL", n_("Fill"))):
            op = _button(row, "ADD", label, icon="ADD")
            op.layer_type, op.channel = key, "COLOR"
        row = layout.row(align=True)
        op_adj = _button(row, "ADD", n_("Adjust"), icon="COLOR")
        op_adj.layer_type, op_adj.channel = "ADJUSTMENT", "COLOR"
        op_img = _button(row, "ADD", n_("Image"), icon="IMAGE_DATA")
        op_img.layer_type, op_img.channel = "IMAGE", "COLOR"
        op_hm = _button(row, "ADD", n_("HM Shadow"), icon="SHADING_RENDERED")
        op_hm.layer_type, op_hm.channel = "MARKS", "HM"
        if layers:
            stack = layout.box()
            for i in reversed(range(len(layers))):
                item = layers[i]
                cfg = item["settings"]
                row = stack.row(align=True)
                _button(row, "TOGGLE", "", name=item["name"], icon="HIDE_OFF" if cfg["visible"] else "HIDE_ON")
                is_hm = cfg.get("channel", "COLOR") == "HM"
                icon = "SHADING_RENDERED" if is_hm else ("LINKED" if cfg["anchor"] else "TEXTURE")
                label = f"[HM] {item['name']}" if is_hm else item["name"]
                row.operator("angelo.hair_texture_select", text=label, translate=False,
                             depress=i == index, icon=icon).layer = item["name"]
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
            row = layout.row(align=True)
            row.label(text="Output")
            op_ov = _button(row, "SET_OUTPUT", n_("Overlay"))
            op_ov.output_mode = "EMISSION_OVERLAY"
            op_fd = _button(row, "SET_OUTPUT", n_("Feed Shader"))
            op_fd.output_mode = "ALBEDO_FEED"
        active_is_hm = bool(layers and layers[index]["settings"].get("channel", "COLOR") == "HM")
        layout.separator()
        layout.prop(brush, "target", expand=True)
        if brush.target == "COLOR":
            if active_is_hm:
                layout.prop(brush, "hm_role", expand=True)
                layout.prop(brush, "tilt", slider=True)
            else:
                layout.prop(brush, "color")
        layout.prop(brush, "mode", expand=True)
        if brush.mode == "LINE":
            layout.prop(brush, "radius", slider=True)
        layout.prop(brush, "softness", slider=True)
        if brush.mode in {"TIP", "ROOT"}:
            layout.prop(brush, "jagged", slider=True)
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


class ANGELO_PT_hair_hm_ring(bpy.types.Panel):
    bl_label = "Hair HM & Live Ring"
    bl_description = "Proxy-free hair normals, dynamic HM shadow maps, Live Ring layers, and 3D light gizmo"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = TAB

    def draw(self, context):
        layout = self.layout
        layout.use_property_decorate = False
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            layout.label(text="Select a hair mesh in Object Mode", icon="INFO")
            return
        pg = getattr(context.window_manager, "angelo_hair_hm", None)
        if pg is None:
            return
        mat = obj.active_material
        recipe = hm_ops.read_hm_recipe(mat)

        box = layout.box()
        box.label(text=iface_(n_("1. Hair Normals & HM Generate")), translate=False, icon="NORMALS_VERTEX")
        box.prop(pg, "normal_mode")
        row = box.row(align=True)
        row.prop(pg, "shader_mode", text="")
        row.prop(pg, "resolution", text="")
        row = box.row()
        row.scale_y = 1.3
        row.operator("angelo.hair_hm_generate_all", text=iface_(n_("Generate All (HM + Ring)")), translate=False, icon="SHADERFX")
        row = box.row(align=True)
        op_n = row.operator("angelo.hair_hm_normals", text=iface_(n_("Hair Normals")), translate=False, icon="NORMALS_VERTEX_FACE")
        op_n.mode = pg.normal_mode
        row.operator("angelo.hair_hm_light_gizmo", text=iface_(n_("Light Gizmo")), translate=False, icon="LIGHT_SUN")
        row = box.row(align=True)
        for act, lbl in (("RECOMPUTE", n_("Fix Strands")), ("SMOOTH", n_("Smooth")), ("FLIP", n_("Flip"))):
            op_f = row.operator("angelo.hair_hm_fix_strands", text=iface_(lbl), translate=False)
            op_f.action = act

        if recipe is None:
            layout.label(text="Generate HM first to unlock Live Ring sliders", icon="INFO")
            return

        sh_box = layout.box()
        sh_box.label(text=iface_(n_("2. HM Shadow Tuning")), translate=False, icon="SHADING_RENDERED")
        sh_box.prop(pg, "shadow_threshold", slider=True)
        sh_box.prop(pg, "shadow_softness", slider=True)
        sh_box.prop(pg, "hm_influence", slider=True)
        op_hm_add = _button(sh_box, "ADD", n_("Add HM Shadow Paint Layer"), icon="BRUSH_DATA")
        op_hm_add.layer_type, op_hm_add.channel = "MARKS", "HM"

        r_box = layout.box()
        r_box.label(text=iface_(n_("3. Live Ring Layers")), translate=False, icon="LIGHT_HEMI")
        active_name = recipe["active_ring_layer"]
        for rl in recipe["ring_layers"]:
            row = r_box.row(align=True)
            op_vis = row.operator("angelo.hair_hm_ring_layer", text="", icon="HIDE_OFF" if rl["visible"] else "HIDE_ON")
            op_vis.action, op_vis.layer_name = "TOGGLE_VIS", rl["name"]
            op_sel = row.operator("angelo.hair_hm_ring_layer", text=rl["name"], translate=False, depress=(rl["name"] == active_name))
            op_sel.action, op_sel.layer_name = "SELECT", rl["name"]
            if len(recipe["ring_layers"]) > 1:
                op_del = row.operator("angelo.hair_hm_ring_layer", text="", icon="X")
                op_del.action, op_del.layer_name = "REMOVE", rl["name"]
        row = r_box.row(align=True)
        for pkey, plbl in (("DEFAULT", "Default"), ("STRONGER", "Stronger"), ("SOFT_HALO", "Soft"), ("CRYSTAL", "Crystal")):
            op_add = row.operator("angelo.hair_hm_ring_layer", text=f"+{plbl}", translate=False)
            op_add.action, op_add.preset = "ADD", pkey

        r_box.prop(pg, "shape")
        r_box.prop(pg, "blend")
        r_box.prop(pg, "ring_color")
        col = r_box.column(align=True)
        col.prop(pg, "band_v", slider=True)
        col.prop(pg, "thickness", slider=True)
        col.prop(pg, "wave", slider=True)
        col.prop(pg, "round_angle", slider=True)
        col.prop(pg, "jagged", slider=True)
        col.prop(pg, "sections", slider=True)
        col.prop(pg, "top_length", slider=True)
        col.prop(pg, "bottom_length", slider=True)
        col.prop(pg, "sharpness", slider=True)
        col.prop(pg, "fade_top", slider=True)
        col.prop(pg, "fade_bottom", slider=True)
        col.prop(pg, "tip_taper", slider=True)
        col.prop(pg, "intensity", slider=True)
        col.prop(pg, "light_follow", slider=True)
        layout.operator("angelo.hair_hm_export_maps", text=iface_(n_("Export HM & Ring Maps…")), translate=False, icon="EXPORT")


class ANGELO_PT_hair_texture_v2(bpy.types.Panel):
    bl_label = "Texture Studio v2 & Colorways"
    bl_description = "Anisotropic hair fibers, normal relief, toon-safe soft lighting bake, face blush, angel-ring mask, and gradient-map colorways"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = TAB
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            layout.label(text="Select a hair mesh in Object Mode", icon="INFO")
            return
        row = layout.row(align=True)
        row.operator("angelo.hair_strip_uv", text=iface_(n_("Strip UVs")), translate=False, icon="UV")
        row.operator("angelo.hair_flow_checker", text=iface_(n_("Flow Check")), translate=False, icon="SHADING_TEXTURE")
        row = layout.row(align=True)
        row.scale_y = 1.25
        row.operator("angelo.hair_texture_studio_bake", text=iface_(n_("Bake Texture Studio v2")), translate=False, icon="RENDER_STILL")
        box = layout.box()
        box.label(text=iface_(n_("Gradient-Map Colorways")), translate=False, icon="COLOR")
        grid = box.grid_flow(columns=2, even_columns=True, align=True)
        for key, lbl in (
            ("RAINY_BLUE", n_("Rainy Blue")), ("SAKURA_PINK", n_("Sakura Pink")),
            ("SAGE_MINT", n_("Sage Mint")), ("MIDNIGHT_INDIGO", n_("Midnight")),
            ("WARM_CHESTNUT", n_("Chestnut")), ("HONEY_BLONDE", n_("Blonde")),
            ("SILVER_LILAC", n_("Silver Lilac")), ("CRIMSON_RUBY", n_("Crimson")),
        ):
            op = grid.operator("angelo.hair_colorway_switch", text=iface_(lbl), translate=False)
            op.colorway = key
        layout.operator("angelo.hair_colorway_batch_export", text=iface_(n_("Batch Export All Colorways…")), translate=False, icon="EXPORT")
        layout.separator()
        row = layout.row(align=True)
        row.operator("angelo.hair_physics_rig", text=iface_(n_("Auto-Rig & Roll")), translate=False, icon="ARMATURE_DATA")
        row.operator("angelo.hair_sway_test", text=iface_(n_("Sway Test")), translate=False, icon="PHYSICS")
        row = layout.row(align=True)
        row.operator("angelo.hair_refit_avatar", text=iface_(n_("Refit Head")), translate=False, icon="MOD_MESHDEFORM")
        row.operator("angelo.hair_custom_shapekeys", text=iface_(n_("Custom Keys")), translate=False, icon="SHAPEKEY_DATA")
        layout.operator("angelo.hair_vrchat_export", text=iface_(n_("Export VRChat Bundle…")), translate=False, icon="EXPORT")


CLASSES = (ANGELO_PG_hair_brush, ANGELO_OT_hair_texture_show, ANGELO_OT_hair_texture_select,
           ANGELO_OT_hair_texture_layer, ANGELO_MT_hair_texture_anchor, ANGELO_PT_hair_texture,
           ANGELO_PT_hair_hm_ring, ANGELO_PT_hair_texture_v2, tool.ANGELO_OT_hair_texture_draw)
