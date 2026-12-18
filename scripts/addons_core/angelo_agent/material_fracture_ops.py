# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Material-aware 3D fracturing (wood splinters, radial glass, concrete, Voronoi) with glue/stress bonds & dynamics."""

import math
import random

import bmesh
import bpy
from mathutils import Matrix, Vector
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .refusal_codes import RefusalError
from .v27_physics_spec import FRACTURE_MATERIALS


def _material_sites(pts, count, mtype, impact, seed):
    rng = random.Random(int(seed))
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    span = Vector((max(0.02, mx.x - mn.x), max(0.02, mx.y - mn.y), max(0.02, mx.z - mn.z)))
    imp = Vector((float(impact[0]), float(impact[1]), float(impact[2])))
    sites = []
    for i in range(int(count)):
        if mtype == "GLASS_RADIAL":
            ring = (i // max(1, count // 3)) + 1
            ang = 2.0 * math.pi * (i / max(1, count)) + rng.uniform(-0.08, 0.08)
            rad = (0.14 * ring) * max(span.x, span.y)
            p = Vector((imp.x + math.cos(ang) * rad, imp.y + math.sin(ang) * rad,
                        rng.uniform(mn.z + 0.1 * span.z, mx.z - 0.1 * span.z)))
        elif mtype == "WOOD_SPLINTERS":
            # Elongated grain fibers along local Z: tight X/Y spacing, sparse Z cuts
            p = Vector((rng.uniform(mn.x, mx.x), rng.uniform(mn.y, mx.y),
                        mn.z + span.z * (0.2 + 0.6 * ((i % 3) / 2.0) + rng.uniform(-0.08, 0.08))))
        elif mtype == "CONCRETE_RUBBLE":
            # Concentrated near impact + outer rubble chunks
            if i < count // 2:
                p = imp + Vector((rng.gauss(0, 0.2 * span.x), rng.gauss(0, 0.2 * span.y), rng.gauss(0, 0.2 * span.z)))
            else:
                p = Vector((rng.uniform(mn.x, mx.x), rng.uniform(mn.y, mx.y), rng.uniform(mn.z, mx.z)))
        else:
            p = Vector((rng.uniform(mn.x, mx.x), rng.uniform(mn.y, mx.y), rng.uniform(mn.z, mx.z)))
        sites.append(p)
    return sites, (mn + mx) * 0.5, span


def _simulate_fracture_clusters(shards, imp_pt_w, impulse_ns, f_rad, glue_mpa, mat_cfg, sim_frames, ground_z, fps=24.0):
    """Simulate shard glue stress network and ballistic 6-DOF dynamics in world space."""
    n = len(shards)
    if n == 0:
        return 0, 0, 0
    density = float(mat_cfg["density"])
    restit = float(mat_cfg["restitution"])
    fric = float(mat_cfg["friction"])

    masses = [max(0.05, max(1e-4, sh["volume_w"]) * density) for sh in shards]
    bonds = []
    for i in range(n):
        for j in range(i + 1, n):
            d = (shards[i]["center_w"] - shards[j]["center_w"]).length
            r_sum = shards[i]["radius_w"] + shards[j]["radius_w"]
            if d < r_sum * 1.15:
                contact_area = max(1e-4, math.pi * (0.35 * min(shards[i]["radius_w"], shards[j]["radius_w"])) ** 2)
                max_imp = glue_mpa * 1e3 * contact_area
                bonds.append({"i": i, "j": j, "max_imp": max_imp, "broken": False})

    # Normalize radial falloff weights so total delivered impulse never exceeds impulse_ns, and tau = r x J
    falls = [max(0.0, 1.0 - (sh["center_w"] - imp_pt_w).length / max(0.05, f_rad)) for sh in shards]
    fall_sum = sum(falls)
    vels = [Vector((0.0, 0.0, 0.0)) for _ in range(n)]
    ang_vels = [Vector((0.0, 0.0, 0.0)) for _ in range(n)]
    if fall_sum > 1e-8 and abs(impulse_ns) > 1e-12:
        for i, sh in enumerate(shards):
            if falls[i] <= 0.0:
                continue
            dv = sh["center_w"] - imp_pt_w
            dist = dv.length
            dir_v = dv.normalized() if dist > 1e-6 else Vector((0.0, 0.0, 1.0))
            j_mag = impulse_ns * (falls[i] / fall_sum)
            j_vec = dir_v * j_mag
            vels[i] = j_vec / masses[i]
            # Offset lever arm from impact point produces physical angular impulse tau = r x J / I
            r_arm = Vector((0.0, 0.0, -0.35 * sh["radius_w"]))
            inertia = max(1e-4, 0.4 * masses[i] * (sh["radius_w"] ** 2))
            ang_vels[i] = r_arm.cross(j_vec) / inertia

    broken_cnt = 0
    for b in bonds:
        i, j = b["i"], b["j"]
        rel_imp = (vels[i] - vels[j]).length * min(masses[i], masses[j])
        if rel_imp > b["max_imp"]:
            b["broken"] = True
            broken_cnt += 1

    parent = list(range(n))
    def _find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for b in bonds:
        if not b["broken"]:
            ri, rj = _find(b["i"]), _find(b["j"])
            if ri != rj:
                parent[rj] = ri
    clusters = {}
    for i in range(n):
        clusters.setdefault(_find(i), []).append(i)
    for idxs in clusters.values():
        if len(idxs) > 1:
            tot_m = sum(masses[k] for k in idxs)
            avg_v = sum((vels[k] * masses[k] for k in idxs), Vector((0, 0, 0))) / max(1e-6, tot_m)
            for k in idxs:
                vels[k] = avg_v.copy()

    dt = 1.0 / max(1.0, float(fps))
    for _ in range(int(sim_frames)):
        for i, sh in enumerate(shards):
            if vels[i].length < 1e-4 and sh["center_w"].z + sh["offset_w"].z <= ground_z + sh["radius_w"]:
                continue
            vels[i].z -= 9.81 * dt
            sh["offset_w"] += vels[i] * dt
            sh["rot_w"] += ang_vels[i] * dt
            curr_z = sh["center_w"].z + sh["offset_w"].z
            if curr_z - sh["radius_w"] * 0.6 < ground_z:
                sh["offset_w"].z = (ground_z + sh["radius_w"] * 0.6) - sh["center_w"].z
                if vels[i].z < 0.0:
                    vels[i].z = -vels[i].z * restit
                    vels[i].x *= max(0.0, 1.0 - fric * 0.35)
                    vels[i].y *= max(0.0, 1.0 - fric * 0.35)
                    ang_vels[i] *= 0.85

    return broken_cnt, len(bonds) - broken_cnt, len(clusters)


def apply_material_fracture_sim(context, obj, operation):
    """Fracture ``obj`` with material-aware cell geometry, glue stress network, interior UVs & world-space dynamics."""
    _mesh(context, obj)
    p = operation["parameters"]
    mtype = p["material_type"]
    mat_cfg = FRACTURE_MATERIALS[mtype]
    aniso = Vector(mat_cfg["anisotropy"])
    glue_mpa = float(p["glue_strength_mpa"] if p.get("glue_strength_mpa") is not None else mat_cfg["tensile_mpa"])
    mw = obj.matrix_world
    det_mw = mw.determinant()
    if abs(det_mw) < 1e-12:
        raise RefusalError("material_fracture_sim: target object has singular (zero-scale) transform", code="VALIDATION")
    inv_mw = mw.inverted()
    inv_rot3 = inv_mw.to_3x3()
    imp_pt_w = Vector((float(p["impact_point"][0]), float(p["impact_point"][1]), float(p["impact_point"][2])))
    imp_local = inv_mw @ imp_pt_w

    src_bm = bmesh.new()
    src_bm.from_mesh(obj.data)
    if len(src_bm.verts) < 4:
        src_bm.free()
        return _readback(obj, operation, fracture={"shard_count": 0})
    sites, mesh_ctr, _span = _material_sites([v.co for v in src_bm.verts], p["shard_count"], mtype, imp_local, p["seed"])
    src_bm.free()

    shards = []
    watertight = 0
    for idx, si in enumerate(sites):
        sbm = bmesh.new()
        sbm.from_mesh(obj.data)
        for j, sj in enumerate(sites):
            if j == idx:
                continue
            # Exact anisotropic Voronoi metric bisector: n = M * (sj - si), M = diag(1/a_x^2, 1/a_y^2, 1/a_z^2)
            diff = sj - si
            if diff.length < 1e-6:
                continue
            mid = (si + sj) * 0.5
            nrm = Vector((
                diff.x / (max(0.05, aniso.x) ** 2),
                diff.y / (max(0.05, aniso.y) ** 2),
                diff.z / (max(0.05, aniso.z) ** 2),
            )).normalized()
            geom = list(sbm.verts) + list(sbm.edges) + list(sbm.faces)
            bmesh.ops.bisect_plane(sbm, geom=geom, dist=1e-5, plane_co=mid, plane_no=nrm, clear_outer=True)
            bnd = [e for e in sbm.edges if e.is_boundary]
            if bnd:
                bmesh.ops.holes_fill(sbm, edges=bnd, sides=0)
            if not sbm.verts:
                break
        if len(sbm.faces) < 4:
            sbm.free()
            continue
        bmesh.ops.recalc_face_normals(sbm, faces=list(sbm.faces))
        if all(not e.is_boundary for e in sbm.edges):
            watertight += 1
        ctr = sum((v.co for v in sbm.verts), Vector((0, 0, 0))) / len(sbm.verts)
        ctr_w = mw @ ctr
        rad_w = max((mw @ v.co - ctr_w).length for v in sbm.verts)
        vol_w = abs(sbm.calc_volume()) * abs(det_mw)
        verts_co = [v.co.copy() for v in sbm.verts]
        v_idx = {v: k for k, v in enumerate(sbm.verts)}
        faces_idx = [[v_idx[v] for v in f.verts] for f in sbm.faces]
        sbm.free()
        exp_dir_w = (ctr_w - (mw @ mesh_ctr))
        exp_w = exp_dir_w.normalized() * float(p.get("explode_preview", 0.02)) if exp_dir_w.length > 1e-6 else Vector((0, 0, 0))
        shards.append({
            "verts": verts_co, "faces": faces_idx, "center": ctr, "center_w": ctr_w,
            "radius_w": max(0.02, rad_w), "volume_w": vol_w,
            "offset_w": exp_w, "rot_w": Vector((0.0, 0.0, 0.0)),
        })

    fps = float(getattr(context.scene.render, "fps", 24))
    broken_b, intact_b, n_clusters = _simulate_fracture_clusters(
        shards, imp_pt_w, float(p["impact_impulse_ns"]), float(p["field_radius"]),
        glue_mpa, mat_cfg, int(p["sim_frames"]), float(p["ground_z"]), fps=fps,
    )

    out_bm = bmesh.new()
    uv_lay = out_bm.loops.layers.uv.verify()
    shard_payloads = []
    for s_idx, sh in enumerate(shards):
        rot_l = inv_rot3 @ sh["rot_w"]
        off_l = inv_rot3 @ sh["offset_w"]
        rot_m = Matrix.Rotation(rot_l.length, 3, rot_l.normalized()) if rot_l.length > 1e-6 else Matrix.Identity(3)
        c = sh["center"]
        transformed = [c + rot_m @ (co - c) + off_l for co in sh["verts"]]
        if p.get("separate_shards"):
            shard_payloads.append((f"{obj.name}_Shard_{s_idx:02d}", [tuple(v) for v in transformed], sh["faces"]))
        new_vs = [out_bm.verts.new(v) for v in transformed]
        for fi in sh["faces"]:
            try:
                f = out_bm.faces.new([new_vs[k] for k in fi])
                n = f.normal
                ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
                for lp in f.loops:
                    co = lp.vert.co
                    lp[uv_lay].uv = ((co.x, co.y) if az >= ax and az >= ay else ((co.y, co.z) if ax >= ay else (co.x, co.z)))
            except ValueError:
                pass
    bmesh.ops.recalc_face_normals(out_bm, faces=list(out_bm.faces))
    out_bm.to_mesh(obj.data)
    out_bm.free()
    obj.data.update()
    if shard_payloads:
        if hasattr(context, "track_id") and hasattr(context, "extras"):
            context.extras.setdefault("v260_voronoi_shards", []).append({
                "source_handle": operation.get("target"),
                "add_rigid_body": False,
                "shards": shard_payloads,
            })
        else:
            for sname, sverts, sfaces in shard_payloads:
                sm = bpy.data.meshes.new(sname)
                sm.from_pydata(sverts, [], sfaces)
                sm.update()
                so = bpy.data.objects.new(sname, sm)
                so.matrix_world = obj.matrix_world.copy()
                context.scene.collection.objects.link(so)
    _update_stage(context)
    return _readback(obj, operation, material_fracture={
        "material_type": mtype,
        "shard_count": len(shards),
        "watertight_shards": watertight,
        "broken_bonds": broken_b,
        "intact_bonds": intact_b,
        "clusters": n_clusters,
        "result_faces": len(obj.data.polygons),
    })
