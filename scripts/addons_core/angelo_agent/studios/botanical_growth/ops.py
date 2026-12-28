# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``botanical_growth_ops`` (vines/ivy/roots/trees, pruning, seasons & PP2 wind)."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import time

from .._shared.fingerprint import stable_input_hash, stamp_angelo_gen_tag
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from ...v300_path_guard import require_write_path
from .spec import BOTANICAL_GROWTH_SCHEMA

_ALLOWED_KEYS = frozenset(BOTANICAL_GROWTH_SCHEMA["properties"].keys())
_BG_PROP = "angelo_botanical_growth_v1"
_PRUNE_ATTR = "Angelo_BG_PruneMask"


def _make_world_bvh(host_obj):
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    if host_obj is None or host_obj.type != "MESH":
        return None, None
    mesh = host_obj.data
    mesh.calc_loop_triangles()
    mw = host_obj.matrix_world
    verts = [mw @ v.co for v in mesh.vertices]
    tris = [tuple(lt.vertices) for lt in mesh.loop_triangles]
    if not tris:
        return None, None
    bvh = BVHTree.FromPolygons(verts, tris, all_triangles=True)

    def _raycast(origin, direction, max_dist):
        loc, nrm, _idx, dist = bvh.ray_cast(Vector(origin), Vector(direction).normalized(), float(max_dist))
        if loc is None:
            return None, None, float("inf")
        return (loc.x, loc.y, loc.z), (nrm.x, nrm.y, nrm.z), float(dist)

    def _nearest(point):
        loc, nrm, _idx, dist = bvh.find_nearest(Vector(point))
        if loc is None:
            return None, None, float("inf")
        return (loc.x, loc.y, loc.z), (nrm.x, nrm.y, nrm.z), float(dist)

    return _raycast, _nearest


def _ensure_season_materials(obj, season="SUMMER", snow_amount=0.5):
    import bpy
    from .solver import SEASON_PALETTES

    pal = SEASON_PALETTES.get(str(season).upper(), SEASON_PALETTES["SUMMER"])
    bark_name = f"Angelo_BG_Bark_{obj.name}"
    leaf_name = f"Angelo_BG_Leaf_{obj.name}"
    bark_mat = bpy.data.materials.get(bark_name) or bpy.data.materials.new(bark_name)
    bark_mat.use_nodes = True
    bsdf_b = next((n for n in bark_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf_b:
        bsdf_b.inputs["Base Color"].default_value = (0.18, 0.12, 0.08, 1.0)
        bsdf_b.inputs["Roughness"].default_value = 0.82

    leaf_mat = bpy.data.materials.get(leaf_name) or bpy.data.materials.new(leaf_name)
    leaf_mat.use_nodes = True
    bsdf_l = next((n for n in leaf_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf_l:
        r, g, b = pal["leaf_rgb"]
        sm = pal["snow_mix"] * float(snow_amount)
        bsdf_l.inputs["Base Color"].default_value = (
            r * (1.0 - sm) + 0.92 * sm,
            g * (1.0 - sm) + 0.94 * sm,
            b * (1.0 - sm) + 0.97 * sm,
            1.0,
        )
        bsdf_l.inputs["Roughness"].default_value = float(pal["roughness"])

    if len(obj.data.materials) == 0:
        obj.data.materials.append(bark_mat)
    if len(obj.data.materials) < 2:
        obj.data.materials.append(leaf_mat)
    return bark_mat, leaf_mat


def apply_botanical_growth_ops(context, operation):
    """Execute ``botanical_growth_ops`` live."""
    import bpy
    import numpy as np
    from . import solver

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "botanical_growth_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    dry_run = bool(p.get("dry_run", False))
    seed = int(p.get("seed", 7))
    gname = str(p.get("target_object") or p.get("growth_name") or "Angelo_Botanical_Vine")
    obj = bpy.data.objects.get(gname) if bpy else None

    if op in {"INSPECT", "DIAGNOSE"}:
        meta = json.loads(obj[_BG_PROP]) if (obj is not None and isinstance(obj.get(_BG_PROP), str)) else {}
        return make_measured_receipt(
            "botanical_growth_ops", op,
            measured={
                "target": gname,
                "exists": obj is not None,
                "mode": meta.get("mode"),
                "strands": len(meta.get("strands") or ()),
                "total_length_m": meta.get("total_length_m", 0.0),
                "adhesion_ratio": meta.get("adhesion_ratio", 0.0),
                "season": meta.get("season", "SUMMER"),
                "leaves": meta.get("leaf_count", 0),
                "has_prune_mask": bool(obj and obj.type == "MESH" and _PRUNE_ATTR in obj.data.attributes),
            },
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "GROW":
        host = bpy.data.objects.get(str(p["host_object"])) if p.get("host_object") else None
        ray_fn, near_fn = _make_world_bvh(host)
        seed_pt = p.get("seed_point")
        seed_mask_name = str(p.get("seed_mask") or "").strip()
        if seed_pt is None and seed_mask_name and host is not None and host.type == "MESH":
            thresh = float(p.get("seed_mask_threshold", 0.25))
            ev = host.evaluated_get(bpy.context.evaluated_depsgraph_get())
            emesh = ev.to_mesh()
            try:
                attr = emesh.attributes.get(seed_mask_name)
                if attr is not None and attr.domain == "POINT" and attr.data_type == "FLOAT" and len(emesh.vertices):
                    vals = np.empty(len(emesh.vertices), dtype=np.float32)
                    attr.data.foreach_get("value", vals)
                    cands = np.nonzero(vals >= thresh)[0]
                    if len(cands) > 0:
                        co = np.empty(len(emesh.vertices) * 3, dtype=np.float32)
                        emesh.vertices.foreach_get("co", co)
                        mw = np.array(host.matrix_world, dtype=np.float64)
                        wpos = co.reshape(-1, 3)[cands].astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
                        # Deterministically pick a strongly-masked vertex near the base of the masked region.
                        order = np.lexsort((wpos[:, 2], -vals[cands]))
                        pick = wpos[order[seed % min(len(order), 8)]]
                        if near_fn is not None:
                            loc, nrm, _dist = near_fn(pick.tolist())
                            if loc is not None and nrm is not None:
                                rad_s = float(p.get("base_radius_m", 0.025)) + 0.002
                                seed_pt = [loc[0] + nrm[0] * rad_s, loc[1] + nrm[1] * rad_s, loc[2] + nrm[2] * rad_s]
                        if seed_pt is None:
                            seed_pt = pick.tolist()
            finally:
                ev.to_mesh_clear()
        if seed_pt is None:
            if host is not None and host.type == "MESH":
                from mathutils import Vector

                # Seed on outer host surface (bottom front face) rather than interior origin so vines climb outside!
                wbb = [host.matrix_world @ Vector(c) for c in host.bound_box]
                cx = 0.5 * (min(v.x for v in wbb) + max(v.x for v in wbb))
                min_y = min(v.y for v in wbb)
                min_z = min(v.z for v in wbb)
                probe_pt = [cx, min_y - 0.05, min_z + 0.05]
                if near_fn is not None:
                    loc, nrm, _dist = near_fn(probe_pt)
                    if loc is not None and nrm is not None:
                        rad_s = float(p.get("base_radius_m", 0.025)) + 0.002
                        seed_pt = [loc[0] + nrm[0] * rad_s, loc[1] + nrm[1] * rad_s, loc[2] + nrm[2] * rad_s]
                    else:
                        seed_pt = probe_pt
                else:
                    seed_pt = probe_pt
            else:
                seed_pt = [0.0, 0.0, 0.0]

        res = solver.grow_botanical_strands(
            mode=str(p.get("mode", "IVY")),
            seed_point=seed_pt,
            strand_count=int(p.get("strand_count", 5)),
            steps=int(p.get("steps", 48)),
            step_length_m=float(p.get("step_length_m", 0.08)),
            adhesion_m=float(p.get("adhesion_m", 0.12)),
            phototropism=float(p.get("phototropism", 0.65)),
            gravity=float(p.get("gravity", 0.15)),
            branch_prob=float(p.get("branch_prob", 0.12)),
            base_radius_m=float(p.get("base_radius_m", 0.025)),
            seed=seed,
            surface_raycast=ray_fn,
            surface_nearest=near_fn,
        )
        verts, faces, uvs, elem_ids = solver.build_strand_tube_mesh_data(res["strands"])
        changed = []
        if not dry_run:
            if obj is None or obj.type != "MESH":
                mesh = bpy.data.meshes.new(gname)
                obj = bpy.data.objects.new(gname, mesh)
                scene.collection.objects.link(obj)
            else:
                mesh = obj.data
                mesh.clear_geometry()
            mesh.from_pydata(verts, [], faces)
            mesh.update()
            uv_layer = mesh.uv_layers.get("UVMap") or mesh.uv_layers.new(name="UVMap")
            if len(uvs) == len(mesh.loops):
                uv_layer.data.foreach_set("uv", np.asarray(uvs, dtype=np.float32).ravel())
            elem_attr = mesh.attributes.get("Angelo_BG_ElemId") or mesh.attributes.new("Angelo_BG_ElemId", "INT", "POINT")
            if len(elem_ids) == len(mesh.vertices):
                elem_attr.data.foreach_set("value", np.asarray(elem_ids, dtype=np.int32))
            _ensure_season_materials(obj, season=str(p.get("season", "SUMMER")), snow_amount=float(p.get("snow_amount", 0.5)))
            meta = {
                "mode": str(p.get("mode", "IVY")).upper(),
                "strands": res["strands"],
                "total_length_m": res["total_length_m"],
                "adhesion_ratio": res["adhesion_ratio"],
                "max_gap_mm": res["max_gap_mm"],
                "season": str(p.get("season", "SUMMER")).upper(),
                "snow_amount": float(p.get("snow_amount", 0.5)),
                "leaf_count": 0,
            }
            obj[_BG_PROP] = json.dumps(meta, sort_keys=True)
            stamp_angelo_gen_tag(obj, studio="botanical_growth", gen_id=gname, input_hash=stable_input_hash(p))
            changed.append(obj.name)

        return make_measured_receipt(
            "botanical_growth_ops", op,
            measured={
                "dry_run": dry_run,
                "target": gname,
                "mode": str(p.get("mode", "IVY")).upper(),
                "strands": res["strand_count"],
                "length_m": res["total_length_m"],
                "adhesion_ratio": res["adhesion_ratio"],
                "max_gap_mm": res["max_gap_mm"],
                "verts": len(verts),
                "faces": len(faces),
            },
            changed=changed,
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if obj is None or obj.type != "MESH":
        return make_error_receipt("botanical_growth_ops", "MISSING_MESH", f"Botanical object '{gname}' not found.", field="target_object")

    if op == "PRUNE":
        center = np.asarray(p.get("prune_center") or [0.0, 0.0, 1.0], dtype=np.float64)
        rad = max(float(p.get("prune_radius_m", 0.5)), 0.01)
        mesh = obj.data
        n_v = len(mesh.vertices)
        co = np.empty(n_v * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", co)
        mw = np.array(obj.matrix_world, dtype=np.float64)
        wpos = co.reshape(n_v, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
        new_mask = np.linalg.norm(wpos - center[None, :], axis=1) <= rad
        existing = np.zeros(n_v, dtype=bool)
        ex_attr = mesh.attributes.get(_PRUNE_ATTR)
        if ex_attr is not None and len(ex_attr.data) == n_v:
            ex_attr.data.foreach_get("value", existing)
        # Union successive PRUNE spheres cleanly so earlier masks are preserved until COMMIT
        mask = existing | new_mask
        if not dry_run:
            attr = ex_attr or mesh.attributes.new(_PRUNE_ATTR, "BOOLEAN", "POINT")
            attr.data.foreach_set("value", mask.astype(bool))
        return make_measured_receipt(
            "botanical_growth_ops", op,
            measured={"dry_run": dry_run, "target": obj.name, "masked_verts": int(mask.sum()), "total_verts": n_v},
            changed=[obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "COMMIT":
        mesh = obj.data
        attr = mesh.attributes.get(_PRUNE_ATTR)
        if attr is None:
            return make_measured_receipt("botanical_growth_ops", op, measured={"target": obj.name, "deleted_verts": 0}, scene_changed=False, undo_steps=0)
        import bmesh

        n_v = len(mesh.vertices)
        vals = np.empty(n_v, dtype=bool)
        attr.data.foreach_get("value", vals)
        del_cnt = int(vals.sum())
        if not dry_run and del_cnt > 0:
            bm = bmesh.new()
            bm.from_mesh(mesh)
            bm.verts.ensure_lookup_table()
            to_del = [bm.verts[i] for i in range(min(n_v, len(bm.verts))) if vals[i]]
            bmesh.ops.delete(bm, geom=to_del, context="VERTS")
            bm.to_mesh(mesh)
            bm.free()
            mesh.attributes.remove(mesh.attributes[_PRUNE_ATTR])
            mesh.update()
        return make_measured_receipt(
            "botanical_growth_ops", op,
            measured={"dry_run": dry_run, "target": obj.name, "deleted_verts": del_cnt},
            changed=[obj.name] if not dry_run else [],
            scene_changed=not dry_run and del_cnt > 0,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "ADD_LEAVES":
        import bmesh

        meta = json.loads(obj.get(_BG_PROP) or "{}")
        strands = meta.get("strands") or []
        if not strands:
            return make_error_receipt("botanical_growth_ops", "VALIDATION", "No botanical strands metadata found; run GROW first.")
        rng = np.random.default_rng(seed)
        lsize = float(p.get("leaf_size_m", 0.08))
        dens = float(p.get("leaf_density", 4.0))
        leaf_count = 0
        if not dry_run:
            _ensure_season_materials(obj, season=meta.get("season", "SUMMER"), snow_amount=float(meta.get("snow_amount", 0.5)))
            bm = bmesh.new()
            bm.from_mesh(obj.data)
            # Clear prior leaf faces (material_index == 1) on rerun so ADD_LEAVES is idempotent instead of endlessly piling up!
            old_leaf_faces = [f for f in bm.faces if f.material_index == 1]
            if old_leaf_faces:
                bmesh.ops.delete(bm, geom=old_leaf_faces, context="FACES")
            uv_layer = bm.loops.layers.uv.get("UVMap") or bm.loops.layers.uv.new("UVMap")
            elem_layer = bm.verts.layers.int.get("Angelo_BG_ElemId") or bm.verts.layers.int.new("Angelo_BG_ElemId")
            leaf_uvs = ((0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5))
            for s_idx, st in enumerate(strands):
                pts = st["points"]
                stride = max(1, int(round(max(1.0, 6.0 / max(dens, 0.25)))))
                for k in range(2, len(pts), stride):
                    pt = np.asarray(pts[k], dtype=np.float64)
                    ang = float(rng.uniform(0.0, 2.0 * math.pi))
                    u = np.array([math.cos(ang), math.sin(ang), float(rng.uniform(-0.2, 0.35))])
                    u /= max(float(np.linalg.norm(u)), 1e-9)
                    v = np.cross(u, np.array([0.0, 0.0, 1.0]))
                    if float(np.linalg.norm(v)) < 1e-6:
                        v = np.array([1.0, 0.0, 0.0])
                    v /= float(np.linalg.norm(v))
                    v0 = bm.verts.new(tuple(pt))
                    v1 = bm.verts.new(tuple(pt + u * (lsize * 0.5) + v * (lsize * 0.35)))
                    v2 = bm.verts.new(tuple(pt + u * lsize))
                    v3 = bm.verts.new(tuple(pt + u * (lsize * 0.5) - v * (lsize * 0.35)))
                    for lv in (v0, v1, v2, v3):
                        lv[elem_layer] = int(s_idx)
                    f = bm.faces.new((v0, v1, v2, v3))
                    f.material_index = 1
                    for lp, uv_xy in zip(f.loops, leaf_uvs):
                        lp[uv_layer].uv = uv_xy
                    leaf_count += 1
            bm.to_mesh(obj.data)
            bm.free()
            obj.data.update()
            meta["leaf_count"] = leaf_count
            obj[_BG_PROP] = json.dumps(meta, sort_keys=True)
        else:
            stride = max(1, int(round(max(1.0, 6.0 / max(dens, 0.25)))))
            leaf_count = sum(len(range(2, len(st["points"]), stride)) for st in strands)
        return make_measured_receipt(
            "botanical_growth_ops", op,
            measured={"dry_run": dry_run, "target": obj.name, "leaves": leaf_count},
            changed=[obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SET_SEASON":
        season = str(p.get("season", "AUTUMN")).upper()
        snow = float(p.get("snow_amount", 0.5))
        if not dry_run:
            _ensure_season_materials(obj, season=season, snow_amount=snow)
            meta = json.loads(obj.get(_BG_PROP) or "{}")
            meta["season"] = season
            meta["snow_amount"] = snow
            obj[_BG_PROP] = json.dumps(meta, sort_keys=True)
        return make_measured_receipt(
            "botanical_growth_ops", op,
            measured={"dry_run": dry_run, "target": obj.name, "season": season, "snow_amount": snow},
            changed=[obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BAKE_WIND":
        meta = json.loads(obj.get(_BG_PROP) or "{}")
        strands = meta.get("strands") or []
        if not strands:
            return make_error_receipt("botanical_growth_ops", "VALIDATION", "No strands found on target; run GROW first.")
        pp2 = solver.encode_pivot_painter2_buffers(strands)
        artifacts = []
        if not dry_run:
            mesh = obj.data
            uv2 = mesh.uv_layers.get("PivotPainter2_UV") or mesh.uv_layers.new(name="PivotPainter2_UV")
            elem_attr = mesh.attributes.get("Angelo_BG_ElemId")
            n_l = len(mesh.loops)
            l_vi = np.empty(n_l, dtype=np.int32)
            mesh.loops.foreach_get("vertex_index", l_vi)
            eids = np.zeros(len(mesh.vertices), dtype=np.int32)
            if elem_attr is not None:
                elem_attr.data.foreach_get("value", eids)
            centers_arr = np.asarray(pp2["uv2_centers"], dtype=np.float32)
            idx_clamped = np.clip(eids[l_vi], 0, len(centers_arr) - 1)
            uv_arr = np.ascontiguousarray(centers_arr[idx_clamped], dtype=np.float32)
            uv2.data.foreach_set("uv", uv_arr.ravel())

            # Optionally export linear float EXR textures if output_dir provided (vertical-flip rows for Blender bottom-up!)
            if p.get("output_dir"):
                from ...v300_path_guard import safe_filename
                from .._shared.fingerprint import assert_within_root
                try:
                    out_dir = require_write_path(p["output_dir"])
                except Exception as exc:
                    return make_error_receipt("botanical_growth_ops", "PATH_REFUSED", str(exc), field="output_dir")
                out_dir.mkdir(parents=True, exist_ok=True)
                safe_stem = safe_filename(obj.name, fallback="botanical")
                for tag, arr in (("pivot_parent", pp2["pivot_rgba"]), ("xaxis_extent", pp2["xaxis_rgba"])):
                    h_t, w_t, _ = arr.shape
                    im = bpy.data.images.new(f"{safe_stem}_PP2_{tag}", width=w_t, height=h_t, alpha=True, float_buffer=True)
                    im.colorspace_settings.name = "Non-Color"
                    # Blender Image.pixels is bottom-to-top while EXR scanlines & UE5 UV2 expect top-to-bottom row 0
                    im.pixels.foreach_set(np.ascontiguousarray(arr[::-1], dtype=np.float32).ravel())
                    fp = assert_within_root(out_dir, out_dir / f"{safe_stem}_PP2_{tag}.exr")
                    im.filepath_raw = str(fp)
                    im.file_format = "OPEN_EXR"
                    im.save()
                    bpy.data.images.remove(im)
                    artifacts.append(str(fp))

        return make_measured_receipt(
            "botanical_growth_ops", op,
            measured={
                "dry_run": dry_run,
                "target": obj.name,
                "pp2": {
                    "elements": pp2["elements"],
                    "max_depth": pp2["max_depth"],
                    "encoding": pp2["encoding"],
                    "texture_size": [pp2["width"], pp2["height"]],
                },
            },
            changed=[obj.name] if not dry_run else [],
            artifacts=artifacts,
            external_effects=[f"write_file:{a}" for a in artifacts],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("botanical_growth_ops", "UNSUPPORTED_OP", f"Unknown botanical_growth_ops op: {op}", field="operation")


__all__ = ("apply_botanical_growth_ops",)
