# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character Precision corner card (``card_host``): Manual Retopo, Set Flow, Smart Extrude, Pose RBF & 5-View Audit.

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL). Stays compact with collapsed
disclosures so the 3D character stays clear in the viewport.
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit
from .char_precision_spec import HAIR_LAYER_LABELS, RBF_KERNELS
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "char_precision"
WIDTH = 430

TITLE = n_("Character Precision")
SELECT_MESH_HINT = n_("Select a character mesh in the 3D view to run precision modeling tools.")
CHIP_MESH = n_("{name} ({tris} tris)")
CHIP_REF = n_("Ref: {name}")
CHIP_RIG = n_("Rig: {name}")
CHIP_RBF_COUNT = n_("RBF: {count}")
CHIP_OVERLAY_ON = n_("Gap Overlay On")
CHIP_HAIR_SOLO = n_("Hair Solo: {layer}")
CHIP_HAIR_EXPLODED = n_("Hair Exploded")
RETOPO_BTN = n_("Manual Retopo")
SET_FLOW_BTN = n_("Set Flow")
FLOW_CONNECT_BTN = n_("Flow Connect")
SMART_EXT_BTN = n_("Smart Extrude")
EDIT_MODE_HINT = n_("Tip: Enter Edit Mode to select edge loops or faces for Set Flow & Smart Extrude.")
RBF_SECTION = n_("Pose-Space RBF Correctives")
RBF_BONE_LABEL = n_("Active Bone: {bone}")
RBF_NO_RIG_HINT = n_("Bind the mesh to an armature to capture Pose-Space RBF correctives.")
RBF_NO_BONE_HINT = n_("Select an active pose bone on the rig to capture a corrective.")
RBF_KERNEL_LABEL = n_("RBF Kernel")
RBF_RADIUS_LABEL = n_("Influence Radius")
RBF_MIRROR_LABEL = n_("Mirror corrective L ↔ R")
RBF_CAPTURE_BTN = n_("Capture Pose Corrective")
AUDIT_SECTION = n_("5-View Reference & Hair Layers")
AUDIT_RUN_BTN = n_("Run 5-View Audit")
AUDIT_CLEAR_BTN = n_("Clear Gap Overlay")
REF_LOAD_BTN = n_("Load Ref Images")
AUDIT_SHEET_BTN = n_("Audit Sheet")
DIAG_TURNAROUND_BTN = n_("Turnaround PNG")
DIAG_SILHOUETTE_BTN = n_("Silhouette PNG")
HAIR_LAYER_LABEL = n_("Hair Sculpt Layer View")
HAIR_SOLO_BTN = n_("Solo Layer")
HAIR_EXPLODE_BTN = n_("Explode Layers")
HAIR_SHOW_ALL_BTN = n_("Show All")
HAIR_POLISH_BTN = n_("Polish Hair Layers")
DONE = n_("Done")

KERNEL_CHOICES = (
    ("GAUSSIAN", n_("Gaussian")),
    ("MULTIQUADRIC", n_("Multiquadric")),
    ("INVERSE_MULTIQUADRIC", n_("Inverse Multiquadric")),
)

RADIUS_CHOICES = (
    ("30", n_("30° Tight")),
    ("45", n_("45° Standard")),
    ("60", n_("60° Broad")),
)

_HAIR_LAYER_LABEL_MAP = dict(HAIR_LAYER_LABELS)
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
    """Live scene state shown in the Character Precision card."""

    mesh_name: str = ""
    ref_name: str = ""
    armature_name: str = ""
    active_bone: str = ""
    tri_count: int = 0
    in_edit_mode: bool = False
    rbf_count: int = 0
    overlay_active: bool = False
    hair_view_mode: str = "NORMAL"
    hair_solo_layer: str = ""
    hair_layer_count: int = 0
    keep_clear: tuple = keep.NOTHING

    @property
    def has_mesh(self):
        return bool(self.mesh_name)

    @property
    def has_rig(self):
        return bool(self.mesh_name and self.armature_name)


class CharPrecisionCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "retopo_draw", "set_flow", "flow_connect", "smart_extrude", "capture_rbf",
        "run_audit", "clear_audit", "load_ref_images", "export_audit_sheet",
        "capture_turnaround_png", "capture_silhouette_png",
        "solo_hair_layer", "explode_hair_layers", "show_all_hair_layers", "polish_hair_layers",
    })

    def __init__(self, source):
        self.source = source
        self.kernel = RBF_KERNELS[0]
        self.radius_deg = "45"
        self.mirror_x = True
        self.hair_layer = "UNDER"
        self.rbf_open = False
        self.audit_open = False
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
            state.mesh_name, state.ref_name, state.armature_name, state.active_bone,
            state.tri_count, state.in_edit_mode, state.rbf_count, state.overlay_active,
            state.hair_view_mode, state.hair_solo_layer, state.hair_layer_count, state.keep_clear,
            self.kernel, self.radius_deg, self.mirror_x, self.hair_layer, self.rbf_open, self.audit_open,
            self.open_choice, self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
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
        chips = [(CHIP_DONE, iface_(CHIP_MESH, name=state.mesh_name, tris=state.tri_count))]
        if state.ref_name:
            chips.append((CHIP_PREVIEW, iface_(CHIP_REF, name=state.ref_name)))
        if state.armature_name:
            chips.append((CHIP_PREVIEW, iface_(CHIP_RIG, name=state.armature_name)))
        if state.rbf_count > 0:
            chips.append((CHIP_DONE, iface_(CHIP_RBF_COUNT, count=state.rbf_count)))
        if state.overlay_active:
            chips.append((CHIP_DONE, iface_(CHIP_OVERLAY_ON)))
        if state.hair_view_mode == "SOLO":
            lkey = (state.hair_solo_layer or self.hair_layer).upper()
            llbl = iface_(_HAIR_LAYER_LABEL_MAP.get(lkey, HAIR_LAYER_LABELS[0][1]))
            chips.append((CHIP_WARN, iface_(CHIP_HAIR_SOLO, layer=llbl)))
        elif state.hair_view_mode == "EXPLODED":
            chips.append((CHIP_WARN, iface_(CHIP_HAIR_EXPLODED)))
        b.chips(chips)

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, state)

        top = b.y
        b.icon("char_precision", b.pad, b.y, 34)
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
            b.notice(INFO_KIND, iface_(SELECT_MESH_HINT))
        else:
            self._build_chips(b, state)
        b.gap(6)
        b.rule()
        b.gap(6)

        b.buttons([
            ("retopo_draw", None, iface_(RETOPO_BTN), "primary", state.has_mesh),
            ("set_flow", None, iface_(SET_FLOW_BTN), "secondary", state.has_mesh),
        ], align="left", height=30)
        b.gap(4)
        b.buttons([
            ("flow_connect", None, iface_(FLOW_CONNECT_BTN), "secondary", state.has_mesh),
            ("smart_extrude", None, iface_(SMART_EXT_BTN), "secondary", state.has_mesh),
        ], align="left", height=30)
        if state.has_mesh and not state.in_edit_mode:
            b.gap(3)
            b.paragraph(iface_(EDIT_MODE_HINT), 11.5, kit.MUTED, x=b.pad, leading=1.2)
        b.gap(6)
        b.rule()
        b.gap(5)

        b.disclosure("toggle_rbf", iface_(RBF_SECTION), self.rbf_open, size=12.5)
        if self.rbf_open:
            b.gap(4)
            if state.has_rig and state.active_bone:
                b.paragraph(iface_(RBF_BONE_LABEL, bone=state.active_bone), 12.0, kit.TEXT, leading=1.25)
            elif state.has_rig:
                b.notice(INFO_KIND, iface_(RBF_NO_BONE_HINT))
            else:
                b.notice(INFO_KIND, iface_(RBF_NO_RIG_HINT))
            b.gap(3)
            _picker_label(b, RBF_KERNEL_LABEL)
            self._choice(b, "kernel", KERNEL_CHOICES, self.kernel)
            b.gap(3)
            _picker_label(b, RBF_RADIUS_LABEL)
            self._choice(b, "radius_deg", RADIUS_CHOICES, self.radius_deg)
            b.gap(3)
            b.toggle("mirror_x", None, iface_(RBF_MIRROR_LABEL), self.mirror_x)
            b.gap(5)
            can_rbf = bool(state.has_rig and state.active_bone)
            b.buttons([("capture_rbf", None, iface_(RBF_CAPTURE_BTN), "secondary", can_rbf)], align="left", height=32)
        b.gap(5)
        b.rule()
        b.gap(5)

        b.disclosure("toggle_audit", iface_(AUDIT_SECTION), self.audit_open, size=12.5)
        if self.audit_open:
            b.gap(4)
            _picker_label(b, HAIR_LAYER_LABEL)
            self._choice(b, "hair_layer", HAIR_LAYER_LABELS, self.hair_layer)
            b.gap(4)
            has_hair_or_mesh = bool(state.hair_layer_count > 0 or state.has_mesh)
            b.buttons([
                ("solo_hair_layer", None, iface_(HAIR_SOLO_BTN), "selected" if state.hair_view_mode == "SOLO" else "secondary", has_hair_or_mesh),
                ("explode_hair_layers", None, iface_(HAIR_EXPLODE_BTN), "selected" if state.hair_view_mode == "EXPLODED" else "secondary", has_hair_or_mesh),
                ("show_all_hair_layers", None, iface_(HAIR_SHOW_ALL_BTN), "secondary", state.hair_view_mode != "NORMAL" or has_hair_or_mesh),
            ], align="left", height=28)
            b.gap(4)
            b.buttons([
                ("polish_hair_layers", None, iface_(HAIR_POLISH_BTN), "secondary", has_hair_or_mesh),
                ("load_ref_images", None, iface_(REF_LOAD_BTN), "secondary", True),
            ], align="left", height=28)
            b.gap(4)
            b.buttons([
                ("run_audit", None, iface_(AUDIT_RUN_BTN), "secondary", state.has_mesh),
                ("export_audit_sheet", None, iface_(AUDIT_SHEET_BTN), "secondary", state.has_mesh),
                ("clear_audit", None, iface_(AUDIT_CLEAR_BTN), "secondary", state.overlay_active),
            ], align="left", height=28)
            b.gap(4)
            b.buttons([
                ("capture_turnaround_png", None, iface_(DIAG_TURNAROUND_BTN), "secondary", True),
                ("capture_silhouette_png", None, iface_(DIAG_SILHOUETTE_BTN), "secondary", True),
            ], align="left", height=28)

        b.gap(8)
        b.buttons([("done", None, iface_(DONE), "secondary", True)])
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _options(self):
        return {
            "kernel": self.kernel,
            "radius_deg": float(self.radius_deg),
            "mirror_x": self.mirror_x,
            "hair_layer": self.hair_layer,
        }

    def _dispatch_scene_action(self, action, host):
        self.open_choice = None
        self.error = ""
        ok, kind, title, body = self.source.apply(action, self._options(), host)
        if ok:
            self.status = (kind, title, body) if title else None
            self.error = ""
        else:
            self.error, self.status = title, None

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "toggle_rbf":
            self.rbf_open, self.open_choice = not self.rbf_open, None
        elif action == "toggle_audit":
            self.audit_open, self.open_choice = not self.audit_open, None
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
        elif action == "kernel":
            self.kernel, self.open_choice = value, None
        elif action == "radius_deg":
            self.radius_deg, self.open_choice = value, None
        elif action == "hair_layer":
            self.hair_layer, self.open_choice = value, None
            if self.source.snapshot().hair_view_mode == "SOLO":
                self._dispatch_scene_action("solo_hair_layer", host)
        elif action == "mirror_x":
            self.mirror_x = not self.mirror_x
        elif action in self.scene_actions:
            self._dispatch_scene_action(action, host)
        self._version += 1
        host.redraw()


def _picker_label(b, label):
    b.paragraph(iface_(label), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
