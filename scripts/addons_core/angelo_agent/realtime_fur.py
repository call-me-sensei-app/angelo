# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV-locked fur for skinned meshes. Generate two packed textures once, then use the native PBR shader."""

import bpy
import numpy as np

from . import color_spaces
from .bake_maps_encode import srgb_encode

TAG = "angelo_realtime_fur_v1"
PREVIOUS = "angelo_fur_previous"
RECIPE = "angelo_fur_recipe"
SIZE = 512


def _noise(rng, u, v, across, along):
    """Periodic value noise, stretched along the fibre axis. Sample at texel centres."""
    grid = rng.random((along, across), dtype=np.float32)
    x, y = u * across, v * along
    ix, iy = np.floor(x).astype(np.int32), np.floor(y).astype(np.int32)
    a, b = x - ix.astype(np.float32), y - iy.astype(np.float32)
    a, b = a * a * (3 - 2 * a), b * b * (3 - 2 * b)
    x0, x1 = ix % across, (ix + 1) % across
    y0, y1 = iy % along, (iy + 1) % along
    return ((1 - b) * ((1 - a) * grid[y0, x0] + a * grid[y0, x1]) +
            b * ((1 - a) * grid[y1, x0] + a * grid[y1, x1]))


def _smooth(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def _locks(rng, u, v, strands, across, rows):
    """Paint overlapping rows from their pointed ends back to their roots, with periodic seam neighbours."""
    y = v * rows
    row = np.floor(y).astype(np.int32)
    grid = rng.random((rows, across, 4), dtype=np.float32)
    offsets = rng.random(rows, dtype=np.float32)
    ridge = np.zeros_like(v)
    shift = np.zeros_like(v)
    for step in (0, 1, 2):
        j = (row - step) % rows
        t = y - np.floor(y) + step
        x = u * across + offsets[j] + 0.13 * (t - 1) ** 2
        ix = np.floor(x).astype(np.int32)
        for side in (-1, 1, 0):
            r = grid[j, (ix + side) % across]
            h = (t + 0.12 * (strands - 0.5)) / (1.2 + 0.95 * r[..., 0])
            spine = (r[..., 1] - 0.5) * (0.28 + 0.84 * h * h)
            d = np.abs(x - np.floor(x) - side - 0.5 - spine + 0.21 * (strands - 0.5))
            width = (0.51 + 0.32 * r[..., 2]) * (1 - h * h)
            edge = _smooth((width - d) * 14)
            cover = edge * _smooth(h * 3.5)
            arc = 0.84 - 0.46 * d + 0.27 * (r[..., 3] - 0.5) - 0.15 * h
            ridge += (arc - ridge) * cover
            shift += (0.10 * (r[..., 3] - 0.5) - 0.048 * h - shift) * cover
    return ridge, shift


def maps(root, tip, direction, length, density, seed, clumping=0.85, clumps=29, middle=(0.29, 0.22, 0.47)):
    """Return linear albedo and OpenGL tangent normals. Direction follows the render UV, even after skinning."""
    rng = np.random.default_rng(seed)
    v, u = (np.indices((SIZE, SIZE), dtype=np.float32) + 0.5) / SIZE
    if direction.endswith('U'):
        u, v = v, u
    if direction.startswith('NEG'):
        v = 1 - v
    along = max(3, round(12 / length))
    bent = u + 0.048 * (_noise(rng, u, v, 7, 4) - 0.5)
    locks = _noise(rng, bent, v, density // 4, along)
    strands = _noise(rng, bent + 0.007 * locks, v, density, along * 2)
    grain = _noise(rng, bent, v, min(256, density * 2), along * 3)
    pile = 0.45 * locks + 0.38 * strands + 0.17 * grain
    t = np.clip((v + 0.22 * (pile - 0.5) - 0.22) / 0.63, 0, 1)
    t = (t * t * (3 - 2 * t))[..., None]
    color = np.array(root, dtype=np.float32) * (1 - t) + np.array(tip, dtype=np.float32) * t
    color *= (0.48 + 0.85 * pile)[..., None]
    if clumping:
        ridge, shift = _locks(rng, bent, v, 0.7 * strands + 0.3 * grain, clumps, max(3, round(9 / length)))
        dyed = v + shift + 0.035 * (strands - 0.5) + 0.02 * (grain - 0.5)
        blend = _smooth((dyed - 0.26) / 0.27)[..., None]
        end = _smooth((dyed - 0.56) / 0.26)[..., None]
        ink = np.array(root, np.float32) * (1 - blend) + np.array(middle, np.float32) * blend
        ink = ink * (1 - end) + np.array(tip, np.float32) * end
        ink *= (0.56 + 0.48 * ridge + 0.15 * strands)[..., None]
        color += clumping * (ink - color)
        pile += clumping * (0.47 * ridge + 0.11 * strands - pile)
    # Derivatives in the original UV axes, including the wrap boundary.
    slopes = [np.roll(pile, 1, axis) - np.roll(pile, -1, axis) for axis in (1, 0)]
    normal = np.stack((*slopes, np.full_like(pile, 0.48)), axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    return np.clip(color, 0, 1), 0.5 + 0.5 * normal


def _image(name, pixels, data, created):
    image = bpy.data.images.new(name, width=SIZE, height=SIZE, alpha=False)
    created.append(image)
    if data:
        color_spaces.mark_stored(image.colorspace_settings)
    else:
        color_spaces.mark_srgb(image.colorspace_settings)
        pixels = srgb_encode(pixels)
    rgba = np.ones((SIZE, SIZE, 4), dtype=np.float32)
    rgba[:, :, :3] = pixels
    image.pixels.foreach_set(rgba.ravel())
    image.update()
    image.pack()
    if not image.packed_file:
        raise RuntimeError("Could not pack the fur texture")
    return image


def _shader(mat, albedo, normals, direction, created):
    tree = mat.node_tree
    tree.nodes.clear()
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (0, 200)
    bsdf.inputs["Roughness"].default_value = 0.66
    bsdf.inputs["Sheen Weight"].default_value = 0.52
    bsdf.inputs["Sheen Tint"].default_value = (0.52, 0.46, 0.58, 1)
    bsdf.inputs["Sheen Roughness"].default_value = 0.55
    bsdf.inputs["Anisotropic"].default_value = 0.48
    bsdf.inputs["Anisotropic Rotation"].default_value = 0.25 if direction.endswith('V') else 0.0
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (340, 200)
    tree.links.new(bsdf.outputs[0], output.inputs["Surface"])
    base = tree.nodes.new("ShaderNodeTexImage")
    base.location = (-630, 320)
    base.image = _image("Fur Albedo", albedo, False, created)
    tree.links.new(base.outputs["Color"], bsdf.inputs["Base Color"])
    fibres = tree.nodes.new("ShaderNodeTexImage")
    fibres.location = (-630, -40)
    fibres.image = _image("Fur Normal", normals, True, created)
    normal = tree.nodes.new("ShaderNodeNormalMap")
    normal.location = (-300, -40)
    normal.inputs["Strength"].default_value = 0.72
    tree.links.new(fibres.outputs["Color"], normal.inputs["Color"])
    tree.links.new(normal.outputs["Normal"], bsdf.inputs["Normal"])
    mat.diffuse_color = (*albedo.mean(axis=(0, 1)), 1.0)
    mat.roughness = 0.66
    mat.use_backface_culling = True


def active(obj):
    mat = obj.active_material
    return mat if mat and mat.get(TAG) in ('EMPTY', 'DATA', 'OBJECT') else None


def shared_mesh(obj):
    # Reference counts can include temporary export users and a fake user.
    return obj.data.users > 1 and any(other != obj and other.data == obj.data for other in bpy.data.objects)


def install(obj, coat, **params):
    """Keep the mesh's material bindings intact. Only an empty single-user mesh needs a new slot."""
    albedo, normals = maps(**params)
    created = []
    previous = obj.active_material
    link = obj.material_slots[obj.active_material_index].link if obj.material_slots else 'EMPTY'
    mat = bpy.data.materials.new("Angelo Fur")
    added = False
    try:
        _shader(mat, albedo, normals, params["direction"], created)
        mat[RECIPE] = params
        old = active(obj) if link == 'OBJECT' else None
        mat[TAG] = old[TAG] if old else link
        if old:
            # Rebuild locally so linked copies keep their maps and Remove still restores the original binding.
            if old.get(PREVIOUS):
                mat[PREVIOUS] = old[PREVIOUS]
        elif link == 'OBJECT' and previous:
            mat[PREVIOUS] = previous
        if link == 'EMPTY':
            obj.data.materials.append(None)
            added = True
        slot = obj.material_slots[obj.active_material_index]
        slot.link = 'OBJECT'
        slot.material = mat
        if coat:
            obj.modifiers.remove(coat)
    except Exception:
        if added:
            obj.data.materials.clear()
        elif link != 'EMPTY':
            slot = obj.material_slots[obj.active_material_index]
            if slot.link == 'OBJECT':
                slot.material = previous if link == 'OBJECT' else None
                slot.link = link
        bpy.data.materials.remove(mat)
        for image in created:
            bpy.data.images.remove(image)
        raise


def remove(obj):
    """Restore the source binding, keeping any new slot assignments made after installation."""
    mat = active(obj)
    slot = obj.material_slots[obj.active_material_index]
    if mat[TAG] == 'OBJECT':
        slot.material = mat.get(PREVIOUS)
    else:
        slot.material = None
        slot.link = 'DATA'
        if (mat[TAG] == 'EMPTY' and len(obj.material_slots) == 1 and not slot.material
                and obj.data.is_editable and not shared_mesh(obj)):
            obj.data.materials.clear()
