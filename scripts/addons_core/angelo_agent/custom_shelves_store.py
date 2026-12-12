# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JSON persistence (mtime-cached) and safe operator dispatch for Custom Shelves & Pie Menus."""

import copy
import os
from pathlib import Path

try:
    import bpy
except ImportError:
    bpy = None

from .shelves_migrator_spec import (
    default_shelves_config,
    is_safe_shelf_operator,
    normalize_shelves_config,
    serialize_shelves_config,
)

SHELVES_FILE = "custom_shelves.json"
# Cache keyed by resolved path string -> (mtime_ns, size, normalized_cfg) so draw paths do zero file reads.
_SHELVES_CACHE = {}


def shelves_config_path(base_dir=None):
    """Resolve user state JSON path for custom shelves & pie menus."""
    if base_dir is not None:
        root = Path(base_dir)
    else:
        from . import ui
        root = Path(ui.state_directory())
    return root / SHELVES_FILE


def invalidate_shelves_cache(base_dir=None):
    """Invalidate cached shelves data for ``base_dir`` (or all cached paths when omitted)."""
    if base_dir is None:
        _SHELVES_CACHE.clear()
        return
    key = str(shelves_config_path(base_dir))
    _SHELVES_CACHE.pop(key, None)


def load_shelves(base_dir=None):
    """Load and normalize user custom shelves config, cached by ``(path, mtime_ns, size)``."""
    from . import change_clock, shared_replace

    path = shelves_config_path(base_dir)
    key = str(path)
    try:
        st = os.stat(path)
    except OSError:
        _SHELVES_CACHE.pop(key, None)
        return default_shelves_config()

    sig = change_clock.cache_key(st, (st.st_mtime_ns, st.st_size))
    cached = _SHELVES_CACHE.get(key)
    if cached is not None and cached[0] == sig:
        return copy.deepcopy(cached[1])

    try:
        raw = shared_replace.read_text(path, encoding="utf-8")
    except OSError:
        _SHELVES_CACHE.pop(key, None)
        return default_shelves_config()
    norm = normalize_shelves_config(raw)
    _SHELVES_CACHE[key] = (sig, norm)
    return copy.deepcopy(norm)


def save_shelves(cfg, base_dir=None):
    """Atomically write validated custom shelves JSON and invalidate/refresh cache."""
    from . import change_clock, owned_paths, shared_replace

    norm = normalize_shelves_config(cfg)
    path = shelves_config_path(base_dir)
    owned_paths.require_writable(path.parent)
    owned_paths.require_writable(path)
    key = str(path)
    _SHELVES_CACHE.pop(key, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    owned_paths.require_writable(tmp)
    tmp.write_text(serialize_shelves_config(norm), encoding="utf-8")
    shared_replace.replace(tmp, path)
    try:
        st = os.stat(path)
        _SHELVES_CACHE[key] = (change_clock.cache_key(st, (st.st_mtime_ns, st.st_size)), copy.deepcopy(norm))
    except OSError:
        pass
    return norm


def reset_shelves(base_dir=None):
    """Restore curated starter shelves & radial pie menu."""
    return save_shelves(default_shelves_config(), base_dir=base_dir)


def _view3d_override(preferred_window=None):
    """Find a live VIEW_3D area/region override via ``angelo_live_windows``, preferring the originating window."""
    if bpy is None:
        return None
    import angelo_live_windows as live_windows
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return None
    candidates = []
    ctx_win = preferred_window or getattr(bpy.context, "window", None)
    if ctx_win is not None:
        candidates.append(ctx_win)
    for win in live_windows.windows(wm):
        if win not in candidates:
            candidates.append(win)
    for win in candidates:
        if live_windows.screenless(win):
            continue
        for area in live_windows.areas(win):
            if area.type != "VIEW_3D":
                continue
            region = next((r for r in area.regions if r.type == "WINDOW"), None)
            ov = {"window": win, "area": area}
            if region is not None:
                ov["region"] = region
            return ov
    return None


def is_operator_registered(op_idname):
    """Return True strictly when ``op_idname`` resolves to a registered Blender operator via ``get_rna_type()``."""
    if bpy is None or not isinstance(op_idname, str) or "." not in op_idname:
        return False
    mod_name, fn_name = op_idname.split(".", 1)
    mod = getattr(bpy.ops, mod_name, None)
    fn = getattr(mod, fn_name, None) if mod is not None else None
    if fn is None:
        return False
    try:
        return fn.get_rna_type() is not None
    except (KeyError, AttributeError, RuntimeError):
        return False


def run_safe_shelf_operator(op_idname):
    """Invoke a validated non-grant shelf/pie operator cleanly and return ``(ok, detail)``."""
    if not is_safe_shelf_operator(op_idname):
        raise ValueError(f"Refused non-allowlisted shelf operator: {op_idname!r}")
    if bpy is None:
        return False, "Blender runtime unavailable"
    mod_name, fn_name = op_idname.split(".", 1)
    mod = getattr(bpy.ops, mod_name, None)
    fn = getattr(mod, fn_name, None) if mod is not None else None
    if fn is None:
        raise ValueError(f"Operator not registered: {op_idname!r}")
    try:
        rna = fn.get_rna_type()
    except (KeyError, AttributeError, RuntimeError) as exc:
        raise ValueError(f"Operator not registered: {op_idname!r}") from exc
    if rna is None:
        raise ValueError(f"Operator not registered: {op_idname!r}")

    override = _view3d_override()
    try:
        if override:
            with bpy.context.temp_override(**override):
                res = fn("INVOKE_DEFAULT")
        else:
            res = fn("INVOKE_DEFAULT")
    except RuntimeError as exc:
        return False, str(exc)
    if isinstance(res, set) and (res & {"FINISHED", "RUNNING_MODAL"}):
        return True, res
    return False, f"Operator cancelled: {op_idname}"
