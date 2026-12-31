# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python + NumPy Maya XGen Ogawa Alembic (.abc) + UV Scalp (.obj) + Maya loader exporter.

Supports both:
- ``GUIDES`` (Maya XGen Classic): individual editable clamped cubic B-spline guide transforms
  with tip-tangent guard (``curveBasisAndType = [0, 0, 2, 2]``, ``.knots`` len ``n + 4``).
- ``INTERACTIVE`` (Maya XGen Interactive Groom): unified ``AbcGeom_Curve_v2`` cache with
  ``width``, ``uv``, ``groom_root_uv``, ``groom_width``, ``groom_id``, ``groom_group_id``, ``groom_color``.
Converts Blender Z-up coordinates to Maya Y-up centimetres: ``(x, y, z) -> (x, z, -y) * scale_cm``.
"""

import hashlib
import os
import struct
from datetime import datetime, timezone

import numpy as np

from ...groom_abc_ogawa import (
    ABC_ARCHIVE_VERSION, ABC_FILE_VERSION, POD_BOOL, POD_FLOAT32, POD_FLOAT64, POD_INT8,
    POD_INT32, POD_UINT8, _OgawaStream, _hash16, _hash32, _write_array_prop,
    _write_compound_prop, _write_scalar_prop,
)
from ...refusal_codes import RefusalError
from ...v300_path_guard import require_write_path
from .xgen_io import atomic_publish_bundle, verify_xgen_ogawa_structure, xgen_bundle_paths

try:
    import bpy
except ImportError:
    bpy = None

XGEN_GUIDES = "GUIDES"
XGEN_INTERACTIVE = "INTERACTIVE"
_CUBIC_BSPLINE_TYPE = bytes((0, 0, 2, 2))
_LINEAR_TYPE = bytes((1, 0, 0, 0))
_MAYA_BASIS = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]], dtype=np.float64)


def resolve_xgen_scale_cm(scale_mode="SCENE_METERS_TO_CM", *, points_zup=None, custom_scale_cm=100.0):
    """Return centimetres per Blender world unit for the selected Maya XGen scale mode."""
    mode = str(scale_mode or "SCENE_METERS_TO_CM").upper()
    if mode == "SCENE_METERS_TO_CM":
        return 100.0
    if mode == "RAW_CM":
        return 1.0
    if mode == "CUSTOM":
        val = float(custom_scale_cm)
        if not np.isfinite(val) or val <= 0.0:
            raise ValueError("custom_scale_cm must be finite and > 0")
        return val
    if mode == "GROOM_CALIBRATED":
        if points_zup is not None and len(points_zup) >= 2:
            span = float(np.ptp(np.asarray(points_zup, dtype=np.float64)[:, 2]))
            if span > 1e-5:
                # Calibrate typical human head hair span (~28 cm) if model is wildly off-scale.
                if span > 5.0:
                    return 1.0
                if span < 0.05:
                    return 1000.0
        return 100.0
    raise ValueError(f"Unknown XGen scale_mode: {scale_mode!r}")


def _to_maya_cm(points_zup, scale_cm):
    pts = np.asarray(points_zup, dtype=np.float64).reshape(-1, 3)
    return np.ascontiguousarray((pts @ _MAYA_BASIS.T) * float(scale_cm), dtype="<f4")


def _clamped_cubic_knots(counts):
    """Build Alembic Maya clamped cubic B-spline knots (n + 4 entries per curve, multiplicity 4 at ends)."""
    parts = []
    for n in counts:
        n_i = int(n)
        k = np.empty(n_i + 4, dtype="<f4")
        k[:4] = 0.0
        if n_i > 4:
            k[4:-4] = np.arange(1, n_i - 3, dtype="<f4")
        k[-4:] = float(max(1, n_i - 3))
        parts.append(k)
    return np.concatenate(parts) if parts else np.zeros(0, dtype="<f4")


def _resample_guide_cubic(pts, target_cv=24):
    """Resample a guide polyline to ``target_cv`` CVs with Maya tip-tangent anti-collapse guard."""
    arr = np.asarray(pts, dtype=np.float64)
    seg = np.linalg.norm(arr[1:] - arr[:-1], axis=1)
    arc = np.concatenate([[0.0], np.cumsum(seg)])
    tot = float(arc[-1])
    if tot < 1e-7:
        return None
    k = max(4, int(target_cv))
    t = np.linspace(0.0, tot, k)
    out = np.column_stack([np.interp(t, arc, arr[:, d]) for d in range(3)])
    # Tip-tangent guard: ensure final two segments never collapse onto each other in Maya NURBS.
    d_last = out[-1] - out[-2]
    if float(np.linalg.norm(d_last)) < 1e-5 * tot and k >= 3:
        prev = out[-2] - out[-3]
        pl = float(np.linalg.norm(prev))
        if pl > 1e-8:
            out[-1] = out[-2] + (prev / pl) * (1e-3 * tot)
    return out


def _select_classic_guides(points, counts, widths, root_uv, group_ids, groom_guide,
                           *, max_guides=320, guide_cv_count=24):
    """Select and resample up to ``max_guides`` clean cubic B-spline guides for Maya Classic XGen."""
    n_c = len(counts)
    starts = np.r_[0, np.cumsum(counts[:-1], dtype=np.int64)]
    ends = starts + counts
    g_idx = np.flatnonzero(np.asarray(groom_guide, dtype=np.int32) != 0) if groom_guide is not None else np.arange(n_c)
    provenance = "authored_guides"
    if len(g_idx) == 0:
        g_idx = np.arange(n_c)
        provenance = "render_fallback"
    cap = max(1, int(max_guides))
    if len(g_idx) > cap:
        pick = np.linspace(0, len(g_idx) - 1, cap).round().astype(np.int64)
        g_idx = g_idx[pick]

    g_pts, g_w, g_cnt, g_uv, g_gid = [], [], [], [], []
    for ci in g_idx.tolist():
        s, e = int(starts[ci]), int(ends[ci])
        res = _resample_guide_cubic(points[s:e], target_cv=guide_cv_count)
        if res is None:
            continue
        k = len(res)
        w_src = widths[s:e]
        w_res = np.interp(np.linspace(0.0, 1.0, k), np.linspace(0.0, 1.0, len(w_src)), w_src)
        g_pts.append(res)
        g_w.append(w_res)
        g_cnt.append(k)
        g_uv.append(root_uv[ci])
        g_gid.append(group_ids[ci])
    if not g_pts:
        raise ValueError("write_maya_xgen_bundle: no valid non-degenerate guides for Maya XGen export")
    return (
        np.vstack(g_pts),
        np.asarray(g_cnt, dtype=np.int32),
        np.concatenate(g_w),
        np.asarray(g_uv, dtype=np.float32),
        np.asarray(g_gid, dtype=np.int32),
        provenance,
    )


def _write_curve_shape(st, shape_name, pts_f32, counts_i32, widths_f32, ruv_f32,
                       ids_i32, gid_i32, col_f32, *, cubic=True):
    bmin = pts_f32.min(axis=0).astype("<f8")
    bmax = pts_f32.max(axis=0).astype("<f8")
    bnds_b = np.concatenate([bmin, bmax]).astype("<f8").tobytes()

    m_i32_u = "arrayExtent=1;geoScope=uni;isGeomParam=true;podExtent=1;podName=int32_t"
    m_v2f_u = "arrayExtent=1;geoScope=uni;interpretation=vector;isGeomParam=true;podExtent=2;podName=float32_t"
    m_f32_v = "arrayExtent=1;geoScope=vtx;isGeomParam=true;podExtent=1;podName=float32_t"
    m_c3f_v = "arrayExtent=1;geoScope=vtx;interpretation=rgb;isGeomParam=true;podExtent=3;podName=float32_t"

    arb = [
        _write_array_prop(st, "groom_root_uv", POD_FLOAT32, 2, ruv_f32.astype("<f4").tobytes(), m_v2f_u),
        _write_array_prop(st, "groom_width", POD_FLOAT32, 1, widths_f32.astype("<f4").tobytes(), m_f32_v),
        _write_array_prop(st, "groom_id", POD_INT32, 1, ids_i32.astype("<i4").tobytes(), m_i32_u),
        _write_array_prop(st, "groom_group_id", POD_INT32, 1, gid_i32.astype("<i4").tobytes(), m_i32_u),
    ]
    if col_f32 is not None:
        arb.append(_write_array_prop(st, "groom_color", POD_FLOAT32, 3, col_f32.astype("<f4").tobytes(), m_c3f_v))

    geom_ch = [
        _write_scalar_prop(st, ".selfBnds", POD_FLOAT64, 6, bnds_b, "interpretation=box"),
        _write_array_prop(st, "P", POD_FLOAT32, 3, pts_f32.tobytes(), "geoScope=vtx;interpretation=point", is_homogenous=False),
        _write_array_prop(st, "nVertices", POD_INT32, 1, counts_i32.astype("<i4").tobytes(), ""),
        _write_scalar_prop(st, "curveBasisAndType", POD_UINT8, 4, _CUBIC_BSPLINE_TYPE if cubic else _LINEAR_TYPE, ""),
        _write_array_prop(st, "width", POD_FLOAT32, 1, widths_f32.astype("<f4").tobytes(), m_f32_v),
        _write_array_prop(st, "uv", POD_FLOAT32, 2, ruv_f32.astype("<f4").tobytes(), m_v2f_u),
        _write_compound_prop(st, ".arbGeomParams", arb),
    ]
    if cubic:
        geom_ch.append(_write_array_prop(st, ".knots", POD_FLOAT32, 1, _clamped_cubic_knots(counts_i32).tobytes(), ""))
    geom = _write_compound_prop(st, ".geom", geom_ch, "schema=AbcGeom_Curve_v2;schemaBaseType=AbcGeom_GeomBase_v1")
    props_ref = st.write_group([geom[0], st.write_data(geom[1])])
    hashes_ref = st.write_data(_hash16(pts_f32.tobytes()) + b"\x00" * 16)
    obj_ref = st.write_group([props_ref, hashes_ref])
    mi = st.meta_index("schema=AbcGeom_Curve_v2;schemaBaseType=AbcGeom_GeomBase_v1;schemaObjTitle=AbcGeom_Curve_v2:.geom")
    sb = shape_name.encode("utf-8")
    hdr = struct.pack("<I", len(sb)) + sb + bytes((mi,))
    return obj_ref, hdr, bnds_b


def _write_xform(st, name, children_refs_hdrs, bnds_b):
    ident = np.eye(4, dtype="<f8").tobytes()
    xf = _write_compound_prop(st, ".xform", [
        _write_scalar_prop(st, ".inherits", POD_BOOL, 1, b"\x01", ""),
        _write_scalar_prop(st, ".ops", POD_UINT8, 1, bytes((0x30,)), ""),
        _write_scalar_prop(st, ".vals", POD_FLOAT64, 16, ident, ""),
    ], "schema=AbcGeom_Xform_v3")
    vis = _write_scalar_prop(st, "visible", POD_INT8, 1, b"\x01", "")
    props_ref = st.write_group([xf[0], vis[0], st.write_data(xf[1] + vis[1])])
    c_refs = [r for r, _ in children_refs_hdrs]
    xb = name.encode("utf-8")
    # Alembic Ogawa OrData expects one 32-byte footer hash after ALL concatenated sibling headers.
    c_hdr = b"".join(h for _, h in children_refs_hdrs) + _hash32(xb, bnds_b)
    obj_ref = st.write_group([props_ref, *c_refs, st.write_data(c_hdr)])
    mi = st.meta_index("schema=AbcGeom_Xform_v3;schemaObjTitle=AbcGeom_Xform_v3:.xform")
    hdr = struct.pack("<I", len(xb)) + xb + bytes((mi,))
    return obj_ref, hdr


def _encode_scalp_obj(verts_maya_cm, tris, uvs=None, tri_uvs=None):
    """Encode a Maya-ready Y-up cm UV-mapped binding scalp ``.obj`` preserving per-corner UV seams."""
    lines = ["# Angelo Maya XGen Binding Scalp (Y-up cm)"]
    for v in verts_maya_cm:
        lines.append(f"v {v[0]:.5f} {v[1]:.5f} {v[2]:.5f}")
    if tri_uvs is not None and len(tri_uvs) == len(tris) * 3:
        for uv in tri_uvs:
            lines.append(f"vt {uv[0]:.6f} {uv[1]:.6f}")
        for ti, tri in enumerate(tris):
            a, b, c = int(tri[0]) + 1, int(tri[1]) + 1, int(tri[2]) + 1
            u0 = ti * 3 + 1
            lines.append(f"f {a}/{u0} {b}/{u0 + 1} {c}/{u0 + 2}")
    elif uvs is not None and len(uvs) == len(verts_maya_cm):
        for uv in uvs:
            lines.append(f"vt {uv[0]:.6f} {uv[1]:.6f}")
        for tri in tris:
            a, b, c = int(tri[0]) + 1, int(tri[1]) + 1, int(tri[2]) + 1
            lines.append(f"f {a}/{a} {b}/{b} {c}/{c}")
    else:
        for tri in tris:
            lines.append(f"f {int(tri[0]) + 1} {int(tri[1]) + 1} {int(tri[2]) + 1}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _encode_maya_loader_script(abc_name, scalp_name, profile):
    """Encode a self-contained Maya Python loader script for XGen Classic or Interactive Groom."""
    return (
        "# Angelo Maya XGen Import Helper (Y-up cm)\n"
        "import os\nimport maya.cmds as cmds\n\n"
        f"ABC_FILE = os.path.join(os.path.dirname(__file__), {abc_name!r})\n"
        f"SCALP_FILE = os.path.join(os.path.dirname(__file__), {scalp_name!r}) if {bool(scalp_name)!r} else ''\n"
        f"PROFILE = {profile!r}\n\n"
        "def import_angelo_xgen():\n"
        "    cmds.loadPlugin('AbcImport', quiet=True)\n"
        "    if SCALP_FILE and os.path.isfile(SCALP_FILE):\n"
        "        cmds.file(SCALP_FILE, i=True, type='OBJ', ignoreVersion=True, options='mo=1')\n"
        "    cmds.AbcImport(ABC_FILE, mode='import')\n"
        "    print(f'[Angelo] Imported Maya XGen ({PROFILE}): {ABC_FILE}')\n\n"
        "if __name__ == '__main__':\n    import_angelo_xgen()\n"
    ).encode("utf-8")


def write_maya_xgen_bundle(
    filepath, strands_points, curve_counts, *, groom_name="Angelo_XGen",
    profile=XGEN_GUIDES, scale_mode="SCENE_METERS_TO_CM", custom_scale_cm=100.0,
    groom_width=None, groom_root_uv=None, groom_group_id=None, groom_guide=None,
    groom_color=None, scalp_verts=None, scalp_tris=None, scalp_uv=None, scalp_tri_uv=None,
    max_guides=320, guide_cv_count=24, write_script=True, verify=True,
    enforce_path_guard=False,
):
    """Write Maya XGen Y-up cm Ogawa ``.abc`` + optional UV scalp ``.obj`` + Maya loader ``.py`` atomically."""
    pts = np.asarray(strands_points, dtype=np.float64).reshape(-1, 3)
    counts = np.asarray(curve_counts, dtype=np.int32).reshape(-1)
    n_c = len(counts)
    if n_c == 0 or int(counts.sum()) != len(pts):
        raise ValueError("write_maya_xgen_bundle: mismatched curve counts and point array")

    w_all = np.full(len(pts), 0.001, dtype=np.float64) if groom_width is None else np.asarray(groom_width, dtype=np.float64).reshape(len(pts))
    ruv = np.full((n_c, 2), 0.5, dtype=np.float32) if groom_root_uv is None else np.asarray(groom_root_uv, dtype=np.float32).reshape(n_c, 2)
    gid = np.zeros(n_c, dtype=np.int32) if groom_group_id is None else np.asarray(groom_group_id, dtype=np.int32).reshape(n_c)
    col = None if groom_color is None else np.clip(np.asarray(groom_color, dtype=np.float32).reshape(len(pts), 3), 0.0, 1.0)

    prof = str(profile or XGEN_GUIDES).upper()
    if prof not in (XGEN_GUIDES, XGEN_INTERACTIVE):
        raise ValueError(f"Unsupported XGen profile: {profile!r}")
    scale_cm = resolve_xgen_scale_cm(scale_mode, points_zup=pts, custom_scale_cm=custom_scale_cm)

    provenance = "interactive_strands"
    if prof == XGEN_GUIDES:
        pts, counts, w_all, ruv, gid, provenance = _select_classic_guides(
            pts, counts, w_all, ruv, gid, groom_guide,
            max_guides=max_guides, guide_cv_count=guide_cv_count,
        )
        col = None

    p_maya = _to_maya_cm(pts, scale_cm)
    w_maya = np.maximum(w_all * scale_cm, 1e-5).astype("<f4")
    ids = np.arange(len(counts), dtype=np.int32)
    bmin = p_maya.min(axis=0).astype("<f8")
    bmax = p_maya.max(axis=0).astype("<f8")
    bnds_b = np.concatenate([bmin, bmax]).astype("<f8").tobytes()

    safe = str(groom_name or "Angelo_XGen").replace("/", "_").replace("\\", "_").replace("\x00", "").strip()[:40] or "Angelo_XGen"
    st = _OgawaStream()
    if prof == XGEN_GUIDES:
        starts = np.r_[0, np.cumsum(counts[:-1], dtype=np.int64)]
        guide_xforms = []
        for i in range(len(counts)):
            s, e = int(starts[i]), int(starts[i] + counts[i])
            g_name = f"guide_{i:04d}"
            sh_ref, sh_hdr, gb = _write_curve_shape(
                st, f"{g_name}Shape", p_maya[s:e], counts[i:i + 1], w_maya[s:e],
                ruv[i:i + 1], ids[i:i + 1], gid[i:i + 1], None, cubic=True,
            )
            guide_xforms.append(_write_xform(st, g_name, [(sh_ref, sh_hdr)], gb))
        root_xf_ref, root_xf_hdr = _write_xform(st, f"{safe}_Guides", guide_xforms, bnds_b)
    else:
        sh_ref, sh_hdr, gb = _write_curve_shape(
            st, f"{safe}_InteractiveShape", p_maya, counts, w_maya, ruv, ids, gid, col, cubic=False,
        )
        root_xf_ref, root_xf_hdr = _write_xform(st, f"{safe}_Interactive", [(sh_ref, sh_hdr)], gb)

    cb = _write_scalar_prop(st, ".childBnds", POD_FLOAT64, 6, bnds_b, "interpretation=box")
    top_props = st.write_group([cb[0], st.write_data(cb[1])])
    top_ref = st.write_group([top_props, root_xf_ref, st.write_data(root_xf_hdr + _hash32(b"ABC", bnds_b))])
    now_s = datetime.now(timezone.utc).strftime("%a %b %d %H:%M:%S %Y")
    top_meta = (
        f"FramesPerTimeUnit=24.000000;_ai_AlembicVersion=Alembic 1.8.3 (Angelo Maya XGen {prof});"
        f"_ai_Application=Angelo;_ai_DateWritten={now_s};_ai_Description=Maya XGen Y-up cm"
    ).encode("utf-8")
    root_ref = st.write_group([
        st.write_data(struct.pack("<I", ABC_ARCHIVE_VERSION)),
        st.write_data(struct.pack("<I", ABC_FILE_VERSION)),
        top_ref,
        st.write_data(top_meta),
        st.write_data(struct.pack("<IdId", 1, 1.0, 1, 0.0)),
        st.write_data(st.encode_metadata_table()),
    ])
    blob = st.finalize(root_ref)
    if verify:
        verify_xgen_ogawa_structure(
            blob, expected_root_children=1,
            expected_nested_children=int(len(counts)) if prof == XGEN_GUIDES else 1,
        )

    has_scalp = scalp_verts is not None and scalp_tris is not None and len(scalp_tris) > 0
    abs_abc, scalp_out, script_out = xgen_bundle_paths(
        filepath, include_scalp=has_scalp, include_script=write_script,
        enforce_path_guard=enforce_path_guard,
    )

    payloads = [(abs_abc, blob)]
    scalp_faces = 0
    if has_scalp and scalp_out:
        payloads.append((scalp_out, _encode_scalp_obj(_to_maya_cm(scalp_verts, scale_cm), scalp_tris, scalp_uv, scalp_tri_uv)))
        scalp_faces = int(len(scalp_tris))
    if write_script and script_out:
        payloads.append((script_out, _encode_maya_loader_script(
            os.path.basename(abs_abc), os.path.basename(scalp_out) if scalp_out else "", prof,
        )))
    atomic_publish_bundle(payloads)

    return {
        "filepath": abs_abc,
        "scalp_path": scalp_out,
        "script_path": script_out,
        "profile": prof,
        "scale_mode": str(scale_mode).upper(),
        "scale_cm": float(scale_cm),
        "curves": int(len(counts)),
        "points": int(len(p_maya)),
        "scalp_faces": scalp_faces,
        "guide_provenance": provenance,
        "bytes": int(len(blob)),
        "height_cm": round(float(bmax[1] - bmin[1]), 3),
        "sha256": hashlib.sha256(blob).hexdigest(),
    }


def export_groom_xgen(curves_obj, filepath, *, profile=XGEN_GUIDES, scale_mode="SCENE_METERS_TO_CM",
                      custom_scale_cm=100.0, max_guides=320, guide_cv_count=24,
                      enforce_path_guard=True, depsgraph=None):
    """Export a Blender ``CURVES`` groom (plus evaluated bound scalp if present) to a Maya XGen bundle."""
    if bpy is None:
        raise RuntimeError("export_groom_xgen requires Blender (bpy)")
    from ...groom_abc_export import extract_curves_for_ue5_abc

    path = str(require_write_path(filepath, forbid_symlinks=True)) if enforce_path_guard else os.path.abspath(os.path.expanduser(str(filepath or "").strip()))
    if not path or not path.lower().endswith(".abc"):
        raise RefusalError("export_groom_xgen: filepath must end with '.abc'", code="VALIDATION")

    dg = depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get()
    # Evaluate curves and scalp from the exact same depsgraph pose so animated/deformed exports stay aligned.
    ext = extract_curves_for_ue5_abc(curves_obj, allow_rest_pose=False, depsgraph=dg)
    scalp_v = scalp_t = scalp_tri_uv = None
    surf = getattr(curves_obj.data, "surface", None)
    if surf is None and curves_obj.get("angelo_scalp_object"):
        surf = bpy.data.objects.get(str(curves_obj["angelo_scalp_object"]))
    if surf is not None and surf.type == "MESH" and surf.data is not None and len(surf.data.polygons) > 0:
        ev = surf.evaluated_get(dg)
        me = ev.to_mesh(preserve_all_data_layers=True, depsgraph=dg)
        try:
            me.calc_loop_triangles()
            if len(me.loop_triangles) > 0:
                mw = np.asarray(ev.matrix_world, dtype=np.float64)
                vl = np.empty(len(me.vertices) * 3, dtype=np.float32)
                me.vertices.foreach_get("co", vl)
                scalp_v = vl.reshape(-1, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3][None, :]
                tv = np.empty(len(me.loop_triangles) * 3, dtype=np.int32)
                me.loop_triangles.foreach_get("vertices", tv)
                scalp_t = tv.reshape(-1, 3)
                tl = np.empty(len(me.loop_triangles) * 3, dtype=np.int32)
                me.loop_triangles.foreach_get("loops", tl)
                tl = tl.reshape(-1, 3)
                if float(np.linalg.det(mw[:3, :3])) < 0.0:
                    scalp_t = scalp_t[:, [0, 2, 1]].copy()
                    tl = tl[:, [0, 2, 1]].copy()
                uvl = me.uv_layers.get(curves_obj.data.surface_uv_map or "UVMap") or me.uv_layers.active
                if uvl is not None and len(uvl.data) == len(me.loops):
                    uv_b = np.empty(len(me.loops) * 2, dtype=np.float32)
                    uvl.data.foreach_get("uv", uv_b)
                    scalp_tri_uv = uv_b.reshape(-1, 2)[tl.ravel()]
        finally:
            ev.to_mesh_clear()

    try:
        return write_maya_xgen_bundle(
            path, ext["points"], ext["counts"], groom_name=curves_obj.name,
            profile=profile, scale_mode=scale_mode, custom_scale_cm=custom_scale_cm,
            groom_width=ext["groom_width"], groom_root_uv=ext["groom_root_uv"],
            groom_group_id=ext["groom_group_id"], groom_guide=ext["groom_guide"],
            groom_color=ext["groom_color"], scalp_verts=scalp_v, scalp_tris=scalp_t, scalp_tri_uv=scalp_tri_uv,
            max_guides=max_guides, guide_cv_count=guide_cv_count, verify=True,
            enforce_path_guard=enforce_path_guard,
        )
    except RefusalError:
        raise
    except (ValueError, OSError) as exc:
        raise RefusalError(f"export_groom_xgen: {exc}", code="IO_ERROR") from exc
