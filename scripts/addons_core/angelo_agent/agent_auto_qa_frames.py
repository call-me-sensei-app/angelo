# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Baseline regression diffing and multi-frame temporal QA sweeps (split from ``agent_auto_qa``)."""

import fnmatch
import json
import math
import os
import tempfile
import time

from . import shared_replace

_SEVERITY_RANK = {"ok": 0, "info": 1, "warn": 2, "error": 3}

# Numeric metrics where HIGHER values are WORSE.
_HIGHER_IS_WORSE = (
    "max_depth_m",
    "p95_stretch",
    "flipped_uv_ratio",
    "zero_area_uv_ratio",
    "inward_face_ratio",
    "floating_count",
)


def _issue_badness(issue):
    """Extract comparable numeric badness dictionary from a QA issue."""
    measured = issue.get("measured") if isinstance(issue.get("measured"), dict) else {}
    out = {}
    for k in _HIGHER_IS_WORSE:
        v = measured.get(k)
        if isinstance(v, (int, float)) and math.isfinite(v):
            out[k] = float(v)
    min_iou = measured.get("min_iou")
    if isinstance(min_iou, (int, float)) and math.isfinite(min_iou):
        out["silhouette_drift"] = float(1.0 - float(min_iou))
    return out


def _matches_allowlist(check_name, allowlist):
    if not allowlist:
        return False
    parts = str(check_name or "").split(":")
    obj_parts = parts[2:] if len(parts) >= 3 else [str(check_name or "")]
    for pat in allowlist:
        p = str(pat or "").strip()
        if not p:
            continue
        if fnmatch.fnmatch(str(check_name or ""), p):
            return True
        for op in obj_parts:
            if fnmatch.fnmatch(op, p):
                return True
    return False


def capture_qa_baseline(report, *, meta=None):
    """Capture a JSON-serializable QA baseline snapshot from all failing checks in ``report``."""
    issues = {}
    src_list = []
    if isinstance(report, dict):
        if isinstance(report.get("checks"), list):
            src_list = [c for c in report["checks"] if isinstance(c, dict) and c.get("passed") is False]
        if not src_list:
            src_list = list(report.get("issues") or [])
    for issue in src_list:
        if not isinstance(issue, dict):
            continue
        name = str(issue.get("name") or "")
        if not name:
            continue
        issues[name] = {
            "severity": str(issue.get("severity") or "warn"),
            "metrics": _issue_badness(issue),
            "measured": dict(issue.get("measured") or {}),
        }
    return {
        "version": 1,
        "issues": issues,
        "meta": dict(meta or {}),
    }


def save_qa_baseline(path, baseline):
    """Atomically write a QA baseline JSON file to ``path`` (thread-safe unique temp file)."""
    target = os.path.abspath(str(path))
    parent = os.path.dirname(target) or "."
    os.makedirs(parent, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=parent, prefix=".angelo_qa_base_", suffix=".tmp", delete=False,
        ) as fh:
            tmp_path = fh.name
            json.dump(baseline, fh, indent=2, sort_keys=True)
            fh.flush()
        shared_replace.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    return target


def load_qa_baseline(path):
    """Load and validate a QA baseline JSON file."""
    data = json.loads(shared_replace.read_text(str(path), encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("issues"), dict):
        raise ValueError("Invalid QA baseline format: expected dict with 'issues' mapping")
    return data


def diff_qa_report(report, baseline, *, allowlist=(), metric_epsilon=0.05):
    """Compare a QA report against a saved baseline, suppressing unchanged pre-existing issues."""
    base_issues = baseline.get("issues", {}) if isinstance(baseline, dict) else {}
    cur_list = []
    if isinstance(report, dict):
        cur_list = [c for c in (report.get("checks") or []) if isinstance(c, dict) and c.get("passed") is False]
        if not cur_list:
            cur_list = [c for c in (report.get("issues") or []) if isinstance(c, dict)]

    cur_by_name = {}
    for issue in cur_list:
        name = str(issue.get("name") or "")
        if name:
            cur_by_name[name] = issue

    new_issues = []
    worsened_issues = []
    unchanged_suppressed = 0
    allowlisted_suppressed = 0

    for name, issue in cur_by_name.items():
        if _matches_allowlist(name, allowlist):
            allowlisted_suppressed += 1
            continue
        prev = base_issues.get(name)
        if prev is None:
            entry = dict(issue)
            entry["diff_status"] = "new"
            new_issues.append(entry)
            continue

        prev_sev = _SEVERITY_RANK.get(str(prev.get("severity") or "warn"), 2)
        cur_sev = _SEVERITY_RANK.get(str(issue.get("severity") or "warn"), 2)
        reasons = []
        if cur_sev > prev_sev:
            reasons.append(f"severity {prev.get('severity')} -> {issue.get('severity')}")

        prev_metrics = prev.get("metrics") if isinstance(prev.get("metrics"), dict) else {}
        cur_metrics = _issue_badness(issue)
        for mk, cur_v in cur_metrics.items():
            if mk not in prev_metrics:
                continue
            prev_v = float(prev_metrics[mk])
            tol = max(1e-4, abs(prev_v) * float(metric_epsilon))
            if cur_v > prev_v + tol:
                reasons.append(f"{mk} {round(prev_v, 4)} -> {round(cur_v, 4)}")

        if reasons:
            entry = dict(issue)
            entry["diff_status"] = "worsened"
            entry["regression_reasons"] = reasons
            worsened_issues.append(entry)
        else:
            unchanged_suppressed += 1

    resolved = sorted(name for name in base_issues.keys() if name not in cur_by_name)
    regressions = new_issues + worsened_issues
    return {
        "ok": len(regressions) == 0,
        "regression_count": len(regressions),
        "new_count": len(new_issues),
        "worsened_count": len(worsened_issues),
        "unchanged_suppressed": unchanged_suppressed,
        "allowlisted_suppressed": allowlisted_suppressed,
        "resolved_count": len(resolved),
        "resolved": resolved,
        "new_issues": new_issues,
        "worsened_issues": worsened_issues,
        "regressions": regressions,
    }


def is_object_animated(obj):
    """Return True if a Blender object may deform or move across timeline frames."""
    if getattr(obj, "animation_data", None) is not None:
        ad = obj.animation_data
        if getattr(ad, "action", None) is not None or len(getattr(ad, "drivers", ()) or ()) > 0:
            return True
        if len(getattr(ad, "nla_tracks", ()) or ()) > 0:
            return True
    rb = getattr(obj, "rigid_body", None)
    if rb is not None and getattr(rb, "type", "") == "ACTIVE":
        return True
    if len(getattr(obj, "constraints", ()) or ()) > 0:
        return True
    for mod in getattr(obj, "modifiers", ()) or ():
        if getattr(mod, "type", "") in {
            "ARMATURE", "CLOTH", "SOFT_BODY", "FLUID", "COLLISION", "HOOK",
            "LATTICE", "MESH_DEFORM", "SURFACE_DEFORM", "SIMPLE_DEFORM", "WAVE",
            "DISPLACE", "SHRINKWRAP", "CAST", "CURVE", "NODES",
        }:
            return True
    data = getattr(obj, "data", None)
    if data is not None and getattr(data, "shape_keys", None) is not None:
        if getattr(data.shape_keys, "animation_data", None) is not None:
            return True
    parent = getattr(obj, "parent", None)
    if parent is not None:
        return is_object_animated(parent)
    return False


def run_auto_qa_frames(
    scene,
    frames=None,
    *,
    start=None,
    end=None,
    step=1,
    object_names=None,
    baseline=None,
    allowlist=(),
    floor_z=0.0,
    budget_ms=400.0,
):
    """Evaluate multi-frame temporal QA across animated timelines with static BVH4 caching."""
    from .agent_auto_qa import extract_mesh_arrays, run_auto_qa_arrays
    from .deformable_bvh_bridge import try_create_native_bvh4

    t0 = time.perf_counter()
    deadline = t0 + max(20.0, float(budget_ms)) / 1000.0
    if frames is None:
        s = int(scene.frame_start if start is None else start)
        e = int(scene.frame_end if end is None else end)
        st = max(1, int(step))
        frame_list = list(range(s, e + 1, st))
    else:
        frame_list = [int(f) for f in frames]
    if not frame_list:
        frame_list = [int(getattr(scene, "frame_current", 1))]

    name_filter = set(object_names) if object_names else None
    all_meshes = [
        o for o in getattr(scene, "objects", ())
        if getattr(o, "type", "") == "MESH" and (name_filter is None or o.name in name_filter)
    ]
    if not all_meshes:
        return {
            "ok": True, "frames_evaluated": 0, "failing_frames": [],
            "worst_frame": None, "issues": [], "checks": [],
        }

    orig_frame = int(getattr(scene, "frame_current", 1))
    static_objs = [o for o in all_meshes if not is_object_animated(o)]
    anim_objs = [o for o in all_meshes if is_object_animated(o)]
    if not anim_objs:
        frame_list = frame_list[:1]

    static_arrays = {}
    static_bvhs = {}
    worst_by_check = {}
    failing_frames = []
    worst_frame = None
    worst_frame_issues = -1
    frames_done = 0

    try:
        try:
            import bpy
            depsgraph = bpy.context.evaluated_depsgraph_get()
        except Exception:
            depsgraph = None

        for obj in static_objs[:24]:
            arrs = extract_mesh_arrays(obj, depsgraph=depsgraph)
            if arrs is None:
                continue
            static_arrays[obj.name] = arrs
            b4 = try_create_native_bvh4(arrs[0], arrs[1])
            if b4 is not None:
                static_bvhs[obj.name] = b4

        for fr in frame_list:
            if frames_done > 0 and time.perf_counter() > deadline:
                break
            scene.frame_set(fr)
            try:
                import bpy
                depsgraph = bpy.context.evaluated_depsgraph_get()
            except Exception:
                depsgraph = None

            frame_records = []
            sibling_records = []
            for sname, sarr in static_arrays.items():
                sibling_records.append((sname, sarr[0], sarr[1]))
                if frames_done == 0:
                    frame_records.append({"name": sname, "verts": sarr[0], "tris": sarr[1], "loop_uvs": sarr[2]})

            for obj in anim_objs[:16]:
                arrs = extract_mesh_arrays(obj, depsgraph=depsgraph)
                if arrs is None:
                    continue
                frame_records.append({"name": obj.name, "verts": arrs[0], "tris": arrs[1], "loop_uvs": arrs[2]})
                sibling_records.append((obj.name, arrs[0], arrs[1]))

            rem_ms = max(15.0, (deadline - time.perf_counter()) * 1000.0)
            rep = run_auto_qa_arrays(
                frame_records,
                sibling_records=sibling_records,
                floor_z=floor_z,
                budget_ms=rem_ms,
                bvh_cache=static_bvhs,
            )
            frames_done += 1
            f_issues = [c for c in rep.get("checks", []) if c.get("passed") is False]
            if f_issues:
                failing_frames.append(fr)
                if len(f_issues) > worst_frame_issues:
                    worst_frame_issues = len(f_issues)
                    worst_frame = fr
            for chk in rep.get("checks", []):
                cname = chk.get("name")
                if not cname:
                    continue
                prev = worst_by_check.get(cname)
                cand = dict(chk)
                cand["frame"] = fr
                if prev is None:
                    worst_by_check[cname] = cand
                elif prev.get("passed", True) and not cand.get("passed", True):
                    worst_by_check[cname] = cand
                elif not cand.get("passed", True):
                    if sum(_issue_badness(cand).values()) > sum(_issue_badness(prev).values()):
                        worst_by_check[cname] = cand
    finally:
        try:
            scene.frame_set(orig_frame)
        except Exception:
            pass
        for handle in static_bvhs.values():
            try:
                handle.close()
            except Exception:
                pass

    all_checks = list(worst_by_check.values())
    failed = [c for c in all_checks if c.get("passed") is False]
    result = {
        "ok": len(failed) == 0,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "frames_evaluated": frames_done,
        "failing_frames": failing_frames,
        "worst_frame": worst_frame,
        "static_cached_objects": sorted(static_bvhs.keys()),
        "animated_objects": [o.name for o in anim_objs],
        "issue_count": len(failed),
        "checks": all_checks,
        "issues": failed[:12],
    }
    if baseline is not None or allowlist:
        bdiff = diff_qa_report(result, baseline or {"version": 1, "issues": {}}, allowlist=allowlist)
        result["baseline_diff"] = bdiff
        result["ok"] = bdiff["ok"]
    return result
