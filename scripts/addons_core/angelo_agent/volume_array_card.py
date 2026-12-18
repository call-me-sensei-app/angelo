# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Volume Builder SDF, Parametric Array, Metric UV & 2.5D Snap corner card (``card_host``).

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL).
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "volume_array"
WIDTH = 430

TITLE = n_("Volume, Array & Metric UV")
NO_MESH_HINT = n_("Select a mesh object (and optional operand/curve) to run SDF Volume, Parametric Array, Metric UV, or 2.5D Snap.")
CHIP_MESH = n_("Mesh: {name}")
CHIP_OPERAND = n_("Operand: {name}")
CHIP_OPERANDS_MULTI = n_("Operands: {count} meshes")
CHIP_CURVE = n_("Curve: {name}")
CHIP_NEED_OPERAND = n_("Select 2nd mesh for CSG")
CHIP_NEED_CURVE = n_("Select curve for Spline")
CHIP_NEED_SNAP = n_("Select 2nd mesh to enable 2.5D Snap")
SDF_SECTION = n_("Volume Builder SDF")
SDF_OP_LABEL = n_("CSG Operation")
SDF_DETAIL_LABEL = n_("Voxel Detail")
SDF_SMOOTH_LABEL = n_("Smooth Iterations")
SDF_DILATE_LABEL = n_("Dilate / Erode")
SDF_LIVE_LABEL = n_("Live SDF (Non-Destructive)")
SDF_BUILD_BTN = n_("Run Volume SDF")
RETOPO_HANDOFF_BTN = n_("Manual Retopo")
ARRAY_SECTION = n_("Parametric Array")
ARRAY_MODE_LABEL = n_("Array Pattern")
ARRAY_COUNT_LABEL = n_("Instance Count")
ARRAY_RADIUS_LABEL = n_("Radius")
ARRAY_SPACING_LABEL = n_("Grid Spacing")
ARRAY_LIVE_LABEL = n_("Live Instances (Non-Destructive)")
ARRAY_BUILD_BTN = n_("Build Parametric Array")
UV_SNAP_SECTION = n_("Metric UV & 2.5D Snap")
UV_REAL_WORLD_ON_LABEL = n_("Real-World Map Size ({tile:.1f} m)")
UV_REAL_WORLD_OFF_LABEL = n_("Real-World Map Size")
UV_1M_BTN = n_("Real-World UV (1 m)")
UV_05M_BTN = n_("Real-World UV (0.5 m)")
SNAP_PLANE_LABEL = n_("2.5D Lock Plane")
SNAP_25D_BTN = n_("Snap 2.5D to Target")
DONE = n_("Done")

SDF_OP_CHOICES = (
    ("UNION", n_("Union")),
    ("DIFFERENCE", n_("Difference")),
    ("INTERSECT", n_("Intersect")),
)

SDF_DETAIL_CHOICES = (
    ("0.04", n_("Coarse (4 cm)")),
    ("0.025", n_("Medium (2.5 cm)")),
    ("0.012", n_("Fine (1.2 cm)")),
    ("0.001", n_("Micro (1 mm)")),
    ("0.0002", n_("Jewelry (0.2 mm)")),
)

SDF_SMOOTH_CHOICES = (
    ("0", n_("0 (Off)")),
    ("2", n_("2 (Light)")),
    ("4", n_("4 (Medium)")),
    ("8", n_("8 (Strong)")),
)

SDF_DILATE_CHOICES = (
    ("-3.0", n_("-3 mm (Erode)")),
    ("-0.25", n_("-0.25 mm (Erode)")),
    ("0.0", n_("0 mm")),
    ("0.25", n_("+0.25 mm (Dilate)")),
    ("2.0", n_("+2 mm (Dilate)")),
    ("5.0", n_("+5 mm (Dilate)")),
)

ARRAY_MODE_CHOICES = (
    ("GRID", n_("Grid")),
    ("RADIAL", n_("Radial")),
    ("SPLINE", n_("Spline")),
    ("PHYLLOTAXIS", n_("Phyllotaxis Spiral")),
)

ARRAY_COUNT_CHOICES = (
    ("4", "4"),
    ("8", "8"),
    ("12", "12"),
    ("16", "16"),
)

ARRAY_SPAN_CHOICES = (
    ("0.005", n_("5 mm")),
    ("0.01", n_("10 mm")),
    ("0.02", n_("20 mm")),
    ("0.5", n_("0.5 m")),
    ("1.0", n_("1.0 m")),
    ("1.5", n_("1.5 m")),
    ("2.5", n_("2.5 m")),
    ("4.0", n_("4.0 m")),
)

SNAP_PLANE_CHOICES = (
    ("XY", n_("XY Plan (Lock Z)")),
    ("XZ", n_("XZ Front (Lock Y)")),
    ("YZ", n_("YZ Side (Lock X)")),
)

BACKEND_LABELS = {
    "openvdb_geonodes": n_("OpenVDB Geometry Nodes"),
    "bmesh_sdf": n_("Mesh SDF"),
}
_ARRAY_MODE_LABELS = dict(ARRAY_MODE_CHOICES)
_SNAP_PLANE_LABELS = dict(SNAP_PLANE_CHOICES)


def sdf_backend_label(backend):
    msg = BACKEND_LABELS.get(str(backend or ""))
    return iface_(msg) if msg is not None else str(backend or "")


def array_mode_label(mode):
    msg = _ARRAY_MODE_LABELS.get(str(mode or "").upper())
    return iface_(msg) if msg is not None else str(mode or "")


def snap_plane_label(plane):
    msg = _SNAP_PLANE_LABELS.get(str(plane or "").upper())
    return iface_(msg) if msg is not None else str(plane or "")

INFO_KIND, WARN_KIND, ERROR_KIND, SUCCESS_KIND = "info", "warn", "error", "success"  # i18n: ui_kit_status notice kinds
CHIP_DONE, CHIP_PREVIEW, CHIP_WARN = "done", "preview", "needs_you"  # i18n: ui_kit_status chip kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    mesh_name: str = ""
    other_name: str = ""
    other_type: str = ""
    operand_names: tuple = ()
    curve_name: str = ""
    real_world_uv_enabled: bool = False
    real_world_tile_m: float = 1.0
    keep_clear: tuple = keep.NOTHING

    @property
    def has_mesh(self):
        return bool(self.mesh_name)

    @property
    def has_operand_mesh(self):
        return bool(self.operand_names) or (bool(self.other_name) and self.other_type != "CURVE")

    @property
    def has_curve(self):
        return bool(self.curve_name) or (bool(self.other_name) and self.other_type == "CURVE")


class VolumeArrayCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "build_sdf", "retopo_handoff", "build_array", "uv_1m", "uv_05m",
        "toggle_real_world_uv", "snap_25d",
    })

    def __init__(self, source):
        self.source = source
        self.sdf_op = "UNION"
        self.sdf_detail = "0.025"
        self.sdf_smooth = "2"
        self.sdf_dilate = "0.0"
        self.sdf_live = True
        self.array_mode = "RADIAL"
        self.array_count = "8"
        self.array_span = "1.5"
        self.non_destructive = True
        self.snap_plane = "XY"
        self.array_open = False
        self.uv_open = False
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
        state = self.source.snapshot()
        self.screen = state.keep_clear
        return (
            state.mesh_name, state.other_name, state.other_type, state.operand_names, state.curve_name,
            state.real_world_uv_enabled, state.real_world_tile_m, state.keep_clear,
            self.sdf_op, self.sdf_detail, self.sdf_smooth, self.sdf_dilate, self.sdf_live,
            self.array_mode, self.array_count, self.array_span, self.non_destructive,
            self.snap_plane, self.array_open, self.uv_open, self.open_choice, self.status, self.error,
            self.fold.folded, SESSION["anchor"], self._version, language(),
        )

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
        if state.mesh_name:
            parts.append(state.mesh_name)
        b.heading(join(parts, card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _choice(self, b, key, choices, current, *, enabled=True):
        b.choice(
            key,
            [(k, iface_(lbl)) for k, lbl in choices],
            current,
            "choice_open",
            open=lambda k=key: not self.fold.folded and self.open_choice == k,
            enabled=enabled,
            close_action="choice_close",
        )

    def _build_chips(self, b, state):
        chips = [(CHIP_DONE, iface_(CHIP_MESH, name=state.mesh_name))]
        if len(state.operand_names) > 1:
            chips.append((CHIP_PREVIEW, iface_(CHIP_OPERANDS_MULTI, count=len(state.operand_names))))
        elif state.has_operand_mesh:
            op_name = state.operand_names[0] if state.operand_names else state.other_name
            chips.append((CHIP_PREVIEW, iface_(CHIP_OPERAND, name=op_name)))
        elif self.sdf_op in ("DIFFERENCE", "INTERSECT"):
            chips.append((CHIP_WARN, iface_(CHIP_NEED_OPERAND)))
        if state.has_curve:
            c_name = state.curve_name or state.other_name
            chips.append((CHIP_PREVIEW, iface_(CHIP_CURVE, name=c_name)))
        elif self.array_open and self.array_mode == "SPLINE":
            chips.append((CHIP_WARN, iface_(CHIP_NEED_CURVE)))
        b.chips(chips)

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, state)

        top = b.y
        b.icon("volume_array", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=room, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 5 * b.s

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)

        if not state.has_mesh:
            b.notice(INFO_KIND, iface_(NO_MESH_HINT))
        else:
            self._build_chips(b, state)
        b.gap(5)

        b.paragraph(iface_(SDF_OP_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
        b.gap(2)
        self._choice(b, "sdf_op", SDF_OP_CHOICES, self.sdf_op)
        b.gap(4)
        b.paragraph(iface_(SDF_DETAIL_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
        b.gap(2)
        self._choice(b, "sdf_detail", SDF_DETAIL_CHOICES, self.sdf_detail)
        b.gap(4)
        col_gap = 8 * b.s
        col_w = (b.inner - col_gap) / 2.0
        row_top = b.y
        b.select(
            "choice_open", "sdf_smooth", [(k, iface_(lbl)) for k, lbl in SDF_SMOOTH_CHOICES],
            self.sdf_smooth, open=lambda: not self.fold.folded and self.open_choice == "sdf_smooth",
            label=iface_(SDF_SMOOTH_LABEL), option_action="sdf_smooth", x=b.pad, width=col_w,
            close_action="choice_close",
        )
        left_end = b.y
        b.y = row_top
        b.select(
            "choice_open", "sdf_dilate", [(k, iface_(lbl)) for k, lbl in SDF_DILATE_CHOICES],
            self.sdf_dilate, open=lambda: not self.fold.folded and self.open_choice == "sdf_dilate",
            label=iface_(SDF_DILATE_LABEL), option_action="sdf_dilate", x=b.pad + col_w + col_gap, width=col_w,
            close_action="choice_close",
        )
        b.y = max(left_end, b.y)
        b.gap(3)
        b.toggle("toggle_sdf_live", None, iface_(SDF_LIVE_LABEL), self.sdf_live)
        b.gap(4)
        b.buttons([
            ("build_sdf", None, iface_(SDF_BUILD_BTN), "primary", state.has_mesh),
            ("retopo_handoff", None, iface_(RETOPO_HANDOFF_BTN), "secondary", state.has_mesh),
        ], align="left", height=30)
        b.gap(6)
        b.rule()
        b.gap(5)

        b.disclosure("toggle_array", iface_(ARRAY_SECTION), self.array_open, size=12.5)
        if self.array_open:
            b.gap(4)
            b.paragraph(iface_(ARRAY_MODE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "array_mode", ARRAY_MODE_CHOICES, self.array_mode)
            b.gap(4)
            b.paragraph(iface_(ARRAY_COUNT_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "array_count", ARRAY_COUNT_CHOICES, self.array_count)
            b.gap(4)
            span_lbl = ARRAY_SPACING_LABEL if self.array_mode == "GRID" else ARRAY_RADIUS_LABEL
            b.paragraph(iface_(span_lbl), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "array_span", ARRAY_SPAN_CHOICES, self.array_span)
            b.gap(3)
            b.toggle("toggle_non_destructive", None, iface_(ARRAY_LIVE_LABEL), self.non_destructive)
            b.gap(4)
            b.buttons([
                ("build_array", None, iface_(ARRAY_BUILD_BTN), "secondary", state.has_mesh),
            ], align="left", height=30)
        b.gap(5)
        b.rule()
        b.gap(5)

        b.disclosure("toggle_uv", iface_(UV_SNAP_SECTION), self.uv_open, size=12.5)
        if self.uv_open:
            b.gap(4)
            rw_lbl = (
                iface_(UV_REAL_WORLD_ON_LABEL, tile=state.real_world_tile_m)
                if state.real_world_uv_enabled
                else iface_(UV_REAL_WORLD_OFF_LABEL)
            )
            b.toggle("toggle_real_world_uv", None, rw_lbl, state.real_world_uv_enabled)
            b.gap(3)
            b.buttons([
                ("uv_1m", None, iface_(UV_1M_BTN), "secondary", state.has_mesh),
                ("uv_05m", None, iface_(UV_05M_BTN), "secondary", state.has_mesh),
            ], align="left", height=28)
            b.gap(4)
            b.paragraph(iface_(SNAP_PLANE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "snap_plane", SNAP_PLANE_CHOICES, self.snap_plane)
            b.gap(4)
            can_snap = state.has_mesh and state.has_operand_mesh
            if not can_snap:
                b.chip(CHIP_WARN, iface_(CHIP_NEED_SNAP))
                b.gap(3)
            b.buttons([("snap_25d", None, iface_(SNAP_25D_BTN), "secondary", can_snap)], align="left", height=28)

        b.gap(8)
        b.buttons([("done", None, iface_(DONE), "secondary", True)])
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "toggle_sdf_live":
            self.sdf_live, self.open_choice = not self.sdf_live, None
        elif action == "toggle_array":
            self.array_open, self.open_choice = not self.array_open, None
        elif action == "toggle_non_destructive":
            self.non_destructive, self.open_choice = not self.non_destructive, None
        elif action == "toggle_uv":
            self.uv_open, self.open_choice = not self.uv_open, None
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
        elif action == "sdf_op":
            self.sdf_op, self.open_choice = value, None
        elif action == "sdf_detail":
            self.sdf_detail, self.open_choice = value, None
        elif action == "sdf_smooth":
            self.sdf_smooth, self.open_choice = value, None
        elif action == "sdf_dilate":
            self.sdf_dilate, self.open_choice = value, None
        elif action == "array_mode":
            self.array_mode, self.open_choice = value, None
        elif action == "array_count":
            self.array_count, self.open_choice = value, None
        elif action == "array_span":
            self.array_span, self.open_choice = value, None
        elif action == "snap_plane":
            self.snap_plane, self.open_choice = value, None
        elif action in self.scene_actions:
            self.open_choice = None
            self.error = ""
            span = float(self.array_span)
            ok, kind, title, body = self.source.apply(
                action,
                {
                    "sdf_op": self.sdf_op,
                    "voxel_size": float(self.sdf_detail),
                    "smooth_iters": int(self.sdf_smooth),
                    "dilate_mm": float(self.sdf_dilate),
                    "sdf_live": bool(self.sdf_live),
                    "bake_mesh": not bool(self.sdf_live),
                    "array_mode": self.array_mode,
                    "array_count": int(self.array_count),
                    "array_radius": span,
                    "array_spacing": (span, span, span),
                    "non_destructive": bool(self.non_destructive),
                    "snap_plane": self.snap_plane,
                },
                host,
            )
            if ok:
                self.status = (kind, title, body) if title else None
                self.error = ""
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
