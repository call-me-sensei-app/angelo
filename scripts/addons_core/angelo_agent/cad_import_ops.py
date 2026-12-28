# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native pure-Python STEP, IGES, DXF, DWG & 3DM CAD Importer with live dimension annotations (v3.0.0)."""

import json
import math
from pathlib import Path
import re

try:
    import bmesh
    import bpy
    from mathutils import Vector
except ImportError:
    bmesh = None
    bpy = None
    Vector = None

try:
    from .action_budget import _update_stage
except ImportError:
    def _update_stage(_context):
        return None
from .cad_nurbs_binary import (
    _split_step_args,
    _step_bool,
    _step_ref,
    _step_refs,
    convert_binary_dwg_to_dxf_text,
    detect_dwg_converters,
    eval_nurbs_curve,
    extract_dwg_dxf_fallback,
    inspect_3dm_header,
    inspect_dwg_header,
    parse_3dm_binary,
    parse_iges_nurbs_surface,
    parse_step_curved_entities,
)
from .refusal_codes import RefusalError
from .v27_world_spec import CAD_DIM_PROP
from .v300_path_guard import require_read_path

MAX_CAD_BYTES = 50 * 1024 * 1024
MAX_IGES_CTRL_PTS = 100000

_STEP_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_STEP_ENT = re.compile(r"#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*)\)\s*;", re.DOTALL)
_REF_ID = re.compile(r"#(\d+)")
_FLOAT_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?")


def _parse_step_brep(text, scale, segs=24):
    """Parse ISO-10303-21 STEP B-rep (planar + trimmed curved ADVANCED_FACE surfaces, curves & loops)."""
    clean_text = _STEP_COMMENT_RE.sub(" ", text)
    entities = {}
    for stmt in clean_text.split(";"):
        m = _STEP_ENT.search(stmt.strip() + ";")
        if m:
            entities[int(m.group(1))] = (m.group(2), m.group(3))

    pts = {}
    for eid, (etype, body) in entities.items():
        if etype == "CARTESIAN_POINT":
            args = _split_step_args(body)
            coord_str = args[1] if len(args) > 1 else body
            nums = [float(x.replace("D", "E").replace("d", "e")) * scale for x in _FLOAT_RE.findall(coord_str)]
            if len(nums) >= 3 and all(math.isfinite(c) for c in nums[:3]):
                pts[eid] = (nums[0], nums[1], nums[2])

    vpts = {}
    for eid, (etype, body) in entities.items():
        if etype == "VERTEX_POINT":
            refs = [int(r) for r in _REF_ID.findall(body)]
            if refs and refs[0] in pts:
                vpts[eid] = pts[refs[0]]

    edge_curves = {}
    for eid, (etype, body) in entities.items():
        if etype == "EDGE_CURVE":
            args = _split_step_args(body)
            if len(args) >= 3:
                v1, v2 = _step_ref(args[1]), _step_ref(args[2])
                if v1 in vpts and v2 in vpts:
                    edge_curves[eid] = (v1, v2)
            else:
                refs = [int(r) for r in _REF_ID.findall(body)]
                if len(refs) >= 2 and refs[0] in vpts and refs[1] in vpts:
                    edge_curves[eid] = (refs[0], refs[1])

    orient_edges = {}
    oe_to_ec = {}
    for eid, (etype, body) in entities.items():
        if etype == "ORIENTED_EDGE":
            args = _split_step_args(body)
            ec_id = _step_ref(args[3]) if len(args) >= 4 else (_step_refs(body)[0] if _step_refs(body) else None)
            if ec_id in edge_curves:
                a, b = edge_curves[ec_id]
                ori = _step_bool(args[4], True) if len(args) >= 5 else (".F." not in body.upper())
                orient_edges[eid] = (a, b) if ori else (b, a)
                oe_to_ec[eid] = ec_id

    # Tessellate curved STEP analytic & NURBS entities first so we know which trim EDGE_LOOPs belong to curved faces
    consumed_loops = set()
    c_verts, c_faces, c_edges = parse_step_curved_entities(entities, pts, scale, segs=segs, consumed_loops=consumed_loops)

    consumed_ecs = set()
    for eid, (etype, body) in entities.items():
        if etype == "EDGE_LOOP" and eid in consumed_loops:
            for oe in _step_refs(body):
                if oe in oe_to_ec:
                    consumed_ecs.add(oe_to_ec[oe])

    v_order, v_index = [], {}

    def _vid(vp_id):
        if vp_id not in v_index:
            v_index[vp_id] = len(v_order)
            v_order.append(vpts[vp_id])
        return v_index[vp_id]

    faces = []
    for eid, (etype, body) in entities.items():
        if etype == "EDGE_LOOP":
            if eid in consumed_loops:
                continue
            refs = [int(r) for r in _REF_ID.findall(body)]
            loop = []
            for oe in refs:
                if oe in orient_edges:
                    u, _v = orient_edges[oe]
                    vid = _vid(u)
                    if not loop or loop[-1] != vid:
                        loop.append(vid)
            if len(loop) >= 3:
                faces.append(loop)

    edges = [(_vid(a), _vid(b)) for ec_id, (a, b) in edge_curves.items() if ec_id not in consumed_ecs]

    if c_verts:
        base_v = len(v_order)
        v_order.extend(c_verts)
        faces.extend([[vi + base_v for vi in f] for f in c_faces])
        edges.extend([(a + base_v, b + base_v) for a, b in c_edges])
    if not v_order and pts:
        v_order = list(pts.values())
    return v_order, faces, edges


def _parse_iges(text, scale, segs=24):
    """Parse IGES 80-column Parameter Data lines (Type 110 Line, Type 100 Arc, Type 126 Curve, Type 128 NURBS Surface)."""
    param_chunks = []
    for line in text.splitlines():
        if len(line) >= 73 and line[72] == "P":
            param_chunks.append(line[:64].strip())
        elif re.search(r"\sP\s*\d+\s*$", line):
            param_chunks.append(re.sub(r"\sP\s*\d+\s*$", "", line).strip())
    joined = "".join(param_chunks)
    verts, faces, edges = [], [], []
    for rec in joined.split(";"):
        toks = [t.strip() for t in rec.split(",") if t.strip()]
        if not toks:
            continue
        etype = toks[0]
        if etype == "110" and len(toks) >= 7:
            vals = [float(t.replace("D", "E").replace("d", "e")) * scale for t in toks[1:7]]
            i0 = len(verts)
            verts.append((vals[0], vals[1], vals[2]))
            verts.append((vals[3], vals[4], vals[5]))
            edges.append((i0, i0 + 1))
        elif etype == "100" and len(toks) >= 8:
            z, cx, cy, x1, y1, x2, y2 = (float(t.replace("D", "E").replace("d", "e")) * scale for t in toks[1:8])
            r = math.hypot(x1 - cx, y1 - cy)
            a0, a1 = math.atan2(y1 - cy, x1 - cx), math.atan2(y2 - cy, x2 - cx)
            if a1 <= a0:
                a1 += 2.0 * math.pi
            n_seg = 16
            base = len(verts)
            for k in range(n_seg + 1):
                a = a0 + (a1 - a0) * (k / float(n_seg))
                verts.append((cx + r * math.cos(a), cy + r * math.sin(a), z))
                if k > 0:
                    edges.append((base + k - 1, base + k))
        elif etype == "126" and len(toks) >= 13:
            k_cnt = int(float(toks[1]))
            m_deg = int(float(toks[2]))
            if not (0 <= k_cnt <= MAX_IGES_CTRL_PTS) or not (0 <= m_deg <= 64):
                raise RefusalError(f"IGES curve control-point count out of safe bounds: k={k_cnt}, m={m_deg}", code="VALIDATION")
            n_knots = k_cnt + m_deg + 2
            knots = [float(t.replace("D", "E").replace("d", "e")) for t in toks[7:7 + n_knots]]
            w_start = 7 + n_knots
            weights = [float(t.replace("D", "E").replace("d", "e")) for t in toks[w_start:w_start + k_cnt + 1]]
            p_start = w_start + (k_cnt + 1)
            cpts = []
            for i in range(k_cnt + 1):
                idx = p_start + i * 3
                if idx + 2 < len(toks):
                    cpts.append(tuple(float(toks[idx + j].replace("D", "E").replace("d", "e")) * scale for j in range(3)))
            if len(cpts) >= 2:
                sampled = eval_nurbs_curve(cpts, weights, knots, m_deg, n_samples=max(segs, len(cpts) * 4))
                base = len(verts)
                verts.extend(sampled)
                for i in range(len(sampled) - 1):
                    edges.append((base + i, base + i + 1))
        elif etype == "128" and len(toks) >= 16:
            sv, sf = parse_iges_nurbs_surface(toks, scale, segs=segs)
            if sv:
                base = len(verts)
                verts.extend(sv)
                faces.extend([[vi + base for vi in f] for f in sf])
    return verts, faces, edges


def _parse_dxf(text, scale):
    """Parse ASCII DXF ENTITIES (LINE, LWPOLYLINE, POLYLINE, CIRCLE, ARC, 3DFACE)."""
    lines = [ln.strip() for ln in text.splitlines()]
    verts, faces, edges = [], [], []
    i = 0
    n = len(lines)
    while i + 1 < n:
        code, val = lines[i], lines[i + 1]
        i += 2
        if code != "0":
            continue
        if val == "LINE":
            d = {}
            while i + 1 < n and lines[i] != "0":
                d[lines[i]] = lines[i + 1]
                i += 2
            p0 = (float(d.get("10", 0)) * scale, float(d.get("20", 0)) * scale, float(d.get("30", 0)) * scale)
            p1 = (float(d.get("11", 0)) * scale, float(d.get("21", 0)) * scale, float(d.get("31", 0)) * scale)
            b = len(verts)
            verts.extend([p0, p1])
            edges.append((b, b + 1))
        elif val == "3DFACE":
            d = {}
            while i + 1 < n and lines[i] != "0":
                d[lines[i]] = lines[i + 1]
                i += 2
            pts = []
            for k in range(4):
                x = float(d.get(str(10 + k), d.get("10", 0))) * scale
                y = float(d.get(str(20 + k), d.get("20", 0))) * scale
                z = float(d.get(str(30 + k), d.get("30", 0))) * scale
                if not pts or math.dist(pts[-1], (x, y, z)) > 1e-7:
                    pts.append((x, y, z))
            if len(pts) >= 3:
                b = len(verts)
                verts.extend(pts)
                faces.append(list(range(b, b + len(pts))))
        elif val == "LWPOLYLINE":
            xs, ys, closed = [], [], False
            elev = 0.0
            while i + 1 < n and lines[i] != "0":
                c, v = lines[i], lines[i + 1]
                i += 2
                if c == "10":
                    xs.append(float(v) * scale)
                elif c == "20":
                    ys.append(float(v) * scale)
                elif c == "38":
                    elev = float(v) * scale
                elif c == "70":
                    closed = bool(int(v) & 1)
            m = min(len(xs), len(ys))
            b = len(verts)
            for k in range(m):
                verts.append((xs[k], ys[k], elev))
                if k > 0:
                    edges.append((b + k - 1, b + k))
            if closed and m >= 3:
                edges.append((b + m - 1, b))
        elif val == "CIRCLE":
            d = {}
            while i + 1 < n and lines[i] != "0":
                d[lines[i]] = lines[i + 1]
                i += 2
            cx, cy, cz = float(d.get("10", 0)) * scale, float(d.get("20", 0)) * scale, float(d.get("30", 0)) * scale
            r = float(d.get("40", 1.0)) * scale
            b = len(verts)
            for k in range(24):
                a = 2.0 * math.pi * k / 24.0
                verts.append((cx + r * math.cos(a), cy + r * math.sin(a), cz))
                edges.append((b + k, b + ((k + 1) % 24)))
        elif val == "ARC":
            d = {}
            while i + 1 < n and lines[i] != "0":
                d[lines[i]] = lines[i + 1]
                i += 2
            cx, cy, cz = float(d.get("10", 0)) * scale, float(d.get("20", 0)) * scale, float(d.get("30", 0)) * scale
            r = float(d.get("40", 1.0)) * scale
            a0 = math.radians(float(d.get("50", 0.0)))
            a1 = math.radians(float(d.get("51", 180.0)))
            if a1 <= a0:
                a1 += 2.0 * math.pi
            n_seg = max(6, int(math.ceil((a1 - a0) / (2.0 * math.pi) * 24)))
            b = len(verts)
            for k in range(n_seg + 1):
                a = a0 + (a1 - a0) * (k / float(n_seg))
                verts.append((cx + r * math.cos(a), cy + r * math.sin(a), cz))
                if k > 0:
                    edges.append((b + k - 1, b + k))
    return verts, faces, edges


def _detect_and_parse_cad(filepath, cad_text, fmt, scale, segs=32, *, fallback_scale=0.001):
    raw_bytes = None
    fp = None
    if cad_text:
        raw_enc = str(cad_text).encode("utf-8")
        if len(raw_enc) > MAX_CAD_BYTES:
            raise RefusalError("Inline CAD text exceeds 50 MB safety cap", code="VALIDATION")
        text = cad_text
        raw_bytes = raw_enc
    else:
        fp = require_read_path(filepath)
        if not fp.is_file():
            raise RefusalError(f"cad_import_ops file not found: {fp}", code="VALIDATION")
        if fp.stat().st_size > MAX_CAD_BYTES:
            raise RefusalError(f"CAD file exceeds 50 MB safety cap: {fp.name}", code="VALIDATION")
        raw_bytes = fp.read_bytes()
        text = raw_bytes.decode("utf-8", errors="ignore")

    resolved = fmt
    if resolved == "AUTO":
        ext = Path(filepath).suffix.lower() if filepath else ""
        if ext in {".stp", ".step"} or "ISO-10303-21" in text[:256]:
            resolved = "STEP"
        elif ext in {".igs", ".iges"}:
            resolved = "IGES"
        elif ext == ".dwg" or (raw_bytes and inspect_dwg_header(raw_bytes) is not None):
            resolved = "DWG"
        elif ext == ".3dm" or (raw_bytes and b"3D Geometry File Format" in raw_bytes[:64]):
            resolved = "3DM"
        else:
            resolved = "DXF"

    if resolved in {"STEP", "IGES"}:
        step_scale = float(fallback_scale) if scale is None else float(scale)
        if fp is not None:
            from . import cad_occt_backend as _occt
            oc_res = _occt.occt_read_step_or_iges(fp, chord_tol=max(0.01, 0.25 / max(1, segs // 8)))
            if oc_res is not None and oc_res[0]:
                return resolved, [(x * step_scale, y * step_scale, z * step_scale) for x, y, z in oc_res[0]], oc_res[1], []
        if resolved == "STEP":
            return resolved, *_parse_step_brep(text, step_scale, segs=segs)
        return resolved, *_parse_iges(text, step_scale, segs=segs)
    if resolved in {"DXF", "DWG"}:
        from .cad_assembly_parse import detect_dxf_unit_scale_m
        if resolved == "DWG" and raw_bytes:
            dwg_info = inspect_dwg_header(raw_bytes)
            # 1. Native ASCII-DXF-wrapped fallback (e.g. DXF payload inside .dwg container)
            dxf_fallback = extract_dwg_dxf_fallback(raw_bytes)
            if dxf_fallback:
                eff_s = (detect_dxf_unit_scale_m(dxf_fallback) or float(fallback_scale)) if scale is None else float(scale)
                dv, df, de = _parse_dxf(dxf_fallback, eff_s)
                if dv:
                    return resolved, dv, df, de
            # 2. Binary DWG: try installed external converters (dwg2dxf, ODAFileConverter, dwgread)
            if dwg_info is not None or (raw_bytes[:2] == b"AC" and "ENTITIES" not in text):
                conv = convert_binary_dwg_to_dxf_text(fp) if fp is not None else None
                if conv:
                    eff_s = (detect_dxf_unit_scale_m(conv) or float(fallback_scale)) if scale is None else float(scale)
                    cv, cf, ce = _parse_dxf(conv, eff_s)
                    if cv:
                        return resolved, cv, cf, ce
                ver_code = dwg_info["version_code"] if dwg_info else raw_bytes[:6].decode("ascii", errors="ignore")
                ver_display = dwg_info["version_display"] if dwg_info else ver_code
                installed = [name for name, _ in detect_dwg_converters()]
                conv_note = (
                    f"Installed converters ({', '.join(installed)}) could not decode this DWG."
                    if installed
                    else "No external DWG converter (dwg2dxf, ODAFileConverter, or dwgread) is installed on PATH."
                )
                raise RefusalError(
                    f"Compressed binary DWG ({ver_display}) cannot be decoded natively. {conv_note} "
                    f"Install LibreDWG (`dwg2dxf`) or ODAFileConverter, or export the drawing as ASCII DXF or STEP.",
                    code="UNSUPPORTED",
                    details={
                        "dwg_version_code": ver_code,
                        "dwg_version_label": dwg_info["version_label"] if dwg_info else ver_code,
                        "dwg_version_display": ver_display,
                        "installed_converters": installed,
                        "supported_converters": ["dwg2dxf", "ODAFileConverter", "dwgread"],
                    },
                )
        eff_s = (detect_dxf_unit_scale_m(text) or float(fallback_scale)) if scale is None else float(scale)
        return resolved, *_parse_dxf(text, eff_s)
    if resolved == "3DM":
        eff_3dm_s = float(fallback_scale) if scale is None else float(scale)
        if raw_bytes and (b"3D Geometry File Format" in raw_bytes[:64] or b"ON_MESH_ASCII:" in raw_bytes or b"ONMS" in raw_bytes):
            v_list, f_list, e_list = parse_3dm_binary(raw_bytes, eff_3dm_s, segs=segs)
            if v_list:
                return resolved, v_list, f_list, e_list
            info = inspect_3dm_header(raw_bytes)
            hdr = info["header_text"] if info else raw_bytes[:32].decode("ascii", errors="ignore").strip()
            raise RefusalError(
                f"Binary 3DM ({hdr}) has no extractable mesh, curve, point cloud, or B-rep geometry; "
                f"export as mesh 3DM, STEP, or IGES.",
                code="UNSUPPORTED",
                details={"header": hdr, "version": info["version"] if info else 0},
            )
        return resolved, *_parse_dxf(text, eff_3dm_s)
    raise RefusalError(f"Unsupported CAD format: {resolved}", code="VALIDATION")


def materialize_cad_object(scene, name, verts, faces, edges, dims_meta, create_dims=True):
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    if faces:
        # Keep only face-referenced vertices in the surface mesh and weld B-rep seams cleanly.
        used = sorted({vi for f in faces for vi in f if 0 <= vi < len(verts)})
        remap = {old: i for i, old in enumerate(used)}
        m_verts = [verts[old] for old in used]
        m_faces = [[remap[vi] for vi in f if vi in remap] for f in faces]
        m_faces = [f for f in m_faces if len(f) >= 3]
        mesh.from_pydata(m_verts, [], m_faces)
        mesh.update()
        if bmesh is not None and len(mesh.vertices) > 0:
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
    import uuid
    obj = bpy.data.objects.new(name, mesh)
    obj["angelo_cad_imported"] = True
    obj["angelo_import_batch_id"] = uuid.uuid4().hex[:12]
    if dims_meta.get("source_path"):
        obj["angelo_import_source_path"] = str(dims_meta["source_path"])
    if dims_meta.get("format"):
        obj["angelo_cad_format"] = str(dims_meta["format"]).upper()
    if dims_meta.get("unit_scale_m") is not None:
        obj["angelo_cad_unit_scale_m"] = float(dims_meta["unit_scale_m"])
    obj["angelo_cad_auto_units"] = bool(dims_meta.get("auto_detect_units", False))
    obj[CAD_DIM_PROP] = json.dumps(dims_meta)
    scene.collection.objects.link(obj)

    # Preserve imported curves as a separate parented CURVE object when mixed with mesh faces.
    if faces and edges:
        cu_c = bpy.data.curves.new(f"{name}_Curves", "CURVE")
        cu_c.dimensions = "3D"
        for a, b_idx in edges:
            if 0 <= a < len(verts) and 0 <= b_idx < len(verts):
                sp = cu_c.splines.new("POLY")
                sp.points.add(1)
                sp.points[0].co, sp.points[1].co = (*verts[a], 1.0), (*verts[b_idx], 1.0)
        if cu_c.splines:
            crv_obj = bpy.data.objects.new(f"{name}_Curves", cu_c)
            crv_obj.parent = obj
            scene.collection.objects.link(crv_obj)

    dim_obj = None
    if create_dims and verts:
        cu = bpy.data.curves.new(f"{name}_Dimensions", "CURVE")
        cu.dimensions = "3D"
        span = max(dims_meta["size_m"]) if dims_meta.get("size_m") else 0.0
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
        dim_obj = bpy.data.objects.new(f"{name}_Dimensions", cu)
        dim_obj.parent = obj
        dim_obj[CAD_DIM_PROP] = json.dumps(dims_meta)
        scene.collection.objects.link(dim_obj)
    return obj, dim_obj


def apply_cad_import_ops(context, operation):
    """Import STEP, IGES, DXF, DWG, or 3DM CAD geometry with live dimension metadata & optional assembly preservation."""
    p = operation["parameters"]
    segs = int(p.get("tessellation_segments", 32))
    auto_units = bool(p.get("auto_detect_units", False)) or (p.get("unit_scale_m") is None)
    scale = None if auto_units else float(p["unit_scale_m"])
    create_dims = bool(p.get("create_live_dimensions", True))
    is_staged = hasattr(context, "track_id") and hasattr(context, "extras")
    if bool(p.get("preserve_assembly", False)):
        from .cad_assembly_parse import materialize_cad_assembly, try_parse_cad_assembly
        is_3dm = str(p.get("format", "AUTO")).upper() in {"AUTO", "3DM"} and str(p.get("filepath", "")).lower().endswith(".3dm")
        asm_scale = None if (scale is None or (is_3dm and abs(scale - 0.001) < 1e-12)) else scale
        asm = try_parse_cad_assembly(p, asm_scale, segs)
        if asm is not None:
            fmt, asm_parts, dims_meta, n_v, n_f, n_e = asm
            missing_blks = list(dims_meta.get("missing_blocks") or ())
            if not missing_blks and asm_parts and asm_parts[0].get("missing_blocks"):
                missing_blks = list(asm_parts[0]["missing_blocks"])
            batch_id = ""
            if is_staged:
                context.extras.setdefault("v300_cad_imports", []).append({
                    "name": p["object_name"], "assembly_parts": asm_parts, "dims_meta": dims_meta, "create_dims": create_dims,
                })
                _update_stage(context)
            else:
                created_asm = materialize_cad_assembly(context.scene, p["object_name"], asm_parts, dims_meta, create_dims=create_dims)
                if created_asm:
                    batch_id = str(created_asm[0].get("angelo_import_batch_id") or "")
                if getattr(context, "view_layer", None) is not None:
                    context.view_layer.update()
            return {
                "imported": True, "format": fmt, "object_name": p["object_name"], "collection": p["object_name"],
                "preserve_assembly": True, "part_count": len(asm_parts), "vertices": n_v, "faces": n_f, "edges": n_e,
                "dimensions": dims_meta, "missing_blocks": missing_blks, "import_batch_id": batch_id,
            }
    fallback_scale = float(p.get("unit_scale_m") or 0.001)
    fmt, verts, faces, edges = _detect_and_parse_cad(
        p.get("filepath"), p.get("cad_text"), p["format"], scale, segs=segs, fallback_scale=fallback_scale,
    )
    if not verts:
        raise RefusalError(f"cad_import_ops ({fmt}): no geometry entities found", code="VALIDATION")
    eff_scale_used = float(scale) if scale is not None else fallback_scale
    auto_used = bool(scale is None) and abs(fallback_scale - 0.001) < 1e-12
    if scale is None and fmt in {"DXF", "DWG"}:
        from .cad_assembly_parse import detect_dxf_unit_scale_m
        _raw_t = p.get("cad_text") or ""
        if not _raw_t and p.get("filepath"):
            try:
                _raw_t = Path(p["filepath"]).read_text(encoding="utf-8", errors="ignore")
            except Exception:
                _raw_t = ""
        det_s = detect_dxf_unit_scale_m(_raw_t)
        if det_s is not None:
            eff_scale_used = det_s
            auto_used = True
        else:
            eff_scale_used = fallback_scale
            auto_used = abs(fallback_scale - 0.001) < 1e-12
    xs, ys, zs = [v[0] for v in verts], [v[1] for v in verts], [v[2] for v in verts]
    mn, mx = [min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)]
    sz_m = [mx[i] - mn[i] for i in range(3)]
    dims_meta = {"format": fmt, "unit_scale_m": eff_scale_used, "auto_detect_units": auto_used, "min_m": [round(v, 5) for v in mn], "max_m": [round(v, 5) for v in mx], "size_m": [round(v, 5) for v in sz_m], "size_mm": [round(v * 1000.0, 2) for v in sz_m]}
    if p.get("filepath"):
        dims_meta["source_path"] = str(Path(p["filepath"]).resolve())
    batch_id = ""
    if is_staged:
        context.extras.setdefault("v300_cad_imports", []).append({"name": p["object_name"], "verts": verts, "faces": faces, "edges": edges, "dims_meta": dims_meta, "create_dims": create_dims})
        _update_stage(context)
    else:
        mat_o, _dim_o = materialize_cad_object(context.scene, p["object_name"], verts, faces, edges, dims_meta, create_dims)
        batch_id = str(mat_o.get("angelo_import_batch_id") or "")
        if getattr(context, "view_layer", None) is not None:
            context.view_layer.update()
    return {"imported": True, "format": fmt, "object_name": p["object_name"], "vertices": len(verts), "faces": len(faces), "edges": len(edges), "dimensions": dims_meta, "import_batch_id": batch_id}
