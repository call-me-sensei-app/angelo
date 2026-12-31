# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""VRM Export operators, File > Import/Export entries, drag-and-drop FileHandlers, Chat feature, and panel registration."""

import os
import re

import bpy
from bpy_extras.io_utils import ExportHelper

from . import chat_destinations, sidebar_tab, vrm_export, vrm_humanoid, vrm_overlay, vrm_props, vrm_sandbox
from .ui_text import iface_, n_, plural_, rpt_
from .vrm_panels import PANEL_CLASSES
from .vrm_props import SPEC_ITEMS

TAB_CATEGORY = n_("VRM")
MENU_TITLE = n_("VRM Avatar Export")
MENU_WHY = n_("Create, import, preview, and export VRM 1.0/0.x avatars, MToon shaders, and VRMA animations")
_LAST_EXPORT = {}

_SPRING_BAKE_MODE_ITEMS = (
    ("NEW_LAYER", n_("New Layer (Non-Destructive)"), n_("Bake SpringBones onto a dedicated SpringBones Action layer")),
    ("REPLACE_RANGE", n_("Replace Frame Range"), n_("Overwrite SpringBone keys inside the range while keeping keys outside")),
)

_LIST_OP_DESCRIPTIONS = {
    "ADD_SPRING": n_("Add a new VRM SpringBone chain"),
    "DEL_SPRING": n_("Remove this VRM SpringBone chain"),
    "POPULATE_SPRING_JOINTS": n_("Populate missing bone joints along this spring chain without overwriting existing overrides"),
    "CLEAR_SPRING_JOINTS": n_("Clear per-joint overrides and fall back to uniform chain settings"),
    "ADD_SPRING_JOINT": n_("Add a per-joint SpringBone override entry"),
    "DEL_SPRING_JOINT": n_("Remove this per-joint SpringBone override"),
    "MOVE_SPRING_JOINT_UP": n_("Move this SpringBone joint up in the chain"),
    "MOVE_SPRING_JOINT_DOWN": n_("Move this SpringBone joint down in the chain"),
    "TAPER_SPRING_JOINTS": n_("Smoothly taper stiffness and hit radius from root to tip along this chain"),
    "ADD_COLLIDER": n_("Add a new VRM SpringBone body collider"),
    "DEL_COLLIDER": n_("Remove this VRM SpringBone collider"),
    "MIRROR_COLLIDERS": n_("Mirror left/right body colliders symmetrically across the X axis"),
    "ADD_EXPR": n_("Add a new VRM facial expression"),
    "DEL_EXPR": n_("Remove this VRM expression and restore its previewed shape keys"),
    "SOLO_EXPR": n_("Solo-preview this expression at 1.0 (click again to restore baseline)"),
    "RESET_EXPR_PREVIEW": n_("Reset all expression preview sliders and restore pre-preview shape-key baselines"),
    "ADD_BIND": n_("Add a mesh shape-key binding to this expression"),
    "DEL_BIND": n_("Remove this shape-key binding and update live expression preview"),
}


def last_export_telemetry(armature_name=""):
    return _LAST_EXPORT.get(armature_name)


def _open_vrm_export_card(context, report, filepath):
    if bpy.app.background:
        return
    try:
        from . import card_host, card_scene, engine_export_card
        card_rep = dict(report, target=report.get("target") or "VRM")
        card = engine_export_card.EngineExportCard(card_rep, os.path.basename(filepath), os.path.dirname(filepath))
        card_host.request(card, scope=card_scene.resolve(context))
        card_host.pump(lambda: True)
    except Exception:  # noqa: BLE001
        pass


def _mirror_bone_name(bone_name, bone_set):
    """Find the opposite-side twin of ``bone_name`` in ``bone_set`` (supports VRM camelCase & Blender .L/.R)."""
    if not bone_name:
        return None
    cands = []
    if bone_name.startswith("left") and len(bone_name) > 4:
        cands.append("right" + bone_name[4:])
    elif bone_name.startswith("right") and len(bone_name) > 5:
        cands.append("left" + bone_name[5:])
    for a, b in ((".L", ".R"), (".R", ".L"), ("_L", "_R"), ("_R", "_L"), (".l", ".r"), (".r", ".l"),
                 ("_Left", "_Right"), ("_Right", "_Left"), ("Left", "Right"), ("Right", "Left")):
        if bone_name.endswith(a):
            cands.append(bone_name[:-len(a)] + b)
        elif a in bone_name:
            cands.append(bone_name.replace(a, b, 1))
    for c in cands:
        if c != bone_name and c in bone_set:
            return c
    return None


def _mirror_group_name(group):
    for a, b in (("Left", "Right"), ("Right", "Left"), ("_L", "_R"), ("_R", "_L"), (".L", ".R"), (".R", ".L")):
        if a in group:
            return group.replace(a, b, 1)
    return group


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
    bl_description = "Export the active humanoid armature's animation (bones, expressions, LookAt) as a VRM 1.0 Animation (.vrma)"
    bl_options = {'PRESET'}
    filename_ext = ".vrma"
    filter_glob: bpy.props.StringProperty(default="*.vrma", options={'HIDDEN'})

    use_scene_range: bpy.props.BoolProperty(name="Use Scene Frame Range", default=True)
    frame_start: bpy.props.IntProperty(name="Start Frame", default=1)
    frame_end: bpy.props.IntProperty(name="End Frame", default=250)
    export_expressions: bpy.props.BoolProperty(
        name="Export Expressions", default=True,
        description="Sample animated expression shape-key tracks into VRMA expression nodes",
    )
    export_look_at: bpy.props.BoolProperty(
        name="Export LookAt Gaze", default=True,
        description="Sample animated leftEye/rightEye rotations into the VRMA lookAt node",
    )

    def invoke(self, context, event):
        self.frame_start = context.scene.frame_start
        self.frame_end = context.scene.frame_end
        return super().invoke(context, event)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "use_scene_range")
        if not self.use_scene_range:
            layout.prop(self, "frame_start")
            layout.prop(self, "frame_end")
        layout.prop(self, "export_expressions")
        layout.prop(self, "export_look_at")

    def execute(self, context):
        try:
            fs = None if self.use_scene_range else self.frame_start
            fe = None if self.use_scene_range else self.frame_end
            report = vrm_export.export_vrma(
                context.window, self.filepath, frame_start=fs, frame_end=fe,
                export_expressions=bool(self.export_expressions),
                export_look_at=bool(self.export_look_at),
            )
        except Exception as err:
            self.report({'ERROR'}, rpt_("VRMA export failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        if not report.get("verified"):
            _open_vrm_export_card(context, report, self.filepath)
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
    bl_description = "Fill missing humanoid bones, expressions, spring bones, colliders, and first-person annotations"
    bl_options = {'REGISTER', 'UNDO'}

    include_arkit_custom: bpy.props.BoolProperty(name="Include ARKit 52 Custom Expressions", default=False)
    reset: bpy.props.BoolProperty(
        name="Reset Existing Setup", default=False,
        description="Replace existing mappings and physics instead of filling missing entries only",
    )

    def execute(self, context):
        try:
            report = vrm_export.auto_setup_vrm(
                context, include_arkit_custom=self.include_arkit_custom, reset=bool(self.reset),
            )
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


class ANGELO_OT_vrm_bake_springs(bpy.types.Operator):
    bl_idname = "angelo.vrm_bake_springs"
    bl_label = "Bake VRM SpringBones"
    bl_description = "Simulate and bake VRM SpringBone chains onto keyframes (humanoid bones are always protected)"
    bl_options = {'REGISTER', 'UNDO'}

    use_scene_range: bpy.props.BoolProperty(name="Use Scene Frame Range", default=True)
    frame_start: bpy.props.IntProperty(name="Start Frame", default=1)
    frame_end: bpy.props.IntProperty(name="End Frame", default=250)
    bake_mode: bpy.props.EnumProperty(name="Bake Mode", items=_SPRING_BAKE_MODE_ITEMS, default="NEW_LAYER")
    substep_hz: bpy.props.FloatProperty(name="Substep Rate (Hz)", default=60.0, min=24.0, max=240.0)

    def invoke(self, context, event):
        self.frame_start = context.scene.frame_start
        self.frame_end = context.scene.frame_end
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        from . import vrm_spring_bake
        arm = vrm_export.find_target_armature(context)
        if arm is None:
            self.report({'ERROR'}, rpt_("Select a VRM humanoid armature first."))
            return {'CANCELLED'}
        fs = context.scene.frame_start if self.use_scene_range else self.frame_start
        fe = context.scene.frame_end if self.use_scene_range else self.frame_end
        try:
            res = vrm_spring_bake.bake_vrm_springs(
                context.scene, arm, frame_start=fs, frame_end=fe,
                substep_hz=float(self.substep_hz), bake_mode=str(self.bake_mode),
            )
        except Exception as err:
            self.report({'ERROR'}, rpt_("SpringBone bake failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        if not res.get("baked"):
            self.report({'WARNING'}, rpt_("No valid non-humanoid SpringBone chains to bake."))
            return {'CANCELLED'}
        sb_n = int(res.get("spring_bones", 0))
        self.report({'INFO'}, plural_(
            sb_n,
            "Baked {bones} SpringBone across {frames} frames ({mode})",
            "Baked {bones} SpringBones across {frames} frames ({mode})",
            bones=sb_n, frames=res.get("frames", 0), mode=self.bake_mode,
        ))
        return {'FINISHED'}


class ANGELO_OT_vrm_make_mtoon(bpy.types.Operator):
    bl_idname = "angelo.vrm_make_mtoon"
    bl_label = "Configure VRM MToon Material"
    bl_description = "Enable VRM MToon settings and build a live EEVEE NPR + Cycles Toon viewport shader"
    bl_options = {'REGISTER', 'UNDO'}

    make_single_user: bpy.props.BoolProperty(
        name="Make Single-User Copy if Shared", default=False,
        description="Duplicate the material first if multiple objects share it",
    )

    @classmethod
    def poll(cls, context):
        return getattr(context, "material", None) is not None or (
            getattr(context, "object", None) is not None and context.object.active_material is not None
        )

    def execute(self, context):
        obj = getattr(context, "object", None)
        mat = getattr(context, "material", None) or (obj.active_material if obj is not None else None)
        if mat is None:
            return {'CANCELLED'}
        if getattr(mat, "library", None) is not None or getattr(mat, "override_library", None) is not None:
            self.report({'ERROR'}, rpt_("Material '{name}' is linked from a library; make it local first.", name=mat.name))
            return {'CANCELLED'}
        if self.make_single_user and mat.users > 1 and obj is not None and obj.active_material == mat:
            mat = mat.copy()
            obj.active_material = mat
        vrm_export.build_mtoon_viewport_material(mat)
        self.report({'INFO'}, rpt_("Configured VRM MToon on {name}", name=mat.name))
        return {'FINISHED'}


class ANGELO_OT_vrm_create_humanoid(bpy.types.Operator):
    bl_idname = "angelo.vrm_create_humanoid"
    bl_label = "Create VRM Humanoid"
    bl_description = "Create a canonical 55-bone T-pose VRM humanoid armature pre-mapped for VRM 1.0 / 0.x"
    bl_options = {'REGISTER', 'UNDO'}

    name: bpy.props.StringProperty(name="Name", default="VRM_Humanoid")
    height: bpy.props.FloatProperty(
        name="Height", default=vrm_humanoid.DEFAULT_HUMANOID_HEIGHT, min=0.2, max=5.0, unit='LENGTH',
    )
    include_fingers: bpy.props.BoolProperty(name="Include Finger Bones", default=True)
    include_face_bones: bpy.props.BoolProperty(name="Include Eye & Jaw Bones", default=True)
    spec_version: bpy.props.EnumProperty(name="VRM Version", items=SPEC_ITEMS, default="1.0")
    add_default_colliders: bpy.props.BoolProperty(name="Add Default Body Colliders", default=True)

    def execute(self, context):
        try:
            res = vrm_humanoid.create_vrm_humanoid_armature(
                context,
                name=self.name,
                height=self.height,
                include_fingers=bool(self.include_fingers),
                include_face_bones=bool(self.include_face_bones),
                spec_version=self.spec_version,
                add_default_colliders=bool(self.add_default_colliders),
            )
        except Exception as err:
            self.report({'ERROR'}, rpt_("Failed to create VRM Humanoid: {reason}", reason=str(err)))
            return {'CANCELLED'}
        self.report({'INFO'}, rpt_(
            "Created VRM Humanoid '{name}' ({bones} bones)",
            name=res["armature_name"], bones=res["bone_count"],
        ))
        return {'FINISHED'}


class ANGELO_OT_vrm_list_op(bpy.types.Operator):
    bl_idname = "angelo.vrm_list_op"
    bl_label = "Edit VRM List"
    bl_description = "Add, remove, reorder, mirror, or reset VRM expressions, spring bone joints, or colliders"
    bl_options = {'REGISTER', 'UNDO'}

    action: bpy.props.StringProperty(default="")
    index: bpy.props.IntProperty(default=-1)
    sub_index: bpy.props.IntProperty(default=-1)

    @classmethod
    def description(cls, _context, properties):
        act = getattr(properties, "action", "") or ""
        msg = _LIST_OP_DESCRIPTIONS.get(act)
        return iface_(msg) if msg else iface_(cls.bl_description)

    def execute(self, context):
        arm = vrm_export.find_target_armature(context)
        if arm is None:
            return {'CANCELLED'}
        cfg = arm.data.angelo_vrm
        act = self.action
        if act == "ADD_SPRING":
            cfg.springs.add().name = f"Spring_{len(cfg.springs)}"
        elif act == "DEL_SPRING" and 0 <= self.index < len(cfg.springs):
            cfg.springs.remove(self.index)
        elif act == "POPULATE_SPRING_JOINTS" and 0 <= self.index < len(cfg.springs):
            from . import vrm_gather
            sp = cfg.springs[self.index]
            hset = set(vrm_gather._read_user_humanoid(arm).values())
            chain = vrm_gather._walk_spring_bones(arm, sp.root_bone, hset)
            # Non-destructive merge: preserve existing per-joint overrides and append missing chain bones.
            existing = {j.bone: j for j in sp.joints if j.bone}
            for bname in chain:
                if bname not in existing:
                    ji = sp.joints.add()
                    ji.bone = bname
                    ji.stiffness = float(sp.stiffness)
                    ji.drag_force = float(sp.drag_force)
                    ji.gravity_power = float(sp.gravity_power)
                    ji.gravity_dir = tuple(sp.gravity_dir)
                    ji.hit_radius = float(sp.hit_radius)
            sp.show_joints = True
        elif act == "CLEAR_SPRING_JOINTS" and 0 <= self.index < len(cfg.springs):
            sp = cfg.springs[self.index]
            sp.joints.clear()
            sp.show_joints = False
        elif act == "ADD_SPRING_JOINT" and 0 <= self.index < len(cfg.springs):
            sp = cfg.springs[self.index]
            ji = sp.joints.add()
            ji.stiffness = float(sp.stiffness)
            ji.drag_force = float(sp.drag_force)
            ji.gravity_power = float(sp.gravity_power)
            ji.gravity_dir = tuple(sp.gravity_dir)
            ji.hit_radius = float(sp.hit_radius)
            sp.show_joints = True
        elif act == "DEL_SPRING_JOINT" and 0 <= self.index < len(cfg.springs):
            joints = cfg.springs[self.index].joints
            if 0 <= self.sub_index < len(joints):
                joints.remove(self.sub_index)
        elif act == "MOVE_SPRING_JOINT_UP" and 0 <= self.index < len(cfg.springs):
            joints = cfg.springs[self.index].joints
            if 0 < self.sub_index < len(joints):
                joints.move(self.sub_index, self.sub_index - 1)
        elif act == "MOVE_SPRING_JOINT_DOWN" and 0 <= self.index < len(cfg.springs):
            joints = cfg.springs[self.index].joints
            if 0 <= self.sub_index < len(joints) - 1:
                joints.move(self.sub_index, self.sub_index + 1)
        elif act == "TAPER_SPRING_JOINTS" and 0 <= self.index < len(cfg.springs):
            sp = cfg.springs[self.index]
            n = len(sp.joints)
            if n >= 2:
                base_stiff = max(0.05, float(sp.stiffness))
                base_rad = max(0.002, float(sp.hit_radius))
                for idx_j, ji in enumerate(sp.joints):
                    t = idx_j / float(n - 1)
                    ji.stiffness = round(base_stiff * (1.0 - 0.55 * t), 4)
                    ji.hit_radius = round(base_rad * (1.0 - 0.35 * t), 4)
        elif act == "ADD_COLLIDER":
            col = cfg.colliders.add()
            col.group, col.bone = "Head", cfg.humanoid.head
        elif act == "DEL_COLLIDER" and 0 <= self.index < len(cfg.colliders):
            cfg.colliders.remove(self.index)
        elif act == "MIRROR_COLLIDERS":
            bone_set = set(arm.data.bones.keys())
            existing_keys = {(c.bone, c.group, c.shape) for c in cfg.colliders}
            added = 0
            for c in list(cfg.colliders):
                twin = _mirror_bone_name(c.bone, bone_set)
                if not twin:
                    continue
                tgrp = _mirror_group_name(c.group)
                key = (twin, tgrp, c.shape)
                if key in existing_keys:
                    continue
                nc = cfg.colliders.add()
                nc.bone = twin
                nc.group = tgrp
                nc.shape = c.shape
                nc.radius = float(c.radius)
                nc.offset = (-float(c.offset[0]), float(c.offset[1]), float(c.offset[2]))
                nc.tail = (-float(c.tail[0]), float(c.tail[1]), float(c.tail[2]))
                existing_keys.add(key)
                added += 1
            self.report({'INFO'}, plural_(added, "Mirrored {n} collider", "Mirrored {n} colliders", n=added))
        elif act == "ADD_EXPR":
            ex = cfg.expressions.add()
            ex.name = f"Custom_{len(cfg.expressions)}"
            ex.is_custom = True
        elif act == "DEL_EXPR" and 0 <= self.index < len(cfg.expressions):
            cfg.expressions[self.index].preview_weight = 0.0
            vrm_props.apply_expression_previews(arm.data)
            cfg.expressions.remove(self.index)
        elif act == "SOLO_EXPR" and 0 <= self.index < len(cfg.expressions):
            target = cfg.expressions[self.index]
            already_solo = (
                float(target.preview_weight) >= 0.99
                and all(float(e.preview_weight) <= 1e-4 for i, e in enumerate(cfg.expressions) if i != self.index)
            )
            for i, e in enumerate(cfg.expressions):
                e.preview_weight = 0.0 if already_solo else (1.0 if i == self.index else 0.0)
            vrm_props.apply_expression_previews(arm.data)
        elif act == "RESET_EXPR_PREVIEW":
            vrm_props.reset_expression_previews(arm.data)
        elif act == "ADD_BIND" and 0 <= self.index < len(cfg.expressions):
            cfg.expressions[self.index].binds.add()
        elif act == "DEL_BIND" and 0 <= self.index < len(cfg.expressions):
            binds = cfg.expressions[self.index].binds
            if 0 <= self.sub_index < len(binds):
                binds.remove(self.sub_index)
                vrm_props.apply_expression_previews(arm.data)
        vrm_export.invalidate_validation_cache(arm.data)
        vrm_overlay.invalidate_gizmo_cache(arm.data)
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


if hasattr(bpy.types, "FileHandler"):
    class ANGELO_FH_vrm_import(bpy.types.FileHandler):
        bl_idname = "ANGELO_FH_vrm_import"
        bl_label = "Import VRM (.vrm)"
        bl_import_operator = "angelo.import_vrm"
        bl_file_extensions = ".vrm"

        @classmethod
        def poll_drop(cls, context):
            return getattr(context, "area", None) is not None and context.area.type == "VIEW_3D"

    class ANGELO_FH_vrma_import(bpy.types.FileHandler):
        bl_idname = "ANGELO_FH_vrma_import"
        bl_label = "Import VRM Animation (.vrma)"
        bl_import_operator = "angelo.import_vrma"
        bl_file_extensions = ".vrma"

        @classmethod
        def poll_drop(cls, context):
            return getattr(context, "area", None) is not None and context.area.type == "VIEW_3D"

    _FILE_HANDLER_CLASSES = (ANGELO_FH_vrm_import, ANGELO_FH_vrma_import)
else:
    _FILE_HANDLER_CLASSES = ()


def draw_export_menu(self, context):
    self.layout.operator(ANGELO_OT_export_vrm.bl_idname, text=iface_("VRM (.vrm)"), translate=False)
    self.layout.operator(ANGELO_OT_export_vrma.bl_idname, text=iface_("VRM Animation (.vrma)"), translate=False)


def draw_import_menu(self, context):
    self.layout.operator("angelo.import_vrm", text=iface_("VRM Avatar (.vrm)"), translate=False)
    self.layout.operator("angelo.import_vrma", text=iface_("VRM Animation (.vrma)"), translate=False)


def draw_add_armature_menu(self, context):
    self.layout.operator(
        ANGELO_OT_vrm_create_humanoid.bl_idname,
        text=iface_("VRM Humanoid"),
        icon='OUTLINER_OB_ARMATURE',
        translate=False,
    )


CLASSES = (
    ANGELO_OT_export_vrm,
    ANGELO_OT_export_vrma,
    ANGELO_OT_vrm_auto_setup,
    ANGELO_OT_vrm_validate,
    ANGELO_OT_vrm_bake_springs,
    ANGELO_OT_vrm_make_mtoon,
    ANGELO_OT_vrm_create_humanoid,
    ANGELO_OT_vrm_list_op,
    ANGELO_OT_vrm_panel,
    *vrm_sandbox.SANDBOX_CLASSES,
    *PANEL_CLASSES,
    *_FILE_HANDLER_CLASSES,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    vrm_overlay.ensure_lifecycle_handlers()
    chat_destinations.register(chat_destinations.Feature(
        "vrm_export", MENU_TITLE, MENU_WHY, glyph="engine_export", order=51, section=n_("Inspect"),
        operator=ANGELO_OT_vrm_panel.bl_idname, owner="vrm_ui", opens=("sidebar", "files"),
        keywords=("vrm", "vrma", "vtuber", "vroid", "mtoon", "avatar", "springbone", "humanoid"),
    ))
    bpy.types.TOPBAR_MT_file_export.append(draw_export_menu)
    bpy.types.TOPBAR_MT_file_import.append(draw_import_menu)
    if hasattr(bpy.types, "VIEW3D_MT_armature_add"):
        bpy.types.VIEW3D_MT_armature_add.append(draw_add_armature_menu)


def unregister():
    vrm_sandbox.stop_vtuber_sandbox()
    vrm_sandbox.unregister_handlers()
    vrm_overlay.unregister_overlay()
    vrm_props.clear_preview_baselines()
    chat_destinations.unregister("vrm_export")
    try:
        bpy.types.TOPBAR_MT_file_export.remove(draw_export_menu)
    except ValueError:
        pass
    try:
        bpy.types.TOPBAR_MT_file_import.remove(draw_import_menu)
    except ValueError:
        pass
    if hasattr(bpy.types, "VIEW3D_MT_armature_add"):
        try:
            bpy.types.VIEW3D_MT_armature_add.remove(draw_add_armature_menu)
        except ValueError:
            pass
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
