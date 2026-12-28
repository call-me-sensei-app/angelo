# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified Multi-Physics, Material Fracture, Sculpt Layers & Terrain Erosion card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, studio_card_controls as ctrl
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "v27_physics"
WIDTH = 420

TITLE = n_("Multi-Physics, Fracture & World")
SUBTITLE = n_("Coupled cloth/hair/rigid solver, material fracture, sculpt layers & terrain erosion.")
CHIP_NONE = n_("Select a mesh")
CHIP_SEL = n_("Target: {name}")
MAT_LABEL = n_("Fracture Material")
CLOTH_LABEL = n_("Cloth / Soft-Body Material")
BRUSH_LABEL = n_("Sculpt Layer Brush")
MPM_LABEL = n_("MLS-MPM Continuum Material")
SIM_BTN = n_("Run Multi-Physics")
FRAC_BTN = n_("Material Fracture")
EROSION_BTN = n_("Terrain Erosion")
SCULPT_BTN = n_("Stamp Sculpt Layer")
MPM_BTN = n_("MLS-MPM Sim")
CROWD_BTN = n_("Crowd RVO2 Studio")
DONE = n_("Done")

MAT_CHOICES = (
    ("WOOD_SPLINTERS", n_("Wood Splinters")),
    ("GLASS_RADIAL", n_("Radial Glass")),
    ("CONCRETE_RUBBLE", n_("Concrete Rubble")),
    ("VORONOI_UNIFORM", n_("Uniform Voronoi")),
)
CLOTH_CHOICES = (
    ("COTTON_DENIM", n_("Denim")),
    ("SILK_CHIFFON", n_("Silk")),
    ("NYLON_ROPE", n_("Rope")),
    ("SILICONE_RUBBER", n_("Rubber")),
)
BRUSH_CHOICES = (
    ("INFLATE", n_("Inflate")),
    ("CREASE", n_("Crease")),
    ("SMOOTH", n_("Smooth")),
    ("FLATTEN", n_("Flatten")),
)
MPM_CHOICES = (
    ("SNOW", n_("Snow")),
    ("WET_SAND", n_("Wet Sand")),
    ("MUD", n_("Mud")),
    ("VISCOUS", n_("Viscous")),
    ("ELASTIC", n_("Elastic")),
)
SLIDER_SPECS = {
    "sim_frames": ("sim_frames", 4, 120, 4),
    "shard_count": ("shard_count", 4, 64, 4),
    "substeps": ("substeps", 1, 8, 1),
    "grid_size": ("grid_size", 16, 96, 8),
    "brush_strength": ("brush_strength", 0.02, 1.0, 0.04),
}
CHIP_DONE, CHIP_WARN, ERROR_KIND = "done", "needs_you", "error"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    mesh_name: str = ""
    selected_count: int = 0
    keep_clear: tuple = keep.NOTHING


class V27PhysicsCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({"multiphysics", "fracture", "erosion", "sculpt", "mpm_sim", "open_crowd_rvo"})

    def __init__(self, source):
        self.source = source
        self.material = "CONCRETE_RUBBLE"
        self.cloth_material = "COTTON_DENIM"
        self.brush_type = "INFLATE"
        self.mpm_material = "SNOW"
        self.sim_frames = 16
        self.shard_count = 16
        self.substeps = 2
        self.grid_size = 24
        self.brush_strength = 0.12
        self.enable_tearing = True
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

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        return (
            snap.mesh_name, snap.selected_count, snap.keep_clear,
            self.material, self.cloth_material, self.brush_type, self.mpm_material,
            self.sim_frames, self.shard_count, self.substeps, self.grid_size, self.brush_strength,
            self.enable_tearing, self.open_choice, self.status, self.error,
            self.fold.folded, SESSION["anchor"], self._version, language(),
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
        b.heading(join([iface_(TITLE), snap.mesh_name or iface_(CHIP_NONE)], card_fold.SEPARATOR),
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
        b.icon("v27_physics", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        has_mesh = bool(snap.mesh_name)
        b.chips([
            (CHIP_DONE if has_mesh else CHIP_WARN,
             iface_(CHIP_SEL, name=snap.mesh_name) if has_mesh else iface_(CHIP_NONE)),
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
        b.paragraph(iface_(MAT_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("material", [(k, iface_(l)) for k, l in MAT_CHOICES], self.material, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "material", close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(CLOTH_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("cloth_material", [(k, iface_(l)) for k, l in CLOTH_CHOICES], self.cloth_material, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "cloth_material", close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(BRUSH_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("brush_type", [(k, iface_(l)) for k, l in BRUSH_CHOICES], self.brush_type, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "brush_type", close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(MPM_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("mpm_material", [(k, iface_(l)) for k, l in MPM_CHOICES], self.mpm_material, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "mpm_material", close_action="choice_close")
        b.gap(4)
        b.slider("slider", "sim_frames", iface_("Simulation Frames"), self.sim_frames, 4, 120, unit=" f")
        b.gap(2)
        b.slider("slider", "substeps", iface_("Solver Substeps"), self.substeps, 1, 8, unit="")
        b.gap(2)
        b.slider("slider", "shard_count", iface_("Fracture Shards"), self.shard_count, 4, 64, unit="")
        b.gap(2)
        b.slider("slider", "grid_size", iface_("Terrain Grid Size"), self.grid_size, 16, 96, unit="")
        b.gap(2)
        b.slider("slider", "brush_strength", iface_("Sculpt Strength"), self.brush_strength, 0.02, 1.0, unit="")
        b.gap(2)
        b.toggle("toggle_tear", None, iface_("Enable Strain-Threshold Tearing"), self.enable_tearing)
        b.gap(5)
        b.buttons([
            ("multiphysics", None, iface_(SIM_BTN), "primary", has_mesh),
            ("fracture", None, iface_(FRAC_BTN), "secondary", has_mesh),
            ("mpm_sim", None, iface_(MPM_BTN), "secondary", True),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("erosion", None, iface_(EROSION_BTN), "secondary", has_mesh),
            ("sculpt", None, iface_(SCULPT_BTN), "secondary", has_mesh),
            ("open_crowd_rvo", None, iface_(CROWD_BTN), "secondary", True),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([("done", None, iface_(DONE), "secondary", True)], align="left", height=26)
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
        elif action == "material":
            self.material, self.open_choice = value, None
        elif action == "cloth_material":
            self.cloth_material, self.open_choice = value, None
        elif action == "brush_type":
            self.brush_type, self.open_choice = value, None
        elif action == "mpm_material":
            self.mpm_material, self.open_choice = value, None
        elif action == "toggle_tear":
            self.enable_tearing = not self.enable_tearing
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action in self.scene_actions:
            self.open_choice = None
            params = {
                "sim_frames": int(self.sim_frames),
                "shard_count": int(self.shard_count),
                "substeps": int(self.substeps),
                "grid_size": int(self.grid_size),
                "cloth_material": self.cloth_material,
                "brush_type": self.brush_type,
                "brush_strength": float(self.brush_strength),
                "mpm_material": self.mpm_material,
                "enable_tearing": self.enable_tearing,
            }
            ok, kind, title, body = self.source.apply(action, self.material, host, params=params)
            if ok:
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
