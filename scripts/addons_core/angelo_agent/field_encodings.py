# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which object field digests two captures can compare.

A field digest's bytes depend on the reader that produced it, not only on the state it describes: the bulk native
pass (``native_scene_pass``, objects with no modifiers, constraints, animation, parent and the like) encodes most
fields differently from the Python fingerprinter; within the Python capture, geometry is the native mesh digest in
Object Mode, a BMesh digest in Edit Mode and a Python digest when the native reader is unavailable, materials and the
transform have a native and a Python reader, and a dependency digest embeds its targets' geometry digests. Two
digests of a field compare only when both captures labelled the field with the same encoding (``label``); any other
field of such a pair is uncompared, never reported as an exact change or an exact non-change (2.3.0 W-26 r6 review: a
disabled Bevel added to a plain mesh read as an exact geometry change; r7 review: entering Edit Mode did too).

A capture records ``encoding`` (its reader's default label) and ``encodings`` (labels of fields whose reader varies
or that both readers share). Both are kept compact: most fields take the default.
"""

NATIVE_FAST = "native_fast"
PYTHON = "python"
# Computed by one function in both readers: the transform by the native transform digest (the two C++ readers emit
# the same bytes for the same transform; test_native_field_encodings pins it), the context by
# ``scene_fingerprints.context_hash``.
NATIVE_TRANSFORM = "transform:native"
CONTEXT = "context"
FAST_ENCODINGS = {"transform": NATIVE_TRANSFORM, "context": CONTEXT}


DEPENDENCIES = "dependencies:"
DIGESTED = DEPENDENCIES + "#"
LABEL_TARGETS = 32   # Targets a dependency label lists; past it the label is a digest, so labels stay small.


def dependencies_label(readers):
    """The dependency field's label: each target's handle with its geometry reader (``mesh_encoding``). With more than
    ``LABEL_TARGETS`` targets it is a digest of that map instead (``DIGESTED``), compared only for equality: labels
    ride in every observation row and recovery record, which must stay bounded (r9 review: 300 constraint targets made
    a 17 KB label and recovery dropped the whole record)."""
    import hashlib
    import json
    listed = json.dumps(sorted(readers.items()), separators=(",", ":"))
    if len(readers) <= LABEL_TARGETS:
        return DEPENDENCIES + listed
    return DIGESTED + hashlib.blake2b(listed.encode("utf-8"), digest_size=16).hexdigest()


def _targets_agree(first, second):
    """Two dependency labels whose shared targets used the same geometry readers. A target added or removed changes
    the digest itself and compares (an exact dependency change), never an uncompared field (r8 review)."""
    import json
    if first.startswith(DIGESTED) or second.startswith(DIGESTED):
        return False   # A digest proves nothing about shared targets unless the labels are equal (checked first).
    try:
        mine, theirs = (dict(json.loads(label[len(DEPENDENCIES):])) for label in (first, second))
    except (TypeError, ValueError):
        return False
    return all(mine[handle] == theirs[handle] for handle in mine.keys() & theirs.keys())


def mesh_encoding(mesh):
    """The label of a geometry digest from ``scene_geometry`` / ``native_fingerprint`` (None: no mesh)."""
    if not mesh:
        return "mesh:none"
    if mesh.get("source") == "LIVE_EDIT_MESH":
        return "mesh:edit"
    return "mesh:native" if str(mesh.get("geometry_revision", "")).startswith("xxh3:") else "mesh:python"


def label(row, field):
    """The encoding of ``field``'s digest in a capture ``row`` (an untagged one counts as a Python capture)."""
    encodings = row.get("encodings") or {}
    return encodings.get(field) or row.get("encoding") or PYTHON


def tagged(row, state):
    """``row`` with the encoding labels of the capture ``state`` it was made from."""
    row["encoding"] = state.get("encoding") or PYTHON
    row["encodings"] = dict(state.get("encodings") or {})
    return row


def uncompared(before, after):
    """The fields of two captures of one object whose digests have different encodings (an empty set: every digest
    compares). Fields present on one side only compare by their labels like the others."""
    fields = set(before.get("fields") or ()) | set(after.get("fields") or ())
    return {field for field in fields if not _comparable(label(before, field), label(after, field))}


def _comparable(first, second):
    if first == second:
        return True
    return first.startswith(DEPENDENCIES) and second.startswith(DEPENDENCIES) and _targets_agree(first, second)
