# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v3.3.0 Wave 2C Mesh Pipeline & Animation staged Blender kernels (loop cut, remesh, shape keys, fcurves)."""

from contextlib import contextmanager
import math

import bmesh
import bpy
from mathutils import Vector

from . import anim_channels, anim_filters, anim_fmodifiers, bone_state
from .action_budget import _modifier_bound, _update_stage
from .action_context import _check_counts, _mesh, _readback
from .action_edit_context import stage_override
from .action_schema_types import MAX_EDGES, MAX_EVALUATED_VERTICES, MAX_INDEX_SELECTION, MAX_VERTICES
from .action_selectors_v2 import select_vertices_v2
from .refusal_codes import RefusalError
from . import v330_selector_handles as _sel_h


@contextmanager
def _object_op_override(context, obj):
    """Isolated Object-mode stage override preserving active/selection on the stage view layer."""
    context.assert_staged(obj)
    if bpy.context.object is not None and bpy.context.object.mode != "OBJECT":
        raise RefusalError("Do not interrupt an artist in Edit, Sculpt or Pose mode", code="UNSUPPORTED")
    _update_stage(context)
    vl = context.view_layer
    if obj.name not in vl.objects:
        raise RefusalError("The staged object must be visible in its staged view layer", code="INTERNAL_ERROR")
    prev_active = vl.objects.active
    prev_sel = [(item, item.select_get(view_layer=vl)) for item in vl.objects]
    try:
        for item, _ in prev_sel:
            item.select_set(item == obj, view_layer=vl)
        vl.objects.active = obj
        with stage_override(context, obj):
            yield
    finally:
        vl.objects.active = prev_active
        for item, was_sel in prev_sel:
            try:
                item.select_set(was_sel, view_layer=vl)
            except ReferenceError:
                pass


def _expand_quad_edge_ring(seed_edges, max_edges):
    """BFS across opposite edges of quad faces, completing each ring component from one seed for consistent orientation."""
    oriented = {}
    for seed in seed_edges:
        if seed in oriented:
            continue
        oriented[seed] = (seed.verts[0], seed.verts[1])
        if len(oriented) > max_edges:
            raise RefusalError("Edge ring expansion exceeded bounded edge limit", code="LIMIT_EXCEEDED")
        queue, head = [seed], 0
        while head < len(queue):
            e = queue[head]; head += 1
            u, v = oriented[e]
            for face in e.link_faces:
                if len(face.verts) != 4:
                    continue
                fv = list(face.verts)
                iu = fv.index(u)
                if fv[(iu + 1) % 4] == v:
                    v_side, u_side = fv[(iu + 2) % 4], fv[(iu + 3) % 4]
                elif fv[(iu - 1) % 4] == v:
                    u_side, v_side = fv[(iu + 1) % 4], fv[(iu + 2) % 4]
                else:
                    continue
                opp = next((fe for fe in face.edges if set(fe.verts) == {u_side, v_side}), None)
                if opp is not None and opp not in oriented:
                    oriented[opp] = (u_side, v_side)
                    if len(oriented) > max_edges:
                        raise RefusalError("Edge ring expansion exceeded bounded edge limit", code="LIMIT_EXCEEDED")
                    queue.append(opp)
    return oriented


def apply_mesh_loop_cut(context, obj, operation):
    """Pure-BMesh loop cut: seed edge(s) -> optional quad ring BFS -> subdivide_edges -> offset slide."""
    mesh = _mesh(context, obj, topology=True)
    params = operation["parameters"]
    if params.get("edge_indices"):
        gen = context.topology_versions.get(obj, 0)
        wanted = 0 if params.get("index_scope", "INITIAL") == "INITIAL" else int(params.get("topology_step", 0))
        if gen != wanted:
            raise RefusalError("Stale topology indexes: bind CURRENT indexes to observed topology_step", code="STALE_REVISION")
    cuts, smoothness, offset = int(params["cuts"]), float(params["smoothness"]), float(params["offset"])
    expand_ring = bool(params.get("expand_ring", True))

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        for seq in (bm.verts, bm.edges, bm.faces):
            seq.ensure_lookup_table()
        bm.normal_update()
        seed_edges = _sel_h.select_bm_edges(context, obj, mesh, bm, params)
        if not seed_edges:
            raise RefusalError("mesh_loop_cut resolved 0 seed edges", code="VALIDATION")
        oriented = _expand_quad_edge_ring(seed_edges, MAX_EDGES) if expand_ring else {e: (e.verts[0], e.verts[1]) for e in seed_edges}
        ring_edges = list(oriented.keys())
        n_ring = len(ring_edges)
        _check_counts(len(bm.verts) + n_ring * cuts, len(bm.edges) + n_ring * (3 * cuts + 1), len(bm.faces) + n_ring * (cuts + 1))

        for seq in (bm.verts, bm.edges, bm.faces):
            seq.index_update()
        pre_v, pre_e, pre_f = set(bm.verts), set(bm.edges), set(bm.faces)
        ring_faces = {f for e in ring_edges for f in e.link_faces}
        vkey = lambda co: (round(float(co[0]), 5), round(float(co[1]), 5), round(float(co[2]), 5))  # noqa: E731
        pre_v_coords = {vkey(v.co) for v in bm.verts}
        orig_pairs = {frozenset((vkey(u.co), vkey(v.co))): (u.co.copy(), v.co.copy()) for u, v in oriented.values()}
        res = bmesh.ops.subdivide_edges(bm, edges=ring_edges, cuts=cuts, smooth=smoothness, use_grid_fill=False, use_single_edge=False)
        inner = res.get("geom_inner") or ()
        inner_verts = [g for g in inner if isinstance(g, bmesh.types.BMVert) and g.is_valid]
        inner_v_set = set(inner_verts)

        if cuts == 1 and abs(offset) > 1e-6:
            t = max(0.001, min(0.999, 0.5 + 0.5 * offset))
            for nv in inner_verts:
                orig_nbs = [vkey(eb.other_vert(nv).co) for eb in nv.link_edges if eb.other_vert(nv) not in inner_v_set]
                if len(orig_nbs) == 2 and (pair := orig_pairs.get(frozenset(orig_nbs))) is not None:
                    nv.co = pair[0].lerp(pair[1], t)
        elif cuts == 2 and abs(offset) > 1e-6:
            t_near = max(0.01, min(0.49, (1.0 / 3.0) * (1.0 - offset) if offset > 0.0 else (1.0 / 3.0) + (0.5 - 1.0 / 3.0) * abs(offset)))
            moved = set()
            for nv in inner_verts:
                if nv in moved:
                    continue
                ou = [eb.other_vert(nv) for eb in nv.link_edges if eb.other_vert(nv) not in inner_v_set]
                if len(ou) != 1:
                    continue
                for eb in nv.link_edges:
                    cand = eb.other_vert(nv)
                    if cand not in inner_v_set or cand in moved:
                        continue
                    ov = [e2.other_vert(cand) for e2 in cand.link_edges if e2.other_vert(cand) not in inner_v_set]
                    if len(ov) == 1 and frozenset((vkey(ou[0].co), vkey(ov[0].co))) in orig_pairs:
                        uc, vc = ou[0].co.copy(), ov[0].co.copy()
                        nv.co, cand.co = uc.lerp(vc, t_near), vc.lerp(uc, t_near)
                        moved.update((nv, cand))
                        break

        _check_counts(len(bm.verts), len(bm.edges), len(bm.faces))
        if any(not math.isfinite(c) or abs(c) > 100000.0 for v in bm.verts for c in v.co):
            raise RefusalError("mesh_loop_cut generated nonfinite or unbounded coordinates", code="VALIDATION")
        bm.normal_update()
        _modifier_bound(context, obj, shape_override={"vertices": len(bm.verts), "edges": len(bm.edges), "faces": len(bm.faces)})
        for seq in (bm.verts, bm.edges, bm.faces):
            seq.index_update(); seq.ensure_lookup_table()
        raw_new_v = [v.index for v in bm.verts if v.is_valid and v not in pre_v]
        new_v_ids = ([v.index for v in inner_verts if v.is_valid]
                     if (len(raw_new_v) == len(bm.verts) and pre_v) else raw_new_v) or [
            v.index for v in bm.verts if v.is_valid and vkey(v.co) not in pre_v_coords
        ]
        new_e_ids = [e.index for e in bm.edges if e.is_valid and e not in pre_e]
        new_f_ids = [f.index for f in bm.faces if f.is_valid and (f not in pre_f or f in ring_faces)]
        bm.to_mesh(mesh); mesh.update()
        step = context.topology_versions.get(obj, 0) + 1
        context.topology_versions[obj] = step
        handles = (_sel_h.store_result_handles(
            context, obj, params["out"],
            {"new_edges": ("EDGE", new_e_ids), "new_verts": ("VERT", new_v_ids), "new_faces": ("FACE", new_f_ids)}, step,
        ) if params.get("out") is not None else {})
    finally:
        bm.free()

    extra = {"ring_edges_cut": n_ring, "cuts": cuts, "new_edges": len(new_e_ids), "new_faces": len(new_f_ids), "new_verts": len(new_v_ids), "topology_step": step}
    if handles: extra["result_handles"] = handles
    return _readback(obj, operation, **extra)


def apply_mesh_remesh(context, obj, operation):
    """Bounded VOXEL (OpenVDB) or QUADRIFLOW remesh inside isolated stage override."""
    mesh = _mesh(context, obj, topology=True)
    params, mode = operation["parameters"], operation["parameters"]["mode"]
    v_before, f_before = len(mesh.vertices), len(mesh.polygons)
    if v_before == 0 or f_before == 0:
        raise RefusalError("mesh_remesh requires a non-empty mesh with faces", code="VALIDATION")
    xs, ys, zs = ([float(v.co[k]) for v in mesh.vertices] for k in range(3))
    local_extent = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 1e-6)

    if mode == "VOXEL":
        if not getattr(bpy.app.build_options, "openvdb", False):
            raise RefusalError("VOXEL remesh unavailable: this Blender build lacks OpenVDB", code="UNSUPPORTED")
        voxel_size = float(params["voxel_size"])
        cells = 6.0 * (local_extent / max(voxel_size, 1e-6)) ** 2
        if cells > MAX_EVALUATED_VERTICES:
            raise RefusalError(f"VOXEL remesh cell bound ({int(cells)}) exceeds MAX_EVALUATED_VERTICES ({MAX_EVALUATED_VERTICES})", code="LIMIT_EXCEEDED")
        with _object_op_override(context, obj):
            mesh.remesh_voxel_size = voxel_size
            mesh.remesh_voxel_adaptivity = float(params["adaptivity"])
            mesh.use_remesh_fix_poles = bool(params["fix_poles"])
            mesh.use_remesh_preserve_volume = bool(params["preserve_volume"])
            if not bpy.ops.object.voxel_remesh.poll():
                raise RefusalError("voxel_remesh poll failed in staged context", code="UNSUPPORTED")
            try:
                res = bpy.ops.object.voxel_remesh()
            except RuntimeError as exc:
                raise RefusalError(f"voxel_remesh failed or exceeded OpenVDB limits: {exc}", code="LIMIT_EXCEEDED") from exc
            if "FINISHED" not in res:
                raise RefusalError("voxel_remesh did not complete", code="INTERNAL_ERROR")
        if params["smooth_normals"] and len(mesh.polygons):
            mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons)); mesh.update()
    elif mode == "RETOPOLOGY":
        if not hasattr(bpy.ops.object, "retopology"):
            raise RefusalError("RETOPOLOGY remesh unavailable in this build", code="UNSUPPORTED")
        with _object_op_override(context, obj):
            if not bpy.ops.object.retopology.poll():
                raise RefusalError("object.retopology poll failed in staged context", code="UNSUPPORTED")
            res = bpy.ops.object.retopology(
                target_faces=int(params["target_faces"]), use_mesh_symmetry=bool(params["use_mesh_symmetry"]),
                sharp_angle=math.radians(float(params.get("sharp_angle_deg", 32.0))),
                use_marked_edges=bool(params.get("use_marked_edges", True)), curvature_weight=float(params.get("curvature_weight", 0.35)),
                pure_quads=bool(params.get("pure_quads", True)), preserve_attributes=bool(params.get("preserve_attributes", True)),
                smooth_normals=bool(params.get("smooth_normals", False)), keep_original=False, as_background_job=False,
            )
            if "FINISHED" not in res:
                raise RefusalError("object.retopology did not complete", code="INTERNAL_ERROR")
            mesh = obj.data
    else:
        with _object_op_override(context, obj):
            if not bpy.ops.object.quadriflow_remesh.poll():
                raise RefusalError("quadriflow_remesh poll failed in staged context", code="UNSUPPORTED")
            res = bpy.ops.object.quadriflow_remesh(
                use_mesh_symmetry=bool(params["use_mesh_symmetry"]), use_preserve_sharp=bool(params["preserve_sharp"]),
                use_preserve_boundary=bool(params["preserve_boundary"]), smooth_normals=bool(params.get("smooth_normals", False)),
                mode="FACES", target_faces=int(params["target_faces"]), seed=int(params["seed"]))
            if "FINISHED" not in res:
                raise RefusalError("quadriflow_remesh did not complete", code="INTERNAL_ERROR")
    if obj.data != mesh:
        raise RefusalError("mesh_remesh replaced the staged mesh datablock unexpectedly", code="INTERNAL_ERROR")
    _mesh(context, obj); _modifier_bound(context, obj)
    step = context.topology_versions.get(obj, 0) + 1; context.topology_versions[obj] = step
    return _readback(obj, operation, mode=mode, vertices_before=v_before, faces_before=f_before,
                     vertices_after=len(mesh.vertices), faces_after=len(mesh.polygons), topology_step=step)


def _require_key_block(key, name, *, forbid_basis=False):
    if key is None:
        raise RefusalError("Target mesh has no shape keys", code="VALIDATION")
    block = key.key_blocks.get(name)
    if block is None:
        raise RefusalError(f"Shape key {name!r} not found", code="VALIDATION")
    if forbid_basis and ((block == key.reference_key) or (len(key.key_blocks) > 0 and key.key_blocks[0] == block)):
        raise RefusalError(f"Operation cannot target Basis shape key {name!r}", code="VALIDATION")
    return block

def _check_finite_vec(co, label):
    if any(not math.isfinite(float(c)) or abs(float(c)) > 100000.0 for c in co):
        raise RefusalError(f"{label} produced nonfinite or unbounded coordinates", code="VALIDATION")

def _set_key_range(block, lo, hi):
    new_lo, new_hi = (float(lo) if lo is not None else float(block.slider_min)), (float(hi) if hi is not None else float(block.slider_max))
    if new_lo >= new_hi:
        raise RefusalError("slider_min must be strictly less than slider_max", code="VALIDATION")
    if new_lo >= block.slider_max - 1e-3:
        block.slider_max, block.slider_min = new_hi, new_lo
    else:
        block.slider_min, block.slider_max = new_lo, new_hi


def apply_shape_key_edit(context, obj, operation):
    """Comprehensive staged shape-key authoring on private staged mesh data."""
    mesh = _mesh(context, obj)
    params = operation["parameters"]
    op, name, key = params["operation"], params["name"], mesh.shape_keys
    if key is not None:
        context.require_private(key)
    extra = {"shape_key": name}

    if op == "ADD":
        if key is not None and key.key_blocks.get(name) is not None:
            raise RefusalError(f"Shape key {name!r} already exists", code="VALIDATION")
        if len(mesh.vertices) * ((len(key.key_blocks) if key else 0) + 2) > MAX_INDEX_SELECTION * 1024:
            raise RefusalError("Shape keys on this mesh exceed the bounded native capability", code="LIMIT_EXCEEDED")
        if key is None:
            basis = obj.shape_key_add(name="Basis", from_mix=False)
            basis.value = 0.0
            key = context.track_id(mesh.shape_keys)
            block = basis if name == "Basis" else obj.shape_key_add(name=name, from_mix=bool(params["from_mix"]))
        else:
            block = obj.shape_key_add(name=name, from_mix=bool(params["from_mix"]))
        if block.name != name:
            raise RefusalError(f"Shape key name {name!r} was suffixed to {block.name!r}", code="VALIDATION")
        if params.get("slider_min") is not None or params.get("slider_max") is not None:
            _set_key_range(block, params.get("slider_min"), params.get("slider_max"))
        if block != key.reference_key:
            if params.get("value") is not None:
                val = float(params["value"])
                if not block.slider_min <= val <= block.slider_max:
                    raise RefusalError("Shape key value lies outside slider range", code="VALIDATION")
                block.value = val
            else:
                # Angelo 4.0 defaults shape_key_add() to 0.0 (clamped to slider range); clamp defensively here too.
                block.value = max(float(block.slider_min), min(float(block.slider_max), 0.0))
        extra["value"] = float(block.value)
    elif op == "REMOVE":
        block = _require_key_block(key, name)
        if len(key.key_blocks) <= 1 or block == key.reference_key:
            raise RefusalError("SHAPE_KEY_FREE: cannot remove Basis or final shape key", code="VALIDATION")
        obj.shape_key_remove(block); extra["removed"] = name
    elif op == "RENAME":
        block, new_name = _require_key_block(key, name), params["new_name"]
        if key.key_blocks.get(new_name) is not None:
            raise RefusalError(f"Shape key {new_name!r} already exists", code="VALIDATION")
        block.name = new_name
        if block.name != new_name:
            raise RefusalError("Shape key rename did not retain requested name", code="INTERNAL_ERROR")
        extra.update(shape_key=block.name, previous_name=name)
    elif op == "SET_VALUE":
        block, val = _require_key_block(key, name, forbid_basis=True), float(params["value"])
        if not block.slider_min <= val <= block.slider_max:
            raise RefusalError("Shape key value lies outside its slider range", code="VALIDATION")
        block.value = val; extra["value"] = float(block.value)
    elif op == "SET_RANGE":
        block = _require_key_block(key, name, forbid_basis=True)
        _set_key_range(block, params.get("slider_min"), params.get("slider_max"))
        extra.update(slider_min=float(block.slider_min), slider_max=float(block.slider_max))
    elif op == "SET_DELTAS":
        block = _require_key_block(key, name, forbid_basis=True)
        basis, n_verts, mode, updates = block.relative_key or key.reference_key, len(block.data), params["mode"], []
        if params.get("deltas") is not None:
            seen_idx = set()
            for idx, dx, dy, dz in params["deltas"]:
                if idx in seen_idx:
                    raise RefusalError(f"Duplicate vertex index {idx} in shape_key_edit deltas", code="VALIDATION")
                seen_idx.add(idx)
                if idx < 0 or idx >= n_verts:
                    raise RefusalError(f"Delta vertex index {idx} out of range (verts={n_verts})", code="VALIDATION")
                base = basis.data[idx].co if mode == "SET" else block.data[idx].co
                new_co = Vector((base[0] + dx, base[1] + dy, base[2] + dz))
                _check_finite_vec(new_co, "shape_key_edit SET_DELTAS"); updates.append((idx, new_co))
        else:
            try:
                sel = _sel_h.merge_selector_expect(params["selector"], params.get("expect_count"))
            except ValueError as exc:
                raise RefusalError(str(exc), code="VALIDATION") from exc
            rsets = _sel_h.resolve_selector_result_sets(context, obj, sel, "VERT")
            verts = select_vertices_v2(mesh, sel, result_sets=rsets, world_matrix=obj.matrix_world, max_verts=MAX_VERTICES, obj=obj)
            v_ids = [int(v.index) for v in verts]
            ref_pts = [basis.data[i].co if mode == "SET" else block.data[i].co for i in v_ids]
            center = sum((Vector(p) for p in ref_pts), Vector((0.0, 0.0, 0.0))) / max(1, len(ref_pts))
            sc, off = params.get("scale"), (Vector(params["offset"]) if params.get("offset") is not None else None)
            for idx, p0 in zip(v_ids, ref_pts):
                p = Vector(p0)
                if sc is not None:
                    p = Vector(tuple(center[k] + (p[k] - center[k]) * sc[k] for k in range(3)))
                if off is not None:
                    p = p + off
                _check_finite_vec(p, "shape_key_edit SET_DELTAS"); updates.append((idx, p))
        for idx, new_co in updates:
            block.data[idx].co = new_co
        mesh.update(); extra["vertices_modified"] = len(updates)
    elif op == "MIRROR":
        block, prev_idx = _require_key_block(key, name, forbid_basis=True), obj.active_shape_key_index
        obj.active_shape_key_index = key.key_blocks.find(name)
        try:
            with _object_op_override(context, obj):
                if not bpy.ops.object.shape_key_mirror.poll():
                    raise RefusalError("shape_key_mirror poll failed in staged context", code="UNSUPPORTED")
                if "FINISHED" not in bpy.ops.object.shape_key_mirror(use_topology=bool(params["use_topology"])):
                    raise RefusalError("shape_key_mirror did not complete", code="INTERNAL_ERROR")
        finally:
            obj.active_shape_key_index = prev_idx
        for pt in block.data:
            _check_finite_vec(pt.co, "shape_key_edit MIRROR")
        mesh.update(); extra["use_topology"] = bool(params["use_topology"])
    elif op == "MIX_FROM_SHAPE":
        block, src, basis = _require_key_block(key, name, forbid_basis=True), _require_key_block(key, params["source_shape"]), key.reference_key
        blend, add_mode, n_verts = float(params["blend"]), bool(params["add"]), len(block.data)
        new_coords = []
        for i in range(n_verts):
            co = (block.data[i].co if add_mode else basis.data[i].co) + (src.data[i].co - basis.data[i].co) * blend
            _check_finite_vec(co, "shape_key_edit MIX_FROM_SHAPE"); new_coords.append(co)
        for i, co in enumerate(new_coords):
            block.data[i].co = co
        mesh.update(); extra.update(source_shape=src.name, blend=blend, add=add_mode, vertices_modified=n_verts)

    extra["shape_keys"] = [b.name for b in mesh.shape_keys.key_blocks] if mesh.shape_keys else []
    out = _readback(obj, operation, **extra)
    out["operation"] = op
    return out


def _kpt_in_window(kp, f0, f1):
    x = float(kp.co.x)
    return (f0 is None or x >= f0 - 1e-4) and (f1 is None or x <= f1 + 1e-4)


def apply_fcurve_edit(context, obj, operation):
    """Blender 5.3 Action slot + channelbag F-curve polish kernel."""
    params = operation["parameters"]
    op, raw_path, bone = params["operation"], params["data_path"], params.get("bone")
    full_path = f"pose.bones[{bone_state.quoted(bone)}].{raw_path}" if (bone and not raw_path.startswith("pose.bones[")) else raw_path
    owner, inner, _action = anim_channels.private_animation(context, obj, operation["target"], full_path)
    bag = anim_channels.channelbag(owner)
    if bag is None:
        raise anim_channels.AnimationError("KEYS_NOT_FOUND", "the Action slot has no channelbag")
    curves = anim_channels.select_curves(bag, inner, int(params["index"]))
    if not curves:
        raise anim_channels.AnimationError("CHANNEL_NOT_FOUND", f"no animated channel for {full_path!r}")
    if sum(len(fc.keyframe_points) for fc in curves) > anim_channels.MAX_KEYS:
        raise anim_channels.AnimationError("TOO_MANY_KEYS", f"channels exceed {anim_channels.MAX_KEYS} keys")

    f0, f1, kf_edited = params.get("frame_start"), params.get("frame_end"), 0
    if op == "SET_INTERPOLATION":
        interp, easing = params.get("interpolation"), params.get("easing")
        for fc in curves:
            for kp in fc.keyframe_points:
                if _kpt_in_window(kp, f0, f1):
                    if interp is not None: kp.interpolation = interp
                    if easing is not None: kp.easing = easing
                    kf_edited += 1
            fc.update()
    elif op == "SET_HANDLES":
        htype, l_off, r_off = params.get("handle_type"), params.get("handle_left_offset"), params.get("handle_right_offset")
        explicit_pos = l_off is not None or r_off is not None
        for fc in curves:
            for kp in fc.keyframe_points:
                if _kpt_in_window(kp, f0, f1):
                    if htype is not None:
                        kp.handle_left_type = kp.handle_right_type = htype
                    if l_off is not None:
                        if htype is None and kp.handle_left_type in ("AUTO", "AUTO_CLAMPED", "VECTOR"): kp.handle_left_type = "FREE"
                        kp.handle_left = (float(kp.co.x) + float(l_off[0]), float(kp.co.y) + float(l_off[1]))
                    if r_off is not None:
                        if htype is None and kp.handle_right_type in ("AUTO", "AUTO_CLAMPED", "VECTOR"): kp.handle_right_type = "FREE"
                        kp.handle_right = (float(kp.co.x) + float(r_off[0]), float(kp.co.y) + float(r_off[1]))
                    kf_edited += 1
            if not explicit_pos:
                fc.keyframe_points.handles_recalc()
            fc.update()
    elif op == "SET_EXTRAPOLATION":
        for fc in curves:
            fc.extrapolation = params["extrapolation"]; fc.update()
    elif op == "ADD_FMODIFIER":
        mtype, msettings = params["fmodifier_type"], params.get("fmodifier_settings") or {}
        for fc in curves:
            if len(fc.modifiers) >= anim_fmodifiers.MAX_MODIFIERS:
                raise anim_channels.AnimationError("TOO_MANY_FMODIFIERS", f"at most {anim_fmodifiers.MAX_MODIFIERS} modifiers per channel")
            fmod = fc.modifiers.new(type=mtype); fmod.show_expanded = False
            if msettings:
                anim_fmodifiers._write(context, obj, fmod, msettings)
            fc.update()
    elif op == "REMOVE_FMODIFIER":
        fidx, ftype = params.get("fmodifier_index"), params.get("fmodifier_type")
        for fc in curves:
            if fidx is not None:
                if not 0 <= fidx < len(fc.modifiers):
                    raise RefusalError(f"fmodifier_index {fidx} out of range (count={len(fc.modifiers)})", code="VALIDATION")
                fc.modifiers.remove(fc.modifiers[fidx])
            else:
                found = next((m for m in fc.modifiers if m.type == ftype), None)
                if found is None:
                    raise RefusalError(f"No F-Modifier of type {ftype} on {fc.data_path}[{fc.array_index}]", code="VALIDATION")
                fc.modifiers.remove(found)
            fc.update()
    elif op == "CLEAN":
        threshold = float(params["threshold"])
        for fc in curves:
            pts = [(float(kp.co.x), float(kp.co.y)) for kp in fc.keyframe_points]
            kept = set(anim_filters.clean(pts, threshold, [_kpt_in_window(kp, f0, f1) for kp in fc.keyframe_points]))
            for idx in range(len(fc.keyframe_points) - 1, -1, -1):
                if idx not in kept:
                    fc.keyframe_points.remove(fc.keyframe_points[idx]); kf_edited += 1
            fc.update()
    out = _readback(obj, operation, fcurves_edited=len(curves), keyframes_edited=kf_edited,
                    fmodifiers_count=sum(len(fc.modifiers) for fc in curves))
    out["operation"] = op; return out
_DISPATCH = {"mesh_loop_cut": apply_mesh_loop_cut, "mesh_remesh": apply_mesh_remesh,
             "shape_key_edit": apply_shape_key_edit, "fcurve_edit": apply_fcurve_edit}
def apply_v330_mesh_pipeline_op(context, obj, operation):
    fn = _DISPATCH.get(operation["kind"])
    return fn(context, obj, operation) if fn is not None else None
