# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character Conform corner card (``card_host``): 3D Head+Body Conform & 2D Turnaround Silhouette Fit.

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL). Stays compact (<= 510 px collapsed)
with two collapsible disclosures so the 3D viewport stays clear while wrapping characters.
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit
from .ui_text import iface_, is_rtl, join, language, list_join, n_

KIND = "char_conform"
WIDTH = 420

TITLE = n_("Character Conform")
SELECT_BASE_HINT = n_("Select a clean base mesh (plus a target mesh or turnaround reference planes).")
NEED_TARGET_HINT = n_("Select a second target mesh for 3D Mesh or Hybrid mode, or switch to 2D Silhouette.")
NEED_REF_HINT = n_("Load turnaround reference images or planes for 2D Silhouette mode, or switch to 3D Mesh.")
BASE_SUMMARY = n_("Base: {name}")
TARGET_SUMMARY = n_("Target: {name}")
REF_VIEWS_SUMMARY = n_("Ref Views: {views}")
CHIP_REGION = n_("Region: {region}")
CHIP_RIG = n_("Rig: {name}")
CHIP_KEYS = n_("Shape Keys: {count}")
CHIP_PINS = n_("Pins: {count}")
CHIP_METRICS = n_("IoU {iou} · p95 {p95} mm")
MODE_LABEL = n_("Conform Mode")
REGION_LABEL = n_("Anatomy Region")
CONFORM_BTN = n_("Conform Character")
PIN_BTN = n_("Pin Landmarks")
RESTORE_BTN = n_("Restore")
SWAP_BTN = n_("Swap Base / Target")
TRANSFER_RIG_BTN = n_("Transfer Rig")
CLEAR_PINS_BTN = n_("Clear Pins")
BAKE_TEXTURES_BTN = n_("Bake Target Textures")
FACE_RIG_BTN = n_("Face Expressions")
TRANSFER_SECTION = n_("Transfer & Attachments")
TGL_FIT_RIG = n_("Fit Rig Joints")
TGL_SHAPE_KEYS = n_("Transfer Shape Keys")
TGL_PRESERVE_LOOPS = n_("Preserve Eye/Lip Loops")
TGL_MATCH_UV = n_("Match by UVs")
TGL_MIRROR = n_("Mirror L/R")
TGL_ATTACHMENTS = n_("Seat Eyes & Lashes")
TUNING_SECTION = n_("Fine-Tuning")
SURFACE_FIT_LABEL = n_("Surface Fit")
FREEZE_LABEL = n_("Freeze Region")
ITERATIONS_LABEL = n_("Iterations")
TGL_HEATMAP = n_("Show Error Heatmap")
TGL_WRITE_KEY = n_("Write as Shape Key")
TGL_REFIT_GARMENTS = n_("Auto-Refit Worn Garments")
DONE = n_("Done")

MODE_CHOICES = (
    ("MESH_3D", n_("3D Mesh")),
    ("SILHOUETTE_2D", n_("2D Silhouette")),
    ("HYBRID", n_("Hybrid")),
)

REGION_CHOICES = (
    ("AUTO", n_("Auto")),
    ("FULL_BODY", n_("Full Body")),
    ("HEAD", n_("Head")),
    ("BODY", n_("Body")),
)

SURFACE_FIT_CHOICES = (
    ("SOFT", n_("Soft")),
    ("BALANCED", n_("Balanced")),
    ("TIGHT_SCULPT", n_("Tight Sculpt")),
)

FREEZE_CHOICES = (
    ("NONE", n_("None")),
    ("HANDS", n_("Hands")),
    ("FACE", n_("Face")),
    ("HANDS_FEET", n_("Hands & Feet")),
    ("LOCK_GROUP", n_("Lock Group")),
)

ITERATION_CHOICES = (
    ("2", "2"),
    ("4", "4"),
    ("6", "6"),
)

_VIEW_LABELS = {
    "FRONT": n_("Front"),
    "BACK": n_("Back"),
    "LEFT": n_("Left"),
    "RIGHT": n_("Right"),
    "TOP": n_("Top"),
}

_REGION_LABELS = dict(REGION_CHOICES)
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
    """Live scene state shown in the Character Conform card."""

    source_name: str = ""
    target_name: str = ""
    ref_views: tuple = ()
    region: str = "AUTO"
    armature_name: str = ""
    shape_key_count: int = 0
    pin_count: int = 0
    has_backup: bool = False
    last_iou: float = -1.0
    last_p95_mm: float = -1.0
    garment_count: int = 0
    has_lock_group: bool = False
    has_heatmap: bool = False
    heatmap_visible: bool = False
    worst_region: str = ""
    keep_clear: tuple = keep.NOTHING

    @property
    def has_source(self):
        return bool(self.source_name)

    @property
    def has_target(self):
        return bool(self.target_name)

    @property
    def has_ref_views(self):
        return bool(self.ref_views)

    def can_conform(self, mode):
        if not self.has_source:
            return False
        if mode == "SILHOUETTE_2D":
            return self.has_ref_views
        return self.has_target


class CharConformCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "conform", "pin_landmarks", "restore", "swap_targets", "clear_pins", "toggle_heatmap",
        "bake_textures", "open_face_rig", "open_rig_transfer",
    })

    def __init__(self, source):
        self.source = source
        self.mode = "MESH_3D"
        self.region = "AUTO"
        self.fit_rig = True
        self.transfer_shape_keys = True
        self.preserve_loops = True
        self.match_by_uv = False
        self.symmetry_x = True
        self.seat_attachments = True
        self.projection_mode = "BALANCED"
        self.freeze_region = "NONE"
        self.iterations = "4"
        self.show_heatmap = False
        self.write_as_shape_key = False
        self.refit_garments = False
        self.transfer_open = False
        self.tuning_open = False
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
            state.source_name, state.target_name, state.ref_views, state.region, state.armature_name,
            state.shape_key_count, state.pin_count, state.has_backup, state.last_iou, state.last_p95_mm,
            state.garment_count, state.has_lock_group, state.has_heatmap, state.heatmap_visible,
            state.worst_region, state.keep_clear,
            self.mode, self.region, self.fit_rig, self.transfer_shape_keys, self.preserve_loops,
            self.match_by_uv, self.symmetry_x, self.seat_attachments, self.projection_mode, self.freeze_region,
            self.iterations, self.show_heatmap, self.write_as_shape_key, self.refit_garments,
            self.transfer_open, self.tuning_open, self.open_choice, self.status, self.error,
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
        if state.source_name:
            parts.append(state.source_name)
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

    def _build_summary_and_chips(self, b, state):
        parts = [iface_(BASE_SUMMARY, name=state.source_name)]
        if state.has_target:
            parts.append(iface_(TARGET_SUMMARY, name=state.target_name))
        elif state.has_ref_views:
            localized_views = [iface_(_VIEW_LABELS.get(str(v).upper(), _VIEW_LABELS["FRONT"])) for v in state.ref_views]
            parts.append(iface_(REF_VIEWS_SUMMARY, views=list_join(localized_views)))
        b.paragraph(join(parts, card_fold.SEPARATOR), 12.0, kit.TEXT, x=b.pad, leading=1.2)
        b.gap(3)
        reg_key = str(state.region or "AUTO").upper()
        reg_lbl = iface_(_REGION_LABELS.get(reg_key, _REGION_LABELS["AUTO"]))
        chips = [(CHIP_PREVIEW, iface_(CHIP_REGION, region=reg_lbl))]
        if state.armature_name:
            chips.append((CHIP_PREVIEW, iface_(CHIP_RIG, name=state.armature_name)))
        if state.shape_key_count > 0:
            chips.append((CHIP_PREVIEW, iface_(CHIP_KEYS, count=state.shape_key_count)))
        if state.pin_count > 0:
            chips.append((CHIP_DONE, iface_(CHIP_PINS, count=state.pin_count)))
        if state.last_iou >= 0.0 and state.last_p95_mm >= 0.0:
            chips.append((
                CHIP_DONE if state.last_iou >= 0.85 else CHIP_WARN,
                iface_(CHIP_METRICS, iou="%.3f" % state.last_iou, p95="%.1f" % state.last_p95_mm),
            ))
        b.chips(chips, gap=6)

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=14)
        if folded:
            return self._folded(b, state)

        top = b.y
        b.icon("char_conform", b.pad, b.y, 32)
        text_x = b.pad + 42 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 16.0, kit.TEXT, x=text_x, width=room, leading=1.2)
        b.header_bottom = max(b.y, top + 32 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(4)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(4)

        if not state.has_source:
            b.notice(INFO_KIND, iface_(SELECT_BASE_HINT))
        else:
            self._build_summary_and_chips(b, state)
            if not state.can_conform(self.mode):
                b.gap(3)
                hint = NEED_REF_HINT if self.mode == "SILHOUETTE_2D" else NEED_TARGET_HINT
                b.notice(INFO_KIND, iface_(hint))
        b.gap(4); b.rule(); b.gap(4)

        _picker_label(b, MODE_LABEL)
        self._choice(b, "mode", MODE_CHOICES, self.mode)
        b.gap(3)
        _picker_label(b, REGION_LABEL)
        self._choice(b, "region", REGION_CHOICES, self.region)
        b.gap(5)

        can_run = state.can_conform(self.mode)
        can_pin = bool(state.has_source and state.has_target)
        can_restore = bool(state.has_source and state.has_backup)
        b.buttons([
            ("conform", None, iface_(CONFORM_BTN), "primary", can_run),
            ("pin_landmarks", None, iface_(PIN_BTN), "secondary", can_pin),
            ("restore", None, iface_(RESTORE_BTN), "secondary", can_restore),
        ], align="left", size=12.5, height=28)

        util_btns = []
        if state.has_source and state.has_target:
            util_btns.append(("swap_targets", None, iface_(SWAP_BTN), "ghost", True))
            util_btns.append(("open_rig_transfer", None, iface_(TRANSFER_RIG_BTN), "ghost", True))
        if state.has_source and state.pin_count > 0:
            util_btns.append(("clear_pins", None, iface_(CLEAR_PINS_BTN), "ghost", True))
        if util_btns:
            b.gap(4)
            b.buttons(util_btns, align="left", size=12.0, height=26)

        if state.has_source and state.has_backup:
            next_btns = []
            if state.has_target:
                next_btns.append(("bake_textures", None, iface_(BAKE_TEXTURES_BTN), "ghost", True))
            reg_eff = str(state.region or self.region or "AUTO").upper()
            if reg_eff != "BODY" and self.region != "BODY":
                next_btns.append(("open_face_rig", None, iface_(FACE_RIG_BTN), "ghost", True))
            if next_btns:
                b.gap(3)
                b.buttons(next_btns, align="left", size=12.0, height=26)

        b.gap(4); b.rule(); b.gap(4)
        b.disclosure("toggle_transfer", iface_(TRANSFER_SECTION), self.transfer_open, size=12.5)
        if self.transfer_open:
            b.gap(4)
            not_sk = not self.write_as_shape_key
            b.toggle("fit_rig", None, iface_(TGL_FIT_RIG), self.fit_rig, enabled=bool(state.armature_name) and not_sk)
            b.toggle("transfer_shape_keys", None, iface_(TGL_SHAPE_KEYS), self.transfer_shape_keys,
                     enabled=(state.shape_key_count > 0) and not_sk)
            b.toggle("preserve_loops", None, iface_(TGL_PRESERVE_LOOPS), self.preserve_loops)
            b.toggle("match_by_uv", None, iface_(TGL_MATCH_UV), self.match_by_uv, enabled=(self.mode != "SILHOUETTE_2D"))
            b.toggle("symmetry_x", None, iface_(TGL_MIRROR), self.symmetry_x)
            b.toggle("seat_attachments", None, iface_(TGL_ATTACHMENTS), self.seat_attachments, enabled=not_sk)
        b.gap(4); b.rule(); b.gap(4)

        b.disclosure("toggle_tuning", iface_(TUNING_SECTION), self.tuning_open, size=12.5)
        if self.tuning_open:
            b.gap(4)
            _picker_label(b, SURFACE_FIT_LABEL)
            self._choice(b, "projection_mode", SURFACE_FIT_CHOICES, self.projection_mode)
            b.gap(3)
            _picker_label(b, FREEZE_LABEL)
            self._choice(b, "freeze_region", FREEZE_CHOICES, self.freeze_region)
            b.gap(3)
            _picker_label(b, ITERATIONS_LABEL)
            self._choice(b, "iterations", ITERATION_CHOICES, self.iterations)
            b.gap(3)
            b.toggle("toggle_heatmap", None, iface_(TGL_HEATMAP), bool(state.heatmap_visible),
                     enabled=bool(state.has_source and state.has_heatmap))
            b.toggle("write_as_shape_key", None, iface_(TGL_WRITE_KEY), self.write_as_shape_key)
            b.toggle("refit_garments", None, iface_(TGL_REFIT_GARMENTS), self.refit_garments,
                     enabled=(state.garment_count > 0) and not self.write_as_shape_key)

        b.gap(6)
        b.buttons([("done", None, iface_(DONE), "secondary", True)], height=28)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _options(self):
        return {
            "mode": self.mode,
            "region": self.region,
            "rig_fit": self.fit_rig,
            "transfer_shape_keys": self.transfer_shape_keys,
            "preserve_loops": self.preserve_loops,
            "match_by_uv": self.match_by_uv,
            "symmetry_x": self.symmetry_x,
            "auto_attachments": self.seat_attachments,
            "projection_mode": self.projection_mode,
            "freeze_region": self.freeze_region,
            "iterations": int(self.iterations),
            "show_heatmap": self.show_heatmap,
            "write_as_shape_key": self.write_as_shape_key,
            "refit_garments": self.refit_garments,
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
        elif action == "toggle_transfer":
            self.transfer_open, self.open_choice = not self.transfer_open, None
        elif action == "toggle_tuning":
            self.tuning_open, self.open_choice = not self.tuning_open, None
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
        elif action == "mode":
            self.mode, self.open_choice = value, None
        elif action == "region":
            self.region, self.open_choice = value, None
        elif action in ("projection_mode", "stiffness"):
            self.projection_mode, self.open_choice = value, None
        elif action == "freeze_region":
            self.freeze_region, self.open_choice = value, None
        elif action == "iterations":
            self.iterations, self.open_choice = str(value), None
        elif action == "toggle_heatmap":
            self.show_heatmap = not self.show_heatmap
            self._dispatch_scene_action("toggle_heatmap", host)
        elif action in ("fit_rig", "transfer_shape_keys", "preserve_loops", "match_by_uv",
                        "symmetry_x", "seat_attachments", "write_as_shape_key", "refit_garments"):
            setattr(self, action, not getattr(self, action))
        elif action in self.scene_actions:
            self._dispatch_scene_action(action, host)
        self._version += 1
        host.redraw()


def _picker_label(b, label):
    b.paragraph(iface_(label), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
