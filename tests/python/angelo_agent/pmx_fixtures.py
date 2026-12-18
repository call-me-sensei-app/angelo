# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""PMX files for the Blender and GUI suites, written with the host test's writer (``test_native_pmx_format``), so no
suite depends on one downloaded model. No Blender here."""

import struct
import zlib

from test_native_pmx_format import BONE, MATERIAL, MORPH, RIGID, TEXTURE, VERTEX, Writer

CUBE_FACES = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
              (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
CORNERS = [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]
checks, observed = {}, {}
report = {"success": False, "checks": checks, "observed": observed}


def png(path, size=16, light=(230, 200, 170), dark=(120, 70, 60)):
    """A small checker PNG, written with the standard library."""
    rows = b"".join(b"\x00" + b"".join(bytes(light if (x // 4 + y // 4) % 2 else dark) for x in range(size))
                    for y in range(size))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    return path


def cube_file(folder, texture="missing/skin.png", name="cube.pmx"):
    """A closed cube (MMD units, Y up) with two materials, two bones (the second weighted to the top), a vertex morph
    lifting the top, a group morph of it, a bone morph, one rigid body and one joint."""
    w = Writer(encoding=1, sizes=(2, 1, 1, 2, 1, 1), uvs=0)
    w.header()
    w.raw("i", 8)
    for x, y, z in CORNERS:
        w.raw("8f", x, y + 1, z, x, y, z, (x + 1) / 2, (y + 1) / 2)
        if y > 0:
            w.raw("B", 1); w.index(BONE, 0); w.index(BONE, 1); w.raw("f", 0.25)
        else:
            w.raw("B", 0); w.index(BONE, 0)
        w.raw("f", 1.0)
    w.raw("i", 36)
    for face in CUBE_FACES:
        for corner in face:
            w.index(VERTEX, corner)
    w.raw("i", 1)
    w.text(texture)
    w.raw("i", 2)
    for material, faces, slot in (("Skin", 6, 0), ("Cloth", 6, -1)):   # Not name or texture: those are the file's.
        w.text(material); w.text(material + " EN")
        w.raw("4f", 0.9, 0.7, 0.6, 1.0); w.raw("3f", 0, 0, 0); w.raw("f", 5); w.raw("3f", 0.4, 0.4, 0.4)
        w.raw("B", 0x01 | 0x10); w.raw("4f", 0, 0, 0, 1); w.raw("f", 1)
        w.index(TEXTURE, slot); w.index(TEXTURE, -1); w.raw("B", 0); w.raw("B", 1); w.raw("B", 2)
        w.text("")
        w.raw("i", faces * 3)
    w.raw("i", 2)
    w.text("Centre"); w.text("center"); w.raw("3f", 0, 0, 0); w.index(BONE, -1); w.raw("i", 0)
    w.raw("H", 0x0001 | 0x0002 | 0x0008 | 0x0010); w.index(BONE, 1)
    w.text("Top"); w.text("top"); w.raw("3f", 0, 2, 0); w.index(BONE, 0); w.raw("i", 0)
    w.raw("H", 0x0002 | 0x0008 | 0x0010); w.raw("3f", 0, 0.5, 0)
    w.raw("i", 3)
    w.text("lift"); w.text("lift"); w.raw("BB", 4, 1); w.raw("i", 4)
    for corner in (2, 3, 6, 7):
        w.index(VERTEX, corner); w.raw("3f", 0, 0.5, 0)
    w.text("lift half"); w.text("lift half"); w.raw("BB", 4, 0); w.raw("i", 1)
    w.index(MORPH, 0); w.raw("f", 0.5)
    w.text("nod"); w.text("nod"); w.raw("BB", 4, 2); w.raw("i", 1)
    w.index(BONE, 1); w.raw("3f", 0, 0, 0); w.raw("4f", 0, 0, 0, 1)
    w.raw("i", 0)
    w.raw("i", 1)
    w.text("Body"); w.text("Body"); w.index(BONE, 0); w.raw("B", 0); w.raw("H", 0xFFFF); w.raw("B", 1)
    w.raw("3f", 1, 1, 1); w.raw("3f", 0, 1, 0); w.raw("3f", 0, 0, 0); w.raw("5f", 1, 0.5, 0.5, 0, 0.5); w.raw("B", 0)
    w.raw("i", 1)
    w.text("J"); w.text("J"); w.raw("B", 0); w.index(RIGID, 0); w.index(RIGID, -1)
    for _ in range(8):
        w.raw("3f", 0, 0, 0)
    path = folder / name
    path.write_bytes(bytes(w.out))
    return path


# Held-out synthetic characters (coordinator 2026-11-15: until real models are approved, only files written here).
# Four unlike figures: they differ in encoding, index widths, version, weights, morphs, physics, texture paths and
# edge cases, and none was used to develop the importer. ``character`` writes one; ``expected`` says what any
# correct import of it must have, derived from the spec, never from an import.
QUADS = ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))   # CUBE_FACES' winding.
SIGNS = ((-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1))


def _box(centre, size, steps):
    """Vertices (position, normal, uv) and triangles of a box in MMD axes, each face split steps x steps."""
    corners = [tuple(c + s * d / 2 for c, s, d in zip(centre, sign, size)) for sign in SIGNS]
    vertices, triangles = [], []
    for a, b, c, d in QUADS:
        pa, pb, pc, pd = corners[a], corners[b], corners[c], corners[d]
        mid = [sum(p[i] for p in (pa, pb, pc, pd)) / 4 for i in range(3)]
        normal = [m - k for m, k in zip(mid, centre)]
        length = sum(n * n for n in normal) ** 0.5 or 1.0
        normal = [n / length for n in normal]
        base = len(vertices)
        for j in range(steps + 1):
            for i in range(steps + 1):
                u, v = i / steps, j / steps
                point = [(1 - u) * (1 - v) * pa[k] + u * (1 - v) * pb[k] + u * v * pc[k] + (1 - u) * v * pd[k]
                         for k in range(3)]
                vertices.append((point, normal, (u, v)))
        for j in range(steps):
            for i in range(steps):
                p00 = base + j * (steps + 1) + i
                p10, p01 = p00 + 1, p00 + steps + 1
                p11 = p01 + 1
                triangles += [(p00, p10, p11), (p00, p11, p01)]
    return vertices, triangles


def character(spec, folder):
    """Write ``spec``'s model (and the texture files it says exist) into ``folder``; returns the .pmx path."""
    w = Writer(encoding=spec["encoding"], sizes=spec["sizes"], uvs=spec["extra_uvs"], version=spec["version"])
    w.header()
    bones = spec["bones"]
    parts = sorted(enumerate(spec["parts"]), key=lambda item: (item[1]["material"], item[0]))
    vertices, faces, per_material = [], [], [0] * len(spec["materials"])
    for _index, part in parts:
        vs, ts = _box(part["centre"], part["size"], part.get("steps", 1))
        base = len(vertices)
        vertices += [(p, n, uv, part["bone"], part["centre"]) for p, n, uv in vs]
        faces += [tuple(base + k for k in t) for t in ts]
        per_material[part["material"]] += 3 * len(ts)
    w.raw("i", len(vertices))
    for position, normal, uv, bone, centre in vertices:
        w.raw("8f", *position, *normal, *uv)
        for _ in range(spec["extra_uvs"]):
            w.raw("4f", uv[0], uv[1], 0, 0)
        parent = bones[bone]["parent"] if bones[bone]["parent"] >= 0 else bone
        share = min(1.0, max(0.0, (position[1] - centre[1]) + 0.5))
        kind = spec["weights"]
        if kind == "BDEF1":
            w.raw("B", 0); w.index(BONE, bone)
        elif kind == "BDEF2":
            w.raw("B", 1); w.index(BONE, bone); w.index(BONE, parent); w.raw("f", share)
        elif kind == "BDEF4":
            w.raw("B", 2)
            for b in (bone, parent, 0, bone):
                w.index(BONE, b)
            w.raw("4f", 0.5, 0.3, 0.2, 0.0)
        else:   # SDEF
            w.raw("B", 3); w.index(BONE, bone); w.index(BONE, parent); w.raw("f", share)
            w.raw("3f", *centre); w.raw("3f", *bones[bone]["position"]); w.raw("3f", *bones[parent]["position"])
        w.raw("f", 1.0)
    w.raw("i", 3 * len(faces))
    for face in faces:
        for corner in face:
            w.index(VERTEX, corner)
    w.raw("i", len(spec["textures"]))
    for path in spec["textures"]:
        w.text(path)
    w.raw("i", len(spec["materials"]))
    for material, count in zip(spec["materials"], per_material):
        w.text(material["name"]); w.text(material["name"] + " EN")
        w.raw("4f", *material["colour"], material.get("alpha", 1.0)); w.raw("3f", 0.2, 0.2, 0.2); w.raw("f", 10)
        w.raw("3f", 0.4, 0.4, 0.4); w.raw("B", 0x01 | 0x10); w.raw("4f", 0, 0, 0, 1); w.raw("f", 1)
        w.index(TEXTURE, material.get("texture", -1)); w.index(TEXTURE, -1); w.raw("B", 0)
        w.raw("B", 1); w.raw("B", 0)   # A shared toon.
        w.text("")
        w.raw("i", count)
    w.raw("i", len(bones))
    for index, bone in enumerate(bones):
        w.text(bone["name"]); w.text(bone["name"] + " EN"); w.raw("3f", *bone["position"])
        w.index(BONE, bone["parent"]); w.raw("i", 0)
        ik = bone.get("ik")
        w.raw("H", 0x0002 | 0x0008 | 0x0010 | (0x0004 if ik else 0) | (0x0020 if ik else 0))
        w.raw("3f", *bone.get("tail", (0, 0.5, 0)))
        if ik:
            target, links = ik
            w.index(BONE, target); w.raw("i", 40); w.raw("f", 0.5); w.raw("i", len(links))
            for link in links:
                w.index(BONE, link); w.raw("B", 1); w.raw("3f", -3.14, 0, 0); w.raw("3f", 0, 0, 0)
    morphs = spec["morphs"]
    w.raw("i", len(morphs))
    for morph in morphs:
        w.text(morph["name"]); w.text(morph["name"] + " EN"); w.raw("BB", 4, morph["kind"])
        offsets = morph["offsets"]
        w.raw("i", len(offsets))
        for offset in offsets:
            if morph["kind"] == 1:
                w.index(VERTEX, offset[0]); w.raw("3f", *offset[1])
            elif morph["kind"] in (0, 9):
                w.index(MORPH, offset[0]); w.raw("f", offset[1])
            elif morph["kind"] == 2:
                w.index(BONE, offset[0]); w.raw("3f", *offset[1]); w.raw("4f", 0, 0, 0, 1)
            elif morph["kind"] in (3, 4, 5, 6, 7):
                w.index(VERTEX, offset[0]); w.raw("4f", *offset[1])
            elif morph["kind"] == 8:
                w.index(MATERIAL, offset[0]); w.raw("B", 1)
                w.raw("4f", 1, 1, 1, 1); w.raw("3f", 0, 0, 0); w.raw("f", 0); w.raw("3f", 0, 0, 0)
                w.raw("4f", 0, 0, 0, 0); w.raw("f", 0); w.raw("4f", 1, 1, 1, 1); w.raw("4f", 1, 1, 1, 1)
                w.raw("4f", 1, 1, 1, 1)
            else:   # 10: impulse.
                w.index(RIGID, offset[0]); w.raw("B", 0); w.raw("3f", 0, 1, 0); w.raw("3f", 0, 0, 0)
    w.raw("i", 1)
    w.text("Root"); w.text("Root"); w.raw("B", 1); w.raw("i", 1); w.raw("B", 0); w.index(BONE, 0)
    bodies = spec.get("rigid_bodies", 0)
    w.raw("i", bodies)
    for index in range(bodies):
        w.text("Body %d" % index); w.text("Body %d" % index); w.index(BONE, min(index, len(bones) - 1))
        w.raw("B", 1); w.raw("H", 0xFFFF); w.raw("B", index % 3); w.raw("3f", 0.5, 1, 0.5)
        w.raw("3f", 0, 10 - index, 0); w.raw("3f", 0, 0, 0); w.raw("5f", 1, 0.5, 0.5, 0, 0.5); w.raw("B", 1)
    joints = spec.get("joints", 0)
    w.raw("i", joints)
    for index in range(joints):
        w.text("Joint %d" % index); w.text("Joint %d" % index); w.raw("B", 0)
        w.index(RIGID, index); w.index(RIGID, index + 1)
        for _ in range(8):
            w.raw("3f", 0, 0, 0)
    if spec["version"] >= 2.1:
        w.raw("i", spec.get("soft_bodies", 0))
        w.out += bytes(range(64)) * spec.get("soft_bodies", 0)   # Their records: counted, never read.
    folder.mkdir(parents=True, exist_ok=True)
    for path in spec.get("on_disk", ()):
        png(folder / path)
    target = folder / (spec["file"])
    target.write_bytes(bytes(w.out))
    return target


def expected(spec):
    """What any correct import of ``spec`` has, from the spec alone."""
    vertices = faces = 0
    for part in spec["parts"]:
        steps = part.get("steps", 1)
        vertices += 6 * (steps + 1) ** 2
        faces += 12 * steps * steps
    kinds = [m["kind"] for m in spec["morphs"]]
    shape_keys = kinds.count(1) + sum(1 for m in spec["morphs"] if m["kind"] == 0 and m.get("reaches_vertex", True))
    not_carried = {}
    for kind, key in ((2, "bone_morphs"), (3, "uv_morphs"), (4, "uv_morphs"), (8, "material_morphs"),
                      (9, "flip_morphs"), (10, "impulse_morphs")):
        if kinds.count(kind):
            not_carried[key] = not_carried.get(key, 0) + kinds.count(kind)
    for key in ("rigid_bodies", "joints", "soft_bodies"):
        if spec.get(key):
            not_carried[key] = spec[key]
    if any(b.get("ik") for b in spec["bones"]):   # Every IK link written here has angle limits.
        not_carried["ik_limits"] = sum(1 for b in spec["bones"] if b.get("ik"))
    empty = sum(1 for m in spec["morphs"] if m["kind"] == 0 and not m.get("reaches_vertex", True))
    if empty:
        not_carried["empty_group_morphs"] = empty
    if spec["weights"] == "SDEF":
        not_carried["sdef_qdef_vertices"] = vertices
    if spec["extra_uvs"]:
        not_carried["extra_uvs"] = spec["extra_uvs"]
    found = {path.replace("\\", "/").lower() for path in spec.get("on_disk", ())}
    used = {m["texture"] for m in spec["materials"] if m.get("texture", -1) >= 0}
    missing = sorted(spec["textures"][i] for i in used
                     if spec["textures"][i].replace("\\", "/").lower().lstrip("./") not in found)
    return {"vertices": vertices, "faces": faces, "materials": len(spec["materials"]), "bones": len(spec["bones"]),
            "ik": sum(1 for b in spec["bones"] if b.get("ik")), "shape_keys": shape_keys, "not_carried": not_carried,
            "missing_textures": missing, "height": spec["height"]}


def _figure(height, head, legs=2, arms=2, quadruped=False):
    """Bones and parts of a simple figure in MMD units (Y up), its feet on the ground: torso, head, limbs."""
    hip = height * (0.35 if quadruped else 0.5)
    bones = [{"name": "Root", "position": (0, 0, 0), "parent": -1},
             {"name": "Hips", "position": (0, hip, 0), "parent": 0},
             {"name": "Head", "position": (0, height - head, 0 if not quadruped else -hip), "parent": 1}]
    parts = [{"bone": 1, "centre": (0, hip + (height - head - hip) / 2, -hip / 2 if quadruped else 0),
              "size": (height * 0.25, max(height - head - hip, 0.5), height * (0.6 if quadruped else 0.15)),
              "material": 0},
             {"bone": 2, "centre": (0, height - head / 2, -hip if quadruped else 0), "size": (head, head, head),
              "material": 1}]
    feet = [(-1, 1), (1, 1), (-1, -1), (1, -1)][:4 if quadruped else legs]
    for index, (side, front) in enumerate(feet):
        bones.append({"name": "Leg %d" % index, "position": (side * height * 0.08, hip, front * hip * 0.4 if quadruped else 0),
                      "parent": 1})
        parts.append({"bone": len(bones) - 1, "centre": (side * height * 0.08, hip / 2, front * hip * 0.4 if quadruped else 0),
                      "size": (height * 0.07, hip, height * 0.07), "material": 2})
    if not quadruped:
        for index, side in enumerate((-1, 1)[:arms]):
            bones.append({"name": "Arm %d" % index, "position": (side * height * 0.14, height - head - 0.3, 0),
                          "parent": 1})
            parts.append({"bone": len(bones) - 1, "centre": (side * height * 0.2, height - head - height * 0.15, 0),
                          "size": (height * 0.06, height * 0.3, height * 0.06), "material": 2})
    return bones, parts


def held_out():
    """The four held-out characters."""
    specs = []
    # A chibi: UTF-16, Japanese names, the smallest index widths that fit, BDEF1, no physics, textures found with
    # Windows separators.
    bones, parts = _figure(12.0, 6.0)
    for bone, name in zip(bones, ("全ての親", "下半身", "頭", "左足", "右足", "左腕", "右腕")):
        bone["name"] = name
    specs.append({"file": "chibi.pmx", "encoding": 0, "sizes": (2, 1, 1, 1, 1, 1), "extra_uvs": 0, "version": 2.0,
                  "weights": "BDEF1", "bones": bones, "parts": parts, "height": 12.0,
                  "textures": ["tex\\肌.png", "tex\\顔.png"], "on_disk": ["tex/肌.png", "tex/顔.png"],
                  "materials": [{"name": "体", "colour": (1, 0.9, 0.8), "texture": 0},
                                {"name": "顔", "colour": (1, 0.95, 0.9), "texture": 1},
                                {"name": "手足", "colour": (1, 0.9, 0.8), "texture": 0}],
                  "morphs": [{"name": "まばたき", "kind": 1, "offsets": [(v, (0, -0.2, 0)) for v in range(24, 40)]}]})
    # A tall figure in a skirt: UTF-8, 4-byte indices, PMX 2.1, BDEF2, two extra UV sets, rigid bodies and joints
    # down the skirt, nested group morphs, bone, UV, material, flip and impulse morphs, soft bodies.
    bones, parts = _figure(20.0, 2.5)
    bones += [{"name": "Skirt %d" % i, "position": (0, 10 - i, 1.5), "parent": 1 if i == 0 else len(bones) + i - 1}
              for i in range(3)]
    parts += [{"bone": len(bones) - 3 + i, "centre": (0, 9.5 - i, 0), "size": (5 + i, 1, 3 + i), "material": 3 + i,
               "steps": 2} for i in range(3)]
    specs.append({"file": "tall skirt.pmx", "encoding": 1, "sizes": (4, 4, 4, 4, 4, 4), "extra_uvs": 2, "version": 2.1,
                  "weights": "BDEF2", "bones": bones, "parts": parts, "height": 20.0,
                  "textures": ["skin.png", "cloth/skirt.png"], "on_disk": ["skin.png", "cloth/skirt.png"],
                  "materials": [{"name": "Body", "colour": (1, 0.85, 0.75), "texture": 0},
                                {"name": "Face", "colour": (1, 0.9, 0.8), "texture": 0},
                                {"name": "Limbs", "colour": (1, 0.85, 0.75)},
                                {"name": "Skirt", "colour": (0.2, 0.3, 0.8), "texture": 1, "alpha": 0.95},
                                {"name": "Skirt", "colour": (0.2, 0.3, 0.8), "texture": 1},   # A duplicate name.
                                {"name": "Lace", "colour": (1, 1, 1), "alpha": 0.5}],
                  "morphs": [{"name": "smile", "kind": 1, "offsets": [(v, (0, 0.1, 0)) for v in range(24, 48)]},
                             {"name": "frown", "kind": 1, "offsets": [(v, (0, -0.1, 0)) for v in range(24, 48)]},
                             {"name": "mood", "kind": 0, "offsets": [(0, 0.5), (1, 0.5)]},
                             {"name": "mood twice", "kind": 0, "offsets": [(2, 1.0)]},
                             {"name": "nod", "kind": 2, "offsets": [(2, (0, 0, 0.2))]},
                             {"name": "scroll", "kind": 3, "offsets": [(0, (0.1, 0, 0, 0))]},
                             {"name": "extra scroll", "kind": 4, "offsets": [(0, (0.1, 0, 0, 0))]},
                             {"name": "blush", "kind": 8, "offsets": [(1, None)]},
                             {"name": "flip", "kind": 9, "offsets": [(0, 1.0)]},
                             {"name": "push", "kind": 10, "offsets": [(0, None)]}],
                  "rigid_bodies": 4, "joints": 3, "soft_bodies": 2})
    # A four-legged creature: UTF-16, 2-byte indices, SDEF, leg IK, texture paths in another letter case and with
    # backslashes, one texture missing, a zero-length bone, an empty group morph and a vertex morph past the end.
    bones, parts = _figure(10.0, 3.0, quadruped=True)
    bones += [{"name": "Leg IK %d" % i, "position": (0, 0, 0), "parent": 0, "ik": (3 + i, [3 + i])} for i in range(4)]
    bones.append({"name": "Tail tip", "position": (0, 4, 5), "parent": 1, "tail": (0, 0, 0)})   # Zero length.
    parts.append({"bone": len(bones) - 1, "centre": (0, 4, 4), "size": (0.5, 0.5, 2), "material": 1})
    specs.append({"file": "Creature.PMX", "encoding": 0, "sizes": (2, 2, 2, 2, 2, 2), "extra_uvs": 0, "version": 2.0,
                  "weights": "SDEF", "bones": bones, "parts": parts, "height": 10.0,
                  "textures": ["Tex\\FUR.PNG", "tex\\eyes.png", "tex\\gone.png"],
                  "on_disk": ["tex/fur.png", "tex/Eyes.png"],
                  "materials": [{"name": "Fur", "colour": (0.6, 0.4, 0.2), "texture": 0},
                                {"name": "Head", "colour": (0.6, 0.4, 0.2), "texture": 1},
                                {"name": "Paws", "colour": (0.3, 0.2, 0.1), "texture": 2}],
                  "morphs": [{"name": "ears", "kind": 1, "offsets": [(24, (0, 0.3, 0)), (60000, (0, 1, 0))]},
                             {"name": "nothing", "kind": 0, "offsets": [], "reaches_vertex": False}]})
    # A dense figure: tens of thousands of vertices (4-byte vertex indices), BDEF4, fifty vertex morphs.
    bones, parts = _figure(16.0, 3.0)
    for part in parts:
        part["steps"] = 24
    vertices = 6 * 25 * 25
    specs.append({"file": "dense.pmx", "encoding": 1, "sizes": (4, 1, 1, 2, 2, 1), "extra_uvs": 1, "version": 2.0,
                  "weights": "BDEF4", "bones": bones, "parts": parts, "height": 16.0,
                  "textures": ["missing.png"], "on_disk": [],
                  "materials": [{"name": "A", "colour": (0.8, 0.8, 0.8), "texture": 0},
                                {"name": "B", "colour": (0.7, 0.7, 0.7)}, {"name": "C", "colour": (0.6, 0.6, 0.6)}],
                  "morphs": [{"name": "m%02d" % i, "kind": 1,
                              "offsets": [(vertices + v, (0, 0.01 * i, 0)) for v in range(0, vertices, 7)]}
                             for i in range(50)]})
    return specs
