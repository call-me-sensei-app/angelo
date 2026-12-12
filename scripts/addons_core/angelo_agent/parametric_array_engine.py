# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Parametric Array (Grid/Radial/Spline/Phyllotaxis), Real-World Map Size UV & 2.5D Snap engine."""

from collections import deque
import math

try:
    import bmesh
    import bpy
    from mathutils import Euler, Matrix, Vector
    from mathutils.bvhtree import BVHTree
except ImportError:
    bmesh = None
    bpy = None
    Euler = Matrix = Vector = BVHTree = None

from .parametric_array_geonodes import (  # noqa: F401
    ARRAY_MOD_NAME,
    PENDING_ARRAY_PROP,
    build_parametric_array_geonodes,
    install_pending_array_modifiers,
)
from .volume_array_spec import (
    compute_metric_uv_scale_factor,
    generate_array_transforms,
    snap_25d_project,
)

REAL_WORLD_MAP_SIZE_PROP = "angelo_real_world_map_size"


def _is_linked(datablock):
    return (
        datablock is not None
        and (getattr(datablock, "library", None) is not None or getattr(datablock, "override_library", None) is not None)
    )


def _guard_writable(obj, label, check_data=True):
    if _is_linked(obj):
        raise ValueError(f"{label} cannot modify linked object {obj.name!r}")
    if check_data and _is_linked(getattr(obj, "data", None)):
        raise ValueError(f"{label} cannot modify linked mesh data on {obj.name!r}")


def get_real_world_map_size_state(scene):
    """Read the persistent scene Real-World Map Size UV toggle ``(enabled, tile_size_m)``."""
    raw = scene.get(REAL_WORLD_MAP_SIZE_PROP) if scene is not None else None
    if raw is None:
        return False, 1.0
    try:
        enabled = bool(raw.get("enabled", False))
        tile = max(0.01, min(100.0, float(raw.get("tile_size_m", 1.0))))
        return enabled, tile
    except (AttributeError, TypeError, ValueError):
        return False, 1.0


def set_real_world_map_size_state(scene, enabled, tile_size_m=1.0):
    """Persist Real-World Map Size UV mode and default tile size onto ``scene``."""
    tile = max(0.01, min(100.0, float(tile_size_m)))
    scene[REAL_WORLD_MAP_SIZE_PROP] = {"enabled": bool(enabled), "tile_size_m": tile}
    return bool(enabled), tile


def ensure_metric_box_uv(target):
    """Auto-create a clean box-projected UVMap on a MESH object or Mesh datablock when UV-less (Edit-Mode safe)."""
    if target is None:
        return
    if hasattr(target, "type") and target.type == "MESH":
        if _is_linked(target) or _is_linked(target.data):
            raise ValueError(f"Real-World Map Size UV cannot modify linked mesh {target.name!r}")
        mesh_data = target.data
        mw = target.matrix_world
    elif hasattr(target, "uv_layers") and hasattr(target, "polygons"):
        if _is_linked(target):
            raise ValueError(f"Real-World Map Size UV cannot modify linked mesh {target.name!r}")
        mesh_data = target
        mw = Matrix.Identity(4)
    else:
        return
    if mesh_data is None or mesh_data.uv_layers:
        return
    is_edit = bool(getattr(mesh_data, "is_editmode", False))
    bm = bmesh.from_edit_mesh(mesh_data) if is_edit else bmesh.new()
    if not is_edit:
        bm.from_mesh(mesh_data)
    uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
    rot_m = mw.to_3x3()
    for face in bm.faces:
        n = rot_m @ face.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for lp in face.loops:
            w = mw @ lp.vert.co
            if az >= ax and az >= ay:
                lp[uv_layer].uv = (float(w.x), float(w.y))
            elif ax >= ay:
                lp[uv_layer].uv = (float(w.y), float(w.z))
            else:
                lp[uv_layer].uv = (float(w.x), float(w.z))
    if is_edit:
        bmesh.update_edit_mesh(mesh_data, loop_triangles=False, destructive=False)
    else:
        bm.to_mesh(mesh_data)
        bm.free()
        mesh_data.update()


def _extract_curve_points(curve_obj, samples_per_seg=12):
    """Sample world-space polyline points from a Blender CURVE object."""
    if curve_obj is None or curve_obj.type != "CURVE" or curve_obj.data is None:
        return None
    mw = curve_obj.matrix_world
    pts = []
    for spline in curve_obj.data.splines:
        if spline.type == "BEZIER" and len(spline.bezier_points) >= 2:
            bp = spline.bezier_points
            n_seg = len(bp) if spline.use_cyclic_u else len(bp) - 1
            for i in range(n_seg):
                p0 = bp[i]
                p1 = bp[(i + 1) % len(bp)]
                c0, h0, h1, c1 = p0.co, p0.handle_right, p1.handle_left, p1.co
                steps = max(2, int(samples_per_seg))
                for s in range(steps + (1 if i == n_seg - 1 else 0)):
                    t = s / steps
                    u = 1.0 - t
                    local = (
                        (u ** 3) * c0
                        + 3.0 * (u ** 2) * t * h0
                        + 3.0 * u * (t ** 2) * h1
                        + (t ** 3) * c1
                    )
                    w = mw @ local
                    pts.append((float(w.x), float(w.y), float(w.z)))
        elif len(spline.points) >= 2:
            for sp in spline.points:
                w = mw @ Vector((sp.co.x, sp.co.y, sp.co.z))
                pts.append((float(w.x), float(w.y), float(w.z)))
        if pts:
            break
    return pts if len(pts) >= 2 else None


def build_parametric_array_bmesh(
    obj,
    mode="GRID",
    count=6,
    count_y=1,
    count_z=1,
    spacing=(1.0, 1.0, 1.0),
    radius=1.5,
    align_to_tangent=True,
    jitter_scale=0.0,
    jitter_rot_deg=0.0,
    seed=42,
    curve_obj=None,
    max_output_verts=120000,
):
    """Bake a deterministic parametric array directly into ``obj.data`` preserving UVs and materials."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("Parametric Array requires a MESH target")
    _guard_writable(obj, "Parametric Array", check_data=True)
    is_edit = bool(getattr(obj.data, "is_editmode", False))
    if is_edit:
        obj.update_from_editmode()

    spline_pts = None
    if mode == "SPLINE" and curve_obj is not None:
        world_pts = _extract_curve_points(curve_obj)
        if world_pts:
            inv = obj.matrix_world.inverted()
            spline_pts = [tuple(inv @ Vector(p)) for p in world_pts]

    transforms = generate_array_transforms(
        mode=mode,
        count=count,
        count_y=count_y,
        count_z=count_z,
        spacing=spacing,
        radius=radius,
        align_to_tangent=align_to_tangent,
        jitter_scale=jitter_scale,
        jitter_rot_deg=jitter_rot_deg,
        seed=seed,
        spline_points=spline_pts,
    )

    src_v = len(obj.data.vertices)
    if src_v == 0:
        raise ValueError("Parametric Array requires a non-empty seed mesh")
    if src_v * len(transforms) > max_output_verts:
        raise ValueError(f"Parametric Array exceeds vertex budget ({src_v * len(transforms)} > {max_output_verts})")

    src_bm = bmesh.new()
    src_bm.from_mesh(obj.data)
    src_bm.verts.ensure_lookup_table()
    src_bm.faces.ensure_lookup_table()
    src_uv = src_bm.loops.layers.uv.active

    dst_bm = bmesh.new()
    dst_uv = dst_bm.loops.layers.uv.new(src_uv.name) if src_uv is not None else None

    for loc, rot, scl in transforms:
        mat = Matrix.LocRotScale(Vector(loc), Euler(rot, "XYZ"), Vector(scl))
        vmap = {}
        for v in src_bm.verts:
            vmap[v.index] = dst_bm.verts.new(mat @ v.co)
        for f in src_bm.faces:
            try:
                nf = dst_bm.faces.new([vmap[v.index] for v in f.verts])
            except ValueError:
                continue
            nf.smooth = f.smooth
            nf.material_index = f.material_index
            if dst_uv is not None and src_uv is not None:
                for sl, dl in zip(f.loops, nf.loops):
                    dl[dst_uv].uv = sl[src_uv].uv.copy()

    src_bm.free()
    dst_bm.normal_update()
    v_cnt, f_cnt = len(dst_bm.verts), len(dst_bm.faces)
    if is_edit:
        tmp = bpy.data.meshes.new("_angelo_arr_tmp")
        try:
            dst_bm.to_mesh(tmp)
            ebm = bmesh.from_edit_mesh(obj.data)
            ebm.clear()
            ebm.from_mesh(tmp)
            bmesh.update_edit_mesh(obj.data, loop_triangles=True, destructive=True)
        finally:
            bpy.data.meshes.remove(tmp)
        dst_bm.free()
    else:
        dst_bm.to_mesh(obj.data)
        dst_bm.free()
        obj.data.update()

    return {
        "object": obj.name,
        "mode": mode,
        "instance_count": len(transforms),
        "vertices": v_cnt,
        "faces": f_cnt,
    }


def _uv_tri_area(uv0, uv1, uv2):
    return 0.5 * abs((uv1.x - uv0.x) * (uv2.y - uv0.y) - (uv2.x - uv0.x) * (uv1.y - uv0.y))


def _tri_3d_area(p0, p1, p2):
    return 0.5 * (p1 - p0).cross(p2 - p0).length


def apply_real_world_uv_scale(obj, tile_size_m=1.0, uv_map=None, per_island=True):
    """Rescale UV islands on ``obj`` to exact Real-World Map Size (1.0 UV unit == ``tile_size_m`` m)."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("Real-World Map Size UV requires a MESH target")
    _guard_writable(obj, "Real-World Map Size UV", check_data=True)

    is_edit = bool(getattr(obj.data, "is_editmode", False))
    bm = bmesh.from_edit_mesh(obj.data) if is_edit else bmesh.new()
    if not is_edit:
        bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    if uv_map and uv_map in bm.loops.layers.uv:
        uv_layer = bm.loops.layers.uv[uv_map]
    else:
        uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        if not is_edit:
            bm.free()
        raise ValueError(f"Mesh {obj.name!r} has no UV map")
    uv_layer_title = uv_layer.name

    mw = obj.matrix_world

    # Partition faces into UV islands by shared UV-space vertices (when per_island=True)
    if per_island:
        vert_to_faces = {}
        for f in bm.faces:
            for lp in f.loops:
                key = (lp.vert.index, round(lp[uv_layer].uv.x, 4), round(lp[uv_layer].uv.y, 4))
                vert_to_faces.setdefault(key, []).append(f.index)
        visited = set()
        islands = []
        for f in bm.faces:
            if f.index in visited:
                continue
            comp = []
            q = deque([f.index])
            visited.add(f.index)
            while q:
                fi = q.popleft()
                face = bm.faces[fi]
                comp.append(face)
                for lp in face.loops:
                    key = (lp.vert.index, round(lp[uv_layer].uv.x, 4), round(lp[uv_layer].uv.y, 4))
                    for nbr in vert_to_faces.get(key, ()):
                        if nbr not in visited:
                            visited.add(nbr)
                            q.append(nbr)
            islands.append(comp)
    else:
        islands = [list(bm.faces)]

    scales = []
    for island in islands:
        areas_3d = []
        areas_uv = []
        u_sum, v_sum, n_lp = 0.0, 0.0, 0
        for f in island:
            lps = list(f.loops)
            if len(lps) < 3:
                continue
            p0 = mw @ lps[0].vert.co
            uv0 = lps[0][uv_layer].uv
            for lp in lps:
                u_sum += lp[uv_layer].uv.x
                v_sum += lp[uv_layer].uv.y
                n_lp += 1
            for k in range(1, len(lps) - 1):
                areas_3d.append(_tri_3d_area(p0, mw @ lps[k].vert.co, mw @ lps[k + 1].vert.co))
                areas_uv.append(_uv_tri_area(uv0, lps[k][uv_layer].uv, lps[k + 1][uv_layer].uv))
        if n_lp == 0:
            continue
        factor = compute_metric_uv_scale_factor(areas_3d, areas_uv, tile_size_m=tile_size_m)
        cx, cy = u_sum / n_lp, v_sum / n_lp
        for f in island:
            for lp in f.loops:
                uv = lp[uv_layer].uv
                uv.x = cx + (uv.x - cx) * factor
                uv.y = cy + (uv.y - cy) * factor
        scales.append(factor)

    # Measure achieved meters-per-UV-unit across entire mesh post-scaling
    tot_3d, tot_uv = 0.0, 0.0
    for f in bm.faces:
        lps = list(f.loops)
        if len(lps) < 3:
            continue
        p0 = mw @ lps[0].vert.co
        uv0 = lps[0][uv_layer].uv
        for k in range(1, len(lps) - 1):
            tot_3d += _tri_3d_area(p0, mw @ lps[k].vert.co, mw @ lps[k + 1].vert.co)
            tot_uv += _uv_tri_area(uv0, lps[k][uv_layer].uv, lps[k + 1][uv_layer].uv)
    achieved_m_per_uv = math.sqrt(tot_3d / tot_uv) if tot_uv > 1e-12 else 0.0

    if is_edit:
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    else:
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
    return {
        "object": obj.name,
        "uv_map": uv_layer_title,
        "tile_size_m": float(tile_size_m),
        "islands_scaled": len(scales),
        "mean_scale_factor": round(sum(scales) / max(1, len(scales)), 5),
        "measured_m_per_uv": round(achieved_m_per_uv, 5),
    }


def snap_object_25d(obj, target_obj, lock_plane="XY", view_layer=None):
    """Snap ``obj`` onto the nearest evaluated surface point of ``target_obj`` in 2.5D."""
    if obj is None or target_obj is None or target_obj.type != "MESH":
        raise ValueError("2.5D Snap requires an active object and a target MESH surface")
    _guard_writable(obj, "2.5D Snap", check_data=False)
    if getattr(target_obj.data, "is_editmode", False):
        target_obj.update_from_editmode()
    if view_layer is not None:
        view_layer.update()
        depsgraph = getattr(view_layer, "depsgraph", None) or bpy.context.evaluated_depsgraph_get()
    else:
        depsgraph = bpy.context.evaluated_depsgraph_get() if bpy is not None else None
    eval_target = target_obj.evaluated_get(depsgraph) if depsgraph is not None else target_obj
    eval_mesh = eval_target.to_mesh()
    try:
        bm = bmesh.new()
        bm.from_mesh(eval_mesh)
        bm.verts.ensure_lookup_table()
        mw = eval_target.matrix_world
        for v in bm.verts:
            v.co = mw @ v.co
        bm.normal_update()
        bvh = BVHTree.FromBMesh(bm)
        bm.free()
    finally:
        eval_target.to_mesh_clear()

    src = obj.matrix_world.translation.copy()
    hit, _nrm, _idx, _dist = bvh.find_nearest(src)
    if hit is None:
        raise ValueError("2.5D Snap target surface has no faces")
    projected = snap_25d_project((src.x, src.y, src.z), (hit.x, hit.y, hit.z), lock_plane=lock_plane)
    target_w = Vector(projected)
    if obj.parent is not None:
        parent_space = obj.parent.matrix_world @ obj.matrix_parent_inverse
        obj.location = parent_space.inverted() @ target_w
    else:
        obj.location = target_w
    return {
        "object": obj.name,
        "target": target_obj.name,
        "lock_plane": lock_plane,
        "before": [round(float(src.x), 5), round(float(src.y), 5), round(float(src.z), 5)],
        "after": [round(float(projected[0]), 5), round(float(projected[1]), 5), round(float(projected[2]), 5)],
    }
