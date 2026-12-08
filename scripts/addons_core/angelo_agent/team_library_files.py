# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Team-library files are untrusted: a format allow-list, size caps and decompression bounds.

Every downloaded file passes ``inspect`` on the worker thread that fetched it,
before Blender reads a byte of it:

* **Format from the content, never the name.** ``sniff`` reads the first bytes;
  the library's MIME type is only a hint. Admitted: PNG, JPEG and WebP images;
  GLB, binary FBX (7.1-7.7), OBJ and static standalone USD models.
  Refused with a reason: ``.blend`` (it can carry scripts and drivers), ``.gltf``
  with side files, ASCII FBX, GIF and anything else.
* **Size caps** per kind (``MAX_BYTES``), checked against the declared size, while
  downloading (``team_library_transfer``) and here.
* **Decompression bounds.** Every image, including the textures embedded in a GLB
  or FBX, is at most ``MAX_SIDE`` pixels a side and ``MAX_PIXELS`` in all,
  read from its header, and a model's embedded textures total at most
  ``MAX_TOTAL_PIXELS``. GLB accessors and meshopt views total at most
  ``MAX_DECODED`` bytes; before decoding, Angelo's glTF importer refuses a Draco
  stream whose header declares more geometry than its accessors and a meshopt
  view outside the extension's specification. Every zlib-compressed FBX array is
  inflated here with a hard output bound and must decode to exactly its declared
  length; their total is at most ``MAX_DECODED``.
* **No path traversal.** A GLB may reference nothing outside itself (every
  ``uri`` is a ``data:`` URI); an OBJ ``mtllib`` is checked as a bare file name
  and skipped by the one-file importer; an FBX texture path
  may not climb out of its folder (the importer reads embedded textures only).
  USDZ is refused on recognition. USD layers' asset paths are checked in Blender with ``pxr``
  (``team_library_import.check_usd``).

Standard library only; no bpy.
"""

import json
import os
import re
import struct
from io import BytesIO
from itertools import islice

from . import gltf_checks, one_file_feedback
from .fbx_binary_scan import scan_binary
from .fbx_file import read_header
from .gltf_checks import Refused  # noqa: F401  (one class: a file that is not admitted, a fixed sentence)

MiB = 1024 * 1024
MAX_BYTES = {"image": 64 * MiB, "model": 256 * MiB}
MAX_SIDE = 16384
MAX_PIXELS = 8192 * 8192
MAX_TOTAL_PIXELS = 4 * MAX_PIXELS  # All textures embedded in one model (about 1 GB decoded as RGBA).
MAX_JSON = 64 * MiB
HEADER_BYTES = 4 * MiB  # Enough of any image to read its dimensions (JPEG markers may follow large EXIF data).

IMAGE_FORMATS = {"png": ".png", "jpeg": ".jpg", "webp": ".webp"}
MODEL_FORMATS = {"glb": ".glb", "fbx": ".fbx", "obj": ".obj", "usdc": ".usdc", "usda": ".usda"}
FORMAT_NAMES = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP", "glb": "GLB", "fbx": "FBX", "obj": "OBJ",
                "usdc": "USD", "usda": "USD", "usdz": "USDZ"}
SUPPORTED = "PNG, JPEG or WebP images and GLB, binary FBX, OBJ or USD models"
FBX_MAGIC = b"Kaydara FBX Binary  \x00\x1a\x00"
_OBJ_SPACE = bytes(range(33))
_OBJ_SIGNED_SPACE = _OBJ_SPACE + bytes(range(128, 256))
_OBJ_STATEMENT = re.compile(
    rb"^(?:#|(?:v|vt|vn|vp|f|l|p|o|g|s|mg|mtllib|usemtl|cstype|deg|curv|surf|parm|end)(?:[\x00-\x20]|$))")


class NotImported(ValueError):
    """An import refused on the main thread before Blender read the file or changed the scene."""


class ImportFailed(RuntimeError):
    """Blender's import failed after it began changing the scene.

    ``scene_unchanged`` is True only when the rollback was verified: nothing the
    import created remains and the scene reads exactly as before it.
    """

    def __init__(self, message, *, scene_unchanged, native_import=None):
        super().__init__(message)
        self.scene_unchanged = scene_unchanged
        self.native_import = native_import


def kind_of(fmt):
    return "image" if fmt in IMAGE_FORMATS else "model" if fmt in MODEL_FORMATS else ""


def extension(fmt):
    return IMAGE_FORMATS.get(fmt) or MODEL_FORMATS[fmt]


def sniff(head):
    """The format of a file from its first bytes (64 KiB is plenty)."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"glTF"):
        return "glb"
    if head.startswith(FBX_MAGIC):
        return "fbx"
    if head.startswith(b"PXR-USDC"):
        return "usdc"
    if head.startswith(b"#usda "):
        return "usda"
    if head.startswith(b"PK\x03\x04"):
        if len(head) >= 30:
            name_length = struct.unpack_from("<H", head, 26)[0]
            if head[30:30 + name_length].lower().endswith((b".usdc", b".usda", b".usd")):
                return "usdz"
        raise Refused("This archive isn't a USDZ model; only %s are imported." % SUPPORTED)
    if head.startswith(b"; FBX"):
        raise Refused("ASCII FBX files aren't supported; export the model as binary FBX or GLB.")
    if head.startswith(b"BLENDER") or head.startswith(b"\x1f\x8b") or head.startswith(b"\x28\xb5\x2f\xfd"):
        raise Refused(".blend files are never imported from the team library (they can carry scripts and drivers); "
                      "save the model as GLB, FBX, OBJ or USD.")
    if head.startswith((b"GIF87a", b"GIF89a")):
        raise Refused("GIF images aren't imported; use PNG, JPEG or WebP.")
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped[:1] == b"{" and b'"asset"' in head:
        raise Refused("Multi-file .gltf models aren't imported; save the model as one .glb file.")
    if _looks_like_obj(head):
        return "obj"
    raise Refused("Only %s are imported from the team library." % SUPPORTED)


def _looks_like_obj(head):
    # Recognize the byte syntax common to both native char signednesses. A bounded
    # header can end in the middle of a logical statement.
    lines = _obj_lines(BytesIO(head), _OBJ_SPACE, complete=len(head) < 65536)
    found_vertex = False
    for index, line in enumerate(islice(filter(None, lines), 400)):
        if index < 60 and not _OBJ_STATEMENT.match(line):
            return False
        if len(line) > 1 and line.startswith(b"v") and line[1] in _OBJ_SPACE:
            found_vertex = True
    return found_vertex


# Image headers ---------------------------------------------------------------

def image_size(data):
    """``(width, height)`` from an image's header, or None when it can't be read."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24 and data[12:16] == b"IHDR":
        return struct.unpack(">II", data[16:24])
    if data.startswith(b"\xff\xd8\xff"):
        return _jpeg_size(data)
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP" and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b"VP8X":
            return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
        if chunk == b"VP8L" and data[20] == 0x2F:
            bits = int.from_bytes(data[21:25], "little")
            return 1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF)
        if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
            width, height = struct.unpack("<HH", data[26:30])
            return width & 0x3FFF, height & 0x3FFF
    return None


def _jpeg_size(data):
    index, length = 2, len(data)
    for _ in range(10000):
        while index < length and data[index] == 0xFF:
            index += 1
        if index + 3 > length:
            return None
        marker, index = data[index], index + 1
        if marker == 0xD8 or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            continue
        segment = struct.unpack(">H", data[index:index + 2])[0]
        if 0xC0 <= marker <= 0xCF and marker not in {0xC4, 0xC8, 0xCC}:
            if index + 7 > length:
                return None
            height, width = struct.unpack(">HH", data[index + 3:index + 7])
            return width, height
        if marker in {0xDA, 0xD9} or segment < 2:
            return None
        index += segment
        if index < length and data[index] != 0xFF:
            return None
    return None


def check_image(data, what="This image"):
    """Refuse an image whose header can't be read or whose pixels exceed the bounds; returns its size."""
    size = image_size(data)
    if size is None:
        raise Refused("%s has an unreadable header; it wasn't imported." % what)
    width, height = size
    if not (1 <= width <= MAX_SIDE and 1 <= height <= MAX_SIDE) or width * height > MAX_PIXELS:
        raise Refused("%s is %d x %d pixels; images up to %d pixels a side and %d megapixels are imported."
                      % (what, width, height, MAX_SIDE, MAX_PIXELS // 1_000_000))
    return size


def check_embedded_image(data, what, totals=None):
    """An embedded texture: an admitted image format within the pixel bounds.

    ``totals``: a dict whose ``"pixels"`` accumulates the model's textures, bounded by ``MAX_TOTAL_PIXELS``.
    """
    try:
        fmt = sniff(data[:65536])
    except Refused:
        fmt = ""
    if fmt not in IMAGE_FORMATS:
        raise Refused("%s isn't a PNG, JPEG or WebP image; the model wasn't imported." % what)
    width, height = check_image(data, what)
    if totals is not None:
        totals["pixels"] = totals.get("pixels", 0) + width * height
        if totals["pixels"] > MAX_TOTAL_PIXELS:
            raise Refused("This model's embedded textures total more than %d megapixels; it wasn't imported."
                          % (MAX_TOTAL_PIXELS // 1_000_000))
    return width, height


# Whole files -------------------------------------------------------------------

def inspect(path, expected_kind=""):
    """Check the downloaded file at ``path``; returns ``{"format", "kind", "bytes", ...}`` or raises ``Refused``.

    ``expected_kind``: the library item's kind; content of another kind is refused.
    """
    size = os.path.getsize(path)
    with open(path, "rb") as handle:
        head = handle.read(65536)
    fmt = sniff(head)
    if fmt == "usdz":
        raise one_file_feedback.refuse(Refused, one_file_feedback.USDZ)
    kind = kind_of(fmt)
    if expected_kind and kind != expected_kind:
        raise Refused("The file's content (%s) doesn't match its library kind (%s); it wasn't imported."
                      % (FORMAT_NAMES[fmt], expected_kind))
    if size > MAX_BYTES[kind]:
        raise Refused("%s files up to %d MB are imported; this one is %.0f MB."
                      % (FORMAT_NAMES[fmt], MAX_BYTES[kind] // MiB, size / MiB))
    facts = {"format": fmt, "kind": kind, "bytes": size}
    if kind == "image":
        with open(path, "rb") as handle:
            facts["width"], facts["height"] = check_image(handle.read(HEADER_BYTES))
    elif fmt == "glb":
        facts.update(_check_glb(path, size))
    elif fmt == "fbx":
        facts.update(_check_fbx(path))
    elif fmt == "obj":
        _check_obj(path)
    return facts


def _check_glb(path, size):
    """A GLB as Blender's importer reads it (``gltf_checks``): its own binary chunk or strict ``data:`` buffers only,
    each embedded image read from the buffer its view names, decoded geometry within ``MAX_DECODED``."""
    with open(path, "rb") as handle:
        header = handle.read(20)
        if len(header) < 20:
            raise Refused("This GLB file is truncated.")
        _magic, version, length, json_length, json_type = struct.unpack("<4sIIII", header)
        if version != 2 or length != size or json_type != 0x4E4F534A or not 0 < json_length <= min(MAX_JSON, size - 20):
            raise Refused("This GLB file is malformed or not glTF 2.0.")
        try:
            document = json.loads(handle.read(json_length))
        except (ValueError, UnicodeError, RecursionError):
            raise Refused("This GLB file's description is unreadable.") from None
        if not isinstance(document, dict):
            raise Refused("This GLB file's description is unreadable.")
        extensions = [document.get(key) for key in ("extensions", "extensionsUsed", "extensionsRequired")]
        extensions.extend(primitive.get("extensions") for mesh in _items(document, "meshes")
                          for primitive in _items(mesh, "primitives"))
        if any("KHR_materials_variants" in group for group in extensions if isinstance(group, (dict, list))):
            raise one_file_feedback.refuse(Refused, one_file_feedback.VARIANTS)
        binary_at = 20 + json_length + (-json_length % 4)
        binary_length = 0
        handle.seek(binary_at)
        chunk = handle.read(8)
        if len(chunk) == 8:
            binary_length, chunk_type = struct.unpack("<II", chunk)
            if chunk_type != 0x004E4942 or binary_at + 8 + binary_length > size:
                raise Refused("This GLB file's binary data is malformed.")
    readers = []
    for index, buffer in enumerate(_items(document, "buffers")):
        uri = buffer.get("uri")
        if uri is None:
            readers.append(gltf_checks.file_reader(path, binary_at + 8, binary_length) if index == 0 and binary_length
                           else None)
        elif gltf_checks.is_data_uri(uri):
            readers.append(gltf_checks.bytes_reader(gltf_checks.data_payload(uri, "This GLB file")))
        else:
            raise Refused("This GLB file refers to other files (buffers); only self-contained GLB files are imported.")
    gltf_checks.decoded_size(document, "This GLB file")
    images = _items(document, "images")
    pixels = {}
    for index, image in enumerate(images):
        what = "Texture %d of this GLB" % (index + 1)
        uri = image.get("uri")
        if uri is not None:
            if not gltf_checks.is_data_uri(uri):
                raise Refused("This GLB file refers to other files (images); only self-contained GLB files are imported.")
            check_embedded_image(gltf_checks.data_payload(uri, what)[:HEADER_BYTES], what, pixels)
            continue
        check_embedded_image(gltf_checks.image_bytes(document, index, image, readers, HEADER_BYTES, what), what, pixels)
    return {"textures": len(images), "meshes": len(_items(document, "meshes"))}


def _items(document, field):
    return gltf_checks.items(document, field, "This GLB file")


def _check_fbx(path):
    with open(path, "rb") as handle:
        return scan_binary(handle, read_header(handle), check_image=check_embedded_image, image_header=HEADER_BYTES)


def _network_or_device(text):
    from .untrusted_paths import local_form
    return not local_form(text)


def _obj_lines(raw_lines, space, *, complete=True):
    """OBJParser splits at LF and folds backslash, whitespace and LF into one space."""
    continued = bytearray()
    for raw in raw_lines:
        if raw.endswith(b"\n"):
            tail = raw.rstrip(space)
            if tail.endswith(b"\\"):
                continued.extend(tail[:-1])
                continued.append(32)
                continue
        elif not complete:
            # A complete physical line can already identify a continued statement.
            if continued:
                yield continued.lstrip(space)
            return
        line = (continued + raw if continued else raw).removesuffix(b"\n").lstrip(space)
        continued.clear()
        yield line
    if complete and continued:
        yield continued.lstrip(space)


def _check_obj(path):
    # OBJParser compares plain char to ' '. The first pass preserves every high
    # byte, so only files with those bytes need the signed-char pass as well.
    with open(path, "rb") as handle:
        for space in (_OBJ_SPACE, _OBJ_SIGNED_SPACE):
            handle.seek(0)
            ascii_only = True
            for line in _obj_lines(handle, space):
                ascii_only = ascii_only and line.isascii()
                if len(line) <= 6 or line[:6] != b"mtllib" or line[6] not in space:
                    continue
                name = line[7:].strip(b" \t\r\n")
                if len(name) > 2 and name.startswith(b'"') and name.endswith(b'"'):
                    name = name[1:-1]
                if (not name or name == b"." or re.search(rb"[/\\:\x00-\x1f]|\.\.", name)
                        or _network_or_device(name.decode("utf-8", errors="surrogateescape"))):
                    raise Refused("This OBJ file points at material files elsewhere on disk; it wasn't imported. "
                                  "Save the model as GLB to keep its materials.")
            if ascii_only:
                break
