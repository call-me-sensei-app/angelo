# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic zero-token execution of saved Agent Macros on live scenes and 100+ asset batches."""

import time

import bpy

from . import agent_macro_library as lib
from .refusal_codes import RefusalError


def _resolve_target_objects(context, target_objects=None):
    if target_objects:
        objs = []
        for item in target_objects:
            if isinstance(item, str):
                ob = bpy.data.objects.get(item)
                if ob is not None:
                    objs.append(ob)
            elif item is not None:
                objs.append(item)
        if objs:
            return objs
    selected = [o for o in (getattr(context, "selected_objects", None) or ()) if o.type == "MESH"]
    if selected:
        return selected
    active = getattr(context, "active_object", None)
    if active is not None and active.type == "MESH":
        return [active]
    scene = getattr(context, "scene", None)
    if scene is not None:
        meshes = [o for o in scene.objects if o.type == "MESH"]
        if meshes:
            return [meshes[0]]
    return []


def _resolve_window(context):
    win = getattr(context, "window", None)
    if win is not None:
        return win
    win = getattr(bpy.context, "window", None)
    if win is not None:
        return win
    wm = getattr(bpy.context, "window_manager", None)
    wins = getattr(wm, "windows", None) if wm is not None else None
    return wins[0] if wins else None


def _fresh_target_binding(context, obj):
    """Dynamically bind a live object's handle and exact revision (zero stale revisions)."""
    if obj is None:
        return None, None, None
    try:
        from . import scene_queries
        window = _resolve_window(context)
        handle = scene_queries.object_handle(obj)
        rev = scene_queries.object_revision(window, obj) if window is not None else None
        return handle, obj.name, rev
    except Exception:
        return obj.name, obj.name, None


def _refresh_program_revisions(window, prog, target_obj=None):
    """Rebind stale recorded revisions in read_set/write_set against live scene objects."""
    from . import scene_queries

    def _rebind_list(entries):
        out = []
        seen = set()
        for item in entries or ():
            if isinstance(item, dict) and item.get("handle"):
                h = item["handle"]
                if h in seen:
                    continue
                seen.add(h)
                try:
                    ob = scene_queries.resolve_object(window, h)
                    rev = scene_queries.object_revision(window, ob)
                    out.append({"handle": h, "revision": rev})
                except Exception:
                    out.append(dict(item))
            elif isinstance(item, str) and item not in seen:
                seen.add(item)
                out.append(item)
        return out

    prog["read_set"] = _rebind_list(prog.get("read_set"))
    prog["write_set"] = _rebind_list(prog.get("write_set"))
    if target_obj is not None:
        try:
            handle = scene_queries.object_handle(target_obj)
            rev = scene_queries.object_revision(window, target_obj)
            if not any(isinstance(e, dict) and e.get("handle") == handle for e in prog["write_set"]):
                prog["write_set"].append({"handle": handle, "revision": rev})
        except Exception:
            pass


def _execute_scene_program_direct(context, program, target_obj=None):
    """Execute an APPLY scene program deterministically via Angelo's native_programs pipeline."""
    from . import native_programs, program_context

    scene = getattr(context, "scene", None)
    view_layer = getattr(context, "view_layer", None)
    ops = (program or {}).get("operations") or []
    if not ops:
        return {"ok": True, "operations_executed": 0}

    window = _resolve_window(context)
    if window is None:
        raise lib.MacroError("No active Blender window available to execute macro scene program")

    prev_scene = getattr(window, "scene", None)
    switched_scene = False
    try:
        if scene is not None and prev_scene is not None and prev_scene != scene:
            window.scene = scene
            switched_scene = True
        if target_obj is not None and window.scene is not None:
            try:
                for o in list(window.scene.objects):
                    o.select_set(o == target_obj)
                vl = view_layer or getattr(window, "view_layer", None)
                if vl is not None:
                    vl.objects.active = target_obj
            except Exception:
                pass

        prog = dict(program)
        prog["mode"] = "APPLY"
        prog.setdefault("read_set", [])
        prog.setdefault("write_set", [])
        _refresh_program_revisions(window, prog, target_obj=target_obj)

        job = native_programs.begin(window, "angelo_scene_program", prog)
        polls = 0
        while not job.ready_to_commit and not job.closed:
            job.poll()
            polls += 1
            if polls > 4096:
                raise lib.MacroError("Macro scene program exceeded poll limit before commit")
        if job.closed:
            res = dict(job.result or {})
            err = res.get("error") or "Macro scene program closed before commit"
            raise lib.MacroError(str(err))
        program_context.settle(window)
        result = native_programs.commit_job(job.id, window)
        commit_ok = (
            isinstance(result, dict)
            and result.get("success") is not False
            and result.get("ok") is not False
            and not result.get("error")
        )
        if not commit_ok:
            err = (result.get("error") if isinstance(result, dict) else None) or "Macro scene program commit failed"
            raise lib.MacroError(str(err))
        return {
            "ok": True,
            "operations_executed": len(ops),
            "program_result": result,
        }
    finally:
        if switched_scene and prev_scene is not None:
            try:
                window.scene = prev_scene
            except Exception:
                pass


def _execute_step(context, step, target_obj=None):
    tool = step.get("tool")
    if tool == "angelo_scene_program":
        prog = step.get("program") or {}
        return _execute_scene_program_direct(context, prog, target_obj=target_obj)
    if tool == "angelo_apply_recipe":
        from . import action_recipes
        window = _resolve_window(context)
        if window is None:
            raise lib.MacroError("No active Blender window available to expand macro recipe")
        args = dict(step.get("arguments") or {})
        args["mode"] = "APPLY"
        if target_obj is not None:
            handle, ob_name, rev = _fresh_target_binding(context, target_obj)
            args["target"] = handle or ob_name
            if rev is not None:
                args["revision"] = rev
        compiled = action_recipes.program_for(window, args)
        return _execute_scene_program_direct(context, compiled, target_obj=target_obj)
    if tool == "angelo_bake_maps":
        from . import bake_maps_headless
        args = dict(step.get("arguments") or {})
        return bake_maps_headless.bake_headless(context, **args)
    raise lib.MacroError(f"Unsupported macro step tool: {tool!r}")


def run_macro_on_scene(context, macro_or_name, *, target_objects=None, params=None, push_undo=True):
    """Run a saved Agent Macro deterministically on target object(s) at zero LLM token cost."""
    t0 = time.perf_counter()
    macro = lib.load_macro(macro_or_name) if isinstance(macro_or_name, str) else lib.normalize_macro(macro_or_name)
    targets = _resolve_target_objects(context, target_objects)
    run_targets = targets if targets else [None]

    per_target = []
    total_steps = 0
    for ob in run_targets:
        handle, ob_name, _rev = _fresh_target_binding(context, ob)
        steps = lib.instantiate_macro(
            macro,
            param_values=params,
            target_handle=handle,
            target_name=ob_name,
        )
        t_steps = []
        for idx, st in enumerate(steps):
            res = _execute_step(context, st, target_obj=ob)
            t_steps.append({"step": idx, "tool": st.get("tool"), "result": res})
            total_steps += 1
        per_target.append({
            "target": ob_name or "<scene>",
            "steps_executed": len(t_steps),
            "steps": t_steps,
        })

    if push_undo and not getattr(bpy.app, "background", False):
        try:
            bpy.ops.ed.undo_push(message=f"Angelo Macro: {macro['name'][:48]}")
        except Exception:
            pass

    return {
        "ok": True,
        "macro": macro["name"],
        "digest": lib.macro_digest(macro),
        "tokens_used": 0,
        "llm_calls": 0,
        "targets_processed": len(per_target),
        "steps_executed": total_steps,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "results": per_target,
    }


def run_macro_batch(macro_name, input_files, output_dir, *, params=None,
                    export_format="GLB", max_workers=1, worker_server_url="",
                    skip_cached=True, validate_budget=True, max_triangles=100000):
    """Run a saved Agent Macro across 100+ asset files at zero LLM tokens using ``batch_pipeline_ops``."""
    from . import batch_pipeline_ops

    macro = lib.load_macro(macro_name)
    steps = []
    if validate_budget:
        steps.append("VALIDATE_BUDGET")
    steps.append("RUN_MACRO")
    exp = str(export_format or "GLB").upper()
    if exp == "USD":
        steps.append("EXPORT_USD")
    elif exp != "NONE":
        steps.append("EXPORT_GLB")

    payload = {
        "input_files": [str(p) for p in input_files],
        "output_dir": str(output_dir),
        "steps": steps,
        "max_triangles": int(max_triangles),
        "decimate_ratio": 1.0,
        "worker_server_url": str(worker_server_url or ""),
        "max_workers": int(max_workers),
        "skip_cached": bool(skip_cached),
        "dry_run": False,
        "macro_name": macro["name"],
        "macro_params": dict(params or {}),
    }
    report = batch_pipeline_ops.run_batch_pipeline_live(payload)
    report["macro"] = macro["name"]
    report["tokens_used"] = 0
    report["llm_calls"] = 0
    return report
