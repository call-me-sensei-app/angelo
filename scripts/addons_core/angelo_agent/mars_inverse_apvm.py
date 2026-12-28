# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-14 (INVERSE-APVM): Cross-platform geometric mesh/GLB-to-APVM-Lite decompiler (NO_NUMPY_OK)."""
import base64, json, keyword, math, os, re, struct, time
from . import perf_flags

_GLB_MAGIC, _CHUNK_JSON, _CHUNK_BIN = b"glTF", 0x4E4F534A, 0x004E4942
_COMP_FMT = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
_TYPE_CNT = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
_NORM_DENOM = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}
_WORLD_FRAME = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
_PRIM_BIAS = {"sphere": 0.0, "box": 1e-4, "cyl": 2e-4, "torus": 3e-4, "cone": 4e-4}
_APVM_RESERVED = frozenset("box cyl cone sphere ico torus plane grid mesh profile surface terrain mat checker_mat shader_patch tree anime_hero anime_eyes anime_garment anime_hair weather generate repeat op camera light sky cycles set_scene measure assert_check shot deliver math help print range len enumerate zip sum sorted list dict tuple str int float bool angles linspace vec3 sin cos tan sqrt abs min max round floor ceil pow radians rad degrees deg hypot clamp lerp mix".split())

class InverseApvmError(ValueError): pass
class InverseApvmDisabledError(InverseApvmError): pass

def _dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def _norm(v): return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
def _rms(vals): return math.sqrt(sum(x * x for x in vals) / max(len(vals), 1))
def _unit(v): n = _norm(v); return (v[0] / n, v[1] / n, v[2] / n) if n > 1e-12 else (0.0, 0.0, 1.0)
def _mat4_mul(a, b): return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]
def _mat4_pt(m, p): return (m[0][0] * p[0] + m[0][1] * p[1] + m[0][2] * p[2] + m[0][3], m[1][0] * p[0] + m[1][1] * p[1] + m[1][2] * p[2] + m[1][3], m[2][0] * p[0] + m[2][1] * p[1] + m[2][2] * p[2] + m[2][3])

def _node_matrix(node):
    if isinstance(node.get("matrix"), list) and len(node["matrix"]) == 16:
        raw = [float(v) for v in node["matrix"]]; return [[raw[c * 4 + r] for c in range(4)] for r in range(4)]
    tx, ty, tz = [float(v) for v in node.get("translation", (0.0, 0.0, 0.0))]
    qx, qy, qz, qw = [float(v) for v in node.get("rotation", (0.0, 0.0, 0.0, 1.0))]
    qn = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
    if qn > 1e-12: qx, qy, qz, qw = qx / qn, qy / qn, qz / qn, qw / qn
    sx, sy, sz = [float(v) for v in node.get("scale", (1.0, 1.0, 1.0))]
    return [[(1.0 - 2.0 * (qy * qy + qz * qz)) * sx, 2.0 * (qx * qy - qz * qw) * sy, 2.0 * (qx * qz + qy * qw) * sz, tx],
            [2.0 * (qx * qy + qz * qw) * sx, (1.0 - 2.0 * (qx * qx + qz * qz)) * sy, 2.0 * (qy * qz - qx * qw) * sz, ty],
            [2.0 * (qx * qz - qy * qw) * sx, 2.0 * (qy * qz + qx * qw) * sy, (1.0 - 2.0 * (qx * qx + qy * qy)) * sz, tz], [0.0, 0.0, 0.0, 1.0]]

def _read_accessor(gltf, buffers, acc_idx):
    acc = gltf["accessors"][acc_idx]
    ctype, ncomp, count = int(acc["componentType"]), _TYPE_CNT[acc["type"]], int(acc["count"])
    cfmt, csz = _COMP_FMT[ctype]; bv_idx = acc.get("bufferView")
    if bv_idx is None: return [(0.0,) * ncomp] * count if ncomp > 1 else [0] * count
    bv = gltf["bufferViews"][bv_idx]
    buf, off = buffers[int(bv.get("buffer", 0))], int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    stride, fmt, denom = int(bv.get("byteStride") or (csz * ncomp)), "<" + cfmt * ncomp, (_NORM_DENOM.get(ctype) if acc.get("normalized") else None)
    out = []
    for i in range(count):
        vals = struct.unpack_from(fmt, buf, off + i * stride)
        if denom: vals = tuple(max(-1.0, v / denom) for v in vals)
        out.append(vals[0] if ncomp == 1 else vals)
    return out

def _extract_material(gltf, mat_idx):
    mats = gltf.get("materials") or ()
    if mat_idx is None or not (0 <= mat_idx < len(mats)): return None
    m, pbr = mats[mat_idx], mats[mat_idx].get("pbrMetallicRoughness") or {}
    raw_c, has_tex = pbr.get("baseColorFactor") or (0.8, 0.8, 0.8, 1.0), "metallicRoughnessTexture" in pbr
    return {"name": (str(m.get("name") or f"Mat_{mat_idx}").strip() or f"Mat_{mat_idx}")[:60],
            "color": [max(0.0, min(1.0, float(c))) for c in (list(raw_c) + [1.0])[:4]],
            "metal": max(0.0, min(1.0, float(pbr.get("metallicFactor", 1.0 if has_tex else 0.0)))),
            "rough": max(0.0, min(1.0, float(pbr.get("roughnessFactor", 1.0 if has_tex else 0.5))))}

def _indices_to_tris(indices, mode):
    if mode == 4: return [(int(indices[i]), int(indices[i + 1]), int(indices[i + 2])) for i in range(0, len(indices) - 2, 3)]
    if mode == 5: return [((int(indices[i]), int(indices[i + 1]), int(indices[i + 2])) if (i % 2 == 0) else (int(indices[i]), int(indices[i + 2]), int(indices[i + 1]))) for i in range(max(0, len(indices) - 2))]
    return [(int(indices[0]), int(indices[i]), int(indices[i + 1])) for i in range(1, len(indices) - 1)] if mode == 6 else []

def parse_glb_bytes(raw_bytes, *, convert_y_up=False):
    """Parse standard glTF 2.0 binary ``.glb`` bytes into geometric mesh parts (zero external deps)."""
    if len(raw_bytes) < 20 or raw_bytes[:4] != _GLB_MAGIC: raise InverseApvmError("Invalid GLB header (expected glTF 2.0 binary)")
    version, total_len = struct.unpack_from("<II", raw_bytes, 4)
    if version != 2 or total_len > len(raw_bytes): raise InverseApvmError(f"Unsupported GLB version ({version}) or truncated payload")
    gltf, bin_chunk, off = None, b"", 12
    while off + 8 <= total_len:
        clen, ctype = struct.unpack_from("<II", raw_bytes, off); payload = raw_bytes[off + 8:off + 8 + clen]
        if ctype == _CHUNK_JSON: gltf = json.loads(payload.decode("utf-8"))
        elif ctype == _CHUNK_BIN: bin_chunk = payload
        off += 8 + clen
    if not isinstance(gltf, dict): raise InverseApvmError("GLB missing JSON chunk")
    buffers = [bin_chunk if (bdef.get("uri") is None and i == 0) else (base64.b64decode(bdef["uri"].split(";base64,", 1)[1]) if isinstance(bdef.get("uri"), str) and bdef["uri"].startswith("data:") and ";base64," in bdef["uri"] else (bin_chunk if i == 0 else b"")) for i, bdef in enumerate(gltf.get("buffers") or ())] or [bin_chunk]
    meshes, nodes, parts = gltf.get("meshes") or (), gltf.get("nodes") or (), []
    ident = [[1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]
    root_xform = [[1.0, 0.0, 0.0, 0.0], [0.0, 0.0, -1.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]] if convert_y_up else ident

    def _emit_mesh(mesh_idx, world_m, label):
        mesh = meshes[mesh_idx]; prims = mesh.get("primitives") or ()
        mname = str(label or mesh.get("name") or f"Mesh_{mesh_idx}").strip() or f"Mesh_{mesh_idx}"
        for pi, prim in enumerate(prims):
            attrs = prim.get("attributes") or {}
            if "POSITION" not in attrs: continue
            verts = [_mat4_pt(world_m, (float(v[0]), float(v[1]), float(v[2]))) for v in _read_accessor(gltf, buffers, int(attrs["POSITION"]))]
            idxs = _read_accessor(gltf, buffers, int(prim["indices"])) if "indices" in prim else list(range(len(verts)))
            parts.append({"name": mname if len(prims) == 1 else f"{mname}_p{pi}", "verts": verts, "faces": _indices_to_tris(idxs, int(prim.get("mode", 4))), "material": _extract_material(gltf, prim.get("material"))})

    if nodes:
        scenes = gltf.get("scenes") or ()
        roots = (scenes[int(gltf.get("scene", 0))].get("nodes") or () if scenes else [i for i in range(len(nodes)) if i not in {ch for nd in nodes for ch in (nd.get("children") or ())}])
        def _walk(nidx, pm):
            nd = nodes[nidx]; wm = _mat4_mul(pm, _node_matrix(nd))
            if "mesh" in nd and 0 <= int(nd["mesh"]) < len(meshes): _emit_mesh(int(nd["mesh"]), wm, nd.get("name"))
            for ch in nd.get("children") or (): _walk(int(ch), wm)
        for r in roots: _walk(int(r), root_xform)
    else:
        for mi in range(len(meshes)): _emit_mesh(mi, root_xform, None)
    return parts

def parse_glb_parts(glb_path, *, convert_y_up=False):
    """Read a ``.glb`` file from disk and return parsed geometric mesh parts."""
    with open(os.fspath(glb_path), "rb") as fh: return parse_glb_bytes(fh.read(), convert_y_up=convert_y_up)

def _split_connected_components(part):
    verts = [tuple(float(c) for c in v) for v in (part.get("verts") or ())]
    raw_faces = [tuple(int(i) for i in f) for f in (part.get("faces") or ()) if len(f) >= 3]
    if len(verts) < 3 or not raw_faces: return [part] if len(verts) >= 3 else []
    diag = math.sqrt(sum((max(v[a] for v in verts) - min(v[a] for v in verts)) ** 2 for a in range(3)))
    inv_eps, n, parent, spatial = 1.0 / max(1e-5, min(1e-4, diag * 1e-4)), len(verts), list(range(len(verts))), {}
    def _find(x):
        while parent[x] != x: parent[x] = parent[parent[x]]; x = parent[x]
        return x
    def _union(a, b):
        ra, rb = _find(a), _find(b)
        if ra != rb: parent[rb] = ra
    for i, (x, y, z) in enumerate(verts):
        prev = spatial.setdefault((round(x * inv_eps), round(y * inv_eps), round(z * inv_eps)), i)
        if prev != i: _union(prev, i)
    for f in raw_faces:
        if 0 <= f[0] < n:
            for vk in f[1:]:
                if 0 <= vk < n: _union(f[0], vk)
    comp_faces = {}
    for f in raw_faces:
        if all(0 <= vk < n for vk in f): comp_faces.setdefault(_find(f[0]), []).append(f)
    if len(comp_faces) <= 1: return [{"name": part.get("name") or "Part", "verts": verts, "faces": raw_faces, "material": part.get("material")}]
    out, base = [], str(part.get("name") or "Part")
    for ci, (_, flist) in enumerate(sorted(comp_faces.items(), key=lambda kv: kv[0])):
        used = sorted({vi for f in flist for vi in f}); remap = {old: new for new, old in enumerate(used)}
        out.append({"name": f"{base}_{ci}", "verts": [verts[i] for i in used], "faces": [tuple(remap[i] for i in f) for f in flist], "material": part.get("material")})
    return out

def _solve_linear(a_in, b_in):
    n, a = len(b_in), [list(row) + [float(b_in[i])] for i, row in enumerate(a_in)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[piv][col]) < 1e-12: return None
        a[col], a[piv] = a[piv], a[col]; div = a[col][col]
        for j in range(col, n + 1): a[col][j] /= div
        for r in range(n):
            if r != col and abs(a[r][col]) > 1e-15:
                fac = a[r][col]
                for j in range(col, n + 1): a[r][j] -= fac * a[col][j]
    return [a[i][n] for i in range(n)]
def _jacobi_sym3(cov):
    m, v = [[cov[r][c] for c in range(3)] for r in range(3)], [[1.0 if r == c else 0.0 for c in range(3)] for r in range(3)]
    for _ in range(28):
        p, q = max(((0, 1), (0, 2), (1, 2)), key=lambda rc: abs(m[rc[0]][rc[1]]))
        if abs(m[p][q]) < 1e-13: break
        tau = (m[q][q] - m[p][p]) / (2.0 * m[p][q]); t = (1.0 if tau >= 0.0 else -1.0) / (abs(tau) + math.sqrt(1.0 + tau * tau))
        c_ang = 1.0 / math.sqrt(1.0 + t * t); s_ang = t * c_ang
        m[p][p], m[q][q], m[p][q], m[q][p] = m[p][p] - t * m[p][q], m[q][q] + t * m[p][q], 0.0, 0.0
        for k in range(3):
            if k not in (p, q): mkp, mkq = m[k][p], m[k][q]; m[k][p] = m[p][k] = c_ang * mkp - s_ang * mkq; m[k][q] = m[q][k] = s_ang * mkp + c_ang * mkq
            vkp, vkq = v[k][p], v[k][q]; v[k][p], v[k][q] = c_ang * vkp - s_ang * vkq, s_ang * vkp + c_ang * vkq
    pairs = sorted(((m[i][i], (v[0][i], v[1][i], v[2][i])) for i in range(3)), key=lambda x: -x[0])
    e0, e1 = _unit(pairs[0][1]), _unit(pairs[1][1]); e2 = _unit(_cross(e0, e1)); return (e0, _unit(_cross(e2, e0)), e2)
def _canonicalize_frame(frame):
    vecs = list(frame); ez = vecs.pop(max(range(3), key=lambda i: abs(vecs[i][2]))); ez = (-ez[0], -ez[1], -ez[2]) if ez[2] < 0.0 else ez
    ex = vecs.pop(max(range(2), key=lambda i: abs(vecs[i][0]))); ex = (-ex[0], -ex[1], -ex[2]) if ex[0] < 0.0 else ex
    return (ex, _unit(_cross(ez, ex)), ez)
def _frame_from_z(z_axis):
    x, y, z = _unit(z_axis)
    if z > 0.99999: return _WORLD_FRAME
    if z < -0.99999: return ((1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, -1.0))
    k = 1.0 / (1.0 + z); return ((1.0 - x * x * k, -x * y * k, -x), (-x * y * k, 1.0 - y * y * k, -y), (x, y, z))
def _frame_to_euler_xyz(frame):
    ex, ey, ez = frame; ry = math.asin(max(-1.0, min(1.0, -ex[2])))
    rx, rz = ((math.atan2(ey[2], ez[2]), math.atan2(ex[1], ex[0])) if abs(math.cos(ry)) > 1e-6 else (math.atan2(-ez[1], ey[1]), 0.0))
    return [0.0 if abs(a) < 1e-4 else round(a, 5) for a in (rx, ry, rz)]

def _prepare_samples(verts, faces):
    diag = math.sqrt(sum((max(v[a] for v in verts) - min(v[a] for v in verts)) ** 2 for a in range(3)))
    inv, uniq, seen, surf, weighted, normals = 1.0 / max(1e-6, diag * 1e-5), [], set(), [], [], []
    for v in verts:
        k = (round(v[0] * inv), round(v[1] * inv), round(v[2] * inv))
        if k not in seen: seen.add(k); uniq.append(v)
    for f in faces:
        for ti in range(1, len(f) - 1):
            a, b, c = verts[f[0]], verts[f[ti]], verts[f[ti + 1]]
            cr = _cross(_sub(b, a), _sub(c, a)); area = 0.5 * _norm(cr)
            if area < 1e-12: continue
            cen = ((a[0] + b[0] + c[0]) / 3.0, (a[1] + b[1] + c[1]) / 3.0, (a[2] + b[2] + c[2]) / 3.0)
            surf.extend((cen, (0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]), 0.5 * (a[2] + b[2])), (0.5 * (b[0] + c[0]), 0.5 * (b[1] + c[1]), 0.5 * (b[2] + c[2])), (0.5 * (c[0] + a[0]), 0.5 * (c[1] + a[1]), 0.5 * (c[2] + a[2]))))
            weighted.append((cen, area)); normals.append((_unit(cr), area))
    return uniq, (surf if surf else uniq), weighted, normals, max(diag * 0.5, 1e-6)

def _candidate_frames_and_axes(uniq, weighted, tri_normals):
    pts = weighted if weighted else [(v, 1.0) for v in uniq]; wsum = sum(w for _, w in pts) or 1.0
    mean = tuple(sum(p[a] * w for p, w in pts) / wsum for a in range(3)); cov = [[0.0] * 3 for _ in range(3)]
    for p, w in pts:
        d = (p[0] - mean[0], p[1] - mean[1], p[2] - mean[2])
        for r in range(3):
            for c in range(r, 3): cov[r][c] += w * d[r] * d[c]
    for r in range(3):
        for c in range(r, 3): cov[r][c] = cov[c][r] = cov[r][c] / wsum
    pca = _jacobi_sym3(cov); frames, buckets = [_WORLD_FRAME, _canonicalize_frame(pca)], []
    for n, area in tri_normals:
        if n[2] < -1e-6 or (abs(n[2]) <= 1e-6 and (n[1] < -1e-6 or (abs(n[1]) <= 1e-6 and n[0] < 0.0))): n = (-n[0], -n[1], -n[2])
        for b in buckets:
            if abs(_dot(b[0], n)) > 0.985:
                s = 1.0 if _dot(b[0], n) >= 0.0 else -1.0
                b[1] = (b[1][0] + s * area * n[0], b[1][1] + s * area * n[1], b[1][2] + s * area * n[2]); b[2] += area; break
        else:
            if len(buckets) < 32: buckets.append([n, (area * n[0], area * n[1], area * n[2]), area])
    buckets.sort(key=lambda b: -b[2]); dom = [_unit(b[1]) for b in buckets[:6]]
    if dom:
        n0, n1 = dom[0], next((n for n in dom[1:] if abs(_dot(dom[0], n)) < 0.08), None)
        frames.append(_canonicalize_frame((n0, e1 := _unit(_sub(n1, tuple(_dot(n1, n0) * c for c in n0))), _unit(_cross(n0, e1)))) if n1 is not None else _frame_from_z(n0))
    axes = []
    for cand in ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0), *pca, *dom[:3]):
        u = _unit(cand)
        if not any(abs(_dot(u, ex)) > 0.9995 for ex in axes): axes.append(u)
    return frames, axes

def _fit_circle_2d(pts):
    if len(pts) < 3: return None
    s_uu = s_uw = s_ww = s_u = s_w = b0 = b1 = b2 = 0.0
    for u, w in pts:
        r2 = u * u + w * w; s_uu += 4.0 * u * u; s_uw += 4.0 * u * w; s_ww += 4.0 * w * w
        s_u += 2.0 * u; s_w += 2.0 * w; b0 += 2.0 * u * r2; b1 += 2.0 * w * r2; b2 += r2
    sol = _solve_linear([[s_uu, s_uw, s_u], [s_uw, s_ww, s_w], [s_u, s_w, float(len(pts))]], [b0, b1, b2])
    return None if (sol is None or (sol[2] + sol[0] ** 2 + sol[1] ** 2) <= 1e-12) else (sol[0], sol[1], math.sqrt(sol[2] + sol[0] ** 2 + sol[1] ** 2))

def _fit_box(uniq, surf, frames, scale):
    best = None
    for idx, frame in enumerate(frames):
        ex, ey, ez = frame; loc = [(_dot(v, ex), _dot(v, ey), _dot(v, ez)) for v in uniq]
        lo, hi = [min(p[a] for p in loc) for a in range(3)], [max(p[a] for p in loc) for a in range(3)]
        dims = [hi[a] - lo[a] for a in range(3)]
        if any(d < 1e-6 for d in dims): continue
        cl, (hx, hy, hz) = [0.5 * (lo[a] + hi[a]) for a in range(3)], (dims[0] * 0.5, dims[1] * 0.5, dims[2] * 0.5)
        cw = [cl[0] * ex[a] + cl[1] * ey[a] + cl[2] * ez[a] for a in range(3)]
        def _dbox(p):
            dx, dy, dz = abs(_dot(p, ex) - cl[0]) - hx, abs(_dot(p, ey) - cl[1]) - hy, abs(_dot(p, ez) - cl[2]) - hz
            return math.sqrt(max(dx, 0.0) ** 2 + max(dy, 0.0) ** 2 + max(dz, 0.0) ** 2) + abs(min(max(dx, dy, dz), 0.0))
        verr, serr = _rms([_dbox(p) for p in uniq]) / scale, _rms([_dbox(p) for p in surf]) / scale
        err = 0.5 * (verr + serr)
        cand = {"primitive": "box", "params": {"size": [round(max(d, 1e-5), 5) for d in dims]}, "at": [round(c, 5) for c in cw], "rot": [0.0, 0.0, 0.0] if idx == 0 else _frame_to_euler_xyz(frame), "error": err, "surf_error": serr}
        if best is None or err + 1e-4 < best["error"]: best = cand
    return best

def _fit_sphere(uniq, surf, scale):
    mat, rhs = [[0.0] * 4 for _ in range(4)], [0.0] * 4
    for x, y, z in uniq:
        row, r2 = (2.0 * x, 2.0 * y, 2.0 * z, 1.0), x * x + y * y + z * z
        for r in range(4):
            rhs[r] += row[r] * r2
            for c in range(4): mat[r][c] += row[r] * row[c]
    sol = _solve_linear(mat, rhs)
    cx, cy, cz = ((sol[0], sol[1], sol[2]) if (sol is not None and (sol[3] + sol[0] ** 2 + sol[1] ** 2 + sol[2] ** 2) > 1e-12) else tuple(0.5 * (min(v[a] for v in uniq) + max(v[a] for v in uniq)) for a in range(3)))
    rad = sum(math.sqrt((v[0] - cx) ** 2 + (v[1] - cy) ** 2 + (v[2] - cz) ** 2) for v in uniq) / max(len(uniq), 1)
    if rad < 1e-6: return None
    verr = _rms([abs(math.sqrt((p[0] - cx) ** 2 + (p[1] - cy) ** 2 + (p[2] - cz) ** 2) - rad) for p in uniq]) / scale
    serr = _rms([abs(math.sqrt((p[0] - cx) ** 2 + (p[1] - cy) ** 2 + (p[2] - cz) ** 2) - rad) for p in surf]) / scale
    return {"primitive": "sphere", "params": {"r": round(rad, 5)}, "at": [round(cx, 5), round(cy, 5), round(cz, 5)], "rot": [0.0, 0.0, 0.0], "error": 0.5 * (verr + serr), "surf_error": serr}

def _fit_cyl_and_cone(uniq, surf, axes, scale):
    best_cyl = best_cone = None
    for axis in axes:
        ex, ey, ez = _frame_from_z(axis); proj = [(_dot(v, ex), _dot(v, ey), _dot(v, ez)) for v in uniq]
        us, ws, zs = [p[0] for p in proj], [p[1] for p in proj], [p[2] for p in proj]
        zmin, zmax = min(zs), max(zs); h = zmax - zmin
        if h < 1e-6: continue
        u0, w0, zmid = 0.5 * (min(us) + max(us)), 0.5 * (min(ws) + max(ws)), 0.5 * (zmin + zmax)
        rhos0 = [math.hypot(u - u0, w - w0) for u, w, _ in proj]; rmax0 = max(rhos0) if rhos0 else 0.0
        if rmax0 < 1e-6: continue
        cfit = _fit_circle_2d([(u, w) for (u, w, _), r in zip(proj, rhos0) if r > 0.65 * rmax0])
        if cfit is not None and math.hypot(cfit[0] - u0, cfit[1] - w0) < 0.35 * rmax0: u0, w0 = cfit[0], cfit[1]
        rhos = [math.hypot(u - u0, w - w0) for u, w, _ in proj]; outer = [r for r in rhos if r > 0.5 * max(rhos)]
        rcyl, hh, cw = (sum(outer) / len(outer) if outer else max(rhos)), h * 0.5, [u0 * ex[a] + w0 * ey[a] + zmid * ez[a] for a in range(3)]
        def _dcyl(p):
            rho, dz = math.hypot(_dot(p, ex) - u0, _dot(p, ey) - w0), _dot(p, ez) - zmid
            return min(math.hypot(rho - rcyl, max(abs(dz) - hh, 0.0)), math.hypot(max(rho - rcyl, 0.0), abs(abs(dz) - hh)))
        cv, cs = _rms([_dcyl(p) for p in uniq]) / scale, _rms([_dcyl(p) for p in surf]) / scale; cerr = 0.5 * (cv + cs)
        cand_cyl = {"primitive": "cyl", "params": {"r": round(rcyl, 5), "h": round(h, 5)}, "at": [round(c, 5) for c in cw], "rot": _frame_to_euler_xyz((ex, ey, ez)), "error": cerr, "surf_error": cs}
        if best_cyl is None or cerr + 1e-4 < best_cyl["error"]: best_cyl = cand_cyl
        bot_r, top_r = [r for r, z in zip(rhos, zs) if (z - zmin) <= 0.06 * h], [r for r, z in zip(rhos, zs) if (zmax - z) <= 0.06 * h]
        r_bot, r_top = (max(bot_r) if bot_r else 0.0), (max(top_r) if top_r else 0.0)
        side = [(t, r) for r, z in zip(rhos, zs) for t in ((z - zmin) / h,) if (0.04 < t < 0.96) or (t <= 0.04 and (r_bot < 1e-5 or r >= 0.85 * r_bot)) or (t >= 0.96 and (r_top < 1e-5 or r >= 0.85 * r_top))]
        if len(side) >= 4:
            s00, s01, s11 = sum((1.0 - t) ** 2 for t, _ in side), sum((1.0 - t) * t for t, _ in side), sum(t * t for t, _ in side)
            b0, b1, det = sum((1.0 - t) * r for t, r in side), sum(t * r for t, r in side), s00 * s11 - s01 * s01
            if abs(det) > 1e-12: r_bot, r_top = max(0.0, (b0 * s11 - b1 * s01) / det), max(0.0, (s00 * b1 - s01 * b0) / det)
        flipped = r_top > r_bot; r1, r2 = (r_top, r_bot) if flipped else (r_bot, r_top)
        if r1 < 1e-5 or abs(r1 - r2) <= 0.03 * r1: continue
        r2 = 0.0 if r2 < 0.015 * r1 else r2
        cex, cey, cez = (ex, (-ey[0], -ey[1], -ey[2]), (-ez[0], -ez[1], -ez[2])) if flipped else (ex, ey, ez)
        cu0, cw0, czmid, sr, slen2 = _dot(cw, cex), _dot(cw, cey), _dot(cw, cez), r2 - r1, (r2 - r1) ** 2 + h * h
        def _dcone(p):
            rho, dz = math.hypot(_dot(p, cex) - cu0, _dot(p, cey) - cw0), _dot(p, cez) - czmid
            t = max(0.0, min(1.0, ((rho - r1) * sr + (dz + hh) * h) / slen2))
            return min(math.hypot(rho - (r1 + t * sr), dz - (-hh + t * h)), math.hypot(max(rho - r1, 0.0), abs(dz + hh)), math.hypot(max(rho - r2, 0.0), abs(dz - hh)) if r2 > 1e-5 else 1e9)
        kv, ks = _rms([_dcone(p) for p in uniq]) / scale, _rms([_dcone(p) for p in surf]) / scale; kerr = 0.5 * (kv + ks)
        cand_cone = {"primitive": "cone", "params": {"r1": round(r1, 5), "r2": round(r2, 5), "h": round(h, 5)}, "at": [round(c, 5) for c in cw], "rot": _frame_to_euler_xyz((cex, cey, cez)), "error": kerr, "surf_error": ks}
        if best_cone is None or kerr + 1e-4 < best_cone["error"]: best_cone = cand_cone
    return best_cyl, best_cone

def _fit_torus(uniq, surf, axes, scale):
    best = None
    for axis in axes:
        ex, ey, ez = _frame_from_z(axis); proj = [(_dot(v, ex), _dot(v, ey), _dot(v, ez)) for v in uniq]
        us, ws, zs = [p[0] for p in proj], [p[1] for p in proj], [p[2] for p in proj]
        u0, w0, z0 = 0.5 * (min(us) + max(us)), 0.5 * (min(ws) + max(ws)), 0.5 * (min(zs) + max(zs))
        rhos, dzs = [math.hypot(u - u0, w - w0) for u, w, _ in proj], [z - z0 for z in zs]
        rmin, rmax, zmax = min(rhos), max(rhos), max(abs(d) for d in dzs)
        if rmin < 1e-5 or (rmax - rmin) < 1e-5 or zmax < 1e-5: continue
        rmaj, rmin_t = 0.5 * (rmax + rmin), 0.5 * (rmax - rmin)
        if rmaj <= rmin_t * 1.05 or abs(zmax - rmin_t) > 0.35 * rmin_t: continue
        cfit = _fit_circle_2d([(u, w) for (u, w, _), r, d in zip(proj, rhos, dzs) if abs(d) < 0.35 * zmax and r > rmaj])
        if cfit is not None and math.hypot(cfit[0] - u0, cfit[1] - w0) < 0.25 * rmin_t:
            u0, w0 = cfit[0], cfit[1]; rhos = [math.hypot(u - u0, w - w0) for u, w, _ in proj]
        for _ in range(4):
            dists = [math.hypot(rho - rmaj, dz) for rho, dz in zip(rhos, dzs)]
            rmin_t = sum(dists) / len(dists); rmaj = sum((rho - rmin_t * (rho - rmaj) / max(d, 1e-9)) for rho, d in zip(rhos, dists)) / len(rhos)
        if rmaj <= rmin_t * 1.05 or rmin_t < 1e-5: continue
        cw = [u0 * ex[a] + w0 * ey[a] + z0 * ez[a] for a in range(3)]
        def _dtorus(p): return abs(math.hypot(math.hypot(_dot(p, ex) - u0, _dot(p, ey) - w0) - rmaj, _dot(p, ez) - z0) - rmin_t)
        tv, ts = _rms([_dtorus(p) for p in uniq]) / scale, _rms([_dtorus(p) for p in surf]) / scale; terr = 0.5 * (tv + ts)
        cand = {"primitive": "torus", "params": {"major": round(rmaj, 5), "minor": round(rmin_t, 5)}, "at": [round(c, 5) for c in cw], "rot": _frame_to_euler_xyz((ex, ey, ez)), "error": terr, "surf_error": ts}
        if best is None or terr + 1e-4 < best["error"]: best = cand
    return best

def _compact_mesh_fallback(verts, faces):
    cx, cy, cz = (sum(v[a] for v in verts) / len(verts) for a in range(3))
    rel, step = [(v[0] - cx, v[1] - cy, v[2] - cz) for v in verts], 1e-4
    for _ in range(4):
        inv, vmap, out_v, out_f, seen_f = 1.0 / step, {}, [], [], set()
        for x, y, z in rel:
            k = (round(x * inv), round(y * inv), round(z * inv))
            if k not in vmap: vmap[k] = len(out_v); out_v.append([round(k[0] * step, 4), round(k[1] * step, 4), round(k[2] * step, 4)])
        remap = [vmap[(round(x * inv), round(y * inv), round(z * inv))] for x, y, z in rel]
        for f in faces:
            dedup = list(dict.fromkeys(remap[i] for i in f if 0 <= i < len(remap)))
            if len(dedup) >= 3 and tuple(sorted(dedup)) not in seen_f: seen_f.add(tuple(sorted(dedup))); out_f.append(dedup)
        if len(out_v) <= 250 and len(out_f) <= 400: break
        step *= 4.0
    return {"primitive": "mesh", "params": {"verts": out_v, "faces": out_f}, "at": [round(cx, 5), round(cy, 5), round(cz, 5)], "rot": [0.0, 0.0, 0.0], "error": 0.0}

def _safe_obj_name(raw): return ("".join(ch if 32 <= ord(ch) < 127 else "_" for ch in str(raw or "Part")).strip() or "Part")[:60]
def _safe_var(raw, used, prefix="p"):
    base = re.sub(r"[^A-Za-z0-9_]", "_", str(raw or prefix)).strip("_").lower() or prefix
    if not base[0].isalpha() or keyword.iskeyword(base) or base in _APVM_RESERVED or base.startswith("_"): base = f"{prefix}_{base}"
    cand, i = base[:24], 2
    while cand in used: cand, i = f"{base[:20]}_{i}", i + 1
    used.add(cand); return cand
def _fmt_num(x):
    v = 0.0 if abs(float(x)) < 1e-5 else round(float(x), 4)
    return "0" if v == 0.0 else (str(int(v)) if v == int(v) else f"{v:.4f}".rstrip("0").rstrip("."))
def _fmt_vec(vec): return "(" + ", ".join(_fmt_num(v) for v in vec) + ")"
def _is_zero(vec, tol=1e-4): return all(abs(float(v)) <= tol for v in vec)

def _shape_signature(fit, mat_var):
    p, pr = fit["primitive"], fit["params"]
    if p == "mesh": return None
    return (p, tuple(round(v, 2) for v in (pr["size"] if p == "box" else (pr["r"],) if p == "sphere" else (pr["r"], pr["h"]) if p == "cyl" else (pr["r1"], pr["r2"], pr["h"]) if p == "cone" else (pr["major"], pr["minor"]))), mat_var)

def _linear_step(positions):
    if len(positions) < 3: return None
    p0 = positions[0]; step = tuple((positions[-1][a] - p0[a]) / (len(positions) - 1) for a in range(3)); slen = _norm(step)
    return step if (slen >= 1e-4 and all(_norm(_sub(pos, (p0[0] + i * step[0], p0[1] + i * step[1], p0[2] + i * step[2]))) <= max(1e-3, 0.025 * slen) for i, pos in enumerate(positions))) else None

def _emit_prim_call(fit, mat_var):
    p, pr, args = fit["primitive"], fit["params"], [json.dumps(fit["name"])]
    if p == "box":
        sx, sy, sz = pr["size"]
        args.append(f"size={_fmt_num(sx)}" if max(sx, sy, sz) - min(sx, sy, sz) < 1e-3 * max(sx, sy, sz) else f"size={_fmt_vec((sx, sy, sz))}")
    elif p == "sphere": args.append(f"r={_fmt_num(pr['r'])}")
    elif p == "cyl": args.extend((f"r={_fmt_num(pr['r'])}", f"h={_fmt_num(pr['h'])}"))
    elif p == "cone": args.extend((f"r1={_fmt_num(pr['r1'])}", f"r2={_fmt_num(pr['r2'])}", f"h={_fmt_num(pr['h'])}"))
    elif p == "torus": args.extend((f"major={_fmt_num(pr['major'])}", f"minor={_fmt_num(pr['minor'])}"))
    else: args.extend((f"verts={pr['verts']}", f"faces={pr['faces']}"))
    if not _is_zero(fit["at"]): args.append(f"at={_fmt_vec(fit['at'])}")
    if p != "sphere" and not _is_zero(fit["rot"]): args.append(f"rot={_fmt_vec(fit['rot'])}")
    if mat_var: args.append(f"mat={mat_var}")
    return f"{p}(" + ", ".join(args) + ")"

def _try_native_fit(verts, faces, tolerance):
    try:
        import numpy as np; from . import mars_silicon_bridge as _msb
        v = np.asarray(verts, dtype=np.float32).reshape(-1, 3)
        if len(v) < 4: return None
        tris = [f[:3] for f in faces if len(f) >= 3]
        if tris:
            f = np.asarray(tris, dtype=np.int32); a, b, c_ = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
            pts = np.vstack((v, (a + b + c_) * np.float32(1.0 / 3.0), np.float32(0.5) * (a + b), np.float32(0.5) * (b + c_), np.float32(0.5) * (c_ + a)))
        else: pts = v
        if (nf := _msb.ransac_fit_native(pts, tolerance=tolerance)) is None: return None
        pt, ctr, ax, dims, err = nf["primitive"], [round(x, 5) for x in nf["center"]], nf["axis"], nf["dims"], float(nf["rms_error"])
        if pt == "MESH_FALLBACK": return {**_compact_mesh_fallback(verts, faces), "_backend": "NATIVE_RANSAC"}
        if pt == "SPHERE": return {"primitive": "sphere", "params": {"r": round(float(np.mean(np.linalg.norm(v.astype(np.float64) - np.asarray(nf["center"], dtype=np.float64), axis=1))), 5)}, "at": ctr, "rot": [0.0, 0.0, 0.0], "error": err, "_backend": "NATIVE_RANSAC"}
        if pt == "BOX":
            bb = (v.max(axis=0) - v.min(axis=0)).astype(float)
            if abs(ax[2]) <= 0.999 or max(abs(bb[i] - dims[i]) for i in range(3)) > 0.02 * max(float(bb.max()), 1e-6): return None
            return {"primitive": "box", "params": {"size": [round(max(float(d), 1e-5), 5) for d in bb]}, "at": [round(float(0.5 * (v[:, i].min() + v[:, i].max())), 5) for i in range(3)], "rot": [0.0, 0.0, 0.0], "error": err, "_backend": "NATIVE_RANSAC"}
        ex, ey, ez = _frame_from_z(ax); rel = v.astype(np.float64) - np.asarray(nf["center"], dtype=np.float64)
        rho, dz = np.hypot(rel @ ex, rel @ ey), rel @ ez; h = max(float(dz.max() - dz.min()), 1e-5)
        if pt == "CYLINDER": rm = float(rho.max()); kind, pr = "cyl", {"r": round(float(rho[rho > 0.5 * rm].mean()) if rm > 0 else float(nf["major_r"]), 5), "h": round(h, 5)}
        elif pt == "CONE":
            rb, rt = float(rho[dz <= dz.min() + 0.06 * h].max()), float(rho[dz >= dz.max() - 0.06 * h].max())
            if rt > rb: rb, rt, ey, ez = rt, rb, (-ey[0], -ey[1], -ey[2]), (-ez[0], -ez[1], -ez[2])
            kind, pr = "cone", {"r1": round(rb, 5), "r2": round(0.0 if rt < 0.015 * rb else rt, 5), "h": round(h, 5)}
        elif pt == "TORUS": rmj = 0.5 * float(rho.max() + rho.min()); kind, pr = "torus", {"major": round(rmj, 5), "minor": round(float(np.hypot(rho - rmj, dz).mean()), 5)}
        else: return None
        return {"primitive": kind, "params": pr, "at": ctr, "rot": _frame_to_euler_xyz((ex, ey, ez)), "error": err, "_backend": "NATIVE_RANSAC"}
    except Exception: return None

def _fit_component(comp, tolerance):
    verts, faces = comp["verts"], comp.get("faces") or ()
    if (best := _try_native_fit(verts, faces, tolerance)) is None:
        uniq, surf, weighted, normals, scale = _prepare_samples(verts, faces)
        frames, axes = _candidate_frames_and_axes(uniq, weighted, normals)
        cands = [c for c in (_fit_box(uniq, surf, frames, scale), _fit_sphere(uniq, surf, scale),
                             *_fit_cyl_and_cone(uniq, surf, axes, scale), _fit_torus(uniq, surf, axes, scale))
                 if c is not None and c["error"] <= tolerance and c["surf_error"] <= tolerance * 1.8]
        best = min(cands, key=lambda c: c["error"] + _PRIM_BIAS.get(c["primitive"], 0.0)) if cands else _compact_mesh_fallback(verts, faces)
    best.pop("surf_error", None); best["name"], best["material"] = _safe_obj_name(comp.get("name") or best["primitive"].title()), comp.get("material")
    return best

def decompile_meshes_to_apvm(parts, *, tolerance=0.035, environ=None, input_bytes=None):
    """Decompile geometric mesh parts into idiomatic, runnable APVM-Lite source + report."""
    if not perf_flags.mars_inverse_apvm(environ): raise InverseApvmDisabledError("MARS-14 INVERSE-APVM is disabled via ANGELO_MARS_INVERSE_APVM=0")
    t0 = time.perf_counter()
    if not isinstance(parts, (list, tuple)) or not parts: raise InverseApvmError("At least one mesh part is required for decompilation")
    tol = max(1e-4, float(tolerance))
    if input_bytes is None: input_bytes = sum(len(p.get("verts") or ()) * 12 + len(p.get("faces") or ()) * 12 for p in parts)
    components = [comp for part in parts for comp in _split_connected_components(part)]
    if not components: raise InverseApvmError("No valid mesh geometry (>= 3 vertices) found to decompile")
    fitted = [_fit_component(comp, tol) for comp in components]
    used_vars, mat_vars, lines = set(), {}, ["# Decompiled by Angelo MARS-14 INVERSE-APVM"]
    for fit in fitted:
        m = fit.get("material")
        if not isinstance(m, dict): continue
        col = tuple(round(max(0.0, min(1.0, float(c))), 4) for c in (list(m.get("color") or (0.8, 0.8, 0.8, 1.0)) + [1.0])[:4])
        rough, metal = round(max(0.0, min(1.0, float(m.get("rough", 0.5)))), 4), round(max(0.0, min(1.0, float(m.get("metal", 0.0)))), 4)
        mkey = (col, rough, metal)
        if mkey not in mat_vars:
            mname = _safe_obj_name(m.get("name") or f"Mat_{len(mat_vars)}"); mvar = _safe_var(mname, used_vars, prefix="m"); mat_vars[mkey] = (mvar, mname)
            lines.append(f"{mvar} = mat({json.dumps(mname)}, color={_fmt_vec(col)}, rough={_fmt_num(rough)}, metal={_fmt_num(metal)})")
        fit["_mat_var"], fit["material"] = mat_vars[mkey][0], mat_vars[mkey][1]
    groups, order = {}, []
    for idx, fit in enumerate(fitted):
        sig = _shape_signature(fit, fit.get("_mat_var"))
        if sig is None: order.append(("single", idx))
        else:
            if sig not in groups: groups[sig] = []; order.append(("group", sig))
            groups[sig].append(idx)
    repeated_groups = instanced_parts = 0
    for kind, key in order:
        if kind == "single":
            fit = fitted[key]; lines.append(f"{_safe_var(fit['name'], used_vars)} = {_emit_prim_call(fit, fit.get('_mat_var'))}"); continue
        idxs = groups[key]; proto = fitted[idxs[0]]; pvar = _safe_var(proto["name"], used_vars)
        lines.append(f"{pvar} = {_emit_prim_call(proto, proto.get('_mat_var'))}")
        if len(idxs) == 1: continue
        repeated_groups += 1; instanced_parts += len(idxs) - 1; clones = [fitted[i] for i in idxs[1:]]
        same_rot = all(all(abs(c["rot"][a] - proto["rot"][a]) <= 1e-2 for a in range(3)) for c in clones)
        step = _linear_step([proto["at"]] + [c["at"] for c in clones]) if same_rot else None
        stem = re.sub(r"[_.\-\s]*\d+$", "", proto["name"]) or proto["name"]
        if step is not None:
            expr = ", ".join(f"{_fmt_num(p0)} + i * {_fmt_num(st)}" if abs(st) > 1e-4 else _fmt_num(p0) for p0, st in zip(proto["at"], step))
            lines.extend((f"for i in range(1, {len(idxs)}):", f'    {pvar}.duplicate(at=({expr}), name=f"{stem}_{{i}}")'))
        elif same_rot and len(clones) >= 2:
            lines.extend((f"for i, pos in enumerate([" + ", ".join(_fmt_vec(c["at"]) for c in clones) + "], 1):", f'    {pvar}.duplicate(at=pos, name=f"{stem}_{{i}}")'))
        else:
            for c in clones:
                rarg = "" if (proto["primitive"] == "sphere" or all(abs(c["rot"][a] - proto["rot"][a]) <= 1e-2 for a in range(3))) else f", rot={_fmt_vec(c['rot'])}"
                lines.append(f"{pvar}.duplicate(at={_fmt_vec(c['at'])}{rarg}, name={json.dumps(c['name'])})")
    script, fit_types, part_backends = "\n".join(lines) + "\n", {}, []
    for fit in fitted: fit.pop("_mat_var", None); part_backends.append(fit.pop("_backend", None)); fit_types[fit["primitive"]] = fit_types.get(fit["primitive"], 0) + 1
    backend = "NATIVE_RANSAC" if "NATIVE_RANSAC" in part_backends else "PYTHON_PCA"
    errs = [f["error"] for f in fitted]; mean_err, script_bytes = sum(errs) / max(len(errs), 1), len(script.encode("utf-8"))
    ratio, elapsed_ms = round(float(input_bytes) / max(script_bytes, 1), 2), (time.perf_counter() - t0) * 1000.0
    perf_flags.record_trace("mars_inverse_apvm", elapsed_ms, tool="mars_inverse_apvm", extra={"parts": len(fitted), "fit_types": fit_types, "mean_error": round(mean_err, 5), "compression_ratio_x": ratio, "instanced_parts": instanced_parts, "backend": backend}, environ=environ)
    return {"script": script, "part_count": len(fitted), "fit_types": fit_types, "parts": fitted, "repeated_groups": repeated_groups, "instanced_parts": instanced_parts, "mean_error": round(mean_err, 6), "max_error": round(max(errs), 6), "input_bytes": int(input_bytes), "script_bytes": script_bytes, "compression_ratio_x": ratio, "backend": backend, "elapsed_ms": round(elapsed_ms, 3)}

def decompile_glb_to_apvm(glb_path, *, tolerance=0.035, convert_y_up=False, environ=None):
    """Parse a glTF 2.0 ``.glb`` file and decompile it into runnable APVM-Lite source + report."""
    if not perf_flags.mars_inverse_apvm(environ): raise InverseApvmDisabledError("MARS-14 INVERSE-APVM is disabled via ANGELO_MARS_INVERSE_APVM=0")
    with open(os.fspath(glb_path), "rb") as fh: raw = fh.read()
    return decompile_meshes_to_apvm(parse_glb_bytes(raw, convert_y_up=convert_y_up), tolerance=tolerance, environ=environ, input_bytes=len(raw))
