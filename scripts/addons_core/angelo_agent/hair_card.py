# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Stylized Hair card (``card_host``): non-modal corner card over the 3D view.

Provides one-click access to Angelo's Native Stylized Hair Toolkit: interactive multi-mode
guide curve & Curve Brush viewport studio, live 2D Profile preview + floating 3-stage Profile
Canvas Editor, Edit-Mode / Shape-Key mesh brushes (with Connected-Island Auto-Masking),
Drawing Panels, Crown Parting, non-destructive Topology/Normals/Layers/UV Inspection Overlay,
Pose Lock, link-based braids, and EEVEE Next / Cycles Anime Hair Highlight shaders.
Imports no Blender or NumPy so layout and LTR/RTL behavior stay host-tested.
"""

from dataclasses import dataclass
import sys

from . import card_fold, card_keep_clear as keep, card_kit as kit, hair_card_sections as sections
from .hair_sculpt_spec import HAIR_COLOR_PALETTE
from .studios.hair_salon import card_section as gc_card
from .ui_text import iface_, is_rtl, join, list_join, language, n_

KIND = "stylized_hair"
WIDTH = 400
SHOWN_NAMES = 3
SESSION = {"collapsed": None, "anchor": None}

TITLE = n_("Stylized Hair")
NO_TARGET = n_("Select a head mesh, hair wall or guide curves")
GUIDES_SECTION = n_("Guide Curves & Hair Walls")
ONE_CURVE_HINT = n_("Draw one more guide curve to bridge a wall")
DRAW_GUIDES = n_("Draw Hair Guides")
BRIDGE_WALL = n_("Bridge Curves (F)")
THICKEN_WALL = n_("Thicken Wall (E)")
TRACE_GUIDE_LABEL = n_("Trace Guide")
PANELS_SECTION = sections.PANELS_SECTION
SCULPT_SECTION = sections.SCULPT_SECTION
POSE_SECTION = n_("Pose Lock")
POSE_LOCKED_FMT = n_("Locked on {armature}")
POSE_UNLOCKED = n_("Pose rig, lock here, author hair, then Bake to Rest")
LOCK_POSE = n_("Lock Pose")
BAKE_REST = n_("Bake to Rest")
CLEAR_LOCK = n_("Clear Lock")
HIGHLIGHT_SECTION = n_("Anime Hair Highlight")
HAIR_COLOR_LABEL = n_("Base Hair Color")
HIGHLIGHT_LABEL = n_("Highlight Preset")
APPLY_HIGHLIGHT = n_("Apply Highlight")
PAINT_TEXTURE = n_("Hair Texture")
DONE = n_("Done")

PROFILES = (
    ("DIAMOND", n_("Diamond")), ("CRESCENT", n_("Crescent")),
    ("FLAT_RIBBON", n_("Ribbon")), ("OVAL", n_("Oval")),
)
TRACE_GUIDES = (
    ("FRONT_BANGS", n_("Bangs")), ("SIDE_LOCKS", n_("Sides")),
    ("BACK_LAYER", n_("Back")), ("BRAID_PATH", n_("Braid")), ("OFF", n_("Off")),
)
SWATCH_ROW_1 = (
    ("MIDNIGHT", n_("Midnight"), HAIR_COLOR_PALETTE["MIDNIGHT"]),
    ("INK", n_("Ink"), HAIR_COLOR_PALETTE["INK"]),
    ("CHESTNUT", n_("Chestnut"), HAIR_COLOR_PALETTE["CHESTNUT"]),
)
SWATCH_ROW_2 = (
    ("BLONDE", n_("Blonde"), HAIR_COLOR_PALETTE["BLONDE"]),
    ("ROSE", n_("Rose"), HAIR_COLOR_PALETTE["ROSE"]),
    ("SILVER", n_("Silver"), HAIR_COLOR_PALETTE["SILVER"]),
)
PANEL_PRESETS = (
    ("FRONT_BANGS", n_("Front Bangs")), ("SIDE_LOCKS", n_("Side Locks")),
    ("BACK_SHELL", n_("Back Shell")), ("CROWN_CAP", n_("Crown Cap")),
    ("LAYER_SHELL", n_("Layer Shell")), ("FREE_RIBBON", n_("Free Ribbon")),
)
HIGHLIGHT_PRESETS = (
    ("SOFT_RING", n_("Soft Ring")), ("CRISP_COMB", n_("Crisp Comb")),
    ("DOUBLE_HALO", n_("Double Halo")), ("SILKY_GLOW", n_("Silky Glow")),
    ("TOUMEIKAN_POM", n_("Translucent POM")),
)
WARN_KIND, ERROR_KIND, SUCCESS_KIND = "warn", "error", "success"   # i18n: ui_kit_status notice kinds, never shown


def target_summary(names):
    if not names:
        return iface_(NO_TARGET)
    shown = list(names[:SHOWN_NAMES]) + (["…"] if len(names) > SHOWN_NAMES else [])
    return list_join(shown)


def place_at(builder, region_w, region_h, anchor):
    """Place the card where dragged: ``anchor`` is ``(left_x, dist_from_top)`` in region pixels."""
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    """Live scene state shown by the Stylized Hair card."""

    names: tuple = ()
    curve_count: int = 0
    mesh_count: int = 0
    wall_count: int = 0
    character_only: bool = False
    pose_locked: bool = False
    pose_armature: str = ""
    bakeable_count: int = -1
    keep_clear: tuple = keep.NOTHING   # card_keep_clear.view_screen: rects to keep clear, never a bpy Screen
    live_wall: bool = False
    mirror_on: bool = False
    total_tris: int = 0
    active_profile_root: object = None
    active_profile_tip: object = None
    inspect_mode: str = "OFF"

    @property
    def has_curves(self):
        return self.curve_count >= 2

    @property
    def has_meshes(self):
        return self.mesh_count > 0

    @property
    def has_walls(self):
        return self.wall_count > 0 or (self.mesh_count > 0 and not self.character_only)

    @property
    def has_bakeable(self):
        return (self.bakeable_count > 0) if self.bakeable_count >= 0 else (self.has_walls or self.curve_count > 0)


class HairCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "draw_guides", "bridge_wall", "thicken_wall", "add_panel", "make_braid",
        "pose_lock", "pose_bake_rest", "pose_unlock", "apply_highlight", "hair_texture",
        "edit_profile", "apply_custom_profile", "curve_brush", "relax_mesh", "snap_surface",
        "toggle_live", "mirror_hair", "scissors_split", "branch_split", "merge_trunks", "fill_gap",
        "add_curl", "add_noise", "clear_extras", "crown_parting", "attach_parting",
        "smooth_guides", "optimize_guides", "edges_to_curves",
        "inspect_mode", "crown_normals", "hair_outline",
        "hair_strip_uv", "hair_flow_checker", "hair_optimize_strands", "hair_rhythm_vary",
        "hair_silhouette_split", "hair_texture_studio_bake", "hair_colorway_cycle",
        "hair_hm_generate_all", "hair_hm_normals", "hair_hm_light_gizmo",
        "hair_physics_rig", "hair_sway_test", "hair_refit_avatar", "hair_custom_shapekeys",
        "hair_vrchat_export", "hair_tag_trace_view", "hair_multiview_trace",
        "hair_turnaround_split", "hair_turnaround_next", "hair_turnaround_export",
        "hair_sketch_plan", "hair_sketch_draw", "hair_sketch_clear",
        "hair_panel_sculpt", "hair_panel_marker", "hair_panel_compile",
        "hair_migrate_part", "hair_migrate_blend", "hair_head_proxy",
        "salon_compile", "salon_patch", "salon_apply_dye",
    }) | gc_card.GUIDE_CAGE_SCENE_ACTIONS

    _PANEL_ACTIONS = frozenset({
        "panel_preset", "add_panel", "make_braid",
        "hair_panel_sculpt", "hair_panel_marker", "hair_panel_compile",
        "hair_sketch_plan", "hair_sketch_draw", "hair_sketch_clear", "sketch_preset",
        "hair_migrate_part", "hair_migrate_blend", "migrate_preset",
        "hair_head_proxy", "proxy_shape",
        "parting_style", "crown_parting", "attach_parting",
        "inspect_mode", "crown_normals", "hair_outline", "projection_mode",
    })
    _SCULPT_ACTIONS = frozenset({
        "edit_profile", "custom_profile", "curve_brush", "relax_mesh", "snap_surface",
        "toggle_live", "mirror_hair", "scissors_split", "branch_split", "merge_trunks",
        "fill_gap", "add_curl", "add_noise", "clear_extras", "smooth_guides",
        "optimize_guides", "edges_to_curves",
    })
    _PIPELINE_ACTIONS = frozenset({
        "hair_strip_uv", "hair_flow_checker", "hair_optimize_strands", "hair_rhythm_vary",
        "hair_silhouette_split", "hair_texture_studio_bake", "hair_colorway_cycle",
        "hair_hm_generate_all", "hair_hm_normals", "hair_hm_light_gizmo",
        "hair_physics_rig", "hair_sway_test", "hair_refit_avatar", "hair_custom_shapekeys",
        "hair_vrchat_export", "hair_tag_trace_view", "hair_multiview_trace",
        "hair_turnaround_split", "hair_turnaround_next", "hair_turnaround_export",
        "salon_compile", "salon_patch", "salon_apply_dye",
    }) | gc_card.GUIDE_CAGE_CONTROLS
    _POSE_ACTIONS = frozenset({"pose_lock", "pose_bake_rest", "pose_unlock"})

    def __init__(self, source):
        self.source = source
        self.profile = "DIAMOND"
        self.custom_profile = "DIAMOND"
        self.trace_guide = "OFF"
        self.parting_style = "CENTER"
        self.projection_mode = "UV"
        self.hair_color = "MIDNIGHT"
        self.panel_preset = "FRONT_BANGS"
        self.sketch_preset, self.migrate_preset = "ANIME_BOB", "FLUFFY_TAIL"
        self.proxy_shape = "ANIME_HEAD"
        gc_card.init_card_state(self)
        self.highlight_preset = "CRISP_COMB"
        self.panels_open = False
        self.sculpt_open = False
        self.pipeline_open = False
        self.pose_open = False
        self.open_choice = None
        self.status = None   # (notice kind, title, body): card kit status contract
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.region_h = 0
        self.screen = keep.NOTHING

    def _current_trace_guide(self):
        if "bpy" in sys.modules:
            guide_mod = sys.modules.get(__package__ + ".learn_viewport_guide")
            if guide_mod is not None:
                active = guide_mod.active_preset()
                return active if active in {k for k, _ in TRACE_GUIDES} else "OFF"
        return self.trace_guide

    def version(self):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        return (
            state.names, state.curve_count, state.mesh_count, state.wall_count, state.character_only,
            state.pose_locked, state.pose_armature, state.bakeable_count, state.keep_clear,
            state.live_wall, state.mirror_on, state.total_tris, state.inspect_mode,
            self.profile, self.custom_profile, self.parting_style, self.projection_mode,
            self._current_trace_guide(), self.hair_color, self.panel_preset, gc_card.state_version_tuple(self),
            self.sketch_preset, self.migrate_preset, self.proxy_shape, self.highlight_preset,
            self.panels_open, self.sculpt_open, self.pipeline_open, self.pose_open, self.open_choice,
            self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def reveal_control(self, action, value=None):
        """Expand the card and owning disclosure so ``action`` is visible for Coach spotlighting."""
        changed = False
        if self.fold.folded:
            self.fold.folded = False
            SESSION["collapsed"] = False
            changed = True
        if action in self._PANEL_ACTIONS and not self.panels_open:
            self.panels_open = True
            changed = True
        elif action in self._SCULPT_ACTIONS and not self.sculpt_open:
            self.sculpt_open = True
            changed = True
        elif action in self._PIPELINE_ACTIONS:
            if not self.pipeline_open:
                self.pipeline_open, changed = True, True
            if action in gc_card.GUIDE_CAGE_CONTROLS:
                if not self.guide_cage_open:
                    self.guide_cage_open, changed = True, True
                want_tab = "GROUPS" if action in gc_card.GUIDE_CAGE_GROUPS_TAB_CONTROLS else "SHAPE"
                if self.guide_cage_tab != want_tab:
                    self.guide_cage_tab, changed = want_tab, True
        elif action in self._POSE_ACTIONS and not self.pose_open:
            self.pose_open, changed = True, True
        if changed:
            self._version += 1
        return True

    def drag(self, x, top):
        """Dragged by its title bar: remember position relative to top-left for this session."""
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        """Return to automatic corner placement when moved to a different viewport area."""
        SESSION["anchor"] = None

    def layout(self, view, region_w, region_h, scale, ui):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        self.region_h = region_h
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, state, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, state):
        parts = [iface_(TITLE)]
        if state.pose_locked and state.pose_armature:
            parts.append(iface_(POSE_LOCKED_FMT, armature=state.pose_armature))
        elif state.names:
            parts.append(state.names[0])
        b.heading(join(parts, card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=12)
        if folded:
            return self._folded(b, state)
        top = b.y
        b.icon("stylized_hair", b.pad, b.y, 36)
        text_x = b.pad + 46 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=room, leading=1.2)
        b.header_bottom = max(b.y, top + 36 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        summary = target_summary(state.names)
        if state.total_tris > 0 and len(summary) < 22:
            tags = [summary, f"{state.total_tris:,} tris"]
            if state.live_wall:
                tags.append(iface_(n_("Live")))
            summary = join(tags, " · ")
        b.paragraph(summary, 12, kit.MUTED, x=text_x, width=room, leading=1.3)
        b.y = max(b.y, top + 36 * b.s) + 4 * b.s

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(6)
        elif self.status:
            kind, title, body = self.status   # Named parts: the translation scanner reads each one.
            b.notice(kind, title, body)
            b.gap(6)

        _section_label(b, GUIDES_SECTION)
        b.segmented("profile", [(k, iface_(lbl)) for k, lbl in PROFILES], self.profile, width=b.inner)
        b.gap(5)
        b.buttons([
            ("draw_guides", None, iface_(DRAW_GUIDES), "primary", True),
            ("bridge_wall", None, iface_(BRIDGE_WALL), "secondary", state.has_curves),
            ("thicken_wall", None, iface_(THICKEN_WALL), "secondary", state.has_walls),
        ], align="left", height=32)
        if state.curve_count == 1:
            b.gap(3)
            b.paragraph(iface_(ONE_CURVE_HINT), 12, kit.MUTED, x=b.pad + 2 * b.s)
        b.gap(5)
        guide_segs = [(k, iface_(lbl)) for k, lbl in TRACE_GUIDES]
        guide_lbl = iface_(TRACE_GUIDE_LABEL)
        lbl_w = b.measure(guide_lbl, 12 * b.s) + 10 * b.s
        seg_room = b.inner - lbl_w
        if seg_room >= 200 * b.s and b.segments_fit(guide_segs, width=seg_room):
            row_top = b.y
            b.items.append(("text", guide_lbl, b.pad + 2 * b.s, row_top + 8 * b.s, 12 * b.s, 18 * b.s, kit.MUTED, False))
            b.segmented("trace_guide", guide_segs, self._current_trace_guide(), width=seg_room, x=b.pad + lbl_w)
        else:
            _label(b, TRACE_GUIDE_LABEL)
            b.segmented("trace_guide", guide_segs, self._current_trace_guide(), width=b.inner)
        b.gap(3)
        b.rule()
        b.gap(2)

        sections.build_panels_disclosure(self, b, state, PANEL_PRESETS)
        sections.build_sculpt_disclosure(self, b, state)
        sections.build_pipeline_v330_disclosure(self, b, state)

        pose_expanded = self.pose_open or state.pose_locked
        b.disclosure("toggle_pose", iface_(POSE_SECTION), pose_expanded)
        if pose_expanded:
            b.gap(4)
            pose_line = (iface_(POSE_LOCKED_FMT, armature=state.pose_armature)
                         if state.pose_locked and state.pose_armature else iface_(POSE_UNLOCKED))
            b.paragraph(pose_line, 12, kit.MUTED, x=b.pad + 2 * b.s)
            b.gap(5)
            if state.pose_locked:
                b.buttons([
                    ("pose_bake_rest", None, iface_(BAKE_REST), "secondary", state.has_bakeable),
                    ("pose_unlock", None, iface_(CLEAR_LOCK), "secondary", True),
                ], align="left", height=32)
            else:
                b.buttons([("pose_lock", None, iface_(LOCK_POSE), "secondary", True)], align="left", height=32)
            b.gap(4)

        b.gap(1)
        b.rule()
        b.gap(2)

        _section_label(b, HIGHLIGHT_SECTION)
        _label(b, HAIR_COLOR_LABEL)
        b.segmented("hair_color", [(k, iface_(lbl), rgba) for k, lbl, rgba in SWATCH_ROW_1],
                    self.hair_color, width=b.inner)
        b.gap(2)
        b.segmented("hair_color", [(k, iface_(lbl), rgba) for k, lbl, rgba in SWATCH_ROW_2],
                    self.hair_color, width=b.inner)
        b.gap(3)
        _label(b, HIGHLIGHT_LABEL)
        b.choice("highlight_preset", [(k, iface_(lbl)) for k, lbl in HIGHLIGHT_PRESETS], self.highlight_preset,
                 "choice_open", open=lambda: not self.fold.folded and self.open_choice == "highlight_preset",
                 close_action="choice_close")
        b.gap(16)
        b.buttons(
            [("done", None, iface_(DONE), "secondary", True)],
            left=[("apply_highlight", None, iface_(APPLY_HIGHLIGHT), "secondary", state.has_walls),
                  ("hair_texture", None, iface_(PAINT_TEXTURE), "secondary", state.has_meshes)],
            height=32,
        )
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
            self._version += 1
            host.redraw()
            return
        if action == "toggle_panels":
            self.panels_open = not self.panels_open
            if not self.panels_open and self.open_choice == "panel_preset":
                self.open_choice = None
        elif action == "toggle_sculpt":
            self.sculpt_open = not self.sculpt_open
            if not self.sculpt_open and self.open_choice == "custom_profile":
                self.open_choice = None
        elif action == "toggle_pipeline":
            self.pipeline_open = not self.pipeline_open
        elif action == "toggle_pose":
            self.pose_open = not self.pose_open
        elif action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
        elif action == "choice_close":
            if value is None or self.open_choice == value:
                self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "profile":
            self.profile, self.custom_profile, self.open_choice = value, value, None
        elif action == "custom_profile":
            self.custom_profile, self.open_choice = value, None
            if value in {k for k, _ in PROFILES}:
                self.profile = value
            self._run_scene_action("apply_custom_profile", value, host)
            return
        elif action == "parting_style":
            self.parting_style, self.open_choice = value, None
        elif action == "projection_mode":
            self.projection_mode, self.open_choice = value, None
        elif action == "trace_guide":
            self.trace_guide, self.open_choice, self.error = value, None, ""
            sections.apply_trace_guide(self, value, host)
        elif action == "hair_color":
            self.hair_color, self.open_choice = value, None
        elif action == "panel_preset":
            self.panel_preset, self.open_choice = value, None
        elif action == "sketch_preset":
            self.sketch_preset, self.open_choice = sections.cycle_choice(sections.SKETCH_PRESETS, self.sketch_preset, value), None
        elif action == "migrate_preset":
            self.migrate_preset, self.open_choice = sections.cycle_choice(sections.MIGRATE_PRESETS, self.migrate_preset, value), None
        elif action == "proxy_shape":
            self.proxy_shape, self.open_choice = sections.cycle_choice(sections.PROXY_SHAPES, self.proxy_shape, value), None
        elif (gc_res := gc_card.handle_card_act(self, action, value, host)) is not None:
            if gc_res == "scene":
                return
        elif action == "highlight_preset":
            self.highlight_preset, self.open_choice = value, None
        elif action in self.scene_actions:
            self._run_scene_action(action, value, host)
            return
        self._version += 1
        host.redraw()

    def _run_scene_action(self, action, value, host):
        self.open_choice = None
        self.error = ""
        options = {"profile": self.profile, "hair_color": self.hair_color, "panel_preset": self.panel_preset, "highlight_preset": self.highlight_preset}
        if action in ("hair_sketch_plan", "hair_sketch_draw"):
            options["sketch_preset"] = self.sketch_preset
        if action == "hair_migrate_part":
            options["migrate_preset"] = self.migrate_preset
        if action == "hair_head_proxy":
            options["proxy_shape"] = self.proxy_shape
        if action in gc_card.GUIDE_CAGE_SCENE_ACTIONS:
            options.update(gc_card.collect_card_options(self, action))
        if action in ("edit_profile", "apply_custom_profile"):
            options["custom_profile"] = self.custom_profile
        if action == "crown_parting":
            options["parting_style"] = self.parting_style
        if action == "apply_highlight" and self.projection_mode != "UV":
            options["projection_mode"] = self.projection_mode
        if value is not None:
            options["value"] = value
        ok, message = self.source.apply(action, options, host)
        if ok and (action in {"draw_guides", "hair_texture", "hair_panel_sculpt", "hair_panel_marker", "hair_sketch_draw"}
                   or (action == "curve_brush" and not message)):
            self.status = None
            host.close(action)
            return
        if ok:
            self.status, self.error = ((SUCCESS_KIND, message, "") if message else None), ""
        else:
            self.error, self.status = message, None
        self._version += 1
        host.redraw()


def _section_label(b, label):
    b.paragraph(iface_(label), 13, kit.TEXT, x=b.pad, leading=1.3)
    b.gap(3)


def _label(b, label):
    b.paragraph(iface_(label), 11.5, kit.MUTED, x=b.pad + 2 * b.s, leading=1.3)
    b.gap(2)
