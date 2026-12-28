# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Group Objects, Live Primitives, Instanced Modifiers, Multi-Edit & Pro Spline corner card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, studio_card_controls as ctrl
from .studios.crowd_studio import card_section as crowd_sec
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "pro_scene"
WIDTH = 420

TITLE = n_("Scene Groups, Primitives & Splines")
SUBTITLE = n_("Pivot groups, live primitives (Gear/Stairs/Capsule), synced modifiers & 2D splines.")
CHIP_NO_SEL = n_("Select Object")
CHIP_TYPE = n_("Type: {kind}")
PRIM_LABEL = n_("Live Primitive Type")
SIZE_LABEL = n_("Primitive Size")
SEGMENTS_LABEL = n_("Primitive Segments")
OFFSET_LABEL = n_("Spline Offset Distance")
CHAMFER_LABEL = n_("Quad Chamfer Width")
TWIST_LABEL = n_("Spline Sweep Twist")
GROUP_OPEN_TOGGLE = n_("Open Group For Editing")
GROUP_BTN = n_("Group Selection")
PRIM_BTN = n_("Build Live Primitive")
SYNC_BTN = n_("Sync Modifiers")
SPLINE_BTN = n_("Offset Spline")
CHAMFER_BTN = n_("Quad Chamfer")
NORMALS_BTN = n_("Weighted Normals")
RAIL_BTN = n_("Modular Rail")
PARITY_SECTION = n_("DCC Parity & Surface Analysis")
PRESERVE_UV_BTN = n_("Preserve UVs")
SOFT_HEATMAP_BTN = n_("Soft Select Heatmap")
INSPECT_LABEL = n_("Surface Inspection Mode")
INSPECT_BTN = n_("Inspect Surface")
RESTORE_MAT_BTN = n_("Restore Materials")
HS_CUTTER_BTN = n_("Live Bool Cutter")
HS_APPLY_BTN = n_("Apply Cutters")
HS_MOD_TOP_BTN = n_("Mod -> Top")
HS_NODE_PREV_BTN = n_("Node Preview")
HS_NODE_STOP_BTN = n_("Stop Preview")
HS_BASEPOINT_BTN = n_("Basepoint -> Cursor")
HS_SHAPES_APPLY_BTN = n_("Apply Keep Shapes")
HS_CUTTER_MODE_LABEL = n_("Boolean Cutter Mode")
HS_CUTTER_MODES = (
    ("DIFFERENCE", n_("Difference")),
    ("UNION", n_("Union")),
    ("INTERSECT", n_("Intersect")),
    ("SLICE", n_("Slice")),
)
DONE = n_("Done")

INSPECT_CHOICES = (
    ("ZEBRA_STRIPES", n_("Zebra Stripes")),
    ("MEAN_CURVATURE", n_("Mean Curvature")),
    ("GAUSSIAN_CURVATURE", n_("Gaussian Curvature")),
    ("DRAFT_ANGLE", n_("Draft Angle (3°)")),
)

SLIDER_SPECS = {
    "prim_size": ("prim_size", 0.002, 5.0, 0.005),
    "segments": ("segments", 6, 64, 2),
    "offset_dist": ("offset_dist", 0.001, 1.0, 0.002),
    "chamfer_width": ("chamfer_width", 0.0005, 0.25, 0.001),
    "sweep_twist": ("sweep_twist", -360.0, 360.0, 30.0),
    "subd_faces": ("subd_faces", 100, 25000, 100),
    "holding_offset": ("holding_offset", 0.002, 0.15, 0.002),
    "subd_bevel_width": ("subd_bevel_width", 0.0005, 0.05, 0.001),
    **crowd_sec.CROWD_SLIDER_SPECS,
}

SUBD_EDGE_SUPPORTS = (
    ("BEVEL_WEIGHT", n_("Bevel Weight + SubD")),
    ("HOLDING_LOOPS", n_("Holding Loops")),
    ("CREASE", n_("Edge Crease")),
)

PRIM_CHOICES = (
    ("CUBE", n_("Box / Cube")),
    ("SPHERE", n_("UV Sphere")),
    ("CYLINDER", n_("Cylinder")),
    ("CONE", n_("Cone")),
    ("TORUS", n_("Torus Ring")),
    ("CAPSULE", n_("Capsule")),
    ("GEAR", n_("Spur Gear")),
    ("STAIRS", n_("Parametric Stairs")),
)
CHIP_DONE, CHIP_WARN, ERROR_KIND = "done", "needs_you", "error"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    object_name: str = ""
    object_type: str = ""
    selected_count: int = 0
    keep_clear: tuple = keep.NOTHING
    preserve_uvs_active: bool = False
    node_preview_active: bool = False
    crowd_name: str = ""
    crowd_count: int = 0
    has_road_network: bool = False
    crowd_params: tuple = ()


class ProSceneCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "group_sel", "live_prim", "sync_mods", "offset_spline",
        "quad_chamfer", "weighted_normals", "rail_sweep",
        "preserve_uvs", "soft_heatmap", "surface_inspect", "surface_clear", "apply_mods_shapes",
        "hs_cutter_add", "hs_cutter_apply", "hs_mod_top", "hs_node_preview", "hs_basepoint_snap",
        "urban_road", "urban_facade", "urban_grade",
        "subd_audit", "subd_reconstruct", "subd_holding", "subd_bevel_wt", "subd_crease", "subd_convert_bevel",
        "crowd_create", "crowd_update", "crowd_sim_rvo", "crowd_realize", "crowd_export", "crowd_remove",
    })

    def __init__(self, source):
        self.source = source
        self.prim_type = "GEAR"
        self.prim_size = 1.5
        self.segments = 24
        self.offset_dist = 0.15
        self.chamfer_width = 0.04
        self.sweep_twist = 0.0
        self.group_open = False
        self.parity_open = False
        self.urban_open = False
        self.subd_open = False
        self.subd_faces = 1500
        self.holding_offset = 0.015
        self.subd_bevel_width = 0.008
        self.subd_edge_support = "BEVEL_WEIGHT"
        self.crowd_open = False
        self.crowd_formation = "AUDIENCE"
        self.crowd_clip = "IDLE"
        self.crowd_palette = "CASUAL"
        self.crowd_count = 80
        self.crowd_rows = 8
        self.crowd_cols = 10
        self.crowd_radius = 6.0
        self.crowd_speed = 1.35
        self.crowd_teams = 1
        self.crowd_vp_frac = 1.0
        self.crowd_cull = True
        self._synced_crowd_name = ""
        self._crowd_dirty = set()
        self.preserve_uvs_on = False
        self._synced_uvs = False
        self.cutter_mode = "DIFFERENCE"
        self.inspect_mode = "ZEBRA_STRIPES"
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def select_target_tab(self, target_tab):
        tok = str(target_tab or "").strip().upper()
        if tok in ("PARITY", "HARD_SURFACE", "DCC_PARITY"):
            self.parity_open = True
        elif tok in ("URBAN", "ROADS", "FACADES", "ROADS_FACADES"):
            self.urban_open = True
        elif tok in ("SUBD", "SUBD_CAGE", "LOW_LOD", "CAGE"):
            self.subd_open = True
        elif tok in ("CROWDS", "CROWD", "CROWD_STUDIO", "CROWD_RVO"):
            self.crowd_open = True
            if tok == "CROWD_RVO":
                self.crowd_formation = "RVO2_SIM"
                self.crowd_clip = "WALK"
        self.open_choice = None
        self._version += 1

    def _sync_crowd_from_snap(self, snap):
        if not snap.crowd_name or snap.crowd_name == self._synced_crowd_name:
            return
        self._synced_crowd_name = snap.crowd_name
        self._crowd_dirty.clear()
        if not snap.crowd_params:
            return
        cp = dict(snap.crowd_params)
        if cp.get("formation"):
            self.crowd_formation = str(cp["formation"])
        if cp.get("clip"):
            self.crowd_clip = str(cp["clip"])
        if cp.get("palette"):
            self.crowd_palette = str(cp["palette"])
        if cp.get("count") is not None:
            self.crowd_count = int(cp["count"])
        if cp.get("rows") is not None:
            self.crowd_rows = int(cp["rows"])
        if cp.get("columns") is not None:
            self.crowd_cols = int(cp["columns"])
        if cp.get("radius") is not None:
            self.crowd_radius = float(cp["radius"])
        if cp.get("speed") is not None:
            self.crowd_speed = float(cp["speed"])
        if cp.get("teams") is not None:
            self.crowd_teams = int(cp["teams"])
        if cp.get("viewport_fraction") is not None:
            self.crowd_vp_frac = float(cp["viewport_fraction"])
        if cp.get("cull") is not None:
            self.crowd_cull = bool(cp["cull"])

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        if not self._synced_uvs:
            self.preserve_uvs_on = bool(snap.preserve_uvs_active)
            self._synced_uvs = True
        self._sync_crowd_from_snap(snap)
        return (
            snap.object_name, snap.object_type, snap.selected_count, snap.keep_clear,
            snap.preserve_uvs_active, snap.node_preview_active, snap.crowd_name, snap.crowd_count, snap.has_road_network,
            self.prim_type, self.prim_size, self.segments, self.offset_dist,
            self.chamfer_width, self.sweep_twist, self.group_open,
            self.parity_open, self.urban_open, self.subd_open, self.subd_faces, self.holding_offset,
            self.subd_bevel_width, self.subd_edge_support,
            self.crowd_open, self.crowd_formation, self.crowd_clip, self.crowd_palette, self.crowd_count,
            self.crowd_rows, self.crowd_cols, self.crowd_radius, self.crowd_speed,
            self.crowd_teams, self.crowd_vp_frac, self.crowd_cull,
            self.preserve_uvs_on, self.cutter_mode, self.inspect_mode,
            self.open_choice, self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self.region_h = region_h
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, snap, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, snap):
        b.heading(join([iface_(TITLE), snap.object_name or iface_(CHIP_NO_SEL)], card_fold.SEPARATOR),
                  15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, snap)
        top = b.y
        b.icon("pro_scene", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        b.chips([
            (CHIP_DONE if snap.object_name else CHIP_WARN, snap.object_name or iface_(CHIP_NO_SEL)),
            (CHIP_DONE, iface_(CHIP_TYPE, kind=snap.object_type or "NONE")),
        ])
        b.gap(4)
        b.paragraph(iface_(SUBTITLE), 11.5, kit.MUTED, leading=1.2)
        b.gap(5)
        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)
        b.paragraph(iface_(PRIM_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("prim_type", [(k, iface_(l)) for k, l in PRIM_CHOICES], self.prim_type, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "prim_type", close_action="choice_close")
        b.gap(3)
        b.slider("slider", "prim_size", iface_(SIZE_LABEL), self.prim_size, 0.002, 5.0, unit=" m")
        b.gap(2)
        b.slider("slider", "segments", iface_(SEGMENTS_LABEL), self.segments, 6, 64, unit="")
        b.gap(2)
        b.slider("slider", "offset_dist", iface_(OFFSET_LABEL), self.offset_dist, 0.001, 1.0, unit=" m")
        b.gap(2)
        b.slider("slider", "chamfer_width", iface_(CHAMFER_LABEL), self.chamfer_width, 0.0005, 0.25, unit=" m")
        b.gap(2)
        b.slider("slider", "sweep_twist", iface_(TWIST_LABEL), self.sweep_twist, -360.0, 360.0, unit=" deg")
        b.gap(2)
        b.toggle("toggle_group_open", None, iface_(GROUP_OPEN_TOGGLE), self.group_open)
        b.gap(5)
        b.buttons([
            ("group_sel", None, iface_(GROUP_BTN), "secondary", snap.selected_count >= 1),
            ("live_prim", None, iface_(PRIM_BTN), "primary", snap.object_type == "MESH"),
            ("sync_mods", None, iface_(SYNC_BTN), "secondary", snap.selected_count >= 2),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("quad_chamfer", None, iface_(CHAMFER_BTN), "secondary", snap.object_type == "MESH"),
            ("weighted_normals", None, iface_(NORMALS_BTN), "secondary", snap.object_type == "MESH"),
            ("rail_sweep", None, iface_(RAIL_BTN), "secondary", True),
        ], align="left", height=26)
        b.gap(4)
        b.buttons([
            ("offset_spline", None, iface_(SPLINE_BTN), "secondary", snap.object_type == "CURVE"),
        ], align="left", height=26)
        b.gap(5)
        b.disclosure("toggle_parity", iface_(PARITY_SECTION), self.parity_open)
        if self.parity_open:
            has_mesh = snap.object_type == "MESH"
            b.gap(3)
            b.paragraph(iface_(INSPECT_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.choice("inspect_mode", [(k, iface_(l)) for k, l in INSPECT_CHOICES], self.inspect_mode, "choice_open",
                     open=lambda: not self.fold.folded and self.open_choice == "inspect_mode", close_action="choice_close")
            b.gap(3)
            b.buttons([
                ("preserve_uvs", None, iface_(PRESERVE_UV_BTN), "primary" if self.preserve_uvs_on else "secondary", True),
                ("soft_heatmap", None, iface_(SOFT_HEATMAP_BTN), "secondary", has_mesh),
            ], align="left", height=26)
            b.gap(3)
            b.buttons([
                ("surface_inspect", None, iface_(INSPECT_BTN), "primary", has_mesh),
                ("surface_clear", None, iface_(RESTORE_MAT_BTN), "secondary", has_mesh),
            ], align="left", height=26)
            b.gap(3)
            b.paragraph(iface_(HS_CUTTER_MODE_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.segmented("cutter_mode", [(k, iface_(l)) for k, l in HS_CUTTER_MODES], self.cutter_mode, width=b.inner)
            b.gap(3)
            b.buttons([
                ("hs_cutter_add", None, iface_(HS_CUTTER_BTN), "secondary", snap.selected_count >= 2),
                ("hs_cutter_apply", None, iface_(HS_APPLY_BTN), "secondary", has_mesh),
            ], align="left", height=26)
            b.gap(3)
            np_lbl = iface_(HS_NODE_STOP_BTN) if snap.node_preview_active else iface_(HS_NODE_PREV_BTN)
            np_style = "primary" if snap.node_preview_active else "secondary"
            b.buttons([
                ("hs_mod_top", None, iface_(HS_MOD_TOP_BTN), "secondary", has_mesh),
                ("hs_node_preview", None, np_lbl, np_style, has_mesh or snap.node_preview_active),
            ], align="left", height=26)
            b.gap(3)
            b.buttons([
                ("hs_basepoint_snap", None, iface_(HS_BASEPOINT_BTN), "secondary", snap.selected_count >= 1),
                ("apply_mods_shapes", None, iface_(HS_SHAPES_APPLY_BTN), "secondary", has_mesh),
            ], align="left", height=26)
        b.gap(4)
        b.disclosure("toggle_urban", iface_("Roads & Modular Facades"), self.urban_open)
        if self.urban_open:
            can_grade = snap.object_type == "MESH" and snap.object_name != "Angelo_Road_Network"
            b.gap(3)
            b.buttons([
                ("urban_road", None, iface_("Build / Rebuild Roads"), "primary", True),
                ("urban_facade", None, iface_("Modular Facade"), "secondary", True),
                ("urban_grade", None, iface_("Grade Terrain"), "secondary", can_grade),
            ], align="left", height=25)
            if can_grade:
                b.gap(2)
                b.paragraph(iface_("Terrain target: {name}", name=snap.object_name), 11.0, kit.MUTED, leading=1.2)
        b.gap(4)
        b.disclosure("toggle_subd", iface_("SubD & Low-LoD Cage"), self.subd_open)
        if self.subd_open:
            has_mesh = snap.object_type == "MESH"
            b.gap(3)
            b.slider("slider", "subd_faces", iface_("Target Cage Faces"), self.subd_faces, 100, 25000, unit="")
            b.gap(2)
            b.slider("slider", "subd_bevel_width", iface_("SubD Bevel Width"), self.subd_bevel_width, 0.0005, 0.05, unit=" m")
            b.gap(2)
            b.slider("slider", "holding_offset", iface_("Holding Loop Offset"), self.holding_offset, 0.002, 0.15, unit=" m")
            b.gap(2)
            b.paragraph(iface_("Edge Support Mode"), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.choice("subd_edge_support", [(k, iface_(l)) for k, l in SUBD_EDGE_SUPPORTS], self.subd_edge_support, "choice_open",
                     open=lambda: not self.fold.folded and self.subd_open and self.open_choice == "subd_edge_support", close_action="choice_close")
            b.gap(3)
            b.buttons([
                ("subd_audit", None, iface_("Audit SubD"), "secondary", has_mesh),
                ("subd_reconstruct", None, iface_("Bought Asset → Cage"), "primary", has_mesh),
            ], align="left", height=25)
            b.gap(3)
            b.buttons([
                ("subd_holding", None, iface_("Holding Loops"), "secondary", has_mesh),
                ("subd_bevel_wt", None, iface_("Bevel Wt + SubD"), "secondary", has_mesh),
            ], align="left", height=25)
            b.gap(3)
            b.buttons([
                ("subd_crease", None, iface_("Set Crease"), "secondary", has_mesh),
                ("subd_convert_bevel", None, iface_("Baked → Live Bevel"), "secondary", has_mesh),
            ], align="left", height=25)
        b.gap(4)
        b.disclosure("toggle_crowd", iface_(crowd_sec.CROWD_SECTION), self.crowd_open)
        if self.crowd_open:
            crowd_sec.build_crowd_section(self, b, snap)
        b.gap(5)
        b.buttons([("done", None, iface_(DONE), "secondary", True)], align="left", height=28)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
        elif action == "choice_close":
            self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "prim_type":
            self.prim_type, self.open_choice = value, None
        elif action == "inspect_mode":
            self.inspect_mode, self.open_choice = value, None
        elif action == "cutter_mode":
            self.cutter_mode, self.open_choice = value, None
        elif action == "subd_edge_support":
            self.subd_edge_support, self.open_choice = value, None
        elif action == "toggle_group_open":
            self.group_open = not self.group_open
        elif action == "toggle_parity":
            self.parity_open, self.open_choice = not self.parity_open, None
        elif action == "toggle_urban":
            self.urban_open, self.open_choice = not self.urban_open, None
        elif action == "toggle_subd":
            self.subd_open, self.open_choice = not self.subd_open, None
        elif action == "toggle_crowd":
            self.crowd_open, self.open_choice = not self.crowd_open, None
        elif action == "crowd_formation":
            self.crowd_formation, self.open_choice = value, None
            from .studios.crowd_studio.spec import DEFAULT_CLIP_FOR_FORMATION
            self.crowd_clip = DEFAULT_CLIP_FOR_FORMATION.get(str(value).upper(), "IDLE")
            self._crowd_dirty.add("formation")
        elif action == "crowd_clip":
            self.crowd_clip, self.open_choice = value, None
            self._crowd_dirty.add("clip")
        elif action == "crowd_palette":
            self.crowd_palette, self.open_choice = value, None
            self._crowd_dirty.add("palette")
        elif action == "toggle_crowd_cull":
            self.crowd_cull = not self.crowd_cull
            self._crowd_dirty.add("cull")
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            _sl_map = {
                "crowd_count": "count", "crowd_rows": "rows", "crowd_cols": "columns",
                "crowd_radius": "radius", "crowd_speed": "speed",
                "crowd_teams": "teams", "crowd_vp_frac": "viewport_fraction",
            }
            sl_key = value[0] if isinstance(value, (tuple, list)) and value else value
            if sl_key in _sl_map:
                self._crowd_dirty.add(_sl_map[sl_key])
        elif action in self.scene_actions:
            self.open_choice = None
            if action == "preserve_uvs":
                self.preserve_uvs_on = not self.preserve_uvs_on
            params = {
                "prim_size": float(self.prim_size),
                "segments": int(self.segments),
                "offset_distance": float(self.offset_dist),
                "chamfer_width": float(self.chamfer_width),
                "sweep_twist": float(self.sweep_twist),
                "group_open": self.group_open,
                "preserve_uvs": bool(self.preserve_uvs_on),
                "cutter_mode": self.cutter_mode,
                "inspect_mode": self.inspect_mode,
                "subd_faces": int(self.subd_faces),
                "holding_offset": float(self.holding_offset),
                "subd_bevel_width": float(self.subd_bevel_width),
                "subd_edge_support": self.subd_edge_support,
                "crowd_formation": self.crowd_formation,
                "crowd_clip": self.crowd_clip,
                "crowd_palette": self.crowd_palette,
                "crowd_count": int(self.crowd_count),
                "crowd_rows": int(self.crowd_rows),
                "crowd_cols": int(self.crowd_cols),
                "crowd_radius": float(self.crowd_radius),
                "crowd_speed": float(self.crowd_speed),
                "crowd_teams": int(self.crowd_teams),
                "crowd_vp_frac": float(self.crowd_vp_frac),
                "crowd_cull": bool(self.crowd_cull),
                "crowd_dirty": sorted(self._crowd_dirty),
            }
            ok, kind, title, body = self.source.apply(action, self.prim_type, host, params=params)
            if ok:
                if action in ("crowd_create", "crowd_update", "crowd_sim_rvo", "crowd_remove"):
                    self._crowd_dirty.clear()
                    self._synced_crowd_name = ""
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
