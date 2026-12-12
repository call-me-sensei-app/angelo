# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional Principled surface finishes for the garment's active material slot."""

import json
import math
from statistics import median

import bpy

from . import material_display_sync
from .action_pbr_ops import build_pbr_preset_graph
from .anime_char_shaders import srgb_to_linear_rgba
from .cloth_fabric_library import get_fabric_spec
from .garment_studio_spec import PATTERN_META_PROP, UV_METRIC_NAME

# Artistic defaults for the existing PBR patterns. Each row specifies roughness,
# grazing sheen, pattern scale per metre, and relief in millimetres.
_LEATHER = {
    "LEATHER_SOFT": (0.48, 0.10, 22, 0.12),
    "JACKET_LEATHER": (0.40, 0.07, 16, 0.20),
    "LEATHER_HEAVY": (0.45, 0.05, 11, 0.30),
    "FAUX_LEATHER": (0.34, 0.04, 18, 0.15),
}
_TEXTILES = {
    "SILK_CHIFFON": (0.36, 0.38, 15, 0.04),
    "SATIN_WEAVE": (0.31, 0.42, 16, 0.04),
    "TECHNICAL_NYLON": (0.44, 0.15, 12, 0.08),
    "HEAVY_DENIM": (0.78, 0.19, 6, 0.28),
    "WOOL_GABARDINE": (0.77, 0.40, 8, 0.18),
    "COTTON_FLEECE": (0.91, 0.62, 5, 0.32),
    "RIB_KNIT": (0.86, 0.34, 4, 0.25),
    "FRENCH_TERRY": (0.88, 0.46, 5, 0.24),
    "PLEATED_POLY_TWILL": (0.65, 0.24, 9, 0.13),
}
_FINISH = "angelo_fabric_finish"


def _coordinates(garment):
    """Return a UV layer and metres per UV unit, or generated space for missing/blank UVs."""
    mesh = garment.data
    layer = mesh.uv_layers.get(UV_METRIC_NAME) if PATTERN_META_PROP in mesh else None
    layer = layer or mesh.uv_layers.active
    if layer is not None:
        # A new empty UVMap may exist on imported garments. Sample at most
        # 32 faces, also estimating scale for normalized third-party UVs.
        ratios = []
        transform = garment.matrix_world.to_3x3()
        for i in range(0, len(mesh.polygons), max(1, (len(mesh.polygons) + 31) // 32)):
            start = mesh.polygons[i].loop_start
            a, b, c = (layer.uv[j].vector for j in range(start, start + 3))
            if abs((b - a).cross(c - a)) < 1e-12:
                continue
            if PATTERN_META_PROP in mesh and layer.name == UV_METRIC_NAME:
                return layer.name, 1.0
            p, q = (mesh.vertices[mesh.loops[j].vertex_index].co for j in (start, start + 1))
            ratio = (transform @ (q - p)).length / (b - a).length
            if math.isfinite(ratio) and ratio > 0:
                ratios.append(ratio)
        if ratios:
            return layer.name, median(ratios)
    return "", 1.0


def _satin(tree, lightweight, rgba):
    """Approximate a warp-faced five-end satin. Mapping is 16 units per metre."""
    nodes, link = tree.nodes, tree.links.new
    bsdf = nodes["Principled BSDF"]
    # Keep the specular reflection in the yarn direction. The tangent
    # already follows the cut, even on rotated and mirrored UV islands.
    bsdf.inputs["Anisotropic"].default_value = .85
    bsdf.inputs["Specular IOR Level"].default_value = .18 if lightweight else .34
    bsdf.inputs["Specular Tint"].default_value = tuple(.16 + .84 * x**.33 for x in rgba)
    bsdf.inputs["Sheen Weight"].default_value = .20 if lightweight else .26
    bsdf.inputs["Sheen Roughness"].default_value = .63

    def node(kind, name, x, y):
        n = nodes.new("ShaderNode" + kind)
        n.name = name
        n.location = (x, y)
        return n

    vec = nodes["PBR_Mapping"].outputs["Vector"]
    # Model the underpasses of a 4/1 satin, offset by two picks per
    # neighboring warp. Leave the fine relief out of the dye color.
    cell = node("VectorMath", "SatinThreadCount", -780, 680)
    cell.operation = "MULTIPLY"
    cell.inputs[1].default_value = (320., 220., 1.) if lightweight else (280., 185., 1.)
    link(vec, cell.inputs[0])
    index = node("VectorMath", "SatinThreadIndex", -560, 680)
    index.operation = "FLOOR"
    link(cell.outputs[0], index.inputs[0])
    step = node("VectorMath", "SatinPickOffset", -350, 680)
    step.operation = "DOT_PRODUCT"
    step.inputs[1].default_value = (-2., 1., 0.)
    link(index.outputs[0], step.inputs[0])
    repeat = node("Math", "SatinRepeat", -140, 680)
    repeat.operation = "FLOORED_MODULO"
    repeat.inputs[1].default_value = 5.
    link(step.outputs["Value"], repeat.inputs[0])
    yarn = node("Mix", "SatinFloat", 80, 680)
    yarn.data_type = "FLOAT"
    yarn.clamp_factor = True
    link(repeat.outputs[0], yarn.inputs[0])
    for axis, name, socket in ((0, "WeaveWarp", "B_Float"), (1, "WeaveWeft", "A_Float")):
        wave = nodes[name]
        # Wave bands use 20 radians per scaled mapping unit.
        wave.inputs["Scale"].default_value = math.tau * cell.inputs[1].default_value[axis] / 20.
        wave.inputs["Distortion"].default_value = .24
        link(wave.outputs["Fac"], next(s for s in yarn.inputs if s.identifier == socket))
    nodes.remove(nodes["WeaveCombine"])
    bump = nodes["PBR_Bump"]
    bump.inputs["Strength"].default_value = .15
    bump.inputs["Distance"].default_value = .000028
    link(yarn.outputs[0], bump.inputs["Height"])

    # At garment scale a pixel spans many filaments. Give bundles a
    # longer, less regular variation in both roughness and diffuse dye.
    strand = node("VectorMath", "SatinBundleDirection", -790, -550)
    strand.operation = "MULTIPLY"
    strand.inputs[1].default_value = (1.6, .36, 1.)
    link(vec, strand.inputs[0])
    noise = node("TexNoise", "SatinYarns", -550, -500)
    noise.inputs["Scale"].default_value = 13.
    noise.inputs["Detail"].default_value = 2.
    noise.inputs["Distortion"].default_value = .16
    link(strand.outputs[0], noise.inputs["Vector"])
    rough = nodes["FabricRough"]
    rough.inputs["To Min"].default_value = .355 if lightweight else .25
    rough.inputs["To Max"].default_value = .62 if lightweight else .52
    link(noise.outputs["Fac"], rough.inputs["Value"])
    dye = nodes["FabricColor"]
    link(noise.outputs["Fac"], dye.inputs[0])
    for socket, tint in (("A_Color", 1.2), ("B_Color", .55)):
        color = next(s for s in dye.inputs if s.identifier == socket)
        color.default_value = tuple(min(1., tint * c) for c in rgba[:3]) + (rgba[3],)
    # Keep the larger yarn variation readable when the thread relief is
    # smaller than a pixel. Both normals travel with the garment's UVs.
    bump.location = (80, -180)
    bundles = node("Bump", "SatinBundleRelief", 300, -180)
    bundles.inputs["Distance"].default_value = .00026
    bundles.inputs["Strength"].default_value = .32 if lightweight else .26
    link(noise.outputs["Fac"], bundles.inputs["Height"])
    link(bump.outputs["Normal"], bundles.inputs["Normal"])
    link(bundles.outputs["Normal"], bsdf.inputs["Normal"])


def _silk(tree, key, rgba, uv_name):
    """Orient lustre along the weave. Chiffon transmits light between loose threads."""
    nodes = tree.nodes
    bsdf = nodes["Principled BSDF"]
    bsdf.inputs["Anisotropic Rotation"].default_value = 0.
    bsdf.inputs["Sheen Tint"].default_value = tuple(x ** 0.5 for x in rgba)
    if uv_name:
        tangent = nodes.new("ShaderNodeTangent")
        tangent.direction_type = "UV_MAP"
        tangent.uv_map = uv_name
        tangent.location = (255, -470)
        tree.links.new(tangent.outputs["Tangent"], bsdf.inputs["Tangent"])
    if key != "SILK_CHIFFON":
        _satin(tree, key == "SILK_SATIN_88", rgba)
        return
    bsdf.inputs["Anisotropic"].default_value = 0.28
    bsdf.inputs["Specular IOR Level"].default_value = 0.24
    bsdf.inputs["Specular Tint"].default_value = tuple(0.42 + 0.58 * x ** 0.35 for x in rgba)
    bsdf.inputs["Sheen Roughness"].default_value = 0.68
    bsdf.inputs["Sheen Weight"].default_value = 0.52
    nodes["PBR_Bump"].inputs["Strength"].default_value = 0.22
    nodes["FabricRough"].inputs["To Min"].default_value = 0.46
    nodes["FabricRough"].inputs["To Max"].default_value = 0.62
    output = next(n for n in nodes if n.type == "OUTPUT_MATERIAL")
    transparent = nodes.new("ShaderNodeBsdfTransparent")
    transparent.inputs["Color"].default_value = tuple(0.65 + 0.35 * x for x in rgba)
    mix = nodes.new("ShaderNodeMixShader")
    mix.name = "ChiffonTransparency"
    # Oblique views pass through more yarn, making folds and hems read denser.
    facing = nodes.new("ShaderNodeLayerWeight")
    facing.location = (20, -630)
    coverage = nodes.new("ShaderNodeMapRange")
    coverage.location = (250, -720)
    coverage.inputs["To Min"].default_value = 0.51
    coverage.inputs["To Max"].default_value = 0.10
    tree.links.new(facing.outputs["Facing"], coverage.inputs["Value"])
    tree.links.new(coverage.outputs["Result"], mix.inputs[0])
    transparent.location = (540, -620)
    mix.location = (860, 90)
    output.location = (1100, 90)
    tree.links.new(bsdf.outputs[0], mix.inputs[1])
    tree.links.new(transparent.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], output.inputs["Surface"])


def apply_fabric_finish(garment, preset, color):
    """Apply sRGB RGBA to one slot on a writable garment, leaving authored materials intact."""
    mesh = garment.data
    slot = garment.material_slots[garment.active_material_index] if garment.material_slots else None
    if (slot is None or slot.link == "DATA") and mesh.users - int(mesh.use_fake_user) > 1:
        raise ValueError("Make the garment mesh single-user before assigning a fabric finish")
    key = get_fabric_spec(preset).key
    if len(color) != 4 or not all(0.0 <= value <= 1.0 for value in color):
        raise ValueError("Fabric color needs four values between 0 and 1")
    rgba = srgb_to_linear_rgba(color)
    uv_name, units = _coordinates(garment)
    silk = key in {"SATIN_WEAVE", "SILK_SATIN_88", "SILK_CHIFFON"}
    version = 5 if key == "SILK_SATIN_88" else (4 if silk else 3)
    signature = json.dumps([version, key, rgba, uv_name, units])
    if slot is not None and slot.material is not None and slot.material.get(_FINISH) == signature:
        return slot.material

    surface = "SATIN_WEAVE" if key == "SILK_SATIN_88" else key
    rough, sheen, scale, relief = _LEATHER.get(key) or _TEXTILES.get(surface, (0.82, 0.28, 9, 0.14))
    material = bpy.data.materials.new(garment.name[:36] + " " + key.replace("_", " ").title())
    try:
        build_pbr_preset_graph(None, material, {
            "preset": "LEATHER" if key in _LEATHER else "FABRIC",
            "color": rgba, "roughness": rough, "scale": scale * units,
        })
        tree = material.node_tree
        nodes = tree.nodes
        nodes["Principled BSDF"].inputs["Sheen Weight"].default_value = sheen
        nodes["PBR_Bump"].inputs["Distance"].default_value = relief * 0.001
        mapping = nodes["PBR_Mapping"]
        source = nodes["PBR_TexCoord"]
        if uv_name:
            uv = nodes.new("ShaderNodeUVMap")
            uv.uv_map = uv_name
            uv.location = source.location
            tree.links.new(uv.outputs["UV"], mapping.inputs["Vector"])
            nodes.remove(source)
        else:
            # Generated coordinates follow the undeformed mesh through animation.
            tree.links.new(source.outputs["Generated"], mapping.inputs["Vector"])
            mapping.inputs["Scale"].default_value = tuple(scale * d for d in garment.dimensions)
        if silk:
            _silk(tree, key, rgba, uv_name)
        if key in _LEATHER:
            from .garment_leather_detail import refine_leather

            refine_leather(tree, key)
        material[_FINISH] = signature
        material_display_sync.sync(material, material_display_sync.CREATED)
        if slot is None:
            mesh.materials.append(material)
        else:
            slot.material = material
    except Exception:
        if material.users == 0:
            bpy.data.materials.remove(material)
        raise
    return material
