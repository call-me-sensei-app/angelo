# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Automatic selective per-channel baking plan and cache for Live Link v2 (NO_NUMPY_OK planning).

Analyzes every material on exported meshes via ``engine_link_material_ir.extract_material_ir``.
Only sockets classified as ``baked`` (e.g. Ambient Occlusion, Bevel, OSL, heavy Cycles-only nodes)
are scheduled for texture baking — keeping native PBR textures and compiled procedural uniforms
untouched, and never baking view-dependent lobes (Fresnel, thin-film iridescence, POM).
"""

import hashlib
import json

from .engine_link_material_ir import extract_material_ir

COMPILER_VERSION = "v3.3.0-bake-1"
DEFAULT_PREVIEW_RES = 512
DEFAULT_SAVE_RES = 1024

_CHANNEL_BAKE_TYPE = {
    "base_color": ("DIFFUSE", {"COLOR"}),
    "roughness": ("ROUGHNESS", set()),
    "metallic": ("EMIT", set()),
    "emission_color": ("EMIT", set()),
    "normal": ("NORMAL", set()),
}

_CACHE = {}   # cache_key -> {"image_name": str, "channel": str, "resolution": int}


def clear_bake_cache():
    _CACHE.clear()


def channel_bake_cache_key(obj_name, mat_ir, channel, *, mesh_digest="", uv_digest="",
                           image_digests=(), resolution=DEFAULT_PREVIEW_RES):
    """Deterministic cache key for a single selective channel bake."""
    payload = {
        "compiler": COMPILER_VERSION,
        "object": str(obj_name),
        "material_uid": mat_ir["uid"],
        "topology_hash": mat_ir["topology_hash"],
        "channel": str(channel),
        "mesh_digest": str(mesh_digest),
        "uv_digest": str(uv_digest),
        "image_digests": sorted(str(d) for d in (image_digests or ())),
        "resolution": int(resolution),
    }
    return hashlib.blake2b(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"),
        digest_size=16,
    ).hexdigest()


def selective_bake_plan(objects, *, resolution=DEFAULT_PREVIEW_RES, already_baked_uids=frozenset()):
    """Inspect ``objects`` and return per-material, per-channel selective bake requests.

    Returns ``{"tasks": [...], "skipped_view_dependent": [...], "native_only": int}``.
    Never mutates the scene.
    """
    tasks = []
    skipped_view = []
    native_only = 0
    for obj in objects or ():
        if getattr(obj, "type", "") != "MESH":
            continue
        if getattr(obj, "session_uid", None) in already_baked_uids:
            continue
        obj_needs_bake = False
        for slot in getattr(obj, "material_slots", ()) or ():
            mat = getattr(slot, "material", None)
            if mat is None:
                continue
            ir = extract_material_ir(mat)
            if not ir["has_bsdf"]:
                continue
            for diag in ir["diagnostics"]:
                if diag.get("code") == "view_dependent_unsupported":
                    skipped_view.append({"object": obj.name, "material": mat.name, "channel": diag.get("channel", "")})
            for ch in ir["bake_channels"]:
                obj_needs_bake = True
                key = channel_bake_cache_key(obj.name, ir, ch, resolution=resolution)
                tasks.append({
                    "object": obj.name,
                    "material": mat.name,
                    "material_uid": ir["uid"],
                    "channel": ch,
                    "resolution": int(resolution),
                    "cache_key": key,
                    "cached": key in _CACHE,
                    "bake_type": _CHANNEL_BAKE_TYPE.get(ch, ("DIFFUSE", {"COLOR"}))[0],
                })
        if not obj_needs_bake:
            native_only += 1
    return {"tasks": tasks, "skipped_view_dependent": skipped_view, "native_only": native_only}


def ensure_non_overlapping_uv2(mesh_data, uv_name="Angelo_AutoBake_UV2"):
    """Ensure ``mesh_data`` has a UV layer suitable for automatic baking (runs on export copy only)."""
    uvs = getattr(mesh_data, "uv_layers", None)
    if uvs is None:
        return None
    if len(uvs) > 0:
        return uvs.active.name if getattr(uvs, "active", None) is not None else uvs[0].name
    layer = uvs.new(name=uv_name)
    uvs.active = layer
    return layer.name


def record_cached_bake(cache_key, image_name, channel, resolution):
    _CACHE[str(cache_key)] = {
        "image_name": str(image_name),
        "channel": str(channel),
        "resolution": int(resolution),
    }


def blend_save_parity_notice(asset_kind, baked_plan):
    """Warn clearly when a ``.blend`` save relies on live-only baked substitution (no write-back)."""
    if str(asset_kind or "").lower() != ".blend":
        return None
    used = (baked_plan or {}).get("used") or ()
    if not used:
        return None
    names = [item[0] for item in used[:3]]
    return (
        "baked_blend_parity",
        "%s used baked materials in the live preview, but .blend saves keep original shader nodes; "
        "use a .glb asset or assign the baked material before saving to keep identical bakes"
        % ", ".join(names),
    )
