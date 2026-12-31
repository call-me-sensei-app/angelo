# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive Blender 5.3 Geometry Nodes Finished View for Tailored Garments.

Uses ``GeometryNodeMergePoints`` (Selection + Merge ID) for exact authorized seam welding,
outward Solidify thickness, GN ``GeometryNodeSetMaterial`` for multi-panel lining/rim accuracy,
real deterministic ``ShaderNodeTexNoise`` handmade micro-relief, ply-ridge relief, and refine suspend/rebuild.
"""

import json

from .finished_view_seams import (  # noqa: F401
    FV_ATTR_SPECS,
    FV_OWNED_ATTRS,
    _compute_authorized_seam_merge_classes,
    _evaluated_world_coords_unmodified,
    _extract_excluded_seam_pairs,
    preflight_finished_view_ownership,
    read_fv_meta,
    restore_fv_attrs,
    snapshot_fv_attrs,
    solidify_ownership_sig,
)
from .spec import (
    ATTR_FV_MERGE_ID,
    ATTR_FV_MERGE_SEL,
    ATTR_FV_MERGE_TOL,
    ATTR_FV_PLIES,
    ATTR_FV_SEAM_GROOVE,
    ATTR_FV_STITCH_DENT,
    FINISHED_VIEW_MAT_MOD_NAME,
    FINISHED_VIEW_META_PROP,
    FINISHED_VIEW_MOD_NAME,
    FINISHED_VIEW_NG_PREFIX,
    FINISHED_VIEW_SOLIDIFY_NAME,
    FV_RIM_VG,
    FV_SHELL_VG,
    MAX_FV_GROOVE_MM,
    MAX_FV_PIPING_MM,
    MAX_FV_PLIES,
    MAX_FV_THICKNESS_MM,
    PENDING_FINISHED_VIEW_PROP,
)


def _write_mesh_attr(mesh, name, data_type, values):
    attr = mesh.attributes.get(name)
    if attr is not None and (attr.data_type != data_type or attr.domain != "POINT"):
        mesh.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.attributes.new(name=name, type=data_type, domain="POINT")
    attr.data.foreach_set("value", values)


from .finished_view_gn import (  # noqa: E402, F401
    build_finished_view_gn_tree as _build_finished_view_gn_tree,
    build_fv_material_gn_tree as _build_fv_material_gn_tree,
)


def _capture_solidify_state(sol):
    if sol is None:
        return None
    return {
        "thickness": float(sol.thickness), "offset": float(sol.offset),
        "use_even_offset": bool(sol.use_even_offset), "use_rim": bool(sol.use_rim),
        "material_offset": int(sol.material_offset), "material_offset_rim": int(sol.material_offset_rim),
        "vertex_group": str(sol.vertex_group), "invert_vertex_group": bool(sol.invert_vertex_group),
        "thickness_vertex_group": float(sol.thickness_vertex_group),
        "shell_vertex_group": str(getattr(sol, "shell_vertex_group", "")),
        "rim_vertex_group": str(getattr(sol, "rim_vertex_group", "")),
    }


def _restore_solidify_state(obj, prev_state):
    sol = obj.modifiers.get(FINISHED_VIEW_SOLIDIFY_NAME)
    if prev_state is None:
        if sol is not None:
            obj.modifiers.remove(sol)
        return
    if sol is None:
        sol = obj.modifiers.new(FINISHED_VIEW_SOLIDIFY_NAME, "SOLIDIFY")
    for k, v in prev_state.items():
        if hasattr(sol, k):
            setattr(sol, k, v)


def _attach_finished_view_modifiers(obj, cfg, *, undo_journal=None):
    import bpy

    thick_mm = max(0.0, float(cfg.get("thickness_mm", 2.0))) * max(1, int(cfg.get("plies", 1)))
    preflight_finished_view_ownership(obj, check_attrs=False)

    prev_mod = obj.modifiers.get(FINISHED_VIEW_MOD_NAME)
    prev_ng = prev_mod.node_group if (prev_mod is not None and prev_mod.type == "NODES") else None
    prev_ng_owned = bool(prev_ng is not None and prev_ng.get("angelo_finished_view_gn"))
    prev_mat_mod = obj.modifiers.get(FINISHED_VIEW_MAT_MOD_NAME)
    prev_mat_ng = prev_mat_mod.node_group if (prev_mat_mod is not None and prev_mat_mod.type == "NODES") else None
    prev_sol_state = _capture_solidify_state(obj.modifiers.get(FINISHED_VIEW_SOLIDIFY_NAME))
    prev_mat_len = len(obj.data.materials)
    prev_meta_raw = obj.data[FINISHED_VIEW_META_PROP] if FINISHED_VIEW_META_PROP in obj.data else None
    prev_meta_dict = read_fv_meta(obj.data)
    prev_appended = list(prev_meta_dict.get("appended_material_names") or ())

    try:
        sc = obj.matrix_world.to_scale()
        obj_scale = (abs(float(sc.x)), abs(float(sc.y)), abs(float(sc.z)))
    except Exception:
        obj_scale = (1.0, 1.0, 1.0)

    ng = _build_finished_view_gn_tree(
        f"{FINISHED_VIEW_NG_PREFIX}_{obj.name}",
        smoothness=int(cfg.get("smoothness", 1)),
        seam_groove_mm=float(cfg.get("seam_groove_mm", 0.8)) if cfg.get("seam_lines", True) else 0.0,
        stitch_dents=float(cfg.get("stitch_dents", 0.5)),
        handmade=float(cfg.get("handmade", 0.0)),
        piping_mm=float(cfg.get("piping_mm", 0.0)),
        thickness_mm=float(cfg.get("thickness_mm", 2.0)),
        closure_tol_m=float(cfg.get("closure_tol_m", 0.015)),
        obj_scale=obj_scale,
    )
    created_mat_ng = [None]

    prev_vgs_existed = {vg_n: (vg_n in obj.vertex_groups) for vg_n in (FV_SHELL_VG, FV_RIM_VG)}
    owned_vgs = list(prev_meta_dict.get("owned_vgs") or ())
    appended_mats = list(prev_appended)

    def _rb(t=obj, old_ng=prev_ng, c_ng=ng, old_mng=prev_mat_ng, c_mng=created_mat_ng,
            old_sol=prev_sol_state, old_mlen=prev_mat_len, old_meta=prev_meta_raw, old_vgs=prev_vgs_existed):
        m = t.modifiers.get(FINISHED_VIEW_MOD_NAME)
        if old_ng is not None:
            (m or t.modifiers.new(FINISHED_VIEW_MOD_NAME, "NODES")).node_group = old_ng
        elif m is not None:
            t.modifiers.remove(m)
        _restore_solidify_state(t, old_sol)
        mm = t.modifiers.get(FINISHED_VIEW_MAT_MOD_NAME)
        if old_mng is not None:
            (mm or t.modifiers.new(FINISHED_VIEW_MAT_MOD_NAME, "NODES")).node_group = old_mng
        elif mm is not None:
            t.modifiers.remove(mm)
        for vg_n, had_v in old_vgs.items():
            if not had_v and vg_n in t.vertex_groups:
                t.vertex_groups.remove(t.vertex_groups[vg_n])
        while len(t.data.materials) > old_mlen:
            t.data.materials.pop()
        if old_meta is None:
            if FINISHED_VIEW_META_PROP in t.data:
                del t.data[FINISHED_VIEW_META_PROP]
        else:
            t.data[FINISHED_VIEW_META_PROP] = old_meta
        for g in (c_ng, c_mng[0]):
            if g is not None and g.users == 0:
                bpy.data.node_groups.remove(g)

    if undo_journal is not None:
        undo_journal.append(_rb)
    try:
        mod = obj.modifiers.get(FINISHED_VIEW_MOD_NAME) or obj.modifiers.new(FINISHED_VIEW_MOD_NAME, "NODES")
        mod.node_group = ng
        sol = obj.modifiers.get(FINISHED_VIEW_SOLIDIFY_NAME)
        lmat, emat = None, None
        if thick_mm > 0.05:
            if sol is None:
                sol = obj.modifiers.new(FINISHED_VIEW_SOLIDIFY_NAME, "SOLIDIFY")
            # Reset ALL owned Solidify properties on every update; outward offset=+1.0 avoids poking into avatar!
            sol.thickness = thick_mm * 0.001
            sol.offset = 1.0
            sol.use_even_offset = True
            sol.use_rim = True
            sol.material_offset = 0
            sol.material_offset_rim = 0
            sol.vertex_group = ""
            sol.invert_vertex_group = False
            sol.thickness_vertex_group = 0.0
            sol.shell_vertex_group = ""
            sol.rim_vertex_group = ""

            lining_name = str(cfg.get("lining_material") or "").strip()
            edge_name = str(cfg.get("edge_material") or "").strip()
            facing_vg = str(cfg.get("facing_group") or "").strip()
            if lining_name:
                lmat = bpy.data.materials.get(lining_name)
                if lmat is not None and lmat.name not in [m.name for m in obj.data.materials if m is not None]:
                    obj.data.materials.append(lmat)
                    if lmat.name not in appended_mats:
                        appended_mats.append(lmat.name)
            if edge_name:
                emat = bpy.data.materials.get(edge_name)
                if emat is not None and emat.name not in [m.name for m in obj.data.materials if m is not None]:
                    obj.data.materials.append(emat)
                    if emat.name not in appended_mats:
                        appended_mats.append(emat.name)
            if lmat is not None or emat is not None:
                if FV_SHELL_VG not in obj.vertex_groups:
                    obj.vertex_groups.new(name=FV_SHELL_VG)
                if FV_SHELL_VG not in owned_vgs:
                    owned_vgs.append(FV_SHELL_VG)
                sol.shell_vertex_group = FV_SHELL_VG
            if facing_vg and facing_vg in obj.vertex_groups:
                sol.vertex_group = facing_vg
                sol.invert_vertex_group = True
                sol.thickness_vertex_group = 0.95
        elif sol is not None:
            obj.modifiers.remove(sol)
            sol = None

        mat_mod = obj.modifiers.get(FINISHED_VIEW_MAT_MOD_NAME)
        if lmat is not None or emat is not None:
            m_ng = _build_fv_material_gn_tree(f"{FINISHED_VIEW_NG_PREFIX}_Mat_{obj.name}", lining_mat=lmat, edge_mat=emat)
            created_mat_ng[0] = m_ng
            if mat_mod is None:
                mat_mod = obj.modifiers.new(FINISHED_VIEW_MAT_MOD_NAME, "NODES")
            mat_mod.node_group = m_ng
        elif mat_mod is not None:
            obj.modifiers.remove(mat_mod)
            mat_mod = None

        meta_out = dict(cfg)
        meta_out["owned_gn_mod"] = FINISHED_VIEW_MOD_NAME
        meta_out["owned_solidify_mod"] = (FINISHED_VIEW_SOLIDIFY_NAME if sol is not None else "")
        meta_out["owned_mat_mod"] = (FINISHED_VIEW_MAT_MOD_NAME if mat_mod is not None else "")
        meta_out["owned_solidify_sig"] = solidify_ownership_sig(sol)
        meta_out["owned_attrs"] = list(FV_OWNED_ATTRS)
        meta_out["owned_vgs"] = list(owned_vgs)
        meta_out["appended_material_names"] = appended_mats
        obj.data[FINISHED_VIEW_META_PROP] = json.dumps(meta_out, sort_keys=True)
    except Exception:
        for vg_n, had_v in prev_vgs_existed.items():
            if not had_v and vg_n in obj.vertex_groups:
                obj.vertex_groups.remove(obj.vertex_groups[vg_n])
        if undo_journal is None:
            _rb()
        raise
    if undo_journal is None:
        for old_g, new_g in ((prev_ng, ng), (prev_mat_ng, created_mat_ng[0])):
            if old_g is not None and old_g is not new_g and bool(old_g.get("angelo_finished_view_gn")) and old_g.users == 0:
                bpy.data.node_groups.remove(old_g)
    return mod, ng, sol


def build_finished_view(
    obj, *, smoothness=1, thickness_mm=2.0, plies=1, seam_lines=True, seam_groove_mm=0.8,
    stitch_dents=0.5, handmade=0.0, piping_mm=0.0, lining_material="", facing_group="",
    edge_material="", closure_tol_m=0.015, track_id=None, depsgraph=None,
):
    """Install/update non-destructive live Finished View on ``obj`` (zero frame handlers, staged-safe)."""
    if obj is None or obj.type != "MESH" or obj.data is None or not obj.data.vertices:
        raise ValueError("FINISHED_VIEW_BUILD requires a valid MESH garment object")
    mesh = obj.data
    eff_thick_mm = round(max(0.0, min(MAX_FV_THICKNESS_MM, float(thickness_mm))), 3)
    eff_plies = max(1, min(MAX_FV_PLIES, int(plies)))
    want_sol = (eff_thick_mm * eff_plies) > 0.05
    preflight_finished_view_ownership(obj, check_attrs=True)

    eff_tol = max(1e-5, float(closure_tol_m))
    classes = _compute_authorized_seam_merge_classes(obj, closure_tol_m=eff_tol, depsgraph=depsgraph, base_plies=eff_plies)
    attr_snap = snapshot_fv_attrs(mesh)
    try:
        _write_mesh_attr(mesh, ATTR_FV_MERGE_ID, "INT", classes["merge_id"].tolist())
        _write_mesh_attr(mesh, ATTR_FV_MERGE_SEL, "BOOLEAN", classes["merge_sel"].tolist())
        _write_mesh_attr(mesh, ATTR_FV_MERGE_TOL, "FLOAT", classes["merge_tol"].tolist())
        _write_mesh_attr(mesh, ATTR_FV_SEAM_GROOVE, "FLOAT", classes["groove_w"].tolist())
        _write_mesh_attr(mesh, ATTR_FV_STITCH_DENT, "FLOAT", classes["dent_w"].tolist())
        _write_mesh_attr(mesh, ATTR_FV_PLIES, "FLOAT", classes["plies_w"].tolist())

        cfg = {
            "version": 3, "smoothness": max(0, min(3, int(smoothness))),
            "thickness_mm": eff_thick_mm, "plies": eff_plies, "seam_lines": bool(seam_lines),
            "seam_groove_mm": round(max(0.0, min(MAX_FV_GROOVE_MM, float(seam_groove_mm))), 3),
            "stitch_dents": round(max(0.0, min(1.0, float(stitch_dents))), 3),
            "handmade": round(max(0.0, min(1.0, float(handmade))), 3),
            "piping_mm": round(max(0.0, min(MAX_FV_PIPING_MM, float(piping_mm))), 3),
            "lining_material": str(lining_material or ""), "facing_group": str(facing_group or ""),
            "edge_material": str(edge_material or ""), "closure_tol_m": round(eff_tol, 6),
            "closed_seam_pairs": int(classes["closed_pairs"]), "open_seam_pairs": int(classes["open_pairs"]),
            "merged_classes": int(classes["merged_classes"]),
            "owned_gn_mod": FINISHED_VIEW_MOD_NAME,
            "owned_solidify_mod": (FINISHED_VIEW_SOLIDIFY_NAME if want_sol else ""),
            "owned_attrs": list(FV_OWNED_ATTRS),
        }
        if track_id is not None:
            prev_meta = read_fv_meta(mesh)
            staged_meta = dict(cfg)
            staged_meta["owned_solidify_mod"] = str(prev_meta.get("owned_solidify_mod") or "")
            staged_meta["owned_solidify_sig"] = prev_meta.get("owned_solidify_sig")
            staged_meta["owned_vgs"] = list(prev_meta.get("owned_vgs") or ())
            mesh[FINISHED_VIEW_META_PROP] = json.dumps(staged_meta, sort_keys=True)
            mesh[PENDING_FINISHED_VIEW_PROP] = json.dumps(cfg, sort_keys=True)
        else:
            _attach_finished_view_modifiers(obj, cfg)
    except Exception:
        restore_fv_attrs(mesh, attr_snap)
        if PENDING_FINISHED_VIEW_PROP in mesh:
            del mesh[PENDING_FINISHED_VIEW_PROP]
        raise
    return {"object": obj.name, "finished_view_active": True, "modifier_name": FINISHED_VIEW_MOD_NAME, "deferred_to_commit": bool(track_id is not None), **cfg}


def install_pending_finished_view_modifiers(live_scene, undo_journal=None, target_objects=None):
    installed = 0
    objs = target_objects if target_objects is not None else (live_scene.objects if live_scene is not None else ())
    for obj in objs:
        if getattr(obj, "type", None) != "MESH" or obj.data is None or PENDING_FINISHED_VIEW_PROP not in obj.data:
            continue
        raw = obj.data[PENDING_FINISHED_VIEW_PROP]
        del obj.data[PENDING_FINISHED_VIEW_PROP]
        _attach_finished_view_modifiers(obj, json.loads(str(raw)), undo_journal=undo_journal)
        installed += 1
    return installed


def remove_finished_view(obj):
    """Losslessly remove ONLY strictly verified Angelo-owned Finished View modifiers, attributes, VGs & appended slots."""
    import bpy

    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("FINISHED_VIEW_REMOVE requires a valid MESH object")
    meta = read_fv_meta(obj.data)
    removed_mods = []
    for m_name in (FINISHED_VIEW_MAT_MOD_NAME, FINISHED_VIEW_MOD_NAME):
        m_gn = obj.modifiers.get(m_name)
        if m_gn is not None and m_gn.type == "NODES":
            ng = m_gn.node_group
            if ng is not None and bool(ng.get("angelo_finished_view_gn")):
                obj.modifiers.remove(m_gn)
                removed_mods.append(m_name)
                if ng.users == 0:
                    bpy.data.node_groups.remove(ng)
    m_sol = obj.modifiers.get(FINISHED_VIEW_SOLIDIFY_NAME)
    sig_exp, sig_cur = meta.get("owned_solidify_sig"), solidify_ownership_sig(m_sol)
    sig_ok = (sig_exp is not None) and (sig_cur == sig_exp or (sig_cur is not None and sig_cur[:9] == sig_exp))
    if m_sol is not None and m_sol.type == "SOLIDIFY" and meta.get("owned_solidify_mod") == FINISHED_VIEW_SOLIDIFY_NAME and sig_ok:
        obj.modifiers.remove(m_sol)
        removed_mods.append(FINISHED_VIEW_SOLIDIFY_NAME)
    owned_vgs = set(meta.get("owned_vgs") or ())
    for vg_n in (FV_SHELL_VG, FV_RIM_VG):
        if vg_n not in owned_vgs:
            continue
        vg = obj.vertex_groups.get(vg_n)
        if vg is not None:
            obj.vertex_groups.remove(vg)
    appended = set(meta.get("appended_material_names") or ())
    if appended and len(obj.data.materials) > 0:
        used_idx = {int(p.material_index) for p in obj.data.polygons}
        for idx in range(len(obj.data.materials) - 1, -1, -1):
            m = obj.data.materials[idx]
            if m is not None and m.name in appended and idx not in used_idx:
                obj.data.materials.pop(index=idx)
    owned_attrs = set(meta.get("owned_attrs") or ())
    for aname, exp_dom, exp_dt in FV_ATTR_SPECS:
        if aname not in owned_attrs:
            continue
        a = obj.data.attributes.get(aname)
        if a is not None and str(a.domain) == exp_dom and str(a.data_type) == exp_dt:
            obj.data.attributes.remove(a)
    for pname in (FINISHED_VIEW_META_PROP, PENDING_FINISHED_VIEW_PROP):
        if pname in obj.data:
            del obj.data[pname]
    return {"object": obj.name, "removed_modifiers": removed_mods, "finished_view_active": False}


def suspend_finished_view_for_refine(obj):
    """If ``obj`` has Angelo-owned Finished View active, cleanly remove it and return its saved config for rebuild."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return None
    meta = read_fv_meta(obj.data)
    has_owned = any(m.name in (FINISHED_VIEW_MOD_NAME, FINISHED_VIEW_SOLIDIFY_NAME, FINISHED_VIEW_MAT_MOD_NAME) for m in obj.modifiers)
    if not meta and not has_owned:
        return None
    try:
        preflight_finished_view_ownership(obj, check_attrs=False)
    except ValueError:
        return None
    saved = dict(meta) if meta else {}
    remove_finished_view(obj)
    return saved if saved else None


def rebuild_finished_view_after_refine(obj, saved_cfg, *, depsgraph=None):
    """Rebuild Angelo-owned Finished View cleanly on a newly subdivided garment mesh."""
    if not saved_cfg or obj is None or obj.type != "MESH" or obj.data is None:
        return None
    return build_finished_view(
        obj,
        smoothness=int(saved_cfg.get("smoothness", 1)),
        thickness_mm=float(saved_cfg.get("thickness_mm", 2.0)),
        plies=int(saved_cfg.get("plies", 1)),
        seam_lines=bool(saved_cfg.get("seam_lines", True)),
        seam_groove_mm=float(saved_cfg.get("seam_groove_mm", 0.8)),
        stitch_dents=float(saved_cfg.get("stitch_dents", 0.5)),
        handmade=float(saved_cfg.get("handmade", 0.0)),
        piping_mm=float(saved_cfg.get("piping_mm", 0.0)),
        lining_material=str(saved_cfg.get("lining_material") or ""),
        facing_group=str(saved_cfg.get("facing_group") or ""),
        edge_material=str(saved_cfg.get("edge_material") or ""),
        closure_tol_m=float(saved_cfg.get("closure_tol_m", 0.015)),
        depsgraph=depsgraph,
    )


def inspect_finished_view(obj, *, depsgraph=None, evaluate=True):
    """Read-only inspection of live Finished View modifier presence, attributes & evaluated mesh counts."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return {"finished_view_active": False, "object": getattr(obj, "name", "")}
    meta = read_fv_meta(obj.data)
    mod_names = [m.name for m in obj.modifiers]
    has_gn = FINISHED_VIEW_MOD_NAME in mod_names
    has_sol = FINISHED_VIEW_SOLIDIFY_NAME in mod_names
    has_mat = FINISHED_VIEW_MAT_MOD_NAME in mod_names
    attrs = [a.name for a in obj.data.attributes if a.name.startswith("angelo_fv_")]
    pending = PENDING_FINISHED_VIEW_PROP in obj.data
    out = {
        "object": obj.name,
        "finished_view_active": bool(has_gn or pending),
        "has_gn_modifier": has_gn,
        "has_solidify_modifier": has_sol,
        "has_material_modifier": has_mat,
        "pending_commit": pending,
        "modifier_index": mod_names.index(FINISHED_VIEW_MOD_NAME) if has_gn else -1,
        "attributes_present": attrs,
        "base_verts": len(obj.data.vertices),
        "base_faces": len(obj.data.polygons),
        "config": meta,
    }
    if evaluate and has_gn:
        try:
            import bpy
            dg = depsgraph or (bpy.context.evaluated_depsgraph_get() if hasattr(bpy.context, "evaluated_depsgraph_get") else None)
            if dg is not None:
                ev = obj.evaluated_get(dg)
                me = ev.to_mesh()
                try:
                    out["evaluated_verts"] = len(me.vertices)
                    out["evaluated_faces"] = len(me.polygons)
                finally:
                    ev.to_mesh_clear()
        except Exception:
            pass
    return out
