# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Eye Motion, World-Target Gaze & Auto-Blink Studio corner card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
)
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "face_eye_motion"
WIDTH = 420

TITLE = n_("Live Eye Motion & Auto-Blink")
SUBTITLE = n_("World-target per-eye gaze with vergence, micro-saccades, and non-destructive auto-blinks.")
CHIP_NONE = n_("Select a head mesh or rig")
CHIP_SEL = n_("Target: {name}")
OP_LABEL = n_("Eye Motion Mode")
TGT_LABEL = n_("Gaze Target")
TGT_CAM = n_("Active Camera")
WRITE_LABEL = n_("Write Mode")
APPLY_BTN = n_("Apply Eye Motion")
CLEAR_BTN = n_("Clear Eye Motion")
DONE = n_("Done")

OP_CHOICES = (
    ("FULL_EYE_LIVE", n_("Full Live Gaze + Auto-Blink")),
    ("GAZE_TRACK", n_("World-Target Gaze Only")),
    ("AUTO_BLINK", n_("Auto-Blink Only")),
)
WRITE_CHOICES = (
    ("KEYFRAMES", n_("Portable Keyframes (FBX/glTF)")),
    ("CONSTRAINTS", n_("Live Bone Constraints")),
)
SLIDER_SPECS = {
    "blink_rate": ("blink_rate", 0.0, 40.0, 1.0),
    "saccade_deg": ("saccade_deg", 0.0, 5.0, 0.2),
    "max_yaw": ("max_yaw", 10.0, 45.0, 2.0),
    "eyelid_follow": ("eyelid_follow", 0.0, 1.0, 0.05),
}
CHIP_DONE, CHIP_WARN, ERROR_KIND = "done", "needs_you", "error"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    target_name: str = ""
    targets: tuple = ()
    keep_clear: tuple = keep.NOTHING


class FaceEyeMotionCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({"apply", "clear"})

    def __init__(self, source):
        self.source = source
        self.op = "FULL_EYE_LIVE"
        self.write_mode = "KEYFRAMES"
        self.gaze_target = ""
        self.blink_rate = 15.0
        self.saccade_deg = 1.4
        self.max_yaw = 32.0
        self.eyelid_follow = 0.70
        self.gaze_blink = True
        self.compose_blink = True
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        return (
            snap.target_name, snap.targets, snap.keep_clear,
            self.op, self.write_mode, self.gaze_target,
            self.blink_rate, self.saccade_deg, self.max_yaw, self.eyelid_follow,
            self.gaze_blink, self.compose_blink, self.open_choice,
            self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self.region_h = region_h
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, snap, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            b.heading(join([iface_(TITLE), snap.target_name or iface_(CHIP_NONE)], card_fold.SEPARATOR),
                      15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
            b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
            b.collapse_button("collapse", True)
            b.close_button("done")
            return b

        top = b.y
        b.icon("face_rig", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        has_tgt = bool(snap.target_name)
        b.chips([(CHIP_DONE if has_tgt else CHIP_WARN,
                  iface_(CHIP_SEL, name=snap.target_name) if has_tgt else iface_(CHIP_NONE))])
        b.gap(4)
        b.paragraph(iface_(SUBTITLE), 11.5, kit.MUTED, leading=1.2)
        b.gap(5)
        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)

        b.paragraph(iface_(OP_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("op", [(k, iface_(l)) for k, l in OP_CHOICES], self.op, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "op", close_action="choice_close")
        b.gap(3)
        tgt_opts = [("", iface_(TGT_CAM))] + [(n, n) for n in snap.targets]
        cur_t = self.gaze_target if self.gaze_target in snap.targets else ""
        b.paragraph(iface_(TGT_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("gaze_target", tgt_opts, cur_t, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "gaze_target", close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(WRITE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("write_mode", [(k, iface_(l)) for k, l in WRITE_CHOICES], self.write_mode, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "write_mode", close_action="choice_close")
        b.gap(3)
        b.slider("slider", "blink_rate", iface_("Blinks / Min"), self.blink_rate, 0.0, 40.0, unit="/m")
        b.gap(2)
        b.slider("slider", "saccade_deg", iface_("Micro-Saccade"), self.saccade_deg, 0.0, 5.0, unit=" deg")
        b.gap(2)
        b.slider("slider", "max_yaw", iface_("Max Gaze Yaw"), self.max_yaw, 10.0, 45.0, unit=" deg")
        b.gap(2)
        b.slider("slider", "eyelid_follow", iface_("Eyelid Follow"), self.eyelid_follow, 0.0, 1.0, unit="")
        b.gap(2)
        b.toggle("toggle_gaze_blink", None, iface_("Blink on Large Gaze Shifts"), self.gaze_blink)
        b.gap(2)
        b.toggle("toggle_compose", None, iface_("Preserve Existing Capture Blinks"), self.compose_blink)
        b.gap(6)
        b.buttons([
            ("apply", None, iface_(APPLY_BTN), "primary", has_tgt),
            ("clear", None, iface_(CLEAR_BTN), "secondary", has_tgt),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=28)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
        elif action == "choice_close":
            self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "op":
            self.op, self.open_choice = value, None
        elif action == "gaze_target":
            self.gaze_target, self.open_choice = str(value or ""), None
        elif action == "write_mode":
            self.write_mode, self.open_choice = value, None
        elif action == "toggle_gaze_blink":
            self.gaze_blink = not self.gaze_blink
        elif action == "toggle_compose":
            self.compose_blink = not self.compose_blink
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action in self.scene_actions:
            self.open_choice = None
            params = {
                "operation": "CLEAR_EYE_MOTION" if action == "clear" else self.op,
                "target_object": self.gaze_target or None,
                "use_active_camera": not bool(self.gaze_target),
                "write_mode": self.write_mode,
                "blink_rate_per_min": float(self.blink_rate),
                "saccade_amplitude_deg": float(self.saccade_deg),
                "max_yaw_deg": float(self.max_yaw),
                "eyelid_follow": float(self.eyelid_follow),
                "gaze_blink_coupling": bool(self.gaze_blink),
                "compose_existing_blink": bool(self.compose_blink),
            }
            ok, kind, title, body = self.source.apply(params, host)
            if ok:
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
