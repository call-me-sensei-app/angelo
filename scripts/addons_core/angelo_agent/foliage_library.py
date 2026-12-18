# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Confined Foliage Plant Library: atomic .blend export, thumbnails, browsing, and 1-click re-import.

All files live strictly under ``studio_state.library_directory() / "foliage_library"`` (honoring
``ANGELO_LIBRARY_DIR`` and ``owned_paths.require_writable``) with ``v300_path_guard.safe_filename``
sanitization, symlink rejection, and ``shared_replace.replace`` atomic publication.
"""

from pathlib import Path
import uuid

import bpy
import bpy.utils.previews
import numpy as np

from . import color_spaces, owned_paths, shared_replace, studio_state, v300_path_guard
from .scatter_spec import refusal
from .ui_text import iface_, n_

_PREVIEWS = None
BAD_LIBRARY_FILE = n_("Library plant file must be inside Angelo's foliage library")
NO_PLANT_IN_BLEND = n_("No mesh plant object was found in {name}")


def library_root():
    """Return Angelo's confined foliage library folder (creating it safely on demand)."""
    root = Path(studio_state.library_directory()) / "foliage_library"
    owned_paths.require_writable(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def cache_dir(stem):
    """Create a unique per-job cache directory under the confined foliage library."""
    safe = v300_path_guard.safe_filename(stem, fallback="plant", max_len=36)
    target = library_root() / "cache" / f"{safe}_{uuid.uuid4().hex[:8]}"
    owned_paths.require_writable(target)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    return target


def _write_png_thumbnail(path, rgba, size=128):
    """Save a crisp ``size x size`` PNG thumbnail atomically under ``owned_paths``."""
    arr = np.asarray(rgba, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] < 4:
        return ""
    owned_paths.require_writable(path)
    h, w = arr.shape[:2]
    img = bpy.data.images.new(name="_angelo_foliage_thumb", width=w, height=h, alpha=True, float_buffer=False)
    tmp = path.with_name(f".{path.stem}.{uuid.uuid4().hex[:8]}.png")
    try:
        color_spaces.mark_srgb(img.colorspace_settings)
        img.alpha_mode = "STRAIGHT"
        img.pixels.foreach_set(np.clip(arr, 0.0, 1.0).reshape(-1))
        if max(w, h) > size:
            scale = size / float(max(w, h))
            img.scale(max(16, int(round(w * scale))), max(16, int(round(h * scale))))
        owned_paths.require_writable(tmp)
        img.filepath_raw = str(tmp)
        img.file_format = "PNG"
        img.save()
        shared_replace.replace(tmp, path)
        return str(path)
    finally:
        tmp.unlink(missing_ok=True)
        bpy.data.images.remove(img)


def save_plant_asset(obj, meta=None, preview_rgba=None):
    """Atomically save a visible, asset-marked copy of ``obj`` into Angelo's Foliage Library."""
    if obj is None or obj.type != "MESH":
        return {"blend_path": "", "thumb_path": "", "meta_path": ""}
    root = library_root()
    stem = v300_path_guard.safe_filename(obj.name, fallback="plant", max_len=48)
    out_blend = root / f"{stem}.blend"
    out_thumb = root / f"{stem}.png"
    out_meta = root / f"{stem}.json"
    for candidate in (out_blend, out_thumb, out_meta):
        if candidate.is_symlink():
            raise refusal(BAD_LIBRARY_FILE, code="READ_ONLY")
        owned_paths.require_writable(candidate)
    # Mark asset and save with viewport/render visibility enabled so re-imports are immediately visible.
    was_vp, was_ren = bool(obj.hide_viewport), bool(obj.hide_render)
    tmp_blend = root / f".{stem}.{uuid.uuid4().hex[:8]}.blend"
    try:
        obj.hide_viewport = False
        obj.hide_render = False
        try:
            obj.asset_mark()
            tris = int((meta or {}).get("tris", sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)))
            h_m = float((meta or {}).get("height_m", obj.dimensions.z))
            obj.asset_data.description = iface_("Angelo Foliage: {tris} tris, {height:.2f}m tall", tris=tris, height=h_m)
            existing_tags = {t.name for t in obj.asset_data.tags}
            for tag in ("Foliage", "Angelo"):
                if tag not in existing_tags:
                    obj.asset_data.tags.new(tag)
            if hasattr(obj, "asset_generate_preview"):
                obj.asset_generate_preview()
        except Exception:
            pass
        owned_paths.require_writable(tmp_blend)
        bpy.data.libraries.write(str(tmp_blend), {obj}, fake_user=True, compress=True)
        shared_replace.replace(tmp_blend, out_blend)
    finally:
        tmp_blend.unlink(missing_ok=True)
        obj.hide_viewport = was_vp
        obj.hide_render = was_ren
    thumb_path = _write_png_thumbnail(out_thumb, preview_rgba) if preview_rgba is not None else (
        str(out_thumb) if out_thumb.is_file() else "")
    record = dict(meta or {})
    record.update({
        "id": stem,
        "name": obj.name,
        "blend_path": str(out_blend),
        "thumb_path": thumb_path,
        "tris": int(record.get("tris", sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons))),
        "height_m": round(float(record.get("height_m", obj.dimensions.z)), 3),
        "width_m": round(float(record.get("width_m", max(obj.dimensions.x, obj.dimensions.y))), 3),
    })
    studio_state.atomic_json(out_meta, record)
    _reload_preview(out_thumb)
    return {"blend_path": str(out_blend), "thumb_path": thumb_path, "meta_path": str(out_meta)}


def list_library_plants():
    """List saved plants in Angelo's confined Foliage Library (sorted by name)."""
    root = library_root()
    items = []
    for blend in sorted(root.glob("*.blend"), key=lambda p: p.stem.lower()):
        if blend.is_symlink() or blend.name.startswith("."):
            continue
        meta = studio_state.read_json(blend.with_suffix(".json"), {})
        thumb = blend.with_suffix(".png")
        items.append({
            "id": blend.stem,
            "name": str(meta.get("name") or blend.stem),
            "blend_path": str(blend),
            "thumb_path": str(thumb) if (thumb.is_file() and not thumb.is_symlink()) else "",
            "tris": int(meta.get("tris", 0)),
            "height_m": float(meta.get("height_m", 0.0)),
            "width_m": float(meta.get("width_m", 0.0)),
            "shape": str(meta.get("shape", "FLOWER")),
        })
    return items


def import_library_plant(context, plant_id_or_path):
    """Append a saved plant from Angelo's confined Foliage Library into ``Angelo Foliage Assets``."""
    root = library_root().resolve()
    raw = Path(str(plant_id_or_path))
    candidate = raw if raw.is_absolute() else (root / f"{v300_path_guard.safe_filename(raw.stem)}.blend")
    if candidate.is_symlink():
        raise refusal(BAD_LIBRARY_FILE, code="READ_ONLY")
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        raise refusal(BAD_LIBRARY_FILE, code="READ_ONLY") from None
    if not resolved.is_file():
        raise refusal(NO_PLANT_IN_BLEND, code="VALIDATION", name=resolved.name)
    with bpy.data.libraries.load(str(resolved), link=False) as (data_from, data_to):
        data_to.objects = list(data_from.objects)
    imported = [obj for obj in (data_to.objects or []) if obj is not None and obj.type == "MESH"]
    if not imported:
        raise refusal(NO_PLANT_IN_BLEND, code="VALIDATION", name=resolved.name)
    plant = imported[0]
    for extra in imported[1:]:
        bpy.data.objects.remove(extra, do_unlink=True)
    coll = bpy.data.collections.get("Angelo Foliage Assets")
    if coll is None:
        coll = bpy.data.collections.new("Angelo Foliage Assets")  # i18n: Blender collection name
        context.scene.collection.children.link(coll)
    if plant.name not in coll.objects:
        coll.objects.link(plant)
    plant.hide_viewport = False
    plant.hide_render = False
    return plant


def delete_library_plant(plant_id):
    """Delete a saved plant (.blend, .json, .png) inside Angelo's confined Foliage Library."""
    root = library_root()
    stem = v300_path_guard.safe_filename(plant_id, fallback="")
    if not stem:
        return False
    removed = False
    for ext in (".blend", ".json", ".png"):
        p = root / f"{stem}{ext}"
        if p.exists() and not p.is_symlink():
            owned_paths.require_writable(p)
            shared_replace.remove(p)
            removed = True
    return removed


def _preview_collection():
    global _PREVIEWS
    if _PREVIEWS is None:
        _PREVIEWS = bpy.utils.previews.new()
    return _PREVIEWS


def _reload_preview(path):
    if _PREVIEWS is None:
        return
    key = str(path)
    if key in _PREVIEWS:
        try:
            del _PREVIEWS[key]
        except KeyError:
            pass


def thumbnail_icon_id(path):
    """Return a cached Blender icon_id for a local image file, or 0 if unavailable."""
    if not path:
        return 0
    p = Path(path)
    if not p.is_file() or p.is_symlink():
        return 0
    coll = _preview_collection()
    key = str(p)
    if key not in coll:
        try:
            coll.load(key, key, "IMAGE")
        except Exception:
            return 0
    entry = coll.get(key)
    return int(entry.icon_id) if entry is not None else 0


def clear_previews():
    global _PREVIEWS
    if _PREVIEWS is not None:
        try:
            bpy.utils.previews.remove(_PREVIEWS)
        except Exception:
            pass
        _PREVIEWS = None
