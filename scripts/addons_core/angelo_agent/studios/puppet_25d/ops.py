# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender dispatch for ``puppet_25d_ops`` (2.5D Layered Puppet, Hybrid Head & 2D-Look Camera Cheats)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time

import numpy as np

from ...refusal_codes import RefusalError
from ...studio_command_palette import resolve_project_output_dir
from ...v300_path_guard import require_write_path, safe_filename
from .._shared.image_io import read_bpy_image_rgba, save_rgba_float
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .psd_codec import write_psd
from .rig_builder import (
    PUPPET_LAYER_PROP,
    PUPPET_META_PROP,
    attach_puppet_head_to_body,
    build_puppet_25d_scene,
    resolve_puppet_layer_stack,
)
from .spec import PUPPET_25D_SCHEMA
from .view_cheat_math import generate_engine_view_cheat_scripts
from .view_cheat_ops import (
    FLATTEN_PROP,
    STRENGTH_PROP,
    VIEW_CHEAT_META_PROP,
    bake_turn_preview,
    inspect_puppet_or_cheat,
    remove_puppet_or_cheat,
    resolve_puppet_root,
    set_puppet_or_cheat_params,
    setup_3d_view_cheat,
)


def _strip_quotes(val: str | None) -> str:
    s = str(val or "").strip()
    if len(s) >= 2 and ((s[0] == s[-1] == '"') or (s[0] == s[-1] == "'")):
        return s[1:-1].strip()
    return s


def _resolve_target(context, p: dict, *, allow_active: bool = True, strict_explicit: bool = True):
    """Resolve explicit ``target_object`` or ``puppet_name`` (never ``scn:``), else active object if allowed."""
    scene = context.scene
    explicit = p.get("target_object")
    if explicit and str(explicit).startswith("scn:"):
        explicit = None
    if explicit:
        obj = scene.objects.get(str(explicit))
        if obj is None and strict_explicit:
            raise LookupError(f"Object {explicit!r} not found in scene")
        return resolve_puppet_root(scene, obj)
    if p.get("puppet_name"):
        obj = scene.objects.get(str(p["puppet_name"]))
        if obj is not None:
            return resolve_puppet_root(scene, obj)
    if not allow_active:
        return None
    act = getattr(context, "active_object", None)
    if act is None and getattr(context, "view_layer", None) is not None:
        act = getattr(context.view_layer.objects, "active", None)
    return resolve_puppet_root(scene, act)


def _safe_default_output_dir(subdir: str, custom_path: str | None = None) -> Path:
    """Resolve explicit or default project export folder through ``require_write_path(..., forbid_symlinks=True)``."""
    raw = _strip_quotes(custom_path)
    if raw:
        return require_write_path(raw, forbid_symlinks=True)
    default_str = resolve_project_output_dir(subdir=subdir)
    return require_write_path(default_str, forbid_symlinks=True)


def _extract_layers_from_puppet(scene, arm_obj):
    import bpy

    meta = json.loads(arm_obj[PUPPET_META_PROP])
    cw, ch = int(meta["canvas"][0]), int(meta["canvas"][1])
    out = []
    for nm in meta.get("layer_objects", []):
        obj = scene.objects.get(nm)
        if obj is None or PUPPET_LAYER_PROP not in obj:
            continue
        lmeta = json.loads(obj[PUPPET_LAYER_PROP])
        img = bpy.data.images.get(str(lmeta.get("image") or ""))
        if img is None:
            continue
        rgba_f = read_bpy_image_rgba(img, max_dim=4096)
        u8 = np.clip(np.round(rgba_f[::-1] * 255.0), 0, 255).astype(np.uint8)
        out.append({
            "name": str(lmeta.get("name") or lmeta.get("role") or obj.name),
            "rgba_u8": u8,
            "opacity": float(lmeta.get("opacity", 1.0)),
            "visible": not bool(obj.hide_viewport),
        })
    return cw, ch, out


def _write_text_atomic(path: Path, text: str, *, overwrite: bool = False):
    if path.is_symlink():
        raise ValueError(f"Refusing to write through symlink: {path}")
    if path.exists() and not overwrite:
        raise FileExistsError(f"Refusing to overwrite existing file without overwrite=True: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".angelo_txt_", suffix=path.suffix, dir=str(path.parent))
    tmp_p = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        if sys.platform != "win32":
            try:
                os.chmod(str(tmp_p), 0o644)
            except OSError:
                pass
        for attempt in range(4):
            try:
                os.replace(str(tmp_p), str(path))
                return
            except PermissionError:
                if sys.platform != "win32" or attempt == 3:
                    raise
                time.sleep(0.03 * (attempt + 1))
    except Exception:
        if tmp_p.exists():
            tmp_p.unlink(missing_ok=True)
        raise


def _next_op(scene_target, parameters: dict) -> dict:
    """Emit a schema-valid follow-up ``angelo_scene_program`` operation payload."""
    return {"kind": "puppet_25d_ops", "target": scene_target, "parameters": parameters}


def apply_puppet_25d_ops(context, operation):
    """Execute ``puppet_25d_ops`` live and return a v1 measured receipt."""
    t0 = time.perf_counter()
    p = dict(operation.get("parameters") or {})
    op_target = operation.get("target")
    # Never copy scene handles (scn:...) into target_object!
    if op_target and not str(op_target).startswith("scn:") and not p.get("target_object"):
        p["target_object"] = op_target
    for pk in ("image_path", "psd_path", "layers_dir", "output_dir", "output_path"):
        if p.get(pk):
            p[pk] = _strip_quotes(p[pk])
    op = str(p.get("operation") or "INSPECT").upper()

    bad = validate_allowed_keys(p, PUPPET_25D_SCHEMA["properties"].keys(), "puppet_25d_ops", op)
    if bad is not None:
        return bad

    try:
        if op == "INSPECT":
            has_filter = bool(p.get("target_object") or p.get("puppet_name"))
            target = _resolve_target(context, p, allow_active=False, strict_explicit=True) if has_filter else None
            measured = inspect_puppet_or_cheat(context, target)
            return make_measured_receipt(
                "puppet_25d_ops", op, measured=measured, scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "DECOMPOSE_IMAGE":
            stack = resolve_puppet_layer_stack(p)
            out_dir = _safe_default_output_dir("Exports/Puppet25D_Layers", p.get("output_dir"))
            out_dir.mkdir(parents=True, exist_ok=True)
            overwrite = bool(p.get("overwrite", False))
            manifest_layers, artifacts = [], []
            for idx, lyr in enumerate(stack["layers"]):
                fname = f"{idx:02d}_{safe_filename(lyr['name'])}.png"
                fp = out_dir / fname
                rgba_f = np.ascontiguousarray(lyr["rgba_u8"][::-1], dtype=np.float32) / 255.0
                save_rgba_float(fp, rgba_f, colorspace="sRGB", use_exr=False, overwrite=overwrite)
                manifest_layers.append({
                    "name": lyr["name"], "role": lyr["role"], "file": fname,
                    "z_index": int(lyr["z_index"]), "parallax": float(lyr["parallax"]),
                    "clip_to": lyr.get("clip_to"), "opacity": float(lyr.get("opacity", 1.0)),
                    "visible": bool(lyr.get("visible", True)),
                })
                artifacts.append(str(fp))
            mf_path = out_dir / "puppet_layers.json"
            _write_text_atomic(mf_path, json.dumps({
                "schema": "angelo_puppet_layers_v1", "width": stack["width"], "height": stack["height"],
                "source": stack.get("source"), "layers": manifest_layers,
            }, indent=2), overwrite=overwrite)
            artifacts.append(str(mf_path))

            psd_info = None
            if bool(p.get("also_export_psd", False)) or p.get("output_path"):
                if p.get("output_path"):
                    if not str(p["output_path"]).lower().endswith(".psd"):
                        raise ValueError("DECOMPOSE_IMAGE output_path must end with .psd")
                    psd_p = require_write_path(p["output_path"], forbid_symlinks=True)
                else:
                    psd_p = require_write_path(str(out_dir / "puppet_layers.psd"), forbid_symlinks=True)
                psd_info = write_psd(psd_p, stack["width"], stack["height"], stack["layers"], overwrite=overwrite)
                artifacts.append(psd_info["path"])

            return make_measured_receipt(
                "puppet_25d_ops", op,
                measured={
                    "output_dir": str(out_dir), "width": stack["width"], "height": stack["height"],
                    "layer_count": len(manifest_layers), "layer_names": [l["name"] for l in manifest_layers],
                    "manifest_path": str(mf_path), "psd": psd_info,
                    "confidence": stack.get("confidence"), "warnings": stack.get("warnings", []),
                },
                artifacts=artifacts, scene_changed=False, undo_steps=0,
                external_effects=[f"write_dir:{out_dir}"],
                next_ops=[_next_op(op_target, {"operation": "BUILD_PUPPET", "layers_dir": str(out_dir)})],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "BUILD_PUPPET":
            res = build_puppet_25d_scene(context, p)
            changed = [{"handle": res["armature"]}] + [{"handle": n} for n in res["layer_objects"]]
            for hk in ("shadow_proxy", "head_pivot", "cam_ref"):
                if res.get(hk):
                    changed.append({"handle": res[hk]})
            return make_measured_receipt(
                "puppet_25d_ops", op, measured=res, changed=changed,
                next_ops=[
                    _next_op(op_target, {"operation": "BAKE_TURN_PREVIEW", "target_object": res["armature"]}),
                    _next_op(op_target, {"operation": "EXPORT_PSD", "target_object": res["armature"]}),
                ],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "ATTACH_TO_BODY":
            res = attach_puppet_head_to_body(context, p)
            changed = [{"handle": res["puppet_armature"]}]
            if res.get("neck_collar"):
                changed.append({"handle": res["neck_collar"]})
            return make_measured_receipt(
                "puppet_25d_ops", op, measured=res, changed=changed,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "SETUP_3D_VIEW_CHEAT":
            target = _resolve_target(context, p, allow_active=True, strict_explicit=True)
            if target is None or target.type != "MESH":
                return make_error_receipt(
                    "puppet_25d_ops", "MISSING_MESH",
                    "SETUP_3D_VIEW_CHEAT requires a selected or specified 3D head mesh (target_object)",
                    field="target_object",
                )
            res = setup_3d_view_cheat(context, target, p)
            changed = [{"handle": target.name}]
            for hk in ("head_pivot", "cam_ref"):
                if res.get(hk):
                    changed.append({"handle": res[hk]})
            return make_measured_receipt(
                "puppet_25d_ops", op, measured=res, changed=changed,
                next_ops=[
                    _next_op(op_target, {"operation": "EXPORT_ENGINE_SCRIPTS", "target_object": target.name}),
                    _next_op(op_target, {"operation": "BAKE_TURN_PREVIEW", "target_object": target.name, "preview_mode": "ORBIT_360"}),
                ],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "SET_PARAMS":
            target = _resolve_target(context, p, allow_active=True, strict_explicit=True)
            res = set_puppet_or_cheat_params(context, target, p)
            return make_measured_receipt(
                "puppet_25d_ops", op, measured=res, changed=[{"handle": res["target"]}],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "BAKE_TURN_PREVIEW":
            target = _resolve_target(context, p, allow_active=True, strict_explicit=True)
            res = bake_turn_preview(context, target, p)
            ch_handle = res.get("preview_camera") or (target.name if target is not None else None)
            return make_measured_receipt(
                "puppet_25d_ops", op, measured=res,
                changed=[{"handle": ch_handle}] if ch_handle else [],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "EXPORT_PSD":
            target = _resolve_target(context, p, allow_active=True, strict_explicit=True)
            has_explicit_src = any(p.get(k) for k in ("psd_path", "image_path", "layers_dir", "layers"))
            if target is not None and PUPPET_META_PROP in target and not has_explicit_src:
                cw, ch, lyrs = _extract_layers_from_puppet(context.scene, target)
            elif p.get("target_object") and (target is None or PUPPET_META_PROP not in target):
                raise LookupError(f"2.5D Puppet {p['target_object']!r} not found for EXPORT_PSD")
            else:
                stack = resolve_puppet_layer_stack(p)
                cw, ch, lyrs = stack["width"], stack["height"], stack["layers"]
            if p.get("output_path"):
                if not str(p["output_path"]).lower().endswith(".psd"):
                    raise ValueError("EXPORT_PSD output_path must end with .psd")
                psd_p = require_write_path(p["output_path"], forbid_symlinks=True)
            else:
                out_dir = _safe_default_output_dir("Exports/Puppet25D")
                stem = safe_filename(
                    target.name if (target is not None and PUPPET_META_PROP in target)
                    else str(p.get("puppet_name") or "Angelo_Puppet25D")
                )
                psd_p = require_write_path(str(out_dir / f"{stem}.psd"), forbid_symlinks=True)
            info = write_psd(psd_p, cw, ch, lyrs, overwrite=bool(p.get("overwrite", False)))
            return make_measured_receipt(
                "puppet_25d_ops", op, measured=info, artifacts=[info["path"]],
                scene_changed=False, undo_steps=0, external_effects=[f"write_file:{info['path']}"],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "EXPORT_ENGINE_SCRIPTS":
            target = _resolve_target(context, p, allow_active=True, strict_explicit=True)
            rig_name = target.name if target is not None else str(p.get("puppet_name") or "AnimeHead")
            stored_str = float(target.get(STRENGTH_PROP, 1.0)) if (target is not None and VIEW_CHEAT_META_PROP in target) else 1.0
            stored_fl = float(target.get(FLATTEN_PROP, 0.12)) if (target is not None and VIEW_CHEAT_META_PROP in target) else 0.12
            strength = float(p["strength"]) if p.get("strength") is not None else stored_str
            flatten = float(p["depth_flatten"]) if p.get("depth_flatten") is not None else stored_fl
            scripts = generate_engine_view_cheat_scripts(rig_name, strength=strength, depth_flatten=flatten)
            out_dir = _safe_default_output_dir("Exports/Angelo2DViewCheat", p.get("output_dir"))
            overwrite = bool(p.get("overwrite", False))
            # Pre-check all targets before writing any file so multi-file exports stay atomic on conflict!
            for fname in scripts:
                fp = out_dir / fname
                if fp.is_symlink():
                    raise ValueError(f"Refusing to write through symlink: {fp}")
                if fp.exists() and not overwrite:
                    raise FileExistsError(f"Refusing to overwrite existing file without overwrite=True: {fp}")
            written = []
            for fname, content in scripts.items():
                fp = out_dir / fname
                _write_text_atomic(fp, content, overwrite=overwrite)
                written.append(str(fp))
            return make_measured_receipt(
                "puppet_25d_ops", op,
                measured={"output_dir": str(out_dir), "rig_name": rig_name, "files": written, "engines": ["Unity", "Godot", "Three.js", "Unreal"]},
                artifacts=written, scene_changed=False, undo_steps=0,
                external_effects=[f"write_dir:{out_dir}"],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if op == "REMOVE":
            target = _resolve_target(context, p, allow_active=True, strict_explicit=True)
            res = remove_puppet_or_cheat(context, target)
            changed = [{"handle": res["target"]}] if res.get("target") else []
            return make_measured_receipt(
                "puppet_25d_ops", op, measured=res, changed=changed,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        return make_error_receipt("puppet_25d_ops", "UNSUPPORTED_OP", f"Unknown puppet_25d_ops operation: {op}", field="operation")
    except RefusalError as err:
        return make_error_receipt("puppet_25d_ops", err.code, str(err))
    except LookupError as err:
        return make_error_receipt("puppet_25d_ops", "NOT_FOUND", str(err))
    except (ValueError, FileExistsError, FileNotFoundError, KeyError) as err:
        return make_error_receipt("puppet_25d_ops", "VALIDATION", str(err))
    except Exception as err:
        return make_error_receipt("puppet_25d_ops", "EXECUTION_ERROR", str(err))
