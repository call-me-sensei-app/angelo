# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Roblox Studio 3D Importer and Open Cloud Assets API preflight rules (split from ``engine_rules``: 500-line rule).

Documented Roblox Studio / Open Cloud Assets v1 contracts (retrieved 2026-12):
* MeshPart triangle cap: 20,000 triangles per mesh (Creator Docs, Mesh Specifications & 3D Importer).
* MeshPart bounding box: 2048 studs per axis (~573.44 m at 1 stud = 0.28 m).
* Skinning weights: at most 4 bone influences per vertex (handled by ``ENGINE_INFLUENCES["ROBLOX"] = 4``).
* PBR textures: SurfaceAppearance supports adaptive textures up to 4096x4096 px (1024x1024 px recommended for low
  memory / legacy devices); individual image uploads reject dimensions above 8000x8000 px.
* File size: Open Cloud Assets API v1 caps individual 3D asset uploads (.glb / .fbx) at 20 MB (20,000,000 bytes).

No Blender dependency.
"""

ROBLOX_MAX_TRIANGLES = 20_000
ROBLOX_STUD_METRES = 0.28
ROBLOX_MAX_EXTENT_STUDS = 2048
ROBLOX_MAX_EXTENT_METRES = ROBLOX_MAX_EXTENT_STUDS * ROBLOX_STUD_METRES   # 573.44 m
ROBLOX_SURFACE_TEXTURE_PX = 1024
ROBLOX_ADAPTIVE_TEXTURE_PX = 4096
ROBLOX_MAX_TEXTURE_PX = 8000
ROBLOX_MAX_FILE_BYTES = 20_000_000   # 20 MB (decimal) Open Cloud Assets API v1 upload cap

ROBLOX_SOURCES = {
    "roblox_triangles": "Roblox Creator Docs (2026-12), Mesh Specifications & 3D Importer: each MeshPart is limited to 20,000 triangles",
    "roblox_size": "Roblox Creator Docs (2026-12), Mesh Specifications & Units: each MeshPart axis is limited to 2048 studs (~573.44 m at 0.28 m/stud)",
    "roblox_textures": "Roblox Creator Docs (2026-12), Texture Specifications: SurfaceAppearance supports adaptive textures up to 4096x4096 px (1024x1024 px baseline) and image uploads reject > 8000x8000 px",
    "roblox_file_size": "Roblox Creator Docs (2026-12), Open Cloud Assets API v1: 3D model uploads (.glb / .fbx) are capped at 20 MB (20,000,000 bytes)",
}

ROBLOX_RULES = {
    "roblox_mesh_triangles": (
        "error",
        "Mesh {subject} has {triangles:,} triangles, over Roblox Studio's 20,000-triangle limit per MeshPart",
        "Decimate {subject} below 20,000 triangles, or split it into separate mesh objects",
        "roblox_triangles", ("ROBLOX",), None,
    ),
    "roblox_mesh_size": (
        "warn",
        "Mesh {subject} spans {extent} m (about {studs} studs), over Roblox Studio's 2048-stud axis limit",
        "Scale {subject} down or split it into pieces under 573 m (2048 studs) per axis",
        "roblox_size", ("ROBLOX",), None,
    ),
    "roblox_texture_resolution": (
        "warn",
        "Image {subject} is {width}x{height} px: {detail}",
        "Resize {subject} to 1024x1024–4096x4096 px (and never above 8000x8000 px for upload)",
        "roblox_textures", ("ROBLOX",), None,
    ),
    "roblox_file_size": (
        "error",
        "Exported file is {mb} MB, over Roblox Open Cloud's 20 MB asset upload limit",
        "Reduce mesh triangles or resize embedded textures so the exported .glb or .fbx stays under 20 MB",
        "roblox_file_size", ("ROBLOX",), None,
    ),
}


def roblox_rules(rules, facts, exported):
    """Evaluate Roblox Studio geometry and texture limits against ``facts``."""
    if rules.target != "ROBLOX":
        return
    unit_scale = float((facts.get("scene") or {}).get("unit_scale", 1.0) or 1.0)
    for obj in facts["objects"]:
        name = obj["name"]
        if name not in exported or obj.get("type") != "MESH":
            continue
        triangles = obj.get("triangles")
        if isinstance(triangles, int) and triangles > ROBLOX_MAX_TRIANGLES and rules.applies("roblox_mesh_triangles"):
            rules.add(
                "roblox_mesh_triangles", name,
                "at most %d triangles per MeshPart" % ROBLOX_MAX_TRIANGLES,
                "%d triangles" % triangles,
                fixable=False, triangles=triangles,
            )
        dims = obj.get("dimensions_m") or obj.get("dimensions")
        if isinstance(dims, (list, tuple)) and len(dims) == 3 and rules.applies("roblox_mesh_size"):
            scale = 1.0 if obj.get("dimensions_m") else unit_scale
            extent = max(abs(float(v)) * scale for v in dims)
            if extent > ROBLOX_MAX_EXTENT_METRES:
                studs = round(extent / ROBLOX_STUD_METRES)
                rules.add(
                    "roblox_mesh_size", name,
                    "at most %.2f m (%d studs) per axis" % (ROBLOX_MAX_EXTENT_METRES, ROBLOX_MAX_EXTENT_STUDS),
                    "%.2f m (~%d studs)" % (extent, studs),
                    fixable=False, extent="%.1f" % extent, studs=studs,
                )
    if rules.applies("roblox_texture_resolution"):
        for image in facts.get("images") or ():
            if not image.get("used_by_export", True):
                continue
            size = image.get("size")
            if not isinstance(size, (list, tuple)) or len(size) != 2:
                continue
            width, height = int(size[0]), int(size[1])
            longest = max(width, height)
            if longest > ROBLOX_MAX_TEXTURE_PX:
                rules.add(
                    "roblox_texture_resolution", image["name"],
                    "at most %dx%d px" % (ROBLOX_MAX_TEXTURE_PX, ROBLOX_MAX_TEXTURE_PX),
                    "%dx%d px" % (width, height),
                    fixable=False, severity="error", width=width, height=height,
                    detail="Roblox rejects images larger than 8000x8000 px",
                )
            elif longest > ROBLOX_ADAPTIVE_TEXTURE_PX:
                rules.add(
                    "roblox_texture_resolution", image["name"],
                    "at most %dx%d px for SurfaceAppearance" % (ROBLOX_ADAPTIVE_TEXTURE_PX, ROBLOX_ADAPTIVE_TEXTURE_PX),
                    "%dx%d px" % (width, height),
                    fixable=False, severity="warn", width=width, height=height,
                    detail="Roblox Studio downscales SurfaceAppearance textures above 4096x4096 px",
                )
            elif longest > ROBLOX_SURFACE_TEXTURE_PX:
                rules.add(
                    "roblox_texture_resolution", image["name"],
                    "at most %dx%d px baseline" % (ROBLOX_SURFACE_TEXTURE_PX, ROBLOX_SURFACE_TEXTURE_PX),
                    "%dx%d px" % (width, height),
                    fixable=False, severity="info", width=width, height=height,
                    detail="Roblox Studio uses adaptive texture sizing (1024x1024 baseline, up to 4096x4096)",
                )


def file_size_finding(size_bytes):
    """Return a finding dict when ``size_bytes`` exceeds Roblox's 20 MB Open Cloud upload cap, else None."""
    if not isinstance(size_bytes, int) or size_bytes <= ROBLOX_MAX_FILE_BYTES:
        return None
    mb = "%.1f" % (size_bytes / 1_000_000)
    severity, message, fix, source, _targets, _fmts = ROBLOX_RULES["roblox_file_size"]
    return {
        "code": "roblox_file_size",
        "severity": severity,
        "subject": "",
        "message": message.format(mb=mb),
        "fix": fix,
        "facts": {"looked_for": "at most 20 MB (20,000,000 bytes)", "found": "%s MB (%d bytes)" % (mb, size_bytes)},
        "source": ROBLOX_SOURCES[source],
        "versions": "Roblox Studio 2024 to 2026",
        "fixable": None,
    }


def probe_image_dims(image, abspath=None):
    """Read pixel dimensions from an unloaded image header (packed or on-disk) in headless mode."""
    import os
    import struct
    raw = None
    packed = getattr(image, "packed_file", None)
    if packed is not None and getattr(packed, "data", None):
        raw = bytes(packed.data[:65536])
    elif getattr(image, "filepath", ""):
        try:
            fp = abspath(image.filepath) if callable(abspath) else image.filepath
            if fp and not os.path.islink(fp) and os.path.isfile(fp):
                with open(fp, "rb") as fh:
                    raw = fh.read(65536)
        except OSError:
            raw = None
    if not raw or len(raw) < 24:
        return [0, 0]
    if raw.startswith(b"\x89PNG\r\n\x1a\n") and raw[12:16] == b"IHDR":
        w, h = struct.unpack(">II", raw[16:24])
        return [int(w), int(h)]
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" and len(raw) >= 30:
        chunk = raw[12:16]
        if chunk == b"VP8X":
            return [1 + int.from_bytes(raw[24:27], "little"), 1 + int.from_bytes(raw[27:30], "little")]
        if chunk == b"VP8 " and raw[23:26] == b"\x9d\x01\x2a":
            w, h = struct.unpack("<HH", raw[26:30])
            return [w & 0x3FFF, h & 0x3FFF]
    if raw.startswith(b"\xff\xd8"):
        pos = 2
        while pos + 9 < len(raw):
            if raw[pos] != 0xFF:
                pos += 1
                continue
            marker = raw[pos + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                h, w = struct.unpack(">HH", raw[pos + 5:pos + 9])
                return [int(w), int(h)]
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                pos += 2
                continue
            if pos + 4 > len(raw):
                break
            seg = struct.unpack(">H", raw[pos + 2:pos + 4])[0]
            if seg < 2:
                break
            pos += 2 + seg
    return [0, 0]
