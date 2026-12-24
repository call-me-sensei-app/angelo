# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post-commit rollback, receipt sanitization, and pipeline/exchange live hooks for Angelo v3.0.0."""

from pathlib import Path

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from .v300_path_guard import require_write_path


def _safe_receipt(val):
    """Convert hook return values into JSON-safe plain Python structures (never retain Blender RNA pointers)."""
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


DEEP_EXR_CAMERA_CHAN_NAME = "camera_track.chan"
DEEP_EXR_MANIFEST_NAME = "compositor_exchange.json"


def deep_exr_frame_filenames(frame):
    """Canonical per-frame filenames shared by rollback planner and ``execute_deep_exr_exchange``."""
    f = int(frame)
    return {
        "deep_npz": f"deep_f{f:04d}.npz",
        "deep_scanline_exr": f"deep_scanline_f{f:04d}.exr",
        "beauty_multilayer_exr": f"beauty_multilayer_f{f:04d}.exr",
    }


def _planned_deep_exr_files(out_dir, scene, params):
    """Pre-compute exact target files written by ``execute_deep_exr_exchange`` (never scan unrelated files)."""
    planned = [
        require_write_path(out_dir / DEEP_EXR_CAMERA_CHAN_NAME),
        require_write_path(out_dir / DEEP_EXR_MANIFEST_NAME),
    ]
    if str((params or {}).get("operation") or "") == "EXPORT_DEEP_AND_COMP":
        raw_fs = params.get("frame_start")
        raw_fe = params.get("frame_end")
        fs = int(raw_fs) if raw_fs is not None else int(getattr(scene, "frame_start", 1))
        fe = int(raw_fe) if raw_fe is not None else int(getattr(scene, "frame_end", fs))
        if fe >= fs and (fe - fs + 1) <= 10000:
            for frame in range(fs, fe + 1):
                names = deep_exr_frame_filenames(frame)
                planned.append(require_write_path(out_dir / names["deep_npz"]))
                planned.append(require_write_path(out_dir / names["deep_scanline_exr"]))
                planned.append(require_write_path(out_dir / names["beauty_multilayer_exr"]))
    return planned


def _collect_deep_exr_written(res):
    """Collect exact written file paths from ``execute_deep_exr_exchange`` receipt (supports ``written_files``)."""
    paths = []
    if not isinstance(res, dict):
        return paths
    wf = res.get("written_files")
    if isinstance(wf, (list, tuple)):
        for fp in wf:
            if fp:
                paths.append(Path(fp))
    for key in ("manifest_path", "camera_chan", "multilayer_exr"):
        fp = res.get(key)
        if fp:
            paths.append(Path(fp))
    for key in ("deep_exr_files", "deep_sample_files", "multilayer_exr_files"):
        items = res.get(key)
        if isinstance(items, (list, tuple)):
            for fp in items:
                if fp:
                    paths.append(Path(fp))
    return list(dict.fromkeys(paths))


def _live(originals, aliases, live_scene, ref):
    if not ref:
        return None
    scene_objs = getattr(live_scene, "objects", None)
    data_objs = getattr(getattr(bpy, "data", None), "objects", None)
    return (
        originals.get(ref)
        or aliases.get(ref)
        or (scene_objs.get(ref) if scene_objs is not None else None)
        or (data_objs.get(ref) if data_objs is not None else None)
    )


def _record_remove_objects(undo_journal, objs, extra_actions=(), extra_materials=(), extra_node_groups=()):
    if undo_journal is None:
        return
    names = [o.name for o in (objs or ()) if o is not None]
    act_names = [a.name for a in extra_actions if a is not None]
    mat_names = [m.name for m in extra_materials if m is not None]
    ng_names = [g.name for g in extra_node_groups if g is not None]
    if not (names or act_names or mat_names or ng_names):
        return

    def _rb(ns=names, ans=act_names, mns=mat_names, ngs=ng_names):
        for nm in ns:
            o = bpy.data.objects.get(nm)
            if o is not None:
                data = o.data
                bpy.data.objects.remove(o, do_unlink=True)
                if data is not None and data.users == 0:
                    for col in (bpy.data.meshes, bpy.data.curves, bpy.data.hair_curves, bpy.data.armatures, bpy.data.volumes, bpy.data.lights, bpy.data.cameras):
                        if data.name in col:
                            col.remove(data)
                            break
        for an in ans:
            a = bpy.data.actions.get(an)
            if a is not None and a.users == 0:
                bpy.data.actions.remove(a)
        for mn in mns:
            m = bpy.data.materials.get(mn)
            if m is not None and m.users == 0:
                bpy.data.materials.remove(m)
        for gn in ngs:
            g = bpy.data.node_groups.get(gn)
            if g is not None and g.users == 0:
                bpy.data.node_groups.remove(g)
    undo_journal.append(_rb)


def apply_pipeline_hooks(stage, live_scene, originals, aliases, undo_journal, receipts, *, deferred_renders=None):
    """Apply live post-commit effects for USD, batch, Engine Link, Time Editor, Heavy Perf, Deep EXR, checkpoints & hooks."""
    ex = stage.extras

    # 11. Live OpenUSD stage authoring & scene sync
    if ex.get("v300_usd_ops"):
        from .usd_stage_ops import execute_usd_stage_op
        _ro_usd = {"INSPECT_STAGE", "INSPECT_TREE", "SYNC_TO_SCENE", "SYNC_INPLACE"}
        for params in ex["v300_usd_ops"]:
            before_objs = set(live_scene.objects)
            sp_raw = params.get("stage_path")
            sp_p = require_write_path(sp_raw) if (sp_raw and params.get("operation") not in _ro_usd) else None
            sp_ex, sp_old = (sp_p.is_file(), sp_p.read_bytes()) if (sp_p and sp_p.is_file() and not sp_p.is_symlink()) else (False, b"")
            xform_snap = [(o.name, o.matrix_world.copy(), o.hide_viewport, o.get("angelo_usd_prim_path"), o.get("angelo_usd_stage_path")) for o in live_scene.objects]
            usd_res = execute_usd_stage_op(params, scene=live_scene)
            added = [o for o in live_scene.objects if o not in before_objs]
            _record_remove_objects(undo_journal, added)
            _record_receipt(receipts, "v300_usd_ops", usd_res if usd_res is not None else {
                "operation": params.get("operation"), "stage_path": sp_raw, "added": [o.name for o in added],
            })
            if undo_journal is not None:
                def _rb_usd(p=sp_p, ex_f=sp_ex, old_b=sp_old, xs=xform_snap):
                    for nm, mw, hv, up, us in xs:
                        o = bpy.data.objects.get(nm)
                        if o is not None:
                            o.matrix_world, o.hide_viewport = mw, hv
                            for k, v in (("angelo_usd_prim_path", up), ("angelo_usd_stage_path", us)):
                                if v is None:
                                    o.pop(k, None)
                                else:
                                    o[k] = v
                    if p is not None:
                        if ex_f:
                            p.write_bytes(old_b)
                        elif p.is_file():
                            p.unlink()
                undo_journal.append(_rb_usd)

    # 12. Declarative Batch Pipeline Flow
    if ex.get("v300_batch_flows"):
        from .batch_pipeline_ops import run_batch_pipeline_live
        for params in ex["v300_batch_flows"]:
            batch_res = run_batch_pipeline_live(params)
            _record_receipt(receipts, "v300_batch_flows", batch_res)

    # 13. Engine asset live parameter updates & bridge exports
    if ex.get("v300_engine_param_updates"):
        from .engine_asset_ops import get_gn_input, set_gn_input
        for target_h, mod_name, ident, val in ex["v300_engine_param_updates"]:
            live = _live(originals, aliases, live_scene, target_h)
            if live is not None and mod_name in live.modifiers:
                mod = live.modifiers[mod_name]
                prev = get_gn_input(mod, ident)
                set_gn_input(mod, ident, val)
                live.update_tag()
                _record_receipt(receipts, "v300_engine_param_updates", {
                    "object": live.name, "modifier": mod_name, "identifier": ident, "value": val,
                })
                if undo_journal is not None:
                    oname = live.name
                    def _rb_ep(nm=oname, mn=mod_name, key=ident, old=prev):
                        o = bpy.data.objects.get(nm)
                        if o is not None and mn in o.modifiers and old is not None:
                            set_gn_input(o.modifiers[mn], key, old)
                            o.update_tag()
                    undo_journal.append(_rb_ep)
    if ex.get("v300_engine_bridges"):
        from .engine_asset_ops import planned_engine_bridge_files, write_engine_bridge_files
        for item in ex["v300_engine_bridges"]:
            live = _live(originals, aliases, live_scene, item["target"])
            if live is not None and item["modifier_name"] in live.modifiers:
                od = require_write_path(item["output_dir"])
                planned = planned_engine_bridge_files(
                    live.name, str(od), item["target_engine"], item["stream_glb"],
                )
                pre_snap = {p: p.read_bytes() for p in planned if p.is_file() and not p.is_symlink()}
                tracked = list(planned)
                if undo_journal is not None:
                    def _rb_eb(pf=pre_snap, wf=tracked):
                        for p in dict.fromkeys(wf):
                            if p in pf:
                                p.write_bytes(pf[p])
                            elif p.is_file() and not p.is_symlink():
                                p.unlink()
                    undo_journal.append(_rb_eb)
                bridge_res = write_engine_bridge_files(
                    live, live.modifiers[item["modifier_name"]],
                    str(od), item["target_engine"], item["stream_glb"], scene=live_scene,
                )
                for fp_w in (bridge_res.get("written_files") or (bridge_res.get("files") or {}).values()):
                    pw = Path(fp_w)
                    if pw not in tracked:
                        tracked.append(pw)
                _record_receipt(receipts, "v300_engine_bridges", bridge_res)

    # 14. Clip-based non-linear Time Editor
    if ex.get("v300_time_editor"):
        from .flesh_time_ops import execute_time_editor_live
        for params in ex["v300_time_editor"]:
            arm = _live(originals, aliases, live_scene, params["armature"])
            if arm is not None:
                live_p = dict(params)
                if live_p.get("face_mesh"):
                    fm = _live(originals, aliases, live_scene, live_p["face_mesh"])
                    if fm is not None:
                        live_p["face_mesh"] = fm.name
                if live_p.get("camera_object"):
                    co = _live(originals, aliases, live_scene, live_p["camera_object"])
                    if co is not None:
                        live_p["camera_object"] = co.name
                te_res = execute_time_editor_live(live_scene, arm, live_p, undo_journal=undo_journal)
                _record_receipt(receipts, "v300_time_editor", te_res)

    # 15. Heavy-scene proxy & sparse incremental undo
    if ex.get("v300_heavy_perf"):
        from .perf_deep_exr_ops import execute_heavy_scene_perf
        for params in ex["v300_heavy_perf"]:
            act = _live(originals, aliases, live_scene, params.get("active_object"))
            tgt = _live(originals, aliases, live_scene, params.get("target_object"))
            hp_res = execute_heavy_scene_perf(live_scene, params, active_obj=act, target_obj=tgt, undo_journal=undo_journal)
            _record_receipt(receipts, "v300_heavy_perf", hp_res)

    # 16. Deep EXR & external compositor camera/3D null exchange
    if ex.get("v300_deep_exr"):
        from .perf_deep_exr_ops import execute_deep_exr_exchange
        for item in ex["v300_deep_exr"]:
            od = require_write_path(item["params"]["output_dir"])
            planned = _planned_deep_exr_files(od, live_scene, item["params"])
            pre_snap = {p: p.read_bytes() for p in planned if p.is_file() and not p.is_symlink()}
            tracked = list(planned)
            if undo_journal is not None:
                def _rb_dexr(pf=pre_snap, wf=tracked):
                    for p in dict.fromkeys(wf):
                        if p in pf:
                            p.write_bytes(pf[p])
                        elif p.is_file() and not p.is_symlink():
                            p.unlink()
                undo_journal.append(_rb_dexr)
            nulls = [o for h in item["null_handles"] if (o := _live(originals, aliases, live_scene, h)) is not None]
            dexr_res = execute_deep_exr_exchange(live_scene, item["params"], nulls)
            for pw in _collect_deep_exr_written(dexr_res):
                if pw not in tracked:
                    tracked.append(pw)
            _record_receipt(receipts, "v300_deep_exr", dexr_res)

    # 17. Named Scene Checkpoints (SAVE / RESTORE / DELETE)
    if ex.get("v300_checkpoints"):
        from .scene_checkpoint_ops import execute_scene_checkpoint
        for cp_p in ex["v300_checkpoints"]:
            cp_res = execute_scene_checkpoint(live_scene, cp_p, undo_journal=undo_journal)
            _record_receipt(receipts, "v300_checkpoints", cp_res)

    # 18. Armature bone renames (Humanoid skeleton retargeting — record actual post-rename bone name!)
    for arm_ref, rmap in ex.get("v300_bone_renames") or ():
        live_arm = _live(originals, aliases, live_scene, arm_ref)
        if live_arm is None or live_arm.type != "ARMATURE":
            continue
        applied_pairs = []
        for old_n, new_n in rmap.items():
            b = live_arm.data.bones.get(old_n)
            if b is not None:
                b.name = new_n
                applied_pairs.append((b.name, old_n))
        if applied_pairs:
            _record_receipt(receipts, "v300_bone_renames", {
                "armature": live_arm.name,
                "renamed": [{"from": orig_n, "to": cur_n} for cur_n, orig_n in applied_pairs],
            })
        if undo_journal is not None and applied_pairs:
            aname = live_arm.name
            def _rb_br(nm=aname, pairs=applied_pairs):
                o = bpy.data.objects.get(nm)
                if o is not None and o.type == "ARMATURE":
                    for cur_n, orig_n in reversed(pairs):
                        b = o.data.bones.get(cur_n)
                        if b is not None:
                            b.name = orig_n
            undo_journal.append(_rb_br)

    # 18b. Deferred 4-view verification contact sheets & live neural deformer hooks
    for spath, ssize in ex.get("v300_verify_sheets") or ():
        vp = require_write_path(spath)
        if deferred_renders is not None:
            scene_uid = int(getattr(live_scene, "session_uid", 0) or 0)
            deferred_renders.append(("v300_verify_sheet", scene_uid, (str(vp), int(ssize))))
            continue
        from .agent_verify_ux import _render_4view_contact_sheet
        existed, prev_b = vp.is_file(), vp.read_bytes() if vp.is_file() else b""
        vs_res = _render_4view_contact_sheet(live_scene, str(vp), ssize)
        _record_receipt(receipts, "v300_verify_sheets", vs_res if vs_res is not None else {"path": str(vp), "size": ssize})
        if undo_journal is not None:
            def _rb_vs(path=vp, had=existed, old=prev_b):
                if had:
                    path.write_bytes(old)
                elif path.is_file():
                    path.unlink()
            undo_journal.append(_rb_vs)
    for target_h, arm_name, enabled in ex.get("v300_neural_live_hooks") or ():
        live = _live(originals, aliases, live_scene, target_h)
        if live is not None:
            from .neural_deformer_export import install_neural_live_hook
            prev_en = bool(live.get("angelo_neural_live_hook", False))
            prev_arm = live.get("angelo_neural_armature")
            nh_res = install_neural_live_hook(live, arm_name=arm_name, enabled=enabled)
            _record_receipt(receipts, "v300_neural_live_hooks", nh_res if nh_res is not None else {
                "object": live.name, "armature": arm_name, "enabled": enabled,
            })
            if undo_journal is not None:
                onm = live.name
                def _rb_nh(nm=onm, pe=prev_en, pa=prev_arm):
                    o = bpy.data.objects.get(nm)
                    if o is not None:
                        install_neural_live_hook(o, arm_name=pa, enabled=pe)
                        if pa is None:
                            o.pop("angelo_neural_armature", None)
                undo_journal.append(_rb_nh)
