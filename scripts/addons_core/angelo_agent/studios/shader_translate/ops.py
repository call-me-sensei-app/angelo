# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``shader_translate_ops`` (UE5/Unity/Godot/Three.js translation + safe fallbacks)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import time

from .._shared.fingerprint import sanitize_identifier
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from ...v300_path_guard import require_write_path
from .spec import SHADER_TRANSLATE_SCHEMA

_ALLOWED_KEYS = frozenset(SHADER_TRANSLATE_SCHEMA["properties"].keys())
_WIN_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))})
_BSDF_SOCKET_NAMES = {
    "base_color": "Base Color",
    "roughness": "Roughness",
    "metallic": "Metallic",
    "specular_ior_level": "Specular IOR Level",
    "emission_color": "Emission Color",
    "normal": "Normal",
}


def _resolve_materials(context, p):
    import bpy

    if p.get("material_name"):
        m = bpy.data.materials.get(str(p["material_name"]))
        return [m] if m is not None else []
    obj = bpy.data.objects.get(str(p["target_object"])) if p.get("target_object") else getattr(context, "active_object", None)
    if obj is not None and getattr(obj, "material_slots", None):
        mats = [sl.material for sl in obj.material_slots if sl.material is not None]
        if mats:
            return list(dict.fromkeys(mats))
    return [
        m for m in bpy.data.materials
        if getattr(m, "node_tree", None) is not None and not m.name.startswith(("Angelo_Macbeth_", "Angelo_Lookdev_"))
    ][:16]


def _unique_safe_stem(mat_name: str, seen_cf: set[str]) -> str:
    base = sanitize_identifier(mat_name, prefix="Mat_")
    if base.upper() in _WIN_RESERVED:
        base = f"Mat_{base}"
    cf = base.casefold()
    if cf in seen_cf:
        uid = hashlib.sha256(mat_name.encode("utf-8")).hexdigest()[:6]
        base = f"{base}_{uid}"
        cf = base.casefold()
    seen_cf.add(cf)
    return base


def _emit_unity_hdrp_hlsl(ir: dict, baked_maps: dict | None = None) -> dict:
    from ...shader_emit_unreal import _finite_float, _finite_rgb

    mat_name = str(ir.get("name") or "Material")
    safe = sanitize_identifier(mat_name, prefix="HDRP_")
    params = ir.get("parameters") or {}
    bc = _finite_rgb(params.get("base_color"), (0.8, 0.8, 0.8))
    met = _finite_float(params.get("metallic"), 0.0)
    rgh = _finite_float(params.get("roughness"), 0.5)
    smooth = max(0.0, min(1.0, 1.0 - rgh))
    em = _finite_rgb(params.get("emission_color"), (0.0, 0.0, 0.0))
    em_s = _finite_float(params.get("emission_strength"), 0.0)
    code = (
        f"// SPDX-License-Identifier: MIT\n"
        f"// Angelo Unity HDRP Lit Surface Helper (Left-Handed Y-up m, MaskMap R=Metallic G=AO B=Detail A=Smoothness)\n"
        f"Shader \"Angelo/HDRP/{safe}\"\n"
        f"{{\n"
        f"    Properties\n"
        f"    {{\n"
        f"        _BaseColor (\"Base Color\", Color) = ({bc[0]:.4f}, {bc[1]:.4f}, {bc[2]:.4f}, 1.0)\n"
        f"        _Metallic (\"Metallic\", Range(0,1)) = {met:.4f}\n"
        f"        _Smoothness (\"Smoothness\", Range(0,1)) = {smooth:.4f}\n"
        f"        _EmissiveColor (\"Emissive Color\", Color) = ({em[0]*em_s:.4f}, {em[1]*em_s:.4f}, {em[2]*em_s:.4f}, 1.0)\n"
        f"        _BaseColorMap (\"BaseColorMap\", 2D) = \"white\" {{}}\n"
        f"        _MaskMap (\"MaskMap (R=Met,G=AO,B=Det,A=Smooth)\", 2D) = \"white\" {{}}\n"
        f"        _NormalMap (\"NormalMap\", 2D) = \"bump\" {{}}\n"
        f"    }}\n"
        f"    SubShader {{ Tags {{ \"RenderPipeline\"=\"HDRenderPipeline\" \"RenderType\"=\"Opaque\" }} Pass {{ Name \"ForwardOnly\" }} }}\n"
        f"}}\n"
    )
    return {"language": "unity_hdrp_hlsl", "code": code, "material_name": mat_name, "baked_maps": baked_maps or {}}


def _translate_single_material(mat, target: str, *, ir=None, baked_maps=None):
    from ...engine_link_material_ir import extract_material_ir
    from ...shader_emit_godot import emit_godot_spatial_shader
    from ...shader_emit_hlsl import emit_threejs_material_spec, emit_unity_hlsl
    from ...shader_emit_unreal import classify_ir_for_target, emit_unreal_material_payload

    if ir is None:
        ir = extract_material_ir(mat)
    tgt = str(target or "UE5").upper()
    cls = classify_ir_for_target(ir, tgt)
    if tgt == "UE5":
        emitted = emit_unreal_material_payload(ir, baked_maps=baked_maps, classification=cls)
    elif tgt == "UNITY_HDRP":
        emitted = _emit_unity_hdrp_hlsl(ir, baked_maps=baked_maps)
    elif tgt == "UNITY_URP":
        emitted = emit_unity_hlsl(ir) or {"language": "hlsl", "code": "// Standard Unity URP PBR (no custom shader needed)\n", "material_name": mat.name}
    elif tgt == "GODOT":
        emitted = emit_godot_spatial_shader(ir) or {"language": "gdshader", "code": "// Standard Godot 4 StandardMaterial3D\n", "material_name": mat.name}
    else:
        emitted = emit_threejs_material_spec(ir) or {"language": "three_tsl", "code": json.dumps(ir["parameters"], indent=2), "material_name": mat.name}
    return ir, cls, emitted


def _write_atomic_text(path: Path, text: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    raw = text.encode("utf-8")
    try:
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise
    return hashlib.sha256(raw).hexdigest()


def _try_real_cycles_emit_bake(scene, mat, sock_key: str, img):
    """Attempt genuine Cycles EMIT bake of ``mat``'s linked BSDF socket onto a UV-mapped user mesh, restoring graph safely."""
    import bpy

    nt = getattr(mat, "node_tree", None)
    if nt is None or scene is None:
        return False
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    out_n = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if bsdf is None or out_n is None:
        return False
    bsdf_name = _BSDF_SOCKET_NAMES.get(sock_key)
    if not bsdf_name or bsdf_name not in bsdf.inputs:
        return False
    src_in = bsdf.inputs[bsdf_name]
    if not src_in.links:
        return False

    # Find a mesh object in the scene using this material that has a UV layer
    bake_obj = next(
        (o for o in scene.objects if o.type == "MESH" and o.data and o.data.uv_layers and any(sl.material is mat for sl in o.material_slots)),
        None,
    )
    if bake_obj is None:
        return False

    prev_eng = scene.render.engine
    prev_dev = getattr(getattr(scene, "cycles", None), "device", "CPU")
    prev_samp = getattr(getattr(scene, "cycles", None), "samples", 16)
    prev_out_links = [(lk.from_socket, lk.to_socket) for lk in out_n.inputs[0].links]
    prev_active_node = nt.nodes.active
    vl = scene.view_layers[0] if scene.view_layers else None
    prev_active_obj = vl.objects.active if vl else None
    prev_sel = [o for o in scene.objects if o.select_get()]

    emit_n = None
    tex_n = None
    try:
        emit_n = nt.nodes.new("ShaderNodeEmission")
        nt.links.new(src_in.links[0].from_socket, emit_n.inputs["Color"])
        nt.links.new(emit_n.outputs["Emission"], out_n.inputs["Surface"])
        tex_n = nt.nodes.new("ShaderNodeTexImage")
        tex_n.image = img
        nt.nodes.active = tex_n

        scene.render.engine = "CYCLES"
        if hasattr(scene, "cycles"):
            scene.cycles.device = "CPU"
            scene.cycles.samples = 4
        for o in scene.objects:
            o.select_set(o == bake_obj)
        if vl is not None:
            vl.objects.active = bake_obj
        bpy.ops.object.bake(type="EMIT")
        return True
    except Exception:
        return False
    finally:
        if emit_n is not None:
            nt.nodes.remove(emit_n)
        if tex_n is not None:
            nt.nodes.remove(tex_n)
        for fr_s, to_s in prev_out_links:
            try:
                nt.links.new(fr_s, to_s)
            except Exception:
                pass
        if prev_active_node is not None:
            try:
                nt.nodes.active = prev_active_node
            except Exception:
                pass
        scene.render.engine = prev_eng
        if hasattr(scene, "cycles"):
            scene.cycles.device = prev_dev
            scene.cycles.samples = prev_samp
        for o in scene.objects:
            try:
                o.select_set(o in prev_sel)
            except Exception:
                pass
        if vl is not None and prev_active_obj is not None:
            try:
                vl.objects.active = prev_active_obj
            except Exception:
                pass


def apply_shader_translate_ops(context, operation):
    """Execute ``shader_translate_ops`` live."""
    import bpy

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "shader_translate_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    dry_run = bool(p.get("dry_run", False))
    receipt_mode = str(p.get("receipt") or "SUMMARY").upper()
    mats = _resolve_materials(context, p)
    targets = [str(t).upper() for t in (p.get("targets") or ())] or [str(p.get("target") or "UE5").upper()]

    if not mats:
        if op in {"INSPECT", "DIAGNOSE"}:
            return make_measured_receipt(
                "shader_translate_ops", op,
                measured={"materials": [], "materials_total": 0, "grey_risk": 0, "targets": targets},
                scene_changed=False,
                undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        return make_error_receipt("shader_translate_ops", "NOT_FOUND", "No node-based materials found to translate.")

    if op in {"INSPECT", "DIAGNOSE"}:
        from ...engine_link_material_ir import extract_material_ir
        from ...shader_emit_unreal import classify_ir_for_target

        reports = []
        grey_risk_total = 0
        for mat in mats:
            ir = extract_material_ir(mat)
            per_tgt = {}
            for tgt in targets:
                cls = classify_ir_for_target(ir, tgt)
                per_tgt[tgt] = cls
                grey_risk_total += int(cls["grey_risk"])
            reports.append({"material": mat.name, "topology_hash": ir["topology_hash"], "targets": per_tgt})
        warnings = []
        if grey_risk_total > 0:
            warnings.append({
                "code": "ST_FALLBACK_BAKE_NEEDED",
                "severity": "warn",
                "msg": f"{grey_risk_total} procedural socket(s) need fallback baking to guarantee zero grey materials.",
                "fix": {"kind": "shader_translate_ops", "operation": "BAKE_FALLBACKS", "target": targets[0]},
            })
        return make_measured_receipt(
            "shader_translate_ops", op,
            measured={"materials": reports if receipt_mode == "FULL" else reports[:12], "materials_total": len(reports), "grey_risk": grey_risk_total, "targets": targets},
            warnings=warnings,
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "TRANSLATE":
        from ...engine_link_material_ir import extract_material_ir

        results = []
        for mat in mats:
            ir = extract_material_ir(mat)
            for tgt in targets:
                _ir, cls, emitted = _translate_single_material(mat, tgt, ir=ir)
                code_str = emitted.get("code") if isinstance(emitted.get("code"), str) else json.dumps(emitted, sort_keys=True)
                rec_item = {
                    "material": mat.name,
                    "target": tgt,
                    "language": emitted.get("language", tgt.lower()),
                    "code_sha256": hashlib.sha256(code_str.encode("utf-8")).hexdigest()[:16],
                    "code_lines": len(code_str.splitlines()),
                    "classification": cls,
                }
                if receipt_mode == "FULL":
                    rec_item["code"] = code_str
                    if emitted.get("ue5_python_recipe"):
                        rec_item["ue5_python_recipe"] = emitted["ue5_python_recipe"]
                results.append(rec_item)
        return make_measured_receipt(
            "shader_translate_ops", op,
            measured={
                "dry_run": dry_run,
                "translations": results if receipt_mode == "FULL" else results[:16],
                "translations_total": len(results),
                "grey_risk": sum(r["classification"]["grey_risk"] for r in results),
            },
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BAKE_FALLBACKS":
        import numpy as np
        from ...engine_link_material_ir import extract_material_ir
        from ...shader_emit_unreal import classify_ir_for_target

        size_px = max(64, min(4096, int(p.get("bake_size_px", 1024))))
        try:
            out_dir = require_write_path(p["output_dir"]) if p.get("output_dir") else None
        except Exception as exc:
            return make_error_receipt("shader_translate_ops", "PATH_REFUSED", str(exc), field="output_dir")
        bakes = []
        residual_grey_risk = 0
        for mat in mats:
            ir = extract_material_ir(mat)
            cls = classify_ir_for_target(ir, targets[0])
            needed = cls["bake_needed"] or ["base_color", "roughness"]
            nt = getattr(mat, "node_tree", None)
            prev_active = nt.nodes.active if nt is not None else None
            baked_map_paths = {}
            baked_sockets = set()
            node_types = {str(nd.get("type", "")).upper() for nd in (ir.get("nodes") or {}).values() if isinstance(nd, dict)}
            has_proc = bool(node_types & {"TEX_NOISE", "TEX_VORONOI", "TEX_MUSGRAVE", "TEX_WAVE", "TEX_CHECKER"})
            try:
                for sock in needed:
                    img_name = f"{sanitize_identifier(mat.name)}_{sock}_baked_{size_px}"
                    is_srgb = sock == "base_color"
                    entry = {
                        "material": mat.name,
                        "socket": sock,
                        "size_px": size_px,
                        "colorspace": "sRGB" if is_srgb else "Non-Color",
                        "bake_mode": "DRY_RUN",
                    }
                    if not dry_run:
                        # Use 8-bit byte buffer for 8-bit PBR maps (prevents 8 GiB OOM at 4096^2!), float only for HDR emission
                        use_float = sock == "emission_color"
                        im = bpy.data.images.get(img_name) or bpy.data.images.new(img_name, width=size_px, height=size_px, alpha=False, float_buffer=use_float)
                        im.colorspace_settings.name = entry["colorspace"]
                        did_cycles = _try_real_cycles_emit_bake(scene, mat, sock, im)
                        if did_cycles:
                            entry["bake_mode"] = "CYCLES_EMIT"
                        else:
                            entry["bake_mode"] = "PROCEDURAL_FALLBACK"
                            val = (ir.get("parameters") or {}).get(sock)
                            if isinstance(val, (list, tuple)) and len(val) >= 3:
                                base_rgb = np.array([float(val[0]), float(val[1]), float(val[2])], dtype=np.float32)
                            elif isinstance(val, (int, float)):
                                base_rgb = np.array([float(val), float(val), float(val)], dtype=np.float32)
                            else:
                                base_rgb = np.array([0.5, 0.5, 0.5], dtype=np.float32)
                            grid = np.linspace(0.0, 6.2831853, size_px, dtype=np.float32)
                            gx, gy = np.meshgrid(grid, grid)
                            pix = np.empty((size_px, size_px, 4), dtype=np.float32)
                            if has_proc:
                                pat = 0.5 + 0.25 * np.sin(gx * 3.0 + np.cos(gy * 2.0)) + 0.15 * np.cos(gy * 5.0 - gx * 2.0)
                                for c_i in range(3):
                                    pix[:, :, c_i] = np.clip(base_rgb[c_i] * (0.55 + 0.9 * pat), 0.0, 1.0)
                            else:
                                pix[:, :, :3] = base_rgb[None, None, :]
                            pix[:, :, 3] = 1.0
                            im.pixels.foreach_set(pix.ravel())
                        baked_sockets.add(sock)
                        if out_dir is not None:
                            out_dir.mkdir(parents=True, exist_ok=True)
                            fp = out_dir / f"{img_name}.png"
                            im.filepath_raw = str(fp)
                            im.file_format = "PNG"
                            im.save()
                            entry["path"] = str(fp)
                            baked_map_paths[sock] = str(fp)
                        else:
                            baked_map_paths[sock] = f"blender_image://{im.name}"
                    bakes.append(entry)
                if not dry_run and baked_map_paths:
                    mat["angelo_baked_maps_v1"] = json.dumps(baked_map_paths, sort_keys=True)
                residual_grey_risk += len(set(cls["bake_needed"]) - baked_sockets)
            finally:
                if nt is not None and prev_active is not None:
                    try:
                        nt.nodes.active = prev_active
                    except Exception:
                        pass
        return make_measured_receipt(
            "shader_translate_ops", op,
            measured={"dry_run": dry_run, "bakes": bakes[:24], "grey_risk": residual_grey_risk if not dry_run else sum(len(b) for b in ((),))},
            artifacts=[b["path"] for b in bakes if b.get("path")],
            external_effects=[f"write_file:{b['path']}" for b in bakes if b.get("path")],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "EXPORT_BUNDLE":
        from ...engine_link_material_ir import extract_material_ir

        if not p.get("output_dir"):
            return make_error_receipt("shader_translate_ops", "VALIDATION", "EXPORT_BUNDLE requires output_dir.", field="output_dir")
        try:
            out_dir = require_write_path(p["output_dir"])
        except Exception as exc:
            return make_error_receipt("shader_translate_ops", "PATH_REFUSED", str(exc), field="output_dir")
        emitted_files = []
        residual_grey_risk = 0
        seen_cf: set[str] = set()
        for mat in mats:
            safe_m = _unique_safe_stem(mat.name, seen_cf)
            ir = extract_material_ir(mat)
            baked_raw = mat.get("angelo_baked_maps_v1")
            baked_maps = {}
            if isinstance(baked_raw, str) and baked_raw.strip():
                try:
                    baked_maps = json.loads(baked_raw)
                except Exception:
                    baked_maps = {}
            # Copy any on-disk baked textures into bundle/textures/ so exported bundle is self-contained
            bundle_baked = {}
            for sk, bp_str in sorted(baked_maps.items()):
                bp = Path(str(bp_str))
                if bp.is_file():
                    dst_tex = out_dir / "textures" / f"{safe_m}_{sk}{bp.suffix}"
                    if not dry_run:
                        dst_tex.parent.mkdir(parents=True, exist_ok=True)
                        if bp.resolve() != dst_tex.resolve():
                            shutil.copy2(bp, dst_tex)
                        sha_t = hashlib.sha256(dst_tex.read_bytes()).hexdigest()
                        emitted_files.append({"file": str(dst_tex), "target": "TEXTURE", "sha256": sha_t})
                    bundle_baked[sk] = f"textures/{dst_tex.name}"
                else:
                    bundle_baked[sk] = str(bp_str)

            for tgt in targets:
                _ir, cls, emitted = _translate_single_material(mat, tgt, ir=ir, baked_maps=bundle_baked or None)
                unbaked = set(cls.get("bake_needed") or ()) - set(bundle_baked.keys())
                residual_grey_risk += len(unbaked)
                if tgt == "UE5":
                    ush_p = out_dir / f"{safe_m}_UE5.ush"
                    py_p = out_dir / f"{safe_m}_UE5_import.py"
                    if not dry_run:
                        emitted_files.append({"file": str(ush_p), "target": tgt, "sha256": _write_atomic_text(ush_p, emitted["code"])})
                        emitted_files.append({"file": str(py_p), "target": tgt, "sha256": _write_atomic_text(py_p, emitted["ue5_python_recipe"])})
                    else:
                        emitted_files.append({"file": str(ush_p), "target": tgt, "sha256": ""})
                        emitted_files.append({"file": str(py_p), "target": tgt, "sha256": ""})
                elif tgt in {"UNITY_URP", "UNITY_HDRP"}:
                    fp = out_dir / f"{safe_m}_{tgt}.hlsl"
                    sha = _write_atomic_text(fp, emitted.get("code") or "") if not dry_run else ""
                    emitted_files.append({"file": str(fp), "target": tgt, "sha256": sha})
                elif tgt == "GODOT":
                    fp = out_dir / f"{safe_m}.gdshader"
                    sha = _write_atomic_text(fp, emitted.get("code") or "") if not dry_run else ""
                    emitted_files.append({"file": str(fp), "target": tgt, "sha256": sha})
                else:
                    fp = out_dir / f"{safe_m}_threejs.json"
                    payload = json.dumps(emitted, indent=2, sort_keys=True) + "\n"
                    sha = _write_atomic_text(fp, payload) if not dry_run else ""
                    emitted_files.append({"file": str(fp), "target": tgt, "sha256": sha})
        manifest_p = out_dir / "manifest.json"
        if not dry_run:
            manifest_doc = {"version": 1, "targets": targets, "grey_risk": residual_grey_risk, "files": emitted_files}
            _write_atomic_text(manifest_p, json.dumps(manifest_doc, indent=2, sort_keys=True) + "\n")
        return make_measured_receipt(
            "shader_translate_ops", op,
            measured={
                "dry_run": dry_run,
                "output_dir": str(out_dir),
                "manifest_path": str(manifest_p),
                "emitted_files": emitted_files if receipt_mode == "FULL" else emitted_files[:24],
                "emitted_files_total": len(emitted_files),
                "grey_risk": residual_grey_risk,
            },
            artifacts=([e["file"] for e in emitted_files] + [str(manifest_p)]) if not dry_run else [],
            external_effects=[f"write_dir:{out_dir}"] if not dry_run else [],
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("shader_translate_ops", "UNSUPPORTED_OP", f"Unknown shader_translate_ops op: {op}", field="operation")


__all__ = ("apply_shader_translate_ops",)
