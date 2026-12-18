# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native C++ `_bpy._angelo_read.scene_check_snapshot` bridge for `view_scene_check`."""

import sys


def _make_id2(a, b):
    """Exact match to Blender's `MAKE_ID2(c, d) ((d) << 8 | (c))` in `DNA_ID_enums.h`."""
    return (ord(b) << 8) | ord(a)


ID_OB = _make_id2("O", "B")
ID_SCE = _make_id2("S", "C")

# Singular kind labels matching `view_scene_check._kind(collection)` for all 30 COLLECTIONS.
ID_KIND_NAMES = {
    ID_OB: "object",
    _make_id2("M", "E"): "mesh",
    _make_id2("C", "U"): "curve",
    _make_id2("M", "A"): "material",
    _make_id2("W", "O"): "world",
    _make_id2("L", "A"): "light",
    _make_id2("C", "A"): "camera",
    _make_id2("N", "T"): "node_group",
    _make_id2("G", "R"): "collection",
    ID_SCE: "scene",
    _make_id2("T", "E"): "texture",
    _make_id2("I", "M"): "image",
    _make_id2("A", "C"): "action",
    _make_id2("A", "R"): "armature",
    _make_id2("G", "P"): "grease_pencil",
    _make_id2("G", "D"): "grease_pencil",
    _make_id2("P", "A"): "particle",
    _make_id2("L", "T"): "lattice",
    _make_id2("M", "B"): "metaball",
    _make_id2("V", "O"): "volume",
    _make_id2("P", "T"): "pointcloud",
    _make_id2("C", "V"): "hair_curve",
    _make_id2("S", "K"): "speaker",
    _make_id2("L", "P"): "lightprobe",
    _make_id2("T", "X"): "text",
    _make_id2("L", "S"): "linestyle",
    _make_id2("M", "S"): "mask",
    _make_id2("M", "C"): "movieclip",
    _make_id2("S", "O"): "sound",
    _make_id2("C", "F"): "cache_file",
    _make_id2("V", "F"): "font",
}


def _reader():
    module = sys.modules.get("_bpy")
    if module is None:
        try:
            import _bpy as module
        except ImportError:
            return None
    return getattr(module, "_angelo_read", None)


def bridge():
    return getattr(_reader(), "scene_check_snapshot", None)


def capture_bridge():
    reader = _reader()
    cap = getattr(reader, "scene_check_capture", None)
    diff = getattr(reader, "scene_check_diff", None)
    return cap if (cap is not None and diff is not None) else None


def diff_bridge():
    return getattr(_reader(), "scene_check_diff", None)


def try_snapshot(scene, deep, max_objects, max_vertices, max_reads):
    """Return `(snapshot, complete)` from C++ (PyCapsule preferred, dict fallback), or `None` for Python."""
    cap_fn = capture_bridge()
    if cap_fn is not None:
        try:
            result = cap_fn(scene, bool(deep), int(max_objects), int(max_vertices), int(max_reads))
        except (TypeError, RuntimeError, AttributeError):
            result = None
        if isinstance(result, tuple) and len(result) == 2 and result[0] is not None:
            return result[0], bool(result[1])
    fn = bridge()
    if fn is None:
        return None
    try:
        result = fn(scene, bool(deep), True, int(max_objects), int(max_vertices), int(max_reads))
    except (TypeError, RuntimeError, AttributeError):
        return None
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], dict):
        return result[0], bool(result[1])
    if isinstance(result, dict):
        return result, True
    return None


def compare_native(before_snap, after_snap, before_settings, after_settings,
                   own, bound_scene_uid, deep, max_listed, differ_fn):
    """O(N_ids) diff of before/after native XXH3-128 snapshots matching `view_scene_check.compare`."""
    added = []
    removed = []
    moved = []
    changed_blocks = []
    if not isinstance(before_snap, dict) and not isinstance(after_snap, dict):
        diff_fn = diff_bridge()
        if diff_fn is not None:
            added, removed, moved, changed_blocks = diff_fn(
                before_snap, after_snap, bound_scene_uid, bool(deep), int(max_listed))
    elif before_snap != after_snap:
        if before_snap.keys() != after_snap.keys():
            for key in after_snap.keys() - before_snap.keys():
                kind = ID_KIND_NAMES.get(key[0], "data-block")
                added.append("%s %s" % (kind, after_snap[key][0]))
            for key in before_snap.keys() - after_snap.keys():
                kind = ID_KIND_NAMES.get(key[0], "data-block")
                removed.append("%s %s" % (kind, before_snap[key][0]))
            added.sort()
            removed.sort()
        for key, before_val in before_snap.items():
            after_val = after_snap.get(key)
            if after_val is None or before_val == after_val:
                continue
            id_code, uid = key
            name = after_val[0]
            if id_code == ID_OB:
                moved.append(name)
            elif deep and not (id_code == ID_SCE and uid == bound_scene_uid):
                changed_blocks.append(name)
    changes = ["added " + label for label in added[:max_listed]]
    changes += ["removed " + label for label in removed[:max_listed]]

    if before_settings != after_settings:
        own_set = set(own)
        keys = sorted(before_settings) if before_settings.keys() == after_settings.keys() else sorted(
            set(before_settings) | set(after_settings))
        settings = [path for path in keys
                    if path not in own_set and differ_fn(before_settings.get(path), after_settings.get(path))]
        changes += ["scene setting " + path for path in settings[:max_listed]]

    if moved:
        changes += ["object " + name for name in sorted(moved)[:max_listed]]
    if changed_blocks:
        changes += ["data-block " + name for name in sorted(changed_blocks)[:max_listed]]
    return changes
