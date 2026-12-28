# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Versioning, prefixing, offset placement, and live-image collision isolation for ``asset_import``."""

import contextlib
from pathlib import Path
import re

SOURCE_ID_PROP = "angelo_source_id"
VERSION_LABEL_PROP = "angelo_version_label"
_BLENDER_SUFFIX_RE = re.compile(r"\.\d{3,}$")
_RNA_MAX_BYTES = 63


def strip_blender_suffix(name):
    """Strip Blender's trailing ``.001`` / ``.002`` numeric disambiguation suffix."""
    return _BLENDER_SUFFIX_RE.sub("", str(name or ""))


def version_label_for(name_prefix, safe_path):
    """Derive a clean version label from ``name_prefix`` (stripping trailing ``_- ``) or file stem."""
    if isinstance(name_prefix, str):
        cleaned = name_prefix.strip().rstrip("_- ")
        if cleaned:
            return cleaned
    return Path(str(safe_path or "")).stem or "import"


def truncate_rna_name(prefix, base, max_bytes=_RNA_MAX_BYTES):
    """Combine ``prefix`` + ``base`` within Blender's 63-byte UTF-8 RNA ID name limit."""
    pref = str(prefix or "")
    stem = str(base or "")
    pref_b = pref.encode("utf-8")
    if len(pref_b) >= max_bytes:
        return pref_b[:max_bytes].decode("utf-8", "ignore")
    budget = max_bytes - len(pref_b)
    stem_b = stem.encode("utf-8")
    if len(stem_b) <= budget:
        return pref + stem
    return pref + stem_b[:budget].decode("utf-8", "ignore")


def snapshot_colliding_gltf_images(bpy_mod, scan_info, existing_imgs):
    """Capture live image state for any pre-existing image whose path matches a glTF reference."""
    if bpy_mod is None or not existing_imgs:
        return {}
    refs_res = {str(Path(r).resolve()) for r in (scan_info.get("referenced_files") or ())}
    if not refs_res:
        return {}
    colliding = {}
    for img in getattr(bpy_mod.data, "images", ()):
        uid = int(img.session_uid)
        if uid not in existing_imgs:
            continue
        was_packed, _raw, abs_fp = existing_imgs[uid]
        if abs_fp and abs_fp in refs_res:
            cs = getattr(img, "colorspace_settings", None)
            colliding[uid] = {
                "image": img,
                "abs_fp": abs_fp,
                "was_packed": was_packed,
                "alpha_mode": getattr(img, "alpha_mode", None),
                "colorspace": getattr(cs, "name", None) if cs is not None else None,
                "use_fake_user": getattr(img, "use_fake_user", None),
            }
    return colliding


def restore_colliding_gltf_images(colliding_live):
    """Restore mutable image attributes on pre-existing live images after an isolated glTF import."""
    for info in (colliding_live or {}).values():
        img = info["image"]
        with contextlib.suppress(Exception):
            if info["alpha_mode"] is not None and getattr(img, "alpha_mode", None) != info["alpha_mode"]:
                img.alpha_mode = info["alpha_mode"]
            cs = getattr(img, "colorspace_settings", None)
            if cs is not None and info["colorspace"] is not None and cs.name != info["colorspace"]:
                cs.name = info["colorspace"]
            if info["use_fake_user"] is not None and getattr(img, "use_fake_user", None) != info["use_fake_user"]:
                img.use_fake_user = info["use_fake_user"]


def rebind_colliding_gltf_images(bpy_mod, colliding_live, created):
    """Give newly imported glTF materials independent packed copies of any colliding live images."""
    if bpy_mod is None or not colliding_live:
        return []
    fresh_cache = {}
    fresh_images = []
    trees = []
    for mat in created.get("materials", ()):
        nt = getattr(mat, "node_tree", None)
        if nt is not None:
            trees.append(nt)
    for ng in created.get("node_groups", ()):
        if getattr(ng, "nodes", None) is not None:
            trees.append(ng)

    for nt in trees:
        for node in getattr(nt, "nodes", ()):
            img = getattr(node, "image", None)
            if img is None:
                continue
            uid = int(getattr(img, "session_uid", -1))
            if uid not in colliding_live:
                continue
            info = colliding_live[uid]
            cs = getattr(img, "colorspace_settings", None)
            wanted_cs = getattr(cs, "name", None) if cs is not None else None
            cache_key = (uid, wanted_cs)
            fresh = fresh_cache.get(cache_key)
            if fresh is None:
                fresh = bpy_mod.data.images.load(info["abs_fp"], check_existing=False)
                with contextlib.suppress(Exception):
                    fresh.alpha_mode = "CHANNEL_PACKED"
                if wanted_cs:
                    with contextlib.suppress(Exception):
                        fresh.colorspace_settings.name = wanted_cs
                with contextlib.suppress(Exception):
                    fresh.pack()
                fresh_cache[cache_key] = fresh
                fresh_images.append(fresh)
            node.image = fresh

    # Pack any other newly created file images so the import matches import_pack_images=True semantics.
    for img in created.get("images", ()):
        if getattr(img, "packed_file", None) is None and (getattr(img, "filepath", "") or getattr(img, "filepath_raw", "")):
            with contextlib.suppress(Exception):
                img.pack()
    return fresh_images


def assign_source_ids(new_objects):
    """Compute stable canonical ``angelo_source_id`` values (hierarchy path, stripped of ``.001``)."""
    new_set = set(new_objects)
    resolved = {}

    def _raw_path(obj, visiting=None):
        if obj in resolved:
            return resolved[obj]
        if visiting is None:
            visiting = set()
        base = strip_blender_suffix(getattr(obj, "name", "")) or str(getattr(obj, "name", ""))
        parent = getattr(obj, "parent", None)
        if parent is not None and parent in new_set and parent not in visiting:
            visiting.add(obj)
            path = f"{_raw_path(parent, visiting)}/{base}"
        else:
            path = base
        resolved[obj] = path
        return path

    seen_counts = {}
    out = {}
    for obj in new_objects:
        raw = _raw_path(obj)
        cnt = seen_counts.get(raw, 0)
        seen_counts[raw] = cnt + 1
        out[obj] = raw if cnt == 0 else f"{raw}#{cnt}"
    return out


def _clean_base_name(name, pre_existing_names):
    """Strip Blender's collision suffix only when the base name already existed prior to this import."""
    stripped = strip_blender_suffix(name)
    if stripped and stripped != name and stripped in pre_existing_names:
        return stripped
    return name


def _rename_batch(blocks, name_prefix, pre_existing_names):
    if not name_prefix or not blocks:
        return
    targets = []
    for blk in blocks:
        raw = str(getattr(blk, "name", "") or "")
        if not raw:
            continue
        base = _clean_base_name(raw, pre_existing_names)
        targets.append((blk, truncate_rna_name(name_prefix, base)))
    for blk, target in targets:
        if blk.name != target:
            blk.name = target


def begin_import_state(bpy_mod, fmt, scan_info, existing_imgs):
    """Capture pre-import name sets and any colliding live glTF image state before invoking an importer."""
    colliding = snapshot_colliding_gltf_images(bpy_mod, scan_info, existing_imgs) if fmt == "GLTF" else {}
    return {
        "colliding_live": colliding,
        "obj_names": {o.name for o in getattr(bpy_mod.data, "objects", ())} if bpy_mod is not None else set(),
        "mesh_names": {m.name for m in getattr(bpy_mod.data, "meshes", ())} if bpy_mod is not None else set(),
        "arm_names": {a.name for a in getattr(bpy_mod.data, "armatures", ())} if bpy_mod is not None else set(),
    }


@contextlib.contextmanager
def preserve_window_scenes(bpy_mod):
    """Restore each window's active scene/view_layer if an importer switches it (e.g. glTF armature build)."""
    saved = []
    wm = getattr(getattr(bpy_mod, "context", None), "window_manager", None) if bpy_mod is not None else None
    for win in getattr(wm, "windows", ()) or ():
        saved.append((win, getattr(win, "scene", None), getattr(win, "view_layer", None)))
    try:
        yield
    finally:
        for win, prev_sc, prev_vl in saved:
            with contextlib.suppress(Exception):
                if prev_sc is not None and getattr(win, "scene", None) != prev_sc:
                    win.scene = prev_sc
                if prev_vl is not None and getattr(win, "view_layer", None) != prev_vl:
                    win.view_layer = prev_vl


def apply_import_versioning(new_objects, created, imp_state, name_prefix, offset, safe_path):
    """Apply root ``offset``, stamp ``angelo_source_id`` / ``angelo_version_label``, and apply ``name_prefix``."""
    ver_label = version_label_for(name_prefix, safe_path)
    if new_objects and offset and len(offset) == 3:
        dx, dy, dz = float(offset[0]), float(offset[1]), float(offset[2])
        if dx != 0.0 or dy != 0.0 or dz != 0.0:
            new_set = set(new_objects)
            roots = [o for o in new_objects if getattr(o, "parent", None) is None or o.parent not in new_set] or [new_objects[0]]
            for root in roots:
                loc = root.location
                root.location = (float(loc[0]) + dx, float(loc[1]) + dy, float(loc[2]) + dz)

    source_ids = assign_source_ids(new_objects)
    for obj in new_objects:
        obj[SOURCE_ID_PROP] = source_ids[obj]
        obj[VERSION_LABEL_PROP] = ver_label

    if isinstance(name_prefix, str) and name_prefix:
        _rename_batch(new_objects, name_prefix, imp_state.get("obj_names") or set())
        _rename_batch(created.get("meshes", ()), name_prefix, imp_state.get("mesh_names") or set())
        _rename_batch(created.get("armatures", ()), name_prefix, imp_state.get("arm_names") or set())
    return ver_label
