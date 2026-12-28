# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live execution & Blender operators for Angelo v4.0.0 Animated Mesh-to-3DGS & Triangle-Bound Splat Studio."""

import json
from pathlib import Path
import time

import numpy as np

try:
    import bpy
    from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
    from mathutils import Matrix
    from mathutils.bvhtree import BVHTree
except ImportError:  # Host unit tests outside Blender.
    bpy = Matrix = BVHTree = None

from ... import gsplat_edit_ops as gops
from ...refusal_codes import RefusalError
from ...studio_command_palette import resolve_project_output_dir
from ...v300_path_guard import require_write_path, safe_filename
from .._shared.validation import make_error_receipt, make_measured_receipt
from . import gn_rig_builder as rig_b, sampler_math as sm, texture_sampler as tex_s


class _SplatMeshProxy:
    """Lazy proxy for ``angelo_agent.splat_mesh`` to avoid circular imports regardless of import order."""

    def __getattr__(self, name):
        from ... import splat_mesh as _mod
        return getattr(_mod, name)


smesh = _SplatMeshProxy()
from .spec import (
    ATTR_BARY,
    ATTR_BOUND_MASK,
    ATTR_DENSITY_HEAT,
    ATTR_LOCAL_NORMAL,
    ATTR_LOCAL_OFFSET,
    ATTR_LOCAL_ROT,
    ATTR_REST_METRIC,
    ATTR_REST_RAD_BASE,
    ATTR_REST_SCALE,
    ATTR_REST_SH0,
    ATTR_REST_SH1,
    ATTR_REST_SH2,
    ATTR_REST_TRI_ROT_INV,
    ATTR_V0,
    ATTR_V1,
    ATTR_V2,
    DEFORM_SCALE_MODES,
    EXPORT_4DGS_FORMATS,
    HEATMAP_MATERIAL_SUFFIX,
    MAX_4DGS_FRAMES,
    RIG_MODIFIER_NAME,
    SAMPLING_MODES,
    clean_obj_name as _clean_obj_name,
)

KIND = "gsplat_rig_ops"
MAX_4DGS_TOTAL_SPLATS = 50_000_000
_DYNAMIC_TOPO_MODIFIERS = frozenset({"REMESH", "BOOLEAN", "DECIMATE", "WELD", "BUILD"})
_ALL_BIND_ATTRS = (
    ATTR_V0,
    ATTR_V1,
    ATTR_V2,
    ATTR_BARY,
    ATTR_BOUND_MASK,
    ATTR_LOCAL_OFFSET,
    ATTR_LOCAL_ROT,
    ATTR_REST_SCALE,
    ATTR_REST_METRIC,
    ATTR_LOCAL_NORMAL,
    ATTR_REST_TRI_ROT_INV,
    ATTR_REST_RAD_BASE,
    ATTR_REST_SH0,
    ATTR_REST_SH1,
    ATTR_REST_SH2,
)
_ATTR_TYPE_SPEC = {
    "FLOAT": ("value", 1, np.float32),
    "INT": ("value", 1, np.int32),
    "BOOLEAN": ("value", 1, bool),
    "FLOAT2": ("vector", 2, np.float32),
    "FLOAT_VECTOR": ("vector", 3, np.float32),
    "FLOAT_COLOR": ("color", 4, np.float32),
    "BYTE_COLOR": ("color", 4, np.float32),
    "QUATERNION": ("value", 4, np.float32),
}


def _scene_of(context):
    sc = getattr(context, "scene", None)
    if sc is None and bpy is not None:
        sc = getattr(getattr(bpy, "context", None), "scene", None)
    return sc


def _resolve_obj(context, name_or_obj, *, expected_type=None, fallback_active=True):
    if name_or_obj is not None and not isinstance(name_or_obj, str):
        obj = name_or_obj
    elif isinstance(name_or_obj, str) and name_or_obj.strip():
        sc = _scene_of(context)
        obj = sc.objects.get(name_or_obj) if (sc is not None and hasattr(sc, "objects")) else None
        if obj is None and bpy is not None:
            obj = bpy.data.objects.get(name_or_obj)
    elif fallback_active:
        obj = getattr(context, "active_object", None)
        if obj is None and bpy is not None:
            obj = getattr(getattr(bpy, "context", None), "active_object", None)
    else:
        obj = None
    if obj is None:
        return None
    if expected_type and getattr(obj, "type", None) != expected_type:
        return None
    return obj


def _is_linked(obj):
    if obj is None:
        return False
    if getattr(obj, "library", None) is not None:
        return True
    if getattr(obj, "override_library", None) is not None and not getattr(obj, "is_editable", True):
        return True
    data = getattr(obj, "data", None)
    if data is not None and getattr(data, "library", None) is not None:
        return True
    return False


def _select_active(context, obj):
    """Safely select and activate ``obj`` in the active view layer (for interactive artist flows)."""
    if obj is None:
        return
    vl = getattr(context, "view_layer", None)
    if vl is None and bpy is not None:
        vl = getattr(getattr(bpy, "context", None), "view_layer", None)
    if vl is None or not hasattr(vl, "objects"):
        return
    try:
        if hasattr(vl, "update"):
            vl.update()
        if obj.name not in vl.objects:
            return
        for o in list(vl.objects):
            try:
                o.select_set(False)
            except Exception:
                pass
        obj.select_set(True)
        vl.objects.active = obj
    except Exception:
        pass


def _check_mesh_modifiers(mesh_obj):
    """Return actionable warnings for modifiers that can change vertex counts between viewport and render."""
    warnings = []
    if mesh_obj is None:
        return warnings
    for m in getattr(mesh_obj, "modifiers", ()):
        mtype = str(getattr(m, "type", "") or "")
        if mtype in {"SUBSURF", "MULTIRES"} and getattr(m, "show_viewport", True) and getattr(m, "show_render", True):
            lv = int(getattr(m, "levels", 0) or 0)
            rlv = int(getattr(m, "render_levels", lv) or 0)
            if lv != rlv:
                warnings.append(
                    f"Modifier '{m.name}' on '{mesh_obj.name}' has viewport levels ({lv}) != render levels ({rlv}); "
                    f"set both equal so F12 render matches the bound splat topology (rig safely holds rest pose on mismatch)."
                )
        elif mtype in _DYNAMIC_TOPO_MODIFIERS and getattr(m, "show_viewport", True):
            warnings.append(
                f"Modifier '{m.name}' ({mtype}) on '{mesh_obj.name}' can alter vertex count across frames; "
                f"apply or move it above animation modifiers for stable triangle binding."
            )
    return warnings


def _set_or_new_attr(pc, name, data_type, field, values):
    attr = pc.attributes.get(name)
    if attr is None or attr.data_type != data_type or attr.domain != "POINT":
        if attr is not None:
            try:
                pc.attributes.remove(attr)
            except Exception:
                pass
        attr = pc.attributes.new(name, data_type, "POINT")
    arr = np.ascontiguousarray(values)
    attr.data.foreach_set(field, arr.ravel())
    return attr


def _filter_all_point_attrs(pc, keep_mask, n_before):
    """Filter EVERY POINT attribute on ``pc`` by ``keep_mask`` (bool or int indices) across ``pc.resize``."""
    saved = []
    for attr in list(pc.attributes):
        if getattr(attr, "domain", "") != "POINT":
            continue
        spec = _ATTR_TYPE_SPEC.get(str(getattr(attr, "data_type", "")))
        if spec is None:
            continue
        field, width, dtype = spec
        try:
            buf = np.empty(n_before * width, dtype=dtype)
            attr.data.foreach_get(field, buf)
            arr = buf.reshape(n_before, width) if width > 1 else buf
            filtered = np.ascontiguousarray(arr[keep_mask])
            saved.append((attr.name, attr.data_type, field, filtered))
        except Exception:
            continue
    n_after = int(np.sum(keep_mask)) if np.asarray(keep_mask).dtype == bool else int(len(keep_mask))
    pc.resize(n_after)
    for name, data_type, field, filtered in saved:
        _set_or_new_attr(pc, name, data_type, field, filtered)
    return n_after


def _write_binding_attributes(pc, bind_data, rad_base=None, sh_bands=()):
    """Write all triangle-binding PointCloud attributes consumed by ``ANGELO_GSPLAT_RIG``."""
    _set_or_new_attr(pc, ATTR_V0, "INT", "value", np.asarray(bind_data["v0"], dtype=np.int32))
    _set_or_new_attr(pc, ATTR_V1, "INT", "value", np.asarray(bind_data["v1"], dtype=np.int32))
    _set_or_new_attr(pc, ATTR_V2, "INT", "value", np.asarray(bind_data["v2"], dtype=np.int32))
    _set_or_new_attr(pc, ATTR_BARY, "FLOAT_VECTOR", "vector", np.asarray(bind_data["bary"], dtype=np.float32))
    _set_or_new_attr(pc, ATTR_LOCAL_OFFSET, "FLOAT_VECTOR", "vector", np.asarray(bind_data["local_offset"], dtype=np.float32))
    _set_or_new_attr(pc, ATTR_LOCAL_ROT, "QUATERNION", "value", np.asarray(bind_data["local_rot"], dtype=np.float32))
    _set_or_new_attr(pc, ATTR_REST_SCALE, "FLOAT_VECTOR", "vector", np.asarray(bind_data["rest_scale"], dtype=np.float32))
    _set_or_new_attr(pc, ATTR_REST_METRIC, "FLOAT_VECTOR", "vector", np.asarray(bind_data["rest_metric"], dtype=np.float32))
    _set_or_new_attr(pc, ATTR_LOCAL_NORMAL, "FLOAT_VECTOR", "vector", np.asarray(bind_data["local_normal"], dtype=np.float32))
    _set_or_new_attr(pc, ATTR_REST_TRI_ROT_INV, "QUATERNION", "value", np.asarray(bind_data["rest_tri_rot_inv"], dtype=np.float32))
    if "bound_mask" in bind_data and bind_data["bound_mask"] is not None:
        _set_or_new_attr(pc, ATTR_BOUND_MASK, "BOOLEAN", "value", np.asarray(bind_data["bound_mask"], dtype=bool))
    if "density_heat" in bind_data and bind_data["density_heat"] is not None:
        _set_or_new_attr(pc, ATTR_DENSITY_HEAT, "FLOAT", "value", np.asarray(bind_data["density_heat"], dtype=np.float32))
    if rad_base is not None:
        _set_or_new_attr(pc, ATTR_REST_RAD_BASE, "FLOAT_COLOR", "color", np.asarray(rad_base, dtype=np.float32))
    if sh_bands and len(sh_bands) >= 3:
        _set_or_new_attr(pc, ATTR_REST_SH0, "FLOAT_VECTOR", "vector", np.asarray(sh_bands[0], dtype=np.float32))
        _set_or_new_attr(pc, ATTR_REST_SH1, "FLOAT_VECTOR", "vector", np.asarray(sh_bands[1], dtype=np.float32))
        _set_or_new_attr(pc, ATTR_REST_SH2, "FLOAT_VECTOR", "vector", np.asarray(sh_bands[2], dtype=np.float32))


def _write_gsplat_ply_from_arrays(filepath, positions, rad_base, scales, rotations, sh_bands=()):
    """Write standard little-endian binary 3DGS PLY from NumPy arrays (path-guarded, NaN/Inf safe)."""
    out_p = require_write_path(filepath, forbid_symlinks=True)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    pos = np.nan_to_num(np.asarray(positions, dtype=np.float32).reshape(-1, 3), nan=0.0, posinf=0.0, neginf=0.0)
    base = np.nan_to_num(np.asarray(rad_base, dtype=np.float32).reshape(-1, 4), nan=0.0, posinf=0.0, neginf=0.0)
    sc = np.nan_to_num(np.asarray(scales, dtype=np.float32).reshape(-1, 3), nan=1e-4, posinf=1.0, neginf=1e-4)
    rot = np.nan_to_num(np.asarray(rotations, dtype=np.float32).reshape(-1, 4), nan=0.0, posinf=0.0, neginf=0.0)
    opacity = np.clip(base[:, 3].astype(np.float64), 1e-7, 1.0 - 1e-7)
    logit_op = np.log(opacity / (1.0 - opacity)).astype(np.float32)[:, None]
    log_sc = np.log(np.maximum(sc.astype(np.float64), 1e-12)).astype(np.float32)

    columns = [pos, base[:, :3]]
    names = ["x", "y", "z", "f_dc_0", "f_dc_1", "f_dc_2"]
    if sh_bands:
        for ch in range(3):
            columns.append(
                np.stack(
                    [np.nan_to_num(np.asarray(b, dtype=np.float32)[:, ch], nan=0.0, posinf=0.0, neginf=0.0) for b in sh_bands],
                    axis=1,
                )
            )
        names += [f"f_rest_{i}" for i in range(3 * len(sh_bands))]
    columns += [logit_op, log_sc, rot]
    names += ["opacity", "scale_0", "scale_1", "scale_2", "rot_0", "rot_1", "rot_2", "rot_3"]

    table = np.concatenate(columns, axis=1).astype("<f4", copy=False)
    header = (
        "ply\n"
        "format binary_little_endian 1.0\n"
        f"element vertex {len(pos)}\n"
        + "".join(f"property float {nm}\n" for nm in names)
        + "end_header\n"
    )
    with open(out_p, "wb") as fh:
        fh.write(header.encode("ascii"))
        table.tofile(fh)
    return {"ok": True, "path": str(out_p), "count": int(len(pos)), "bytes": int(out_p.stat().st_size)}


def _inspect_scene_summary(scene, t0):
    """Return a scene-wide 3DGS & animated mesh summary when ``INSPECT`` has no specific target."""
    splat_clouds = []
    candidate_meshes = []
    topology_issues = []
    objs = list(scene.objects) if (scene is not None and hasattr(scene, "objects")) else []
    for o in objs:
        if smesh.is_splat_cloud(o):
            mod = o.modifiers.get(RIG_MODIFIER_NAME)
            has_rig = mod is not None and mod.type == "NODES" and mod.node_group is not None
            rp = rig_b.read_rig_modifier_params(mod) if has_rig else {}
            entry = {
                "name": o.name,
                "splat_count": int(len(o.data.points)),
                "has_rig": has_rig,
                "source_mesh": rp.get("source_mesh") or str(o.get("angelo_gsplat_source_mesh") or "") or None,
                "heatmap_enabled": bool(o.get("angelo_gsplat_heatmap_on", False)),
            }
            splat_clouds.append(entry)
        elif getattr(o, "type", None) == "MESH":
            mesh = o.data
            has_arm = any(m.type == "ARMATURE" for m in o.modifiers) or (o.parent is not None and o.parent.type == "ARMATURE")
            has_sk = bool(getattr(mesh, "shape_keys", None) and len(mesh.shape_keys.key_blocks) > 1)
            candidate_meshes.append({
                "name": o.name,
                "vertices": int(len(mesh.vertices)),
                "polygons": int(len(mesh.polygons)),
                "has_armature": has_arm,
                "has_shape_keys": has_sk,
                "has_uv": bool(getattr(mesh, "uv_layers", None) and len(mesh.uv_layers) > 0),
            })
            topology_issues.extend(_check_mesh_modifiers(o))
    next_ops = []
    if candidate_meshes and not splat_clouds:
        next_ops.append(f"MESH_TO_ANIMATED_SPLATS on '{candidate_meshes[0]['name']}'")
    elif splat_clouds:
        c0 = splat_clouds[0]
        if c0["has_rig"]:
            next_ops.append(f"DENSITY_HEATMAP / OPTIMIZE_SPLATS / BAKE_4DGS_SEQUENCE on '{c0['name']}'")
        elif candidate_meshes:
            next_ops.append(f"BIND_CAPTURED_SPLATS target_object='{c0['name']}' source_mesh='{candidate_meshes[0]['name']}'")
    measured = {
        "scene_summary": True,
        "scene": getattr(scene, "name", None),
        "splat_cloud_count": len(splat_clouds),
        "rigged_count": sum(1 for c in splat_clouds if c["has_rig"]),
        "splat_clouds": splat_clouds,
        "candidate_meshes": candidate_meshes,
        "topology_issues": topology_issues,
    }
    return make_measured_receipt(
        KIND, "INSPECT", measured=measured, warnings=topology_issues, next_ops=next_ops,
        scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def _inspect_target(context, p):
    t0 = time.perf_counter()
    explicit_ref = p.get("target_object")
    obj = _resolve_obj(context, explicit_ref, fallback_active=(not explicit_ref))
    if obj is None:
        if explicit_ref:
            return make_error_receipt(KIND, "STALE_DEPENDENCY", f"Target object {explicit_ref!r} not found.")
        return _inspect_scene_summary(_scene_of(context), t0)

    if smesh.is_splat_cloud(obj):
        pc = obj.data
        attrs = pc.attributes
        n_pts = len(pc.points)
        sh_cnt = 0
        while f"radiance:sh_{sh_cnt}" in attrs:
            sh_cnt += 1
        sh_deg = 3 if sh_cnt >= 15 else (2 if sh_cnt >= 8 else (1 if sh_cnt >= 3 else 0))
        mod = obj.modifiers.get(RIG_MODIFIER_NAME)
        has_rig = mod is not None and mod.type == "NODES" and mod.node_group is not None
        rig_params = rig_b.read_rig_modifier_params(mod) if has_rig else {}
        has_binding_attrs = all(k in attrs for k in (ATTR_V0, ATTR_V1, ATTR_V2, ATTR_BARY, ATTR_LOCAL_ROT, ATTR_REST_SCALE))
        bound_verts_expected = int(obj.get("angelo_gsplat_bound_verts", 0) or rig_params.get("bound_verts", 0) or 0)
        topology_ok = True
        source_mesh_exists = False
        source_verts_current = None
        warnings = []
        if has_rig and rig_params.get("source_mesh"):
            src_m = bpy.data.objects.get(rig_params["source_mesh"]) if bpy is not None else None
            if src_m is not None and src_m.type == "MESH":
                source_mesh_exists = True
                warnings.extend(_check_mesh_modifiers(src_m))
                ev = src_m.evaluated_get(bpy.context.evaluated_depsgraph_get())
                ev_m = ev.to_mesh()
                try:
                    source_verts_current = int(len(ev_m.vertices))
                    if bound_verts_expected > 0:
                        topology_ok = source_verts_current == bound_verts_expected
                        if not topology_ok:
                            warnings.append(
                                f"Topology mismatch: source mesh '{src_m.name}' has {source_verts_current} verts "
                                f"but splat rig was bound to {bound_verts_expected} verts; rig holds rest pose until rebound."
                            )
                finally:
                    ev.to_mesh_clear()
            else:
                topology_ok = False
                warnings.append(f"Source mesh '{rig_params['source_mesh']}' is missing; rig safely holds rest pose.")
        unbound_count = 0
        if ATTR_BOUND_MASK in attrs and n_pts > 0:
            bm_arr = np.empty(n_pts, dtype=bool)
            attrs[ATTR_BOUND_MASK].data.foreach_get("value", bm_arr)
            unbound_count = int(np.sum(~bm_arr))
        heat_stats = {}
        if ATTR_DENSITY_HEAT in attrs and n_pts > 0:
            h_arr = smesh.read_attribute(attrs[ATTR_DENSITY_HEAT], 1).ravel()
            heat_stats = {
                "mean_density_heat": round(float(np.mean(h_arr)), 4),
                "high_density_share": round(float(np.mean(h_arr >= 0.5)), 4),
            }
        next_ops = []
        if has_rig:
            next_ops.extend(["DENSITY_HEATMAP", "UPDATE_RIG_PARAMS", "OPTIMIZE_SPLATS", "BAKE_4DGS_SEQUENCE"])
        else:
            next_ops.extend(["BIND_CAPTURED_SPLATS", "OPTIMIZE_SPLATS", "DENSITY_HEATMAP"])
        measured = {
            "object": obj.name,
            "object_type": "GAUSSIAN_SPLAT",
            "splat_count": n_pts,
            "sh_bands": sh_cnt,
            "sh_degree": sh_deg,
            "has_rig": has_rig,
            "has_binding_attrs": has_binding_attrs,
            "topology_ok": topology_ok,
            "source_mesh_exists": source_mesh_exists,
            "bound_verts_expected": bound_verts_expected,
            "source_verts_current": source_verts_current,
            "unbound_count": unbound_count,
            "rig_params": rig_params,
            "heatmap_enabled": bool(obj.get("angelo_gsplat_heatmap_on", False)),
            **heat_stats,
        }
        return make_measured_receipt(
            KIND, "INSPECT", measured=measured, warnings=warnings, next_ops=next_ops,
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if obj.type == "MESH":
        mesh = obj.data
        uvs = list(mesh.uv_layers.keys()) if getattr(mesh, "uv_layers", None) else []
        mats = [m.name for m in (getattr(mesh, "materials", None) or ()) if m is not None]
        has_armature = any(m.type == "ARMATURE" for m in obj.modifiers) or (obj.parent is not None and obj.parent.type == "ARMATURE")
        has_shape_keys = bool(getattr(mesh, "shape_keys", None) and len(mesh.shape_keys.key_blocks) > 1)
        warnings = _check_mesh_modifiers(obj)
        measured = {
            "object": obj.name,
            "object_type": "MESH",
            "vertex_count": len(mesh.vertices),
            "polygon_count": len(mesh.polygons),
            "uv_layers": uvs,
            "materials": mats,
            "has_armature": has_armature,
            "has_shape_keys": has_shape_keys,
            "modifiers": [m.name for m in obj.modifiers],
        }
        return make_measured_receipt(
            KIND, "INSPECT", measured=measured, warnings=warnings,
            next_ops=[f"MESH_TO_ANIMATED_SPLATS on '{obj.name}'"],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if not explicit_ref:
        return _inspect_scene_summary(_scene_of(context), t0)
    return make_error_receipt(KIND, "VALIDATION", f"Object {obj.name!r} is neither a Mesh nor a 3DGS PointCloud.")


def mesh_to_animated_splats(context, p):
    """Convert any static or animated mesh into clean-silhouette, UV-textured, triangle-bound 3DGS splats."""
    t0 = time.perf_counter()
    scene = _scene_of(context)
    mesh_ref = p.get("source_mesh") or p.get("target_object")
    mesh_obj = _resolve_obj(context, mesh_ref, expected_type="MESH", fallback_active=True)
    if mesh_obj is None:
        return make_error_receipt(KIND, "VALIDATION", "Select or specify a Mesh object for MESH_TO_ANIMATED_SPLATS.")

    use_eval = bool(p.get("use_evaluated_mesh", True))
    use_uv = bool(p.get("use_uv_textures", True))
    data = tex_s.extract_mesh_sampling_data(mesh_obj, use_uv_textures=use_uv, use_evaluated_mesh=use_eval)
    warnings = list(data.get("warnings", ())) + _check_mesh_modifiers(mesh_obj)

    sampled = sm.sample_mesh_to_animated_splats(
        data["verts"],
        data["tris"],
        tri_colors_fn=data["tri_colors_fn"],
        tri_detail_scores=data["tri_detail_scores"],
        vertex_colors=data["vertex_colors"],
        target_splats=int(p.get("target_splats", 35000)),
        sampling_mode=str(p.get("sampling_mode", "ADAPTIVE")),
        texture_detail_weight=float(p.get("texture_detail_weight", 3.0)),
        curvature_weight=float(p.get("curvature_weight", 2.0)),
        boundary_weight=float(p.get("boundary_weight", 2.5)),
        silhouette_sharpness=float(p.get("silhouette_sharpness", 0.75)),
        flatness=float(p.get("flatness", 0.12)),
        overlap_factor=float(p.get("overlap_factor", 1.35)),
        opacity=float(p.get("opacity", 0.96)),
        seed=int(p.get("seed", 42)),
    )

    out_name = _clean_obj_name(p.get("splat_name") or f"{mesh_obj.name}_Anim3DGS", fallback="Angelo_Anim3DGS")
    splat_obj = gops._write_pointcloud_splat(
        out_name,
        sampled["positions"],
        sampled["radiance_base"],
        sampled["scales"],
        sampled["rotations"],
        normals=sampled["normals"],
        scene=scene,
    )
    splat_obj.matrix_world = mesh_obj.matrix_world.copy()
    _write_binding_attributes(splat_obj.data, sampled, rad_base=sampled["radiance_base"])
    splat_obj["angelo_gsplat_bound_verts"] = int(data["vertex_count"])
    splat_obj["angelo_gsplat_source_mesh"] = mesh_obj.name

    rig_params = {}
    attach_rig = bool(p.get("attach_rig", True))
    if attach_rig:
        _mod, rig_params = rig_b.attach_gsplat_rig_modifier(
            splat_obj,
            mesh_obj,
            deform_scale_mode=str(p.get("deform_scale_mode", "ANISOTROPIC")),
            min_stretch=float(p.get("min_stretch", 0.45)),
            max_stretch=float(p.get("max_stretch", 2.2)),
            splat_scale_mult=float(p.get("splat_scale_mult", 1.0)),
            opacity_mult=float(p.get("opacity_mult", 1.0)),
            rotate_sh_l1=bool(p.get("rotate_sh_l1", True)),
            bound_verts=int(data["vertex_count"]),
        )

    mat_name = None
    if bool(p.get("relight", True)):
        mat = gops.make_relightable_gsplat_material(
            splat_obj,
            relight_strength=float(p.get("relight_strength", 0.75)),
            roughness=float(p.get("roughness", 0.55)),
            metallic=float(p.get("metallic", 0.0)),
            skip_normals=True,
        )
        mat_name = mat.name

    heatmap_on = False
    if bool(p.get("density_heatmap", False)):
        h_res = rig_b.set_density_heatmap_material(splat_obj, enabled=True)
        heatmap_on = bool(h_res.get("heatmap_enabled"))
        mat_name = h_res.get("material")

    hide_source = bool(p.get("hide_source", False))
    if hide_source and not _is_linked(mesh_obj):
        try:
            mesh_obj.hide_viewport = True
        except Exception:
            pass

    if bool(p.get("_select_new", False)):
        _select_active(context, splat_obj)

    measured = {
        "splat_object": splat_obj.name,
        "source_mesh": mesh_obj.name,
        "splat_count": int(len(splat_obj.data.points)),
        "triangle_count": int(data["triangle_count"]),
        "vertex_count": int(data["vertex_count"]),
        "has_uv_textures": bool(data["has_uv_textures"]),
        "textures_sampled": list(data["texture_names"]),
        "rig_attached": attach_rig,
        "rig_modifier": RIG_MODIFIER_NAME if attach_rig else None,
        "rig_params": rig_params,
        "material": mat_name,
        "heatmap_enabled": heatmap_on,
        "hide_source": hide_source,
        **sampled["stats"],
    }
    next_ops = [
        f"DENSITY_HEATMAP on '{splat_obj.name}'",
        f"OPTIMIZE_SPLATS on '{splat_obj.name}'",
        f"BAKE_4DGS_SEQUENCE on '{splat_obj.name}'",
    ]
    return make_measured_receipt(
        KIND, "MESH_TO_ANIMATED_SPLATS", measured=measured,
        changed=[splat_obj.name], warnings=warnings, next_ops=next_ops,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def bind_captured_splats(context, p):
    """Bind an existing imported 3DGS capture onto a proxy or rigged mesh for live skeletal/blendshape animation."""
    t0 = time.perf_counter()
    splat_obj = _resolve_obj(context, p.get("target_object"), fallback_active=True)
    if splat_obj is None or not smesh.is_splat_cloud(splat_obj):
        return make_error_receipt(KIND, "VALIDATION", "Select or specify a 3DGS PointCloud as target_object.")
    if _is_linked(splat_obj):
        return make_error_receipt(KIND, "LINKED_DATA", f"3DGS cloud {splat_obj.name!r} is library-linked and read-only.")

    mesh_obj = _resolve_obj(context, p.get("source_mesh"), expected_type="MESH", fallback_active=False)
    if mesh_obj is None:
        # Convenience fallback for artist UI: find the other selected Mesh object
        sel = list(getattr(context, "selected_objects", ()) or ())
        mesh_obj = next((o for o in sel if o is not splat_obj and o.type == "MESH"), None)
    if mesh_obj is None:
        return make_error_receipt(KIND, "VALIDATION", "Specify source_mesh (or select both a 3DGS cloud and a Mesh).")

    try:
        splat_mw_inv = splat_obj.matrix_world.inverted()
    except ValueError:
        return make_error_receipt(
            KIND, "VALIDATION",
            f"3DGS cloud {splat_obj.name!r} has a singular (zero-scale) world transform; apply non-zero scale first.",
        )

    warnings = _check_mesh_modifiers(mesh_obj)

    # Extract mesh triangles in splat_obj's local space (exact match to Object Info RELATIVE!)
    use_eval = bool(p.get("use_evaluated_mesh", True))
    dg = bpy.context.evaluated_depsgraph_get()
    eval_m = mesh_obj.evaluated_get(dg) if use_eval else None
    temp_m = eval_m.to_mesh() if eval_m is not None else None
    try:
        mesh = temp_m if temp_m is not None else mesh_obj.data
        mesh.calc_loop_triangles()
        nv = len(mesh.vertices)
        nt = len(mesh.loop_triangles)
        if nv == 0 or nt == 0:
            return make_error_receipt(KIND, "VALIDATION", f"Proxy mesh {mesh_obj.name!r} has no triangles.")
        v_flat = np.empty(nv * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", v_flat)
        verts_local = v_flat.reshape(nv, 3).astype(np.float64)
        t_flat = np.empty(nt * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", t_flat)
        tris = t_flat.reshape(nt, 3).astype(np.int64)
    finally:
        if eval_m is not None and temp_m is not None:
            eval_m.to_mesh_clear()

    # Transform mesh rest vertices into splat_obj local space: M_rel = splat.mw^{-1} @ mesh.mw
    m_rel = np.array(splat_mw_inv @ mesh_obj.matrix_world, dtype=np.float64)
    verts_in_splat = verts_local @ m_rel[:3, :3].T + m_rel[:3, 3]

    # Temporarily disable an existing rig modifier when rebinding so we read immutable rest attributes cleanly.
    prev_mod = splat_obj.modifiers.get(RIG_MODIFIER_NAME)
    prev_show_vp = bool(getattr(prev_mod, "show_viewport", True)) if prev_mod is not None else True
    if prev_mod is not None:
        prev_mod.show_viewport = False
    try:
        pos, base, sc, rot, sh_bands = gops._extract_cloud_arrays(splat_obj, include_sh=True)
    finally:
        if prev_mod is not None:
            prev_mod.show_viewport = prev_show_vp

    n_before = len(pos)
    if n_before == 0:
        return make_error_receipt(KIND, "VALIDATION", f"3DGS cloud {splat_obj.name!r} has zero points.")

    # Compiled C++ BVHTree nearest-triangle search for high-speed binding even on 500K+ splat captures
    nearest_tri = None
    if BVHTree is not None:
        bvh = BVHTree.FromPolygons(verts_in_splat.tolist(), tris.tolist(), all_triangles=True)
        nearest_tri = np.fromiter(
            (int((bvh.find_nearest(tuple(pt))[2]) or 0) for pt in pos),
            dtype=np.int64,
            count=n_before,
        )

    max_dist = p.get("max_bind_distance")
    prune_unb = bool(p.get("prune_unbound", False))
    bind = sm.bind_captured_splats_to_mesh(
        pos, rot, sc, verts_in_splat, tris,
        nearest_tri_indices=nearest_tri,
        max_bind_distance=max_dist,
        prune_unbound=prune_unb,
    )

    keep = bind["keep_mask"]
    pc = splat_obj.data
    if prune_unb and not keep.all():
        n_kept = int(keep.sum())
        if n_kept == 0:
            return make_error_receipt(KIND, "VALIDATION", "max_bind_distance pruned all splats; widen max_bind_distance.")
        base = base[keep]
        sh_bands = [b[keep] for b in sh_bands]
        # Filter EVERY point attribute (position, normal, radiance:base, scale, rotation, SH, custom) before resize!
        _filter_all_point_attrs(pc, keep, n_before)

    _write_binding_attributes(pc, bind, rad_base=base, sh_bands=sh_bands)
    splat_obj["angelo_gsplat_bound_verts"] = int(nv)
    splat_obj["angelo_gsplat_source_mesh"] = mesh_obj.name

    _mod, rig_params = rig_b.attach_gsplat_rig_modifier(
        splat_obj,
        mesh_obj,
        deform_scale_mode=str(p.get("deform_scale_mode", "ANISOTROPIC")),
        min_stretch=float(p.get("min_stretch", 0.45)),
        max_stretch=float(p.get("max_stretch", 2.2)),
        splat_scale_mult=float(p.get("splat_scale_mult", 1.0)),
        opacity_mult=float(p.get("opacity_mult", 1.0)),
        rotate_sh_l1=bool(p.get("rotate_sh_l1", True)),
        bound_verts=int(nv),
    )

    if bool(p.get("relight", False)):
        gops.make_relightable_gsplat_material(
            splat_obj,
            relight_strength=float(p.get("relight_strength", 0.75)),
            roughness=float(p.get("roughness", 0.55)),
            metallic=float(p.get("metallic", 0.0)),
            skip_normals=True,
        )

    if bind["unbound_count"] > 0:
        if prune_unb:
            warnings.append(f"Pruned {bind['unbound_count']} splats beyond max_bind_distance ({max_dist}).")
        else:
            warnings.append(
                f"{bind['unbound_count']} splats exceeded max_bind_distance ({max_dist}) and are frozen in rest pose "
                f"(gs_bound_mask=False); pass prune_unbound=True to delete them."
            )
    if len(sh_bands) > 3:
        warnings.append(
            f"Cloud has {len(sh_bands)} SH bands (SH degree {3 if len(sh_bands) >= 15 else 2}); "
            f"band 1 rotates live with triangle deformation while higher L2/L3 bands remain in rest orientation."
        )

    measured = {
        "splat_object": splat_obj.name,
        "source_mesh": mesh_obj.name,
        "splat_count": int(len(pc.points)),
        "bound_count": int(bind["bound_count"]),
        "unbound_count": int(bind["unbound_count"]),
        "pruned_unbound": bool(prune_unb),
        "sh_bands_preserved": len(sh_bands),
        "sh_l1_rotation_active": bool(len(sh_bands) >= 3 and rig_params.get("rotate_sh_l1")),
        "mean_bind_distance": bind["mean_bind_distance"],
        "max_bind_distance_seen": bind["max_bind_distance_seen"],
        "rig_modifier": RIG_MODIFIER_NAME,
        "rig_params": rig_params,
    }
    return make_measured_receipt(
        KIND, "BIND_CAPTURED_SPLATS", measured=measured,
        changed=[splat_obj.name], warnings=warnings,
        next_ops=[f"UPDATE_RIG_PARAMS on '{splat_obj.name}'", f"BAKE_4DGS_SEQUENCE on '{splat_obj.name}'"],
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def update_rig_params(context, p):
    """Live-update ONLY specified parameters on an existing ``ANGELO_GSPLAT_RIG`` modifier."""
    t0 = time.perf_counter()
    splat_obj = _resolve_obj(context, p.get("target_object"), fallback_active=True)
    if splat_obj is None or not smesh.is_splat_cloud(splat_obj):
        return make_error_receipt(KIND, "VALIDATION", "Select or specify a rigged 3DGS PointCloud.")
    if _is_linked(splat_obj):
        return make_error_receipt(KIND, "LINKED_DATA", f"3DGS cloud {splat_obj.name!r} is library-linked.")
    mod = splat_obj.modifiers.get(RIG_MODIFIER_NAME)
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        return make_error_receipt(KIND, "VALIDATION", f"{splat_obj.name!r} has no {RIG_MODIFIER_NAME} modifier.")

    warnings = []
    src_m = None
    if "source_mesh" in p and p.get("source_mesh"):
        src_m = _resolve_obj(context, p.get("source_mesh"), expected_type="MESH", fallback_active=False)
        if src_m is None:
            return make_error_receipt(KIND, "STALE_DEPENDENCY", f"Source mesh {p.get('source_mesh')!r} not found.")
        warnings.extend(_check_mesh_modifiers(src_m))

    param_keys = ("source_mesh", "deform_scale_mode", "min_stretch", "max_stretch", "splat_scale_mult", "opacity_mult", "rotate_sh_l1")
    updated_fields = [k for k in param_keys if k in p and p.get(k) is not None]
    updated = rig_b.set_rig_modifier_params(
        mod,
        source_mesh=src_m,
        deform_scale_mode=p["deform_scale_mode"] if ("deform_scale_mode" in p and p["deform_scale_mode"] is not None) else None,
        min_stretch=p["min_stretch"] if ("min_stretch" in p and p["min_stretch"] is not None) else None,
        max_stretch=p["max_stretch"] if ("max_stretch" in p and p["max_stretch"] is not None) else None,
        splat_scale_mult=p["splat_scale_mult"] if ("splat_scale_mult" in p and p["splat_scale_mult"] is not None) else None,
        opacity_mult=p["opacity_mult"] if ("opacity_mult" in p and p["opacity_mult"] is not None) else None,
        rotate_sh_l1=p["rotate_sh_l1"] if ("rotate_sh_l1" in p and p["rotate_sh_l1"] is not None) else None,
    )
    if "density_heatmap" in p and p.get("density_heatmap") is not None:
        rig_b.set_density_heatmap_material(splat_obj, enabled=bool(p["density_heatmap"]))
        updated_fields.append("density_heatmap")
    if src_m is not None:
        splat_obj["angelo_gsplat_rig_mesh"] = src_m.name
    return make_measured_receipt(
        KIND, "UPDATE_RIG_PARAMS",
        measured={
            "splat_object": splat_obj.name,
            "updated_fields": updated_fields,
            "rig_params": updated,
            "heatmap_enabled": bool(splat_obj.get("angelo_gsplat_heatmap_on", False)),
        },
        changed=[splat_obj.name], warnings=warnings,
        next_ops=[f"BAKE_4DGS_SEQUENCE on '{splat_obj.name}'"],
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def toggle_density_heatmap(context, p):
    """Toggle blue->red splat density cluster visualization on a 3DGS cloud."""
    t0 = time.perf_counter()
    splat_obj = _resolve_obj(context, p.get("target_object"), fallback_active=True)
    if splat_obj is None or not smesh.is_splat_cloud(splat_obj):
        return make_error_receipt(KIND, "VALIDATION", "Select or specify a 3DGS PointCloud.")
    if _is_linked(splat_obj):
        return make_error_receipt(KIND, "LINKED_DATA", f"3DGS cloud {splat_obj.name!r} is library-linked.")

    pc = splat_obj.data
    if ATTR_DENSITY_HEAT not in pc.attributes and len(pc.points) > 0:
        # Synthesize density heat from orientation-independent surfel radius (two largest axes)
        _pos, _base, sc, _rot, _bands = gops._extract_cloud_arrays(splat_obj, include_sh=False)
        s_sorted = np.sort(np.maximum(sc.astype(np.float64), 1e-8), axis=1)
        rad = np.sqrt(s_sorted[:, 1] * s_sorted[:, 2])
        med = max(float(np.median(rad)), 1e-6)
        heat = np.clip(1.0 - (rad / (2.0 * med)), 0.0, 1.0).astype(np.float32)
        _set_or_new_attr(pc, ATTR_DENSITY_HEAT, "FLOAT", "value", heat)

    en = p.get("enabled")
    if en is None:
        en = not bool(splat_obj.get("angelo_gsplat_heatmap_on", False))
    res = rig_b.set_density_heatmap_material(splat_obj, enabled=bool(en))
    return make_measured_receipt(
        KIND, "DENSITY_HEATMAP",
        measured={"splat_object": splat_obj.name, **res},
        changed=[splat_obj.name],
        next_ops=[f"OPTIMIZE_SPLATS on '{splat_obj.name}'"] if res.get("heatmap_enabled") else [],
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def optimize_splats(context, p):
    """Detail-preserving splat count reduction that thins overcrowded flat regions while protecting silhouettes."""
    t0 = time.perf_counter()
    scene = _scene_of(context)
    splat_obj = _resolve_obj(context, p.get("target_object"), fallback_active=True)
    if splat_obj is None or not smesh.is_splat_cloud(splat_obj):
        return make_error_receipt(KIND, "VALIDATION", "Select or specify a 3DGS PointCloud to optimize.")
    in_place = bool(p.get("in_place", False))
    if in_place and _is_linked(splat_obj):
        return make_error_receipt(KIND, "LINKED_DATA", f"3DGS cloud {splat_obj.name!r} is library-linked.")

    pc = splat_obj.data
    attrs = pc.attributes
    pos, base, sc, rot, sh_bands = gops._extract_cloud_arrays(splat_obj, include_sh=True)
    n_before = len(pos)
    if n_before == 0:
        return make_error_receipt(KIND, "VALIDATION", f"3DGS cloud {splat_obj.name!r} is empty.")

    heat = smesh.read_attribute(attrs[ATTR_DENSITY_HEAT], 1).ravel() if ATTR_DENSITY_HEAT in attrs else None
    # Prefer clear `keep_ratio`, accept `reduction_ratio` alias; if neither & no `target_splats`, default to 0.5!
    keep_ratio = p.get("keep_ratio") if p.get("keep_ratio") is not None else p.get("reduction_ratio")
    tgt_n = p.get("target_splats") if keep_ratio is None else None
    if keep_ratio is None and tgt_n is None:
        keep_ratio = 0.5
    keep_idx, dilate = sm.optimize_splat_indices(
        pos, base[:, 3], sc,
        density_heat=heat,
        target_splats=tgt_n,
        reduction_ratio=keep_ratio,
        preserve_detail_weight=float(p.get("preserve_detail_weight", 0.85)),
        min_opacity=float(p.get("min_opacity", 0.03)),
        dilate_survivors=bool(p.get("dilate_survivors", True)),
        seed=int(p.get("seed", 42)),
    )
    n_after = len(keep_idx)
    if n_after == 0:
        return make_error_receipt(KIND, "VALIDATION", "Optimization filtered out every splat; lower min_opacity.")

    # Orientation-independent dilation: expand only the two largest surfel axes, keeping thin normal axis flat.
    new_pos = pos[keep_idx]
    new_base = base[keep_idx]
    new_sc = sm.dilate_two_largest_axes(sc[keep_idx], dilate)
    new_rot = rot[keep_idx]
    new_sh = [b[keep_idx] for b in sh_bands]
    new_nrm = smesh.read_attribute(attrs["normal"], 3)[keep_idx] if "normal" in attrs else None

    # Carry over triangle-binding attributes if present (so rigged clouds stay rigged after optimization!)
    has_bind = all(k in attrs for k in (ATTR_V0, ATTR_V1, ATTR_V2, ATTR_BARY, ATTR_LOCAL_ROT, ATTR_REST_SCALE))
    carried_bind = None
    if has_bind:
        def _rd_int(nm):
            arr = np.empty(n_before, dtype=np.int32)
            attrs[nm].data.foreach_get("value", arr)
            return arr[keep_idx]

        def _rd_vec(nm, w):
            return smesh.read_attribute(attrs[nm], w)[keep_idx]

        bmask_k = None
        if ATTR_BOUND_MASK in attrs:
            bm_arr = np.empty(n_before, dtype=bool)
            attrs[ATTR_BOUND_MASK].data.foreach_get("value", bm_arr)
            bmask_k = bm_arr[keep_idx]

        rest_sc_k = sm.dilate_two_largest_axes(_rd_vec(ATTR_REST_SCALE, 3), dilate)
        carried_bind = {
            "v0": _rd_int(ATTR_V0),
            "v1": _rd_int(ATTR_V1),
            "v2": _rd_int(ATTR_V2),
            "bary": _rd_vec(ATTR_BARY, 3),
            "bound_mask": bmask_k,
            "local_offset": _rd_vec(ATTR_LOCAL_OFFSET, 3) if ATTR_LOCAL_OFFSET in attrs else np.zeros((n_after, 3), dtype=np.float32),
            "local_rot": _rd_vec(ATTR_LOCAL_ROT, 4),
            "rest_scale": rest_sc_k,
            "rest_metric": _rd_vec(ATTR_REST_METRIC, 3) if ATTR_REST_METRIC in attrs else np.ones((n_after, 3), dtype=np.float32),
            "local_normal": _rd_vec(ATTR_LOCAL_NORMAL, 3) if ATTR_LOCAL_NORMAL in attrs else np.tile([0.0, 0.0, 1.0], (n_after, 1)).astype(np.float32),
            "rest_tri_rot_inv": _rd_vec(ATTR_REST_TRI_ROT_INV, 4) if ATTR_REST_TRI_ROT_INV in attrs else np.tile([1.0, 0.0, 0.0, 0.0], (n_after, 1)).astype(np.float32),
            "density_heat": (heat[keep_idx].astype(np.float32) if heat is not None else np.zeros(n_after, dtype=np.float32)),
        }

    if in_place:
        target_out = splat_obj
        _filter_all_point_attrs(pc, keep_idx, n_before)
        _set_or_new_attr(pc, "scale", "FLOAT_VECTOR", "vector", new_sc)
        if carried_bind is not None:
            _write_binding_attributes(pc, carried_bind, rad_base=new_base, sh_bands=new_sh)
    else:
        out_name = _clean_obj_name(p.get("splat_name") or f"{splat_obj.name}_Optimized", fallback="Angelo_Optimized3DGS")
        target_out = gops._write_pointcloud_splat(
            out_name, new_pos, new_base, new_sc, new_rot, sh_bands=new_sh, normals=new_nrm, scene=scene,
        )
        if splat_obj.parent is not None:
            target_out.parent = splat_obj.parent
            target_out.matrix_parent_inverse = splat_obj.matrix_parent_inverse.copy()
        target_out.matrix_world = splat_obj.matrix_world.copy()
        for mat in splat_obj.data.materials:
            target_out.data.materials.append(mat)
        for meta_k in ("angelo_gsplat_source_mesh", "angelo_gsplat_heatmap_on", "angelo_gsplat_prev_mat", "angelo_gsplat_prev_mat_fake_user"):
            if meta_k in splat_obj:
                try:
                    target_out[meta_k] = splat_obj[meta_k]
                except Exception:
                    pass
        if carried_bind is not None:
            _write_binding_attributes(target_out.data, carried_bind, rad_base=new_base, sh_bands=new_sh)
            bverts = int(splat_obj.get("angelo_gsplat_bound_verts", 0) or 0)
            target_out["angelo_gsplat_bound_verts"] = bverts
            src_mod = splat_obj.modifiers.get(RIG_MODIFIER_NAME)
            if src_mod is not None and src_mod.type == "NODES" and src_mod.node_group is not None:
                rp = rig_b.read_rig_modifier_params(src_mod)
                src_mesh = bpy.data.objects.get(rp["source_mesh"]) if rp.get("source_mesh") else None
                if src_mesh is not None:
                    rig_b.attach_gsplat_rig_modifier(
                        target_out, src_mesh,
                        deform_scale_mode=rp.get("deform_scale_mode", "ANISOTROPIC"),
                        min_stretch=rp.get("min_stretch", 0.45),
                        max_stretch=rp.get("max_stretch", 2.2),
                        splat_scale_mult=rp.get("splat_scale_mult", 1.0),
                        opacity_mult=rp.get("opacity_mult", 1.0),
                        rotate_sh_l1=rp.get("rotate_sh_l1", True),
                        bound_verts=bverts or rp.get("bound_verts", 0),
                    )
        elif heat is not None:
            _set_or_new_attr(target_out.data, ATTR_DENSITY_HEAT, "FLOAT", "value", heat[keep_idx].astype(np.float32))
        if bool(p.get("hide_source", False)) and not _is_linked(splat_obj):
            try:
                splat_obj.hide_viewport = True
            except Exception:
                pass
        if bool(p.get("_select_new", False)):
            _select_active(context, target_out)

    red_pct = round((1.0 - n_after / max(1, n_before)) * 100.0, 2)
    warnings = []
    if n_after == n_before:
        warnings.append(
            f"No splats removed ({n_before} -> {n_after}); pass keep_ratio < 1.0 or target_splats < {n_before} to thin."
        )

    measured = {
        "splat_object": target_out.name,
        "source_object": splat_obj.name,
        "splats_before": n_before,
        "splats_after": n_after,
        "reduction_pct": red_pct,
        "rig_preserved": bool(carried_bind is not None and target_out.modifiers.get(RIG_MODIFIER_NAME) is not None),
        "in_place": in_place,
    }
    return make_measured_receipt(
        KIND, "OPTIMIZE_SPLATS", measured=measured,
        changed=[target_out.name], warnings=warnings,
        next_ops=[f"BAKE_4DGS_SEQUENCE on '{target_out.name}'"],
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def bake_4dgs_sequence(context, p):
    """Evaluate animated 3DGS cloud across frame range and export compact SPZ v2 or binary PLY 4DGS sequence."""
    t0 = time.perf_counter()
    scene = _scene_of(context)
    splat_obj = _resolve_obj(context, p.get("target_object"), fallback_active=True)
    if splat_obj is None or not smesh.is_splat_cloud(splat_obj):
        return make_error_receipt(KIND, "VALIDATION", "Select or specify a 3DGS PointCloud for BAKE_4DGS_SEQUENCE.")

    out_dir_raw = str(p.get("output_dir") or "").strip()
    if out_dir_raw.startswith("//") or (out_dir_raw and Path(out_dir_raw).expanduser().is_absolute()):
        resolved_raw = out_dir_raw
    else:
        resolved_raw = resolve_project_output_dir("Exports/4DGS", custom_path=out_dir_raw)
    out_dir = require_write_path(resolved_raw, forbid_symlinks=True)

    f_start = int(p.get("frame_start", getattr(scene, "frame_start", 1) if scene is not None else 1))
    f_end = int(p.get("frame_end", getattr(scene, "frame_end", 24) if scene is not None else 24))
    f_step = max(1, int(p.get("frame_step", 1)))
    if f_end < f_start:
        return make_error_receipt(KIND, "VALIDATION", f"frame_end ({f_end}) must be >= frame_start ({f_start}).")
    frames = list(range(f_start, f_end + 1, f_step))
    if len(frames) > MAX_4DGS_FRAMES:
        return make_error_receipt(KIND, "VALIDATION", f"Frame count {len(frames)} exceeds MAX_4DGS_FRAMES ({MAX_4DGS_FRAMES}).")

    n_cloud = max(1, len(splat_obj.data.points))
    if len(frames) * n_cloud > MAX_4DGS_TOTAL_SPLATS:
        return make_error_receipt(
            KIND, "VALIDATION",
            f"Export budget exceeded: {len(frames)} frames x {n_cloud} splats = {len(frames) * n_cloud} "
            f"(limit {MAX_4DGS_TOTAL_SPLATS}). Reduce frame range, increase frame_step, or OPTIMIZE_SPLATS first.",
        )

    fmt = str(p.get("export_format", "SPZ_V2")).upper()
    if fmt not in EXPORT_4DGS_FORMATS:
        return make_error_receipt(KIND, "VALIDATION", f"Unsupported export_format {fmt!r}.")
    ext = ".spz" if fmt == "SPZ_V2" else ".ply"
    prefix = safe_filename(str(p.get("file_prefix") or splat_obj.name))
    overwrite = bool(p.get("overwrite", False))

    # Pre-flight validate EVERY frame path + manifest path BEFORE creating directories or writing frame 1
    # so symlink traps or overwrite=False collisions leave ZERO partial files on disk!
    planned_frame_paths = []
    for fr in frames:
        fp = require_write_path(out_dir / f"{prefix}_{fr:04d}{ext}", forbid_symlinks=True)
        if not overwrite and (fp.exists() or fp.is_symlink()):
            return make_error_receipt(
                KIND, "VALIDATION",
                f"Output file already exists (set overwrite=True to replace): {fp}",
            )
        planned_frame_paths.append((fr, fp))
    manifest_path = require_write_path(out_dir / f"{prefix}_4dgs_manifest.json", forbid_symlinks=True)
    if not overwrite and (manifest_path.exists() or manifest_path.is_symlink()):
        return make_error_receipt(
            KIND, "VALIDATION",
            f"Manifest file already exists (set overwrite=True to replace): {manifest_path}",
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    disk_journal = getattr(context, "disk_journal", None)

    orig_frame = int(scene.frame_current)
    orig_subframe = float(getattr(scene, "frame_subframe", 0.0) or 0.0)
    wm = getattr(context, "window_manager", None)
    if wm is not None and hasattr(wm, "progress_begin"):
        try:
            wm.progress_begin(0, len(planned_frame_paths))
        except Exception:
            wm = None

    written_files = []
    total_bytes = 0
    splat_counts = []
    warnings = []
    singular_warned = False
    try:
        for idx_f, (fr, fp) in enumerate(planned_frame_paths):
            scene.frame_set(fr)
            dg = bpy.context.evaluated_depsgraph_get()
            ev = splat_obj.evaluated_get(dg)
            pos, base, sc, rot, sh_bands = gops._extract_cloud_arrays(ev, include_sh=True)
            # Export in world space so external 4DGS viewers match Blender world framing
            mw = np.array(ev.matrix_world, dtype=np.float64)
            R_lin = mw[:3, :3]
            u_s, _sv, vt = np.linalg.svd(R_lin)
            R_orth = u_s @ vt
            if np.linalg.det(R_orth) < 0:
                u_s[:, -1] *= -1.0
                R_orth = u_s @ vt
            det_lin = abs(float(np.linalg.det(R_lin)))
            if det_lin < 1e-12:
                uni_s = 1.0
                if not singular_warned:
                    warnings.append(f"Singular transform on '{splat_obj.name}' at frame {fr}; fell back to unit scale.")
                    singular_warned = True
            else:
                uni_s = float(np.cbrt(det_lin))
            w_pos = (pos @ R_lin.T + mw[:3, 3]).astype(np.float32)
            w_sc = (sc * uni_s).astype(np.float32)
            w_rot = gops.quat_mul_wxyz(gops.mat3_to_quat_wxyz(R_orth), rot)
            w_sh = list(sh_bands)
            if len(w_sh) >= 3:
                sh1 = np.stack(w_sh[:3], axis=1)
                sh1_r = gops.rotate_sh_band1(sh1, R_orth)
                w_sh[0], w_sh[1], w_sh[2] = sh1_r[:, 0, :], sh1_r[:, 1, :], sh1_r[:, 2, :]

            if fmt == "SPZ_V2":
                rep = gops.write_spz_v2(str(fp), w_pos, base, w_sc, w_rot, sh_bands=w_sh)
            else:
                rep = _write_gsplat_ply_from_arrays(str(fp), w_pos, base, w_sc, w_rot, sh_bands=w_sh)
            written_files.append(str(fp))
            if isinstance(disk_journal, list):
                disk_journal.append(str(fp))
            total_bytes += int(rep.get("bytes", 0))
            splat_counts.append(int(rep.get("count", len(w_pos))))
            if wm is not None:
                try:
                    wm.progress_update(idx_f + 1)
                except Exception:
                    pass
    finally:
        if wm is not None:
            try:
                wm.progress_end()
            except Exception:
                pass
        scene.frame_set(orig_frame, subframe=orig_subframe)

    fps_raw = float(getattr(scene.render, "fps", 24) or 24)
    fps_base = float(getattr(scene.render, "fps_base", 1.0) or 1.0)
    effective_fps = round(fps_raw / max(fps_base, 1e-6), 4)
    manifest = {
        "schema_version": 1,
        "generator": "Angelo v4.0.0 gsplat_rig_ops",
        "object": splat_obj.name,
        "source_mesh": str(splat_obj.get("angelo_gsplat_source_mesh") or ""),
        "format": fmt,
        "coordinate_system": "RUB" if fmt == "SPZ_V2" else "RFU",
        "fps": effective_fps,
        "fps_base": fps_base,
        "frame_start": f_start,
        "frame_end": f_end,
        "frame_step": f_step,
        "frame_count": len(written_files),
        "total_bytes": total_bytes,
        "frames": [
            {"frame": fr, "file": Path(fp).name, "splats": cnt}
            for fr, fp, cnt in zip(frames, written_files, splat_counts)
        ],
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    if isinstance(disk_journal, list):
        disk_journal.append(str(manifest_path))

    measured = {
        "splat_object": splat_obj.name,
        "format": fmt,
        "output_dir": str(out_dir),
        "manifest_path": str(manifest_path),
        "frame_count": len(written_files),
        "first_file": written_files[0] if written_files else None,
        "last_file": written_files[-1] if written_files else None,
        "splats_per_frame": splat_counts[0] if splat_counts else 0,
        "total_bytes": total_bytes,
        "fps": effective_fps,
    }
    return make_measured_receipt(
        KIND, "BAKE_4DGS_SEQUENCE", measured=measured,
        artifacts=[str(manifest_path), *written_files],
        external_effects=[f"write_dir:{out_dir}"],
        warnings=warnings,
        scene_changed=False,
        undo_steps=0,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def unbind_rig(context, p):
    """Remove the live triangle-binding modifier, optionally baking the evaluated pose into static attributes."""
    t0 = time.perf_counter()
    splat_obj = _resolve_obj(context, p.get("target_object"), fallback_active=True)
    if splat_obj is None or not smesh.is_splat_cloud(splat_obj):
        return make_error_receipt(KIND, "VALIDATION", "Select or specify a 3DGS PointCloud.")
    if _is_linked(splat_obj):
        return make_error_receipt(KIND, "LINKED_DATA", f"3DGS cloud {splat_obj.name!r} is library-linked.")

    mod = splat_obj.modifiers.get(RIG_MODIFIER_NAME)
    if mod is None:
        return make_error_receipt(KIND, "VALIDATION", f"{splat_obj.name!r} has no {RIG_MODIFIER_NAME} modifier to unbind.")

    bake = bool(p.get("bake_current_pose", True))
    did_bake = False
    baked_pts = 0
    warnings = []
    pc = splat_obj.data
    if bake:
        dg = bpy.context.evaluated_depsgraph_get()
        ev = splat_obj.evaluated_get(dg)
        pos, base, sc, rot, sh_bands = gops._extract_cloud_arrays(ev, include_sh=True)
        ev_nrm = smesh.read_attribute(ev.data.attributes["normal"], 3) if "normal" in ev.data.attributes else None
        if len(pos) == len(pc.points):
            _set_or_new_attr(pc, "position", "FLOAT_VECTOR", "vector", pos)
            _set_or_new_attr(pc, "radiance:base", "FLOAT_COLOR", "color", base)
            _set_or_new_attr(pc, "scale", "FLOAT_VECTOR", "vector", sc)
            _set_or_new_attr(pc, "rotation", "QUATERNION", "value", rot)
            if ev_nrm is not None:
                _set_or_new_attr(pc, "normal", "FLOAT_VECTOR", "vector", ev_nrm)
            for bi, band in enumerate(sh_bands):
                _set_or_new_attr(pc, f"radiance:sh_{bi}", "FLOAT_VECTOR", "vector", band)
            baked_pts = len(pos)
            did_bake = True
        else:
            warnings.append(
                f"Evaluated point count ({len(pos)}) != base count ({len(pc.points)}); skipped baking pose."
            )

    ng = mod.node_group if mod.type == "NODES" else None
    splat_obj.modifiers.remove(mod)
    if ng is not None and ng.users == 0:
        bpy.data.node_groups.remove(ng)

    # Clean up stale rig binding attributes & metadata so cloud is a clean static 3DGS asset.
    if did_bake:
        for attr_nm in _ALL_BIND_ATTRS:
            attr = pc.attributes.get(attr_nm)
            if attr is not None:
                try:
                    pc.attributes.remove(attr)
                except Exception:
                    pass
        for k in ("angelo_gsplat_bound_verts", "angelo_gsplat_source_mesh", "angelo_gsplat_rig_mesh"):
            if k in splat_obj:
                del splat_obj[k]

    return make_measured_receipt(
        KIND, "UNBIND_RIG",
        measured={
            "splat_object": splat_obj.name,
            "baked_current_pose": did_bake,
            "splat_count": baked_pts or len(pc.points),
        },
        changed=[splat_obj.name], warnings=warnings,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def remove_splat_rig_object(context, p):
    """Remove a 3DGS cloud along with its unshared rig node group and generated heatmap/relight materials."""
    t0 = time.perf_counter()
    splat_obj = _resolve_obj(context, p.get("target_object"), fallback_active=True)
    if splat_obj is None or not smesh.is_splat_cloud(splat_obj):
        return make_error_receipt(KIND, "VALIDATION", "Select or specify a 3DGS PointCloud to remove.")
    if _is_linked(splat_obj):
        return make_error_receipt(KIND, "LINKED_DATA", f"3DGS cloud {splat_obj.name!r} is library-linked.")

    name = splat_obj.name
    pc = splat_obj.data
    ngs = [m.node_group for m in splat_obj.modifiers if m.type == "NODES" and m.node_group is not None]
    mats = list(pc.materials)
    prev_nm = str(splat_obj.get("angelo_gsplat_prev_mat") or "")
    for m_nm in (f"{name}{HEATMAP_MATERIAL_SUFFIX}", f"{name}_RelightPBR", prev_nm):
        if m_nm:
            m_ref = bpy.data.materials.get(m_nm)
            if m_ref is not None and m_ref not in mats:
                if m_nm == prev_nm and not bool(splat_obj.get("angelo_gsplat_prev_mat_fake_user", False)):
                    try:
                        m_ref.use_fake_user = False
                    except Exception:
                        pass
                mats.append(m_ref)
    for k in ("angelo_gsplat_prev_mat", "angelo_gsplat_prev_mat_fake_user"):
        if k in splat_obj:
            del splat_obj[k]

    bpy.data.objects.remove(splat_obj, do_unlink=True)
    if pc is not None and pc.users == 0:
        bpy.data.pointclouds.remove(pc)
    for ng in ngs:
        if ng is not None and ng.users == 0:
            bpy.data.node_groups.remove(ng)
    for mat in mats:
        if mat is not None and mat.users == 0:
            bpy.data.materials.remove(mat)

    return make_measured_receipt(
        KIND, "REMOVE",
        measured={"removed_object": name},
        changed=[name],
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def apply_gsplat_rig_ops(context, operation):
    """Unified live dispatcher for ``gsplat_rig_ops``."""
    p = (operation.get("parameters") if isinstance(operation, dict) else None) or {}
    op = str(p.get("operation") or "INSPECT").upper()
    # Allow object target on envelope if target_object omitted (never treat Scene targets 'scn:*' as object names!)
    if not p.get("target_object") and isinstance(operation, dict):
        env_tgt = operation.get("target")
        if isinstance(env_tgt, str) and env_tgt.strip() and not env_tgt.startswith("scn:"):
            sc = _scene_of(context)
            if sc is None or env_tgt != getattr(sc, "name", None):
                p = {**p, "target_object": env_tgt}

    try:
        if op == "INSPECT":
            return _inspect_target(context, p)
        if op == "MESH_TO_ANIMATED_SPLATS":
            return mesh_to_animated_splats(context, p)
        if op == "BIND_CAPTURED_SPLATS":
            return bind_captured_splats(context, p)
        if op == "UPDATE_RIG_PARAMS":
            return update_rig_params(context, p)
        if op == "DENSITY_HEATMAP":
            return toggle_density_heatmap(context, p)
        if op == "OPTIMIZE_SPLATS":
            return optimize_splats(context, p)
        if op == "BAKE_4DGS_SEQUENCE":
            return bake_4dgs_sequence(context, p)
        if op == "UNBIND_RIG":
            return unbind_rig(context, p)
        if op == "REMOVE":
            return remove_splat_rig_object(context, p)
        return make_error_receipt(KIND, "VALIDATION", f"Unknown gsplat_rig_ops operation {op!r}.")
    except RefusalError as exc:
        return make_error_receipt(KIND, getattr(exc, "code", "READ_ONLY") or "READ_ONLY", str(exc))
    except (ValueError, RuntimeError) as exc:
        return make_error_receipt(KIND, "VALIDATION", str(exc))


# ---------------------------------------------------------------------------
# Native Blender Operators (exposed in View > Angelo > Model > Gaussian Splats & F3 search)
# ---------------------------------------------------------------------------

if bpy is not None:
    from ...ui_text import rpt_

    class ANGELO_OT_gsplat_mesh_to_animated(bpy.types.Operator):
        bl_idname = "angelo.gsplat_mesh_to_animated"
        bl_label = "Mesh to Animated 3DGS Splats"
        bl_description = "Convert active mesh into UV-textured, clean-silhouette, triangle-bound animated 3D Gaussian Splats"
        bl_options = {"REGISTER", "UNDO"}

        target_splats: IntProperty(name="Target Splats", default=35000, min=64, max=1_000_000)
        sampling_mode: EnumProperty(
            name="Sampling",
            items=[(m, m.replace("_", " ").title(), "") for m in SAMPLING_MODES],
            default="ADAPTIVE",
        )
        silhouette_sharpness: FloatProperty(name="Silhouette Sharpness", default=0.75, min=0.0, max=1.0)
        flatness: FloatProperty(name="Surfel Flatness", default=0.12, min=0.02, max=0.6)
        overlap_factor: FloatProperty(name="Splat Overlap", default=1.35, min=0.6, max=2.5)
        deform_scale_mode: EnumProperty(
            name="Deform Scale",
            items=[(m, m.title(), "") for m in DEFORM_SCALE_MODES],
            default="ANISOTROPIC",
        )
        min_stretch: FloatProperty(name="Min Stretch", default=0.45, min=0.1, max=1.0)
        max_stretch: FloatProperty(name="Max Stretch", default=2.2, min=1.0, max=5.0)
        use_uv_textures: BoolProperty(name="Sample UV Textures", default=True)
        attach_rig: BoolProperty(name="Live Triangle Rig", default=True)
        relight: BoolProperty(name="PGSR Relighting", default=True)
        density_heatmap: BoolProperty(name="Density Heatmap", default=False)
        hide_source: BoolProperty(name="Hide Source Mesh", default=False)
        seed: IntProperty(name="Seed", default=42, min=0, max=1_000_000)

        @classmethod
        def poll(cls, context):
            return context.active_object is not None and context.active_object.type == "MESH"

        def execute(self, context):
            rec = mesh_to_animated_splats(context, {
                "target_object": context.active_object.name,
                "target_splats": self.target_splats,
                "sampling_mode": self.sampling_mode,
                "silhouette_sharpness": self.silhouette_sharpness,
                "flatness": self.flatness,
                "overlap_factor": self.overlap_factor,
                "deform_scale_mode": self.deform_scale_mode,
                "min_stretch": self.min_stretch,
                "max_stretch": max(self.min_stretch, self.max_stretch),
                "use_uv_textures": self.use_uv_textures,
                "attach_rig": self.attach_rig,
                "relight": self.relight,
                "density_heatmap": self.density_heatmap,
                "hide_source": self.hide_source,
                "seed": self.seed,
                "_select_new": True,
            })
            if not rec.get("ok"):
                self.report({"ERROR"}, str(rec.get("message") or rec.get("error")))
                return {"CANCELLED"}
            m = rec["measured"]
            self.report({"INFO"}, rpt_("Created animated 3DGS '{name}' ({count} splats).", name=m["splat_object"], count=m["splat_count"]))
            return {"FINISHED"}

    class ANGELO_OT_gsplat_bind_to_mesh(bpy.types.Operator):
        bl_idname = "angelo.gsplat_bind_to_mesh"
        bl_label = "Bind Captured 3DGS to Mesh"
        bl_description = "Bind the active 3DGS cloud onto the selected proxy/rigged mesh for skeletal & blendshape animation"
        bl_options = {"REGISTER", "UNDO"}

        deform_scale_mode: EnumProperty(
            name="Deform Scale",
            items=[(m, m.title(), "") for m in DEFORM_SCALE_MODES],
            default="ANISOTROPIC",
        )
        min_stretch: FloatProperty(name="Min Stretch", default=0.45, min=0.1, max=1.0)
        max_stretch: FloatProperty(name="Max Stretch", default=2.2, min=1.0, max=5.0)
        max_bind_distance: FloatProperty(name="Max Bind Distance (0 = unlimited)", default=0.0, min=0.0, max=100.0)
        prune_unbound: BoolProperty(name="Prune Unbound Splats", default=False)
        rotate_sh_l1: BoolProperty(name="Rotate SH L1", default=True)
        relight: BoolProperty(name="Attach PGSR Relight Material", default=False)

        @classmethod
        def poll(cls, context):
            if not smesh.is_splat_cloud(context.active_object):
                return False
            sel = getattr(context, "selected_objects", ()) or ()
            return any(o is not context.active_object and getattr(o, "type", None) == "MESH" for o in sel)

        def execute(self, context):
            params = {
                "target_object": context.active_object.name,
                "deform_scale_mode": self.deform_scale_mode,
                "min_stretch": self.min_stretch,
                "max_stretch": max(self.min_stretch, self.max_stretch),
                "prune_unbound": self.prune_unbound,
                "rotate_sh_l1": self.rotate_sh_l1,
                "relight": self.relight,
            }
            if self.max_bind_distance > 0.0:
                params["max_bind_distance"] = self.max_bind_distance
            rec = bind_captured_splats(context, params)
            if not rec.get("ok"):
                self.report({"ERROR"}, str(rec.get("message") or rec.get("error")))
                return {"CANCELLED"}
            m = rec["measured"]
            self.report({"INFO"}, rpt_("Bound {count} splats on '{name}' to '{mesh}'.", count=m["bound_count"], name=m["splat_object"], mesh=m["source_mesh"]))
            return {"FINISHED"}

    class ANGELO_OT_gsplat_optimize(bpy.types.Operator):
        bl_idname = "angelo.gsplat_optimize"
        bl_label = "Optimize 3DGS Splats"
        bl_description = "Reduce 3DGS splat count on smooth areas while preserving fine details and silhouettes"
        bl_options = {"REGISTER", "UNDO"}

        keep_ratio: FloatProperty(name="Keep Ratio", default=0.5, min=0.05, max=0.98)
        target_splats: IntProperty(name="Target Splats (0 = use Keep Ratio)", default=0, min=0, max=1_000_000)
        preserve_detail_weight: FloatProperty(name="Preserve Detail", default=0.85, min=0.0, max=1.0)
        min_opacity: FloatProperty(name="Min Opacity", default=0.03, min=0.0, max=0.5)
        dilate_survivors: BoolProperty(name="Dilate Survivors", default=True)
        in_place: BoolProperty(name="In Place", default=False)
        hide_source: BoolProperty(name="Hide Original Cloud", default=False)

        @classmethod
        def poll(cls, context):
            return smesh.is_splat_cloud(context.active_object)

        def execute(self, context):
            params = {
                "target_object": context.active_object.name,
                "preserve_detail_weight": self.preserve_detail_weight,
                "min_opacity": self.min_opacity,
                "dilate_survivors": self.dilate_survivors,
                "in_place": self.in_place,
                "hide_source": self.hide_source,
                "_select_new": not self.in_place,
            }
            if self.target_splats > 0:
                params["target_splats"] = self.target_splats
            else:
                params["keep_ratio"] = self.keep_ratio
            rec = optimize_splats(context, params)
            if not rec.get("ok"):
                self.report({"ERROR"}, str(rec.get("message") or rec.get("error")))
                return {"CANCELLED"}
            m = rec["measured"]
            self.report({"INFO"}, rpt_("Optimized '{name}': {before} -> {after} splats (-{pct}%).",
                                       name=m["splat_object"], before=m["splats_before"],
                                       after=m["splats_after"], pct=m["reduction_pct"]))
            return {"FINISHED"}

    class ANGELO_OT_gsplat_density_heatmap(bpy.types.Operator):
        bl_idname = "angelo.gsplat_density_heatmap"
        bl_label = "Toggle 3DGS Density Heatmap"
        bl_description = "Toggle blue-to-red splat density cluster visualization on the active 3DGS cloud"
        bl_options = {"REGISTER", "UNDO"}

        mode: EnumProperty(
            name="Heatmap",
            items=(("TOGGLE", "Toggle", ""), ("ENABLE", "Show", ""), ("DISABLE", "Hide", "")),
            default="TOGGLE",
        )

        @classmethod
        def poll(cls, context):
            return smesh.is_splat_cloud(context.active_object)

        def execute(self, context):
            params = {"target_object": context.active_object.name}
            if self.mode == "ENABLE":
                params["enabled"] = True
            elif self.mode == "DISABLE":
                params["enabled"] = False
            rec = toggle_density_heatmap(context, params)
            if not rec.get("ok"):
                self.report({"ERROR"}, str(rec.get("message") or rec.get("error")))
                return {"CANCELLED"}
            state = "enabled" if rec["measured"]["heatmap_enabled"] else "disabled"
            self.report({"INFO"}, rpt_("Density heatmap {state} on '{name}'.", state=state, name=context.active_object.name))
            return {"FINISHED"}

    class ANGELO_OT_gsplat_unbind_rig(bpy.types.Operator):
        bl_idname = "angelo.gsplat_unbind_rig"
        bl_label = "Bake / Unbind 3DGS Rig"
        bl_description = "Remove the live triangle-binding rig modifier, optionally baking the current deformed pose"
        bl_options = {"REGISTER", "UNDO"}

        bake_current_pose: BoolProperty(name="Bake Current Pose", default=True)

        @classmethod
        def poll(cls, context):
            obj = context.active_object
            return smesh.is_splat_cloud(obj) and obj.modifiers.get(RIG_MODIFIER_NAME) is not None

        def execute(self, context):
            rec = unbind_rig(context, {
                "target_object": context.active_object.name,
                "bake_current_pose": self.bake_current_pose,
            })
            if not rec.get("ok"):
                self.report({"ERROR"}, str(rec.get("message") or rec.get("error")))
                return {"CANCELLED"}
            m = rec["measured"]
            verb = "Baked & unbound" if m.get("baked_current_pose") else "Unbound"
            self.report({"INFO"}, rpt_("{verb} rig on '{name}' ({count} splats).", verb=verb, name=m["splat_object"], count=m["splat_count"]))
            return {"FINISHED"}

    class ANGELO_OT_gsplat_export_4dgs(bpy.types.Operator):
        bl_idname = "angelo.gsplat_export_4dgs"
        bl_label = "Export 4DGS Splat Sequence"
        bl_description = "Bake animated 3DGS cloud across frame range into a compact SPZ v2 or PLY 4DGS sequence"
        bl_options = {"REGISTER"}

        output_dir: StringProperty(name="Output Folder", default="Exports/4DGS", subtype="DIR_PATH")
        export_format: EnumProperty(
            name="Format",
            items=(("SPZ_V2", "SPZ v2 (~7x smaller)", ""), ("PLY", "Standard 3DGS PLY", "")),
            default="SPZ_V2",
        )
        file_prefix: StringProperty(name="File Prefix", default="")
        frame_start: IntProperty(name="Start Frame", default=1, min=0, max=100000)
        frame_end: IntProperty(name="End Frame", default=24, min=0, max=100000)
        frame_step: IntProperty(name="Frame Step", default=1, min=1, max=100)
        overwrite: BoolProperty(name="Overwrite Existing", default=False)

        @classmethod
        def poll(cls, context):
            return smesh.is_splat_cloud(context.active_object)

        def invoke(self, context, _event):
            sc = getattr(context, "scene", None)
            if sc is not None:
                self.frame_start = int(getattr(sc, "frame_start", 1))
                self.frame_end = int(getattr(sc, "frame_end", 24))
            if not self.file_prefix and context.active_object is not None:
                self.file_prefix = context.active_object.name
            wm = getattr(context, "window_manager", None)
            if wm is not None and hasattr(wm, "invoke_props_dialog"):
                return wm.invoke_props_dialog(self, width=360)
            return self.execute(context)

        def execute(self, context):
            rec = bake_4dgs_sequence(context, {
                "target_object": context.active_object.name,
                "output_dir": self.output_dir,
                "export_format": self.export_format,
                "file_prefix": self.file_prefix or None,
                "frame_start": self.frame_start,
                "frame_end": self.frame_end,
                "frame_step": self.frame_step,
                "overwrite": self.overwrite,
            })
            if not rec.get("ok"):
                self.report({"ERROR"}, str(rec.get("message") or rec.get("error")))
                return {"CANCELLED"}
            m = rec["measured"]
            self.report({"INFO"}, rpt_("Exported {count} 4DGS {fmt} frames into {folder}.",
                                       count=m["frame_count"], fmt=m["format"], folder=m["output_dir"]))
            return {"FINISHED"}

    GSPLAT_RIG_CLASSES = (
        ANGELO_OT_gsplat_mesh_to_animated,
        ANGELO_OT_gsplat_bind_to_mesh,
        ANGELO_OT_gsplat_optimize,
        ANGELO_OT_gsplat_density_heatmap,
        ANGELO_OT_gsplat_unbind_rig,
        ANGELO_OT_gsplat_export_4dgs,
    )
else:
    GSPLAT_RIG_CLASSES = ()
