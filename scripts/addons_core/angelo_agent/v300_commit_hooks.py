# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post-commit hooks for Angelo v2.7.0 + v3.0.0 staged operations (strict PREVIEW isolation + Undo)."""

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from .v300_commit_helpers import (  # noqa: F401  Re-exported for callers and tests.
    _collect_deep_exr_written,
    _live,
    _planned_deep_exr_files,
    _record_receipt,
    _record_remove_objects,
    _safe_receipt,
    apply_pipeline_hooks,
)
from .v300_path_guard import require_write_path
from . import mesh_buffers


def apply(stage, live_scene, _source_map=None, undo_journal=None, commit_receipts=None, *, deferred_renders=None):
    """Apply all queued live post-commit effects for v2.7.0 + v3.0.0 operations and collect live receipts."""
    ex = stage.extras
    originals = getattr(stage, "originals", {})
    aliases = getattr(stage.context, "aliases", {})
    receipts = commit_receipts if isinstance(commit_receipts, dict) else {}

    # 0. Multi-physics coupled sim live sync (cloth/soft meshes, strand curves, rigid transforms/keyframes)
    for item in ex.get("v300_multiphysics_commits") or ():
        for rec in item.get("rigids", ()):
            h, new_loc, traj, bake_kf = rec[:4]
            base_loc = rec[4] if len(rec) > 4 else None
            live = _live(originals, aliases, live_scene, h)
            if live is not None:
                old_loc = tuple(live.location)
                orig_loc = tuple(base_loc) if base_loc is not None else old_loc
                had_ad = live.animation_data is not None
                old_act_name = live.animation_data.action.name if (had_ad and live.animation_data.action) else None
                if bake_kf and traj:
                    for k, delta in enumerate(traj, start=1):
                        live.location = (orig_loc[0] + delta[0], orig_loc[1] + delta[1], orig_loc[2] + delta[2])
                        live.keyframe_insert("location", frame=k)
                live.location = new_loc
                new_act_name = live.animation_data.action.name if (live.animation_data and live.animation_data.action) else None
                if undo_journal is not None:
                    oname = live.name
                    def _rb_rl(nm=oname, ol=old_loc, had=had_ad, oan=old_act_name, nan=new_act_name):
                        o = bpy.data.objects.get(nm)
                        if o is not None:
                            if not had:
                                o.animation_data_clear()
                            elif o.animation_data is not None:
                                o.animation_data.action = bpy.data.actions.get(oan) if oan else None
                            o.location = ol
                        if nan and nan != oan:
                            na = bpy.data.actions.get(nan)
                            if na is not None and na.users == 0:
                                bpy.data.actions.remove(na)
                    undo_journal.append(_rb_rl)
        for rec in item.get("cloths", ()):
            h, arr = rec[0], rec[1]
            torn_edge_idx = rec[2] if len(rec) > 2 else ()
            live = _live(originals, aliases, live_scene, h)
            if live is not None and live.type == "MESH" and len(live.data.vertices) * 3 == len(arr):
                import numpy as _np
                old_arr = _np.empty(len(arr), dtype=_np.float32)
                mesh_buffers.read_positions(live.data, old_arr)
                old_polys = [tuple(p.vertices) for p in live.data.polygons] if torn_edge_idx else None
                mesh_buffers.write_positions(live.data, arr)
                live.data.update()
                if torn_edge_idx:
                    from .multiphysics_ops import apply_torn_edges_to_mesh
                    apply_torn_edges_to_mesh(live, torn_edge_idx)
                if undo_journal is not None:
                    oname = live.name
                    def _rb_cm(nm=oname, oa=old_arr, opol=old_polys):
                        o = bpy.data.objects.get(nm)
                        if o is None or o.data is None:
                            return
                        if len(o.data.vertices) * 3 == len(oa):
                            mesh_buffers.write_positions(o.data, oa)
                            o.data.update()
                        elif opol is not None:
                            o.data.clear_geometry()
                            o.data.from_pydata(oa.reshape(-1, 3).tolist(), [], opol)
                            o.data.update()
                    undo_journal.append(_rb_cm)
        for h, pts_pairs in item.get("strands", ()):
            live = _live(originals, aliases, live_scene, h)
            if live is not None and live.type == "CURVE":
                old_pts = []
                for idx_s, new_pts in pts_pairs:
                    if 0 <= idx_s < len(live.data.splines):
                        sp = live.data.splines[idx_s]
                        old_pts.append((idx_s, [tuple(pt.co) for pt in sp.points]))
                        for pt, co in zip(sp.points, new_pts):
                            pt.co = co
                if undo_journal is not None:
                    oname = live.name
                    def _rb_st(nm=oname, op=old_pts):
                        o = bpy.data.objects.get(nm)
                        if o is not None and o.data is not None:
                            for idx_s, old_p in op:
                                if 0 <= idx_s < len(o.data.splines):
                                    for pt, co in zip(o.data.splines[idx_s].points, old_p):
                                        pt.co = co
                    undo_journal.append(_rb_st)
        _record_receipt(receipts, "v300_multiphysics_commits", {
            "rigids": len(item.get("rigids", ())),
            "cloths": len(item.get("cloths", ())),
            "strands": len(item.get("strands", ())),
        })

    # 1. Custom ID property syncs (neural deformer weights, sculpt layers, inc undo)
    for target_h, prop_name, raw_val in ex.get("v300_prop_syncs") or ():
        live = _live(originals, aliases, live_scene, target_h)
        if live is not None:
            had, prev = prop_name in live, live.get(prop_name)
            live[prop_name] = raw_val
            _record_receipt(receipts, "v300_prop_syncs", {"object": live.name, "property": prop_name})
            if undo_journal is not None:
                oname = live.name
                def _rb_p(nm=oname, pn=prop_name, h=had, old=prev):
                    o = bpy.data.objects.get(nm)
                    if o is not None:
                        if h:
                            o[pn] = old
                        else:
                            o.pop(pn, None)
                undo_journal.append(_rb_p)

    # 2. Queued safe file writes (supports both text UTF-8 and binary .onnx/.vdb/.exr payloads!)
    for fp_str, content in ex.get("v300_file_writes") or ():
        fp = require_write_path(fp_str)
        existed = fp.is_file()
        prev_bytes = fp.read_bytes() if existed else b""
        fp.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, (bytes, bytearray)):
            fp.write_bytes(content)
            n_bytes = len(content)
        else:
            raw_txt = str(content)
            fp.write_text(raw_txt, encoding="utf-8")
            n_bytes = len(raw_txt.encode("utf-8"))
        _record_receipt(receipts, "v300_file_writes", {"path": str(fp), "bytes": n_bytes})
        if undo_journal is not None:
            def _rb_fw(path=fp, had=existed, old=prev_bytes):
                if had:
                    path.write_bytes(old)
                elif path.is_file():
                    path.unlink()
            undo_journal.append(_rb_fw)

    # 2b. Queued safe image PNG exports (never writes files during PREVIEW)
    for rec in ex.get("v300_image_saves") or ():
        img_name, fp_str = rec[0], rec[1]
        arr_opt = rec[2] if len(rec) > 2 else None
        im = bpy.data.images.get(img_name)
        temp_im = False
        if im is None and arr_opt is not None:
            h_px, w_px = int(arr_opt.shape[0]), int(arr_opt.shape[1])
            im = bpy.data.images.new("__Angelo_TmpExport", width=w_px, height=h_px, alpha=True)
            im.pixels.foreach_set(arr_opt.ravel())
            temp_im = True
        if im is None:
            continue
        fp = require_write_path(fp_str)
        existed = fp.is_file()
        prev_bytes = fp.read_bytes() if existed else b""
        try:
            fp.parent.mkdir(parents=True, exist_ok=True)
            im.filepath_raw = str(fp)
            im.file_format = "PNG"
            im.save()
        finally:
            if temp_im and im.name in bpy.data.images:
                bpy.data.images.remove(im)
        _record_receipt(receipts, "v300_image_saves", {"image": img_name, "path": str(fp)})
        if undo_journal is not None:
            def _rb_is(path=fp, had=existed, old=prev_bytes):
                if had:
                    path.write_bytes(old)
                elif path.is_file():
                    path.unlink()
            undo_journal.append(_rb_is)

    # 3. Hair / fur / feather groom curve materialization
    if ex.get("v300_groom_builds"):
        from .groom_rig_ops import materialize_groom_curve
        for item in ex["v300_groom_builds"]:
            before_ngs = set(bpy.data.node_groups)
            obj_g = materialize_groom_curve(
                live_scene, item["name"], item["splines"], bevel_r=item["bevel_r"],
                child_multiplier=item.get("child_multiplier", 1),
                brush_cfg=item.get("brush_cfg"), seed=item.get("seed", 19),
            )
            _record_remove_objects(undo_journal, [obj_g], extra_node_groups=[g for g in bpy.data.node_groups if g not in before_ngs])
            _record_receipt(receipts, "v300_groom_builds", {"object": obj_g.name if obj_g is not None else item["name"]})

    # 3b. Mesh-to-Hair Groom materialization (native Hair Curves, Hair Cards, or Poly Curves)
    if ex.get("v300_mesh_hair_builds"):
        from .mesh_to_hair_ops import materialize_mesh_to_hair
        for item in ex["v300_mesh_hair_builds"]:
            alloc_objs, alloc_mats, alloc_ngs = [], [], []
            if undo_journal is not None:
                # Register incremental rollback BEFORE first datablock allocation so mid-build failure cleans up!
                def _rb_m2h(objs=alloc_objs, mats=alloc_mats, ngs=alloc_ngs):
                    for o in reversed(objs):
                        if o is not None and o.name in bpy.data.objects:
                            data = o.data
                            bpy.data.objects.remove(o, do_unlink=True)
                            if data is not None and data.users == 0:
                                for col in (bpy.data.meshes, bpy.data.curves, bpy.data.hair_curves):
                                    if data.name in col:
                                        col.remove(data)
                                        break
                    for m in reversed(mats):
                        if m is not None and m.name in bpy.data.materials and m.users == 0:
                            bpy.data.materials.remove(m)
                    for g in reversed(ngs):
                        if g is not None and g.name in bpy.data.node_groups and g.users == 0:
                            bpy.data.node_groups.remove(g)
                undo_journal.append(_rb_m2h)
            def _on_alloc(kind, block, _ao=alloc_objs, _am=alloc_mats, _ag=alloc_ngs):
                if block is None:
                    return
                if kind == "object" and block not in _ao:
                    _ao.append(block)
                elif kind == "material" and block not in _am:
                    _am.append(block)
                elif kind == "node_group" and block not in _ag:
                    _ag.append(block)
            obj_h, extra_h, mats_h, ngs_h = materialize_mesh_to_hair(
                live_scene, item, allow_file_export=False, on_alloc=_on_alloc,
            )
            for o in (obj_h, *extra_h):
                _on_alloc("object", o)
            for m in mats_h:
                _on_alloc("material", m)
            for g in ngs_h:
                _on_alloc("node_group", g)
            if obj_h is not None and item.get("export_abc_path"):
                canon_abc = str(require_write_path(item["export_abc_path"], forbid_symlinks=True))
                ex.setdefault("v330_pending_groom_abcs", []).append({
                    "object_name": obj_h.name,
                    "export_abc_path": canon_abc,
                    "export_abc_preset": item.get("export_abc_preset", "ALEMBIC_YUP_CM"),
                    "export_groups": item.get("export_groups"),
                    "ue5_scale": item.get("ue5_scale", 1.0),
                    "ue5_offset_cm": item.get("ue5_offset_cm", [0.0, 0.0, 0.0]),
                })
            _record_receipt(receipts, "v300_mesh_hair_builds", {
                "object": obj_h.name if obj_h is not None else None,
                "extra_objects": [o.name for o in extra_h if o is not None],
            })
            hide_ref = item.get("hide_source_ref") or item.get("hide_source_name")
            if hide_ref:
                src_live = _live(originals, aliases, live_scene, hide_ref)
                if src_live is not None:
                    prev_hide = bool(src_live.hide_viewport)
                    src_live.hide_viewport = True
                    if undo_journal is not None:
                        sname = src_live.name
                        def _rb_hide(nm=sname, ph=prev_hide):
                            o = bpy.data.objects.get(nm)
                            if o is not None:
                                o.hide_viewport = ph
                        undo_journal.append(_rb_hide)

    # 4. Non-humanoid creature rigs & locomotion
    if ex.get("v300_creature_rigs"):
        from .groom_rig_ops import materialize_creature_rig
        for item in ex["v300_creature_rigs"]:
            before_acts = set(bpy.data.actions)
            terr = _live(originals, aliases, live_scene, item.get("terrain_ref"))
            tmesh = _live(originals, aliases, live_scene, item.get("mesh_ref"))
            arm_o, _b, _c = materialize_creature_rig(live_scene, item["params"], terrain_obj=terr, target_mesh=tmesh)
            new_acts = [a for a in bpy.data.actions if a not in before_acts]
            _record_remove_objects(undo_journal, [arm_o], extra_actions=new_acts)
            _record_receipt(receipts, "v300_creature_rigs", {
                "armature": arm_o.name if arm_o is not None else None,
                "actions": [a.name for a in new_acts],
            })

    # 5. Pedestrian NavMesh crowd agents
    if ex.get("v300_crowd_builds"):
        from .terrain_crowd_ops import materialize_crowd_agents
        for item in ex["v300_crowd_builds"]:
            before_acts = set(bpy.data.actions)
            created = materialize_crowd_agents(live_scene, item["prefix"], item["trajs"], item["radius"])
            new_acts = [a for a in bpy.data.actions if a not in before_acts]
            _record_remove_objects(undo_journal, created, extra_actions=new_acts)
            _record_receipt(receipts, "v300_crowd_builds", {
                "prefix": item["prefix"],
                "agents": [o.name for o in created if o is not None],
            })

    # 6. Geometry Nodes live installs (AST math expressions & attribute vector arrows)
    if ex.get("v300_geonodes_ops"):
        from .sculpt_proc_ops import build_attr_arrows_geonodes, build_math_expr_geonodes
        for item in ex["v300_geonodes_ops"]:
            live = _live(originals, aliases, live_scene, item["target"])
            if live is None:
                continue
            before_mods = {m.name for m in live.modifiers}
            before_ngs = set(bpy.data.node_groups)
            before_objs = set(bpy.data.objects)
            if item["kind"] == "MATH_EXPR":
                build_math_expr_geonodes(live, item["params"])
            elif item["kind"] == "ATTR_ARROWS":
                build_attr_arrows_geonodes(live, item["params"]["attribute_name"], item["params"]["arrow_scale"])
            elif item["kind"] == "BIOME_SCATTER":
                from .terrain_biome_scatter import attach_biome_scatter_geonodes
                attach_biome_scatter_geonodes(live, live_scene, density=item["params"]["density"], seed=item["params"]["seed"])
            added = [m.name for m in live.modifiers if m.name not in before_mods]
            new_ngs = [g.name for g in bpy.data.node_groups if g not in before_ngs]
            new_objs = [o for o in bpy.data.objects if o not in before_objs]
            _record_remove_objects(undo_journal, new_objs)
            _record_receipt(receipts, "v300_geonodes_ops", {
                "object": live.name, "kind": item["kind"], "modifiers": added, "node_groups": new_ngs,
            })
            if undo_journal is not None and (added or new_ngs):
                oname = live.name
                def _rb_gn(nm=oname, names=added, gns=new_ngs):
                    o = bpy.data.objects.get(nm)
                    if o is not None:
                        for mn in names:
                            md = o.modifiers.get(mn)
                            if md is not None:
                                o.modifiers.remove(md)
                    for gn in gns:
                        g = bpy.data.node_groups.get(gn)
                        if g is not None and g.users == 0:
                            bpy.data.node_groups.remove(g)
                undo_journal.append(_rb_gn)

    # 7. Native CAD imports + live 3-axis caliper dimension bars (also tracks sibling _Curves objects)
    if ex.get("v300_cad_imports"):
        from .cad_assembly_parse import materialize_cad_assembly
        from .cad_import_ops import materialize_cad_object
        for item in ex["v300_cad_imports"]:
            before_objs = set(bpy.data.objects)
            if item.get("assembly_parts"):
                asm_objs = materialize_cad_assembly(
                    live_scene, item["name"], item["assembly_parts"], item["dims_meta"],
                    create_dims=bool(item.get("create_dims", True)),
                )
                _record_remove_objects(undo_journal, asm_objs)
                _record_receipt(receipts, "v300_cad_imports", {"assembly": item["name"], "objects": [o.name for o in asm_objs]})
                continue
            main_o, dim_obj = materialize_cad_object(
                live_scene, item["name"], item["verts"], item["faces"], item["edges"],
                item["dims_meta"], create_dims=item["create_dims"],
            )
            created_objs = [o for o in bpy.data.objects if o not in before_objs]
            for extra_o in (main_o, dim_obj):
                if extra_o is not None and extra_o not in created_objs:
                    created_objs.append(extra_o)
            _record_remove_objects(undo_journal, created_objs)
            extras = [o.name for o in created_objs if o not in (main_o, dim_obj)]
            rec = {
                "object": main_o.name if main_o is not None else None,
                "dim_object": dim_obj.name if dim_obj is not None else None,
            }
            if extras:
                rec["extra_objects"] = extras
            _record_receipt(receipts, "v300_cad_imports", rec)

    # 8. Sparse 3D smoke/fire volume domains (deferred OpenVDB export + per-item rollback)
    if ex.get("v300_smoke_builds"):
        from .fluid_sim_ops import materialize_smoke_volume
        for item in ex["v300_smoke_builds"]:
            res_d = item["res"]
            vdb_def = res_d.pop("_vdb_deferred", None)
            if vdb_def is not None:
                from .fluid_vdb_coupling import export_sparse_smoke_vdb
                dens_a, temp_a, dom_m, out_vdb_s = vdb_def
                vp = require_write_path(out_vdb_s)
                existed, prev_b = vp.is_file(), vp.read_bytes() if vp.is_file() else b""
                res_d["vdb"] = export_sparse_smoke_vdb(dens_a, temp_a, dom_m, str(vp))
                if undo_journal is not None:
                    def _rb_vdb(path=vp, had=existed, old=prev_b):
                        if had:
                            path.write_bytes(old)
                        elif path.is_file():
                            path.unlink()
                    undo_journal.append(_rb_vdb)
            before_mats, before_ngs = set(bpy.data.materials), set(bpy.data.node_groups)
            vol_obj = materialize_smoke_volume(live_scene, item["name"], res_d, blackbody=item["blackbody"])
            created = [vol_obj] + list(vol_obj.children)
            new_mats = [m for m in bpy.data.materials if m not in before_mats]
            new_ngs = [g for g in bpy.data.node_groups if g not in before_ngs]
            _record_remove_objects(undo_journal, created, extra_materials=new_mats, extra_node_groups=new_ngs)
            _record_receipt(receipts, "v300_smoke_builds", {
                "object": vol_obj.name if vol_obj is not None else None,
                "vdb": res_d.get("vdb"),
            })

    # 9. Incompressible PBF/SPH liquid surface domains
    if ex.get("v300_liquid_builds"):
        from .fluid_sim_ops import materialize_liquid_surface
        for item in ex["v300_liquid_builds"]:
            before_mats, before_ngs = set(bpy.data.materials), set(bpy.data.node_groups)
            l_obj = materialize_liquid_surface(live_scene, item["name"], item["res"], build_mesh=item["surface_mesh"])
            _record_remove_objects(undo_journal, [l_obj],
                                   extra_materials=[m for m in bpy.data.materials if m not in before_mats],
                                   extra_node_groups=[g for g in bpy.data.node_groups if g not in before_ngs])
            _record_receipt(receipts, "v300_liquid_builds", {"object": l_obj.name if l_obj is not None else None})

    # 10. Universal-Field-driven particle systems
    if ex.get("v300_particle_builds"):
        from .particle_field_ops import materialize_field_particles
        for item in ex["v300_particle_builds"]:
            before_ngs = set(bpy.data.node_groups)
            inst = _live(originals, aliases, live_scene, item.get("inst_ref"))
            p_obj = materialize_field_particles(live_scene, item["name"], item["res"], inst_obj=inst)
            _record_remove_objects(undo_journal, [p_obj], extra_node_groups=[g for g in bpy.data.node_groups if g not in before_ngs])
            _record_receipt(receipts, "v300_particle_builds", {"object": p_obj.name if p_obj is not None else None})

    # 11-18b. USD, Batch Flows, Engine Link, Time Editor, Heavy Perf, Deep EXR, Checkpoints & Neural Hooks
    apply_pipeline_hooks(stage, live_scene, originals, aliases, undo_journal, receipts, deferred_renders=deferred_renders)

    # 19. Wave 3A (Architect/OpenBIM) & Wave 3B (Pro DCC White-Space) live hooks
    from .v300_ext_commit_hooks import apply_ext
    apply_ext(stage, live_scene, _record_remove_objects, undo_journal=undo_journal, commit_receipts=receipts)
    if receipts:
        ex["v300_live_receipts"] = receipts
    return receipts
