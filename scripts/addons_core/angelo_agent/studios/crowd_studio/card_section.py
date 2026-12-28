# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural Crowd Studio disclosure section for ``ProSceneCard`` (NO_NUMPY_OK, no bpy)."""

from ... import card_kit as kit
from ...ui_text import iface_, n_

CROWD_SECTION = n_("Procedural Crowds")
CROWD_HINT = n_("GPU RVO2 & Geometry Nodes instanced crowds (up to 10,000 agents, 3-tier LOD, VAT export).")
FORMATION_LABEL = n_("Crowd Formation")
CLIP_LABEL = n_("Primary Action Clip")
PALETTE_LABEL = n_("Wardrobe / Teams Palette")
CHIP_CROWD = n_("Crowd: {name} ({count:,})")
CHIP_ROADS_READY = n_("Road Network Ready")

FORMATION_CHOICES = (
    ("AUDIENCE", n_("Audience (Focus Block)")),
    ("CIRCLE", n_("Circle / Ring")),
    ("FOLLOW_CURVE", n_("Follow Curve")),
    ("SIDEWALK", n_("Road Sidewalks")),
    ("MARCH", n_("March Phalanx")),
    ("STADIUM", n_("Stadium Bleachers")),
    ("SURFACE", n_("Surface Scatter")),
    ("WEIGHT_PAINT", n_("Weight Paint Mask")),
    ("GROUPS", n_("Social Groups")),
    ("RVO2_SIM", n_("RVO2 NavMesh Sim")),
)

CLIP_CHOICES = (
    ("IDLE", n_("Idle")),
    ("WALK", n_("Walk (Foot-Locked)")),
    ("RUN", n_("Run (Foot-Locked)")),
    ("CHEER", n_("Cheer")),
    ("SEATED", n_("Seated")),
)

PALETTE_CHOICES = (
    ("CASUAL", n_("Casual")),
    ("BUSINESS", n_("Business")),
    ("STADIUM_TEAMS", n_("Stadium Teams")),
    ("SUMMER", n_("Summer")),
    ("MONOCHROME", n_("Monochrome")),
    ("NIGHTLIFE", n_("Nightlife")),
)

CROWD_SLIDER_SPECS = {
    "crowd_count": ("crowd_count", 4, 2000, 12),
    "crowd_rows": ("crowd_rows", 1, 80, 1),
    "crowd_cols": ("crowd_cols", 1, 80, 1),
    "crowd_radius": ("crowd_radius", 1.0, 100.0, 0.5),
    "crowd_speed": ("crowd_speed", 0.2, 6.0, 0.1),
    "crowd_teams": ("crowd_teams", 1, 8, 1),
    "crowd_vp_frac": ("crowd_vp_frac", 0.05, 1.0, 0.05),
}

CHIP_DONE, CHIP_WARN = "done", "needs_you"


def build_crowd_section(card, b, snap):
    """Render Procedural Crowd Studio controls inside ``ProSceneCard``."""
    has_crowd = bool(getattr(snap, "crowd_name", ""))
    crowd_cnt = int(getattr(snap, "crowd_count", 0) or 0)
    has_roads = bool(getattr(snap, "has_road_network", False))

    b.gap(3)
    b.paragraph(iface_(CROWD_HINT), 11.0, kit.MUTED, leading=1.2)
    b.gap(3)

    chips = []
    if has_crowd:
        chips.append((CHIP_DONE, iface_(CHIP_CROWD, name=snap.crowd_name, count=crowd_cnt)))
    if has_roads:
        chips.append((CHIP_DONE, iface_(CHIP_ROADS_READY)))
    if chips:
        b.chips(chips)
        b.gap(3)

    # 1. Formation
    b.paragraph(iface_(FORMATION_LABEL), 11.0, kit.MUTED, leading=1.2)
    b.gap(2)
    b.choice(
        "crowd_formation",
        [(k, iface_(lbl)) for k, lbl in FORMATION_CHOICES],
        card.crowd_formation,
        "choice_open",
        open=lambda: not card.fold.folded and card.crowd_open and card.open_choice == "crowd_formation",
        close_action="choice_close",
    )
    b.gap(3)

    # Contextual layout sliders per formation
    fm = str(card.crowd_formation or "AUDIENCE").upper()
    if fm in ("AUDIENCE", "MARCH", "STADIUM"):
        b.slider("slider", "crowd_rows", iface_("Rows / Tiers"), card.crowd_rows, 1, 80, unit="")
        b.gap(2)
        b.slider("slider", "crowd_cols", iface_("Columns / Seats"), card.crowd_cols, 1, 80, unit="")
    else:
        b.slider("slider", "crowd_count", iface_("Agent Count"), card.crowd_count, 4, 2000, unit="")
    if fm in ("CIRCLE", "SURFACE", "GROUPS"):
        b.gap(2)
        b.slider("slider", "crowd_radius", iface_("Radius"), card.crowd_radius, 1.0, 100.0, unit=" m")

    # 2. Motion & Action Clip
    b.gap(3)
    b.paragraph(iface_(CLIP_LABEL), 11.0, kit.MUTED, leading=1.2)
    b.gap(2)
    b.choice(
        "crowd_clip",
        [(k, iface_(lbl)) for k, lbl in CLIP_CHOICES],
        card.crowd_clip,
        "choice_open",
        open=lambda: not card.fold.folded and card.crowd_open and card.open_choice == "crowd_clip",
        close_action="choice_close",
    )
    if fm in ("FOLLOW_CURVE", "SIDEWALK", "MARCH", "RVO2_SIM"):
        b.gap(2)
        b.slider("slider", "crowd_speed", iface_("Walk / Run Speed"), card.crowd_speed, 0.2, 6.0, unit=" m/s")

    # 3. Look & Teams
    b.gap(3)
    b.paragraph(iface_(PALETTE_LABEL), 11.0, kit.MUTED, leading=1.2)
    b.gap(2)
    b.choice(
        "crowd_palette",
        [(k, iface_(lbl)) for k, lbl in PALETTE_CHOICES],
        card.crowd_palette,
        "choice_open",
        open=lambda: not card.fold.folded and card.crowd_open and card.open_choice == "crowd_palette",
        close_action="choice_close",
    )
    b.gap(2)
    b.slider("slider", "crowd_teams", iface_("Team Uniforms"), card.crowd_teams, 1, 8, unit="")

    # 4. Performance
    b.gap(2)
    b.slider("slider", "crowd_vp_frac", iface_("Viewport Density"), card.crowd_vp_frac, 0.05, 1.0, unit="")
    b.gap(2)
    b.toggle("toggle_crowd_cull", None, iface_("Viewport Camera Frustum Culling"), card.crowd_cull)

    # 5. Actions
    b.gap(4)
    b.buttons([
        ("crowd_create", None, iface_("Create Crowd"), "primary", True),
        ("crowd_update", None, iface_("Update"), "secondary", has_crowd),
        ("crowd_sim_rvo", None, iface_("Sim RVO2"), "secondary", has_crowd or snap.object_type == "MESH"),
    ], align="left", height=26)
    b.gap(3)
    b.buttons([
        ("crowd_realize", None, iface_("Realize"), "secondary", has_crowd),
        ("crowd_export", None, iface_("Export VAT/glTF"), "secondary", has_crowd),
        ("crowd_remove", None, iface_("Remove"), "secondary", has_crowd),
    ], align="left", height=24)
