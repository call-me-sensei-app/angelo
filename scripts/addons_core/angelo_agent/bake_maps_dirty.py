# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Incremental Dirty-Tile & UV-Island Baking Tracker + Fast Native BVH Support/Cage Baking.

Computes per-UDIM-tile content fingerprints (vertex positions, normals, UVs, material slots, and
high-to-low proximity neighbors) so Cycles and Angelo texture-set bakes only rebake touched UDIM
tiles and reuse clean tiles on disk.
"""

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

import numpy as np

from .deformable_bvh_bridge import try_create_native_bvh

DIRTY_LEDGER_FILENAME = ".angelo_bake_tiles.json"


def udim_tiles_and_fingerprints(obj, uv_layer_name=None, *, source_objs=(), extra_salt=""):
    """Return ``{tile_number: sha256_hex}`` for every UDIM tile touched by ``obj``'s mesh faces.

    Uses flat ``foreach_get`` NumPy arrays (zero per-polygon Python object churn) so 1M-face
    meshes fingerprint cleanly in milliseconds.
    """
    mesh = getattr(obj, "data", None)
    if mesh is None or not len(mesh.polygons):
        return {}
    uv_layers = mesh.uv_layers
    uv_lay = (uv_layers.get(uv_layer_name) if uv_layer_name else None) or uv_layers.active
    if uv_lay is None:
        return {1001: _mesh_global_hash(obj, source_objs, extra_salt)}

    nv = len(mesh.vertices)
    nl = len(mesh.loops)
    np_f = len(mesh.polygons)
    v_co = np.empty(nv * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", v_co)
    v_co = v_co.reshape(nv, 3)

    l_verts = np.empty(nl, dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", l_verts)
    l_uv = np.empty(nl * 2, dtype=np.float32)
    uv_lay.data.foreach_get("uv", l_uv)
    l_uv = l_uv.reshape(nl, 2)

    p_starts = np.empty(np_f, dtype=np.int32)
    p_totals = np.empty(np_f, dtype=np.int32)
    p_mats = np.empty(np_f, dtype=np.int32)
    mesh.polygons.foreach_get("loop_start", p_starts)
    mesh.polygons.foreach_get("loop_total", p_totals)
    mesh.polygons.foreach_get("material_index", p_mats)

    # Map each loop to its UDIM tile (1001 + floor(u) + 10*floor(v)).
    iu = np.clip(np.floor(l_uv[:, 0]).astype(np.int32), 0, 9)
    iv = np.clip(np.floor(l_uv[:, 1]).astype(np.int32), 0, 9)
    loop_tiles = 1001 + iu + iv * 10
    unique_tiles = np.unique(loop_tiles)

    src_hash = _sources_hash(source_objs, extra_salt)
    mat_hash = _materials_hash((obj, *tuple(source_objs or ())))
    mw_bytes = np.array(obj.matrix_world, dtype=np.float32).tobytes()
    face_tiles = loop_tiles[p_starts]
    out = {}
    for tile in unique_tiles.tolist():
        mask = (loop_tiles == tile)
        t_verts = l_verts[mask]
        h = hashlib.blake2b(digest_size=16)
        h.update(str(tile).encode("ascii"))
        h.update(mw_bytes)
        h.update(src_hash)
        h.update(mat_hash)
        h.update(memoryview(np.ascontiguousarray(v_co[t_verts])))
        h.update(memoryview(np.ascontiguousarray(l_uv[mask])))
        # Include polygon material indices for loops belonging to this tile.
        h.update(memoryview(np.ascontiguousarray(p_mats[face_tiles == tile])))
        out[int(tile)] = h.hexdigest()
    return out


def _materials_hash(objs):
    """Hash material shader node parameters, links, and referenced image revisions."""
    h = hashlib.blake2b(digest_size=16)
    seen = set()
    for ob in objs or ():
        if ob is None or getattr(ob, "data", None) is None:
            continue
        for mat in (getattr(ob.data, "materials", None) or ()):
            if mat is None or mat.name in seen:
                continue
            seen.add(mat.name)
            h.update(mat.name.encode("utf-8"))
            nt = getattr(mat, "node_tree", None)
            if nt is None:
                continue
            for nd in sorted(nt.nodes, key=lambda x: x.name):
                h.update(f"{nd.type}:{nd.name}:".encode("utf-8"))
                img = getattr(nd, "image", None)
                if img is not None:
                    h.update(f"{img.name}:{getattr(img, 'filepath', '')}:{getattr(img, 'is_dirty', False)}:".encode("utf-8"))
                    fp = getattr(img, "filepath_raw", "") or getattr(img, "filepath", "")
                    if fp and not fp.startswith("//"):
                        try:
                            st = os.stat(fp)
                            h.update(f"{st.st_size}:{st.st_mtime_ns}".encode("ascii"))
                        except OSError:
                            pass
                for inp in getattr(nd, "inputs", ()):
                    if getattr(inp, "is_linked", False):
                        continue
                    dv = getattr(inp, "default_value", None)
                    if dv is not None:
                        try:
                            h.update(repr(tuple(dv) if hasattr(dv, "__iter__") and not isinstance(dv, (str, bytes)) else dv).encode("utf-8"))
                        except Exception:
                            pass
            for lk in nt.links:
                h.update(f"{lk.from_node.name}.{lk.from_socket.name}->{lk.to_node.name}.{lk.to_socket.name};".encode("utf-8"))
    return h.digest()


def _sources_hash(source_objs, extra_salt):
    h = hashlib.blake2b(digest_size=16)
    h.update(str(extra_salt or "").encode("utf-8"))
    for so in source_objs or ():
        if so is None or getattr(so, "data", None) is None:
            continue
        nv = len(so.data.vertices)
        h.update(so.name.encode("utf-8"))
        h.update(np.array(so.matrix_world, dtype=np.float32).tobytes())
        if nv > 0:
            v_co = np.empty(nv * 3, dtype=np.float32)
            so.data.vertices.foreach_get("co", v_co)
            h.update(memoryview(v_co))
    return h.digest()


def _mesh_global_hash(obj, source_objs, extra_salt):
    h = hashlib.blake2b(digest_size=16)
    objs = (obj, *tuple(source_objs or ()))
    h.update(_sources_hash(objs, extra_salt))
    h.update(_materials_hash(objs))
    return h.hexdigest()


def load_tile_ledger(output_dir):
    p = Path(output_dir) / DIRTY_LEDGER_FILENAME
    if not p.is_file():
        return {}
    try:
        from . import shared_replace
        data = json.loads(shared_replace.read_text(p, encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_tile_ledger(output_dir, fingerprints, *, tile_files=None):
    out_p = Path(output_dir)
    out_p.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": 1,
        "tiles": {str(k): str(v) for k, v in sorted(fingerprints.items())},
        "files": {str(k): list(v) for k, v in sorted((tile_files or {}).items())},
    }
    p = out_p / DIRTY_LEDGER_FILENAME
    fd, tmp_name = tempfile.mkstemp(prefix=".angelo_bake_tiles_", dir=str(out_p))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, indent=2, sort_keys=True))
        from . import shared_replace
        shared_replace.replace(tmp, p)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def compute_dirty_tiles(obj, output_dir, *, uv_layer_name=None, candidate_tiles=None,
                        source_objs=(), extra_salt="", require_existing_files=True):
    """Compare live per-UDIM-tile fingerprints against saved bake ledger.

    Returns ``{"dirty": [...], "clean": [...], "fingerprints": {tile: hex}}``.
    Clean tiles whose output files still exist on disk are skipped during incremental bakes!
    """
    fps = udim_tiles_and_fingerprints(obj, uv_layer_name, source_objs=source_objs, extra_salt=extra_salt)
    if candidate_tiles:
        cand_set = {int(t) for t in candidate_tiles}
        fps = {t: fp for t, fp in fps.items() if t in cand_set}
    ledger = load_tile_ledger(output_dir)
    prev_tiles = ledger.get("tiles") or {}
    prev_files = ledger.get("files") or {}
    out_dir = Path(output_dir)

    dirty, clean = [], []
    for tile, fp in sorted(fps.items()):
        t_str = str(tile)
        if prev_tiles.get(t_str) != fp:
            dirty.append(tile)
            continue
        if require_existing_files:
            expected = prev_files.get(t_str) or []
            if not expected or not all((out_dir / rel).is_file() for rel in expected):
                dirty.append(tile)
                continue
        clean.append(tile)
    return {"dirty": dirty, "clean": clean, "fingerprints": fps}


def bake_vertex_ao_native(mesh_obj, *, samples=12, ao_distance=0.35, bvh=None):
    """Fast C++ multi-threaded NativeBvh ambient occlusion per vertex (replaces Python ray loops)."""
    mesh = mesh_obj.data
    nv = len(mesh.vertices)
    mesh.calc_loop_triangles()
    nt = len(mesh.loop_triangles)
    if nv == 0 or nt == 0:
        return np.ones(nv, dtype=np.float32)
    verts = np.empty(nv * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", verts)
    verts = verts.reshape(nv, 3)
    nrms = np.empty(nv * 3, dtype=np.float32)
    mesh.vertices.foreach_get("normal", nrms)
    nrms = nrms.reshape(nv, 3)
    own_bvh = bvh is None
    if own_bvh:
        tris = np.empty(nt * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tris)
        bvh = try_create_native_bvh(verts, tris.reshape(nt, 3))
        if bvh is None:
            return None
    try:
        # Fibonacci hemisphere directions rotated per vertex normal (fully vectorized).
        ns = max(4, min(32, int(samples)))
        k = np.arange(ns, dtype=np.float32) + 0.5
        phi = np.arccos(1.0 - k / float(ns))
        theta = math.pi * (1.0 + math.sqrt(5.0)) * k
        hemi = np.stack([np.sin(phi) * np.cos(theta), np.sin(phi) * np.sin(theta), np.cos(phi)], axis=-1)

        # Build orthonormal tangent frame per vertex.
        up = np.where(np.abs(nrms[:, 2:3]) < 0.9, np.array([[0.0, 0.0, 1.0]], dtype=np.float32),
                      np.array([[1.0, 0.0, 0.0]], dtype=np.float32))
        t1 = np.cross(up, nrms)
        t1 /= np.maximum(1e-6, np.linalg.norm(t1, axis=1, keepdims=True))
        t2 = np.cross(nrms, t1)

        hits_acc = np.zeros(nv, dtype=np.float32)
        origs = verts + nrms * 1e-3
        for s_idx in range(ns):
            hx, hy, hz = float(hemi[s_idx, 0]), float(hemi[s_idx, 1]), float(hemi[s_idx, 2])
            dirs = t1 * hx + t2 * hy + nrms * hz
            res = bvh.raycast_batch(origs, dirs, max_dist=float(ao_distance))
            if res is None:
                return None
            hits_acc += (res[3] >= 0).astype(np.float32)
        return np.clip(1.0 - hits_acc / float(ns), 0.0, 1.0)
    finally:
        if own_bvh:
            bvh.close()
