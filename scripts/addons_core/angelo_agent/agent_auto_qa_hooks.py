# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Agent-loop integration hooks for Automatic Visual Self-QA (v3.1.0).

Attaches fast geometry/UV/silhouette regression checks onto mutating tool results in both
desktop and headless agent loops, and exposes them to ``SelfChecks`` so the agent catches and
fixes regressions automatically before finishing a turn (bounded by ``SelfChecks.rounds``).
"""

import os
import threading

_LOCK = threading.RLock()
_BASELINES = {}       # session_key -> {obj_name: orthographic_views}
_QA_BASELINES = {}    # session_key -> {"baseline": {...}, "allowlist": [...]}
_OPEN_ISSUES = {}     # session_key -> [issue_dict, ...]


def _qa():
    """Lazy import of ``agent_auto_qa`` so startup/reset never eagerly pulls in NumPy."""
    from . import agent_auto_qa
    return agent_auto_qa

# Operations whose intent is in-place refinement where silhouette should stay stable.
_SILHOUETTE_PRESERVING_KINDS = frozenset({
    "quad_retopo", "retopology", "decimate", "uv_pack", "uv_unwrap", "uv_layout",
    "game_uv_engine", "pbr_bake", "bake_maps", "skin_voxel", "rig_transfer",
})

_MUTATING_TOOLS = frozenset({
    "angelo_scene_program",
    "angelo_apply_recipe",
    "angelo_execute_python",
})


def auto_qa_enabled():
    val = str(os.environ.get("ANGELO_AUTO_QA", "")).strip().lower()
    if val in {"0", "false", "off", "no"}:
        return False
    if val in {"1", "true", "on", "yes"}:
        return True
    try:
        from . import rna_guard_prefs
        return rna_guard_prefs.auto_qa_enabled()
    except Exception:
        return True


def capture_scene_baselines(session_key, objects, *, depsgraph=None):
    """Capture lightweight 0-VRAM 3-view silhouette baselines for ``objects`` before mutation."""
    if not auto_qa_enabled():
        return
    objs = list(objects or ())[:12]
    if not objs:
        return
    qa = _qa()
    snaps = {}
    for obj in objs:
        arrs = qa.extract_mesh_arrays(obj, depsgraph=depsgraph, need_uvs=False)
        if arrs is None:
            continue
        verts, tris, _uvs = arrs
        snaps[obj.name] = qa.rasterize_orthographic_views(verts, tris)
    if snaps:
        with _LOCK:
            _BASELINES[str(session_key or "default")] = snaps


def _collect_delta_object_names(result):
    names = []
    if not isinstance(result, dict):
        return names
    inner = result.get("program_result") if isinstance(result.get("program_result"), dict) else result
    for src in (inner, result):
        changes = src.get("changes")
        if isinstance(changes, dict):
            for kind in ("added", "modified"):
                for rec in changes.get(kind) or ():
                    if isinstance(rec, dict) and isinstance(rec.get("name"), str) and rec["name"] not in names:
                        names.append(rec["name"])
        for key in ("target", "object", "created_object"):
            val = src.get(key)
            if isinstance(val, str) and val not in names:
                names.append(val)
    return names[:8]


def _should_preserve_silhouette(arguments):
    if not isinstance(arguments, dict):
        return False
    prog = arguments.get("program") if isinstance(arguments.get("program"), dict) else arguments
    ops = prog.get("operations") if isinstance(prog, dict) else None
    if not isinstance(ops, list) or not ops:
        return False
    return all(isinstance(op, dict) and str(op.get("kind") or "") in _SILHOUETTE_PRESERVING_KINDS for op in ops)


def run_post_mutation_qa(session_key, tool_name, arguments, result, *, scene=None):
    """Run fast Visual Self-QA on objects touched by a mutating tool call and attach compact ``auto_qa``."""
    if not auto_qa_enabled() or tool_name not in _MUTATING_TOOLS:
        return None
    if not isinstance(result, dict):
        return None
    if (result.get("error") or result.get("error_code")
            or result.get("ok") is False or result.get("success") is False
            or result.get("dry_run") or result.get("rolled_back")
            or result.get("read_only") or result.get("scene_changed") is False
            or result.get("status") in ("preview", "rolled_back", "cancelled", "failed", "error")):
        return None
    if result.get("auto_qa") is not None:
        return result["auto_qa"]
    if tool_name == "angelo_scene_program" and (result.get("preview_only") or result.get("committed") is False):
        return None

    try:
        import bpy
        active_scene = scene or getattr(bpy.context, "scene", None)
        depsgraph = bpy.context.evaluated_depsgraph_get() if active_scene is not None else None
    except Exception:
        return None
    if active_scene is None:
        return None

    delta_names = _collect_delta_object_names(result)
    scene_meshes = [o for o in active_scene.objects if getattr(o, "type", "") == "MESH"]
    if not scene_meshes:
        return None
    if delta_names:
        delta_set = set(delta_names)
        targets = [o for o in scene_meshes if o.name in delta_set]
    else:
        # Fallback to active mesh if result didn't enumerate delta names.
        active = getattr(bpy.context, "active_object", None)
        targets = [active] if (active is not None and active in scene_meshes) else scene_meshes[:4]
    if not targets:
        return None

    qa = _qa()
    target_set = {o.name for o in targets}
    mesh_records = []
    for o in targets[:6]:
        arrs = qa.extract_mesh_arrays(o, depsgraph=depsgraph, need_uvs=True)
        if arrs is not None:
            mesh_records.append({"name": o.name, "verts": arrs[0], "tris": arrs[1], "loop_uvs": arrs[2]})
    if not mesh_records:
        return None

    sibling_records = []
    for o in scene_meshes:
        if o.name in target_set or len(sibling_records) >= 16:
            continue
        arrs = qa.extract_mesh_arrays(o, depsgraph=depsgraph, need_uvs=False)
        if arrs is not None:
            sibling_records.append((o.name, arrs[0], arrs[1]))

    key = str(session_key or "default")
    with _LOCK:
        baselines = dict(_BASELINES.get(key) or {})
        qa_base_entry = _QA_BASELINES.get(key)
    if qa_base_entry is None:
        qa_base_entry = _try_load_project_baseline(key)
    preserve_sil = _should_preserve_silhouette(arguments)
    report = qa.run_auto_qa_arrays(
        mesh_records,
        baselines=baselines,
        sibling_records=sibling_records,
        preserve_silhouette=preserve_sil,
    )
    if qa_base_entry is not None:
        bdiff = qa.diff_qa_report(
            report,
            qa_base_entry.get("baseline"),
            allowlist=qa_base_entry.get("allowlist") or (),
        )
        report["baseline_diff"] = bdiff
        report["ok"] = bdiff["ok"]
        report["issues"] = bdiff["regressions"][:8]
        report["issue_count"] = bdiff["regression_count"]
    # Refresh baselines only when QA passed (never clobber a clean baseline with failed geometry!).
    with _LOCK:
        if report.get("ok", True):
            new_base = {
                rec["name"]: qa.rasterize_orthographic_views(rec["verts"], rec["tris"])
                for rec in mesh_records
            }
            _BASELINES.setdefault(key, {}).update(new_base)
        else:
            # Ensure first-seen objects still record an initial baseline if none existed yet.
            cur_base = _BASELINES.setdefault(key, {})
            for rec in mesh_records:
                if rec["name"] not in cur_base:
                    cur_base[rec["name"]] = qa.rasterize_orthographic_views(rec["verts"], rec["tris"])
        _OPEN_ISSUES[key] = list(report.get("issues") or [])
    return report


def project_baseline_path():
    """Return ``<blend_dir>/.angelo_qa_baseline.json`` when the current .blend file is saved, else None."""
    try:
        import bpy
        fp = getattr(getattr(bpy, "data", None), "filepath", "") or ""
        if fp:
            return os.path.join(os.path.dirname(os.path.abspath(fp)), ".angelo_qa_baseline.json")
    except Exception:
        pass
    return None


def _try_load_project_baseline(session_key):
    path = project_baseline_path()
    if not path or not os.path.isfile(path):
        return None
    try:
        base = _qa().load_qa_baseline(path)
        entry = {"baseline": base, "allowlist": list(base.get("allowlist") or ()), "path": path}
        with _LOCK:
            _QA_BASELINES[str(session_key or "default")] = entry
        return entry
    except Exception:
        return None


def set_qa_baseline(session_key, report_or_baseline, *, allowlist=(), save_to_project=False):
    """Pin an accepted QA issue baseline for regression-only reporting in ``session_key``."""
    key = str(session_key or "default")
    if (
        isinstance(report_or_baseline, dict)
        and report_or_baseline.get("version") == 1
        and isinstance(report_or_baseline.get("issues"), dict)
    ):
        base = dict(report_or_baseline)
    else:
        base = _qa().capture_qa_baseline(report_or_baseline)
    saved_path = None
    if save_to_project:
        p = project_baseline_path()
        if p:
            to_write = dict(base)
            if allowlist:
                to_write["allowlist"] = list(allowlist)
            saved_path = _qa().save_qa_baseline(p, to_write)
    with _LOCK:
        _QA_BASELINES[key] = {
            "baseline": base, "allowlist": list(allowlist or ()),
            **({"path": saved_path} if saved_path else {}),
        }
    return base


def get_qa_baseline(session_key):
    with _LOCK:
        entry = _QA_BASELINES.get(str(session_key or "default"))
        return dict(entry) if entry is not None else None


def clear_qa_baseline(session_key, *, remove_project_file=False):
    """Clear only the accepted QA issue baseline (preserving silhouette baselines)."""
    key = str(session_key or "default")
    with _LOCK:
        entry = _QA_BASELINES.pop(key, None)
    if remove_project_file:
        path = (entry.get("path") if isinstance(entry, dict) else None) or project_baseline_path()
        if path and os.path.isfile(path):
            try:
                os.unlink(path)
            except OSError:
                pass
    return entry is not None


def open_qa_summary(session_key):
    """Compact summary of unresolved visual QA issues for ``turn_context_delta`` injection."""
    with _LOCK:
        issues = list(_OPEN_ISSUES.get(str(session_key or "default")) or ())
    if not issues:
        return None
    return [
        {
            "check": i.get("name"),
            "severity": i.get("severity", "warn"),
            "fix_hint": i.get("fix_hint", ""),
        }
        for i in issues[:6]
    ]


def clear(session_key=None):
    with _LOCK:
        if session_key is None:
            _BASELINES.clear()
            _QA_BASELINES.clear()
            _OPEN_ISSUES.clear()
        else:
            k = str(session_key)
            _BASELINES.pop(k, None)
            _QA_BASELINES.pop(k, None)
            _OPEN_ISSUES.pop(k, None)
