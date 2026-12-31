# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Two-state hosted Dynamic Flex Folds section for ``garment_studio_card.py`` (NO_NUMPY_OK, zero top-level bpy)."""

from __future__ import annotations

import json

from ...ui_text import iface_, n_
from .spec import FLEX_MOD_NAME, FLEX_PREVIEW_BACKUP_PROP, FLEX_STATE_PROP

FLEX_SECTION = n_("Dynamic Flex Folds (Pose-Driven Shader)")
FLEX_HINT = n_("Use for zero-mesh-edit pose-driven creases, sheer tights stretching & MIT engine shaders.")
FLEX_PRESET_LABEL = n_("Fabric Preset")
FLEX_BLEND_LABEL = n_("Crease Shadow Blend")
FLEX_SWATCH_LABEL = n_("Contrasting Crease Color")
FLEX_STRENGTH_LABEL = n_("Fold Strength")
FLEX_AMOUNT_LABEL = n_("Overall Amount")
FLEX_SHADOW_LABEL = n_("Shadow Depth")
FLEX_SHEEN_LABEL = n_("Ridge Sheen")
FLEX_PREVIEW_LABEL = n_("Live Bend Preview")

FLEX_ADD_BUTTON = n_("Add Flex Folds")
FLEX_PLACE_ZONE = n_("Place Fold Zone")
FLEX_SYNC_GIZMOS = n_("Sync Gizmos")
FLEX_COMPRESSION_TOGGLE = n_("Compression & Stretch View")
FLEX_COMPRESSION_CAPTION = n_("Orange = compressed folds · Blue = stretched sheer area")
FLEX_RESET_POSE = n_("Reset Pose")
FLEX_HIDE_WRINKLES = n_("Auto-Hide Wrinkles")
FLEX_COMPARE_WRINKLES = n_("Show Original (Before)")
FLEX_EXPORT_SHADERS = n_("Export Engine Shaders...")
FLEX_REMOVE = n_("Remove Flex Folds")
FLEX_BODY_DEFAULT_NOTE = n_("No garment selected — defaulting to Skin so body mesh stays opaque.")
FLEX_PREVIEW_ACTIVE_NOTE = n_("Preview pose active — click Reset Pose when done inspecting.")

FLEX_PRESET_CHOICES = (
    ("COTTON", n_("Cotton")),
    ("STOCKINGS", n_("Stockings / Sheer")),
    ("DENIM", n_("Denim")),
    ("LATEX", n_("Latex / Vinyl")),
    ("LEATHER", n_("Leather")),
    ("LOOSE_CLOTH", n_("Loose Cloth")),
    ("SOFT_KNIT", n_("Soft Knit")),
    ("SKIN", n_("Skin / Soft Tissue")),
)
_PRESET_LABELS = dict(FLEX_PRESET_CHOICES)

FLEX_BLEND_CHOICES = (
    ("DARKEN", n_("Darken")),
    ("MULTIPLY", n_("Multiply")),
    ("REPLACE", n_("Replace (Black-Safe)")),
)

FLEX_STRENGTH_CHOICES = (
    ("LIGHT", n_("Light")),
    ("NATURAL", n_("Natural")),
    ("STRONG", n_("Strong")),
)

# Contrasting swatches for REPLACE / MULTIPLY so creases stay legible even on pure-black fabric.
FLEX_SHADOW_SWATCHES = (
    ("SLATE", n_("Slate"), (0.28, 0.34, 0.42, 1.0)),
    ("MINT", n_("Mint"), (0.14, 0.88, 0.72, 1.0)),
    ("MAGENTA", n_("Pink"), (0.90, 0.24, 0.62, 1.0)),
    ("GOLD", n_("Gold"), (0.92, 0.74, 0.24, 1.0)),
    ("ICE", n_("Ice"), (0.76, 0.84, 0.96, 1.0)),
)
_SWATCH_RGB = {k: [round(c, 4) for c in rgba[:3]] for k, _lbl, rgba in FLEX_SHADOW_SWATCHES}

FLEX_AMOUNT_CHOICES = (
    ("0.35", n_("35%")),
    ("0.65", n_("65%")),
    ("1.0", n_("100%")),
)
FLEX_SHADOW_LVL_CHOICES = (
    ("0.5", n_("0.5×")),
    ("1.0", n_("1.0×")),
    ("1.5", n_("1.5×")),
)
FLEX_SHEEN_CHOICES = (
    ("0.0", n_("Off")),
    ("0.25", n_("Med")),
    ("0.55", n_("High")),
)
FLEX_ANGLE_CHOICES = (
    ("30", n_("30°")),
    ("60", n_("60°")),
    ("90", n_("90°")),
    ("120", n_("120°")),
)
_JOINT_LABELS = {
    "KNEES": n_("Knees"),
    "ELBOWS": n_("Elbows"),
    "WAIST": n_("Waist"),
    "HIPS": n_("Hips"),
    "CHEST": n_("Chest"),
    "ANKLES": n_("Ankles"),
    "WRISTS": n_("Wrists"),
    "TOES": n_("Toes"),
}

FLEX_LIVE_CONFIG_ACTIONS = frozenset({
    "flex_preset",
    "flex_blend",
    "flex_strength",
    "flex_swatch",
    "flex_amount",
    "flex_shadow_lvl",
    "flex_sheen",
})

FLEX_CARD_ACTIONS = frozenset({
    "flex_quick_setup",
    "flex_place_zone",
    "flex_sync_gizmos",
    "flex_toggle_compression",
    "flex_preview_bend",
    "flex_preview_angle",
    "flex_reset_pose",
    "flex_hide_wrinkles",
    "flex_compare_wrinkles",
    "flex_export_runtime",
    "flex_remove",
    *FLEX_LIVE_CONFIG_ACTIONS,
})


def init_flex_state(card):
    card.flex_open = False
    card.flex_tune_open = False
    card.flex_preset = "COTTON"
    card.flex_preset_touched = False
    card.flex_blend = "DARKEN"
    card.flex_swatch = "SLATE"
    card.flex_strength = "NATURAL"
    card.flex_amount = "1.0"
    card.flex_shadow_lvl = "1.0"
    card.flex_sheen = "0.25"
    card.flex_preview_joint = "KNEES"
    card.flex_preview_angle = "90"
    card.flex_show_compression = False
    card._flex_installed = False


def flex_version_tuple(card):
    return (
        card.flex_open,
        card.flex_tune_open,
        card.flex_preset,
        card.flex_preset_touched,
        card.flex_blend,
        card.flex_swatch,
        card.flex_strength,
        card.flex_amount,
        card.flex_shadow_lvl,
        card.flex_sheen,
        card.flex_preview_joint,
        card.flex_preview_angle,
    )


def flex_options(card):
    return {
        "flex_preset": card.flex_preset,
        "flex_preset_touched": card.flex_preset_touched,
        "flex_blend": card.flex_blend,
        "flex_swatch": card.flex_swatch,
        "flex_strength": card.flex_strength,
        "flex_amount": float(card.flex_amount),
        "flex_shadow_lvl": float(card.flex_shadow_lvl),
        "flex_sheen": float(card.flex_sheen),
        "flex_preview_joint": card.flex_preview_joint,
        "flex_preview_angle": float(card.flex_preview_angle),
        "flex_show_compression": card.flex_show_compression,
    }


def read_flex_snapshot(target):
    """Read live scene Flex Folds status into a hashable tuple for ``Snapshot`` (safe without bpy)."""
    if target is None:
        return False, ()
    mods = getattr(target, "modifiers", None)
    has_mod = bool(mods is not None and FLEX_MOD_NAME in mods)
    raw = target.get(FLEX_STATE_PROP) if hasattr(target, "get") else None
    has_flex = has_mod or bool(raw)
    if not has_flex:
        return False, ()
    state = {}
    if raw:
        try:
            parsed = json.loads(str(raw))
            if isinstance(parsed, dict):
                state = parsed
        except (ValueError, TypeError):
            state = {}
    cfg = state.get("config") if isinstance(state.get("config"), dict) else {}
    zones = state.get("zones") if isinstance(state.get("zones"), list) else []
    patches = state.get("resting_patches") if isinstance(state.get("resting_patches"), list) else []
    joints = tuple(dict.fromkeys(
        str(z.get("joint") or "").upper()
        for z in zones
        if isinstance(z, dict) and str(z.get("joint") or "").upper() in _JOINT_LABELS
    ))
    preview_active = bool(hasattr(target, "get") and target.get(FLEX_PREVIEW_BACKUP_PROP))
    info = (
        len(zones),
        str(cfg.get("fabric_preset") or "COTTON").upper(),
        bool(cfg.get("show_compression", False)),
        preview_active,
        str(cfg.get("shadow_blend") or "DARKEN").upper(),
        str(cfg.get("strength_tier") or "NATURAL").upper(),
        len(patches),
        str(state.get("resting_compare") or "AFTER").upper(),
        joints,
    )
    return True, info


def _unpack_flex_info(state):
    info = getattr(state, "flex_info", ()) or ()
    if len(info) >= 9:
        return {
            "zones": int(info[0]),
            "preset": str(info[1]),
            "show_compression": bool(info[2]),
            "preview_active": bool(info[3]),
            "shadow_blend": str(info[4]),
            "strength_tier": str(info[5]),
            "resting_count": int(info[6]),
            "resting_compare": str(info[7]),
            "joints": tuple(info[8]),
        }
    return {
        "zones": 0, "preset": "", "show_compression": False, "preview_active": False,
        "shadow_blend": "DARKEN", "strength_tier": "NATURAL", "resting_count": 0,
        "resting_compare": "AFTER", "joints": (),
    }


def append_flex_chips(chips, state, chip_done, chip_warn):
    if not getattr(state, "has_flex_folds", False):
        return
    meta = _unpack_flex_info(state)
    n_zones = meta["zones"]
    lbl = iface_(n_("{count} Flex Zones"), count=n_zones) if n_zones > 0 else iface_(n_("Flex Folds"))
    chips.append((chip_done, lbl))
    if meta["preview_active"]:
        chips.append((chip_warn, iface_(n_("Preview Pose Active"))))


def handle_flex_ui_action(card, action, value):
    """Handle local Flex Folds card actions; returns True if fully handled without mutating the scene."""
    if action == "toggle_flex_folds":
        card.flex_open, card.open_choice = not card.flex_open, None
        return True
    if action == "toggle_flex_tune":
        card.flex_tune_open, card.open_choice = not card.flex_tune_open, None
        return True
    if action == "flex_preview_joint":
        card.flex_preview_joint = str(value)
        card.open_choice = None
        return True
    if action == "flex_preview_angle":
        card.flex_preview_angle = str(value)
        card.open_choice = None
        return not bool(getattr(card, "_flex_installed", False))
    if action in FLEX_LIVE_CONFIG_ACTIONS:
        if action == "flex_preset":
            card.flex_preset = str(value)
            card.flex_preset_touched = True
        else:
            setattr(card, action, str(value))
        card.open_choice = None
        # When already installed, return False so GarmentStudioCard dispatches live undoable CONFIGURE!
        return not bool(getattr(card, "_flex_installed", False))
    return False


def post_flex_scene_action(card, action):
    if action == "flex_remove":
        card.flex_show_compression = False
        card.flex_preset_touched = False


def build_flex_folds_section(card, b, kit, state):
    """Draw the two-state Dynamic Flex Folds section inside ``GarmentStudioCard``."""
    has_target = bool(state.garment_name or state.body_name)
    has_flex = bool(state.has_flex_folds)
    card._flex_installed = has_flex
    meta = _unpack_flex_info(state)
    # Sync live toggle & preview state from scene snapshot so reopening the card is never stale.
    if has_flex:
        card.flex_show_compression = meta["show_compression"]

    b.disclosure("toggle_flex_folds", iface_(FLEX_SECTION), card.flex_open, size=12.5)
    if not card.flex_open:
        return
    b.gap(4)
    b.paragraph(iface_(FLEX_HINT), 11.0, kit.MUTED, x=b.pad, leading=1.2)

    body_only = bool(state.body_name and not state.garment_name)
    active_preset = (
        meta["preset"] if (has_flex and meta["preset"] in _PRESET_LABELS)
        else ("SKIN" if (body_only and not card.flex_preset_touched) else card.flex_preset)
    )
    active_blend = meta["shadow_blend"] if (has_flex and meta["shadow_blend"]) else card.flex_blend
    active_strength = meta["strength_tier"] if (has_flex and meta["strength_tier"]) else card.flex_strength

    # State 1: Not Installed — clean 3-picker setup + one primary Add Flex Folds button.
    if not has_flex:
        if body_only and not card.flex_preset_touched:
            b.gap(3)
            b.notice("info", iface_(FLEX_BODY_DEFAULT_NOTE))
        b.gap(3)
        b.paragraph(iface_(FLEX_PRESET_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
        card._choice(b, "flex_preset", FLEX_PRESET_CHOICES, active_preset)
        b.gap(3)
        b.paragraph(iface_(FLEX_STRENGTH_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
        card._choice(b, "flex_strength", FLEX_STRENGTH_CHOICES, active_strength)
        b.gap(3)
        b.paragraph(iface_(FLEX_BLEND_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
        card._choice(b, "flex_blend", FLEX_BLEND_CHOICES, active_blend)
        if active_blend in ("REPLACE", "MULTIPLY"):
            b.gap(3)
            b.paragraph(iface_(FLEX_SWATCH_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
            b.segmented("flex_swatch", [(k, iface_(lbl), sw) for k, lbl, sw in FLEX_SHADOW_SWATCHES], card.flex_swatch)
        b.gap(5)
        b.buttons([("flex_quick_setup", None, iface_(FLEX_ADD_BUTTON), "primary", has_target)], align="left", height=32)
        return

    # State 2: Installed — live look tuning, gizmo placement, joint-aware preview, wrinkles, export & remove.
    if meta["preview_active"]:
        b.gap(3)
        b.notice("warn", iface_(FLEX_PREVIEW_ACTIVE_NOTE))
    b.gap(3)
    b.paragraph(iface_(FLEX_PRESET_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
    card._choice(b, "flex_preset", FLEX_PRESET_CHOICES, active_preset)
    b.gap(3)
    b.paragraph(iface_(FLEX_STRENGTH_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
    card._choice(b, "flex_strength", FLEX_STRENGTH_CHOICES, active_strength)
    b.gap(3)
    b.paragraph(iface_(FLEX_BLEND_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
    card._choice(b, "flex_blend", FLEX_BLEND_CHOICES, active_blend)
    if active_blend in ("REPLACE", "MULTIPLY"):
        b.gap(3)
        b.paragraph(iface_(FLEX_SWATCH_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
        b.segmented("flex_swatch", [(k, iface_(lbl), sw) for k, lbl, sw in FLEX_SHADOW_SWATCHES], card.flex_swatch)
    b.gap(3)
    b.disclosure("toggle_flex_tune", iface_(n_("Fine-Tune (Amount · Shadow · Sheen)")), card.flex_tune_open, size=11.5)
    if card.flex_tune_open:
        b.gap(3)
        b.paragraph(iface_(FLEX_AMOUNT_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
        card._choice(b, "flex_amount", FLEX_AMOUNT_CHOICES, card.flex_amount)
        b.gap(2)
        b.paragraph(iface_(FLEX_SHADOW_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
        card._choice(b, "flex_shadow_lvl", FLEX_SHADOW_LVL_CHOICES, card.flex_shadow_lvl)
        b.gap(2)
        b.paragraph(iface_(FLEX_SHEEN_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
        card._choice(b, "flex_sheen", FLEX_SHEEN_CHOICES, card.flex_sheen)
    b.gap(4)
    b.buttons([
        ("flex_place_zone", None, iface_(FLEX_PLACE_ZONE), "secondary", has_target),
        ("flex_sync_gizmos", None, iface_(FLEX_SYNC_GIZMOS), "secondary", has_target),
    ], align="left", height=28)
    b.gap(4)
    # Populate joint preview selector from the garment's own installed zones (never hardcoding knees for a shirt!).
    avail_joints = meta["joints"] or ("KNEES", "ELBOWS", "WAIST")
    joint_choices = tuple((j, _JOINT_LABELS.get(j, j.title())) for j in avail_joints)
    cur_joint = card.flex_preview_joint if card.flex_preview_joint in avail_joints else avail_joints[0]
    card.flex_preview_joint = cur_joint
    b.paragraph(iface_(FLEX_PREVIEW_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
    card._choice(b, "flex_preview_joint", joint_choices, cur_joint)
    b.gap(2)
    card._choice(b, "flex_preview_angle", FLEX_ANGLE_CHOICES, card.flex_preview_angle)
    b.gap(3)
    b.buttons([
        ("flex_preview_bend", None, iface_(n_("Bend {deg}°"), deg=card.flex_preview_angle), "secondary", has_target),
        ("flex_reset_pose", None, iface_(FLEX_RESET_POSE), "primary" if meta["preview_active"] else "secondary", has_target and meta["preview_active"]),
    ], align="left", height=28)
    b.gap(4)
    b.toggle(
        "flex_toggle_compression", None, iface_(FLEX_COMPRESSION_TOGGLE),
        meta["show_compression"], caption=iface_(FLEX_COMPRESSION_CAPTION), enabled=has_target,
    )
    b.gap(3)
    wr_row = [("flex_hide_wrinkles", None, iface_(FLEX_HIDE_WRINKLES), "secondary", has_target)]
    if meta["resting_count"] > 0:
        showing_before = meta["resting_compare"] == "BEFORE"
        wr_row.append((
            "flex_compare_wrinkles", None,
            iface_(n_("Show Suppressed (After)") if showing_before else FLEX_COMPARE_WRINKLES),
            "secondary", has_target,
        ))
    b.buttons(wr_row, align="left", height=28)
    b.gap(4)
    b.buttons([
        ("flex_export_runtime", None, iface_(FLEX_EXPORT_SHADERS), "secondary", has_target),
        ("flex_remove", None, iface_(FLEX_REMOVE), "destructive", has_target),
    ], align="left", height=28)


def _format_human_status(action, target_name, rec, options):
    """Turn Flex Folds receipts into plain artist-facing English (never raw enum tokens)."""
    if action == "flex_quick_setup":
        nz = int(rec.get("zones_placed", 0))
        return iface_(n_("Added {count} Flex Fold zones to {name}"), count=nz, name=target_name)
    if action in FLEX_LIVE_CONFIG_ACTIONS:
        return iface_(n_("Updated Flex Folds look on {name}"), name=target_name)
    if action == "flex_sync_gizmos":
        nu = len(rec.get("updated_zones") or ())
        return iface_(n_("Synced {count} fold zones from gizmos on {name}"), count=nu, name=target_name)
    if action == "flex_toggle_compression":
        on = bool((rec.get("config") or {}).get("show_compression", False))
        return iface_(n_("Compression & Stretch view turned on") if on else n_("Compression & Stretch view turned off"))
    if action in ("flex_preview_bend", "flex_preview_angle"):
        j_lbl = iface_(_JOINT_LABELS.get(str(options.get("flex_preview_joint", "KNEES")).upper(), n_("Joint")))
        deg = int(round(float(options.get("flex_preview_angle", 90.0))))
        return iface_(n_("Previewing {joint} at {deg}° — click Reset Pose when done"), joint=j_lbl, deg=deg)
    if action == "flex_reset_pose":
        return iface_(n_("Restored original rest pose on {name}"), name=target_name)
    if action == "flex_hide_wrinkles":
        np_c = int(rec.get("patch_count", 0))
        return iface_(n_("Suppressed {count} resting wrinkle spots on {name}"), count=np_c, name=target_name)
    if action == "flex_compare_wrinkles":
        mode = str(rec.get("mode") or "AFTER").upper()
        return iface_(n_("Showing original outfit texture (Before)") if mode == "BEFORE" else n_("Showing wrinkle-suppressed texture (After)"))
    if action == "flex_remove":
        return iface_(n_("Removed Flex Folds cleanly from {name}"), name=target_name)
    return iface_(n_("Updated Flex Folds on {name}"), name=target_name)


def dispatch_flex_card_action(scene, flex_target, action, options, card_mod, modal_reply, *, body_only=False):
    """Dispatch Garment Studio Flex Folds card actions through Undoable Blender operators (explicit match only)."""
    import bpy
    from ...cloth_refit_weights import find_body_armature
    from .operators import last_card_receipt

    if action == "flex_place_zone":
        return modal_reply(
            bpy.ops.angelo.flex_folds_place_zone("INVOKE_DEFAULT", target_name=flex_target.name),
            n_("Click-drag across the garment to place a Flex Folds zone (Scroll: width, X: mirror)"),
        )
    if action == "flex_export_runtime":
        return modal_reply(
            bpy.ops.angelo.flex_folds_export_runtime("INVOKE_DEFAULT", target_name=flex_target.name),
            n_("Choose an export folder for MIT Flex Folds engine shaders & Quest fallback maps"),
        )

    arm_ref = find_body_armature(flex_target)
    base_p = {"target_object": flex_target.name}
    if arm_ref is not None:
        base_p["armature"] = arm_ref.name

    blend = str(options.get("flex_blend", "DARKEN")).upper()
    swatch_key = str(options.get("flex_swatch", "SLATE")).upper()
    swatch_rgb = _SWATCH_RGB.get(swatch_key, [0.28, 0.34, 0.42])

    if action == "flex_quick_setup":
        preset = str(options.get("flex_preset", "COTTON")).upper()
        if body_only and not bool(options.get("flex_preset_touched", False)):
            preset = "SKIN"
        base_p.update({
            "operation": "QUICK_SETUP",
            "fabric_preset": preset,
            "shadow_blend": blend,
            "strength_tier": str(options.get("flex_strength", "NATURAL")).upper(),
            "spawn_gizmos": True,
        })
        if blend in ("REPLACE", "MULTIPLY"):
            base_p["custom_colors"] = True
            base_p["shadow_color"] = swatch_rgb
    elif action == "flex_preset":
        base_p.update({"operation": "CONFIGURE", "fabric_preset": str(options.get("flex_preset", "COTTON")).upper()})
    elif action == "flex_strength":
        base_p.update({"operation": "CONFIGURE", "strength_tier": str(options.get("flex_strength", "NATURAL")).upper()})
    elif action in ("flex_blend", "flex_swatch"):
        base_p.update({"operation": "CONFIGURE", "shadow_blend": blend})
        if blend in ("REPLACE", "MULTIPLY"):
            base_p["custom_colors"] = True
            base_p["shadow_color"] = swatch_rgb
    elif action == "flex_amount":
        base_p.update({"operation": "CONFIGURE", "amount": float(options.get("flex_amount", 1.0))})
    elif action == "flex_shadow_lvl":
        base_p.update({"operation": "CONFIGURE", "shadow": float(options.get("flex_shadow_lvl", 1.0))})
    elif action == "flex_sheen":
        base_p.update({"operation": "CONFIGURE", "sheen": float(options.get("flex_sheen", 0.25))})
    elif action == "flex_sync_gizmos":
        base_p.update({"operation": "UPDATE_ZONE", "sync_from_gizmos": True})
    elif action == "flex_toggle_compression":
        _hf, finfo = read_flex_snapshot(flex_target)
        cur_on = bool(finfo[2]) if len(finfo) >= 3 else bool(options.get("flex_show_compression", False))
        base_p.update({"operation": "CONFIGURE", "show_compression": not cur_on})
    elif action in ("flex_preview_bend", "flex_preview_angle"):
        base_p.update({
            "operation": "PREVIEW_BEND",
            "preview_mode": "SET",
            "preview_joint": str(options.get("flex_preview_joint", "KNEES")).upper(),
            "bend_deg": float(options.get("flex_preview_angle", 90.0)),
        })
    elif action == "flex_reset_pose":
        base_p.update({"operation": "PREVIEW_BEND", "preview_mode": "RESET"})
    elif action == "flex_hide_wrinkles":
        base_p.update({"operation": "RESTING_WRINKLES", "resting_action": "AUTO_FIND"})
    elif action == "flex_compare_wrinkles":
        _hf, finfo = read_flex_snapshot(flex_target)
        cur_cmp = str(finfo[7]) if len(finfo) >= 8 else "AFTER"
        nxt = "BEFORE" if cur_cmp != "BEFORE" else "AFTER"
        base_p.update({"operation": "RESTING_WRINKLES", "resting_action": "PREVIEW_COMPARE", "preview_before_after": nxt})
    elif action == "flex_remove":
        base_p.update({"operation": "REMOVE"})
    else:
        return False, card_mod.ERROR_KIND, iface_(n_("Unknown Flex Folds action: {act}"), act=str(action)), ""

    res = bpy.ops.angelo.flex_folds_action(
        "EXEC_DEFAULT", True, target_name=flex_target.name, payload_json=json.dumps(base_p),
    )
    if not (res & {"FINISHED"}):
        return False, card_mod.ERROR_KIND, iface_(n_("Flex Folds action could not run on {name}"), name=flex_target.name), ""
    rec = last_card_receipt()
    return True, card_mod.SUCCESS_KIND, _format_human_status(action, flex_target.name, rec, options), ""
