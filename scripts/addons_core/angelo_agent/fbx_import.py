# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One FBX import for Angelo's own import paths (the library, team library, Fab conversion, the engine link).

Blender's Python importer (``import_scene.fbx``) reads binary FBX 7.1 and later only: an ASCII FBX ("ASCII FBX
files are not supported") or an older binary one ("Version 6100 unsupported, must be 7100 or later") fails. Those
are still common: 8 of the 46 public FBX files of doc/angelo/fbx_io.rst's test set (Maya, 3ds Max and MotionBuilder ASCII
exports, FBX 5000 to 6100). Blender's native importer (``wm.fbx_import``, File > Import's, built on ufbx) reads every
one, so a file the Python importer can't read goes to it; every other file keeps the Python importer and its
behaviour. The choice reads the file's first bytes only. doc/angelo/fbx_io.rst, "Import".
"""

try:
    from .fbx_file import read_header
except ImportError:  # The Fab converter child imports its siblings directly.
    from fbx_file import read_header

PYTHON_MIN_VERSION = 7100   # io_scene_fbx import_fbx.load refuses anything older.


def header_version(path):
    """Return the shared FBX header kind and its version, when present."""
    with open(path, "rb") as handle:
        header = read_header(handle)
    return header.kind, header.version


def importer_for(path):
    """Use the native importer for ASCII, big-endian binary and pre-7.1 binary FBX."""
    with open(path, "rb") as handle:
        header = read_header(handle)
    if header.kind == "ascii" or (header.kind == "binary" and
                                  (header.endian != "<" or header.version < PYTHON_MIN_VERSION)):
        return "NATIVE"
    return "PYTHON"


def import_fbx(path, textures, *, root=None, base=None, identity=None, importer=None, **options):
    """Import with an explicit texture policy and return the Blender operator result.

    The FBX header picks the importer unless the caller names PYTHON or NATIVE.
    Options other than the texture policy and its folder belong to that operator. ``base``: the folder textures are
    looked up beside (a held copy imports with its original's folder); the FBX's own when None.
    """
    import bpy

    path = str(path)
    importer = importer_for(path) if importer is None else importer
    if importer == "NATIVE":
        operator = bpy.ops.wm.fbx_import
    elif importer == "PYTHON":
        if not hasattr(bpy.types, "IMPORT_SCENE_OT_fbx"):
            import addon_utils
            addon_utils.enable("io_scene_fbx", default_set=False, persistent=False)
        operator = bpy.ops.import_scene.fbx
    else:
        raise ValueError("Unknown FBX importer")
    if base is not None:
        options["angelo_texture_base"] = str(base)
    if identity is not None:   # The root must be the folder a check found (engine_link_held.identity_text).
        options["angelo_texture_root_identity"] = identity
    return operator(filepath=path, angelo_texture_access=textures,
                    angelo_texture_root=str(root) if root is not None else "", **options)
