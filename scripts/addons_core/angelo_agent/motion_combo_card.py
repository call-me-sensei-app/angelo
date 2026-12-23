# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose Connector stays beside the rig while the animator works. Captures are private to this editing session."""

import bpy
from bpy.types import Operator

from . import card_kit as kit, card_scene, motion_combo_ops as ops, motion_combo_preview as preview
from . import motion_combo_spec as spec, motion_combo_text as T
from .motion_card import MotionCard, character
from .motion_combo_ops import (  # noqa: F401 - re-exported operators and helpers
    ANGELO_OT_motion_combo_drag_strip,
    ANGELO_OT_motion_combo_drop_clip,
    ANGELO_OT_motion_combo_generate_all_gaps,
    ANGELO_OT_motion_combo_reorder_clip,
    ANGELO_OT_motion_combo_revise_gap,
    ANGELO_OT_motion_combo_toggle_ghost_overlay,
    _action,
    _active_combo_card,
    _button,
    _draw_drag_strip_hud,
)
from .ui_text import iface_, n_


def _adjust(b, key, label, value, minimum):
    b.paragraph(iface_(label, frames=value), 12.5)
    b.gap(4)
    b.buttons([(key, str(step), "%+d" % step, "secondary", minimum <= value + step <= spec.LIMIT)
               for step in (-5, -1, 1, 5)], align="left", size=12, height=28)
    b.gap(9)


class ComboCard(MotionCard):
    kind, pack, engine = "motion_combo", None, None
    T = T
    modal = False
    drag_action, reorder_action = "move_panel", "pose"
    scene_actions = frozenset({"mode", "capture", "recall", "replace", "generate", "refine", "load", "insert",
                               "start", "play", "drop_clip", "nudge_clip", "drag_clip", "generate_all_gaps",
                               "revise_gap", "toggle_ghost", "set_transition_mode", "check_joins",
                               "prompt_add", "prompt_shorter", "prompt_longer", "prompt_toggle_chain",
                               "prompt_remove", "prompt_generate", "prompt_seed_dec", "prompt_seed_inc",
                               "prompt_seed_rand"})
    open_section = anchor = playing = saved_uid = None
    dirty = closing = False
    pending_insert = None

    def __init__(self, rig):
        from . import motion_combo as poses, motion_combo_prompt_ui as prompt_ui
        super().__init__(rig, ("free", None))
        self.entries, self.effects, self.past, self.future = [], [], [], []
        self.selected, self.start = 0, 1
        saved = poses.load_timeline_from_rig(rig) if rig is not None else None
        self.timeline_items = list(saved["items"]) if isinstance(saved, dict) else []
        self.transitions = dict(saved["transitions"]) if isinstance(saved, dict) else {}
        self.transition_mode = (self.timeline_items[0].get("transition_mode", "AUDITION_CUT") if self.timeline_items else "AUDITION_CUT")
        self.show_ghost_overlay, self.status_note = False, ""
        self.last_check_report, self.contact_anchors, self.clearance_warnings = None, [], []
        prompt_ui.init_prompt_state(self, saved)

    def editor_fields(self):
        from . import motion_combo_prompt_ui as prompt_ui; return prompt_ui.prompt_editor_fields(self)

    def key_event(self, event, host):
        from . import motion_combo_prompt_ui as prompt_ui; return prompt_ui.prompt_key_event(self, event, host)

    def _auto_key(self):
        scene = card_scene.scene_of(self) if hasattr(self, "opened_scene") else None
        return bool(scene and scene.tool_settings.use_keyframe_insert_auto)

    def version(self):
        rig = self.rig_object()
        action = _action(rig)
        scene = card_scene.scene_of(self) if hasattr(self, "opened_scene") else None
        from . import motion_combo_prompt_ui as prompt_ui
        return super().version() + (self.anchor, self.playing, getattr(rig, "mode", None),
                                    (scene.frame_current, scene.frame_subframe) if scene and not self.playing else None,
                                    getattr(action, "session_uid", None), self._auto_key(),
                                    self.show_ghost_overlay, len(self.timeline_items), len(self.transitions),
                                    self.transition_mode, self.status_note, self.last_check_report is not None,
                                    prompt_ui.prompt_version(self))

    def closed(self, how):
        preview.clear_ghost_path_overlay()
        super().closed(how)

    def _effective_timeline_items(self): return ops.effective_timeline_items(self)
    def _refresh_ghost_overlay(self): ops.refresh_ghost_overlay(self)
    def drag(self, x, top): self.anchor = x, top
    def _timing(self): return list(spec.timing([e[0] for e in self.entries], self.start))

    def job_finished(self):
        if self.phase == "done":
            if self.pending_insert is not None:
                self.entries, self.selected = self.pending_insert
                self.past.clear(); self.future.clear()
            self.saved_uid, self.dirty = self.record["receipt"]["action_uid"], False
        else:
            self.error, self.phase = self.failure_reason(), "compose"
        self.pending_insert = None

    def _recall_frame(self, rig):
        # Only a clean take has an arrival time on the active action. Keep drafts on the playhead.
        action = _action(rig)
        if not self.dirty and action and action.session_uid == self.saved_uid:
            return self._timing()[self.selected][0]
        return None

    def fields(self):
        fields = super().fields()
        if self.phase == "done":
            receipt = self.record["receipt"]
            fields.update(first=receipt["start"], last=receipt["last"])
        return fields

    def layout(self, view, region_w, region_h, scale, ui):
        if self.phase not in {"compose", "done"}:
            return super().layout(view, region_w, region_h, scale, ui)

        def plan(size):
            b = kit.Builder(view, size, min(425 * size, region_w - 32 * size), ui, padding=18)
            self._panel(b)
            b.close_button("close")
            b.limit(region_h - 32 * size)
            if self.anchor is None:
                x, top = region_w - b.width - 18 * size, region_h - 32 * size
            else:
                x, top = self.anchor
            return b.place(x, top, False, (region_w, region_h))
        return kit.fit(plan, region_w, region_h, scale)

    def _panel(self, b):
        rig = self.rig_object()
        name, times = (rig.name if rig else ""), self._timing()
        subtitle = name
        if times:
            scene = card_scene.scene_of(self)
            fps = scene.render.fps / scene.render.fps_base if scene else 24
            subtitle = iface_(T.SUBTITLE, character=name, first=self.start, last=times[-1][1],
                              seconds="%.2f" % ((times[-1][1] - self.start) / fps))
        self._heading(b, "motion", iface_(T.DONE if self.phase == "done" else T.TITLE), subtitle)
        b.title_handle(self.drag_action, b.y, buttons=1)
        b.scroll_begin("compose")
        if not rig:
            b.notice("warn", iface_(T.NO_CHARACTER))
        elif self.closing:
            b.notice("warn", iface_(T.SAVE))
        else:
            if times:
                self.selected = max(0, min(int(self.selected), len(times) - 1))
                preview.strip(b, self.entries, self.selected, times, lambda f: iface_(T.FRAME, frame=f))
                b.paragraph(iface_(T.SELECTED, index=self.selected + 1, total=len(times),
                                   frame=times[self.selected][0]), 12.5, kit.MUTED)
                if self.selected:
                    before, after = (self.entries[j][1].channels["location"][1]
                                     for j in (self.selected - 1, self.selected))
                    delta = "   ".join("%s %+.3g" % (axis, end - start) for axis, start, end in zip("XYZ", before, after)
                                       if start is not None and end is not None and end != start)
                    if delta:
                        b.gap(4)
                        b.paragraph(iface_(T.OFFSET, delta=delta), 12, kit.MUTED)
                b.gap(8)
            if self.phase == "done":
                self._result(b, times)
            else:
                self._compose(b, rig, times)
        if self.error:
            b.gap(6)
            b.notice("error", self.error)
        elif self.status_note:
            b.gap(6)
            b.notice("info", self.status_note)
        b.scroll_end()
        b.gap(12)
        if self.closing:
            b.buttons([_button("discard", T.DISCARD), _button("keep", T.KEEP_DRAFT, style="primary")])
        elif not rig:
            b.buttons([_button("close", T.CLOSE)])
        elif self.phase == "done":
            b.buttons([_button("again", T.AGAIN), _button("play", T.STOP_PLAY if self.playing else T.PLAY,
                                                          style="primary")])
        else:
            b.buttons([_button("capture", T.CAPTURE, style="primary" if len(times) < 2 else "secondary"),
                       _button("generate", T.GENERATE, len(times) >= 2, "primary")])

    def _compose(self, b, rig, times):
        if self._auto_key():
            b.notice("warn", iface_(T.AUTO_KEY))
            b.gap(8)
        if len(times) < 2:
            b.paragraph(iface_(T.NEXT if times else T.FIRST), 13, kit.MUTED)
            b.gap(10)
        if rig.mode == 'OBJECT':
            b.buttons([_button("mode", T.MODE)], align="left", size=12, height=28)
            b.gap(8)
        if not times and spec.saved(_action(rig)):
            b.buttons([_button("load", T.LOAD)], align="left", size=12, height=30)
            b.gap(8)
        if times:
            entry = self.entries[self.selected][0]
            frame = self._recall_frame(rig)
            recall = iface_(T.RECALL) if frame is None else iface_(T.RECALL_AT, frame=frame)
            b.buttons([("recall", None, recall, "secondary", True), _button("replace", T.REPLACE),
                       _button("copy", T.COPY), _button("remove", T.DELETE, style="ghost")],
                      align="left", size=12, height=28)
            b.gap(10)
            if len(times) >= 2 and (frame is not None or self.dirty):
                self._gap_tools(b, times, frame is not None)
            if self.selected:
                self._label(b, iface_(T.TRANSITION))
                choices = [(k, iface_(v)) for k, v in T.STYLE.items()]
                if b.segments_fit(choices):
                    b.segmented("ease", choices, entry["ease"], width=b.inner)
                else:
                    b.buttons([("ease", k, v, "primary" if k == entry["ease"] else "secondary", True)
                               for k, v in choices], align="left", size=12, height=28)
                b.gap(9)
                _adjust(b, "gap", T.GAP, entry["gap"], 1)
            b.disclosure("edit", iface_(T.EDIT), self.open_section == "edit")
            if self.open_section == "edit":
                b.gap(6)
                _adjust(b, "hold", T.HOLD, entry["hold"], 0)
                b.paragraph(iface_(T.DRAG), 12, kit.MUTED)
                b.gap(6)
                b.buttons([_button("earlier", T.EARLIER, self.selected > 0),
                           _button("later", T.LATER, self.selected + 1 < len(times)),
                           _button("start", T.START)], align="left", size=12, height=27)
            b.gap(7)
            if self.humanoid:
                b.disclosure("effects", iface_(T.EXTRAS), self.open_section == "effects")
                if self.open_section == "effects":
                    for key, label in T.EFFECTS.items():
                        b.checkbox("effect", key, iface_(label), key in self.effects)
                if self.effects:
                    b.paragraph(iface_(T.EXPLAIN), 12, kit.MUTED)
                b.gap(7)
        ops.draw_clips_and_overlay(self, b, times)
        if self.past or self.future:
            b.buttons([_button("undo", T.UNDO, bool(self.past), "ghost"),
                       _button("redo", T.REDO, bool(self.future), "ghost")], align="left", size=12, height=25)

    def _result(self, b, times):
        b.paragraph(iface_(T.DONE_WHY, action=self.record["receipt"]["action"], **self.fields()), 12.5, kit.MUTED)
        if "inserted" in self.record["receipt"]:
            b.paragraph(iface_(T.GAP_ADDED), 12.5, kit.MUTED)
        if self.playing is None and self._recall_frame(self.rig_object()) is not None:
            self._gap_tools(b, times, True)

    def _gap_tools(self, b, times, connected):
        from .job_motion_spec import between_gap
        scene = card_scene.scene_of(self)
        if not scene or (connected and self.effects):
            return
        first, last = self._gap(times)
        frame = scene.frame_current
        buttons = []
        b.gap(6)
        if connected and self.humanoid:
            b.paragraph(iface_(T.GAP_LABEL, first=first, last=last), 12.5)
            if between_gap((first, last), scene.render.fps / scene.render.fps_base) is None:
                b.paragraph(iface_(T.SPAN), 12, kit.MUTED)
            else:
                used = spec.gap_seed_key(first, last) in _action(self.rig_object())
                buttons.append(_button("refine", T.REROLL if used else T.REFINE))
        gap_idx = max(0, max(1, self.selected) - 1)
        buttons.append(("revise_gap", str(gap_idx), iface_(T.REVISE_GAP), "secondary", True))
        if first < frame < last and not scene.frame_subframe:
            label = T.KEY_HERE if connected else T.INSERT_HERE
            buttons.append(("insert", str(frame), iface_(label, frame=frame), "secondary", True))
        elif connected and last - first > 1:
            b.paragraph(iface_(T.KEY_HINT, first=first, last=last), 12, kit.MUTED)
        if buttons:
            b.gap(5)
            b.buttons(buttons, align="left", size=12, height=28)
            b.gap(6)

    def _gap(self, times):
        i = max(1, self.selected)
        return times[i - 1][1], times[i][0]

    def load_gap(self, first, last, scene):
        self._edit("load", None, self.rig_object(), scene)
        times = self._timing()
        for i in range(1, len(times)):
            if (times[i - 1][1], times[i][0]) == (first, last):
                self.selected = i
                return
        raise ValueError("the selected transition has changed")

    def _insert(self, frame, rig, scene, host):
        from . import motion_combo as poses
        from .motion_card_actions import _submit
        from .scene_queries import object_handle
        i = max(1, self.selected)
        times = self._timing()
        if (self.playing is not None or scene.frame_subframe or str(scene.frame_current) != frame or
                len(times) < 2 or not times[i - 1][1] < scene.frame_current < times[i][0]):
            self.error = iface_(T.SELECT_GAP)
            return
        items = self.entries[:]
        middle, after = spec.split([e[0] for e in items], self.start, i, scene.frame_current)
        snap = poses.capture(rig)
        if snap.layout != items[i][1].layout or snap.space != items[i][1].space:
            raise ValueError
        items[i:i + 1] = [(middle, snap, preview.project(snap.lines)), (after, *items[i][1:])]
        if self.dirty:
            self.past.append(self._state())
            del self.past[:-64]
            self.future.clear()
            self.entries, self.selected = items, i
            return
        if self.effects or self._recall_frame(rig) is None:
            self.error = iface_(T.STALE)
            return
        combo = dict(poses=[e[0] for e in items], start=self.start, effects=[])
        _submit(self, host, {"kind": "MOTION", "target": object_handle(rig), "combo": combo},
                snapshots=[e[1] for e in items], insertion=(self.saved_uid, rig.animation_data.action_slot_handle, i))
        if self.phase == "running":
            self.pending_insert = items, i

    def _state(self):
        return self.entries[:], self.effects[:], self.selected, self.start, self.dirty, self.saved_uid

    def _edit(self, action, value, rig, scene):
        from . import motion_combo as poses
        i, entries = self.selected, self.entries
        if action in ("capture", "replace"):
            snap = poses.capture(rig)
            if entries and (snap.layout != entries[0][1].layout or snap.space != entries[0][1].space):
                raise ValueError
            frame = scene.frame_current
            thumb = preview.project(snap.lines)
            if action == "replace":
                entries[i] = (dict(entries[i][0], frame=frame), snap, thumb)
            else:
                if not entries:
                    self.start = frame
                gap = frame - entries[-1][0]["frame"] if entries else 0
                if gap <= 0:
                    gap = max(1, round(.7 * scene.render.fps / scene.render.fps_base))
                entries.append((spec.pose(frame, gap), snap, thumb))
                self.selected = len(entries) - 1
        elif action == "load":
            source = _action(rig)
            combo = spec.saved(source)
            if not combo:
                raise ValueError
            sources = poses.read_action(rig, [e["frame"] for e in combo["poses"]])
            self.entries = [(p, s, preview.project(s.lines)) for p, s in zip(combo["poses"], sources)]
            self.selected, self.start, self.effects = len(self.entries) - 1, combo["start"], combo["effects"]
            self.saved_uid = source.session_uid
        elif action == "copy":
            entries.insert(i + 1, entries[i])
            self.selected += 1
        elif action == "remove":
            entries.pop(i)
            self.selected = max(0, min(i, len(entries) - 1))
        elif action in ("earlier", "later", "reorder"):
            src, dest = (map(int, value) if action == "reorder" else (i, i + (1 if action == "later" else -1)))
            if 0 <= src < len(entries) and 0 <= dest < len(entries):
                entries.insert(dest, entries.pop(src))
                self.selected = dest
        elif action in ("gap", "hold", "ease"):
            old, snap, thumb = entries[i]
            change = value if action == "ease" else old[action] + int(value)
            entries[i] = spec.pose(**dict(old, **{action: change})), snap, thumb
        elif action == "start":
            self.start = scene.frame_current
        elif action == "effect":
            if value in self.effects:
                self.effects.remove(value)
            else:
                self.effects.append(value)

    def _result_action(self, action, host, rig, scene):
        ops.result_action(self, action, host, rig, scene)

    def act(self, action, value, host):
        if action in ("close", "dismiss") and self.dirty and self.phase == "compose":
            self.closing = True
        elif action in ("discard", "close", "dismiss", "stop"):
            return super().act("close" if action == "discard" else action, value, host)
        elif action == "keep":
            self.closing = False
        elif action == "pose":
            self.selected = int(value)
        elif action in ("edit", "effects", "clips", "prompts"):
            self.open_section = None if self.open_section == action else action
        elif action == "toggle_ghost":
            self.show_ghost_overlay = not self.show_ghost_overlay
            self._refresh_ghost_overlay()
        elif action in ("undo", "redo"):
            source, target = (self.past, self.future) if action == "undo" else (self.future, self.past)
            if source:
                target.append(self._state())
                self.entries, self.effects, self.selected, self.start, self.dirty, self.saved_uid = source.pop()
        else:
            self.error = ""
            try:
                self._perform(action, value, host)
            except (ValueError, RuntimeError, ReferenceError, KeyError, IndexError) as err:
                self.error = str(err) if str(action).startswith("prompt_") else iface_(T.CHANGED)
        self._version += 1
        host.redraw()

    def _perform(self, action, value, host):
        from . import card_host, motion_combo as poses
        rig, scene = self.rig_object(), card_scene.scene(self, host)
        if not rig or not scene:
            self.error = iface_(T.NO_CHARACTER)
            return
        if action == "insert" and self.phase in {"compose", "done"} and rig.mode in {'OBJECT', 'POSE'}:
            return self._insert(value, rig, scene, host)
        if self.phase == "done" or action == "refine":
            return self._result_action(action, host, rig, scene)
        if rig.mode not in ('OBJECT', 'POSE'):
            self.error = iface_(T.WRONG_MODE)
            return
        if action == "generate":
            from .motion_card_actions import _submit
            from .scene_queries import object_handle
            combo = dict(poses=[e[0] for e in self.entries], start=self.start, effects=self.effects)
            _submit(self, host, {"kind": "MOTION", "target": object_handle(rig), "combo": combo},
                    snapshots=[e[1] for e in self.entries])
            return
        if ops.perform_timeline_action(self, action, value, rig, scene, host):
            return
        with bpy.context.temp_override(**card_host.context_of(host.origin())):
            if action == "mode":
                if bpy.context.mode != 'OBJECT':
                    self.error = iface_(T.WRONG_MODE)
                    return
                bpy.context.view_layer.objects.active = rig
                rig.select_set(True)
                bpy.ops.object.mode_set(mode='POSE')
            elif action == "recall":
                frame = self._recall_frame(rig)
                if frame is not None:
                    scene.frame_set(frame)
                    rig = self.rig_object()
                    if self._recall_frame(rig) != frame:
                        self.error = iface_(T.STALE)
                        return
                poses.recall(rig, self.entries[self.selected][1])
                bpy.context.view_layer.update()
                bpy.ops.ed.undo_push(message=iface_(T.RECALL))
            else:
                old = self._state()
                self._edit(action, value, rig, scene)
                self.past.append(old)
                del self.past[:-64]
                self.future.clear()
                self.dirty = action != "load"
                if self.show_ghost_overlay:
                    self._refresh_ghost_overlay()


class ANGELO_OT_motion_combo(Operator):
    bl_idname = "angelo.motion_combo"
    bl_label = "Pose Connector"
    bl_description = "Capture poses on the current rig and connect them with editable timing, holds and easing"

    def execute(self, context):
        from . import card_host
        if card_host.is_active("motion_combo"):
            return {'FINISHED'}
        try:
            scope = card_scene.resolve(context)
            rig = character(scope)
            scope.take([rig])
        except card_scene.Refused as why:
            self.report({'ERROR'}, str(why))
            return {'CANCELLED'}
        card_host.request(ComboCard(rig), scope=scope)
        card_host.pump(lambda: True)
        return {'FINISHED'}


from . import motion_prompt_ops as _prompt_ops
CLASSES = (ANGELO_OT_motion_combo, *ops.EXTRA_CLASSES, *_prompt_ops.CLASSES)


def register():
    from . import chat_destinations
    preview.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "motion_combo", n_("Pose Connector…"), n_("Connect your own poses with editable timing and holds"),
        glyph="motion", order=48, operator="angelo.motion_combo", owner="motion_combo_card", opens="card"))


def unregister():
    from . import chat_destinations
    preview.unregister()
    chat_destinations.unregister("motion_combo")
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
