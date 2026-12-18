# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Armature cloning, bone endpoint/roll application, spatial queries, and shape-key transfer helpers."""

import json
import re

import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from . import (
    action_edit_context,
    char_conform_ops as conform_ops,
    rig_edit,
    rig_transfer_backup as backup_mod,
    rig_transfer_drivers as drv_mod,
    rig_transfer_geom as geom_mod,
    rig_transfer_skin as skin_mod,
)
from .char_conform_spec import BACKUP_SHAPE_KEY, CONFORM_SHAPE_KEY
from .rig_transfer_spec import BODY_JOINT_NAMES, FINGER_JOINT_NAMES, MAX_SHAPE_KEYS

HELPER_BONE_RE = re.compile(
    r"(?:^|[._-])(cor|helper|corrective|fan|jcm|def_cor)(?:$|[._\d-])|^(?:mch|org)[._-]", re.I,
)
_ROOT_BONE_RE = re.compile(r"^(root|armature|master|global|placement|cog_root)$", re.I)
_INTERNAL_KEYS = frozenset({BACKUP_SHAPE_KEY, CONFORM_SHAPE_KEY})
_KEY_CHUNK = 16


def mirror_bone_name(name):
    """Return opposite-side bone name for standard Blender, Mixamo, Bip01, and DAZ naming conventions."""
    nm = str(name or "")
    out = conform_ops._mirror_bone_name(nm)
    if out and out != nm:
        return out
    for a, b in (("-L", "-R"), ("-R", "-L"), ("-l", "-r"), ("-r", "-l")):
        if nm.endswith(a):
            return nm[:-len(a)] + b
    for a, b in (
        ("L_", "R_"), ("R_", "L_"), ("l_", "r_"), ("r_", "l_"),
        ("L.", "R."), ("R.", "L."), ("l.", "r."), ("r.", "l."),
        ("Bip01 L ", "Bip01 R "), ("Bip01 R ", "Bip01 L "),
    ):
        if nm.startswith(a):
            return b + nm[len(a):]
    if len(nm) >= 2 and nm[0] in ("l", "r") and nm[1].isupper():
        return ("r" if nm[0] == "l" else "l") + nm[1:]
    return None


def build_bvh_with_tri(verts, tris):
    """Build a BVH nearest-surface query returning ``(points, normals, tri_indices)``."""
    from .bvh_nearest import try_native_bvh_nearest
    if (native := try_native_bvh_nearest(verts, tris, with_tri=True)) is not None:
        return native
    bvh = BVHTree.FromPolygons(
        [Vector(tuple(map(float, p))) for p in verts],
        [tuple(map(int, t)) for t in tris],
        all_triangles=True,
    )
    find = bvh.find_nearest

    def _query(pts):
        arr = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
        n = len(arr)
        out_p, out_n = np.empty((n, 3), dtype=np.float64), np.empty((n, 3), dtype=np.float64)
        out_t = np.full(n, -1, dtype=np.int64)
        for i, pt in enumerate(arr):
            loc, nrm, idx, _d = find(Vector((float(pt[0]), float(pt[1]), float(pt[2]))))
            if loc is None:
                out_p[i], out_n[i] = pt, (0.0, 0.0, 1.0)
            else:
                out_p[i], nl = (loc.x, loc.y, loc.z), nrm.length
                out_n[i] = (nrm.x / nl, nrm.y / nl, nrm.z / nl) if nl > 1e-8 else (0.0, 0.0, 1.0)
                out_t[i] = int(idx)
        return out_p, out_n, out_t

    return _query


def make_kdtree_query(pts):
    """Build a balanced Blender ``KDTree`` k-NN query returning ``(indices, distances)``."""
    pts = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
    kd = KDTree(len(pts))
    for i, p in enumerate(pts):
        kd.insert(Vector((float(p[0]), float(p[1]), float(p[2]))), i)
    kd.balance()

    def _query(q_pts, k=4):
        arr = np.asarray(q_pts, dtype=np.float64).reshape(-1, 3)
        kk = max(1, min(int(k), len(pts)))
        idx = np.zeros((len(arr), kk), dtype=np.int64)
        dist = np.zeros((len(arr), kk), dtype=np.float64)
        for i, p in enumerate(arr):
            found = kd.find_n(Vector((float(p[0]), float(p[1]), float(p[2]))), kk)
            for j, (_co, fidx, fdist) in enumerate(found):
                idx[i, j], dist[i, j] = int(fidx), float(fdist)
        return idx, dist

    return _query


def collect_auto_joints(tgt_verts, tgt_tris, tgt_edges, tgt_lm, *, include_fingers=True, frame=None, override_tips=None):
    """Build ``{joint_name: [x,y,z]}`` in ``tgt_verts`` space (or world space when ``frame`` is supplied)."""
    pts, lm_pts = {}, tgt_lm.get("points") or {}
    for k in BODY_JOINT_NAMES:
        if k in lm_pts:
            pts[k] = np.asarray(lm_pts[k], dtype=np.float64)
    if "PELVIS" not in pts:
        if "HIP_L" in lm_pts and "HIP_R" in lm_pts:
            pts["PELVIS"] = 0.5 * (np.asarray(lm_pts["HIP_L"], dtype=np.float64) + np.asarray(lm_pts["HIP_R"], dtype=np.float64))
        elif "GROIN" in lm_pts:
            g = np.asarray(lm_pts["GROIN"], dtype=np.float64).copy()
            g[2] += 0.04 * max(float(np.ptp(tgt_verts[:, 2])), 0.1)
            pts["PELVIS"] = g
    for dst_k, ka, kb in (("WAIST", "WAIST_L", "WAIST_R"), ("CHEST", "CHEST_L", "CHEST_R")):
        if dst_k not in pts and ka in lm_pts and kb in lm_pts:
            pts[dst_k] = 0.5 * (np.asarray(lm_pts[ka], dtype=np.float64) + np.asarray(lm_pts[kb], dtype=np.float64))
    if "HEAD_TOP" not in pts and len(tgt_verts):
        pts["HEAD_TOP"] = np.asarray(tgt_verts[int(np.argmax(tgt_verts[:, 2]))], dtype=np.float64)

    digits = geom_mod.detect_hand_digits(
        tgt_verts, tgt_edges, tgt_lm, override_tips=override_tips,
    ) if include_fingers else {
        "points": {}, "sources": {}, "digit_ids": np.zeros(len(tgt_verts), dtype=np.int8), "isolated_sides": set(),
    }
    if include_fingers:
        for k in FINGER_JOINT_NAMES:
            if k in digits["points"]:
                pts[k] = np.asarray(digits["points"][k], dtype=np.float64)

    out = {}
    for k, vec in pts.items():
        wvec = geom_mod.from_canonical(vec, frame) if frame is not None else vec
        out[k] = [round(float(c), 5) for c in np.asarray(wvec, dtype=np.float64).reshape(3)]
    return out, digits


def collect_armature_arrays(arm_obj, *, frame=None):
    """Extract ordered bones, parent indices, L/R symmetry pairs, and world endpoints/Z-axes."""
    bones = list(arm_obj.data.bones)
    names = [b.name for b in bones]
    idx_by = {n: i for i, n in enumerate(names)}
    order = sorted(range(len(bones)), key=lambda i: (len(bones[i].parent_recursive), i))
    parent_idx = [idx_by.get(b.parent.name, -1) if b.parent is not None else -1 for b in bones]
    mw = arm_obj.matrix_world
    oh = np.array([tuple(mw @ b.head_local) for b in bones], dtype=np.float64) if bones else np.zeros((0, 3))
    ot = np.array([tuple(mw @ b.tail_local) for b in bones], dtype=np.float64) if bones else np.zeros((0, 3))
    z_unit = Vector((0.0, 0.0, 1.0))
    mw3 = mw.to_3x3()
    oz_w = np.array(
        [tuple((mw3 @ (b.matrix_local.to_3x3() @ z_unit)).normalized()) for b in bones], dtype=np.float64,
    ) if bones else np.zeros((0, 3))

    sym_pairs, paired = [], set()
    for i, name in enumerate(names):
        if i in paired:
            continue
        opp = mirror_bone_name(name)
        if opp and opp != name and opp in idx_by and idx_by[opp] not in paired:
            j = idx_by[opp]
            sym_pairs.append((i, j))
            paired.add(i)
            paired.add(j)

    if len(bones) and frame is not None:
        hc = geom_mod.to_canonical(oh, frame)
        tc = geom_mod.to_canonical(ot, frame)
        span = max(float(np.ptp(hc[:, 2])) if len(hc) > 1 else 1.0, 0.25)
        tol = 0.025 * span
        for i in range(len(bones)):
            if i in paired or abs(float(hc[i, 0])) <= 0.02 * span:
                continue
            mh = np.array([-hc[i, 0], hc[i, 1], hc[i, 2]])
            mt = np.array([-tc[i, 0], tc[i, 1], tc[i, 2]])
            best_j, best_e = -1, tol
            for j in range(i + 1, len(bones)):
                if j in paired:
                    continue
                err = max(float(np.linalg.norm(hc[j] - mh)), float(np.linalg.norm(tc[j] - mt)))
                if err < best_e:
                    best_e, best_j = err, j
            if best_j >= 0:
                sym_pairs.append((i, best_j))
                paired.add(i)
                paired.add(best_j)
    return bones, names, order, parent_idx, sym_pairs, oh, ot, oz_w


def _collect_referenced_bones(donor_arm, donor_mesh):
    refs = set()
    if getattr(donor_arm, "pose", None) is not None:
        for pb in donor_arm.pose.bones:
            for con in pb.constraints:
                for attr in ("subtarget", "pole_subtarget", "space_subtarget"):
                    val = str(getattr(con, attr, "") or "")
                    if val:
                        refs.add(val)
                if getattr(con, "type", "") == "ARMATURE":
                    for ct in getattr(con, "targets", ()):
                        st = str(getattr(ct, "subtarget", "") or "")
                        if st:
                            refs.add(st)
    for owner in (donor_arm, donor_arm.data, getattr(getattr(donor_mesh, "data", None), "shape_keys", None)):
        anim = getattr(owner, "animation_data", None)
        if anim is None or not getattr(anim, "drivers", None):
            continue
        for fc in anim.drivers:
            for v in fc.driver.variables:
                for t in v.targets:
                    bt = str(getattr(t, "bone_target", "") or "")
                    if bt:
                        refs.add(bt)
    return refs


def refresh_rest_constraints(arm_obj):
    """Reset ``STRETCH_TO``, ``LIMIT_DISTANCE``, and ``CHILD_OF`` inverses after editing rest bones."""
    if getattr(arm_obj, "pose", None) is None:
        return
    for pb in arm_obj.pose.bones:
        for con in pb.constraints:
            ctype = getattr(con, "type", "")
            if ctype == "STRETCH_TO":
                con.rest_length = 0.0
            elif ctype == "LIMIT_DISTANCE":
                con.distance = 0.0
            elif ctype == "CHILD_OF" and getattr(con, "target", None) is not None:
                tgt = con.target
                st = str(getattr(con, "subtarget", "") or "")
                try:
                    if st and tgt.type == "ARMATURE" and st in tgt.data.bones:
                        t_mat = tgt.matrix_world @ tgt.data.bones[st].matrix_local
                    else:
                        t_mat = tgt.matrix_world
                    con.inverse_matrix = t_mat.inverted()
                except (ValueError, ZeroDivisionError, AttributeError):
                    pass


def apply_bone_endpoints(
    arm_obj, nh, nt, names, order, *, target_z_w=None, roll_rots=None, orig_z_w=None,
    bone_metric_scale=1.0, stage_context=None, save_backup_key=None, save_backup_extra=None,
):
    """Apply target world head/tail/roll onto ``arm_obj`` edit bones and refresh dependent constraints."""
    inv_mw = arm_obj.matrix_world.inverted()
    inv_mw3 = np.array(inv_mw.to_3x3(), dtype=np.float64)
    ms = float(bone_metric_scale)
    ctx = action_edit_context._edit_override(stage_context, arm_obj) if stage_context is not None else rig_edit.edit_bones(arm_obj)
    with ctx:
        ebones = arm_obj.data.edit_bones
        if save_backup_key:
            bones_snap = {eb.name: [list(eb.head), list(eb.tail), float(eb.roll)] for eb in ebones}
            payload = {"version": 2, "bones": bones_snap, **(save_backup_extra or {})} if save_backup_extra else bones_snap
            arm_obj.data[save_backup_key] = json.dumps(payload)
        for i in order:
            eb = ebones.get(names[i])
            if eb is None:
                continue
            h_l, t_l = inv_mw @ Vector(tuple(map(float, nh[i]))), inv_mw @ Vector(tuple(map(float, nt[i])))
            if eb.use_connect and eb.parent is not None:
                eb.tail = t_l
                if (eb.tail - eb.head).length < 1e-3:
                    dv = t_l - h_l
                    eb.tail = eb.head + (dv.normalized() if dv.length > 1e-6 else Vector((0.0, 0.0, 1.0))) * 1e-3
            else:
                eb.head, eb.tail = h_l, t_l
                if (eb.tail - eb.head).length < 1e-3:
                    eb.tail = eb.head + Vector((0.0, 0.0, 1e-3))
            if abs(ms - 1.0) > 1e-4:
                eb.head_radius = max(1e-4, float(eb.head_radius) * ms)
                eb.tail_radius = max(1e-4, float(eb.tail_radius) * ms)
                eb.envelope_distance = max(1e-4, float(eb.envelope_distance) * ms)
                eb.bbone_x = max(1e-4, float(eb.bbone_x) * ms)
                eb.bbone_z = max(1e-4, float(eb.bbone_z) * ms)
            z_vec = None
            if target_z_w is not None:
                z_vec = inv_mw3 @ np.asarray(target_z_w[i], dtype=np.float64)
            elif roll_rots is not None and orig_z_w is not None:
                z_vec = inv_mw3 @ (roll_rots[i] @ orig_z_w[i])
            if z_vec is not None and np.all(np.isfinite(z_vec)) and float(np.linalg.norm(z_vec)) > 1e-6:
                eb.align_roll(Vector(tuple(map(float, z_vec))))
    if getattr(arm_obj, "pose", None) is not None and abs(ms - 1.0) > 1e-4:
        for pb in arm_obj.pose.bones:
            if getattr(pb, "custom_shape", None) is not None:
                cs = pb.custom_shape_scale_xyz
                pb.custom_shape_scale_xyz = (cs[0] * ms, cs[1] * ms, cs[2] * ms)
    refresh_rest_constraints(arm_obj)


def clone_armature(
    donor_arm, donor_mesh, target_obj, collection, target_origin, *,
    rig_name=None, transfer_helpers=True, stage_context=None,
):
    """Clone ``donor_arm`` cleanly at ``target_origin``, resetting pose/drivers and safely stripping helpers."""
    base_name = (rig_name or "").strip() or (conform_ops.clean_name(target_obj.name) + "_Rig")
    arm_data = donor_arm.data.copy()
    arm_data.name = base_name
    arm_data.animation_data_clear()
    arm_data.pose_position = "POSE"
    cloned = donor_arm.copy()
    cloned.name = base_name
    cloned.data = arm_data
    cloned.animation_data_clear()
    cloned.parent = None
    cloned.parent_type = "OBJECT"
    cloned.parent_bone = ""
    cloned.delta_location = (0.0, 0.0, 0.0)
    cloned.delta_rotation_euler = (0.0, 0.0, 0.0)
    cloned.delta_rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    cloned.delta_scale = (1.0, 1.0, 1.0)
    cloned.matrix_world = Matrix.Translation(Vector(tuple(map(float, target_origin))))
    if getattr(cloned, "pose", None) is not None:
        for pb in cloned.pose.bones:
            pb.location = (0.0, 0.0, 0.0)
            pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            pb.rotation_euler = (0.0, 0.0, 0.0)
            pb.rotation_axis_angle = (0.0, 0.0, 1.0, 0.0)
            pb.scale = (1.0, 1.0, 1.0)
    if stage_context is not None:
        stage_context.track_id(arm_data)
        stage_context.track_id(cloned)
    collection.objects.link(cloned)

    removed_weight_merge = {}
    if not transfer_helpers:
        ref_bones = _collect_referenced_bones(donor_arm, donor_mesh)
        ctx = action_edit_context._edit_override(stage_context, cloned) if stage_context is not None else rig_edit.edit_bones(cloned)
        with ctx:
            ebones = cloned.data.edit_bones
            to_remove = [
                eb.name for eb in ebones
                if HELPER_BONE_RE.search(eb.name) and not eb.children and eb.name not in ref_bones
            ]
            rm_set = set(to_remove)
            for bname in to_remove:
                eb = ebones.get(bname)
                if eb is None:
                    continue
                if eb.use_deform:
                    anc = eb.parent
                    while anc is not None and (anc.name in rm_set or not anc.use_deform):
                        anc = anc.parent
                    if anc is not None:
                        removed_weight_merge[bname] = anc.name
                ebones.remove(eb)
    return cloned, removed_weight_merge


def protect_external_and_root_bones(names, bones, oh_c, ot_c, nh_c, nt_c, dv_c, tv_c, d_kd):
    """Keep ground root bones grounded and map far-outside control/IK-pole bones via global similarity."""
    if not len(names):
        return nh_c, nt_c
    d_span = max(float(np.ptp(dv_c[:, 2])), 0.2)
    t_span = max(float(np.ptp(tv_c[:, 2])), 0.2)
    s_glob = t_span / d_span
    d_zmin, t_zmin = float(dv_c[:, 2].min()), float(tv_c[:, 2].min())
    mids = 0.5 * (oh_c + ot_c)
    _idx, dists = d_kd(mids, k=1)
    d_min = dists[:, 0]
    nh_out, nt_out = nh_c.copy(), nt_c.copy()
    for i, bname in enumerate(names):
        if _ROOT_BONE_RE.match(bname) and float(oh_c[i, 2]) <= d_zmin + 0.08 * d_span:
            blen = max(float(np.linalg.norm(ot_c[i] - oh_c[i])), 1e-3) * s_glob
            bdir = ot_c[i] - oh_c[i]
            bn = float(np.linalg.norm(bdir))
            bdir = (bdir / bn) if bn > 1e-6 else np.array([0.0, 1.0, 0.0])
            nh_out[i] = np.array([0.0, 0.0, t_zmin + (oh_c[i, 2] - d_zmin) * s_glob])
            nt_out[i] = nh_out[i] + bdir * blen
        elif (not bones[i].use_deform) and float(d_min[i]) > 0.18 * d_span:
            nh_out[i] = np.array([oh_c[i, 0] * s_glob, oh_c[i, 1] * s_glob, t_zmin + (oh_c[i, 2] - d_zmin) * s_glob])
            nt_out[i] = np.array([ot_c[i, 0] * s_glob, ot_c[i, 1] * s_glob, t_zmin + (ot_c[i, 2] - d_zmin) * s_glob])
    return nh_out, nt_out


def transfer_shape_keys(
    donor_mesh, donor_arm, target_obj, cloned_arm, dv, wrapped_dv, dt, donor_edges, tv, tgt_edges,
    hit_tris, hit_pts, conf_mask, tgt_lm_c, tgt_parts, tgt_digits, *, include_fingers=True,
    driver_policy="CONVERT_NATIVE", scale_ratio=1.0, stage_context=None,
):
    """Transfer chunked, relative_key-aware corrective shape keys + native drivers + RBF metadata."""
    drv_rep = {"drivers_rebound": 0, "drivers_converted": 0, "skipped_scripted_drivers": []}
    src_sk = getattr(donor_mesh.data, "shape_keys", None)
    if src_sk is None or len(src_sk.key_blocks) <= 1:
        return [], [], drv_rep, 0
    kbs = [kb for kb in src_sk.key_blocks[1:] if kb.name not in _INTERNAL_KEYS]
    if not kbs:
        return [], [], drv_rep, 0
    if len(kbs) > MAX_SHAPE_KEYS:
        raise OverflowError(f"Donor shape key count {len(kbs)} exceeds limit {MAX_SHAPE_KEYS}")
    n_d, n_t = len(dv), len(tv)
    mw_d = np.array(donor_mesh.matrix_world, dtype=np.float64)
    buf = np.empty(n_d * 3, dtype=np.float32)
    basis_kb = src_sk.key_blocks[0]
    rel_cache = {}

    def _rel_world(kb):
        rk = kb.relative_key or basis_kb
        if rk.name not in rel_cache:
            rk.data.foreach_get("co", buf)
            rel_cache[rk.name] = buf.reshape(n_d, 3).astype(np.float64) @ mw_d[:3, :3].T + mw_d[:3, 3]
        return rel_cache[rk.name]

    inv_t = np.array(target_obj.matrix_world.inverted(), dtype=np.float64)
    mw_t = np.array(target_obj.matrix_world, dtype=np.float64)
    keys_transferred, key_max_mms, key_name_map = [], [], {}
    tgt_basis_w = None

    for c0 in range(0, len(kbs), _KEY_CHUNK):
        chunk = kbs[c0:c0 + _KEY_CHUNK]
        stack_w = np.empty((len(chunk), n_d, 3), dtype=np.float64)
        base_w = np.empty((len(chunk), n_d, 3), dtype=np.float64)
        for i, kb in enumerate(chunk):
            kb.data.foreach_get("co", buf)
            stack_w[i] = buf.reshape(n_d, 3).astype(np.float64) @ mw_d[:3, :3].T + mw_d[:3, 3]
            base_w[i] = _rel_world(kb)
        tgt_deltas, kept_idx, chunk_mms = skin_mod.transfer_corrective_deltas_cross_topo(
            dv, wrapped_dv, dt, donor_edges, stack_w, tv, tgt_edges, hit_tris, hit_pts, conf_mask,
            tgt_parts=tgt_parts, tgt_digits=tgt_digits["digit_ids"] if include_fingers else None,
            tgt_lm=tgt_lm_c, donor_base_coords=base_w,
        )
        if not kept_idx:
            continue
        if target_obj.data.shape_keys is None:
            target_obj.shape_key_add(name="Basis", from_mix=False)
        if stage_context is not None and getattr(target_obj.data, "shape_keys", None) is not None:
            stage_context.track_id(target_obj.data.shape_keys)
        if tgt_basis_w is None:
            tbuf = np.empty(n_t * 3, dtype=np.float32)
            target_obj.data.shape_keys.key_blocks[0].data.foreach_get("co", tbuf)
            tgt_basis_w = tbuf.reshape(n_t, 3).astype(np.float64) @ mw_t[:3, :3].T + mw_t[:3, 3]
        for out_i, src_i in enumerate(kept_idx):
            src_kb = chunk[src_i]
            dst_name = backup_mod.unique_shape_key_name(target_obj, src_kb.name)
            kb_dst = target_obj.shape_key_add(name=dst_name, from_mix=False)
            kb_dst.value = 0.0
            kb_dst.slider_min, kb_dst.slider_max = src_kb.slider_min, src_kb.slider_max
            coords_l = (tgt_basis_w + tgt_deltas[out_i]) @ inv_t[:3, :3].T + inv_t[:3, 3]
            kb_dst.data.foreach_set("co", coords_l.astype(np.float32).ravel())
            keys_transferred.append(dst_name)
            key_max_mms.append(float(chunk_mms[out_i]))
            key_name_map[src_kb.name] = dst_name

    if not keys_transferred:
        return [], [], drv_rep, 0
    target_obj.data.update()
    drv_rep = drv_mod.clone_and_retarget_shape_key_drivers(
        donor_mesh, target_obj, donor_arm, cloned_arm, keys_transferred,
        driver_policy=driver_policy, scale_ratio=scale_ratio, key_name_map=key_name_map,
    )
    rbf_count = drv_mod.clone_rbf_metadata(
        donor_mesh, target_obj, cloned_arm, keys_transferred,
        defer_handler=(stage_context is not None), key_name_map=key_name_map,
    )
    if stage_context is not None and rbf_count > 0:
        stage_context.extras["v250_rbf_runtime_handler"] = True
    return keys_transferred, key_max_mms, drv_rep, rbf_count
