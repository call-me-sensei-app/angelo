# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pillar II: Zero-lifecycle auto-open, RAM-resident defer-save, multi-camera post.render, and scoped $alias rebind.

Pure stdlib + Angelo pure-Python spec modules (NO_NUMPY_OK; zero ``bpy``); cross-platform across
macOS, Windows, and Linux. Gated behind ``perf_flags.p1_zero_lifecycle()`` and ``perf_flags.p1_defer_save()``.
"""

import json, os, secrets, shutil, sys, tempfile, time  # noqa: E401
from pathlib import Path

from . import identifiers, perf_flags

AUTO_OPEN_TOOLS = frozenset({"angelo_scene_program", "angelo_query", "angelo_measure", "angelo_view",
                             "angelo_job_start", "angelo_export_file", "angelo_import_file"})
MAX_POST_RENDERS = 8
_AUTO_OPEN_OPT_KEYS = ("studios", "profile", "in_place", "preview", "include_signatures")
_TOOLS_WITH_OWN_OUTPUT = frozenset({"angelo_export_file", "angelo_job_start"})
_TOOLS_WITH_NON_BLEND_FILE = frozenset({"angelo_scene_program", "angelo_import_file"})
_ALLOWED_RENDER_KEYS = frozenset({"output", "path", "camera", "resolution", "samples", "format",
                                  "frame_start", "minutes", "overwrite", "attach_thumbnail"})
_SESSION_META_EXTRA_KEYS = ("active_studios", "studio_signatures", "action_signatures")


def _is_blend_path(raw_file): return isinstance(raw_file, str) and raw_file.strip().lower().endswith(".blend")


def _norm_compare_path(path_obj):
    norm = os.path.normcase(str(Path(path_obj).resolve(strict=False)))
    return norm.casefold() if sys.platform in ("darwin", "win32") else norm


def _same_blend_target(session, raw_file, open_args=None):
    if session is None or not isinstance(raw_file, str) or not raw_file.strip(): return False
    try:
        client = getattr(session, "client", None)
        if client is None or not client.alive() or session.is_expired(): return False
    except Exception: return False  # noqa: BLE001
    if isinstance(open_args, dict):
        if open_args.get("in_place") and not getattr(session, "in_place", False): return False
        if open_args.get("output"):
            tgt = getattr(session, "target", None)
            if tgt is None or _norm_compare_path(open_args["output"]) != _norm_compare_path(tgt): return False
    cand = Path(raw_file.strip())
    if not cand.is_absolute(): return False
    try:
        from . import external_background_paths as bg_paths
        bg_paths.check_no_link_ancestors(cand, include_leaf=True, label="file")
        cand_norm = _norm_compare_path(cand)
        return any(ex is not None and cand_norm == _norm_compare_path(ex)
                   for ex in (getattr(session, "source", None), getattr(session, "target", None)))
    except Exception: return False  # noqa: BLE001


def _close_existing_background(server, session):
    try: flush_deferred_save_if_dirty(session)
    except Exception: pass  # noqa: BLE001
    if hasattr(server, "hidden_tool"):
        try: server.hidden_tool("angelo_close_file", {}); return
        except Exception: pass  # noqa: BLE001
    try: session.close()
    except Exception: pass  # noqa: BLE001
    if getattr(server, "_background_session", None) is session: server._background_session = None


def maybe_auto_open_session(server, tool_name, arguments, *, environ=None):
    """Implicitly open/reuse a background ``.blend`` session when a direct/file tool passes ``file`` -> ``(args, meta)``."""
    if not perf_flags.p1_zero_lifecycle(environ=environ) or tool_name not in AUTO_OPEN_TOOLS or not isinstance(arguments, dict) or "file" not in arguments:
        return arguments, None
    raw_file = arguments.get("file")
    if not isinstance(raw_file, str) or not raw_file.strip() or (tool_name in _TOOLS_WITH_NON_BLEND_FILE and not _is_blend_path(raw_file)):
        return arguments, None
    t0, cleaned = time.perf_counter(), dict(arguments)
    file_text = str(cleaned.pop("file")).strip()
    open_args = {"file": file_text, "mode": "background", "include_signatures": True}
    for key in _AUTO_OPEN_OPT_KEYS:
        if key in cleaned: open_args[key] = cleaned.pop(key)
    if tool_name not in _TOOLS_WITH_OWN_OUTPUT and "output" in cleaned: open_args["output"] = cleaned.pop("output")

    existing = server._get_background() if hasattr(server, "_get_background") else getattr(server, "_background_session", None)
    if _same_blend_target(existing, file_text, open_args):
        meta = {"ok": True, "auto_opened": False, "reused": True,
                "file": str(getattr(existing, "source", file_text)), "working_file": str(getattr(existing, "target", file_text))}
        if ("studios" in open_args or "profile" in open_args) and not getattr(existing, "read_only", False):
            from . import studio_profiles
            try:
                req = studio_profiles.extract_requested_profiles(open_args, default_profiles=getattr(server, "default_profiles", ()))
                studio_profiles.attach_open_file_signatures(meta, open_args, default_profiles=req)
            except ValueError as err:
                from .external_mcp_hidden import coded
                return cleaned, {"ok": False, "auto_opened": False, "reused": True, "error_result": coded("invalid", str(err))}
        perf_flags.record_trace("auto_open_reuse", (time.perf_counter() - t0) * 1000.0, tool=tool_name, environ=environ)
        return cleaned, meta

    if existing is not None: _close_existing_background(server, existing)
    if hasattr(server, "_open_background_file"): open_res = server._open_background_file(open_args)
    elif hasattr(server, "hidden_tool"): open_res = server.hidden_tool("angelo_open_file", open_args)
    elif hasattr(server, "_open_background"): open_res = server._open_background(open_args)
    else:
        from .external_mcp_hidden import coded
        open_res = coded("unavailable", "Server does not support background auto-open")

    perf_flags.record_trace("auto_open_session", (time.perf_counter() - t0) * 1000.0, tool=tool_name, environ=environ)
    if not isinstance(open_res, dict) or open_res.get("isError"):
        return cleaned, {"ok": False, "auto_opened": False, "reused": False, "error_result": open_res}
    sc = open_res.get("structuredContent") if isinstance(open_res.get("structuredContent"), dict) else {}
    meta = {"ok": True, "auto_opened": True, "reused": False, "file": sc.get("file") or file_text,
            "working_file": sc.get("working_file"), "created_new": bool(sc.get("created_new")), "read_only": bool(sc.get("read_only"))}
    for key in _SESSION_META_EXTRA_KEYS:
        if key in sc: meta[key] = sc[key]
    return cleaned, meta


def _valid_workspace_dir(cand, state_dir, env):
    try:
        p = Path(cand).expanduser()
        if not p.is_absolute() or not p.is_dir() or p == p.parent or not os.access(p, os.W_OK): return None
        from . import external_background_paths as bg_paths
        bg_paths.check_no_link_ancestors(p, include_leaf=True, label="workspace")
        return None if bg_paths._is_private_path(p, state_directory=state_dir, environ=env) else p
    except Exception: return None  # noqa: BLE001

def _hinted_abs_paths(arguments):
    if not isinstance(arguments, dict): return
    for key in ("file", "output", "export_glb", "export_path"):
        if isinstance(v := arguments.get(key), str) and v.strip(): yield v.strip()
    if isinstance(post := arguments.get("post"), dict):
        for pk in ("export", "render"):
            pv = post.get(pk)
            for item in (pv if isinstance(pv, list) else ([pv] if isinstance(pv, dict) else ())):
                if isinstance(item, dict) and isinstance(raw := (item.get("output") or item.get("path")), str) and raw.strip(): yield raw.strip()

def default_blank_session_path(server, tool_name, arguments, *, environ=None):
    """Pick a safe writable non-colliding ``.blend`` path for an implicit blank headless session."""
    env, state_dir = (os.environ if environ is None else environ), getattr(server, "state", None)
    ws_dir = _valid_workspace_dir(env_wd, state_dir, env) if (env_wd := str(env.get("ANGELO_MCP_WORKDIR", "") or "").strip()) else None
    if ws_dir is None:
        for raw in _hinted_abs_paths(arguments):
            if (p := Path(raw).expanduser()).is_absolute() and (ws_dir := _valid_workspace_dir(p.parent, state_dir, env)) is not None: break
    if ws_dir is None:
        try: ws_dir = _valid_workspace_dir(Path.cwd(), state_dir, env)
        except OSError: ws_dir = None
    if ws_dir is None:
        ex_tmp = getattr(server, "_default_blank_dir", None)
        ws_dir = (_valid_workspace_dir(ex_tmp, state_dir, env) if ex_tmp else None) or Path(tempfile.mkdtemp(prefix="angelo-ws-")).resolve()
        server._default_blank_dir = ws_dir
    if not os.path.lexists(cand := ws_dir / "angelo_session.blend"): return cand
    for _ in range(16):
        if not os.path.lexists(cand := ws_dir / f"angelo_session_{secrets.token_hex(4)}.blend"): return cand
    return ws_dir / f"angelo_session_{secrets.token_hex(8)}.blend"

def discard_stale_blank_session(session):
    """Close an expired or untouched auto-default blank session and remove its owned placeholder file."""
    if session is None: return
    try: session.close(save_on_close=False)
    except Exception: pass  # noqa: BLE001
    if getattr(session, "_auto_default", False) and getattr(session, "dirty_calls", 0) == 0:
        try:
            from . import external_background
            external_background.remove_if_owned(getattr(session, "target", None), getattr(session, "created_identity", None))
        except Exception: pass  # noqa: BLE001

def cleanup_default_blank_dir(server):
    if (tmp_dir := getattr(server, "_default_blank_dir", None)) is not None:
        server._default_blank_dir = None; shutil.rmtree(tmp_dir, ignore_errors=True)


def maybe_auto_open_default_blank_session(server, tool_name, arguments, *, environ=None):
    """Auto-open an empty default headless session when a scene/file tool runs before ``angelo_open_file``."""
    if (not perf_flags.p1_zero_lifecycle(environ=environ) or getattr(server, "_active_mode", lambda: "compact")() != "headless"
            or tool_name in ("angelo_open_file", "angelo_file_status", "angelo_close_file", "angelo_action_catalog_search", "angelo_call_tool")
            or (isinstance(arguments, dict) and arguments.get("part") is not None)
            or getattr(server, "_background_expired", False)):
        return None
    if (server._get_background() if hasattr(server, "_get_background") else getattr(server, "_background_session", None)) is not None:
        return None
    from . import mcp_tool_routing
    if tool_name not in AUTO_OPEN_TOOLS and tool_name not in mcp_tool_routing.headless_background_direct_tools():
        return None
    t0, blank_path = time.perf_counter(), default_blank_session_path(server, tool_name, arguments, environ=environ)
    open_args = {"file": str(blank_path), "mode": "background", "include_signatures": False,
                 **({k: arguments[k] for k in ("studios", "profile") if k in arguments and arguments[k] is not None} if isinstance(arguments, dict) else {})}
    if hasattr(server, "_open_background_file"): open_res = server._open_background_file(open_args)
    elif hasattr(server, "hidden_tool"): open_res = server.hidden_tool("angelo_open_file", open_args)
    elif hasattr(server, "_open_background"): open_res = server._open_background(open_args)
    else: return None
    perf_flags.record_trace("auto_open_default_blank", (time.perf_counter() - t0) * 1000.0, tool=tool_name, environ=environ)
    if not isinstance(open_res, dict) or open_res.get("isError"):
        return {"ok": False, "auto_opened": False, "default_blank": True, "error_result": open_res}
    if (sess := (server._get_background() if hasattr(server, "_get_background") else getattr(server, "_background_session", None))) is not None:
        sess._auto_default = True
    sc = open_res.get("structuredContent") if isinstance(open_res.get("structuredContent"), dict) else {}
    meta = {"ok": True, "auto_opened": True, "default_blank": True, "reused": False,
            "file": sc.get("file") or str(blank_path), "working_file": sc.get("working_file"),
            "created_new": bool(sc.get("created_new", True)), "read_only": bool(sc.get("read_only")),
            **{k: sc[k] for k in _SESSION_META_EXTRA_KEYS if k in sc}}
    if "action_signatures" not in meta:
        meta["discovery"] = mcp_tool_routing.auto_open_discovery_summary()
    return meta


def attach_auto_open_meta(mcp_result, auto_open_meta):
    """Attach a compact ``session_opened`` summary onto a successful MCP tool result."""
    if (not isinstance(mcp_result, dict) or mcp_result.get("isError")
            or not isinstance(auto_open_meta, dict) or not auto_open_meta.get("ok")):
        return mcp_result
    summary = {k: v for k, v in auto_open_meta.items() if k not in ("ok", "error_result") and v is not None}
    out = dict(mcp_result)
    sc = dict(out["structuredContent"]) if isinstance(out.get("structuredContent"), dict) else None
    if sc is not None:
        sc["session_opened"] = summary; out["structuredContent"] = sc
        content = list(out.get("content") or ())
        if content and isinstance(content[-1], dict) and content[-1].get("type") == "text":
            try:
                parsed = json.loads(content[-1]["text"])
                if isinstance(parsed, dict):
                    parsed["session_opened"] = summary
                    content[-1] = {"type": "text", "text": json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))}
                    out["content"] = content
            except ValueError: pass
    return out


def should_defer_save(arguments, *, tool_name="angelo_scene_program", environ=None):
    """Return True when a background edit should stay RAM-resident and defer ``.blend`` serialization."""
    if not perf_flags.p1_defer_save(environ=environ) or tool_name != "angelo_scene_program": return False
    if not isinstance(arguments, dict): return True
    if arguments.get("rollback") or str(arguments.get("mode") or "APPLY").strip().upper() in ("PREVIEW", "VALIDATE"):
        return False
    post = arguments.get("post")
    if isinstance(post, dict):
        sv = post.get("save")
        if sv is True or (isinstance(sv, str) and sv.strip()): return False
    return True


def flush_deferred_save_if_dirty(session):
    """Flush unsaved RAM mutations in ``session`` to disk via ``session.client.save(if_dirty=True)``."""
    if session is None or getattr(session, "read_only", False) or getattr(session, "_closed", False):
        return {"flushed": False, "saved_path": None, "reason": "skipped"}
    client = getattr(session, "client", None)
    if client is None or not client.alive(): return {"flushed": False, "saved_path": None, "reason": "not_alive"}
    state_dir, client_label = getattr(session, "state_directory", None), getattr(session, "client_label", None)
    if state_dir is not None and client_label:
        from . import external_background_paths as bg_paths
        stamp, conn = bg_paths.app_connection_stamp(state_dir, client_label), getattr(session, "_connection_stamp", None)
        if stamp is None or (conn is not None and (stamp[0], stamp[1], stamp[3]) != (conn[0], conn[1], conn[3])):
            return {"flushed": False, "saved_path": None, "reason": "connection_revoked"}
    saved = client.save(if_dirty=True)
    if saved:
        if hasattr(client, "last_call_saved"): client.last_call_saved = True
        return {"flushed": True, "saved_path": str(saved), "revision": getattr(client, "revision", None)}
    return {"flushed": False, "saved_path": None, "reason": "clean"}


def _validate_one_post_render(entry, label="post.render", *, allow_camera=True):
    if not isinstance(entry, dict) or not entry: raise ValueError(f"{label} must be a non-empty object with 'output'")
    if (extra := set(entry) - _ALLOWED_RENDER_KEYS): raise ValueError(f"{label} contains unsupported key(s): {sorted(extra)}")
    raw_out = entry.get("output") if entry.get("output") is not None else entry.get("path")
    if not isinstance(raw_out, str) or not raw_out.strip(): raise ValueError(f"{label} requires a non-empty relative 'output' filename")
    out = {"output": raw_out.strip()}
    if (cam := entry.get("camera")) is not None:
        if not allow_camera: raise ValueError(f"{label}.camera requires ANGELO_P1_ZERO_LIFECYCLE=1")
        if not isinstance(cam, str) or not cam.strip(): raise ValueError(f"{label}.camera must be a non-empty string")
        out["camera"] = cam.strip()
    if (res := entry.get("resolution")) is not None:
        if not isinstance(res, (list, tuple)) or len(res) != 2 or any(type(v) is not int or v <= 0 for v in res):
            raise ValueError(f"{label}.resolution must be [width, height] positive integers")
        out["resolution"] = [int(res[0]), int(res[1])]
    if (samples := entry.get("samples")) is not None:
        if type(samples) is not int or samples <= 0: raise ValueError(f"{label}.samples must be a positive integer")
        out["samples"] = int(samples)
    if (fmt := entry.get("format")) is not None:
        if not isinstance(fmt, str) or not fmt.strip(): raise ValueError(f"{label}.format must be a non-empty format string")
        out["format"] = fmt.strip().upper()
    if (fs := entry.get("frame_start")) is not None:
        if type(fs) is not int: raise ValueError(f"{label}.frame_start must be an integer")
        out["frame_start"] = int(fs)
    if (mins := entry.get("minutes")) is not None:
        if type(mins) not in (int, float) or float(mins) <= 0: raise ValueError(f"{label}.minutes must be a positive number")
        out["minutes"] = float(mins)
    for bkey in ("overwrite", "attach_thumbnail"):
        if (bv := entry.get(bkey)) is not None:
            if type(bv) is not bool: raise ValueError(f"{label}.{bkey} must be a boolean")
            out[bkey] = bv
    return out


def normalize_post_renders(raw_render, *, environ=None):
    """Normalize ``post.render`` (single dict OR list of 1-8 shot dicts) -> ``(shots_list, was_list)``."""
    enabled = perf_flags.p1_zero_lifecycle(environ=environ)
    if isinstance(raw_render, list):
        if not enabled: raise ValueError("post.render list requires ANGELO_P1_ZERO_LIFECYCLE=1 (pass a single render object)")
        if not (1 <= len(raw_render) <= MAX_POST_RENDERS):
            raise ValueError(f"post.render list must contain 1-{MAX_POST_RENDERS} render shot specs")
        return [_validate_one_post_render(e, f"post.render[{i}]", allow_camera=True) for i, e in enumerate(raw_render)], True
    if isinstance(raw_render, dict): return [_validate_one_post_render(raw_render, "post.render", allow_camera=enabled)], False
    raise ValueError(f"post.render must be an object with 'output' or a list of 1-{MAX_POST_RENDERS} objects")


def _resolve_camera_handle(session, camera_ref):
    if not isinstance(camera_ref, str) or not camera_ref.strip(): return None
    cam, client = camera_ref.strip(), getattr(session, "client", None)
    if cam.startswith("$"): return (getattr(client, "session_aliases", None) or {}).get(cam, cam)
    if identifiers.LONG_HANDLE.fullmatch(cam): return cam
    if identifiers.SHORT_HANDLE.fullmatch(cam):
        table = getattr(client, "table", None)
        return (table.known_handle(cam) if table is not None else None) or cam
    if client is not None and hasattr(client, "call"):
        qc, _qm, qr = client.call("angelo_query", {"queries": [{"kind": "SEARCH", "pattern": cam, "type": "CAMERA", "fields": ["name", "type"]}]})
        if qc == "ok" and isinstance(qr, dict):
            for item in qr.get("results") or ():
                for row in ((item.get("data") or {}).get("objects") if isinstance(item, dict) else None) or ():
                    if isinstance(row, dict) and row.get("name") == cam: return row.get("object") or row.get("handle") or cam
    return cam


def _current_active_camera(session):
    client = getattr(session, "client", None)
    if client is None or not hasattr(client, "call"): return None
    try:
        qc, _qm, qr = client.call("angelo_query", {"queries": [{"kind": "SETTINGS"}]})
        if qc == "ok" and isinstance(qr, dict):
            for item in qr.get("results") or ():
                vals = (item.get("data") or {}).get("values") if isinstance(item, dict) else None
                if isinstance(vals, dict) and vals.get("camera"): return vals["camera"]
    except Exception: pass  # noqa: BLE001
    return None


def _switch_active_camera(session, cam_handle):
    return session.client.call("angelo_scene_program", {"mode": "APPLY", "operations": [
        {"kind": "property_set", "target": None, "parameters": {"values": {"camera": cam_handle}}},
    ]}, defer_save=True)


def _run_batch_rpc(session, shots, batch_fn, merged_imgs, img_budget):
    from . import external_background_paths as bg_paths, external_requests, headless_worker_helpers as hwh, worker_render
    roots = bg_paths._projection_roots(getattr(session, "state_directory", None), getattr(session, "environ", None))
    prepared, receipts, last_jid = [], [], None
    try:
        for shot in shots:
            rel_out, fmt = worker_render.prepare_background_render_output(
                session.target.parent, shot["output"], shot.get("format", "PNG"),
                state_directory=getattr(session, "state_directory", None), environ=getattr(session, "environ", None))
            req_min = float(shot["minutes"]) if shot.get("minutes") is not None else worker_render.DEFAULT_STILL_MINUTES
            if req_min > worker_render.MAX_STILL_MINUTES:
                raise ValueError(f"post.render minutes must be at most {int(worker_render.MAX_STILL_MINUTES)}")
            with session._lock:
                ov = shot.get("overwrite")
                allow_ov = (rel_out in session.__dict__.setdefault("_rendered_outputs", set())) if ov is None else bool(ov)
            prepared.append({"relative_output": rel_out, "output": rel_out, "format": fmt,
                             "camera": _resolve_camera_handle(session, shot.get("camera")),
                             "resolution": shot.get("resolution"), "samples": shot.get("samples"),
                             "frame_start": shot.get("frame_start"), "budget_seconds": max(5.0, req_min * 60.0),
                             "overwrite": allow_ov, "attach_thumbnail": bool(shot.get("attach_thumbnail", True))})
        raw_resp = batch_fn(prepared)
        raw_reports = raw_resp if isinstance(raw_resp, list) else (
            raw_resp.get("renders") or raw_resp.get("results") or raw_resp.get("shots") if isinstance(raw_resp, dict) else None)
        if not isinstance(raw_reports, list) or len(raw_reports) != len(prepared):
            return receipts, last_jid, "Background batch render returned an unexpected response"
        for p_shot, rep in zip(prepared, raw_reports):
            if not isinstance(rep, dict) or rep.get("ok") is False or rep.get("error"):
                return receipts, last_jid, (rep.get("error") if isinstance(rep, dict) else None) or "post.render batch shot failed"
            if rep.get("output_path") and getattr(session, "target", None) is not None:
                try:
                    rel = Path(rep["output_path"]).resolve().relative_to(session.target.parent.resolve()).as_posix()
                    rep = dict(rep, relative_path=rel)
                    with session._lock: session.__dict__.setdefault("_rendered_outputs", set()).add(rel)
                except (OSError, ValueError): pass
            proj = external_requests.project(hwh.register_background_job(session, rep, attach_thumbnail=p_shot["attach_thumbnail"]), roots)
            if isinstance(proj, dict) and isinstance(proj.get("images"), list): hwh.append_bounded_images(merged_imgs, proj["images"], img_budget)
            receipts.append({k: v for k, v in proj.items() if k != "images"} if isinstance(proj, dict) else proj)
            if isinstance(proj, dict) and proj.get("job_id"): last_jid = proj["job_id"]
        return receipts, last_jid, None
    except Exception as err:  # noqa: BLE001
        return receipts, last_jid, bg_paths._project_text(f"post.render batch failed: {err}", roots)


def _run_sequential_renders(session, shots, merged_imgs, img_budget):
    from . import external_direct, headless_worker_helpers as hwh
    any_cam = any(s.get("camera") for s in shots)
    orig_cam = active_cam = _current_active_camera(session) if any_cam else None
    receipts, last_jid, failed_msg = [], None, None
    try:
        for shot in shots:
            if shot.get("camera"):
                cam_h = _resolve_camera_handle(session, shot["camera"])
                sc_code, sc_msg, _ = _switch_active_camera(session, cam_h)
                if sc_code != "ok": failed_msg = f"Failed to switch camera to {shot['camera']!r}: {sc_msg}"; break
                active_cam = cam_h
            r_env = hwh.run_post_render_for_session(session, shot)
            r_res = r_env.get("result") if isinstance(r_env, dict) else None
            if isinstance(r_env, dict) and r_env.get("code") == "ok" and isinstance(r_res, dict):
                if isinstance(r_res.get("images"), list): hwh.append_bounded_images(merged_imgs, r_res["images"], img_budget)
                entry = {k: v for k, v in r_res.items() if k != "images"}
                if shot.get("camera"): entry.setdefault("camera", shot["camera"])
                receipts.append(entry)
                if r_res.get("job_id"): last_jid = r_res["job_id"]
            else:
                failed_msg = (r_env or {}).get("message") or "post.render failed"; break
    finally:
        if any_cam and orig_cam is not None and active_cam != orig_cam:
            try: _switch_active_camera(session, orig_cam)
            except Exception: pass  # noqa: BLE001
    return receipts, last_jid, failed_msg


def run_post_render_batch(session, result, shots, *, was_list=False, environ=None):
    """Execute 1-8 ``post.render`` shots (single-sync Cycles GPU batch RPC when available, else sequential fallback)."""
    from . import external_direct, headless_worker_helpers as hwh
    shots = [shots] if isinstance(shots, dict) else list(shots or ())
    if not shots: return result
    if len(shots) == 1 and not shots[0].get("camera"):
        merged = hwh.merge_post_render_result(session, result, shots[0])
        if was_list and isinstance(merged.get("post"), dict) and "render" in merged["post"] and not isinstance(merged["post"]["render"], list):
            merged = dict(merged, post=dict(merged["post"], render=[merged["post"]["render"]]))
        return merged
    post_dict, img_budget = dict(result.get("post") or {"ok": True, "completed": []}), int(external_direct.MAX_TOTAL_IMAGE_BYTES * 4 // 3)
    merged_imgs, batch_fn = list(result.get("images") or ()), getattr(getattr(session, "client", None), "render_stills_batch", None)
    if callable(batch_fn) and perf_flags.p1_zero_lifecycle(environ=environ):
        receipts, last_jid, failed_msg = _run_batch_rpc(session, shots, batch_fn, merged_imgs, img_budget)
    else:
        receipts, last_jid, failed_msg = _run_sequential_renders(session, shots, merged_imgs, img_budget)
    if failed_msg is None:
        post_dict["render"] = receipts if was_list else receipts[0]
        post_dict["completed"] = list(post_dict.get("completed") or ()) + ["render"]
    else:
        if receipts: post_dict["render"] = receipts
        post_dict.update(ok=False, failed_step="render", error=failed_msg)
    out = dict(result, post=post_dict)
    if merged_imgs: out["images"] = merged_imgs
    if last_jid: out.update(job_id=last_jid, last_job=last_jid)
    return out


def allow_scoped_alias_rebind(environ=None):
    """Return True when cross-program ``$alias`` lexical shadowing is enabled (Pillar II)."""
    return perf_flags.p1_zero_lifecycle(environ=environ)


def _op_declared_aliases(op):
    from .headless_session_batch import _created_aliases_in_ops, _norm_alias
    found = list(_created_aliases_in_ops([op]))
    if isinstance(op, dict) and isinstance(op.get("parameters"), dict) and (norm := _norm_alias(op["parameters"].get("camera_alias"))):
        found.append(norm)
    return found


def resolve_scoped_session_aliases(ops, session_aliases, table, *, allow_rebind=None, environ=None):
    """Lexically scope session ``$aliases`` across one program's ``ops`` -> ``(new_ops, final_lookup, created)``."""
    from .headless_session_batch import AliasCollisionError, _resolve_long, _rewrite_refs
    scoped = allow_scoped_alias_rebind(environ=environ) if allow_rebind is None else bool(allow_rebind)
    long_lookup = dict(session_aliases or {})
    short_lookup = {a: (table.short_handle(lh) if table is not None else lh) for a, lh in long_lookup.items()}
    live_prior, in_program_live, deleted_aliases, shadowed_aliases, new_ops = dict(long_lookup), set(), set(), set(), []
    for op in ops if isinstance(ops, list) else ():
        if not isinstance(op, dict): new_ops.append(op); continue
        op_created, seen_in_op = _op_declared_aliases(op), set()
        for alias in op_created:
            if alias in seen_in_op or alias in in_program_live:
                raise AliasCollisionError(f"Duplicate alias {alias!r} declared more than once within the same angelo_scene_program; choose distinct alias names.")
            seen_in_op.add(alias)
            if not scoped and alias in live_prior:
                raise AliasCollisionError(f"Session alias {alias!r} is already bound to {short_lookup.get(alias, live_prior[alias])} in this session; choose a distinct alias name.")
        active_lookup = {k: v for k, v in long_lookup.items() if k not in deleted_aliases}
        rewritten = (_rewrite_refs(op, active_lookup, in_program_created=shadowed_aliases, expand_shorts_table=table)
                     if (active_lookup or table is not None) else op)
        new_ops.append(rewritten)
        if op.get("kind") == "object_delete":
            raw_t = op.get("target")
            del_lh = _resolve_long(rewritten.get("target") if isinstance(rewritten, dict) else raw_t, table)
            if isinstance(raw_t, str) and raw_t.startswith("$"):
                if raw_t in in_program_live: in_program_live.discard(raw_t)
                else: live_prior.pop(raw_t, None); deleted_aliases.add(raw_t)
            if del_lh:
                for ak in [k for k, v in live_prior.items() if v == del_lh]: live_prior.pop(ak, None); deleted_aliases.add(ak)
        in_program_live.update(op_created); shadowed_aliases.update(op_created)
    return new_ops, {k: v for k, v in long_lookup.items() if k not in deleted_aliases}, shadowed_aliases


def validate_scoped_batch_aliases(programs, session_aliases, table=None, *, allow_rebind=None, environ=None):
    """Pre-validate ``programs[]`` batch aliases honoring scoped cross-program rebinding."""
    from .headless_session_batch import _resolve_long
    scoped, sim_prior = (allow_scoped_alias_rebind(environ=environ) if allow_rebind is None else bool(allow_rebind)), dict(session_aliases or {})
    for idx, sub in enumerate(programs if isinstance(programs, list) else ()):
        in_prog = set()
        for op_i, op in enumerate((sub.get("operations") if isinstance(sub, dict) else None) or ()):
            if not isinstance(op, dict): continue
            for alias in _op_declared_aliases(op):
                if alias in in_prog: return f"programs[{idx}] declares duplicate alias {alias!r} within the same sub-program"
                if not scoped and alias in sim_prior: return f"programs[{idx}] redefines already-bound session alias {alias!r}"
                in_prog.add(alias); sim_prior[alias] = f"__pending__:{idx}:{op_i}:{alias}"
            if op.get("kind") == "object_delete":
                raw_t = op.get("target")
                if isinstance(raw_t, str) and raw_t.startswith("$"): in_prog.discard(raw_t); sim_prior.pop(raw_t, None)
                if (del_lh := _resolve_long(raw_t, table)):
                    for ak in [k for k, v in sim_prior.items() if v == del_lh]: sim_prior.pop(ak, None)
    return None
