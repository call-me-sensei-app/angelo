# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified coding-agent dispatch middleware for headless ``BackgroundSession`` (NO_NUMPY_OK).

Handles file-based programs (``file`` / ``$include``), zero-cost static preflight
(``mode='VALIDATE'``), named checkpoint restore (``restore_checkpoint``), per-session ``$res_N``
context-budget slicing (``angelo_query(kind='SLICE')``), default delta-mode receipt compaction,
committed program journaling (``program dump``), and headless parallel part routing.
"""

import base64
from pathlib import Path

from . import context_budget, headless_fast_path, perf_flags, program_files, program_preflight


def session_store(session):
    store = getattr(session, "_result_store", None)
    if store is None:
        store = context_budget.SessionResultStore()
        session._result_store = store
    return store


def session_parts(session):
    mgr = getattr(session, "_headless_parts", None)
    if mgr is None:
        from . import headless_parts
        mgr = headless_parts.HeadlessPartManager(
            workspace_dir=session.target.parent,
            environ=session.environ,
            worker_factory=getattr(session, "_worker_factory", None),
        )
        session._headless_parts = mgr
    return mgr


def close_session_extras(session):
    mgr = getattr(session, "_headless_parts", None)
    if mgr is not None:
        try:
            mgr.close_all()
        except Exception:  # noqa: BLE001
            pass
        session._headless_parts = None
    session._last_ssg = None


def _extract_view_frame(view_res, msg=""):
    if isinstance(view_res, dict):
        for k in ("png_bytes", "png", "path"):
            if view_res.get(k):
                return view_res[k]
        for k in ("png_b64", "image_b64", "data_b64", "data"):
            val = view_res.get(k)
            if isinstance(val, str) and val:
                try:
                    raw = base64.b64decode(val)
                except Exception:  # noqa: BLE001
                    continue
                if k != "data" or raw.startswith(b"\x89PNG\r\n\x1a\n"):
                    return raw
        for seq_k in ("images", "views"):
            items = view_res.get(seq_k)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict):
                        try:
                            return _extract_view_frame(item, msg)
                        except ValueError:
                            continue
    raise ValueError(f"HYDRA view callback returned no PNG frame ({msg or 'empty'})")


def _run_hydra_dispatch(session, tool, args, *, deliver_out=None):
    env = getattr(session, "environ", None)
    if not perf_flags.mars_hydra(env):
        msg = "MARS-03 HYDRA-TREE is disabled via ANGELO_MARS_HYDRA=0"
        return "invalid", msg, {"tool": tool, "error": msg, "error_code": "HYDRA_DISABLED", "scene_changed": False}, None
    from . import apvm_lite, mars_hydra_tree, mars_hydra_worker
    post = args.get("post") if isinstance(args.get("post"), dict) else {}
    tcfg = post.get("tournament") if isinstance(post.get("tournament"), dict) else {}
    variants = args.get("variants") if args.get("variants") is not None else tcfg.get("variants")
    if variants is None and isinstance(tcfg.get("sweep"), dict) and args.get("script"):
        try:
            variants = mars_hydra_tree.expand_parametric_sweep(
                args["script"], tcfg["sweep"],
                max_variants=int(tcfg.get("max_variants") or mars_hydra_tree.MAX_VARIANTS),
                mode=str(tcfg.get("sweep_mode") or "PRODUCT"),
            )
        except mars_hydra_tree.HydraError as err:
            return "invalid", str(err), {"tool": tool, "error": str(err), "error_code": "HYDRA_ERROR", "scene_changed": False}, None
    view_args = dict(tcfg.get("view") or args.get("view") or {"views": ["ISO"], "shading": "LIT", "resolution": 256})
    out_sheet = tcfg.get("output") or args.get("contact_sheet")
    if out_sheet is None and getattr(session, "state_directory", None):
        out_sheet = Path(session.state_directory) / "hydra_contact_sheet.png"
    metric = str(tcfg.get("metric") or args.get("metric") or "BALANCED").strip().upper()
    if metric not in mars_hydra_tree._METRICS:
        msg = f"metric must be one of {sorted(mars_hydra_tree._METRICS)}, got {metric!r}"
        return "invalid", msg, {"tool": tool, "error": msg, "error_code": "HYDRA_ERROR", "scene_changed": False}, None
    pick = tcfg.get("pick") if tcfg.get("pick") is not None else args.get("pick", "BEST")
    tile_size = tuple(tcfg.get("tile_size") or (256, 256))
    base_ckpt = str(tcfg.get("base_checkpoint") or "hydra_base")

    # Fast path: compile lookdev/lighting/material/camera/transform variants & run persistent-Cycles RAM-COW in-worker!
    if isinstance(variants, (list, tuple)) and mars_hydra_tree.MIN_VARIANTS <= len(variants) <= mars_hydra_tree.MAX_VARIANTS:
        try:
            compiled = []
            for idx, v in enumerate(variants):
                if isinstance(v, str):
                    p = apvm_lite.compile_script_to_program(v, base_args={"mode": "APPLY"}, environ=env)
                    compiled.append({"id": f"v{idx + 1}", "label": f"V{idx + 1}", "operations": p.get("operations")})
                elif isinstance(v, dict) and v.get("script") is not None:
                    p = apvm_lite.compile_script_to_program(v["script"], base_args={"mode": "APPLY"}, environ=env)
                    compiled.append({**v, "operations": p.get("operations")})
                elif isinstance(v, dict) and v.get("operations") is not None:
                    compiled.append(v)
            if len(compiled) == len(variants) and mars_hydra_worker.variants_are_ram_cow_safe(compiled):
                w_res = mars_hydra_worker.call_worker_hydra_batch(session.client, {
                    "variants": compiled, "metric": metric, "pick": pick, "tile_size": list(tile_size),
                    "base_checkpoint": base_ckpt, "output_sheet_path": str(out_sheet) if out_sheet is not None else None,
                    "aether_quality": str(tcfg.get("aether_quality") or "ULTRA_FAST"),
                })
                if w_res is not None:
                    out = dict(w_res, scene_changed=bool(w_res.get("committed")))
                    if out.get("contact_sheet_path"): out.pop("contact_sheet_b64", None)
                    return "ok", f"HYDRA tournament ranked {len(out['rankings'])} variants (winner={out['winner']['label']!r})", out, None
        except Exception:  # noqa: BLE001 - fall back cleanly to host tournament path
            pass

    def _ckpt(name):
        c, m, _ = session.client.call("angelo_query", {"queries": [{"kind": "SCENE_DIFF", "against": f"__save__:{name}"}]})
        if c != "ok":
            raise mars_hydra_tree.HydraError(f"HYDRA checkpoint failed: {m}")

    def _restore(name):
        c, m, _ = session.client.call("angelo_query", {"queries": [{"kind": "SCENE_DIFF", "against": f"__restore__:{name}"}]})
        if c != "ok":
            raise mars_hydra_tree.HydraError(f"HYDRA restore failed: {m}")
        tbl = getattr(session.client, "table", None)
        if tbl is not None and hasattr(tbl, "scene_handle"):
            tbl.scene_handle = None
        session.client.call("angelo_query", {"queries": [{"kind": "SUMMARY"}]})

    def _apply(var):
        if isinstance(var, str):
            prog = apvm_lite.compile_script_to_program(var, base_args={"mode": "APPLY"}, environ=env)
        elif isinstance(var, dict) and var.get("script") is not None:
            prog = apvm_lite.compile_script_to_program(var["script"], base_args={"mode": "APPLY"}, environ=env)
        elif isinstance(var, dict) and var.get("operations") is not None:
            prog = {"mode": "APPLY", "operations": var["operations"]}
        else:
            raise mars_hydra_tree.HydraError("Each HYDRA variant must provide 'script' or 'operations'")
        c, m, r = headless_fast_path.run_program_with_on_error(session.client, prog, deliver_out=deliver_out, defer_save=True)
        if c != "ok":
            raise mars_hydra_tree.HydraError(f"HYDRA variant apply failed: {m}")
        return r

    def _render(_var):
        try:
            c, m, r = session.client.call("angelo_view", view_args, deliver_out=deliver_out, prefer_png=True)
        except TypeError:
            c, m, r = session.client.call("angelo_view", view_args, deliver_out=deliver_out)
        if c != "ok":
            raise mars_hydra_tree.HydraError(f"HYDRA render failed: {m}")
        return _extract_view_frame(r, m)

    try:
        res = mars_hydra_tree.run_hydra_tournament(
            variants, apply_fn=_apply, render_fn=_render, checkpoint_fn=_ckpt, restore_fn=_restore,
            metric=metric, pick=str(pick), tile_size=tile_size, base_checkpoint=base_ckpt,
            output_sheet_path=out_sheet, environ=env,
        )
    except (mars_hydra_tree.HydraError, apvm_lite.ApvmError, ValueError) as err:
        return "invalid", str(err), {"tool": tool, "error": str(err), "error_code": "HYDRA_ERROR", "scene_changed": False}, None
    out = {k: v for k, v in res.items() if k != "contact_sheet_png"}
    if out.get("contact_sheet_path"):
        out.pop("contact_sheet_b64", None)
    out["scene_changed"] = bool(out.get("committed"))
    return "ok", f"HYDRA tournament ranked {len(out['rankings'])} variants (winner={out['winner']['label']!r})", out, None


def _attach_spatial_digest(session, clean_args, compiled_proxy, result):
    env = getattr(session, "environ", None)
    if not (isinstance(result, dict) and perf_flags.mars_rt_oracle(env)):
        return result
    proxy = compiled_proxy
    if not (isinstance(proxy, dict) and proxy.get("objects")):
        ops = clean_args.get("operations") if isinstance(clean_args, dict) else None
        if isinstance(ops, list) and ops:
            try:
                from . import apvm_optimizer
                proxy = apvm_optimizer.analyze_proxy_bounds(ops)
            except Exception:  # noqa: BLE001
                proxy = None
    if not (isinstance(proxy, dict) and proxy.get("objects")):
        return result
    try:
        from . import mars_silicon_oracle
        digest = mars_silicon_oracle.post_commit_spatial_digest(proxy, environ=env)
    except Exception:  # noqa: BLE001
        return result
    if isinstance(digest, dict) and not digest.get("disabled"):
        return dict(result, spatial_digest=digest)
    return result


def _extract_query_objects(result):
    if not isinstance(result, dict):
        return None
    if isinstance(result.get("objects"), (list, dict)) and result["objects"]:
        return result["objects"]
    for item in result.get("results") or ():
        if not isinstance(item, dict) or not item.get("ok"):
            continue
        kind = str(item.get("kind") or "").upper()
        data = item.get("data")
        if kind in ("SCENE_SUMMARY", "SUMMARY", "SEARCH") and isinstance(data, dict):
            objs = data.get("objects")
            if isinstance(objs, (list, dict)) and objs:
                return objs
    return None


def _attach_semantic_graph(session, result, *, q_detail=None, q_max_bytes=None):
    env = getattr(session, "environ", None)
    mode = str(q_detail or "delta").strip().lower()
    if mode == "full" or not perf_flags.mars_bifrost(env):
        return result
    objs = _extract_query_objects(result)
    if not objs:
        return result
    try:
        from . import mars_semantic_graph
        budget = int(q_max_bytes or mars_semantic_graph.DEFAULT_MAX_BYTES)
        curr = mars_semantic_graph.build_semantic_scene_graph(objs, max_bytes=budget, environ=env)
        prev = getattr(session, "_last_ssg", None)
        ssg = mars_semantic_graph.diff_semantic_graphs(prev, curr, max_bytes=budget, environ=env) if isinstance(prev, dict) else curr
        session._last_ssg = curr
        return dict(result, semantic_graph=ssg)
    except Exception:  # noqa: BLE001
        return result


def _attach_decompiled_apvm(session, imp_args, result, tolerance=None):
    env = getattr(session, "environ", None)
    if not isinstance(result, dict):
        return result
    if not perf_flags.mars_inverse_apvm(env):
        return dict(result, decompiled_apvm={"disabled": True, "reason": "ANGELO_MARS_INVERSE_APVM=0"})
    raw_path = (imp_args.get("file") if isinstance(imp_args, dict) else None) or (
        imp_args.get("path") if isinstance(imp_args, dict) else None
    ) or result.get("file") or result.get("path")
    if not raw_path or not str(raw_path).lower().endswith(".glb"):
        return result
    p = Path(str(raw_path)).expanduser()
    if not p.is_file():
        return result
    try:
        from . import mars_inverse_apvm
        dec = mars_inverse_apvm.decompile_glb_to_apvm(
            str(p), tolerance=float(tolerance if tolerance is not None else 0.035), environ=env,
        )
        return dict(result, decompiled_apvm={
            k: dec[k] for k in ("script", "part_count", "fit_types", "compression_ratio_x", "max_error", "elapsed_ms")
        })
    except Exception as err:  # noqa: BLE001
        return dict(result, decompiled_apvm={"ok": False, "error": str(err)})


def dispatch_background_call(session, tool, arguments, *, deliver_out=None):
    """Execute one direct tool on a headless ``BackgroundSession`` with coding-agent fast paths.

    Returns ``(code, message, result, host_post)``.
    """
    store = session_store(session)
    args = dict(arguments) if isinstance(arguments, dict) else arguments

    # Optional parallel part routing inside --mode headless sessions
    if isinstance(args, dict) and args.get("part") and tool not in ("angelo_part_open", "angelo_part_list", "angelo_part_merge", "angelo_part_close"):
        part_id = str(args.pop("part"))
        code, message, result = session_parts(session).call_part(part_id, tool, args, deliver_out=deliver_out)
        return code, message, result, None

    # Local host-side SLICE fast-path (<1 ms; handles both pure SLICE and mixed SLICE + worker query batches!)
    if tool == "angelo_query" and isinstance(args, dict) and isinstance(args.get("queries"), list):
        qs = args["queries"]
        slice_idx = [i for i, q in enumerate(qs) if isinstance(q, dict) and str(q.get("kind") or "").strip().upper() == "SLICE"]
        if slice_idx:
            slice_max = int(args.get("max_bytes") or context_budget.DEFAULT_QUERY_MAX_BYTES)
            local_out = {}
            all_ok = True
            for i in slice_idx:
                q = qs[i]
                ref_s = str(q.get("ref") or "").strip()
                tgt_store = context_budget.default_store() if ref_s.startswith("$gres_") else store
                data = tgt_store.slice_ref(ref_s, q.get("path", ""), offset=int(q.get("offset", 0)), limit=int(q.get("limit", 50)), max_bytes=slice_max)
                ok = bool(data.get("ok"))
                all_ok = all_ok and ok
                local_out[i] = {"id": q.get("id", f"q{i}"), "kind": "SLICE", "ok": ok, "data": data}
            if len(slice_idx) == len(qs):
                return ("ok" if all_ok else "invalid"), "Sliced cached result handle(s)", {
                    "ok": all_ok, "read_only": True, "scene_changed": False,
                    "results": [local_out[i] for i in range(len(qs))],
                }, None
            # Mixed batch: forward non-SLICE items to worker and merge back in original query order.
            rem_idx = [i for i in range(len(qs)) if i not in local_out]
            rem_args = dict(args, queries=[qs[i] for i in rem_idx])
            q_detail = rem_args.pop("detail", None)
            q_max_bytes = rem_args.pop("max_bytes", None)
            w_code, w_msg, w_res = session.client.call(tool, rem_args, deliver_out=deliver_out)
            if w_code != "ok" or not isinstance(w_res, dict):
                return w_code, w_msg, w_res, None
            w_results = list(w_res.get("results") or ())
            merged = []
            w_pos = 0
            for i in range(len(qs)):
                if i in local_out:
                    merged.append(local_out[i])
                elif w_pos < len(w_results):
                    merged.append(w_results[w_pos])
                    w_pos += 1
            out_res = dict(w_res, ok=bool(w_res.get("ok", True) and all_ok), results=merged)
            if str(q_detail or "delta").lower() != "full":
                out_res = context_budget.compact_payload_to_budget(
                    out_res, tag="angelo_query", max_bytes=int(q_max_bytes or context_budget.DEFAULT_QUERY_MAX_BYTES), store=store,
                )
            return ("ok" if all_ok else "invalid"), w_msg, out_res, None

    if tool == "angelo_scene_program" and isinstance(args, dict):
        from . import headless_zero_lifecycle as _hzl
        env = getattr(session, "environ", None)
        mars_extra, compiled_proxy = {}, None

        # 0a. MARS-03 HYDRA-TREE: speculative branch tournament with COW checkpoint/restore
        if (args.get("variants") is not None) or (isinstance(args.get("post"), dict) and args["post"].get("tournament")):
            return _run_hydra_dispatch(session, tool, args, deliver_out=deliver_out)

        # 0b. MARS-02 MYCELIUM: parallel spatial-zone compilation & spatial contract reconciliation
        if args.get("zones") is not None:
            if not perf_flags.mars_mycelium(env):
                msg = "MARS-02 MYCELIUM is disabled via ANGELO_MARS_MYCELIUM=0"
                return "invalid", msg, {"tool": tool, "error": msg, "error_code": "MYCELIUM_DISABLED", "scene_changed": False}, None
            from . import mars_mycelium
            try:
                base_args = {k: v for k, v in args.items() if k not in ("zones", "palette", "auto_ground_z", "bounds_mode", "max_workers")}
                mres = mars_mycelium.compile_spatial_zones(
                    args["zones"], palette=args.get("palette"),
                    max_workers=int(args.get("max_workers") or 4), base_args=base_args,
                    auto_ground_z=bool(args.get("auto_ground_z", False)),
                    bounds_mode=str(args.get("bounds_mode") or "WARN"), environ=env,
                )
                args = mres["program"]
                mars_extra["mycelium"] = {
                    "spatial_contract": mres["spatial_contract"],
                    "materials": mres["materials"], "stats": mres["stats"],
                }
            except mars_mycelium.MyceliumError as err:
                return "invalid", str(err), {"tool": tool, "error": str(err), "error_code": "MYCELIUM_ERROR", "scene_changed": False}, None

        # 0c. MARS-12 SPECULATIVE-3D: parallel blueprint draft expansion gated by deterministic oracle
        if args.get("blueprint") is not None:
            if not perf_flags.mars_speculative_3d(env):
                msg = "MARS-12 SPECULATIVE-3D is disabled via ANGELO_MARS_SPECULATIVE_3D=0"
                return "invalid", msg, {"tool": tool, "error": msg, "error_code": "SPECULATIVE_3D_DISABLED", "scene_changed": False}, None
            from . import mars_speculative_draft
            base_args = {k: v for k, v in args.items() if k not in ("blueprint", "max_workers", "max_retries")}
            sres = mars_speculative_draft.SpeculativeDraftOrchestrator(
                max_workers=int(args.get("max_workers") or 4),
                max_retries=int(args.get("max_retries", 1)), environ=env,
            ).expand_blueprint(args["blueprint"], base_args=base_args)
            spec_summary = {
                k: sres[k] for k in (
                    "total_zones", "accepted_count", "repaired_count", "escalated_count",
                    "accepted_pct", "accepted_zones", "escalated_zones", "draft_ms", "tokens_saved_est",
                )
            }
            if sres["merged_script"]:
                args = dict(base_args, script=sres["merged_script"])
                mars_extra["speculative"] = spec_summary
            else:
                return "ok", f"Speculative draft escalated {sres['escalated_count']}/{sres['total_zones']} zone(s)", {
                    "ok": True, "scene_changed": False, "speculative": spec_summary,
                }, None

        # 0d. MARS-01 CHRONOS incremental precheck + APVM-Lite lowering into operations[] + post
        if "script" in args and args.get("script") is not None:
            from . import apvm_lite
            raw_script = args["script"]
            if isinstance(raw_script, str) and raw_script.strip() and perf_flags.p1_apvm(env) and perf_flags.mars_chronos(env):
                from . import apvm_stream
                cs = apvm_stream.ChronosStreamSession(environ=env)
                cs.feed(raw_script)
                cs.finish()
                if cs.aborted and cs.errors:
                    err_msg = cs.errors[0]
                    return "invalid", err_msg, {
                        "tool": tool, "error": err_msg, "error_code": "APVM_ERROR", "scene_changed": False,
                    }, None
            try:
                base_args = {k: v for k, v in args.items() if k != "script"}
                args, meta = apvm_lite.compile_script_with_meta(
                    raw_script, base_args=base_args, environ=env,
                )
                compiled_proxy = meta.get("proxy_summary")
            except apvm_lite.ApvmError as err:
                err_code = "APVM_DISABLED" if isinstance(err, apvm_lite.ApvmDisabledError) else "APVM_ERROR"
                return "invalid", str(err), {
                    "tool": tool, "error": str(err), "error_code": err_code, "scene_changed": False,
                }, None

        # 1. File-based program & $include expansion
        try:
            args = program_files.expand_inline_includes(
                args, workspace_root=session.target.parent,
                state_directory=session.state_directory, environ=session.environ,
            )
        except (ValueError, FileNotFoundError, OSError) as err:
            return "invalid", str(err), {"tool": tool, "error": str(err), "scene_changed": False}, None

        # 2. Named checkpoint restore (instant rollback without re-running ops!)
        if args.get("restore_checkpoint") and not args.get("operations") and not args.get("programs"):
            ckpt = str(args["restore_checkpoint"]).strip()
            rc, rmsg, rres = session.client.call(
                "angelo_query", {"queries": [{"kind": "SCENE_DIFF", "against": f"__restore__:{ckpt}"}]},
            )
            q_items = (rres or {}).get("results") if isinstance(rres, dict) else None
            data = (q_items[0].get("data") if isinstance(q_items, list) and q_items else None) or {"ok": False, "error": rmsg}
            ok = (rc == "ok" and isinstance(data, dict) and bool(data.get("ok")))
            if ok:
                tbl = getattr(session.client, "table", None)
                if tbl is not None and hasattr(tbl, "scene_handle"):
                    tbl.scene_handle = None
                session.client.call("angelo_query", {"queries": [{"kind": "SUMMARY"}]})
            return ("ok" if ok else "invalid"), (f"Restored checkpoint {ckpt!r}" if ok else str(data.get("error") or rmsg)), dict(data, scene_changed=ok), None

        # 3. Zero-cost (<5 ms) static preflight (mode='VALIDATE')
        if str(args.get("mode") or "").strip().upper() == "VALIDATE":
            preflight = program_preflight.validate_program_static(args)
            ok = bool(preflight.get("ok"))
            msg = "Program valid (0 errors)" if ok else f"Preflight found {preflight.get('error_count')} error(s)"
            return ("ok" if ok else "invalid"), msg, preflight, None

        # 4. Extract host-side post.* (export, render, assert, checkpoint) & context-budget controls
        defer_save = _hzl.should_defer_save(args, tool_name=tool, environ=session.environ)
        try:
            clean_args, host_post = headless_fast_path.extract_host_post_actions(args)
        except ValueError as err:
            return "invalid", str(err), {"tool": tool, "error": str(err), "scene_changed": False}, None

        # Optional restore_checkpoint BEFORE running operations
        if isinstance(host_post, dict) and host_post.get("restore_checkpoint"):
            ckpt = str(host_post.pop("restore_checkpoint")).strip()
            rc, rmsg, _ = session.client.call(
                "angelo_query", {"queries": [{"kind": "SCENE_DIFF", "against": f"__restore__:{ckpt}"}]},
            )
            if rc != "ok":
                return rc, rmsg, {"tool": tool, "error": rmsg, "scene_changed": False}, None
            tbl = getattr(session.client, "table", None)
            if tbl is not None and hasattr(tbl, "scene_handle"):
                tbl.scene_handle = None
            session.client.call("angelo_query", {"queries": [{"kind": "SUMMARY"}]})

        # Default headless detail mode to 'delta' unless caller explicitly asked for 'full'/'summary'
        if host_post is None:
            host_post = {"detail": "delta"}
        else:
            host_post.setdefault("detail", "delta")

        code, message, result = headless_fast_path.run_program_with_on_error(
            session.client, clean_args, deliver_out=deliver_out, defer_save=defer_save,
        )
        # Journal committed operations so `program dump` can export clean replayable .ang.json
        if code == "ok" and isinstance(clean_args.get("operations"), list):
            journal = getattr(session, "_program_journal", None)
            if journal is None:
                journal = session._program_journal = []
            journal.append({"operations": list(clean_args["operations"])})
        if code == "ok" and isinstance(result, dict):
            if mars_extra:
                result = dict(result, **mars_extra)
            result = _attach_spatial_digest(session, clean_args, compiled_proxy, result)
        return code, message, result, host_post

    # Standard tool call + bounded query budget compaction + MARS-14/MARS-15 hooks
    q_detail = args.pop("detail", None) if (tool == "angelo_query" and isinstance(args, dict)) else None
    q_max_bytes = args.pop("max_bytes", None) if (tool == "angelo_query" and isinstance(args, dict)) else None
    imp_decompile = bool(args.pop("decompile_apvm", False)) if (tool == "angelo_import_file" and isinstance(args, dict)) else False
    imp_tol = args.pop("decompile_tolerance", None) if (tool == "angelo_import_file" and isinstance(args, dict)) else None
    code, message, result = session.client.call(tool, args, deliver_out=deliver_out)
    if tool == "angelo_query" and code == "ok" and isinstance(result, dict):
        result = _attach_semantic_graph(session, result, q_detail=q_detail, q_max_bytes=q_max_bytes)
        if str(q_detail or "delta").lower() != "full":
            limit = int(q_max_bytes or context_budget.DEFAULT_QUERY_MAX_BYTES)
            result = context_budget.compact_payload_to_budget(result, tag="angelo_query", max_bytes=limit, store=store)
    elif tool == "angelo_import_file" and imp_decompile and code == "ok" and isinstance(result, dict):
        result = _attach_decompiled_apvm(session, args, result, tolerance=imp_tol)
    return code, message, result, None
