# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional OpenCASCADE (OCCT / OCP / pythonocc) backend probe & B-Rep operations (v3.2.0).

Probes installed Python OpenCASCADE bindings (``OCP`` from cadquery-ocp or ``OCC.Core`` from
pythonocc-core) without ever failing when OCCT is not installed, allowing ``cad_brep_kernel``
to transparently accelerate exact B-Rep fillets, chamfers, shelling, booleans, and STEP/IGES
exchange while maintaining a 100% deterministic built-in native fallback.
"""

import ctypes
import importlib
import os
from pathlib import Path
import sys

_PROBE_CACHE = None
_NATIVE_LIB = None
_NATIVE_CHECKED = False
_DLL_DIR_HANDLES = []


def _native_occt_lib_name():
    if sys.platform == "win32":
        return "angelo_occt.dll"
    if sys.platform == "darwin":
        return "libangelo_occt.dylib"
    return "libangelo_occt.so"


def _is_system_root_or_prefix(path: Path) -> bool:
    parts = path.parts
    if len(parts) <= 1:
        return True
    norm = str(path).rstrip("/\\").lower()
    if norm in {"/usr", "/usr/local", "/opt", "/opt/homebrew", "/library", "/system", "c:\\windows", "c:\\program files"}:
        return True
    return False


def _native_occt_candidates():
    lib_name = _native_occt_lib_name()
    seen = set()

    def _emit(p: Path):
        key = str(p)
        if key not in seen:
            seen.add(key)
            return p
        return None

    env = os.environ.get("ANGELO_OCCT_LIB", "").strip()
    if env:
        c = _emit(Path(env))
        if c is not None:
            yield c

    # Prefer the exact Blender/Angelo executable directory (macOS/Windows/Linux).
    try:
        import bpy
        bin_raw = getattr(getattr(bpy, "app", None), "binary_path", "") or ""
        if bin_raw:
            bin_p = Path(bin_raw).resolve()
            for cand in (
                bin_p.parent / "lib" / "occt" / lib_name,
                bin_p.parent.parent / "Resources" / "lib" / "occt" / lib_name,
                bin_p.parent.parent / "lib" / "occt" / lib_name,
            ):
                if not _is_system_root_or_prefix(cand.parent.parent.parent):
                    c = _emit(cand)
                    if c is not None:
                        yield c
    except Exception:
        pass

    # Bounded bundle-relative search from embedded Python (e.g. <app>/<ver>/python/bin/python*).
    # Never traverse above the app root or into filesystem roots like /lib/occt or C:\lib\occt.
    exe = Path(sys.executable).resolve()
    parents = list(exe.parents)
    for idx, parent in enumerate(parents[:5]):
        if _is_system_root_or_prefix(parent):
            break
        if parent.name == "Resources":
            c = _emit(parent / "lib" / "occt" / lib_name)
            if c is not None:
                yield c
            break
        if parent.name in {"5.3", "5.2", "5.1", "python"} and idx + 1 < len(parents):
            app_root = parents[idx + 1]
            if not _is_system_root_or_prefix(app_root):
                c = _emit(app_root / "lib" / "occt" / lib_name)
                if c is not None:
                    yield c
        if (parent / "lib" / "occt" / lib_name).is_file() and any(
            (parent / marker).exists()
            for marker in ("Angelo", "Angelo.exe", "blender", "blender.exe", "5.3", "5.2", "Resources")
        ):
            c = _emit(parent / "lib" / "occt" / lib_name)
            if c is not None:
                yield c


def _load_native_occt():
    global _NATIVE_LIB, _NATIVE_CHECKED
    if _NATIVE_CHECKED:
        return _NATIVE_LIB
    _NATIVE_CHECKED = True
    c_vp, c_d, c_i, c_cp = ctypes.c_void_p, ctypes.c_double, ctypes.c_int, ctypes.c_char_p
    c_dp, c_ip = ctypes.POINTER(c_d), ctypes.POINTER(c_i)
    for cand in _native_occt_candidates():
        if not cand.is_file():
            continue
        dll_dir_cookie = None
        try:
            if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
                dll_dir_cookie = os.add_dll_directory(str(cand.parent))
            lib = ctypes.CDLL(str(cand))
            if dll_dir_cookie is not None:
                _DLL_DIR_HANDLES.append(dll_dir_cookie)
                dll_dir_cookie = None
            lib.angelo_occt_version.argtypes, lib.angelo_occt_version.restype = [], c_cp
            lib.angelo_occt_shape_free.argtypes, lib.angelo_occt_shape_free.restype = [c_vp], None
            lib.angelo_occt_make_box.argtypes = [c_d, c_d, c_d, c_d, c_d, c_d, c_cp, c_i]
            lib.angelo_occt_make_box.restype = c_vp
            lib.angelo_occt_make_cylinder.argtypes = [c_d, c_d, c_d, c_d, c_d, c_cp, c_i]
            lib.angelo_occt_make_cylinder.restype = c_vp
            lib.angelo_occt_make_ring_band.argtypes = [c_d, c_d, c_d, c_cp, c_i]
            lib.angelo_occt_make_ring_band.restype = c_vp
            lib.angelo_occt_boolean.argtypes = [c_vp, c_vp, c_i, c_cp, c_i]
            lib.angelo_occt_boolean.restype = c_vp
            lib.angelo_occt_fillet_all.argtypes = [c_vp, c_d, c_cp, c_i]
            lib.angelo_occt_fillet_all.restype = c_vp
            lib.angelo_occt_chamfer_all.argtypes = [c_vp, c_d, c_cp, c_i]
            lib.angelo_occt_chamfer_all.restype = c_vp
            lib.angelo_occt_shell.argtypes = [c_vp, c_d, c_i, c_cp, c_i]
            lib.angelo_occt_shell.restype = c_vp
            lib.angelo_occt_tessellate.argtypes = [
                c_vp, c_d, ctypes.POINTER(c_dp), c_ip, ctypes.POINTER(c_ip), c_ip, c_cp, c_i
            ]
            lib.angelo_occt_tessellate.restype = c_i
            lib.angelo_occt_free_mesh.argtypes, lib.angelo_occt_free_mesh.restype = [c_dp, c_ip], None
            lib.angelo_occt_read_step.argtypes, lib.angelo_occt_read_step.restype = [c_cp, c_cp, c_i], c_vp
            lib.angelo_occt_read_iges.argtypes, lib.angelo_occt_read_iges.restype = [c_cp, c_cp, c_i], c_vp
            lib.angelo_occt_write_step.argtypes, lib.angelo_occt_write_step.restype = [c_vp, c_cp, c_cp, c_i], c_i
            lib.angelo_occt_write_iges.argtypes, lib.angelo_occt_write_iges.restype = [c_vp, c_cp, c_cp, c_i], c_i
            _NATIVE_LIB = lib
            return lib
        except OSError:
            if dll_dir_cookie is not None:
                try:
                    dll_dir_cookie.close()
                except Exception:
                    pass
            continue
    return None


class _NativeShape:
    """RAII owner for a native C++ OpenCASCADE TopoDS_Shape handle."""
    __slots__ = ("_lib", "handle")

    def __init__(self, lib, handle):
        self._lib = lib
        self.handle = handle

    def __del__(self):
        h = getattr(self, "handle", None)
        if h:
            self.handle = None
            try:
                self._lib.angelo_occt_shape_free(h)
            except Exception:
                pass


def _native_call(lib, fn, *args):
    err = ctypes.create_string_buffer(256)
    res = fn(*args, err, 256)
    if not res:
        msg = err.value.decode("utf-8", errors="replace") or "OpenCASCADE operation failed"
        raise RuntimeError(msg)
    return _NativeShape(lib, res)


def _native_prim(lib, ftype, p):
    if ftype == "PRIMITIVE_BOX":
        w, d, h = _dim_m(p, "sx", "width_mm", 0.02), _dim_m(p, "sy", "depth_mm", 0.02), _dim_m(p, "sz", "height_mm", 0.01)
        ox, oy, oz = [float(v) for v in (p.get("origin") or (0.0, 0.0, 0.0))]
        return _native_call(lib, lib.angelo_occt_make_box, ox, oy, oz, w, d, h)
    if ftype == "PRIMITIVE_CYLINDER":
        r, h = _dim_m(p, "radius", "radius_mm", 0.01), _dim_m(p, "height", "height_mm", 0.02)
        ox, oy, oz = [float(v) for v in (p.get("origin") or (0.0, 0.0, 0.0))]
        return _native_call(lib, lib.angelo_occt_make_cylinder, ox, oy, oz, r, h)
    if ftype == "PRIMITIVE_RING_BAND":
        if p.get("inner_radius") is not None: ir = max(1e-4, float(p["inner_radius"]))
        elif p.get("inner_radius_mm") is not None: ir = max(1e-4, float(p["inner_radius_mm"]) * 0.001)
        elif p.get("inner_diameter_mm") is not None: ir = max(1e-4, float(p["inner_diameter_mm"]) * 0.0005)
        else: ir = 0.00865
        return _native_call(lib, lib.angelo_occt_make_ring_band, ir,
                            _dim_m(p, "thickness", "thickness_mm", 0.002),
                            _dim_m(p, "width", "width_mm", 0.004))
    return None


def _native_tessellate(lib, shape, chord_tol=0.05):
    v_ptr, n_v = ctypes.POINTER(ctypes.c_double)(), ctypes.c_int(0)
    f_ptr, n_f = ctypes.POINTER(ctypes.c_int)(), ctypes.c_int(0)
    err = ctypes.create_string_buffer(256)
    ok = lib.angelo_occt_tessellate(shape.handle, float(chord_tol),
                                    ctypes.byref(v_ptr), ctypes.byref(n_v),
                                    ctypes.byref(f_ptr), ctypes.byref(n_f), err, 256)
    if not ok:
        raise RuntimeError(err.value.decode("utf-8", errors="replace") or "OpenCASCADE tessellate failed")
    try:
        nv, nf = int(n_v.value), int(n_f.value)
        verts = [(v_ptr[i * 3], v_ptr[i * 3 + 1], v_ptr[i * 3 + 2]) for i in range(nv)]
        faces = [(f_ptr[i * 3], f_ptr[i * 3 + 1], f_ptr[i * 3 + 2]) for i in range(nf)]
        return verts, faces
    finally:
        lib.angelo_occt_free_mesh(v_ptr, f_ptr)


def probe_occt():
    """Return ``{"available": bool, "binding": "angelo_occt"|"OCP"|"OCC.Core"|"", "version": str}``."""
    global _PROBE_CACHE
    if _PROBE_CACHE is not None:
        return dict(_PROBE_CACHE)
    lib = _load_native_occt()
    if lib is not None:
        raw_ver = lib.angelo_occt_version()
        ver = raw_ver.decode("utf-8", errors="replace") if raw_ver else "occt"
        _PROBE_CACHE = {"available": True, "binding": "angelo_occt", "version": ver}
        return dict(_PROBE_CACHE)
    for mod_name in ("OCP.BRepPrimAPI", "OCC.Core.BRepPrimAPI"):
        try:
            importlib.import_module(mod_name)
            binding = "OCP" if mod_name.startswith("OCP.") else "OCC.Core"
            ver = ""
            try:
                std = importlib.import_module(f"{binding}.Standard")
                ver_cls = getattr(std, "Standard_Version", None)
                ver_fn = getattr(ver_cls, "String_s", None) or getattr(ver_cls, "String", None)
                if ver_fn is not None:
                    ver = str(ver_fn())
            except Exception:
                ver = "occt"
            _PROBE_CACHE = {"available": True, "binding": binding, "version": ver}
            return dict(_PROBE_CACHE)
        except ImportError:
            continue
    _PROBE_CACHE = {"available": False, "binding": "", "version": ""}
    return dict(_PROBE_CACHE)


def available():
    return bool(probe_occt()["available"])


def _mod(sub):
    info = probe_occt()
    if not info["available"]:
        return None
    return importlib.import_module(f"{info['binding']}.{sub}")


def _dim_m(params, m_key, mm_key, default_m):
    if m_key in params and params[m_key] is not None:
        return max(1e-4, float(params[m_key]))
    if mm_key in params and params[mm_key] is not None:
        return max(1e-4, float(params[mm_key]) * 0.001)
    return float(default_m)


def _check_op_shape(op, label):
    if hasattr(op, "IsDone") and not op.IsDone() and hasattr(op, "Build"):
        op.Build()
    if hasattr(op, "IsDone") and not op.IsDone():
        raise RuntimeError(f"OpenCASCADE {label} failed (IsDone=False)")
    sh = op.Shape()
    if sh is None or (hasattr(sh, "IsNull") and sh.IsNull()):
        raise RuntimeError(f"OpenCASCADE {label} produced a null shape")
    return sh


def _make_prim_shape(ftype, p, prim, algo_m, gp_m):
    if ftype == "PRIMITIVE_BOX":
        w = _dim_m(p, "sx", "width_mm", 0.02)
        d = _dim_m(p, "sy", "depth_mm", 0.02)
        h = _dim_m(p, "sz", "height_mm", 0.01)
        ox, oy, oz = [float(v) for v in (p.get("origin") or (0.0, 0.0, 0.0))]
        return _check_op_shape(prim.BRepPrimAPI_MakeBox(gp_m.gp_Pnt(ox - 0.5 * w, oy - 0.5 * d, oz), w, d, h), "BOX")
    if ftype == "PRIMITIVE_CYLINDER":
        r = _dim_m(p, "radius", "radius_mm", 0.01)
        h = _dim_m(p, "height", "height_mm", 0.02)
        ox, oy, oz = [float(v) for v in (p.get("origin") or (0.0, 0.0, 0.0))]
        ax = gp_m.gp_Ax2(gp_m.gp_Pnt(ox, oy, oz), gp_m.gp_Dir(0.0, 0.0, 1.0))
        return _check_op_shape(prim.BRepPrimAPI_MakeCylinder(ax, r, h), "CYLINDER")
    if ftype == "PRIMITIVE_RING_BAND":
        if p.get("inner_radius") is not None:
            ir = max(1e-4, float(p["inner_radius"]))
        elif p.get("inner_radius_mm") is not None:
            ir = max(1e-4, float(p["inner_radius_mm"]) * 0.001)
        elif p.get("inner_diameter_mm") is not None:
            ir = max(1e-4, float(p["inner_diameter_mm"]) * 0.0005)
        else:
            ir = 0.00865
        th = _dim_m(p, "thickness", "thickness_mm", 0.002)
        wd = _dim_m(p, "width", "width_mm", 0.004)
        outer = _check_op_shape(prim.BRepPrimAPI_MakeCylinder(ir + th, wd), "RING_OUTER")
        inner = _check_op_shape(prim.BRepPrimAPI_MakeCylinder(ir, wd + 0.002), "RING_INNER")
        tr = gp_m.gp_Trsf()
        tr.SetTranslation(gp_m.gp_Vec(0.0, 0.0, -0.001))
        trsf_m = _mod("BRepBuilderAPI")
        inner_t = _check_op_shape(trsf_m.BRepBuilderAPI_Transform(inner, tr, True), "RING_XFORM")
        return _check_op_shape(algo_m.BRepAlgoAPI_Cut(outer, inner_t), "RING_CUT")
    return None


def occt_build_feature_tree(features, *, chord_tol=0.05):
    """Evaluate a parametric feature tree with OpenCASCADE and return ``(verts, faces, shape)`` or None."""
    info = probe_occt()
    if not info["available"]:
        return None
    if info["binding"] == "angelo_occt":
        lib = _load_native_occt()
        shape = None
        for feat in features:
            ftype, p = str(feat.get("type") or "").upper(), feat.get("params") or {}
            if ftype in {"PRIMITIVE_BOX", "PRIMITIVE_CYLINDER", "PRIMITIVE_RING_BAND"}:
                new_s = _native_prim(lib, ftype, p)
                if new_s is not None:
                    shape = new_s if shape is None else _native_call(lib, lib.angelo_occt_boolean, shape.handle, new_s.handle, 0)
            elif ftype in {"BOOLEAN_UNION", "BOOLEAN_DIFFERENCE", "BOOLEAN_INTERSECT"} and shape is not None:
                tool_s = _native_prim(lib, str(p.get("tool_type") or "PRIMITIVE_CYLINDER").upper(), p.get("tool_params") or p)
                if tool_s is not None:
                    op_id = 0 if ftype == "BOOLEAN_UNION" else (1 if ftype == "BOOLEAN_DIFFERENCE" else 2)
                    shape = _native_call(lib, lib.angelo_occt_boolean, shape.handle, tool_s.handle, op_id)
            elif ftype == "FILLET" and shape is not None:
                shape = _native_call(lib, lib.angelo_occt_fillet_all, shape.handle, _dim_m(p, "radius", "radius_mm", 0.0015))
            elif ftype == "CHAMFER" and shape is not None:
                shape = _native_call(lib, lib.angelo_occt_chamfer_all, shape.handle, _dim_m(p, "distance", "distance_mm", 0.001))
            elif ftype == "SHELL" and shape is not None:
                shape = _native_call(lib, lib.angelo_occt_shell, shape.handle,
                                     _dim_m(p, "thickness", "wall_thickness_mm", 0.0015), 1 if p.get("open_top", True) else 0)
        if shape is None:
            return None
        verts, faces = _native_tessellate(lib, shape, chord_tol=chord_tol)
        return verts, faces, shape
    prim = _mod("BRepPrimAPI")
    fillet_m = _mod("BRepFilletAPI")
    offset_m = _mod("BRepOffsetAPI")
    algo_m = _mod("BRepAlgoAPI")
    gp_m = _mod("gp")
    top_exp = _mod("TopExp")
    top_abs = _mod("TopAbs")
    topo_ds = _mod("TopoDS")
    top_tools = _mod("TopTools")
    bnd_m = _mod("Bnd")
    brepbnd = _mod("BRepBndLib")

    edge_fn = getattr(topo_ds.TopoDS, "Edge_s", None) or topo_ds.TopoDS.Edge
    face_fn = getattr(topo_ds.TopoDS, "Face_s", None) or topo_ds.TopoDS.Face
    bnd_add = getattr(brepbnd.BRepBndLib, "Add_s", None) or brepbnd.BRepBndLib.Add

    shape = None
    for feat in features:
        ftype = str(feat.get("type") or "").upper()
        p = feat.get("params") or {}
        if ftype in {"PRIMITIVE_BOX", "PRIMITIVE_CYLINDER", "PRIMITIVE_RING_BAND"}:
            new_s = _make_prim_shape(ftype, p, prim, algo_m, gp_m)
            if new_s is not None:
                shape = new_s if shape is None else _check_op_shape(algo_m.BRepAlgoAPI_Fuse(shape, new_s), "FUSE")
        elif ftype in {"BOOLEAN_UNION", "BOOLEAN_DIFFERENCE", "BOOLEAN_INTERSECT"} and shape is not None:
            tool_type = str(p.get("tool_type") or "PRIMITIVE_CYLINDER").upper()
            tool_s = _make_prim_shape(tool_type, p.get("tool_params") or p, prim, algo_m, gp_m)
            if tool_s is not None:
                if ftype == "BOOLEAN_UNION":
                    shape = _check_op_shape(algo_m.BRepAlgoAPI_Fuse(shape, tool_s), "BOOLEAN_UNION")
                elif ftype == "BOOLEAN_DIFFERENCE":
                    shape = _check_op_shape(algo_m.BRepAlgoAPI_Cut(shape, tool_s), "BOOLEAN_DIFFERENCE")
                else:
                    shape = _check_op_shape(algo_m.BRepAlgoAPI_Common(shape, tool_s), "BOOLEAN_INTERSECT")
        elif ftype == "FILLET" and shape is not None:
            rad = _dim_m(p, "radius", "radius_mm", 0.0015)
            mk = fillet_m.BRepFilletAPI_MakeFillet(shape)
            exp = top_exp.TopExp_Explorer(shape, top_abs.TopAbs_EDGE)
            while exp.More():
                mk.Add(rad, edge_fn(exp.Current()))
                exp.Next()
            mk.Build()
            shape = _check_op_shape(mk, "FILLET")
        elif ftype == "CHAMFER" and shape is not None:
            dist = _dim_m(p, "distance", "distance_mm", 0.001)
            mk = fillet_m.BRepFilletAPI_MakeChamfer(shape)
            exp = top_exp.TopExp_Explorer(shape, top_abs.TopAbs_EDGE)
            while exp.More():
                mk.Add(dist, edge_fn(exp.Current()))
                exp.Next()
            mk.Build()
            shape = _check_op_shape(mk, "CHAMFER")
        elif ftype == "SHELL" and shape is not None:
            thick = _dim_m(p, "thickness", "wall_thickness_mm", 0.0015)
            list_cls = getattr(top_tools, "TopTools_ListOfShape", None)
            if list_cls is None:
                col_m = _mod("collections")
                list_cls = getattr(col_m, "List_TopoDS_Shape", None) if col_m is not None else None
            if list_cls is None:
                raise RuntimeError("OpenCASCADE SHELL requires TopTools_ListOfShape")
            faces_rm = list_cls()
            if p.get("open_top", True):
                top_f, max_z = None, -1e9
                exp = top_exp.TopExp_Explorer(shape, top_abs.TopAbs_FACE)
                while exp.More():
                    f_sh = face_fn(exp.Current())
                    bb = bnd_m.Bnd_Box()
                    bnd_add(f_sh, bb)
                    z0, z1 = float(bb.CornerMin().Z()), float(bb.CornerMax().Z())
                    if (z0 + z1) * 0.5 > max_z:
                        max_z = (z0 + z1) * 0.5
                        top_f = f_sh
                    exp.Next()
                if top_f is not None:
                    faces_rm.Append(top_f)
            mk = offset_m.BRepOffsetAPI_MakeThickSolid()
            mk.MakeThickSolidByJoin(shape, faces_rm, -thick, 1e-4)
            shape = _check_op_shape(mk, "SHELL")

    if shape is None:
        return None
    verts, faces = occt_tessellate(shape, chord_tol=chord_tol)
    return verts, faces, shape


def occt_tessellate(shape, *, chord_tol=0.05):
    """Adaptive chordal triangulation of an OCCT ``TopoDS_Shape`` into ``(verts, faces)``."""
    if isinstance(shape, _NativeShape):
        return _native_tessellate(_load_native_occt(), shape, chord_tol=chord_tol)
    mesh_m = _mod("BRepMesh")
    top_exp = _mod("TopExp")
    top_abs = _mod("TopAbs")
    topo_ds = _mod("TopoDS")
    brep_m = _mod("BRep")
    toploc_m = _mod("TopLoc")

    lin_defl = max(1e-5, float(chord_tol) * 0.001)
    mesh_m.BRepMesh_IncrementalMesh(shape, lin_defl, False, 0.35, True)
    verts, faces = [], []
    weld_tol = 1e-5
    inv_tol = 1.0 / weld_tol
    weld_tol_sq = weld_tol * weld_tol
    grid = {}  # (gx, gy, gz) -> [vertex_idx, ...] for boundary-safe 27-cell seam welding.

    def _weld_vertex(x, y, z):
        gx, gy, gz = int(x * inv_tol), int(y * inv_tol), int(z * inv_tol)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    bucket = grid.get((gx + dx, gy + dy, gz + dz))
                    if not bucket:
                        continue
                    for idx in bucket:
                        vx, vy, vz = verts[idx]
                        if (x - vx) ** 2 + (y - vy) ** 2 + (z - vz) ** 2 <= weld_tol_sq:
                            return idx
        idx = len(verts)
        verts.append((x, y, z))
        grid.setdefault((gx, gy, gz), []).append(idx)
        return idx

    face_fn = getattr(topo_ds.TopoDS, "Face_s", None) or topo_ds.TopoDS.Face
    tri_fn = getattr(brep_m.BRep_Tool, "Triangulation_s", None) or brep_m.BRep_Tool.Triangulation
    exp = top_exp.TopExp_Explorer(shape, top_abs.TopAbs_FACE)
    while exp.More():
        face = face_fn(exp.Current())
        loc = toploc_m.TopLoc_Location()
        tri = tri_fn(face, loc)
        if tri is not None:
            is_id = loc.IsIdentity() if hasattr(loc, "IsIdentity") else False
            trsf = None if is_id else loc.Transformation()
            local_map = [0] * (tri.NbNodes() + 1)
            for i in range(1, tri.NbNodes() + 1):
                pt = tri.Node(i) if is_id else tri.Node(i).Transformed(trsf)
                local_map[i] = _weld_vertex(float(pt.X()), float(pt.Y()), float(pt.Z()))
            rev = (face.Orientation() == top_abs.TopAbs_REVERSED)
            for i in range(1, tri.NbTriangles() + 1):
                t = tri.Triangle(i)
                i1, i2, i3 = t.Get()
                a, b, c = local_map[i1], local_map[i2], local_map[i3]
                if a != b and b != c and c != a:
                    faces.append((a, c, b) if rev else (a, b, c))
        exp.Next()
    return verts, faces


def occt_read_step_or_iges(filepath, *, chord_tol=0.05):
    """Read a STEP or IGES file via OpenCASCADE when installed; returns ``(verts, faces)`` or None."""
    info = probe_occt()
    if not info["available"]:
        return None
    ext = str(filepath).lower()
    if info["binding"] == "angelo_occt":
        lib = _load_native_occt()
        fn = lib.angelo_occt_read_step if ext.endswith((".stp", ".step")) else (
            lib.angelo_occt_read_iges if ext.endswith((".igs", ".iges")) else None)
        if fn is None:
            return None
        try:
            shape = _native_call(lib, fn, str(filepath).encode("utf-8"))
        except RuntimeError:
            return None
        return _native_tessellate(lib, shape, chord_tol=chord_tol)
    if ext.endswith((".stp", ".step")):
        ctrl = _mod("STEPControl")
        reader = ctrl.STEPControl_Reader()
    elif ext.endswith((".igs", ".iges")):
        ctrl = _mod("IGESControl")
        reader = ctrl.IGESControl_Reader()
    else:
        return None
    if reader.ReadFile(str(filepath)) != 1:
        return None
    reader.TransferRoots()
    shape = reader.OneShape()
    return occt_tessellate(shape, chord_tol=chord_tol)


def occt_write_step(shape, filepath):
    if not available() or shape is None:
        return False
    if isinstance(shape, _NativeShape):
        err = ctypes.create_string_buffer(256)
        return bool(_load_native_occt().angelo_occt_write_step(shape.handle, str(filepath).encode("utf-8"), err, 256))
    ctrl = _mod("STEPControl")
    writer = ctrl.STEPControl_Writer()
    writer.Transfer(shape, ctrl.STEPControl_AsIs)
    return writer.Write(str(filepath)) == 1


def occt_write_iges(shape, filepath):
    if not available() or shape is None:
        return False
    if isinstance(shape, _NativeShape):
        err = ctypes.create_string_buffer(256)
        return bool(_load_native_occt().angelo_occt_write_iges(shape.handle, str(filepath).encode("utf-8"), err, 256))
    ctrl = _mod("IGESControl")
    writer = ctrl.IGESControl_Writer()
    writer.AddShape(shape)
    return bool(writer.Write(str(filepath)))
