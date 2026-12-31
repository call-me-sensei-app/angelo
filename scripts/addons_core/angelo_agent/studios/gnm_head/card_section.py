# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Character Studio card section helper for GNM Realistic Head & Body (NO_NUMPY_OK)."""

from __future__ import annotations

import os

from ... import card_kit as kit
from ...ui_text import iface_, n_, plural_
from .sliders_spec import SLIDER_BY_NAME, SLIDER_SPECS

HEAD_SECTION = n_("Realistic Human Head & Body")
GNM_MODE_CHOICES = (("HEAD", n_("Head (17.8K)")), ("BODY", n_("Full Body (37K)")))
GNM_HEAD_TABS = (
    ("IDENTITY", n_("Identity")),
    ("PORTRAIT", n_("Portrait")),
    ("SCULPT", n_("Sculpt")),
    ("HAIR", n_("Hair")),
)
HEAD_PRESET_LABEL = n_("Head Preset")
HEAD_STD_LABEL = n_("Blendshape Standard")
GNM_AGE_LABEL = n_("Age")
GNM_GENDER_LABEL = n_("Masculine / Feminine")
GNM_JAW_LABEL = n_("Jaw Width")
GNM_NOSE_LABEL = n_("Nose Bridge")
GNM_HEIGHT_LABEL = n_("Body Height")
GNM_BUILD_LABEL = n_("Body Build")
GNM_PREVIEW_GREEN_TOGGLE = n_("Green Mannequin Preview")
GNM_LICENCE_TOGGLE = n_("Accept Apache-2.0 Licence (Google GNM v4.0)")
GEN_HEAD_BTN = n_("Generate Head")
UPDATE_HEAD_BTN = n_("Update Identity")
GEN_BODY_BTN = n_("Generate Full Body")
UPDATE_BODY_BTN = n_("Update Body")
SYNC_OXR_BTN = n_("Sync OpenXR <-> ARKit")
STITCH_NECK_BTN = n_("Stitch Neck Seam")
STABILIZE_FACE_BTN = n_("Stabilize Face")
FACE_SMOOTH_LABEL = n_("Face Stabilization")
FACE_STRENGTH_LABEL = n_("Smoothing Strength")
FACE_TOGGLE_RAW_BTN = n_("Raw | Smooth")
FACE_REVERT_RAW_BTN = n_("Revert Raw")
GNM_FACE_PRESET_CHOICES = (
    ("LIGHT", n_("Subtle")),
    ("ADAPTIVE", n_("Adaptive")),
    ("STRONG", n_("Strong")),
)

# Portrait & 4-Map Skin PBR labels
PORTRAIT_PHOTOS_LABEL = n_("Portrait & Side Photos (1-5)")
PORTRAIT_NO_PHOTOS = n_("No photos picked (add front + optional profiles)")
PICK_PORTRAIT_BTN = n_("Pick Photos…")
CLEAR_PORTRAITS_BTN = n_("Clear")
NEUTRALIZE_EXPR_TOGGLE = n_("Neutralize Expression")
BAKE_PBR_TOGGLE = n_("Auto-Bake 4-Map Skin PBR")
PBR_RES_LABEL = n_("Skin PBR Resolution")
BUILD_PORTRAIT_BTN = n_("Build Portrait Head")
BAKE_SKIN_PBR_BTN = n_("Bake Skin PBR")

# 31-mm Anatomical Sliders labels
GNM_MM_GROUP_LABEL = n_("Anatomical Group (31 Sliders)")
GNM_MM_LABEL = n_("Control")
GNM_MM_SIDE_LABEL = n_("Symmetry")
GNM_MM_VAL_LABEL = n_("Offset")
PIN_NEIGHBORS_TOGGLE = n_("Pin Neighboring Features")
APPLY_MM_BTN = n_("Apply mm")
REVERT_HEAD_BTN = n_("Revert Prev")
RESET_BASE_BTN = n_("Reset Base")

# 3D Facial Hair labels
GNM_FACIAL_HAIR_LABEL = n_("3D Facial Hair (Anchored)")
GNM_FH_OUTPUT_LABEL = n_("Output Format")
GNM_FH_TONE_LABEL = n_("Hair Tone")
APPLY_FACIAL_HAIR_BTN = n_("Apply Facial Hair")
CLEAR_FACIAL_HAIR_BTN = n_("Clear")

DOWNLOAD_GNM_BTN = n_("Download GNM v4.0 Pack (34 MB)")
RETRY_GNM_BTN = n_("Retry GNM Head Download")
DOWNLOAD_GNM_BODY_BTN = n_("Download GNM Body Pack (112 MB)")
RETRY_GNM_BODY_BTN = n_("Retry GNM Body Download")

CHIP_HEAD_READY = n_("GNM v4.0 Head Ready (17.8K)")
CHIP_HEAD_BUILTIN = n_("Built-in CC0 Head · GNM v4.0 Optional")
CHIP_BODY_READY = n_("GNM Body + Head Packs Ready")
CHIP_BODY_NEED_HEAD = n_("Head Pack Needed for OpenXR (34 MB)")
CHIP_BODY_NEEDED = n_("Body Pack Needed (112 MB)")
CHIP_HEAD_VER = n_("{ver} · {count} mm edits")
CHIP_PBR_READY = n_("Skin PBR {res}px")

GNM_PRESET_CHOICES = (
    ("NEUTRAL_ADULT", n_("Neutral Adult")),
    ("YOUNG_FEMININE", n_("Young Feminine")),
    ("MATURE_MASCULINE", n_("Mature Masculine")),
    ("STYLIZED_REALISTIC", n_("Stylized Realistic")),
    ("ELDER_CHARACTER", n_("Elder Character")),
)
GNM_STD_CHOICES = (
    ("BOTH", n_("OpenXR 68 + ARKit 52")),
    ("OPENXR_68", n_("OpenXR 68 Only")),
    ("ARKIT_52", n_("ARKit 52 Only")),
)
GNM_PBR_RES_CHOICES = (
    ("512", "512"),  # i18n: numeric pixel resolution
    ("1024", "1K"),  # i18n: standard texture resolution token
    ("2048", "2K"),  # i18n: standard texture resolution token
)
GNM_MM_GROUP_CHOICES = (
    ("skull", n_("Skull & Brow (6)")),
    ("eyes", n_("Eyes (4)")),
    ("ears", n_("Ears (3)")),
    ("nose", n_("Nose (6)")),
    ("cheeks_mouth", n_("Cheeks & Mouth (6)")),
    ("jaw_neck", n_("Jaw, Chin & Neck (6)")),
)
GNM_MM_SIDE_CHOICES = (
    ("LEFT", n_("Left")),
    ("BOTH", n_("Both")),
    ("RIGHT", n_("Right")),
)

# Translated display names for every single one of the 31 anatomical sliders (zero raw snake_case leaks!)
GNM_SLIDER_LABELS = {
    "head_width": n_("Head Width"),
    "head_height": n_("Head Height"),
    "head_depth": n_("Head Depth"),
    "forehead_forward": n_("Forehead Forward"),
    "brow_forward": n_("Brow Ridge"),
    "temple_width": n_("Temple Width"),
    "eye_size": n_("Eye Size"),
    "eye_open": n_("Eye Openness"),
    "eye_distance": n_("Eye Distance"),
    "eye_height": n_("Eye Height"),
    "ear_size": n_("Ear Size"),
    "ear_flare": n_("Ear Flare"),
    "ear_height": n_("Ear Height"),
    "nose_width": n_("Nose Width"),
    "nose_tip_width": n_("Nose Tip Width"),
    "nose_length": n_("Nose Length"),
    "nose_forward": n_("Nose Forward"),
    "nose_tip_up": n_("Nose Tip Tilt"),
    "nose_bridge": n_("Nose Bridge"),
    "cheekbone_width": n_("Cheekbone Width"),
    "cheek_width": n_("Cheek Width"),
    "cheek_fullness": n_("Cheek Fullness"),
    "mouth_width": n_("Mouth Width"),
    "mouth_forward": n_("Mouth Forward"),
    "upper_lip": n_("Upper Lip"),
    "lower_lip": n_("Lower Lip"),
    "jaw_width": n_("Jaw Width"),
    "jaw_height": n_("Jaw Height"),
    "chin_width": n_("Chin Width"),
    "chin_length": n_("Chin Length"),
    "chin_forward": n_("Chin Forward"),
    "double_chin": n_("Submental / Double Chin"),
    "neck_width": n_("Neck Width"),
}

# Build per-group slider choices dynamically from authoritative SLIDER_SPECS (all 31 sliders reachable!)
GNM_MM_CHOICES_BY_GROUP: dict[str, tuple[tuple[str, str], ...]] = {}
for _grp_key, _grp_lbl in GNM_MM_GROUP_CHOICES:
    _items = []
    for _sp in SLIDER_SPECS:
        if _sp["group"] == _grp_key:
            _nm = _sp["name"]
            _items.append((_nm, GNM_SLIDER_LABELS.get(_nm, _sp["label"])))
    GNM_MM_CHOICES_BY_GROUP[_grp_key] = tuple(_items)

# Preserve flat backwards-compatible tuple covering all 31 sliders
GNM_MM_SLIDER_CHOICES = tuple(
    (_sp["name"], GNM_SLIDER_LABELS.get(_sp["name"], _sp["label"])) for _sp in SLIDER_SPECS
)

GNM_FACIAL_HAIR_CHOICES = (
    ("BROWS_LASHES", n_("Brows & Lashes")),
    ("STUBBLE", n_("Stubble")),
    ("MUSTACHE", n_("Mustache")),
    ("GOATEE", n_("Goatee")),
    ("SHORT_BEARD", n_("Short Beard")),
    ("FULL_BEARD", n_("Full Beard")),
    ("LONG_BEARD", n_("Long Beard")),
    ("NONE", n_("Remove Facial Hair")),
)
GNM_FH_OUTPUT_CHOICES = (
    ("CURVES", n_("Hair Curves")),
    ("MESH_STRANDS", n_("GLB Mesh")),
)
GNM_FH_TONE_CHOICES = (
    ("AUTO", n_("Auto (Natural)")),
    ("JET", n_("Jet Black")),
    ("DARK_BROWN", n_("Dark Brown")),
    ("BROWN", n_("Medium Brown")),
    ("AUBURN", n_("Auburn")),
    ("BLONDE", n_("Blonde")),
    ("GRAY", n_("Silver Gray")),
)
GNM_FH_TONE_RGB = {
    "AUTO": None,
    "JET": (0.04, 0.035, 0.03),
    "DARK_BROWN": (0.10, 0.065, 0.045),
    "BROWN": (0.22, 0.14, 0.085),
    "AUBURN": (0.36, 0.14, 0.07),
    "BLONDE": (0.64, 0.50, 0.28),
    "GRAY": (0.56, 0.56, 0.58),
}

GNM_SLIDER_SPECS = {
    "gnm_age": ("gnm_age", -1.0, 1.0, 0.1),
    "gnm_gender": ("gnm_gender", -1.0, 1.0, 0.1),
    "gnm_jaw": ("gnm_jaw", -1.0, 1.0, 0.1),
    "gnm_nose": ("gnm_nose", -1.0, 1.0, 0.1),
    "gnm_mm_val": ("gnm_mm_val", -12.0, 12.0, 0.5),
    "gnm_body_height_m": ("gnm_body_height_m", 1.20, 2.20, 0.02),
    "gnm_body_build": ("gnm_body_build", -1.0, 1.0, 0.1),
    "gnm_face_strength": ("gnm_face_strength", 0.25, 1.0, 0.05),
}

GNM_SCENE_ACTIONS = frozenset({
    "gnm_generate_head", "gnm_update_head", "gnm_sync_openxr", "gnm_stitch_neck",
    "gnm_stabilize_face", "gnm_toggle_face_raw", "gnm_revert_face",
    "gnm_pick_portrait", "gnm_photo_to_head", "gnm_bake_skin_pbr",
    "gnm_apply_mm", "gnm_revert_head", "gnm_reset_base",
    "gnm_groom_facial_hair", "gnm_clear_facial_hair",
    "gnm_download_pack", "gnm_generate_body", "gnm_update_body", "gnm_download_body",
})

CHIP_DONE, CHIP_PREVIEW, CHIP_WARN, ERROR_KIND, INFO_KIND = "done", "preview", "needs_you", "error", "info"  # i18n: status kinds


def active_mm_bounds(card) -> tuple[float, float, float]:
    """Return exact ``(min_mm, max_mm, step_mm)`` for the currently selected anatomical slider."""
    sp = SLIDER_BY_NAME.get(str(getattr(card, "gnm_mm_slider", "jaw_width") or "jaw_width"))
    if sp is None:
        return (-12.0, 12.0, 0.5)
    lo, hi = float(sp["min_mm"]), float(sp["max_mm"])
    step = 0.25 if (hi - lo) <= 8.0 else 0.5
    return (lo, hi, step)


def dynamic_gnm_slider_specs(card) -> dict[str, tuple[str, float, float, float]]:
    """Slider specs dict with ``gnm_mm_val`` dynamically bound to the active anatomical slider's true mm limits."""
    lo, hi, step = active_mm_bounds(card)
    out = dict(GNM_SLIDER_SPECS)
    out["gnm_mm_val"] = ("gnm_mm_val", lo, hi, step)
    return out


def active_mm_full_key(card) -> str:
    base = str(getattr(card, "gnm_mm_slider", "jaw_width") or "jaw_width")
    sp = SLIDER_BY_NAME.get(base)
    side = str(getattr(card, "gnm_mm_side", "BOTH") or "BOTH").upper()
    if sp and sp.get("unilateral") and side in ("LEFT", "RIGHT"):
        return f"{base}_{side.lower()}"
    return base


def _sync_mm_value_from_snap(card, snap=None) -> None:
    """Sync ``card.gnm_mm_val`` to the selected head's current value for the active control, clamped to true bounds."""
    lo, hi, _step = active_mm_bounds(card)
    cur_val = 0.0
    if snap is not None:
        pairs = getattr(snap, "gnm_sliders_mm", ()) or ()
        smap = dict(pairs) if pairs else {}
        fkey = active_mm_full_key(card)
        if fkey in smap:
            cur_val = float(smap[fkey])
    card.gnm_mm_val = round(max(lo, min(hi, cur_val)), 2)


def init_gnm_state(card) -> None:
    card.gnm_mode = "HEAD"
    card.gnm_head_tab = "IDENTITY"
    card.gnm_preset = "NEUTRAL_ADULT"
    card.gnm_standard = "BOTH"
    card._gnm_standard_dirty = False
    card.gnm_age = 0.0
    card.gnm_gender = 0.0
    card.gnm_jaw = 0.0
    card.gnm_nose = 0.0
    # Portrait & PBR state
    card.gnm_portrait_paths = []
    card.gnm_neutralize_expr = True
    card.gnm_bake_pbr = True
    card.gnm_pbr_res = "1024"
    # 31-mm Sculpt state
    card.gnm_mm_group = "jaw_neck"
    card.gnm_mm_slider = "jaw_width"
    card.gnm_mm_side = "BOTH"
    card.gnm_mm_val = 0.0
    card.gnm_pin_neighbors = False
    # 3D Facial Hair state
    card.gnm_facial_hair_preset = "BROWS_LASHES"
    card.gnm_facial_hair_output = "CURVES"
    card.gnm_facial_hair_tone = "AUTO"
    # Body & Pack state
    card.gnm_body_height_m = 1.71
    card.gnm_body_build = 0.0
    card.gnm_preview_green = False
    card.gnm_face_preset = "ADAPTIVE"
    card.gnm_face_strength = 1.0
    card.gnm_accept_licence = False
    card._gnm_setup_active = False


def select_gnm_mode(card, mode: str) -> None:
    m = "BODY" if str(mode or "").upper() == "BODY" else "HEAD"
    card.gnm_mode = m
    if not getattr(card, "_gnm_standard_dirty", False):
        card.gnm_standard = "OPENXR_68" if m == "BODY" else "BOTH"
    card.open_choice = None


def handle_gnm_action(card, action: str, value, snap=None) -> bool:
    if action == "gnm_mode" and value in ("HEAD", "BODY"):
        select_gnm_mode(card, str(value))
        return True
    if action == "gnm_head_tab" and value in ("IDENTITY", "PORTRAIT", "SCULPT", "HAIR"):
        card.gnm_head_tab = str(value)
        card.open_choice = None
        if card.gnm_head_tab == "SCULPT":
            _sync_mm_value_from_snap(card, snap)
        return True
    if action == "toggle_gnm_licence":
        card.gnm_accept_licence = not card.gnm_accept_licence
        return True
    if action == "toggle_gnm_preview_green":
        card.gnm_preview_green = not card.gnm_preview_green
        return True
    if action == "toggle_gnm_neutralize":
        card.gnm_neutralize_expr = not card.gnm_neutralize_expr
        return True
    if action == "toggle_gnm_bake_pbr":
        card.gnm_bake_pbr = not card.gnm_bake_pbr
        return True
    if action == "toggle_gnm_pin_neighbors":
        card.gnm_pin_neighbors = not card.gnm_pin_neighbors
        return True
    if action == "gnm_clear_portraits":
        card.gnm_portrait_paths = []
        return True
    if action == "gnm_pbr_res" and str(value) in ("512", "1024", "2048"):
        card.gnm_pbr_res = str(value)
        return True
    if action == "gnm_preset":
        card.gnm_preset = str(value)
        card.open_choice = None
        return True
    if action == "gnm_standard":
        card.gnm_standard = str(value)
        card._gnm_standard_dirty = True
        card.open_choice = None
        return True
    if action == "gnm_mm_group":
        grp = str(value)
        if grp in GNM_MM_CHOICES_BY_GROUP and GNM_MM_CHOICES_BY_GROUP[grp]:
            card.gnm_mm_group = grp
            card.gnm_mm_slider = GNM_MM_CHOICES_BY_GROUP[grp][0][0]
            sp = SLIDER_BY_NAME.get(card.gnm_mm_slider)
            if not (sp and sp.get("unilateral")):
                card.gnm_mm_side = "BOTH"
            _sync_mm_value_from_snap(card, snap)
        card.open_choice = None
        return True
    if action == "gnm_mm_slider":
        card.gnm_mm_slider = str(value)
        sp = SLIDER_BY_NAME.get(card.gnm_mm_slider)
        if sp is not None:
            card.gnm_mm_group = sp["group"]
            if not sp.get("unilateral"):
                card.gnm_mm_side = "BOTH"
        _sync_mm_value_from_snap(card, snap)
        card.open_choice = None
        return True
    if action == "gnm_mm_side" and str(value) in ("LEFT", "BOTH", "RIGHT"):
        card.gnm_mm_side = str(value)
        _sync_mm_value_from_snap(card, snap)
        return True
    if action == "gnm_facial_hair_preset":
        card.gnm_facial_hair_preset = str(value)
        card.open_choice = None
        return True
    if action == "gnm_facial_hair_output" and str(value) in ("CURVES", "MESH_STRANDS"):
        card.gnm_facial_hair_output = str(value)
        return True
    if action == "gnm_facial_hair_tone":
        card.gnm_facial_hair_tone = str(value)
        card.open_choice = None
        return True
    if action == "gnm_face_preset" and str(value) in ("LIGHT", "ADAPTIVE", "STRONG"):
        card.gnm_face_preset = str(value)
        return True
    return False


def gnm_version_key(card, snap) -> tuple:
    return (
        card.head_open, card.gnm_mode, card.gnm_head_tab, card.gnm_preset, card.gnm_standard,
        card.gnm_age, card.gnm_gender, card.gnm_jaw, card.gnm_nose,
        tuple(getattr(card, "gnm_portrait_paths", ()) or ()),
        card.gnm_neutralize_expr, card.gnm_bake_pbr, card.gnm_pbr_res,
        card.gnm_mm_group, card.gnm_mm_slider, card.gnm_mm_side, card.gnm_mm_val, card.gnm_pin_neighbors,
        card.gnm_facial_hair_preset, card.gnm_facial_hair_output, card.gnm_facial_hair_tone,
        card.gnm_body_height_m, card.gnm_body_build, card.gnm_preview_green,
        card.gnm_face_preset, card.gnm_face_strength, card.gnm_accept_licence,
        bool(getattr(snap, "gnm_head_installed", False)),
        bool(getattr(snap, "gnm_body_installed", False)),
        bool(getattr(snap, "gnm_setup_running", False)),
        bool(getattr(snap, "gnm_setup_failed", False)),
        str(getattr(snap, "gnm_setup_status", "")),
        str(getattr(snap, "gnm_active_version", "")),
        int(getattr(snap, "gnm_slider_count", 0)),
        int(getattr(snap, "gnm_pbr_res", 0)),
        str(getattr(snap, "gnm_facial_hair_summary", "")),
    )


def collect_gnm_params(card) -> dict:
    return {
        "gnm_mode": card.gnm_mode,
        "gnm_head_tab": card.gnm_head_tab,
        "gnm_preset": card.gnm_preset,
        "gnm_standard": card.gnm_standard,
        "gnm_age": float(card.gnm_age),
        "gnm_gender": float(card.gnm_gender),
        "gnm_jaw": float(card.gnm_jaw),
        "gnm_nose": float(card.gnm_nose),
        "gnm_portrait_paths": list(getattr(card, "gnm_portrait_paths", ()) or ()),
        "gnm_neutralize_expr": bool(card.gnm_neutralize_expr),
        "gnm_bake_pbr": bool(card.gnm_bake_pbr),
        "gnm_pbr_res": int(card.gnm_pbr_res),
        "gnm_mm_group": str(card.gnm_mm_group),
        "gnm_mm_slider": str(card.gnm_mm_slider),
        "gnm_mm_side": str(card.gnm_mm_side),
        "gnm_mm_val": float(card.gnm_mm_val),
        "gnm_pin_neighbors": bool(card.gnm_pin_neighbors),
        "gnm_facial_hair_preset": str(card.gnm_facial_hair_preset),
        "gnm_facial_hair_output": str(card.gnm_facial_hair_output),
        "gnm_facial_hair_tone": str(card.gnm_facial_hair_tone),
        "gnm_body_height_m": float(card.gnm_body_height_m),
        "gnm_body_build": float(card.gnm_body_build),
        "gnm_preview_green": bool(card.gnm_preview_green),
        "gnm_face_preset": str(getattr(card, "gnm_face_preset", "ADAPTIVE")),
        "gnm_face_strength": float(getattr(card, "gnm_face_strength", 1.0)),
        "gnm_accept_licence": bool(card.gnm_accept_licence),
    }


def _build_face_stabilize_block(card, b, *, has_obj: bool) -> None:
    b.gap(4)
    b.paragraph(iface_(FACE_SMOOTH_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.segmented(
        "gnm_face_preset",
        [(k, iface_(l)) for k, l in GNM_FACE_PRESET_CHOICES],
        getattr(card, "gnm_face_preset", "ADAPTIVE"),
        width=b.inner,
    )
    b.gap(2)
    b.slider(
        "slider",
        "gnm_face_strength",
        iface_(FACE_STRENGTH_LABEL),
        float(getattr(card, "gnm_face_strength", 1.0)),
        0.25,
        1.0,
        unit="",
    )
    b.gap(2)
    b.buttons([
        ("gnm_stabilize_face", None, iface_(STABILIZE_FACE_BTN), "secondary", has_obj),
        ("gnm_toggle_face_raw", None, iface_(FACE_TOGGLE_RAW_BTN), "secondary", has_obj),
        ("gnm_revert_face", None, iface_(FACE_REVERT_RAW_BTN), "secondary", has_obj),
    ], align="left", height=24)


def _build_pack_footer(card, b, *, is_body: bool, head_ok: bool, body_ok: bool, setup_running: bool, setup_failed: bool) -> None:
    if is_body:
        if not (body_ok and head_ok) or setup_running or setup_failed:
            b.gap(3)
            b.toggle("toggle_gnm_licence", None, iface_(GNM_LICENCE_TOGGLE), card.gnm_accept_licence)
            b.gap(2)
            dl_lbl = RETRY_GNM_BODY_BTN if setup_failed else DOWNLOAD_GNM_BODY_BTN
            b.buttons([
                ("gnm_download_body", None, iface_(dl_lbl), "secondary", card.gnm_accept_licence and not setup_running),
            ], align="left", height=24)
    elif not head_ok or setup_running or setup_failed:
        b.gap(3)
        b.toggle("toggle_gnm_licence", None, iface_(GNM_LICENCE_TOGGLE), card.gnm_accept_licence)
        b.gap(2)
        dl_lbl = RETRY_GNM_BTN if setup_failed else DOWNLOAD_GNM_BTN
        b.buttons([
            ("gnm_download_pack", None, iface_(dl_lbl), "secondary", card.gnm_accept_licence and not setup_running),
        ], align="left", height=24)


def build_head_section(card, b, snap, has_obj: bool) -> None:
    b.disclosure("toggle_head", iface_(HEAD_SECTION), card.head_open)
    if not card.head_open:
        return
    b.gap(3)
    b.segmented("gnm_mode", [(k, iface_(l)) for k, l in GNM_MODE_CHOICES], card.gnm_mode, width=b.inner)
    b.gap(3)

    head_ok = bool(getattr(snap, "gnm_head_installed", False))
    body_ok = bool(getattr(snap, "gnm_body_installed", False))
    setup_running = bool(getattr(snap, "gnm_setup_running", False))
    setup_failed = bool(getattr(snap, "gnm_setup_failed", False))
    setup_status = str(getattr(snap, "gnm_setup_status", "") or "")
    active_ver = str(getattr(snap, "gnm_active_version", "") or "")
    slider_cnt = int(getattr(snap, "gnm_slider_count", 0))
    pbr_res = int(getattr(snap, "gnm_pbr_res", 0))
    fh_sum = str(getattr(snap, "gnm_facial_hair_summary", "") or "")

    chips = []
    if card.gnm_mode == "BODY":
        if body_ok and head_ok:
            chips.append((CHIP_DONE, iface_(CHIP_BODY_READY)))
        elif body_ok:
            chips.append((CHIP_WARN, iface_(CHIP_BODY_NEED_HEAD)))
        else:
            chips.append((CHIP_WARN, iface_(CHIP_BODY_NEEDED)))
    else:
        chips.append((CHIP_DONE, iface_(CHIP_HEAD_READY)) if head_ok else (CHIP_PREVIEW, iface_(CHIP_HEAD_BUILTIN)))
        if active_ver:
            chips.append((CHIP_DONE, iface_(CHIP_HEAD_VER, ver=active_ver, count=slider_cnt)))
        if pbr_res > 0:
            chips.append((CHIP_DONE, iface_(CHIP_PBR_READY, res=pbr_res)))
        if fh_sum:
            chips.append((CHIP_DONE, fh_sum))
    b.chips(chips)
    b.gap(3)

    if setup_status:
        b.notice(ERROR_KIND if setup_failed else INFO_KIND, setup_status)
        b.gap(3)

    if card.gnm_mode == "BODY":
        b.paragraph(iface_(HEAD_PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
        card._choice(b, "gnm_preset", GNM_PRESET_CHOICES, card.gnm_preset)
        b.gap(2)
        b.paragraph(iface_(HEAD_STD_LABEL), 11.5, kit.MUTED, leading=1.2)
        card._choice(b, "gnm_standard", GNM_STD_CHOICES, card.gnm_standard)
        b.gap(2)
        b.slider("slider", "gnm_body_height_m", iface_(GNM_HEIGHT_LABEL), card.gnm_body_height_m, 1.20, 2.20, unit="m")
        b.gap(2)
        b.slider("slider", "gnm_body_build", iface_(GNM_BUILD_LABEL), card.gnm_body_build, -1.0, 1.0, unit="")
        b.gap(2)
        b.toggle("toggle_gnm_preview_green", None, iface_(GNM_PREVIEW_GREEN_TOGGLE), card.gnm_preview_green)
        b.gap(3)
        b.buttons([
            ("gnm_generate_body", None, iface_(GEN_BODY_BTN), "primary", True),
            ("gnm_update_body", None, iface_(UPDATE_BODY_BTN), "secondary", has_obj),
        ], align="left", height=28)
        _build_face_stabilize_block(card, b, has_obj=has_obj)
        _build_pack_footer(card, b, is_body=True, head_ok=head_ok, body_ok=body_ok, setup_running=setup_running, setup_failed=setup_failed)
        return

    # Inline 4-tab bar for Head workflows (zero floating cards, compact height, LTR/RTL-safe!)
    b.segmented("gnm_head_tab", [(k, iface_(l)) for k, l in GNM_HEAD_TABS], card.gnm_head_tab, width=b.inner)
    b.gap(3)

    if card.gnm_head_tab == "PORTRAIT":
        photos = list(getattr(card, "gnm_portrait_paths", ()) or ())
        b.paragraph(iface_(PORTRAIT_PHOTOS_LABEL), 11.5, kit.MUTED, leading=1.2)
        if photos:
            first_base = os.path.basename(photos[0])[:24]
            b.chips([(CHIP_DONE, plural_(len(photos), "{count} photo: {first}", "{count} photos: {first}", count=len(photos), first=first_base))])
        else:
            b.chips([(CHIP_PREVIEW, iface_(PORTRAIT_NO_PHOTOS))])
        b.gap(2)
        b.buttons([
            ("gnm_pick_portrait", None, iface_(PICK_PORTRAIT_BTN), "secondary", True),
            ("gnm_clear_portraits", None, iface_(CLEAR_PORTRAITS_BTN), "secondary", bool(photos)),
        ], align="left", height=24)
        b.gap(2)
        b.toggle("toggle_gnm_neutralize", None, iface_(NEUTRALIZE_EXPR_TOGGLE), card.gnm_neutralize_expr)
        b.gap(2)
        b.toggle("toggle_gnm_bake_pbr", None, iface_(BAKE_PBR_TOGGLE), card.gnm_bake_pbr)
        b.gap(2)
        b.paragraph(iface_(PBR_RES_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.segmented("gnm_pbr_res", [(k, l) for k, l in GNM_PBR_RES_CHOICES], card.gnm_pbr_res, width=b.inner)
        b.gap(3)
        b.buttons([
            ("gnm_photo_to_head", None, iface_(BUILD_PORTRAIT_BTN), "primary", bool(photos)),
            ("gnm_bake_skin_pbr", None, iface_(BAKE_SKIN_PBR_BTN), "secondary", bool(has_obj and photos)),
        ], align="left", height=28)
        _build_pack_footer(card, b, is_body=False, head_ok=head_ok, body_ok=body_ok, setup_running=setup_running, setup_failed=setup_failed)
        return

    if card.gnm_head_tab == "SCULPT":
        b.paragraph(iface_(GNM_MM_GROUP_LABEL), 11.5, kit.MUTED, leading=1.2)
        card._choice(b, "gnm_mm_group", GNM_MM_GROUP_CHOICES, card.gnm_mm_group)
        b.gap(2)
        grp_choices = GNM_MM_CHOICES_BY_GROUP.get(card.gnm_mm_group, GNM_MM_SLIDER_CHOICES)
        b.paragraph(iface_(GNM_MM_LABEL), 11.5, kit.MUTED, leading=1.2)
        card._choice(b, "gnm_mm_slider", grp_choices, card.gnm_mm_slider)
        b.gap(2)
        sp = SLIDER_BY_NAME.get(card.gnm_mm_slider)
        if sp and sp.get("unilateral"):
            b.paragraph(iface_(GNM_MM_SIDE_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.segmented("gnm_mm_side", [(k, iface_(l)) for k, l in GNM_MM_SIDE_CHOICES], card.gnm_mm_side, width=b.inner)
            b.gap(2)
        lo_mm, hi_mm, _step_mm = active_mm_bounds(card)
        b.slider("slider", "gnm_mm_val", iface_(GNM_MM_VAL_LABEL), max(lo_mm, min(hi_mm, card.gnm_mm_val)), lo_mm, hi_mm, unit="mm")
        b.gap(2)
        b.toggle("toggle_gnm_pin_neighbors", None, iface_(PIN_NEIGHBORS_TOGGLE), card.gnm_pin_neighbors)
        b.gap(3)
        b.buttons([
            ("gnm_apply_mm", None, iface_(APPLY_MM_BTN), "primary", has_obj),
            ("gnm_revert_head", None, iface_(REVERT_HEAD_BTN), "secondary", has_obj),
            ("gnm_reset_base", None, iface_(RESET_BASE_BTN), "secondary", has_obj),
        ], align="left", height=26)
        return

    if card.gnm_head_tab == "HAIR":
        b.paragraph(iface_(GNM_FACIAL_HAIR_LABEL), 11.5, kit.MUTED, leading=1.2)
        card._choice(b, "gnm_facial_hair_preset", GNM_FACIAL_HAIR_CHOICES, card.gnm_facial_hair_preset)
        b.gap(2)
        b.paragraph(iface_(GNM_FH_OUTPUT_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.segmented("gnm_facial_hair_output", [(k, iface_(l)) for k, l in GNM_FH_OUTPUT_CHOICES], card.gnm_facial_hair_output, width=b.inner)
        b.gap(2)
        b.paragraph(iface_(GNM_FH_TONE_LABEL), 11.5, kit.MUTED, leading=1.2)
        card._choice(b, "gnm_facial_hair_tone", GNM_FH_TONE_CHOICES, card.gnm_facial_hair_tone)
        b.gap(3)
        b.buttons([
            ("gnm_groom_facial_hair", None, iface_(APPLY_FACIAL_HAIR_BTN), "primary", has_obj),
            ("gnm_clear_facial_hair", None, iface_(CLEAR_FACIAL_HAIR_BTN), "secondary", has_obj),
        ], align="left", height=28)
        return

    # Default IDENTITY tab
    b.paragraph(iface_(HEAD_PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
    card._choice(b, "gnm_preset", GNM_PRESET_CHOICES, card.gnm_preset)
    b.gap(2)
    b.paragraph(iface_(HEAD_STD_LABEL), 11.5, kit.MUTED, leading=1.2)
    card._choice(b, "gnm_standard", GNM_STD_CHOICES, card.gnm_standard)
    b.gap(2)
    for key, lbl in (
        ("gnm_age", GNM_AGE_LABEL),
        ("gnm_gender", GNM_GENDER_LABEL),
        ("gnm_jaw", GNM_JAW_LABEL),
        ("gnm_nose", GNM_NOSE_LABEL),
    ):
        b.slider("slider", key, iface_(lbl), getattr(card, key), -1.0, 1.0, unit="")
        b.gap(2)
    b.buttons([
        ("gnm_generate_head", None, iface_(GEN_HEAD_BTN), "primary", True),
        ("gnm_update_head", None, iface_(UPDATE_HEAD_BTN), "secondary", has_obj),
    ], align="left", height=28)
    b.gap(3)
    b.buttons([
        ("gnm_sync_openxr", None, iface_(SYNC_OXR_BTN), "secondary", has_obj),
        ("gnm_stitch_neck", None, iface_(STITCH_NECK_BTN), "secondary", has_obj),
    ], align="left", height=26)
    _build_face_stabilize_block(card, b, has_obj=has_obj)
    _build_pack_footer(card, b, is_body=False, head_ok=head_ok, body_ok=body_ok, setup_running=setup_running, setup_failed=setup_failed)
