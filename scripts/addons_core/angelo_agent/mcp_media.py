# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Media Studio generation over official provider MCP servers (Streamable HTTP + OAuth).

No bpy. Routes Image, 3D, and Video generation jobs for ``*_mcp`` subscription connections through
``mcp_client.McpClient`` using live tool-schema introspection, async task polling, resumable task
handles, progress streaming, and Angelo's existing artifact validation + atomic file installation.
"""

import base64
import time
import uuid

from . import grant_guard as _grant_guard  # noqa: E402
from . import connection_access, fal_video, managed_policy, mcp_media_args as mma, mcp_sessions
from .fal_video import MonitoringPaused, TIMEOUT_SECONDS, _load_all, _write, load_video, publish_images
from .mcp_client import McpClient, McpError
from .provider_registry import GENAI, spec_for
from .studio_http import GenerationCancelled, GenerationError, public_url, request_bytes
from .ui_text import n_

POLL_SECONDS = 3.0
MAX_POLL_FAILURES = 6
MAX_IMAGE = 32 * 1024 * 1024   # Aligned with studio_generation.MAX_IMAGE
MAX_MODEL = 150 * 1024 * 1024  # Aligned with studio_generation.MAX_MODEL
MAX_VIDEO = 250 * 1024 * 1024


def _fetch_media(transport, url, limit):
    if transport is request_bytes:
        return transport(url, headers={"User-Agent": "Angelo-MediaStudio/0.1"}, limit=limit, service=False, follow_redirects=3)
    return transport(url, limit=limit, service=False)


def _save_blob_or_url(payload, urls, directory, task_ref, transport, filename, limit, validator, empty_msg):
    last_err = None
    for blob in payload.get("blobs") or ():
        try:
            raw = base64.b64decode(blob["data"], validate=True)
            if validator(raw):
                _write(directory, filename, raw, task_ref)
                return {"status": "ready", "progress": 100, "files": [filename], "thumbnail": ""}
        except (ValueError, TypeError, GenerationError) as err:
            last_err = err
    for url in urls[:4]:
        try:
            public_url(url)
            raw = _fetch_media(transport, url, limit)
            if validator(raw):
                _write(directory, filename, raw, task_ref)
                return {"status": "ready", "progress": 100, "files": [filename], "thumbnail": ""}
        except (ValueError, GenerationError) as err:
            last_err = err
    raise last_err or GenerationError(empty_msg)


def _save_output(kind, payload, directory, transport, task_ref=""):
    """Validate and atomically install MCP output artifact(s) into ``directory``."""
    urls = mma.extract_media_urls(payload, kind)
    last_err = None
    if kind == "IMAGE":
        from .studio_generation import validated_image
        images = []
        for block in payload.get("images") or ():
            try:
                raw = base64.b64decode(block["data"], validate=True)
                images.append((f"image-{len(images) + 1}{validated_image(raw)}", raw))
            except (ValueError, TypeError, GenerationError) as err:
                last_err = err
            if len(images) >= 4: break
        if not images:
            for url in urls[:4]:
                try:
                    public_url(url)
                    raw = _fetch_media(transport, url, MAX_IMAGE)
                    images.append((f"image-{len(images) + 1}{validated_image(raw)}", raw))
                except (ValueError, GenerationError) as err:
                    last_err = err
        if images:
            for name, raw in images:
                _write(directory, name, raw, task_ref)
            if len(images) > 1:
                publish_images(directory, images, images[0][0], task_ref)
            names = [n for n, _ in images]
            return {"status": "ready", "progress": 100, "files": names, "thumbnail": names[0]}
        raise last_err or GenerationError(n_("The MCP server finished without returning a valid PNG, JPEG, or WebP image"))

    if kind == "3D":
        from .studio_generation import checked_glb
        return _save_blob_or_url(
            payload, urls, directory, task_ref, transport, "model.glb", MAX_MODEL,
            lambda raw: (checked_glb(raw), True)[1],
            n_("The MCP server finished without returning a valid GLB 3D model"),
        )

    return _save_blob_or_url(
        payload, urls, directory, task_ref, transport, "video.mp4", MAX_VIDEO,
        lambda raw: len(raw) >= 12 and raw[4:8] == b"ftyp",
        n_("The MCP server finished without returning a valid MP4 video"),
    )


def _tool_named(tools, name):
    return next((t for t in (tools or ()) if isinstance(t, dict) and t.get("name") == name), None)


def _scenario_scope(client, tools, options=None):
    """Resolve Scenario OAuth ``(team_id, project_id)`` via ``teams_list`` (honoring org-locked project_id)."""
    opts = dict(options or {})
    org_pid = managed_policy.current().scenario_project_id or ""
    tid = opts.get("team_id") or ""
    pid = org_pid or opts.get("project_id") or ""
    if tid and pid:
        return tid, pid
    if _tool_named(tools, "teams_list") is not None:
        try:
            res = client.call_tool("teams_list", {"response_format": "json"}, timeout=30)
            for obj in res.get("json_objects") or ():
                teams = obj.get("teams") if isinstance(obj, dict) else None
                if not isinstance(teams, list) or not teams:
                    continue
                chosen = teams[0]
                if pid:
                    for team in teams:
                        if any(isinstance(p, dict) and p.get("id") == pid for p in (team.get("projects") or ())):
                            chosen = team
                            break
                tid = tid or str(chosen.get("id") or "")
                if not pid:
                    projs = chosen.get("projects") or ()
                    if projs and isinstance(projs[0], dict):
                        pid = str(projs[0].get("id") or "")
                break
        except McpError:
            pass
    if tid and not pid and _tool_named(tools, "projects_list") is not None:
        try:
            res = client.call_tool("projects_list", {"team_id": tid, "response_format": "json"}, timeout=30)
            for obj in res.get("json_objects") or ():
                projs = obj.get("projects") if isinstance(obj, dict) else None
                if isinstance(projs, list) and projs and isinstance(projs[0], dict):
                    pid = str(projs[0].get("id") or "")
                    break
        except McpError:
            pass
    return tid, pid


def _put_presigned(put_url, data, mime, transport, extra_headers=None):
    public_url(put_url)
    headers = {"Content-Type": mime, "User-Agent": "Angelo-MediaStudio/0.1"}
    if isinstance(extra_headers, dict):
        for k, v in extra_headers.items():
            if (isinstance(k, str) and isinstance(v, str)
                    and k.lower() not in {"authorization", "host", "cookie", "content-length"}
                    and not any(c in "\r\n" for c in k + v)):
                for ek in [e for e in headers if e.lower() == k.lower()]: del headers[ek]
                headers[k] = v
    transport(put_url, method="PUT", headers=headers, body=data, service=False, accept=(200, 201, 204))

def _magnific_upload(client, data, mime, transport, cancel):
    ext = {"image/jpeg": "jpg", "image/webp": "webp"}.get(mime, "png")
    req = client.call_tool("creations_request_upload", {"mimeType": mime}, cancel=cancel, timeout=30)
    up = (req.get("json_objects") or [{}])[0]
    put_url, tmp_path = up.get("proxyUploadUrl") or up.get("uploadUrl") or up.get("url") or "", up.get("path") or ""
    if not (put_url and tmp_path): raise GenerationError(n_("Couldn't upload the input image to Magnific"))
    _put_presigned(put_url, data, mime, transport)
    fin = client.call_tool("creations_finalize_upload", {"path": tmp_path, "fileName": f"angelo-input.{ext}", "visible": False}, cancel=cancel, timeout=30)
    cid = mma.extract_task_id(fin)
    if not cid: raise GenerationError(n_("Couldn't finalize the uploaded image on Magnific"))
    return cid

def _presigned_upload(client, tool_name, args, id_keys, data, mime, transport, cancel, *, required=False):
    try:
        req = client.call_tool(tool_name, args, cancel=cancel, timeout=30)
        dicts = [d for obj in (req.get("json_objects") or ()) for d in mma.walk_dicts(obj)]
        hdr_ids = {id(d[k]) for d in dicts for k in ("upload_headers", "headers", "required_headers") if isinstance(d.get(k), dict)}
        non_hdr = [d for d in dicts if id(d) not in hdr_ids]
        put_url = next((d[k] for k in ("upload_url", "signed_url", "presigned_url", "put_url", "url")
                        for d in non_hdr if isinstance(d.get(k), str) and d[k].startswith("https://")), "")
        ident = next((str(d[k]) for k in id_keys for d in non_hdr
                      if isinstance(d.get(k), (str, int)) and not isinstance(d.get(k), bool) and str(d[k])), "") or mma.extract_file_token(req)
        extra = next((d[k] for k in ("upload_headers", "headers", "required_headers") for d in dicts if isinstance(d.get(k), dict)), None)
        if put_url and ident:
            _put_presigned(put_url, data, mime, transport, extra)
            return ident
    except McpError:
        if required: raise
        return ""
    if required: raise GenerationError(n_("The MCP server returned an invalid tool response"))
    return ""

def _upload_one(client, tools, service, upload_tool, data, mime, transport, cancel, scope=("", "")):
    b64, uri = base64.b64encode(data).decode("ascii"), f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    token, url = "", uri
    ext = {"image/jpeg": "jpg", "image/webp": "webp", "video/mp4": "mp4"}.get(mime, "png")
    if service == "magnific_api" and _tool_named(tools, "creations_request_upload") and _tool_named(tools, "creations_finalize_upload"):
        return url, b64, uri, _magnific_upload(client, data, mime, transport, cancel)
    if service == "tripo_api" and (grant_tool := _tool_named(tools, "tripo_create_image_upload_grant")):
        props = (grant_tool.get("inputSchema") or {}).get("properties")
        pool = {"content_type": mime, "mime_type": mime, "size_bytes": len(data), "file_size": len(data),
                "file_name": f"angelo-ref.{ext}", "filename": f"angelo-ref.{ext}", "idempotency_key": str(uuid.uuid4())}
        g_args = ({k: pool[k] for k in props if k in pool} if isinstance(props, dict) and props else {}) or {"content_type": mime, "size_bytes": len(data)}
        token = _presigned_upload(client, "tripo_create_image_upload_grant", g_args,
                                  ("object_key", "image_key", "resource_key", "file_key", "key"), data, mime, transport, cancel, required=True)
        return url, b64, uri, token
    if service == "meshy_api" and _tool_named(tools, "create_upload"):
        token = _presigned_upload(client, "create_upload", {"purpose": "image", "format": ext, "size_bytes": len(data)},
                                  ("upload_id", "id"), data, mime, transport, cancel)
        return url, b64, uri, token
    if service == "scenario_api" and _tool_named(tools, "upload_asset"):
        u_args = {"file_name": f"angelo-ref.{ext}", "content_type": mime, "kind": "image", "file_size": len(data),
                  "data": b64, "response_format": "json"}
        if scope[0]: u_args["team_id"] = scope[0]
        if scope[1]: u_args["project_id"] = scope[1]
        try:
            res = client.call_tool("upload_asset", u_args, cancel=cancel, timeout=60)
            aids = mma.extract_asset_ids(res)
            token = aids[0] if aids else mma.extract_task_id(res)
        except McpError:
            pass
        return url, b64, uri, token
    if service == "fal_api" and _tool_named(tools, "upload_file"):
        furl = _presigned_upload(client, "upload_file", {"prepare_upload": True, "file_name": f"angelo-ref.{ext}", "file_size": len(data)},
                                 ("file_url", "url"), data, mime, transport, cancel)
        return (furl or url), b64, uri, token
    if upload_tool is not None:
        args = mma.fit_arguments(upload_tool, {"image_b64": b64, "image_data_uri": uri, "content_type": mime, "mime_type": mime})
        if args:
            try:
                res = client.call_tool(upload_tool["name"], args, cancel=cancel, timeout=60)
                token = mma.extract_file_token(res)
                if (found := mma.extract_media_urls(res, "VIDEO" if mime.startswith("video/") else "IMAGE")):
                    url = found[0]
            except McpError:
                pass
    return url, b64, uri, token


def _prepare_inputs(client, tools, service, kind, references, transport, cancel, scope=("", "")):
    """Preserve structured video slots (first/last/references/videos) or image reference lists."""
    upload_tool = mma.select_tool(tools, service, "upload")
    out = {"urls": [], "b64s": [], "uris": [], "tokens": [], "video_inputs": {}, "video_urls": []}

    def add(data, mime):
        u, b, uri, tok = _upload_one(client, tools, service, upload_tool, data, mime, transport, cancel, scope)
        out["urls"].append(u); out["b64s"].append(b); out["uris"].append(uri)
        if tok: out["tokens"].append(tok)
        return u

    if kind == "VIDEO" and isinstance(references, dict):
        vi = {"first": "", "last": "", "references": [], "videos": []}
        for slot in ("first", "last"):
            if references.get(slot):
                vi[slot] = add(*_load_all([references[slot]], transport, cancel=cancel)[0])
        for data, mime in _load_all(list(references.get("references") or ()), transport, cancel=cancel) if references.get("references") else ():
            vi["references"].append(add(data, mime))
        for ref in references.get("videos") or ():
            data, mime = load_video(ref)
            u = _upload_one(client, tools, service, upload_tool, data, mime, transport, cancel, scope)[0]
            vi["videos"].append(u); out["video_urls"].append(u)
        out["video_inputs"] = vi
        return out
    for data, mime in _load_all(list(references or ()), transport, cancel=cancel) if references else ():
        add(data, mime)
    return out


def _tripo_export_glb(client, tools, model_id, cancel):
    exp = client.call_tool("tripo_export_model", {"idempotency_key": str(uuid.uuid4()), "source_model_id": model_id, "format": "glb"}, cancel=cancel, timeout=60)
    eid = mma.extract_export_id(exp)
    if not eid and _tool_named(tools, "tripo_get_model_task") and (etid := mma.extract_task_id(exp)):
        for _ in range(30):
            if cancel.wait(2.0): raise GenerationCancelled(n_("Stopped monitoring the MCP generation"))
            polled = client.call_tool("tripo_get_model_task", {"task_id": etid}, cancel=cancel, timeout=30)
            if (eid := mma.extract_export_id(polled)): break
            if mma.extract_status(polled) in mma.FAIL_STATES:
                raise GenerationError(n_("The MCP generation task failed on {provider}"), provider="Tripo")
    if eid and _tool_named(tools, "tripo_get_model_export"):
        return client.call_tool("tripo_get_model_export", {"export_id": eid}, cancel=cancel, timeout=30)
    return exp


def _resolve_output_payload(client, tools, service, kind, payload, result_tool, tid, endpoint_id, scope, cancel):
    if result_tool is not None and service == "meshy_api" and result_tool.get("name") == "download_model" and tid:
        return client.call_tool("download_model", {"task_id": tid, "format": "glb", "consumer": "dcc:blender"}, cancel=cancel, timeout=60)
    if result_tool is not None and service == "tripo_api" and (mids := mma.extract_model_ids(payload)):
        if result_tool.get("name") == "tripo_export_model":
            return _tripo_export_glb(client, tools, mids[0], cancel)
        return client.call_tool("tripo_get_model_asset", {"model_id": mids[0]}, cancel=cancel, timeout=60)
    if payload.get("images") or payload.get("blobs") or mma.extract_media_urls(payload, kind) or result_tool is None:
        return payload
    if service == "scenario_api" and (aids := mma.extract_asset_ids(payload)):
        dl_args = {"asset_id": aids[0], "format": "png", "response_format": "json"}
        if scope[0]: dl_args["team_id"] = scope[0]
        if scope[1]: dl_args["project_id"] = scope[1]
        return client.call_tool(result_tool["name"], dl_args, cancel=cancel, timeout=60)
    if service == "fal_api" and result_tool.get("name") == "wait_for_jobs" and endpoint_id and tid:
        return client.call_tool("wait_for_jobs", {"jobs": [{"index": 0, "endpoint_id": endpoint_id, "request_id": tid, "read_mode": "result"}]}, cancel=cancel, timeout=60)
    res_args = mma.fit_arguments(result_tool, {"task_id": tid, "creation_id": tid, "endpoint_id": endpoint_id,
                                               "team_id": scope[0], "project_id": scope[1], "response_format": "json"})
    return client.call_tool(result_tool["name"], res_args, cancel=cancel, timeout=60)


def _is_complete_payload(payload, kind):
    state = mma.extract_status(payload)
    if state in mma.ACTIVE_STATES: return False
    if state in mma.DONE_STATES: return True
    # If a task_id was returned with no explicit DONE state, only treat as complete if actual media bytes/URLs exist.
    return bool(payload.get("images") or payload.get("blobs") or mma.extract_media_urls(payload, kind))


def _poll_task(client, tools, service, kind, provider_name, tid, endpoint_id, model, status_tool, result_tool,
               directory, emit, cancel, transport, poll_interval, timeout, *, stage_done=False, scope=("", "")):
    deadline, failures = time.monotonic() + timeout, 0
    while True:
        wait_s = poll_interval if failures == 0 else min(60.0, poll_interval * 2 ** failures)
        if cancel.wait(wait_s):
            if getattr(cancel, "closing", False) and not getattr(cancel, "remote", False):
                raise MonitoringPaused("Monitoring paused while the MCP task continues on the provider")
            raise GenerationCancelled(n_("Stopped monitoring the MCP generation"))
        if time.monotonic() > deadline:
            raise MonitoringPaused("The MCP provider is still working; monitoring paused")
        if (refusal := connection_access.personal_refusal_now(GENAI)) is not None:
            raise GenerationError(str(refusal))
        poll_args = mma.fit_arguments(status_tool, {
            "task_id": tid, "task_ids": [tid], "wait_seconds": 15, "endpoint_id": endpoint_id, "model": model,
            "fal_jobs": [{"index": 0, "endpoint_id": endpoint_id, "request_id": tid}] if endpoint_id else [],
            "team_id": scope[0], "project_id": scope[1], "response_format": "json",
        })
        try:
            polled = client.call_tool(status_tool["name"], poll_args, cancel=cancel, timeout=60)
            failures = 0
        except McpError as error:
            if error.status in (401, 403, 404):
                raise
            failures += 1
            if failures >= MAX_POLL_FAILURES:
                raise MonitoringPaused("Lost contact while polling the MCP task; monitoring paused") from None
            continue
        state = mma.extract_status(polled)
        prog = mma.extract_progress(polled)
        if state in mma.FAIL_STATES:
            raise GenerationError(n_("The MCP generation task failed on {provider}"), provider=provider_name)
        if _is_complete_payload(polled, kind):
            if stage_done:
                return polled
            final = _resolve_output_payload(client, tools, service, kind, polled, result_tool, tid, endpoint_id, scope, cancel)
            return _save_output(kind, final, directory, transport, tid)
        ev = {"status": "generating"}
        if prog is not None:
            ev["progress"] = max(5, min(95, prog))
        emit(ev)


def generate(binding, kind, model, prompt, options, references, directory, emit, cancel,
             transport=request_bytes, *, mcp_transport=None, poll_interval=POLL_SECONDS, timeout=TIMEOUT_SECONDS):
    """Execute ONE confirmed Media Studio generation over an authenticated provider MCP connection."""
    if (refusal := connection_access.personal_refusal_now(GENAI)) is not None: raise GenerationError(str(refusal))
    if model not in binding.model_ids: raise GenerationError(n_("This model is not available on the selected MCP connection"))
    if cancel.is_set(): raise GenerationCancelled(n_("Stopped before anything was sent to the MCP server"))
    spec, service = spec_for(binding.mode), binding.service
    client = McpClient(spec["mcp_url"], spec["mcp_hosts"], binding._tokens, transport=mcp_transport)
    tools = mcp_sessions.cached_tools(binding.connection_id)
    if not tools: client.initialize(); tools = client.list_tools()
    scope = _scenario_scope(client, tools, options) if service == "scenario_api" else ("", "")
    prepared = _prepare_inputs(client, tools, service, kind, references, transport, cancel, scope)
    has_refs = bool(prepared["urls"] or prepared["video_urls"])
    role = mma.role_for(service, kind, model, has_refs)
    tool = mma.select_tool(tools, service, role)
    if tool is None:
        raise GenerationError(
            n_("{provider}'s MCP server did not expose a matching generation tool for this model"),
            provider=spec["name"],
        )
    candidates = mma.build_candidates(service, kind, model, prompt, options, prepared, scope)
    args = mma.fit_arguments(tool, candidates)
    ep_id = candidates.get("endpoint_id", "")

    def on_progress(info):
        prog, total = info.get("progress"), info.get("total")
        pct = int(round(100 * prog / total)) if isinstance(prog, (int, float)) and isinstance(total, (int, float)) and total > 0 else None
        ev = {"status": "generating"}
        if pct is not None:
            ev["progress"] = max(5, min(95, pct))
        emit(ev)

    emit({"status": "submitting"})
    result = client.call_tool(tool["name"], args, on_progress=on_progress, cancel=cancel, timeout=min(300, timeout))
    status_tool = mma.select_tool(tools, service, "status")
    result_tool = mma.select_tool(tools, service, "result")
    needs_meshy_refine = (
        service == "meshy_api" and kind == "3D" and not has_refs
        and not str(model).startswith("meshy-t3") and bool(dict(options or {}).get("texture", True))
        and mma.select_tool(tools, "meshy_api", "refine_3d") is not None
    )
    if _is_complete_payload(result, kind) and not needs_meshy_refine:
        final = _resolve_output_payload(client, tools, service, kind, result, result_tool,
                                        mma.extract_task_id(result), ep_id, scope, cancel)
        return _save_output(kind, final, directory, transport, mma.extract_task_id(result))

    tid = mma.extract_task_id(result)
    if not tid or status_tool is None:
        final = _resolve_output_payload(client, tools, service, kind, result, result_tool, tid, ep_id, scope, cancel)
        return _save_output(kind, final, directory, transport, tid)
    handle_record = {
        "task_id": tid, "mode": binding.mode, "endpoint_id": ep_id, "kind": kind,
        "status_tool": status_tool["name"], "result_tool": result_tool["name"] if result_tool else "",
        "team_id": scope[0], "project_id": scope[1],
    }
    emit({"mcp_task": handle_record, "task_id": tid, "status": "queued", "progress": 5})

    if needs_meshy_refine:
        if not _is_complete_payload(result, kind):
            _poll_task(client, tools, service, kind, spec["name"], tid, ep_id, model, status_tool, result_tool,
                       directory, emit, cancel, transport, poll_interval, timeout, stage_done=True, scope=scope)
        refine_tool = mma.select_tool(tools, "meshy_api", "refine_3d")
        emit({"status": "texturing", "progress": 55})
        r_args = mma.fit_arguments(refine_tool, {
            "submit_request_id": uuid.uuid4().hex, "preview_task_id": tid,
            "texture": True, "enable_pbr": True, "model": model,
        })
        r_res = client.call_tool(refine_tool["name"], r_args, on_progress=on_progress, cancel=cancel, timeout=min(300, timeout))
        if _is_complete_payload(r_res, kind):
            return _save_output(kind, r_res, directory, transport, mma.extract_task_id(r_res) or tid)
        rtid = mma.extract_task_id(r_res)
        if not rtid:
            return _save_output(kind, r_res, directory, transport, tid)
        handle_record = dict(handle_record, task_id=rtid)
        emit({"mcp_task": handle_record, "preview_task_id": tid, "task_id": rtid, "status": "texturing", "progress": 60})
        return _poll_task(client, tools, service, kind, spec["name"], rtid, ep_id, model, status_tool, result_tool,
                          directory, emit, cancel, transport, poll_interval, timeout, scope=scope)

    return _poll_task(client, tools, service, kind, spec["name"], tid, ep_id, model, status_tool, result_tool,
                      directory, emit, cancel, transport, poll_interval, timeout, scope=scope)


def follow(binding, task_record, directory, emit, cancel, transport=request_bytes, *, mcp_transport=None,
           poll_interval=POLL_SECONDS, timeout=TIMEOUT_SECONDS):
    """Resume polling a persisted ``mcp_task`` record without re-submitting."""
    if not isinstance(task_record, dict) or not task_record.get("task_id"):
        raise GenerationError(n_("Saved MCP task record is invalid"))
    spec = spec_for(binding.mode)
    client = McpClient(spec["mcp_url"], spec["mcp_hosts"], binding._tokens, transport=mcp_transport)
    tools = mcp_sessions.cached_tools(binding.connection_id) or (client.initialize(), client.list_tools())[1]
    s_name, r_name = task_record.get("status_tool"), task_record.get("result_tool")
    status_tool = _tool_named(tools, s_name) or mma.select_tool(tools, binding.service, "status")
    result_tool = _tool_named(tools, r_name) or mma.select_tool(tools, binding.service, "result")
    if status_tool is None:
        raise GenerationError(n_("{provider}'s MCP server did not expose a status polling tool"), provider=spec["name"])
    scope = (task_record.get("team_id") or "", task_record.get("project_id") or "")
    if binding.service == "scenario_api" and not (scope[0] and scope[1]):
        scope = _scenario_scope(client, tools)
    return _poll_task(
        client, tools, binding.service, task_record.get("kind") or "IMAGE", spec["name"],
        task_record["task_id"], task_record.get("endpoint_id") or "", "", status_tool, result_tool,
        directory, emit, cancel, transport, poll_interval, timeout, scope=scope,
    )


def list_scenario_models(binding, *, project_id="", mcp_transport=None):
    """List Scenario Studio private LoRA and public image models over Scenario's MCP connection."""
    spec = spec_for(binding.mode)
    client = McpClient(spec["mcp_url"], spec["mcp_hosts"], binding._tokens, transport=mcp_transport)
    tools = mcp_sessions.cached_tools(binding.connection_id)
    if not tools:
        client.initialize()
        tools = client.list_tools()
    tool = mma.select_tool(tools, "scenario_api", "models")
    if tool is None:
        raise GenerationError(n_("Scenario's MCP server did not expose a model-listing tool"))
    tid, pid = _scenario_scope(client, tools, {"project_id": project_id})
    models, seen = [], set()
    queries = ({"privacy": "private"}, {"privacy": "public", "modality": "image"})
    for filt in queries:
        args = mma.fit_arguments(tool, {"team_id": tid, "project_id": pid, "filters": filt, "limit": 40, "response_format": "json"})
        try:
            payload = client.call_tool(tool["name"], args, timeout=30)
        except McpError:
            continue
        for obj in payload.get("json_objects") or ():
            for d in mma.walk_dicts(obj):
                mid = d.get("id") or d.get("modelId") or d.get("model_id")
                name = d.get("name") or d.get("title") or mid
                if (isinstance(mid, str) and mid and mid not in seen
                        and not mid.startswith(("team_", "proj_", "user_"))
                        and ("capabilities" in d or "status" in d or "privacy" in d or "type" in d)):
                    seen.add(mid)
                    models.append({"id": mid, "name": str(name)})
    return models


generate = _grant_guard.entry(generate)
follow = _grant_guard.entry(follow)
