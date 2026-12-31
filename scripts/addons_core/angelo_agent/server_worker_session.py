# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stateful session ops, scene/GLB security vetting, and GPU-guarded view capture for ``server_worker``."""

import base64, json, math, ntpath, os, struct  # noqa: E401
from pathlib import Path

from . import owned_paths

_MAX_COMPOSITOR_DEPTH = 32
OBSERVATION_SESSION_ID = "00000000-0000-0000-0000-000000000000"

_AGENT_BLOCKED_LOAD_KEYS = frozenset({
    "input_blend", "blend_b64", "input_glb", "glb_b64", "input_file", "scalp_glb", "scalp_glb_b64",
})


def is_within(path, root):
    try: Path(path).resolve().relative_to(Path(root).resolve()); return True
    except ValueError: return False


def first_live_window(bpy):
    """Return the first live Blender window using ``angelo_live_windows`` (never direct ``.windows``)."""
    try:
        import angelo_live_windows as live_windows
        wm = getattr(bpy.context, "window_manager", None)
        return live_windows.first(wm) if wm is not None else None
    except Exception:  # noqa: BLE001
        return getattr(bpy.context, "window", None)


def confine_output_path(raw_path, job_dir, default_name):
    """Resolve an output path strictly inside ``job_dir``; refuse escapes or symlinks out."""
    base = Path(job_dir).resolve()
    target = (base / str(raw_path)) if raw_path else (base / default_name)
    if Path(str(raw_path)).is_absolute() if raw_path else False:
        target = Path(str(raw_path))
    resolved = target.resolve()
    if not is_within(resolved, base):
        raise ValueError(f"Output path escapes isolated job workspace: {raw_path!r}")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    owned_paths.vouch(resolved, persist=False)
    return resolved


def confine_input_path(raw_path, job_dir, allowed_roots):
    """Resolve a read-only input path inside ``job_dir`` or an explicitly allowed root."""
    if not raw_path:
        return None
    p = Path(str(raw_path))
    candidate = p.resolve() if p.is_absolute() else (Path(job_dir).resolve() / p).resolve()
    if is_within(candidate, job_dir) or any(is_within(candidate, r) for r in allowed_roots):
        if not candidate.exists():
            raise FileNotFoundError(f"Input path does not exist: {raw_path!r}")
        return candidate
    raise ValueError(f"Input path is outside job workspace and allowed input roots: {raw_path!r}")


def vet_glb_file(path):
    """Reject external non-``data:`` image/buffer URIs inside ``.glb`` or ``.gltf`` inputs."""
    p = Path(path)
    raw = p.read_bytes()
    doc = None
    if len(raw) >= 20 and raw[:4] == b"glTF":
        _magic, _ver, _length = struct.unpack_from("<4sII", raw, 0)
        offset = 12
        while offset + 8 <= len(raw):
            chunk_len, chunk_type = struct.unpack_from("<I4s", raw, offset)
            offset += 8
            if chunk_type == b"JSON" and offset + chunk_len <= len(raw):
                doc = json.loads(raw[offset:offset + chunk_len].decode("utf-8"))
                break
            offset += chunk_len
    elif raw.lstrip().startswith(b"{"):
        doc = json.loads(raw.decode("utf-8"))
    if not isinstance(doc, dict):
        return
    for section in ("buffers", "images"):
        for entry in doc.get(section) or ():
            if not isinstance(entry, dict):
                continue
            uri = entry.get("uri")
            if uri is None or uri == "":
                continue
            if not isinstance(uri, str) or not uri.lower().startswith("data:"):
                raise ValueError(
                    f"Refused glTF/GLB with external {section[:-1]} URI (only inline data: URIs allowed): {uri!r}"
                )


def _resolve_blend_external(bpy, raw_path, *, default_base=None):
    if not raw_path:
        return None
    raw_str = str(raw_path)
    if "\x00" in raw_str:
        raise ValueError(f"Refused .blend with NUL byte in path: {raw_path!r}")
    try:
        abspath = bpy.path.abspath(raw_str)
    except Exception:  # noqa: BLE001
        abspath = raw_str
    if not abspath:
        return None
    abspath_str = str(abspath)
    if abspath_str.startswith("//"):
        abspath_str = abspath_str[2:]
        if default_base is not None:
            return (Path(default_base) / abspath_str).resolve()
    cand = Path(abspath_str)
    if not cand.is_absolute() and default_base is not None:
        return (Path(default_base) / cand).resolve()
    return cand.resolve()


def _is_abs_or_drive_path(text):
    if text.startswith(("/", "\\", "//")):
        return True
    if len(text) >= 2 and text[0].isalpha() and text[1] == ":":
        return True
    return Path(text).is_absolute() or ntpath.isabs(text)


def _vet_file_output_subpath(bpy, raw_sub, base_dir, job_root, label):
    if not raw_sub:
        return
    sub = str(raw_sub)
    if "\x00" in sub:
        raise ValueError(f"Refused .blend with NUL byte in Compositor File Output {label}: {raw_sub!r}")
    if "{" in sub or "}" in sub:
        raise ValueError(
            f"Refused .blend with path template expression in Compositor File Output {label}: {raw_sub!r}"
        )
    parts = [seg for seg in sub.replace("\\", "/").split("/") if seg]
    if ".." in parts:
        raise ValueError(
            f"Refused .blend with Compositor File Output {label} traversal escaping job workspace: {raw_sub!r}"
        )
    if _is_abs_or_drive_path(sub):
        resolved = _resolve_blend_external(bpy, sub, default_base=job_root)
        if resolved is None or not is_within(resolved, job_root):
            raise ValueError(
                f"Refused .blend with Compositor File Output {label} external path: {raw_sub!r}"
            )
        return
    cand = (base_dir / sub.replace("\\", "/")).resolve()
    if not is_within(cand, job_root):
        raise ValueError(
            f"Refused .blend with Compositor File Output {label} escaping job workspace: {raw_sub!r}"
        )


def _vet_compositor_tree(bpy, tree, job_root, seen_trees, depth=0):
    if tree is None:
        return
    if depth > _MAX_COMPOSITOR_DEPTH:
        raise ValueError("Refused .blend with excessively nested Compositor node groups")
    tkey = int(tree.session_uid) if hasattr(tree, "session_uid") else id(tree)
    if tkey in seen_trees:
        return
    seen_trees.add(tkey)
    for node in getattr(tree, "nodes", ()) or ():
        is_output_file = (
            getattr(node, "bl_idname", "") == "CompositorNodeOutputFile"
            or getattr(node, "type", "") == "OUTPUT_FILE"
        )
        if is_output_file:
            resolved_dir = None
            for attr in ("directory", "base_path"):
                raw_dir = getattr(node, attr, "")
                if not raw_dir:
                    continue
                raw_dir_s = str(raw_dir)
                if "\x00" in raw_dir_s:
                    raise ValueError(f"Refused .blend with NUL byte in Compositor File Output {attr}: {raw_dir!r}")
                if "{" in raw_dir_s or "}" in raw_dir_s:
                    raise ValueError(
                        f"Refused .blend with path template expression in Compositor File Output {attr}: {raw_dir!r}"
                    )
                if len(raw_dir_s) >= 2 and raw_dir_s[0].isalpha() and raw_dir_s[1] == ":" and os.name != "nt":
                    raise ValueError(
                        f"Refused .blend with Compositor File Output {attr} escaping job workspace: {raw_dir!r}"
                    )
                resolved = _resolve_blend_external(bpy, raw_dir, default_base=job_root)
                if resolved is None or not is_within(resolved, job_root):
                    raise ValueError(
                        f"Refused .blend with Compositor File Output {attr} escaping job workspace: {raw_dir!r}"
                    )
                if resolved_dir is None:
                    resolved_dir = resolved
            effective_base = resolved_dir if resolved_dir is not None else job_root
            _vet_file_output_subpath(bpy, getattr(node, "file_name", ""), effective_base, job_root, "file_name")
            for slot in getattr(node, "file_slots", ()) or ():
                _vet_file_output_subpath(bpy, getattr(slot, "path", ""), effective_base, job_root, "file_slot")
            for item in getattr(node, "file_output_items", ()) or ():
                _vet_file_output_subpath(bpy, getattr(item, "name", ""), effective_base, job_root, "file_output_item")
        nested = getattr(node, "node_tree", None)
        if nested is not None:
            _vet_compositor_tree(bpy, nested, job_root, seen_trees, depth + 1)


def vet_opened_blend(bpy, job_dir, allowed_roots):
    """Refuse opened ``.blend`` scenes containing external links, unpacked assets, or File Output escapes."""
    roots = [Path(job_dir).resolve()] + [Path(r).resolve() for r in allowed_roots]

    def _allowed(resolved):
        return any(is_within(resolved, r) for r in roots)

    for lib in getattr(bpy.data, "libraries", ()):
        fp = getattr(lib, "filepath", "")
        if fp:
            resolved = _resolve_blend_external(bpy, fp)
            if resolved is not None and not _allowed(resolved):
                raise ValueError(f"Refused .blend with linked library outside allowed workspace: {fp!r}")

    for col_name in ("images", "sounds", "cache_files"):
        for blk in getattr(bpy.data, col_name, ()):
            if getattr(blk, "packed_file", None) is not None:
                continue
            fp = getattr(blk, "filepath", "")
            if not fp:
                continue
            resolved = _resolve_blend_external(bpy, fp)
            if resolved is not None and not _allowed(resolved):
                raise ValueError(
                    f"Refused .blend with unpacked external {col_name[:-1]} outside allowed workspace: {fp!r}"
                )

    job_root = Path(job_dir).resolve()
    seen_trees = set()
    for scene in getattr(bpy.data, "scenes", ()) or ():
        _vet_compositor_tree(bpy, getattr(scene, "compositing_node_group", None), job_root, seen_trees, 0)
        for effect in getattr(scene, "compositor_effects", ()) or ():
            _vet_compositor_tree(bpy, getattr(effect, "node_group", None), job_root, seen_trees, 0)
        _vet_compositor_tree(bpy, getattr(scene, "node_tree", None), job_root, seen_trees, 0)


def session_state_snapshot(bpy):
    from . import headless_main
    scene = bpy.context.scene
    layer = bpy.context.view_layer
    objs = []
    for o in scene.objects:
        entry = {
            "name": o.name,
            "type": o.type,
            "location": [round(float(v), 4) for v in o.location],
            "dimensions": [round(float(v), 4) for v in o.dimensions],
        }
        if o.type == "MESH" and o.data is not None:
            entry["vertices"] = len(o.data.vertices)
            entry["polygons"] = len(o.data.polygons)
        objs.append(entry)
    active = layer.objects.active
    return {
        "scene": scene.name, "frame_current": int(scene.frame_current), "frame_start": int(scene.frame_start),
        "frame_end": int(scene.frame_end), "camera": scene.camera.name if scene.camera else None,
        "active_object": active.name if active else None, "object_count": len(objs), "objects": objs,
        "materials": sorted(m.name for m in bpy.data.materials), "dirty": bool(bpy.data.is_dirty), "rss_mb": headless_main.self_rss_mb(),
    }


def op_session_load(bpy, payload, job_dir, allowed_roots, *, reset_fn, load_blend_fn, import_glb_fn):
    reset_fn(bpy)
    load_blend_fn(bpy, payload, job_dir, allowed_roots)
    if payload.get("glb_b64"):
        raw = base64.b64decode(str(payload["glb_b64"]).encode("ascii"))
        tmp_glb = confine_output_path("_session_input.glb", job_dir, "_session_input.glb")
        tmp_glb.write_bytes(raw)
        vet_glb_file(tmp_glb)
        import_glb_fn(bpy, tmp_glb)
    elif payload.get("input_glb"):
        in_glb = confine_input_path(payload["input_glb"], job_dir, allowed_roots)
        vet_glb_file(in_glb)
        import_glb_fn(bpy, in_glb)
    elif payload.get("input_file"):
        from . import worker_import
        worker_import.import_into_scene(bpy, first_live_window(bpy), confine_input_path(payload["input_file"], job_dir, allowed_roots))
    return session_state_snapshot(bpy)

def op_session_save(bpy, payload, job_dir):
    out_p = confine_output_path(payload.get("output_path"), job_dir, "session.blend")
    bpy.ops.wm.save_as_mainfile(filepath=str(out_p), check_existing=False, relative_remap=False)
    return {"saved_path": str(out_p), "bytes": out_p.stat().st_size if out_p.is_file() else 0, "state": session_state_snapshot(bpy)}


def op_session_export(bpy, payload, job_dir, *, export_scene_fn):
    from . import worker_export
    target = payload.get("target")
    sel_raw = payload.get("selection_only", False)
    if not isinstance(sel_raw, bool):
        raise ValueError("selection_only must be a boolean")
    out_p, rel_path, norm_target, fmt = worker_export.prepare_session_output(
        job_dir,
        target=target,
        export_format=payload.get("export_format") or ("AUTO" if target else "GLB"),
        output_path=payload.get("output_path"),
    )
    if norm_target is not None:
        report = worker_export.export_headless(
            bpy, first_live_window(bpy), out_p,
            target=norm_target, export_format=fmt,
            selection_only=sel_raw,
        )
        if report.get("verified") is not True or report.get("verdict") == "unverified":
            report["upload_ready"] = False
        report["relative_path"] = rel_path
        return report
    # Use staged exclusive publication for raw session exports too.
    staged = worker_export._make_staged_path(out_p)
    try:
        try:
            written_staged = export_scene_fn(bpy, fmt, staged, selection_only=sel_raw)
        except TypeError:
            if sel_raw:
                raise ValueError("selection_only is not supported by this raw export handler") from None
            written_staged = export_scene_fn(bpy, fmt, staged)
        worker_export._publish_exclusive(Path(written_staged), out_p)
    finally:
        if staged.exists() or worker_export._is_link(staged):
            try:
                os.unlink(staged)
            except OSError:
                pass
    return {
        "exported_path": str(out_p), "relative_path": rel_path, "export_format": fmt, "target": None,
        "bytes": out_p.stat().st_size if out_p.is_file() else 0, "written": True, "verified": "skipped",
        "verdict": "unverified", "upload_ready": False,
    }


def op_session_preview_export(bpy, payload, job_dir, preview_state):
    from . import headless_preview
    out_p = confine_output_path(payload.get("output_path"), job_dir, "preview/scene.glb")
    res = headless_preview.export_headless_preview(
        bpy,
        out_p,
        include_look=bool(payload.get("include_look", True)),
        force=bool(payload.get("force", False)),
        previous_state=preview_state,
    )
    if bool(payload.get("return_b64", False)) and res.get("glb_path"):
        glb_p = Path(res["glb_path"])
        if glb_p.is_file() and glb_p.stat().st_size <= 4 * 1024 * 1024:
            res["glb_b64"] = base64.b64encode(glb_p.read_bytes()).decode("ascii")
    return res


def _strip_agent_load_keys(args, from_agent):
    if not from_agent:
        return args
    found = _AGENT_BLOCKED_LOAD_KEYS.intersection(args.keys())
    if found:
        raise ValueError(
            f"Agent tool arguments may not replace the active scene ({', '.join(sorted(found))})"
        )
    return args


def _collect_confined_images(res, store, allowed_roots):
    from . import worker_pictures
    images = []
    if store is not None:
        # Verify every observation path lies inside allowed roots before carrying.
        pics = list(worker_pictures.pictures_in(res))
        for ref in pics:
            rp = Path(str(ref.get("path") or "")).resolve()
            if not any(is_within(rp, r) for r in allowed_roots):
                raise ValueError("Refused observation image outside session directory")
        if pics:
            worker_pictures.carry(res, store)
            for ref in pics:
                b64 = ref.get("png_b64")
                if b64:
                    images.append(b64)
    img_path = res.get("path") or res.get("image_path")
    if img_path and isinstance(img_path, str):
        p = Path(img_path).resolve()
        if any(is_within(p, r) for r in allowed_roots) and p.is_file() and p.stat().st_size <= 4 * 1024 * 1024:
            try:
                b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                res["png_b64"] = b64
                if b64 not in images:
                    images.append(b64)
            except OSError:
                pass
    post_prev = (res.get("post") or {}).get("preview") if isinstance(res.get("post"), dict) else None
    if isinstance(post_prev, dict) and post_prev.get("attached"):
        post_carried = any(
            isinstance(v, dict) and v.get("png_b64") for v in (post_prev.get("views") or ())
        )
        pp = None if post_carried else post_prev.get("path")
        if pp and isinstance(pp, str):
            p = Path(pp).resolve()
            if any(is_within(p, r) for r in allowed_roots) and p.is_file() and p.stat().st_size <= 4 * 1024 * 1024:
                try:
                    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                    if b64 not in images: images.append(b64)
                except OSError: pass
    if images:
        res.setdefault("png_b64", images[0]); res["images_b64"] = images
    return res


def op_session_tool(host, bpy, window, payload, job_dir, allowed_roots, *,
                    op_scene_program_fn, op_blockout_render_fn, op_cloth_sim_fn,
                    op_mesh_to_hair_fn, op_batch_rig_export_fn):
    """Execute one typed Angelo tool against the stateful session scene (never unreviewed Python)."""
    tool_name = str(payload.get("tool") or "").strip()
    args = dict(payload.get("arguments") or {})
    from_agent = bool(payload.get("from_agent", False))
    if not tool_name:
        raise ValueError("session_tool requires 'tool' name")
    if tool_name == "angelo_execute_python":
        raise ValueError("angelo_execute_python is disabled in headless server sessions; use typed scene tools")
    _strip_agent_load_keys(args, from_agent)

    if tool_name == "angelo_scene_program":
        from . import post_review_hooks
        return post_review_hooks.run_headless_session_program(
            host, bpy, window, args, job_dir, allowed_roots, op_scene_program_fn, _collect_confined_images,
        )
    if tool_name in {"angelo_blockout_video", "blockout_render"}:
        return op_blockout_render_fn(bpy, args, job_dir, allowed_roots)
    if tool_name in {"angelo_cloth_sim", "cloth_sim"}:
        return op_cloth_sim_fn(bpy, args, job_dir, allowed_roots)
    if tool_name in {"angelo_mesh_to_hair", "mesh_to_hair"}:
        return op_mesh_to_hair_fn(bpy, args, job_dir, allowed_roots, preserve_scene=True)
    if tool_name in {"angelo_batch_rig_export", "batch_rig_export"}:
        return op_batch_rig_export_fn(bpy, args, job_dir, allowed_roots)
    if tool_name == "angelo_import_file":
        from . import worker_import
        raw_in = args.get("input_file") or args.get("input_glb") or args.get("input_blend") or args.get("file") or args.get("path")
        if not raw_in: raise ValueError("angelo_import_file requires upload_id or file")
        ikw = {}
        if args.get("format") is not None: ikw["asset_format"] = str(args["format"])
        if args.get("scale") is not None:
            sc = args["scale"]
            if isinstance(sc, bool) or not isinstance(sc, (int, float)) or not math.isfinite(float(sc)) or not (1e-5 <= float(sc) <= 10000.0):
                raise ValueError("scale must be a finite number between 1e-5 and 10000")
            ikw["scale"] = float(sc)
        for ak, cap in (("max_objects", worker_import.MAX_IMPORT_OBJECTS), ("max_vertices", worker_import.MAX_IMPORT_VERTICES)):
            if args.get(ak) is not None:
                val = args[ak]
                if isinstance(val, bool) or not isinstance(val, int) or not (1 <= val <= cap): raise ValueError(f"{ak} must be an integer between 1 and {cap}")
                ikw[ak] = val
        return worker_import.import_into_scene(bpy, window, confine_input_path(raw_in, job_dir, allowed_roots), **ikw)
    if tool_name == "angelo_job_start":
        from types import SimpleNamespace
        from . import job_spec, worker_render
        j_args = dict(args); j_args.pop("file", None); had_min = "minutes" in j_args
        ow = j_args.pop("overwrite", False); thumb = j_args.pop("attach_thumbnail", False)
        if not isinstance(ow, bool): raise ValueError("overwrite must be a boolean")
        if not isinstance(thumb, bool): raise ValueError("attach_thumbnail must be a boolean")
        req = job_spec.validate_job("angelo_job_start", job_spec.still_frame(j_args))
        if req["kind"] != "RENDER_STILL": raise ValueError(f"angelo_job_start supports kind='RENDER_STILL' only in headless server sessions (got {req['kind']!r}); use angelo_server_submit_job for async jobs")
        cap_s = min(240.0, max(30.0, float(payload.get("max_still_seconds") or 240.0)))
        if had_min and req["minutes"] * 60.0 > cap_s: raise ValueError(f"Synchronous angelo_job_start on angelo-server is capped at {cap_s / 60.0:.1f} minutes; lower samples/resolution or export the .blend and render locally")
        h_shim = SimpleNamespace(bpy=bpy, ui=SimpleNamespace(main_window=lambda: window, state_directory=lambda: str(Path(job_dir))), part=Path(job_dir) / "session.blend", gpu=lambda _r=None: host.ensure_gpu())
        r_out = worker_render.render_still_in_worker(h_shim, {"relative_output": req["output"], "format": req.get("format", "PNG"), "resolution": req.get("resolution"), "samples": req.get("samples"), "frame_start": req.get("frame_start"), "budget_seconds": min(float(req["minutes"]) * 60.0, cap_s), "overwrite": ow, "attach_thumbnail": thumb})
        if isinstance(r_out, dict) and r_out.get("output_path"):
            try: r_out["relative_path"] = Path(r_out["output_path"]).resolve().relative_to(Path(job_dir).resolve()).as_posix()
            except ValueError: pass
        return r_out
    if tool_name == "angelo_engine_check":
        from . import engine_check_spec, engine_preflight
        req = engine_check_spec.validate_engine("angelo_engine_check", args)
        report, _facts, _opts = engine_preflight.run(window, req["target"], req["format"], req.get("engine_version"), req.get("selection_only", False), None)
        return engine_preflight.for_agent(report, req.get("code"))

    from . import worker_refusals
    from .blender_tools import BlenderExecutor
    reads, edits = worker_refusals.worker_tools()
    if tool_name not in reads and tool_name not in edits:
        raise ValueError(f"Tool {tool_name!r} is not supported in headless sessions")
    executor = BlenderExecutor(window)
    if tool_name == "angelo_agent_capabilities":
        from types import SimpleNamespace; executor.studio_context = SimpleNamespace(worker_shadow=True)
    store = None
    if worker_refusals.draws(tool_name):
        shading = str(args.get("shading") or "SOLID").upper()
        if shading != "RENDERED":
            host.ensure_gpu()
        store = host.observation_store(job_dir)
        executor.observation_store = store

    res = executor.execute(tool_name, args)
    if getattr(res, "is_program_job", False):
        from . import native_programs, program_context
        committed = []

        def _direct_commit():
            program_context.settle(window)
            committed.append(native_programs.commit_job(res.id, window))

        while not res.ready_to_commit and not res.closed:
            try:
                res.poll(commit_if_ready=_direct_commit, yield_budget=30.0)
            except TypeError:
                res.poll()
        if committed:
            res = committed[0]
        elif res.closed:
            res = dict(res.result or {"success": False, "error": "Program closed before commit"})
        else:
            program_context.settle(window)
            res = native_programs.commit_job(res.id, window)

    if isinstance(res, dict):
        obs_roots = [Path(job_dir).resolve()] + ([Path(store.directory).resolve()] if store is not None and getattr(store, "directory", None) else [])
        return _collect_confined_images(dict(res), store, obs_roots)
    return res
