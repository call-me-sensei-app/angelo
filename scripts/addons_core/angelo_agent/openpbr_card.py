# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OpenPBR Surface, MaterialX & POM corner card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
    studio_command_palette as pal,
)
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "openpbr_fx"
WIDTH = 428

TITLE = n_("OpenPBR, MaterialX & POM")
SUBTITLE = n_("OpenPBR Surface presets, .mtlx I/O, ray-marched POM & preview swatches.")
CHIP_NO_OBJ = n_("Select Mesh")
CHIP_MAT = n_("Material: {name}")
PRESET_LABEL = n_("OpenPBR Surface Preset")
ROUGH_LABEL = n_("Specular Roughness")
COAT_LABEL = n_("Clearcoat Weight")
POM_DEPTH_LABEL = n_("POM Depth Scale")
POM_STEPS_LABEL = n_("POM Raymarch Steps")
OUT_LABEL = n_("MaterialX Export Folder")
OUT_PH = n_("Project Exports/MaterialX folder")
PREVIEW_TOGGLE = n_("Live Shader Node Previews")
APPLY_BTN = n_("Apply OpenPBR")
POM_BTN = n_("Install POM")
EXPORT_BTN = n_("Export .mtlx")
DONE = n_("Done")

OPENPBR_SWATCHES = (
    ("ANIME_SKIN_SSS", n_("Skin"), (0.96, 0.77, 0.67, 1.0)),
    ("SATIN_KIMONO", n_("Satin"), (0.68, 0.14, 0.26, 1.0)),
    ("GOLD_18K_YELLOW", n_("18K Gold"), (0.98, 0.78, 0.34, 1.0)),
    ("DIAMOND", n_("Diamond"), (0.86, 0.94, 1.0, 1.0)),
)
SLIDER_SPECS = {
    "roughness": ("roughness", 0.0, 1.0, 0.05),
    "coat_weight": ("coat_weight", 0.0, 1.0, 0.05),
    "pom_depth": ("pom_depth", 0.005, 0.15, 0.01),
    "pom_steps": ("pom_steps", 4, 32, 4),
}

PRESET_CHOICES = (
    ("ANIME_SKIN_SSS", n_("Anime Skin SSS")),
    ("SATIN_KIMONO", n_("Satin Kimono")),
    ("ANODIZED_METAL", n_("Anodized Metal")),
    ("GLAZED_PORCELAIN", n_("Glazed Porcelain")),
    ("SOAP_FILM_IRIDESCENT", n_("Iridescent Soap Film")),
    ("FROSTED_QUARTZ", n_("Frosted Quartz")),
    ("GOLD_18K_YELLOW", n_("18K Yellow Gold")),
    ("GOLD_18K_ROSE", n_("18K Rose Gold")),
    ("GOLD_18K_WHITE", n_("18K White Gold")),
    ("PLATINUM_950", n_("Platinum 950")),
    ("STERLING_SILVER_925", n_("Sterling Silver 925")),
    ("DIAMOND", n_("Diamond (Spectral Dispersion)")),
    ("MOISSANITE", n_("Moissanite")),
    ("RUBY", n_("Ruby")),
    ("SAPPHIRE", n_("Sapphire")),
    ("EMERALD", n_("Emerald")),
    ("PEARL", n_("Pearl")),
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
    material_name: str = ""
    keep_clear: tuple = keep.NOTHING
    default_output_dir: str = ""


class OpenPbrCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({"apply_openpbr", "install_pom", "export_mtlx"})

    def __init__(self, source):
        self.source = source
        self.preset = "GLAZED_PORCELAIN"
        self.roughness = 0.20
        self.coat_weight = 0.25
        self._surface_overridden = False
        self.pom_depth = 0.04
        self.pom_steps = 12
        self.node_previews = True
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
            snap.object_name, snap.material_name, snap.keep_clear, self.preset,
            self.roughness, self.coat_weight, self.pom_depth, self.pom_steps,
            self.node_previews, self.output_field.text, self.output_field.editing,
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
        b.icon("openpbr_fx", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        b.chips([
            (CHIP_DONE if snap.object_name else CHIP_WARN, snap.object_name or iface_(CHIP_NO_OBJ)),
            (CHIP_DONE if snap.material_name else CHIP_WARN,
             iface_(CHIP_MAT, name=snap.material_name) if snap.material_name else iface_(CHIP_NO_OBJ)),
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
        b.swatch_strip("preset", [(k, iface_(l), c) for k, l, c in OPENPBR_SWATCHES], self.preset)
        b.gap(4)
        b.choice("preset", [(k, iface_(l)) for k, l in PRESET_CHOICES], self.preset, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "preset", close_action="choice_close")
        b.gap(3)
        b.slider("slider", "roughness", iface_(ROUGH_LABEL), self.roughness, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "coat_weight", iface_(COAT_LABEL), self.coat_weight, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "pom_depth", iface_(POM_DEPTH_LABEL), self.pom_depth, 0.005, 0.15, unit=" m")
        b.gap(2)
        b.slider("slider", "pom_steps", iface_(POM_STEPS_LABEL), self.pom_steps, 4, 32, unit="")
        b.gap(3)
        b.text_field("field", "output", self.output_field, placeholder=iface_(OUT_PH), label=iface_(OUT_LABEL))
        b.gap(2)
        b.toggle("toggle_previews", None, iface_(PREVIEW_TOGGLE), self.node_previews)
        b.gap(5)
        b.buttons([
            ("apply_openpbr", None, iface_(APPLY_BTN), "primary", bool(snap.object_name)),
            ("install_pom", None, iface_(POM_BTN), "secondary", bool(snap.object_name)),
            ("export_mtlx", None, iface_(EXPORT_BTN), "secondary", bool(snap.material_name)),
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
            self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "preset":
            self.preset, self.open_choice = value, None
            from .openpbr_spec import OPENPBR_PRESETS
            pr = OPENPBR_PRESETS.get(value, {})
            self.roughness = float(pr.get("specular_roughness", 0.20))
            self.coat_weight = float(pr.get("coat_weight", 0.0))
            self._surface_overridden = False
        elif action == "toggle_previews":
            self.node_previews = not self.node_previews
            self.source.apply("toggle_previews", self.preset, host, params={"node_previews": self.node_previews})
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            key = value[0] if isinstance(value, tuple) else value
            if key in ("roughness", "coat_weight"):
                self._surface_overridden = True
        elif action in self.scene_actions:
            self.open_choice = None
            params = {
                "roughness": float(self.roughness),
                "coat_weight": float(self.coat_weight),
                "override_surface": bool(self._surface_overridden),
                "pom_depth": float(self.pom_depth),
                "pom_steps": int(self.pom_steps),
                "output_dir": self.output_field.text.strip(),
                "node_previews": self.node_previews,
            }
            ok, kind, title, body = self.source.apply(action, self.preset, host, params=params)
            if ok:
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
