# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D Painterly Brushstroke tab section hosted inside ``AnimeCard`` (NO_NUMPY_OK, no bpy)."""

from __future__ import annotations

from ... import card_kit as kit
from ...ui_text import iface_, n_

TAB_PAINTERLY = n_("Painterly")

PAINTERLY_SECTION = n_("3D Painterly Brushstrokes")
PAINTERLY_HINT = n_("Relightable 3D brush ribbons, bristle gaps, lichen/moss, painterly water & paper canvas.")
PAINTERLY_ACTIVE_CHIP = n_("{strokes} strokes · {style}")
PAINTERLY_READY_CHIP = n_("Select a mesh to paint")
PAINTERLY_PAPER_ON_CHIP = n_("Paper ON")
PAINTERLY_WATER_CHIP = n_("Water: {count}")

STYLE_LABEL = n_("Medium & Brush Style")
LIGHTING_LABEL = n_("Lighting Model")
FLOW_LABEL = n_("Brush Flow")
TOD_LABEL = n_("Time of Day (Relight Same Strokes)")

PAINT_BTN = n_("Paint Selected")
WATER_BTN = n_("Paint Water")
RELIGHT_BTN = n_("Apply Relight")
ANIMATE_TOD_BTN = n_("Animate Sunset")
TOGGLE_PAPER_BTN = n_("Toggle Paper")
EXPORT_GLB_BTN = n_("Export GLB Cards")
REMOVE_BTN = n_("Remove")
CONFIRM_REMOVE_BTN = n_("Confirm?")

CHIP_DONE, CHIP_IDLE, CHIP_WARN = "done", "idle", "needs_you"  # i18n: ui_kit_status chip kinds

STYLE_CHOICES = (
    ("GOUACHE", n_("Gouache (Painterly)")),
    ("WATERCOLOR", n_("Watercolor")),
    ("OIL_IMPASTO", n_("Oil Impasto")),
    ("DRY_BRUSH", n_("Dry Brush")),
    ("INK_WASH", n_("Ink Wash")),
)
LIGHTING_CHOICES = (
    ("PAINTED", n_("Painted (Exact EEVEE/Cycles)")),
    ("SCENE_LIT", n_("Scene Lit (Multi-Light BSDF)")),
)
FLOW_CHOICES = (
    ("AUTO", n_("Auto (Curvature + Curves)")),
    ("CURVATURE", n_("Form Curvature")),
    ("GRAIN", n_("Global Grain")),
    ("DOWNHILL", n_("Downhill")),
)
TOD_CHOICES = (
    ("0.0", n_("Noon")),
    ("0.5", n_("Golden")),
    ("1.0", n_("Sunset")),
)


def _section(b, label):
    b.paragraph(iface_(label), 13.5, kit.TEXT, x=b.pad)
    b.gap(6)


def _label(b, label):
    b.paragraph(iface_(label), 12.5, kit.MUTED, x=b.pad + 2 * b.s)
    b.gap(4)


def _choice(card, b, key, choices, current):
    b.choice(
        key,
        [(k, iface_(lbl)) for k, lbl in choices],
        current,
        "choice_open",
        open=lambda k=key: not card.fold.folded and card.open_choice == k,
        close_action="choice_close",
    )


def build_painterly_tab(card, b, state):
    """Build the Painterly Brushstroke tab inside ``AnimeCard``."""
    _section(b, PAINTERLY_SECTION)
    b.paragraph(iface_(PAINTERLY_HINT), 11.5, kit.MUTED, x=b.pad)
    b.gap(6)

    chips = []
    if state.painterly_strokes > 0:
        chips.append((CHIP_DONE, iface_(PAINTERLY_ACTIVE_CHIP, strokes=f"{state.painterly_strokes:,}", style=state.painterly_style)))
    else:
        chips.append((CHIP_IDLE, iface_(PAINTERLY_READY_CHIP)))
    if state.painterly_paper:
        chips.append((CHIP_DONE, iface_(PAINTERLY_PAPER_ON_CHIP)))
    if state.painterly_waters > 0:
        chips.append((CHIP_DONE, iface_(PAINTERLY_WATER_CHIP, count=state.painterly_waters)))
    b.chips(chips)
    b.gap(8)

    _label(b, STYLE_LABEL)
    _choice(card, b, "painterly_style", STYLE_CHOICES, card.painterly_style)
    b.gap(6)

    _label(b, LIGHTING_LABEL)
    _choice(card, b, "painterly_lighting", LIGHTING_CHOICES, card.painterly_lighting)
    b.gap(6)

    _label(b, FLOW_LABEL)
    _choice(card, b, "painterly_flow", FLOW_CHOICES, card.painterly_flow)
    b.gap(8)

    b.button_row(
        (
            ("painterly_apply", iface_(PAINT_BTN), True, state.has_meshes),
            ("painterly_water", iface_(WATER_BTN), False, state.has_meshes),
        )
    )
    b.gap(8)

    _label(b, TOD_LABEL)
    b.segmented(
        "painterly_tod",
        [(k, iface_(lbl)) for k, lbl in TOD_CHOICES],
        card.painterly_tod,
    )
    b.gap(6)

    b.button_row(
        (
            ("painterly_relight", iface_(RELIGHT_BTN), False, True),
            ("painterly_animate_tod", iface_(ANIMATE_TOD_BTN), False, True),
        )
    )
    b.gap(6)

    rem_lbl = iface_(CONFIRM_REMOVE_BTN) if card.confirm_remove == "painterly" else iface_(REMOVE_BTN)
    b.button_row(
        (
            ("painterly_toggle_paper", iface_(TOGGLE_PAPER_BTN), False, True),
            ("painterly_export_glb", iface_(EXPORT_GLB_BTN), False, state.painterly_strokes > 0),
            ("painterly_remove", rem_lbl, False, state.painterly_strokes > 0 or state.painterly_paper or state.painterly_waters > 0),
        )
    )
