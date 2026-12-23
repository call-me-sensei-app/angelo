# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged ``angelo_scene_program`` dispatcher and commit hooks for Fracture & Edge Damage."""

import math
import bpy
import bmesh
from mathutils import Euler, Vector

from . import fracture_damage_bake as fbake
from . import fracture_damage_materials as fmats
from . import fracture_damage_ops as fops
from .action_context import _readback
from .refusal_codes import RefusalError

_MANIFOLD_CACHE = {}


def clear_manifold_cache():
    _MANIFOLD_CACHE.clear()


def _inspect_bmesh(bm):
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    boundary = sum(1 for e in bm.edges if e.is_boundary)
    non_manifold = sum(1 for e in bm.edges if not e.is_manifold)
    nv, nf = len(bm.verts), len(bm.faces)
    if nv:
        xs, ys, zs = [v.co.x for v in bm.verts], [v.co.y for v in bm.verts], [v.co.z for v in bm.verts]
        dims = (max(1e-5, max(xs) - min(xs)), max(1e-5, max(ys) - min(ys)), max(1e-5, max(zs) - min(zs)))
    else:
        dims = (0.0, 0.0, 0.0)
    return {
        "verts": nv, "faces": nf, "boundary_edges": boundary, "non_manifold_edges": non_manifold,
        "is_manifold": (nv >= 4 and nf >= 4 and boundary == 0 and non_manifold == 0), "dims": dims,
    }


def inspect_mesh_manifold(obj, *, use_cache=False, include_upstream_mods=True):
    """Inspect manifoldness of ``obj`` (evaluated up to, not including, fracture modifier when upstream mods exist)."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return {"verts": 0, "faces": 0, "boundary_edges": 0, "non_manifold_edges": 0, "is_manifold": False, "dims": (0.0, 0.0, 0.0)}
    me = obj.data
    fmod = fops.find_fracture_modifier(obj)
    up_sig = tuple((m.name, m.type, bool(m.show_viewport)) for m in obj.modifiers if m is not fmod)
    cache_key = (obj.as_pointer(), getattr(me, "session_uid", id(me)), len(me.vertices), len(me.edges), len(me.polygons), up_sig)
    if use_cache and cache_key in _MANIFOLD_CACHE:
        return dict(_MANIFOLD_CACHE[cache_key])

    bm, eval_obj, eval_me, toggled = bmesh.new(), None, None, []
    try:
        if include_upstream_mods and fops._has_upstream_geometry_mods(obj, fmod):
            muting = False
            for m in obj.modifiers:
                if m is fmod:
                    muting = True
                if muting and m.show_viewport:
                    toggled.append(m)
                    m.show_viewport = False
            deps = bpy.context.evaluated_depsgraph_get()
            deps.update()
            eval_obj = obj.evaluated_get(deps)
            eval_me = eval_obj.to_mesh()
            bm.from_mesh(eval_me)
        else:
            bm.from_mesh(me)
        info = _inspect_bmesh(bm)
    finally:
        bm.free()
        if eval_obj is not None and eval_me is not None:
            eval_obj.to_mesh_clear()
        for m in toggled:
            m.show_viewport = True
    if len(_MANIFOLD_CACHE) > 64:
        _MANIFOLD_CACHE.clear()
    _MANIFOLD_CACHE[cache_key] = dict(info)
    return info


def set_modifier_active_and_gizmo(obj, mod, *, enable_gizmo=False):
    """Make fracture modifier active and turn on modifier gizmos ONLY in the active 3D viewport."""
    if obj is None or mod is None:
        return {"gizmo_enabled": False, "overlays_hidden": False}
    try:
        obj.modifiers.active = mod
    except Exception:
        pass
    if not enable_gizmo:
        return {"gizmo_enabled": False, "overlays_hidden": False}
    overlays_hidden, gizmo_on = False, False
    try:
        area = getattr(bpy.context, "area", None)
        spaces = [area.spaces.active] if (area is not None and area.type == "VIEW_3D" and area.spaces.active) else []
        if not spaces:
            from . import live_windows
            for win in live_windows.windows(getattr(bpy.context, "window_manager", None)):
                for a in live_windows.areas(win):
                    if a.type == "VIEW_3D" and a.spaces.active:
                        spaces.append(a.spaces.active)
                        break
                if spaces:
                    break
        for sp in spaces:
            if not getattr(sp.overlay, "show_overlays", True):
                overlays_hidden = True
            sp.show_gizmo = True
            if hasattr(sp, "show_gizmo_modifier"):
                sp.show_gizmo_modifier = True
            gizmo_on = True
    except Exception:
        pass
    return {"gizmo_enabled": gizmo_on, "overlays_hidden": overlays_hidden}


def count_evaluated_stats(obj, depsgraph):
    ev = obj.evaluated_get(depsgraph)
    me = ev.to_mesh()
    if me is None:
        return {"verts": 0, "faces": 0, "islands": 0, "watertight": False}
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        nv, nf = len(bm.verts), len(bm.faces)
        visited, islands = [False] * nv, 0
        for i in range(nv):
            if visited[i]:
                continue
            islands += 1
            stack = [bm.verts[i]]
            visited[i] = True
            while stack:
                cur = stack.pop()
                for e in cur.link_edges:
                    o = e.other_vert(cur)
                    if not visited[o.index]:
                        visited[o.index] = True
                        stack.append(o)
        wt = nv >= 4 and nf >= 4 and all(e.is_manifold and not e.is_boundary for e in bm.edges)
        return {"verts": nv, "faces": nf, "islands": islands, "watertight": wt}
    finally:
        bm.free()
        ev.to_mesh_clear()


def cut_plane_world(obj, cut_pos, cut_rot_deg):
    mw = obj.matrix_world
    pt = mw @ Vector(cut_pos[:3])
    rot_l = Euler([math.radians(float(a)) for a in cut_rot_deg[:3]], "XYZ").to_matrix()
    norm_w = mw.to_3x3() @ (rot_l @ Vector((0.0, 0.0, 1.0)))
    if norm_w.length > 1e-6:
        norm_w.normalize()
    return {"point": [round(pt.x, 4), round(pt.y, 4), round(pt.z, 4)],
            "normal": [round(norm_w.x, 4), round(norm_w.y, 4), round(norm_w.z, 4)]}


def commit_v330_fracture_effects(stage, live_scene, resolve_live, field_journal, undo_journal, keep_roots):
    """Commit hook: deduplicate staged materials/node group, activate Manual gizmo, and spawn baked shards."""
    _ = field_journal
    stage_extras = getattr(stage, "extras", None) or {}
    keep_handles = set(stage_extras.get("v330_fracture_keep_handles") or ())
    mat_targets = set((stage_extras.get("v330_fracture_materials") or {}).keys())
    manual_handles = set(stage_extras.get("v330_fracture_manual_handles") or ())
    bake_entries = list(stage_extras.get("v330_fracture_bakes") or ())
    all_handles = keep_handles | mat_targets | manual_handles | {
        e.get("target_handle") for e in bake_entries if e.get("target_handle")
    }

    # 1. Deduplicate/preserve node group & canonical live materials FIRST (so bakes inherit exact live materials!)
    for h in all_handles:
        live_obj = resolve_live(stage, live_scene, h)
        if live_obj is not None:
            fmats.commit_staged_materials_and_group(live_obj, h, stage_extras, undo_journal, keep_roots=keep_roots)

    # 2. Activate 3D cut-plane gizmo on committed MANUAL objects
    for h in manual_handles:
        live_obj = resolve_live(stage, live_scene, h)
        if live_obj is None:
            continue
        live_mod = fops.find_fracture_modifier(live_obj)
        if live_mod is not None:
            prev_active_mod = live_obj.modifiers.active
            fops._set_modifier_active_and_gizmo(live_obj, live_mod, enable_gizmo=True)
            def _rb_mod(o=live_obj, prev=prev_active_mod):
                try:
                    o.modifiers.active = prev
                except Exception:
                    pass
            undo_journal.append(_rb_mod)

    # 3. Spawn baked shard objects with rollback-first lifecycle
    for entry in bake_entries:
        live_obj = resolve_live(stage, live_scene, entry["target_handle"])
        if live_obj is None:
            continue
        fbake.spawn_shard_objects(
            live_scene,
            live_obj,
            entry["payloads"],
            collection_name=entry["collection_name"],
            add_rigid_body=entry["add_rigid_body"],
            collision_shape=entry["collision_shape"],
            rigid_body_start=entry["rigid_body_start"],
            keep_source_hidden=entry["keep_source_hidden"],
            replace_existing=entry["replace_existing"],
            direct_ui=False,
            rollbacks=undo_journal,
        )


def apply_fracture_damage_op(context, obj, operation):
    """Staged ``angelo_scene_program`` dispatcher for ``fracture_edge_damage`` and ``fracture_bake_shards``."""
    kind = operation["kind"]
    params = dict(operation.get("parameters") or {})
    target_handle = operation.get("target")
    if kind == "fracture_edge_damage":
        res = fops.run_fracture_edge_damage(
            obj, params, stage_context=context, target_handle=target_handle, activate_gizmo=False,
        )
        rb_fields = {k: v for k, v in res.items() if k not in ("operation", "verts", "faces")}
        rb_fields["fracture_operation"] = res["operation"]
        return _readback(obj, operation, **rb_fields)
    if kind == "fracture_bake_shards":
        res = fbake.run_fracture_bake_shards(
            obj, params, stage_context=context, target_handle=target_handle, direct_ui=False,
        )
        return _readback(obj, operation, **res)
    raise RefusalError(f"Unknown fracture operation kind: {kind}", code="UNSUPPORTED")
