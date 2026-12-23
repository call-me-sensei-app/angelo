# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators for Prompt Timeline strips and SOMA Preview Mannequin auditioning.

Every operator is atomic-UNDO safe, refuses linked/override rigs cleanly, preserves omitted flags on
edit, and tracks IDs strictly by ``session_uid``.
"""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator

from . import motion_combo as poses, motion_combo_nla as combo_nla, motion_combo_spec as spec
from . import motion_preview_rig, motion_prompt_timeline as pt
from .motion_combo_ops import _active_combo_card, effective_timeline_items, refresh_ghost_overlay
from .ui_text import iface_, n_, rpt_

_TRISTATE = [
    ("KEEP", n_("Keep"), n_("Leave the current setting unchanged")),
    ("TRUE", n_("On"), n_("Enable this option")),
    ("FALSE", n_("Off"), n_("Disable this option")),
]
_ROOT_EDIT = [
    ("UNCHANGED", n_("Keep"), n_("Leave root motion unchanged")),
    ("KEEP", n_("Moves"), n_("Keep root translation")),
    ("IN_PLACE", n_("In Place"), n_("Remove horizontal travel")),
    ("ROOT", n_("On the Root Bone"), n_("Transfer travel onto the root bone")),
]


def _tristate_bool(val):
    return None if val == "KEEP" else (val == "TRUE")


def _scene_fps(scene):
    return float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)


def _resolve_rig(context):
    card = _active_combo_card()
    if card is not None:
        rig = card.rig_object()
        if rig is not None:
            return rig, card
    obj = getattr(context, "active_object", None)
    if obj is not None and obj.type == "ARMATURE":
        return obj, card
    if obj is not None and obj.type == "MESH":
        for mod in obj.modifiers:
            if mod.type == "ARMATURE" and mod.object is not None:
                return mod.object, card
    return None, card


def _guard_writable_rig(rig):
    if rig is None or getattr(rig, "type", "") != "ARMATURE":
        raise ValueError(iface_(n_("Select an armature rig first.")))
    if (rig.library is not None or rig.override_library is not None
            or rig.data is None or rig.data.library is not None or rig.data.override_library is not None):
        raise ValueError(iface_(n_("Cannot modify a linked or library-overridden rig.")))


def _load_rig_timeline(rig, card):
    if card is not None:
        items = combo_nla.items_from_rig_nla(rig, effective_timeline_items(card))
        return list(items), dict(card.transitions), int(getattr(card, "prompt_global_seed", 0))
    saved = combo_nla.load_or_init_timeline_from_rig(rig)
    return list(saved.get("items") or []), dict(saved.get("transitions") or {}), int(saved.get("global_seed", 0))


def _save_rig_timeline(rig, card, items, transitions, global_seed=0, *, selected_timeline=None, status_note=""):
    pruned = spec.prune_stale_transitions(items, transitions)
    poses.sync_nla_clips(rig, items)
    poses.save_timeline_on_rig(rig, {"items": items, "transitions": pruned, "global_seed": int(global_seed)})
    if card is not None:
        card.timeline_items = items
        card.transitions = pruned
        card.prompt_global_seed = int(global_seed)
        if selected_timeline is not None:
            card.selected_timeline_idx = max(0, min(int(selected_timeline), max(0, len(items) - 1)))
        if status_note:
            card.status_note = status_note
        card._version += 1
        refresh_ghost_overlay(card)
    return pruned


class ANGELO_OT_motion_prompt_strip_add(Operator):
    bl_idname = "angelo.motion_prompt_strip_add"
    bl_label = "Add Prompt Strip"
    bl_description = "Add a text-to-motion prompt card to the Pose Connector timeline with incremental caching"
    bl_options = {"REGISTER", "UNDO"}

    text: StringProperty(name="Prompt", default="A person walks forward")
    seconds: FloatProperty(name="Duration (s)", default=3.0, min=0.5, max=10.0)
    seed: IntProperty(name="Seed", default=0, min=0)
    use_global_seed: BoolProperty(name="Use Global Seed", default=True)
    chain_from_previous: BoolProperty(name="Chain from Previous Pose", default=True)
    blend_to_next: BoolProperty(name="Blend to Next", default=True)
    root_motion: EnumProperty(
        name="Root Motion",
        items=[("KEEP", "Moves", ""), ("IN_PLACE", "In Place", ""), ("ROOT", "On the Root Bone", "")],
        default="KEEP",
    )
    capture_start_pose: BoolProperty(name="Capture Current Pose as Start", default=False)
    capture_end_pose: BoolProperty(name="Capture Current Pose as End", default=False)
    target_frame: IntProperty(name="Start Frame", default=0)

    def execute(self, context):
        rig, card = _resolve_rig(context)
        try:
            _guard_writable_rig(rig)
            items, transitions, g_seed = _load_rig_timeline(rig, card)
            snap_channels = poses.capture(rig, picture=False).channels if (self.capture_start_pose or self.capture_end_pose) else None
            start_pose = {k: v[1] for k, v in snap_channels.items()} if (self.capture_start_pose and snap_channels) else None
            end_pose = {k: v[1] for k, v in snap_channels.items()} if (self.capture_end_pose and snap_channels) else None
            updated, idx = pt.add_prompt_slot(
                items, self.text, self.seconds,
                target_frame=None if self.target_frame <= 0 else int(self.target_frame),
                fps=_scene_fps(context.scene), seed=int(self.seed),
                use_global_seed=bool(self.use_global_seed), chain_from_previous=bool(self.chain_from_previous),
                blend_to_next=bool(self.blend_to_next), root_motion=self.root_motion,
                start_pose=start_pose, end_pose=end_pose,
            )
            _save_rig_timeline(rig, card, updated, transitions, g_seed, selected_timeline=idx,
                               status_note=iface_(n_("Added prompt strip to timeline.")))
        except ValueError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_motion_prompt_strip_edit(Operator):
    bl_idname = "angelo.motion_prompt_strip_edit"
    bl_label = "Edit Prompt Strip"
    bl_description = "Edit a prompt strip's text, duration, seed or pose conditioning (preserves unaffected flags and caches)"
    bl_options = {"REGISTER", "UNDO"}

    item_index: IntProperty(name="Strip Index", default=0, min=0)
    text: StringProperty(name="Prompt", default="")
    seconds: FloatProperty(name="Duration (s)", default=0.0, min=0.0, max=10.0)
    seed: IntProperty(name="Seed", default=-1, min=-1)
    use_global_seed: EnumProperty(name="Use Global Seed", items=_TRISTATE, default="KEEP")
    include_in_generation: EnumProperty(name="Include in Generation", items=_TRISTATE, default="KEEP")
    chain_from_previous: EnumProperty(name="Chain from Previous Pose", items=_TRISTATE, default="KEEP")
    blend_to_next: EnumProperty(name="Blend to Next", items=_TRISTATE, default="KEEP")
    root_motion: EnumProperty(name="Root Motion", items=_ROOT_EDIT, default="UNCHANGED")
    capture_start_pose: BoolProperty(name="Capture Start Pose", default=False)
    capture_end_pose: BoolProperty(name="Capture End Pose", default=False)
    clear_start_pose: BoolProperty(name="Clear Start Pose", default=False)
    clear_end_pose: BoolProperty(name="Clear End Pose", default=False)

    def execute(self, context):
        rig, card = _resolve_rig(context)
        try:
            _guard_writable_rig(rig)
            items, transitions, g_seed = _load_rig_timeline(rig, card)
            snap_channels = poses.capture(rig, picture=False).channels if (self.capture_start_pose or self.capture_end_pose) else None
            updated, pruned = pt.edit_prompt_slot(
                items, self.item_index,
                text=self.text if self.text.strip() else None,
                seconds=self.seconds if self.seconds >= 0.5 else None,
                fps=_scene_fps(context.scene),
                seed=None if self.seed < 0 else int(self.seed),
                use_global_seed=_tristate_bool(self.use_global_seed),
                include_in_generation=_tristate_bool(self.include_in_generation),
                chain_from_previous=_tristate_bool(self.chain_from_previous),
                blend_to_next=_tristate_bool(self.blend_to_next),
                root_motion=None if self.root_motion == "UNCHANGED" else self.root_motion,
                start_pose={k: v[1] for k, v in snap_channels.items()} if (self.capture_start_pose and snap_channels) else None,
                end_pose={k: v[1] for k, v in snap_channels.items()} if (self.capture_end_pose and snap_channels) else None,
                clear_start_pose=bool(self.clear_start_pose),
                clear_end_pose=bool(self.clear_end_pose),
                transitions=transitions,
            )
            _save_rig_timeline(rig, card, updated, pruned, g_seed, selected_timeline=self.item_index,
                               status_note=iface_(n_("Updated prompt strip; unaffected clips remain cached.")))
        except ValueError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_motion_prompt_strip_resize(Operator):
    bl_idname = "angelo.motion_prompt_strip_resize"
    bl_label = "Resize Prompt Strip"
    bl_description = "Change a prompt strip's duration continuously (0.5-10.0 s) and reflow downstream strips"
    bl_options = {"REGISTER", "UNDO"}

    item_index: IntProperty(name="Strip Index", default=0, min=0)
    seconds: FloatProperty(name="Duration (s)", default=3.0, min=0.5, max=10.0)

    def execute(self, context):
        rig, card = _resolve_rig(context)
        try:
            _guard_writable_rig(rig)
            items, transitions, g_seed = _load_rig_timeline(rig, card)
            updated, pruned = pt.resize_prompt_slot(
                items, self.item_index, self.seconds, fps=_scene_fps(context.scene), transitions=transitions,
            )
            _save_rig_timeline(rig, card, updated, pruned, g_seed, selected_timeline=self.item_index)
        except ValueError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_motion_prompt_strip_remove(Operator):
    bl_idname = "angelo.motion_prompt_strip_remove"
    bl_label = "Remove Prompt Strip"
    bl_description = "Remove a prompt strip from the Pose Connector timeline and prune stale boundary transitions"
    bl_options = {"REGISTER", "UNDO"}

    item_index: IntProperty(name="Strip Index", default=0, min=0)

    def execute(self, context):
        rig, card = _resolve_rig(context)
        try:
            _guard_writable_rig(rig)
            items, transitions, g_seed = _load_rig_timeline(rig, card)
            updated, pruned = spec.delete_timeline_item(items, self.item_index, transitions=transitions)
            _save_rig_timeline(rig, card, updated, pruned, g_seed, selected_timeline=max(0, self.item_index - 1))
        except ValueError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_motion_prompt_sequence_generate(Operator):
    bl_idname = "angelo.motion_prompt_sequence_generate"
    bl_label = "Generate Missing Prompt Strips"
    bl_description = "Plan and queue incremental per-strip text-to-motion generation for uncached prompt strips only"
    bl_options = {"REGISTER", "UNDO"}

    global_seed: IntProperty(name="Global Seed", default=0, min=0)
    submit_job: BoolProperty(name="Submit Motion Job", default=True)

    def execute(self, context):
        from . import motion_prompt_job, ui
        from .motion_card_actions import refusal_text
        rig, card = _resolve_rig(context)
        try:
            _guard_writable_rig(rig)
            res = motion_prompt_job.submit_prompt_sequence(
                ui.get_controller(), context.window, rig,
                global_seed=int(self.global_seed), card=card, submit=bool(self.submit_job),
            )
            if res["pending"] == 0:
                msg = iface_(n_("All {count} prompt strips are ready; nothing to remake."), count=res["reused"])
            else:
                msg = iface_(n_("Queued {pending} prompt strips ({reused} ready strips kept)."),
                             pending=res["pending"], reused=res["reused"])
            if card is not None:
                card.status_note = msg
                card._version += 1
            self.report({"INFO"}, msg)
        except Exception as err:   # noqa: BLE001
            self.report({"ERROR"}, refusal_text(err))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_motion_preview_mannequin(Operator):
    bl_idname = "angelo.motion_preview_mannequin"
    bl_label = "Preview on SOMA Mannequin"
    bl_description = "Spawn or select Angelo's lightweight SOMA Preview Mannequin for zero-rig prompt auditioning"
    bl_options = {"REGISTER", "UNDO"}

    reuse_existing: BoolProperty(name="Reuse Existing Mannequin", default=True)

    def execute(self, context):
        arm, created = motion_preview_rig.find_or_create_mannequin(
            context.scene, reuse=bool(self.reuse_existing), select=True,
        )
        msg = iface_(n_("Created SOMA Preview Mannequin '{name}'."), name=arm.name) if created else iface_(
            n_("Selected SOMA Preview Mannequin '{name}'."), name=arm.name
        )
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class ANGELO_OT_motion_apply_preview_to_rig(Operator):
    bl_idname = "angelo.motion_apply_preview_to_rig"
    bl_label = "Apply Preview Take to Character"
    bl_description = "Retarget and foot-plant the active SOMA Preview Mannequin action onto the target character rig"
    bl_options = {"REGISTER", "UNDO"}

    preview_name: StringProperty(name="Preview Rig", default="")
    target_name: StringProperty(name="Target Rig", default="")
    root_motion: EnumProperty(
        name="Root Motion",
        items=[("KEEP", "Moves", "Keep root translation"),
               ("IN_PLACE", "In Place", "Remove horizontal travel"),
               ("ROOT", "On the Root Bone", "Transfer travel onto the root bone")],
        default="KEEP",
    )
    plant_feet: BoolProperty(name="Plant Feet", default=True)

    def execute(self, context):
        scene = context.scene
        preview = scene.objects.get(self.preview_name) if self.preview_name else motion_preview_rig.find_preview_mannequin(scene)
        target = scene.objects.get(self.target_name) if self.target_name else getattr(context, "active_object", None)
        if target is None or (preview is not None and int(target.session_uid) == int(preview.session_uid)):
            target = next((o for o in context.selected_objects
                           if o.type == "ARMATURE" and not motion_preview_rig.is_preview_mannequin(o)), None)
        try:
            res = motion_preview_rig.apply_preview_action_to_rig(
                preview, target, scene, root_motion=self.root_motion, plant_feet=bool(self.plant_feet),
            )
        except ValueError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(n_("Applied '{action}' to '{target}'."),
                                   action=res["action"], target=res["target"]))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_motion_prompt_strip_add,
    ANGELO_OT_motion_prompt_strip_edit,
    ANGELO_OT_motion_prompt_strip_resize,
    ANGELO_OT_motion_prompt_strip_remove,
    ANGELO_OT_motion_prompt_sequence_generate,
    ANGELO_OT_motion_preview_mannequin,
    ANGELO_OT_motion_apply_preview_to_rig,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
