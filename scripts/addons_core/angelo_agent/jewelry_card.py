# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Jewelry Studio corner card: 3-tab bench workflow for rings, gems/settings & casting preflight (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
    studio_command_palette as pal,
)
from .jewelry_card_spec import *  # noqa: F401,F403
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    active_name: str = ""
    active_type: str = ""
    is_mm_scene: bool = False
    selected_count: int = 0
    keep_clear: tuple = keep.NOTHING
    detected_ring: str = ""
    detected_gem: str = ""
    default_output_dir: str = ""
    heatmap_active: bool = False


class JewelryCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "setup_mm", "build_ring", "resize_ring", "macro_studio",
        "build_gem", "seat_cut", "prong_head", "bezel_setting", "pave_curve", "ring_engrave",
        "preflight", "toggle_heatmap", "thicken_walls", "spec_report", "export_casting",
    })

    def __init__(self, source):
        self.source = source
        self.tab = "RING"
        self.size_system = "US"
        self.profile = "COMFORT_FIT"
        self.alloy = "GOLD_18K_YELLOW"
        self.width_top_mm, self.width_bottom_mm = 2.8, 2.2
        self.thickness_top_mm, self.thickness_bottom_mm = 2.2, 1.6
        self.cathedral_rise_mm = 2.0
        self.show_shank_dims = False
        self.cut, self.species = "ROUND_BRILLIANT", "DIAMOND"
        self.gem_unit, self.gem_mm, self.gem_ct = "MM", 6.5, 1.0
        self.prong_count, self.prong_dia_mm, self.bezel_wall_mm = 6, 0.90, 0.80
        self.pave_mode, self.pave_stone_mm, self.pave_gap_mm = "AUTO", 1.50, 0.20
        self.engrave_inside, self.engrave_boolean, self.show_set_opts = True, True, False
        self.min_wall_mm, self.shrinkage_pct = 0.60, 2.5
        self.export_format, self.boolean_union_metals = "STL", True

        self.ring_size_field = FieldState(text="7")
        self.gem_size_field = FieldState(text="6.5")
        self.engrave_field = FieldState(text="18K ANGELO")
        self.output_field = FieldState()
        self._fields = {
            "ring_size": self.ring_size_field,
            "gem_size": self.gem_size_field,
            "engrave_text": self.engrave_field,
            "output": self.output_field,
        }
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
            snap, self.tab, self.size_system, self.profile, self.alloy,
            self.width_top_mm, self.width_bottom_mm, self.thickness_top_mm,
            self.thickness_bottom_mm, self.cathedral_rise_mm, self.show_shank_dims,
            self.cut, self.species, self.gem_unit, self.gem_mm, self.gem_ct,
            self.prong_count, self.prong_dia_mm, self.bezel_wall_mm, self.pave_mode,
            self.pave_stone_mm, self.pave_gap_mm, self.engrave_inside, self.engrave_boolean,
            self.show_set_opts, self.min_wall_mm, self.shrinkage_pct, self.export_format,
            self.boolean_union_metals, tuple((fs.text, fs.editing) for fs in self._fields.values()),
            self.open_choice, self.status, self.error, self.fold.folded,
            SESSION["anchor"], self._version, language(),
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
        b.heading(join([iface_(TITLE), snap.active_name or iface_(CHIP_NONE)], card_fold.SEPARATOR),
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
        b.icon("jewelry_studio", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        chips = []
        if snap.detected_ring:
            chips.append((CHIP_DONE, iface_(CHIP_RING, name=snap.detected_ring)))
        if snap.detected_gem:
            chips.append((CHIP_DONE, iface_(CHIP_GEM, name=snap.detected_gem)))
        if not chips:
            chips.append((CHIP_DONE if snap.active_name else CHIP_WARN,
                          iface_(CHIP_ACTIVE, name=snap.active_name) if snap.active_name else iface_(CHIP_NONE)))
        chips.append((CHIP_DONE if snap.is_mm_scene else CHIP_WARN, iface_(CHIP_MM if snap.is_mm_scene else CHIP_M)))
        b.chips(chips)
        b.gap(4)
        b.paragraph(iface_(SUBTITLE), 11.2, kit.MUTED, leading=1.2)
        b.gap(5)
        b.segmented("tab", [(k, iface_(l)) for k, l in TABS], self.tab, width=b.inner)
        b.gap(5)
        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(4)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(4)
        if self.tab == "RING":
            self._build_ring_tab(b, snap)
        elif self.tab == "GEM_SET":
            self._build_gem_tab(b, snap)
        else:
            self._build_cast_tab(b, snap)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _build_ring_tab(self, b, snap):
        b.paragraph(iface_(SIZE_SYS_LABEL), 11.2, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("size_system", [(k, iface_(l)) for k, l in SIZE_SYSTEMS], self.size_system, width=b.inner)
        b.gap(3)
        b.text_field("field", "ring_size", self.ring_size_field, placeholder=SIZE_PH, label=iface_(SIZE_LABEL))
        b.gap(2)
        ok_spec, spec_txt = ring_spec_line(self.size_system, self.ring_size_field.text)
        b.paragraph(spec_txt, 11.0, kit.TEAL if ok_spec else kit.CORAL, leading=1.25)
        b.gap(3)
        b.paragraph(iface_(PROFILE_LABEL), 11.2, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("profile", [(k, iface_(l)) for k, l in PROFILE_CHOICES], self.profile, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "RING" and self.open_choice == "profile",
                 close_action="choice_close")
        b.gap(2)
        b.paragraph(iface_(ALLOY_LABEL), 11.2, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("alloy", [(k, iface_(l)) for k, l in ALLOY_CHOICES], self.alloy, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "RING" and self.open_choice == "alloy",
                 close_action="choice_close")
        b.gap(3)
        b.disclosure("toggle_shank_dims", iface_(SHANK_DISC), self.show_shank_dims, size=12.0)
        if self.show_shank_dims:
            b.gap(2)
            b.slider("slider", "width_top_mm", iface_(n_("Top Width")), self.width_top_mm, 1.2, 12.0, unit=" mm")
            b.gap(2)
            b.slider("slider", "width_bottom_mm", iface_(n_("Palm Width")), self.width_bottom_mm, 1.0, 10.0, unit=" mm")
            b.gap(2)
            b.slider("slider", "thickness_top_mm", iface_(n_("Top Thickness")), self.thickness_top_mm, 1.0, 6.0, unit=" mm")
            b.gap(2)
            b.slider("slider", "thickness_bottom_mm", iface_(n_("Palm Thickness")), self.thickness_bottom_mm, 0.8, 5.0, unit=" mm")
            if self.profile == "CATHEDRAL":
                b.gap(2)
                b.slider("slider", "cathedral_rise_mm", iface_(n_("Cathedral Rise")), self.cathedral_rise_mm, 0.0, 8.0, unit=" mm")
        b.gap(5)
        has_ring = bool(snap.detected_ring or snap.active_type == "MESH")
        b.buttons([
            ("size_down", None, iface_(SMALLER_BTN), "secondary", True),
            ("size_up", None, iface_(LARGER_BTN), "secondary", True),
            ("build_ring", None, iface_(RING_BTN), "primary", ok_spec),
            ("resize_ring", None, iface_(RESIZE_BTN), "secondary", ok_spec and has_ring),
        ], align="left", height=27)
        b.gap(3)
        b.buttons([
            ("setup_mm", None, iface_(MM_BTN), "secondary", True),
            ("macro_studio", None, iface_(STUDIO_BTN), "secondary", True),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=27)

    def _build_gem_tab(self, b, snap):
        b.paragraph(iface_(GEM_CUT_LABEL), 11.2, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("cut", [(k, iface_(l)) for k, l in CUT_CHOICES], self.cut, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "GEM_SET" and self.open_choice == "cut",
                 close_action="choice_close")
        b.gap(2)
        b.paragraph(iface_(GEM_SPECIES_LABEL), 11.2, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("species", [(k, iface_(l)) for k, l in SPECIES_CHOICES], self.species, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "GEM_SET" and self.open_choice == "species",
                 close_action="choice_close")
        b.gap(3)
        b.segmented("gem_unit", [(k, iface_(l)) for k, l in GEM_UNITS], self.gem_unit, width=b.inner)
        b.gap(2)
        b.text_field("field", "gem_size", self.gem_size_field, placeholder=GEM_PH,
                     label=iface_(GEM_CT_LABEL if self.gem_unit == "CT" else GEM_MM_LABEL))
        b.gap(2)
        if self.gem_unit == "CT":
            b.slider("slider", "gem_ct", iface_(GEM_CT_LABEL), self.gem_ct, 0.05, 8.0, unit=" ct")
        else:
            b.slider("slider", "gem_mm", iface_(GEM_MM_LABEL), self.gem_mm, 1.0, 15.0, unit=" mm")
        b.gap(2)
        ok_gem, gem_txt = gem_spec_line(self.cut, self.species, self.gem_unit, self.gem_size_field.text)
        b.paragraph(gem_txt, 11.0, kit.TEAL if ok_gem else kit.CORAL, leading=1.25)
        b.gap(3)
        b.buttons([
            ("build_gem", None, iface_(GEM_BTN), "primary", ok_gem),
            ("seat_cut", None, iface_(SEAT_BTN), "secondary", bool(snap.detected_ring and snap.detected_gem)),
        ], align="left", height=27)
        b.gap(4)
        b.paragraph(iface_(PRONG_LABEL), 11.2, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("prong_count", [(k, iface_(l)) for k, l in PRONG_COUNTS], self.prong_count, width=b.inner)
        b.gap(3)
        b.disclosure("toggle_set_opts", iface_(SET_DISC), self.show_set_opts, size=12.0)
        if self.show_set_opts:
            b.gap(2)
            b.slider("slider", "prong_dia_mm", iface_(n_("Prong Diameter")), self.prong_dia_mm, 0.60, 2.50, unit=" mm")
            b.gap(2)
            b.slider("slider", "bezel_wall_mm", iface_(n_("Bezel Wall")), self.bezel_wall_mm, 0.50, 2.50, unit=" mm")
            b.gap(2)
            b.paragraph(iface_(PAVE_MODE_LABEL), 11.2, kit.MUTED, leading=1.2)
            b.gap(2)
            b.choice("pave_mode", [(k, iface_(l)) for k, l in PAVE_MODE_CHOICES], self.pave_mode, "choice_open",
                     open=lambda: not self.fold.folded and self.tab == "GEM_SET" and self.open_choice == "pave_mode",
                     close_action="choice_close")
            b.gap(2)
            b.slider("slider", "pave_stone_mm", iface_(n_("Pave Stone Size")), self.pave_stone_mm, 0.80, 3.50, unit=" mm")
            b.gap(2)
            b.slider("slider", "pave_gap_mm", iface_(n_("Pave Stone Gap")), self.pave_gap_mm, 0.10, 0.60, unit=" mm")
            b.gap(2)
            b.toggle("toggle_engrave_in", None, iface_(ENGRAVE_IN_TOGGLE), self.engrave_inside)
            b.gap(2)
            b.toggle("toggle_engrave_bool", None, iface_(ENGRAVE_BOOL_TOGGLE), self.engrave_boolean)
        b.gap(3)
        b.text_field("field", "engrave_text", self.engrave_field, placeholder=iface_(ENGRAVE_PH), label=iface_(ENGRAVE_LABEL))
        b.gap(4)
        b.buttons([
            ("prong_head", None, iface_(PRONG_BTN), "secondary", True),
            ("bezel_setting", None, iface_(BEZEL_BTN), "secondary", True),
            ("pave_curve", None, iface_(PAVE_BTN), "secondary", True),
            ("ring_engrave", None, iface_(ENGRAVE_BTN), "secondary", True),
        ], align="left", height=27)

    def _build_cast_tab(self, b, snap):
        b.paragraph(iface_(ALLOY_LABEL), 11.2, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("alloy", [(k, iface_(l)) for k, l in ALLOY_CHOICES], self.alloy, "choice_open",
                 open=lambda: not self.fold.folded and self.tab == "CAST_SPEC" and self.open_choice == "alloy",
                 close_action="choice_close")
        b.gap(3)
        b.slider("slider", "min_wall_mm", iface_(n_("Min Castable Wall")), self.min_wall_mm, 0.40, 1.50, unit=" mm")
        b.gap(2)
        b.slider("slider", "shrinkage_pct", iface_(n_("Casting Shrinkage")), self.shrinkage_pct, 0.0, 5.0, unit="%")
        b.gap(3)
        b.text_field("field", "output", self.output_field, placeholder=iface_(OUT_PH), label=iface_(OUT_LABEL))
        b.gap(3)
        b.paragraph(iface_(FMT_LABEL), 11.2, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("export_format", [(k, iface_(l)) for k, l in EXPORT_FORMATS], self.export_format, width=b.inner)
        b.gap(2)
        b.toggle("toggle_union", None, iface_(UNION_TOGGLE), self.boolean_union_metals)
        b.gap(5)
        b.buttons([
            ("preflight", None, iface_(PREFLIGHT_BTN), "primary", True),
            ("toggle_heatmap", None, iface_(HEATMAP_OFF_BTN if snap.heatmap_active else HEATMAP_ON_BTN), "secondary", True),
            ("thicken_walls", None, iface_(THICKEN_BTN), "secondary", True),
        ], align="left", height=27)
        b.gap(3)
        b.buttons([
            ("spec_report", None, iface_(SPEC_BTN), "secondary", True),
            ("export_casting", None, iface_(EXPORT_BTN), "primary", True),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=27)

    def _params(self):
        try:
            gem_val = max(0.01, float(self.gem_size_field.text.strip()))
        except ValueError:
            gem_val = self.gem_ct if self.gem_unit == "CT" else self.gem_mm
        return {
            "size_system": self.size_system, "size_value": self.ring_size_field.text.strip() or "7",
            "profile": self.profile, "alloy": self.alloy,
            "width_top_mm": float(self.width_top_mm), "width_bottom_mm": float(self.width_bottom_mm),
            "thickness_top_mm": float(self.thickness_top_mm), "thickness_bottom_mm": float(self.thickness_bottom_mm),
            "cathedral_rise_mm": float(self.cathedral_rise_mm),
            "cut": self.cut, "species": self.species, "gem_unit": self.gem_unit, "gem_value": float(gem_val),
            "prong_count": int(self.prong_count), "prong_diameter_mm": float(self.prong_dia_mm),
            "bezel_wall_mm": float(self.bezel_wall_mm), "pave_mode": self.pave_mode,
            "pave_stone_mm": float(self.pave_stone_mm), "pave_gap_mm": float(self.pave_gap_mm),
            "engrave_text": self.engrave_field.text.strip() or "18K ANGELO",
            "engrave_inside": bool(self.engrave_inside), "engrave_boolean": bool(self.engrave_boolean),
            "min_wall_mm": float(self.min_wall_mm), "shrinkage_pct": float(self.shrinkage_pct),
            "output_dir": self.output_field.text.strip(), "export_format": self.export_format,
            "boolean_union_metals": bool(self.boolean_union_metals),
        }

    def key_event(self, event, host):
        if pal.card_field_key(self._fields, event):
            try:
                v = float(self.gem_size_field.text.strip())
                if self.gem_unit == "CT":
                    self.gem_ct = round(max(0.05, min(8.0, v)), 2)
                else:
                    self.gem_mm = round(max(1.0, min(15.0, v)), 2)
            except ValueError:
                pass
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
        elif action == "choice_close" or (self.open_choice is not None and action in ("done", "close", "dismiss")):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "tab":
            self.tab, self.open_choice = value, None
        elif action == "size_system":
            if value != self.size_system:
                self.ring_size_field.text = convert_ring_size_text(self.size_system, self.ring_size_field.text, value)
                self.ring_size_field.cursor = None
                self.size_system = value
            self.open_choice = None
        elif action in ("size_down", "size_up"):
            self.ring_size_field.text = step_ring_size_text(
                self.size_system, self.ring_size_field.text, -1 if action == "size_down" else 1)
            self.ring_size_field.cursor = None
        elif action == "gem_unit":
            if value != self.gem_unit:
                self.gem_mm, self.gem_ct, self.gem_size_field.text = convert_gem_unit(
                    self.cut, self.species, self.gem_unit, self.gem_size_field.text, self.gem_mm, self.gem_ct, value)
                self.gem_size_field.cursor = None
                self.gem_unit = value
            self.open_choice = None
        elif action in ("profile", "alloy", "cut", "species", "pave_mode"):
            setattr(self, action, value)
            self.open_choice = None
        elif action == "prong_count":
            self.prong_count = int(value)
        elif action == "export_format":
            self.export_format = str(value)
        elif action in ("toggle_shank_dims", "toggle_set_opts", "toggle_engrave_in", "toggle_engrave_bool", "toggle_union"):
            attr = {"toggle_shank_dims": "show_shank_dims", "toggle_set_opts": "show_set_opts",
                    "toggle_engrave_in": "engrave_inside", "toggle_engrave_bool": "engrave_boolean",
                    "toggle_union": "boolean_union_metals"}[action]
            setattr(self, attr, not getattr(self, attr))
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            if value == "gem_mm" or (isinstance(value, tuple) and value[0] == "gem_mm"):
                self.gem_size_field.text = fmt_num(self.gem_mm, 2)
            elif value == "gem_ct" or (isinstance(value, tuple) and value[0] == "gem_ct"):
                self.gem_size_field.text = fmt_num(self.gem_ct, 2)
        elif action in self.scene_actions:
            self.open_choice = None
            ok, kind, title, body = self.source.apply(action, self._params(), host)
            if ok:
                self.status = (kind, title, body) if title else None
                self.error = ""
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
