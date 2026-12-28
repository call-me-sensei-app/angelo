# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``vram_relink_ops`` (NO_NUMPY_OK)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

VRAM_RELINK_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "FIT_BUDGET",
    "DEDUPE_MESHES",
    "DEDUPE_IMAGES",
    "LIGHT_AUDIT",
    "STABILIZE_LIGHTS",
    "CONFIGURE_TEXTURE_CACHE",
    "VIEWPORT_LOD_PROXY",
    "STABILIZE_SCENE",
    "RESTORE",
    "AUDIT_DEPS",
    "RELINK",
    "COLLECT_PROJECT",
    "VERIFY_BUNDLE",
)
RENDER_ENGINES = ("AUTO", "CYCLES", "EEVEE")
RECEIPT_MODES = ("SUMMARY", "FULL")
GL_TEX_LIMITS = ("OFF", "128", "256", "512", "1024", "2048", "4096")
CYCLES_TEX_LIMITS = ("OFF", "128", "256", "512", "1024", "2048", "4096", "8192")

VRAM_RELINK_SCHEMA = obj(
    {
        "operation": enum(VRAM_RELINK_OPS, "INSPECT"),
        "budget_mb": number(256.0, 262144.0, 8192.0),
        "engine": enum(RENDER_ENGINES, "AUTO"),
        "max_texture_px": integer(128, 16384, 2048),
        "max_subsurf_level": integer(0, 6, 2),
        "camera_adaptive": boolean(True),
        "include_packed_udim": boolean(True),
        "viewport_only_subsurf": boolean(True),
        "release_memory": boolean(False),
        "max_shadow_lights": integer(4, 512, 64),
        "light_distance_m": number(1.0, 10000.0, 50.0),
        "gl_texture_limit": enum(GL_TEX_LIMITS, "OFF"),
        "cycles_texture_limit": enum(CYCLES_TEX_LIMITS, "OFF"),
        "enable_tx_cache": boolean(True),
        "proxy_poly_threshold": integer(1000, 10000000, 50000),
        "proxy_distance_m": number(0.0, 100000.0, 25.0),
        "suppress_modifiers": boolean(True),
        "undo_memory_mb": integer(0, 32768, 0),
        "cache_dir": nullable(text(512)),
        "search_roots": array(text(512), 0, 16, []),
        "bundle_dir": nullable(text(512)),
        "manifest_path": nullable(text(512)),
        "quantize_m": number(1e-6, 0.1, 1e-4),
        "dry_run": boolean(True),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

VRAM_RELINK_SCHEMAS = {"vram_relink_ops": VRAM_RELINK_SCHEMA}
VRAM_RELINK_SCENE_KINDS = {"vram_relink_ops"}
VRAM_RELINK_MUTATIONS = {
    "vram_relink_ops": ("scene", "object", "mesh", "images", "modifiers", "lights"),
}
VRAM_RELINK_GEOMETRY_KEEPS = frozenset()
VRAM_RELINK_NOTES = {
    "vram_relink_ops": (
        "Heavy-Scene Stabilizer & GPU VRAM Doctor: accurate UDIM/modifier/shadow-pool VRAM & host-RAM profiling, "
        "camera-distance adaptive texture downscale (incl. packed & UDIM), Cycles .tx cache & gl_texture_limit, "
        "lossless mesh/image deduplication, viewport-only Simplify/proxy LODs, EEVEE/Cycles heavy-light shadow triage "
        "(LIGHT_AUDIT/STABILIZE_LIGHTS), one-click STABILIZE_SCENE, cross-OS relinking & Collect-Project archiving · "
        "Not for consolidating duplicate materials -> material_manager_ops."
    ),
}

__all__ = (
    "RENDER_ENGINES",
    "VRAM_RELINK_GEOMETRY_KEEPS",
    "VRAM_RELINK_MUTATIONS",
    "VRAM_RELINK_NOTES",
    "VRAM_RELINK_OPS",
    "VRAM_RELINK_SCENE_KINDS",
    "VRAM_RELINK_SCHEMA",
    "VRAM_RELINK_SCHEMAS",
)
