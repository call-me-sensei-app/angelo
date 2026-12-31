# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact VRM skeleton/coordinate/mesh GLB normalizer (NO_NUMPY_OK, no Blender).

Re-exports container I/O helpers from ``vrm_glb_io`` for backwards-compatible imports.
"""

import copy
import math
import struct

from .vrm_glb_io import (  # noqa: F401
    CHUNK_BIN,
    CHUNK_JSON,
    GLB_MAGIC,
    GLB_VERSION,
    TYPE_COMPONENTS,
    UNSUPPORTED_MESH_EXTS,
    append_buffer_view,
    append_image_bytes,
    build_glb,
    compact_glb_buffers,
    extract_glb_image_bytes,
    extract_glb_texture_bytes,
    parse_glb,
    read_accessor_floats,
)
from .vrm_math import (
    compute_world_matrices,
    decompose_mat4,
    is_identity_mat4,
    mat3_det,
    mat3_inv_transpose,
    mat4_from_col_major,
    mat4_identity,
    mat4_inv,
    mat4_mul,
    mat4_rot_y,
    mat4_to_col_major,
    mat4_transform_point,
    mat4_translation,
    node_local_mat4,
)


def _write_vec_accessor(doc, bin_data, acc_idx, tuples_out, target=None, include_minmax=True):
    acc = doc["accessors"][acc_idx]
    width = TYPE_COMPONENTS[acc["type"]]
    buf = bytearray(len(tuples_out) * width * 4)
    fmt = "<" + ("f" * width)
    mins, maxs = [float("inf")] * width, [float("-inf")] * width
    for i, vals in enumerate(tuples_out):
        struct.pack_into(fmt, buf, i * width * 4, *vals)
        if include_minmax:
            for c in range(width):
                v = vals[c]
                if v < mins[c]:
                    mins[c] = v
                if v > maxs[c]:
                    maxs[c] = v
    bv_idx = append_buffer_view(doc, bin_data, buf, target=target)
    new_acc = {
        "bufferView": bv_idx, "byteOffset": 0, "componentType": 5126,
        "count": len(tuples_out), "type": acc["type"],
    }
    if include_minmax and tuples_out:
        new_acc["min"], new_acc["max"] = mins, maxs
    accessors = doc["accessors"]
    new_idx = len(accessors)
    accessors.append(new_acc)
    return new_idx


def _reverse_triangle_indices(doc, bin_data, acc_idx):
    acc = doc["accessors"][acc_idx]
    ctype = int(acc["componentType"])
    fmt = {5121: "<B", 5123: "<H", 5125: "<I"}[ctype]
    isz = struct.calcsize(fmt)
    count = int(acc["count"])
    bv = doc["bufferViews"][acc["bufferView"]]
    base = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    stride = int(bv.get("byteStride") or isz)
    vals = [struct.unpack_from(fmt, bin_data, base + i * stride)[0] for i in range(count)]
    for i in range(0, len(vals) - 2, 3):
        vals[i + 1], vals[i + 2] = vals[i + 2], vals[i + 1]
    buf = bytearray(count * isz)
    for i, v in enumerate(vals):
        struct.pack_into(fmt, buf, i * isz, v)
    bv_idx = append_buffer_view(doc, bin_data, buf, target=34963)
    new_acc = {"bufferView": bv_idx, "byteOffset": 0, "componentType": ctype, "count": count, "type": "SCALAR"}
    if vals:
        new_acc["min"], new_acc["max"] = [min(vals)], [max(vals)]
    accessors = doc["accessors"]
    new_idx = len(accessors)
    accessors.append(new_acc)
    return new_idx


def _transform_mesh_in_place(doc, bin_data, mesh_idx, mat4):
    """Bake ``mat4`` into every primitive's POSITION/NORMAL/TANGENT, morph deltas, and mirrored winding."""
    mesh = doc["meshes"][mesh_idx]
    lin = [[mat4[r][c] for c in range(3)] for r in range(3)]
    tx, ty, tz = mat4[0][3], mat4[1][3], mat4[2][3]
    nmat = mat3_inv_transpose(lin)
    det = mat3_det(lin)
    det_neg = det < 0.0
    n_scale = (abs(mat3_det(nmat)) ** (1.0 / 3.0)) or 1.0
    nmat_unit = [[nmat[r][c] / n_scale for c in range(3)] for r in range(3)]
    lin_scale = (abs(det) ** (1.0 / 3.0)) or 1.0
    lin_unit = [[lin[r][c] / lin_scale for c in range(3)] for r in range(3)]

    def xform_pos(acc_i, add_t):
        pts = read_accessor_floats(doc, bin_data, acc_i)
        out = [(lin[0][0] * x + lin[0][1] * y + lin[0][2] * z + (tx if add_t else 0.0),
                lin[1][0] * x + lin[1][1] * y + lin[1][2] * z + (ty if add_t else 0.0),
                lin[2][0] * x + lin[2][1] * y + lin[2][2] * z + (tz if add_t else 0.0)) for x, y, z in pts]
        return _write_vec_accessor(doc, bin_data, acc_i, out, target=34962, include_minmax=True)

    def xform_norm(acc_i, normalize_vec):
        vecs = read_accessor_floats(doc, bin_data, acc_i)
        m = nmat if normalize_vec else nmat_unit
        out = []
        for x, y, z in vecs:
            nx, ny, nz = (m[0][0] * x + m[0][1] * y + m[0][2] * z,
                          m[1][0] * x + m[1][1] * y + m[1][2] * z,
                          m[2][0] * x + m[2][1] * y + m[2][2] * z)
            if normalize_vec:
                ln = math.sqrt(nx * nx + ny * ny + nz * nz)
                if ln > 1e-12:
                    nx, ny, nz = nx / ln, ny / ln, nz / ln
            out.append((nx, ny, nz))
        return _write_vec_accessor(doc, bin_data, acc_i, out, target=34962, include_minmax=False)

    def xform_tan(acc_i, is_vec4):
        vecs = read_accessor_floats(doc, bin_data, acc_i)
        m = lin if is_vec4 else lin_unit
        out = []
        for row in vecs:
            x, y, z = row[0], row[1], row[2]
            nx, ny, nz = (m[0][0] * x + m[0][1] * y + m[0][2] * z,
                          m[1][0] * x + m[1][1] * y + m[1][2] * z,
                          m[2][0] * x + m[2][1] * y + m[2][2] * z)
            if is_vec4:
                ln = math.sqrt(nx * nx + ny * ny + nz * nz)
                if ln > 1e-12:
                    nx, ny, nz = nx / ln, ny / ln, nz / ln
                out.append((nx, ny, nz, -row[3] if det_neg else row[3]))
            else:
                out.append((nx, ny, nz))
        return _write_vec_accessor(doc, bin_data, acc_i, out, target=34962, include_minmax=False)

    def xform_morph_norm(acc_i, base_norm_acc_i):
        deltas = read_accessor_floats(doc, bin_data, acc_i)
        base_vecs = read_accessor_floats(doc, bin_data, base_norm_acc_i) if base_norm_acc_i is not None else None
        out = []
        if base_vecs is not None and len(base_vecs) == len(deltas):
            for (bx, by, bz), (dx, dy, dz) in zip(base_vecs, deltas):
                nbx = nmat[0][0] * bx + nmat[0][1] * by + nmat[0][2] * bz
                nby = nmat[1][0] * bx + nmat[1][1] * by + nmat[1][2] * bz
                nbz = nmat[2][0] * bx + nmat[2][1] * by + nmat[2][2] * bz
                lb = math.sqrt(nbx * nbx + nby * nby + nbz * nbz)
                if lb > 1e-12:
                    nbx, nby, nbz = nbx / lb, nby / lb, nbz / lb
                mx, my, mz = bx + dx, by + dy, bz + dz
                nmx = nmat[0][0] * mx + nmat[0][1] * my + nmat[0][2] * mz
                nmy = nmat[1][0] * mx + nmat[1][1] * my + nmat[1][2] * mz
                nmz = nmat[2][0] * mx + nmat[2][1] * my + nmat[2][2] * mz
                lm = math.sqrt(nmx * nmx + nmy * nmy + nmz * nmz)
                if lm > 1e-12:
                    nmx, nmy, nmz = nmx / lm, nmy / lm, nmz / lm
                    out.append((nmx - nbx, nmy - nby, nmz - nbz))
                else:
                    out.append((
                        nmat_unit[0][0] * dx + nmat_unit[0][1] * dy + nmat_unit[0][2] * dz,
                        nmat_unit[1][0] * dx + nmat_unit[1][1] * dy + nmat_unit[1][2] * dz,
                        nmat_unit[2][0] * dx + nmat_unit[2][1] * dy + nmat_unit[2][2] * dz,
                    ))
        else:
            for dx, dy, dz in deltas:
                out.append((
                    nmat_unit[0][0] * dx + nmat_unit[0][1] * dy + nmat_unit[0][2] * dz,
                    nmat_unit[1][0] * dx + nmat_unit[1][1] * dy + nmat_unit[1][2] * dz,
                    nmat_unit[2][0] * dx + nmat_unit[2][1] * dy + nmat_unit[2][2] * dz,
                ))
        return _write_vec_accessor(doc, bin_data, acc_i, out, target=34962, include_minmax=False)

    def xform_morph_tan(acc_i, base_tan_acc_i):
        deltas = read_accessor_floats(doc, bin_data, acc_i)
        base_vecs = read_accessor_floats(doc, bin_data, base_tan_acc_i) if base_tan_acc_i is not None else None
        out = []
        if base_vecs is not None and len(base_vecs) == len(deltas):
            for brow, (dx, dy, dz) in zip(base_vecs, deltas):
                bx, by, bz = brow[0], brow[1], brow[2]
                tbx = lin[0][0] * bx + lin[0][1] * by + lin[0][2] * bz
                tby = lin[1][0] * bx + lin[1][1] * by + lin[1][2] * bz
                tbz = lin[2][0] * bx + lin[2][1] * by + lin[2][2] * bz
                lb = math.sqrt(tbx * tbx + tby * tby + tbz * tbz)
                if lb > 1e-12:
                    tbx, tby, tbz = tbx / lb, tby / lb, tbz / lb
                mx, my, mz = bx + dx, by + dy, bz + dz
                tmx = lin[0][0] * mx + lin[0][1] * my + lin[0][2] * mz
                tmy = lin[1][0] * mx + lin[1][1] * my + lin[1][2] * mz
                tmz = lin[2][0] * mx + lin[2][1] * my + lin[2][2] * mz
                lm = math.sqrt(tmx * tmx + tmy * tmy + tmz * tmz)
                if lm > 1e-12:
                    tmx, tmy, tmz = tmx / lm, tmy / lm, tmz / lm
                    out.append((tmx - tbx, tmy - tby, tmz - tbz))
                else:
                    out.append((
                        lin_unit[0][0] * dx + lin_unit[0][1] * dy + lin_unit[0][2] * dz,
                        lin_unit[1][0] * dx + lin_unit[1][1] * dy + lin_unit[1][2] * dz,
                        lin_unit[2][0] * dx + lin_unit[2][1] * dy + lin_unit[2][2] * dz,
                    ))
        else:
            for dx, dy, dz in deltas:
                out.append((
                    lin_unit[0][0] * dx + lin_unit[0][1] * dy + lin_unit[0][2] * dz,
                    lin_unit[1][0] * dx + lin_unit[1][1] * dy + lin_unit[1][2] * dz,
                    lin_unit[2][0] * dx + lin_unit[2][1] * dy + lin_unit[2][2] * dz,
                ))
        return _write_vec_accessor(doc, bin_data, acc_i, out, target=34962, include_minmax=False)

    cache = {}

    def cached(key, fn):
        if key not in cache:
            cache[key] = fn()
        return cache[key]

    for prim in mesh.get("primitives") or ():
        attrs = prim.get("attributes") or {}
        orig_norm_ai = attrs.get("NORMAL")
        orig_tan_ai = attrs.get("TANGENT")
        if "POSITION" in attrs:
            ai = attrs["POSITION"]
            attrs["POSITION"] = cached(("pos", ai), lambda ai=ai: xform_pos(ai, True))
        if "NORMAL" in attrs:
            ai = attrs["NORMAL"]
            attrs["NORMAL"] = cached(("norm", ai), lambda ai=ai: xform_norm(ai, True))
        if "TANGENT" in attrs:
            ai = attrs["TANGENT"]
            attrs["TANGENT"] = cached(("tan4", ai), lambda ai=ai: xform_tan(ai, True))
        if det_neg and "indices" in prim and prim.get("mode", 4) == 4:
            ii = prim["indices"]
            prim["indices"] = cached(("rev_idx", ii), lambda ii=ii: _reverse_triangle_indices(doc, bin_data, ii))
        for tgt in prim.get("targets") or ():
            if "POSITION" in tgt:
                ai = tgt["POSITION"]
                tgt["POSITION"] = cached(("mpos", ai), lambda ai=ai: xform_pos(ai, False))
            if "NORMAL" in tgt:
                ai = tgt["NORMAL"]
                tgt["NORMAL"] = cached(
                    ("mnorm", orig_norm_ai, ai),
                    lambda ai=ai, bn=orig_norm_ai: xform_morph_norm(ai, bn),
                )
            if "TANGENT" in tgt:
                ai = tgt["TANGENT"]
                tgt["TANGENT"] = cached(
                    ("mtan3", orig_tan_ai, ai),
                    lambda ai=ai, bt=orig_tan_ai: xform_morph_tan(ai, bt),
                )


def _skin_bind_worlds(doc, bin_data, skins, world_before):
    """Compute each skin's original vertex-bind-space-to-world matrix ``J_world[0] @ IBM[0]``."""
    out = {}
    for s_idx, skin in enumerate(skins):
        joints = skin.get("joints") or ()
        if not joints:
            continue
        ibm_acc = skin.get("inverseBindMatrices")
        if ibm_acc is not None:
            ibms = read_accessor_floats(doc, bin_data, ibm_acc)
            ibm0 = mat4_from_col_major(ibms[0]) if ibms else mat4_identity()
        else:
            ibm0 = mat4_identity()
        out[s_idx] = mat4_mul(world_before[joints[0]], ibm0)
    return out


def normalize_vrm_glb(doc, bin_data, *, yaw_radians=0.0, normalize_bones=True, leaf_bone_tails=None):
    """Normalize coordinates, bone rotations, skinned & rigid meshes, and inverseBindMatrices in a GLB document."""
    bad_exts = UNSUPPORTED_MESH_EXTS & (set(doc.get("extensionsRequired") or ()) | set(doc.get("extensionsUsed") or ()))
    if bad_exts:
        raise ValueError(f"Unsupported compressed/quantized glTF extensions for VRM: {', '.join(sorted(bad_exts))}")

    nodes, scenes = doc.get("nodes") or [], doc.get("scenes") or []
    skins, meshes = doc.get("skins") or [], doc.get("meshes") or []
    world_before, parent_of = compute_world_matrices(doc)
    r_world = mat4_rot_y(yaw_radians) if abs(yaw_radians) > 1e-7 else mat4_identity()

    for mesh in meshes:
        max_t = max((len(p.get("targets") or ()) for p in (mesh.get("primitives") or ())), default=0)
        if max_t > 0:
            mesh["weights"] = [0.0] * max_t

    joint_set = {j for skin in skins for j in (skin.get("joints") or ())}
    arm_ancestors = set()
    for j in joint_set:
        p = parent_of[j]
        while p >= 0:
            arm_ancestors.add(p)
            p = parent_of[p]
    arm_ancestors -= joint_set

    new_world = [mat4_mul(r_world, world_before[i]) for i in range(len(nodes))]

    if normalize_bones and joint_set:
        skin_binds = _skin_bind_worlds(doc, bin_data, skins, world_before)
        for a in arm_ancestors:
            new_world[a] = mat4_identity()
            for k in ("matrix", "translation", "rotation", "scale"):
                nodes[a].pop(k, None)
        for j in joint_set:
            w = mat4_mul(r_world, world_before[j])
            new_world[j] = mat4_translation((w[0][3], w[1][3], w[2][3]))
        for j in joint_set:
            p = parent_of[j]
            pj = (new_world[j][0][3], new_world[j][1][3], new_world[j][2][3])
            if p >= 0:
                pp = (new_world[p][0][3], new_world[p][1][3], new_world[p][2][3])
                local_t = [pj[0] - pp[0], pj[1] - pp[1], pj[2] - pp[2]]
            else:
                local_t = list(pj)
            for k in ("matrix", "rotation", "scale"):
                nodes[j].pop(k, None)
            if any(abs(v) > 1e-8 for v in local_t):
                nodes[j]["translation"] = local_t
            else:
                nodes[j].pop("translation", None)

        mesh_ref_counts = {}
        for nd in nodes:
            if "mesh" in nd:
                mesh_ref_counts[nd["mesh"]] = mesh_ref_counts.get(nd["mesh"], 0) + 1
        scene_nodes = scenes[0].setdefault("nodes", []) if scenes else []
        skinned_nodes = set()
        for idx, nd in enumerate(nodes):
            if "mesh" not in nd or "skin" not in nd:
                continue
            skinned_nodes.add(idx)
            m_idx = nd["mesh"]
            if mesh_ref_counts.get(m_idx, 0) > 1:
                m_idx = len(meshes)
                meshes.append(copy.deepcopy(meshes[nd["mesh"]]))
                nd["mesh"] = m_idx
            bake_m = mat4_mul(r_world, skin_binds.get(nd["skin"], world_before[idx]))
            if not is_identity_mat4(bake_m):
                _transform_mesh_in_place(doc, bin_data, m_idx, bake_m)
            old_p = parent_of[idx]
            if old_p >= 0 and idx in (nodes[old_p].get("children") or ()):
                nodes[old_p]["children"] = [c for c in nodes[old_p]["children"] if c != idx]
                if not nodes[old_p]["children"]:
                    nodes[old_p].pop("children", None)
                parent_of[idx] = -1
                if idx not in scene_nodes:
                    scene_nodes.append(idx)
            for k in ("matrix", "translation", "rotation", "scale"):
                nd.pop(k, None)
            new_world[idx] = mat4_identity()

        fixed = arm_ancestors | joint_set | skinned_nodes
        depths = {}

        def node_depth(i):
            if i not in depths:
                p = parent_of[i]
                depths[i] = 0 if p < 0 else (node_depth(p) + 1)
            return depths[i]

        for idx in sorted((i for i in range(len(nodes)) if i not in fixed), key=node_depth):
            nd, p = nodes[idx], parent_of[idx]
            desired = mat4_mul(r_world, world_before[idx])
            local_m = mat4_mul(mat4_inv(new_world[p]), desired) if p >= 0 else desired
            t, q, s = decompose_mat4(local_m)
            nd.pop("matrix", None)
            nd["translation"], nd["rotation"], nd["scale"] = t, q, s
            new_world[idx] = desired

        for skin in skins:
            joints = skin.get("joints") or ()
            if not joints:
                continue
            buf = bytearray(len(joints) * 64)
            for k, j in enumerate(joints):
                pj = (new_world[j][0][3], new_world[j][1][3], new_world[j][2][3])
                struct.pack_into("<16f", buf, k * 64, *mat4_to_col_major(mat4_translation((-pj[0], -pj[1], -pj[2]))))
            bv_idx = append_buffer_view(doc, bin_data, buf)
            acc_idx = len(doc.setdefault("accessors", []))
            doc["accessors"].append({
                "bufferView": bv_idx, "byteOffset": 0, "componentType": 5126, "count": len(joints), "type": "MAT4",
            })
            skin["inverseBindMatrices"] = acc_idx
    elif abs(yaw_radians) > 1e-7:
        for root_i in (scenes[0].get("nodes") or () if scenes else ()):
            t, q, s = decompose_mat4(mat4_mul(r_world, node_local_mat4(nodes[root_i])))
            nodes[root_i].pop("matrix", None)
            nodes[root_i]["translation"], nodes[root_i]["rotation"], nodes[root_i]["scale"] = t, q, s
        new_world, _ = compute_world_matrices(doc)

    tail_map = {}
    if leaf_bone_tails:
        for idx, nd in enumerate(list(nodes)):
            if "mesh" in nd and idx not in joint_set:
                continue
            name = nd.get("name")
            if name not in leaf_bone_tails:
                continue
            tx, ty, tz = mat4_transform_point(r_world, leaf_bone_tails[name])
            local_t = list(mat4_transform_point(mat4_inv(new_world[idx]), (tx, ty, tz)))
            if math.sqrt(local_t[0] ** 2 + local_t[1] ** 2 + local_t[2] ** 2) < 1e-5:
                local_t = [0.0, -0.05, 0.0]
            tail_idx = len(nodes)
            nodes.append({"name": f"{name}_end", "translation": local_t})
            nd.setdefault("children", []).append(tail_idx)
            tail_map[idx] = tail_idx

    for mesh in meshes:
        for prim in mesh.get("primitives") or ():
            for target in prim.get("targets") or ():
                pos_idx = target.get("POSITION")
                if isinstance(pos_idx, int) and not isinstance(pos_idx, bool) and 0 <= pos_idx < len(doc.get("accessors") or ()):
                    acc = doc["accessors"][pos_idx]
                    if "min" not in acc or "max" not in acc:
                        pts = read_accessor_floats(doc, bin_data, pos_idx)
                        if pts:
                            acc["min"] = [min(p[c] for p in pts) for c in range(3)]
                            acc["max"] = [max(p[c] for p in pts) for c in range(3)]

    doc, bin_data = compact_glb_buffers(doc, bin_data)
    return doc, bin_data, tail_map
