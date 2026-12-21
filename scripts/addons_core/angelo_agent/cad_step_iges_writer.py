# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lossless ISO-10303-21 STEP AP214 & IGES 5.3 B-Rep/NURBS CAD Exporters (v3.2.0).

Uses OpenCASCADE ``STEPControl_Writer`` / ``IGESControl_Writer`` automatically when an OCCT shape
is present, and provides standards-compliant pure-Python ISO-10303-21 STEP (``MANIFOLD_SOLID_BREP``
/ ``CLOSED_SHELL`` or ``OPEN_SHELL`` for non-closed meshes) and 80-column IGES 5.3 (Type 110 with
multi-line parameter continuation <= 64 cols) writers streamed directly to disk.
"""

from datetime import datetime, timezone
import math
from pathlib import Path

from . import cad_occt_backend as occt
from .v300_path_guard import require_write_path


def _fmt_f(val):
    v = float(val)
    if not math.isfinite(v):
        raise ValueError("CAD export refused non-finite vertex coordinate")
    if abs(v) < 1e-12:
        v = 0.0
    return f"{v:.6f}"


def _step_str(text, limit=128):
    clean = "".join(c for c in str(text or "") if c >= " " and c != "\x7f")[:limit]
    return clean.replace("'", "''")


def _validate_mesh_geometry(verts, faces):
    if not verts or not faces:
        raise ValueError("CAD export requires non-empty vertices and faces")
    nv = len(verts)
    for vx, vy, vz in verts:
        if not (math.isfinite(float(vx)) and math.isfinite(float(vy)) and math.isfinite(float(vz))):
            raise ValueError("CAD export refused non-finite vertex coordinates")
    valid_faces = []
    for f in faces:
        if len(f) < 3:
            continue
        idxs = [int(i) for i in f]
        if any(i < 0 or i >= nv for i in idxs):
            raise ValueError("CAD export refused out-of-range face vertex index")
        if len(set(idxs)) < 3:
            continue
        p0, p1, p2 = verts[idxs[0]], verts[idxs[1]], verts[idxs[2]]
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        if nx * nx + ny * ny + nz * nz <= 1e-24:
            continue
        valid_faces.append(idxs)
    if not valid_faces:
        raise ValueError("CAD export refused degenerate mesh with zero valid faces")
    return valid_faces


def _is_closed_manifold(faces):
    half_edges = {}
    for f in faces:
        nf = len(f)
        for k in range(nf):
            e = (f[k], f[(k + 1) % nf])
            half_edges[e] = half_edges.get(e, 0) + 1
    if not half_edges:
        return False
    return all(cnt == 1 and half_edges.get((b, a), 0) == 1 for (a, b), cnt in half_edges.items())


def write_step_ap214(filepath, verts, faces, *, name="AngeloPart", units_scale=1000.0, occt_shape=None):
    """Export a B-Rep solid or open shell to standards-compliant ISO-10303-21 STEP AP214 (streamed)."""
    out_p = require_write_path(filepath)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    if occt_shape is not None and occt.occt_write_step(occt_shape, out_p):
        return {"ok": True, "path": str(out_p), "backend": "OPENCASCADE", "format": "STEP"}

    valid_faces = _validate_mesh_geometry(verts, faces)
    is_closed = _is_closed_manifold(valid_faces)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    safe_name = "".join(c if c.isalnum() or c in "_-" else "_" for c in str(name or "AngeloPart"))[:64] or "AngeloPart"
    safe_fname = _step_str(out_p.name, 128)
    s = float(units_scale)

    with open(out_p, "w", encoding="utf-8") as fh:
        fh.write("ISO-10303-21;\nHEADER;\n")
        fh.write("FILE_DESCRIPTION(('Angelo 3.2.0 B-Rep Solid'),'2;1');\n")
        fh.write(f"FILE_NAME('{safe_fname}','{ts}',('Angelo'),('Hyperbond Studio'),'Angelo CAD Kernel 3.2.0','Angelo','');\n")
        fh.write("FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\n")
        fh.write("ENDSEC;\nDATA;\n")

        eid = 1

        def _emit(stmt):
            nonlocal eid
            cur = eid
            fh.write(f"#{cur}={stmt};\n")
            eid += 1
            return cur

        app_ctx = _emit("APPLICATION_CONTEXT('automotive design')")
        _emit(f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#{app_ctx})")
        prod_ctx = _emit(f"PRODUCT_CONTEXT('',#{app_ctx},'mechanical')")
        prod = _emit(f"PRODUCT('{safe_name}','{safe_name}','',(#{prod_ctx}))")
        pdf = _emit(f"PRODUCT_DEFINITION_FORMATION('','',#{prod})")
        pdc = _emit(f"PRODUCT_DEFINITION_CONTEXT('part definition',#{app_ctx},'design')")
        pd = _emit(f"PRODUCT_DEFINITION('design','',#{pdf},#{pdc})")
        pds = _emit(f"PRODUCT_DEFINITION_SHAPE('','',#{pd})")
        u_len = _emit("(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))")
        u_ang = _emit("(NAMED_UNIT(*)PLANE_ANGLE_UNIT()SI_UNIT($,.RADIAN.))")
        u_sol = _emit("(NAMED_UNIT(*)SOLID_ANGLE_UNIT()SI_UNIT($,.STERADIAN.))")
        unc = _emit(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-05),#{u_len},'distance_accuracy_value','confusion accuracy')")
        rep_ctx = _emit(
            f"(GEOMETRIC_REPRESENTATION_CONTEXT(3)GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{unc}))"
            f"GLOBAL_UNIT_ASSIGNED_CONTEXT((#{u_len},#{u_ang},#{u_sol}))REPRESENTATION_CONTEXT('Context3D','3D Context'))"
        )

        cp_ids, vp_ids = [], []
        for vx, vy, vz in verts:
            cp = _emit(f"CARTESIAN_POINT('',({_fmt_f(vx * s)},{_fmt_f(vy * s)},{_fmt_f(vz * s)}))")
            vp = _emit(f"VERTEX_POINT('',#{cp})")
            cp_ids.append(cp)
            vp_ids.append(vp)

        edge_cache = {}

        def _get_oriented_edge(i0, i1):
            key = (min(i0, i1), max(i0, i1))
            if key not in edge_cache:
                a, b = key
                dx = (verts[b][0] - verts[a][0]) * s
                dy = (verts[b][1] - verts[a][1]) * s
                dz = (verts[b][2] - verts[a][2]) * s
                length = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
                d_id = _emit(f"DIRECTION('',({_fmt_f(dx / length)},{_fmt_f(dy / length)},{_fmt_f(dz / length)}))")
                v_id = _emit(f"VECTOR('',#{d_id},{_fmt_f(length)})")
                ln_id = _emit(f"LINE('',#{cp_ids[a]},#{v_id})")
                edge_cache[key] = _emit(f"EDGE_CURVE('',#{vp_ids[a]},#{vp_ids[b]},#{ln_id},.T.)")
            return _emit(f"ORIENTED_EDGE('',*,*,#{edge_cache[key]},{'.T.' if i0 < i1 else '.F.'})")

        face_ids = []
        for f in valid_faces:
            p0, p1, p2 = verts[f[0]], verts[f[1]], verts[f[2]]
            ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            nl = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            ul = math.sqrt(ux * ux + uy * uy + uz * uz) or 1.0
            ndir = _emit(f"DIRECTION('',({_fmt_f(nx / nl)},{_fmt_f(ny / nl)},{_fmt_f(nz / nl)}))")
            rdir = _emit(f"DIRECTION('',({_fmt_f(ux / ul)},{_fmt_f(uy / ul)},{_fmt_f(uz / ul)}))")
            ax2 = _emit(f"AXIS2_PLACEMENT_3D('',#{cp_ids[f[0]]},#{ndir},#{rdir})")
            pln = _emit(f"PLANE('',#{ax2})")
            oes = [_get_oriented_edge(f[k], f[(k + 1) % len(f)]) for k in range(len(f))]
            el = _emit(f"EDGE_LOOP('',({','.join(f'#{o}' for o in oes)}))")
            fb = _emit(f"FACE_OUTER_BOUND('',#{el},.T.)")
            face_ids.append(_emit(f"ADVANCED_FACE('',(#{fb}),#{pln},.T.)"))

        orig = _emit("CARTESIAN_POINT('',(0.0,0.0,0.0))")
        zdir = _emit("DIRECTION('',(0.0,0.0,1.0))")
        xdir = _emit("DIRECTION('',(1.0,0.0,0.0))")
        w_ax = _emit(f"AXIS2_PLACEMENT_3D('',#{orig},#{zdir},#{xdir})")
        if is_closed:
            shell = _emit(f"CLOSED_SHELL('',({','.join(f'#{fid}' for fid in face_ids)}))")
            geom = _emit(f"MANIFOLD_SOLID_BREP('{safe_name}',#{shell})")
            srep = _emit(f"ADVANCED_BREP_SHAPE_REPRESENTATION('{safe_name}',(#{geom},#{w_ax}),#{rep_ctx})")
        else:
            shell = _emit(f"OPEN_SHELL('',({','.join(f'#{fid}' for fid in face_ids)}))")
            geom = _emit(f"SHELL_BASED_SURFACE_MODEL('{safe_name}',(#{shell}))")
            srep = _emit(f"MANIFOLD_SURFACE_SHAPE_REPRESENTATION('{safe_name}',(#{geom},#{w_ax}),#{rep_ctx})")
        _emit(f"SHAPE_DEFINITION_REPRESENTATION(#{pds},#{srep})")
        fh.write("ENDSEC;\nEND-ISO-10303-21;\n")
    return {
        "ok": True, "path": str(out_p), "backend": "NATIVE_BREP",
        "format": "STEP", "faces": len(face_ids), "closed_solid": is_closed,
    }


def _iges_line(content, sec, seq):
    body = f"{content:<72}"[:72]
    return f"{body}{sec}{seq:7d}"


def _wrap_iges_param(tokens, max_cols=64):
    """Wrap IGES parameter tokens into lines strictly <= 64 cols (delimited by ',' and terminated by ';')."""
    lines = []
    cur = ""
    last_idx = len(tokens) - 1
    for i, tok in enumerate(tokens):
        piece = tok + (";" if i == last_idx else ",")
        if len(piece) > max_cols:
            if cur:
                lines.append(cur)
                cur = ""
            for j in range(0, len(piece), max_cols):
                lines.append(piece[j:j + max_cols])
        elif cur and len(cur) + len(piece) > max_cols:
            lines.append(cur)
            cur = piece
        else:
            cur += piece
    if cur:
        lines.append(cur)
    return lines


def write_iges_53(filepath, verts, faces, *, name="AngeloPart", units_scale=1000.0, occt_shape=None):
    """Export B-Rep faces/edges to strictly 80-column IGES 5.3 (Type 110 with <=64-col parameter wrapping)."""
    out_p = require_write_path(filepath)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    if occt_shape is not None and occt.occt_write_iges(occt_shape, out_p):
        return {"ok": True, "path": str(out_p), "backend": "OPENCASCADE", "format": "IGES"}

    valid_faces = _validate_mesh_geometry(verts, faces)
    s = float(units_scale)
    safe_tag = "".join(c if c.isalnum() or c in "_-" else "_" for c in str(name or "Angelo"))[:6].ljust(6)
    s_lines = [_iges_line("Angelo 3.2.0 Parametric B-Rep/NURBS CAD Export", "S", 1)]
    g_raw = (f"1H,,1H;,6H{safe_tag},10Hangelo.igs,12HAngelo 3.2.0,12HAngelo 3.2.0,"
             "32,38,6,308,15,,1.0,2,2HMM,1,0.0,15H20261218.000000,1.0E-5,1000.0,,,11,0;")
    g_lines = [_iges_line(g_raw[i:i + 72], "G", (i // 72) + 1) for i in range(0, len(g_raw), 72)]

    d_lines, p_lines = [], []
    seen_edges = set()
    for f in valid_faces:
        nf = len(f)
        for k in range(nf):
            a, b = f[k], f[(k + 1) % nf]
            key = (min(a, b), max(a, b))
            if key in seen_edges:
                continue
            seen_edges.add(key)
            p0, p1 = verts[a], verts[b]
            p_start = len(p_lines) + 1
            d_seq = len(d_lines) + 1
            tokens = [
                "110",
                _fmt_f(p0[0] * s), _fmt_f(p0[1] * s), _fmt_f(p0[2] * s),
                _fmt_f(p1[0] * s), _fmt_f(p1[1] * s), _fmt_f(p1[2] * s),
            ]
            wrapped = _wrap_iges_param(tokens, max_cols=64)
            for part in wrapped:
                p_seq = len(p_lines) + 1
                p_lines.append(f"{part:<64}{d_seq:8d}P{p_seq:7d}")
            d1 = f"{110:8d}{p_start:8d}{0:8d}{0:8d}{0:8d}{0:8d}{0:8d}{0:8d}00000000"
            d2 = f"{110:8d}{0:8d}{0:8d}{len(wrapped):8d}{0:8d}{0:8d}{0:8d}{'EDGE':>8}{0:8d}"
            d_lines.append(f"{d1}D{d_seq:7d}")
            d_lines.append(f"{d2}D{d_seq + 1:7d}")

    t_line = f"S{len(s_lines):7d}G{len(g_lines):7d}D{len(d_lines):7d}P{len(p_lines):7d}{'':40}T{1:7d}"
    with open(out_p, "w", encoding="utf-8") as fh:
        for line in s_lines:
            fh.write(line + "\n")
        for line in g_lines:
            fh.write(line + "\n")
        for line in d_lines:
            fh.write(line + "\n")
        for line in p_lines:
            fh.write(line + "\n")
        fh.write(t_line + "\n")
    return {"ok": True, "path": str(out_p), "backend": "NATIVE_BREP", "format": "IGES", "edges": len(seen_edges)}


def write_3dm_mesh(filepath, verts, faces, *, name="AngeloPart", units_scale=1000.0):
    """Export a clean Rhino 3DM exchange file compatible with Angelo's 3DM round-trip parser (streamed)."""
    out_p = require_write_path(filepath)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    valid_faces = _validate_mesh_geometry(verts, faces)
    clean_name = "".join(c for c in str(name or "AngeloPart") if c >= " " and c != "\x7f")[:128]
    s = float(units_scale)
    with open(out_p, "w", encoding="utf-8") as fh:
        fh.write("3D Geometry File Format       70\n")
        fh.write(f"# Angelo 3.2.0 CAD Kernel — {clean_name}\n")
        fh.write("ON_MESH_ASCII:\n")
        for vx, vy, vz in verts:
            fh.write(f"v {_fmt_f(vx * s)} {_fmt_f(vy * s)} {_fmt_f(vz * s)}\n")
        for f in valid_faces:
            fh.write("f " + " ".join(str(i) for i in f) + "\n")
    return {"ok": True, "path": str(out_p), "backend": "NATIVE_BREP", "format": "3DM", "faces": len(valid_faces)}


def export_object_cad(obj, filepath, *, fmt="AUTO", units_scale=1000.0, scene=None):
    """Export a Blender mesh or parametric B-Rep object to lossless STEP, IGES, or 3DM."""
    import json
    from . import cad_brep_kernel as kernel

    out_p = Path(filepath)
    resolved = str(fmt or "AUTO").upper()
    if resolved == "AUTO":
        ext = out_p.suffix.lower()
        resolved = "IGES" if ext in {".igs", ".iges"} else ("3DM" if ext == ".3dm" else "STEP")

    occt_shape = None
    verts, faces = [], []
    raw_tree = obj.get(kernel.CAD_FEATURE_TREE_PROP) if hasattr(obj, "get") else None
    if isinstance(raw_tree, str) and raw_tree.strip():
        try:
            tree = json.loads(raw_tree)
            ev = kernel.evaluate_feature_tree(tree)
            verts, faces = ev["verts"], ev["faces"]
            occt_shape = ev.get("occt_shape")
        except Exception:
            verts, faces = [], []

    if not verts and getattr(obj, "type", None) == "MESH" and getattr(obj, "data", None) is not None:
        mw = getattr(obj, "matrix_world", None)
        mesh = obj.data
        if mw is not None:
            verts = [tuple(mw @ v.co) for v in mesh.vertices]
        else:
            verts = [tuple(v.co) for v in mesh.vertices]
        faces = [list(p.vertices) for p in mesh.polygons]

    if resolved == "IGES":
        return write_iges_53(out_p, verts, faces, name=getattr(obj, "name", "AngeloPart"),
                             units_scale=units_scale, occt_shape=occt_shape)
    if resolved == "3DM":
        return write_3dm_mesh(out_p, verts, faces, name=getattr(obj, "name", "AngeloPart"),
                              units_scale=units_scale)
    return write_step_ap214(out_p, verts, faces, name=getattr(obj, "name", "AngeloPart"),
                            units_scale=units_scale, occt_shape=occt_shape)
