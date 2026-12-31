# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Body Jiggle section layout builder for the Animator Pack corner card (pure Python, NO_NUMPY_OK)."""

from ... import card_kit as kit
from ...animator_pack_card_text import (  # noqa: F401
    JIGGLE_ADD_BTN,
    JIGGLE_ADJUST_BTN,
    JIGGLE_AMOUNT_CHOICES,
    JIGGLE_AMOUNT_LABEL,
    JIGGLE_ASYM_TOGGLE,
    JIGGLE_BOUNCE_BTN,
    JIGGLE_BREAST_BTN,
    JIGGLE_CHECK_NOTICE,
    JIGGLE_CHIP_CHECK,
    JIGGLE_CHIP_MODE,
    JIGGLE_CHIP_RANGE,
    JIGGLE_CHIP_STALE,
    JIGGLE_CLOTH_FABRIC_CHOICES,
    JIGGLE_CLOTH_FABRIC_LABEL,
    JIGGLE_EXP_GODOT_BTN,
    JIGGLE_EXP_UE_BTN,
    JIGGLE_EXP_VRC_BTN,
    JIGGLE_EXP_VRM_BTN,
    JIGGLE_EXPORT_LABEL,
    JIGGLE_FABRIC_ZONE_CHOICES,
    JIGGLE_FABRIC_ZONE_LABEL,
    JIGGLE_GLUTE_BTN,
    JIGGLE_LOOP_TOGGLE,
    JIGGLE_MODE_CHOICES,
    JIGGLE_MODE_LABEL,
    JIGGLE_MORE_SECTION,
    JIGGLE_NO_RIG_HINT,
    JIGGLE_PRESET_CHOICES,
    JIGGLE_PRESET_LABEL,
    JIGGLE_REGIONS_LABEL,
    JIGGLE_REMOVE_BTN,
    JIGGLE_SECTION,
    JIGGLE_STALE_NOTICE,
    JIGGLE_SUPPORT_CHOICES,
    JIGGLE_SUPPORT_LABEL,
    JIGGLE_SWITCH_BONE_HINT,
    JIGGLE_UPDATE_BTN,
    JIGGLE_ZERO_ENABLED_NOTICE,
)
from ...ui_text import iface_


def _active_range_span(card, state):
    rm = getattr(card, "frame_range", "ACTION_RANGE")
    if rm == "SCENE_RANGE":
        return getattr(state, "scene_range_text", "") or ""
    if rm == "AROUND_CURRENT":
        return getattr(state, "around_range_text", "") or ""
    return getattr(state, "action_range_text", "") or ""


def build_body_jiggle_section(card, b, state, *, embed=False):
    """Draw the consolidated Body Jiggle section inside the Animator Pack corner card."""
    if not embed:
        b.disclosure("toggle_jiggle", iface_(JIGGLE_SECTION), card.jiggle_open, size=12.5)
        if not card.jiggle_open:
            return
    if not state.has_rig:
        b.paragraph(iface_(JIGGLE_NO_RIG_HINT), 11.5, kit.MUTED, x=b.pad, leading=1.2)
        return

    # Status chips when configured + active bake range pill so artists always see what range will bake
    j_configured = bool(getattr(state, "jiggle_configured", False))
    j_mode = str(getattr(state, "jiggle_mode", "") or card.jiggle_mode)
    j_stale = bool(getattr(state, "jiggle_anim_changed", False))
    j_check = bool(getattr(state, "jiggle_needs_check", False))
    j_enabled_count = int(getattr(state, "jiggle_enabled_count", 0))
    span = _active_range_span(card, state)
    chips = []
    if j_configured:
        chips.append(("done", iface_(JIGGLE_CHIP_MODE, mode=j_mode)))
    if span:
        chips.append(("preview", iface_(JIGGLE_CHIP_RANGE, span=span)))
    if j_configured and j_stale:
        chips.append(("needs_you", iface_(JIGGLE_CHIP_STALE)))
    if j_configured and j_check:
        chips.append(("needs_you", iface_(JIGGLE_CHIP_CHECK)))
    if chips:
        b.chips(chips)   # The kit keeps a strip's 12 px below it (card_kit_rhythm).

    # Top simple controls: Breast / Butt toggles + Preset + Support + Amount (label tight above, group gap between)
    b.label(iface_(JIGGLE_REGIONS_LABEL))
    b.buttons([
        ("jiggle_toggle_breast", None, iface_(JIGGLE_BREAST_BTN), "selected" if card.jiggle_breast else "secondary", True),
        ("jiggle_toggle_glute", None, iface_(JIGGLE_GLUTE_BTN), "selected" if card.jiggle_glute else "secondary", True),
    ], align="left", height=24)
    b.label(iface_(JIGGLE_PRESET_LABEL))
    b.pills("jiggle_preset", [(code, iface_(lbl)) for code, lbl in JIGGLE_PRESET_CHOICES], card.jiggle_preset)
    b.label(iface_(JIGGLE_SUPPORT_LABEL))
    b.pills("jiggle_support", [(code, iface_(lbl)) for code, lbl in JIGGLE_SUPPORT_CHOICES], card.jiggle_support)
    b.label(iface_(JIGGLE_AMOUNT_LABEL))
    b.pills("jiggle_amount", [(code, iface_(lbl)) for code, lbl in JIGGLE_AMOUNT_CHOICES], card.jiggle_amount)

    b.gap(16)   # The action group stands clear of the last choice row.
    if not j_configured:
        b.buttons([
            ("jiggle_setup", None, iface_(JIGGLE_ADD_BTN), "primary", state.has_rig),
            ("jiggle_adjust_regions", None, iface_(JIGGLE_ADJUST_BTN), "secondary", state.has_rig),
        ], align="left", height=28)
    else:
        b.buttons([
            ("jiggle_update", None, iface_(JIGGLE_UPDATE_BTN), "primary", state.has_rig),
            ("jiggle_test_bounce", None, iface_(JIGGLE_BOUNCE_BTN), "secondary", state.has_rig),
        ], align="left", height=28)
        b.buttons([
            ("jiggle_adjust_regions", None, iface_(JIGGLE_ADJUST_BTN), "secondary", state.has_rig),
            ("jiggle_remove", None, iface_(JIGGLE_REMOVE_BTN), "secondary", state.has_rig),
        ], align="left", height=24)

    if j_configured and j_enabled_count == 0:
        b.notice("warn", iface_(JIGGLE_ZERO_ENABLED_NOTICE))
    elif j_configured and j_stale:
        b.notice("warn", iface_(JIGGLE_STALE_NOTICE))
    elif j_configured and j_check:
        b.notice("warn", iface_(JIGGLE_CHECK_NOTICE))

    # Folded Advanced Tuning & Engine Export drawer
    b.disclosure("toggle_jiggle_more", iface_(JIGGLE_MORE_SECTION), card.jiggle_more_open, size=11.5)
    if card.jiggle_more_open:
        b.label(iface_(JIGGLE_MODE_LABEL), 11.0)
        b.pills("jiggle_mode", [(code, iface_(lbl)) for code, lbl in JIGGLE_MODE_CHOICES], card.jiggle_mode)
        if card.jiggle_mode == "COUPLED_IPC":
            b.label(iface_(JIGGLE_CLOTH_FABRIC_LABEL), 11.0)
            b.pills(
                "jiggle_cloth_fabric",
                [(code, iface_(lbl)) for code, lbl in JIGGLE_CLOTH_FABRIC_CHOICES],
                getattr(card, "jiggle_cloth_fabric", "SILK_CHIFFON"),
            )
            b.label(iface_(JIGGLE_FABRIC_ZONE_LABEL), 11.0)
            b.pills(
                "jiggle_fabric_zone_mode",
                [(code, iface_(lbl)) for code, lbl in JIGGLE_FABRIC_ZONE_CHOICES],
                getattr(card, "jiggle_fabric_zone_mode", "UNIFORM"),
            )
        b.toggle("jiggle_toggle_loop", None, iface_(JIGGLE_LOOP_TOGGLE), card.jiggle_loop)
        b.toggle("jiggle_toggle_asym", None, iface_(JIGGLE_ASYM_TOGGLE), card.jiggle_asym)
        b.gap(12)   # A new group after the toggle rows, not their tail.
        b.label(iface_(JIGGLE_EXPORT_LABEL), 11.0)
        if j_configured and card.jiggle_mode == "BONE" and j_mode != "BONE":
            b.gap(2)
            b.paragraph(iface_(JIGGLE_SWITCH_BONE_HINT), 10.5, kit.MUTED, x=b.pad, leading=1.15)
        can_export = j_configured and j_mode == "BONE"
        b.buttons([
            ("jiggle_export", "VRM", iface_(JIGGLE_EXP_VRM_BTN), "secondary", can_export),
            ("jiggle_export", "VRCHAT", iface_(JIGGLE_EXP_VRC_BTN), "secondary", can_export),
            ("jiggle_export", "GODOT", iface_(JIGGLE_EXP_GODOT_BTN), "secondary", can_export),
            ("jiggle_export", "UNREAL", iface_(JIGGLE_EXP_UE_BTN), "secondary", can_export),
        ], align="left", height=24)
