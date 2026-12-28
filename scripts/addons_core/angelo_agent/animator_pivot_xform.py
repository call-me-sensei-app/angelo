# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Temporary Pivot Tools & World-Space Xform (Copy/Paste/Hold/Transfer) operators for Angelo Animator Pack."""

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from mathutils import Matrix

from . import animator_tools_math as tmath
from .animator_pivot_core import (
    _TEMP_PIVOT_META,
    _check_not_linked,
    _ensure_action_slot,
    _find_temp_pivot_in_scene,
    _measure_world_error_mm,
    _read_world_matrix,
    _rot_data_path,
    _write_world_matrix_and_key,
    apply_temp_pivot_transform,
    bake_temp_pivot,
    create_temp_pivot,
)
from .animator_pivot_ops import PIVOT_SESSION_CLASSES
from .ui_text import n_, rpt_

# Session-only world-space Xform clipboard (cleared on load_pre & unregister).
_XFORM_CLIPBOARD = {"mode": None, "frames": {}, "single": None, "source": ""}

_MSG_NEED_TARGET = n_("Select an armature pose bone or object first.")
_MSG_PIVOT_CREATED = n_("Created temporary pivot {pivot} for {target}.")
_MSG_PIVOT_BAKED = n_("Baked temporary pivot onto {target} across {count} frames (max error {err:.2f} mm).")
_MSG_PIVOT_NONE = n_("No Angelo temporary pivot object found in the scene.")
_MSG_XFORM_COPIED = n_("Copied world transform of {target} at frame {frame}.")
_MSG_XFORM_COPIED_RANGE = n_("Copied world transforms of {target} across {count} frames.")
_MSG_XFORM_EMPTY = n_("World-space Xform clipboard is empty — copy a transform first.")
_MSG_XFORM_PASTED = n_("Pasted world transform onto {target} (max error {err:.2f} mm).")
_MSG_XFORM_HELD = n_("Pinned world transform on {target} across {count} frames (max drift {err:.2f} mm).")
_MSG_XFORM_TRANSFERRED = n_("Transferred world motion from {src} to {dst} across {count} frames.")


def clear_xform_clipboard(*_args):
    _XFORM_CLIPBOARD.update(mode=None, frames={}, single=None, source="")


clear_xform_clipboard._bpy_persistent = True


def xform_copy(scene, target_obj, bone_name="", *, frame_start=None, frame_end=None, view_layer=None):
    """Copy exact world-space transform (single frame or range) into the session Xform clipboard."""
    if target_obj is None:
        raise ValueError("Xform copy requires a target object")
    vl = view_layer or scene.view_layers[0]
    label = f"{target_obj.name}:{bone_name}" if bone_name else target_obj.name
    if frame_start is not None and frame_end is not None and int(frame_end) > int(frame_start):
        orig_frame = int(scene.frame_current)
        frames_map = {}
        try:
            for f in range(int(frame_start), int(frame_end) + 1):
                scene.frame_set(f)
                vl.update()
                frames_map[f] = _read_world_matrix(target_obj, bone_name=bone_name)
        finally:
            scene.frame_set(orig_frame)
            vl.update()
        _XFORM_CLIPBOARD.update(mode="RANGE", frames=frames_map, single=frames_map[int(frame_start)], source=label)
        return {"mode": "RANGE", "source": label, "frames_copied": len(frames_map)}

    vl.update()
    mat = _read_world_matrix(target_obj, bone_name=bone_name)
    _XFORM_CLIPBOARD.update(mode="SINGLE", frames={int(scene.frame_current): mat}, single=mat, source=label)
    return {"mode": "SINGLE", "source": label, "frame": int(scene.frame_current)}


def xform_paste(
    scene, target_obj, bone_name="", *,
    frame_start=None, frame_end=None, blend=1.0, falloff_frames=0,
    key_location=True, key_rotation=True, view_layer=None,
):
    """Paste copied world-space transform(s) onto ``target_obj`` / ``bone_name``."""
    _check_not_linked(target_obj)
    if _XFORM_CLIPBOARD["single"] is None:
        raise ValueError("World-space Xform clipboard is empty")
    vl = view_layer or scene.view_layers[0]
    _action, created_action = _ensure_action_slot(target_obj)

    if frame_start is None or frame_end is None:
        f = int(scene.frame_current)
        want = _XFORM_CLIPBOARD["frames"].get(f, _XFORM_CLIPBOARD["single"])
        _write_world_matrix_and_key(
            target_obj, want, f, bone_name=bone_name,
            key_location=key_location, key_rotation=key_rotation, blend=blend, view_layer=vl,
        )
        pe, _ = _measure_world_error_mm(_read_world_matrix(target_obj, bone_name=bone_name), want)
        return {"target_object": target_obj.name, "bone_name": bone_name, "frames_pasted": 1, "max_err_mm": round(pe, 4), "created_action": created_action}

    fs, fe = int(frame_start), int(frame_end)
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")
    orig_frame = int(scene.frame_current)
    max_err_mm = 0.0
    try:
        for f in range(fs, fe + 1):
            scene.frame_set(f)
            vl.update()
            want = _XFORM_CLIPBOARD["frames"].get(f, _XFORM_CLIPBOARD["single"])
            w = float(blend) * tmath.range_falloff_weight(f, fs, fe, falloff_frames=falloff_frames)
            _write_world_matrix_and_key(
                target_obj, want, f, bone_name=bone_name,
                key_location=key_location, key_rotation=key_rotation, blend=w, view_layer=vl,
            )
            if abs(w - 1.0) < 1e-6 and key_location and key_rotation:
                pe, _ = _measure_world_error_mm(_read_world_matrix(target_obj, bone_name=bone_name), want)
                max_err_mm = max(max_err_mm, pe)
    finally:
        scene.frame_set(orig_frame)
        vl.update()
    return {
        "target_object": target_obj.name, "bone_name": bone_name,
        "frames_pasted": fe - fs + 1, "max_err_mm": round(max_err_mm, 4), "created_action": created_action,
    }


def xform_hold_world(
    scene, target_obj, bone_name="", *,
    frame_start=1, frame_end=24, reference_frame=None, falloff_frames=0,
    key_location=True, key_rotation=True, view_layer=None,
):
    """Pin ``target_obj`` (or ``bone_name``) in world space to its ``reference_frame`` pose across ``[frame_start, frame_end]``."""
    _check_not_linked(target_obj)
    vl = view_layer or scene.view_layers[0]
    fs, fe = int(frame_start), int(frame_end)
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")
    ref_f = int(fs if reference_frame is None else reference_frame)

    orig_frame = int(scene.frame_current)
    _action, created_action = _ensure_action_slot(target_obj)
    try:
        scene.frame_set(ref_f)
        vl.update()
        ref_world = _read_world_matrix(target_obj, bone_name=bone_name)
        for f in range(fs, fe + 1):
            scene.frame_set(f)
            vl.update()
            w = tmath.range_falloff_weight(f, fs, fe, falloff_frames=falloff_frames)
            _write_world_matrix_and_key(
                target_obj, ref_world, f, bone_name=bone_name,
                key_location=key_location, key_rotation=key_rotation, blend=w, view_layer=vl,
            )
        max_drift_mm = 0.0
        for f in range(max(fs, fs + int(falloff_frames)), min(fe, fe - int(falloff_frames)) + 1):
            scene.frame_set(f)
            vl.update()
            pe, _ = _measure_world_error_mm(_read_world_matrix(target_obj, bone_name=bone_name), ref_world)
            max_drift_mm = max(max_drift_mm, pe)
    finally:
        scene.frame_set(orig_frame)
        vl.update()

    return {
        "target_object": target_obj.name, "bone_name": bone_name or "", "reference_frame": ref_f,
        "frames_held": fe - fs + 1, "max_drift_mm": round(max_drift_mm, 4), "created_action": created_action,
    }


def xform_transfer_world(
    scene, source_obj, target_obj, *,
    source_bone="", target_bone="", frame_start=1, frame_end=24,
    maintain_offset=False, key_location=True, key_rotation=True, view_layer=None,
):
    """Transfer exact world-space trajectory from ``source_obj``/``source_bone`` onto ``target_obj``/``target_bone``."""
    _check_not_linked(target_obj)
    if source_obj is None:
        raise ValueError("Xform transfer requires a source object")
    vl = view_layer or scene.view_layers[0]
    fs, fe = int(frame_start), int(frame_end)
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")
    orig_frame = int(scene.frame_current)
    _action, created_action = _ensure_action_slot(target_obj)
    try:
        offset_m = Matrix.Identity(4)
        if maintain_offset:
            scene.frame_set(fs)
            vl.update()
            m_src0 = _read_world_matrix(source_obj, bone_name=source_bone)
            m_dst0 = _read_world_matrix(target_obj, bone_name=target_bone)
            offset_m = m_src0.inverted_safe() @ m_dst0

        sampled = {}
        for f in range(fs, fe + 1):
            scene.frame_set(f)
            vl.update()
            sampled[f] = _read_world_matrix(source_obj, bone_name=source_bone) @ offset_m

        for f in range(fs, fe + 1):
            scene.frame_set(f)
            vl.update()
            _write_world_matrix_and_key(
                target_obj, sampled[f], f, bone_name=target_bone,
                key_location=key_location, key_rotation=key_rotation, view_layer=vl,
            )

        max_err_mm = 0.0
        for f in range(fs, fe + 1):
            scene.frame_set(f)
            vl.update()
            pe, _ = _measure_world_error_mm(_read_world_matrix(target_obj, bone_name=target_bone), sampled[f])
            max_err_mm = max(max_err_mm, pe)
    finally:
        scene.frame_set(orig_frame)
        vl.update()

    return {
        "source_object": source_obj.name, "source_bone": source_bone or "",
        "target_object": target_obj.name, "target_bone": target_bone or "",
        "frames_transferred": fe - fs + 1, "max_err_mm": round(max_err_mm, 4), "created_action": created_action,
    }


class ANGELO_OT_anim_temp_pivot_create(bpy.types.Operator):
    """Create a temporary world-space pivot empty for rotating or rolling a bone/object around any contact point"""

    bl_idname = "angelo.anim_temp_pivot_create"
    bl_label = "Create Temporary Pivot"
    bl_description = "Spawn a temporary world pivot at the 3D Cursor, floor projection, or active control"
    bl_options = {"REGISTER", "UNDO"}

    pivot_source: EnumProperty(
        name="Pivot Placement",
        items=(
            ("CURSOR", n_("3D Cursor"), n_("Place temporary pivot at the 3D Cursor")),
            ("FLOOR", n_("Floor Projection"), n_("Place temporary pivot directly below the bone on Z = 0")),
            ("TARGET", n_("Active Control"), n_("Place temporary pivot at the active control's origin")),
        ),
        default="CURSOR",
    )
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
            res = create_temp_pivot(
                context.scene, obj, bone_name=bname, pivot_source=self.pivot_source, view_layer=context.view_layer,
            )
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_PIVOT_CREATED).format(pivot=res["pivot_object"], target=bname or obj.name))
        return {"FINISHED"}


class ANGELO_OT_anim_temp_pivot_bake(bpy.types.Operator):
    """Bake a temporary pivot's transform back onto its bone or object across frames and clean up the pivot"""

    bl_idname = "angelo.anim_temp_pivot_bake"
    bl_label = "Bake Temporary Pivot"
    bl_description = "Bake an Angelo Temporary Pivot's motion back onto its target bone or object across frames"
    bl_options = {"REGISTER", "UNDO"}

    frame_start: IntProperty(name="Start Frame", default=1)
    frame_end: IntProperty(name="End Frame", default=24)
    falloff_frames: IntProperty(name="Falloff Frames", default=0, min=0, max=60)
    cleanup: BoolProperty(name="Remove Pivot After Bake", default=True)

    def execute(self, context):
        piv = _find_temp_pivot_in_scene(context.scene, context.active_object)
        if piv is None:
            self.report({"ERROR"}, rpt_(_MSG_PIVOT_NONE))
            return {"CANCELLED"}
        try:
            res = bake_temp_pivot(
                context.scene, piv, frame_start=self.frame_start, frame_end=self.frame_end,
                falloff_frames=self.falloff_frames, cleanup=self.cleanup, view_layer=context.view_layer,
            )
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_PIVOT_BAKED).format(
            target=res["bone_name"] or res["target_object"], count=res["frames_baked"], err=res["max_err_mm"],
        ))
        return {"FINISHED"}


class ANGELO_OT_anim_xform(bpy.types.Operator):
    """World-space Xform utility: copy, paste, pin/hold, or transfer world transforms without constraints"""

    bl_idname = "angelo.anim_xform"
    bl_label = "World-Space Xform"
    bl_description = "Copy, paste, pin/hold, or transfer exact world-space transforms across frames without constraints"
    bl_options = {"REGISTER", "UNDO"}

    operation: EnumProperty(
        name="Operation",
        items=(
            ("COPY_FRAME", n_("Copy Frame"), n_("Copy world transform at current frame")),
            ("COPY_RANGE", n_("Copy Range"), n_("Copy world transforms across frame range")),
            ("PASTE_FRAME", n_("Paste Frame"), n_("Paste copied world transform on current frame")),
            ("PASTE_RANGE", n_("Paste Range"), n_("Paste copied world transforms across frame range")),
            ("HOLD_WORLD", n_("Pin / Hold World"), n_("Lock bone or object to its start-frame world pose across range")),
        ),
        default="HOLD_WORLD",
    )
    bone_name: StringProperty(name="Bone", default="")
    frame_start: IntProperty(name="Start Frame", default=1)
    frame_end: IntProperty(name="End Frame", default=24)
    falloff_frames: IntProperty(name="Blend Falloff", default=0, min=0, max=60)
    key_location: BoolProperty(name="Location", default=True)
    key_rotation: BoolProperty(name="Rotation", default=True)

    def execute(self, context):
        obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_TARGET))
            return {"CANCELLED"}
        bname = self.bone_name.strip()
        if not bname and obj.type == "ARMATURE" and obj.data.bones.active is not None:
            bname = obj.data.bones.active.name
        try:
            if self.operation == "COPY_FRAME":
                res = xform_copy(context.scene, obj, bone_name=bname, view_layer=context.view_layer)
                self.report({"INFO"}, rpt_(_MSG_XFORM_COPIED).format(target=res["source"], frame=res["frame"]))
            elif self.operation == "COPY_RANGE":
                res = xform_copy(
                    context.scene, obj, bone_name=bname,
                    frame_start=self.frame_start, frame_end=self.frame_end, view_layer=context.view_layer,
                )
                self.report({"INFO"}, rpt_(_MSG_XFORM_COPIED_RANGE).format(target=res["source"], count=res["frames_copied"]))
            elif self.operation == "PASTE_FRAME":
                res = xform_paste(
                    context.scene, obj, bone_name=bname,
                    key_location=self.key_location, key_rotation=self.key_rotation, view_layer=context.view_layer,
                )
                self.report({"INFO"}, rpt_(_MSG_XFORM_PASTED).format(target=bname or obj.name, err=res["max_err_mm"]))
            elif self.operation == "PASTE_RANGE":
                res = xform_paste(
                    context.scene, obj, bone_name=bname,
                    frame_start=self.frame_start, frame_end=self.frame_end, falloff_frames=self.falloff_frames,
                    key_location=self.key_location, key_rotation=self.key_rotation, view_layer=context.view_layer,
                )
                self.report({"INFO"}, rpt_(_MSG_XFORM_PASTED).format(target=bname or obj.name, err=res["max_err_mm"]))
            else:
                res = xform_hold_world(
                    context.scene, obj, bone_name=bname,
                    frame_start=self.frame_start, frame_end=self.frame_end, falloff_frames=self.falloff_frames,
                    key_location=self.key_location, key_rotation=self.key_rotation, view_layer=context.view_layer,
                )
                self.report({"INFO"}, rpt_(_MSG_XFORM_HELD).format(
                    target=bname or obj.name, count=res["frames_held"], err=res["max_drift_mm"],
                ))
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_anim_temp_pivot_create,
    ANGELO_OT_anim_temp_pivot_bake,
    ANGELO_OT_anim_xform,
    *PIVOT_SESSION_CLASSES,
)


def register():
    from . import app_hooks
    app_hooks.add_handler(bpy.app.handlers.load_pre, clear_xform_clipboard)
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    clear_xform_clipboard()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    from . import app_hooks
    app_hooks.remove_handler(bpy.app.handlers.load_pre, clear_xform_clipboard)
