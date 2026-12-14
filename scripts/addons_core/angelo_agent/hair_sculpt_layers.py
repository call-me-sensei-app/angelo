# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hair sculpting precision helpers: outward collider orientation, cumulative multi-layer clearance,
clamped tip-safe outlines, and 5-layer solo/exploded preview management.

Sibling module keeping ``hair_sculpt_core.py`` strictly within the 500-line ceiling.
"""

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .char_precision_spec import HAIR_LAYER_NAMES

HAIR_LAYER_PROP = "angelo_hair_layer"
HAIR_OUTLINE_VG = "angelo_hair_outline_w"


def orient_collider_normals_outward(mesh_obj):
    """Ensure every face normal on a head/neck/shoulder collider mesh points outward (signed volume > 0)."""
    if mesh_obj is None or mesh_obj.type != "MESH" or len(mesh_obj.data.polygons) == 0:
        return False
    bm = bmesh.new()
    bm.from_mesh(mesh_obj.data)
    pre_vol = float(bm.calc_volume(signed=True))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    vol = float(bm.calc_volume(signed=True))
    flipped = pre_vol < -1e-7
    if vol < -1e-7:
        bmesh.ops.reverse_faces(bm, faces=bm.faces)
        flipped = True
    bm.to_mesh(mesh_obj.data)
    bm.free()
    mesh_obj.data.update()
    return flipped


def resolve_multilayer_hair_clearance(
    hair_obj,
    collider_objs,
    *,
    clearance_mm=3.5,
    passes=4,
):
    """Clear a hair mesh simultaneously against head/neck/shoulder colliders and lower hair layers."""
    if hair_obj is None or hair_obj.type != "MESH":
        raise ValueError("resolve_multilayer_hair_clearance requires a MESH hair_obj")
    deps = bpy.context.evaluated_depsgraph_get()
    bvhs = []
    for c_obj in collider_objs:
        if c_obj is None or c_obj.type != "MESH" or c_obj == hair_obj:
            continue
        ev = c_obj.evaluated_get(deps)
        cm = ev.to_mesh()
        try:
            cm.calc_loop_triangles()
            mw = c_obj.matrix_world
            verts = [mw @ v.co for v in cm.vertices]
            tris = [tuple(t.vertices) for t in cm.loop_triangles]
            if verts and tris:
                bvhs.append(BVHTree.FromPolygons(verts, tris, all_triangles=True))
        finally:
            ev.to_mesh_clear()

    if not bvhs:
        return {"pushed_verts": 0, "colliders": 0}

    clr_m = max(0.0005, float(clearance_mm) * 0.001)
    hmw = hair_obj.matrix_world
    hmw_inv = hmw.inverted()
    world_pts = [hmw @ v.co for v in hair_obj.data.vertices]
    pushed = set()

    for _ in range(max(1, int(passes))):
        any_hit = False
        for i, p in enumerate(world_pts):
            for bvh in bvhs:
                loc, norm, _idx, dist = bvh.find_nearest(p)
                if loc is None or norm.length < 1e-6:
                    continue
                n = norm.normalized()
                sd = float((p - loc).dot(n))
                if sd < clr_m and dist < 0.06:
                    p = p + n * ((clr_m - sd) + 0.0002)
                    world_pts[i] = p
                    pushed.add(i)
                    any_hit = True
        if not any_hit:
            break

    if pushed:
        for i, p in enumerate(world_pts):
            hair_obj.data.vertices[i].co = hmw_inv @ p
        hair_obj.data.update()
    return {"pushed_verts": len(pushed), "colliders": len(bvhs), "clearance_mm": round(float(clearance_mm), 2)}


def install_clamped_hair_outline(hair_obj, *, thickness_mm=1.2, tip_taper=0.25):
    """Install a clamped tip-tapered inverted-hull Solidify outline that never inverts on thin tips."""
    if hair_obj is None or hair_obj.type != "MESH":
        raise ValueError("install_clamped_hair_outline requires a MESH hair_obj")
    vg = hair_obj.vertex_groups.get(HAIR_OUTLINE_VG) or hair_obj.vertex_groups.new(name=HAIR_OUTLINE_VG)
    verts = hair_obj.data.vertices
    if verts:
        zs = [float(v.co.z) for v in verts]
        z_lo, z_hi = min(zs), max(zs)
        span = max(z_hi - z_lo, 1e-4)
        for v in verts:
            # Taper outline weight smoothly toward low tips so sharp tips never spike or self-intersect.
            t = max(0.0, min(1.0, (float(v.co.z) - z_lo) / span))
            w = float(tip_taper) + (1.0 - float(tip_taper)) * min(1.0, t * 2.5)
            vg.add([v.index], w, "REPLACE")

    mod = hair_obj.modifiers.get("Angelo_Hair_Outline") or hair_obj.modifiers.new("Angelo_Hair_Outline", "SOLIDIFY")
    mod.thickness = max(0.0002, min(0.005, float(thickness_mm) * 0.001))
    mod.offset = 1.0
    mod.use_flip_normals = True
    mod.use_even_offset = True
    mod.use_rim = False
    mod.thickness_clamp = 0.85
    mod.vertex_group = HAIR_OUTLINE_VG
    mod.thickness_vertex_group = float(tip_taper)
    return mod.name


HAIR_VIEW_BACKUP_PROP = "angelo_hair_view_orig"


def set_hair_layer_view(hair_objs, *, mode="NORMAL", solo_layer="UNDER", explode_step_m=0.06):
    """Toggle 5-layer hair inspection visibility: ``NORMAL``, ``SOLO``, or ``EXPLODED`` offset."""
    layer_idx = {name: i for i, name in enumerate(HAIR_LAYER_NAMES)}
    updated = 0
    for obj in hair_objs:
        if obj is None or obj.type != "MESH":
            continue
        lname = str(obj.get(HAIR_LAYER_PROP, "MID")).upper()
        idx = layer_idx.get(lname, 2)
        if mode in ("SOLO", "EXPLODED") and HAIR_VIEW_BACKUP_PROP not in obj:
            dl = obj.delta_location
            obj[HAIR_VIEW_BACKUP_PROP] = [1 if obj.hide_viewport else 0, float(dl.x), float(dl.y), float(dl.z)]
        saved = obj.get(HAIR_VIEW_BACKUP_PROP)
        base_hidden = bool(saved[0]) if (saved is not None and len(saved) >= 4) else False
        base_dl = Vector((float(saved[1]), float(saved[2]), float(saved[3]))) if (saved is not None and len(saved) >= 4) else Vector((0.0, 0.0, 0.0))
        if mode == "SOLO":
            obj.hide_viewport = lname != str(solo_layer).upper()
            obj.delta_location = base_dl.copy()
        elif mode == "EXPLODED":
            obj.hide_viewport = False
            obj.delta_location = base_dl + Vector((0.0, -float(explode_step_m) * idx, 0.0))
        else:
            if saved is not None and len(saved) >= 4:
                obj.hide_viewport = base_hidden
                obj.delta_location = base_dl.copy()
                del obj[HAIR_VIEW_BACKUP_PROP]
            else:
                obj.hide_viewport = False
                obj.delta_location = Vector((0.0, 0.0, 0.0))
        updated += 1
    return {"mode": mode, "solo_layer": solo_layer, "updated_layers": updated}
