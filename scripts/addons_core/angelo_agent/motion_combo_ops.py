# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose Connector clip/gap operators, modal strip drag HUD and timeline UI helpers."""

import time

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator

from . import card_kit as kit, card_scene, motion_combo_nla as combo_nla
from . import motion_combo_preview as preview, motion_combo_spec as spec, motion_combo_text as T
from .motion_card import switch_card
from .ui_text import iface_, plural_, rpt_


def _gaps_filled_text(count):
    return plural_(count, "Generated {count} CPU transition gap; clips and key poses kept intact.",
                   "Generated {count} CPU transition gaps; clips and key poses kept intact.")


def _action(rig):
    return rig.animation_data.action if rig is not None and rig.animation_data else None


def _button(action, title, enabled=True, style="secondary", value=None):
    return action, value, iface_(title), style, enabled


def effective_timeline_items(card):
    """Ordered clip & key-pose items for overlay preview and multi-gap CPU generation."""
    return combo_nla.build_effective_timeline_items(card)


def refresh_ghost_overlay(card):
    if not card.show_ghost_overlay:
        preview.clear_ghost_path_overlay()
        return
    rig = card.rig_object()
    mw = getattr(rig, "matrix_world", None) if rig is not None else None
    overlay = preview.overlay_from_combo_entries(
        card.entries, card._timing(), rig_matrix=mw, parent_matrix=combo_nla.rig_parent_matrix(rig),
        transitions=card.transitions, timeline_items=card.timeline_items or None,
        contact_anchors=getattr(card, "contact_anchors", None),
        clearance_warnings=getattr(card, "clearance_warnings", None),
    )
    preview.install_ghost_path_overlay(overlay)


def draw_clips_and_overlay(card, b, times):
    from . import motion_combo_prompt_ui
    b.checkbox("toggle_ghost", None, iface_(T.SHOW_GHOST_PATH), card.show_ghost_overlay)
    b.gap(6)
    items = effective_timeline_items(card)
    motion_combo_prompt_ui.draw_prompt_timeline_section(card, b, items)
    b.disclosure("clips", iface_(T.CLIP_SECTION), card.open_section == "clips")
    if card.open_section != "clips":
        b.gap(6)
        return
    b.gap(6)
    gaps = spec.find_timeline_gaps(items, existing_transitions=card.transitions)
    clip_count = sum(1 for it in items if it.get("kind") == "clip")
    filled = sum(1 for g in gaps if g["filled"])
    if items:
        clip_text = plural_(clip_count, "{count} clip", "{count} clips")
        gap_text = plural_(len(gaps), "{count} gap", "{count} gaps")
        b.paragraph(iface_(T.CLIP_COUNT, clips=clip_text, gaps=gap_text, filled=filled), 12, kit.MUTED)
        b.gap(5)
    b.buttons(
        [
            _button("drop_clip", T.DROP_CLIP),
            _button("drag_clip", T.DRAG_CLIP, bool(card.timeline_items)),
            _button("generate_all_gaps", T.GENERATE_ALL_GAPS, bool(gaps), "primary"),
        ],
        align="left",
        size=12,
        height=28,
    )
    if card.timeline_items and 0 <= card.selected < len(card.timeline_items):
        cur_item = card.timeline_items[card.selected]
        if cur_item.get("kind") == "clip":
            b.gap(6)
            b.paragraph(iface_(T.CLIP_OFFSET, frame=int(cur_item["start"])), 12, kit.MUTED)
            b.gap(4)
            b.buttons(
                [("nudge_clip", str(step), "%+d" % step, "secondary", True) for step in (-5, -1, 1, 5)],
                align="left",
                size=12,
                height=26,
            )
    if gaps:
        b.gap(6)
        gap_idx = min(max(0, card.selected - 1), len(gaps) - 1)
        b.buttons(
            [("revise_gap", str(gaps[gap_idx]["index"]), iface_(T.REVISE_GAP), "secondary", True)],
            align="left",
            size=12,
            height=28,
        )
    from . import motion_combo_checks_ui as checks_ui
    checks_ui.draw_checks_section(card, b, items)
    b.gap(6)


def perform_timeline_action(card, action, value, rig, scene, host):
    from . import motion_combo_prompt_ui as prompt_ui
    if prompt_ui.perform_prompt_action(card, action, value, rig, scene, host=host):
        return True
    from . import card_host, motion_combo as poses, motion_combo_checks_ui as checks_ui
    if action == "set_transition_mode":
        if value in ("AUDITION_CUT", "CONTINUOUS_PERFORMANCE"):
            card.transition_mode = value
            for it in card.timeline_items:
                it["transition_mode"] = value
            if card.timeline_items:
                poses.save_timeline_on_rig(rig, {"items": card.timeline_items, "transitions": card.transitions})
        return True
    if action == "check_joins":
        checks_ui.run_checks_on_card(card, rig, scene)
        return True
    if action == "drop_clip":
        action_block = _action(rig)
        if action_block is None:
            card.error = iface_(T.NO_CLIP_ACTION)
            return True
        dropped = poses.drop_action_clip_onto_rig(
            rig, action_block, int(scene.frame_current),
            combo_nla.items_from_rig_nla(rig, effective_timeline_items(card)),
        )
        card.timeline_items = dropped["items"]
        card.transitions = spec.prune_stale_transitions(card.timeline_items, card.transitions)
        card.selected_timeline_idx = dropped["inserted_index"]
        card.status_note = ""
        poses.save_timeline_on_rig(rig, {"items": card.timeline_items, "transitions": card.transitions})
        refresh_ghost_overlay(card)
        return True
    if action == "nudge_clip":
        idx = int(getattr(card, "selected_timeline_idx", card.selected))
        if card.timeline_items and 0 <= idx < len(card.timeline_items):
            card.timeline_items, _ = spec.drag_clip_offset(card.timeline_items, idx, int(value))
            card.transitions = spec.prune_stale_transitions(card.timeline_items, card.transitions)
            poses.sync_nla_clips(rig, card.timeline_items)
            poses.save_timeline_on_rig(rig, {"items": card.timeline_items, "transitions": card.transitions})
            refresh_ghost_overlay(card)
        return True
    if action == "drag_clip":
        idx = int(getattr(card, "selected_timeline_idx", card.selected))
        if card.timeline_items and 0 <= idx < len(card.timeline_items):
            with bpy.context.temp_override(**card_host.context_of(host.origin())):
                bpy.ops.angelo.motion_combo_drag_strip('INVOKE_DEFAULT', item_index=idx)
        return True
    if action == "generate_all_gaps":
        res = poses.generate_all_missing_gaps_on_rig(rig, {"items": effective_timeline_items(card), "transitions": card.transitions})
        card.timeline_items, card.transitions = res["timeline"]["items"], res["timeline"]["transitions"]
        poses.save_timeline_on_rig(rig, res["timeline"])
        card.status_note = _gaps_filled_text(len(res["generated_gaps"])) if res["generated_gaps"] else iface_(T.NO_GAPS_MISSING)
        refresh_ghost_overlay(card); return True
    if action == "revise_gap":
        items = effective_timeline_items(card)
        gap_idx = int(value) if value is not None else max(0, card.selected - 1)
        result = poses.revise_single_gap_on_rig(
            rig, {"items": items, "transitions": card.transitions}, gap_idx,
        )
        card.timeline_items = result["timeline"]["items"]
        card.transitions = result["timeline"]["transitions"]
        card.status_note = iface_(T.GAP_REVISED, index=result["gap_index"] + 1, seed=result["seed"])
        refresh_ghost_overlay(card)
        return True
    return False


def result_action(card, action, host, rig, scene):
    from . import motion_between_card
    card.playing, was_playing = None, card.playing
    if action == "again":
        card.phase, card.error = "compose", ""
        return
    if card._recall_frame(rig) is None:
        card.error = iface_(T.STALE)
        return
    if action == "refine":
        if card.effects or not card.humanoid:
            return
        between = motion_between_card.BetweenCard(rig, scene)
        between.select_gap(rig, *card._gap(card._timing()))
        switch_card(host, card.scene_scope, between)
    elif action == "play" and not was_playing:
        receipt = card.record["receipt"]
        card.playing = start = time.monotonic()
        rate = scene.render.fps / scene.render.fps_base

        def tick():
            live = card_scene.scene(card, host)
            if card.playing != start:
                return None
            action_block = _action(card.rig_object())
            if live is None or action_block is None or action_block.session_uid != receipt["action_uid"]:
                card.playing = None
                card.error = iface_(T.STALE)
                host.redraw()
                return None
            frame = receipt["start"] + round((time.monotonic() - start) * rate)
            live.frame_set(min(frame, receipt["last"]))
            if frame >= receipt["last"]:
                card.playing = None
                host.redraw()
                return None
            return 1 / rate
        host.after(0., tick)


def _active_combo_card():
    from . import card_host
    state = getattr(card_host, "_active", None)
    card = getattr(state, "card", None) if state is not None else None
    return card if getattr(card, "kind", None) == "motion_combo" else None


def _draw_drag_strip_hud(op, context=None):
    from . import canvas_rtl, viewport_hud
    region = getattr(context, "region", None) if context is not None else None
    if region is None:
        region = getattr(bpy.context, "region", None)
    if region is None:
        return
    title = iface_(T.DRAG_HUD_TITLE, name=op._clip_label, frame=op._current_start)
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            viewport_hud.draw_hud_pill(region, canvas_rtl.visual(title), canvas_rtl.visual(iface_(T.DRAG_HUD_HINT)))
    finally:
        canvas_rtl.end()


class ANGELO_OT_motion_combo_drop_clip(Operator):
    bl_idname = "angelo.motion_combo_drop_clip"
    bl_label = "Drop Clip into Pose Connector"
    bl_description = "Place an animation action clip onto the Pose Connector timeline and sync NLA tracks"
    bl_options = {'REGISTER', 'UNDO'}

    action_name: StringProperty(name="Action", default="")
    start_frame: IntProperty(name="Start Frame", default=1)
    use_current_frame: BoolProperty(name="Use Playhead Frame", default=True)

    def execute(self, context):
        from . import motion_combo as poses
        card = _active_combo_card()
        rig = card.rig_object() if card is not None else getattr(context, "active_object", None)
        if rig is None or getattr(rig, "type", "") != "ARMATURE":
            self.report({'ERROR'}, rpt_(T.NO_CHARACTER))
            return {'CANCELLED'}
        action = bpy.data.actions.get(self.action_name) if self.action_name else _action(rig)
        if action is None:
            self.report({'ERROR'}, rpt_(T.NO_CLIP_ACTION))
            return {'CANCELLED'}
        frame = int(context.scene.frame_current) if self.use_current_frame else int(self.start_frame)
        if card is not None:
            items = combo_nla.items_from_rig_nla(rig, effective_timeline_items(card))
            cur_trans = card.transitions
        else:
            existing_tl = combo_nla.load_or_init_timeline_from_rig(rig)
            items, cur_trans = existing_tl["items"], existing_tl["transitions"]
        dropped = poses.drop_action_clip_onto_rig(rig, action, frame, items)
        pruned = spec.prune_stale_transitions(dropped["items"], cur_trans)
        poses.save_timeline_on_rig(rig, {"items": dropped["items"], "transitions": pruned})
        if card is not None:
            card.timeline_items = dropped["items"]
            card.transitions = pruned
            card.selected = dropped["inserted_index"]
            card._version += 1
            refresh_ghost_overlay(card)
        return {'FINISHED'}


class ANGELO_OT_motion_combo_reorder_clip(Operator):
    bl_idname = "angelo.motion_combo_reorder_clip"
    bl_label = "Reorder Pose Connector Clip"
    bl_description = "Reorder or offset a clip on the Pose Connector timeline and keep NLA strips synchronized"
    bl_options = {'REGISTER', 'UNDO'}

    src_index: IntProperty(name="From Index", default=0, min=0)
    dst_index: IntProperty(name="To Index", default=0, min=0)
    frame_delta: IntProperty(name="Frame Offset", default=0)

    def execute(self, context):
        from . import motion_combo as poses
        card = _active_combo_card()
        if card is None or not card.timeline_items:
            return {'CANCELLED'}
        rig = card.rig_object()
        if rig is None:
            self.report({'ERROR'}, rpt_(T.NO_CHARACTER))
            return {'CANCELLED'}
        try:
            if self.frame_delta:
                card.timeline_items, _ = spec.drag_clip_offset(card.timeline_items, self.src_index, self.frame_delta)
            else:
                card.timeline_items = spec.reorder_timeline_item(card.timeline_items, self.src_index, self.dst_index)
                card.selected = self.dst_index
            card.transitions = spec.prune_stale_transitions(card.timeline_items, card.transitions)
            poses.sync_nla_clips(rig, card.timeline_items)
            poses.save_timeline_on_rig(rig, {"items": card.timeline_items, "transitions": card.transitions})
            card._version += 1
            refresh_ghost_overlay(card)
        except ValueError as err:
            self.report({'ERROR'}, str(err))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_motion_combo_drag_strip(Operator):
    bl_idname = "angelo.motion_combo_drag_strip"
    bl_label = "Drag Clip on Timeline"
    bl_description = "Interactively drag a Pose Connector clip's start-frame offset with live NLA and ghost path updates"
    bl_options = {'REGISTER', 'UNDO'}

    item_index: IntProperty(name="Clip Index", default=0, min=0)
    pixels_per_frame: FloatProperty(name="Pixels per Frame", default=8.0, min=1.0, max=64.0)

    _card = _rig = _orig_items = _orig_transitions = _draw_2d = None
    _start_mouse_x = 0
    _current_start = 1
    _clip_label = ""

    def _cleanup(self, context):
        from . import viewport_hud
        if self._draw_2d is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._draw_2d, "WINDOW")
            self._draw_2d = None
        viewport_hud.clear_status(context)
        viewport_hud.tag_3d_redraw(context)

    def invoke(self, context, event):
        from . import viewport_hud
        card = _active_combo_card()
        if card is None or not (0 <= self.item_index < len(card.timeline_items)):
            return {'CANCELLED'}
        rig = card.rig_object()
        if rig is None:
            self.report({'ERROR'}, rpt_(T.NO_CHARACTER))
            return {'CANCELLED'}
        self._card = card
        self._rig = rig
        self._orig_items = [dict(it) for it in card.timeline_items]
        self._orig_transitions = dict(card.transitions)
        self._start_mouse_x = int(event.mouse_x)
        self._clip_label = str(card.timeline_items[self.item_index].get("name", ""))
        self._current_start = int(card.timeline_items[self.item_index]["start"])
        if context.area is not None and context.area.type == "VIEW_3D":
            self._draw_2d = bpy.types.SpaceView3D.draw_handler_add(_draw_drag_strip_hud, (self, context), "WINDOW", "POST_PIXEL")
        viewport_hud.set_status(context, iface_(T.DRAG_HUD_HINT))
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        from . import input_policy, motion_combo as poses
        if input_policy.overlay_passes(event, context.window_manager):
            return {'PASS_THROUGH'}
        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            self._card.timeline_items = self._orig_items
            self._card.transitions = dict(self._orig_transitions or {})
            poses.sync_nla_clips(self._rig, self._card.timeline_items)
            self._card._version += 1
            refresh_ghost_overlay(self._card)
            self._cleanup(context)
            return {'CANCELLED'}
        if event.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'} and event.value == 'PRESS':
            poses.save_timeline_on_rig(self._rig, {"items": self._card.timeline_items, "transitions": self._card.transitions})
            self._cleanup(context)
            return {'FINISHED'}
        if event.type == 'MOUSEMOVE':
            delta = int(round((int(event.mouse_x) - self._start_mouse_x) / max(1.0, float(self.pixels_per_frame))))
            updated, _ = spec.drag_clip_offset(self._orig_items, self.item_index, delta)
            self._card.timeline_items = updated
            self._card.transitions = spec.prune_stale_transitions(updated, self._orig_transitions or {})
            self._current_start = int(updated[self.item_index]["start"])
            poses.sync_nla_clips(self._rig, updated)
            self._card._version += 1
            refresh_ghost_overlay(self._card)
            if context.area is not None:
                context.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        from . import motion_combo as poses
        if self._card is not None and self._orig_items is not None:
            self._card.timeline_items = self._orig_items
            if self._orig_transitions is not None:
                self._card.transitions = dict(self._orig_transitions)
            if self._rig is not None:
                poses.sync_nla_clips(self._rig, self._card.timeline_items)
            refresh_ghost_overlay(self._card)
        self._cleanup(context)


class ANGELO_OT_motion_combo_toggle_ghost_overlay(Operator):
    bl_idname = "angelo.motion_combo_toggle_ghost_overlay"
    bl_label = "Show Ghost Poses & Path"
    bl_description = "Toggle the 3D viewport semi-transparent ghost pose skeletons and character root path overlay"

    def execute(self, context):
        card = _active_combo_card()
        if card is not None:
            card.show_ghost_overlay = not card.show_ghost_overlay
            refresh_ghost_overlay(card)
            card._version += 1
        elif preview.ghost_path_overlay_active():
            preview.clear_ghost_path_overlay()
        else:
            preview.install_ghost_path_overlay(preview.build_ghost_and_root_path_overlay([]))
        return {'FINISHED'}


class ANGELO_OT_motion_combo_generate_all_gaps(Operator):
    bl_idname = "angelo.motion_combo_generate_all_gaps"
    bl_label = "Generate All Gaps (CPU)"
    bl_description = "Generate smooth CPU transitions across all missing timeline gaps while keeping clips and poses locked"
    bl_options = {'REGISTER', 'UNDO'}

    seed: IntProperty(name="Seed", default=0, min=0)
    overwrite_existing: BoolProperty(name="Overwrite Existing Gaps", default=False)

    def execute(self, context):
        from . import motion_combo as poses
        card = _active_combo_card()
        if card is None:
            return {'CANCELLED'}
        rig = card.rig_object()
        if rig is None:
            self.report({'ERROR'}, rpt_(T.NO_CHARACTER))
            return {'CANCELLED'}
        items = effective_timeline_items(card)
        result = poses.generate_all_missing_gaps_on_rig(
            rig, {"items": items, "transitions": card.transitions},
            seed=self.seed, overwrite_existing=self.overwrite_existing,
        )
        card.timeline_items = result["timeline"]["items"]
        card.transitions = result["timeline"]["transitions"]
        card.status_note = _gaps_filled_text(len(result["generated_gaps"])) if result["generated_gaps"] else iface_(T.NO_GAPS_MISSING)
        card._version += 1
        refresh_ghost_overlay(card)
        return {'FINISHED'}


class ANGELO_OT_motion_combo_revise_gap(Operator):
    bl_idname = "angelo.motion_combo_revise_gap"
    bl_label = "Revise Gap"
    bl_description = "Regenerate only the chosen transition gap on CPU while keeping adjacent clips, other gaps and user key poses intact"
    bl_options = {'REGISTER', 'UNDO'}

    gap_index: IntProperty(name="Gap Index", default=0, min=0)
    style: EnumProperty(
        name="Style",
        items=[(k, T.STYLE[k], T.STYLE[k]) for k in spec.EASING],
        default="FLOW",
    )
    seed: IntProperty(name="Seed", default=-1, min=-1)
    timing_bias: FloatProperty(name="Timing Bias", default=0.0, min=-0.85, max=0.85)

    def execute(self, context):
        from . import motion_combo as poses
        card = _active_combo_card()
        if card is None:
            return {'CANCELLED'}
        rig = card.rig_object()
        if rig is None:
            self.report({'ERROR'}, rpt_(T.NO_CHARACTER))
            return {'CANCELLED'}
        items = effective_timeline_items(card)
        try:
            result = poses.revise_single_gap_on_rig(
                rig,
                {"items": items, "transitions": card.transitions},
                self.gap_index,
                style=self.style,
                seed=None if self.seed < 0 else self.seed,
                timing_bias=self.timing_bias,
            )
        except ValueError as err:
            self.report({'ERROR'}, str(err))
            return {'CANCELLED'}
        card.timeline_items = result["timeline"]["items"]
        card.transitions = result["timeline"]["transitions"]
        card.status_note = iface_(T.GAP_REVISED, index=result["gap_index"] + 1, seed=result["seed"])
        card._version += 1
        refresh_ghost_overlay(card)
        return {'FINISHED'}


EXTRA_CLASSES = (
    ANGELO_OT_motion_combo_drop_clip,
    ANGELO_OT_motion_combo_reorder_clip,
    ANGELO_OT_motion_combo_drag_strip,
    ANGELO_OT_motion_combo_toggle_ghost_overlay,
    ANGELO_OT_motion_combo_generate_all_gaps,
    ANGELO_OT_motion_combo_revise_gap,
)
