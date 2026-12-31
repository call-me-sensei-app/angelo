# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Mixer & Gobos/IES corner card (``card_host``): live per-group exposure, tint, solo/mute, push & gobos.

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL).
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, studio_command_palette as pal
from .light_mixer_spec import TINT_PRESET_RGB
from .studios.cine_camera import card_section as cine_sec
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "light_mixer"
WIDTH = 440
PAGE_SIZE = 3

TITLE = n_("Light Mixer & Camera")
TAB_MIXER = n_("Mixer")
TAB_CAMERA = n_("Camera")
TAB_VCAM = n_("VCam")
TAB_TRACK = n_("Track")
TAB_LOOK = n_("Lookdev")
TAB_VFX = n_("VFX")
TRACK_HINT = n_("Auto camera tracking (GRIC Free/Tripod), gauge-fixed GNC BA, lens overscan & CGI-to-plate compositor rig.")
LOOK_HINT = n_("Scene-linear additive halation/bloom, Kodak/Fuji/ACES looks, calibrated Macbeth 24 + chrome/grey balls & 360° turntable.")
VFX_HINT = n_("Shadow Catcher Pro, sampled plate grain, optical light wrap, native overscan, 32-bit STMaps & LookDev rig.")
VFX_STATUS_FMT = n_("Overscan: {ov}% · Shadow Catchers: {sc} · Rig: {rig}")
VFX_STATUS_ON = n_("Active")
VFX_STATUS_OFF = n_("None")
VFX_PLATE_LABEL = n_("Plate / HDRI Image Path")
VFX_PLATE_PH = n_("Path to .exr, .png or .hdr plate / HDRI")
VFX_OVERSCAN_LABEL = n_("Camera Overscan")
VFX_LENS_LABEL = n_("Lens Radial Distortion (K1)")
VFX_INGEST_BTN = n_("Ingest Plate")
VFX_SHADOW_BTN = n_("Shadow Catcher Pro")
VFX_GRAIN_BTN = n_("Match Plate Grain")
VFX_WRAP_BTN = n_("Optical Light Wrap")
VFX_OVERSCAN_BTN = n_("Apply Overscan")
VFX_CLEAR_OV_BTN = n_("Clear Overscan")
VFX_STMAP_BTN = n_("Generate STMaps")
VFX_VERIFY_STMAP_BTN = n_("Verify STMap")
VFX_LOOKDEV_BTN = n_("Spawn LookDev Rig")
VFX_REM_LOOKDEV_BTN = n_("Remove Rig")
VFX_WEDGE_BTN = n_("Turntable Wedge")
VFX_UNCLIP_BTN = n_("Unclip HDRI Sun")
VFX_OVERSCAN_CHOICES = (("5.0", "5%"), ("10.0", "10%"), ("15.0", "15%"), ("20.0", "20%"))
VFX_K1_CHOICES = (("0.0", n_("Flat (0.0)")), ("-0.06", n_("Mild Barrel (-0.06)")), ("-0.10", n_("Wide Barrel (-0.10)")), ("0.06", n_("Pincushion (+0.06)")))
VCAM_HINT = n_("Pair Android WebXR 6-DoF AR or iOS gyro + touch stick over local HTTPS, then bake smooth One-Euro camera motion.")
VCAM_START_BTN = n_("Start Phone VCam")
VCAM_STOP_BTN = n_("Stop VCam")
VCAM_BAKE_BTN = n_("Bake VCam")
VCAM_REMOVE_BTN = n_("Remove VCam Rig")
CAM_RIG_LABEL = n_("Motion Camera Rig")
CAM_EV_BTN = n_("Apply Physical EV")
CAM_LEVEL_BTN = n_("Level Verticals")
CAM_RIG_ADD_BTN = n_("Add Camera Rig")
CAM_RIG_BAKE_BTN = n_("Bake Rig")
CAM_RIG_REM_BTN = n_("Remove Rig")
CAM_RELIGHT_BTN = n_("Backplate Relight")
CAM_MATCH_BTN = n_("Match Camera")
CAM_BACKPLATE_LABEL = n_("Backplate Image (For Match / Relight)")
CAM_BACKPLATE_PH = n_("Path to .png, .jpg, or .exr backplate")
CAM_FSTOP_LABEL = n_("Aperture (f-Stop)")
CAM_SHUTTER_LABEL = n_("Shutter Speed")
CAM_ISO_LABEL = n_("ISO Sensitivity")
CAM_KELVIN_LABEL = n_("White Balance (K)")
CAM_TAB_CHOICES = (("MIXER", TAB_MIXER), ("CAMERA", TAB_CAMERA), ("VCAM", TAB_VCAM), ("TRACK", TAB_TRACK), ("LOOK", TAB_LOOK), ("VFX", TAB_VFX))
CAM_RIG_CHOICES = (
    ("LAZY_FOLLOW", n_("Lazy Follow (Select Target)")),
    ("HANDHELD", n_("Handheld Shake")),
    ("TARGET_SWITCH", n_("Target Switch (Select Targets)")),
    ("TURNTABLE", n_("Product Turntable")),
)
CAM_FSTOP_CHOICES = (("1.4", "f/1.4"), ("2.8", "f/2.8"), ("5.6", "f/5.6"), ("11.0", "f/11"))
CAM_SHUTTER_CHOICES = (("0.033333", "1/30 s"), ("0.016667", "1/60 s"), ("0.008", "1/125 s"), ("0.002", "1/500 s"))
CAM_ISO_CHOICES = (("100", "ISO 100"), ("400", "ISO 400"), ("800", "ISO 800"), ("1600", "ISO 1600"))
CAM_KELVIN_CHOICES = (("3200", "3200K"), ("5600", "5600K"), ("6500", "6500K"), ("7500", "7500K"))
CHIP_GROUPS = n_("{count} Groups")
CHIP_NO_GROUPS = n_("No Light Groups")
CHIP_SOLO = n_("Solo: {group}")
CHIP_GOBO = n_("Gobo: {pattern}")
CHIP_CYCLES_ONLY = n_("Compositor Light Groups render in Cycles")
CHIP_CAM_ACTIVE = n_("Cam: {name}")
CHIP_CAM_NONE = n_("No Active Camera")
CHIP_CAM_RIG = n_("Rig: {support}")
CHIP_CAM_LENS = n_("Lens: {lens}")
CHIP_CAM_CRITIC = n_("Critic: {status}")
NO_GROUPS_HINT = n_("Click Setup Light Groups to split scene lights into interactive post-render mixer channels.")
SETUP_BTN = n_("Setup Light Groups")
PUSH_BTN = n_("Push to Scene Lights")
RESET_BTN = n_("Reset to Baseline")
SOLO_BTN = n_("Solo")
MUTE_BTN = n_("Mute")
EV_BADGE = n_("{ev} EV")
EV_STEP_M1 = n_("-1 EV")
EV_STEP_M025 = n_("-0.25 EV")
EV_STEP_P025 = n_("+0.25 EV")
EV_STEP_P1 = n_("+1 EV")
TINT_NEUTRAL = n_("Neutral")
TINT_WARM = n_("Warm")
TINT_COOL = n_("Cool")
TINT_CUSTOM = n_("Custom")
PAGE_PREV_BTN = n_("Prev")
PAGE_NEXT_BTN = n_("Next")
PAGE_STATUS = n_("Page {page} / {pages}")
GOBO_SECTION = n_("Gobo / IES Projector")
ACTIVE_LIGHT_LABEL = n_("Active Light: {name} ({pattern})")
NO_LIGHT_HINT = n_("Select a light in the 3D view to project a procedural Gobo or IES profile.")
GOBO_PATTERN_LABEL = n_("Projection Pattern")
GOBO_SCALE_LABEL = n_("Pattern Scale")
GOBO_SOFTNESS_LABEL = n_("Edge Softness")
GOBO_ROTATION_LABEL = n_("Rotation")
GOBO_CONTRAST_LABEL = n_("Contrast")
APPLY_GOBO_BTN = n_("Apply Gobo / IES")
CLEAR_GOBO_BTN = n_("Clear Gobo")
DONE = n_("Done")

GOBO_CHOICES = (
    ("WINDOW_BLINDS", n_("Window Blinds")),
    ("LEAF_CANOPY", n_("Leaf Canopy")),
    ("WINDOW_GRID", n_("Window Grid")),
    ("ARCH_WINDOW", n_("Arch Window")),
    ("STRIP_SOFTBOX", n_("Strip Softbox")),
    ("SPOT_FRESNEL", n_("Spot Fresnel")),
    ("CAUSTIC_RIPPLE", n_("Caustic Ripple")),
    ("WALL_WASH_IES", n_("Wall Wash IES")),
    ("NONE", n_("None")),
)
_GOBO_LABELS = dict(GOBO_CHOICES)

GOBO_SCALE_CHOICES = (
    ("4.0", n_("Fine")),
    ("2.0", n_("Medium")),
    ("0.8", n_("Wide")),
)

GOBO_SOFTNESS_CHOICES = (
    ("0.1", n_("Crisp")),
    ("0.25", n_("Balanced")),
    ("0.5", n_("Soft")),
)

GOBO_ROTATION_CHOICES = (
    ("0.0", "0°"),
    ("45.0", "45°"),
    ("90.0", "90°"),
)

GOBO_CONTRAST_CHOICES = (
    ("0.35", n_("Low")),
    ("0.75", n_("Medium")),
    ("0.95", n_("High")),
)

TINT_LABELS = {
    "NEUTRAL": TINT_NEUTRAL,
    "WARM": TINT_WARM,
    "COOL": TINT_COOL,
    "CUSTOM": TINT_CUSTOM,
}


def gobo_pattern_label(pattern):
    """Return the translated user-facing label for a Gobo/IES pattern enum token."""
    key = str(pattern or "NONE").upper()
    msg = _GOBO_LABELS.get(key)
    return iface_(msg) if msg is not None else str(pattern or "")

INFO_KIND, WARN_KIND, ERROR_KIND, SUCCESS_KIND = "info", "warn", "error", "success"  # i18n: ui_kit_status notice kinds
CHIP_DONE, CHIP_PREVIEW, CHIP_WARN = "done", "preview", "needs_you"  # i18n: ui_kit_status chip kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class MixerChannelItem:
    group: str
    ev: float = 0.0
    muted: bool = False
    solo: bool = False
    tint_preset: str = "NEUTRAL"
    tint_rgba: tuple = TINT_PRESET_RGB["NEUTRAL"]


@dataclass(frozen=True)
class Snapshot:
    channels: tuple = ()
    active_light: str = ""
    active_gobo: str = "NONE"
    render_engine: str = "CYCLES"
    keep_clear: tuple = keep.NOTHING
    vfx_overscan_pct: float = 0.0
    vfx_shadow_catchers: int = 0
    vfx_has_lookdev_rig: bool = False
    vfx_plate_name: str = ""
    active_camera: str = ""
    active_camera_focal_mm: float = 0.0
    cine_rig_support: str = ""
    cine_lens_kit: str = ""
    cine_proxy_exists: bool = False
    cine_audit_status: str = ""
    cine_audit_faults: int = 0
    cine_audit_looks: int = 0
    cine_audit_summary: str = ""
    cine_audit_frames: tuple = ()
    cine_audit_worst_frame: int = 0


class LightMixerCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "setup_groups", "ev_down", "ev_up", "ev_step", "cycle_tint", "set_tint", "toggle_solo",
        "toggle_mute", "push_scene", "reset_mixer", "apply_gobo", "clear_gobo",
        "cam_set_exposure", "cam_level_verticals", "cam_rig_add", "cam_rig_bake", "cam_rig_remove",
        "cam_relight", "cam_match_apply",
        "vcam_start", "vcam_stop", "vcam_bake", "vcam_remove",
        "mm_inspect", "mm_solve", "mm_orient", "mm_comp_rig",
        "look_film_apply", "look_film_remove", "look_add_kit", "look_turntable", "look_probe",
        "vfx_ingest_plate", "vfx_shadow_pro", "vfx_match_grain", "vfx_light_wrap", "vfx_set_overscan", "vfx_clear_overscan",
        "vfx_gen_stmaps", "vfx_verify_stmap", "vfx_spawn_lookdev", "vfx_remove_lookdev", "vfx_build_wedge", "vfx_unclip_hdri",
    }) | cine_sec.CINE_CARD_ACTIONS

    def __init__(self, source):
        self.source = source
        self.active_tab = "MIXER"
        self.cam_fstop = "2.8"
        self.cam_shutter = "0.008"
        self.cam_iso = "100"
        self.cam_kelvin = "5600"
        self.cam_rig_type = "TURNTABLE"
        cine_sec.init_cine_state(self)
        self.vfx_overscan = "10.0"
        self.vfx_k1 = "-0.06"
        self.backplate_field = FieldState()
        self._fields = {"backplate": self.backplate_field}
        self.gobo_pattern = "WINDOW_BLINDS"
        self.gobo_scale = "2.0"
        self.gobo_softness = "0.25"
        self.gobo_rotation = "0.0"
        self.gobo_contrast = "0.75"
        self.gobo_open = False
        self.page = 0
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def editor_fields(self):
        return tuple(self._fields.values())

    def select_target_tab(self, target_tab):
        tok = str(target_tab or "").strip().upper()
        if tok in ("CAMERA", "MATCH", "CAMERA_STUDIO", "CINE_CAMERA", "WEIGHTED_CAMERA"):
            self.active_tab = "CAMERA"
            if tok in ("CINE_CAMERA", "WEIGHTED_CAMERA"):
                self.cine_open = True
        elif tok in ("VCAM", "PHONE_VCAM", "VIRTUAL_CAMERA"):
            self.active_tab = "VCAM"
        elif tok in ("TRACK", "MATCHMOVE", "VFX_MATCHMOVE"):
            self.active_tab = "TRACK"
        elif tok in ("LOOK", "LOOKDEV", "LOOKDEV_TURNTABLE", "FILM_LOOK"):
            self.active_tab = "LOOK"
        elif tok in ("VFX", "VFX_PLATE", "VFX_LENS", "PLATE", "STMAP"):
            self.active_tab = "VFX"
        elif tok in ("MIXER", "LIGHTS"):
            self.active_tab = "MIXER"
        self.open_choice = None
        self._version += 1

    def reveal_control(self, action, value=None):
        """Unfold card and select the tab/disclosure owning ``action`` for Coach spotlighting."""
        if self.fold.folded:
            self.fold.folded = False
            SESSION["collapsed"] = False
        act = str(action or "")
        if act in cine_sec.CINE_CARD_ACTIONS or act.startswith("cine_"):
            self.active_tab = "CAMERA"
            self.cine_open = True
        elif act.startswith("cam_"):
            self.active_tab = "CAMERA"
        elif act.startswith("vcam_"):
            self.active_tab = "VCAM"
        elif act.startswith("mm_"):
            self.active_tab = "TRACK"
        elif act.startswith("look_"):
            self.active_tab = "LOOK"
        elif act.startswith("vfx_"):
            self.active_tab = "VFX"
        elif act in ("apply_gobo", "clear_gobo"):
            self.active_tab = "MIXER"
            self.gobo_open = True
        else:
            self.active_tab = "MIXER"
        self.open_choice = None
        self._version += 1
        return True

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def version(self):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        return (
            state.channels, state.active_light, state.active_gobo, state.render_engine, state.keep_clear,
            state.vfx_overscan_pct, state.vfx_shadow_catchers, state.vfx_has_lookdev_rig, state.vfx_plate_name,
            state.active_camera, state.active_camera_focal_mm, state.cine_rig_support, state.cine_lens_kit,
            state.cine_proxy_exists, state.cine_audit_status, state.cine_audit_faults, state.cine_audit_looks,
            state.cine_audit_summary, state.cine_audit_frames, state.cine_audit_worst_frame,
            self.active_tab, self.cam_fstop, self.cam_shutter, self.cam_iso, self.cam_kelvin, self.cam_rig_type,
            cine_sec.cine_version_tuple(self),
            self.vfx_overscan, self.vfx_k1,
            self.backplate_field.text, self.backplate_field.editing,
            self.gobo_pattern, self.gobo_scale, self.gobo_softness, self.gobo_rotation, self.gobo_contrast,
            self.gobo_open, self.page, self.open_choice, self.status, self.error, self.fold.folded,
            SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        self.region_h = region_h
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, state, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, state):
        parts = [iface_(TITLE)]
        if state.channels:
            parts.append(str(len(state.channels)))
        b.heading(join(parts, card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _choice(self, b, key, choices, current, *, enabled=True):
        b.choice(
            key,
            [(k, iface_(lbl)) for k, lbl in choices],
            current,
            "choice_open",
            open=lambda k=key: not self.fold.folded and self.open_choice == k,
            enabled=enabled,
            close_action="choice_close",
        )

    def _build_chips(self, b, state):
        if self.active_tab == "CAMERA":
            chips = [
                (CHIP_DONE, iface_(CHIP_CAM_ACTIVE, name=state.active_camera))
                if state.active_camera else (CHIP_PREVIEW, iface_(CHIP_CAM_NONE)),
            ]
            if state.cine_rig_support:
                chips.append((CHIP_DONE, iface_(CHIP_CAM_RIG, support=state.cine_rig_support)))
            if state.cine_lens_kit:
                lens_lbl = f"{state.cine_lens_kit} ({state.active_camera_focal_mm:.0f}mm)" if state.active_camera_focal_mm > 0 else state.cine_lens_kit
                chips.append((CHIP_PREVIEW, iface_(CHIP_CAM_LENS, lens=lens_lbl)))
            elif state.active_camera_focal_mm > 0:
                chips.append((CHIP_PREVIEW, iface_(CHIP_CAM_LENS, lens=f"{state.active_camera_focal_mm:.0f}mm")))
            if state.cine_audit_status:
                c_kind = CHIP_DONE if state.cine_audit_status == "PASS" else CHIP_WARN
                chips.append((c_kind, iface_(CHIP_CAM_CRITIC, status=state.cine_audit_status)))
            b.chips(chips)
            return
        chips = [
            (CHIP_DONE, iface_(CHIP_GROUPS, count=len(state.channels)))
            if state.channels else (CHIP_PREVIEW, iface_(CHIP_NO_GROUPS)),
        ]
        if state.render_engine and state.render_engine != "CYCLES":
            chips.append((CHIP_WARN, iface_(CHIP_CYCLES_ONLY)))
        solo_ch = next((ch for ch in state.channels if ch.solo), None)
        if solo_ch is not None:
            chips.append((CHIP_WARN, iface_(CHIP_SOLO, group=solo_ch.group)))
        if state.active_light and state.active_gobo and state.active_gobo != "NONE":
            chips.append((CHIP_DONE, iface_(CHIP_GOBO, pattern=gobo_pattern_label(state.active_gobo))))
        b.chips(chips)

    def _build_channel_strip(self, b, ch):
        row_top, b.y = b.y, b.y + (24.0 - 12.0 * 1.3) / 2 * b.s   # The title centred on the 24 px Solo/Mute pills.
        ev_badge = iface_(EV_BADGE, ev=f"{ch.ev:+.2f}")
        header_room = max(80.0 * b.s, b.inner - 150.0 * b.s)
        raw_title = f"{ch.group}  ·  {ev_badge}"
        elide_fn = getattr(b.view, "elide", None)
        title_txt = elide_fn(raw_title, header_room, 12.0 * b.s) if callable(elide_fn) else raw_title
        b.paragraph(title_txt, 12.0, kit.MUTED if ch.muted else kit.TEXT, x=b.pad, width=header_room, leading=1.3,
                    role="text")   # Not a section title: level with the Solo/Mute pills sharing its row.
        text_bottom, b.y = b.y, row_top
        b.buttons([
            ("toggle_solo", ch.group, iface_(SOLO_BTN), "selected" if ch.solo else "secondary", True),
            ("toggle_mute", ch.group, iface_(MUTE_BTN), "destructive" if ch.muted else "secondary", True),
        ], align="right", size=11.5, height=24)
        b.y = max(text_bottom, b.y) + 3 * b.s
        b.buttons([
            ("ev_step", f"{ch.group}|-1.0", iface_(EV_STEP_M1), "secondary", True),
            ("ev_step", f"{ch.group}|-0.25", iface_(EV_STEP_M025), "secondary", True),
            ("ev_step", f"{ch.group}|+0.25", iface_(EV_STEP_P025), "secondary", True),
            ("ev_step", f"{ch.group}|+1.0", iface_(EV_STEP_P1), "secondary", True),
        ], align="left", size=11.5, height=24)
        b.gap(3)
        custom_swatch = (
            tuple(ch.tint_rgba) if (ch.tint_preset == "CUSTOM" and len(ch.tint_rgba) >= 4)
            else TINT_PRESET_RGB["CUSTOM"]
        )
        tint_segs = [
            (f"{ch.group}|NEUTRAL", iface_(TINT_NEUTRAL), TINT_PRESET_RGB["NEUTRAL"]),
            (f"{ch.group}|WARM", iface_(TINT_WARM), TINT_PRESET_RGB["WARM"]),
            (f"{ch.group}|COOL", iface_(TINT_COOL), TINT_PRESET_RGB["COOL"]),
            (f"{ch.group}|CUSTOM", iface_(TINT_CUSTOM), custom_swatch),
        ]
        b.segmented("set_tint", tint_segs, f"{ch.group}|{ch.tint_preset}", width=b.inner)
        b.gap(20)   # A channel break, clearly wider than the spacing inside a channel strip.

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, state)

        top = b.y
        b.icon("light_mixer", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=room, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 5 * b.s

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)

        self._build_chips(b, state)
        b.gap(4)
        b.segmented("tab_select", [(k, iface_(lbl)) for k, lbl in CAM_TAB_CHOICES], self.active_tab, width=b.inner)
        b.gap(5)
        if self.active_tab == "TRACK":
            b.notice(INFO_KIND, iface_(TRACK_HINT))
            b.gap(4)
            b.buttons([
                ("mm_inspect", None, iface_("Inspect Tracks"), "secondary", True),
                ("mm_solve", None, iface_("Solve Camera"), "primary", True),
            ], align="left", height=28)
            b.gap(3)
            b.buttons([
                ("mm_orient", None, iface_("Orient Ground"), "secondary", True),
                ("mm_comp_rig", None, iface_("Build Plate Comp Rig"), "secondary", True),
                ("done", None, iface_(DONE), "secondary", True),
            ], align="left", height=28)
            b.collapse_button("collapse", False)
            b.close_button("done")
            return b
        if self.active_tab == "LOOK":
            b.notice(INFO_KIND, iface_(LOOK_HINT))
            b.gap(4)
            b.buttons([
                ("look_film_apply", None, iface_("Apply Kodak 2383 Look"), "primary", True),
                ("look_film_remove", None, iface_("Remove Look"), "secondary", True),
            ], align="left", height=28)
            b.gap(3)
            b.buttons([
                ("look_add_kit", None, iface_("Add Macbeth & Spheres"), "secondary", True),
                ("look_turntable", None, iface_("Build 360° Turntable"), "secondary", True),
            ], align="left", height=28)
            b.gap(3)
            b.buttons([
                ("look_probe", None, iface_("Probe Luminance"), "secondary", True),
                ("done", None, iface_(DONE), "secondary", True),
            ], align="left", height=28)
            b.collapse_button("collapse", False)
            b.close_button("done")
            return b
        if self.active_tab == "VFX":
            has_bp = bool(self.backplate_field.text.strip())
            b.paragraph(iface_(VFX_HINT), 11.5, kit.MUTED, leading=1.25)
            b.gap(3)
            b.paragraph(
                iface_(
                    VFX_STATUS_FMT,
                    ov=f"{state.vfx_overscan_pct:.0f}",
                    sc=state.vfx_shadow_catchers,
                    rig=iface_(VFX_STATUS_ON if state.vfx_has_lookdev_rig else VFX_STATUS_OFF),
                ),
                11.5, kit.TEXT, leading=1.2,
            )
            b.gap(4)
            b.text_field("field", "backplate", self.backplate_field, placeholder=iface_(VFX_PLATE_PH), label=iface_(VFX_PLATE_LABEL))
            b.gap(4)
            b.paragraph(iface_(VFX_OVERSCAN_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "vfx_overscan", VFX_OVERSCAN_CHOICES, self.vfx_overscan)
            b.gap(3)
            b.paragraph(iface_(VFX_LENS_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "vfx_k1", VFX_K1_CHOICES, self.vfx_k1)
            b.gap(4)
            b.buttons([
                ("vfx_shadow_pro", None, iface_(VFX_SHADOW_BTN), "primary", True),
                ("vfx_ingest_plate", None, iface_(VFX_INGEST_BTN), "secondary", has_bp),
            ], align="left", height=28)
            b.gap(3)
            b.buttons([
                ("vfx_match_grain", None, iface_(VFX_GRAIN_BTN), "secondary", True),
                ("vfx_light_wrap", None, iface_(VFX_WRAP_BTN), "secondary", True),
            ], align="left", height=28)
            b.gap(3)
            b.buttons([
                ("vfx_set_overscan", None, iface_(VFX_OVERSCAN_BTN), "secondary", True),
                ("vfx_clear_overscan", None, iface_(VFX_CLEAR_OV_BTN), "secondary", state.vfx_overscan_pct > 0.0),
                ("vfx_gen_stmaps", None, iface_(VFX_STMAP_BTN), "secondary", True),
            ], align="left", height=28)
            b.gap(3)
            b.buttons([
                ("vfx_verify_stmap", None, iface_(VFX_VERIFY_STMAP_BTN), "secondary", True),
                ("vfx_spawn_lookdev", None, iface_(VFX_LOOKDEV_BTN), "secondary", True),
                ("vfx_remove_lookdev", None, iface_(VFX_REM_LOOKDEV_BTN), "secondary", state.vfx_has_lookdev_rig),
            ], align="left", height=28)
            b.gap(3)
            b.buttons([
                ("vfx_build_wedge", None, iface_(VFX_WEDGE_BTN), "secondary", True),
                ("vfx_unclip_hdri", None, iface_(VFX_UNCLIP_BTN), "secondary", True),
                ("done", None, iface_(DONE), "secondary", True),
            ], align="left", height=28)
            b.collapse_button("collapse", False)
            b.close_button("done")
            return b
        if self.active_tab == "VCAM":
            b.notice(INFO_KIND, iface_(VCAM_HINT))
            b.gap(4)
            b.buttons([
                ("vcam_start", None, iface_(VCAM_START_BTN), "primary", True),
                ("vcam_stop", None, iface_(VCAM_STOP_BTN), "secondary", True),
            ], align="left", height=28)
            b.gap(3)
            b.buttons([
                ("vcam_bake", None, iface_(VCAM_BAKE_BTN), "secondary", True),
                ("vcam_remove", None, iface_(VCAM_REMOVE_BTN), "secondary", True),
                ("done", None, iface_(DONE), "secondary", True),
            ], align="left", height=28)
            b.collapse_button("collapse", False)
            b.close_button("done")
            return b
        if self.active_tab == "CAMERA":
            has_bp = bool(self.backplate_field.text.strip())
            b.paragraph(iface_(CAM_FSTOP_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "cam_fstop", CAM_FSTOP_CHOICES, self.cam_fstop)
            b.gap(3)
            b.paragraph(iface_(CAM_SHUTTER_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "cam_shutter", CAM_SHUTTER_CHOICES, self.cam_shutter)
            b.gap(3)
            b.paragraph(iface_(CAM_ISO_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "cam_iso", CAM_ISO_CHOICES, self.cam_iso)
            b.gap(3)
            b.paragraph(iface_(CAM_KELVIN_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "cam_kelvin", CAM_KELVIN_CHOICES, self.cam_kelvin)
            b.gap(4)
            b.text_field("field", "backplate", self.backplate_field, placeholder=iface_(CAM_BACKPLATE_PH), label=iface_(CAM_BACKPLATE_LABEL))
            b.gap(4)
            b.buttons([
                ("cam_set_exposure", None, iface_(CAM_EV_BTN), "primary", True),
                ("cam_level_verticals", None, iface_(CAM_LEVEL_BTN), "secondary", True),
            ], align="left", height=28)
            b.gap(3)
            b.buttons([
                ("cam_match_apply", None, iface_(CAM_MATCH_BTN), "secondary", has_bp),
                ("cam_relight", None, iface_(CAM_RELIGHT_BTN), "secondary", has_bp),
            ], align="left", height=28)
            b.gap(4)
            b.paragraph(iface_(CAM_RIG_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "cam_rig_type", CAM_RIG_CHOICES, self.cam_rig_type)
            b.gap(4)
            b.buttons([
                ("cam_rig_add", None, iface_(CAM_RIG_ADD_BTN), "secondary", True),
                ("cam_rig_bake", None, iface_(CAM_RIG_BAKE_BTN), "secondary", True),
                ("cam_rig_remove", None, iface_(CAM_RIG_REM_BTN), "secondary", True),
                ("done", None, iface_(DONE), "secondary", True),
            ], align="left", height=28)
            cine_sec.build_cine_camera_section(self, b, kit, state)
            b.collapse_button("collapse", False)
            b.close_button("done")
            return b
        b.buttons([
            ("setup_groups", None, iface_(SETUP_BTN), "primary", True),
            ("push_scene", None, iface_(PUSH_BTN), "secondary", bool(state.channels)),
            ("reset_mixer", None, iface_(RESET_BTN), "secondary", bool(state.channels)),
        ], align="left", height=30)
        b.gap(6)
        b.rule()
        b.gap(6)

        if not state.channels:
            b.notice(INFO_KIND, iface_(NO_GROUPS_HINT))
        else:
            pages = max(1, (len(state.channels) + PAGE_SIZE - 1) // PAGE_SIZE)
            page = max(0, min(self.page, pages - 1))
            start = page * PAGE_SIZE
            for ch in state.channels[start:start + PAGE_SIZE]:
                self._build_channel_strip(b, ch)
            if pages > 1:
                b.buttons([
                    ("page_prev", None, iface_(PAGE_PREV_BTN), "secondary", page > 0),
                    ("page_next", None, iface_(PAGE_NEXT_BTN), "secondary", page + 1 < pages),
                ], align="left", height=26)
                b.caption(iface_(PAGE_STATUS, page=page + 1, pages=pages), 11.5)

        b.gap(4)
        b.rule()
        b.gap(5)
        b.disclosure("toggle_gobo", iface_(GOBO_SECTION), self.gobo_open, size=12.5)
        if self.gobo_open:
            b.gap(4)
            if state.active_light:
                b.paragraph(
                    iface_(ACTIVE_LIGHT_LABEL, name=state.active_light, pattern=gobo_pattern_label(state.active_gobo)),
                    12.0, kit.TEXT, leading=1.25,
                )
            else:
                b.notice(INFO_KIND, iface_(NO_LIGHT_HINT))
            b.gap(3)
            b.paragraph(iface_(GOBO_PATTERN_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "gobo_pattern", GOBO_CHOICES, self.gobo_pattern)
            b.gap(4)
            b.paragraph(iface_(GOBO_SCALE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "gobo_scale", GOBO_SCALE_CHOICES, self.gobo_scale)
            b.gap(4)
            b.paragraph(iface_(GOBO_SOFTNESS_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "gobo_softness", GOBO_SOFTNESS_CHOICES, self.gobo_softness)
            b.gap(4)
            b.paragraph(iface_(GOBO_ROTATION_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "gobo_rotation", GOBO_ROTATION_CHOICES, self.gobo_rotation)
            b.gap(4)
            b.paragraph(iface_(GOBO_CONTRAST_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "gobo_contrast", GOBO_CONTRAST_CHOICES, self.gobo_contrast)
            b.gap(5)
            has_gobo = bool(state.active_light) and bool(state.active_gobo) and state.active_gobo != "NONE"
            b.buttons([
                ("apply_gobo", None, iface_(APPLY_GOBO_BTN), "primary", bool(state.active_light)),
                ("clear_gobo", None, iface_(CLEAR_GOBO_BTN), "secondary", has_gobo),
            ], align="left", height=30)

        b.gap(8)
        b.buttons([("done", None, iface_(DONE), "secondary", True)])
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
        elif action == "toggle_gobo":
            self.gobo_open, self.open_choice = not self.gobo_open, None
        elif action == "page_prev":
            self.page = max(0, self.page - 1)
        elif action == "page_next":
            self.page += 1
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
        elif action == "gobo_pattern":
            self.gobo_pattern, self.open_choice = value, None
        elif action == "gobo_scale":
            self.gobo_scale, self.open_choice = value, None
        elif action == "gobo_softness":
            self.gobo_softness, self.open_choice = value, None
        elif action == "gobo_rotation":
            self.gobo_rotation, self.open_choice = value, None
        elif action == "tab_select":
            self.active_tab = value if value in ("MIXER", "CAMERA", "VCAM", "TRACK", "LOOK", "VFX") else "MIXER"
            self.open_choice = None
        elif action == "vfx_overscan":
            self.vfx_overscan, self.open_choice = value, None
        elif action == "vfx_k1":
            self.vfx_k1, self.open_choice = value, None
        elif action == "cam_fstop":
            self.cam_fstop, self.open_choice = value, None
        elif action == "cam_shutter":
            self.cam_shutter, self.open_choice = value, None
        elif action == "cam_iso":
            self.cam_iso, self.open_choice = value, None
        elif action == "cam_kelvin":
            self.cam_kelvin, self.open_choice = value, None
        elif action == "cam_rig_type":
            self.cam_rig_type, self.open_choice = value, None
        elif cine_sec.handle_cine_ui_action(self, action, value):
            pass
        elif action == "gobo_contrast":
            self.gobo_contrast, self.open_choice = value, None
        elif action in self.scene_actions:
            self.open_choice = None
            self.error = ""
            ok, kind, title, body = self.source.apply(
                action, value,
                {
                    "gobo_pattern": self.gobo_pattern,
                    "gobo_scale": float(self.gobo_scale),
                    "gobo_softness": float(self.gobo_softness),
                    "gobo_rotation": float(self.gobo_rotation),
                    "gobo_contrast": float(self.gobo_contrast),
                    "cam_fstop": float(self.cam_fstop),
                    "cam_shutter": float(self.cam_shutter),
                    "cam_iso": float(self.cam_iso),
                    "cam_kelvin": float(self.cam_kelvin),
                    "cam_rig_type": self.cam_rig_type,
                    **cine_sec.cine_options(self),
                    "vfx_overscan": float(self.vfx_overscan),
                    "vfx_k1": float(self.vfx_k1),
                    "backplate_path": self.backplate_field.text.strip(),
                },
                host,
            )
            if ok:
                cine_sec.post_cine_scene_action(self, action)
                self.status = (kind, title, body) if title else None
                self.error = ""
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
