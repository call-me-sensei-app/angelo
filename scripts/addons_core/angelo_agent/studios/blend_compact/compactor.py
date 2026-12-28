# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""In-process & isolated-worker Blender scene compaction engine (cross-platform macOS/Windows/Linux).

Implements 100% stock-Blender-compatible compaction with strict fidelity guards:
  - Recursive orphan purge & thumbnail preview stripping
  - Full-fidelity content-addressed Mesh & Image deduplication (edges, all mesh attributes,
    custom normals, vertex weights, shape-key metadata, material identity, custom ID props,
    all packed UDIM tiles; skips animated/driven meshes)
  - Lossless CORNER -> POINT attribute domain promotion (zero-initialized loose vertices;
    no HDR clipping; optional BYTE_COLOR only on true color attributes within 8-bit tolerance)
  - Safe ORM channel packing (exact Non-Color + matching Vector/mapping/projection + unused Alpha)
  - Zero-color-management-distortion packed texture re-encoding (pixel-exact verified LOSSLESS
    WebP/EXR-PIZ; PERCEPTUAL keeps Normal, ORM & float displacement lossless; preserves alpha,
    fake-user, colorspace, alpha_mode, seam_margin & custom props; skips UDIMs/sequences cleanly)
  - Origin-safe adaptive IEEE-754 float32 BitRound, texture-aware UV quantization, sparse
    sum-preserving weight quantization (skipping locked groups), and LINEAR-only range-scaled
    F-curve decimation (never flattening Bezier handles or CONSTANT holds)

Can also run directly as a fast ``--background --factory-startup --disable-autoexec --offline-mode
--python compactor.py`` worker so non-destructive ``copy=True`` saves never mutate the live scene.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import struct
import sys
import tempfile
import time


# ---------------------------------------------------------------------------
# Pure-NumPy Precision Helpers (host-testable without bpy)
# ---------------------------------------------------------------------------

def bitround_f32(arr, drop_bits: int):
    """Round-to-nearest-even clearing the lowest ``drop_bits`` of IEEE-754 float32 mantissa."""
    import numpy as np

    if drop_bits <= 0:
        return np.ascontiguousarray(arr, dtype=np.float32)
    if drop_bits >= 23:
        raise ValueError(f"drop_bits must be in 0..22, got {drop_bits}")
    a = np.ascontiguousarray(arr, dtype=np.float32)
    u = a.view(np.uint32).copy()
    mask = np.uint32(0xFFFFFFFF ^ ((1 << drop_bits) - 1))
    half = np.uint32(1 << (drop_bits - 1))
    finite = (u & np.uint32(0x7F800000)) != np.uint32(0x7F800000)
    lsb = (u >> np.uint32(drop_bits)) & np.uint32(1)
    u[finite] = (u[finite] + (half - np.uint32(1)) + lsb[finite]) & mask
    u[(u & np.uint32(0x7FFFFFFF)) == 0] = np.uint32(0)
    return u.view(np.float32)


def adaptive_pos_drop_bits(coords_f32, max_drop: int, *, rel_bbox_tol: float = 1e-4) -> int:
    """Choose the largest mantissa ``drop_bits`` in ``0..max_drop`` keeping world error <= ``rel_bbox_tol * bbox``."""
    import numpy as np

    if max_drop <= 0 or len(coords_f32) == 0:
        return 0
    pts = np.asarray(coords_f32, dtype=np.float32).reshape(-1, 3)
    finite_mask = np.all(np.isfinite(pts), axis=1)
    if not np.any(finite_mask):
        return 0
    fpts = pts[finite_mask]
    max_abs = float(np.max(np.abs(fpts)))
    if max_abs <= 1e-12:
        return max_drop
    span = float(np.max(np.ptp(fpts, axis=0)))
    bbox_extent = max(1e-3, span)
    abs_tol = bbox_extent * float(rel_bbox_tol)
    # Worst-case IEEE-754 rounding error when dropping d mantissa bits is max_abs * 2^(d - 24).
    for d in range(min(22, int(max_drop)), 0, -1):
        if max_abs * math.ldexp(1.0, d - 24) <= abs_tol:
            return d
    return 0


def quantize_pow2_grid(arr, bits_per_unit: int):
    """Uniform power-of-two grid quantization: ``round(x * 2^p) / 2^p``."""
    import numpy as np

    scale = float(1 << int(bits_per_unit))
    out = (np.rint(np.asarray(arr, dtype=np.float32) * scale) / scale).astype(np.float32)
    out[out == 0.0] = 0.0
    return out


def rdp_decimate_indices(frames, vals, tol: float) -> list[int]:
    """Ramer-Douglas-Peucker polyline simplification returning sorted indices of keyframes to keep."""
    import numpy as np

    f_arr = np.asarray(frames, dtype=np.float64)
    v_arr = np.asarray(vals, dtype=np.float64)
    n = len(f_arr)
    if n <= 2:
        return list(range(n))
    keep = [False] * n
    keep[0] = True
    keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i0, i1 = stack.pop()
        if i1 <= i0 + 1:
            continue
        f0, f1 = f_arr[i0], f_arr[i1]
        v0, v1 = v_arr[i0], v_arr[i1]
        span = f1 - f0
        t = (f_arr[i0 + 1 : i1] - f0) / (span if abs(span) > 1e-12 else 1.0)
        interp = v0 + t * (v1 - v0)
        err = np.abs(v_arr[i0 + 1 : i1] - interp)
        rel_max = int(np.argmax(err))
        if float(err[rel_max]) > tol:
            split = i0 + 1 + rel_max
            keep[split] = True
            stack.append((i0, split))
            stack.append((split, i1))
    return [i for i, flag in enumerate(keep) if flag]


# ---------------------------------------------------------------------------
# Internal Helpers for Fidelity-Safe Deduplication & Property Preservation
# ---------------------------------------------------------------------------

_DATA_ATTR_TOKENS = frozenset({
    "normal", "normals", "tangent", "tangents", "pivot", "pivots", "wind", "flow",
    "vel", "velocity", "dir", "direction", "mask", "id", "ids", "pos", "position",
    "offset", "disp", "displacement", "height", "sdf", "weight", "weights", "uv",
})

_DISCRETE_FCURVE_TOKENS = (
    "hide_viewport", "hide_render", "hide_select", "hide_", "use_", "show_",
    "mute", "material_index", "pass_index", "active_", ".index", ".mode", ".type",
    "camera", "render_layer", "collections",
)

_SCALAR_SOCKETS = frozenset({
    "roughness", "metallic", "specular ior level", "specular", "alpha",
    "coat roughness", "coat weight", "sheen roughness", "sheen weight",
    "transmission weight", "subsurface weight", "emission strength",
    "height", "distance", "strength", "ior", "anisotropic", "anisotropic rotation",
    "ambient occlusion", "occlusion", "scale", "midlevel",
})

_FLOAT_DATA_NODE_TYPES = frozenset({"DISPLACEMENT", "VECTOR_DISPLACEMENT", "BUMP"})
_PASSTHROUGH_NODE_TYPES = frozenset({
    "REROUTE", "MATH", "MAP_RANGE", "INVERT", "RGBTOBW", "VALTORGB", "MIX",
    "SEPARATE_COLOR", "SEPXYZ", "GAMMA", "BRIGHTCONTRAST", "CLAMP",
})
_NON_COLOR_SPACES = frozenset({"Non-Color", "Linear Rec.709", "Raw", "Linear", "Linear BT.709"})


def _id_custom_props_digest(datablock) -> bytes:
    """Hash custom ID properties on a Blender datablock (excluding ``_RNA_UI``)."""
    h = hashlib.sha256()
    try:
        keys = sorted(k for k in datablock.keys() if k != "_RNA_UI")
    except Exception:
        return h.digest()
    for k in keys:
        h.update(str(k).encode("utf-8"))
        try:
            v = datablock[k]
            if hasattr(v, "to_dict"):
                v = v.to_dict()
            elif hasattr(v, "to_list"):
                v = v.to_list()
            h.update(repr(v).encode("utf-8", errors="replace"))
        except Exception:
            h.update(b"<unreadable>")
    return h.digest()


def _copy_custom_props(src_id, dst_id) -> None:
    try:
        for k in list(src_id.keys()):
            if k == "_RNA_UI":
                continue
            try:
                dst_id[k] = src_id[k]
            except Exception:
                pass
    except Exception:
        pass


def _is_multi_tile_or_non_file_image(img) -> bool:
    if str(getattr(img, "source", "FILE") or "FILE") != "FILE":
        return True
    pfiles = getattr(img, "packed_files", None)
    if pfiles is not None and len(pfiles) > 1:
        return True
    tiles = getattr(img, "tiles", None)
    if tiles is not None and len(tiles) > 1:
        return True
    return False


# ---------------------------------------------------------------------------
# Live Blender Scene Compaction Passes
# ---------------------------------------------------------------------------

def _purge_orphans() -> int:
    import bpy

    cols = ("meshes", "images", "materials", "node_groups", "actions", "objects")
    before = sum(len(getattr(bpy.data, c)) for c in cols)
    bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
    after = sum(len(getattr(bpy.data, c)) for c in cols)
    return max(0, before - after)


def _image_packed_tiles_digest(img) -> bytes | None:
    pfiles = getattr(img, "packed_files", None)
    if pfiles is not None and len(pfiles) > 0:
        h = hashlib.sha256()
        items = []
        for ipf in pfiles:
            pf = getattr(ipf, "packed_file", ipf)
            data = getattr(pf, "data", None)
            if data is not None:
                items.append((str(getattr(ipf, "filepath", "")), bytes(data)))
        if not items:
            return None
        items.sort(key=lambda kv: (kv[0], len(kv[1])))
        h.update(struct.pack("<I", len(items)))
        for fp, raw in items:
            h.update(fp.encode("utf-8", errors="replace") + b"\x00")
            h.update(hashlib.sha256(raw).digest())
        return h.digest()
    if img.packed_file is None:
        return None
    return hashlib.sha256(bytes(img.packed_file.data)).digest()


def _deduplicate_images() -> int:
    import bpy

    seen: dict[tuple, object] = {}
    remaps: dict[object, object] = {}
    for img in list(bpy.data.images):
        if getattr(img, "library", None) is not None:
            continue
        tiles_digest = _image_packed_tiles_digest(img)
        if tiles_digest is None:
            continue
        key = (
            str(getattr(img, "source", "FILE")),
            tiles_digest,
            str(img.colorspace_settings.name),
            tuple(img.size),
            bool(img.is_float),
            str(getattr(img, "alpha_mode", "STRAIGHT")),
            bool(getattr(img, "use_half_precision", False)),
            bool(getattr(img, "use_view_as_render", False)),
            int(getattr(img, "seam_margin", 0)),
            _id_custom_props_digest(img),
        )
        if key in seen:
            remaps[img] = seen[key]
        else:
            seen[key] = img
    if not remaps:
        return 0
    for old_img, new_img in remaps.items():
        if getattr(old_img, "use_fake_user", False):
            new_img.use_fake_user = True
        old_img.user_remap(new_img)
    _purge_orphans()
    return len(remaps)


def _hash_mesh_attribute(h, attr) -> None:
    import numpy as np

    h.update(f"ATTR:{attr.name}:{attr.domain}:{attr.data_type}".encode("utf-8"))
    n_el = len(attr.data)
    h.update(struct.pack("<I", n_el))
    if n_el == 0:
        return
    dt = str(attr.data_type)
    try:
        if dt == "FLOAT":
            arr = np.empty(n_el, dtype=np.float32)
            attr.data.foreach_get("value", arr)
            h.update(arr.tobytes())
        elif dt in ("INT", "INT8", "INT32_2D"):
            mult = 2 if dt == "INT32_2D" else 1
            arr = np.empty(n_el * mult, dtype=np.int32)
            attr.data.foreach_get("value", arr)
            h.update(arr.tobytes())
        elif dt == "BOOLEAN":
            arr = np.empty(n_el, dtype=np.bool_)
            attr.data.foreach_get("value", arr)
            h.update(arr.tobytes())
        elif dt == "FLOAT_VECTOR":
            arr = np.empty(n_el * 3, dtype=np.float32)
            attr.data.foreach_get("vector", arr)
            h.update(arr.tobytes())
        elif dt == "FLOAT2":
            arr = np.empty(n_el * 2, dtype=np.float32)
            attr.data.foreach_get("vector", arr)
            h.update(arr.tobytes())
        elif dt in ("FLOAT_COLOR", "BYTE_COLOR"):
            arr = np.empty(n_el * 4, dtype=np.float32)
            attr.data.foreach_get("color", arr)
            h.update(arr.tobytes())
        elif dt == "QUATERNION":
            arr = np.empty(n_el * 4, dtype=np.float32)
            attr.data.foreach_get("value", arr)
            h.update(arr.tobytes())
        elif dt == "FLOAT4X4":
            arr = np.empty(n_el * 16, dtype=np.float32)
            attr.data.foreach_get("value", arr)
            h.update(arr.tobytes())
        elif dt == "STRING":
            for item in attr.data:
                h.update(str(getattr(item, "value", "")).encode("utf-8", errors="replace") + b"\x00")
        else:
            h.update(f"<unknown_dt:{dt}>".encode("utf-8"))
    except Exception:
        # Fail-closed by hashing object id so unrecognized attribute types never falsely collide
        h.update(struct.pack("<Q", id(attr)))


def _mesh_content_hash(mesh, owner_objs: list) -> bytes:
    import numpy as np

    h = hashlib.sha256()
    n_v = len(mesh.vertices)
    n_e = len(mesh.edges)
    n_p = len(mesh.polygons)
    n_l = len(mesh.loops)
    h.update(struct.pack("<IIII", n_v, n_e, n_p, n_l))
    if n_v:
        co = np.empty(n_v * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", co)
        h.update(co.tobytes())
    if n_e:
        ev = np.empty(n_e * 2, dtype=np.int32)
        mesh.edges.foreach_get("vertices", ev)
        h.update(ev.tobytes())
    if n_l:
        lv = np.empty(n_l, dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", lv)
        h.update(lv.tobytes())
        if getattr(mesh, "has_custom_normals", False):
            h.update(b"CUSTOM_NORMALS:1")
            ln = np.empty(n_l * 3, dtype=np.float32)
            mesh.loops.foreach_get("normal", ln)
            h.update(ln.tobytes())
    if n_p:
        ls = np.empty(n_p, dtype=np.int32)
        lt = np.empty(n_p, dtype=np.int32)
        sm = np.empty(n_p, dtype=np.bool_)
        mi = np.empty(n_p, dtype=np.int32)
        mesh.polygons.foreach_get("loop_start", ls)
        mesh.polygons.foreach_get("loop_total", lt)
        mesh.polygons.foreach_get("use_smooth", sm)
        mesh.polygons.foreach_get("material_index", mi)
        h.update(ls.tobytes())
        h.update(lt.tobytes())
        h.update(sm.tobytes())
        h.update(mi.tobytes())

    # Hash ALL generic, UV, color, sharp, crease, bevel, seam, sculpt & GN attributes
    if hasattr(mesh, "attributes"):
        for attr in sorted(mesh.attributes, key=lambda a: a.name):
            _hash_mesh_attribute(h, attr)
        h.update(f"UV_ACT:{getattr(mesh.uv_layers, 'active_index', -1)}".encode("utf-8"))
        h.update(f"UV_RND:{getattr(mesh.uv_layers, 'active_render_index', -1)}".encode("utf-8"))
        h.update(f"CA_ACT:{getattr(mesh.color_attributes, 'active_color_name', '')}".encode("utf-8"))
        h.update(f"CA_RND:{getattr(mesh.color_attributes, 'render_color_index', -1)}".encode("utf-8"))

    # Hash exact material pointer & library identity (never name-only!)
    for mat in mesh.materials:
        if mat is None:
            h.update(b"MAT:<none>\x00")
        else:
            lib_fp = str(mat.library.filepath) if getattr(mat, "library", None) is not None else ""
            h.update(f"MAT:{mat.name}:{lib_fp}:{id(mat)}\x00".encode("utf-8"))

    # Hash full shape-key metadata + coordinates
    if mesh.shape_keys:
        h.update(f"SK_REL:{int(bool(mesh.shape_keys.use_relative))}".encode("utf-8"))
        for kb in mesh.shape_keys.key_blocks:
            rel_nm = kb.relative_key.name if kb.relative_key is not None else ""
            h.update(
                f"SK:{kb.name}:{kb.value:.7g}:{kb.slider_min:.7g}:{kb.slider_max:.7g}:"
                f"{int(bool(kb.mute))}:{rel_nm}:{kb.vertex_group}:{kb.interpolation}\x00".encode("utf-8")
            )
            sk_co = np.empty(n_v * 3, dtype=np.float32)
            kb.data.foreach_get("co", sk_co)
            h.update(sk_co.tobytes())

    # Hash actual per-vertex deformation weights & owner vertex-group names/locks
    has_weights = False
    for vi, v in enumerate(mesh.vertices):
        if len(v.groups) > 0:
            has_weights = True
            pairs = sorted((int(g.group), float(g.weight)) for g in v.groups)
            h.update(struct.pack("<II", vi, len(pairs)))
            for gi, gw in pairs:
                h.update(struct.pack("<if", gi, gw))
    if has_weights or any(len(u.vertex_groups) > 0 for u in owner_objs):
        vg_sigs = sorted({
            tuple((g.name, bool(g.lock_weight)) for g in u.vertex_groups)
            for u in owner_objs
        })
        h.update(b"VG:" + repr(vg_sigs).encode("utf-8"))

    h.update(b"PROPS:" + _id_custom_props_digest(mesh))
    return h.digest()


def _deduplicate_meshes() -> tuple[int, list[str]]:
    import bpy

    mesh_users: dict[object, list] = {}
    for ob in bpy.data.objects:
        if ob.type == "MESH" and ob.data is not None:
            mesh_users.setdefault(ob.data, []).append(ob)

    seen: dict[bytes, object] = {}
    remaps: dict[object, object] = {}
    merged_names: list[str] = []
    for mesh in list(bpy.data.meshes):
        if mesh.users == 0 or getattr(mesh, "library", None) is not None:
            continue
        if getattr(mesh, "use_fake_user", False):
            continue
        if getattr(mesh, "animation_data", None) is not None:
            continue
        if mesh.shape_keys is not None and getattr(mesh.shape_keys, "animation_data", None) is not None:
            continue
        users = mesh_users.get(mesh, [])
        digest = _mesh_content_hash(mesh, users)
        if digest in seen:
            remaps[mesh] = seen[digest]
            merged_names.append(f"{mesh.name}->{seen[digest].name}")
        else:
            seen[digest] = mesh

    if not remaps:
        return 0, []
    for old_m, new_m in remaps.items():
        old_m.user_remap(new_m)
    _purge_orphans()
    return len(remaps), merged_names[:32]


def _is_data_color_attribute_name(name: str) -> bool:
    tokens = {tok for tok in re.split(r"[^a-z0-9]+", str(name or "").lower()) if tok}
    return bool(tokens & _DATA_ATTR_TOKENS)


def _optimize_mesh_attributes(allow_byte_color: bool = False) -> dict[str, int]:
    import bpy
    import numpy as np

    stats = {"demoted_to_point": 0, "converted_to_byte_color": 0}
    for mesh in bpy.data.meshes:
        if getattr(mesh, "library", None) is not None:
            continue
        n_v = len(mesh.vertices)
        n_l = len(mesh.loops)
        if n_v == 0 or n_l == 0:
            continue
        loop_verts = np.empty(n_l, dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", loop_verts)

        for attr_name in [ca.name for ca in mesh.color_attributes]:
            ca = mesh.color_attributes.get(attr_name)
            if ca is None:
                continue
            ca_list = list(mesh.color_attributes)
            idx_cur = ca_list.index(ca)
            was_active = mesh.color_attributes.active_color_name == attr_name
            was_render = mesh.color_attributes.render_color_index == idx_cur
            domain = ca.domain
            dtype = ca.data_type
            n_el = len(ca.data)
            vals = np.empty(n_el * 4, dtype=np.float32)
            ca.data.foreach_get("color", vals)
            vals4 = vals.reshape(-1, 4)

            target_domain = domain
            target_dtype = dtype
            target_vals = vals4

            if domain == "CORNER" and n_el == n_l:
                # Zero-initialize so loose vertices never inherit uninitialized memory!
                vert_first = np.zeros((n_v, 4), dtype=np.float32)
                vert_first[loop_verts] = vals4
                if float(np.max(np.abs(vals4 - vert_first[loop_verts]))) < 1e-6:
                    target_domain = "POINT"
                    target_vals = vert_first
                    stats["demoted_to_point"] += 1

            if (
                allow_byte_color
                and dtype == "FLOAT_COLOR"
                and not _is_data_color_attribute_name(attr_name)
            ):
                if (
                    bool(np.all(np.isfinite(target_vals)))
                    and float(target_vals.min()) >= -1e-5
                    and float(target_vals.max()) <= 1.0 + 1e-5
                ):
                    clipped = np.clip(target_vals, 0.0, 1.0)
                    roundtrip = np.rint(clipped * 255.0) / 255.0
                    if float(np.max(np.abs(clipped - roundtrip))) <= (0.5 / 255.0) + 1e-5:
                        target_dtype = "BYTE_COLOR"
                        stats["converted_to_byte_color"] += 1

            if target_domain != domain or target_dtype != dtype:
                # Keep temp name well under Blender's 63-char attribute name cap
                tmp_name = f"__ang_c_{idx_cur}_{secrets.token_hex(3)}"
                new_ca = mesh.color_attributes.new(name=tmp_name, type=target_dtype, domain=target_domain)
                write_vals = np.clip(target_vals, 0.0, 1.0) if target_dtype == "BYTE_COLOR" else target_vals
                new_ca.data.foreach_set("color", np.ascontiguousarray(write_vals, dtype=np.float32).ravel())
                mesh.color_attributes.remove(ca)
                new_ca.name = attr_name
                new_idx = list(mesh.color_attributes).index(new_ca)
                if was_active:
                    mesh.color_attributes.active_color_index = new_idx
                if was_render:
                    mesh.color_attributes.render_color_index = new_idx
    return stats


def _trace_image_roles(node, img_name: str, roles: dict[str, set[str]], *, max_hops: int = 3) -> None:
    """Walk downstream shader links (through reroutes/math/map_range/mix) to classify texture roles."""
    frontier = [(node, 0)]
    visited = {node}
    found_any = False
    while frontier:
        cur, depth = frontier.pop(0)
        for out in cur.outputs:
            for link in out.links:
                to_node = link.to_node
                to_sock_l = str(link.to_socket.name or "").strip().lower()
                if to_node.type == "NORMAL_MAP":
                    roles.setdefault(img_name, set()).add("normal")
                    found_any = True
                elif to_node.type in _FLOAT_DATA_NODE_TYPES:
                    roles.setdefault(img_name, set()).add("float_data")
                    found_any = True
                elif to_sock_l in _SCALAR_SOCKETS:
                    roles.setdefault(img_name, set()).add("scalar")
                    found_any = True
                elif to_node.type in _PASSTHROUGH_NODE_TYPES and depth < max_hops and to_node not in visited:
                    visited.add(to_node)
                    frontier.append((to_node, depth + 1))
                elif to_node.type not in _PASSTHROUGH_NODE_TYPES:
                    roles.setdefault(img_name, set()).add("color")
                    found_any = True
    if not found_any:
        roles.setdefault(img_name, set()).add("color")


def _classify_images() -> dict[str, set[str]]:
    import bpy

    roles: dict[str, set[str]] = {}
    for world in bpy.data.worlds:
        nt = getattr(world, "node_tree", None)
        if nt is not None:
            for node in nt.nodes:
                if node.type == "TEX_ENVIRONMENT" and node.image is not None:
                    roles.setdefault(node.image.name, set()).add("hdri")

    shader_trees = []
    for mat in bpy.data.materials:
        nt = getattr(mat, "node_tree", None)
        if nt is not None:
            shader_trees.append(nt)
    for ng in bpy.data.node_groups:
        if getattr(ng, "type", "") == "SHADER":
            shader_trees.append(ng)

    for nt in shader_trees:
        for node in nt.nodes:
            if node.type == "TEX_IMAGE" and node.image is not None:
                _trace_image_roles(node, node.image.name, roles)
            elif node.type == "TEX_ENVIRONMENT" and node.image is not None:
                roles.setdefault(node.image.name, set()).add("hdri")

    for img in bpy.data.images:
        r = roles.setdefault(img.name, set())
        fp_l = str(img.filepath or "").lower()
        if fp_l.endswith(".hdr"):
            r.add("hdri")
        elif img.is_float or fp_l.endswith(".exr"):
            # Float textures not used as world environment HDRI are treated as precision float data
            if "hdri" not in r:
                r.add("float_data")
        if not r:
            r.add("color")
    return roles


def _image_pixel_stats(img) -> tuple[bool, bool]:
    import numpy as np

    w, h = int(img.size[0]), int(img.size[1])
    if w <= 0 or h <= 0:
        return False, False
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    px4 = px.reshape(-1, 4)
    has_alpha = bool(np.min(px4[:, 3]) < 0.996)
    is_gray = bool(
        np.max(np.abs(px4[:, 0] - px4[:, 1])) < 0.005 and np.max(np.abs(px4[:, 0] - px4[:, 2])) < 0.005
    )
    return is_gray, has_alpha


def _tex_node_sampling_key(node, img) -> tuple:
    vec_in = node.inputs.get("Vector")
    vec_src = None
    if vec_in is not None and vec_in.is_linked:
        lnk = vec_in.links[0]
        vec_src = (lnk.from_node, lnk.from_socket)
    return (
        vec_src,
        str(getattr(node, "projection", "FLAT")),
        round(float(getattr(node, "projection_blend", 0.0)), 4),
        str(getattr(node, "extension", "REPEAT")),
        str(getattr(node, "interpolation", "Linear")),
        str(getattr(img, "alpha_mode", "STRAIGHT")),
    )


def _pack_orm_channels() -> int:
    import bpy
    import numpy as np

    packed_count = 0
    for mat in bpy.data.materials:
        if getattr(mat, "library", None) is not None:
            continue
        nt = getattr(mat, "node_tree", None)
        if nt is None:
            continue
        candidates: dict[str, tuple] = {}
        for node in list(nt.nodes):
            if node.type != "TEX_IMAGE" or node.image is None or node.image.packed_file is None:
                continue
            img = node.image
            if (
                img.is_float
                or getattr(img, "library", None) is not None
                or getattr(img, "use_fake_user", False)
                or _is_multi_tile_or_non_file_image(img)
                or img.users != 1
            ):
                continue
            # Never silently convert sRGB textures to Non-Color ORM data!
            if str(img.colorspace_settings.name) not in _NON_COLOR_SPACES:
                continue
            alpha_out = node.outputs.get("Alpha")
            if alpha_out is not None and alpha_out.is_linked:
                continue
            color_out = node.outputs.get("Color")
            if color_out is None or not color_out.is_linked:
                continue
            is_gray, has_alpha = _image_pixel_stats(img)
            if not is_gray or has_alpha:
                continue

            name_tokens = {tok for tok in re.split(r"[^a-z0-9]+", img.name.lower()) if tok}
            slots_for_node: set[str] = set()
            for link in color_out.links:
                to_sock_l = str(link.to_socket.name or "").strip().lower()
                if to_sock_l == "roughness":
                    slots_for_node.add("G")
                elif to_sock_l == "metallic":
                    slots_for_node.add("B")
                elif to_sock_l in ("ambient occlusion", "occlusion") or (
                    link.to_node.type == "MIX"
                    and getattr(link.to_node, "blend_type", "") == "MULTIPLY"
                    and bool(name_tokens & {"ao", "occlusion"})
                ):
                    slots_for_node.add("R")
                else:
                    # Also feeds an unrecognized socket — skip to avoid changing shading
                    slots_for_node.add("OTHER")
            if len(slots_for_node) != 1 or "OTHER" in slots_for_node:
                continue
            slot = next(iter(slots_for_node))
            if slot not in candidates:
                candidates[slot] = (node, img, _tex_node_sampling_key(node, img))

        if len(candidates) < 2:
            continue
        sizes = {tuple(img.size) for _, img, _ in candidates.values()}
        sampling_keys = {sk for _, _, sk in candidates.values()}
        if len(sizes) != 1 or len(sampling_keys) != 1:
            continue
        w, h = next(iter(sizes))
        if w <= 0 or h <= 0:
            continue

        orm_arr = np.ones((h, w, 4), dtype=np.float32)
        chan_map = {"R": 0, "G": 1, "B": 2}
        for slot, (_, img, _) in candidates.items():
            px = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
            orm_arr[:, :, chan_map[slot]] = px.reshape(h, w, 4)[:, :, 0]

        orm_img = bpy.data.images.new(f"{mat.name}_ORM", width=w, height=h, alpha=False, float_buffer=False)
        orm_img.colorspace_settings.name = "Non-Color"
        orm_img.pixels.foreach_set(orm_arr.ravel())
        orm_img.pack()

        ref_node, _ref_img, ref_key = next(iter(candidates.values()))
        tex_orm = nt.nodes.new("ShaderNodeTexImage")
        tex_orm.image = orm_img
        tex_orm.location = (ref_node.location[0], ref_node.location[1])
        tex_orm.projection = ref_node.projection
        tex_orm.projection_blend = ref_node.projection_blend
        tex_orm.extension = ref_node.extension
        tex_orm.interpolation = ref_node.interpolation
        vec_src = ref_key[0]
        if vec_src is not None:
            nt.links.new(vec_src[1], tex_orm.inputs["Vector"])

        sep = nt.nodes.new("ShaderNodeSeparateColor")
        sep.location = (ref_node.location[0] + 280, ref_node.location[1])
        nt.links.new(tex_orm.outputs["Color"], sep.inputs["Color"])

        sock_names = {"R": "Red", "G": "Green", "B": "Blue"}
        for slot, (old_node, _, _) in candidates.items():
            out_sock = sep.outputs[sock_names[slot]]
            for link in list(old_node.outputs["Color"].links):
                to_sock = link.to_socket
                nt.links.remove(link)
                nt.links.new(out_sock, to_sock)
            nt.nodes.remove(old_node)
        packed_count += 1
    if packed_count > 0:
        _purge_orphans()
        _deduplicate_images()
    return packed_count


def _reencode_packed_image(
    img,
    tmp_dir: str,
    file_format: str,
    color_mode: str,
    color_depth: str,
    quality: int,
    *,
    exr_codec: str | None = None,
    verify_pixel_exact: bool = False,
    warnings_out: list[str] | None = None,
) -> tuple[int, int]:
    import bpy
    import numpy as np

    old_bytes = len(img.packed_file.data) if img.packed_file else 0
    w, h = int(img.size[0]), int(img.size[1])
    if file_format == "WEBP" and (w > 16383 or h > 16383):
        if warnings_out is not None:
            warnings_out.append(f"Skipped WebP re-encode for '{img.name}' ({w}x{h} exceeds WebP 16383px limit)")
        return old_bytes, old_bytes

    orig_cs = img.colorspace_settings.name
    orig_alpha_mode = getattr(img, "alpha_mode", "STRAIGHT")
    orig_fake_user = bool(getattr(img, "use_fake_user", False))
    orig_half = bool(getattr(img, "use_half_precision", False))
    orig_view_render = bool(getattr(img, "use_view_as_render", False))
    orig_seam = int(getattr(img, "seam_margin", 0))
    orig_aspect = tuple(getattr(img, "display_aspect", (1.0, 1.0)))

    orig_pixels = None
    if verify_pixel_exact and w > 0 and h > 0:
        orig_pixels = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(orig_pixels)

    scene = bpy.context.scene
    s = scene.render.image_settings
    saved_state = (
        s.file_format,
        s.color_mode,
        s.color_depth,
        s.quality,
        s.exr_codec,
        s.color_management,
        s.view_settings.view_transform,
        s.view_settings.look,
        s.view_settings.exposure,
        s.view_settings.gamma,
    )
    ext_map = {"WEBP": ".webp", "AVIF": ".avif", "OPEN_EXR": ".exr", "PNG": ".png"}
    out_path = os.path.join(tmp_dir, f"img_{secrets.token_hex(6)}{ext_map[file_format]}")

    try:
        try:
            img.colorspace_settings.name = "Non-Color"
            s.color_management = "OVERRIDE"
            s.view_settings.view_transform = "Raw"
            s.view_settings.look = "None"
            s.view_settings.exposure = 0.0
            s.view_settings.gamma = 1.0
            s.file_format = file_format
            s.color_mode = color_mode
            s.color_depth = color_depth
            s.quality = quality
            if exr_codec:
                s.exr_codec = exr_codec
            img.save_render(out_path, scene=scene)
        finally:
            try:
                img.colorspace_settings.name = orig_cs
            except Exception:
                pass
            (
                s.file_format,
                s.color_mode,
                s.color_depth,
                s.quality,
                s.exr_codec,
                s.color_management,
                s.view_settings.view_transform,
                s.view_settings.look,
                s.view_settings.exposure,
                s.view_settings.gamma,
            ) = saved_state
    except Exception as exc:
        if warnings_out is not None:
            warnings_out.append(f"Kept original image '{img.name}' (re-encode to {file_format} failed: {exc})")
        return old_bytes, old_bytes

    if not os.path.isfile(out_path):
        return old_bytes, old_bytes

    new_bytes = os.path.getsize(out_path)
    if old_bytes > 0 and new_bytes >= old_bytes:
        return old_bytes, old_bytes

    new_img = None
    try:
        new_img = bpy.data.images.load(out_path, check_existing=False)
        try:
            new_img.colorspace_settings.name = orig_cs
        except Exception:
            pass
        if verify_pixel_exact and orig_pixels is not None:
            nw, nh = int(new_img.size[0]), int(new_img.size[1])
            if (nw, nh) != (w, h):
                bpy.data.images.remove(new_img)
                return old_bytes, old_bytes
            new_px = np.empty(nw * nh * 4, dtype=np.float32)
            new_img.pixels.foreach_get(new_px)
            # Check exact match in native precision (exact 0 for float EXR; <= 1e-6 for 8-bit lossless)
            tol = 0.0 if img.is_float else 1e-6
            if not bool(np.allclose(orig_pixels, new_px, atol=tol, rtol=0.0, equal_nan=True)):
                bpy.data.images.remove(new_img)
                if warnings_out is not None:
                    warnings_out.append(f"Kept original image '{img.name}' to preserve exact pixel values in LOSSLESS mode")
                return old_bytes, old_bytes

        new_img.alpha_mode = orig_alpha_mode
        new_img.use_fake_user = orig_fake_user
        new_img.use_half_precision = orig_half
        new_img.use_view_as_render = orig_view_render
        new_img.seam_margin = orig_seam
        try:
            new_img.display_aspect = orig_aspect
        except Exception:
            pass
        _copy_custom_props(img, new_img)
        new_img.pack()
        old_name = img.name
        new_img.filepath = "//" + old_name + ext_map[file_format]
        img.user_remap(new_img)
        bpy.data.images.remove(img)
        new_img.name = old_name
        actual = len(new_img.packed_file.data) if new_img.packed_file else new_bytes
        return old_bytes, actual
    except Exception as exc:
        if new_img is not None:
            try:
                bpy.data.images.remove(new_img)
            except Exception:
                pass
        if warnings_out is not None:
            warnings_out.append(f"Kept original image '{img.name}' (replace failed: {exc})")
        return old_bytes, old_bytes


def _optimize_packed_images(mode: str, image_codec: str = "WEBP", warnings_out: list[str] | None = None) -> tuple[int, int, bool]:
    import bpy

    if mode == "NONE":
        return 0, 0, False
    roles = _classify_images()
    codec = "AVIF" if str(image_codec or "WEBP").upper() == "AVIF" else "WEBP"
    if codec == "AVIF":
        supported = {i.identifier for i in bpy.context.scene.render.image_settings.bl_rna.properties["file_format"].enum_items}
        if "AVIF" not in supported:
            codec = "WEBP"
            if warnings_out is not None:
                warnings_out.append("AVIF codec not available in this build; fell back to WebP.")

    used_avif = False
    total_before = 0
    total_after = 0
    with tempfile.TemporaryDirectory(prefix="angelo_img_opt_") as tmp_dir:
        for img in list(bpy.data.images):
            if img.packed_file is None or getattr(img, "library", None) is not None:
                continue
            if _is_multi_tile_or_non_file_image(img):
                if warnings_out is not None:
                    warnings_out.append(f"Skipped multi-tile/non-file image '{img.name}' to preserve UDIM/sequence tiles.")
                continue
            r = roles.get(img.name) or {"color"}
            _is_gray, has_alpha = _image_pixel_stats(img)
            cmode = "RGBA" if has_alpha else "RGB"
            is_orm = img.name.endswith("_ORM")

            if "float_data" in r or ("hdri" not in r and img.is_float):
                # Displacement / height / float data: keep 32-bit lossless EXR PIZ in LOSSLESS & PERCEPTUAL
                if mode in ("LOSSLESS", "PERCEPTUAL"):
                    b, a = _reencode_packed_image(
                        img, tmp_dir, "OPEN_EXR", cmode, "32", 100,
                        exr_codec="PIZ", verify_pixel_exact=(mode == "LOSSLESS"), warnings_out=warnings_out,
                    )
                else:
                    b, a = _reencode_packed_image(
                        img, tmp_dir, "OPEN_EXR", cmode, "16", 85,
                        exr_codec="DWAA", warnings_out=warnings_out,
                    )
            elif "hdri" in r:
                if mode == "LOSSLESS":
                    b, a = _reencode_packed_image(
                        img, tmp_dir, "OPEN_EXR", cmode, "32", 100,
                        exr_codec="PIZ", verify_pixel_exact=True, warnings_out=warnings_out,
                    )
                elif mode == "PERCEPTUAL":
                    b, a = _reencode_packed_image(
                        img, tmp_dir, "OPEN_EXR", cmode, "16", 90,
                        exr_codec="DWAA", warnings_out=warnings_out,
                    )
                else:
                    b, a = _reencode_packed_image(
                        img, tmp_dir, "OPEN_EXR", cmode, "16", 75,
                        exr_codec="DWAB", warnings_out=warnings_out,
                    )
            elif mode == "LOSSLESS":
                b, a = _reencode_packed_image(
                    img, tmp_dir, "WEBP", cmode, "8", 100,
                    verify_pixel_exact=True, warnings_out=warnings_out,
                )
            elif mode == "PERCEPTUAL":
                if "normal" in r or is_orm:
                    # Keep Normal & packed ORM lossless WebP in PERCEPTUAL to prevent 4:2:0 channel bleed
                    b, a = _reencode_packed_image(
                        img, tmp_dir, "WEBP", cmode, "8", 100, warnings_out=warnings_out
                    )
                elif "scalar" in r:
                    q = 84 if codec == "AVIF" else 90
                    b, a = _reencode_packed_image(img, tmp_dir, codec, cmode, "8", q, warnings_out=warnings_out)
                    if codec == "AVIF" and a < b:
                        used_avif = True
                else:
                    q = 82 if codec == "AVIF" else 88
                    b, a = _reencode_packed_image(img, tmp_dir, codec, cmode, "8", q, warnings_out=warnings_out)
                    if codec == "AVIF" and a < b:
                        used_avif = True
            else:  # AGGRESSIVE
                if "normal" in r:
                    b, a = _reencode_packed_image(img, tmp_dir, "WEBP", cmode, "8", 94, warnings_out=warnings_out)
                elif is_orm or "scalar" in r:
                    q = 76 if codec == "AVIF" else 84
                    b, a = _reencode_packed_image(img, tmp_dir, codec, cmode, "8", q, warnings_out=warnings_out)
                    if codec == "AVIF" and a < b:
                        used_avif = True
                else:
                    q = 68 if codec == "AVIF" else 76
                    b, a = _reencode_packed_image(img, tmp_dir, codec, cmode, "8", q, warnings_out=warnings_out)
                    if codec == "AVIF" and a < b:
                        used_avif = True
            total_before += b
            total_after += a
    return total_before, total_after, used_avif


def _iter_action_fcurves(action):
    """Yield F-curves from either Blender 4.4+/5.x layered ChannelBags OR legacy ``action.fcurves`` (never both)."""
    layers = getattr(action, "layers", None)
    if layers is not None and len(layers) > 0:
        for layer in layers:
            for strip in getattr(layer, "strips", ()):
                if hasattr(strip, "channelbags"):
                    for bag in strip.channelbags:
                        for fc in bag.fcurves:
                            yield fc
        return
    fcurves = getattr(action, "fcurves", None)
    if fcurves is not None:
        for fc in fcurves:
            yield fc


def _mesh_max_texture_dim(mesh) -> int:
    max_dim = 0
    for mat in getattr(mesh, "materials", ()):
        if mat is None:
            continue
        nt = getattr(mat, "node_tree", None)
        if nt is None:
            continue
        for node in nt.nodes:
            if node.type == "TEX_IMAGE" and node.image is not None:
                sz = node.image.size
                if len(sz) >= 2:
                    max_dim = max(max_dim, int(sz[0]), int(sz[1]))
    return max_dim


def _quantize_weights_sparse(mesh, owner_obj, w_levels: int) -> None:
    """Sparse, sum-preserving vertex weight quantization that skips locked groups & keeps membership."""
    vgroups = owner_obj.vertex_groups
    n_g = len(vgroups)
    if n_g == 0:
        return
    locked = {gi for gi, vg in enumerate(vgroups) if bool(getattr(vg, "lock_weight", False))}
    # Map (group_idx, q_weight) -> [vertex_indices] for batched vg.add(..., 'REPLACE')
    updates: dict[tuple[int, float], list[int]] = {}
    levels_f = float(w_levels)
    min_step = 1.0 / levels_f

    for vi, v in enumerate(mesh.vertices):
        unlocked_entries = []
        for g in v.groups:
            gi = int(g.group)
            if gi < n_g and gi not in locked:
                unlocked_entries.append((gi, float(g.weight)))
        if not unlocked_entries:
            continue
        if len(unlocked_entries) == 1:
            gi, w = unlocked_entries[0]
            if w <= 0.0:
                continue  # Preserve explicit zero membership unchanged
            qw = max(min_step, round(w * levels_f) / levels_f)
            if abs(qw - w) > 1e-6:
                updates.setdefault((gi, qw), []).append(vi)
            continue

        orig_sum = sum(w for _, w in unlocked_entries)
        if orig_sum <= 1e-7:
            continue
        # Quantize non-zero weights while preserving non-zero membership and total weight sum
        q_pairs: list[list] = []
        for gi, w in unlocked_entries:
            if w <= 0.0:
                q_pairs.append([gi, 0.0, w])
            else:
                qw = max(min_step, round(w * levels_f) / levels_f)
                q_pairs.append([gi, qw, w])
        target_steps = max(1, int(round(orig_sum * levels_f)))
        cur_steps = sum(int(round(qp[1] * levels_f)) for qp in q_pairs if qp[2] > 0.0)
        diff_steps = target_steps - cur_steps
        if diff_steps != 0:
            # Adjust the largest positive group so sum stays faithful
            best = max((qp for qp in q_pairs if qp[2] > 0.0), key=lambda qp: qp[2], default=None)
            if best is not None:
                adjusted = max(min_step, min(1.0, (round(best[1] * levels_f) + diff_steps) / levels_f))
                best[1] = adjusted
        for gi, qw, orig_w in q_pairs:
            if orig_w > 0.0 and abs(qw - orig_w) > 1e-6:
                updates.setdefault((gi, qw), []).append(vi)

    for (gi, qw), idxs in updates.items():
        vgroups[gi].add(idxs, qw, "REPLACE")


def _apply_precision_compaction(level: str) -> dict[str, int]:
    import bpy
    import numpy as np

    if level == "NONE":
        return {}
    if level == "FINE":
        pos_drop, rel_tol, base_uv_bits, w_levels, fc_rel_tol, fc_drop = 10, 1e-4, 12, 64, 2e-4, 11
    else:  # MEDIUM
        pos_drop, rel_tol, base_uv_bits, w_levels, fc_rel_tol, fc_drop = 12, 5e-4, 10, 32, 1e-3, 13

    stats = {"meshes_compacted": 0, "fcurves_decimated": 0, "keyframes_removed": 0}
    for mesh in bpy.data.meshes:
        if getattr(mesh, "library", None) is not None:
            continue
        n_v = len(mesh.vertices)
        if n_v == 0:
            continue
        orig_co = np.empty(n_v * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", orig_co)
        eff_pos_drop = adaptive_pos_drop_bits(orig_co, pos_drop, rel_bbox_tol=rel_tol)
        if eff_pos_drop > 0:
            mesh.vertices.foreach_set("co", bitround_f32(orig_co, eff_pos_drop))

        if eff_pos_drop > 0 and mesh.shape_keys and len(mesh.shape_keys.key_blocks) > 0:
            basis_kb = mesh.shape_keys.key_blocks[0]
            orig_basis = np.empty(n_v * 3, dtype=np.float32)
            basis_kb.data.foreach_get("co", orig_basis)
            new_basis = bitround_f32(orig_basis, eff_pos_drop)
            basis_kb.data.foreach_set("co", new_basis)
            for kb in mesh.shape_keys.key_blocks[1:]:
                sk_co = np.empty(n_v * 3, dtype=np.float32)
                kb.data.foreach_get("co", sk_co)
                unchanged = sk_co == orig_basis
                rounded_sk = bitround_f32(sk_co, eff_pos_drop)
                rounded_sk[unchanged] = new_basis[unchanged]
                kb.data.foreach_set("co", rounded_sk)

        # Texture-aware UV precision: at least 2 grid steps per pixel of largest material texture
        max_tex = _mesh_max_texture_dim(mesh)
        min_tex_bits = int(math.ceil(math.log2(max(2, max_tex * 2)))) if max_tex > 0 else base_uv_bits
        eff_uv_bits = min(16, max(base_uv_bits, min_tex_bits))
        n_l = len(mesh.loops)
        for uv in mesh.uv_layers:
            arr = np.empty(n_l * 2, dtype=np.float32)
            uv.data.foreach_get("uv", arr)
            uv.data.foreach_set("uv", quantize_pow2_grid(arr, eff_uv_bits))

        owner_objs = [o for o in bpy.data.objects if o.type == "MESH" and o.data == mesh and len(o.vertex_groups) > 0]
        if len(owner_objs) == 1:
            _quantize_weights_sparse(mesh, owner_objs[0], w_levels)

        mesh.update()
        stats["meshes_compacted"] += 1

    for act in bpy.data.actions:
        if getattr(act, "library", None) is not None:
            continue
        for fc in list(_iter_action_fcurves(act)):
            if len(getattr(fc, "modifiers", ())) > 0:
                continue
            dp_l = str(getattr(fc, "data_path", "") or "").lower()
            if any(tok in dp_l for tok in _DISCRETE_FCURVE_TOKENS):
                continue
            kps = fc.keyframe_points
            n_k = len(kps)
            # Only simplify dense baked LINEAR curves; never destroy hand-keyed Bezier or CONSTANT holds
            if n_k < 8:
                continue
            if any(kp.interpolation != "LINEAR" for kp in kps):
                continue

            coords = np.empty(n_k * 2, dtype=np.float32)
            kps.foreach_get("co", coords)
            frames = coords[0::2]
            vals = coords[1::2]
            val_span = float(np.ptp(vals))
            eff_tol = max(1e-6, fc_rel_tol * max(0.05, min(10.0, val_span)))
            keep_idx = rdp_decimate_indices(frames, vals, eff_tol)
            if len(keep_idx) >= n_k:
                continue

            # Verify evaluated curve error across all keyframes before mutating
            kept_frames = frames[keep_idx]
            kept_vals = bitround_f32(vals[keep_idx], fc_drop)
            interp_check = np.interp(frames, kept_frames, kept_vals)
            if float(np.max(np.abs(vals - interp_check))) > eff_tol * 1.25:
                continue

            kept_meta = [
                (kps[i].type, kps[i].interpolation, kps[i].handle_left_type, kps[i].handle_right_type)
                for i in keep_idx
            ]
            kps.clear()
            kps.add(len(keep_idx))
            out_co = np.empty(len(keep_idx) * 2, dtype=np.float32)
            out_co[0::2] = kept_frames
            out_co[1::2] = kept_vals
            kps.foreach_set("co", out_co)
            for kp, (ktype, kinterp, hl, hr) in zip(kps, kept_meta):
                kp.type = ktype
                kp.interpolation = kinterp
                kp.handle_left_type = hl
                kp.handle_right_type = hr
            fc.update()
            stats["fcurves_decimated"] += 1
            stats["keyframes_removed"] += n_k - len(keep_idx)
    return stats


def compact_open_scene_in_place(
    *,
    preset: str = "LOSSLESS",
    image_codec: str = "WEBP",
    orm_pack: bool = True,
) -> dict:
    """Apply the selected compaction preset directly to the currently open ``bpy.data`` scene."""
    import bpy

    pr = str(preset or "LOSSLESS").upper()
    stats: dict[str, object] = {"preset": pr, "warnings": [], "changes_applied": [], "used_avif": False}
    if pr in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX"):
        return stats

    warnings_out: list[str] = []
    changes: list[str] = []
    fp = bpy.context.preferences.filepaths
    prev_preview = getattr(fp, "file_preview_type", None)
    try:
        if prev_preview is not None:
            fp.file_preview_type = "NONE"

        purged0 = _purge_orphans()
        stats["orphans_purged_initial"] = purged0
        if purged0:
            changes.append(f"purged {purged0} orphan datablock(s)")

        img_dedup = _deduplicate_images()
        stats["images_deduped"] = img_dedup
        if img_dedup:
            changes.append(f"deduplicated {img_dedup} identical image(s)")

        mesh_dedup, merged_meshes = _deduplicate_meshes()
        stats["meshes_deduped"] = mesh_dedup
        if mesh_dedup:
            stats["merged_meshes"] = merged_meshes
            changes.append(f"linked {mesh_dedup} identical duplicate mesh(es)")

        allow_byte_color = pr in ("PERCEPTUAL", "AGGRESSIVE")
        attr_opt = _optimize_mesh_attributes(allow_byte_color=allow_byte_color)
        stats["attr_opt"] = attr_opt
        if attr_opt.get("demoted_to_point"):
            changes.append(f"promoted {attr_opt['demoted_to_point']} CORNER color attribute(s) to POINT")
        if attr_opt.get("converted_to_byte_color"):
            changes.append(f"converted {attr_opt['converted_to_byte_color']} color attribute(s) to BYTE_COLOR")

        if pr in ("PERCEPTUAL", "AGGRESSIVE") and orm_pack:
            orm_n = _pack_orm_channels()
            stats["orm_materials_packed"] = orm_n
            if orm_n:
                changes.append(f"packed ORM channels on {orm_n} material(s)")

        img_mode = "LOSSLESS" if pr == "LOSSLESS" else ("PERCEPTUAL" if pr == "PERCEPTUAL" else "AGGRESSIVE")
        ib, ia, used_avif = _optimize_packed_images(img_mode, image_codec=image_codec, warnings_out=warnings_out)
        stats["images_bytes_before"] = ib
        stats["images_bytes_after"] = ia
        stats["used_avif"] = used_avif
        if ia < ib:
            changes.append(f"re-encoded packed textures ({ib / 1e6:.2f} -> {ia / 1e6:.2f} MB)")

        if pr == "PERCEPTUAL":
            prec = _apply_precision_compaction("FINE")
            stats["precision"] = prec
            if prec.get("meshes_compacted"):
                changes.append(f"fine precision compaction on {prec['meshes_compacted']} mesh(es)")
            if prec.get("keyframes_removed"):
                changes.append(f"removed {prec['keyframes_removed']} redundant linear keyframe(s)")
        elif pr == "AGGRESSIVE":
            prec = _apply_precision_compaction("MEDIUM")
            stats["precision"] = prec
            if prec.get("meshes_compacted"):
                changes.append(f"medium precision compaction on {prec['meshes_compacted']} mesh(es)")
            if prec.get("keyframes_removed"):
                changes.append(f"removed {prec['keyframes_removed']} redundant linear keyframe(s)")

        purged1 = _purge_orphans()
        stats["orphans_purged_final"] = purged1
        stats["warnings"] = warnings_out
        stats["changes_applied"] = changes
    finally:
        if prev_preview is not None:
            try:
                fp.file_preview_type = prev_preview
            except Exception:
                pass
    return stats


def _save_raw_snapshot(dest_dir: Path, *, relative_remap: bool, anchor_file: Path | None = None) -> bytes:
    """Save an uncompressed copy of the open scene and return its exact bytes cleanly."""
    import bpy

    tmp_leaf = f".angelo_snap_{secrets.token_hex(6)}.blend"
    tmp_file = dest_dir / tmp_leaf
    if anchor_file is not None:
        try:
            from ... import owned_paths

            if getattr(owned_paths, "_CREATE_BESIDE", None) is not None:
                tmp_file = Path(owned_paths.create_beside(anchor_file, tmp_leaf))
        except Exception:
            pass
    try:
        bpy.ops.wm.save_as_mainfile(
            filepath=str(tmp_file),
            copy=True,
            compress=False,
            relative_remap=bool(relative_remap),
        )
        return tmp_file.read_bytes()
    finally:
        try:
            if tmp_file.exists():
                tmp_file.unlink()
        except OSError:
            pass


def write_open_scene_compacted(
    output_path: str | os.PathLike[str],
    *,
    target_format: str = "BLEND",
    preset: str = "LOSSLESS",
    image_codec: str = "WEBP",
    orm_pack: bool = True,
    zstd_level: int = 19,
    seek_frame_mb: int = 4,
    seekable: bool = False,
    verify: bool = True,
    overwrite: bool = False,
) -> dict:
    """Compact the currently open scene and write either stock ``.blend`` or ``.angelo`` atomically.

    Preserves ``//`` relative texture and library paths by saving the final raw snapshot
    inside ``output_path.parent`` when rebasing is needed, and ``relative_remap=False`` otherwise.
    """
    import bpy

    if __package__:
        from .analyzer import min_blender_version_for_blend, parse_blend_header
        from .angelo_codec import (
            DEFAULT_SEEK_FRAME_MB,
            atomic_write_bytes,
            decode_angelo_bytes,
            encode_angelo_bytes,
            write_max_zstd_bytes,
            write_seekable_zstd_bytes,
        )
    else:
        addons_core = str(Path(__file__).resolve().parents[3])
        if addons_core not in sys.path:
            sys.path.insert(0, addons_core)
        from angelo_agent.studios.blend_compact.analyzer import min_blender_version_for_blend, parse_blend_header
        from angelo_agent.studios.blend_compact.angelo_codec import (
            DEFAULT_SEEK_FRAME_MB,
            atomic_write_bytes,
            decode_angelo_bytes,
            encode_angelo_bytes,
            write_max_zstd_bytes,
            write_seekable_zstd_bytes,
        )

    out_p = Path(output_path)
    if out_p.exists() and not overwrite:
        raise FileExistsError(
            f"Output file already exists: {out_p}. Pass overwrite=True (or --force) to replace it."
        )

    t0 = time.perf_counter()
    pr = str(preset or "LOSSLESS").upper()
    fmt = str(target_format or "BLEND").upper()
    content_lossy = pr in ("PERCEPTUAL", "AGGRESSIVE")
    cur_fp = str(bpy.data.filepath or "").strip()
    source_disk_bytes = Path(cur_fp).stat().st_size if (cur_fp and Path(cur_fp).is_file()) else None

    out_p.parent.mkdir(parents=True, exist_ok=True)
    need_rebase = False
    if cur_fp:
        try:
            need_rebase = Path(cur_fp).resolve().parent != out_p.resolve().parent
        except OSError:
            need_rebase = False

    with tempfile.TemporaryDirectory(prefix="angelo_compact_save_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        # Measure baseline raw bytes without ever touching relative paths
        raw_before = _save_raw_snapshot(tmp_root, relative_remap=False)
        raw_before_bytes = len(raw_before)

        fp = bpy.context.preferences.filepaths
        saved_preview = getattr(fp, "file_preview_type", None)
        try:
            if saved_preview is not None and pr not in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX"):
                fp.file_preview_type = "NONE"
            compact_stats = compact_open_scene_in_place(preset=pr, image_codec=image_codec, orm_pack=orm_pack)

            if pr in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX") and not need_rebase:
                raw_after = raw_before
            elif need_rebase:
                # Write temporary snapshot in output_path.parent so Blender rebases // paths cleanly!
                raw_after = _save_raw_snapshot(out_p.parent, relative_remap=True, anchor_file=out_p)
            else:
                raw_after = _save_raw_snapshot(tmp_root, relative_remap=False)
        finally:
            if saved_preview is not None:
                try:
                    fp.file_preview_type = saved_preview
                except Exception:
                    pass

    _hsz, bhead_kind, _end, blend_ver = parse_blend_header(raw_after)
    used_avif = bool(compact_stats.get("used_avif", False))
    warnings_out = list(compact_stats.get("warnings") or ())
    changes_applied = list(compact_stats.get("changes_applied") or ())

    if fmt == "ANGELO":
        payload, codec_meta = encode_angelo_bytes(raw_after, zstd_level=zstd_level)
        if verify:
            _restored, dec_meta = decode_angelo_bytes(payload, verify_sha256=True)
            if dec_meta["sha256"] != codec_meta["sha256"]:
                raise RuntimeError("Post-encode SHA-256 verification failed")
            codec_meta["sha256_verified"] = True
        else:
            codec_meta["sha256_verified"] = False
        atomic_write_bytes(out_p, payload, overwrite=overwrite)
        res = {
            "format": "angelo",
            "output_path": str(out_p),
            "preset": pr,
            "content_lossy": content_lossy,
            "bit_exact_source": pr in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX"),
            "min_blender_version": min_blender_version_for_blend(
                bhead_kind, blend_ver, zstd_compressed=True, uses_avif=used_avif
            ),
            "raw_before_bytes": raw_before_bytes,
            "raw_after_bytes": len(raw_after),
            "output_bytes": len(payload),
            "ratio_vs_raw": round(raw_before_bytes / max(1, len(payload)), 2),
            "sha256": codec_meta["sha256"],
            "sha256_verified": codec_meta["sha256_verified"],
            "changes_applied": changes_applied,
            "warnings": warnings_out,
            "stats": compact_stats,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }
        if source_disk_bytes is not None:
            res["source_disk_bytes"] = source_disk_bytes
            res["ratio_vs_source_disk"] = round(source_disk_bytes / max(1, len(payload)), 2)
        return res

    # Stock-Blender-compatible .blend output
    eff_seek_mb = max(1, min(15, int(seek_frame_mb or DEFAULT_SEEK_FRAME_MB)))
    if pr == "RAW":
        out_bytes = raw_after
        zstd_mode = "NONE"
        zstd_used = False
    elif pr == "ZSTD_SEEKABLE" or seekable:
        out_bytes = write_seekable_zstd_bytes(
            raw_after, frame_size=eff_seek_mb * 1024 * 1024, level=zstd_level
        )
        zstd_mode = f"SEEKABLE_{eff_seek_mb}M_L{int(zstd_level)}"
        zstd_used = True
    else:
        out_bytes = write_max_zstd_bytes(raw_after, level=zstd_level)
        zstd_mode = f"SINGLE_LDM_W27_L{int(zstd_level)}"
        zstd_used = True

    atomic_write_bytes(out_p, out_bytes, overwrite=overwrite)
    res = {
        "format": "blend",
        "stock_blender_compatible": True,
        "min_blender_version": min_blender_version_for_blend(
            bhead_kind, blend_ver, zstd_compressed=zstd_used, uses_avif=used_avif
        ),
        "output_path": str(out_p),
        "preset": pr,
        "content_lossy": content_lossy,
        "bit_exact_source": pr in ("RAW", "ZSTD_SEEKABLE", "ZSTD_MAX"),
        "zstd_mode": zstd_mode,
        "raw_before_bytes": raw_before_bytes,
        "raw_after_bytes": len(raw_after),
        "output_bytes": len(out_bytes),
        "ratio_vs_raw": round(raw_before_bytes / max(1, len(out_bytes)), 2),
        "changes_applied": changes_applied,
        "warnings": warnings_out,
        "stats": compact_stats,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }
    if source_disk_bytes is not None:
        res["source_disk_bytes"] = source_disk_bytes
        res["ratio_vs_source_disk"] = round(source_disk_bytes / max(1, len(out_bytes)), 2)
    return res


def _worker_main() -> None:
    """Isolated background worker entrypoint for non-destructive copy saves & library link remapping."""
    import bpy

    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    if len(argv) < 1:
        raise SystemExit("Missing JSON payload path for blend_compact worker")
    cfg = json.loads(Path(argv[0]).read_text(encoding="utf-8"))

    # Optional relative library link remapping when packing out-of-tree linked libraries into a bundle
    lib_remap = cfg.get("library_remap") or {}
    if isinstance(lib_remap, dict) and lib_remap:
        for lib in bpy.data.libraries:
            raw_fp = str(getattr(lib, "filepath", "") or "").strip()
            if raw_fp in lib_remap:
                lib.filepath = str(lib_remap[raw_fp])
            else:
                try:
                    abs_fp = str(Path(bpy.path.abspath(raw_fp)).resolve())
                except Exception:
                    abs_fp = ""
                if abs_fp and abs_fp in lib_remap:
                    lib.filepath = str(lib_remap[abs_fp])

    res = write_open_scene_compacted(
        cfg["output_path"],
        target_format=cfg.get("target_format", "BLEND"),
        preset=cfg.get("preset", "LOSSLESS"),
        image_codec=cfg.get("image_codec", "WEBP"),
        orm_pack=bool(cfg.get("orm_pack", True)),
        zstd_level=int(cfg.get("zstd_level", 19)),
        seek_frame_mb=int(cfg.get("seek_frame_mb", 4)),
        seekable=bool(cfg.get("seekable", False)),
        verify=bool(cfg.get("verify", True)),
        overwrite=bool(cfg.get("overwrite", False)),
    )
    Path(cfg["result_json_path"]).write_text(json.dumps(res), encoding="utf-8")


if __name__ == "__main__":
    _worker_main()
