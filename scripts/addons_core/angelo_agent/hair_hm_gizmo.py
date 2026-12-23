# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Receipt state, recipe/image ownership helpers, and 3D Light Direction Gizmo for Hair HM Studio."""

import json

import bpy
from mathutils import Vector
import numpy as np

from . import hair_hm_spec as hspec, hair_texture_spec as tex_v1_spec

_LAST_RECEIPT = {}


def last_receipt():
    return dict(_LAST_RECEIPT)


def _set_receipt(data):
    _LAST_RECEIPT.clear()
    _LAST_RECEIPT.update(data)


# ---------------------------------------------------------------------------
# Recipe, Image, & UV Ownership Helpers
# ---------------------------------------------------------------------------

def read_hm_recipe(mat):
    if mat is None or hspec.HM_PROP not in mat:
        return None
    raw = mat.get(hspec.HM_PROP)
    if not isinstance(raw, str):
        return None
    try:
        return hspec.normalize_hm_recipe(json.loads(raw))
    except (ValueError, TypeError):
        return None


def _write_hm_recipe(mat, recipe):
    norm = hspec.normalize_hm_recipe(recipe)
    mat[hspec.HM_PROP] = json.dumps(norm, separators=(",", ":"))
    return norm


def _find_owned_hm_image(mat, slot_key):
    if mat is None or mat.node_tree is None or not slot_key:
        return None
    for node in mat.node_tree.nodes:
        if node.type == "TEX_IMAGE" and node.get("angelo_hair_hm_slot") == slot_key and node.image is not None:
            img = node.image
            if img.get("angelo_hair_hm_img") and img.users <= 1:
                return img
    return None


def _write_packed_hm_image(name, arr_hwc, *, colorspace="Non-Color", stage=None, owned_img=None):
    """Write float32 image array into an owned packed Blender Image (reuses in-place for live sliders)."""
    h, w = int(arr_hwc.shape[0]), int(arr_hwc.shape[1])
    if arr_hwc.ndim == 2:
        rgba = np.empty((h, w, 4), dtype=np.float32)
        rgba[..., 0] = arr_hwc
        rgba[..., 1] = arr_hwc
        rgba[..., 2] = arr_hwc
        rgba[..., 3] = 1.0
    elif arr_hwc.shape[2] == 3:
        rgba = np.empty((h, w, 4), dtype=np.float32)
        rgba[..., :3] = arr_hwc
        rgba[..., 3] = 1.0
    else:
        rgba = np.asarray(arr_hwc, dtype=np.float32)

    img = None
    if stage is None and owned_img is not None and owned_img.users <= 1 and tuple(owned_img.size) == (w, h):
        img = owned_img
    if img is None:
        img = bpy.data.images.new(name, width=w, height=h, alpha=True, float_buffer=False)
        if stage is not None:
            stage.track_id(img)
    try:
        img.colorspace_settings.name = colorspace
    except (TypeError, ValueError):
        pass
    img.alpha_mode = "CHANNEL_PACKED"
    img.pixels.foreach_set(np.clip(rgba, 0.0, 1.0).ravel())
    img.update()
    img.pack()
    img["angelo_hair_hm_img"] = True
    return img


def _strand_uv_boxes(analysis, face_uvs):
    boxes = {}
    if not face_uvs:
        return boxes
    for strand in analysis.strands:
        us, vs = [], []
        for fi in strand.face_indices:
            if fi < len(face_uvs):
                for u, v in face_uvs[fi]:
                    us.append(u)
                    vs.append(v)
        if us and vs and (max(us) - min(us) > 1e-4) and (max(vs) - min(vs) > 1e-4):
            boxes[strand.strand_id] = (min(us), min(vs), max(us), max(vs))
    return boxes


def _read_existing_hm_overlay(mat):
    """Read painted Hair Texture v1 ``channel == 'HM'`` overlay pixels if present on ``mat``."""
    if mat is None or mat.node_tree is None:
        return None
    node = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.get(tex_v1_spec.HM_TEXTURE)), None)
    if node is None or node.image is None or not node.image.has_data:
        return None
    w, h = int(node.image.size[0]), int(node.image.size[1])
    if w <= 0 or h <= 0 or node.image.channels != 4:
        return None
    buf = np.empty((h, w, 4), dtype=np.float32)
    node.image.pixels.foreach_get(buf.ravel())
    return buf


# ---------------------------------------------------------------------------
# 3D Viewport Light Direction Gizmo & Autoexec-Safe Native Drivers
# ---------------------------------------------------------------------------

def _direction_to_euler_z(direction):
    """Orient local +Z of an Empty/Light gizmo along ``direction``."""
    v = Vector(direction)
    if v.length < 1e-6:
        v = Vector((0.42, -0.68, 0.60))
    v.normalize()
    quat = v.to_track_quat("Z", "Y")
    return quat.to_euler("XYZ")


def _light_obj_direction(light_obj, fallback=(0.42, -0.68, 0.60)):
    if light_obj is None:
        v = Vector(fallback)
        return v.normalized() if v.length > 1e-6 else Vector((0.42, -0.68, 0.60)).normalized()
    v = light_obj.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0))
    return v.normalized() if v.length > 1e-6 else Vector(fallback).normalized()


def ensure_hm_light_gizmo(context, hair_obj, *, existing_name="", light_dir=(0.42, -0.68, 0.60), stage=None):
    """Find or create a clean 3D viewport CONE Empty light-direction gizmo next to ``hair_obj``."""
    if existing_name:
        found = bpy.data.objects.get(existing_name)
        if found is not None and (stage is None or found in stage.owned_ids or found.name in bpy.data.objects):
            return found, False

    gizmo_name = f"{hair_obj.name[:44]}_HM_LightDir"
    existing = bpy.data.objects.get(gizmo_name)
    if existing is not None and existing.get(hspec.HM_LIGHT_GIZMO_PROP) and stage is None:
        return existing, False

    gizmo = bpy.data.objects.new(gizmo_name, None)
    gizmo.empty_display_type = "CONE"
    gizmo.empty_display_size = 0.075
    gizmo[hspec.HM_LIGHT_GIZMO_PROP] = True

    # Place neatly beside the upper-right front of the hair bounds
    if hair_obj.data and len(hair_obj.data.vertices):
        pts = [hair_obj.matrix_world @ v.co for v in hair_obj.data.vertices]
        cx = 0.5 * (min(p.x for p in pts) + max(p.x for p in pts))
        cy = min(p.y for p in pts)
        cz = max(p.z for p in pts)
        span = max(0.12, max(p.x for p in pts) - min(p.x for p in pts))
        gizmo.location = (cx + span * 0.85, cy - span * 0.65, cz + span * 0.25)
    else:
        gizmo.location = (0.25, -0.25, 0.25)
    gizmo.rotation_mode = "XYZ"
    gizmo.rotation_euler = _direction_to_euler_z(light_dir)

    if stage is not None:
        stage.track_id(gizmo)
        stage.collection.objects.link(gizmo)
    else:
        cols = list(hair_obj.users_collection) or [context.scene.collection]
        for col in cols:
            if col.objects.get(gizmo.name) != gizmo:
                col.objects.link(gizmo)
    return gizmo, True


def _attach_hm_light_drivers(tree, light_obj, target_socket, *, tag_fn):
    """Attach 3 native TRANSFORMS AVERAGE drivers (zero Python expressions!) to drive ``LightDir`` live."""
    if light_obj is None:
        return False
    comb = tag_fn(tree.nodes.new("ShaderNodeCombineXYZ"), (-980, -340))
    comb.label = "HM Light Euler"
    rot = tag_fn(tree.nodes.new("ShaderNodeVectorRotate"), (-760, -340))
    rot.label = "HM Light Dir"
    rot.rotation_type = "EULER_XYZ"
    rot.inputs["Vector"].default_value = (0.0, 0.0, 1.0)
    euler = light_obj.matrix_world.to_euler("XYZ")
    for idx, (axis, tr_type, val) in enumerate((("X", "ROT_X", euler.x), ("Y", "ROT_Y", euler.y), ("Z", "ROT_Z", euler.z))):
        vnode = tag_fn(tree.nodes.new("ShaderNodeValue"), (-1220, -260 - idx * 90))
        vnode.label = f"HM Light Rot {axis}"
        vnode.outputs[0].default_value = float(val)
        fcu = vnode.outputs[0].driver_add("default_value")
        fcu.driver.type = "AVERAGE"
        var = fcu.driver.variables.new()
        var.name = f"r{axis.lower()}"
        var.type = "TRANSFORMS"
        var.targets[0].id = light_obj
        var.targets[0].transform_type = tr_type
        var.targets[0].transform_space = "WORLD_SPACE"
        var.targets[0].rotation_mode = "XYZ"
        tree.links.new(vnode.outputs[0], comb.inputs[axis])
    tree.links.new(comb.outputs["Vector"], rot.inputs["Rotation"])
    tree.links.new(rot.outputs["Vector"], target_socket)
    return True
