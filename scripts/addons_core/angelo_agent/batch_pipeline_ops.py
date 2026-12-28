# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Declarative Scene Batch Pipeline Flows across asset libraries with budget audits & multi-format export (v3.0.0)."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request

import bmesh
import bpy

from . import gltf_morph
from .action_budget import _update_stage
from .build_dependency_graph import canonical_digest, sha256_file_checked
from .cad_import_ops import _detect_and_parse_cad, materialize_cad_object
from .pbr_bake_maps import bake_support_maps, ensure_uv_map
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path, require_write_path, safe_filename


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"Redirects disabled ({msg})", headers, fp)


def _validate_worker_url(worker_url):
    """Prevent arbitrary SSRF & enforce --offline-mode: remote fan-out requires explicit allowlist."""
    if not getattr(bpy.app, "online_access", True):
        raise RefusalError("Remote batch worker dispatch refused in offline mode", code="VALIDATION")
    pu = urllib.parse.urlparse(worker_url)
    if pu.scheme not in {"http", "https"} or not pu.netloc:
        raise RefusalError("worker_server_url must be a valid http(s) origin", code="VALIDATION")
    origin = f"{pu.scheme}://{pu.netloc}".lower()
    raw_allow = os.environ.get("ANGELO_BATCH_WORKER_ALLOWLIST", "").strip()
    allowed = {a.strip().rstrip("/").lower() for a in raw_allow.split(",") if a.strip()}
    try:
        from . import server_offload_prefs
        cfg_origin = server_offload_prefs.configured_origin()
        if cfg_origin:
            allowed.add(cfg_origin)
    except Exception:
        pass
    if origin not in allowed:
        raise RefusalError(
            f"Remote batch worker {origin!r} is not in ANGELO_BATCH_WORKER_ALLOWLIST",
            code="VALIDATION",
        )
    return origin


def _import_asset_into_scene(tmp_scene, fp):
    ext = fp.suffix.lower()
    before = set(bpy.data.objects)
    if ext in {".glb", ".gltf"}:
        bpy.ops.import_scene.gltf(filepath=str(fp), **gltf_morph.import_options(fp))
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=str(fp))
    elif ext in {".usd", ".usda", ".usdc"}:
        bpy.ops.wm.usd_import(filepath=str(fp))
    elif ext in {".stp", ".step", ".igs", ".iges", ".dxf", ".3dm", ".dwg"}:
        _fmt, v, f, e = _detect_and_parse_cad(str(fp), None, "AUTO", 0.001)
        materialize_cad_object(tmp_scene, fp.stem, v, f, e, {"size_m": [1, 1, 1], "min_m": [0, 0, 0], "max_m": [1, 1, 1]}, create_dims=False)
    elif ext == ".blend":
        with bpy.data.libraries.load(str(fp), link=False) as (src, dst):
            dst.objects = list(src.objects)
        for o in dst.objects:
            if o is not None and o.name not in tmp_scene.collection.objects:
                tmp_scene.collection.objects.link(o)
    else:
        raise ValueError(f"Unsupported batch input format: {ext}")
    return [o for o in bpy.data.objects if o not in before]


def _mesh_tri_count(obj):
    polys = obj.data.polygons
    n = len(polys)
    if not n:
        return 0
    import numpy as np
    lt = np.empty(n, dtype=np.int32)
    polys.foreach_get("loop_total", lt)
    return int(np.sum(np.maximum(1, lt - 2)))


def _file_digest(fp):
    h = hashlib.sha256()
    with open(fp, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _dispatch_remote_batch_asset(server_url, fp_str, out_dir, steps, max_tris, dec_ratio,
                                 macro_name="", macro_params=None):
    origin = _validate_worker_url(server_url)
    endpoint = origin + "/v1/scene-program"
    op_params = {
        "input_files": [fp_str], "output_dir": str(out_dir),
        "steps": steps, "max_triangles": max_tris, "decimate_ratio": dec_ratio,
    }
    if macro_name:
        op_params["macro_name"] = str(macro_name)
        op_params["macro_params"] = dict(macro_params or {})
    body = json.dumps({
        "program": {
            "mode": "APPLY",
            "operations": [{"kind": "batch_pipeline_flow", "parameters": op_params}],
        },
    }).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    tok = os.environ.get("ANGELO_SERVER_AUTH_TOKEN", "").strip()
    if not tok:
        try:
            from . import server_offload_prefs
            if origin == server_offload_prefs.configured_origin():
                tok = server_offload_prefs.load_token()
        except Exception:
            tok = ""
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(_NoRedirect())
    with opener.open(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return {"input": fp_str, "ok": bool(data.get("ok")), "remote": True, "response": data}


def run_batch_pipeline_live(p):
    """Execute declarative batch pipeline steps across input_files (parallel remote fan-out + local cache)."""
    out_dir = require_write_path(p["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    steps = list(p["steps"])
    max_tris = int(p["max_triangles"])
    dec_ratio = float(p["decimate_ratio"])
    worker_url = (p.get("worker_server_url") or "").strip()
    max_workers = max(1, min(8, int(p.get("max_workers", 2))))
    skip_cached = bool(p.get("skip_cached", False))

    if worker_url:
        _validate_worker_url(worker_url)
        macro_name = str(p.get("macro_name") or "")
        macro_params = dict(p.get("macro_params") or {})
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = [
                pool.submit(_dispatch_remote_batch_asset, worker_url, str(require_read_path(raw_fp)),
                            out_dir, steps, max_tris, dec_ratio, macro_name, macro_params)
                for raw_fp in p["input_files"]
            ]
            results = [f.result() for f in futs]
        report = {
            "total_assets": len(results), "passed_assets": sum(1 for r in results if r["ok"]),
            "parallel_workers": max_workers, "worker_server_url": worker_url,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "output_dir": str(out_dir), "assets": results,
        }
        report_path = require_write_path(out_dir / "batch_report.json")
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        report["report_path"] = str(report_path)
        return report

    cache_path = require_write_path(out_dir / ".angelo_batch_cache.json")
    cache_map = {}
    if cache_path.is_file():
        try:
            cache_map = json.loads(require_read_path(cache_path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cache_map = {}
    results = []
    # Pre-allocate unique deterministic output stems for EVERY input upfront (including cache hits!)
    # so duplicate basenames in different directories can NEVER collide or overwrite each other.
    allocated_inputs = []
    seen_stems = set()
    for idx_in, raw_fp in enumerate(p["input_files"]):
        fp = require_read_path(raw_fp)
        base_stem = safe_filename(fp.stem, fallback=f"asset_{idx_in}")
        out_stem = base_stem if base_stem not in seen_stems else f"{idx_in:03d}_{base_stem}"
        seen_stems.add(out_stem)
        allocated_inputs.append((idx_in, fp, out_stem))
    cleanup_cols = (
        bpy.data.meshes, bpy.data.materials, bpy.data.images, bpy.data.armatures,
        bpy.data.actions, bpy.data.node_groups, bpy.data.curves, bpy.data.lights,
        bpy.data.cameras, bpy.data.collections,
    )

    for _idx_in, fp, out_stem in allocated_inputs:
        t0 = time.perf_counter()
        rec = {"input": str(fp), "out_stem": out_stem, "ok": False, "steps": {}, "exports": []}
        if not fp.is_file():
            rec["error"] = "file_not_found"
            results.append(rec)
            continue
        in_digest = sha256_file_checked(fp)
        macro_name = str(p.get("macro_name") or "").strip()
        macro_digest_val = ""
        if macro_name and "RUN_MACRO" in steps:
            from . import agent_macro_library as _mlib
            macro_digest_val = _mlib.load_macro(macro_name).get("digest", "")
        settings_payload = {
            "steps": steps, "max_triangles": max_tris, "decimate_ratio": dec_ratio,
            "drape_frames": int(p.get("drape_frames", 8)),
            "macro_name": macro_name, "macro_digest": macro_digest_val,
            "macro_params": dict(p.get("macro_params") or {}),
        }
        settings_digest = canonical_digest(settings_payload)
        ckey = f"{out_stem}:{fp.name}:{in_digest[:16]}:{settings_digest[:16]}"
        prev_for_asset = cache_map.get(f"__by_stem__:{out_stem}") or cache_map.get(f"__by_name__:{fp.name}")
        first_changed_input = None
        if prev_for_asset:
            if prev_for_asset.get("input_digest") != in_digest:
                first_changed_input = f"input_file:{fp.name}"
            elif prev_for_asset.get("settings_digest") != settings_digest:
                prev_s = prev_for_asset.get("settings") or {}
                diff_k = next((sk for sk in sorted(settings_payload) if prev_s.get(sk) != settings_payload[sk]), None)
                first_changed_input = f"setting:{diff_k}" if diff_k else "settings"
        if skip_cached and ckey in cache_map:
            cached_rec = dict(cache_map[ckey])
            bad_out = None
            for op, od in sorted((cached_rec.get("output_digests") or {}).items()):
                if not Path(op).is_file() or sha256_file_checked(op) != od:
                    bad_out = Path(op).name
                    break
            if bad_out is None:
                cached_rec["cache_hit"] = True
                cached_rec["first_changed_input"] = None
                results.append(cached_rec)
                continue
            first_changed_input = f"output:{bad_out}"
        rec["input_digest"] = in_digest
        rec["settings_digest"] = settings_digest
        rec["first_changed_input"] = first_changed_input

        tmp_scene = bpy.data.scenes.new("__Angelo_BatchTmp")
        before_blocks = {id(col): set(col) for col in cleanup_cols}
        try:
            with bpy.context.temp_override(scene=tmp_scene, view_layer=tmp_scene.view_layers[0]):
                created_objs = _import_asset_into_scene(tmp_scene, fp)
                meshes = [o for o in created_objs if o.type == "MESH"]
                if not meshes:
                    meshes = [o for o in tmp_scene.objects if o.type == "MESH"]

                for st in steps:
                    if st == "VALIDATE_BUDGET":
                        tris = sum(_mesh_tri_count(m) for m in meshes)
                        non_man = 0
                        for m in meshes:
                            bm = bmesh.new()
                            try:
                                bm.from_mesh(m.data)
                                non_man += sum(1 for e in bm.edges if not e.is_manifold)
                            finally:
                                bm.free()
                        rec["steps"]["VALIDATE_BUDGET"] = {
                            "triangles": tris, "within_budget": tris <= max_tris, "non_manifold_edges": non_man,
                        }
                    elif st == "RETOPOLOGY_DECIMATE":
                        before_t = sum(_mesh_tri_count(m) for m in meshes)
                        for m in meshes:
                            md = m.modifiers.new("BatchDecimate", "DECIMATE")
                            md.ratio = dec_ratio
                            deps = bpy.context.evaluated_depsgraph_get()
                            ev_o = m.evaluated_get(deps)
                            eval_m = ev_o.to_mesh()
                            try:
                                bm = bmesh.new()
                                try:
                                    bm.from_mesh(eval_m)
                                    m.data.clear_geometry()
                                    bm.to_mesh(m.data)
                                finally:
                                    bm.free()
                            finally:
                                ev_o.to_mesh_clear()
                            m.modifiers.remove(md)
                        after_t = sum(_mesh_tri_count(m) for m in meshes)
                        rec["steps"]["RETOPOLOGY_DECIMATE"] = {"before_tris": before_t, "after_tris": after_t}
                    elif st == "DRAPING":
                        draped = 0
                        drape_frames = max(2, min(24, int(p.get("drape_frames", 8))))
                        mods_added = []
                        for m in meshes:
                            if len(m.data.vertices) >= 3 and len(m.data.polygons) >= 1:
                                md = m.modifiers.new("BatchClothDrape", "CLOTH")
                                md.settings.mass = 0.3
                                md.settings.air_damping = 1.0
                                mods_added.append((m, md))
                        if mods_added:
                            tmp_scene.frame_start = 1
                            tmp_scene.frame_end = drape_frames
                            for fr in range(1, drape_frames + 1):
                                tmp_scene.frame_set(fr)
                            deps = bpy.context.evaluated_depsgraph_get()
                            deps.update()
                            for m, md in mods_added:
                                ev_o = m.evaluated_get(deps)
                                eval_m = ev_o.to_mesh()
                                try:
                                    if eval_m is not None:
                                        bm = bmesh.new()
                                        try:
                                            bm.from_mesh(eval_m)
                                            m.data.clear_geometry()
                                            bm.to_mesh(m.data)
                                        finally:
                                            bm.free()
                                        draped += 1
                                finally:
                                    ev_o.to_mesh_clear()
                                m.modifiers.remove(md)
                        rec["steps"]["DRAPING"] = {"draped_meshes": draped, "frames_simulated": drape_frames}
                    elif st == "UV_REAL_WORLD":
                        for m in meshes:
                            ensure_uv_map(m)
                        rec["steps"]["UV_REAL_WORLD"] = {"uv_verified_meshes": len(meshes)}
                    elif st == "PBR_BAKE_MAPS":
                        baked = 0
                        for m in meshes:
                            bake_support_maps(m, resolution=128)
                            baked += 1
                        rec["steps"]["PBR_BAKE_MAPS"] = {"baked_meshes": baked}
                    elif st == "RUN_MACRO":
                        from . import agent_macro_runner
                        m_name = str(p.get("macro_name") or "").strip()
                        if not m_name:
                            raise ValueError("RUN_MACRO step requires 'macro_name'")
                        m_res = agent_macro_runner.run_macro_on_scene(
                            bpy.context, m_name, target_objects=meshes or None,
                            params=p.get("macro_params") or {}, push_undo=False,
                        )
                        rec["steps"]["RUN_MACRO"] = {
                            "macro": m_res["macro"], "steps_executed": m_res["steps_executed"],
                            "tokens_used": 0, "elapsed_ms": m_res["elapsed_ms"],
                        }
                    elif st == "EXPORT_GLB":
                        out_glb = require_write_path(out_dir / f"{out_stem}_processed.glb")
                        res = bpy.ops.export_scene.gltf(filepath=str(out_glb), export_format="GLB", use_active_scene=True)
                        if not isinstance(res, (set, list, tuple)) or "FINISHED" not in res:
                            raise RuntimeError(f"EXPORT_GLB did not finish (returned {res!r})")
                        if not out_glb.is_file() or out_glb.stat().st_size <= 0:
                            raise RuntimeError(f"EXPORT_GLB output missing or empty: {out_glb.name}")
                        rec["exports"].append(str(out_glb))
                    elif st == "EXPORT_USD":
                        out_usd = require_write_path(out_dir / f"{out_stem}_processed.usda")
                        res = bpy.ops.wm.usd_export(filepath=str(out_usd))
                        if not isinstance(res, (set, list, tuple)) or "FINISHED" not in res:
                            raise RuntimeError(f"EXPORT_USD did not finish (returned {res!r})")
                        if not out_usd.is_file() or out_usd.stat().st_size <= 0:
                            raise RuntimeError(f"EXPORT_USD output missing or empty: {out_usd.name}")
                        rec["exports"].append(str(out_usd))

            rec["ok"] = True
        except Exception as err:
            rec["error"] = str(err)
        finally:
            for o in list(tmp_scene.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            bpy.data.scenes.remove(tmp_scene)
            # Cascading orphan cleanup (meshes -> materials -> node_groups -> images).
            for _pass in range(4):
                removed_any = False
                for col in cleanup_cols:
                    prev_set = before_blocks[id(col)]
                    for blk in list(col):
                        if blk not in prev_set and blk.users == 0:
                            try:
                                col.remove(blk)
                                removed_any = True
                            except Exception:
                                pass
                if not removed_any:
                    break
        rec["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        if rec["ok"]:
            rec["output_digests"] = {
                str(ep): sha256_file_checked(ep) for ep in rec["exports"] if Path(ep).is_file()
            }
            cache_map[ckey] = rec
            meta_entry = {
                "input_digest": in_digest, "settings_digest": settings_digest,
                "settings": settings_payload, "cache_key": ckey,
            }
            cache_map[f"__by_stem__:{out_stem}"] = meta_entry
            cache_map[f"__by_name__:{fp.name}"] = meta_entry
        results.append(rec)

    if cache_map:
        cache_path.write_text(json.dumps(cache_map, indent=2), encoding="utf-8")

    report = {
        "total_assets": len(results),
        "passed_assets": sum(1 for r in results if r["ok"]),
        "output_dir": str(out_dir),
        "assets": results,
    }
    report_path = require_write_path(out_dir / "batch_report.json")
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    report["report_path"] = str(report_path)
    return report


def apply_batch_pipeline_flow(context, operation):
    """Validate or run Scene Batch Pipeline Flow (staged PREVIEW validates only; APPLY executes live)."""
    p = operation["parameters"]
    if p.get("dry_run") or (hasattr(context, "track_id") and hasattr(context, "extras")):
        if not p.get("dry_run") and hasattr(context, "extras"):
            context.extras.setdefault("v300_batch_flows", []).append(dict(p))
        _update_stage(context)
        return {
            "planned": True, "dry_run": bool(p.get("dry_run")),
            "input_count": len(p["input_files"]), "steps": list(p["steps"]), "output_dir": p["output_dir"],
        }
    res = run_batch_pipeline_live(p)
    _update_stage(context)
    return res
