# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-call post-edit review pipeline and dry-run probe validation (v3.2.0).

Collapses Edit -> Milestone Save -> Preview -> Quantitative Reference Comparison -> JSONL Log
into one bounded tool call on ``angelo_scene_program`` and ``angelo_execute_python``.
Quantitative reference-guide metrics and PNG helpers live in ``post_review_guide`` (re-exported here).
"""

import datetime
import json
import os
from pathlib import Path
import threading

from .post_review_guide import (  # noqa: F401
    MAX_PNG_DECODE_PIXELS,
    MAX_PNG_DECOMP_BYTES,
    SMALL_PREVIEW_MAX_SIDE,
    _SMOOTH_FFT_SIZES,
    _box_blur_separable,
    _decode_image_path_rgba,
    _decode_png_bytes_rgba,
    _downscale_rgba,
    _gradient_mag,
    _phase_correlation_shift,
    _png_header_size,
    _resize_bilinear,
    _smooth_fft_size,
    _snap_view_resolution,
    _to_rgb_float,
    _write_small_observation,
    compute_reference_guide,
)

ATTACH_MODES = frozenset({"small", "full", "none"})
COMPARE_MODES = frozenset({"PAIR", "OVERLAY", "OUTLINE", "HEATMAP"})
ALLOWED_LOG_SUFFIXES = frozenset({".jsonl", ".log"})
MAX_POST_PATH_LEN = 512
MAX_LOG_ENTRY_BYTES = 8192

_ALLOWED_POST_KEYS = frozenset({"save", "preview", "measure", "log"})
_ALLOWED_PREVIEW_KEYS = frozenset({
    "views", "target", "targets", "shading", "resolution", "reference",
    "out", "attach", "compare", "frame", "sheet", "isolate", "against", "crop", "annotate",
})
_ALLOWED_LOG_KEYS = frozenset({"path", "entry"})


def _check_printable_path(raw, label):
    if not isinstance(raw, str) or not raw.strip() or len(raw) > MAX_POST_PATH_LEN:
        raise ValueError(f"{label} must be a non-empty path up to {MAX_POST_PATH_LEN} characters")
    if "\x00" in raw or any(ord(c) < 32 for c in raw):
        raise ValueError(f"{label} must not contain control or NUL characters")
    return raw.strip()


def _same_file_identity(path_a, path_b):
    """True when two paths refer to the same existing file on disk (across symlinks/hard links)."""
    if not path_a or not path_b:
        return False
    try:
        sa, sb = os.stat(path_a), os.stat(path_b)
        return sa.st_ino != 0 and sa.st_dev == sb.st_dev and sa.st_ino == sb.st_ino
    except OSError:
        try:
            return Path(path_a).resolve() == Path(path_b).resolve()
        except OSError:
            return False


def resolve_workspace_root(workspace_root=None, *, controller=None):
    """Resolve an explicit workspace root (never falling back to ``os.getcwd()``)."""
    if workspace_root:
        return str(Path(workspace_root).resolve())
    try:
        import bpy
        fp = getattr(getattr(bpy, "data", None), "filepath", "") or ""
        if fp:
            return str(Path(fp).resolve().parent)
    except Exception:
        pass
    if controller is not None:
        ws = getattr(controller, "workspace", None)
        if ws:
            return str(Path(ws).resolve())
        files_root = getattr(getattr(controller, "files", None), "root", None)
        if files_root:
            return str(Path(files_root).resolve())
        try:
            from . import write_roots
            state = getattr(controller, "state", None)
            chat_id = state.get("id") if isinstance(state, dict) else None
            found = write_roots._chat_workspace(controller, chat_id=chat_id)
            if found:
                return str(Path(found).resolve())
        except Exception:
            pass
    raise ValueError(
        "post file outputs require an explicit workspace_root or a saved .blend file "
        "(save the project first; refusing to write into the process working directory)"
    )


def _resolve_confined(raw_path, root_dir, *, allow_existing=False, must_exist=False, label="path"):
    """Resolve ``raw_path`` (supporting ``//`` relative to ``root_dir``) strictly within ``root_dir``."""
    base = Path(root_dir).resolve()
    text = str(raw_path).strip()
    if text.startswith("//"):
        text = text[2:]
    p = Path(text)
    target = p if p.is_absolute() else (base / p)
    if not allow_existing and target.is_symlink():
        raise FileExistsError(f"{label} already exists as a symlink (use a fresh filename each round): {raw_path!r}")
    try:
        resolved = target.resolve()
    except OSError as exc:
        raise ValueError(f"{label} could not be resolved: {exc}") from None
    try:
        rel = resolved.relative_to(base)
    except ValueError:
        raise ValueError(f"{label} escapes the allowed workspace root: {raw_path!r}") from None
    if not rel.parts or any(part.startswith(".") for part in rel.parts):
        raise ValueError(f"{label} must not target hidden/dotfile paths or the workspace root itself: {raw_path!r}")
    if must_exist and not resolved.is_file():
        raise FileNotFoundError(f"{label} does not exist: {raw_path!r}")
    if not allow_existing and (resolved.is_symlink() or resolved.exists()):
        raise FileExistsError(f"{label} already exists (use a fresh filename each round): {raw_path!r}")
    return resolved


def validate_post(post, *, rollback=False, aliases=None, consumed=None):
    """Strictly validate a ``post: {save?, preview?, log?}`` specification and return a canonical dict."""
    if rollback:
        raise ValueError("rollback: true dry-run probes cannot combine with post outputs")
    if not isinstance(post, dict) or not post:
        raise ValueError("post must be a non-empty object with save, preview, and/or log")
    extra = set(post) - _ALLOWED_POST_KEYS
    if extra:
        raise ValueError(f"post contains unsupported key(s): {sorted(extra)}")
    out = {}
    if "save" in post:
        if post["save"] is True: out["save"] = True
        elif post["save"] not in (False, None):
            save_path = _check_printable_path(post["save"], "post.save")
            if "#" in Path(save_path).name: raise ValueError("post.save must not contain '#' frame placeholders")
            if not save_path.lower().endswith(".blend"): raise ValueError("post.save must end with .blend")
            out["save"] = save_path
    if "preview" in post:
        prev = post["preview"]
        if not isinstance(prev, dict):
            raise ValueError("post.preview must be an object")
        extra_p = set(prev) - _ALLOWED_PREVIEW_KEYS
        if extra_p:
            raise ValueError(f"post.preview contains unsupported key(s): {sorted(extra_p)}")
        clean_p = {}
        attach = str(prev.get("attach", "small")).strip().lower()
        if attach not in ATTACH_MODES:
            raise ValueError(f"post.preview.attach must be one of {sorted(ATTACH_MODES)}")
        clean_p["attach"] = attach
        if "out" in prev and prev["out"] is not None:
            out_p = _check_printable_path(prev["out"], "post.preview.out")
            if "#" in Path(out_p).name:
                raise ValueError("post.preview.out still path must use literal numbers instead of '#'")
            clean_p["out"] = out_p
        if "reference" in prev and prev["reference"] is not None:
            clean_p["reference"] = _check_printable_path(prev["reference"], "post.preview.reference")
        if "shading" in prev and prev["shading"] is not None:
            clean_p["shading"] = str(prev["shading"]).strip().upper()
        if "compare" in prev and prev["compare"] is not None:
            comp = str(prev["compare"]).strip().upper()
            if comp not in COMPARE_MODES:
                raise ValueError(f"post.preview.compare must be one of {sorted(COMPARE_MODES)}")
            clean_p["compare"] = comp
        if "resolution" in prev and prev["resolution"] is not None:
            res = prev["resolution"]
            if type(res) is not int or not (64 <= res <= 2048): raise ValueError("post.preview.resolution must be an integer between 64 and 2048")
            clean_p["resolution"] = res
        if "frame" in prev and prev["frame"] is not None:
            fr = prev["frame"]
            if type(fr) is not int: raise ValueError("post.preview.frame must be an integer")
            clean_p["frame"] = fr
        if "views" in prev and prev["views"] is not None:
            if not isinstance(prev["views"], list) or not (1 <= len(prev["views"]) <= 12): raise ValueError("post.preview.views must be a list of 1-12 views")
            clean_p["views"] = list(prev["views"])
        for bkey in ("sheet", "isolate"):
            if bkey in prev and prev[bkey] is not None:
                if type(prev[bkey]) is not bool: raise ValueError(f"post.preview.{bkey} must be a boolean")
                clean_p[bkey] = prev[bkey]
        for dkey in ("against", "crop", "annotate"):
            if prev.get(dkey) is not None: clean_p[dkey] = prev[dkey]
        if prev.get("target") is not None and prev.get("targets") is not None:
            raise ValueError("post.preview: specify target or targets, not both")
        if "target" in prev and prev["target"] is not None: clean_p["targets"] = [str(prev["target"])]
        elif "targets" in prev and prev["targets"] is not None:
            if not isinstance(prev["targets"], list): raise ValueError("post.preview.targets must be a list")
            clean_p["targets"] = [str(t) for t in prev["targets"]]
        from .post_review_hooks import validate_preview_diagnostics
        validate_preview_diagnostics(clean_p, aliases=aliases, consumed=consumed)
        out["preview"] = clean_p

    if "measure" in post:
        from . import measure_tool_spec
        raw_m = post["measure"]
        m_args = {"measurements": list(raw_m)} if isinstance(raw_m, list) else (dict(raw_m) if isinstance(raw_m, dict) else None)
        if m_args is None:
            raise ValueError("post.measure must be an object with 'measurements' or a list of measurement items")
        _ph = "scn:" + "0" * 32 + ":1"
        _is_al = lambda s: isinstance(s, str) and len(s) <= 33 and s.startswith("$") and s[1:].replace("_", "").isalnum()
        _sub_item = lambda it: ({k: ([_ph if _is_al(x) else x for x in v] if k == "targets" and isinstance(v, list)
                                     else (_ph if k in ("target", "target_b") and _is_al(v) else v))
                                 for k, v in it.items()} if isinstance(it, dict) else it)
        _checked = dict(m_args, measurements=[_sub_item(it) for it in m_args["measurements"]]) if isinstance(m_args.get("measurements"), list) else m_args
        measure_tool_spec.validate_measure("angelo_measure", _checked)
        out["measure"] = m_args

    if "log" in post:
        log = post["log"]
        if not isinstance(log, dict):
            raise ValueError("post.log must be an object with path and optional entry")
        extra_l = set(log) - _ALLOWED_LOG_KEYS
        if extra_l:
            raise ValueError(f"post.log contains unsupported key(s): {sorted(extra_l)}")
        if "path" not in log:
            raise ValueError("post.log requires path")
        log_path = _check_printable_path(log["path"], "post.log.path")
        if Path(log_path).suffix.lower() not in ALLOWED_LOG_SUFFIXES:
            raise ValueError(f"post.log.path must end with one of {sorted(ALLOWED_LOG_SUFFIXES)}")
        clean_l = {"path": log_path}
        if "entry" in log and log["entry"] is not None:
            if not isinstance(log["entry"], dict):
                raise ValueError("post.log.entry must be a JSON object")
            encoded = json.dumps(log["entry"], allow_nan=False, separators=(",", ":")).encode("utf-8")
            if len(encoded) > MAX_LOG_ENTRY_BYTES:
                raise ValueError(f"post.log.entry exceeds {MAX_LOG_ENTRY_BYTES} bytes")
            clean_l["entry"] = dict(log["entry"])
        out["log"] = clean_l
    return out


def run_post(post, *, window=None, workspace_root=None, call_view=None,
             references=None, alias_map=None, save_fn=None, controller=None):
    """Execute validated ``post: {save?, preview?, log?}`` steps after a committed edit."""
    spec = validate_post(post, rollback=False)
    root = str(Path(workspace_root).resolve()) if workspace_root else None

    def _ensure_root():
        nonlocal root
        if root is None:
            root = resolve_workspace_root(None, controller=controller)
        return root

    receipt = {"ok": True, "completed": []}
    saved_blend_path = preview_out_path = ref_path = ref_guide = None

    if "save" in spec:
        try:
            if spec["save"] is True:
                if callable(save_fn): save_fn(None)
                else:
                    import bpy
                    if not bpy.data.filepath: raise RuntimeError("post.save=true requires an open .blend path")
                    bpy.ops.wm.save_mainfile()
                receipt["save"] = {"saved_current": True}
            else:
                dest = _resolve_confined(spec["save"], _ensure_root(), allow_existing=False, label="post.save")
                dest.parent.mkdir(parents=True, exist_ok=True)
                if callable(save_fn): save_fn(dest)
                else:
                    if threading.current_thread() is not threading.main_thread(): raise RuntimeError("post.save must run on Blender's main thread")
                    import bpy
                    bpy.ops.wm.save_as_mainfile(filepath=str(dest), copy=True)
                saved_blend_path = str(dest)
                receipt["save"] = {"path": saved_blend_path, "bytes": dest.stat().st_size if dest.is_file() else 0}
            receipt["completed"].append("save")
        except Exception as exc:  # noqa: BLE001
            receipt.update(ok=False, failed_step="save", error=f"post.save failed: {exc}")
            return receipt

    if "preview" in spec:
        prev = spec["preview"]
        try:
            ref_is_attached_id = False
            if "reference" in prev:
                ref_raw = prev["reference"]
                if references is not None:
                    try:
                        ref_path = Path(references.attached_image(ref_raw))
                        ref_is_attached_id = True
                    except Exception:
                        ref_path = None
                if ref_path is None:
                    ref_path = _resolve_confined(ref_raw, _ensure_root(), allow_existing=True, must_exist=True,
                                                 label="post.preview.reference")

            out_path = None
            if "out" in prev:
                out_path = _resolve_confined(prev["out"], _ensure_root(), allow_existing=False, label="post.preview.out")
            elif saved_blend_path is not None and root is not None:
                try:
                    out_path = _resolve_confined(str(Path(saved_blend_path).with_suffix(".png")), root,
                                                 allow_existing=False, label="post.preview.out")
                except (FileExistsError, ValueError):
                    out_path = None

            if out_path is not None and ref_path is not None and _same_file_identity(out_path, ref_path):
                raise ValueError("post.preview.out must not overwrite its own reference image")

            from .post_review_hooks import build_preview_views
            forwarded_views = build_preview_views(prev, ref_is_attached_id)
            default_res = 1024 if (prev.get("sheet") and len(forwarded_views) > 6) else (768 if prev.get("sheet") else 512)
            req_res = int(prev.get("resolution") or default_res)
            view_req = {
                "views": forwarded_views,
                "shading": prev.get("shading") or "SOLID",
                "resolution": req_res if callable(call_view) else _snap_view_resolution(req_res),
            }
            if prev.get("targets"):
                amap = alias_map or {}
                view_req["targets"] = [amap.get(t, t) if isinstance(t, str) and t.startswith("$") else t for t in prev["targets"]]
            for fkey in ("sheet", "isolate", "against", "crop", "annotate"):
                if fkey in prev: view_req[fkey] = prev[fkey]
            if "frame" in prev and callable(call_view):
                view_req["frame"] = prev["frame"]

            view_res = None
            if callable(call_view):
                view_res = call_view({"tool": "angelo_view", "arguments": view_req})
            elif window is not None:
                if threading.current_thread() is not threading.main_thread():
                    raise RuntimeError("post.preview view capture must run on Blender's main thread")
                from . import view_capture
                view_res = view_capture.execute(window, view_req, references, controller, False)

            preview_rec = {"attach": prev["attach"]}
            render_rgba = header_size = captured_views = png_bytes_src = png_path_src = None

            if view_res is None:
                raise RuntimeError("post.preview had no view capture backend or active Blender window available")
            if not isinstance(view_res, dict):
                cancel_fn = getattr(view_res, "cancel", None)
                if callable(cancel_fn):
                    try:
                        cancel_fn()
                    except Exception:  # noqa: BLE001
                        pass
                raise RuntimeError(
                    "post.preview could not finish synchronously (async view pending); "
                    "in windowed/hidden sessions call angelo_view or angelo_job_start(kind='RENDER_STILL') directly"
                )

            if isinstance(view_res, dict):
                if view_res.get("error"):
                    raise RuntimeError(str(view_res["error"]))
                if view_res.get("png_bytes"):
                    png_bytes_src = view_res["png_bytes"]
                    header_size = _png_header_size(png_bytes_src)
                    if out_path is not None:
                        out_path.parent.mkdir(parents=True, exist_ok=True)
                        out_path.write_bytes(png_bytes_src)
                        preview_out_path = str(out_path)
                        preview_rec["path"] = preview_out_path
                elif view_res.get("path") and Path(view_res["path"]).is_file():
                    src_png = Path(view_res["path"])
                    if out_path is not None and not _same_file_identity(src_png, out_path):
                        out_path.parent.mkdir(parents=True, exist_ok=True)
                        out_path.write_bytes(src_png.read_bytes())
                        preview_out_path = str(out_path)
                    else:
                        preview_out_path = str(src_png)
                    preview_rec["path"] = png_path_src = preview_out_path
                    header_size = _png_header_size(png_path_src)
                elif isinstance(view_res.get("views"), list):
                    captured_views = list(view_res["views"])
                    first = captured_views[0] if captured_views else None
                    if isinstance(first, dict) and first.get("path") and Path(first["path"]).is_file():
                        src_png = Path(first["path"])
                        if out_path is not None and not _same_file_identity(src_png, out_path):
                            out_path.parent.mkdir(parents=True, exist_ok=True)
                            out_path.write_bytes(src_png.read_bytes())
                            preview_out_path = str(out_path)
                        else:
                            preview_out_path = str(src_png)
                        preview_rec["path"] = png_path_src = preview_out_path
                        header_size = _png_header_size(png_path_src)
            if out_path is not None and preview_out_path is None:
                raise RuntimeError("post.preview produced no image file for post.preview.out")

            small_cap = 768 if (prev.get("sheet") or prev.get("against")) else SMALL_PREVIEW_MAX_SIDE
            need_downscale = prev["attach"] == "small" and (header_size is None or max(header_size) > small_cap)
            if ref_path is not None or need_downscale or (prev["attach"] != "none" and header_size is None):
                if png_bytes_src is not None:
                    render_rgba = _decode_png_bytes_rgba(png_bytes_src)
                elif png_path_src is not None:
                    render_rgba = _decode_image_path_rgba(png_path_src)

            if ref_path is not None and render_rgba is not None:
                ref_guide = compute_reference_guide(render_rgba, _decode_image_path_rgba(ref_path))
                preview_rec["reference"] = {"path": str(ref_path), "guide": ref_guide}

            if prev["attach"] == "none":
                preview_rec["attached"] = False
            else:
                preview_rec["attached"] = True
                if prev["attach"] == "small" and render_rgba is not None and max(render_rgba.shape[:2]) > small_cap:
                    from .post_review_hooks import merge_small_preview_meta
                    small = _downscale_rgba(render_rgba, small_cap, nearest=(prev.get("shading") in ("SILHOUETTE", "DEPTH")))
                    preview_rec["attached_size"] = [int(small.shape[1]), int(small.shape[0])]
                    small_ref = merge_small_preview_meta(_write_small_observation(references, small), captured_views)
                    preview_rec["views"] = [small_ref] if small_ref is not None else (captured_views or [])
                else:
                    if captured_views:
                        preview_rec["views"] = captured_views
                    if render_rgba is not None:
                        preview_rec["attached_size"] = [int(render_rgba.shape[1]), int(render_rgba.shape[0])]
                    elif header_size is not None:
                        preview_rec["attached_size"] = [int(header_size[0]), int(header_size[1])]

            receipt["preview"] = preview_rec
            receipt["completed"].append("preview")
        except Exception as exc:  # noqa: BLE001
            receipt.update(ok=False, failed_step="preview", error=f"post.preview failed: {exc}")
            return receipt

    if "measure" in spec:
        try:
            from . import measure_tool_ops, measure_tool_spec
            amap = alias_map or {}
            _sub_it = lambda it: ({k: ([amap.get(x, x) if isinstance(x, str) else x for x in v] if k == "targets" and isinstance(v, list)
                                       else (amap.get(v, v) if k in ("target", "target_b") and isinstance(v, str) else v))
                                   for k, v in it.items()} if isinstance(it, dict) else it)
            raw_spec = spec["measure"]
            subbed = dict(raw_spec, measurements=[_sub_it(it) for it in raw_spec.get("measurements") or ()])
            m_args = measure_tool_spec.validate_measure("angelo_measure", subbed)
            if window is None:
                raise RuntimeError("post.measure requires an active Blender window")
            receipt["measure"] = measure_tool_ops.execute(window, m_args)
            receipt["completed"].append("measure")
        except Exception as exc:  # noqa: BLE001
            receipt.update(ok=False, failed_step="measure", error=f"post.measure failed: {exc}")
            return receipt

    if "log" in spec:
        try:
            log_spec = spec["log"]
            log_path = _resolve_confined(log_spec["path"], _ensure_root(), allow_existing=True, label="post.log.path")
            for other in (saved_blend_path, preview_out_path, ref_path):
                if other is not None and _same_file_identity(log_path, other):
                    raise ValueError("post.log.path must not collide with save, preview, or reference files")
            log_path.parent.mkdir(parents=True, exist_ok=True)
            row = {"ts": datetime.datetime.now(datetime.timezone.utc).isoformat()}
            if saved_blend_path is not None: row["save"] = saved_blend_path
            if preview_out_path is not None: row["preview"] = preview_out_path
            if ref_guide is not None: row["guide"] = ref_guide
            if "entry" in log_spec: row["entry"] = log_spec["entry"]
            line = json.dumps(row, allow_nan=False, separators=(",", ":")) + "\n"
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(line)
                fh.flush()
            receipt["log"] = {"path": str(log_path), "appended_bytes": len(line.encode("utf-8"))}
            receipt["completed"].append("log")
        except Exception as exc:  # noqa: BLE001
            receipt.update(ok=False, failed_step="log", error=f"post.log failed: {exc}")
            return receipt

    return receipt


def run_committed_post(controller, call, result):
    """Run ``post`` on Blender's main thread after a desktop ``angelo_scene_program`` commit (idempotent)."""
    if not isinstance(result, dict) or result.get("error") or result.get("status") != "committed":
        return
    if "post" in result:
        return
    args = getattr(call, "program_arguments", None) or getattr(call, "arguments", None)
    if not isinstance(args, dict) or not args.get("post"):
        return
    window = getattr(controller, "window", None)
    if window is None:
        return
    aliases = {}
    for row in result.get("created") or ():
        if isinstance(row, dict) and row.get("alias") and row.get("handle"):
            aliases[row["alias"]] = row["handle"]
    try:
        result["post"] = run_post(
            args["post"], window=window, references=getattr(controller, "references", None),
            alias_map=aliases, controller=controller,
        )
    except Exception as exc:  # noqa: BLE001
        result["post"] = {"ok": False, "completed": [], "error": str(exc)}
