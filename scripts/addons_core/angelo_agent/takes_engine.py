# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive Takes & Render Overrides engine for Blender 5.3 (JSON in ``scene['angelo_takes_v1']``)."""

import fnmatch
import os
import time

try:
    import bpy
except ImportError:
    bpy = None

from .takes_review import write_review_sheet
from .takes_spec import (
    CLAY_MATERIAL_TITLE, CLAY_MATERIAL_TOKEN, COLOR_PRESET_TARGETS, TAKES_PROP,
    build_take_record, confine_batch_output_dir, default_batch_output_root as _spec_default_batch_root,
    default_store, diff_scene_snapshots, format_unknown_take, normalize_override_rules, parse_store,
    plan_batch_render, sanitize_output_suffix, sanitize_take_name, serialize_store,
    summarize_take_overrides,
)


def default_batch_output_root():
    """Return Angelo's writable scratch root in Blender, falling back to temp outside Blender."""
    if bpy is not None:
        try:
            from . import private_roots
            return (private_roots.scratch_root() / "angelo-takes").resolve()
        except (ImportError, OSError, ValueError):
            pass
    return _spec_default_batch_root()


def _iter_scene_collections(root):
    seen, stack = set(), list(getattr(root, "children", ()))
    while stack:
        col = stack.pop(0)
        if col.name not in seen:
            seen.add(col.name)
            yield col
            stack.extend(getattr(col, "children", ()))


def _world_bg(world):
    if world is None or not getattr(world, "use_nodes", False) or world.node_tree is None:
        return None
    return next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)


def _read_world_state(scene):
    if (world := getattr(scene, "world", None)) is None:
        return {"has_world": False, "strength": None, "color": None}
    if (bg := _world_bg(world)) is not None:
        c = bg.inputs["Color"].default_value
        return {"has_world": True, "strength": float(bg.inputs["Strength"].default_value),
                "color": [round(float(c[i]), 6) for i in range(4)]}
    c = getattr(world, "color", (0.05, 0.05, 0.05))
    return {"has_world": True, "strength": 1.0, "color": [round(float(c[i]), 6) for i in range(3)] + [1.0]}


def _apply_world_state(scene, strength, color):
    if (world := getattr(scene, "world", None)) is None:
        return
    has_rgb = color is not None and len(color) >= 3
    if (bg := _world_bg(world)) is not None:
        if strength is not None:
            bg.inputs["Strength"].default_value = float(strength)
        if has_rgb:
            bg.inputs["Color"].default_value = tuple(float(color[i]) for i in range(3)) + (float(color[3]) if len(color) > 3 else 1.0,)
    elif has_rgb:
        world.color = tuple(float(color[i]) for i in range(3))


def _set_render_engine(scene, engine_name):
    if not engine_name or engine_name == "KEEP":
        return
    cands = {"BLENDER_EEVEE": ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"),
             "BLENDER_EEVEE_NEXT": ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE")}.get(engine_name, (engine_name,))
    for cand in cands:
        try:
            scene.render.engine = cand
            return
        except TypeError:
            pass


def _read_samples(scene):
    if scene.render.engine == "CYCLES" and hasattr(scene, "cycles"):
        return int(scene.cycles.samples)
    return int(scene.eevee.taa_render_samples) if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples") else 64


def _set_samples(scene, samples):
    if samples is None:
        return
    val = max(1, int(samples))
    if scene.render.engine == "CYCLES" and hasattr(scene, "cycles"):
        scene.cycles.samples = val
    elif hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = val


def _apply_color_management(scene, view_transform, look, exposure=None):
    vs = scene.view_settings
    for attr, val in (("view_transform", view_transform), ("look", look)):
        if val:
            try:
                setattr(vs, attr, val)
            except TypeError:
                pass
    if exposure is not None and hasattr(vs, "exposure"):
        vs.exposure = float(exposure)


def _ensure_clay_material(track_id=None):
    mat = bpy.data.materials.get(CLAY_MATERIAL_TITLE)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(CLAY_MATERIAL_TITLE)
    if callable(track_id):
        track_id(mat)
    mat.use_nodes = True
    if mat.node_tree is not None:
        tree = mat.node_tree
        tree.nodes.clear()
        bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.inputs["Base Color"].default_value = (0.66, 0.65, 0.63, 1.0)
        bsdf.inputs["Roughness"].default_value, bsdf.inputs["Metallic"].default_value = 0.78, 0.0
        tree.links.new(bsdf.outputs["BSDF"], tree.nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
    from . import material_display_sync
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def _slot_specs(obj):
    return [{"link": str(getattr(s, "link", "DATA")), "material": s.material.name if s.material else None}
            for s in obj.material_slots]


def _mesh_material_snapshot(scene):
    return {o.name: _slot_specs(o) for o in scene.objects if o.type in {"MESH", "CURVE", "SURFACE", "FONT"}}


def _restore_object_materials(scene, mat_snap, *, only_objects=None, added_slot_objects=None):
    """Restore per-slot link & material ONLY for objects touched by Takes without popping user-added slots."""
    if not isinstance(mat_snap, dict):
        return
    target_names = set(only_objects) if only_objects is not None else set(mat_snap.keys())
    if not target_names:
        return
    added_slots, data_pop_zero = set(added_slot_objects or ()), set()
    for obj_name in target_names & mat_snap.keys():
        obj = scene.objects.get(obj_name)
        if obj is None or obj.data is None or not hasattr(obj.data, "materials"):
            continue
        specs = list(mat_snap[obj_name] or ())
        while len(obj.material_slots) < len(specs):
            obj.data.materials.append(None)
        for idx, spec in enumerate(specs[:len(obj.material_slots)]):
            slot = obj.material_slots[idx]
            orig_link, mname = (str(spec.get("link") or "DATA"), spec.get("material")) if isinstance(spec, dict) else ("DATA", spec)
            if hasattr(slot, "link") and slot.link != orig_link:
                if slot.link == "OBJECT":
                    slot.material = None
                slot.link = orig_link
            slot.material = bpy.data.materials.get(mname) if mname else None
        for idx in range(len(specs), len(obj.material_slots)):
            slot = obj.material_slots[idx]
            if hasattr(slot, "link") and slot.link == "OBJECT":
                slot.material, slot.link = None, "DATA"
        if len(specs) == 0 and obj_name in added_slots:
            data_pop_zero.add(obj.data)
    for mesh_data in data_pop_zero:
        if (hasattr(mesh_data.materials, "pop") and len(mesh_data.materials) == 1 and mesh_data.materials[0] is None
                and all(o.name in added_slots for o in scene.objects if getattr(o, "data", None) is mesh_data)):
            mesh_data.materials.pop()


def _light_state_snapshot(scene):
    return {
        o.name: {"energy": round(float(getattr(o.data, "energy", 10.0)), 6),
                 "color": [round(float(getattr(o.data, "color", (1.0, 1.0, 1.0))[i]), 6) for i in range(3)]}
        for o in scene.objects if o.type == "LIGHT" and getattr(o, "data", None) is not None
    }


def _apply_light_overrides(scene, light_overrides):
    if not isinstance(light_overrides, dict):
        return 0
    count = 0
    for obj_name, spec in light_overrides.items():
        obj = scene.objects.get(obj_name)
        if obj is None or obj.type != "LIGHT" or getattr(obj, "data", None) is None or not isinstance(spec, dict):
            continue
        changed = False
        if spec.get("energy") is not None:
            obj.data.energy, changed = float(spec["energy"]), True
        if isinstance((col := spec.get("color")), (list, tuple)) and len(col) >= 3:
            obj.data.color, changed = (float(col[0]), float(col[1]), float(col[2])), True
        count += int(changed)
    return count


def _restore_object_visibility(scene, vis_snap):
    for obj_name, pair in (vis_snap.items() if isinstance(vis_snap, dict) else ()):
        if (obj := scene.objects.get(obj_name)) is not None and isinstance(pair, (list, tuple)) and len(pair) >= 2:
            obj.hide_viewport, obj.hide_render = bool(pair[0]), bool(pair[1])


def capture_base_state(scene):
    """Capture the exact non-overridden Base scene snapshot."""
    w = _read_world_state(scene)
    return {
        "camera": scene.camera.name if scene.camera is not None else None,
        "world_strength": w["strength"], "world_color": w["color"],
        "view_transform": str(scene.view_settings.view_transform), "look": str(scene.view_settings.look),
        "exposure": round(float(getattr(scene.view_settings, "exposure", 0.0)), 6),
        "frame_start": int(scene.frame_start), "frame_end": int(scene.frame_end),
        "render_engine": str(scene.render.engine), "samples": _read_samples(scene),
        "collection_visibility": {c.name: [bool(c.hide_viewport), bool(c.hide_render)] for c in _iter_scene_collections(scene.collection)},
        "object_visibility": {o.name: [bool(o.hide_viewport), bool(o.hide_render)] for o in scene.objects},
        "object_materials": _mesh_material_snapshot(scene), "lights": _light_state_snapshot(scene),
    }


def load_store(scene):
    return parse_store(raw) if (raw := scene.get(TAKES_PROP)) else default_store()


def save_store(scene, store):
    norm = parse_store(store)
    scene[TAKES_PROP] = serialize_store(norm)
    return norm


def ensure_base_captured(scene, store):
    if not store.get("base"):
        store["base"] = capture_base_state(scene)
    return store


def _apply_scene_basics(scene, state, *, is_base=False, applied=None):
    """Apply camera, world, lights, color management, frames, engine, samples, and object visibility."""
    rec = applied.append if applied is not None else (lambda _tag: None)
    cam_name = state.get("camera")
    if (cam_obj := scene.objects.get(cam_name) if cam_name else None) is not None and cam_obj.type == "CAMERA":
        scene.camera = cam_obj
        rec("camera")
    elif is_base and cam_name is None:
        scene.camera = None
    if is_base or state.get("world_strength") is not None or state.get("world_color") is not None:
        _apply_world_state(scene, state.get("world_strength"), state.get("world_color"))
        rec("world")
    if (lights := state.get("lights" if is_base else "light_overrides")) and (n_lights := _apply_light_overrides(scene, lights)):
        rec(f"lights({n_lights})")
    vt, lk = COLOR_PRESET_TARGETS.get(state.get("color_preset", "KEEP"), (None, None))
    vt, lk = state.get("view_transform") or vt, state.get("look") if state.get("look") is not None else lk
    if is_base or vt or lk or state.get("exposure") is not None:
        _apply_color_management(scene, vt, lk, exposure=state.get("exposure"))
        rec("color_management")
    if obj_vis := state.get("object_visibility"):
        _restore_object_visibility(scene, obj_vis)
        rec(f"object_visibility({len(obj_vis)})")
    for attr in ("frame_start", "frame_end"):
        if state.get(attr) is not None:
            setattr(scene, attr, int(state[attr]))
            rec(attr)
    if state.get("render_engine") and state["render_engine"] != "KEEP":
        _set_render_engine(scene, state["render_engine"])
        rec("render_engine")
    if state.get("samples") is not None:
        _set_samples(scene, state["samples"])
        rec("samples")


def restore_base_state(scene, store=None):
    """Restore every captured Base scene property cleanly and clear active_take."""
    store = load_store(scene) if store is None else store
    base = store.get("base")
    if isinstance(base, dict):
        _apply_scene_basics(scene, base, is_base=True)
        col_vis = base.get("collection_visibility") or {}
        for col in _iter_scene_collections(scene.collection):
            if col.name in col_vis:
                col.hide_viewport, col.hide_render = bool(col_vis[col.name][0]), bool(col_vis[col.name][1])
        if touched := (store.get("material_touched") or []):
            _restore_object_materials(scene, base.get("object_materials"), only_objects=touched,
                                      added_slot_objects=store.get("material_added_slots") or [])
    store["material_touched"], store["material_added_slots"], store["active_take"] = [], [], None
    save_store(scene, store)
    return store


def _assign_material_to_objs(objs, mat, *, store=None):
    """Assign override material via ``obj.material_slots`` (OBJECT link) and record touched objects in ``store``."""
    count = 0
    is_st = isinstance(store, dict)
    base_mats = (store.get("base") or {}).get("object_materials") if is_st else None
    touched = store.setdefault("material_touched", []) if is_st else None
    added = store.setdefault("material_added_slots", []) if is_st else None
    for obj in objs:
        if obj.data is None or not hasattr(obj.data, "materials"):
            continue
        if isinstance(base_mats, dict) and obj.name not in base_mats:
            base_mats[obj.name] = _slot_specs(obj)
        if touched is not None and obj.name not in touched:
            touched.append(obj.name)
        if len(obj.material_slots) == 0:
            obj.data.materials.append(None)
            if added is not None and obj.name not in added:
                added.append(obj.name)
        if len(obj.material_slots) == 0:
            obj.data.materials[0] = mat
        else:
            for slot in obj.material_slots:
                if hasattr(slot, "link"):
                    slot.link = "OBJECT"
                slot.material = mat
        count += 1
    return count


def _resolve_override_mat(mat_token, track_id=None):
    if not mat_token:
        return None
    return _ensure_clay_material(track_id=track_id) if mat_token == CLAY_MATERIAL_TOKEN else bpy.data.materials.get(mat_token)


def _apply_override_rules(scene, raw_rules, track_id=None, warnings=None, *, store=None):
    hits = 0
    for rule in normalize_override_rules(raw_rules):
        pat, otype, col_filter = rule["pattern"], rule["object_type"], rule["collection"]
        matched = [obj for obj in scene.objects
                   if (otype == "ANY" or obj.type == otype) and fnmatch.fnmatch(obj.name, pat)
                   and (not col_filter or any(c.name == col_filter for c in obj.users_collection))]
        if not matched:
            continue
        if rule["action"] in ("HIDE", "SHOW"):
            hide = rule["action"] == "HIDE"
            for obj in matched:
                obj.hide_viewport = obj.hide_render = hide
            hits += len(matched)
        elif rule["action"] == "MATERIAL":
            if (mat := _resolve_override_mat(rule["material_name"], track_id=track_id)) is not None:
                hits += _assign_material_to_objs(matched, mat, store=store)
            elif isinstance(warnings, list):
                warnings.append(f"Rule override material {rule['material_name']!r} not found")
    return hits


def apply_take(scene, take_name, track_id=None):
    """Activate ``take_name`` non-destructively (always restoring Base first to prevent bleed)."""
    store = ensure_base_captured(scene, load_store(scene))
    take = _require_take(store, take_name)
    restore_base_state(scene, store)
    applied, warnings = [], []
    _apply_scene_basics(scene, take, is_base=False, applied=applied)
    if hidden := set(take.get("hidden_collections") or ()):
        for col in _iter_scene_collections(scene.collection):
            if col.name in hidden:
                col.hide_viewport = col.hide_render = True
        applied.append("collections")
    if take.get("override_material"):
        if (mat := _resolve_override_mat(take["override_material"], track_id=track_id)) is None:
            warnings.append(f"Override material {take['override_material']!r} not found")
        else:
            target_names = take.get("override_objects") or ()
            objs = ([o for n in target_names if (o := scene.objects.get(n)) is not None]
                    if target_names else [o for o in scene.objects if o.type == "MESH"])
            if n_mat := _assign_material_to_objs(objs, mat, store=store):
                applied.append(f"material_override({n_mat})")
    if take.get("override_rules") and (n_rules := _apply_override_rules(scene, take["override_rules"], track_id=track_id, warnings=warnings, store=store)):
        applied.append(f"override_rules({n_rules})")
    store["active_take"] = take_name
    save_store(scene, store)
    return {"active_take": take_name, "applied": applied, "applied_count": len(applied), "warnings": warnings, "take": dict(take)}


def _require_take(store, name):
    if name not in store["takes"]:
        raise KeyError(format_unknown_take(store, name))
    return store["takes"][name]


def create_or_update_take(scene, name, overrides=None, marked=None, output_suffix=None, activate=False, track_id=None):
    """Create a new take or update an existing take's overrides."""
    clean_name, store = sanitize_take_name(name), ensure_base_captured(scene, load_store(scene))
    existing = store["takes"].get(clean_name)
    if existing is not None:
        merged = dict(existing)
        for k, v in (overrides or {}).items():
            if v is not None or k in ("hidden_collections", "override_objects", "override_rules", "light_overrides", "object_visibility"):
                merged[k] = v
        rec = build_take_record(
            clean_name, merged, marked=bool(marked) if marked is not None else merged.get("marked", True),
            output_suffix=output_suffix if output_suffix is not None else merged.get("output_suffix", clean_name))
    else:
        rec = build_take_record(clean_name, overrides or {}, marked=True if marked is None else bool(marked),
                                output_suffix=output_suffix or clean_name)
        store["order"].append(clean_name)
    store["takes"][clean_name] = rec
    save_store(scene, store)
    return apply_take(scene, clean_name, track_id=track_id) if activate else {
        "take": rec, "active_take": store["active_take"], "count": len(store["order"])}


def capture_current_as_take(scene, name, marked=True):
    """Diff the live scene against Base and store the differences as a new Take."""
    clean_name, store = sanitize_take_name(name), ensure_base_captured(scene, load_store(scene))
    return create_or_update_take(scene, clean_name, overrides=diff_scene_snapshots(store["base"], capture_base_state(scene)),
                                 marked=marked, activate=False)


def rename_take(scene, old_name, new_name):
    """Rename an existing take in place without losing order or active status."""
    store = load_store(scene)
    _require_take(store, old_name)
    clean_new = sanitize_take_name(new_name)
    if clean_new == old_name:
        return {"renamed_from": old_name, "name": clean_new, "active_take": store.get("active_take")}
    if clean_new in store["takes"]:
        raise ValueError(f"Take {clean_new!r} already exists")
    rec = dict(store["takes"].pop(old_name))
    rec["name"], rec["output_suffix"] = clean_new, sanitize_output_suffix(clean_new, clean_new)
    store["takes"][clean_new] = rec
    store["order"] = [clean_new if n == old_name else n for n in store["order"]]
    if store.get("active_take") == old_name:
        store["active_take"] = clean_new
    save_store(scene, store)
    return {"renamed_from": old_name, "name": clean_new, "active_take": store.get("active_take")}


def delete_take(scene, name):
    """Remove a take; restores Base first if the deleted take was active."""
    store = load_store(scene)
    _require_take(store, name)
    if store.get("active_take") == name:
        restore_base_state(scene, store)
    del store["takes"][name]
    store["order"] = [n for n in store["order"] if n != name]
    save_store(scene, store)
    return {"deleted": name, "remaining": list(store["order"]), "active_take": store["active_take"]}


def set_take_marked(scene, name, marked):
    """Toggle whether ``name`` is included in Batch Render Marked Takes."""
    store = load_store(scene)
    _require_take(store, name)["marked"] = bool(marked)
    save_store(scene, store)
    return {"take": name, "marked": bool(marked)}


def _resolve_rendered_files(scene, out_path, *, animation=False):
    """Collect the exact rendered image file(s) written by Blender for the active take."""
    render = getattr(scene, "render", None)
    frame_path = getattr(render, "frame_path", None)
    candidates = []
    if animation:
        if callable(frame_path):
            f_start = int(getattr(scene, "frame_start", 1))
            f_end = int(getattr(scene, "frame_end", f_start))
            for f in range(f_start, max(f_start, f_end) + 1):
                candidates.append(frame_path(frame=f))
    else:
        ext = str(getattr(render, "file_extension", "") or "")
        if getattr(render, "use_file_extension", True) and ext and not out_path.lower().endswith(ext.lower()):
            candidates.append(out_path + ext)
        candidates.append(out_path)
        if callable(frame_path):
            candidates.append(frame_path(frame=int(getattr(scene, "frame_current", 1))))
    existing = []
    seen = set()
    for cand in candidates:
        resolved = bpy.path.abspath(cand) if (bpy is not None and hasattr(bpy, "path")) else cand
        key = os.path.normcase(os.path.normpath(resolved))
        if key not in seen and os.path.isfile(resolved):
            seen.add(key)
            existing.append(resolved)
    return existing


def batch_render_marked(scene, output_dir="", animation=False, dry_run=False, write_review=True):
    """Render every marked take in order, build an offline A/B review sheet, and restore the active take."""
    store = ensure_base_captured(scene, load_store(scene))
    prev_active, orig_filepath = store.get("active_take"), scene.render.filepath
    blend_fp = getattr(bpy.data, "filepath", "") if bpy is not None else ""
    base_dir = confine_batch_output_dir(output_dir, blend_filepath=blend_fp, default_root=default_batch_output_root())
    base_stem = os.path.splitext(os.path.basename(orig_filepath.rstrip("/\\")))[0] or "render"
    plan, rendered = plan_batch_render(store, base_stem=base_stem), []
    if dry_run or not plan:
        return {"plan": plan, "rendered": rendered, "output_dir": base_dir, "restored_take": prev_active,
                "dry_run": True, "cancelled": False, "review_html": None, "review_json": None}
    # Preflight: ensure unique normalized output paths and a valid camera per take before mutating/rendering.
    seen_paths, out_paths = set(), []
    for item in plan:
        out_path = os.path.join(base_dir, item["output_stem"] + ("_" if animation else ""))
        norm_key = os.path.normcase(os.path.normpath(out_path))
        if norm_key in seen_paths:
            raise ValueError(f"Batch render output collision for take {item['take']!r}: {out_path}")
        seen_paths.add(norm_key)
        out_paths.append(out_path)
        cam_name = item.get("camera")
        cam_obj = scene.objects.get(cam_name) if cam_name else scene.camera
        if cam_obj is None or getattr(cam_obj, "type", None) != "CAMERA":
            raise ValueError(f"Take {item['take']!r} has no valid camera ({cam_name or 'scene camera missing'})")
    from . import owned_paths
    owned_paths.require_writable(base_dir)
    os.makedirs(base_dir, exist_ok=True)
    cancelled, cancelled_take = False, None
    try:
        for item, out_path in zip(plan, out_paths):
            apply_take(scene, item["take"])
            scene.render.filepath = out_path
            t0 = time.perf_counter()
            if not (status := bpy.ops.render.render(animation=bool(animation), write_still=not bool(animation))) or "FINISHED" not in status:
                cancelled, cancelled_take = True, item["take"]
                break
            elapsed = round(time.perf_counter() - t0, 3)
            files = _resolve_rendered_files(scene, out_path, animation=bool(animation))
            take_rec = load_store(scene)["takes"].get(item["take"]) or {}
            rendered.append({
                "take": item["take"],
                "filepath": files[0] if files else out_path,
                "files": files,
                "render_s": elapsed,
                "camera": item.get("camera"),
                "render_engine": item.get("render_engine"),
                "samples": item.get("samples"),
                "summary": summarize_take_overrides(take_rec),
            })
    finally:
        scene.render.filepath = orig_filepath
        apply_take(scene, prev_active) if (prev_active and prev_active in load_store(scene)["takes"]) else restore_base_state(scene)

    review_html = None
    review_json = None
    review_manifest = None
    if write_review and rendered:
        cur_store = load_store(scene)
        review = write_review_sheet(
            base_dir,
            rendered,
            scene_name=getattr(scene, "name", "Scene"),
            store=cur_store,
            animation=bool(animation),
        )
        review_html = review["review_html"]
        review_json = review["review_json"]
        review_manifest = review["manifest"]
        cur_store["last_review"] = {
            "html": review_html,
            "json": review_json,
            "output_dir": base_dir,
            "take_count": len(rendered),
        }
        save_store(scene, cur_store)
    return {
        "plan": plan,
        "rendered": rendered,
        "output_dir": base_dir,
        "restored_take": prev_active,
        "dry_run": False,
        "cancelled": cancelled,
        "cancelled_take": cancelled_take,
        "review_html": review_html,
        "review_json": review_json,
        "review_warnings": list(review_manifest.get("warnings") or ()) if review_manifest else [],
    }


capture_scene_take, activate_take, restore_base_take = capture_current_as_take, apply_take, restore_base_state
