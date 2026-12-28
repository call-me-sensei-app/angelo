# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character Studio corner-card bridge for v4.0.0 Dynamic Ground-Contact Foot Deformation."""

import bpy

from ... import char_studio_card as card_mod, v260_card_ctx
from ...ui_text import iface_, n_
from .ops import apply_char_foot_contact, is_plausible_floor_mesh

_MSG_NO_MESH = n_("Select a local editable mesh object first")
_MSG_FC_SETUP = n_("Foot Contact ready ({keys} keys)")
_MSG_FC_SETUP_SUM = n_("Live drivers: {drv} | Max {mm} mm")
_MSG_FC_SETUP_SUM_IGN = n_("Live drivers: {drv} | Max {mm} mm (ignored '{ignored}')")
_MSG_FC_BAKED = n_("Baked {frames} contact frames")
_MSG_FC_BAKED_SUM = n_("Action: {act}")
_MSG_FC_BAKED_SUM_IGN = n_("Action: {act} (ignored '{ignored}')")
_MSG_FC_EXPORT_OPEN = n_("Choose export folder for engine scripts")

FOOT_CONTACT_ACTIONS = frozenset({
    "setup_foot_contact",
    "bake_foot_contact",
    "export_foot_contact",
})


def apply_foot_contact_card_action(action, scene, layer, obj, body, arm, params, undo_push):
    """Execute one Character Studio Foot Ground-Contact action and return a card receipt tuple."""
    p = dict(params or {})
    if obj is None:
        return False, card_mod.ERROR_KIND, iface_(_MSG_NO_MESH), ""
    live_ctx = v260_card_ctx.LiveCardContext(scene, layer)
    # Never treat hair, garments, or same-rigged body meshes as the floor (H2)!
    floor_ok = is_plausible_floor_mesh(obj, body, arm_obj=arm)
    floor_name = body.name if floor_ok else None
    ignored_floor = body.name if (body is not None and body != obj and not floor_ok) else None
    try:
        if action == "setup_foot_contact":
            plantar = max(0.0, min(1.5, float(p.get("plantar_load", 0.85))))
            arch_lift = float(p.get("arch_lift", 0.0))
            arch_flat = max(0.0, min(1.5, 0.75 - 0.5 * arch_lift))
            toe_splay = (
                max(0.0, min(1.5, float(p.get("toe_splay", 0.0))))
                if bool(p.get("toe_splay_edited", False))
                else 0.85
            )
            rec = apply_char_foot_contact(live_ctx, {
                "kind": "char_foot_contact", "target": None,
                "parameters": {
                    "operation": "SETUP_SHAPES",
                    "target_object": obj.name,
                    "armature": arm.name if arm is not None else None,
                    "floor_object": floor_name,
                    "mode": "SPLIT_4",
                    "plantar_load": plantar,
                    "arch_flatten": arch_flat,
                    "toe_splay": toe_splay,
                    "install_drivers": True,
                },
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Setup Live Foot Contact"))
            det = rec.get("details") or {}
            drv_n = int((det.get("drivers") or {}).get("installed", 0))
            summary = (
                iface_(_MSG_FC_SETUP_SUM_IGN, drv=drv_n, mm=det.get("max_displacement_mm", 0.0), ignored=ignored_floor)
                if ignored_floor else iface_(_MSG_FC_SETUP_SUM, drv=drv_n, mm=det.get("max_displacement_mm", 0.0))
            )
            return True, card_mod.INFO_KIND, iface_(_MSG_FC_SETUP, keys=len(det.get("shape_keys") or ())), summary

        if action == "bake_foot_contact":
            rec = apply_char_foot_contact(live_ctx, {
                "kind": "char_foot_contact", "target": None,
                "parameters": {
                    "operation": "BAKE_ANIMATION",
                    "target_object": obj.name,
                    "armature": arm.name if arm is not None else None,
                    "floor_object": floor_name,
                    "mute_drivers_on_bake": True,
                },
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
            undo_push(iface_("Bake Foot Contact Animation"))
            det = rec.get("details") or {}
            summary = (
                iface_(_MSG_FC_BAKED_SUM_IGN, act=det.get("action", ""), ignored=ignored_floor)
                if ignored_floor else iface_(_MSG_FC_BAKED_SUM, act=det.get("action", ""))
            )
            return True, card_mod.INFO_KIND, iface_(_MSG_FC_BAKED, frames=det.get("frames_baked", 0)), summary

        if action == "export_foot_contact":
            bpy.ops.angelo.char_foot_contact_export("INVOKE_DEFAULT")
            return True, card_mod.INFO_KIND, iface_(_MSG_FC_EXPORT_OPEN), ""
    except Exception as exc:  # noqa: BLE001 — card_host boundary must never crash draw/event loop
        return False, card_mod.ERROR_KIND, str(exc), ""
    return False, card_mod.ERROR_KIND, str(action), ""
