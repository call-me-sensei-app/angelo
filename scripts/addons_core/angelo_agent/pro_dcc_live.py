# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live scene materializers for Wave 3B Pro DCC ops (Digital Asset, Modular Rail Sweep, Frustum Scatter)."""

import math

import bmesh
import bpy
from mathutils import Matrix, Vector
import numpy as np

from .refusal_codes import RefusalError


def execute_pro_dcc_live_item(scene, item, originals, aliases):
    """Materialize Wave 3B live scene objects (Digital Asset, Modular Rail, Frustum Scatter)."""
    def _live(ref):
        if not ref:
            return None
        return originals.get(ref) or aliases.get(ref) or scene.objects.get(ref) or bpy.data.objects.get(ref)

    kind = item["kind"]
    if kind == "INSTANTIATE_ASSET":
        pkg = item["pkg"]
        sc_u = float(item["overrides"].get("scale", 1.0))
        verts = [(float(v[0]) * sc_u, float(v[1]) * sc_u, float(v[2]) * sc_u) for v in pkg["verts"]]
        me = bpy.data.meshes.new(f"{item['name']}_Mesh")
        me.from_pydata(verts, [], pkg["faces"])
        me.update()
        ob = bpy.data.objects.new(item["name"], me)
        cprops = pkg.get("custom_props")
        if isinstance(cprops, dict):
            for k, v in cprops.items():
                if not str(k).startswith("angelo_") and isinstance(v, (int, float, str, bool)):
                    ob[k] = v
        ob["angelo_asset_source"] = str(pkg.get("name", ""))
        bc = pkg.get("base_color")
        if isinstance(bc, list) and len(bc) == 4:
            mat = bpy.data.materials.new(f"{item['name']}_Mat")
            mat.use_nodes = True
            bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf and "Base Color" in bsdf.inputs:
                bsdf.inputs["Base Color"].default_value = tuple(float(c) for c in bc)
            ob.data.materials.append(mat)
        prms = pkg.get("params")
        if isinstance(prms, list) and prms:
            ng = bpy.data.node_groups.new(f"{item['name']}_AssetGN", "GeometryNodeTree")
            ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
            ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
            ni, no = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
            ng.links.new(ni.outputs["Geometry"], no.inputs["Geometry"])
            md = ob.modifiers.new("Angelo_AssetParams", "NODES")
            md.node_group = ng
            for prm in prms:
                if not isinstance(prm, dict) or not isinstance(prm.get("name"), str):
                    continue
                stype = prm.get("type", "NodeSocketFloat")
                if stype in {"NodeSocketFloat", "NodeSocketInt"}:
                    sock = ng.interface.new_socket(prm["name"], in_out="INPUT", socket_type=stype)
                    val = item["overrides"].get(prm["name"], prm.get("default", 1.0))
                    sock.default_value = int(round(float(val))) if stype == "NodeSocketInt" else float(val)
                    md[sock.identifier] = sock.default_value
        scene.collection.objects.link(ob)
        return {"instance": ob.name}

    if kind == "MODULAR_RAIL":
        p = item["params"]
        pts = [Vector(pt) for pt in p["path_points"]]
        if len(pts) < 2:
            raise RefusalError("modular_rail_sweep requires at least 2 path_points", code="VALIDATION")
        seg_l, rh, rt, pr = float(p["segment_length_m"]), float(p["rail_height_m"]), float(p["rail_thickness_m"]), float(p["post_radius_m"])
        c_ang = math.radians(float(p["corner_angle_deg"]))
        bm = bmesh.new()
        posts, segs = 0, 0
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            d = b - a
            dist = d.length
            if dist < 1e-4:
                continue
            tang = d.normalized()
            rot4 = tang.to_track_quat("X", "Z").to_matrix().to_4x4()
            n_seg = max(1, int(round(dist / seg_l)))
            actual_l = dist / float(n_seg)
            bar_l = max(0.02, actual_l - pr * 0.4)
            for k in range(n_seg):
                mid = a.lerp(b, (k + 0.5) / float(n_seg)) + Vector((0.0, 0.0, rh * 0.5))
                mat = Matrix.Translation(mid) @ rot4 @ Matrix.Diagonal((bar_l, rt, rh, 1.0))
                bmesh.ops.create_cube(bm, size=1.0, matrix=mat)
                segs += 1
            if i > 0:
                prev_d = (pts[i] - pts[i - 1]).normalized()
                if prev_d.angle(tang, 0.0) >= c_ang:
                    bmesh.ops.create_cone(bm, cap_ends=True, segments=8, radius1=pr, radius2=pr, depth=rh + 0.12,
                                          matrix=Matrix.Translation(a + Vector((0.0, 0.0, (rh + 0.12) * 0.5))))
                    posts += 1
        if p.get("add_end_caps", True):
            for ep in (pts[0], pts[-1]):
                bmesh.ops.create_cone(bm, cap_ends=True, segments=8, radius1=pr * 1.15, radius2=pr * 1.15, depth=rh + 0.16,
                                      matrix=Matrix.Translation(ep + Vector((0.0, 0.0, (rh + 0.16) * 0.5))))
                posts += 1
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        me = bpy.data.meshes.new(f"{p['rail_name']}_Mesh")
        bm.to_mesh(me)
        bm.free()
        ob = bpy.data.objects.new(p["rail_name"], me)
        scene.collection.objects.link(ob)
        return {"rail_name": ob.name, "segments": segs, "posts": posts}

    # FRUSTUM_SCATTER
    p = item["params"]
    surf = _live(item["surface_ref"])
    if surf is None or surf.type != "MESH":
        return {"scatter_name": p["scatter_name"], "kept": 0}
    cam = _live(item.get("camera_ref")) or scene.camera
    inst_obj = _live(item.get("instance_ref"))
    rng = np.random.default_rng(int(p["seed"]))
    mw = surf.matrix_world
    nmat = mw.to_3x3().inverted_safe().transposed()
    max_cos = math.cos(math.radians(float(p["max_slope_deg"])))
    max_d = float(p["max_distance_m"])
    margin = float(p["frustum_margin"])
    min_sp2 = float(p["min_spacing_m"]) ** 2

    bm = bmesh.new()
    bm.from_mesh(surf.data)
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    tris = [(mw @ f.verts[0].co, mw @ f.verts[1].co, mw @ f.verts[2].co, (nmat @ f.normal).normalized()) for f in bm.faces if len(f.verts) == 3]
    bm.free()
    if not tris:
        return {"scatter_name": p["scatter_name"], "kept": 0}
    areas = np.array([0.5 * (b - a).cross(c - a).length for a, b, c, _ in tris], dtype=np.float64)
    tot_a = float(areas.sum())
    if tot_a <= 1e-12:
        return {"scatter_name": p["scatter_name"], "kept": 0}
    probs = areas / tot_a
    chosen_f = rng.choice(len(tris), size=int(p["candidate_count"]), p=probs)

    cam_inv = cam.matrix_world.inverted() if (cam is not None and cam.type == "CAMERA") else None
    cam_ortho, tan_x, tan_y, ortho_hx, ortho_hy = False, 0.7, 0.7, 5.0, 5.0
    if cam_inv is not None:
        vf = cam.data.view_frame(scene=scene)
        xs_f, ys_f, zs_f = [abs(v.x) for v in vf], [abs(v.y) for v in vf], [abs(v.z) for v in vf]
        if cam.data.type == "ORTHO":
            cam_ortho, ortho_hx, ortho_hy = True, max(xs_f), max(ys_f)
        else:
            fz = max(1e-5, max(zs_f))
            tan_x, tan_y = max(xs_f) / fz, max(ys_f) / fz

    kept = []
    min_sp = max(0.0, float(p["min_spacing_m"]))
    grid = {} if min_sp > 1e-9 else None
    inv_cell = (1.0 / min_sp) if min_sp > 1e-9 else 0.0
    culled_slope, culled_frustum = 0, 0
    for fi in chosen_f:
        a, b, c, nrm = tris[int(fi)]
        if nrm.z < max_cos:
            culled_slope += 1
            continue
        r1, r2 = float(rng.uniform()), float(rng.uniform())
        if r1 + r2 > 1.0:
            r1, r2 = 1.0 - r1, 1.0 - r2
        pt = a + (b - a) * r1 + (c - a) * r2
        if cam_inv is not None:
            cp = cam_inv @ pt
            z_d = -cp.z
            if z_d <= 0.05 or z_d > max_d:
                culled_frustum += 1
                continue
            lim_x = (ortho_hx if cam_ortho else z_d * tan_x) * (1.0 + margin)
            lim_y = (ortho_hy if cam_ortho else z_d * tan_y) * (1.0 + margin)
            if abs(cp.x) > lim_x or abs(cp.y) > lim_y:
                culled_frustum += 1
                continue
        if grid is not None:
            cx, cy, cz = int(math.floor(pt.x * inv_cell)), int(math.floor(pt.y * inv_cell)), int(math.floor(pt.z * inv_cell))
            too_close = False
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        bucket = grid.get((cx + dx, cy + dy, cz + dz))
                        if bucket and any((pt - q).length_squared < min_sp2 for q in bucket):
                            too_close = True
                            break
                    if too_close:
                        break
                if too_close:
                    break
            if too_close:
                continue
            grid.setdefault((cx, cy, cz), []).append(pt)
        kept.append(pt)

    me = bpy.data.meshes.new(f"{p['scatter_name']}_Mesh")
    me.from_pydata([tuple(pt) for pt in kept], [], [])
    me.update()
    ob = bpy.data.objects.new(p["scatter_name"], me)
    scene.collection.objects.link(ob)
    if inst_obj is not None:
        ng = bpy.data.node_groups.new(f"{p['scatter_name']}_InstGN", "GeometryNodeTree")
        ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        ni, no = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
        oi = ng.nodes.new("GeometryNodeObjectInfo")
        oi.inputs["Object"].default_value = inst_obj
        iop = ng.nodes.new("GeometryNodeInstanceOnPoints")
        ng.links.new(ni.outputs["Geometry"], iop.inputs["Points"])
        ng.links.new(oi.outputs["Geometry"], iop.inputs["Instance"])
        ng.links.new(iop.outputs["Instances"], no.inputs["Geometry"])
        ob.modifiers.new("Angelo_FrustumInstances", "NODES").node_group = ng
    return {"scatter_name": ob.name, "kept": len(kept), "culled_slope": culled_slope,
            "culled_frustum": culled_frustum, "instanced": inst_obj.name if inst_obj else None}
