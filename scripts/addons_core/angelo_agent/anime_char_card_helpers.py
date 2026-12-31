# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared head-ellipsoid, color-sampling, and lighting-aim helpers for ``anime_card_ops.py``."""

import json

from mathutils import Vector

from . import action_anime_helpers as helpers
from .anime_char_common import LANDMARK_PROP
from .refusal_codes import RefusalError


def outline_modifiers(obj):
    return [m for m in obj.modifiers if m.type == "SOLIDIFY" and m.material_offset > 0]


def assign_cel_material(obj, material):
    mesh = obj.data
    outline_mods = outline_modifiers(obj)
    ink_slot = (len(mesh.materials) - 1) if (outline_mods and len(mesh.materials) > 0) else None
    if ink_slot is not None:
        if len(mesh.materials) == 2 and mesh.materials[0] is None:
            slot = 0
            mesh.materials[0] = material
        else:
            if len(mesh.materials) >= 32:
                raise RefusalError("Exceeded maximum of 32 material slots", code="VALIDATION")
            ink_mat = mesh.materials[ink_slot]
            mesh.materials.append(ink_mat)
            mesh.materials[ink_slot] = material
            slot = ink_slot
            for mod in outline_mods:
                mod.material_offset = ink_slot + 1
    else:
        if len(mesh.materials) >= 32:
            raise RefusalError("Exceeded maximum of 32 material slots", code="VALIDATION")
        slot = len(mesh.materials)
        mesh.materials.append(material)
    for poly in mesh.polygons:
        poly.material_index = slot
    obj.active_material_index = slot


def sample_object_linear_color(obj):
    """Read existing active/first material base color in scene-linear RGBA, or None if unset."""
    mats = getattr(getattr(obj, "data", None), "materials", None) or ()
    mat = (obj.active_material if getattr(obj, "active_material", None) is not None
           else next((m for m in mats if m), None))
    if mat is None:
        return None
    tree = getattr(mat, "node_tree", None)
    if tree is not None:
        for node in tree.nodes:
            if node.type == "GROUP" and "SkinColor" in node.inputs:
                return [float(c) for c in node.inputs["SkinColor"].default_value[:4]]
            if node.type == "BSDF_PRINCIPLED" and not node.inputs["Base Color"].is_linked:
                return [float(c) for c in node.inputs["Base Color"].default_value[:4]]
            if node.type == "BSDF_TOON" and not node.inputs["Color"].is_linked:
                return [float(c) for c in node.inputs["Color"].default_value[:4]]
    dc = tuple(float(c) for c in getattr(mat, "diffuse_color", (0.8, 0.8, 0.8, 1.0)))
    if any(abs(dc[i] - 0.8) > 0.02 for i in range(3)):
        return [dc[0], dc[1], dc[2], dc[3] if len(dc) > 3 else 1.0]
    return None


def resolve_head_ellipsoid(obj):
    """Fit face-normal ellipsoid strictly to the head/face region (never a 1.58m full body)."""
    mesh = obj.data
    raw = obj.get(LANDMARK_PROP)
    face_vg = obj.vertex_groups.get("angelo_face") or obj.vertex_groups.get("angelo_head")
    weights = helpers.vertex_group_weights(mesh, face_vg.index) if face_vg is not None else None
    has_body = bool(weights is not None and sum(1 for w in weights if w > 0.2) < len(mesh.vertices) * 0.92)
    mask_vg = face_vg if has_body else None

    if isinstance(raw, str):
        try:
            lm = json.loads(raw)
            hc = [float(c) for c in lm["head_center"]]
            rr = [max(float(c) * 1.06, 1e-3) for c in lm.get("head_radii", [0.10, 0.11, 0.12])]
            return hc, rr, mask_vg, weights
        except (ValueError, KeyError, TypeError):
            pass

    if weights is not None and any(w > 1e-5 for w in weights):
        center, radii = helpers.fit_ellipsoid(mesh, weights, None, None)
        return center, radii, mask_vg, weights

    coords = [v.co for v in mesh.vertices]
    if coords:
        lo = [min(c[a] for c in coords) for a in range(3)]
        hi = [max(c[a] for c in coords) for a in range(3)]
        span = [hi[a] - lo[a] for a in range(3)]
        if span[2] > 1.8 * max(span[0], span[1], 1e-3):
            z_cut = hi[2] - span[2] * 0.18
            z_feather = max(span[2] * 0.04, 1e-3)
            top_w = [
                max(0.0, min(1.0, (v.co.z - (z_cut - z_feather)) / z_feather))
                for v in mesh.vertices
            ]
            center, radii = helpers.fit_ellipsoid(mesh, top_w, None, None)
            mask_name = "Angelo_HeadNormals_Mask"
            vg = obj.vertex_groups.get(mask_name) or obj.vertex_groups.new(name=mask_name)
            for idx, w in enumerate(top_w):
                if w > 1e-4:
                    vg.add([idx], float(w), "REPLACE")
            return center, radii, vg, top_w

    center, radii = helpers.fit_ellipsoid(mesh, None, None, None)
    return center, radii, None, None


def lighting_aim_point(active):
    """Return world-space chest/head aim point (~65% bbox height) instead of ground origin."""
    if active is None:
        return (0.0, 0.0, 1.0)
    bbox = getattr(active, "bound_box", None)
    if bbox:
        world_pts = [active.matrix_world @ Vector(corner) for corner in bbox]
        xs = [p.x for p in world_pts]
        ys = [p.y for p in world_pts]
        zs = [p.z for p in world_pts]
        z_span = max(zs) - min(zs)
        if z_span > 1e-3:
            return (0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), min(zs) + 0.65 * z_span)
    return tuple(active.matrix_world.translation)
