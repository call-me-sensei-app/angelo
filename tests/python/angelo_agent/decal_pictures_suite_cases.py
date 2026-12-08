# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The decal pictures background suite's review cases (test_blender_decal_pictures.py): refusals that leave nothing,
missing and one-pixel pictures, identity through renames, duplicates and re-imports, a large set fitting its host,
pictures kept before placement and images in use never changed (audit #307), and the r2 review's classes. Split from
the suite for the repo's 500 lines."""

import bpy
import numpy as np

from angelo_agent import decal, decal_images, decal_spec
from decals_suite_support import check
from decal_pictures_suite_support import (PICTURES, OUT, _DEFAULTS, _cancelled, _ids, _place, _plate, _save,
                                          _save_to, fresh_keep_images)


def refusals_leave_nothing():
    """Review r1: a refused import or placement left images, marks, objects or meshes behind."""
    from angelo_agent import decal_tool
    fresh_keep_images()
    plate = _plate("Refusals", size=1.0)
    (PICTURES / "broken.png").write_bytes(b"\x89PNG\r\n\x1a\n not a picture")
    good = np.zeros((32, 32, 4))
    good[8:24, 8:24] = (0.2, 0.4, 0.9, 1.0)
    _save("fresh.png", good, 'PNG')
    before = _ids()
    result = bpy.ops.angelo.decal_add_images.poll() and _cancelled(lambda: bpy.ops.angelo.decal_add_images(
        directory=str(PICTURES), files=[{"name": "fresh.png"}, {"name": "broken.png"}]))
    check("a_batch_with_a_broken_picture_adds_none", result and _ids() == before
          and bpy.data.images.get("fresh.png") is None)
    plain = bpy.data.images.new("Never marked", 16, 16)   # An image of the file, never a decal picture.
    plain.use_fake_user = True
    before = _ids()
    attempts = ({"images": ["Never marked"], "use": "MASK", "material": "No such material"},
                {"images": ["Never marked", "missing.png"]},
                {"images": ["Never marked"], "columns": 400, "rows": 1})
    refused = []
    for parameters in attempts:
        try:
            decal_tool.run(plate, dict(_DEFAULTS(), **parameters))
            refused.append(False)
        except Exception:   # noqa: BLE001  Refused or LIMIT_EXCEEDED: either is a refusal here.
            refused.append(True)
    check("refused_placements_leave_the_file_as_it_was", all(refused) and _ids() == before
          and plain.get(decal_images.SOURCE) is None, refused=refused)


def missing_tiny_and_identity():
    """Review r1: a picture whose file went missing, a relief one pixel across, and a different picture that takes a
    placed picture's old name."""
    from angelo_agent import decal_tool
    fresh_keep_images()
    plate = _plate("Identity", size=1.5)
    line = np.dstack([np.linspace(0, 1, 40)[None, :]] * 3 + [np.ones((1, 40))])
    _save("line.png", line, 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "line.png"}])
    result, made, checks = _place(plate, images=["line.png"], use="RELIEF", size=[0.5, 0.05])
    check("a_relief_one_pixel_high_places", result == {'FINISHED'} and len(made) == 1)
    first = np.zeros((64, 64, 4))
    first[16:48, 16:48] = (1.0, 0.1, 0.1, 1.0)
    _save("mark.png", first, 'PNG')
    second_dir = PICTURES / "second"
    second_dir.mkdir(exist_ok=True)
    second = np.zeros((64, 64, 4))
    second[8:56, 28:36] = (0.1, 1.0, 0.1, 1.0)
    _save_to(second_dir, "mark.png", second)
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "mark.png"}])
    _r, old, _c = _place(plate, images=["mark.png"], offset=[-0.4, 0.3])
    original = bpy.data.images["mark.png"]
    original.name = "old mark"
    bpy.ops.angelo.decal_add_images(directory=str(second_dir), files=[{"name": "mark.png"}])
    _r, new, _c = _place(plate, images=["mark.png"], offset=[0.4, 0.3])

    def sampled(obj):
        return {n.image for m in obj.data.materials for n in m.node_tree.nodes
                if n.bl_idname == "ShaderNodeTexImage" and n.image is not None}
    newcomer = bpy.data.images["mark.png"]
    check("a_later_picture_of_an_old_name_never_reuses_its_material", newcomer != original
          and sampled(new[0]) == {newcomer} and sampled(old[0]) == {original})
    decal.reproject(old[0])
    check("a_renamed_picture_still_draws", sampled(old[0]) == {original} and len(old[0].data.polygons) > 0)
    faces = len(old[0].data.polygons)
    original.filepath = str(PICTURES / "gone.png")   # Its file is gone: Blender reads no pixels.
    original.reload()
    error = None
    try:
        patch = decal.reproject(old[0])
    except Exception as failure:   # noqa: BLE001
        error = repr(failure)
    check("a_missing_picture_keeps_its_decal_and_never_raises", error is None and patch is None
          and len(old[0].data.polygons) == faces, error=error)
    try:
        decal_tool.run(plate, dict(_DEFAULTS(), images=["old mark"]))
        refused = None
    except decal_spec.Refused as failure:
        refused = str(failure)
    check("placing_a_missing_picture_is_refused_with_how_to_relink", refused is not None and "relink" in refused,
          refused=refused)


def a_large_set_fits():
    """Review r1: four large pictures on a square panel hung off it in one row."""
    from angelo_agent import decal_tool
    fresh_keep_images()
    panel = _plate("Square panel", size=1.0)
    names = []
    for index in range(4):
        image = bpy.data.images.new("big %d" % index, 2600, 2600)
        image.generated_color = (0.1 + 0.2 * index, 0.3, 0.6, 1.0)
        decal_images.listed(image)
        names.append(image.name)
    decals, _checks, missed = decal_tool.run(panel, dict(_DEFAULTS(), images=names))
    check("a_large_default_set_fits_its_host", len(decals) == 4 and not missed, missed=missed)




def _material_images(obj):
    return {n.image for m in obj.data.materials if m is not None for n in m.node_tree.nodes
            if n.bl_idname == "ShaderNodeTexImage" and n.image is not None}


def review_r2():
    """Review r2's classes, each on the result: a placement on a surface facing away, a missing picture in Your
    Pictures and in a batch, a duplicated image, a re-added file whose relief copy keeps its path, unsaved painting,
    premultiplied float colour, a signed normal map, a relief made again for a changed picture, and Project Decals
    Again with a picture whose file went missing."""
    from angelo_agent import decal_picture_ops, decal_tool
    fresh_keep_images()
    plate = _plate("Single sided", size=1.0)
    spot = np.zeros((32, 32, 4))
    spot[8:24, 8:24] = (0.9, 0.2, 0.1, 1.0)
    _save("spot.png", spot, 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "spot.png"}])
    before = _ids()
    try:
        decal_tool.run(plate, dict(_DEFAULTS(), images=["spot.png"], towards=[0.0, 0.0, -1.0]))
        refused = None
    except decal_spec.Refused as error:
        refused = str(error)
    check("a_surface_facing_away_places_nothing_and_is_refused", refused is not None and _ids() == before,
          refused=refused)

    _save("lost.png", spot, 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "lost.png"}])
    lost = bpy.data.images["lost.png"]
    lost.filepath = str(PICTURES / "nowhere.png")
    lost.reload()
    pictures = decal_picture_ops.Pictures()
    listed = {item.title: item for item, _mask in pictures.listed()}
    check("a_missing_picture_stays_listed", "lost.png" in listed and listed["lost.png"].missing)
    try:
        decal_tool.run(plate, dict(_DEFAULTS(), images=["spot.png", "lost.png"]))
        named = None
    except decal_spec.Refused as error:
        named = str(error)
    check("a_batch_with_a_missing_picture_names_it", named is not None and "lost.png" in named, named=named)
    pictures.remove(listed["lost.png"].id)
    check("a_missing_picture_can_be_removed", "lost.png" not in {i.title for i, _m in pictures.listed()})

    original = bpy.data.images["spot.png"]
    twin = original.copy()   # A person's Duplicate: custom properties copied.
    decal_images.mark(twin)
    check("a_duplicated_image_gets_its_own_identity",
          twin[decal_images.SOURCE]["id"] != original[decal_images.SOURCE]["id"]
          and decal_images.by_key(original[decal_images.SOURCE]["id"]) == original)

    _save("relief_source.png", np.dstack([np.tile(np.linspace(0, 1, 16), (16, 1))] * 3 + [np.ones((16, 16))]), 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "relief_source.png"}])
    _place(plate, images=["relief_source.png"], use="RELIEF", offset=[0.3, 0.3])
    again = decal_images.load([str(PICTURES / "relief_source.png")])[0]
    check("adding_a_file_again_never_takes_angelos_copy", again == bpy.data.images["relief_source.png"]
          and again.get(decal_images.DERIVED) is None)

    painted = bpy.data.images.new("painted", 32, 32, alpha=True)
    pixels = np.zeros((32, 32, 4), dtype=np.float32)
    pixels[..., 3] = 1.0
    pixels[:, 16:, :3] = 1.0   # Half white, half black, never saved: a copy would read the generator's fill.
    painted.pixels.foreach_set(pixels.ravel())
    small = decal_images._small(painted, 8)
    check("unsaved_painting_is_read_from_the_live_pixels", painted.is_dirty and small[..., 0].min() < 0.1
          and small[..., 0].max() > 0.9)

    half = bpy.data.images.new("half white", 8, 8, alpha=True, float_buffer=True)
    premul = np.zeros((8, 8, 4), dtype=np.float32)
    premul[...] = (0.5, 0.5, 0.5, 0.5)   # Half-transparent white, stored premultiplied.
    half.pixels.foreach_set(premul.ravel())
    decal_images.listed(half)
    item = decal_images.own_item(half, "COLOR", "DARK")
    shown = decal_images.mask_values(decal_images.as_scene(half, decal_images._small(half, 8)), item)
    check("premultiplied_white_is_white_to_the_mask", float(shown.max()) < 0.05, shown=float(shown.max()))

    signed = bpy.data.images.new("signed normals", 16, 16, alpha=True, float_buffer=True)
    vectors = np.zeros((16, 16, 4), dtype=np.float32)
    vectors[..., 2] = 1.0
    vectors[:, :8, 0], vectors[:, :8, 2] = -0.4, 0.9165   # Tilted to -x on the left half.
    vectors[..., 3] = 1.0
    signed.pixels.foreach_set(vectors.ravel())
    decal_images.listed(signed)
    marks = decal_images.mark(signed)
    texture = decal_images.texture_image(decal_images.own_item(signed, "NORMAL_MAP", "NONE"))
    encoded = np.empty(16 * 16 * 4, dtype=np.float32)
    texture.pixels.foreach_get(encoded)
    encoded = encoded.reshape(16, 16, 4)
    check("a_signed_normal_map_is_sampled_encoded", bool(marks["signed"]) and marks["use"] == "NORMAL_MAP"
          and np.allclose(encoded[0, 12, :3], (0.5, 0.5, 1.0), atol=0.01)
          and np.allclose(encoded[0, 2, :3], (0.3, 0.5, 0.958), atol=0.01))

    other = _plate("Second host", size=1.0)
    first = [o for o in bpy.data.objects if o.angelo_decal.is_decal and o.angelo_decal.use == "RELIEF"
             and o.angelo_decal.image == again]
    old_texture = next(iter(_material_images(first[0])))
    old_name = old_texture.name
    flat = np.zeros((16, 16, 4), dtype=np.float32)
    flat[..., 3] = 1.0
    again.pixels.foreach_set(flat.ravel())   # The picture changed in memory: its relief must be made again.
    again.update()
    _place(other, images=["relief_source.png"], use="RELIEF")
    new_texture = next(iter(_material_images(first[0])))
    check("a_changed_picture_s_relief_is_made_again_for_every_decal", new_texture.name != old_name
          and new_texture is not None and bpy.data.images.get(old_name) is None)
    painted = new_texture   # The person paints on the relief Angelo made, then the picture changes again.
    painted.pixels.foreach_set(np.full(len(painted.pixels), 0.42, dtype=np.float32))
    again.pixels.foreach_set(np.ones(16 * 16 * 4, dtype=np.float32))
    again.update()
    _place(other, images=["relief_source.png"], use="RELIEF", offset=[0.25, 0.0])
    kept = next(iter(_material_images(first[0])))
    check("a_relief_the_person_painted_on_is_never_replaced_or_removed", kept == painted
          and painted.name in bpy.data.images and abs(painted.pixels[0] - 0.42) < 0.01)
    painted.pixels.foreach_set(np.full(len(painted.pixels), 0.37, dtype=np.float32))   # Painted again; the picture
    again.pixels.foreach_set(flat.ravel())                                              # changes again; placed on
    again.update()                                                                      # the same host this time.
    host_of_first = first[0].angelo_decal.host
    _place(host_of_first, images=["relief_source.png"], use="RELIEF", offset=[-0.25, 0.0])
    still = next(iter(_material_images(first[0])))
    check("a_painted_relief_stays_on_its_decal_when_the_same_host_gets_another", still == painted
          and abs(painted.pixels[0] - 0.37) < 0.01, still=getattr(still, "name", None))
    from angelo_agent import decal_props
    decal_props.refit(first[0])   # Moved with Follow (or Project Decals Again): projected again, relief and all.
    refitted = next(iter(_material_images(first[0])))
    check("a_painted_relief_stays_on_its_decal_through_a_refit", refitted == painted,
          refitted=getattr(refitted, "name", None))

    keeper = [o for o in bpy.data.objects if o.angelo_decal.is_decal and o.angelo_decal.image
              and o.angelo_decal.image.name == "spot.png"]
    if not keeper:
        keeper = decal_tool.run(plate, dict(_DEFAULTS(), images=["spot.png"]))[0]
    target = keeper[0]
    materials = list(target.data.materials)
    original.filepath = str(PICTURES / "gone again.png")
    original.reload()
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj == target)
    bpy.context.view_layer.objects.active = target
    bpy.ops.angelo.decal_project_again()
    check("project_again_keeps_a_missing_picture_s_materials", list(target.data.materials) == materials
          and all(m is not None for m in materials))


def _texture_of(obj):
    return next(iter(_material_images(obj)), None)


def review_r3():
    """Review r3's classes, each on the result: a refused placement leaves every earlier decal drawing what it drew
    (a relief made again inside a refused call is undone); Project Decals Again keeps the materials of a decal whose
    rebuild is refused and of the others; Blender's byte buffers are never divided by alpha again; a duplicate
    renamed ahead of its original never takes its identity; re-adding a normal map whose data copy shares its path
    returns the picture."""
    from angelo_agent import decal_tool
    fresh_keep_images()
    plate = _plate("R3 plate", size=1.0)
    ramp = np.dstack([np.tile(np.linspace(0, 1, 16), (16, 1))] * 3 + [np.ones((16, 16))])
    _save("r3_relief.png", ramp, 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r3_relief.png"}])
    picture = bpy.data.images["r3_relief.png"]
    _place(plate, images=["r3_relief.png"], use="RELIEF", offset=[-0.25, -0.25])
    first = next(o for o in bpy.data.objects if o.angelo_decal.is_decal and o.angelo_decal.image == picture)
    before = _texture_of(first)
    flat = np.zeros((16, 16, 4), dtype=np.float32)
    flat[..., 3] = 1.0
    picture.pixels.foreach_set(flat.ravel())   # Changed in memory: the next placement makes its relief again.
    picture.update()
    try:   # A placement whose every copy misses: from below, onto the plate's upper side.
        decal_tool.run(plate, dict(_DEFAULTS(), images=["r3_relief.png"], use="RELIEF", towards=[0.0, 0.0, -1.0]))
        refused = False
    except decal_spec.Refused:
        refused = True
    check("a_refused_placement_keeps_earlier_decals_textures", refused and _texture_of(first) == before
          and before is not None and before.name in bpy.data.images, texture=getattr(_texture_of(first), "name", None))
    item = decal_images.own_item(picture, "RELIEF", "NONE")
    try:
        with decal_images.transaction():   # The relief made again (its users moved), then the call refused.
            remade = decal_images.texture_image(item)
            moved = _texture_of(first) == remade
            raise decal_spec.Refused("refused after the relief was made again")
    except decal_spec.Refused:
        pass
    check("a_refused_call_moves_textures_back", moved and _texture_of(first) == before
          and before.name in bpy.data.images)

    paint = bpy.data.materials.new("R3 Rust")
    _save("r3_sign.png", np.dstack([np.zeros((16, 16))] * 3 + [np.ones((16, 16))]), 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r3_sign.png"}])
    _place(plate, images=["r3_sign.png"], use="MASK", mask="NONE", material="R3 Rust", offset=[0.25, 0.25])
    decals = [o for o in bpy.data.objects if o.angelo_decal.is_decal and o.angelo_decal.host == plate]
    kept = {o.name: list(o.data.materials) for o in decals}
    paint.name = "R3 Rust renamed"   # The mask decal's named material is gone: its rebuild is refused.
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj in decals)
    bpy.context.view_layer.objects.active = decals[0]
    bpy.ops.angelo.decal_project_again()
    after = {o.name: list(o.data.materials) for o in decals}
    check("project_again_keeps_every_decals_materials_when_one_is_refused",
          all(after[n] and all(m is not None for m in after[n]) for n in after)
          and after[next(o.name for o in decals if o.angelo_decal.use == "MASK")]
          == kept[next(o.name for o in decals if o.angelo_decal.use == "MASK")], after=str(after))

    byte = bpy.data.images.new("r3 byte", 4, 4, alpha=True)
    byte.alpha_mode = 'PREMUL'
    data_float = bpy.data.images.new("r3 data", 4, 4, alpha=True, float_buffer=True)
    data_float.colorspace_settings.is_data = True
    straight = np.zeros((4, 4, 4), dtype=np.float32)
    straight[...] = (0.5, 0.5, 0.5, 0.5)
    check("byte_and_data_buffers_are_never_divided_again",
          not decal_images.premultiplied(byte) and not decal_images.premultiplied(data_float)
          and np.allclose(decal_images.as_scene(data_float, straight)[..., 0], 0.5))

    _save("r3_logo.png", ramp, 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r3_logo.png"}])
    original = bpy.data.images["r3_logo.png"]
    original.name = "Z Logo"
    key = original[decal_images.SOURCE]["id"]
    twin = original.copy()
    twin.name = "A Alternate"   # Sorts first: never the owner for that.
    check("a_duplicate_renamed_first_never_takes_the_identity", decal_images.by_key(key) == original
          and decal_images.mark(twin)["id"] != key and decal_images.mark(original)["id"] == key)

    normal = np.zeros((16, 16, 4), dtype=np.float32)
    normal[...] = (0.5, 0.5, 1.0, 1.0)
    _save("r3_normals.png", normal, 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r3_normals.png"}])
    _place(plate, images=["r3_normals.png"], use="NORMAL_MAP", mask="NONE", offset=[0.25, -0.25])
    copies = [i for i in bpy.data.images if i.get(decal_images.DERIVED, "").startswith("normals|")
              and decal_images.resolve(i.filepath) == decal_images.resolve(str(PICTURES / "r3_normals.png"))]
    again = decal_images.load([str(PICTURES / "r3_normals.png")])[0]
    check("re_adding_a_normal_map_beside_its_data_copy_returns_the_picture",
          bool(copies) and again == bpy.data.images["r3_normals.png"], copies=[i.name for i in copies])
