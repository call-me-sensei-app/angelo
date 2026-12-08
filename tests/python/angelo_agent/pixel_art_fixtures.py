# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pixel Art background suites' shared fixtures: a two-quad mesh, the state a refused Make must leave unchanged
(UVs, pins, attributes, selection, slots, paint binding and the IDs that exist) and a refusal test. Blender only."""

import bpy

from angelo_agent import pixel_art, pixel_art_history


def mesh(name):
    """Two quads in a row, linked to the scene, the only selected and the active object."""
    data = bpy.data.meshes.new(name)
    data.from_pydata([(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0)],
                     [], [(0, 1, 4, 3), (1, 2, 5, 4)])
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    for other in bpy.context.selected_objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    return obj


def pins(mesh, uv):
    """A UV map's pins, read from its boolean attribute (``.pn.<name>``): in this Blender ``MeshUVLoopLayer.pin``
    yields Float2AttributeValue items, and pin_ensure() would add the attribute while reading."""
    pins = mesh.attributes.get(".pn." + uv.name)
    return tuple(item.value for item in pins.data) if pins is not None else ()


def state(obj):
    mesh = obj.data
    paint = pixel_art_history.settings(bpy.context.scene)
    inventory = [bpy.data.objects, bpy.data.meshes, bpy.data.images, bpy.data.materials, bpy.data.palettes,
                 bpy.data.node_groups]
    return (mesh.session_uid, tuple(tuple(item.session_uid for item in ids) for ids in inventory),
            mesh.uv_layers.active.name if mesh.uv_layers.active else None,
            tuple((uv.name, uv.active_render, tuple(tuple(c.vector) for c in uv.uv),
                   pins(mesh, uv)) for uv in mesh.uv_layers),
            tuple((a.name, a.data_type, a.domain) for a in mesh.attributes),
            mesh.attributes.active.name if mesh.attributes.active is not None else None,
            tuple(tuple(e.select for e in seq) for seq in (mesh.vertices, mesh.edges, mesh.polygons)),
            tuple(p.material_index for p in mesh.polygons), tuple(mesh.materials),
            tuple((slot.material, slot.link, slot.angelo_object_material) for slot in obj.material_slots),
            obj.active_material_index, tuple(o.session_uid for o in bpy.context.selected_objects),
            bpy.context.view_layer.objects.active.session_uid,
            paint, (paint[3].users, paint[3].use_fake_user) if paint[3] else None,
            pixel_art_history._record(bpy.context.scene))


def refused(obj, spec, template=None):
    try:
        pixel_art.setup(obj, spec)
    except pixel_art.Refusal as error:
        return template is None or error.template == template
    return False


def grouped_mix(obj, colour):
    """A material whose surface is a group outputting a Mix Shader (Transparent first, Principled second) inside it,
    its factor the group's colour input set to ``colour``: Cycles converts that colour to the factor by the working
    space's luminance (Codex pixel r4 M2)."""
    inner = bpy.data.node_groups.new("Mixed inside", "ShaderNodeTree")
    inner.interface.new_socket("Colour", in_out="INPUT", socket_type="NodeSocketColor")
    inner.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    mix = inner.nodes.new("ShaderNodeMixShader")
    inner.links.new(inner.nodes.new("NodeGroupInput").outputs[0], mix.inputs["Fac"])
    inner.links.new(inner.nodes.new("ShaderNodeBsdfTransparent").outputs[0], mix.inputs[1])
    inner.links.new(inner.nodes.new("ShaderNodeBsdfPrincipled").outputs[0], mix.inputs[2])
    inner.links.new(mix.outputs[0], inner.nodes.new("NodeGroupOutput").inputs[0])
    material = bpy.data.materials.new("Grouped mix")
    tree = material.node_tree
    instance = tree.nodes.new("ShaderNodeGroup")
    instance.node_tree = inner
    instance.inputs[0].default_value = (*colour, 1.0)
    tree.links.new(instance.outputs[0], tree.nodes["Material Output"].inputs["Surface"])
    obj.data.materials.append(material)


def whole_or_refused(obj):
    """``True`` when every covered texel is shown, ``"refused"`` when the look is transparent everywhere."""
    try:
        receipt = pixel_art.setup(obj, {"density": 8, "unwrap": "KEEP"})
    except pixel_art.Refusal as error:
        from angelo_agent import pixel_art_bake
        return "refused" if error.template is pixel_art_bake.BAKE_INVISIBLE else repr(error)
    return receipt["texels_painted"] == receipt["texels_covered"] > 0
