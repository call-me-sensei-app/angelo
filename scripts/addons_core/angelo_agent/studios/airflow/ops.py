# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Action dispatch & Blender helpers for Two-Way Coupled Airflow, Flow View & Declarative Physics Recipes."""

import hashlib
import json
from pathlib import Path
import tempfile
import time
import uuid

import numpy as np

from ...action_budget import _update_stage
from ...refusal_codes import RefusalError
from .bridge import AirflowBackendUnavailableError, AirflowError, airflow_backend_summary
from .cache import AirflowCacheError, inspect_airflow_cache
from .coupling import CoupledAirflowDriver
from .emitters import estimate_airflow_domain
from .flow_view import (
    bake_flow_view_objects,
    clear_flow_view_objects,
    disable_flow_view_overlay,
    enable_flow_view_overlay,
)
from .recipe import RecipeValidationError, compile_physics_recipe
from .spec import AIRFLOW_CACHE_PROP, AIRFLOW_RECIPE_PROP, PIPELINE_OPERATIONS, resolve_airflow_settings


def _collect_object_points(objs, depsgraph=None):
    pts = []
    for o in (objs or ()):
        if o is None or o.data is None:
            continue
        mw = np.array(o.matrix_world, dtype=np.float32)
        if o.type == "MESH" and o.data.vertices:
            ev = o.evaluated_get(depsgraph) if depsgraph is not None else o
            me = ev.to_mesh()
            try:
                n = len(me.vertices)
                if n > 0:
                    co = np.empty(n * 3, dtype=np.float32)
                    me.vertices.foreach_get("co", co)
                    co = co.reshape(n, 3)
                    emw = np.array(ev.matrix_world, dtype=np.float32)
                    pts.append(co @ emw[:3, :3].T + emw[:3, 3])
            finally:
                ev.to_mesh_clear()
        elif o.type == "CURVE" and getattr(o.data, "splines", None):
            c_pts = []
            for sp in o.data.splines:
                if sp.type == "BEZIER":
                    c_pts.extend([(p.co.x, p.co.y, p.co.z) for p in sp.bezier_points])
                else:
                    c_pts.extend([(p.co.x, p.co.y, p.co.z) for p in sp.points])
            if c_pts:
                arr = np.asarray(c_pts, dtype=np.float32)
                pts.append(arr @ mw[:3, :3].T + mw[:3, 3])
        elif o.type == "CURVES" and hasattr(o.data, "points") and len(o.data.points) > 0:
            n = len(o.data.points)
            co = np.empty(n * 3, dtype=np.float32)
            o.data.points.foreach_get("position", co)
            pts.append(co.reshape(n, 3) @ mw[:3, :3].T + mw[:3, 3])
    return pts


def _current_doc_path():
    try:
        import bpy
        return str(getattr(bpy.data, "filepath", "") or "")
    except Exception:
        return ""


def _scene_cache_token(scene, *, allocate_uid=False):
    doc = _current_doc_path()
    sid = ""
    if scene is not None:
        if "angelo_airflow_scene_uid" in scene:
            sid = str(scene["angelo_airflow_scene_uid"])
        elif allocate_uid:
            sid = uuid.uuid4().hex[:12]
    key = f"{doc}|{getattr(scene, 'name', 'Scene')}|{sid}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _resolve_staged_or_live_cache(context, scene, raw_path=None):
    """Return ``(read_path, live_path)`` so staged INSPECT_FLOW/BAKE_FLOW_VIEW read freshly staged AGAF caches."""
    live_p = _resolve_cache_path(scene, raw_path, allocate_uid=False)
    if getattr(context, "track_id", None) is not None and hasattr(context, "extras"):
        st = context.extras.get("v300_staged_airflow_cache")
        if isinstance(st, dict) and st.get("tmp_path"):
            tp = Path(str(st["tmp_path"]))
            if tp.is_file():
                exp_s = str(st.get("explicit_path") or "").strip()
                dst_s = str(st.get("dest_path") or "").strip()
                req_s = str(raw_path or "").strip()
                if (
                    not req_s
                    or (exp_s and req_s == exp_s)
                    or (dst_s and str(Path(req_s).resolve()) == str(Path(dst_s).resolve()))
                    or str(Path(req_s).resolve()) == str(tp.resolve())
                ):
                    live_dst = Path(dst_s) if dst_s else live_p
                    return tp, live_dst
    return live_p, live_p


def _resolve_cache_path(scene, raw_path=None, *, staged=False, staged_tmp=False, allocate_uid=True):
    if staged:
        if staged_tmp:
            return Path(tempfile.gettempdir()) / "angelo-airflow-staged" / f"staged_{uuid.uuid4().hex[:12]}.agaf"
        # Staged preview runs without commit handoff must never write live cache paths before commit.
        return None
    if raw_path:
        return Path(raw_path).resolve()
    cur_doc = _current_doc_path()
    if scene is not None and AIRFLOW_CACHE_PROP in scene:
        stored = str(scene[AIRFLOW_CACHE_PROP]).strip()
        stored_doc = str(scene.get("angelo_airflow_cache_doc", cur_doc))
        if stored and stored_doc == cur_doc:
            return Path(stored).resolve()
    tok = _scene_cache_token(scene, allocate_uid=allocate_uid)
    return Path(tempfile.gettempdir()) / "angelo-airflow-cache" / f"airflow_{tok}.agaf"


def record_scene_cache_path(scene, cache_path):
    """Record published cache path, doc path & scene UID atomically (Save As & rollback safe)."""
    if scene is not None and cache_path:
        keys = (AIRFLOW_CACHE_PROP, "angelo_airflow_cache_doc", "angelo_airflow_scene_uid")
        prev = {k: (k in scene, scene[k] if k in scene else None) for k in keys}
        try:
            scene[AIRFLOW_CACHE_PROP] = str(cache_path)
            scene["angelo_airflow_cache_doc"] = _current_doc_path()
            if "angelo_airflow_scene_uid" not in scene:
                scene["angelo_airflow_scene_uid"] = uuid.uuid4().hex[:12]
        except Exception:
            for k, (had_k, old_v) in prev.items():
                if had_k:
                    scene[k] = old_v
                elif k in scene:
                    del scene[k]
            raise


def resolve_scene_airflow_config(scene, raw_airflow=None):
    """Merge explicit airflow config over persisted CONFIGURE recipe on ``scene`` (Save As safe)."""
    stored_cfg = {}
    if scene is not None and AIRFLOW_RECIPE_PROP in scene:
        try:
            stored = json.loads(str(scene[AIRFLOW_RECIPE_PROP]))
            if isinstance(stored, dict):
                stored_cfg = dict(stored.get("airflow") or stored)
                cur_doc = _current_doc_path()
                stored_doc = stored.get("doc_path")
                if stored_doc is None and "angelo_airflow_cache_doc" in scene:
                    stored_doc = str(scene["angelo_airflow_cache_doc"])
                if stored_doc is not None and str(stored_doc) != cur_doc:
                    stored_cfg["cache_path"] = None
        except (ValueError, TypeError):
            stored_cfg = {}
    if not isinstance(raw_airflow, dict) or not raw_airflow:
        return stored_cfg
    if raw_airflow.get("enabled") is False:
        merged = dict(stored_cfg)
        merged.update(raw_airflow)
        merged["enabled"] = False
        return merged
    merged = dict(stored_cfg)
    # If caller explicitly switches preset without providing nozzles, drop stale nozzles & opt-out flag from previous preset.
    req_preset = raw_airflow.get("preset")
    if req_preset and str(req_preset).upper() != str(stored_cfg.get("preset") or "").upper() and "nozzles" not in raw_airflow:
        merged.pop("nozzles", None)
        merged.pop("_no_default_nozzle", None)
    if raw_airflow.get("nozzles"):
        merged.pop("_no_default_nozzle", None)
    merged.update(raw_airflow)
    return merged


def _maybe_update_stage(context):
    if hasattr(context, "owned_ids") and hasattr(context, "collection"):
        _update_stage(context)


def handle_multiphysics_airflow_op(context, operation):
    """Handle airflow & unified simulation-pipeline subordinate operations on multiphysics_coupled_sim."""
    p = operation["parameters"]
    op = str(p.get("operation") or "SIMULATE").upper()
    if op in PIPELINE_OPERATIONS:
        from ..sim_pipeline.ops import handle_sim_pipeline_op
        return handle_sim_pipeline_op(context, operation)
    scene = context.scene
    t0 = time.perf_counter()

    raw_air = resolve_scene_airflow_config(scene, p.get("airflow"))
    cfg = resolve_airflow_settings(raw_air)

    objs_map = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})

    def _get(name):
        if not name:
            return None
        if hasattr(context, "resolve"):
            try:
                o = context.resolve(name)
                if o is not None:
                    return o
            except Exception:
                pass
        o = objs_map.get(name) or aliases.get(name)
        if o is not None:
            return o
        if scene is not None:
            o = scene.objects.get(name)
            if o is not None:
                return o
            if isinstance(name, str) and name.startswith("obj:"):
                return scene.objects.get(name[4:])
        return None

    cloth_objs = [_get(n) for n in (p.get("cloth_objects") or ()) if _get(n) is not None]
    soft_objs = [_get(n) for n in (p.get("soft_body_objects") or ()) if _get(n) is not None]
    rigid_objs = [_get(n) for n in (p.get("rigid_objects") or ()) if _get(n) is not None]
    strand_objs = [_get(n) for n in (p.get("strand_objects") or ()) if _get(n) is not None]
    col_objs = [_get(n) for n in (p.get("colliders") or ()) if _get(n) is not None]
    participants = {
        "cloth": [o.name for o in cloth_objs],
        "soft_body": [o.name for o in soft_objs],
        "rigid": [o.name for o in rigid_objs],
        "strands": [o.name for o in strand_objs],
        "colliders": [o.name for o in col_objs],
    }

    caps = airflow_backend_summary()
    try:
        compiled = compile_physics_recipe(cfg, participants=participants, backend_caps=caps)
    except RecipeValidationError as exc:
        raise RefusalError(f"multiphysics_coupled_sim recipe invalid: {exc}", code="VALIDATION") from exc

    if op == "INSPECT_RECIPE":
        return {
            "operation": op,
            "target_read_only": True,
            "recipe": compiled["recipe"],
            "recipe_digest": compiled["digest"],
            "binding_count": compiled["binding_count"],
            "backend_caps": caps,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    if op == "DOMAIN_PREVIEW":
        pts_list = _collect_object_points(cloth_objs + soft_objs + rigid_objs + strand_objs + col_objs)
        dom = estimate_airflow_domain(
            points_list=pts_list, nozzles=cfg["nozzles"], scene=scene, resolver=_get,
            cell_size_m=cfg["cell_size_m"], max_cells=cfg["max_cells"],
            padding_m=cfg["domain_padding_m"], domain_bounds=cfg["domain_bounds"],
        )
        return {
            "operation": op,
            "target_read_only": True,
            "domain": dom,
            "recipe_digest": compiled["digest"],
            "backend_caps": caps,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    if op == "INSPECT_FLOW":
        cpath, live_cpath = _resolve_staged_or_live_cache(context, scene, cfg.get("cache_path"))
        try:
            info = inspect_airflow_cache(cpath)
        except AirflowCacheError as exc:
            status_str = "missing" if not Path(cpath).is_file() else "corrupt"
            return {
                "operation": op,
                "target_read_only": True,
                "cache_available": False,
                "cache_status": status_str,
                "cache_path": str(live_cpath),
                "reason": str(exc),
                "backend_caps": caps,
            }
        cached_dig = str(info["meta"].get("recipe_digest") or "")
        matches = bool(cached_dig) and (cached_dig == compiled["digest"])
        return {
            "operation": op,
            "target_read_only": True,
            "cache_available": True,
            "cache_status": "current" if matches else "stale",
            "cache_path": str(live_cpath) if cpath != live_cpath else info["path"],
            "bytes": info["bytes"],
            "meta": info["meta"],
            "frames_cached": sorted(info["index"].keys()),
            "recipe_matches": matches,
            "backend_caps": caps,
        }

    if op == "CLEAR_FLOW_VIEW":
        is_staged = bool(getattr(context, "track_id", None) is not None and hasattr(context, "extras"))
        if is_staged:
            removed = [o.name for o in list(scene.objects) if "angelo_flow_view" in o] if scene is not None else []
            context.extras["v300_flow_view_clear"] = True
            context.extras["v300_flow_view_overlay"] = {"mode": "OFF"}
            _maybe_update_stage(context)
            return {
                "operation": op,
                "staged": True,
                "removed_objects": removed,
                "overlay_disabled": True,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        cleared = clear_flow_view_objects(scene)
        _maybe_update_stage(context)
        return {
            "operation": op,
            **cleared,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    if op == "CONFIGURE":
        cur_doc = _current_doc_path()
        prev_blob = {}
        if scene is not None and AIRFLOW_RECIPE_PROP in scene:
            try:
                pb = json.loads(str(scene[AIRFLOW_RECIPE_PROP]))
                if isinstance(pb, dict):
                    prev_blob = pb
            except (ValueError, TypeError):
                prev_blob = {}
        purged_f = {str(x) for x in (prev_blob.get("purged_foreign_cache_paths") or ()) if x}
        if prev_blob.get("doc_path") is not None and str(prev_blob.get("doc_path")) != cur_doc:
            pa_cp = (prev_blob.get("airflow") or {}).get("cache_path") if isinstance(prev_blob.get("airflow"), dict) else None
            if pa_cp:
                purged_f.add(str(pa_cp))
        if scene is not None and "angelo_airflow_cache_doc" in scene and str(scene.get("angelo_airflow_cache_doc") or "") != cur_doc:
            if scene.get(AIRFLOW_CACHE_PROP):
                purged_f.add(str(scene.get(AIRFLOW_CACHE_PROP)))
        prev_disc = {str(x) for x in (prev_blob.get("disconnected_nozzle_objects") or ()) if x}
        patch_air = p.get("airflow") if isinstance(p.get("airflow"), dict) else {}
        extra_disc = {str(x) for x in (patch_air.get("_persist_disconnected_nozzles") or ()) if x}
        if prev_disc and "nozzles" not in patch_air:
            kept_nz = [
                nz for nz in (cfg.get("nozzles") or ())
                if not (isinstance(nz, dict) and nz.get("object") and str(nz.get("object")) in prev_disc)
            ]
            cfg = dict(cfg, nozzles=kept_nz, **({"_no_default_nozzle": True} if not kept_nz else {}))
            compiled = compile_physics_recipe(cfg, participants=participants)
        bound_nz = {str(nz.get("object") or "").strip() for nz in (cfg.get("nozzles") or ()) if isinstance(nz, dict) and nz.get("object")}
        disc_nz = sorted((prev_disc | extra_disc) - bound_nz)
        payload = {
            "airflow": cfg,
            "participants": participants,
            "digest": compiled["digest"],
            "doc_path": cur_doc,
            **({"purged_foreign_cache_paths": sorted(purged_f)} if purged_f else {}),
            **({"disconnected_nozzle_objects": disc_nz} if disc_nz else {}),
        }
        raw_payload = json.dumps(payload, sort_keys=True)
        scene[AIRFLOW_RECIPE_PROP] = raw_payload
        if getattr(context, "track_id", None) is not None and hasattr(context, "extras"):
            context.extras.setdefault("v300_scene_prop_syncs", []).append((AIRFLOW_RECIPE_PROP, raw_payload))
        _maybe_update_stage(context)
        return {
            "operation": op,
            "configured": True,
            "recipe_digest": compiled["digest"],
            "binding_count": compiled["binding_count"],
            "nozzle_count": len(cfg["nozzles"]),
            "backend_caps": caps,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    if op == "BAKE_FLOW_VIEW":
        is_staged = bool(getattr(context, "track_id", None) is not None and hasattr(context, "extras"))
        cpath, live_cpath = _resolve_staged_or_live_cache(context, scene, cfg.get("cache_path"))
        mode = str(cfg.get("flow_view_mode") or "STREAMLINES").upper()
        if mode == "OFF":
            if is_staged:
                context.extras["v300_flow_view_overlay"] = {"mode": "OFF"}
            else:
                disable_flow_view_overlay()
            return {"operation": op, "mode": "OFF", "overlay_disabled": True}
        frame_q = int(p.get("flow_frame") or getattr(scene, "frame_current", 1))
        strict_f = bool(p["strict_frame"]) if p.get("strict_frame") is not None else bool(cfg.get("strict_frame", False))
        keep_render = bool(p["keep_for_render"]) if p.get("keep_for_render") is not None else bool(cfg.get("keep_for_render", False))
        exp_dig = None
        if bool(cfg.get("verify_recipe_digest", False)) or bool(p.get("verify_recipe_digest", False)):
            exp_dig = compiled["digest"]
        eff_count = cfg["tracer_count"] if mode == "TRACERS" else cfg["streamline_count"]

        def _stage_link(obj):
            if obj.data is not None:
                context.track_id(obj.data)
                for mat in getattr(obj.data, "materials", ()) or ():
                    if mat is not None:
                        context.track_id(mat)
            context.add_object(obj)

        try:
            baked = bake_flow_view_objects(
                scene, cpath, frame=frame_q, mode=mode,
                axis=cfg["slice_axis"], fraction=cfg["slice_fraction"], count=eff_count,
                expected_recipe_digest=exp_dig, strict_frame=strict_f, keep_for_render=keep_render,
                link_fn=(_stage_link if is_staged else None),
            )
            if is_staged:
                rep_nm = baked.get("base_name") or baked.get("object_name")
                cre_nm = baked.get("object_name")
                if keep_render and rep_nm:
                    context.extras.setdefault("v300_flow_view_replacements", []).append((str(rep_nm), str(cre_nm or "")))
                context.extras["v300_flow_view_overlay"] = {
                    "cache_path": str(live_cpath), "frame": frame_q, "mode": mode,
                    "axis": cfg["slice_axis"], "fraction": cfg["slice_fraction"], "count": eff_count,
                    "expected_recipe_digest": exp_dig, "strict_frame": strict_f,
                    "replace_name": rep_nm, "created_name": cre_nm,
                }
            else:
                enable_flow_view_overlay(
                    cpath, frame=frame_q, mode=mode,
                    axis=cfg["slice_axis"], fraction=cfg["slice_fraction"], count=eff_count,
                    expected_recipe_digest=exp_dig, scene=scene, strict_frame=strict_f,
                )
        except AirflowCacheError as exc:
            raise RefusalError(f"BAKE_FLOW_VIEW cache error: {exc}", code="VALIDATION") from exc
        _maybe_update_stage(context)
        return {
            "operation": op,
            "cache_path": str(live_cpath if is_staged else cpath),
            **baked,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    raise RefusalError(f"Unsupported airflow operation {op!r}", code="VALIDATION")


def run_standalone_airflow_sim(scene, airflow_cfg, *, colliders=(), frames=16, start_frame=1,
                               cache_path=None, depsgraph=None, resolver=None, staged=False):
    """Run a pure airflow + nozzle + collider simulation (evaluates animated timeline cleanly)."""
    fps = float(getattr(scene.render, "fps", 24)) if scene is not None else 24.0
    fps_base = float(getattr(scene.render, "fps_base", 1.0)) if scene is not None else 1.0
    dt = max(1e-5, fps_base / max(1.0, fps))
    pts = _collect_object_points(colliders, depsgraph=depsgraph)
    cpath = _resolve_cache_path(
        scene, cache_path or (airflow_cfg or {}).get("cache_path"), staged=staged, staged_tmp=staged,
    )
    orig_frame = int(getattr(scene, "frame_current", 1)) if scene is not None else 1
    orig_sub = float(getattr(scene, "frame_subframe", 0.0)) if scene is not None else 0.0
    frame_changed = False
    try:
        with CoupledAirflowDriver(
            airflow_cfg, scene=scene, resolver=resolver, points_list=pts, colliders=colliders,
            participants={"colliders": [o.name for o in (colliders or ()) if getattr(o, "name", None)]},
            fps=fps / max(1e-5, fps_base), start_frame=start_frame, frames=frames, cache_path=cpath,
        ) as drv:
            for fi in range(max(1, int(frames))):
                tf = int(start_frame) + fi
                if scene is not None and hasattr(scene, "frame_set") and (fi > 0 or tf != orig_frame):
                    scene.frame_set(tf)
                    frame_changed = True
                drv.step_frame(frame=tf, dt=dt, sim_time=fi * dt, depsgraph=depsgraph)
            cache_receipt = drv.finalize_cache(publish=False)
            summ = drv.summary()
    except (AirflowBackendUnavailableError, AirflowError, ValueError, RuntimeError) as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc
    finally:
        if frame_changed and scene is not None and hasattr(scene, "frame_set"):
            scene.frame_set(orig_frame, subframe=orig_sub)
    if cache_receipt and not staged:
        try:
            def _rec_standalone():
                if scene is not None:
                    record_scene_cache_path(scene, cache_receipt["path"])
            if callable(cache_receipt.get("commit")):
                cache_receipt["commit"](after_replace=_rec_standalone)
            else:
                _rec_standalone()
            cache_receipt["published"] = True
            cache_receipt["tmp_path"] = None
        except Exception:
            if callable(cache_receipt.get("abort")):
                cache_receipt["abort"]()
            raise
    cache_out = None
    if cache_receipt is not None:
        cache_out = {k: v for k, v in cache_receipt.items() if k not in ("commit", "abort")}
        if staged and cache_receipt.get("tmp_path"):
            live_dst = _resolve_cache_path(scene, cache_path or (airflow_cfg or {}).get("cache_path"), staged=False)
            cache_out["_stage_commit"] = {
                "tmp_path": cache_receipt["tmp_path"],
                "dest_path": str(live_dst),
                "explicit_path": str(cache_path or (airflow_cfg or {}).get("cache_path") or ""),
            }
    return {
        "mode": "AIRFLOW_STANDALONE",
        "frames_simulated": max(1, int(frames)),
        **summ,
        "cache": cache_out,
    }
