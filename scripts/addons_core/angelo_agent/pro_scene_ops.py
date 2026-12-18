# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Transformable Group Objects, Collection Modifiers, Live Parametric Primitives, Instanced Modifiers & Multi-Object Edit."""

import json
import math

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .mograph_fields_gizmo import ensure_field_gizmo_handler
from .pro_scene_group_live import (
    apply_group_open_close,
    ensure_group_depsgraph_sync,
    record_collection_modifier_recipe,
)
from .refusal_codes import RefusalError

GROUP_PROP = "angelo_group_v1"
PRIMITIVE_PROP = "angelo_live_primitive_v1"
INST_MOD_PROP = "angelo_instanced_mods_v1"


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


def _apply_modifier_params(mod, mtype, mp):
    if mtype == "BEVEL":
        mod.width = float(mp.get("width", 0.02))
        mod.segments = int(mp.get("segments", 2))
    elif mtype == "SUBSURF":
        lv = int(mp.get("levels", 2))
        mod.levels = lv
        mod.render_levels = lv
    elif mtype == "SOLIDIFY":
        mod.thickness = float(mp.get("thickness", 0.05))
    elif mtype == "MIRROR":
        mod.use_axis[0] = bool(mp.get("use_axis_x", True))


def _exec_group_live(scene, op, gname, members, pivot, center_pivot, mtype, mp, undo_journal=None):
    if op == "GROUP_SELECTION":
        objs = [o for o in members if o is not None]
        if center_pivot and objs:
            ctr = sum((o.matrix_world.translation for o in objs), Vector((0, 0, 0))) / len(objs)
        else:
            ctr = Vector((float(pivot[0]), float(pivot[1]), float(pivot[2])))
        grp = bpy.data.objects.get(gname)
        created_grp = False
        if grp is None:
            grp = bpy.data.objects.new(gname, None)
            grp.empty_display_type = "PLAIN_AXES"
            grp.empty_display_size = 0.6
            scene.collection.objects.link(grp)
            created_grp = True
        grp.location = ctr
        grp[GROUP_PROP] = json.dumps({"group_name": gname, "members": [o.name for o in objs]})
        col = bpy.data.collections.get(gname)
        created_col = False
        if col is None:
            col = bpy.data.collections.new(gname)
            scene.collection.children.link(col)
            created_col = True
        prev_states = []
        inv_grp = Matrix.Translation(-ctr)
        for o in objs:
            prev_states.append((o.name, o.parent.name if o.parent else None, o.matrix_parent_inverse.copy()))
            mw = o.matrix_world.copy()
            o.parent = grp
            o.matrix_parent_inverse = inv_grp
            o.matrix_world = mw
            if o.name not in col.objects:
                col.objects.link(o)
        if undo_journal is not None:
            grp_nm, col_nm = grp.name, col.name
            def _rb_grp(gn=grp_nm, cg=created_grp, cn=col_nm, cc=created_col, states=prev_states):
                c = bpy.data.collections.get(cn)
                for oname, old_pn, old_inv in states:
                    o = bpy.data.objects.get(oname)
                    if o is None:
                        continue
                    mw = o.matrix_world.copy()
                    o.parent = bpy.data.objects.get(old_pn) if old_pn else None
                    o.matrix_parent_inverse = old_inv
                    o.matrix_world = mw
                    if c is not None and o.name in c.objects:
                        c.objects.unlink(o)
                if cg:
                    g = bpy.data.objects.get(gn)
                    if g is not None:
                        bpy.data.objects.remove(g, do_unlink=True)
                if cc and c is not None:
                    bpy.data.collections.remove(c)
            undo_journal.append(_rb_grp)
        grp["angelo_group_bbox_visible"] = True
        ensure_field_gizmo_handler()
        return {"group": grp.name, "member_count": len(objs), "pivot": [round(float(v), 4) for v in ctr]}

    if op in {"OPEN_GROUP", "CLOSE_GROUP", "TOGGLE_GROUP_BBOX"}:
        ensure_field_gizmo_handler()
        return apply_group_open_close(scene, gname, op, undo_journal=undo_journal)

    grp = scene.objects.get(gname)
    if op == "UNGROUP":
        if grp is None:
            raise RefusalError(f"scene_group_object UNGROUP: group {gname!r} not found", code="VALIDATION")
        if getattr(grp, "type", None) != "EMPTY" or GROUP_PROP not in grp:
            raise RefusalError(
                f"scene_group_object UNGROUP: {gname!r} is not an Angelo group empty (type={getattr(grp, 'type', None)!r})",
                code="VALIDATION",
            )
        children = [o for o in scene.objects if o.parent == grp]
        prev = [(o.name, o.matrix_world.copy()) for o in children]
        old_loc = grp.location.copy()
        old_group_prop = grp.get(GROUP_PROP)
        old_bbox_vis = grp.get("angelo_group_bbox_visible")
        for o, (_nm, mw) in zip(children, prev):
            o.parent = None
            o.matrix_world = mw
        bpy.data.objects.remove(grp, do_unlink=True)
        if undo_journal is not None:
            sc_nm = scene.name
            def _rb_un(gn=gname, loc=old_loc, ch=prev, sn=sc_nm, gp=old_group_prop, bv=old_bbox_vis):
                sc = bpy.data.scenes.get(sn)
                if sc is None:
                    return
                g2 = bpy.data.objects.new(gn, None)
                g2.location = loc
                if gp is not None:
                    g2[GROUP_PROP] = gp
                if bv is not None:
                    g2["angelo_group_bbox_visible"] = bv
                sc.collection.objects.link(g2)
                for oname, mw in ch:
                    o = bpy.data.objects.get(oname)
                    if o is not None:
                        o.parent = g2
                        o.matrix_parent_inverse = Matrix.Translation(-loc)
                        o.matrix_world = mw
            undo_journal.append(_rb_un)
        return {"ungrouped": gname, "released": len(children)}

    if op not in {"ADD_COLLECTION_MODIFIER", "SYNC_COLLECTION_MODIFIER"}:
        raise RefusalError(f"scene_group_object: unsupported operation {op!r}", code="VALIDATION")

    # ADD_COLLECTION_MODIFIER / SYNC_COLLECTION_MODIFIER
    targets = [o for o in members if o is not None and o.type == "MESH"]
    if not targets and grp is not None:
        targets = [o for o in scene.objects if o.parent == grp and o.type == "MESH"]
    col = bpy.data.collections.get(gname)
    if not targets and col is not None:
        targets = [o for o in col.objects if o.type == "MESH"]
    record_collection_modifier_recipe(col, mtype, mp)
    ensure_group_depsgraph_sync()
    mname = f"Angelo_Grp_{mtype}"
    added = []
    for o in targets:
        existed = mname in o.modifiers
        md = o.modifiers.get(mname) or o.modifiers.new(mname, mtype)
        _apply_modifier_params(md, mtype, mp)
        added.append((o.name, existed))
    if undo_journal is not None:
        def _rb_cm(items=added, mn=mname):
            for oname, ex in items:
                o = bpy.data.objects.get(oname)
                if o is not None and not ex and mn in o.modifiers:
                    o.modifiers.remove(o.modifiers[mn])
        undo_journal.append(_rb_cm)
    return {"collection_modifier": mname, "synced_count": len(added)}


def apply_scene_group_object(context, operation):
    """Create transformable Group Objects or sync Collection Modifiers."""
    p = operation["parameters"]
    scene = context.scene
    resolved = [_resolve_obj(context, scene, h) for h in p.get("member_objects", [])]
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v260_group_ops", []).append({
            "params": dict(p),
            "handles": list(p.get("member_objects", [])),
        })
        _update_stage(context)
        return {"planned": True, "operation": p["operation"], "group_name": p["group_name"], "members": len(resolved)}
    return _exec_group_live(scene, p["operation"], p["group_name"], resolved, p["pivot"],
                            p["center_pivot"], p["modifier_type"], p.get("modifier_params", {}))


def _build_primitive_bmesh(p):
    ptype = p["primitive_type"]
    sz, rad, mrad, dep = float(p["size"]), float(p["radius"]), float(p["minor_radius"]), float(p["depth"])
    segs, rings, teeth, steps = int(p["segments"]), int(p["rings"]), int(p["teeth"]), int(p["steps"])
    bm = bmesh.new()
    if ptype == "CUBE":
        bmesh.ops.create_cube(bm, size=sz)
    elif ptype == "SPHERE":
        bmesh.ops.create_uvsphere(bm, u_segments=segs, v_segments=max(4, rings), radius=rad)
    elif ptype == "CYLINDER":
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segs, radius1=rad, radius2=rad, depth=dep)
    elif ptype == "CONE":
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segs, radius1=rad, radius2=0.0, depth=dep)
    elif ptype == "CAPSULE":
        bmesh.ops.create_uvsphere(bm, u_segments=segs, v_segments=max(6, rings), radius=rad)
        half_h = max(0.0, 0.5 * (dep - 2.0 * rad))
        for v in bm.verts:
            v.co.z += half_h if v.co.z >= 0 else -half_h
    elif ptype == "TORUS":
        # Procedural parametric torus rings -> clean quad grid wrapped in 2 angles
        ring_verts = []
        for i in range(segs):
            u = 2.0 * math.pi * i / segs
            cu, su = math.cos(u), math.sin(u)
            loop_v = []
            for j in range(rings):
                v = 2.0 * math.pi * j / rings
                r_tot = rad + mrad * math.cos(v)
                loop_v.append(bm.verts.new((r_tot * cu, r_tot * su, mrad * math.sin(v))))
            ring_verts.append(loop_v)
        for i in range(segs):
            ni = (i + 1) % segs
            for j in range(rings):
                nj = (j + 1) % rings
                bm.faces.new((ring_verts[i][j], ring_verts[ni][j], ring_verts[ni][nj], ring_verts[i][nj]))
    elif ptype == "GEAR":
        # True toothed spur-gear radial ring extruded cleanly along Z
        n_pts = max(16, teeth * 4)
        inner_r = max(0.05 * rad, rad * 0.35)
        r_root, r_tip = rad * 0.78, rad
        outer_top, inner_top, outer_bot, inner_bot = [], [], [], []
        hz = 0.5 * dep
        for k in range(n_pts):
            ang = 2.0 * math.pi * k / n_pts
            rr = r_tip if (k % 4 in (1, 2)) else r_root
            cx, cy = math.cos(ang), math.sin(ang)
            outer_bot.append(bm.verts.new((rr * cx, rr * cy, -hz)))
            outer_top.append(bm.verts.new((rr * cx, rr * cy, hz)))
            inner_bot.append(bm.verts.new((inner_r * cx, inner_r * cy, -hz)))
            inner_top.append(bm.verts.new((inner_r * cx, inner_r * cy, hz)))
        for k in range(n_pts):
            nk = (k + 1) % n_pts
            bm.faces.new((inner_top[k], outer_top[k], outer_top[nk], inner_top[nk]))
            bm.faces.new((outer_bot[k], inner_bot[k], inner_bot[nk], outer_bot[nk]))
            bm.faces.new((outer_bot[k], outer_bot[nk], outer_top[nk], outer_top[k]))
            bm.faces.new((inner_bot[nk], inner_bot[k], inner_top[k], inner_top[nk]))
    else:  # STAIRS
        step_d, step_h = sz / max(2, steps), dep / max(2, steps)
        for s in range(steps):
            ret = bmesh.ops.create_cube(bm, size=1.0)
            for v in ret["verts"]:
                v.co.x = v.co.x * sz
                v.co.y = (v.co.y + 0.5) * step_d + s * step_d - 0.5 * sz
                v.co.z = (v.co.z + 0.5) * step_h + s * step_h
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    return bm


def apply_live_primitive_update(context, obj, operation):
    """Regenerate parametric primitive mesh geometry preserving materials, modifiers, and transform."""
    _mesh(context, obj)
    p = operation["parameters"]
    bm = _build_primitive_bmesh(p)
    uv_lay = bm.loops.layers.uv.verify()
    for f in bm.faces:
        f.smooth = bool(p.get("smooth_shade", True)) and (p["primitive_type"] in {"SPHERE", "CYLINDER", "CONE", "TORUS", "CAPSULE"})
        for lp in f.loops:
            lp[uv_lay].uv = (lp.vert.co.x * 0.5 + 0.5, lp.vert.co.z * 0.5 + 0.5)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    raw = json.dumps(p)
    obj[PRIMITIVE_PROP] = raw
    obj.data[PRIMITIVE_PROP] = raw
    if hasattr(context, "extras") and operation.get("target"):
        context.extras.setdefault("v260_prim_targets", []).append((operation["target"], PRIMITIVE_PROP, raw))
    _update_stage(context)
    return _readback(obj, operation, live_primitive={
        "primitive_type": p["primitive_type"], "vertices": len(obj.data.vertices), "faces": len(obj.data.polygons),
    })


def _sync_modifier_pair(src, dst, mod_name):
    mods = [src.modifiers[mod_name]] if (mod_name and mod_name in src.modifiers) else list(src.modifiers)
    synced = []
    for sm in mods:
        dm = dst.modifiers.get(sm.name) or dst.modifiers.new(sm.name, sm.type)
        for prop in sm.bl_rna.properties:
            pid = prop.identifier
            if prop.is_readonly or pid in {"rna_type", "name", "type"}:
                continue
            try:
                setattr(dm, pid, getattr(sm, pid))
            except (TypeError, AttributeError):
                pass
        synced.append(dm.name)
    return synced


def apply_instanced_modifier_sync(context, operation):
    """Link and synchronize modifiers from ``source_object`` onto all ``target_objects``."""
    p = operation["parameters"]
    scene = context.scene
    src = _resolve_obj(context, scene, p["source_object"])
    if src is None:
        raise RefusalError("instanced_modifier_sync: source_object not found", code="VALIDATION")
    targets = [o for h in p["target_objects"] if (o := _resolve_obj(context, scene, h)) is not None and o != src]
    if p["operation"] == "UNLINK_MODIFIER":
        for o in targets:
            o.pop(INST_MOD_PROP, None)
        if hasattr(context, "extras"):
            context.extras.setdefault("v260_inst_mod_unlinks", []).append(list(p["target_objects"]))
        _update_stage(context)
        return {"unlinked": len(targets)}

    all_synced = 0
    for dst in targets:
        synced = _sync_modifier_pair(src, dst, p.get("modifier_name"))
        dst[INST_MOD_PROP] = json.dumps({"source": src.name, "modifiers": synced})
        all_synced += len(synced)
    if hasattr(context, "extras"):
        context.extras.setdefault("v260_inst_mod_links", []).append((
            p["source_object"], list(p["target_objects"]), p.get("modifier_name"),
        ))
    _update_stage(context)
    return {"synced_objects": len(targets), "modifiers_copied": all_synced}


def _apply_multi_prop(objs, p, undo_journal=None):
    prop = str(p["property_name"]).lower()
    mode = p.get("mode", "SET")
    count = 0
    for o in objs:
        prev = getattr(o, prop)
        prev_copy = tuple(prev) if hasattr(prev, "__len__") and not isinstance(prev, str) else prev
        if prop in {"location", "rotation_euler", "scale", "color"}:
            vv = list(p["vector_value"])
            cur = list(prev)
            if len(vv) < len(cur):
                raise RefusalError(f"multi_object_property_edit: {prop} requires {len(cur)} components, got {len(vv)}", code="VALIDATION")
            if mode == "ADD_DELTA":
                val = [cur[i] + vv[i] for i in range(len(cur))]
            elif mode == "MULTIPLY":
                val = [cur[i] * vv[i] for i in range(len(cur))]
            else:
                val = vv[:len(cur)]
            setattr(o, prop, val)
        elif prop == "pass_index":
            sv = int(p["scalar_value"])
            o.pass_index = (o.pass_index + sv) if mode == "ADD_DELTA" else (o.pass_index * sv if mode == "MULTIPLY" else sv)
        elif prop in {"hide_viewport", "hide_render", "show_wire"}:
            setattr(o, prop, bool(p["bool_value"]))
        elif prop == "display_type":
            o.display_type = str(p["enum_value"] or "SOLID")
        if undo_journal is not None:
            oname = o.name
            def _rb_p(nm=oname, pn=prop, old=prev_copy):
                obj_r = bpy.data.objects.get(nm)
                if obj_r is not None:
                    setattr(obj_r, pn, old)
            undo_journal.append(_rb_p)
        count += 1
    return count


def apply_multi_object_property_edit(context, operation):
    """Safely batch-edit properties across multiple target objects without PREVIEW live leak or double-apply."""
    p = operation["parameters"]
    scene = context.scene
    targets = [o for h in p["target_objects"] if (o := _resolve_obj(context, scene, h)) is not None]
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        # Only mutate staged object copies during PREVIEW; live objects are mutated once on commit!
        staged_set = set(getattr(context, "objects", {}).values())
        staged_targets = [o for o in targets if o in staged_set]
        if staged_targets:
            _apply_multi_prop(staged_targets, p)
        elif targets:
            # Validate vector length up front even when targets are not mesh-staged
            prop = str(p["property_name"]).lower()
            if prop in {"location", "rotation_euler", "scale", "color"} and len(p.get("vector_value") or ()) < len(getattr(targets[0], prop)):
                raise RefusalError(f"multi_object_property_edit: {prop} vector length mismatch", code="VALIDATION")
        context.extras.setdefault("v260_multi_prop_edits", []).append(dict(p))
        count = len(targets)
    else:
        count = _apply_multi_prop(targets, p)
    _update_stage(context)
    return {"edited_objects": count, "property": p["property_name"], "mode": p.get("mode", "SET")}


def commit_v260_pro_scene_effects(stage, live_scene, undo_journal=None):
    """Apply live group objects, primitive metadata, instanced modifier links & multi-object edits."""
    originals, aliases = getattr(stage, "originals", {}), getattr(stage.context, "aliases", {})
    for gitem in stage.extras.get("v260_group_ops") or ():
        p = gitem["params"]
        members = [originals.get(h) or aliases.get(h) or live_scene.objects.get(h) for h in gitem["handles"]]
        _exec_group_live(live_scene, p["operation"], p["group_name"], members, p["pivot"],
                         p["center_pivot"], p["modifier_type"], p.get("modifier_params", {}),
                         undo_journal=undo_journal)

    for handle, prop_name, raw_val in stage.extras.get("v260_prim_targets") or ():
        live = originals.get(handle) or aliases.get(handle)
        if live is not None:
            had, prev = prop_name in live, live.get(prop_name)
            live[prop_name] = raw_val
            if undo_journal is not None:
                oname = live.name
                def _rb_pr(nm=oname, pn=prop_name, h=had, old=prev):
                    o = bpy.data.objects.get(nm)
                    if o is not None:
                        if h:
                            o[pn] = old
                        else:
                            o.pop(pn, None)
                undo_journal.append(_rb_pr)

    for src_h, dst_hs, mname in stage.extras.get("v260_inst_mod_links") or ():
        src = originals.get(src_h) or aliases.get(src_h) or live_scene.objects.get(src_h)
        if src is None:
            continue
        for dh in dst_hs:
            dst = originals.get(dh) or aliases.get(dh) or live_scene.objects.get(dh)
            if dst is not None and dst != src:
                before_m = {m.name for m in dst.modifiers}
                had_p, old_p = INST_MOD_PROP in dst, dst.get(INST_MOD_PROP)
                synced = _sync_modifier_pair(src, dst, mname)
                dst[INST_MOD_PROP] = json.dumps({"source": src.name, "modifiers": synced})
                added_m = [m.name for m in dst.modifiers if m.name not in before_m]
                if undo_journal is not None:
                    dname = dst.name
                    def _rb_im(nm=dname, am=added_m, hp=had_p, op=old_p):
                        o = bpy.data.objects.get(nm)
                        if o is None:
                            return
                        for mn in am:
                            if mn in o.modifiers:
                                o.modifiers.remove(o.modifiers[mn])
                        if hp:
                            o[INST_MOD_PROP] = op
                        else:
                            o.pop(INST_MOD_PROP, None)
                    undo_journal.append(_rb_im)

    for dst_hs in stage.extras.get("v260_inst_mod_unlinks") or ():
        for dh in dst_hs:
            dst = originals.get(dh) or aliases.get(dh) or live_scene.objects.get(dh)
            if dst is not None and INST_MOD_PROP in dst:
                old_p = dst.get(INST_MOD_PROP)
                dst.pop(INST_MOD_PROP, None)
                if undo_journal is not None:
                    dname = dst.name
                    def _rb_iu(nm=dname, op=old_p):
                        o = bpy.data.objects.get(nm)
                        if o is not None:
                            o[INST_MOD_PROP] = op
                    undo_journal.append(_rb_iu)

    for mp in stage.extras.get("v260_multi_prop_edits") or ():
        targets = [originals.get(h) or aliases.get(h) or live_scene.objects.get(h)
                   for h in mp["target_objects"]]
        targets = [t for t in targets if t is not None]
        _apply_multi_prop(targets, mp, undo_journal=undo_journal)
