# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Geodesic Voxel Skinning, Weight Layers & Cached Playback corner card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, studio_card_controls as ctrl
from .ui_text import iface_, is_rtl, join, language, n_, plural_

KIND = "skin_voxel"
WIDTH = 420

TITLE = n_("Geodesic Skinning & Playback")
SUBTITLE = n_("No-bleed voxel heat binding, non-destructive weight layers & cached playback.")
CHIP_NO_RIG = n_("Select Mesh + Armature")
CHIP_BOUND = n_("{mesh} -> {arm}")
RES_LABEL = n_("Voxel Grid Resolution")
BIND_MODE_LABEL = n_("Skin Bind Algorithm")
BIND_BTN = n_("Voxel Bind")
INIT_BTN = n_("Init / Bake Layers")
MIRROR_BTN = n_("Mirror X")
CACHE_BTN = n_("Warm Playback Cache")
DONE = n_("Done")

RES_CHOICES = (
    ("16", n_("Fast 16x16x16")),
    ("24", n_("Balanced 24x24x24")),
    ("36", n_("Detailed 36x36x36")),
)
BIND_MODES = (
    ("GEODESIC_VOXEL", n_("Geodesic Voxel")),
    ("HYBRID_HEAT", n_("Hybrid Heat")),
)
SLIDER_SPECS = {
    "falloff": ("falloff", 1.0, 10.0, 0.5),
    "max_influences": ("max_influences", 1, 8, 1),
    "cache_step": ("cache_step", 1, 4, 1),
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
    armature_name: str = ""
    layer_count: int = 0
    keep_clear: tuple = keep.NOTHING
    cache_fraction: float = 0.0


class SkinVoxelCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({"voxel_bind", "init_bake", "mirror_x", "warm_cache"})

    def __init__(self, source):
        self.source = source
        self.voxel_res = "24"
        self.bind_mode = "GEODESIC_VOXEL"
        self.falloff = 4.0
        self.max_influences = 4
        self.cache_step = 1
        self.bg_cache = True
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
            snap.mesh_name, snap.armature_name, snap.layer_count, snap.keep_clear,
            self.voxel_res, self.bind_mode, self.falloff, self.max_influences, self.cache_step,
            self.bg_cache, self.open_choice, self.status, self.error, self.fold.folded,
            SESSION["anchor"], self._version, language(),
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
        b.heading(join([iface_(TITLE), snap.mesh_name or iface_(CHIP_NO_RIG)], card_fold.SEPARATOR),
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
        b.icon("skin_voxel", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        has_both = bool(snap.mesh_name and snap.armature_name)
        b.chips([
            (CHIP_DONE if has_both else CHIP_WARN,
             iface_(CHIP_BOUND, mesh=snap.mesh_name, arm=snap.armature_name) if has_both else iface_(CHIP_NO_RIG)),
            (CHIP_DONE, plural_(snap.layer_count, "{count} weight layer", "{count} weight layers")),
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
        b.paragraph(iface_(RES_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("voxel_res", [(k, iface_(l)) for k, l in RES_CHOICES], self.voxel_res, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "voxel_res", close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(BIND_MODE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("bind_mode", [(k, iface_(l)) for k, l in BIND_MODES], self.bind_mode, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "bind_mode", close_action="choice_close")
        b.gap(3)
        b.slider("slider", "falloff", iface_("Heat Diffusion Falloff"), self.falloff, 1.0, 10.0, unit="")
        b.gap(2)
        b.slider("slider", "max_influences", iface_("Max Bone Influences"), self.max_influences, 1, 8, unit="")
        b.gap(2)
        b.slider("slider", "cache_step", iface_("Cache Frame Step"), self.cache_step, 1, 4, unit=" f")
        b.gap(2)
        b.toggle("toggle_bg_cache", None, iface_("Background Timeline Caching"), self.bg_cache)
        b.gap(4)
        b.progress_bar(iface_("Playback Cache Warmup"), snap.cache_fraction)
        b.gap(5)
        b.buttons([
            ("voxel_bind", None, iface_(BIND_BTN), "primary", has_both),
            ("init_bake", None, iface_(INIT_BTN), "secondary", bool(snap.mesh_name)),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("mirror_x", None, iface_(MIRROR_BTN), "secondary", bool(snap.mesh_name)),
            ("warm_cache", None, iface_(CACHE_BTN), "secondary", True),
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
        elif action == "voxel_res":
            self.voxel_res, self.open_choice = value, None
        elif action == "bind_mode":
            self.bind_mode, self.open_choice = value, None
        elif action == "toggle_bg_cache":
            self.bg_cache = not self.bg_cache
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action in self.scene_actions:
            self.open_choice = None
            params = {
                "falloff": float(self.falloff),
                "bind_mode": self.bind_mode,
                "max_influences": int(self.max_influences),
                "cache_step": int(self.cache_step),
                "bg_cache": self.bg_cache,
            }
            ok, kind, title, body = self.source.apply(action, int(self.voxel_res), host, params=params)
            if ok:
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
