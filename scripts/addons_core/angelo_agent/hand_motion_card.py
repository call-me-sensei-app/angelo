# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python corner card model for Angelo v3.3.0 Hand Motion Library (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, studio_card_controls as ctrl
from .hand_motion_bank import search_catalog
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "hand_motion"
WIDTH = 420
SESSION = {"collapsed": None, "anchor": None}

TITLE = n_("Hand Motions")
SUBTITLE = n_("64 bilateral 60 fps contact-aware hand animations layered onto any character rig.")
NO_ARM = n_("Select a character armature with rigged hands.")
GROUP_LABEL = n_("Category")
CLIP_LABEL = n_("Hand Motion")
SIDE_LABEL = n_("Hand Side")
SYNC_LABEL = n_("Two-Hand Sync")
MODE_LABEL = n_("Layer Mode")
SPEED_LABEL = n_("Speed")
LOOPS_LABEL = n_("Loops")
WRIST_TOGGLE = n_("Include Wrist Motion (COMBINE)")
CURL_TOGGLE = n_("Compensate Rest Curl")
APPLY_BTN = n_("Apply Hand Motion")
FLATTEN_BTN = n_("Flatten to Single Action")
DONE = n_("Done")

GROUPS = (
    ("ALL", n_("All (64)")),
    ("Presence", n_("Presence")),
    ("Signals", n_("Signals")),
    ("Dexterity", n_("Dexterity")),
    ("Touch", n_("Touch")),
    ("Grips", n_("Grips")),
    ("Manipulation", n_("Manipulation")),
    ("Climbing", n_("Climbing")),
    ("Exchange", n_("Exchange")),
)
SIDES = (("BOTH", n_("Both")), ("LEFT", n_("Left")), ("RIGHT", n_("Right")))
SYNCS = (("PARTNER", n_("Partner Pair")), ("SAME_TAKE", n_("Same Clip")))
MODES = (("NLA_LAYER", n_("NLA Layer")), ("FLATTEN_ACTION", n_("Flatten Action")))
SLIDERS = {
    "speed": ("speed", 0.25, 3.0, 0.05),
    "loops": ("loops", 0.5, 8.0, 0.5),
}
INFO_KIND, WARN_KIND, ERROR_KIND, SUCCESS_KIND = "info", "needs_you", "error", "done"  # i18n: status kinds


def _place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    armature: str = ""
    frame_current: int = 1
    keep_clear: tuple = keep.NOTHING


class HandMotionCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({"apply", "flatten"})

    def __init__(self, source):
        self.source = source
        self.group = "ALL"
        self.clip_id = "Rest"
        self.side = "BOTH"
        self.sync_mode = "PARTNER"
        self.apply_mode = "NLA_LAYER"
        self.speed = 1.0
        self.loops = 1.0
        self.include_wrist = False
        self.compensate_rest_curl = True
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

    def _clip_choices(self):
        res = search_catalog(group=self.group, limit=64)
        choices = tuple((t["id"], f"{t['id']} — {t['label']}") for t in res["takes"])
        if choices and not any(k == self.clip_id for k, _ in choices):
            self.clip_id = choices[0][0]
        return choices or (("Rest", iface_("Rest — Easy breathing")),)

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        return (
            snap.armature, snap.frame_current, snap.keep_clear,
            self.group, self.clip_id, self.side, self.sync_mode, self.apply_mode,
            self.speed, self.loops, self.include_wrist, self.compensate_rest_curl,
            self.open_choice, self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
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
            anchored=(lambda b: _place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, snap):
        b.heading(join([iface_(TITLE), snap.armature or iface_(NO_ARM)], card_fold.SEPARATOR),
                  15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, snap)
        top = b.y
        b.icon("hand_grab", b.pad, b.y, 34)
        tx = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=tx, width=b.width - tx - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        has_arm = bool(snap.armature)
        b.paragraph(iface_(SUBTITLE) if has_arm else iface_(NO_ARM), 12.0, kit.MUTED, x=b.pad, width=b.inner)
        b.gap(6)

        clips = self._clip_choices()
        ctrl.choice_row(b, self, "group", iface_(GROUP_LABEL), GROUPS)
        ctrl.choice_row(b, self, "clip_id", iface_(CLIP_LABEL), clips)
        ctrl.choice_row(b, self, "side", iface_(SIDE_LABEL), SIDES)
        if self.side == "BOTH":
            ctrl.choice_row(b, self, "sync_mode", iface_(SYNC_LABEL), SYNCS)
        ctrl.choice_row(b, self, "apply_mode", iface_(MODE_LABEL), MODES)
        ctrl.slider_row(b, self, "speed", iface_(SPEED_LABEL), SLIDERS["speed"], fmt="{:.2f}x")
        ctrl.slider_row(b, self, "loops", iface_(LOOPS_LABEL), SLIDERS["loops"], fmt="{:.1f}")
        ctrl.toggle_row(b, "toggle_wrist", iface_(WRIST_TOGGLE), self.include_wrist)
        ctrl.toggle_row(b, "toggle_curl", iface_(CURL_TOGGLE), self.compensate_rest_curl)
        b.gap(8)
        b.button_row([
            ("apply", None, iface_(APPLY_BTN), "primary", has_arm),
            ("flatten", None, iface_(FLATTEN_BTN), "secondary", has_arm),
        ])
        if self.status:
            b.gap(6)
            b.status(self.status[0], self.status[1], self.status[2])
        b.gap(6)
        b.button_row([("done", None, iface_(DONE), "secondary", True)])
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def act(self, action, host=None):
        if action == "done":
            return True
        if action == "collapse":
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
            self._version += 1
            return False
        if action == "expand":
            self.fold.folded = False
            SESSION["collapsed"] = False
            self._version += 1
            return False
        if action == "toggle_wrist":
            self.include_wrist = not self.include_wrist
            self._version += 1
            return False
        if action == "toggle_curl":
            self.compensate_rest_curl = not self.compensate_rest_curl
            self._version += 1
            return False
        if ctrl.handle_choice(self, action, {"group": GROUPS, "clip_id": self._clip_choices(), "side": SIDES, "sync_mode": SYNCS, "apply_mode": MODES}):
            self._version += 1
            return False
        if ctrl.handle_slider(self, action, SLIDERS):
            self._version += 1
            return False
        if action in ("apply", "flatten"):
            ok, kind, msg = self.source.apply(
                action,
                {
                    "clip_id": self.clip_id,
                    "side": self.side,
                    "sync_mode": self.sync_mode,
                    "apply_mode": "FLATTEN_ACTION" if action == "flatten" else self.apply_mode,
                    "speed": self.speed,
                    "loops": self.loops,
                    "include_wrist": self.include_wrist,
                    "compensate_rest_curl": self.compensate_rest_curl,
                },
                host=host,
            )
            self.status = (kind, iface_(TITLE), msg)
            self.error = "" if ok else msg
            self._version += 1
            return False
        return False
