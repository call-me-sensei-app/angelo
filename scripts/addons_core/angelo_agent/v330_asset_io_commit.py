# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Atomic post-verify publication, temp-dir staging, and disk-rollback helpers for Managed Asset I/O."""

import contextlib, os, shutil, tempfile  # noqa: E401
from pathlib import Path

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from . import stage_new_objects
from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path
from .v330_asset_io_spec import infer_asset_format

MASTER_COLLECTION = "Scene Collection"


def ensure_parent_dirs(parent_dir, disk_journal):
    """Create missing directories up to ``parent_dir``, journaling each new dir BEFORE mkdir."""
    missing, cur = [], Path(parent_dir)
    while not cur.exists() and cur != cur.parent:
        missing.append(cur); cur = cur.parent
    for d in reversed(missing):
        if disk_journal is not None:
            def _rb_dir(path=d):
                with contextlib.suppress(OSError):
                    if path.is_dir() and not any(path.iterdir()):
                        path.rmdir()
            disk_journal.append(_rb_dir)
        d.mkdir(exist_ok=True)


def member_digest(obj):
    data = getattr(obj, "data", None)
    nv = len(data.vertices) if (getattr(obj, "type", "") == "MESH" and data is not None and hasattr(data, "vertices")) else 0
    nf = len(data.polygons) if (getattr(obj, "type", "") == "MESH" and data is not None and hasattr(data, "polygons")) else 0
    return [
        str(getattr(obj, "name", "")), str(getattr(obj, "type", "")),
        [round(float(v), 6) for v in getattr(obj, "location", (0.0, 0.0, 0.0))],
        [round(float(v), 6) for v in getattr(obj, "rotation_euler", (0.0, 0.0, 0.0))],
        [round(float(v), 6) for v in getattr(obj, "scale", (1.0, 1.0, 1.0))],
        nv, nf, bool(getattr(obj, "hide_viewport", False)),
    ]


def find_scene_collection(scene, name):
    """Resolve ``name`` strictly within ``scene``'s collection tree (never another scene)."""
    if scene is None or not name:
        return None
    if name == MASTER_COLLECTION:
        return getattr(scene, "collection", None)
    seen, pending = set(), list(getattr(getattr(scene, "collection", None), "children", ()) or ())
    while pending:
        col = pending.pop(0)
        uid = int(getattr(col, "session_uid", id(col)))
        if uid in seen:
            continue
        seen.add(uid)
        if getattr(col, "name", None) == name:
            return col
        pending.extend(getattr(col, "children", ()) or ())
    return None


def _call_op(operator, *, required_keys=(), **kwargs):
    """Invoke a Blender operator, refusing (NEVER dropping) any missing required security kwarg."""
    try:
        keys = set(operator.get_rna_type().properties.keys())
    except Exception as exc:  # noqa: BLE001
        if required_keys:
            raise RefusalError(f"Cannot verify required security options {tuple(required_keys)} on operator", code="UNSUPPORTED") from exc
        keys = None
    if keys is not None:
        if (missing := [k for k in required_keys if k not in keys]):
            raise RefusalError(f"Operator lacks required security option(s): {', '.join(missing)}", code="UNSUPPORTED")
        kwargs = {k: v for k, v in kwargs.items() if k in keys}
    return operator(**kwargs)


@contextlib.contextmanager
def _scene_override(scene, view_layer, **extra):
    with bpy.context.temp_override(scene=scene, view_layer=view_layer, **extra):
        yield


def _require_exportable(obj, scene, view_layer):
    if not any(o == obj for o in getattr(scene, "objects", ())):
        raise RefusalError(f"Export target '{getattr(obj, 'name', obj)}' is missing from bound scene", code="STALE_DEPENDENCY")
    if bool(getattr(obj, "hide_viewport", False)) or bool(getattr(obj, "hide_select", False)):
        raise RefusalError(f"Export target '{obj.name}' is hidden or unselectable in bound view layer", code="STALE_DEPENDENCY")
    if hasattr(obj, "hide_get") and bool(obj.hide_get(view_layer=view_layer)):
        raise RefusalError(f"Export target '{obj.name}' is hidden in bound view layer", code="STALE_DEPENDENCY")
    if hasattr(obj, "visible_get") and not bool(obj.visible_get(view_layer=view_layer)):
        raise RefusalError(f"Export target '{obj.name}' is not visible in bound view layer", code="STALE_DEPENDENCY")


@contextlib.contextmanager
def _selection_guard(scene, view_layer, selected_objs=None):
    scene_objs, prev_active = list(scene.objects), view_layer.objects.active
    prev_sel = [(o, bool(o.select_get(view_layer=view_layer))) for o in scene_objs]
    try:
        if selected_objs is not None:
            sel_set = set(selected_objs)
            for o in scene_objs:
                o.select_set(o in sel_set, view_layer=view_layer)
            for o in selected_objs:
                if not bool(o.select_get(view_layer=view_layer)):
                    raise RefusalError(f"Export target '{o.name}' could not be selected in bound view layer", code="STALE_DEPENDENCY")
            if selected_objs:
                view_layer.objects.active = selected_objs[0]
        yield
    finally:
        for o, was in prev_sel:
            with contextlib.suppress(ReferenceError, RuntimeError):
                o.select_set(was, view_layer=view_layer)
        with contextlib.suppress(ReferenceError, RuntimeError):
            view_layer.objects.active = prev_active


def _invoke_exporter(fmt, safe_path, use_sel, params, warnings_out=None):
    from . import headless_worker_helpers
    from .engine_export_state import suppress_camera_flatten
    apply_mods = headless_worker_helpers.resolve_asset_export_modifiers(bpy, fmt, use_sel, params, warnings_out)
    export_mats, draco, p = str(params.get("export_materials", "EXPORT")), bool(params.get("draco", False)), str(safe_path)
    with suppress_camera_flatten():
        if fmt == "GLTF":
            gltf_fmt = "GLTF_SEPARATE" if safe_path.suffix.lower() == ".gltf" else "GLB"
            return _call_op(bpy.ops.export_scene.gltf, filepath=p, check_existing=False, export_format=gltf_fmt,
                            use_selection=use_sel, use_active_scene=True, export_apply=apply_mods,
                            export_materials=export_mats, export_draco_mesh_compression_enable=draco, will_save_settings=False)
        if fmt == "FBX":
            if not hasattr(bpy.types, "EXPORT_SCENE_OT_fbx"):
                import addon_utils
                addon_utils.enable("io_scene_fbx", default_set=False, persistent=False)
            return _call_op(bpy.ops.export_scene.fbx, filepath=p, check_existing=False, use_selection=use_sel, use_mesh_modifiers=apply_mods)
        if fmt == "OBJ":
            return _call_op(bpy.ops.wm.obj_export, filepath=p, check_existing=False, export_selected_objects=use_sel,
                            apply_modifiers=apply_mods, export_materials=(export_mats != "NONE"))
        if fmt == "STL":
            return _call_op(bpy.ops.wm.stl_export, filepath=p, check_existing=False, export_selected_objects=use_sel, apply_modifiers=apply_mods)
        if fmt in ("VRM", "VRM0", "VRMA"):
            from . import vrm_export
            wm = getattr(bpy.context, "window_manager", None)
            win = getattr(bpy.context, "window", None) or (wm.windows[0] if (wm and wm.windows) else None)
            rep = vrm_export.export_vrma(win, p) if fmt == "VRMA" else vrm_export.export_vrm(win, p, spec_version=("1.0" if fmt == "VRM" else "0.0"), selection_only=use_sel)
            if rep.get("verified") is not True: raise RefusalError(f"{fmt} export verification failed ({rep.get('verdict')})", code="EXPORT_FAILED")
            return {"FINISHED"}
    raise RefusalError(f"Unsupported export format: {fmt}", code="VALIDATION")


def commit_temp_export_dir(tmp_dir, dst_fp, overwrite, disk_journal):
    """Validate every file produced in ``tmp_dir``, journal rollback BEFORE writes, and move atomically."""
    tmp_root = Path(tmp_dir)
    if not (tmp_root / dst_fp.name).is_file():
        raise RefusalError(f"Exporter produced no primary output file '{dst_fp.name}'", code="EXPORT_FAILED")
    produced = [(Path(dp) / fn, (Path(dp) / fn).relative_to(tmp_root)) for dp, _ds, fns in os.walk(tmp_root) for fn in sorted(fns)]
    validated, dst_parent_res = [], dst_fp.parent.resolve()
    for src_file, rel in produced:
        dst = require_write_path(dst_fp.parent / rel, forbid_symlinks=True)
        try:
            dst.relative_to(dst_parent_res)
        except ValueError as exc:
            raise RefusalError(f"Produced export sidecar escapes export directory: {rel}", code="READ_ONLY") from exc
        if dst.exists() and not overwrite:
            raise RefusalError(f"Refusing to overwrite existing export file '{dst}' with overwrite=False", code="VALIDATION")
        validated.append((src_file, dst))
    from . import shared_replace
    written = []
    for src_file, dst in validated:
        ensure_parent_dirs(dst.parent, disk_journal)
        had, old_bytes = dst.is_file(), shared_replace.read_bytes(dst) if dst.is_file() else None
        if disk_journal is not None:
            def _rb_file(path=dst, existed=had, prev=old_bytes):
                if existed:
                    path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(prev)
                elif path.exists() or path.is_symlink():
                    path.unlink()
            disk_journal.append(_rb_file)
        shared_replace.replace(str(src_file), str(dst))
        written.append(dst)
    return written


def run_export_now(scene, view_layer, objs, params, *, disk_journal=None, use_selection=None, exporter_fn=None):
    """Execute an atomic temp-dir confined asset export against ``scene`` and bound ``view_layer``."""
    from .v330_asset_io_spec import ASSET_EXPORT_FORMATS
    fmt = infer_asset_format(params["path"], params.get("format"), allowed_formats=ASSET_EXPORT_FORMATS)
    safe_path = require_write_path(params["path"], forbid_symlinks=True)
    overwrite = bool(params.get("overwrite", True))
    if safe_path.exists() and not overwrite: raise RefusalError(f"Refusing to overwrite existing file '{safe_path}' with overwrite=False", code="VALIDATION")
    vl, use_sel = (view_layer if view_layer is not None else scene.view_layers[0]), (bool(params.get("selection_only", True)) if use_selection is None else bool(use_selection))
    if use_sel:
        export_objs = list(objs or ())
        if not export_objs: raise RefusalError("Selection export resolved zero live objects", code="STALE_DEPENDENCY")
        for o in export_objs:
            if o is None: raise RefusalError("Export target unresolved at commit", code="STALE_DEPENDENCY")
            _require_exportable(o, scene, vl)
        exported_list = export_objs
    else:
        export_objs, exported_list = None, list(scene.objects)
        if not exported_list: raise RefusalError("Scene contains no objects to export", code="STALE_DEPENDENCY")
    ensure_parent_dirs(safe_path.parent, disk_journal)
    tmp_dir, invoke = tempfile.mkdtemp(prefix=".angelo_exp_", dir=str(safe_path.parent)), (exporter_fn or _invoke_exporter)
    export_warnings = []
    try:
        tmp_target = Path(tmp_dir) / safe_path.name
        if exporter_fn is not None:
            res = invoke(fmt, tmp_target, use_sel, params)
        else:
            with _selection_guard(scene, vl, export_objs):
                ov = {"active_object": vl.objects.active, "object": vl.objects.active, **({"selected_objects": export_objs} if use_sel else {})}
                with _scene_override(scene, vl, **ov):
                    res = invoke(fmt, tmp_target, use_sel, params, warnings_out=export_warnings)
        if "FINISHED" not in (res or set()) or not tmp_target.is_file():
            raise RefusalError(f"Asset export failed for {fmt} -> {safe_path}", code="EXPORT_FAILED")
        written = commit_temp_export_dir(tmp_dir, safe_path, overwrite, disk_journal)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    budget, warnings = None, []
    with contextlib.suppress(Exception):
        from . import device_budget_eval
        budget = device_budget_eval.evaluate_export_artifact(safe_path, fmt, exported_list, params)
        warnings = list(device_budget_eval.warning_findings(budget) or ())
    receipt = {
        "path": str(safe_path), "format": fmt, "file_bytes": int(safe_path.stat().st_size),
        "exported_objects": [o.name for o in exported_list], "object_count": len(exported_list),
        "written_files": [str(w) for w in written],
    }
    if budget is not None:
        receipt["device_budget"] = budget
    all_warnings = list(warnings) + list(export_warnings or ())
    if all_warnings:
        receipt["warnings"] = all_warnings
    from . import headless_worker_helpers
    headless_worker_helpers.attach_glb_readback(receipt, safe_path, fmt, exported_list)
    return receipt


def _resolve_new_object(stage, live_scene, spec):
    if (num := spec.get("identity")) is not None:
        if (found := stage_new_objects.holder(stage, num)) is not None: return found
        uids = {v: uid for uid, v in stage_new_objects.numbered(getattr(stage, "extras", {}) or {}).items()}
        if (uid := uids.get(num)) is not None and live_scene is not None:
            if (found := next((o for o in live_scene.objects if int(o.session_uid) == uid), None)) is not None: return found
    if isinstance((alias := spec.get("alias")), str) and alias:
        aliases = getattr(getattr(stage, "context", None), "aliases", None) or {}
        return aliases.get(alias) or aliases.get(alias.lstrip("$"))
    return None


def _resolve_export_live_targets(stage, originals, live_scene, item):
    orig_map, mode = (originals if originals is not None else (getattr(stage, "originals", None) or {})), item.get("scope_mode")
    if mode == "OBJECTS":
        if not (specs := item.get("target_specs") or ()):
            raise RefusalError("Object-scoped asset_export has no recorded targets", code="STALE_DEPENDENCY")
        resolved, seen = [], set()
        for spec in specs:
            kind = spec.get("kind")
            lo = orig_map.get(spec.get("handle")) if kind == "handle" else (_resolve_new_object(stage, live_scene, spec) if kind == "new_object" else None)
            if lo is None:
                raise RefusalError(f"Export target {spec!r} could not be resolved in live scene at commit", code="STALE_DEPENDENCY")
            if (uid := int(getattr(lo, "session_uid", id(lo)))) not in seen:
                seen.add(uid); resolved.append(lo)
        return resolved, True
    if mode == "COLLECTION":
        cname = item.get("collection")
        if (col := find_scene_collection(live_scene, cname)) is None:
            raise RefusalError(f"Collection '{cname}' no longer exists in bound scene at commit", code="STALE_DEPENDENCY")
        live_uids, live_objs, seen = {int(o.session_uid) for o in live_scene.objects}, [], set()
        for o in getattr(col, "all_objects", getattr(col, "objects", ())):
            if (uid := int(o.session_uid)) in live_uids and uid not in seen:
                seen.add(uid); live_objs.append(o)
        if (bound := item.get("bound_collection_members")) is not None:
            program_uids = {int(o.session_uid) for o in orig_map.values()}
            with contextlib.suppress(Exception):
                program_uids.update(int(o.session_uid) for o in stage_new_objects.new_objects(stage))
            if {str(int(o.session_uid)): member_digest(o) for o in live_objs if int(o.session_uid) not in program_uids} != bound:
                raise RefusalError(f"Collection '{cname}' members changed between staging and commit", code="STALE_DEPENDENCY")
        if not live_objs:
            raise RefusalError(f"Collection '{cname}' is empty in bound scene at commit", code="STALE_DEPENDENCY")
        return live_objs, True
    if mode == "SCENE":
        if item.get("selection_only", False) or item.get("target_specs") or item.get("collection"):
            raise RefusalError("Contradictory whole-scene export specification at commit", code="VALIDATION")
        return list(live_scene.objects), False
    raise RefusalError(f"Unsupported export scope mode: {mode!r}", code="INTERNAL_ERROR")


def publish_asset_exports(stage, originals, live_scene, view_layer, disk_journal, *, exporter_fn=None):
    """Publish deferred ``v330_pending_exports`` post-verify_live with full pre-write disk rollback."""
    ex, results = getattr(stage, "extras", None) or {}, []
    for item in ex.get("v330_pending_exports") or ():
        live_objs, use_sel = _resolve_export_live_targets(stage, originals, live_scene, item)
        res = run_export_now(live_scene, view_layer, live_objs, item, disk_journal=disk_journal, use_selection=use_sel, exporter_fn=exporter_fn)
        results.append(res); ex.setdefault("v330_export_results", []).append(res)
    return results
