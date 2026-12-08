# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read the surface texture and the texels its UVs actually sample."""

import bpy
import numpy as np

from . import bake_maps_graph as graph
from . import pixel_art_bake, pixel_art_colour, pixel_art_layout as layout, pixel_art_math as pam
from .uv_layout_refusals import Refusal


def _linked(socket, groups):
    """Follow reroutes, muted passthroughs and group interfaces. Return the source and its group instance path."""
    seen = set()
    while (socket, groups) not in seen:
        seen.add((socket, groups))
        source = graph._source(socket)
        if source is None:
            return None, groups
        node = source.node
        if node.mute:
            socket = next((link.from_socket for link in node.internal_links if link.to_socket == source), None)
        elif node.type == "GROUP" and node.node_tree is not None:
            output = graph._group_output(node.node_tree)
            socket = graph._by_id(output.inputs, source.identifier) if output is not None else None
            groups = (*groups, node)
        elif node.type == "GROUP_INPUT" and groups:
            socket = graph._by_id(groups[-1].inputs, source.identifier)
            groups = groups[:-1]
        else:
            return source, groups
        if socket is None:
            break
    return None, groups


def _nearest_input(socket, groups=()):
    """The visible colour input of a supported surface, with its group instance path."""
    source, groups = _linked(socket, groups)
    seen = set()
    while source is not None and (source, groups) not in seen:
        seen.add((source, groups))
        node = source.node
        if node.type == "BSDF_PRINCIPLED":
            alpha = node.inputs["Alpha"]
            colour, colour_groups = _linked(node.inputs["Base Color"], groups)
            if alpha.is_linked:
                opacity, opacity_groups = _linked(alpha, groups)
                if (colour is None or opacity is None or opacity.node != colour.node
                        or opacity.name != "Alpha" or opacity_groups != colour_groups):
                    return None, groups
            elif alpha.default_value <= 0.0:
                return None, groups
            return colour, colour_groups
        if node.type == "EMISSION" and not node.inputs["Strength"].is_linked:
            if node.inputs["Strength"].default_value > 0.0:
                return _linked(node.inputs["Color"], groups)
        if node.type == "TEX_IMAGE" and source.name == "Color":
            return source, groups  # A colour linked straight into Surface is an emissive surface.
        if node.type != "MIX_SHADER":
            break
        factor = node.inputs[0]
        if not factor.is_linked and (factor.default_value <= 0.0 or factor.default_value >= 1.0):
            source, groups = _linked(node.inputs[1 if factor.default_value <= 0.0 else 2], groups)
            continue
        # Pixel Art's Flat surface uses this image's own alpha to mix transparent and emission.
        clear, _ = _linked(node.inputs[1], groups)
        lit, lit_groups = _linked(node.inputs[2], groups)
        alpha, alpha_groups = _linked(factor, groups)
        if (clear is not None and clear.node.type == "BSDF_TRANSPARENT" and lit is not None
                and lit.node.type == "EMISSION" and alpha is not None
                and not lit.node.inputs["Strength"].is_linked and lit.node.inputs["Strength"].default_value > 0):
            colour, colour_groups = _linked(lit.node.inputs["Color"], lit_groups)
            if (colour is not None and colour.node == alpha.node and alpha.name == "Alpha"
                    and colour_groups == alpha_groups):
                return colour, colour_groups
        break
    return None, groups


def _sampling(material, mesh, target):
    tree = material.node_tree if material is not None else None
    output = tree.get_output_node(target) if tree is not None else None
    if output is None:
        return None
    color, groups = _nearest_input(output.inputs["Surface"])
    if color is None or color.node.type != "TEX_IMAGE" or color.name != "Color":
        return None
    node = color.node
    if node.image is None or node.projection != "FLAT":
        return None
    vector = node.inputs["Vector"]
    coord, _ = _linked(vector, groups)
    name = ""
    if coord is not None and coord.node.type == "UVMAP" and not coord.node.from_instancer:
        name = coord.node.uv_map
    elif vector.is_linked and (coord is None or coord.node.type != "TEX_COORD" or coord.name != "UV"
                               or coord.node.from_instancer):
        return None
    layer = mesh.uv_layers.get(name) if name else next((uv for uv in mesh.uv_layers if uv.active_render), None)
    return (node.image.original if node.image.is_evaluated else node.image, layer.name, node.interpolation) if layer else None


def shown(obj):
    """The image and UV map used by all evaluated faces' active Cycles and EEVEE outputs, when provable."""
    layer = bpy.context.view_layer
    if layer.material_override is not None:
        return None
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    if evaluated.type != "MESH" or not evaluated.data.polygons:
        return None
    materials, _indices = pixel_art_bake.used_materials(evaluated)
    samples = {_sampling(material, evaluated.data, target)
               for material in set(materials) for target in ("CYCLES", "EEVEE")}
    if len(samples) != 1 or None in samples:
        return None
    image, uv_map, interpolation = samples.pop()
    return image, uv_map, interpolation, evaluated


def _colours(image, sampled, width, height):
    pixels = pixel_art_colour.read_pixels(image, width, height).reshape(-1, 4)
    painted = sampled.ravel() & (pixels[:, 3] > 0.5)
    if not np.isfinite(pixels).all():
        return 0, 0, []
    keys, _weights = pam.histogram(pixels, painted)
    return int(np.count_nonzero(painted)), len(keys), [f"#{key:06x}" for key in keys[:pam.MAX_COLOURS]]


def facts(obj, prepared=None):
    """Measure the image selected by the shader, base density and visible texels. ``prepared`` reuses setup's
    validated layout when the verified RNA read-back matches it."""
    out = {"object": obj.name, "object_uid": obj.session_uid, "mesh_uid": obj.data.session_uid,
           "uv_map": None, "image": None}
    surface = shown(obj)
    if surface is None:
        return out
    image, name, interpolation, evaluated = surface
    width, height = image.size
    if (image.source not in {"GENERATED", "FILE"} or not 0 < min(width, height)
            or max(width, height) > pam.MAX_TEXTURE):
        return out
    base = obj.data
    layer = base.uv_layers.get(name)
    if layer is None:
        return out
    coords = layout.uv_coords(layer)
    if not np.isfinite(coords).all():
        return out
    try:
        if prepared is not None:
            if not np.array_equal(coords, prepared[0]):
                return out
            metrics, counts = prepared[1:]
            overlaps = stacks = 0
        else:
            base_surface = layout.Surface(base)
            labels = base_surface.island_labels(coords)
            metrics = base_surface.measurements(coords, base_surface.world_areas(base, obj.matrix_world),
                                                (width, height), labels)
            overlaps, stacks = layout.inspect(obj, name, max(width, height))
            counts = layout.coverage(base, coords, width, height)
            owns = base_surface.islands_with_texel(coords, (width, height), labels, counts)
            metrics["islands_without_texel"] = int(np.count_nonzero(~owns))
        visible_metrics = metrics
        if base.shape_keys is not None or any(mod.show_viewport for mod in obj.modifiers):
            mesh = evaluated.data
            actual = layout.uv_coords(mesh.uv_layers[name])
            if not np.isfinite(actual).all():
                return out
            visible = layout.Surface(mesh)
            visible_metrics = visible.measurements(actual, visible.world_areas(mesh, evaluated.matrix_world),
                                                    (width, height))
            counts = layout.coverage(mesh, actual, width, height)
    except Refusal:
        return out
    try:
        texels, used, colours = _colours(image, counts > 0, width, height)
    except (ImportError, ValueError):
        return out
    out.update(metrics)
    out.update({"uv_map": name, "image": image.name, "image_uid": image.session_uid, "size": [width, height],
                "nearest": interpolation == "Closest", "packed": image.packed_file is not None,
                "visible_density_px_per_m": visible_metrics["density_px_per_m"],
                "faces_outside": max(metrics["faces_outside"], visible_metrics["faces_outside"]),
                "collapsed_faces": max(metrics["collapsed_faces"], visible_metrics["collapsed_faces"]),
                "overlap_faces": overlaps, "uv_stacks": stacks, "overlapping_texels": int((counts > 1).sum()),
                "texels_covered": int(np.count_nonzero(counts)), "texels_painted": texels,
                "colours_used": used, "sampled_colours": colours})
    return out
