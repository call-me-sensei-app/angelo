# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``vram_relink_ops`` (Heavy-Scene Stabilizer, VRAM Doctor, Lighting Guard & Relinker)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time

from .._shared.fingerprint import mesh_dedup_hash_from_blender_mesh
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from . import deps as _deps
from . import fit_budget as _fit
from . import lighting_guard as _lguard
from . import solver
from . import stabilizer as _stab
from .spec import VRAM_RELINK_SCHEMA

_ALLOWED_KEYS = frozenset(VRAM_RELINK_SCHEMA["properties"].keys())
_BACKUP_PROP = _fit.BACKUP_PROP
_DEDUPE_PROP = "angelo_dedupe_backup_v1"

# Re-export for any existing callers
_resolve_id_path = _stab._resolve_id_path
_profile_scene_vram = _stab.profile_scene_vram_v2
_collect_all_dependencies = _deps.collect_all_dependencies
_run_fit_budget = _fit.run_fit_budget



def apply_vram_relink_ops(context, operation):
    """Execute ``vram_relink_ops`` live."""
    import bpy

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "vram_relink_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    if scene is None:
        return make_error_receipt("vram_relink_ops", "VALIDATION", "No active scene")

    dry_run = bool(p.get("dry_run", True))
    budget_mb = float(p.get("budget_mb", 8192.0))

    if op in {"INSPECT", "DIAGNOSE"}:
        prof = _stab.profile_scene_vram_v2(scene, engine=str(p.get("engine", "AUTO")))
        deps = _deps.collect_all_dependencies()
        missing = [{"kind": d["kind"], "id": d["id_name"], "path": str(d["path"])} for d in deps if not d["exists"]]
        light_rep = _lguard.audit_scene_lights(scene)
        fits = prof["total_mb"] <= budget_mb
        warnings = list(light_rep.get("warnings") or [])
        if not fits:
            warnings.append({
                "code": "VR_OVER_BUDGET", "severity": "warn",
                "msg": f"Estimated {prof['total_mb']} MB exceeds budget {budget_mb} MB.",
                "fix": {"kind": "vram_relink_ops", "operation": "STABILIZE_SCENE", "budget_mb": budget_mb, "dry_run": True},
            })
        if missing:
            warnings.append({
                "code": "VR_MISSING_DEPS", "severity": "warn",
                "msg": f"{len(missing)} external asset dependency file(s) missing.",
                "fix": {"kind": "vram_relink_ops", "operation": "AUDIT_DEPS"},
            })
        return make_measured_receipt(
            "vram_relink_ops", op,
            measured={**prof, "budget_mb": budget_mb, "fits": fits, "dep_count": len(deps), "missing_count": len(missing), "missing": missing[:10]},
            warnings=warnings[:12], scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "LIGHT_AUDIT":
        rep = _lguard.audit_scene_lights(scene)
        return make_measured_receipt(
            "vram_relink_ops", op, measured={k: v for k, v in rep.items() if k != "warnings"},
            warnings=rep.get("warnings") or [], scene_changed=False, undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "STABILIZE_LIGHTS":
        res = _lguard.stabilize_scene_lights(
            scene, max_shadow_lights=int(p.get("max_shadow_lights", 64)),
            light_distance_m=float(p.get("light_distance_m", 50.0)), dry_run=dry_run,
        )
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "vram_relink_ops", op, measured=res, changed=ch[:16],
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "DEDUPE_IMAGES":
        res = _stab.dedupe_images(scene, dry_run=dry_run)
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "vram_relink_ops", op, measured=res, changed=ch[:16],
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CONFIGURE_TEXTURE_CACHE":
        res = _stab.configure_texture_cache(
            scene, enable_tx_cache=bool(p.get("enable_tx_cache", True)),
            cycles_texture_limit=str(p.get("cycles_texture_limit", "OFF")),
            gl_texture_limit=str(p.get("gl_texture_limit", "OFF")),
            undo_memory_mb=int(p.get("undo_memory_mb", 0)), dry_run=dry_run,
        )
        ch = res.pop("changed", [])
        return make_measured_receipt(
            "vram_relink_ops", op, measured=res, changed=ch[:16],
            scene_changed=not dry_run and bool(ch), undo_steps=1 if (not dry_run and ch) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "VIEWPORT_LOD_PROXY":
        from ...perf_deep_exr_ops import execute_heavy_scene_perf
        vp_sub = int(p.get("max_subsurf_level", 1))
        dist_lim = float(p.get("proxy_distance_m", 25.0))
        if dry_run:
            from ...perf_deep_exr_helpers import estimate_evaluated_polys
            thresh = int(p.get("proxy_poly_threshold", 50000))
            cam = getattr(scene, "camera", None)
            cam_loc = cam.matrix_world.translation if cam is not None else None
            cands = []
            for o in scene.objects:
                if o.type != "MESH" or estimate_evaluated_polys(o) < thresh:
                    continue
                if cam_loc is not None and dist_lim > 0.0:
                    if _stab._point_to_obj_aabb_distance(cam_loc, o) < dist_lim:
                        continue
                cands.append(o.name)
            return make_measured_receipt(
                "vram_relink_ops", op,
                measured={"dry_run": True, "candidate_proxy_objects": len(cands), "candidates": cands[:20], "viewport_simplify_subdiv": vp_sub, "proxy_distance_m": dist_lim},
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        res = execute_heavy_scene_perf(scene, {
            "operation": "PROXY_OPTIMIZE",
            "poly_threshold": int(p.get("proxy_poly_threshold", 50000)),
            "suppress_modifiers": bool(p.get("suppress_modifiers", True)),
            "viewport_simplify_subdiv": vp_sub,
            "camera_distance_m": float(p.get("proxy_distance_m", 25.0)) if float(p.get("proxy_distance_m", 25.0)) > 0.0 else None,
        })
        return make_measured_receipt(
            "vram_relink_ops", op, measured={"dry_run": False, **res},
            scene_changed=bool(res.get("proxied_objects") or res.get("modifiers_suppressed")),
            undo_steps=1, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "FIT_BUDGET":
        return _run_fit_budget(scene, p, dry_run=dry_run, budget_mb=budget_mb, t0=t0)

    if op == "DEDUPE_MESHES":
        q_m = float(p.get("quantize_m", 1e-4))
        release_mem = bool(p.get("release_memory", False))
        by_hash: dict[str, list] = {}
        for obj in scene.objects:
            if obj.type != "MESH" or obj.data is None or obj.data.library is not None:
                continue
            h = mesh_dedup_hash_from_blender_mesh(obj.data, quantize_m=q_m)
            by_hash.setdefault(h, []).append(obj)

        deduped = []
        backup_map = json.loads(scene.get(_DEDUPE_PROP) or "{}")
        changed = []
        freed_meshes = 0
        for h, objs in sorted(by_hash.items()):
            if len(objs) < 2:
                continue
            canon = objs[0].data
            for dup_obj in objs[1:]:
                if dup_obj.data is canon:
                    continue
                deduped.append({"object": dup_obj.name, "from_mesh": dup_obj.data.name, "to_mesh": canon.name, "hash": h[:12]})
                if not dry_run:
                    old_mesh = dup_obj.data
                    dup_obj.data = canon
                    if release_mem:
                        old_mesh.use_fake_user = False
                        if old_mesh.users == 0:
                            bpy.data.meshes.remove(old_mesh)
                            freed_meshes += 1
                    else:
                        old_mesh.use_fake_user = True
                        backup_map.setdefault(dup_obj.name, old_mesh.name)
                    changed.append(dup_obj.name)
        if not dry_run and backup_map and not release_mem:
            scene[_DEDUPE_PROP] = json.dumps(backup_map, sort_keys=True)
        return make_measured_receipt(
            "vram_relink_ops", op,
            measured={"dry_run": dry_run, "deduped_count": len(deduped), "release_memory": release_mem, "freed_meshes": freed_meshes, "groups": deduped[:16]},
            changed=changed[:16], scene_changed=not dry_run and bool(changed),
            undo_steps=1 if (not dry_run and changed) else 0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "STABILIZE_SCENE":
        # Validate cache_dir BEFORE mutating preferences/texture cache so bad paths fail cleanly with zero side effects!
        try:
            _fit.resolve_cache_dir(p)
        except Exception as exc:
            return make_error_receipt("vram_relink_ops", "PATH_REFUSED", str(exc), field="cache_dir")
        prof_before = _stab.profile_scene_vram_v2(scene, engine=str(p.get("engine", "AUTO")))
        img_ded = _stab.dedupe_images(scene, dry_run=dry_run)
        gl_lim = str(p.get("gl_texture_limit") or "OFF")
        tex_cfg = _stab.configure_texture_cache(
            scene, enable_tx_cache=bool(p.get("enable_tx_cache", True)),
            cycles_texture_limit=str(p.get("cycles_texture_limit", "OFF")),
            gl_texture_limit=gl_lim,
            undo_memory_mb=int(p.get("undo_memory_mb", 0)), dry_run=dry_run,
        )
        l_stab = _lguard.stabilize_scene_lights(
            scene, max_shadow_lights=int(p.get("max_shadow_lights", 64)),
            light_distance_m=float(p.get("light_distance_m", 50.0)), dry_run=dry_run,
        )
        fit_rec = _run_fit_budget(scene, p, dry_run=dry_run, budget_mb=budget_mb, t0=t0)
        ded_rec = apply_vram_relink_ops(context, {"kind": "vram_relink_ops", "parameters": {
            "operation": "DEDUPE_MESHES", "dry_run": dry_run,
            "release_memory": bool(p.get("release_memory", False)),
            "quantize_m": float(p.get("quantize_m", 1e-4)),
        }})
        vp_rec = apply_vram_relink_ops(context, {"kind": "vram_relink_ops", "parameters": {
            "operation": "VIEWPORT_LOD_PROXY", "dry_run": dry_run,
            "max_subsurf_level": int(p.get("max_subsurf_level", 1)),
            "proxy_poly_threshold": int(p.get("proxy_poly_threshold", 50000)),
            "proxy_distance_m": float(p.get("proxy_distance_m", 25.0)),
            "suppress_modifiers": bool(p.get("suppress_modifiers", True)),
        }})
        sub_warnings = list(fit_rec.get("warnings") or [])
        if not fit_rec.get("ok", True):
            sub_warnings.append({"code": "VR_FIT_BUDGET_FAILED", "severity": "error", "msg": str(fit_rec.get("error") or "FIT_BUDGET step failed")})
        prof_after = _stab.profile_scene_vram_v2(scene, engine=prof_before["engine"]) if not dry_run else prof_before
        return make_measured_receipt(
            "vram_relink_ops", op,
            measured={
                "dry_run": dry_run,
                "total_before_mb": prof_before["total_mb"],
                "total_after_mb": prof_after["total_mb"],
                "images_deduped": img_ded["deduped_count"],
                "meshes_deduped": (ded_rec.get("measured") or {}).get("deduped_count", 0),
                "shadows_disabled": l_stab["shadows_disabled"],
                "texture_cache_changes": len(tex_cfg["plan"]),
                "fit_budget": fit_rec.get("measured"),
                "viewport_proxy": vp_rec.get("measured"),
            },
            warnings=sub_warnings[:12],
            external_effects=list(fit_rec.get("external_effects") or [])[:16],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "RESTORE":
        raw_bk = json.loads(scene.get(_BACKUP_PROP) or "{}")
        if "images" in raw_bk or "subsurf" in raw_bk:
            img_bk, sub_bk = raw_bk.get("images") or {}, raw_bk.get("subsurf") or {}
        else:
            sub_bk = raw_bk.get("_subsurf") or {}
            img_bk = {k: v for k, v in raw_bk.items() if k != "_subsurf" and isinstance(v, dict)}
        dedupe_bk = json.loads(scene.get(_DEDUPE_PROP) or "{}")
        l_preview = _lguard.restore_scene_lights(scene, dry_run=True)
        t_preview = _stab.restore_texture_cache(scene, dry_run=True)
        proxy_plan = []
        try:
            from ...v30_anim_comp_spec import HEAVY_PROXY_PROP
            if HEAVY_PROXY_PROP in scene:
                proxy_plan.append({"action": "RESTORE_VIEWPORT_PROXIES", "target": "scene"})
        except Exception:
            pass
        plan = (
            [{"action": "RESTORE_IMAGE", "target": k} for k in sorted(img_bk)]
            + [{"action": "RESTORE_SUBSURF", "target": k} for k in sorted(sub_bk)]
            + [{"action": "RESTORE_MESH", "target": k} for k in sorted(dedupe_bk)]
            + [{"action": "RESTORE_LIGHT", "target": k} for k in l_preview.get("changed") or ()]
            + [{"action": "RESTORE_TEX_CACHE", "target": k} for k in t_preview.get("changed") or ()]
            + proxy_plan
        )
        restored = []
        sha_mismatches = []
        skipped_dirty = []
        missing_backups = []
        if not dry_run:
            bfp = getattr(bpy.data, "filepath", "") or ""
            blend_dir = Path(bfp).resolve().parent if bfp else None

            def _resolve_portable_file(abs_s: str, rel_s: str):
                if blend_dir is not None and rel_s:
                    cand = blend_dir / rel_s
                    if cand.is_file():
                        return cand
                if abs_s:
                    try:
                        p_abs = Path(bpy.path.abspath(abs_s))
                        if p_abs.is_file():
                            return p_abs
                    except Exception:
                        pass
                    p_raw = Path(abs_s)
                    if p_raw.is_file():
                        return p_raw
                return None

            for img_name, info in list(img_bk.items()):
                img = bpy.data.images.get(img_name)
                if img is None:
                    continue
                if getattr(img, "is_dirty", False):
                    skipped_dirty.append(img_name)
                    continue
                # Check if artist painted & SAVED over the downscaled image/tiles (on disk OR inside packed_file.data!)
                derived_modified = False
                if info.get("is_udim") and isinstance(info.get("derived_tile_hashes"), dict):
                    tile_map = info["derived_tile_hashes"]
                    exp_vals = set(tile_map.values())
                    pfiles = list(getattr(img, "packed_files", ()) or ())
                    for pf in pfiles:
                        pobj = getattr(pf, "packed_file", None)
                        raw = getattr(pobj, "data", None) if pobj is not None else getattr(pf, "data", None)
                        if raw is None:
                            continue
                        p_sha = hashlib.sha256(bytes(raw)).hexdigest()
                        tkey = str(getattr(pf, "tile_number", "") or "")
                        exp_for_tile = tile_map.get(tkey) if tkey else None
                        if exp_for_tile:
                            if p_sha != exp_for_tile:
                                derived_modified = True
                                break
                        elif exp_vals and p_sha not in exp_vals:
                            derived_modified = True
                            break
                    if not derived_modified:
                        cur_p = _resolve_id_path(img)
                        tok = _stab._udim_token(str(getattr(img, "filepath", "") or "")) or "<UDIM>"
                        if cur_p is not None:
                            for tnum, exp_sha in tile_map.items():
                                tp = Path(str(cur_p).replace(tok, str(tnum)))
                                if tp.is_file() and exp_sha and solver.file_sha256(tp) != exp_sha:
                                    derived_modified = True
                                    break
                elif info.get("derived_sha256"):
                    if img.packed_file is not None:
                        packed_sha = hashlib.sha256(bytes(img.packed_file.data)).hexdigest()
                        if packed_sha != info["derived_sha256"]:
                            exp_px_sha = info.get("derived_pixel_sha256") or ""
                            if exp_px_sha:
                                cur_px_sha = _fit._image_pixel_sha256(img)
                                if not cur_px_sha or cur_px_sha != exp_px_sha:
                                    derived_modified = True
                            else:
                                derived_modified = True
                    # Also check on-disk derived file (catches Image.save() writing painted pixels to disk even when packed!)
                    if not derived_modified:
                        cur_p = _resolve_id_path(img) or _resolve_portable_file(info.get("derived_path", ""), info.get("derived_rel", ""))
                        if cur_p is not None and cur_p.is_file() and solver.file_sha256(cur_p) != info["derived_sha256"]:
                            derived_modified = True
                if derived_modified:
                    skipped_dirty.append(img_name)
                    continue

                if info.get("packed"):
                    bk_p = _resolve_portable_file(info.get("packed_backup_path", ""), info.get("packed_backup_rel", ""))
                    if bk_p is None:
                        missing_backups.append(img_name)
                        continue
                    # If user ran Pack Resources after Stabilize, img.packed_file blocks img.reload() until unpacked!
                    if img.packed_file is not None or bool(getattr(img, "packed_files", None)):
                        try:
                            img.unpack(method="REMOVE")
                        except Exception:
                            pass
                    img.filepath = str(bk_p)
                    img.reload()
                    if not (img.size and img.size[0] > 0):
                        missing_backups.append(img_name)
                        continue
                    try:
                        img.pack()
                    except Exception:
                        pass
                    img.filepath = info.get("filepath", "")
                else:
                    orig_fp = info.get("filepath", "")
                    if info.get("is_udim"):
                        # Verify at least one UDIM tile exists before replacing
                        orig_p_raw = Path(bpy.path.abspath(orig_fp)) if orig_fp else None
                        tok = _stab._udim_token(orig_fp) or "<UDIM>"
                        tiles = list(getattr(img, "tiles", ()) or ())
                        any_tile = orig_p_raw is not None and (
                            any(Path(str(orig_p_raw).replace(tok, str(t.number))).is_file() for t in tiles)
                            if tiles else orig_p_raw.is_file()
                        )
                        if not any_tile:
                            missing_backups.append(img_name)
                            continue
                    else:
                        orig_p = Path(bpy.path.abspath(orig_fp)) if orig_fp else None
                        if orig_p is None or not orig_p.is_file():
                            missing_backups.append(img_name)
                            continue
                        if info.get("sha256") and solver.file_sha256(orig_p) != info["sha256"]:
                            sha_mismatches.append(img_name)
                    if img.packed_file is not None or bool(getattr(img, "packed_files", None)):
                        try:
                            img.unpack(method="REMOVE")
                        except Exception:
                            pass
                    img.filepath = orig_fp
                    img.reload()
                    if not (img.size and img.size[0] > 0):
                        missing_backups.append(img_name)
                        continue
                img.colorspace_settings.name = info.get("colorspace", "sRGB")
                if hasattr(img, "alpha_mode"):
                    img.alpha_mode = info.get("alpha_mode", "STRAIGHT")
                img_bk.pop(img_name, None)
                restored.append(img_name)
            for key, lvls in sub_bk.items():
                oname, mname = key.split(":", 1)
                obj = bpy.data.objects.get(oname)
                if obj is not None and mname in obj.modifiers:
                    obj.modifiers[mname].levels = int(lvls[0])
                    obj.modifiers[mname].render_levels = int(lvls[1])
                    restored.append(key)
            for oname, mname in dedupe_bk.items():
                obj = bpy.data.objects.get(oname)
                mesh = bpy.data.meshes.get(mname)
                if obj is not None and mesh is not None:
                    obj.data = mesh
                    mesh.use_fake_user = False
                    restored.append(oname)
            if img_bk:
                scene[_BACKUP_PROP] = json.dumps({"images": img_bk, "subsurf": {}}, sort_keys=True)
            else:
                scene.pop(_BACKUP_PROP, None)
            scene.pop(_DEDUPE_PROP, None)
            l_res = _lguard.restore_scene_lights(scene, dry_run=False)
            t_res = _stab.restore_texture_cache(scene, dry_run=False)
            restored.extend(l_res.get("changed") or [])
            restored.extend(t_res.get("changed") or [])
            try:
                from ...perf_deep_exr_ops import execute_heavy_scene_perf
                from ...v30_anim_comp_spec import HEAVY_PROXY_PROP
                if HEAVY_PROXY_PROP in scene:
                    pr = execute_heavy_scene_perf(scene, {"operation": "RESTORE_FULL"})
                    if pr.get("restored_objects") or pr.get("restored_modifiers"):
                        restored.append("viewport_proxies")
            except Exception:
                pass
        restore_warnings = [
            {
                "code": "VRAM_RESTORE_SKIP_DIRTY", "severity": "warn",
                "msg": f"Skipped restoring modified/dirty image '{nm}' to preserve texture paint edits.",
            }
            for nm in skipped_dirty
        ] + [
            {
                "code": "VRAM_RESTORE_BACKUP_MISSING", "severity": "error",
                "msg": f"Original/backup file missing for image '{nm}'; kept backup entry intact without overwriting image.",
            }
            for nm in missing_backups
        ]
        if not dry_run and missing_backups and not restored:
            return make_error_receipt(
                "vram_relink_ops", "NOT_FOUND",
                f"Could not restore {len(missing_backups)} image(s) because their original/backup files are missing: {', '.join(missing_backups[:6])}",
            )
        return make_measured_receipt(
            "vram_relink_ops", op,
            measured={
                "dry_run": dry_run, "plan": plan[:24], "restored": restored,
                "sha_mismatches": sha_mismatches, "skipped_dirty": skipped_dirty,
                "missing_backups": missing_backups,
            },
            warnings=restore_warnings[:12],
            changed=restored[:16] if not dry_run else [],
            scene_changed=not dry_run and bool(restored),
            undo_steps=1 if (not dry_run and restored) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    dep_res = _deps.handle_dep_ops(op, p, dry_run=dry_run, t0=t0)
    if dep_res is not None:
        return dep_res

    return make_error_receipt("vram_relink_ops", "UNSUPPORTED_OP", f"Unknown vram_relink_ops op: {op}", field="operation")


__all__ = ("apply_vram_relink_ops",)
