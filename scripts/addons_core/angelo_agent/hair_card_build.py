# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hair Card Studio Blender mesh/child materialization, metadata helpers & journaled v3.3.0 commit hooks."""

import json, math
from pathlib import Path
import bpy
import numpy as np

from .action_object_management import MASTER_COLLECTION
from .hair_card_shade_math import hex_to_linear_rgb
from .hair_card_shader import build_accessory_material
from .hair_card_studio_spec import HAIR_CARD_MODE_PROP, HAIR_CARD_STUDIO_PROP
from .hair_card_studio_view import render_hair_card_triptych, set_hair_card_display_mode
from .mesh_to_hair_v2 import solve_mesh_to_hair_v2
from .mesh_to_hair_v2_ops import extract_world_triangles_and_colors
from .program_names import name_created
from .refusal_codes import RefusalError


def stage_new_obj(stage, obj, desired_name, alias_raw=None):
    """Register a brand-new object in ``stage`` with tracked ID, unique name & Scene Collection membership."""
    stage.track_id(obj); stage.add_object(obj, alias_raw)
    alias_str = ("$" + alias_raw) if alias_raw else None
    committed = name_created(stage, obj, desired_name, alias_str, bpy.data.objects.get)
    key, slot = ("memberships", alias_str) if alias_str else ("named_memberships", committed)
    stage.extras.setdefault(key, {})[slot] = [MASTER_COLLECTION]
    return committed


def resolve_obj(context, scene, ref, *, allow_live_read=False):
    if not ref:
        return None
    staged = hasattr(context, "track_id")
    if hasattr(context, "resolve"):
        try:
            got = context.resolve(ref)
            if got is not None:
                return got
        except Exception:
            if staged and not allow_live_read:
                return None
    objs, aliases = getattr(context, "objects", {}), getattr(context, "aliases", {})
    found = objs.get(ref) or aliases.get(ref) or (scene.objects.get(ref) if scene else None)
    if found is None and allow_live_read:
        live_scn = getattr(context, "live_scene", None)
        if live_scn is None:
            uids = {int(h.rsplit(":", 1)[-1]) for h in getattr(context, "scene_handles", ()) if isinstance(h, str) and h.rsplit(":", 1)[-1].isdigit()}
            live_scn = next((s for s in bpy.data.scenes if getattr(s, "session_uid", None) in uids), None)
        if live_scn is None:
            win = getattr(bpy.context, "window", None)
            cand = getattr(win, "scene", None)
            live_scn = cand if (cand is not None and cand != scene) else next((s for s in bpy.data.scenes if s != scene), None)
        found = live_scn.objects.get(ref) if live_scn else None
    return found if staged else (found or bpy.data.objects.get(ref))


def require_editable(obj, label):
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise RefusalError(f"{label}: expected a MESH object", code="VALIDATION")
    if obj.library or getattr(obj, "override_library", None) or obj.data.library or getattr(obj.data, "override_library", None):
        raise RefusalError(f"{label}: cannot edit linked or library-override mesh '{obj.name}'", code="UNSUPPORTED")
    if getattr(obj.data, "users", 1) > 1:
        raise RefusalError(f"{label}: mesh '{obj.data.name}' is shared by {obj.data.users} objects; make single-user before editing", code="UNSUPPORTED")

def extract_external_guides(source_obj, head_verts, head_tris, *, facing_axis="AUTO", seed=19, scene=None):
    """Extract world-space guide curves from a MESH (via Mesh-to-Hair v2) or CURVE/CURVES object."""
    if source_obj is None:
        return None
    mw = np.asarray(source_obj.matrix_world, dtype=np.float64)
    if source_obj.type == "CURVE":
        strands = []
        for sp in source_obj.data.splines:
            pts = [(p.co.x, p.co.y, p.co.z) for p in (sp.bezier_points if sp.type == "BEZIER" else sp.points)]
            if len(pts) >= 2:
                arr = np.asarray(pts, dtype=np.float64) @ mw[:3, :3].T + mw[:3, 3][None, :]
                strands.append(arr)
        return strands if strands else None
    if source_obj.type == "CURVES":
        cd = source_obj.data
        pos = np.empty(len(cd.points) * 3, dtype=np.float32)
        cd.attributes["position"].data.foreach_get("vector", pos)
        pos3 = pos.reshape(-1, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3][None, :]
        strands = []
        for c in cd.curves:
            sl = pos3[c.first_point_index:c.first_point_index + c.points_length]
            if len(sl) >= 2:
                strands.append(sl)
        return strands if strands else None
    if source_obj.type == "EMPTY":
        from .studios.hair_salon.guide_cage_scene import extract_cage_empty_guides
        return extract_cage_empty_guides(source_obj, scene, lambda ch, sc: extract_external_guides(ch, head_verts, head_tris, facing_axis=facing_axis, seed=seed, scene=sc))
    if source_obj.type == "MESH":
        sv, st, srgb, is_srgb = extract_world_triangles_and_colors(source_obj, sample_colors=True, use_uv_lookahead=False)
        res = solve_mesh_to_hair_v2(
            sv, st, source_tri_rgb=srgb, source_colors_srgb=is_srgb,
            scalp_verts=head_verts, scalp_tris=head_tris,
            strand_count=320, segments_per_strand=12, facing_axis=facing_axis, seed=seed,
        )
        return res["strands"]
    return None


def _xform_pts(pts, mat4):
    arr = np.asarray(pts, dtype=np.float64)
    if mat4 is None or len(arr) == 0:
        return arr
    return arr @ mat4[:3, :3].T + mat4[:3, 3][None, :]


def _xform_nrms(nrms, mat4):
    arr = np.asarray(nrms, dtype=np.float64)
    if mat4 is None or len(arr) == 0:
        return arr
    # Normals transform by inverse-transpose of local->world = transpose of world->local linear 3x3!
    inv_t = np.linalg.inv(mat4[:3, :3]).T
    out = arr @ inv_t.T
    ln = np.linalg.norm(out, axis=-1, keepdims=True)
    return out / np.maximum(ln, 1e-8)


def write_card_mesh_data(me, build_res, *, world_to_local=None):
    """Populate a Blender Mesh with Hair Card Studio positions, UVs, split normals, linear COLOR_0 & SolidLayer."""
    verts = _xform_pts(build_res["verts"], world_to_local)
    faces = build_res["faces"]
    me.clear_geometry()
    me.from_pydata(verts.tolist(), [], faces)
    me.update()

    uv_layer = me.uv_layers.get("UVMap") or me.uv_layers.new(name="UVMap")
    uvs = build_res["uvs"]
    if len(uvs) == len(uv_layer.data):
        uv_layer.data.foreach_set("uv", uvs.astype(np.float32).ravel())

    col_attr = me.color_attributes.get("Color") or me.color_attributes.new(name="Color", type="BYTE_COLOR", domain="CORNER")
    lcols = build_res["loop_colors"]
    if len(lcols) == len(col_attr.data):
        col_attr.data.foreach_set("color", lcols.astype(np.float32).ravel())
    me.color_attributes.active_color = col_attr
    me.color_attributes.render_color_index = list(me.color_attributes).index(col_attr)

    sol_attr = me.color_attributes.get("SolidLayer") or me.color_attributes.new(name="SolidLayer", type="BYTE_COLOR", domain="CORNER")
    scols = build_res["solid_colors"]
    if len(scols) == len(sol_attr.data):
        sol_attr.data.foreach_set("color", scols.astype(np.float32).ravel())

    for p in me.polygons:
        p.use_smooth = True
    lnrms = _xform_nrms(build_res["loop_normals"], world_to_local)
    if len(lnrms) == len(me.loops):
        me.normals_split_custom_set(lnrms.astype(np.float32).tolist())


def build_guide_curve_data(name_prefix, solved_layers, *, stage=None, world_to_local=None, hu=0.24, on_alloc=None):
    """Build colored 3D guide-curve datablock for instant ``Curves`` display mode."""
    cu = bpy.data.curves.new(f"{name_prefix}_GuidesData", "CURVE")
    if on_alloc is not None: on_alloc("curve", cu)
    if stage is not None and hasattr(stage, "track_id"): stage.track_id(cu)
    cu.dimensions, cu.bevel_depth, cu.bevel_resolution = "3D", max(0.0004, float(hu) * 0.005), 0
    mat_idx_by_lid = {}
    for item in solved_layers:
        if item["kind"] != "cards" or len(item["strands"]) == 0: continue
        lid = item["id"]
        if lid not in mat_idx_by_lid:
            gm = bpy.data.materials.new(f"_HC_Guide_{lid[:16]}")
            if on_alloc is not None: on_alloc("material", gm)
            if stage is not None and hasattr(stage, "track_id"): stage.track_id(gm)
            gm.use_nodes = True
            rgb = hex_to_linear_rgb(item["color_hex"])
            bsdf = next((n for n in gm.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is not None:
                bsdf.inputs["Base Color"].default_value = (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0)
                if "Emission Color" in bsdf.inputs: bsdf.inputs["Emission Color"].default_value = (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0)
                if "Emission Strength" in bsdf.inputs: bsdf.inputs["Emission Strength"].default_value = 0.35
            gm.diffuse_color = (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0)
            cu.materials.append(gm)
            mat_idx_by_lid[lid] = len(cu.materials) - 1
        mi, strands = mat_idx_by_lid[lid], item["strands"]
        step = max(1, len(strands) // 160)
        for pts in strands[::step]:
            if len(pts) < 2: continue
            lpts = _xform_pts(pts, world_to_local)
            sp = cu.splines.new("POLY")
            sp.points.add(len(lpts) - 1)
            sp.material_index = mi
            for k, co in enumerate(lpts):
                sp.points[k].co = (float(co[0]), float(co[1]), float(co[2]), 1.0)
    return cu


def build_guide_preview_obj(scene, parent_obj, solved_layers, *, stage=None, world_to_local=None, hu=0.24, on_alloc=None):
    """Build or update thin colored curve-guide child object under ``parent_obj``."""
    existing = next((c for c in parent_obj.children if c.get("angelo_hc_guides_preview")), None)
    cu = build_guide_curve_data(parent_obj.name, solved_layers, stage=stage, world_to_local=world_to_local, hu=hu, on_alloc=on_alloc)
    if existing is not None:
        old_data = existing.data
        existing.data = cu
        if old_data is not None and old_data.users == 0: bpy.data.curves.remove(old_data)
        return existing
    g_obj = bpy.data.objects.new(f"{parent_obj.name}_Guides", cu)
    if on_alloc is not None: on_alloc("object", g_obj)
    if stage is not None and hasattr(stage, "track_id"): stage.track_id(g_obj)
    g_obj.parent, g_obj["angelo_hc_guides_preview"] = parent_obj, True
    g_obj.hide_viewport = g_obj.hide_render = True
    if stage is not None and hasattr(stage, "add_object"): stage_new_obj(stage, g_obj, g_obj.name, None)
    else: scene.collection.objects.link(g_obj)
    return g_obj


def sync_accessories(scene, parent_obj, accessories, *, stage=None, world_to_local=None):
    """Create or replace anchored 3D ponytail tie bands & flower pins parented under ``parent_obj``."""
    for child in list(parent_obj.children):
        if child.get("angelo_hc_accessory"):
            old_m = child.data
            bpy.data.objects.remove(child, do_unlink=True)
            if old_m is not None and old_m.users == 0:
                bpy.data.meshes.remove(old_m)

    created = []
    for acc in accessories or ():
        me = bpy.data.meshes.new(f"{parent_obj.name}_{acc['name']}_Mesh")
        me.from_pydata(_xform_pts(acc["verts"], world_to_local).tolist(), [], acc["faces"])
        me.update()
        for p in me.polygons:
            p.use_smooth = True
        mat = build_accessory_material(f"{parent_obj.name}_{acc['name']}_Mat", acc["color_hex"], stage=stage)
        me.materials.append(mat)
        a_obj = bpy.data.objects.new(f"{parent_obj.name}_{acc['name']}", me)
        a_obj.parent = parent_obj
        a_obj["angelo_hc_accessory"] = True
        if stage is not None and hasattr(stage, "add_object"):
            stage.track_id(me)
            stage_new_obj(stage, a_obj, a_obj.name, None)
        else:
            scene.collection.objects.link(a_obj)
        created.append(a_obj)
    return created


def store_external_guides(hair_obj, guides, world_to_local=None):
    """Persist converted guide polylines in ``hair_obj`` local space so edits never lose converted grooms."""
    if guides is None or len(guides) == 0:
        return
    packed = []
    for g in guides:
        arr = _xform_pts(g, world_to_local)
        packed.append([[round(float(v), 4) for v in pt] for pt in arr])
    hair_obj["angelo_hc_external_guides"] = json.dumps(packed, separators=(",", ":"))


def load_external_guides(hair_obj):
    """Load persisted converted guides transformed into current world space."""
    raw = hair_obj.get("angelo_hc_external_guides") if hair_obj is not None else None
    if not raw:
        return None
    try:
        parsed = json.loads(str(raw))
    except Exception:
        return None
    mw = np.asarray(hair_obj.matrix_world, dtype=np.float64)
    return [_xform_pts(np.asarray(g, dtype=np.float64), mw) for g in parsed if len(g) >= 2]


def store_studio_meta(hair_obj, *, recipe, revision, head_name, chart, audit, atlas_meta, source_mode,
                      facing_axis="AUTO", source_object="", world_to_local=None):
    c_loc = _xform_pts(np.asarray(chart["origin"], dtype=np.float64)[None, :], world_to_local)[0]
    r_inv = world_to_local[:3, :3] if world_to_local is not None else np.eye(3, dtype=np.float64)
    meta = {
        "version": 1,
        "revision": int(revision),
        "head_object": str(head_name or ""),
        "source_mode": str(source_mode or "PRESET"),
        "source_object": str(source_object or ""),
        "facing_axis": str(facing_axis or "AUTO"),
        "cranial_center": [round(float(x), 5) for x in chart["origin"]],
        "cranial_center_local": [round(float(x), 5) for x in c_loc],
        "cranial_basis": {
            "right": [round(float(x), 5) for x in chart["right"]],
            "front": [round(float(x), 5) for x in chart["forward"]],
            "up": [round(float(x), 5) for x in chart["up"]],
        },
        "cranial_basis_local": {
            "right": [round(float(x), 5) for x in (r_inv @ chart["right"])],
            "front": [round(float(x), 5) for x in (r_inv @ chart["forward"])],
            "up": [round(float(x), 5) for x in (r_inv @ chart["up"])],
        },
        "hu": round(float(chart["hu"]), 5),
        "solid_legend": dict(audit.get("solid_legend") or {}),
        "alpha_cutoff": float(atlas_meta.get("alpha_cutoff", 0.36)),
        "audit": audit,
        "recipe": recipe,
    }
    hair_obj[HAIR_CARD_STUDIO_PROP] = json.dumps(meta, separators=(",", ":"))
    return meta


def read_studio_meta(hair_obj):
    raw = hair_obj.get(HAIR_CARD_STUDIO_PROP) if hair_obj is not None else None
    if not raw:
        raise RefusalError(f"Object '{getattr(hair_obj, 'name', '')}' is not a Hair Card Studio asset", code="VALIDATION")
    try:
        return json.loads(str(raw))
    except Exception as exc:
        raise RefusalError(f"Corrupted Hair Card Studio metadata on '{hair_obj.name}': {exc}", code="VALIDATION") from exc


def resolve_head_verts_tris(head_obj):
    if head_obj is not None and head_obj.type == "MESH" and head_obj.data is not None:
        vl = getattr(bpy.context, "view_layer", None)
        if vl is not None:
            try: vl.update()
            except Exception: pass
        src = head_obj
        if len(getattr(head_obj, "modifiers", ())) > 0 or getattr(head_obj.data, "shape_keys", None):
            try:
                ev = head_obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
                if ev is not None and ev.data is not None and len(ev.data.vertices) >= len(head_obj.data.vertices):
                    src = ev
            except Exception:
                pass
        hv, ht, _, _ = extract_world_triangles_and_colors(src, sample_colors=False)
        return hv, ht, head_obj.name
    cx, cy, cz, rx, ry, rz, n_lat, n_lon = 0.0, 0.0, 1.62, 0.085, 0.098, 0.115, 16, 28
    vs = [[cx, cy, cz + rz]] + [
        [cx + rx * math.sin(math.pi * i / n_lat) * math.cos(2.0 * math.pi * j / n_lon),
         cy + ry * math.sin(math.pi * i / n_lat) * math.sin(2.0 * math.pi * j / n_lon),
         cz + rz * math.cos(math.pi * i / n_lat)]
        for i in range(1, n_lat) for j in range(n_lon)
    ]
    vs.append([cx, cy, cz - rz])
    south = len(vs) - 1
    ts = [[0, 1 + j, 1 + (j + 1) % n_lon] for j in range(n_lon)]
    for i in range(n_lat - 2):
        r0, r1 = 1 + i * n_lon, 1 + (i + 1) * n_lon
        for j in range(n_lon):
            jn = (j + 1) % n_lon
            ts.append([r0 + j, r1 + j, r1 + jn])
            ts.append([r0 + j, r1 + jn, r0 + jn])
    lr = 1 + (n_lat - 2) * n_lon
    ts.extend([[lr + j, south, lr + (j + 1) % n_lon] for j in range(n_lon)])
    return np.asarray(vs, dtype=np.float64), np.asarray(ts, dtype=np.int32), ""


def _journal_idprop(obj, key, new_val, undo_journal):
    had = key in obj
    prev = obj.get(key)
    obj[key] = new_val
    def _rb(o=obj, k=key, h=had, p=prev):
        if h: o[k] = p
        elif k in o: del o[k]
    undo_journal.append(_rb)


def _snap_view(live_obj):
    gc = next((c for c in live_obj.children if c.get("angelo_hc_guides_preview")), None)
    m0 = live_obj.data.materials[0] if (live_obj.data and len(live_obj.data.materials) > 0) else None
    return (
        live_obj, str(live_obj.get(HAIR_CARD_MODE_PROP) or "TEXTURED"), live_obj.get("angelo_hc_textured_mat"),
        m0, bool(live_obj.hide_viewport), bool(live_obj.hide_render),
        gc, bool(gc.hide_viewport) if gc else True, bool(gc.hide_render) if gc else True,
    )


def _restore_view(snap):
    o, pm, pt, pm0, hv, hr, gc, gv, gr = snap
    if pt is not None: o["angelo_hc_textured_mat"] = pt
    o[HAIR_CARD_MODE_PROP], o.hide_viewport, o.hide_render = pm, hv, hr
    if pm0 is not None and o.data and len(o.data.materials) > 0: o.data.materials[0] = pm0
    if gc is not None: gc.hide_viewport, gc.hide_render = gv, gr


def hide_source_targets(src, scene=None):
    """Return ``src`` plus owned scene children when ``src`` is a tagged Hair Guide Cage root."""
    from .studios.hair_salon import guide_cage_tx as tx
    if src is None or (scene is not None and not tx.is_in_scene(src, scene)):
        raise RefusalError("Hair card source left the active scene", code="STALE_DEPENDENCY")
    targets = [src]
    if src.type == "EMPTY" and "angelo_hair_guide_cage_v1" in src:
        targets.extend(tx.owned_children_in_scene(src, scene))
    for obj in targets:
        if tx.is_linked_in_other_scene(obj, scene) or not getattr(obj, "is_editable", True):
            raise RefusalError(f"Cannot hide shared or read-only source '{obj.name}'. Set hide_source=False.", code="OWNERSHIP")
    return targets


def commit_v330_hair_card_effects(stage, live_scene, resolve_live, field_journal, undo_journal, keep_roots):
    """Apply journaled, rollback-safe Hair Card Studio custom properties, children & view-mode mutations."""
    for ent in (stage.extras.get("v330_hair_card_commits") or ()):
        kind = ent.get("kind")
        if kind == "hide_source":
            src = resolve_live(stage, live_scene, ent.get("target"))
            # New aliases are still private until program_commit links them after these hooks.
            scope = live_scene
            if str(ent["target"]).startswith("$"):
                from .stage_new_objects import new_objects
                if src in new_objects(stage):
                    scope = stage.scene
            for ob in hide_source_targets(src, scope):
                field_journal.extend(((ob, "hide_viewport", bool(ob.hide_viewport)), (ob, "hide_render", bool(ob.hide_render))))
                ob.hide_viewport = ob.hide_render = True
        elif kind == "edit_sync":
            live_obj = resolve_live(stage, live_scene, ent.get("target"))
            if live_obj is None:
                continue
            v_snap = _snap_view(live_obj)
            prev_tex_name, g_child = str(v_snap[2] or ""), v_snap[6]
            if ent.get("meta_json") is not None:
                _journal_idprop(live_obj, HAIR_CARD_STUDIO_PROP, ent["meta_json"], undo_journal)
            new_tex = ent.get("textured_mat_name")
            if new_tex:
                if prev_tex_name and prev_tex_name != new_tex:
                    old_m = bpy.data.materials.get(prev_tex_name)
                    if old_m is not None:
                        prev_fu = bool(old_m.use_fake_user)
                        old_m.use_fake_user = False
                        undo_journal.append(lambda m=old_m, pf=prev_fu: setattr(m, "use_fake_user", pf))
                _journal_idprop(live_obj, "angelo_hc_textured_mat", new_tex, undo_journal)
                tmat = bpy.data.materials.get(new_tex)
                if tmat is not None and tmat not in keep_roots:
                    keep_roots.append(tmat)
            new_cu = bpy.data.curves.get(ent["guide_curve_data_name"]) if ent.get("guide_curve_data_name") else ent.get("guide_curve_data")
            if new_cu is not None and g_child is not None:
                field_journal.append((g_child, "data", g_child.data))
                g_child.data = new_cu; keep_roots.append(new_cu)
            if ent.get("accessories") is not None:
                old_accs = [c for c in live_obj.children if c.get("angelo_hc_accessory")]
                new_objs, new_meshes, new_mats = [], [], []
                for idx_a, acc in enumerate(ent["accessories"]):
                    me = bpy.data.meshes.new(f"{live_obj.name}_{acc['name']}_Mesh")
                    v_list = acc["verts"].tolist() if hasattr(acc["verts"], "tolist") else acc["verts"]
                    me.from_pydata(v_list, [], acc["faces"]); me.update()
                    for p in me.polygons:
                        p.use_smooth = True
                    mat = build_accessory_material(f"{live_obj.name}_{acc['name']}_Mat", acc["color_hex"])
                    me.materials.append(mat); new_meshes.append(me); new_mats.append(mat)
                    if idx_a < len(old_accs):
                        ao = old_accs[idx_a]
                        field_journal.extend([(ao, "data", ao.data), (ao, "hide_viewport", bool(ao.hide_viewport)), (ao, "hide_render", bool(ao.hide_render))])
                        ao.data = me; ao.hide_viewport = False; ao.hide_render = False; keep_roots.append(me)
                    else:
                        ao = bpy.data.objects.new(f"{live_obj.name}_{acc['name']}", me)
                        ao.parent = live_obj; ao["angelo_hc_accessory"] = True
                        live_scene.collection.objects.link(ao); keep_roots.append(ao); new_objs.append(ao)
                for oa in old_accs[len(ent["accessories"]):]:
                    field_journal.extend([(oa, "hide_viewport", bool(oa.hide_viewport)), (oa, "hide_render", bool(oa.hide_render))])
                    oa.hide_viewport = True; oa.hide_render = True
                def _rb_accs(objs=new_objs, meshes=new_meshes, mats=new_mats):
                    for ao in objs:
                        if ao.name in bpy.data.objects: bpy.data.objects.remove(ao, do_unlink=True)
                    for m in meshes:
                        if m.name in bpy.data.meshes and m.users == 0: bpy.data.meshes.remove(m)
                    for mt in mats:
                        if mt.name in bpy.data.materials and mt.users == 0: bpy.data.materials.remove(mt)
                undo_journal.append(_rb_accs)
            if ent.get("display_mode"):
                set_hair_card_display_mode(live_obj, ent["display_mode"])
                undo_journal.append(lambda s=v_snap: _restore_view(s))
        elif kind == "view_mode":
            live_obj = resolve_live(stage, live_scene, ent.get("target"))
            if live_obj is None:
                continue
            v_snap = _snap_view(live_obj)
            set_hair_card_display_mode(live_obj, ent.get("mode", "TEXTURED"))
            for mat in (
                live_obj.data.materials[0] if (live_obj.data and len(live_obj.data.materials) > 0) else None,
                bpy.data.materials.get(str(live_obj.get("angelo_hc_textured_mat") or "")),
            ):
                if mat is not None and mat not in keep_roots:
                    keep_roots.append(mat)
            undo_journal.append(lambda s=v_snap: _restore_view(s))


def publish_v330_hair_card_renders(stage, live_scene, resolve_live, disk_journal):
    """Render deferred Hair Card Studio diagnostic triptychs AFTER ``verify_live`` (with atomic disk rollback)."""
    renders = stage.extras.get("v330_hair_card_renders") or ()
    for job in renders:
        live_obj = resolve_live(stage, live_scene, job.get("target"))
        if live_obj is None:
            continue
        out_p = Path(job["output_path"])
        prev_bytes = out_p.read_bytes() if out_p.exists() else None
        render_hair_card_triptych(
            live_scene, live_obj,
            cameras=job["cameras"], focus=job["focus"], lighting=job["lighting"],
            output_path=str(out_p), width=job["width"], height=job["height"],
        )
        disk_journal.append(lambda p=out_p, data=prev_bytes: p.write_bytes(data) if data is not None else p.unlink(missing_ok=True))
