# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Collapsed-by-default Volumetric Groom, Beard, Prefab Scalp & Maya XGen disclosure for V27CharCard (NO_NUMPY_OK)."""

from ... import card_kit as kit
from ...ui_text import iface_, n_

SECTION_TITLE = n_("Volumetric Groom, Beard & XGen")
GROOM_MODE_LABEL = n_("Volumetric Target")
GROOM_PRESET_LABEL = n_("Volumetric Density")
STYLE_PRESET_LABEL = n_("Hair Style")
FACIAL_PRESET_LABEL = n_("Facial Hair Style")
PARTING_LABEL = n_("Parting Mode")
FACING_LABEL = n_("Front Facing Axis")
CARD_STYLE_LABEL = n_("Card Style")
ROOT_CAP_LABEL = n_("Matte Under-Scalp Root Cap")
UE5_CUBIC_LABEL = n_("UE5 5um Cubic Bezier Tessellation")
PREFAB_LABEL = n_("Prefab Scalp Profile")
XGEN_PROFILE_LABEL = n_("Maya XGen Export Profile")
SCALP_BTN = n_("Fit Prefab Scalp")
XGEN_BTN = n_("Export Maya XGen")

VOL_MODE_CHOICES = (("HEAD_HAIR", n_("Head Hair")), ("FACIAL_HAIR", n_("Beard / Facial")))
VOL_PRESET_CHOICES = (
    ("DRAFT", n_("Draft 8k")), ("STANDARD", n_("Std 20k")),
    ("HIGH", n_("High 42k")), ("ULTRA", n_("Ultra 64k")),
)
STYLE_CHOICES = (
    ("DEFAULT", n_("Default")), ("FINE_ASIAN", n_("Fine Asian")),
    ("WAVY_WESTERN", n_("Wavy Western")), ("COARSE_CURLY", n_("Coarse Curly")),
    ("ANIME_STYLIZED", n_("Anime Stylized")),
)
FACIAL_CHOICES = (
    ("SHORT_BEARD", n_("Short Beard")), ("FULL_BEARD", n_("Full Beard")),
    ("LONG_BEARD", n_("Long Beard")), ("STUBBLE", n_("Stubble")),
    ("SCRUFFY", n_("Scruffy")), ("GOATEE", n_("Goatee")),
    ("MUSTACHE", n_("Mustache")), ("BROW_LASH", n_("Brows / Lashes")),
)
PARTING_CHOICES = (
    ("AUTO", n_("Auto")), ("CENTER", n_("Center")), ("LEFT", n_("Left")),
    ("RIGHT", n_("Right")), ("WHORL", n_("Whorl")),
)
FACING_CHOICES = (("AUTO", n_("Auto")), ("-Y", "-Y"), ("+Y", "+Y"), ("+X", "+X"), ("-X", "-X"))
CARD_STYLE_CHOICES = (("ANIME_BLADES", n_("Anime Blades")), ("REALISTIC_LAYERS", n_("Realistic Atlas")))
PREFAB_CHOICES = (("AUTO", n_("Auto")), ("REALISTIC", n_("Realistic")), ("ANIME", n_("Anime")))
XGEN_CHOICES = (("GUIDES", n_("Classic Guides")), ("INTERACTIVE", n_("Interactive Cache")))
ANYHAIR_CARD_ACTIONS = frozenset({"fit_prefab_scalp", "export_groom_xgen"})


def init_anyhair_state(card):
    card.vol_open = False
    card.vol_configured = False
    card.vol_groom_mode = "HEAD_HAIR"
    card.vol_groom_preset = "STANDARD"
    card.vol_style_preset = "DEFAULT"
    card.vol_facial_preset = "SHORT_BEARD"
    card.vol_parting_mode = "AUTO"
    card.vol_facing_axis = "AUTO"
    card.vol_card_style = "ANIME_BLADES"
    card.vol_root_cap = False
    card.vol_ue5_cubic = True
    card.vol_prefab_preset = "AUTO"
    card.vol_xgen_profile = "GUIDES"


def anyhair_version_key(card):
    return (
        card.vol_open, card.vol_configured, card.vol_groom_mode, card.vol_groom_preset, card.vol_style_preset,
        card.vol_facial_preset, card.vol_parting_mode, card.vol_facing_axis, card.vol_card_style,
        card.vol_root_cap, card.vol_ue5_cubic, card.vol_prefab_preset, card.vol_xgen_profile,
    )


def handle_anyhair_ui_action(card, action, value):
    if action == "toggle_vol_sec":
        card.vol_open = not card.vol_open
        return True
    if action == "toggle_vol_root_cap":
        card.vol_root_cap = not card.vol_root_cap
        card.vol_configured = True
        return True
    if action == "toggle_vol_ue5_cubic":
        card.vol_ue5_cubic = not card.vol_ue5_cubic
        card.vol_configured = True
        return True
    mapping = {
        "vol_groom_mode": "vol_groom_mode", "vol_groom_preset": "vol_groom_preset",
        "vol_style_preset": "vol_style_preset", "vol_facial_preset": "vol_facial_preset",
        "vol_parting_mode": "vol_parting_mode", "vol_facing_axis": "vol_facing_axis",
        "vol_card_style": "vol_card_style", "vol_prefab_preset": "vol_prefab_preset",
        "vol_xgen_profile": "vol_xgen_profile",
    }
    if action in mapping and value:
        setattr(card, mapping[action], str(value))
        if action == "vol_groom_mode" and str(value) == "FACIAL_HAIR":
            card.hair_cards_mode = False
        card.vol_configured = True
        card.open_choice = None
        return True
    return False


def anyhair_params(card):
    return {
        "vol_open": bool(card.vol_open),
        "vol_configured": bool(card.vol_configured),
        "vol_groom_mode": card.vol_groom_mode,
        "vol_groom_preset": card.vol_groom_preset,
        "vol_style_preset": card.vol_style_preset,
        "vol_facial_preset": card.vol_facial_preset,
        "vol_parting_mode": card.vol_parting_mode,
        "vol_facing_axis": card.vol_facing_axis,
        "vol_card_style": card.vol_card_style,
        "vol_root_cap": bool(card.vol_root_cap),
        "vol_ue5_cubic": bool(card.vol_ue5_cubic),
        "vol_prefab_preset": card.vol_prefab_preset,
        "vol_xgen_profile": card.vol_xgen_profile,
    }


def build_anyhair_disclosure(card, b, has_mesh):
    b.disclosure("toggle_vol_sec", iface_(SECTION_TITLE), card.vol_open)
    if not card.vol_open:
        return
    b.gap(2)
    b.paragraph(iface_(GROOM_MODE_LABEL), 11.0, kit.MUTED, leading=1.2)
    b.gap(1)
    b.segmented("vol_groom_mode", [(k, iface_(l)) for k, l in VOL_MODE_CHOICES], card.vol_groom_mode, width=b.inner)
    b.gap(2)
    if card.vol_groom_mode == "FACIAL_HAIR":
        b.paragraph(iface_(FACIAL_PRESET_LABEL), 11.0, kit.MUTED, leading=1.2)
        b.gap(1)
        b.choice(
            "vol_facial_preset", [(k, iface_(l)) for k, l in FACIAL_CHOICES], card.vol_facial_preset, "choice_open",
            open=lambda: not card.fold.folded and card.tab == "CHAR" and card.open_choice == "vol_facial_preset",
            close_action="choice_close",
        )
    else:
        b.paragraph(iface_(GROOM_PRESET_LABEL), 11.0, kit.MUTED, leading=1.2)
        b.gap(1)
        b.segmented("vol_groom_preset", [(k, iface_(l)) for k, l in VOL_PRESET_CHOICES], card.vol_groom_preset, width=b.inner)
        b.gap(2)
        b.paragraph(iface_(STYLE_PRESET_LABEL), 11.0, kit.MUTED, leading=1.2)
        b.gap(1)
        b.choice(
            "vol_style_preset", [(k, iface_(l)) for k, l in STYLE_CHOICES], card.vol_style_preset, "choice_open",
            open=lambda: not card.fold.folded and card.tab == "CHAR" and card.open_choice == "vol_style_preset",
            close_action="choice_close",
        )
        b.gap(2)
        b.paragraph(iface_(PARTING_LABEL), 11.0, kit.MUTED, leading=1.2)
        b.gap(1)
        b.choice(
            "vol_parting_mode", [(k, iface_(l)) for k, l in PARTING_CHOICES], card.vol_parting_mode, "choice_open",
            open=lambda: not card.fold.folded and card.tab == "CHAR" and card.open_choice == "vol_parting_mode",
            close_action="choice_close",
        )
        b.gap(1)
        b.toggle("toggle_vol_root_cap", None, iface_(ROOT_CAP_LABEL), card.vol_root_cap)
    b.gap(2)
    b.paragraph(iface_(FACING_LABEL), 11.0, kit.MUTED, leading=1.2)
    b.gap(1)
    b.segmented("vol_facing_axis", [(k, iface_(l) if k == "AUTO" else l) for k, l in FACING_CHOICES], card.vol_facing_axis, width=b.inner)
    if getattr(card, "hair_cards_mode", False) and card.vol_groom_mode != "FACIAL_HAIR":
        b.gap(2)
        b.paragraph(iface_(CARD_STYLE_LABEL), 11.0, kit.MUTED, leading=1.2)
        b.gap(1)
        b.segmented("vol_card_style", [(k, iface_(l)) for k, l in CARD_STYLE_CHOICES], card.vol_card_style, width=b.inner)
    b.gap(2)
    b.paragraph(iface_(PREFAB_LABEL), 11.0, kit.MUTED, leading=1.2)
    b.gap(1)
    b.segmented("vol_prefab_preset", [(k, iface_(l)) for k, l in PREFAB_CHOICES], card.vol_prefab_preset, width=b.inner)
    b.gap(2)
    b.toggle("toggle_vol_ue5_cubic", None, iface_(UE5_CUBIC_LABEL), card.vol_ue5_cubic)
    b.gap(1)
    b.paragraph(iface_(XGEN_PROFILE_LABEL), 11.0, kit.MUTED, leading=1.2)
    b.gap(1)
    b.segmented("vol_xgen_profile", [(k, iface_(l)) for k, l in XGEN_CHOICES], card.vol_xgen_profile, width=b.inner)
    b.gap(3)
    b.buttons([
        ("fit_prefab_scalp", None, iface_(SCALP_BTN), "secondary", has_mesh),
        ("export_groom_xgen", None, iface_(XGEN_BTN), "secondary", True),
    ], align="left", height=26)
