# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform ctypes loader and zero-dangling-pointer wrapper for ``bf_intern_angelo_treegen`` (NO_NUMPY_OK)."""

import ctypes
import difflib
import os
from pathlib import Path
import sys
import unicodedata

ANGELO_TREEGEN_ABI_VERSION = 1

_LIB_CACHE = None
_LIB_TRIED = False
_LIB_PATH = ""
_LIB_LOAD_ERROR = ""
_CATALOG_CACHE = None


class AngeloTreeNumSetting(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("value", ctypes.c_double)]


class AngeloTreeTextSetting(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("value", ctypes.c_char_p)]


class AngeloTreeGrowOptions(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("pbr_finish", ctypes.c_uint32),
        ("surface_override", ctypes.c_uint32),
        ("flip_v", ctypes.c_uint32),
        ("z_up", ctypes.c_uint32),
        ("compact_unused", ctypes.c_uint32),
        ("compute_wind", ctypes.c_uint32),
        ("delight", ctypes.c_float),
        ("roughness_scale", ctypes.c_float),
    ]


class AngeloTreeImage(ctypes.Structure):
    _fields_ = [
        ("rgba", ctypes.POINTER(ctypes.c_uint8)),
        ("width", ctypes.c_uint32),
        ("height", ctypes.c_uint32),
    ]


class AngeloTreePart(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("is_leaf", ctypes.c_uint32),
        ("surface", ctypes.c_uint32),
        ("vertex_count", ctypes.c_uint32),
        ("index_count", ctypes.c_uint32),
        ("positions", ctypes.POINTER(ctypes.c_float)),
        ("normals", ctypes.POINTER(ctypes.c_float)),
        ("colors_rgba", ctypes.POINTER(ctypes.c_float)),
        ("uvs", ctypes.POINTER(ctypes.c_float)),
        ("wind_mask", ctypes.POINTER(ctypes.c_float)),
        ("wind_rgba", ctypes.POINTER(ctypes.c_float)),
        ("indices", ctypes.POINTER(ctypes.c_uint32)),
        ("base_color", AngeloTreeImage),
        ("normal", AngeloTreeImage),
        ("orm", AngeloTreeImage),
        ("scatter", AngeloTreeImage),
        ("specular", ctypes.c_float),
        ("ior", ctypes.c_float),
        ("bounds_min", ctypes.c_float * 3),
        ("bounds_max", ctypes.c_float * 3),
    ]


class AngeloTreeGroundDesc(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("preset", ctypes.c_char_p),
        ("quality", ctypes.c_uint32),
        ("is_round", ctypes.c_uint32),
        ("texels", ctypes.c_uint32),
        ("seed", ctypes.c_double),
        ("metres", ctypes.c_double),
        ("density", ctypes.c_double),
        ("height", ctypes.c_double),
        ("width", ctypes.c_double),
        ("bend", ctypes.c_double),
        ("patchiness", ctypes.c_double),
        ("dryness", ctypes.c_double),
        ("variation", ctypes.c_double),
        ("soil", ctypes.c_char_p),
        ("green", ctypes.c_char_p),
        ("tips", ctypes.c_char_p),
    ]


class AngeloTreeWaterDesc(ctypes.Structure):
    _fields_ = [
        ("struct_size", ctypes.c_uint32),
        ("texels", ctypes.c_uint32),
        ("metres", ctypes.c_double),
        ("wind", ctypes.c_double),
        ("direction", ctypes.c_double),
        ("choppiness", ctypes.c_double),
        ("seed", ctypes.c_double),
        ("flip_v", ctypes.c_uint32),
    ]


def _library_filename():
    if sys.platform == "darwin":
        return "libbf_intern_angelo_treegen.dylib"
    if sys.platform == "win32":
        return "bf_intern_angelo_treegen.dll"
    return "libbf_intern_angelo_treegen.so"


def _is_release_install():
    exe_dir = Path(sys.executable).resolve().parent
    markers = [
        exe_dir / "agent-runtime-release.json",
        exe_dir.parent / "Resources" / "agent-runtime-release.json",
        exe_dir.parent / "agent-runtime-release.json",
    ]
    try:
        import bpy
        for scope in ("SYSTEM", "LOCAL"):
            try:
                rp = bpy.utils.resource_path(scope)
            except (TypeError, ValueError):
                rp = ""
            if rp:
                p = Path(rp)
                markers.extend([p / "agent-runtime-release.json", p.parent / "agent-runtime-release.json"])
    except ImportError:
        pass
    return any(m.is_file() for m in markers)


def find_native_library():
    """Locate ``bf_intern_angelo_treegen`` strictly inside install/bundle layouts (plus dev env override)."""
    fname = _library_filename()
    addon_dir = Path(__file__).resolve().parents[2]
    candidates = [addon_dir / fname, addon_dir / "native" / fname]
    if not _is_release_install():
        env_override = os.environ.get("ANGELO_TREEGEN_LIB", "").strip()
        if env_override:
            p = Path(env_override)
            if p.is_file() and not p.is_symlink():
                candidates.insert(0, p)
    try:
        import bpy
        for scope in ("SYSTEM_LIBS", "LOCAL", "SYSTEM"):
            try:
                rp = bpy.utils.resource_path(scope)
            except (TypeError, ValueError):
                rp = ""
            if rp:
                p = Path(rp)
                candidates.extend([
                    p / fname,
                    p / "lib" / fname,
                    p / "blender.shared" / fname,
                    p / "scripts" / "addons_core" / "angelo_agent" / fname,
                    p.parent / "lib" / fname,
                    p.parent / "blender.shared" / fname,
                    p.parent / "Resources" / "lib" / fname,
                ])
        binary_path = getattr(bpy.app, "binary_path", "")
        if binary_path:
            bin_dir = Path(binary_path).resolve().parent
            candidates.extend([
                bin_dir / fname,
                bin_dir / "lib" / fname,
                bin_dir / "blender.shared" / fname,
                bin_dir.parent / "Resources" / "lib" / fname,
            ])
    except ImportError:
        pass

    exe_dir = Path(sys.executable).resolve().parent
    candidates.extend([
        exe_dir / fname,
        exe_dir / "lib" / fname,
        exe_dir / "blender.shared" / fname,
        exe_dir.parent / "Resources" / "lib" / fname,
        exe_dir.parent / "lib" / fname,
    ])
    for cand in candidates:
        try:
            if cand.is_file() and not cand.is_symlink():
                return str(cand.resolve())
        except OSError:
            continue
    return ""


def _bind_signatures(lib):
    c_vp = ctypes.c_void_p
    c_u32 = ctypes.c_uint32
    c_i32 = ctypes.c_int32
    c_cp = ctypes.c_char_p

    lib.angelo_tg_abi_version.argtypes = []
    lib.angelo_tg_abi_version.restype = c_u32
    lib.angelo_tg_upstream_version.argtypes = []
    lib.angelo_tg_upstream_version.restype = c_u32
    lib.angelo_tg_last_error.argtypes = []
    lib.angelo_tg_last_error.restype = c_cp
    lib.angelo_tg_set_threads.argtypes = [c_u32]
    lib.angelo_tg_set_threads.restype = None

    lib.angelo_tg_species_count.argtypes = []
    lib.angelo_tg_species_count.restype = c_u32
    lib.angelo_tg_species_name.argtypes = [c_u32]
    lib.angelo_tg_species_name.restype = c_cp
    lib.angelo_tg_species_kind.argtypes = [c_u32]
    lib.angelo_tg_species_kind.restype = c_cp

    lib.angelo_tg_grow_plant.argtypes = [
        c_cp,
        ctypes.POINTER(AngeloTreeNumSetting),
        c_u32,
        ctypes.POINTER(AngeloTreeTextSetting),
        c_u32,
        ctypes.POINTER(AngeloTreeGrowOptions),
        ctypes.POINTER(c_vp),
    ]
    lib.angelo_tg_grow_plant.restype = c_i32

    lib.angelo_tg_grow_turf.argtypes = [
        ctypes.POINTER(AngeloTreeGroundDesc),
        ctypes.POINTER(AngeloTreeGrowOptions),
        ctypes.POINTER(c_vp),
    ]
    lib.angelo_tg_grow_turf.restype = c_i32

    lib.angelo_tg_paint_soil.argtypes = [
        ctypes.POINTER(AngeloTreeGroundDesc),
        ctypes.POINTER(AngeloTreeGrowOptions),
        ctypes.POINTER(c_vp),
    ]
    lib.angelo_tg_paint_soil.restype = c_i32

    lib.angelo_tg_make_water.argtypes = [
        ctypes.POINTER(AngeloTreeWaterDesc),
        ctypes.POINTER(c_vp),
    ]
    lib.angelo_tg_make_water.restype = c_i32

    lib.angelo_tg_result_part_count.argtypes = [c_vp]
    lib.angelo_tg_result_part_count.restype = c_u32
    lib.angelo_tg_result_part.argtypes = [c_vp, c_u32, ctypes.POINTER(AngeloTreePart)]
    lib.angelo_tg_result_part.restype = c_i32
    lib.angelo_tg_result_destroy.argtypes = [c_vp]
    lib.angelo_tg_result_destroy.restype = None


def load_native_library(*, force_reload=False):
    """Load and ABI-check ``bf_intern_angelo_treegen`` safely (returns CDLL or None)."""
    global _LIB_CACHE, _LIB_TRIED, _LIB_PATH, _LIB_LOAD_ERROR, _CATALOG_CACHE
    if force_reload:
        _LIB_CACHE = None
        _LIB_TRIED = False
        _LIB_PATH = ""
        _LIB_LOAD_ERROR = ""
        _CATALOG_CACHE = None
    if _LIB_TRIED:
        return _LIB_CACHE
    _LIB_TRIED = True
    path = find_native_library()
    if not path:
        _LIB_LOAD_ERROR = f"{_library_filename()} not found in Angelo bundle"
        return None
    try:
        lib = ctypes.CDLL(path)
        _bind_signatures(lib)
        abi = int(lib.angelo_tg_abi_version())
        if abi != ANGELO_TREEGEN_ABI_VERSION:
            _LIB_LOAD_ERROR = f"ABI mismatch: got {abi}, expected {ANGELO_TREEGEN_ABI_VERSION}"
            return None
        _LIB_CACHE = lib
        _LIB_PATH = path
        _LIB_LOAD_ERROR = ""
        return lib
    except Exception as err:  # noqa: BLE001
        _LIB_LOAD_ERROR = str(err)
        return None


def native_status():
    lib = load_native_library()
    if lib is None:
        return {"available": False, "path": _LIB_PATH, "error": _LIB_LOAD_ERROR, "species_count": 0}
    up = int(lib.angelo_tg_upstream_version())
    return {
        "available": True,
        "path": _LIB_PATH,
        "abi_version": int(lib.angelo_tg_abi_version()),
        "upstream_version": f"{up >> 16}.{up & 0xFFFF}",
        "species_count": int(lib.angelo_tg_species_count()),
    }


def _require_lib():
    lib = load_native_library()
    if lib is None:
        raise RuntimeError(_LIB_LOAD_ERROR or "TreeGen native library is unavailable")
    return lib


def list_species():
    """Return cached tuple of all species dicts: ``{"index", "name", "kind"}``."""
    global _CATALOG_CACHE
    if _CATALOG_CACHE is not None:
        return _CATALOG_CACHE
    lib = load_native_library()
    if lib is None:
        return ()
    count = int(lib.angelo_tg_species_count())
    items = []
    for i in range(count):
        nm = lib.angelo_tg_species_name(i)
        kd = lib.angelo_tg_species_kind(i)
        if nm:
            items.append({
                "index": i,
                "name": nm.decode("utf-8", errors="replace"),
                "kind": kd.decode("utf-8", errors="replace") if kd else "tree",
            })
    _CATALOG_CACHE = tuple(items)
    return _CATALOG_CACHE


def _fold_species_key(text):
    """Fold accents/macrons and typographic apostrophes so ASCII queries match UTF-8 species names."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    norm = unicodedata.normalize("NFKD", raw)
    stripped = "".join(ch for ch in norm if not unicodedata.combining(ch))
    return stripped.replace("\u2019", "'").replace("\u2018", "'").replace("`", "'").lower()


def resolve_species_name(name):
    """Resolve an exact, case-insensitive, or diacritic-folded species name, or return (None, suggestions)."""
    catalog = list_species()
    needle = str(name or "").strip()
    if not needle:
        return None, [it["name"] for it in catalog[:8]]
    lower = needle.lower()
    for it in catalog:
        if it["name"].lower() == lower:
            return it, []
    folded = _fold_species_key(needle)
    for it in catalog:
        if _fold_species_key(it["name"]) == folded:
            return it, []
    folded_to_names = {}
    for it in catalog:
        folded_to_names.setdefault(_fold_species_key(it["name"]), it["name"])
    close_folded = difflib.get_close_matches(folded, list(folded_to_names.keys()), n=6, cutoff=0.45)
    suggestions = [folded_to_names[k] for k in close_folded]
    if not suggestions:
        suggestions = [it["name"] for it in catalog if folded in _fold_species_key(it["name"])][:6]
    return None, suggestions


def search_species(query="", kind="ALL", limit=40):
    """Search the 2,137-species native catalog with diacritic-tolerant exact/prefix/substring ranking."""
    catalog = list_species()
    want_kind = str(kind or "ALL").strip()
    if want_kind.upper() == "ALL":
        pool = catalog
    else:
        lk = want_kind.lower()
        pool = [it for it in catalog if it["kind"].lower() == lk]

    q = _fold_species_key(query)
    if not q:
        return list(pool[: max(1, int(limit))])

    exact, prefix, substr = [], [], []
    for it in pool:
        nm = _fold_species_key(it["name"])
        if nm == q:
            exact.append(it)
        elif nm.startswith(q):
            prefix.append(it)
        elif q in nm:
            substr.append(it)
    hits = exact + prefix + substr
    if not hits:
        folded_pool = [(_fold_species_key(it["name"]), it) for it in pool]
        close = set(difflib.get_close_matches(q, [fk for fk, _ in folded_pool], n=min(limit, 20), cutoff=0.45))
        hits = [it for fk, it in folded_pool if fk in close]
    return hits[: max(1, int(limit))]


def _copy_image(img_struct, np):
    w, h = int(img_struct.width), int(img_struct.height)
    if w <= 0 or h <= 0 or not img_struct.rgba:
        return None
    view = np.ctypeslib.as_array(img_struct.rgba, shape=(h, w, 4))
    return np.array(view, dtype=np.uint8, copy=True)


def _extract_result(lib, handle):
    import numpy as np

    parts = []
    try:
        n_parts = int(lib.angelo_tg_result_part_count(handle))
        for i in range(n_parts):
            pt = AngeloTreePart(struct_size=ctypes.sizeof(AngeloTreePart))
            rc = int(lib.angelo_tg_result_part(handle, i, ctypes.byref(pt)))
            if rc != 0:
                err = lib.angelo_tg_last_error()
                raise RuntimeError(err.decode("utf-8", errors="replace") if err else f"part read error {rc}")
            vc = int(pt.vertex_count)
            ic = int(pt.index_count)
            part_dict = {
                "is_leaf": bool(pt.is_leaf),
                "surface": int(pt.surface),
                "vertex_count": vc,
                "index_count": ic,
                "positions": np.array(np.ctypeslib.as_array(pt.positions, shape=(vc, 3)), dtype=np.float32, copy=True) if vc and pt.positions else np.zeros((0, 3), dtype=np.float32),
                "normals": np.array(np.ctypeslib.as_array(pt.normals, shape=(vc, 3)), dtype=np.float32, copy=True) if vc and pt.normals else np.zeros((0, 3), dtype=np.float32),
                "colors_rgba": np.array(np.ctypeslib.as_array(pt.colors_rgba, shape=(vc, 4)), dtype=np.float32, copy=True) if vc and pt.colors_rgba else np.ones((0, 4), dtype=np.float32),
                "uvs": np.array(np.ctypeslib.as_array(pt.uvs, shape=(vc, 2)), dtype=np.float32, copy=True) if vc and pt.uvs else np.zeros((0, 2), dtype=np.float32),
                "wind_mask": np.array(np.ctypeslib.as_array(pt.wind_mask, shape=(vc,)), dtype=np.float32, copy=True) if vc and pt.wind_mask else None,
                "wind_rgba": np.array(np.ctypeslib.as_array(pt.wind_rgba, shape=(vc, 4)), dtype=np.float32, copy=True) if vc and pt.wind_rgba else None,
                "indices": np.array(np.ctypeslib.as_array(pt.indices, shape=(ic,)), dtype=np.uint32, copy=True) if ic and pt.indices else np.zeros((0,), dtype=np.uint32),
                "base_color": _copy_image(pt.base_color, np),
                "normal": _copy_image(pt.normal, np),
                "orm": _copy_image(pt.orm, np),
                "scatter": _copy_image(pt.scatter, np),
                "specular": float(pt.specular),
                "ior": float(pt.ior),
                "bounds_min": [float(pt.bounds_min[k]) for k in range(3)],
                "bounds_max": [float(pt.bounds_max[k]) for k in range(3)],
            }
            parts.append(part_dict)
    finally:
        lib.angelo_tg_result_destroy(handle)
    return parts


def _make_opts(*, pbr_finish=True, delight=1.0, roughness_scale=1.0, flip_v=False,
               z_up=True, compact_unused=True, compute_wind=True, surface_override=0):
    # Upstream C convention treats delight==0 as default 1.0 and <0 as disabled; map Python <=0.0 -> -1.0.
    raw_delight = float(delight)
    c_delight = -1.0 if raw_delight <= 0.0 else min(raw_delight, 1.0)
    return AngeloTreeGrowOptions(
        struct_size=ctypes.sizeof(AngeloTreeGrowOptions),
        pbr_finish=1 if pbr_finish else 0,
        surface_override=int(surface_override),
        flip_v=1 if flip_v else 0,
        z_up=1 if z_up else 0,
        compact_unused=1 if compact_unused else 0,
        compute_wind=1 if compute_wind else 0,
        delight=c_delight,
        roughness_scale=float(roughness_scale),
    )


def grow_plant(species, num_settings=None, text_settings=None, **opt_kwargs):
    """Grow a plant via ``bf_intern_angelo_treegen`` and return copied Blender-ready NumPy part dicts."""
    lib = _require_lib()
    num_items = [(k.encode("utf-8"), float(v)) for k, v in (num_settings or {}).items()]
    txt_items = [(k.encode("utf-8"), str(v).encode("utf-8")) for k, v in (text_settings or {}).items()]
    c_nums = (AngeloTreeNumSetting * len(num_items))(*[AngeloTreeNumSetting(k, v) for k, v in num_items]) if num_items else None
    c_txts = (AngeloTreeTextSetting * len(txt_items))(*[AngeloTreeTextSetting(k, v) for k, v in txt_items]) if txt_items else None
    opts = _make_opts(**opt_kwargs)
    out = ctypes.c_void_p()
    rc = int(lib.angelo_tg_grow_plant(
        str(species).encode("utf-8"),
        c_nums, len(num_items),
        c_txts, len(txt_items),
        ctypes.byref(opts),
        ctypes.byref(out),
    ))
    if rc != 0:
        err = lib.angelo_tg_last_error()
        raise RuntimeError(err.decode("utf-8", errors="replace") if err else f"TreeGen grow failed ({rc})")
    return _extract_result(lib, out)


def grow_turf(preset="meadow", *, quality=1, is_round=True, metres=2.0, seed=-1.0, soil=None, **opt_kwargs):
    lib = _require_lib()
    desc = AngeloTreeGroundDesc(
        struct_size=ctypes.sizeof(AngeloTreeGroundDesc),
        preset=str(preset).encode("utf-8"),
        quality=int(quality),
        is_round=1 if is_round else 0,
        texels=512,
        seed=float(seed),
        metres=float(metres),
        density=-1.0, height=-1.0, width=-1.0, bend=-1.0, patchiness=-1.0, dryness=-1.0, variation=-1.0,
        soil=str(soil).encode("utf-8") if soil else None,
        green=None, tips=None,
    )
    opts = _make_opts(**opt_kwargs)
    out = ctypes.c_void_p()
    rc = int(lib.angelo_tg_grow_turf(ctypes.byref(desc), ctypes.byref(opts), ctypes.byref(out)))
    if rc != 0:
        err = lib.angelo_tg_last_error()
        raise RuntimeError(err.decode("utf-8", errors="replace") if err else f"TreeGen turf failed ({rc})")
    return _extract_result(lib, out)


def paint_soil(preset="meadow", *, texels=512, seed=-1.0, metres=2.0, soil=None, **opt_kwargs):
    lib = _require_lib()
    desc = AngeloTreeGroundDesc(
        struct_size=ctypes.sizeof(AngeloTreeGroundDesc),
        preset=str(preset).encode("utf-8"),
        quality=1,
        is_round=0,
        texels=int(texels),
        seed=float(seed),
        metres=float(metres),
        density=-1.0, height=-1.0, width=-1.0, bend=-1.0, patchiness=-1.0, dryness=-1.0, variation=-1.0,
        soil=str(soil).encode("utf-8") if soil else None,
        green=None, tips=None,
    )
    opts = _make_opts(**opt_kwargs)
    out = ctypes.c_void_p()
    rc = int(lib.angelo_tg_paint_soil(ctypes.byref(desc), ctypes.byref(opts), ctypes.byref(out)))
    if rc != 0:
        err = lib.angelo_tg_last_error()
        raise RuntimeError(err.decode("utf-8", errors="replace") if err else f"TreeGen soil failed ({rc})")
    return _extract_result(lib, out)


def make_water(*, texels=512, metres=32.0, wind=10.0, direction=0.0, choppiness=1.0, seed=0.0, flip_v=False):
    lib = _require_lib()
    desc = AngeloTreeWaterDesc(
        struct_size=ctypes.sizeof(AngeloTreeWaterDesc),
        texels=int(texels),
        metres=float(metres),
        wind=float(wind),
        direction=float(direction),
        choppiness=float(choppiness),
        seed=float(seed),
        flip_v=1 if flip_v else 0,
    )
    out = ctypes.c_void_p()
    rc = int(lib.angelo_tg_make_water(ctypes.byref(desc), ctypes.byref(out)))
    if rc != 0:
        err = lib.angelo_tg_last_error()
        raise RuntimeError(err.decode("utf-8", errors="replace") if err else f"TreeGen water failed ({rc})")
    return _extract_result(lib, out)
