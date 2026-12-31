# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hair Sim tab UI controls and state helpers for V27CharCard (NO_NUMPY_OK)."""

from ... import card_kit as kit
from ...ui_text import iface_, n_

TAB_HAIR_DYN = n_("Hair Sim")
PRESET_LABEL = n_("Hair Feel Preset")
QUALITY_LABEL = n_("Collision Quality")
ROLE_LABEL = n_("Collider Role")
EDGE_TOGGLE = n_("Edge Contacts (Fingers & Thin Props)")
BTN_SETUP = n_("Set Up & Play")
BTN_ADD_COL = n_("Add Collider")
BTN_BAKE = n_("Bake Cache")
BTN_DEMO = n_("Hand-Sweep Test")
BTN_REMOVE = n_("Remove Sim")
COSSERAT_SECTION = n_("Cosserat Rod Hair (Exact IPC)")
FIBRE_LABEL = n_("Keratin Fibre Preset")
BTN_COSSERAT_BAKE = n_("Cosserat Rod Bake")
BTN_COSSERAT_RESET = n_("Reset Cosserat")
COSSERAT_DEVICE_LINE = n_("Cosserat Backend: {device}")
STATUS_NONE = n_("Select a Hair Curves object, legacy Curve, or Hair Particle mesh.")
STATUS_READY = n_("Groom: {groom} ({guides} guides) · Scalp: {scalp}")
STATUS_LIVE = n_("Live Physics · {substeps} substeps · {cols} colliders")
STATUS_BAKED = n_("Disk Cache: {frames} frames ({state}) · {cols} colliders")
STATE_FRESH = n_("Up to date")
STATE_STALE = n_("Stale — re-bake")

PRESET_CHOICES = (
    ("SILK", n_("Silk (Fluid & Airy)")),
    ("NATURAL", n_("Natural (Wavy / Everyday)")),
    ("COARSE", n_("Coarse (Thick Locks)")),
    ("STYLED", n_("Styled (Hairspray Hold)")),
)
QUALITY_CHOICES = (
    ("DRAFT", n_("Draft (8 Substeps)")),
    ("GOOD", n_("Good (14 Substeps · Edge Contacts)")),
    ("FINAL", n_("Final (20 Substeps · High Precision)")),
)
ROLE_CHOICES = (
    ("HEAD", n_("Head / Neck (2 mm)")),
    ("BODY", n_("Body / Clothing (3 mm)")),
    ("HAND", n_("Hand / Fingers (4 mm · Split Digits)")),
    ("PROP", n_("Prop / Tool (3 mm)")),
)
FIBRE_CHOICES = (
    ("HUMAN_HAIR", n_("Human Hair")),
    ("FINE_HAIR", n_("Fine Hair")),
    ("COARSE_HAIR", n_("Coarse Hair")),
    ("FUR", n_("Fur")),
    ("UNDERFUR", n_("Underfur")),
    ("GUARD_HAIR", n_("Guard Hair")),
    ("MANE_TAIL", n_("Mane / Tail")),
    ("BRISTLE", n_("Bristle")),
)

HAIR_DYN_SLIDERS = {
    "hd_margin_mm": ("hd_margin_mm", 0.5, 15.0, 0.5),
    "hd_wind_x": ("hd_wind_x", -10.0, 10.0, 0.5),
    "hd_hold_groom": ("hd_hold_groom", 0.0, 1.0, 0.05),
    "hd_cosserat_frames": ("hd_cosserat_frames", 8, 120, 4),
}

HAIR_DYN_ACTIONS = frozenset({
    "hair_dyn_setup",
    "hair_dyn_add_collider",
    "hair_dyn_bake",
    "hair_dyn_hand_sweep",
    "hair_dyn_remove",
    "hair_dyn_cosserat_bake",
    "hair_dyn_cosserat_reset",
})


def init_hair_dyn_state(card):
    """Initialize Hair Sim tab state attributes on ``V27CharCard``."""
    card.hd_preset = "NATURAL"
    card.hd_quality = "GOOD"
    card.hd_collider_role = "HAND"
    card.hd_edge_contacts = True
    card.hd_margin_mm = 4.0
    card.hd_wind_x = 0.0
    card.hd_cosserat_open = False
    card.hd_fibre_preset = "HUMAN_HAIR"
    card.hd_hold_groom = 0.65
    card.hd_cosserat_frames = 24


def hair_dyn_version_key(card, snap):
    return (
        snap.groom_name, snap.groom_guides, snap.hair_dyn_configured,
        snap.hair_dyn_surface, snap.hair_dyn_colliders, snap.hair_dyn_substeps,
        snap.hair_dyn_baked_frames, snap.hair_dyn_stale, snap.hair_dyn_has_extra_sel,
        getattr(snap, "hair_cosserat_device", ""),
        card.hd_preset, card.hd_quality, card.hd_collider_role,
        card.hd_edge_contacts, card.hd_margin_mm, card.hd_wind_x,
        card.hd_cosserat_open, card.hd_fibre_preset, card.hd_hold_groom, card.hd_cosserat_frames,
    )


def handle_hair_dyn_ui_action(card, action, value):
    """Handle local Hair Sim dropdown/toggle actions; return True if consumed."""
    if action == "hd_preset":
        card.hd_preset, card.open_choice = str(value or "NATURAL"), None
        return True
    if action == "hd_quality":
        card.hd_quality, card.open_choice = str(value or "GOOD"), None
        return True
    if action == "hd_collider_role":
        card.hd_collider_role, card.open_choice = str(value or "HAND"), None
        defaults = {"HEAD": 2.0, "BODY": 3.0, "HAND": 4.0, "PROP": 3.0}
        card.hd_margin_mm = defaults.get(card.hd_collider_role, 3.0)
        card.hd_edge_contacts = card.hd_collider_role in {"HAND", "PROP"}
        return True
    if action == "toggle_hd_edge":
        card.hd_edge_contacts = not card.hd_edge_contacts
        return True
    if action == "toggle_hd_cosserat":
        card.hd_cosserat_open = not card.hd_cosserat_open
        card.open_choice = None
        return True
    if action == "hd_fibre_preset":
        card.hd_fibre_preset, card.open_choice = str(value or "HUMAN_HAIR"), None
        return True
    return False


def hair_dyn_params(card):
    return {
        "hd_preset": card.hd_preset,
        "hd_quality": card.hd_quality,
        "hd_collider_role": card.hd_collider_role,
        "hd_edge_contacts": bool(card.hd_edge_contacts),
        "hd_margin_mm": float(card.hd_margin_mm),
        "hd_wind_x": float(card.hd_wind_x),
        "hd_fibre_preset": card.hd_fibre_preset,
        "hd_hold_groom": float(card.hd_hold_groom),
        "hd_cosserat_frames": int(card.hd_cosserat_frames),
    }


def build_hair_dynamics_section(card, b, snap):
    """Draw the Hair Sim tab inside ``V27CharCard``."""
    has_target = bool(snap.groom_name or snap.mesh_name)
    configured = bool(snap.hair_dyn_configured)

    if snap.groom_name:
        scalp = snap.hair_dyn_surface or snap.mesh_name or "Auto"  # i18n: auto fallback label
        b.paragraph(
            iface_(STATUS_READY, groom=snap.groom_name, guides=snap.groom_guides, scalp=scalp),
            11.5, kit.TEXT, leading=1.25,
        )
        if configured:
            if snap.hair_dyn_baked_frames > 0:
                st = iface_(STATE_STALE if snap.hair_dyn_stale else STATE_FRESH)
                line = iface_(STATUS_BAKED, frames=snap.hair_dyn_baked_frames, state=st, cols=snap.hair_dyn_colliders)
            else:
                line = iface_(STATUS_LIVE, substeps=snap.hair_dyn_substeps, cols=snap.hair_dyn_colliders)
            b.paragraph(line, 11.0, kit.MUTED, leading=1.2)
    else:
        b.paragraph(iface_(STATUS_NONE), 11.5, kit.MUTED, leading=1.25)
    b.gap(4)

    b.paragraph(iface_(PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    b.choice("hd_preset", [(k, iface_(l)) for k, l in PRESET_CHOICES], card.hd_preset, "choice_open",
             open=lambda: not card.fold.folded and card.tab == "HAIR_DYNAMICS" and card.open_choice == "hd_preset",
             close_action="choice_close")
    b.gap(3)

    b.paragraph(iface_(QUALITY_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    b.choice("hd_quality", [(k, iface_(l)) for k, l in QUALITY_CHOICES], card.hd_quality, "choice_open",
             open=lambda: not card.fold.folded and card.tab == "HAIR_DYNAMICS" and card.open_choice == "hd_quality",
             close_action="choice_close")
    b.gap(3)

    b.paragraph(iface_(ROLE_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    b.choice("hd_collider_role", [(k, iface_(l)) for k, l in ROLE_CHOICES], card.hd_collider_role, "choice_open",
             open=lambda: not card.fold.folded and card.tab == "HAIR_DYNAMICS" and card.open_choice == "hd_collider_role",
             close_action="choice_close")
    b.gap(3)

    b.slider("slider", "hd_margin_mm", iface_("Collision Margin"), card.hd_margin_mm, 0.5, 15.0, unit=" mm")
    b.gap(2)
    b.slider("slider", "hd_wind_x", iface_("Wind Force X"), card.hd_wind_x, -10.0, 10.0, unit=" m/s")
    b.gap(2)
    b.toggle("toggle_hd_edge", None, iface_(EDGE_TOGGLE), card.hd_edge_contacts)
    b.gap(5)

    b.buttons([
        ("hair_dyn_setup", None, iface_(BTN_SETUP), "primary", has_target),
        ("hair_dyn_add_collider", None, iface_(BTN_ADD_COL), "secondary", configured and snap.hair_dyn_has_extra_sel),
    ], align="left", height=28)
    b.gap(4)
    b.buttons([
        ("hair_dyn_bake", None, iface_(BTN_BAKE), "secondary", configured),
        ("hair_dyn_hand_sweep", None, iface_(BTN_DEMO), "secondary", True),
    ], align="left", height=28)
    b.gap(4)
    b.buttons([
        ("hair_dyn_remove", None, iface_(BTN_REMOVE), "secondary", configured),
    ], align="left", height=26)
    b.gap(4)
    b.disclosure("toggle_hd_cosserat", iface_(COSSERAT_SECTION), card.hd_cosserat_open, size=11.5)
    if card.hd_cosserat_open:
        b.gap(3)
        cdev = getattr(snap, "hair_cosserat_device", "") or iface_(n_("CPU SIMD"))
        b.paragraph(iface_(COSSERAT_DEVICE_LINE, device=cdev), 11.0, kit.MUTED, leading=1.2)
        b.gap(2)
        b.paragraph(iface_(FIBRE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("hd_fibre_preset", [(k, iface_(l)) for k, l in FIBRE_CHOICES], card.hd_fibre_preset, "choice_open",
                 open=lambda: not card.fold.folded and card.tab == "HAIR_DYNAMICS" and card.open_choice == "hd_fibre_preset",
                 close_action="choice_close")
        b.gap(2)
        b.slider("slider", "hd_hold_groom", iface_("Groom Hold"), card.hd_hold_groom, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "hd_cosserat_frames", iface_("Cosserat Frames"), card.hd_cosserat_frames, 8, 120, unit=" f")
        b.gap(4)
        b.buttons([
            ("hair_dyn_cosserat_bake", None, iface_(BTN_COSSERAT_BAKE), "primary", bool(snap.groom_name)),
            ("hair_dyn_cosserat_reset", None, iface_(BTN_COSSERAT_RESET), "secondary", bool(snap.groom_name)),
        ], align="left", height=28)
