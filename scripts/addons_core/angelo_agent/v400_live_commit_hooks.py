# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post-commit live hooks for Angelo v4.0.0–v4.1.0 studio actions and simulation cache relocation."""

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None


def apply_v400_live_hooks(ex, live_scene, originals, aliases, record_remove_objects, undo_journal, receipts, live_fn, record_fn):
    """Execute queued v4.0.0/v4.1.0 live post-commit operations with full Undo rollback and receipts."""
    if ex.get("v410_sim_cache_relocates"):
        from .studios.sim_cache.ops import remap_scene_sim_cache_paths
        from .studios.sim_cache.store import SimCacheStore
        for item in ex["v410_sim_cache_relocates"]:
            res = SimCacheStore(item["root"]).relocate(item["dst"], domain=item.get("domain", "ALL"))
            remapped, remapped_cfs = remap_scene_sim_cache_paths(
                live_scene, res.get("path_map") or {}, undo_journal=undo_journal,
            )
            res["remapped_objects"] = remapped
            res["remapped_cachefiles"] = remapped_cfs
            op_ref = item.get("op_result_ref")
            if isinstance(op_ref, dict):
                op_ref.update(res)
                op_ref["planned"] = False
            record_fn(receipts, "v410_sim_cache_relocates", res)

    if ex.get("v410_sim_cache_clears"):
        from .studios.sim_cache.store import SimCacheStore
        for item in ex["v410_sim_cache_clears"]:
            res = SimCacheStore(item["root"]).clear(
                domain=item.get("domain", "ALL"), sim_name=item.get("sim_name", ""),
            )
            op_ref = item.get("op_result_ref")
            if isinstance(op_ref, dict):
                op_ref.update(res)
                op_ref["planned"] = False
            record_fn(receipts, "v410_sim_cache_clears", res)

    # 4.0: Unified transactional post-commit executor for all staged v4.0.0 studio actions
    if not ex.get("v400_live_ops"):
        return

    from .action_v400_registry import (
        _READ_ONLY_V400_OPS,
        _raise_if_failed,
        dispatch_v400_live,
        resolve_v400_operation_refs,
    )

    class _LiveV400Context:
        is_live_card = True
        is_read_only = False

        def __init__(self, scene, uj, resolver=None):
            self.scene = scene
            self.view_layer = scene.view_layers[0] if getattr(scene, "view_layers", None) else None
            self.active_object = getattr(getattr(self.view_layer, "objects", None), "active", None)
            self.selected_objects = [o for o in scene.objects if o.select_get()] if bpy is not None else []
            self.undo_journal = uj
            self.disk_journal = []
            self._resolver = resolver

        def resolve(self, ref):
            if self._resolver is not None:
                o = self._resolver(ref)
                if o is not None:
                    return o
            return self.scene.objects.get(ref) if (self.scene is not None and isinstance(ref, str)) else None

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

    def _obj_uid(o):
        uid = getattr(o, "session_uid", None)
        return int(uid) if isinstance(uid, int) else id(o)

    created_uids_in_program = set()
    for item in ex["v400_live_ops"]:
        if item["operation"].get("kind") == "hair_salon_ops":
            raw_p = item["operation"].get("parameters") or {}
            for rk in ("target", "head_object"):
                rv = raw_p.get(rk)
                if isinstance(rv, str) and rv.strip().startswith("$"):
                    ak = rv.strip().lstrip("$")
                    if rv.strip() not in aliases and ak not in aliases and f"${ak}" not in aliases:
                        from .refusal_codes import RefusalError
                        raise RefusalError(f"Unresolved alias {rv!r} for hair_salon_ops", code="STALE_DEPENDENCY")
        op_copy = resolve_v400_operation_refs(
            item["operation"],
            lambda ref: live_fn(originals, aliases, live_scene, ref),
        )
        op_kind = op_copy["kind"]
        op_name = str(
            (op_copy.get("parameters") or {}).get("operation")
            or (op_copy.get("parameters") or {}).get("action")
            or ""
        ).upper()
        before_objs = set(live_scene.objects)
        before_all_uids = {_obj_uid(o) for o in bpy.data.objects} if bpy is not None else {_obj_uid(o) for o in before_objs}
        before_colls = set(bpy.data.collections) if bpy is not None else set()
        before_meshes = set(bpy.data.meshes) if bpy is not None else set()
        before_pcs = set(bpy.data.pointclouds) if (bpy is not None and hasattr(bpy.data, "pointclouds")) else set()
        before_arms = set(bpy.data.armatures) if bpy is not None else set()
        before_curves = set(bpy.data.curves) if bpy is not None else set()
        before_hair_curves = set(bpy.data.hair_curves) if (bpy is not None and hasattr(bpy.data, "hair_curves")) else set()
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
        live_ctx = _LiveV400Context(
            live_scene, undo_journal,
            resolver=lambda ref: live_fn(originals, aliases, live_scene, ref),
        )
        live_ctx.staged_aliases = aliases
        live_ctx.staged_originals = originals
        live_ctx.staged_extras = ex
        live_ctx.staged_hair_auth = item.get("hair_auth")
        live_ctx.program_created_uids = created_uids_in_program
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
            newly_alloc = [o for o in bpy.data.objects if _obj_uid(o) not in before_all_uids] if bpy is not None else added_objs
            created_uids_in_program.update(_obj_uid(o) for o in newly_alloc)
            extra_mats = [m for m in bpy.data.materials if m not in before_mats] if bpy is not None else []
            extra_ngs = [g for g in bpy.data.node_groups if g not in before_ngs] if bpy is not None else []
            rb_objs = newly_alloc if (op_kind == "hair_salon_ops" and bpy is not None) else added_objs
            record_remove_objects(undo_journal, rb_objs, extra_materials=extra_mats, extra_node_groups=extra_ngs)
            op_params = op_copy.get("parameters") or {}
            is_blend_compact_in_place = op_kind == "blend_compact_ops" and bool(op_params.get("in_place", False))
            if undo_journal is not None and bpy is not None and not is_blend_compact_in_place:
                added_acts = [a.name for a in bpy.data.actions if a not in before_actions]
                added_imgs = [im.name for im in bpy.data.images if im not in before_imgs]
                added_mes = [m.name for m in bpy.data.meshes if m not in before_meshes]
                added_pcs = [pc.name for pc in getattr(bpy.data, "pointclouds", ()) if pc not in before_pcs]
                added_arms = [ar.name for ar in bpy.data.armatures if ar not in before_arms]
                added_crvs = [cr.name for cr in bpy.data.curves if cr not in before_curves]
                added_hcrvs = [hc.name for hc in getattr(bpy.data, "hair_curves", ()) if hc not in before_hair_curves]
                added_colls = [c.name for c in bpy.data.collections if c not in before_colls]
                if added_acts or added_imgs or added_mes or added_pcs or added_arms or added_crvs or added_hcrvs or added_colls:
                    def _rb_v400_ids(anms=added_acts, inms=added_imgs, mnms=added_mes, pcnms=added_pcs, armnms=added_arms, crnms=added_crvs, hcnms=added_hcrvs, cnms=added_colls):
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
                        for hcn in hcnms:
                            hc = getattr(bpy.data, "hair_curves", None)
                            blk = hc.get(hcn) if hc is not None else None
                            if blk is not None and blk.users == 0:
                                hc.remove(blk)
                        for cn in cnms:
                            co = bpy.data.collections.get(cn)
                            if co is not None and len(co.objects) == 0 and len(co.children) == 0:
                                bpy.data.collections.remove(co)
                    undo_journal.append(_rb_v400_ids)
            if undo_journal is not None and live_ctx.disk_journal:
                from pathlib import Path as _Path
                import shutil as _shutil
                written_paths = list(live_ctx.disk_journal)

                def _rb_disk_files(paths=written_paths):
                    for fp_s in reversed(paths):
                        try:
                            if callable(fp_s):
                                fp_s()
                                continue
                            p_del = _Path(fp_s)
                            if p_del.is_symlink():
                                continue
                            if p_del.is_file():
                                p_del.unlink()
                            elif p_del.is_dir():
                                _shutil.rmtree(p_del, ignore_errors=True)
                        except (OSError, RuntimeError, TypeError, ValueError):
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
            is_pure_disk_export = (
                (op_kind == "blend_compact_ops" and not is_blend_compact_in_place and bool(live_ctx.disk_journal))
                or (op_kind == "hair_salon_ops" and op_name == "GUIDE_CAGE_RENDER_4VIEW" and bool(live_ctx.disk_journal))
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
        if op_kind == "hair_salon_ops" and isinstance(res, dict):
            alias_k = (op_copy.get("parameters") or {}).get("alias")
            bound_obj = res.pop("_live_root_obj", None)
            if bound_obj is None:
                created_hs_nm = res.get("root_object") or (res.get("details") or {}).get("root_object")
                if created_hs_nm:
                    from .studios.hair_salon.guide_cage_scene import resolve_live_or_staged_obj as _res_hs
                    bound_obj = _res_hs(live_ctx, live_scene, created_hs_nm)
            if bound_obj is not None and alias_k:
                ak = str(alias_k).lstrip("$")
                prev_ak = next((k for k, v in aliases.items() if not isinstance(v, str) and v == bound_obj), None)
                if prev_ak is not None:
                    from .program_collection_guard import staged_alias_membership as _staged_mem
                    ex.setdefault("memberships", {})[f"${ak}"] = _staged_mem(ex, f"${str(prev_ak).lstrip('$')}")
                aliases[ak] = bound_obj
        record_fn(receipts, "v400_live_ops", {"kind": op_kind, **(res if isinstance(res, dict) else {"result": res})})
