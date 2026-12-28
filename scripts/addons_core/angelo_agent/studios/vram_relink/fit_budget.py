# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""FIT_BUDGET execution engine for ``vram_relink_ops`` (camera-adaptive single/packed/UDIM downscale & SubD clamp)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import time

from .._shared.fingerprint import assert_within_root
from .._shared.validation import make_error_receipt, make_measured_receipt
from ...v300_path_guard import require_write_path, safe_filename
from . import solver
from . import stabilizer as _stab

BACKUP_PROP = "angelo_vram_backup_v1"


def _detect_packed_ext(raw_bytes: bytes, fallback_fp: str, is_hdr: bool) -> str:
    """Detect the true image file extension from magic bytes so packed backups reload losslessly."""
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return ".webp"
    if raw_bytes.startswith(b"\x76\x2f\x31\x01"):
        return ".exr"
    if raw_bytes.startswith((b"II*\x00", b"MM\x00*")):
        return ".tif"
    if raw_bytes.startswith((b"#?RADIANCE", b"#?RGBE")):
        return ".hdr"
    if fallback_fp:
        suf = Path(fallback_fp).suffix.lower()
        if suf in {".png", ".jpg", ".jpeg", ".webp", ".exr", ".hdr", ".tif", ".tiff", ".bmp", ".tga"}:
            return suf
    return ".exr" if is_hdr else ".png"


def resolve_cache_dir(p: dict) -> Path:
    import os
    import bpy

    cache_dir_raw = p.get("cache_dir")
    if cache_dir_raw:
        return require_write_path(cache_dir_raw)
    if bpy.data.filepath:
        return Path(bpy.data.filepath).parent / "angelo_cache" / "vram"
    cwd = Path.cwd()
    # Unsaved scene launched from Finder/GUI can have cwd == "/" (read-only); use a persistent user cache
    # folder (NEVER ephemeral OS /tmp!) so cached files are never silently purged by OS temp cleanup.
    if str(cwd) != "/" and os.access(str(cwd), os.W_OK):
        return cwd / "angelo_cache" / "vram"
    return Path.home() / ".angelo" / "vram_cache"


def _blend_rel_str(abs_path: Path) -> str:
    """Return POSIX relative path inside the active .blend's folder if applicable, else empty string."""
    import bpy

    bfp = getattr(bpy.data, "filepath", "") or ""
    if not bfp:
        return ""
    try:
        return abs_path.resolve().relative_to(Path(bfp).resolve().parent).as_posix()
    except Exception:
        return ""


def _blender_filepath(abs_path: Path) -> str:
    """Use portable '//' Blender-relative path when inside the .blend folder so moving/renaming projects works."""
    rel = _blend_rel_str(abs_path)
    if rel:
        return "//" + rel
    return str(abs_path)


def _image_pixel_sha256(img) -> str:
    """Hash decoded image pixels so paint saved into packed images is detected even across PNG re-compression."""
    try:
        import numpy as np
        sz = tuple(getattr(img, "size", (0, 0)))
        if not (sz and sz[0] > 0 and sz[1] > 0):
            return ""
        ch = max(1, int(getattr(img, "channels", 4) or 4))
        n = int(sz[0]) * int(sz[1]) * ch
        buf = np.empty(n, dtype=np.float32)
        img.pixels.foreach_get(buf)
        if getattr(img, "is_float", False):
            raw = np.round(buf, 4).tobytes()
        else:
            raw = np.clip(np.rint(buf * 255.0), 0.0, 255.0).astype(np.uint8).tobytes()
        return hashlib.sha256(raw).hexdigest()
    except Exception:
        return ""


def _commit_nonclobbering(tmp_path: Path, target_path: Path, cache_dir: Path) -> tuple[Path, str]:
    """Move ``tmp_path`` into ``target_path`` without ever overwriting an artist-modified file."""
    gen_sha = solver.file_sha256(tmp_path)
    if target_path.exists():
        try:
            if solver.file_sha256(target_path) == gen_sha:
                tmp_path.unlink(missing_ok=True)
                return target_path, gen_sha
        except OSError:
            pass
        # Existing file differs (e.g., saved texture paint in this or another scene): allocate a fresh sibling path!
        stem, suf = target_path.stem, target_path.suffix
        cand = assert_within_root(cache_dir, target_path.parent / f"{stem}_{gen_sha[:8]}{suf}")
        n_idx = 2
        while cand.exists():
            try:
                if solver.file_sha256(cand) == gen_sha:
                    tmp_path.unlink(missing_ok=True)
                    return cand, gen_sha
            except OSError:
                pass
            cand = assert_within_root(cache_dir, target_path.parent / f"{stem}_{gen_sha[:8]}_{n_idx}{suf}")
            n_idx += 1
        tmp_path.replace(cand)
        return cand, gen_sha
    tmp_path.replace(target_path)
    return target_path, gen_sha


def run_fit_budget(scene, p: dict, *, dry_run: bool, budget_mb: float, t0: float):
    """Downscale oversized single, packed, and UDIM textures (camera-adaptive) and clamp viewport SubD."""
    import bpy

    prof_before = _stab.profile_scene_vram_v2(scene, engine=str(p.get("engine", "AUTO")))
    max_px = int(p.get("max_texture_px", 2048))
    max_sub = int(p.get("max_subsurf_level", 2))
    camera_adaptive = bool(p.get("camera_adaptive", True))
    include_packed_udim = bool(p.get("include_packed_udim", True))
    vp_only_subsurf = bool(p.get("viewport_only_subsurf", True))
    try:
        cache_dir = resolve_cache_dir(p)
    except Exception as exc:
        return make_error_receipt("vram_relink_ops", "PATH_REFUSED", str(exc), field="cache_dir")

    raw_bk = json.loads(scene.get(BACKUP_PROP) or "{}")
    if "images" not in raw_bk or "subsurf" not in raw_bk:
        legacy_sub = raw_bk.pop("_subsurf", {}) if isinstance(raw_bk.get("_subsurf"), dict) else {}
        backups = {"images": {k: v for k, v in raw_bk.items() if isinstance(v, dict)}, "subsurf": legacy_sub}
    else:
        backups = raw_bk
    img_backups = backups.setdefault("images", {})
    cam_dists = _stab.compute_image_camera_distances(scene) if camera_adaptive else {}

    plan, changed, cache_written, skipped_warnings = [], [], [], []
    est_saved_mb = 0.0
    candidates = []

    for img in bpy.data.images:
        if (
            img.name in {"Render Result", "Viewer Node"}
            or img.source not in {"FILE", "TILED"}
            or int(getattr(img, "users", 1) or 0) == 0
        ):
            continue
        if getattr(img, "is_dirty", False):
            skipped_warnings.append({
                "code": "VRAM_SKIP_DIRTY_IMAGE", "severity": "warn",
                "msg": f"Skipped unsaved dirty image '{img.name}' to avoid discarding texture paint edits.",
            })
            continue
        is_packed = img.packed_file is not None
        # Never strip packed originals from an unsaved .blend without an explicit cache_dir:
        # keep the packed original safely embedded until the artist saves the project file!
        if is_packed and not getattr(bpy.data, "filepath", "") and not p.get("cache_dir"):
            skipped_warnings.append({
                "code": "VR_PACKED_UNSAVED_SCENE", "severity": "warn",
                "msg": f"Skipped packed image '{img.name}' in unsaved .blend; save the .blend first so packed originals stay beside your project.",
            })
            continue
        is_udim = img.source == "TILED"
        if (is_packed or is_udim) and not include_packed_udim:
            skipped_warnings.append({"code": "VRAM_SKIP_PACKED_OR_UDIM", "severity": "info", "msg": f"Skipped packed/UDIM image '{img.name}'."})
            continue
        eff_max_px = _stab.adaptive_target_px(max_px, cam_dists.get(img.name), camera_adaptive=camera_adaptive)
        cs = getattr(getattr(img, "colorspace_settings", None), "name", "sRGB")

        if is_udim:
            tpaths = _stab._udim_tile_paths(img)
            if not tpaths:
                continue
            saved_udim = 0.0
            all_tile_jobs = []
            has_oversized = False
            any_hdr_tile = False
            for tnum, tp in tpaths:
                hdr = solver.read_image_header_info(tp) if tp.is_file() else None
                if not hdr:
                    continue
                t_hdr = bool(hdr["is_float"])
                any_hdr_tile = any_hdr_tile or t_hdr
                if max(hdr["width"], hdr["height"]) > eff_max_px:
                    has_oversized = True
                    sc = float(eff_max_px) / float(max(hdr["width"], hdr["height"]))
                    nw, nh = max(16, int(round(hdr["width"] * sc))), max(16, int(round(hdr["height"] * sc)))
                    mb_o = solver.estimate_image_vram_mb(hdr["width"], hdr["height"], channels=hdr["channels"], bit_depth=hdr["bit_depth"], is_float=t_hdr, colorspace=cs, engine=prof_before["engine"])
                    mb_n = solver.estimate_image_vram_mb(nw, nh, channels=hdr["channels"], bit_depth=hdr["bit_depth"], is_float=t_hdr, colorspace=cs, engine=prof_before["engine"])
                    saved_udim += max(0.0, mb_o - mb_n)
                    all_tile_jobs.append((tnum, tp, hdr["width"], hdr["height"], nw, nh, t_hdr, True))
                else:
                    # Keep already-small tiles in the downscaled UDIM folder so no tile goes missing!
                    all_tile_jobs.append((tnum, tp, hdr["width"], hdr["height"], hdr["width"], hdr["height"], t_hdr, False))
            if has_oversized and all_tile_jobs:
                candidates.append((saved_udim, "UDIM", img, (all_tile_jobs, any_hdr_tile), 0, 0, eff_max_px, eff_max_px, cs, any_hdr_tile, False))
            continue

        has_data = bool(getattr(img, "has_data", False))
        cur_w, cur_h = (int(img.size[0]), int(img.size[1])) if has_data else (0, 0)
        src_p = _stab._resolve_id_path(img)
        hdr = None
        if cur_w == 0 and is_packed and getattr(img.packed_file, "data", None):
            hdr = solver.read_image_header_bytes(bytes(img.packed_file.data[:65536]))
        if hdr is None and src_p and src_p.is_file():
            hdr = solver.read_image_header_info(src_p)
        if cur_w == 0 and hdr:
            cur_w, cur_h = hdr["width"], hdr["height"]
        if max(cur_w, cur_h) <= eff_max_px:
            continue
        sc = float(eff_max_px) / float(max(cur_w, cur_h))
        new_w, new_h = max(16, int(round(cur_w * sc))), max(16, int(round(cur_h * sc)))
        # Never call img.is_float when not has_data (decodes full image into RAM -> OOM!)
        is_hdr = (
            (bool(getattr(img, "is_float", False)) if has_data else False)
            or (hdr is not None and bool(hdr.get("is_float", False)))
            or (src_p is not None and src_p.suffix.lower() in {".exr", ".hdr"})
        )
        bd = 32 if is_hdr else (hdr.get("bit_depth", 8) if hdr else 8)
        mb_old = solver.estimate_image_vram_mb(cur_w, cur_h, bit_depth=bd, is_float=is_hdr, colorspace=cs, engine=prof_before["engine"])
        mb_new = solver.estimate_image_vram_mb(new_w, new_h, bit_depth=bd, is_float=is_hdr, colorspace=cs, engine=prof_before["engine"])
        candidates.append((max(0.0, mb_old - mb_new), "SINGLE", img, src_p, cur_w, cur_h, new_w, new_h, cs, is_hdr, is_packed))

    candidates.sort(key=lambda item: -item[0])
    remaining_over = max(0.0, prof_before["total_mb"] - budget_mb)
    enforce_max_px = p.get("max_texture_px") is not None

    for saved, mode, img, src_ref, cur_w, cur_h, new_w, new_h, cs, is_hdr, is_packed in candidates:
        if not enforce_max_px and remaining_over <= 0.0:
            break
        est_saved_mb += saved
        remaining_over -= saved
        if mode == "UDIM":
            all_tile_jobs, any_hdr_tile = src_ref
            scaled_cnt = sum(1 for item in all_tile_jobs if item[7])
            plan.append({
                "action": "DOWNSCALE_UDIM", "target": img.name,
                "tiles_scaled": scaled_cnt, "tiles_total": len(all_tile_jobs),
                "target_px": new_w, "saved_mb": round(saved, 3),
            })
            if not dry_run:
                udim_sig = hashlib.sha256("|".join(
                    f"{tnum}:{solver.file_sha256(tp) if tp.is_file() else str(tp)}" for tnum, tp, *_ in all_tile_jobs
                ).encode("utf-8")).hexdigest()[:12]
                orig_tok = _stab._udim_token(str(getattr(img, "filepath", "") or "")) or "<UDIM>"
                if img.name not in img_backups:
                    img_backups[img.name] = {
                        "filepath": img.filepath, "colorspace": cs,
                        "alpha_mode": getattr(img, "alpha_mode", "STRAIGHT"),
                        "packed": False, "is_udim": True,
                    }
                    scene[BACKUP_PROP] = json.dumps(backups, sort_keys=True)
                ext = ".exr" if any_hdr_tile else ".png"
                stem = safe_filename(img.name, fallback="tile")
                # Generate ALL tiles into a disposable staging directory first so we never leave half-populated
                # UDIM folders or overwrite artist-painted tiles in _gen / _gen2 folders!
                stage_dir = assert_within_root(
                    cache_dir, cache_dir / f".tmp_udim_{stem}_{udim_sig}_{os.getpid()}",
                )
                stage_dir.mkdir(parents=True, exist_ok=True)
                staged_tiles = []
                try:
                    for tnum, tp, _tw, _th, nw, nh, t_hdr, needs_scale in all_tile_jobs:
                        tmp_tile = assert_within_root(stage_dir, stage_dir / f"{stem}.{tnum}{ext}")
                        if not needs_scale and tp.suffix.lower() == ext:
                            shutil.copy2(tp, tmp_tile)
                        elif not _stab.resize_image_streaming(tp, tmp_tile, nw, nh, is_hdr=any_hdr_tile):
                            tmp_im = bpy.data.images.load(str(tp), check_existing=False)
                            try:
                                if needs_scale:
                                    tmp_im.scale(nw, nh)
                                tmp_im.filepath_raw = str(tmp_tile)
                                tmp_im.file_format = "OPEN_EXR" if any_hdr_tile else "PNG"
                                tmp_im.save()
                            finally:
                                bpy.data.images.remove(tmp_im)
                        staged_tiles.append((tnum, tmp_tile, solver.file_sha256(tmp_tile)))

                    base_udim_name = f"udim_{stem}_{udim_sig}_{new_w}"
                    chosen_dir = None
                    for idx in range(0, 100):
                        sfx = "" if idx == 0 else ("_gen" if idx == 1 else f"_gen{idx}")
                        cand_dir = assert_within_root(cache_dir, cache_dir / f"{base_udim_name}{sfx}")
                        conflict = False
                        for tnum, _tmp_p, gen_sha in staged_tiles:
                            existing_tile = cand_dir / f"{stem}.{tnum}{ext}"
                            if existing_tile.exists() and solver.file_sha256(existing_tile) != gen_sha:
                                conflict = True
                                break
                        if not conflict:
                            chosen_dir = cand_dir
                            break
                    if chosen_dir is None:
                        chosen_dir = assert_within_root(cache_dir, cache_dir / f"{base_udim_name}_gen_{os.getpid()}")
                    chosen_dir.mkdir(parents=True, exist_ok=True)
                    udim_dir = chosen_dir

                    tile_hashes = {}
                    for tnum, tmp_tile, gen_sha in staged_tiles:
                        dst_tile = assert_within_root(udim_dir, udim_dir / f"{stem}.{tnum}{ext}")
                        tmp_tile.replace(dst_tile)
                        tile_hashes[str(tnum)] = gen_sha
                        cache_written.append(f"write_file:{dst_tile}")
                finally:
                    shutil.rmtree(stage_dir, ignore_errors=True)
                udim_pattern_abs = udim_dir / f"{stem}.{orig_tok}{ext}"
                img_backups[img.name]["derived_path"] = str(udim_pattern_abs)
                img_backups[img.name]["derived_rel"] = _blend_rel_str(udim_dir)
                img_backups[img.name]["derived_tile_hashes"] = tile_hashes
                scene[BACKUP_PROP] = json.dumps(backups, sort_keys=True)
                img.filepath = _blender_filepath(udim_pattern_abs)
                img.reload()
                img.colorspace_settings.name = cs
                changed.append(img.name)
            continue

        plan.append({
            "action": "DOWNSCALE_IMAGE", "target": img.name, "from": [cur_w, cur_h], "to": [new_w, new_h],
            "saved_mb": round(saved, 3), "packed": is_packed, "camera_dist_m": round(cam_dists[img.name], 2) if img.name in cam_dists else None,
            "format": "OPEN_EXR" if is_hdr else "PNG",
        })
        if not dry_run:
            cache_dir.mkdir(parents=True, exist_ok=True)
            orig_fp = img.filepath
            orig_alpha = getattr(img, "alpha_mode", "STRAIGHT")
            safe_stem = safe_filename(img.name, fallback="image")
            orig_backup_path = ""
            orig_backup_rel = ""
            if is_packed:
                raw_bytes = bytes(img.packed_file.data)
                orig_sha = hashlib.sha256(raw_bytes).hexdigest()
                orig_ext = _detect_packed_ext(raw_bytes, orig_fp, is_hdr)
                unpack_dir = assert_within_root(cache_dir, cache_dir / "packed_originals")
                unpack_dir.mkdir(parents=True, exist_ok=True)
                orig_backup_p = assert_within_root(unpack_dir, unpack_dir / f"{safe_stem}_{orig_sha[:12]}_orig{orig_ext}")
                if not orig_backup_p.exists():
                    orig_backup_p.write_bytes(raw_bytes)
                orig_backup_path = str(orig_backup_p)
                orig_backup_rel = _blend_rel_str(orig_backup_p)
                src_ref = orig_backup_p
            else:
                orig_sha = solver.file_sha256(src_ref) if (src_ref and src_ref.is_file()) else ""

            if img.name not in img_backups:
                img_backups[img.name] = {
                    "filepath": orig_fp, "colorspace": cs, "alpha_mode": orig_alpha,
                    "sha256": orig_sha, "packed": is_packed,
                    "packed_backup_path": orig_backup_path, "packed_backup_rel": orig_backup_rel,
                }
                # Persist backup incrementally before mutating img so mid-run failures never lose restore state
                scene[BACKUP_PROP] = json.dumps(backups, sort_keys=True)
            ext = ".exr" if is_hdr else ".png"
            # Include content SHA-256 prefix so two scenes in the same folder with same-named textures never collide,
            # and write via temp + non-clobbering commit so artist-painted derived textures are NEVER overwritten!
            hash_tag = orig_sha[:12] if orig_sha else hashlib.sha256(f"{orig_fp}|{img.name}".encode("utf-8")).hexdigest()[:12]
            derived_target = assert_within_root(cache_dir, cache_dir / f"{safe_stem}_{hash_tag}_{new_w}x{new_h}{ext}")
            tmp_derived = assert_within_root(cache_dir, cache_dir / f".tmp_{safe_stem}_{hash_tag}_{new_w}x{new_h}{ext}")
            if not _stab.resize_image_streaming(src_ref, tmp_derived, new_w, new_h, is_hdr=is_hdr):
                copy_img = img.copy()
                try:
                    copy_img.scale(new_w, new_h)
                    copy_img.filepath_raw = str(tmp_derived)
                    copy_img.file_format = "OPEN_EXR" if is_hdr else "PNG"
                    copy_img.save()
                finally:
                    bpy.data.images.remove(copy_img)
            derived, derived_sha = _commit_nonclobbering(tmp_derived, derived_target, cache_dir)
            img_backups[img.name]["derived_path"] = str(derived)
            img_backups[img.name]["derived_rel"] = _blend_rel_str(derived)
            img_backups[img.name]["derived_sha256"] = derived_sha
            scene[BACKUP_PROP] = json.dumps(backups, sort_keys=True)
            cache_written.append(f"write_file:{derived}")
            if is_packed:
                try:
                    img.unpack(method="REMOVE")
                except Exception:
                    pass
            img.filepath = _blender_filepath(derived)
            img.reload()
            img.colorspace_settings.name = cs
            if hasattr(img, "alpha_mode"):
                img.alpha_mode = orig_alpha
            px_sha = _image_pixel_sha256(img)
            if px_sha:
                img_backups[img.name]["derived_pixel_sha256"] = px_sha
                scene[BACKUP_PROP] = json.dumps(backups, sort_keys=True)
            # Release decoded CPU pixel buffer so Stabilize doesn't keep every downscaled image resident in RAM
            try:
                if hasattr(img, "buffers_free") and not getattr(img, "is_dirty", False):
                    img.buffers_free()
            except Exception:
                pass
            changed.append(img.name)

    sub_backups = backups.setdefault("subsurf", {})
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        for mod in obj.modifiers:
            if mod.type != "SUBSURF":
                continue
            target_vp = min(mod.levels, max_sub)
            target_rn = mod.render_levels if vp_only_subsurf else min(mod.render_levels, max_sub)
            if mod.levels != target_vp or mod.render_levels != target_rn:
                key = f"{obj.name}:{mod.name}"
                plan.append({"action": "CLAMP_SUBSURF", "target": key, "from": [mod.levels, mod.render_levels], "to": [target_vp, target_rn], "viewport_only": vp_only_subsurf})
                if not dry_run:
                    if key not in sub_backups:
                        sub_backups[key] = [int(mod.levels), int(mod.render_levels)]
                    mod.levels = target_vp
                    mod.render_levels = target_rn
                    changed.append(obj.name)

    if not dry_run:
        scene[BACKUP_PROP] = json.dumps(backups, sort_keys=True)

    prof_after = _stab.profile_scene_vram_v2(scene, engine=prof_before["engine"]) if not dry_run else prof_before
    est_after = prof_after["total_mb"] if not dry_run else round(max(0.0, prof_before["total_mb"] - est_saved_mb), 3)
    return make_measured_receipt(
        "vram_relink_ops", "FIT_BUDGET",
        measured={
            "dry_run": dry_run, "budget_mb": budget_mb, "camera_adaptive": camera_adaptive,
            "viewport_only_subsurf": vp_only_subsurf, "total_before_mb": prof_before["total_mb"],
            "total_after_mb": est_after, "saved_mb": round(est_saved_mb, 3),
            "fits": est_after <= budget_mb, "plan": plan[:24],
        },
        changed=changed[:16], warnings=skipped_warnings[:8], external_effects=cache_written[:16],
        scene_changed=not dry_run and bool(changed), undo_steps=1 if (not dry_run and changed) else 0,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )
