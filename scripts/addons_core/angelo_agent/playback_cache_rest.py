# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rest-pose vertex and deforming-modifier viewport state restoration for Cached Playback."""

import bpy
import numpy as np

from . import mesh_buffers

_DEFORM_MODIFIER_TYPES = frozenset({
    "ARMATURE", "CLOTH", "SOFT_BODY", "MESH_DEFORM", "SURFACE_DEFORM",
    "CORRECTIVE_SMOOTH", "SIMPLE_DEFORM", "WAVE", "DISPLACE", "CAST",
    "LATTICE", "CURVE", "HOOK", "SHRINKWRAP",
})

# Identity-keyed rest state stores (never keyed blindly by mutable object names):
#   _MESH_REST_STATE: {(scene_uid, mesh_uid): {"co": np.ndarray, "topology": (nv, ne, np), ...}}
#   _OBJ_MOD_STATE:   {(scene_uid, obj_uid):  {"modifiers": {mod_name: bool}, "mesh_key": ..., ...}}
_MESH_REST_STATE = {}
_OBJ_MOD_STATE = {}
_LAST_RESTORE_FAILURES = []


def _stable_uid(block):
    """Return a stable hashable identity key for a Blender ID (prefers non-zero ``session_uid``)."""
    if block is None:
        return None
    uid = getattr(block, "session_uid", None)
    if isinstance(uid, int) and not isinstance(uid, bool) and uid != 0:
        return ("uid", uid)
    return ("id", id(block))


def _scene_uid(scene=None, scene_name=""):
    """Return a stable hashable identity key for a scene."""
    if scene is not None:
        return _stable_uid(scene)
    sname = str(scene_name or "")
    if sname:
        scenes = getattr(getattr(bpy, "data", None), "scenes", None)
        sc = scenes.get(sname) if scenes is not None and hasattr(scenes, "get") else None
        if sc is not None:
            return _stable_uid(sc)
        return ("name", sname)
    return ("name", "")


def _mesh_topology(mesh):
    return (
        len(getattr(mesh, "vertices", ())),
        len(getattr(mesh, "edges", ())),
        len(getattr(mesh, "polygons", ())),
    )


def _matches_uid(block, expected_uid, expected_ref):
    if block is None:
        return False
    try:
        if expected_uid[0] == "uid":
            return getattr(block, "session_uid", None) == expected_uid[1]
        return block is expected_ref
    except ReferenceError:
        return False


def _iter_collection(col):
    if col is None:
        return ()
    try:
        return tuple(col)
    except Exception:
        return ()


def _resolve_live_object(rec, scene=None):
    """Resolve the exact snapshotted object by ``session_uid`` or identity — never by name."""
    uid = rec["obj_uid"]
    ref = rec.get("obj_ref")
    pools = []
    if scene is not None:
        pools.append(_iter_collection(getattr(scene, "objects", None)))
    pools.append(_iter_collection(getattr(getattr(bpy, "data", None), "objects", None)))
    for pool in pools:
        for cand in pool:
            if _matches_uid(cand, uid, ref):
                return cand
    return None


def _resolve_live_mesh(rec, scene=None):
    """Resolve the exact snapshotted mesh datablock by ``session_uid`` or identity — never by name."""
    uid = rec["mesh_uid"]
    ref = rec.get("mesh_ref")
    for m in _iter_collection(getattr(getattr(bpy, "data", None), "meshes", None)):
        if _matches_uid(m, uid, ref):
            return m
    obj_pools = []
    if scene is not None:
        obj_pools.append(_iter_collection(getattr(scene, "objects", None)))
    obj_pools.append(_iter_collection(getattr(getattr(bpy, "data", None), "objects", None)))
    for pool in obj_pools:
        for obj in pool:
            try:
                data = getattr(obj, "data", None)
            except ReferenceError:
                continue
            if _matches_uid(data, uid, ref):
                return data
    return None


class _RestStateView:
    """Identity-backed compatibility view over ``_OBJ_MOD_STATE`` and ``_MESH_REST_STATE``."""

    def __len__(self):
        return len(_OBJ_MOD_STATE) if _OBJ_MOD_STATE else len(_MESH_REST_STATE)

    def __bool__(self):
        return bool(_OBJ_MOD_STATE or _MESH_REST_STATE)

    def _find_obj_key(self, key):
        if key in _OBJ_MOD_STATE:
            return key
        if isinstance(key, str):
            for k, rec in _OBJ_MOD_STATE.items():
                if rec.get("obj_name") == key:
                    return k
        return None

    def __contains__(self, key):
        return self._find_obj_key(key) is not None or key in _MESH_REST_STATE

    def __getitem__(self, key):
        ok = self._find_obj_key(key)
        if ok is not None:
            orec = _OBJ_MOD_STATE[ok]
            mrec = _MESH_REST_STATE.get(orec["mesh_key"])
            return {
                "co": mrec["co"] if mrec is not None else None,
                "topology": mrec["topology"] if mrec is not None else None,
                "modifiers": orec["modifiers"],
                "scene_name": orec["scene_name"],
                "obj_uid": orec["obj_uid"],
                "mesh_uid": orec["mesh_key"][1],
            }
        if key in _MESH_REST_STATE:
            return _MESH_REST_STATE[key]
        raise KeyError(key)

    def clear(self):
        _OBJ_MOD_STATE.clear()
        _MESH_REST_STATE.clear()
        _LAST_RESTORE_FAILURES.clear()


_REST_STATE = _RestStateView()


def last_restore_failures():
    """Return a copy of any missing-target or topology-mismatch records from the last restore."""
    return list(_LAST_RESTORE_FAILURES)


def _snapshot_rest_state(mo, scene_name="", scene=None):
    """Snapshot rest-pose mesh geometry (once per mesh identity) and per-object deformer viewport states."""
    if mo is None or getattr(mo, "type", None) != "MESH" or getattr(mo, "data", None) is None:
        return
    sc_uid = _scene_uid(scene=scene, scene_name=scene_name)
    sc_name = str((getattr(scene, "name", None) if scene is not None else None) or scene_name or "")
    mesh = mo.data
    mesh_uid = _stable_uid(mesh)
    mesh_key = (sc_uid, mesh_uid)
    if mesh_key not in _MESH_REST_STATE:
        topo = _mesh_topology(mesh)
        co = np.empty(topo[0] * 3, dtype=np.float32)
        if topo[0] > 0:
            mesh_buffers.read_positions(mesh, co)
        _MESH_REST_STATE[mesh_key] = {
            "co": co.copy(),
            "topology": topo,
            "mesh_ref": mesh,
            "mesh_uid": mesh_uid,
            "mesh_name": str(getattr(mesh, "name", "")),
            "scene_uid": sc_uid,
            "scene_name": sc_name,
        }
    obj_uid = _stable_uid(mo)
    obj_key = (sc_uid, obj_uid)
    if obj_key not in _OBJ_MOD_STATE:
        mod_states = {
            m.name: bool(m.show_viewport)
            for m in getattr(mo, "modifiers", ())
            if getattr(m, "type", "") in _DEFORM_MODIFIER_TYPES
        }
        _OBJ_MOD_STATE[obj_key] = {
            "modifiers": mod_states,
            "obj_ref": mo,
            "obj_uid": obj_uid,
            "obj_name": str(getattr(mo, "name", "")),
            "mesh_key": mesh_key,
            "scene_uid": sc_uid,
            "scene_name": sc_name,
        }


def _disable_deform_modifiers(mo):
    """Disable deforming modifiers while cached evaluated vertices are displayed to prevent double-transforms."""
    for m in getattr(mo, "modifiers", ()):
        if getattr(m, "type", "") in _DEFORM_MODIFIER_TYPES and getattr(m, "show_viewport", False):
            m.show_viewport = False


def _record_matches_scene(rec, scene, target_suid):
    if scene is None:
        return True
    if rec["scene_uid"] == target_suid:
        return True
    sn = str(getattr(scene, "name", "") or "")
    return (not rec.get("scene_name")) or (rec["scene_uid"][0] == "name" and rec["scene_name"] == sn)


def restore_rest_state_for_cache(cache_state, scene=None, obj_names=None):
    """Restore snapshotted rest-pose vertices and original deformer flags by exact identity & topology match."""
    if not _OBJ_MOD_STATE and not _MESH_REST_STATE:
        return 0
    target_suid = _scene_uid(scene=scene) if scene is not None else None
    if obj_names is not None:
        wanted = set(obj_names)
        obj_keys = []
        for ok, orec in list(_OBJ_MOD_STATE.items()):
            if not _record_matches_scene(orec, scene, target_suid):
                continue
            live = _resolve_live_object(orec, scene=scene)
            live_name = getattr(live, "name", None) if live is not None else None
            if orec["obj_name"] in wanted or (live_name is not None and live_name in wanted):
                obj_keys.append(ok)
        remaining_mesh_keys = {
            orec["mesh_key"] for ok, orec in _OBJ_MOD_STATE.items() if ok not in set(obj_keys)
        }
        mesh_keys = [
            mk for mk in dict.fromkeys(_OBJ_MOD_STATE[ok]["mesh_key"] for ok in obj_keys)
            if mk in _MESH_REST_STATE and mk not in remaining_mesh_keys
        ]
    else:
        obj_keys = [ok for ok, orec in list(_OBJ_MOD_STATE.items()) if _record_matches_scene(orec, scene, target_suid)]
        mesh_keys = [mk for mk, mrec in list(_MESH_REST_STATE.items()) if _record_matches_scene(mrec, scene, target_suid)]
    if not obj_keys and not mesh_keys:
        return 0

    _LAST_RESTORE_FAILURES.clear()
    prev_swap = cache_state["in_playback_swap"]
    cache_state["in_playback_swap"] = True
    restored_objs = 0
    restored_meshes = 0
    try:
        for mk in mesh_keys:
            mrec = _MESH_REST_STATE.pop(mk, None)
            if mrec is None:
                continue
            mesh = _resolve_live_mesh(mrec, scene=scene)
            if mesh is None:
                _LAST_RESTORE_FAILURES.append({
                    "kind": "mesh", "mesh_name": mrec["mesh_name"], "reason": "missing_mesh",
                })
                continue
            actual_topo = _mesh_topology(mesh)
            if actual_topo != mrec["topology"] or actual_topo[0] * 3 != len(mrec["co"]):
                _LAST_RESTORE_FAILURES.append({
                    "kind": "mesh",
                    "mesh_name": str(getattr(mesh, "name", mrec["mesh_name"])),
                    "reason": "topology_mismatch",
                    "expected_topology": mrec["topology"],
                    "actual_topology": actual_topo,
                })
                continue
            if actual_topo[0] > 0:
                mesh_buffers.write_positions(mesh, mrec["co"])
            mesh.update()
            restored_meshes += 1

        for ok in obj_keys:
            orec = _OBJ_MOD_STATE.pop(ok, None)
            if orec is None:
                continue
            mo = _resolve_live_object(orec, scene=scene)
            if mo is None:
                _LAST_RESTORE_FAILURES.append({
                    "kind": "object", "obj_name": orec["obj_name"], "reason": "missing_object",
                })
                continue
            for mname, orig_sv in orec.get("modifiers", {}).items():
                m = mo.modifiers.get(mname) if hasattr(mo, "modifiers") else None
                if m is not None:
                    m.show_viewport = bool(orig_sv)
            restored_objs += 1
    finally:
        cache_state["in_playback_swap"] = prev_swap
    return restored_objs if restored_objs > 0 else restored_meshes
