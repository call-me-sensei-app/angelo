# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live interactive Multi-Pivot Blender operators for Angelo Animator Pack."""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatVectorProperty, IntProperty, StringProperty

from . import animator_pivot_bank as pbank, animator_pivot_bank_modal as pbank_modal, animator_pivot_session as psess
from .refusal_codes import RefusalError
from .ui_text import n_, rpt_

_MSG_NEED_TARGET = n_("Select an armature pose bone or object first.")
_MSG_NO_SESSION = n_("No live Multi-Pivot session is open in this scene.")
_MSG_SESSION_START = n_("Started Live Multi-Pivot session on {target} (rotate {pivot} in the viewport, then Bake).")
_MSG_PIVOT_ADDED = n_("Added live pivot #{count} ({pivot}) to the active Multi-Pivot session.")
_MSG_PIVOT_MOVED = n_("Relocated pivot {pivot} without moving the target.")
_MSG_PIVOT_ROLLED = n_("Keyed pivot {pivot} roll at frame {frame}.")
_MSG_SESSION_BAKED = n_("Baked Multi-Pivot ({count} pivots) onto {target} across {frames} frames (max error {err:.2f} mm).")
_MSG_SESSION_CANCEL = n_("Cancelled Multi-Pivot session and restored the rig cleanly.")


class ANGELO_OT_anim_pivot_session_start(bpy.types.Operator):
    """Start a cycle-free live Multi-Pivot session so rotating pivots drives the bone/object live"""

    bl_idname = "angelo.anim_pivot_session_start"
    bl_label = "Start Live Multi-Pivot Session"
    bl_description = "Attach a cycle-free live rotation pivot chain to the active bone or object"
    bl_options = {"REGISTER", "UNDO"}

    pivot_source: EnumProperty(
        name="Pivot Placement",
        items=(
            ("CURSOR", n_("3D Cursor"), n_("Place pivot 1 at the 3D Cursor")),
            ("FLOOR", n_("Floor Projection"), n_("Place pivot 1 directly below the target on Z = 0")),
            ("TARGET", n_("Active Control"), n_("Place pivot 1 at the active control's origin")),
        ),
        default="CURSOR",
    )
    base_motion: EnumProperty(
        name="Base Motion",
        items=(
            ("HOLD", n_("Hold Base"), n_("Hold base motion while rolling pivots so contacts stay locked")),
            ("PLAY", n_("Play Base"), n_("Compose pivot rotations live over the moving base animation")),
        ),
        default="HOLD",
    )
    bone_name: StringProperty(name="Bone", default="")
    frame_start: IntProperty(name="Start Frame", default=1)
    frame_end: IntProperty(name="End Frame", default=24)

    def execute(self, context):
        obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_TARGET))
            return {"CANCELLED"}
        bname = self.bone_name.strip()
        if not bname and obj.type == "ARMATURE" and obj.data.bones.active is not None:
            bname = obj.data.bones.active.name
        fs = self.frame_start if self.properties.is_property_set("frame_start") else context.scene.frame_start
        fe = self.frame_end if self.properties.is_property_set("frame_end") else context.scene.frame_end
        try:
            res = psess.create_pivot_session(
                context.scene, obj, bone_name=bname,
                pivot_source=self.pivot_source, base_motion=self.base_motion,
                frame_start=fs, frame_end=fe, view_layer=context.view_layer,
            )
        except (ValueError, RefusalError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_SESSION_START).format(
            target=bname or obj.name, pivot=res["pivot_object"],
        ))
        return {"FINISHED"}


class ANGELO_OT_anim_pivot_add(bpy.types.Operator):
    """Append another live rotation pivot (e.g. heel -> outer edge -> toe) to the active Multi-Pivot session"""

    bl_idname = "angelo.anim_pivot_add"
    bl_label = "Add Live Pivot"
    bl_description = "Append a new rotation pivot to the open Multi-Pivot session with zero pop at current frame"
    bl_options = {"REGISTER", "UNDO"}

    pivot_source: EnumProperty(
        name="Pivot Placement",
        items=(
            ("CURSOR", n_("3D Cursor"), n_("Place new pivot at the 3D Cursor")),
            ("FLOOR", n_("Floor Projection"), n_("Place new pivot on Z = 0 beneath the current pose")),
            ("TARGET", n_("Current Target"), n_("Place new pivot at the current target origin")),
        ),
        default="CURSOR",
    )
    pivot_name: StringProperty(name="Name", default="")

    def execute(self, context):
        sess = psess.find_active_pivot_session(context.scene, active_obj=context.active_object)
        if sess is None:
            self.report({"ERROR"}, rpt_(_MSG_NO_SESSION))
            return {"CANCELLED"}
        try:
            res = psess.add_pivot_to_session(
                context.scene, sess, pivot_source=self.pivot_source,
                name=self.pivot_name.strip(), view_layer=context.view_layer,
            )
        except (ValueError, RefusalError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_PIVOT_ADDED).format(
            count=res["pivot_count"], pivot=res["pivot_object"],
        ))
        return {"FINISHED"}


class ANGELO_OT_anim_pivot_relocate(bpy.types.Operator):
    """Relocate the active Multi-Pivot handle to the 3D Cursor or floor projection without moving the target"""

    bl_idname = "angelo.anim_pivot_relocate"
    bl_label = "Relocate Live Pivot"
    bl_description = "Move the active live Multi-Pivot Empty to a new contact point and reset its rotation"
    bl_options = {"REGISTER", "UNDO"}

    pivot_source: EnumProperty(
        name="Placement",
        items=(
            ("CURSOR", n_("3D Cursor"), n_("Move pivot to 3D Cursor")),
            ("FLOOR", n_("Floor Projection"), n_("Move pivot to Z = 0 beneath target")),
            ("TARGET", n_("Current Target"), n_("Move pivot to current target origin")),
        ),
        default="CURSOR",
    )

    def execute(self, context):
        obj = context.active_object
        try:
            res = psess.relocate_pivot(
                context.scene, obj, pivot_source=self.pivot_source, view_layer=context.view_layer,
            )
        except (ValueError, RefusalError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_PIVOT_MOVED).format(pivot=res["pivot_object"]))
        return {"FINISHED"}


class ANGELO_OT_anim_pivot_roll_key(bpy.types.Operator):
    """Roll the active live Multi-Pivot handle and insert an Euler keyframe so the roll persists across frames"""

    bl_idname = "angelo.anim_pivot_roll_key"
    bl_label = "Roll & Key Live Pivot"
    bl_description = "Rotate the active live Multi-Pivot handle and keyframe its Euler rotation"
    bl_options = {"REGISTER", "UNDO"}

    delta_rotation_deg: FloatVectorProperty(name="Delta Rotation (deg)", size=3, default=(0.0, 0.0, 0.0))

    def execute(self, context):
        obj = context.active_object
        try:
            res = psess.roll_and_key_pivot(
                context.scene, obj, tuple(self.delta_rotation_deg), view_layer=context.view_layer,
            )
        except (ValueError, RefusalError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_PIVOT_ROLLED).format(pivot=res["pivot_object"], frame=res["frame"]))
        return {"FINISHED"}


class ANGELO_OT_anim_pivot_session_bake(bpy.types.Operator):
    """Bake the active Live Multi-Pivot session back onto its target (Base or Offset Action Layer) and clean up"""

    bl_idname = "angelo.anim_pivot_session_bake"
    bl_label = "Bake Live Multi-Pivot Session"
    bl_description = "Bake live Multi-Pivot motion onto Base or an Offset Action Layer and remove helper rigs"
    bl_options = {"REGISTER", "UNDO"}

    falloff_frames: IntProperty(name="Release Falloff", default=0, min=0, max=60)
    output_mode: EnumProperty(
        name="Output",
        items=(
            ("BASE", n_("Base"), n_("Bake directly into the active base channelbag")),
            ("OFFSET_LAYER", n_("Action Layer"), n_("Bake non-destructively into an Offset Action Layer")),
        ),
        default="BASE",
    )
    key_mode: EnumProperty(
        name="Key Mode",
        items=(
            ("DENSE", n_("Dense"), n_("Bake every frame across the range")),
            ("SPARSE_FIT", n_("Sparse Fit"), n_("Bake minimal editable Bezier keys within slip tolerance")),
        ),
        default="DENSE",
    )
    layer_name: StringProperty(name="Layer Name", default="Multi-Pivot")
    cleanup: BoolProperty(name="Remove Session Helpers", default=True)

    def execute(self, context):
        sess = psess.find_active_pivot_session(context.scene, active_obj=context.active_object)
        if sess is None:
            self.report({"ERROR"}, rpt_(_MSG_NO_SESSION))
            return {"CANCELLED"}
        try:
            res = psess.bake_pivot_session(
                context.scene, sess,
                falloff_frames=self.falloff_frames,
                output_mode=self.output_mode,
                key_mode=self.key_mode,
                layer_name=self.layer_name.strip() or "Multi-Pivot",
                cleanup=self.cleanup,
                view_layer=context.view_layer,
            )
        except (ValueError, RefusalError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        verdict = str(res.get("verdict", "SOLVED")).upper()
        if verdict == "FAILED":
            self.report(
                {"ERROR"},
                rpt_(
                    "Multi-Pivot bake failed verification (err {err:.2f} mm) and was rolled back; helpers kept.",
                    err=res["max_err_mm"],
                ),
            )
            return {"CANCELLED"}
        k_written = int(res.get("keys_written", res["frames_baked"]))
        k_mode_lbl = res.get("key_mode_used", res.get("key_mode", "DENSE"))
        if verdict == "PARTIAL":
            self.report(
                {"WARNING"},
                rpt_(
                    "Baked {pivots} pivots ({keys}/{frames} keys, {mode}, err {err:.2f} mm, half-frame {half:.2f} mm); helpers kept.",
                    pivots=res["pivot_count"], keys=k_written, frames=res["frames_baked"],
                    mode=k_mode_lbl, err=res["max_err_mm"], half=res["half_frame_max_err_mm"],
                ),
            )
            return {"FINISHED"}
        self.report(
            {"INFO"},
            rpt_(
                "Baked {pivots} pivots onto {target} ({keys}/{frames} keys, {mode}, max err {err:.2f} mm).",
                pivots=res["pivot_count"], target=res["bone_name"] or res["target_object"],
                keys=k_written, frames=res["frames_baked"], mode=k_mode_lbl, err=res["max_err_mm"],
            ),
        )
        return {"FINISHED"}


class ANGELO_OT_anim_pivot_session_cancel(bpy.types.Operator):
    """Cancel the active Live Multi-Pivot session and remove all helper objects and constraints"""

    bl_idname = "angelo.anim_pivot_session_cancel"
    bl_label = "Cancel Live Multi-Pivot Session"
    bl_description = "Remove the live Multi-Pivot helper chain and restore the target without baking"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        sess = psess.find_active_pivot_session(context.scene, active_obj=context.active_object)
        if sess is None:
            obj = context.active_object
            bname = obj.data.bones.active.name if (obj and obj.type == "ARMATURE" and obj.data.bones.active) else ""
            if obj is not None and psess.cleanup_orphaned_pivot_constraints(obj, bone_name=bname, scene=context.scene) > 0:
                self.report({"INFO"}, rpt_(_MSG_SESSION_CANCEL))
                return {"FINISHED"}
            self.report({"ERROR"}, rpt_(_MSG_NO_SESSION))
            return {"CANCELLED"}
        try:
            psess.cancel_pivot_session(context.scene, sess, view_layer=context.view_layer)
        except (ValueError, RefusalError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_SESSION_CANCEL))
        return {"FINISHED"}


class ANGELO_OT_anim_pivot_bank_presets(bpy.types.Operator):
    """Auto-populate mesh-aware or geometric contact pivots (heel/ball/toe/edges) into the persistent Pivot Bank"""

    bl_idname = "angelo.anim_pivot_bank_presets"
    bl_label = "Auto Contact Pivot Presets"
    bl_description = "Populate heel/ball/toe/outer/inner (or floor/edge) pivots on the active bone or object"
    bl_options = {"REGISTER", "UNDO"}

    bone_name: StringProperty(name="Bone", default="")

    def execute(self, context):
        obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_TARGET))
            return {"CANCELLED"}
        bname = self.bone_name.strip()
        if not bname and obj.type == "ARMATURE" and obj.data.bones.active is not None:
            bname = obj.data.bones.active.name
        try:
            res = pbank.auto_populate_contact_presets(context.scene, obj, bone_name=bname, view_layer=context.view_layer)
        except (ValueError, RefusalError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(
            "Added {count} contact pivots ({prov}) on {target}.",
            count=res["pivots_added"], prov=res["provenance"], target=bname or obj.name,
        ))
        return {"FINISHED"}


class ANGELO_OT_anim_pivot_bank_add(bpy.types.Operator):
    """Add a persistent local rotation pivot at the 3D Cursor without leaving Pose Mode"""

    bl_idname = "angelo.anim_pivot_bank_add"
    bl_label = "Add Persistent Pivot"
    bl_description = "Add a named local rotation pivot to the active bone or object at the 3D Cursor"
    bl_options = {"REGISTER", "UNDO"}

    pivot_name: StringProperty(name="Name", default="")
    bone_name: StringProperty(name="Bone", default="")

    def execute(self, context):
        obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_TARGET))
            return {"CANCELLED"}
        bname = self.bone_name.strip()
        if not bname and obj.type == "ARMATURE" and obj.data.bones.active is not None:
            bname = obj.data.bones.active.name
        _, existing = pbank.read_target_bank(obj, bone_name=bname)
        nm = self.pivot_name.strip() or pbank.next_unique_pivot_name(existing, "pivot")
        try:
            res = pbank.upsert_bank_pivot(
                context.scene, obj, bone_name=bname, name=nm,
                at_world=tuple(context.scene.cursor.location), activate=True, view_layer=context.view_layer,
            )
        except (ValueError, RefusalError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(
            "Saved persistent pivot '{pivot}' on {target}.",
            pivot=res["active_pivot"], target=bname or obj.name,
        ))
        return {"FINISHED"}


PIVOT_SESSION_CLASSES = (
    ANGELO_OT_anim_pivot_session_start,
    ANGELO_OT_anim_pivot_add,
    ANGELO_OT_anim_pivot_relocate,
    ANGELO_OT_anim_pivot_roll_key,
    ANGELO_OT_anim_pivot_session_bake,
    ANGELO_OT_anim_pivot_session_cancel,
    pbank_modal.ANGELO_OT_anim_pivot_bank_modal,
    ANGELO_OT_anim_pivot_bank_presets,
    ANGELO_OT_anim_pivot_bank_add,
)
