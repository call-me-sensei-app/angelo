# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Place Light's hint card (``card_host``): while the tool runs, the 3D view's corner says what it does and how to
steer it (doc/angelo/light_tools.rst, "The tool").

Director has no status bar, so the tool's keys would be invisible there; this non-modal card shows the mode, the
light's distance from the point and its power as they change, and the keys: the wheel (nearer or farther, the point
staying as bright), Ctrl+wheel (power), Shift+wheel (size), Alt (move without changing the power), Tab (the mode),
a click to keep it and Esc to put everything back. The modifier keys are named as Blender names them in the interface
language (its own catalogue: "Strg" and "Umschalt" in German, ``key_names``), so the hint matches Blender's menus
(2.2.0 UI/UX audit, LS-8). It takes no input: the tool owns the pointer and keys. Laid out without Blender, so its
layouts are host-tested.
"""

from . import card_kit as kit
from .ui_text import iface_, n_

WIDTH = 330
TITLE = n_("Place Light · {mode}")
POINT_AT = n_("Point at a surface: the light follows")
NO_SURFACE = n_("Point at a surface to place the light")
FACTS = n_("{distance} from the point · {power}")
WHEEL = n_("Wheel", "Angelo")   # The mouse wheel as a key in a shortcut: "Mausrad" in German.
KEYS = (n_("{wheel}: nearer or farther, the point stays as bright"), n_("{ctrl}+{wheel}: power, a third of a stop"),
        n_("{shift}+{wheel}: size and softness"), n_("{alt}+{wheel}: move, power unchanged"),
        n_("Tab: Highlight, Direct or Shadow"), n_("Click: keep it · Esc: put it back"))


def key_names():
    """Ctrl, Shift and Alt as Blender's keymaps show them (``wm_keymap.cc``: "Shift" in the WindowManager context),
    and the wheel."""
    return {"ctrl": iface_("Ctrl"), "shift": iface_("Shift", "WindowManager"), "alt": iface_("Alt"),
            "wheel": iface_(WHEEL, "Angelo")}


class PlaceCard(kit.BaseCard):
    kind, priority, cancel_action, default_action, outside_dismisses = "light_place", 40, None, None, False
    modal = False

    def __init__(self, mode_label, distance="", power=""):
        self.mode_label, self.distance, self.power = mode_label, distance, power

    def show(self, mode_label, distance, power):
        """The tool's live values (already formatted for display: units and the person's language)."""
        self.mode_label, self.distance, self.power = mode_label, distance, power

    def version(self):
        return (self.mode_label, self.distance, self.power)

    def layout(self, view, region_w, region_h, scale, ui):
        def plan(size):
            b = kit.Builder(view, size, min(WIDTH * size, region_w - 32 * size), ui, padding=18)
            b.icon("light_place", b.pad, b.y, 30)
            text_x = b.pad + 40 * b.s
            b.paragraph(iface_(TITLE, mode=self.mode_label), 15, kit.TEXT, x=text_x,
                        width=b.width - text_x - b.pad, leading=1.3)
            b.paragraph(iface_(FACTS, distance=self.distance, power=self.power) if self.distance
                        else iface_(NO_SURFACE), 12, kit.MUTED, x=text_x, width=b.width - text_x - b.pad)
            b.y = max(b.y, b.pad + 30 * b.s) + 8 * b.s
            b.paragraph(iface_(POINT_AT), 12.5, kit.TEXT)
            b.gap(4)
            names = key_names()
            b.bullets([iface_(key, **{k: v for k, v in names.items() if "{%s}" % k in key}) for key in KEYS], size=12)
            return b.place(16 * size, 16 * size + b.height(), False, (region_w, region_h))
        return kit.fit(plan, region_w, region_h, scale)

    def act(self, action, value, host):
        pass
