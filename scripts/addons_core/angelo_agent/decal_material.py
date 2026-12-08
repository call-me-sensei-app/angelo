# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decal materials and the library's images (doc/angelo/decals.rst, "Shading that matches the host").

A decal shades like the surface it sits on because it carries the host's own inputs: its mesh has the host's
shading normals, UV maps and colour attributes per corner (``decal``), and its material is one of:

* **On the host** (normal decals; image decals with the HOST finish): a copy of each host material, unchanged except
  that every shader takes the decal's relief as well as its own normal (normalize(own + decal - geometric), so a
  flat part of the decal changes nothing) or the decal's colour, a Texture Coordinate node with no object reads the
  host's Object space (and Generated through the host's texture space), Displacement is dropped, and the surface is
  mixed with transparency by the decal's alpha. Paint, metal, procedural wear on the host continue under the decal.
* **Own** (image decals with the OWN finish): a sticker: the image's colour on a Principled BSDF of its own.
* **Material** (material decals): a preset (rust, bare metal, dirt, paint) or a named material, masked.

Materials are shared by every decal with the same item, host material, finish and source (a key in the material's
``angelo_decal_key``); a decal's own opacity comes from its object (``angelo_decal.opacity``, read with an Attribute
node), so sharing never ties two decals' looks. EEVEE draws them dithered with back faces culled; neither engine
lets them cast shadows (the decal object's ``visible_shadow``). Main thread only.
"""

import zlib
from types import MappingProxyType

import bpy

from . import decal_art, decal_spec

UV_NAME = "Angelo Decal"            # The decal's own UV map: the box's X and Y.
IMAGE_PREFIX = "Angelo Decal "
KEY = "angelo_decal_key"
# On a shared material: what it was made for, by identity (ID references: the host, the host's or named material, the
# picture). Reuse needs the key (no names in it) and these to match: a rename never keeps a material on the wrong
# host, and another host or material taking an old name never inherits one (2.2.0 audit).
BOUND = "angelo_decal_bound"
SHAPE = "angelo_decal_shape"   # On a shared material: its nodes' fingerprint as made; a changed one is never reused.
LIBRARY_CRC = "angelo_decal_library_crc"   # On a library image: its packed bytes' CRC as drawn (verifies the mark).
LIBRARY_IMAGE = "angelo_decal_library_image"   # On a library item's drawn image: the item's id (found by it).
DECAL_TEXTURE = "Angelo Decal Texture"   # The image node a decal material samples its picture or drawing with.
OWN_TEXTURE = "angelo_decal_texture"     # Its mark (a node property): what reuse and refresh rebind, nothing else.


def _unmarked(material):
    """A copy of a host's or a named material, made into a new decal material: any decal-texture mark the source
    carried (it may itself be a decal material) is taken off, so only the node this material adds is its own."""
    material.pop(KEY, None)
    if material.node_tree is not None:
        for node in material.node_tree.nodes:
            node.pop(OWN_TEXTURE, None)
    return material


def decal_texture(material):
    """The image node ``material`` made for its decal (``_decal_inputs``), or None (not a decal material)."""
    if material is None or material.get(KEY) is None or material.node_tree is None:
        return None
    return next((node for node in material.node_tree.nodes if node.get(OWN_TEXTURE)), None)
OPACITY = "angelo_decal.opacity"    # Read on the decal object by an Attribute node (Object type).
RESOLUTION = 1024                   # The library's images: the longer side, in pixels.
_SHADER_LEAVES_SKIP = {"ShaderNodeOutputMaterial", "ShaderNodeAddShader", "ShaderNodeMixShader"}
_COLOUR_INPUTS = ("Base Color", "Color")


def library_image(item):
    """The packed image of a library item, drawn once per file at ``RESOLUTION`` on its longer side. Found by its mark
    (``LIBRARY_IMAGE``), never by name: an image of the person's with the name is never drawn over."""
    name = IMAGE_PREFIX + item.id
    # Marked and still as drawn (a copy carries the mark too: an edited one never verifies, an unedited one is the
    # same picture); none verified: a new one is drawn, and no image of the person's is ever drawn over.
    image = next((made for made in bpy.data.images if made.get(LIBRARY_IMAGE) == item.id and _as_drawn(made)), None)
    if image is not None:
        return image
    if item.aspect >= 1.0:
        width, height = RESOLUTION, max(8, round(RESOLUTION / item.aspect))
    else:
        width, height = max(8, round(RESOLUTION * item.aspect)), RESOLUTION
    image = bpy.data.images.new(name, width, height, alpha=True)   # Blender's next free name if it is taken.
    image[LIBRARY_IMAGE] = item.id
    # Colour space first: changing it frees a generated image's buffer, which would drop the pixels written below.
    image.colorspace_settings.name = 'sRGB' if item.kind == "IMAGE" else 'Non-Color'
    image.alpha_mode = 'STRAIGHT'
    image.pixels.foreach_set(decal_art.draw(item.id, width, height).astype("float32").ravel())
    image.update()
    image.pack()
    image.use_fake_user = False
    image[LIBRARY_CRC] = _crc(image)
    return image


def _crc(image):
    """The library image as it samples: its packed bytes, colour space and alpha mode."""
    packed = image.packed_file
    return "%08x:%s:%s:%s:%s:%s" % (zlib.crc32(packed.data), image.source, image.colorspace_settings.name,
                                    image.alpha_mode, image.use_multiview, image.views_format) \
        if packed is not None else ""


def _as_drawn(image):
    return (image.size[0] > 0 and not image.is_dirty and bool(image.get(LIBRARY_CRC))
            and _crc(image) == image.get(LIBRARY_CRC))


def item_image(item):
    """The image an item's material samples: a library item's drawing, or a person's picture
    (``decal_images.texture_image``)."""
    if item.image:
        from . import decal_images
        return decal_images.texture_image(item)
    return library_image(item)


def item_key(item):
    """What a shared material is keyed by for ``item``: its id (a picture's carries its identity, never its name), and
    for a picture its use, mask and tone range too."""
    if not item.image:
        return item.id
    return "%s:%s:%s:%.4f:%.4f" % (item.id, item.use, item.mask, item.levels[0], item.levels[1])


def _title(item):
    return item.title if item.image else item.id


def _surface_links(tree):
    return [(node, link) for node in tree.nodes if node.bl_idname == "ShaderNodeOutputMaterial"
            for link in node.inputs["Surface"].links]


def _shaders(tree):
    """Nodes that output a closure and are not plain combiners: the BSDFs, emission, holdout, groups."""
    return [node for node in tree.nodes if node.bl_idname not in _SHADER_LEAVES_SKIP and not node.mute
            and any(output.type == 'SHADER' for output in node.outputs)]


def _shown(tree, item, texture):
    """Where the decal shows, before its opacity: the image's alpha, or for a picture its mask, computed as
    ``decal_images.mask_values`` computes it (``decal_sources.tone``): the whole picture, or its colour clamped to
    0-1, to display tone by the 1/2.2 power, weighted by Rec. 709 (never the colour configuration's own weights),
    mapped from ``item.levels`` (light parts for LUMINANCE, dark parts for DARK) and times its alpha."""
    from .decal_sources import WEIGHTS
    if item.mask == "NONE":
        return None
    if item.mask not in ("LUMINANCE", "DARK"):
        return texture.outputs["Alpha"]
    clamp = tree.nodes.new("ShaderNodeMix")       # A factor of 0 with its result clamped: the colour, kept to 0-1.
    clamp.data_type = 'RGBA'
    clamp.clamp_result = True
    clamp.inputs["Factor"].default_value = 0.0
    tree.links.new(texture.outputs["Color"], clamp.inputs[6])
    gamma = tree.nodes.new("ShaderNodeGamma")
    gamma.inputs["Gamma"].default_value = 1 / 2.2
    tree.links.new(clamp.outputs[2], gamma.inputs["Color"])
    weigh = tree.nodes.new("ShaderNodeVectorMath")
    weigh.operation = 'DOT_PRODUCT'
    weigh.inputs[1].default_value = WEIGHTS
    tree.links.new(gamma.outputs["Color"], weigh.inputs[0])
    levels = tree.nodes.new("ShaderNodeMapRange")
    levels.clamp = True
    low, high = item.levels
    levels.inputs["From Min"].default_value = low if item.mask == "LUMINANCE" else high
    levels.inputs["From Max"].default_value = high if item.mask == "LUMINANCE" else low
    tree.links.new(weigh.outputs["Value"], levels.inputs["Value"])
    times = tree.nodes.new("ShaderNodeMath")
    times.operation = 'MULTIPLY'
    tree.links.new(levels.outputs["Result"], times.inputs[0])
    tree.links.new(texture.outputs["Alpha"], times.inputs[1])
    for index, node in enumerate((clamp, gamma, weigh, levels, times)):
        node.location = (-1180 + 220 * index, -1120)
        node.label = "Angelo Decal"
    return times.outputs[0]


def _decal_inputs(tree, item, image):
    """The decal's image, where it shows times the object's opacity: (image node, mask socket)."""
    uv = tree.nodes.new("ShaderNodeUVMap")
    uv.uv_map = UV_NAME
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.name = DECAL_TEXTURE
    texture[OWN_TEXTURE] = True   # The decal's own: never a texture the host material brought along, whatever its name.
    texture.image = image
    texture.extension = 'CLIP'
    texture.interpolation = 'Cubic' if item.kind == "NORMAL" else 'Linear'
    tree.links.new(uv.outputs["UV"], texture.inputs["Vector"])
    opacity = tree.nodes.new("ShaderNodeAttribute")
    opacity.attribute_type = 'OBJECT'
    opacity.attribute_name = OPACITY
    mask = tree.nodes.new("ShaderNodeMath")
    mask.operation = 'MULTIPLY'
    mask.use_clamp = True
    shown = _shown(tree, item, texture)
    if shown is None:
        mask.inputs[0].default_value = 1.0
    else:
        tree.links.new(shown, mask.inputs[0])
    tree.links.new(opacity.outputs["Fac"], mask.inputs[1])
    for index, node in enumerate((uv, texture, opacity, mask)):
        node.location = (-1400 + 220 * index, -900)
        node.label = "Angelo Decal"
    return texture, mask.outputs[0]


def _mask_surface(tree, mask):
    """Every Material Output's surface mixed with transparency by ``mask``; Displacement dropped."""
    for output, link in _surface_links(tree):
        shader = link.from_socket
        mix = tree.nodes.new("ShaderNodeMixShader")
        clear = tree.nodes.new("ShaderNodeBsdfTransparent")
        mix.location, clear.location = (output.location.x - 200, output.location.y), (output.location.x - 400,
                                                                                         output.location.y - 160)
        tree.links.new(mask, mix.inputs["Fac"])
        tree.links.new(clear.outputs[0], mix.inputs[1])
        tree.links.new(shader, mix.inputs[2])
        tree.links.new(mix.outputs[0], output.inputs["Surface"])
    for output in [node for node in tree.nodes if node.bl_idname == "ShaderNodeOutputMaterial"]:
        for link in list(output.inputs["Displacement"].links):
            tree.links.remove(link)


def _relief(tree, texture):
    """Every shader's normal also takes the decal's: normalize(own + decal - geometric)."""
    normal_map = tree.nodes.new("ShaderNodeNormalMap")
    normal_map.space = 'TANGENT'
    normal_map.uv_map = UV_NAME
    normal_map.location = (-500, -900)
    tree.links.new(texture.outputs["Color"], normal_map.inputs["Color"])
    geometry = tree.nodes.new("ShaderNodeNewGeometry")
    geometry.location = (-500, -1100)
    for node in _shaders(tree):
        socket = node.inputs.get("Normal")
        if socket is None or socket.type != 'VECTOR':
            continue
        if not socket.is_linked:
            tree.links.new(normal_map.outputs["Normal"], socket)
            continue
        own = socket.links[0].from_socket
        add = tree.nodes.new("ShaderNodeVectorMath")
        add.operation = 'ADD'
        sub = tree.nodes.new("ShaderNodeVectorMath")
        sub.operation = 'SUBTRACT'
        norm = tree.nodes.new("ShaderNodeVectorMath")
        norm.operation = 'NORMALIZE'
        tree.links.new(own, add.inputs[0])
        tree.links.new(normal_map.outputs["Normal"], add.inputs[1])
        tree.links.new(add.outputs[0], sub.inputs[0])
        tree.links.new(geometry.outputs["Normal"], sub.inputs[1])
        tree.links.new(sub.outputs[0], norm.inputs[0])
        tree.links.new(norm.outputs[0], socket)


def _colour(tree, texture):
    for node in _shaders(tree):
        for name in _COLOUR_INPUTS:
            socket = node.inputs.get(name)
            if socket is not None and socket.type == 'RGBA':
                for link in list(socket.links):
                    tree.links.remove(link)
                tree.links.new(texture.outputs["Color"], socket)


def _host_space(tree, host):
    """Texture Coordinate nodes with no object read the host's Object space; their Generated output goes through
    the host's texture space, so procedural textures line up across the decal's edge."""
    mesh = host.data if host.type == 'MESH' else None
    for node in [n for n in tree.nodes if n.bl_idname == "ShaderNodeTexCoord" and n.object is None]:
        node.object = host
        links = list(node.outputs["Generated"].links)
        if not links or mesh is None:
            continue
        loc, size = tuple(mesh.texspace_location), tuple(max(abs(s), 1e-9) * 2.0 for s in mesh.texspace_size)
        sub = tree.nodes.new("ShaderNodeVectorMath")
        sub.operation = 'SUBTRACT'
        sub.inputs[1].default_value = loc
        div = tree.nodes.new("ShaderNodeVectorMath")
        div.operation = 'DIVIDE'
        div.inputs[1].default_value = size
        add = tree.nodes.new("ShaderNodeVectorMath")
        add.operation = 'ADD'
        add.inputs[1].default_value = (0.5, 0.5, 0.5)
        tree.links.new(node.outputs["Object"], sub.inputs[0])
        tree.links.new(sub.outputs[0], div.inputs[0])
        tree.links.new(div.outputs[0], add.inputs[0])
        for link in links:
            tree.links.new(add.outputs[0], link.to_socket)


def _default_host_material():
    material = bpy.data.materials.new("Angelo Decal Host Default")
    material.use_nodes = True
    return material


def _finish(material):
    """Every decal material Angelo makes ends here: drawn dithered and one-sided, and its Solid-view values written
    from its graph (``material_display_sync``: a new material Angelo made, so every value the graph decides)."""
    from . import material_display_sync
    material.surface_render_method = 'DITHERED'
    material.use_backface_culling = True
    material.use_backface_culling_shadow = True
    material_display_sync.sync(material, material_display_sync.CREATED, images=material_display_sync.LOADED)
    _seal(material)
    return material


def _current(material, item, image):
    """A shared material reused for a person's picture samples what the picture gives now (``image``): the picture
    itself, its data copy, its encoded copy or its relief, whichever its colour space and pixels call for since the
    material was made (``decal_images.bind`` puts it back should the call be refused). A library item's material
    that samples another image than the library's own now is not reused (None): a new one is made, and whoever uses
    the old one keeps what it shows."""
    node = decal_texture(material)
    if node is not None and node.image != image and not item.image:
        return None
    from . import decal_images, decal_journal
    if node is not None and node.image != image and (
            not decal_journal.only_decals_use(material)   # Another object shows it too,
            or (node.image is not None and node.image.get(decal_images.DERIVED)   # or its relief was painted on:
                and not decal_images._as_made(node.image))):   # the refreshed decal gets a material of its own.
        return None
    if node is not None and node.image != image:   # Only the decal's own node (a host's Base Color stays as it is).
        from . import decal_images
        decal_images.bind(node, image)   # Put back should the placement be refused (decal_journal).
        _seal(material)
    return material


def _seal(material):
    from . import decal_journal
    from .decal_bake_records import _shape
    decal_journal.set_property(material, SHAPE, _shape(material))   # Put back too, with the image.


def unchanged(material):
    """Whether a shared material is as Angelo made it (no edit of the person's to keep)."""
    from .decal_bake_records import _shape
    return bool(material.get(SHAPE)) and _shape(material) == material.get(SHAPE)


def _bound(material):
    bound = material.get(BOUND)
    return {key: bound.get(key) for key in ("host", "source", "image")} if hasattr(bound, "get") else None


EXCLUDED = set()   # Session uids of shared materials a rebuild (Project Decals Again) sets aside: never reused.


def _find(key, sampled=None, **bound):
    """The shared material made for ``key`` and the very datablocks in ``bound`` (None where there is none); with
    ``sampled``, one whose decal texture samples that very image (a library item's: a stale one is passed over)."""
    wanted = {"host": None, "source": None, "image": None, **bound}
    for material in bpy.data.materials:   # As made, with its decal texture: an edited copy carrying the marks never.
        texture = decal_texture(material) if material.get(KEY) == key else None
        required = set((material.get(BOUND) or {}).get("required", ())) if texture is not None else set()
        if texture is not None and material.session_uid not in EXCLUDED and _bound(material) == wanted \
                and not any(wanted[key] is None for key in required) \
                and (sampled is None or texture.image == sampled) and unchanged(material):   # A required source
            # deleted since (its reference cleared) never passes for "no source".
            return material
    return None


def _mark(material, key, **bound):
    material[KEY] = key
    given = {name: block for name, block in bound.items() if block is not None}
    material[BOUND] = {**given, "required": sorted(given)}


def on_host(item, host, host_material, finish):
    """The shared material that draws ``item`` on ``host_material`` (None: Blender's default surface)."""
    image = item_image(item)   # First: a picture's relief made again (and its users moved) before any reuse.
    key = "|".join(("host", item_key(item), finish))
    material = _find(key, None if item.image else image, host=host, source=host_material)
    if material is not None and (current := _current(material, item, image)) is not None:
        return current
    source = host_material or _default_host_material()
    material = _unmarked(source.copy())
    if host_material is None:
        bpy.data.materials.remove(source)
    material.name = "Angelo Decal %s on %s" % (_title(item), host_material.name if host_material else host.name)
    _mark(material, key, host=host, source=host_material)
    material.use_nodes = True
    tree = material.node_tree
    texture, mask = _decal_inputs(tree, item, image)
    _host_space(tree, host)
    if item.kind == "NORMAL":
        _relief(tree, texture)
    else:
        _colour(tree, texture)
    _mask_surface(tree, mask)
    return _finish(material)


def own(item, image=None):
    """A sticker: the image's colour on its own Principled BSDF."""
    image = image or item_image(item)
    key = "own|%s" % item_key(item)
    material = _find(key, None if item.image else image, image=image)
    if material is not None and (current := _current(material, item, image)) is not None:
        return current
    material = bpy.data.materials.new("Angelo Decal %s" % _title(item))
    _mark(material, key, image=image)
    material.use_nodes = True
    tree = material.node_tree
    bsdf = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.35
    texture, mask = _decal_inputs(tree, item, image)
    tree.links.new(texture.outputs["Color"], bsdf.inputs["Base Color"])
    _mask_surface(tree, mask)
    return _finish(material)


PRESETS = MappingProxyType({   # Base colour, roughness, metallic, colour variation (noise), noise scale.
    "RUST": ((0.32, 0.11, 0.035), 0.85, 0.0, (0.13, 0.05, 0.02), 18.0),
    "BARE_METAL": ((0.62, 0.62, 0.62), 0.32, 1.0, (0.45, 0.45, 0.45), 40.0),
    "DIRT": ((0.11, 0.085, 0.06), 0.95, 0.0, (0.05, 0.04, 0.03), 12.0),
    "PAINT": ((0.75, 0.75, 0.72), 0.45, 0.0, (0.7, 0.7, 0.68), 30.0),
})


def _preset(name):
    colour, roughness, metallic, variation, scale = PRESETS[name]
    material = bpy.data.materials.new("Angelo Decal preset %s" % name.lower())
    material.use_nodes = True
    tree = material.node_tree
    bsdf = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    uv = tree.nodes.new("ShaderNodeUVMap")
    uv.uv_map = UV_NAME
    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = scale
    noise.inputs["Detail"].default_value = 6.0
    tree.links.new(uv.outputs["UV"], noise.inputs["Vector"])
    ramp = tree.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (*variation, 1.0)
    ramp.color_ramp.elements[1].color = (*colour, 1.0)
    tree.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    tree.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    return material


SOURCE = "angelo_decal_source"   # On a material decal: the material it shows, by identity, and its field's value then.


def material_named(name):
    """The one material called ``name`` (local or linked), or Refused when there is none or more than one: a name
    alone never picks between two."""
    found = [material for material in bpy.data.materials if material.name == name]
    if len(found) == 1:
        return found[0]
    raise decal_spec.Refused("no material named %r in this file" % name if not found else
                             "more than one material is named %r (a linked one too): rename one, then choose it "
                             "again" % name)


def bind_source(obj, name):
    """Bind a material decal to the material its Material field names now (placed, or the field edited): kept by
    identity from then on, so a rename is followed and another material taking the name never replaces it. The same
    name again keeps the binding it has."""
    bound = obj.get(SOURCE)
    if not name:
        obj.pop(SOURCE, None)
    elif not (hasattr(bound, "get") and bound.get("name") == name and bound.get("material") is not None):
        obj[SOURCE] = {"material": material_named(name), "name": name}


def source_of(obj):
    """The material a material decal shows: the one bound to it; a decal from before 2.2.0 (no binding) by its name,
    only when exactly one material has it. Refused when it is gone."""
    name = obj.angelo_decal.material
    if not name:
        return None
    bound = obj.get(SOURCE)
    if hasattr(bound, "get") and bound.get("name") == name:
        material = bound.get("material")
        if not isinstance(material, bpy.types.Material):   # Deleted (Outliner): the reference was cleared.
            raise decal_spec.Refused("the material %r this decal shows is gone" % name)
        return material
    return material_named(name)


def masked(item, source=None):
    """A material decal: ``source`` (a material of the file, ``source_of``) or the item's preset, masked by its
    alpha."""
    image = item_image(item)
    key = "mask|%s|%s" % (item_key(item), "material" if source else item.preset)
    material = _find(key, None if item.image else image, source=source)
    if material is not None and (current := _current(material, item, image)) is not None:
        return current
    if source is not None:
        material = _unmarked(source.copy())
    else:
        material = _preset(item.preset)
    material.name = "Angelo Decal %s %s" % (_title(item), (source.name if source else item.preset.lower()))
    _mark(material, key, source=source)
    material.use_nodes = True
    tree = material.node_tree
    _, mask = _decal_inputs(tree, item, image)
    _mask_surface(tree, mask)
    return _finish(material)
