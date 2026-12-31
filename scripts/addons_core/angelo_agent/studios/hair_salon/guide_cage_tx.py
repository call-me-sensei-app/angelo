# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Transactional swap, active-scene isolation, collection safety & commit authority for Hair Guide Cage."""

import re
import uuid

import bpy

from . import guide_cage_spec as gcs

_STAGED_PREFIX_RE = re.compile(r"^__angelo_copy_[0-9a-fA-F]+_")
DEL_PROP = object()
CAGE_UID_PROP = "angelo_hair_cage_uid"
OWNER_UID_PROP = "angelo_hair_owner_uid"
COL_OWNER_UID_PROP = "angelo_hair_cage_col_uid"


def obj_uid(obj):
    """Return an immutable per-session object identity that never dereferences removed StructRNA."""
    uid = getattr(obj, "session_uid", None)
    return int(uid) if isinstance(uid, int) else id(obj)


def logical_root_name(name):
    """Strip private staging clone prefix ``__angelo_copy_<hex>_`` for live/staged ownership parity."""
    return _STAGED_PREFIX_RE.sub("", str(name or ""))


def ensure_root_uid(root):
    """Return or allocate a unique immutable cage UID on ``root`` (ignoring private staging clones, regenerating on real duplicates)."""
    cur = str(root.get(CAGE_UID_PROP) or "").strip() if root is not None else ""
    if cur:
        other = any(
            o != root and not _STAGED_PREFIX_RE.match(str(getattr(o, "name", "")))
            and str(o.get(CAGE_UID_PROP) or "") == cur
            for o in getattr(bpy.data, "objects", ())
        )
        if not other:
            return cur
    return uuid.uuid4().hex[:12]


def is_owned_child(ch, root_name, owner_label=None, root_uid=None):
    """Return True iff ``ch`` is an Angelo-generated child of ``root_name`` / ``owner_label`` / ``root_uid``."""
    if ch is None:
        return False
    ch_uid = str(ch.get(OWNER_UID_PROP) or "").strip()
    if not root_uid and ch_uid and getattr(ch, "parent", None) is not None:
        par = ch.parent
        p_nm = logical_root_name(getattr(par, "name", ""))
        if p_nm in (logical_root_name(root_name), logical_root_name(owner_label)):
            root_uid = str(par.get(CAGE_UID_PROP) or "").strip() or None
    if root_uid and ch_uid:
        return ch_uid == str(root_uid)
    if gcs.HAIR_GUIDE_OWNER_PROP in ch:
        own = logical_root_name(ch.get(gcs.HAIR_GUIDE_OWNER_PROP))
        if own == logical_root_name(root_name):
            return True
        return bool(owner_label) and own == logical_root_name(owner_label)
    return bool(
        ch.get(gcs.HAIR_GUIDE_ROLE_PROP)
        or ch.get("angelo_hair_lock_id")
        or ch.get("angelo_hair_ornament")
        or ch.get("angelo_hair_rig_role")
    )


def scene_collections_set(scene):
    """Return all collections belonging to ``scene`` (master + nested children)."""
    if scene is None or getattr(scene, "collection", None) is None:
        return set()
    out, stack = set(), [scene.collection]
    while stack:
        col = stack.pop()
        if col in out:
            continue
        out.add(col)
        stack.extend(list(getattr(col, "children", ())))
    return out


def is_collection_shared_with_other_scene(col, scene):
    """Return True iff ``col`` is linked into any scene other than ``scene``."""
    if col is None or scene is None:
        return False
    for sc in getattr(bpy.data, "scenes", ()):
        if sc != scene and col in scene_collections_set(sc):
            return True
    return False


def is_in_scene(obj, scene):
    """Return True iff ``obj`` is actively linked in ``scene``."""
    objs = getattr(scene, "objects", None)
    if obj is None or objs is None:
        return False
    return (objs.get(obj.name) == obj) if hasattr(objs, "get") else (obj in objs)


def owned_children_in_scene(root_obj, scene, owner_label=None):
    """Collect owned children of ``root_obj`` actively linked in ``scene`` (with legacy pre-UID rename support)."""
    if root_obj is None:
        return []
    r_uid = str(root_obj.get(CAGE_UID_PROP) or "").strip() or None
    active = [ch for ch in list(root_obj.children) if scene is None or is_in_scene(ch, scene)]
    matched = [ch for ch in active if is_owned_child(ch, root_obj.name, owner_label, root_uid=r_uid)]
    if matched or r_uid:
        return matched
    # Legacy pre-UID cage renamed before rebuild: recover children sharing one legacy owner name not held by another legacy root.
    leg_cands = [
        ch for ch in active
        if gcs.HAIR_GUIDE_OWNER_PROP in ch and not str(ch.get(OWNER_UID_PROP) or "").strip()
        and (ch.get(gcs.HAIR_GUIDE_ROLE_PROP) or ch.get("angelo_hair_lock_id") or ch.get("angelo_hair_ornament") or ch.get("angelo_hair_rig_role"))
    ]
    leg_owners = {logical_root_name(ch.get(gcs.HAIR_GUIDE_OWNER_PROP)) for ch in leg_cands if ch.get(gcs.HAIR_GUIDE_OWNER_PROP)}
    if len(leg_owners) == 1:
        leg_own = next(iter(leg_owners))
        if not any(o != root_obj and getattr(o, "name", None) == leg_own and not str(o.get(CAGE_UID_PROP) or "").strip() for o in getattr(bpy.data, "objects", ())):
            return leg_cands
    return []


def is_linked_in_other_scene(obj, scene):
    """Return True iff ``obj`` is linked in any Blender scene other than ``scene``."""
    if obj is None or scene is None:
        return False
    for sc in getattr(bpy.data, "scenes", ()):
        if sc != scene and is_in_scene(obj, sc):
            return True
    return False


def assert_no_shared_collection_mutation(old_owned, scene, root_label, *, root_obj=None):
    """Fail closed before mutating a root or owned child shared with another scene."""
    from ...refusal_codes import RefusalError
    if scene is None:
        return
    if root_obj is not None and is_linked_in_other_scene(root_obj, scene):
        raise RefusalError(
            f"Refusing to mutate hair assembly '{root_label}' shared with another scene",
            code="OWNERSHIP",
        )
    if not old_owned:
        return
    scene_cols = scene_collections_set(scene)
    for ch in old_owned:
        for c in getattr(ch, "users_collection", ()):
            if c in scene_cols and is_collection_shared_with_other_scene(c, scene):
                raise RefusalError(
                    f"Refusing to mutate hair assembly '{root_label}' linked via collection '{c.name}' shared with another scene",
                    code="OWNERSHIP",
                )


def ensure_cage_collection(scene, root_name, *, old_owned=None, owner_uid=None):
    """Reuse an exclusive unconflicted active-scene cage collection or allocate a fresh one (zero pre-commit UID write)."""
    cname = f"{root_name}_GuideCage"
    child_cols = list(scene.collection.children)

    def _col_free_for(c):
        cur_uid = str(c.get(COL_OWNER_UID_PROP) or "").strip()
        return (not cur_uid) or (bool(owner_uid) and cur_uid == str(owner_uid))

    if owner_uid:
        hit = next((c for c in child_cols if str(c.get(COL_OWNER_UID_PROP) or "") == str(owner_uid) and not is_collection_shared_with_other_scene(c, scene)), None)
        if hit is not None:
            return hit
    hit = next((c for c in child_cols if c.name == cname and _col_free_for(c) and not is_collection_shared_with_other_scene(c, scene)), None)
    if hit is not None:
        return hit
    if old_owned:
        for ch in old_owned:
            for c in getattr(ch, "users_collection", ()):
                if c in child_cols and c.name.startswith(cname) and _col_free_for(c) and not is_collection_shared_with_other_scene(c, scene):
                    return c
    col = bpy.data.collections.new(cname)
    try:
        scene.collection.children.link(col)
    except Exception:
        if not col.objects and not col.children:
            try:
                bpy.data.collections.remove(col)
            except (ReferenceError, RuntimeError):
                pass
        raise
    return col


def _purge_orphan_data(data):
    if data is None:
        return
    try:
        if getattr(data, "users", 1) != 0:
            return
        if isinstance(data, bpy.types.Mesh):
            bpy.data.meshes.remove(data)
        elif isinstance(data, bpy.types.Curve):
            bpy.data.curves.remove(data)
        elif isinstance(data, bpy.types.Armature):
            bpy.data.armatures.remove(data)
    except (ReferenceError, RuntimeError):
        pass


def remove_objects_and_orphan_data(objs, *, root_name="", purge_root_mats=True, scene=None, strict=False):
    """Scene-safe removal: unlink from exclusive scene collections if shared elsewhere, else purge orphan data & mats."""
    detached_mats, purge_data = set(), []
    scene_cols = scene_collections_set(scene) if scene is not None else set()
    excl_cols = {c for c in scene_cols if not is_collection_shared_with_other_scene(c, scene)} if scene is not None else set()
    for ch in list(objs):
        if scene is not None and is_linked_in_other_scene(ch, scene):
            for c in list(getattr(ch, "users_collection", ())):
                if c in excl_cols:
                    try:
                        c.objects.unlink(ch)
                    except (ReferenceError, RuntimeError):
                        if strict:
                            raise
            continue
        data = getattr(ch, "data", None)
        if data is not None and getattr(data, "materials", None):
            for m in data.materials:
                if m is not None:
                    detached_mats.add(m)
        ch_name = getattr(ch, "name", "")
        try:
            bpy.data.objects.remove(ch, do_unlink=True)
        except (ReferenceError, RuntimeError):
            if strict:
                raise
            continue
        if strict and scene is not None and ch_name:
            rem = scene.objects.get(ch_name)
            if rem is not None:
                try:
                    same = (rem == ch)
                except ReferenceError:
                    same = False
                if same:
                    raise RuntimeError(f"Failed to remove hair object '{ch_name}' from scene")
        purge_data.append(data)
    for data in purge_data:
        _purge_orphan_data(data)
    if purge_root_mats and detached_mats:
        for mat in detached_mats:
            try:
                if mat.users == 0 and bool(mat.get("angelo_hair_generated_mat")):
                    bpy.data.materials.remove(mat)
            except (ReferenceError, RuntimeError):
                pass


def resolve_live_or_staged_obj(context, scene, raw_ref):
    """Resolve ``raw_ref`` strictly in active ``scene`` or explicitly established staged identities."""
    if not raw_ref:
        return None
    hit = scene.objects.get(raw_ref)
    if hit is not None:
        return hit
    ex = getattr(context, "staged_extras", None)
    if ex is None:
        return None
    for a_obj in (getattr(context, "staged_aliases", None) or {}).values():
        if not isinstance(a_obj, str) and getattr(a_obj, "name", None) == raw_ref:
            return a_obj
    origs = getattr(context, "staged_originals", None) or {}
    for h, r_nm in (ex.get("renames") or {}).items():
        if r_nm == raw_ref and h in origs and is_in_scene(origs[h], scene):
            return origs[h]
    from ... import program_names as _pnames
    for ph, c_nm in (ex.get(_pnames.CLAIMS) or ex.get("claims") or {}).items():
        if c_nm == raw_ref or ph == raw_ref:
            return bpy.data.objects.get(ph)
    return None


def logical_commit_name(context, obj):
    """Resolve final committed live name for ``obj`` across ``name_claims`` and ``renames``."""
    if obj is None:
        return ""
    ex = getattr(context, "staged_extras", None) or {}
    from ... import program_names as _pnames
    claims = ex.get(_pnames.CLAIMS) or ex.get("claims") or {}
    if obj.name in claims:
        return str(claims[obj.name])
    renames = ex.get("renames") or {}
    for h, orig in (getattr(context, "staged_originals", None) or {}).items():
        if orig == obj and h in renames:
            return str(renames[h])
    return logical_root_name(obj.name)


def assert_commit_write_authority(context, scene, root_name, target_obj=None):
    """Enforce staged write_set authority using immutable per-session object UIDs (zero freed-StructRNA derefs)."""
    from ...refusal_codes import RefusalError
    auth = getattr(context, "staged_hair_auth", None)
    if auth is None:
        return
    created_uids = set(getattr(context, "program_created_uids", None) or ())
    allowed = set(auth.get("allowed_names") or ())
    hit = target_obj if target_obj is not None else scene.objects.get(root_name)
    if hit is not None:
        if obj_uid(hit) in created_uids:
            return
        h_log = logical_commit_name(context, hit)
        if auth.get("allow_replace") and (hit.name in allowed or root_name in allowed or h_log in allowed):
            return
        raise RefusalError(f"Refusing to overwrite undeclared existing object '{hit.name}' outside program write_set", code="OWNERSHIP")
    if created_uids and any(o.name == root_name and obj_uid(o) in created_uids for o in getattr(bpy.data, "objects", ())):
        return
    renames = ((getattr(context, "staged_extras", None) or {}).get("renames") or {})
    if root_name in renames.values() and root_name not in allowed:
        raise RefusalError(f"Refusing to claim '{root_name}' reserved by a pending program rename", code="OWNERSHIP")


def rollback_staged_build(root, created_root, old_props, meta_keys, staged, desired_mats, *, col=None, col_existed=True):
    """Restore root properties and free all staged objects, materials, fresh root, and fresh empty collection."""
    if root is not None and not created_root and old_props is not None:
        for k in meta_keys:
            try:
                if k in old_props:
                    root[k] = old_props[k]
                elif k in root:
                    del root[k]
            except Exception:
                pass
    remove_objects_and_orphan_data(staged, root_name=(root.name if root is not None else ""), purge_root_mats=False)
    for sm, _ in desired_mats:
        try:
            if sm.users == 0:
                bpy.data.materials.remove(sm)
        except (ReferenceError, RuntimeError):
            pass
    if created_root and root is not None:
        try:
            bpy.data.objects.remove(root, do_unlink=True)
        except (ReferenceError, RuntimeError):
            pass
    if not col_existed and col is not None and not col.objects and not col.children:
        try:
            bpy.data.collections.remove(col)
        except (ReferenceError, RuntimeError):
            pass


def commit_staged_swap(
    root, old_owned, new_props, old_props, meta_keys, desired_names, desired_mats,
    *, scene, staged, created_root, col=None, col_existed=True, col_owner_uid=None,
):
    """Two-phase recoverable swap: reversible detach/rename/metadata/collection-UID write, then fault-isolated GC."""
    scene_cols = scene_collections_set(scene)
    excl_cols = {c for c in scene_cols if not is_collection_shared_with_other_scene(c, scene)}
    has_old_col_uid = (col is not None and COL_OWNER_UID_PROP in col)
    old_col_uid = col[COL_OWNER_UID_PROP] if has_old_col_uid else None
    saved_old = []
    for ch in list(old_owned):
        shared = is_linked_in_other_scene(ch, scene)
        ch_cols = [c for c in list(getattr(ch, "users_collection", ())) if c in excl_cols]
        d_nm = ch.data.name if (ch.data is not None and getattr(ch.data, "users", 1) == 1) else None
        raw_mpi = getattr(ch, "matrix_parent_inverse", None)
        mpi = raw_mpi.copy() if (raw_mpi is not None and hasattr(raw_mpi, "copy")) else raw_mpi
        p_type, p_bone = getattr(ch, "parent_type", None), getattr(ch, "parent_bone", None)
        saved_old.append((ch, ch.name, d_nm, ch.parent, mpi, p_type, p_bone, ch_cols, shared))
    try:
        for idx, (ch, orig_nm, orig_dnm, _par, _mpi, _pt, _pb, ch_cols, shared) in enumerate(saved_old):
            for c in ch_cols:
                c.objects.unlink(ch)
            if not shared:
                ch.parent = None
                ch.name = f"_old_tmp_{idx}_{orig_nm}"
                if orig_dnm is not None and ch.data is not None:
                    ch.data.name = f"_old_tmp_{idx}_{orig_dnm}"
        for obj, clean_name in desired_names:
            obj.name = clean_name
            if obj.data is not None:
                obj.data.name = clean_name
        for sm, clean_mname in desired_mats:
            if sm.users > 0:
                sm.name = clean_mname
        for k, v in new_props.items():
            if v is DEL_PROP:
                if k in root:
                    del root[k]
            else:
                root[k] = v
        if col is not None and col_owner_uid:
            col[COL_OWNER_UID_PROP] = str(col_owner_uid)
    except Exception:
        if col is not None and col_owner_uid:
            try:
                if has_old_col_uid:
                    col[COL_OWNER_UID_PROP] = old_col_uid
                elif COL_OWNER_UID_PROP in col:
                    del col[COL_OWNER_UID_PROP]
            except Exception:
                pass
        rollback_staged_build(root, created_root, old_props, meta_keys, staged, desired_mats, col=col, col_existed=col_existed)
        for ch, orig_nm, orig_dnm, orig_par, orig_mpi, orig_pt, orig_pb, ch_cols, shared in saved_old:
            try:
                if not shared:
                    ch.name = orig_nm
                    if orig_dnm is not None and ch.data is not None:
                        ch.data.name = orig_dnm
                    ch.parent = orig_par
                    if orig_pt is not None and hasattr(ch, "parent_type"):
                        ch.parent_type = orig_pt
                    if orig_pb is not None and hasattr(ch, "parent_bone"):
                        ch.parent_bone = orig_pb
                    if orig_mpi is not None and hasattr(ch, "matrix_parent_inverse"):
                        ch.matrix_parent_inverse = orig_mpi
                for c in ch_cols:
                    if ch.name not in c.objects:
                        c.objects.link(ch)
            except Exception:
                pass
        raise
    # Phase 2: Post-commit fault-isolated GC of already-detached old objects & unused staging materials
    remove_objects_and_orphan_data([ch for ch, *_r, shared in saved_old if not shared], root_name=root.name, purge_root_mats=True, scene=scene)
    for sm, _ in desired_mats:
        try:
            if sm.users == 0:
                bpy.data.materials.remove(sm)
        except (ReferenceError, RuntimeError):
            pass


def finalize_staged_swap(old_owned, root_name, desired_names, desired_mats, *, scene=None):
    """Compatibility helper for simple swaps."""
    remove_objects_and_orphan_data(old_owned, root_name=root_name, purge_root_mats=True, scene=scene)
    for obj, clean_name in desired_names:
        obj.name = clean_name
        if obj.data is not None:
            obj.data.name = clean_name
    for sm, clean_mname in desired_mats:
        try:
            if sm.users == 0:
                bpy.data.materials.remove(sm)
            else:
                sm.name = clean_mname
        except (ReferenceError, RuntimeError):
            continue
