# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Material Properties and F3 access to the Surface Effects modifier."""

import bpy

from . import realtime_fur, realtime_fur_ui, surface_effects
from .ui_text import iface_, n_, rpt_

PRESETS = (
    ("SWEPT_FUR", n_("Swept Fur"), n_("Long tapered tufts combed along a color gradient")),
    ("PLUSH", n_("Plush"), n_("A short dense coat with a soft edge")),
    ("VELVET", n_("Velvet"), n_("Fine fibers with a grazing sheen")),
    ("OPAL", n_("Opal"), n_("Iridescent color that shifts with viewing angle")),
    ("HAMMERED", n_("Hammered Metal"), n_("Polished metal with overlapping dimples")),
)
LABELS = {key: name for key, name, _ in PRESETS}


class ANGELO_OT_surface_effect(bpy.types.Operator):
    bl_idname = "angelo.surface_effect"
    bl_label = "Surface Effects"
    bl_description = "Add a removable surface effect to the active material slot"
    bl_options = {'REGISTER', 'UNDO'}

    preset: bpy.props.EnumProperty(name="Effect", items=PRESETS, default="SWEPT_FUR")

    @classmethod
    def poll(cls, context):
        obj = getattr(context, "object", None)
        return (obj is not None and obj.type == 'MESH' and obj.mode == 'OBJECT' and obj.is_editable
                and surface_effects.effect_for(obj) is None and not realtime_fur.active(obj))

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=330, confirm_text=iface_("Add Effect"))

    def execute(self, context):
        obj = context.object
        if not obj.data.polygons or (len(obj.material_slots) > 1 and not any(
                face.material_index == obj.active_material_index for face in obj.data.polygons)):
            self.report({'ERROR'}, rpt_("Choose a material slot used by mesh faces."))
            return {'CANCELLED'}
        surface_effects.add_effect(obj, self.preset, iface_(LABELS[self.preset]))
        return {'FINISHED'}


class ANGELO_OT_surface_painterly_open(bpy.types.Operator):
    bl_idname = "angelo.surface_painterly_open"
    bl_label = "3D Painterly Brushstrokes"
    bl_description = "Open the 3D Painterly Brushstroke Studio (Watercolor, Gouache, Oil Impasto, Dry Brush, Paper)"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        obj = getattr(context, "object", None)
        return obj is not None and obj.type == 'MESH' and obj.mode == 'OBJECT'

    def execute(self, context):
        try:
            bpy.ops.angelo.anime_card('INVOKE_DEFAULT', target_tab='PAINTERLY')
            return {'FINISHED'}
        except Exception:
            try:
                bpy.ops.angelo.anime_card('EXEC_DEFAULT', target_tab='PAINTERLY')
                return {'FINISHED'}
            except Exception as exc:
                self.report({'ERROR'}, rpt_("Could not open Painterly Studio: {error}", error=exc))
                return {'CANCELLED'}


class ANGELO_PT_surface_effects(bpy.types.Panel):
    bl_label = "Surface Effects"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "material"
    bl_order = 1

    @classmethod
    def poll(cls, context):
        return context.object is not None and context.object.type == 'MESH'

    def draw(self, context):
        layout = self.layout
        obj = context.object
        mod = surface_effects.effect_for(obj)
        if mod is None and realtime_fur.active(obj):
            realtime_fur_ui.draw(layout, obj.active_material)
            return
        if mod is None or mod.node_group.get(surface_effects.PRESET) in surface_effects.COATS:
            layout.operator("angelo.realtime_fur", icon='SHADING_RENDERED')
        layout.operator("angelo.surface_painterly_open", text=iface_("3D Painterly Brushstrokes…"), translate=False, icon='BRUSH_DATA')
        if mod is None:
            if len(obj.material_slots) > 1:
                layout.label(text="Active slot only", icon='MATERIAL')
            else:
                layout.label(text="Whole mesh", icon='MATERIAL')
            grid = layout.grid_flow(columns=-2, even_columns=True, align=True)
            grid.operator_context = 'EXEC_DEFAULT'
            for preset, label, _ in PRESETS:
                grid.operator("angelo.surface_effect", text=iface_(label), translate=False).preset = preset
            return
        row = layout.row(align=True)
        row.label(text=mod.name, translate=False, icon='GEOMETRY_NODES')
        row.prop(mod, "show_viewport", text="")
        row.prop(mod, "show_render", text="")
        row.context_pointer_set("modifier", mod)
        row.operator("object.modifier_remove", text="", icon='X').modifier = mod.name
        layout.label(text="Use Material Preview or Rendered", icon='SHADING_RENDERED')
        column = layout.column()
        column.use_property_split = True
        material = None
        for item in mod.node_group.interface.items_tree:
            if item.item_type != 'SOCKET' or item.in_out != 'INPUT':
                continue
            holder = getattr(mod.properties.inputs, item.identifier, None)
            if holder is None:
                continue
            if item.socket_type == "NodeSocketMaterial":
                material = holder.value
            elif item.socket_type in {"NodeSocketFloat", "NodeSocketInt", "NodeSocketVector"}:
                column.prop(holder, "value", text=item.name)
        if isinstance(material, bpy.types.Material) and material.node_tree:
            ramp = material.node_tree.nodes.get("Surface palette")
            grain = material.node_tree.nodes.get("Surface texture")
            if grain and grain.type in {'TEX_NOISE', 'TEX_VORONOI'}:
                column.prop(grain.inputs["Scale"], "default_value", text="Texture Scale")
                bsdf = material.node_tree.nodes.get("Principled BSDF")
                if bsdf and bsdf.type == 'BSDF_PRINCIPLED':
                    column.prop(bsdf.inputs["Roughness"], "default_value", text="Roughness")
            if ramp and ramp.type == 'VALTORGB':
                layout.template_color_ramp(ramp, "color_ramp", expand=True)
            lighting = material.node_tree.nodes.get("Light and shadow")
            if lighting and lighting.type == 'VALTORGB' and context.engine == 'BLENDER_EEVEE':
                layout.label(text="Light and shadow")
                layout.template_color_ramp(lighting, "color_ramp", expand=False)


CLASSES = (*realtime_fur_ui.CLASSES, ANGELO_OT_surface_effect, ANGELO_OT_surface_painterly_open, ANGELO_PT_surface_effects)


def _quick_effects(self, context):
    self.layout.separator()
    self.layout.operator("angelo.surface_effect", icon='MATERIAL')
    self.layout.operator("angelo.realtime_fur", icon='SHADING_RENDERED')


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_object_quick_effects.append(_quick_effects)


def unregister():
    bpy.types.VIEW3D_MT_object_quick_effects.remove(_quick_effects)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
