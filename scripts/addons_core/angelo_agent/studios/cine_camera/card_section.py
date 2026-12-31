# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hosted Weighted Cinematic Camera disclosure section inside ``light_mixer_card.py`` Camera tab (NO_NUMPY_OK)."""

from __future__ import annotations

from ...ui_text import iface_, n_

CINE_SECTION = n_("Weighted Cinematic Camera (18 Rigs & 96 Hz Critic)")
CINE_HINT = n_("120 Hz physical camera supports, shot framing (ECU..WS/OTS), kerb lift, 7 lens kits, 96 Hz BVH & cut continuity audit.")
CINE_MODE_LABEL = n_("Shot Authoring Mode")
CINE_SUPPORT_LABEL = n_("Physical Support Rig")
CINE_PRESET_LABEL = n_("Starter Shot Recipe (10)")
CINE_FRAMING_LABEL = n_("Shot Size Framing")
CINE_AZIMUTH_LABEL = n_("Framing Azimuth")
CINE_FOLLOW_LABEL = n_("Tracking Mode")
CINE_KERB_LABEL = n_("Kerb Elevation Lift")
CINE_OPERATOR_LABEL = n_("Operator Feel & Duration")
CINE_LENS_LABEL = n_("Cinema Lens Kit")

CINE_COMPILE_BTN = n_("Compile Weighted Shot")
CINE_PREVIEW_BTN = n_("Preview (Dry Run)")
CINE_AUDIT_BTN = n_("Audit 96 Hz")
CINE_STORYBOARD_BTN = n_("Audit Storyboard Cuts")
CINE_AUTOFIX_BTN = n_("Auto-Fix Timing")
CINE_LENS_BTN = n_("Apply Lens Kit")
CINE_FOOTSTEPS_OPT_BTN = n_("Emit Footsteps")
CINE_FOOTSTEPS_BTN = n_("Footstep Markers")
CINE_PROXY_SHOW_BTN = n_("Show Rig Proxy")
CINE_PROXY_HIDE_BTN = n_("Hide Rig Proxy")
CINE_BAKE_BTN = n_("Bake Shot")
CINE_REMOVE_BTN = n_("Remove Shot")
CINE_JUMP_PREV_BTN = n_("Prev Fault")
CINE_JUMP_WORST_BTN = n_("Worst Frame")
CINE_JUMP_NEXT_BTN = n_("Next Fault")

CINE_MODE_CHOICES = (
    ("PRESET", n_("Preset")),
    ("FRAMING", n_("Shot Framing")),
    ("FOLLOW", n_("Follow / Trail")),
)

CINE_FRAMING_CHOICES = (
    ("ECU", "ECU"),  # i18n: standard cinema shot-size code
    ("CU", "CU"),    # i18n: standard cinema shot-size code
    ("MCU", "MCU"),  # i18n: standard cinema shot-size code
    ("MS", "MS"),    # i18n: standard cinema shot-size code
    ("MWS", "MWS"),  # i18n: standard cinema shot-size code
    ("FS", "FS"),    # i18n: standard cinema shot-size code
    ("WS", "WS"),    # i18n: standard cinema shot-size code
    ("OTS", "OTS"),  # i18n: standard cinema shot-size code
)

CINE_FOLLOW_FRAMING_CHOICES = (
    ("NONE", n_("Offset Only (No Framing)")),
    ("CU", n_("Close-Up (CU)")),
    ("MCU", n_("Medium Close-Up (MCU)")),
    ("MS", n_("Medium Shot (MS)")),
    ("FS", n_("Full Body (FS)")),
    ("WS", n_("Wide (WS)")),
    ("OTS", n_("Over-Shoulder (OTS)")),
)

CINE_AZIMUTH_CHOICES = (
    ("0.0", n_("0° Front")),
    ("20.0", n_("20° Three-Quarter Right")),
    ("-20.0", n_("-20° Three-Quarter Left")),
    ("32.0", n_("32° Over-Shoulder")),
    ("90.0", n_("90° Side Profile")),
)

CINE_FOLLOW_MODE_CHOICES = (
    ("FOLLOW", n_("Follow (Locked Offset)")),
    ("TRAIL", n_("Trail (Lagged Inertia)")),
)

CINE_KERB_CHOICES = (
    ("AUTO", n_("Auto")),
    ("ON", n_("On")),
    ("OFF", n_("Off")),
)

CINE_MANNER_CHOICES = (
    ("STEADY", n_("Steady Operator")),
    ("LOOSE", n_("Loose Handheld")),
)

CINE_SHAKE_CHOICES = (
    ("0.0", n_("Shake 0.0x (Clean)")),
    ("0.5", n_("Shake 0.5x (Subtle)")),
    ("1.0", n_("Shake 1.0x (Natural)")),
    ("1.5", n_("Shake 1.5x (Energetic)")),
)

CINE_DURATION_CHOICES = (
    ("2.0", n_("2.0 s")),
    ("4.0", n_("4.0 s")),
    ("6.0", n_("6.0 s")),
    ("8.0", n_("8.0 s")),
)

CINE_SUPPORT_CHOICES = (
    ("AUTO", n_("From Preset (Auto)")),
    ("SHOULDER", n_("Shoulder Rig")),
    ("STABILIZER", n_("Steadicam / Stabilizer")),
    ("LOW_STABILIZER", n_("Low-Mode Stabilizer")),
    ("TRINITY", n_("Trinity Hybrid Arm")),
    ("GIMBAL", n_("3-Axis Gimbal")),
    ("DOLLY", n_("Studio Dolly")),
    ("CRANE", n_("Technocrane")),
    ("JIB", n_("Jib Arm")),
    ("SLIDER", n_("Slider")),
    ("PEDESTAL", n_("Pedestal")),
    ("VEHICLE", n_("Tracking Vehicle")),
    ("ARM_CAR", n_("Gyro Arm Car")),
    ("DRONE", n_("Cinema Drone")),
    ("FPV", n_("FPV Banking Drone")),
    ("HIP", n_("Hip / Low-Mode")),
    ("HEAD", n_("Fluid Head")),
    ("LOCK", n_("Locked Tripod")),
    ("VIRTUAL", n_("Virtual Reference")),
)

CINE_PRESET_CHOICES = (
    ("STREET_HANDOFF", n_("Multi-Rig Street Handoff")),
    ("SHOULDER_FOLLOW", n_("Shoulder Follow")),
    ("WHIP_REVEAL", n_("Dolly + Whip Pan")),
    ("CRANE_RISER", n_("Crane Riser Reveal")),
    ("FPV_CHASE", n_("FPV Banking Chase")),
    ("STEADICAM_ORBIT", n_("Steadicam Orbit")),
    ("DOLLY_PUSH", n_("Dolly Push + Rack Pull")),
    ("LOW_CHASE_STABILIZER", n_("Low-Mode Chase Stabilizer")),
    ("TRINITY_STAIR_TRANSITION", n_("Trinity Stair & Kerb Transition")),
    ("ARM_CAR_PURSUIT", n_("Gyro Arm Car Pursuit")),
)

CINE_LENS_CHOICES = (
    ("CLASSIC_S35", n_("Classic S35 (T2.0)")),
    ("FAST_PRIME_S35", n_("High-Speed S35 (T1.3)")),
    ("VINTAGE_FF", n_("Vintage Full Frame (T1.3)")),
    ("LARGE_FORMAT", n_("Large Format (T1.8)")),
    ("ANAMORPHIC_2X", n_("2x Anamorphic Scope (T2.3)")),
    ("SUPER_16", n_("Super 16 (T1.3)")),
    ("CINE_ZOOM", n_("S35 Cine Zoom 24–290")),
)

CINE_CARD_ACTIONS = frozenset({
    "cine_compile_shot",
    "cine_preview_shot",
    "cine_audit_camera",
    "cine_audit_storyboard",
    "cine_auto_fix",
    "cine_apply_lens_kit",
    "cine_export_footsteps",
    "cine_toggle_proxy",
    "cine_bake_shot",
    "cine_remove_shot",
    "cine_jump_prev",
    "cine_jump_worst",
    "cine_jump_next",
})


def init_cine_state(card):
    card.cine_open = False
    card.cine_mode = "PRESET"
    card.cine_support = "AUTO"
    card.cine_preset = "SHOULDER_FOLLOW"
    card.cine_framing = "MCU"
    card.cine_follow_framing = "NONE"
    card.cine_azimuth = "20.0"
    card.cine_follow_mode = "FOLLOW"
    card.cine_kerb = "AUTO"
    card.cine_manner = "STEADY"
    card.cine_shake = "1.0"
    card.cine_duration = "4.0"
    card.cine_emit_footsteps = False
    card.cine_lens_kit = "CLASSIC_S35"
    card.cine_storyboard_diag = None  # (kind, summary, worst_frame, frames)


def cine_version_tuple(card):
    return (
        card.cine_open, card.cine_mode, card.cine_support, card.cine_preset,
        card.cine_framing, card.cine_follow_framing, card.cine_azimuth, card.cine_follow_mode,
        card.cine_kerb, card.cine_manner, card.cine_shake, card.cine_duration,
        card.cine_emit_footsteps, card.cine_lens_kit, card.cine_storyboard_diag,
    )


def cine_options(card):
    return {
        "cine_mode": card.cine_mode,
        "cine_support": card.cine_support,
        "cine_preset": card.cine_preset,
        "cine_framing": card.cine_framing,
        "cine_follow_framing": card.cine_follow_framing,
        "cine_azimuth": float(card.cine_azimuth),
        "cine_follow_mode": card.cine_follow_mode,
        "cine_kerb": card.cine_kerb,
        "cine_manner": card.cine_manner,
        "cine_shake": float(card.cine_shake),
        "cine_duration": float(card.cine_duration),
        "cine_emit_footsteps": bool(card.cine_emit_footsteps),
        "cine_lens_kit": card.cine_lens_kit,
    }


def handle_cine_ui_action(card, action, value):
    if action == "toggle_cine_camera":
        card.cine_open, card.open_choice = not card.cine_open, None
        return True
    if action in (
        "cine_mode", "cine_support", "cine_preset", "cine_framing", "cine_follow_framing",
        "cine_azimuth", "cine_follow_mode", "cine_kerb", "cine_manner", "cine_shake",
        "cine_duration", "cine_lens_kit",
    ):
        setattr(card, action, value)
        card.open_choice = None
        return True
    if action == "cine_toggle_footsteps":
        card.cine_emit_footsteps = not card.cine_emit_footsteps
        return True
    return False


def post_cine_scene_action(card, action):
    if action == "cine_remove_shot":
        card.cine_storyboard_diag = None


def build_cine_camera_section(card, b, kit, state=None):
    """Draw the Weighted Cinematic Camera disclosure inside ``LightMixerCard`` Camera tab."""
    b.gap(4)
    b.rule()
    b.gap(4)
    b.disclosure("toggle_cine_camera", iface_(CINE_SECTION), card.cine_open, size=12.5)
    if not card.cine_open:
        return
    b.gap(4)
    b.paragraph(iface_(CINE_HINT), 11.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(3)
    b.paragraph(iface_(CINE_MODE_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    b.segmented(
        "cine_mode",
        [(k, iface_(lbl)) for k, lbl in CINE_MODE_CHOICES],
        card.cine_mode,
        width=b.inner,
    )
    b.gap(3)

    if card.cine_mode == "PRESET":
        b.paragraph(iface_(CINE_PRESET_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "cine_preset", CINE_PRESET_CHOICES, card.cine_preset)
        b.gap(3)
        b.paragraph(iface_(CINE_SUPPORT_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "cine_support", CINE_SUPPORT_CHOICES, card.cine_support)
    elif card.cine_mode == "FRAMING":
        b.paragraph(iface_(CINE_FRAMING_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        b.segmented("cine_framing", list(CINE_FRAMING_CHOICES), card.cine_framing, width=b.inner)
        b.gap(3)
        b.paragraph(iface_(CINE_AZIMUTH_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "cine_azimuth", CINE_AZIMUTH_CHOICES, card.cine_azimuth)
        b.gap(3)
        b.paragraph(iface_(CINE_SUPPORT_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "cine_support", CINE_SUPPORT_CHOICES, card.cine_support)
    else:  # FOLLOW / TRAIL
        b.paragraph(iface_(CINE_FOLLOW_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        b.segmented(
            "cine_follow_mode",
            [(k, iface_(lbl)) for k, lbl in CINE_FOLLOW_MODE_CHOICES],
            card.cine_follow_mode,
            width=b.inner,
        )
        b.gap(3)
        b.paragraph(iface_(CINE_FRAMING_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "cine_follow_framing", CINE_FOLLOW_FRAMING_CHOICES, card.cine_follow_framing)
        b.gap(3)
        b.paragraph(iface_(CINE_SUPPORT_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "cine_support", CINE_SUPPORT_CHOICES, card.cine_support)

    b.gap(3)
    b.paragraph(iface_(CINE_KERB_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    b.segmented(
        "cine_kerb",
        [(k, iface_(lbl)) for k, lbl in CINE_KERB_CHOICES],
        card.cine_kerb,
        width=b.inner,
    )
    b.gap(3)
    b.paragraph(iface_(CINE_OPERATOR_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    b.segmented(
        "cine_manner",
        [(k, iface_(lbl)) for k, lbl in CINE_MANNER_CHOICES],
        card.cine_manner,
        width=b.inner,
    )
    b.gap(2)
    card._choice(b, "cine_shake", CINE_SHAKE_CHOICES, card.cine_shake)
    b.gap(2)
    card._choice(b, "cine_duration", CINE_DURATION_CHOICES, card.cine_duration)
    b.gap(3)
    b.paragraph(iface_(CINE_LENS_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    card._choice(b, "cine_lens_kit", CINE_LENS_CHOICES, card.cine_lens_kit)
    b.gap(3)
    b.buttons([
        ("cine_toggle_footsteps", None, iface_(CINE_FOOTSTEPS_OPT_BTN), "selected" if card.cine_emit_footsteps else "secondary", True),
    ], align="left", height=23)
    b.gap(4)

    proxy_exists = bool(getattr(state, "cine_proxy_exists", False)) if state is not None else False
    b.buttons([
        ("cine_compile_shot", None, iface_(CINE_COMPILE_BTN), "primary", True),
        ("cine_preview_shot", None, iface_(CINE_PREVIEW_BTN), "secondary", True),
    ], align="left", height=28)
    b.gap(3)
    b.buttons([
        ("cine_audit_camera", None, iface_(CINE_AUDIT_BTN), "secondary", True),
        ("cine_audit_storyboard", None, iface_(CINE_STORYBOARD_BTN), "secondary", True),
    ], align="left", height=28)
    b.gap(3)
    b.buttons([
        ("cine_auto_fix", None, iface_(CINE_AUTOFIX_BTN), "secondary", True),
        ("cine_apply_lens_kit", None, iface_(CINE_LENS_BTN), "secondary", True),
    ], align="left", height=28)
    b.gap(3)
    b.buttons([
        ("cine_export_footsteps", None, iface_(CINE_FOOTSTEPS_BTN), "secondary", True),
        ("cine_toggle_proxy", None, iface_(CINE_PROXY_HIDE_BTN if proxy_exists else CINE_PROXY_SHOW_BTN), "selected" if proxy_exists else "secondary", True),
    ], align="left", height=28)
    b.gap(3)
    b.buttons([
        ("cine_bake_shot", None, iface_(CINE_BAKE_BTN), "secondary", True),
        ("cine_remove_shot", None, iface_(CINE_REMOVE_BTN), "secondary", True),
    ], align="left", height=28)

    # Persistent Critic HUD Strip (live camera audit or storyboard cut continuity)
    sb_diag = getattr(card, "cine_storyboard_diag", None)
    audit_status = str(getattr(state, "cine_audit_status", "") or "") if state is not None else ""
    audit_summary = str(getattr(state, "cine_audit_summary", "") or "") if state is not None else ""
    audit_frames = tuple(getattr(state, "cine_audit_frames", ()) or ()) if state is not None else ()
    worst_f = int(getattr(state, "cine_audit_worst_frame", 0) or 0) if state is not None else 0
    if sb_diag is not None:
        dkind, dsum, sb_wf, sb_frames = sb_diag
        b.gap(4)
        b.notice(dkind, dsum)
        if sb_frames or sb_wf:
            b.gap(2)
            b.buttons([
                ("cine_jump_prev", None, iface_(CINE_JUMP_PREV_BTN), "secondary", bool(sb_frames)),
                ("cine_jump_worst", None, iface_(CINE_JUMP_WORST_BTN), "secondary", bool(sb_wf)),
                ("cine_jump_next", None, iface_(CINE_JUMP_NEXT_BTN), "secondary", bool(sb_frames)),
            ], align="left", height=23)
    elif audit_status and audit_summary:
        dkind = "success" if audit_status == "PASS" else ("warn" if audit_status == "LOOK" else "error")
        b.gap(4)
        b.notice(dkind, audit_summary)
        if audit_frames or worst_f:
            b.gap(2)
            b.buttons([
                ("cine_jump_prev", None, iface_(CINE_JUMP_PREV_BTN), "secondary", bool(audit_frames)),
                ("cine_jump_worst", None, iface_(CINE_JUMP_WORST_BTN), "secondary", bool(worst_f)),
                ("cine_jump_next", None, iface_(CINE_JUMP_NEXT_BTN), "secondary", bool(audit_frames)),
            ], align="left", height=23)


def read_cine_camera_snapshot(scene, layer):
    """Hydrate live camera, rig, lens, proxy, and Critic state directly from Blender scene data."""
    import json
    from . import proxies, spec

    cam = None
    if layer is not None:
        act = getattr(layer.objects, "active", None)
        if act is not None and act.type == "CAMERA" and act.name in scene.objects:
            cam = act
    if cam is None:
        sc_cam = getattr(scene, "camera", None)
        if sc_cam is not None and sc_cam.type == "CAMERA" and sc_cam.name in scene.objects:
            cam = sc_cam
    if cam is None or getattr(cam, "data", None) is None:
        return {}

    rig_support = ""
    if cam.parent is not None and spec.CINE_RIG_PROP in cam.parent:
        try:
            rmeta = json.loads(str(cam.parent[spec.CINE_RIG_PROP]))
            rig_support = str(rmeta.get("support") or "")
        except Exception:
            pass
    if not rig_support and spec.CINE_SHOT_PROP in cam.data:
        try:
            smeta = json.loads(str(cam.data[spec.CINE_SHOT_PROP]))
            rig_support = str(smeta.get("support") or "")
        except Exception:
            pass

    lens_kit = ""
    if spec.CINE_LENS_PROP in cam.data:
        try:
            lmeta = json.loads(str(cam.data[spec.CINE_LENS_PROP]))
            lens_kit = str(lmeta.get("lens_kit") or "")
        except Exception:
            pass

    proxy_exists = proxies.find_gear_proxy(cam) is not None

    audit_status = ""
    audit_faults = 0
    audit_looks = 0
    audit_summary = ""
    audit_frames = ()
    worst_frame = 0
    if spec.CINE_AUDIT_PROP in cam.data:
        try:
            aud = json.loads(str(cam.data[spec.CINE_AUDIT_PROP]))
            audit_faults = int(aud.get("fault_count", 0))
            audit_looks = int(aud.get("look_count", 0))
            if audit_faults > 0:
                audit_status = "FAIL"
            elif audit_looks > 0:
                audit_status = "LOOK"
            else:
                audit_status = "PASS"
            audit_summary = iface_(
                n_("Critic {status} · {f} FAULT, {lk} LOOK"),
                status=audit_status, f=audit_faults, lk=audit_looks,
            )
            fps_val = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
            f0 = int(scene.frame_start)
            all_items = list(aud.get("faults") or ()) + list(aud.get("looks") or ())
            f_set = []
            for it in all_items:
                if isinstance(it, dict):
                    if it.get("frame") is not None:
                        f_set.append(int(it["frame"]))
                    elif it.get("at_s") is not None:
                        f_set.append(int(round(f0 + float(it["at_s"]) * fps_val)))
            if f_set:
                audit_frames = tuple(sorted(set(f_set)))
                worst_frame = f_set[0]
        except Exception:
            pass

    return {
        "active_camera": cam.name,
        "active_camera_focal_mm": round(float(getattr(cam.data, "lens", 35.0)), 1),
        "cine_rig_support": rig_support,
        "cine_lens_kit": lens_kit,
        "cine_proxy_exists": proxy_exists,
        "cine_audit_status": audit_status,
        "cine_audit_faults": audit_faults,
        "cine_audit_looks": audit_looks,
        "cine_audit_summary": audit_summary,
        "cine_audit_frames": audit_frames,
        "cine_audit_worst_frame": worst_frame,
    }


def dispatch_cine_card_action(scene, layer, action, options, *, card=None):
    """Execute a Weighted Cinematic Camera card action cleanly (keeps ``light_mixer_ui.py`` lean)."""
    from types import SimpleNamespace
    import bpy
    from . import proxies
    from .ops import apply_cine_camera_ops

    opts = options or {}
    act_obj = getattr(layer.objects, "active", None) if layer is not None else None
    sel_objs = list(layer.objects.selected) if layer is not None else []
    non_cam = [o for o in sel_objs if o.type != "CAMERA"]
    if not non_cam and act_obj is not None and act_obj.type != "CAMERA":
        non_cam = [act_obj]

    if action in ("cine_jump_prev", "cine_jump_worst", "cine_jump_next"):
        snap_info = read_cine_camera_snapshot(scene, layer)
        sb_diag = getattr(card, "cine_storyboard_diag", None) if card is not None else None
        if sb_diag is not None and (sb_diag[2] or sb_diag[3]):
            worst_f, frames = int(sb_diag[2] or 0), tuple(sb_diag[3] or ())
        else:
            worst_f = int(snap_info.get("cine_audit_worst_frame", 0) or 0)
            frames = tuple(snap_info.get("cine_audit_frames", ()) or ())
        cur = int(scene.frame_current)
        tgt_f = None
        if action == "cine_jump_worst":
            tgt_f = worst_f if worst_f else (frames[0] if frames else None)
        elif action == "cine_jump_prev" and frames:
            earlier = [f for f in frames if f < cur]
            tgt_f = earlier[-1] if earlier else frames[-1]
        elif action == "cine_jump_next" and frames:
            later = [f for f in frames if f > cur]
            tgt_f = later[0] if later else frames[0]
        if tgt_f is None:
            return True, "info", iface_(n_("No camera audit fault frames recorded.")), ""
        scene.frame_set(int(tgt_f))
        return True, "info", iface_(n_("Jumped to camera fault frame {frame}."), frame=int(tgt_f)), ""

    live_ctx = SimpleNamespace(
        scene=scene, view_layer=layer, active_object=act_obj,
        selected_objects=sel_objs, is_live_card=True,
    )
    snap_live = read_cine_camera_snapshot(scene, layer)
    sup_sel = str(opts.get("cine_support", "AUTO")).upper()
    kerb_sel = str(opts.get("cine_kerb", "AUTO")).upper()
    kerb_val = None if kerb_sel == "AUTO" else (kerb_sel == "ON")
    op_cfg = {
        "manner": str(opts.get("cine_manner", "STEADY")).upper(),
        "shake": float(opts.get("cine_shake", 1.0)),
    }

    params = {}
    if action in ("cine_compile_shot", "cine_preview_shot"):
        mode = str(opts.get("cine_mode", "PRESET")).upper()
        params = {
            "operation": "COMPILE_SHOT",
            "lens_kit": str(opts.get("cine_lens_kit", "CLASSIC_S35")),
            "duration_s": float(opts.get("cine_duration", 4.0)),
            "operator": op_cfg,
            "emit_footsteps": bool(opts.get("cine_emit_footsteps", False)),
            "dry_run": (action == "cine_preview_shot"),
        }
        if kerb_val is not None:
            params["kerb_smooth"] = kerb_val
        if mode == "PRESET":
            params["preset"] = str(opts.get("cine_preset", "SHOULDER_FOLLOW"))
            if sup_sel != "AUTO":
                params["support"] = sup_sel
            if non_cam:
                params["target_object"] = non_cam[0].name
        elif mode == "FRAMING":
            params["support"] = "SHOULDER" if sup_sel == "AUTO" else sup_sel
            params["framing"] = str(opts.get("cine_framing", "MCU"))
            params["framing_azimuth_deg"] = float(opts.get("cine_azimuth", 20.0))
            if non_cam:
                params["subject_object"] = non_cam[0].name
                if len(non_cam) >= 2:
                    params["target_object"] = non_cam[1].name
        else:  # FOLLOW / TRAIL
            params["support"] = "STABILIZER" if sup_sel == "AUTO" else sup_sel
            params["follow_mode"] = str(opts.get("cine_follow_mode", "FOLLOW")).upper()
            ff = str(opts.get("cine_follow_framing", "NONE")).upper()
            if ff != "NONE":
                params["framing"] = ff
            if non_cam:
                params["target_object"] = non_cam[0].name
                params["subject_object"] = non_cam[0].name
    elif action == "cine_audit_camera":
        params = {"operation": "AUDIT_CAMERA"}
        # Respect camera's own compiled rig support; only pass explicit override when unrigged & non-AUTO
        if not snap_live.get("cine_rig_support") and sup_sel != "AUTO":
            params["support"] = sup_sel
        if non_cam:
            params["keep_objects"] = [o.name for o in non_cam[:4]]
    elif action == "cine_audit_storyboard":
        params = {"operation": "AUDIT_STORYBOARD", "check_continuity": True}
        if non_cam:
            params["subject_object"] = non_cam[0].name
    elif action == "cine_auto_fix":
        params = {"operation": "AUTO_FIX"}
        if not snap_live.get("cine_rig_support") and sup_sel != "AUTO":
            params["support"] = sup_sel
    elif action == "cine_apply_lens_kit":
        params = {
            "operation": "APPLY_LENS_KIT",
            "lens_kit": str(opts.get("cine_lens_kit", "CLASSIC_S35")),
            "apply_camera_look": True,
        }
    elif action == "cine_export_footsteps":
        params = {"operation": "EXPORT_FOOTSTEPS", "create_markers": True}
    elif action == "cine_toggle_proxy":
        cam_nm = snap_live.get("active_camera", "")
        cam_obj = scene.objects.get(cam_nm) if cam_nm else getattr(scene, "camera", None)
        has_proxy = (proxies.find_gear_proxy(cam_obj) is not None) if cam_obj is not None else False
        if has_proxy:
            params = {"operation": "REMOVE_GEAR_PROXY"}
        else:
            params = {"operation": "SPAWN_GEAR_PROXY"}
            if sup_sel != "AUTO":
                params["support"] = sup_sel
    elif action == "cine_bake_shot":
        params = {"operation": "BAKE_SHOT"}
    else:
        params = {"operation": "REMOVE_SHOT"}

    rec = apply_cine_camera_ops(live_ctx, {"kind": "cine_camera_ops", "target": None, "parameters": params})
    if not rec.get("ok"):
        return False, "error", str(rec.get("message") or rec.get("error") or action), ""
    if rec.get("scene_changed"):
        bpy.ops.ed.undo_push(message=f"Weighted Camera {params['operation']}")  # i18n: Blender undo step label
    m = rec.get("measured") or {}
    if action == "cine_audit_camera":
        if card is not None:
            card.cine_storyboard_diag = None
        ok_pass = bool(m.get("passed", True))
        title = iface_(
            n_("Camera Audit: {status} ({f} FAULT, {lk} LOOK)"),
            status=("PASS" if ok_pass else "FAIL"),
            f=int(m.get("fault_count", 0)),
            lk=int(m.get("look_count", 0)),
        )
        return True, ("success" if ok_pass else "warn"), title, str(m.get("report_text") or "")
    if action == "cine_audit_storyboard":
        ok_pass = bool(m.get("passed", True))
        cont = m.get("continuity") or {}
        n_shots = int(m.get("shot_count", 0))
        n_faults = int(m.get("total_faults", 0))
        n_looks = int(m.get("total_looks", 0)) + int(cont.get("look_count", 0))
        summary = iface_(
            n_("Storyboard ({s} shots): {status} · {f} FAULT, {lk} LOOK"),
            s=n_shots, status=("PASS" if ok_pass else "FAIL"), f=n_faults, lk=n_looks,
        )
        cut_frames = tuple(sorted({
            int(sh.get("frame_start", 1))
            for sh in (m.get("shots") or ())
            if isinstance(sh, dict) and (sh.get("fault_count", 0) > 0 or sh.get("status") == "MISSING_CAMERA")
        }))
        worst_cf = cut_frames[0] if cut_frames else 0
        if card is not None:
            card.cine_storyboard_diag = ("success" if ok_pass else "warn", summary, worst_cf, cut_frames)
        return True, ("success" if ok_pass else "warn"), summary, ""
    if action == "cine_preview_shot":
        aud = m.get("audit") or {}
        title = iface_(
            n_("Preview ({sup}): {f} FAULT, {lk} LOOK (no scene edits)"),
            sup=str(m.get("support") or ""),
            f=int(aud.get("fault_count", 0)),
            lk=int(aud.get("look_count", 0)),
        )
        return True, ("success" if int(aud.get("fault_count", 0)) == 0 else "warn"), title, ""
    return True, "success", iface_(n_("Weighted Camera {op} complete."), op=params["operation"]), ""
