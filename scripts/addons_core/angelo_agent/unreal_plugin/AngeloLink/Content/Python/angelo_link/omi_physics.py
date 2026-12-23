# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: MIT
"""Standard glTF OMI_physics_body / OMI_physics_shape post-import applier for Unreal Engine StaticMeshes.

Reads OMI physics extensions from the saved ``.glb`` JSON chunk and configures the re-imported
``UStaticMesh`` collision complexity (``CTF_UseComplexAsSimple`` for static ``trimesh`` doorways/architecture,
or simple collision for convex/primitive shapes) so Unreal gets automatic collider updates alongside Godot & Unity.
"""

import json
import os
import struct

try:
    import unreal
except ImportError:
    unreal = None


def parse_glb_json(glb_path):
    """Parse chunk 0 JSON from a ``.glb`` binary file, or return None."""
    if not glb_path or not os.path.isfile(glb_path):
        return None
    try:
        with open(glb_path, "rb") as handle:
            head = handle.read(20)
            if len(head) < 20 or head[:4] != b"glTF":
                return None
            chunk_len, chunk_type = struct.unpack("<II", head[12:20])
            if chunk_type != 0x4E4F534A or chunk_len <= 0 or chunk_len > 32 * 1024 * 1024:
                return None
            return json.loads(handle.read(chunk_len).decode("utf-8"))
    except Exception:
        return None


def summarize_omi_shapes(doc):
    """Return ``{"trimesh": int, "convex": int, "primitive": int}`` from a parsed glTF JSON dict."""
    counts = {"trimesh": 0, "convex": 0, "primitive": 0}
    if not isinstance(doc, dict):
        return counts
    shapes = ((doc.get("extensions") or {}).get("OMI_physics_shape") or {}).get("shapes") or ()
    for sh in shapes:
        if not isinstance(sh, dict):
            continue
        kind = str(sh.get("type") or "").lower()
        if kind == "trimesh":
            counts["trimesh"] += 1
        elif kind == "convex":
            counts["convex"] += 1
        elif kind in {"box", "sphere", "capsule", "cylinder"}:
            counts["primitive"] += 1
    return counts


def apply_omi_collision(asset, source_glb):
    """Apply OMI physics collision complexity onto a re-imported ``UStaticMesh``."""
    if unreal is None or asset is None or not isinstance(asset, getattr(unreal, "StaticMesh", ())):
        return False
    doc = parse_glb_json(source_glb)
    counts = summarize_omi_shapes(doc)
    if not any(counts.values()):
        return False
    body_setup = asset.get_editor_property("body_setup")
    if body_setup is None:
        return False
    try:
        ctf = unreal.CollisionTraceFlag
        if counts["trimesh"] > 0 and counts["convex"] == 0:
            body_setup.set_editor_property("collision_trace_flag", ctf.CTF_USE_COMPLEX_AS_SIMPLE)
        else:
            body_setup.set_editor_property("collision_trace_flag", ctf.CTF_USE_DEFAULT)
        unreal.log("Angelo Link: applied OMI physics collision profile (%s) to %s." % (counts, asset.get_name()))
        return True
    except Exception as err:
        unreal.log_warning("Angelo Link: could not apply OMI physics to %s (%s)" % (asset.get_name(), err))
        return False
