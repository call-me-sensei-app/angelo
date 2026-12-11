# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Layout summaries, placement conversion, source validation, private directory allocation,
and PID owner-marker helpers for parallel external-subagent part workers (``external_parts``).

No ``bpy`` at import.
"""

import json
import math
import os
import re
import secrets
import shutil
import time
from pathlib import Path

from . import external_background, external_clients, nofollow, owned_paths

_SLUG = re.compile(r"[^A-Za-z0-9._-]+")
_OWNER_FILE = ".angelo-part-owner.json"


def _slug(name):
    cleaned = _SLUG.sub("-", str(name or "").strip()).strip("-.")[:32]
    return cleaned or "part"


def _finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _layout_size(layout):
    if not isinstance(layout, dict):
        return None
    val = layout.get("size")
    if val is None:
        val = layout.get("size_m")
    return val


def _layout_bounds(layout):
    if not isinstance(layout, dict):
        return None
    val = layout.get("bounds")
    if val is None:
        val = layout.get("bounds_m")
    return val


def _layout_summary(layout):
    """Pure in-memory summary of ``layout`` from the worker (never calls ``bpy`` or disk I/O)."""
    if not isinstance(layout, dict):
        return {"objects": 0, "collections": 0, "size_m": None, "bounds_m": None}
    raw_count = layout.get("object_count")
    if isinstance(raw_count, int) and not isinstance(raw_count, bool):
        count = raw_count
    else:
        objects = layout.get("objects")
        count = len(objects) if isinstance(objects, list) else 0
    collections = layout.get("collections")
    col_count = len(collections) if isinstance(collections, list) else 0
    return {
        "objects": count,
        "collections": col_count,
        "size_m": _layout_size(layout),
        "bounds_m": _layout_bounds(layout),
    }


def _rotated_scaled_min_z(bounds, scale, rot_rad):
    """Exact lowest Z of the 8 corners of ``bounds = [[min], [max]]`` after ``scale`` and XYZ Euler ``rot_rad``."""
    if not (isinstance(bounds, (list, tuple)) and len(bounds) == 2
            and isinstance(bounds[0], (list, tuple)) and len(bounds[0]) == 3
            and isinstance(bounds[1], (list, tuple)) and len(bounds[1]) == 3):
        return None
    try:
        low = [float(v) for v in bounds[0]]
        high = [float(v) for v in bounds[1]]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in low + high):
        return None
    sx, sy, sz = scale
    rx, ry, _rz = rot_rad
    cx, sx_r = math.cos(rx), math.sin(rx)
    cy, sy_r = math.cos(ry), math.sin(ry)
    best = None
    for x in (low[0], high[0]):
        x1 = sx * x
        for y in (low[1], high[1]):
            y0 = sy * y
            for z in (low[2], high[2]):
                z0 = sz * z
                # Apply Rx then Ry (Blender XYZ Euler: Rz @ Ry @ Rx; Rz preserves Z).
                z1 = y0 * sx_r + z0 * cx
                z2 = -x1 * sy_r + z1 * cy
                if best is None or z2 < best:
                    best = z2
    return best


def _convert_placements(raw_placements, layout):
    """Translate user-friendly MCP placements (``rotation_deg``, scalar/vec3 ``scale``, ``ground``)
    into ``worker_merge``'s exact placement dicts (radians, 3-vector scale). Always raises ``ValueError``
    on malformed inputs (never ``TypeError``)."""
    if raw_placements is None or raw_placements == []:
        return [{}]
    if not isinstance(raw_placements, list):
        raise ValueError("placements must be a list")
    bounds = _layout_bounds(layout)
    converted = []
    for item in raw_placements:
        if not isinstance(item, dict):
            raise ValueError("Each placement must be an object")
        extra = set(item) - {"location", "rotation_deg", "scale", "ground"}
        if extra:
            raise ValueError(f"Unknown placement key(s): {', '.join(sorted(extra))}")
        entry = {}
        scale_vec = [1.0, 1.0, 1.0]
        if "scale" in item and item["scale"] is not None:
            scale = item["scale"]
            if _finite_number(scale):
                scale_vec = [float(scale), float(scale), float(scale)]
            elif isinstance(scale, (list, tuple)) and len(scale) == 3 and all(_finite_number(v) for v in scale):
                scale_vec = [float(v) for v in scale]
            else:
                raise ValueError("scale must be a finite number or [sx, sy, sz] of finite numbers")
            if any(abs(v) < 1e-6 for v in scale_vec):
                raise ValueError("scale may not be zero")
            entry["scale"] = scale_vec
        rot_rad = [0.0, 0.0, 0.0]
        if "rotation_deg" in item and item["rotation_deg"] is not None:
            rot_deg = item["rotation_deg"]
            if not (isinstance(rot_deg, (list, tuple)) and len(rot_deg) == 3 and all(_finite_number(v) for v in rot_deg)):
                raise ValueError("rotation_deg must be [rx, ry, rz] of finite numbers")
            rot_rad = [math.radians(float(v)) for v in rot_deg]
            entry["rotation"] = rot_rad
        if "location" in item and item["location"] is not None:
            loc = item["location"]
            if not (isinstance(loc, (list, tuple)) and len(loc) == 3 and all(_finite_number(v) for v in loc)):
                raise ValueError("location must be [x, y, z] of finite numbers")
            entry["location"] = [float(v) for v in loc]
        if "ground" in item and item["ground"] is not None:
            if not _finite_number(item["ground"]):
                raise ValueError("ground must be a finite number")
            ground = float(item["ground"])
            base_loc = list(entry.get("location", [0.0, 0.0, 0.0]))
            min_z = _rotated_scaled_min_z(bounds, scale_vec, rot_rad)
            base_loc[2] = ground - min_z if min_z is not None else ground
            entry["location"] = base_loc
        converted.append(entry)
    return converted


def _validate_source_blend(raw_path, *, state_directory=None, environ=None):
    """Fast main-thread validation of ``source_file`` (no disk copy; open/magic/copy happen off-thread)."""
    if not isinstance(raw_path, str) or not raw_path.strip() or len(raw_path) > 4096 or "\x00" in raw_path:
        raise ValueError("source_file must be a non-empty .blend file path")
    source = Path(raw_path)
    if not source.is_absolute():
        raise ValueError("source_file must be an absolute path")
    if source.suffix.lower() != ".blend":
        raise ValueError("source_file must be a .blend file")
    external_background.check_no_link_ancestors(source, include_leaf=True, label="source_file")
    if external_background._is_private_path(source, state_directory=state_directory, environ=environ):
        raise ValueError("source_file cannot be inside Angelo's private state folders")
    return source


def _ensure_private_tree(base, *parts):
    """Create ``base/parts...`` step-by-step with owner-only ``0o700`` permissions on every level."""
    current = Path(base)
    owned_paths.require_writable(current).mkdir(parents=True, exist_ok=True, mode=0o700)
    for part in parts:
        current = current / part
        owned_paths.require_writable(current).mkdir(exist_ok=True, mode=0o700)
        try:
            external_clients._make_private(owned_paths.require_writable(current))
        except OSError:
            pass
    return current


def _write_part_owner(part_dir):
    """Record this Angelo process's PID inside ``part_dir`` so other instances never sweep live parts."""
    marker = Path(part_dir) / _OWNER_FILE
    try:
        owned_paths.require_writable(marker)
        data = json.dumps({"pid": os.getpid()}).encode("utf-8")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(marker, flags, 0o600)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
    except OSError:
        pass


def _part_owner_alive(part_dir):
    """True when ``part_dir`` carries an owner marker whose PID is still running (or unreadable/ambiguous)."""
    from . import external_cli_files
    marker = Path(part_dir) / _OWNER_FILE
    if not marker.exists():
        # Legacy directory without owner marker: treat as live if touched very recently to avoid racing a creator.
        try:
            age = time.time() - os.lstat(part_dir).st_mtime
            return age < 15.0
        except OSError:
            return True
    try:
        fd = nofollow.open(marker, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        try:
            raw = os.read(fd, 512)
        finally:
            os.close(fd)
        info = json.loads(raw.decode("utf-8"))
        pid = info.get("pid") if isinstance(info, dict) else None
        if type(pid) is not int or pid <= 0:
            return False
        if pid == os.getpid():
            return False   # Current process restarting/sweeping its own leftover dirs before opening any new parts.
        return bool(external_cli_files.process_alive(pid))
    except OSError:
        return True
    except (ValueError, TypeError):
        return False


def _allocate_part_dir(root, prefix):
    """Allocate a fresh, unique, owner-only directory inside ``root`` (never reuses an existing directory)."""
    made = owned_paths.make_dir(root, prefix)
    if made is not None:
        path = Path(made)
        try:
            external_clients._make_private(owned_paths.require_writable(path))
        except OSError:
            pass
        _write_part_owner(path)
        return path
    for _ in range(16):
        candidate = root / f"{prefix}{secrets.token_hex(6)}"
        try:
            owned_paths.require_writable(candidate).mkdir(mode=0o700, exist_ok=False)
        except FileExistsError:
            continue
        try:
            external_clients._make_private(owned_paths.require_writable(candidate))
        except OSError:
            pass
        owned_paths.own(candidate)
        _write_part_owner(candidate)
        return candidate
    raise OSError("Could not allocate a unique part directory")


def _remove_part_dir(part_dir):
    try:
        if os.path.lexists(part_dir):
            owned_paths.require_writable(part_dir)
            if owned_paths.owned(part_dir):
                owned_paths.remove_tree(part_dir)
            else:
                shutil.rmtree(part_dir, ignore_errors=True)
    except OSError:
        try:
            owned_paths.require_writable(part_dir)
            shutil.rmtree(part_dir, ignore_errors=True)
        except OSError:
            pass
