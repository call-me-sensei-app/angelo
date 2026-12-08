# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An attachment's private copy brought into the scene by Angelo itself (2.2.0; doc/angelo/agent_chat.rst, "Using an
attachment in the scene").

``angelo_attachment_file`` never hands a script a file: nothing it makes is a folder a script may open (round-1
break-it review, item 1: copies in the shared file workspace were readable by every chat). Here, on Blender's main
thread, with the safety of a team-library import:

* **What it is, from its content** (``inspect``): the team library's checks (``team_library_files.inspect``: PNG, JPEG
  and WebP pictures within their pixel bounds; GLB with nothing outside itself, binary FBX, OBJ and static standalone USD, bounded and
  never naming another file), plus STL and PLY (``_simple_model``), which name no other file. A ``.blend`` is never
  brought in (it can carry scripts and drivers), nor a multi-file glTF, ASCII FBX or anything else; the refusal says
  which formats are.
* **A picture** (``picture``) is loaded as a new image (``check_existing=False``), packed, and kept only when its packed
  bytes are the copy's (SHA-256). Its stored path is a bare name with a digest, beside the document. Reusing an
  earlier image also repairs any private or nested paths it still stores, in one Undo step.
* **A model** (``model``) goes through ``team_library_import.import_into_scene``: a new collection under the active one,
  the importers' self-contained options, what must not stay scrubbed (unpacked images, Text datablocks, scripted
  drivers), the scene's units, frame range and world kept, and a failed import rolled back and checked.
* **One Undo step** for a change ("Bring in “name”"), with the call's checkpoint taken first.

bpy is imported where it is used; ``inspect`` needs none.
"""

import hashlib
import os
import re
import struct
from pathlib import Path

from .team_library_files import MAX_BYTES, Refused

PICTURE_FORMATS = frozenset({"png", "jpeg", "webp"})
SUPPORTED = "PNG, JPEG or WebP pictures, and GLB, binary FBX, OBJ, static standalone USD, STL or PLY models"
TAG = "angelo_attachment"   # On an image brought in: its bytes' SHA-256, so the same picture comes back as it.
UNDO = "Bring in “%s”"
_PLY_FORMATS = {b"ascii", b"binary_little_endian", b"binary_big_endian"}


def _for_attachment(text):
    """A team-library refusal, worded for an attachment (its reason kept)."""
    text = text.replace(" from the team library", "").replace("from the team library ", "")
    return text.replace("the team library", "an attachment")


def _simple_model(path, head, size):
    """``"stl"`` or ``"ply"`` when the file is one (checked to its declared size), else None. Neither format names
    another file, and Blender's importers read only the geometry."""
    if size >= 84:
        count = struct.unpack_from("<I", head, 80)[0] if len(head) >= 84 else -1
        if size == 84 + 50 * count:
            return "stl"   # Binary: an 80-byte header, a count, 50 bytes per triangle, nothing after.
    if head[:5].lower() == b"solid" and b"facet" in head and b"vertex" in head:
        return "stl"
    if head.startswith((b"ply\n", b"ply\r\n")):
        end = head.find(b"end_header")
        if end < 0:
            raise Refused("This PLY file's header doesn't end where Angelo reads it; it wasn't brought in.")
        lines = [line.strip() for line in head[:end].splitlines()[1:] if line.strip()]
        form = next((line.split() for line in lines if line.startswith(b"format ")), None)
        if form is None or len(form) < 2 or form[1] not in _PLY_FORMATS:
            raise Refused("This PLY file names no format Blender reads; it wasn't brought in.")
        counts = [int(line.split()[2]) for line in lines if re.match(rb"element \S+ \d+$", line)]
        if not counts or sum(counts) > size:   # Every element takes at least one byte of the file.
            raise Refused("This PLY file declares more elements than it holds; it wasn't brought in.")
        return "ply"
    return None


def inspect(path):
    """``{"format", "kind", "bytes", ...}`` of the copy at ``path``, from its content; raises ``Refused``."""
    from . import team_library_files
    size = os.path.getsize(path)
    with open(path, "rb") as handle:
        head = handle.read(65536)
    if size > MAX_BYTES["model"]:
        raise Refused("Files up to %d MB are brought in." % (MAX_BYTES["model"] // (1024 * 1024)))
    simple = None if head.startswith(b"PK\x03\x04") else _simple_model(path, head, size)
    if simple is not None:
        return {"format": simple, "kind": "model", "bytes": size}
    try:
        return team_library_files.inspect(path)
    except Refused as refusal:
        refusal.args = (_for_attachment(str(refusal)) + " Angelo brings in " + SUPPORTED + ".",)
        raise


def _sha(data):
    return hashlib.sha256(bytes(data)).hexdigest()


def _picture_result(image, status):
    return {"image": image.name, "size": list(image.size), "image_status": status,
            "scene_changed": status != "reused"}


def picture(path, title, digest, *, target):
    """Create a packed image, repair its old paths, or return it unchanged."""
    import bpy

    with bpy.context.temp_override(window=target.require_window(), area=None, region=None):
        target.require_context(bpy.context)
        return _picture(path, title, digest, target)


def _picture(path, title, digest, target):
    import bpy
    from .blender_asset_commit import one_file
    from .team_library_import import beside_document, require_import_undo

    name = title + Path(path).suffix.lower()
    label = UNDO % title[:60]
    for image in bpy.data.images:
        packed = image.packed_file
        if image.get(TAG) != digest or packed is None or _sha(packed.data) != digest:
            continue
        repair_paths = not all(_beside(value, digest)
                               for value in [image.filepath_raw, *(entry.filepath for entry in image.packed_files)])
        if image.use_fake_user and not repair_paths:
            return _picture_result(image, "reused")

        def repair():
            target.require_context(bpy.context)
            if repair_paths:
                beside_document(image, name, digest=digest)
            image.use_fake_user = True
            return _picture_result(image, "repaired")

        require_import_undo()
        target.require_context(bpy.context)
        return one_file(bpy.context, "image", label, repair, target=target)

    def create():
        target.require_context(bpy.context)
        image = bpy.data.images.load(str(path), check_existing=False)
        image.pack()
        if image.packed_file is None or _sha(image.packed_file.data) != digest:
            raise RuntimeError("The packed picture isn't the attached file's bytes")
        image.name = title[:60]
        image.use_fake_user = True
        beside_document(image, name, digest=digest)
        image[TAG] = digest
        return _picture_result(image, "created")

    require_import_undo()
    target.require_context(bpy.context)
    return one_file(bpy.context, "image", label, create, target=target)


def _beside(path, digest):
    """Whether the stored Unpack path already carries this content's name prefix."""
    prefix = "//" + digest[:16] + "-"
    return path.startswith(prefix) and len(path) > len(prefix) and not any(c in path[2:] for c in "/\\:")


def model(path, facts, title, *, target):
    """Import the model into a collection in the authorized scene."""
    from . import team_library_import
    return team_library_import.import_into_scene(target, path, facts, {"id": "", "title": title},
                                                 prefix="Attached · ", undo=UNDO, tag=None)
