# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Binary GLB 2.0 container parser, serializer, accessor I/O, and buffer compaction (NO_NUMPY_OK, no Blender)."""

import json
import struct

GLB_MAGIC = b"glTF"
GLB_VERSION = 2
CHUNK_JSON = b"JSON"
CHUNK_BIN = b"BIN\x00"
TYPE_COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
UNSUPPORTED_MESH_EXTS = frozenset({
    "KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_mesh_quantization",
})


def parse_glb(data):
    """Strictly parse GLB 2.0 bytes into ``(doc_dict, bytearray_bin)``."""
    if len(data) < 20 or data[:4] != GLB_MAGIC:
        raise ValueError("Not a valid GLB 2.0 file (missing glTF magic)")
    version, total_len = struct.unpack_from("<II", data, 4)
    if version != GLB_VERSION or total_len != len(data) or (total_len % 4) != 0:
        raise ValueError(f"Invalid GLB header (version={version}, length={total_len}, actual={len(data)})")
    offset, doc, bin_chunk, has_bin = 12, None, bytearray(), False
    chunk_index = 0
    while offset < total_len:
        if offset + 8 > total_len:
            raise ValueError("Truncated GLB chunk header")
        chunk_len, chunk_type = struct.unpack_from("<I4s", data, offset)
        offset += 8
        if (chunk_len % 4) != 0 or offset + chunk_len > total_len:
            raise ValueError(f"Invalid GLB chunk length {chunk_len} at offset {offset - 8}")
        chunk_bytes = data[offset:offset + chunk_len]
        offset += chunk_len
        if chunk_index == 0 and chunk_type != CHUNK_JSON:
            raise ValueError("First GLB chunk must be JSON")
        if chunk_type == CHUNK_JSON:
            if doc is not None:
                raise ValueError("Duplicate GLB JSON chunk")
            doc = json.loads(chunk_bytes.decode("utf-8"))
        elif chunk_type == CHUNK_BIN:
            if has_bin:
                raise ValueError("Duplicate GLB BIN chunk")
            bin_chunk = bytearray(chunk_bytes)
            has_bin = True
        chunk_index += 1
    if not isinstance(doc, dict):
        raise ValueError("GLB contains no valid JSON chunk")
    return doc, bin_chunk


def build_glb(doc, bin_data):
    """Serialize ``(doc_dict, bin_bytes)`` into a spec-compliant 4-byte aligned GLB 2.0 ``bytes`` payload."""
    bin_bytes = bytes(bin_data)
    if bin_bytes:
        pad_b = (-len(bin_bytes)) & 3
        if pad_b:
            bin_bytes += b"\x00" * pad_b
        buffers = doc.setdefault("buffers", [{}])
        if not buffers:
            buffers.append({})
        buffers[0]["byteLength"] = len(bin_bytes)
        buffers[0].pop("uri", None)

    json_bytes = json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    pad_j = (-len(json_bytes)) & 3
    if pad_j:
        json_bytes += b" " * pad_j

    total = 12 + 8 + len(json_bytes) + (8 + len(bin_bytes) if bin_bytes else 0)
    out = bytearray(total)
    struct.pack_into("<4sII", out, 0, GLB_MAGIC, GLB_VERSION, total)
    struct.pack_into("<I4s", out, 12, len(json_bytes), CHUNK_JSON)
    pos = 20
    out[pos:pos + len(json_bytes)] = json_bytes
    pos += len(json_bytes)
    if bin_bytes:
        struct.pack_into("<I4s", out, pos, len(bin_bytes), CHUNK_BIN)
        pos += 8
        out[pos:pos + len(bin_bytes)] = bin_bytes
    return bytes(out)


def append_buffer_view(doc, bin_data, payload, target=None):
    pad = (-len(bin_data)) & 3
    if pad:
        bin_data.extend(b"\x00" * pad)
    offset = len(bin_data)
    bin_data.extend(payload)
    views = doc.setdefault("bufferViews", [])
    view = {"buffer": 0, "byteOffset": offset, "byteLength": len(payload)}
    if target is not None:
        view["target"] = int(target)
    idx = len(views)
    views.append(view)
    return idx


def append_image_bytes(doc, bin_data, raw_bytes, mime_type="image/png", name="Image", *, sampler=None):
    """Embed raw PNG/JPEG bytes into GLB and return ``(image_idx, texture_idx)``."""
    bv_idx = append_buffer_view(doc, bin_data, raw_bytes)
    images = doc.setdefault("images", [])
    img_idx = len(images)
    images.append({"bufferView": bv_idx, "mimeType": mime_type, "name": name})
    samplers = doc.setdefault("samplers", [])
    if isinstance(sampler, dict) and sampler:
        samp_idx = None
        for si, existing in enumerate(samplers):
            if existing == sampler:
                samp_idx = si
                break
        if samp_idx is None:
            samp_idx = len(samplers)
            samplers.append(dict(sampler))
    else:
        if not samplers:
            samplers.append({"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497})
        samp_idx = 0
    textures = doc.setdefault("textures", [])
    tex_idx = len(textures)
    textures.append({"sampler": samp_idx, "source": img_idx})
    return img_idx, tex_idx


def extract_glb_image_bytes(doc, bin_data, img_index):
    """Extract embedded ``(raw_bytes, mime_type, name)`` for glTF image index ``img_index``, or ``None``."""
    images = doc.get("images") or ()
    views = doc.get("bufferViews") or ()
    if not (isinstance(img_index, int) and not isinstance(img_index, bool) and 0 <= img_index < len(images)):
        return None
    img = images[img_index]
    bv_idx = img.get("bufferView")
    if not (isinstance(bv_idx, int) and not isinstance(bv_idx, bool) and 0 <= bv_idx < len(views)):
        return None
    bv = views[bv_idx]
    off = int(bv.get("byteOffset", 0))
    length = int(bv.get("byteLength", 0))
    if off < 0 or length <= 0 or off + length > len(bin_data):
        return None
    mime = str(img.get("mimeType") or "image/png")
    name = str(img.get("name") or f"VRM_Image_{img_index}")
    return bytes(bin_data[off:off + length]), mime, name


def extract_glb_texture_bytes(doc, bin_data, tex_index):
    """Extract embedded ``(raw_bytes, mime_type, name)`` for glTF texture index ``tex_index``, or ``None``."""
    textures = doc.get("textures") or ()
    if not (isinstance(tex_index, int) and not isinstance(tex_index, bool) and 0 <= tex_index < len(textures)):
        return None
    img_idx = textures[tex_index].get("source")
    res = extract_glb_image_bytes(doc, bin_data, img_idx)
    if res is None:
        return None
    raw, mime, name = res
    if name.startswith("VRM_Image_"):
        name = f"VRM_Texture_{tex_index}"
    return raw, mime, name


_COMPONENT_META = {
    5120: ("b", 1, 127.0, True),     # BYTE (signed int8)
    5121: ("B", 1, 255.0, False),    # UNSIGNED_BYTE (uint8)
    5122: ("h", 2, 32767.0, True),   # SHORT (signed int16)
    5123: ("H", 2, 65535.0, False),  # UNSIGNED_SHORT (uint16)
    5125: ("I", 4, 1.0, False),      # UNSIGNED_INT
    5126: ("f", 4, 1.0, False),      # FLOAT
}


def _decode_row(row, ctype, normalized):
    if ctype == 5126:
        return tuple(float(v) for v in row)
    if normalized:
        _, _, denom, is_signed = _COMPONENT_META[ctype]
        if is_signed:
            return tuple(max(-1.0, float(v) / denom) for v in row)
        return tuple(float(v) / denom for v in row)
    return tuple(float(v) for v in row)


def read_accessor_floats(doc, bin_data, acc_idx):
    """Read a glTF FLOAT or (normalized) integer accessor as a list of float tuples with bounds checking."""
    accessors = doc.get("accessors") or ()
    if not (isinstance(acc_idx, int) and not isinstance(acc_idx, bool) and 0 <= acc_idx < len(accessors)):
        raise ValueError(f"Accessor index {acc_idx!r} out of range")
    acc = accessors[acc_idx]
    ctype = int(acc.get("componentType", -1))
    if ctype not in _COMPONENT_META:
        raise ValueError(f"Unsupported accessor componentType={ctype}")
    code, csize, _denom, _signed = _COMPONENT_META[ctype]
    normalized = bool(acc.get("normalized", False))
    acc_type = acc.get("type")
    if acc_type not in TYPE_COMPONENTS:
        raise ValueError(f"Unsupported accessor type={acc_type!r}")
    width = TYPE_COMPONENTS[acc_type]
    count = int(acc.get("count", 0))
    if count < 0:
        raise ValueError(f"Negative accessor count={count}")
    elem_bytes = width * csize
    fmt = "<" + (code * width)
    views = doc.get("bufferViews") or ()
    if "bufferView" in acc:
        bv_i = acc["bufferView"]
        if not (isinstance(bv_i, int) and not isinstance(bv_i, bool) and 0 <= bv_i < len(views)):
            raise ValueError(f"Accessor bufferView {bv_i!r} out of range")
        bv = views[bv_i]
        bv_off = int(bv.get("byteOffset", 0))
        bv_len = int(bv.get("byteLength", 0))
        acc_off = int(acc.get("byteOffset", 0))
        if bv_off < 0 or bv_len < 0 or acc_off < 0 or bv_off + bv_len > len(bin_data):
            raise ValueError(f"bufferView {bv_i} exceeds BIN chunk bounds")
        base = bv_off + acc_off
        stride = int(bv.get("byteStride") or elem_bytes)
        if stride < elem_bytes:
            raise ValueError(f"Invalid byteStride {stride} < element size {elem_bytes}")
        need_end = base + (count - 1) * stride + elem_bytes if count > 0 else base
        if need_end > bv_off + bv_len or need_end > len(bin_data):
            raise ValueError(f"Accessor {acc_idx} read range [{base}, {need_end}) exceeds bufferView bounds")
        if stride == elem_bytes:
            raw_iter = struct.iter_unpack(fmt, memoryview(bin_data)[base:base + count * elem_bytes])
            vals = list(raw_iter) if ctype == 5126 else [_decode_row(r, ctype, normalized) for r in raw_iter]
        else:
            vals = [
                struct.unpack_from(fmt, bin_data, base + i * stride) if ctype == 5126
                else _decode_row(struct.unpack_from(fmt, bin_data, base + i * stride), ctype, normalized)
                for i in range(count)
            ]
    else:
        vals = [(0.0,) * width] * count
    sparse = acc.get("sparse")
    if sparse:
        sp_count = int(sparse.get("count", 0))
        if sp_count > 0:
            idx_obj, val_obj = sparse["indices"], sparse["values"]
            ibv = views[idx_obj["bufferView"]]
            ioff = int(ibv.get("byteOffset", 0)) + int(idx_obj.get("byteOffset", 0))
            ifmt = {5121: "<B", 5123: "<H", 5125: "<I"}[int(idx_obj["componentType"])]
            isz = struct.calcsize(ifmt)
            vbv = views[val_obj["bufferView"]]
            voff = int(vbv.get("byteOffset", 0)) + int(val_obj.get("byteOffset", 0))
            vstride = int(vbv.get("byteStride") or elem_bytes)
            if ioff < 0 or ioff + sp_count * isz > len(bin_data):
                raise ValueError(f"Sparse indices on accessor {acc_idx} exceed BIN chunk")
            if voff < 0 or voff + (sp_count - 1) * vstride + elem_bytes > len(bin_data):
                raise ValueError(f"Sparse values on accessor {acc_idx} exceed BIN chunk")
            for k in range(sp_count):
                vi = struct.unpack_from(ifmt, bin_data, ioff + k * isz)[0]
                if 0 <= vi < count:
                    raw_r = struct.unpack_from(fmt, bin_data, voff + k * vstride)
                    vals[vi] = raw_r if ctype == 5126 else _decode_row(raw_r, ctype, normalized)
    return vals


def _prune_accessors(doc):
    """Prune unreferenced accessors and remap indices across meshes, skins, and animations."""
    accessors = doc.get("accessors") or []
    if not accessors:
        return
    used = set()
    for mesh in doc.get("meshes") or ():
        for prim in mesh.get("primitives") or ():
            if "indices" in prim:
                used.add(prim["indices"])
            for ai in (prim.get("attributes") or {}).values():
                used.add(ai)
            for tgt in prim.get("targets") or ():
                for ai in tgt.values():
                    used.add(ai)
    for skin in doc.get("skins") or ():
        if "inverseBindMatrices" in skin:
            used.add(skin["inverseBindMatrices"])
    for anim in doc.get("animations") or ():
        for samp in anim.get("samplers") or ():
            if "input" in samp:
                used.add(samp["input"])
            if "output" in samp:
                used.add(samp["output"])

    if len(used) == len(accessors):
        return
    new_accs, remap = [], {}
    for old_i in sorted(used):
        if 0 <= old_i < len(accessors):
            remap[old_i] = len(new_accs)
            new_accs.append(accessors[old_i])
    for mesh in doc.get("meshes") or ():
        for prim in mesh.get("primitives") or ():
            if "indices" in prim and prim["indices"] in remap:
                prim["indices"] = remap[prim["indices"]]
            for k, ai in list((prim.get("attributes") or {}).items()):
                if ai in remap:
                    prim["attributes"][k] = remap[ai]
            for tgt in prim.get("targets") or ():
                for k, ai in list(tgt.items()):
                    if ai in remap:
                        tgt[k] = remap[ai]
    for skin in doc.get("skins") or ():
        if "inverseBindMatrices" in skin and skin["inverseBindMatrices"] in remap:
            skin["inverseBindMatrices"] = remap[skin["inverseBindMatrices"]]
    for anim in doc.get("animations") or ():
        for samp in anim.get("samplers") or ():
            if "input" in samp and samp["input"] in remap:
                samp["input"] = remap[samp["input"]]
            if "output" in samp and samp["output"] in remap:
                samp["output"] = remap[samp["output"]]
    doc["accessors"] = new_accs


def compact_glb_buffers(doc, bin_data):
    """Prune unreferenced accessors, then rebuild ``bufferViews`` and ``bin_data`` 4-byte aligned."""
    _prune_accessors(doc)
    views = doc.get("bufferViews") or []
    if not views:
        return doc, bin_data
    used = set()
    for acc in doc.get("accessors") or ():
        if "bufferView" in acc:
            used.add(acc["bufferView"])
        for part in ("indices", "values"):
            sp = (acc.get("sparse") or {}).get(part)
            if sp and "bufferView" in sp:
                used.add(sp["bufferView"])
    for img in doc.get("images") or ():
        if "bufferView" in img:
            used.add(img["bufferView"])

    new_views, new_bin, remap = [], bytearray(), {}
    for old_i in sorted(used):
        if not (0 <= old_i < len(views)):
            continue
        bv = dict(views[old_i])
        off, length = int(bv.get("byteOffset", 0)), int(bv["byteLength"])
        pad = (-len(new_bin)) & 3
        if pad:
            new_bin.extend(b"\x00" * pad)
        bv["buffer"], bv["byteOffset"] = 0, len(new_bin)
        new_bin.extend(bin_data[off:off + length])
        remap[old_i] = len(new_views)
        new_views.append(bv)

    for acc in doc.get("accessors") or ():
        if "bufferView" in acc:
            acc["bufferView"] = remap[acc["bufferView"]]
        for part in ("indices", "values"):
            sp = (acc.get("sparse") or {}).get(part)
            if sp and "bufferView" in sp:
                sp["bufferView"] = remap[sp["bufferView"]]
    for img in doc.get("images") or ():
        if "bufferView" in img:
            img["bufferView"] = remap[img["bufferView"]]

    doc["bufferViews"] = new_views
    if doc.get("buffers"):
        doc["buffers"][0]["byteLength"] = len(new_bin)
    return doc, new_bin
