# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural Pattern-Free Body-Shell Garment Authoring Engine for Blender 5.3.

Implements:
- Anatomical Body Shell Extraction (any character mesh, smoothing hollows into clean outer garment shell)
- Cross-Body Garment Retargeting (Vertex Index or K-nearest surface cage transfer across body shapes)
- 3 Reusable Factor Mask Systems (Part Boundary Factor, XYZ Spatial Factor, Directional Normal Factor)
- Non-Destructive Edge-Ring Garment Growth (skirts, collars, sleeves, extended hems + UVMap + GrowStep)
- Sine-Wave Ruffle & Square-Wave Pleat Hem Shaping (ready for real XPBD cloth physics settling)
- Animatable Functional Zipper (physically opens/tilts garment via Shape Key + 3D teeth & slider mesh)
- Procedural Distressing & Frayed Threads (noise or weight-paint tears, flying-island cleanup, bridging threads)
- Procedural 3D Pockets, Seam Indents, Topstitching, Buttons & Rivets
- Non-Destructive Body Occlusion Masking (GeometryNodeDeleteGeometry or inward push on covered body faces)
- Blurred/Normalized Attribute-to-Material Shader Bridge
"""

import json
import math

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from .garment_procedural_details import (  # noqa: F401
    add_procedural_pocket_and_stitches,
    apply_broken_and_thread,
    apply_functional_zipper,
    store_attribute_for_material as _store_attr_impl,
    write_point_float_attr as _write_point_float_attr,
)
from .garment_procedural_spec import (
    ATTR_BODY_COVERED,
    ATTR_BROKEN_EDGE,
    ATTR_DIR_FACTOR,
    ATTR_GROW_STEP,
    ATTR_PART_FACTOR,
    ATTR_XYZ_FACTOR,
    BODY_MASK_MOD_NAME,
)


def store_attribute_for_material(obj, attr_name=ATTR_BROKEN_EDGE, *, blur_iters=2, normalize=True, track_id=None):
    return _store_attr_impl(
        obj, attr_name=attr_name, blur_iters=blur_iters, normalize=normalize,
        fallback_fn=compute_garment_factor_masks, track_id=track_id,
    )


def compute_garment_factor_masks(obj, *, axis="Z", dir_vec=(0.0, 0.0, 1.0)):
    """Compute reusable 0..1 Part Boundary Factor, XYZ Spatial Factor, and Directional Normal Factor."""
    if obj is None or obj.type != "MESH" or not obj.data.vertices:
        raise ValueError("Compute Factors requires a valid MESH target")
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.normal_update()
    nv = len(bm.verts)

    # 1. Part Boundary Factor: smooth geodesic BFS falloff extending inward from open garment rims.
    dist_rings = np.full(nv, 999.0, dtype=np.float64)
    queue = []
    for v in bm.verts:
        if v.is_boundary:
            dist_rings[v.index] = 0.0
            queue.append(v)
    head = 0
    while head < len(queue):
        cur = queue[head]
        head += 1
        d_next = dist_rings[cur.index] + 1.0
        for e in cur.link_edges:
            nb = e.other_vert(cur)
            if d_next < dist_rings[nb.index]:
                dist_rings[nb.index] = d_next
                queue.append(nb)
    finite = dist_rings < 900.0
    max_r = max(float(dist_rings[finite].max()), 1.0) if np.any(finite) else 1.0
    part_fac = np.where(finite, 1.0 - np.clip(dist_rings / max_r, 0.0, 1.0), 0.0)

    # 2. XYZ Spatial Factor: normalized 0..1 coordinate along selected axis.
    ax_i = 0 if str(axis).upper() == "X" else (1 if str(axis).upper() == "Y" else 2)
    coords = np.array([v.co[ax_i] for v in bm.verts], dtype=np.float64)
    c_lo, c_hi = float(coords.min()), float(coords.max())
    xyz_fac = np.clip((coords - c_lo) / max(c_hi - c_lo, 1e-5), 0.0, 1.0)

    # 3. Directional Normal Factor: dot product with target direction mapped to [0, 1].
    dv = Vector(dir_vec).normalized() if Vector(dir_vec).length > 1e-6 else Vector((0.0, 0.0, 1.0))
    dir_fac = np.clip([0.5 * (float(v.normal.dot(dv)) + 1.0) for v in bm.verts], 0.0, 1.0)
    bm.free()

    _write_point_float_attr(obj.data, ATTR_PART_FACTOR, part_fac)
    _write_point_float_attr(obj.data, ATTR_XYZ_FACTOR, xyz_fac)
    _write_point_float_attr(obj.data, ATTR_DIR_FACTOR, dir_fac)
    obj.data.update()
    return {"part_factor_max": round(float(part_fac.max()), 3), "xyz_attr": ATTR_XYZ_FACTOR, "dir_attr": ATTR_DIR_FACTOR}


def _face_in_zones(center, z0, h, cx, zones):
    zf = (center.z - z0) / max(h, 0.4)
    dx = center.x - cx
    zset = {str(z).upper() for z in zones}
    if "TORSO" in zset and 0.50 <= zf <= 0.83 and abs(dx) <= h * 0.16:
        return True
    if "CHEST" in zset and 0.65 <= zf <= 0.83 and abs(dx) <= h * 0.16:
        return True
    if "WAIST" in zset and 0.55 <= zf <= 0.68 and abs(dx) <= h * 0.15:
        return True
    if "HIP" in zset and 0.44 <= zf <= 0.58 and abs(dx) <= h * 0.18:
        return True
    if "NECK" in zset and 0.80 <= zf <= 0.88 and abs(dx) <= h * 0.08:
        return True
    if "ARM_L" in zset and 0.55 <= zf <= 0.84 and dx > h * 0.12:
        return True
    if "ARM_R" in zset and 0.55 <= zf <= 0.84 and dx < -h * 0.12:
        return True
    if "LEG_L" in zset and 0.04 <= zf <= 0.50 and dx >= 0.0:
        return True
    if "LEG_R" in zset and 0.04 <= zf <= 0.50 and dx <= 0.0:
        return True
    return False


def extract_body_shell(body_obj, scene, *, zones=("TORSO",), offset_mm=5.0, smooth_iters=4, name=""):
    """Extract a clean smoothed outer garment shell directly from anatomical body mesh zones."""
    if body_obj is None or body_obj.type != "MESH" or not body_obj.data.polygons:
        raise ValueError("Body Shell extraction requires a valid avatar MESH")
    mw = body_obj.matrix_world
    pts = [mw @ v.co for v in body_obj.data.vertices]
    z0, z1 = min(p.z for p in pts), max(p.z for p in pts)
    h = max(z1 - z0, 0.4)
    cx = 0.5 * (min(p.x for p in pts) + max(p.x for p in pts))

    src = bmesh.new()
    src.from_mesh(body_obj.data)
    from . import mesh_transform
    mesh_transform.bake(src, mw)
    src.normal_update()
    keep_f = [f for f in src.faces if _face_in_zones(f.calc_center_median(), z0, h, cx, zones)]
    if not keep_f:
        keep_f = list(src.faces)
    del_f = [f for f in src.faces if f not in set(keep_f)]
    if del_f:
        bmesh.ops.delete(src, geom=del_f, context="FACES")
    loose = [v for v in src.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(src, geom=loose, context="VERTS")
    src.normal_update()

    # Smooth anatomical hollows (cleavage/groin/ribs) into a tailored outer shell and push outward.
    off_m = max(0.0005, float(offset_mm) * 0.001)
    for v in src.verts:
        v.co += v.normal * off_m
    if int(smooth_iters) > 0:
        bmesh.ops.smooth_vert(src, verts=list(src.verts), factor=0.45, use_axis_x=True, use_axis_y=True, use_axis_z=False)
        for _ in range(max(0, int(smooth_iters) - 1)):
            bmesh.ops.smooth_vert(src, verts=[v for v in src.verts if not v.is_boundary], factor=0.35, use_axis_x=True, use_axis_y=True, use_axis_z=True)

    # Guarantee zero body penetration after smoothing.
    body_obj.data.calc_loop_triangles()
    bvh = BVHTree.FromPolygons([mw @ v.co for v in body_obj.data.vertices], [tuple(t.vertices) for t in body_obj.data.loop_triangles], all_triangles=True)
    for v in src.verts:
        loc, nrm, _i, _d = bvh.find_nearest(v.co)
        if loc is not None and nrm.length > 1e-6:
            nu = nrm.normalized()
            sd = float((v.co - loc).dot(nu))
            if sd < off_m * 0.7:
                v.co = loc + nu * (off_m + 0.0005)
    src.normal_update()

    sh_name = (name or "").strip() or f"{body_obj.name}_Shell"
    mesh = bpy.data.meshes.new(sh_name)
    src.to_mesh(mesh)
    src.free()
    mesh.update()
    for p in mesh.polygons:
        p.use_smooth = True
    obj = bpy.data.objects.new(sh_name, mesh)
    scene.collection.objects.link(obj)
    compute_garment_factor_masks(obj)
    return {"shell_object": obj, "shell_name": obj.name, "faces": len(mesh.polygons), "verts": len(mesh.vertices), "zones": list(zones)}


def retarget_garment_to_body(garment_obj, source_body, target_body, *, sample_by="AUTO", blend_factor=1.0):
    """Adapt an existing garment cleanly onto a different character body shape (same or different topology)."""
    if garment_obj is None or source_body is None or target_body is None:
        raise ValueError("Retarget Body Shape requires garment, source body, and target body MESH objects")
    gmw, gmw_inv = garment_obj.matrix_world, garment_obj.matrix_world.inverted()
    smw, tmw = source_body.matrix_world, target_body.matrix_world
    s_pts = np.array([tuple(smw @ v.co) for v in source_body.data.vertices], dtype=np.float64)
    t_pts = np.array([tuple(tmw @ v.co) for v in target_body.data.vertices], dtype=np.float64)
    g_pts = np.array([tuple(gmw @ v.co) for v in garment_obj.data.vertices], dtype=np.float64)
    if not len(s_pts) or not len(t_pts) or not len(g_pts):
        raise ValueError("Retarget Body Shape meshes must contain vertices")

    mode = str(sample_by or "AUTO").upper()
    same_topo = (len(s_pts) == len(t_pts))
    use_idx = (mode == "VERTEX_INDEX" or (mode == "AUTO" and same_topo)) and same_topo
    fac = max(0.0, min(1.0, float(blend_factor)))

    if use_idx:
        # Exact per-vertex correspondence displacement via KDTree (O((N+M) log M)).
        deltas = t_pts - s_pts
        kd = KDTree(len(s_pts))
        for idx, pt in enumerate(s_pts):
            kd.insert((float(pt[0]), float(pt[1]), float(pt[2])), idx)
        kd.balance()
        k_n = min(4, len(s_pts))
        for i, gp in enumerate(g_pts):
            hits = kd.find_n(Vector((float(gp[0]), float(gp[1]), float(gp[2]))), k_n)
            k_ids = [idx for _co, idx, _d in hits]
            w = np.array([1.0 / max(d, 1e-4) for _co, _idx, d in hits], dtype=np.float64)
            w /= w.sum()
            shift = np.sum(deltas[k_ids] * w[:, None], axis=0)
            new_w = gp + fac * shift
            garment_obj.data.vertices[i].co = gmw_inv @ Vector((float(new_w[0]), float(new_w[1]), float(new_w[2])))
        method = "VERTEX_INDEX"
    else:
        # Cross-topology bounding-box + nearest-surface offset retargeting.
        s_lo, s_hi = s_pts.min(axis=0), s_pts.max(axis=0)
        t_lo, t_hi = t_pts.min(axis=0), t_pts.max(axis=0)
        s_span = np.maximum(s_hi - s_lo, 1e-4)
        t_span = np.maximum(t_hi - t_lo, 1e-4)
        target_body.data.calc_loop_triangles()
        t_bvh = BVHTree.FromPolygons([Vector(p) for p in t_pts], [tuple(t.vertices) for t in target_body.data.loop_triangles], all_triangles=True)
        for i, gp in enumerate(g_pts):
            mapped = t_lo + ((gp - s_lo) / s_span) * t_span
            p_v = Vector((float(mapped[0]), float(mapped[1]), float(mapped[2])))
            loc, nrm, _idx, _d = t_bvh.find_nearest(p_v)
            if loc is not None and nrm.length > 1e-6 and float((p_v - loc).dot(nrm.normalized())) < 0.003:
                p_v = loc + nrm.normalized() * 0.004
            blended = Vector(gp).lerp(p_v, fac)
            garment_obj.data.vertices[i].co = gmw_inv @ blended
        method = "SURFACE_TRANSFER"

    garment_obj.data.update()
    return {"method": method, "verts_retargeted": len(g_pts), "blend_factor": round(fac, 3)}


def _select_opening_edges(bm, opening="BOTTOM"):
    b_edges = [e for e in bm.edges if e.is_boundary]
    if not b_edges:
        return []
    op = str(opening or "BOTTOM").upper()
    mids = [0.5 * (e.verts[0].co + e.verts[1].co) for e in b_edges]
    if op == "BOTTOM":
        z_cut = min(m.z for m in mids) + 0.15 * max(max(m.z for m in mids) - min(m.z for m in mids), 0.05)
        return [e for e, m in zip(b_edges, mids) if m.z <= z_cut]
    if op == "TOP":
        z_cut = max(m.z for m in mids) - 0.15 * max(max(m.z for m in mids) - min(m.z for m in mids), 0.05)
        return [e for e, m in zip(b_edges, mids) if m.z >= z_cut]
    if op == "LEFT":
        x_cut = max(m.x for m in mids) - 0.18 * max(max(m.x for m in mids) - min(m.x for m in mids), 0.05)
        return [e for e, m in zip(b_edges, mids) if m.x >= x_cut]
    x_cut = min(m.x for m in mids) + 0.18 * max(max(m.x for m in mids) - min(m.x for m in mids), 0.05)
    return [e for e, m in zip(b_edges, mids) if m.x <= x_cut]


def edge_grow_garment(garment_obj, *, opening="BOTTOM", iterations=4, extrude_mm=32.0, radial_scale=1.04, curve_profile=0.0):
    """Grow clean quad edge rings from a garment opening (skirt/sleeve/collar/hem) with GrowStep & UVs."""
    if garment_obj is None or garment_obj.type != "MESH" or not garment_obj.data.vertices:
        raise ValueError("Edge Grow requires a valid MESH garment")
    bm = bmesh.new()
    bm.from_mesh(garment_obj.data)
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
    grow_layer = bm.verts.layers.float.get(ATTR_GROW_STEP) or bm.verts.layers.float.new(ATTR_GROW_STEP)
    ring_edges = _select_opening_edges(bm, opening)
    if not ring_edges:
        bm.free()
        raise ValueError(f"No open boundary edges found for opening {opening!r}")

    iters = max(1, min(16, int(iterations)))
    step_m = max(0.004, float(extrude_mm) * 0.001) / iters
    op = str(opening or "BOTTOM").upper()
    dir_v = Vector((0, 0, -1)) if op == "BOTTOM" else (Vector((0, 0, 1)) if op == "TOP" else (Vector((1, 0, -0.3)) if op == "LEFT" else Vector((-1, 0, -0.3)))).normalized()
    added_faces = 0

    for step_i in range(1, iters + 1):
        t = step_i / iters
        ring_verts = list({v for e in ring_edges for v in e.verts})
        ctr = sum((v.co for v in ring_verts), Vector((0, 0, 0))) / max(1, len(ring_verts))
        res = bmesh.ops.extrude_edge_only(bm, edges=ring_edges)
        new_vs = [g for g in res.get("geom", ()) if isinstance(g, bmesh.types.BMVert)]
        new_es = [g for g in res.get("geom", ()) if isinstance(g, bmesh.types.BMEdge) and g.is_boundary]
        new_fs = [g for g in res.get("geom", ()) if isinstance(g, bmesh.types.BMFace)]
        added_faces += len(new_fs)
        rad_mul = 1.0 + (float(radial_scale) - 1.0) / iters + float(curve_profile) * math.sin(math.pi * t) * 0.15
        for v in new_vs:
            radial = v.co - ctr
            radial.z = 0.0 if op in ("BOTTOM", "TOP") else radial.z
            v.co = ctr + radial * rad_mul + dir_v * step_m
            v[grow_layer] = float(t)
        for f in new_fs:
            for lp in f.loops:
                lp[uv_layer].uv = (float(lp.vert.co.x), float(lp.vert.co.z))
        ring_edges = new_es if new_es else ring_edges

    bm.normal_update()
    bm.to_mesh(garment_obj.data)
    bm.free()
    garment_obj.data.update()
    return {"opening": op, "iterations": iters, "added_faces": added_faces}


def apply_ruffle_wave_hem(garment_obj, *, opening="BOTTOM", frequency=10, amplitude_mm=16.0, squareness=0.0):
    """Shape sine-wave ruffles or square-wave pleats around a garment hem opening (ready for XPBD drape)."""
    if garment_obj is None or garment_obj.type != "MESH" or not garment_obj.data.vertices:
        raise ValueError("Ruffle & Wave requires a valid MESH garment")
    bm = bmesh.new()
    bm.from_mesh(garment_obj.data)
    bm.verts.ensure_lookup_table()
    ring_edges = _select_opening_edges(bm, opening)
    if not ring_edges:
        bm.free()
        raise ValueError("Ruffle & Wave requires an open garment boundary")
    ring_vs = {v for e in ring_edges for v in e.verts}
    ctr = sum((v.co for v in ring_vs), Vector((0, 0, 0))) / max(1, len(ring_vs))

    # BFS 3 rings inward for smooth ruffle decay.
    dist = {v: 0 for v in ring_vs}
    q = list(ring_vs)
    for cur in q:
        if dist[cur] >= 3:
            continue
        for e in cur.link_edges:
            nb = e.other_vert(cur)
            if nb not in dist:
                dist[nb] = dist[cur] + 1
                q.append(nb)

    amp_m = max(0.002, float(amplitude_mm) * 0.001)
    freq = max(2, int(frequency))
    sq = max(0.0, min(1.0, float(squareness)))
    moved = 0
    for v, d in dist.items():
        w = max(0.0, 1.0 - d / 3.5)
        ang = math.atan2(v.co.y - ctr.y, v.co.x - ctr.x)
        s = math.sin(ang * freq)
        wave = (1.0 - sq) * s + sq * math.tanh(s * 6.0)
        rad = Vector((v.co.x - ctr.x, v.co.y - ctr.y, 0.0))
        if rad.length > 1e-5:
            v.co += rad.normalized() * (amp_m * wave * w)
            moved += 1
    bm.normal_update()
    bm.to_mesh(garment_obj.data)
    bm.free()
    garment_obj.data.update()
    return {"shaped_verts": moved, "frequency": freq, "squareness": round(sq, 2)}


def attach_hide_body_geonodes(body_obj, *, track_id=None):
    """Attach a ``GeometryNodeDeleteGeometry`` modifier deleting faces tagged with ``ATTR_BODY_COVERED``."""
    ng = bpy.data.node_groups.new(f"{BODY_MASK_MOD_NAME}_{body_obj.name[:24]}", "GeometryNodeTree")
    if track_id is not None:
        track_id(ng)
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes, links = ng.nodes, ng.links
    gin, gout = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    n_attr = nodes.new("GeometryNodeInputNamedAttribute")
    n_attr.data_type = "BOOLEAN"
    n_attr.inputs["Name"].default_value = ATTR_BODY_COVERED
    n_del = nodes.new("GeometryNodeDeleteGeometry")
    n_del.domain = "FACE"
    links.new(gin.outputs[0], n_del.inputs["Geometry"])
    links.new(n_attr.outputs["Attribute"], n_del.inputs["Selection"])
    links.new(n_del.outputs["Geometry"], gout.inputs[0])
    old = body_obj.modifiers.get(BODY_MASK_MOD_NAME)
    if old is not None:
        body_obj.modifiers.remove(old)
    mod = body_obj.modifiers.new(BODY_MASK_MOD_NAME, "NODES")
    mod.node_group = ng
    return mod, ng


def hide_or_push_covered_body(body_obj, garment_obj, *, mode="MASK_GEONODES", margin_mm=10.0, push_mm=5.0, track_id=None):
    """Non-destructively hide (via GeoNodes DeleteGeometry) or push inward body faces covered by clothing."""
    if body_obj is None or garment_obj is None or body_obj.type != "MESH" or garment_obj.type != "MESH":
        raise ValueError("Body occlusion requires valid body and garment MESH objects")
    gmw, bmw = garment_obj.matrix_world, body_obj.matrix_world
    garment_obj.data.calc_loop_triangles()
    g_bvh = BVHTree.FromPolygons([gmw @ v.co for v in garment_obj.data.vertices], [tuple(t.vertices) for t in garment_obj.data.loop_triangles], all_triangles=True)
    margin_m = max(0.001, float(margin_mm) * 0.001)
    covered_polys, covered_verts = [False] * len(body_obj.data.polygons), set()
    for pi, p in enumerate(body_obj.data.polygons):
        cw = bmw @ p.center
        loc, nrm, _i, dist = g_bvh.find_nearest(cw)
        if loc is not None and dist <= margin_m and nrm.length > 1e-6 and float((cw - loc).dot(nrm.normalized())) <= 0.002:
            covered_polys[pi] = True
            covered_verts.update(p.vertices)
    mode_u = str(mode or "MASK_GEONODES").upper()
    if mode_u == "PUSH_IN":
        pm = max(0.001, float(push_mm) * 0.001)
        for vi in covered_verts:
            v = body_obj.data.vertices[vi]
            v.co = v.co - v.normal * pm
        body_obj.data.update()
        return {"mode": mode_u, "covered_faces": sum(covered_polys), "pushed_verts": len(covered_verts)}
    attr = body_obj.data.attributes.get(ATTR_BODY_COVERED)
    if attr is not None and (attr.domain != "FACE" or attr.data_type != "BOOLEAN"):
        body_obj.data.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = body_obj.data.attributes.new(name=ATTR_BODY_COVERED, type="BOOLEAN", domain="FACE")
    attr.data.foreach_set("value", covered_polys)
    if track_id is not None:
        body_obj.data["_angelo_pending_hide_body_mod"] = json.dumps({
            "mode": mode_u, "attr": ATTR_BODY_COVERED, "modifier": BODY_MASK_MOD_NAME,
            "garment": garment_obj.name, "margin_mm": round(float(margin_mm), 2),
        })
        body_obj.data.update()
        return {"mode": mode_u, "covered_faces": sum(covered_polys), "modifier": BODY_MASK_MOD_NAME, "deferred_modifier": True}
    body_obj.data.update()
    mod, _ng = attach_hide_body_geonodes(body_obj)
    return {"mode": mode_u, "covered_faces": sum(covered_polys), "modifier": mod.name}
