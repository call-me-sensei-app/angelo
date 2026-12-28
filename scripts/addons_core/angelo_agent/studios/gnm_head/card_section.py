# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Character Studio card section helper for GNM Realistic Head & Body (NO_NUMPY_OK)."""

from __future__ import annotations

from ... import card_kit as kit
from ...ui_text import iface_, n_

HEAD_SECTION = n_("Realistic Human Head & Body")
GNM_MODE_CHOICES = (("HEAD", n_("Head (17.8K)")), ("BODY", n_("Full Body (37K)")))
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
DOWNLOAD_GNM_BTN = n_("Download GNM v4.0 Pack (34 MB)")
RETRY_GNM_BTN = n_("Retry GNM Head Download")
DOWNLOAD_GNM_BODY_BTN = n_("Download GNM Body Pack (112 MB)")
RETRY_GNM_BODY_BTN = n_("Retry GNM Body Download")

CHIP_HEAD_READY = n_("GNM v4.0 Head Ready (17.8K)")
CHIP_HEAD_BUILTIN = n_("Built-in CC0 Head · GNM v4.0 Optional")
CHIP_BODY_READY = n_("GNM Body + Head Packs Ready")
CHIP_BODY_NEED_HEAD = n_("Head Pack Needed for OpenXR (34 MB)")
CHIP_BODY_NEEDED = n_("Body Pack Needed (112 MB)")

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

GNM_SLIDER_SPECS = {
    "gnm_age": ("gnm_age", -1.0, 1.0, 0.1),
    "gnm_gender": ("gnm_gender", -1.0, 1.0, 0.1),
    "gnm_jaw": ("gnm_jaw", -1.0, 1.0, 0.1),
    "gnm_nose": ("gnm_nose", -1.0, 1.0, 0.1),
    "gnm_body_height_m": ("gnm_body_height_m", 1.20, 2.20, 0.02),
    "gnm_body_build": ("gnm_body_build", -1.0, 1.0, 0.1),
}

GNM_SCENE_ACTIONS = frozenset({
    "gnm_generate_head", "gnm_update_head", "gnm_sync_openxr", "gnm_stitch_neck", "gnm_download_pack",
    "gnm_generate_body", "gnm_update_body", "gnm_download_body",
})

CHIP_DONE, CHIP_PREVIEW, CHIP_WARN, ERROR_KIND, INFO_KIND = "done", "preview", "needs_you", "error", "info"  # i18n: status kinds


def init_gnm_state(card) -> None:
    card.gnm_mode = "HEAD"
    card.gnm_preset = "NEUTRAL_ADULT"
    card.gnm_standard = "BOTH"
    card._gnm_standard_dirty = False
    card.gnm_age = 0.0
    card.gnm_gender = 0.0
    card.gnm_jaw = 0.0
    card.gnm_nose = 0.0
    card.gnm_body_height_m = 1.71
    card.gnm_body_build = 0.0
    card.gnm_preview_green = False
    card.gnm_accept_licence = False
    card._gnm_setup_active = False


def select_gnm_mode(card, mode: str) -> None:
    m = "BODY" if str(mode or "").upper() == "BODY" else "HEAD"
    card.gnm_mode = m
    if not getattr(card, "_gnm_standard_dirty", False):
        card.gnm_standard = "OPENXR_68" if m == "BODY" else "BOTH"
    card.open_choice = None


def handle_gnm_action(card, action: str, value) -> bool:
    if action == "gnm_mode" and value in ("HEAD", "BODY"):
        select_gnm_mode(card, str(value))
        return True
    if action == "toggle_gnm_licence":
        card.gnm_accept_licence = not card.gnm_accept_licence
        return True
    if action == "toggle_gnm_preview_green":
        card.gnm_preview_green = not card.gnm_preview_green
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
    return False


def gnm_version_key(card, snap) -> tuple:
    return (
        card.head_open, card.gnm_mode, card.gnm_preset, card.gnm_standard,
        card.gnm_age, card.gnm_gender, card.gnm_jaw, card.gnm_nose,
        card.gnm_body_height_m, card.gnm_body_build, card.gnm_preview_green, card.gnm_accept_licence,
        bool(getattr(snap, "gnm_head_installed", False)),
        bool(getattr(snap, "gnm_body_installed", False)),
        bool(getattr(snap, "gnm_setup_running", False)),
        bool(getattr(snap, "gnm_setup_failed", False)),
        str(getattr(snap, "gnm_setup_status", "")),
    )


def collect_gnm_params(card) -> dict:
    return {
        "gnm_mode": card.gnm_mode,
        "gnm_preset": card.gnm_preset,
        "gnm_standard": card.gnm_standard,
        "gnm_age": float(card.gnm_age),
        "gnm_gender": float(card.gnm_gender),
        "gnm_jaw": float(card.gnm_jaw),
        "gnm_nose": float(card.gnm_nose),
        "gnm_body_height_m": float(card.gnm_body_height_m),
        "gnm_body_build": float(card.gnm_body_build),
        "gnm_preview_green": bool(card.gnm_preview_green),
        "gnm_accept_licence": bool(card.gnm_accept_licence),
    }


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

    if card.gnm_mode == "BODY":
        if body_ok and head_ok:
            b.chips([(CHIP_DONE, iface_(CHIP_BODY_READY))])
        elif body_ok:
            b.chips([(CHIP_WARN, iface_(CHIP_BODY_NEED_HEAD))])
        else:
            b.chips([(CHIP_WARN, iface_(CHIP_BODY_NEEDED))])
    else:
        if head_ok:
            b.chips([(CHIP_DONE, iface_(CHIP_HEAD_READY))])
        else:
            b.chips([(CHIP_PREVIEW, iface_(CHIP_HEAD_BUILTIN))])
    b.gap(3)

    if setup_status:
        b.notice(ERROR_KIND if setup_failed else INFO_KIND, setup_status)
        b.gap(3)

    b.paragraph(iface_(HEAD_PRESET_LABEL), 11.5, kit.MUTED, leading=1.2)
    card._choice(b, "gnm_preset", GNM_PRESET_CHOICES, card.gnm_preset)
    b.gap(2)
    b.paragraph(iface_(HEAD_STD_LABEL), 11.5, kit.MUTED, leading=1.2)
    card._choice(b, "gnm_standard", GNM_STD_CHOICES, card.gnm_standard)
    b.gap(2)

    if card.gnm_mode == "BODY":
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
        if not (body_ok and head_ok) or setup_running or setup_failed:
            b.gap(3)
            b.toggle("toggle_gnm_licence", None, iface_(GNM_LICENCE_TOGGLE), card.gnm_accept_licence)
            b.gap(2)
            dl_lbl = RETRY_GNM_BODY_BTN if setup_failed else DOWNLOAD_GNM_BODY_BTN
            b.buttons([
                ("gnm_download_body", None, iface_(dl_lbl), "secondary", card.gnm_accept_licence and not setup_running),
            ], align="left", height=24)
    else:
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
        if not head_ok or setup_running or setup_failed:
            b.gap(3)
            b.toggle("toggle_gnm_licence", None, iface_(GNM_LICENCE_TOGGLE), card.gnm_accept_licence)
            b.gap(2)
            dl_lbl = RETRY_GNM_BTN if setup_failed else DOWNLOAD_GNM_BTN
            b.buttons([
                ("gnm_download_pack", None, iface_(dl_lbl), "secondary", card.gnm_accept_licence and not setup_running),
            ], align="left", height=24)
