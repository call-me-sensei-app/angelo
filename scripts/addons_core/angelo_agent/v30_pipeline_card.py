# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OpenUSD Stage, Batch Pipeline, Engine Assets, Heavy Proxy & Deep EXR card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
    studio_command_palette as pal,
)
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_, plural_

KIND = "v30_pipeline"
WIDTH = 432

TITLE = n_("Pipeline, USD & Deep EXR")
SUBTITLE = n_("OpenUSD layers, batch flows, engine assets, heavy-scene proxies, checkpoints & Deep EXR.")
CHIP_ACTIVE = n_("Active: {name}")
ENGINE_LABEL = n_("Engine Asset Target")
OUT_LABEL = n_("Output Folder")
OUT_PH = n_("Project Exports/Pipeline folder")
CKPT_LABEL = n_("Scene Checkpoint Name")
CKPT_PH = n_("Checkpoint_01")
ENGINE_BTN = n_("Export Bridge")
PROXY_BTN = n_("Proxy Meshes")
RESTORE_BTN = n_("Restore Full")
SAVE_UNDO_BTN = n_("Save Undo")
REVERT_UNDO_BTN = n_("Revert Undo")
SAVE_CKPT_BTN = n_("Save Checkpoint")
RESTORE_CKPT_BTN = n_("Restore Checkpoint")
DONE = n_("Done")

ENGINE_CHOICES = (
    ("ALL", n_("Unity + Unreal + Godot")),
    ("UNITY", n_("Unity C# Bridge")),
    ("UNREAL", n_("Unreal DataAsset")),
    ("GODOT", n_("Godot 4 Tool Script")),
)
SLIDER_SPECS = {
    "poly_thresh": ("poly_thresh", 250, 50000, 500),
    "deep_slices": ("deep_slices", 2, 16, 2),
    "exr_frames": ("exr_frames", 1, 24, 1),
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
    scene_meshes: int = 0
    keep_clear: tuple = keep.NOTHING
    default_output_dir: str = ""


class V30PipelineCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "proxy_opt", "restore_full", "undo_save", "undo_revert",
        "export_engine", "deep_exr", "save_ckpt", "restore_ckpt",
    })

    def __init__(self, source):
        self.source = source
        self.engine = "ALL"
        self.poly_thresh = 1000
        self.deep_slices = 4
        self.exr_frames = 1
        self.usd_inplace = True
        self.output_field = FieldState()
        self.ckpt_field = FieldState(text="Checkpoint_01")
        self._fields = {"output": self.output_field, "ckpt": self.ckpt_field}
        self._seeded_output = False
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def editor_fields(self):
        return tuple(self._fields.values())

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def _sync_defaults(self, snap):
        if not self._seeded_output and not self.output_field.text and snap.default_output_dir:
            self.output_field.text = snap.default_output_dir
            self._seeded_output = True

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self._sync_defaults(snap)
        return (
            snap.mesh_name, snap.scene_meshes, snap.keep_clear, self.engine,
            self.poly_thresh, self.deep_slices, self.exr_frames, self.usd_inplace,
            self.output_field.text, self.output_field.editing,
            self.ckpt_field.text, self.ckpt_field.editing,
            self.open_choice, self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self.region_h = region_h
        self._sync_defaults(snap)
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, snap, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, snap):
        b.heading(join([iface_(TITLE), plural_(snap.scene_meshes, "{count} mesh in scene", "{count} meshes in scene")], card_fold.SEPARATOR),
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
        b.icon("v30_pipeline", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        chips = [(CHIP_DONE, plural_(snap.scene_meshes, "{count} mesh in scene", "{count} meshes in scene"))]
        if snap.mesh_name:
            chips.append((CHIP_DONE, iface_(CHIP_ACTIVE, name=snap.mesh_name)))
        b.chips(chips)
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
        b.paragraph(iface_(ENGINE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("engine", [(k, iface_(l)) for k, l in ENGINE_CHOICES], self.engine, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "engine", close_action="choice_close")
        b.gap(3)
        b.text_field("field", "output", self.output_field, placeholder=iface_(OUT_PH), label=iface_(OUT_LABEL))
        b.gap(3)
        b.slider("slider", "poly_thresh", iface_("Proxy Poly Threshold"), self.poly_thresh, 250, 50000, unit="")
        b.gap(2)
        b.slider("slider", "deep_slices", iface_("Deep EXR Slices"), self.deep_slices, 2, 16, unit="")
        b.gap(2)
        b.slider("slider", "exr_frames", iface_("Deep EXR Frame Span"), self.exr_frames, 1, 24, unit=" f")
        b.gap(2)
        b.toggle("toggle_usd", None, iface_("Live In-Place USD Stage Sync"), self.usd_inplace)
        b.gap(2)
        b.buttons([
            ("offload_bake", None, iface_("Send Bake to Server"), "secondary", True),
            ("offload_cloth", None, iface_("Send Cloth to Server"), "secondary", True),
            ("offload_config", None, iface_("Server Setup"), "secondary", True),
        ], align="left", height=24)
        b.gap(3)
        b.text_field("field", "ckpt", self.ckpt_field, placeholder=iface_(CKPT_PH), label=iface_(CKPT_LABEL))
        b.gap(5)
        b.buttons([
            ("export_engine", None, iface_(ENGINE_BTN), "primary", bool(snap.mesh_name)),
            ("deep_exr", None, iface_("Export Deep EXR"), "secondary", True),
            ("proxy_opt", None, iface_(PROXY_BTN), "secondary", True),
            ("restore_full", None, iface_(RESTORE_BTN), "secondary", True),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("save_ckpt", None, iface_(SAVE_CKPT_BTN), "secondary", True),
            ("restore_ckpt", None, iface_(RESTORE_CKPT_BTN), "secondary", True),
        ], align="left", height=26)
        b.gap(4)
        b.buttons([
            ("undo_save", None, iface_(SAVE_UNDO_BTN), "secondary", bool(snap.mesh_name)),
            ("undo_revert", None, iface_(REVERT_UNDO_BTN), "secondary", bool(snap.mesh_name)),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=28)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def key_event(self, event, host):
        if pal.card_field_key(self._fields, event):
            self._version += 1
            host.redraw()
            return True
        return False

    def act(self, action, value, host):
        if pal.card_field_act(self._fields, action, value):
            self.open_choice = None
            self._version += 1
            host.redraw()
            return
        pal.card_field_blur(self._fields)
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
        elif action == "engine":
            self.engine, self.open_choice = value, None
        elif action == "toggle_usd":
            self.usd_inplace = not self.usd_inplace
        elif action in {"offload_bake", "offload_cloth", "offload_config"}:
            import bpy
            from . import grant_guard
            if action == "offload_config":
                grant_guard.clicked(bpy.ops.angelo).server_offload_config("INVOKE_DEFAULT")
            else:
                jkind = "BAKE" if action == "offload_bake" else "CLOTH"
                grant_guard.clicked(bpy.ops.angelo).server_offload_run(
                    "INVOKE_DEFAULT",
                    job_kind=jkind, output_dir=self.output_field.text.strip(),
                )
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action in self.scene_actions:
            self.open_choice = None
            params = {
                "poly_thresh": int(self.poly_thresh),
                "deep_slices": int(self.deep_slices),
                "exr_frames": int(self.exr_frames),
                "usd_inplace": self.usd_inplace,
                "output_dir": self.output_field.text.strip(),
                "checkpoint_name": self.ckpt_field.text.strip() or "Checkpoint_01",
            }
            ok, kind, title, body = self.source.apply(action, self.engine, host, params=params)
            if ok:
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
