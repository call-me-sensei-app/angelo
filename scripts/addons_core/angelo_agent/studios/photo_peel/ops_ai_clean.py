# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Photo Peel Studio AI Clean Surface runtime dispatcher (human card Media Studio + safe agent handoff)."""

import os
from pathlib import Path
import tempfile

import bpy

from ...image_to_pbr_filters import encode_png_rgba
from ...refusal_codes import RefusalError
from ...v300_path_guard import require_write_path, safe_filename
from . import ai_enhance


def _resolve_asset_image_path(lib, asset_id, rec):
    """Resolve the generated image path from a real Media Studio ``StudioLibrary`` record."""
    if not isinstance(rec, dict):
        return ""
    for key in ("path", "file", "filepath"):
        p = rec.get(key)
        if p and os.path.isfile(str(p)):
            return str(p)
    files = rec.get("files")
    if isinstance(files, (list, tuple)) and files:
        cand = str(files[0])
        if os.path.isfile(cand):
            return cand
        root = getattr(lib, "root", None) or getattr(lib, "directory", None)
        if root is not None:
            joined = os.path.join(str(root), cand)
            if os.path.isfile(joined):
                return joined
    try:
        from ... import studio_assets
        root = getattr(lib, "root", None) or getattr(lib, "directory", None)
        if root is not None:
            item = studio_assets.item(Path(root), rec, getattr(lib, "folders", {}))
            if item and item.get("files") and os.path.isfile(str(item["files"][0])):
                return str(item["files"][0])
    except Exception:  # noqa: BLE001
        pass
    return ""


def _apply_cleaned_result(swatch_name, img_path, scene):
    """Rebuild ``swatch_name``'s 5 PBR maps from a finished AI-cleaned image."""
    if not img_path or not os.path.isfile(str(img_path)) or scene is None:
        return None
    from .ops import apply_photo_peel_ops, load_palette
    pal = load_palette(scene)
    prev = pal["swatches"].get(swatch_name) or {}
    with bpy.context.temp_override(scene=scene):
        return apply_photo_peel_ops(bpy.context, {
            "kind": "photo_peel_ops",
            "parameters": {
                "operation": "EXTRACT_SWATCH",
                "swatch_name": swatch_name,
                "filepath": str(img_path),
                "resolution": int(max(prev.get("width", 1024), prev.get("height", 1024))),
                "seamless_mode": prev.get("seamless_mode", "STITCH"),
                "surface_type": prev.get("surface_type", "AUTO"),
                "normal_format": prev.get("normal_format", "OPENGL"),
            },
        })


def _register_clean_completion_watcher(asset_id, scene_name, swatch_name):
    """Watch an active Media Studio IMAGE job and auto-apply its finished image back onto the swatch."""
    if not asset_id or not hasattr(bpy.app, "timers"):
        return

    state = {"ticks": 0}

    def _poll():
        state["ticks"] += 1
        if state["ticks"] > 600:  # ~5 min safety ceiling
            return None
        try:
            from ... import studio
            lib = studio.library()
            assets = getattr(lib, "assets", None)
            if isinstance(assets, dict):
                rec = assets.get(asset_id)
            elif hasattr(lib, "find"):
                rec = lib.find(asset_id)
            else:
                rec = next((a for a in (assets or ()) if isinstance(a, dict) and a.get("id") == asset_id), None)
            if not isinstance(rec, dict):
                return None
            st = str(rec.get("status") or "").upper()
            if st in {"FAILED", "ERROR", "CANCELLED"}:
                return None
            if st not in {"DONE", "COMPLETED", "READY"}:
                return 0.5
            img_path = _resolve_asset_image_path(lib, asset_id, rec)
            if img_path:
                _apply_cleaned_result(swatch_name, img_path, bpy.data.scenes.get(scene_name))
            return None
        except Exception:  # noqa: BLE001
            return None

    try:
        bpy.app.timers.register(_poll, first_interval=1.0)
    except Exception:  # noqa: BLE001
        pass


def run_ai_clean_swatch(context, params, *, load_palette_fn, read_swatch_maps_fn):
    """Execute optional AI Clean Surface with strict Media Studio billing & grant_guard safety."""
    scene = getattr(context, "scene", None) or bpy.context.scene
    palette = load_palette_fn(scene)
    sw_name = str(params.get("swatch_name") or palette.get("active_swatch") or "").strip()
    if not sw_name or sw_name not in palette["swatches"]:
        raise RefusalError(
            "AI_CLEAN_SWATCH requires an extracted swatch_name in the Photo Peel palette",
            code="VALIDATION",
        )

    plan = ai_enhance.prepare_ai_clean_plan(
        sw_name,
        prompt=str(params.get("prompt") or ""),
        connection_id=str(params.get("connection_id") or ""),
        model_id=str(params.get("model_id") or ""),
        confirm_billing=bool(params.get("confirm_billing", False)),
        include_private=True,
    )
    if not plan["ok"] or plan.get("status") == "NEEDS_CONFIRMATION":
        # Strip private keys before returning structured response
        return {k: v for k, v in plan.items() if not str(k).startswith("_")}

    sw = palette["swatches"][sw_name]
    maps = read_swatch_maps_fn(sw)
    if "BASE_COLOR" not in maps:
        raise RefusalError(f"Swatch '{sw_name}' has no Base Color image to clean", code="STALE_DEPENDENCY")

    chosen = plan["chosen"]
    model_entry = chosen.get("_model_entry") or chosen
    is_human_card = bool(getattr(context, "is_live_card", False)) and bool(params.get("_ui_confirmed", False))

    if not is_human_card:
        # Agent path (angelo_scene_program): grant_guard forbids direct billing from scene programs.
        # Export a reference PNG cleanly and return exact consented angelo_studio_generate arguments!
        safe_stem = safe_filename(sw_name, fallback="swatch", max_len=32)
        out_dir = str(params.get("output_dir") or "").strip()
        if out_dir:
            ref_dir = require_write_path(out_dir, forbid_symlinks=True)
            ref_dir.mkdir(parents=True, exist_ok=True)
            ref_path = ref_dir / f"{safe_stem}_ai_clean_ref.png"
        else:
            fd, tmp_name = tempfile.mkstemp(prefix=f"angelo_peel_{safe_stem}_", suffix=".png")
            os.close(fd)
            ref_path = Path(tmp_name)
        ref_path.write_bytes(encode_png_rgba(maps["BASE_COLOR"], flip_y=True))
        return {
            "ok": True,
            "operation": "AI_CLEAN_SWATCH",
            "status": "READY_FOR_MEDIA_STUDIO",
            "swatch_name": sw_name,
            "reference_filepath": str(ref_path),
            "model": chosen["name"],
            "model_id": chosen["id"],
            "connection_id": chosen["connection"],
            "account": chosen["account"],
            "estimated_price_usd": chosen.get("price_usd"),
            "prompt": plan["prompt"],
            "next_step": (
                "Call angelo_studio_generate (consented Media Studio tool) with connection_id, model, prompt, "
                "and reference_filepath, then re-extract the cleaned output with photo_peel_ops EXTRACT_SWATCH."
            ),
            "studio_generate_args": {
                "connection_id": chosen["connection"],
                "model": chosen["id"],
                "prompt": plan["prompt"],
                "reference_filepath": str(ref_path),
            },
        }

    # Human artist confirmed click in Image to PBR card -> dispatch real Media Studio job via photo_drop pattern!
    fd, tmp_png = tempfile.mkstemp(prefix="angelo_peel_clean_", suffix=".png")
    os.close(fd)
    try:
        Path(tmp_png).write_bytes(encode_png_rgba(maps["BASE_COLOR"], flip_y=True))
        from ... import flow_prices, studio, studio_agent, studio_ops
        from ...studio_generation import validate_generation

        scope = params.get("_binding_scope")
        if not scope:
            scope = studio_ops.binding_scope(model_entry)
        studio.library()
        # import_images copies into Media Studio's persistent reference library so unlinking tmp_png is safe!
        references = studio._references.import_images([tmp_png], [])
        mode = model_entry.get("mode") or "IMAGE"
        options = studio_agent.generation_options(mode, model_entry["id"], {"aspect": "1:1"})
        validate_generation(mode, model_entry["id"], plan["prompt"], options, references)
        price = flow_prices.estimate(mode, model_entry["id"], options, len(references))
        asset = studio_ops.start_job(
            "IMAGE", plan["prompt"], model_entry, "", options, references, scope=scope, price=price,
        )
        asset_id = asset.get("id") if isinstance(asset, dict) else getattr(asset, "id", None)
        _register_clean_completion_watcher(asset_id, scene.name if scene else "", sw_name)
        return {
            "ok": True,
            "operation": "AI_CLEAN_SWATCH",
            "status": "STARTED",
            "swatch_name": sw_name,
            "asset_id": asset_id,
            "model": chosen["name"],
            "account": chosen["account"],
            "estimated_price_usd": price,
            "message": f"AI Clean Surface started with {chosen['name']} ({chosen['account']}). Swatch updates automatically when done.",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "operation": "AI_CLEAN_SWATCH",
            "code": "INTERNAL_ERROR",
            "swatch_name": sw_name,
            "message": f"Could not start AI Clean job ({exc}). Continue with Local Mode or open Media Studio directly.",
        }
    finally:
        try:
            os.unlink(tmp_png)
        except OSError:
            pass
