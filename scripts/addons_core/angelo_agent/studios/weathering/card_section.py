# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Weathering, Anisotropic Scratches & Decay tab section hosted inside ``pbr_paint_card`` (NO_NUMPY_OK)."""

from __future__ import annotations

from ... import card_kit as kit
from ...ui_text import iface_, n_
from .presets import PRESET_SPECS
from .scratches_math import SCRATCH_PRESETS, SCRATCH_PRESET_NAMES
from .spec import WEATHERING_PRESETS

SUBTAB_CHOICES = (
    ("AGING", n_("Aging")),
    ("SCRATCHES", n_("Scratches")),
    ("DECAY", n_("Decay")),
)

PRESET_LABEL = n_("Weathering Preset (UV-Free, EEVEE & Cycles)")
DETAIL_LABEL = n_("Mask Resolution")
STRENGTH_LABEL = n_("Master Strength")
RUST_LABEL = n_("Rust & Oxidation")
MOSS_LABEL = n_("Moss & Organic")
GRIME_LABEL = n_("Crevice Grime")
DAMP_LABEL = n_("Ground Dampness")
PEEL_LABEL = n_("Peel & Edge Wear")
DUST_LABEL = n_("Settled Dust")
DENT_LABEL = n_("Thin-Shell Dent Depth")
EROSION_LABEL = n_("Rust Edge Erosion")
LAYERS_TOGGLE_LABEL = n_("Fine-Tune Individual Layers (Zero-Recompile)")
REFS_LABEL = n_("Ground & Contact References")
SET_GROUND_BTN = n_("Set as Ground")
ADD_CONTACT_BTN = n_("Add Contact")
CLEAR_REFS_BTN = n_("Clear")
APPLY_WEATHER_BTN = n_("Apply Weathering")
SHELL_DECAY_BTN = n_("Shell Decay")
GROW_IVY_BTN = n_("Grow Ivy")
BAKE_LABEL = n_("Bake Output")
BAKE_ATLAS_BTN = n_("Bake")
FREEZE_BTN = n_("Freeze")
REMOVE_WEATHER_BTN = n_("Remove")
NO_MESH_HINT = n_("Select one or more mesh objects to add live weathering or directional scratches.")
LIVE_STATUS_FMT = n_("Live on {name} ({preset}) — sliders update viewport with zero shader recompile.")
REFS_FMT = n_("Ground: {ground} · Contacts: {contacts}")

# Anisotropic Scratches UI copy
SC_PRESET_LABEL = n_("Anisotropic Scratch Finishing Preset")
SC_SOURCE_LABEL = n_("Scratch Source")
SC_SURFACE_LABEL = n_("Surface Target")
SC_AMOUNT_LABEL = n_("Amount")
SC_DENSITY_LABEL = n_("Density")
SC_WIDTH_LABEL = n_("Groove Width")
SC_LENGTH_LABEL = n_("Scratch Length")
SC_ADV_TOGGLE_LABEL = n_("Direction, Curvature & Reflection")
SC_DIR_LABEL = n_("Direction")
SC_SPREAD_LABEL = n_("Direction Spread")
SC_CURV_LABEL = n_("Curvature / Swirl")
SC_ANISO_LABEL = n_("Anisotropy")
SC_ROUGH_LABEL = n_("Scratch Roughness")
SC_RELIEF_LABEL = n_("Groove Relief")
SC_BEFORE_BTN = n_("Before / After")
SC_APPLY_BTN = n_("Apply Scratches")
SC_REMOVE_BTN = n_("Remove Scratches")
SC_LIVE_FMT = n_("Live on {name} ({preset}) · {badge}")
SC_BADGE_FMT = n_("Renderer capability: {badge}")

PRESET_CHOICES = tuple((pid, PRESET_SPECS[pid]["label"]) for pid in WEATHERING_PRESETS)
PRESET_SWATCHES = tuple(
    (pid, PRESET_SPECS[pid]["label"], (*PRESET_SPECS[pid]["swatch"], 1.0))
    for pid in ("RUSTED_CORRUGATED", "MOSSY_RUIN", "URBAN_GRIME", "POST_APOC_SHACK")
)
SC_PRESET_CHOICES = tuple((pid, SCRATCH_PRESETS[pid]["label"]) for pid in SCRATCH_PRESET_NAMES)
SC_PRESET_SWATCHES = tuple(
    (pid, SCRATCH_PRESETS[pid]["label"], (*SCRATCH_PRESETS[pid]["swatch"], 1.0))
    for pid in ("FINE_WIPE", "BRUSHED_FINISH", "CIRCULAR_POLISH", "HEAVY_SCUFF")
)
SC_SOURCE_CHOICES = (
    ("PROCEDURAL", n_("Procedural")),
    ("SCRATCH_RGB", n_("RGB EXR")),
    ("GLTF_ANISOTROPY", n_("glTF Aniso")),
)
SC_SURFACE_CHOICES = (
    ("AUTO", n_("Auto")),
    ("BASE", n_("Base")),
    ("COAT", n_("Coat (Approx)")),
    ("GLASS", n_("Glass")),
)

DETAIL_CHOICES = (
    ("AUTO", n_("Auto")),
    ("VERTEX", n_("Vertex")),
    ("SUBDIVIDE", n_("Subdivide")),
)
BAKE_MODE_CHOICES = (
    ("MASK_ATLAS", n_("Mask Atlas")),
    ("PBR", n_("PBR Maps")),
)
BAKE_RES_CHOICES = (
    ("512", n_("512")),
    ("1024", n_("1K")),
    ("2048", n_("2K")),
    ("4096", n_("4K")),
)
WEATHERING_SLIDER_SPECS = {
    "w_strength": ("w_strength", 0.0, 1.0, 0.05),
    "w_rust": ("w_rust", 0.0, 1.0, 0.05),
    "w_moss": ("w_moss", 0.0, 1.0, 0.05),
    "w_grime": ("w_grime", 0.0, 1.0, 0.05),
    "w_damp": ("w_damp", 0.0, 1.0, 0.05),
    "w_peel": ("w_peel", 0.0, 1.0, 0.05),
    "w_dust": ("w_dust", 0.0, 1.0, 0.05),
    "w_dent": ("w_dent", 0.0, 0.05, 0.002),
    "w_erosion": ("w_erosion", 0.0, 1.0, 0.05),
    "sc_amount": ("sc_amount", 0.0, 1.0, 0.05),
    "sc_density": ("sc_density", 0.0, 1.0, 0.05),
    "sc_width_mm": ("sc_width_mm", 0.02, 5.0, 0.05),
    "sc_length_mm": ("sc_length_mm", 1.0, 250.0, 5.0),
    "sc_direction_deg": ("sc_direction_deg", -180.0, 180.0, 5.0),
    "sc_spread": ("sc_spread", 0.0, 1.0, 0.05),
    "sc_curvature": ("sc_curvature", 0.0, 1.0, 0.05),
    "sc_anisotropy": ("sc_anisotropy", 0.0, 1.0, 0.05),
    "sc_roughness": ("sc_roughness", 0.01, 1.0, 0.02),
    "sc_relief": ("sc_relief", 0.0, 1.0, 0.05),
}
WEATHERING_SLIDERS = frozenset(WEATHERING_SLIDER_SPECS)
SCRATCH_SLIDERS = frozenset({
    "sc_amount", "sc_density", "sc_width_mm", "sc_length_mm", "sc_direction_deg",
    "sc_spread", "sc_curvature", "sc_anisotropy", "sc_roughness", "sc_relief",
})
WEATHERING_SCENE_ACTIONS = frozenset({
    "w_apply_recipe", "w_shell_decay", "w_grow_ivy", "w_bake_atlas", "w_freeze", "w_remove", "w_live_knob",
    "w_apply_scratches", "w_remove_scratches", "w_sc_before_toggle",
})


def load_preset_defaults(card, preset_id):
    spec = PRESET_SPECS.get(str(preset_id or "").upper())
    if not spec:
        return
    knobs, shell = spec["knobs"], spec["shell"]
    card.w_strength = float(knobs.get("strength", 1.0))
    card.w_rust = float(knobs.get("rust", 0.0))
    card.w_moss = float(knobs.get("moss", 0.0))
    card.w_grime = float(knobs.get("grime", 0.0))
    card.w_damp = float(knobs.get("damp", 0.0))
    card.w_peel = float(knobs.get("peel", 0.0))
    card.w_dust = float(knobs.get("dust", 0.0))
    card.w_erosion = float(shell.get("erosion", knobs.get("erosion", 0.0)))
    card.w_dent = float(shell.get("dent_depth_m", 0.0))


def load_scratch_preset_defaults(card, preset_id):
    spec = SCRATCH_PRESETS.get(str(preset_id or "").upper())
    if not spec:
        return
    card.sc_surface = str(spec.get("surface", "BASE"))
    card.sc_amount = float(spec["amount"])
    card.sc_density = float(spec["density"])
    card.sc_width_mm = round(float(spec["width_m"]) * 1000.0, 3)
    card.sc_length_mm = round(float(spec["length_m"]) * 1000.0, 1)
    card.sc_direction_deg = float(spec["direction_deg"])
    card.sc_spread = float(spec["spread"])
    card.sc_curvature = float(spec["curvature"])
    card.sc_anisotropy = float(spec["anisotropy"])
    card.sc_roughness = float(spec["roughness"])
    card.sc_relief = float(spec["relief"])


def init_weathering_state(card):
    card._synced_w_obj = None
    card._snap_w_applied = False
    card._snap_sc_applied = False
    card.w_subtab = "AGING"
    card.w_preset = "RUSTED_CORRUGATED"
    card.w_detail = "AUTO"
    card.w_show_layers = False
    card.w_bake_mode = "MASK_ATLAS"
    card.w_bake_res = "2048"
    card.w_ground = ""
    card.w_contacts = ()
    card.w_strength, card.w_rust, card.w_moss, card.w_grime = 1.0, 0.85, 0.15, 0.55
    card.w_damp, card.w_peel, card.w_dust, card.w_dent, card.w_erosion = 0.35, 0.45, 0.10, 0.008, 0.2
    load_preset_defaults(card, card.w_preset)

    card.sc_preset = "FINE_WIPE"
    card.sc_source = "PROCEDURAL"
    card.sc_surface = "AUTO"
    card.sc_show_adv = False
    card.sc_before_active = False
    card.sc_amount, card.sc_density = 0.45, 0.45
    card.sc_width_mm, card.sc_length_mm = 0.28, 65.0
    card.sc_direction_deg, card.sc_spread, card.sc_curvature = 18.0, 0.35, 0.25
    card.sc_anisotropy, card.sc_roughness, card.sc_relief = 0.90, 0.18, 0.10
    load_scratch_preset_defaults(card, card.sc_preset)


def sync_weathering_from_snap(card, snap):
    card._snap_w_applied = bool(getattr(snap, "w_applied", False))
    card._snap_sc_applied = bool(getattr(snap, "sc_applied", False))
    if snap.object_name == card._synced_w_obj:
        return
    card._synced_w_obj = snap.object_name
    card.sc_before_active = False
    if card._snap_w_applied:
        if snap.w_preset:
            card.w_preset = snap.w_preset
        for attr in ("w_strength", "w_rust", "w_moss", "w_grime", "w_damp", "w_peel", "w_dust", "w_erosion"):
            setattr(card, attr, round(float(getattr(snap, attr, 0.0)), 3))
        card.w_dent = round(float(snap.w_dent), 4)
        if snap.w_ground:
            card.w_ground = snap.w_ground
        if snap.w_contacts:
            card.w_contacts = tuple(snap.w_contacts)
    if card._snap_sc_applied:
        if getattr(snap, "sc_preset", ""):
            card.sc_preset = snap.sc_preset
        for attr in (
            "sc_amount", "sc_density", "sc_width_mm", "sc_length_mm", "sc_direction_deg",
            "sc_spread", "sc_curvature", "sc_anisotropy", "sc_roughness", "sc_relief",
        ):
            setattr(card, attr, round(float(getattr(snap, attr, getattr(card, attr))), 3))


def weathering_version_tuple(card, snap):
    return (
        snap.w_applied, snap.w_preset, card.w_subtab, card.w_preset, card.w_detail, card.w_show_layers,
        card.w_bake_mode, card.w_bake_res, card.w_ground, card.w_contacts,
        card.w_strength, card.w_rust, card.w_moss, card.w_grime, card.w_damp,
        card.w_peel, card.w_dust, card.w_dent, card.w_erosion,
        getattr(snap, "sc_applied", False), getattr(snap, "sc_badge", ""), card.sc_preset,
        card.sc_source, card.sc_surface, card.sc_show_adv, card.sc_before_active,
        card.sc_amount, card.sc_density, card.sc_width_mm, card.sc_length_mm,
        card.sc_direction_deg, card.sc_spread, card.sc_curvature,
        card.sc_anisotropy, card.sc_roughness, card.sc_relief,
    )


def handle_weathering_act(card, action, value):
    if action == "w_subtab":
        card.w_subtab = value if value in ("AGING", "SCRATCHES", "DECAY") else "AGING"
        card.open_choice = None
    elif action == "w_preset":
        card.w_preset, card.open_choice = value, None
        load_preset_defaults(card, card.w_preset)
    elif action == "sc_preset":
        card.sc_preset, card.open_choice = value, None
        load_scratch_preset_defaults(card, card.sc_preset)
    elif action == "sc_source":
        card.sc_source = value if value in ("PROCEDURAL", "SCRATCH_RGB", "GLTF_ANISOTROPY") else "PROCEDURAL"
    elif action == "sc_surface":
        card.sc_surface = value if value in ("AUTO", "BASE", "COAT", "GLASS") else "AUTO"
    elif action == "sc_toggle_adv":
        card.sc_show_adv = not card.sc_show_adv
    elif action == "w_detail":
        card.w_detail = value if value in ("AUTO", "VERTEX", "SUBDIVIDE") else "AUTO"
    elif action == "w_toggle_layers":
        card.w_show_layers = not card.w_show_layers
    elif action == "w_bake_mode":
        card.w_bake_mode = value if value in ("MASK_ATLAS", "PBR") else "MASK_ATLAS"
    elif action == "w_bake_res":
        card.w_bake_res = str(value) if str(value) in ("512", "1024", "2048", "4096") else "2048"
    elif action == "w_set_ground":
        snap = card.source.snapshot()
        if snap.object_name:
            card.w_ground = snap.object_name
            card.w_contacts = tuple(c for c in card.w_contacts if c != snap.object_name)
            card.status = ("info", iface_("Ground reference set to '{name}'.", name=snap.object_name),
                           iface_("Now select your target props and click Apply Weathering."))
            card.error = ""
    elif action == "w_add_contact":
        snap = card.source.snapshot()
        if snap.object_name:
            if snap.object_name != card.w_ground and snap.object_name not in card.w_contacts:
                card.w_contacts = (*card.w_contacts, snap.object_name)
            card.status = ("info", iface_("Added '{name}' to contact objects.", name=snap.object_name),
                           iface_("Select your target props and click Apply Weathering."))
            card.error = ""
    elif action == "w_clear_refs":
        card.w_ground, card.w_contacts = "", ()
        card.status = ("info", iface_("Cleared ground and contact references."), "")
        card.error = ""
    else:
        return False
    return True


def handle_weathering_slider(card, action, value, host):
    slider_key = value[0] if (action == "slider_set" and isinstance(value, tuple) and len(value) == 2) else value
    if slider_key in SCRATCH_SLIDERS and card._snap_sc_applied:
        card.sc_before_active = False
        card.source.apply("w_live_knob", card.smart_preset, host, params={
            "knob": str(slider_key),
            **weathering_params(card),
        })
    elif slider_key in WEATHERING_SLIDERS and card._snap_w_applied:
        card.source.apply("w_live_knob", card.smart_preset, host, params={
            "knob": str(slider_key),
            **weathering_params(card),
        })


def weathering_params(card):
    return {
        "w_subtab": card.w_subtab,
        "w_preset": card.w_preset, "w_detail": card.w_detail, "w_ground": card.w_ground,
        "w_contacts": list(card.w_contacts), "w_bake_mode": card.w_bake_mode, "w_bake_res": card.w_bake_res,
        "w_strength": card.w_strength, "w_rust": card.w_rust, "w_moss": card.w_moss,
        "w_grime": card.w_grime, "w_damp": card.w_damp, "w_peel": card.w_peel,
        "w_dust": card.w_dust, "w_dent": card.w_dent, "w_erosion": card.w_erosion,
        "sc_preset": card.sc_preset, "sc_source": card.sc_source, "sc_surface": card.sc_surface,
        "sc_before_active": bool(card.sc_before_active),
        "sc_amount": card.sc_amount, "sc_density": card.sc_density,
        "sc_width_mm": card.sc_width_mm, "sc_length_mm": card.sc_length_mm,
        "sc_direction_deg": card.sc_direction_deg, "sc_spread": card.sc_spread,
        "sc_curvature": card.sc_curvature, "sc_anisotropy": card.sc_anisotropy,
        "sc_roughness": card.sc_roughness, "sc_relief": card.sc_relief,
    }


def _build_scratches_subtab(b, card, snap, done_label, has_obj):
    badge = getattr(snap, "sc_badge", "") or "Cycles · Directional GGX"
    if has_obj and getattr(snap, "sc_applied", False):
        plbl = SCRATCH_PRESETS.get(getattr(snap, "sc_preset", ""), {}).get("label", getattr(snap, "sc_preset", "") or "Custom")
        b.paragraph(iface_(SC_LIVE_FMT, name=snap.object_name, preset=iface_(plbl), badge=badge), 11.0, kit.MUTED, leading=1.2)
    else:
        b.paragraph(iface_(SC_BADGE_FMT, badge=badge), 11.0, kit.MUTED, leading=1.2)
    b.gap(3)

    b.paragraph(iface_(SC_PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    b.swatch_strip("sc_preset", [(k, iface_(l), c) for k, l, c in SC_PRESET_SWATCHES], card.sc_preset)
    b.gap(4)
    b.choice(
        "sc_preset", [(k, iface_(l)) for k, l in SC_PRESET_CHOICES], card.sc_preset, "choice_open",
        open=lambda: not card.fold.folded and card.open_choice == "sc_preset", close_action="choice_close",
    )
    b.gap(3)
    b.paragraph(iface_(SC_SOURCE_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    b.segmented("sc_source", [(k, iface_(l)) for k, l in SC_SOURCE_CHOICES], card.sc_source, width=b.inner)
    b.gap(3)
    b.paragraph(iface_(SC_SURFACE_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    b.segmented("sc_surface", [(k, iface_(l)) for k, l in SC_SURFACE_CHOICES], card.sc_surface, width=b.inner)
    b.gap(4)

    # Four core always-visible sliders (zero-recompile live object attributes).
    b.slider("slider", "sc_amount", iface_(SC_AMOUNT_LABEL), card.sc_amount, 0.0, 1.0, unit="")
    b.gap(2)
    b.slider("slider", "sc_density", iface_(SC_DENSITY_LABEL), card.sc_density, 0.0, 1.0, unit="")
    b.gap(2)
    b.slider("slider", "sc_width_mm", iface_(SC_WIDTH_LABEL), card.sc_width_mm, 0.02, 5.0, unit=" mm")
    b.gap(2)
    b.slider("slider", "sc_length_mm", iface_(SC_LENGTH_LABEL), card.sc_length_mm, 1.0, 250.0, unit=" mm")
    b.gap(3)

    b.toggle("sc_toggle_adv", None, iface_(SC_ADV_TOGGLE_LABEL), card.sc_show_adv)
    if card.sc_show_adv:
        b.gap(2)
        b.slider("slider", "sc_direction_deg", iface_(SC_DIR_LABEL), card.sc_direction_deg, -180.0, 180.0, unit="°")
        b.gap(2)
        b.slider("slider", "sc_spread", iface_(SC_SPREAD_LABEL), card.sc_spread, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "sc_curvature", iface_(SC_CURV_LABEL), card.sc_curvature, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "sc_anisotropy", iface_(SC_ANISO_LABEL), card.sc_anisotropy, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "sc_roughness", iface_(SC_ROUGH_LABEL), card.sc_roughness, 0.01, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "sc_relief", iface_(SC_RELIEF_LABEL), card.sc_relief, 0.0, 1.0, unit="")

    b.gap(5)
    b.buttons([
        ("w_apply_scratches", None, iface_(SC_APPLY_BTN), "primary", has_obj),
        ("w_sc_before_toggle", None, iface_(SC_BEFORE_BTN), "secondary", has_obj and getattr(snap, "sc_applied", False)),
    ], align="left", height=28)
    b.gap(3)
    b.buttons([
        ("w_remove_scratches", None, iface_(SC_REMOVE_BTN), "secondary", has_obj and getattr(snap, "sc_applied", False)),
        ("done", None, iface_(done_label), "secondary", True),
    ], align="left", height=28)


def _build_decay_subtab(b, card, snap, done_label, has_obj):
    b.slider("slider", "w_dent", iface_(DENT_LABEL), card.w_dent, 0.0, 0.05, unit=" m")
    b.gap(2)
    b.slider("slider", "w_erosion", iface_(EROSION_LABEL), card.w_erosion, 0.0, 1.0, unit="")
    b.gap(5)
    b.buttons([
        ("w_shell_decay", None, iface_(SHELL_DECAY_BTN), "primary", has_obj),
        ("w_grow_ivy", None, iface_(GROW_IVY_BTN), "secondary", has_obj),
    ], align="left", height=28)
    b.gap(5)
    b.paragraph(iface_(BAKE_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    b.segmented("w_bake_mode", [(k, iface_(l)) for k, l in BAKE_MODE_CHOICES], card.w_bake_mode, width=b.inner)
    b.gap(2)
    b.segmented("w_bake_res", [(k, iface_(l)) for k, l in BAKE_RES_CHOICES], card.w_bake_res, width=b.inner)
    b.gap(4)
    b.buttons([
        ("w_bake_atlas", None, iface_(BAKE_ATLAS_BTN), "secondary", has_obj),
        ("w_freeze", None, iface_(FREEZE_BTN), "secondary", has_obj),
        ("w_remove", None, iface_(REMOVE_WEATHER_BTN), "secondary", has_obj),
        ("done", None, iface_(done_label), "secondary", True),
    ], align="left", height=28)


def build_weathering_tab(b, card, snap, done_label):
    """Draw the Weathering, Anisotropic Scratches & Decay tab inside ``pbr_paint_card``."""
    has_obj = bool(snap.object_name)
    b.segmented("w_subtab", [(k, iface_(l)) for k, l in SUBTAB_CHOICES], card.w_subtab, width=b.inner)
    b.gap(4)

    if not has_obj:
        b.paragraph(iface_(NO_MESH_HINT), 11.5, kit.MUTED, leading=1.25)
        b.gap(4)

    if card.w_subtab == "SCRATCHES":
        _build_scratches_subtab(b, card, snap, done_label, has_obj)
        return
    if card.w_subtab == "DECAY":
        _build_decay_subtab(b, card, snap, done_label, has_obj)
        return

    if has_obj and getattr(snap, "w_applied", False):
        plbl = PRESET_SPECS.get(snap.w_preset, {}).get("label", snap.w_preset or "Custom")
        b.paragraph(iface_(LIVE_STATUS_FMT, name=snap.object_name, preset=plbl), 11.0, kit.MUTED, leading=1.2)
        b.gap(3)

    b.paragraph(iface_(PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    b.swatch_strip("w_preset", [(k, iface_(l), c) for k, l, c in PRESET_SWATCHES], card.w_preset)
    b.gap(4)
    b.choice(
        "w_preset", [(k, iface_(l)) for k, l in PRESET_CHOICES], card.w_preset, "choice_open",
        open=lambda: not card.fold.folded and card.open_choice == "w_preset", close_action="choice_close",
    )
    b.gap(3)
    b.paragraph(iface_(REFS_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    g_lbl = card.w_ground or iface_("Auto")
    c_lbl = ", ".join(card.w_contacts[:2]) + (f" +{len(card.w_contacts) - 2}" if len(card.w_contacts) > 2 else "") if card.w_contacts else iface_("None")
    b.paragraph(iface_(REFS_FMT, ground=g_lbl, contacts=c_lbl), 11.0, kit.MUTED, leading=1.15)
    b.gap(2)
    ref_btns = [
        ("w_set_ground", None, iface_(SET_GROUND_BTN), "secondary", has_obj),
        ("w_add_contact", None, iface_(ADD_CONTACT_BTN), "secondary", has_obj),
    ]
    if card.w_ground or card.w_contacts:
        ref_btns.append(("w_clear_refs", None, iface_(CLEAR_REFS_BTN), "secondary", True))
    b.buttons(ref_btns, align="left", height=24)

    b.gap(3)
    b.paragraph(iface_(DETAIL_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    b.segmented("w_detail", [(k, iface_(l)) for k, l in DETAIL_CHOICES], card.w_detail, width=b.inner)
    b.gap(3)
    b.slider("slider", "w_strength", iface_(STRENGTH_LABEL), card.w_strength, 0.0, 1.0, unit="")
    b.gap(2)
    b.toggle("w_toggle_layers", None, iface_(LAYERS_TOGGLE_LABEL), card.w_show_layers)
    if card.w_show_layers:
        b.gap(2)
        b.slider("slider", "w_rust", iface_(RUST_LABEL), card.w_rust, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "w_moss", iface_(MOSS_LABEL), card.w_moss, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "w_grime", iface_(GRIME_LABEL), card.w_grime, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "w_damp", iface_(DAMP_LABEL), card.w_damp, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "w_peel", iface_(PEEL_LABEL), card.w_peel, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "w_dust", iface_(DUST_LABEL), card.w_dust, 0.0, 1.0, unit="")
    b.gap(5)
    b.buttons([
        ("w_apply_recipe", None, iface_(APPLY_WEATHER_BTN), "primary", has_obj),
        ("w_remove", None, iface_(REMOVE_WEATHER_BTN), "secondary", has_obj),
        ("done", None, iface_(done_label), "secondary", True),
    ], align="left", height=28)
