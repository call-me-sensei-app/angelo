# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared v3.2.0 post-review, dry-run rollback, and receipt compaction helpers.

Extracted so ``blender_tools``, ``claude_outcomes``, ``program_commit_controller``,
``program_run``, and ``server_worker_session`` stay cleanly within the 500-line module limit.
"""

from pathlib import Path
import threading


def validate_preview_diagnostics(clean_p, *, aliases=None, consumed=None):
    """Validate ``post.preview`` against canonical ``angelo_view`` rules before commit (checking $aliases)."""
    from . import view_spec
    from .post_review_guide import _snap_view_resolution

    shading = clean_p.get("shading") or "SOLID"
    views = list(clean_p.get("views") or ["ISO"])
    if "against" in clean_p and ("reference" in clean_p or "compare" in clean_p):
        raise ValueError("post.preview: use either reference/compare or against, not both")
    if "compare" in clean_p and "reference" not in clean_p and not any(isinstance(v, dict) and "reference" in v for v in views):
        raise ValueError("post.preview.compare requires post.preview.reference (or views[].reference)")

    ph_base = "scn:" + "0" * 32 + ":"
    is_al = lambda s: isinstance(s, str) and len(s) <= 33 and s.startswith("$") and s[1:].replace("_", "").isalnum()
    raw_targets = list(clean_p.get("targets") or ())
    seen_al, sub_targets = {}, []
    for t in raw_targets:
        if is_al(t):
            if consumed is not None and t in consumed:
                from .program_temporaries import USED_UP
                raise ValueError("post.preview: " + (USED_UP % repr(t)))
            if aliases is not None and t not in aliases:
                raise ValueError(
                    f"post.preview: references unknown alias {t!r}; only aliases created earlier in this program can be targeted"
                )
            sub_targets.append(seen_al.setdefault(t, f"{ph_base}{len(seen_al) + 1}"))
        else:
            sub_targets.append(t)
    test_views = []
    fake_ref = "00000000-0000-4000-8000-000000000001"
    has_ref = "reference" in clean_p
    for v in views:
        if isinstance(v, dict):
            vd = dict(v)
            if has_ref and "reference" not in vd:
                vd["reference"] = fake_ref
            if "compare" in clean_p and "compare" not in vd:
                vd["compare"] = clean_p["compare"]
            test_views.append(vd)
        elif has_ref and "compare" in clean_p and isinstance(v, str) and v in view_spec.AXES:
            test_views.append({"axis": v, "reference": fake_ref, "compare": clean_p["compare"]})
        else:
            test_views.append(v)

    probe = {"views": test_views, "shading": shading}
    if sub_targets:
        probe["targets"] = sub_targets
    if "resolution" in clean_p:
        probe["resolution"] = _snap_view_resolution(clean_p["resolution"])
    for key in ("sheet", "isolate", "against", "crop", "annotate"):
        if key in clean_p:
            probe[key] = clean_p[key]
    checked = view_spec.validate_view(view_spec.TOOL_NAME, probe)
    for key in ("against", "crop", "annotate"):
        if key in checked:
            clean_p[key] = checked[key]


def build_preview_views(prev, ref_is_attached_id):
    """Normalize ``post.preview.views`` items, attaching reference/compare onto free or axis cameras."""
    from . import view_spec
    out = []
    for item in list(prev.get("views") or ["ISO"]):
        if isinstance(item, dict):
            vdict = dict(item)
            if "compare" in prev and "compare" not in vdict:
                vdict["compare"] = prev["compare"]
            if ref_is_attached_id and "reference" not in vdict:
                vdict["reference"] = prev["reference"]
            out.append(vdict)
        elif ref_is_attached_id and isinstance(item, str) and item in view_spec.AXES and "compare" in prev:
            out.append({"axis": item, "reference": prev["reference"], "compare": prev["compare"]})
        else:
            out.append(item)
    return out


def merge_small_preview_meta(small_ref, captured_views):
    """Keep diagnostic telemetry and original registered ``view_id`` when ``attach='small'`` writes a thumbnail."""
    if not isinstance(small_ref, dict) or not captured_views or not isinstance(captured_views[0], dict):
        return small_ref
    orig = captured_views[0]
    merged = dict(small_ref)
    if orig.get("view_id"):
        merged["thumbnail_id"] = small_ref.get("id")
        merged["view_id"] = orig["view_id"]
    for key in ("shading", "tiles", "diff", "hotspots", "silhouette", "silhouette_diff", "against",
                "hotspot_crop", "sheet", "grid", "layout", "reference_guide"):
        if key in orig:
            merged[key] = orig[key]
    return merged


_PREVIEW_VIEW_FIELDS = (
    "id", "view_id", "thumbnail_id", "name", "view", "framing", "shading", "reference_guide",
    "diff", "hotspots", "silhouette", "silhouette_diff", "against", "hotspot_crop", "sheet", "grid", "tiles",
)
_PREVIEW_TILE_FIELDS = (
    "index", "label", "view", "source_size", "diff", "hotspots",
    "silhouette", "silhouette_diff", "against", "hotspot_crop",
)


def _compact_view_rows(views, receipt_rows_fn):
    pviews, _ = receipt_rows_fn(views, _PREVIEW_VIEW_FIELDS)
    for pv in pviews:
        if isinstance(pv.get("tiles"), list):
            pv["tiles"] = [
                {tk: t[tk] for tk in _PREVIEW_TILE_FIELDS if tk in t}
                for t in pv["tiles"] if isinstance(t, dict)
            ]
    return pviews


def compact_v320_fields(receipt, result, receipt_rows_fn):
    """Preserve compact v3.2.0+ fields (``dry_run``, ``rolled_back``, ``post``, ``post_views``, ``auto_qa``, ``file_rollback``)."""
    if result.get("dry_run"):
        receipt["dry_run"] = True
    if result.get("rolled_back"):
        receipt["rolled_back"] = True
    post = result.get("post")
    if isinstance(post, dict):
        post_keep = {"ok": bool(post.get("ok")), "completed": list(post.get("completed") or ())}
        if isinstance(post.get("save"), dict):
            post_keep["save"] = post["save"]
        if isinstance(post.get("preview"), dict):
            prev = post["preview"]
            prev_keep = {k: prev[k] for k in ("attach", "attached", "attached_size", "path", "reference") if k in prev}
            if isinstance(prev.get("views"), list):
                pviews = _compact_view_rows(prev["views"], receipt_rows_fn)
                if pviews:
                    prev_keep["views"] = pviews
            post_keep["preview"] = prev_keep
        if isinstance(post.get("measure"), dict):
            post_keep["measure"] = post["measure"]
        if isinstance(post.get("render"), dict):
            post_keep["render"] = post["render"]
        if isinstance(post.get("log"), dict):
            post_keep["log"] = post["log"]
        if post.get("error"):
            post_keep["error"] = str(post["error"])[:300]
            if post.get("failed_step"):
                post_keep["failed_step"] = post["failed_step"]
        receipt["post"] = post_keep
    post_views = result.get("post_views")
    if isinstance(post_views, list):
        kept_pv = []
        for entry in post_views[:4]:
            if not isinstance(entry, dict):
                continue
            item = {k: entry[k] for k in ("index", "success", "shading", "targets", "error_code") if k in entry}
            if entry.get("error"):
                item["error"] = str(entry["error"])[:300]
            if isinstance(entry.get("views"), list):
                pviews = _compact_view_rows(entry["views"], receipt_rows_fn)
                if pviews:
                    item["views"] = pviews
            if item:
                kept_pv.append(item)
        if kept_pv:
            receipt["post_views"] = kept_pv
    auto_qa = result.get("auto_qa")
    if isinstance(auto_qa, dict):
        qa_keep = {k: auto_qa[k] for k in ("ok", "passed", "failed", "baseline_diff", "summary") if k in auto_qa}
        if qa_keep:
            receipt["auto_qa"] = qa_keep
    file_rb = result.get("file_rollback")
    if isinstance(file_rb, dict) and any(file_rb.get(k) for k in ("restored", "removed_created", "changed_outside", "failed")):
        receipt["file_rollback"] = file_rb


def prepare_script_shim(executor, bpy, scene):
    """Create a confined transactional ``AngeloShim`` + ``ShimBudget`` for one reviewed script."""
    from .script_angelo_shim import AngeloShim, register_authorized_shim
    from .script_angelo_shim_policy import ShimBudget
    budget = ShimBudget()
    ident = getattr(getattr(executor, "studio_context", None), "_identifiers", None)
    shim = register_authorized_shim(AngeloShim(executor.window, scene, budget=budget, identifiers=ident, bpy_module=bpy))
    return shim, budget


def finish_script_success(executor, bpy, arguments, read, output, point, mode, watch,
                          kit, prepared, observe, confinement, file_txn, scene_signature, findings_fields,
                          shim_budget=None):
    """Build the completed ``angelo_execute_python`` result for dry-run rollback or normal commit + post."""
    from . import fallback_telemetry, script_errors, script_file_rollback
    shim_tel = shim_budget.telemetry() if shim_budget is not None else None
    shim_ops = int(shim_tel.get("shim_ops_executed", 0)) if isinstance(shim_tel, dict) else 0
    fb = fallback_telemetry.DEFAULT_TRACKER.record_python(
        arguments.get("code", ""), ok=True, shim_ops_count=shim_ops,
    )
    tel_extra = {"execution_lane": fb["lane"]}
    if shim_ops > 0 and isinstance(shim_tel, dict):
        tel_extra["angelo_shim"] = shim_tel
    if fb.get("native_hint"):
        tel_extra["native_hint"] = fb["native_hint"]
    if arguments.get("rollback"):
        moved = bool(watch and watch.moved)
        restored, reason = script_errors.undo_to(
            bpy, executor.window, arguments["code"], point, executor._before, mode, scene_signature, moved,
        )
        file_rb = file_txn.rollback(bpy_module=bpy)
        executor.window.view_layer.update()
        cur_scene = executor.window.scene
        return observe.clock.beside_success(dict(
            read, success=True, dry_run=True, rolled_back=bool(restored),
            main_data_restored=bool(restored), scene_changed=not restored,
            **({"rollback_note": reason} if reason else {}),
            **({"file_rollback": file_rb} if script_file_rollback.has_file_rollback_activity(file_rb) else {}),
            output=output.getvalue(),
            verified={"scene": cur_scene.name, "object_count": len(cur_scene.objects)},
            **kit.outcome(), external_effects_undoable=file_txn.native,
            **observe.clock.outcome(), **findings_fields(confinement), **tel_extra))
    file_txn.commit()
    cur_scene = executor.window.scene
    result = observe.clock.beside_success(dict(
        read, success=True, output=output.getvalue(), **script_errors.undo_facts(bpy, point, mode),
        verified={"scene": cur_scene.name, "object_count": len(cur_scene.objects)}, **kit.outcome(),
        external_effects_undoable=False, **prepared.after(arguments["code"]),
        **observe.applied.outcome(), **observe.clock.outcome(), **findings_fields(confinement), **tel_extra))
    if arguments.get("post"):
        from . import post_review
        refs = executor.observation_store or getattr(executor.studio_context, "references", None)
        result["post"] = post_review.run_post(
            arguments["post"], window=executor.window, references=refs, controller=executor.studio_context,
        )
    return result


def _resolve_committed_scene(win, scene_uid):
    """Resolve the exact committed scene by ``session_uid`` (never silently rendering the wrong window scene)."""
    win_scene = getattr(win, "scene", None) if win is not None else None
    if win_scene is not None and (not scene_uid or int(getattr(win_scene, "session_uid", 0) or 0) == scene_uid):
        return win_scene, getattr(win, "view_layer", None)
    try:
        import bpy
        for sc in getattr(getattr(bpy, "data", None), "scenes", ()) or ():
            if scene_uid and int(getattr(sc, "session_uid", 0) or 0) == scene_uid:
                vl = getattr(win, "view_layer", None) if win_scene == sc else (
                    sc.view_layers[0] if getattr(sc, "view_layers", None) else None
                )
                return sc, vl
    except Exception:  # noqa: BLE001
        pass
    return (win_scene, getattr(win, "view_layer", None)) if not scene_uid and win_scene is not None else (None, None)


def _run_deferred_post_renders(win, deferred):
    """Run disk-only renders deferred past native Undo protection; never silently drops a queued render."""
    outcomes = []
    verify_receipts = []
    for entry in deferred:
        if len(entry) == 3:
            kind, scene_uid, payload = entry
        else:
            kind, payload = entry
            scene_uid = 0
        scene, view_layer = _resolve_committed_scene(win, scene_uid)
        if scene is None:
            outcomes.append({"kind": kind, "ok": False,
                             "error": "Committed scene is no longer available for deferred render"})
            continue
        try:
            if kind == "blockout_video_render":
                from .blockout_video_ops import render_blockout_video
                manifest = render_blockout_video(scene, view_layer, payload)
                outcomes.append({"kind": kind, "ok": True, "output_dir": manifest.get("output_dir"),
                                 "manifest_path": manifest.get("manifest_path")})
            elif kind == "v300_verify_sheet":
                from .agent_verify_ux import _render_4view_contact_sheet
                vp, ssize = payload
                rendered_path = _render_4view_contact_sheet(scene, vp, ssize)
                outcomes.append({"kind": kind, "ok": True, "path": rendered_path, "size": ssize})
                verify_receipts.append(rendered_path if rendered_path is not None else {"path": str(vp), "size": ssize})
            else:
                outcomes.append({"kind": kind, "ok": False, "error": f"Unknown deferred render kind: {kind!r}"})
        except Exception as exc:  # noqa: BLE001
            outcomes.append({"kind": kind, "ok": False, "error": str(exc)})
    return outcomes, verify_receipts


def maybe_run_committed_post(controller, call, result, *, window=None):
    """Run deferred post-commit renders and ``post: {save?, preview?, log?}`` on Blender's main thread after commit."""
    if (getattr(call, "name", "") != "angelo_scene_program"
            or not isinstance(getattr(call, "arguments", None), dict)
            or not isinstance(result, dict)):
        return result
    deferred = getattr(call, "_deferred_post_renders", None)
    if hasattr(call, "_deferred_post_renders"):
        call._deferred_post_renders = None
    from . import program_run
    op = {"tool": call.name, "arguments": call.arguments}
    if not program_run.program_committed(op, result):
        return result
    if threading.current_thread() is not threading.main_thread():
        if deferred:
            outcomes = [{"kind": e[0], "ok": False,
                         "error": "Deferred post-commit render could not run off Blender's main thread"}
                        for e in deferred]
            return dict(result, post_renders=outcomes, post_renders_incomplete=True)
        return result
    win = window or getattr(controller, "window", None)
    if win is None:
        try:
            import bpy
            win = getattr(bpy.context, "window", None)
        except Exception:
            win = None
    if deferred:
        outcomes, verify_receipts = _run_deferred_post_renders(win, deferred)
        if outcomes:
            updated = dict(result, post_renders=outcomes)
            if any(not o.get("ok") for o in outcomes):
                updated["post_renders_incomplete"] = True
            if verify_receipts:
                lr = dict(updated.get("live_receipts") or {})
                lr["v300_verify_sheets"] = list(lr.get("v300_verify_sheets") or ()) + verify_receipts
                updated["live_receipts"] = lr
            result = updated
    if win is None or not call.arguments.get("post") or "post" in result:
        return result
    return program_run.run_post_actions(
        op, result, None, window=win, references=getattr(controller, "references", None),
        controller=controller, in_place=False,
    )


def collect_post_preview_views(result, records):
    """Append deduplicated ``post.preview.views`` observation records when ``attached`` is true."""
    post = result.get("post") if isinstance(result, dict) else None
    prev = post.get("preview") if isinstance(post, dict) else None
    if not (isinstance(prev, dict) and prev.get("attached") and isinstance(prev.get("views"), list)):
        return records
    seen = {r.get("id") for r in records if isinstance(r, dict) and isinstance(r.get("id"), str)}
    for item in prev["views"]:
        if isinstance(item, dict) and item.get("id") not in seen:
            records.append(item)
            if isinstance(item.get("id"), str):
                seen.add(item["id"])
    return records


def run_program_post_actions(operation, result, call_view, current, extract_aliases_fn, committed_fn, *,
                             workspace_root=None, references=None, window=None, controller=None,
                             save_fn=None, in_place=False):
    """Execute ``post: {save?, preview?, log?}`` inline after an APPLY program commits (idempotent)."""
    args = operation.get("arguments") if isinstance(operation, dict) else None
    post = args.get("post") if isinstance(args, dict) else None
    if not post or not committed_fn(operation, result) or (isinstance(result, dict) and "post" in result):
        return result
    if callable(current) and not current():
        return None
    from . import post_review
    receipt = post_review.run_post(
        post, window=window, workspace_root=workspace_root, call_view=call_view,
        references=references, alias_map=extract_aliases_fn(result), save_fn=save_fn, controller=controller,
    )
    if in_place:
        result["post"] = receipt
        return result
    return dict(result, post=receipt)


def budget_post_preview_call(args, view_tool, budget_view_fn, scopes):
    """Return a virtual ``angelo_view`` call for ``post.preview`` when it attaches an image, else None."""
    post = args.get("post")
    if not (isinstance(post, dict) and isinstance(post.get("preview"), dict)):
        return None
    prev = post["preview"]
    if str(prev.get("attach", "small")).strip().lower() == "none":
        return None
    vargs = {
        "views": list(prev.get("views") or ["ISO"]),
        "shading": str(prev.get("shading") or "SOLID").strip().upper(),
    }
    if prev.get("target") is not None:
        vargs["target"] = prev["target"]
    elif prev.get("targets") is not None:
        vargs["targets"] = list(prev["targets"])
    for fkey in ("sheet", "isolate", "against"):
        if fkey in prev:
            vargs[fkey] = prev[fkey]
    return {"tool": view_tool, "arguments": budget_view_fn(vargs, scopes)}


def run_headless_session_program(host, bpy, window, args, job_dir, allowed_roots,
                                 op_scene_program_fn, collect_images_fn):
    """Execute ``angelo_scene_program`` inside a stateful headless server session with Auto-QA + ``post``."""
    prog = dict(args)
    if "operations" not in prog and isinstance(args.get("program"), dict):
        prog = dict(args["program"])
    if str(prog.get("mode") or "APPLY").upper() != "APPLY":
        raise ValueError("Headless sessions only support mode='APPLY' for angelo_scene_program")
    prog["mode"] = "APPLY"
    res_p = op_scene_program_fn(bpy, window, {"program": prog, "_skip_post": True}, job_dir, allowed_roots)
    if isinstance(res_p, dict) and res_p.get("success") is not False:
        from . import agent_auto_qa_hooks
        qa_r = agent_auto_qa_hooks.run_post_mutation_qa(str(job_dir), "angelo_scene_program", {"program": prog}, res_p)
        if qa_r is not None:
            res_p = dict(res_p, auto_qa=qa_r)
        prog_res = res_p.get("program_result") if isinstance(res_p.get("program_result"), dict) else res_p
        if (prog.get("post") and not prog.get("rollback")
                and prog_res.get("status", "committed") == "committed"
                and res_p.get("committed", True) is not False):
            from . import post_review, program_run
            store = host.observation_store(job_dir)
            post_spec = prog["post"]
            if isinstance(post_spec, dict) and isinstance(post_spec.get("preview"), dict):
                if str(post_spec["preview"].get("shading") or "SOLID").upper() != "RENDERED":
                    host.ensure_gpu()
            post_rec = post_review.run_post(
                post_spec, window=window, workspace_root=str(job_dir),
                references=store, alias_map=program_run.extract_created_aliases(prog_res),
            )
            res_p = dict(res_p, post=post_rec)
            obs_roots = [Path(job_dir).resolve()]
            if store is not None and getattr(store, "directory", None):
                obs_roots.append(Path(store.directory).resolve())
            res_p = collect_images_fn(res_p, store, obs_roots)
    return res_p
