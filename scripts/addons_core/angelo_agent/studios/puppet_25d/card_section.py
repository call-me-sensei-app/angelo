# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2.5D Layered Puppet & 2D-Look 3D Camera Cheat / Lens Flatten tab sections for ``AnimeCard`` (NO_NUMPY_OK, no bpy)."""

from ... import card_kit as kit
from ...ui_text import iface_, n_, plural_

TAB_SHADING = n_("Shading & Hair")
TAB_PUPPET = n_("2.5D Puppet")
TAB_CHEAT = n_("2D-Look 3D")
TAB_PAINTERLY = n_("Painterly")
TAB_CHOICES = (
    ("SHADING", TAB_SHADING),
    ("PUPPET_25D", TAB_PUPPET),
    ("VIEW_CHEAT", TAB_CHEAT),
    ("PAINTERLY", TAB_PAINTERLY),
)

CHEAT_SUBTAB_CHOICES = (
    ("FLATTEN", n_("Lens Flatten")),
    ("ANGLE_CHEAT", n_("Angle Cheats")),
    ("THROUGH_BANGS", n_("Through-Bangs")),
)

PUPPET_SECTION = n_("2.5D Layered Puppet")
PUPPET_READY_CHIP = n_("Ready to build")
PUPPET_ACTIVE_CHIP = n_("{name} · {layers}")
NO_CAMERA_CHIP = n_("Auto-creates camera")
PUPPET_PRESET_LABEL = n_("Starter Preset")
PUPPET_SHADING_LABEL = n_("Card Shading")
PUPPET_COUPLING_LABEL = n_("Camera Coupling")
PUPPET_SOURCE_LABEL = n_("Image or .PSD File (Optional)")
PUPPET_SOURCE_PH = n_("Empty for preset, or .png / .psd path")
BROWSE_BTN = n_("Browse…")
DECOMPOSE_BTN = n_("Decompose .PSD")
BUILD_PUPPET_BTN = n_("Build Puppet")
ATTACH_BODY_BTN = n_("Attach to Body")
BAKE_SWAY_BTN = n_("Bake Sway")
EXPORT_PSD_BTN = n_("Export .PSD")
REMOVE_BTN = n_("Remove")
CONFIRM_REMOVE_BTN = n_("Confirm?")

CHEAT_SECTION = n_("360° Camera-Driven 2D-Look")
CHEAT_HINT = n_("Smoothly preserves anime nose, cheek, and jaw silhouettes from every camera angle.")
CHEAT_ACTIVE_CHIP = n_("{name} · {pct}%")
CHEAT_TARGET_CHIP = n_("Target: {name}")
CHEAT_NO_MESH_CHIP = n_("Select a 3D head mesh")
CHEAT_STYLE_LABEL = n_("2D-Look Style")
CHEAT_STRENGTH_LABEL = n_("Intensity")
CHEAT_FLATTEN_LABEL = n_("Static Depth Pop")
APPLY_CHEAT_BTN = n_("Apply 2D-Look")
BAKE_ORBIT_BTN = n_("Bake 360°")
EXPORT_ENGINE_BTN = n_("Export Scripts")
RESET_CHEAT_BTN = n_("Reset")

FLATTEN_SECTION = n_("Wide-Angle Lens Flatten")
FLATTEN_HINT = n_("Compresses head & hair depth along the live camera axis so wide-angle lenses never distort faces.")
FLATTEN_ACTIVE_LENS_CHIP = n_("{name} · {cam_mm}mm → {tgt_mm}mm · {pct}%")
FLATTEN_ACTIVE_LENS_LINKED_CHIP = n_("{name} (+{linked}) · {cam_mm}mm → {tgt_mm}mm · {pct}%")
FLATTEN_ACTIVE_MANUAL_CHIP = n_("{name} · Manual · {pct}%")
FLATTEN_ACTIVE_MANUAL_LINKED_CHIP = n_("{name} (+{linked}) · Manual · {pct}%")
FLATTEN_TELE_CHIP = n_("{name} · {cam_mm}mm Telephoto · 0%")
FLATTEN_ORTHO_CHIP = n_("{name} · Ortho / Pano · 0%")
FLATTEN_NOCAM_ACTIVE_CHIP = n_("{name} · No Active Camera")
FLATTEN_PAUSED_CHIP = n_("{name} · Off (Before)")
FLATTEN_TARGET_READY_CHIP = n_("Target: {name} · Auto-FOV")
FLATTEN_NO_TARGET_CHIP = n_("Select a character mesh or armature")
FLATTEN_IDLE_NOCAM_CHIP = n_("No active camera (idle until added)")
FLATTEN_PRESET_LABEL = n_("Lens / Squash Mode")
FLATTEN_REGION_LABEL = n_("Region")
FLATTEN_AXIS_LABEL = n_("Flatten Axis")
FLATTEN_FEATHER_LABEL = n_("Neck Blend")
FLATTEN_NORMALS_LABEL = n_("Shading Normals")
FLATTEN_CUSTOM_PRESET_LBL = n_("Custom (Live Modifier)")
FLATTEN_CUSTOM_REGION_LBL = n_("Custom Mask")
APPLY_FLATTEN_BTN = n_("Apply Flatten")
FLATTEN_COMPARE_ON_BTN = n_("Before / After")
FLATTEN_COMPARE_OFF_BTN = n_("Resume Flatten")
FLATTEN_PAINT_MASK_BTN = n_("Paint Mask")
FLATTEN_DONE_PAINT_BTN = n_("Done Painting")
FLATTEN_EXPORT_BTN = n_("Export Shaders")

TB_SECTION = n_("Through-Bangs Transparency")
TB_HINT = n_("Projects occluded lashes, brows & eyes over front bangs along the camera ray (0 px shift).")
TB_ACTIVE_CHIP = n_("{name} · {parts} · {pct}%")
TB_PAIR_CHIP = n_("Hair: {hair} · Eyes: {eye}")
TB_PAIR_READY_CHIP = n_("Pair: {hair} + {eye}")
TB_PAUSED_CHIP = n_("{name} · Off (Before)")
TB_TARGET_READY_CHIP = n_("Target: {name} · Ready")
TB_NO_TARGET_CHIP = n_("Select Character (or Hair + Eyes)")
TB_PARTS_LABEL = n_("Reveal Parts")
TB_OPACITY_LABEL = n_("See-Through Opacity")
TB_FADE_LABEL = n_("Profile Angle Fade")
APPLY_TB_BTN = n_("Apply Through-Bangs")
TB_COMPARE_ON_BTN = n_("Before / After")
TB_COMPARE_OFF_BTN = n_("Resume Overlay")
TB_EXPORT_BTN = n_("Export Shaders")

CHIP_DONE, CHIP_IDLE, CHIP_WARN = "done", "idle", "needs_you"  # i18n: ui_kit_status chip kinds

PUPPET_PRESET_CHOICES = (
    ("ANIME_PORTRAIT", n_("Anime Portrait")),
    ("CHIBI_PUPPET", n_("Chibi Puppet")),
    ("HYBRID_HEAD_ONLY", n_("Hybrid Head Only")),
)
PUPPET_SHADING_CHOICES = (
    ("CEL_LIT", n_("Cel-Lit (3D Light + Flat Pop)")),
    ("UNLIT_2D", n_("Unlit 2D Illustration")),
    ("PRINCIPLED_3D", n_("Full 3D PBR Lit")),
)
PUPPET_COUPLING_CHOICES = (
    ("HEAD_TURN_DRIVER", n_("Camera Turn FFD")),
    ("YAW_BILLBOARD_FFD", n_("Yaw Billboard + FFD")),
    ("NONE", n_("Manual Rig Only")),
)
CHEAT_STYLE_CHOICES = (
    ("ANIME_2D", n_("Anime 2D (Balanced)")),
    ("SUBTLE_3Q", n_("Subtle 3/4 Refinement")),
    ("EXPRESSIVE_CEL", n_("Expressive Cel Pop")),
)
CHEAT_STRENGTH_CHOICES = (
    ("0.5", "50%"),
    ("0.75", "75%"),
    ("1.0", "100%"),
    ("1.4", "140%"),
)
CHEAT_FLATTEN_CHOICES = (
    ("0.0", "0%"),
    ("0.12", "12%"),
    ("0.25", "25%"),
    ("0.4", "40%"),
)
CAM_FLATTEN_PRESET_CHOICES = (
    ("AUTO_85", n_("Auto-FOV · 85mm Portrait")),
    ("AUTO_135", n_("Auto-FOV · 135mm Anime Flat")),
    ("AUTO_50", n_("Auto-FOV · 50mm Subtle")),
    ("MANUAL_65", n_("Manual · 65% Depth Squash")),
    ("MANUAL_80", n_("Manual · 80% Guilty Gear")),
    ("MANUAL_92", n_("Manual · 92% Wafer Flat")),
)
CAM_FLATTEN_REGION_CHOICES = (
    ("HEAD", n_("Head + Hair")),
    ("WHOLE", n_("Whole Body")),
)
CAM_FLATTEN_AXIS_CHOICES = (
    ("CAMERA_Z", n_("Camera Z (Lens)")),
    ("TO_CAMERA", n_("To Camera (Group)")),
)
CAM_FLATTEN_FEATHER_CHOICES = (
    ("0.2", n_("Tight")),
    ("0.38", n_("Smooth")),
    ("0.65", n_("Wide")),
)
CAM_FLATTEN_NORMALS_CHOICES = (
    ("KEEP", n_("Keep 3D Normals")),
    ("RECOMPUTE", n_("Recompute")),
)
TB_PARTS_CHOICES = (
    ("LASHES_BROWS", n_("Lashes + Brows")),
    ("LASHES_ONLY", n_("Lashes Only")),
    ("EYES_AND_BROWS", n_("Eyes + Brows")),
)
TB_OPACITY_CHOICES = (
    ("0.3", "30%"),
    ("0.48", "48%"),
    ("0.7", "70%"),
)
TB_FADE_CHOICES = (
    ("STD", n_("Standard")),
    ("WIDE", n_("Wide")),
    ("SUBTLE", n_("Subtle")),
)


def parse_tb_fade(fade_key: str) -> tuple[float, float]:
    tok = str(fade_key or "STD").upper()
    if tok == "WIDE":
        return 55.0, 85.0
    if tok == "SUBTLE":
        return 30.0, 65.0
    return 45.0, 78.0


def infer_tb_fade(start_deg: float, end_deg: float) -> str:
    s = 45.0 if start_deg is None else float(start_deg)
    e = 78.0 if end_deg is None else float(end_deg)
    return min(
        ("STD", "WIDE", "SUBTLE"),
        key=lambda k: abs(parse_tb_fade(k)[0] - s) + abs(parse_tb_fade(k)[1] - e),
    )


def infer_tb_opacity(opacity: float) -> str:
    val = 0.48 if opacity is None else float(opacity)
    return min(("0.3", "0.48", "0.7"), key=lambda k: abs(float(k) - val))


def parse_cam_flatten_preset(preset_key: str) -> dict:
    """Decode UI preset key into ``puppet_25d_ops`` camera-flatten parameters."""
    tok = str(preset_key or "AUTO_85").upper()
    if tok == "AUTO_135":
        return {"flatten_mode": "AUTO_FOV", "target_focal_mm": 135.0, "flatten_amount": 0.85}
    if tok == "AUTO_50":
        return {"flatten_mode": "AUTO_FOV", "target_focal_mm": 50.0, "flatten_amount": 0.65}
    if tok == "MANUAL_65":
        return {"flatten_mode": "MANUAL", "flatten_amount": 0.65, "target_focal_mm": 85.0}
    if tok == "MANUAL_80":
        return {"flatten_mode": "MANUAL", "flatten_amount": 0.80, "target_focal_mm": 85.0}
    if tok == "MANUAL_92":
        return {"flatten_mode": "MANUAL", "flatten_amount": 0.92, "target_focal_mm": 135.0}
    return {"flatten_mode": "AUTO_FOV", "target_focal_mm": 85.0, "flatten_amount": 0.80}


def infer_cam_flatten_preset(flatten_mode: str, target_focal_mm: float, flatten_amount: float) -> str:
    """Map live scene modifier settings back to the matching UI preset key, or ``CUSTOM`` to avoid clobbering."""
    mode = str(flatten_mode or "AUTO_FOV").upper()
    if mode == "AUTO_FOV":
        for key, mm in (("AUTO_50", 50.0), ("AUTO_85", 85.0), ("AUTO_135", 135.0)):
            if abs(float(target_focal_mm) - mm) <= 1.5:
                return key
        return "CUSTOM"
    for key, amt in (("MANUAL_65", 0.65), ("MANUAL_80", 0.80), ("MANUAL_92", 0.92)):
        if abs(float(flatten_amount) - amt) <= 0.02:
            return key
    return "CUSTOM"


def infer_cam_flatten_feather(neck_feather: float) -> str:
    val = 0.38 if neck_feather is None else float(neck_feather)
    return min(("0.2", "0.38", "0.65"), key=lambda k: abs(float(k) - val))


def _section(b, label):
    b.paragraph(iface_(label), 13.5, kit.TEXT, x=b.pad)
    b.gap(6)


def _label(b, label):
    b.paragraph(iface_(label), 12.5, kit.MUTED, x=b.pad + 2 * b.s)
    b.gap(4)


def _choice(card, b, key, choices, current):
    b.choice(
        key,
        [(k, iface_(lbl)) for k, lbl in choices],
        current,
        "choice_open",
        open=lambda k=key: not card.fold.folded and card.open_choice == k,
        close_action="choice_close",
    )


def build_puppet_25d_tab(card, b, state):
    """Build the 2.5D Layered Puppet & Hybrid Head tab inside ``AnimeCard``."""
    _section(b, PUPPET_SECTION)
    chips = []
    if state.puppet_name:
        layers_txt = plural_(state.puppet_layers, "{count} layer", "{count} layers")
        chips.append((CHIP_DONE, iface_(PUPPET_ACTIVE_CHIP, name=state.puppet_name, layers=layers_txt)))
    else:
        chips.append((CHIP_IDLE, iface_(PUPPET_READY_CHIP)))
    if not state.has_camera:
        chips.append((CHIP_WARN, iface_(NO_CAMERA_CHIP)))
    b.chips(chips)
    b.gap(8)

    _label(b, PUPPET_PRESET_LABEL)
    _choice(card, b, "puppet_preset", PUPPET_PRESET_CHOICES, card.puppet_preset)
    b.gap(6)
    _label(b, PUPPET_SHADING_LABEL)
    _choice(card, b, "puppet_shading", PUPPET_SHADING_CHOICES, card.puppet_shading)
    b.gap(6)
    _label(b, PUPPET_COUPLING_LABEL)
    _choice(card, b, "puppet_coupling", PUPPET_COUPLING_CHOICES, card.puppet_coupling)
    b.gap(6)

    b.text_field(
        "field",
        "puppet_source",
        card.puppet_source_field,
        placeholder=iface_(PUPPET_SOURCE_PH),
        label=iface_(PUPPET_SOURCE_LABEL),
    )
    b.gap(6)
    src_text = card.puppet_source_field.text.strip()
    can_decompose = bool(src_text) and not src_text.lower().endswith(".psd")
    b.buttons([
        ("puppet_browse", None, iface_(BROWSE_BTN), "secondary", True),
        ("puppet_decompose", None, iface_(DECOMPOSE_BTN), "secondary", can_decompose),
    ], align="left", height=26)
    b.gap(8)

    can_attach = state.has_meshes or state.has_armature
    has_puppet = bool(state.puppet_name)
    can_export = has_puppet or bool(src_text)
    rm_armed = card.confirm_remove == "puppet_remove"
    b.buttons([
        ("puppet_build", None, iface_(BUILD_PUPPET_BTN), "primary", True),
        ("puppet_attach_body", None, iface_(ATTACH_BODY_BTN), "secondary", can_attach),
    ], align="left", height=30)
    b.gap(6)
    b.buttons([
        ("puppet_bake_sway", None, iface_(BAKE_SWAY_BTN), "secondary", has_puppet),
        ("puppet_export_psd", None, iface_(EXPORT_PSD_BTN), "secondary", can_export),
        ("puppet_remove", None, iface_(CONFIRM_REMOVE_BTN if rm_armed else REMOVE_BTN),
         "destructive" if rm_armed else "secondary", has_puppet),
    ], align="left", height=28)


def _build_camera_flatten_subtab(card, b, state):
    _section(b, FLATTEN_SECTION)
    b.paragraph(iface_(FLATTEN_HINT), 11.5, kit.MUTED, x=b.pad, leading=1.3)
    b.gap(6)

    has_flatten = bool(getattr(state, "flatten_name", ""))
    target_nm = str(getattr(state, "flatten_target", "") or (state.names[0] if state.names else ""))
    can_apply = bool(target_nm) or has_flatten
    fl_en_now = bool(getattr(state, "flatten_enabled", True))
    fl_pct = int(round(float(getattr(state, "flatten_effective", 0.0)) * 100.0))
    fl_lnk = int(getattr(state, "flatten_linked", 0))
    cam_mm = int(round(float(getattr(state, "flatten_camera_focal", 0.0) or 0.0)))
    tgt_mm = int(round(float(getattr(state, "flatten_target_focal", 85.0) or 85.0)))
    is_ortho_or_pano = bool(getattr(state, "flatten_camera_ortho", False) or getattr(state, "flatten_camera_pano", False))
    fl_mode = str(getattr(state, "flatten_mode", "AUTO_FOV")).upper()

    fl_chips = []
    if has_flatten:
        if not fl_en_now:
            fl_chips.append((CHIP_WARN, iface_(FLATTEN_PAUSED_CHIP, name=state.flatten_name)))
        elif not state.has_camera and cam_mm <= 0:
            fl_chips.append((CHIP_WARN, iface_(FLATTEN_NOCAM_ACTIVE_CHIP, name=state.flatten_name)))
        elif is_ortho_or_pano and fl_mode == "AUTO_FOV":
            fl_chips.append((CHIP_IDLE, iface_(FLATTEN_ORTHO_CHIP, name=state.flatten_name)))
        elif fl_mode == "AUTO_FOV" and cam_mm > 0:
            if fl_pct <= 0:
                fl_chips.append((CHIP_IDLE, iface_(FLATTEN_TELE_CHIP, name=state.flatten_name, cam_mm=cam_mm)))
            elif fl_lnk > 0:
                fl_chips.append((CHIP_DONE, iface_(FLATTEN_ACTIVE_LENS_LINKED_CHIP, name=state.flatten_name, linked=fl_lnk, cam_mm=cam_mm, tgt_mm=tgt_mm, pct=fl_pct)))
            else:
                fl_chips.append((CHIP_DONE, iface_(FLATTEN_ACTIVE_LENS_CHIP, name=state.flatten_name, cam_mm=cam_mm, tgt_mm=tgt_mm, pct=fl_pct)))
        else:
            if fl_lnk > 0:
                fl_chips.append((CHIP_DONE, iface_(FLATTEN_ACTIVE_MANUAL_LINKED_CHIP, name=state.flatten_name, linked=fl_lnk, pct=fl_pct)))
            else:
                fl_chips.append((CHIP_DONE, iface_(FLATTEN_ACTIVE_MANUAL_CHIP, name=state.flatten_name, pct=fl_pct)))
    else:
        if target_nm:
            fl_chips.append((CHIP_IDLE, iface_(FLATTEN_TARGET_READY_CHIP, name=target_nm)))
        else:
            fl_chips.append((CHIP_WARN, iface_(FLATTEN_NO_TARGET_CHIP)))
        if not state.has_camera:
            fl_chips.append((CHIP_WARN, iface_(FLATTEN_IDLE_NOCAM_CHIP)))
    b.chips(fl_chips)
    b.gap(8)

    preset_choices = (
        (*CAM_FLATTEN_PRESET_CHOICES, ("CUSTOM", FLATTEN_CUSTOM_PRESET_LBL))
        if card.flatten_preset == "CUSTOM" else CAM_FLATTEN_PRESET_CHOICES
    )
    _label(b, FLATTEN_PRESET_LABEL)
    _choice(card, b, "flatten_preset", preset_choices, card.flatten_preset)
    b.gap(6)

    region_choices = (
        (*CAM_FLATTEN_REGION_CHOICES, ("CUSTOM_VGROUP", FLATTEN_CUSTOM_REGION_LBL))
        if card.flatten_region == "CUSTOM_VGROUP" else CAM_FLATTEN_REGION_CHOICES
    )
    _label(b, FLATTEN_REGION_LABEL)
    b.segmented("flatten_region", [(k, iface_(lbl)) for k, lbl in region_choices], card.flatten_region, width=b.inner)
    b.gap(6)

    _label(b, FLATTEN_AXIS_LABEL)
    b.segmented("flatten_axis", [(k, iface_(lbl)) for k, lbl in CAM_FLATTEN_AXIS_CHOICES], card.flatten_axis, width=b.inner)
    b.gap(6)

    if card.flatten_region == "HEAD":
        _label(b, FLATTEN_FEATHER_LABEL)
        b.segmented("flatten_feather", [(k, iface_(lbl)) for k, lbl in CAM_FLATTEN_FEATHER_CHOICES], card.flatten_feather, width=b.inner)
        b.gap(6)

    _label(b, FLATTEN_NORMALS_LABEL)
    b.segmented("flatten_normals", [(k, iface_(lbl)) for k, lbl in CAM_FLATTEN_NORMALS_CHOICES], card.flatten_normals, width=b.inner)
    b.gap(10)

    is_painting = bool(getattr(state, "flatten_is_painting", False))
    fl_rm_armed = card.confirm_remove == "flatten_remove"
    b.buttons([
        ("flatten_apply", None, iface_(APPLY_FLATTEN_BTN), "primary", can_apply),
        ("flatten_toggle", None, iface_(FLATTEN_COMPARE_ON_BTN if fl_en_now else FLATTEN_COMPARE_OFF_BTN),
         "secondary", has_flatten),
        ("flatten_paint_mask", None, iface_(FLATTEN_DONE_PAINT_BTN if is_painting else FLATTEN_PAINT_MASK_BTN),
         "secondary", has_flatten),
    ], align="left", height=30)
    b.gap(6)
    b.buttons([
        ("cheat_bake_orbit", None, iface_(BAKE_ORBIT_BTN), "secondary", can_apply),
        ("flatten_export_shaders", None, iface_(FLATTEN_EXPORT_BTN), "secondary", can_apply),
        ("flatten_remove", None, iface_(CONFIRM_REMOVE_BTN if fl_rm_armed else REMOVE_BTN),
         "destructive" if fl_rm_armed else "secondary", has_flatten),
    ], align="left", height=28)


def _build_angle_cheat_subtab(card, b, state):
    _section(b, CHEAT_SECTION)
    b.paragraph(iface_(CHEAT_HINT), 11.5, kit.MUTED, x=b.pad, leading=1.3)
    b.gap(6)

    chips = []
    if state.cheat_name:
        pct = int(round(float(state.cheat_strength) * 100.0))
        chips.append((CHIP_DONE, iface_(CHEAT_ACTIVE_CHIP, name=state.cheat_name, pct=pct)))
    elif state.has_meshes:
        chips.append((CHIP_IDLE, iface_(CHEAT_TARGET_CHIP, name=state.names[0])))
    else:
        chips.append((CHIP_WARN, iface_(CHEAT_NO_MESH_CHIP)))
    if not state.has_camera:
        chips.append((CHIP_WARN, iface_(NO_CAMERA_CHIP)))
    b.chips(chips)
    b.gap(8)

    _label(b, CHEAT_STYLE_LABEL)
    _choice(card, b, "cheat_style", CHEAT_STYLE_CHOICES, card.cheat_style)
    b.gap(6)
    _label(b, CHEAT_STRENGTH_LABEL)
    b.segmented("cheat_strength", CHEAT_STRENGTH_CHOICES, card.cheat_strength, width=b.inner)
    b.gap(6)
    _label(b, CHEAT_FLATTEN_LABEL)
    b.segmented("cheat_flatten", CHEAT_FLATTEN_CHOICES, card.cheat_flatten, width=b.inner)
    b.gap(10)

    has_cheat = bool(state.cheat_name)
    has_flatten = bool(getattr(state, "flatten_name", ""))
    can_target = state.has_meshes or has_cheat or has_flatten
    rm_armed = card.confirm_remove == "cheat_remove"
    b.buttons([
        ("cheat_apply", None, iface_(APPLY_CHEAT_BTN), "primary", state.has_meshes),
        ("cheat_bake_orbit", None, iface_(BAKE_ORBIT_BTN), "secondary", can_target),
    ], align="left", height=30)
    b.gap(6)
    b.buttons([
        ("cheat_export_scripts", None, iface_(EXPORT_ENGINE_BTN), "secondary", can_target),
        ("cheat_reset", None, iface_(RESET_CHEAT_BTN), "secondary", has_cheat),
        ("cheat_remove", None, iface_(CONFIRM_REMOVE_BTN if rm_armed else REMOVE_BTN),
         "destructive" if rm_armed else "secondary", has_cheat),
    ], align="left", height=28)


def _tb_parts_label(parts: str) -> str:
    return next((iface_(lbl) for k, lbl in TB_PARTS_CHOICES if k == parts), parts)


def _build_through_bangs_subtab(card, b, state):
    _section(b, TB_SECTION)
    b.paragraph(iface_(TB_HINT), 11.5, kit.MUTED, x=b.pad, leading=1.3)
    b.gap(6)

    tb_name = str(getattr(state, "tb_name", "") or "")
    has_tb = bool(tb_name)
    tb_hair = str(getattr(state, "tb_hair", "") or "")
    tb_eye = str(getattr(state, "tb_eye", "") or "")
    target_nm = str(getattr(state, "flatten_target", "") or tb_eye or (state.names[0] if state.names else ""))
    can_apply = bool(target_nm) or has_tb
    tb_en = bool(getattr(state, "tb_enabled", True))
    tb_pct = int(round(float(getattr(state, "tb_opacity", 0.48)) * 100.0))
    tb_parts = str(getattr(state, "tb_parts", "LASHES_BROWS") or "LASHES_BROWS")

    tb_chips = []
    if has_tb:
        if not tb_en:
            tb_chips.append((CHIP_WARN, iface_(TB_PAUSED_CHIP, name=tb_name)))
        elif not state.has_camera:
            tb_chips.append((CHIP_WARN, iface_(FLATTEN_NOCAM_ACTIVE_CHIP, name=tb_name)))
        else:
            tb_chips.append((CHIP_DONE, iface_(TB_ACTIVE_CHIP, name=tb_name, parts=_tb_parts_label(tb_parts), pct=tb_pct)))
        if tb_hair or tb_eye:
            tb_chips.append((CHIP_IDLE, iface_(TB_PAIR_CHIP, hair=tb_hair or "—", eye=tb_eye or tb_name)))
    else:
        if tb_hair and tb_eye:
            tb_chips.append((CHIP_IDLE, iface_(TB_PAIR_READY_CHIP, hair=tb_hair, eye=tb_eye)))
        elif target_nm:
            tb_chips.append((CHIP_IDLE, iface_(TB_TARGET_READY_CHIP, name=target_nm)))
        else:
            tb_chips.append((CHIP_WARN, iface_(TB_NO_TARGET_CHIP)))
        if not state.has_camera:
            tb_chips.append((CHIP_WARN, iface_(FLATTEN_IDLE_NOCAM_CHIP)))
    b.chips(tb_chips)
    b.gap(8)

    _label(b, TB_PARTS_LABEL)
    _choice(card, b, "tb_parts", TB_PARTS_CHOICES, card.tb_parts)
    b.gap(6)

    _label(b, TB_OPACITY_LABEL)
    b.segmented("tb_opacity", TB_OPACITY_CHOICES, card.tb_opacity, width=b.inner)
    b.gap(6)

    _label(b, TB_FADE_LABEL)
    b.segmented("tb_fade", [(k, iface_(lbl)) for k, lbl in TB_FADE_CHOICES], card.tb_fade, width=b.inner)
    b.gap(10)

    rm_armed = card.confirm_remove == "tb_remove"
    b.buttons([
        ("tb_apply", None, iface_(APPLY_TB_BTN), "primary", can_apply),
        ("tb_toggle", None, iface_(TB_COMPARE_ON_BTN if tb_en else TB_COMPARE_OFF_BTN), "secondary", has_tb),
    ], align="left", height=30)
    b.gap(6)
    b.buttons([
        ("tb_export_shaders", None, iface_(TB_EXPORT_BTN), "secondary", can_apply),
        ("tb_remove", None, iface_(CONFIRM_REMOVE_BTN if rm_armed else REMOVE_BTN),
         "destructive" if rm_armed else "secondary", has_tb),
    ], align="left", height=28)


def build_view_cheat_tab(card, b, state):
    """Build the 2D-Look 3D tab (segmented switch: Lens Flatten | Angle Cheats | Through-Bangs)."""
    subtab = getattr(card, "cheat_subtab", "FLATTEN")
    b.segmented("cheat_subtab", [(k, iface_(lbl)) for k, lbl in CHEAT_SUBTAB_CHOICES], subtab, width=b.inner)
    b.gap(10)
    if subtab == "ANGLE_CHEAT":
        _build_angle_cheat_subtab(card, b, state)
    elif subtab == "THROUGH_BANGS":
        _build_through_bangs_subtab(card, b, state)
    else:
        _build_camera_flatten_subtab(card, b, state)
