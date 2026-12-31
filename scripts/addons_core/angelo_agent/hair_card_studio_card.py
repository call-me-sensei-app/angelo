# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-modal Hair Card Studio corner card UI (NO_NUMPY_OK, zero bpy at import)."""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, studio_card_controls as ctrl
from .hair_card_studio_presets import COLOR_PALETTES
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "hair_card_studio"
WIDTH = 440

TITLE = n_("Hair Card Studio")
SUBTITLE = n_("Real-time procedural hair cards with baked strand atlas, dome normals & glTF 2.0 export.")
CHIP_NONE = n_("Select a head mesh (or hair mesh/curves)")
CHIP_HEAD = n_("Head: {name}")
CHIP_HAIR = n_("Editing: {name}")
CHIP_SOURCE = n_("Source: {name}")
LOCK_BTN = n_("Toggle Lock")
SOURCE_LABEL = n_("Source")
CARD_STYLE_LABEL = n_("Card Style")
PRESET_LABEL = n_("Hairstyle Preset")
VIEW_LABEL = n_("Viewport Display")
MACROS_SECTION = n_("Art Direct Macros")
COLOR_SECTION = n_("Natural Pigment & Shader")
LAYERS_SECTION = n_("Layer Stack ({count})")
BUDGET_LABEL = n_("Triangle Budget")
ATLAS_LABEL = n_("Atlas Resolution")
SHADER_LABEL = n_("Shader Profile")
ACC_LABEL = n_("Include Accessories (Tie Band / Pins)")
LEN_LABEL = n_("Length")
VOL_LABEL = n_("Volume")
CLUMP_LABEL = n_("Clump")
WAVE_LABEL = n_("Wave / Curl")
HL_LABEL = n_("Hairline Softness")
ROOT_LABEL = n_("Root Darkness")
TIP_LABEL = n_("Tip Lightening")
GREY_LABEL = n_("Silver / Grey")
TELEM_FMT = n_("{tris}k / {budget}k tris · {cards} cards · Cov {cov}% · {clip} clip")
TELEM_CONV_FMT = n_("{tris}k / {budget}k tris · {cards} cards · {clip} clip")
TELEM_CONV_NOCLIP_FMT = n_("{tris}k / {budget}k tris · {cards} cards")
LAYER_SUB_FMT = n_("{tris}k tris · {state}")
STATE_LOCKED = n_("Locked")
STATE_UNLOCKED = n_("Editable")
CREATE_BTN = n_("Generate Hair Cards")
REBUILD_BTN = n_("Apply Edits")
RESEED_BTN = n_("Reseed")
TRIPTYCH_BTN = n_("Triptych PNG")
EXPORT_BTN = n_("Export GLB")
DONE = n_("Done")

SOURCE_CHOICES = (("PRESET", n_("Preset")), ("FROM_MESH", n_("From Mesh")), ("FROM_CURVES", n_("From Curves")))
CARD_STYLE_CHOICES = (("STANDARD", n_("Standard")), ("ANIME_BLADES", n_("Anime 3D Blades")), ("REALISTIC_LAYERS", n_("Realistic Atlas")))
CARD_STYLE_CURVE_CHOICES = (("ANIME_BLADES", n_("Anime 3D Blades")), ("STANDARD", n_("Standard")))
VIEW_CHOICES = (("CURVES", n_("Curves")), ("SOLID", n_("Solid")), ("TEXTURED", n_("Textured")))
PRESET_CHOICES = (
    ("WAVY_PONYTAIL", n_("Wavy Ponytail")), ("CURLY_FADE", n_("Curly Fade")), ("LAYERED_BOB", n_("Layered Bob")),
    ("LONG_WAVES", n_("Long Waves")), ("SHORT_CROP", n_("Short Crop")), ("SIDE_PART", n_("Side Part")),
)
BUDGET_CHOICES = (("6000", n_("Mobile 6k")), ("15000", n_("Game 15k")), ("28000", n_("Hero 28k")), ("45000", n_("Ultra 45k")))
ATLAS_CHOICES = (("512", "512"), ("1024", "1024"), ("2048", "2048"))
SHADER_CHOICES = (("PORTABLE", n_("Portable glTF")), ("BEAUTY", n_("Blender Beauty")))
COLOR_SWATCHES_1 = (
    ("ESPRESSO", n_("Espresso"), COLOR_PALETTES["ESPRESSO"]["swatch_rgba"]),
    ("CHESTNUT", n_("Chestnut"), COLOR_PALETTES["CHESTNUT"]["swatch_rgba"]),
    ("AUBURN", n_("Auburn"), COLOR_PALETTES["AUBURN"]["swatch_rgba"]),
)
COLOR_SWATCHES_2 = (
    ("BLONDE", n_("Blonde"), COLOR_PALETTES["BLONDE"]["swatch_rgba"]),
    ("RAVEN", n_("Raven"), COLOR_PALETTES["RAVEN"]["swatch_rgba"]),
    ("SILVER", n_("Silver"), COLOR_PALETTES["SILVER"]["swatch_rgba"]),
)
SLIDER_SPECS = {
    "length": ("length", 0.35, 2.0, 0.05), "volume": ("volume", 0.40, 1.8, 0.05),
    "clump": ("clump", 0.20, 1.8, 0.05), "wave": ("wave", 0.0, 2.0, 0.05),
    "hairline_softness": ("hairline_softness", 0.25, 2.0, 0.05),
    "root_darkness": ("root_darkness", 0.0, 0.80, 0.05),
    "tip_lightening": ("tip_lightening", 0.0, 0.60, 0.05), "grey_pct": ("grey_pct", 0.0, 1.0, 0.05),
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
    head_name: str = ""
    hair_name: str = ""
    source_name: str = ""
    display_mode: str = "TEXTURED"
    revision: int = 0
    tris: int = 0
    budget: int = 25000
    cards: int = 0
    coverage_pct: float = 0.0
    penetrations: int = 0
    layers: tuple = ()  # tuple of (id, name, color_hex, visible, locked, tris)
    keep_clear: tuple = keep.NOTHING
    recipe_preset: str = ""
    recipe_color: str = ""
    recipe_atlas: int = 1024
    recipe_shader: str = "PORTABLE"
    recipe_seed: int = 19
    recipe_macros: tuple = (1.0, 1.0, 1.0, 1.0, 1.0, 1.0)
    recipe_color_vals: tuple = (0.30, 0.18, 0.0)


class HairCardStudioCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "create", "apply", "reseed", "view_mode", "triptych", "export_glb",
        "layer_vis", "layer_lock", "layer_up", "layer_down", "layer_remove",
    })

    def __init__(self, source):
        self.source = source
        self.source_mode = "PRESET"
        self.card_style = "STANDARD"
        self.preset = "LAYERED_BOB"
        self.color_preset = "CHESTNUT"
        self.budget = "28000"
        self.atlas_res = "1024"
        self.shader_profile = "PORTABLE"
        self.seed = 19
        self.length = 1.0
        self.volume = 1.0
        self.clump = 1.0
        self.wave = 1.0
        self.frizz = 1.0
        self.hairline_softness = 1.0
        self.root_darkness = 0.30
        self.tip_lightening = 0.18
        self.grey_pct = 0.0
        self.include_accessories = True
        self.open_section = "MACROS"
        self.selected_layer = ""
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self._loaded_key = ("", 0)
        self._baseline = {}
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def _sync_from_snapshot(self, snap):
        if not snap.hair_name:
            self._loaded_key = ("", 0)
            return
        key = (snap.hair_name, snap.revision)
        if key == self._loaded_key:
            return
        self._loaded_key = key
        if snap.recipe_preset:
            self.preset = snap.recipe_preset
        if snap.recipe_color:
            self.color_preset = snap.recipe_color
        self.budget = str(min((6000, 15000, 28000, 45000), key=lambda b: abs(b - int(snap.budget or 28000))))
        self.atlas_res = str(snap.recipe_atlas if snap.recipe_atlas in (512, 1024, 2048) else 1024)
        self.shader_profile = snap.recipe_shader or "PORTABLE"
        self.seed = int(snap.recipe_seed)
        ml = snap.recipe_macros
        if len(ml) == 6:
            self.length, self.volume, self.clump, self.wave, self.frizz, self.hairline_softness = [float(x) for x in ml]
        cv = snap.recipe_color_vals
        if len(cv) == 3:
            self.root_darkness, self.tip_lightening, self.grey_pct = [float(x) for x in cv]
        self._baseline = {
            "budget": self.budget, "atlas_res": self.atlas_res, "shader_profile": self.shader_profile,
            "color_preset": self.color_preset, "length": self.length, "volume": self.volume,
            "clump": self.clump, "wave": self.wave, "frizz": self.frizz, "hairline_softness": self.hairline_softness,
            "root_darkness": self.root_darkness, "tip_lightening": self.tip_lightening, "grey_pct": self.grey_pct,
        }

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def version(self):
        snap = self.source.snapshot()
        self._sync_from_snapshot(snap)
        self.screen = snap.keep_clear
        return (
            snap.head_name, snap.hair_name, snap.source_name, snap.display_mode,
            snap.revision, snap.tris, snap.cards, snap.penetrations, snap.layers, snap.keep_clear,
            self.source_mode, self.card_style, self.preset, self.color_preset, self.budget, self.atlas_res,
            self.shader_profile, self.seed, self.length, self.volume, self.clump, self.wave,
            self.hairline_softness, self.root_darkness, self.tip_lightening, self.grey_pct,
            self.include_accessories, self.open_section, self.selected_layer, self.open_choice,
            self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        snap = self.source.snapshot()
        self._sync_from_snapshot(snap)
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
        target = snap.hair_name or snap.head_name or snap.source_name or iface_(CHIP_NONE)
        b.heading(join([iface_(TITLE), target], card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, snap)

        top = b.y
        b.icon("stylized_hair", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s

        has_src = self.source_mode != "PRESET" and bool(snap.source_name)
        has_target = bool(snap.hair_name or snap.head_name or has_src)
        chips = []
        if snap.hair_name:
            chips.append((CHIP_DONE, iface_(CHIP_HAIR, name=snap.hair_name)))
        elif has_src:
            chips.append((CHIP_DONE, iface_(CHIP_SOURCE, name=snap.source_name)))
            if snap.head_name:
                chips.append((CHIP_DONE, iface_(CHIP_HEAD, name=snap.head_name)))
        elif snap.head_name:
            chips.append((CHIP_DONE, iface_(CHIP_HEAD, name=snap.head_name)))
        else:
            chips.append((CHIP_WARN, iface_(CHIP_NONE)))
        if snap.hair_name and has_src:
            chips.append((CHIP_DONE, iface_(CHIP_SOURCE, name=snap.source_name)))
        b.chips(chips)
        b.gap(3)
        b.paragraph(iface_(SUBTITLE), 11.5, kit.MUTED, leading=1.2)
        b.gap(5)

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(4)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(4)

        # Always 1-click Curves | Solid | Textured display switcher when editing an asset.
        if snap.hair_name:
            b.paragraph(iface_(VIEW_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.segmented("view_mode", [(k, iface_(l)) for k, l in VIEW_CHOICES], snap.display_mode, width=b.inner)
            b.gap(5)

        b.paragraph(iface_(SOURCE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("source_mode", [(k, iface_(l)) for k, l in SOURCE_CHOICES], self.source_mode, width=b.inner)
        b.gap(4)

        if self.source_mode == "PRESET":
            b.paragraph(iface_(PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.choice(
                "preset", [(k, iface_(l)) for k, l in PRESET_CHOICES], self.preset, "choice_open",
                open=lambda: not self.fold.folded and self.open_choice == "preset", close_action="choice_close",
            )
            b.gap(4)
        else:
            b.paragraph(iface_(CARD_STYLE_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            choices = CARD_STYLE_CURVE_CHOICES if self.source_mode == "FROM_CURVES" else CARD_STYLE_CHOICES
            cur_st = self.card_style if any(k == self.card_style for k, _ in choices) else choices[0][0]
            b.segmented("card_style", [(k, iface_(l)) for k, l in choices], cur_st, width=b.inner)
            b.gap(4)

        b.disclosure("sec_macros", iface_(MACROS_SECTION), self.open_section == "MACROS")
        if self.open_section == "MACROS":
            b.gap(3)
            b.slider("slider", "length", iface_(LEN_LABEL), self.length, 0.35, 2.0, unit="x")
            b.gap(2)
            b.slider("slider", "volume", iface_(VOL_LABEL), self.volume, 0.40, 1.8, unit="x")
            b.gap(2)
            b.slider("slider", "clump", iface_(CLUMP_LABEL), self.clump, 0.20, 1.8, unit="x")
            b.gap(2)
            b.slider("slider", "wave", iface_(WAVE_LABEL), self.wave, 0.0, 2.0, unit="x")
            b.gap(2)
            b.slider("slider", "hairline_softness", iface_(HL_LABEL), self.hairline_softness, 0.25, 2.0, unit="x")
            b.gap(3)
            b.paragraph(iface_(BUDGET_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.choice(
                "budget", [(k, iface_(l)) for k, l in BUDGET_CHOICES], self.budget, "choice_open",
                open=lambda: not self.fold.folded and self.open_choice == "budget", close_action="choice_close",
            )
            b.gap(3)

        b.disclosure("sec_color", iface_(COLOR_SECTION), self.open_section == "COLOR")
        if self.open_section == "COLOR":
            b.gap(3)
            b.swatch_strip("pick_color", [(k, iface_(l), rgba) for k, l, rgba in COLOR_SWATCHES_1], self.color_preset)
            b.gap(3)
            b.swatch_strip("pick_color", [(k, iface_(l), rgba) for k, l, rgba in COLOR_SWATCHES_2], self.color_preset)
            b.gap(3)
            b.slider("slider", "root_darkness", iface_(ROOT_LABEL), self.root_darkness, 0.0, 0.80, unit="")
            b.gap(2)
            b.slider("slider", "tip_lightening", iface_(TIP_LABEL), self.tip_lightening, 0.0, 0.60, unit="")
            b.gap(2)
            b.slider("slider", "grey_pct", iface_(GREY_LABEL), self.grey_pct, 0.0, 1.0, unit="")
            b.gap(3)
            b.paragraph(iface_(ATLAS_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.segmented("atlas_res", [(k, iface_(l)) for k, l in ATLAS_CHOICES], self.atlas_res, width=b.inner)
            b.gap(3)
            b.paragraph(iface_(SHADER_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.segmented("shader_profile", [(k, iface_(l)) for k, l in SHADER_CHOICES], self.shader_profile, width=b.inner)
            b.gap(2)
            b.toggle("toggle_acc", None, iface_(ACC_LABEL), self.include_accessories)
            b.gap(3)

        if snap.layers:
            b.disclosure("sec_layers", iface_(LAYERS_SECTION, count=len(snap.layers)), self.open_section == "LAYERS")
            if self.open_section == "LAYERS":
                b.gap(3)
                for lid, lname, _chex, vis, lck, ltris in snap.layers[:8]:
                    st_lbl = iface_(STATE_LOCKED) if lck else iface_(STATE_UNLOCKED)
                    sub = iface_(LAYER_SUB_FMT, tris=f"{ltris / 1000.0:.1f}", state=st_lbl)
                    b.stack_row(
                        lid, lname, subtitle=sub, visible=vis, blend_label=st_lbl,
                        opacity=1.0 if vis else 0.35, selected=(self.selected_layer == lid),
                        vis_action="layer_vis", up_action="layer_up", down_action="layer_down",
                        remove_action="layer_remove", select_action="layer_select",
                    )
                    b.gap(2)
                if self.selected_layer:
                    b.buttons([("layer_lock", self.selected_layer, iface_(LOCK_BTN), "secondary", True)], align="left", height=24)
                    b.gap(2)

        if snap.hair_name and snap.tris > 0:
            b.gap(3)
            kw = {"tris": f"{snap.tris / 1000.0:.1f}", "budget": f"{snap.budget / 1000.0:.0f}", "cards": snap.cards}
            if snap.coverage_pct < 0.0 and snap.penetrations < 0:
                tfmt = TELEM_CONV_NOCLIP_FMT
            elif snap.coverage_pct < 0.0:
                tfmt, kw["clip"] = TELEM_CONV_FMT, snap.penetrations
            else:
                tfmt, kw["cov"], kw["clip"] = TELEM_FMT, f"{snap.coverage_pct:.0f}", max(0, snap.penetrations)
            b.paragraph(iface_(tfmt, **kw), 11.0, kit.MUTED, leading=1.2)

        b.gap(5)
        is_preset_edit = bool(snap.hair_name and snap.layers and self.source_mode == "PRESET")
        cta_action = "apply" if is_preset_edit else "create"
        cta_label = iface_(REBUILD_BTN) if cta_action == "apply" else iface_(CREATE_BTN)
        b.buttons([
            (cta_action, None, cta_label, "primary", True),
            ("reseed", None, iface_(RESEED_BTN), "secondary", bool(snap.hair_name and snap.layers)),
        ], align="left", height=30)
        b.gap(4)
        b.buttons([
            ("triptych", None, iface_(TRIPTYCH_BTN), "secondary", bool(snap.hair_name)),
            ("export_glb", None, iface_(EXPORT_BTN), "secondary", bool(snap.hair_name)),
            ("done", None, iface_(DONE), "ghost", True),
        ], align="left", height=28)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _params_payload(self):
        return {
            "source_mode": self.source_mode, "card_style": self.card_style, "preset": self.preset,
            "color_preset": self.color_preset, "tri_budget": int(self.budget),
            "atlas_resolution": int(self.atlas_res), "shader_profile": self.shader_profile,
            "seed": int(self.seed), "include_accessories": bool(self.include_accessories),
            "macros": {
                "length": float(self.length), "volume": float(self.volume), "clump": float(self.clump),
                "wave": float(self.wave), "frizz": float(self.frizz), "hairline_softness": float(self.hairline_softness),
            },
            "color_overrides": {
                "root_darkness": float(self.root_darkness), "tip_lightening": float(self.tip_lightening),
                "grey_pct": float(self.grey_pct),
            },
        }

    def _changed_ops(self):
        b = self._baseline
        ops = []
        if b.get("budget") != self.budget:
            ops.append({"op": "set", "path": "tri_budget", "value": int(self.budget)})
        if b.get("atlas_res") != self.atlas_res:
            ops.append({"op": "set", "path": "atlas_resolution", "value": int(self.atlas_res)})
        if b.get("shader_profile") != self.shader_profile:
            ops.append({"op": "set", "path": "shader_profile", "value": self.shader_profile})
        for mk in ("length", "volume", "clump", "wave", "hairline_softness"):
            if abs(float(getattr(self, mk)) - float(b.get(mk, 1.0))) > 1e-4:
                ops.append({"op": "set", "path": f"macros.{mk}", "value": float(getattr(self, mk))})
        if b.get("color_preset") != self.color_preset:
            ops.append({"op": "set", "path": "color.preset", "value": self.color_preset})
        for ck in ("root_darkness", "tip_lightening", "grey_pct"):
            if abs(float(getattr(self, ck)) - float(b.get(ck, 0.0))) > 1e-4:
                ops.append({"op": "set", "path": f"color.{ck}", "value": float(getattr(self, ck))})
        return ops

    def act(self, action, value, host):
        self.error = ""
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
            if host is not None:
                host.close("done")
            return
        elif action == "source_mode" and value:
            self.source_mode, self.open_choice = str(value), None
            if self.source_mode == "PRESET":
                self.card_style = "STANDARD"
            elif self.source_mode == "FROM_CURVES" and self.card_style == "REALISTIC_LAYERS":
                self.card_style = "ANIME_BLADES"
        elif action == "card_style" and value:
            self.card_style, self.open_choice = str(value), None
        elif action == "preset" and value:
            self.preset, self.open_choice = str(value), None
        elif action == "pick_color" and value:
            self.color_preset = str(value)
            pal = COLOR_PALETTES.get(self.color_preset)
            if pal:
                self.root_darkness = pal["root_darkness"]
                self.tip_lightening = pal["tip_lightening"]
                self.grey_pct = pal["grey_pct"]
        elif action == "budget" and value:
            self.budget, self.open_choice = str(value), None
        elif action == "atlas_res" and value:
            self.atlas_res = str(value)
        elif action == "shader_profile" and value:
            self.shader_profile = str(value)
        elif action == "toggle_acc":
            self.include_accessories = not self.include_accessories
        elif action == "sec_macros":
            self.open_section = "" if self.open_section == "MACROS" else "MACROS"
        elif action == "sec_color":
            self.open_section = "" if self.open_section == "COLOR" else "COLOR"
        elif action == "sec_layers":
            self.open_section = "" if self.open_section == "LAYERS" else "LAYERS"
        elif action == "layer_select" and value:
            self.selected_layer = str(value)
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action in self.scene_actions:
            self.open_choice = None
            if action == "apply":
                payload = {"ops": self._changed_ops()}
                run_act = "apply"
            elif action == "reseed":
                payload = {"reseed": True}
                run_act = "reseed"
            elif action == "view_mode":
                payload = {"mode": str(value or "TEXTURED")}
                run_act = "view_mode"
            elif action in ("layer_vis", "layer_lock", "layer_up", "layer_down", "layer_remove"):
                payload = {"layer_id": str(value or self.selected_layer or "")}
                run_act = {
                    "layer_vis": "toggle_layer_vis", "layer_lock": "toggle_layer_lock",
                    "layer_up": "move_layer_up", "layer_down": "move_layer_down", "layer_remove": "remove_layer",
                }[action]
            else:
                payload = self._params_payload()
                run_act = action
            ok, kind, title, body = self.source.apply(run_act, payload, host=host)
            if ok:
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = (title or body), None
        self._version += 1
        if host is not None:
            host.redraw()
