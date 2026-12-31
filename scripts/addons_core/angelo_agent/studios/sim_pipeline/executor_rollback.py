# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene, garment, PC2 and native PointCache transaction snapshots."""

from contextlib import ExitStack
import os
import uuid
from pathlib import Path
import re
import stat

from ...deformable_pc2 import restore_pc2, snapshot_pc2
from ...ipc_pointcache import _PREV_CACHE_PROP, _find_prev_for_slot, _load_prev_entries
from ..airflow.spec import AIRFLOW_RECIPE_PROP
from . import ptcache_mem_backup as memory
from .cache_files import RecoveryFiles, atomic_restore
from .hair_rollback import restore_hair_snapshot, snapshot_hair_state  # noqa: F401
from .spec import PIPELINE_PROP, RESULTS_PROP

SCENE_AIR_CACHE_KEYS = (
    AIRFLOW_RECIPE_PROP,
    PIPELINE_PROP,
    "angelo_airflow_cache_v1",
    "angelo_airflow_cache_doc",
    "angelo_airflow_scene_uid",
    RESULTS_PROP,
)


def snapshot_scene_air_props(scene):
    return {k: (k in scene, scene.get(k)) for k in SCENE_AIR_CACHE_KEYS} if scene is not None else {}


def _raise_errors(errors):
    if len(errors) == 1:
        raise errors[0][1]
    if errors:
        raise RuntimeError("; ".join(f"{name}: {exc}" for name, exc in errors)) from errors[0][1]


def restore_scene_air_props(scene, prev_scene_air):
    if scene is None:
        return
    errors = []
    for key, (had, value) in prev_scene_air.items():
        try:
            if had:
                if key not in scene or scene[key] != value:
                    scene[key] = value
            elif key in scene:
                del scene[key]
        except Exception as err:
            errors.append((key, err))
    _raise_errors(errors)


def _resolve_disk_dir(raw):
    if not raw:
        return None
    if raw.startswith("//"):
        import bpy
        if not bpy.data.filepath:
            raise ValueError("Cannot resolve a relative PointCache directory in an unsaved file")
        raw = bpy.path.abspath(raw)
    return Path(raw).resolve()


def _shared_blendcache_dir():
    if memory._saved():
        import bpy
        path = Path(bpy.data.filepath)
        return path.parent / f"blendcache_{path.stem}"
    return None


def _pc_own_prefixes(obj_name, cache_name, use_external):
    """Return exact Blender pointcache.cc filename prefixes for this modifier's own .bphys files."""
    out = set()
    if cache_name: out.add(f"{cache_name}_")
    elif use_external: out.add("_")
    elif obj_name:
        bs = str(obj_name).encode("utf-8")
        out.add(bs.hex().upper() + "_")
        out.add("".join(f"{(b if b < 128 else (b - 256) & 0xFFFFFFFF):02X}" for b in bs) + "_")
    return out


def _is_own_bphys_file(fname, prefixes, index, use_external):
    suffix = ".bphys" if use_external and index < 0 else f"_{index:02d}.bphys"
    for prefix in prefixes:
        if fname.startswith(prefix) and fname.endswith(suffix):
            frame = fname[len(prefix):-len(suffix)]
            if re.fullmatch(r"-?[0-9]{5,10}", frame) and frame == f"{int(frame):06d}":
                return True
    return False


def _files(directory):
    """Missing before snapshot is distinct from unreadable or disappearing during enumeration."""
    try:
        info = directory.stat()
    except FileNotFoundError:
        return None, []
    if not stat.S_ISDIR(info.st_mode):
        raise NotADirectoryError(str(directory))
    names = os.listdir(directory)
    return (info.st_dev, info.st_ino), [directory / n for n in names if n.endswith(".bphys")]


def _snapshot_cache_modifiers(obj):
    if getattr(obj, "modifiers", None) is None:
        return None
    store = RecoveryFiles()
    try:
        snap = snapshot_pc2(obj, store)
        records = {}
        # No RNA toggles until every directory and every owned file is accounted for.
        for mod in obj.modifiers:
            if mod.type not in ("CLOTH", "SOFT_BODY") or getattr(mod, "point_cache", None) is None:
                continue
            pc = mod.point_cache
            if getattr(pc, "is_baking", False):
                raise ValueError(f"Cannot snapshot a running bake on {mod.name}")
            state = memory.cache_state(pc)
            directory = _resolve_disk_dir(pc.filepath) if pc.use_external else (
                _shared_blendcache_dir() if pc.use_disk_cache else None)
            spec = (_pc_own_prefixes(obj.name, pc.name, pc.use_external), pc.index, pc.use_external)
            files, existing, enumerated = {}, set(), {}
            if directory:
                identity, paths = _files(directory)
                enumerated[str(directory)] = identity
                for path in paths:
                    if not _is_own_bphys_file(path.name, *spec):
                        continue
                    if not stat.S_ISREG(path.lstat().st_mode):
                        raise ValueError(f"Invalid PointCache frame file {path}")
                    existing.add(str(path))
                    files[str(path)] = (str(path), store.capture(path))
            records[mod.name] = dict(
                state, type=mod.type, cache_name=pc.name, uid=getattr(mod, "persistent_uid", None),
                slot=int(getattr(getattr(pc, "point_caches", None), "active_index", 0)),
                bphys=files, existing_bphys=existing, enumerated_dirs=enumerated, spec=spec,
                had_mem_frames=not pc.use_external and not pc.use_disk_cache and memory.has_mem_cache_frames(pc),
            )
        for mod in obj.modifiers:
            rec = records.get(mod.name)
            if rec and rec["had_mem_frames"]:
                rec["mem_bphys"] = store.capture_memory(mod.point_cache)
        history = obj.get(_PREV_CACHE_PROP) if hasattr(obj, "get") else None
        return dict(snap, phys_mods=records, store=store, history=history)
    except Exception:
        store.close()
        raise


def _new_generation(obj, mod, snap):
    """Only remove a generation attached during this transaction. An arbitrary external path is never disposable."""
    if not mod.point_cache.use_external or not hasattr(obj, "get"):
        return None
    history = snap.get("history")
    if obj.get(_PREV_CACHE_PROP) == history:
        return None
    key, entry = _find_prev_for_slot(obj, mod, mod.point_cache)
    if not entry or (history and key in _load_prev_entries({_PREV_CACHE_PROP: history})[2]):
        return None
    return entry


def _discard_generation(obj, mod, snap):
    entry = _new_generation(obj, mod, snap)
    if not entry or not entry.get("created_modifier"):
        raise RuntimeError(f"Cannot verify ownership of new modifier {mod.name}")
    _clean_external_pc_dir(mod.point_cache, obj.name, entry=entry)
    obj.modifiers.remove(mod)


def _clean_external_pc_dir(pc, obj_name, *, entry):
    """Remove exact frame names only from a disposable generation, never a shared blendcache."""
    if pc is None or not pc.use_external:
        return
    directory = _resolve_disk_dir(pc.filepath)
    shared = _shared_blendcache_dir()
    if directory is None or (shared and directory == shared.resolve()):
        return
    spec = (_pc_own_prefixes(obj_name, pc.name, True), pc.index, True)
    identity, files = _files(directory)
    if identity is None:
        return
    if list(identity) != entry.get("directory_identity"):
        raise RuntimeError(f"IPC generation directory changed: {directory}")
    for path in files:
        if _is_own_bphys_file(path.name, *spec):
            frame = memory._frame(path.name)
            if frame and not entry["attached_start"] <= frame <= entry["attached_end"]:
                continue
            path.unlink(missing_ok=True)
    if not os.listdir(directory):
        directory.rmdir()


def _restore_frames(rec, write):
    errors = []
    for directory, original in rec.get("enumerated_dirs", {}).items():
        directory = Path(directory)
        current, files = _files(directory)
        if current and original and current != original:
            raise RuntimeError(f"PointCache directory replaced during simulation: {directory}")
        if original is not None:
            for path in files:
                if str(path) not in rec["existing_bphys"] and _is_own_bphys_file(path.name, *rec["spec"]):
                    try:
                        path.unlink(missing_ok=True)
                    except OSError as err:
                        errors.append((path.name, err))
    for path, source in rec.get("bphys", {}).values():
        write(path, source, Path(path).name)
    _raise_errors(errors)


def _restore_slot(pc, rec):
    state = {key: rec[key] for key in memory.cache_state(pc) if key in rec}
    state["name"] = rec["cache_name"]
    backup = rec.get("mem_bphys")
    if backup:
        try:
            memory.restore_mem_cache(
                pc, *backup, orig_name=state["name"], orig_index=state["index"], orig_filepath=state["filepath"],
                frame_start=state["frame_start"], frame_end=state["frame_end"], baked=state["is_baked"],
            )
        except Exception as exc:
            raise RuntimeError(f"{exc}. Memory cache recovery at {backup[0]}") from exc
    elif rec.get("had_mem_frames") and memory._saved():
        raise RuntimeError("Missing in-memory PointCache backup after document save")
    else:
        # External settings may have been assigned before the first files appeared. In that
        # case merely setting filepath again would force disk+baked. Defer visibility of
        # those exact inventoried frames until RNA has restored the original configuration.
        if state["use_external"] and not state["use_disk_cache"] and memory.cache_state(pc) == state:
            return
        with ExitStack() as deferred:
            if state["use_external"] and not state["use_disk_cache"]:
                for path, _ in rec["bphys"].values():
                    frame = Path(path)
                    hidden = frame.with_name(f".hold-{uuid.uuid4().hex}")
                    os.replace(frame, hidden)
                    deferred.callback(os.replace, hidden, frame)
            memory.restore_settings(pc, state, reload=state["use_external"])


def _restore_cache_modifiers(obj, snap):
    if not snap or getattr(obj, "modifiers", None) is None:
        return
    mod_errors = []
    snap.pop("retry_history", None)

    def write(path, source, label):
        try:
            atomic_restore(path, source)
        except Exception as err:
            mod_errors.append((label, err))

    try:
        restore_pc2(obj, snap, write, mod_errors)
    except Exception as err:
        mod_errors.append(("PC2", err))

    originals = snap.get("phys_mods", {})
    for name, rec in originals.items():
        try:
            _restore_frames(rec, write)
        except Exception as err:
            mod_errors.append((name, err))
    seen = set()
    for mod in list(obj.modifiers):
        if mod.type not in ("CLOTH", "SOFT_BODY"):
            continue
        name = mod.name
        entry = None
        try:
            rec = originals.get(name)
            pc = mod.point_cache
            if rec is None:
                _discard_generation(obj, mod, snap)
                continue
            seen.add(name)
            if mod.type != rec["type"] or (rec.get("uid") and rec["uid"] != mod.persistent_uid):
                raise RuntimeError(f"PointCache modifier {name} was replaced")
            slots = getattr(pc, "point_caches", None)
            if slots is not None and slots.active_index != rec["slot"]:
                raise RuntimeError(f"Active PointCache slot changed on {name}")
            # Do not delete the current attachment until the previous state has passed read-back.
            current = memory.cache_state(pc)
            entry = _new_generation(obj, mod, snap)
            _restore_slot(pc, rec)
            if entry and current["filepath"] != rec["filepath"]:
                from types import SimpleNamespace
                _clean_external_pc_dir(SimpleNamespace(**current), obj.name, entry=entry)
                memory.discard_generation_backup(entry)
        except Exception as err:
            mod_errors.append((name, err))
            # If the failed import reattached the new generation, its Restore Prev
            # record must remain reachable even after the general ID property rollback.
            if entry and pc.use_external and pc.filepath == entry["attached_filepath"]:
                snap["retry_history"] = obj.get(_PREV_CACHE_PROP)
    for name in originals.keys() - seen:
        mod_errors.append((name, RuntimeError(f"Missing original modifier {name}")))
    if ("history" in snap and not snap.get("retry_history") and hasattr(obj, "get")
            and obj.get(_PREV_CACHE_PROP) != snap["history"]):
        try:
            if snap["history"] is not None:
                obj[_PREV_CACHE_PROP] = snap["history"]
            else:
                del obj[_PREV_CACHE_PROP]
        except Exception as err:
            mod_errors.append(("IPC attachment history", err))
    store = snap.get("store")
    if store:
        if mod_errors:
            store.retain()
        else:
            store.close(recovered=True)
    _raise_errors(mod_errors)


def snapshot_garment_state(obj):
    """Capture non-destructive pose/props, PC2/modifier caches AND full coarse blob for transactional rollback."""
    me = getattr(obj, "data", None)
    if me is None or not hasattr(getattr(me, "vertices", None), "foreach_get"):
        return None
    import numpy as np
    from ...deformable_solver_spec import DEFORMABLE_REST_SK
    from ..ipc_refine.anim_backup import snapshot_sim_shape_keys
    from ..ipc_refine.backup import (
        COARSE_BACKUP_PROP, REFINE_META_PROP, snapshot_angelo_props, snapshot_coarse_backup_blob,
    )
    from ..ipc_refine.ops_helpers import _get_sk_action_ref, _snapshot_loose_edges
    from ..tailor.finished_view_seams import read_fv_meta
    from ..tailor.spec import FINISHED_VIEW_MAT_MOD_NAME, FINISHED_VIEW_MOD_NAME, FINISHED_VIEW_SOLIDIFY_NAME

    n_v = len(me.vertices)
    buf = np.empty(n_v * 3, dtype=np.float32)
    me.vertices.foreach_get("co", buf)
    sks = getattr(me, "shape_keys", None)
    rest_co = None
    if sks is not None and DEFORMABLE_REST_SK in sks.key_blocks:
        rb = np.empty(n_v * 3, dtype=np.float32)
        sks.key_blocks[DEFORMABLE_REST_SK].data.foreach_get("co", rb)
        rest_co = rb
    fv_meta = read_fv_meta(me)
    has_fv = any(
        m.name in (FINISHED_VIEW_MOD_NAME, FINISHED_VIEW_SOLIDIFY_NAME, FINISHED_VIEW_MAT_MOD_NAME)
        for m in getattr(obj, "modifiers", ())
    )
    return {
        "obj": obj, "topo": (n_v, len(me.edges), len(me.polygons)),
        "start_local": buf.reshape(n_v, 3).astype(np.float64),
        "loose_edges": _snapshot_loose_edges(obj), "had_sk": sks is not None,
        "sim_rest": rest_co, "sim_snap": snapshot_sim_shape_keys(obj),
        "blob": snapshot_coarse_backup_blob(obj),
        "orig_backup": me[COARSE_BACKUP_PROP] if COARSE_BACKUP_PROP in me else None,
        "orig_rmeta": me[REFINE_META_PROP] if REFINE_META_PROP in me else None,
        "orig_action_ref": _get_sk_action_ref(obj),
        "orig_props": snapshot_angelo_props(me),
        "orig_obj_props": snapshot_angelo_props(obj),
        "orig_fv": (dict(fv_meta) if (fv_meta and has_fv) else None),
        "cache_mods": _snapshot_cache_modifiers(obj),
    }


def _restore_geometry(snap):
    """Roll back a mutated garment non-destructively (geometry first, then cache modifiers so vertex count matches!)."""
    if not snap:
        return
    from ..ipc_refine.anim_backup import rollback_failed_transfer
    from ..ipc_refine.backup import COARSE_BACKUP_PROP, REFINE_META_PROP, restore_angelo_props, restore_coarse_mesh
    from ..ipc_refine.ops_helpers import _restore_local_start_pose, _restore_loose_edges_in_place
    from ..tailor.finished_view import remove_finished_view

    obj = snap["obj"]; me = getattr(obj, "data", None)
    if me is None: return
    remove_finished_view(obj); v0, e0, p0 = snap["topo"]
    if (len(me.vertices), len(me.polygons)) == (v0, p0):
        if len(me.edges) != e0: _restore_loose_edges_in_place(obj, snap["loose_edges"])
        try:
            _restore_local_start_pose(obj, snap["start_local"], remove_all_sk_if_new=(not snap["had_sk"]), orig_sim_rest_co=snap["sim_rest"], orig_sim_snap=snap["sim_snap"], orig_action_ref=snap["orig_action_ref"])
        finally:
            restore_angelo_props(me, snap["orig_props"])
            if snap.get("orig_backup") is not None: me[COARSE_BACKUP_PROP] = snap["orig_backup"]
            elif COARSE_BACKUP_PROP in me: del me[COARSE_BACKUP_PROP]
            if snap.get("orig_rmeta") is not None: me[REFINE_META_PROP] = snap["orig_rmeta"]
            elif REFINE_META_PROP in me: del me[REFINE_META_PROP]
    else:
        rollback_failed_transfer(
            obj, snap["blob"], snap["orig_backup"], snap["orig_rmeta"], restore_fn=restore_coarse_mesh,
            orig_action_ref=snap["orig_action_ref"], orig_angelo_props=snap["orig_props"],
        )


def restore_garment_snapshot(snap):
    if not snap:
        return
    from ..tailor.finished_view import rebuild_finished_view_after_refine
    errors = []
    try:
        _restore_geometry(snap)
    except Exception as exc:
        errors.append(("geometry", exc))
    try:
        _restore_cache_modifiers(snap["obj"], snap.get("cache_mods"))
    except Exception as exc:
        errors.append(("caches", exc))
    # Cache rollback needs the current attachment and PC2 ownership records before restoring ID properties.
    try:
        from ..ipc_refine.backup import restore_angelo_props
        restore_angelo_props(snap["obj"], snap.get("orig_obj_props"))
        retry_history = (snap.get("cache_mods") or {}).get("retry_history")
        if retry_history:
            snap["obj"][_PREV_CACHE_PROP] = retry_history
    except Exception as exc:
        errors.append(("object properties", exc))
    if snap.get("orig_fv"):
        try:
            rebuild_finished_view_after_refine(snap["obj"], snap["orig_fv"])
        except Exception as exc:
            errors.append(("finished view", exc))
    _raise_errors(errors)
