# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Semantic Local & Studio Asset Search Engine (v3.2.0).

Thread-safe SQLite FTS5 + cached float32/float16 dense text & visual embedding index
(``semantic_assets.sqlite``) for local and team ``.blend``, USD, glTF, MaterialX, VRM, CAD, 3DGS,
and rig libraries:
- 128-D semantic text embeddings (256 B/asset) with 3D/PBR/rig/architecture ontology
- 64-D pure-NumPy visual thumbnail embeddings (128 B/asset) with bounded PNG decoding
- Hybrid FTS5 BM25 + cached BLAS ``mat @ q`` cosine Reciprocal Rank Fusion (< 2 ms on 10K+ assets)
"""

import hashlib
import os
from pathlib import Path
import re
import sqlite3
import struct
import threading
import zlib

import numpy as np

from . import storage

SEMANTIC_INDEX_DB = "semantic_assets.sqlite"
TEXT_DIM = 128
VISUAL_DIM = 64
_MAX_PNG_FILE_BYTES = 8 * 1024 * 1024
_MAX_PNG_DIM = 1024

INDEXABLE_EXTS = {
    ".blend": "blend",
    ".usd": "usd", ".usda": "usd", ".usdc": "usd", ".usdz": "usd",
    ".glb": "model", ".gltf": "model", ".fbx": "model", ".obj": "model",
    ".vrm": "rig", ".mtlx": "material",
    ".step": "cad", ".stp": "cad", ".iges": "cad", ".igs": "cad", ".3dm": "cad",
    ".ply": "splat", ".spz": "splat",
}

_CONCEPT_SYNONYMS = {
    "metal": ("iron", "steel", "brass", "copper", "chrome", "aluminum", "gold", "silver", "platinum", "metallic", "alloy"),
    "rust": ("rusty", "corroded", "weathered", "oxidized", "patina", "aged", "worn", "grunge", "metal"),
    "wood": ("oak", "pine", "walnut", "timber", "plank", "lumber", "bark", "mahogany", "plywood"),
    "stone": ("rock", "granite", "marble", "concrete", "brick", "slate", "cobble", "plaster", "masonry"),
    "fabric": ("cloth", "velvet", "linen", "denim", "silk", "leather", "wool", "cotton", "textile", "garment"),
    "glass": ("crystal", "transparent", "transmissive", "window", "ice", "water", "gem", "diamond", "emerald", "ruby"),
    "rig": ("armature", "skeleton", "biped", "humanoid", "character", "avatar", "vrm", "vtuber", "face", "metarig"),
    "foliage": ("tree", "plant", "leaf", "leaves", "grass", "bush", "forest", "flower", "nature", "vegetation", "ivy"),
    "arch": ("building", "wall", "door", "window", "stair", "roof", "interior", "room", "furniture", "chair", "table"),
    "vehicle": ("car", "truck", "bike", "aircraft", "spaceship", "mech", "wheel", "chassis"),
    "jewelry": ("ring", "pendant", "gem", "prong", "band", "bezel", "halo", "necklace", "earring"),
    "material": ("shader", "pbr", "openpbr", "materialx", "mtlx", "texture", "bsdf", "surface"),
    "splat": ("3dgs", "gaussian", "pointcloud", "scan", "photogrammetry", "capture", "spz"),
}
_WORD_TO_CONCEPTS = {}
for _c, _words in _CONCEPT_SYNONYMS.items():
    _WORD_TO_CONCEPTS.setdefault(_c, []).append(_c)
    for _w in _words:
        _WORD_TO_CONCEPTS.setdefault(_w, []).append(_c)

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def default_index_path():
    return Path(storage.data_directory()) / SEMANTIC_INDEX_DB


def _tokenize(text):
    raw = str(text or "").lower().replace("_", " ").replace("-", " ")
    return _TOKEN_RE.findall(raw)


def embed_text(text):
    """Return a unit-normalized float16 128-D semantic embedding for ``text`` (256 bytes)."""
    vec = np.zeros(TEXT_DIM, dtype=np.float32)
    tokens = _tokenize(text)
    if not tokens:
        return vec.astype(np.float16)

    def _accumulate(feature, weight):
        h1, h2 = struct.unpack("<II", hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest())
        vec[h1 % TEXT_DIM] += (1.0 if (h2 & 1) == 0 else -1.0) * weight

    for tok in tokens:
        _accumulate("w:" + tok, 2.2)
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                _accumulate("g:" + tok[i:i + 3], 0.45)
        for concept in _WORD_TO_CONCEPTS.get(tok, ()):
            _accumulate("c:" + concept, 1.8)

    norm = float(np.linalg.norm(vec))
    if norm > 1e-8:
        vec /= norm
    return vec.astype(np.float16)


def _decode_png_rgb(path):
    """Bounded PNG decoder returning ``(H, W, 3)`` float32 in [0, 1], or None (rejects PNG bombs)."""
    p = Path(path)
    try:
        if p.stat().st_size > _MAX_PNG_FILE_BYTES: return None
    except OSError:
        return None
    try:
        from PIL import Image
        with Image.open(p) as im:
            if not (0 < im.width <= _MAX_PNG_DIM and 0 < im.height <= _MAX_PNG_DIM): return None
            return np.asarray(im.convert("RGB").resize((32, 32)), dtype=np.float32) / 255.0
    except Exception:
        pass
    try: raw = p.read_bytes()
    except OSError: return None
    if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n": return None
    pos, w, h, bd, ct, idat = 8, 0, 0, 0, 0, bytearray()
    while pos + 8 <= len(raw):
        clen, ctype = struct.unpack_from(">I4s", raw, pos); pos += 8
        if pos + clen > len(raw): return None
        cdata = raw[pos:pos + clen]; pos += clen + 4
        if ctype == b"IHDR" and len(cdata) >= 13: w, h, bd, ct = struct.unpack_from(">IIBB", cdata, 0)
        elif ctype == b"IDAT":
            if len(idat) + len(cdata) > _MAX_PNG_FILE_BYTES: return None
            idat.extend(cdata)
        elif ctype == b"IEND": break
    if not (0 < w <= _MAX_PNG_DIM and 0 < h <= _MAX_PNG_DIM) or bd != 8 or ct not in (0, 2, 6): return None
    bpp = {0: 1, 2: 3, 6: 4}[ct]
    stride = w * bpp; expected = h * (stride + 1)
    try:
        decomp = zlib.decompressobj()
        dec = decomp.decompress(bytes(idat), expected + 1)
        if decomp.unconsumed_tail or len(dec) < expected: return None
    except zlib.error:
        return None
    img = np.zeros((h, stride), dtype=np.uint8)
    for y in range(h):
        rs = y * (stride + 1); ftype = dec[rs]
        row = np.frombuffer(dec, dtype=np.uint8, count=stride, offset=rs + 1).astype(np.int32)
        prev = img[y - 1].astype(np.int32) if y > 0 else np.zeros(stride, dtype=np.int32)
        if ftype == 1:
            for i in range(bpp, stride): row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2: row = (row + prev) & 0xFF
        elif ftype == 3:
            for i in range(stride): row[i] = (row[i] + (((row[i - bpp] if i >= bpp else 0) + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a, b, c = (row[i - bpp] if i >= bpp else 0), prev[i], (prev[i - bpp] if (i >= bpp and y > 0) else 0)
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                row[i] = (row[i] + (a if (pa <= pb and pa <= pc) else (b if pb <= pc else c))) & 0xFF
        img[y] = row.astype(np.uint8)
    arr = img.reshape(h, w, bpp).astype(np.float32) / 255.0
    return np.repeat(arr, 3, axis=2) if bpp == 1 else arr[:, :, :3]


def embed_image_rgb(rgb):
    """Compute a unit-normalized 64-D visual embedding (float16, 128 bytes) from an ``(H, W, 3)`` RGB image."""
    arr = np.asarray(rgb, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] < 3 or arr.size == 0:
        return np.zeros(VISUAL_DIM, dtype=np.float16)
    arr = np.clip(arr[:, :, :3], 0.0, 1.0)
    h, w, _ = arr.shape
    ys = np.linspace(0, h - 1, 32).astype(np.int32)
    xs = np.linspace(0, w - 1, 32).astype(np.int32)
    small = arr[ys[:, None], xs[None, :]]
    lum = 0.2126 * small[:, :, 0] + 0.7152 * small[:, :, 1] + 0.0722 * small[:, :, 2]

    grid = lum.reshape(4, 8, 4, 8).mean(axis=(1, 3)).ravel()
    h_r, _ = np.histogram(small[:, :, 0], bins=8, range=(0.0, 1.0))
    h_g, _ = np.histogram(small[:, :, 1], bins=8, range=(0.0, 1.0))
    h_b, _ = np.histogram(small[:, :, 2], bins=8, range=(0.0, 1.0))
    chist = np.concatenate([h_r, h_g, h_b]).astype(np.float32) / float(small.shape[0] * small.shape[1])

    gx = np.diff(lum, axis=1, append=lum[:, -1:])
    gy = np.diff(lum, axis=0, append=lum[-1:, :])
    mag = np.sqrt(gx * gx + gy * gy)
    ang = (np.arctan2(gy, gx) + np.pi) / (2.0 * np.pi)
    hog, _ = np.histogram(ang.ravel(), bins=16, range=(0.0, 1.0), weights=mag.ravel())
    hog = hog.astype(np.float32)
    if float(hog.sum()) > 1e-6:
        hog /= float(hog.sum())

    c_mean, c_std = small.mean(axis=(0, 1)), small.std(axis=(0, 1))
    sat = (small.max(axis=2) - small.min(axis=2)).mean()
    stats = np.array([c_mean[0], c_mean[1], c_mean[2], c_std[0], c_std[1], c_std[2], lum[8:24, 8:24].mean(), sat], dtype=np.float32)
    feat = np.concatenate([grid, chist, hog, stats]).astype(np.float32)
    norm = float(np.linalg.norm(feat))
    if norm > 1e-8:
        feat /= norm
    return feat.astype(np.float16)


def embed_png_file(path):
    rgb = _decode_png_rgb(path)
    return embed_image_rgb(rgb) if rgb is not None else None


class SemanticAssetIndex:
    """Thread-safe SQLite FTS5 + cached BLAS float32/float16 vector index for local & studio 3D assets."""

    def __init__(self, db_path=None):
        from . import owned_paths
        self.db_path = Path(owned_paths.require_writable(Path(db_path) if db_path is not None else default_index_path()))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._vec_cache = None  # Cached (meta_rows, text_mat_f32, vis_mat_f32, has_vis_mask, id_to_idx)
        self._init_schema()

    def _init_schema(self):
        with self._lock:
            self._conn.executescript(
                "CREATE TABLE IF NOT EXISTS assets (id TEXT PRIMARY KEY, source TEXT NOT NULL, kind TEXT NOT NULL,"
                " name TEXT NOT NULL, path TEXT NOT NULL, tags TEXT NOT NULL, description TEXT NOT NULL,"
                " thumb_path TEXT, mtime_ns INTEGER NOT NULL DEFAULT 0, size_bytes INTEGER NOT NULL DEFAULT 0,"
                " text_vec BLOB NOT NULL, vis_vec BLOB);"
                "CREATE INDEX IF NOT EXISTS idx_assets_source ON assets(source);"
                "CREATE INDEX IF NOT EXISTS idx_assets_kind ON assets(kind);"
                "CREATE VIRTUAL TABLE IF NOT EXISTS assets_fts USING fts5(id UNINDEXED, name, kind, tags, description);"
            )
            self._conn.commit()

    def close(self):
        with self._lock:
            self._vec_cache = None
            if self._conn is not None:
                try:
                    self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    pass
                self._conn.close()
                self._conn = None

    def count(self):
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM assets").fetchone()
            return int(row[0]) if row else 0

    def get_record(self, asset_id):
        with self._lock:
            row = self._conn.execute(
                "SELECT id, source, kind, name, path, tags, description, thumb_path FROM assets WHERE id = ?",
                (str(asset_id),),
            ).fetchone()
        if row is None:
            return None
        return {
            "id": row[0], "source": row[1], "kind": row[2], "name": row[3],
            "path": row[4], "tags": row[5], "description": row[6], "thumb_path": row[7],
        }

    def _load_vec_cache(self):
        if self._vec_cache is not None:
            return self._vec_cache
        rows = self._conn.execute(
            "SELECT id, source, kind, name, path, tags, description, thumb_path, text_vec, vis_vec FROM assets"
        ).fetchall()
        n = len(rows)
        meta = [r[:8] for r in rows]
        id_to_idx = {r[0]: i for i, r in enumerate(rows)}
        if n == 0:
            tmat = np.zeros((0, TEXT_DIM), dtype=np.float16)
            vmat = np.zeros((0, VISUAL_DIM), dtype=np.float16)
            vmask = np.zeros(0, dtype=bool)
        else:
            tmat = np.empty((n, TEXT_DIM), dtype=np.float16)
            vmat = np.zeros((n, VISUAL_DIM), dtype=np.float16)
            vmask = np.zeros(n, dtype=bool)
            for i, r in enumerate(rows):
                tmat[i] = np.frombuffer(r[8], dtype=np.float16)
                if r[9]:
                    vmat[i] = np.frombuffer(r[9], dtype=np.float16)
                    vmask[i] = True
        self._vec_cache = (meta, tmat, vmat, vmask, id_to_idx)
        return self._vec_cache

    @staticmethod
    def _blocked_cosine(mat_f16, q_f32, block_rows=2048):
        n = mat_f16.shape[0]
        out = np.empty(n, dtype=np.float32)
        for start in range(0, n, block_rows):
            end = min(n, start + block_rows)
            np.maximum(0.0, mat_f16[start:end].astype(np.float32) @ q_f32, out=out[start:end])
        return out

    def upsert_asset(self, *, asset_id, name, path, kind="model", source="local",
                     tags=(), description="", thumb_path="", mtime_ns=0, size_bytes=0, visual_rgb=None, _commit=True):
        """Insert or update a single asset's metadata, FTS5 row, and float16 embeddings."""
        tag_str = " ".join(str(t) for t in tags if t)
        doc_text = f"{name} {kind} {tag_str} {description} {Path(path).parent.name}"
        tvec = embed_text(doc_text).tobytes()
        vvec = None
        if visual_rgb is not None:
            vvec = embed_image_rgb(visual_rgb).tobytes()
        elif thumb_path and Path(thumb_path).is_file():
            ve = embed_png_file(thumb_path)
            if ve is not None:
                vvec = ve.tobytes()

        with self._lock:
            self._conn.execute(
                "INSERT INTO assets (id, source, kind, name, path, tags, description, thumb_path, mtime_ns, size_bytes, text_vec, vis_vec)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET"
                " source=excluded.source, kind=excluded.kind, name=excluded.name, path=excluded.path,"
                " tags=excluded.tags, description=excluded.description, thumb_path=excluded.thumb_path,"
                " mtime_ns=excluded.mtime_ns, size_bytes=excluded.size_bytes, text_vec=excluded.text_vec, vis_vec=excluded.vis_vec",
                (str(asset_id), str(source), str(kind), str(name), str(path), tag_str, str(description),
                 str(thumb_path or ""), int(mtime_ns), int(size_bytes), tvec, vvec),
            )
            self._conn.execute("DELETE FROM assets_fts WHERE id = ?", (str(asset_id),))
            self._conn.execute(
                "INSERT INTO assets_fts (id, name, kind, tags, description) VALUES (?, ?, ?, ?, ?)",
                (str(asset_id), str(name), str(kind), tag_str, str(description)),
            )
            self._vec_cache = None
            if _commit:
                self._conn.commit()

    def index_directory(self, root_dir, *, source="local", max_files=5000):
        """Incrementally scan a directory tree of 3D assets, skipping unchanged ``(mtime_ns, size)``."""
        root = Path(root_dir)
        if not root.is_dir():
            return {"indexed": 0, "skipped": 0, "root": str(root)}
        with self._lock:
            existing = {
                row[0]: (row[1], row[2])
                for row in self._conn.execute("SELECT path, mtime_ns, size_bytes FROM assets WHERE source = ?", (source,))
            }
        indexed = skipped = scanned = 0
        with self._lock:
            with self._conn:
                for dirpath, dirnames, filenames in os.walk(root):
                    dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in {"__pycache__", "node_modules"}]
                    for fname in filenames:
                        if scanned >= max_files:
                            break
                        ext = Path(fname).suffix.lower()
                        if ext not in INDEXABLE_EXTS:
                            continue
                        scanned += 1
                        fpath = Path(dirpath) / fname
                        try:
                            st = fpath.stat()
                        except OSError:
                            continue
                        fstr = str(fpath)
                        if existing.get(fstr) == (st.st_mtime_ns, st.st_size):
                            skipped += 1
                            continue
                        kind = INDEXABLE_EXTS[ext]
                        rel_parts = [p for p in fpath.relative_to(root).parts[:-1] if p]
                        lower_all = fstr.lower()
                        if kind == "blend":
                            if any(k in lower_all for k in ("mat", "shader", "pbr", "material")):
                                kind = "material"
                            elif any(k in lower_all for k in ("rig", "armature", "char", "avatar")):
                                kind = "rig"
                        thumb = ""
                        for cand in (fpath.with_suffix(".png"), fpath.parent / f"{fpath.stem}_thumb.png", fpath.parent / "preview.png"):
                            if cand.is_file():
                                thumb = str(cand)
                                break
                        aid = hashlib.blake2b(f"{source}:{fstr}".encode("utf-8"), digest_size=12).hexdigest()
                        self.upsert_asset(
                            asset_id=aid, name=fpath.stem, path=fstr, kind=kind, source=source,
                            tags=rel_parts + [ext.lstrip(".")], description=" ".join(rel_parts),
                            thumb_path=thumb, mtime_ns=st.st_mtime_ns, size_bytes=st.st_size, _commit=False,
                        )
                        indexed += 1
        return {"indexed": indexed, "skipped": skipped, "root": str(root)}

    def search(self, query="", *, kind=None, source=None, visual_rgb=None, limit=12, offset=0, return_total=False):
        """Hybrid semantic search combining SQLite FTS5 BM25 + cached BLAS dense text/visual cosine RRF."""
        with self._lock:
            meta, tmat, vmat, vmask, id_to_idx = self._load_vec_cache()
            n = len(meta)
            if n == 0:
                return ([], 0) if return_total else []
            keep = np.ones(n, dtype=bool)
            if kind:
                k_s = str(kind)
                keep &= np.array([m[2] == k_s for m in meta], dtype=bool)
            if source:
                s_s = str(source)
                keep &= np.array([m[1] == s_s for m in meta], dtype=bool)
            if not keep.any():
                return ([], 0) if return_total else []

            scores = np.zeros(n, dtype=np.float32)
            q_tokens = _tokenize(query)
            if q_tokens:
                qv = embed_text(query).astype(np.float32)
                scores += self._blocked_cosine(tmat, qv)
                fts_q = " OR ".join(f'"{t}"*' for t in q_tokens[:8])
                try:
                    fts_rows = self._conn.execute(
                        "SELECT id, bm25(assets_fts) FROM assets_fts WHERE assets_fts MATCH ? ORDER BY bm25(assets_fts) LIMIT 64",
                        (fts_q,),
                    ).fetchall()
                    for rank, (aid, _bm) in enumerate(fts_rows):
                        idx = id_to_idx.get(aid)
                        if idx is not None and keep[idx]:
                            scores[idx] += 1.2 / (10.0 + rank)
                except sqlite3.OperationalError:
                    pass

            if visual_rgb is not None:
                vqv = embed_image_rgb(visual_rgb).astype(np.float32)
                vsim = np.where(vmask, self._blocked_cosine(vmat, vqv), 0.0)
                scores += vsim * (1.2 if not q_tokens else 0.75)

            cand_idx = np.flatnonzero(keep)
            if q_tokens or visual_rgb is not None:
                cand_idx = cand_idx[scores[cand_idx] > 1e-4]
            total = len(cand_idx)
            if total == 0:
                return ([], 0) if return_total else []
            order = cand_idx[np.argsort(-scores[cand_idx])]
            off = max(0, int(offset))
            lim = max(1, int(limit))
            page = order[off:off + lim]
            results = [
                {"id": meta[i][0], "source": meta[i][1], "kind": meta[i][2], "name": meta[i][3],
                 "path": meta[i][4], "tags": meta[i][5], "description": meta[i][6], "thumb_path": meta[i][7],
                 "score": round(float(scores[i]), 4)}
                for i in page
            ]
            return (results, total) if return_total else results

    def find_similar(self, asset_id, *, limit=8):
        """Find assets visually and semantically similar to an already-indexed ``asset_id`` via BLAS matmul."""
        with self._lock:
            meta, tmat, vmat, vmask, id_to_idx = self._load_vec_cache()
            q_idx = id_to_idx.get(str(asset_id))
            if q_idx is None or len(meta) < 2:
                return []
            ts = self._blocked_cosine(tmat, tmat[q_idx].astype(np.float32))
            if vmask[q_idx]:
                vs = np.where(vmask, self._blocked_cosine(vmat, vmat[q_idx].astype(np.float32)), 0.0)
                sc = 0.45 * ts + 0.55 * vs
            else:
                sc = ts
            sc[q_idx] = -1.0
            order = np.argsort(-sc)[:max(1, int(limit))]
            return [
                {"id": meta[i][0], "source": meta[i][1], "kind": meta[i][2], "name": meta[i][3],
                 "path": meta[i][4], "score": round(float(sc[i]), 4)}
                for i in order if sc[i] > 0.0
            ]


def index_default_libraries(index=None):
    """Index approved local Places, Blender Asset Libraries, and Studio directories."""
    idx = index or SemanticAssetIndex()
    reports = []
    try:
        from . import places_store
        places = places_store.approved_places()
        for p in (places.values() if isinstance(places, dict) else (places or ())):
            if p:
                reports.append(idx.index_directory(p, source="local"))
    except Exception:
        pass
    try:
        import bpy
        for lib in getattr(getattr(bpy.context.preferences, "filepaths", None), "asset_libraries", ()):
            if getattr(lib, "path", ""):
                reports.append(idx.index_directory(lib.path, source=f"library:{lib.name}"))
    except Exception:
        pass
    return {"total_assets": idx.count(), "scans": reports}


try:
    import bpy
    class ANGELO_OT_semantic_asset_reindex(bpy.types.Operator):
        bl_idname = "angelo.semantic_asset_reindex"
        bl_label = "Reindex Semantic Asset Library"
        bl_description = "Incrementally index local & studio 3D assets for semantic and visual search"
        bl_options = {"REGISTER"}

        def execute(self, context):
            from .ui_text import rpt_
            idx = SemanticAssetIndex()
            try:
                rep = index_default_libraries(idx)
                self.report({"INFO"}, rpt_("Semantic asset index ready: {count} assets indexed.", count=rep["total_assets"]))
            finally:
                idx.close()
            return {"FINISHED"}
    SEMANTIC_CLASSES = (ANGELO_OT_semantic_asset_reindex,)
except ImportError:
    SEMANTIC_CLASSES = ()
