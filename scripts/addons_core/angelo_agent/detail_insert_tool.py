# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Insert Detail for people and the agent (doc/angelo/bevel_edit.rst, "Inserting a detail"): ``angelo.insert_detail``,
the chat bar's + menu row (Model group) and Object > Insert Detail. The work is ``detail_insert``.

The active object is the surface; the detail is the other selected mesh (or ``detail`` by name, as the agent passes
it). One Undo step.
"""

import bpy
from bpy.props import BoolProperty, FloatProperty, StringProperty

from .ui_text import iface_, n_, rpt_

TITLE = n_("Insert Detail")
WHY = n_("Put a detail into a surface so it follows its curve and shades seamlessly")


def _detail(context, name):
    if name:
        # Linked objects from different libraries can share a name: a name that is not unique names nothing.
        matches = [obj for obj in bpy.data.objects if obj.name == name]
        return matches[0] if len(matches) == 1 else None
    others = [obj for obj in context.selected_objects if obj != context.active_object and obj.type == 'MESH']
    return others[0] if len(others) == 1 else None


class ANGELO_OT_insert_detail(bpy.types.Operator):
    bl_idname = "angelo.insert_detail"
    bl_label = "Insert Detail"
    bl_description = "Put a detail into a surface so it follows its curve and shades seamlessly"
    bl_options = {'REGISTER', 'UNDO'}

    # "Detail" and "Blend" in the Angelo context: Blender's own read as level of detail and mixing.
    detail: StringProperty(name="Detail", description="The detail mesh, by name; empty uses the other selected mesh",
                           default="", options={'SKIP_SAVE'}, translation_context="Angelo")
    blend: FloatProperty(name="Blend", description="How far around the detail the surface keeps its old shading; "
                         "0 is a quarter of the detail's size", default=0.0, min=0.0, max=1000.0, subtype='DISTANCE',
                         translation_context="Angelo")
    conform: BoolProperty(name="Follow Surface", description="Bend the detail onto the surface's base mesh",
                          default=True)
    keep_detail: BoolProperty(name="Keep Detail",
                              description="Hide the retained detail in the active view layer. It can still render.",
                              default=False)

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and context.active_object is not None

    def execute(self, context):
        from . import detail_insert
        target = context.active_object
        detail = _detail(context, self.detail)
        try:
            facts = detail_insert.insert(context, target, detail, blend=self.blend, conform=self.conform,
                                         keep_detail=self.keep_detail)
        except detail_insert.JoinRefusal as refusal:
            self.report({'WARNING'}, rpt_(refusal.template, **refusal.fields))
            return {'CANCELLED'}
        except detail_insert.Refusal as refusal:
            self.report({'ERROR'}, iface_(refusal.template, **refusal.fields))   # i18n: the template is the catalogue key
            return {'CANCELLED'}
        self.report({'INFO'}, iface_("Detail inserted: {faces} faces, {blended} corners blended",
                                     faces=facts["faces_after"], blended=facts["blended_corners"]))
        return {'FINISHED'}


def _draw_object_menu(self, context):
    self.layout.operator(ANGELO_OT_insert_detail.bl_idname, text=iface_(TITLE), translate=False)


CLASSES = (ANGELO_OT_insert_detail,)


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_object.append(_draw_object_menu)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        "insert_detail", TITLE, WHY, glyph="detail", order=48, section=n_("Model"),
        operator=ANGELO_OT_insert_detail.bl_idname, owner="detail_insert_tool", opens="done"))


def unregister():
    from . import chat_destinations
    chat_destinations.unregister("insert_detail")
    bpy.types.VIEW3D_MT_object.remove(_draw_object_menu)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
