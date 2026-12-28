# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""DXF assembly (layers, BLOCK/INSERT, POLYLINE, SPLINE) & 3DM per-object/layer parser (NO_NUMPY_OK)."""

from __future__ import annotations

import math


_DXF_INSUNITS_TO_M = {
    1: 0.0254,     # Inches
    2: 0.3048,     # Feet
    3: 1609.344,   # Miles
    4: 0.001,      # Millimeters
    5: 0.01,       # Centimeters
    6: 1.0,        # Meters
    7: 1000.0,     # Kilometers
    8: 2.54e-8,    # Microinches
    9: 2.54e-5,    # Mils
    10: 0.9144,    # Yards
    11: 1e-10,     # Angstroms
    12: 1e-9,      # Nanometers
    13: 1e-6,      # Microns
    14: 0.1,       # Decimeters
    15: 10.0,      # Decameters
    16: 100.0,     # Hectometers
}


def detect_dxf_unit_scale_m(text: str) -> float | None:
    """Detect DXF drawing unit scale in meters from HEADER ``$INSUNITS`` (returns None if unitless/absent)."""
    lines = [ln.strip() for ln in text.splitlines()]
    n = len(lines)
    i = 0
    in_header = False
    while i + 1 < n:
        c, v = lines[i], lines[i + 1]
        i += 2
        if c == "0" and v == "SECTION" and i + 1 < n and lines[i] == "2":
            in_header = (lines[i + 1].upper() == "HEADER")
            i += 2
            continue
        if c == "0" and v == "ENDSEC":
            if in_header:
                break
            in_header = False
            continue
        if in_header and c == "9" and v.upper() == "$INSUNITS":
            while i + 1 < n and lines[i] not in {"0", "9"}:
                if lines[i] == "70":
                    try:
                        code_u = int(float(lines[i + 1]))
                        return _DXF_INSUNITS_TO_M.get(code_u)
                    except ValueError:
                        return None
                i += 2
    return None


def _ocs_to_wcs_pts(verts, extrusion):
    """Transform OCS points ``(x, y, z)`` into WCS using AutoCAD Arbitrary Axis Algorithm when extrusion != +Z."""
    if not verts:
        return verts
    ex, ey, ez = float(extrusion[0]), float(extrusion[1]), float(extrusion[2])
    if abs(ex) <= 1e-6 and abs(ey) <= 1e-6 and abs(ez - 1.0) <= 1e-6:
        return verts
    Ax, Ay, Az = _dxf_ocs_basis((ex, ey, ez))
    return [
        (vx * Ax[0] + vy * Ay[0] + vz * Az[0],
         vx * Ax[1] + vy * Ay[1] + vz * Az[1],
         vx * Ax[2] + vy * Ay[2] + vz * Az[2])
        for vx, vy, vz in verts
    ]


def _parse_dxf_entity_block(val: str, lines: list[str], i: int, scale: float):
    """Parse one DXF entity starting after (0, val); returns ``(next_i, layer, verts, faces, edges, insert_info)``."""
    n = len(lines)
    layer = "0"
    verts, faces, edges = [], [], []
    ins = None

    if val == "LINE":
        d = {}
        while i + 1 < n and lines[i] != "0":
            d[lines[i]] = lines[i + 1]
            i += 2
        layer = d.get("8", "0")
        verts = [
            (float(d.get("10", 0)) * scale, float(d.get("20", 0)) * scale, float(d.get("30", 0)) * scale),
            (float(d.get("11", 0)) * scale, float(d.get("21", 0)) * scale, float(d.get("31", 0)) * scale),
        ]
        edges = [(0, 1)]
    elif val == "3DFACE":
        d = {}
        while i + 1 < n and lines[i] != "0":
            d[lines[i]] = lines[i + 1]
            i += 2
        layer = d.get("8", "0")
        for k in range(4):
            pt = (
                float(d.get(str(10 + k), d.get("10", 0))) * scale,
                float(d.get(str(20 + k), d.get("20", 0))) * scale,
                float(d.get(str(30 + k), d.get("30", 0))) * scale,
            )
            if not verts or math.dist(verts[-1], pt) > 1e-7:
                verts.append(pt)
        if len(verts) >= 3:
            faces = [list(range(len(verts)))]
    elif val == "LWPOLYLINE":
        xs, ys, closed, elev = [], [], False, 0.0
        ex, ey, ez = 0.0, 0.0, 1.0
        while i + 1 < n and lines[i] != "0":
            c, v = lines[i], lines[i + 1]
            i += 2
            if c == "8":
                layer = v
            elif c == "10":
                xs.append(float(v) * scale)
            elif c == "20":
                ys.append(float(v) * scale)
            elif c == "38":
                elev = float(v) * scale
            elif c == "70":
                closed = bool(int(v) & 1)
            elif c == "210":
                ex = float(v)
            elif c == "220":
                ey = float(v)
            elif c == "230":
                ez = float(v)
        m = min(len(xs), len(ys))
        for k in range(m):
            verts.append((xs[k], ys[k], elev))
            if k > 0:
                edges.append((k - 1, k))
        if closed and m >= 3:
            edges.append((m - 1, 0))
        verts = _ocs_to_wcs_pts(verts, (ex, ey, ez))
    elif val == "POLYLINE":
        closed = False
        is_3d_poly = False
        ex, ey, ez = 0.0, 0.0, 1.0
        while i + 1 < n and lines[i] != "0":
            c, v = lines[i], lines[i + 1]
            i += 2
            if c == "8":
                layer = v
            elif c == "70":
                flags = int(v)
                closed = bool(flags & 1)
                is_3d_poly = bool(flags & (8 | 16 | 64))
            elif c == "210":
                ex = float(v)
            elif c == "220":
                ey = float(v)
            elif c == "230":
                ez = float(v)
        while i + 1 < n:
            if lines[i] == "0" and lines[i + 1] == "SEQEND":
                i += 2
                while i + 1 < n and lines[i] != "0":
                    i += 2
                break
            if lines[i] == "0" and lines[i + 1] == "VERTEX":
                i += 2
                vd = {}
                while i + 1 < n and lines[i] != "0":
                    vd[lines[i]] = lines[i + 1]
                    i += 2
                pt = (float(vd.get("10", 0)) * scale, float(vd.get("20", 0)) * scale, float(vd.get("30", 0)) * scale)
                verts.append(pt)
                if len(verts) > 1:
                    edges.append((len(verts) - 2, len(verts) - 1))
            else:
                break
        if closed and len(verts) >= 3:
            edges.append((len(verts) - 1, 0))
        if not is_3d_poly:
            verts = _ocs_to_wcs_pts(verts, (ex, ey, ez))
    elif val == "SPLINE":
        xs, ys, zs = [], [], []
        while i + 1 < n and lines[i] != "0":
            c, v = lines[i], lines[i + 1]
            i += 2
            if c == "8":
                layer = v
            elif c == "10":
                xs.append(float(v) * scale)
            elif c == "20":
                ys.append(float(v) * scale)
            elif c == "30":
                zs.append(float(v) * scale)
        m = min(len(xs), len(ys))
        for k in range(m):
            verts.append((xs[k], ys[k], zs[k] if k < len(zs) else 0.0))
            if k > 0:
                edges.append((k - 1, k))
    elif val == "CIRCLE":
        d = {}
        while i + 1 < n and lines[i] != "0":
            d[lines[i]] = lines[i + 1]
            i += 2
        layer = d.get("8", "0")
        cx, cy, cz = float(d.get("10", 0)) * scale, float(d.get("20", 0)) * scale, float(d.get("30", 0)) * scale
        r = float(d.get("40", 1.0)) * scale
        extr = (float(d.get("210", 0.0)), float(d.get("220", 0.0)), float(d.get("230", 1.0)))
        for k in range(24):
            a = 2.0 * math.pi * k / 24.0
            verts.append((cx + r * math.cos(a), cy + r * math.sin(a), cz))
            edges.append((k, (k + 1) % 24))
        verts = _ocs_to_wcs_pts(verts, extr)
    elif val == "ARC":
        d = {}
        while i + 1 < n and lines[i] != "0":
            d[lines[i]] = lines[i + 1]
            i += 2
        layer = d.get("8", "0")
        cx, cy, cz = float(d.get("10", 0)) * scale, float(d.get("20", 0)) * scale, float(d.get("30", 0)) * scale
        r = float(d.get("40", 1.0)) * scale
        extr = (float(d.get("210", 0.0)), float(d.get("220", 0.0)), float(d.get("230", 1.0)))
        a0, a1 = math.radians(float(d.get("50", 0.0))), math.radians(float(d.get("51", 180.0)))
        if a1 <= a0:
            a1 += 2.0 * math.pi
        n_seg = max(6, int(math.ceil((a1 - a0) / (2.0 * math.pi) * 24)))
        for k in range(n_seg + 1):
            a = a0 + (a1 - a0) * (k / float(n_seg))
            verts.append((cx + r * math.cos(a), cy + r * math.sin(a), cz))
            if k > 0:
                edges.append((k - 1, k))
        verts = _ocs_to_wcs_pts(verts, extr)
    elif val == "INSERT":
        d = {}
        while i + 1 < n and lines[i] != "0":
            d[lines[i]] = lines[i + 1]
            i += 2
        layer = d.get("8", "0")
        ins = {
            "block": d.get("2", ""),
            "handle": str(d.get("5", "") or "").strip(),
            "layer": layer,
            "pos": (float(d.get("10", 0)) * scale, float(d.get("20", 0)) * scale, float(d.get("30", 0)) * scale),
            "scale": (float(d.get("41", 1)), float(d.get("42", 1)), float(d.get("43", 1))),
            "rot_deg": float(d.get("50", 0)),
            "col_count": max(1, int(float(d.get("70", 1)))),
            "row_count": max(1, int(float(d.get("71", 1)))),
            "col_spacing": float(d.get("44", 0)) * scale,
            "row_spacing": float(d.get("45", 0)) * scale,
            "extrusion": (float(d.get("210", 0.0)), float(d.get("220", 0.0)), float(d.get("230", 1.0))),
        }
    return i, layer, verts, faces, edges, ins


MAX_DXF_EXPANDED_VERTS = 2_000_000


def _dxf_ocs_basis(extrusion):
    """AutoCAD DXF Arbitrary Axis Algorithm: return 3 orthonormal basis rows ``(Ax, Ay, Az)``."""
    nx, ny, nz = float(extrusion[0]), float(extrusion[1]), float(extrusion[2])
    nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
    if nlen <= 1e-12:
        return (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    nx, ny, nz = nx / nlen, ny / nlen, nz / nlen
    if abs(nx) < (1.0 / 64.0) and abs(ny) < (1.0 / 64.0):
        # cross((0,1,0), N) = (nz, 0, -nx)
        ax, ay, az = nz, 0.0, -nx
    else:
        # cross((0,0,1), N) = (-ny, nx, 0)
        ax, ay, az = -ny, nx, 0.0
    alen = math.sqrt(ax * ax + ay * ay + az * az) or 1.0
    ax, ay, az = ax / alen, ay / alen, az / alen
    # Ay = cross(N, Ax)
    bx = ny * az - nz * ay
    by = nz * ax - nx * az
    bz = nx * ay - ny * ax
    return (ax, ay, az), (bx, by, bz), (nx, ny, nz)


def _dxf_insert_matrix_rows(pos, rot_rad: float, sc, extrusion):
    """Return 4x4 row-major WCS matrix for a DXF INSERT honoring OCS extrusion (210/220/230)."""
    Ax, Ay, Az = _dxf_ocs_basis(extrusion)
    ca, sa = math.cos(rot_rad), math.sin(rot_rad)
    sx, sy, sz = float(sc[0]), float(sc[1]), float(sc[2])
    px, py, pz = float(pos[0]), float(pos[1]), float(pos[2])
    # OCS local basis columns after scale + rot_z:
    # c0 = sx*(ca*Ax + sa*Ay), c1 = sy*(-sa*Ax + ca*Ay), c2 = sz*Az, t = px*Ax + py*Ay + pz*Az
    c0 = (sx * (ca * Ax[0] + sa * Ay[0]), sx * (ca * Ax[1] + sa * Ay[1]), sx * (ca * Ax[2] + sa * Ay[2]))
    c1 = (sy * (-sa * Ax[0] + ca * Ay[0]), sy * (-sa * Ax[1] + ca * Ay[1]), sy * (-sa * Ax[2] + ca * Ay[2]))
    c2 = (sz * Az[0], sz * Az[1], sz * Az[2])
    t = (px * Ax[0] + py * Ay[0] + pz * Az[0], px * Ax[1] + py * Ay[1] + pz * Az[1], px * Ax[2] + py * Ay[2] + pz * Az[2])
    return (
        (c0[0], c1[0], c2[0], t[0]),
        (c0[1], c1[1], c2[1], t[1]),
        (c0[2], c1[2], c2[2], t[2]),
        (0.0, 0.0, 0.0, 1.0),
    )


def _append_geom(dst, verts, faces, edges):
    if not verts:
        return
    base = len(dst[0])
    dst[0].extend(verts)
    dst[1].extend([[vi + base for vi in f] for f in faces])
    dst[2].extend([(a + base, b + base) for a, b in edges])


def _transform_pts(verts, pos, rot_rad, sc, extrusion=(0.0, 0.0, 1.0)):
    if not verts:
        return []
    m = _dxf_insert_matrix_rows(pos, rot_rad, sc, extrusion)
    r0, r1, r2 = m[0], m[1], m[2]
    return [
        (r0[0] * vx + r0[1] * vy + r0[2] * vz + r0[3],
         r1[0] * vx + r1[1] * vy + r1[2] * vz + r1[3],
         r2[0] * vx + r2[1] * vy + r2[2] * vz + r2[3])
        for vx, vy, vz in verts
    ]


def _resolve_block_geom(bname: str, blocks: dict, block_inserts: dict, cache: dict, visiting: set, budget: list[int], missing: set, depth: int = 0):
    if bname in cache:
        return cache[bname]
    if depth > 8 or bname in visiting:
        return [[], [], []]
    if bname not in blocks:
        if bname:
            missing.add(bname)
        return [[], [], []]
    visiting.add(bname)
    try:
        base_pt = blocks[bname][3]
        bx, by, bz = base_pt
        out = [[(v[0] - bx, v[1] - by, v[2] - bz) for v in blocks[bname][0]], list(blocks[bname][1]), list(blocks[bname][2])]
        budget[0] += len(out[0])
        if budget[0] > MAX_DXF_EXPANDED_VERTS:
            raise ValueError(f"DXF block expansion exceeded safe vertex limit ({MAX_DXF_EXPANDED_VERTS:,}); possible recursive/array DXF bomb.")
        for sub_ins in block_inserts.get(bname, ()):
            sv, sf, se = _resolve_block_geom(sub_ins["block"], blocks, block_inserts, cache, visiting, budget, missing, depth + 1)
            if not sv:
                continue
            rot = math.radians(sub_ins["rot_deg"])
            ca, sa = math.cos(rot), math.sin(rot)
            cols, rows = max(1, int(sub_ins.get("col_count", 1))), max(1, int(sub_ins.get("row_count", 1)))
            if cols * rows > 16384 or budget[0] + len(sv) * cols * rows > MAX_DXF_EXPANDED_VERTS:
                raise ValueError(f"DXF nested block '{bname}' expansion exceeded safe vertex/instance limit ({MAX_DXF_EXPANDED_VERTS:,}).")
            cs, rs = sub_ins.get("col_spacing", 0.0), sub_ins.get("row_spacing", 0.0)
            p0 = sub_ins["pos"]
            extr = sub_ins.get("extrusion", (0.0, 0.0, 1.0))
            for ci in range(cols):
                for ri in range(rows):
                    ox, oy = ci * cs, ri * rs
                    # Project sub_ins in its own OCS first, then subtract parent block base_pt in parent block WCS!
                    pos_ocs = (p0[0] + ox * ca - oy * sa, p0[1] + ox * sa + oy * ca, p0[2])
                    t_pts = _transform_pts(sv, pos_ocs, rot, sub_ins["scale"], extr)
                    if abs(bx) > 1e-12 or abs(by) > 1e-12 or abs(bz) > 1e-12:
                        t_pts = [(v[0] - bx, v[1] - by, v[2] - bz) for v in t_pts]
                    _append_geom(out, t_pts, sf, se)
                    budget[0] += len(sv)
        cache[bname] = out
        return out
    finally:
        visiting.discard(bname)


def parse_dxf_assembly(text: str, scale: float) -> list[dict]:
    """Parse ASCII DXF into per-layer meshes and instanced BLOCK/INSERT records (with base-point & nested/array support)."""
    lines = [ln.strip() for ln in text.splitlines()]
    n = len(lines)
    i = 0
    section = ""
    blocks: dict[str, list] = {}
    block_inserts: dict[str, list] = {}
    cur_block = None
    layers: dict[str, list] = {}
    inserts: list[dict] = []

    while i + 1 < n:
        code, val = lines[i], lines[i + 1]
        i += 2
        if code == "0" and val == "SECTION" and i + 1 < n and lines[i] == "2":
            section = lines[i + 1].upper()
            i += 2
            continue
        if code == "0" and val == "ENDSEC":
            section = ""
            cur_block = None
            continue
        if code != "0":
            continue
        if section == "BLOCKS":
            if val == "BLOCK":
                bd = {}
                while i + 1 < n and lines[i] != "0":
                    bd[lines[i]] = lines[i + 1]
                    i += 2
                bname = bd.get("2", "")
                low = bname.lower()
                # Skip Model/Paper Space layout pseudo-blocks, but allow *U anonymous blocks used by Revit/AutoCAD!
                if bname and not low.startswith("*model_space") and not low.startswith("*paper_space"):
                    cur_block = bname
                    base_pt = (float(bd.get("10", 0)) * scale, float(bd.get("20", 0)) * scale, float(bd.get("30", 0)) * scale)
                    blocks[bname] = [[], [], [], base_pt]
                    block_inserts[bname] = []
                else:
                    cur_block = None
                continue
            if val == "ENDBLK":
                cur_block = None
                continue
            if cur_block is not None:
                i, _lay, v, f, e, sub_ins = _parse_dxf_entity_block(val, lines, i, scale)
                if sub_ins is not None:
                    block_inserts[cur_block].append(sub_ins)
                else:
                    _append_geom(blocks[cur_block], v, f, e)
            continue

        # ENTITIES (or headerless DXF)
        i, lay, v, f, e, ins = _parse_dxf_entity_block(val, lines, i, scale)
        if ins is not None:
            inserts.append(ins)
        elif v:
            _append_geom(layers.setdefault(lay or "0", [[], [], []]), v, f, e)

    resolved_cache: dict[str, list] = {}
    budget = [sum(len(v) for v, _f, _e in layers.values())]
    missing_blocks: set[str] = set()
    parts = []
    for lay, (v, f, e) in sorted(layers.items()):
        parts.append({
            "name": f"Layer_{lay}", "layer": lay, "block": "",
            "verts": v, "faces": f, "edges": e,
            "location": (0.0, 0.0, 0.0), "rotation_z": 0.0, "scale": (1.0, 1.0, 1.0),
        })
    ins_seq = 0
    total_emitted_verts = budget[0]
    for ins in inserts:
        bname = ins["block"]
        bv, bf, be = _resolve_block_geom(bname, blocks, block_inserts, resolved_cache, set(), budget, missing_blocks)
        if not bv:
            continue
        rot_rad = math.radians(ins["rot_deg"])
        ca, sa = math.cos(rot_rad), math.sin(rot_rad)
        cols, rows = max(1, int(ins.get("col_count", 1))), max(1, int(ins.get("row_count", 1)))
        total_emitted_verts += len(bv) * cols * rows
        if total_emitted_verts > MAX_DXF_EXPANDED_VERTS or ins_seq + cols * rows > 16384:
            raise ValueError(
                f"DXF assembly expansion exceeded safe cap ({MAX_DXF_EXPANDED_VERTS:,} verts / 16,384 inserts); refusing."
            )
        cs, rs = ins.get("col_spacing", 0.0), ins.get("row_spacing", 0.0)
        p0 = ins["pos"]
        extr = ins.get("extrusion", (0.0, 0.0, 1.0))
        non_std_extr = abs(extr[0]) > 1e-6 or abs(extr[1]) > 1e-6 or abs(extr[2] - 1.0) > 1e-6
        raw_handle = str(ins.get("handle") or "").strip()
        for ci in range(cols):
            for ri in range(rows):
                ox, oy = ci * cs, ri * rs
                pos = (p0[0] + ox * ca - oy * sa, p0[1] + ox * sa + oy * ca, p0[2])
                dxf_h = (f"{raw_handle}:{ci}_{ri}" if (cols > 1 or rows > 1) else raw_handle) if raw_handle else ""
                part_rec = {
                    "name": f"{bname}_{dxf_h}" if dxf_h else f"{bname}_{ins_seq:03d}",
                    "layer": ins["layer"], "block": bname,
                    "dxf_handle": dxf_h,
                    "dxf_anonymous_seq": not bool(dxf_h),
                    "verts": bv, "faces": bf, "edges": be,
                    "location": pos, "rotation_z": rot_rad, "scale": ins["scale"],
                }
                if non_std_extr:
                    part_rec["matrix_world"] = _dxf_insert_matrix_rows(pos, rot_rad, ins["scale"], extr)
                if missing_blocks:
                    part_rec["missing_blocks"] = sorted(missing_blocks)
                parts.append(part_rec)
                ins_seq += 1
    if missing_blocks and parts:
        parts[0]["missing_blocks"] = sorted(missing_blocks)
    return parts


def parse_3dm_assembly(raw_bytes: bytes, scale: float | None, segs: int = 32) -> list[dict] | None:
    """Use optional rhino3dm to preserve per-object / per-layer Rhino assembly hierarchy."""
    try:
        import rhino3dm  # type: ignore
        from .cad_3dm_chunks import ON_UNIT_SYSTEM_TO_M
    except ImportError:
        return None
    try:
        model = rhino3dm.File3dm.FromByteArray(raw_bytes)
    except Exception:
        return None
    if model is None:
        return None

    eff_scale = float(scale) if scale is not None else 0.001
    if scale is None:
        try:
            eff_scale = ON_UNIT_SYSTEM_TO_M.get(int(model.Settings.ModelUnitSystem.value), 0.001)
        except Exception:
            eff_scale = 0.001

    layer_names = {}
    try:
        for li, ly in enumerate(model.Layers):
            layer_names[li] = getattr(ly, "Name", f"Layer_{li}") or f"Layer_{li}"
    except Exception:
        pass

    parts = []
    n_curve = max(12, int(segs))
    for idx, robj in enumerate(model.Objects):
        geom = robj.Geometry
        attrs = getattr(robj, "Attributes", None)
        oname = (getattr(attrs, "Name", "") or "").strip() or f"RhinoPart_{idx:03d}"
        lidx = int(getattr(attrs, "LayerIndex", 0) or 0)
        lay = layer_names.get(lidx, f"Layer_{lidx}")
        verts, faces, edges = [], [], []
        meshes = []
        if isinstance(geom, rhino3dm.Mesh):
            meshes.append(geom)
        elif isinstance(geom, rhino3dm.Brep):
            for face in geom.Faces:
                m = face.GetMesh(rhino3dm.MeshType.Render) or face.GetMesh(rhino3dm.MeshType.Any)
                if m is not None:
                    meshes.append(m)
        elif hasattr(rhino3dm, "Extrusion") and isinstance(geom, rhino3dm.Extrusion):
            m = geom.GetMesh(rhino3dm.MeshType.Render) or geom.GetMesh(rhino3dm.MeshType.Any)
            if m is not None:
                meshes.append(m)
        elif isinstance(geom, rhino3dm.Curve):
            dom = geom.Domain
            t0, t1 = float(dom.T0), float(dom.T1)
            if t1 > t0:
                for k in range(n_curve + 1):
                    pt = geom.PointAt(t0 + (t1 - t0) * (k / float(n_curve)))
                    verts.append((float(pt.X) * eff_scale, float(pt.Y) * eff_scale, float(pt.Z) * eff_scale))
                    if k > 0:
                        edges.append((k - 1, k))
        for m in meshes:
            base = len(verts)
            for v in m.Vertices:
                verts.append((float(v.X) * eff_scale, float(v.Y) * eff_scale, float(v.Z) * eff_scale))
            for f in m.Faces:
                a, b, c, d = int(f[0]), int(f[1]), int(f[2]), int(f[3])
                faces.append([a + base, b + base, c + base] if c == d else [a + base, b + base, c + base, d + base])
        if verts:
            parts.append({
                "name": oname, "layer": lay, "block": "",
                "verts": verts, "faces": faces, "edges": edges,
                "location": (0.0, 0.0, 0.0), "rotation_z": 0.0, "scale": (1.0, 1.0, 1.0),
            })
    return parts or None


def materialize_cad_assembly(scene, root_name: str, parts: list[dict], dims_meta: dict, create_dims: bool = True):
    """Materialize multi-part DXF/3DM assembly with shared instanced meshes for repeated DXF BLOCK/INSERTs."""
    import json
    import uuid
    import bmesh
    import bpy

    root_col = bpy.data.collections.get(root_name) or bpy.data.collections.new(root_name)
    if root_col.name not in scene.collection.children:
        scene.collection.children.link(root_col)

    batch_id = uuid.uuid4().hex[:12]
    src_str = str(dims_meta.get("source_path") or "")
    block_meshes: dict[str, object] = {}
    created = []
    for part in parts:
        bname = part.get("block") or ""
        if bname and bname in block_meshes:
            mesh = block_meshes[bname]
        else:
            mname = f"{root_name}_{bname or part['name']}_Mesh"[:63]
            mesh = bpy.data.meshes.new(mname)
            verts, faces, edges = part["verts"], part["faces"], part["edges"]
            if faces:
                # Pass BOTH edges and faces so wire entities (e.g. door swing arcs / lines) sharing a layer
                # or block with 3DFACE geometry are preserved instead of silently dropped!
                mesh.from_pydata(verts, edges, faces)
                mesh.update()
                bm = bmesh.new()
                try:
                    bm.from_mesh(mesh)
                    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-6)
                    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
                    bm.to_mesh(mesh)
                    mesh.update()
                finally:
                    bm.free()
            else:
                mesh.from_pydata(verts, edges, [])
                mesh.update()
            if bname:
                block_meshes[bname] = mesh

        obj = bpy.data.objects.new(part["name"][:63], mesh)
        if part.get("matrix_world") is not None:
            from mathutils import Matrix
            obj.matrix_world = Matrix(part["matrix_world"])
        else:
            obj.location = tuple(part.get("location") or (0.0, 0.0, 0.0))
            obj.rotation_euler = (0.0, 0.0, float(part.get("rotation_z") or 0.0))
            obj.scale = tuple(part.get("scale") or (1.0, 1.0, 1.0))
        obj["angelo_cad_imported"] = True
        obj["angelo_import_batch_id"] = batch_id
        if src_str:
            obj["angelo_import_source_path"] = src_str
        if dims_meta.get("format"):
            obj["angelo_cad_format"] = str(dims_meta["format"]).upper()
        if dims_meta.get("unit_scale_m") is not None:
            obj["angelo_cad_unit_scale_m"] = float(dims_meta["unit_scale_m"])
        obj["angelo_cad_auto_units"] = bool(dims_meta.get("auto_detect_units", False))
        obj["angelo_cad_layer"] = str(part.get("layer") or "0")
        if part.get("dxf_handle"):
            obj["angelo_dxf_handle"] = str(part["dxf_handle"])
        if part.get("dxf_anonymous_seq"):
            obj["angelo_dxf_anonymous_seq"] = True
        if bname:
            obj["angelo_bim_family_type"] = bname
        obj["angelo_cad_dimensions_v1"] = json.dumps(dims_meta)
        root_col.objects.link(obj)
        created.append(obj)

    if create_dims and created and dims_meta.get("size_m") and any(float(s) > 0.0 for s in dims_meta["size_m"]):
        cu = bpy.data.curves.new(f"{root_name}_Dimensions", "CURVE")
        cu.dimensions = "3D"
        span = max(float(s) for s in dims_meta["size_m"])
        pad = max(0.0008, 0.08 * span)
        cu.bevel_depth = max(0.00015, 0.004 * span)
        mn, mx = dims_meta["min_m"], dims_meta["max_m"]
        bars = (
            ((mn[0], mn[1] - pad, mn[2]), (mx[0], mn[1] - pad, mn[2])),
            ((mx[0] + pad, mn[1], mn[2]), (mx[0] + pad, mx[1], mn[2])),
            ((mx[0] + pad, mx[1] + pad, mn[2]), (mx[0] + pad, mx[1] + pad, mx[2])),
        )
        for p0, p1 in bars:
            sp = cu.splines.new("POLY")
            sp.points.add(1)
            sp.points[0].co, sp.points[1].co = (*p0, 1.0), (*p1, 1.0)
        dim_obj = bpy.data.objects.new(f"{root_name}_Dimensions", cu)
        dim_obj["angelo_cad_dimensions_v1"] = json.dumps(dims_meta)
        dim_obj["angelo_cad_dimension_helper"] = True
        root_col.objects.link(dim_obj)
        created.append(dim_obj)
    try:
        vl = getattr(getattr(bpy, "context", None), "view_layer", None)
        if vl is not None:
            vl.update()
    except Exception:
        pass
    return created


def try_parse_cad_assembly(p: dict, scale: float | None, segs: int):
    """If ``preserve_assembly`` is requested for DXF/3DM, return ``(fmt, asm_parts, dims_meta, nv, nf, ne)`` or None."""
    from .v300_path_guard import require_read_path

    fp = require_read_path(p["filepath"], forbid_symlinks=True) if p.get("filepath") else None
    raw_b = fp.read_bytes() if (fp and fp.is_file()) else str(p.get("cad_text") or "").encode("utf-8")
    ext = fp.suffix.lower() if fp else ""
    fmt_req = str(p.get("format") or "AUTO").upper()
    asm_parts = None
    fallback_s = float(p.get("unit_scale_m") or 0.001)
    eff_scale_rec = float(scale) if scale is not None else None
    auto_used = bool(scale is None)
    if fmt_req == "DXF" or (fmt_req == "AUTO" and (ext == ".dxf" or b"ENTITIES" in raw_b[:4096])):
        dxf_text = raw_b.decode("utf-8", errors="ignore")
        if scale is not None:
            eff_scale = float(scale)
            auto_used = False
        else:
            det_s = detect_dxf_unit_scale_m(dxf_text)
            if det_s is not None:
                eff_scale = det_s
                auto_used = True
            else:
                eff_scale = fallback_s
                auto_used = abs(fallback_s - 0.001) < 1e-12
        eff_scale_rec = eff_scale
        asm_parts = parse_dxf_assembly(dxf_text, eff_scale)
        fmt = "DXF"
    elif fmt_req == "3DM" or (fmt_req == "AUTO" and (ext == ".3dm" or b"3D Geometry File Format" in raw_b[:64])):
        if scale is None and abs(fallback_s - 0.001) >= 1e-12:
            asm_parts = parse_3dm_assembly(raw_b, fallback_s, segs=segs)
            eff_scale_rec = fallback_s
            auto_used = False
        else:
            asm_parts = parse_3dm_assembly(raw_b, scale, segs=segs)
        fmt = "3DM"
    else:
        return None
    if not asm_parts:
        return None
    world_verts = []
    raw_vert_count = 0
    for pt in asm_parts:
        pv = pt["verts"]
        raw_vert_count += len(pv)
        mw = pt.get("matrix_world")
        if mw is not None:
            r0, r1, r2 = mw[0], mw[1], mw[2]
            world_verts.extend(
                (r0[0] * vx + r0[1] * vy + r0[2] * vz + r0[3],
                 r1[0] * vx + r1[1] * vy + r1[2] * vz + r1[3],
                 r2[0] * vx + r2[1] * vy + r2[2] * vz + r2[3])
                for vx, vy, vz in pv
            )
        else:
            loc = pt.get("location") or (0.0, 0.0, 0.0)
            rz = float(pt.get("rotation_z") or 0.0)
            sc = pt.get("scale") or (1.0, 1.0, 1.0)
            if loc != (0.0, 0.0, 0.0) or abs(rz) > 1e-9 or sc != (1.0, 1.0, 1.0):
                ca, sa = math.cos(rz), math.sin(rz)
                sx, sy, sz = float(sc[0]), float(sc[1]), float(sc[2])
                lx, ly, lz = float(loc[0]), float(loc[1]), float(loc[2])
                world_verts.extend(
                    (ca * (vx * sx) - sa * (vy * sy) + lx,
                     sa * (vx * sx) + ca * (vy * sy) + ly,
                     vz * sz + lz)
                    for vx, vy, vz in pv
                )
            else:
                world_verts.extend(pv)
    xs, ys, zs = [v[0] for v in world_verts], [v[1] for v in world_verts], [v[2] for v in world_verts]
    mn, mx = [min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)]
    sz_m = [mx[i] - mn[i] for i in range(3)]
    dims_meta = {"format": fmt, "auto_detect_units": auto_used, "min_m": [round(v, 5) for v in mn], "max_m": [round(v, 5) for v in mx],
                 "size_m": [round(v, 5) for v in sz_m], "size_mm": [round(v * 1000.0, 2) for v in sz_m]}
    if fp is not None:
        dims_meta["source_path"] = str(fp)
    if eff_scale_rec is not None:
        dims_meta["unit_scale_m"] = eff_scale_rec
    miss = sorted({m for pt in asm_parts for m in (pt.get("missing_blocks") or ())})
    if miss:
        dims_meta["missing_blocks"] = miss
    return fmt, asm_parts, dims_meta, raw_vert_count, sum(len(pt["faces"]) for pt in asm_parts), sum(len(pt["edges"]) for pt in asm_parts)


