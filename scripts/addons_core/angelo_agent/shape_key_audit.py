# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded streaming shape key mesh reader, read-only audit, and atomic Blender preset file I/O."""

import os
from pathlib import Path
import stat
import tempfile

import bpy
import numpy as np

from . import owned_paths, rig_bind_audit, shared_replace, shape_key_analyze as analyze, shape_key_drivers as drv


def compare_mesh_shape_libraries(src_obj, tgt_obj, *, scene=None):
    """Exact two-mesh relative shape-key comparison (basis, topology, units, order, coords, masks, range, mute)."""
    src_lib = rig_bind_audit.read_shape_key_library(src_obj, scene=scene)
    tgt_lib = rig_bind_audit.read_shape_key_library(tgt_obj, scene=scene)
    diff = rig_bind_audit.compare_shape_key_libraries(src_lib, tgt_lib)
    diff["source_digest"] = src_lib["digest"]
    diff["target_digest"] = tgt_lib["digest"]
    return diff


def read_mesh_key_arrays(obj):
    """Fast C-level ``foreach_get`` extraction of Basis ``(N, 3)`` and non-Basis ``(K, N, 3)`` arrays."""
    mesh = getattr(obj, "data", None)
    key = getattr(mesh, "shape_keys", None)
    if obj.type != "MESH" or key is None or len(key.key_blocks) == 0:
        return np.empty((0, 3), dtype=np.float32), [], np.empty((0, 0, 3), dtype=np.float32)
    n = len(mesh.vertices)
    blocks = key.key_blocks
    basis = np.empty(n * 3, dtype=np.float32)
    blocks[0].data.foreach_get("co", basis)
    basis = basis.reshape((n, 3))
    non_basis = list(blocks)[1:]
    names = [b.name for b in non_basis]
    coords = np.empty((len(non_basis), n, 3), dtype=np.float32)
    for idx, block in enumerate(non_basis):
        block.data.foreach_get("co", coords[idx].ravel())
    return basis, names, coords


def stream_analyze_mesh(obj, *, empty_epsilon=1e-5, dup_epsilon=1e-5, max_work=analyze.MAX_SHAPE_KEY_WORK,
                        compute_raw_duplicates=False):
    """Bounded O(N + K) float64 analysis of a Blender mesh's relative shape keys."""
    mesh = obj.data
    key = mesh.shape_keys
    blocks = list(key.key_blocks)
    n = len(mesh.vertices)
    basis_f32 = np.empty(n * 3, dtype=np.float32)
    if n > 0:
        blocks[0].data.foreach_get("co", basis_f32)
    basis_f64 = basis_f32.reshape((n, 3)).astype(np.float64)
    non_basis = blocks[1:]
    names = [b.name for b in non_basis]
    name_to_idx = {b.name: i for i, b in enumerate(non_basis)}
    basis_name = blocks[0].name
    rel_indices, metadata = [], []
    for blk in non_basis:
        rel_blk = blk.relative_key
        rel_name = rel_blk.name if rel_blk is not None else basis_name
        rel_indices.append(-1 if (rel_blk is None or rel_blk == blocks[0]) else name_to_idx.get(rel_name, -1))
        metadata.append((blk.vertex_group or "", rel_name, blk.interpolation,
                         round(float(blk.slider_min), 6), round(float(blk.slider_max), 6)))
    scratch = np.empty(n * 3, dtype=np.float32)

    def _read_key(idx):
        if n > 0:
            non_basis[idx].data.foreach_get("co", scratch)
        return scratch.reshape((n, 3))

    return analyze.analyze_key_stream(
        basis_f64, names, _read_key, rel_indices=rel_indices, metadata=metadata,
        empty_epsilon=empty_epsilon, dup_epsilon=dup_epsilon, max_work=max_work,
        compute_raw_duplicates=compute_raw_duplicates)


def audit_shape_keys(obj, *, compare_targets=None, empty_epsilon=1e-5, dup_epsilon=1e-5,
                     source_live_uid=None, source_live_obj_uid=None, analyze_geometry=True,
                     max_work=analyze.MAX_SHAPE_KEY_WORK, stage_originals=None):
    """Read-only audit of shape keys, categories, empty/duplicate keys, drivers, and sync coverage."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Shape key audit requires a MESH object")
    key = getattr(obj.data, "shape_keys", None)
    if key is None or len(key.key_blocks) == 0:
        return {
            "has_shape_keys": False, "use_relative": True, "total_keys": 0, "non_basis_keys": 0,
            "category_counts": {c: 0 for c in analyze.CATEGORIES},
            "empty_count": 0, "empty_keys": [], "duplicate_count": 0, "duplicate_groups": [],
            "broken_driver_count": 0, "broken_drivers": [], "driver_count": 0,
            "angelo_sync_driver_count": 0, "external_driver_count": 0, "compare": [],
        }

    src_non_basis = [b.name for b in list(key.key_blocks)[1:]]
    if analyze_geometry and key.use_relative and src_non_basis:
        report = stream_analyze_mesh(obj, empty_epsilon=empty_epsilon, dup_epsilon=dup_epsilon,
                                     max_work=max_work, compute_raw_duplicates=True)
    else:
        report = {"categories": analyze.category_counts(src_non_basis), "empty_keys": [], "duplicate_groups": []}

    broken = drv.find_broken_drivers(key, stage_originals=stage_originals)
    anim = getattr(key, "animation_data", None)
    drivers = list(anim.drivers) if anim is not None else []
    angelo_sync = sum(1 for fc in drivers if drv.is_angelo_sync_driver(fc, key=key))
    dup_groups = report["duplicate_groups"]
    dup_total = sum(len(g["duplicates"]) for g in dup_groups)

    compare_rows = []
    for tgt in (compare_targets or ()):
        t_key = getattr(getattr(tgt, "data", None), "shape_keys", None)
        t_non_basis = [b.name for b in list(t_key.key_blocks)[1:]] if t_key is not None else []
        cmp = analyze.compare_key_lists(src_non_basis, t_non_basis, exclude_basis=False)
        t_drivers = drv.value_driver_map(t_key) if t_key is not None else {}
        synced = 0
        for m_name in cmp["matched"]:
            fc = t_drivers.get(m_name)
            if fc is not None and not fc.mute and getattr(fc, "is_valid", True):
                src_name = drv.sync_driver_source_name(
                    fc, obj, key, source_obj_uid=source_live_obj_uid, source_key_uid=source_live_uid)
                if src_name == m_name:
                    synced += 1
        row = {
            "target": tgt.name[:64], "matched_count": len(cmp["matched"]),
            "case_only_matches": cmp["case_only_matches"][:32],
            "source_only_count": len(cmp["source_only"]), "target_only_count": len(cmp["target_only"]),
            "coverage_ratio": cmp["coverage_ratio"], "synced_count": synced,
            "unsynced_matched_count": len(cmp["matched"]) - synced,
        }
        if key.use_relative and t_key is not None and t_key.use_relative and len(t_key.key_blocks) >= 2:
            try:
                row["library_diff"] = compare_mesh_shape_libraries(obj, tgt)
            except ValueError as exc:
                row["library_diff_error"] = str(exc)
        compare_rows.append(row)

    bounded_dups = [{"keep": g["keep"], "duplicates": g["duplicates"][:64], "max_diff": g["max_diff"]}
                    for g in dup_groups[:32]]
    out = {
        "has_shape_keys": True, "use_relative": bool(key.use_relative),
        "total_keys": len(key.key_blocks), "non_basis_keys": len(src_non_basis),
        "category_counts": report["categories"],
        "empty_count": len(report["empty_keys"]), "empty_keys": report["empty_keys"][:64],
        "duplicate_count": dup_total, "duplicate_groups": bounded_dups,
        "broken_driver_count": len(broken),
        "broken_drivers": [{"path": fc.data_path[:128], "reason": reason} for fc, reason in broken[:32]],
        "driver_count": len(drivers), "angelo_sync_driver_count": angelo_sync,
        "external_driver_count": len(drivers) - angelo_sync, "compare": compare_rows,
    }
    raw_groups = report.get("raw_duplicate_groups")
    if raw_groups and raw_groups != dup_groups:
        out["raw_duplicate_groups"] = [{"keep": g["keep"], "duplicates": g["duplicates"][:64], "max_diff": g["max_diff"]}
                                       for g in raw_groups[:32]]
    return out


def export_preset_dict(obj, name=None):
    """Extract non-Basis shape key values and mutes into a validated preset dict."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Preset export requires a MESH object")
    key = getattr(obj.data, "shape_keys", None)
    if key is None or len(key.key_blocks) < 2:
        raise ValueError("Mesh %r has no non-Basis shape keys" % obj.name)
    if not key.use_relative:
        raise ValueError("Preset export requires relative shape keys (use_relative=True)")
    values = {blk.name: float(blk.value) for blk in list(key.key_blocks)[1:]}
    mutes = {blk.name: bool(blk.mute) for blk in list(key.key_blocks)[1:]}
    preset_name = (name or obj.name or "Preset")[:128]
    return analyze.parse_preset(analyze.serialize_preset(preset_name, values, mutes, clamp=True))


def apply_preset_dict(obj, preset, *, apply_mutes=True, skip_driven=True):
    """Apply a validated preset dict/JSON onto ``obj`` without mutating driven/locked keys."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Preset apply requires a MESH object")
    key = getattr(obj.data, "shape_keys", None)
    if key is None or len(key.key_blocks) < 2:
        raise ValueError("Mesh %r has no non-Basis shape keys" % obj.name)
    if not key.use_relative:
        raise ValueError("Preset apply requires relative shape keys (use_relative=True)")
    parsed = analyze.parse_preset(preset)
    driven = drv.animated_key_names(key)[0] if skip_driven else set()
    applied = skipped_driven = missing = 0
    missing_names = set()
    for k_name, val in parsed["values"].items():
        blk = key.key_blocks.get(k_name)
        if blk is None or blk == key.key_blocks[0]:
            missing += 1
            missing_names.add(k_name)
            continue
        if k_name in driven or getattr(blk, "lock_shape", False):
            skipped_driven += 1
            continue
        blk.value = max(blk.slider_min, min(blk.slider_max, float(val)))
        applied += 1
    if apply_mutes:
        for k_name, flag in parsed["mutes"].items():
            blk = key.key_blocks.get(k_name)
            if blk is None or blk == key.key_blocks[0]:
                if k_name not in missing_names:
                    missing += 1
                    missing_names.add(k_name)
                continue
            if k_name in driven or getattr(blk, "lock_shape", False):
                continue
            blk.mute = bool(flag)
    return {"name": parsed["name"], "applied": applied, "skipped_driven": skipped_driven, "missing": missing}


def _resolve_preset_path(filepath):
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("Preset filepath must be a non-empty path")
    resolved = bpy.path.abspath(filepath)
    if not resolved or resolved.startswith("//"):
        raise ValueError("Save the .blend file before using a Blender-relative '//' preset path")
    return Path(resolved)


def save_preset_file(obj, filepath, name=None):
    """Atomically save a mesh's shape key preset as UTF-8 .json (interactive Blender operator only)."""
    path = _resolve_preset_path(filepath)
    if path.suffix.lower() != ".json":
        raise ValueError("Preset filepath must use the .json extension")
    if path.is_symlink():
        raise ValueError("Refusing to overwrite symbolic link: %s" % path)
    if not path.parent.is_dir():
        raise ValueError("Preset parent directory does not exist: %s" % path.parent)
    owned_paths.require_writable(path)
    preset = export_preset_dict(obj, name=name)
    text = analyze.serialize_preset(preset["name"], preset["values"], preset["mutes"])
    raw = text.encode("utf-8")
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=str(path.parent), prefix="angelo_preset_",
                                         suffix=".tmp", delete=False) as handle:
            tmp_path = Path(handle.name)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink():
            raise ValueError("Refusing to overwrite symbolic link: %s" % path)
        shared_replace.replace(str(tmp_path), str(path))
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return {"filepath": str(path), "name": preset["name"], "keys": len(preset["values"])}


def load_preset_file(obj, filepath, *, apply_mutes=True):
    """Safely open once (no-follow, regular file, bounded read, delete-sharing) and apply a JSON preset file.

    Uses ``shared_replace.open_file(..., nofollow=True)`` (POSIX ``O_NOFOLLOW``; Windows ``nofollow.guarded``
    two-look identity check over the delete-sharing open).
    """
    path = _resolve_preset_path(filepath)
    if path.is_symlink():
        raise ValueError("Cannot open preset file %s: symbolic link" % path)
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        with shared_replace.open_file(str(path), flags, nofollow=True) as handle:
            st = os.fstat(handle.fileno())
            if not stat.S_ISREG(st.st_mode):
                raise ValueError("Preset path is not a regular file: %s" % path)
            raw = handle.read(analyze.MAX_PRESET_BYTES + 1)
    except OSError as err:
        raise ValueError("Cannot open preset file %s: %s" % (path, err)) from err
    if len(raw) > analyze.MAX_PRESET_BYTES:
        raise ValueError("Preset file exceeds maximum size of %d bytes" % analyze.MAX_PRESET_BYTES)
    return apply_preset_dict(obj, raw, apply_mutes=apply_mutes)
