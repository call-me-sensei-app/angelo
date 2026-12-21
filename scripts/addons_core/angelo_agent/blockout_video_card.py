# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blockout Video Guides corner card (``card_host``): multi-pass video-gen reference exporter.

Imports NO ``bpy`` and NO ``numpy`` (NO_NUMPY_OK).
"""

from dataclasses import dataclass

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
    studio_command_palette as pal,
)
from .blockout_video_spec import BLOCKOUT_CAMERA_MOVES, BLOCKOUT_PASSES, BLOCKOUT_PRESETS
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "blockout_video"
WIDTH = 436

TITLE = n_("Blockout Video Guides")
CHIP_FRAMES = n_("{count} frames")
CHIP_CAMERA = n_("Cam: {name}")
CHIP_NO_CAMERA = n_("Auto Cam")
SUBTITLE = n_("Export synchronized multi-pass blockout guides for downstream video generation.")
PRESET_LABEL = n_("Quick Preset")
PASSES_LABEL = n_("Reference Passes")
MOVE_LABEL = n_("Camera Move")
RES_LABEL = n_("Output Resolution")
OUT_LABEL = n_("Output Folder")
OUT_PH = n_("Project Exports/Blockout folder")
DEPTH_INVERT_LABEL = n_("Invert Depth (Near=Bright)")
EDGE_INVERT_LABEL = n_("White Edges on Black")
USE_CACHE_LABEL = n_("Use Frame Cache")
EXPORT_MP4_LABEL = n_("Stitch H.264 MP4s")
BURN_COUNTER_LABEL = n_("Burn Frame Counter & Hash")
ADVANCED_LABEL = n_("Advanced Render & Edge Options")
FPS_LABEL = n_("Frame Rate (FPS)")
EDGE_THRESH_LABEL = n_("Edge Threshold")
EXPORT_BTN = n_("Export Blockout Guides")
DONE = n_("Done")

PASS_LABELS = {
    "COLOR": n_("Color"),
    "CLAY": n_("Clay"),
    "COLOR_ID": n_("Color ID"),
    "CEL": n_("Cel"),
    "DEPTH": n_("Linear Depth"),
    "CAMERA_NORMAL": n_("Cam Normal"),
    "EDGE": n_("Crisp Edge"),
}
PRESET_CHOICES = (
    ("VIDEO_GEN_5PASS", n_("5-Pass Full Guide")),
    ("VIDEO_GEN_4PASS", n_("4-Pass Control")),
    ("COLOR_CLAY_CEL", n_("Color + Clay + Cel")),
    ("ANIME_LINE_CONTROL", n_("Anime Line + Depth")),
    ("CLAY_AND_DEPTH", n_("Clay + Depth")),
    ("CUSTOM", n_("Custom Selection")),
)
MOVE_CHOICES = (
    ("SCENE_CAMERA", n_("Scene Camera")),
    ("TURNTABLE", n_("Turntable")),
    ("ORBIT", n_("Orbit")),
    ("DOLLY", n_("Dolly")),
    ("CRANE", n_("Crane")),
)
RES_CHOICES = (
    ("768x432", n_("768x432")),
    ("1024x576", n_("1024x576")),
    ("1280x720", n_("720p HD")),
    ("1920x1080", n_("1080p Full HD")),
)
SLIDER_SPECS = {
    "fps": ("fps", 12, 60, 6),
    "edge_threshold": ("edge_threshold", 0.05, 0.80, 0.05),
}

INFO_KIND, ERROR_KIND = "info", "error"  # i18n: ui_kit_status notice kinds
CHIP_DONE, CHIP_PREVIEW, CHIP_WARN = "done", "preview", "needs_you"  # i18n: ui_kit_status chip kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    camera_name: str = ""
    frame_start: int = 1
    frame_end: int = 24
    fps: int = 24
    keep_clear: tuple = keep.NOTHING
    default_output_dir: str = ""


class BlockoutGuideCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({"export"})

    def __init__(self, source):
        self.source = source
        self.passes = set(BLOCKOUT_PRESETS["VIDEO_GEN_5PASS"])
        self.preset = "VIDEO_GEN_5PASS"
        self.camera_move = BLOCKOUT_CAMERA_MOVES[0]
        self.res_preset = "768x432"
        self.fps = 24
        self.edge_threshold = 0.18
        self.invert_depth = True
        self.edge_invert = True
        self.use_frame_store = True
        self.export_mp4 = True
        self.burn_frame_counter = False
        self.advanced_open = False
        self.output_field = FieldState()
        self._fields = {"output": self.output_field}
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
            snap.camera_name, snap.frame_start, snap.frame_end, snap.fps, snap.keep_clear,
            tuple(sorted(self.passes)), self.preset, self.camera_move, self.res_preset,
            self.fps, self.edge_threshold, self.invert_depth, self.edge_invert, self.use_frame_store, self.export_mp4,
            self.burn_frame_counter, self.advanced_open,
            self.output_field.text, self.output_field.editing,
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
        cam = iface_(CHIP_CAMERA, name=snap.camera_name) if snap.camera_name else iface_(CHIP_NO_CAMERA)
        b.heading(join([iface_(TITLE), cam], card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _choice(self, b, key, choices, current):
        b.choice(
            key, [(k, iface_(lbl)) for k, lbl in choices], current, "choice_open",
            open=lambda k=key: not self.fold.folded and self.open_choice == k,
            close_action="choice_close",
        )

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, snap)

        top = b.y
        b.icon("blockout_video", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=room, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s

        count = max(1, snap.frame_end - snap.frame_start + 1)
        b.chips([
            (CHIP_DONE if snap.camera_name else CHIP_WARN,
             iface_(CHIP_CAMERA, name=snap.camera_name) if snap.camera_name else iface_(CHIP_NO_CAMERA)),
            (CHIP_PREVIEW, iface_(CHIP_FRAMES, count=count)),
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

        b.paragraph(iface_(PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        self._choice(b, "preset", PRESET_CHOICES, self.preset)
        b.gap(4)

        b.paragraph(iface_(PASSES_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.buttons([
            ("toggle_pass", p, iface_(PASS_LABELS[p]), "primary" if p in self.passes else "secondary", True)
            for p in BLOCKOUT_PASSES[:4]
        ], align="left", height=26)
        b.gap(3)
        b.buttons([
            ("toggle_pass", p, iface_(PASS_LABELS[p]), "primary" if p in self.passes else "secondary", True)
            for p in BLOCKOUT_PASSES[4:]
        ], align="left", height=26)
        b.gap(4)

        b.paragraph(iface_(MOVE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        self._choice(b, "camera_move", MOVE_CHOICES, self.camera_move)
        b.gap(4)

        b.paragraph(iface_(RES_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        self._choice(b, "res_preset", RES_CHOICES, self.res_preset)
        b.gap(3)

        b.slider("slider", "fps", iface_(FPS_LABEL), self.fps, 12, 60, unit=" fps")
        b.gap(3)
        b.text_field("field", "output", self.output_field, placeholder=iface_(OUT_PH), label=iface_(OUT_LABEL))
        b.gap(3)

        b.toggle("toggle_counter", None, iface_(BURN_COUNTER_LABEL), self.burn_frame_counter)
        b.gap(2)
        b.toggle("toggle_cache", None, iface_(USE_CACHE_LABEL), self.use_frame_store)
        b.gap(2)
        b.toggle("toggle_mp4", None, iface_(EXPORT_MP4_LABEL), self.export_mp4)
        b.gap(3)
        b.disclosure("toggle_advanced", iface_(ADVANCED_LABEL), self.advanced_open)
        if self.advanced_open:
            b.gap(3)
            b.slider("slider", "edge_threshold", iface_(EDGE_THRESH_LABEL), self.edge_threshold, 0.05, 0.80, unit="")
            b.gap(2)
            b.toggle("toggle_depth", None, iface_(DEPTH_INVERT_LABEL), self.invert_depth)
            b.gap(2)
            b.toggle("toggle_edge", None, iface_(EDGE_INVERT_LABEL), self.edge_invert)
        b.gap(6)
        b.buttons([
            ("export", None, iface_(EXPORT_BTN), "primary", True),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=30)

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
            if value is None or self.open_choice == value:
                self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "preset":
            self.preset = value
            if value in BLOCKOUT_PRESETS:
                self.passes = set(BLOCKOUT_PRESETS[value])
            self.open_choice = None
        elif action == "camera_move":
            self.camera_move = value
            self.open_choice = None
        elif action == "res_preset":
            self.res_preset = value
            self.open_choice = None
        elif action == "toggle_pass":
            if value in self.passes and len(self.passes) > 1:
                self.passes.remove(value)
            else:
                self.passes.add(value)
            self.preset = "CUSTOM"
        elif action == "toggle_depth":
            self.invert_depth = not self.invert_depth
        elif action == "toggle_edge":
            self.edge_invert = not self.edge_invert
        elif action == "toggle_mp4":
            self.export_mp4 = not self.export_mp4
        elif action == "toggle_cache":
            self.use_frame_store = not self.use_frame_store
        elif action == "toggle_counter":
            self.burn_frame_counter = not self.burn_frame_counter
        elif action == "toggle_advanced":
            self.advanced_open = not self.advanced_open
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action == "export":
            self.open_choice = None
            self.error = ""
            rw, rh = (int(tok) for tok in self.res_preset.split("x", 1))
            ok, kind, title, body = self.source.apply(
                "export", None,
                {
                    "passes": tuple(p for p in BLOCKOUT_PASSES if p in self.passes),
                    "camera_move": self.camera_move,
                    "width": rw,
                    "height": rh,
                    "fps": int(self.fps),
                    "edge_threshold": float(self.edge_threshold),
                    "output_dir": self.output_field.text.strip(),
                    "invert_depth": self.invert_depth,
                    "edge_invert": self.edge_invert,
                    "use_frame_store": self.use_frame_store,
                    "export_mp4": self.export_mp4,
                    "burn_frame_counter": self.burn_frame_counter,
                },
                host,
            )
            if ok:
                self.status, self.error = ((kind, title, body) if title else None), ""
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
