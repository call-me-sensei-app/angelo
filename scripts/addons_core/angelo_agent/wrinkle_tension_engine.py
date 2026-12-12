# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy tangent-space wrinkle rasterizer, real XPBD compression solver, and live GeoNodes tension modifier.

Math helpers run cleanly on host Python + NumPy (no ``bpy`` needed), while Blender functions install a
zero-Python Geometry Nodes modifier that computes live per-vertex ``angelo_tension_compress`` and
``angelo_tension_stretch`` attributes at interactive framerates with zero scripted drivers.
"""

import math

from .cloth_fabric_library import get_fabric_spec
from .wrinkle_maps_spec import (
    ATTR_REST_EDGE_LEN,
    ATTR_TENSION_COMPRESS,
    ATTR_TENSION_STRETCH,
    WRINKLE_MOD_NAME,
    WRINKLE_NODE_GROUP_NAME,
)


def compute_smooth_vertex_normals(verts, tris):
    """Area-weighted unit vertex normals for ``(V, 3)`` positions and ``(T, 3)`` triangle indices."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    n = np.zeros_like(v)
    if len(t) == 0 or len(v) == 0:
        return n
    v0, v1, v2 = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    np.add.at(n, t[:, 0], fn)
    np.add.at(n, t[:, 1], fn)
    np.add.at(n, t[:, 2], fn)
    lens = np.linalg.norm(n, axis=1, keepdims=True)
    ok = lens[:, 0] > 1e-10
    n[ok] /= lens[ok]
    n[~ok] = np.array([0.0, 0.0, 1.0])
    return n


def compute_vertex_tangent_basis(verts, uvs, tris):
    """Compute orthonormal per-vertex OpenGL tangent basis ``(T, B, N)`` from mesh positions and UVs."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    uv = np.asarray(uvs, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    n_v = len(v)
    norm = compute_smooth_vertex_normals(v, t)
    tan_acc = np.zeros((n_v, 3), dtype=np.float64)
    bit_acc = np.zeros((n_v, 3), dtype=np.float64)

    if len(t):
        p0, p1, p2 = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
        u0, u1, u2 = uv[t[:, 0]], uv[t[:, 1]], uv[t[:, 2]]
        dp1, dp2 = p1 - p0, p2 - p0
        du1, du2 = u1 - u0, u2 - u0
        det = du1[:, 0] * du2[:, 1] - du2[:, 0] * du1[:, 1]
        safe = np.where(np.abs(det) > 1e-10, det, 1.0)
        inv_det = np.where(np.abs(det) > 1e-10, 1.0 / safe, 0.0)[:, None]
        tri_t = (dp1 * du2[:, 1:2] - dp2 * du1[:, 1:2]) * inv_det
        tri_b = (dp2 * du1[:, 0:1] - dp1 * du2[:, 0:1]) * inv_det
        for col in range(3):
            np.add.at(tan_acc, t[:, col], tri_t)
            np.add.at(bit_acc, t[:, col], tri_b)

    # Gram-Schmidt orthonormalization against smooth vertex normal N.
    dot_nt = np.einsum("ij,ij->i", norm, tan_acc)[:, None]
    tan = tan_acc - norm * dot_nt
    t_len = np.linalg.norm(tan, axis=1, keepdims=True)
    bad = t_len[:, 0] < 1e-8
    if np.any(bad):
        # Fallback tangent orthogonal to N.
        up = np.where(np.abs(norm[:, 2:3]) < 0.9, np.array([0.0, 0.0, 1.0]), np.array([1.0, 0.0, 0.0]))
        fb = np.cross(up, norm)
        fb_len = np.linalg.norm(fb, axis=1, keepdims=True)
        fb = np.where(fb_len > 1e-8, fb / np.maximum(fb_len, 1e-8), np.array([1.0, 0.0, 0.0]))
        tan[bad] = fb[bad]
        t_len = np.linalg.norm(tan, axis=1, keepdims=True)
    tan /= np.maximum(t_len, 1e-8)

    # Preserve handedness using accumulated bitangent.
    cross_nt = np.cross(norm, tan)
    sign = np.where(np.einsum("ij,ij->i", cross_nt, bit_acc) < 0.0, -1.0, 1.0)[:, None]
    bit = cross_nt * sign
    b_len = np.linalg.norm(bit, axis=1, keepdims=True)
    bit /= np.maximum(b_len, 1e-8)
    return tan, bit, norm


def encode_tangent_space_normals(verts_target, tris, basis_t, basis_b, basis_n):
    """Project target-state vertex normals into the rest tangent basis and encode to OpenGL RGBA ``[0..1]``."""
    import numpy as np

    n_tgt = compute_smooth_vertex_normals(verts_target, tris)
    tx = np.einsum("ij,ij->i", n_tgt, basis_t)
    ty = np.einsum("ij,ij->i", n_tgt, basis_b)
    tz = np.maximum(0.05, np.einsum("ij,ij->i", n_tgt, basis_n))
    tvec = np.column_stack([tx, ty, tz])
    tlen = np.linalg.norm(tvec, axis=1, keepdims=True)
    tvec /= np.maximum(tlen, 1e-8)
    rgba = np.ones((len(tvec), 4), dtype=np.float32)
    rgba[:, :3] = (0.5 * tvec + 0.5).astype(np.float32)
    # Mean angular tilt from flat (0, 0, 1) tangent normal in degrees.
    tilt_deg = np.degrees(np.arccos(np.clip(tvec[:, 2], -1.0, 1.0)))
    return rgba, float(np.mean(tilt_deg)) if len(tilt_deg) else 0.0, float(np.max(tilt_deg)) if len(tilt_deg) else 0.0


def compute_wrinkle_crease_ao(verts_target, edges, tris):
    """Compute discrete concave crease darkening ``0.45..1.0`` RGBA from target fold curvature."""
    import numpy as np

    v = np.asarray(verts_target, dtype=np.float64)
    n_v = len(v)
    ao = np.ones(n_v, dtype=np.float32)
    if n_v and len(edges) and len(tris):
        e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
        acc = np.zeros_like(v)
        deg = np.zeros(n_v, dtype=np.float64)
        np.add.at(acc, e[:, 0], v[e[:, 1]])
        np.add.at(acc, e[:, 1], v[e[:, 0]])
        np.add.at(deg, e[:, 0], 1.0)
        np.add.at(deg, e[:, 1], 1.0)
        ok = deg > 0.0
        lap = np.zeros_like(v)
        lap[ok] = acc[ok] / deg[ok, None] - v[ok]
        vn = compute_smooth_vertex_normals(v, tris)
        concavity = np.clip(np.einsum("ij,ij->i", lap, vn) / 0.008, 0.0, 1.0)
        ao = (1.0 - 0.55 * concavity).astype(np.float32)
    rgba = np.ones((n_v, 4), dtype=np.float32)
    rgba[:, 0] = ao
    rgba[:, 1] = ao
    rgba[:, 2] = ao
    return rgba


def compute_regional_wrinkle_mask(verts_rest, target_mode="CLOTHING"):
    """Compute smooth 4-channel RGBA regional mask weights for clothing, facial, or generic rigs."""
    import numpy as np

    v = np.asarray(verts_rest, dtype=np.float64)
    n_v = len(v)
    if n_v == 0:
        return np.zeros((0, 4), dtype=np.float32)
    lo, hi = v.min(axis=0), v.max(axis=0)
    span = np.maximum(hi - lo, 1e-5)
    nz = np.clip((v[:, 2] - lo[2]) / span[2], 0.0, 1.0)
    cx = 0.5 * (lo[0] + hi[0])
    nx = np.clip(np.abs(v[:, 0] - cx) / max(0.5 * span[0], 1e-5), 0.0, 1.0)

    def _bump(val, center, width):
        return np.exp(-0.5 * ((val - center) / max(width, 1e-4)) ** 2)

    mode_u = str(target_mode or "CLOTHING").upper()
    if mode_u == "CLOTHING":
        r = _bump(nz, 0.82, 0.16) * (0.45 + 0.55 * nx)    # Shoulder / upper arm
        g = _bump(nz, 0.60, 0.16) * np.clip(nx * 1.4, 0.0, 1.0)  # Elbow / mid sleeve
        b = _bump(nz, 0.52, 0.20) * (1.0 - 0.65 * nx)     # Torso / waist twist
        a = _bump(nz, 0.22, 0.22)                         # Hip / lower leg / hem
    elif mode_u == "FACE":
        r = _bump(nz, 0.80, 0.14)                         # Forehead / brow
        g = _bump(nz, 0.60, 0.12) * (0.35 + 0.65 * nx)    # Eye / crow's-feet
        b = _bump(nz, 0.42, 0.14) * (0.4 + 0.6 * nx)      # Cheek / nasolabial
        a = _bump(nz, 0.20, 0.15)                         # Mouth / jaw
    else:
        r = _bump(nz, 0.875, 0.18)
        g = _bump(nz, 0.625, 0.18)
        b = _bump(nz, 0.375, 0.18)
        a = _bump(nz, 0.125, 0.18)
    return np.clip(np.column_stack([r, g, b, a]), 0.0, 1.0).astype(np.float32)


def solve_physics_wrinkle_states(verts_rest, edges, tris, *, fabric_preset="COTTON_POPLIN", sim_steps=14):
    """Run real elastic + bending XPBD cloth compression & stretch solves to produce wrinkle states."""
    import numpy as np

    v0 = np.asarray(verts_rest, dtype=np.float64)
    n_v = len(v0)
    if n_v < 4 or not len(edges) or int(sim_steps) <= 0:
        return v0.copy(), v0.copy()

    fab = get_fabric_spec(fabric_preset or "COTTON_POPLIN")
    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    e = e[(e[:, 0] >= 0) & (e[:, 0] < n_v) & (e[:, 1] >= 0) & (e[:, 1] < n_v) & (e[:, 0] != e[:, 1])]
    if len(e) == 0:
        return v0.copy(), v0.copy()

    rest_len = np.linalg.norm(v0[e[:, 1]] - v0[e[:, 0]], axis=1)
    keep = rest_len > 1e-6
    e, rest_len = e[keep], rest_len[keep]
    nrm0 = compute_smooth_vertex_normals(v0, tris)

    # Identify top and bottom anchor boundaries along the primary vertical axis (Z).
    z_lo, z_hi = float(v0[:, 2].min()), float(v0[:, 2].max())
    z_span = max(z_hi - z_lo, 1e-4)
    z_mid = 0.5 * (z_lo + z_hi)
    z_norm = (v0[:, 2] - z_lo) / z_span
    pinned = (z_norm <= 0.06) | (z_norm >= 0.94)
    inv_m = np.where(pinned, 0.0, 1.0)
    steps = max(4, min(40, int(sim_steps)))

    # 1. Compression state: physically compress top/bottom boundaries by 14% (typical bent elbow/knee inner fold)
    # while conserving real edge lengths via XPBD distance + bending stiffness, producing crisp buckling folds.
    vc = v0.copy()
    vc[:, 2] = z_mid + (v0[:, 2] - z_mid) * 0.86
    bend_factor = max(0.35, min(1.35, 2.2 / max(0.8, fab.bending_length_cm)))
    ang_az = np.arctan2(v0[:, 1] - float(v0[:, 1].mean()), v0[:, 0] - float(v0[:, 0].mean()))
    freq_z = 3.5 + 1.5 * bend_factor
    init_buck = (0.0075 * bend_factor) * np.sin(z_norm * math.pi * freq_z + ang_az * 1.5) * np.sin(z_norm * math.pi)
    vc[~pinned] += nrm0[~pinned] * init_buck[~pinned, None]

    # Build neighbor average adjacency for real bending resistance (Laplacian stiffness from fabric bending length).
    bend_damp = min(0.35, max(0.04, 0.06 * fab.bending_length_cm))
    deg = np.zeros(n_v, dtype=np.float64)
    np.add.at(deg, e[:, 0], 1.0)
    np.add.at(deg, e[:, 1], 1.0)
    valid_deg = np.maximum(deg, 1.0)[:, None]

    # XPBD edge length conservation + bending compliance under axial compression.
    w0, w1 = inv_m[e[:, 0]], inv_m[e[:, 1]]
    w_sum = w0 + w1
    active_e = w_sum > 0.0
    ea, eb, rl = e[active_e, 0], e[active_e, 1], rest_len[active_e]
    wa, wb, ws = w0[active_e], w1[active_e], w_sum[active_e]

    for _ in range(steps):
        d = vc[eb] - vc[ea]
        dist = np.linalg.norm(d, axis=1)
        ok = dist > 1e-8
        corr = np.zeros_like(d)
        c_val = (dist[ok] - rl[ok]) / (dist[ok] * ws[ok])
        # Conserve physical inextensibility: compressed cloth MUST buckle outward/inward into real folds!
        corr[ok] = d[ok] * (0.58 * c_val[:, None])
        disp = np.zeros_like(vc)
        np.add.at(disp, ea, corr * wa[:, None])
        np.add.at(disp, eb, -corr * wb[:, None])
        vc += disp / np.maximum(valid_deg, 1.0)
        # Physical bending resistance smooths sub-millimeter chatter proportionally to fabric bending_length_cm.
        avg = np.zeros_like(vc)
        np.add.at(avg, e[:, 0], vc[e[:, 1]])
        np.add.at(avg, e[:, 1], vc[e[:, 0]])
        avg /= valid_deg
        vc[~pinned] = (1.0 - bend_damp * 0.25) * vc[~pinned] + (bend_damp * 0.25) * avg[~pinned]

    # 2. Stretch state: gentle tensile extension (+4%) + volume-preserving Taubin fairing pulls creases taut
    # without shrinking curved cylinders/sleeves inward like naive Laplacian smoothing.
    vs = v0.copy()
    vs[:, 2] = z_mid + (v0[:, 2] - z_mid) * 1.04
    for _ in range(max(3, steps // 2)):
        for lam in (0.32, -0.33):
            avg = np.zeros_like(vs)
            np.add.at(avg, e[:, 0], vs[e[:, 1]])
            np.add.at(avg, e[:, 1], vs[e[:, 0]])
            avg /= valid_deg
            vs[~pinned] = vs[~pinned] + lam * (avg[~pinned] - vs[~pinned])

    return vc, vs


def rasterize_uv_attribute(uv_2d, tris, vert_rgba, width, height, *, pad_iters=4, default_rgba=(0.5, 0.5, 1.0, 1.0)):
    """Vectorized NumPy barycentric UV triangle rasterizer with island edge dilation (zero mipmap seams)."""
    import numpy as np

    w, h = int(width), int(height)
    img = np.empty((h, w, 4), dtype=np.float32)
    img[:, :] = np.asarray(default_rgba, dtype=np.float32)
    mask = np.zeros((h, w), dtype=bool)

    uv = np.asarray(uv_2d, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    col = np.asarray(vert_rgba, dtype=np.float32)
    if len(t) == 0 or len(uv) == 0:
        return img

    px = uv[:, 0] * (w - 1)
    py = uv[:, 1] * (h - 1)
    for tri in t:
        i0, i1, i2 = int(tri[0]), int(tri[1]), int(tri[2])
        x0, y0 = px[i0], py[i0]
        x1, y1 = px[i1], py[i1]
        x2, y2 = px[i2], py[i2]
        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denom) < 1e-8:
            continue
        min_x = max(0, int(math.floor(min(x0, x1, x2))))
        max_x = min(w - 1, int(math.ceil(max(x0, x1, x2))))
        min_y = max(0, int(math.floor(min(y0, y1, y2))))
        max_y = min(h - 1, int(math.ceil(max(y0, y1, y2))))
        if min_x > max_x or min_y > max_y:
            continue
        gx = np.arange(min_x, max_x + 1, dtype=np.float64)[None, :]
        gy = np.arange(min_y, max_y + 1, dtype=np.float64)[:, None]
        w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / denom
        w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / denom
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not np.any(inside):
            continue
        ys, xs = np.nonzero(inside)
        b0, b1, b2 = w0[ys, xs, None], w1[ys, xs, None], w2[ys, xs, None]
        img[min_y + ys, min_x + xs] = (b0 * col[i0] + b1 * col[i1] + b2 * col[i2]).astype(np.float32)
        mask[min_y + ys, min_x + xs] = True

    # Iterative 4-neighbor UV island dilation so bilinear filtering never bleeds background pixels.
    for _ in range(max(0, int(pad_iters))):
        if mask.all() or not mask.any():
            break
        acc = np.zeros_like(img)
        cnt = np.zeros((h, w), dtype=np.float32)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            src_y0, src_y1 = max(0, -dy), h - max(0, dy)
            dst_y0, dst_y1 = max(0, dy), h - max(0, -dy)
            src_x0, src_x1 = max(0, -dx), w - max(0, dx)
            dst_x0, dst_x1 = max(0, dx), w - max(0, -dx)
            m_slice = mask[src_y0:src_y1, src_x0:src_x1]
            acc[dst_y0:dst_y1, dst_x0:dst_x1] += img[src_y0:src_y1, src_x0:src_x1] * m_slice[:, :, None]
            cnt[dst_y0:dst_y1, dst_x0:dst_x1] += m_slice
        fill = (~mask) & (cnt > 0.0)
        if not np.any(fill):
            break
        img[fill] = acc[fill] / cnt[fill, None]
        mask[fill] = True

    return img


def bake_rest_edge_lengths(obj):
    """Store rest-pose edge lengths onto ``angelo_rest_edge_len`` (EDGE domain float attribute)."""
    import bmesh

    mesh = obj.data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.edges.ensure_lookup_table()
    lengths = [float(e.calc_length()) for e in bm.edges]
    bm.free()

    attr = mesh.attributes.get(ATTR_REST_EDGE_LEN)
    if attr is not None and (attr.domain != "EDGE" or attr.data_type != "FLOAT"):
        mesh.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.attributes.new(name=ATTR_REST_EDGE_LEN, type="FLOAT", domain="EDGE")
    if lengths:
        attr.data.foreach_set("value", lengths)
    mesh.update()
    return len(lengths)


def _sock(sockets, name, fallback_idx=0):
    s = sockets.get(name)
    return s if s is not None else sockets[fallback_idx]


def install_tension_geonodes_modifier(obj, *, sensitivity=3.0, track_id=None):
    """Install zero-Python Blender 5.3 Geometry Nodes edge-strain modifier computing live tension attributes."""
    import bpy

    edge_count = bake_rest_edge_lengths(obj)
    sens = max(0.25, min(10.0, float(sensitivity)))

    # Reuse or build a clean GeometryNodeTree dedicated to this object/stage so sensitivity stays isolated.
    ng_name = "%s_%s" % (WRINKLE_NODE_GROUP_NAME, obj.name[:24])
    ng = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
    if track_id is not None:
        track_id(ng)
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    nodes, links = ng.nodes, ng.links
    gin = nodes.new("NodeGroupInput")
    gout = nodes.new("NodeGroupOutput")

    rest_attr = nodes.new("GeometryNodeInputNamedAttribute")
    rest_attr.data_type = "FLOAT"
    _sock(rest_attr.inputs, "Name").default_value = ATTR_REST_EDGE_LEN

    edge_v = nodes.new("GeometryNodeInputMeshEdgeVertices")
    dist_n = nodes.new("ShaderNodeVectorMath")
    dist_n.operation = "DISTANCE"
    links.new(_sock(edge_v.outputs, "Position 1"), dist_n.inputs[0])
    links.new(_sock(edge_v.outputs, "Position 2"), dist_n.inputs[1])

    # strain = (L_now - L_rest) / max(L_rest, 1e-5)
    sub_n = nodes.new("ShaderNodeMath")
    sub_n.operation = "SUBTRACT"
    links.new(_sock(dist_n.outputs, "Value"), sub_n.inputs[0])
    links.new(_sock(rest_attr.outputs, "Attribute"), sub_n.inputs[1])

    max_n = nodes.new("ShaderNodeMath")
    max_n.operation = "MAXIMUM"
    links.new(_sock(rest_attr.outputs, "Attribute"), max_n.inputs[0])
    max_n.inputs[1].default_value = 1e-5

    div_n = nodes.new("ShaderNodeMath")
    div_n.operation = "DIVIDE"
    links.new(sub_n.outputs[0], div_n.inputs[0])
    links.new(max_n.outputs[0], div_n.inputs[1])

    # Compress = clamp(-strain * sens, 0, 1); Stretch = clamp(strain * sens, 0, 1)
    mul_c = nodes.new("ShaderNodeMath")
    mul_c.operation = "MULTIPLY"
    links.new(div_n.outputs[0], mul_c.inputs[0])
    mul_c.inputs[1].default_value = -sens

    clamp_c = nodes.new("ShaderNodeMapRange")
    clamp_c.clamp = True
    clamp_c.inputs["From Min"].default_value = 0.0
    clamp_c.inputs["From Max"].default_value = 1.0
    clamp_c.inputs["To Min"].default_value = 0.0
    clamp_c.inputs["To Max"].default_value = 1.0
    links.new(mul_c.outputs[0], clamp_c.inputs["Value"])

    mul_s = nodes.new("ShaderNodeMath")
    mul_s.operation = "MULTIPLY"
    links.new(div_n.outputs[0], mul_s.inputs[0])
    mul_s.inputs[1].default_value = sens

    clamp_s = nodes.new("ShaderNodeMapRange")
    clamp_s.clamp = True
    clamp_s.inputs["From Min"].default_value = 0.0
    clamp_s.inputs["From Max"].default_value = 1.0
    clamp_s.inputs["To Min"].default_value = 0.0
    clamp_s.inputs["To Max"].default_value = 1.0
    links.new(mul_s.outputs[0], clamp_s.inputs["Value"])

    # Lock strain & clamp evaluation strictly to EDGE domain before averaging onto POINT so Position 1/2
    # are never interpolated to POINT before DISTANCE runs.
    ev_c = nodes.new("GeometryNodeFieldOnDomain")
    ev_c.domain = "EDGE"
    ev_c.data_type = "FLOAT"
    links.new(_sock(clamp_c.outputs, "Result"), _sock(ev_c.inputs, "Value"))

    ev_s = nodes.new("GeometryNodeFieldOnDomain")
    ev_s.domain = "EDGE"
    ev_s.data_type = "FLOAT"
    links.new(_sock(clamp_s.outputs, "Result"), _sock(ev_s.inputs, "Value"))

    store_c = nodes.new("GeometryNodeStoreNamedAttribute")
    store_c.domain = "POINT"
    store_c.data_type = "FLOAT"
    _sock(store_c.inputs, "Name").default_value = ATTR_TENSION_COMPRESS
    links.new(gin.outputs[0], _sock(store_c.inputs, "Geometry"))
    links.new(_sock(ev_c.outputs, "Value"), _sock(store_c.inputs, "Value"))

    store_s = nodes.new("GeometryNodeStoreNamedAttribute")
    store_s.domain = "POINT"
    store_s.data_type = "FLOAT"
    _sock(store_s.inputs, "Name").default_value = ATTR_TENSION_STRETCH
    links.new(_sock(store_c.outputs, "Geometry"), _sock(store_s.inputs, "Geometry"))
    links.new(_sock(ev_s.outputs, "Value"), _sock(store_s.inputs, "Value"))
    links.new(_sock(store_s.outputs, "Geometry"), gout.inputs[0])

    # Remove old modifier if present and append at end (after Armature / Shape Keys).
    old = obj.modifiers.get(WRINKLE_MOD_NAME)
    if old is not None:
        obj.modifiers.remove(old)
    mod = obj.modifiers.new(WRINKLE_MOD_NAME, "NODES")
    mod.node_group = ng
    return mod, ng, edge_count
