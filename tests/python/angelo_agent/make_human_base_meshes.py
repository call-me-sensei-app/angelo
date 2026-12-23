# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Make the Human Base Meshes Angelo bundles and mirrors, and their facts, from Blender's own asset bundle.

Blender publishes the Human Base Meshes (CC0, by the Blender community and the
Blender Studio) as one 49 MB file. Angelo ships 21 assets one file each in
``human_base_meshes/`` (every asset whose Multires carries at most one level),
so a script appends one head without reading the rest, and offers the four
heavy Multires assets (4 to 13 MB each, together 85 % of the bundle) as
on-demand downloads from Angelo's mirror (``OPTIONAL_MIRROR``, pinned by size
and SHA-256 in ``human_base_meshes.json``, fetched by ``base_mesh_downloads``).
``angelo_blender_api`` domain BASE_MESHES answers from
``human_base_meshes.json`` (``human_base_meshes.py``): each asset's objects,
sizes, topology, modifiers, a few landmarks and the face-set regions.

Each asset is moved so the bounding box of its meshes is centred on the origin
(the bundle lays them out side by side), keeping rotation and scale; nothing
else changes. The facts are read from the evaluated meshes in that place, so
they are what a script that appends the file finds.

Run in a stock background Blender with the official zip (checked against its
pinned SHA-256)::

    Blender -b --factory-startup --disable-autoexec --python make_human_base_meshes.py -- ZIP [--check] [--optional-out DIR] [--optional-only]

``--check`` compares the facts with the committed table and the committed
files' digests without writing (a Blender upgrade that reads them otherwise).
``--optional-out DIR`` writes the four on-demand ``.blend`` files (plus
``LICENSE.txt`` and ``SHA256SUMS`` for ``scripts/angelo/publish_base_meshes.py``)
into ``DIR`` and their 96 px preview PNGs into ``assets/base_mesh_thumbs/``.
``--optional-only`` leaves the 21 committed bundled ``.blend`` files and their
recorded digests untouched while updating the four on-demand entries.
"""

import hashlib
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

import bpy

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
TABLE = ADDON / "human_base_meshes.json"
FILES = ADDON / "human_base_meshes"
THUMBS = ADDON / "assets" / "base_mesh_thumbs"
THUMB_SIZE = 96
OPTIONAL_MIRROR = "https://downloads.angelo.studio/base-meshes/v1.4.1"
SOURCE = {
    "name": "Human Base Meshes: Asset Bundle",
    "version": "1.4.1",
    "url": "https://download.blender.org/demo/asset-bundles/human-base-meshes/human-base-meshes-bundle-v1.4.1.zip",
    "sha256": "811f43accbb31a88266d932f8f5563b2d13586fca0ba2693aad1f5fe582b3515",
    "bytes": 50643039,
    "license": "CC0-1.0",
    "authors": "the Blender community and the Blender Studio",
}
BLEND = "human-base-meshes-bundle-v1.4.1/human_base_meshes_bundle.blend"
MAX_MULTIRES_LEVELS = 1
# Face-set regions of the three head meshes that show on the surface, named from a front render of each head coloured
# by face set. Sets hidden inside (the lids behind the eyes, the mouth's inside) keep their place only.
# +X is the head's left: it faces -Y.
REGIONS = {
    "GEO-head_sculpting_realistic": {4: "ear R", 5: "ear L", 7: "jaw, mouth and chin", 8: "eye sockets", 9: "nose",
                                     10: "shoulders", 11: "cranium, face and neck", 12: "neck cut"},
    "GEO-head_animation_realistic": {3: "ear R", 4: "ear L", 9: "eye socket R", 10: "eye socket L", 11: "nose",
                                     24: "jaw, mouth and chin", 33: "cranium and face", 35: "neck and shoulders",
                                     36: "neck cut"},
    "GEO-head_stylized": {6: "neck", 27: "eye sockets", 28: "eyelids", 29: "ears", 44: "cranium and face", 45: "nose",
                          46: "jaw, mouth and cheeks", 359: "neck cut"},
}


# Misspellings in the bundle's asset names, corrected in the name people read ("name"); "datablock_name" keeps the
# upstream spelling, since appending looks the data-block up by it, and file names stay as built (1.0.5 review).
UPSTREAM_SPELLING = {"Primitve": "Primitive"}


def display_name(name):
    name = name.strip()
    for wrong, right in UPSTREAM_SPELLING.items():
        name = name.replace(wrong, right)
    return name


def _slug(name):
    slug = "".join(ch if ch.isalnum() else "_" for ch in name.strip().lower()).strip("_")
    while "__" in slug:
        slug = slug.replace("__", "_")
    return slug


def _r(values):
    return [round(float(v), 4) for v in values]


def _evaluated_points(obj, depsgraph):
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        matrix = obj.matrix_world
        return [matrix @ v.co for v in mesh.vertices]
    finally:
        evaluated.to_mesh_clear()


def _box(points):
    low = [min(p[i] for p in points) for i in range(3)]
    high = [max(p[i] for p in points) for i in range(3)]
    return low, high


def _multires_levels(obj):
    return max((m.total_levels for m in obj.modifiers if m.type == "MULTIRES"), default=0)


def _main_mesh(objects):
    meshes = [o for o in objects if o.type == "MESH"]
    return max(meshes, key=lambda o: len(o.data.vertices) * max(o.dimensions)) if meshes else None


def _role(obj, main):
    """main, an eye part (eyelid, iris, sclera, eye) with its side, or part. Whole name tokens only: a substring
    test named an eyelid an eye."""
    if obj is main:
        return "main"
    tokens = [token for token in re.split(r"[^a-z]+", obj.name.lower()) if token]
    side = {"l": "L", "r": "R"}.get(tokens[-1], "") if tokens else ""
    for known in ("eyelid", "iris", "sclera", "eye"):
        if known in tokens:
            return ("%s %s" % (known, side)).strip()
    return "part"


def _regions(obj):
    names = REGIONS.get(obj.name)
    attribute = obj.data.attributes.get(".sculpt_face_set")
    if attribute is None:
        return None
    by_set = {}
    matrix, vertices = obj.matrix_world, obj.data.vertices
    for polygon in obj.data.polygons:
        by_set.setdefault(attribute.data[polygon.index].value, []).extend(polygon.vertices)
    regions = []
    for face_set, indices in sorted(by_set.items()):
        low, high = _box([matrix @ vertices[i].co for i in set(indices)])
        region = {"face_set": face_set, "box_min": _r(low), "box_max": _r(high)}
        if names and face_set in names:
            region["name"] = names[face_set]
        regions.append(region)
    return regions


def _landmarks(kind, main_points, every_point, eyes):
    """The asset's highest point and eye centres; a head's nose tip (its most forward middle point) and neck cut."""
    low, high = _box(main_points)
    marks = {"top": _r(max(every_point, key=lambda p: p.z))}
    for side in ("L", "R"):
        if side in eyes:
            marks["eye_" + side] = _r(eyes[side])
    if kind == "head":
        width = high[0] - low[0]
        middle = [p for p in every_point if abs(p.x) <= 0.02 * width]   # A primitive head's nose is its own mesh.
        marks["nose_tip"] = _r(min(middle, key=lambda p: p.y))
        marks["neck_bottom_z"] = round(low[2], 4)
    return marks


def _refuse_builder_identity(data, file_name):
    """The release scan reads files as they ship and cannot see inside a compressed .blend: read it uncompressed here."""
    import getpass
    import socket
    names = {getpass.getuser(), socket.gethostname().split(".")[0], str(Path.home()), tempfile.gettempdir()}
    lowered = data.lower()
    for name in names:
        for encoded in (name.lower().encode(), name.lower().encode("utf-16-le")):
            if len(name) >= 4 and encoded in lowered:
                raise SystemExit("%s holds this machine's %r" % (file_name, name))
    for pattern in ("/users/", "/home/", "/var/folders/", ":\\users\\", ":/users/"):
        for encoded in (pattern.encode(), pattern.encode("utf-16-le")):
            if encoded in lowered:
                raise SystemExit("%s holds a home or temporary path (%r)" % (file_name, pattern))


def _kind(name):
    lowered = name.lower()
    for kind in ("head", "body", "skull", "skeleton", "eye", "hand", "foot", "jaw"):
        if lowered.startswith(kind):
            return kind
    return "other"


def _assets():
    found = [(c, list(c.all_objects)) for c in bpy.data.collections if c.asset_data]
    found += [(o, [o]) for o in bpy.data.objects if o.asset_data]
    return sorted(found, key=lambda item: item[0].name.strip().lower())


def _all_points(objects, depsgraph):
    return [p for o in objects if o.type == "MESH" for p in _evaluated_points(o, depsgraph)]


def _place(objects, depsgraph):
    """Centre the asset's bounding box (every mesh of it) on the origin by moving its root objects."""
    low, high = _box(_all_points(objects, depsgraph))
    offset = [-(low[i] + high[i]) / 2 for i in range(3)]
    for obj in objects:
        if obj.parent is None or obj.parent not in objects:
            obj.location = [obj.location[i] + offset[i] for i in range(3)]
    bpy.context.view_layer.update()


def _style(name):
    """Primitive first: "Body Female - Primitve (Realistic)" (the bundle's spelling) is a primitive body."""
    lowered = name.lower()
    if "primitive" in lowered or "primitve" in lowered:
        return "Primitive"
    return next((s for s in ("Realistic", "Stylized", "Planar", "Generic") if s.lower() in lowered), "other")


def _facts(idb, objects, depsgraph, file_name, data, catalog):
    main = _main_mesh(objects)
    main_points = _evaluated_points(main, depsgraph)
    every_point = _all_points(objects, depsgraph)
    low, high = _box(every_point)
    eyes, rows, parts = {}, [], 0
    for obj in sorted(objects, key=lambda o: (o is not main, o.name)):
        role = _role(obj, main)
        if role == "part":   # Primitive bodies and the skeleton have dozens: counted, not listed.
            parts += 1
            continue
        row = {"name": obj.name, "type": obj.type, "role": role}
        if obj.type == "MESH":
            points = _evaluated_points(obj, depsgraph)
            box_low, box_high = _box(points)
            row.update(vertices=len(obj.data.vertices), faces=len(obj.data.polygons),
                       evaluated_vertices=len(points), box_min=_r(box_low), box_max=_r(box_high),
                       modifiers=[{"type": m.type, **({"levels": m.total_levels} if m.type == "MULTIRES" else
                                                      {"levels": m.levels} if m.type == "SUBSURF" else {})}
                                  for m in obj.modifiers],
                       uv_maps=[uv.name for uv in obj.data.uv_layers])
            if obj.data.shape_keys:
                row["shape_keys"] = [key.name for key in obj.data.shape_keys.key_blocks]
            if role.split()[0] in ("eye", "sclera") and role[-1] in "LR":   # The eyeball, never a lid or iris.
                eyes[role[-1]] = [(box_low[i] + box_high[i]) / 2 for i in range(3)]
        if obj.parent is not None:
            row["parent"] = obj.parent.name
        rows.append(row)
    kind = _kind(idb.name)
    asset = {"name": display_name(idb.name), "kind": kind,
             "style": _style(idb.name), "catalog": catalog, "datablock": "COLLECTION" if isinstance(
                 idb, bpy.types.Collection) else "OBJECT", "datablock_name": idb.name,
             "file": file_name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
             "size": _r([high[i] - low[i] for i in range(3)]), "main": main.name,
             "objects": rows, "other_parts": parts,
             "total_vertices": sum(len(o.data.vertices) for o in objects if o.type == "MESH"), "landmarks": _landmarks(kind, main_points, every_point, eyes)}
    regions = _regions(main) if main.name in REGIONS else None
    if regions:
        asset["regions"] = regions
    return asset


def _encode_png_rgba(width, height, rgba_rows):
    """Encode an 8-bit RGBA, non-interlaced PNG (decoded by ``base_mesh_thumbs.decode_png``)."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + row for row in rgba_rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def _thumb_png(idb, size=THUMB_SIZE):
    """Extract ``idb.preview`` as a crisp ``size`` x ``size`` RGBA PNG with transparent background."""
    preview = getattr(idb, "preview", None)
    if preview is None:
        raise SystemExit("%s has no embedded asset preview" % idb.name)
    pw, ph = int(preview.image_size[0]), int(preview.image_size[1])
    if pw <= 0 or ph <= 0:
        raise SystemExit("%s preview has empty size (%dx%d)" % (idb.name, pw, ph))
    pixels = list(preview.image_pixels_float)
    sx, sy = pw / size, ph / size
    rows = []
    for oy in range(size):
        # PNG row 0 is the top; Blender preview row ph - 1 is the top.
        y0_top, y1_top = oy * sy, (oy + 1) * sy
        y_low = max(0, int(math.floor(ph - y1_top)))
        y_high = min(ph, int(math.ceil(ph - y0_top)))
        row = bytearray(size * 4)
        for ox in range(size):
            x0, x1 = ox * sx, (ox + 1) * sx
            x_low = max(0, int(math.floor(x0)))
            x_high = min(pw, int(math.ceil(x1)))
            ra = ga = ba = aa = weight_sum = 0.0
            for py in range(y_low, y_high):
                py_top0, py_top1 = ph - (py + 1), ph - py
                wy = min(y1_top, py_top1) - max(y0_top, py_top0)
                if wy <= 0.0:
                    continue
                base = py * pw
                for px in range(x_low, x_high):
                    wx = min(x1, px + 1) - max(x0, px)
                    if wx <= 0.0:
                        continue
                    w = wx * wy
                    idx = (base + px) * 4
                    a = max(0.0, min(1.0, pixels[idx + 3]))
                    ra += max(0.0, min(1.0, pixels[idx])) * a * w
                    ga += max(0.0, min(1.0, pixels[idx + 1])) * a * w
                    ba += max(0.0, min(1.0, pixels[idx + 2])) * a * w
                    aa += a * w
                    weight_sum += w
            if weight_sum > 0.0 and aa > 1e-6:
                r, g, b, a = ra / aa, ga / aa, ba / aa, aa / weight_sum
            else:
                r = g = b = a = 0.0
            off = ox * 4
            row[off] = max(0, min(255, int(round(r * 255.0))))
            row[off + 1] = max(0, min(255, int(round(g * 255.0))))
            row[off + 2] = max(0, min(255, int(round(b * 255.0))))
            row[off + 3] = max(0, min(255, int(round(a * 255.0))))
        rows.append(bytes(row))
    return _encode_png_rgba(size, size, rows)


def _parse_args(argv):
    zip_path = argv[0]
    rest = argv[1:]
    check = "--check" in rest
    optional_only = "--optional-only" in rest
    optional_out = None
    if "--optional-out" in rest:
        idx = rest.index("--optional-out")
        if idx + 1 >= len(rest):
            raise SystemExit("--optional-out requires a directory path")
        optional_out = Path(rest[idx + 1])
    return zip_path, check, optional_out, optional_only


def main(argv):
    zip_path, check, optional_out, optional_only = _parse_args(argv)
    digest = hashlib.sha256(Path(zip_path).read_bytes()).hexdigest()
    if digest != SOURCE["sha256"]:
        raise SystemExit("%s is not the pinned bundle (sha256 %s)" % (zip_path, digest))
    existing = json.loads(TABLE.read_text(encoding="utf-8")) if TABLE.is_file() else {}
    existing_by_file = {asset["file"]: asset for asset in existing.get("assets", ())}
    with tempfile.TemporaryDirectory() as work:
        with zipfile.ZipFile(zip_path) as archive:
            source_blend = archive.extract(BLEND, work)
        blend_digest = hashlib.sha256(Path(source_blend).read_bytes()).hexdigest()
        bpy.ops.wm.open_mainfile(filepath=source_blend, load_ui=False, use_scripts=False)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        out_bundled = Path(work) / "bundled"
        out_optional = Path(work) / "optional"
        out_thumbs = Path(work) / "thumbs"
        out_bundled.mkdir()
        out_optional.mkdir()
        out_thumbs.mkdir()
        table = {"source": dict(SOURCE, blend=BLEND, blend_sha256=blend_digest),
                 "blender_version": existing.get("blender_version", ".".join(str(part) for part in bpy.app.version))
                 if optional_only else ".".join(str(part) for part in bpy.app.version),
                 "selection": "bundled when Multires has at most %d level; heavier Multires assets downloaded on demand"
                              % MAX_MULTIRES_LEVELS,
                 "optional_mirror": OPTIONAL_MIRROR,
                 "placement": "each asset is centred on the origin (the box of all its meshes); +X is its left and it faces -Y",
                 "assets": [], "left_out": []}
        for idb, objects in _assets():
            levels = max((_multires_levels(o) for o in objects), default=0)
            optional = levels > MAX_MULTIRES_LEVELS
            file_name = _slug(idb.name) + ".blend"
            if any(asset["file"] == file_name for asset in table["assets"]):
                raise SystemExit("Two assets share the file name %s" % file_name)
            if optional_only and not optional:
                if file_name not in existing_by_file:
                    raise SystemExit("--optional-only requires %s to exist in %s" % (file_name, TABLE))
                table["assets"].append(existing_by_file[file_name])
                continue
            thumb_bytes = _thumb_png(idb) if optional else None
            _place(objects, depsgraph)
            depsgraph = bpy.context.evaluated_depsgraph_get()
            catalog = idb.asset_data.catalog_simple_name
            idb.asset_clear()   # An appended copy would otherwise mark the person's IDs as assets of no catalog.
            target_dir = out_optional if optional else out_bundled
            path = target_dir / file_name
            bpy.data.libraries.write(str(path), {idb}, path_remap="NONE", fake_user=False, compress=True)
            plain = target_dir / ("plain-" + file_name)
            bpy.data.libraries.write(str(plain), {idb}, path_remap="NONE", fake_user=False, compress=False)
            _refuse_builder_identity(plain.read_bytes(), file_name)
            plain.unlink()
            row = _facts(idb, objects, depsgraph, file_name, path.read_bytes(), catalog)
            if optional:
                row["download"] = {"url": "%s/%s" % (OPTIONAL_MIRROR, file_name), "multires_levels": levels}
                (out_thumbs / (Path(file_name).stem + ".png")).write_bytes(thumb_bytes)
            table["assets"].append(row)
        if check:
            committed = json.loads(TABLE.read_text(encoding="utf-8"))
            ok = _same_facts(committed, table)
            for asset in committed["assets"]:
                if asset.get("download"):
                    if optional_out is not None:
                        on_disk = optional_out / asset["file"]
                        if hashlib.sha256(on_disk.read_bytes()).hexdigest() != asset["sha256"]:
                            raise SystemExit("%s differs from its recorded digest" % on_disk)
                    continue
                on_disk = FILES / asset["file"]
                if hashlib.sha256(on_disk.read_bytes()).hexdigest() != asset["sha256"]:
                    raise SystemExit("%s differs from its recorded digest" % on_disk)
            if not ok:
                raise SystemExit("The facts differ from the committed table; regenerate it")
            print("human base meshes: table and files agree")
            return
        if not optional_only:
            FILES.mkdir(exist_ok=True)
            for old in FILES.glob("*.blend"):
                old.unlink()
            for asset in table["assets"]:
                if not asset.get("download"):
                    (FILES / asset["file"]).write_bytes((out_bundled / asset["file"]).read_bytes())
        if optional_out is not None:
            optional_out.mkdir(parents=True, exist_ok=True)
            sums = []
            for asset in table["assets"]:
                if asset.get("download"):
                    (optional_out / asset["file"]).write_bytes((out_optional / asset["file"]).read_bytes())
                    sums.append("%s  %s" % (asset["sha256"], asset["file"]))
            license_src = FILES / "LICENSE.txt"
            if license_src.is_file():
                license_dst = optional_out / "LICENSE.txt"
                shutil.copyfile(license_src, license_dst)
                sums.append("%s  LICENSE.txt" % hashlib.sha256(license_dst.read_bytes()).hexdigest())
            (optional_out / "SHA256SUMS").write_text("\n".join(sorted(sums)) + "\n", encoding="utf-8")
        THUMBS.mkdir(parents=True, exist_ok=True)
        for thumb in out_thumbs.glob("*.png"):
            (THUMBS / thumb.name).write_bytes(thumb.read_bytes())
        TABLE.write_text(json.dumps(table, indent=1, sort_keys=False) + "\n", encoding="utf-8")
        bundled = [a for a in table["assets"] if not a.get("download")]
        optional_rows = [a for a in table["assets"] if a.get("download")]
        print("wrote %d bundled (%d bytes) + %d optional (%d bytes)" % (
            len(bundled), sum(a["bytes"] for a in bundled),
            len(optional_rows), sum(a["bytes"] for a in optional_rows)))


def _same_facts(committed, made):
    """Facts compared without the files' bytes and digests (a .blend's bytes vary between writes)."""
    def strip(table):
        return [{k: v for k, v in asset.items() if k not in ("bytes", "sha256")} for asset in table["assets"]]
    same = all(committed.get(key) == made.get(key) for key in (
        "source", "blender_version", "selection", "optional_mirror", "placement", "left_out"))
    return same and strip(committed) == strip(made)


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
