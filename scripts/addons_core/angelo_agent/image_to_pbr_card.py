# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Image to PBR Studio corner card (pure Python, NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import (
    card_fold, card_keep_clear as keep, card_kit as kit, image_to_pbr_card_tabs as peel_tabs,
    studio_card_controls as ctrl, studio_command_palette as pal,
)
from .image_to_pbr_spec import SURFACE_PRESET_SPECS
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "image_to_pbr"
WIDTH = 420

TITLE = n_("Image to PBR")
SUBTITLE = n_("Turn one photo into delighted Base Color, Roughness, Normal, Height & AO.")
CHIP_NO_OBJ = n_("Select Mesh")
CHIP_NO_MAT = n_("No Material")
CHIP_MAT = n_("Material: {name}")
CHIP_READY = n_("PBR Ready ({surface})")
SOLID_TITLE = n_("Viewport is in Solid shading")
SOLID_BODY = n_("Switch to Material Preview to inspect your PBR maps.")
SWITCH_PREVIEW_BTN = n_("Material Preview")
PHOTO_LABEL = n_("Source Surface Photo")
PHOTO_PH = n_("Pick or paste a photo path (.png, .jpg, .webp, .exr)")
PICK_BTN = n_("Pick Photo…")
PREVIEW_LABEL = n_("Inspect Map Channel")
PRESET_LABEL = n_("Surface Profile")
DISP_LABEL = n_("Relief Mode")
DELIGHT_LABEL = n_("Delight (Remove Lighting)")
NORMAL_LABEL = n_("Normal Strength")
DISP_SCALE_LABEL = n_("Relief Depth")
SEAMLESS_TOGGLE = n_("Make Seamless Tile")
FINETUNE_SECTION = n_("Fine-Tune Maps")
SHADOW_LABEL = n_("Shadow Removal")
SPECULAR_LABEL = n_("Glare Removal")
HEIGHT_LABEL = n_("Height Contrast")
CREVICE_LABEL = n_("Crevice Depth")
ROUGH_BASE_LABEL = n_("Roughness Base")
ROUGH_LABEL = n_("Roughness Contrast")
AO_LABEL = n_("AO Strength")
UV_SCALE_LABEL = n_("UV Tiling Scale")
INVERT_H_TOGGLE = n_("Invert Height")
METALLIC_TOGGLE = n_("Generate Metallic Map")
EXPORT_SECTION = n_("Resolution & Export")
RES_LABEL = n_("Map Resolution")
NORM_FMT_LABEL = n_("Normal Format")
OUT_LABEL = n_("Map Export Folder")
OUT_PH = n_("Project Exports/PBR folder")
GEN_BTN = n_("Generate PBR")
RETUNE_BTN = n_("Retune")
EXPORT_BTN = n_("Export Maps")
DONE = n_("Done")

SURFACE_SWATCHES, SURFACE_CHOICES, SURFACE_LABELS = peel_tabs.SURFACE_SWATCHES, peel_tabs.SURFACE_CHOICES, peel_tabs.SURFACE_LABELS
RES_CHOICES, DISP_CHOICES, NORM_FMT_CHOICES = peel_tabs.RES_CHOICES, peel_tabs.DISP_CHOICES, peel_tabs.NORM_FMT_CHOICES
PREVIEW_ITEMS = (
    ("FINAL", n_("Final")), ("BASE_COLOR", n_("Albedo")), ("ROUGHNESS", n_("Rough")),
    ("NORMAL", n_("Normal")), ("HEIGHT", n_("Height")), ("AO", n_("AO")),
)
PREVIEW_METAL_ITEM = ("METALLIC", n_("Metal"))

SLIDER_SPECS = {
    "delight_strength": ("delight_strength", 0.0, 1.0, 0.05), "shadow_removal": ("shadow_removal", 0.0, 1.0, 0.05),
    "specular_removal": ("specular_removal", 0.0, 1.0, 0.05), "normal_strength": ("normal_strength", 0.0, 3.5, 0.1),
    "displacement_scale": ("displacement_scale", 0.0, 0.12, 0.005), "height_contrast": ("height_contrast", 0.2, 2.5, 0.1),
    "crevice_depth": ("crevice_depth", 0.0, 1.0, 0.05), "roughness_base": ("roughness_base", 0.05, 0.95, 0.05),
    "roughness_contrast": ("roughness_contrast", 0.2, 2.5, 0.1), "ao_strength": ("ao_strength", 0.0, 2.0, 0.1),
    "uv_scale": ("uv_scale", 0.25, 16.0, 0.25), **peel_tabs.PEEL_SLIDERS,
}
LIVE_SHADER_SLIDERS = frozenset({"displacement_scale", "uv_scale"})

CHIP_DONE, CHIP_WARN, ERROR_KIND, INFO_KIND = "done", "needs_you", "error", "info"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def surface_display_name(code):
    """Return the localized display label for a surface preset code."""
    key = str(code or "AUTO").upper()
    return iface_(SURFACE_LABELS.get(key, SURFACE_LABELS["AUTO"]))


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    object_name: str = ""
    material_name: str = ""
    has_recipe: bool = False
    detected_surface: str = ""
    source_filepath: str = ""
    recipe_sig: str = ""
    recipe_items: tuple = ()
    preview_channel: str = "FINAL"
    has_metallic: bool = False
    is_solid_shading: bool = False
    keep_clear: tuple = keep.NOTHING
    default_output_dir: str = ""
    peel_swatches: tuple = ()
    active_swatch: str = ""
    ai_image_gen_ready: bool = False
    ai_image_gen_label: str = ""


class ImageToPbrCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "generate", "retune", "export_maps", "preview_channel", "material_preview",
        "extract_swatch", "delete_swatch", "select_swatch", "start_paint_model",
        "clear_surface", "build_atlas", "ai_clean_swatch", "ai_clean_confirm",
    })

    def __init__(self, source, initial_filepath="", target_tab="PBR"):
        self.source = source
        self.surface_type, self.resolution = "AUTO", "1024"
        self.displacement_mode, self.normal_format = "DISPLACEMENT", "OPENGL"
        self.delight_strength, self.shadow_removal, self.specular_removal = 0.65, 0.55, 0.60
        self.normal_strength, self.displacement_scale = 1.25, 0.025
        self.height_contrast, self.crevice_depth = 1.0, 0.55
        self.roughness_base, self.roughness_contrast = 0.50, 1.0
        self.ao_strength, self.uv_scale = 1.0, 1.0
        self.make_seamless = self.invert_height = self.generate_metallic = False
        self.finetune_open = self.export_open = False
        self.photo_field = FieldState(text=str(initial_filepath or ""))
        self.output_field, self.swatch_field, self.atlas_output_field = FieldState(), FieldState(), FieldState()
        self._fields = {
            "photo": self.photo_field, "output": self.output_field,
            "swatch": self.swatch_field, "atlas_output": self.atlas_output_field,
        }
        self._seeded_output, self._hydrated_sig = False, ""
        self._photo_dirty, self._roughness_base_touched = bool(initial_filepath), False
        self.open_choice, self.status, self.error, self._version = None, None, "", 0
        self.fold, self.screen, self.region_h = card_fold.Fold(SESSION["collapsed"]), keep.NOTHING, 0
        peel_tabs.init_peel_state(self)
        if target_tab:
            self.select_target_tab(target_tab)

    def select_target_tab(self, target_tab):
        tok = str(target_tab or "PBR").strip().upper()
        if tok in ("PBR", "PEEL", "PAINT", "ATLAS"):
            self.active_tab = tok
        self.open_choice = None
        self._version += 1

    def set_peel_quad(self, corners, edge_bends=None):
        self.peel_quad = [list(c) for c in corners] if corners else None
        self.peel_edge_bends = edge_bends
        self._version += 1

    def editor_fields(self):
        return tuple(self._fields.values())

    def set_photo_path(self, path):
        self.photo_field.text = str(path or "")
        self._photo_dirty = True
        self.error = ""
        self._version += 1

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def _hydrate_from_snapshot(self, snap):
        if not self._seeded_output and not self.output_field.text and snap.default_output_dir:
            self.output_field.text = snap.default_output_dir
            self._seeded_output = True
        sig = f"{snap.object_name}|{snap.material_name}|{snap.recipe_sig}"
        if sig == self._hydrated_sig:
            return
        self._hydrated_sig = sig
        if snap.has_recipe and snap.recipe_items:
            rd = dict(snap.recipe_items)
            self.surface_type = str(rd.get("requested_surface") or rd.get("surface_type") or "AUTO")
            res_val = str(int(rd.get("resolution", 1024)))
            self.resolution = res_val if res_val in {k for k, _ in RES_CHOICES} else "1024"
            self.displacement_mode = str(rd.get("displacement_mode") or "DISPLACEMENT")
            self.normal_format = str(rd.get("normal_format") or "OPENGL")
            for attr, key, dflt in (
                ("delight_strength", "delight_strength", 0.65), ("shadow_removal", "shadow_removal", 0.55),
                ("specular_removal", "specular_removal", 0.60), ("normal_strength", "normal_strength", 1.25),
                ("displacement_scale", "displacement_scale", 0.025), ("height_contrast", "height_contrast", 1.0),
                ("crevice_depth", "crevice_depth", 0.55), ("roughness_base", "roughness_base", 0.50),
                ("roughness_contrast", "roughness_contrast", 1.0), ("ao_strength", "ao_strength", 1.0),
                ("uv_scale", "uv_scale_x", 1.0),
            ):
                setattr(self, attr, round(float(rd.get(key, dflt)), 3))
            self.make_seamless = bool(rd.get("make_seamless", False))
            self.invert_height = bool(rd.get("invert_height", False))
            self.generate_metallic = bool(rd.get("generate_metallic", False))
            self._roughness_base_touched = bool(rd.get("has_roughness_base", False))
            if not self._photo_dirty or not self.photo_field.text:
                self.photo_field.text = snap.source_filepath or ""
                self._photo_dirty = False
        elif not self._photo_dirty:
            self.photo_field.text = snap.source_filepath or ""

    def _params(self, *, for_retune=False):
        out = {
            "surface_type": self.surface_type,
            "resolution": int(self.resolution),
            "displacement_mode": self.displacement_mode,
            "normal_format": self.normal_format,
            "delight_strength": float(self.delight_strength),
            "shadow_removal": float(self.shadow_removal),
            "specular_removal": float(self.specular_removal),
            "normal_strength": float(self.normal_strength),
            "displacement_scale": float(self.displacement_scale),
            "height_contrast": float(self.height_contrast),
            "crevice_depth": float(self.crevice_depth),
            "roughness_contrast": float(self.roughness_contrast),
            "ao_strength": float(self.ao_strength),
            "uv_scale": [float(self.uv_scale), float(self.uv_scale)],
            "make_seamless": bool(self.make_seamless),
            "invert_height": bool(self.invert_height),
            "generate_metallic": bool(self.generate_metallic),
            "output_dir": self.output_field.text.strip(),
        }
        if self._roughness_base_touched:
            out["roughness_base"] = float(self.roughness_base)
        # On Retune, omit filepath unless the user explicitly changed it so packed I2PBR_SOURCE is reused!
        if not for_retune or self._photo_dirty:
            out["filepath"] = self.photo_field.text.strip()
        return out

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self._hydrate_from_snapshot(snap)
        return (
            snap.object_name, snap.material_name, snap.has_recipe, snap.detected_surface,
            snap.recipe_sig, snap.preview_channel, snap.has_metallic, snap.is_solid_shading,
            snap.keep_clear, self.surface_type, self.resolution, self.displacement_mode,
            self.normal_format, self.delight_strength, self.shadow_removal, self.specular_removal,
            self.normal_strength, self.displacement_scale, self.height_contrast, self.crevice_depth,
            self.roughness_base, self.roughness_contrast, self.ao_strength, self.uv_scale,
            self.make_seamless, self.invert_height, self.generate_metallic,
            self.finetune_open, self.export_open, self.photo_field.text, self.photo_field.editing,
            self.output_field.text, self.output_field.editing, self.open_choice,
            self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
            peel_tabs.peel_version_tuple(self, snap),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self.region_h = region_h
        self._hydrate_from_snapshot(snap)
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
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=14)
        if folded:
            return self._folded(b, snap)
        top = b.y
        b.icon("image_to_pbr", b.pad, b.y, 32)
        text_x = b.pad + 42 * b.s
        b.paragraph(iface_(TITLE), 16, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.2)
        b.header_bottom = max(b.y, top + 32 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s

        if not snap.object_name:
            chips = [(CHIP_WARN, iface_(CHIP_NO_OBJ))]
        elif snap.has_recipe:
            chips = [
                (CHIP_DONE, snap.object_name),
                (CHIP_DONE, iface_(CHIP_READY, surface=surface_display_name(snap.detected_surface))),
            ]
        elif snap.material_name:
            chips = [(CHIP_DONE, snap.object_name), (CHIP_DONE, iface_(CHIP_MAT, name=snap.material_name))]
        else:
            chips = [(CHIP_DONE, snap.object_name), (CHIP_WARN, iface_(CHIP_NO_MAT))]
        b.chips(chips)
        b.gap(2)
        b.buttons([
            ("tab_select", k, iface_(l), "primary" if self.active_tab == k else "secondary", True)
            for k, l in peel_tabs.TAB_CHOICES
        ], align="left", height=22)
        b.gap(2)

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(3)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(3)
        elif snap.has_recipe and snap.is_solid_shading and self.active_tab == "PBR":
            b.notice(INFO_KIND, iface_(SOLID_TITLE), iface_(SOLID_BODY),
                     actions=[("material_preview", None, iface_(SWITCH_PREVIEW_BTN), "secondary")])
            b.gap(3)

        if self.active_tab in ("PEEL", "PAINT", "ATLAS"):
            {"PEEL": peel_tabs.build_peel_tab, "PAINT": peel_tabs.build_paint_tab, "ATLAS": peel_tabs.build_atlas_tab}[self.active_tab](self, b, snap, kit)
            b.collapse_button("collapse", False)
            b.close_button("done")
            return b

        b.text_field("field", "photo", self.photo_field, placeholder=iface_(PHOTO_PH), label=iface_(PHOTO_LABEL))
        b.gap(2)
        b.buttons([
            ("pick_photo", None, iface_(PICK_BTN), "secondary", True),
            ("pick_quad", None, iface_(peel_tabs.PICK_QUAD_BTN), "secondary", bool(self.photo_field.text.strip())),
            *([] if not self.peel_quad else [("reset_quad", None, iface_(peel_tabs.RESET_QUAD_BTN), "secondary", True)]),
        ], align="left", height=24)
        b.gap(3)

        if snap.has_recipe:
            b.paragraph(iface_(PREVIEW_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            items = list(PREVIEW_ITEMS) + ([PREVIEW_METAL_ITEM] if snap.has_metallic else [])
            b.choice("preview_channel", [(k, iface_(lbl)) for k, lbl in items], snap.preview_channel,
                     "choice_open", open=lambda: not self.fold.folded and self.open_choice == "preview_channel",
                     close_action="choice_close")
            b.gap(4)

        b.paragraph(iface_(PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.swatch_strip("surface", [(k, iface_(l), c) for k, l, c in SURFACE_SWATCHES], self.surface_type)
        b.gap(3)
        b.choice("surface", [(k, iface_(l)) for k, l in SURFACE_CHOICES], self.surface_type, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "surface", close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(DISP_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.choice("displacement", [(k, iface_(l)) for k, l in DISP_CHOICES], self.displacement_mode, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "displacement", close_action="choice_close")
        b.gap(3)

        b.slider("slider", "delight_strength", iface_(DELIGHT_LABEL), self.delight_strength, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "normal_strength", iface_(NORMAL_LABEL), self.normal_strength, 0.0, 3.5, unit="")
        b.gap(2)
        b.slider("slider", "displacement_scale", iface_(DISP_SCALE_LABEL), self.displacement_scale, 0.0, 0.12, unit="m")
        b.gap(2)
        b.toggle("toggle_seamless", None, iface_(SEAMLESS_TOGGLE), self.make_seamless)
        b.gap(3)

        b.disclosure("toggle_finetune", iface_(FINETUNE_SECTION), self.finetune_open)
        if self.finetune_open:
            b.gap(3)
            for key, lbl, lo, hi, unit in (
                ("shadow_removal", SHADOW_LABEL, 0.0, 1.0, ""), ("specular_removal", SPECULAR_LABEL, 0.0, 1.0, ""),
                ("height_contrast", HEIGHT_LABEL, 0.2, 2.5, ""), ("crevice_depth", CREVICE_LABEL, 0.0, 1.0, ""),
                ("roughness_base", ROUGH_BASE_LABEL, 0.05, 0.95, ""), ("roughness_contrast", ROUGH_LABEL, 0.2, 2.5, ""),
                ("ao_strength", AO_LABEL, 0.0, 2.0, ""), ("uv_scale", UV_SCALE_LABEL, 0.25, 16.0, "x"),
            ):
                b.slider("slider", key, iface_(lbl), getattr(self, key), lo, hi, unit=unit)
                b.gap(2)
            b.toggle("toggle_invert_h", None, iface_(INVERT_H_TOGGLE), self.invert_height)
            b.gap(2)
            b.toggle("toggle_metallic", None, iface_(METALLIC_TOGGLE), self.generate_metallic)
        b.gap(3)

        b.disclosure("toggle_export", iface_(EXPORT_SECTION), self.export_open)
        if self.export_open:
            b.gap(3)
            b.paragraph(iface_(RES_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.choice("resolution", [(k, iface_(l)) for k, l in RES_CHOICES], self.resolution, "choice_open",
                     open=lambda: not self.fold.folded and self.open_choice == "resolution", close_action="choice_close")
            b.gap(3)
            b.paragraph(iface_(NORM_FMT_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.choice("normal_format", [(k, iface_(l)) for k, l in NORM_FMT_CHOICES], self.normal_format, "choice_open",
                     open=lambda: not self.fold.folded and self.open_choice == "normal_format", close_action="choice_close")
            b.gap(3)
            b.text_field("field", "output", self.output_field, placeholder=iface_(OUT_PH), label=iface_(OUT_LABEL))
            b.gap(3)
            b.buttons([("export_maps", None, iface_(EXPORT_BTN), "secondary", bool(snap.has_recipe))], align="left", height=28)

        b.gap(5)
        can_gen = bool(snap.object_name) and bool(self.photo_field.text.strip() or snap.has_recipe)
        b.buttons([
            ("generate", None, iface_(GEN_BTN), "primary", can_gen),
            ("retune", None, iface_(RETUNE_BTN), "secondary", bool(snap.object_name and snap.has_recipe)),
            ("done", None, iface_(DONE), "secondary", True),
        ], align="left", height=30)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def key_event(self, event, host):
        prev_photo = self.photo_field.text
        if pal.card_field_key(self._fields, event):
            if self.photo_field.text != prev_photo:
                self._photo_dirty = True
            self._version += 1
            host.redraw()
            return True
        return False

    def act(self, action, value, host):
        prev_photo = self.photo_field.text
        if pal.card_field_act(self._fields, action, value):
            if self.photo_field.text != prev_photo:
                self._photo_dirty = True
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
        elif action == "toggle_finetune":
            self.open_choice, self.finetune_open = None, not self.finetune_open
        elif action == "toggle_export":
            self.open_choice, self.export_open = None, not self.export_open
        elif action == "surface":
            self.surface_type, self.open_choice = value, None
            spec = SURFACE_PRESET_SPECS.get(value, {})
            for key in ("delight_strength", "shadow_removal", "specular_removal", "crevice_depth", "normal_strength", "displacement_scale"):
                setattr(self, key, float(spec.get(key, getattr(self, key))))
            self.roughness_base = round(0.5 * (float(spec.get("roughness_min", 0.2)) + float(spec.get("roughness_max", 0.8))), 3)
            self._roughness_base_touched, self.generate_metallic = False, bool(spec.get("metallic_default", False))
        elif action in ("resolution", "displacement", "normal_format"):
            attr = "displacement_mode" if action == "displacement" else action
            setattr(self, attr, str(value))
            self.open_choice = None
        elif action in ("toggle_seamless", "toggle_invert_h", "toggle_metallic"):
            attr = {"toggle_seamless": "make_seamless", "toggle_invert_h": "invert_height", "toggle_metallic": "generate_metallic"}[action]
            setattr(self, attr, not getattr(self, attr))
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            skey = value[0] if (action == "slider_set" and isinstance(value, tuple)) else value
            if skey == "roughness_base":
                self._roughness_base_touched = True
            if skey in LIVE_SHADER_SLIDERS:
                self.source.apply("live_shader", host, params={
                    "displacement_scale": float(self.displacement_scale),
                    "uv_scale": [float(self.uv_scale), float(self.uv_scale)],
                })
        elif action == "pick_photo":
            self.open_choice = None
            self.source.apply("pick_photo", host, params={})
        elif action in ("preview_channel", "material_preview"):
            self.open_choice = None
            ok, kind, title, body = self.source.apply(action, host, params={"channel": value})
            if not ok:
                self.error = title
        elif peel_tabs.handle_peel_action(self, action, value, host):
            pass
        elif action in ("generate", "retune", "export_maps"):
            self.open_choice = None
            p_run = self._params(for_retune=(action == "retune"))
            if self.make_seamless and self.seamless_mode != "OFF":
                p_run["seamless_mode"] = self.seamless_mode
            if self.peel_quad and action == "generate":
                p_run["quad_corners"], p_run["edge_bends"], p_run["aspect_mode"] = self.peel_quad, self.peel_edge_bends, self.peel_aspect
            ok, kind, title, body = self.source.apply(action, host, params=p_run)
            if ok and action in ("generate", "retune"):
                self._photo_dirty = False
            self.error = "" if ok else title
            self.status = (kind, title, body) if (ok and title) else None
        self._version += 1
        host.redraw()
