# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live interactive Coupled 6-Group Hair Guide Cage editor inside Stylized Hair card (NO_NUMPY_OK)."""

import json

from ... import studio_card_controls as ctrl
from ...ui_text import iface_, n_
from .guide_cage_spec import (
    GLOBAL_BOUNDS,
    GUIDE_CAGE_GROUP_ORDER,
    GUIDE_CAGE_GROUPS,
    GUIDE_CAGE_PRESETS,
    default_guide_cage_config,
)

GUIDE_CAGE_SECTION = n_("Guide Cage (6-Group Coupled)")
GC_PRESET_FMT = n_("Cage: {preset}")
GC_BUILD = n_("Build Cage")
GC_APPLY = n_("Apply Sliders")
GC_RESET = n_("Reset")
GC_4VIEW = n_("4-View Sheet…")
GC_ALL_VIS = n_("Show All")
GC_AUTO_OVL = n_("Overlap")
GC_ROOTS = n_("Roots")
GC_GHOST = n_("Ghost")
GC_GRP_COL = n_("Colors")
GC_GROUPS_LABEL = n_("Groups & Diagnostics")

GC_PRESET_CHOICES = (
    ("ANIME_BOB", n_("Bob")),
    ("SIDE_SWEPT_BOB", n_("Side-Swept")),
    ("HIME_CUT", n_("Hime")),
    ("LONG_STRAIGHT", n_("Long")),
    ("SHORT_LAYERED", n_("Short")),
    ("WOLF_SHAG", n_("Wolf")),
)

GC_MODE_CHOICES = (
    ("BOTH", n_("Both")),
    ("GUIDES_ONLY", n_("Guides")),
    ("MESH", n_("Mesh")),
)

GC_TAB_CHOICES = (
    ("SHAPE", n_("Shape Sliders")),
    ("GROUPS", n_("Groups & View")),
)

GC_GROUP_SHORT = {
    "BANGS": n_("Bangs"),
    "SIDEBURNS": n_("Sideburns"),
    "SIDE_L1": n_("Side L1"),
    "SIDE_L2": n_("Side L2"),
    "BACK_L1": n_("Back L1"),
    "BACK_L2": n_("Back L2"),
}

# Bounded interactive macro sliders derived directly from GLOBAL_BOUNDS (compact 900px-safe stack)
GC_SLIDERS = (
    ("gc_part_x_mm", "part_x_mm", n_("Crown Part"), 2.0, " mm"),
    ("gc_front_edge_mm", "front_edge_mm", n_("Front Edge"), 1.0, " mm"),
    ("gc_root_lift_pct", "root_lift_pct", n_("Root Lift"), 5.0, "%"),
    ("gc_side_back_length_mm", "side_back_length_mm", n_("Side/Back Len"), 10.0, " mm"),
    ("gc_layer_spacing_mm", "layer_spacing_mm", n_("Layer Space"), 1.0, " mm"),
)

GC_SLIDER_SPECS = {
    skey: (skey, float(GLOBAL_BOUNDS[gkey][0]), float(GLOBAL_BOUNDS[gkey][1]), float(step))
    for skey, gkey, _lbl, step, _unit in GC_SLIDERS
}

GUIDE_CAGE_SCENE_ACTIONS = frozenset({
    "guide_cage_build", "guide_cage_apply", "guide_cage_diag_toggle", "guide_cage_reset",
    "guide_cage_part", "guide_cage_mode", "guide_cage_4view",
    "guide_cage_vis_toggle", "guide_cage_vis_all",
})

GUIDE_CAGE_GROUPS_TAB_CONTROLS = frozenset({
    "guide_cage_vis_toggle", "guide_cage_vis_all", "guide_cage_reset",
    "gc_toggle_overlap", "gc_toggle_roots", "gc_toggle_ghost", "gc_toggle_colors",
})

GUIDE_CAGE_CONTROLS = GUIDE_CAGE_SCENE_ACTIONS | frozenset({
    "toggle_guide_cage", "guide_cage_preset", "guide_cage_tab",
    "gc_toggle_overlap", "gc_toggle_roots", "gc_toggle_ghost", "gc_toggle_colors",
})


def init_card_state(card):
    """Initialize interactive Guide Cage editor state on ``HairCard`` (collapsed by default)."""
    card.gc_saved_state = None
    card.guide_cage_open = False
    card.guide_cage_tab = "SHAPE"
    card.guide_cage_preset = "ANIME_BOB"
    card.guide_cage_mode = "BOTH"
    card.gc_auto_overlap = True
    card.gc_show_roots = False
    card.gc_overlay_baseline = False
    card.gc_group_colors = False
    card.gc_group_vis = {gid: True for gid in GUIDE_CAGE_GROUP_ORDER}
    sync_sliders_to_preset(card, "ANIME_BOB")


def sync_sliders_to_preset(card, preset):
    cfg = default_guide_cage_config(preset)
    gl = cfg["globals"]
    for skey, gkey, _lbl, _step, _u in GC_SLIDERS:
        setattr(card, skey, float(gl[gkey]))


def sync_display_state(card, root):
    """Keep display controls on the selected cage. Preserve unapplied slider edits on the same cage."""
    if root is None:
        card.gc_saved_state = None
        return
    key = (root.session_uid, root.get("angelo_hair_guide_cage_v1"))
    previous = card.gc_saved_state
    if previous and key == previous[:2]:
        return
    try:
        saved = json.loads(key[1])
        cfg = saved["config"]
        groups = {gid: bool(cfg["groups"][gid]["visible"]) for gid in GUIDE_CAGE_GROUP_ORDER}
        sliders = {sk: float(cfg["globals"][gk]) for sk, gk, *_ in GC_SLIDERS}
    except (KeyError, TypeError, ValueError, OverflowError):
        return
    shape = (cfg.get("preset"), sliders)
    if not previous or key[0] != previous[0] or shape != previous[2]:
        for attr, number in sliders.items():
            setattr(card, attr, number)
        if cfg.get("preset") in GUIDE_CAGE_PRESETS:
            card.guide_cage_preset = cfg["preset"]
    card.guide_cage_mode = saved.get("emit_mode", "BOTH")
    card.gc_auto_overlap = bool(cfg.get("auto_overlap_order", True))
    card.gc_show_roots = bool(cfg.get("show_roots", False))
    card.gc_overlay_baseline = bool(cfg.get("overlay_baseline", False))
    card.gc_group_colors = bool(saved.get("use_group_colors", False))
    card.gc_group_vis = groups
    card.gc_saved_state = (*key, shape)


def state_version_tuple(card):
    return (
        card.guide_cage_open, card.guide_cage_tab, card.guide_cage_preset, card.guide_cage_mode,
        card.gc_auto_overlap, card.gc_show_roots, card.gc_overlay_baseline, card.gc_group_colors,
        tuple((gid, card.gc_group_vis.get(gid, True)) for gid in GUIDE_CAGE_GROUP_ORDER),
        tuple(getattr(card, skey, 0.0) for skey, *_ in GC_SLIDERS),
    )


def _preset_label(preset):
    for k, lbl in GC_PRESET_CHOICES:
        if k == preset:
            return iface_(lbl)
    return str(preset)


def build_guide_cage_disclosure(card, b, _state):
    """Compact 2-tab Guide Cage editor (0.0 px collapsed delta; 100% fits 900px viewport)."""
    b.disclosure("toggle_guide_cage", iface_(GUIDE_CAGE_SECTION), card.guide_cage_open, size=12.5)
    if not card.guide_cage_open:
        return
    b.gap(2)
    b.buttons([
        ("guide_cage_preset", None, iface_(GC_PRESET_FMT, preset=_preset_label(card.guide_cage_preset)), "secondary", True),
        ("guide_cage_build", None, iface_(GC_BUILD), "primary", True),
        ("guide_cage_apply", None, iface_(GC_APPLY), "primary", True),
        ("guide_cage_4view", None, iface_(GC_4VIEW), "secondary", True),
    ], align="left", height=24)
    b.gap(2)
    b.segmented("guide_cage_mode", [(k, iface_(lbl)) for k, lbl in GC_MODE_CHOICES], card.guide_cage_mode, width=b.inner)
    b.gap(2)
    b.segmented("guide_cage_tab", [(k, iface_(lbl)) for k, lbl in GC_TAB_CHOICES], card.guide_cage_tab, width=b.inner)
    b.gap(2)
    if card.guide_cage_tab == "SHAPE":
        for skey, gkey, lbl, _step, unit in GC_SLIDERS:
            lo, hi, _df, _u = GLOBAL_BOUNDS[gkey]
            b.slider("slider", skey, iface_(lbl), float(getattr(card, skey, 0.0)), float(lo), float(hi), unit=unit)
            b.gap(1)
    else:
        b.buttons([
            ("guide_cage_vis_toggle", gid, iface_(GC_GROUP_SHORT[gid]),
             "primary" if card.gc_group_vis.get(gid, True) else "secondary", True)
            for gid in ("BANGS", "SIDEBURNS", "SIDE_L1")
        ], align="left", height=24)
        b.gap(2)
        b.buttons([
            ("guide_cage_vis_toggle", gid, iface_(GC_GROUP_SHORT[gid]),
             "primary" if card.gc_group_vis.get(gid, True) else "secondary", True)
            for gid in ("SIDE_L2", "BACK_L1", "BACK_L2")
        ], align="left", height=24)
        b.gap(2)
        b.buttons([
            ("gc_toggle_overlap", None, iface_(GC_AUTO_OVL), "primary" if card.gc_auto_overlap else "secondary", True),
            ("gc_toggle_roots", None, iface_(GC_ROOTS), "primary" if card.gc_show_roots else "secondary", True),
            ("gc_toggle_ghost", None, iface_(GC_GHOST), "primary" if card.gc_overlay_baseline else "secondary", True),
            ("gc_toggle_colors", None, iface_(GC_GRP_COL), "primary" if card.gc_group_colors else "secondary", True),
        ], align="left", height=24)
        b.gap(2)
        b.buttons([
            ("guide_cage_vis_all", None, iface_(GC_ALL_VIS), "secondary", True),
            ("guide_cage_reset", None, iface_(GC_RESET), "secondary", True),
        ], align="left", height=24)
    b.gap(2)


def handle_card_act(card, action, value, host):
    """Consume interactive Guide Cage card events; returns 'scene', 'state', or None."""
    if action == "toggle_guide_cage":
        card.guide_cage_open = not card.guide_cage_open
        return "state"
    if action == "guide_cage_tab" and value in ("SHAPE", "GROUPS"):
        card.guide_cage_tab = str(value)
        return "state"
    if action == "guide_cage_preset":
        keys = [k for k, _ in GC_PRESET_CHOICES]
        nxt = value if value in keys else keys[(keys.index(card.guide_cage_preset) + 1) % len(keys)]
        card.guide_cage_preset = nxt
        card.open_choice = None
        sync_sliders_to_preset(card, nxt)
        return "state"
    if action == "guide_cage_mode" and value in {k for k, _ in GC_MODE_CHOICES}:
        card.guide_cage_mode = str(value)
        card._run_scene_action("guide_cage_mode", value, host)
        return "scene"
    if action in ("gc_toggle_overlap", "gc_toggle_roots", "gc_toggle_ghost", "gc_toggle_colors"):
        attr, param = {
            "gc_toggle_overlap": ("gc_auto_overlap", "auto_overlap_order"),
            "gc_toggle_roots": ("gc_show_roots", "show_roots"),
            "gc_toggle_ghost": ("gc_overlay_baseline", "overlay_baseline"),
            "gc_toggle_colors": ("gc_group_colors", "use_group_colors"),
        }[action]
        setattr(card, attr, not bool(getattr(card, attr, False)))
        card._run_scene_action("guide_cage_diag_toggle", param, host)
        return "scene"
    if action == "guide_cage_reset":
        card.gc_saved_state = None
        sync_sliders_to_preset(card, "ANIME_BOB")
        card.guide_cage_preset = "ANIME_BOB"
        card.gc_group_vis = {gid: True for gid in GUIDE_CAGE_GROUP_ORDER}
        card._run_scene_action("guide_cage_reset", None, host)
        return "scene"
    if action == "guide_cage_vis_toggle" and value in GUIDE_CAGE_GROUPS:
        card.gc_group_vis[value] = not bool(card.gc_group_vis.get(value, True))
        card._run_scene_action("guide_cage_vis_toggle", value, host)
        return "scene"
    if action == "guide_cage_vis_all":
        card.gc_group_vis = {gid: True for gid in GUIDE_CAGE_GROUP_ORDER}
        card._run_scene_action("guide_cage_vis_all", None, host)
        return "scene"
    if ctrl.step_slider(card, action, value, GC_SLIDER_SPECS):
        return "state"
    return None


def collect_card_options(card, action):
    """Build operator options payload from the live Guide Cage card sliders & toggles."""
    opts = {
        "guide_cage_preset": card.guide_cage_preset,
        "group_visibility": dict(card.gc_group_vis),
        "globals": {gkey: float(getattr(card, skey, 0.0)) for skey, gkey, *_ in GC_SLIDERS},
        "action": action,
    }
    if action in ("guide_cage_build", "guide_cage_mode"):
        opts["emit_mode"] = card.guide_cage_mode
    if action == "guide_cage_build":
        opts.update({
            "auto_overlap_order": bool(card.gc_auto_overlap),
            "show_roots": bool(card.gc_show_roots),
            "overlay_baseline": bool(card.gc_overlay_baseline),
            "use_group_colors": bool(card.gc_group_colors),
        })
    return opts
