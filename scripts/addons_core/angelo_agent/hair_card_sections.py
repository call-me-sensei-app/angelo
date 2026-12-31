# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Disclosure section builders and pure-Python helpers for ``hair_card`` (zero Blender import at module load)."""

import sys

from . import card_kit as kit
from .studios.hair_salon import card_section as gc_card
from .ui_text import iface_, n_

PANELS_SECTION = n_("Panels, Crown & Inspect")
PANEL_LABEL = n_("Drawing Panel Preset")
PANEL_HINT = n_("Tip: Sketch plan → Add & shape panel (Soft falloff) → Paint strands with Marker → Compile")
ADD_PANEL = n_("Add Drawing Panel")
MAKE_BRAID = n_("Generate Braid")
SKETCH_PLAN = n_("3D Sketch")
SKETCH_FREEHAND = n_("Freehand (T)")
SKETCH_CLEAR = n_("Clear Sketch")
SHAPE_PANEL = n_("Shape Panel")
PANEL_MARKER = n_("Panel Marker")
COMPILE_STRANDS = n_("Compile Strands")
MIGRATE_PART = n_("Migrate Part")
MIGRATE_BLEND = n_("From .blend…")
HEAD_PROXY = n_("Head Proxy")
SKETCH_PRESET_FMT = n_("Sketch: {preset}")
MIGRATE_PRESET_FMT = n_("Part: {preset}")
PROXY_SHAPE_FMT = n_("Proxy: {shape}")

SKETCH_PRESETS = (
    ("ANIME_BOB", n_("Bob")), ("LONG_STRAIGHT", n_("Long")),
    ("TWIN_TAILS", n_("Twins")), ("SHORT_LAYERED", n_("Short")),
)
MIGRATE_PRESETS = (
    ("FLUFFY_TAIL", n_("Tail")), ("TWIN_TAILS", n_("Twins")),
    ("ANIME_BANGS", n_("Bangs")), ("SIDE_BRAID_ACCENT", n_("Braid")),
    ("AHOGE_CREST", n_("Ahoge")),
)
PROXY_SHAPES = (
    ("ANIME_HEAD", n_("Anime")), ("REALISTIC_HEAD", n_("Real")), ("CHIBI_HEAD", n_("Chibi")),
)
PARTING_LABEL = n_("Crown Parting")
ADD_PARTING = n_("Add Parting")
ATTACH_ROOTS = n_("Attach Roots")
INSPECT_LABEL = n_("Inspect Overlay")
CROWN_NORMALS = n_("Crown Normals")
HAIR_OUTLINE = n_("Ink Outline")
PROJ_LABEL = n_("Highlight Projection")

SCULPT_SECTION = n_("Sculpt, Profile & Brushes")
PROFILE_2D_CAPTION = n_("2D Profile (Root → Mid → Tip)")
EDIT_PROFILE = n_("2D Profile Editor…")
CUSTOM_PROFILE_LABEL = n_("9-Shape Profile Preset")
CURVE_BRUSH = n_("Curve Brush")
RELAX_MESH = n_("Relax Topo")
SNAP_SURFACE = n_("Snap Surface")
TOGGLE_LIVE = n_("Live / Bake")
MIRROR_X = n_("Mirror X")
SCISSORS_SPLIT = n_("Scissors")
SPLIT_END_Y = n_("Split End (Y)")
MERGE_TRUNKS = n_("Merge Trunks")
FILL_GAP = n_("Fill Gap")
ADD_CURL = n_("Curl")
ADD_NOISE = n_("Noise")
CLEAR_EXTRAS = n_("Clear Extras")
SMOOTH_GUIDES = n_("Smooth")
OPTIMIZE_GUIDES = n_("Optimize")
EDGES_TO_CURVES = n_("Edges → Curves")

PIPELINE_SECTION = n_("Production Pipeline (UV · Bake · Rig · Fit)")
STRIP_UV = n_("Strip UV")
FLOW_CHECKER = n_("Flow Check")
OPT_STRANDS = n_("Opt Strands")
RHYTHM_LMS = n_("L/M/S Rhythm")
SILHOUETTE_SPLIT = n_("2-Pane Silh")
MULTIVIEW_TRACE = n_("Multi-View Trace")
TAG_TRACE_VIEW = n_("Tag View")
TURNAROUND_SPLIT = n_("Turnaround 2-Pane")
TURNAROUND_NEXT = n_("Next Angle")
TURNAROUND_EXPORT = n_("Export Sheet…")
BAKE_TEX_V2 = n_("Bake Tex v2")
COLORWAY_NEXT = n_("Colorway")
HM_GEN_ALL = n_("HM Generate")
HM_NORMALS = n_("HM Normals")
HM_LIGHT = n_("HM Light")
AUTO_RIG_HAIR = n_("Auto-Rig")
SWAY_TEST = n_("Sway Test")
REFIT_HEAD = n_("Refit Head")
CUSTOM_KEYS = n_("Custom Keys")
VRCHAT_EXPORT = n_("VRChat Pack")
SALON_COMPILE = n_("Salon Updo")
SALON_PATCH = n_("Loosen Braid")
SALON_DYE = n_("Zone Dye")
GUIDE_CAGE_PRESETS = gc_card.GC_PRESET_CHOICES

CUSTOM_PROFILES = (
    ("DIAMOND", n_("Diamond")), ("CRESCENT", n_("Crescent")), ("FLAT_RIBBON", n_("Ribbon")),
    ("OVAL", n_("Oval")), ("TRIANGLE", n_("Triangle")), ("TRAPEZOID", n_("Trapezoid")),
    ("HALF_CIRCLE", n_("Half Circle")), ("STAR", n_("Star")), ("WING", n_("Wing")),
)
PARTING_STYLES = (
    ("CENTER", n_("Center")), ("LEFT_SIDE", n_("Left")),
    ("RIGHT_SIDE", n_("Right")), ("WHORL", n_("Whorl")),
)
INSPECT_MODES = (
    ("OFF", n_("Off")), ("TOPOLOGY", n_("Topo")),
    ("NORMALS", n_("Normals")), ("LAYERS", n_("Layers")), ("UV_FLOW", n_("UV")),
)
PROJECTION_MODES = (("UV", n_("UV Map")), ("HEAD_DOME", n_("Head Dome")))


def make_profile_painter(profile_root, profile_tip=None):
    """Lazy GPU thumbnail painter so ``hair_card`` never imports ``bpy`` or ``gpu`` at module load."""
    def _paint(rect):
        from . import hair_profile_editor as prof_ed
        prof_ed.draw_profile_thumbnail(rect, profile_root, profile_tip=profile_tip)
    return _paint


def _label(b, label):
    b.paragraph(iface_(label), 11.5, kit.MUTED, x=b.pad + 2 * b.s, leading=1.3)
    b.gap(2)


def _short_label(items, key):
    for k, lbl in items:
        if k == key:
            return iface_(lbl)
    return iface_(items[0][1])


def cycle_choice(items, current, value=None):
    keys = [k for k, _ in items]
    return value if value in keys else keys[(keys.index(current) + 1) % len(keys)]


def build_panels_disclosure(card, b, state, panel_presets):
    b.disclosure("toggle_panels", iface_(PANELS_SECTION), card.panels_open)
    if not card.panels_open:
        return
    b.gap(4)
    _label(b, PANEL_LABEL)
    b.choice("panel_preset", [(k, iface_(lbl)) for k, lbl in panel_presets], card.panel_preset,
             "choice_open", open=lambda: not card.fold.folded and card.open_choice == "panel_preset",
             close_action="choice_close")
    b.gap(3)
    b.buttons([
        ("add_panel", None, iface_(ADD_PANEL), "secondary", True),
        ("make_braid", None, iface_(MAKE_BRAID), "secondary", True),
    ], align="left", height=26)
    b.gap(2)
    b.buttons([
        ("hair_panel_sculpt", None, iface_(SHAPE_PANEL), "secondary", True),
        ("hair_panel_marker", None, iface_(PANEL_MARKER), "secondary", True),
        ("hair_panel_compile", None, iface_(COMPILE_STRANDS), "secondary", True),
    ], align="left", height=26)
    b.gap(2)
    b.buttons([
        ("hair_sketch_plan", None, iface_(SKETCH_PLAN), "secondary", True),
        ("hair_sketch_draw", None, iface_(SKETCH_FREEHAND), "secondary", True),
        ("hair_sketch_clear", None, iface_(SKETCH_CLEAR), "secondary", True),
    ], align="left", height=25)
    b.gap(2)
    b.buttons([
        ("sketch_preset", None, iface_(SKETCH_PRESET_FMT, preset=_short_label(SKETCH_PRESETS, card.sketch_preset)), "secondary", True),
        ("migrate_preset", None, iface_(MIGRATE_PRESET_FMT, preset=_short_label(MIGRATE_PRESETS, card.migrate_preset)), "secondary", True),
        ("proxy_shape", None, iface_(PROXY_SHAPE_FMT, shape=_short_label(PROXY_SHAPES, card.proxy_shape)), "secondary", True),
    ], align="left", height=24)
    b.gap(2)
    b.buttons([
        ("hair_migrate_part", None, iface_(MIGRATE_PART), "secondary", True),
        ("hair_migrate_blend", None, iface_(MIGRATE_BLEND), "secondary", True),
        ("hair_head_proxy", None, iface_(HEAD_PROXY), "secondary", True),
    ], align="left", height=25)
    b.gap(4)
    _label(b, PARTING_LABEL)
    b.segmented("parting_style", [(k, iface_(lbl)) for k, lbl in PARTING_STYLES], card.parting_style, width=b.inner)
    b.gap(3)
    b.buttons([
        ("crown_parting", None, iface_(ADD_PARTING), "secondary", True),
        ("attach_parting", None, iface_(ATTACH_ROOTS), "secondary", state.curve_count > 0),
    ], align="left", height=26)
    b.gap(4)
    _label(b, INSPECT_LABEL)
    b.segmented("inspect_mode", [(k, iface_(lbl)) for k, lbl in INSPECT_MODES], state.inspect_mode, width=b.inner)
    b.gap(3)
    b.buttons([
        ("crown_normals", None, iface_(CROWN_NORMALS), "secondary", state.has_walls),
        ("hair_outline", None, iface_(HAIR_OUTLINE), "secondary", state.has_walls),
    ], align="left", height=26)
    b.gap(4)
    _label(b, PROJ_LABEL)
    b.segmented("projection_mode", [(k, iface_(lbl)) for k, lbl in PROJECTION_MODES], card.projection_mode, width=b.inner)
    b.gap(3)


def build_sculpt_disclosure(card, b, state):
    b.disclosure("toggle_sculpt", iface_(SCULPT_SECTION), card.sculpt_open)
    if not card.sculpt_open:
        return
    b.gap(4)
    # Visual 2D Profile live GPU thumbnail + floating 3-stage Canvas Editor trigger
    thumb_sz = 52 * b.s
    row_top = b.y
    prof_root = state.active_profile_root or card.custom_profile or card.profile
    b.items.append(("paint", make_profile_painter(prof_root, state.active_profile_tip),
                    b.pad, row_top, thumb_sz, thumb_sz))
    b.hits.append((b.pad, row_top, thumb_sz, thumb_sz, "edit_profile", None))
    rx = b.pad + thumb_sz + 10 * b.s
    rw = max(80 * b.s, b.inner - thumb_sz - 10 * b.s)
    b.items.append(("text", iface_(PROFILE_2D_CAPTION), rx, row_top + 2 * b.s, 11.5 * b.s, 16 * b.s, kit.MUTED, False))
    btn_y, btn_h = row_top + 22 * b.s, 30 * b.s
    b.items.append(("button", rx, btn_y, rw, btn_h, iface_(EDIT_PROFILE), "secondary",
                    "edit_profile", None, True, 12.5 * b.s))
    b.hits.append((rx, btn_y, rw, btn_h, "edit_profile", None))
    b.focus.append(("edit_profile", None))
    b.y = row_top + thumb_sz + 5 * b.s

    _label(b, CUSTOM_PROFILE_LABEL)
    b.choice("custom_profile", [(k, iface_(lbl)) for k, lbl in CUSTOM_PROFILES], card.custom_profile,
             "choice_open", open=lambda: not card.fold.folded and card.open_choice == "custom_profile",
             close_action="choice_close")
    b.gap(4)
    has_any = state.has_walls or state.curve_count > 0
    b.buttons([
        ("curve_brush", None, iface_(CURVE_BRUSH), "secondary", state.has_walls or state.has_meshes),
        ("relax_mesh", None, iface_(RELAX_MESH), "secondary", state.has_walls or state.has_meshes),
        ("snap_surface", None, iface_(SNAP_SURFACE), "secondary", state.has_walls or state.has_meshes),
    ], align="left", height=30)
    b.gap(3)
    b.buttons([
        ("toggle_live", None, iface_(TOGGLE_LIVE), "secondary", state.has_walls),
        ("mirror_hair", None, iface_(MIRROR_X), "secondary", has_any),
        ("scissors_split", None, iface_(SCISSORS_SPLIT), "secondary", has_any),
    ], align="left", height=30)
    b.gap(3)
    b.buttons([
        ("branch_split", None, iface_(SPLIT_END_Y), "secondary", state.curve_count > 0),
        ("merge_trunks", None, iface_(MERGE_TRUNKS), "secondary", state.has_curves),
        ("fill_gap", None, iface_(FILL_GAP), "secondary", state.wall_count >= 2),
    ], align="left", height=30)
    b.gap(3)
    b.buttons([
        ("add_curl", None, iface_(ADD_CURL), "secondary", has_any),
        ("add_noise", None, iface_(ADD_NOISE), "secondary", has_any),
        ("clear_extras", None, iface_(CLEAR_EXTRAS), "secondary", state.has_walls),
    ], align="left", height=30)
    b.gap(3)
    b.buttons([
        ("smooth_guides", None, iface_(SMOOTH_GUIDES), "secondary", state.curve_count > 0),
        ("optimize_guides", None, iface_(OPTIMIZE_GUIDES), "secondary", state.curve_count > 0),
        ("edges_to_curves", None, iface_(EDGES_TO_CURVES), "secondary", state.has_meshes),
    ], align="left", height=30)
    b.gap(4)


def build_pipeline_v330_disclosure(card, b, state):
    """Collapsible v3.3.0 end-to-end hair production tools (Guide Cage, Strip UV, Bake v2, Auto-Rig, VRChat)."""
    b.disclosure("toggle_pipeline", iface_(PIPELINE_SECTION), card.pipeline_open)
    if not card.pipeline_open:
        return
    b.gap(4)
    gc_card.build_guide_cage_disclosure(card, b, state)
    b.gap(3)
    has_mesh = state.has_meshes or state.has_walls
    b.buttons([
        ("hair_strip_uv", None, iface_(STRIP_UV), "secondary", has_mesh),
        ("hair_flow_checker", None, iface_(FLOW_CHECKER), "secondary", has_mesh),
        ("hair_optimize_strands", None, iface_(OPT_STRANDS), "secondary", has_mesh),
    ], align="left", height=30)
    b.gap(3)
    b.buttons([
        ("hair_rhythm_vary", None, iface_(RHYTHM_LMS), "secondary", has_mesh),
        ("hair_silhouette_split", None, iface_(SILHOUETTE_SPLIT), "secondary", True),
        ("hair_texture_studio_bake", None, iface_(BAKE_TEX_V2), "secondary", has_mesh),
    ], align="left", height=30)
    b.gap(3)
    b.buttons([
        ("hair_hm_generate_all", None, iface_(HM_GEN_ALL), "secondary", has_mesh),
        ("hair_hm_normals", None, iface_(HM_NORMALS), "secondary", has_mesh),
        ("hair_hm_light_gizmo", None, iface_(HM_LIGHT), "secondary", has_mesh),
    ], align="left", height=30)
    b.gap(3)
    b.buttons([
        ("hair_colorway_cycle", None, iface_(COLORWAY_NEXT), "secondary", has_mesh),
        ("hair_physics_rig", None, iface_(AUTO_RIG_HAIR), "secondary", has_mesh),
        ("hair_sway_test", None, iface_(SWAY_TEST), "secondary", True),
    ], align="left", height=30)
    b.gap(3)
    b.buttons([
        ("hair_tag_trace_view", None, iface_(TAG_TRACE_VIEW), "secondary", state.curve_count > 0),
        ("hair_multiview_trace", None, iface_(MULTIVIEW_TRACE), "secondary", state.has_curves),
        ("hair_turnaround_export", None, iface_(TURNAROUND_EXPORT), "secondary", has_mesh),
    ], align="left", height=30)
    b.gap(3)
    b.buttons([
        ("hair_turnaround_split", None, iface_(TURNAROUND_SPLIT), "secondary", True),
        ("hair_turnaround_next", None, iface_(TURNAROUND_NEXT), "secondary", True),
    ], align="left", height=30)
    b.gap(3)
    b.buttons([
        ("hair_refit_avatar", None, iface_(REFIT_HEAD), "secondary", has_mesh),
        ("hair_custom_shapekeys", None, iface_(CUSTOM_KEYS), "secondary", has_mesh),
        ("hair_vrchat_export", None, iface_(VRCHAT_EXPORT), "secondary", has_mesh),
    ], align="left", height=30)
    b.gap(3)
    b.buttons([
        ("salon_compile", None, iface_(SALON_COMPILE), "secondary", True),
        ("salon_patch", None, iface_(SALON_PATCH), "secondary", True),
        ("salon_apply_dye", None, iface_(SALON_DYE), "secondary", True),
    ], align="left", height=28)
    b.gap(4)


def apply_trace_guide(card, preset, host):
    """Toggle the non-destructive 3D Hair Trace Guide overlay without importing Blender at module load."""
    setter = getattr(card.source, "set_trace_guide", None)
    if callable(setter):
        setter(preset, host)
        return
    if "bpy" not in sys.modules:
        return
    import contextlib
    import bpy
    from . import card_scene
    window, scene, layer = card_scene.scene_and_layer(card, getattr(card.source, "scope", None), host)
    override = {k: v for k, v in (("window", window), ("scene", scene), ("view_layer", layer)) if v is not None}
    ctx = bpy.context.temp_override(**override) if override else contextlib.nullcontext()
    try:
        with ctx:
            bpy.ops.angelo.learn_hair_guide("EXEC_DEFAULT", preset=preset)
    except (AttributeError, RuntimeError):
        pass
