# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A PMX 2.0/2.1 model file (MikuMikuDance's format) read into plain data. Standard library only; no bpy.

Written from the format's published layout (doc/angelo/pmx_import.rst): a header (signature ``PMX ``, version,
eight globals: text encoding, extra UV count and six index sizes), the model's names and comments, then vertices,
faces, textures, materials, bones, morphs, display frames, rigid bodies, joints and, in 2.1, soft bodies. Nothing
here trusts the file: every count is checked against the bytes left before anything is read, an index size other
than 1, 2 or 4 is refused, non-finite floats are refused, and every refusal names the part of the file it was
reading. The builder that makes Blender data from it is ``pmx_import``.

Vertex indices are unsigned below 4 bytes; every other index is signed, and -1 means none.
"""

import math
import os
import struct

MAX_BYTES = 512 * 1024 * 1024
MAX_TOTAL_MORPH_OFFSETS = 2_000_000
ALLOWED_TEXTURE_EXTS = frozenset({
    ".png", ".jpg", ".jpeg", ".bmp", ".tga", ".dds",
    ".tif", ".tiff", ".webp", ".spa", ".sph", ".gif", ".hdr", ".exr",
})
DEFORMS = ("BDEF1", "BDEF2", "BDEF4", "SDEF", "QDEF")
MORPH_KINDS = {0: "group", 1: "vertex", 2: "bone", 3: "uv", 4: "uv1", 5: "uv2", 6: "uv3", 7: "uv4", 8: "material",
               9: "flip", 10: "impulse"}
SHAPES = ("sphere", "box", "capsule")
MODES = ("bone", "dynamic", "dynamic_bone")
# Bone flags (the format's bit numbers).
TAIL_IS_BONE, ROTATABLE, MOVABLE, VISIBLE, ENABLED, IK = 0x0001, 0x0002, 0x0004, 0x0008, 0x0010, 0x0020
INHERIT_ROTATION, INHERIT_TRANSLATION, FIXED_AXIS, LOCAL_AXES = 0x0100, 0x0200, 0x0400, 0x0800
AFTER_PHYSICS, EXTERNAL_PARENT = 0x1000, 0x2000


class PmxError(ValueError):
    """A file that isn't a usable PMX; the message names the part being read."""


class _Reader:
    def __init__(self, data):
        self.data, self.at, self.part = data, 0, "header"

    def need(self, size):
        if self.at + size > len(self.data):
            raise PmxError("The PMX file ends inside its %s" % self.part)

    def unpack(self, fmt):
        size = struct.calcsize("<" + fmt)
        self.need(size)
        values = struct.unpack_from("<" + fmt, self.data, self.at)
        self.at += size
        return values

    def one(self, fmt):
        return self.unpack(fmt)[0]

    def f32(self):
        val = float(self.one("f"))
        if not math.isfinite(val):
            raise PmxError("The PMX file has a non-finite float in its %s" % self.part)
        return val

    def vec(self, n):
        vals = tuple(float(v) for v in self.unpack("%df" % n))
        if not all(math.isfinite(v) for v in vals):
            raise PmxError("The PMX file has a non-finite float in its %s" % self.part)
        return vals

    def count(self, minimum_record):
        value = self.one("i")
        if value < 0 or value * minimum_record > len(self.data) - self.at:
            raise PmxError("The PMX file's %s count (%d) is more than the file holds" % (self.part, value))
        return value


def read_bytes(data):
    """The model in ``data`` as a dict; PmxError for a file that isn't a usable PMX."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise PmxError("PMX input must be bytes")
    if len(data) > MAX_BYTES:
        raise PmxError("The PMX file is larger than %d MB" % (MAX_BYTES // 2 ** 20))
    r = _Reader(data)
    if bytes(data[:4]) != b"PMX ":
        raise PmxError("This is not a PMX file (it doesn't start with the PMX signature)")
    r.at = 4
    version = round(r.f32(), 1)
    if version not in (2.0, 2.1):
        raise PmxError("PMX version %s isn't one Angelo reads (2.0 or 2.1)" % version)
    globals_count = r.one("B")
    if globals_count < 8:
        raise PmxError("The PMX header has %d settings; 8 are needed" % globals_count)
    settings = r.unpack("%dB" % globals_count)
    encoding, extra_uvs = settings[0], settings[1]
    sizes = settings[2:8]
    if encoding not in (0, 1) or extra_uvs > 4:
        raise PmxError("The PMX header's text encoding or extra UV count is invalid")
    if any(size not in (1, 2, 4) for size in sizes):
        raise PmxError("The PMX header gives an index size other than 1, 2 or 4 bytes")
    codec = "utf-16-le" if encoding == 0 else "utf-8"
    vfmt = {1: "B", 2: "H", 4: "i"}[sizes[0]]
    tfmt, mfmt, bfmt, morph_fmt, rfmt = ({1: "b", 2: "h", 4: "i"}[size] for size in sizes[1:])
    layout = {}

    def text():
        length = r.one("i")
        if length < 0:
            raise PmxError("The PMX file has a negative text length in its %s" % r.part)
        r.need(length)
        raw = bytes(r.data[r.at:r.at + length])
        r.at += length
        return raw.decode(codec, errors="replace")

    vec = r.vec

    header = {"version": version, "encoding": codec, "extra_uvs": extra_uvs, "index_sizes": sizes}
    info = {"name": text(), "name_en": text(), "comment": text(), "comment_en": text()}

    r.part = "vertices"
    layout["vertices"] = r.at
    vertices = []
    for _ in range(r.count(4 * (8 + 4 * extra_uvs) + 1 + sizes[3] + 4)):   # BDEF1, the smallest record.
        position, normal, uv = vec(3), vec(3), vec(2)
        extra = [vec(4) for _ in range(extra_uvs)]
        kind = r.one("B")
        if kind > 4:
            raise PmxError("A vertex in the PMX file has an unknown weight kind (%d)" % kind)
        vertex = {"position": position, "normal": normal, "uv": uv, "extra_uvs": extra, "deform": DEFORMS[kind]}
        if kind == 0:
            vertex["weights"] = [(r.one(bfmt), 1.0)]
        elif kind in (1, 3):
            a, b = r.one(bfmt), r.one(bfmt)
            w = r.f32()
            vertex["weights"] = [(a, w), (b, 1.0 - w)]
            if kind == 3:
                vertex["sdef"] = {"c": vec(3), "r0": vec(3), "r1": vec(3)}
        else:
            bones = r.unpack("4" + bfmt)
            weights = vec(4)
            vertex["weights"] = list(zip(bones, weights))
        vertex["edge_scale"] = r.f32()
        vertices.append(vertex)

    r.part = "faces"
    layout["faces"] = r.at
    corners = r.count(sizes[0])
    if corners % 3:
        raise PmxError("The PMX file's face list isn't a whole number of triangles")
    flat = r.unpack("%d%s" % (corners, vfmt))
    if any(index < 0 or index >= len(vertices) for index in flat):
        raise PmxError("A face in the PMX file names a vertex it doesn't have")
    faces = [tuple(flat[i:i + 3]) for i in range(0, corners, 3)]

    r.part = "textures"
    layout["textures"] = r.at
    textures = [text() for _ in range(r.count(4))]

    r.part = "materials"
    layout["materials"] = r.at
    materials, used = [], 0
    for _ in range(r.count(4 + 4 + 16 + 12 + 4 + 12 + 1 + 16 + 4 + 2 * sizes[1] + 1 + 1 + 1 + 4 + 4)):
        material = {"name": text(), "name_en": text(), "diffuse": vec(4), "specular": vec(3),
                    "specular_power": r.f32(), "ambient": vec(3)}
        flags = r.one("B")
        material.update(double_sided=bool(flags & 0x01), ground_shadow=bool(flags & 0x02),
                        casts_shadow=bool(flags & 0x04), receives_shadow=bool(flags & 0x08), edge=bool(flags & 0x10),
                        edge_colour=vec(4), edge_size=r.f32(), texture=r.one(tfmt), sphere=r.one(tfmt),
                        sphere_mode=("none", "multiply", "add", "subtexture")[min(r.one("B"), 3)])
        shared = r.one("B")
        material["toon"] = {"shared": bool(shared), "index": r.one("B") if shared else r.one(tfmt)}
        material["memo"] = text()
        surface = r.one("i")
        if surface < 0 or surface % 3:
            raise PmxError("A material in the PMX file covers a broken number of face corners")
        material["face_count"] = surface // 3
        used += material["face_count"]
        materials.append(material)
    if used > len(faces):
        raise PmxError("The PMX file's materials cover more faces than it has")

    r.part = "bones"
    layout["bones"] = r.at
    bones = []
    for _ in range(r.count(8 + 12 + sizes[3] + 4 + 2 + sizes[3])):
        bone = {"name": text(), "name_en": text(), "position": vec(3), "parent": r.one(bfmt), "layer": r.one("i")}
        flags = r.one("H")
        bone["flags"] = flags
        bone.update(rotatable=bool(flags & ROTATABLE), movable=bool(flags & MOVABLE), visible=bool(flags & VISIBLE),
                    enabled=bool(flags & ENABLED), after_physics=bool(flags & AFTER_PHYSICS))
        if flags & TAIL_IS_BONE:
            bone["tail_bone"] = r.one(bfmt)
        else:
            bone["tail"] = vec(3)
        if flags & (INHERIT_ROTATION | INHERIT_TRANSLATION):
            bone["inherit"] = {"parent": r.one(bfmt), "influence": r.f32(),
                               "rotation": bool(flags & INHERIT_ROTATION),
                               "translation": bool(flags & INHERIT_TRANSLATION)}
        if flags & FIXED_AXIS:
            bone["fixed_axis"] = vec(3)
        if flags & LOCAL_AXES:
            bone["local_axes"] = {"x": vec(3), "z": vec(3)}
        if flags & EXTERNAL_PARENT:
            bone["external_parent"] = r.one("i")
        if flags & IK:
            target, loops, limit = r.one(bfmt), r.one("i"), r.f32()
            links = []
            for _ in range(r.count(sizes[3] + 1)):
                link = {"bone": r.one(bfmt)}
                link["limits"] = (vec(3), vec(3)) if r.one("B") else None
                links.append(link)
            bone["ik"] = {"target": target, "loops": loops, "limit": limit, "links": links}
        bones.append(bone)

    r.part = "morphs"
    layout["morphs"] = r.at
    morph_min_record = {
        0: sizes[4] + 4,
        1: sizes[0] + 12,
        2: sizes[3] + 28,
        3: sizes[0] + 16,
        4: sizes[0] + 16,
        5: sizes[0] + 16,
        6: sizes[0] + 16,
        7: sizes[0] + 16,
        8: sizes[2] + 113,
        9: sizes[4] + 4,
        10: sizes[5] + 25,
    }
    morphs = []
    total_morph_offsets = 0
    for _ in range(r.count(8 + 2 + 4)):
        morph = {"name": text(), "name_en": text(), "panel": r.one("B")}
        kind = r.one("B")
        if kind not in MORPH_KINDS:
            raise PmxError("A morph in the PMX file has an unknown kind (%d)" % kind)
        morph["kind"] = MORPH_KINDS[kind]
        offsets = []
        n_off = r.count(morph_min_record[kind])
        total_morph_offsets += n_off
        if total_morph_offsets > MAX_TOTAL_MORPH_OFFSETS:
            raise PmxError("The PMX file's morphs exceed the maximum offset budget (%d)" % MAX_TOTAL_MORPH_OFFSETS)
        for _ in range(n_off):
            if kind in (0, 9):
                offsets.append({"morph": r.one(morph_fmt), "influence": r.f32()})
            elif kind == 1:
                offsets.append({"vertex": r.one(vfmt), "offset": vec(3)})
            elif kind == 2:
                offsets.append({"bone": r.one(bfmt), "translation": vec(3), "rotation": vec(4)})
            elif kind in (3, 4, 5, 6, 7):
                offsets.append({"vertex": r.one(vfmt), "offset": vec(4)})
            elif kind == 8:
                offsets.append({"material": r.one(mfmt), "method": ("multiply", "add")[min(r.one("B"), 1)],
                                "diffuse": vec(4), "specular": vec(3), "specular_power": r.f32(),
                                "ambient": vec(3), "edge_colour": vec(4), "edge_size": r.f32(),
                                "texture_tint": vec(4), "sphere_tint": vec(4), "toon_tint": vec(4)})
            else:   # 10: impulse (2.1).
                offsets.append({"body": r.one(rfmt), "local": bool(r.one("B")), "velocity": vec(3),
                                "torque": vec(3)})
        morph["offsets"] = offsets
        morphs.append(morph)

    r.part = "display frames"
    layout["frames"] = r.at
    frames = []
    for _ in range(r.count(8 + 1 + 4)):
        frame = {"name": text(), "name_en": text(), "special": bool(r.one("B")), "items": []}
        for _ in range(r.count(1 + min(sizes[3], sizes[4]))):
            kind = r.one("B")
            frame["items"].append(("morph", r.one(morph_fmt)) if kind else ("bone", r.one(bfmt)))
        frames.append(frame)

    r.part = "rigid bodies"
    layout["rigid_bodies"] = r.at
    bodies = []
    for _ in range(r.count(8 + sizes[3] + 1 + 2 + 1 + 36 + 20 + 1)):
        body = {"name": text(), "name_en": text(), "bone": r.one(bfmt), "group": r.one("B"), "no_collide": r.one("H")}
        shape = r.one("B")
        body.update(shape=SHAPES[min(shape, 2)], size=vec(3), position=vec(3), rotation=vec(3), mass=r.f32(),
                    linear_damping=r.f32(), angular_damping=r.f32(),
                    restitution=r.f32(), friction=r.f32(), mode=MODES[min(r.one("B"), 2)])
        bodies.append(body)

    r.part = "joints"
    layout["joints"] = r.at
    joints = []
    for _ in range(r.count(8 + 1 + 2 * sizes[5] + 96)):
        joint = {"name": text(), "name_en": text(), "kind": r.one("B"), "bodies": (r.one(rfmt), r.one(rfmt))}
        joint.update(position=vec(3), rotation=vec(3), move_min=vec(3), move_max=vec(3), rotate_min=vec(3),
                     rotate_max=vec(3), spring_move=vec(3), spring_rotate=vec(3))
        joints.append(joint)

    soft_bodies = 0
    if version >= 2.1 and r.at + 4 <= len(data):
        r.part = "soft bodies"
        soft_bodies = r.one("i")   # Listed, not read: Angelo doesn't make soft bodies from a PMX.
    return {"header": header, "info": info, "vertices": vertices, "faces": faces, "textures": textures,
            "materials": materials, "bones": bones, "morphs": morphs, "frames": frames, "rigid_bodies": bodies,
            "joints": joints, "soft_bodies": soft_bodies, "layout": layout}


def read(path):
    with open(path, "rb") as handle:
        return read_bytes(handle.read(MAX_BYTES + 1))


def texture_path(folder, written, *, max_parent_levels=1):
    """Resolve a PMX-relative texture path safely on disk, or return None.

    Handles Windows backslashes and case-insensitive segment matching on case-sensitive file systems.
    Refuses absolute paths, Windows drive letters, symlink escapes, non-image extensions, and parent
    traversals deeper than ``max_parent_levels`` (default 1, allowing a shared sibling texture folder
    beside the model's folder while blocking arbitrary filesystem traversal).
    """
    if not folder or not written:
        return None
    norm = str(written).replace("\\", "/").strip()
    if not norm or norm.startswith("/"):
        return None
    raw_parts = norm.split("/")
    if ":" in raw_parts[0]:
        return None
    parts = [part for part in raw_parts if part not in ("", ".")]
    if not parts:
        return None

    base_real = os.path.realpath(folder)
    allowed_root = base_real
    for _ in range(max(0, int(max_parent_levels))):
        parent_dir = os.path.dirname(allowed_root)
        if parent_dir == allowed_root:
            break
        allowed_root = parent_dir

    path = folder
    up_depth = 0
    for part in parts:
        if part == "..":
            up_depth += 1
            if up_depth > max(0, int(max_parent_levels)):
                return None
            parent_dir = os.path.dirname(path)
            if parent_dir == path:
                return None
            path = parent_dir
            try:
                if os.path.commonpath([allowed_root, os.path.realpath(path)]) != allowed_root:
                    return None
            except ValueError:
                return None
            continue
        try:
            names = os.listdir(path)
        except OSError:
            return None
        if part not in names:
            lowered = [name for name in names if name.lower() == part.lower()]
            if not lowered:
                return None
            part = sorted(lowered)[0]
        path = os.path.join(path, part)

    if not os.path.isfile(path):
        return None
    real_candidate = os.path.realpath(path)
    try:
        if os.path.commonpath([allowed_root, real_candidate]) != allowed_root:
            return None
    except ValueError:
        return None
    if os.path.splitext(real_candidate)[1].lower() not in ALLOWED_TEXTURE_EXTS:
        return None
    return path
