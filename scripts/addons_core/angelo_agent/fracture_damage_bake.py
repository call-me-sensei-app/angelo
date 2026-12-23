# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Watertight shard baking and stable Rigid Body physics handoff for Fracture & Edge Damage.

Preserves all UV layers, sharp edges (Harden Boundary), smooth shading, and material slots,
computes volume-weighted origins with baked world scale, uses stable MESH collision by default,
and registers full rollback before mutating scene state.
"""

import math
import bpy
import bmesh
from mathutils import Matrix, Vector

from . import fracture_damage_spec as spec
from .refusal_codes import RefusalError


def _component_bbox_volume(verts_local, comp_v_indices):
    xs = [verts_local[i].x for i in comp_v_indices]
    ys = [verts_local[i].y for i in comp_v_indices]
    zs = [verts_local[i].z for i in comp_v_indices]
    return max(0.0, (max(xs) - min(xs)) * (max(ys) - min(ys)) * (max(zs) - min(zs)))


def _volume_and_centroid(world_verts, tri_faces):
    """Exact signed volume and volume-weighted centroid via divergence theorem."""
    vol6 = cx = cy = cz = 0.0
    for i0, i1, i2 in tri_faces:
        v0, v1, v2 = world_verts[i0], world_verts[i1], world_verts[i2]
        d = v0.dot(v1.cross(v2))
        vol6 += d
        cx += d * (v0.x + v1.x + v2.x)
        cy += d * (v0.y + v1.y + v2.y)
        cz += d * (v0.z + v1.z + v2.z)
    vol = abs(vol6) / 6.0
    if abs(vol6) > 1e-10:
        return vol, Vector((cx / (4.0 * vol6), cy / (4.0 * vol6), cz / (4.0 * vol6)))
    return vol, sum(world_verts, Vector((0.0, 0.0, 0.0))) / max(1, len(world_verts))


def extract_shard_payloads(
    obj,
    *,
    base_name,
    explode=0.0,
    density_kg_m3=2400.0,
    max_shards=64,
    overflow_policy="REFUSE",
    depsgraph=None,
):
    """Extract watertight world-scale-baked shard payloads preserving all UVs, sharp edges, and mats."""
    deps = depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(deps)
    me = ev.to_mesh(preserve_all_data_layers=True, depsgraph=deps)
    if me is None or len(me.vertices) == 0 or len(me.polygons) == 0:
        if me is not None:
            ev.to_mesh_clear()
        raise RefusalError(
            f"EMPTY_RESULT: '{base_name}' evaluated to empty geometry; nothing to bake.",
            code="VALIDATION",
        )

    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        n_verts = len(bm.verts)
        verts_local = [v.co.copy() for v in bm.verts]
        # Connected components via iterative BFS over linked edges
        visited = [False] * n_verts
        comp_id = [-1] * n_verts
        raw_comps = []
        for idx in range(n_verts):
            if visited[idx]:
                continue
            stack = [bm.verts[idx]]
            visited[idx] = True
            c_verts = []
            while stack:
                cur = stack.pop()
                ci = cur.index
                comp_id[ci] = len(raw_comps)
                c_verts.append(ci)
                for e in cur.link_edges:
                    other = e.other_vert(cur)
                    oi = other.index
                    if not visited[oi]:
                        visited[oi] = True
                        stack.append(other)
            if len(c_verts) >= 4:
                raw_comps.append(c_verts)

        # Partition faces per component
        comp_faces = [[] for _ in range(len(raw_comps))]
        for f in bm.faces:
            if len(f.verts) >= 3:
                cid = comp_id[f.verts[0].index]
                if cid >= 0:
                    comp_faces[cid].append(f)

        valid_ids = [cid for cid, flist in enumerate(comp_faces) if len(flist) >= 4]
        if not valid_ids:
            raise RefusalError(
                f"EMPTY_RESULT: '{base_name}' produced no valid closed shard components to bake.",
                code="VALIDATION",
            )

        total_components = len(valid_ids)
        dropped_shards = 0
        dropped_volume = 0.0
        if total_components > max_shards:
            if str(overflow_policy).upper() != "LARGEST":
                raise RefusalError(
                    f"OVERFLOW: '{base_name}' has {total_components} shards, exceeding max_shards={max_shards}. "
                    f"Raise max_shards or pass overflow_policy='LARGEST' to keep the largest shards by volume.",
                    code="LIMIT_EXCEEDED",
                )
            scored = [(cid, _component_bbox_volume(verts_local, raw_comps[cid])) for cid in valid_ids]
            scored.sort(key=lambda item: item[1], reverse=True)
            valid_ids = [cid for cid, _ in scored[:max_shards]]
            dropped_shards = total_components - len(valid_ids)
            dropped_volume = sum(v for _, v in scored[max_shards:])

        mw = obj.matrix_world.copy()
        mw_lin = mw.to_3x3()
        det = mw_lin.determinant()
        flip_winding = det < 0.0
        scale_len = float(getattr(getattr(bpy.context.scene, "unit_settings", None), "scale_length", 1.0) or 1.0)
        vol_unit_factor = scale_len ** 3

        # Whole-object world center for radial explode direction
        all_world_pts = [mw @ v for v in verts_local]
        obj_center_w = sum(all_world_pts, Vector((0.0, 0.0, 0.0))) / max(1, len(all_world_pts))

        uv_layers = list(bm.loops.layers.uv.values())
        uv_names = [layer.name for layer in uv_layers]
        active_uv_name = bm.loops.layers.uv.active.name if bm.loops.layers.uv.active else (uv_names[0] if uv_names else None)

        payloads = []
        for shard_idx, cid in enumerate(valid_ids, start=1):
            flist = comp_faces[cid]
            v_indices = sorted({v.index for f in flist for v in f.verts})
            vmap = {old_i: new_i for new_i, old_i in enumerate(v_indices)}
            w_pts = [mw @ verts_local[old_i] for old_i in v_indices]

            # Build polygon vertex loops + triangulated fan for exact volume & centroid
            polys = []
            tris = []
            poly_mats = []
            poly_smooth = []
            uv_data = {nm: [] for nm in uv_names}
            for f in flist:
                loops = list(f.loops)
                if flip_winding:
                    loops = list(reversed(loops))
                p_idx = [vmap[lp.vert.index] for lp in loops]
                polys.append(p_idx)
                poly_mats.append(int(f.material_index))
                poly_smooth.append(bool(f.smooth))
                for layer, nm in zip(uv_layers, uv_names):
                    for lp in loops:
                        uv = lp[layer].uv
                        uv_data[nm].append((float(uv.x), float(uv.y)))
                for k in range(1, len(p_idx) - 1):
                    tris.append((p_idx[0], p_idx[k], p_idx[k + 1]))

            # Sharp edges (Harden Boundary preservation!) + watertightness check
            vset = set(v_indices)
            sharp_pairs = []
            watertight = True
            seen_edges = set()
            for f in flist:
                for e in f.edges:
                    ei = e.index
                    if ei in seen_edges:
                        continue
                    seen_edges.add(ei)
                    v0, v1 = e.verts[0].index, e.verts[1].index
                    if v0 in vset and v1 in vset:
                        if not e.is_manifold or len(e.link_faces) != 2:
                            watertight = False
                        if not e.smooth:
                            sharp_pairs.append((vmap[v0], vmap[v1]))

            vol_raw, centroid_w = _volume_and_centroid(w_pts, tris)
            vol_m3 = vol_raw * vol_unit_factor
            mass_kg = max(0.01, vol_m3 * float(density_kg_m3))

            # Center mesh vertices around volume-weighted world centroid (unit scale, zero shear!)
            centered_verts = [(p.x - centroid_w.x, p.y - centroid_w.y, p.z - centroid_w.z) for p in w_pts]

            shift_w = Vector((0.0, 0.0, 0.0))
            if float(explode) > 0.0:
                dvec = centroid_w - obj_center_w
                if dvec.length > 1e-6:
                    shift_w = dvec.normalized() * float(explode)

            world_pos = centroid_w + shift_w
            payloads.append({
                "name": f"{base_name}_Shard_{shard_idx:03d}",
                "verts": centered_verts,
                "polys": polys,
                "poly_mats": poly_mats,
                "poly_smooth": poly_smooth,
                "sharp_pairs": sharp_pairs,
                "uv_names": uv_names,
                "active_uv": active_uv_name,
                "uv_data": uv_data,
                "world_pos": (float(world_pos.x), float(world_pos.y), float(world_pos.z)),
                "volume_m3": float(vol_m3),
                "mass_kg": float(mass_kg),
                "watertight": watertight,
            })

        return {
            "payloads": payloads,
            "total_components": total_components,
            "dropped_shards": dropped_shards,
            "dropped_volume_m3": round(dropped_volume * vol_unit_factor, 6),
        }
    finally:
        bm.free()
        ev.to_mesh_clear()


def _find_scene_collection(scene, col_name):
    """Find ``col_name`` if already inside ``scene``'s collection hierarchy (never steal from other scenes)."""
    def walk(col):
        if col.name == col_name:
            return col
        for ch in col.children:
            hit = walk(ch)
            if hit is not None:
                return hit
        return None
    return walk(scene.collection)


def spawn_shard_objects(
    scene,
    src_obj,
    payloads,
    *,
    collection_name,
    add_rigid_body=False,
    collision_shape="MESH",
    rigid_body_start="ACTIVE",
    keep_source_hidden=True,
    replace_existing=False,
    direct_ui=False,
    rollbacks=None,
):
    """Create live shard objects from payloads with rollback-first transactional safety.

    Returns ``(created_names, rigid_body_count)``.
    """
    if not payloads:
        raise RefusalError("EMPTY_RESULT: no shard payloads to spawn.", code="VALIDATION")

    # Ensure Object Mode before rigidbody operator calls
    if add_rigid_body and bpy.context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except Exception as exc:
            raise RefusalError(
                f"Cannot attach Rigid Body physics outside Object Mode ({exc}). Switch to Object Mode and retry.",
                code="VALIDATION",
            ) from exc

    created_meshes = []
    created_objs = []
    created_col = None
    removed_existing = []
    had_rbw = scene.rigidbody_world is not None
    prev_active = bpy.context.view_layer.objects.active
    prev_selected = [o for o in bpy.context.view_layer.objects if o.select_get()]
    prev_hide_vp = bool(src_obj.hide_viewport)
    prev_hide_r = bool(src_obj.hide_render)
    prev_hide_eye = bool(src_obj.hide_get()) if src_obj.name in bpy.context.view_layer.objects else False
    prev_src_rb_enabled = bool(src_obj.rigid_body.enabled) if getattr(src_obj, "rigid_body", None) else None

    def _rollback():
        for o in reversed(created_objs):
            try:
                if o.name in bpy.data.objects:
                    bpy.data.objects.remove(o, do_unlink=True)
            except Exception:
                pass
        for m in reversed(created_meshes):
            try:
                if m.name in bpy.data.meshes:
                    bpy.data.meshes.remove(m, do_unlink=True)
            except Exception:
                pass
        if created_col is not None and created_col.name in bpy.data.collections:
            try:
                if created_col.name in scene.collection.children:
                    scene.collection.children.unlink(created_col)
                if len(created_col.objects) == 0:
                    bpy.data.collections.remove(created_col)
            except Exception:
                pass
        if not had_rbw and scene.rigidbody_world is not None:
            try:
                bpy.ops.rigidbody.world_remove()
            except Exception:
                pass
        try:
            src_obj.hide_viewport = prev_hide_vp
            src_obj.hide_render = prev_hide_r
            if src_obj.name in bpy.context.view_layer.objects:
                src_obj.hide_set(prev_hide_eye)
            if prev_src_rb_enabled is not None and getattr(src_obj, "rigid_body", None):
                src_obj.rigid_body.enabled = prev_src_rb_enabled
        except Exception:
            pass
        try:
            for o in bpy.context.view_layer.objects:
                o.select_set(o in prev_selected)
            bpy.context.view_layer.objects.active = prev_active
        except Exception:
            pass

    # Register rollback BEFORE first mutation (fixes Codex P0-09!)
    if rollbacks is not None:
        rollbacks.append(_rollback)

    try:
        col = _find_scene_collection(scene, collection_name)
        if col is None:
            col = bpy.data.collections.new(collection_name)
            scene.collection.children.link(col)
            created_col = col
        elif replace_existing:
            for old_o in list(col.objects):
                if old_o is src_obj:
                    continue
                old_me = old_o.data if old_o.type == "MESH" else None
                removed_existing.append(old_o.name)
                bpy.data.objects.remove(old_o, do_unlink=True)
                if old_me is not None and old_me.users == 0:
                    bpy.data.meshes.remove(old_me, do_unlink=True)

        # Snapshot source material slots directly from live source object (respects OBJECT-linked slots!)
        src_mats = [slot.material for slot in src_obj.material_slots]
        has_wn = any(m.type == "WEIGHTED_NORMAL" for m in src_obj.modifiers)

        rb_count = 0
        created_names = []
        for p in payloads:
            me = bpy.data.meshes.new(p["name"])
            created_meshes.append(me)
            me.from_pydata(p["verts"], [], p["polys"])
            for mat in src_mats:
                me.materials.append(mat)
            for poly, mi, sm in zip(me.polygons, p["poly_mats"], p["poly_smooth"]):
                if 0 <= mi < len(me.materials):
                    poly.material_index = mi
                poly.use_smooth = sm

            # Restore ALL UV layers with original names
            for uv_nm in p["uv_names"]:
                uv_layer = me.uv_layers.new(name=uv_nm)
                coords = p["uv_data"].get(uv_nm) or []
                for idx, uv_xy in enumerate(coords):
                    if idx < len(uv_layer.data):
                        uv_layer.data[idx].uv = uv_xy
                if uv_nm == p["active_uv"]:
                    me.uv_layers.active = uv_layer

            # Restore Harden Boundary sharp edges!
            if p["sharp_pairs"]:
                sharp_set = {(min(a, b), max(a, b)) for a, b in p["sharp_pairs"]}
                sharp_flags = [
                    (min(e.vertices[0], e.vertices[1]), max(e.vertices[0], e.vertices[1])) in sharp_set
                    for e in me.edges
                ]
                if any(sharp_flags):
                    attr = me.attributes.get("sharp_edge")
                    if attr is None:
                        attr = me.attributes.new(name="sharp_edge", type="BOOLEAN", domain="EDGE")
                    attr.data.foreach_set("value", sharp_flags)
            me.update()

            so = bpy.data.objects.new(p["name"], me)
            created_objs.append(so)
            so.matrix_world = Matrix.Translation(Vector(p["world_pos"]))
            col.objects.link(so)

            if has_wn:
                wn = so.modifiers.new(spec.WEIGHTED_NORMAL_MODIFIER_NAME, "WEIGHTED_NORMAL")
                wn.keep_sharp = True

            if add_rigid_body:
                for sel in list(bpy.context.view_layer.objects):
                    sel.select_set(False)
                so.select_set(True)
                bpy.context.view_layer.objects.active = so
                ret = bpy.ops.rigidbody.object_add(type="ACTIVE")
                if "FINISHED" not in ret or so.rigid_body is None:
                    raise RefusalError(f"Rigid Body setup failed for shard '{so.name}' ({ret}).", code="VALIDATION")
                rb = so.rigid_body
                rb.collision_shape = "CONVEX_HULL" if str(collision_shape).upper() == "CONVEX_HULL" else "MESH"
                if rb.collision_shape == "MESH":
                    rb.mesh_source = "BASE"
                rb.use_margin, rb.collision_margin = True, 0.001
                rb.mass, rb.friction, rb.restitution = float(p["mass_kg"]), 0.65, 0.12
                rb.linear_damping, rb.angular_damping = 0.08, 0.12
                if str(rigid_body_start).upper() == "DEACTIVATED":
                    rb.use_deactivation = rb.use_start_deactivated = True
                rb_count += 1
            created_names.append(so.name)

        if keep_source_hidden:
            if direct_ui and src_obj.name in bpy.context.view_layer.objects:
                src_obj.hide_set(True)
            else:
                src_obj.hide_viewport = True
            src_obj.hide_render = True
            if getattr(src_obj, "rigid_body", None) is not None:
                src_obj.rigid_body.enabled = False
        if direct_ui and created_objs:
            for o in list(bpy.context.view_layer.objects):
                o.select_set(o in created_objs)
            bpy.context.view_layer.objects.active = created_objs[0]
        return created_names, rb_count
    except Exception:
        if rollbacks is None:
            _rollback()
        raise


def run_fracture_bake_shards(obj, params=None, *, stage_context=None, target_handle=None, direct_ui=False):
    """Bake evaluated Fracture & Edge Damage islands into real shard objects."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise RefusalError("fracture_bake_shards requires a mesh object.", code="VALIDATION")
    if obj.library is not None or obj.data.library is not None:
        raise RefusalError(f"LINKED_DATA: '{obj.name}' is linked from an external library; make it local first.", code="VALIDATION")
    from . import fracture_damage_ops as fops
    mod = fops.find_fracture_modifier(obj)
    if mod is None:
        raise RefusalError(f"NO_FRACTURE_MODIFIER: '{obj.name}' has no Fracture & Edge Damage modifier. Run fracture_edge_damage APPLY first.", code="VALIDATION")
    if not mod.show_viewport:
        raise RefusalError(f"MODIFIER_DISABLED: '{mod.name}' is disabled in the viewport; enable it before baking.", code="VALIDATION")

    p = dict(params or {})
    add_rb, col_shape = bool(p.get("add_rigid_body", False)), str(p.get("collision_shape") or "MESH").upper()
    rb_start, density = str(p.get("rigid_body_start") or "ACTIVE").upper(), float(p.get("density_kg_m3", 2400.0))
    explode, keep_hidden = float(p.get("explode", 0.0)), bool(p.get("keep_source_hidden", True))
    replace_existing, overflow_policy = bool(p.get("replace_existing", False)), str(p.get("overflow_policy") or "REFUSE").upper()
    max_shards = max(2, min(128, int(p.get("max_shards", 64))))
    if stage_context is not None and target_handle is not None:
        from .program_names import current_name
        base_name = current_name(stage_context.extras, target_handle, obj)
    else:
        base_name = obj.name
    col_name = str(p.get("collection_name") or f"{base_name}_Shards")

    deps = stage_context.view_layer.depsgraph if stage_context is not None else bpy.context.evaluated_depsgraph_get()
    deps.update()
    extracted = extract_shard_payloads(
        obj, base_name=base_name, explode=explode, density_kg_m3=density,
        max_shards=max_shards, overflow_policy=overflow_policy, depsgraph=deps,
    )
    payloads = extracted["payloads"]
    warnings = []
    if not bool(fops.read_modifier_state(obj).get("enable_fracture", True)):
        warnings.append("enable_fracture was false; baked as a single piece.")
    if extracted["dropped_shards"] > 0:
        warnings.append(f"Dropped {extracted['dropped_shards']} smallest shards ({extracted['dropped_volume_m3']:.4f} m^3) due to max_shards={max_shards}.")

    if stage_context is not None:
        stage_context.extras.setdefault("v330_fracture_bakes", []).append({
            "target_handle": target_handle, "base_name": base_name, "collection_name": col_name,
            "add_rigid_body": add_rb, "collision_shape": col_shape, "rigid_body_start": rb_start,
            "keep_source_hidden": keep_hidden, "replace_existing": replace_existing, "payloads": payloads,
        })
        actual_names, rb_count = [it["name"] for it in payloads], (len(payloads) if add_rb else 0)
    else:
        actual_names, rb_count = spawn_shard_objects(
            bpy.context.scene, obj, payloads, collection_name=col_name, add_rigid_body=add_rb,
            collision_shape=col_shape, rigid_body_start=rb_start, keep_source_hidden=keep_hidden,
            replace_existing=replace_existing, direct_ui=direct_ui,
        )
    return {
        "object": base_name, "collection": col_name, "shard_count": len(payloads),
        "total_components": extracted["total_components"], "dropped_shards": extracted["dropped_shards"],
        "dropped_volume_m3": extracted["dropped_volume_m3"],
        "watertight_shards": sum(1 for it in payloads if it["watertight"]),
        "total_volume_m3": round(sum(it["volume_m3"] for it in payloads), 5),
        "add_rigid_body": add_rb, "rigid_body_count": rb_count,
        "collision_shape": col_shape if add_rb else None, "rigid_body_start": rb_start if add_rb else None,
        "hide_source": keep_hidden, "replace_existing": replace_existing, "shards": actual_names, "warnings": warnings,
    }
