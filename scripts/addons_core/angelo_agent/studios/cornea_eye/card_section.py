# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Character Studio card section helper for the ``eyes`` tab (NO_NUMPY_OK)."""

from __future__ import annotations

from ... import card_kit as kit
from ...ui_text import iface_, n_
from .spec import EYE_PRESET_SPECS

EYE_SECTION = n_("Cornea & Eyes (Refraction, Caustics & Eyeshine)")
EYE_PRESET_LABEL = n_("Eye Preset")
EYE_PUPIL_SHAPE_LABEL = n_("Pupil Shape")
EYE_PROFILE_LABEL = n_("Shader Profile")
EYE_PUPIL_LABEL = n_("Pupil Dilation")
EYE_IOR_LABEL = n_("Cornea IOR")
EYE_BOWL_LABEL = n_("Iris Bowl Depth")
EYE_CAUSTIC_LABEL = n_("Caustic Strength")
EYE_RETRO_LABEL = n_("Eyeshine (Tapetum)")
EYE_REDNESS_LABEL = n_("Sclera Redness")
EYE_RUNTIME_LABEL = n_("Runtime Export Target & Tier")

EYE_BUILD_BTN = n_("Build Eye Pair")
EYE_UPGRADE_BTN = n_("Upgrade Eyes")
EYE_APPLY_BTN = n_("Apply Shader")
EYE_DETECT_BTN = n_("Detect Eyes")
EYE_BIND_IRIS_BTN = n_("Bind Portrait Iris")
EYE_RESTORE_BTN = n_("Restore")
EYE_BAKE_BTN = n_("Bake Fallback")
EYE_EXPORT_BTN = n_("Export MIT Shaders")

EYE_PRESET_CHOICES = (
    ("HUMAN_BLUE", n_("Human Blue")), ("HUMAN_HAZEL", n_("Human Hazel")), ("HUMAN_BROWN", n_("Human Brown")),
    ("HUMAN_GREEN", n_("Human Green")), ("HUMAN_AMBER", n_("Human Amber")), ("ANIME", n_("Anime Crystal")),
    ("FELINE", n_("Feline Slit")), ("CANINE", n_("Canine Tapetum")), ("REPTILE", n_("Reptile Slit")),
    ("GOAT", n_("Goat Horizontal")), ("CYBER", n_("Cyber Optic")),
)
EYE_PUPIL_SHAPE_CHOICES = (
    ("ROUND", n_("Round (Human / Canine)")),
    ("SLIT_V", n_("Vertical Slit (Feline / Reptile)")),
    ("SLIT_H", n_("Horizontal Slit (Goat / Ungulate)")),
)
EYE_PROFILE_CHOICES = (("PHYSICAL", n_("Physical EEVEE/Cycles")), ("RUNTIME_PREVIEW", n_("Runtime Preview")))
EYE_TARGET_CHOICES = (
    ("ALL", n_("All 5 Engines (MIT)")),
    ("VRCHAT_BUILTIN", n_("VRChat / Unity Built-in")),
    ("UNITY_URP", n_("Unity URP")),
    ("GODOT_4", n_("Godot 4")),
    ("UE5", n_("Unreal Engine 5")),
    ("THREE_TSL", n_("Three.js WebGPU TSL")),
)
EYE_TIER_CHOICES = (("DESKTOP", n_("Desktop Quality")), ("MOBILE", n_("Mobile / Quest")))

EYE_SLIDER_SPECS = {
    "eye_pupil": ("eye_pupil", 0.0, 1.0, 0.05),
    "eye_ior": ("eye_ior", 1.0, 1.6, 0.02),
    "eye_bowl": ("eye_bowl", 0.0, 1.5, 0.05),
    "eye_caustic": ("eye_caustic", 0.0, 4.0, 0.1),
    "eye_retro": ("eye_retro", 0.0, 4.0, 0.1),
    "eye_redness": ("eye_redness", 0.0, 1.0, 0.05),
}

EYE_CHOICE_ACTIONS = frozenset({
    "eye_preset", "eye_pupil_shape", "eye_profile", "eye_runtime_target", "eye_runtime_tier",
})

EYE_SCENE_ACTIONS = frozenset({
    "eye_build_pair", "eye_upgrade", "eye_apply", "eye_detect",
    "eye_bind_iris", "eye_bake_fallback", "eye_export_runtime", "eye_restore",
})


def sync_eye_preset(card, preset_key: str) -> None:
    """Sync all optical sliders and pupil shape from ``EYE_PRESET_SPECS[preset_key]``."""
    pk = str(preset_key or "HUMAN_BLUE").upper()
    spec = EYE_PRESET_SPECS.get(pk, EYE_PRESET_SPECS["HUMAN_BLUE"])
    card.eye_preset = pk if pk in EYE_PRESET_SPECS else "HUMAN_BLUE"
    card.eye_pupil_shape = str(spec["pupil_shape"])
    card.eye_pupil = round(float(spec["pupil_dilation"]), 3)
    card.eye_ior = round(float(spec["ior"]), 3)
    card.eye_bowl = round(float(spec["bowl_curvature"]), 3)
    card.eye_caustic = round(float(spec["caustic_strength"]), 3)
    card.eye_retro = round(float(spec["eyeshine_strength"]), 3)
    card.eye_redness = round(float(spec["sclera_redness"]), 3)


def init_eye_state(card) -> None:
    card.eyes_open = False
    card.eye_profile = "PHYSICAL"
    card.eye_runtime_target = "ALL"
    card.eye_runtime_tier = "DESKTOP"
    sync_eye_preset(card, "HUMAN_BLUE")


_TAB_ATTRS = ("prop_open", "ext_open", "skin_open", "textile_open", "head_open", "avatar_open", "eyes_open")
_TAB_MAP = {
    "ANATOMY": "prop_open", "PROPORTIONS": "prop_open", "EXTREMITY": "ext_open",
    "SKIN": "skin_open", "TEXTILE": "textile_open", "HEAD": "head_open",
    "GNM": "head_open", "AVATAR": "avatar_open", "EYES": "eyes_open", "CORNEA": "eyes_open",
}
_TOGGLE_MAP = {
    "toggle_prop": "prop_open", "toggle_ext": "ext_open", "toggle_skin": "skin_open",
    "toggle_textile": "textile_open", "toggle_head": "head_open", "toggle_avatar": "avatar_open",
    "toggle_eyes": "eyes_open",
}


def select_char_tab(card, target_tab) -> None:
    """Open the requested Character Studio tab and collapse sibling disclosures."""
    chosen = _TAB_MAP.get(str(target_tab or "").strip().upper())
    if chosen is not None:
        for attr in _TAB_ATTRS:
            setattr(card, attr, attr == chosen)
    card.open_choice = None
    card._version = getattr(card, "_version", 0) + 1


def toggle_char_section(card, action: str) -> bool:
    """Toggle one Character Studio disclosure section with accordion collapse."""
    attr = _TOGGLE_MAP.get(action)
    if attr is None:
        return False
    opening = not getattr(card, attr, False)
    card.open_choice = None
    for k_attr in _TAB_ATTRS:
        setattr(card, k_attr, opening if k_attr == attr else False)
    return True


def handle_eye_choice(card, action: str, value) -> bool:
    """Handle eye choice dropdown actions (auto-syncing sliders when ``eye_preset`` changes)."""
    if action not in EYE_CHOICE_ACTIONS:
        return False
    if action == "eye_preset":
        sync_eye_preset(card, str(value))
    else:
        setattr(card, action, str(value))
    card.open_choice = None
    return True


def eye_version_key(card) -> tuple:
    return (
        card.eyes_open, card.eye_preset, card.eye_pupil_shape, card.eye_profile,
        card.eye_pupil, card.eye_ior, card.eye_bowl, card.eye_caustic,
        card.eye_retro, card.eye_redness, card.eye_runtime_target, card.eye_runtime_tier,
    )


def collect_eye_params(card) -> dict:
    return {
        "eye_preset": card.eye_preset,
        "eye_pupil_shape": card.eye_pupil_shape,
        "eye_profile": card.eye_profile,
        "eye_pupil": float(card.eye_pupil),
        "eye_ior": float(card.eye_ior),
        "eye_bowl": float(card.eye_bowl),
        "eye_caustic": float(card.eye_caustic),
        "eye_retro": float(card.eye_retro),
        "eye_redness": float(card.eye_redness),
        "eye_runtime_target": card.eye_runtime_target,
        "eye_runtime_tier": card.eye_runtime_tier,
    }


def build_eye_section(card, b, has_obj: bool) -> None:
    b.gap(3)
    b.disclosure("toggle_eyes", iface_(EYE_SECTION), card.eyes_open)
    if not card.eyes_open:
        return
    b.gap(3)
    b.paragraph(iface_(EYE_PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
    card._choice(b, "eye_preset", EYE_PRESET_CHOICES, card.eye_preset)
    b.gap(2)
    b.paragraph(iface_(EYE_PUPIL_SHAPE_LABEL), 11.5, kit.MUTED, leading=1.2)
    card._choice(b, "eye_pupil_shape", EYE_PUPIL_SHAPE_CHOICES, card.eye_pupil_shape)
    b.gap(2)
    b.paragraph(iface_(EYE_PROFILE_LABEL), 11.5, kit.MUTED, leading=1.2)
    card._choice(b, "eye_profile", EYE_PROFILE_CHOICES, card.eye_profile)
    b.gap(2)
    for key, lbl, lo, hi in (
        ("eye_pupil", EYE_PUPIL_LABEL, 0.0, 1.0),
        ("eye_ior", EYE_IOR_LABEL, 1.0, 1.6),
        ("eye_bowl", EYE_BOWL_LABEL, 0.0, 1.5),
        ("eye_caustic", EYE_CAUSTIC_LABEL, 0.0, 4.0),
        ("eye_retro", EYE_RETRO_LABEL, 0.0, 4.0),
        ("eye_redness", EYE_REDNESS_LABEL, 0.0, 1.0),
    ):
        b.slider("slider", key, iface_(lbl), getattr(card, key), lo, hi, unit="")
        b.gap(2)
    b.buttons([
        ("eye_build_pair", None, iface_(EYE_BUILD_BTN), "primary", True),
        ("eye_upgrade", None, iface_(EYE_UPGRADE_BTN), "secondary", has_obj),
        ("eye_apply", None, iface_(EYE_APPLY_BTN), "secondary", has_obj),
    ], align="left", height=26)
    b.gap(3)
    b.buttons([
        ("eye_detect", None, iface_(EYE_DETECT_BTN), "secondary", True),
        ("eye_bind_iris", None, iface_(EYE_BIND_IRIS_BTN), "secondary", has_obj),
        ("eye_restore", None, iface_(EYE_RESTORE_BTN), "secondary", has_obj),
    ], align="left", height=24)
    b.gap(3)
    b.paragraph(iface_(EYE_RUNTIME_LABEL), 11.5, kit.MUTED, leading=1.2)
    card._choice(b, "eye_runtime_target", EYE_TARGET_CHOICES, card.eye_runtime_target)
    b.gap(2)
    card._choice(b, "eye_runtime_tier", EYE_TIER_CHOICES, card.eye_runtime_tier)
    b.gap(3)
    b.buttons([
        ("eye_bake_fallback", None, iface_(EYE_BAKE_BTN), "secondary", has_obj),
        ("eye_export_runtime", None, iface_(EYE_EXPORT_BTN), "secondary", True),
    ], align="left", height=24)


__all__ = (
    "EYE_CHOICE_ACTIONS",
    "EYE_SCENE_ACTIONS",
    "EYE_SLIDER_SPECS",
    "build_eye_section",
    "collect_eye_params",
    "eye_version_key",
    "handle_eye_choice",
    "init_eye_state",
    "select_char_tab",
    "sync_eye_preset",
    "toggle_char_section",
)
