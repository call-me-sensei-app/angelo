# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless worker lifecycle, post.preview GPU/carry safety, and render thumbnails (NO_NUMPY_OK).

Extracted alongside ``headless_session_batch.py`` so ``worker_host.py`` and ``headless_session_batch.py``
stay comfortably below the 500-line module cap across macOS, Windows, and Linux.
"""

import base64
import copy
import os
from pathlib import Path
import struct
import sys
import zlib

from . import external_direct

MAX_SESSION_JOBS = 64
THUMBNAIL_MAX_SIDE = 512


def append_bounded_images(collected, incoming, budget_bytes):
    """Append image dicts from ``incoming`` to ``collected`` without exceeding ``budget_bytes``."""
    used = sum(len(str(img.get("data") or "")) for img in collected if isinstance(img, dict))
    for img in incoming or ():
        if not isinstance(img, dict):
            continue
        size = len(str(img.get("data") or ""))
        if used + size <= budget_bytes:
            collected.append(img)
            used += size


def prepare_post_preview_for_edit(host, request):
    """Pre-check GPU ONLY when ``post.preview`` draws via OpenGL/Metal/Vulkan (never for RENDERED / attach='none').

    On GPU-less hosts, strips ``post.preview`` instead of refusing the whole edit so scene mutations still
    commit cleanly and only ``post.preview`` reports the GPU refusal. Returns ``(arguments, gpu_error_or_None)``.
    """
    arguments = request.get("arguments")
    if request.get("name") != "angelo_scene_program" or not isinstance(arguments, dict):
        return arguments, None
    post = arguments.get("post")
    if not isinstance(post, dict) or not isinstance(post.get("preview"), dict):
        return arguments, None
    prev = post["preview"]
    attach = str(prev.get("attach") or "small").strip().lower()
    shading = str(prev.get("shading") or "SOLID").strip().upper()
    if attach == "none" or shading == "RENDERED":
        return arguments, None
    try:
        host.gpu(request)
        return arguments, None
    except Exception as exc:  # noqa: BLE001 - commit edit and record preview-only failure.
        clean_args = dict(arguments)
        clean_post = {k: v for k, v in post.items() if k != "preview"}
        if clean_post:
            clean_args["post"] = clean_post
        else:
            clean_args.pop("post", None)
        return clean_args, str(exc)


def finish_post_preview_for_edit(result, references, gpu_error, *, prefer_jpeg=False):
    """Attach a deferred ``post.preview`` GPU refusal or safely carry ``post.preview`` image bytes (never raises)."""
    if not isinstance(result, dict):
        return result
    if gpu_error:
        post_dict = dict(result.get("post") or {"ok": True, "completed": []})
        post_dict.update(ok=False, failed_step="preview", error=f"post.preview skipped (no offscreen GPU): {gpu_error}")
        return dict(result, post=post_dict)
    post = result.get("post")
    if isinstance(post, dict) and isinstance(post.get("preview"), dict) and post["preview"].get("attached"):
        try:
            from .worker_pictures import carry as _carry_pictures
            _carry_pictures(post["preview"], references, prefer_jpeg=prefer_jpeg)
        except Exception as exc:  # noqa: BLE001 - never fail a committed edit on image-carry limits.
            post["preview"] = dict(post["preview"], attached=False, carry_warning=f"Could not inline preview: {exc}")
    return result


def refresh_scene_revision(table, answer, *, pop_if_missing=False):
    """Refresh ``table._observed[scene_handle]`` from a worker answer's ``scene_revision`` after views/renders."""
    scn_h = getattr(table, "scene_handle", None)
    if not scn_h or not isinstance(answer, dict):
        return
    rev = answer.get("scene_revision")
    with table._lock:
        if isinstance(rev, str) and rev:
            table._observed[scn_h] = rev
        elif pop_if_missing:
            table._observed.pop(scn_h, None)


def sanitize_worker_refusal(message):
    """Replace desktop-only ``angelo_execute_python`` suggestions in background-worker refusal messages."""
    text = str(message or "")
    if "angelo_execute_python can edit it" in text:
        return text.replace(
            "angelo_execute_python can edit it",
            "angelo_execute_python is unavailable in headless background workers; inspect dependencies or open in Angelo's window",
        )
    if "angelo_execute_python can edit them" in text:
        return text.replace(
            "angelo_execute_python can edit them",
            "angelo_execute_python is unavailable in headless background workers; inspect dependencies or open in Angelo's window",
        )
    return text


def _encode_png_rgba(rgba):
    """Encode a <=512px RGBA array to PNG, reusing ``view_png.encode_png`` when available."""
    height, width = int(rgba.shape[0]), int(rgba.shape[1])
    is_float = getattr(rgba.dtype, "kind", "") == "f"
    rows = []
    for y in range(height):
        row = rgba[y]
        if is_float:
            pix = bytes(max(0, min(255, int(round(float(c) * 255.0)))) for px in row for c in px[:4])
        else:
            pix = bytes(int(c) & 0xFF for px in row for c in px[:4])
        rows.append(pix)
    try:
        from . import view_png
        return view_png.encode_png(width, height, b"".join(rows))
    except Exception:  # noqa: BLE001
        raw = b"".join(b"\x00" + r for r in rows)
        chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
        ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def build_render_thumbnail(image_path, *, workspace_root=None, max_side=THUMBNAIL_MAX_SIDE):
    """Read confined PNG via ``nofollow`` and return a bounded <=512px inline MCP image dict."""
    from . import post_review_guide, shared_replace
    p = Path(image_path)
    if workspace_root is not None:
        root = Path(workspace_root).resolve()
        if not p.is_absolute():
            p = root / p
        try:
            p.resolve().relative_to(root)
        except ValueError:
            return None
    if p.suffix.lower() != ".png" or os.path.islink(p):
        return None
    try:
        with shared_replace.open_file(p, nofollow=True) as fh:
            raw = fh.read(external_direct.MAX_TOTAL_IMAGE_BYTES + 1)
    except OSError:
        return None
    if not raw or len(raw) > external_direct.MAX_TOTAL_IMAGE_BYTES:
        return None
    size = post_review_guide._png_header_size(raw)
    max_inline = external_direct.MAX_TOTAL_IMAGE_BYTES // 4
    if size is not None and max(size) <= max_side and len(raw) <= max_inline:
        return {"mimeType": "image/png", "data": base64.b64encode(raw).decode("ascii"),
                "width": int(size[0]), "height": int(size[1]), "label": f"render:{p.name}"}
    try:
        rgba = post_review_guide._decode_png_bytes_rgba(raw)
        if rgba is not None:
            small = post_review_guide._downscale_rgba(rgba, max_side)
            png_bytes = _encode_png_rgba(small)
            if len(png_bytes) <= max_inline:
                return {"mimeType": "image/png", "data": base64.b64encode(png_bytes).decode("ascii"),
                        "width": int(small.shape[1]), "height": int(small.shape[0]), "label": f"render:{p.name}"}
    except Exception:  # noqa: BLE001 - fall back to bounded raw PNG if numpy is absent.
        pass
    if size is not None and len(raw) <= max_inline:
        return {"mimeType": "image/png", "data": base64.b64encode(raw).decode("ascii"),
                "width": int(size[0]), "height": int(size[1]), "label": f"render:{p.name}"}
    return None


def register_background_job(session, report, *, attach_thumbnail=False):
    """Assign monotonic ``jN`` job_id and update bounded ``_jobs`` + ``LAST_JOB``; attach confined thumbnail."""
    if not isinstance(report, dict):
        return report
    with session._lock:
        seq = getattr(session, "_job_seq", 0) + 1
        session._job_seq = seq
        jid = f"j{seq}"
        jobs = session.__dict__.setdefault("_jobs", {})
        jobs[jid] = {
            "job_id": jid, "kind": report.get("kind", "RENDER_STILL"),
            "status": report.get("status", "done"), "relative_path": report.get("relative_path"),
        }
        while len(jobs) > MAX_SESSION_JOBS:
            jobs.pop(next(iter(jobs)))
        session._last_job_id = jid
    out = {k: v for k, v in report.items() if k not in ("thumbnail_jpeg_b64", "thumbnail_size")}
    out.update(job_id=jid, last_job=jid)
    rel = report.get("relative_path")
    ws_root = getattr(getattr(session, "target", None), "parent", None)
    thumb_path = (Path(ws_root) / rel) if (ws_root is not None and isinstance(rel, str) and rel) else report.get("output_path")
    if attach_thumbnail:
        jpg_b64 = report.get("thumbnail_jpeg_b64")
        tsize = report.get("thumbnail_size")
        if isinstance(jpg_b64, str) and jpg_b64 and isinstance(tsize, (list, tuple)) and len(tsize) == 2:
            name = Path(thumb_path).name if thumb_path else "render"
            out["images"] = list(out.get("images") or ()) + [{
                "mimeType": "image/jpeg", "data": jpg_b64,
                "width": int(tsize[0]), "height": int(tsize[1]), "label": f"render:{name}",
            }]
            out["thumbnail_size"] = [int(tsize[0]), int(tsize[1])]
        elif thumb_path:
            thumb = build_render_thumbnail(thumb_path, workspace_root=ws_root)
            if thumb is not None:
                out["images"] = list(out.get("images") or ()) + [thumb]
                out["thumbnail_size"] = [thumb["width"], thumb["height"]]
    return out


def normalize_confined_output(workspace_dir, raw_output):
    """If ``raw_output`` is an absolute path strictly inside ``workspace_dir`` (no links/'..'), return its relative POSIX path."""
    if not isinstance(raw_output, str):
        return raw_output
    raw = raw_output.strip()
    if not raw or raw.startswith("//") or raw.startswith("\\\\") or "://" in raw or any(ord(c) < 32 for c in raw):
        return raw_output
    cand = Path(raw)
    if not cand.is_absolute():
        return raw_output
    if any(p in (".", "..") for p in cand.parts):
        return raw_output
    try:
        from . import external_background_paths as bg_paths
        raw_base = Path(workspace_dir)
        bg_paths.check_no_link_ancestors(raw_base, include_leaf=True, label="workspace folder")
        base = raw_base.resolve()
        resolved = cand.resolve(strict=False)
        rel = resolved.relative_to(base)
        if not rel.parts:
            return raw_output
        return rel.as_posix()
    except Exception:  # noqa: BLE001
        return raw_output


def extract_post_render(arguments):
    """Split ``post.render`` out of ``angelo_scene_program`` arguments so it runs cleanly post-save on the host."""
    if not isinstance(arguments, dict):
        return arguments, None
    post = arguments.get("post")
    if not isinstance(post, dict) or "render" not in post:
        return arguments, None
    render_spec = post["render"]
    if not isinstance(render_spec, dict) or not render_spec.get("output"):
        raise ValueError("post.render must be an object with a relative 'output' filename")
    clean_args = copy.deepcopy(arguments)
    clean_post = dict(clean_args["post"])
    clean_post.pop("render", None)
    if clean_post:
        clean_args["post"] = clean_post
    else:
        clean_args.pop("post", None)
    return clean_args, dict(render_spec)


def run_post_render_for_session(session, render_spec):
    """Run ``post.render`` synchronously post-save via ``worker_render.background_session_job_start``."""
    from . import worker_render
    job_args = {"kind": "RENDER_STILL", "output": render_spec["output"]}
    for key in ("resolution", "samples", "format", "frame_start", "minutes", "overwrite"):
        if key in render_spec and render_spec[key] is not None:
            job_args[key] = render_spec[key]
    job_args["attach_thumbnail"] = bool(render_spec.get("attach_thumbnail", True))
    return worker_render.background_session_job_start(session, job_args)


def merge_post_render_result(session, result, render_spec):
    """Run ``post.render`` after a committed program and merge receipt, ``job_id``, and bounded inline thumbnail."""
    r_env = run_post_render_for_session(session, render_spec)
    post_dict = dict(result.get("post") or {"ok": True, "completed": []})
    r_res = r_env.get("result") if isinstance(r_env, dict) else None
    if isinstance(r_env, dict) and r_env.get("code") == "ok" and isinstance(r_res, dict):
        r_imgs = r_res.get("images") if isinstance(r_res.get("images"), list) else []
        post_dict["render"] = {k: v for k, v in r_res.items() if k != "images"}
        post_dict["completed"] = list(post_dict.get("completed") or ()) + ["render"]
        if r_imgs:
            merged_imgs = list(result.get("images") or ())
            append_bounded_images(merged_imgs, r_imgs, int(external_direct.MAX_TOTAL_IMAGE_BYTES * 4 // 3))
            result = dict(result, images=merged_imgs)
        if r_res.get("job_id"):
            result = dict(result, job_id=r_res["job_id"], last_job=r_res["job_id"])
    else:
        post_dict.update(ok=False, failed_step="render", error=(r_env or {}).get("message") or "post.render failed")
    return dict(result, post=post_dict)


def try_reuse_blank_worker(init_client, target_client, target_path):
    """Switch an already-booted blank-staging worker onto ``target_path`` without ``.resolve()`` or bypassed checks."""
    from . import owned_paths, worker_paths, worker_process
    worker = getattr(init_client, "worker", None)
    if worker is None or not init_client.alive():
        return False
    target = Path(target_path)
    try:
        owned_paths.require_writable(target)
        worker_paths.check(target)
    except Exception:  # noqa: BLE001
        return False
    layout = None
    try:
        if isinstance(worker, worker_process.WorkerProcess) or hasattr(worker, "_pool"):
            worker.part = target
            worker.start()
            ready = getattr(worker, "ready", None)
            layout = ready.get("layout") if isinstance(ready, dict) and isinstance(ready.get("layout"), dict) else None
        else:
            ans = worker.request("switch_part", 60.0, part=str(target))
            if not isinstance(ans, dict) or ans.get("error"):
                return False
            layout = ans.get("layout") if isinstance(ans.get("layout"), dict) else None
    except Exception:  # noqa: BLE001 - mock workers or older processes fall back cleanly.
        return False
    with target_client.lock:
        target_client.worker = worker
        target_client.layout = layout
        target_client.revision = int(layout.get("revision") or 0) if layout else 0
    init_client.worker = None
    with init_client._state_lock:
        init_client.closed = True
    return True


def stage_blank_session(session):
    """Initialize a brand-new blank ``.blend`` in a private 0o700 dir, publish exclusively, and reuse the worker."""
    from . import external_background as eb
    from .worker_direct_client import WorkerDirectClient
    stage_dir, staged, stage_dir_id = eb._reserve_stage_dir(session.target.parent)
    init_client = WorkerDirectClient(staged, environ=session.environ, worker_factory=session._worker_factory)
    published, reused = False, False

    def _authorize_blank():
        if session.state_directory is None:
            return
        denied = eb.check_policy(
            session.state_directory, session.client_label, session.environ,
            steering=True, expected_stamp=session._connection_stamp,
        )
        if denied is not None:
            raise eb._PublishDeniedError(denied[0], denied[1])

    try:
        init_client.start()
        if not staged.is_file():
            init_client.save(if_dirty=False)
        if sys.platform == "win32":
            try:
                init_client.worker.request("reset_idle", 15.0)
            except Exception:  # noqa: BLE001
                init_client.stop(save_dirty=False)
        session.created_identity = eb._publish_staged(staged, session.target, authorize=_authorize_blank)
        published = True
        eb._verify_owned_target(session.target, session.created_identity)
        reused = try_reuse_blank_worker(init_client, session.client, session.target)
        if not reused:
            init_client.stop(save_dirty=False)
    finally:
        init_client.stop(save_dirty=False)
        eb._cleanup_stage(None if published else staged, stage_dir, dir_identity=stage_dir_id)
    session._stage_blank = False
    return reused


def resolve_asset_export_modifiers(bpy_mod, fmt, use_sel, params, warnings_out):
    """Apply shape-key-safe modifier policy for ``asset_export`` without silently stripping explicit mirrors."""
    apply_mods = bool(params.get("apply_modifiers", True))
    if fmt not in {"GLTF", "FBX"} or not apply_mods:
        return apply_mods
    from . import worker_export
    sk_fmt = "GLB" if fmt == "GLTF" else "FBX"
    safe_apply, sk_objs, non_arm = worker_export._analyze_export_modifiers_and_shape_keys(
        bpy_mod, sk_fmt, selection_only=use_sel,
    )
    if safe_apply:
        return True
    sk_set = set(sk_objs)
    other_mods = [m for m in non_arm if m.get("object") not in sk_set]
    flag = "export_apply" if fmt == "GLTF" else "use_mesh_modifiers"
    if params.get("apply_modifiers") is True and other_mods:
        if warnings_out is not None:
            warnings_out.append({
                "code": "SHAPE_KEYS_AFFECTED_BY_EXPLICIT_APPLY_MODIFIERS",
                "message": (f"apply_modifiers=True kept for {', '.join(m['object'] for m in other_mods[:8])}; "
                            f"shape keys on {', '.join(sk_objs[:8])} may be baked/dropped by {fmt}."),
            })
        return True
    worker_export._append_shape_key_warning(False, sk_objs, non_arm, flag, warnings_out)
    return False


def attach_glb_readback(receipt, safe_path, fmt, exported_list):
    """Attach bounded structural GLB readback (same engine as ``worker_export``) to ``asset_export`` receipts."""
    if fmt != "GLTF" or safe_path.suffix.lower() != ".glb":
        return
    from . import worker_export
    sk_count = sum(
        1 for o in exported_list
        if getattr(o, "type", "") == "MESH" and getattr(getattr(o, "data", None), "shape_keys", None) is not None
        and len(getattr(o.data.shape_keys, "key_blocks", ())) > 1
    )
    _mode, verdict, _ok, rb = worker_export._verify_raw_export(safe_path, "GLB", expected_shape_keys=sk_count)
    if isinstance(rb, dict):
        receipt["readback"] = rb
        receipt["readback_verdict"] = verdict
        for key in ("warning", "error"):
            if rb.get(key):
                receipt.setdefault("warnings", []).append(rb[key])


def hydratable_omission(missing):
    """True when an unobserved handle was omitted only by a listing or cooperative post-commit budget."""
    if missing is None:
        return True
    from .binding_refusals import listing_only
    return listing_only(missing) or (
        isinstance(missing, dict) and missing.get("reason") == "BUDGET"
        and missing.get("detail") == "cooperative_post_commit_budget"
    )


def hydrate_long_handles(client, candidates):
    """Fetch exact object_revision for up to 64 unobserved/budget-omitted handles via direct OBJECT queries."""
    table, worker = getattr(client, "table", None), getattr(client, "worker", None)
    if table is None or worker is None or not candidates or len(candidates) > 64:
        return False
    hydrated = False
    for start in range(0, len(candidates), 16):
        queries = [{"kind": "OBJECT", "target": lh} for lh in candidates[start:start + 16]]
        try:
            answer = worker.request("execute", 30.0, session=client.session_id,
                                    name="angelo_query", arguments={"queries": queries}, direct=True)
            res = answer.get("result") if isinstance(answer, dict) else None
            if not isinstance(res, dict):
                continue
            rows = list(res.get("observed_objects") or ())
            if not rows:
                for item in (res.get("results") or ()):
                    data = item.get("data") if isinstance(item, dict) else None
                    if isinstance(data, dict) and isinstance(data.get("object_revision"), str):
                        h = data.get("handle") or data.get("object")
                        if isinstance(h, str):
                            rows.append({"handle": h, "object_revision": data["object_revision"]})
            if rows:
                obs = {"objects": rows}
                table.compact(obs)
                table.observe(obs, latest=False)
                if any(table.observed(r.get("handle") or r.get("object")) for r in rows if isinstance(r, dict)):
                    hydrated = True
        except Exception:  # noqa: BLE001
            continue
    return hydrated


def _refresh_inferred_scene_setting(client, explicit_args, program_args):
    """Refresh auto-inferred scene_settings revision on exclusive headless workers (preserves explicit CAS)."""
    table, worker = getattr(client, "table", None), getattr(client, "worker", None)
    if table is None or worker is None or not isinstance(program_args, dict): return False
    scn_h = getattr(table, "scene_handle", None)
    if isinstance(explicit_args, dict):
        for sk in ("read_set", "write_set"):
            if any(isinstance(e, dict) and e.get("handle") in (scn_h, "o1") for e in explicit_args.get(sk) or ()):
                return False
    try:
        ans = worker.request("execute", 30.0, session=client.session_id, name="angelo_query", arguments={"queries": [{"kind": "SETTINGS"}]}, direct=True)
        res = ans.get("result") if isinstance(ans, dict) else None
        if not isinstance(res, dict): return False
        from . import query_tool_ops
        sc = (query_tool_ops.observed_for_table(res).get("scene_settings") or {})
        h, rev = sc.get("handle"), sc.get("revision")
        if not (isinstance(h, str) and isinstance(rev, str) and rev): return False
        table.scene_handle = h
        table.observe({"objects": [{"handle": h, "object_revision": rev}]}, latest=False)
        for sk in ("read_set", "write_set"):
            for e in program_args.get(sk) or ():
                if isinstance(e, dict) and e.get("handle") == h: e["revision"] = rev
        return True
    except Exception: return False  # noqa: BLE001


def retry_precondition_if_hydrated(client, tool, err, *, explicit_args=None, program_args=None):
    """Auto-hydrate undeclared handles or auto-inferred headless scene_settings revisions on precondition miss."""
    from . import identifiers
    table = getattr(client, "table", None)
    if table is None or tool != "angelo_scene_program" or not isinstance(err, dict): return False
    if err.get("error_code") == "STALE_SETTING":
        return _refresh_inferred_scene_setting(client, explicit_args, program_args)
    if "has no revision in your latest observation" not in str(err.get("error") or ""): return False
    raw_handles = (err.get("refusal_details") or {}).get("handles") if isinstance(err.get("refusal_details"), dict) else None
    candidates = []
    for raw in raw_handles if isinstance(raw_handles, list) else ():
        if not isinstance(raw, str): continue
        lh = table.known_handle(raw) if identifiers.SHORT_HANDLE.fullmatch(raw) else (raw if identifiers.LONG_HANDLE.fullmatch(raw) else None)
        if lh and table.observed(lh) is None and hydratable_omission(table._missing.get(lh)) and lh not in candidates:
            candidates.append(lh)
    return hydrate_long_handles(client, candidates)
