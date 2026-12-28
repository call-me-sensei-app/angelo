# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``lidar_scan_ops`` (georef PointCloud/Mesh, voxel LOD, SOR mask, RANSAC -> BIM)."""

from __future__ import annotations

import json
import math
import time

from .._shared.fingerprint import stable_input_hash, stamp_angelo_gen_tag
from .._shared.ransac_plane import extract_multi_planes_np
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .._shared.voxel_grid import voxel_downsample_np, voxel_sor_mask_np
from ...v300_path_guard import require_read_path
from .spec import LIDAR_SCAN_SCHEMA

_ALLOWED_KEYS = frozenset(LIDAR_SCAN_SCHEMA["properties"].keys())
_GEO_ORIGIN_PROP = "angelo_geo_origin_v1"
_PLANES_PROP = "angelo_lidar_planes_v1"
_MASK_ATTR = "Angelo_LiDAR_CleanMask"


def _get_scene_geo_origin(scene):
    raw = scene.get(_GEO_ORIGIN_PROP) if scene is not None else None
    if isinstance(raw, str) and raw.strip():
        try:
            d = json.loads(raw)
            if isinstance(d, dict) and len(d.get("origin") or ()) == 3:
                return d
        except Exception:
            pass
    return None


def _read_cloud_xyz(obj):
    import numpy as np

    if obj.type == "POINTCLOUD":
        n = len(obj.data.points)
        buf = np.empty(n * 3, dtype=np.float32)
        obj.data.attributes["position"].data.foreach_get("vector", buf)
        return buf.reshape(n, 3).astype(np.float64)
    n = len(obj.data.vertices)
    buf = np.empty(n * 3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", buf)
    return buf.reshape(n, 3).astype(np.float64)


def _read_cloud_attrs(obj):
    """Read optional ``Color`` (N, 3) and ``classification`` (N,) attributes so DOWNSAMPLE/COMMIT preserve them."""
    import numpy as np

    n = len(obj.data.points) if obj.type == "POINTCLOUD" else len(obj.data.vertices)
    attrs = {}
    if not hasattr(obj.data, "attributes") or n == 0:
        return attrs
    col_a = obj.data.attributes.get("Color")
    if col_a is not None and len(col_a.data) == n:
        buf = np.empty(n * 4, dtype=np.float32)
        col_a.data.foreach_get("color", buf)
        attrs["rgb"] = buf.reshape(n, 4)[:, :3].copy()
    cls_a = obj.data.attributes.get("classification")
    if cls_a is not None and len(cls_a.data) == n:
        buf = np.empty(n, dtype=np.int32)
        cls_a.data.foreach_get("value", buf)
        attrs["cls"] = buf.copy()
    return attrs


def _write_cloud_object(scene, name, pts32, *, rgb=None, cls_arr=None):
    import bpy
    import numpy as np

    obj = bpy.data.objects.get(name)
    old_mats = list(obj.data.materials) if (obj is not None and getattr(obj, "data", None) is not None and hasattr(obj.data, "materials")) else []
    if obj is not None and obj.type == "MESH":
        # Preserve existing MESH object, attributes & materials in-place
        m = bpy.data.meshes.new(name)
        n = len(pts32)
        m.vertices.add(n)
        if n:
            m.vertices.foreach_set("co", np.ascontiguousarray(pts32, dtype=np.float32).ravel())
        if cls_arr is not None and len(cls_arr) == n:
            a_cls = m.attributes.new("classification", "INT", "POINT")
            a_cls.data.foreach_set("value", np.asarray(cls_arr, dtype=np.int32))
        if rgb is not None and len(rgb) == n:
            rgba = np.column_stack([rgb, np.ones(n, dtype=np.float32)]).astype(np.float32)
            a_col = m.attributes.new("Color", "FLOAT_COLOR", "POINT")
            a_col.data.foreach_set("color", rgba.ravel())
        for mat in old_mats:
            m.materials.append(mat)
        m.update()
        old = obj.data
        obj.data = m
        if old.users == 0:
            bpy.data.meshes.remove(old)
        return obj
    if hasattr(bpy.data, "pointclouds"):
        pc = bpy.data.pointclouds.new(name)
        n = len(pts32)
        pc.resize(n) if hasattr(pc, "resize") else pc.points.add(n)
        if n:
            pc.attributes["position"].data.foreach_set("vector", np.ascontiguousarray(pts32, dtype=np.float32).ravel())
        if cls_arr is not None and len(cls_arr) == n:
            a_cls = pc.attributes.new("classification", "INT", "POINT")
            a_cls.data.foreach_set("value", np.asarray(cls_arr, dtype=np.int32))
        if rgb is not None and len(rgb) == n:
            rgba = np.column_stack([rgb, np.ones(n, dtype=np.float32)]).astype(np.float32)
            a_col = pc.attributes.new("Color", "FLOAT_COLOR", "POINT")
            a_col.data.foreach_set("color", rgba.ravel())
        for mat in old_mats:
            pc.materials.append(mat)
        if obj is not None and obj.type == "POINTCLOUD":
            old = obj.data
            obj.data = pc
            if old.users == 0:
                bpy.data.pointclouds.remove(old)
        else:
            obj = bpy.data.objects.new(name, pc)
            scene.collection.objects.link(obj)
        return obj

    # Fallback: vertex-only Mesh if PointCloud datablock unavailable
    m = bpy.data.meshes.new(name)
    m.vertices.add(len(pts32))
    if len(pts32):
        m.vertices.foreach_set("co", np.ascontiguousarray(pts32, dtype=np.float32).ravel())
    m.update()
    obj = bpy.data.objects.new(name, m)
    scene.collection.objects.link(obj)
    return obj


def apply_lidar_scan_ops(context, operation):
    """Execute ``lidar_scan_ops`` live."""
    import bpy
    import numpy as np
    from . import solver

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "lidar_scan_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    dry_run = bool(p.get("dry_run", False))
    seed = int(p.get("seed", 7))
    cname = str(p.get("target_object") or p.get("cloud_name") or "Angelo_LiDAR_Scan")
    obj = bpy.data.objects.get(cname) if bpy else None

    if op in {"INSPECT", "DIAGNOSE"}:
        if p.get("filepath"):
            try:
                fp = require_read_path(p["filepath"], forbid_symlinks=True)
            except Exception as err:
                return make_error_receipt("lidar_scan_ops", "PATH_REFUSED", str(err), field="filepath")
            try:
                hdr = solver.inspect_lidar_file(fp)
            except ValueError as err:
                return make_error_receipt("lidar_scan_ops", "VALIDATION", str(err), field="filepath")
            geo = _get_scene_geo_origin(scene)
            return make_measured_receipt(
                "lidar_scan_ops", op,
                measured={**hdr, "scene_origin": geo, "laz_backend": solver.has_laz_backend()},
                scene_changed=False,
                undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        geo = _get_scene_geo_origin(scene)
        is_cloud = obj is not None and obj.type in {"POINTCLOUD", "MESH"}
        pts_cnt = (len(obj.data.points) if obj.type == "POINTCLOUD" else len(obj.data.vertices)) if is_cloud else 0
        planes_meta = {}
        if is_cloud and isinstance(obj.get(_PLANES_PROP), str):
            try:
                parsed = json.loads(obj[_PLANES_PROP])
                planes_meta = parsed if isinstance(parsed, dict) else {"planes": parsed}
            except Exception:
                planes_meta = {}
        planes = planes_meta.get("planes") or []
        return make_measured_receipt(
            "lidar_scan_ops", op,
            measured={
                "target": cname,
                "exists": is_cloud,
                "points": pts_cnt,
                "scene_origin": geo,
                "extracted_planes": len(planes),
                "has_clean_mask": bool(is_cloud and hasattr(obj.data, "attributes") and _MASK_ATTR in obj.data.attributes),
                "laz_backend": solver.has_laz_backend(),
            },
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "IMPORT":
        fp_raw = p.get("filepath")
        if not fp_raw:
            return make_error_receipt("lidar_scan_ops", "VALIDATION", "IMPORT requires filepath.", field="filepath")
        try:
            fp = require_read_path(fp_raw, forbid_symlinks=True)
        except Exception as err:
            return make_error_receipt("lidar_scan_ops", "PATH_REFUSED", str(err), field="filepath")
        existing_geo = _get_scene_geo_origin(scene)
        try:
            loaded = solver.load_lidar_points_float64(
                fp, max_points=int(p.get("max_points", 500000)),
                scene_origin=existing_geo["origin"] if existing_geo else None,
            )
        except (ValueError, RuntimeError) as err:
            return make_error_receipt("lidar_scan_ops", "VALIDATION", str(err), field="filepath")
        changed = []
        if not dry_run:
            obj = _write_cloud_object(scene, cname, loaded["points_local32"], rgb=loaded["rgb"], cls_arr=loaded["classification"])
            if existing_geo is None:
                scene[_GEO_ORIGIN_PROP] = json.dumps({"origin": loaded["origin"], "epsg": p.get("epsg") or "LOCAL"}, sort_keys=True)
            stamp_angelo_gen_tag(obj, studio="lidar_scan", gen_id=cname, input_hash=stable_input_hash({"filepath": str(fp)}))
            changed.append(obj.name)
        warnings = []
        if loaded["precision_mm"] > 1.0:
            warnings.append({"code": "LD_LOW_PRECISION", "severity": "warn", "msg": f"Local float32 ULP {loaded['precision_mm']} mm exceeds 1.0 mm; check scene georef origin."})
        return make_measured_receipt(
            "lidar_scan_ops", op,
            measured={
                "dry_run": dry_run,
                "target": cname,
                "points_read": loaded["points_read"],
                "points_kept": loaded["points_kept"],
                "origin": {"xyz": loaded["origin"], "epsg": (existing_geo or {}).get("epsg") or p.get("epsg") or "LOCAL"},
                "precision_mm": loaded["precision_mm"],
            },
            changed=changed,
            warnings=warnings,
            checks=[{"id": "precision_mm", "value": loaded["precision_mm"], "limit": 1.0, "pass": loaded["precision_mm"] <= 1.0}],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if obj is None or obj.type not in {"POINTCLOUD", "MESH"}:
        return make_error_receipt("lidar_scan_ops", "MISSING_MESH", f"LiDAR cloud '{cname}' not found.", field="target_object")

    pts = _read_cloud_xyz(obj)

    if op == "DOWNSAMPLE":
        vs = float(p.get("voxel_size_m", 0.05))
        orig_attrs = _read_cloud_attrs(obj)
        ds_pts, ds_attrs, _idx = voxel_downsample_np(pts, voxel_size=vs, attributes=orig_attrs or None)
        if not dry_run:
            _write_cloud_object(
                scene, obj.name, ds_pts.astype(np.float32),
                rgb=ds_attrs.get("rgb"), cls_arr=ds_attrs.get("cls"),
            )
            if _PLANES_PROP in obj:
                del obj[_PLANES_PROP]
        return make_measured_receipt(
            "lidar_scan_ops", op,
            measured={"dry_run": dry_run, "target": obj.name, "points_before": len(pts), "points_after": len(ds_pts), "voxel_size_m": vs},
            changed=[obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CLEAN":
        method = str(p.get("method", "SOR")).upper()
        if method == "CROP":
            mn = np.asarray(p.get("crop_min") or [-1e6, -1e6, -1e6], dtype=np.float64)
            mx = np.asarray(p.get("crop_max") or [1e6, 1e6, 1e6], dtype=np.float64)
            keep = np.all((pts >= mn[None, :]) & (pts <= mx[None, :]), axis=1)
        else:
            keep, _nb, _thr = voxel_sor_mask_np(
                pts, voxel_size=float(p.get("voxel_size_m", 0.1)),
                min_neighbors=int(p.get("min_neighbors", 4)), z_sigma=float(p.get("z_sigma", 2.0)),
            )
        remove_mask = ~keep
        if not dry_run:
            attr = obj.data.attributes.get(_MASK_ATTR) or obj.data.attributes.new(_MASK_ATTR, "BOOLEAN", "POINT")
            attr.data.foreach_set("value", remove_mask.astype(bool))
        return make_measured_receipt(
            "lidar_scan_ops", op,
            measured={
                "dry_run": dry_run,
                "target": obj.name,
                "method": method,
                "points_before": len(pts),
                "masked_for_removal": int(remove_mask.sum()),
                "kept_preview": int(keep.sum()),
            },
            changed=[obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "COMMIT":
        attr = obj.data.attributes.get(_MASK_ATTR)
        if attr is None:
            return make_measured_receipt("lidar_scan_ops", op, measured={"target": obj.name, "removed": 0}, scene_changed=False, undo_steps=0)
        rm = np.empty(len(pts), dtype=bool)
        attr.data.foreach_get("value", rm)
        keep_mask = ~rm
        kept = pts[keep_mask]
        orig_attrs = _read_cloud_attrs(obj)
        if not dry_run:
            _write_cloud_object(
                scene, obj.name, kept.astype(np.float32),
                rgb=(orig_attrs["rgb"][keep_mask] if "rgb" in orig_attrs else None),
                cls_arr=(orig_attrs["cls"][keep_mask] if "cls" in orig_attrs else None),
            )
            if _PLANES_PROP in obj:
                del obj[_PLANES_PROP]
        return make_measured_receipt(
            "lidar_scan_ops", op,
            measured={"dry_run": dry_run, "target": obj.name, "removed": int(rm.sum()), "points_remaining": len(kept)},
            changed=[obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "EXTRACT_PLANES":
        mw = np.array(obj.matrix_world, dtype=np.float64)
        wpts = pts @ mw[:3, :3].T + mw[:3, 3]
        # Cap RANSAC input to 200k uniform-strided points so multi-million-point clouds never stall the UI thread!
        if len(wpts) > 200_000:
            st_r = max(1, len(wpts) // 200_000)
            wpts_fit = wpts[::st_r]
        else:
            wpts_fit = wpts
        planes = extract_multi_planes_np(
            wpts_fit,
            max_planes=int(p.get("max_planes", 8)),
            dist_thresh_m=float(p.get("dist_thresh_m", 0.035)),
            min_area_m2=float(p.get("min_area_m2", 0.25)),
            seed=seed,
            constrain_arch=True,
        )
        if not dry_run:
            obj[_PLANES_PROP] = json.dumps({"point_count": len(pts), "planes": planes}, sort_keys=True)
        return make_measured_receipt(
            "lidar_scan_ops", op,
            measured={
                "dry_run": dry_run,
                "target": obj.name,
                "plane_count": len(planes),
                "planes": [{"plane_id": pl["plane_id"], "class": pl["class"], "area_m2": pl["area_m2"], "rms_mm": pl["rms_mm"]} for pl in planes],
            },
            changed=[obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "TO_BIM":
        mw = np.array(obj.matrix_world, dtype=np.float64)
        wpts = pts @ mw[:3, :3].T + mw[:3, 3]
        cloud_centroid = wpts.mean(axis=0) if len(wpts) else np.zeros(3, dtype=np.float64)
        planes = None
        raw_pl = obj.get(_PLANES_PROP)
        if isinstance(raw_pl, str) and raw_pl.strip():
            try:
                parsed = json.loads(raw_pl)
                if isinstance(parsed, dict) and parsed.get("point_count") == len(pts):
                    planes = parsed.get("planes")
                elif isinstance(parsed, list):
                    planes = parsed
            except Exception:
                planes = None
        if not planes:
            wpts_fit = wpts[:: max(1, len(wpts) // 200_000)] if len(wpts) > 200_000 else wpts
            planes = extract_multi_planes_np(
                wpts_fit, max_planes=int(p.get("max_planes", 8)), dist_thresh_m=float(p.get("dist_thresh_m", 0.035)),
                min_area_m2=float(p.get("min_area_m2", 0.25)), seed=seed, constrain_arch=True,
            )
        thick = float(p.get("wall_thickness_m", 0.2))
        created = []
        if not dry_run:
            import bmesh

            col = bpy.data.collections.get("Angelo_LiDAR_BIM") or bpy.data.collections.new("Angelo_LiDAR_BIM")
            if col.name not in scene.collection.children:
                scene.collection.children.link(col)
            new_names = {f"BIM_{pl['class']}_{pl['plane_id']}" for pl in planes}
            # Clean stale BIM elements from previous scans with fewer planes
            for old_bo in list(col.objects):
                if old_bo.name.startswith("BIM_") and old_bo.name not in new_names:
                    om = old_bo.data
                    bpy.data.objects.remove(old_bo, do_unlink=True)
                    if om is not None and om.users == 0:
                        bpy.data.meshes.remove(om)
            for pl in planes:
                nm = f"BIM_{pl['class']}_{pl['plane_id']}"
                bm = bmesh.new()
                c4 = pl["corners"]
                nrm = np.asarray(pl["normal"], dtype=np.float64)
                pcls = str(pl.get("class") or "WALL").upper()
                # Orient architectural extrusion deterministically: FLOOR down, CEILING up, WALL away from room centroid!
                if pcls == "FLOOR":
                    ext_dir = -nrm if nrm[2] > 0.0 else nrm
                elif pcls == "CEILING":
                    ext_dir = nrm if nrm[2] > 0.0 else -nrm
                else:
                    pl_cent = np.asarray(pl.get("centroid") or np.mean(c4, axis=0), dtype=np.float64)
                    outward = pl_cent - cloud_centroid
                    ext_dir = nrm if float(np.dot(nrm, outward)) >= 0.0 else -nrm
                front = [bm.verts.new(tuple(pt)) for pt in c4]
                back = [bm.verts.new(tuple(np.asarray(pt) + ext_dir * thick)) for pt in c4]
                try:
                    bm.faces.new(front)
                    bm.faces.new(list(reversed(back)))
                    for k in range(4):
                        kn = (k + 1) % 4
                        bm.faces.new((front[k], front[kn], back[kn], back[k]))
                except ValueError:
                    pass
                bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
                mesh = bpy.data.meshes.new(nm)
                bm.to_mesh(mesh)
                bm.free()
                mesh.update()
                bo = bpy.data.objects.get(nm)
                if bo is None:
                    bo = bpy.data.objects.new(nm, mesh)
                    col.objects.link(bo)
                else:
                    old_m = bo.data
                    bo.data = mesh
                    if old_m is not None and old_m.users == 0:
                        bpy.data.meshes.remove(old_m)
                bo["angelo_bim_class"] = pl["class"]
                created.append(bo.name)
        return make_measured_receipt(
            "lidar_scan_ops", op,
            measured={"dry_run": dry_run, "target": obj.name, "bim_elements_created": len(created) if not dry_run else len(planes), "elements": created},
            changed=created,
            scene_changed=not dry_run and bool(created),
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("lidar_scan_ops", "UNSUPPORTED_OP", f"Unknown lidar_scan_ops op: {op}", field="operation")


__all__ = ("apply_lidar_scan_ops",)
