# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pixel Art colour boundaries and the Pencil's surface cache in background Blender.

Run with ``run_native_suites.py --include test_blender_pixel_art_colour``.
The receipt includes the first hover time on a 400,000-corner mesh.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
from time import perf_counter
import traceback
from types import SimpleNamespace

import bmesh
import bpy
import numpy as np
from _bpy import _angelo_texels as texels, _angelo_undo
from mathutils import Color, Matrix

assert bpy.app.background and "--factory-startup" in sys.argv
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import color_spaces, owned_paths, pixel_art, pixel_art_cursor  # noqa: E402
from angelo_agent import pixel_art_bake, pixel_art_export, pixel_art_paint as paint, pixel_art_surface  # noqa: E402
import pixel_art_fixtures  # noqa: E402

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}


def check(name, condition):
    report["checks"][name] = bool(condition)


def fresh():
    # Blender refuses a working-space change while a dirty canvas is still open.
    for collection in (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images, bpy.data.palettes):
        for block in list(collection):
            collection.remove(block)
    bpy.context.view_layer.update()


def grid(name, x_faces=1, y_faces=1):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    try:
        bm.loops.layers.uv.verify()
        bmesh.ops.create_grid(bm, x_segments=x_faces, y_segments=y_faces, size=1.0, calc_uvs=True)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def as_bytes(values):
    return np.rint(np.clip(values, 0.0, 1.0) * 255).astype(np.uint8)


def blender_display_bytes(rgb):
    return as_bytes(tuple(Color(rgb).from_scene_linear_to_srgb()))


def pixels(image):
    width, height = image.size
    values = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(values)
    return values.reshape(height, width, 4)


def image_of(name, values, *, float_buffer=False, is_data=False):
    height, width, _channels = values.shape
    image = bpy.data.images.new(name, width, height, alpha=True, float_buffer=float_buffer, is_data=is_data)
    if not float_buffer and not is_data:
        color_spaces.mark_srgb(image.colorspace_settings)
    image.pixels.foreach_set(values.astype(np.float32).ravel())
    return image


def paint_pixel(image, x, y):
    stroke = paint.Stroke(image, 1, False, False, paint.ink(bpy.context), repeat=False)
    width, height = image.size
    hit = stroke.canvas.hit(((x + 0.5) / width, (y + 0.5) / height))
    stroke.canvas.read(hit)
    stroke.begin("2D")
    try:
        stroke.paint([(hit, None)])
    finally:
        stroke.close()
    return stroke.canvas.read(hit)


def export_check(label, image, expected):
    png = OUT / (label + ".png")
    gpl = png.with_suffix(".gpl")
    assert owned_paths.vouch(str(png))
    pixel_art_export.export(label, image, str(png), 2, str(gpl))
    saved = bpy.data.images.load(str(png), check_existing=False)
    actual = as_bytes(pixels(saved))
    scaled = expected.repeat(2, axis=0).repeat(2, axis=1)
    check(label + "_png_bytes", np.array_equal(actual, scaled))
    lines = gpl.read_text(encoding="utf-8").splitlines()
    palette = {tuple(map(int, line.split()[:3])) for line in lines[4:]}
    png_colours = {tuple(rgb) for rgb in actual[actual[..., 3] > 127, :3]}
    check(label + "_gpl_matches_png", lines[0] == "GIMP Palette" and palette == png_colours)


def swatch_and_pick(label):
    settings = bpy.context.tool_settings.image_paint
    palette = bpy.data.palettes.new("RNA swatches")
    swatch = palette.colors.new()
    swatch.color = (0.2158605, 0.07, 0.62)
    palette.colors.active = swatch
    settings.palette = palette
    expected = blender_display_bytes(swatch.color)
    report["observed"][label + "_swatch_rgb"] = expected.tolist()
    check(label + "_fixed_palette",
          np.array_equal(as_bytes(pixel_art.validate({"from_palette": palette.name})["fixed"][0]), expected))
    image = image_of("Painted bytes", np.zeros((4, 7, 4)))
    sample = paint_pixel(image, 3, 1)
    check(label + "_painted_byte", np.array_equal(as_bytes(pixels(image)[1, 3, :3]), expected))

    paint.take(bpy.context, sample)
    check(label + "_pick_reuses_swatch", len(palette.colors) == 1 and palette.colors.active == swatch)
    palette.colors.clear()
    paint.take(bpy.context, sample)
    expected_linear = Color(tuple(expected / 255)).from_srgb_to_scene_linear()
    check(label + "_pick_writes_scene_linear",
          len(palette.colors) == 1 and np.allclose(palette.colors.active.color, expected_linear, atol=1e-6))
    check(label + "_pick_repaints_same_bytes", np.array_equal(as_bytes(paint_pixel(image, 1, 2)[:3]), expected))
    settings.palette = None
    settings.unified_paint_settings.use_unified_color = True
    check(label + "_unified_brush_repaints_same_bytes",
          np.array_equal(as_bytes(paint_pixel(image, 4, 0)[:3]), expected))

    rgba = np.zeros((4, 7, 4), dtype=np.uint8)
    rgba[1, 3] = rgba[2, 1] = rgba[0, 4] = (*expected, 255)
    export_check(label + "_paint", image, rgba)


def float_texture(label, *, data=False):
    straight = np.array([[[0.15, 0.52, 0.28, 1.0], [1.17, 0.58, 0.26, 0.75]],
                         [[0.34, 0.08, 0.45, 0.25], [0.002, 0.04, 0.27, 1.0]]], dtype=np.float32)
    premultiplied = straight.copy()
    premultiplied[..., :3] *= straight[..., 3:4]
    image = image_of("Float texels", premultiplied, float_buffer=True, is_data=data)
    assert image.is_float and image.colorspace_settings.is_data == data
    expected = as_bytes(straight)
    if not data:
        for y, x in np.ndindex(straight.shape[:2]):
            expected[y, x, :3] = blender_display_bytes(straight[y, x, :3])

    painted, used, sampled = pixel_art_surface._colours(image, np.ones((2, 2), dtype=bool), 2, 2)
    visible = {"#" + rgb.tobytes().hex() for rgb in expected[expected[..., 3] > 127, :3]}
    check(label + "_surface_reads_same_bytes", painted == 3 and used == len(visible) and set(sampled) == visible)
    export_check(label, image, expected)


def bake_look(label):
    obj = grid("Baked look")
    material = bpy.data.materials.new("Base and emission")
    bsdf = material.node_tree.nodes["Principled BSDF"]
    base, emission = (0.11, 0.24, 0.33), (0.16, 0.18, 0.07)
    bsdf.inputs["Base Color"].default_value = (*base, 1.0)
    bsdf.inputs["Emission Color"].default_value = (*emission, 1.0)
    bsdf.inputs["Emission Strength"].default_value = 1.0
    obj.data.materials.append(material)
    receipt = pixel_art.setup(obj, {"density": 8, "unwrap": "KEEP"})
    expected = blender_display_bytes(np.add(base, emission))
    check(label + "_bake_palette", receipt["palette"] == ["#" + expected.tobytes().hex()])
    swatch = bpy.data.palettes[receipt["palette_name"]].colors[0]
    linear = Color(tuple(expected / 255)).from_srgb_to_scene_linear()
    check(label + "_created_palette_rna", np.allclose(swatch.color, linear, atol=1e-6))


def transparent_looks():
    """Review r2bc M3 / r3 M3: a cutout look stays a cutout. Cycles' transparency is baked (Bake Maps' alpha channel),
    each texel is whole or cut out and the palette is the shown one. A colour into a Mix factor converts by luminance
    in Cycles (a folded value would read red as 1): a group's red factor over a Transparent closure is mostly see-through,
    so that look shows no texel and is refused with nothing changed."""
    def look(name):
        obj = grid(name, 4, 4)
        material = bpy.data.materials.new(name)
        obj.data.materials.append(material)
        return obj, material.node_tree, material.node_tree.nodes["Principled BSDF"]

    def checker(tree):
        node = tree.nodes.new("ShaderNodeTexChecker")
        node.inputs["Scale"].default_value = 3.0
        return node.outputs["Fac"]

    mask, tree, bsdf = look("Alpha mask")
    cells = checker(tree).node   # Shown cells red, hidden cells blue: blue must reach neither the texels nor the palette.
    cells.inputs["Color1"].default_value, cells.inputs["Color2"].default_value = (0.8, 0.05, 0.05, 1.0), (0.05, 0.05, 0.8, 1.0)
    tree.links.new(cells.outputs["Color"], bsdf.inputs["Base Color"])
    tree.links.new(cells.outputs["Fac"], bsdf.inputs["Alpha"])
    mixed, tree, bsdf = look("Transparent mix")
    mix = tree.nodes.new("ShaderNodeMixShader")
    tree.links.new(checker(tree), mix.inputs["Fac"])
    tree.links.new(tree.nodes.new("ShaderNodeBsdfTransparent").outputs[0], mix.inputs[1])
    tree.links.new(bsdf.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], tree.nodes["Material Output"].inputs["Surface"])
    for key, obj in (("alpha_mask", mask), ("transparent_mix", mixed)):
        receipt = pixel_art.setup(obj, {"density": 8, "unwrap": "KEEP"})
        alpha = pixels(bpy.data.images[receipt["image"]])[..., 3]
        check("cutout_kept_" + key, set(np.unique(alpha)) == {0.0, 1.0}
              and 0 < receipt["texels_painted"] < 0.8 * receipt["texels_covered"])
        if key == "alpha_mask":   # Review r4: the shown cells are the red ones, never an inverted mask.
            shown = pixels(bpy.data.images[receipt["image"]])[alpha == 1.0][:, :3]
            swatches = [bytes.fromhex(code[1:]) for code in receipt["palette"]]
            check("cutout_shows_its_own_cells", len(shown) and bool(np.all(shown[:, 0] > shown[:, 2]))
                  and all(colour[0] > colour[2] for colour in swatches))
    # An importer's habit (FBX): an opaque picture's Alpha wired into Principled Alpha. Measured, not assumed: whole.
    imported, tree, bsdf = look("Imported opaque")
    picture = image_of("Opaque albedo", np.tile([0.4, 0.3, 0.2, 1.0], (8, 8, 1)))
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = picture
    tree.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
    tree.links.new(node.outputs["Alpha"], bsdf.inputs["Alpha"])
    receipt = pixel_art.setup(imported, {"density": 8, "unwrap": "KEEP"})   # Every texel the surface samples shown.
    check("opaque_picture_into_alpha_stays_whole", receipt["texels_painted"] == receipt["texels_covered"] > 0)

    # Review r4 M2: the Mix Shader INSIDE a group whose output is the mixed shader, its factor the group's colour
    # input. Cycles converts the colour by luminance (red ~0.21: mostly see-through, refused; green ~0.72: mostly the
    # solid BSDF, whole); a fold that took the first channel answers the opposite both times.
    for key, colour, invisible in (("red", (1.0, 0.0, 0.0, 1.0), True), ("green", (0.0, 1.0, 0.0, 1.0), False)):
        inner = bpy.data.node_groups.new("Mixed inside " + key, "ShaderNodeTree")
        inner.interface.new_socket("Colour", in_out="INPUT", socket_type="NodeSocketColor")
        inner.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
        mixed_inside = inner.nodes.new("ShaderNodeMixShader")
        inner.links.new(inner.nodes.new("NodeGroupInput").outputs[0], mixed_inside.inputs["Fac"])
        inner.links.new(inner.nodes.new("ShaderNodeBsdfTransparent").outputs[0], mixed_inside.inputs[1])
        inner.links.new(inner.nodes.new("ShaderNodeBsdfPrincipled").outputs[0], mixed_inside.inputs[2])
        inner.links.new(mixed_inside.outputs[0], inner.nodes.new("NodeGroupOutput").inputs[0])
        grouped, tree, _bsdf = look("Grouped mix " + key)
        instance = tree.nodes.new("ShaderNodeGroup")
        instance.node_tree = inner
        instance.inputs[0].default_value = colour
        tree.links.new(instance.outputs[0], tree.nodes["Material Output"].inputs["Surface"])
        try:
            receipt = pixel_art.setup(grouped, {"density": 8, "unwrap": "KEEP"})
            outcome = receipt["texels_painted"] == receipt["texels_covered"] > 0
        except pixel_art.Refusal as error:
            outcome = "refused" if error.template is pixel_art_bake.BAKE_INVISIBLE else repr(error)
        check("grouped_mix_" + key + "_converted_by_luminance", outcome == ("refused" if invisible else True))
    # A tinted Transparent BSDF passes only its Color (Cycles: alpha is one minus its average): a dark tint is solid.
    tinted, tree, bsdf = look("Tinted transparent")
    mix = tree.nodes.new("ShaderNodeMixShader")
    tree.links.new(checker(tree), mix.inputs["Fac"])
    clear = tree.nodes.new("ShaderNodeBsdfTransparent")
    clear.inputs["Color"].default_value = (0.1, 0.1, 0.1, 1.0)
    tree.links.new(clear.outputs[0], mix.inputs[1])
    tree.links.new(bsdf.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], tree.nodes["Material Output"].inputs["Surface"])
    receipt = pixel_art.setup(tinted, {"density": 8, "unwrap": "KEEP"})
    check("dark_tinted_transparent_stays_whole", receipt["texels_painted"] == receipt["texels_covered"] > 0)
    # A varying tint (the built graph, not a fold): a quarter-solid mix over a Transparent BSDF whose Color is a
    # checker of white (passes all light: cut out) and near black (passes little: shown). A closure read as fully
    # transparent whatever its Color would cut out everything and refuse the look.
    varying, tree, bsdf = look("Varying tint")
    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.inputs["Fac"].default_value = 0.25
    cells = checker(tree).node
    cells.inputs["Color1"].default_value, cells.inputs["Color2"].default_value = (1.0, 1.0, 1.0, 1.0), (0.05, 0.05, 0.05, 1.0)
    clear = tree.nodes.new("ShaderNodeBsdfTransparent")
    tree.links.new(cells.outputs["Color"], clear.inputs["Color"])
    tree.links.new(cells.outputs["Color"], bsdf.inputs["Base Color"])   # Its own colour: white cells, dark cells.
    tree.links.new(clear.outputs[0], mix.inputs[1])
    tree.links.new(bsdf.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], tree.nodes["Material Output"].inputs["Surface"])
    try:   # Shown: the dark cells only (an inverted reading would show the white ones), and no bright swatch.
        receipt = pixel_art.setup(varying, {"density": 8, "unwrap": "KEEP"})
        texels = pixels(bpy.data.images[receipt["image"]])
        shown = texels[texels[..., 3] == 1.0][:, :3]
        swatches = [bytes.fromhex(code[1:]) for code in receipt["palette"]]
        varied = (0 < receipt["texels_painted"] < receipt["texels_covered"] and len(shown) > 0
                  and float(shown.max()) < 0.5 and all(max(colour) < 128 for colour in swatches))
    except pixel_art.Refusal as error:
        varied = repr(error)
    check("varying_tint_cuts_out_only_its_clear_cells", varied is True)

    group = bpy.data.node_groups.new("Factor colour", "ShaderNodeTree")
    group.interface.new_socket("Colour", in_out="INPUT", socket_type="NodeSocketColor")
    group.interface.new_socket("Colour", in_out="OUTPUT", socket_type="NodeSocketColor")
    group.links.new(group.nodes.new("NodeGroupInput").outputs[0], group.nodes.new("NodeGroupOutput").inputs[0])
    converted, tree, bsdf = look("Converted factor")
    instance = tree.nodes.new("ShaderNodeGroup")
    instance.node_tree = group
    instance.inputs[0].default_value = (1.0, 0.0, 0.0, 1.0)
    mix = tree.nodes.new("ShaderNodeMixShader")
    tree.links.new(instance.outputs[0], mix.inputs["Fac"])
    tree.links.new(tree.nodes.new("ShaderNodeBsdfTransparent").outputs[0], mix.inputs[1])
    tree.links.new(bsdf.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], tree.nodes["Material Output"].inputs["Surface"])
    state = (tuple(uv.name for uv in converted.data.uv_layers), tuple(converted.data.materials), len(bpy.data.images),
             len(bpy.data.materials), len(bpy.data.palettes))
    try:
        pixel_art.setup(converted, {"density": 8, "unwrap": "KEEP"})
        refused = False
    except pixel_art.Refusal as error:
        refused = error.template is pixel_art_bake.BAKE_INVISIBLE
    after = (tuple(uv.name for uv in converted.data.uv_layers), tuple(converted.data.materials), len(bpy.data.images),
             len(bpy.data.materials), len(bpy.data.palettes))
    check("see_through_look_refused_unchanged", refused and after == state)


def opaque_look_unchanged():
    """Orchestrator ruling on r3 M3: an opaque look gets no third pass and exactly the texture it got before the alpha
    carry (the 521cc9708e8 algorithm, inlined here as the reference) on scattered coverage and a 4-colour palette."""
    obj = grid("Opaque look", 3, 3)
    material = bpy.data.materials.new("Opaque")
    material.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.2, 0.5, 0.3, 1.0)
    obj.data.materials.append(material)
    channels, real_pass = [], pixel_art_bake._pass

    def counted(plan, channel, side, uv_map):
        channels.append(channel)
        return real_pass(plan, channel, side, uv_map)

    pixel_art_bake._pass = counted
    try:
        pixel_art.setup(obj, {"density": 8, "unwrap": "KEEP"})
    finally:
        pixel_art_bake._pass = real_pass
    check("opaque_look_bakes_two_passes", channels == ["BASE_COLOR", "EMISSION"])

    side, rng = 24, np.random.default_rng(2303)
    baked = rng.random((side * side, 4)).astype(np.float32)
    baked[:, 3] = (rng.random(side * side) > 0.55).astype(np.float32)   # Scattered coverage: gutters everywhere.
    spec = {"fixed": None, "colours": 4}

    class Sink:
        def __init__(self):
            self.pixels = SimpleNamespace(foreach_set=lambda values: setattr(self, "values", np.array(values)))

        def pack(self):
            pass

    now, before = Sink(), Sink()
    pixel_art._paint_texture(now, side, baked.copy(), spec)
    pixels = baked.copy()   # The reference: _paint_texture as it was at 521cc9708e8.
    covered = pixels[:, 3] > 0.5
    colours = pixel_art.pam.palette_from_histogram(*pixel_art.pam.histogram(pixels, covered), 4)
    for start in range(0, len(pixels), pixel_art.pam.TEXEL_BATCH):
        band = slice(start, start + pixel_art.pam.TEXEL_BATCH)
        color, mask = pixels[band, :3], covered[band]
        color[mask] = pixel_art.pam.quantize(color[mask], colours)
        color[~mask] = 0.0
    _, grown = pixel_art.pam.dilate(pixels[:, :3].reshape(side, side, 3), covered.reshape(side, side),
                                    pixel_art.GUTTER, in_place=True)
    pixels[:, 3] = grown.ravel()
    before.pixels.foreach_set(pixels.ravel())
    check("opaque_texture_byte_identical", now.values.tobytes() == before.values.tobytes())


def colour_spaces_in_one_file():
    for label, name, interop in (("rec709", "Linear Rec.709", "lin_rec709_scene"),
                                 ("acescg", "ACEScg", "lin_ap1_scene"),
                                 ("rec2020", "Linear Rec.2020", "lin_rec2020_scene"),
                                 ("back_to_rec709", "Linear Rec.709", "lin_rec709_scene")):
        fresh()
        # BlendFileColorspace.working_space is read-only. Use the same operator as the Working Space panel.
        if bpy.data.colorspace.working_space != name:
            result = bpy.ops.wm.set_working_color_space("EXEC_DEFAULT", False, working_space=name, convert_colors=False)
            assert result == {"FINISHED"}, (name, result)
        check(label + "_working_space", bpy.data.colorspace.working_space_interop_id == interop)
        swatch_and_pick(label)
        float_texture(label + "_float")
        bake_look(label)
        # The fold converts a colour factor by THIS working space's luminance: green 0.72 is 0.515 in Rec.709
        # (mostly solid: whole) and about 0.49 in ACEScg and Rec.2020 (mostly see-through: refused).
        folded = grid("Grouped " + label, 4, 4)
        pixel_art_fixtures.grouped_mix(folded, (0.0, 0.72, 0.0))
        check(label + "_fold_uses_the_working_space_luminance",
              pixel_art_fixtures.whole_or_refused(folded) == (True if "rec709" in label else "refused"))
    check("rec709_swatch_keeps_original_bytes", report["observed"]["rec709_swatch_rgb"] == [128, 75, 206]
          and report["observed"]["rec709_swatch_rgb"] == report["observed"]["back_to_rec709_swatch_rgb"])
    float_texture("float_data", data=True)


def stroke_keeps_surface():
    context = bpy.context
    context.preferences.edit.use_global_undo = True
    assert _angelo_undo.keep_background_document()
    obj, other = grid("Paint surface"), grid("Unrelated mesh")
    image = image_of("Canvas", np.zeros((4, 7, 4)))
    material = bpy.data.materials.new("Canvas material")
    pixel_art._make_material(material, image, obj.data.uv_layers.active.name, "LIT")
    obj.data.materials.append(material)
    context.scene.frame_set(1)
    updates = set()

    def observe(_scene, depsgraph):
        updates.update(update.id.original.session_uid for update in depsgraph.updates
                       if update.is_updated_geometry or update.is_updated_transform)

    handlers = bpy.app.handlers.depsgraph_update_post
    installed = paint._forget in handlers
    if not installed:
        paint.register()
    handlers.append(observe)
    later_scene = bpy.data.scenes.new("Later paint frame")
    try:
        later_scene.collection.objects.link(obj)
        paint._forget_all()
        cached = paint.surface(context, obj, None)
        assert texels.begin(image, space="3D")
        assert texels.paint(image, 0, [(2, 1)], (0.3, 0.7, 0.2)) == 1
        context.view_layer.update()
        updates.clear()
        texels.end(image)
        context.view_layer.update()
        check("stroke_end_delivers_canvas_geometry_update", image.session_uid in updates)
        check("stroke_end_keeps_surface", paint.surface(context, obj, None) is cached)
        other.location.x += 1.0
        other.data.update()
        context.view_layer.update()
        check("unrelated_mesh_keeps_surface", paint.surface(context, obj, None) is cached)
        obj.location.x += 0.25
        context.view_layer.update()
        moved = paint.surface(context, obj, None)
        check("object_transform_rebuilds_surface", moved is not cached)
        obj.data.vertices[0].co.z += 0.2
        obj.data.update()
        context.view_layer.update()
        edited = paint.surface(context, obj, None)
        check("own_mesh_edit_rebuilds_surface", edited is not moved)
        slide = obj.modifiers.new("Frame slide", "DISPLACE")
        slide.direction, slide.mid_level = "X", 0.0
        slide.driver_add("strength").driver.expression = "frame / 8"
        later_scene.frame_set(5)
        context.view_layer.update()   # Both graphs are evaluated before sampling either view.
        first = paint.surface(context, obj, None)
        check("modifier_change_rebuilds_surface", first is not edited)
        with context.temp_override(scene=later_scene, view_layer=later_scene.view_layers[0]):
            second = paint.surface(context, obj, None)
        canvas = paint.TexelCanvas(image, repeat=True)
        # The ray crosses the quad's interior at both offsets (1/8 and 5/8).
        hits = [target.hit((0.0625, 0.25, 1.0), (0, 0, -1)) for target in (first, second)]
        texel_hits = [canvas.hit(hit[1]).texel if hit is not None else None for hit in hits]
        report["observed"]["scene_surface_texels"] = texel_hits
        check("scene_surface_texels", texel_hits == [(2, 2), (0, 2)])
        check("return_to_first_scene_reuses_surface", paint.surface(context, obj, None) is first)
    finally:
        texels.end()
        bpy.data.scenes.remove(later_scene)
        handlers.remove(observe)
        if not installed:
            paint.unregister()


def first_hover():
    context = bpy.context
    obj = grid("Hover grid", 400, 250)
    image = image_of("Hover canvas", np.zeros((8, 8, 4)))
    settings = context.tool_settings.image_paint
    settings.mode, settings.canvas = "IMAGE", image
    context.view_layer.update()
    paint._forget_all()
    # Supply the toolbar selection and view matrices without opening a GUI window.
    tool = SimpleNamespace(idname="angelo.pixel_pencil",
                           operator_properties=lambda _name: SimpleNamespace(mode="PENCIL", size=1, round_tip=False))
    tools = SimpleNamespace(from_space_view3d_mode=lambda *_args, **_kwargs: tool)
    view = Matrix.Translation((0.0, 0.0, -2.0))
    hover_context = SimpleNamespace(active_object=obj, space_data=SimpleNamespace(type="VIEW_3D"),
                                    workspace=SimpleNamespace(tools=tools), tool_settings=context.tool_settings,
                                    region=SimpleNamespace(width=128, height=128),
                                    region_data=SimpleNamespace(is_perspective=False, view_perspective="ORTHO",
                                                                view_matrix=view, perspective_matrix=view),
                                    evaluated_depsgraph_get=context.evaluated_depsgraph_get)
    started = perf_counter()
    outline = pixel_art_cursor.outline_at(hover_context, (53, 61))
    elapsed = perf_counter() - started
    surface = paint.surface(context, obj, None)
    corners = len(obj.data.loops)
    check("first_hover_on_connected_grid", corners == 400_000 and bool(outline)
          and np.all(surface.islands == surface.islands[0]))
    report["observed"]["first_hover"] = {"corners": corners, "triangles": len(surface.tris),
                                         "milliseconds": elapsed * 1000}
    surface.suspect = True   # As after a stroke: the next sample checks the fingerprint (review r3 N6).
    started = perf_counter()
    kept = paint.surface(context, obj, None)
    report["observed"]["hover_after_stroke"] = {"milliseconds": (perf_counter() - started) * 1000}
    check("hover_after_stroke_keeps_the_surface", kept is surface and not kept.suspect)


try:
    colour_spaces_in_one_file()
    for fixture in (stroke_keeps_surface, first_hover, transparent_looks, opaque_look_unchanged):
        fresh()
        fixture()
    report["success"] = bool(report["checks"]) and all(report["checks"].values())
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("PIXEL_ART_COLOUR failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
