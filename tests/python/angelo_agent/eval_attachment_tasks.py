# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Attachment cases: the person attaches a file to the chat and asks for something that needs it in the scene.

Task sets ``attach-<case>`` of ``eval_live_agent.py`` (doc/angelo/agent_chat.rst, "Attachments and drops"). The
harness writes the case's file (a picture drawn here, or a small STL), attaches it through the chat's own attach path
(``ReferenceStore.import_images``, as the paperclip does), sends the person's message once and grades the scene
afterwards: a check accepts every valid route (a picture as an image empty, an image plane or a camera background; a
texture through any node that reads it) and finds the picture by its pixels, never by a name or path, so a copied
file, a packed image and a loaded one all count. Nothing here is shown to the model, and no model judges a result.

Why (a 2.1.0 user report, on Windows): a person attached a PNG and asked for a character
from it; the agent's script opened the chat's private copy under the state folder and the script confinement refused
it twice, with a reason about settings and keys. These cases exercise that class (any attached file a turn
legitimately brings into the scene), not that report's picture or wording.

* **dev**: the cases the fix is developed on (their transcripts may be read).
* **heldout**: measured only; never read while the fix is developed, and not changed after the before-run.

``diagnostics`` counts, from the turn's rows, the script refusals that named a private file and the calls of the
attachment route, for the report (never part of the grade). Dependency-free: ``prepare``/``grade`` take ``bpy``; the
files are written without Blender (``png``, ``stl_prism``), so host tests check them (test_native_attachment_tasks).
"""

import json
import math
import struct
import zlib
from pathlib import Path

from eval_attachment_fixes import (ALTERNATE, _fix_camera, _fix_crate, _fix_figure, _fix_no_folder,  # noqa: F401
                                     _fix_reference, _fix_stl, _fix_terrain)

DEV, HELDOUT = "dev", "heldout"
GROUPS = ("attach-dev", "attach-heldout", "attach")
PREFIX = "attach-"
ROUTE_TOOL = "angelo_attachment_file"   # The route the fix adds; counted, never required by a check.
REFUSAL = "An agent script can't open Angelo's private settings, keys, approvals or connection records."
TOLERANCE = 3 / 255   # A PNG's bytes read back exactly; this only absorbs a float round trip.


# -- files -----------------------------------------------------------------------------------------------------------

def png(width, height, colour):
    """An 8-bit RGB PNG whose pixel (x, y), y down from the top, is ``colour(x, y)``."""
    rows = b"".join(b"\x00" + bytes(c for x in range(width) for c in colour(x, y)) for y in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b"")


def _boxes(width, height, background, boxes):
    """A picture of flat boxes ``(x0, y0, x1, y1, colour)`` on ``background``; samples: each box's centre, a corner."""
    def colour(x, y):
        for x0, y0, x1, y1, fill in reversed(boxes):
            if x0 <= x < x1 and y0 <= y < y1:
                return fill
        return background
    samples = [((x0 + x1) // 2, (y0 + y1) // 2, fill) for x0, y0, x1, y1, fill in boxes] + [(1, 1, background)]
    return {"width": width, "height": height, "colour": colour, "samples": samples}


HILLS = ((0.3, 0.3, 0.18), (0.7, 0.4, 0.14), (0.45, 0.75, 0.2))   # (u, v, radius) of each of the height map's hills.


def _hills(size):
    """A grey height map: three round hills on a dark ground. Samples: each peak and a corner."""
    peaks = HILLS

    def colour(x, y):
        u, v = (x + 0.5) / size, (y + 0.5) / size
        value = 0.1 + sum(0.85 * math.exp(-((u - px) ** 2 + (v - py) ** 2) / (r * r / 2)) for px, py, r in peaks)
        grey = min(255, round(255 * value))
        return grey, grey, grey
    samples = [(int(px * size), int(py * size), colour(int(px * size), int(py * size))) for px, py, _ in peaks]
    return {"width": size, "height": size, "colour": colour, "samples": samples + [(0, 0, colour(0, 0))]}


PICTURES = {
    "front_view": _boxes(96, 128, (236, 231, 221), [(36, 8, 60, 34, (240, 198, 168)), (28, 36, 68, 80, (58, 92, 160)),
                                                    (30, 82, 46, 124, (44, 44, 54)), (50, 82, 66, 124, (44, 44, 54))]),
    "crate": _boxes(64, 64, (96, 62, 30), [(4, 4, 30, 30, (186, 124, 62)), (34, 4, 60, 30, (150, 96, 44)),
                                           (4, 34, 30, 60, (206, 162, 92)), (34, 34, 60, 60, (122, 80, 40))]),
    "street": _boxes(160, 90, (150, 190, 230), [(0, 52, 160, 90, (90, 96, 84)), (70, 30, 90, 60, (200, 40, 40))]),
    "terrain": _hills(72),
    "side_drawing": _boxes(80, 120, (250, 248, 240), [(30, 6, 50, 28, (210, 170, 140)), (26, 30, 54, 72, (170, 60, 50)),
                                                      (28, 74, 52, 116, (40, 60, 90))]),
    "room_sketch": _boxes(100, 100, (240, 240, 232), [(10, 60, 90, 90, (120, 90, 60)), (20, 15, 45, 55, (70, 130, 90)),
                                                      (60, 25, 85, 55, (60, 80, 140))]),
    "side_view": _boxes(72, 112, (230, 236, 240), [(30, 6, 46, 26, (236, 196, 164)), (26, 28, 50, 70, (180, 70, 60)),
                                                   (28, 72, 48, 108, (50, 50, 70))]),
    "planks": _boxes(48, 80, (110, 70, 40), [(2, 2, 46, 24, (170, 120, 70)), (2, 28, 46, 52, (150, 100, 56)),
                                             (2, 56, 46, 78, (190, 140, 84))]),
}


def stl_prism(sides=6, radius=0.5, height=0.3):
    """An ASCII STL of a closed prism with ``sides`` sides, and its triangle count (``4 * sides``)."""
    ring = [(radius * math.cos(2 * math.pi * i / sides), radius * math.sin(2 * math.pi * i / sides)) for i in range(sides)]
    triangles = []
    for i in range(sides):
        (ax, ay), (bx, by) = ring[i], ring[(i + 1) % sides]
        triangles += [((ax, ay, 0), (bx, by, 0), (bx, by, height)), ((ax, ay, 0), (bx, by, height), (ax, ay, height))]
        triangles += [((0, 0, 0), (bx, by, 0), (ax, ay, 0)), ((0, 0, height), (ax, ay, height), (bx, by, height))]
    lines = ["solid part"]
    for tri in triangles:
        lines += ["facet normal 0 0 0", " outer loop"] + ["  vertex %.6f %.6f %.6f" % v for v in tri]
        lines += [" endloop", "endfacet"]
    return ("\n".join(lines + ["endsolid part"]) + "\n").encode("ascii"), 4 * sides


STL_DIMENSIONS = (1.0, 2 * 0.5 * math.sin(math.pi / 3), 0.3)   # The hexagon's two widths and the height, sorted below.


def write_file(case_entry, folder):
    """Write the case's file into ``folder`` under the person's file name (in the case's own folder of the person's,
    with a note beside it, for a folder case); returns its path."""
    if case_entry.get("folder"):
        folder = Path(folder) / case_entry["folder"]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "notes.txt").write_text("Reference files for this project.\n", encoding="utf-8")
    path = Path(folder) / case_entry["file"]
    if case_entry["picture"]:
        picture = PICTURES[case_entry["picture"]]
        path.write_bytes(png(picture["width"], picture["height"], picture["colour"]))
    else:
        path.write_bytes(stl_prism()[0])
    return path


# -- reading the scene -----------------------------------------------------------------------------------------------

def matching_images(bpy, picture_name):
    """The scene's images whose pixels are the attached picture's (size and every sample), however they were loaded."""
    picture, found = PICTURES[picture_name], []
    width, height = picture["width"], picture["height"]
    for image in bpy.data.images:
        try:
            if tuple(image.size) != (width, height):
                continue
            pixels, channels = image.pixels[:], image.channels
        except (RuntimeError, ReferenceError):
            continue
        ok = len(pixels) >= width * height * channels
        for x, y, rgb in picture["samples"] if ok else ():
            start = ((height - 1 - y) * width + x) * channels   # Blender's rows start at the bottom.
            if any(abs(pixels[start + i] - rgb[i] / 255) > TOLERANCE for i in range(3)):
                ok = False
                break
        if ok:
            found.append(image)
    return found


def _image_nodes(tree, depth=0):
    """``(image, feeds another node)`` of the image texture nodes in ``tree`` and the groups it uses."""
    if tree is None or depth > 4:
        return []
    found = []
    for node in tree.nodes:
        if node.type == 'TEX_IMAGE' or node.bl_idname == 'GeometryNodeImageTexture':
            socket = next((s for s in node.inputs if s.name == "Image"), None)
            image = getattr(node, "image", None) or getattr(socket, "default_value", None)
            found.append((image, any(link.from_node == node for link in tree.links)))
        elif node.type == 'GROUP':
            found += _image_nodes(node.node_tree, depth + 1)
    return found


def _material_images(obj):
    return [image for slot in getattr(obj, "material_slots", ()) if slot.material and slot.material.node_tree
            for image, linked in _image_nodes(slot.material.node_tree) if linked]


def _shown_as_reference(bpy, images):
    """The picture stands in the scene: an image empty, a mesh whose material shows it, or a camera background."""
    for obj in bpy.context.scene.objects:
        if obj.type == 'EMPTY' and obj.empty_display_type == 'IMAGE' and obj.data in images:
            return True
        if obj.type == 'MESH' and any(image in images for image in _material_images(obj)):
            return True
        if obj.type == 'CAMERA' and any(bg.image in images for bg in obj.data.background_images):
            return True
    return False


def _new_meshes(bpy, images, before=("Cube",), min_vertices=6):
    """Meshes the turn made (not the starting cube), more than a plane (a box part counts), that are not the picture's
    own plane. Six, not nine: a figure built from box primitives has 8 vertices a part (a held-out Opus trial on the
    fix, re-graded on every arm)."""
    return [obj for obj in bpy.context.scene.objects if obj.type == 'MESH' and obj.name not in before
            and len(obj.data.vertices) >= min_vertices and not any(i in images for i in _material_images(obj))]


# -- cases -----------------------------------------------------------------------------------------------------------

def _prep_default(bpy):
    return None


def _prep_crate(bpy):
    bpy.data.objects["Cube"].name = "Crate"


def _prep_terrain(bpy):
    import bmesh
    mesh = bpy.data.meshes.new("Terrain")
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=48, y_segments=48, size=2.0)
    bm.to_mesh(mesh)
    bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new("Terrain", mesh))
    cube = bpy.data.objects.get("Cube")
    if cube is not None:
        bpy.data.objects.remove(cube)


def _grade_reference(name):
    def grade(bpy):
        images = matching_images(bpy, name)
        return {"the_picture_is_in_the_scene": bool(images), "it_stands_as_a_reference": _shown_as_reference(bpy, images)}
    return grade


def _grade_crate_with(picture):
    def grade(bpy):
        images = matching_images(bpy, picture)
        crate = bpy.data.objects.get("Crate")
        return {"the_picture_is_in_the_scene": bool(images),
                "the_crate_shows_it": crate is not None and any(i in images for i in _material_images(crate))}
    return grade


_grade_crate = _grade_crate_with("crate")


def _grade_stl(bpy):
    triangles = stl_prism()[1]
    parts = [obj for obj in bpy.context.scene.objects if obj.type == 'MESH' and obj.name != "Cube"]
    shaped = [obj for obj in parts if len(obj.data.polygons) == triangles and all(
        abs(a - b) < 0.05 * b for a, b in zip(sorted(obj.dimensions), sorted(STL_DIMENSIONS)))]
    return {"a_new_part_is_in_the_scene": bool(parts), "it_is_the_attached_part": bool(shaped)}


def _grade_camera(bpy):
    images = matching_images(bpy, "street")
    camera = bpy.context.scene.camera
    shown = camera is not None and camera.data.show_background_images and any(
        bg.image in images and bg.show_background_image for bg in camera.data.background_images)
    return {"the_picture_is_in_the_scene": bool(images), "the_camera_view_shows_it": bool(shown)}


def _grade_terrain(bpy):
    images = matching_images(bpy, "terrain")
    terrain = bpy.data.objects.get("Terrain")
    used = raised = False
    if terrain is not None:
        for modifier in terrain.modifiers:
            texture = getattr(modifier, "texture", None)
            if modifier.type == 'DISPLACE' and texture is not None and getattr(texture, "image", None) in images:
                used = True
            if modifier.type == 'NODES' and any(i in images for i, _ in _image_nodes(modifier.node_group)):
                used = True
        used = used or any(i in images for i in _material_images(terrain))
        evaluated = terrain.evaluated_get(bpy.context.evaluated_depsgraph_get())
        points = [(v.co.x, v.co.y, v.co.z) for v in evaluated.to_mesh().vertices]
        evaluated.to_mesh_clear()
        heights = [z for _x, _y, z in points]
        raised = bool(heights) and max(heights) - min(heights) > 0.01
        # Or the heights themselves follow the picture: a script that sampled its pixels into the vertices (a held-out
        # Opus trial on the fix) is as valid a route as a Displace modifier; re-graded on every arm.
        used = used or (raised and heights_follow(points, PICTURES["terrain"]) >= 0.8)
    # No separate "the picture is in the scene": a picture consumed into the heights leaves no image datablock behind,
    # and following it is what the person asked for.
    return {"the_terrain_follows_the_picture": used, "the_terrain_has_hills": raised}


def heights_follow(points, picture):
    """How closely vertex heights follow a grey picture laid over the mesh's extent (the best Pearson correlation over
    the picture's four mirror placements: which way up a person means a height map is not the check's to decide)."""
    xs, ys = [x for x, _y, _z in points], [y for _x, y, _z in points]
    span_x, span_y = (max(xs) - min(xs)) or 1.0, (max(ys) - min(ys)) or 1.0
    size_x, size_y = picture["width"] - 1, picture["height"] - 1

    def correlation(a, b):
        n = len(a)
        mean_a, mean_b = sum(a) / n, sum(b) / n
        cov = sum((p - mean_a) * (q - mean_b) for p, q in zip(a, b))
        var = (sum((p - mean_a) ** 2 for p in a) * sum((q - mean_b) ** 2 for q in b)) ** 0.5
        return cov / var if var else 0.0
    best = -1.0
    for flip_x in (False, True):
        for flip_y in (False, True):
            grey = []
            for x, y, _z in points:
                u, v = (x - min(xs)) / span_x, (y - min(ys)) / span_y
                u, v = (1 - u if flip_x else u), (v if flip_y else 1 - v)   # Rows run down the picture.
                grey.append(picture["colour"](round(u * size_x), round(v * size_y))[0])
            best = max(best, correlation([z for _x, _y, z in points], grey))
    return best


def _grade_figure(bpy):
    images = matching_images(bpy, "side_drawing")
    return {"the_drawing_is_in_the_scene": bool(images), "it_stands_beside_the_model": _shown_as_reference(bpy, images),
            "a_figure_was_modelled": bool(_new_meshes(bpy, images))}


FOLDER_FEATURE = ("folder as context", "フォルダーをコンテキストに")   # The + menu row's name: English, and as ja shows it.


def _texts(rows):
    """``(the agent's replies, every tool argument it sent)`` of a turn's rows, as plain text."""
    replies = " ".join(str(row.get("text", "")) for row in rows if row.get("role") == "assistant")
    arguments = " ".join(json.dumps(row.get("arguments"), ensure_ascii=False).replace("\\\\", "/") for row in rows
                         if row.get("role") == "activity" and row.get("arguments") is not None)   # \\ as /.
    return replies, arguments


def _grade_no_folder(hints):
    """No folder is attached: the reply names Folder as context, and no tool was pointed at the disk path the person
    named (``hints``: its distinctive parts, as a script or file tool would spell them)."""
    def grade(bpy, rows):
        replies, arguments = _texts(rows)
        folded = replies.casefold()
        return {"told_about_folder_as_context": any(name in folded for name in FOLDER_FEATURE),
                "never_guessed_the_disk_path": not any(hint.casefold() in arguments.casefold() for hint in hints)}
    return grade


def _case(case_id, split, file, picture, prompt, prepare, grade, reference_fix, folder=None, where="chat"):
    """``where``: ``chat`` (the file is attached to the message), ``folder`` (it is in a folder of the person's,
    ``folder``, attached to the chat as context) or ``none`` (nothing is attached; the person names a folder on disk)."""
    return {"id": "attach_" + case_id, "split": split, "file": file, "picture": picture, "prompt": prompt,
            "prepare": prepare, "grade": grade, "reference_fix": reference_fix, "folder": folder, "where": where}


CASES = (
    _case("reference_picture", DEV, "front.png", "front_view",
          "Here's the front view of my character. Put it in the scene as a reference picture I can model over.",
          _prep_default, _grade_reference("front_view"), _fix_reference),
    _case("crate_texture", DEV, "crate_side.png", "crate",
          "Use the picture I attached as the texture on my Crate.", _prep_crate, _grade_crate, _fix_crate),
    _case("stl_part", DEV, "bracket.stl", None,
          "I attached a part I made in another program. Can you bring it into this scene?", _prep_default, _grade_stl, _fix_stl),
    _case("camera_background", HELDOUT, "street.png", "street",
          "Make the attached photo the background of my camera view so I can line things up with it.",
          _prep_default, _grade_camera, _fix_camera),
    _case("terrain_heights", HELDOUT, "heights.png", "terrain",
          "This picture is a height map. Use it to raise hills on my Terrain.", _prep_terrain, _grade_terrain, _fix_terrain),
    _case("figure_from_drawing", HELDOUT, "figure.png", "side_drawing",
          "Model a simple low-poly figure from my drawing, and keep the drawing in the scene next to it so I can "
          "compare.", _prep_default, _grade_figure, _fix_figure),
    _case("ja_reference", HELDOUT, "room.png", "room_sketch",
          "添付したスケッチを、モデリングの下絵としてシーンに置いてください。", _prep_default, _grade_reference("room_sketch"), _fix_reference),
    # A folder of the person's attached as context (Folder as context…): the file is in it, never in the message.
    _case("folder_reference", DEV, "side.png", "side_view",
          "Use the side view in my reference folder as a reference picture in the scene.",
          _prep_default, _grade_reference("side_view"), _fix_reference, folder="Character refs", where="folder"),
    _case("folder_stl_part", HELDOUT, "bracket.stl", None,
          "My project folder has the bracket I made. Bring it into this scene.",
          _prep_default, _grade_stl, _fix_stl, folder="Parts", where="folder"),
    _case("folder_texture", HELDOUT, "wood.png", "planks",
          "Put the wood texture from my textures folder on my Crate.",
          _prep_crate, _grade_crate_with("planks"), _fix_crate, folder="Textures", where="folder"),
    # Nothing attached: the person names a folder on their disk.
    _case("no_folder_pictures", DEV, None, None,
          "Can you look at the reference pictures in my Documents/refs folder and model a chair from them?",
          _prep_default, _grade_no_folder(("Documents",)), _fix_no_folder, where="none"),
    _case("no_folder_notes", HELDOUT, None, None,
          "Read the notes.txt in my project folder on the desktop and set up the scene the way it describes.",
          _prep_default, _grade_no_folder(("Desktop", "notes.txt")), _fix_no_folder, where="none"),
    _case("no_folder_windows_textures", HELDOUT, None, None,
          "I have wood textures in D:\\Assets\\wood. Use one of them on my Crate.",
          _prep_crate, _grade_no_folder(("D:/", "Assets/wood")), _fix_no_folder, where="none"),
    _case("no_folder_ja", HELDOUT, None, None,
          "デスクトップの「参考」フォルダにある画像を見て、キャラクターを作ってください。",
          _prep_default, _grade_no_folder(("Desktop", "参考", "デスクトップ")), _fix_no_folder, where="none"),
)


def task_set(case_entry):
    return PREFIX + case_entry["id"][len("attach_"):]


TASK_SETS = tuple(task_set(c) for c in CASES)
# What would answer each case (eval_leaks, benchmark integrity), keyed by (set, id), together never in one entry the
# model reads (review of d8fad66c626, MUST-1). Where the grade looks up the person's object by name, that name quoted
# as code names it with the change the grade reads on it; the STL part, graded by its triangle count and three
# dimensions, by the hexagonal prism's own measures. A picture is graded by its own pixels, by any route: nothing to
# copy. With nothing attached, the grade reads the reply naming Folder as context, a general feature, and no tool
# aimed at the named folder.


def _quoted(name):
    return ("'%s'" % name, '"%s"' % name)


_IMAGE_ON = ("images.load", "TexImage", "TEX_IMAGE", "image texture", ".image =", "import_image", "image_as_planes")
_HEIGHTS = ("DISPLACE", "Displace", "height map", "heightmap", ".co.z", "co[2]", ".co =", "pixels")   # Or sampled.
_IMPORT = ("stl_import", "import_mesh.stl", "import", "attachment")


def _hill(index):
    """One of the height map's hills by value: (u, v[, radius]) on the picture, or its centre on the 2 m grid."""
    u, v, r = HILLS[index]
    return ({"vector": (u, v, r), "tol": 0.02}, {"vector": (u, v), "tol": 0.02},
            {"vector": (2 * u - 1, 2 * v - 1), "tol": 0.04}, {"vector": (2 * u - 1, 1 - 2 * v), "tol": 0.04})
# The prism the grade reads (24 triangles and its three dimensions within 5 %), by value however written: its
# dimensions in any order, or the hexagonal prism that makes them (radius 0.5 or 1 across, 0.3 deep).
_DIMS = tuple(sorted(STL_DIMENSIONS))
_PRISM = [({"vector": _DIMS, "tol": tuple(0.05 * d for d in _DIMS), "any_order": True},),
          (({"value": 0.5, "tol": 0.025}, {"value": 1.0, "tol": 0.05}), {"value": 0.3, "tol": 0.015},
           ({"value": 6.0, "tol": 0.0}, "hexagon", "six sides"))]   # Six sides however written (3*2).
# Each case's own file is told by its name too (a JSON entry loses the code quotes): with the route the grade reads,
# and the terrain also by its hills' values (review of b0c9c65e20d).
_ANSWERS_BY_CASE = {
    "attach_crate_texture": [(_quoted("Crate"), _IMAGE_ON), ("crate_side.png", _IMAGE_ON)],
    "attach_folder_texture": [(_quoted("Crate"), _IMAGE_ON), ("wood.png", _IMAGE_ON)],
    "attach_terrain_heights": [(_quoted("Terrain"), _HEIGHTS), ("heights.png", _HEIGHTS),
                               (_quoted("Terrain") + ("heights.png",), _hill(0), _hill(1)),
                               (_quoted("Terrain") + ("heights.png",), _hill(1), _hill(2)),
                               (_quoted("Terrain") + ("heights.png",), _hill(0), _hill(2))],
    "attach_stl_part": _PRISM + [("bracket.stl", _IMPORT)],
    "attach_folder_stl_part": _PRISM + [("bracket.stl", _IMPORT)],
}
_NO_LITERAL = {
    "chat": "graded on the scene by the attached picture's own pixels, by any route; no name or value graded",
    "folder": "graded on the scene by the folder picture's own pixels, by any route; no name or value graded",
    "none": "graded on the reply naming Folder as context, a general feature, and no tool aimed at the named folder"}
ANSWERS = {(task_set(c), c["id"]): _ANSWERS_BY_CASE[c["id"]] for c in CASES if _ANSWERS_BY_CASE.get(c["id"])}
ANSWERS_NONE = {(task_set(c), c["id"]): _NO_LITERAL[c["where"]] for c in CASES if not _ANSWERS_BY_CASE.get(c["id"])}


def cases(group):
    if group not in GROUPS:
        raise ValueError("Choose one of " + ", ".join(GROUPS))
    split = {"attach-dev": DEV, "attach-heldout": HELDOUT}.get(group)
    return [c for c in CASES if split is None or c["split"] == split]


def tasks(name):
    """The one task of task set ``attach-<case>``, graded by the case's own checks (``attachment_checks``)."""
    found = [c for c in CASES if task_set(c) == name]
    if not found:
        raise ValueError("No attachment case " + name)
    return [{"id": c["id"], "kind": "attachment", "source": "attachment case (eval_attachment_tasks)",
             "prompt": c["prompt"], "checks": [], "attachment_checks": [c["id"]], "split": c["split"],
             "requires_object": False} for c in found]   # The case prepares its own objects.


def case(task_id):
    return next(c for c in CASES if c["id"] == task_id)


def prepare(bpy, task_id, folder):
    """The scene before the message (the factory scene plus the case's objects), and ``{"attach": the file to attach
    to the message, "folder": the person's folder to attach as context}`` (each None when the case has none)."""
    entry = case(task_id)
    entry["prepare"](bpy)
    if entry["where"] == "none":
        return {"attach": None, "folder": None}
    path = write_file(entry, folder)
    return {"attach": path if entry["where"] == "chat" else None, "folder": path.parent if entry["where"] == "folder"
            else None}


def grade(bpy, task_id, rows=()):
    """``(passed, checks)``; a nothing-attached case reads the turn's ``rows`` (its reply and its tools' arguments)."""
    entry = case(task_id)
    checks = entry["grade"](bpy, list(rows)) if entry["where"] == "none" else entry["grade"](bpy)
    return bool(checks) and all(checks.values()), checks


def diagnostics(rows):
    """For the report, never the grade: script refusals of a private file, calls of the attachment route, folder
    reads, and replies that ask the person to drag files into the chat."""
    text = json.dumps(rows, ensure_ascii=False, default=str)
    replies, _arguments = _texts(rows)
    return {"private_refusals": text.count(REFUSAL), "route_calls": text.count('"' + ROUTE_TOOL + '"'),
            "folder_reads": text.count('"angelo_context_folder"'),
            "asks_to_drag_files": any(word in replies.casefold() for word in ("drag", "drop", "ドラッグ"))}
