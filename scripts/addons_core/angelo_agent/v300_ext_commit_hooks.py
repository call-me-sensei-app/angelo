# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post-commit live hooks for Angelo v3.0.0 Wave 3A (Architect/OpenBIM) & Wave 3B (Pro DCC White-Space)."""

from pathlib import Path

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from .refusal_codes import RefusalError


def _safe_receipt(val):
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, Path):
        return str(val)
    if isinstance(val, dict):
        return {str(k): _safe_receipt(v) for k, v in val.items()}
    if isinstance(val, (list, tuple, set)):
        return [_safe_receipt(v) for v in val]
    name = getattr(val, "name", None)
    if isinstance(name, str):
        return name
    return str(val)


def _record_receipt(receipts, hook_key, payload):
    receipts.setdefault(hook_key, []).append(_safe_receipt(payload))


def _live(originals, aliases, live_scene, ref):
    if not ref:
        return None
    scene_objs = getattr(live_scene, "objects", None)
    data_objs = getattr(getattr(bpy, "data", None), "objects", None)
    bare = ref.lstrip("$") if isinstance(ref, str) else ref
    return (
        originals.get(ref)
        or aliases.get(ref)
        or (aliases.get(bare) if bare != ref else None)
        or (aliases.get(f"${bare}") if isinstance(bare, str) else None)
        or (scene_objs.get(ref) if scene_objs is not None else None)
        or (data_objs.get(ref) if data_objs is not None else None)
    )


def _live_in_scene(originals, aliases, live_scene, ref):
    if not ref:
        return None
    scene_objs = getattr(live_scene, "objects", None)
    if scene_objs is None:
        return None
    found = scene_objs.get(ref)
    if found is not None:
        return found
    cand = originals.get(ref) or aliases.get(ref)
    if cand is not None:
        cname = getattr(cand, "name", None)
        if cname:
            return scene_objs.get(cname)
    return None


def apply_ext(stage, live_scene, record_remove_objects, undo_journal=None, commit_receipts=None):
    """Apply queued live post-commit effects for Wave 3A & 3B with full Undo rollback and live receipts."""
    ex = stage.extras
    originals = getattr(stage, "originals", {})
    aliases = getattr(stage.context, "aliases", {})
    receipts = commit_receipts if isinstance(commit_receipts, dict) else {}

    # 3A-1. Parametric BIM builds (Walls, Openings w/ auto-boolean, Slabs, Roofs, Curtain Walls, Stairs)
    if ex.get("v300_arch_builds"):
        from .arch_parametric_ops import materialize_arch_bim_build
        for item in ex["v300_arch_builds"]:
            host = _live(originals, aliases, live_scene, item.get("host_ref"))
            before_m = {m.name for m in host.modifiers} if host is not None else set()
            objs, meta = materialize_arch_bim_build(live_scene, item["params"], host_wall=host)
            record_remove_objects(undo_journal, objs)
            _record_receipt(receipts, "v300_arch_builds", {
                "objects": [o.name for o in (objs or ()) if o is not None],
                "meta": meta,
            })
            if host is not None and undo_journal is not None:
                added_m = [(host.name, m.name) for m in host.modifiers if m.name not in before_m]
                if added_m:
                    def _rb_am(pairs=added_m):
                        for onm, mnm in pairs:
                            o = bpy.data.objects.get(onm)
                            if o is not None and mnm in o.modifiers:
                                o.modifiers.remove(o.modifiers[mnm])
                    undo_journal.append(_rb_am)

    # 3A-2. OpenBIM IFC 4.3 imports
    if ex.get("v300_ifc_imports"):
        from .arch_ifc_ops import materialize_ifc_import
        for parsed in ex["v300_ifc_imports"]:
            created_ifc = materialize_ifc_import(live_scene, parsed)
            record_remove_objects(undo_journal, created_ifc)
            _record_receipt(receipts, "v300_ifc_imports", {
                "objects": [o.name for o in (created_ifc or ()) if o is not None],
            })

    # 3A-3. NOAA Solar Heliodon & Raytraced Daylight/Lux Heatmap (uses own full undo rollback)
    if ex.get("v300_arch_sun"):
        from .arch_sun_ops import execute_arch_sun_study
        for item in ex["v300_arch_sun"]:
            probe = _live(originals, aliases, live_scene, item.get("probe_ref"))
            sun_res = execute_arch_sun_study(live_scene, item["params"], probe_obj=probe, undo_journal=undo_journal)
            _record_receipt(receipts, "v300_arch_sun", sun_res)

    # 3A-4. Live 3D Section Cut + Pochè
    if ex.get("v300_arch_sections"):
        from .arch_drawing_site_ops import materialize_section_cut_poche
        for item in ex["v300_arch_sections"]:
            before_objs = set(live_scene.objects.values() if isinstance(live_scene.objects, dict) else live_scene.objects)
            before_mats = set(bpy.data.materials) if bpy is not None else set()
            raw_targets = item.get("targets")
            scope = str(item.get("scope") or (item.get("params") or {}).get("scope") or "").upper()
            if raw_targets and scope != "ALL":
                tgts = [
                    o for nm in raw_targets
                    if (o := _live_in_scene(originals, aliases, live_scene, nm)) is not None
                ]
                if not tgts:
                    raise RefusalError(
                        f"arch_section_cut: specified target objects not found in live scene: {list(raw_targets)!r}",
                        code="STALE_DEPENDENCY",
                    )
            else:
                scene_iter = live_scene.objects.values() if isinstance(live_scene.objects, dict) else live_scene.objects
                tgts = [o for o in scene_iter if o.type == "MESH"]
            before_m = {o.name: {m.name for m in o.modifiers} for o in tgts}
            sec_res = materialize_section_cut_poche(live_scene, tgts, float(item["params"]["cut_height_m"]))
            added_mods = [(o.name, m.name) for o in tgts for m in o.modifiers if m.name not in before_m[o.name]]
            after_objs = live_scene.objects.values() if isinstance(live_scene.objects, dict) else live_scene.objects
            extra_mats = [m for m in bpy.data.materials if m not in before_mats] if bpy is not None else []
            record_remove_objects(
                undo_journal,
                [o for o in after_objs if o not in before_objs],
                extra_materials=extra_mats,
            )
            _record_receipt(receipts, "v300_arch_sections", sec_res if sec_res is not None else {
                "cut_height_m": float(item["params"]["cut_height_m"]),
                "targets": [o.name for o in tgts],
            })
            if undo_journal is not None and added_mods:
                def _rb_sec(pairs=added_mods):
                    for onm, mnm in pairs:
                        o = bpy.data.objects.get(onm)
                        if o is not None and mnm in o.modifiers:
                            o.modifiers.remove(o.modifiers[mnm])
                undo_journal.append(_rb_sec)

    # 3A-5. GIS Site Context & Calibrated Photometric Luminaires
    if ex.get("v300_arch_site"):
        from .arch_drawing_site_ops import materialize_arch_site_context
        ctrl = getattr(stage.context, "controller", None)
        for p in ex["v300_arch_site"]:
            objs, meta = materialize_arch_site_context(live_scene, p, controller=ctrl)
            record_remove_objects(undo_journal, objs)
            _record_receipt(receipts, "v300_arch_site", {
                "objects": [o.name for o in (objs or ()) if o is not None],
                "meta": meta,
            })

    # 3B-1. MLS-MPM Continuum Sim live mesh materialization
    if ex.get("v300_mpm_builds"):
        from .pro_dcc_ops import materialize_mpm_mesh
        for item in ex["v300_mpm_builds"]:
            mpm_obj = materialize_mpm_mesh(live_scene, item["name"], item["pos"], item["pstrain"], item["material"])
            record_remove_objects(undo_journal, [mpm_obj])
            _record_receipt(receipts, "v300_mpm_builds", {
                "object": mpm_obj.name if mpm_obj is not None else item["name"],
                "material": item.get("material"),
            })

    # 3B-2. Modular Rail Sweep & Frustum Scatter & Digital Asset instantiate
    if ex.get("v300_pro_dcc_live"):
        from .pro_dcc_live import execute_pro_dcc_live_item
        for item in ex["v300_pro_dcc_live"]:
            before_objs = set(live_scene.objects)
            before_ngs = set(bpy.data.node_groups)
            before_mats = set(bpy.data.materials)
            dcc_res = execute_pro_dcc_live_item(live_scene, item, originals, aliases)
            added_objs = [o for o in live_scene.objects if o not in before_objs]
            record_remove_objects(undo_journal, added_objs,
                                  extra_materials=[m for m in bpy.data.materials if m not in before_mats],
                                  extra_node_groups=[g for g in bpy.data.node_groups if g not in before_ngs])
            _record_receipt(receipts, "v300_pro_dcc_live", dcc_res if dcc_res is not None else {
                "added": [o.name for o in added_objs],
            })

    # 3B-3. Pro Animation Polish live ops (each op registers its own full rollback in undo_journal)
    if ex.get("v300_anim_polish"):
        from .pro_dcc_anim_ops import execute_anim_polish_live
        for item in ex["v300_anim_polish"]:
            tgt = _live(originals, aliases, live_scene, item.get("target_ref"))
            ap_res = execute_anim_polish_live(live_scene, tgt, item["params"], undo_journal=undo_journal)
            _record_receipt(receipts, "v300_anim_polish", ap_res)

    # 3C. Foliage Studio & Photo-to-Foliage live ops
    if ex.get("v300_foliage_live"):
        from .foliage_program import execute_foliage_live_item
        for item in ex["v300_foliage_live"]:
            before_objs = set(live_scene.objects)
            before_ngs = set(bpy.data.node_groups)
            before_mats = set(bpy.data.materials)
            fol_res = execute_foliage_live_item(live_scene, item, originals, aliases)
            added_objs = [o for o in live_scene.objects if o not in before_objs]
            record_remove_objects(undo_journal, added_objs,
                                  extra_materials=[m for m in bpy.data.materials if m not in before_mats],
                                  extra_node_groups=[g for g in bpy.data.node_groups if g not in before_ngs])
            _record_receipt(receipts, "v300_foliage_live", fol_res if fol_res is not None else {
                "added": [o.name for o in added_objs],
            })

    # 3D. Jewelry Studio live ops (OpenPBR materials, mm workspace units, atomic BOM reports & casting STL/3MF exports)
    if ex.get("v300_jewelry_live"):
        from .jewelry_program import execute_jewelry_live_item
        for item in ex["v300_jewelry_live"]:
            before_objs = set(live_scene.objects)
            before_mats = set(bpy.data.materials)
            j_res = None
            try:
                j_res = execute_jewelry_live_item(live_scene, item, originals, aliases, undo_journal=undo_journal)
            finally:
                added_objs = [o for o in live_scene.objects if o not in before_objs]
                record_remove_objects(undo_journal, added_objs,
                                      extra_materials=[m for m in bpy.data.materials if m not in before_mats])
            _record_receipt(receipts, "v300_jewelry_live", j_res if j_res is not None else {
                "added": [o.name for o in added_objs],
            })

    # 4.0: Whitewater & Animated OpenVDB Sequence live post-commit hooks
    if ex.get("v400_whitewater_builds"):
        from .studios.sim_cache.ops import materialize_whitewater_layers
        for item in ex["v400_whitewater_builds"]:
            parent_o = live_scene.objects.get(item.get("parent_name", ""))
            before_objs = set(live_scene.objects)
            before_ngs = set(bpy.data.node_groups)
            before_mats = set(bpy.data.materials)
            ww_obj = materialize_whitewater_layers(
                live_scene, item["name"], item["pos"], item["vel"], item["kinds"], item["life"],
                parent=parent_o, radius=float(item.get("radius", 0.035)),
            )
            added = [o for o in live_scene.objects if o not in before_objs]
            record_remove_objects(undo_journal, added,
                                  extra_materials=[m for m in bpy.data.materials if m not in before_mats],
                                  extra_node_groups=[g for g in bpy.data.node_groups if g not in before_ngs])
            _record_receipt(receipts, "v400_whitewater_builds", {"object": ww_obj.name, "particles": int(len(item["pos"]))})

    if ex.get("v400_vdb_seq_builds"):
        from .fluid_vdb_coupling import export_sparse_smoke_vdb_sequence, materialize_smoke_vdb_volume
        for item in ex["v400_vdb_seq_builds"]:
            before_objs = set(live_scene.objects)
            before_mats = set(bpy.data.materials)
            seq_info = export_sparse_smoke_vdb_sequence(
                item["frame_grids"], item["domain_size_m"], item["out_dir"],
                prefix=item["name"], frame_start=item["frame_start"], fps=item["fps"], params=item["params"],
            )
            if not seq_info or not seq_info.get("first_vdb_path"):
                raise RefusalError(
                    f"fluid_vdb_sequence failed to export VDB sequence for {item.get('name', 'domain')!r}",
                    code="INTERNAL_ERROR",
                )
            vol_obj = materialize_smoke_vdb_volume(
                live_scene, item["name"], seq_info["first_vdb_path"], item["domain_size_m"],
                blackbody=bool(item.get("blackbody", True)),
                is_sequence=True, frame_duration=seq_info["frame_count"], frame_start=item["frame_start"],
            )
            added = [o for o in live_scene.objects if o not in before_objs]
            record_remove_objects(undo_journal, added,
                                  extra_materials=[m for m in bpy.data.materials if m not in before_mats])
            _record_receipt(receipts, "v400_vdb_seq_builds", {"object": vol_obj.name, **seq_info})

    # 4.0: Unified transactional post-commit executor for all staged v4.0.0 studio actions
    if ex.get("v400_live_ops"):
        from .action_v400_registry import (
            _READ_ONLY_V400_OPS,
            _raise_if_failed,
            dispatch_v400_live,
            resolve_v400_operation_refs,
        )

        class _LiveV400Context:
            is_live_card = True
            is_read_only = False

            def __init__(self, scene, uj):
                self.scene = scene
                self.view_layer = scene.view_layers[0] if getattr(scene, "view_layers", None) else None
                self.active_object = getattr(getattr(self.view_layer, "objects", None), "active", None)
                self.selected_objects = [o for o in scene.objects if o.select_get()] if bpy is not None else []
                self.undo_journal = uj
                self.disk_journal = []

        _PURELY_ADDITIVE_V400_OPS = frozenset({
            ("gnm_head_studio", "GENERATE_HEAD"),
            ("gnm_head_studio", "PHOTO_TO_HEAD"),
            ("arch_interior_suite", "FLOOR_GENERATOR"),
            ("arch_interior_suite", "MOLDING_MILLWORK"),
            ("print_prep_ops", "THREADED_BOLT"),
            ("print_prep_ops", "THREADED_NUT"),
            ("print_prep_ops", "SNAP_FIT"),
            ("print_prep_ops", "LIVING_HINGE"),
            ("print_prep_ops", "GRIDFINITY_BIN"),
            ("print_prep_ops", "GRIDFINITY_BASEPLATE"),
            ("product_viz_ops", "CREATE_DIELINE"),
            ("puppet_25d_ops", "BUILD_PUPPET"),
            ("gsplat_rig_ops", "MESH_TO_ANIMATED_SPLATS"),
            ("crowd_studio_ops", "CREATE_CROWD"),
        })
        _JOURNALED_V400_OPS = frozenset({
            ("motion_ref_deck_ops", "BOARD_EDIT"),
            ("motion_ref_deck_ops", "CLIP_ADD"),
            ("motion_ref_deck_ops", "CLIP_SET"),
            ("motion_ref_deck_ops", "CLIP_REMOVE"),
            ("motion_ref_deck_ops", "PLAYBACK_SET"),
            ("motion_ref_deck_ops", "ANNOTATE"),
        })

        for item in ex["v400_live_ops"]:
            op_copy = resolve_v400_operation_refs(
                item["operation"],
                lambda ref: _live(originals, aliases, live_scene, ref),
            )
            op_kind = op_copy["kind"]
            op_name = str((op_copy.get("parameters") or {}).get("operation") or "").upper()
            before_objs = set(live_scene.objects)
            before_colls = set(bpy.data.collections) if bpy is not None else set()
            before_meshes = set(bpy.data.meshes) if bpy is not None else set()
            before_pcs = set(bpy.data.pointclouds) if (bpy is not None and hasattr(bpy.data, "pointclouds")) else set()
            before_arms = set(bpy.data.armatures) if bpy is not None else set()
            before_curves = set(bpy.data.curves) if bpy is not None else set()
            before_mats = set(bpy.data.materials) if bpy is not None else set()
            before_ngs = set(bpy.data.node_groups) if bpy is not None else set()
            before_actions = set(bpy.data.actions) if bpy is not None else set()
            before_imgs = set(bpy.data.images) if bpy is not None else set()
            _cyc = getattr(live_scene, "cycles", None)
            before_pf_bounces = (
                int(_cyc.transparent_max_bounces)
                if (op_kind == "painterly_foliage_ops" and _cyc is not None and hasattr(_cyc, "transparent_max_bounces"))
                else None
            )
            prev_peel_prop = live_scene.get("angelo_photo_peel_v1") if op_kind == "photo_peel_ops" else None
            had_peel_prop = ("angelo_photo_peel_v1" in live_scene) if op_kind == "photo_peel_ops" else False
            live_ctx = _LiveV400Context(live_scene, undo_journal)
            res = None
            try:
                res = dispatch_v400_live(live_ctx, op_copy)
            finally:
                if undo_journal is not None and op_kind == "photo_peel_ops" and (op_kind, op_name) not in _READ_ONLY_V400_OPS:
                    def _rb_peel_prop(scn=live_scene, had=had_peel_prop, prev=prev_peel_prop):
                        if had:
                            scn["angelo_photo_peel_v1"] = prev
                        elif "angelo_photo_peel_v1" in scn:
                            del scn["angelo_photo_peel_v1"]
                    undo_journal.append(_rb_peel_prop)
                added_objs = [o for o in live_scene.objects if o not in before_objs]
                extra_mats = [m for m in bpy.data.materials if m not in before_mats] if bpy is not None else []
                extra_ngs = [g for g in bpy.data.node_groups if g not in before_ngs] if bpy is not None else []
                record_remove_objects(undo_journal, added_objs, extra_materials=extra_mats, extra_node_groups=extra_ngs)
                op_params = op_copy.get("parameters") or {}
                is_blend_compact_in_place = op_kind == "blend_compact_ops" and bool(op_params.get("in_place", False))
                if undo_journal is not None and bpy is not None and not is_blend_compact_in_place:
                    added_acts = [a.name for a in bpy.data.actions if a not in before_actions]
                    added_imgs = [im.name for im in bpy.data.images if im not in before_imgs]
                    added_mes = [m.name for m in bpy.data.meshes if m not in before_meshes]
                    added_pcs = [pc.name for pc in getattr(bpy.data, "pointclouds", ()) if pc not in before_pcs]
                    added_arms = [ar.name for ar in bpy.data.armatures if ar not in before_arms]
                    added_crvs = [cr.name for cr in bpy.data.curves if cr not in before_curves]
                    added_colls = [c.name for c in bpy.data.collections if c not in before_colls]
                    if added_acts or added_imgs or added_mes or added_pcs or added_arms or added_crvs or added_colls:
                        def _rb_v400_ids(anms=added_acts, inms=added_imgs, mnms=added_mes, pcnms=added_pcs, armnms=added_arms, crnms=added_crvs, cnms=added_colls):
                            for an in anms:
                                a = bpy.data.actions.get(an)
                                if a is not None:
                                    bpy.data.actions.remove(a, do_unlink=True)
                            for imn in inms:
                                im = bpy.data.images.get(imn)
                                if im is not None:
                                    bpy.data.images.remove(im, do_unlink=True)
                            for mn in mnms:
                                m = bpy.data.meshes.get(mn)
                                if m is not None and m.users == 0:
                                    bpy.data.meshes.remove(m)
                            for pcn in pcnms:
                                pc = bpy.data.pointclouds.get(pcn)
                                if pc is not None and pc.users == 0:
                                    bpy.data.pointclouds.remove(pc)
                            for arn in armnms:
                                ar = bpy.data.armatures.get(arn)
                                if ar is not None and ar.users == 0:
                                    bpy.data.armatures.remove(ar)
                            for crn in crnms:
                                cr = bpy.data.curves.get(crn)
                                if cr is not None and cr.users == 0:
                                    bpy.data.curves.remove(cr)
                            for cn in cnms:
                                co = bpy.data.collections.get(cn)
                                if co is not None and len(co.objects) == 0 and len(co.children) == 0:
                                    bpy.data.collections.remove(co)
                        undo_journal.append(_rb_v400_ids)
                # Clean up any newly written disk files/directories on rollback when no pre-existing targets were overwritten.
                if undo_journal is not None and live_ctx.disk_journal:
                    from pathlib import Path as _Path
                    import shutil as _shutil
                    written_paths = list(live_ctx.disk_journal)

                    def _rb_disk_files(paths=written_paths):
                        for fp_s in reversed(paths):
                            try:
                                p_del = _Path(fp_s)
                                if p_del.is_symlink():
                                    continue
                                if p_del.is_file():
                                    p_del.unlink()
                                elif p_del.is_dir():
                                    _shutil.rmtree(p_del, ignore_errors=True)
                            except OSError:
                                pass

                    undo_journal.append(_rb_disk_files)
                if undo_journal is not None and before_pf_bounces is not None:
                    cur_cyc = getattr(live_scene, "cycles", None)
                    if cur_cyc is not None and hasattr(cur_cyc, "transparent_max_bounces") and int(cur_cyc.transparent_max_bounces) != before_pf_bounces:
                        def _rb_pf_bounces(sc=live_scene, prev_b=before_pf_bounces):
                            c = getattr(sc, "cycles", None)
                            if c is not None and hasattr(c, "transparent_max_bounces"):
                                c.transparent_max_bounces = prev_b
                        undo_journal.append(_rb_pf_bounces)
                # Honest rollback reporting: if an in-place/external v4.0.0 op ran and a later op fails,
                # signal rollback_errors so program_commit sets partial_changes_possible instead of rollback_restored.
                is_pure_disk_export = (
                    op_kind == "blend_compact_ops"
                    and not is_blend_compact_in_place
                    and bool(live_ctx.disk_journal)
                )
                from .studios.painterly_foliage import spec as _pfol_spec
                is_pure_add = (
                    (op_kind, op_name) in _PURELY_ADDITIVE_V400_OPS
                    or (op_kind == "rig_anim_studio_ops" and op_name == "RIG_BLUEPRINT_BUILD" and not op_params.get("armature"))
                    or (op_kind, op_name) in _READ_ONLY_V400_OPS
                    or (op_kind, op_name) in _JOURNALED_V400_OPS
                    or (op_kind == "gsplat_rig_ops" and op_name == "OPTIMIZE_SPLATS" and not bool(op_params.get("in_place", False)))
                    or is_pure_disk_export
                    or (op_kind == "painterly_foliage_ops" and op_name == "CREATE_TREE" and not _pfol_spec.resolve_op_bool(op_name, op_params, "add_to_foliage_palette"))
                    or (op_kind == "painterly_foliage_ops" and op_name == "DRESS_PROXY" and not _pfol_spec.resolve_op_bool(op_name, op_params, "in_place") and not _pfol_spec.resolve_op_bool(op_name, op_params, "add_to_foliage_palette"))
                    or (op_kind == "painterly_foliage_ops" and op_name == "RESTYLE_MESH" and not _pfol_spec.resolve_op_bool(op_name, op_params, "in_place"))
                    or (op_kind == "painterly_foliage_ops" and op_name == "BAKE_GAME_READY" and str(op_params.get("export_format") or "NONE").upper() == "NONE")
                    or (op_kind == "treegen_studio" and op_name in {"GROW_PLANT", "GROW_GROUND", "GENERATE_WATER", "IMPORT_TREEGEN"} and not bool(op_params.get("add_to_palette", False)) and not bool(op_params.get("save_asset", False)))
                )
                has_ext = bool(isinstance(res, dict) and res.get("external_effects")) and not is_pure_disk_export
                if undo_journal is not None and (not is_pure_add or has_ext):
                    def _rb_mark_partial(k=op_kind, n=op_name):
                        raise RuntimeError(f"v4.0.0 {k}/{n} performed in-place or external edits requiring checkpoint recovery")
                    undo_journal.append(_rb_mark_partial)
            _raise_if_failed(op_kind, op_copy, res, context=live_ctx)
            if op_kind in {"puppet_25d_ops", "rig_anim_studio_ops"} and isinstance(res, dict):
                alias_k = (op_copy.get("parameters") or {}).get("alias")
                meas = res.get("measured") or {}
                created_arm_nm = meas.get("armature") or meas.get("puppet_armature")
                if alias_k and created_arm_nm and created_arm_nm in live_scene.objects:
                    aliases[str(alias_k).lstrip("$")] = live_scene.objects[created_arm_nm]
            if op_kind == "gsplat_rig_ops" and isinstance(res, dict):
                alias_k = (op_copy.get("parameters") or {}).get("alias")
                meas = res.get("measured") or {}
                created_sp_nm = meas.get("splat_object")
                if alias_k and created_sp_nm and created_sp_nm in live_scene.objects:
                    aliases[str(alias_k).lstrip("$")] = live_scene.objects[created_sp_nm]
            if op_kind == "painterly_foliage_ops" and isinstance(res, dict):
                alias_k = (op_copy.get("parameters") or {}).get("alias")
                meas = res.get("measured") or {}
                created_pf_nm = (meas.get("root_object") if op_name == "CREATE_TREE" else None) or meas.get("object")
                if alias_k and created_pf_nm and created_pf_nm in live_scene.objects:
                    aliases[str(alias_k).lstrip("$")] = live_scene.objects[created_pf_nm]
            if op_kind == "crowd_studio_ops" and isinstance(res, dict):
                alias_k = (op_copy.get("parameters") or {}).get("alias")
                meas = res.get("measured") or {}
                created_cr_nm = meas.get("crowd_object")
                if alias_k and created_cr_nm and created_cr_nm in live_scene.objects:
                    aliases[str(alias_k).lstrip("$")] = live_scene.objects[created_cr_nm]
            if op_kind == "painterly_studio_ops" and isinstance(res, dict):
                alias_k = (op_copy.get("parameters") or {}).get("alias")
                meas = res.get("measured") or {}
                shells_l = meas.get("shells") or ()
                created_sh_nm = shells_l[0].get("shell_object") if (shells_l and isinstance(shells_l[0], dict)) else None
                if alias_k and created_sh_nm and created_sh_nm in live_scene.objects:
                    aliases[str(alias_k).lstrip("$")] = live_scene.objects[created_sh_nm]
            if op_kind == "treegen_studio" and isinstance(res, dict):
                alias_k = (op_copy.get("parameters") or {}).get("alias")
                created_tg_nm = (res.get("details") or {}).get("object")
                if alias_k and created_tg_nm and created_tg_nm in live_scene.objects:
                    aliases[str(alias_k).lstrip("$")] = live_scene.objects[created_tg_nm]
            _record_receipt(receipts, "v400_live_ops", {"kind": op_kind, **(res if isinstance(res, dict) else {"result": res})})

    if receipts:
        ex["v300_live_receipts"] = receipts
    return receipts
