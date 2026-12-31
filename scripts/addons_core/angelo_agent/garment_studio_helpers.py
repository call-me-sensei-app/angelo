# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared Blender-side helpers for Garment Studio pipeline (flat UV rest extraction, closure remap, damage audit)."""

import json


def extract_flat_pattern_rest(garment_obj, g_verts, uv_metric_name="UVMap"):
    """Read true flat metric rest positions & 2D UVs from ``Paper_mm`` / ``UVMap`` whenever un-split."""
    import numpy as np

    mesh = garment_obj.data
    n = len(g_verts)
    if n == 0 or not mesh.uv_layers:
        return g_verts, None, "STANDARD"
    uv_layer = mesh.uv_layers.get("Paper_mm") or mesh.uv_layers.get(uv_metric_name)
    if uv_layer is None:
        return g_verts, None, "STANDARD"

    u_min = np.full(n, 1e18, dtype=np.float64)
    u_max = np.full(n, -1e18, dtype=np.float64)
    v_min = np.full(n, 1e18, dtype=np.float64)
    v_max = np.full(n, -1e18, dtype=np.float64)
    uv_acc = np.zeros((n, 2), dtype=np.float64)
    cnt = np.zeros(n, dtype=np.int32)
    for poly in mesh.polygons:
        for li in poly.loop_indices:
            vi = mesh.loops[li].vertex_index
            if 0 <= vi < n:
                u, v = float(uv_layer.data[li].uv[0]), float(uv_layer.data[li].uv[1])
                uv_acc[vi, 0] += u
                uv_acc[vi, 1] += v
                cnt[vi] += 1
                if u < u_min[vi]:
                    u_min[vi] = u
                if u > u_max[vi]:
                    u_max[vi] = u
                if v < v_min[vi]:
                    v_min[vi] = v
                if v > v_max[vi]:
                    v_max[vi] = v
    if not np.all(cnt > 0):
        return g_verts, None, "STANDARD"
    uv_2d = uv_acc / cnt[:, None]
    if not np.all(np.isfinite(uv_2d)):
        return g_verts, None, "STANDARD"
    span = float(max(np.ptp(uv_2d[:, 0]), np.ptp(uv_2d[:, 1])))
    if span < 0.03 or span > 8.0:
        return g_verts, None, "STANDARD"
    has_split = bool(np.any((u_max - u_min) > 1e-4) or np.any((v_max - v_min) > 1e-4))
    if not has_split:
        flat_3d = np.column_stack([uv_2d[:, 0], np.zeros(n, dtype=np.float64), uv_2d[:, 1]])
        return flat_3d, uv_2d, "PATTERN_PRESERVING"
    sks = mesh.shape_keys.key_blocks if mesh.shape_keys is not None else None
    if sks is not None and "Angelo_PatternPlaced" in sks and len(sks["Angelo_PatternPlaced"].data) == n:
        mw = np.asarray(garment_obj.matrix_world, dtype=np.float64)
        placed = np.array([tuple(p.co) for p in sks["Angelo_PatternPlaced"].data], dtype=np.float64)
        return placed @ mw[:3, :3].T + mw[:3, 3], uv_2d, "PATTERN_PRESERVING"
    return g_verts, uv_2d, "STANDARD"


def read_fastener_pairs(garment_obj):
    raw = garment_obj.data.get("angelo_fastener_pairs")
    if not raw:
        return ()
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, list) else ()
    except (ValueError, TypeError):
        return ()


def _remap_edge_dict(raw_map, map_v, merge_fn):
    out = {}
    for k, val in (raw_map or {}).items():
        parts = str(k).split(",")
        if len(parts) != 2:
            continue
        na, nb = map_v(parts[0]), map_v(parts[1])
        if na is None or nb is None or na == nb:
            continue
        nk = f"{na},{nb}" if na < nb else f"{nb},{na}"
        fv = float(val)
        out[nk] = merge_fn(out[nk], fv) if nk in out else fv
    return out


def remap_garment_meta_after_weld(garment_obj, meta, old_to_new):
    """Remap every vertex-index-bearing key in ``meta`` and on ``garment_obj.data`` via exact ``old_to_new``."""
    if old_to_new is None:
        return meta
    mesh = getattr(garment_obj, "data", None) if garment_obj is not None else None
    n_new = len(mesh.vertices) if mesh is not None else None
    n_old = len(old_to_new)

    def _map_v(raw_i):
        try:
            i = int(raw_i)
        except (TypeError, ValueError):
            return None
        if i < 0 or i >= n_old:
            return None
        nv = int(old_to_new[i])
        if nv < 0 or (n_new is not None and nv >= n_new):
            return None
        return nv

    if isinstance(meta, dict):
        if "seam_pairs" in meta and isinstance(meta["seam_pairs"], list):
            raw_ids = meta.get("seam_pair_ids")
            has_ids = isinstance(raw_ids, list) and len(raw_ids) > 0
            new_pairs, new_ids = [], []
            for idx, entry in enumerate(meta["seam_pairs"]):
                if isinstance(entry, dict) and "a" in entry and "b" in entry:
                    na, nb = _map_v(entry["a"]), _map_v(entry["b"])
                    if na is None or nb is None or na == nb:
                        continue
                    item = dict(entry)
                    item["a"], item["b"] = na, nb
                elif isinstance(entry, dict) and "button_vert" in entry and "hole_vert" in entry:
                    na, nb = _map_v(entry["button_vert"]), _map_v(entry["hole_vert"])
                    if na is None or nb is None or na == nb:
                        continue
                    item = dict(entry)
                    item["button_vert"], item["hole_vert"] = na, nb
                elif isinstance(entry, (list, tuple)) and len(entry) >= 2:
                    na, nb = _map_v(entry[0]), _map_v(entry[1])
                    if na is None or nb is None or na == nb:
                        continue
                    item = [na, nb, *entry[2:]]
                else:
                    continue
                new_pairs.append(item)
                if has_ids:
                    new_ids.append(raw_ids[idx] if idx < len(raw_ids) else "seam")
            meta["seam_pairs"] = new_pairs
            if has_ids:
                meta["seam_pair_ids"] = new_ids

        def _remap_pair_entry(pair):
            if isinstance(pair, dict) and "a" in pair and "b" in pair:
                na, nb = _map_v(pair["a"]), _map_v(pair["b"])
                if na is not None and nb is not None and na != nb:
                    d = dict(pair); d["a"], d["b"] = na, nb; return d
            elif isinstance(pair, dict) and "button_vert" in pair and "hole_vert" in pair:
                na, nb = _map_v(pair["button_vert"]), _map_v(pair["hole_vert"])
                if na is not None and nb is not None and na != nb:
                    d = dict(pair); d["button_vert"], d["hole_vert"] = na, nb; return d
            elif isinstance(pair, (list, tuple)) and len(pair) >= 2:
                na, nb = _map_v(pair[0]), _map_v(pair[1])
                if na is not None and nb is not None and na != nb:
                    return [na, nb, *pair[2:]]
            return None

        if "sim_stitches" in meta and isinstance(meta["sim_stitches"], list):
            pkeys = ("stitch_rest", "stitch_scale", "stitch_seam_ids", "stitch_kinds")
            present = {k: meta[k] for k in pkeys if isinstance(meta.get(k), list)}
            new_st = []
            new_par = {k: [] for k in present}
            for idx, pair in enumerate(meta["sim_stitches"]):
                rem_p = _remap_pair_entry(pair)
                if rem_p is None:
                    continue
                new_st.append(rem_p)
                for k, src in present.items():
                    if idx < len(src):
                        new_par[k].append(src[idx])
            meta["sim_stitches"] = new_st
            for k, vals in new_par.items():
                meta[k] = vals

        for key in ("button_pairs", "zipper_pairs", "closure_pairs"):
            if key in meta and isinstance(meta[key], list):
                rem = []
                for pair in meta[key]:
                    rem_p = _remap_pair_entry(pair)
                    if rem_p is not None:
                        rem.append(rem_p)
                meta[key] = rem

        if isinstance(meta.get("fold_edge_angles"), dict):
            meta["fold_edge_angles"] = _remap_edge_dict(
                meta["fold_edge_angles"], _map_v, lambda a, b: b if abs(b) > abs(a) else a,
            )
        if isinstance(meta.get("fold_edge_weights"), dict):
            meta["fold_edge_weights"] = _remap_edge_dict(meta["fold_edge_weights"], _map_v, max)
        if isinstance(meta.get("seam_edge_elastic"), dict):
            meta["seam_edge_elastic"] = _remap_edge_dict(
                meta["seam_edge_elastic"], _map_v, lambda a, b: b if abs(b - 1.0) > abs(a - 1.0) else a,
            )
        if isinstance(meta.get("vert_puckering"), dict):
            new_puck = {}
            for k, val in meta["vert_puckering"].items():
                nv = _map_v(k)
                if nv is None:
                    continue
                nk = str(nv)
                fv = float(val)
                new_puck[nk] = max(new_puck[nk], fv) if nk in new_puck else fv
            meta["vert_puckering"] = new_puck

    if mesh is not None and "angelo_fastener_pairs" in mesh:
        raw_fp = mesh.get("angelo_fastener_pairs")
        if raw_fp:
            try:
                fp_list = json.loads(str(raw_fp))
            except (ValueError, TypeError):
                fp_list = None
            if isinstance(fp_list, list):
                g_name = getattr(garment_obj, "name", "")
                new_fp = []
                for item in fp_list:
                    if not isinstance(item, dict) or "button_vert" not in item or "hole_vert" not in item:
                        continue
                    na = _map_v(item["button_vert"])
                    same_obj = (not item.get("partner")) or (str(item.get("partner")) == str(g_name))
                    nb = _map_v(item["hole_vert"]) if same_obj else int(item["hole_vert"])
                    if na is None or nb is None or (same_obj and na == nb):
                        continue
                    ent = dict(item)
                    ent["button_vert"], ent["hole_vert"] = na, nb
                    new_fp.append(ent)
                mesh["angelo_fastener_pairs"] = json.dumps(new_fp)

    if mesh is not None and "angelo_fold_lines" in mesh:
        raw_fl = mesh.get("angelo_fold_lines")
        if raw_fl:
            try:
                fl_list = json.loads(str(raw_fl))
            except (ValueError, TypeError):
                fl_list = None
            if isinstance(fl_list, list):
                new_fl = []
                for entry in fl_list:
                    if not isinstance(entry, dict):
                        continue
                    ent = dict(entry)
                    if isinstance(entry.get("edges"), list):
                        rem_e, seen_e = [], set()
                        for pair in entry["edges"]:
                            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                                na, nb = _map_v(pair[0]), _map_v(pair[1])
                                if na is not None and nb is not None and na != nb:
                                    ek = (na, nb) if na < nb else (nb, na)
                                    if ek not in seen_e:
                                        seen_e.add(ek)
                                        rem_e.append([ek[0], ek[1]])
                        ent["edges"] = rem_e
                    new_fl.append(ent)
                mesh["angelo_fold_lines"] = json.dumps(new_fl)
    return meta


def remap_closures_after_weld(garment_obj, meta, pre_coords):
    """Legacy fallback remapping button/zipper/closure pairs by nearest post-weld coordinates."""
    import numpy as np

    n_new = len(garment_obj.data.vertices)
    if n_new == 0 or not len(pre_coords):
        return
    new_co = np.array([[v.co.x, v.co.y, v.co.z] for v in garment_obj.data.vertices], dtype=np.float64)
    old_to_new = [int(np.argmin(np.sum((new_co - pre_coords[i][None, :]) ** 2, axis=1))) for i in range(len(pre_coords))]
    remap_garment_meta_after_weld(garment_obj, meta, old_to_new)


def discover_inner_garments(garment_obj, body_obj, stacked_garments=(), inner_garments=None, auto_inner_garments=True):
    """Collect explicit or scene-tagged ``angelo_inner_garment`` obstacle meshes (e.g. kimono undersleeve)."""
    import bpy

    skip = {garment_obj, body_obj, *stacked_garments}
    found, seen = [], set()
    for obj in inner_garments or ():
        if obj is not None and obj.type == "MESH" and obj not in skip and obj not in seen and len(obj.data.polygons):
            found.append(obj)
            seen.add(obj)
    if auto_inner_garments:
        scene = getattr(bpy.context, "scene", None)
        for obj in (list(scene.objects) if scene is not None else ()):
            if obj.type == "MESH" and obj not in skip and obj not in seen and bool(obj.get("angelo_inner_garment")) and len(obj.data.polygons):
                found.append(obj)
                seen.add(obj)
    return found


def make_juban_material(name, color, *, track_id=None):
    """Build a soft close-fitting kimono juban Principled BSDF fabric material."""
    import bpy

    rgba = tuple(float(c) for c in color[:4]) if len(color) >= 4 else (float(color[0]), float(color[1]), float(color[2]), 1.0)
    mat = bpy.data.materials.new(f"{name}_JubanMat"[:63])
    if track_id is not None:
        track_id(mat)
    if getattr(mat, "node_tree", None) is None:
        mat.use_nodes = True
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if mat.node_tree else None
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = rgba
        if "Roughness" in bsdf.inputs:
            bsdf.inputs["Roughness"].default_value = 0.62
        if "Sheen Weight" in bsdf.inputs:
            bsdf.inputs["Sheen Weight"].default_value = 0.45
    mat.diffuse_color = rgba
    return mat
