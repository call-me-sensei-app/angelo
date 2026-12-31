# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Material-aware 3D fracturing (wood splinters, radial glass, concrete, Voronoi) with glue/stress bonds & dynamics."""

import math
import random

import bmesh
import bpy
from mathutils import Matrix, Vector

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .jolt_physics_shapes import NOTCH_STRESS_FACTOR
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
            p = Vector((rng.uniform(mn.x, mx.x), rng.uniform(mn.y, mx.y),
                        mn.z + span.z * (0.2 + 0.6 * ((i % 3) / 2.0) + rng.uniform(-0.08, 0.08))))
        elif mtype == "CONCRETE_RUBBLE":
            if i < count // 2:
                p = imp + Vector((rng.gauss(0, 0.2 * span.x), rng.gauss(0, 0.2 * span.y), rng.gauss(0, 0.2 * span.z)))
            else:
                p = Vector((rng.uniform(mn.x, mx.x), rng.uniform(mn.y, mx.y), rng.uniform(mn.z, mx.z)))
        else:
            p = Vector((rng.uniform(mn.x, mx.x), rng.uniform(mn.y, mx.y), rng.uniform(mn.z, mx.z)))
        sites.append(p)
    return sites, (mn + mx) * 0.5, span


def build_shard_mesh(sname, verts, faces, faces_interior=None, *, materials=(), flip_winding=False):
    """Build a shard Mesh datablock preserving interior attribute, triplanar UVs, outward normals, and materials."""
    bm = bmesh.new()
    uv_lay = bm.loops.layers.uv.verify()
    int_lay = bm.faces.layers.float.new("angelo_fracture_interior")
    bvs = [bm.verts.new(tuple(float(c) for c in v)) for v in verts]
    for fk, fi in enumerate(faces):
        seq = list(reversed(fi)) if flip_winding else list(fi)
        try:
            f = bm.faces.new([bvs[int(k)] for k in seq])
            if faces_interior is not None and fk < len(faces_interior):
                f[int_lay] = float(faces_interior[fk])
            n = f.normal
            ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
            for lp in f.loops:
                co = lp.vert.co
                lp[uv_lay].uv = (
                    (co.x, co.y) if az >= ax and az >= ay else ((co.y, co.z) if ax >= ay else (co.x, co.z))
                )
        except ValueError:
            pass
    if bm.faces:
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    sm = bpy.data.meshes.new(sname)
    bm.to_mesh(sm)
    bm.free()
    for mat in materials:
        sm.materials.append(mat)
    sm.update()
    return sm


def _simulate_fracture_clusters(shards, imp_pt_w, impulse_ns, f_rad, glue_mpa, mat_cfg, sim_frames, ground_z, fps=24.0):
    """Simulate shard glue stress network and ballistic 6-DOF dynamics in world space."""
    n = len(shards)
    if n == 0:
        return 0, 0, 0
    density = float(mat_cfg["density"])
    restit = float(mat_cfg["restitution"])
    fric = float(mat_cfg["friction"])
    dt = 1.0 / max(1.0, float(fps))

    masses = [max(0.05, max(1e-4, sh["volume_w"]) * density) for sh in shards]
    bonds = []
    for i in range(n):
        mni, mxi = sh_bb_i = shards[i]["bbox_w"]
        for j in range(i + 1, n):
            mnj, mxj = shards[j]["bbox_w"]
            r_min = max(0.01, min(shards[i]["radius_w"], shards[j]["radius_w"]))
            pad = max(0.01, 0.12 * r_min)
            ov_x = min(mxi.x, mxj.x) - max(mni.x, mnj.x) + pad
            ov_y = min(mxi.y, mxj.y) - max(mni.y, mnj.y) + pad
            ov_z = min(mxi.z, mxj.z) - max(mni.z, mnj.z) + pad
            if ov_x <= 0.0 or ov_y <= 0.0 or ov_z <= 0.0:
                continue
            dims_ov = sorted((max(0.01, ov_x), max(0.01, ov_y), max(0.01, ov_z)))
            contact_area = max(1e-4, min(dims_ov[1] * dims_ov[2], math.pi * (0.5 * r_min) ** 2))
            max_force_n = max(1.0, float(glue_mpa) * 1.0e6 * NOTCH_STRESS_FACTOR * contact_area)
            bonds.append({"i": i, "j": j, "max_imp": max_force_n * dt, "broken": False})
        del sh_bb_i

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
    inv_lin3 = inv_mw.to_3x3()
    mw_lin3 = mw.to_3x3()
    imp_pt_w = Vector((float(p["impact_point"][0]), float(p["impact_point"][1]), float(p["impact_point"][2])))
    imp_local = inv_mw @ imp_pt_w

    src_bm = bmesh.new()
    src_bm.from_mesh(obj.data)
    if len(src_bm.verts) < 4:
        src_bm.free()
        return _readback(obj, operation, material_fracture={"shard_count": 0, "result_faces": len(obj.data.polygons)})
    sites, mesh_ctr, _span = _material_sites([v.co for v in src_bm.verts], p["shard_count"], mtype, imp_local, p["seed"])
    src_bm.free()

    shards = []
    watertight = 0
    for idx, si in enumerate(sites):
        sbm = bmesh.new()
        sbm.from_mesh(obj.data)
        int_lay = sbm.faces.layers.float.verify()
        nbr_lay = sbm.faces.layers.int.new("angelo_nbr_site")
        for f0 in sbm.faces:
            f0[int_lay] = 0.0
            f0[nbr_lay] = -1
        for j, sj in enumerate(sites):
            if j == idx:
                continue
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
                filled = bmesh.ops.holes_fill(sbm, edges=bnd, sides=0)
                for nf in filled.get("faces", ()):
                    nf[int_lay] = 1.0
                    nf[nbr_lay] = int(j)
            if not sbm.verts:
                break
        if len(sbm.faces) < 4:
            sbm.free()
            continue
        bmesh.ops.recalc_face_normals(sbm, faces=list(sbm.faces))
        if all(not e.is_boundary for e in sbm.edges):
            watertight += 1
        ctr = sum((v.co for v in sbm.verts), Vector((0, 0, 0))) / len(sbm.verts)
        world_pts = [mw @ v.co for v in sbm.verts]
        ctr_w = mw @ ctr
        rad_w = max((wp - ctr_w).length for wp in world_pts)
        bb_mn = Vector((min(q.x for q in world_pts), min(q.y for q in world_pts), min(q.z for q in world_pts)))
        bb_mx = Vector((max(q.x for q in world_pts), max(q.y for q in world_pts), max(q.z for q in world_pts)))
        vol_w = abs(sbm.calc_volume()) * abs(det_mw)
        nbr_faces = {}
        for f in sbm.faces:
            nj = int(f[nbr_lay])
            if nj >= 0 and len(f.verts) >= 3:
                wvs = [mw @ v.co for v in f.verts]
                f_area = sum(0.5 * (wvs[k] - wvs[0]).cross(wvs[k + 1] - wvs[0]).length for k in range(1, len(wvs) - 1))
                f_ctr = sum(wvs, Vector((0, 0, 0))) / len(wvs)
                prev_a, prev_c = nbr_faces.get(nj, (0.0, Vector((0, 0, 0))))
                tot_a = prev_a + f_area
                nbr_faces[nj] = (tot_a, (prev_c * prev_a + f_ctr * f_area) / max(1e-9, tot_a))
        verts_co = [v.co.copy() for v in sbm.verts]
        v_idx = {v: k for k, v in enumerate(sbm.verts)}
        faces_idx = [[v_idx[v] for v in f.verts] for f in sbm.faces]
        faces_int = [float(f[int_lay]) for f in sbm.faces]
        sbm.free()
        exp_dir_w = ctr_w - (mw @ mesh_ctr)
        exp_w = exp_dir_w.normalized() * float(p.get("explode_preview", 0.02)) if exp_dir_w.length > 1e-6 else Vector((0, 0, 0))
        shards.append({
            "site_idx": idx, "nbr_faces": nbr_faces,
            "verts": verts_co, "faces": faces_idx, "faces_interior": faces_int, "center": ctr,
            "center_w": ctr_w, "radius_w": max(0.02, rad_w), "bbox_w": (bb_mn, bb_mx),
            "volume_w": vol_w, "offset_w": exp_w, "rot_w": Vector((0.0, 0.0, 0.0)),
        })

    if not shards:
        return _readback(obj, operation, material_fracture={
            "material_type": mtype, "solver": "NONE", "solve_ms": 0.0, "shard_count": 0,
            "watertight_shards": 0, "broken_bonds": 0, "intact_bonds": 0, "clusters": 0,
            "result_faces": len(obj.data.polygons),
        })

    fps = float(getattr(context.scene.render, "fps", 24))
    solver_mode = str(p.get("solver_mode") or "AUTO").upper()
    solver_used = "BALLISTIC"
    jolt_stats = None
    if int(p["sim_frames"]) > 0 and solver_mode in ("AUTO", "JOLT"):
        from . import jolt_physics_bridge as _jb, jolt_physics_ops as _jo
        if _jb.jolt_backend_info().get("available"):
            broken_b, intact_b, n_clusters, jolt_stats = _jo.simulate_jolt_shards_geometry(
                shards, imp_pt_w, float(p["impact_impulse_ns"]), float(p["field_radius"]),
                glue_mpa, mat_cfg, int(p["sim_frames"]), float(p["ground_z"]), fps=fps, mw=mw,
            )
            solver_used = "JOLT_5_6"
        elif solver_mode == "JOLT":
            raise RefusalError("material_fracture_sim: native Jolt 5.6.0 backend is unavailable", code="UNSUPPORTED")
        else:
            broken_b, intact_b, n_clusters = _simulate_fracture_clusters(
                shards, imp_pt_w, float(p["impact_impulse_ns"]), float(p["field_radius"]),
                glue_mpa, mat_cfg, int(p["sim_frames"]), float(p["ground_z"]), fps=fps,
            )
    else:
        broken_b, intact_b, n_clusters = _simulate_fracture_clusters(
            shards, imp_pt_w, float(p["impact_impulse_ns"]), float(p["field_radius"]),
            glue_mpa, mat_cfg, int(p["sim_frames"]), float(p["ground_z"]), fps=fps,
        )

    bake_kf = bool(p.get("bake_keyframes", False)) and int(p["sim_frames"]) > 0
    sep_req = bool(p.get("separate_shards", False))
    auto_separated = bake_kf and not sep_req
    separate_shards = sep_req or auto_separated

    from .matsynth_pbr import wire_fracture_broken_interior
    src_mats = [slot.material for slot in getattr(obj, "material_slots", ()) if getattr(slot, "material", None) is not None]
    for mat in src_mats:
        wire_fracture_broken_interior(mat)

    shard_payloads = []
    if not (separate_shards and bake_kf):
        out_bm = bmesh.new()
        uv_lay = out_bm.loops.layers.uv.verify()
        out_int = out_bm.faces.layers.float.new("angelo_fracture_interior")
        for s_idx, sh in enumerate(shards):
            if sh.get("quat_w") is not None:
                # Exact local-space similarity transform M^-1 * Q * M preserves exact shard scale even for non-uniform/negative scales.
                rot_m = inv_lin3 @ sh["quat_w"].to_matrix() @ mw_lin3
            else:
                rot_l = inv_lin3 @ sh["rot_w"]
                rot_m = Matrix.Rotation(rot_l.length, 3, rot_l.normalized()) if rot_l.length > 1e-6 else Matrix.Identity(3)
            off_l = inv_lin3 @ sh["offset_w"]
            c = sh["center"]
            transformed = [c + rot_m @ (co - c) + off_l for co in sh["verts"]]
            if separate_shards:
                shard_payloads.append((f"{obj.name}_Shard_{s_idx:02d}", [tuple(v) for v in transformed], sh["faces"], sh))
            new_vs = [out_bm.verts.new(v) for v in transformed]
            for f_k, fi in enumerate(sh["faces"]):
                try:
                    f = out_bm.faces.new([new_vs[k] for k in fi])
                    f[out_int] = sh["faces_interior"][f_k]
                    n = f.normal
                    ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
                    for lp in f.loops:
                        co = lp.vert.co
                        lp[uv_lay].uv = ((co.x, co.y) if az >= ax and az >= ay else ((co.y, co.z) if ax >= ay else (co.x, co.z)))
                except ValueError:
                    pass
        if out_bm.faces:
            bmesh.ops.recalc_face_normals(out_bm, faces=list(out_bm.faces))
            out_bm.to_mesh(obj.data)
            obj.data.update()
        out_bm.free()
    else:
        for s_idx, sh in enumerate(shards):
            shard_payloads.append((f"{obj.name}_Shard_{s_idx:02d}", None, sh["faces"], sh))

    if shard_payloads:
        sf_0 = int(getattr(context.scene, "frame_start", 1))
        flip_w = bool(det_mw < 0.0)
        if hasattr(context, "track_id") and hasattr(context, "extras"):
            staged_shards = []
            for sn, sv, sf, sh in shard_payloads:
                if bake_kf and sh.get("traj_pos_w") is not None and sh.get("traj_rot_wxyz") is not None:
                    c_w = sh["center_w"]
                    centered = [tuple((mw @ v) - c_w) for v in sh["verts"]]
                    staged_shards.append({
                        "name": sn, "verts": centered, "faces": sf,
                        "faces_interior": list(sh["faces_interior"]),
                        "flip_winding": flip_w,
                        "traj_pos": [tuple(float(x) for x in pt) for pt in sh["traj_pos_w"]],
                        "traj_rot": [tuple(float(x) for x in rq) for rq in sh["traj_rot_wxyz"]],
                    })
                else:
                    staged_shards.append({
                        "name": sn, "verts": sv, "faces": sf,
                        "faces_interior": list(sh["faces_interior"]),
                        "flip_winding": False,
                    })
            context.extras.setdefault("v260_voronoi_shards", []).append({
                "source_handle": operation.get("target"),
                "add_rigid_body": False,
                "frame_start": sf_0,
                "hide_source": bool(separate_shards and bake_kf),
                "shards": staged_shards,
            })
        else:
            for sname, sverts, sfaces, sh in shard_payloads:
                if bake_kf and sh.get("traj_pos_w") is not None and sh.get("traj_rot_wxyz") is not None:
                    c_w = sh["center_w"]
                    centered = [tuple((mw @ v) - c_w) for v in sh["verts"]]
                    sm = build_shard_mesh(
                        sname, centered, sfaces, sh["faces_interior"],
                        materials=src_mats, flip_winding=flip_w,
                    )
                    so = bpy.data.objects.new(sname, sm)
                    so.rotation_mode = "QUATERNION"
                    context.scene.collection.objects.link(so)
                    for fi in range(len(sh["traj_pos_w"])):
                        so.location = tuple(float(v) for v in sh["traj_pos_w"][fi])
                        so.rotation_quaternion = tuple(float(v) for v in sh["traj_rot_wxyz"][fi])
                        so.keyframe_insert("location", frame=sf_0 + fi)
                        so.keyframe_insert("rotation_quaternion", frame=sf_0 + fi)
                else:
                    sm = build_shard_mesh(
                        sname, sverts, sfaces, sh["faces_interior"],
                        materials=src_mats, flip_winding=False,
                    )
                    so = bpy.data.objects.new(sname, sm)
                    so.matrix_world = obj.matrix_world.copy()
                    context.scene.collection.objects.link(so)
            if separate_shards and bake_kf:
                obj.hide_viewport = True
                obj.hide_render = True

    _update_stage(context)
    return _readback(obj, operation, material_fracture={
        "material_type": mtype,
        "solver": solver_used,
        "solve_ms": float(jolt_stats["solve_ms"]) if jolt_stats else 0.0,
        "shard_count": len(shards),
        "watertight_shards": watertight,
        "broken_bonds": broken_b,
        "intact_bonds": intact_b,
        "clusters": n_clusters,
        "auto_separated": auto_separated,
        "source_preserved": bool(separate_shards and bake_kf),
        "result_faces": len(obj.data.polygons),
    })
