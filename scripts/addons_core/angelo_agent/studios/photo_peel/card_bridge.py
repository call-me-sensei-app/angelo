# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Card-to-Blender bridge for Photo Peel tabs inside Image to PBR Studio."""

import bpy

from ... import studio_command_palette as pal, v260_card_ctx as card_ctx
from ...refusal_codes import RefusalError
from ...ui_text import iface_, n_, rpt_
from . import ai_enhance, ops as peel_ops


class _LiveCardCtx:
    """Thin live-card context wrapper marking interactive UI actions cleanly for ops.py & ops_ai_clean.py."""

    is_live_card = True

    def __init__(self, base_ctx, active_obj=None):
        self.scene = getattr(base_ctx, "scene", None) or bpy.context.scene
        self.active_object = active_obj if active_obj is not None else getattr(base_ctx, "active_object", None)


def snapshot_peel_state(scene):
    """Return ``(swatches_tuple, active_swatch, ai_ready, ai_label)`` using cached AI provider readiness."""
    palette = peel_ops.load_palette(scene)
    sw_items = tuple(
        (name, f"{int(info.get('width', 0))}×{int(info.get('height', 0))} · {info.get('seamless_mode', 'OFF')}")
        for name, info in palette["swatches"].items()
    )
    ai = ai_enhance.inspect_image_gen_status(use_cache=True)
    return sw_items, str(palette.get("active_swatch") or ""), bool(ai["ready"]), str(ai["prompt_message"])


def handle_peel_card_action(action, params, scope):
    """Handle Photo Peel / Paint / Atlas / AI Clean card actions; returns tuple or None if unhandled."""
    p = dict(params or {})
    if action == "pick_quad":
        try:
            bpy.ops.angelo.image_to_pbr_pick_quad("INVOKE_DEFAULT", filepath=str(p.get("filepath") or ""))
        except (AttributeError, RuntimeError) as exc:
            return (False, "warn", str(exc), "")
        return (True, "info", "", "")
    if action == "open_ai_providers":
        ai_enhance.invalidate_cache()
        try:
            bpy.ops.angelo.image_to_pbr_open_ai_providers("EXEC_DEFAULT")
        except (AttributeError, RuntimeError) as exc:
            return (False, "warn", str(exc), "")
        return (True, "info", "", "")
    if action == "select_swatch":
        scene = getattr(bpy.context, "scene", None)
        if scene is not None:
            pal_data = peel_ops.load_palette(scene)
            nm = str(p.get("swatch_name") or "")
            if nm in pal_data["swatches"]:
                pal_data["active_swatch"] = nm
                peel_ops.save_palette(scene, pal_data)
        return (True, "info", "", "")
    if action == "start_paint_model":
        try:
            bpy.ops.angelo.image_to_pbr_paint_surface(
                "INVOKE_DEFAULT",
                swatch_name=str(p.get("swatch_name") or ""),
                paint_scope=str(p.get("paint_scope") or "ONE_SURFACE"),
                fit_mode=str(p.get("fit_mode") or "AUTO"),
                repeats=float(p.get("repeats", 1.0)),
                world_scale=float(p.get("world_scale", 1.0)),
                turn_degrees=int(p.get("turn_degrees", 0)),
                crease_degrees=float(p.get("crease_degrees", 25.0)),
            )
        except (AttributeError, RuntimeError) as exc:
            return (False, "warn", str(exc), "")
        return (True, "info", "", "")

    obj = card_ctx.scope_active_mesh(scope)
    ctx = _LiveCardCtx(bpy.context, active_obj=obj)

    try:
        if action == "extract_swatch":
            res = peel_ops.apply_photo_peel_ops(ctx, {"kind": "photo_peel_ops", "parameters": {"operation": "EXTRACT_SWATCH", **p}})
            card_ctx.push_undo(iface_(n_("Photo Peel Extract Swatch")))
            sw = res["swatch"]
            return (
                True, "success",
                rpt_(n_("Extracted swatch '{name}' ({w}×{h}, {mode})."), name=sw["name"], w=sw["width"], h=sw["height"], mode=sw["seamless_mode"]),
                "", {"swatch_name": sw["name"]},
            )
        if action == "delete_swatch":
            res = peel_ops.apply_photo_peel_ops(ctx, {"kind": "photo_peel_ops", "parameters": {"operation": "DELETE_SWATCH", "swatch_name": p.get("swatch_name", "")}})
            card_ctx.push_undo(iface_(n_("Photo Peel Delete Swatch")))
            return (
                True, "info", rpt_(n_("Removed swatch '{name}'."), name=res["deleted"]), "",
                {"active_swatch": res.get("active_swatch", "")},
            )
        if action == "clear_surface":
            if obj is None:
                return (False, "warn", rpt_(n_("Select a mesh object first.")), "")
            res = peel_ops.apply_photo_peel_ops(ctx, {"kind": "photo_peel_ops", "parameters": {
                "operation": "PAINT_SURFACE", "target_object": obj.name, "clear_all": True,
            }})
            card_ctx.push_undo(iface_(n_("Photo Peel Clear All Painted")))
            return (True, "info", rpt_(n_("Cleared {count} painted faces on '{name}'."), count=res["faces_updated"], name=obj.name), "")
        if action == "build_atlas":
            out_dir = pal.resolve_project_output_dir("Exports/PBR/Atlas", custom_path=p.get("output_dir", ""))
            want_bake = bool(p.get("bake_to_mesh", False))
            if want_bake and obj is None:
                return (False, "warn", rpt_(n_("Select a mesh object to bake the PBR Atlas, or turn off Bake onto Active Mesh.")), "")
            req = {
                "operation": "BUILD_ATLAS",
                "atlas_resolution": int(p.get("atlas_resolution", 2048)),
                "power_of_two": bool(p.get("power_of_two", True)),
                "padding": int(p.get("padding", 8)),
                "allow_rotate": bool(p.get("allow_rotate", True)),
                "output_dir": out_dir,
                "bake_to_mesh": want_bake,
            }
            if want_bake and obj is not None:
                req["target_object"] = obj.name
            res = peel_ops.apply_photo_peel_ops(ctx, {"kind": "photo_peel_ops", "parameters": req})
            card_ctx.push_undo(iface_(n_("Photo Peel Build Atlas")))
            pl = res["plan"]
            file_count = len(res.get("files") or {})
            warn_body = " ".join(res.get("warnings") or ())
            return (
                True, "success",
                rpt_(n_("Packed {w}×{h} PBR Atlas ({count} files) to {path}."), w=pl["width"], h=pl["height"], count=file_count, path=out_dir),
                warn_body,
            )
        if action == "ai_clean_swatch":
            pal_data = peel_ops.load_palette(ctx.scene)
            sw_nm = str(p.get("swatch_name") or pal_data.get("active_swatch") or "").strip()
            if not sw_nm or sw_nm not in pal_data["swatches"]:
                return (False, "warn", rpt_(n_("Extract a swatch first before running AI Clean Surface.")), "")
            plan = ai_enhance.prepare_ai_clean_plan(sw_nm, confirm_billing=False, include_private=True)
            if not plan.get("ok"):
                return (False, "warn", str(plan.get("message") or ""), "")
            return (True, "info", "", "", {"pending_plan": plan})
        if action == "ai_clean_confirm":
            res = peel_ops.apply_photo_peel_ops(ctx, {"kind": "photo_peel_ops", "parameters": {
                "operation": "AI_CLEAN_SWATCH",
                "swatch_name": str(p.get("swatch_name") or ""),
                "connection_id": str(p.get("connection_id") or ""),
                "model_id": str(p.get("model_id") or ""),
                "confirm_billing": True,
                "_ui_confirmed": True,
                "_binding_scope": p.get("_binding_scope"),
            }})
            if not res.get("ok"):
                return (False, "warn", str(res.get("message") or ""), "")
            return (True, "success", str(res.get("message") or rpt_(n_("Started AI Clean Surface."))), "")
    except (RefusalError, OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
        return (False, "warn", str(exc), "")
    return None
