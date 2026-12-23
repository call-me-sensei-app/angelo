# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""VRM Export operators, File > Export entries, Chat + menu feature, and panel registration."""

import os
import re

import bpy
from bpy_extras.io_utils import ExportHelper

from . import chat_destinations, sidebar_tab, vrm_export, vrm_sandbox
from .ui_text import iface_, n_, rpt_
from .vrm_panels import PANEL_CLASSES
from .vrm_props import SPEC_ITEMS

TAB_CATEGORY = n_("VRM")
MENU_TITLE = n_("VRM Avatar Export")
MENU_WHY = n_("Configure humanoid bones, expressions, MToon, spring bones and export .vrm")
_LAST_EXPORT = {}


def last_export_telemetry(armature_name=""):
    return _LAST_EXPORT.get(armature_name)


def _open_vrm_export_card(context, report, filepath):
    if bpy.app.background:
        return
    try:
        from . import card_host, card_scene, engine_export_card
        card_rep = dict(report, target="UNITY")
        card = engine_export_card.EngineExportCard(card_rep, os.path.basename(filepath), os.path.dirname(filepath))
        card_host.request(card, scope=card_scene.resolve(context))
        card_host.pump(lambda: True)
    except Exception:  # noqa: BLE001
        pass


class ANGELO_OT_export_vrm(bpy.types.Operator, ExportHelper):
    bl_idname = "angelo.export_vrm"
    bl_label = "Export VRM (.vrm)"
    bl_description = "Export a verified VRM 1.0 or VRM 0.x humanoid avatar with MToon, expressions and spring bones"
    bl_options = {'PRESET'}
    filename_ext = ".vrm"
    filter_glob: bpy.props.StringProperty(default="*.vrm", options={'HIDDEN'})

    spec_version: bpy.props.EnumProperty(name="VRM Version", items=SPEC_ITEMS, default="1.0")
    selection_only: bpy.props.BoolProperty(name="Selected Only", default=False)
    normalize_bones: bpy.props.BoolProperty(
        name="Normalize Skeleton", default=True,
        description="Zero local bone rotations and bake meshes into canonical VRM space (+Z for 1.0, -Z for 0.x)",
    )
    auto_map: bpy.props.BoolProperty(
        name="Auto-Map Missing Data", default=True,
        description="Automatically map unconfigured humanoid bones, expressions, and spring bones",
    )
    export_mtoon: bpy.props.BoolProperty(name="Export MToon Shaders", default=True)
    export_springs: bpy.props.BoolProperty(name="Export Spring Bones", default=True)
    include_arkit_custom: bpy.props.BoolProperty(
        name="Export ARKit 52 Custom Expressions", default=False,
        description="Include ARKit 52 shape keys as custom expressions for Perfect Sync VTuber tracking",
    )
    bake_pose: bpy.props.BoolProperty(
        name="Use Current Pose", default=False,
        description="Export using the current Pose Mode posture instead of Rest Pose",
    )

    def invoke(self, context, event):
        arm = vrm_export.find_target_armature(context, selection_only=self.selection_only)
        if arm is not None and hasattr(arm.data, "angelo_vrm"):
            self.spec_version = arm.data.angelo_vrm.spec_version
            raw_stem = arm.data.angelo_vrm.model_name.strip() or arm.name
            stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", raw_stem).strip(". ") or "avatar"
            if not self.filepath:
                base_dir = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else ""
                self.filepath = os.path.join(base_dir, stem + ".vrm") if base_dir else (stem + ".vrm")
        return super().invoke(context, event)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        for prop in ("spec_version", "selection_only", "normalize_bones", "auto_map",
                     "export_mtoon", "export_springs", "include_arkit_custom", "bake_pose"):
            layout.prop(self, prop)

    def execute(self, context):
        try:
            report = vrm_export.export_vrm(
                context.window, self.filepath,
                spec_version=self.spec_version, selection_only=self.selection_only,
                normalize_bones=self.normalize_bones, auto_map=self.auto_map,
                export_mtoon=self.export_mtoon, export_springs=self.export_springs,
                include_arkit_custom=self.include_arkit_custom, bake_pose=self.bake_pose,
            )
        except Exception as err:
            self.report({'ERROR'}, rpt_("VRM export failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        if not report.get("verified"):
            _open_vrm_export_card(context, report, self.filepath)
            self.report({'ERROR'}, rpt_("VRM export verification failed for {file}", file=os.path.basename(self.filepath)))
            return {'CANCELLED'}
        arm = vrm_export.find_target_armature(context, selection_only=self.selection_only)
        if arm is not None:
            _LAST_EXPORT[arm.name] = {
                "decoded_budget": report.get("decoded_budget"),
                "artifact_sha256": report.get("artifact_sha256"),
                "verdict": report.get("verdict"),
            }
        if report["verdict"] != "clean":
            _open_vrm_export_card(context, report, self.filepath)
        st = report.get("stats") or {}
        level = {'INFO'} if report["verdict"] == "clean" else {'WARNING'}
        self.report(level, rpt_(
            "Exported VRM {ver} ({file}): {bones} humanoid bones, {mats} MToon materials, {springs} springs",
            ver=report["spec_version"], file=os.path.basename(self.filepath),
            bones=st.get("humanoid_bones", 0), mats=st.get("mtoon_materials", 0), springs=st.get("springs", 0),
        ))
        return {'FINISHED'}


class ANGELO_OT_export_vrma(bpy.types.Operator, ExportHelper):
    bl_idname = "angelo.export_vrma"
    bl_label = "Export VRM Animation (.vrma)"
    bl_description = "Export the active humanoid armature's animation as a VRM 1.0 Animation (.vrma) file"
    bl_options = {'PRESET'}
    filename_ext = ".vrma"
    filter_glob: bpy.props.StringProperty(default="*.vrma", options={'HIDDEN'})

    use_scene_range: bpy.props.BoolProperty(name="Use Scene Frame Range", default=True)
    frame_start: bpy.props.IntProperty(name="Start Frame", default=1)
    frame_end: bpy.props.IntProperty(name="End Frame", default=250)

    def invoke(self, context, event):
        self.frame_start = context.scene.frame_start
        self.frame_end = context.scene.frame_end
        return super().invoke(context, event)

    def execute(self, context):
        try:
            fs = None if self.use_scene_range else self.frame_start
            fe = None if self.use_scene_range else self.frame_end
            report = vrm_export.export_vrma(context.window, self.filepath, frame_start=fs, frame_end=fe)
        except Exception as err:
            self.report({'ERROR'}, rpt_("VRMA export failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        if not report.get("verified"):
            self.report({'ERROR'}, rpt_("VRMA export verification failed for {file}", file=os.path.basename(self.filepath)))
            return {'CANCELLED'}
        level = {'INFO'} if report.get("verdict") == "clean" else {'WARNING'}
        self.report(level, rpt_(
            "Exported VRM Animation ({file}): {bones} bones",
            file=os.path.basename(self.filepath), bones=(report.get("stats") or {}).get("humanoid_bones", 0),
        ))
        return {'FINISHED'}


class ANGELO_OT_vrm_auto_setup(bpy.types.Operator):
    bl_idname = "angelo.vrm_auto_setup"
    bl_label = "Auto-Setup VRM Avatar"
    bl_description = "Auto-map humanoid bones, facial expressions, spring bones, colliders, and first-person annotations"
    bl_options = {'REGISTER', 'UNDO'}

    include_arkit_custom: bpy.props.BoolProperty(name="Include ARKit 52 Custom Expressions", default=False)

    def execute(self, context):
        try:
            report = vrm_export.auto_setup_vrm(context, include_arkit_custom=self.include_arkit_custom)
        except Exception as err:
            self.report({'ERROR'}, rpt_("VRM auto-setup failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        c = report["counts"]
        self.report({'INFO'} if report["valid"] else {'WARNING'}, rpt_(
            "VRM Auto-Setup complete: {errors} errors, {warns} warnings", errors=c["error"], warns=c["warn"],
        ))
        return {'FINISHED'}


class ANGELO_OT_vrm_validate(bpy.types.Operator):
    bl_idname = "angelo.vrm_validate"
    bl_label = "Validate VRM Model"
    bl_description = "Check humanoid bones, hierarchy, T-pose, metadata, meshes, expressions, and spring bones"
    bl_options = {'REGISTER'}

    def execute(self, context):
        report = vrm_export.validate_vrm(context)
        c = report["counts"]
        level = {'INFO'} if report["verdict"] == "clean" else ({'WARNING'} if report["valid"] else {'ERROR'})
        self.report(level, rpt_(
            "VRM Validation ({ver}): {errors} errors, {warns} warnings, {infos} notes",
            ver=report["spec_version"], errors=c["error"], warns=c["warn"], infos=c["info"],
        ))
        return {'FINISHED'}


class ANGELO_OT_vrm_make_mtoon(bpy.types.Operator):
    bl_idname = "angelo.vrm_make_mtoon"
    bl_label = "Configure VRM MToon Material"
    bl_description = "Enable VRM MToon settings and build a clean viewport shader on the active material"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return getattr(context, "material", None) is not None or (
            getattr(context, "object", None) is not None and context.object.active_material is not None
        )

    def execute(self, context):
        mat = getattr(context, "material", None) or context.object.active_material
        vrm_export.build_mtoon_viewport_material(mat)
        self.report({'INFO'}, rpt_("Configured VRM MToon on {name}", name=mat.name))
        return {'FINISHED'}


class ANGELO_OT_vrm_list_op(bpy.types.Operator):
    bl_idname = "angelo.vrm_list_op"
    bl_label = "Edit VRM List"
    bl_description = "Add or remove VRM expressions, binds, spring bones, or colliders"
    bl_options = {'REGISTER', 'UNDO'}

    action: bpy.props.StringProperty(default="")
    index: bpy.props.IntProperty(default=-1)
    sub_index: bpy.props.IntProperty(default=-1)

    def execute(self, context):
        arm = vrm_export.find_target_armature(context)
        if arm is None:
            return {'CANCELLED'}
        cfg = arm.data.angelo_vrm
        if self.action == "ADD_SPRING":
            cfg.springs.add().name = f"Spring_{len(cfg.springs)}"
        elif self.action == "DEL_SPRING" and 0 <= self.index < len(cfg.springs):
            cfg.springs.remove(self.index)
        elif self.action == "ADD_COLLIDER":
            col = cfg.colliders.add()
            col.group, col.bone = "Head", cfg.humanoid.head
        elif self.action == "DEL_COLLIDER" and 0 <= self.index < len(cfg.colliders):
            cfg.colliders.remove(self.index)
        elif self.action == "ADD_EXPR":
            ex = cfg.expressions.add()
            ex.name, ex.is_custom = f"Custom_{len(cfg.expressions)}", True
        elif self.action == "DEL_EXPR" and 0 <= self.index < len(cfg.expressions):
            cfg.expressions.remove(self.index)
        elif self.action == "ADD_BIND" and 0 <= self.index < len(cfg.expressions):
            cfg.expressions[self.index].binds.add()
        elif self.action == "DEL_BIND" and 0 <= self.index < len(cfg.expressions):
            binds = cfg.expressions[self.index].binds
            if 0 <= self.sub_index < len(binds):
                binds.remove(self.sub_index)
        return {'FINISHED'}


class ANGELO_OT_vrm_panel(bpy.types.Operator):
    bl_idname = "angelo.vrm_panel"
    bl_label = "VRM Avatar Export"
    bl_description = "Open the VRM Avatar Export panel in the 3D Viewport sidebar"
    bl_options = {'REGISTER'}

    def execute(self, context):
        area = context.area if getattr(context, "area", None) and context.area.type == "VIEW_3D" else None
        if area is None and context.window:
            from . import live_windows
            area = next((a for a in live_windows.areas(context.window) if a.type == "VIEW_3D"), None)
        if area is not None and context.window is not None:
            sidebar_tab.show(context.window, area, iface_(TAB_CATEGORY))
            return {'FINISHED'}
        return bpy.ops.angelo.export_vrm('INVOKE_DEFAULT')


def draw_export_menu(self, context):
    self.layout.operator(ANGELO_OT_export_vrm.bl_idname, text=iface_("VRM (.vrm)"), translate=False)
    self.layout.operator(ANGELO_OT_export_vrma.bl_idname, text=iface_("VRM Animation (.vrma)"), translate=False)


def draw_import_menu(self, context):
    self.layout.operator("angelo.import_vrm", text=iface_("VRM Avatar (.vrm)"), translate=False)


CLASSES = (
    ANGELO_OT_export_vrm,
    ANGELO_OT_export_vrma,
    ANGELO_OT_vrm_auto_setup,
    ANGELO_OT_vrm_validate,
    ANGELO_OT_vrm_make_mtoon,
    ANGELO_OT_vrm_list_op,
    ANGELO_OT_vrm_panel,
    *vrm_sandbox.SANDBOX_CLASSES,
    *PANEL_CLASSES,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "vrm_export", MENU_TITLE, MENU_WHY, glyph="engine_export", order=51, section=n_("Inspect"),
        operator=ANGELO_OT_vrm_panel.bl_idname, owner="vrm_ui", opens=("sidebar", "files"),
        keywords=("vrm", "vrma", "vtuber", "vroid", "mtoon", "avatar", "springbone"),
    ))
    bpy.types.TOPBAR_MT_file_export.append(draw_export_menu)
    bpy.types.TOPBAR_MT_file_import.append(draw_import_menu)


def unregister():
    vrm_sandbox.stop_vtuber_sandbox()
    chat_destinations.unregister("vrm_export")
    try:
        bpy.types.TOPBAR_MT_file_export.remove(draw_export_menu)
    except ValueError:
        pass
    try:
        bpy.types.TOPBAR_MT_file_import.remove(draw_import_menu)
    except ValueError:
        pass
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
