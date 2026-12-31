# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Multi-Physics card helpers for Two-Way Coupled Airflow, Nozzles & Flow View (NO_NUMPY_OK).

Mounts strictly inside the existing expanded Cloth, Airflow & Bake disclosure on ``V27PhysicsCard``
so collapsed card height delta is strictly 0.0 px in both LTR and RTL.
"""

from ...ui_text import iface_, n_
from .spec import AIRFLOW_CURVE_PRESET_CHOICES, AIRFLOW_PRESET_CHOICES, FLOW_VIEW_MODE_CHOICES

AIRFLOW_SECTION_LABEL = n_("Two-Way Coupled Airflow & Flow View")
AIRFLOW_ENABLE_LABEL = n_("Couple 3D Airflow (Two-Way Air <-> Cloth/Hair)")
AIRFLOW_PRESET_LABEL = n_("Airflow Preset")
AIRFLOW_CURVE_LABEL = n_("Timing Curve")
FLOW_VIEW_MODE_LABEL = n_("Flow View Display")
AIRFLOW_SLICE_AXIS_LABEL = n_("Slice Plane")
AIRFLOW_DOMAIN_BTN = n_("Domain Preview")
AIRFLOW_FLOW_VIEW_BTN = n_("Show Flow")
AIRFLOW_CLEAR_FLOW_BTN = n_("Clear Flow")
AIRFLOW_PLACE_NOZZLE_BTN = n_("Place Nozzle")
AIRFLOW_AIM_NOZZLE_BTN = n_("Aim at Garment")
SIM_PIPELINE_GRAPH_BTN = n_("Open Node Graph")

SLICE_AXIS_CHOICES = (("X", n_("Slice X")), ("Y", n_("Slice Y")), ("Z", n_("Slice Z")))
SLICE_FRAC_CHOICES = (("0.25", n_("25%")), ("0.50", n_("50%")), ("0.75", n_("75%")))

AIRFLOW_CARD_ACTIONS = frozenset({
    "airflow_domain_preview",
    "airflow_bake_flow_view",
    "airflow_clear_flow_view",
    "airflow_place_nozzle",
    "airflow_aim_nozzle",
    "open_sim_pipeline",
})

_AIR_CHOICE_KEYS = ("airflow_preset", "airflow_curve_preset", "flow_view_mode", "flow_slice_axis", "flow_slice_frac")


def init_airflow_card_state(card):
    card.enable_airflow = False
    card.airflow_preset = "HAIR_DRYER"
    card.airflow_curve_preset = "STEADY"
    card.flow_view_mode = "STREAMLINES"
    card.flow_slice_axis = "Y"
    card.flow_slice_frac = "0.50"


def airflow_version_tuple(card):
    return (
        card.enable_airflow,
        card.airflow_preset,
        getattr(card, "airflow_curve_preset", "STEADY"),
        card.flow_view_mode,
        getattr(card, "flow_slice_axis", "Y"),
        getattr(card, "flow_slice_frac", "0.50"),
    )


def airflow_options(card):
    return {
        "enable_airflow": bool(card.enable_airflow),
        "airflow_preset": str(card.airflow_preset),
        "airflow_curve_preset": str(getattr(card, "airflow_curve_preset", "STEADY")),
        "flow_view_mode": str(card.flow_view_mode),
        "flow_slice_axis": str(getattr(card, "flow_slice_axis", "Y")),
        "flow_slice_frac": float(getattr(card, "flow_slice_frac", "0.50") or 0.5),
    }


def handle_airflow_ui_action(card, action, value):
    if action == "toggle_airflow":
        card.enable_airflow = not card.enable_airflow
        if card.enable_airflow and hasattr(card, "enable_tearing"):
            card.enable_tearing = False
        return True
    if action in _AIR_CHOICE_KEYS and value is not None:
        setattr(card, action, str(value))
        card.open_choice = None
        return True
    return False


def build_airflow_controls(card, b, kit, has_mesh, *, snap=None):
    """Render compact coupled airflow, nozzle, slice & Node Graph controls inside an already-open disclosure."""
    b.gap(4)
    b.paragraph(iface_(AIRFLOW_SECTION_LABEL), 11.5, kit.MUTED, leading=1.2)
    role_txt = getattr(snap, "role_summary", "") if snap is not None else ""
    if role_txt:
        b.paragraph(role_txt, 10.5, kit.MUTED, leading=1.15)
    b.toggle("toggle_airflow", None, iface_(AIRFLOW_ENABLE_LABEL), card.enable_airflow)
    if card.enable_airflow:
        b.gap(2)
        b.paragraph(iface_(AIRFLOW_PRESET_LABEL), 11.0, kit.MUTED, leading=1.2)
        b.choice(
            "airflow_preset", [(k, iface_(l)) for k, l in AIRFLOW_PRESET_CHOICES],
            card.airflow_preset, "choice_open",
            open=lambda: not card.fold.folded and card.open_choice == "airflow_preset",
            close_action="choice_close",
        )
        b.gap(2)
        b.paragraph(iface_(AIRFLOW_CURVE_LABEL), 11.0, kit.MUTED, leading=1.2)
        b.choice(
            "airflow_curve_preset", [(k, iface_(l)) for k, l in AIRFLOW_CURVE_PRESET_CHOICES],
            getattr(card, "airflow_curve_preset", "STEADY"), "choice_open",
            open=lambda: not card.fold.folded and card.open_choice == "airflow_curve_preset",
            close_action="choice_close",
        )
        b.gap(2)
        b.paragraph(iface_(FLOW_VIEW_MODE_LABEL), 11.0, kit.MUTED, leading=1.2)
        b.choice(
            "flow_view_mode", [(k, iface_(l)) for k, l in FLOW_VIEW_MODE_CHOICES],
            card.flow_view_mode, "choice_open",
            open=lambda: not card.fold.folded and card.open_choice == "flow_view_mode",
            close_action="choice_close",
        )
        if str(card.flow_view_mode) in ("SLICE_SPEED", "SLICE_PRESSURE", "SLICE_ARROWS"):
            b.gap(2)
            b.paragraph(iface_(AIRFLOW_SLICE_AXIS_LABEL), 11.0, kit.MUTED, leading=1.2)
            b.choice(
                "flow_slice_axis", [(k, iface_(l)) for k, l in SLICE_AXIS_CHOICES],
                getattr(card, "flow_slice_axis", "Y"), "choice_open",
                open=lambda: not card.fold.folded and card.open_choice == "flow_slice_axis",
                close_action="choice_close",
            )
            b.gap(1)
            b.choice(
                "flow_slice_frac", [(k, iface_(l)) for k, l in SLICE_FRAC_CHOICES],
                getattr(card, "flow_slice_frac", "0.50"), "choice_open",
                open=lambda: not card.fold.folded and card.open_choice == "flow_slice_frac",
                close_action="choice_close",
            )
        b.gap(2)
        b.buttons([
            ("airflow_place_nozzle", None, iface_(AIRFLOW_PLACE_NOZZLE_BTN), "secondary", True),
            ("airflow_aim_nozzle", None, iface_(AIRFLOW_AIM_NOZZLE_BTN), "secondary", has_mesh),
        ], align="left", height=24)
        b.gap(2)
        b.buttons([
            ("airflow_domain_preview", None, iface_(AIRFLOW_DOMAIN_BTN), "secondary", True),
            ("airflow_bake_flow_view", None, iface_(AIRFLOW_FLOW_VIEW_BTN), "secondary", True),
            ("airflow_clear_flow_view", None, iface_(AIRFLOW_CLEAR_FLOW_BTN), "secondary", True),
        ], align="left", height=24)
    b.gap(2)
    b.buttons([
        ("open_sim_pipeline", None, iface_(SIM_PIPELINE_GRAPH_BTN), "secondary", True),
    ], align="left", height=24)
