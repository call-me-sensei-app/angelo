# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Node Editor default left-to-right auto-layout UI, operators, and native menus.

Integrates cleanly into allowlisted native Blender Node Editors (Shader, World, Light,
Line Style, Geometry Nodes, Compositor, Texture — never ``ANGELO_GenerationFlowTree``)
across macOS, Windows, and Linux:
- ``angelo.node_graph_arrange`` undoable left-to-right non-overlapping layout operator
  (preserves visual center, skips no-op Undo writes, optionally frames the arranged graph)
- Header ``[ Arrange ] [ ▼ ]`` native control with visible Auto-Arrange state indicator
  and always-accessible ``ANGELO_PT_node_layout_options`` popover
- ``NODE_MT_node`` and ``NODE_MT_context_menu`` menu entries (plus F3 search)
- Zero background-timer scene mutations: automatic layout runs strictly synchronously inside
  each Angelo program, script, and studio card Undo boundary.
"""

import bpy
from bpy.props import BoolProperty, FloatProperty

from . import (
    node_graph_coauthor as coauthor,
    node_graph_layout as layout,
    node_layout_setting as setting,
)
from .ui_text import iface_, rpt_

_MENUS_INSTALLED = False


def _is_supported_space(space):
    """True only for native allowlisted Node Editors (excludes Generation Flows & custom trees)."""
    if space is None or getattr(space, "type", "") != "NODE_EDITOR":
        return False
    tree_type = str(getattr(space, "tree_type", "") or "")
    return tree_type in layout.LAYOUTABLE_TREE_TYPES and tree_type not in layout.EXCLUDED_TREE_TYPES


def _frame_active_node_editor(context):
    """Best-effort Frame All inside an active GUI Node Editor WINDOW region (never in background)."""
    if bpy.app.background:
        return
    space = getattr(context, "space_data", None)
    area = getattr(context, "area", None)
    if space is None or area is None or getattr(space, "type", "") != "NODE_EDITOR":
        return
    region = next((r for r in getattr(area, "regions", ()) if getattr(r, "type", "") == "WINDOW"), None)
    if region is None:
        return
    try:
        with context.temp_override(area=area, region=region, space_data=space):
            bpy.ops.node.view_all()
    except Exception:  # noqa: BLE001
        pass


class ANGELO_OT_node_graph_arrange(bpy.types.Operator):
    bl_idname = "angelo.node_graph_arrange"
    bl_label = "Arrange Nodes Left-to-Right"
    bl_description = "Distribute nodes in the active node editor cleanly left-to-right without overlapping"
    bl_options = {"REGISTER", "UNDO"}

    selected_only: BoolProperty(
        name="Selected Only",
        default=False,
        description="Arrange only currently selected nodes while keeping unselected nodes and frames in place",
    )
    x_gap: FloatProperty(
        name="Column Gap",
        default=layout.DEFAULT_X_GAP,
        min=20.0,
        max=400.0,
        step=1000,
        description="Horizontal spacing between columns in node editor units",
    )
    y_gap: FloatProperty(
        name="Row Gap",
        default=layout.DEFAULT_Y_GAP,
        min=10.0,
        max=250.0,
        step=1000,
        description="Vertical spacing between stacked nodes in the same column",
    )
    preserve_frames: BoolProperty(
        name="Preserve Frames",
        default=True,
        description="Keep existing Node Frames intact while arranging nodes inside and around them",
    )
    pull_inputs_right: BoolProperty(
        name="Compact Short Branches",
        default=True,
        description="Keep short internal branches near their targets while pinning primary graph inputs left",
    )
    frame_view: BoolProperty(
        name="Frame Result",
        default=True,
        description="Fit the arranged graph into the active Node Editor view after full arrangement",
    )

    @classmethod
    def poll(cls, context):
        return coauthor.resolve_active_node_tree(context) is not None

    def execute(self, context):
        tree = coauthor.resolve_active_node_tree(context)
        if tree is None:
            self.report({"ERROR"}, rpt_("No active editable node tree found."))
            return {"CANCELLED"}
        rep = layout.arrange_node_tree(
            tree,
            selected_only=self.selected_only,
            x_gap=self.x_gap,
            y_gap=self.y_gap,
            preserve_frames=self.preserve_frames,
            pull_inputs_right=self.pull_inputs_right,
        )
        if rep["nodes_laid_out"] == 0:
            if self.selected_only:
                self.report({"INFO"}, rpt_("Select at least two nodes to arrange."))
            else:
                self.report({"INFO"}, rpt_("No nodes to arrange in the active node tree."))
            return {"CANCELLED"}
        tname = str(getattr(tree, "name", "") or "Node Tree")
        if rep.get("nodes_moved", 0) == 0:
            self.report({"INFO"}, rpt_("Graph '{name}' is already arranged.", name=tname))
            return {"CANCELLED"}
        if self.frame_view and not self.selected_only:
            _frame_active_node_editor(context)
        backward = int(rep.get("backward_links", 0))
        if backward > 0:
            self.report(
                {"INFO"},
                rpt_(
                    "Arranged '{name}' ({nodes} nodes, {layers} columns; {back} constrained links).",
                    name=tname, nodes=rep["nodes_laid_out"], layers=rep["layers"], back=backward,
                ),
            )
        else:
            self.report(
                {"INFO"},
                rpt_(
                    "Arranged '{name}' ({nodes} nodes left-to-right across {layers} columns).",
                    name=tname, nodes=rep["nodes_laid_out"], layers=rep["layers"],
                ),
            )
        return {"FINISHED"}


class ANGELO_PT_node_layout_options(bpy.types.Panel):
    bl_space_type = "NODE_EDITOR"
    bl_region_type = "HEADER"
    bl_label = "Node Layout"
    bl_ui_units_x = 13

    def draw(self, context):
        col = self.layout.column(align=False)
        col.label(text=iface_("Node Graph Layout"), translate=False)
        prefs = setting._preferences()
        if prefs is not None and hasattr(prefs, "auto_arrange_nodes"):
            col.prop(prefs, "auto_arrange_nodes", text=iface_("Auto-Arrange New Graphs"), translate=False)
        col.separator()

        op_all = col.operator("angelo.node_graph_arrange", text=iface_("Arrange Entire Graph"), icon="ALIGN_LEFT", translate=False)
        op_all.selected_only = False
        op_all.frame_view = True

        sel_count = len([n for n in (getattr(context, "selected_nodes", ()) or ()) if n.bl_idname != "NodeFrame"])
        sel_row = col.row()
        sel_row.enabled = sel_count >= 2
        op_sel = sel_row.operator("angelo.node_graph_arrange", text=iface_("Arrange Selected"), icon="RESTRICT_SELECT_OFF", translate=False)
        op_sel.selected_only = True
        op_sel.frame_view = False

        col.separator()
        col.label(text=iface_("Spacing Presets"), translate=False)
        prow = col.row(align=True)
        for label, xg, yg in (
            (iface_("Compact"), 60.0, 28.0),
            (iface_("Standard"), layout.DEFAULT_X_GAP, layout.DEFAULT_Y_GAP),
            (iface_("Spacious"), 130.0, 68.0),
        ):
            pop = prow.operator("angelo.node_graph_arrange", text=label, translate=False)
            pop.selected_only = False
            pop.x_gap = xg
            pop.y_gap = yg
            pop.frame_view = True

        col.separator()
        tidy_row = col.row()
        tidy_row.operator_context = "INVOKE_DEFAULT"
        tidy_row.operator(
            "angelo.node_graph_coauthor_tidy",
            text=iface_("Tidy with Frames & Reroutes..."),
            icon="FILE_REFRESH",
            translate=False,
        )


def _draw_node_header(self, context):
    space = getattr(context, "space_data", None)
    if not _is_supported_space(space):
        return
    tree = getattr(space, "edit_tree", None) or getattr(space, "node_tree", None)
    has_tree = layout.is_layoutable_tree(tree)
    auto_on = setting.enabled()
    row = self.layout.row(align=True)
    btn_row = row.row(align=True)
    btn_row.active = has_tree
    op = btn_row.operator("angelo.node_graph_arrange", text="", icon="ALIGN_LEFT", depress=auto_on)
    op.selected_only = False
    op.frame_view = True
    # Keep the options popover always accessible so artists can toggle Auto-Arrange even on an empty editor.
    row.popover(panel="ANGELO_PT_node_layout_options", text="")


def _draw_node_menu(self, context):
    space = getattr(context, "space_data", None)
    if not _is_supported_space(space):
        return
    self.layout.separator()
    op = self.layout.operator("angelo.node_graph_arrange", text=iface_("Arrange Left-to-Right"), icon="ALIGN_LEFT", translate=False)
    op.selected_only = False
    op.frame_view = True
    sel_count = len([n for n in (getattr(context, "selected_nodes", ()) or ()) if n.bl_idname != "NodeFrame"])
    sel_row = self.layout.row()
    sel_row.enabled = sel_count >= 2
    op_sel = sel_row.operator("angelo.node_graph_arrange", text=iface_("Arrange Selected"), icon="RESTRICT_SELECT_OFF", translate=False)
    op_sel.selected_only = True
    op_sel.frame_view = False
    tidy_row = self.layout.row()
    tidy_row.operator_context = "INVOKE_DEFAULT"
    tidy_row.operator("angelo.node_graph_coauthor_tidy", text=iface_("Tidy with Frames & Reroutes..."), translate=False)
    prefs = setting._preferences()
    if prefs is not None and hasattr(prefs, "auto_arrange_nodes"):
        self.layout.prop(prefs, "auto_arrange_nodes", text=iface_("Auto-Arrange New Graphs"), translate=False)


def _draw_node_context_menu(self, context):
    space = getattr(context, "space_data", None)
    if not _is_supported_space(space):
        return
    self.layout.separator()
    op = self.layout.operator("angelo.node_graph_arrange", text=iface_("Arrange Left-to-Right"), icon="ALIGN_LEFT", translate=False)
    op.selected_only = False
    op.frame_view = True
    sel_count = len([n for n in (getattr(context, "selected_nodes", ()) or ()) if n.bl_idname != "NodeFrame"])
    if sel_count >= 2:
        op_sel = self.layout.operator("angelo.node_graph_arrange", text=iface_("Arrange Selected"), icon="RESTRICT_SELECT_OFF", translate=False)
        op_sel.selected_only = True
        op_sel.frame_view = False
    tidy_row = self.layout.row()
    tidy_row.operator_context = "INVOKE_DEFAULT"
    tidy_row.operator("angelo.node_graph_coauthor_tidy", text=iface_("Tidy with Frames & Reroutes..."), translate=False)


CLASSES = (
    ANGELO_OT_node_graph_arrange,
    ANGELO_PT_node_layout_options,
    *coauthor.COAUTHOR_CLASSES,
)


def register():
    global _MENUS_INSTALLED
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if not bpy.app.background and not _MENUS_INSTALLED:
        for mt_name, fn in (
            ("NODE_HT_header", _draw_node_header),
            ("NODE_MT_node", _draw_node_menu),
            ("NODE_MT_context_menu", _draw_node_context_menu),
        ):
            mt = getattr(bpy.types, mt_name, None)
            if mt is not None:
                mt.append(fn)
        _MENUS_INSTALLED = True


def unregister():
    global _MENUS_INSTALLED
    if _MENUS_INSTALLED:
        for mt_name, fn in (
            ("NODE_HT_header", _draw_node_header),
            ("NODE_MT_node", _draw_node_menu),
            ("NODE_MT_context_menu", _draw_node_context_menu),
        ):
            mt = getattr(bpy.types, mt_name, None)
            if mt is not None:
                try:
                    mt.remove(fn)
                except ValueError:
                    pass
        _MENUS_INSTALLED = False
    for cls in reversed(CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
