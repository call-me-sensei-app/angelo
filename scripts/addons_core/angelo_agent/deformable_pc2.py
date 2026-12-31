# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ownership, publication and rollback of Angelo's PC2 playback modifier."""

import json
import os
from pathlib import Path
import stat
import tempfile

from .deformable_solver_spec import CACHE_MOD_NAME, DEFORMABLE_META_PROP, DEFORMABLE_REST_SK

_OWNER = "_angelo_pc2_owner"
_FIELDS = ("cache_format", "filepath", "play_mode", "time_mode", "frame_scale", "frame_start")


def _candidate(obj):
    return next((m for m in obj.modifiers if m.name == CACHE_MOD_NAME), None)


def _owner(mod):
    return json.dumps([getattr(mod, "persistent_uid", 0), mod.filepath])


def owned_modifier(obj, *, strict=False):
    """Require native type, file format and a matching receipt, including for Reset and refine."""
    mod = _candidate(obj)
    if mod is None:
        return None
    if mod.type == "MESH_CACHE" and mod.cache_format == "PC2" and mod.filepath:
        marker = obj.get(_OWNER) if hasattr(obj, "get") else None
        if marker == _owner(mod):
            return mod
        # Previously shipped PC2 bakes recorded the path on the simulated mesh.
        if marker is None and hasattr(getattr(obj, "data", None), "get"):
            try:
                meta = json.loads(obj.data.get(DEFORMABLE_META_PROP, "{}"))
            except (ValueError, TypeError):
                meta = {}
            if isinstance(meta, dict) and meta.get("bake_mode") == "POINT_CACHE_PC2" and meta.get("cache_path") == mod.filepath:
                return mod
    if strict:
        raise ValueError(f"Modifier {CACHE_MOD_NAME!r} on {obj.name!r} is not an owned MESH_CACHE PC2 modifier")
    return None


def remove_owned(obj):
    mod = owned_modifier(obj)
    if mod is not None:
        obj.modifiers.remove(mod)
        if _OWNER in obj:
            del obj[_OWNER]


def _settings(mod):
    return {k: getattr(mod, k) for k in _FIELDS if hasattr(mod, k)}


def _apply(mod, fields):
    for key in _FIELDS:
        if key in fields and getattr(mod, key, None) != fields[key]:
            setattr(mod, key, fields[key])
            if getattr(mod, key) != fields[key]:
                raise RuntimeError(f"PC2 modifier rejected {key}")


def _regular(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Invalid PC2 cache file {path}")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def bake_pc2(obj, path, frames, start, writer):
    """Prepare a sibling file before configuring RNA. Replace last, preserving the existing modifier."""
    old = owned_modifier(obj, strict=True)
    settings = _settings(old) if old else {}
    marker = obj.get(_OWNER)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    original = _regular(path)
    if original:
        with path.open("rb") as fp:
            if fp.read(12) != b"POINTCACHE2\0":
                raise ValueError(f"Refusing to overwrite a non-PC2 file at {path}")
    from .deformable_solver_helpers import ensure_rest_shape_key
    keys = obj.data.shape_keys
    had_rest = keys is not None and DEFORMABLE_REST_SK in keys.key_blocks
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".pc2.tmp", delete=False) as handle:
        stage = Path(handle.name)
    mod = old
    try:
        receipt = writer(stage, frames, start_frame=start)
        if stage.stat().st_size != receipt["bytes"]:
            raise OSError("Incomplete PC2 staging write")
        ensure_rest_shape_key(obj)
        if old is None:
            mod = obj.modifiers.new(CACHE_MOD_NAME, "MESH_CACHE")
        _apply(mod, dict(cache_format="PC2", filepath=str(path), play_mode="SCENE", time_mode="FRAME",
                         frame_scale=1.0, frame_start=float(start)))
        obj[_OWNER] = _owner(mod)
        if _regular(path) != original:
            raise RuntimeError(f"PC2 destination changed during baking: {path}")
        os.replace(stage, path)
    except Exception:
        if old is not None:
            _apply(old, settings)
        elif mod is not None:
            obj.modifiers.remove(mod)
        if marker is not None:
            obj[_OWNER] = marker
        elif _OWNER in obj:
            del obj[_OWNER]
        if keys is None and obj.data.shape_keys is not None:
            obj.shape_key_clear()
        elif keys is not None and not had_rest and DEFORMABLE_REST_SK in keys.key_blocks:
            obj.shape_key_remove(keys.key_blocks[DEFORMABLE_REST_SK])
        raise
    finally:
        stage.unlink(missing_ok=True)


def snapshot_pc2(obj, store):
    from .deformable_solver_helpers import safe_pc2_filepath
    default = Path(safe_pc2_filepath(None, obj.name))
    mod = owned_modifier(obj)
    snap = {"owner": obj.get(_OWNER) if hasattr(obj, "get") else None,
            "pc2": None, "default_pc2_path": str(default), "pre_default_pc2": None,
            "foreign_pc2": mod is None and _candidate(obj) is not None}
    if snap["foreign_pc2"]:
        return snap
    snap["default_pc2_existed"] = bool(_regular(default))
    if snap["default_pc2_existed"]:
        snap["pre_default_pc2"] = (str(default.resolve()), str(default), store.capture(default))
    if mod is not None:
        path = Path(mod.filepath)
        payload = None
        if path.is_absolute() and path != default and _regular(path):
            payload = store.capture(path)
        snap["pc2"] = dict(_settings(mod), name=mod.name, type=mod.type, bytes=payload,
                           uid=getattr(mod, "persistent_uid", None))
    return snap


def restore_pc2(obj, snap, write, errors):
    if snap.get("foreign_pc2"):
        return
    original = snap.get("pc2")
    default = snap.get("default_pc2_path")
    pre = snap.get("pre_default_pc2")
    cur = _candidate(obj)
    if cur is not None and (cur.type != "MESH_CACHE" or cur.cache_format != "PC2"):
        raise RuntimeError(f"PC2 modifier on {obj.name!r} was replaced by an unrelated modifier")
    owned = owned_modifier(obj)
    if original and (cur is None or (original.get("uid") and original["uid"] != cur.persistent_uid)):
        raise RuntimeError("Original PC2 modifier is missing or has been replaced")
    if original:
        if original.get("type") != "MESH_CACHE" or original.get("cache_format") != "PC2":
            raise ValueError("Invalid PC2 snapshot")
        if original.get("bytes") is not None:
            write(original["filepath"], original["bytes"], "PC2")
    if pre:
        write(pre[1], pre[2], "default PC2")
    elif default and not snap.get("default_pc2_existed", False) and owned and owned.filepath == default:
        try:
            Path(default).unlink(missing_ok=True)
        except OSError as err:
            errors.append(("default PC2", err))
    if original:
        _apply(cur, original)
    elif owned is not None and default and str(owned.filepath) == default:
        remove_owned(obj)
    if snap.get("owner") is not None:
        obj[_OWNER] = snap["owner"]
    elif "owner" in snap and hasattr(obj, "get") and obj.get(_OWNER) is not None:
        del obj[_OWNER]


def strip_intermediate_pc2(obj, snap):
    """Discard only the coarse pass's verified modifier and undo its file publication."""
    if snap.get("pc2") or snap.get("foreign_pc2"):
        return
    mod = owned_modifier(obj)
    if mod is None:
        return
    if mod.filepath != snap.get("default_pc2_path"):
        raise RuntimeError("Intermediate PC2 destination does not match the transaction")
    previous = snap.get("pre_default_pc2")
    if previous:
        from .studios.sim_pipeline.cache_files import atomic_restore
        atomic_restore(previous[1], previous[2])
    elif not snap.get("default_pc2_existed", False):
        Path(mod.filepath).unlink(missing_ok=True)
    remove_owned(obj)
