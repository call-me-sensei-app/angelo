# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender mesh assembly, stage-safe shading, unified KES GPU simulation & snapshots for Pattern Graphs."""

import json
import math

import bmesh
import bpy
import numpy as np
from mathutils import Vector

from . import mesh_buffers
from .cloth_body_eval import eval_body_rest_world
from .cloth_fabric_kes import PANEL_FABRICS_PROP, read_panel_fabrics, resolve_directional_fabric, write_panel_fabrics
from .cloth_refit_align import infer_body_frame
from .cloth_refit_poses import armature_bones_world
from .cloth_refit_weights import find_body_armature
from .deformable_solver_colliders import _extract_evaluated_colliders, _make_evaluated_collider_query
from .garment_pattern_graph import (
    ensure_ccw_outline,
    place_panel_3d,
    remap_seams_for_panel_reversal,
    resolve_graph_seams,
    tessellate_panel_2d,
)
from .garment_pattern_graph_spec import PATTERN_GRAPH_PROP, PATTERN_SNAPSHOTS_PROP, SNAPSHOT_SK_PREFIX
from .garment_pattern_layout import align_patch_panels_to_parents, align_sleeve_caps_to_armholes
from .garment_pattern_sim import build_pattern_sim_session, simulate_pattern_graph_garment  # noqa: F401
from .garment_pattern_spec import PIECE_PHYSICS_PROP
from .garment_pattern_templates import inspect_pattern_graph_summary
from .garment_quad_transfer import compute_packed_pattern_uvs
from .garment_studio_spec import ATTR_PANEL_ID, PATTERN_META_PROP, UV_METRIC_NAME, UV_PACKED_NAME

_MANAGED_SHAPE_KEYS = frozenset(("Basis", "Angelo_PatternFlat", "Angelo_PatternPlaced"))


def _clean_asset_name(name):
    raw = str(name or "Custom Garment")
    if raw.startswith("__angelo_copy_"):
        parts = raw.split("_", 4)
        if len(parts) == 5 and parts[4]:
            raw = parts[4]
    return raw[:64]


def _body_frame_for(body_obj, armature_obj=None):
    if body_obj is None or body_obj.type != "MESH" or not body_obj.data.polygons:
        return None
    arm = armature_obj or find_body_armature(body_obj)
    b_world, _be, _bt, _src = eval_body_rest_world(body_obj)
    return infer_body_frame(b_world, armature_bones_world(arm))


def _create_fabric_material(mat_name, rgba, *, roughness=0.78, sheen=0.35, track_id=None):
    """Allocate a fresh private material (never mutates unrelated pre-existing scene materials)."""
    mat = bpy.data.materials.new(mat_name)
    if track_id is not None:
        track_id(mat)
    if getattr(mat, "node_tree", None) is None:
        mat.use_nodes = True
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if mat.node_tree else None
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = tuple(float(c) for c in rgba[:4])
        if "Roughness" in bsdf.inputs:
            bsdf.inputs["Roughness"].default_value = float(roughness)
        if "Sheen Weight" in bsdf.inputs:
            bsdf.inputs["Sheen Weight"].default_value = float(sheen)
    mat.diffuse_color = tuple(float(c) for c in rgba[:4])
    return mat


def sync_garment_fabric_materials(garment_obj, panel_names, panel_fabrics, *, track_id=None):
    """Synchronize visible Blender Principled BSDF material slots & polygon indices to ``panel_fabrics``."""
    mesh = getattr(garment_obj, "data", None)
    if mesh is None:
        return 0
    pid_attr = mesh.attributes.get(ATTR_PANEL_ID)
    poly_pids = None
    if pid_attr is not None and len(pid_attr.data) == len(mesh.polygons):
        poly_pids = np.empty(len(mesh.polygons), dtype=np.int32)
        pid_attr.data.foreach_get("value", poly_pids)
    g_clean = _clean_asset_name(garment_obj.name)
    mat_slots, pid_to_slot = [], {}
    for pid, pname in enumerate(panel_names):
        fab = panel_fabrics.get(pname) or resolve_directional_fabric("COTTON_JERSEY")
        rgba = tuple(round(float(c), 3) for c in fab["color"])
        rough = 0.32 if fab["fabric_preset"] in ("SATIN_WEAVE", "SILK_SATIN_88", "TECHNICAL_NYLON") else (
            0.48 if "LEATHER" in fab["fabric_preset"] else 0.82
        )
        sheen = 0.55 if fab["fabric_preset"] in ("COTTON_FLEECE", "COTTON_JERSEY", "RIB_KNIT", "WOOL_GABARDINE") else 0.20
        # Distinct material slot per pattern panel so panels remain selectable/distinguishable even on shared fabrics.
        mname = f"{g_clean}_{pname}_{fab['fabric_preset']}"[:63]
        pid_to_slot[pid] = len(mat_slots)
        mat_slots.append(_create_fabric_material(mname, rgba, roughness=rough, sheen=sheen, track_id=track_id))
    mesh.materials.clear()
    for mat in mat_slots:
        mesh.materials.append(mat)
    if poly_pids is not None:
        slots = [pid_to_slot.get(int(p), 0) for p in poly_pids]
        mesh.polygons.foreach_set("material_index", slots)
    mesh.update()
    return len(mat_slots)


def _layout_panels_2d(panel_meshes):
    gutter, cursor_x, cursor_y, row_h, max_row_w = 0.04, 0.0, 0.0, 0.0, 1.65
    offsets = []
    for pm in panel_meshes:
        pts = pm["pts_2d_m"]
        min_xy, max_xy = pts.min(axis=0), pts.max(axis=0)
        w, h = float(max_xy[0] - min_xy[0]), float(max_xy[1] - min_xy[1])
        if cursor_x > 0.0 and cursor_x + w > max_row_w:
            cursor_x, cursor_y, row_h = 0.0, cursor_y + row_h + gutter, 0.0
        offsets.append((cursor_x - float(min_xy[0]), cursor_y - float(min_xy[1])))
        cursor_x += w + gutter
        row_h = max(row_h, h)
    return offsets


def _orient_panel_tris_outward(pts_3d, tris, placement, frame):
    """Orient triangle winding outward across ALL triangles relative to the panel's true local axis."""
    if frame is None or len(tris) == 0:
        return tris
    p0, p1, p2 = pts_3d[tris[:, 0]], pts_3d[tris[:, 1]], pts_3d[tris[:, 2]]
    nrm = np.cross(p1 - p0, p2 - p0)
    tri_c = (p0 + p1 + p2) / 3.0
    pl = str(placement or "TORSO_FRONT").upper()
    if pl in ("ARM_L", "ARM_R", "CUFF_L", "CUFF_R", "LEG_L", "LEG_R"):
        # For cylindrical limbs, outward points radially away from the panel's own centroid axis!
        axis_c = pts_3d.mean(axis=0)
        out_v = tri_c - axis_c[None, :]
        if pl in ("LEG_L", "LEG_R"):
            out_v[:, 2] = 0.0
    elif pl in ("HOOD_L", "HOOD_R"):
        head_c = np.array([frame.center_x, frame.center_y + 0.03, frame.z_min + 0.90 * frame.height])
        out_v = tri_c - head_c[None, :]
    else:
        out_v = np.column_stack([tri_c[:, 0] - frame.center_x, tri_c[:, 1] - frame.center_y, np.zeros(len(tri_c))])
    score = float(np.sum(np.einsum("ij,ij->i", nrm, out_v)))
    return tris[:, [0, 2, 1]].copy() if score < 0.0 else tris


def _pushout_body_penetrations(all_3d, body_obj, *, view_layer=None, min_clr_m=0.007):
    """Ensure ZERO pattern vertices spawn inside the avatar collider before simulation frame 0."""
    if body_obj is None or body_obj.type != "MESH" or len(all_3d) == 0:
        return all_3d
    dg = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
    col_v, col_t = _extract_evaluated_colliders([body_obj], depsgraph=dg)
    if col_v is None or col_t is None or len(col_t) == 0:
        return all_3d
    bq = _make_evaluated_collider_query(col_v, col_t)
    np_pt, nn, sd = bq(all_3d)
    hit = sd < min_clr_m
    if np.any(hit):
        out = all_3d.copy()
        out[hit] = np_pt[hit] + nn[hit] * (min_clr_m + 0.002)
        return out
    return all_3d


def build_garment_mesh_from_graph(
    graph, scene, *, body_obj=None, armature_obj=None, existing_obj=None, name=None,
    collection=None, link_to_collection=True, track_id=None, view_layer=None,
):
    """Build or rebuild a Blender multi-panel garment mesh from a declarative 2D Pattern Graph."""
    panels = list(graph.get("panels") or ())
    if not panels:
        raise ValueError("Pattern graph requires at least 1 panel")
    if existing_obj is not None and existing_obj.type == "MESH" and existing_obj.data.shape_keys is not None:
        foreign = [kb.name for kb in existing_obj.data.shape_keys.key_blocks
                   if kb.name not in _MANAGED_SHAPE_KEYS and not kb.name.startswith(SNAPSHOT_SK_PREFIX)]
        if foreign:
            raise ValueError("Cannot rebuild topology while artist shape keys exist (%s); remove or bake them first" % ", ".join(foreign[:4]))

    res_mm = max(4.0, min(60.0, float(graph.get("mesh_resolution_mm") or 18.0)))
    g_name = _clean_asset_name(name or graph.get("name") or "Custom Garment")
    frame = _body_frame_for(body_obj, armature_obj)
    seams_work = [dict(s) for s in (graph.get("seams") or ())]

    panel_meshes, vert_cursor, seen_ids, panel_fabrics, grain_angles = [], 0, set(), {}, []
    for pid, panel in enumerate(panels):
        pid_str = str(panel["id"])
        if pid_str in seen_ids:
            raise ValueError("Duplicate pattern panel id %r" % (pid_str,))
        seen_ids.add(pid_str)
        norm_panel = dict(panel)
        ccw_pts, was_rev = ensure_ccw_outline(panel["outline_mm"], return_reversed=True)
        norm_panel["outline_mm"] = [list(p) for p in ccw_pts]
        if was_rev:
            seams_work = remap_seams_for_panel_reversal(seams_work, pid_str, len(ccw_pts))
        tess = tessellate_panel_2d(norm_panel, mesh_resolution_mm=res_mm)
        pts_3d = place_panel_3d(tess["pts_2d_m"], norm_panel, frame, panel_index=pid)
        tess["tris"] = _orient_panel_tris_outward(pts_3d, tess["tris"], norm_panel.get("placement"), frame)
        orient = getattr(frame, "orient", None)
        if orient is not None and not orient.is_canonical:
            pts_3d = orient.from_canonical(pts_3d)

        overrides = {k: norm_panel[k] for k in ("color", "elastic_shrink", "puckering") if norm_panel.get(k) is not None}
        if isinstance(norm_panel.get("fabric_overrides"), dict):
            overrides.update(norm_panel["fabric_overrides"])
        dir_fab = resolve_directional_fabric(
            norm_panel.get("fabric_preset") or "COTTON_JERSEY",
            behavior=norm_panel.get("behavior"), overrides=overrides,
        )
        panel_fabrics[pid_str] = dir_fab
        grain_angles.append(float(norm_panel.get("grain_angle_deg") or 0.0))
        panel_meshes.append({
            "id": pid_str, "pid": pid, "panel": norm_panel, "vert_offset": vert_cursor,
            "n_orig_edges": len(norm_panel["outline_mm"]), "pts_3d": pts_3d, "fabric": dir_fab, **tess,
        })
        vert_cursor += len(tess["pts_2d_m"])

    all_3d = np.vstack([pm["pts_3d"] for pm in panel_meshes])
    # Auto-detect front-view vs back-view U-axis convention on back/collar panels via cross-panel seams.
    if frame is not None and seams_work:
        orient = getattr(frame, "orient", None)
        graph_tmp = {"panels": [pm["panel"] for pm in panel_meshes], "seams": seams_work}
        base_sr = resolve_graph_seams(graph_tmp, panel_meshes, verts_3d=all_3d)
        for pm in panel_meshes:
            pl = str(pm["panel"].get("placement") or "").upper()
            if pl not in ("TORSO_BACK", "WAIST_BACK", "COLLAR"):
                continue
            pid_s = pm["id"]
            rel_cur = [sm["gap_mm"] for sm in base_sr["seam_metrics"]
                       if sm["seam_kind"] != "FOLD" and sm["panel_a"] != sm["panel_b"] and (sm["panel_a"] == pid_s or sm["panel_b"] == pid_s)]
            if not rel_cur or max(rel_cur) < 120.0:
                continue
            pts_mir = pm["pts_2d_m"].copy()
            u_mid = 0.5 * (float(pts_mir[:, 0].min()) + float(pts_mir[:, 0].max()))
            pts_mir[:, 0] = 2.0 * u_mid - pts_mir[:, 0]
            panel_mir = dict(pm["panel"])
            if panel_mir.get("outline_mm"):
                u_mid_mm = u_mid * 1000.0
                panel_mir["outline_mm"] = [
                    [2.0 * u_mid_mm - float(pt[0]), float(pt[1])]
                    for pt in reversed(panel_mir["outline_mm"])
                ]
            cand_3d = place_panel_3d(pts_mir, panel_mir, frame, panel_index=pm["pid"])
            if orient is not None and not orient.is_canonical:
                cand_3d_w = orient.from_canonical(cand_3d)
            else:
                cand_3d_w = cand_3d
            test_3d = all_3d.copy()
            off = pm["vert_offset"]
            test_3d[off:off + len(cand_3d_w)] = cand_3d_w
            cand_sr = resolve_graph_seams(graph_tmp, panel_meshes, verts_3d=test_3d)
            rel_cand = [sm["gap_mm"] for sm in cand_sr["seam_metrics"]
                        if sm["seam_kind"] != "FOLD" and sm["panel_a"] != sm["panel_b"] and (sm["panel_a"] == pid_s or sm["panel_b"] == pid_s)]
            if rel_cand and (sum(rel_cand) + 60.0 < sum(rel_cur)):
                pm["pts_3d"] = cand_3d_w
                pm["tris"] = _orient_panel_tris_outward(cand_3d, pm["tris"], pl, frame)
                all_3d = test_3d
                base_sr = cand_sr
        if align_patch_panels_to_parents(panel_meshes, seams_work, offset_m=0.006, orient_tris_fn=_orient_panel_tris_outward, frame=frame) > 0:
            all_3d = np.vstack([pm["pts_3d"] for pm in panel_meshes])
        if align_sleeve_caps_to_armholes(panel_meshes, seams_work, blend_factor=0.88) > 0:
            all_3d = np.vstack([pm["pts_3d"] for pm in panel_meshes])
    all_3d = _pushout_body_penetrations(all_3d, body_obj, view_layer=view_layer, min_clr_m=0.007)
    uv_offsets = _layout_panels_2d(panel_meshes)
    graph_norm = {"name": g_name, "mesh_resolution_mm": res_mm, "panels": [pm["panel"] for pm in panel_meshes], "seams": seams_work, **({"tailor_mesh_seams": list(graph["tailor_mesh_seams"])} if graph.get("tailor_mesh_seams") else {})}
    seam_res = resolve_graph_seams(graph_norm, panel_meshes, verts_3d=all_3d)

    all_uv = np.vstack([pm["pts_2d_m"] + np.array(off)[None, :] for pm, off in zip(panel_meshes, uv_offsets)])
    packed_uv, pack_scale = compute_packed_pattern_uvs(all_uv)

    bm = bmesh.new()
    uv_m_layer = bm.loops.layers.uv.new(UV_METRIC_NAME)
    uv_p_layer = bm.loops.layers.uv.new(UV_PACKED_NAME)
    bm_verts = [bm.verts.new(Vector(tuple(p))) for p in all_3d]
    face_panel_ids = []
    seam_vert_set = {int(v) for pair in seam_res["stitches"] for v in pair}

    for pm in panel_meshes:
        off = pm["vert_offset"]
        for tri in pm["tris"]:
            i0, i1, i2 = off + int(tri[0]), off + int(tri[1]), off + int(tri[2])
            try:
                f = bm.faces.new((bm_verts[i0], bm_verts[i1], bm_verts[i2]))
                f.smooth = True
                face_panel_ids.append(pm["pid"])
                for lp, vi in zip(f.loops, (i0, i1, i2)):
                    lp[uv_m_layer].uv = (float(all_uv[vi, 0]), float(all_uv[vi, 1]))
                    lp[uv_p_layer].uv = (float(packed_uv[vi, 0]), float(packed_uv[vi, 1]))
            except ValueError:
                pass

    if existing_obj is not None and existing_obj.type == "MESH":
        obj, mesh = existing_obj, existing_obj.data
        if mesh.shape_keys is not None:
            for kb in list(mesh.shape_keys.key_blocks)[1:]:
                obj.shape_key_remove(kb)
        mesh.materials.clear()
        bm.to_mesh(mesh)
        bm.free()
    else:
        mesh = bpy.data.meshes.new(g_name + "_Mesh")
        if track_id is not None:
            track_id(mesh)
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(g_name, mesh)
        if track_id is not None:
            track_id(obj)
        if collection is not None:
            collection.objects.link(obj)
        elif link_to_collection and scene is not None:
            scene.collection.objects.link(obj)

    pid_attr = mesh.attributes.get(ATTR_PANEL_ID)
    if pid_attr is not None:
        mesh.attributes.remove(pid_attr)
    pid_attr = mesh.attributes.new(name=ATTR_PANEL_ID, type="INT", domain="FACE")
    if len(face_panel_ids) == len(mesh.polygons):
        pid_attr.data.foreach_set("value", face_panel_ids)

    n_mats = sync_garment_fabric_materials(obj, [pm["id"] for pm in panel_meshes], panel_fabrics, track_id=track_id)

    if mesh.shape_keys is None or len(mesh.shape_keys.key_blocks) == 0:
        obj.shape_key_add(name="Basis", from_mix=False)
        if track_id is not None and mesh.shape_keys is not None:
            track_id(mesh.shape_keys)
    else:
        mesh.shape_keys.key_blocks[0].data.foreach_set("co", all_3d.astype(np.float32).ravel())
    sk_flat = obj.shape_key_add(name="Angelo_PatternFlat", from_mix=False)
    sk_flat.value = 0.0
    sk_flat.data.foreach_set("co", np.column_stack([all_uv[:, 0], np.zeros(len(all_uv)), all_uv[:, 1]]).astype(np.float32).ravel())
    sk_placed = obj.shape_key_add(name="Angelo_PatternPlaced", from_mix=False)
    sk_placed.value = 0.0
    sk_placed.data.foreach_set("co", all_3d.astype(np.float32).ravel())

    if seam_vert_set:
        vg_s = obj.vertex_groups.get("angelo_seam") or obj.vertex_groups.new(name="angelo_seam")
        vg_s.add(sorted(seam_vert_set), 1.0, "REPLACE")

    mesh[PATTERN_GRAPH_PROP] = json.dumps(graph_norm)
    write_panel_fabrics(mesh, panel_fabrics)
    per_panel_struct = {}
    for pm in panel_meshes:
        p_cfg = pm["panel"]
        if p_cfg.get("interlining") or p_cfg.get("anchor_weight") is not None:
            ent = {}
            if p_cfg.get("interlining"):
                ent["interlining"] = str(p_cfg["interlining"]).upper()
            if p_cfg.get("anchor_weight") is not None:
                ent["anchor_weight"] = float(p_cfg["anchor_weight"])
            per_panel_struct[pm["id"]] = ent
    if per_panel_struct:
        prev_pp = {}
        if PIECE_PHYSICS_PROP in mesh:
            try:
                prev_pp = json.loads(str(mesh[PIECE_PHYSICS_PROP]))
            except (ValueError, TypeError):
                prev_pp = {}
        cfg_pp = dict(prev_pp) if isinstance(prev_pp, dict) else {}
        merged_pp = dict(cfg_pp.get("per_panel") or {})
        merged_pp.update(per_panel_struct)
        cfg_pp["per_panel"] = merged_pp
        mesh[PIECE_PHYSICS_PROP] = json.dumps(cfg_pp)
    primary_fab = panel_meshes[0]["fabric"]["fabric_preset"]
    fwd_xy = [0.0, -1.0]
    orient = getattr(frame, "orient", None)
    if orient is not None:
        fx, fy, _fz = orient.world_vec_from_canonical_tuple(0.0, -1.0, 0.0)
        fwd_xy = [round(float(fx), 6), round(float(fy), 6)]
    weldable_st = seam_res.get("weldable_stitches", seam_res["stitches"])
    _btn_p = seam_res.get("button_pairs")
    _zip_p = seam_res.get("zipper_pairs")
    _cls_p = seam_res.get("closure_pairs")
    # Preserve or geometrically remap Tailor-authored mesh seams & allowances across retessellation (never bind stale global indices!).
    from .studios.tailor.seam_remap import remap_tailor_allowances, remap_tailor_mesh_seams
    orig_t_seams = [s for s in (graph_norm.get("tailor_mesh_seams") or ()) if isinstance(s, dict)]
    t_seams_in = remap_tailor_mesh_seams(orig_t_seams, panel_meshes, uv_offsets, len(mesh.vertices), res_mm)
    if orig_t_seams or t_seams_in:
        graph_norm["tailor_mesh_seams"] = t_seams_in
        mesh[PATTERN_GRAPH_PROP] = json.dumps(graph_norm)
    remap_tailor_allowances(mesh, t_seams_in, seam_res, len(mesh.vertices))
    out_sp, out_spids = [[int(a), int(b)] for a, b in weldable_st], list(seam_res.get("weldable_seam_ids") or ())
    has_spids = (len(out_spids) == len(out_sp))
    out_sim, out_srest, out_sscale = [[int(a), int(b)] for a, b in seam_res["stitches"]], [round(float(r), 5) for r in seam_res["stitch_rest"]], [round(float(s), 4) for s in seam_res["stitch_scale"]]
    out_sids, out_skinds, out_trec = list(seam_res.get("stitch_seam_ids") or ()), list(seam_res.get("stitch_kinds") or ()), {}
    if t_seams_in:
        seen_sp = {(min(p[0], p[1]), max(p[0], p[1])) for p in out_sp}
        seen_sim = {(min(p[0], p[1]), max(p[0], p[1])) for p in out_sim}
        for ts in t_seams_in:
            tid, valid_ps = str(ts.get("id") or ""), list(ts.get("pairs") or ())
            if not valid_ps or not tid: continue
            out_trec[tid] = dict(ts, pairs=valid_ps)
            tkind = str(ts.get("seam_kind") or "STITCH").upper()
            for a, b in valid_ps:
                ek = (min(a, b), max(a, b))
                if ek not in seen_sp:
                    seen_sp.add(ek); out_sp.append([a, b])
                    if has_spids: out_spids.append(tid)
                if ek not in seen_sim:
                    seen_sim.add(ek); out_sim.append([a, b]); out_srest.append(0.0); out_sscale.append(1.0); out_sids.append(tid); out_skinds.append(tkind)
    mesh[PATTERN_META_PROP] = json.dumps({
        "block": "CUSTOM_GRAPH", "fabric_preset": primary_fab,
        "layer_order": int(panel_meshes[0]["panel"].get("layer_order") or 1),
        "panel_names": [pm["id"] for pm in panel_meshes], "grain_angles_deg": grain_angles,
        "seam_pairs": out_sp,
        "seam_pair_ids": out_spids,
        "closure_pairs": list(_cls_p) if _cls_p is not None else [],
        "button_pairs": [[int(a), int(b)] for a, b in (_btn_p if _btn_p is not None else ())],
        "zipper_pairs": [[int(a), int(b)] for a, b in (_zip_p if _zip_p is not None else ())],
        "sim_stitches": out_sim,
        "stitch_rest": out_srest,
        "stitch_scale": out_sscale,
        "stitch_seam_ids": out_sids,
        "stitch_kinds": out_skinds,
        "tailor_seam_records": out_trec,
        "vert_puckering": {str(k): round(float(v), 3) for k, v in seam_res["vert_puckering"].items()},
        "fold_edge_angles": {f"{a},{b}": round(float(v), 4) for (a, b), v in seam_res["fold_edge_angles"].items()},
        "fold_edge_weights": {f"{a},{b}": round(float(v), 3) for (a, b), v in (seam_res.get("fold_edge_weights") or {}).items()},
        "seam_edge_elastic": {f"{a},{b}": round(float(v), 4) for (a, b), v in seam_res["seam_edge_elastic"].items()},
        "tailor_seams": [sm["tailor_seam"] for sm in seam_res["seam_metrics"] if sm.get("tailor_seam")],
        "uv_pack_scale": pack_scale, "seams_welded": False, "forward_xy": fwd_xy,
    })
    mesh.update()
    return obj, {
        "name": obj.name, "vert_count": len(mesh.vertices), "tri_count": len(mesh.polygons),
        "panel_count": len(panel_meshes), "fabric_count": n_mats,
        "seam_count": len(seam_res["seam_metrics"]), "stitch_pair_count": int(len(seam_res["stitches"])),
        "seam_metrics": seam_res["seam_metrics"], **inspect_pattern_graph_summary(graph_norm),
    }


def manage_pattern_snapshots(garment_obj, mode="LIST", snapshot_name=None, *, scene=None, body_obj=None, track_id=None):
    """Save, restore (topology-aware!), list, or delete named 2D+3D garment snapshots on ``garment_obj``."""
    mesh = garment_obj.data
    snaps = json.loads(str(mesh.get(PATTERN_SNAPSHOTS_PROP, "{}"))) if PATTERN_SNAPSHOTS_PROP in mesh else {}
    mode_u = str(mode or "LIST").upper()
    if mode_u == "LIST":
        return {"mode": mode_u, "snapshots": sorted(snaps.keys()), "count": len(snaps)}
    sname = str(snapshot_name or "").strip()[:48]
    if not sname:
        raise ValueError("Snapshot name must not be empty")
    sk_name = SNAPSHOT_SK_PREFIX + sname
    if mode_u == "SAVE":
        if mesh.shape_keys is None:
            garment_obj.shape_key_add(name="Basis", from_mix=False)
            if track_id is not None and mesh.shape_keys is not None:
                track_id(mesh.shape_keys)
        sk = mesh.shape_keys.key_blocks.get(sk_name) or garment_obj.shape_key_add(name=sk_name, from_mix=False)
        sk.value = 0.0
        co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh_buffers.read_positions(mesh, co)
        sk.data.foreach_set("co", co)
        snaps[sname] = {
            "shape_key": sk_name, "vert_count": len(mesh.vertices),
            "co": [round(float(v), 5) for v in co.tolist()],
            "graph": str(mesh.get(PATTERN_GRAPH_PROP, "")),
            "panel_fabrics": str(mesh.get(PANEL_FABRICS_PROP, "")),
        }
        mesh[PATTERN_SNAPSHOTS_PROP] = json.dumps(snaps)
        return {"mode": mode_u, "snapshot": sname, "snapshots": sorted(snaps.keys()), "vert_count": len(mesh.vertices)}
    if mode_u == "RESTORE":
        entry = snaps.get(sname)
        if entry is None:
            raise ValueError("Snapshot %r not found (available: %s)" % (sname, sorted(snaps.keys())))
        saved_graph_raw = entry.get("graph") or ""
        saved_co = entry.get("co")
        sk = mesh.shape_keys.key_blocks.get(entry["shape_key"]) if mesh.shape_keys is not None else None
        if sk is not None and len(sk.data) == len(mesh.vertices):
            co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            sk.data.foreach_get("co", co)
            mesh_buffers.write_positions(mesh, co)
            mesh.shape_keys.key_blocks[0].data.foreach_set("co", co)
        elif saved_graph_raw:
            # Topology changed since snapshot: rebuild cleanly from stored graph, then apply saved 3D coords if matching!
            build_garment_mesh_from_graph(
                json.loads(saved_graph_raw), scene, body_obj=body_obj,
                existing_obj=garment_obj, name=garment_obj.name, track_id=track_id,
            )
            if saved_co and len(saved_co) == len(mesh.vertices) * 3:
                co_a = np.asarray(saved_co, dtype=np.float32)
                mesh_buffers.write_positions(mesh, co_a)
                if mesh.shape_keys is not None and len(mesh.shape_keys.key_blocks) > 0:
                    mesh.shape_keys.key_blocks[0].data.foreach_set("co", co_a)
        else:
            raise ValueError("Snapshot %r has neither matching shape key nor stored pattern graph" % (sname,))
        if saved_graph_raw:
            mesh[PATTERN_GRAPH_PROP] = saved_graph_raw
        if entry.get("panel_fabrics"):
            mesh[PANEL_FABRICS_PROP] = entry["panel_fabrics"]
        mesh[PATTERN_SNAPSHOTS_PROP] = json.dumps(snaps)
        mesh.update()
        return {"mode": mode_u, "snapshot": sname, "restored": True}
    if mode_u == "DELETE":
        entry = snaps.pop(sname, None)
        if entry is None:
            raise ValueError("Snapshot %r not found" % (sname,))
        sk = mesh.shape_keys.key_blocks.get(entry["shape_key"]) if mesh.shape_keys is not None else None
        if sk is not None:
            garment_obj.shape_key_remove(sk)
        mesh[PATTERN_SNAPSHOTS_PROP] = json.dumps(snaps)
        return {"mode": mode_u, "snapshot": sname, "deleted": True, "snapshots": sorted(snaps.keys())}
    raise ValueError("Unknown snapshot_mode %r" % (mode,))
