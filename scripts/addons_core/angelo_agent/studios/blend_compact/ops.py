# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``blend_compact_ops`` (Compact .blend & .angelo Scene Codec)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from ...refusal_codes import RefusalError
from ...v300_path_guard import require_read_path, require_write_path
from . import analyzer, angelo_codec, compactor
from .spec import BLEND_COMPACT_SCHEMA

_ALLOWED_KEYS = frozenset(BLEND_COMPACT_SCHEMA["properties"].keys())
_SUMMARY_MEMBER_CAP = 16


def _resolve_effective_preset(op: str, preset_raw: str | None) -> str:
    pr = str(preset_raw or "AUTO").upper()
    if pr == "AUTO":
        # Safe defaults: bit-exact RAW for .angelo, zero-quality-loss LOSSLESS for Compact .blend
        return "RAW" if op == "ENCODE_ANGELO" else "LOSSLESS"
    return pr


def _record_disk_journal(context, path: Path, *, existed_before: bool) -> None:
    """Register newly created output files on ``context.disk_journal`` so transactional rollback can clean them."""
    if existed_before:
        return
    journal = getattr(context, "disk_journal", None)
    if isinstance(journal, list):
        journal.append(str(path))


def _trim_receipt_for_mode(rep: dict, receipt_mode: str) -> dict:
    if str(receipt_mode or "SUMMARY").upper() == "FULL":
        return rep
    out = dict(rep)
    members = out.get("members")
    if isinstance(members, list) and len(members) > _SUMMARY_MEMBER_CAP:
        out["total_members"] = len(members)
        out["members_truncated"] = True
        out["members"] = members[:_SUMMARY_MEMBER_CAP]
    companions = out.get("excluded_companion_assets")
    if isinstance(companions, list) and len(companions) > 12:
        out["excluded_companion_assets"] = companions[:12]
    return out


def _classify_exception_receipt(exc: Exception, params: dict, *, partial_scene: bool = False) -> dict:
    if isinstance(exc, RefusalError):
        return make_error_receipt(
            "blend_compact_ops",
            str(getattr(exc, "code", "READ_ONLY") or "READ_ONLY"),
            str(exc),
            state="partial" if partial_scene else "unchanged",
        )
    if isinstance(exc, FileExistsError):
        retry_params = dict(params)
        retry_params["overwrite"] = True
        return make_error_receipt(
            "blend_compact_ops",
            "EXISTS",
            str(exc),
            field="output_path",
            suggested_call={"kind": "blend_compact_ops", "parameters": retry_params},
        )
    if isinstance(exc, FileNotFoundError):
        return make_error_receipt(
            "blend_compact_ops",
            "NOT_FOUND",
            str(exc),
            field="source_path",
        )
    if isinstance(exc, subprocess.TimeoutExpired):
        return make_error_receipt(
            "blend_compact_ops",
            "TIMEOUT",
            f"Compaction worker timed out after {getattr(exc, 'timeout', 900)}s",
            retryable=True,
        )
    if isinstance(exc, PermissionError):
        return make_error_receipt("blend_compact_ops", "READ_ONLY", str(exc))
    msg = str(exc)
    msg_l = msg.lower()
    if any(k in msg_l for k in ("sha-256", "checksum", "magic", "truncat", "corrupt", "safety limit")):
        code = "CORRUPT_ARCHIVE"
    else:
        code = "VALIDATION"
    suggested = {"tool": "undo", "reason": "In-place scene compaction failed mid-way"} if partial_scene else None
    return make_error_receipt(
        "blend_compact_ops",
        code,
        msg,
        state="partial" if partial_scene else "unchanged",
        suggested_call=suggested,
    )


def _profile_active_scene_in_memory() -> dict:
    """Zero-side-effect in-memory datablock size estimator (no ``save_as_mainfile``, no save handlers, no temp writes)."""
    import bpy

    by_owner: dict[str, int] = {}
    asset_rows: list[tuple[str, str, int]] = []

    def _add(owner: str, name: str, est_bytes: int) -> None:
        sz = max(0, int(est_bytes))
        by_owner[owner] = by_owner.get(owner, 0) + sz
        if sz > 0:
            asset_rows.append((owner, name, sz))

    unpacked_images: list[str] = []
    for img in bpy.data.images:
        pfiles = getattr(img, "packed_files", None)
        if pfiles is not None and len(pfiles) > 0:
            sz = sum(
                len(getattr(getattr(ipf, "packed_file", ipf), "data", b""))
                for ipf in pfiles
            )
        elif img.packed_file is not None:
            sz = len(img.packed_file.data)
        else:
            sz = 0
            if getattr(img, "filepath", ""):
                unpacked_images.append(img.name)
        _add("IM", img.name, sz)

    for mesh in bpy.data.meshes:
        nv = len(mesh.vertices)
        ne = len(mesh.edges)
        nl = len(mesh.loops)
        np_ = len(mesh.polygons)
        # Vertices (12B) + edges (8B) + loops (4B) + polys (8B) + attributes + weights
        est = nv * 12 + ne * 8 + nl * 4 + np_ * 8
        for attr in getattr(mesh, "attributes", ()):
            dt = str(attr.data_type)
            bpe = 16 if dt in ("FLOAT_COLOR", "QUATERNION") else (
                12 if dt == "FLOAT_VECTOR" else (8 if dt == "FLOAT2" else (64 if dt == "FLOAT4X4" else 4))
            )
            est += len(attr.data) * bpe
        # Sample up to 2048 vertices to estimate weight buffer without O(N) Python stalls on 1M meshes
        if nv > 0:
            step = max(1, nv // 2048)
            sampled = 0
            w_entries = 0
            for idx in range(0, nv, step):
                w_entries += len(mesh.vertices[idx].groups)
                sampled += 1
            if w_entries > 0:
                avg_g = w_entries / max(1, sampled)
                est += int(nv * (16 + avg_g * 8))
        _add("ME", mesh.name, est)
        if mesh.shape_keys and len(mesh.shape_keys.key_blocks) > 0:
            sk_bytes = len(mesh.shape_keys.key_blocks) * nv * 12
            _add("KE", mesh.shape_keys.name, sk_bytes)

    for act in bpy.data.actions:
        kf_total = 0
        for fc in compactor._iter_action_fcurves(act):
            kf_total += len(fc.keyframe_points)
        # BezTriple is 72 bytes per keyframe + FCurve header overhead
        est = kf_total * 72 + 256
        _add("AC", act.name, est)

    for ob in bpy.data.objects:
        by_owner["OB"] = by_owner.get("OB", 0) + 1536
    for mat in bpy.data.materials:
        n_nodes = len(mat.node_tree.nodes) if getattr(mat, "node_tree", None) is not None else 0
        by_owner["MA"] = by_owner.get("MA", 0) + 1024 + n_nodes * 512
    for pc in getattr(bpy.data, "pointclouds", ()):
        _add("PT", pc.name, len(getattr(pc, "points", ())) * 24)
    for cv in getattr(bpy.data, "hair_curves", ()):
        _add("CV", cv.name, len(getattr(cv, "points", ())) * 20)

    raw_est = max(65536, sum(by_owner.values()) + 128 * 1024)
    cur_fp = str(bpy.data.filepath or "").strip()
    disk_bytes = Path(cur_fp).stat().st_size if (cur_fp and Path(cur_fp).is_file()) else raw_est

    im_b = by_owner.get("IM", 0)
    me_b = by_owner.get("ME", 0)
    ke_b = by_owner.get("KE", 0)
    ac_b = by_owner.get("AC", 0)
    other_b = max(0, raw_est - im_b - me_b - ke_b - ac_b)

    # Honest per-preset estimates
    est_bit_exact_angelo = int(im_b * 0.96 + me_b * 0.28 + ke_b * 0.14 + ac_b * 0.25 + other_b * 0.22)
    est_lossless_blend = int(im_b * 0.85 + me_b * 0.42 + ke_b * 0.28 + ac_b * 0.35 + other_b * 0.28)
    est_perceptual_blend = int(im_b * 0.18 + me_b * 0.25 + ke_b * 0.18 + ac_b * 0.18 + other_b * 0.25)
    est_perceptual_angelo = int(im_b * 0.16 + me_b * 0.14 + ke_b * 0.08 + ac_b * 0.12 + other_b * 0.20)

    top_assets = [
        {
            "owner": own,
            "name": nm,
            "bytes": sz,
            "mb": round(sz / 1e6, 3),
            "pct": round(100.0 * sz / max(1, raw_est), 1),
        }
        for own, nm, sz in sorted(asset_rows, key=lambda x: -x[2])[:10]
    ]

    recommendations: list[str] = []
    if im_b > raw_est * 0.25:
        recommendations.append(
            f"Packed textures are {100.0 * im_b / max(1, raw_est):.1f}% of estimated scene size: "
            "PERCEPTUAL preset (ORM pack + WebP/AVIF + 16-bit EXR DWAA) typically cuts textures 5x-15x."
        )
    if ke_b > 2 * 1024 * 1024:
        recommendations.append(
            f"Shape keys are {ke_b / 1e6:.2f} MB: bit-exact .angelo Basis-XOR coding crushes unchanged vertices losslessly."
        )
    if me_b + ke_b > 4 * 1024 * 1024:
        recommendations.append(
            f"Geometry/weights are {(me_b + ke_b) / 1e6:.2f} MB: bit-exact .angelo columnar delta + shuffle achieves 2x-4x smaller geometry than stock .blend."
        )
    if ac_b > 200 * 1024:
        recommendations.append(
            f"Animation curves are {ac_b / 1e6:.2f} MB: PERCEPTUAL linear F-curve decimation removes redundant dense baked keyframes."
        )
    if not recommendations:
        recommendations.append(
            "Use bit-exact .angelo (default RAW) for smallest lossless archiving, or Compact .blend (LOSSLESS/PERCEPTUAL) for direct stock Blender sharing."
        )

    return {
        "format": "blend",
        "encoding": "active_scene_estimate",
        "exact_scan": False,
        "path": cur_fp or "<unsaved>",
        "is_dirty": bool(getattr(bpy.data, "is_dirty", False)),
        "disk_bytes": disk_bytes,
        "disk_mb": round(disk_bytes / 1e6, 3),
        "raw_bytes": raw_est,
        "raw_mb": round(raw_est / 1e6, 3),
        "blender_version": int(bpy.app.version[0] * 100 + bpy.app.version[1]),
        "min_blender_version": "5.0" if bpy.app.version >= (5, 0, 0) else f"{bpy.app.version[0]}.{bpy.app.version[1]}",
        "linked_library_count": len(bpy.data.libraries),
        "linked_libraries": [str(lib.filepath) for lib in bpy.data.libraries][:32],
        "unpacked_external_images": unpacked_images[:32],
        "unpacked_external_image_count": len(unpacked_images),
        "by_owner_bytes": dict(sorted(by_owner.items(), key=lambda kv: -kv[1])[:12]),
        "top_assets": top_assets,
        "estimated_presets_mb": {
            "angelo_bit_exact": round(est_bit_exact_angelo / 1e6, 3),
            "blend_lossless": round(est_lossless_blend / 1e6, 3),
            "blend_perceptual": round(est_perceptual_blend / 1e6, 3),
            "angelo_perceptual": round(est_perceptual_angelo / 1e6, 3),
        },
        "recommendations": recommendations,
    }


def _run_isolated_worker(
    src_blend: Path,
    output_path: Path,
    *,
    target_format: str,
    preset: str,
    image_codec: str,
    orm_pack: bool,
    zstd_level: int,
    seek_frame_mb: int,
    seekable: bool = False,
    verify: bool = True,
    overwrite: bool = False,
    library_remap: dict[str, str] | None = None,
) -> dict:
    """Run compaction inside a hardened ``--background --factory-startup --disable-autoexec --offline-mode`` worker."""
    import bpy

    exe = str(getattr(bpy.app, "binary_path", "") or "").strip()
    if not exe or not Path(exe).is_file():
        raise RuntimeError("Background Angelo/Blender binary unavailable for non-destructive compaction")

    worker_script = Path(__file__).resolve().with_name("compactor.py")
    with tempfile.TemporaryDirectory(prefix="angelo_compact_wrk_") as tmp_dir:
        cfg_path = Path(tmp_dir) / "cfg.json"
        res_path = Path(tmp_dir) / "res.json"
        cfg_path.write_text(
            json.dumps({
                "output_path": str(Path(output_path).resolve()),
                "result_json_path": str(res_path.resolve()),
                "target_format": target_format,
                "preset": preset,
                "image_codec": image_codec,
                "orm_pack": bool(orm_pack),
                "zstd_level": int(zstd_level),
                "seek_frame_mb": int(seek_frame_mb),
                "seekable": bool(seekable),
                "verify": bool(verify),
                "overwrite": bool(overwrite),
                "library_remap": dict(library_remap or {}),
            }),
            encoding="utf-8",
        )
        cmd = [
            exe,
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--offline-mode",
            "--python-exit-code",
            "1",
            str(Path(src_blend).resolve()),
            "--python",
            str(worker_script),
            "--",
            str(cfg_path.resolve()),
        ]
        run_kw: dict = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": 900,
        }
        if sys.platform == "win32":
            run_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(cmd, **run_kw)
        if proc.returncode != 0 or not res_path.is_file():
            tail = (proc.stderr or proc.stdout or "")[-1200:]
            raise RuntimeError(f"Compaction worker failed (exit {proc.returncode}): {tail}")
        return json.loads(res_path.read_text(encoding="utf-8"))


def _collect_linked_library_entries(main_raw_path: Path, main_name: str) -> tuple[list[dict], dict[str, str], list[str]]:
    """Collect active scene + all readable local linked ``bpy.data.libraries`` into bundle entries.

    Returns ``(entries, library_remap, missing_libraries)``. Out-of-tree libraries get unique
    ``libraries/<name>`` paths and ``library_remap`` rewrites main-scene links so unpacked bundles resolve.
    """
    import bpy

    entries: list[dict] = [{"rel_path": main_name, "role": "main", "source_file": main_raw_path}]
    base_dir = Path(bpy.data.filepath).resolve().parent if bpy.data.filepath else main_raw_path.parent
    seen_canon: set[str] = {analyzer.canonical_member_key(main_name)}
    by_abs: dict[Path, str] = {}
    library_remap: dict[str, str] = {}
    missing_libs: list[str] = []

    for lib in bpy.data.libraries:
        raw_fp = str(getattr(lib, "filepath", "") or "").strip()
        if not raw_fp:
            continue
        abs_raw = bpy.path.abspath(raw_fp)
        abs_p = Path(abs_raw)
        if not abs_p.exists():
            missing_libs.append(raw_fp)
            continue
        # Enforce full read-path & symlink security policy on EVERY linked library!
        checked_p = require_read_path(abs_p, forbid_symlinks=True)
        if not checked_p.is_file():
            missing_libs.append(raw_fp)
            continue
        if checked_p in by_abs:
            rel_existing = by_abs[checked_p]
            library_remap[raw_fp] = "//" + rel_existing
            library_remap[str(checked_p)] = "//" + rel_existing
            continue

        out_of_tree = False
        try:
            rel = checked_p.relative_to(base_dir).as_posix()
        except ValueError:
            out_of_tree = True
            rel = f"libraries/{checked_p.name}"

        # Disambiguate colliding basenames across out-of-tree libraries
        if analyzer.canonical_member_key(rel) in seen_canon:
            stem = Path(rel).stem
            suf = Path(rel).suffix or ".blend"
            parent_p = Path(rel).parent.as_posix()
            n_idx = 2
            while True:
                cand = f"{parent_p}/{stem}_{n_idx}{suf}" if parent_p != "." else f"{stem}_{n_idx}{suf}"
                if analyzer.canonical_member_key(cand) not in seen_canon:
                    rel = cand
                    break
                n_idx += 1
            out_of_tree = True

        seen_canon.add(analyzer.canonical_member_key(rel))
        by_abs[checked_p] = rel
        if out_of_tree:
            library_remap[raw_fp] = "//" + rel
            library_remap[str(checked_p)] = "//" + rel
        entries.append({"rel_path": rel, "role": "library", "source_file": checked_p})
    return entries, library_remap, missing_libs


def _check_not_overwriting_active_or_linked(out_p: Path, *, allow_active_overwrite: bool = False) -> None:
    """Refuse overwriting the currently open .blend or any linked library file."""
    import bpy

    try:
        out_res = out_p.resolve()
    except OSError:
        return
    cur_fp = str(bpy.data.filepath or "").strip()
    if cur_fp and not allow_active_overwrite:
        try:
            if Path(cur_fp).resolve() == out_res:
                raise RefusalError(
                    f"Refusing to overwrite the currently open scene file ({out_p.name}). "
                    "Save to a separate copy (e.g. *_compact.blend or *.angelo) or pass overwrite=True.",
                    code="READ_ONLY",
                )
        except OSError:
            pass
    for lib in bpy.data.libraries:
        raw_fp = str(getattr(lib, "filepath", "") or "").strip()
        if not raw_fp:
            continue
        try:
            if Path(bpy.path.abspath(raw_fp)).resolve() == out_res:
                raise RefusalError(
                    f"Refusing to overwrite linked library file: {out_p.name}",
                    code="READ_ONLY",
                )
        except OSError:
            pass


def apply_blend_compact_ops(context, operation):
    """Execute ``blend_compact_ops`` live."""
    import bpy

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "ANALYZE").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "blend_compact_ops", op)
    if key_err is not None:
        return key_err

    preset = _resolve_effective_preset(op, p.get("preset"))
    image_codec = str(p.get("image_codec") or "WEBP").upper()
    orm_pack = bool(p.get("orm_pack", True))
    zstd_level = int(p.get("zstd_level", 19))
    seek_frame_mb = max(1, min(15, int(p.get("seek_frame_mb", 4))))
    seekable = bool(p.get("seekable", False))
    bundle_mode = str(p.get("bundle_mode") or "AUTO").upper()
    main_member = str(p.get("main_member") or "").strip()
    include_libs = bool(p.get("include_linked_libraries", False))
    unpack_mode = str(p.get("unpack_mode") or "BLEND").upper()
    in_place = bool(p.get("in_place", False))
    overwrite = bool(p.get("overwrite", False))
    exact_scan = bool(p.get("exact_scan", False))
    verify = bool(p.get("verify", True))
    restore_zstd = str(p.get("restore_zstd") or "STOCK_SEEKABLE").upper()
    receipt_mode = str(p.get("receipt") or "SUMMARY").upper()

    read_checker = lambda fp: require_read_path(fp, forbid_symlinks=True)

    # 1. ANALYZE (read-only; zero-side-effect in-memory profile by default for active scene)
    if op == "ANALYZE":
        src_raw = p.get("source_path")
        try:
            if src_raw:
                src_p = require_read_path(src_raw, forbid_symlinks=True)
                rep = analyzer.analyze_file(src_p, file_checker=read_checker)
            elif not exact_scan:
                rep = _profile_active_scene_in_memory()
            else:
                fp_pref = bpy.context.preferences.filepaths
                saved_prev = getattr(fp_pref, "file_preview_type", None)
                try:
                    if saved_prev is not None:
                        fp_pref.file_preview_type = "NONE"
                    with tempfile.TemporaryDirectory(prefix="angelo_analyze_") as tmp_dir:
                        raw_bytes = compactor._save_raw_snapshot(Path(tmp_dir), relative_remap=False)
                finally:
                    if saved_prev is not None:
                        try:
                            fp_pref.file_preview_type = saved_prev
                        except Exception:
                            pass
                cur_fp = str(bpy.data.filepath or "").strip()
                disk_sz = Path(cur_fp).stat().st_size if (cur_fp and Path(cur_fp).is_file()) else len(raw_bytes)
                rep = analyzer.analyze_blend_bytes(raw_bytes, disk_size=disk_sz, encoding="active_scene_exact")
                rep["exact_scan"] = True
                rep["path"] = cur_fp or "<unsaved>"
                rep["is_dirty"] = bool(getattr(bpy.data, "is_dirty", False))
                rep["linked_library_count"] = len(bpy.data.libraries)
        except Exception as exc:
            return _classify_exception_receipt(exc, p)
        next_ops = [
            "ENCODE_ANGELO (bit-exact archive)",
            "COMPACT_BLEND (stock-Blender-compatible)",
        ]
        return make_measured_receipt(
            "blend_compact_ops",
            op,
            measured=_trim_receipt_for_mode(rep, receipt_mode),
            next_ops=next_ops,
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 2. VERIFY_ANGELO (read-only)
    if op == "VERIFY_ANGELO":
        src_raw = p.get("source_path")
        if not src_raw:
            return make_error_receipt(
                "blend_compact_ops", "VALIDATION", "VERIFY_ANGELO requires source_path", field="source_path"
            )
        try:
            src_p = require_read_path(src_raw, forbid_symlinks=True)
            rep = angelo_codec.verify_angelo_file(src_p, file_checker=read_checker)
        except Exception as exc:
            return _classify_exception_receipt(exc, p)
        return make_measured_receipt(
            "blend_compact_ops",
            op,
            measured=_trim_receipt_for_mode(rep, receipt_mode),
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 3. DECODE_ANGELO (.angelo single / bundle / directory -> stock .blend or concurrent .angelo dir)
    if op == "DECODE_ANGELO":
        src_raw = p.get("source_path")
        out_raw = p.get("output_path")
        if not src_raw or not out_raw:
            return make_error_receipt(
                "blend_compact_ops", "VALIDATION", "DECODE_ANGELO requires source_path and output_path"
            )
        try:
            src_p = require_read_path(src_raw, forbid_symlinks=True)
            out_p = require_write_path(out_raw, forbid_symlinks=True)
            existed_before = out_p.exists()
            is_bundle = src_p.is_dir() or analyzer.is_angelo_bundle_file_fast(src_p)
            if is_bundle:
                if out_p.suffix.lower() == ".blend":
                    raise ValueError(
                        f"'{src_p.name}' is a multi-scene .angelo bundle and unpacks to a folder, not a single .blend file."
                    )
                rep = angelo_codec.decode_angelo_bundle(
                    src_p,
                    out_p,
                    unpack_mode=unpack_mode,
                    restore_zstd=restore_zstd,
                    verify_sha256=verify,
                    overwrite=overwrite,
                    file_checker=read_checker,
                )
                eff_tag = f"write_dir:{out_p}"
            else:
                if unpack_mode == "ANGELO_DIR":
                    raise ValueError("unpack_mode='ANGELO_DIR' requires a multi-scene .angelo bundle or workspace folder.")
                rep = angelo_codec.decode_angelo_file(
                    src_p, out_p, restore_zstd=restore_zstd, verify_sha256=verify, overwrite=overwrite
                )
                eff_tag = f"write_file:{out_p}"
            _record_disk_journal(context, out_p, existed_before=existed_before)
        except Exception as exc:
            return _classify_exception_receipt(exc, p)
        return make_measured_receipt(
            "blend_compact_ops",
            op,
            measured=_trim_receipt_for_mode(rep, receipt_mode),
            artifacts=[str(out_p)],
            external_effects=[eff_tag],
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # 4. COMPACT_BLEND & 5. ENCODE_ANGELO
    out_raw = p.get("output_path")
    if not out_raw:
        return make_error_receipt(
            "blend_compact_ops", "VALIDATION", f"{op} requires output_path", field="output_path"
        )
    try:
        out_p = require_write_path(out_raw, forbid_symlinks=True)
        _check_not_overwriting_active_or_linked(out_p, allow_active_overwrite=overwrite)
    except Exception as exc:
        return _classify_exception_receipt(exc, p)

    src_raw = p.get("source_path")
    target_fmt = "ANGELO" if op == "ENCODE_ANGELO" else "BLEND"
    existed_before = out_p.exists()

    # Multi-file directory -> .angelo bundle (ANGBDL01) or concurrent .angelo workspace directory
    if op == "ENCODE_ANGELO" and src_raw:
        try:
            src_p = require_read_path(src_raw, forbid_symlinks=True)
        except Exception as exc:
            return _classify_exception_receipt(exc, p)

        if src_p.is_dir():
            if bundle_mode == "SINGLE":
                return make_error_receipt(
                    "blend_compact_ops",
                    "VALIDATION",
                    "Cannot use bundle_mode='SINGLE' for a directory source; use 'BUNDLE', 'DIRECTORY', or 'AUTO'.",
                    field="bundle_mode",
                )
            mode_eff = "DIRECTORY" if bundle_mode == "DIRECTORY" else "BUNDLE"
            warnings_out: list[str] = []
            try:
                if preset in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX"):
                    rep = angelo_codec.encode_angelo_bundle_from_dir(
                        src_p,
                        out_p,
                        bundle_mode=mode_eff,
                        main_member=main_member,
                        zstd_level=zstd_level,
                        verify=verify,
                        overwrite=overwrite,
                        file_checker=read_checker,
                    )
                    rep["preset"] = preset
                    rep["content_lossy"] = False
                else:
                    raw_entries, scan_info = angelo_codec._scan_directory_scenes(
                        src_p, main_member=main_member, exclude_paths=(out_p,), file_checker=read_checker
                    )
                    resolved_main = scan_info["main_member"]
                    with tempfile.TemporaryDirectory(prefix="angelo_dir_compact_") as tmp_dir:
                        packed_entries = []
                        for idx, ent in enumerate(raw_entries):
                            sf = Path(ent["source_file"])
                            if sf.suffix.lower() == ".angelo":
                                packed_entries.append({**ent, "preset_applied": "PASSTHROUGH"})
                            elif ent.get("role") == "library":
                                # Never purge or mutate library datablocks referenced by main scenes
                                packed_entries.append({**ent, "preset_applied": "RAW"})
                            else:
                                tmp_ang = Path(tmp_dir) / f"member_{idx}.angelo"
                                _run_isolated_worker(
                                    sf,
                                    tmp_ang,
                                    target_format="ANGELO",
                                    preset=preset,
                                    image_codec=image_codec,
                                    orm_pack=orm_pack,
                                    zstd_level=zstd_level,
                                    seek_frame_mb=seek_frame_mb,
                                    verify=verify,
                                    overwrite=True,
                                )
                                packed_entries.append({
                                    "rel_path": ent["rel_path"],
                                    "role": ent["role"],
                                    "source_file": tmp_ang,
                                    "source_disk_bytes": sf.stat().st_size,
                                    "preset_applied": preset,
                                })
                        if mode_eff == "DIRECTORY":
                            rep = angelo_codec.encode_angelo_directory(
                                packed_entries,
                                out_p,
                                main_member=resolved_main,
                                zstd_level=zstd_level,
                                verify=verify,
                                overwrite=overwrite,
                            )
                        else:
                            payload, rep = angelo_codec.encode_angelo_bundle_entries(
                                packed_entries, main_member=resolved_main, zstd_level=zstd_level, verify=verify
                            )
                            angelo_codec.atomic_write_bytes(out_p, payload, overwrite=overwrite)
                            rep["output_path"] = str(out_p)
                        rep["source_path"] = str(src_p)
                        rep["preset"] = preset
                        rep["content_lossy"] = preset in ("PERCEPTUAL", "AGGRESSIVE")
                        if scan_info["excluded_companion_count"] > 0:
                            rep["excluded_companion_count"] = scan_info["excluded_companion_count"]
                            rep["excluded_companion_assets"] = scan_info["excluded_companion_assets"]
                            warnings_out.append(
                                f"{scan_info['excluded_companion_count']} non-scene companion file(s) (textures/caches/media) "
                                "were not packed into the .angelo scene bundle; pack images or use vram_relink_ops COLLECT_PROJECT to bundle external assets."
                            )
                if rep.get("excluded_companion_count") and not warnings_out:
                    warnings_out.append(
                        f"{rep['excluded_companion_count']} non-scene companion file(s) were not packed; "
                        "pack textures into .blend or use vram_relink_ops COLLECT_PROJECT."
                    )
                _record_disk_journal(context, out_p, existed_before=existed_before)
            except Exception as exc:
                return _classify_exception_receipt(exc, p)
            eff_tag = f"write_dir:{out_p}" if mode_eff == "DIRECTORY" else f"write_file:{out_p}"
            return make_measured_receipt(
                "blend_compact_ops",
                op,
                measured=_trim_receipt_for_mode(rep, receipt_mode),
                artifacts=[str(out_p)],
                warnings=warnings_out,
                external_effects=[eff_tag],
                next_ops=["VERIFY_ANGELO", "DECODE_ANGELO"],
                scene_changed=False,
                undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

    # Single on-disk .blend file -> COMPACT_BLEND or ENCODE_ANGELO
    if src_raw:
        warnings_out = []
        try:
            src_p = require_read_path(src_raw, forbid_symlinks=True)
            if not src_p.is_file():
                raise FileNotFoundError(f"Source file not found: {src_p}")
            if include_libs:
                warnings_out.append(
                    "include_linked_libraries applies to the active open scene or a folder source; "
                    "pass a project directory as source_path to bundle linked libraries from disk."
                )
            diff_dir = False
            try:
                diff_dir = src_p.resolve().parent != out_p.resolve().parent
            except OSError:
                diff_dir = False

            if op == "ENCODE_ANGELO" and preset in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX"):
                if bundle_mode == "DIRECTORY":
                    raw_b, _enc = analyzer.read_blend_raw_bytes(src_p)
                    rep = angelo_codec.encode_angelo_directory(
                        [{"rel_path": src_p.name, "role": "main", "raw_blend": raw_b, "source_disk_bytes": src_p.stat().st_size}],
                        out_p,
                        main_member=src_p.name,
                        zstd_level=zstd_level,
                        verify=verify,
                        overwrite=overwrite,
                    )
                    rep["source_path"] = str(src_p)
                    rep["preset"] = preset
                    rep["content_lossy"] = False
                elif bundle_mode == "BUNDLE":
                    raw_b, _enc = analyzer.read_blend_raw_bytes(src_p)
                    payload, rep = angelo_codec.encode_angelo_bundle_entries(
                        [{"rel_path": src_p.name, "role": "main", "raw_blend": raw_b, "source_disk_bytes": src_p.stat().st_size}],
                        main_member=src_p.name,
                        zstd_level=zstd_level,
                        verify=verify,
                    )
                    angelo_codec.atomic_write_bytes(out_p, payload, overwrite=overwrite)
                    rep["source_path"] = str(src_p)
                    rep["output_path"] = str(out_p)
                    rep["preset"] = preset
                    rep["content_lossy"] = False
                else:
                    rep = angelo_codec.encode_angelo_file(
                        src_p, out_p, zstd_level=zstd_level, verify=verify, overwrite=overwrite
                    )
                    rep["preset"] = preset
                if diff_dir:
                    warnings_out.append(
                        "Output folder differs from source folder: any unpacked '//' relative paths inside the source .blend remain relative to its original folder."
                    )
            elif op == "COMPACT_BLEND" and preset in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX"):
                src_disk = src_p.stat().st_size
                raw_b, orig_enc = analyzer.read_blend_raw_bytes(src_p)
                _hsz, bhead_kind, _end, blend_ver = analyzer.parse_blend_header(raw_b)
                # Strict structural validation before writing!
                analyzer.parse_blend_blocks(raw_b, strict=True)
                if preset == "RAW":
                    out_b = raw_b
                    z_used = False
                elif preset == "ZSTD_SEEKABLE" or seekable:
                    out_b = angelo_codec.write_seekable_zstd_bytes(
                        raw_b, frame_size=seek_frame_mb * 1024 * 1024, level=zstd_level
                    )
                    z_used = True
                else:
                    out_b = angelo_codec.write_max_zstd_bytes(raw_b, level=zstd_level)
                    z_used = True
                angelo_codec.atomic_write_bytes(out_p, out_b, overwrite=overwrite)
                rep = {
                    "format": "blend",
                    "stock_blender_compatible": True,
                    "min_blender_version": analyzer.min_blender_version_for_blend(
                        bhead_kind, blend_ver, zstd_compressed=z_used
                    ),
                    "source_path": str(src_p),
                    "output_path": str(out_p),
                    "source_encoding": orig_enc,
                    "source_disk_bytes": src_disk,
                    "raw_before_bytes": len(raw_b),
                    "output_bytes": len(out_b),
                    "ratio_vs_raw": round(len(raw_b) / max(1, len(out_b)), 2),
                    "ratio_vs_source_disk": round(src_disk / max(1, len(out_b)), 2),
                    "preset": preset,
                    "content_lossy": False,
                    "bit_exact_source": True,
                }
                if diff_dir:
                    warnings_out.append(
                        "Output folder differs from source folder: any unpacked '//' relative paths inside the source .blend were copied unchanged."
                    )
            else:
                rep = _run_isolated_worker(
                    src_p,
                    out_p,
                    target_format=target_fmt,
                    preset=preset,
                    image_codec=image_codec,
                    orm_pack=orm_pack,
                    zstd_level=zstd_level,
                    seek_frame_mb=seek_frame_mb,
                    seekable=seekable,
                    verify=verify,
                    overwrite=overwrite,
                )
                rep["source_path"] = str(src_p)
                warnings_out.extend(rep.get("warnings") or ())
            _record_disk_journal(context, out_p, existed_before=existed_before)
        except Exception as exc:
            return _classify_exception_receipt(exc, p)
        eff_tag = f"write_dir:{out_p}" if bundle_mode == "DIRECTORY" else f"write_file:{out_p}"
        return make_measured_receipt(
            "blend_compact_ops",
            op,
            measured=_trim_receipt_for_mode(rep, receipt_mode),
            artifacts=[str(out_p)],
            warnings=warnings_out,
            external_effects=[eff_tag],
            next_ops=["VERIFY_ANGELO"] if op == "ENCODE_ANGELO" else ["ANALYZE"],
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # Active open scene -> COMPACT_BLEND or ENCODE_ANGELO
    mutated_in_place = False
    warnings_out = []
    try:
        scene_changed = False
        if op == "ENCODE_ANGELO" and (include_libs or bundle_mode in ("BUNDLE", "DIRECTORY")):
            with tempfile.TemporaryDirectory(prefix="angelo_active_bundle_") as tmp_dir:
                tmp_root = Path(tmp_dir)
                main_name = Path(bpy.data.filepath).name if bpy.data.filepath else "scene.blend"
                if not main_name.lower().endswith(".blend"):
                    main_name += ".blend"
                tmp_main = tmp_root / main_name
                bpy.ops.wm.save_as_mainfile(
                    filepath=str(tmp_main), copy=True, compress=False, relative_remap=False
                )
                entries, lib_remap, missing_libs = _collect_linked_library_entries(tmp_main, main_name)
                if missing_libs:
                    warnings_out.append(
                        f"{len(missing_libs)} linked library file(s) not found on disk and were omitted: {missing_libs[:5]}"
                    )
                if len(entries) > 1 or bundle_mode in ("BUNDLE", "DIRECTORY"):
                    packed_entries = []
                    for idx, ent in enumerate(entries):
                        sf = Path(ent["source_file"])
                        is_main_entry = ent.get("role") == "main"
                        if not is_main_entry:
                            # Never mutate/purge linked libraries so main-scene datablock links stay intact!
                            packed_entries.append({**ent, "preset_applied": "RAW"})
                        elif preset in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX") and not lib_remap:
                            packed_entries.append({**ent, "preset_applied": "RAW"})
                        else:
                            tmp_ang = tmp_root / f"enc_{idx}.angelo"
                            eff_main_preset = "RAW" if preset in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX") else preset
                            wres = _run_isolated_worker(
                                sf,
                                tmp_ang,
                                target_format="ANGELO",
                                preset=eff_main_preset,
                                image_codec=image_codec,
                                orm_pack=orm_pack,
                                zstd_level=zstd_level,
                                seek_frame_mb=seek_frame_mb,
                                verify=verify,
                                overwrite=True,
                                library_remap=lib_remap,
                            )
                            warnings_out.extend(wres.get("warnings") or ())
                            packed_entries.append({
                                "rel_path": ent["rel_path"],
                                "role": ent["role"],
                                "source_file": tmp_ang,
                                "source_disk_bytes": sf.stat().st_size,
                                "preset_applied": eff_main_preset,
                            })
                    if bundle_mode == "DIRECTORY":
                        rep = angelo_codec.encode_angelo_directory(
                            packed_entries,
                            out_p,
                            main_member=main_name,
                            zstd_level=zstd_level,
                            verify=verify,
                            overwrite=overwrite,
                        )
                        eff_tag = f"write_dir:{out_p}"
                    else:
                        payload, rep = angelo_codec.encode_angelo_bundle_entries(
                            packed_entries, main_member=main_name, zstd_level=zstd_level, verify=verify
                        )
                        angelo_codec.atomic_write_bytes(out_p, payload, overwrite=overwrite)
                        rep["output_path"] = str(out_p)
                        eff_tag = f"write_file:{out_p}"
                    rep["preset"] = preset
                    rep["content_lossy"] = preset in ("PERCEPTUAL", "AGGRESSIVE")
                    if missing_libs:
                        rep["missing_libraries"] = missing_libs
                    _record_disk_journal(context, out_p, existed_before=existed_before)
                    return make_measured_receipt(
                        "blend_compact_ops",
                        op,
                        measured=_trim_receipt_for_mode(rep, receipt_mode),
                        artifacts=[str(out_p)],
                        warnings=warnings_out,
                        external_effects=[eff_tag],
                        next_ops=["VERIFY_ANGELO", "DECODE_ANGELO"],
                        scene_changed=False,
                        undo_steps=0,
                        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                    )

        if in_place or preset in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX"):
            if in_place and preset not in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX"):
                mutated_in_place = True
            rep = compactor.write_open_scene_compacted(
                out_p,
                target_format=target_fmt,
                preset=preset,
                image_codec=image_codec,
                orm_pack=orm_pack,
                zstd_level=zstd_level,
                seek_frame_mb=seek_frame_mb,
                seekable=seekable,
                verify=verify,
                overwrite=overwrite,
            )
            scene_changed = bool(in_place and preset not in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX"))
            warnings_out.extend(rep.get("warnings") or ())
        else:
            # Non-destructive copy save via isolated background worker.
            # Save snapshot into temp dir with relative_remap=bool(bpy.data.filepath) so Blender resolves
            # // relative textures/libs from the original folder and the worker rebases them cleanly to out_p.parent.
            cur_fp = str(bpy.data.filepath or "").strip()
            with tempfile.TemporaryDirectory(prefix="angelo_copy_snap_") as tmp_dir:
                snap_path = Path(tmp_dir) / "snapshot.blend"
                bpy.ops.wm.save_as_mainfile(
                    filepath=str(snap_path),
                    copy=True,
                    compress=False,
                    relative_remap=bool(cur_fp),
                )
                rep = _run_isolated_worker(
                    snap_path,
                    out_p,
                    target_format=target_fmt,
                    preset=preset,
                    image_codec=image_codec,
                    orm_pack=orm_pack,
                    zstd_level=zstd_level,
                    seek_frame_mb=seek_frame_mb,
                    seekable=seekable,
                    verify=verify,
                    overwrite=overwrite,
                )
                warnings_out.extend(rep.get("warnings") or ())
        _record_disk_journal(context, out_p, existed_before=existed_before)
    except Exception as exc:
        return _classify_exception_receipt(exc, p, partial_scene=mutated_in_place)

    return make_measured_receipt(
        "blend_compact_ops",
        op,
        measured=_trim_receipt_for_mode(rep, receipt_mode),
        artifacts=[str(out_p)],
        warnings=warnings_out,
        external_effects=[f"write_file:{out_p}"],
        next_ops=["VERIFY_ANGELO"] if op == "ENCODE_ANGELO" else ["ANALYZE"],
        scene_changed=scene_changed,
        undo_steps=1 if scene_changed else 0,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )
