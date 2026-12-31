# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""In-place single-lock spec patching & compact mm/head-frame shorthand for StylizedHairSpec (Entry #6).

Moving or editing 1 lock updates ONLY that lock's geometry in-place (preserving untouched lock objects,
mesh datablocks, materials, UVs, modifiers, and rig bindings) and writes canonical JSON + SHA-256 back
to ``root["angelo_hair_spec_json"]``.
"""

import copy
import hashlib
import json

import numpy as np


def _mm_to_world_points(points_mm, head_center):
    hc = np.asarray(head_center, dtype=np.float64)
    return (hc[None, :] + np.asarray(points_mm, dtype=np.float64) * 0.001).tolist()


def _find_lock_in_spec(spec_dict, lock_id):
    for ly_idx, layer in enumerate(spec_dict.get("layers") or ()):
        for lk_idx, lock in enumerate(layer.get("locks") or ()):
            if str(lock.get("id")) == str(lock_id):
                return ly_idx, lk_idx, lock
    return None, None, None


def patch_stylized_hair_spec(spec_dict, patch_ops, *, head_center=(0.0, 0.0, 0.0)):
    """Apply pure-functional single-lock patch operations onto a ``StylizedHairSpec`` dict.

    Supported op kinds:
    - ``update_lock``: ``{op, lock_id, points_xyz | points_mm, shift_mm, widths_mm, thickness_mm, profile, samples_v}``
    - ``move_point``:  ``{op, lock_id, point_index, xyz | delta_mm}``
    - ``add_lock``:    ``{op, layer, lock}`` (accepts ``points_mm`` shorthand inside ``lock``)
    - ``delete_lock``: ``{op, lock_id}``
    Returns ``(updated_spec, dirty_ids, added_ids, deleted_ids)``.
    """
    updated = copy.deepcopy(spec_dict)
    dirty_ids = []
    added_ids = []
    deleted_ids = []

    if not isinstance(patch_ops, list) or not patch_ops:
        raise ValueError("patch_ops must be a non-empty list")

    for idx, p in enumerate(patch_ops):
        if not isinstance(p, dict):
            raise ValueError(f"patch_ops[{idx}] must be a dict")
        op = str(p.get("op") or p.get("action") or "").strip().lower()

        if op == "update_lock":
            lid = str(p.get("lock_id") or p.get("id") or "")
            _, _, lock = _find_lock_in_spec(updated, lid)
            if lock is None:
                raise KeyError(f"Unknown lock_id {lid!r}")
            if "points_mm" in p and p["points_mm"] is not None:
                lock["points_xyz"] = _mm_to_world_points(p["points_mm"], head_center)
                lock["mode"] = "spline_3d"
            elif "points_xyz" in p and p["points_xyz"] is not None:
                lock["points_xyz"] = [list(map(float, pt)) for pt in p["points_xyz"]]
                lock["mode"] = "spline_3d"
            if "shift_mm" in p and p["shift_mm"] is not None:
                if "points_xyz" not in lock:
                    raise ValueError(f"Lock {lid!r} has no points_xyz for shift_mm")
                delta = np.asarray(p["shift_mm"], dtype=np.float64) * 0.001
                if delta.shape == (2,):
                    # View-plane [dx_mm, dy_mm] -> Blender FRONT (+X right, +Z up)
                    delta = np.array([delta[0], 0.0, delta[1]], dtype=np.float64)
                pts = np.asarray(lock["points_xyz"], dtype=np.float64)
                # Pin root (index 0) slightly unless pin_root=False
                pin_root = bool(p.get("pin_root", True))
                if pin_root and len(pts) > 1:
                    u = np.linspace(0.0, 1.0, len(pts))[:, None]
                    pts = pts + (u ** 0.75) * delta[None, :]
                else:
                    pts = pts + delta[None, :]
                lock["points_xyz"] = np.round(pts, 6).tolist()
            for k in ("widths_mm", "thickness_mm", "profile", "samples_v"):
                if k in p and p[k] is not None:
                    lock[k] = p[k]
            if lid not in dirty_ids:
                dirty_ids.append(lid)

        elif op == "move_point":
            lid = str(p.get("lock_id") or p.get("id") or "")
            _, _, lock = _find_lock_in_spec(updated, lid)
            if lock is None:
                raise KeyError(f"Unknown lock_id {lid!r}")
            pts = lock.get("points_xyz")
            if not isinstance(pts, list) or not pts:
                raise ValueError(f"Lock {lid!r} has no editable points_xyz")
            pt_i = int(p["point_index"])
            if not (-len(pts) <= pt_i < len(pts)):
                raise IndexError(f"point_index {pt_i} out of range for lock {lid!r} ({len(pts)} pts)")
            if "xyz" in p and p["xyz"] is not None:
                pts[pt_i] = [round(float(c), 6) for c in p["xyz"][:3]]
            elif "delta_mm" in p and p["delta_mm"] is not None:
                d = np.asarray(p["delta_mm"], dtype=np.float64) * 0.001
                cur = np.asarray(pts[pt_i], dtype=np.float64)
                pts[pt_i] = np.round(cur + d[:3], 6).tolist()
            else:
                raise ValueError("move_point requires 'xyz' or 'delta_mm'")
            if lid not in dirty_ids:
                dirty_ids.append(lid)

        elif op == "add_lock":
            layer_name = str(p.get("layer") or "L2_Primary")
            new_lock = copy.deepcopy(p.get("lock") or {})
            lid = str(new_lock.get("id") or "")
            if not lid:
                raise ValueError("add_lock requires lock.id")
            if _find_lock_in_spec(updated, lid)[2] is not None:
                raise ValueError(f"Lock id {lid!r} already exists")
            if "points_mm" in new_lock and "points_xyz" not in new_lock:
                new_lock["points_xyz"] = _mm_to_world_points(new_lock.pop("points_mm"), head_center)
                new_lock.setdefault("mode", "spline_3d")
            pts_chk = new_lock.get("points_xyz")
            if not isinstance(pts_chk, list) or len(pts_chk) < 2:
                raise ValueError(f"add_lock '{lid}' requires at least 2 points in points_xyz or points_mm")
            target_layer = None
            for ly in updated.setdefault("layers", []):
                if ly.get("name") == layer_name:
                    target_layer = ly
                    break
            if target_layer is None:
                target_layer = {"name": layer_name, "profile": new_lock.get("profile", "CRESCENT"), "locks": []}
                updated["layers"].append(target_layer)
            target_layer.setdefault("locks", []).append(new_lock)
            added_ids.append(lid)

        elif op == "delete_lock":
            lid = str(p.get("lock_id") or p.get("id") or "")
            ly_i, lk_i, lock = _find_lock_in_spec(updated, lid)
            if lock is None:
                raise KeyError(f"Unknown lock_id {lid!r}")
            updated["layers"][ly_i]["locks"].pop(lk_i)
            if isinstance(updated.get("bone_chains"), list):
                updated["bone_chains"] = [bc for bc in updated["bone_chains"] if not (isinstance(bc, dict) and str(bc.get("lock_id") or "") == lid)]
            deleted_ids.append(lid)
            if lid in dirty_ids:
                dirty_ids.remove(lid)
        else:
            raise ValueError(f"Unsupported lock patch op {op!r}")

    return updated, dirty_ids, added_ids, deleted_ids


def _lock_dict_to_guide(lock):
    from .studios.hair_salon.compiler import SalonGuide

    pts = np.asarray(lock["points_xyz"], dtype=np.float64)
    n = len(pts)
    w_raw = lock.get("widths_mm")
    if isinstance(w_raw, (list, tuple)) and len(w_raw) == n:
        widths_m = np.asarray(w_raw, dtype=np.float64) * 0.001
    elif isinstance(w_raw, (int, float)):
        widths_m = np.full(n, float(w_raw) * 0.001, dtype=np.float64)
    else:
        widths_m = np.full(n, 0.016, dtype=np.float64)
    thick_m = float(lock.get("thickness_mm", 5.0)) * 0.001
    return SalonGuide(
        lock_id=str(lock["id"]),
        parent_id="root",
        step_id="patch",
        role="patched",
        lane=0,
        zone="all",
        group="patched",
        points=pts,
        widths_m=widths_m,
        thickness_m=thick_m,
        twist_rad=np.zeros(n, dtype=np.float64),
        az_deg=0.0,
        el_deg=0.0,
        profile=str(lock.get("profile") or "CRESCENT"),
    )


def apply_in_place_lock_patches(scene, root_obj, patch_ops, *, head_center=(0.0, 0.0, 0.0)):
    """Patch ONLY targeted lock meshes in-place on ``root_obj`` without touching sibling locks or mesh UIDs."""
    import bmesh
    import bpy
    from .refusal_codes import RefusalError
    from .studios.hair_salon import guide_cage_scene as gcsn
    from .studios.hair_salon.ops import _build_strand_quad_mesh

    raw_json = root_obj.get("angelo_hair_spec_json")
    if not raw_json:
        raise ValueError(f"Root '{root_obj.name}' has no angelo_hair_spec_json")
    spec_dict = json.loads(raw_json)
    updated, dirty_ids, added_ids, deleted_ids = patch_stylized_hair_spec(
        spec_dict, patch_ops, head_center=head_center
    )

    head_frame = None
    if "angelo_hair_guide_cage_v1" in root_obj:
        try:
            hname = str(json.loads(root_obj["angelo_hair_guide_cage_v1"]).get("head_object") or "")
            h_obj = scene.objects.get(hname) if hname else None
            if h_obj is not None and h_obj.type == "MESH":
                head_frame, _ = gcsn.head_frame_and_bvh_from_obj(h_obj)
        except Exception:
            head_frame = None

    child_by_lid = {}
    curve_by_lid = {}
    is_cage = "angelo_hair_guide_cage_v1" in root_obj
    owned_set = set(gcsn.owned_children_in_scene(root_obj, scene)) if is_cage else None
    for ch in root_obj.children_recursive:
        if not gcsn.is_in_scene(ch, scene):
            continue
        if is_cage and ch not in owned_set and not gcsn.is_owned_child(ch, root_obj.name):
            continue
        if ch.type == "MESH":
            lid = ch.get("angelo_hair_lock_id")
            if lid:
                child_by_lid[str(lid)] = ch
        elif ch.type == "CURVE" and ch.get("angelo_hair_guide_role") == "guide":
            c_lid = str(ch.get("angelo_hair_lock_id") or "")
            if c_lid:
                curve_by_lid[c_lid] = ch
            else:
                prefix = f"{root_obj.name}_G_"
                if ch.name.startswith(prefix):
                    curve_by_lid[ch.name[len(prefix):]] = ch

    added_set = set(added_ids)
    eff_dirty = [lid for lid in dirty_ids if lid not in added_set]
    if eff_dirty and not child_by_lid and curve_by_lid:
        raise ValueError(f"Root '{root_obj.name}' is in GUIDES_ONLY mode (no lock meshes); switch emit_mode to BOTH or MESH before patching lock meshes.")
    missing_lids = [lid for lid in (*eff_dirty, *deleted_ids) if lid not in child_by_lid]
    if missing_lids:
        raise ValueError(f"Requested lock mesh(es) {missing_lids[:5]} not present under '{root_obj.name}' in active scene (stage the target lock meshes or patch the live root).")

    # Fail closed BEFORE mutating or deleting any root, lock mesh, sibling guide curve, or migrated legacy child shared with another scene!
    will_migrate_uid = bool(added_ids and is_cage and not str(root_obj.get(gcsn.CAGE_UID_PROP) or "").strip())
    mut_objs = [o for lid in (set(eff_dirty) | set(deleted_ids)) for o in (child_by_lid.get(lid), curve_by_lid.get(lid)) if o is not None]
    if will_migrate_uid and owned_set:
        mut_objs.extend(o for o in owned_set if o not in mut_objs)
    gcsn.assert_no_shared_collection_mutation(mut_objs, scene, root_obj.name, root_obj=root_obj)
    if any(gcsn.is_linked_in_other_scene(o, scene) for o in mut_objs):
        raise RefusalError(f"Refusing to patch, migrate, or delete hair lock under '{root_obj.name}' shared with another scene", code="OWNERSHIP")

    # Phase A: Preflight ALL affected meshes/curves (Edit Mode) & validate cage metadata BEFORE allocating any temp mesh!
    for lid in (*eff_dirty, *deleted_ids):
        for ob_chk in (child_by_lid.get(lid), curve_by_lid.get(lid)):
            if ob_chk is not None and getattr(getattr(ob_chk, "data", None), "is_editmode", False):
                raise RuntimeError(f"Hair object '{ob_chk.name}' is in Edit Mode; exit Edit Mode before patching.")
    new_cage_json = None
    if "angelo_hair_guide_cage_v1" in root_obj:
        cm = json.loads(root_obj["angelo_hair_guide_cage_v1"])
        if not isinstance(cm, dict):
            raise ValueError(f"Malformed angelo_hair_guide_cage_v1 metadata on '{root_obj.name}'")
        if eff_dirty or deleted_ids:
            ov = dict(cm.get("lock_overrides") or {})
            for lid in eff_dirty:
                _, _, lk = _find_lock_in_spec(updated, lid)
                if lk is not None and "points_xyz" in lk:
                    ov[lid] = lk["points_xyz"]
            for dlid in deleted_ids:
                ov.pop(dlid, None)
            cm["lock_overrides"] = ov
            new_cage_json = json.dumps(cm, separators=(",", ":"))

    inv_root = root_obj.matrix_world.inverted() if root_obj.matrix_world.determinant() != 0.0 else None
    prep_dirty, prep_added = [], []
    try:
        for lid in eff_dirty:
            obj = child_by_lid.get(lid)
            _, _, lock = _find_lock_in_spec(updated, lid)
            if lock is None or obj is None or "points_xyz" not in lock:
                continue
            tm = _build_strand_quad_mesh(f"_tmp_{lid}", _lock_dict_to_guide(lock), profile=lock.get("profile"), head_frame=head_frame, world_to_local=inv_root)
            prep_dirty.append((lid, obj, tm, lock))
        for lid in added_ids:
            ly_i, _, lock = _find_lock_in_spec(updated, lid)
            if lock is None or "points_xyz" not in lock:
                continue
            nm = _build_strand_quad_mesh(f"{root_obj.name}_{lid}", _lock_dict_to_guide(lock), profile=lock.get("profile"), head_frame=head_frame, world_to_local=inv_root)
            prep_added.append((lid, ly_i, nm))
    except Exception:
        for _, _, tm, _ in prep_dirty:
            gcsn._purge_orphan_data(tm)
        for _, _, nm in prep_added:
            gcsn._purge_orphan_data(nm)
        raise

    # Phase B: Atomic transaction — isolate copies, link additions, backup geometry, write geometry + metadata + strict verified delete!
    all_objs, copied_data, added_created, uid_undo, mesh_backups, curve_backups, detach_undo, purged_data = list(getattr(bpy.data, "objects", ())), [], [], [], [], [], [], set()
    def _set_journaled_prop(ob_p, prop_k, val):
        uid_undo.append((ob_p, prop_k, prop_k in ob_p, ob_p.get(prop_k)))
        ob_p[prop_k] = val
    def _rollback_tx():
        for ob_d, cols_d, par_d, mpi_d, pt_d, pb_d in reversed(detach_undo):
            try:
                for col_d in cols_d:
                    if ob_d.name not in col_d.objects:
                        col_d.objects.link(ob_d)
                ob_d.parent = par_d
                if pt_d is not None and hasattr(ob_d, "parent_type"):
                    ob_d.parent_type = pt_d
                if pb_d and hasattr(ob_d, "parent_bone"):
                    ob_d.parent_bone = pb_d
                if mpi_d is not None and hasattr(ob_d, "matrix_parent_inverse"):
                    ob_d.matrix_parent_inverse = mpi_d
            except Exception:
                pass
        for m_data, bak in reversed(mesh_backups):
            try:
                bak.to_mesh(m_data)
                m_data.update()
            except Exception:
                pass
        for sp_c, orig_pts in reversed(curve_backups):
            try:
                for pi, pt in enumerate(orig_pts):
                    sp_c.points[pi].co = pt
            except Exception:
                pass
        for ob_u, prop_k, had_v, old_v in reversed(uid_undo):
            try:
                if had_v:
                    ob_u[prop_k] = old_v
                elif prop_k in ob_u:
                    del ob_u[prop_k]
            except Exception:
                pass
        if added_created:
            for ao in added_created:
                if getattr(ao, "data", None) is not None:
                    purged_data.add(id(ao.data))
            gcsn.remove_objects_and_orphan_data(added_created, root_name=root_obj.name, purge_root_mats=False, scene=scene)
        for ob_c, old_d, new_d in reversed(copied_data):
            try:
                if getattr(ob_c, "data", None) is new_d:
                    ob_c.data = old_d
                if id(new_d) not in purged_data:
                    gcsn._purge_orphan_data(new_d)
                    purged_data.add(id(new_d))
            except Exception:
                pass
        for _, _, tm, _ in prep_dirty:
            if id(tm) not in purged_data:
                gcsn._purge_orphan_data(tm)
                purged_data.add(id(tm))
        for _, _, nm in prep_added:
            if id(nm) not in purged_data:
                gcsn._purge_orphan_data(nm)
                purged_data.add(id(nm))

    patched_objs, added_objs, deleted_objs, to_remove = [], [], [], []
    for lid in deleted_ids:
        obj = child_by_lid.get(lid)
        if obj is not None:
            deleted_objs.append(obj.name)
            to_remove.append(obj)
        c_obj = curve_by_lid.get(lid)
        if c_obj is not None:
            to_remove.append(c_obj)
    shared_mat = next((c.data.materials[0] for c in child_by_lid.values() if c.data and c.data.materials), None)
    new_json = json.dumps(updated, separators=(",", ":"))
    new_sha = hashlib.sha256(new_json.encode("utf-8")).hexdigest()
    try:
        for lid, obj, _, _ in prep_dirty:
            for o in (obj, curve_by_lid.get(lid)):
                d = getattr(o, "data", None)
                if o is None or d is None:
                    continue
                if getattr(d, "users", 1) > 1 or any(other != o and getattr(other, "data", None) == d for other in all_objs):
                    if not hasattr(d, "copy"):
                        raise RefusalError(f"Refusing to mutate shared datablock on '{o.name}' under '{root_obj.name}'", code="OWNERSHIP")
                    try:
                        cp = d.copy()
                    except Exception as exc:
                        raise RefusalError(f"Failed to isolate shared datablock on '{o.name}' under '{root_obj.name}': {exc}", code="OWNERSHIP") from exc
                    copied_data.append((o, d, cp))
                    o.data = cp
        mig_uid = gcsn.ensure_root_uid(root_obj) if will_migrate_uid else str(root_obj.get(gcsn.CAGE_UID_PROP) or "").strip()
        for lid, ly_i, mesh in prep_added:
            obj = bpy.data.objects.new(f"{root_obj.name}_{lid}", mesh)
            added_created.append(obj)
            obj.parent = root_obj
            if shared_mat is not None:
                obj.data.materials.append(shared_mat)
            obj["angelo_hair_wall"], obj["angelo_hair_lock_id"], obj["angelo_hair_guide_owner"] = True, lid, root_obj.name
            if mig_uid:
                obj[gcsn.OWNER_UID_PROP] = mig_uid
            obj["angelo_hair_guide_role"], obj["angelo_hair_layer"] = "mesh", updated["layers"][ly_i].get("name", "L2_Primary")
            scene.collection.objects.link(obj)
            added_objs.append(obj.name)
        if will_migrate_uid and mig_uid:
            _set_journaled_prop(root_obj, gcsn.CAGE_UID_PROP, mig_uid)
            for ch in (owned_set or ()):
                _set_journaled_prop(ch, gcsn.OWNER_UID_PROP, mig_uid)
        for lid, obj, tmp_mesh, lock in prep_dirty:
            bak = bmesh.new()
            bak.from_mesh(obj.data)
            mesh_backups.append((obj.data, bak))
            bm = bmesh.new()
            try:
                bm.from_mesh(tmp_mesh)
                bm.to_mesh(obj.data)
                obj.data.update()
            finally:
                bm.free()
                if id(tmp_mesh) not in purged_data:
                    gcsn._purge_orphan_data(tmp_mesh)
                    purged_data.add(id(tmp_mesh))
            patched_objs.append(obj.name)
            c_obj = curve_by_lid.get(lid)
            if c_obj is not None and c_obj.data.splines:
                sp = c_obj.data.splines[0]
                if len(sp.points) == len(lock["points_xyz"]):
                    from mathutils import Vector
                    curve_backups.append((sp, [(float(p.co.x), float(p.co.y), float(p.co.z), float(getattr(p.co, "w", 1.0))) for p in sp.points]))
                    for pi, xyz in enumerate(lock["points_xyz"]):
                        v = Vector(xyz)
                        if inv_root is not None:
                            v = inv_root @ v
                        sp.points[pi].co = (float(v.x), float(v.y), float(v.z), 1.0)
        _set_journaled_prop(root_obj, "angelo_hair_spec_json", new_json)
        _set_journaled_prop(root_obj, "angelo_hair_spec_sha256", new_sha)
        if new_cage_json is not None:
            _set_journaled_prop(root_obj, "angelo_hair_guide_cage_v1", new_cage_json)
        if to_remove:
            sc_cols = gcsn.scene_collections_set(scene) if hasattr(gcsn, "scene_collections_set") else set()
            excl_cols = {c for c in sc_cols if not gcsn.is_collection_shared_with_other_scene(c, scene)} if sc_cols else set()
            for o in to_remove:
                u_cols = [c for c in list(getattr(o, "users_collection", ())) if (not excl_cols or c in excl_cols)]
                if not u_cols and getattr(scene, "collection", None) is not None and hasattr(scene.collection.objects, "unlink"):
                    u_cols = [scene.collection]
                mpi_copy = o.matrix_parent_inverse.copy() if (hasattr(o, "matrix_parent_inverse") and hasattr(o.matrix_parent_inverse, "copy")) else None
                unlinked = []
                detach_undo.append((o, unlinked, o.parent, mpi_copy, getattr(o, "parent_type", None), getattr(o, "parent_bone", "")))
                for col_u in u_cols:
                    col_u.objects.unlink(o)
                    unlinked.append(col_u)
                if gcsn.is_in_scene(o, scene):
                    raise RuntimeError(f"Failed to detach hair object '{o.name}' from scene")
                o.parent = None
    except Exception:
        _rollback_tx()
        raise
    finally:
        for _, bak in mesh_backups:
            try:
                bak.free()
            except Exception:
                pass
    # Phase B2: Post-commit GC cleanup of already-detached objects & their 0-user orphan datablocks
    if to_remove:
        gcsn.remove_objects_and_orphan_data(to_remove, root_name=root_obj.name, purge_root_mats=False, scene=scene)
    return {
        "root_object": root_obj.name,
        "patched_locks": patched_objs,
        "added_locks": added_objs,
        "deleted_locks": deleted_objs,
        "untouched_lock_count": max(0, len(child_by_lid) - len(patched_objs) - len(deleted_objs)),
        "spec_sha256": new_sha,
    }


def apply_staged_hair_spec_patch(context, operation):
    """Staged ``stylized_hair_spec`` in-place single-lock patch entrypoint (keeps ``action_hair_ops.py`` compact)."""
    from .action_budget import _update_stage
    from .action_context import _readback
    from .hair_sculpt_core import head_world_frame
    from .refusal_codes import RefusalError

    params = operation["parameters"]
    root_obj = context.resolve(params["target_root"])
    if not root_obj.get("angelo_hair_spec_json"):
        raise RefusalError(f"target_root {root_obj.name!r} has no persisted angelo_hair_spec_json", code="VALIDATION")
    head_center = (0.0, 0.0, 0.0)
    if params.get("head_object") is not None:
        head_obj = context.resolve(params["head_object"])
        _update_stage(context)
        wf = head_world_frame(head_obj, depsgraph=context.view_layer.depsgraph)
        head_center = tuple(wf["center"])
    try:
        ops_list = json.loads(params["patch_ops"])
        receipt = apply_in_place_lock_patches(context.scene, root_obj, ops_list, head_center=head_center)
    except (ValueError, KeyError, IndexError, TypeError) as err:
        raise RefusalError(f"stylized_hair_spec patch_ops failed: {err}", code="VALIDATION") from None
    _update_stage(context)
    return _readback(root_obj, operation, created=False, object=root_obj.name, name=root_obj.name, **receipt)
