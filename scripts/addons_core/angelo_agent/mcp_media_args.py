# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure schema-driven tool selection, argument projection, and media URL extraction for provider MCPs.

Split from ``mcp_media`` (500-line module cap). Standard library only; no bpy.
"""

from urllib.parse import urlsplit

from . import fal_3d, fal_image, fal_models, scenario_models

ACTIVE_STATES = frozenset({"queued", "pending", "in_progress", "processing", "running", "created", "submitted"})
DONE_STATES = frozenset({"completed", "complete", "succeeded", "success", "done", "ready", "finished"})
FAIL_STATES = frozenset({"failed", "failure", "error", "cancelled", "canceled", "rejected", "expired"})
_SKIP_URL_KEYS = frozenset({
    "status_url", "cancel_url", "response_url", "webhook_url", "callback_url", "logs_url",
    "input_image", "input_url", "source_image", "source_url", "thumbnail", "thumb", "preview",
    "web_url", "weburl", "app_url", "appurl", "thumbnailurl", "previewurl",
})
_MEDIA_EXTS = {
    "IMAGE": frozenset({"png", "jpg", "jpeg", "webp"}),
    "3D": frozenset({"glb"}),
    "VIDEO": frozenset({"mp4", "mov", "webm"}),
}

TOOL_HINTS = {
    ("tripo_api", "text_3d"): ("tripo_text_to_model", "text_to_model", "text_to_3d", "create_text_to_model"),
    ("tripo_api", "image_3d"): ("tripo_image_to_model", "image_to_model", "multiview_to_model", "image_to_3d"),
    ("tripo_api", "status"): ("tripo_get_model_task", "get_task_status", "get_task", "task_status", "check_task"),
    ("tripo_api", "result"): ("tripo_export_model", "tripo_get_model_asset"),
    ("tripo_api", "upload"): ("tripo_create_image_upload_grant", "upload_image", "upload_file", "create_upload"),
    ("meshy_api", "text_3d"): ("text_to_3d_preview", "text_to_3d", "create_text_to_3d"),
    ("meshy_api", "refine_3d"): ("text_to_3d_refine",),
    ("meshy_api", "image_3d"): ("image_to_3d", "create_image_to_3d", "multi_image_to_3d"),
    ("meshy_api", "multi_image_3d"): ("multi_image_to_3d", "image_to_3d"),
    ("meshy_api", "status"): ("meshy_get_task_status", "get_task_status", "get_task"),
    ("meshy_api", "result"): ("download_model",),
    ("meshy_api", "upload"): ("create_upload", "upload_image", "upload_file"),
    ("magnific_api", "precision"): ("images_upscale", "upscale_precision", "precision_upscale", "image_upscaler_precision", "upscale"),
    ("magnific_api", "creative"): ("images_upscale", "upscale_creative", "creative_upscale", "image_upscaler", "upscale"),
    ("magnific_api", "relight"): ("images_relight", "relight", "image_relight"),
    ("magnific_api", "style"): ("images_restyle", "style_transfer", "image_style_transfer"),
    ("magnific_api", "status"): ("creations_wait", "creation_status", "get_upscale_task", "get_image_task", "get_task_status", "get_task"),
    ("magnific_api", "result"): ("creations_get",),
    ("higgsfield_api", "image"): ("generate_image_soul", "generate_image", "text_to_image", "soul"),
    ("higgsfield_api", "happy_wan"): ("happy_wan", "generate_video", "text_to_video", "image_to_video"),
    ("higgsfield_api", "kling"): ("kling_4_5", "kling_video", "kling", "generate_video", "image_to_video", "text_to_video"),
    ("higgsfield_api", "video"): ("generate_video_dop", "generate_video", "image_to_video", "text_to_video"),
    ("higgsfield_api", "motion"): ("motion_transfer", "genjutsu", "generate_video"),
    ("higgsfield_api", "status"): ("get_job_status", "wait_for_job", "higgsfield_wait_for_job", "higgsfield_get_job", "check_status", "get_task_status", "get_status", "get_job"),
    ("kling_api", "text_video"): ("text_to_video", "create_text_to_video", "generate_video", "video_generation", "create_video"),
    ("kling_api", "image_video"): ("image_to_video", "create_image_to_video", "generate_video", "video_generation", "create_video"),
    ("kling_api", "status"): ("get_task", "query_task", "get_task_status", "task_status", "check_task", "get_video_task", "query_video_task"),
    ("kling_api", "result"): ("get_task", "query_task", "get_task_result", "get_video_result"),
    ("kling_api", "upload"): ("upload_image", "upload_file", "create_upload"),
    ("scenario_api", "image"): ("model_run", "generate_image", "text_to_image", "txt2img", "generate"),
    ("scenario_api", "img2img"): ("model_run", "image_to_image", "img2img", "generate_image", "generate"),
    ("scenario_api", "models"): ("models_list", "list_models", "get_models", "models"),
    ("scenario_api", "status"): ("job_get", "jobs_wait", "get_job_status", "get_job", "get_inference", "get_task_status"),
    ("scenario_api", "result"): ("asset_download", "asset_get"),
    ("fal_api", "generate"): ("run_model", "generate", "run", "submit", "queue_submit"),
    ("fal_api", "status"): ("wait_for_jobs", "check_status", "get_status", "queue_status", "status"),
    ("fal_api", "result"): ("wait_for_jobs", "get_result", "queue_result", "result"),
    ("fal_api", "upload"): ("upload_file", "upload_to_cdn", "upload"),
}

_ALIASES = {
    "prompt": ("prompt", "text_prompt"),
    "prompt_text": ("prompt", "text_prompt"),
    "text_prompt": ("prompt",),
    "idempotency_key": ("submit_request_id",),
    "family": ("tripo_family",),
    "pbr": ("tripo_pbr",),
    "quad": ("tripo_quad",),
    "image_key": ("file_token",),
    "negative_prompt": ("negative_prompt",),
    "negativePrompt": ("negative_prompt",),
    "model": ("endpoint_id", "provider_model_id", "model"),
    "model_id": ("endpoint_id", "provider_model_id", "model_id", "model"),
    "modelId": ("provider_model_id", "model_id", "model"),
    "endpoint_id": ("endpoint_id", "model"),
    "endpoint": ("endpoint_id", "model"),
    "model_version": ("provider_model_id", "model"),
    "ai_model": ("provider_model_id", "model"),
    "input": ("input_body",),
    "arguments": ("input_body",),
    "params": ("input_body",),
    "parameters": ("input_body",),
    "mode": ("magnific_mode", "mode"),
    "creationIdentifier": ("creation_id", "task_id", "file_token"),
    "creationIdentifiers": ("task_ids", "task_id"),
    "lightTransferImage": ("second_creation_id", "second_image_b64", "second_image_url"),
    "styleCreationIdentifier": ("second_creation_id", "second_image_b64", "second_image_url"),
    "precisionPreset": ("precision_preset", "precisionPreset"),
    "optimised": ("optimized_for", "optimised"),
    "ultraDetail": ("ultra_detail", "ultraDetail"),
    "timeoutSeconds": ("wait_seconds",),
    "timeout_seconds": ("wait_seconds",),
    "jobs": ("fal_jobs",),
    "team_id": ("team_id",),
    "response_format": ("response_format",),
    "wait": ("wait",),
    "asset_id": ("asset_id",),
    "job_ids": ("task_ids", "task_id"),
    "image": ("image_b64", "image_url", "image_data_uri"),
    "image_url": ("image_url", "image_data_uri"),
    "start_image_url": ("image_url", "image_data_uri"), "first_frame_url": ("image_url", "image_data_uri"),
    "first_frame": ("image_url", "image_b64"), "last_frame": ("last_image_url", "second_image_b64"),
    "tail_image_url": ("last_image_url",), "end_image_url": ("last_image_url",), "last_frame_url": ("last_image_url",),
    "reference_image": ("second_image_b64", "second_image_url"),
    "style_reference_image": ("second_image_b64", "second_image_url"),
    "light_reference_image": ("second_image_b64", "second_image_url"),
    "image_urls": ("image_urls",),
    "reference_images": ("image_urls",),
    "image_base64": ("image_b64",),
    "file_token": ("file_token",),
    "image_token": ("file_token",),
    "image_upload_id": ("file_token",),
    "image_upload_ids": ("file_tokens",),
    "wait_seconds": ("wait_seconds",),
    "format": ("download_format",),
    "consumer": ("consumer",),
    "video_url": ("video_url",),
    "video_urls": ("video_urls",),
    "aspect_ratio": ("aspect_ratio", "aspect"),
    "resolution": ("resolution",),
    "duration": ("duration",),
    "scale_factor": ("scale_factor",),
    "scale": ("scale_str", "scale_factor"),
    "width": ("width",),
    "height": ("height",),
    "polycount": ("polycount",),
    "target_polycount": ("polycount",),
    "face_limit": ("polycount",),
    "topology": ("topology",),
    "texture": ("texture",),
    "should_texture": ("texture",),
    "enable_pbr": ("texture",),
    "texture_model": ("texture_model",),
    "preview_task_id": ("preview_task_id",),
    "seed": ("seed",),
    "guidance": ("guidance",),
    "steps": ("steps",),
    "num_inference_steps": ("steps",),
    "strength": ("strength",),
    "loras": ("loras",),
    "soul_id": ("soul_id",),
    "custom_reference_id": ("soul_id",),
    "project_id": ("project_id",),
    "projectId": ("project_id",),
    "task_id": ("task_id",),
    "job_id": ("task_id",),
    "request_id": ("submit_request_id", "task_id"),
    "id": ("task_id",),
}


def norm(name):
    return "".join(c if c.isalnum() else "_" for c in str(name or "").lower()).strip("_")


def select_tool(tools, service, role):
    """Pick the best matching MCP tool descriptor from ``tools`` for ``(service, role)``."""
    hints = TOOL_HINTS.get((service, role), ())
    by_norm = [(norm(t.get("name", "")), t) for t in (tools or ()) if isinstance(t, dict) and t.get("name")]
    for hint in hints:
        nh = norm(hint)
        for nname, tool in by_norm:
            if nname == nh or nname.endswith("__" + nh) or nname.endswith("_" + nh):
                return tool
    for hint in hints:
        nh = norm(hint)
        for nname, tool in by_norm:
            if nh in nname:
                return tool
    return None


def _coerce(value, schema):
    if not isinstance(schema, dict) or value is None:
        return value
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), None)
    if t == "integer":
        try:
            return int(round(float(value)))
        except (ValueError, TypeError):
            return value
    if t == "number":
        try:
            return float(value)
        except (ValueError, TypeError):
            return value
    if t == "boolean":
        return bool(value)
    if t == "string":
        return str(value)
    if t == "array" and not isinstance(value, list):
        return [value]
    return value


def fit_arguments(tool, values):
    """Project canonical candidate values onto ``tool['inputSchema']['properties']`` (aliases prioritized first)."""
    schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    if not props:
        return {k: v for k, v in values.items() if v not in (None, "", [], {})}
    args = {}
    for prop, prop_schema in props.items():
        # Check explicit priority aliases BEFORE raw prop so provider-native endpoint_id/model_id wins over slugs.
        keys = tuple(_ALIASES.get(prop, ())) + (prop, norm(prop))
        for key in dict.fromkeys(keys):
            val = values.get(key)
            if val not in (None, "", [], {}):
                coerced = _coerce(val, prop_schema)
                enum = prop_schema.get("enum") if isinstance(prop_schema, dict) else None
                if isinstance(enum, list) and coerced not in enum:
                    if prop in {"ai_model", "model"} and "latest" in enum:
                        args[prop] = "latest"
                    break
                args[prop] = coerced
                break
    return args


def walk_dicts(obj):
    if isinstance(obj, dict):
        yield obj
        for val in obj.values():
            yield from walk_dicts(val)
    elif isinstance(obj, list):
        for item in obj:
            yield from walk_dicts(item)


def extract_task_id(payload):
    for obj in payload.get("json_objects") or ():
        for d in walk_dicts(obj):
            for key in ("task_id", "taskId", "job_id", "jobId", "request_id", "requestId", "inference_id",
                        "creationIdentifier", "identifier", "id"):
                val = d.get(key)
                if isinstance(val, str) and 2 <= len(val) <= 200 and not val.startswith("http"):
                    return val
    return ""


def extract_model_ids(payload):
    """Collect Tripo Personal Studio ``model_ids`` from a completed ``tripo_get_model_task`` payload."""
    found = []
    for obj in payload.get("json_objects") or ():
        for d in walk_dicts(obj):
            mids = d.get("model_ids")
            if isinstance(mids, list):
                found.extend(m for m in mids if isinstance(m, str) and m)
            mid = d.get("model_id")
            if isinstance(mid, str) and mid and not mid.startswith("model_"):
                found.append(mid)
    return list(dict.fromkeys(found))


def extract_export_id(payload):
    for obj in payload.get("json_objects") or ():
        for d in walk_dicts(obj):
            eid = d.get("export_id")
            if isinstance(eid, str) and eid:
                return eid
    return ""


def extract_asset_ids(payload):
    """Collect Scenario-style generated ``asset_*`` identifiers from ``assets`` or ``assetIds``."""
    found = []
    for obj in payload.get("json_objects") or ():
        for d in walk_dicts(obj):
            for key in ("asset_ids", "assetIds"):
                vals = d.get(key)
                if isinstance(vals, list):
                    found.extend(v for v in vals if isinstance(v, str) and v)
            assets = d.get("assets")
            if isinstance(assets, list):
                for item in assets:
                    aid = item.get("id") if isinstance(item, dict) else item
                    if isinstance(aid, str) and aid:
                        found.append(aid)
            aid = d.get("asset_id") or d.get("assetId")
            if isinstance(aid, str) and aid:
                found.append(aid)
    return list(dict.fromkeys(found))


def extract_file_token(payload):
    for obj in payload.get("json_objects") or ():
        for d in walk_dicts(obj):
            for key in ("file_token", "image_token", "token"):
                val = d.get(key)
                if isinstance(val, str) and 4 <= len(val) <= 256 and not val.startswith("http"):
                    return val
    return ""


def extract_status(payload):
    for obj in payload.get("json_objects") or ():
        for d in walk_dicts(obj):
            for key in ("status", "state"):
                val = d.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip().lower()
    return ""


def extract_progress(payload):
    for obj in payload.get("json_objects") or ():
        for d in walk_dicts(obj):
            for key in ("progress", "percentage", "percent"):
                val = d.get(key)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    return max(0, min(100, int(round(val * 100 if 0 < val <= 1 else val))))
    return None


def _url_ext(url):
    path = urlsplit(url).path
    return path.rsplit(".", 1)[-1].lower() if "." in path else ""


def extract_media_urls(payload, kind):
    """Collect verified media HTTPS URLs for ``kind`` (excludes control/input/prose URLs)."""
    scored = []
    exts = _MEDIA_EXTS.get(kind, frozenset())

    def add(url, rank):
        if isinstance(url, str) and url.startswith("https://"):
            scored.append((rank, url))

    for obj in payload.get("json_objects") or ():
        for d in walk_dicts(obj):
            for key, val in d.items():
                lk = str(key).lower()
                if lk in _SKIP_URL_KEYS or lk.startswith(("input_", "source_", "thumb", "preview")):
                    continue
                items = val if isinstance(val, list) else [val]
                for item in items:
                    u = item.get("url") if isinstance(item, dict) else item
                    if not (isinstance(u, str) and u.startswith("https://")):
                        continue
                    ext = _url_ext(u)
                    if kind == "3D":
                        if ext == "glb" or lk in {"glb", "pbr_model", "model", "base_model", "mesh_url", "model_url"}:
                            add(u, 0 if ext == "glb" or lk == "glb" else 1)
                    elif kind == "VIDEO":
                        if ext in exts or ("video" in lk and "input" not in lk):
                            add(u, 0 if ext == "mp4" else 1)
                    else:
                        if ext in exts or lk in {"url", "download_url", "downloadurl", "image_url", "result_url",
                                                 "generated", "images", "output", "output_url"}:
                            add(u, 0 if ext in exts else 1)
    # Free-text URLs ONLY as a fallback when no structured media URL was present (avoids thumbnail/preview dupes).
    if not scored:
        for url in payload.get("urls") or ():
            if _url_ext(url) in exts:
                add(url, 2)
    scored.sort(key=lambda item: item[0])
    return list(dict.fromkeys(u for _, u in scored))


def role_for(service, kind, model, has_refs):
    if service == "fal_api":
        return "generate"
    if service == "magnific_api":
        if "precision" in model:
            return "precision"
        if "relight" in model:
            return "relight"
        if "style" in model:
            return "style"
        return "creative"
    if service == "higgsfield_api":
        if kind == "IMAGE": return "image"
        if "happy-wan" in model: return "happy_wan"
        if "kling" in model: return "kling"
        return "motion" if "motion" in model else "video"
    if service == "kling_api":
        return "image_video" if has_refs else "text_video"
    if service == "scenario_api":
        return "img2img" if has_refs else "image"
    if kind == "3D":
        return "image_3d" if has_refs else "text_3d"
    return "image"


def fal_endpoint_and_body(kind, model, prompt, options, video_inputs=None, ref_urls=()):
    if kind == "IMAGE" and model in fal_image.MODELS:
        return fal_image.request(model, prompt, options, list(ref_urls))
    if kind == "3D" and model in fal_3d.MODELS:
        return fal_3d.request(model, options, list(ref_urls), prompt)
    if kind == "VIDEO" and model in fal_models.MODELS:
        vi = dict(video_inputs or {})
        inputs = {
            "first": vi.get("first") or "",
            "last": vi.get("last") or "",
            "references": list(vi.get("references") or ()),
            "videos": list(vi.get("videos") or ()),
        }
        return fal_models.request(model, prompt, options, **inputs)
    return model, {"prompt": prompt, **dict(options or {})}


def build_candidates(service, kind, model, prompt, options, prepared, scope=("", "")):
    """Build canonical provider/tool argument candidates for ``fit_arguments``."""
    opts = dict(options or {})
    urls, b64s, uris, tokens = prepared["urls"], prepared["b64s"], prepared["uris"], prepared["tokens"]
    vi, vurls = prepared["video_inputs"], prepared["video_urls"]
    candidates = {
        **opts, "prompt": prompt, "model": model,
        "aspect_ratio": opts.get("aspect") or opts.get("aspect_ratio"),
        "texture": opts.get("texture", opts.get("textured")),
        "image_url": vi.get("first") or (urls[0] if urls else ""),
        "last_image_url": vi.get("last") or "",
        "second_image_url": urls[1] if len(urls) > 1 else "",
        "second_image_b64": b64s[1] if len(b64s) > 1 else "",
        "image_urls": vi.get("references") or urls,
        "image_b64": b64s[0] if b64s else "",
        "image_data_uri": uris[0] if uris else "",
        "file_token": tokens[0] if tokens else "",
        "file_tokens": list(tokens),
        "creation_id": tokens[0] if tokens else "",
        "second_creation_id": tokens[1] if len(tokens) > 1 else "",
        "video_url": vurls[0] if vurls else "", "video_urls": vurls,
    }
    if service == "tripo_api":
        import uuid
        candidates["submit_request_id"] = uuid.uuid4().hex
        if tokens:
            candidates["image_url"], candidates["image_urls"] = "", []
            candidates.pop("image_id", None)
        m_str = str(model or "")
        if m_str.startswith("P2"):
            candidates["tripo_family"], candidates["provider_model_id"] = "smart_mesh", "Nexus-v2.0-20260801"
        elif m_str.startswith("P1"):
            candidates["tripo_family"], candidates["provider_model_id"] = "smart_mesh", "Nexus-v1.0-20260214"
        else:
            candidates["tripo_family"], candidates["provider_model_id"] = "hd", m_str
        candidates["texture"] = tex = bool(opts.get("texture", opts.get("textured", True)))
        if tex: candidates["tripo_pbr"] = True
        if opts.get("topology") == "quad": candidates["tripo_quad"] = True
    elif service == "meshy_api":
        import uuid
        candidates["submit_request_id"] = uuid.uuid4().hex
        if tokens:
            # Meshy image_to_3d / multi_image_to_3d forbid passing both image_url and image_upload_id.
            candidates["image_url"] = ""
            candidates["image_urls"] = []
        if str(model).startswith("meshy-t3"):
            candidates["topology"] = "quad"
            if opts.get("texture", True):
                candidates["texture_model"] = "meshy-7"
    if service == "magnific_api":
        sf = opts.get("scale_factor")
        if sf is not None:
            candidates["scale_str"] = f"{int(round(float(sf)))}x"
        if "precision" in model:
            candidates["magnific_mode"] = "ultra" if opts.get("ultra_detail") is not None else "ultra-sublime"
        elif "creative" in model:
            candidates["magnific_mode"] = "creative"
        elif "relight" in model and not candidates["second_creation_id"] and not opts.get("lights"):
            candidates["lights"] = [{"azimuth": 45, "elevation": 45, "type": "neutral", "intensity": 6}]
    elif service == "scenario_api":
        tid, pid = scope
        if tid: candidates["team_id"] = tid
        if pid: candidates["project_id"] = pid
        candidates["response_format"] = "json"
        candidates["wait"] = False
        candidates["provider_model_id"] = opts.get("scenario_model_id") or "model_google-gemini-3-1-flash"
        sc_params = {k: v for k, v in {
            "prompt": prompt, "steps": opts.get("steps"), "guidance": opts.get("guidance"),
            "seed": opts.get("seed"), "strength": opts.get("strength"),
        }.items() if v not in (None, "")}
        if tokens:
            sc_params["image"] = tokens[0]
        if not opts.get("width") and opts.get("aspect"):
            dims = scenario_models._DIMENSIONS_1K.get(opts["aspect"])
            if dims:
                scale = 2 if opts.get("resolution") == "2K" else 1
                candidates["width"], candidates["height"] = dims[0] * scale, dims[1] * scale
                sc_params["width"], sc_params["height"] = dims[0] * scale, dims[1] * scale
        candidates["input_body"] = sc_params
    elif service == "fal_api":
        ep, body = fal_endpoint_and_body(kind, model, prompt, opts, video_inputs=vi, ref_urls=urls)
        candidates["endpoint_id"] = ep
        candidates["input_body"] = body
    elif service == "kling_api":
        candidates["provider_model_id"] = model
        k_settings = {k: v for k, v in {"duration": opts.get("duration"), "resolution": opts.get("resolution"),
                                        "aspect_ratio": opts.get("aspect") or opts.get("aspect_ratio")}.items() if v}
        if vi.get("first"):
            k_settings.pop("aspect_ratio", None)
        candidates["settings"] = k_settings
    return candidates
