# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D PBR Layer Paint corner card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, studio_card_controls as ctrl
from .ui_text import iface_, is_rtl, join, language, n_, plural_

KIND = "pbr_paint"
WIDTH = 420

TITLE = n_("3D PBR Layer Painter")
SUBTITLE = n_("Non-destructive Base Color, Roughness, Metallic, Height & Normal layers.")
CHIP_NO_OBJ = n_("Select Mesh")
SMART_LABEL = n_("Material Preset")
RES_LABEL = n_("Texture Resolution")
MASK_LABEL = n_("Procedural Mask Source")
BLEND_LABEL = n_("Layer Blend Mode")
BRUSH_RAD_LABEL = n_("Brush Radius")
OPACITY_LABEL = n_("Layer Opacity")
MIRROR_LABEL = n_("Mirror X Brush Symmetry")
STACK_LABEL = n_("Active Layers")
LAYER_FALLBACK = n_("Layer {num}")
BLEND_MIX_LABEL = n_("Mix")
BAKE_BTN = n_("Bake Maps")
ADD_FILL_BTN = n_("Add Fill Layer")
APPLY_SMART_BTN = n_("Apply Preset")
COMPILE_BTN = n_("Compile Shader")
DONE = n_("Done")

SMART_CHOICES = (
    ("WORN_STEEL", n_("Worn Steel")),
    ("STYLIZED_LEATHER", n_("Stylized Leather")),
    ("PAINTED_CERAMIC", n_("Painted Ceramic")),
    ("ANIME_FABRIC_WEAVE", n_("Anime Fabric Weave")),
)
RES_CHOICES = (
    ("256", n_("256 px")),
    ("512", n_("512 px")),
    ("1024", n_("1K")),
    ("2048", n_("2K")),
)
MASK_CHOICES = (
    ("NONE", n_("None")),
    ("CURVATURE_EDGES", n_("Edge Curvature")),
    ("AO_CAVITY", n_("AO Cavity")),
    ("THICKNESS", n_("Thickness")),
    ("MATERIAL_ID", n_("Material ID")),
)
BLEND_CHOICES = (
    ("MIX", n_("Mix")),
    ("MULTIPLY", n_("Multiply")),
    ("ADD", n_("Add")),
    ("SCREEN", n_("Screen")),
    ("OVERLAY", n_("Overlay")),
)
SMART_SWATCHES = (
    ("WORN_STEEL", n_("Steel"), (0.46, 0.49, 0.52, 1.0)),
    ("STYLIZED_LEATHER", n_("Leather"), (0.38, 0.21, 0.12, 1.0)),
    ("PAINTED_CERAMIC", n_("Ceramic"), (0.82, 0.25, 0.22, 1.0)),
    ("ANIME_FABRIC_WEAVE", n_("Weave"), (0.18, 0.28, 0.52, 1.0)),
)
SLIDER_SPECS = {
    "brush_radius": ("brush_radius", 0.01, 0.35, 0.02),
    "opacity": ("opacity", 0.05, 1.0, 0.1),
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
    object_name: str = ""
    layer_count: int = 0
    keep_clear: tuple = keep.NOTHING
    top_layer_name: str = ""
    top_layer_blend: str = "MIX"
    top_layer_visible: bool = True
    top_layer_opacity: float = 1.0


class PbrPaintCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({"bake_maps", "add_fill", "paint_brush", "apply_smart", "compile",
                               "layer_vis", "layer_up", "layer_down", "layer_remove"})

    def __init__(self, source):
        self.source = source
        self.smart_preset = "WORN_STEEL"
        self.tex_res = "512"
        self.mask_source = "NONE"
        self.blend_mode = "MIX"
        self.brush_radius = 0.08
        self.opacity = 1.0
        self.mirror_x = True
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
            snap.object_name, snap.layer_count, snap.keep_clear,
            self.smart_preset, self.tex_res, self.mask_source, self.blend_mode,
            self.brush_radius, self.opacity, self.mirror_x,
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
        b.heading(join([iface_(TITLE), snap.object_name or iface_(CHIP_NO_OBJ)], card_fold.SEPARATOR),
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
        b.icon("pbr_paint", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        b.chips([
            (CHIP_DONE if snap.object_name else CHIP_WARN, snap.object_name or iface_(CHIP_NO_OBJ)),
            (CHIP_DONE, plural_(snap.layer_count, "{count} layer", "{count} layers")),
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
        b.paragraph(iface_(SMART_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.swatch_strip("smart_preset", [(k, iface_(l), c) for k, l, c in SMART_SWATCHES], self.smart_preset)
        b.gap(4)
        b.choice("smart_preset", [(k, iface_(l)) for k, l in SMART_CHOICES], self.smart_preset, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "smart_preset", close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(RES_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("tex_res", [(k, iface_(l)) for k, l in RES_CHOICES], self.tex_res, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "tex_res", close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(MASK_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("mask_source", [(k, iface_(l)) for k, l in MASK_CHOICES], self.mask_source, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "mask_source", close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(BLEND_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("blend_mode", [(k, iface_(l)) for k, l in BLEND_CHOICES], self.blend_mode, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "blend_mode", close_action="choice_close")
        b.gap(3)
        b.slider("slider", "brush_radius", iface_(BRUSH_RAD_LABEL), self.brush_radius, 0.01, 0.35, unit=" uv")
        b.gap(2)
        b.slider("slider", "opacity", iface_(OPACITY_LABEL), self.opacity, 0.05, 1.0, unit="")
        b.gap(2)
        b.toggle("toggle_mirror", None, iface_(MIRROR_LABEL), self.mirror_x)
        if snap.layer_count > 0:
            b.gap(4)
            b.paragraph(iface_(STACK_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            row_title = snap.top_layer_name or iface_(LAYER_FALLBACK, num=snap.layer_count)
            blend_lbl = iface_(BLEND_MIX_LABEL) if snap.top_layer_blend == "MIX" else snap.top_layer_blend
            b.stack_row("top_layer", row_title, visible=snap.top_layer_visible,
                        blend_label=blend_lbl, opacity=snap.top_layer_opacity, selected=True)
        b.gap(5)
        b.buttons([
            ("bake_maps", None, iface_(BAKE_BTN), "secondary", bool(snap.object_name)),
            ("add_fill", None, iface_(ADD_FILL_BTN), "secondary", bool(snap.object_name)),
            ("paint_brush", None, iface_("Paint Brush"), "secondary", bool(snap.object_name)),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("apply_smart", None, iface_(APPLY_SMART_BTN), "primary", bool(snap.object_name)),
            ("compile", None, iface_(COMPILE_BTN), "secondary", bool(snap.object_name)),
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
        elif action == "smart_preset":
            self.smart_preset, self.open_choice = value, None
        elif action == "tex_res":
            self.tex_res, self.open_choice = value, None
        elif action == "mask_source":
            self.mask_source, self.open_choice = value, None
        elif action == "blend_mode":
            self.blend_mode, self.open_choice = value, None
        elif action == "toggle_mirror":
            self.mirror_x = not self.mirror_x
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action == "layer_select":
            self.status = None
        elif action in self.scene_actions:
            self.open_choice = None
            params = {
                "brush_radius": self.brush_radius,
                "opacity": self.opacity,
                "mirror_x": self.mirror_x,
                "resolution": int(self.tex_res),
                "mask_source": self.mask_source,
                "blend_mode": self.blend_mode,
            }
            ok, kind, title, body = self.source.apply(action, self.smart_preset, host, params=params)
            if ok:
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
