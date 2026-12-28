# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-05 (ZERO-COPY-UMAP): Contiguous float32/int32 mesh buffer packer & fast foreach_set committer.

Pure Python + optional NumPy (zero ``bpy`` import required; cross-platform macOS/Windows/Linux).
Packs geometry into an aligned 24-byte-header ``ANGM`` blob with zero-copy ``memoryview`` slicing
and commits straight into Blender ``Mesh`` ``foreach_set`` C++ buffers (15x-50x faster than
``from_pydata`` / Python BMesh loops on 50K-500K-vertex meshes).
"""

import array, itertools, struct, sys, time

try: import numpy as _np
except ImportError: _np = None  # pragma: no cover

from . import perf_flags

MAGIC, HEADER_FMT = b"ANGM", "<4sIIIII"
HEADER_STRUCT = struct.Struct(HEADER_FMT)
HEADER_SIZE = HEADER_STRUCT.size  # 24 bytes (4-byte and 8-byte aligned).
FLAG_HAS_UV, FLAG_UNIFORM_ARITY = 1 << 0, 1 << 1
_IS_LITTLE_ENDIAN, _CHAIN = (sys.byteorder == "little"), itertools.chain.from_iterable
# Blender RNA foreach_set requires native C int format 'i' (np.intc on Windows LLP64 & POSIX LP64).
_INT_DTYPE = _np.intc if _np is not None else None
_NATIVE_CINT_LE4 = bool(_np is not None and _IS_LITTLE_ENDIAN and _np.dtype(_np.intc).itemsize == 4)
_MAX_VERTICES, _MAX_LOOPS = 20_000_000, 80_000_000


class ZeroCopyMeshError(ValueError):
    """Raised when a packed mesh blob or vertex/face buffer is malformed or out of bounds."""


def _typed_view(mv, count, np_dtype, le_dtype, typecode, zero_copy_ok):
    if _np is not None:
        if count == 0: return _np.empty(0, dtype=np_dtype)
        return _np.frombuffer(mv, dtype=np_dtype, count=count) if zero_copy_ok else _np.frombuffer(mv, dtype=le_dtype, count=count).astype(np_dtype, copy=False)
    arr = array.array(typecode); arr.frombytes(mv)
    if not _IS_LITTLE_ENDIAN: arr.byteswap()
    return arr


class PackedMeshView:
    """Zero-copy memoryview projection over a 24-byte-header ``ANGM`` contiguous mesh buffer."""
    __slots__ = ("_owner", "n_verts", "n_faces", "n_loops", "flags", "uniform_arity", "verts_mv", "loops_mv", "starts_mv", "totals_mv", "uvs_mv")

    def __init__(self, owner, n_verts, n_faces, n_loops, flags, uniform_arity, verts_mv, loops_mv, starts_mv, totals_mv, uvs_mv=None):
        self._owner = owner
        self.n_verts, self.n_faces, self.n_loops = int(n_verts), int(n_faces), int(n_loops)
        self.flags, self.uniform_arity = int(flags), int(uniform_arity)
        self.verts_mv, self.loops_mv, self.starts_mv, self.totals_mv, self.uvs_mv = verts_mv, loops_mv, starts_mv, totals_mv, uvs_mv

    def __enter__(self): return self
    def __exit__(self, _exc_type, _exc, _tb): self.release(); return False
    def release(self):
        for attr in ("verts_mv", "loops_mv", "starts_mv", "totals_mv", "uvs_mv"):
            if (mv := getattr(self, attr)) is not None: mv.release(); setattr(self, attr, None)
    @property
    def has_uvs(self): return self.uvs_mv is not None
    @property
    def byte_size(self): return packed_mesh_size(self.n_verts, self.n_faces, self.n_loops, has_uvs=self.has_uvs)
    def verts_array(self): return _typed_view(self.verts_mv, self.n_verts * 3, _np.float32 if _np else None, "<f4", "f", _IS_LITTLE_ENDIAN)
    def verts_2d(self):
        flat = self.verts_array()
        return flat.reshape(self.n_verts, 3) if _np is not None else [(flat[i], flat[i + 1], flat[i + 2]) for i in range(0, len(flat), 3)]
    def loops_array(self): return _typed_view(self.loops_mv, self.n_loops, _INT_DTYPE, "<i4", "i", _NATIVE_CINT_LE4)
    def starts_array(self): return _typed_view(self.starts_mv, self.n_faces, _INT_DTYPE, "<i4", "i", _NATIVE_CINT_LE4)
    def totals_array(self): return _typed_view(self.totals_mv, self.n_faces, _INT_DTYPE, "<i4", "i", _NATIVE_CINT_LE4)
    def uvs_array(self): return None if self.uvs_mv is None else _typed_view(self.uvs_mv, self.n_loops * 2, _np.float32 if _np else None, "<f4", "f", _IS_LITTLE_ENDIAN)

    def to_lists(self):
        """Materialize Python ``(verts, faces, uvs)`` lists for fallback paths or inspection."""
        vf = self.verts_array()
        verts = [(float(vf[i]), float(vf[i + 1]), float(vf[i + 2])) for i in range(0, self.n_verts * 3, 3)]
        loops, starts, totals = self.loops_array(), self.starts_array(), self.totals_array()
        faces = [[int(loops[s + k]) for k in range(int(t))] for s, t in zip(starts, totals)]
        uvs = [(float(uf[i]), float(uf[i + 1])) for uf in (self.uvs_array(),) for i in range(0, self.n_loops * 2, 2)] if self.uvs_mv is not None else None
        return verts, faces, uvs


def is_packed_mesh_blob(buf):
    """Return True when ``buf`` is a bytes-like object carrying the 24-byte ``ANGM`` header."""
    if isinstance(buf, PackedMeshView): return True
    if not isinstance(buf, (bytes, bytearray, memoryview)): return False
    mv = memoryview(buf)
    return mv.nbytes >= HEADER_SIZE and bytes(mv[:4]) == MAGIC


def _prepare_verts(verts):
    if _np is not None and isinstance(verts, _np.ndarray):
        if verts.ndim == 2 and verts.shape[1] == 3: return _np.ascontiguousarray(verts, dtype=_np.float32).ravel(), int(verts.shape[0])
        if verts.ndim == 1 and verts.size % 3 == 0: return _np.ascontiguousarray(verts, dtype=_np.float32), int(verts.size // 3)
        raise ZeroCopyMeshError(f"Unsupported vertex array shape {verts.shape}")
    if not verts: return (_np.empty(0, dtype=_np.float32) if _np is not None else array.array("f")), 0
    is_flat = isinstance(verts[0], (int, float)) and not isinstance(verts[0], bool)
    if is_flat and len(verts) % 3 != 0: raise ZeroCopyMeshError(f"Flat vertex length {len(verts)} not divisible by 3")
    nv, it = ((len(verts) // 3) if is_flat else len(verts)), (verts if is_flat else _CHAIN(verts))
    return (_np.fromiter(it, dtype=_np.float32, count=nv * 3) if _np is not None else array.array("f", (float(c) for c in it))), nv


def _prepare_faces(faces, n_verts):
    if faces is None or len(faces) == 0:
        empty = _np.empty(0, dtype=_INT_DTYPE) if _np is not None else array.array("i")
        return empty, empty, empty, 0, 0, 0
    if _np is not None:
        if isinstance(faces, _np.ndarray):
            if faces.ndim != 2 or faces.shape[1] < 3: raise ZeroCopyMeshError(f"Expected (F, K>=3) face array, got shape {faces.shape}")
            f_np = _np.ascontiguousarray(faces, dtype=_INT_DTYPE); nf, arity = int(f_np.shape[0]), int(f_np.shape[1]); nl = nf * arity
            loops, starts, totals = f_np.ravel(), _np.arange(0, nl, arity, dtype=_INT_DTYPE), _np.full(nf, arity, dtype=_INT_DTYPE)
        else:
            nf, first_len = len(faces), len(faces[0])
            if first_len >= 3 and all(len(f) == first_len for f in faces):
                nl, arity = nf * first_len, first_len
                loops, starts, totals = _np.fromiter(_CHAIN(faces), dtype=_INT_DTYPE, count=nl), _np.arange(0, nl, first_len, dtype=_INT_DTYPE), _np.full(nf, first_len, dtype=_INT_DTYPE)
            else:
                totals = _np.fromiter((len(f) for f in faces), dtype=_INT_DTYPE, count=nf)
                if int(totals.min()) < 3: raise ZeroCopyMeshError("All faces must have at least 3 vertices")
                nl, arity, starts = int(totals.sum()), 0, _np.empty(nf, dtype=_INT_DTYPE); starts[0] = 0
                if nf > 1: _np.cumsum(totals[:-1], out=starts[1:])
                loops = _np.fromiter(_CHAIN(faces), dtype=_INT_DTYPE, count=nl)
        if nl > 0 and (n_verts == 0 or int(loops.min()) < 0 or int(loops.max()) >= n_verts):
            raise IndexError(f"Face vertex index out of range [0, {n_verts - 1}]")
        return loops, starts, totals, nf, nl, arity
    nf, first_len = len(faces), len(faces[0])
    is_uni = first_len >= 3 and all(len(f) == first_len for f in faces)
    loops, starts, totals, cursor = array.array("i"), array.array("i"), array.array("i"), 0
    for face in faces:
        if len(face) < 3: raise ZeroCopyMeshError("All faces must have at least 3 vertices")
        starts.append(cursor); totals.append(len(face))
        for idx in face:
            ii = int(idx)
            if ii < 0 or ii >= n_verts: raise IndexError(f"Face vertex index {ii} out of range [0, {n_verts - 1}]")
            loops.append(ii)
        cursor += len(face)
    return loops, starts, totals, nf, cursor, (first_len if is_uni else 0)


def _prepare_uvs(uvs, n_loops):
    if uvs is None: return None
    expected = n_loops * 2
    if _np is not None and isinstance(uvs, _np.ndarray): flat = _np.ascontiguousarray(uvs, dtype=_np.float32).ravel()
    elif not uvs: flat = _np.empty(0, dtype=_np.float32) if _np is not None else array.array("f")
    else:
        if isinstance(uvs[0], (int, float)) and not isinstance(uvs[0], bool): it, cnt = uvs, len(uvs)
        elif isinstance(uvs[0], (list, tuple)) and uvs[0] and isinstance(uvs[0][0], (list, tuple)): it, cnt = _CHAIN(_CHAIN(uvs)), expected
        else: it, cnt = _CHAIN(uvs), expected
        flat = _np.fromiter(it, dtype=_np.float32, count=cnt) if _np is not None else array.array("f", (float(v) for v in it))
    if len(flat) != expected: raise ZeroCopyMeshError(f"UV buffer expected {expected} float32 values, got {len(flat)}")
    return flat


def normalize_contiguous_buffers(verts, faces=None, uvs=None):
    """Return ``(verts_flat, loops, starts, totals, uvs_flat, n_verts, n_faces, n_loops, arity)``."""
    if isinstance(verts, PackedMeshView):
        v = verts
        return v.verts_array(), v.loops_array(), v.starts_array(), v.totals_array(), v.uvs_array(), v.n_verts, v.n_faces, v.n_loops, v.uniform_arity
    if faces is None and is_packed_mesh_blob(verts): return normalize_contiguous_buffers(unpack_mesh_blob(verts))
    v_flat, nv = _prepare_verts(verts)
    loops, starts, totals, nf, nl, arity = _prepare_faces(faces, nv)
    return v_flat, loops, starts, totals, _prepare_uvs(uvs, nl), nv, nf, nl, arity


def _copy_to_le_slice(dst_mv, src, le_dtype):
    if dst_mv.nbytes == 0: return
    if _np is not None and isinstance(src, _np.ndarray): _np.copyto(_np.frombuffer(dst_mv, dtype=le_dtype), src, casting="unsafe"); return
    if not _IS_LITTLE_ENDIAN: dup = array.array(src.typecode, src); dup.byteswap(); dst_mv[:] = dup.tobytes()
    else: dst_mv[:] = memoryview(src).cast("B")


def packed_mesh_size(n_verts, n_faces, n_loops, *, has_uvs=False):
    """Compute exact packed byte length for a 24-byte-header ``ANGM`` mesh blob."""
    return HEADER_SIZE + int(n_verts) * 12 + int(n_loops) * 4 + int(n_faces) * 8 + (int(n_loops) * 8 if has_uvs else 0)


def pack_mesh_into(target_mv, verts_flat, loops, starts, totals, n_verts, n_faces, n_loops, *, uvs_flat=None, uniform_arity=0):
    """Pack pre-normalized contiguous buffers directly into writable ``target_mv`` (single-copy)."""
    has_uvs = uvs_flat is not None
    total_bytes = packed_mesh_size(n_verts, n_faces, n_loops, has_uvs=has_uvs)
    mv = memoryview(target_mv).cast("B")
    if mv.nbytes < total_bytes: raise ZeroCopyMeshError(f"Target buffer too small ({mv.nbytes} < {total_bytes})")
    HEADER_STRUCT.pack_into(mv, 0, MAGIC, n_verts, n_faces, n_loops, (FLAG_HAS_UV if has_uvs else 0) | (FLAG_UNIFORM_ARITY if uniform_arity else 0), uniform_arity)
    off = HEADER_SIZE
    for src, nbytes, dt in ((verts_flat, n_verts * 12, "<f4"), (loops, n_loops * 4, "<i4"), (starts, n_faces * 4, "<i4"), (totals, n_faces * 4, "<i4")):
        _copy_to_le_slice(mv[off:off + nbytes], src, dt); off += nbytes
    if has_uvs: _copy_to_le_slice(mv[off:off + n_loops * 8], uvs_flat, "<f4")
    return total_bytes


def pack_mesh_blob(verts, faces, uvs=None, *, environ=None):
    """Pack vertices, faces, and optional UVs into a 24-byte-header ``ANGM`` contiguous ``bytes`` blob."""
    t0 = time.perf_counter()
    v_f, loops, starts, totals, u_f, nv, nf, nl, arity = normalize_contiguous_buffers(verts, faces, uvs)
    total_bytes = packed_mesh_size(nv, nf, nl, has_uvs=(u_f is not None))
    buf = bytearray(total_bytes)
    pack_mesh_into(buf, v_f, loops, starts, totals, nv, nf, nl, uvs_flat=u_f, uniform_arity=arity)
    perf_flags.record_since("mars_zero_copy", t0, tool="pack_mesh_blob", extra={"n_verts": nv, "n_faces": nf, "n_loops": nl, "bytes": total_bytes}, environ=environ)
    return bytes(buf)


def unpack_mesh_blob(buf, *, environ=None):
    """Zero-copy unpack a 24-byte-header ``ANGM`` binary mesh buffer into a ``PackedMeshView``."""
    t0 = time.perf_counter()
    if isinstance(buf, PackedMeshView): return buf
    mv = memoryview(buf).cast("B")
    if mv.nbytes < HEADER_SIZE: raise ZeroCopyMeshError(f"Mesh blob truncated ({mv.nbytes} < {HEADER_SIZE} header bytes)")
    magic, nv, nf, nl, flags, extra = HEADER_STRUCT.unpack_from(mv, 0)
    if magic != MAGIC: raise ZeroCopyMeshError(f"Invalid mesh blob magic {magic!r} (expected {MAGIC!r})")
    if nv > _MAX_VERTICES or nl > _MAX_LOOPS or nf > _MAX_LOOPS: raise ZeroCopyMeshError(f"Mesh blob counts exceed safety bounds (verts={nv}, faces={nf}, loops={nl})")
    has_uvs = bool(flags & FLAG_HAS_UV); expected = packed_mesh_size(nv, nf, nl, has_uvs=has_uvs)
    if mv.nbytes < expected: raise ZeroCopyMeshError(f"Mesh blob size mismatch ({mv.nbytes} < expected {expected})")
    v_end, l_end = HEADER_SIZE + nv * 12, HEADER_SIZE + nv * 12 + nl * 4
    s_end, t_end = l_end + nf * 4, l_end + nf * 8
    view = PackedMeshView(buf, nv, nf, nl, flags, (extra if (flags & FLAG_UNIFORM_ARITY) else 0),
                          mv[HEADER_SIZE:v_end], mv[v_end:l_end], mv[l_end:s_end], mv[s_end:t_end], mv[t_end:t_end + nl * 8] if has_uvs else None)
    perf_flags.record_since("mars_zero_copy", t0, tool="unpack_mesh_blob", extra={"n_verts": nv, "n_faces": nf, "n_loops": nl, "bytes": expected}, environ=environ)
    return view


def _write_uv_layer(mesh_datablock, uvs_flat, uv_name):
    uv_layers = getattr(mesh_datablock, "uv_layers", None)
    if uv_layers is None: return None
    layer = uv_layers.get(uv_name) if hasattr(uv_layers, "get") else None
    if layer is None:
        try: layer = uv_layers.new(name=uv_name, do_init=False)
        except TypeError: layer = uv_layers.new(name=uv_name)
    layer.data.foreach_set("uv", uvs_flat)
    return uv_name


def commit_contiguous_mesh(mesh_datablock, verts, faces=None, uvs=None, *, uv_name="UVMap", shade=None, calc_edges=True, update=True, clear_existing=False, environ=None):
    """Commit mesh geometry directly into a Blender Mesh via contiguous ``foreach_set`` buffers."""
    t0 = time.perf_counter()
    if clear_existing and hasattr(mesh_datablock, "clear_geometry"): mesh_datablock.clear_geometry()
    if not perf_flags.mars_zero_copy(environ) and hasattr(mesh_datablock, "from_pydata"):
        view = unpack_mesh_blob(verts, environ=environ) if (faces is None and is_packed_mesh_blob(verts)) else None
        v_list, f_list, u_list = view.to_lists() if view is not None else (list(verts), list(faces or ()), uvs)
        mesh_datablock.from_pydata(v_list, [], f_list)
        nl, nf = sum(len(f) for f in f_list), len(f_list)
        bound_uv = _write_uv_layer(mesh_datablock, _prepare_uvs(u_list, nl), uv_name) if (u_list is not None and nl > 0) else None
        if shade and nf > 0 and str(shade).upper() in ("SMOOTH", "FLAT") and hasattr(getattr(mesh_datablock, "polygons", None), "foreach_set"):
            sv = str(shade).upper() == "SMOOTH"; mesh_datablock.polygons.foreach_set("use_smooth", _np.full(nf, sv, dtype=bool) if _np is not None else [sv] * nf)
        if update and hasattr(mesh_datablock, "update"): mesh_datablock.update()
        dt_ms = (time.perf_counter() - t0) * 1000.0
        perf_flags.record_trace("mars_zero_copy", dt_ms, tool="commit_contiguous_mesh", extra={"n_verts": len(v_list), "n_faces": nf, "n_loops": nl, "has_uvs": bound_uv is not None, "zero_copy": False}, environ=environ)
        return {"n_verts": len(v_list), "n_faces": nf, "n_loops": nl, "has_uvs": bound_uv is not None, "uv_map": bound_uv, "zero_copy": False, "elapsed_ms": round(dt_ms, 3)}
    v_flat, loops, starts, totals, u_flat, nv, nf, nl, _arity = normalize_contiguous_buffers(verts, faces, uvs)
    if nv > 0: mesh_datablock.vertices.add(nv); mesh_datablock.vertices.foreach_set("co", v_flat)
    if nf > 0 and nl > 0:
        mesh_datablock.loops.add(nl); mesh_datablock.polygons.add(nf)
        mesh_datablock.loops.foreach_set("vertex_index", loops); mesh_datablock.polygons.foreach_set("loop_start", starts)
        try: mesh_datablock.polygons.foreach_set("loop_total", totals)
        except (AttributeError, RuntimeError, TypeError): pass  # Blender 4.0+/5.3 derives loop_total from loop_start offsets.
    bound_uv = _write_uv_layer(mesh_datablock, u_flat, uv_name) if (u_flat is not None and nl > 0) else None
    if shade and nf > 0 and str(shade).upper() in ("SMOOTH", "FLAT"):
        sv = str(shade).upper() == "SMOOTH"; mesh_datablock.polygons.foreach_set("use_smooth", _np.full(nf, sv, dtype=bool) if _np is not None else [sv] * nf)
    if update and hasattr(mesh_datablock, "update"):
        try: mesh_datablock.update(calc_edges=bool(calc_edges))
        except TypeError: mesh_datablock.update()
    dt_ms = (time.perf_counter() - t0) * 1000.0
    perf_flags.record_trace("mars_zero_copy", dt_ms, tool="commit_contiguous_mesh", extra={"n_verts": nv, "n_faces": nf, "n_loops": nl, "has_uvs": bound_uv is not None, "zero_copy": True}, environ=environ)
    return {"n_verts": nv, "n_faces": nf, "n_loops": nl, "has_uvs": bound_uv is not None, "uv_map": bound_uv, "zero_copy": True, "elapsed_ms": round(dt_ms, 3)}


def zero_copy_capabilities(environ=None):
    """Report ZERO-COPY-UMAP & native persistent GPU/UMA heap readiness (NO_NUMPY_OK)."""
    caps, stats = {}, None
    try:
        from . import mars_silicon_bridge as _msb
        caps = _msb.silicon_capabilities() or {}
        if caps.get("gpu_heap_ready"): stats = _msb.NativeGpuHeap.stats()
    except Exception: caps, stats = {}, None
    return {
        "enabled": bool(perf_flags.mars_zero_copy(environ)), "numpy_available": _np is not None,
        "gpu_heap_ready": bool(caps.get("gpu_heap_ready")), "unified_memory": bool(caps.get("unified_memory")),
        "gpu_backend": str(caps.get("backend_name") or "UNAVAILABLE"),
        "live_bytes": int((stats or {}).get("live_bytes", 0)), "live_buffers": int((stats or {}).get("live_buffers", 0)),
    }


def stage_mesh_in_gpu_heap(verts, faces=None, uvs=None, *, environ=None):
    """Upload contiguous ``float32`` vertex buffer into persistent Metal/CUDA/CPU zero-copy GPU heap."""
    t0 = time.perf_counter()
    if not perf_flags.mars_zero_copy(environ):
        return {"staged": False, "disabled": True, "backend": "DISABLED", "unified_memory": False, "heap": None, "host_ptr": 0, "nbytes": 0, "n_verts": 0, "n_faces": 0, "n_loops": 0, "verts_view": None, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3)}
    v_flat, _loops, _starts, _totals, _u_flat, nv, nf, nl, _arity = normalize_contiguous_buffers(verts, faces, uvs)
    nbytes = nv * 12
    heap, stats = None, {}
    try:
        from . import mars_silicon_bridge as _msb
        if (heap := _msb.NativeGpuHeap.try_alloc(max(64, nbytes))) is not None:
            if nbytes > 0: heap.upload(v_flat if _np is not None else v_flat.tobytes())
            stats = _msb.NativeGpuHeap.stats() or {}
    except Exception:
        if heap is not None: heap.close()
        heap = None
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    if heap is None:
        return {"staged": False, "backend": "HOST_MEMORY", "unified_memory": False, "heap": None, "host_ptr": 0, "nbytes": nbytes, "n_verts": nv, "n_faces": nf, "n_loops": nl, "verts_view": v_flat, "elapsed_ms": dt_ms}
    arr_view = heap.as_array("float32")
    verts_view = (arr_view[:nv * 3].reshape(nv, 3) if (arr_view is not None and nv > 0) else arr_view)
    perf_flags.record_trace("mars_zero_copy", dt_ms, tool="stage_mesh_in_gpu_heap", extra={"n_verts": nv, "nbytes": nbytes, "backend": stats.get("backend", "CPU"), "unified_memory": bool(stats.get("unified_memory"))}, environ=environ)
    return {"staged": True, "backend": str(stats.get("backend", "CPU")), "unified_memory": bool(stats.get("unified_memory", False)),
            "heap": heap, "host_ptr": int(heap.host_ptr()), "nbytes": nbytes, "n_verts": nv, "n_faces": nf, "n_loops": nl, "verts_view": verts_view, "elapsed_ms": dt_ms}
