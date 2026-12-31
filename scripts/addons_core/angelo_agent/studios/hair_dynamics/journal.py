# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dedicated transactional Undo / Rollback journal for Strand Hair Dynamics."""

import bpy
import numpy as np

from .spec import (
    HAIR_ATTACH_UV_NAME,
    HAIR_CAPTURE_REST_MOD_NAME,
    HAIR_CHILD_PUSHOUT_MOD_NAME,
    HAIR_COLLIDER_MOD_NAME,
    HAIR_DYNAMICS_MOD_NAME,
    HAIR_DYNAMICS_PROP,
)


def _snapshot_curve_attr(cd, name):
    attr = cd.attributes.get(name)
    if attr is None:
        return None
    dt = attr.data_type
    dom = attr.domain
    n = len(attr.data)
    if dt == "FLOAT2":
        buf = np.empty(n * 2, dtype=np.float32)
        attr.data.foreach_get("vector", buf)
        return (name, dt, dom, "vector", buf)
    if dt == "FLOAT_VECTOR":
        buf = np.empty(n * 3, dtype=np.float32)
        attr.data.foreach_get("vector", buf)
        return (name, dt, dom, "vector", buf)
    return None


def _restore_curve_attr(cd, snap, name):
    existing = cd.attributes.get(name)
    if snap is None:
        if existing is not None:
            cd.attributes.remove(existing)
        return
    _nm, dt, dom, prop, buf = snap
    if existing is not None and (existing.data_type != dt or existing.domain != dom):
        cd.attributes.remove(existing)
        existing = None
    if existing is None:
        existing = cd.attributes.new(name, dt, dom)
    if len(existing.data) * (2 if dt == "FLOAT2" else 3) == len(buf):
        existing.data.foreach_set(prop, buf)


def journal_hair_dynamics_state(context, groom_obj, surface_obj=None, collider_objs=()):
    """Record a full transactional rollback closure onto ``context.undo_journal`` before mutating.

    Rollback removes modifiers BEFORE freeing newly created node groups (preventing Blender's
    reverse-order non-zero-user leak), restores curve attributes/surface/parenting/UVs/props,
    and cleans up created proxy objects and effector collections cleanly.
    """
    uj = getattr(context, "undo_journal", None)
    if uj is None or groom_obj is None:
        return None

    before_objs = {o.name for o in bpy.data.objects}
    before_cols = {c.name for c in bpy.data.collections}
    before_ngs = {g.name for g in bpy.data.node_groups}
    before_meshes = {m.name for m in bpy.data.meshes}
    before_curves = {c.name for c in bpy.data.hair_curves}

    groom_name = groom_obj.name
    had_prop = HAIR_DYNAMICS_PROP in groom_obj
    prev_prop = groom_obj.get(HAIR_DYNAMICS_PROP)
    prev_parent = groom_obj.parent.name if groom_obj.parent is not None else None
    prev_parent_type = groom_obj.parent_type
    prev_mpi = groom_obj.matrix_parent_inverse.copy()
    prev_loc = groom_obj.location.copy()
    prev_rot = groom_obj.rotation_euler.copy()
    prev_scale = groom_obj.scale.copy()
    prev_hide_vp = bool(groom_obj.hide_viewport)
    prev_hide_rd = bool(groom_obj.hide_render)
    prev_groom_mods = [m.name for m in groom_obj.modifiers]

    cd = groom_obj.data if groom_obj.type == "CURVES" else None
    prev_surface_name = cd.surface.name if (cd is not None and cd.surface is not None) else None
    prev_surface_uv = str(cd.surface_uv_map or "") if cd is not None else ""
    prev_curve_counts = [len(c.points) for c in cd.curves] if cd is not None else []
    prev_pos = None
    prev_rad = None
    prev_surf_uv_attr = None
    prev_surf_nrm_attr = None
    if cd is not None and len(cd.points) > 0:
        prev_pos = np.empty(len(cd.points) * 3, dtype=np.float32)
        cd.attributes["position"].data.foreach_get("vector", prev_pos)
        ra = cd.attributes.get("radius")
        if ra is not None and len(ra.data) == len(cd.points):
            prev_rad = np.empty(len(cd.points), dtype=np.float32)
            ra.data.foreach_get("value", prev_rad)
        prev_surf_uv_attr = _snapshot_curve_attr(cd, "surface_uv_coordinate")
        prev_surf_nrm_attr = _snapshot_curve_attr(cd, "surface_normal")

    # Snapshot legacy CURVE spline geometry (POLY/NURBS/BEZIER + handles), Particle Hair keys,
    # and Cosserat cache/rest properties for complete transactional rollback.
    prev_curve_splines = None
    if groom_obj.type == "CURVE" and groom_obj.data is not None:
        prev_curve_splines = []
        for sp in groom_obj.data.splines:
            if sp.type in ("POLY", "NURBS"):
                prev_curve_splines.append((sp.type, [(float(p.co.x), float(p.co.y), float(p.co.z), float(p.co.w)) for p in sp.points]))
            elif sp.type == "BEZIER":
                prev_curve_splines.append((
                    "BEZIER",
                    [
                        (
                            (float(p.co.x), float(p.co.y), float(p.co.z)),
                            (float(p.handle_left.x), float(p.handle_left.y), float(p.handle_left.z)),
                            (float(p.handle_right.x), float(p.handle_right.y), float(p.handle_right.z)),
                        )
                        for p in sp.bezier_points
                    ],
                ))
    prev_particle_keys = None
    if groom_obj.type == "MESH":
        ps_hair = next((p for p in groom_obj.particle_systems if p.settings.type == "HAIR"), None)
        if ps_hair is not None:
            prev_particle_keys = [[tuple(hk.co) for hk in pt.hair_keys] for pt in ps_hair.particles]
    prev_cosserat_props = {}
    if groom_obj.data is not None:
        for k in ("_angelo_cosserat_rest_v1", "_angelo_cosserat_frames_v1"):
            prev_cosserat_props[k] = (k in groom_obj.data, groom_obj.data.get(k))

    surf_snap = None
    if surface_obj is not None and surface_obj.type == "MESH":
        surf_snap = {
            "name": surface_obj.name,
            "had_capture": any(m.name == HAIR_CAPTURE_REST_MOD_NAME for m in surface_obj.modifiers),
            "had_rest_flag": bool(getattr(surface_obj, "add_rest_position_attribute", False)),
            "had_attach_uv": (surface_obj.data.uv_layers.get(HAIR_ATTACH_UV_NAME) is not None),
        }

    col_mod_snaps = [
        (co.name, any(m.name == HAIR_COLLIDER_MOD_NAME for m in co.modifiers))
        for co in collider_objs if co is not None
    ]

    def _rollback():
        # 1. Remove newly added modifiers FIRST so node-group user counts drop to 0!
        g = bpy.data.objects.get(groom_name)
        if g is not None:
            for m in list(g.modifiers):
                if m.name not in prev_groom_mods and m.name in {HAIR_DYNAMICS_MOD_NAME, HAIR_CHILD_PUSHOUT_MOD_NAME}:
                    g.modifiers.remove(m)
            g.parent = bpy.data.objects.get(prev_parent) if prev_parent else None
            g.parent_type = prev_parent_type
            g.matrix_parent_inverse = prev_mpi
            g.location = prev_loc
            g.rotation_euler = prev_rot
            g.scale = prev_scale
            g.hide_viewport = prev_hide_vp
            g.hide_render = prev_hide_rd
            if had_prop:
                g[HAIR_DYNAMICS_PROP] = prev_prop
            elif HAIR_DYNAMICS_PROP in g:
                del g[HAIR_DYNAMICS_PROP]
            if g.type == "CURVES" and g.data is not None:
                gcd = g.data
                if prev_pos is not None and len(gcd.points) * 3 != len(prev_pos) and prev_curve_counts:
                    old_cd = gcd
                    old_name = old_cd.name
                    restored_cd = bpy.data.hair_curves.new(old_name + "_Restore")
                    restored_cd.add_curves(prev_curve_counts)
                    for mat in old_cd.materials:
                        restored_cd.materials.append(mat)
                    g.data = restored_cd
                    if old_cd.users == 0:
                        bpy.data.hair_curves.remove(old_cd)
                    restored_cd.name = old_name
                    gcd = restored_cd
                gcd.surface = bpy.data.objects.get(prev_surface_name) if prev_surface_name else None
                gcd.surface_uv_map = prev_surface_uv
                if prev_pos is not None and len(gcd.points) * 3 == len(prev_pos):
                    gcd.attributes["position"].data.foreach_set("vector", prev_pos)
                if prev_rad is not None and len(gcd.points) == len(prev_rad):
                    ra = gcd.attributes.get("radius") or gcd.attributes.new("radius", "FLOAT", "POINT")
                    ra.data.foreach_set("value", prev_rad)
                _restore_curve_attr(gcd, prev_surf_uv_attr, "surface_uv_coordinate")
                _restore_curve_attr(gcd, prev_surf_nrm_attr, "surface_normal")
                gcd.update_tag()
            elif g.type == "CURVE" and g.data is not None and prev_curve_splines is not None:
                if g.data.shape_keys is not None:
                    for kb in [k for k in list(g.data.shape_keys.key_blocks) if k.name.startswith("AngeloCosserat_F")]:
                        g.shape_key_remove(kb)
                for sp, (stype, pts) in zip(g.data.splines, prev_curve_splines):
                    if stype in ("POLY", "NURBS") and len(sp.points) == len(pts):
                        for pt, co in zip(sp.points, pts):
                            pt.co = co
                    elif stype == "BEZIER" and len(sp.bezier_points) == len(pts):
                        for pt, (co, hl, hr) in zip(sp.bezier_points, pts):
                            pt.co = co
                            pt.handle_left = hl
                            pt.handle_right = hr
                g.data.update_tag()
            elif g.type == "MESH" and prev_particle_keys is not None:
                ps_h = next((p for p in g.particle_systems if p.settings.type == "HAIR"), None)
                if ps_h is not None and len(ps_h.particles) == len(prev_particle_keys):
                    for pt, keys in zip(ps_h.particles, prev_particle_keys):
                        if len(pt.hair_keys) == len(keys):
                            for hk, co in zip(pt.hair_keys, keys):
                                hk.co = co
                    g.data.update_tag()
            if g.data is not None:
                for k, (existed, val) in prev_cosserat_props.items():
                    if existed:
                        g.data[k] = val
                    elif k in g.data:
                        del g.data[k]

        if surf_snap is not None:
            so = bpy.data.objects.get(surf_snap["name"])
            if so is not None:
                if not surf_snap["had_capture"] and HAIR_CAPTURE_REST_MOD_NAME in so.modifiers:
                    so.modifiers.remove(so.modifiers[HAIR_CAPTURE_REST_MOD_NAME])
                so.add_rest_position_attribute = surf_snap["had_rest_flag"]
                if not surf_snap["had_attach_uv"] and so.data is not None:
                    uv = so.data.uv_layers.get(HAIR_ATTACH_UV_NAME)
                    if uv is not None:
                        so.data.uv_layers.remove(uv)

        for cname, had_cmod in col_mod_snaps:
            co = bpy.data.objects.get(cname)
            if co is not None and not had_cmod and HAIR_COLLIDER_MOD_NAME in co.modifiers:
                co.modifiers.remove(co.modifiers[HAIR_COLLIDER_MOD_NAME])

        # 2. Remove created proxy/wind/converted objects & their data BEFORE collections and node groups!
        for o in list(bpy.data.objects):
            if o.name not in before_objs:
                for m in list(o.modifiers):
                    o.modifiers.remove(m)
                bpy.data.objects.remove(o, do_unlink=True)

        # 3. Remove created effector collections
        for col in list(bpy.data.collections):
            if col.name not in before_cols:
                bpy.data.collections.remove(col)

        # 4. Remove newly created meshes / hair_curves / node_groups (now 0 users!)
        for me in list(bpy.data.meshes):
            if me.name not in before_meshes and me.users == 0:
                bpy.data.meshes.remove(me)
        for hc in list(bpy.data.hair_curves):
            if hc.name not in before_curves and hc.users == 0:
                bpy.data.hair_curves.remove(hc)
        # Multiple passes for nested node groups
        for _ in range(5):
            removed_any = False
            for ng in list(bpy.data.node_groups):
                if ng.name not in before_ngs and ng.users == 0:
                    bpy.data.node_groups.remove(ng)
                    removed_any = True
            if not removed_any:
                break

    uj.append(_rollback)
    return _rollback
