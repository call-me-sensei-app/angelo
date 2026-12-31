# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Transactional post-commit hooks for v4.1.0 Coupled Airflow caches, Flow View & Simulation Pipeline NodeTrees."""

import json
from pathlib import Path
import uuid

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from .deformable_solver_spec import DEFORMABLE_META_PROP
from .v300_commit_helpers import _record_receipt
from .v300_path_guard import require_write_path


def _rewrite_deformable_cache_paths(live_scene, stale_paths, dst_p_str, rewritten):
    """Rewrite staged cache paths in live mesh DEFORMABLE_META_PROP while preserving matching post_refine_digest."""
    if live_scene is None or not stale_paths:
        return rewritten
    from .studios.ipc_refine.backup import REFINE_META_PROP, _mesh_digest
    for lo in list(getattr(live_scene, "objects", ())):
        me_d = getattr(lo, "data", None)
        if me_d is None or DEFORMABLE_META_PROP not in me_d:
            continue
        raw_m = str(me_d[DEFORMABLE_META_PROP])
        try:
            md = json.loads(raw_m)
        except (ValueError, TypeError):
            continue
        ca = md.get("coupled_airflow") if isinstance(md, dict) else None
        if not (isinstance(ca, dict) and str(ca.get("cache_path") or "") in stale_paths):
            continue
        raw_rm, rm_doc, digest_matched = None, None, False
        if REFINE_META_PROP in me_d:
            raw_rm = str(me_d[REFINE_META_PROP])
            try:
                rm_doc = json.loads(raw_rm)
                if isinstance(rm_doc, dict) and rm_doc.get("post_refine_digest"):
                    digest_matched = (str(rm_doc["post_refine_digest"]) == _mesh_digest(lo))
            except Exception:
                rm_doc = None
        rewritten.append((me_d, raw_m, raw_rm if digest_matched else None))
        ca["cache_path"] = dst_p_str
        me_d[DEFORMABLE_META_PROP] = json.dumps(md)
        if digest_matched and isinstance(rm_doc, dict):
            rm_doc["post_refine_digest"] = _mesh_digest(lo)
            me_d[REFINE_META_PROP] = json.dumps(rm_doc)
    return rewritten


def _rollback_deformable_rewrites(rewritten):
    from .studios.ipc_refine.backup import REFINE_META_PROP
    failures = []
    for mesh, old_m, old_rm in reversed(rewritten):
        try:
            mesh[DEFORMABLE_META_PROP] = old_m
            if old_rm is not None:
                mesh[REFINE_META_PROP] = old_rm
        except Exception as err:
            failures.append(str(err))
    if failures:
        raise RuntimeError(", ".join(failures))


def publish_staged_airflow_cache(air_stage, live_scene, ex, undo_journal, published_cache_map):
    """Atomically publish a staged AGAF cache to live disk, rewrite DEFORMABLE_META_PROP & register full rollback."""
    if not (isinstance(air_stage, dict) and air_stage.get("tmp_path")):
        return False
    from .studios.airflow.cache import (
        AirflowCacheError, atomic_publish_staged_file, cleanup_rollback_token, restore_previous_file,
    )
    from .studios.airflow.ops import _resolve_cache_path, record_scene_cache_path

    tmp_p = Path(str(air_stage["tmp_path"]))
    if not tmp_p.is_file():
        raise AirflowCacheError(f"Staged airflow cache file missing at commit: {tmp_p}")
    air_keys = ("angelo_airflow_cache_v1", "angelo_airflow_cache_doc", "angelo_airflow_scene_uid")
    prev_air_meta = {k: (k in live_scene, live_scene.get(k)) for k in air_keys} if live_scene is not None else {}

    from .studios.sim_pipeline.executor_rollback import restore_scene_air_props

    rewritten = []
    publication = None

    def rollback():
        errors = []
        try:
            _rollback_deformable_rewrites(rewritten)
        except Exception as exc:
            errors.append(exc)
        if publication is not None:
            existed, token = publication
            try:
                if existed:
                    restore_previous_file(dst_p, token)
                else:
                    dst_p.unlink(missing_ok=True)
            except Exception as exc:
                errors.append(exc)
        try:
            restore_scene_air_props(live_scene, prev_air_meta)
        except Exception as exc:
            errors.append(exc)
        if errors:
            raise AirflowCacheError("; ".join(map(str, errors))) from errors[0]

    try:
        explicit = str(air_stage.get("explicit_path") or "").strip() or None
        dst_p = _resolve_cache_path(live_scene, explicit, staged=False)
        if explicit:
            dst_p = require_write_path(str(dst_p))
        stale_paths = set()
        for key in (tmp_p, air_stage.get("dest_path"), air_stage.get("orig_cache_path")):
            if key:
                stale_paths.update((str(key), str(Path(key).resolve())))
        publication = atomic_publish_staged_file(tmp_p, dst_p)
        record_scene_cache_path(live_scene, str(dst_p))
        _rewrite_deformable_cache_paths(live_scene, stale_paths, str(dst_p), rewritten)
        published_cache_map.update(dict.fromkeys(stale_paths, str(dst_p)))
        ex.setdefault("v300_published_airflow_rewrites", []).append((stale_paths, str(dst_p)))
        if undo_journal is not None:
            if publication[1]:
                ex.setdefault("v300_commit_success_cleanups", []).append(
                    lambda token=publication[1]: cleanup_rollback_token(token))
            undo_journal.append(rollback)
        else:
            cleanup_rollback_token(publication[1])
        return True
    except Exception as exc:
        try:
            rollback()
        except Exception as err:
            raise AirflowCacheError(f"{exc} (rollback errors: {err})") from exc
        raise


def apply_flow_view_and_pipeline_hooks(ex, live_scene, undo_journal, receipts, published_cache_map):
    """Apply deferred Flow View clear/overlay, scene prop syncs & AngeloSimNodeTree sync with complete rollback."""
    if ex.get("v300_flow_view_clear") and live_scene is not None:
        from .studios.airflow.flow_view import disable_flow_view_overlay
        from .studios.airflow.flow_view_bake import (
            _purge_unlinked_owned, _unlink_owned_from_scene, restore_overlay_state, snapshot_overlay_state,
        )
        prev_ov = snapshot_overlay_state()
        cleared_records, removed_names = [], []
        for obj in [o for o in list(live_scene.objects) if "angelo_flow_view" in o]:
            removed_names.append(obj.name)
            cols = _unlink_owned_from_scene(live_scene, obj, defer_purge=(undo_journal is not None))
            if undo_journal is not None:
                cleared_records.append((obj.name, [c.name for c in cols]))
        disable_flow_view_overlay()
        if undo_journal is not None:
            def _rb_fv_clear(recs=cleared_records, sc=live_scene, pov=prev_ov):
                for onm, cnames in recs:
                    o = bpy.data.objects.get(onm) if bpy is not None else None
                    if o is None: continue
                    for cnm in cnames:
                        col = sc.collection if (sc is not None and cnm == sc.collection.name) else bpy.data.collections.get(cnm)
                        if col is not None and col.objects.get(o.name) is None:
                            col.objects.link(o)
                restore_overlay_state(pov, scene=sc)
            undo_journal.append(_rb_fv_clear)
            ex.setdefault("v300_commit_success_cleanups", []).append(
                lambda recs=cleared_records: [_purge_unlinked_owned(bpy.data.objects.get(onm)) for onm, _ in recs]
            )
        _record_receipt(receipts, "v300_flow_view_clear", {
            "removed_objects": removed_names, "removed_count": len(removed_names), "overlay_disabled": True,
        })

    fv_ov = ex.get("v300_flow_view_overlay")
    if isinstance(fv_ov, dict):
        from .studios.airflow.flow_view import disable_flow_view_overlay, enable_flow_view_overlay
        from .studios.airflow.flow_view_bake import restore_overlay_state, snapshot_overlay_state
        prev_ov2 = snapshot_overlay_state()
        if str(fv_ov.get("mode") or "OFF").upper() == "OFF":
            disable_flow_view_overlay()
            if undo_journal is not None:
                undo_journal.append(lambda pov=prev_ov2, sc=live_scene: restore_overlay_state(pov, scene=sc))
            _record_receipt(receipts, "v300_flow_view_overlay", {"mode": "OFF"})
        elif fv_ov.get("cache_path"):
            ov_cpath = published_cache_map.get(str(fv_ov["cache_path"]), str(fv_ov["cache_path"]))
            if not Path(ov_cpath).is_file() and live_scene is not None and "angelo_airflow_cache_v1" in live_scene:
                cand_live = str(live_scene["angelo_airflow_cache_v1"])
                if Path(cand_live).is_file():
                    ov_cpath = cand_live
            ov_r = enable_flow_view_overlay(
                ov_cpath, frame=int(fv_ov.get("frame", 1)), mode=fv_ov["mode"],
                axis=fv_ov.get("axis", "Y"), fraction=float(fv_ov.get("fraction", 0.5)),
                count=int(fv_ov.get("count", 36)), expected_recipe_digest=fv_ov.get("expected_recipe_digest"),
                scene=live_scene, strict_frame=bool(fv_ov.get("strict_frame", False)),
            )
            if undo_journal is not None:
                undo_journal.append(lambda pov=prev_ov2, sc=live_scene: restore_overlay_state(pov, scene=sc))
            _record_receipt(receipts, "v300_flow_view_overlay", ov_r)

    prev_pipe_snap = None
    if ex.get("v300_sim_pipeline_sync") and live_scene is not None:
        from .studios.sim_pipeline.ir import read_scene_pipeline_ir, sync_ir_from_scene
        from .studios.sim_pipeline.node_tree import SCENE_TREE_PROP
        prev_pipe_snap = (
            read_scene_pipeline_ir(live_scene) or sync_ir_from_scene(live_scene),
            SCENE_TREE_PROP in live_scene,
            str(live_scene.get(SCENE_TREE_PROP) or ""),
        )

    for prop_name, raw_val in ex.get("v300_scene_prop_syncs") or ():
        if live_scene is not None:
            had_sp, prev_sp = prop_name in live_scene, live_scene.get(prop_name)
            live_scene[prop_name] = raw_val
            _record_receipt(receipts, "v300_scene_prop_syncs", {"scene": live_scene.name, "property": prop_name})
            if undo_journal is not None:
                def _rb_sp(sc=live_scene, pn=prop_name, h=had_sp, old=prev_sp):
                    if sc is not None:
                        if h: sc[pn] = old
                        elif pn in sc: del sc[pn]
                undo_journal.append(_rb_sp)

    if ex.get("v300_sim_pipeline_sync") and live_scene is not None:
        from .studios.sim_pipeline.node_tree import SCENE_TREE_PROP, sync_ir_to_nodetree
        nt_s = sync_ir_to_nodetree(live_scene)
        new_nt_name = getattr(nt_s, "name", "")
        if undo_journal is not None and prev_pipe_snap is not None:
            prev_ir_p, had_tp_p, old_tn_p = prev_pipe_snap
            def _rb_nt(sc=live_scene, pir=prev_ir_p, htp=had_tp_p, otn=old_tn_p, ntn=new_nt_name):
                if sc is None: return
                if htp and otn:
                    sc[SCENE_TREE_PROP] = otn
                    if pir is not None: sync_ir_to_nodetree(sc, ir=pir)
                else:
                    if SCENE_TREE_PROP in sc: del sc[SCENE_TREE_PROP]
                    if ntn and bpy is not None:
                        nt_rm = bpy.data.node_groups.get(ntn)
                        if nt_rm is not None and nt_rm.users == 0: bpy.data.node_groups.remove(nt_rm)
            undo_journal.append(_rb_nt)
        _record_receipt(receipts, "v300_sim_pipeline_sync", {"tree": new_nt_name})


def apply_post_link(stage, live_scene, undo_journal):
    """Post-link newly linked garment cache-path rewrites & Flow View replacements (shared-collection safe!)."""
    if live_scene is None or bpy is None:
        return
    ex = getattr(stage, "extras", None) or {}

    # 1. Rewrite staged cache paths on newly created & linked staged garments (keeping post_refine_digest valid!).
    for stale_paths, dst_p_str in ex.get("v300_published_airflow_rewrites") or ():
        rw_new = []
        if undo_journal is not None:
            undo_journal.append(lambda r=rw_new: _rollback_deformable_rewrites(r))
        _rewrite_deformable_cache_paths(live_scene, stale_paths, dst_p_str, rw_new)

    # 2. Replace old Flow View objects cleanly (never corrupting objects shared with another live scene!).
    pairs = list(ex.get("v300_flow_view_replacements") or ())
    if not pairs:
        fv_ov = ex.get("v300_flow_view_overlay")
        if isinstance(fv_ov, dict) and fv_ov.get("replace_name"):
            pairs = [(str(fv_ov.get("replace_name")), str(fv_ov.get("created_name") or ""))]
    if not pairs:
        return
    from .studios.airflow.flow_view_bake import _purge_unlinked_owned, _unlink_owned_from_scene
    for rep_raw, cre_raw in pairs:
        rep_nm, created_nm = str(rep_raw or "").strip(), str(cre_raw or "").strip()
        if not rep_nm:
            continue
        old_o = live_scene.objects.get(rep_nm)
        if old_o is None or "angelo_flow_view" not in old_o:
            continue
        new_o = live_scene.objects.get(created_nm) if (created_nm and created_nm != rep_nm) else None
        if new_o is None:
            dups = [o for o in list(live_scene.objects) if "angelo_flow_view" in o and o is not old_o and o.name.startswith(rep_nm + ".")]
            new_o = dups[0] if dups else None
        if new_o is None or new_o is old_o:
            continue
        shared_other_scene = any(sc is not live_scene and old_o.name in sc.objects for sc in getattr(bpy.data, "scenes", ()))
        if shared_other_scene:
            # Never rename or strip an object actively owned by a shared collection in another scene!
            old_cols = _unlink_owned_from_scene(live_scene, old_o, defer_purge=(undo_journal is not None))
            if undo_journal is not None and old_cols:
                cnames_sh = [c.name for c in old_cols]
                def _rb_sh(onm=old_o.name, cns=cnames_sh, sc=live_scene):
                    oo = bpy.data.objects.get(onm)
                    if oo is None: return
                    for cnm in cns:
                        col = sc.collection if (sc is not None and cnm == sc.collection.name) else bpy.data.collections.get(cnm)
                        if col is not None and col.objects.get(oo.name) is None: col.objects.link(oo)
                undo_journal.append(_rb_sh)
            continue
        prev_new_nm = new_o.name
        stash_nm = f"__angelo_fv_old_{uuid.uuid4().hex[:8]}"
        old_o.name = stash_nm  # Free rep_nm in bpy.data.objects BEFORE renaming new_o!
        old_cols = _unlink_owned_from_scene(live_scene, old_o, defer_purge=(undo_journal is not None))
        new_o.name = rep_nm
        if undo_journal is not None:
            cnames_rep = [c.name for c in old_cols]
            def _rb_rep(snm=stash_nm, cns=cnames_rep, rnm=rep_nm, pnn=prev_new_nm, sc=live_scene):
                d_o = bpy.data.objects.get(rnm)
                if d_o is not None: d_o.name = pnn
                oo = bpy.data.objects.get(snm)
                if oo is not None:
                    oo.name = rnm
                    for cnm in cns:
                        col = sc.collection if (sc is not None and cnm == sc.collection.name) else bpy.data.collections.get(cnm)
                        if col is not None and col.objects.get(oo.name) is None: col.objects.link(oo)
            undo_journal.append(_rb_rep)
            ex.setdefault("v300_commit_success_cleanups", []).append(
                lambda snm=stash_nm: _purge_unlinked_owned(bpy.data.objects.get(snm))
            )
