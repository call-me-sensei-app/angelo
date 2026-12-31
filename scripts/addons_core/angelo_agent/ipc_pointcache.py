# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact IPC generations and their per-slot history. All RNA writes run on Blender's main thread."""

from contextlib import nullcontext
from itertools import chain
import hashlib
import json
from pathlib import Path
import re
import tempfile
import time

from .ipc_physics_bridge import write_blender_bphys_cache
from .studios.sim_pipeline import ptcache_mem_backup as memory

_PREV_CACHE_PROP = "_angelo_ipc_prev_cache"


def _expand_blender_path(path_str):
    if not path_str:
        return ""
    s = str(path_str)
    if s.startswith("//"):
        try:
            import bpy
            if getattr(bpy.data, "filepath", ""):
                return bpy.path.abspath(s)
        except Exception:
            pass
    return s


def _safe_bphys_dir(cache_dir, obj_name, *, mod_name="", gen_id=None):
    """Resolve an immutable, cross-platform ``.bphys`` output directory that respects Angelo's write guards.

    - Saved ``.blend`` (default): ``<blend_dir>/blendcache_<blend_stem>_ipc/<safe_stem>_<gen>``
      (stored with portable Blender-relative ``//...`` path).
    - Unsaved ``.blend`` (default): ``<tempdir>/angelo-ipc-cache/blendcache_<safe_stem>_<gen>``
      (inside ``Convention.exempt`` temp root so ``require_write_path`` succeeds on macOS/Windows/Linux).
    - Explicit ``cache_dir``: ``<cache_dir>/blendcache_<safe_stem>_<gen>`` (or ``blendcache_<safe_stem>``
      when ``gen_id == ""``).
    """
    import bpy

    safe_stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(obj_name or "")).strip("._")[:24] or "ipc"
    if gen_id is None:
        import uuid as _uuid
        raw_sig = f"{getattr(bpy.data, 'filepath', '')}|{obj_name}|{mod_name}|{time.time_ns()}|{_uuid.uuid4().hex}"
        gen_tag = "g" + hashlib.blake2b(raw_sig.encode("utf-8", "replace"), digest_size=4).hexdigest()
    else:
        gen_tag = str(gen_id)

    blend_fp = str(getattr(bpy.data, "filepath", "") or "")
    rel_display = None
    is_temporary = False

    if cache_dir:
        base = Path(_expand_blender_path(cache_dir))
        leaf = f"blendcache_{safe_stem}_{gen_tag}" if gen_tag else f"blendcache_{safe_stem}"
        out_dir = (base / leaf).resolve()
    elif blend_fp:
        blend_path = Path(blend_fp).resolve()
        blend_stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", blend_path.stem).strip("._")[:24] or "blend"
        parent_folder = f"blendcache_{blend_stem}_ipc"
        leaf = f"{safe_stem}_{gen_tag}" if gen_tag else safe_stem
        out_dir = (blend_path.parent / parent_folder / leaf).resolve()
        rel_display = f"//{parent_folder}/{leaf}"
    else:
        base = Path(tempfile.gettempdir()) / "angelo-ipc-cache"
        leaf = f"blendcache_{safe_stem}_{gen_tag}" if gen_tag else f"blendcache_{safe_stem}"
        out_dir = (base / leaf).resolve()
        is_temporary = True

    return out_dir, safe_stem, rel_display, is_temporary


def _preflight_bphys_dir(cache_dir, obj_name, *, mod_name=""):
    """Validate and resolve the `.bphys` destination BEFORE running expensive simulation."""
    from .v300_path_guard import current_server_scope, require_write_path

    eff_cache_dir = cache_dir
    if current_server_scope() is not None:
        eff_cache_dir = require_write_path(eff_cache_dir, default_name="angelo-ipc-cache")
    out_dir, stem, rel_display, is_temp = _safe_bphys_dir(eff_cache_dir, obj_name, mod_name=mod_name)
    out_dir = require_write_path(out_dir)
    return out_dir, stem, rel_display, is_temp


def _prev_role_to_mod_type(role):
    r = str(role or "").upper()
    return "SOFT_BODY" if r == "SOFT_BODY" else ("CLOTH" if r else "")


def _prev_mod_key(mod):
    return f"{mod.type}:{mod.name}"


def _prev_matches_mod(pp, mod, obj):
    """Match a saved _PREV_CACHE_PROP entry to ``mod`` by name+type or rename fallback (even if old name reused)."""
    if not isinstance(pp, dict) or mod is None:
        return False
    want_t = _prev_role_to_mod_type(pp.get("role"))
    if want_t and mod.type != want_t:
        return False
    if pp.get("modifier_uid"):
        return pp["modifier_uid"] == getattr(mod, "persistent_uid", None)
    pm = pp.get("modifier")
    if not pm or pm == mod.name:
        return True
    old_m = obj.modifiers.get(pm)
    if old_m is None or old_m.type != mod.type:
        same_t = [m for m in obj.modifiers if m.type == mod.type]
        att_nm = pp.get("attached_name")
        if len(same_t) == 1 or (att_nm is not None and getattr(getattr(mod, "point_cache", None), "name", None) == att_nm):
            return True
    return False


def _slot_matches_attached(pc, entry):
    """Slot position is only a hint. Deleting an earlier slot changes every following index."""
    return bool(
        pc is not None and pc.use_external and entry.get("attached_name") and entry.get("attached_filepath")
        and entry.get("modifier") and entry.get("role") and type(entry.get("cache_slot_index")) is int
        and entry["cache_slot_index"] >= 0
        and pc.name == entry["attached_name"] and pc.filepath == entry["attached_filepath"]
        and pc.index == entry.get("attached_index", 0)
    )


def _slot_record_key(key, path, name):
    return f"{key}|{path}|{name}"


def _load_prev_entries(obj):
    raw = obj.get(_PREV_CACHE_PROP) if hasattr(obj, "get") else None
    if not raw:
        return {}, {}, {}
    top = json.loads(str(raw))
    if not isinstance(top, dict):
        raise ValueError("Malformed IPC cache history")
    by_mod = top.pop("by_modifier", {})
    by_slot = top.pop("by_slot", {})
    for entries in (by_mod, by_slot):
        if not isinstance(entries, dict) or not all(isinstance(v, dict) for v in entries.values()):
            raise ValueError("Malformed IPC cache history")
    # Old builds only stored the prior settings. A generated-looking name is no proof of ownership.
    for entry in [top, *by_mod.values()]:
        if not entry.get("attached_name") or not entry.get("attached_filepath") or not entry.get("modifier"):
            continue
        key = _slot_record_key(f"{_prev_role_to_mod_type(entry.get('role'))}:{entry['modifier']}",
                               entry["attached_filepath"], entry["attached_name"])
        if by_slot.setdefault(key, entry) != entry:
            raise RuntimeError("Conflicting IPC cache history for the same attachment")
    return top, by_mod, by_slot


def _slots(mod):
    return getattr(mod.point_cache, "point_caches", (mod.point_cache,))


def _find_prev_for_slot(obj, mod, pc, entries=None):
    if entries is None:
        entries = _load_prev_entries(obj)[2]
    matches = [(key, rec) for key, rec in entries.items()
               if _prev_matches_mod(rec, mod, obj) and _slot_matches_attached(pc, rec)]
    if not matches:
        return None, None
    key, entry = matches[0]
    if len(matches) != 1 or sum(_slot_matches_attached(slot, entry) for slot in _slots(mod)) != 1:
        raise ValueError("Ambiguous Exact IPC cache attachment")
    return key, entry


def _select(obj, kind, *, active_only=False):
    if obj is None or obj.type != "MESH":
        raise ValueError("Exact IPC cache requires a mesh")
    top, by_mod, entries = _load_prev_entries(obj)
    kind = str(kind or "AUTO").upper()
    candidates = [m for m in obj.modifiers if m.type in ("CLOTH", "SOFT_BODY") and kind in ("AUTO", m.type)]
    candidates.sort(key=lambda mod: not _prev_matches_mod(top, mod, obj))
    for mod in candidates:
        slots = _slots(mod)
        active = int(getattr(slots, "active_index", 0))
        _, rec = _find_prev_for_slot(obj, mod, mod.point_cache, entries)
        if rec:
            return mod, active, rec
        if active_only:
            continue
        # Restore can target an inactive slot. Resolve the last entry for this modifier only.
        for rec in [top, *by_mod.values()]:
            if not _prev_matches_mod(rec, mod, obj):
                continue
            matches = [i for i, slot in enumerate(slots) if _slot_matches_attached(slot, rec)]
            if len(matches) != 1:
                raise ValueError("Missing, ambiguous or unverified Exact IPC PointCache slot")
            return mod, matches[0], rec
    raise ValueError("No verified Exact IPC cache attachment for this modifier")


def _previous_state(rec):
    required = ("name", "index", "filepath", "frame_start", "frame_end", "use_disk_cache", "use_external", "is_baked")
    if any(k not in rec for k in required):
        raise ValueError("Incomplete previous PointCache settings")
    state = {k: rec[k] for k in required}
    if "use_library_path" in rec:
        state["use_library_path"] = rec["use_library_path"]
    if (any(type(state[k]) is not bool for k in ("use_disk_cache", "use_external", "is_baked"))
            or not isinstance(state["name"], str) or not isinstance(state["filepath"], str)
            or any(type(state[k]) is not int for k in ("index", "frame_start", "frame_end"))
            or type(state.get("use_library_path", True)) is not bool
            or not -1 <= state["index"] <= 100 or not -1048574 <= state["frame_start"] <= 1048574
            or not max(1, state["frame_start"]) <= state["frame_end"] <= 1048574
            or any(c in state["name"] for c in "/\\:\0") or "\0" in state["filepath"]
            or len(state["name"].encode()) >= 64 or len(state["filepath"].encode()) >= 1024):
        raise ValueError("Invalid previous PointCache settings")
    return state


def _preflight_previous(rec, state):
    if state["use_external"]:
        if state["is_baked"]:
            directory = Path(_expand_blender_path(state["filepath"]))
            if not directory.is_dir():
                raise FileNotFoundError("Previous external PointCache directory is missing")
            for name in rec.get("previous_files", ()):
                if Path(name).name != name or not (directory / name).stat().st_size:
                    raise FileNotFoundError("Previous external PointCache is incomplete")
    elif not state["use_disk_cache"] and (
        state["is_baked"] or rec.get("had_mem_frames") or rec.get("mem_backup_dir") or rec.get("mem_expected_frames")
    ):
        if not rec.get("mem_backup_dir"):
            if memory._saved():
                raise RuntimeError("No pre-save memory backup exists for this document")
        else:
            if not memory._saved() or not rec.get("mem_manifest") or not rec.get("mem_expected_frames"):
                raise RuntimeError("Cannot verify previous PointCache frames in this document")
            if (not isinstance(rec.get("mem_name"), str) or type(rec.get("mem_index")) is not int
                    or not -1 <= rec["mem_index"] <= 100 or type(rec["mem_expected_frames"]) is not int
                    or not isinstance(rec["mem_manifest"], list)):
                raise ValueError("Invalid memory cache identity")
            if rec["mem_name"] != state["name"]:
                raise ValueError("Invalid memory cache identity")
            return memory.stage_memory(rec["mem_backup_dir"], expected_files=rec["mem_manifest"],
                                       expected_frames=rec["mem_expected_frames"],
                                       identity=(rec["mem_name"], rec["mem_index"]))
    return nullcontext()


def _apply_previous(mod, slot_index, state, rec, staged):
    slots = _slots(mod)
    active = int(getattr(slots, "active_index", 0))
    before = memory.cache_state(slots[slot_index])
    if (not _slot_matches_attached(slots[slot_index], rec) or getattr(slots[slot_index], "is_baking", False)
            or getattr(mod.point_cache, "is_baking", False)):
        raise ValueError("PointCache attachment changed or is busy")
    try:
        if active != slot_index:
            slots.active_index = slot_index
        pc = mod.point_cache
        if not _slot_matches_attached(pc, rec):
            raise RuntimeError("Blender refused the target PointCache slot")
        if staged:
            memory.import_staged_memory(pc, staged, rec["mem_name"], rec["mem_index"], state)
        else:
            memory.restore_settings(pc, state)
    except Exception as exc:
        errors = []
        try:
            if getattr(_slots(mod), "active_index", 0) == slot_index:
                memory.restore_settings(mod.point_cache, before, reload=True)
        except Exception as err:
            errors.append(str(err))
        try:
            # RNA collections are bound to their original PointCache. Reacquire after switching.
            if active != slot_index:
                _slots(mod).active_index = active
                if _slots(mod).active_index != active:
                    raise RuntimeError("Could not restore original PointCache slot")
        except Exception as err:
            errors.append(str(err))
        if errors:
            raise RuntimeError(f"{exc} (attachment rollback errors: {', '.join(errors)})") from exc
        raise


def restore_previous_ipc_cache(obj, modifier_kind="AUTO"):
    mod, index, rec = _select(obj, modifier_kind)
    state = _previous_state(rec)
    with _preflight_previous(rec, state) as staged:
        _apply_previous(mod, index, state, rec, staged)
    return {"object": obj.name, "modifier": mod.name, "restored_filepath": mod.point_cache.filepath}


def free_ipc_modifier_cache(obj, modifier_kind="AUTO"):
    mod, index, rec = _select(obj, modifier_kind, active_only=True)
    state = _previous_state(rec)
    old = mod.point_cache.filepath
    # Follow verified links back to the original slot. A second bake must not lose the
    # first bake's memory backup, or synthesize a baked flag on an empty memory cache.
    entries = _load_prev_entries(obj)[2]
    visited = set()
    while state["use_external"]:
        path = state["filepath"]
        if path in visited:
            raise ValueError("Cyclic IPC cache history")
        visited.add(path)
        prior = [r for r in entries.values() if _prev_matches_mod(r, mod, obj)
                 and r.get("attached_filepath") == path and r.get("attached_name") == state["name"]
                 and r.get("attached_index", 0) == state["index"]]
        if len(prior) > 1:
            raise ValueError("Ambiguous IPC cache history")
        if not prior:
            state.update(name=rec.get("internal_name", ""), index=rec.get("internal_index", -1),
                         use_disk_cache=rec.get("internal_use_disk_cache", False),
                         is_baked=False, use_external=False)
            break
        state = _previous_state(prior[0])
        if not state["use_external"]:
            rec = dict(rec, **{k: v for k, v in prior[0].items() if k.startswith(("mem_", "had_mem_"))})
    state["filepath"] = ""
    state = _previous_state(state)
    with _preflight_previous(rec, state) as staged:
        _apply_previous(mod, index, state, rec, staged)
    return {"object": obj.name, "modifier": mod.name, "freed_filepath": old}


def _attachment_record(obj, mod, stem, path, start, end, *, identity=None, created=False):
    pc = mod.point_cache
    if getattr(pc, "is_baking", False):
        raise ValueError("PointCache is currently baking")
    top, by_mod, by_slot = _load_prev_entries(obj)
    slot = int(getattr(_slots(mod), "active_index", 0))
    _, prior = _find_prev_for_slot(obj, mod, pc, by_slot)
    if pc.use_external and not prior and any(
        _prev_matches_mod(r, mod, obj) and (r.get("cache_slot_index") in (None, slot)
                                          or r.get("attached_filepath") == pc.filepath)
        for r in (top, *by_slot.values()) if r
    ):
        raise ValueError("External PointCache does not match this slot's IPC history")
    state = _previous_state(memory.cache_state(pc))
    key = _prev_mod_key(mod)
    entry = dict(state, modifier=mod.name, role=mod.type, cache_slot_index=slot,
                 attached_name=stem, attached_filepath=path, attached_index=0,
                 attached_start=start, attached_end=end, directory_identity=identity, created_modifier=created)
    if getattr(mod, "persistent_uid", 0):
        entry["modifier_uid"] = mod.persistent_uid
    for field in ("name", "index", "use_disk_cache", "is_baked"):
        internal = f"internal_{field}"
        if not pc.use_external:
            entry[internal] = state[field]
        elif prior and internal in prior:
            entry[internal] = prior[internal]
    if prior and "attached_start" in prior:
        first, last = prior["attached_start"], prior.get("attached_end")
        if type(first) is not int or type(last) is not int or not 1 <= first <= last <= 1048574:
            raise ValueError("Invalid IPC generation frame range")
        entry["previous_files"] = [f"{pc.name}_000000_00.bphys"]
        entry["previous_files"].extend(f"{pc.name}_{i:06d}_00.bphys" for i in range(first, last + 1))
    if not pc.use_external and not pc.use_disk_cache and memory.has_mem_cache_frames(pc):
        entry["had_mem_frames"] = True
        backup = memory.snapshot_mem_cache(pc)
        if backup is not None:
            files, name, index = backup
            entry.update(mem_name=name, mem_index=index, mem_manifest=sorted(files),
                         mem_expected_frames=memory.count_frame_bphys(files),
                         mem_backup_dir=memory.save_mem_backup_dir(files, generation=[path, identity]))
    by_mod[key] = entry
    by_slot[_slot_record_key(key, path, stem)] = entry
    return state, entry, json.dumps(dict(entry, by_modifier=by_mod, by_slot=by_slot))


def _attach_blender_modifier_cache(obj, scene, frames_pos_world, frames_vel_world, *,
                                   frames_pos_local=None, frames_vel_local=None, role="CLOTH",
                                   cache_dir=None, start_frame=None, dt_seconds=None,
                                   preflight_target=None, mod=None):
    """Publish an exclusive generation. Do not leave a new modifier or overwrite history on refusal."""
    start = int(start_frame if start_frame is not None else getattr(scene, "frame_start", 1))
    end = start + len(frames_pos_world) - 1
    if start < 1 or end < start or end > 1048574:
        raise ValueError("IPC PointCache frames must start after the frame-zero header")
    kind = _prev_role_to_mod_type(role)
    if mod is None:
        mod = next((m for m in obj.modifiers if m.type == kind), None)
    if mod is not None and (mod.type != kind or obj.modifiers.get(mod.name) != mod):
        raise ValueError("IPC modifier does not belong to the requested object and role")
    out, stem, relative, temp = preflight_target or _preflight_bphys_dir(
        cache_dir, obj.name, mod_name=getattr(mod, "name", ""))
    path = relative or str(out)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,24}", stem):
        raise ValueError("Invalid IPC PointCache file prefix")
    if max(len(path.encode()), len(str(Path(out) / f"{stem}_{end:06d}_00.bphys").encode())) >= 1024:
        raise ValueError("IPC PointCache path exceeds Blender's path limit")
    created = mod is None
    entry = None
    attached = False
    out = Path(out)
    info = None
    out.mkdir(parents=True, exist_ok=False)
    try:
        if created:
            mod = obj.modifiers.new("Angelo_IPC_" + ("SoftBody" if kind == "SOFT_BODY" else "Cloth"), kind)
        pc = mod.point_cache
        info = out.stat()
        state, entry, history = _attachment_record(
            obj, mod, stem, path, start, end, identity=[info.st_dev, info.st_ino], created=created)
        local = kind == "SOFT_BODY" and getattr(getattr(obj, "soft_body", None) or mod.settings, "local", False)
        directory, count = write_blender_bphys_cache(
            out, stem, frames_pos_local if local and frames_pos_local is not None else frames_pos_world,
            frames_vel_local if local and frames_vel_local is not None else frames_vel_world,
            kind=role, start_frame=start, index=0, dt_seconds=dt_seconds, write_info_frame=True,
        )
        if count != end - start + 1 or any(
            not (out / f"{stem}_{frame:06d}_00.bphys").stat().st_size for frame in chain((0,), range(start, end + 1))
        ):
            raise RuntimeError("Incomplete Exact IPC generation")
        attached = True
        memory._external(pc, path, stem, 0)
        if not (_slot_matches_attached(pc, entry) and pc.is_baked and pc.use_disk_cache
                and (pc.frame_start, pc.frame_end) == (start, end)):
            raise RuntimeError("Blender did not load the complete IPC generation")
        obj[_PREV_CACHE_PROP] = history
        return "MODIFIER_CACHE", directory, count, temp
    except Exception as exc:
        try:
            if created and mod is not None:
                obj.modifiers.remove(mod)
            elif attached:
                memory.restore_settings(pc, state, reload=True)
                if entry.get("mem_backup_dir"):
                    with _preflight_previous(entry, state) as staged:
                        memory.import_staged_memory(pc, staged, entry["mem_name"], entry["mem_index"], state)
        except Exception as err:
            raise RuntimeError(f"{exc} (attachment rollback failed: {err}, recovery at {out})") from exc
        if entry and entry.get("mem_backup_dir"):
            memory._discard(Path(entry["mem_backup_dir"]))
        try:
            # A generation starts empty. Avoid recursive removal if the directory changed
            # or another writer added unrelated data while the bake was in progress.
            current = out.lstat()
            if info and (current.st_dev, current.st_ino) == (info.st_dev, info.st_ino):
                for frame in chain((0,), range(start, end + 1)):
                    (out / f"{stem}_{frame:06d}_00.bphys").unlink(missing_ok=True)
                out.rmdir()
            elif info is None:
                out.rmdir()
            else:
                raise OSError("IPC generation directory was replaced")
        except OSError as err:
            raise RuntimeError(f"{exc} (failed to clean IPC generation {out}: {err})") from exc
        raise
