# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Managed Asset I/O (``asset_import``, ``asset_export``) staged execution kernels."""

import contextlib, os, re  # noqa: E401
from pathlib import Path

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from . import asset_import_versioning as _ver, driver_rules, gltf_morph, stage_new_objects
from .program_collection_guard import (
    MASTER_COLLECTION, collection_content_uneditable_reason, live_collection_lookup, local_collection_name_taken,
)
from .program_names import NAMED, name_created
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path, require_write_path
from .v330_asset_io_commit import (  # noqa: F401
    _call_op, _invoke_exporter, _scene_override, _selection_guard,
    find_scene_collection, member_digest, publish_asset_exports, run_export_now,
)
from .v330_asset_io_spec import (
    ASSET_EXPORT_FORMATS, ASSET_IMPORT_FORMATS, DEFAULT_MAX_OBJECTS, DEFAULT_MAX_VERTICES,
    MAX_IMPORT_VERTICES, infer_asset_format, scan_referenced_uris,
)

_TRACKED_ATTRS = (
    "objects", "meshes", "materials", "images", "textures", "collections", "actions", "armatures",
    "cameras", "lights", "curves", "node_groups", "worlds", "speakers", "lightprobes", "lattices",
    "grease_pencils", "texts", "fonts", "sounds", "volumes", "libraries", "shape_keys",
)


def _snapshot_uids():
    return {a: {int(b.session_uid) for b in getattr(bpy.data, a, ())} for a in _TRACKED_ATTRS}


def _new_datablocks(before):
    return {a: [b for b in getattr(bpy.data, a, ()) if int(b.session_uid) not in before[a]] for a in _TRACKED_ATTRS}


def _remove_datablocks(blocks):
    alive, seen = [], set()
    for b in blocks:
        if b is not None:
            with contextlib.suppress(ReferenceError):
                if getattr(b, "id_type", "") == "KEY":
                    continue
                if (uid := int(b.session_uid)) not in seen:
                    seen.add(uid); alive.append(b)
    if alive:
        with contextlib.suppress(RuntimeError, ReferenceError):
            bpy.data.batch_remove(ids=alive)


def _strip_unsafe_drivers(blocks):
    stripped, seen, queue = 0, set(), list(blocks)
    while queue:
        if (owner := queue.pop()) is None: continue
        try: ptr = owner.as_pointer()
        except (ReferenceError, AttributeError): continue
        if ptr in seen: continue
        seen.add(ptr)
        if (anim := getattr(owner, "animation_data", None)) is not None:
            for fc in list(getattr(anim, "drivers", ()) or ()):
                if driver_rules.problem(fc, owner) is not None:
                    anim.drivers.remove(fc); stripped += 1
        queue.extend(c for a in ("data", "shape_keys", "node_tree") if (c := getattr(owner, a, None)) is not None)
    return stripped


def _folder_identity(folder):
    try:
        from .engine_link_held import identified, identity_text
        info = os.stat(folder)
        return identity_text(info) if identified(info) else ""
    except OSError:
        return ""


def _invoke_importer(fmt, safe_path, *, pack_images=True):
    p = str(safe_path)
    if fmt == "GLTF":
        return _call_op(bpy.ops.import_scene.gltf, filepath=p, import_pack_images=pack_images,
                        import_scene_as_collection=False, disable_bone_shape=True, **gltf_morph.import_options(p))
    if fmt == "FBX":
        use_native = False
        with contextlib.suppress(Exception):
            from .fbx_import import importer_for
            use_native = importer_for(p) == "NATIVE" and hasattr(getattr(bpy.ops, "wm", None), "fbx_import")
        if not use_native and not hasattr(bpy.types, "IMPORT_SCENE_OT_fbx"):
            import addon_utils; addon_utils.enable("io_scene_fbx", default_set=False, persistent=False)
        op = bpy.ops.wm.fbx_import if use_native else bpy.ops.import_scene.fbx
        kw = {"filepath": p, "use_image_search": False, "angelo_texture_access": "FOLDER", "angelo_texture_root": str(safe_path.parent)}
        if (ident := _folder_identity(safe_path.parent)): kw["angelo_texture_root_identity"] = ident
        return _call_op(op, required_keys=("angelo_texture_access", "angelo_texture_root"), **kw)
    if fmt == "OBJ": return _call_op(bpy.ops.wm.obj_import, filepath=p, validate_meshes=True)
    if fmt == "STL": return _call_op(bpy.ops.wm.stl_import, filepath=p, use_mesh_validate=True)
    if fmt == "PMX":
        from . import pmx_import
        try: pmx_import.import_pmx(bpy.context, p, weld_vertices=True, max_parent_levels=0, forbid_symlinks=True)
        except pmx_import.PmxImportError as exc: raise RefusalError(f"PMX import failed: {exc}", code="VALIDATION") from exc
        return {"FINISHED"}
    if fmt in ("VRM", "VRMA"):
        try:
            if fmt == "VRM": from . import vrm_sandbox; vrm_sandbox.import_vrm_file(p, context=bpy.context, build_mtoon_shaders=True)
            else: from . import vrm_vrma_import; vrm_vrma_import.import_vrma_file(p, context=bpy.context, action_mode="STASH")
        except (ValueError, RuntimeError) as exc: raise RefusalError(f"{fmt} import failed: {exc}", code="VALIDATION") from exc
        return {"FINISHED"}
    raise RefusalError(f"Unsupported import format: {fmt}", code="VALIDATION")


def _normalize_imported_collections(context, new_objects, new_collections):
    target_col = context.collection
    for obj in new_objects:
        for col in list(obj.users_collection):
            if col != target_col and obj.name in col.objects: col.objects.unlink(obj)
        if obj.name not in target_col.objects: target_col.objects.link(obj)
    if (extra_cols := [c for c in new_collections if c != target_col]): _remove_datablocks(extra_cols)


def _mesh_counts(objs):
    meshes = [o.data for o in objs if o.type == "MESH" and o.data is not None]
    return sum(len(m.vertices) for m in meshes), sum(len(m.edges) for m in meshes), sum(len(m.polygons) for m in meshes)


def _find_live_scene(context):
    ctrl, cur_sc = getattr(context, "controller", None), getattr(context, "scene", None)
    for cand in (getattr(context, "live_scene", None), getattr(ctrl, "scene", None), getattr(getattr(ctrl, "backend", None), "scene", None)):
        if cand is not None and cand != cur_sc: return cand
    if bpy is None: return cur_sc
    if (sh := getattr(context, "scene_handles", ()) or ()):
        with contextlib.suppress(Exception):
            from .scene_settings import scene_handle
            for sc in getattr(bpy.data, "scenes", ()):
                if sc != cur_sc and scene_handle(sc) in sh: return sc
    return next((sc for sc in getattr(bpy.data, "scenes", ()) if sc != cur_sc and not str(getattr(sc, "name", "")).startswith("__angelo_stage_")), cur_sc)


def _validate_import_collection(context, col_name):
    if not col_name:
        return None, False
    extras = context.extras
    if "scene_collections" not in extras and (live_sc := _find_live_scene(context)) is not None and getattr(live_sc, "collection", None) is not None:
        cols, local_map, _lm, _res = live_collection_lookup(live_sc)
        extras["scene_collections"] = [c.name for c in cols]
        extras["linked_collections"] = sorted({c.name for c in cols if getattr(c, "library", None) is not None and c.name not in local_map})
        uneditable = {c.name: r for c in cols if not (getattr(c, "library", None) is not None and c.name in local_map)
                      and (r := collection_content_uneditable_reason(c)) is not None}
        if (mr := collection_content_uneditable_reason(live_sc.collection, scene=live_sc)) is not None:
            uneditable[MASTER_COLLECTION] = mr
        extras["uneditable_collections"] = uneditable
    if col_name in extras.get("linked_collections", ()):
        raise RefusalError(f"Collection {col_name!r} is linked from a read-only library", code="VALIDATION")
    if col_name in extras.get("uneditable_collections", {}):
        raise RefusalError(f"Collection {col_name!r} is not editable", code="UNSUPPORTED")
    is_new = col_name not in (set(extras.get("scene_collections", ())) | {MASTER_COLLECTION}) and col_name not in extras.get("created_collections", ())
    if is_new:
        if (mr := extras.get("uneditable_collections", {}).get(MASTER_COLLECTION)) is not None:
            raise RefusalError(f"Cannot create collection {col_name!r}: master collection {mr}", code="UNSUPPORTED")
        if local_collection_name_taken(col_name, collections=getattr(bpy, "data", None) and bpy.data.collections):
            raise RefusalError(f"Collection {col_name!r} already exists in another scene", code="VALIDATION")
    return col_name, is_new


def _snapshot_live_images():
    snap = {}
    for img in getattr(bpy.data, "images", ()):
        raw_fp, abs_fp = getattr(img, "filepath", "") or getattr(img, "filepath_raw", ""), ""
        if raw_fp:
            with contextlib.suppress(Exception):
                abs_fp = str(Path(bpy.path.abspath(raw_fp)).resolve())
        snap[int(img.session_uid)] = (img.packed_file is not None, raw_fp, abs_fp)
    return snap


def _guard_images_post_import(existing_imgs, new_images, confine_root, all_new):
    for img in getattr(bpy.data, "images", ()):
        if (uid := int(img.session_uid)) in existing_imgs:
            was_packed, old_fp, _abs = existing_imgs[uid]
            now_packed, now_fp = img.packed_file is not None, getattr(img, "filepath", "") or getattr(img, "filepath_raw", "")
            if (now_packed, now_fp) != (was_packed, old_fp):
                with contextlib.suppress(Exception):
                    if not was_packed and now_packed:
                        img.unpack(method="REMOVE")
                    img.filepath = old_fp
                _remove_datablocks(all_new)
                raise RefusalError(f"Asset import mutated existing live image '{img.name}' in place", code="CONFLICT")
    root_res = confine_root.resolve()
    for img in new_images:
        if getattr(img, "packed_file", None) is not None:
            continue
        if not (raw_fp := getattr(img, "filepath", "") or getattr(img, "filepath_raw", "")):
            continue
        try:
            abs_p = bpy.path.abspath(raw_fp)
            if not abs_p:
                raise RefusalError(f"Imported image path could not be resolved: {raw_fp!r}", code="READ_ONLY")
            require_read_path(abs_p, forbid_symlinks=True).relative_to(root_res)
        except Exception as exc:  # noqa: BLE001
            _remove_datablocks(all_new)
            if isinstance(exc, RefusalError):
                raise
            raise RefusalError(f"Imported image path escapes asset directory: {raw_fp!r}", code="READ_ONLY") from exc


def _charge_work_counts(context, verts, edges, faces, all_new):
    wc = getattr(context, "work_counts", None)
    if isinstance(wc, dict):
        wc["vertices"], wc["edges"], wc["faces"] = int(wc.get("vertices", 0)) + verts, int(wc.get("edges", 0)) + edges, int(wc.get("faces", 0)) + faces
    elif isinstance(wc, list) and len(wc) >= 3:
        wc[0], wc[1], wc[2] = int(wc[0]) + verts, int(wc[1]) + edges, int(wc[2]) + faces
    if isinstance((budget := getattr(context, "action_budget", None)), dict):
        budget["vertices"], budget["faces"] = int(budget.get("vertices", 0)) + verts, int(budget.get("faces", 0)) + faces
    cum = context.extras.setdefault("v330_import_work_counts", {"vertices": 0, "edges": 0, "faces": 0})
    if cum["vertices"] + verts > MAX_IMPORT_VERTICES:
        _remove_datablocks(all_new)
        raise RefusalError(f"Cumulative imported vertices ({cum['vertices'] + verts}) exceed {MAX_IMPORT_VERTICES}", code="LIMIT_EXCEEDED")
    cum["vertices"], cum["edges"], cum["faces"] = cum["vertices"] + verts, cum["edges"] + edges, cum["faces"] + faces


def apply_asset_import(context, operation):
    """Sandboxed staged import of GLTF/GLB/FBX/OBJ/STL/PMX assets with URI scanning, caps, and versioning."""
    p = operation["parameters"]
    fmt, safe_path = infer_asset_format(p["path"], p.get("format"), allowed_formats=ASSET_IMPORT_FORMATS), require_read_path(p["path"], forbid_symlinks=True)
    max_objects, max_vertices = int(p.get("max_objects", DEFAULT_MAX_OBJECTS)), int(p.get("max_vertices", DEFAULT_MAX_VERTICES))
    scan_info = scan_referenced_uris(safe_path, fmt, max_vertices=max_vertices)
    alias_raw = p.get("alias")
    alias_key = ("$" + alias_raw.lstrip("$")) if isinstance(alias_raw, str) and alias_raw.strip() else None
    if alias_key and alias_key in getattr(context, "aliases", {}):
        raise RefusalError("A staged alias cannot be redefined", code="VALIDATION")
    col_name, col_is_new = _validate_import_collection(context, p.get("collection"))
    existing_imgs = _snapshot_live_images()
    imp_state = _ver.begin_import_state(bpy, fmt, scan_info, existing_imgs)
    colliding = imp_state["colliding_live"]
    scale, merge_objects, before = float(p.get("scale", 1.0)), bool(p.get("merge_objects", False)), _snapshot_uids()
    try:
        with _ver.preserve_window_scenes(bpy), _scene_override(context.scene, context.view_layer):
            res = _invoke_importer(fmt, safe_path, pack_images=(not colliding))
        if colliding and "FINISHED" in (res or set()):
            _ver.rebind_colliding_gltf_images(bpy, colliding, _new_datablocks(before))
    except Exception as exc:  # noqa: BLE001
        _remove_datablocks([b for bs in _new_datablocks(before).values() for b in bs])
        if isinstance(exc, RefusalError): raise
        raise RefusalError(f"Asset import failed for {fmt}: {exc}", code="INTERNAL_ERROR") from exc
    finally:
        _ver.restore_colliding_gltf_images(colliding)
    created = _new_datablocks(before)
    all_new, new_objects = [b for bs in created.values() for b in bs], created["objects"]
    if "FINISHED" not in (res or set()):
        _remove_datablocks(all_new)
        raise RefusalError(f"Asset importer did not finish cleanly for {safe_path.name}", code="INTERNAL_ERROR")
    _guard_images_post_import(existing_imgs, created["images"], safe_path.parent, all_new)
    total_vertices, total_edges, total_faces = _mesh_counts(new_objects)
    if len(new_objects) > max_objects:
        _remove_datablocks(all_new)
        raise RefusalError(f"Imported object count ({len(new_objects)}) exceeds max_objects ({max_objects})", code="LIMIT_EXCEEDED")
    if total_vertices > max_vertices:
        _remove_datablocks(all_new)
        raise RefusalError(f"Imported total vertices ({total_vertices}) exceeds max_vertices ({max_vertices})", code="LIMIT_EXCEEDED")
    _normalize_imported_collections(context, new_objects, created["collections"])
    tracked = [context.track_id(b) for attr, bs in created.items() if attr != "collections" for b in bs] if hasattr(context, "track_id") else []
    def _untrack_all():
        if hasattr(context, "untrack_id"):
            for b in tracked:
                with contextlib.suppress(Exception): context.untrack_id(b)
    if scale != 1.0 and new_objects:
        new_set = set(new_objects)
        roots = [o for o in new_objects if o.parent is None or o.parent not in new_set] or [new_objects[0]]
        for root in roots:
            root.scale = tuple(c * scale for c in root.scale)
            if len(roots) > 1: root.location = tuple(c * scale for c in root.location)
    if merge_objects and len(mesh_objs := [o for o in new_objects if o.type == "MESH" and o.data is not None]) >= 2:
        try:
            with _selection_guard(context.scene, context.view_layer, mesh_objs):
                with _scene_override(context.scene, context.view_layer, active_object=mesh_objs[0], object=mesh_objs[0],
                                     selected_objects=mesh_objs, selected_editable_objects=mesh_objs):
                    jres = bpy.ops.object.join()
        except Exception as exc:  # noqa: BLE001
            _untrack_all(); _remove_datablocks([b for bs in _new_datablocks(before).values() for b in bs])
            raise RefusalError(f"Asset import merge_objects join failed: {exc}", code="INTERNAL_ERROR") from exc
        if "FINISHED" not in (jres or set()):
            _untrack_all(); _remove_datablocks([b for bs in _new_datablocks(before).values() for b in bs])
            raise RefusalError("Asset import merge_objects join did not finish cleanly", code="INTERNAL_ERROR")
        created = _new_datablocks(before)
        all_new, new_objects = [b for bs in created.values() for b in bs], created["objects"]
        surviving_uids = {int(b.session_uid) for attr, bs in created.items() if attr != "collections" for b in bs}
        for b in tracked:
            with contextlib.suppress(Exception):
                if getattr(b, "session_uid", None) not in surviving_uids and hasattr(context, "untrack_id"): context.untrack_id(b)
        total_vertices, total_edges, total_faces = _mesh_counts(new_objects)
    ver_label = _ver.apply_import_versioning(new_objects, created, imp_state, p.get("name_prefix"), p.get("offset"), safe_path)
    try: _charge_work_counts(context, total_vertices, total_edges, total_faces, all_new)
    except Exception: _untrack_all(); raise
    surviving = [b for attr, bs in created.items() if attr != "collections" for b in bs]
    stripped_drivers = _strip_unsafe_drivers(surviving)
    if hasattr(context, "track_id"):
        for block in surviving: context.track_id(block)
    keep_list = context.extras.setdefault("v330_keep_images", [])
    for img in created.get("images", ()):
        akey = f"_angelo_v330_imp_img_{len(keep_list)}"
        try: context.scene[akey] = img; keep_list.append(akey)
        except (TypeError, AttributeError): keep_list.append(int(img.session_uid))
    root_obj = None
    if alias_key and new_objects:
        new_set = set(new_objects)
        root_obj = next((o for o in new_objects if o.parent is None or o.parent not in new_set), new_objects[0])
        context.aliases[alias_key] = root_obj
    if col_name and col_is_new and col_name not in (cc := context.extras.setdefault("created_collections", [])):
        cc.append(col_name)
    for obj in new_objects:
        if hasattr(context, "topology_versions"):
            context.topology_versions[obj] = 0
        m_rvt = re.search(r"\[(\d+)\]", obj.name)
        if m_rvt and "angelo_revit_element_id" not in obj:
            obj["angelo_revit_element_id"] = m_rvt.group(1)
        obj_alias = alias_key if (alias_key and obj == root_obj) else None
        committed = name_created(context, obj, obj.name, obj_alias, bpy.data.objects.get, requested=False)
        if col_name:
            if obj_alias:
                context.extras.setdefault("memberships", {})[obj_alias] = [col_name]
                context.extras.setdefault("collections", {}).setdefault(obj_alias, []).append({"collection": col_name, "mode": "MOVE", "create": col_is_new})
            else:
                context.extras.setdefault(NAMED, {})[committed] = [col_name]
    summary = [{"name": o.name, "type": o.type, "source_id": o.get(_ver.SOURCE_ID_PROP, ""), "version_label": ver_label,
                "vertices": len(o.data.vertices) if (o.type == "MESH" and o.data is not None) else 0,
                "faces": len(o.data.polygons) if (o.type == "MESH" and o.data is not None) else 0} for o in new_objects]
    out = {"kind": operation["kind"], "imported_objects": summary, "object_count": len(new_objects), "version_label": ver_label,
           "total_vertices": total_vertices, "format": fmt, "path": str(safe_path), "stripped_drivers": stripped_drivers}
    if alias_key and new_objects: out["alias"] = alias_key
    if col_name: out["collection"] = col_name
    return out


def _target_spec_for_staged(context, ref, staged_obj):
    if isinstance(ref, str) and ref in getattr(context, "objects", {}):
        return {"kind": "handle", "handle": ref}
    for handle, s_obj in getattr(context, "objects", {}).items():
        if s_obj == staged_obj:
            return {"kind": "handle", "handle": handle}
    return {"kind": "new_object", "identity": stage_new_objects.identity(context.extras, staged_obj),
            "alias": ref if (isinstance(ref, str) and ref.startswith("$")) else None}


def _resolve_export_staged_scope(context, obj, operation):
    p = operation["parameters"]
    targets, col_name, sel_only = p.get("targets"), p.get("collection"), bool(p.get("selection_only", True))
    if targets is not None and len(targets) == 0: raise RefusalError("asset_export 'targets' cannot be empty", code="VALIDATION")
    if (obj is not None and (targets or col_name)) or (targets and col_name): raise RefusalError("asset_export cannot combine target, targets, and collection", code="VALIDATION")
    if (obj is not None or targets or col_name) and not sel_only: raise RefusalError("asset_export cannot combine selection_only=False with target, targets, or collection", code="VALIDATION")
    if targets:
        pairs = [(ref, context.resolve(ref)) for ref in targets]
        return "OBJECTS", [o for _, o in pairs], [_target_spec_for_staged(context, r, o) for r, o in pairs], None
    if obj is not None: return "OBJECTS", [obj], [_target_spec_for_staged(context, operation.get("target"), obj)], None
    if col_name:
        live_sc = _find_live_scene(context)
        live_col = find_scene_collection(live_sc, col_name)
        if live_col is None and col_name not in set(context.extras.get("created_collections", ())): raise RefusalError(f"Collection '{col_name}' not found in bound scene for asset_export", code="VALIDATION")
        live_uids = {int(o.session_uid) for o in getattr(live_sc, "objects", ())} if live_sc is not None else set()
        orig_uids = {int(o.session_uid) for o in getattr(context, "originals", {}).values()}
        bystanders, preview_objs, seen = {}, [], set()
        for o in getattr(live_col, "all_objects", getattr(live_col, "objects", ())) if live_col is not None else ():
            if (uid := int(o.session_uid)) in live_uids and uid not in seen:
                seen.add(uid); preview_objs.append(o)
                if uid not in orig_uids: bystanders[str(uid)] = member_digest(o)
        for alias, aobj in getattr(context, "aliases", {}).items():
            if col_name in (context.extras.get("memberships", {}).get(alias) or ()) and int(aobj.session_uid) not in seen:
                seen.add(int(aobj.session_uid)); preview_objs.append(aobj)
        for nm, cols in (context.extras.get(NAMED, {}) or {}).items():
            if col_name in cols and (so := getattr(context.scene, "objects", None) and context.scene.objects.get(nm)) is not None:
                if int(so.session_uid) not in seen: seen.add(int(so.session_uid)); preview_objs.append(so)
        if not preview_objs: raise RefusalError(f"Collection '{col_name}' is empty for asset_export", code="VALIDATION")
        return "COLLECTION", preview_objs, [], bystanders
    if sel_only: raise RefusalError("asset_export with selection_only=True requires target, targets, or collection", code="VALIDATION")
    objs = list(getattr(_find_live_scene(context), "objects", ()) or getattr(context.scene, "objects", ()))
    if not objs: raise RefusalError("Scene contains no objects to export", code="VALIDATION")
    return "SCENE", objs, [], None


def apply_asset_export(context, obj, operation):
    """Validate export path/targets during staging and defer disk write cleanly to post-verify commit."""
    p = operation["parameters"]
    fmt, safe_path = infer_asset_format(p["path"], p.get("format"), allowed_formats=ASSET_EXPORT_FORMATS), require_write_path(p["path"], forbid_symlinks=True)
    overwrite = bool(p.get("overwrite", True))
    if safe_path.exists() and not overwrite:
        raise RefusalError(f"Refusing to overwrite existing file '{safe_path}' with overwrite=False", code="VALIDATION")
    mode, objs, specs, bystanders = _resolve_export_staged_scope(context, obj, operation)
    context.extras.setdefault("v330_pending_exports", []).append({
        "path": str(safe_path), "format": fmt, "scope_mode": mode, "target_specs": specs,
        "collection": p.get("collection") if mode == "COLLECTION" else None,
        "bound_collection_members": bystanders, "selection_only": (mode != "SCENE"),
        "apply_modifiers": bool(p.get("apply_modifiers", True)),
        "export_materials": str(p.get("export_materials", "EXPORT")),
        "draco": bool(p.get("draco", False)), "overwrite": overwrite,
    })
    return {
        "kind": operation["kind"], "path": str(safe_path), "format": fmt, "file_bytes": 0,
        "exported_objects": [o.name for o in objs], "object_count": len(objs),
        "deferred_to_commit": True, "target_read_only": True,
    }


def apply_asset_io_scene_op(context, operation):
    kind = operation["kind"]
    if kind == "asset_import": return apply_asset_import(context, operation)
    if kind == "asset_export":
        target = operation.get("target")
        if target is not None and target not in (getattr(context, "scene_handles", ()) or ()): return None
        return apply_asset_export(context, None, operation)
    return None


def apply_asset_io_object_op(context, obj, operation):
    return apply_asset_export(context, obj, operation) if operation["kind"] == "asset_export" else None
