# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lightweight procedural behind-the-scenes camera rig proxies (Blender BMesh, cross-platform)."""

from __future__ import annotations

import math

from .spec import CINE_PROXY_PROP


def _add_box(bm, center, size):
    import bmesh
    from mathutils import Matrix

    cx, cy, cz = center
    sx, sy, sz = size
    mat = Matrix.Translation((cx, cy, cz)) @ Matrix.Diagonal((sx, sy, sz, 1.0))
    bmesh.ops.create_cube(bm, size=1.0, matrix=mat)


def _add_cyl(bm, center, radius, depth, *, rot_euler=(0.0, 0.0, 0.0), segs=12):
    import bmesh
    from mathutils import Euler, Matrix

    mat = Matrix.Translation(center) @ Euler(rot_euler, "XYZ").to_matrix().to_4x4()
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=segs,
        radius1=radius, radius2=radius, depth=depth, matrix=mat,
    )


def _build_proxy_bmesh(support):
    """Build compact procedural proxy geometry in camera-local space (camera looks along -Z, +Y up)."""
    import bmesh

    sup = str(support or "SHOULDER").upper()
    bm = bmesh.new()

    # Compact cinema body + matte box (behind camera origin so it never occludes near clip >= 0.1 m)
    _add_box(bm, (0.0, 0.0, 0.16), (0.14, 0.13, 0.22))
    _add_box(bm, (0.0, 0.0, 0.04), (0.16, 0.11, 0.04))  # matte box rim behind lens front

    if sup in ("DRONE", "FPV"):
        span = 0.28 if sup == "DRONE" else 0.18
        r_prop = 0.11 if sup == "DRONE" else 0.075
        for sx in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                px = sx * span
                pz = 0.16 + sz * span
                _add_box(bm, (0.5 * px, 0.08, 0.16 + 0.5 * sz * span), (abs(px), 0.02, 0.02))
                _add_cyl(bm, (px, 0.10, pz), r_prop, 0.012, rot_euler=(0.5 * math.pi, 0.0, 0.0), segs=16)
    elif sup in ("CRANE", "JIB"):
        boom_len = 3.2 if sup == "CRANE" else 1.9
        _add_box(bm, (0.0, 0.0, 0.16 + 0.5 * boom_len), (0.10, 0.10, boom_len))
        _add_box(bm, (0.0, -0.05, 0.16 + boom_len), (0.34, 0.24, 0.28))  # counterweight block
        _add_cyl(bm, (0.0, -0.55, 0.16 + 0.65 * boom_len), 0.11, 1.1, rot_euler=(0.5 * math.pi, 0.0, 0.0), segs=12)
    elif sup in ("DOLLY", "SLIDER"):
        base_w = 0.72 if sup == "DOLLY" else 0.42
        base_l = 1.05 if sup == "DOLLY" else 1.25
        _add_box(bm, (0.0, -0.68, 0.22), (base_w, 0.12, base_l))
        _add_cyl(bm, (0.0, -0.35, 0.18), 0.05, 0.62, rot_euler=(0.5 * math.pi, 0.0, 0.0), segs=12)
        for sx in (-0.42 * base_w, 0.42 * base_w):
            for sz in (-0.38 * base_l, 0.38 * base_l):
                _add_cyl(bm, (sx, -0.78, 0.22 + sz), 0.09, 0.05, rot_euler=(0.0, 0.5 * math.pi, 0.0), segs=12)
    elif sup in ("VEHICLE", "ARM_CAR"):
        # Hood/suction mount or roof gyro crane boom + simplified chase car frame below camera
        _add_box(bm, (0.0, -0.35, 0.22), (0.45, 0.04, 0.45))
        if sup == "ARM_CAR":
            _add_box(bm, (0.0, -0.18, 1.35), (0.14, 0.14, 2.2))  # roof crane arm boom
            _add_cyl(bm, (0.0, -0.42, 2.35), 0.16, 0.55, rot_euler=(0.5 * math.pi, 0.0, 0.0), segs=12)
        _add_box(bm, (0.0, -0.82, 0.95), (1.75, 0.55, 3.6))
        for sx in (-0.88, 0.88):
            for sz in (-0.15, 2.05):
                _add_cyl(bm, (sx, -1.12, sz), 0.33, 0.22, rot_euler=(0.0, 0.5 * math.pi, 0.0), segs=14)
    elif sup in ("STABILIZER", "LOW_STABILIZER", "TRINITY", "GIMBAL"):
        # Sled post + bottom battery monitor + gimbal yoke (underslung / hybrid boom for LOW_STABILIZER & TRINITY)
        post_y = 0.42 if sup == "LOW_STABILIZER" else -0.42
        _add_cyl(bm, (0.0, post_y, 0.16), 0.022, 0.80, rot_euler=(0.5 * math.pi, 0.0, 0.0), segs=10)
        _add_box(bm, (0.0, post_y * 1.95, 0.16), (0.20, 0.08, 0.28))
        if sup == "TRINITY":
            _add_box(bm, (0.0, -0.18, 0.24), (0.26, 0.06, 0.18))  # motorized hybrid head yoke
        _add_box(bm, (0.22, post_y * 0.85, 0.20), (0.38, 0.04, 0.04))
    elif sup in ("SHOULDER", "HIP"):
        # Shoulder pad + dual front handgrips
        _add_box(bm, (0.0, -0.10, 0.22), (0.14, 0.06, 0.28))
        for sx in (-0.16, 0.16):
            _add_cyl(bm, (sx, -0.14, 0.08), 0.018, 0.18, rot_euler=(0.5 * math.pi, 0.0, 0.0), segs=8)
    else:
        # Tripod / Pedestal / Head / Lock: three legs from head down
        _add_cyl(bm, (0.0, -0.14, 0.16), 0.07, 0.14, rot_euler=(0.5 * math.pi, 0.0, 0.0), segs=12)
        for k in range(3):
            ang = k * (2.0 * math.pi / 3.0)
            lx = 0.26 * math.cos(ang)
            lz = 0.16 + 0.26 * math.sin(ang)
            _add_cyl(bm, (lx, -0.78, lz), 0.018, 1.25, rot_euler=(0.5 * math.pi, 0.0, 0.0), segs=8)

    return bm


def find_gear_proxy(cam_obj):
    """Find any managed behind-the-scenes rig proxy attached to ``cam_obj`` (survives camera renames)."""
    import bpy

    if cam_obj is None:
        return None
    cam_name = cam_obj.name
    for obj in bpy.data.objects:
        if not obj.get(CINE_PROXY_PROP):
            continue
        if obj.parent == cam_obj or obj.get(CINE_PROXY_PROP) == cam_name:
            return obj
    return None


def remove_gear_proxy(cam_obj):
    """Remove any managed behind-the-scenes rig proxy objects attached to ``cam_obj``."""
    import bpy

    removed = []
    cam_name = cam_obj.name
    for obj in list(bpy.data.objects):
        if obj.get(CINE_PROXY_PROP) and (obj.parent == cam_obj or obj.get(CINE_PROXY_PROP) == cam_name):
            removed.append(obj.name)
            me = obj.data if obj.type == "MESH" else None
            bpy.data.objects.remove(obj, do_unlink=True)
            if me is not None and me.users == 0:
                bpy.data.meshes.remove(me)
    return {"removed": bool(removed), "removed_objects": removed}


def spawn_gear_proxy(scene, cam_obj, support, *, viewport_only=True):
    """Spawn or replace a lightweight behind-the-scenes rig proxy parented cleanly to ``cam_obj``."""
    import bpy

    remove_gear_proxy(cam_obj)
    sup = str(support or "SHOULDER").upper()
    pname = f"Angelo_CineProxy_{cam_obj.name}_{sup}"
    me = bpy.data.meshes.new(pname)
    bm = _build_proxy_bmesh(sup)
    bm.to_mesh(me)
    bm.free()
    me.update()

    pobj = bpy.data.objects.new(pname, me)
    scene.collection.objects.link(pobj)
    pobj.parent = cam_obj
    pobj.parent_type = "OBJECT"
    pobj.matrix_parent_inverse.identity()
    pobj.location = (0.0, 0.0, 0.0)
    pobj.rotation_euler = (0.0, 0.0, 0.0)
    pobj.display_type = "WIRE" if viewport_only else "SOLID"
    pobj.hide_render = bool(viewport_only)
    if hasattr(pobj, "visible_camera"):
        pobj.visible_camera = not bool(viewport_only)
    pobj[CINE_PROXY_PROP] = cam_obj.name
    pobj["angelo_cine_proxy_support"] = sup
    return {
        "proxy_object": pobj.name,
        "support": sup,
        "viewport_only": bool(viewport_only),
        "vertices": len(me.vertices),
        "polygons": len(me.polygons),
    }
