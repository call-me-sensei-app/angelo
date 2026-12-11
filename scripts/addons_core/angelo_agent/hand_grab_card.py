# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Hand Grab / Finger-to-Prop card (``card_host``): non-modal corner card over the 3D view.

Auto-detects the selected character Armature and prop meshes, offers Hand Side (Left / Right /
Both), Mode (Wrap / Resolve / Release), Clearance presets (Flush / 1 mm / 2 mm / 4 mm), Thumb
opposition, and Multi-frame animation, and invokes ``bpy.ops.angelo.hand_grab_prop`` through
``source`` (``hand_grab_ui.Live``). Imports no Blender so layout and state stay host-tested.
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit
from .ui_text import iface_, is_rtl, join, list_join, language, n_

KIND = "hand_grab"
WIDTH = 400
SHOWN_PROPS = 3
SESSION = {"anchor": None}   # Dragged (x, top distance from view top) kept for this session.

TITLE = n_("Hand Grab")
NO_ARMATURE = n_("Select a character armature and one or more prop meshes in the 3D view.")
NO_PROP = n_("Select at least one prop mesh beside {armature} to wrap fingers around.")
READY_LINE = n_("{armature} grabbing {props}")
RELEASE_LINE = n_("Releasing hands on {armature}")
SIDE_LABEL = n_("Hand Side")
MODE_LABEL = n_("Mode")
CLEARANCE_LABEL = n_("Clearance")
THUMB_LABEL = n_("Thumb opposition")
THUMB_CAPTION = n_("Oppose the thumb across the prop; turn off for flat surface placement")
MULTI_FRAME_LABEL = n_("Multi-frame animation")
MULTI_FRAME_CAPTION = n_("Keyframe finger poses across scene frames {start}–{end}")
APPLY = n_("Apply Hand Grab")
DONE = n_("Done")

SIDES = (
    ("LEFT", n_("Left", "Angelo")),
    ("RIGHT", n_("Right", "Angelo")),
    ("BOTH", n_("Both", "Angelo")),
)
MODES = (
    ("WRAP", n_("Wrap", "Angelo")),
    ("RESOLVE", n_("Resolve", "Angelo")),
    ("RELEASE", n_("Release", "Angelo")),
)
CLEARANCES = (   # millimetres in the scene, converted for each hand by its finger radius (clearance_mm)
    ("flush", n_("Flush", "Angelo"), 0.0),
    ("1mm", n_("1 mm"), 1.0),
    ("2mm", n_("2 mm"), 2.0),
    ("4mm", n_("4 mm"), 4.0),
)
NO_SKIN = n_("No mesh in this view layer is deformed by {armature}.")
MANY_SKINS = n_("Several meshes are deformed by {armature}; Hand Grab needs exactly one.")
INFO_KIND, ERROR_KIND, SUCCESS_KIND = "info", "error", "success"   # i18n: ui_kit_status notice kinds, never shown


def clearance_mm(preset):
    return next((value for key, _label, value in CLEARANCES if key == preset), 1.0)


def prop_summary(names):
    shown = list(names[:SHOWN_PROPS]) + (["…"] if len(names) > SHOWN_PROPS else [])
    return list_join(shown)


def _place_at(builder, region_w, region_h, anchor):
    """Place dragged card at ``anchor`` (left edge, top distance from view top), clamped inside view."""
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    """Live armature, prop meshes and frame range shown by the Hand Grab card."""

    armature: str = ""
    props: tuple = ()
    frame_start: int = 1
    frame_end: int = 25
    keep_clear: tuple = keep.NOTHING   # card_keep_clear.view_screen: rects to keep clear, never a bpy Screen
    problem: str = ""   # translated: why Apply would certainly be refused (the skinned mesh cannot be found)

    @property
    def has_armature(self):
        return bool(self.armature)

    @property
    def has_props(self):
        return bool(self.props)


class HandGrabCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({"apply"})

    def __init__(self, source):
        self.source = source
        self.side = "BOTH"
        self.mode = "WRAP"
        self.clearance = "1mm"
        self.thumb_opposition = True
        self.multi_frame = False
        self.open_choice = None
        self.status = None   # (notice kind, title, body): the card kit's status contract (endpoint_sheet, the gallery)
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold()
        self.region_h = 0
        self.screen = keep.NOTHING

    def drag(self, x, top):
        """Dragged by its title bar: remember position relative to top-left for this session."""
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        """Return to automatic corner placement when moved to a different viewport area."""
        SESSION["anchor"] = None

    def ready(self, state):
        if not state.has_armature or state.problem:
            return False
        return True if self.mode == "RELEASE" else state.has_props

    def version(self):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        return (state.armature, state.props, state.frame_start, state.frame_end, state.keep_clear, state.problem,
                self.side, self.mode, self.clearance, self.thumb_opposition, self.multi_frame,
                self.open_choice, self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language())

    def layout(self, view, region_w, region_h, scale, ui):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        self.region_h = region_h
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, state, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: _place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, state):
        parts = [iface_(TITLE)]
        if state.armature:
            parts.append(state.armature)
        if state.props:
            parts.append(state.props[0])
        b.heading(join(parts, card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _subtitle(self, state):
        if not state.has_armature:
            return iface_(NO_ARMATURE)
        if state.problem:
            return state.problem
        if self.mode == "RELEASE":
            return iface_(RELEASE_LINE, armature=state.armature)
        if not state.has_props:
            return iface_(NO_PROP, armature=state.armature)
        return iface_(READY_LINE, armature=state.armature, props=prop_summary(state.props))

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=20)
        if folded:
            return self._folded(b, state)
        top = b.y
        b.icon("hand_grab", b.pad, b.y, 40)
        text_x = b.pad + 52 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 17, kit.TEXT, x=text_x, width=room, leading=1.3)
        b.header_bottom = max(b.y, top + 40 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.paragraph(self._subtitle(state), 12.5, kit.MUTED, x=text_x, width=room)
        b.y = max(b.y, top + 40 * b.s) + 10 * b.s
        if not state.has_armature:
            b.notice(INFO_KIND, iface_(NO_ARMATURE))
            b.gap(10)
        elif self.mode != "RELEASE" and not state.has_props:
            b.notice(INFO_KIND, iface_(NO_PROP, armature=state.armature))
            b.gap(10)
        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(10)
        elif self.status:
            kind, title, body = self.status   # Named parts: the translation scanner reads each one.
            b.notice(kind, title, body)
            b.gap(10)
        _label(b, SIDE_LABEL)
        b.choice("side", [(key, iface_(lbl)) for key, lbl in SIDES], self.side,
                 "choice_open", open=lambda: not self.fold.folded and self.open_choice == "side",
                 close_action="choice_close")
        b.gap(10)
        _label(b, MODE_LABEL)
        b.choice("mode", [(key, iface_(lbl)) for key, lbl in MODES], self.mode,
                 "choice_open", open=lambda: not self.fold.folded and self.open_choice == "mode",
                 close_action="choice_close")
        b.gap(10)
        _label(b, CLEARANCE_LABEL)
        b.choice("clearance", [(key, iface_(lbl)) for key, lbl, _r in CLEARANCES], self.clearance,
                 "choice_open", open=lambda: not self.fold.folded and self.mode != "RELEASE" and self.open_choice == "clearance",
                 enabled=self.mode != "RELEASE", close_action="choice_close")
        b.gap(10)
        b.toggle("thumb_opposition", None, iface_(THUMB_LABEL), self.thumb_opposition,
                 caption=iface_(THUMB_CAPTION), enabled=self.mode != "RELEASE")
        b.gap(6)
        b.toggle("multi_frame", None, iface_(MULTI_FRAME_LABEL), self.multi_frame,
                 caption=iface_(MULTI_FRAME_CAPTION, start=state.frame_start, end=state.frame_end))
        b.gap(14)
        b.buttons(
            [("done", None, iface_(DONE), "secondary", True),
             ("apply", None, iface_(APPLY), "primary", self.ready(state))],
        )
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            self._version += 1
            host.redraw()
            return
        if action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
            self._version += 1
            host.redraw()
            return
        if action == "choice_close":
            if value is None or self.open_choice == value:
                self.open_choice = None
            self._version += 1
            host.redraw()
            return
        if self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
            self._version += 1
            host.redraw()
            return
        if action in ("done", "close", "dismiss"):
            host.close("done")
            return
        if action == "side":
            self.side, self.open_choice = value, None
        elif action == "mode":
            self.mode, self.open_choice = value, None
        elif action == "clearance":
            self.clearance, self.open_choice = value, None
        elif action == "thumb_opposition":
            self.thumb_opposition = not self.thumb_opposition
        elif action == "multi_frame":
            self.multi_frame = not self.multi_frame
        elif action == "apply":
            self.open_choice = None
            self.error = ""
            options = {
                "side": self.side, "mode": self.mode,
                "clearance_mm": clearance_mm(self.clearance),
                "grip_style": "AUTO" if self.thumb_opposition else "SURFACE",
                "multi_frame": self.multi_frame,
            }
            ok, message = self.source.apply(options, host)
            if ok:
                self.status, self.error = ((SUCCESS_KIND, message, "") if message else None), ""   # No text: no notice.
            else:
                self.error, self.status = message, None
        self._version += 1
        host.redraw()


def _label(b, label):
    b.paragraph(iface_(label), 12.5, kit.MUTED, x=b.pad + 2 * b.s)
    b.gap(4)
