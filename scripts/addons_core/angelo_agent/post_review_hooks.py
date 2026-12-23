# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared v3.2.0 post-review, dry-run rollback, and receipt compaction helpers.

Extracted so ``blender_tools``, ``claude_outcomes``, ``program_commit_controller``,
``program_run``, and ``server_worker_session`` stay cleanly within the 500-line module limit.
"""

from pathlib import Path
import threading


def compact_v320_fields(receipt, result, receipt_rows_fn):
    """Preserve compact v3.2.0 fields (``dry_run``, ``rolled_back``, ``post``, ``auto_qa``, ``file_rollback``)."""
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
                pviews, _ = receipt_rows_fn(prev["views"], ("id", "view_id", "name", "reference_guide"))
                if pviews:
                    prev_keep["views"] = pviews
            post_keep["preview"] = prev_keep
        if isinstance(post.get("log"), dict):
            post_keep["log"] = post["log"]
        if post.get("error"):
            post_keep["error"] = str(post["error"])[:300]
            if post.get("failed_step"):
                post_keep["failed_step"] = post["failed_step"]
        receipt["post"] = post_keep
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


def maybe_run_committed_post(controller, call, result, *, window=None):
    """Run ``post: {save?, preview?, log?}`` on Blender's main thread after an APPLY program commits."""
    if (getattr(call, "name", "") != "angelo_scene_program"
            or not isinstance(getattr(call, "arguments", None), dict)
            or not call.arguments.get("post")
            or not isinstance(result, dict) or "post" in result):
        return result
    if threading.current_thread() is not threading.main_thread():
        return result
    from . import program_run
    op = {"tool": call.name, "arguments": call.arguments}
    if not program_run.program_committed(op, result):
        return result
    win = window or getattr(controller, "window", None)
    if win is None:
        try:
            import bpy
            win = getattr(bpy.context, "window", None)
        except Exception:
            win = None
    if win is None:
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
