# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Painterly Foliage 4th tab section, state sync & live-tune controller for ``AnimeCard`` (NO_NUMPY_OK, no bpy)."""

from ... import card_kit as kit
from ...ui_text import iface_, n_
from . import presets

TAB_PAINTERLY = n_("Painterly Foliage")

SECTION_TITLE = n_("Painterly Anime Trees & Canopies")
HINT_TEXT = n_("Overlapping brush-cutout leaf cards with smooth canopy normal transfer for EEVEE, Cycles & game engines.")
SOURCE_LABEL = n_("Workflow")
PRESET_LABEL = n_("Tree / Canopy Preset")
BRUSH_LABEL = n_("Brush Silhouette")
PALETTE_LABEL = n_("Color Palette")
DENSITY_LABEL = n_("Card Density")
CARDS_LABEL = n_("Card Orientation")
NORMAL_BLEND_LABEL = n_("Normal Smoothing")
SHADOW_LABEL = n_("Shadow Source")
WIND_LABEL = n_("Wind Sway")

CREATE_BTN = n_("Create Painterly Tree")
DRESS_BTN = n_("Dress Selected Proxy")
RESTYLE_BTN = n_("Restyle Selected Tree")
REROLL_BTN = n_("Re-roll Seed")
BAKE_BTN = n_("Bake Game-Ready")
FIX_BOUNCES_BTN = n_("Fix Cycles Bounces")
REMOVE_BTN = n_("Remove")
CONFIRM_REMOVE_BTN = n_("Confirm?")

CHIP_READY = n_("Ready to build")
CHIP_ACTIVE = n_("{name} · {cards:,} cards")
CHIP_RESTYLED = n_("{name} (Restyled / Baked)")
CHIP_TARGET = n_("Target: {name}")
CHIP_NO_MESH = n_("Select a canopy or tree mesh")
CHIP_BOUNCES_WARN = n_("Cycles transparent bounces low ({cur} < {rec})")
CHIP_BILLBOARD_NO_CAM = n_("Billboard mode needs a scene Camera to face")

CHIP_DONE, CHIP_IDLE, CHIP_WARN = "done", "idle", "needs_you"  # i18n: ui_kit_status chip kinds

SOURCE_CHOICES = (
    ("NEW_TREE", n_("New Tree")),
    ("DRESS_PROXY", n_("Dress Proxy")),
    ("RESTYLE_MESH", n_("Restyle Tree")),
)

PRESET_CHOICES = (
    ("BROADLEAF", n_("Broadleaf Tree")),
    ("SAKURA", n_("Sakura Blossom")),
    ("PINE_TIERS", n_("Tiered Pine")),
    ("CYPRESS", n_("Columnar Cypress")),
    ("BUSH", n_("Stylized Bush")),
    ("CLOUD", n_("Anime Cloud")),
)

BRUSH_CHOICES = (
    ("GOUACHE_CLUSTER", n_("Gouache Cluster")),
    ("ANIME_CRISP", n_("Anime Crisp Leaves")),
    ("SAKURA_BLOSSOM", n_("Sakura Petals")),
    ("PINE_DAB", n_("Pine Brush Dabs")),
    ("CLOUD_PUFF", n_("Cloud Puffs")),
)

PALETTE_CHOICES = (
    ("SUMMER_MEADOW", n_("Summer Meadow")),
    ("SPRING_SAKURA", n_("Spring Sakura")),
    ("AUTUMN_MAPLE", n_("Autumn Maple")),
    ("ALPINE_PINE", n_("Alpine Pine")),
    ("GOLDEN_HOUR", n_("Golden Hour")),
    ("ANIME_CLOUD", n_("Anime Cloud")),
)

DENSITY_CHOICES = (("LIGHT", n_("Light")), ("MEDIUM", n_("Medium")), ("DENSE", n_("Dense")))
CARD_MODE_CHOICES = (("FANNED", n_("3D Fanned")), ("BILLBOARD", n_("Billboard")))
NORMAL_BLEND_CHOICES = (("SOFT", n_("Soft")), ("PAINTERLY", n_("Painterly")), ("FULL", n_("Full")))
SHADOW_CHOICES = (("PROXY", n_("Proxy")), ("CARDS", n_("Cards")), ("BOTH", n_("Both")))
WIND_CHOICES = (("OFF", n_("Off")), ("BREEZE", n_("Breeze")), ("GUST", n_("Gust")))

_VALID_SOURCES = {k for k, _ in SOURCE_CHOICES}
_VALID_PRESETS = {k for k, _ in PRESET_CHOICES}
_VALID_BRUSHES = {k for k, _ in BRUSH_CHOICES}
_VALID_PALETTES = {k for k, _ in PALETTE_CHOICES}
_VALID_DENSITIES = {k for k, _ in DENSITY_CHOICES}
_VALID_CARD_MODES = {k for k, _ in CARD_MODE_CHOICES}
_VALID_NBLENDS = {k for k, _ in NORMAL_BLEND_CHOICES}
_VALID_SHADOWS = {k for k, _ in SHADOW_CHOICES}
_VALID_WINDS = {k for k, _ in WIND_CHOICES}

LIVE_TUNE_ACTIONS = frozenset({
    "pf_brush", "pf_palette", "pf_density", "pf_card_mode", "pf_wind", "pf_normal_blend", "pf_shadow_source",
})
STATE_ACTIONS = frozenset({"pf_source", "pf_preset", "pf_reroll_seed"}) | LIVE_TUNE_ACTIONS


def init_state(card):
    """Attach Painterly Foliage tab state attributes onto ``AnimeCard``."""
    card.pf_source = "NEW_TREE"
    card.pf_preset = "BROADLEAF"
    card.pf_brush = "GOUACHE_CLUSTER"
    card.pf_palette = "SUMMER_MEADOW"
    card.pf_density = "MEDIUM"
    card.pf_card_mode = "FANNED"
    card.pf_normal_blend = "PAINTERLY"
    card.pf_shadow_source = "PROXY"
    card.pf_wind = "BREEZE"
    card.pf_seed = 7
    card._pf_synced_name = ""


def sync_from_snapshot(card, state):
    """Sync card controls to match the newly selected live canopy when selection changes."""
    if not state.pf_name:
        card._pf_synced_name = ""
        return
    if card._pf_synced_name == state.pf_name:
        return
    card._pf_synced_name = state.pf_name
    if state.pf_brush in _VALID_BRUSHES:
        card.pf_brush = state.pf_brush
    if state.pf_palette in _VALID_PALETTES:
        card.pf_palette = state.pf_palette
    if state.pf_density in _VALID_DENSITIES:
        card.pf_density = state.pf_density
    if state.pf_card_mode in _VALID_CARD_MODES:
        card.pf_card_mode = state.pf_card_mode
    if state.pf_normal_blend in _VALID_NBLENDS:
        card.pf_normal_blend = state.pf_normal_blend
    if state.pf_shadow_source in _VALID_SHADOWS:
        card.pf_shadow_source = state.pf_shadow_source
    if state.pf_wind in _VALID_WINDS:
        card.pf_wind = state.pf_wind
    card.pf_seed = int(getattr(state, "pf_seed", 7))


def options(card, state=None):
    return {
        "pf_source": card.pf_source,
        "pf_preset": card.pf_preset,
        "pf_brush": card.pf_brush,
        "pf_palette": card.pf_palette,
        "pf_density": card.pf_density,
        "pf_card_mode": card.pf_card_mode,
        "pf_normal_blend": card.pf_normal_blend,
        "pf_shadow_source": card.pf_shadow_source,
        "pf_wind": card.pf_wind,
        "pf_seed": int(card.pf_seed),
        "pf_rec_bounces": int(getattr(state, "pf_rec_bounces", 48)) if state is not None else 48,
    }


def version_key(card, state):
    return (
        state.pf_name, state.pf_can_bake, state.pf_cards, state.pf_bounces_low,
        state.pf_cur_bounces, state.pf_rec_bounces,
        card.pf_source, card.pf_preset, card.pf_brush, card.pf_palette,
        card.pf_density, card.pf_card_mode, card.pf_normal_blend,
        card.pf_shadow_source, card.pf_wind, card.pf_seed,
    )


def handle_action(card, action, value, host):
    """Handle Painterly Foliage state & live-tune actions; return True if handled."""
    if action not in STATE_ACTIONS:
        return False
    val = str(value) if value is not None else ""
    if action == "pf_source":
        if val in _VALID_SOURCES:
            card.pf_source = val
        return True
    if action == "pf_preset":
        if val in _VALID_PRESETS:
            card.pf_preset = val
            cfg = presets.resolve_tree_preset(val)
            if cfg.get("brush_style") in _VALID_BRUSHES:
                card.pf_brush = cfg["brush_style"]
            if cfg.get("palette") in _VALID_PALETTES:
                card.pf_palette = cfg["palette"]
        card.open_choice = None
        return True
    if action == "pf_reroll_seed":
        card.pf_seed = (int(card.pf_seed) + 1) % 1000000
        state = card.source.snapshot()
        if state.pf_can_bake:
            card._run_scene_action("pf_reroll_seed", options(card, state), host)
        return True

    # Look / layout controls: update state AND live-tune active canopy when one is selected!
    if action == "pf_brush":
        if val in _VALID_BRUSHES:
            card.pf_brush = val
        card.open_choice = None
    elif action == "pf_palette":
        if val in _VALID_PALETTES:
            card.pf_palette = val
        card.open_choice = None
    elif action == "pf_density" and val in _VALID_DENSITIES:
        card.pf_density = val
    elif action == "pf_card_mode" and val in _VALID_CARD_MODES:
        card.pf_card_mode = val
    elif action == "pf_normal_blend" and val in _VALID_NBLENDS:
        card.pf_normal_blend = val
    elif action == "pf_shadow_source" and val in _VALID_SHADOWS:
        card.pf_shadow_source = val
    elif action == "pf_wind" and val in _VALID_WINDS:
        card.pf_wind = val

    state = card.source.snapshot()
    if state.pf_can_bake:
        card._run_scene_action("pf_tune", options(card, state), host)
    return True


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


def build_painterly_foliage_tab(card, b, state):
    """Draw the Painterly Foliage tab inside ``AnimeCard``."""
    sync_from_snapshot(card, state)
    _section(b, SECTION_TITLE)
    b.paragraph(iface_(HINT_TEXT), 11.5, kit.MUTED, x=b.pad, width=b.inner)
    b.gap(8)

    chips = []
    if state.pf_name:
        if state.pf_can_bake:
            chips.append((CHIP_DONE, iface_(CHIP_ACTIVE, name=state.pf_name, cards=int(state.pf_cards))))
        else:
            chips.append((CHIP_DONE, iface_(CHIP_RESTYLED, name=state.pf_name)))
    elif card.pf_source == "NEW_TREE":
        chips.append((CHIP_IDLE, iface_(CHIP_READY)))
    elif state.active_name:
        chips.append((CHIP_IDLE, iface_(CHIP_TARGET, name=state.active_name)))
    else:
        chips.append((CHIP_WARN, iface_(CHIP_NO_MESH)))
    if card.pf_card_mode == "BILLBOARD" and not state.has_camera:
        chips.append((CHIP_WARN, iface_(CHIP_BILLBOARD_NO_CAM)))
    b.chips(chips)
    b.gap(8)

    if state.pf_bounces_low:
        b.notice("warn", iface_(CHIP_BOUNCES_WARN, cur=int(state.pf_cur_bounces), rec=int(state.pf_rec_bounces)))
        b.gap(6)
        b.buttons([("pf_fix_bounces", None, iface_(FIX_BOUNCES_BTN), "secondary", True)], align="left")
        b.gap(8)

    _label(b, SOURCE_LABEL)
    b.segmented("pf_source", [(k, iface_(lbl)) for k, lbl in SOURCE_CHOICES], card.pf_source, width=b.inner)
    b.gap(8)

    if card.pf_source == "NEW_TREE":
        _label(b, PRESET_LABEL)
        _choice(card, b, "pf_preset", PRESET_CHOICES, card.pf_preset)
        b.gap(8)

    _label(b, BRUSH_LABEL)
    _choice(card, b, "pf_brush", BRUSH_CHOICES, card.pf_brush)
    b.gap(8)

    _label(b, PALETTE_LABEL)
    _choice(card, b, "pf_palette", PALETTE_CHOICES, card.pf_palette)
    b.gap(8)

    _label(b, NORMAL_BLEND_LABEL)
    b.segmented("pf_normal_blend", [(k, iface_(lbl)) for k, lbl in NORMAL_BLEND_CHOICES], card.pf_normal_blend, width=b.inner)
    b.gap(8)

    show_card_controls = (card.pf_source != "RESTYLE_MESH") or state.pf_can_bake
    if show_card_controls:
        _label(b, DENSITY_LABEL)
        b.segmented("pf_density", [(k, iface_(lbl)) for k, lbl in DENSITY_CHOICES], card.pf_density, width=b.inner)
        b.gap(8)

        _label(b, CARDS_LABEL)
        b.segmented("pf_card_mode", [(k, iface_(lbl)) for k, lbl in CARD_MODE_CHOICES], card.pf_card_mode, width=b.inner)
        b.gap(8)

        _label(b, SHADOW_LABEL)
        b.segmented("pf_shadow_source", [(k, iface_(lbl)) for k, lbl in SHADOW_CHOICES], card.pf_shadow_source, width=b.inner)
        b.gap(8)

        _label(b, WIND_LABEL)
        b.segmented("pf_wind", [(k, iface_(lbl)) for k, lbl in WIND_CHOICES], card.pf_wind, width=b.inner)
        b.gap(10)

    if card.pf_source == "NEW_TREE":
        primary = ("pf_create_tree", None, iface_(CREATE_BTN), "primary", True)
    elif card.pf_source == "DRESS_PROXY":
        primary = ("pf_dress_proxy", None, iface_(DRESS_BTN), "primary", state.has_meshes)
    else:
        primary = ("pf_restyle_mesh", None, iface_(RESTYLE_BTN), "primary", state.has_meshes)

    can_manage = bool(state.pf_name)
    rm_armed = card.confirm_remove == "pf_remove"
    b.buttons([primary, ("pf_reroll_seed", None, iface_(REROLL_BTN), "secondary", True)], align="left", height=30)
    b.gap(6)
    b.buttons(
        [
            ("pf_bake_game_ready", None, iface_(BAKE_BTN), "secondary", bool(state.pf_can_bake)),
            ("pf_remove", None, iface_(CONFIRM_REMOVE_BTN if rm_armed else REMOVE_BTN),
             "destructive" if rm_armed else "secondary", can_manage),
        ],
        align="left",
        height=28,
    )
