# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2.5D Layered Puppet & 2D-Look 3D Camera Cheat tab sections for ``AnimeCard`` (NO_NUMPY_OK, no bpy)."""

from ... import card_kit as kit
from ...ui_text import iface_, n_, plural_

TAB_SHADING = n_("Shading & Hair")
TAB_PUPPET = n_("2.5D Puppet")
TAB_CHEAT = n_("2D-Look 3D")
TAB_PAINTERLY = n_("Painterly")
TAB_CHOICES = (
    ("SHADING", TAB_SHADING),
    ("PUPPET_25D", TAB_PUPPET),
    ("VIEW_CHEAT", TAB_CHEAT),
    ("PAINTERLY", TAB_PAINTERLY),
)

PUPPET_SECTION = n_("2.5D Layered Puppet")
PUPPET_READY_CHIP = n_("Ready to build")
PUPPET_ACTIVE_CHIP = n_("{name} · {layers}")
NO_CAMERA_CHIP = n_("Auto-creates camera")
PUPPET_PRESET_LABEL = n_("Starter Preset")
PUPPET_SHADING_LABEL = n_("Card Shading")
PUPPET_COUPLING_LABEL = n_("Camera Coupling")
PUPPET_SOURCE_LABEL = n_("Image or .PSD File (Optional)")
PUPPET_SOURCE_PH = n_("Empty for preset, or .png / .psd path")
BROWSE_BTN = n_("Browse…")
DECOMPOSE_BTN = n_("Decompose .PSD")
BUILD_PUPPET_BTN = n_("Build Puppet")
ATTACH_BODY_BTN = n_("Attach to Body")
BAKE_SWAY_BTN = n_("Bake Sway")
EXPORT_PSD_BTN = n_("Export .PSD")
REMOVE_BTN = n_("Remove")
CONFIRM_REMOVE_BTN = n_("Confirm?")

CHEAT_SECTION = n_("360° Camera-Driven 2D-Look")
CHEAT_HINT = n_("Smoothly preserves anime nose, cheek, and jaw silhouettes from every camera angle.")
CHEAT_ACTIVE_CHIP = n_("{name} · {pct}%")
CHEAT_TARGET_CHIP = n_("Target: {name}")
CHEAT_NO_MESH_CHIP = n_("Select a 3D head mesh")
CHEAT_STYLE_LABEL = n_("2D-Look Style")
CHEAT_STRENGTH_LABEL = n_("Intensity")
CHEAT_FLATTEN_LABEL = n_("Depth Flatten")
APPLY_CHEAT_BTN = n_("Apply 2D-Look")
BAKE_ORBIT_BTN = n_("Bake 360°")
EXPORT_ENGINE_BTN = n_("Export Scripts")
RESET_CHEAT_BTN = n_("Reset")

CHIP_DONE, CHIP_IDLE, CHIP_WARN = "done", "idle", "needs_you"  # i18n: ui_kit_status chip kinds

PUPPET_PRESET_CHOICES = (
    ("ANIME_PORTRAIT", n_("Anime Portrait")),
    ("CHIBI_PUPPET", n_("Chibi Puppet")),
    ("HYBRID_HEAD_ONLY", n_("Hybrid Head Only")),
)
PUPPET_SHADING_CHOICES = (
    ("CEL_LIT", n_("Cel-Lit (3D Light + Flat Pop)")),
    ("UNLIT_2D", n_("Unlit 2D Illustration")),
    ("PRINCIPLED_3D", n_("Full 3D PBR Lit")),
)
PUPPET_COUPLING_CHOICES = (
    ("HEAD_TURN_DRIVER", n_("Camera Turn FFD")),
    ("YAW_BILLBOARD_FFD", n_("Yaw Billboard + FFD")),
    ("NONE", n_("Manual Rig Only")),
)
CHEAT_STYLE_CHOICES = (
    ("ANIME_2D", n_("Anime 2D (Balanced)")),
    ("SUBTLE_3Q", n_("Subtle 3/4 Refinement")),
    ("EXPRESSIVE_CEL", n_("Expressive Cel Pop")),
)
CHEAT_STRENGTH_CHOICES = (
    ("0.5", "50%"),
    ("0.75", "75%"),
    ("1.0", "100%"),
    ("1.4", "140%"),
)
CHEAT_FLATTEN_CHOICES = (
    ("0.0", "0%"),
    ("0.12", "12%"),
    ("0.25", "25%"),
    ("0.4", "40%"),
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


def build_puppet_25d_tab(card, b, state):
    """Build the 2.5D Layered Puppet & Hybrid Head tab inside ``AnimeCard``."""
    _section(b, PUPPET_SECTION)
    chips = []
    if state.puppet_name:
        layers_txt = plural_(state.puppet_layers, "{count} layer", "{count} layers")
        chips.append((CHIP_DONE, iface_(PUPPET_ACTIVE_CHIP, name=state.puppet_name, layers=layers_txt)))
    else:
        chips.append((CHIP_IDLE, iface_(PUPPET_READY_CHIP)))
    if not state.has_camera:
        chips.append((CHIP_WARN, iface_(NO_CAMERA_CHIP)))
    b.chips(chips)
    b.gap(8)

    _label(b, PUPPET_PRESET_LABEL)
    _choice(card, b, "puppet_preset", PUPPET_PRESET_CHOICES, card.puppet_preset)
    b.gap(6)
    _label(b, PUPPET_SHADING_LABEL)
    _choice(card, b, "puppet_shading", PUPPET_SHADING_CHOICES, card.puppet_shading)
    b.gap(6)
    _label(b, PUPPET_COUPLING_LABEL)
    _choice(card, b, "puppet_coupling", PUPPET_COUPLING_CHOICES, card.puppet_coupling)
    b.gap(6)

    b.text_field(
        "field",
        "puppet_source",
        card.puppet_source_field,
        placeholder=iface_(PUPPET_SOURCE_PH),
        label=iface_(PUPPET_SOURCE_LABEL),
    )
    b.gap(6)
    src_text = card.puppet_source_field.text.strip()
    can_decompose = bool(src_text) and not src_text.lower().endswith(".psd")
    b.buttons([
        ("puppet_browse", None, iface_(BROWSE_BTN), "secondary", True),
        ("puppet_decompose", None, iface_(DECOMPOSE_BTN), "secondary", can_decompose),
    ], align="left", height=26)
    b.gap(8)

    can_attach = state.has_meshes or state.has_armature
    has_puppet = bool(state.puppet_name)
    can_export = has_puppet or bool(src_text)
    rm_armed = card.confirm_remove == "puppet_remove"
    b.buttons([
        ("puppet_build", None, iface_(BUILD_PUPPET_BTN), "primary", True),
        ("puppet_attach_body", None, iface_(ATTACH_BODY_BTN), "secondary", can_attach),
    ], align="left", height=30)
    b.gap(6)
    b.buttons([
        ("puppet_bake_sway", None, iface_(BAKE_SWAY_BTN), "secondary", has_puppet),
        ("puppet_export_psd", None, iface_(EXPORT_PSD_BTN), "secondary", can_export),
        ("puppet_remove", None, iface_(CONFIRM_REMOVE_BTN if rm_armed else REMOVE_BTN),
         "destructive" if rm_armed else "secondary", has_puppet),
    ], align="left", height=28)


def build_view_cheat_tab(card, b, state):
    """Build the full-360° Camera-Driven 2D-Look Cheats tab inside ``AnimeCard``."""
    _section(b, CHEAT_SECTION)
    b.paragraph(iface_(CHEAT_HINT), 11.5, kit.MUTED, x=b.pad, leading=1.3)
    b.gap(6)

    chips = []
    if state.cheat_name:
        pct = int(round(float(state.cheat_strength) * 100.0))
        chips.append((CHIP_DONE, iface_(CHEAT_ACTIVE_CHIP, name=state.cheat_name, pct=pct)))
    elif state.has_meshes:
        chips.append((CHIP_IDLE, iface_(CHEAT_TARGET_CHIP, name=state.names[0])))
    else:
        chips.append((CHIP_WARN, iface_(CHEAT_NO_MESH_CHIP)))
    if not state.has_camera:
        chips.append((CHIP_WARN, iface_(NO_CAMERA_CHIP)))
    b.chips(chips)
    b.gap(8)

    _label(b, CHEAT_STYLE_LABEL)
    _choice(card, b, "cheat_style", CHEAT_STYLE_CHOICES, card.cheat_style)
    b.gap(6)
    _label(b, CHEAT_STRENGTH_LABEL)
    b.segmented("cheat_strength", CHEAT_STRENGTH_CHOICES, card.cheat_strength, width=b.inner)
    b.gap(6)
    _label(b, CHEAT_FLATTEN_LABEL)
    b.segmented("cheat_flatten", CHEAT_FLATTEN_CHOICES, card.cheat_flatten, width=b.inner)
    b.gap(10)

    has_cheat = bool(state.cheat_name)
    can_target = state.has_meshes or has_cheat
    rm_armed = card.confirm_remove == "cheat_remove"
    b.buttons([
        ("cheat_apply", None, iface_(APPLY_CHEAT_BTN), "primary", state.has_meshes),
        ("cheat_bake_orbit", None, iface_(BAKE_ORBIT_BTN), "secondary", can_target),
    ], align="left", height=30)
    b.gap(6)
    b.buttons([
        ("cheat_export_scripts", None, iface_(EXPORT_ENGINE_BTN), "secondary", can_target),
        ("cheat_reset", None, iface_(RESET_CHEAT_BTN), "secondary", has_cheat),
        ("cheat_remove", None, iface_(CONFIRM_REMOVE_BTN if rm_armed else REMOVE_BTN),
         "destructive" if rm_armed else "secondary", has_cheat),
    ], align="left", height=28)
