# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender image I/O (sRGB/float/EXR), material slot isolation & orphan cleanup for Image to PBR."""

import os
from pathlib import Path

import bpy
import numpy as np

from . import color_spaces
from .image_to_pbr_filters import linear_to_srgb, resize_rgba_bilinear, sanitize_rgba
from .image_to_pbr_shader import (  # noqa: F401
    POM_OWNED_PROP,
    PREVIEW_PROP,
    SLOT_PROP,
    build_pbr_shader_tree,
    get_preview_channel,
    set_preview_channel,
    update_live_shader_params,
)
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path, safe_filename

OWNED_PROP = "angelo_i2pbr_img"


def find_slot_image(mat, slot_key):
    """Return the Blender Image attached to the ``slot_key``-tagged node on ``mat``, or None."""
    if mat is None or mat.node_tree is None:
        return None
    for node in mat.node_tree.nodes:
        if node.type == "TEX_IMAGE" and node.get(SLOT_PROP) == slot_key and node.image is not None:
            return node.image
    return None


def find_owned_image(mat, slot_key):
    """Return an exclusively-owned packed image on ``mat``, never clobbering shared/unrelated images."""
    if mat is None or mat.users > 1:
        return None
    img = find_slot_image(mat, slot_key)
    if img is not None and img.get(OWNED_PROP) and img.users <= 1:
        return img
    return None


def collect_owned_resources(mat):
    """Capture owned images & POM node groups on a private material BEFORE rebuilding its node tree."""
    if mat is None or mat.node_tree is None or mat.users > 1:
        return [], []
    imgs, pom_grps = [], []
    seen_i, seen_g = set(), set()
    for node in mat.node_tree.nodes:
        if node.type == "TEX_IMAGE" and node.image is not None and node.image.get(OWNED_PROP):
            uid = node.image.as_pointer()
            if uid not in seen_i:
                seen_i.add(uid)
                imgs.append(node.image)
        elif node.type == "GROUP" and node.name == "Angelo_POM" and node.node_tree is not None:
            grp = node.node_tree
            if grp.get(POM_OWNED_PROP) and grp.users <= 1:
                uid = grp.as_pointer()
                if uid not in seen_g:
                    seen_g.add(uid)
                    pom_grps.append(grp)
    return imgs, pom_grps


def detach_owned_pom_groups(mat, *, stage=None):
    """Detach and free owned POM groups before image reuse check so HEIGHT.users drops back to 1."""
    if stage is not None or mat is None or mat.node_tree is None or mat.users > 1:
        return
    for node in list(mat.node_tree.nodes):
        if node.type == "GROUP" and node.name == "Angelo_POM" and node.node_tree is not None:
            grp = node.node_tree
            if grp.get(POM_OWNED_PROP) and grp.users <= 1:
                node.node_tree = None
                if grp.users == 0:
                    bpy.data.node_groups.remove(grp)


def cleanup_orphaned_resources(old_imgs, old_pom_grps, keep_imgs, keep_pom_grp=None, *, stage=None):
    """Remove replaced owned images & POM node groups in direct mode so RETUNE never leaks."""
    if stage is not None:
        return
    keep_i_ptrs = {img.as_pointer() for img in keep_imgs if img is not None}
    keep_g_ptr = keep_pom_grp.as_pointer() if keep_pom_grp is not None else None
    for grp in old_pom_grps:
        try:
            if grp.as_pointer() != keep_g_ptr and grp.users == 0:
                bpy.data.node_groups.remove(grp)
        except ReferenceError:
            pass
    for img in old_imgs:
        try:
            if img.as_pointer() not in keep_i_ptrs and img.users == 0:
                bpy.data.images.remove(img)
        except ReferenceError:
            pass


def read_blender_image_rgba(img):
    """Read any Blender Image (1/2/3/4+ channels, 8-bit sRGB or float/EXR/16-bit PNG) -> ``(rgba, is_linear)``."""
    w, h = int(img.size[0]), int(img.size[1])
    if w <= 0 or h <= 0:
        raise RefusalError(f"Source image '{img.name}' has zero dimensions or failed to load", code="VALIDATION")
    if w * h > 64 * 1024 * 1024:
        raise RefusalError(f"Source image '{img.name}' exceeds 64 MP safety limit", code="VALIDATION")

    ch = max(1, int(getattr(img, "channels", 4) or 4))
    flat = np.empty(w * h * ch, dtype=np.float32)
    img.pixels.foreach_get(flat)
    raw = np.nan_to_num(flat.reshape((h, w, ch)), nan=0.0, posinf=1.0, neginf=0.0)
    rgba = np.ones((h, w, 4), dtype=np.float32)
    if ch == 1:
        rgba[..., 0] = rgba[..., 1] = rgba[..., 2] = raw[..., 0]
    elif ch == 2:
        rgba[..., 0] = rgba[..., 1] = rgba[..., 2] = raw[..., 0]
        rgba[..., 3] = np.clip(raw[..., 1], 0.0, 1.0)
    elif ch == 3:
        rgba[..., :3] = raw
    else:
        rgba[..., :3] = raw[..., :3]
        rgba[..., 3] = np.clip(raw[..., 3], 0.0, 1.0)

    is_float = bool(getattr(img, "is_float", False))
    cs_kind = color_spaces.kind(img.colorspace_settings)
    if is_float:
        if getattr(img, "alpha_mode", "STRAIGHT") != "CHANNEL_PACKED" and cs_kind != "data":
            a = rgba[..., 3:4]
            rgba[..., :3] = np.where(a > 1e-4, rgba[..., :3] / np.maximum(a, 1e-4), rgba[..., :3])
        is_linear = True
    else:
        is_linear = cs_kind != "srgb"
    return rgba, is_linear


def write_blender_image(name, arr_hwc, *, non_color=False, float_buffer=False, pack=True, stage=None, owned_img=None):
    """Write ``(H, W)`` / ``(H, W, 3)`` / ``(H, W, 4)`` float32 array into a Blender Image."""
    raw = np.nan_to_num(np.asarray(arr_hwc, dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0)
    h, w = int(raw.shape[0]), int(raw.shape[1])
    if raw.ndim == 2:
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[..., 0] = rgba[..., 1] = rgba[..., 2] = raw
    elif raw.shape[2] == 3:
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[..., :3] = raw
    else:
        rgba = raw

    img = None
    if (stage is None and owned_img is not None and owned_img.users <= 1
            and tuple(owned_img.size) == (w, h) and bool(owned_img.is_float) == bool(float_buffer)):
        img = owned_img
    if img is None:
        img = bpy.data.images.new(name, width=w, height=h, alpha=True, float_buffer=bool(float_buffer))
        if stage is not None and hasattr(stage, "track_id"):
            stage.track_id(img)
    if non_color:
        color_spaces.mark_stored(img.colorspace_settings)
    else:
        color_spaces.mark_srgb(img.colorspace_settings)
    img.pixels.foreach_set(np.clip(rgba, 0.0, 1.0).astype(np.float32).ravel())
    img.update()
    if pack:
        try:
            img.pack()
        except RuntimeError:
            pass
    img[OWNED_PROP] = True
    return img


def _narrow_workspace_path(filepath, workspace_root):
    """Confine ``filepath`` strictly within ``workspace_root`` before passing to ``require_read_path``."""
    root = os.path.realpath(str(workspace_root))
    raw = str(filepath)
    cand = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(root, raw))
    if cand != root and not cand.startswith(root + os.sep):
        raise RefusalError(f"Path '{filepath}' escapes workspace root", code="READ_ONLY")
    return cand


def resolve_source_image(params, existing_mat=None, *, allow_reuse=False, recipe_loader=None, stage=None):
    """Resolve source pixels ``(rgba_hw4, is_linear, stem_name, source_meta)`` with strict path confinement."""
    filepath = (params.get("filepath") or "").strip()
    image_name = (params.get("image_name") or "").strip()
    workspace_root = (params.get("workspace_root") or "").strip() or None

    if not filepath and not image_name and existing_mat is not None:
        src_node_img = find_slot_image(existing_mat, "SOURCE")
        rec = (recipe_loader(existing_mat) if recipe_loader else None) or {}
        if src_node_img is not None and src_node_img.size[0] > 0 and src_node_img.size[1] > 0:
            image_name = src_node_img.name
        else:
            image_name = str(rec.get("source_image") or "")
        filepath = str(rec.get("source_filepath") or "")

    if image_name:
        img = bpy.data.images.get(image_name)
        if img is not None and img.size[0] > 0 and img.size[1] > 0:
            arr, is_lin = read_blender_image_rgba(img)
            stem = safe_filename(Path(img.name).stem.replace("_I2PBR_Source", ""), fallback="PhotoPBR")
            out_img_name = img.name
            if stage is not None and img not in getattr(stage, "owned_ids", ()):
                # Never link a staged material to an unowned live image: make a tracked staged copy!
                src_buf, _ = sanitize_rgba(arr, is_linear=is_lin)
                if is_lin:
                    src_buf = src_buf.copy()
                    src_buf[..., :3] = linear_to_srgb(src_buf[..., :3])
                staged_copy = write_blender_image(
                    f"{stem}_I2PBR_Source", src_buf, non_color=False, float_buffer=False,
                    pack=bool(params.get("pack_images", True)), stage=stage, owned_img=None,
                )
                out_img_name = staged_copy.name
            return arr, is_lin, stem, {"source_image": out_img_name, "source_filepath": filepath or getattr(img, "filepath", "")}
        if not filepath:
            raise RefusalError(f"Source image '{image_name}' not found in Blender", code="VALIDATION")

    if not filepath:
        raise RefusalError("Image to PBR requires a source photo filepath or loaded image_name", code="VALIDATION")

    # Security P0-1: workspace_root may ONLY narrow; require_read_path(..., forbid_symlinks=True) is ALWAYS enforced!
    raw_fp = _narrow_workspace_path(filepath, workspace_root) if workspace_root else filepath
    resolved_path = require_read_path(raw_fp, forbid_symlinks=True)
    if not resolved_path.is_file():
        raise RefusalError(f"Source image file not found: {resolved_path}", code="VALIDATION")

    try:
        loaded = bpy.data.images.load(str(resolved_path), check_existing=False)
    except RuntimeError as exc:
        raise RefusalError(f"Blender could not read image '{resolved_path.name}': {exc}", code="VALIDATION") from exc

    try:
        arr, is_lin = read_blender_image_rgba(loaded)
    finally:
        if loaded.users == 0:
            bpy.data.images.remove(loaded)

    stem = safe_filename(resolved_path.stem, fallback="PhotoPBR")
    cap = max(2048, int(params.get("resolution") or 1024))
    src_buf, _ = sanitize_rgba(arr, is_linear=is_lin)
    if max(src_buf.shape[0], src_buf.shape[1]) > cap:
        sc = float(cap) / float(max(src_buf.shape[0], src_buf.shape[1]))
        src_buf = resize_rgba_bilinear(src_buf, max(4, int(round(src_buf.shape[0] * sc))), max(4, int(round(src_buf.shape[1] * sc))))
    if is_lin:
        src_buf = src_buf.copy()
        src_buf[..., :3] = linear_to_srgb(src_buf[..., :3])

    reuse_src = find_owned_image(existing_mat, "SOURCE") if allow_reuse else None
    src_copy = write_blender_image(
        f"{stem}_I2PBR_Source", src_buf, non_color=False, float_buffer=False,
        pack=bool(params.get("pack_images", True)), stage=stage, owned_img=reuse_src,
    )
    return arr, is_lin, stem, {"source_image": src_copy.name, "source_filepath": str(resolved_path)}


def acquire_material(obj, mat_name, slot_index, *, recipe_loader, stage=None, allow_retune_active=False):
    """Acquire or create a private material for ``obj`` respecting linked/override/multi-user & staging rules."""
    if (obj.library is not None or getattr(obj, "override_library", None) is not None
            or obj.data is None or obj.data.library is not None
            or getattr(obj.data, "override_library", None) is not None):
        raise RefusalError("Cannot modify a linked or library-overridden object or mesh", code="READ_ONLY")

    existing = None
    if 0 <= slot_index < len(obj.material_slots):
        existing = obj.material_slots[slot_index].material
    elif obj.active_material is not None:
        existing = obj.active_material

    if allow_retune_active and existing is not None:
        if existing.library is not None or getattr(existing, "override_library", None) is not None:
            raise RefusalError("Cannot edit a linked or library-overridden material in place", code="READ_ONLY")
        if stage is None and existing.users <= 1 and recipe_loader(existing) is not None:
            return existing, existing

    mat = bpy.data.materials.new(name=mat_name)
    if mat.node_tree is None:
        mat.use_nodes = True
    if stage is not None and hasattr(stage, "track_id"):
        stage.track_id(mat)
        if mat.node_tree is not None and hasattr(stage, "owned_ids"):
            stage.owned_ids.add(mat.node_tree)
    reuse = existing if (allow_retune_active and stage is None and existing is not None and existing.users <= 1) else None
    return mat, reuse


def assign_material_slot(obj, mat, slot_index):
    """Assign ``mat`` to ``obj``'s slot without clobbering ``mesh.materials`` on OBJECT-linked slots."""
    mesh = obj.data
    if slot_index >= 0:
        if slot_index > len(mesh.materials) or slot_index >= 32:
            raise RefusalError("Material slot index out of range", code="VALIDATION")
        if slot_index < len(obj.material_slots) and obj.material_slots[slot_index].link == "OBJECT":
            obj.material_slots[slot_index].material = mat
        elif slot_index == len(mesh.materials):
            mesh.materials.append(mat)
            obj.material_slots[slot_index].material = mat
        else:
            mesh.materials[slot_index] = mat
            obj.material_slots[slot_index].material = mat
        obj.active_material_index = slot_index
        return slot_index
    if not obj.material_slots:
        mesh.materials.append(mat)
        obj.active_material_index = 0
        return 0
    idx = max(0, min(obj.active_material_index, len(obj.material_slots) - 1))
    if obj.material_slots[idx].link == "OBJECT":
        obj.material_slots[idx].material = mat
    else:
        if idx < len(mesh.materials):
            mesh.materials[idx] = mat
        obj.material_slots[idx].material = mat
    return idx
