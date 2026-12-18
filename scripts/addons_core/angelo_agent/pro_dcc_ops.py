# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pro DCC White-Space Kernels: MLS-MPM Continuum, Wedge DAG, .angelo-asset, Procedural Poly Stack, Rail Sweep & Frustum Scatter."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import time

import bmesh
import bpy
from mathutils import Matrix, Vector
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .gpu_sim_ext_bridge import run_mpm_native
from .pro_dcc_live import execute_pro_dcc_live_item
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path, require_write_path, safe_filename
from . import mesh_buffers

MAX_ASSET_BYTES = 50 * 1024 * 1024


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    return getattr(context, "objects", {}).get(ref) or getattr(context, "aliases", {}).get(ref) or scene.objects.get(ref)


def materialize_mpm_mesh(scene, name, pos, pstrain, material):
    """Materialize settled MLS-MPM particle cloud as a Blender mesh with `angelo_plastic_strain` attribute."""
    me = bpy.data.meshes.new(f"{name}_Mesh")
    me.from_pydata([tuple(float(x) for x in pt) for pt in pos], [], [])
    me.update()
    attr = me.attributes.new(name="angelo_plastic_strain", type="FLOAT", domain="POINT")
    attr.data.foreach_set("value", np.asarray(pstrain, dtype=np.float32))
    ob = bpy.data.objects.new(name, me)
    ob["angelo_mpm_material"] = str(material)
    scene.collection.objects.link(ob)
    return ob


def apply_mpm_continuum_sim(context, operation):
    """Run native Metal/CUDA/C++17 MLS-MPM Continuum Solver (Snow, Wet Sand, Mud, Viscous, Elastic)."""
    p = operation["parameters"]
    rng = np.random.default_rng(int(p["seed"]))
    n_p = int(p["particle_count"])
    ctr = np.array(p["emitter_center"], dtype=np.float32)
    rad = float(p["emitter_radius"])
    # Uniformly sample solid sphere of particles
    dirs = rng.normal(size=(n_p, 3)).astype(np.float32)
    dirs /= np.maximum(1e-6, np.linalg.norm(dirs, axis=1, keepdims=True))
    radii = rad * (rng.uniform(0.0, 1.0, (n_p, 1)).astype(np.float32) ** (1.0 / 3.0))
    pos0 = ctr[None, :] + dirs * radii
    vel0 = np.tile(np.array(p["initial_velocity"], dtype=np.float32), (n_p, 1))
    dom_s = float(p["domain_size_m"])
    cz = float(ctr[2])
    z_min = min(0.0, cz - dom_s * 0.5) if (cz + rad <= dom_s * 0.85) else (cz - dom_s * 0.5)
    dom_min = (float(ctr[0]) - dom_s * 0.5, float(ctr[1]) - dom_s * 0.5, z_min)

    cmat = p["continuum_material"]
    res = run_mpm_native(
        pos0, vel0, material=cmat, grid_res=int(p["grid_res"]),
        frames=int(p["frames"]), substeps=int(p["substeps"]), dt=1.0 / 24.0,
        domain_min=dom_min, domain_size_m=dom_s,
        youngs_modulus=float(p["youngs_modulus"]), friction_angle_deg=float(p["friction_angle_deg"]),
        yield_stress=float(p["yield_stress"]),
    )
    if res is None:
        raise RefusalError("Native MPM solver library unavailable", code="UNSUPPORTED")
    pos_out, vel_out, pstrain, backend = res

    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_mpm_builds", []).append({
            "name": p["sim_name"], "pos": pos_out, "pstrain": pstrain, "material": cmat,
        })
    else:
        materialize_mpm_mesh(context.scene, p["sim_name"], pos_out, pstrain, cmat)
    _update_stage(context)
    return {
        "sim_name": p["sim_name"], "continuum_material": cmat, "backend": backend,
        "particle_count": n_p, "mean_z_start": round(float(pos0[:, 2].mean()), 4),
        "mean_z_end": round(float(pos_out[:, 2].mean()), 4),
        "mean_plastic_strain": round(float(pstrain.mean()), 4),
    }


def apply_wedge_dependency_graph(context, operation):
    """Run Parallel Parameter Wedging DAG with SHA-256 Digest Disk Caching & Optional Manifest Export."""
    p = operation["parameters"]
    tgt = _resolve_obj(context, context.scene, p["target_object"])
    if tgt is None or tgt.type != "MESH":
        raise RefusalError("wedge_dependency_graph requires a mesh target_object", code="VALIDATION")
    nv = len(tgt.data.vertices)
    if nv == 0:
        raise RefusalError("wedge_dependency_graph target mesh has 0 vertices", code="VALIDATION")
    base_co = np.empty(nv * 3, dtype=np.float32)
    mesh_buffers.read_positions(tgt.data, base_co)
    base_pts = base_co.reshape((-1, 3))
    base_hash = hashlib.sha256(base_co.tobytes()).hexdigest()[:16]
    param = p["wedge_param"]
    vals = [float(v) for v in p["wedge_values"]]
    out_dir = require_write_path(p["output_dir"]) if p.get("output_dir") else None
    staged = hasattr(context, "track_id") and hasattr(context, "extras")
    use_cache = bool(p.get("use_cache", True))
    cache_path = require_write_path(out_dir / ".angelo_wedge_cache.json") if (out_dir is not None and use_cache) else None
    disk_cache = {}
    if cache_path is not None and cache_path.is_file():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                disk_cache = loaded
        except Exception:
            disk_cache = {}

    def _eval_wedge(idx_val):
        idx, val = idx_val
        t0 = time.perf_counter()
        digest = hashlib.sha256(f"{base_hash}:{param}:{val:.6f}".encode("utf-8")).hexdigest()[:16]
        if use_cache and digest in disk_cache:
            rec = dict(disk_cache[digest])
            rec.update({"wedge_index": idx, "cache_hit": True})
            return rec
        pts = base_pts.copy()
        if param == "scale_x":
            pts[:, 0] *= val
        elif param == "scale_y":
            pts[:, 1] *= val
        elif param == "scale_z":
            pts[:, 2] *= val
        elif param == "twist_deg":
            ang = np.radians(val) * (pts[:, 2] - pts[:, 2].min())
            ca, sa = np.cos(ang), np.sin(ang)
            pts[:, 0], pts[:, 1] = pts[:, 0] * ca - pts[:, 1] * sa, pts[:, 0] * sa + pts[:, 1] * ca
        else:
            pts *= max(0.05, val)
        mn, mx = pts.min(axis=0).tolist(), pts.max(axis=0).tolist()
        return {
            "wedge_index": idx, "param": param, "value": val, "digest": digest, "cache_hit": False,
            "vert_count": nv, "aabb_min": [round(x, 4) for x in mn],
            "aabb_max": [round(x, 4) for x in mx], "eval_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        }

    with ThreadPoolExecutor(max_workers=int(p["max_workers"])) as pool:
        results = list(pool.map(_eval_wedge, enumerate(vals)))

    manifest_path = None
    if out_dir is not None:
        stem = safe_filename(param, fallback="param")
        mp = require_write_path(out_dir / f"wedge_dag_{stem}.json")
        payload = json.dumps({"schema": "angelo_wedge_dag_v1", "target": tgt.name, "wedges": results}, indent=2)
        if cache_path is not None:
            for r in results:
                disk_cache[r["digest"]] = {k: v for k, v in r.items() if k != "cache_hit"}
            c_raw = json.dumps(disk_cache, indent=2)
        if staged:
            context.extras.setdefault("v300_file_writes", []).append((str(mp), payload))
            if cache_path is not None:
                context.extras.setdefault("v300_file_writes", []).append((str(cache_path), c_raw))
        else:
            out_dir.mkdir(parents=True, exist_ok=True)
            mp.write_text(payload, encoding="utf-8")
            if cache_path is not None:
                cache_path.write_text(c_raw, encoding="utf-8")
        manifest_path = str(mp)
    _update_stage(context)
    return {"wedge_count": len(results), "param": param, "manifest_path": manifest_path,
            "cache_hits": sum(1 for r in results if r.get("cache_hit")), "wedges": results}


def apply_digital_asset_package(context, operation):
    """Package, Inspect or Instantiate portable `.angelo-asset` reusable digital assets."""
    p = operation["parameters"]
    op = p["operation"]
    staged = hasattr(context, "track_id") and hasattr(context, "extras")

    if op == "PACKAGE_ASSET":
        src = _resolve_obj(context, context.scene, p.get("source_object"))
        if src is None or src.type != "MESH":
            raise RefusalError("PACKAGE_ASSET requires a mesh source_object", code="VALIDATION")
        fp = require_write_path(p["filepath"])
        verts = [[round(float(v.co.x), 5), round(float(v.co.y), 5), round(float(v.co.z), 5)] for v in src.data.vertices]
        faces = [[int(vi) for vi in poly.vertices] for poly in src.data.polygons]
        gn_params = []
        for md in src.modifiers:
            if md.type == "NODES" and md.node_group is not None:
                for it in md.node_group.interface.items_tree:
                    if getattr(it, "in_out", None) == "INPUT" and it.socket_type in {"NodeSocketFloat", "NodeSocketInt"}:
                        gn_params.append({"name": it.name, "type": it.socket_type, "default": float(getattr(it, "default_value", 1.0))})
        mat_col = None
        if src.active_material and src.active_material.node_tree:
            bsdf = next((n for n in src.active_material.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf and "Base Color" in bsdf.inputs:
                mat_col = [round(float(c), 4) for c in bsdf.inputs["Base Color"].default_value]
        pkg = {
            "schema": "angelo_digital_asset_v1",
            "name": src.name,
            "verts": verts, "faces": faces,
            "params": gn_params, "base_color": mat_col,
            "custom_props": {k: src[k] for k in src.keys() if not str(k).startswith("angelo_") and isinstance(src[k], (int, float, str, bool))},
        }
        raw = json.dumps(pkg, indent=2)
        pkg["sha256"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        final_raw = json.dumps(pkg, indent=2)
        if staged:
            context.extras.setdefault("v300_file_writes", []).append((str(fp), final_raw))
        else:
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(final_raw, encoding="utf-8")
        _update_stage(context)
        return {"operation": op, "filepath": str(fp), "vert_count": len(verts), "face_count": len(faces),
                "param_count": len(gn_params), "sha256": pkg["sha256"]}

    fp = require_read_path(p["filepath"])
    if not fp.is_file():
        raise RefusalError(f"Digital asset not found: {fp}", code="VALIDATION")
    if fp.stat().st_size > MAX_ASSET_BYTES:
        raise RefusalError(f"Digital asset exceeds 50 MB safety cap: {fp.name}", code="VALIDATION")
    try:
        pkg = json.loads(fp.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise RefusalError(f"Malformed digital asset JSON: {err}", code="VALIDATION") from err
    if not isinstance(pkg, dict) or not isinstance(pkg.get("verts"), list) or not isinstance(pkg.get("faces"), list):
        raise RefusalError("Digital asset missing valid verts/faces lists", code="VALIDATION")
    raw_digest = pkg.get("sha256")
    if not isinstance(raw_digest, str) or not raw_digest:
        raise RefusalError("Digital asset missing mandatory sha256 integrity digest", code="VALIDATION")
    check_obj = {k: v for k, v in pkg.items() if k != "sha256"}
    expected = hashlib.sha256(json.dumps(check_obj, indent=2).encode("utf-8")).hexdigest()
    if raw_digest != expected:
        raise RefusalError("Digital asset SHA-256 digest mismatch (corrupted or tampered file)", code="VALIDATION")
    nv_pkg, nf_pkg = len(pkg["verts"]), len(pkg["faces"])
    if nv_pkg > 500000 or nf_pkg > 500000:
        raise RefusalError("Digital asset exceeds 500k vertex/face safety cap", code="VALIDATION")
    try:
        for v in pkg["verts"]:
            if not isinstance(v, list) or len(v) != 3 or not all(
                not isinstance(c, bool) and math.isfinite(float(c)) for c in v
            ):
                raise RefusalError("Digital asset contains invalid vertex coordinates", code="VALIDATION")
    except (TypeError, ValueError) as err:
        raise RefusalError(f"Digital asset contains non-numeric vertex coordinates: {err}", code="VALIDATION") from err
    for f_i in pkg["faces"]:
        if not isinstance(f_i, list) or len(f_i) < 3 or not all(
            isinstance(vi, int) and not isinstance(vi, bool) and 0 <= vi < nv_pkg for vi in f_i
        ):
            raise RefusalError("Digital asset contains out-of-bounds face index", code="VALIDATION")
    if "custom_props" in pkg and pkg["custom_props"] is not None and not isinstance(pkg["custom_props"], dict):
        raise RefusalError("Digital asset custom_props must be a JSON object", code="VALIDATION")
    if "base_color" in pkg and pkg["base_color"] is not None:
        bc = pkg["base_color"]
        try:
            if not isinstance(bc, list) or len(bc) != 4 or not all(
                not isinstance(c, bool) and math.isfinite(float(c)) for c in bc
            ):
                raise RefusalError("Digital asset base_color must be 4 finite numbers", code="VALIDATION")
        except (TypeError, ValueError) as err:
            raise RefusalError(f"Digital asset base_color invalid: {err}", code="VALIDATION") from err
    if "params" in pkg and pkg["params"] is not None:
        if not isinstance(pkg["params"], list) or not all(isinstance(pr, dict) and isinstance(pr.get("name"), str) for pr in pkg["params"]):
            raise RefusalError("Digital asset params must be a list of parameter objects", code="VALIDATION")
        for pr in pkg["params"]:
            if "default" in pr:
                try:
                    dv = pr["default"]
                    if isinstance(dv, bool) or not math.isfinite(float(dv)):
                        raise RefusalError(f"Digital asset param default non-finite: {pr['name']}", code="VALIDATION")
                except (TypeError, ValueError) as err:
                    raise RefusalError(f"Digital asset param default invalid: {err}", code="VALIDATION") from err
    if op == "INSPECT_ASSET":
        _update_stage(context)
        return {"operation": op, "name": pkg.get("name"), "vert_count": len(pkg.get("verts", ())),
                "face_count": len(pkg.get("faces", ())), "params": pkg.get("params", [])}

    # INSTANTIATE_ASSET
    overrides = {it["name"]: float(it["value"]) for it in p.get("param_overrides", ())}
    item = {"kind": "INSTANTIATE_ASSET", "pkg": pkg, "name": p["instance_name"], "overrides": overrides}
    if staged:
        context.extras.setdefault("v300_pro_dcc_live", []).append(item)
    else:
        execute_pro_dcc_live_item(context.scene, item, {}, {})
    _update_stage(context)
    return {"operation": op, "instance_name": p["instance_name"], "overrides": overrides}


def apply_edit_poly_stack(context, obj, operation):
    """Non-Destructive Procedural Poly Stack: Named Selection Attributes, Quad Chamfer, Auto Weighted Normals & Extrude."""
    _mesh(context, obj)
    p = operation["parameters"]
    op = p["operation"]
    sel_name = p["selection_name"]

    if op == "WEIGHTED_NORMALS":
        md = obj.modifiers.get("Angelo_WeightedNormals") or obj.modifiers.new("Angelo_WeightedNormals", "WEIGHTED_NORMAL")
        md.mode = "FACE_AREA"
        md.keep_sharp = bool(p["keep_sharp"])
        _update_stage(context)
        return _readback(obj, operation, edit_poly_stack={"operation": op, "modifier": md.name, "keep_sharp": md.keep_sharp})

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    crit = p["selection_criteria"]
    ang_rad = math.radians(float(p["angle_deg"]))

    if op in {"TAG_SELECTION", "QUAD_CHAMFER"}:
        # Tag edges matching selection criteria into named float attribute + bevel weight!
        ed_sel = []
        for e in bm.edges:
            pick = (
                crit == "ALL_EDGES"
                or (crit == "BOUNDARY_EDGES" and e.is_boundary)
                or (crit == "SHARP_EDGES" and (e.is_boundary or (len(e.link_faces) == 2 and e.calc_face_angle(0.0) >= ang_rad)))
            )
            ed_sel.append(1.0 if pick else 0.0)
        bw_layer = bm.edges.layers.float.get("bevel_weight_edge") or bm.edges.layers.float.new("bevel_weight_edge")
        sel_layer = bm.edges.layers.float.get(sel_name) or bm.edges.layers.float.new(sel_name)
        for e, val in zip(bm.edges, ed_sel):
            e[sel_layer] = val
            if op == "QUAD_CHAMFER":
                e[bw_layer] = val
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
        sel_cnt = int(sum(1 for v in ed_sel if v > 0.5))
        mod_name = None
        if op == "QUAD_CHAMFER":
            md = obj.modifiers.new(f"Angelo_QuadChamfer_{sel_name}", "BEVEL")
            md.width = float(p["chamfer_width_m"])
            md.segments = int(p["chamfer_segments"])
            md.limit_method = "WEIGHT"
            md.miter_outer = "MITER_ARC"
            md.harden_normals = False
            mod_name = md.name
        _update_stage(context)
        return _readback(obj, operation, edit_poly_stack={
            "operation": op, "selection_name": sel_name, "selected_edges": sel_cnt, "modifier": mod_name,
        })

    # EXTRUDE_SELECTION (faces matching TOP_FACES or all)
    picked = [f for f in bm.faces if (crit != "TOP_FACES" or f.normal.z > 0.5)]
    if picked:
        ret = bmesh.ops.extrude_face_region(bm, geom=picked)
        ext_verts = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMVert)]
        dist = float(p["extrude_distance_m"])
        for v in ext_verts:
            v.co.z += dist
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    _update_stage(context)
    return _readback(obj, operation, edit_poly_stack={"operation": op, "extruded_faces": len(picked)})


def apply_modular_rail_sweep(context, operation):
    """Sweep parametric start-cap, middle segments, corner posts & end-cap along a 3D polyline."""
    p = operation["parameters"]
    pts = [Vector(pt) for pt in p["path_points"]]
    item = {"kind": "MODULAR_RAIL", "params": dict(p)}
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_pro_dcc_live", []).append(item)
        _update_stage(context)
        return {"planned": True, "rail_name": p["rail_name"], "control_points": len(pts)}
    meta = execute_pro_dcc_live_item(context.scene, item, {}, {})
    _update_stage(context)
    return meta


def apply_frustum_scatter(context, operation):
    """Camera-frustum, slope-angle, and distance-LOD culled Poisson scatter."""
    p = operation["parameters"]
    surf = _resolve_obj(context, context.scene, p["surface_object"])
    if surf is None or surf.type != "MESH":
        raise RefusalError("frustum_scatter requires a mesh surface_object", code="VALIDATION")
    cam = _resolve_obj(context, context.scene, p.get("camera_object")) or context.scene.camera
    item = {
        "kind": "FRUSTUM_SCATTER", "params": dict(p),
        "surface_ref": p["surface_object"], "instance_ref": p.get("instance_object"),
        "camera_ref": p.get("camera_object") or (cam.name if cam else None),
    }
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_pro_dcc_live", []).append(item)
        _update_stage(context)
        return {"planned": True, "scatter_name": p["scatter_name"]}
    meta = execute_pro_dcc_live_item(context.scene, item, {}, {})
    _update_stage(context)
    return meta
