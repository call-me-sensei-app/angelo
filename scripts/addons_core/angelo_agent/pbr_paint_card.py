# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D PBR Layer Paint corner card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
    studio_command_palette as pal,
)
from .studios.pbr_paint_v2 import brush_tab as brush_ui
from .studios.pbr_paint_v2.presets import SMART_MATERIAL_PRESETS_V2
from .studios.weathering import card_section as weather_ui
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_, plural_

KIND = "pbr_paint"
WIDTH = 428

TITLE = n_("Materials & Paint")
SUBTITLE = n_("Tiled 4K/8K UDIM PBR layers, .abr painterly brushes, weathering & material manager.")
CHIP_NO_OBJ = n_("Select Mesh")
SMART_LABEL = n_("Smart Material (20 Presets)")
RES_LABEL = n_("Texture Resolution (UDIM)")
MASK_LABEL = n_("Smart Mask Source")
BLEND_LABEL = n_("Layer Blend Mode")
BRUSH_RAD_LABEL = n_("Brush Radius")
OPACITY_LABEL = n_("Layer Opacity")
MIRROR_LABEL = n_("Mirror X Brush Symmetry")
TRIPLANAR_LABEL = n_("Triplanar Projection (Seam-Free)")
STACK_LABEL = n_("Active Layers")
LAYER_FALLBACK = n_("Layer {num}")
BLEND_MIX_LABEL = n_("Mix")
BAKE_BTN = n_("Bake Maps")
ADD_FILL_BTN = n_("Add Fill")
ADD_PAINT_BTN = n_("Add Paint")
APPLY_SMART_BTN = n_("Apply Smart Mat")
COMPILE_BTN = n_("Compile Shader")
DONE = n_("Done")
TAB_CHOICES = (
    ("LAYERS", n_("Layers")),
    ("BRUSH", n_("Brush")),
    ("MATERIALS", n_("Materials")),
    ("WEATHERING", n_("Weathering")),
)
MAT_VIEW_LABEL = n_("Lossless Viewport Override")
MAT_SEARCH_LABEL = n_("Filter Scene Materials")
MAT_SEARCH_PH = n_("Filter by material name...")
MAT_FIND_DUP_BTN = n_("Find .001 Duplicates")
MAT_CONSOLIDATE_BTN = n_("Confirm Merge .001")
MAT_PURGE_BTN = n_("Purge Unused Slots")
MAT_SELECT_USERS_BTN = n_("Select Users")
MAT_NONE_HINT = n_("No matching scene materials.")
MAT_VIEW_CHOICES = (
    ("DEFAULT", n_("Default")),
    ("CLAY", n_("Clay")),
    ("WIREFRAME", n_("Wireframe")),
    ("TEXEL_DENSITY", n_("Texel")),
)

SMART_CHOICES = tuple((k, v["label"]) for k, v in SMART_MATERIAL_PRESETS_V2.items())
RES_CHOICES = (
    ("256", n_("256 px")),
    ("512", n_("512 px")),
    ("1024", n_("1K")),
    ("2048", n_("2K")),
    ("4096", n_("4K (Dirty-Tile)")),
)
MASK_CHOICES = (
    ("NONE", n_("None")),
    ("EDGE_WEAR", n_("Edge Wear (Curvature)")),
    ("GRUNGE", n_("Grunge (AO Cavity)")),
    ("DUST", n_("Dust (World Up)")),
    ("DRIP", n_("Rain Drip / Streaks")),
    ("CURVATURE_EDGES", n_("Edge Curvature")),
    ("AO_CAVITY", n_("AO Cavity")),
    ("THICKNESS", n_("Thickness")),
    ("MATERIAL_ID", n_("Material ID")),
)
BLEND_CHOICES = (
    ("MIX", n_("Mix")),
    ("HEIGHT_BLEND", n_("Height-Blend")),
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
    **weather_ui.WEATHERING_SLIDER_SPECS,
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
    mat_view_active: str = "DEFAULT"
    scene_materials: tuple = ()
    brush_presets: tuple = ()
    brush_tips: tuple = ()
    layers: tuple = ()  # tuple of (name, blend_mode, visible, opacity, layer_type)
    w_applied: bool = False
    w_has_masks: bool = False
    w_has_decay: bool = False
    w_preset: str = ""
    w_strength: float = 0.0
    w_rust: float = 0.0
    w_moss: float = 0.0
    w_grime: float = 0.0
    w_damp: float = 0.0
    w_peel: float = 0.0
    w_dust: float = 0.0
    w_erosion: float = 0.0
    w_dent: float = 0.0
    w_ground: str = ""
    w_contacts: tuple = ()
    sc_applied: bool = False
    sc_preset: str = ""
    sc_badge: str = ""
    sc_fidelity: str = ""
    sc_amount: float = 0.0
    sc_density: float = 0.55
    sc_width_mm: float = 0.45
    sc_length_mm: float = 45.0
    sc_direction_deg: float = 0.0
    sc_spread: float = 0.35
    sc_curvature: float = 0.25
    sc_anisotropy: float = 0.88
    sc_roughness: float = 0.22
    sc_relief: float = 0.15


class PbrPaintCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "bake_maps", "add_fill", "add_paint", "paint_brush", "apply_smart", "compile",
        "layer_vis", "layer_up", "layer_down", "layer_remove",
        "import_brushes", "save_brush_preset", "delete_brush_preset",
        "mat_find_dups", "mat_consolidate", "mat_purge_slots", "mat_select_users", "mat_assign", "mat_set_view",
        *weather_ui.WEATHERING_SCENE_ACTIONS,
    })

    def __init__(self, source):
        self.source = source
        self.active_tab = "LAYERS"
        self.mat_view_mode = "DEFAULT"
        self._synced_view = False
        self.mat_search_field = FieldState()
        self._fields = {"mat_search": self.mat_search_field}
        self.smart_preset = "WORN_STEEL"
        self.tex_res = "512"
        self.mask_source = "NONE"
        self.blend_mode = "MIX"
        self.stencil = "ROUND_SOFT"
        self.triplanar = False
        self.brush_radius = 0.08
        self.opacity = 1.0
        self.mirror_x = True
        self.selected_layer = ""
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0
        weather_ui.init_weathering_state(self)
        brush_ui.init_brush_state(self)

    def editor_fields(self):
        return tuple(self._fields.values())

    def select_target_tab(self, target_tab):
        tok = str(target_tab or "").strip().upper()
        if tok in ("MATERIALS", "MATERIAL_MANAGER"):
            self.active_tab = "MATERIALS"
        elif tok in ("BRUSH", "PAINT"):
            self.active_tab = "BRUSH"
        elif tok in ("WEATHERING", "AGE", "DAMAGE"):
            self.active_tab = "WEATHERING"
        elif tok in ("SCRATCHES", "ANISOTROPIC_SCRATCHES"):
            self.active_tab = "WEATHERING"
            self.w_subtab = "SCRATCHES"
        elif tok == "LAYERS":
            self.active_tab = "LAYERS"
        self.open_choice = None
        self._version += 1

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def _active_layer_name(self, snap):
        names = [row[0] for row in snap.layers]
        if self.selected_layer and self.selected_layer in names:
            return self.selected_layer
        return snap.top_layer_name

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        if not self._synced_view:
            self.mat_view_mode = snap.mat_view_active or "DEFAULT"
            self._synced_view = True
        weather_ui.sync_weathering_from_snap(self, snap)
        return (
            snap.object_name, snap.layer_count, snap.keep_clear, snap.mat_view_active, snap.scene_materials,
            snap.brush_presets, snap.brush_tips, snap.layers, self.selected_layer,
            self.active_tab, self.mat_view_mode, self.mat_search_field.text, self.mat_search_field.editing,
            self.smart_preset, self.tex_res, self.mask_source, self.blend_mode,
            self.stencil, self.triplanar, self.brush_radius, self.opacity, self.mirror_x,
            weather_ui.weathering_version_tuple(self, snap),
            brush_ui.brush_version_tuple(self),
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
        b.buttons([
            ("tab_select", k, iface_(l), "primary" if self.active_tab == k else "secondary", True)
            for k, l in TAB_CHOICES
        ], align="left", height=24)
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
        if self.active_tab == "WEATHERING":
            weather_ui.build_weathering_tab(b, self, snap, DONE)
            b.collapse_button("collapse", False)
            b.close_button("done")
            return b
        if self.active_tab == "MATERIALS":
            return self._build_materials_tab(b, snap)
        if self.active_tab == "BRUSH":
            return brush_ui.build_brush_tab(
                self, b, snap, self.region_h or 720, scale,
                brush_rad_label=BRUSH_RAD_LABEL, mirror_label=MIRROR_LABEL,
                triplanar_label=TRIPLANAR_LABEL, bake_btn=BAKE_BTN, done_btn=DONE,
            )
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
        b.gap(2)
        b.toggle("toggle_triplanar", None, iface_(TRIPLANAR_LABEL), self.triplanar)
        if snap.layer_count > 0:
            b.gap(4)
            b.paragraph(iface_(STACK_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            active_ln = self._active_layer_name(snap)
            rows = list(reversed(snap.layers[-4:])) if snap.layers else [(
                snap.top_layer_name or iface_(LAYER_FALLBACK, num=snap.layer_count),
                snap.top_layer_blend, snap.top_layer_visible, snap.top_layer_opacity, "PAINT",
            )]
            for lname, lblend, lvis, lopac, _ltype in rows:
                blend_lbl = iface_(BLEND_MIX_LABEL) if lblend == "MIX" else lblend
                b.stack_row(lname, lname, visible=lvis, blend_label=blend_lbl, opacity=lopac, selected=(lname == active_ln))
                b.gap(2)
        b.gap(4)
        b.buttons([
            ("bake_maps", None, iface_(BAKE_BTN), "secondary", bool(snap.object_name)),
            ("add_fill", None, iface_(ADD_FILL_BTN), "secondary", bool(snap.object_name)),
            ("add_paint", None, iface_(ADD_PAINT_BTN), "secondary", bool(snap.object_name)),
            ("paint_brush", None, iface_("Paint"), "secondary", bool(snap.object_name)),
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

    def _build_materials_tab(self, b, snap):
        b.paragraph(iface_(MAT_VIEW_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("mat_set_view", [(k, iface_(l)) for k, l in MAT_VIEW_CHOICES], self.mat_view_mode, width=b.inner)
        b.gap(5)
        b.text_field("field", "mat_search", self.mat_search_field, placeholder=iface_(MAT_SEARCH_PH), label=iface_(MAT_SEARCH_LABEL))
        b.gap(4)
        q_mat = self.mat_search_field.text.strip().lower()
        shown = [m for m in snap.scene_materials if not q_mat or q_mat in m[0].lower()][:4]
        if not shown:
            b.paragraph(iface_(MAT_NONE_HINT), 11.5, kit.MUTED, leading=1.2)
        else:
            for mname, users in shown:
                b.buttons([
                    ("mat_assign", mname, f"{mname} ({users})", "secondary", bool(snap.object_name)),
                    ("mat_select_users", mname, iface_(MAT_SELECT_USERS_BTN), "secondary", True),
                ], align="left", height=24)
                b.gap(2)
        b.gap(4)
        b.buttons([
            ("mat_find_dups", None, iface_(MAT_FIND_DUP_BTN), "secondary", True),
            ("mat_consolidate", None, iface_(MAT_CONSOLIDATE_BTN), "primary", True),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("mat_purge_slots", None, iface_(MAT_PURGE_BTN), "secondary", True),
            ("mat_select_users", None, iface_(MAT_SELECT_USERS_BTN), "secondary", bool(snap.object_name)),
            ("open_scratches_subtab", None, iface_("Scratches"), "secondary", True),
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
        elif action == "tab_select":
            self.active_tab = value if value in ("LAYERS", "BRUSH", "MATERIALS", "WEATHERING") else "LAYERS"
        elif action == "open_scratches_subtab":
            self.active_tab = "WEATHERING"
            self.w_subtab = "SCRATCHES"
            self.open_choice = None
        elif weather_ui.handle_weathering_act(self, action, value):
            pass
        elif action in ("smart_preset", "tex_res", "mask_source", "blend_mode", "stencil"):
            setattr(self, action, value)
            self.open_choice = None
        elif action == "toggle_mirror":
            self.mirror_x = not self.mirror_x
        elif action == "toggle_triplanar":
            self.triplanar = not self.triplanar
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            weather_ui.handle_weathering_slider(self, action, value, host)
        elif brush_ui.handle_brush_act(self, action, value):
            pass
        elif action == "layer_select":
            if value:
                self.selected_layer = str(value)
            self.status = None
        elif action in self.scene_actions:
            self.open_choice = None
            if action == "mat_set_view" and value:
                self.mat_view_mode = str(value)
            target_layer = str(value) if (action in {"layer_vis", "layer_up", "layer_down", "layer_remove"} and value) else self.selected_layer
            params = {
                "layer_name": target_layer, "paint_target": self.paint_target, "channels": self.paint_channels,
                "radius_space": self.radius_space, "brush_radius": self.brush_radius,
                "brush_hardness": self.brush_hardness, "brush_flow": self.brush_flow,
                "stroke_opacity": self.stroke_opacity, "opacity": self.opacity,
                "roughness": self.pbr_roughness, "metallic": self.pbr_metallic, "height_offset": self.pbr_height,
                "mirror_x": self.mirror_x, "triplanar": self.triplanar, "stencil": self.stencil,
                "brush_preset": self.brush_preset, "brush_config": brush_ui.serialize_brush_config(self),
                "fg_color": list(self.fg_color), "bg_color": list(self.bg_color),
                "smoothing_px": self.smoothing_px, "dyn_locks": sorted(self.dyn_locks),
                "resolution": int(self.tex_res), "mask_source": self.mask_source, "blend_mode": self.blend_mode,
                "mat_view_mode": self.mat_view_mode,
                "material_name": str(value) if (action in ("mat_assign", "mat_select_users") and value) else "",
                **weather_ui.weathering_params(self),
            }
            ok, kind, title, body = self.source.apply(action, self.smart_preset, host, params=params)
            if ok:
                if action == "delete_brush_preset":
                    self.brush_preset = "ROUND_SOFT"
                    brush_ui.handle_brush_act(self, "reset_brush_preset", None)
                self.status, self.error = ((kind, title, body), "")
                if action in ("w_apply_recipe", "w_remove", "w_apply_scratches", "w_remove_scratches"):
                    self._synced_w_obj = None
                if action == "w_sc_before_toggle":
                    self.sc_before_active = not self.sc_before_active
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
