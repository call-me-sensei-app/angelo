# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MikuMikuDance VMD (Vocaloid Motion Data) and VPD (Vocaloid Pose Data) binary/text I/O (NO_NUMPY_OK).

Standard library only; no Blender dependency. Nothing in an input file is trusted:
counts and section sizes are bounds-checked against remaining bytes before reading,
files larger than ``MAX_FILE_BYTES`` are refused with bounded reads, non-finite floats
are refused, and every refusal raises ``VmdError`` naming the section being parsed.
"""

import math
import os
import struct

VMD_MAGIC_V2 = b"Vocaloid Motion Data 0002"
VMD_MAGIC_V1 = b"Vocaloid Motion Data file"
VPD_MAGIC = "Vocaloid Pose Data file"
MAX_FILE_BYTES = 256 * 1024 * 1024
LINEAR_BEZIER = (20, 20, 107, 107)
DEFAULT_BONE_INTERP = (LINEAR_BEZIER,) * 4
DEFAULT_CAMERA_INTERP = (LINEAR_BEZIER,) * 6


class VmdError(ValueError):
    """Malformed or unsupported VMD/VPD file."""


def _check_finite(values, section):
    for v in values:
        if not math.isfinite(float(v)):
            raise VmdError("VMD %s contains non-finite float value" % section)


def _decode_cp932(raw):
    if (nul := raw.find(b"\x00")) >= 0:
        raw = raw[:nul]
    try:
        return raw.decode("cp932")
    except UnicodeDecodeError:
        return raw.decode("cp932", errors="replace")


def _encode_cp932(text, width):
    """Encode ``text`` into fixed-width Shift-JIS bytes without splitting 2-byte characters."""
    out = bytearray()
    for ch in str(text or ""):
        chunk = ch.encode("cp932", errors="replace")
        if len(out) + len(chunk) > width:
            break
        out.extend(chunk)
    return bytes(out).ljust(width, b"\x00")


def truncate_cp932_prefix(text, width=15):
    """Return the exact decoded Shift-JIS string after MMD's ``width``-byte field truncation."""
    return _decode_cp932(_encode_cp932(text, width))


def _clamp_byte(val):
    return max(0, min(127, int(round(val))))


def decode_bone_interp(raw64):
    """Extract 4 Bezier curves ``(X, Y, Z, R)`` as ``((x1, y1, x2, y2), ...)`` from VMD's 64-byte table.

    Supports both canonical shifted 4x16 tables and exporters that only populate diagonal rows
    ``(0,4,8,12), (16,20,24,28), (32,36,40,44), (48,52,56,60)`` or only row 0.
    """
    n = len(raw64)
    if n < 16:
        return DEFAULT_BONE_INTERP
    if n >= 64:
        out = []
        for ch in range(4):
            base = ch * 16
            diag = (raw64[base], raw64[base + 4], raw64[base + 8], raw64[base + 12])
            row0 = (raw64[ch], raw64[ch + 4], raw64[ch + 8], raw64[ch + 12])
            chosen = row0 if (diag == (0, 0, 0, 0) and row0 != (0, 0, 0, 0)) else diag
            out.append(tuple(_clamp_byte(v) for v in chosen))
        return tuple(out)
    return tuple(
        (_clamp_byte(raw64[ch]), _clamp_byte(raw64[ch + 4]),
         _clamp_byte(raw64[ch + 8]), _clamp_byte(raw64[ch + 12]))
        for ch in range(4)
    )


def encode_bone_interp(curves=None):
    """Pack 4 Bezier curves ``(X, Y, Z, R)`` into VMD's canonical 64-byte redundant interpolation table."""
    seq = tuple(curves) if curves and len(curves) == 4 else DEFAULT_BONE_INTERP
    base16 = [0] * 16
    for ch in range(4):
        c = seq[ch] if len(seq[ch]) == 4 else LINEAR_BEZIER
        base16[ch], base16[ch + 4], base16[ch + 8], base16[ch + 12] = (_clamp_byte(v) for v in c)
    out = bytearray(64)
    out[0:16] = bytes(base16)
    for row in range(1, 4):
        shifted = base16[row:] + [0] * row
        out[row * 16:(row + 1) * 16] = bytes(shifted)
    return bytes(out)


def decode_camera_interp(raw24):
    """Extract 6 camera Bezier curves ``(X, Y, Z, R, Dist, FOV)`` as ``((x1, y1, x2, y2), ...)``."""
    if len(raw24) < 24:
        return DEFAULT_CAMERA_INTERP
    # VMD camera interpolation stores [x1, x2, y1, y2] per channel.
    return tuple(
        (_clamp_byte(raw24[i * 4]), _clamp_byte(raw24[i * 4 + 2]),
         _clamp_byte(raw24[i * 4 + 1]), _clamp_byte(raw24[i * 4 + 3]))
        for i in range(6)
    )


def encode_camera_interp(curves=None):
    """Pack 6 camera Bezier curves ``(X, Y, Z, R, Dist, FOV)`` into VMD's 24-byte camera table."""
    seq = tuple(curves) if curves and len(curves) == 6 else DEFAULT_CAMERA_INTERP
    out = bytearray(24)
    for i in range(6):
        c = seq[i] if len(seq[i]) == 4 else LINEAR_BEZIER
        out[i * 4] = _clamp_byte(c[0])
        out[i * 4 + 1] = _clamp_byte(c[2])
        out[i * 4 + 2] = _clamp_byte(c[1])
        out[i * 4 + 3] = _clamp_byte(c[3])
    return bytes(out)


def read_vmd_bytes(data):
    """Parse VMD binary bytes into a plain dictionary with bones, morphs, cameras, lights, shadows, and properties."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise VmdError("VMD input must be bytes")
    size = len(data)
    if size > MAX_FILE_BYTES:
        raise VmdError("VMD file exceeds %d MB limit" % (MAX_FILE_BYTES // (1024 * 1024)))
    if size < 40:
        raise VmdError("VMD header is truncated")
    magic_block = bytes(data[:30])
    if magic_block.startswith(VMD_MAGIC_V2):
        version = 2
        model_name_len = 20
    elif magic_block.startswith(VMD_MAGIC_V1):
        version = 1
        model_name_len = 10
    else:
        raise VmdError("Invalid VMD header magic")

    pos = 30
    if pos + model_name_len > size:
        raise VmdError("VMD model name is truncated")
    model_name = _decode_cp932(bytes(data[pos:pos + model_name_len]))
    pos += model_name_len

    def _read_u32(section):
        nonlocal pos
        if pos + 4 > size:
            raise VmdError("VMD %s count is truncated" % section)
        val = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        return val

    def _require(nbytes, section):
        if nbytes < 0 or pos + nbytes > size:
            raise VmdError("VMD %s section is truncated" % section)

    bones = []
    if pos < size:
        count = _read_u32("bone")
        _require(count * 111, "bone")
        for _ in range(count):
            name = _decode_cp932(bytes(data[pos:pos + 15]))
            frame, tx, ty, tz, qx, qy, qz, qw = struct.unpack_from("<I7f", data, pos + 15)
            _check_finite((tx, ty, tz, qx, qy, qz, qw), "bone")
            interp = decode_bone_interp(data[pos + 47:pos + 111])
            pos += 111
            bones.append({
                "name": name,
                "frame": int(frame),
                "location": (float(tx), float(ty), float(tz)),
                "rotation": (float(qx), float(qy), float(qz), float(qw)),
                "interp": interp,
            })

    morphs = []
    if pos < size:
        count = _read_u32("morph")
        _require(count * 23, "morph")
        for _ in range(count):
            name = _decode_cp932(bytes(data[pos:pos + 15]))
            frame, weight = struct.unpack_from("<If", data, pos + 15)
            _check_finite((weight,), "morph")
            pos += 23
            morphs.append({
                "name": name,
                "frame": int(frame),
                "weight": float(weight),
            })

    cameras = []
    if pos < size:
        count = _read_u32("camera")
        _require(count * 61, "camera")
        for _ in range(count):
            frame, dist, lx, ly, lz, rx, ry, rz = struct.unpack_from("<If6f", data, pos)
            _check_finite((dist, lx, ly, lz, rx, ry, rz), "camera")
            interp = decode_camera_interp(data[pos + 32:pos + 56])
            fov, ortho = struct.unpack_from("<IB", data, pos + 56)
            pos += 61
            cameras.append({
                "frame": int(frame),
                "distance": float(dist),
                "location": (float(lx), float(ly), float(lz)),
                "rotation": (float(rx), float(ry), float(rz)),
                "interp": interp,
                "fov": int(fov),
                "orthographic": bool(ortho),
            })

    lights = []
    if pos < size:
        count = _read_u32("light")
        _require(count * 28, "light")
        for _ in range(count):
            frame, r, g, b, dx, dy, dz = struct.unpack_from("<I6f", data, pos)
            _check_finite((r, g, b, dx, dy, dz), "light")
            pos += 28
            lights.append({
                "frame": int(frame),
                "color": (float(r), float(g), float(b)),
                "direction": (float(dx), float(dy), float(dz)),
            })

    shadows = []
    if pos < size:
        count = _read_u32("self_shadow")
        _require(count * 9, "self_shadow")
        for _ in range(count):
            frame, mode, dist = struct.unpack_from("<IBf", data, pos)
            _check_finite((dist,), "self_shadow")
            pos += 9
            shadows.append({"frame": int(frame), "mode": int(mode), "distance": float(dist)})

    properties = []
    if pos < size:
        count = _read_u32("property")
        for _ in range(count):
            _require(9, "property")
            frame, visible, ik_count = struct.unpack_from("<IBI", data, pos)
            pos += 9
            _require(ik_count * 21, "property_ik")
            ik_states = []
            for _ in range(ik_count):
                bname = _decode_cp932(bytes(data[pos:pos + 20]))
                enabled = bool(data[pos + 20])
                pos += 21
                ik_states.append({"name": bname, "enabled": enabled})
            properties.append({"frame": int(frame), "visible": bool(visible), "ik_states": ik_states})

    return {
        "version": version,
        "model_name": model_name,
        "bones": bones,
        "morphs": morphs,
        "cameras": cameras,
        "lights": lights,
        "shadows": shadows,
        "properties": properties,
    }


def write_vmd_bytes(motion):
    """Serialize a motion dictionary into exact VMD v2 binary bytes."""
    buf = bytearray()
    buf.extend(VMD_MAGIC_V2.ljust(30, b"\x00"))
    buf.extend(_encode_cp932(motion.get("model_name", "Angelo"), 20))

    bones = list(motion.get("bones") or ())
    buf.extend(struct.pack("<I", len(bones)))
    for b in bones:
        loc = b.get("location", (0.0, 0.0, 0.0))
        rot = b.get("rotation", (0.0, 0.0, 0.0, 1.0))
        _check_finite((loc[0], loc[1], loc[2], rot[0], rot[1], rot[2], rot[3]), "bone")
        buf.extend(_encode_cp932(b.get("name", ""), 15))
        buf.extend(struct.pack(
            "<I7f",
            max(0, int(b.get("frame", 0))),
            float(loc[0]), float(loc[1]), float(loc[2]),
            float(rot[0]), float(rot[1]), float(rot[2]), float(rot[3]),
        ))
        buf.extend(encode_bone_interp(b.get("interp")))

    morphs = list(motion.get("morphs") or ())
    buf.extend(struct.pack("<I", len(morphs)))
    for m in morphs:
        w = float(m.get("weight", 0.0))
        _check_finite((w,), "morph")
        buf.extend(_encode_cp932(m.get("name", ""), 15))
        buf.extend(struct.pack("<If", max(0, int(m.get("frame", 0))), w))

    cameras = list(motion.get("cameras") or ())
    buf.extend(struct.pack("<I", len(cameras)))
    for c in cameras:
        loc = c.get("location", (0.0, 0.0, 0.0))
        rot = c.get("rotation", (0.0, 0.0, 0.0))
        dist = float(c.get("distance", -45.0))
        _check_finite((dist, loc[0], loc[1], loc[2], rot[0], rot[1], rot[2]), "camera")
        buf.extend(struct.pack(
            "<If6f",
            max(0, int(c.get("frame", 0))),
            dist,
            float(loc[0]), float(loc[1]), float(loc[2]),
            float(rot[0]), float(rot[1]), float(rot[2]),
        ))
        buf.extend(encode_camera_interp(c.get("interp")))
        buf.extend(struct.pack("<IB", max(1, int(c.get("fov", 30))), 1 if c.get("orthographic") else 0))

    lights = list(motion.get("lights") or ())
    buf.extend(struct.pack("<I", len(lights)))
    for lt in lights:
        col = lt.get("color", (0.6, 0.6, 0.6))
        drc = lt.get("direction", (-0.5, -1.0, 0.5))
        _check_finite((col[0], col[1], col[2], drc[0], drc[1], drc[2]), "light")
        buf.extend(struct.pack(
            "<I6f",
            max(0, int(lt.get("frame", 0))),
            float(col[0]), float(col[1]), float(col[2]),
            float(drc[0]), float(drc[1]), float(drc[2]),
        ))

    shadows = list(motion.get("shadows") or ())
    buf.extend(struct.pack("<I", len(shadows)))
    for sh in shadows:
        dist = float(sh.get("distance", 0.0))
        _check_finite((dist,), "self_shadow")
        buf.extend(struct.pack(
            "<IBf", max(0, int(sh.get("frame", 0))), int(sh.get("mode", 0)) & 0xFF, dist,
        ))

    props = list(motion.get("properties") or ())
    buf.extend(struct.pack("<I", len(props)))
    for pr in props:
        ik_states = list(pr.get("ik_states") or ())
        buf.extend(struct.pack("<IBI", max(0, int(pr.get("frame", 0))), 1 if pr.get("visible", True) else 0, len(ik_states)))
        for st in ik_states:
            buf.extend(_encode_cp932(st.get("name", ""), 20))
            buf.extend(struct.pack("<B", 1 if st.get("enabled", True) else 0))

    return bytes(buf)


def _decode_vpd_text(raw):
    """Decode VPD bytes: honour UTF-8 BOM or valid strict UTF-8 before falling back to Shift-JIS (CP932)."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp932")
    except UnicodeDecodeError:
        return raw.decode("cp932", errors="replace")


def read_vpd_bytes(data):
    """Parse VPD text bytes into the same dictionary schema as VMD (at frame 0) using a linear-time parser."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise VmdError("VPD input must be bytes")
    if len(data) > MAX_FILE_BYTES:
        raise VmdError("VPD file exceeds size limit")
    text = _decode_vpd_text(bytes(data))
    if VPD_MAGIC not in text[:160]:
        raise VmdError("Invalid VPD header magic")

    lines = []
    for raw_line in text.splitlines():
        stripped = raw_line.split("//", 1)[0].strip()
        if stripped:
            lines.append(stripped)
    model_name = lines[1].rstrip(";") if len(lines) > 1 and not lines[1].startswith(("Bone", "Morph")) else ""

    bones = []
    morphs = []
    i = 0
    n = len(lines)
    while i < n:
        ln = lines[i]
        is_bone = ln.startswith("Bone") and "{" in ln
        is_morph = ln.startswith("Morph") and "{" in ln
        if is_bone or is_morph:
            prefix, rest = ln.split("{", 1)
            suffix = prefix[4:] if is_bone else prefix[5:]
            if not suffix.strip().isdigit():
                i += 1
                continue
            item_name = rest.strip()
            body = []
            closed = False
            i += 1
            while i < n:
                cur = lines[i]
                i += 1
                if cur == "}" or cur.endswith("}"):
                    before = cur[:-1].strip()
                    if before:
                        body.append(before)
                    closed = True
                    break
                body.append(cur)
            if not closed:
                raise VmdError("Unclosed VPD block for %r" % item_name)
            stmts = [s.strip() for s in " ".join(body).split(";") if s.strip()]
            if is_bone:
                if len(stmts) < 2:
                    raise VmdError("Incomplete VPD bone block for %r" % item_name)
                try:
                    tparts = [float(p.strip()) for p in stmts[0].split(",")]
                    qparts = [float(p.strip()) for p in stmts[1].split(",")]
                except ValueError as exc:
                    raise VmdError("Invalid VPD numeric value for bone %r" % item_name) from exc
                if len(tparts) != 3 or len(qparts) != 4:
                    raise VmdError("Invalid VPD transform tuple for bone %r" % item_name)
                _check_finite(tparts + qparts, "vpd_bone")
                bones.append({
                    "name": item_name,
                    "frame": 0,
                    "location": (tparts[0], tparts[1], tparts[2]),
                    "rotation": (qparts[0], qparts[1], qparts[2], qparts[3]),
                    "interp": DEFAULT_BONE_INTERP,
                })
            else:
                if len(stmts) < 1:
                    raise VmdError("Incomplete VPD morph block for %r" % item_name)
                try:
                    weight = float(stmts[0])
                except ValueError as exc:
                    raise VmdError("Invalid VPD weight for morph %r" % item_name) from exc
                _check_finite((weight,), "vpd_morph")
                morphs.append({"name": item_name, "frame": 0, "weight": weight})
            continue
        i += 1

    return {
        "version": 0,
        "model_name": model_name,
        "bones": bones,
        "morphs": morphs,
        "cameras": [],
        "lights": [],
        "shadows": [],
        "properties": [],
    }


def write_vpd_bytes(pose):
    """Serialize a pose dict into Shift-JIS VPD text bytes."""
    model_name = str(pose.get("model_name") or "Angelo.osm")
    bones = list(pose.get("bones") or ())
    morphs = list(pose.get("morphs") or ())
    lines = [
        VPD_MAGIC,
        "",
        f"{model_name};\t\t// Model file",
        f"{len(bones)};\t\t\t// Bone count",
        "",
    ]
    for idx, b in enumerate(bones):
        loc = b.get("location", (0.0, 0.0, 0.0))
        rot = b.get("rotation", (0.0, 0.0, 0.0, 1.0))
        _check_finite((loc[0], loc[1], loc[2], rot[0], rot[1], rot[2], rot[3]), "vpd_bone")
        lines.append(f"Bone{idx}{{{b.get('name', '')}")
        lines.append(f"  {float(loc[0]):.6f},{float(loc[1]):.6f},{float(loc[2]):.6f};")
        lines.append(f"  {float(rot[0]):.6f},{float(rot[1]):.6f},{float(rot[2]):.6f},{float(rot[3]):.6f};")
        lines.append("}")
        lines.append("")
    for idx, m in enumerate(morphs):
        w = float(m.get("weight", 0.0))
        _check_finite((w,), "vpd_morph")
        lines.append(f"Morph{idx}{{{m.get('name', '')}")
        lines.append(f"  {w:.6f};")
        lines.append("}")
        lines.append("")
    return "\r\n".join(lines).encode("cp932", errors="replace")


def read_file(path):
    """Read a ``.vmd`` or ``.vpd`` file from disk with atomic bounded reads."""
    if not os.path.isfile(path):
        raise VmdError("Motion file does not exist")
    with open(path, "rb") as handle:
        data = handle.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise VmdError("Motion file exceeds %d MB limit" % (MAX_FILE_BYTES // (1024 * 1024)))
    if str(path).lower().endswith(".vpd") or data[:64].lstrip(b"\xef\xbb\xbf").startswith(VPD_MAGIC.encode("ascii")):
        return read_vpd_bytes(data)
    return read_vmd_bytes(data)
