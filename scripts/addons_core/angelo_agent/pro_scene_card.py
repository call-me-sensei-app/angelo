# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Group Objects, Live Primitives, Instanced Modifiers, Multi-Edit & Pro Spline corner card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, studio_card_controls as ctrl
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
DONE = n_("Done")

SLIDER_SPECS = {
    "prim_size": ("prim_size", 0.002, 5.0, 0.005),
    "segments": ("segments", 6, 64, 2),
    "offset_dist": ("offset_dist", 0.001, 1.0, 0.002),
    "chamfer_width": ("chamfer_width", 0.0005, 0.25, 0.001),
    "sweep_twist": ("sweep_twist", -360.0, 360.0, 30.0),
}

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


class ProSceneCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "group_sel", "live_prim", "sync_mods", "offset_spline",
        "quad_chamfer", "weighted_normals", "rail_sweep",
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
            snap.object_name, snap.object_type, snap.selected_count, snap.keep_clear,
            self.prim_type, self.prim_size, self.segments, self.offset_dist,
            self.chamfer_width, self.sweep_twist, self.group_open,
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
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=28)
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
        elif action == "toggle_group_open":
            self.group_open = not self.group_open
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action in self.scene_actions:
            self.open_choice = None
            params = {
                "prim_size": float(self.prim_size),
                "segments": int(self.segments),
                "offset_distance": float(self.offset_dist),
                "chamfer_width": float(self.chamfer_width),
                "sweep_twist": float(self.sweep_twist),
                "group_open": self.group_open,
            }
            ok, kind, title, body = self.source.apply(action, self.prim_type, host, params=params)
            if ok:
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
