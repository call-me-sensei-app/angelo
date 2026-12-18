# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The In-between card (``card_host``): the motion from the character's pose at one frame to its pose at a later one,
made by MotionBricks on this computer's processor and put between them in its animation.

Contract: doc/angelo/ai_motion.rst, "In-between". Opened by ``angelo.ai_inbetween`` from the chat bar's + menu (Rig)
and F3. The Motion from Words card's phases (motion_card: checking, unavailable, setup with each licence, downloading,
running, done, failed) with its own words (motion_between_text) and pack; its compose step is the character and the
two frames: by default the keys around the playhead, each moved a frame at a time (One Frame Earlier / Later), with the span
said in seconds and Fill off while it is outside what one generation makes. Fill is the person's approval of exactly
that MOTION job with ``between``, through the agent's own admission.
"""

import bpy
from bpy.types import Operator

from . import card_kit as kit, motion_between_text as TB
from .job_motion_spec import BETWEEN_SECONDS, keys_around as around
from .motion_card import MotionCard, character, switch_card
from .ui_text import iface_

WARN, ERROR = "warn", "error"   # i18n: notice kinds (ui_kit_status), never shown


def key_frames(rig):
    """The whole frames the rig's action has keys on, sorted (any playing channel)."""
    from .motion_layers import playing_curves
    frames = set()
    for curve in (playing_curves(rig) if rig is not None else ()):
        frames.update(int(round(k.co[0])) for k in curve.keyframe_points)
    return sorted(frames)


class BetweenCard(MotionCard):
    kind = "ai_inbetween"
    pack = engine = "motionbricks"
    T = TB
    scene_actions = MotionCard.scene_actions | {"again", "edit_gap"}
    locked = None

    def __init__(self, rig, scene):
        super().__init__(rig, ("free", ""))
        fps = scene.render.fps / scene.render.fps_base
        self.fps = fps
        pair = around(key_frames(rig), scene.frame_current)
        self.has_action = bool(rig is not None and rig.animation_data and rig.animation_data.action)
        self.first, self.last = pair or (scene.frame_current, scene.frame_current + int(round(fps)))

    def select_gap(self, rig, first, last):
        """A transition chosen on the pose strip stays bounded by those poses, even after a fill adds keys."""
        from .job_motion_spec import MAX_SEED
        from .motion_combo_spec import gap_seed_key
        ad = rig.animation_data
        self.first, self.last = first, last
        self.locked = (ad.action.session_uid, ad.action_slot_handle, first, last)
        prior = ad.action.get(gap_seed_key(first, last))
        self.seed = (prior + 1) % (MAX_SEED + 1) if type(prior) is int and 0 <= prior <= MAX_SEED else 0

    def job_finished(self):
        if self.locked and self.phase == "done":
            self.locked = (self.record["receipt"].get("action_uid"), *self.locked[1:])

    def _done_buttons(self, b):
        if not self.locked:
            return super()._done_buttons(b)
        b.buttons([("close", None, iface_(TB.CLOSE), "ghost", True),
                   ("edit_gap", None, iface_(TB.EDIT_GAP), "secondary", True),
                   ("again", None, iface_(TB.REROLL), "primary", True)], size=12.5)

    def _same_gap(self):
        rig = self.rig_object()
        ad = rig and rig.animation_data
        return bool(ad and ad.action and
                    (ad.action.session_uid, ad.action_slot_handle, self.first, self.last) == self.locked)

    def _edit_gap(self, host):
        """Return to the original pose markers, never all the intermediate keys from the model."""
        from . import card_host, card_scene, motion_combo_card
        scene = card_scene.scene(self, host)
        if scene is None:
            return
        try:
            if not self._same_gap():
                raise ValueError
            with bpy.context.temp_override(**card_host.context_of(host.origin())):
                card = motion_combo_card.ComboCard(self.rig_object())
                card.load_gap(self.first, self.last, scene)
            switch_card(host, self.scene_scope, card)
        except (ValueError, RuntimeError, ReferenceError):
            self.phase, self.error = "compose", iface_(TB.STALE_GAP)

    def _fill(self, host):
        from . import motion_card_actions
        if self.locked and not self._same_gap():
            self.error = iface_(TB.STALE_GAP)
            return
        motion_card_actions.generate_between(self, host)

    def fields(self):
        return {"character": self.rig, "first": self.first, "last": self.last}

    def seconds(self):
        return (self.last - self.first) / self.fps

    def span_ok(self):
        low, high = BETWEEN_SECONDS
        return low - 1e-6 <= self.seconds() <= high + 1e-6

    def version(self):
        return super().version() + (self.first, self.last)

    def _frame_row(self, b, label, which, value):
        self._label(b, iface_(label))
        b.paragraph(str(value), 15, kit.TEXT)
        b.buttons([("frame", which + ":-1", iface_(TB.EARLIER), "secondary", True),
                   ("frame", which + ":1", iface_(TB.LATER), "secondary", True)], align="left", size=12.5, height=30)
        b.gap(8)

    def _draw_compose(self, b):
        self._heading(b, "motion", iface_(TB.TITLE), iface_(TB.SUBTITLE))
        rig = self.rig_object()
        if rig is None or not self.humanoid or not self.has_action:
            if rig is None:
                b.notice(WARN, iface_(TB.NO_CHARACTER))
            elif not self.humanoid:
                b.notice(WARN, iface_(TB.NOT_HUMANOID, name=rig.name))
            else:
                b.notice(WARN, iface_(TB.NO_ACTION, name=rig.name))
            b.gap(18)
            b.buttons([("close", None, iface_(TB.CLOSE), "primary", True)])
            return
        self._label(b, iface_(TB.CHARACTER))
        b.paragraph(rig.name, 13, kit.TEXT)
        b.gap(12)
        b.scroll_begin("compose")   # Scrolls at the person's scale when the window is short (break-it S13).
        if self.locked:
            b.paragraph(iface_(TB.LOCKED, first=self.first, last=self.last), 14, kit.TEXT)
        else:
            self._frame_row(b, TB.FROM, "first", self.first)
            self._frame_row(b, TB.TO, "last", self.last)
            b.buttons([("around", None, iface_(TB.AROUND), "ghost", True)], align="left", size=12.5, height=28)
        b.gap(6)
        seconds = "%.2f" % self.seconds()
        if self.span_ok():
            b.paragraph(iface_(TB.SPAN, seconds=seconds), 12.5, kit.MUTED)
        else:
            b.notice(WARN, iface_(TB.SPAN_BAD, seconds=seconds, low="%.2f" % BETWEEN_SECONDS[0],
                                  high="%.2f" % BETWEEN_SECONDS[1]))
        b.gap(8)
        b.paragraph(iface_(TB.TIP), 12, kit.MUTED)
        if self.error:
            b.gap(10)
            b.notice(ERROR, self.error)
        b.scroll_end()
        b.gap(12)
        self.remove_row(b)
        b.buttons([("close", None, iface_(TB.CANCEL), "secondary", True),
                   ("generate", None, iface_(TB.REROLL if self.seed else TB.GENERATE), "primary", self.span_ok())])

    def act(self, action, value, host):
        if self.locked and action in {"frame", "around"}:
            return
        if action == "edit_gap" and self.phase == "done" and self.locked:
            self._edit_gap(host)
        elif action == "frame":
            which, step = value.split(":")
            if which == "first":
                self.first = min(self.first + int(step), self.last - 1)
            else:
                self.last = max(self.last + int(step), self.first + 1)
            self.error = ""
        elif action == "around":
            rig = self.rig_object()
            from . import card_scene
            scene = card_scene.scene_of(self)   # The card's own scene's frame, whichever window shows it.
            pair = around(key_frames(rig), scene.frame_current) if rig and scene is not None else None
            if pair:
                self.first, self.last = pair
            self.error = ""
        elif action == "generate":
            if self.phase == "compose":
                self._fill(host)
        elif action == "again":
            if self.phase != "done":
                return
            from .job_motion_spec import MAX_SEED
            self.seed, self.phase, self.error = (self.seed + 1) % (MAX_SEED + 1), "compose", ""
            if self.locked:
                self._fill(host)
        else:
            super().act(action, value, host)
            return
        self._version += 1
        host.redraw()


class ANGELO_OT_ai_inbetween(Operator):
    bl_idname = "angelo.ai_inbetween"
    bl_label = "Fill an In-between"
    bl_description = ("Make the motion from the selected character's pose at one frame to its pose at a later one "
                      "and put it between them in its animation, made on this computer")

    def execute(self, context):
        from . import card_host, card_scene
        if card_host.is_active("ai_inbetween"):
            return {'FINISHED'}
        try:   # The rig, the playhead and the frame rate of one scene, the scene its motion is then made for.
            scope = card_scene.resolve(context)
            rig = character(scope)
            scope.take([rig])
        except card_scene.Refused as why:
            self.report({'ERROR'}, str(why))
            return {'CANCELLED'}
        card_host.request(BetweenCard(rig, scope.scene), scope=scope)
        card_host.pump(lambda: True)
        return {'FINISHED'}


def register():
    from . import chat_destinations
    from .ui_text import n_
    bpy.utils.register_class(ANGELO_OT_ai_inbetween)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        "ai_inbetween", n_("In-between…"), n_("Fill the motion between two poses of your character"),
        glyph="rig_inbetween", order=47, operator="angelo.ai_inbetween", owner="motion_between_card", opens="card"))


def unregister():
    from . import chat_destinations
    chat_destinations.unregister("ai_inbetween")
    bpy.utils.unregister_class(ANGELO_OT_ai_inbetween)
