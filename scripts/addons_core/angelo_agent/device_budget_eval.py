# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Automatic device-budget profile discovery, export warning formatting, and scene/FBX measurement.

Built on ``device_budget`` (doc/angelo/device_budget.rst) without modifying shipped profile JSONs. Pure stdlib at
import; ``bpy`` is accessed lazily only when inspecting a live Blender scene for FBX/scene exports or active paths.
"""

import os
import sys
from pathlib import Path

from . import device_budget

PROFILES_DIR = "device_profiles"
DEFAULT_PROFILE_ID = "phone-ios-60fps"
SKIN_SAMPLE = 20_000


def _shipped_profiles_dir():
    return Path(__file__).resolve().parent / PROFILES_DIR


def _default_config_profiles_dir(environ=None, platform=None, home=None):
    """Cross-platform user config ``device_profiles/`` folder (macOS, Windows, Linux)."""
    if environ is None and platform is None and home is None:
        bpy_mod = sys.modules.get("bpy")
        if bpy_mod is not None:
            try:
                cfg = bpy_mod.utils.user_resource("CONFIG")
                if cfg:
                    return Path(cfg) / PROFILES_DIR
            except Exception:  # noqa: BLE001
                pass
    from . import cli_client
    return cli_client.default_state_directory(environ=environ, platform=platform, home=home).parent / PROFILES_DIR


def _default_project_profiles_dir():
    bpy_mod = sys.modules.get("bpy")
    filepath = getattr(getattr(bpy_mod, "data", None), "filepath", "") if bpy_mod is not None else ""
    return (Path(filepath).resolve().parent / PROFILES_DIR) if filepath else None


def _as_profiles_folder(folder):
    path = Path(folder)
    return path if path.name == PROFILES_DIR else path / PROFILES_DIR


def profile_folders(project_dir=None, config_dir=None, *, environ=None, platform=None, home=None):
    """Ordered profile search folders (lowest -> highest precedence): shipped, user config, project."""
    candidates = [
        _shipped_profiles_dir(),
        _as_profiles_folder(config_dir) if config_dir is not None else _default_config_profiles_dir(
            environ=environ, platform=platform, home=home,
        ),
    ]
    proj = _as_profiles_folder(project_dir) if project_dir is not None else _default_project_profiles_dir()
    if proj is not None:
        candidates.append(proj)
    ordered, seen = [], set()
    for folder in candidates:
        key = os.path.normcase(os.path.abspath(os.fspath(folder)))
        if key not in seen:
            seen.add(key)
            ordered.append(str(folder))
    return ordered


def _has_budget_limits(profile):
    budgets = profile.get("budgets") or {}
    return any(value is not None for value in budgets.values()) or profile.get("max_texture_size") is not None


def load_profiles_with_origin(project_dir=None, config_dir=None, *, environ=None, platform=None, home=None):
    """Return ``(profiles, problems, custom_ids)`` with ``custom_ids`` ordered highest-precedence first."""
    folders = profile_folders(project_dir=project_dir, config_dir=config_dir,
                              environ=environ, platform=platform, home=home)
    profiles, problems = device_budget.load_profiles(folders)
    custom_ids = []
    for folder in reversed(folders[1:]):
        layer, _ = device_budget.load_profiles([folder])
        for pid in sorted(layer):
            if pid not in custom_ids:
                custom_ids.append(pid)
    return profiles, problems, custom_ids


def has_configured_profile(project_dir=None, config_dir=None, *, environ=None, platform=None, home=None):
    """Whether any user/project profile defines at least one non-null budget or ``max_texture_size``."""
    profiles, _problems, custom_ids = load_profiles_with_origin(
        project_dir=project_dir, config_dir=config_dir, environ=environ, platform=platform, home=home,
    )
    return any(_has_budget_limits(profiles[pid]) for pid in custom_ids if pid in profiles)


def _select_profile(profiles, custom_ids, *, profile_id=None, environ=None):
    env = os.environ if environ is None else environ
    wanted = profile_id or str(env.get("ANGELO_DEVICE_PROFILE", "") or "").strip() or None
    if wanted is not None:
        return profiles.get(wanted), wanted
    for pid in custom_ids:
        if pid in profiles and _has_budget_limits(profiles[pid]):
            return profiles[pid], pid
    for pid in sorted(profiles):
        if _has_budget_limits(profiles[pid]):
            return profiles[pid], pid
    if DEFAULT_PROFILE_ID in profiles:
        return profiles[DEFAULT_PROFILE_ID], DEFAULT_PROFILE_ID
    if profiles:
        first = sorted(profiles)[0]
        return profiles[first], first
    return None, None


def _apply_overrides(profile, budget_overrides):
    if not budget_overrides:
        return device_budget.validate_profile(profile)
    if not isinstance(budget_overrides, dict):
        raise device_budget.ProfileError("budget_overrides must be an object")
    cloned, budgets = dict(profile), dict(profile.get("budgets") or {})
    for key, value in budget_overrides.items():
        if key in ("max_texture_size", "passes_per_primitive", "fps"):
            cloned[key] = value
        else:
            budgets[key] = value
    cloned["budgets"] = budgets
    return device_budget.validate_profile(cloned)


def _format_contributors(contributors):
    parts = []
    for item in (contributors or ())[:3]:
        name = item.get("name") or (f"image[{item['index']}]" if item.get("index") is not None else "texture")
        dims = f"{item.get('width', 0)}x{item.get('height', 0)}"
        fmt = item.get("format", "")
        mb = round(float(item.get("bytes", 0)) / 2 ** 20, 2)
        parts.append(f"{name} ({dims} {fmt}, {mb} MiB)" if fmt else f"{name} ({dims})")
    return ", ".join(parts)


def _measured_summary(report):
    rows = {row["metric"]: row["value"] for row in report.get("rows") or ()}
    return (f"{rows.get('triangles', 0)} tris, {rows.get('draw_calls', 0)} draw calls, "
            f"{rows.get('texture_memory_mb', 0)} MiB GPU textures, {rows.get('file_mb', 0)} MiB file")


def _findings_from_report(report):
    profile_id, profile_name = report["profile"], report["name"]
    if report["passed"] is None:
        summary = _measured_summary(report)
        return [{
            "code": "device_budget_unset", "severity": "info", "subject": profile_id,
            "message": (f"Device profile '{profile_name}' ({profile_id}) has no budgets set (all limits are null). "
                        f"Measured: {summary}. Copy a profile JSON into your project or config {PROFILES_DIR}/ "
                        "folder and set target budgets to enable pass/fail checks."),
            "facts": {"looked_for": f"team budget limits in {PROFILES_DIR}/*.json",
                      "found": summary, "profile": profile_id},
        }]
    findings = []
    for row in report["rows"]:
        if row["passed"] is not False:
            continue
        metric, value, budget, unit = row["metric"], row["value"], row["budget"], row["unit"]
        ratio_text = f", {row['ratio']}x" if row.get("ratio") is not None else ""
        msg = (f"Device budget exceeded for '{profile_name}' ({profile_id}): "
               f"{metric} is {value} {unit} (limit {budget} {unit}{ratio_text}).")
        if (contrib_text := _format_contributors(row.get("contributors"))):
            msg += f" Top contributors: {contrib_text}."
        findings.append({
            "code": "device_budget_exceeded", "severity": "warn", "subject": metric, "message": msg,
            "facts": {"looked_for": f"<= {budget} {unit} ({profile_name})", "found": f"{value} {unit}",
                      "metric": metric, "value": value, "budget": budget, "ratio": row.get("ratio"),
                      "profile": profile_id, "contributors": list(row.get("contributors") or ())},
        })
    oversize, limit = report.get("oversize_textures") or [], report.get("max_texture_size")
    if oversize and limit:
        shown = _format_contributors(oversize[:device_budget.TOP])
        findings.append({
            "code": "device_budget_exceeded", "severity": "warn", "subject": "max_texture_size",
            "message": (f"Device texture size limit exceeded for '{profile_name}' ({profile_id}): "
                        f"{len(oversize)} texture(s) exceed max_texture_size={limit}px. Top contributors: {shown}."),
            "facts": {"looked_for": f"<= {limit}px per side ({profile_name})", "found": shown,
                      "metric": "max_texture_size", "value": max(max(t["width"], t["height"]) for t in oversize),
                      "budget": limit, "profile": profile_id, "contributors": list(oversize[:device_budget.TOP])},
        })
    return findings


def evaluate_measured(measured, *, profile_id=None, budget_overrides=None, project_dir=None, config_dir=None,
                      environ=None, platform=None, home=None):
    """Evaluate a ``device_budget.measure_bytes`` or ``measure_scene_objects`` dict against a device profile."""
    profiles, problems, custom_ids = load_profiles_with_origin(
        project_dir=project_dir, config_dir=config_dir, environ=environ, platform=platform, home=home,
    )
    profile, selected_id = _select_profile(profiles, custom_ids, profile_id=profile_id, environ=environ)
    if profile is None:
        return {
            "profile_id": selected_id or "", "profile_name": "", "passed": None, "status": "no_budget_set",
            "findings": [{
                "code": "device_budget_profile_missing", "severity": "warn" if selected_id else "info",
                "subject": selected_id or "device_profile",
                "message": f"Device profile '{selected_id}' was not found. Available: {', '.join(sorted(profiles)) or 'none'}.",
                "facts": {"looked_for": selected_id or "device profile", "found": "missing"},
            }],
            "report": None, "problems": problems,
        }
    report = device_budget.check(measured, _apply_overrides(profile, budget_overrides))
    status = "no_budget_set" if report["passed"] is None else ("pass" if report["passed"] else "over_budget")
    return {
        "profile_id": report["profile"], "profile_name": report["name"], "passed": report["passed"],
        "status": status, "findings": _findings_from_report(report), "report": report, "problems": problems,
    }


def evaluate_glb_export(raw_bytes, *, profile_id=None, budget_overrides=None, project_dir=None, config_dir=None,
                        environ=None, platform=None, home=None):
    """Measure binary GLB/VRM bytes and evaluate them against the selected device budget profile."""
    return evaluate_measured(
        device_budget.measure_bytes(raw_bytes), profile_id=profile_id, budget_overrides=budget_overrides,
        project_dir=project_dir, config_dir=config_dir, environ=environ, platform=platform, home=home,
    )


def _infer_texture_roles(node):
    roles, seen = set(), set()
    pending = [(lk, 0) for out in (getattr(node, "outputs", None) or ()) for lk in (getattr(out, "links", None) or ())]
    while pending:
        link, depth = pending.pop()
        target, sock = getattr(link, "to_node", None), getattr(link, "to_socket", None)
        if target is None or depth > 4:
            continue
        t_type = str(getattr(target, "type", "") or "").upper()
        s_name = str(getattr(sock, "name", "") or "").lower()
        if t_type in ("NORMAL_MAP", "BUMP") or "normal" in s_name or "bump" in s_name:
            roles.add("normal")
        elif "base color" in s_name or s_name == "color":
            roles.add("base_color")
        elif "roughness" in s_name or "metallic" in s_name:
            roles.add("metallic_roughness")
        elif "emission" in s_name:
            roles.add("emissive")
        elif "occlusion" in s_name or s_name == "ao":
            roles.add("occlusion")
        elif id(target) not in seen:
            seen.add(id(target))
            for nxt_out in (getattr(target, "outputs", None) or ()):
                pending.extend((lk, depth + 1) for lk in (getattr(nxt_out, "links", None) or ()))
    return sorted(roles) if roles else ["other"]


def _armature_bone_count(arm_obj):
    bones = getattr(getattr(arm_obj, "data", None), "bones", None) or ()
    deform = [b for b in bones if getattr(b, "use_deform", True)]
    return len(deform) if deform else len(bones)


def _find_deform_armature(obj):
    for mod in (getattr(obj, "modifiers", None) or ()):
        if getattr(mod, "type", "") == "ARMATURE" and getattr(mod, "object", None) is not None:
            return mod.object
    parent = getattr(obj, "parent", None)
    return parent if (parent is not None and getattr(parent, "type", "") == "ARMATURE") else None


def _action_fcurves(action):
    if (fcurves := getattr(action, "fcurves", None)):
        return list(fcurves)
    return [fc for layer in (getattr(action, "layers", None) or ())
            for strip in (getattr(layer, "strips", None) or ())
            for bag in (getattr(strip, "channelbags", None) or ())
            for fc in (getattr(bag, "fcurves", None) or ())]


def _collect_actions(obj, seen_actions):
    anim = getattr(obj, "animation_data", None)
    if anim is None:
        return
    if (act := getattr(anim, "action", None)) is not None:
        seen_actions[id(act)] = act
    for track in (getattr(anim, "nla_tracks", None) or ()):
        for strip in (getattr(track, "strips", None) or ()):
            if (s_act := getattr(strip, "action", None)) is not None:
                seen_actions[id(s_act)] = s_act


def _collect_material_textures(mats, seen_materials, images_by_key):
    for mat in mats:
        if mat is None:
            continue
        seen_materials.add(getattr(mat, "name", None) or id(mat))
        tree = getattr(mat, "node_tree", None)
        for node in (getattr(tree, "nodes", None) or ()):
            if getattr(node, "type", "") != "TEX_IMAGE" or (img := getattr(node, "image", None)) is None:
                continue
            size = getattr(img, "size", (0, 0)) or (0, 0)
            w, h = (int(size[0]), int(size[1])) if len(size) >= 2 else (0, 0)
            if w <= 0 or h <= 0:
                continue
            img_name = str(getattr(img, "name", "") or f"image_{len(images_by_key)}")
            img_bytes = int(getattr(getattr(img, "packed_file", None), "size", 0) or 0)
            roles = _infer_texture_roles(node)
            entry = images_by_key.get(img_name)
            if entry is None:
                images_by_key[img_name] = {"name": img_name, "mime": "", "bytes": img_bytes,
                                           "width": w, "height": h, "roles": set(roles)}
            else:
                entry["width"], entry["height"] = max(entry["width"], w), max(entry["height"], h)
                entry["bytes"] = max(entry["bytes"], img_bytes)
                entry["roles"].update(roles)


def _measure_influences(obj, arm, verts):
    v_count = len(verts)
    if v_count <= 0:
        return 0
    arm_bones = getattr(getattr(arm, "data", None), "bones", None) or ()
    deform_names = {b.name for b in arm_bones if getattr(b, "use_deform", True)}
    vgroups = getattr(obj, "vertex_groups", None) or ()
    allowed = {g.index for g in vgroups if not deform_names or g.name in deform_names}
    if not allowed:
        return 0
    best, step = 0, max(1, v_count // SKIN_SAMPLE)
    for vi in range(0, v_count, step):
        cnt = sum(1 for g in (getattr(verts[vi], "groups", None) or ()) if g.group in allowed and float(g.weight) > 0.0)
        if cnt > best:
            best = cnt
    return best


def measure_scene_objects(objects, *, file_bytes=0, depsgraph=None):
    """Blender-side equivalent of ``device_budget.measure_bytes`` for FBX and non-GLB scene exports."""
    triangles = vertices = draw_calls = mesh_count = max_influences = 0
    largest_morphs = total_morphs = morph_vertices = 0
    skins, seen_materials, images_by_key, seen_actions = {}, set(), {}, {}
    for obj in (objects or ()):
        if obj is None:
            continue
        _collect_actions(obj, seen_actions)
        obj_type = getattr(obj, "type", "")
        if obj_type == "ARMATURE":
            skins[id(obj)] = _armature_bone_count(obj)
            continue
        if obj_type != "MESH":
            continue
        mesh_count += 1
        eval_owner, temp_mesh, mesh = None, None, getattr(obj, "data", None)
        if depsgraph is not None and hasattr(obj, "evaluated_get"):
            try:
                eval_owner = obj.evaluated_get(depsgraph)
                temp_mesh = eval_owner.to_mesh()
                if temp_mesh is not None:
                    mesh = temp_mesh
            except Exception:  # noqa: BLE001
                eval_owner = temp_mesh = None
        try:
            if mesh is None:
                continue
            verts = getattr(mesh, "vertices", None) or ()
            v_count = len(verts)
            vertices += v_count
            loop_tris = getattr(mesh, "loop_triangles", None)
            polys = getattr(mesh, "polygons", None) or ()
            if loop_tris:
                m_tris = len(loop_tris)
            else:
                m_tris = sum(max((getattr(p, "loop_total", None) if getattr(p, "loop_total", None) is not None
                                  else len(getattr(p, "vertices", ()) or ())) - 2, 0) for p in polys)
            triangles += m_tris
            used_slots = {idx for p in polys if (idx := getattr(p, "material_index", None)) is not None}
            slots = getattr(obj, "material_slots", None) or ()
            mesh_mats = getattr(mesh, "materials", None) or ()
            if m_tris > 0 or v_count > 0:
                draw_calls += max(1, len(used_slots) or len(slots) or len(mesh_mats))
            mats = [getattr(s, "material", None) for s in slots] if slots else list(mesh_mats)
            _collect_material_textures(mats, seen_materials, images_by_key)
            if (arm := _find_deform_armature(obj)) is not None:
                skins[id(arm)] = _armature_bone_count(arm)
                max_influences = max(max_influences, _measure_influences(obj, arm, verts))
            sk = getattr(mesh, "shape_keys", None) or getattr(getattr(obj, "data", None), "shape_keys", None)
            m_morphs = max(0, len(getattr(sk, "key_blocks", None) or ()) - 1)
            largest_morphs = max(largest_morphs, m_morphs)
            total_morphs += m_morphs
            morph_vertices += m_morphs * v_count
        finally:
            if eval_owner is not None and temp_mesh is not None:
                try: eval_owner.to_mesh_clear()
                except Exception: pass  # noqa: BLE001

    images = [{"index": i, "name": r["name"], "mime": r["mime"], "bytes": r["bytes"],
               "width": r["width"], "height": r["height"], "roles": sorted(r["roles"])}
              for i, k in enumerate(sorted(images_by_key)) for r in (images_by_key[k],)]
    anim_channels = anim_keyframes = anim_bytes = 0
    for act in seen_actions.values():
        curves = _action_fcurves(act)
        anim_channels += len(curves)
        for fc in curves:
            kfs = len(getattr(fc, "keyframe_points", None) or ())
            anim_keyframes += kfs
            anim_bytes += kfs * 8
    return {
        "bytes": int(file_bytes), "environment_bytes": 0, "triangles": triangles, "vertices": vertices,
        "draw_calls": draw_calls, "meshes": mesh_count, "materials": len(seen_materials),
        "textures": {"count": len(images), "bytes": sum(img["bytes"] for img in images),
                     "largest": max((max(img["width"], img["height"]) for img in images), default=0), "images": images},
        "bones": {"largest_skin": max(skins.values(), default=0), "skins": len(skins)},
        "influences": max_influences,
        "morph_targets": {"largest_mesh": largest_morphs, "total": total_morphs, "vertices": morph_vertices},
        "animation_memory": {"clips": len(seen_actions), "channels": anim_channels, "keyframes": anim_keyframes,
                             "decoded_bytes": anim_bytes, "decoded_mb": round(anim_bytes / 2 ** 20, 3)},
        "extensions_required": [], "extensions_used": [],
    }


def evaluate_scene_export(objects, *, file_bytes=0, depsgraph=None, profile_id=None, budget_overrides=None,
                          project_dir=None, config_dir=None, environ=None, platform=None, home=None):
    """Measure scene objects for FBX/non-GLB export and evaluate against a device budget profile."""
    return evaluate_measured(
        measure_scene_objects(objects, file_bytes=file_bytes, depsgraph=depsgraph),
        profile_id=profile_id, budget_overrides=budget_overrides,
        project_dir=project_dir, config_dir=config_dir, environ=environ, platform=platform, home=home,
    )


def warning_findings(evaluation):
    """Return only ``device_budget_exceeded`` warning findings from an evaluation result."""
    if not isinstance(evaluation, dict):
        return []
    return [f for f in (evaluation.get("findings") or ()) if f.get("code") == "device_budget_exceeded"]


def evaluate_export_artifact(path, fmt, objects=(), params=None, *, raw_bytes=None, depsgraph=None):
    """Evaluate a written GLB/VRM or FBX export artifact; returns evaluation dict or None for unsupported formats."""
    params = params if isinstance(params, dict) else {}
    norm_fmt, suffix = str(fmt or "").upper(), (Path(path).suffix.lower() if path else "")
    kw = {k: params.get(k) for k in ("budget_overrides", "project_dir", "config_dir")}
    kw["profile_id"] = params.get("device_profile")
    if norm_fmt in ("GLB", "VRM", "VRM0") or (norm_fmt == "GLTF" and suffix == ".glb") or suffix in (".glb", ".vrm"):
        return evaluate_glb_export(raw_bytes if raw_bytes is not None else Path(path).read_bytes(), **kw)
    if norm_fmt == "FBX" or suffix == ".fbx":
        fsize = len(raw_bytes) if raw_bytes is not None else (os.path.getsize(path) if path and os.path.isfile(path) else 0)
        return evaluate_scene_export(objects, file_bytes=fsize, depsgraph=depsgraph, **kw)
    return None
