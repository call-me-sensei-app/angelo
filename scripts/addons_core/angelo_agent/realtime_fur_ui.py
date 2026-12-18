# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shader-only coat in Material Properties > Surface Effects."""

from pathlib import Path

import bpy

from . import realtime_fur, surface_effects
from .ui_text import iface_, n_, rpt_


class _FurSettings:
    bl_options = {'REGISTER', 'UNDO'}

    root: bpy.props.FloatVectorProperty(name="Root", subtype='COLOR', min=0, max=1, default=(0.98, 0.54, 0.19))
    middle: bpy.props.FloatVectorProperty(name="Middle", subtype='COLOR', min=0, max=1, default=(0.29, 0.22, 0.47))
    clumping: bpy.props.FloatProperty(name="Clumping", subtype='FACTOR', min=0, max=1, default=0.85)
    clumps: bpy.props.IntProperty(name="Clumps Across", default=29, min=6, max=64)
    tip: bpy.props.FloatVectorProperty(name="Tip", subtype='COLOR', min=0, max=1, default=(0.78, 0.79, 1.0))
    direction: bpy.props.EnumProperty(
        name="UV Flow", items=(("POS_V", n_("Up"), ""), ("NEG_V", n_("Down"), ""),
                               ("POS_U", n_("Right"), ""), ("NEG_U", n_("Left"), "")))
    length: bpy.props.FloatProperty(name="Fiber Length", default=1, min=0.25, max=4)
    density: bpy.props.IntProperty(name="Fiber Density", default=128, min=32, max=256)
    seed: bpy.props.IntProperty(name="Seed", default=0, min=0, max=1000000)

    def _load_recipe(self, obj):
        mat = realtime_fur.active(obj)
        if mat:
            for key, value in mat.get(realtime_fur.RECIPE, {}).items():
                if key in self.fields and not self.properties.is_property_set(key):
                    setattr(self, key, value)

    def invoke(self, context, event):
        self._load_recipe(context.object)
        coat = surface_effects.effect_for(context.object)
        if coat:
            for item in coat.node_group.interface.items_tree:
                if item.item_type != 'SOCKET' or item.socket_type != "NodeSocketMaterial" or item.in_out != 'INPUT':
                    continue
                holder = getattr(coat.properties.inputs, item.identifier, None)
                mat = holder.value if holder else None
                ramp = mat.node_tree.nodes.get("Surface palette") if mat and mat.node_tree else None
                if ramp and ramp.type == 'VALTORGB':
                    stops = ramp.color_ramp.elements
                    self.root, self.tip = stops[0].color[:3], stops[-1].color[:3]
                    self.middle = stops[1].color[:3] if len(stops) == 3 else ramp.color_ramp.evaluate(0.5)[:3]
        return context.window_manager.invoke_props_dialog(self, width=370, confirm_text=iface_("Apply Fur"))

    fields = ("root", "middle", "tip", "direction", "clumping", "clumps", "length", "density", "seed")

    def draw(self, context):
        layout = self.layout
        if surface_effects.effect_for(context.object):
            layout.label(text="Replaces this slot’s tuft modifier", icon='INFO')
        if realtime_fur.active(context.object):
            layout.label(text="Rebuilds this slot’s material and textures", icon='INFO')
        layout.use_property_split = True
        for key in self.fields:
            row = layout.row()
            row.enabled = self.clumping > 0 or key not in {"middle", "clumps"}
            row.prop(self, key)

    def execute(self, context):
        obj = context.object
        if not any(uv.active_render for uv in obj.data.uv_layers):
            self.report({'ERROR'}, rpt_("Unwrap the mesh and choose a render UV map first."))
            return {'CANCELLED'}
        if not obj.material_slots and (realtime_fur.shared_mesh(obj) or not obj.data.is_editable):
            self.report({'ERROR'}, rpt_("Add a material slot to the shared mesh first."))
            return {'CANCELLED'}
        if not any(face.material_index == obj.active_material_index for face in obj.data.polygons):
            self.report({'ERROR'}, rpt_("Choose a material slot used by mesh faces."))
            return {'CANCELLED'}
        self._load_recipe(obj)
        realtime_fur.install(obj, surface_effects.effect_for(obj), root=tuple(self.root), tip=tuple(self.tip),
                             middle=tuple(self.middle), clumping=self.clumping, clumps=self.clumps,
                             direction=self.direction, length=self.length, density=self.density, seed=self.seed)
        return {'FINISHED'}


class ANGELO_OT_realtime_fur(_FurSettings, bpy.types.Operator):
    bl_idname = "angelo.realtime_fur"
    bl_label = "Real-Time Fur"
    bl_description = "Create an opaque UV fur material for GLB export, replacing any tuft modifier on this slot"

    @classmethod
    def poll(cls, context):
        obj = getattr(context, "object", None)
        if not obj or obj.type != 'MESH' or obj.mode != 'OBJECT' or not obj.is_editable or realtime_fur.active(obj):
            return False
        mod = surface_effects.effect_for(obj)
        return mod is None or mod.node_group.get(surface_effects.PRESET) in surface_effects.COATS


class ANGELO_OT_remove_realtime_fur(bpy.types.Operator):
    bl_idname = "angelo.remove_realtime_fur"
    bl_label = "Remove Real-Time Fur"
    bl_description = "Restore the material binding under the shader coat"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = getattr(context, "object", None)
        return bool(obj and obj.type == 'MESH' and obj.is_editable and obj.mode == 'OBJECT'
                    and realtime_fur.active(obj) and obj.material_slots[obj.active_material_index].link == 'OBJECT')

    def execute(self, context):
        realtime_fur.remove(context.object)
        return {'FINISHED'}


class ANGELO_OT_restyle_realtime_fur(_FurSettings, bpy.types.Operator):
    bl_idname = "angelo.restyle_realtime_fur"
    bl_label = "Restyle Fur"
    bl_description = "Generate a fresh coat on this slot from the fur settings"

    @classmethod
    def poll(cls, context):
        return ANGELO_OT_remove_realtime_fur.poll(context)


def draw(layout, material):
    layout.label(text="Real-Time Fur", icon='MATERIAL')
    layout.operator("angelo.restyle_realtime_fur", icon='PREFERENCES')
    layout.label(text="Export as GLB with textures", icon='INFO')
    folder = Path(__file__).with_name("fur_runtime")
    layout.operator("wm.path_open", text="Open Engine Shaders", icon='FILE_FOLDER').filepath = str(folder)
    if material.node_tree:
        for node in material.node_tree.nodes:
            if node.type == 'BSDF_PRINCIPLED':
                for name in ("Roughness", "Sheen Weight", "Anisotropic"):  # i18n: Principled BSDF socket names
                    layout.prop(node.inputs[name], "default_value", text=name)
            elif node.type == 'NORMAL_MAP':
                layout.prop(node.inputs["Strength"], "default_value", text="Fiber Relief")
    layout.operator("angelo.remove_realtime_fur", icon='X')


CLASSES = (ANGELO_OT_realtime_fur, ANGELO_OT_remove_realtime_fur, ANGELO_OT_restyle_realtime_fur)
