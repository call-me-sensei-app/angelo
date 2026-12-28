# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``gsplat_studio_ops`` (mask-before-delete floaters, lasso, AgX & shadow catcher)."""

from __future__ import annotations

import time

from .._shared.ransac_plane import plane_basis, ransac_fit_plane_np
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .spec import GSPLAT_STUDIO_SCHEMA

_ALLOWED_KEYS = frozenset(GSPLAT_STUDIO_SCHEMA["properties"].keys())
_MASK_ATTR = "Angelo_GS_RemoveMask"


def _resolve_splat(context, name):
    import bpy

    if name:
        obj = bpy.data.objects.get(str(name))
        return obj
    act = getattr(context, "active_object", None)
    if act is not None and act.type == "POINTCLOUD":
        return act
    sc = getattr(context, "scene", None) or bpy.context.scene
    for o in sc.objects:
        if o.type == "POINTCLOUD":
            return o
    return None


def _read_splat_arrays(obj):
    import numpy as np

    attrs = obj.data.attributes
    n = len(obj.data.points) if obj.type == "POINTCLOUD" else len(obj.data.vertices)
    pos = np.empty(n * 3, dtype=np.float32)
    if obj.type == "POINTCLOUD":
        attrs["position"].data.foreach_get("vector", pos)
    else:
        obj.data.vertices.foreach_get("co", pos)
    pos = pos.reshape(n, 3).astype(np.float64)

    if "radiance:base" in attrs:
        rad = np.empty(n * 4, dtype=np.float32)
        attrs["radiance:base"].data.foreach_get("color", rad)
        rad = rad.reshape(n, 4).astype(np.float64)
    else:
        rad = np.column_stack([np.zeros((n, 3), dtype=np.float64), np.ones(n, dtype=np.float64)])

    if "scale" in attrs:
        sc = np.empty(n * 3, dtype=np.float32)
        attrs["scale"].data.foreach_get("vector", sc)
        sc = sc.reshape(n, 3).astype(np.float64)
    else:
        sc = np.full((n, 3), 0.05, dtype=np.float64)

    if "rotation" in attrs:
        rot = np.empty(n * 4, dtype=np.float32)
        attrs["rotation"].data.foreach_get("value", rot)
        rot = rot.reshape(n, 4).astype(np.float64)
    else:
        rot = np.tile([1.0, 0.0, 0.0, 0.0], (n, 1))
    return pos, rad, sc, rot


def apply_gsplat_studio_ops(context, operation):
    """Execute ``gsplat_studio_ops`` live."""
    import bpy
    import numpy as np
    from . import solver

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "gsplat_studio_ops", op)
    if key_err is not None:
        return key_err

    scene = getattr(context, "scene", None) or (bpy.context.scene if bpy else None)
    dry_run = bool(p.get("dry_run", False))
    seed = int(p.get("seed", 7))
    obj = _resolve_splat(context, p.get("target_object"))
    vt = str(getattr(getattr(scene, "view_settings", None), "view_transform", "AgX"))
    if obj is None or obj.type not in {"POINTCLOUD", "MESH"}:
        if op in {"INSPECT", "DIAGNOSE"}:
            return make_measured_receipt(
                "gsplat_studio_ops", op,
                measured={"exists": False, "target": p.get("target_object"), "splats_before": 0, "view_transform": vt},
                scene_changed=False,
                undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        return make_error_receipt("gsplat_studio_ops", "MISSING_MESH", "3DGS PointCloud target not found.", field="target_object")

    pos, rad, sc, rot = _read_splat_arrays(obj)
    # Adaptive default voxel/plane thresholds for arbitrary COLMAP vs metric scene scale
    bbox_diag = float(np.linalg.norm(pos.max(axis=0) - pos.min(axis=0))) if len(pos) >= 2 else 1.0
    eff_voxel = float(p["voxel_size_m"]) if p.get("voxel_size_m") is not None else max(0.01, min(0.5, bbox_diag * 0.025))
    eff_plane = float(p["plane_dist_thresh_m"]) if p.get("plane_dist_thresh_m") is not None else max(0.005, min(0.2, bbox_diag * 0.01))

    if op in {"INSPECT", "DIAGNOSE"}:
        rm_mask, by_reason = solver.compute_floater_mask_np(
            pos, rad[:, 3], sc,
            voxel_size_m=eff_voxel,
            min_neighbors=int(p.get("min_neighbors", 4)),
            min_opacity=float(p.get("min_opacity", 0.05)),
            max_scale_ratio=float(p.get("max_scale_ratio", 40.0)),
        )
        return make_measured_receipt(
            "gsplat_studio_ops", op,
            measured={
                "exists": True,
                "target": obj.name,
                "splats_before": len(pos),
                "estimated_floaters": int(rm_mask.sum()),
                "by_reason": by_reason,
                "has_remove_mask": _MASK_ATTR in obj.data.attributes,
                "view_transform": vt,
            },
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CLEAN":
        rm_mask, by_reason = solver.compute_floater_mask_np(
            pos, rad[:, 3], sc,
            voxel_size_m=eff_voxel,
            min_neighbors=int(p.get("min_neighbors", 4)),
            min_opacity=float(p.get("min_opacity", 0.05)),
            max_scale_ratio=float(p.get("max_scale_ratio", 40.0)),
        )
        # Preserve existing lasso/floater masks by OR-combining unless caller resets via COMMIT
        ex_attr = obj.data.attributes.get(_MASK_ATTR)
        if ex_attr is not None and len(ex_attr.data) == len(pos):
            prev_rm = np.empty(len(pos), dtype=bool)
            ex_attr.data.foreach_get("value", prev_rm)
            combined_rm = prev_rm | rm_mask
        else:
            combined_rm = rm_mask
        if not dry_run:
            attr = ex_attr or obj.data.attributes.new(_MASK_ATTR, "BOOLEAN", "POINT")
            attr.data.foreach_set("value", combined_rm.astype(bool))
        return make_measured_receipt(
            "gsplat_studio_ops", op,
            measured={
                "dry_run": dry_run,
                "target": obj.name,
                "splats_before": len(pos),
                "masked": int(combined_rm.sum()),
                "by_reason": by_reason,
            },
            changed=[obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CROP_LASSO":
        poly = p.get("lasso_polygon") or []
        if len(poly) < 3:
            return make_error_receipt("gsplat_studio_ops", "VALIDATION", "CROP_LASSO requires lasso_polygon with >= 3 normalized 2D points.", field="lasso_polygon")
        if len(pos) == 0:
            return make_measured_receipt("gsplat_studio_ops", op, measured={"dry_run": dry_run, "target": obj.name, "splats_before": 0, "masked": 0, "kept_preview": 0}, scene_changed=False, undo_steps=0)
        cam = bpy.data.objects.get(str(p["camera_name"])) if p.get("camera_name") else getattr(scene, "camera", None)
        mw = np.array(obj.matrix_world, dtype=np.float64)
        wpos = pos @ mw[:3, :3].T + mw[:3, 3]
        if cam is not None and cam.type == "CAMERA":
            # Vectorized Blender camera-view projection with strict in-front check (cam_z < 0 in Blender camera space!)
            cam_inv = np.array(cam.matrix_world.inverted(), dtype=np.float64)
            cpos = wpos @ cam_inv[:3, :3].T + cam_inv[:3, 3]
            in_front = cpos[:, 2] < -1e-4
            deps = bpy.context.evaluated_depsgraph_get()
            proj_mat = np.array(cam.calc_matrix_camera(deps, x=scene.render.resolution_x, y=scene.render.resolution_y), dtype=np.float64)
            hom = np.column_stack([cpos, np.ones(len(cpos), dtype=np.float64)])
            clip = hom @ proj_mat.T
            w_c = np.where(np.abs(clip[:, 3]) < 1e-9, 1e-9, clip[:, 3])
            ndc_x = clip[:, 0] / w_c
            ndc_y = clip[:, 1] / w_c
            uvs = np.column_stack([0.5 * (ndc_x + 1.0), 0.5 * (ndc_y + 1.0)])
            inside = in_front & solver.points_in_polygon_2d_np(uvs, poly)
        else:
            # Top-down normalized XY fallback when no scene camera exists
            mn, mx = wpos[:, :2].min(axis=0), wpos[:, :2].max(axis=0)
            uvs = (wpos[:, :2] - mn[None, :]) / np.maximum((mx - mn)[None, :], 1e-6)
            inside = solver.points_in_polygon_2d_np(uvs, poly)
        rm_mask = inside if bool(p.get("invert_lasso", False)) else (~inside)
        ex_attr = obj.data.attributes.get(_MASK_ATTR)
        if ex_attr is not None and len(ex_attr.data) == len(pos):
            prev_rm = np.empty(len(pos), dtype=bool)
            ex_attr.data.foreach_get("value", prev_rm)
            combined_rm = prev_rm | rm_mask
        else:
            combined_rm = rm_mask
        if not dry_run:
            attr = ex_attr or obj.data.attributes.new(_MASK_ATTR, "BOOLEAN", "POINT")
            attr.data.foreach_set("value", combined_rm.astype(bool))
        return make_measured_receipt(
            "gsplat_studio_ops", op,
            measured={"dry_run": dry_run, "target": obj.name, "splats_before": len(pos), "masked": int(combined_rm.sum()), "kept_preview": int((~combined_rm).sum())},
            changed=[obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "COMMIT":
        attr = obj.data.attributes.get(_MASK_ATTR)
        if attr is None:
            return make_measured_receipt("gsplat_studio_ops", op, measured={"target": obj.name, "removed": 0}, scene_changed=False, undo_steps=0)
        rm = np.empty(len(pos), dtype=bool)
        attr.data.foreach_get("value", rm)
        keep = ~rm
        if not dry_run:
            if obj.type == "POINTCLOUD" and "radiance:base" in obj.data.attributes:
                from ...gsplat_edit_ops import _extract_cloud_arrays, _write_pointcloud_splat

                p0, b0, s0, r0, bands = _extract_cloud_arrays(obj)
                new_obj = _write_pointcloud_splat(
                    f"{obj.name}_Cleaned", p0[keep], b0[keep], s0[keep], r0[keep], [bd[keep] for bd in bands], scene=scene,
                )
                old_data = obj.data
                obj.data = new_obj.data
                bpy.data.objects.remove(new_obj, do_unlink=True)
                if old_data.users == 0:
                    bpy.data.pointclouds.remove(old_data)
            elif obj.type == "POINTCLOUD":
                kept_pts = np.ascontiguousarray(pos[keep], dtype=np.float32)
                pc = bpy.data.pointclouds.new(obj.name)
                pc.resize(len(kept_pts)) if hasattr(pc, "resize") else pc.points.add(len(kept_pts))
                if len(kept_pts):
                    pc.attributes["position"].data.foreach_set("vector", kept_pts.ravel())
                old_data = obj.data
                obj.data = pc
                if old_data.users == 0:
                    bpy.data.pointclouds.remove(old_data)
            elif obj.type == "MESH":
                kept_pts = np.ascontiguousarray(pos[keep], dtype=np.float32)
                nm_m = bpy.data.meshes.new(obj.name)
                nm_m.vertices.add(len(kept_pts))
                if len(kept_pts):
                    nm_m.vertices.foreach_set("co", kept_pts.ravel())
                nm_m.update()
                old_data = obj.data
                obj.data = nm_m
                if old_data.users == 0:
                    bpy.data.meshes.remove(old_data)
        return make_measured_receipt(
            "gsplat_studio_ops", op,
            measured={"dry_run": dry_run, "target": obj.name, "removed": int(rm.sum()), "splats_remaining": int(keep.sum())},
            changed=[obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CALIBRATE_COLOR":
        cmode = str(p.get("color_mode", "CAPTURE_FAITHFUL")).upper()
        lin_rgb = solver.decode_sh0_to_linear_np(rad[:, :3])
        warnings = []
        if cmode == "CG_UNDER_AGX" and "agx" not in vt.lower():
            warnings.append({"code": "GS_NOT_AGX", "severity": "warn", "msg": f"Scene view_transform is '{vt}', not AgX."})
        if not dry_run:
            col_attr = obj.data.attributes.get("Angelo_SH0_Linear") or obj.data.attributes.new("Angelo_SH0_Linear", "FLOAT_COLOR", "POINT")
            rgba = np.column_stack([lin_rgb, np.clip(rad[:, 3], 0.0, 1.0)]).astype(np.float32)
            col_attr.data.foreach_set("color", rgba.ravel())
            if cmode == "CAPTURE_FAITHFUL" and scene is not None:
                try:
                    scene.view_settings.view_transform = "Standard"
                except Exception:
                    pass
        return make_measured_receipt(
            "gsplat_studio_ops", op,
            measured={
                "dry_run": dry_run,
                "target": obj.name,
                "color_mode": cmode,
                "sh0_decode": "SRGB_EOTF_LINEAR",
                "view_transform": str(getattr(getattr(scene, "view_settings", None), "view_transform", vt)),
                "mean_linear_luma": round(float(np.mean(lin_rgb @ np.array([0.2126, 0.7152, 0.0722]))), 4) if len(lin_rgb) else 0.0,
            },
            warnings=warnings,
            changed=[obj.name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BUILD_SHADOW_CATCHER":
        mw = np.array(obj.matrix_world, dtype=np.float64)
        wpos = pos @ mw[:3, :3].T + mw[:3, 3]
        fit = ransac_fit_plane_np(
            wpos, dist_thresh_m=eff_plane,
            iterations=180, seed=seed, orientation="HORIZONTAL", angle_tol_deg=12.0,
        )
        if fit is None:
            fit = ransac_fit_plane_np(wpos, dist_thresh_m=eff_plane, iterations=180, seed=seed, orientation="ANY")
        if fit is None:
            return make_error_receipt("gsplat_studio_ops", "VALIDATION", "Could not fit a dominant shadow-catcher plane on splat cloud.")

        c_name = str(p.get("catcher_name") or "Angelo_3DGS_ShadowCatcher")
        inliers = wpos[fit["inlier_mask"]]
        nrm_up = np.asarray(fit["normal"], dtype=np.float64)
        if nrm_up[2] < 0.0:
            nrm_up = -nrm_up
        u, v, n = plane_basis(nrm_up)
        rel = inliers - fit["centroid"][None, :]
        pu = rel @ np.asarray(u)
        pv = rel @ np.asarray(v)
        u0, u1 = float(np.percentile(pu, 2)), float(np.percentile(pu, 98))
        v0, v1 = float(np.percentile(pv, 2)), float(np.percentile(pv, 98))
        corners = [
            tuple((fit["centroid"] + uu * np.asarray(u) + vv * np.asarray(v)).tolist())
            for uu, vv in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
        ]
        warnings = []
        cur_eng = str(getattr(getattr(scene, "render", None), "engine", "CYCLES")).upper()
        if "CYCLES" not in cur_eng:
            warnings.append({"code": "GS_SHADOW_CATCHER_CYCLES_ONLY", "severity": "warn", "msg": f"Object shadow catcher renders transparently in Cycles (active engine is '{cur_eng}')."})
        if not dry_run:
            mesh = bpy.data.meshes.new(c_name)
            mesh.from_pydata(corners, [], [(0, 1, 2, 3)])
            mesh.update()
            co = bpy.data.objects.get(c_name)
            if co is None:
                co = bpy.data.objects.new(c_name, mesh)
                scene.collection.objects.link(co)
            else:
                old_m = co.data
                co.data = mesh
                if old_m is not None and old_m.users == 0:
                    bpy.data.meshes.remove(old_m)
            co.is_shadow_catcher = True
            mat = bpy.data.materials.get(f"{c_name}_Mat") or bpy.data.materials.new(f"{c_name}_Mat")
            if getattr(mat, "node_tree", None) is None:
                mat.use_nodes = True
            bsdf = next((nd for nd in mat.node_tree.nodes if nd.type == "BSDF_PRINCIPLED"), None)
            if bsdf:
                bsdf.inputs["Base Color"].default_value = (0.5, 0.5, 0.5, 1.0)
                bsdf.inputs["Roughness"].default_value = max(0.05, 1.0 - float(p.get("glossy_reflection", 0.15)))
            co.data.materials.clear()
            co.data.materials.append(mat)
        return make_measured_receipt(
            "gsplat_studio_ops", op,
            measured={
                "dry_run": dry_run,
                "target": obj.name,
                "catcher_name": c_name,
                "catcher": {"rms_mm": round(float(fit["rms_m"]) * 1000.0, 3), "inlier_ratio": round(float(fit["inlier_ratio"]), 4)},
            },
            warnings=warnings,
            changed=[c_name] if not dry_run else [],
            scene_changed=not dry_run,
            undo_steps=0 if dry_run else 1,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("gsplat_studio_ops", "UNSUPPORTED_OP", f"Unknown gsplat_studio_ops op: {op}", field="operation")


__all__ = ("apply_gsplat_studio_ops",)
