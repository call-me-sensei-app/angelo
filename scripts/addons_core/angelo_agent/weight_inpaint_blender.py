# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reusable PreparedSource, read-only target snapshotting, and atomic Blender weight commit.

Never mutates target vertex coordinates, shape keys, modifiers (except approved Armature binding),
locked vertex groups, garment-only deform bones, or utility/mask groups. Validates and solves ALL
targets in memory before writing a single Blender vertex group.
"""

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .cloth_body_eval import (
    eval_body_rest_world,
    find_body_armature,
    mesh_world_arrays_fast,
)
from .cloth_geodesic_weights import PART_ARM_L, PART_ARM_R, classify_garment_parts_geodesic
from .cloth_refit_rigid import classify_garment_region
from .cloth_refit_state import check_invertible_matrix, check_mesh_finite_coords
from .cloth_weight_sampling import bone_chain_sets, classify_body_verts, is_utility_group
from .display_text import Text
from .ui_text import n_
from .weight_inpaint_core import transfer_weights_inpaint_arrays
from .weight_inpaint_spec import (
    MAX_INPAINT_BONES,
    MAX_INPAINT_SOURCE_VERTS,
    MAX_INPAINT_VERTS,
    check_transfer_memory_budget,
    coerce_transfer_options,
)
from .weight_inpaint_transaction import (
    commit_target_weights,
    journal_target_state,
    record_last_transfer_receipt,
    restore_target_state,
)


def check_obj_writable(obj, *, allow_weight_paint=True):
    if obj is None or obj.type != "MESH":
        raise ValueError(Text(n_("'{name}' must be a mesh object"), name=getattr(obj, "name", "")))
    mode = getattr(obj, "mode", "OBJECT")
    allowed = ("OBJECT", "WEIGHT_PAINT") if allow_weight_paint else ("OBJECT",)
    if mode not in allowed or getattr(obj.data, "is_editmode", False):
        raise ValueError(Text(n_("Leave Edit Mode on '{name}' first"), name=obj.name))
    for blk in (obj, obj.data, getattr(obj.data, "shape_keys", None)):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise ValueError(Text(n_("'{name}' comes from a linked or library-overridden datablock: make it local first"), name=obj.name))


def check_obj_readable(obj):
    if obj is None or obj.type != "MESH":
        raise ValueError(Text(n_("'{name}' must be a mesh object"), name=getattr(obj, "name", "")))
    if getattr(obj.data, "is_editmode", False):
        raise ValueError(Text(n_("Leave Edit Mode on '{name}' first"), name=obj.name))


def _extract_source_deform_weights(source_obj, armature_obj):
    deform_names = (
        {b.name for b in armature_obj.data.bones if b.use_deform}
        if (armature_obj is not None and armature_obj.type == "ARMATURE")
        else None
    )
    src_groups = [
        vg for vg in source_obj.vertex_groups
        if not is_utility_group(vg.name) and (deform_names is None or vg.name in deform_names)
    ]
    n_v, n_b = len(source_obj.data.vertices), len(src_groups)
    if n_b > MAX_INPAINT_BONES:
        raise OverflowError(f"Source deform bone count {n_b} exceeds limit {MAX_INPAINT_BONES}")
    if n_v == 0 or n_b == 0:
        return [], np.zeros((n_v, 0), dtype=np.float64)
    check_transfer_memory_budget(n_v, 0, n_b)
    names = [vg.name for vg in src_groups]
    w = np.zeros((n_v, n_b), dtype=np.float64)
    col_of = {vg.index: col for col, vg in enumerate(src_groups)}
    for v in source_obj.data.vertices:
        vi = v.index
        for g in v.groups:
            c = col_of.get(g.group)
            if c is not None and g.weight > 1e-6:
                w[vi, c] = float(g.weight)
    # Compact away completely empty source bone groups so they never steal target garment-only bones or RAM.
    active_cols = np.flatnonzero(np.any(w > 1e-6, axis=0))
    if len(active_cols) < n_b:
        names = [names[int(c)] for c in active_cols]
        w = np.ascontiguousarray(w[:, active_cols], dtype=np.float64)
    return names, w


def _read_vertex_group_array(obj, group_name):
    if not group_name:
        return None
    vg = obj.vertex_groups.get(group_name)
    if vg is None:
        raise ValueError(Text(n_("Vertex group '{group}' was not found on '{name}'"), group=group_name, name=obj.name))
    n = len(obj.data.vertices)
    out = np.zeros(n, dtype=np.float64)
    idx = vg.index
    for v in obj.data.vertices:
        for g in v.groups:
            if g.group == idx:
                out[v.index] = float(g.weight)
                break
    return out


class PreparedSource:
    """Reusable source mesh geometry, deform weights, BVH & humanoid frame (built ONCE for N targets)."""

    def __init__(self, source_obj, armature_obj=None):
        check_obj_readable(source_obj)
        if len(source_obj.data.vertices) > MAX_INPAINT_SOURCE_VERTS:
            raise OverflowError(f"Source mesh exceeds {MAX_INPAINT_SOURCE_VERTS} vertex limit")
        if len(source_obj.data.vertices) < 3 or len(source_obj.data.polygons) == 0:
            raise ValueError(Text(n_("Source mesh '{name}' must contain valid faces"), name=source_obj.name))
        check_mesh_finite_coords(source_obj.data, source_obj.name)
        check_invertible_matrix(source_obj.matrix_world, source_obj.name)

        self.source_obj = source_obj
        self.armature_obj = armature_obj or find_body_armature(source_obj)
        self.bone_names, self.weights = _extract_source_deform_weights(source_obj, self.armature_obj)
        if not self.bone_names or float(np.max(self.weights)) <= 1e-6:
            raise ValueError(Text(n_("Source mesh '{name}' has no skin weights to transfer"), name=source_obj.name))

        s_world, _s_edges, s_tris, _src_kind = eval_body_rest_world(source_obj)
        if len(s_world) != len(source_obj.data.vertices):
            s_world, _s_edges, s_tris = mesh_world_arrays_fast(source_obj)
        if len(s_tris) == 0:
            raise ValueError(Text(n_("Source mesh '{name}' has no triangles"), name=source_obj.name))
        self.verts = np.ascontiguousarray(s_world, dtype=np.float64)
        self.tris = np.ascontiguousarray(s_tris, dtype=np.int32)
        self._vecs = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in self.verts]
        self._tris_list = [tuple(int(x) for x in t) for t in self.tris]
        self._full_bvh = BVHTree.FromPolygons(self._vecs, self._tris_list, all_triangles=True)
        self._part_bvhs = {}

        self.constructive_modifiers = [
            m.type for m in source_obj.modifiers
            if m.show_viewport and m.type in ("MIRROR", "SUBSURF", "ARRAY", "SOLIDIFY")
        ]
        self.body_frame, self.chains, self.bones_info = bone_chain_sets(self.armature_obj, self.bone_names, self.verts)
        self.has_humanoid_anatomy = bool(
            self.body_frame is not None
            and self.chains
            and (
                self.chains.get("arm_l") or self.chains.get("arm_r")
                or self.chains.get("leg_l") or self.chains.get("leg_r")
            )
        )
        if self.has_humanoid_anatomy:
            k_cap = min(8, len(self.bone_names))
            b_idx = np.full((len(self.verts), k_cap), -1, dtype=np.int32)
            b_val = np.zeros((len(self.verts), k_cap), dtype=np.float32)
            for vi in range(len(self.verts)):
                nz = np.flatnonzero(self.weights[vi] > 1e-6)
                if len(nz):
                    ord_c = nz[np.argsort(-self.weights[vi, nz])[:k_cap]]
                    b_idx[vi, :len(ord_c)] = ord_c
                    b_val[vi, :len(ord_c)] = self.weights[vi, ord_c]
            self.src_parts = classify_body_verts(b_idx, b_val, self.chains)
        else:
            self.src_parts = None

    def _get_part_bvh(self, part_id, drop_arm=False):
        from .cloth_geodesic_weights import compatible_body_tag

        key = (int(part_id), bool(drop_arm))
        cached = self._part_bvhs.get(key)
        if cached is not None:
            return cached
        ok_v = np.array(
            [
                compatible_body_tag(int(part_id), int(self.src_parts[i]))
                and ((not drop_arm) or int(self.src_parts[i]) not in (1, 2))
                for i in range(len(self.verts))
            ],
            dtype=bool,
        )
        t_keep = np.flatnonzero(ok_v[self.tris[:, 0]] & ok_v[self.tris[:, 1]] & ok_v[self.tris[:, 2]])
        if len(t_keep) == 0:
            entry = (self._full_bvh, None)
        else:
            sub_tris = [self._tris_list[int(ti)] for ti in t_keep]
            entry = (BVHTree.FromPolygons(self._vecs, sub_tris, all_triangles=True), t_keep.astype(np.int32))
        self._part_bvhs[key] = entry
        return entry

    def query_target_hits(self, tgt_verts, tgt_parts=None, *, drop_arm=False):
        """Find closest triangle index, point, and unit normal on source for each target vertex."""
        n = len(tgt_verts)
        hit_tri = np.full(n, -1, dtype=np.int32)
        hit_pt = np.zeros((n, 3), dtype=np.float64)
        hit_nrm = np.zeros((n, 3), dtype=np.float64)
        use_parts = bool(self.has_humanoid_anatomy and tgt_parts is not None and len(tgt_parts) == n)

        if not use_parts:
            bvh = self._full_bvh
            for i in range(n):
                p = Vector((float(tgt_verts[i, 0]), float(tgt_verts[i, 1]), float(tgt_verts[i, 2])))
                loc, nrm, tidx, _d = bvh.find_nearest(p)
                if loc is not None and tidx is not None:
                    hit_tri[i] = int(tidx)
                    hit_pt[i] = (loc.x, loc.y, loc.z)
                    nl = nrm.normalized() if nrm.length > 1e-8 else Vector((0.0, 0.0, 1.0))
                    hit_nrm[i] = (nl.x, nl.y, nl.z)
            return hit_tri, hit_pt, hit_nrm

        for pid in np.unique(tgt_parts):
            rows = np.flatnonzero(tgt_parts == pid)
            bvh, remap = self._get_part_bvh(int(pid), drop_arm=drop_arm)
            for i in rows:
                p = Vector((float(tgt_verts[i, 0]), float(tgt_verts[i, 1]), float(tgt_verts[i, 2])))
                loc, nrm, tidx, _d = bvh.find_nearest(p)
                if loc is not None and tidx is not None:
                    hit_tri[i] = int(remap[tidx]) if remap is not None else int(tidx)
                    hit_pt[i] = (loc.x, loc.y, loc.z)
                    nl = nrm.normalized() if nrm.length > 1e-8 else Vector((0.0, 0.0, 1.0))
                    hit_nrm[i] = (nl.x, nl.y, nl.z)
        return hit_tri, hit_pt, hit_nrm


def _snapshot_target(target_obj, prepared_source, opts, *, target_world_co=None, pin_groups=()):
    check_obj_writable(target_obj)
    n_t = len(target_obj.data.vertices)
    if n_t > MAX_INPAINT_VERTS:
        raise OverflowError(f"Target '{target_obj.name}' exceeds {MAX_INPAINT_VERTS} vertex limit")
    if n_t < 3:
        raise ValueError(Text(n_("Target mesh '{name}' must contain at least 3 vertices"), name=target_obj.name))
    check_mesh_finite_coords(target_obj.data, target_obj.name)
    check_invertible_matrix(target_obj.matrix_world, target_obj.name)
    check_transfer_memory_budget(len(prepared_source.verts), n_t, len(prepared_source.bone_names))

    # Refuse overwriting an active non-destructive Skin Weight Layer stack silently (Astra P0-10).
    raw_layers = target_obj.get("angelo_skin_layers_v1")
    if raw_layers:
        try:
            import json as _json
            parsed_l = _json.loads(raw_layers) if isinstance(raw_layers, str) else {}
            if isinstance(parsed_l, dict) and len(parsed_l.get("layers") or ()) > 0:
                raise ValueError(Text(
                    n_("Target '{name}' has active Skin Weight Layers: bake or clear layers before transferring weights"),
                    name=target_obj.name,
                ))
        except ValueError:
            raise
        except Exception:
            pass

    if target_world_co is not None:
        t_world, t_edges, t_tris = mesh_world_arrays_fast(target_obj)
        arr_co = np.asarray(target_world_co, dtype=np.float64).reshape(-1, 3)
        if len(arr_co) != n_t:
            raise ValueError(f"target_world_co length ({len(arr_co)}) does not match '{target_obj.name}' vertices ({n_t})")
        t_world = arr_co
    else:
        # Evaluate active target shape keys (e.g. refit/morph keys) so transfer matches visible rest surface (Neon P0-5).
        t_world, t_edges, t_tris, _t_src = eval_body_rest_world(target_obj)

    t_mask = _read_vertex_group_array(target_obj, opts.transfer_mask)
    if t_mask is not None and opts.invert_transfer_mask:
        t_mask = np.clip(1.0 - t_mask, 0.0, 1.0)
    i_mask = _read_vertex_group_array(target_obj, opts.inpaint_mask)
    if i_mask is not None and opts.invert_inpaint_mask:
        i_mask = np.clip(1.0 - i_mask, 0.0, 1.0)

    src_col = {nm: i for i, nm in enumerate(prepared_source.bone_names)}
    tgt_arm = find_body_armature(target_obj)
    if (
        opts.bind_armature == "AUTO"
        and tgt_arm is not None
        and prepared_source.armature_obj is not None
        and tgt_arm != prepared_source.armature_obj
    ):
        raise ValueError(Text(
            n_("Target '{name}' is already bound to armature '{tgt_arm}', which differs from source armature '{src_arm}'; use Match Source or Weights Only"),
            name=target_obj.name, tgt_arm=tgt_arm.name, src_arm=prepared_source.armature_obj.name,
        ))
    is_full_tmask = (t_mask is None) or bool(np.all(t_mask >= 1.0 - 1e-6))
    if opts.bind_armature == "MATCH_SOURCE" and prepared_source.armature_obj is not None:
        eff_arm = prepared_source.armature_obj
    elif opts.bind_armature == "AUTO" and is_full_tmask and (tgt_arm is None or tgt_arm == prepared_source.armature_obj):
        eff_arm = prepared_source.armature_obj or tgt_arm
    else:
        eff_arm = tgt_arm or prepared_source.armature_obj
    all_deform = (
        {b.name for b in eff_arm.data.bones if b.use_deform}
        if (eff_arm is not None and eff_arm.type == "ARMATURE")
        else set(src_col)
    )
    pin_set = set(pin_groups or ())
    mask_names = {nm for nm in (opts.transfer_mask, opts.inpaint_mask) if nm}
    for mn in mask_names:
        if mn in src_col or mn in all_deform:
            raise ValueError(Text(n_("Mask group '{group}' collides with a deform bone group"), group=mn))

    protected_indices = set()
    editable_idx_to_col = {}
    preserved_group_names = []
    for vg in target_obj.vertex_groups:
        if is_utility_group(vg.name) or vg.name in mask_names:
            continue
        is_locked = bool(getattr(vg, "lock_weight", False))
        if is_locked or vg.name in pin_set:
            if vg.name in all_deform or vg.name in src_col:
                protected_indices.add(vg.index)
                preserved_group_names.append(vg.name)
        elif vg.name in src_col:
            editable_idx_to_col[vg.index] = src_col[vg.name]
        elif vg.name in all_deform:
            protected_indices.add(vg.index)
            preserved_group_names.append(vg.name)
    protected_set = set(preserved_group_names)
    edit_col_mask = np.array(
        [(bn not in protected_set and bn not in mask_names) for bn in prepared_source.bone_names],
        dtype=bool,
    )

    nb = len(prepared_source.bone_names)
    old_edit = np.zeros((n_t, nb), dtype=np.float64)
    prot_sum = np.zeros(n_t, dtype=np.float64)
    prot_slots = np.zeros(n_t, dtype=np.int32)
    for v in target_obj.data.vertices:
        vi = v.index
        for g in v.groups:
            if g.weight <= 0.0:
                continue
            if g.group in protected_indices:
                prot_sum[vi] += float(g.weight)
                prot_slots[vi] += 1
            elif g.group in editable_idx_to_col and g.weight > 1e-6:
                old_edit[vi, editable_idx_to_col[g.group]] = float(g.weight)

    tgt_parts, is_lower, is_sleeveless = None, False, False
    if opts.anatomy_guard != "OFF" and prepared_source.has_humanoid_anatomy:
        bf = prepared_source.body_frame
        orient = getattr(bf, "orient", None)
        canon = orient.to_canonical(t_world) if (orient is not None and not orient.is_canonical) else t_world
        _, _, tr_rx, _ = bf.sample_slice(canon[:, 2])
        in_trunk_core = np.abs(canon[:, 0] - float(bf.center_x)) < np.maximum(tr_rx * 0.90, float(bf.shoulder_half_x) * 0.65)
        covers_trunk = int(np.count_nonzero(in_trunk_core)) >= max(3, int(0.10 * n_t))
        g_region = (classify_garment_region(canon, t_edges)["region"] if (n_t >= 4 and covers_trunk) else None)
        tgt_parts, _pd = classify_garment_parts_geodesic(
            t_world, t_edges, bf, garment_region=g_region, bones=prepared_source.bones_info,
        )
        # Use canonical Z & classified arm parts so Y-up rigs, gloves, bracers & short-sleeve tops NEVER lose arms!
        arm_v_cnt = int(np.count_nonzero((tgt_parts == PART_ARM_L) | (tgt_parts == PART_ARM_R)))
        has_arm_verts = arm_v_cnt >= min(max(4, int(0.03 * n_t)), n_t)
        max_lat_x = float(np.max(np.abs(canon[:, 0] - float(bf.center_x)))) if n_t else 0.0
        extends_to_arms = has_arm_verts or (max_lat_x > float(bf.shoulder_half_x) * 1.15)
        is_lower = (not has_arm_verts) and (
            (g_region in ("SKIRT", "PANTS")) or (float(canon[:, 2].max()) < bf.z_chest - 0.02 * bf.height)
        )
        is_sleeveless = covers_trunk and (g_region in ("TORSO_TOP", "DRESS")) and (not is_lower) and (not extends_to_arms)

    return {
        "obj": target_obj, "verts": t_world, "edges": t_edges, "tris": t_tris,
        "transfer_mask": t_mask, "inpaint_mask": i_mask,
        "old_edit": old_edit, "prot_sum": prot_sum, "prot_slots": prot_slots,
        "protected_names": protected_set, "editable_col_mask": edit_col_mask,
        "tgt_parts": tgt_parts, "is_lower": is_lower, "is_sleeveless": is_sleeveless,
    }


def run_weight_transfer_blender(
    source_obj,
    target_objs,
    *,
    armature_obj=None,
    options=None,
    prepared_source=None,
    target_world_cos=None,
    pin_groups=(),
    seam_pairs_map=None,
    cloth_mask_map=None,
    rigid_islands_map=None,
    write_diagnostic_vgroup=False,
):
    """Atomic multi-target Robust Weight Transfer (prepares & solves ALL targets before writing ANY)."""
    opts = coerce_transfer_options(options)
    targets = [t for t in (target_objs or ()) if t is not None]
    if not targets:
        raise ValueError(Text(n_("Select at least one target mesh for weight transfer")))
    if any(t == source_obj for t in targets):
        raise ValueError(Text(n_("Source and target mesh must be different objects")))

    src_data = getattr(source_obj, "data", None)
    data_owners = {}
    for o in getattr(bpy.data, "objects", ()):
        if getattr(o, "type", None) == "MESH" and o.data is not None:
            duid = int(getattr(o.data, "session_uid", id(o.data)))
            data_owners.setdefault(duid, []).append(o)
    seen_meshes = set()
    for t in targets:
        if t.type == "MESH" and t.data is not None:
            if src_data is not None and t.data == src_data:
                raise ValueError(Text(n_("Target '{name}' shares mesh data with the source mesh: make single-user first"), name=t.name))
            uid = int(getattr(t.data, "session_uid", id(t.data)))
            if uid in seen_meshes or len(data_owners.get(uid, ())) > 1:
                raise ValueError(Text(n_("Target '{name}' shares mesh data '{mesh}' with another object: make single-user first"), name=t.name, mesh=t.data.name))
            seen_meshes.add(uid)

    psrc = prepared_source if (prepared_source is not None and prepared_source.source_obj == source_obj) else PreparedSource(source_obj, armature_obj=armature_obj)

    solved_bundle = []
    for idx, tgt in enumerate(targets):
        wco = target_world_cos[idx] if (target_world_cos is not None and idx < len(target_world_cos)) else None
        spairs = seam_pairs_map.get(tgt.name) if isinstance(seam_pairs_map, dict) else None
        cmask = cloth_mask_map.get(tgt.name) if isinstance(cloth_mask_map, dict) else None
        rislands = rigid_islands_map.get(tgt.name) if isinstance(rigid_islands_map, dict) else None
        snap = _snapshot_target(tgt, psrc, opts, target_world_co=wco, pin_groups=pin_groups)
        t_mask = snap["transfer_mask"]
        if t_mask is not None and not np.any(t_mask > 0.0):
            solved_bundle.append((snap, snap["old_edit"], {
                "backend": "NONE", "vertices_total": len(snap["verts"]), "direct_samples": 0,
                "direct_ratio": 0.0, "inpainted_verts": 0, "shell_hard_ties": 0,
                "shell_soft_bridges": 0, "shell_lining_bridges": 0, "shell_detached_bridges": 0,
                "warnings": ["empty_transfer_mask"], "noop_empty_mask": True,
            }, None))
            continue
        drop_arm = bool(psrc.has_humanoid_anatomy and (snap["is_lower"] or snap["is_sleeveless"]))
        h_tri, h_pt, h_nrm = psrc.query_target_hits(snap["verts"], snap["tgt_parts"], drop_arm=drop_arm)
        final_w, diag = transfer_weights_inpaint_arrays(
            snap["verts"], snap["tris"], snap["edges"], psrc.verts, psrc.tris, psrc.weights,
            hit_tri_idx=h_tri, hit_pts=h_pt, hit_normals=h_nrm, options=opts,
            tgt_parts=snap["tgt_parts"], src_parts=psrc.src_parts, chains=psrc.chains,
            body_frame=psrc.body_frame, is_lower=snap["is_lower"], is_sleeveless=snap["is_sleeveless"],
            seam_pairs=spairs, old_editable_weights=snap["old_edit"],
            protected_weight_sum=snap["prot_sum"], protected_slot_count=snap["prot_slots"],
            editable_col_mask=snap["editable_col_mask"],
            transfer_mask=snap["transfer_mask"], inpaint_mask=snap["inpaint_mask"],
            cloth_mask=cmask, rigid_islands=rislands,
            return_diagnostics=bool(write_diagnostic_vgroup),
        )
        diag_inp = diag.pop("_diag_inpainted_mask", None)
        if psrc.constructive_modifiers:
            diag.setdefault("warnings", []).append(f"source_constructive_modifiers:{','.join(psrc.constructive_modifiers)}")  # i18n: diagnostic code
        solved_bundle.append((snap, final_w, diag, diag_inp))

    # Full transactional rollback boundary: journal & restore ONLY dirty targets that begin mutation (Astra P0-09).
    dirty_journals = []
    per_target = []
    try:
        for snap, final_w, diag, diag_inp in solved_bundle:
            if not diag.get("noop_empty_mask"):
                dirty_journals.append((snap["obj"], journal_target_state(snap["obj"])))
            c_res = commit_target_weights(
                snap, psrc, final_w, opts,
                write_diagnostic_vgroup=write_diagnostic_vgroup, diag_inpainted=diag_inp,
            )
            per_target.append({"target": snap["obj"].name, **diag, **c_res})
    except Exception as commit_err:
        rb_errors = []
        for obj_j, jrn in reversed(dirty_journals):
            try:
                restore_target_state(obj_j, jrn)
            except Exception as rb_err:
                rb_errors.append(f"{obj_j.name}: {rb_err}")
        if rb_errors:
            raise RuntimeError(
                f"Weight transfer commit failed ({commit_err}) and rollback failed on: {'; '.join(rb_errors)}"
            ) from commit_err
        raise

    eff_backend = next((r.get("backend") for r in per_target if r.get("backend") not in (None, "NONE")), "NONE")
    receipt = {
        "ok": True,
        "source": source_obj.name,
        "target_count": len(per_target),
        "inpaint_mode": opts.inpaint_mode,
        "anatomy_guard": opts.anatomy_guard,
        "backend": eff_backend,
        "total_vertices": sum(int(r.get("vertices_total", 0)) for r in per_target),
        "total_direct_samples": sum(int(r.get("direct_samples", 0)) for r in per_target),
        "total_inpainted_verts": sum(int(r.get("inpainted_verts", 0)) for r in per_target),
        "total_shell_hard_ties": sum(int(r.get("shell_hard_ties", 0)) for r in per_target),
        "total_shell_soft_bridges": sum(int(r.get("shell_soft_bridges", 0)) for r in per_target),
        "total_shell_lining_bridges": sum(int(r.get("shell_lining_bridges", 0)) for r in per_target),
        "total_shell_detached_bridges": sum(int(r.get("shell_detached_bridges", 0)) for r in per_target),
        "all_noop_empty_mask": bool(per_target) and all(bool(r.get("noop_empty_mask")) for r in per_target),
        "targets": per_target,
    }
    record_last_transfer_receipt(receipt)
    return receipt
