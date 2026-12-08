# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decals from a person's own pictures, in Blender (doc/angelo/decals.rst, "Your own pictures").

Run by ``run_native_suites.py --include test_blender_decal_pictures`` (BACKGROUND). Six pictures are drawn and saved
here as real files of three formats, none of them used while the feature was built: a crest with transparency (PNG),
dark marks on warm paper (JPEG), a bright ring on black (OpenEXR, linear float), a height field (PNG), a normal map
(PNG) and a noisy photograph (JPEG). Proves, measured on the result:

* ``angelo.decal_add_images`` adds them all at once, named as their files, each with the mask its pixels call for
  (transparency, dark parts, light parts, the whole picture) and the normal map recognised;
* ``angelo.decal_place`` with ``images``: one picture on a flat and a held-out curved host (a torus), copies of one,
  and a set of four in two rows at one pixel density with no overlap, every decal passing its checks and the hosts
  unchanged; a refusal makes nothing;
* materials: the mask in the shader (levels for paper), a relief's normal map made once and packed, a normal map
  stored as colour sampled through a data copy while the picture keeps its colour space;
* Cycles bake-down: paper and transparency leave the host's own colour, ink and the crest show, the relief and the
  normal map bend the baked normals only where they are;
* a renamed picture still draws its decals, a moved decal follows, a saved and reopened file keeps them;
* pictures added but not yet placed survive save and reopen with their choices; adding an image another material
  uses (a premultiplied OpenEXR) changes nothing of it; Remove Picture gives back only Angelo's own fake user;
* a drop of two pictures on a mesh places them as a set; the card's view of the pictures and their choices;
* recorded: adding the six, placing the set, making a 2,048-pixel relief.

No provider, account, network or GPU. Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import time
import traceback
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

assert bpy.app.background and "--factory-startup" in sys.argv
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
from angelo_agent import decal, decal_images, decal_props, decal_sources, decal_spec  # noqa: E402

if not hasattr(bpy.types.Object, "angelo_decal"):   # The add-on is not enabled in a factory-startup background run.
    from angelo_agent import decal_picture_ops, decal_tool
    decal_props.register()
    decal_tool.register()
    decal_picture_ops.register()

from decals_suite_support import check, fresh, host_state, mesh_object, report  # noqa: E402
from decal_pictures_suite_support import (PICTURES, _cancelled, _place, _plate, _save,  # noqa: E402
                                          fresh_keep_images)
import decal_pictures_suite_cases as cases  # noqa: E402  (the reviews' and the audit's cases)
import decal_pictures_suite_later as later  # noqa: E402  (reviews r4 and r5)
import decal_pictures_suite_r9 as r9  # noqa: E402  (review r9)

RNG = np.random.default_rng(20261201)


def draw_pictures():
    """Six pictures of different kinds, sizes and formats, saved as files."""
    PICTURES.mkdir(parents=True, exist_ok=True)
    y, x = np.mgrid[0:300, 0:420] / np.array([300.0, 420.0])[:, None, None]
    crest = np.zeros((300, 420, 4))
    angle = np.arctan2(y - 0.5, (x - 0.5) * 1.4)
    radius = np.hypot((x - 0.5) * 1.4, y - 0.5)
    star = radius < 0.22 + 0.12 * np.cos(5 * angle)
    crest[star] = (0.85, 0.1, 0.08, 1.0)
    _save("crest.png", crest, 'PNG')
    y, x = np.mgrid[0:180, 0:640] / np.array([180.0, 640.0])[:, None, None]
    paper = np.empty((180, 640, 4))
    paper[..., :3] = (0.93, 0.9, 0.82)
    paper[..., :3] += RNG.normal(0, 0.008, (180, 640, 1))
    paper[..., 3] = 1.0
    for k in range(5):   # Dark-blue blocks, like letters.
        paper[(y > 0.3) & (y < 0.7) & (x > 0.1 + k * 0.17) & (x < 0.2 + k * 0.17), :3] = (0.05, 0.07, 0.25)
    _save("stencil.jpg", paper, 'JPEG')
    y, x = np.mgrid[0:256, 0:256] / 256.0
    glow = np.zeros((256, 256, 4))
    glow[..., 3] = 1.0
    ring = np.abs(np.hypot(x - 0.5, y - 0.5) - 0.3) < 0.06
    glow[ring, :3] = (0.2, 3.0, 4.0)   # Linear, above 1: an OpenEXR's light.
    _save("glow.exr", glow, 'OPEN_EXR', float_buffer=True)
    y, x = np.mgrid[0:200, 0:300] / np.array([200.0, 300.0])[:, None, None]
    height = np.clip(1.0 - np.maximum(np.abs(x - 0.5) / 0.3, np.abs(y - 0.5) / 0.25) ** 6, 0, 1)
    height = np.where((np.abs(x - 0.5) < 0.3) & (np.abs(y - 0.5) < 0.25), np.minimum(height + 0.4, 1.0), 0.0)
    _save("emboss.png", np.dstack([height] * 3 + [np.ones_like(height)]), 'PNG')
    wave = np.sin(np.mgrid[0:128, 0:256][1] / 256.0 * np.pi * 8)
    slope = np.gradient(wave * 0.6, axis=1) * 40
    normal = np.dstack((-slope, np.zeros_like(slope), np.ones_like(slope)))
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    _save("tread_normal.png", np.dstack((normal * 0.5 + 0.5, np.ones(slope.shape))), 'PNG')
    photo = np.clip(RNG.random((120, 160, 4)) * 0.5 + np.linspace(0, 0.5, 160)[None, :, None], 0, 1)
    photo[..., 3] = 1.0
    _save("photo.jpg", photo, 'JPEG')


NAMES = ("crest.png", "stencil.jpg", "glow.exr", "emboss.png", "tread_normal.png", "photo.jpg")


def add_pictures():
    fresh()
    start = time.perf_counter()
    result = bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": n} for n in NAMES])
    report["observed"]["add_six_pictures_ms"] = round((time.perf_counter() - start) * 1000, 1)
    images = {name: bpy.data.images.get(name) for name in NAMES}
    check("pictures_added_named_as_their_files", result == {'FINISHED'} and all(images.values()),
          missing=[n for n, i in images.items() if i is None])
    marks = {name: dict(image[decal_images.SOURCE]) for name, image in images.items() if image is not None}
    expected = {"crest.png": "ALPHA", "stencil.jpg": "DARK", "glow.exr": "LUMINANCE", "photo.jpg": "NONE"}
    check("each_mask_from_the_picture", all(marks[n]["mask"] == m for n, m in expected.items()),
          masks={n: marks[n]["mask"] for n in marks})
    check("normal_map_recognised", marks["tread_normal.png"]["use"] == "NORMAL_MAP"
          and all(marks[n]["use"] == "COLOR" for n in expected))
    low, high = marks["stencil.jpg"]["levels"]
    check("paper_levels_measured", low < 0.2 and 0.6 < high < 0.9, levels=[low, high])
    check("listed_for_the_card", [i.name for i in decal_images.own_images()] == sorted(NAMES, key=str.lower))
    refused = bpy.ops.angelo.decal_add_images.poll() and _cancelled(
        lambda: bpy.ops.angelo.decal_add_images(filepath=str(OUT / "results.json")))
    check("a_file_that_is_not_a_picture_is_refused", refused)


def placing():
    plate = _plate("Panel", size=2.0)
    before = host_state(plate)
    result, made, checks = _place(plate, images=["crest.png"])
    check("one_picture_placed_and_checked", result == {'FINISHED'} and len(made) == 1
          and checks and all(c["passed"] for c in checks), failed=[c for c in checks if not c["passed"]])
    sticker = made[0]
    settings = sticker.angelo_decal
    check("decal_keeps_its_picture", settings.image == bpy.data.images["crest.png"] and settings.use == "COLOR"
          and settings.mask == "ALPHA")
    width, height = np.linalg.norm(np.array(sticker.matrix_world)[:3, :2], axis=0)
    diagonal = decal.surface(plate).diagonal
    check("size_from_pixels", abs(width / height - 420 / 300) < 1e-3
          and abs(max(width, height) - decal_sources.REFERENCE_SHARE * diagonal * 420 / 1024) < 1e-3,
          size=[float(width), float(height)], diagonal=float(diagonal))
    result, copies, checks = _place(plate, images=["glow.exr"], columns=3, offset=[0.0, -0.6])
    check("copies_of_one_picture", len(copies) == 3 and all(c["passed"] for c in checks))
    torus = mesh_object("Ring", lambda bm: _torus(bm), smooth=True)   # Held out: curved, open in the middle.
    result, ring, checks = _place(torus, images=["stencil.jpg"], towards=[0.3, -1.0, 0.4])
    check("on_a_held_out_curved_host", len(ring) == 1 and checks and all(c["passed"] for c in checks if
                                                                          "fully_on_surface" not in c["name"]),
          failed=[c for c in checks if not c["passed"]])
    nothing = _place(plate, images=["missing.png"])
    wrong = _place(plate, images=["emboss.png"], use="RELIEF", mask="DARK")
    check("refusals_make_nothing", "error" in nothing[0] and not nothing[1] and "error" in wrong[0] and not wrong[1],
          nothing=nothing[0], wrong=wrong[0])
    check("hosts_unchanged", host_state(plate) == before)


def _torus(bm):
    major, minor, u, v = 1.0, 0.3, 48, 16
    verts = []
    for i in range(u):
        a = 2 * np.pi * i / u
        for j in range(v):
            b = 2 * np.pi * j / v
            verts.append(((major + minor * np.cos(b)) * np.cos(a), (major + minor * np.cos(b)) * np.sin(a),
                          minor * np.sin(b)))
    made = [bm.verts.new(co) for co in verts]
    for i in range(u):
        for j in range(v):
            a, b = i * v + j, i * v + (j + 1) % v
            c, d = ((i + 1) % u) * v + (j + 1) % v, ((i + 1) % u) * v + j
            bm.faces.new((made[a], made[b], made[c], made[d]))
    bm.normal_update()   # Normals of the new faces first: recalc_face_normals reads them (test_native_suite_fixtures).
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)   # Outward, as any modelled torus.


def a_set():
    wall = _plate("Wall", size=3.0, colour=(0.5, 0.5, 0.5))
    start = time.perf_counter()
    order = ["crest.png", "stencil.jpg", "glow.exr", "photo.jpg"]
    result, made, checks = _place(wall, images=order, rows=2)
    report["observed"]["place_set_of_four_ms"] = round((time.perf_counter() - start) * 1000, 1)
    check("a_set_places_one_each", result == {'FINISHED'} and sorted(o.angelo_decal.image.name for o in made) ==
          sorted(order) and all(c["passed"] for c in checks), failed=[c for c in checks if not c["passed"]])
    made = sorted(made, key=lambda o: order.index(o.angelo_decal.image.name))   # Reading order, not name order.
    pixels = {"crest.png": 420, "stencil.jpg": 640, "glow.exr": 256, "photo.jpg": 160}
    widths = {o.angelo_decal.image.name: float(np.linalg.norm(np.array(o.matrix_world)[:3, 0])) for o in made}
    density = [pixels[n] / w for n, w in widths.items()]
    check("a_set_keeps_one_pixel_density", max(density) / min(density) - 1 < 1e-5, density=density)
    z = [float(np.array(o.matrix_world)[1, 3]) for o in made]   # Wall faces +Z: v is world Y.
    check("a_set_reads_in_rows_from_the_top", z[0] == z[1] and z[2] == z[3] and z[0] > z[2], rows=z)
    boxes = [(np.array(o.matrix_world)[0, 3], np.linalg.norm(np.array(o.matrix_world)[:3, 0])) for o in made]
    check("a_set_never_overlaps_in_a_row", all(abs(boxes[k][0] - boxes[k + 1][0]) > (boxes[k][1] + boxes[k + 1][1]) / 2
                                               for k in (0, 2)))


def materials():
    stencil = next(o for o in bpy.data.objects if o.angelo_decal.image and o.angelo_decal.image.name == "stencil.jpg")
    tree = stencil.data.materials[0].node_tree
    ranges = [n for n in tree.nodes if n.bl_idname == "ShaderNodeMapRange"]
    low, high = bpy.data.images["stencil.jpg"][decal_images.SOURCE]["levels"]
    check("dark_mask_maps_paper_clear", len(ranges) == 1 and abs(ranges[0].inputs["From Min"].default_value - high)
          < 1e-6 and abs(ranges[0].inputs["From Max"].default_value - low) < 1e-6)
    plate = bpy.data.objects["Panel"]
    start = time.perf_counter()
    _r, relief, checks = _place(plate, images=["emboss.png"], use="RELIEF", offset=[0.5, 0.5])
    report["observed"]["first_relief_ms"] = round((time.perf_counter() - start) * 1000, 1)
    emboss_id = bpy.data.images["emboss.png"][decal_images.SOURCE]["id"]
    derived = [i for i in bpy.data.images if i.get(decal_images.DERIVED, "").startswith("relief|" + emboss_id)]
    check("relief_normal_map_made_once_and_packed", len(relief) == 1 and len(derived) == 1
          and derived[0].packed_file is not None and derived[0].colorspace_settings.is_data
          and all(c["passed"] for c in checks))
    _place(plate, images=["emboss.png"], use="RELIEF", offset=[-0.5, 0.5])
    check("relief_shared", len([i for i in bpy.data.images if i.get(decal_images.DERIVED, "").startswith("relief|")])
          == 1)
    source = bpy.data.images["tread_normal.png"]
    space = source.colorspace_settings.name
    _r, tread, checks = _place(plate, images=["tread_normal.png"], offset=[0.5, -0.4])
    textures = [n.image for m in tread[0].data.materials for n in m.node_tree.nodes
                if n.bl_idname == "ShaderNodeTexImage" and n.image is not None]
    check("a_data_copy_is_never_a_picture_of_its_own", not any(
        i.name.startswith(decal_images.NORMALS_PREFIX) for i in decal_images.own_images()))
    check("normal_map_sampled_as_data", tread[0].angelo_decal.use == "NORMAL_MAP"
          and textures and all(t.colorspace_settings.is_data for t in textures)
          and source.colorspace_settings.name == space)
    big = np.dstack([RNG.random((2048, 2048))] * 3 + [np.ones((2048, 2048))]).astype(np.float32)
    start = time.perf_counter()
    decal_sources.relief_normals(big)   # numpy, once per picture
    report["observed"]["relief_normals_2048_ms"] = round((time.perf_counter() - start) * 1000, 1)


def baked():
    fresh_keep_images()
    from angelo_agent import decal_bake
    plate = _plate("Hull", size=1.0)
    _place(plate, images=["stencil.jpg"], size=[0.8, 0.225], offset=[0.0, 0.3])
    _place(plate, images=["crest.png"], size=[0.42, 0.3], offset=[-0.25, -0.2])
    _place(plate, images=["emboss.png"], use="RELIEF", size=[0.3, 0.2], offset=[0.25, -0.25])
    _place(plate, images=["glow.exr"], size=[0.2, 0.2], offset=[-0.3, 0.05])   # LUMINANCE, a linear float picture.
    facts = decal_bake.bake(bpy.context, plate, 512)
    base = np.array(bpy.data.images[facts["images"][0]].pixels[:]).reshape(512, 512, 4)
    normal = np.array(bpy.data.images[facts["images"][2]].pixels[:]).reshape(512, 512, 4)

    def at(u, v, image=base):
        return image[int(v * 512), int(u * 512)]
    host = at(0.95, 0.95)
    paper = at(0.5 - 0.4 + 0.02 * 0.8, 0.8)          # The stencil's paper margin, inside its box.
    ink = at(0.5 - 0.4 + 0.15 * 0.8, 0.8)            # Its first dark block.
    crest_centre, crest_corner = at(0.25, 0.3), at(0.25 - 0.19, 0.3 - 0.13)
    check("bake_paper_is_clear", np.abs(paper[:3] - host[:3]).max() < 0.06, paper=paper.tolist(), host=host.tolist())
    # The ink's own stored colour (0.05, 0.07, 0.25), as a JPEG keeps it; the host's blue is far from it.
    check("bake_ink_shows", np.abs(ink[:3] - (0.05, 0.07, 0.25)).max() < 0.07 and ink[2] < host[2] - 0.3,
          ink=ink.tolist())
    ring_u, ring_v = 0.2 + 0.3 * 0.2, 0.55   # On the glow's ring (radius 0.3 of its 0.2 m), and its dark middle.
    ring, middle = at(ring_u, ring_v), at(0.2, 0.55)
    check("bake_exr_light_parts_show_its_dark_is_clear", ring[1] > host[1] + 0.2
          and np.abs(middle[:3] - host[:3]).max() < 0.06, ring=ring.tolist(), middle=middle.tolist())
    check("bake_crest_shows_and_its_transparency_is_clear", crest_centre[0] > 0.5 and crest_centre[2] < 0.3
          and np.abs(crest_corner[:3] - host[:3]).max() < 0.06, centre=crest_centre.tolist(),
          corner=crest_corner.tolist())
    rim = normal[int(0.25 * 512) - 40:int(0.25 * 512) + 40, int(0.75 * 512) - 80:int(0.75 * 512) + 80, :2]
    flat = normal[int(0.8 * 512), int(0.9 * 512), :2]
    check("bake_relief_only_where_it_is", np.abs(rim - 0.5).max() > 0.05 and np.abs(flat - 0.5).max() < 0.02,
          rim=float(np.abs(rim - 0.5).max()), flat=flat.tolist())
    decal_bake.unbake(plate)


def renamed_moved_saved():
    plate = _plate("Door", size=1.5)
    _r, made, _c = _place(plate, images=["crest.png"])
    sticker = made[0]
    bpy.data.images["crest.png"].name = "family crest"
    sticker.matrix_world = Matrix.Translation((0.3, 0.1, 0.0)) @ sticker.matrix_world
    patch = decal.reproject(sticker)
    check("renamed_picture_still_draws", patch is not None and len(sticker.data.polygons) > 0
          and sticker.angelo_decal.image.name == "family crest")
    path = OUT / "pictures.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True)
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)
    reopened = [o for o in bpy.data.objects if o.angelo_decal.image is not None]
    image = bpy.data.images.get("family crest")
    check("saved_and_reopened", reopened and image is not None and image.get(decal_images.SOURCE) is not None
          and decal_images.item_of(reopened[0]) is not None)


def dropped_and_card():
    from angelo_agent import decal_picture_ops
    fresh_keep_images()
    plate = _plate("Crate", size=1.2)
    bpy.context.view_layer.update()
    decal_picture_ops.place_dropped(None, [str(PICTURES / "crest.png"), str(PICTURES / "photo.jpg")], plate,
                                    (0.1, 0.0, 0.0))   # No window in a background run: placed without a view.
    made = [o for o in bpy.data.objects if o.angelo_decal.is_decal]
    check("a_drop_places_a_set", len(made) == 2 and {o.angelo_decal.host for o in made} == {plate})
    pictures = decal_picture_ops.Pictures()
    listed = pictures.listed()
    emboss = next(item for item, _mask in listed if item.image == "emboss.png")
    after = pictures.choose(emboss.id, "RELIEF", "NONE")
    chosen = next(item for item, _mask in after if item.image == "emboss.png")
    check("card_choices_kept_on_the_picture", (chosen.use, chosen.mask) == ("RELIEF", "NONE")
          and decal_images.item_for(emboss.id).use == "RELIEF")


def kept_and_untouched():
    """Audit 2026-12-01 (#307): a picture added but never placed had no user and was gone after save and reopen; and
    adding an OpenEXR another material already used changed its alpha mode. Pictures added on purpose stay, with
    their choices; an image already in use is never changed; Remove Picture gives back only Angelo's fake user."""
    from angelo_agent import decal_picture_ops
    y, x = np.mgrid[0:64, 0:96] / np.array([64.0, 96.0])[:, None, None]
    shared = np.zeros((64, 96, 4))
    shared[..., 0], shared[..., 3] = 0.6, np.clip(x, 0, 1)   # Premultiplied-looking: colour within alpha.
    shared[..., 0] *= shared[..., 3]
    _save("shared.exr", shared, 'OPEN_EXR', float_buffer=True)
    keep = np.zeros((48, 48, 4))
    keep[12:36, 12:36] = (0.1, 0.7, 0.2, 1.0)
    _save("keep.png", keep, 'PNG')
    image = bpy.data.images.load(str(PICTURES / "shared.exr"))
    image.alpha_mode = 'PREMUL'
    image.use_fake_user = True                     # The person's own fake user.
    before = (image.alpha_mode, image.colorspace_settings.name, image.colorspace_settings.is_data)
    material = bpy.data.materials.new("Uses shared.exr")
    material.use_nodes = True
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "shared.exr"}, {"name": "keep.png"}])
    decal_images.choose(bpy.data.images["keep.png"], "MASK", "DARK")
    after = (image.alpha_mode, image.colorspace_settings.name, image.colorspace_settings.is_data)
    check("an_image_in_use_is_not_changed_by_adding_it", after == before and node.image == image
          and bpy.data.images.get("shared.exr") == image, before=before, after=after)
    path = OUT / "kept.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)
    keep_image, shared_image = bpy.data.images.get("keep.png"), bpy.data.images.get("shared.exr")
    listed = [i.name for i in decal_images.own_images()]
    check("pictures_added_but_unplaced_survive_save_and_reopen", keep_image is not None and shared_image is not None
          and {"keep.png", "shared.exr"} <= set(listed), listed=listed)
    check("their_choices_survive_too", keep_image is not None and decal_images.chosen(keep_image) == ("MASK", "DARK")
          and decal_images.own_item("keep.png").use == "MASK")
    check("an_image_in_use_is_still_unchanged_after_reopen", shared_image is not None
          and shared_image.alpha_mode == 'PREMUL')
    pictures = decal_picture_ops.Pictures()
    pictures.remove("image:" + keep_image[decal_images.SOURCE]["id"])
    pictures.remove("image:" + shared_image[decal_images.SOURCE]["id"])
    listed = [i.name for i in decal_images.own_images()]
    check("remove_takes_back_only_angelos_fake_user", "keep.png" not in listed and "shared.exr" not in listed
          and not keep_image.use_fake_user and shared_image.use_fake_user, listed=listed)


try:
    draw_pictures()
    add_pictures()
    placing()
    a_set()
    materials()
    baked()
    dropped_and_card()
    cases.refusals_leave_nothing()
    cases.missing_tiny_and_identity()
    cases.a_large_set_fits()
    renamed_moved_saved()
    kept_and_untouched()
    cases.review_r2()
    cases.review_r3()
    later.review_r4()
    later.review_r6()
    later.review_r7()
    later.review_r8()
    r9.review_r9()
    r9.review_r10()
    later.review_r5()   # Last: it opens a file.
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("DECAL PICTURES failed checks:", json.dumps(failed))
print("DECAL PICTURES observed:", json.dumps(report["observed"], default=str)[:6000])
assert report["success"], failed or report.get("error")
