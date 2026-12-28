# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``cad_sketcher_ops`` (constraint-solved 2D sketch -> parametric feature tree)."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import struct
import time

from .._shared.fingerprint import resolve_variable_dag, stable_input_hash, stamp_angelo_gen_tag
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from ...v300_path_guard import require_write_path
from .spec import CAD_SKETCHER_SCHEMA

_ALLOWED_KEYS = frozenset(CAD_SKETCHER_SCHEMA["properties"].keys())
_CAD_PROP = "angelo_cad_sketch_v1"
_FTAG_ATTR = "angelo_ftag"


def _ftag_int(feature_id: str, entity_id: str, role: str) -> int:
    digest = hashlib.blake2b(f"{feature_id}:{entity_id}:{role}".encode("utf-8"), digest_size=4).digest()
    return struct.unpack("<i", digest)[0]


def _default_doc(part_name: str, plane: str = "XY"):
    return {
        "version": 1,
        "part_name": part_name,
        "plane": plane,
        "variables": {},
        "points": [],
        "entities": [],
        "constraints": [],
        "features": [],
    }


def _load_doc(obj, part_name: str):
    if obj is not None:
        raw = obj.get(_CAD_PROP) or (obj.data.get(_CAD_PROP) if getattr(obj, "data", None) else None)
        if isinstance(raw, str) and raw.strip():
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
    return _default_doc(part_name)


def _save_doc(obj, doc: dict):
    blob = json.dumps(doc, sort_keys=True)
    obj[_CAD_PROP] = blob
    if getattr(obj, "data", None) is not None:
        obj.data[_CAD_PROP] = blob


def _plane_point_to_3d(x_m: float, y_m: float, z_m: float, plane: str):
    pl = str(plane or "XY").upper()
    if pl == "XZ":
        return (x_m, -z_m, y_m)
    if pl == "YZ":
        return (z_m, x_m, y_m)
    return (x_m, y_m, z_m)


def _rebuild_cad_bmesh(doc: dict, solved: dict):
    """Deterministically rebuild clean watertight BMesh + ``angelo_ftag`` face tags from parametric feature tree."""
    import bmesh
    from mathutils import Matrix, Vector
    from .solver import extract_closed_profile_loops_mm

    bm = bmesh.new()
    ftag_layer = bm.faces.layers.int.new(_FTAG_ATTR)
    loops = extract_closed_profile_loops_mm(solved["sketch"])
    plane = str(doc.get("plane", "XY")).upper()
    features = [f for f in (doc.get("features") or ()) if not f.get("suppressed", False)]

    # If user created a sketch without explicit features yet, preview with a 10mm default extrude only when asked,
    # or create a flat profile face so geometry is immediately inspectable.
    if not loops:
        return bm, {"loops": 0, "features_applied": 0, "step_kind": "FACETED"}

    applied = 0
    has_solid_base = False
    for feat in features:
        ft = str(feat.get("type", "EXTRUDE")).upper()
        fid = str(feat.get("id") or f"feat_{applied + 1}")
        if ft == "EXTRUDE":
            depth_m = max(float(feat.get("depth_mm", 20.0)), 0.05) / 1000.0
            for lp in loops:
                pts_m = [(x / 1000.0, y / 1000.0) for x, y in lp["points_mm"]]
                bottom = [bm.verts.new(_plane_point_to_3d(x, y, 0.0, plane)) for x, y in pts_m]
                top = [bm.verts.new(_plane_point_to_3d(x, y, depth_m, plane)) for x, y in pts_m]
                try:
                    f_bot = bm.faces.new(list(reversed(bottom)))
                    f_bot[ftag_layer] = _ftag_int(fid, lp["entity_id"], "CAP_BOT")
                except ValueError:
                    pass
                try:
                    f_top = bm.faces.new(top)
                    f_top[ftag_layer] = _ftag_int(fid, lp["entity_id"], "CAP_TOP")
                except ValueError:
                    pass
                n = len(bottom)
                for k in range(n):
                    kn = (k + 1) % n
                    try:
                        fs = bm.faces.new((bottom[k], bottom[kn], top[kn], top[k]))
                        fs[ftag_layer] = _ftag_int(fid, f"{lp['entity_id']}_s{k}", "SIDE")
                    except ValueError:
                        pass
            has_solid_base = True
            applied += 1
        elif ft == "REVOLVE":
            deg = float(feat.get("revolve_deg", 360.0))
            steps = max(8, int(round(deg / 10.0)))
            axis_name = str(feat.get("revolve_axis", "Y")).upper()
            # Transform sketch-local X/Y axis into the active sketch plane's 3D orientation
            if axis_name == "X":
                axis_vec = Vector(_plane_point_to_3d(1.0, 0.0, 0.0, plane)).normalized()
            else:
                axis_vec = Vector(_plane_point_to_3d(0.0, 1.0, 0.0, plane)).normalized()
            is_full = abs(deg - 360.0) < 1e-3
            for lp in loops:
                pts_3d = [Vector(_plane_point_to_3d(x / 1000.0, y / 1000.0, 0.0, plane)) for x, y in lp["points_mm"]]
                seed_verts = [bm.verts.new(p) for p in pts_3d]
                seed_edges = [bm.edges.new((seed_verts[i], seed_verts[(i + 1) % len(seed_verts)])) for i in range(len(seed_verts))]
                if not is_full:
                    try:
                        f_start = bm.faces.new(list(reversed(seed_verts)))
                        f_start[ftag_layer] = _ftag_int(fid, lp["entity_id"], "REVOLVE_CAP0")
                    except ValueError:
                        pass
                ret = bmesh.ops.spin(
                    bm, geom=seed_verts + seed_edges, cent=(0.0, 0.0, 0.0),
                    axis=axis_vec, angle=math.radians(deg), steps=steps, use_merge=is_full,
                )
                for g in ret.get("geom", ()):
                    if isinstance(g, bmesh.types.BMFace):
                        g[ftag_layer] = _ftag_int(fid, lp["entity_id"], "REVOLVE")
                if not is_full:
                    end_verts = [g for g in ret.get("geom_last", ()) if isinstance(g, bmesh.types.BMVert)]
                    if len(end_verts) >= 3:
                        try:
                            f_end = bm.faces.new(end_verts)
                            f_end[ftag_layer] = _ftag_int(fid, lp["entity_id"], "REVOLVE_CAP1")
                        except ValueError:
                            pass
            has_solid_base = True
            applied += 1
        elif ft in {"FILLET", "CHAMFER"} and bm.edges:
            rad_m = max(float(feat.get("radius_mm", 2.0)), 0.05) / 1000.0
            segs = 1 if ft == "CHAMFER" else max(1, int(feat.get("segments", 4)))
            target_edges = [e for e in bm.edges if e.is_manifold and abs(e.calc_face_angle(0.0)) > math.radians(20.0)]
            if target_edges:
                ret = bmesh.ops.bevel(
                    bm, geom=target_edges, offset=rad_m, offset_type="OFFSET",
                    segments=segs, profile=0.5, affect="EDGES", clamp_overlap=True,
                )
                for f in ret.get("faces", ()):
                    f[ftag_layer] = _ftag_int(fid, "bevel", ft)
                applied += 1
        elif ft == "SHELL" and bm.faces:
            thick_m = max(float(feat.get("thickness_mm", 2.0)), 0.05) / 1000.0
            bmesh.ops.solidify(bm, geom=list(bm.faces), thickness=thick_m)
            applied += 1
        elif ft == "LINEAR_PATTERN" and bm.verts:
            cnt = max(2, int(feat.get("count", 3)))
            sp_m = float(feat.get("spacing_mm", 25.0)) / 1000.0
            ax = str(feat.get("axis", "X")).upper()
            step_v = Vector((sp_m, 0.0, 0.0)) if ax == "X" else (Vector((0.0, sp_m, 0.0)) if ax == "Y" else Vector((0.0, 0.0, sp_m)))
            base_geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
            for k in range(1, cnt):
                ret = bmesh.ops.duplicate(bm, geom=base_geom)
                dup_verts = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMVert)]
                bmesh.ops.translate(bm, verts=dup_verts, vec=step_v * float(k))
            applied += 1
        elif ft == "CIRCULAR_PATTERN" and bm.verts:
            cnt = max(2, int(feat.get("count", 4)))
            ax = str(feat.get("axis", "Z")).upper()
            base_geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
            for k in range(1, cnt):
                ang = (2.0 * math.pi * k) / float(cnt)
                ret = bmesh.ops.duplicate(bm, geom=base_geom)
                dup_verts = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMVert)]
                bmesh.ops.rotate(bm, verts=dup_verts, cent=(0.0, 0.0, 0.0), matrix=Matrix.Rotation(ang, 3, ax))
            applied += 1
        elif ft == "MIRROR" and bm.verts:
            ax = str(feat.get("axis", "X")).upper()
            scale_v = (-1.0, 1.0, 1.0) if ax == "X" else ((1.0, -1.0, 1.0) if ax == "Y" else (1.0, 1.0, -1.0))
            base_geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
            ret = bmesh.ops.duplicate(bm, geom=base_geom)
            dup_verts = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMVert)]
            bmesh.ops.scale(bm, verts=dup_verts, vec=scale_v)
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            applied += 1
        elif ft in {"BOOLEAN_CUT", "BOOLEAN_UNION"} and bm.verts:
            import bpy
            cutter_name = feat.get("cutter_object")
            cutter_obj = bpy.data.objects.get(str(cutter_name)) if cutter_name else None
            if cutter_obj is not None and cutter_obj.type == "MESH":
                tmp_mesh = bpy.data.meshes.new("_Angelo_CAD_BoolTmp")
                bm.to_mesh(tmp_mesh)
                tmp_obj = bpy.data.objects.new("_Angelo_CAD_BoolTmp", tmp_mesh)
                try:
                    mod = tmp_obj.modifiers.new("Bool", "BOOLEAN")
                    mod.operation = "DIFFERENCE" if ft == "BOOLEAN_CUT" else "UNION"
                    mod.object = cutter_obj
                    try:
                        mod.solver = "EXACT"
                    except Exception:
                        pass
                    bpy.context.scene.collection.objects.link(tmp_obj)
                    deps = bpy.context.evaluated_depsgraph_get()
                    ev_obj = tmp_obj.evaluated_get(deps)
                    ev_mesh = ev_obj.to_mesh()
                    bm.clear()
                    bm.from_mesh(ev_mesh)
                    ev_obj.to_mesh_clear()
                    ftag_layer = bm.faces.layers.int.get("angelo_ftag") or bm.faces.layers.int.new("angelo_ftag")
                    applied += 1
                finally:
                    if tmp_obj.name in bpy.context.scene.collection.objects:
                        bpy.context.scene.collection.objects.unlink(tmp_obj)
                    bpy.data.objects.remove(tmp_obj)
                    bpy.data.meshes.remove(tmp_mesh)

    if not has_solid_base:
        for lp in loops:
            vs = [bm.verts.new(_plane_point_to_3d(x / 1000.0, y / 1000.0, 0.0, plane)) for x, y in lp["points_mm"]]
            try:
                f = bm.faces.new(vs)
                f[ftag_layer] = _ftag_int("sketch", lp["entity_id"], "PROFILE")
            except ValueError:
                pass

    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-6)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    return bm, {"loops": len(loops), "features_applied": applied, "step_kind": "FACETED"}


def _measure_bmesh_quality(bm):
    non_manifold = sum(1 for e in bm.edges if not e.is_manifold)
    watertight = (len(bm.faces) >= 4) and (non_manifold == 0)
    vol_m3 = abs(float(bm.calc_volume(signed=True))) if watertight else 0.0
    return {
        "verts": len(bm.verts),
        "faces": len(bm.faces),
        "non_manifold_edges": int(non_manifold),
        "watertight": bool(watertight),
        "volume_mm3": round(vol_m3 * 1e9, 3),
    }


def apply_cad_sketcher_ops(context, operation):
    """Execute ``cad_sketcher_ops`` live."""
    import bpy
    from . import solver

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "cad_sketcher_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    dry_run = bool(p.get("dry_run", False))
    part_name = str(p.get("target_object") or p.get("part_name") or "Angelo_CAD_Part")
    obj = bpy.data.objects.get(part_name) if bpy else None
    doc = _load_doc(obj, part_name)

    if op in {"INSPECT", "DIAGNOSE"}:
        try:
            solved = solver.solve_sketch_2d(doc, drag_weight=float(p.get("drag_weight", 1e-4)), max_iters=int(p.get("max_iters", 60)))
        except ValueError as err:
            return make_error_receipt("cad_sketcher_ops", "VALIDATION", str(err))
        warnings = []
        if solved["status"] == "OVER":
            warnings.append({"code": "CS_OVER_CONSTRAINED", "severity": "error", "msg": "Sketch has conflicting constraints."})
        elif solved["status"] == "REDUNDANT":
            warnings.append({"code": "CS_REDUNDANT", "severity": "warn", "msg": f"Redundant constraints: {solved['redundant']}"})
        return make_measured_receipt(
            "cad_sketcher_ops", op,
            measured={
                "part_name": doc["part_name"],
                "plane": doc["plane"],
                "point_count": len(doc.get("points") or ()),
                "entity_count": len(doc.get("entities") or ()),
                "constraint_count": len(doc.get("constraints") or ()),
                "feature_count": len(doc.get("features") or ()),
                "variables": solved["variables"],
                "dof": solved["dof"],
                "rank": solved["rank"],
                "residual": solved["residual"],
                "status": solved["status"],
                "conflicts": solved["conflicts"],
                "redundant": solved["redundant"],
            },
            warnings=warnings,
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    def _ensure_obj():
        nonlocal obj
        if obj is None or obj.type != "MESH":
            mesh = bpy.data.meshes.new(part_name)
            obj = bpy.data.objects.new(part_name, mesh)
            scene.collection.objects.link(obj)
        return obj

    if op == "SET_VARIABLE":
        from .._shared.fingerprint import _SAFE_FUNCS

        vname = p.get("variable_name")
        vexpr = p.get("variable_expr")
        vdict = dict(doc.get("variables") or {})
        if vname and vexpr is not None:
            vdict[str(vname)] = vexpr
        for k, v in (p.get("variables") or {}).items():
            vdict[str(k)] = v
        for vn in vdict:
            if not str(vn).isidentifier() or str(vn) in _SAFE_FUNCS:
                return make_error_receipt("cad_sketcher_ops", "VALIDATION", f"Invalid or reserved variable name: {vn!r}", field="variable_name")
        try:
            resolved = resolve_variable_dag(vdict, default_unit_mm=True)
        except ValueError as err:
            return make_error_receipt("cad_sketcher_ops", "VALIDATION", str(err), field="variable_expr")
        if not dry_run:
            target = _ensure_obj()
            doc["variables"] = vdict
            _save_doc(target, doc)
        return make_measured_receipt(
            "cad_sketcher_ops", op,
            measured={"dry_run": dry_run, "part_name": part_name, "variables": resolved},
            changed=[part_name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op in {"SKETCH_EDIT", "CONSTRAIN"}:
        if p.get("plane"):
            doc["plane"] = str(p["plane"]).upper()
        if bool(p.get("replace_sketch", False)):
            doc["points"] = list(p.get("points") or ())
            doc["entities"] = list(p.get("entities") or ())
            doc["constraints"] = list(p.get("constraints") or ())
        else:
            if p.get("points"):
                pmap = {pt["id"]: pt for pt in doc.get("points") or ()}
                for pt in p["points"]:
                    pmap[pt["id"]] = dict(pt)
                doc["points"] = list(pmap.values())
            if p.get("entities"):
                emap = {e["id"]: e for e in doc.get("entities") or ()}
                for e in p["entities"]:
                    emap[e["id"]] = dict(e)
                doc["entities"] = list(emap.values())
            if p.get("constraints"):
                cmap = {c["id"]: c for c in doc.get("constraints") or ()}
                for c in p["constraints"]:
                    cmap[c["id"]] = dict(c)
                doc["constraints"] = list(cmap.values())
        if p.get("variables"):
            doc["variables"] = {**(doc.get("variables") or {}), **p["variables"]}

        try:
            solved = solver.solve_sketch_2d(doc, drag_weight=float(p.get("drag_weight", 1e-4)), max_iters=int(p.get("max_iters", 60)))
        except ValueError as err:
            return make_error_receipt("cad_sketcher_ops", "VALIDATION", str(err))

        if not dry_run:
            target = _ensure_obj()
            doc["points"] = solved["sketch"]["points"]
            doc["entities"] = solved["sketch"]["entities"]
            doc["constraints"] = solved["sketch"]["constraints"]
            _save_doc(target, doc)
        return make_measured_receipt(
            "cad_sketcher_ops", op,
            measured={
                "dry_run": dry_run,
                "part_name": part_name,
                "dof": solved["dof"],
                "rank": solved["rank"],
                "residual": solved["residual"],
                "status": solved["status"],
                "conflicts": solved["conflicts"],
                "redundant": solved["redundant"],
                "point_count": len(solved["sketch"]["points"]),
                "entity_count": len(solved["sketch"]["entities"]),
            },
            changed=[part_name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SOLVE":
        try:
            solved = solver.solve_sketch_2d(doc, drag_weight=float(p.get("drag_weight", 1e-4)), max_iters=int(p.get("max_iters", 60)))
        except ValueError as err:
            return make_error_receipt("cad_sketcher_ops", "VALIDATION", str(err))
        if not dry_run:
            target = _ensure_obj()
            doc["points"] = solved["sketch"]["points"]
            doc["entities"] = solved["sketch"]["entities"]
            _save_doc(target, doc)
        return make_measured_receipt(
            "cad_sketcher_ops", op,
            measured={
                "dry_run": dry_run,
                "part_name": part_name,
                "dof": solved["dof"],
                "rank": solved["rank"],
                "residual": solved["residual"],
                "status": solved["status"],
                "conflicts": solved["conflicts"],
                "redundant": solved["redundant"],
            },
            changed=[part_name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "FEATURE":
        act = str(p.get("feature_action", "ADD")).upper()
        feats = list(doc.get("features") or ())
        fid = str(p.get("feature_id") or f"feat_{len(feats) + 1}")
        if act == "ADD":
            if any(f.get("id") == fid for f in feats):
                return make_error_receipt("cad_sketcher_ops", "VALIDATION", f"Feature '{fid}' already exists.", field="feature_id")
            entry = {
                "id": fid,
                "type": str(p.get("feature_type", "EXTRUDE")).upper(),
                "depth_mm": float(p.get("depth_mm", 20.0)),
                "revolve_deg": float(p.get("revolve_deg", 360.0)),
                "revolve_axis": str(p.get("revolve_axis", "Y")).upper(),
                "thickness_mm": float(p.get("thickness_mm", 2.0)),
                "radius_mm": float(p.get("radius_mm", 2.0)),
                "segments": int(p.get("segments", 4)),
                "count": int(p.get("count", 3)),
                "spacing_mm": float(p.get("spacing_mm", 25.0)),
                "axis": str(p.get("axis", "X")).upper(),
                "cutter_object": p.get("cutter_object"),
                "suppressed": bool(p.get("suppressed", False)),
            }
            feats.append(entry)
        elif act in {"EDIT", "SUPPRESS"}:
            found = next((f for f in feats if f["id"] == fid), None)
            if found is None:
                return make_error_receipt("cad_sketcher_ops", "NOT_FOUND", f"Feature '{fid}' not found", field="feature_id")
            if act == "SUPPRESS":
                found["suppressed"] = bool(p.get("suppressed", True))
            else:
                for k in ("depth_mm", "revolve_deg", "thickness_mm", "radius_mm", "segments", "count", "spacing_mm", "axis", "suppressed"):
                    if k in p and p[k] is not None:
                        found[k] = p[k]
        elif act == "REORDER":
            idx = next((i for i, f in enumerate(feats) if f["id"] == fid), None)
            if idx is None:
                return make_error_receipt("cad_sketcher_ops", "NOT_FOUND", f"Feature '{fid}' not found", field="feature_id")
            item = feats.pop(idx)
            new_i = max(0, min(len(feats), int(p.get("new_index", 0))))
            feats.insert(new_i, item)
        doc["features"] = feats
        try:
            solved = solver.solve_sketch_2d(doc, drag_weight=float(p.get("drag_weight", 1e-4)), max_iters=int(p.get("max_iters", 60)))
        except ValueError as err:
            return make_error_receipt("cad_sketcher_ops", "VALIDATION", str(err))
        bm, bmeta = _rebuild_cad_bmesh(doc, solved)
        q = _measure_bmesh_quality(bm)
        if not dry_run:
            target = _ensure_obj()
            bm.to_mesh(target.data)
            target.data.update()
            _save_doc(target, doc)
            stamp_angelo_gen_tag(target, studio="cad_sketcher", gen_id=part_name, input_hash=stable_input_hash(doc))
        bm.free()
        return make_measured_receipt(
            "cad_sketcher_ops", op,
            measured={"dry_run": dry_run, "part_name": part_name, "feature_id": fid, "feature_count": len(feats), **bmeta, **q},
            changed=[part_name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "REBUILD":
        solved = solver.solve_sketch_2d(doc)
        bm, bmeta = _rebuild_cad_bmesh(doc, solved)
        q = _measure_bmesh_quality(bm)
        if not dry_run:
            target = _ensure_obj()
            bm.to_mesh(target.data)
            target.data.update()
            _save_doc(target, doc)
            stamp_angelo_gen_tag(target, studio="cad_sketcher", gen_id=part_name, input_hash=stable_input_hash(doc))
        bm.free()
        return make_measured_receipt(
            "cad_sketcher_ops", op,
            measured={"dry_run": dry_run, "part_name": part_name, "dof": solved["dof"], "status": solved["status"], **bmeta, **q},
            changed=[part_name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "EXPORT":
        fmt = str(p.get("export_format", "STEP")).upper()
        out_raw = p.get("output_path")
        if not out_raw:
            return make_error_receipt("cad_sketcher_ops", "VALIDATION", "EXPORT requires output_path", field="output_path")
        try:
            out_p = require_write_path(out_raw)
        except Exception as exc:
            return make_error_receipt("cad_sketcher_ops", "PATH_REFUSED", str(exc), field="output_path")
        if obj is None or obj.type != "MESH":
            return make_error_receipt("cad_sketcher_ops", "MISSING_MESH", f"CAD part '{part_name}' not found", field="target_object")
        if not dry_run:
            out_p.parent.mkdir(parents=True, exist_ok=True)
            if fmt == "STEP":
                from ...cad_step_iges_writer import export_object_cad
                export_object_cad(obj, str(out_p), fmt="STEP", units_scale=1000.0, scene=scene)
            elif fmt == "3MF":
                from ...extra_exports_3mf import write_3mf_archive
                m = obj.data
                m.calc_loop_triangles()
                mw = obj.matrix_world
                verts_mm = [
                    (float(v.x * 1000.0), float(v.y * 1000.0), float(v.z * 1000.0))
                    for v in (mw @ vert.co for vert in m.vertices)
                ]
                tris = [(int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2])) for lt in m.loop_triangles]
                write_3mf_archive(
                    str(out_p),
                    objects=[{"name": obj.name, "vertices": verts_mm, "triangles": tris}],
                    materials=[],
                    unit="millimeter",
                    title=obj.name,
                )
            else:
                # Portable ASCII STL export with inverse-transpose normals & negative-scale winding correction
                m = obj.data
                m.calc_loop_triangles()
                mw = obj.matrix_world
                lin3 = mw.to_3x3()
                try:
                    nrm_m = lin3.inverted().transposed()
                except ValueError:
                    nrm_m = lin3
                neg_scale = mw.determinant() < 0.0
                lines = [f"solid {obj.name}"]
                for lt in m.loop_triangles:
                    n = (nrm_m @ lt.normal).normalized()
                    v0, v1, v2 = (mw @ m.vertices[i].co for i in lt.vertices)
                    tri_vs = (v0, v2, v1) if neg_scale else (v0, v1, v2)
                    if neg_scale:
                        n = -n
                    lines.append(f"  facet normal {n.x:.6f} {n.y:.6f} {n.z:.6f}")
                    lines.append("    outer loop")
                    for v in tri_vs:
                        lines.append(f"      vertex {v.x * 1000.0:.6f} {v.y * 1000.0:.6f} {v.z * 1000.0:.6f}")
                    lines.append("    endloop")
                    lines.append("  endfacet")
                lines.append(f"endsolid {obj.name}\n")
                tmp = out_p.with_suffix(out_p.suffix + ".tmp")
                try:
                    tmp.write_text("\n".join(lines), encoding="utf-8", newline="\n")
                    os.replace(tmp, out_p)
                except Exception:
                    try:
                        if tmp.exists():
                            tmp.unlink()
                    except OSError:
                        pass
                    raise
        return make_measured_receipt(
            "cad_sketcher_ops", op,
            measured={
                "dry_run": dry_run,
                "part_name": part_name,
                "format": fmt,
                "step_kind": "FACETED" if fmt == "STEP" else fmt,
                "output_path": str(out_p),
                "bytes": out_p.stat().st_size if (not dry_run and out_p.is_file()) else 0,
            },
            artifacts=[str(out_p)] if not dry_run else [],
            external_effects=[f"write_file:{out_p}"] if not dry_run else [],
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("cad_sketcher_ops", "UNSUPPORTED_OP", f"Unknown cad_sketcher_ops op: {op}", field="operation")


__all__ = ("apply_cad_sketcher_ops",)
