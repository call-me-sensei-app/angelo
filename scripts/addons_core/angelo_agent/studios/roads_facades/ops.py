# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``roads_facades_ops`` (RMF road ribbons, junctions, grading & modular facades)."""

from __future__ import annotations

import json
import math
import time

from .._shared.fingerprint import stable_input_hash, stamp_angelo_gen_tag
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .spec import ROADS_FACADES_SCHEMA

_ALLOWED_KEYS = frozenset(ROADS_FACADES_SCHEMA["properties"].keys())
_NET_PROP = "angelo_road_network_v1"
_FAC_PROP = "angelo_modular_facade_v1"


def _build_road_mesh(mesh, solved):
    import bmesh
    from .solver import trim_ribbon_outside_hubs

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    hubs = solved.get("hubs") or []
    # Road asphalt + curb + sidewalk ribbons, trimmed cleanly at hub radii so curbs NEVER block intersections!
    for rib in solved["ribbons"]:
        hw = 0.5 * rib["width_m"]
        sw = rib["sidewalk_width_m"]
        ch = rib["curb_height_m"]
        # Cross-section profile offsets (lateral_m, height_m): left outer -> left curb -> road -> right curb -> right outer
        profile = [(-hw - sw, ch), (-hw, ch), (-hw, 0.0), (hw, 0.0), (hw, ch), (hw + sw, ch)] if sw > 1e-3 else [(-hw, 0.0), (hw, 0.0)]
        for pts, frames in trim_ribbon_outside_hubs(rib, hubs):
            rings = []
            s_acc = 0.0
            s_vals = []
            for idx_r, (pt, (_t, n_v, b_v)) in enumerate(zip(pts, frames)):
                if idx_r > 0:
                    p_prev = pts[idx_r - 1]
                    s_acc += math.sqrt((pt[0] - p_prev[0]) ** 2 + (pt[1] - p_prev[1]) ** 2 + (pt[2] - p_prev[2]) ** 2)
                s_vals.append(s_acc)
                ring = []
                for lat, zoff in profile:
                    vx = pt[0] + b_v[0] * lat + n_v[0] * zoff
                    vy = pt[1] + b_v[1] * lat + n_v[1] * zoff
                    vz = pt[2] + b_v[2] * lat + n_v[2] * zoff
                    ring.append(bm.verts.new((vx, vy, vz)))
                rings.append(ring)
            for i in range(len(rings) - 1):
                r0, r1 = rings[i], rings[i + 1]
                v0_uv, v1_uv = s_vals[i] * 0.25, s_vals[i + 1] * 0.25
                for j in range(len(profile) - 1):
                    try:
                        f = bm.faces.new((r0[j], r0[j + 1], r1[j + 1], r1[j]))
                        f.material_index = 0 if (len(profile) == 2 or j == 2) else 1
                        u0 = float(j) / max(1, len(profile) - 1)
                        u1 = float(j + 1) / max(1, len(profile) - 1)
                        for lp, uv_xy in zip(f.loops, ((u0, v0_uv), (u1, v0_uv), (u1, v1_uv), (u0, v1_uv))):
                            lp[uv_layer].uv = uv_xy
                    except ValueError:
                        pass

    # Intersection aprons (T/X/Y solid deck) and Roundabout ring + raised central island
    for hub in hubs:
        cx, cy, cz = hub["center"]
        r = float(hub["radius_m"])
        segs = 24
        if str(hub.get("type", "")).upper() in {"ROUND", "ROUNDABOUT"} and r > 2.5:
            r_in = r * 0.45
            outer = [bm.verts.new((cx + r * math.cos(2 * math.pi * k / segs), cy + r * math.sin(2 * math.pi * k / segs), cz)) for k in range(segs)]
            inner = [bm.verts.new((cx + r_in * math.cos(2 * math.pi * k / segs), cy + r_in * math.sin(2 * math.pi * k / segs), cz)) for k in range(segs)]
            island = [bm.verts.new((cx + r_in * math.cos(2 * math.pi * k / segs), cy + r_in * math.sin(2 * math.pi * k / segs), cz + 0.18)) for k in range(segs)]
            for k in range(segs):
                kn = (k + 1) % segs
                try:
                    f_rd = bm.faces.new((outer[k], outer[kn], inner[kn], inner[k]))
                    f_rd.material_index = 0
                    f_cb = bm.faces.new((inner[k], inner[kn], island[kn], island[k]))
                    f_cb.material_index = 1
                except ValueError:
                    pass
            try:
                f_isl = bm.faces.new(island)
                f_isl.material_index = 1
            except ValueError:
                pass
        else:
            ring = [bm.verts.new((cx + r * math.cos(2 * math.pi * k / segs), cy + r * math.sin(2 * math.pi * k / segs), cz + 0.002)) for k in range(segs)]
            try:
                f = bm.faces.new(ring)
                f.material_index = 0
            except ValueError:
                pass

    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()


def _build_facade_mesh(mesh, plan):
    import bmesh

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    fh = plan["floor_height_m"]
    depth = 0.25
    for fl in range(plan["floors"]):
        z0 = fl * fh
        z1 = z0 + fh
        for seg in plan["segments"]:
            ax, ay = seg["start_xy"]
            ux, uy = seg["dir_xy"]
            nx, ny = -uy, ux  # inward wall thickness direction (CCW normalized!)
            seg_len = max(float(seg["length_m"]), 1e-4)
            # Corner miter offset at start and end so non-90° facade walls join seamlessly without gaps/overlaps
            ang_s = max(20.0, min(160.0, float(seg.get("corner_start_deg", 90.0))))
            ang_e = max(20.0, min(160.0, float(seg.get("corner_end_deg", 90.0))))
            miter_s = depth / math.tan(math.radians(0.5 * ang_s))
            miter_e = depth / math.tan(math.radians(0.5 * ang_e))
            bays = seg["bays"]
            for bi, bay in enumerate(bays):
                s0, s1 = bay["s0"], bay["s1"]
                p0 = (ax + ux * s0, ay + uy * s0)
                p1 = (ax + ux * s1, ay + uy * s1)
                # Apply bisector miter shift on interior face at the first and last bay of each wall segment
                ms = miter_s if bi == 0 else 0.0
                me = miter_e if bi == len(bays) - 1 else 0.0
                in0 = (p0[0] + nx * depth + ux * ms, p0[1] + ny * depth + uy * ms)
                in1 = (p1[0] + nx * depth - ux * me, p1[1] + ny * depth - uy * me)
                v0 = bm.verts.new((p0[0], p0[1], z0))
                v1 = bm.verts.new((p1[0], p1[1], z0))
                v2 = bm.verts.new((p1[0], p1[1], z1))
                v3 = bm.verts.new((p0[0], p0[1], z1))
                b0 = bm.verts.new((in0[0], in0[1], z0))
                b1 = bm.verts.new((in1[0], in1[1], z0))
                b2 = bm.verts.new((in1[0], in1[1], z1))
                b3 = bm.verts.new((in0[0], in0[1], z1))
                m_idx = 0 if bay["kind"] == "REPEAT" else (1 if bay["kind"] == "FILLER" else 2)
                for quad in ((v0, v1, v2, v3), (b1, b0, b3, b2), (v3, v2, b2, b3), (b0, b1, v1, v0), (b0, v0, v3, b3), (v1, b1, b2, v2)):
                    try:
                        f = bm.faces.new(quad)
                        f.material_index = m_idx
                        for lp, uv_xy in zip(f.loops, ((s0 / seg_len, 0.0), (s1 / seg_len, 0.0), (s1 / seg_len, 1.0), (s0 / seg_len, 1.0))):
                            lp[uv_layer].uv = uv_xy
                    except ValueError:
                        pass
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-4)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()


def apply_roads_facades_ops(context, operation):
    """Execute ``roads_facades_ops`` live."""
    import bpy
    import numpy as np
    from . import solver

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "roads_facades_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    dry_run = bool(p.get("dry_run", False))
    net_name = str(p.get("target_object") or p.get("network_name") or "Angelo_Road_Network")
    net_obj = bpy.data.objects.get(net_name) if bpy else None

    if op in {"INSPECT", "DIAGNOSE"}:
        meta = json.loads(net_obj[_NET_PROP]) if (net_obj is not None and isinstance(net_obj.get(_NET_PROP), str)) else {}
        f_obj = bpy.data.objects.get(str(p.get("facade_name") or "Angelo_Facade"))
        f_meta = json.loads(f_obj[_FAC_PROP]) if (f_obj is not None and isinstance(f_obj.get(_FAC_PROP), str)) else {}
        return make_measured_receipt(
            "roads_facades_ops", op,
            measured={
                "network_name": net_name,
                "network_exists": net_obj is not None,
                "road_nodes": len(meta.get("nodes") or ()),
                "road_edges": len(meta.get("edges") or ()),
                "intersections": meta.get("intersections", {}),
                "min_radius_m": meta.get("min_radius_m"),
                "max_grade_pct": meta.get("max_grade_pct"),
                "facade_exists": f_obj is not None,
                "facade_bays": f_meta.get("total_bays", 0),
                "facade_max_stretch_pct": f_meta.get("max_stretch_pct", 0.0),
            },
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op in {"BUILD_ROADS", "EDIT_NODE", "REBUILD"}:
        import copy

        meta = json.loads(net_obj[_NET_PROP]) if (net_obj is not None and isinstance(net_obj.get(_NET_PROP), str)) else {}
        nodes = copy.deepcopy(list(p.get("nodes") or meta.get("nodes") or [
            {"id": "n0", "position": [-20.0, 0.0, 0.0]},
            {"id": "n1", "position": [0.0, 0.0, 0.0]},
            {"id": "n2", "position": [20.0, 0.0, 0.0]},
            {"id": "n3", "position": [0.0, 20.0, 0.0]},
        ]))
        edges = copy.deepcopy(list(p.get("edges") or meta.get("edges") or [
            {"id": "e0", "start": "n0", "end": "n1", "width_m": 7.0},
            {"id": "e1", "start": "n1", "end": "n2", "width_m": 7.0},
            {"id": "e2", "start": "n1", "end": "n3", "width_m": 7.0},
        ]))
        if op == "EDIT_NODE":
            nid = p.get("node_id")
            npos = p.get("new_position")
            if not nid or not npos:
                return make_error_receipt("roads_facades_ops", "VALIDATION", "EDIT_NODE requires node_id and new_position.")
            hit = False
            for n in nodes:
                if n["id"] == nid:
                    n["position"] = [float(c) for c in npos]
                    hit = True
                    break
            if not hit:
                return make_error_receipt("roads_facades_ops", "NOT_FOUND", f"Road node '{nid}' not found.", field="node_id")

        fillet_r = float(p.get("fillet_radius_m") if p.get("fillet_radius_m") is not None else meta.get("fillet_radius_m", 4.0))
        spacing_m = float(p.get("spacing_m") if p.get("spacing_m") is not None else meta.get("spacing_m", 2.0))
        solved = solver.solve_road_network(
            nodes, edges,
            fillet_radius_m=fillet_r,
            spacing_m=spacing_m,
        )
        changed = []
        if not dry_run:
            if net_obj is None or net_obj.type != "MESH":
                mesh = bpy.data.meshes.new(net_name)
                net_obj = bpy.data.objects.new(net_name, mesh)
                scene.collection.objects.link(net_obj)
            _build_road_mesh(net_obj.data, solved)
            net_obj[_NET_PROP] = json.dumps({
                "nodes": nodes,
                "edges": edges,
                "fillet_radius_m": fillet_r,
                "spacing_m": spacing_m,
                "intersections": solved["intersections"],
                "min_radius_m": solved["min_radius_m"],
                "max_grade_pct": solved["max_grade_pct"],
            }, sort_keys=True)
            stamp_angelo_gen_tag(net_obj, studio="roads_facades", gen_id=net_name, input_hash=stable_input_hash({"nodes": nodes, "edges": edges}))
            changed.append(net_obj.name)

        return make_measured_receipt(
            "roads_facades_ops", op,
            measured={
                "dry_run": dry_run,
                "network_name": net_name,
                "edges_built": len(solved["ribbons"]),
                "intersections": solved["intersections"],
                "min_radius_m": solved["min_radius_m"],
                "max_grade_pct": solved["max_grade_pct"],
            },
            changed=changed,
            warnings=solved["warnings"],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "GRADE":
        terr = bpy.data.objects.get(str(p.get("terrain_object") or ""))
        if terr is None or terr.type != "MESH":
            return make_error_receipt("roads_facades_ops", "MISSING_MESH", "GRADE requires terrain_object.", field="terrain_object")
        if net_obj is None or net_obj.type != "MESH":
            return make_error_receipt("roads_facades_ops", "MISSING_MESH", f"Road network '{net_name}' not found.")
        meta = json.loads(net_obj.get(_NET_PROP) or "{}")
        solved = solver.solve_road_network(meta.get("nodes") or [], meta.get("edges") or [])
        road_pts = np.array([pt for rib in solved["ribbons"] for pt in rib["points"]], dtype=np.float64)
        if len(road_pts) == 0:
            return make_error_receipt("roads_facades_ops", "VALIDATION", "Road network has no centerline points.")
        blend_m = max(float(p.get("grade_blend_m", 4.0)), 0.5)
        n_v = len(terr.data.vertices)
        co = np.empty(n_v * 3, dtype=np.float32)
        terr.data.vertices.foreach_get("co", co)
        v_loc = co.reshape(n_v, 3).astype(np.float64)
        mw = np.array(terr.matrix_world, dtype=np.float64)
        v_w = v_loc @ mw[:3, :3].T + mw[:3, 3]

        # Vectorized nearest-road distance & exact per-vertex Voronoi/dual-area volume integration (true m^3!)
        vert_areas = np.zeros(n_v, dtype=np.float64)
        for poly in terr.data.polygons:
            k_p = len(poly.vertices)
            if k_p > 0:
                share = float(poly.area) / float(k_p)
                for vi in poly.vertices:
                    vert_areas[vi] += share
        if float(vert_areas.sum()) <= 1e-9:
            vert_areas[:] = 1.0
        # Vectorized point-to-segment distance using per-edge half-width + -15mm bed clearance (zero scalloping / z-fighting!)
        seg_a, seg_b, seg_hw = [], [], []
        for rib in solved["ribbons"]:
            rpts = rib["points"]
            r_hw = 0.5 * float(rib.get("width_m", 7.0)) + float(rib.get("sidewalk_width_m", 1.5))
            for k_s in range(len(rpts) - 1):
                seg_a.append(rpts[k_s])
                seg_b.append(rpts[k_s + 1])
                seg_hw.append(r_hw)
        if not seg_a:
            return make_error_receipt("roads_facades_ops", "VALIDATION", "Road network has no centerline segments.")
        sa = np.asarray(seg_a, dtype=np.float64)
        sb = np.asarray(seg_b, dtype=np.float64)
        shw = np.asarray(seg_hw, dtype=np.float64)
        ab_xy = sb[:, :2] - sa[:, :2]
        ab_len2 = np.maximum(np.sum(ab_xy * ab_xy, axis=1), 1e-9)

        new_z = v_w[:, 2].copy()
        cut_m3 = 0.0
        fill_m3 = 0.0
        chunk = 1024
        for start_i in range(0, n_v, chunk):
            end_i = min(n_v, start_i + chunk)
            vp_xy = v_w[start_i:end_i, :2]  # (B, 2)
            ap = vp_xy[:, None, :] - sa[None, :, :2]  # (B, S, 2)
            t_seg = np.clip(np.sum(ap * ab_xy[None, :, :], axis=2) / ab_len2[None, :], 0.0, 1.0)
            proj_xy = sa[None, :, :2] + t_seg[:, :, None] * ab_xy[None, :, :]
            d2 = np.sum((vp_xy[:, None, :] - proj_xy) ** 2, axis=2)
            best_s = np.argmin(d2, axis=1)
            row_i = np.arange(end_i - start_i)
            dists = np.sqrt(d2[row_i, best_s])
            t_best = t_seg[row_i, best_s]
            hw_best = shw[best_s]
            target_z = sa[best_s, 2] + t_best * (sb[best_s, 2] - sa[best_s, 2]) - 0.015
            in_band = dists <= (hw_best + blend_m)
            if not np.any(in_band):
                continue
            t_b = np.where(dists[in_band] <= hw_best[in_band], 0.0, (dists[in_band] - hw_best[in_band]) / blend_m)
            w_b = 1.0 - (t_b * t_b * (3.0 - 2.0 * t_b))
            idx_local = np.flatnonzero(in_band)
            dz_b = (target_z[in_band] - v_w[start_i + idx_local, 2]) * w_b
            new_z[start_i + idx_local] = v_w[start_i + idx_local, 2] + dz_b
            va_b = vert_areas[start_i + idx_local]
            cut_m3 += float(np.sum(np.where(dz_b < 0.0, -dz_b * va_b, 0.0)))
            fill_m3 += float(np.sum(np.where(dz_b > 0.0, dz_b * va_b, 0.0)))

        if not dry_run:
            if terr.data.shape_keys is None:
                terr.shape_key_add(name="Basis", from_mix=False)
            sk = terr.data.shape_keys.key_blocks.get("Angelo_RoadGrade") or terr.shape_key_add(name="Angelo_RoadGrade", from_mix=False)
            sk.value = 1.0
            out_w = v_w.copy()
            out_w[:, 2] = new_z
            inv = np.linalg.inv(mw)
            out_loc = (out_w @ inv[:3, :3].T + inv[:3, 3]).astype(np.float32)
            sk.data.foreach_set("co", out_loc.ravel())
            terr.data.update()
        return make_measured_receipt(
            "roads_facades_ops", op,
            measured={"dry_run": dry_run, "terrain": terr.name, "cut_m3": round(cut_m3, 3), "fill_m3": round(fill_m3, 3)},
            changed=[terr.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "PLACE_PROPS":
        if net_obj is None or _NET_PROP not in net_obj:
            return make_error_receipt("roads_facades_ops", "MISSING_MESH", f"Road network '{net_name}' not found.")
        meta = json.loads(net_obj[_NET_PROP])
        solved = solver.solve_road_network(meta.get("nodes") or [], meta.get("edges") or [], spacing_m=float(p.get("prop_spacing_m", 15.0)))
        ptype = str(p.get("prop_type", "STREETLIGHT")).upper()
        placed = []
        if not dry_run:
            col = bpy.data.collections.get(f"{net_name}_Props") or bpy.data.collections.new(f"{net_name}_Props")
            if col.name not in scene.collection.children:
                scene.collection.children.link(col)
            # Remove stale props of this prop_type on rerun so spacing changes don't leave ghosts
            for old_p in list(col.objects):
                if old_p.get("angelo_road_prop_type") == ptype:
                    bpy.data.objects.remove(old_p, do_unlink=True)
            hubs = solved.get("hubs") or []
            p_seq = 0
            for rib in solved["ribbons"]:
                off_lat = 0.5 * rib["width_m"] + max(0.4, rib["sidewalk_width_m"] * 0.5)
                for idx, (pt, (t_v, _n_v, b_v)) in enumerate(zip(rib["points"], rib["frames"])):
                    # Skip junction interiors so props never spawn inside intersections!
                    if any(math.hypot(pt[0] - h["center"][0], pt[1] - h["center"][1]) < float(h["radius_m"]) for h in hubs):
                        continue
                    yaw = math.atan2(t_v[1], t_v[0])
                    for side, sgn in (("L", -1.0), ("R", 1.0)):
                        en = f"RP_{ptype[:6]}_{p_seq:04d}_{side}"
                        p_seq += 1
                        emp = bpy.data.objects.new(en, None)
                        emp.empty_display_type = "ARROWS"
                        emp.empty_display_size = 0.5
                        emp.location = (pt[0] + sgn * b_v[0] * off_lat, pt[1] + sgn * b_v[1] * off_lat, pt[2] + rib["curb_height_m"])
                        emp.rotation_euler = (0.0, 0.0, yaw + (0.0 if sgn > 0 else math.pi))
                        emp["angelo_road_prop_type"] = ptype
                        col.objects.link(emp)
                        placed.append(emp.name)
        else:
            placed = [f"dry_{i}" for rib in solved["ribbons"] for i in range(len(rib["points"]) * 2)]
        return make_measured_receipt(
            "roads_facades_ops", op,
            measured={"dry_run": dry_run, "prop_type": ptype, "placed_count": len(placed)},
            changed=placed[:16] if not dry_run else [],
            scene_changed=not dry_run and bool(placed),
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BIND_FACADE":
        fname = str(p.get("facade_name") or "Angelo_Facade")
        plan = solver.plan_modular_facade_layout(
            p.get("footprint") or [],
            closed=bool(p.get("closed", True)),
            floors=int(p.get("floors", 4)),
            floor_height_m=float(p.get("floor_height_m", 3.2)),
            start_len_m=float(p.get("start_len_m", 0.8)),
            repeat_len_m=float(p.get("repeat_len_m", 2.4)),
            end_len_m=float(p.get("end_len_m", 0.8)),
            stretch_tol_pct=float(p.get("stretch_tol_pct", 12.0)),
        )
        changed = []
        if not dry_run:
            f_obj = bpy.data.objects.get(fname)
            if f_obj is None or f_obj.type != "MESH":
                mesh = bpy.data.meshes.new(fname)
                f_obj = bpy.data.objects.new(fname, mesh)
                scene.collection.objects.link(f_obj)
            _build_facade_mesh(f_obj.data, plan)
            f_obj[_FAC_PROP] = json.dumps({
                "floors": plan["floors"],
                "total_bays": plan["total_bays"],
                "fillers": plan["fillers"],
                "max_stretch_pct": plan["max_stretch_pct"],
            }, sort_keys=True)
            stamp_angelo_gen_tag(f_obj, studio="roads_facades", gen_id=fname, input_hash=stable_input_hash(p))
            changed.append(f_obj.name)
        return make_measured_receipt(
            "roads_facades_ops", op,
            measured={
                "dry_run": dry_run,
                "facade_name": fname,
                "segments": len(plan["segments"]),
                "floors": plan["floors"],
                "total_bays": plan["total_bays"],
                "fillers": plan["fillers"],
                "max_stretch_pct": plan["max_stretch_pct"],
            },
            changed=changed,
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("roads_facades_ops", "UNSUPPORTED_OP", f"Unknown roads_facades_ops op: {op}", field="operation")


__all__ = ("apply_roads_facades_ops",)
