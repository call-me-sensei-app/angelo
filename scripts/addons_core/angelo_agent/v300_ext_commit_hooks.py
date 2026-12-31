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

    # 4.1: Sparse-Tiled APIC Liquid & Surface Bubbles staged live post-commit hooks
    if ex.get("v410_apic_liquid_builds"):
        from pathlib import Path as _Path
        from .studios.apic_fluid.ops import materialize_apic_liquid_object
        from .studios.apic_fluid.usd_export import write_animated_mesh_usdc
        from .studios.sim_cache.store import MANIFEST_NAME, SimCacheStore
        from .v300_path_guard import require_write_path, safe_filename
        for item in ex["v410_apic_liquid_builds"]:
            before_objs = set(live_scene.objects)
            before_ngs = set(bpy.data.node_groups)
            before_mats = set(bpy.data.materials)
            res = dict(item["res"])
            written_disk = []
            if item.get("cache_seq") and item.get("build_mesh") and item.get("frame_meshes") and item.get("out_root"):
                store = SimCacheStore(require_write_path(item["out_root"]))
                sname = safe_filename(item["name"], fallback="liquid")
                ldir = store.domain_dir("LIQUID", sname)
                require_write_path(ldir)
                ldir.mkdir(parents=True, exist_ok=True)
                usdc_path = ldir / f"{sname}.usdc"
                existed_usdc = usdc_path.exists()
                usdc_info = write_animated_mesh_usdc(
                    usdc_path, item["frame_meshes"], prim_path=f"/{sname}",
                    fps=res.get("fps", 24.0), frame_start=res.get("frame_start", 1),
                )
                if usdc_info is not None:
                    res["usdc"] = usdc_info
                    if not existed_usdc:
                        written_disk.append(str(usdc_path))
                    mpath = ldir / MANIFEST_NAME
                    existed_m = mpath.exists()
                    store.write_manifest(
                        "LIQUID", sname, params=item.get("params") or {}, frame_files=[usdc_path],
                        frame_start=res.get("frame_start", 1), fps=res.get("fps", 24.0),
                        backend=res.get("backend", "CPU"), sample_count=len(item["frame_meshes"]),
                        extra={"solver_mode": "APIC_SPARSE", "preset": res.get("preset", "CUSTOM")},
                    )
                    if not existed_m:
                        written_disk.append(str(mpath))
            lobj, cobj = materialize_apic_liquid_object(
                live_scene, item["name"], res,
                build_mesh=bool(item.get("build_mesh", True)),
                spawn_container=bool(item.get("spawn_container", False)),
                return_container=True,
            )
            added = [o for o in live_scene.objects if o not in before_objs]
            record_remove_objects(undo_journal, added,
                                  extra_materials=[m for m in bpy.data.materials if m not in before_mats],
                                  extra_node_groups=[g for g in bpy.data.node_groups if g not in before_ngs])
            if undo_journal is not None and written_disk:
                def _rb_apic_disk(paths=list(written_disk)):
                    for fp_s in reversed(paths):
                        try:
                            p_del = _Path(fp_s)
                            if p_del.is_file() and not p_del.is_symlink():
                                p_del.unlink()
                        except OSError:
                            pass
                undo_journal.append(_rb_apic_disk)
            alias_k = item.get("alias")
            if alias_k and lobj is not None:
                aliases[str(alias_k).lstrip("$")] = lobj
            op_ref = item.get("op_result_ref")
            if isinstance(op_ref, dict):
                op_ref["usdc"] = res.get("usdc")
                op_ref["object_handle"] = lobj.name if lobj is not None else op_ref.get("object_handle")
                op_ref["container_object"] = cobj.name if cobj is not None else None
            _record_receipt(receipts, "v410_apic_liquid_builds", {
                "object": lobj.name if lobj is not None else None,
                "container_object": cobj.name if cobj is not None else None,
                "particles": int(res.get("particle_count", 0)),
                "active_tiles": int(res.get("active_tiles", 0)),
                "backend": res.get("backend", "CPU"),
                "usdc": res.get("usdc"),
            })

    if ex.get("v410_surface_bubble_builds"):
        from pathlib import Path as _Path
        from .studios.apic_fluid.usd_export import (
            build_surface_bubbles_material,
            materialize_static_mesh_frame,
            materialize_usdc_animated_mesh,
            write_animated_mesh_usdc,
        )
        from .studios.sim_cache.store import MANIFEST_NAME, SimCacheStore
        from .v300_path_guard import require_write_path, safe_filename
        for item in ex["v410_surface_bubble_builds"]:
            parent_o = _live(originals, aliases, live_scene, item.get("parent_name", ""))
            before_objs = set(live_scene.objects)
            before_ngs = set(bpy.data.node_groups)
            before_mats = set(bpy.data.materials)
            usdc_info = None
            written_disk = []
            frames_out = item.get("frames_out") or []
            if item.get("cache_seq") and len(frames_out) > 1 and item.get("out_root"):
                store = SimCacheStore(require_write_path(item["out_root"]))
                sname = safe_filename(item["name"], fallback="bubbles")
                bdir = store.domain_dir("LIQUID", sname)
                require_write_path(bdir)
                bdir.mkdir(parents=True, exist_ok=True)
                usdc_path = bdir / f"{sname}.usdc"
                existed_u = usdc_path.exists()
                usdc_info = write_animated_mesh_usdc(
                    usdc_path, frames_out, prim_path=f"/{sname}",
                    fps=item.get("fps", 24.0), frame_start=item.get("frame_start", 1),
                )
                if usdc_info is not None:
                    if not existed_u:
                        written_disk.append(str(usdc_path))
                    mpath = bdir / MANIFEST_NAME
                    existed_m = mpath.exists()
                    store.write_manifest(
                        "LIQUID", sname, params=item.get("params") or {}, frame_files=[usdc_path],
                        frame_start=item.get("frame_start", 1), fps=item.get("fps", 24.0),
                        backend="NUMPY", sample_count=len(frames_out),
                        extra={"bubble_mode": "SURFACE_BUBBLES"},
                    )
                    if not existed_m:
                        written_disk.append(str(mpath))
            mat = build_surface_bubbles_material(item["name"], preset_name=item.get("preset_name", "ESPRESSO_POUR"))
            bobj = None
            if usdc_info and usdc_info.get("usdc_path") and _Path(usdc_info["usdc_path"]).is_file():
                bobj = materialize_usdc_animated_mesh(
                    live_scene, item["name"], usdc_info["usdc_path"], mat,
                    attach_smooth_shade=True, parent=parent_o,
                )
            if bobj is None and frames_out:
                bobj = materialize_static_mesh_frame(live_scene, item["name"], frames_out[-1], mat, parent=parent_o)
            if bobj is not None:
                bobj["angelo_sim_domain"] = "LIQUID"
                bobj["angelo_bubble_mode"] = "SURFACE_BUBBLES"
                bobj["angelo_sim_is_sequence"] = bool(usdc_info and usdc_info.get("usdc_path"))
                if usdc_info and usdc_info.get("usdc_path"):
                    bobj["angelo_sim_cache_path"] = str(usdc_info["usdc_path"])
            added = [o for o in live_scene.objects if o not in before_objs]
            record_remove_objects(undo_journal, added,
                                  extra_materials=[m for m in bpy.data.materials if m not in before_mats],
                                  extra_node_groups=[g for g in bpy.data.node_groups if g not in before_ngs])
            if undo_journal is not None and written_disk:
                def _rb_bub_disk(paths=list(written_disk)):
                    for fp_s in reversed(paths):
                        try:
                            p_del = _Path(fp_s)
                            if p_del.is_file() and not p_del.is_symlink():
                                p_del.unlink()
                        except OSError:
                            pass
                undo_journal.append(_rb_bub_disk)
            alias_k = item.get("alias")
            if alias_k and bobj is not None:
                aliases[str(alias_k).lstrip("$")] = bobj
            op_ref = item.get("op_result_ref")
            if isinstance(op_ref, dict):
                op_ref["usdc"] = usdc_info
                op_ref["object_handle"] = bobj.name if bobj is not None else None
            _record_receipt(receipts, "v410_surface_bubble_builds", {
                "object": bobj.name if bobj is not None else None,
                "frames": len(frames_out), "usdc": usdc_info,
            })

    # 4.0: Whitewater & Animated OpenVDB Sequence live post-commit hooks
    if ex.get("v400_whitewater_builds"):
        from .studios.sim_cache.ops import materialize_whitewater_layers
        for item in ex["v400_whitewater_builds"]:
            parent_o = _live(originals, aliases, live_scene, item.get("parent_name", ""))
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
            alias_k = item.get("alias")
            if alias_k and ww_obj is not None:
                aliases[str(alias_k).lstrip("$")] = ww_obj
            _record_receipt(receipts, "v400_whitewater_builds", {"object": ww_obj.name, "particles": int(len(item["pos"]))})

    if ex.get("v400_vdb_seq_builds"):
        from .fluid_vdb_coupling import export_sparse_smoke_vdb_sequence, materialize_smoke_vdb_volume
        for item in ex["v400_vdb_seq_builds"]:
            before_objs = set(live_scene.objects)
            before_mats = set(bpy.data.materials)
            seq_info = export_sparse_smoke_vdb_sequence(
                item["frame_grids"], item["domain_size_m"], item["out_dir"],
                prefix=item["name"], frame_start=item["frame_start"], fps=item["fps"],
                params=item["params"], backend=str(item.get("backend") or "NUMPY"),
                domain_min=item.get("domain_min"),
                voxel_size_m=item.get("voxel_size_m"),
                include_flame=bool(item.get("include_flame", True)),
            )
            if not seq_info or not seq_info.get("first_vdb_path"):
                raise RefusalError(
                    f"fluid_vdb_sequence failed to export VDB sequence for {item.get('name', 'domain')!r}",
                    code="INTERNAL_ERROR",
                )
            vol_obj = materialize_smoke_vdb_volume(
                live_scene, item["name"], seq_info["first_vdb_path"], item["domain_size_m"],
                blackbody=bool(item.get("blackbody", False)),
                is_sequence=True, frame_duration=seq_info["frame_count"], frame_start=item["frame_start"],
                domain_min=item.get("domain_min"),
                is_steam=bool(item.get("is_steam", False)),
            )
            if bool(item.get("fast_volume_shading", False)) and vol_obj is not None:
                if hasattr(vol_obj, "visible_shadow"):
                    vol_obj.visible_shadow = False
                cyc = getattr(live_scene, "cycles", None)
                if cyc is not None:
                    prev_b = int(getattr(cyc, "volume_bounces", 0)) if hasattr(cyc, "volume_bounces") else None
                    prev_sr = float(getattr(cyc, "volume_step_rate", 1.0)) if hasattr(cyc, "volume_step_rate") else None
                    if undo_journal is not None and (prev_b is not None or prev_sr is not None):
                        def _rb_fast_vol(sc=live_scene, pb=prev_b, psr=prev_sr):
                            c = getattr(sc, "cycles", None)
                            if c is not None:
                                if pb is not None and hasattr(c, "volume_bounces"):
                                    c.volume_bounces = pb
                                if psr is not None and hasattr(c, "volume_step_rate"):
                                    c.volume_step_rate = psr
                        undo_journal.append(_rb_fast_vol)
                    if hasattr(cyc, "volume_bounces"):
                        cyc.volume_bounces = 0
                    if hasattr(cyc, "volume_step_rate"):
                        cyc.volume_step_rate = 4.0
            added = [o for o in live_scene.objects if o not in before_objs]
            record_remove_objects(undo_journal, added,
                                  extra_materials=[m for m in bpy.data.materials if m not in before_mats])
            alias_k = item.get("alias")
            if alias_k and vol_obj is not None:
                aliases[str(alias_k).lstrip("$")] = vol_obj
            op_ref = item.get("op_result_ref")
            if isinstance(op_ref, dict):
                op_ref["planned"] = False
                op_ref["vdb_dir"] = seq_info.get("vdb_dir")
                op_ref["first_vdb_path"] = seq_info.get("first_vdb_path")
                op_ref["frame_count"] = seq_info.get("frame_count")
                op_ref["object_handle"] = vol_obj.name if vol_obj is not None else None
            _record_receipt(receipts, "v400_vdb_seq_builds", {"object": vol_obj.name, **seq_info})

    if ex.get("v410_sim_cache_relocates") or ex.get("v410_sim_cache_clears") or ex.get("v400_live_ops"):
        from .v400_live_commit_hooks import apply_v400_live_hooks
        apply_v400_live_hooks(ex, live_scene, originals, aliases, record_remove_objects, undo_journal, receipts, _live, _record_receipt)

    if receipts:
        ex["v300_live_receipts"] = receipts
    return receipts
