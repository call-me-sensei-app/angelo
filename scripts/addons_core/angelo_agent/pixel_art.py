# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Set a mesh up for Pixel Art and verify the surface it shows (doc/angelo/pixel_art.rst)."""

import time
from collections import Counter
from contextlib import ExitStack

import bpy
import numpy as np

from . import color_spaces, material_display_sync, pixel_art_colour, pixel_art_history, pixel_art_math as pam
from . import pixel_art_ops
from .job_spec import JobRequestError
from .ui_text import n_
from .uv_layout_refusals import Refusal  # Re-exported for the operator and scripts that catch setup refusals.

UV_MAP = "PixelArt"
LAYOUT_MAP = "PixelArt.new"   # Preferred name on the private layout copy, which owns the returned layer.
UNWRAPS = ("KEEP", "SEAMS", "SMART")
SNAPS = ("ISLANDS", "CORNERS", "NONE")
SOURCES = ("LOOK", "BLANK")
SHADINGS = ("LIT", "FLAT")
DEFAULTS = {"density": 32.0, "colours": 32, "palette": "", "from_palette": "", "unwrap": "SMART",
            "snap": "ISLANDS", "source": "LOOK", "shading": "LIT"}
BLANK = (0.5, 0.5, 0.5)
GUTTER = 2

NO_PALETTE = n_("There is no palette named {name} with colors")
BAD_HEX = n_("Palette colors are six-digit hex colors such as #3a7bd5, at most 256")
NOT_MESH = n_("Pixel Art needs a mesh")
LINKED = n_("{name} is linked from another file: make it local first")
NO_FACES = n_("{name} has no faces")
NO_UVS = n_("{name} has no UV map to keep: choose Smart Project or From Seams")
UV_FULL = n_("{name} already has 8 UV maps, the most a mesh can have: remove one")
TOO_DENSE = n_("{density} pixels per metre needs a texture larger than {limit} px for {name}: choose bigger pixels")
BAD_SURFACE = n_("{name} has invalid surface coordinates or scale: check the mesh and its transform")
NO_AREA = n_("{name} has no positive surface area to texture")
NO_EDIT = n_("Angelo could not enter Edit Mode for the Pixel Art layout")
BAD_UVS = n_("The Pixel Art UVs collapse a face, overlap, fall outside the texture, or cover no texels. "
             "Try a different unwrap, snap, or pixel size")
SHARED = n_("{name} shares its mesh data. Make the mesh single-user before making Pixel Art")
NOT_EDITABLE = n_("{name} is not editable for Pixel Art. Use a local mesh and object without library overrides")
OBJECT_MODE = n_("Switch to Object Mode before making Pixel Art")
SCENE_UNAVAILABLE = n_("Make Pixel Art in an editable scene with the mesh in its view layer")
BUSY = n_("A render or bake is running. Start Pixel Art once it ends")
PAINT_BINDING = n_("Angelo could not bind the Pixel Art canvas and palette")


def validate(spec):
    """Fill defaults and validate script values before Blender RNA can coerce them."""
    if not isinstance(spec, dict) or any(not isinstance(key, str) for key in spec):
        raise ValueError("a Pixel Art specification must be an object")
    extra = set(spec) - set(DEFAULTS)
    if extra:
        raise ValueError("pixel art does not take: " + ", ".join(sorted(extra)))
    out = dict(DEFAULTS, **spec)
    density = out["density"]
    if isinstance(density, bool) or not isinstance(density, (int, float)) or not 1.0 <= density <= 4096.0:
        raise ValueError("density is texels per metre, from 1 to 4096")
    colours = out["colours"]
    if isinstance(colours, bool) or not isinstance(colours, int) or not pam.MIN_COLOURS <= colours <= pam.MAX_COLOURS:
        raise ValueError("colours is a whole number from %d to %d" % (pam.MIN_COLOURS, pam.MAX_COLOURS))
    for key, allowed in (("unwrap", UNWRAPS), ("snap", SNAPS), ("source", SOURCES), ("shading", SHADINGS)):
        if out[key] not in allowed:
            raise ValueError("%s must be one of %s" % (key, ", ".join(allowed)))
    if not isinstance(out["palette"], str) or not isinstance(out["from_palette"], str):
        raise ValueError("palette and from_palette must be text")
    out["fixed"] = None
    if out["palette"]:
        try:
            out["fixed"] = pam.to_bytes(pam.parse_hex(out["palette"]))
        except ValueError:
            raise Refusal(BAD_HEX) from None
    elif out["from_palette"]:
        found = bpy.data.palettes.get(out["from_palette"])
        if found is None or not found.colors:
            raise Refusal(NO_PALETTE, name=out["from_palette"])
        if len(found.colors) > pam.MAX_COLOURS:
            raise Refusal(BAD_HEX)
        out["fixed"] = np.array([pixel_art_colour.palette_srgb(color.color) for color in found.colors])
    if out["fixed"] is not None and not 1 <= len(out["fixed"]) <= pam.MAX_COLOURS:
        raise Refusal(BAD_HEX)
    return out


def check_target(obj):
    """Check the target and the real mode/editability conditions before creating any datablock."""
    if obj is None or obj.type != "MESH":
        raise Refusal(NOT_MESH)
    mesh = obj.data
    if obj.library is not None or mesh.library is not None:
        raise Refusal(LINKED, name=obj.name)
    if not (obj.is_editable and mesh.is_editable) or obj.override_library or mesh.override_library:
        raise Refusal(NOT_EDITABLE, name=obj.name)
    if mesh.users - int(mesh.use_fake_user) > 1:
        raise Refusal(SHARED, name=obj.name)
    layer = bpy.context.view_layer
    active = layer.objects.active
    if obj.mode != "OBJECT" or mesh.is_editmode or (active is not None and active.mode != "OBJECT"):
        raise Refusal(OBJECT_MODE)
    scene = bpy.context.scene
    if not scene.is_editable or scene.override_library or layer.objects.get(obj.name) != obj:
        raise Refusal(SCENE_UNAVAILABLE)
    if not mesh.polygons:
        raise Refusal(NO_FACES)


def _restore_uv(mesh, owned, active, render):
    # Object Mode keeps the Attribute identity. Other layers are never removed, even if they match a former name.
    for layer in mesh.uv_layers:
        if layer.as_pointer() == owned:
            mesh.uv_layers.remove(layer)
            break
    if active and (layer := mesh.uv_layers.get(active)) is not None:
        mesh.uv_layers.active = layer
    if render and (layer := mesh.uv_layers.get(render)) is not None:
        layer.active_render = True


def _adopt(mesh, name, coords, rollback):
    """Install a fresh named UV without disturbing an existing map, including the old bake's default UV."""
    active = mesh.uv_layers.active
    render = next((uv.name for uv in mesh.uv_layers if uv.active_render), None)
    active_name = active.name if active is not None else None
    if name in mesh.attributes or f".pn.{name}" in mesh.attributes:
        raise Refusal(BAD_UVS)
    layer = mesh.uv_layers.new(name=name, do_init=False)
    if layer is None:
        raise Refusal(BAD_UVS)
    rollback.callback(_restore_uv, mesh, layer.as_pointer(), active_name, render)
    if layer.name != name:
        raise Refusal(BAD_UVS)
    layer.uv.foreach_set("vector", coords.ravel())
    mesh.update()
    return layer


def _make_material(material, image, uv_map, shading):
    """The texture is the colour and opacity of the visible surface."""
    tree = material.node_tree
    nodes, links = tree.nodes, tree.links
    output = next(node for node in nodes if node.type == "OUTPUT_MATERIAL")
    for node in [node for node in nodes if node != output]:
        nodes.remove(node)
    texture = nodes.new("ShaderNodeTexImage")
    texture.image, texture.interpolation, texture.location = image, "Closest", (-500, 200)
    mapping = nodes.new("ShaderNodeUVMap")
    mapping.uv_map, mapping.location = uv_map, (-750, 200)
    links.new(mapping.outputs["UV"], texture.inputs["Vector"])
    if shading == "FLAT":
        emission = nodes.new("ShaderNodeEmission")
        clear = nodes.new("ShaderNodeBsdfTransparent")
        shader = nodes.new("ShaderNodeMixShader")
        links.new(texture.outputs["Color"], emission.inputs["Color"])
        links.new(texture.outputs["Alpha"], shader.inputs["Fac"])
        links.new(clear.outputs["BSDF"], shader.inputs[1])
        links.new(emission.outputs["Emission"], shader.inputs[2])
        links.new(shader.outputs["Shader"], output.inputs["Surface"])
        emission.location, clear.location = (-200, 100), (-200, 300)
    else:
        shader = nodes.new("ShaderNodeBsdfPrincipled")
        shader.inputs["Roughness"].default_value = 1.0
        links.new(texture.outputs["Color"], shader.inputs["Base Color"])
        links.new(texture.outputs["Alpha"], shader.inputs["Alpha"])
        links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    shader.location = (0, 200)
    nodes.active = texture
    material_display_sync.sync(material, material_display_sync.CREATED)


def _pop_material_slots(mesh, count):
    """Keep the face attribute in place and out of Blender's per-slot index remap."""
    attributes = mesh.attributes
    index_layer = attributes.get("material_index")
    with ExitStack() as restore:
        if index_layer is not None:
            prefix = ".angelo_pixel_art_material_index"
            name, suffix = prefix, 1
            while name in attributes:
                name = f"{prefix}.{suffix}"
                suffix += 1
            restore.callback(setattr, index_layer, "name", "material_index")
            index_layer.name = name
        while len(mesh.materials) > count:
            mesh.materials.pop()


def _material_slots(obj, data_slots, object_slots):
    """Set mesh slots and object overrides. The caller writes the resulting face indices in bulk."""
    mesh = obj.data
    count = len(data_slots)
    for slot in list(obj.material_slots)[count:]:
        if slot.angelo_object_material is not None:
            slot.link = "OBJECT"
            slot.material = None
    if len(mesh.materials) > count:
        if count:
            _pop_material_slots(mesh, count)
        else:
            mesh.materials.clear()   # Popping the last mesh slot leaves an empty object slot.
    for index, material in enumerate(data_slots):
        if index == len(mesh.materials):
            mesh.materials.append(material)
        elif mesh.materials[index] != material:
            slot = obj.material_slots[index]
            slot.link, slot.material = "DATA", material
    for slot, (link, material) in zip(obj.material_slots, object_slots):
        if slot.angelo_object_material != material:
            slot.link = "OBJECT"
            slot.material = material
        slot.link = link


def _restore_materials(obj, data_slots, object_slots, active, indices, active_attribute):
    _material_slots(obj, data_slots, object_slots)
    attributes = obj.data.attributes
    if indices is not None:
        layer = attributes.get("material_index") or attributes.new("material_index", "INT", "FACE")
        layer.data.foreach_set("value", indices)
    if active_attribute is not None and attributes.get(active_attribute) is not None:
        attributes.active = attributes[active_attribute]   # Kept by name: a re-created attribute moves its index.
    obj.active_material_index = active
    obj.data.update()


def _assign_material(obj, material, rollback):
    mesh = obj.data
    indices = None
    index_layer = mesh.attributes.get("material_index")
    if index_layer is not None:
        indices = np.empty(len(mesh.polygons), dtype=np.int32)
        index_layer.data.foreach_get("value", indices)
    slots = [(slot.link, slot.angelo_object_material) for slot in obj.material_slots]
    active_attribute = mesh.attributes.active.name if mesh.attributes.active is not None else None
    rollback.callback(_restore_materials, obj, list(mesh.materials), slots, obj.active_material_index, indices,
                      active_attribute)
    losing = Counter(m for m in list(mesh.materials) + [m for _link, m in slots] if m is not None and m != material)
    # The person's materials the one Pixel Art material replaces would have no user left and vanish on save.
    pixel_art_history.keep(bpy.context.scene, pixel_art_history.KEPT_MATERIALS, losing, rollback)
    _material_slots(obj, [material], [("DATA", None)])
    index_layer = mesh.attributes.get("material_index")   # Every face is slot 0 now.
    if indices is not None and index_layer is not None:
        index_layer.data.foreach_set("value", np.zeros_like(indices))
    mesh.update()


def _palette_block(block, colours):
    for colour in colours:
        block.colors.new().color = pixel_art_colour.from_srgb(colour)


def _paint_texture(image, side, pixels, spec, opaque=None):
    """Quantize written texels and dilate in bounded bands. Blank starts filled. For a cutout, ``opaque`` marks the
    texels that contribute to the visible palette and receive whole alpha."""
    fixed = spec["fixed"]
    if pixels is None:
        pixels = np.empty((side * side, 4), dtype=np.float32)
        colours = fixed if fixed is not None else pam.to_bytes([BLANK])
        pixels[:, :3] = colours[0]
        pixels[:, 3] = 1.0
    else:
        covered = pixels[:, 3] > 0.5
        if not covered.any():
            from .pixel_art_bake import BAKE_NO_COVERAGE
            raise Refusal(BAKE_NO_COVERAGE)
        shown = covered if opaque is None else covered & opaque
        if not shown.any():
            from .pixel_art_bake import BAKE_INVISIBLE
            raise Refusal(BAKE_INVISIBLE)
        colours = fixed
        if colours is None:
            colours = pam.palette_from_histogram(*pam.histogram(pixels, shown), spec["colours"])
        for start in range(0, len(pixels), pam.TEXEL_BATCH):
            band = slice(start, start + pam.TEXEL_BATCH)
            color, mask = pixels[band, :3], covered[band]
            color[mask] = pam.quantize(color[mask], colours) if len(colours) > 1 else colours[0]
            color[~mask] = 0.0
        pixels[:, 3] = shown   # The gutter copies each texel's alpha with its colour.
        _, grown = pam.dilate(pixels.reshape(side, side, 4), covered.reshape(side, side), GUTTER, in_place=True)
        pixels[~grown.ravel(), 3] = 0.0
    image.pixels.foreach_set(pixels.ravel())
    image.pack()
    return colours


def setup(obj, spec, *, undo_push=None):
    """Set up a single-user mesh in Object Mode. A card can include its Undo push in the transaction."""
    from . import bake_maps_plan, pixel_art_bake, pixel_art_layout as layout

    started = time.perf_counter()
    spec = validate(spec)
    check_target(obj)
    try:
        if spec["source"] == "LOOK":
            pixel_art_bake.preflight(obj)
        else:
            bake_maps_plan.check_writers()
    except JobRequestError:
        raise Refusal(BUSY) from None
    bpy.context.view_layer.update()
    mesh, scene = obj.data, bpy.context.scene
    surface = layout.Surface(mesh)
    areas = surface.world_areas(mesh, obj.matrix_world)
    name, coords, side, passes, measured, coverage = layout.layout(obj, spec, surface, areas, LAYOUT_MAP)
    paint_before = pixel_art_history.settings(scene)
    with ExitStack() as rollback:
        uv = _adopt(mesh, name, coords, rollback)
        pixels, opaque = pixel_art_bake.bake_colour(obj, name, side) if spec["source"] == "LOOK" else (None, None)
        image = bpy.data.images.new("%s Pixels" % obj.name, side, side, alpha=True)
        rollback.callback(bpy.data.images.remove, image)
        color_spaces.mark_srgb(image.colorspace_settings)
        colours = _paint_texture(image, side, pixels, spec, opaque)
        del pixels, opaque
        material = bpy.data.materials.new("%s Pixel Art" % obj.name)
        rollback.callback(bpy.data.materials.remove, material)
        _make_material(material, image, name, spec["shading"])
        block = bpy.data.palettes.new("%s Palette" % obj.name)
        rollback.callback(bpy.data.palettes.remove, block)
        _palette_block(block, colours)
        _assign_material(obj, material, rollback)
        mesh.uv_layers.active = uv
        uv.active_render = True
        pixel_art_history.bind(scene, paint_before, image, block, rollback)
        if pixel_art_history.settings(scene) != ("IMAGE", "CLOSEST", image, block):
            raise Refusal(PAINT_BINDING)
        pixel_art_bake.verify_render(obj, material)
        receipt = facts(obj, prepared=(coords, measured, coverage))
        if (receipt.get("image_uid") != image.session_uid or receipt.get("uv_map") != name
                or not receipt.get("nearest") or not receipt.get("texels_painted")
                or any(receipt.get(key) for key in ("faces_outside", "collapsed_faces", "uv_stacks",
                                                    "overlap_faces", "overlapping_texels"))):
            raise Refusal(pixel_art_bake.BAKE_RESULT)
        palette = [pam.to_hex(color) for color in colours]
        checks = pixel_art_ops.checks_from_facts(receipt, spec["density"], spec["colours"], spec["snap"],
                                                 palette=" ".join(palette))
        if not checks[-1]["passed"]:
            raise Refusal(pixel_art_bake.BAKE_RESULT)
        receipt.update({"palette_name": block.name, "palette": palette, "material": material.name,
                        "islands": receipt["uv_islands"], "layout_passes": passes,
                        "look": "BAKED" if spec["source"] == "LOOK" else "BLANK",
                        # FLAT is exact only through the Standard view transform (AgX and Filmic reshape emission).
                        "view_transform": scene.view_settings.view_transform,
                        "checks": checks,
                        "milliseconds": round((time.perf_counter() - started) * 1e3)})
        if undo_push is not None:
            undo_push()
        rollback.pop_all()
    return receipt


def facts(obj, *, prepared=None):
    """Read-only measurements of the actual surface image, UVs, density and sampled colours."""
    from . import pixel_art_surface

    return pixel_art_surface.facts(obj, prepared)


def bound_uv_map(obj, node):
    """The UV map a Pixel Art texture node reads, when the mesh has it: its UV Map node's (Make may number the name,
    PixelArt.001), else the render-active map Blender samples through an unlinked or Texture Coordinate input."""
    from .bake_maps_graph import _source   # Through reroutes, as the surface check reads it.
    socket = _source(node.inputs["Vector"])
    source = socket.node if socket is not None else None
    if source is not None and source.type == "UVMAP" and source.uv_map:
        layer = obj.data.uv_layers.get(source.uv_map)
    elif source is None or source.type == "UVMAP" or (source.type == "TEX_COORD" and socket.name == "UV"):
        layer = next((uv for uv in obj.data.uv_layers if uv.active_render), None)
    else:
        layer = None   # Generated, object or other coordinates: not a texel map.
    return layer.name if layer is not None else None


def pixel_image(obj):
    """Find the paint/export image in the active node or material slots."""
    for slot in obj.material_slots:
        tree = slot.material.node_tree if slot.material else None
        node = tree.nodes.active if tree else None
        if node is not None and node.type == "TEX_IMAGE" and node.image is not None:
            return node.image, node
        for node in tree.nodes if tree else ():
            if node.type == "TEX_IMAGE" and node.image is not None:
                return node.image, node
    return None, None
