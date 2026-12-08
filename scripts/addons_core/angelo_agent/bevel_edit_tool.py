# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Edit Bevels for people (``doc/angelo/bevel_edit.rst``): the chat bar's + menu row and the Edit Mode menu entries.

The work is native (``mesh.bevel_edit`` and ``mesh.select_bevels``, ``editors/mesh/editmesh_bevel_edit.cc``). The +
menu row (and F3's Edit Bevels…) opens the card (``bevel_edit_card``) on the active mesh: every bevel in Object Mode,
the bevels touching the selection when opened in Edit Mode. Edit Mode's Edge menu has the native drag (Edit Bevels)
and Remove Bevels; its Select menu has Select Bevels.
"""

import bpy

from . import menu_sections
from .bevel_edit_logic import TITLE, WHY
from .ui_text import iface_, n_, rpt_


class ANGELO_OT_bevel_edit_tool(bpy.types.Operator):
    bl_idname = "angelo.bevel_edit_tool"
    bl_label = "Edit Bevels…"
    bl_description = "Change, rebuild or remove the bevels already in a mesh"   # The + menu's line (bevel_edit_logic.WHY).
    # Only the card's commit operator records an Undo step.
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return context.mode in {"OBJECT", "EDIT_MESH"}

    def execute(self, context):
        from . import bevel_edit_card, bevel_edit_view, card_host, card_scene
        try:   # Its mesh is one scene's, the scene its launch view and card then belong to.
            scope = card_scene.resolve(context)
            scope.take([scope.active()])
        except card_scene.Refused as why:
            self.report({'ERROR'}, str(why))
            return {'CANCELLED'}
        area = bevel_edit_view.launch_area(context)
        if area is None:
            self.report({'WARNING'}, rpt_(bevel_edit_view.NO_VIEW))
            return {'CANCELLED'}
        if card_host.is_active(bevel_edit_card.KIND):
            card_host.close("replaced")
        launch = bevel_edit_view.LaunchView(context, area, scope)
        card_host.request(bevel_edit_card.BevelEditCard(launch=launch), scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_bevel_edit_commit(bpy.types.Operator):
    bl_idname = "angelo.bevel_edit_commit"
    bl_label = "Edit Bevels"
    bl_options = {'INTERNAL', 'UNDO'}

    remove: bpy.props.BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        from . import bevel_edit_card, card_host

        card = card_host.active_card()
        if (isinstance(card, bevel_edit_card.BevelEditCard) and card.source is not None and
                card.launch.matches(context.window, context.area) and card.source.commit(remove=self.remove)):
            return {'FINISHED'}
        return {'CANCELLED'}


def _draw_edge_menu(self, context):
    """The Edge menu's Edit Bevels and Remove Bevels, above Loops, which stays the menu's last entry (menu_sections)."""
    layout = self.layout
    layout.separator()
    layout.operator("mesh.bevel_edit", text=iface_("Edit Bevels"), translate=False).action = "REBUILD"
    layout.operator("mesh.bevel_edit", text=iface_("Remove Bevels"), translate=False).action = "REMOVE"


def _draw_select_menu(self, context):
    self.layout.operator("mesh.select_bevels", text=iface_("Select Bevels"), translate=False)


CLASSES = (ANGELO_OT_bevel_edit_tool, ANGELO_OT_bevel_edit_commit)


def register():
    from . import bevel_edit_watch, chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bevel_edit_watch.register()   # The open card across Undo, Redo and mode changes.
    menu_sections.add("VIEW3D_MT_edit_mesh_edges", _draw_edge_menu)   # DEFAULT rank: above Loops (LAST).
    bpy.types.VIEW3D_MT_select_edit_mesh.append(_draw_select_menu)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        "bevel_edit", TITLE, WHY, glyph="bevel", order=47, section=n_("Model"),
        operator=ANGELO_OT_bevel_edit_tool.bl_idname, owner="bevel_edit_tool", opens="card"))


def unregister():
    from . import bevel_edit_card, bevel_edit_watch, card_host, chat_destinations
    bevel_edit_watch.unregister()
    chat_destinations.unregister("bevel_edit")
    if card_host.is_active(bevel_edit_card.KIND):
        card_host.close("done")
    card_host.withdraw(bevel_edit_card.KIND)
    bpy.types.VIEW3D_MT_select_edit_mesh.remove(_draw_select_menu)
    menu_sections.remove("VIEW3D_MT_edit_mesh_edges", _draw_edge_menu)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
