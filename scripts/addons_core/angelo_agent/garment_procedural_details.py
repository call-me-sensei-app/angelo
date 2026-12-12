# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural Garment Functional Details: Animatable Zipper (with 3D teeth & slider),
Broken & Thread denim distressing, 3D Pockets & Seam/Stitch/Button/Rivet arrays,
Non-Destructive Body Occlusion Masking, and Blurred Attribute-to-Material Shader Bridge.
"""

import math

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from .garment_procedural_spec import (
    ATTR_BROKEN_EDGE,
    ATTR_PART_FACTOR,
    ZIPPER_OPEN_SK,
)


def write_point_float_attr(mesh, name, vals):
    attr = mesh.attributes.get(name)
    if attr is not None and (attr.domain != "POINT" or attr.data_type != "FLOAT"):
        mesh.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.attributes.new(name=name, type="FLOAT", domain="POINT")
    arr = np.asarray(vals, dtype=np.float32)
    if len(arr) == len(mesh.vertices):
        attr.data.foreach_set("value", arr)
    return attr


def _surface_basis(bvh, pt, fallback_nrm=Vector((0.0, -1.0, 0.0)), tang_hint=Vector((0.0, 0.0, 1.0))):
    """Return ``(pos, x_ax, y_ax, z_ax, mat4)`` aligned to the nearest garment surface normal & tangent."""
    loc, nrm, _i, _d = bvh.find_nearest(pt)
    pos = loc.copy() if loc is not None else pt.copy()
    z_ax = nrm.normalized() if (nrm is not None and nrm.length > 1e-6) else fallback_nrm.normalized()
    y_ax = tang_hint - z_ax * tang_hint.dot(z_ax)
    if y_ax.length < 1e-6:
        y_ax = Vector((1.0, 0.0, 0.0)) - z_ax * z_ax.x
    y_ax.normalize()
    x_ax = y_ax.cross(z_ax).normalized()
    mat = Matrix((
        (x_ax.x, y_ax.x, z_ax.x, pos.x),
        (x_ax.y, y_ax.y, z_ax.y, pos.y),
        (x_ax.z, y_ax.z, z_ax.z, pos.z),
        (0.0, 0.0, 0.0, 1.0),
    ))
    return pos, x_ax, y_ax, z_ax, mat


def _add_beveled_prism(bm, x0, x1, y0, y1, z0, z1, xform, bevel_off=0.0005, segments=2, top_taper=1.0):
    """Build a chamfered/tapered 3D prism transformed by ``xform`` and return all resulting vertices."""
    mx, hx = 0.5 * (x0 + x1), 0.5 * (x1 - x0)
    tx0, tx1 = mx - hx * top_taper, mx + hx * top_taper
    pts = (
        (x0, y0, z0), (x1, y0, z0), (tx1, y1, z0), (tx0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (tx1, y1, z1), (tx0, y1, z1),
    )
    vs = [bm.verts.new(xform @ Vector(p)) for p in pts]
    faces = [
        bm.faces.new((vs[0], vs[3], vs[2], vs[1])),
        bm.faces.new((vs[4], vs[5], vs[6], vs[7])),
        bm.faces.new((vs[0], vs[1], vs[5], vs[4])),
        bm.faces.new((vs[2], vs[3], vs[7], vs[6])),
        bm.faces.new((vs[0], vs[4], vs[7], vs[3])),
        bm.faces.new((vs[1], vs[2], vs[6], vs[5])),
    ]
    edges = list({e for f in faces for e in f.edges})
    res = bmesh.ops.bevel(bm, geom=edges, offset=bevel_off, segments=segments, affect="EDGES", clamp_overlap=True)
    out = set(vs) | set(res.get("verts", ()))
    for f in res.get("faces", ()):
        f.smooth = True
    return [v for v in out if v.is_valid]


def _populate_zipper_hardware(bm, g_bvh, cx, min_y, min_z, max_z, max_w, tilt_rad, mode_u):
    """Build beveled interlocking zipper teeth + contoured slider & pull-tab aligned to the placket surface."""
    z_span = max(max_z - min_z, 0.05)
    slider_z_closed = max_z - 0.04 * z_span
    slider_z_open = max_z - 0.65 * z_span
    n_teeth = 18
    pitch = (0.84 * z_span) / max(1, n_teeth - 1)
    deltas = {}
    for k in range(n_teeth):
        zf_base = min_z + 0.08 * z_span + pitch * k
        for sgn in (-1.0, 1.0):
            zf = zf_base + (0.45 * pitch if sgn > 0.0 else 0.0)
            if zf > max_z - 0.03 * z_span:
                continue
            _pos, x_ax, _y_ax, z_ax, mat = _surface_basis(g_bvh, Vector((cx, min_y - 0.002, zf)))
            ox = sgn * 0.0022
            vs = _add_beveled_prism(bm, ox - 0.0019, ox + 0.0019, -0.0013, 0.0013, 0.0004, 0.0028, mat, 0.00045, 2, 0.85)
            extra = 0.5 * max_w * max(0.0, (zf - slider_z_open) / max(z_span * 0.7, 0.05)) if zf > slider_z_open else 0.0
            dx = sgn * extra if mode_u == "REAL_ZIPPER" else 0.0
            delta = x_ax * dx + z_ax * (abs(dx) * math.tan(tilt_rad))
            for bv in vs:
                deltas[bv] = delta

    p_closed, _x0, _y0, _z0, m_sl = _surface_basis(g_bvh, Vector((cx, min_y - 0.003, slider_z_closed)))
    p_open, _x1, _y1, _z1, _m_op = _surface_basis(g_bvh, Vector((cx, min_y - 0.003, slider_z_open)))
    s_delta = (p_open - p_closed) if mode_u == "REAL_ZIPPER" else Vector((0.0, 0.0, 0.0))
    sl_vs = []
    sl_vs.extend(_add_beveled_prism(bm, -0.0056, 0.0056, -0.0072, 0.0068, 0.0008, 0.0066, m_sl, 0.0011, 2, 0.72))
    sl_vs.extend(_add_beveled_prism(bm, -0.0018, 0.0018, -0.0026, 0.0026, 0.0062, 0.0098, m_sl, 0.0005, 1, 0.90))
    tab_rot = Matrix.Rotation(math.radians(-12.0), 4, "X")
    sl_vs.extend(_add_beveled_prism(bm, -0.0036, 0.0036, -0.0185, -0.0012, 0.0076, 0.0096, m_sl @ tab_rot, 0.0006, 2, 0.78))
    for bv in sl_vs:
        deltas[bv] = s_delta
    return deltas


def _bind_zipper_average_driver(src_sk_block, dst_sk):
    """Bind ``dst_sk.value`` to ``src_sk_block`` via a non-scripted ``AVERAGE`` driver."""
    fcu = dst_sk.driver_add("value")
    drv = fcu.driver
    drv.type = "AVERAGE"
    var = drv.variables.new()
    var.name = "zopen"
    var.type = "SINGLE_PROP"
    tgt = var.targets[0]
    tgt.id_type = "KEY"
    tgt.id = src_sk_block
    tgt.data_path = f'key_blocks["{ZIPPER_OPEN_SK}"].value'


def apply_functional_zipper(
    garment_obj, scene, *, mode="REAL_ZIPPER", zipper_open=0.35, open_max_width_mm=45.0,
    outward_tilt_deg=18.0, join_zipper_mesh=False,
):
    """Build a functional animatable zipper: splits front placket, adds Angelo_ZipperOpen Shape Key + 3D teeth/slider."""
    if garment_obj is None or garment_obj.type != "MESH" or not garment_obj.data.polygons:
        raise ValueError("Functional Zipper requires a valid MESH garment")
    bm = bmesh.new()
    bm.from_mesh(garment_obj.data)
    bm.verts.ensure_lookup_table()
    xs, ys, zs = [v.co.x for v in bm.verts], [v.co.y for v in bm.verts], [v.co.z for v in bm.verts]
    cx, min_y, min_z, max_z = 0.5 * (min(xs) + max(xs)), min(ys), min(zs), max(zs)
    y_mid = 0.5 * (min_y + max(ys))
    front_faces = [f for f in bm.faces if f.calc_center_median().y <= y_mid + 0.02] or list(bm.faces)
    geom = list(front_faces) + list({e for f in front_faces for e in f.edges}) + list({v for f in front_faces for v in f.verts})
    res_cut = bmesh.ops.bisect_plane(bm, geom=geom, plane_co=Vector((cx, min_y, 0.5 * (min_z + max_z))), plane_no=Vector((1, 0, 0)))
    cut_edges = [g for g in res_cut.get("geom_cut", ()) if isinstance(g, bmesh.types.BMEdge)]
    mode_u = str(mode).upper()
    if mode_u == "REAL_ZIPPER" and cut_edges:
        bmesh.ops.split_edges(bm, edges=cut_edges)
    bm.normal_update()
    bm.verts.ensure_lookup_table()
    cloth_nv = len(bm.verts)
    g_bvh = BVHTree.FromBMesh(bm)

    max_w = max(0.005, float(open_max_width_mm) * 0.001)
    tilt_rad = math.radians(max(0.0, min(60.0, float(outward_tilt_deg))))
    z_span = max(max_z - min_z, 0.05)
    open_val = max(0.0, min(1.0, float(zipper_open)))
    if join_zipper_mesh:
        zipper_deltas = _populate_zipper_hardware(bm, g_bvh, cx, min_y, min_z, max_z, max_w, tilt_rad, mode_u)
        bm.verts.ensure_lookup_table()
        bm.verts.index_update()
        open_delta_by_idx = {v.index: d for v, d in zipper_deltas.items() if v.is_valid}
    else:
        open_delta_by_idx = {}

    bm.normal_update()
    bm.to_mesh(garment_obj.data)
    bm.free()
    garment_obj.data.update()

    if garment_obj.data.shape_keys is None:
        garment_obj.shape_key_add(name="Basis", from_mix=False)
    sk = garment_obj.data.shape_keys.key_blocks.get(ZIPPER_OPEN_SK) or garment_obj.shape_key_add(name=ZIPPER_OPEN_SK, from_mix=False)
    for i, v in enumerate(garment_obj.data.vertices):
        p = v.co.copy()
        if i >= cloth_nv:
            p += open_delta_by_idx.get(i, Vector((0.0, 0.0, 0.0)))
        elif mode_u == "REAL_ZIPPER" and p.y <= y_mid + 0.02:
            t_top = max(0.0, (p.z - (min_z + 0.30 * z_span)) / max(0.70 * z_span, 0.05))
            side_fall = math.exp(-((p.x - cx) / max(max_w * 2.2, 0.06)) ** 2)
            sgn = 1.0 if p.x >= cx else -1.0
            open_dx = sgn * 0.5 * max_w * (t_top ** 1.3) * side_fall
            p.x += open_dx
            p.y += -abs(open_dx) * math.tan(tilt_rad)
        sk.data[i].co = p
    sk.value = open_val

    if join_zipper_mesh:
        hw_ids = list(range(cloth_nv, len(garment_obj.data.vertices)))
        vg = garment_obj.vertex_groups.get("angelo_zipper_hardware") or garment_obj.vertex_groups.new(name="angelo_zipper_hardware")
        if hw_ids:
            vg.add(hw_ids, 1.0, "REPLACE")
        return {
            "zipper_joined": True, "zipper_verts": len(hw_ids),
            "shape_key": ZIPPER_OPEN_SK, "zipper_open": round(sk.value, 3), "cut_edges": len(cut_edges),
        }

    z_bm = bmesh.new()
    z_deltas = _populate_zipper_hardware(z_bm, g_bvh, cx, min_y, min_z, max_z, max_w, tilt_rad, mode_u)
    z_bm.verts.ensure_lookup_table()
    z_bm.verts.index_update()
    z_delta_idx = {v.index: d for v, d in z_deltas.items() if v.is_valid}
    z_bm.normal_update()
    z_name = f"{garment_obj.name}_ZipperMesh"
    z_mesh = bpy.data.meshes.new(z_name)
    z_bm.to_mesh(z_mesh)
    z_bm.free()
    z_obj = scene.objects.get(z_name)
    if z_obj is None:
        z_obj = bpy.data.objects.new(z_name, z_mesh)
        scene.collection.objects.link(z_obj)
    else:
        z_obj.data = z_mesh
    z_obj.matrix_world = garment_obj.matrix_world.copy()
    z_obj.shape_key_add(name="Basis", from_mix=False)
    z_sk = z_obj.shape_key_add(name=ZIPPER_OPEN_SK, from_mix=False)
    for i, v in enumerate(z_obj.data.vertices):
        z_sk.data[i].co = v.co + z_delta_idx.get(i, Vector((0.0, 0.0, 0.0)))
    z_sk.value = sk.value
    _bind_zipper_average_driver(garment_obj.data.shape_keys, z_sk)
    return {
        "zipper_object": z_obj, "zipper_name": z_obj.name, "shape_key": ZIPPER_OPEN_SK,
        "zipper_open": round(sk.value, 3), "cut_edges": len(cut_edges), "driver_synced": True,
    }


def apply_broken_and_thread(garment_obj, *, mode="NOISE", seed=1, noise_scale=6.0, threshold=0.72, thread_count=8, delete_flying=True):
    """Procedural denim-style distressing: cuts rips (NOISE or WEIGHT_PAINT), removes flying islands, spans 3D frayed threads."""
    if garment_obj is None or garment_obj.type != "MESH" or not garment_obj.data.polygons:
        raise ValueError("Broken & Thread requires a valid MESH garment")
    mode_u = str(mode or "NOISE").upper()
    vg_name = None
    v_weights = None
    if mode_u == "WEIGHT_PAINT":
        vg = garment_obj.vertex_groups.get("Angelo_Distress") or garment_obj.vertex_groups.active
        if vg is None:
            raise ValueError("WEIGHT_PAINT distressing requires an 'Angelo_Distress' or active vertex group on the garment")
        vg_name = vg.name
        v_weights = [0.0] * len(garment_obj.data.vertices)
        for vi, v in enumerate(garment_obj.data.vertices):
            for g in v.groups:
                if g.group == vg.index:
                    v_weights[vi] = float(g.weight)
                    break

    bm = bmesh.new()
    bm.from_mesh(garment_obj.data)
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()

    sc, ph = max(1.0, float(noise_scale)), float(seed) * 1.6180339
    if mode_u == "WEIGHT_PAINT":
        to_rip = [
            f for f in bm.faces
            if (sum(v_weights[v.index] for v in f.verts) / max(1, len(f.verts))) >= float(threshold)
        ]
    else:
        to_rip = [
            f for f in bm.faces
            if (0.5 + 0.25 * math.sin(f.calc_center_median().x * sc * 9.0 + ph) * math.cos(f.calc_center_median().z * sc * 7.0 - ph)
                + 0.25 * math.sin((f.calc_center_median().x + f.calc_center_median().y + f.calc_center_median().z) * sc * 13.0 + ph * 2.0)) >= float(threshold)
        ]
        if not to_rip and len(bm.faces) > 6:
            scored = sorted(bm.faces, key=lambda f: abs(f.calc_center_median().x) + abs(f.calc_center_median().z))
            to_rip = scored[:max(1, len(bm.faces) // 16)]

    rip_centers, ripped_n = [f.calc_center_median().copy() for f in to_rip], len(to_rip)
    if to_rip:
        bmesh.ops.delete(bm, geom=to_rip, context="FACES")

    flying_removed = 0
    if delete_flying and len(bm.faces) > 4:
        seen, comps = set(), []
        for f in bm.faces:
            if f.index in seen:
                continue
            comp, st = [], [f]
            seen.add(f.index)
            while st:
                cur = st.pop()
                comp.append(cur)
                for e in cur.edges:
                    for nf in e.link_faces:
                        if nf.index not in seen:
                            seen.add(nf.index)
                            st.append(nf)
            comps.append(comp)
        if len(comps) > 1:
            comps.sort(key=len, reverse=True)
            for small in comps[1:]:
                if len(small) <= max(2, len(comps[0]) // 20):
                    bmesh.ops.delete(bm, geom=small, context="FACES")
                    flying_removed += len(small)

    bm.verts.ensure_lookup_table()
    if rip_centers:
        rc_kd = KDTree(len(rip_centers))
        for i, rc in enumerate(rip_centers):
            rc_kd.insert(rc, i)
        rc_kd.balance()
        frayed = [v for v in bm.verts if v.is_boundary and rc_kd.find(v.co)[2] < 0.08]
    else:
        frayed = []
    for idx, v in enumerate(frayed):
        v.co += v.normal * (0.0018 * math.sin(idx * 2.7 + ph))
    threads_added = 0
    if int(thread_count) > 0 and len(frayed) >= 2:
        frayed_sorted = sorted(frayed, key=lambda v: v.co.z)
        step = max(1, len(frayed_sorted) // max(1, int(thread_count)))
        for k in range(0, len(frayed_sorted) - 1, step):
            va = frayed_sorted[k]
            vb = min(frayed_sorted[k + 1:], key=lambda u: abs(u.co.z - va.co.z) + (0.0 if abs(u.co.x - va.co.x) > 0.008 else 1.0))
            if (va.co - vb.co).length > 0.004:
                mid_v = bm.verts.new(0.5 * (va.co + vb.co) + Vector((0, 0, -0.0015)))
                for p0, p1 in ((va, mid_v), (mid_v, vb)):
                    try:
                        bm.edges.new((p0, p1))
                    except ValueError:
                        pass
                threads_added += 1

    bm.verts.ensure_lookup_table()
    broken_vals = [1.0 if v in set(frayed) else 0.0 for v in bm.verts]
    bm.normal_update()
    bm.to_mesh(garment_obj.data)
    bm.free()
    write_point_float_attr(garment_obj.data, ATTR_BROKEN_EDGE, broken_vals)
    garment_obj.data.update()
    out = {"mode": mode_u, "ripped_faces": ripped_n, "flying_removed": flying_removed, "threads_added": threads_added, "wear_attr": ATTR_BROKEN_EDGE}
    if vg_name is not None:
        out["weight_group"] = vg_name
    return out


def add_procedural_pocket_and_stitches(garment_obj, *, op_kind="ADD_POCKET", side="LEFT_CHEST", width_mm=95.0, height_mm=110.0, spacing_mm=16.0, stitch_kind="STITCH"):
    """Add a 3D surface-conforming patch pocket or procedural seam indent / stitch / button / rivet array."""
    if garment_obj is None or garment_obj.type != "MESH" or not garment_obj.data.polygons:
        raise ValueError("Procedural pocket/stitch requires a valid MESH garment")
    bm = bmesh.new()
    bm.from_mesh(garment_obj.data)
    bm.verts.ensure_lookup_table()
    bm.normal_update()
    xs, ys, zs = [v.co.x for v in bm.verts], [v.co.y for v in bm.verts], [v.co.z for v in bm.verts]
    cx, min_y, min_z, max_z = 0.5 * (min(xs) + max(xs)), min(ys), min(zs), max(zs)
    span_x, span_z = max(max(xs) - min(xs), 0.1), max(max_z - min_z, 0.1)

    if op_kind == "ADD_POCKET":
        hw, hh = max(0.015, float(width_mm) * 0.0005), max(0.015, float(height_mm) * 0.0005)
        px = cx + (0.22 * span_x if "LEFT" in str(side).upper() else (-0.22 * span_x if "RIGHT" in str(side).upper() else 0.0))
        pz = min_z + (0.68 if "CHEST" in str(side).upper() else 0.34) * span_z
        bvh = BVHTree.FromBMesh(bm)
        nx, nz = 6, 6
        front_grid, back_grid = [], []
        for j in range(nz + 1):
            v_frac = j / nz
            row_f, row_b = [], []
            taper = 0.80 if j == 0 else (0.94 if j == 1 else 1.0)
            for i in range(nx + 1):
                u_frac = (i / nx) * 2.0 - 1.0
                sample = Vector((px + u_frac * hw * taper, min_y - 0.006, pz + (v_frac * 2.0 - 1.0) * hh))
                loc, nrm, _idx, _d = bvh.find_nearest(sample)
                nu = nrm.normalized() if (loc is not None and nrm.length > 1e-6) else Vector((0.0, -1.0, 0.0))
                base = loc if loc is not None else sample
                lift = 0.0052 if j == nz else 0.0038
                row_f.append(bm.verts.new(base + nu * lift))
                row_b.append(bm.verts.new(base + nu * 0.0006))
            front_grid.append(row_f)
            back_grid.append(row_b)
        p_faces = []
        for j in range(nz):
            for i in range(nx):
                f = bm.faces.new((front_grid[j][i], front_grid[j][i + 1], front_grid[j + 1][i + 1], front_grid[j + 1][i]))
                f.smooth = True
                p_faces.append(f)
        # Tuck perimeter walls cleanly down to garment surface (left, right, bottom) + beveled top cuff
        for j in range(nz):
            bm.faces.new((back_grid[j][0], front_grid[j][0], front_grid[j + 1][0], back_grid[j + 1][0]))
            bm.faces.new((front_grid[j][nx], back_grid[j][nx], back_grid[j + 1][nx], front_grid[j + 1][nx]))
        for i in range(nx):
            bm.faces.new((back_grid[0][i], back_grid[0][i + 1], front_grid[0][i + 1], front_grid[0][i]))
            bm.faces.new((front_grid[nz][i], front_grid[nz][i + 1], back_grid[nz][i + 1], back_grid[nz][i]))
        bm.normal_update()
        bm.to_mesh(garment_obj.data)
        bm.free()
        garment_obj.data.update()
        return {"pocket_side": str(side).upper(), "added_pocket": True, "pocket_quads": len(p_faces)}

    seam_e = [e for e in bm.edges if e.seam] or [e for e in bm.edges if e.is_boundary]
    kind_u = str(stitch_kind).upper()
    if kind_u == "SEAM_INDENT":
        for v in {v for e in seam_e for v in e.verts}:
            v.co -= v.normal * 0.0018
        bm.normal_update()
        count = len(seam_e)
    else:
        bm.normal_update()
        bvh = BVHTree.FromBMesh(bm)
        count, acc, step = 0, 0.0, max(0.004, float(spacing_mm) * 0.001)
        for e in seam_e:
            acc += e.calc_length()
            if acc >= step and count < 64:
                acc = 0.0
                mid = 0.5 * (e.verts[0].co + e.verts[1].co)
                tang = (e.verts[1].co - e.verts[0].co)
                nrm = (e.verts[0].normal + e.verts[1].normal)
                _p, _x, _y, _z, mat = _surface_basis(bvh, mid, nrm if nrm.length > 1e-6 else Vector((0, -1, 0)), tang if tang.length > 1e-6 else Vector((0, 0, 1)))
                if kind_u in ("BUTTONS", "RIVETS"):
                    r1, r2, dp, segs = (0.0055, 0.0052, 0.0024, 12) if kind_u == "BUTTONS" else (0.0034, 0.0020, 0.0018, 10)
                    r = bmesh.ops.create_cone(
                        bm, cap_ends=True, cap_tris=False, segments=segs, radius1=r1, radius2=r2, depth=dp,
                        matrix=mat @ Matrix.Translation((0.0, 0.0, dp * 0.5 + 0.0004)),
                    )
                    rim_e = list({ed for v in r["verts"] for ed in v.link_edges})
                    bmesh.ops.bevel(bm, geom=rim_e, offset=0.0005, segments=2, affect="EDGES", clamp_overlap=True)
                    for v in r["verts"]:
                        if v.is_valid:
                            for f in v.link_faces:
                                f.smooth = True
                else:
                    _add_beveled_prism(bm, -0.0008, 0.0008, -0.0028, 0.0028, 0.0002, 0.0013, mat, 0.0003, 1, 0.85)
                count += 1
    bm.normal_update()
    bm.to_mesh(garment_obj.data)
    bm.free()
    garment_obj.data.update()
    return {"stitch_kind": str(stitch_kind).upper(), "elements_placed": count}


def store_attribute_for_material(obj, attr_name=ATTR_BROKEN_EDGE, *, blur_iters=2, normalize=True, fallback_fn=None, track_id=None):
    """Blur and normalize a procedural garment point attribute and expose it as a Shader Attribute node."""
    if obj is None or obj.type != "MESH" or not obj.data.vertices:
        raise ValueError("Store Attribute for Material requires a valid MESH target")
    aname = (attr_name or ATTR_BROKEN_EDGE).strip()
    attr = obj.data.attributes.get(aname)
    if attr is None and fallback_fn is not None:
        fallback_fn(obj)
        attr = obj.data.attributes.get(aname) or obj.data.attributes.get(ATTR_PART_FACTOR)
        aname = attr.name if attr is not None else aname
    nv = len(obj.data.vertices)
    vals = np.zeros(nv, dtype=np.float64)
    if attr is not None:
        attr.data.foreach_get("value", vals)
    if int(blur_iters) > 0:
        adj = [[] for _ in range(nv)]
        for e in obj.data.edges:
            a, b = e.vertices[0], e.vertices[1]
            adj[a].append(b)
            adj[b].append(a)
        for _ in range(max(0, min(8, int(blur_iters)))):
            nxt = vals.copy()
            for i in range(nv):
                if adj[i]:
                    nxt[i] = 0.5 * vals[i] + 0.5 * float(np.mean(vals[adj[i]]))
            vals = nxt
    if normalize and float(np.ptp(vals)) > 1e-6:
        vals = (vals - float(vals.min())) / float(np.ptp(vals))
    write_point_float_attr(obj.data, aname, vals)
    obj.data.update()

    slot_idx, mat = next(((i, m) for i, m in enumerate(obj.data.materials) if m is not None), (-1, None))
    if mat is None:
        mat = bpy.data.materials.new(f"{obj.name[:24]}_ProcMat")
        if track_id is not None:
            track_id(mat)
        mat.use_nodes = True
        obj.data.materials.append(mat)
    elif track_id is not None:
        mat = mat.copy()
        track_id(mat)
        obj.data.materials[slot_idx] = mat
    if not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    node_name = f"AngeloAttr_{aname[:20]}"
    an = nt.nodes.get(node_name) or nt.nodes.new("ShaderNodeAttribute")
    an.name = node_name
    an.attribute_name = aname
    from . import material_display_sync
    material_display_sync.sync(mat, material_display_sync.CREATED if slot_idx < 0 else material_display_sync.EDITED)
    return {"attribute": aname, "material": mat.name, "blur_iters": int(blur_iters), "max_val": round(float(vals.max()), 3)}
