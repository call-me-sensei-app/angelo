# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python MikuMikuDance PMX 2.0 binary writer, full-EOF read-back verifier, and Japanese bone table (NO_NUMPY_OK)."""

import os
import re
import struct

PMX_MAGIC = b"PMX "
PMX_VERSION = 2.0

VRM_TO_MMD_BONE = {
    "hips": ("下半身", "lower body"), "spine": ("上半身", "upper body"), "chest": ("上半身2", "upper body2"),
    "neck": ("首", "neck"), "head": ("頭", "head"), "leftEye": ("左目", "eye_L"), "rightEye": ("右目", "eye_R"),
    "leftShoulder": ("左肩", "shoulder_L"), "leftUpperArm": ("左腕", "arm_L"),
    "leftLowerArm": ("左ひじ", "elbow_L"), "leftHand": ("左手首", "wrist_L"),
    "rightShoulder": ("右肩", "shoulder_R"), "rightUpperArm": ("右腕", "arm_R"),
    "rightLowerArm": ("右ひじ", "elbow_R"), "rightHand": ("右手首", "wrist_R"),
    "leftUpperLeg": ("左足", "leg_L"), "leftLowerLeg": ("左ひざ", "knee_L"),
    "leftFoot": ("左足首", "ankle_L"), "leftToes": ("左つま先", "toe_L"),
    "rightUpperLeg": ("右足", "leg_R"), "rightLowerLeg": ("右ひざ", "knee_R"),
    "rightFoot": ("右足首", "ankle_R"), "rightToes": ("右つま先", "toe_R"),
    "leftThumbMetacarpal": ("左親指０", "thumb0_L"), "leftThumbProximal": ("左親指１", "thumb1_L"),
    "leftThumbDistal": ("左親指２", "thumb2_L"),
    "leftIndexProximal": ("左人指１", "index1_L"), "leftIndexIntermediate": ("左人指２", "index2_L"),
    "leftIndexDistal": ("左人指３", "index3_L"),
    "leftMiddleProximal": ("左中指１", "middle1_L"), "leftMiddleIntermediate": ("左中指２", "middle2_L"),
    "leftMiddleDistal": ("左中指３", "middle3_L"),
    "leftRingProximal": ("左薬指１", "ring1_L"), "leftRingIntermediate": ("左薬指２", "ring2_L"),
    "leftRingDistal": ("左薬指３", "ring3_L"),
    "leftLittleProximal": ("左小指１", "pinky1_L"), "leftLittleIntermediate": ("左小指２", "pinky2_L"),
    "leftLittleDistal": ("左小指３", "pinky3_L"),
    "rightThumbMetacarpal": ("右親指０", "thumb0_R"), "rightThumbProximal": ("右親指１", "thumb1_R"),
    "rightThumbDistal": ("右親指２", "thumb2_R"),
    "rightIndexProximal": ("右人指１", "index1_R"), "rightIndexIntermediate": ("右人指２", "index2_R"),
    "rightIndexDistal": ("右人指３", "index3_R"),
    "rightMiddleProximal": ("右中指１", "middle1_R"), "rightMiddleIntermediate": ("右中指２", "middle2_R"),
    "rightMiddleDistal": ("右中指３", "middle3_R"),
    "rightRingProximal": ("右薬指１", "ring1_R"), "rightRingIntermediate": ("右薬指２", "ring2_R"),
    "rightRingDistal": ("右薬指３", "ring3_R"),
    "rightLittleProximal": ("右小指１", "pinky1_R"), "rightLittleIntermediate": ("右小指２", "pinky2_R"),
    "rightLittleDistal": ("右小指３", "pinky3_R"),
}


def _pack_text(text):
    raw = str(text or "").encode("utf-16-le")
    return struct.pack("<i", len(raw)) + raw


def _idx_size(count, signed=True):
    if signed:
        return 1 if count < 127 else (2 if count < 32767 else 4)
    return 1 if count <= 255 else (2 if count <= 65535 else 4)


def _pack_idx(val, size, signed=True):
    return struct.pack({1: "<b" if signed else "<B", 2: "<h" if signed else "<H", 4: "<i"}[size], int(val))


def _morph_panel(name):
    """Classify a shape-key/morph name into MMD panel (1=Brow, 2=Eye, 3=Mouth, 4=Other) with word boundaries."""
    raw = str(name or "")
    spaced = re.sub(r"([a-z])([A-Z])", r"\1_\2", raw)
    tokens = set(re.findall(r"[a-z]+", spaced.lower()))
    if "brow" in tokens or "眉" in raw:
        return 1
    if (tokens & {"eye", "eyes", "blink", "wink"}) or any(k in raw for k in ("目", "まばたき", "ウィンク")):
        return 2
    if (tokens & {"mouth", "jaw", "tongue", "mth", "aa", "ih", "ou", "ee", "oh", "a", "i", "u", "e", "o"}) or any(
        k in raw for k in ("あ", "い", "う", "え", "お", "口")
    ):
        return 3
    return 4


def build_pmx_bytes(model_data):
    """Serialize plain ``model_data`` dictionary into exact PMX 2.0 binary bytes."""
    verts, faces = model_data["vertices"], model_data["faces"]
    textures = model_data.get("textures") or []
    materials = model_data.get("materials") or []
    bones = model_data.get("bones") or [{"name": "センター", "name_en": "center", "pos": (0.0, 0.0, 0.0), "parent": -1, "tail": (0.0, 1.0, 0.0)}]
    morphs = model_data.get("morphs") or []

    v_sz, t_sz, m_sz = _idx_size(len(verts), False), _idx_size(len(textures), True), _idx_size(len(materials), True)
    b_sz, mo_sz, r_sz = _idx_size(len(bones), True), _idx_size(len(morphs), True), 1

    buf = bytearray()
    buf.extend(PMX_MAGIC)
    buf.extend(struct.pack("<fB8B", PMX_VERSION, 8, 0, 0, v_sz, t_sz, m_sz, b_sz, mo_sz, r_sz))
    buf.extend(_pack_text(model_data.get("name", "Avatar")))
    buf.extend(_pack_text(model_data.get("name_en", model_data.get("name", "Avatar"))))
    buf.extend(_pack_text(model_data.get("comment", "Exported by Angelo 3.0.0")))
    buf.extend(_pack_text(model_data.get("comment_en", "Exported by Angelo 3.0.0")))

    buf.extend(struct.pack("<i", len(verts)))
    for v in verts:
        px, py, pz = v["pos"]
        nx, ny, nz = v["normal"]
        u, vt = v["uv"]
        buf.extend(struct.pack("<3f3f2f", px, py, pz, nx, ny, nz, u, vt))
        weights = v.get("weights") or ((0, 1.0),)
        if len(weights) == 1:
            buf.append(0)
            buf.extend(_pack_idx(weights[0][0], b_sz, True))
        elif len(weights) == 2:
            buf.append(1)
            buf.extend(_pack_idx(weights[0][0], b_sz, True))
            buf.extend(_pack_idx(weights[1][0], b_sz, True))
            buf.extend(struct.pack("<f", weights[0][1]))
        else:
            buf.append(2)
            padded = list(weights[:4]) + [(-1, 0.0)] * max(0, 4 - len(weights))
            for bi, _w in padded:
                buf.extend(_pack_idx(bi, b_sz, True))
            for _bi, w in padded:
                buf.extend(struct.pack("<f", w))
        buf.extend(struct.pack("<f", float(v.get("edge_scale", 1.0))))

    buf.extend(struct.pack("<i", len(faces)))
    for vi in faces:
        buf.extend(_pack_idx(vi, v_sz, False))

    buf.extend(struct.pack("<i", len(textures)))
    for tex in textures:
        buf.extend(_pack_text(tex))

    buf.extend(struct.pack("<i", len(materials)))
    for mat in materials:
        buf.extend(_pack_text(mat["name"]))
        buf.extend(_pack_text(mat.get("name_en", mat["name"])))
        d = mat["diffuse"]
        s = mat.get("specular", (0.2, 0.2, 0.2))
        a = mat.get("ambient", (0.4, 0.4, 0.4))
        ec = mat.get("edge_color", (0.05, 0.04, 0.06, 1.0))
        buf.extend(struct.pack("<4f3ff3fB4ff", d[0], d[1], d[2], d[3], s[0], s[1], s[2],
                               float(mat.get("shininess", 5.0)), a[0], a[1], a[2], 0x1F,
                               ec[0], ec[1], ec[2], ec[3], float(mat.get("edge_size", 1.0))))
        buf.extend(_pack_idx(mat.get("texture_index", -1), t_sz, True))
        buf.extend(_pack_idx(-1, t_sz, True))
        buf.extend(b"\x00\x01\x00")
        buf.extend(_pack_text(""))
        buf.extend(struct.pack("<i", int(mat["face_index_count"])))

    buf.extend(struct.pack("<i", len(bones)))
    for bone in bones:
        buf.extend(_pack_text(bone["name"]))
        buf.extend(_pack_text(bone.get("name_en", bone["name"])))
        buf.extend(struct.pack("<3f", *bone["pos"]))
        buf.extend(_pack_idx(bone.get("parent", -1), b_sz, True))
        buf.extend(struct.pack("<iH3f", 0, 0x001E, *bone.get("tail", (0.0, 0.5, 0.0))))

    buf.extend(struct.pack("<i", len(morphs)))
    for mo in morphs:
        buf.extend(_pack_text(mo["name"]))
        buf.extend(_pack_text(mo.get("name_en", mo["name"])))
        buf.append(int(mo.get("panel", _morph_panel(mo["name"]))))
        buf.append(1)
        offsets = mo["offsets"]
        buf.extend(struct.pack("<i", len(offsets)))
        for vi, dx, dy, dz in offsets:
            buf.extend(_pack_idx(vi, v_sz, False))
            buf.extend(struct.pack("<3f", dx, dy, dz))

    frames = [
        ("Root", "Root", 1, [(0, 0)]),
        ("表情", "Exp", 1, [(1, i) for i in range(len(morphs))]),
        ("体", "Body", 0, [(0, i) for i in range(1, len(bones))]),
    ]
    buf.extend(struct.pack("<i", len(frames)))
    for jp, en, special, items in frames:
        buf.extend(_pack_text(jp))
        buf.extend(_pack_text(en))
        buf.append(special)
        buf.extend(struct.pack("<i", len(items)))
        for kind, idx in items:
            buf.append(kind)
            buf.extend(_pack_idx(idx, b_sz if kind == 0 else mo_sz, True))
    buf.extend(struct.pack("<ii", 0, 0))
    return bytes(buf)


def verify_pmx_file(filepath):
    """Parse and verify a written ``.pmx`` 2.0 binary file through morphs, display frames, rigid bodies, joints, and EOF."""
    issues = []
    stats = {"vertices": 0, "triangles": 0, "materials": 0, "bones": 0, "morphs": 0}
    try:
        with open(filepath, "rb") as fh:
            data = fh.read()
        if len(data) < 21 or data[:4] != PMX_MAGIC:
            raise ValueError("Missing PMX magic header")
        ver, g_len = struct.unpack_from("<fB", data, 4)
        if abs(ver - 2.0) > 0.15 or g_len < 8:
            raise ValueError(f"Unsupported PMX version {ver}")
        enc, add_uv, v_sz, t_sz, m_sz, b_sz, mo_sz, r_sz = struct.unpack_from("<8B", data, 9)
        pos = 9 + g_len

        def ensure(nbytes):
            if pos + nbytes > len(data):
                raise ValueError(f"Unexpected EOF at byte {pos} (need {nbytes} bytes)")

        def read_i32():
            nonlocal pos
            ensure(4)
            v = struct.unpack_from("<i", data, pos)[0]
            pos += 4
            return v

        def read_text():
            nonlocal pos
            n = read_i32()
            if n < 0:
                raise ValueError(f"Negative PMX text length {n}")
            ensure(n)
            s = data[pos:pos + n].decode("utf-16-le" if enc == 0 else "utf-8", errors="replace")
            pos += n
            return s

        def read_idx(sz, signed=True):
            nonlocal pos
            ensure(sz)
            v = struct.unpack_from({1: "<b" if signed else "<B", 2: "<h" if signed else "<H", 4: "<i"}[sz], data, pos)[0]
            pos += sz
            return v

        for _ in range(4):
            read_text()
        nv = read_i32()
        stats["vertices"] = nv
        for _ in range(nv):
            ensure(32 + add_uv * 16 + 1)
            pos += 32 + add_uv * 16
            wt = data[pos]; pos += 1
            if wt not in (0, 1, 2, 3):
                raise ValueError(f"Unsupported PMX vertex weight type {wt}")
            skip = {0: b_sz, 1: b_sz * 2 + 4, 2: b_sz * 4 + 16, 3: b_sz * 2 + 40}[wt] + 4
            ensure(skip)
            pos += skip

        nf = read_i32()
        if nf % 3 != 0:
            issues.append({"code": "pmx_face_count", "severity": "error", "message": "Face count not divisible by 3"})
        stats["triangles"] = nf // 3
        bad_face = False
        for _ in range(nf):
            vi = read_idx(v_sz, False)
            if not bad_face and not (0 <= vi < nv):
                issues.append({"code": "pmx_face_oob", "severity": "error", "message": "Face index out of range"})
                bad_face = True

        nt = read_i32()
        for _ in range(nt):
            read_text()

        nm = read_i32()
        stats["materials"] = nm
        mat_sum = 0
        for _ in range(nm):
            read_text(); read_text()
            ensure(44 + 1 + 20 + t_sz * 2 + 2)
            pos += 44 + 1 + 20 + t_sz * 2 + 2
            step = 1 if data[pos - 1] == 1 else t_sz
            ensure(step)
            pos += step
            read_text()
            mat_sum += read_i32()
        if mat_sum != nf:
            issues.append({"code": "pmx_mat_faces", "severity": "error", "message": "Material face counts mismatch"})

        nb = read_i32()
        stats["bones"] = nb
        for _ in range(nb):
            read_text(); read_text()
            ensure(12 + b_sz + 4 + 2)
            pos += 12 + b_sz + 4
            flags = struct.unpack_from("<H", data, pos)[0]; pos += 2
            step = b_sz if (flags & 0x0001) else 12
            ensure(step); pos += step
            if flags & (0x0100 | 0x0200):
                ensure(b_sz + 4); pos += b_sz + 4
            if flags & 0x0400:
                ensure(12); pos += 12
            if flags & 0x0800:
                ensure(24); pos += 24
            if flags & 0x2000:
                ensure(4); pos += 4
            if flags & 0x0020:
                ensure(b_sz + 8); pos += b_sz + 8
                ik_n = read_i32()
                for _ in range(ik_n):
                    ensure(b_sz + 1); pos += b_sz
                    lim = data[pos]; pos += 1
                    if lim:
                        ensure(24); pos += 24

        nmo = read_i32()
        stats["morphs"] = nmo
        bad_mo = False
        for _ in range(nmo):
            read_text(); read_text()
            ensure(2)
            _panel, mtype = data[pos], data[pos + 1]; pos += 2
            ocount = read_i32()
            if mtype == 1:
                for _ in range(ocount):
                    vi = read_idx(v_sz, False)
                    ensure(12); pos += 12
                    if not bad_mo and not (0 <= vi < nv):
                        issues.append({"code": "pmx_morph_vert_oob", "severity": "error", "message": "Morph vertex index OOB"})
                        bad_mo = True
            else:
                stride = {0: mo_sz + 4, 2: b_sz + 28, 3: v_sz + 16, 4: v_sz + 16, 5: v_sz + 16,
                          6: v_sz + 16, 7: v_sz + 16, 8: m_sz + 113}.get(mtype)
                if stride is None:
                    raise ValueError(f"Unsupported PMX morph type {mtype}")
                ensure(ocount * stride); pos += ocount * stride

        nfr = read_i32()
        for _ in range(nfr):
            read_text(); read_text()
            ensure(1); pos += 1
            icount = read_i32()
            for _ in range(icount):
                ensure(1); kind = data[pos]; pos += 1
                if kind == 0:
                    bi = read_idx(b_sz, True)
                    if not (0 <= bi < nb):
                        issues.append({"code": "pmx_frame_bone_oob", "severity": "error", "message": "Display frame bone OOB"})
                elif kind == 1:
                    mi = read_idx(mo_sz, True)
                    if not (0 <= mi < nmo):
                        issues.append({"code": "pmx_frame_morph_oob", "severity": "error", "message": "Display frame morph OOB"})
                else:
                    raise ValueError(f"Invalid PMX display frame item kind {kind}")

        nrb = read_i32()
        for _ in range(nrb):
            read_text(); read_text()
            ensure(b_sz + 61); pos += b_sz + 61

        nj = read_i32()
        for _ in range(nj):
            read_text(); read_text()
            ensure(1 + r_sz * 2 + 96); pos += 1 + r_sz * 2 + 96

        if pos != len(data):
            issues.append({"code": "pmx_trailing_bytes", "severity": "error", "message": f"Unexpected {len(data) - pos} trailing bytes"})
    except Exception as exc:
        issues.append({"code": "pmx_parse_error", "severity": "error", "message": str(exc)})
    errors = sum(1 for i in issues if i["severity"] == "error")
    return {"verified": errors == 0, "verdict": "clean" if not issues else ("errors" if errors else "warnings"),
            "bytes": os.path.getsize(filepath) if os.path.isfile(filepath) else 0, "issues": issues, "stats": stats}
