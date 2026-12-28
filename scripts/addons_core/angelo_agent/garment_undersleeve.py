# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Close-fitting kimono/juban under-sleeve generator & arm-raise sleeve corrective baker.

Copies upper-arm skin polygons directly from the avatar body, offsets outward by 2-3 mm along smooth
outward normals, copies EXACT body armature weights (zero cloth sim needed!), optionally masks covered
skin underneath, tags ``angelo_inner_garment=True`` so outer drape automatically treats it as an
inner-garment collision obstacle, and provides progressive rest -> arm-overhead corrective baking.
"""

import json
import math

from .cloth_refit_spec import mask_group_name, mask_modifier_name
from .garment_pattern_placement import _arm_polyline
from .garment_studio_helpers import discover_inner_garments, make_juban_material  # noqa: F401
from .garment_studio_spec import PATTERN_META_PROP, UV_METRIC_NAME, UV_PACKED_NAME

INNER_GARMENT_PROP = "angelo_inner_garment"
UNDERSLEEVE_META_PROP = "angelo_undersleeve_meta"
DEFAULT_JUBAN_COLOR = (0.94, 0.58, 0.68, 1.0)


def _project_points_to_segment(pts, a, b):
    import numpy as np

    ab = b - a
    ab_len = max(float(np.linalg.norm(ab)), 1e-8)
    t = np.clip(((pts - a[None, :]) @ ab) / (ab_len * ab_len), 0.0, 1.0)
    proj = a[None, :] + t[:, None] * ab[None, :]
    dist = np.linalg.norm(pts - proj, axis=1)
    return t * ab_len, dist, proj


def _smooth_outward_normals(verts, faces, axis_proj, smooth_iters=2):
    import numpy as np

    n = len(verts)
    nrm = np.zeros((n, 3), dtype=np.float64)
    for f in faces:
        m = len(f)
        if m < 3:
            continue
        v0 = verts[f[0]]
        for k in range(1, m - 1):
            cr = np.cross(verts[f[k]] - v0, verts[f[k + 1]] - v0)
            nrm[f[0]] += cr
            nrm[f[k]] += cr
            nrm[f[k + 1]] += cr
    radial = verts - axis_proj
    r_len = np.linalg.norm(radial, axis=1, keepdims=True)
    r_unit = np.where(r_len > 1e-6, radial / np.maximum(r_len, 1e-6), np.array([[0.0, -1.0, 0.0]]))
    n_len = np.linalg.norm(nrm, axis=1, keepdims=True)
    nrm = np.where(n_len > 1e-8, nrm / np.maximum(n_len, 1e-8), r_unit)
    # Orient strictly radially outward from the arm bone axis.
    flip = np.einsum("ij,ij->i", nrm, r_unit) < 0.0
    nrm[flip] *= -1.0

    if int(smooth_iters) > 0 and faces:
        adj = [set() for _ in range(n)]
        for f in faces:
            m = len(f)
            for k in range(m):
                a, b = f[k], f[(k + 1) % m]
                adj[a].add(b)
                adj[b].add(a)
        for _ in range(int(smooth_iters)):
            nxt = nrm.copy()
            for i in range(n):
                if adj[i]:
                    avg = nrm[list(adj[i])].mean(axis=0)
                    v = 0.65 * nrm[i] + 0.35 * avg
                    ln = float(np.linalg.norm(v))
                    if ln > 1e-8:
                        nxt[i] = v / ln
            nrm = nxt
        flip = np.einsum("ij,ij->i", nrm, r_unit) < 0.0
        nrm[flip] *= -1.0
    return nrm


def extract_undersleeve_geometry(
    body_verts,
    body_faces,
    body_frame,
    *,
    side="BOTH",
    offset_mm=2.5,
    upper_ratio=0.0,
    lower_ratio=0.68,
    smooth_iters=2,
):
    """Pure-math extractor copying upper-arm skin polygons and offsetting outward along smooth normals."""
    import numpy as np

    verts_w = np.asarray(body_verts, dtype=np.float64).reshape(-1, 3)
    n_bv = len(verts_w)
    if n_bv < 4 or not body_faces:
        raise ValueError("Undersleeve extraction requires a valid body mesh with faces")
    side_u = str(side or "BOTH").strip().upper()
    if side_u in ("L", "LEFT"):
        sides = (("l", 1.0),)
    elif side_u in ("R", "RIGHT"):
        sides = (("r", -1.0),)
    elif side_u == "BOTH":
        sides = (("l", 1.0), ("r", -1.0))
    else:
        raise ValueError("Unknown undersleeve side %r (expected LEFT, RIGHT, or BOTH)" % (side,))

    off_m = max(0.0005, min(0.015, float(offset_mm) * 0.001))
    u_lo = max(0.0, min(0.90, float(upper_ratio)))
    u_hi = max(u_lo + 0.08, min(1.05, float(lower_ratio)))

    orient = getattr(body_frame, "orient", None)
    verts_c = orient.to_canonical(verts_w) if (orient is not None and not orient.is_canonical) else verts_w.copy()
    h = float(body_frame.height)
    cx, cy, z0, rx_sh = float(body_frame.center_x), float(body_frame.center_y), float(body_frame.z_min), float(body_frame.shoulder_half_x)

    vert_mask = np.zeros(n_bv, dtype=bool)
    axis_proj_c = np.zeros((n_bv, 3), dtype=np.float64)
    uv_raw = np.zeros((n_bv, 2), dtype=np.float64)
    u_offset = 0.0

    for sk, sgn in sides:
        (sh, el, wr), arm_r = _arm_polyline(body_frame, sk, sgn, cx, cy, z0, h, rx_sh)
        up_len = max(float(np.linalg.norm(el - sh)), 1e-4)
        fo_len = max(float(np.linalg.norm(wr - el)), 1e-4)
        tot_len = up_len + fo_len

        s1, d1, p1 = _project_points_to_segment(verts_c, sh, el)
        s2, d2, p2 = _project_points_to_segment(verts_c, el, wr)
        use_fo = d2 < d1
        s_along = np.where(use_fo, up_len + s2, s1)
        r_perp = np.where(use_fo, d2, d1)
        proj = np.where(use_fo[:, None], p2, p1)

        t_arm = s_along / tot_len
        r_exp = np.interp(s_along, [0.0, up_len, tot_len], arm_r)
        lateral_ok = (sgn * (verts_c[:, 0] - cx)) >= (rx_sh * 0.62)
        in_range = (t_arm >= u_lo - 0.03) & (t_arm <= u_hi + 0.03)
        rad_ok = r_perp <= np.maximum(r_exp * 1.70, r_exp + 0.036)
        side_m = lateral_ok & in_range & rad_ok
        if np.any(side_m):
            vert_mask |= side_m
            axis_proj_c[side_m] = proj[side_m]
            rel = verts_c[side_m] - proj[side_m]
            ang = np.arctan2(rel[:, 1], rel[:, 2])
            circ_r = float(np.median(r_exp[side_m]))
            uv_raw[side_m, 0] = u_offset + (ang + math.pi) * circ_r
            uv_raw[side_m, 1] = s_along[side_m]
            u_offset += math.tau * circ_r + 0.05

    selected_faces = [tuple(int(i) for i in f) for f in body_faces if len(f) >= 3 and all(vert_mask[int(i)] for i in f)]
    if not selected_faces:
        # Fallback for coarse meshes: accept faces whose centroid lies in the arm sleeve zone.
        for f in body_faces:
            if len(f) >= 3 and sum(1 for i in f if vert_mask[int(i)]) * 2 >= len(f):
                selected_faces.append(tuple(int(i) for i in f))
    if not selected_faces:
        raise ValueError("No upper-arm skin polygons found on body mesh for undersleeve generation")

    src_verts = sorted({vi for f in selected_faces for vi in f})
    remap = {src: idx for idx, src in enumerate(src_verts)}
    faces_local = [tuple(remap[vi] for vi in f) for f in selected_faces]
    src_arr = np.asarray(src_verts, dtype=np.int32)
    sub_c = verts_c[src_arr]
    sub_proj_c = axis_proj_c[src_arr]
    # Fill any fallback boundary vertex axis projection cleanly from nearest arm segment.
    zero_proj = np.linalg.norm(sub_proj_c, axis=1) < 1e-9
    if np.any(zero_proj):
        sub_proj_c[zero_proj] = np.column_stack([sub_c[zero_proj, 0], np.full(int(np.count_nonzero(zero_proj)), cy), sub_c[zero_proj, 2]])

    nrm_c = _smooth_outward_normals(sub_c, faces_local, sub_proj_c, smooth_iters=smooth_iters)
    out_c = sub_c + nrm_c * off_m
    if orient is not None and not orient.is_canonical:
        out_w = orient.from_canonical(out_c)
        nrm_w = orient.from_canonical_vecs(nrm_c)
    else:
        out_w, nrm_w = out_c, nrm_c

    # Erode 1 edge-ring inward from open borders so body Skin Mask never reveals a seam gap at the cuff/shoulder.
    edge_cnt = {}
    for f in faces_local:
        m = len(f)
        for k in range(m):
            a, b = f[k], f[(k + 1) % m]
            ek = (a, b) if a < b else (b, a)
            edge_cnt[ek] = edge_cnt.get(ek, 0) + 1
    border_local = {vi for (a, b), c in edge_cnt.items() if c == 1 for vi in (a, b)}
    covered_body = [int(src_arr[i]) for i in range(len(src_arr)) if i not in border_local]

    return {
        "verts": out_w, "normals": nrm_w, "faces": faces_local, "uvs": uv_raw[src_arr],
        "src_vert_indices": src_arr, "covered_body_verts": covered_body, "side": side_u,
        "offset_mm": round(off_m * 1000.0, 2), "upper_ratio": round(u_lo, 3), "lower_ratio": round(u_hi, 3),
    }


def generate_undersleeve(
    body_obj,
    *,
    side="BOTH",
    offset_mm=2.5,
    upper_ratio=0.0,
    lower_ratio=0.68,
    color=DEFAULT_JUBAN_COLOR,
    mask_skin=True,
    name="Kimono_Undersleeve",
    armature_obj=None,
    collection=None,
    link_to_collection=True,
    track_id=None,
):
    """Build a close-fitting, armature-weighted kimono/juban under-sleeve directly from ``body_obj``."""
    import bmesh
    import bpy
    import numpy as np
    from mathutils import Vector

    from .cloth_body_eval import eval_body_rest_world
    from .cloth_refit_align import infer_body_frame
    from .cloth_refit_poses import armature_bones_world
    from .cloth_refit_weights import find_body_armature
    from .garment_quad_transfer import compute_packed_pattern_uvs

    if body_obj is None or body_obj.type != "MESH" or not body_obj.data.polygons:
        raise ValueError("generate_undersleeve requires a valid MESH body_obj")
    arm = armature_obj or find_body_armature(body_obj)
    b_world, _be, _bt, _src = eval_body_rest_world(body_obj)
    frame = infer_body_frame(b_world, armature_bones_world(arm))
    body_faces = [tuple(int(vi) for vi in p.vertices) for p in body_obj.data.polygons]

    ext = extract_undersleeve_geometry(
        b_world, body_faces, frame, side=side, offset_mm=offset_mm,
        upper_ratio=upper_ratio, lower_ratio=lower_ratio,
    )
    packed_uv, pack_scale = compute_packed_pattern_uvs(ext["uvs"])

    # Store vertices in body_obj's local frame and copy matrix_world so armature skinning matches 1:1.
    mw_inv = np.asarray(body_obj.matrix_world.inverted(), dtype=np.float64)
    local_v = ext["verts"] @ mw_inv[:3, :3].T + mw_inv[:3, 3]

    bm = bmesh.new()
    uv_m = bm.loops.layers.uv.new(UV_METRIC_NAME)
    uv_p = bm.loops.layers.uv.new(UV_PACKED_NAME)
    bm_v = [bm.verts.new(Vector(tuple(p))) for p in local_v]
    for face in ext["faces"]:
        try:
            f = bm.faces.new(tuple(bm_v[i] for i in face))
            f.smooth = True
            for lp, vi in zip(f.loops, face):
                lp[uv_m].uv = (float(ext["uvs"][vi, 0]), float(ext["uvs"][vi, 1]))
                lp[uv_p].uv = (float(packed_uv[vi, 0]), float(packed_uv[vi, 1]))
        except ValueError:
            pass
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    mesh = bpy.data.meshes.new(f"{name}_Mesh"[:63])
    if track_id is not None:
        track_id(mesh)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name[:63], mesh)
    obj.matrix_world = body_obj.matrix_world.copy()
    if track_id is not None:
        track_id(obj)
    if collection is not None:
        collection.objects.link(obj)
    elif link_to_collection and getattr(bpy.context, "scene", None) is not None:
        bpy.context.scene.collection.objects.link(obj)

    # Copy EXACT body vertex weights (zero cloth sim required!).
    skip_prefix = ("angelo_covered", "angelo_hide")
    src_vg_names = {vg.index: vg.name for vg in body_obj.vertex_groups if not vg.name.startswith(skip_prefix)}
    dst_vgs = {}
    copied_weights = 0
    for new_vi, src_vi in enumerate(ext["src_vert_indices"].tolist()):
        if not (0 <= src_vi < len(body_obj.data.vertices)):
            continue
        for g in body_obj.data.vertices[src_vi].groups:
            gname = src_vg_names.get(g.group)
            if gname and float(g.weight) > 1e-6:
                vg = dst_vgs.get(gname)
                if vg is None:
                    vg = obj.vertex_groups.new(name=gname)
                    dst_vgs[gname] = vg
                vg.add([new_vi], float(g.weight), "REPLACE")
                copied_weights += 1

    if arm is not None:
        body_arm_mod = next((m for m in body_obj.modifiers if m.type == "ARMATURE" and m.object == arm), None)
        arm_mod = obj.modifiers.new("Armature", "ARMATURE")
        arm_mod.object = arm
        arm_mod.use_vertex_groups = True
        if body_arm_mod is not None:
            arm_mod.use_deform_preserve_volume = bool(body_arm_mod.use_deform_preserve_volume)

    mat = make_juban_material(obj.name, color, track_id=track_id)
    mesh.materials.append(mat)

    # Tag as inner garment obstacle so outer drape automatically passes it as an inner_garments barrier!
    obj[INNER_GARMENT_PROP] = True
    meta_info = {
        "side": ext["side"], "offset_mm": ext["offset_mm"],
        "upper_ratio": ext["upper_ratio"], "lower_ratio": ext["lower_ratio"],
        "source_body": body_obj.name, "covered_verts": len(ext["covered_body_verts"]),
    }
    mesh[UNDERSLEEVE_META_PROP] = json.dumps(meta_info)
    mesh[PATTERN_META_PROP] = json.dumps({
        "block": "UNDERSLEEVE", "fabric_preset": "SILK_SATIN_88", "layer_order": 0,
        "panel_names": [obj.name], "seam_pairs": [], "seams_welded": True,
        "is_inner_garment": True, "uv_pack_scale": pack_scale,
    })

    masked_count = 0
    mask_vg_name = None
    mask_mod_name = None
    if mask_skin and ext["covered_body_verts"]:
        mask_vg_name = mask_group_name(obj.name)
        mask_mod_name = mask_modifier_name(garment_name=obj.name)
        vg_m = body_obj.vertex_groups.get(mask_vg_name)
        if vg_m is None:
            vg_m = body_obj.vertex_groups.new(name=mask_vg_name)
        else:
            vg_m.remove(list(range(len(body_obj.data.vertices))))
        vg_m.add(ext["covered_body_verts"], 1.0, "REPLACE")
        m_mod = body_obj.modifiers.get(mask_mod_name) or body_obj.modifiers.new(mask_mod_name, "MASK")
        m_mod.vertex_group = mask_vg_name
        m_mod.invert_vertex_group = True
        masked_count = len(ext["covered_body_verts"])

    return obj, {
        "name": obj.name, "verts": len(mesh.vertices), "faces": len(mesh.polygons),
        "side": ext["side"], "offset_mm": ext["offset_mm"], "weights_copied": copied_weights,
        "armature_bound": arm.name if arm is not None else "", "inner_garment_tagged": True,
        "masked_body_verts": masked_count, "mask_group": mask_vg_name, "mask_modifier": mask_mod_name,
        "material": mat.name,
    }


def compute_sleeve_corrective_deltas(posed_skinned, posed_draped, *, max_delta_m=0.14):
    """Pure-math helper computing clamped world-space corrective push vectors from skinned vs draped pose."""
    import numpy as np

    sk = np.asarray(posed_skinned, dtype=np.float64).reshape(-1, 3)
    dr = np.asarray(posed_draped, dtype=np.float64).reshape(-1, 3)
    if sk.shape != dr.shape:
        raise ValueError("Skinned and draped vertex arrays must share shape")
    delta = dr - sk
    mags = np.linalg.norm(delta, axis=1)
    cap = max(0.005, float(max_delta_m))
    over = mags > cap
    if np.any(over):
        delta[over] *= (cap / mags[over])[:, None]
        mags = np.linalg.norm(delta, axis=1)
    return delta, {
        "max_delta_mm": round(float(mags.max()) * 1000.0, 2) if len(mags) else 0.0,
        "mean_delta_mm": round(float(mags.mean()) * 1000.0, 2) if len(mags) else 0.0,
        "moved_verts": int(np.count_nonzero(mags > 1e-4)),
    }


def bake_arm_raise_sleeve_correctives(
    garment_obj,
    body_obj,
    armature_obj=None,
    *,
    pose_ids=("arms_raised", "arm_overhead"),
    sim_steps=24,
    clearance_mm=3.0,
    inner_garments=None,
    auto_inner_garments=True,
    scene=None,
    view_layer=None,
    context=None,
):
    """Run progressive rest -> arm-overhead drape and bake clean corrective shape keys starting at value 0.0."""
    import bpy
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    from .cloth_body_eval import eval_body_rest_world
    from .cloth_fabric_settings import resolve_garment_fabric
    from .cloth_multilayer_sim import ClothLayerInput, solve_multilayer_cloth
    from .cloth_refit_align import infer_body_frame
    from .cloth_refit_correctives import create_pose_corrective_keys
    from .cloth_refit_pipeline import _mesh_world_arrays
    from .cloth_refit_poses import (
        apply_pose_definition_full, armature_bones_world, close_world_surface, eval_garment_world,
        eval_world_surface, muted_pose_constraints, restore_pose, smooth_rest_delta,
        snapshot_pose, world_push_to_rest_local,
    )
    from .cloth_refit_sim import make_bvh_body_query
    from .cloth_refit_weights import find_body_armature

    arm = armature_obj or find_body_armature(body_obj)
    if arm is None or arm.type != "ARMATURE":
        raise ValueError("bake_arm_raise_sleeve_correctives requires a rigged body_obj or explicit armature_obj")
    eff_scene = scene or getattr(bpy.context, "scene", None)
    eff_vl = view_layer or getattr(bpy.context, "view_layer", None)
    inner_objs = discover_inner_garments(garment_obj, body_obj, (), inner_garments, auto_inner_garments)

    b_rest, _be, _bt, _src = eval_body_rest_world(body_obj)
    frame = infer_body_frame(b_rest, armature_bones_world(arm))
    bone_roles = getattr(frame, "bone_roles", None) or {}
    g_rest_w, g_edges, g_tris = _mesh_world_arrays(garment_obj)
    eff_fab, overrides = resolve_garment_fabric(garment_obj, fallback="SILK_SATIN_88")
    cmask = np.ones(len(g_rest_w), dtype=bool)
    # Pin central torso core lightly during arm-raise sleeve drape while letting sleeves & shoulders flow freely.
    orient = getattr(frame, "orient", None)
    g_canon = orient.to_canonical(g_rest_w) if (orient is not None and not orient.is_canonical) else g_rest_w
    dx_norm = np.abs(g_canon[:, 0] - float(frame.center_x)) / max(float(frame.shoulder_half_x), 0.08)
    pin_w = np.clip((0.72 - dx_norm) / 0.32, 0.0, 1.0) * 0.65

    saved = snapshot_pose(arm, eff_scene)
    driver_reg, baked_keys, poses_done, max_delta_mm = {}, [], [], 0.0
    all_role_bones = [bn for bn in bone_roles.values() if bn]

    try:
        with muted_pose_constraints(arm, all_role_bones):
            for pid in pose_ids:
                bname, q_loc, role_quats = apply_pose_definition_full(arm, bone_roles, pid, saved[0], orient=orient)
                if not bname or q_loc is None:
                    continue
                if eff_vl is not None:
                    eff_vl.update()
                deps = bpy.context.evaluated_depsgraph_get()
                surf_b = eval_world_surface(body_obj, deps)
                try:
                    obs_v = [Vector(tuple(p)) for p in surf_b["verts_np"]]
                    obs_t = [tuple(int(i) for i in t) for t in surf_b["tris_np"]]
                finally:
                    close_world_surface(surf_b)
                for in_obj in inner_objs:
                    surf_i = eval_world_surface(in_obj, deps)
                    try:
                        iv, it = surf_i["verts_np"], surf_i["tris_np"]
                    finally:
                        close_world_surface(surf_i)
                    if len(iv) and len(it):
                        off = len(obs_v)
                        obs_v.extend(Vector(tuple(p)) for p in iv)
                        obs_t.extend((int(t[0]) + off, int(t[1]) + off, int(t[2]) + off) for t in it)
                bvh = BVHTree.FromPolygons(obs_v, obs_t, all_triangles=True)
                bq = make_bvh_body_query(bvh, (frame.center_x, frame.center_y))
                g_skinned, _g_tris_eval = eval_garment_world(garment_obj, deps)
                if len(g_skinned) != len(g_rest_w):
                    continue
                lyr = ClothLayerInput(
                    name=garment_obj.name, verts=g_skinned, edges=g_edges, tris=g_tris,
                    layer_order=2, fabric_preset=eff_fab, fabric_overrides=overrides,
                    pin_weights=pin_w, clearance_mm=float(clearance_mm),
                    pattern_verts=g_rest_w, drape_mode="PATTERN_PRESERVING",
                )
                solved_list, _rec = solve_multilayer_cloth([lyr], bq, substeps=max(6, int(sim_steps)), self_collision=True)
                push_w, d_stats = compute_sleeve_corrective_deltas(g_skinned, solved_list[0])
                max_delta_mm = max(max_delta_mm, float(d_stats["max_delta_mm"]))
                d_local = world_push_to_rest_local(garment_obj, arm, push_w, rest_world=g_rest_w, eval_world=g_skinned, edges=g_edges)
                d_local = smooth_rest_delta(d_local, g_edges, cmask, (), max_push_m=0.12)
                created = create_pose_corrective_keys(
                    garment_obj, arm, pid, bname, q_loc, d_local,
                    role_quats=role_quats, body_frame=frame, g_world_rest=g_rest_w,
                    driver_registry=driver_reg, context=context,
                )
                baked_keys.extend(created)
                poses_done.append(pid)
    finally:
        restore_pose(arm, eff_scene, saved, restore_frame=False)
        if eff_vl is not None:
            eff_vl.update()

    # Guarantee every baked corrective shape key starts strictly at 0.0 in rest pose!
    rest_zero = True
    sk = getattr(garment_obj.data, "shape_keys", None)
    if sk is not None:
        for kname in baked_keys:
            kb = sk.key_blocks.get(kname)
            if kb is not None:
                kb.value = 0.0
                if abs(float(kb.value)) > 1e-6:
                    rest_zero = False
    return {
        "garment": garment_obj.name, "poses_baked": poses_done, "shape_keys": baked_keys,
        "max_delta_mm": round(max_delta_mm, 2), "rest_values_zero": rest_zero,
        "inner_garments_used": [o.name for o in inner_objs],
    }
