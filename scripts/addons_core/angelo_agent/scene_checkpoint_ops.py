# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Named Scene Checkpoints & Branching for Coding Agents (SAVE, RESTORE, DIFF, LIST, DELETE)."""

import hashlib
import re
import time
import weakref

import bpy
from mathutils import Vector
import numpy as np

from .action_budget import _update_stage
from .refusal_codes import RefusalError
from . import mesh_buffers

_CHECKPOINTS = {}  # {(blend_session_id, scene_uid): {cp_name: snapshot_dict}}
_MESH_CO_POOL = {}  # {blake2b_16_hex: read-only float32 ndarray} COW dedup across checkpoints
_BLEND_SESSION_ID = 0
_MAX_CHECKPOINTS_PER_SCENE = 24
_MAX_CO_POOL_BYTES = 256 * 1024 * 1024
_MAX_TOTAL_CHECKPOINT_BYTES = 256 * 1024 * 1024
_MAX_SINGLE_MESH_CP_BYTES = 64 * 1024 * 1024
_STAGED_PREFIX_RE = re.compile(r"^__angelo_copy_[0-9a-f]+_")


def _checkpoint_store_bytes(store):
    """Count unique ndarray bytes currently retained by checkpoints in ``store``."""
    seen = set()
    total = 0
    for snap in store.values():
        for rec in (snap.get("objects") or {}).values():
            arr = rec.get("verts_co")
            if arr is not None and id(arr) not in seen:
                seen.add(id(arr))
                total += int(getattr(arr, "nbytes", 0))
    return total


def _evict_checkpoints_for_budget(store, incoming_snap, keep_name=None):
    """Evict oldest checkpoints so retained vertex buffers stay strictly within ``_MAX_TOTAL_CHECKPOINT_BYTES``."""
    evicted = []
    inc_bytes = _checkpoint_store_bytes({"__in__": incoming_snap})
    while len(store) > 0 and (_checkpoint_store_bytes(store) + inc_bytes) > _MAX_TOTAL_CHECKPOINT_BYTES:
        cand = next((k for k in store if k != keep_name), None)
        if cand is None:
            break
        evicted.append((cand, store.pop(cand)))
    return evicted


def _fast_tri_count(mesh):
    """Count mesh triangles in C++/NumPy without per-polygon Python iteration."""
    polys = getattr(mesh, "polygons", None)
    n_polys = len(polys) if polys is not None else 0
    if n_polys == 0:
        return 0
    if hasattr(polys, "foreach_get"):
        try:
            lt = np.empty(n_polys, dtype=np.int32)
            polys.foreach_get("loop_total", lt)
            return int(np.maximum(1, lt - 2).sum())
        except Exception:
            pass
    return sum(max(1, len(p.vertices) - 2) for p in polys)


def _intern_verts_co(co):
    """Content-addressable Copy-On-Write dedup for mesh vertex arrays across scene checkpoints."""
    co.setflags(write=False)
    if int(co.nbytes) > _MAX_CO_POOL_BYTES:
        return co
    digest = hashlib.blake2b(memoryview(co), digest_size=16).hexdigest()
    existing = _MESH_CO_POOL.get(digest)
    if existing is not None and existing.shape == co.shape:
        return existing
    total = sum(a.nbytes for a in _MESH_CO_POOL.values())
    while _MESH_CO_POOL and total + co.nbytes > _MAX_CO_POOL_BYTES:
        old_k = next(iter(_MESH_CO_POOL))
        old_a = _MESH_CO_POOL.pop(old_k)
        total -= old_a.nbytes
    _MESH_CO_POOL[digest] = co
    return co


def clear_all_checkpoints():
    _CHECKPOINTS.clear()
    _MESH_CO_POOL.clear()


def _on_blend_load_post(_dummy=None):
    """Advance blend session counter and drop stale in-memory checkpoints on .blend load."""
    global _BLEND_SESSION_ID
    _BLEND_SESSION_ID += 1
    clear_all_checkpoints()


_persistent = getattr(getattr(getattr(bpy, "app", None), "handlers", None), "persistent", None)
if callable(_persistent):
    _on_blend_load_post = _persistent(_on_blend_load_post)


def ensure_checkpoint_handlers():
    """Idempotently register the load_post handler (safe under mock bpy)."""
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    load_post = getattr(handlers, "load_post", None)
    if load_post is not None and hasattr(load_post, "append"):
        try:
            if _on_blend_load_post not in load_post:
                load_post.append(_on_blend_load_post)
        except Exception:
            pass


ensure_checkpoint_handlers()


def _canonical_obj_name(name):
    return _STAGED_PREFIX_RE.sub("", str(name))


def _scene_uid(scene):
    """Return a stable hashable identifier for ``scene`` (prefers integer ``session_uid``)."""
    uid = getattr(scene, "session_uid", None)
    if isinstance(uid, int) and not isinstance(uid, bool):
        return uid
    name = getattr(scene, "name", None)
    if isinstance(name, str) and name:
        return f"name:{name}"
    return f"id:{id(scene)}"


def _resolve_live_scene(scene, context=None):
    """Map a staged ``__angelo_*`` temp scene strictly to its own live scene; never guess unrelated scenes."""
    sname = str(getattr(scene, "name", "") or "")
    if not sname.startswith("__angelo_"):
        return scene

    # 1. Explicit owner reference on context or staged scene
    for attr in ("live_scene", "owner_scene"):
        cand = getattr(context, attr, None) if context is not None else None
        if cand is not None and not str(getattr(cand, "name", "")).startswith("__angelo_"):
            return cand
    owner_uid = scene.get("angelo_live_scene_uid") if hasattr(scene, "get") else None
    owner_name = scene.get("angelo_live_scene") if hasattr(scene, "get") else None
    all_scenes = list(getattr(getattr(bpy, "data", None), "scenes", ()) or ())
    live_scenes = [sc for sc in all_scenes if not str(getattr(sc, "name", "")).startswith("__angelo_")]
    if owner_uid is not None:
        for sc in live_scenes:
            if _scene_uid(sc) == owner_uid:
                return sc
    if owner_name:
        for sc in live_scenes:
            if getattr(sc, "name", None) == owner_name:
                return sc

    # 2. Match via staged originals belonging to a specific live scene
    originals = getattr(context, "originals", None) if context is not None else None
    if isinstance(originals, dict) and originals:
        orig_objs = set(originals.values())
        matched = [sc for sc in live_scenes if any(o in orig_objs for o in getattr(sc, "objects", ()))]
        if len(matched) == 1:
            return matched[0]

    # 3. Active window/context live scene (if distinct from staged scene)
    ctx_win = getattr(getattr(bpy, "context", None), "window", None)
    win_sc = getattr(ctx_win, "scene", None) if ctx_win is not None else None
    if win_sc is not None and win_sc is not scene and not str(getattr(win_sc, "name", "")).startswith("__angelo_"):
        return win_sc
    ctx_sc = getattr(getattr(bpy, "context", None), "scene", None)
    if ctx_sc is not None and ctx_sc is not scene and not str(getattr(ctx_sc, "name", "")).startswith("__angelo_"):
        return ctx_sc

    # 4. Only bridge automatically when there is unambiguously one live scene
    if len(live_scenes) == 1:
        return live_scenes[0]
    return scene


def _store_key(scene, context=None):
    owner = _resolve_live_scene(scene, context=context)
    return (_BLEND_SESSION_ID, _scene_uid(owner))


def _resolve_store(scene, name=None, create=False, context=None):
    ensure_checkpoint_handlers()
    key = _store_key(scene, context=context)
    if create:
        return _CHECKPOINTS.setdefault(key, {})
    return _CHECKPOINTS.get(key, {})


def _merged_scene_objects(scene, context=None):
    """Return {canonical_name: bpy_obj} merging live scene objects with staged overrides."""
    live = _resolve_live_scene(scene, context=context)
    merged = {}
    if live is not scene:
        for o in live.objects:
            if not o.name.startswith("__Angelo_"):
                merged[_canonical_obj_name(o.name)] = o
    for o in scene.objects:
        if not o.name.startswith("__Angelo_"):
            merged[_canonical_obj_name(o.name)] = o
    return merged


def _obj_session_uid(obj):
    uid = getattr(obj, "session_uid", None)
    return uid if isinstance(uid, int) and not isinstance(uid, bool) and uid != 0 else None


def capture_scene_snapshot(scene, context=None):
    """Capture a lightweight in-memory snapshot of transforms, rotation modes, mesh coords, modifiers, materials & AABBs."""
    objs = {}
    for cname, o in _merged_scene_objects(scene, context=context).items():
        mods = list(getattr(o, "modifiers", ()) or ())
        mats_raw = list(getattr(o.data, "materials", ()) or ()) if o.data is not None else []
        rot_mode = str(getattr(o, "rotation_mode", "XYZ") or "XYZ")
        rot_quat = getattr(o, "rotation_quaternion", None)
        rot_aa = getattr(o, "rotation_axis_angle", None)
        entry = {
            "name": cname,
            "session_uid": _obj_session_uid(o),
            "type": o.type,
            "location": tuple(float(x) for x in o.location),
            "rotation_mode": rot_mode,
            "rotation_euler": tuple(float(x) for x in o.rotation_euler),
            "rotation_quaternion": tuple(float(x) for x in rot_quat) if rot_quat is not None else None,
            "rotation_axis_angle": tuple(float(x) for x in rot_aa) if rot_aa is not None else None,
            "scale": tuple(float(x) for x in o.scale),
            "hide_viewport": bool(o.hide_viewport),
            "modifiers": [m.name for m in mods],
            "modifier_states": {m.name: bool(getattr(m, "show_viewport", True)) for m in mods},
            "materials": [m.name for m in mats_raw if m is not None],
            "material_slots": [m.name if m is not None else None for m in mats_raw],
        }
        if o.bound_box:
            corners = [o.matrix_world @ Vector(c) for c in o.bound_box]
            entry["aabb_min"] = [round(min(v[i] for v in corners), 4) for i in range(3)]
            entry["aabb_max"] = [round(max(v[i] for v in corners), 4) for i in range(3)]
        if o.type == "MESH" and o.data is not None:
            nv = len(o.data.vertices)
            n_polys = len(getattr(o.data, "polygons", ()))
            co_bytes = nv * 3 * 4
            if co_bytes <= _MAX_SINGLE_MESH_CP_BYTES:
                co = np.empty(nv * 3, dtype=np.float32)
                mesh_buffers.read_positions(o.data, co)
                entry["verts_co"] = _intern_verts_co(co)
            else:
                entry["verts_omitted"] = True
            entry["vert_count"] = nv
            entry["poly_count"] = n_polys
            entry["topology"] = (nv, n_polys)
            entry["tri_count"] = _fast_tri_count(o.data)
        objs[cname] = entry
    return {"ts": time.time(), "frame": int(scene.frame_current), "objects": objs}


def diff_scene_snapshots(snap_a, snap_b):
    """Compute a crisp, structured diff between two scene snapshots."""
    oa, ob = snap_a["objects"], snap_b["objects"]
    ka, kb = set(oa.keys()), set(ob.keys())
    added = sorted(kb - ka)
    removed = sorted(ka - kb)
    modified = []
    for nm in sorted(ka & kb):
        a, b = oa[nm], ob[nm]
        changes = {}
        for f in ("location", "rotation_euler", "scale"):
            if any(abs(a[f][i] - b[f][i]) > 1e-5 for i in range(3)):
                changes[f] = {"before": [round(x, 4) for x in a[f]], "after": [round(x, 4) for x in b[f]]}
        if a.get("rotation_mode", "XYZ") != b.get("rotation_mode", "XYZ"):
            changes["rotation_mode"] = {"before": a.get("rotation_mode", "XYZ"), "after": b.get("rotation_mode", "XYZ")}
        for rf in ("rotation_quaternion", "rotation_axis_angle"):
            va, vb = a.get(rf), b.get(rf)
            if va is not None and vb is not None and len(va) == len(vb):
                if any(abs(va[i] - vb[i]) > 1e-5 for i in range(len(va))):
                    changes[rf] = {"before": [round(x, 4) for x in va], "after": [round(x, 4) for x in vb]}
        if a["modifiers"] != b["modifiers"]:
            changes["modifiers"] = {"before": a["modifiers"], "after": b["modifiers"]}
        if a["materials"] != b["materials"]:
            changes["materials"] = {"before": a["materials"], "after": b["materials"]}
        if "verts_co" in a and "verts_co" in b:
            if len(a["verts_co"]) != len(b["verts_co"]) or a.get("poly_count") != b.get("poly_count"):
                changes["topology"] = {
                    "verts_before": a["vert_count"], "verts_after": b["vert_count"],
                    "polys_before": a.get("poly_count"), "polys_after": b.get("poly_count"),
                    "tris_before": a["tri_count"], "tris_after": b["tri_count"],
                }
            elif len(a["verts_co"]) > 0:
                d = np.linalg.norm(b["verts_co"].reshape((-1, 3)) - a["verts_co"].reshape((-1, 3)), axis=1)
                max_d = float(d.max())
                if max_d > 1e-5:
                    changes["max_vertex_disp_m"] = round(max_d, 5)
                    changes["moved_vertices"] = int((d > 1e-5).sum())
        if changes:
            modified.append({"name": nm, "type": b["type"], "changes": changes})
    return {
        "added": added,
        "removed": removed,
        "modified_count": len(modified),
        "modified": modified[:64],
    }


def get_named_checkpoint(scene, name, context=None):
    return _resolve_store(scene, name=name, context=context).get(name)


def _build_uid_map(scene):
    uid_map = {}
    for cand in scene.objects:
        uid = _obj_session_uid(cand)
        if uid is not None:
            uid_map[uid] = cand
    return uid_map


def _resolve_checkpoint_object(scene, oname, rec, uid_map=None):
    """Resolve checkpointed object by exact ``session_uid`` in O(1); never clobber a renamed replacement."""
    saved_uid = rec.get("session_uid")
    if isinstance(saved_uid, int) and not isinstance(saved_uid, bool) and saved_uid != 0:
        if uid_map is not None:
            found = uid_map.get(saved_uid)
            if found is not None:
                return found
        else:
            for cand in scene.objects:
                if _obj_session_uid(cand) == saved_uid:
                    return cand
        by_name = scene.objects.get(oname)
        if by_name is not None:
            cur_uid = _obj_session_uid(by_name)
            if cur_uid is not None and cur_uid != saved_uid:
                return None
        return by_name
    return scene.objects.get(oname)


def _restore_object_record(o, rec):
    """Restore transforms, exact rotation mode/values, visibility, modifiers, materials & matching-topology verts."""
    o.location = rec["location"]
    rot_mode = rec.get("rotation_mode")
    if rot_mode and hasattr(o, "rotation_mode"):
        o.rotation_mode = rot_mode
    if rec.get("rotation_euler") is not None and hasattr(o, "rotation_euler"):
        o.rotation_euler = rec["rotation_euler"]
    if rec.get("rotation_quaternion") is not None and hasattr(o, "rotation_quaternion"):
        o.rotation_quaternion = rec["rotation_quaternion"]
    if rec.get("rotation_axis_angle") is not None and hasattr(o, "rotation_axis_angle"):
        o.rotation_axis_angle = rec["rotation_axis_angle"]
    o.scale = rec["scale"]
    o.hide_viewport = rec["hide_viewport"]
    for mname, sv in (rec.get("modifier_states") or {}).items():
        m = o.modifiers.get(mname) if hasattr(o, "modifiers") else None
        if m is not None:
            m.show_viewport = bool(sv)
    slots = rec.get("material_slots")
    if slots is None and "materials" in rec:
        slots = list(rec["materials"])
    if slots is not None and getattr(o, "data", None) is not None and hasattr(o.data, "materials"):
        cur_slots = [m.name if m is not None else None for m in o.data.materials]
        if cur_slots != list(slots):
            all_mats = getattr(getattr(bpy, "data", None), "materials", None)
            if all_mats is not None:
                o.data.materials.clear()
                for mn in slots:
                    o.data.materials.append(all_mats.get(mn) if mn else None)
    topo_mismatch = False
    if o.type == "MESH" and "verts_co" in rec and getattr(o, "data", None) is not None:
        cur_nv = len(o.data.vertices)
        cur_np = len(getattr(o.data, "polygons", ()))
        exp_np = rec.get("poly_count")
        if cur_nv * 3 == len(rec["verts_co"]) and (exp_np is None or cur_np == exp_np):
            mesh_buffers.write_positions(o.data, rec["verts_co"])
            o.data.update()
        else:
            topo_mismatch = True
    return topo_mismatch


def execute_scene_checkpoint(scene, p, undo_journal=None, context=None):
    op = p["operation"]
    cname = p.get("checkpoint_name")
    store = _resolve_store(scene, name=cname if op in {"DIFF", "RESTORE", "DELETE"} else None, create=(op == "SAVE"), context=context)

    if op == "LIST":
        items = [
            {"name": k, "object_count": len(v["objects"]), "frame": v["frame"], "ts": round(v["ts"], 2)}
            for k, v in store.items()
        ]
        return {"operation": op, "count": len(items), "checkpoints": items}

    if op == "SAVE":
        had_cp, prev_cp = cname in store, store.get(cname)
        evicted = []
        while len(store) >= _MAX_CHECKPOINTS_PER_SCENE and cname not in store:
            ek = next(iter(store))
            evicted.append((ek, store.pop(ek)))
        snap = capture_scene_snapshot(scene, context=context)
        evicted.extend(_evict_checkpoints_for_budget(store, snap, keep_name=cname))
        store[cname] = snap
        verts_omitted = sorted(nm for nm, rec in snap["objects"].items() if rec.get("verts_omitted"))
        if undo_journal is not None:
            def _rb_save(st=store, nm=cname, had=had_cp, old=prev_cp, ev=evicted):
                if had:
                    st[nm] = old
                else:
                    st.pop(nm, None)
                for ek, ev_s in ev:
                    st[ek] = ev_s
            undo_journal.append(_rb_save)
        out = {"operation": op, "checkpoint_name": cname, "object_count": len(snap["objects"]), "frame": snap["frame"]}
        if verts_omitted:
            out["verts_omitted_objects"] = verts_omitted
            out["warnings"] = [f"Vertex positions omitted for {len(verts_omitted)} mesh(es) exceeding 64 MiB cap; RESTORE will restore transforms/modifiers/materials only for those meshes."]
        return out

    if op == "DELETE":
        existed = cname in store
        prev_cp = store.pop(cname, None)
        if undo_journal is not None and existed:
            undo_journal.append(lambda st=store, nm=cname, old=prev_cp: st.__setitem__(nm, old))
        return {"operation": op, "checkpoint_name": cname, "deleted": existed}

    if op == "DIFF":
        base_nm = cname
        cmp_nm = p.get("compare_to")
        if base_nm not in store:
            raise RefusalError(f"scene_checkpoint DIFF: checkpoint {base_nm!r} not found", code="VALIDATION")
        snap_a = store[base_nm]
        if cmp_nm:
            if cmp_nm not in store:
                raise RefusalError(f"scene_checkpoint DIFF: compare_to {cmp_nm!r} not found", code="VALIDATION")
            snap_b = store[cmp_nm]
        else:
            snap_b = capture_scene_snapshot(scene, context=context)
        return {"operation": op, "from": base_nm, "to": cmp_nm or "<current>", "diff": diff_scene_snapshots(snap_a, snap_b)}

    # RESTORE
    if cname not in store:
        raise RefusalError(f"scene_checkpoint RESTORE: checkpoint {cname!r} not found", code="VALIDATION")
    target_snap = store[cname]
    prev_snap = capture_scene_snapshot(scene, context=context)
    restored = 0
    skipped_missing = []
    topology_mismatches = []
    verts_omitted_restored = []
    target_objs = target_snap["objects"]
    added_since = sorted(nm for nm in prev_snap["objects"] if nm not in target_objs)
    uid_map = _build_uid_map(scene)
    for oname, rec in target_objs.items():
        o = _resolve_checkpoint_object(scene, oname, rec, uid_map=uid_map)
        if o is None:
            skipped_missing.append(oname)
            continue
        if rec.get("verts_omitted"):
            verts_omitted_restored.append(oname)
        if _restore_object_record(o, rec):
            topology_mismatches.append(oname)
        restored += 1
    if undo_journal is not None:
        sn = scene.name
        def _rb_cp(sc_n=sn, ps=prev_snap):
            sc = bpy.data.scenes.get(sc_n)
            if sc is None:
                return
            rb_uid_map = _build_uid_map(sc)
            for nm, r in ps["objects"].items():
                ob = _resolve_checkpoint_object(sc, nm, r, uid_map=rb_uid_map)
                if ob is None:
                    continue
                _restore_object_record(ob, r)
        undo_journal.append(_rb_cp)
    res = {
        "operation": op,
        "checkpoint_name": cname,
        "restored_objects": restored,
        "skipped_missing_objects": sorted(skipped_missing),
        "added_since_checkpoint": added_since,
        "topology_mismatch_objects": sorted(topology_mismatches),
        "verts_omitted_objects": sorted(verts_omitted_restored),
    }
    if verts_omitted_restored:
        res["warnings"] = [f"Vertex positions were omitted when checkpoint '{cname}' was saved for {len(verts_omitted_restored)} oversized mesh(es); only transforms/modifiers/materials were restored for them."]
    return res


def apply_scene_checkpoint(context, operation):
    """Manage named scene checkpoints (SAVE, RESTORE, DIFF, LIST, DELETE)."""
    p = operation["parameters"]
    if p["operation"] in {"LIST", "DIFF"}:
        res = execute_scene_checkpoint(context.scene, p, context=context)
        _update_stage(context)
        return res
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_checkpoints", []).append(dict(p))
        _update_stage(context)
        return {"planned": True, "operation": p["operation"], "checkpoint_name": p.get("checkpoint_name")}
    res = execute_scene_checkpoint(context.scene, p, context=context)
    _update_stage(context)
    return res
