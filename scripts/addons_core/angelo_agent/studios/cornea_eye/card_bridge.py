# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character Studio corner-card bridge for the 6th tab ``eyes`` (Cornea & Eyes; NOT a ``*_card.py``)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from ... import char_studio_card as card_mod
from ...ui_text import iface_, n_
from .ops import apply_cornea_eye_ops
from .spec import EYE_RUNTIME_TARGETS

EYE_ACTIONS = frozenset({
    "eye_build_pair",
    "eye_upgrade",
    "eye_apply",
    "eye_detect",
    "eye_bind_iris",
    "eye_bake_fallback",
    "eye_export_runtime",
    "eye_restore",
})

_MSG_BUILT = n_("Created Cornea Eye pair")
_MSG_UPGRADED = n_("Upgraded eyes on {name}")
_MSG_APPLIED = n_("Updated Cornea Eye ({preset})")
_MSG_DETECTED = n_("Detected {topo} ({count} eyes, frame={frame})")
_MSG_DETECT_NONE = n_("No character eye geometry detected")
_MSG_DETECT_HINT = n_("Use Build Eye Pair or select a head/eyeball mesh")
_MSG_BOUND_IRIS = n_("Bound iris image {image}")
_MSG_NO_IRIS_IMG = n_("No portrait or iris image loaded yet")
_MSG_BAKED = n_("Baked portable eye fallback")
_MSG_EXPORTED_DISK = n_("Exported {count} MIT shader files")
_MSG_EXPORTED_PREVIEW = n_("Previewed {count} MIT shader files (save .blend to write to disk)")
_MSG_RESTORED = n_("Restored original eye slots")
_MSG_FAIL_BUILD = n_("Cornea Eye pair build failed")
_MSG_FAIL_UPGRADE = n_("Cornea Eye upgrade failed")
_MSG_FAIL_APPLY = n_("Cornea Eye update failed")
_MSG_FAIL_DETECT = n_("Eye detection failed")
_MSG_FAIL_BIND = n_("Iris image binding failed")
_MSG_FAIL_BAKE = n_("Fallback PBR bake failed")
_MSG_FAIL_EXPORT = n_("Runtime shader export failed")
_MSG_FAIL_RESTORE = n_("Eye restore failed")
_MSG_UNKNOWN = n_("Unknown eye action: {action}")
_UNDO_BUILD = n_("Build Cornea Eye Pair")
_UNDO_UPGRADE = n_("Upgrade Cornea Eyes")
_UNDO_APPLY = n_("Update Cornea Eye Shader")
_UNDO_BIND = n_("Bind Cornea Iris Image")
_UNDO_BAKE = n_("Bake Eye Fallback PBR")
_UNDO_RESTORE = n_("Restore Cornea Eyes")


def _find_portrait_or_iris_image():
    import bpy

    for img in bpy.data.images:
        if "angelo_iris_pupil_r" in img:
            return img
    for img in bpy.data.images:
        if "iris" in img.name.lower() and img.size[0] > 0:
            return img
    return None


def _resolve_runtime_targets(raw_target: str) -> list[str]:
    tok = str(raw_target or "ALL").upper()
    if tok == "ALL" or tok not in EYE_RUNTIME_TARGETS:
        return list(EYE_RUNTIME_TARGETS)
    return [tok]


def apply_eye_card_action(action, scene, layer, obj, _body, p, undo_push):
    """Dispatch a Character Studio ``eyes`` tab button into ``cornea_eye_ops``."""
    import bpy

    ctx = SimpleNamespace(scene=scene, view_layer=layer, active_object=obj, is_live_card=True)
    common = {
        "preset": str(p.get("eye_preset", "HUMAN_BLUE")),
        "pupil_shape": str(p.get("eye_pupil_shape", "ROUND")),
        "pupil_dilation": float(p.get("eye_pupil", 0.33)),
        "ior": float(p.get("eye_ior", 1.376)),
        "bowl_curvature": float(p.get("eye_bowl", 0.58)),
        "caustic_strength": float(p.get("eye_caustic", 1.35)),
        "eyeshine_strength": float(p.get("eye_retro", 0.15)),
        "sclera_redness": float(p.get("eye_redness", 0.20)),
        "shader_profile": str(p.get("eye_profile", "PHYSICAL")),
    }
    if obj is not None:
        common["target_object"] = obj.name

    if action == "eye_build_pair":
        rec = apply_cornea_eye_ops(ctx, {"kind": "cornea_eye_ops", "parameters": {"operation": "BUILD_PAIR", **common}})
        if not rec.get("ok"):
            return False, card_mod.ERROR_KIND, rec.get("message") or rec.get("error") or iface_(_MSG_FAIL_BUILD), ""
        undo_push(iface_(_UNDO_BUILD))
        m = rec.get("measured") or {}
        return True, card_mod.INFO_KIND, iface_(_MSG_BUILT), ", ".join(m.get("eye_objects") or ())

    if action == "eye_upgrade":
        rec = apply_cornea_eye_ops(ctx, {"kind": "cornea_eye_ops", "parameters": {"operation": "UPGRADE", **common}})
        if not rec.get("ok"):
            return False, card_mod.ERROR_KIND, rec.get("message") or rec.get("error") or iface_(_MSG_FAIL_UPGRADE), ""
        undo_push(iface_(_UNDO_UPGRADE))
        m = rec.get("measured") or {}
        return (
            True, card_mod.INFO_KIND,
            iface_(_MSG_UPGRADED, name=", ".join(m.get("upgraded_objects") or ())),
            f"{m.get('topology', '')} ({m.get('frame', '')})",
        )

    if action == "eye_apply":
        rec = apply_cornea_eye_ops(ctx, {"kind": "cornea_eye_ops", "parameters": {"operation": "APPLY_MATERIAL", **common}})
        if not rec.get("ok"):
            return False, card_mod.ERROR_KIND, rec.get("message") or rec.get("error") or iface_(_MSG_FAIL_APPLY), ""
        undo_push(iface_(_UNDO_APPLY))
        m = rec.get("measured") or {}
        return True, card_mod.INFO_KIND, iface_(_MSG_APPLIED, preset=m.get("preset", "")), str(m.get("material", ""))

    if action == "eye_detect":
        params = {"operation": "DETECT"}
        if obj is not None:
            params["target_object"] = obj.name
        rec = apply_cornea_eye_ops(ctx, {"kind": "cornea_eye_ops", "parameters": params})
        if not rec.get("ok"):
            return False, card_mod.ERROR_KIND, rec.get("message") or rec.get("error") or iface_(_MSG_FAIL_DETECT), ""
        m = rec.get("measured") or {}
        if not m.get("found"):
            return True, card_mod.INFO_KIND, iface_(_MSG_DETECT_NONE), iface_(_MSG_DETECT_HINT)
        return (
            True, card_mod.INFO_KIND,
            iface_(_MSG_DETECTED, topo=m.get("topology", ""), count=m.get("eye_count", 0), frame=m.get("recommended_frame", "UV")),
            str(m.get("next", "")),
        )

    if action == "eye_bind_iris":
        img = _find_portrait_or_iris_image()
        if img is None:
            return False, card_mod.ERROR_KIND, iface_(_MSG_NO_IRIS_IMG), ""
        bind_params = {"operation": "SET_IRIS_IMAGE", "iris_image": img.name}
        if obj is not None:
            bind_params["target_object"] = obj.name
        rec = apply_cornea_eye_ops(ctx, {"kind": "cornea_eye_ops", "parameters": bind_params})
        if not rec.get("ok"):
            return False, card_mod.ERROR_KIND, rec.get("message") or rec.get("error") or iface_(_MSG_FAIL_BIND), ""
        undo_push(iface_(_UNDO_BIND))
        m = rec.get("measured") or {}
        return True, card_mod.INFO_KIND, iface_(_MSG_BOUND_IRIS, image=m.get("image", img.name)), ", ".join(m.get("materials") or ())

    if action == "eye_bake_fallback":
        rec = apply_cornea_eye_ops(ctx, {"kind": "cornea_eye_ops", "parameters": {
            "operation": "BAKE_FALLBACK", "target_object": obj.name if obj else None, "bake_size": 512,
        }})
        if not rec.get("ok"):
            return False, card_mod.ERROR_KIND, rec.get("message") or rec.get("error") or iface_(_MSG_FAIL_BAKE), ""
        undo_push(iface_(_UNDO_BAKE))
        m = rec.get("measured") or {}
        return True, card_mod.INFO_KIND, iface_(_MSG_BAKED), str(m.get("fallback_material", ""))

    if action == "eye_export_runtime":
        targets = _resolve_runtime_targets(p.get("eye_runtime_target", "ALL"))
        tier = str(p.get("eye_runtime_tier", "DESKTOP")).upper()
        blend_fp = getattr(bpy.data, "filepath", "") or ""
        export_params = {
            "operation": "EXPORT_RUNTIME",
            "targets": targets,
            "tier": tier,
            **common,
        }
        if blend_fp:
            out_dir = str(Path(blend_fp).resolve().parent / "angelo_cornea_eye_export")
            export_params["dry_run"] = False
            export_params["output_dir"] = out_dir
            rec = apply_cornea_eye_ops(ctx, {"kind": "cornea_eye_ops", "parameters": export_params})
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, rec.get("message") or rec.get("error") or iface_(_MSG_FAIL_EXPORT), ""
            m = rec.get("measured") or {}
            return True, card_mod.INFO_KIND, iface_(_MSG_EXPORTED_DISK, count=m.get("file_count", 0)), str(m.get("output_dir", out_dir))
        export_params["dry_run"] = True
        rec = apply_cornea_eye_ops(ctx, {"kind": "cornea_eye_ops", "parameters": export_params})
        if not rec.get("ok"):
            return False, card_mod.ERROR_KIND, rec.get("message") or rec.get("error") or iface_(_MSG_FAIL_EXPORT), ""
        m = rec.get("measured") or {}
        return True, card_mod.INFO_KIND, iface_(_MSG_EXPORTED_PREVIEW, count=m.get("file_count", 0)), ", ".join(m.get("targets") or ())

    if action == "eye_restore":
        rec = apply_cornea_eye_ops(ctx, {"kind": "cornea_eye_ops", "parameters": {
            "operation": "RESTORE", "target_object": obj.name if obj else None,
        }})
        if not rec.get("ok"):
            return False, card_mod.ERROR_KIND, rec.get("message") or rec.get("error") or iface_(_MSG_FAIL_RESTORE), ""
        undo_push(iface_(_UNDO_RESTORE))
        m = rec.get("measured") or {}
        return True, card_mod.INFO_KIND, iface_(_MSG_RESTORED), ", ".join(m.get("restored_objects") or ())

    return False, card_mod.ERROR_KIND, iface_(_MSG_UNKNOWN, action=action), ""


__all__ = ("EYE_ACTIONS", "apply_eye_card_action")
