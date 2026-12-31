# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character Anatomy, Proportion, Skinning & Textile Studio corner card (pure Python, NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
)
from .char_studio_spec import WEAVE_PRESET_SPECS
from .studios.cornea_eye import card_section as eye_sec
from .studios.gnm_head import card_section as gnm_sec
from .studios.parametric_character import card_section as param_sec
from .studios.gnm_head.card_section import (  # noqa: F401
    GNM_MODE_CHOICES,
    GNM_PRESET_CHOICES,
    GNM_STD_CHOICES,
    HEAD_SECTION,
)
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "char_studio"
WIDTH = 430

TITLE = n_("Character Studio")
SUBTITLE = n_("Tapes, pinned proportions, foot/nail detail, 4-bone weights, textile PBR, realistic head, avatar opt & cornea eyes.")
CHIP_NO_OBJ = n_("Select Mesh")
CHIP_RIG = n_("Rig: {name}")
CHIP_HEIGHT = n_("H: {cm} cm")
CHIP_TRIS = n_("{tris} tris")
MEASURE_SECTION = n_("Measure & Inspection Cameras")
MEASURE_BTN = n_("Measure Tapes")
CAMERA_LABEL = n_("Canonical View Preset")
FRAME_CAM_BTN = n_("Frame View")
PROP_SECTION = n_("Body Proportions & Measurement Pinning")
HEIGHT_LABEL = n_("Target Height")
WAIST_LABEL = n_("Waist Scale")
HIP_LABEL = n_("Hip Scale")
CHEST_LABEL = n_("Chest / Bust Scale")
SHOULDER_LABEL = n_("Shoulder Scale")
THIGH_LABEL = n_("Thigh Scale")
SHAPE_KEY_TOGGLE = n_("Write as Non-Destructive Shape Key")
APPLY_PROP_BTN = n_("Apply Proportions")
EXT_SECTION = n_("Foot, Plantar & Nail Detail")
PLANTAR_LABEL = n_("Plantar Ground Squash")
ARCH_LABEL = n_("Medial Arch Lift")
TOE_SPLAY_LABEL = n_("Toe Splay (Ground Load)")
NAIL_LABEL = n_("Nail Bed Seating")
GROOVE_LABEL = n_("Toe Break Grooves")
APPLY_EXT_BTN = n_("Apply Extremity Detail")
FC_SETUP_BTN = n_("Live Foot Contact")
FC_BAKE_BTN = n_("Bake Contact")
FC_EXPORT_BTN = n_("Engine Script")
SKIN_SECTION = n_("Motion-Fit 4-Bone Skin Reduce")
MAX_INF_LABEL = n_("Max Bone Influences")
SKIN_BTN = n_("Optimize Skin Weights")
TEXTILE_SECTION = n_("Textile PBR Baker & Garment Fit Map")
WEAVE_LABEL = n_("Textile Microstructure")
RES_LABEL = n_("Map Resolution")
RELIEF_LABEL = n_("Yarn Relief")
SHEER_TOGGLE = n_("Strain-Reactive Sheer Coverage")
BAKE_TEXTILE_BTN = n_("Bake Textile PBR")
FIT_MODE_LABEL = n_("Fit Map Mode")
CLEARANCE_TOGGLE = n_("Apply Chord Clearance")
FIT_MAP_BTN = n_("Paint Fit Map")
AVATAR_SECTION = n_("VRChat / VTuber Avatar Optimizer")
AVATAR_PLAT_LABEL, AVATAR_MODE_LABEL = n_("Target Platform"), n_("Body-Under-Cloth Mode")
AVATAR_ANALYZE_BTN, AVATAR_MASK_BTN = n_("Analyze Rank"), n_("Mask Body Under Cloth")
AVATAR_RESTORE_BTN, AVATAR_ATLAS_BTN, AVATAR_EXPORT_BTN = n_("Restore Mask"), n_("Merge Texture Atlas"), n_("Baked Export Copy")
AVATAR_PLAT_CHOICES = (("VRCHAT_PC", n_("VRChat PC")), ("VRCHAT_QUEST", n_("VRChat Quest")),
                       ("VRM_VTUBER", n_("VRM VTuber")), ("UNITY_MOBILE", n_("Unity Mobile")))
AVATAR_MODE_CHOICES = (("TOGGLEABLE_MASK", n_("Toggleable Mask Mod")), ("UV_TILE_DISCARD", n_("UV Tile Discard")),
                       ("MTOON_ALPHA", n_("MToon Alpha Mask")))
DONE = n_("Done")

CAMERA_CHOICES = (
    ("FULL_FRONT", n_("Full Front")), ("FULL_THREE_QUARTER", n_("Full 3/4")),
    ("FULL_LEFT", n_("Full Left")), ("FULL_BACK", n_("Full Back")),
    ("HEAD", n_("Head")), ("EYES", n_("Eyes Close-Up")), ("MOUTH", n_("Mouth Close-Up")),
    ("TORSO", n_("Torso")), ("HIPS", n_("Hips")),
    ("HAND_L", n_("Left Hand")), ("HAND_R", n_("Right Hand")),
    ("FOOT_L", n_("Left Foot")), ("FOOT_R", n_("Right Foot")),
)

WEAVE_CHOICES = (
    ("PLAIN_WEAVE", n_("Plain Weave (Cotton / Linen)")), ("TWILL_DENIM", n_("2/1 Twill / Denim")),
    ("SATIN", n_("Satin / Silk Weave")), ("RIB_KNIT", n_("1x1 Rib Knit")),
    ("JERSEY_KNIT", n_("Jersey Knit (T-Shirt)")), ("HOSIERY_SHEER", n_("Sheer Hosiery / Nylon")),
    ("LACE_FLORAL", n_("Floral Scalloped Lace")), ("WOOL_LOOPS", n_("Boucle / Wool Loops")),
)
RES_CHOICES = (("256", "256"), ("512", "512"), ("1024", n_("1K")), ("2048", n_("2K")))
MAX_INF_CHOICES = (("4", n_("4 Bones (Unity/VRChat/glTF)")), ("8", n_("8 Bones (Godot)")))
FIT_MODE_CHOICES = (("STRAIN", n_("Strain %")), ("CONTACT", n_("Body Proximity")), ("COMBINED", n_("Combined")))

SLIDER_SPECS = {
    "height_cm": ("height_cm", 120.0, 210.0, 1.0), "shoulder_scale": ("shoulder_scale", 0.70, 1.35, 0.02),
    "chest_scale": ("chest_scale", 0.70, 1.35, 0.02), "waist_scale": ("waist_scale", 0.70, 1.35, 0.02),
    "hip_scale": ("hip_scale", 0.70, 1.35, 0.02), "thigh_scale": ("thigh_scale", 0.70, 1.35, 0.02),
    "plantar_load": ("plantar_load", 0.0, 1.0, 0.05), "arch_lift": ("arch_lift", -0.8, 0.8, 0.05),
    "toe_splay": ("toe_splay", 0.0, 1.2, 0.05),
    "nail_bed_depth": ("nail_bed_depth", 0.0, 1.0, 0.05), "toe_groove_strength": ("toe_groove_strength", 0.0, 1.0, 0.05),
    "relief": ("relief", 0.0, 1.8, 0.05), **gnm_sec.GNM_SLIDER_SPECS, **eye_sec.EYE_SLIDER_SPECS, **param_sec.CHAR_COUPLED_SLIDER_SPECS,
}

CHIP_DONE, CHIP_WARN, ERROR_KIND, INFO_KIND = "done", "needs_you", "error", "info"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    object_name: str = ""
    armature_name: str = ""
    body_name: str = ""
    tri_count: int = 0
    measured_height_cm: float = 0.0
    keep_clear: tuple = keep.NOTHING
    gnm_head_installed: bool = False
    gnm_body_installed: bool = False
    gnm_setup_running: bool = False
    gnm_setup_failed: bool = False
    gnm_setup_status: str = ""
    gnm_is_head: bool = False
    gnm_active_version: str = ""
    gnm_slider_count: int = 0
    gnm_sliders_mm: tuple = ()
    gnm_pbr_res: int = 0
    gnm_facial_hair_summary: str = ""
    coupled_recipe: tuple = ()


class CharStudioCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "measure", "frame_camera", "apply_proportions", "apply_extremity",
        "setup_foot_contact", "bake_foot_contact", "export_foot_contact",
        "skin_reduce", "bake_textile", "paint_fit_map",
        *gnm_sec.GNM_SCENE_ACTIONS,
        "avatar_analyze", "avatar_mask", "avatar_restore", "avatar_atlas", "avatar_export_copy",
        *eye_sec.EYE_SCENE_ACTIONS, *param_sec.CHAR_COUPLED_SCENE_ACTIONS,
    })

    def __init__(self, source):
        self.source = source
        self.camera_preset = "FULL_THREE_QUARTER"
        self.height_cm = 165.0
        self._height_obj = ""
        self._height_dirty = False
        self._relief_dirty = False
        self._splay_dirty = False
        self.shoulder_scale = self.chest_scale = self.waist_scale = self.hip_scale = self.thigh_scale = 1.0
        self.write_as_shape_key = True
        param_sec.init_char_coupled_state(self)
        self.plantar_load = 0.45
        self.arch_lift = 0.20
        self.toe_splay = 0.0
        self.nail_bed_depth = 0.45
        self.toe_groove_strength = 0.35
        self.max_influences = "4"
        self.weave_type = "PLAIN_WEAVE"
        self.resolution = "512"
        self.relief = 0.65
        self.strain_reactive_sheer = False
        self.fit_mode = "STRAIN"
        self.apply_chord_clearance = False
        gnm_sec.init_gnm_state(self)
        self.prop_open = False
        self.ext_open = False
        self.skin_open = False
        self.textile_open = False
        self.head_open = False
        self.avatar_open = False
        self.avatar_platform = "VRCHAT_PC"
        self.avatar_mode = "TOGGLEABLE_MASK"
        eye_sec.init_eye_state(self)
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

    @property
    def animated(self):
        return bool(self._gnm_setup_active)

    def select_target_tab(self, target_tab):
        tok = str(target_tab or "").strip().upper()
        if tok in ("BODY", "GNM_BODY"):
            eye_sec.select_char_tab(self, "HEAD")
            gnm_sec.select_gnm_mode(self, "BODY")
        else:
            eye_sec.select_char_tab(self, target_tab)
            if tok == "HEAD":
                gnm_sec.select_gnm_mode(self, "HEAD")

    def _sync_obj(self, snap):
        if snap.object_name != self._height_obj:
            prev_obj = self._height_obj
            self._height_obj = snap.object_name
            self._height_dirty = False
            self.height_cm = round(snap.measured_height_cm, 1) if 120.0 <= snap.measured_height_cm <= 210.0 else 165.0
            if prev_obj or snap.gnm_sliders_mm:
                gnm_sec._sync_mm_value_from_snap(self, snap)
            param_sec.hydrate_char_coupled_state(self, snap)

    def add_gnm_portrait_photos(self, filepaths):
        cur = list(getattr(self, "gnm_portrait_paths", ()) or ())
        for fp in filepaths:
            s = str(fp or "").strip()
            if s and s not in cur and len(cur) < 5:
                cur.append(s)
        self.gnm_portrait_paths = cur[:5]
        self.head_open = True
        self.gnm_mode = "HEAD"
        self.gnm_head_tab = "PORTRAIT"
        self._version += 1

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self._gnm_setup_active = bool(snap.gnm_setup_running)
        return (
            snap.object_name, snap.armature_name, snap.body_name, snap.tri_count, snap.measured_height_cm,
            snap.keep_clear, self.camera_preset, self.height_cm, self._height_dirty, self.shoulder_scale,
            self.chest_scale, self.waist_scale, self.hip_scale, self.thigh_scale, self.write_as_shape_key,
            self.plantar_load, self.arch_lift, self.toe_splay, self.nail_bed_depth, self.toe_groove_strength,
            self.max_influences, self.weave_type, self.resolution, self.relief, self._relief_dirty,
            self.strain_reactive_sheer, self.fit_mode, self.apply_chord_clearance, self.prop_open,
            self.ext_open, self.skin_open, self.textile_open, self.avatar_open,
            self.avatar_platform, self.avatar_mode, eye_sec.eye_version_key(self),
            gnm_sec.gnm_version_key(self, snap),
            snap.coupled_recipe, param_sec.char_coupled_version_key(self),
            self.open_choice, self.status, self.error,
            self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        snap = self.source.snapshot()
        self._sync_obj(snap)
        self.screen = snap.keep_clear
        self.region_h = region_h
        self._gnm_setup_active = bool(snap.gnm_setup_running)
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

    def _choice(self, b, key, choices, current):
        b.choice(key, [(k, iface_(l)) for k, l in choices], current, "choice_open",
                 open=lambda k=key: not self.fold.folded and self.open_choice == k, close_action="choice_close")

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=14)
        if folded:
            return self._folded(b, snap)
        top = b.y
        b.icon("char_studio", b.pad, b.y, 32)
        text_x = b.pad + 42 * b.s
        b.paragraph(iface_(TITLE), 16, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.2)
        b.header_bottom = max(b.y, top + 32 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s

        if not snap.object_name:
            chips = [(CHIP_WARN, iface_(CHIP_NO_OBJ))]
        else:
            chips = [(CHIP_DONE, snap.object_name), (CHIP_DONE, iface_(CHIP_TRIS, tris=snap.tri_count))]
            if snap.armature_name:
                chips.append((CHIP_DONE, iface_(CHIP_RIG, name=snap.armature_name)))
            if snap.measured_height_cm > 0.0:
                chips.append((CHIP_DONE, iface_(CHIP_HEIGHT, cm=f"{snap.measured_height_cm:.1f}")))
        b.chips(chips)
        b.gap(4)
        b.paragraph(iface_(SUBTITLE), 11.5, kit.MUTED, leading=1.25)
        b.gap(6)

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(4)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(4)

        has_obj = bool(snap.object_name)
        b.paragraph(iface_(MEASURE_SECTION), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        self._choice(b, "camera_preset", CAMERA_CHOICES, self.camera_preset)
        b.gap(3)
        b.buttons([
            ("measure", None, iface_(MEASURE_BTN), "primary", has_obj),
            ("frame_camera", None, iface_(FRAME_CAM_BTN), "secondary", has_obj),
        ], align="left", height=28)
        b.gap(4)

        b.disclosure("toggle_prop", iface_(PROP_SECTION), self.prop_open)
        if self.prop_open:
            b.gap(3)
            for key, lbl, lo, hi, unit in (
                ("height_cm", HEIGHT_LABEL, 120.0, 210.0, "cm"), ("shoulder_scale", SHOULDER_LABEL, 0.70, 1.35, "x"),
                ("chest_scale", CHEST_LABEL, 0.70, 1.35, "x"), ("waist_scale", WAIST_LABEL, 0.70, 1.35, "x"),
                ("hip_scale", HIP_LABEL, 0.70, 1.35, "x"), ("thigh_scale", THIGH_LABEL, 0.70, 1.35, "x"),
            ):
                b.slider("slider", key, iface_(lbl), getattr(self, key), lo, hi, unit=unit)
                b.gap(2)
            b.toggle("toggle_sk", None, iface_(SHAPE_KEY_TOGGLE), self.write_as_shape_key)
            b.gap(3)
            b.buttons([("apply_proportions", None, iface_(APPLY_PROP_BTN), "primary", has_obj)], align="left", height=28)
            param_sec.build_char_coupled_controls(self, b, kit, has_obj, has_recipe=bool(snap.coupled_recipe))
        b.gap(3)

        b.disclosure("toggle_ext", iface_(EXT_SECTION), self.ext_open)
        if self.ext_open:
            b.gap(3)
            for key, lbl, lo, hi in (
                ("plantar_load", PLANTAR_LABEL, 0.0, 1.0), ("arch_lift", ARCH_LABEL, -0.8, 0.8),
                ("toe_splay", TOE_SPLAY_LABEL, 0.0, 1.2), ("nail_bed_depth", NAIL_LABEL, 0.0, 1.0),
                ("toe_groove_strength", GROOVE_LABEL, 0.0, 1.0),
            ):
                b.slider("slider", key, iface_(lbl), getattr(self, key), lo, hi, unit="")
                b.gap(2)
            b.buttons([("apply_extremity", None, iface_(APPLY_EXT_BTN), "primary", has_obj),
                       ("setup_foot_contact", None, iface_(FC_SETUP_BTN), "secondary", has_obj)], align="left", height=28)
            b.gap(2)
            b.buttons([("bake_foot_contact", None, iface_(FC_BAKE_BTN), "secondary", has_obj),
                       ("export_foot_contact", None, iface_(FC_EXPORT_BTN), "secondary", True)], align="left", height=26)
        b.gap(3)

        b.disclosure("toggle_skin", iface_(SKIN_SECTION), self.skin_open)
        if self.skin_open:
            b.gap(3)
            b.paragraph(iface_(MAX_INF_LABEL), 11.5, kit.MUTED, leading=1.2)
            self._choice(b, "max_influences", MAX_INF_CHOICES, self.max_influences)
            b.gap(3)
            b.buttons([("skin_reduce", None, iface_(SKIN_BTN), "primary", bool(has_obj and snap.armature_name))], align="left", height=28)
        b.gap(3)

        b.disclosure("toggle_textile", iface_(TEXTILE_SECTION), self.textile_open)
        if self.textile_open:
            b.gap(3)
            b.paragraph(iface_(WEAVE_LABEL), 11.5, kit.MUTED, leading=1.2)
            self._choice(b, "weave_type", WEAVE_CHOICES, self.weave_type)
            b.gap(2)
            self._choice(b, "resolution", RES_CHOICES, self.resolution)
            b.gap(2)
            b.slider("slider", "relief", iface_(RELIEF_LABEL), self.relief, 0.0, 1.8, unit="")
            b.gap(2)
            b.toggle("toggle_sheer", None, iface_(SHEER_TOGGLE), self.strain_reactive_sheer)
            b.gap(2)
            b.paragraph(iface_(FIT_MODE_LABEL), 11.5, kit.MUTED, leading=1.2)
            self._choice(b, "fit_mode", FIT_MODE_CHOICES, self.fit_mode)
            b.gap(2)
            b.toggle("toggle_clearance", None, iface_(CLEARANCE_TOGGLE), self.apply_chord_clearance)
            b.gap(3)
            b.buttons([
                ("bake_textile", None, iface_(BAKE_TEXTILE_BTN), "primary", has_obj),
                ("paint_fit_map", None, iface_(FIT_MAP_BTN), "secondary", has_obj),
            ], align="left", height=28)
        b.gap(3)

        gnm_sec.build_head_section(self, b, snap, has_obj)

        b.gap(3)
        b.disclosure("toggle_avatar", iface_(AVATAR_SECTION), self.avatar_open)
        if self.avatar_open:
            b.gap(3)
            b.paragraph(iface_(AVATAR_PLAT_LABEL), 11.5, kit.MUTED, leading=1.2)
            self._choice(b, "avatar_platform", AVATAR_PLAT_CHOICES, self.avatar_platform)
            b.gap(2)
            b.paragraph(iface_(AVATAR_MODE_LABEL), 11.5, kit.MUTED, leading=1.2)
            self._choice(b, "avatar_mode", AVATAR_MODE_CHOICES, self.avatar_mode)
            b.gap(4)
            b.buttons([("avatar_analyze", None, iface_(AVATAR_ANALYZE_BTN), "secondary", True),
                       ("avatar_mask", None, iface_(AVATAR_MASK_BTN), "primary", has_obj),
                       ("avatar_restore", None, iface_(AVATAR_RESTORE_BTN), "secondary", has_obj)], align="left", height=26)
            b.gap(3)
            b.buttons([("avatar_atlas", None, iface_(AVATAR_ATLAS_BTN), "secondary", True),
                       ("avatar_export_copy", None, iface_(AVATAR_EXPORT_BTN), "secondary", has_obj)], align="left", height=26)

        eye_sec.build_eye_section(self, b, has_obj)

        b.gap(6)
        b.rule()
        b.gap(4)
        b.buttons([("done", None, iface_(DONE), "secondary", True)], align="left", height=28)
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
        elif eye_sec.toggle_char_section(self, action):
            pass
        elif action in ("toggle_sk", "toggle_sheer", "toggle_clearance"):
            attr = {
                "toggle_sk": "write_as_shape_key", "toggle_sheer": "strain_reactive_sheer",
                "toggle_clearance": "apply_chord_clearance",
            }[action]
            setattr(self, attr, not getattr(self, attr))
        elif param_sec.handle_char_coupled_ui_action(self, action):
            pass
        elif gnm_sec.handle_gnm_action(self, action, value, snap=self.source.snapshot()):
            pass
        elif action == "weave_type":
            self.weave_type = str(value)
            spec = WEAVE_PRESET_SPECS.get(self.weave_type)
            if spec is not None:
                self.relief = round(float(spec["relief"]), 2)
            self._relief_dirty = False
            self.open_choice = None
        elif eye_sec.handle_eye_choice(self, action, value):
            pass
        elif action in ("camera_preset", "max_influences", "resolution", "fit_mode", "avatar_platform", "avatar_mode"):
            setattr(self, action, str(value))
            self.open_choice = None
        elif ctrl.step_slider(self, action, value, {**SLIDER_SPECS, **gnm_sec.dynamic_gnm_slider_specs(self)}):
            skey = value[0] if isinstance(value, tuple) and value else value
            if skey == "height_cm":
                self._height_dirty = True
            elif skey == "relief":
                self._relief_dirty = True
            elif skey == "toe_splay":
                self._splay_dirty = True
        elif action in self.scene_actions:
            self.open_choice = None
            self._sync_obj(self.source.snapshot())
            params = {
                "camera_preset": self.camera_preset, "height_cm": (float(self.height_cm) if self._height_dirty else None),
                "shoulder_scale": float(self.shoulder_scale), "chest_scale": float(self.chest_scale),
                "waist_scale": float(self.waist_scale), "hip_scale": float(self.hip_scale),
                "thigh_scale": float(self.thigh_scale), "write_as_shape_key": bool(self.write_as_shape_key),
                "plantar_load": float(self.plantar_load), "arch_lift": float(self.arch_lift),
                "toe_splay": float(self.toe_splay), "toe_splay_edited": bool(self._splay_dirty),
                "nail_bed_depth": float(self.nail_bed_depth), "toe_groove_strength": float(self.toe_groove_strength),
                "max_influences": int(self.max_influences), "weave_type": self.weave_type,
                "resolution": int(self.resolution), "relief": (float(self.relief) if self._relief_dirty else None),
                "strain_reactive_sheer": bool(self.strain_reactive_sheer), "mode": self.fit_mode,
                "apply_chord_clearance": bool(self.apply_chord_clearance),
                "avatar_platform": self.avatar_platform, "avatar_mode": self.avatar_mode,
                **gnm_sec.collect_gnm_params(self),
                **eye_sec.collect_eye_params(self),
                **param_sec.collect_char_coupled_params(self, action),
            }
            ok, kind, title, body = self.source.apply(action, host, params=params)
            self.error, self.status = ("" if ok else title), ((kind, title, body) if (ok and title) else None)
            if ok and action in ("measure", "apply_proportions", "apply_coupled_recipe", "reset_coupled_recipe"):
                snap_now = self.source.snapshot()
                self._height_obj, self._height_dirty = snap_now.object_name, False
                if 120.0 <= snap_now.measured_height_cm <= 210.0: self.height_cm = round(snap_now.measured_height_cm, 1)
        self._version += 1
        host.redraw()
