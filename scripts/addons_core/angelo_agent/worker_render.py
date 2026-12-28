# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded synchronous still rendering for ``mode='background'`` workers (macOS, Windows, Linux; NO_NUMPY_OK).

Host side (``background_session_job_start``): validates via ``job_spec.validate_job``, rejects ``minutes > 30``,
lexically confines ``output`` before any syscall, and closes the session on timeout.
Worker side (``render_still_in_worker``): runs full render admission, renders in private worker staging (zero
workspace residue on refusal/timeout), publishes exclusively via ``shared_replace.publish_new(..., told=False)``,
and restores settings via ``job_settings.Overrides``.
"""

from pathlib import Path
import errno, os, re, shutil, time, uuid  # noqa: E401

from . import (external_background_paths as bg_paths, external_cli_protocol as protocol,
               external_requests, job_spec, shared_replace, worker_export)
from .routing import TOOLSET_VERSION

DEFAULT_STILL_MINUTES, MAX_STILL_MINUTES = 10.0, 30.0
MAX_STILL_TIMEOUT_SECONDS = MAX_STILL_MINUTES * 60.0
_FORMAT_EXTS = {"PNG": (".png",), "JPEG": (".jpg", ".jpeg"), "OPEN_EXR": (".exr",)}
_BLEND_BACKUP_RE = re.compile(r"\.blend\d*$", re.IGNORECASE)
_ALLOWED_SCENE_EXTS = frozenset(job_spec.IMAGE_EXTENSIONS)


def _validate_relative_render_output(output, fmt):
    """Lexically validate a workspace-relative render output path BEFORE any filesystem syscall."""
    if not isinstance(output, str) or not output.strip():
        raise ValueError("output must be a non-empty workspace-relative path")
    raw = output.strip()
    if "\x00" in raw or any(ord(c) < 32 for c in raw):
        raise ValueError("output contains control characters")
    if raw.startswith("//"):
        raw = raw[2:]
    if raw.startswith(("/", "\\")) or "://" in raw:
        raise ValueError("output must be a relative path inside the workspace (no absolute or UNC paths)")
    cleaned = raw.replace("\\", "/")
    if ":" in cleaned:
        raise ValueError("output must not contain ':' (drive prefixes or NTFS alternate data streams)")
    if "#" in cleaned or "{" in cleaned or "}" in cleaned:
        raise ValueError("output must not contain '#' or '{...}' Blender path template characters")
    parts = [p for p in cleaned.split("/") if p]
    if not parts or any(p in (".", "..") or p.startswith(".") for p in parts):
        raise ValueError("output must be a clean relative path without '..', '.' or hidden dotfile segments")
    for part in parts:
        worker_export._check_windows_segment(part, label="output")
    last = parts[-1]
    if _BLEND_BACKUP_RE.search(last):
        raise ValueError("Render output may not target .blend files")
    norm_fmt = str(fmt or "PNG").upper()
    if norm_fmt in _FORMAT_EXTS:
        allowed = _FORMAT_EXTS[norm_fmt]
        lower = last.lower()
        if not any(lower.endswith(ext) for ext in allowed):
            if "." in last:
                raise ValueError(f"A {norm_fmt} still output must end with {' or '.join(allowed)}")
            parts[-1] = last + allowed[0]
    elif norm_fmt == "SCENE":
        if "." in last:
            ext = "." + last.rsplit(".", 1)[1].lower()
            if ext not in _ALLOWED_SCENE_EXTS:
                raise ValueError(f"SCENE render output extension {ext!r} is not a supported image format")
    else:
        raise ValueError(f"Unsupported still render format: {norm_fmt!r}")
    return "/".join(parts), norm_fmt


def prepare_background_render_output(workspace_dir, output, fmt="PNG", *,
                                     state_directory=None, environ=None):
    """Lexically validate and confine a background ``RENDER_STILL`` relative output path inside ``workspace_dir``."""
    from .headless_worker_helpers import normalize_confined_output
    rel_clean, norm_fmt = _validate_relative_render_output(normalize_confined_output(workspace_dir, output), fmt)
    raw_base = Path(workspace_dir)
    bg_paths.check_no_link_ancestors(raw_base, include_leaf=True, label="render folder")
    base = raw_base.resolve()
    if bg_paths._is_private_path(base, state_directory=state_directory, environ=environ):
        raise ValueError("Render folder cannot be inside Angelo's private state folder")
    target = worker_export._check_lexical_no_links(base, rel_clean)
    if not bg_paths._within(target.resolve(strict=False), base):
        raise ValueError(f"Render output escapes workspace directory: {output!r}")
    if bg_paths._is_private_path(target, state_directory=state_directory, environ=environ):
        raise ValueError("Render output path may not write inside Angelo's private state folder")
    if target.exists() and target.is_dir():
        raise ValueError(f"Render output must be a file path, not a directory: {output!r}")
    return rel_clean, norm_fmt


def _next_free_path(path):
    if not os.path.lexists(path): return path
    stem, suffix, parent = path.stem, path.suffix, path.parent
    for idx in range(1, 10000):
        candidate = parent / f"{stem}_{idx}{suffix}"
        if not os.path.lexists(candidate): return candidate
    raise ValueError(f"Could not find a free render output filename next to {path.name!r}")


def _decircularize_refusal(text):
    """Ensure refusals inside background ``RENDER_STILL`` never circularly suggest calling ``angelo_job_start``."""
    msg = str(text or "")
    if "angelo_job_start" in msg:
        return (
            "This scene uses compositor File Output nodes, sequencer strips, add-on render handlers, or scripted "
            "drivers that cannot run unattended in a background RENDER_STILL; open the file in Angelo's window "
            "or a hidden session for interactive render approval."
        )
    return msg


def background_session_job_start(session, arguments):
    """Run ``angelo_job_start`` inside an MCP ``mode='background'`` session (synchronous ``RENDER_STILL``)."""
    from . import external_background as eb
    from . import worker_process
    roots = eb._projection_roots(session.state_directory, session.environ)

    if not isinstance(arguments, dict):
        return protocol.envelope("invalid", "angelo_job_start arguments must be an object",
                                 toolset_version=TOOLSET_VERSION)
    req_args = dict(arguments)
    attach_thumb = bool(req_args.pop("attach_thumbnail", False))
    overwrite_req = req_args.pop("overwrite", None)
    if overwrite_req is not None and not isinstance(overwrite_req, bool):
        return protocol.envelope("invalid", "overwrite must be a boolean", toolset_version=TOOLSET_VERSION)
    try:
        validated = job_spec.validate_job("angelo_job_start", req_args)
    except job_spec.JobRequestError as error:
        msg = eb._project_text(str(error), roots)
        return protocol.envelope("invalid", msg, toolset_version=TOOLSET_VERSION,
                                 result={"tool": "angelo_job_start", "error": msg, "error_code": error.code})
    kind = validated["kind"]
    if kind != "RENDER_STILL":
        return protocol.envelope(
            "refused",
            (f"In zero-UI mode='background', angelo_job_start supports kind='RENDER_STILL' synchronously "
             f"(requested {kind}). For animations, bakes, or other async jobs, open in mode='hidden' or Angelo's window."),
            toolset_version=TOOLSET_VERSION,
            result={"tool": "angelo_job_start", "kind": kind, "supported_in_background": ["RENDER_STILL"],
                    "scene_changed": False},
        )
    req_minutes = float(validated["minutes"]) if "minutes" in arguments else DEFAULT_STILL_MINUTES
    if req_minutes > MAX_STILL_MINUTES:
        msg = (f"In mode='background', RENDER_STILL minutes must be at most {int(MAX_STILL_MINUTES)} "
               "(open the file in Angelo's window or mode='hidden' for longer asynchronous renders)")
        return protocol.envelope("invalid", msg, toolset_version=TOOLSET_VERSION,
                                 result={"tool": "angelo_job_start", "error": msg, "error_code": "VALIDATION",
                                         "scene_changed": False})
    try:
        rel_out, fmt = prepare_background_render_output(
            session.target.parent,
            validated["output"],
            validated.get("format", "PNG"),
            state_directory=session.state_directory,
            environ=session.environ,
        )
    except ValueError as error:
        return protocol.envelope("invalid", eb._project_text(str(error), roots), toolset_version=TOOLSET_VERSION)

    budget_seconds = max(5.0, req_minutes * 60.0)
    timeout = budget_seconds + 45.0
    with session._lock:
        rendered_outputs = session.__dict__.setdefault("_rendered_outputs", set())
        allow_overwrite = (rel_out in rendered_outputs) if overwrite_req is None else bool(overwrite_req)
    try:
        report = session.client.render_still(
            rel_out, resolution=validated.get("resolution"), samples=validated.get("samples"),
            fmt=fmt, frame_start=validated.get("frame_start"),
            budget_seconds=budget_seconds, timeout=timeout, overwrite=allow_overwrite, attach_thumbnail=attach_thumb,
        )
    except worker_process.WorkerUnavailable as error:
        timed_out = bool(getattr(error, "timed_out", False))
        if timed_out:
            # Close the session/worker cleanly so a timed-out render never publishes later or leaves a zombie session.
            try:
                session.close(save_on_close=False)
            except Exception:  # noqa: BLE001
                try:
                    session.client.stop(save_dirty=False)
                except Exception:  # noqa: BLE001
                    pass
        suffix = " (background session closed; reopen with angelo_open_file to continue)" if timed_out else ""
        msg = eb._project_text(f"Background still render failed: {error}{suffix}", roots)
        return protocol.envelope("unavailable", msg, toolset_version=TOOLSET_VERSION,
                                 result={"tool": "angelo_job_start", "kind": "RENDER_STILL",
                                         "error": msg, "timed_out": timed_out, "session_closed": timed_out,
                                         "scene_changed": False})
    except Exception as error:  # noqa: BLE001
        err_code = getattr(error, "code", None)
        cli_code = "invalid" if err_code == "VALIDATION" else ("refused" if err_code == "UNSUPPORTED" else "tool_failed")
        msg = eb._project_text(f"Background still render failed: {error}", roots)
        return protocol.envelope(cli_code, msg, toolset_version=TOOLSET_VERSION,
                                 result={"tool": "angelo_job_start", "kind": "RENDER_STILL",
                                         "error": msg, **({"error_code": err_code} if err_code else {}),
                                         "scene_changed": False})
    finally:
        session._touch_used()

    if isinstance(report, dict) and report.get("output_path"):
        try:
            rel = Path(report["output_path"]).resolve().relative_to(session.target.parent.resolve()).as_posix()
            report = dict(report, relative_path=rel)
            with session._lock:
                session.__dict__.setdefault("_rendered_outputs", set()).add(rel)
        except (OSError, ValueError):
            pass
    from . import headless_session_batch
    report = headless_session_batch.register_background_job(session, report, attach_thumbnail=attach_thumb)
    projected = external_requests.project(report, roots) if report is not None else None
    shown_out = (projected or {}).get("relative_path") or (projected or {}).get("output_path") or rel_out
    return protocol.envelope("ok", eb._project_text(f"Rendered {fmt} still to {shown_out}", roots),
                             toolset_version=TOOLSET_VERSION, result=projected)


def _format_settings(scene, fmt):
    """ImageFormatSettings overrides for PNG/JPEG/OPEN_EXR, or {} for SCENE (keeps scene's own format)."""
    if fmt == "SCENE":
        return {}
    values = {"render.image_settings.media_type": "IMAGE"} if hasattr(scene.render.image_settings, "media_type") else {}
    if fmt == "PNG":
        values.update({"render.image_settings.file_format": "PNG",
                       "render.image_settings.color_mode": "RGBA", "render.image_settings.color_depth": "8"})
    elif fmt == "JPEG":
        values.update({"render.image_settings.file_format": "JPEG", "render.image_settings.color_mode": "RGB"})
    elif fmt == "OPEN_EXR":
        values.update({"render.image_settings.file_format": "OPEN_EXR", "render.image_settings.color_mode": "RGBA"})
    return values


def _image_dimensions(path):
    """Read PNG dimensions using a bounded 24-byte shared read (Windows-safe); returns (w, h) or (None, None)."""
    try:
        with shared_replace.open_file(path, nofollow=True) as fh:
            head = fh.read(24)
        if len(head) == 24 and head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
            import struct
            return struct.unpack(">II", head[16:24])
    except OSError:
        pass
    return None, None


def _ensure_confined_dirs(base, rel_parent):
    """Create parent subdirectories step-by-step while rejecting any symlink/junction component (no TOCTOU)."""
    cur = base
    for part in Path(rel_parent).parts:
        if part in ("", "."): continue
        cur = cur / part
        if os.path.lexists(cur):
            if worker_export._is_link(cur) or not cur.is_dir():
                raise ValueError(f"Render output directory component is invalid or a link: {part!r}")
        else:
            cur.mkdir(exist_ok=False)
            if worker_export._is_link(cur):
                raise ValueError(f"Render output directory became a link: {part!r}")
    return cur


def _publish_staged_still(staged_path, out_path, *, overwrite=False):
    """Atomically publish ``staged_path`` to ``out_path`` (exclusive by default; atomic replace when ``overwrite``)."""
    from . import owned_paths
    if worker_export._is_link(out_path) or (out_path.exists() and out_path.is_dir()):
        raise ValueError(f"Render output must be a regular file path: {out_path.name}")
    pub = shared_replace.replace if overwrite else shared_replace.publish_new
    vouched, sibling = [], None
    try:
        owned_paths.vouch(out_path, persist=False)
        vouched.append(out_path)
        try:
            pub(staged_path, out_path, told=False)
            return
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
        sibling = out_path.parent / f".angelo_pub_{uuid.uuid4().hex[:12]}{out_path.suffix}"
        fd = os.open(sibling, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            owned_paths.vouch(sibling, persist=False)
            vouched.append(sibling)
            with shared_replace.open_file(staged_path, nofollow=True) as src, os.fdopen(fd, "wb") as dst:
                fd = -1
                shutil.copyfileobj(src, dst)
        finally:
            if fd >= 0:
                os.close(fd)
        pub(sibling, out_path, told=False)
        sibling = None
    finally:
        if sibling is not None and (sibling.exists() or worker_export._is_link(sibling)):
            try: sibling.unlink()
            except OSError: pass
        for vp in vouched:
            try: owned_paths.unvouch(vp, transient_only=True)
            except Exception: pass  # noqa: BLE001


def render_still_in_worker(host, request):
    """Execute one synchronous bounded still render inside a ``--background`` worker and publish exclusively."""
    bpy = host.bpy
    window = host.ui.main_window()
    scene = window.scene
    if scene.camera is None:
        raise job_spec.JobRequestError("The scene has no active camera to render from", code="VALIDATION")

    from . import job_render_samples, job_render_scene, owned_paths, render_device, render_device_session, render_extensions, render_reach
    from .job_runners import SAMPLES as SAMPLE_PATHS
    from .job_settings import DisplayNone, Overrides
    from .view_render_restore import ResultSlot, written_keys
    from .view_render_runner import OTHER_WRITES

    part_path = Path(host.part).resolve()
    part_dir = part_path.parent
    bg_paths.check_no_link_ancestors(part_dir, include_leaf=True, label="render folder")

    raw_rel = request.get("relative_output") or request.get("output_path")
    fmt_req = str(request.get("format") or "PNG").upper()
    rel_clean, fmt = _validate_relative_render_output(raw_rel, fmt_req)

    # Full render admission BEFORE touching the user's workspace (no empty folders or dotfiles on refusal!).
    render_extensions.refuse_headless(scene)
    if scene.render.use_multiview:
        raise job_spec.JobRequestError(
            "Stereoscopy writes several images per frame; turn it off for a background render", code="UNSUPPORTED",
        )
    try:
        render_reach.admit_look(scene)
    except job_spec.JobRequestError as exc:
        raise job_spec.JobRequestError(_decircularize_refusal(exc), code=exc.code) from None

    scene_ext = None
    if fmt == "SCENE":
        file_fmt, scene_ext = job_render_scene.scene_format(scene)
        aliases = {".tif": (".tif", ".tiff"), ".jpg": (".jpg", ".jpeg")}.get(scene_ext, (scene_ext,))
        if not rel_clean.lower().endswith(aliases):
            if "." in rel_clean.rsplit("/", 1)[-1]:
                raise job_spec.JobRequestError(
                    f"The scene writes {file_fmt} files; name the output with {scene_ext}", code="VALIDATION",
                )
            rel_clean += scene_ext

    engine = scene.render.engine
    resolution = request.get("resolution")
    samples = request.get("samples")
    frame_start = request.get("frame_start")
    budget_seconds = float(request.get("budget_seconds") or (DEFAULT_STILL_MINUTES * 60.0))

    if samples is not None and engine not in SAMPLE_PATHS:
        raise job_spec.JobRequestError(
            f"The {engine} engine has no sample count; leave samples out", code="VALIDATION",
        )
    eff_w, eff_h = (
        (int(resolution[0]), int(resolution[1])) if isinstance(resolution, (list, tuple)) and len(resolution) == 2
        else (max(1, scene.render.resolution_x * scene.render.resolution_percentage // 100),
              max(1, scene.render.resolution_y * scene.render.resolution_percentage // 100))
    )
    job_spec.check_resolution(eff_w, eff_h, "the request" if resolution is not None else "the scene")
    eff_samples = int(samples) if samples is not None else int(job_render_samples.scene_samples(window) or 1)
    if engine in SAMPLE_PATHS:
        job_spec.check_samples(eff_samples, "the request" if samples is not None else "the scene")
    job_spec.check_work({"kind": "RENDER_STILL"}, eff_w, eff_h, eff_samples, 1)

    target_rel = Path(rel_clean)
    # Check lexical confinement on existing prefixes BEFORE touching disk or creating subdirectories.
    preview_target = worker_export._check_lexical_no_links(part_dir, rel_clean)
    if not bg_paths._within(preview_target.resolve(strict=False), part_dir):
        raise ValueError("Render output path escapes the worker's document folder")
    if worker_export._same_file_or_path(preview_target, part_path):
        raise ValueError("Render output path must not target the open working .blend file")

    if engine != "CYCLES":
        host.gpu(request)

    suffix = target_rel.suffix or scene_ext or (_FORMAT_EXTS.get(fmt, (".png",))[0])
    stage_root = Path(host.ui.state_directory()).resolve() / "_bg_render_stage"
    stage_root.mkdir(parents=True, exist_ok=True)
    tmp_path = stage_root / f"still_{uuid.uuid4().hex[:12]}{suffix}"

    values = {
        "render.filepath": job_render_scene.escape(tmp_path),
        "render.use_file_extension": False,
    }
    if isinstance(resolution, (list, tuple)) and len(resolution) == 2:
        values["render.resolution_x"] = int(resolution[0])
        values["render.resolution_y"] = int(resolution[1])
        values["render.resolution_percentage"] = 100
    if samples is not None and engine in SAMPLE_PATHS:
        values[SAMPLE_PATHS[engine]] = int(samples)
        values.update(job_render_samples.settings(window, int(samples), look=False))
    if engine == "CYCLES" and hasattr(getattr(scene, "cycles", None), "time_limit"):
        values["cycles.time_limit"] = max(1.0, min(MAX_STILL_TIMEOUT_SECONDS, budget_seconds))
    values.update(_format_settings(scene, fmt))
    if fmt != "SCENE" and hasattr(scene.render.image_settings, "use_preview"):
        values["render.image_settings.use_preview"] = False
    for attr in ("use_render_cache", "use_auto_generate_texture_cache"):
        if hasattr(scene.render, attr):
            values["render." + attr] = False
    comp_tree = getattr(scene, "compositing_node_group", None) or (getattr(scene, "node_tree", None) if getattr(scene, "use_nodes", False) else None)
    if getattr(scene.render, "use_compositing", False) and (comp_tree is None or not len(getattr(comp_tree, "nodes", ()))):
        values["render.use_compositing"] = False
    seq_ed = getattr(scene, "sequence_editor", None)
    if getattr(scene.render, "use_sequencer", False) and (seq_ed is None or not len(getattr(seq_ed, "strips_all", ()))):
        values["render.use_sequencer"] = False

    written = written_keys(scene, values) | OTHER_WRITES
    try:
        render_extensions.refuse_look(scene, "AUTO_BOUNDED", written)
    except job_spec.JobRequestError as exc:
        raise job_spec.JobRequestError(_decircularize_refusal(exc), code=exc.code) from None

    facts = {"engine": engine}
    cycles_mark = render_device_session.count() if engine == "CYCLES" else None

    from . import view_render_runner as _vrr
    prev_frame, overrides, slot = scene.frame_current, Overrides(scene, f"bg-still-{uuid.uuid4().hex[:8]}"), ResultSlot()
    started, unrestored, vouched_tmp, h_armed, p_armed, render_ok = time.monotonic(), [], False, False, False, False
    try:
        owned_paths.vouch(tmp_path, persist=False)
        vouched_tmp = True
        overrides.apply(values, also_record=job_render_scene.FORMAT_DEPENDENTS)
        slot.enter()
        if frame_start is not None and int(frame_start) != prev_frame:
            scene.frame_set(int(frame_start))
        if engine == "CYCLES":
            if not request.get("_skip_prewarm"):
                from . import cycles_batch_render as _cbr
                _cbr.prewarm_cycles_gpu(bpy)
            h_armed, p_armed = _vrr.arm_cycles_fast_session(scene)
        with DisplayNone(), owned_paths.angelo_writes(str(stage_root)), \
                bpy.context.temp_override(window=window):
            result = bpy.ops.render.render("EXEC_DEFAULT", write_still=True, use_viewport=False)
        if "FINISHED" not in set(result):
            raise RuntimeError("Blender did not finish the still render")
        if not tmp_path.is_file() or tmp_path.stat().st_size == 0:
            raise RuntimeError("Blender finished rendering without writing an output image")
        render_ok = True
        # Create confined destination folders and choose free sibling ONLY after render succeeded!
        parent_dir = _ensure_confined_dirs(part_dir, target_rel.parent)
        bg_paths.check_no_link_ancestors(parent_dir, include_leaf=True, label="render folder")
        raw_out = parent_dir / target_rel.name
        if worker_export._is_link(raw_out):
            raise ValueError("Render output path must not be a symbolic link")
        if not bg_paths._within(raw_out.resolve(strict=False), part_dir):
            raise ValueError("Render output path escapes the worker's document folder")
        if worker_export._same_file_or_path(raw_out, part_path):
            raise ValueError("Render output path must not target the open working .blend file")
        out_path = raw_out if request.get("overwrite") else _next_free_path(raw_out)
        _publish_staged_still(tmp_path, out_path, overwrite=bool(request.get("overwrite")))
        if engine == "CYCLES":
            used = render_device_session.used_since(cycles_mark, getattr(scene, "session_uid", None))
            if used and isinstance(used[0], dict) and used[0].get("device"):
                facts["device"] = used[0]["device"]
            else:
                render_device.describe(scene, facts)
    finally:
        if frame_start is not None and scene.frame_current != prev_frame:
            try: scene.frame_set(prev_frame)
            except Exception: pass  # noqa: BLE001
        try:
            unrestored = overrides.restore() or []
        finally:
            slot.leave()
            if h_armed or p_armed:
                _vrr.disarm_cycles_fast_session(scene, h_armed, p_armed, succeeded=render_ok)
            if tmp_path.exists() or worker_export._is_link(tmp_path):
                try: tmp_path.unlink()
                except OSError: pass
            if vouched_tmp:
                try: owned_paths.unvouch(tmp_path, transient_only=True)
                except Exception: pass  # noqa: BLE001

    elapsed = round(time.monotonic() - started, 3)
    png_w, png_h = _image_dimensions(out_path)
    width, height = (png_w, png_h) if (png_w and png_h) else (eff_w, eff_h)
    report = {
        "ok": True, "status": "done", "kind": "RENDER_STILL", "output_path": str(out_path), "format": fmt,
        "width": int(width), "height": int(height), "bytes": int(out_path.stat().st_size), "engine": engine,
        "frame": int(frame_start) if frame_start is not None else int(prev_frame),
        "seconds": elapsed, "scene_changed": bool(unrestored),
    }
    if engine in SAMPLE_PATHS: report["samples"] = eff_samples
    if engine == "CYCLES" and elapsed >= budget_seconds * 0.98: report["time_limited"] = True
    if facts.get("device"): report["device"] = facts["device"]
    if unrestored: report["unrestored"] = unrestored[:8]
    if request.get("attach_thumbnail") and out_path.suffix.lower() in (".png", ".jpg", ".jpeg"):
        import base64
        from . import worker_pictures
        jpg_bytes, tw, th = worker_pictures.encode_jpeg_bytes(out_path, max_side=512, quality=85)
        if jpg_bytes is not None:
            report.update(thumbnail_jpeg_b64=base64.b64encode(jpg_bytes).decode("ascii"), thumbnail_size=[int(tw), int(th)])
    return report

def handle_worker_render_still(host, request):
    """WorkerHost wrapper for ``op == 'render_still'`` propagating GPU verdict and post-render scene revision."""
    out = {"render": render_still_in_worker(host, request)}
    if (verdict := getattr(host, "gpu_verdict", None)) is not None: out["gpu_verdict"] = list(verdict)
    try:
        from . import scene_settings
        if (win := host.ui.main_window()) and getattr(win, "scene", None) is not None:
            out["scene_revision"] = scene_settings.settings_revision(win.scene)
    except Exception:  # noqa: BLE001
        pass
    return out
