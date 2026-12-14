# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Mixer & Gobos/IES corner card (``card_host``): live per-group exposure, tint, solo/mute, push & gobos.

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL).
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit
from .light_mixer_spec import TINT_PRESET_RGB
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "light_mixer"
WIDTH = 440
PAGE_SIZE = 3

TITLE = n_("Light Mixer & Gobos")
CHIP_GROUPS = n_("{count} Groups")
CHIP_NO_GROUPS = n_("No Light Groups")
CHIP_SOLO = n_("Solo: {group}")
CHIP_GOBO = n_("Gobo: {pattern}")
CHIP_CYCLES_ONLY = n_("Compositor Light Groups render in Cycles")
NO_GROUPS_HINT = n_("Click Setup Light Groups to split scene lights into interactive post-render mixer channels.")
SETUP_BTN = n_("Setup Light Groups")
PUSH_BTN = n_("Push to Scene Lights")
RESET_BTN = n_("Reset to Baseline")
SOLO_BTN = n_("Solo")
MUTE_BTN = n_("Mute")
EV_BADGE = n_("{ev} EV")
EV_STEP_M1 = n_("-1 EV")
EV_STEP_M025 = n_("-0.25 EV")
EV_STEP_P025 = n_("+0.25 EV")
EV_STEP_P1 = n_("+1 EV")
TINT_NEUTRAL = n_("Neutral")
TINT_WARM = n_("Warm")
TINT_COOL = n_("Cool")
TINT_CUSTOM = n_("Custom")
PAGE_PREV_BTN = n_("Prev")
PAGE_NEXT_BTN = n_("Next")
PAGE_STATUS = n_("Page {page} / {pages}")
GOBO_SECTION = n_("Gobo / IES Projector")
ACTIVE_LIGHT_LABEL = n_("Active Light: {name} ({pattern})")
NO_LIGHT_HINT = n_("Select a light in the 3D view to project a procedural Gobo or IES profile.")
GOBO_PATTERN_LABEL = n_("Projection Pattern")
GOBO_SCALE_LABEL = n_("Pattern Scale")
GOBO_SOFTNESS_LABEL = n_("Edge Softness")
GOBO_ROTATION_LABEL = n_("Rotation")
GOBO_CONTRAST_LABEL = n_("Contrast")
APPLY_GOBO_BTN = n_("Apply Gobo / IES")
CLEAR_GOBO_BTN = n_("Clear Gobo")
DONE = n_("Done")

GOBO_CHOICES = (
    ("WINDOW_BLINDS", n_("Window Blinds")),
    ("LEAF_CANOPY", n_("Leaf Canopy")),
    ("WINDOW_GRID", n_("Window Grid")),
    ("ARCH_WINDOW", n_("Arch Window")),
    ("STRIP_SOFTBOX", n_("Strip Softbox")),
    ("SPOT_FRESNEL", n_("Spot Fresnel")),
    ("CAUSTIC_RIPPLE", n_("Caustic Ripple")),
    ("WALL_WASH_IES", n_("Wall Wash IES")),
    ("NONE", n_("None")),
)
_GOBO_LABELS = dict(GOBO_CHOICES)

GOBO_SCALE_CHOICES = (
    ("4.0", n_("Fine")),
    ("2.0", n_("Medium")),
    ("0.8", n_("Wide")),
)

GOBO_SOFTNESS_CHOICES = (
    ("0.1", n_("Crisp")),
    ("0.25", n_("Balanced")),
    ("0.5", n_("Soft")),
)

GOBO_ROTATION_CHOICES = (
    ("0.0", "0°"),
    ("45.0", "45°"),
    ("90.0", "90°"),
)

GOBO_CONTRAST_CHOICES = (
    ("0.35", n_("Low")),
    ("0.75", n_("Medium")),
    ("0.95", n_("High")),
)

TINT_LABELS = {
    "NEUTRAL": TINT_NEUTRAL,
    "WARM": TINT_WARM,
    "COOL": TINT_COOL,
    "CUSTOM": TINT_CUSTOM,
}


def gobo_pattern_label(pattern):
    """Return the translated user-facing label for a Gobo/IES pattern enum token."""
    key = str(pattern or "NONE").upper()
    msg = _GOBO_LABELS.get(key)
    return iface_(msg) if msg is not None else str(pattern or "")

INFO_KIND, WARN_KIND, ERROR_KIND, SUCCESS_KIND = "info", "warn", "error", "success"  # i18n: ui_kit_status notice kinds
CHIP_DONE, CHIP_PREVIEW, CHIP_WARN = "done", "preview", "needs_you"  # i18n: ui_kit_status chip kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class MixerChannelItem:
    group: str
    ev: float = 0.0
    muted: bool = False
    solo: bool = False
    tint_preset: str = "NEUTRAL"
    tint_rgba: tuple = TINT_PRESET_RGB["NEUTRAL"]


@dataclass(frozen=True)
class Snapshot:
    channels: tuple = ()
    active_light: str = ""
    active_gobo: str = "NONE"
    render_engine: str = "CYCLES"
    keep_clear: tuple = keep.NOTHING


class LightMixerCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "setup_groups", "ev_down", "ev_up", "ev_step", "cycle_tint", "set_tint", "toggle_solo",
        "toggle_mute", "push_scene", "reset_mixer", "apply_gobo", "clear_gobo",
    })

    def __init__(self, source):
        self.source = source
        self.gobo_pattern = "WINDOW_BLINDS"
        self.gobo_scale = "2.0"
        self.gobo_softness = "0.25"
        self.gobo_rotation = "0.0"
        self.gobo_contrast = "0.75"
        self.gobo_open = False
        self.page = 0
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
        state = self.source.snapshot()
        self.screen = state.keep_clear
        return (
            state.channels, state.active_light, state.active_gobo, state.render_engine, state.keep_clear,
            self.gobo_pattern, self.gobo_scale, self.gobo_softness, self.gobo_rotation, self.gobo_contrast,
            self.gobo_open, self.page, self.open_choice, self.status, self.error, self.fold.folded,
            SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        self.region_h = region_h
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, state, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, state):
        parts = [iface_(TITLE)]
        if state.channels:
            parts.append(str(len(state.channels)))
        b.heading(join(parts, card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _choice(self, b, key, choices, current, *, enabled=True):
        b.choice(
            key,
            [(k, iface_(lbl)) for k, lbl in choices],
            current,
            "choice_open",
            open=lambda k=key: not self.fold.folded and self.open_choice == k,
            enabled=enabled,
            close_action="choice_close",
        )

    def _build_chips(self, b, state):
        chips = [
            (CHIP_DONE, iface_(CHIP_GROUPS, count=len(state.channels)))
            if state.channels else (CHIP_PREVIEW, iface_(CHIP_NO_GROUPS)),
        ]
        if state.render_engine and state.render_engine != "CYCLES":
            chips.append((CHIP_WARN, iface_(CHIP_CYCLES_ONLY)))
        solo_ch = next((ch for ch in state.channels if ch.solo), None)
        if solo_ch is not None:
            chips.append((CHIP_WARN, iface_(CHIP_SOLO, group=solo_ch.group)))
        if state.active_light and state.active_gobo and state.active_gobo != "NONE":
            chips.append((CHIP_DONE, iface_(CHIP_GOBO, pattern=gobo_pattern_label(state.active_gobo))))
        b.chips(chips)

    def _build_channel_strip(self, b, ch):
        row_top = b.y
        ev_badge = iface_(EV_BADGE, ev=f"{ch.ev:+.2f}")
        header_room = max(80.0 * b.s, b.inner - 150.0 * b.s)
        raw_title = f"{ch.group}  ·  {ev_badge}"
        elide_fn = getattr(b.view, "elide", None)
        title_txt = elide_fn(raw_title, header_room, 12.0 * b.s) if callable(elide_fn) else raw_title
        b.paragraph(title_txt, 12.0, kit.TEXT if not ch.muted else kit.MUTED, x=b.pad, width=header_room, leading=1.3)
        text_bottom = b.y
        b.y = row_top
        b.buttons([
            ("toggle_solo", ch.group, iface_(SOLO_BTN), "selected" if ch.solo else "secondary", True),
            ("toggle_mute", ch.group, iface_(MUTE_BTN), "destructive" if ch.muted else "secondary", True),
        ], align="right", size=11.5, height=24)
        b.y = max(text_bottom, b.y) + 3 * b.s
        b.buttons([
            ("ev_step", f"{ch.group}|-1.0", iface_(EV_STEP_M1), "secondary", True),
            ("ev_step", f"{ch.group}|-0.25", iface_(EV_STEP_M025), "secondary", True),
            ("ev_step", f"{ch.group}|+0.25", iface_(EV_STEP_P025), "secondary", True),
            ("ev_step", f"{ch.group}|+1.0", iface_(EV_STEP_P1), "secondary", True),
        ], align="left", size=11.5, height=24)
        b.gap(3)
        custom_swatch = (
            tuple(ch.tint_rgba) if (ch.tint_preset == "CUSTOM" and len(ch.tint_rgba) >= 4)
            else TINT_PRESET_RGB["CUSTOM"]
        )
        tint_segs = [
            (f"{ch.group}|NEUTRAL", iface_(TINT_NEUTRAL), TINT_PRESET_RGB["NEUTRAL"]),
            (f"{ch.group}|WARM", iface_(TINT_WARM), TINT_PRESET_RGB["WARM"]),
            (f"{ch.group}|COOL", iface_(TINT_COOL), TINT_PRESET_RGB["COOL"]),
            (f"{ch.group}|CUSTOM", iface_(TINT_CUSTOM), custom_swatch),
        ]
        b.segmented("set_tint", tint_segs, f"{ch.group}|{ch.tint_preset}", width=b.inner)
        b.gap(6)

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, state)

        top = b.y
        b.icon("light_mixer", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=room, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 5 * b.s

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)

        self._build_chips(b, state)
        b.gap(5)
        b.buttons([
            ("setup_groups", None, iface_(SETUP_BTN), "primary", True),
            ("push_scene", None, iface_(PUSH_BTN), "secondary", bool(state.channels)),
            ("reset_mixer", None, iface_(RESET_BTN), "secondary", bool(state.channels)),
        ], align="left", height=30)
        b.gap(6)
        b.rule()
        b.gap(6)

        if not state.channels:
            b.notice(INFO_KIND, iface_(NO_GROUPS_HINT))
        else:
            pages = max(1, (len(state.channels) + PAGE_SIZE - 1) // PAGE_SIZE)
            page = max(0, min(self.page, pages - 1))
            start = page * PAGE_SIZE
            for ch in state.channels[start:start + PAGE_SIZE]:
                self._build_channel_strip(b, ch)
            if pages > 1:
                b.buttons([
                    ("page_prev", None, iface_(PAGE_PREV_BTN), "secondary", page > 0),
                    ("page_next", None, iface_(PAGE_NEXT_BTN), "secondary", page + 1 < pages),
                ], align="left", height=26)
                b.paragraph(iface_(PAGE_STATUS, page=page + 1, pages=pages), 11.5, kit.MUTED, leading=1.2)

        b.gap(4)
        b.rule()
        b.gap(5)
        b.disclosure("toggle_gobo", iface_(GOBO_SECTION), self.gobo_open, size=12.5)
        if self.gobo_open:
            b.gap(4)
            if state.active_light:
                b.paragraph(
                    iface_(ACTIVE_LIGHT_LABEL, name=state.active_light, pattern=gobo_pattern_label(state.active_gobo)),
                    12.0, kit.TEXT, leading=1.25,
                )
            else:
                b.notice(INFO_KIND, iface_(NO_LIGHT_HINT))
            b.gap(3)
            b.paragraph(iface_(GOBO_PATTERN_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "gobo_pattern", GOBO_CHOICES, self.gobo_pattern)
            b.gap(4)
            b.paragraph(iface_(GOBO_SCALE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "gobo_scale", GOBO_SCALE_CHOICES, self.gobo_scale)
            b.gap(4)
            b.paragraph(iface_(GOBO_SOFTNESS_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "gobo_softness", GOBO_SOFTNESS_CHOICES, self.gobo_softness)
            b.gap(4)
            b.paragraph(iface_(GOBO_ROTATION_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "gobo_rotation", GOBO_ROTATION_CHOICES, self.gobo_rotation)
            b.gap(4)
            b.paragraph(iface_(GOBO_CONTRAST_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "gobo_contrast", GOBO_CONTRAST_CHOICES, self.gobo_contrast)
            b.gap(5)
            has_gobo = bool(state.active_light) and bool(state.active_gobo) and state.active_gobo != "NONE"
            b.buttons([
                ("apply_gobo", None, iface_(APPLY_GOBO_BTN), "primary", bool(state.active_light)),
                ("clear_gobo", None, iface_(CLEAR_GOBO_BTN), "secondary", has_gobo),
            ], align="left", height=30)

        b.gap(8)
        b.buttons([("done", None, iface_(DONE), "secondary", True)])
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "toggle_gobo":
            self.gobo_open, self.open_choice = not self.gobo_open, None
        elif action == "page_prev":
            self.page = max(0, self.page - 1)
        elif action == "page_next":
            self.page += 1
        elif action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
        elif action == "choice_close":
            if value is None or self.open_choice == value:
                self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "gobo_pattern":
            self.gobo_pattern, self.open_choice = value, None
        elif action == "gobo_scale":
            self.gobo_scale, self.open_choice = value, None
        elif action == "gobo_softness":
            self.gobo_softness, self.open_choice = value, None
        elif action == "gobo_rotation":
            self.gobo_rotation, self.open_choice = value, None
        elif action == "gobo_contrast":
            self.gobo_contrast, self.open_choice = value, None
        elif action in self.scene_actions:
            self.open_choice = None
            self.error = ""
            ok, kind, title, body = self.source.apply(
                action, value,
                {
                    "gobo_pattern": self.gobo_pattern,
                    "gobo_scale": float(self.gobo_scale),
                    "gobo_softness": float(self.gobo_softness),
                    "gobo_rotation": float(self.gobo_rotation),
                    "gobo_contrast": float(self.gobo_contrast),
                },
                host,
            )
            if ok:
                self.status = (kind, title, body) if title else None
                self.error = ""
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
