# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hosted Winter & Snow Environment UI section embedded in ``v30_fluids_card.py`` (0 new card files)."""

from __future__ import annotations

from ...ui_text import iface_, n_
from .spec import SNOW_ENV_PRESETS

SNOW_PRESET_CHOICES = (
    ("ALPINE_POWDER", n_("Alpine Powder")),
    ("ARCTIC_ICE_HALO", n_("Arctic Ice Halo (22°)")),
    ("BLIZZARD_WHITEOUT", n_("Blizzard Whiteout")),
    ("SKI_CORDUROY", n_("Ski Corduroy")),
    ("THAWING_SLUSH", n_("Thawing Slush")),
)


def build_snow_tab(card, b, kit, has_mesh):
    """Draw the Snow & Winter Environment controls inside ``v30_fluids_card``'s SNOW tab."""
    preset = getattr(card, "snow_preset", "ALPINE_POWDER")
    if preset not in SNOW_ENV_PRESETS:
        preset = "ALPINE_POWDER"
    b.paragraph(iface_(n_("Layered Winter & Snow System (12 Layers)")), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    b.choice("snow_preset", [(k, iface_(l)) for k, l in SNOW_PRESET_CHOICES], preset, "choice_open",
             open=lambda: not card.fold.folded and card.open_choice == "snow_preset", close_action="choice_close")
    b.gap(4)
    b.buttons([
        ("snow_setup", None, iface_(n_("Setup Winter Snow")), "primary", True),
        ("snow_stamp_boot", None, iface_(n_("Stamp Boot Track")), "secondary", True),
        ("snow_refill", None, iface_(n_("Refill Tracks")), "secondary", True),
    ], align="left", height=28)
    b.gap(4)
    b.buttons([
        ("snow_cap", None, iface_(n_("Add Snow Cap")), "secondary", has_mesh),
        ("snow_airborne", None, iface_(n_("Enable Snowfall")), "secondary", True),
        ("done", None, iface_(n_("Done")), "secondary", True),
    ], align="left", height=28)
    b.collapse_button("collapse", False)
    b.close_button("done")
    return b


def handle_snow_action(card, action, value):
    """Handle interactive Snow tab clicks without bloating ``v30_fluids_card.py``."""
    if action == "snow_preset":
        card.snow_preset = str(value or "ALPINE_POWDER")
        card.open_choice = None
        return True
    if action not in {"snow_setup", "snow_stamp_boot", "snow_refill", "snow_cap", "snow_airborne"}:
        return False
    try:
        import bpy
        from types import SimpleNamespace
        from .ops import apply_snow_env_ops
        scene = bpy.context.scene
        ctx = SimpleNamespace(scene=scene, objects={}, aliases={})
        active = getattr(bpy.context, "active_object", None)
        preset = getattr(card, "snow_preset", "ALPINE_POWDER")
        if action == "snow_setup":
            params = {"operation": "SETUP", "preset": preset}
        elif action == "snow_stamp_boot":
            params = {
                "operation": "STAMP_TRACKS",
                "stamps": [
                    {"kind": "BOOT_RIGHT", "start": [0.0, 0.0, -0.06], "yaw_deg": 15.0},
                    {"kind": "BOOT_LEFT", "start": [-0.22, 0.45, -0.06], "yaw_deg": 12.0},
                ],
                "slump_steps": 2,
            }
        elif action == "snow_refill":
            params = {"operation": "STEP_REFILL", "refill_amount": 0.25}
        elif action == "snow_airborne":
            params = {"operation": "TOGGLE_LAYERS", "layers": {"snowfall": True, "spindrift": True, "ice_halo": True}}
        else:
            params = {
                "operation": "SNOW_CAP",
                "target_objects": [active.name] if active is not None else [],
            }
        res = apply_snow_env_ops(ctx, {"kind": "snow_env_ops", "parameters": params})
        if action == "snow_stamp_boot":
            scene["angelo_snow_tracks_stamped"] = True
        card.status = ("done", iface_("Snow system updated ({op}).", op=res.get("operation", action)), "")
        card.error = ""
    except Exception as exc:  # noqa: BLE001
        card.error = str(exc)
        card.status = None
    return True
