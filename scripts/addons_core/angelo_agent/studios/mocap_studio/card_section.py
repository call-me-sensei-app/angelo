# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Animator Pack card sub-builder for Video-to-Character MoCap & Grants (NO_NUMPY_OK)."""

from __future__ import annotations

from ... import card_kit as kit
from ...ui_text import iface_, n_

MOCAP_VID_LICENCE_TOGGLE = n_("Accept Apache-2.0 Licence (Video Capture Pack)")
MOCAP_VID_DOWNLOAD_BTN = n_("Download Video Capture (109 MB + Runtime)")
MOCAP_VID_RETRY_BTN = n_("Retry Video Capture Download")
MOCAP_VID_HANDS_TOGGLE = n_("Include Hands (42 joints)")
MOCAP_VID_FACE_TOGGLE = n_("Include Face, Eyes & Tongue (GLR)")
MOCAP_VID_FACE_SMOOTH_LABEL = n_("Face Smoothing")
MOCAP_VID_FACE_SMOOTH_CHOICES = (
    ("ADAPTIVE", n_("Adaptive")),
    ("LIGHT", n_("Subtle")),
    ("STRONG", n_("Strong")),
    ("NONE", n_("Off")),
)
MOCAP_VID_PREVIEW_TOGGLE = n_("Green GNM Body Preview")
MOCAP_VID_SPRINGS_TOGGLE = n_("Bake Secondary Motion (VRM Springs)")
MOCAP_VID_CAPTURE_BTN = n_("Capture Video…")
MOCAP_VID_CANCEL_BTN = n_("Cancel Capture")
MOCAP_GRANT_APPROVE_BTN = n_("Approve Request")
MOCAP_GRANT_DISMISS_BTN = n_("Dismiss")

CHIP_VID_TARGET = n_("Target: {rig}")
CHIP_VID_PREVIEW_ONLY = n_("Preview Only (GNM Body)")
CHIP_VID_NEED_TARGET = n_("Select Target Rig")
CHIP_VID_FACE = n_("Face: {mesh}")
CHIP_VID_PACK_READY = n_("Video Pack Ready")
CHIP_VID_PACK_MISSING = n_("MP4 Needs Video Pack")
CHIP_VID_GNM_READY = n_("GNM Body Ready")
CHIP_VID_GNM_MISSING = n_("GNM Body Pack Optional")
VID_PACK_HINT = n_("MP4/MOV capture requires the Video Capture pack; keypoints JSON works immediately.")
VID_TARGET_HINT = n_("Select a target armature (or install the GNM Body pack for preview-only capture).")
GRANT_MORE_FMT = n_("{reason} (+{more} more)")

INFO_KIND, WARN_KIND, ERROR_KIND, SUCCESS_KIND = "info", "warn", "error", "success"  # i18n: status kinds
CHIP_DONE, CHIP_PREVIEW, CHIP_WARN = "done", "preview", "needs_you"  # i18n: chip kinds

_TOGGLE_ATTRS = {
    "toggle_mocap_vid_hands": "mocap_vid_hands",
    "toggle_mocap_vid_face": "mocap_vid_face",
    "toggle_mocap_vid_preview": "mocap_vid_preview",
    "toggle_mocap_vid_springs": "mocap_vid_springs",
    "toggle_mocap_vid_licence": "mocap_vid_accept_licence",
}


def init_video_state(card) -> None:
    card.mocap_vid_hands = True
    card.mocap_vid_face = True
    card.mocap_vid_face_smooth = "ADAPTIVE"
    card.mocap_vid_preview = True
    card.mocap_vid_springs = True
    card.mocap_vid_accept_licence = False
    card._video_active = False


def handle_video_action(card, action: str, value=None) -> bool:
    if action == "mocap_vid_face_smooth" and str(value or "").upper() in ("ADAPTIVE", "LIGHT", "STRONG", "NONE"):
        card.mocap_vid_face_smooth = str(value).upper()
        return True
    attr = _TOGGLE_ATTRS.get(action)
    if attr is None:
        return False
    setattr(card, attr, not getattr(card, attr))
    return True


def video_version_key(card, state) -> tuple:
    return (
        bool(getattr(state, "video_capture_ready", False)),
        bool(getattr(state, "video_setup_running", False)),
        bool(getattr(state, "video_setup_failed", False)),
        str(getattr(state, "video_setup_status", "")),
        str(getattr(state, "video_job_id", "")),
        str(getattr(state, "video_job_status", "")),
        str(getattr(state, "video_last_result", "")),
        str(getattr(state, "video_last_warning", "")),
        str(getattr(state, "video_last_error", "")),
        str(getattr(state, "video_face_mesh", "")),
        bool(getattr(state, "gnm_body_ready", False)),
        tuple(getattr(state, "pending_mocap_grants", ()) or ()),
        card.mocap_vid_hands, card.mocap_vid_face, getattr(card, "mocap_vid_face_smooth", "ADAPTIVE"),
        card.mocap_vid_preview, card.mocap_vid_springs, card.mocap_vid_accept_licence,
    )


def collect_video_params(card) -> dict:
    return {
        "mocap_vid_hands": bool(card.mocap_vid_hands),
        "mocap_vid_face": bool(card.mocap_vid_face),
        "mocap_vid_face_smooth": str(getattr(card, "mocap_vid_face_smooth", "ADAPTIVE")),
        "mocap_vid_preview": bool(card.mocap_vid_preview),
        "mocap_vid_springs": bool(card.mocap_vid_springs),
        "mocap_vid_accept_licence": bool(card.mocap_vid_accept_licence),
    }


def build_pending_grants(b, state) -> None:
    pending = tuple(getattr(state, "pending_mocap_grants", ()) or ())
    if not pending:
        return
    req_id, _gclass, req_reason = pending[0]
    msg = iface_(GRANT_MORE_FMT, reason=req_reason, more=len(pending) - 1) if len(pending) > 1 else req_reason
    b.notice(WARN_KIND, msg)
    b.gap(2)
    b.buttons([
        ("mocap_grant_approve", req_id, iface_(MOCAP_GRANT_APPROVE_BTN), "primary", True),
        ("mocap_grant_dismiss", req_id, iface_(MOCAP_GRANT_DISMISS_BTN), "secondary", True),
    ], align="left", height=24)
    b.gap(4)


def build_video_tab(card, b, state) -> None:
    has_rig = bool(getattr(state, "has_rig", False))
    gnm_ready = bool(getattr(state, "gnm_body_ready", False))
    vid_ready = bool(getattr(state, "video_capture_ready", False))
    su_running = bool(getattr(state, "video_setup_running", False))
    su_failed = bool(getattr(state, "video_setup_failed", False))
    su_status = str(getattr(state, "video_setup_status", "") or "")
    face_mesh = str(getattr(state, "video_face_mesh", "") or "")
    job_id = str(getattr(state, "video_job_id", "") or "")
    job_status = str(getattr(state, "video_job_status", "") or "")
    last_res = str(getattr(state, "video_last_result", "") or "")
    last_warn = str(getattr(state, "video_last_warning", "") or "")
    last_err = str(getattr(state, "video_last_error", "") or "")

    chips = []
    if has_rig:
        chips.append((CHIP_DONE, iface_(CHIP_VID_TARGET, rig=state.armature_name)))
    elif card.mocap_vid_preview and gnm_ready:
        chips.append((CHIP_PREVIEW, iface_(CHIP_VID_PREVIEW_ONLY)))
    else:
        chips.append((CHIP_WARN, iface_(CHIP_VID_NEED_TARGET)))
    if card.mocap_vid_face and face_mesh:
        chips.append((CHIP_DONE, iface_(CHIP_VID_FACE, mesh=face_mesh)))
    chips.append((CHIP_DONE, iface_(CHIP_VID_PACK_READY)) if vid_ready else (CHIP_WARN, iface_(CHIP_VID_PACK_MISSING)))
    if card.mocap_vid_preview:
        chips.append((CHIP_DONE, iface_(CHIP_VID_GNM_READY)) if gnm_ready else (CHIP_WARN, iface_(CHIP_VID_GNM_MISSING)))
    b.chips(chips)
    b.gap(3)

    if su_status:
        b.notice(ERROR_KIND if su_failed else INFO_KIND, su_status)
        b.gap(3)
    if not vid_ready or su_running or su_failed:
        b.toggle("toggle_mocap_vid_licence", None, iface_(MOCAP_VID_LICENCE_TOGGLE), card.mocap_vid_accept_licence)
        b.gap(2)
        dl_lbl = MOCAP_VID_RETRY_BTN if su_failed else MOCAP_VID_DOWNLOAD_BTN
        b.buttons([
            ("mocap_vid_download", None, iface_(dl_lbl), "primary",
             card.mocap_vid_accept_licence and not su_running),
        ], align="left", height=26)
        b.caption(iface_(VID_PACK_HINT), 10.5)
        b.gap(3)

    b.toggle("toggle_mocap_vid_hands", None, iface_(MOCAP_VID_HANDS_TOGGLE), card.mocap_vid_hands)
    b.gap(2)
    b.toggle("toggle_mocap_vid_face", None, iface_(MOCAP_VID_FACE_TOGGLE), card.mocap_vid_face)
    if card.mocap_vid_face:
        b.gap(2)
        b.paragraph(iface_(MOCAP_VID_FACE_SMOOTH_LABEL), 11.0, kit.MUTED, x=b.pad, leading=1.15)
        b.segmented(
            "mocap_vid_face_smooth",
            [(k, iface_(lbl)) for k, lbl in MOCAP_VID_FACE_SMOOTH_CHOICES],
            getattr(card, "mocap_vid_face_smooth", "ADAPTIVE"),
            width=b.inner,
        )
    b.gap(2)
    b.toggle("toggle_mocap_vid_preview", None, iface_(MOCAP_VID_PREVIEW_TOGGLE), card.mocap_vid_preview)
    b.gap(2)
    b.toggle("toggle_mocap_vid_springs", None, iface_(MOCAP_VID_SPRINGS_TOGGLE), card.mocap_vid_springs)
    b.gap(4)

    if job_id:
        if job_status:
            b.notice(INFO_KIND, job_status)
            b.gap(2)
        b.buttons([
            ("mocap_vid_cancel", job_id, iface_(MOCAP_VID_CANCEL_BTN), "destructive", True),
        ], align="left", height=26)
        return

    if last_err:
        b.notice(ERROR_KIND, last_err)
        b.gap(2)
    elif last_res:
        b.notice(WARN_KIND if last_warn else SUCCESS_KIND, last_res, last_warn)
        b.gap(2)

    can_capture = bool(has_rig or (card.mocap_vid_preview and gnm_ready))
    if not can_capture:
        b.paragraph(iface_(VID_TARGET_HINT), 10.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
    b.buttons([
        ("mocap_vid_capture", None, iface_(MOCAP_VID_CAPTURE_BTN), "primary", can_capture),
    ], align="left", height=26)
