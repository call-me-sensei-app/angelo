# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post-commit hooks for Angelo v2.7.0 + v3.0.0 staged operations (strict PREVIEW isolation + Undo)."""

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from .v300_commit_helpers import (  # noqa: F401  Re-exported for callers and tests.
    _collect_deep_exr_written, _live, _planned_deep_exr_files, _record_receipt,
    _record_remove_objects, _safe_receipt, apply_pipeline_hooks,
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
    published_cache_map = {}
    for item in ex.get("v300_multiphysics_commits") or ():
        if item.get("rigids"):
            from .jolt_physics_cache import commit_staged_rigid_record
            for rec in item["rigids"]:
                h = rec["handle"] if isinstance(rec, dict) else rec[0]
                live = _live(originals, aliases, live_scene, h)
                if live is not None:
                    commit_staged_rigid_record(live, rec, undo_journal=undo_journal)
        if item.get("jolt_meta") is not None:
            import json as _json
            from .jolt_physics_cache import JOLT_META_PROP
            had_meta, old_meta = JOLT_META_PROP in live_scene, live_scene.get(JOLT_META_PROP)
            live_scene[JOLT_META_PROP] = _json.dumps(item["jolt_meta"])
            if undo_journal is not None:
                sc_name = live_scene.name
                def _rb_jm(sn=sc_name, hm=had_meta, om=old_meta):
                    sc = bpy.data.scenes.get(sn)
                    if sc is not None:
                        if hm:
                            sc[JOLT_META_PROP] = om
                        else:
                            sc.pop(JOLT_META_PROP, None)
                undo_journal.append(_rb_jm)
        for rec in item.get("cloths", ()):
            h, arr = rec[0], rec[1]
            torn_edge_idx = rec[2] if len(rec) > 2 else ()
            baked_sk_rec = rec[3] if len(rec) > 3 else None
            live = _live(originals, aliases, live_scene, h)
            if live is not None and live.type == "MESH" and len(live.data.vertices) * 3 == len(arr):
                import numpy as _np
                old_arr = _np.empty(len(arr), dtype=_np.float32)
                mesh_buffers.read_positions(live.data, old_arr)
                old_polys = [tuple(p.vertices) for p in live.data.polygons] if torn_edge_idx else None
                had_sk_before = live.data.shape_keys is not None
                sk_full_snap = None
                orig_sk_act_ref = None
                if baked_sk_rec is not None:
                    from .studios.ipc_refine.anim_backup import restore_sim_shape_keys, snapshot_sim_shape_keys
                    from .studios.ipc_refine.ops_helpers import _get_sk_action_ref
                    sk_full_snap = snapshot_sim_shape_keys(live)
                    orig_sk_act_ref = _get_sk_action_ref(live)
                if undo_journal is not None:
                    oname = live.name
                    def _rb_cm(nm=oname, oa=old_arr, opol=old_polys, had_sk=had_sk_before,
                               sk_sn=sk_full_snap, act_r=orig_sk_act_ref, did_sk=baked_sk_rec is not None):
                        o = bpy.data.objects.get(nm)
                        if o is None or o.data is None:
                            return
                        if did_sk:
                            if not had_sk and o.data.shape_keys is not None:
                                sk_ad = getattr(o.data.shape_keys, "animation_data", None)
                                new_sk_act = sk_ad.action.name if (sk_ad and sk_ad.action) else None
                                for kb in list(o.data.shape_keys.key_blocks)[::-1]:
                                    o.shape_key_remove(kb)
                                if new_sk_act:
                                    na = bpy.data.actions.get(new_sk_act)
                                    if na is not None and na.users == 0:
                                        bpy.data.actions.remove(na)
                            elif sk_sn is not None:
                                restore_sim_shape_keys(o, sk_sn, orig_action_ref=act_r)
                        if len(o.data.vertices) * 3 == len(oa):
                            mesh_buffers.write_positions(o.data, oa)
                            o.data.update()
                        elif opol is not None:
                            o.data.clear_geometry()
                            o.data.from_pydata(oa.reshape(-1, 3).tolist(), [], opol)
                            o.data.update()
                    undo_journal.append(_rb_cm)
                if baked_sk_rec is not None:
                    from .deformable_solver_helpers import bake_sim_frames_to_object
                    start_f_b, frames_b = baked_sk_rec
                    bake_sim_frames_to_object(live, live_scene, frames_b, bake_mode="SHAPE_KEYS", start_frame=start_f_b)
                else:
                    mesh_buffers.write_positions(live.data, arr)
                    live.data.update()
                if torn_edge_idx:
                    from .multiphysics_ops import apply_torn_edges_to_mesh
                    apply_torn_edges_to_mesh(live, torn_edge_idx)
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
        air_stage = item.get("airflow_cache_stage")
        air_published = False
        if isinstance(air_stage, dict) and air_stage.get("tmp_path"):
            from .v300_airflow_commit_hooks import publish_staged_airflow_cache
            air_published = publish_staged_airflow_cache(air_stage, live_scene, ex, undo_journal, published_cache_map)
        _record_receipt(receipts, "v300_multiphysics_commits", {
            "rigids": len(item.get("rigids", ())), "cloths": len(item.get("cloths", ())),
            "strands": len(item.get("strands", ())), "airflow_cache_published": air_published,
        })

    # 0b. Staged Jolt RigidBodyWorld .bphys point-cache writes (zero disk writes during PREVIEW!)
    if ex.get("v410_jolt_point_cache_commits"):
        from .jolt_physics_cache import commit_staged_jolt_point_cache
        for pc_item in ex["v410_jolt_point_cache_commits"]:
            commit_staged_jolt_point_cache(
                live_scene, pc_item, undo_journal=undo_journal, receipts=receipts, record_receipt_fn=_record_receipt,
            )

    # 0c. Deferred Flow View, scene prop syncs & AngeloSimNodeTree sync (delegated to stay <= 500 lines).
    if ex.get("v300_flow_view_clear") or ex.get("v300_flow_view_overlay") or ex.get("v300_scene_prop_syncs") or ex.get("v300_sim_pipeline_sync"):
        from .v300_airflow_commit_hooks import apply_flow_view_and_pipeline_hooks
        apply_flow_view_and_pipeline_hooks(ex, live_scene, undo_journal, receipts, published_cache_map)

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

    # 3a2. Procedural Prefab Quad Scalp builds (from groom_stack_ops FIT_PREFAB_SCALP)
    if ex.get("v300_prefab_scalp_builds"):
        from .studios.anyhair.prefab_scalp import materialize_prefab_scalp
        for item in ex["v300_prefab_scalp_builds"]:
            sc_alloc = {"object": [], "mesh": []}
            if undo_journal is not None:
                def _rb_sc(al=sc_alloc):
                    for o in reversed(al["object"]):
                        if o is not None and o.name in bpy.data.objects:
                            bpy.data.objects.remove(o, do_unlink=True)
                    for m in reversed(al["mesh"]):
                        if m is not None and m.name in bpy.data.meshes and m.users == 0:
                            bpy.data.meshes.remove(m)
                undo_journal.append(_rb_sc)
            s_obj = materialize_prefab_scalp(
                live_scene, item["snapped"], item["faces"], item["uv"],
                obj_name=item["obj_name"], source_name=item.get("source_name", ""),
                preset=item.get("preset", "AUTO"),
                on_alloc=lambda k, b, al=sc_alloc: al[k].append(b) if (k in al and b is not None) else None,
            )
            _record_receipt(receipts, "v300_prefab_scalp_builds", {"object": s_obj.name, "quads": int(len(item["faces"]))})

    # Resolve any pending XGen target refs (from groom_stack_ops EXPORT_XGEN) to live object names & stable UIDs.
    for xg in ex.get("v330_pending_groom_xgens") or ():
        if xg.get("object_ref"):
            live_c = _live(originals, aliases, live_scene, xg["object_ref"])
            if live_c is not None:
                xg["object_name"] = live_c.name
                xg["object_uid"] = int(getattr(live_c, "session_uid", -1))

    # 3b. Mesh-to-Hair Groom materialization (native Hair Curves, Hair Cards, or Poly Curves)
    if ex.get("v300_mesh_hair_builds"):
        from .mesh_to_hair_ops import materialize_mesh_to_hair
        from .studios.anyhair.xgen_io import xgen_bundle_paths
        for item in ex["v300_mesh_hair_builds"]:
            if item.get("scalp_object_ref") or item.get("scalp_object_name"):
                sc_live = _live(originals, aliases, live_scene, item.get("scalp_object_ref") or item.get("scalp_object_name"))
                item = {**item, "scalp_object_name": sc_live.name if sc_live is not None else ""}
            alloc = {"object": [], "data": [], "material": [], "node_group": [], "image": []}
            if undo_journal is not None:
                def _rb_m2h(al=alloc):
                    data_refs = []
                    seen_ids = set()
                    for o in reversed(al["object"]):
                        if o is not None and o.name in bpy.data.objects:
                            d = o.data
                            if d is not None and id(d) not in seen_ids:
                                seen_ids.add(id(d)); data_refs.append((type(d), d.name))
                            bpy.data.objects.remove(o, do_unlink=True)
                    for d in reversed(al["data"]):
                        if d is not None and id(d) not in seen_ids:
                            try:
                                seen_ids.add(id(d)); data_refs.append((type(d), d.name))
                            except ReferenceError:
                                pass
                    for cls, dname in data_refs:
                        col = bpy.data.meshes if cls is bpy.types.Mesh else (bpy.data.hair_curves if cls is bpy.types.Curves else (bpy.data.curves if cls is bpy.types.Curve else None))
                        blk = col.get(dname) if col is not None else None
                        if blk is not None and blk.users == 0:
                            col.remove(blk)
                    for key, col in (("material", bpy.data.materials), ("image", bpy.data.images), ("node_group", bpy.data.node_groups)):
                        for blk in reversed(al[key]):
                            try:
                                if blk is not None and blk.name in col and blk.users == 0:
                                    col.remove(blk)
                            except ReferenceError:
                                pass
                undo_journal.append(_rb_m2h)
            def _on_alloc(kind, block, al=alloc):
                k = "data" if kind in ("mesh", "curves", "curve") else kind
                if block is not None and k in al and block not in al[k]:
                    al[k].append(block)
            obj_h, extra_h, mats_h, ngs_h = materialize_mesh_to_hair(live_scene, item, allow_file_export=False, on_alloc=_on_alloc)
            for o in (obj_h, *extra_h): _on_alloc("object", o)
            for m in mats_h: _on_alloc("material", m)
            for g in ngs_h: _on_alloc("node_group", g)
            if obj_h is not None and item.get("export_abc_path"):
                ex.setdefault("v330_pending_groom_abcs", []).append({
                    "object_name": obj_h.name, "object_uid": int(getattr(obj_h, "session_uid", -1)),
                    "export_abc_path": str(require_write_path(item["export_abc_path"], forbid_symlinks=True)),
                    "export_abc_preset": item.get("export_abc_preset", "ALEMBIC_YUP_CM"), "export_abc_cubic": bool(item.get("export_abc_cubic", False)),
                    "export_groups": item.get("export_groups"), "ue5_scale": item.get("ue5_scale", 1.0), "ue5_offset_cm": item.get("ue5_offset_cm", [0.0, 0.0, 0.0]),
                })
            if obj_h is not None and item.get("export_xgen_path"):
                canon_xg, _, _ = xgen_bundle_paths(item["export_xgen_path"], include_scalp=True, include_script=True, enforce_path_guard=True)
                ex.setdefault("v330_pending_groom_xgens", []).append({
                    "object_name": obj_h.name, "object_uid": int(getattr(obj_h, "session_uid", -1)),
                    "export_xgen_path": canon_xg, "xgen_profile": item.get("xgen_profile", "GUIDES"),
                    "xgen_scale_mode": item.get("xgen_scale_mode", "SCENE_METERS_TO_CM"), "xgen_scale_cm": float(item.get("xgen_scale_cm", 100.0)),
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
