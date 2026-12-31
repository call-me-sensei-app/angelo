# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform ctypes ABI 101 / Cards ABI v2 bindings & loader for ``bf_intern_angelo_anyhair`` (NO_NUMPY_OK)."""

import ctypes as C
import os
from pathlib import Path
import sys

MTG_ABI_VERSION = 101
MTG_SCALP_INPUT_V1_VERSION = 1
MTG_SCALP_FLAG_FLIP_NORMALS = 1 << 0
MTG_FACIAL_GROOM_V1_VERSION = 1
MTG_FACIAL_FLAG_FORCE_OPEN_SHELL = 1 << 0
MTG_FACIAL_FLAG_FORCE_CLOSED_VOLUME = 1 << 1
MTG_FACIAL_FLAG_REQUIRE_EXPLICIT_FRONT = 1 << 2

MTG_OK = 0
MTG_ERR_FRONT_AXIS_AMBIGUOUS = 4
MTG_COLOR_NONE, MTG_COLOR_VERTEX, MTG_COLOR_CORNER = 0, 1, 2
MTG_RGB_LINEAR, MTG_RGB_SRGB, MTG_RGB_NORMAL_GL = 0, 1, 2
MTG_ROW_V0_FIRST, MTG_ROW_V1_FIRST = 0, 1
MTG_WRAP_REPEAT, MTG_WRAP_CLAMP, MTG_WRAP_MIRROR, MTG_WRAP_CLIP = 0, 1, 2, 3

AH_CARDS_ABI_VERSION_2 = 2
AH_CARDS_V2_MIN_TRIANGLES = 5000
AH_CARDS_V2_MAX_TRIANGLES = 80000
AH_CARD_STYLE_ANIME_VROID_TUBE = 1
AH_CARD_STYLE_REALISTIC_MH_STRIP = 2
AH_CARD_MATERIAL_OPAQUE_GRADIENT = 1
AH_CARD_MATERIAL_ALPHA_ATLAS = 2
AH_CARD_V2_SKIP_ATLAS = 1 << 3
AH_CARD_V2_BAKE_ALL = (1 << 3) - 1
AH_CARD_V2_ALBEDO_ALPHA_SRGB = 0x201
AH_CARD_V2_NORMAL_FLOW_LINEAR = 0x202
AH_CARD_V2_ATTR_ID_DEPTH_LINEAR = 0x203
AH_CARD_V2_RANGE_LOFT_CAPS = 1 << 3
AH_CARDS_MOTION_VERSION = 1

U8, U32, I32, U64, F32, F64 = C.c_uint8, C.c_uint32, C.c_int32, C.c_uint64, C.c_float, C.c_double
PU8, PU32, PI32, PF32 = C.POINTER(U8), C.POINTER(U32), C.POINTER(I32), C.POINTER(F32)


class AnyHairError(RuntimeError):
    """Raised when ``bf_intern_angelo_anyhair`` fails or is unavailable."""

    def __init__(self, message, *, status=-1):
        super().__init__(message)
        self.status = int(status)


class MtgTextureView(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("struct_size", U32), ("width", U32), ("height", U32), ("row_order", U32),
        ("row_stride_bytes", U64), ("byte_count", U64), ("pixels_rgba", PF32),
        ("encoding", U32), ("wrap_u", U32), ("wrap_v", U32), ("reserved", U32),
    ]


class MtgMaterialView(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("base_color", C.POINTER(MtgTextureView)),
        ("normal_gl", C.POINTER(MtgTextureView)),
        ("base_color_linear_rgb", F32 * 3),
        ("reserved", U32),
    ]


class MtgInputMesh(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("struct_size", U32), ("abi_version", U32),
        ("vertex_count", U32), ("triangle_count", U32),
        ("positions_xyz", PF32), ("triangle_indices", PI32),
        ("triangle_uv", PF32), ("normal_triangle_uv", PF32),
        ("colors_rgba", PF32), ("materials", C.POINTER(MtgMaterialView)),
        ("triangle_material_slot", PI32), ("material_count", U32), ("color_domain", U32),
    ]


class MtgScalpInputV1(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("struct_size", U32), ("version", U32), ("mesh", C.POINTER(MtgInputMesh)),
        ("face_mask_count", U32), ("flags", U32), ("face_mask", PU8),
    ]


class MtgSolveConfig(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("struct_size", U32), ("abi_version", U32),
        ("front_axis", U32), ("parting_mode", U32), ("seed", U32),
        ("strand_count", U32), ("points_per_curve", U32), ("max_macro_locks", U32),
        ("thread_count", U32), ("flow_precision", U32),
        ("meters_per_world_unit", F64),
        ("root_radius_mm", F32), ("tip_radius_mm", F32), ("volume_loft", F32),
        ("scalp_inset_ratio", F32), ("head_clearance_mm", F32), ("depth_step_mm", F32),
        ("fallback_color_linear_rgb", F32 * 3), ("reserved", U32),
        ("head_mesh", C.POINTER(MtgInputMesh)),
    ]


class MtgCanonicalFrame(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("origin_world", F64 * 3), ("world_units_per_canonical_unit", F64),
        ("front_axis", U32), ("front_confidence", F32),
    ]


class MtgSolveStats(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("input_vertex_count", U32), ("input_triangle_count", U32),
        ("active_triangle_count", U32), ("degenerate_triangle_count", U32),
        ("cavity_triangle_count", U32), ("mannequin_triangle_count", U32),
        ("neck_plug_triangle_count", U32), ("accessory_triangle_count", U32),
        ("feature_count", U32), ("macro_lock_count", U32),
        ("guide_curve_count", U32), ("render_curve_count", U32),
        ("attached_curve_count", U32), ("posterior_undercoat_curve_count", U32),
        ("opened_ahoge_count", U32), ("crown_bridge_curve_count", U32),
        ("elapsed_ms", F64), ("analysis_ms", F64), ("flow_ms", F64),
        ("trace_emit_ms", F64), ("postpass_ms", F64), ("bake_pack_ms", F64),
        ("surface_support_p50_mm", F64), ("surface_support_p90_mm", F64),
    ]


class MtgScalpBuffers(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("vertex_count", U32), ("triangle_count", U32),
        ("positions_xyz", PF32), ("triangle_indices", PI32), ("vertex_uv", PF32),
    ]


class MtgCurveBuffers(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("offsets", PI32), ("root_uv", PF32), ("root_triangle", PI32), ("root_barycentric", PF32),
        ("groom_guide", PI32), ("lock_id", PI32), ("parent_lock_id", PI32), ("parent_u", PF32),
        ("guide_curve_index", PI32), ("volume_layer", PI32), ("volume_depth", PF32),
        ("feather_tip", PU8), ("density_key", PF32), ("flyaway_key", PF32),
        ("source_component", PI32), ("attachment_component", PI32),
        ("foreground_tier", PI32), ("updo_region", PI32), ("braid_bundle", PI32),
        ("scalp_gather_end", PI32),
    ]


class MtgPointBuffers(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("positions_xyz", PF32), ("radius", PF32), ("source_color_rgba", PF32),
        ("clump_offset_xyz", PF32), ("finish_allowance", PF32), ("ombre_factor", PF32),
        ("ribbon_spread_xyz", PF32), ("ribbon_finish", PF32), ("ribbon_normal_xyz", PF32),
        ("outward_allowance", PF32), ("flyaway_gain", PF32), ("volume_depth", PF32),
        ("inner_ao", PF32), ("surf_normal_xyz", PF32), ("cav_eligible", PF32),
        ("cav_3q", PF32), ("parent_point_u", PF32), ("xpbd_bind_u", PF32),
    ]


class MtgOutputGroom(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("struct_size", U32), ("abi_version", U32), ("curve_count", U32), ("point_count", U32),
        ("owner", C.c_void_p), ("curves", MtgCurveBuffers), ("points", MtgPointBuffers),
        ("scalp", MtgScalpBuffers), ("frame", MtgCanonicalFrame), ("stats", MtgSolveStats),
        ("stats_json", C.c_char_p), ("stats_json_byte_count", U32), ("reserved", U32),
    ]


class MtgFacialGroomConfig(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("struct_size", U32), ("version", U32), ("preset", U32), ("flags", U32),
        ("guide_count", U32), ("render_count", U32), ("points_per_curve", U32), ("seed", U32),
        ("forward_axis", U32), ("up_axis", U32), ("auto_scale_normalize", U32), ("thread_count", U32),
        ("length_scale", F32), ("density_scale", F32), ("width_scale", F32),
        ("launch_angle_deg", F32), ("clump_strength", F32), ("frizz_strength", F32),
        ("curl_strength", F32), ("edge_feather", F32), ("mouth_setback", F32),
        ("manual_scale_mult", F32), ("reserved", U32 * 2),
        ("base_mesh", C.POINTER(MtgScalpInputV1)), ("collider_mesh", C.POINTER(MtgInputMesh)),
    ]


class AhCardsV2Config(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("struct_size", U32), ("abi_version", U32), ("style_mode", U32), ("material_mode", U32),
        ("seed", U32), ("triangle_budget", U32), ("atlas_width", U32), ("atlas_height", U32),
        ("tile_count", U32), ("atlas_plane_mask", U32), ("flags", U32), ("reserved", U32),
        ("scalp", C.POINTER(MtgScalpInputV1)),
    ]


class AhCardsV2TileRect(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("u0", F32), ("v0", F32), ("u1", F32), ("v1", F32),
        ("density_class", U32), ("role_flags", U32),
    ]


class AhCardsV2Vertex(C.Structure):
    _pack_ = 8
    _fields_ = [("position", F32 * 3), ("normal", F32 * 3), ("linear_rgba", F32 * 4)]


class AhCardsV2CardRange(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("first_vertex", U32), ("vertex_count", U32),
        ("first_index", U32), ("index_count", U32),
        ("first_quad_index", U32), ("quad_index_count", U32),
        ("structural_lock_id", U32), ("component_id", I32),
        ("feature_role", U32), ("layer_role", U32), ("tip_archetype", U32),
        ("tile_index", U32), ("is_closed_tube", U32), ("flags", U32),
    ]


class AhCardsV2AtlasPlane(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("semantic", U32), ("format", U32), ("width", U32), ("height", U32),
        ("byte_stride", U32), ("row_order", U32), ("byte_count", U64), ("pixels", PU8),
    ]


class AhCardsV2Output(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("struct_size", U32), ("abi_version", U32),
        ("vertex_count", U32), ("index_count", U32), ("quad_index_count", U32),
        ("card_count", U32), ("tile_count", U32), ("atlas_plane_count", U32),
        ("structural_lock_count", U32), ("triangle_budget", U32),
        ("style_mode", U32), ("material_mode", U32), ("flags", U32), ("reserved", U32),
        ("owner", C.c_void_p),
        ("vertices", C.POINTER(AhCardsV2Vertex)),
        ("indices", PU32), ("quad_indices", PU32),
        ("index_uv", PF32), ("quad_index_uv", PF32),
        ("cards", C.POINTER(AhCardsV2CardRange)),
        ("tiles", C.POINTER(AhCardsV2TileRect)),
        ("atlas_planes", C.POINTER(AhCardsV2AtlasPlane)),
        ("frame", MtgCanonicalFrame),
        ("meters_per_world_unit", F64), ("groom_mm_world", F64),
        ("stage02_ms", F64), ("backend_ms", F64), ("atlas_ms", F64),
    ]


class AhCardsMotionGuide(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("first_point", U32), ("point_count", U32), ("structural_lock_id", U32),
        ("motion_group_id", U32), ("component_id", I32), ("attachment_component_id", I32),
        ("scalp_triangle", I32), ("throat_index", I32), ("feature_role", U32),
        ("group_kind", U32), ("emergence_index", U32), ("scalp_barycentric", F32 * 3),
    ]


class AhCardsMotionPoint(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("position", F32 * 3), ("tangent", F32 * 3), ("normal", F32 * 3), ("binormal", F32 * 3),
        ("scalp_arc_u", F32), ("braid_section", I32),
    ]


class AhCardsMotionRow(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("first_vertex", U32), ("vertex_count", U32), ("card_id", U32), ("guide_id", U32),
        ("motion_group_id", U32), ("layer_id", U32), ("segment", U32),
        ("fraction", F32), ("scalp_arc_u", F32), ("rest_width", F32), ("rest_thickness", F32),
    ]


class AhCardsMotionRig(C.Structure):
    _pack_ = 8
    _fields_ = [
        ("struct_size", U32), ("version", U32), ("guide_count", U32),
        ("point_count", U32), ("row_count", U32), ("group_count", U32),
        ("guides", C.POINTER(AhCardsMotionGuide)),
        ("points", C.POINTER(AhCardsMotionPoint)),
        ("rows", C.POINTER(AhCardsMotionRow)),
        ("head_center", F32 * 3), ("head_radii", F32 * 3),
        ("neck_center_xy", F32 * 2), ("neck_top_radii_xy", F32 * 2),
        ("neck_bottom_radii_xy", F32 * 2), ("neck_z_bottom", F32), ("neck_z_top", F32),
        ("skull_radius", F32), ("reserved", U32),
    ]


EXPECTED_STRUCT_SIZES = (
    (MtgTextureView, 56), (MtgMaterialView, 32), (MtgInputMesh, 80),
    (MtgScalpInputV1, 32), (MtgSolveConfig, 96), (MtgCanonicalFrame, 40),
    (MtgSolveStats, 128), (MtgScalpBuffers, 32), (MtgCurveBuffers, 160),
    (MtgPointBuffers, 144), (MtgOutputGroom, 544), (MtgFacialGroomConfig, 112),
    (AhCardsV2Config, 56), (AhCardsV2TileRect, 24), (AhCardsV2Vertex, 40),
    (AhCardsV2CardRange, 56), (AhCardsV2AtlasPlane, 40), (AhCardsV2Output, 208),
    (AhCardsMotionGuide, 56), (AhCardsMotionPoint, 56), (AhCardsMotionRow, 44),
    (AhCardsMotionRig, 112),
)

_SIGS = (
    ("mtg_abi_version", [], U32),
    ("mtg_last_error", [], C.c_char_p),
    ("mtg_solve_groom_ex", [C.POINTER(MtgInputMesh), C.POINTER(MtgSolveConfig), C.POINTER(MtgScalpInputV1), C.POINTER(MtgOutputGroom)], I32),
    ("mtg_solve_facial_groom_v1", [C.POINTER(MtgInputMesh), C.POINTER(MtgFacialGroomConfig), C.POINTER(MtgOutputGroom)], I32),
    ("mtg_free_groom", [C.POINTER(MtgOutputGroom)], None),
    ("ah_cards_abi_version_v2", [], U32),
    ("ah_cards_last_error", [], C.c_char_p),
    ("ah_solve_cards_v2", [C.POINTER(MtgInputMesh), C.POINTER(MtgSolveConfig), C.POINTER(AhCardsV2Config), C.POINTER(AhCardsV2Output)], I32),
    ("ah_cards_motion_rig_v2", [C.POINTER(AhCardsV2Output), C.POINTER(AhCardsMotionRig)], I32),
    ("ah_free_cards_v2", [C.POINTER(AhCardsV2Output)], None),
)

_LIB_CACHE = None
_LIB_TRIED = False
_LIB_PATH = ""
_LIB_ERROR = ""
_DLL_HANDLES = []
_DLL_DIRS_ADDED = set()


def verify_ctypes_layout():
    """Return empty string if all 64-bit ABI struct sizes match C headers, else diagnostic."""
    if C.sizeof(C.c_void_p) != 8:
        return "requires_64bit_pointers"
    for cls, expected in EXPECTED_STRUCT_SIZES:
        actual = C.sizeof(cls)
        if actual != expected:
            return f"struct_size_mismatch:{cls.__name__}:expected={expected},actual={actual}"
    return ""


def _library_filename():
    if sys.platform == "darwin":
        return "libbf_intern_angelo_anyhair.dylib"
    if sys.platform == "win32":
        return "bf_intern_angelo_anyhair.dll"
    return "libbf_intern_angelo_anyhair.so"


def _is_script_confined(err):
    try:
        from ... import script_confinement
        return isinstance(err, script_confinement.ScriptConfined)
    except Exception:
        return type(err).__name__ == "ScriptConfined"


def _is_release_install():
    from ...deformable_native_ctypes import _is_release_install as _rel
    return _rel()


def _runtime_search_dirs():
    dirs = []
    try:
        import bpy
        for scope in ("SYSTEM_LIBS", "LOCAL", "SYSTEM"):
            try:
                rp = bpy.utils.resource_path(scope)
            except (TypeError, ValueError):
                rp = ""
            if rp:
                p = Path(rp)
                dirs.extend([p, p / "lib", p / "blender.shared", p.parent / "lib", p.parent / "Resources" / "lib"])
        bpath = getattr(bpy.app, "binary_path", "")
        if bpath:
            bd = Path(bpath).resolve().parent
            dirs.extend([bd, bd / "lib", bd / "blender.shared", bd.parent / "Resources" / "lib"])
    except ImportError:
        pass
    return dirs


def find_anyhair_library():
    """Locate ``bf_intern_angelo_anyhair`` across macOS, Windows & Linux install/build layouts."""
    fname = _library_filename()
    if not _is_release_install():
        env_p = os.environ.get("ANGELO_ANYHAIR_LIB", "").strip()
        if env_p and Path(env_p).is_file():
            return Path(env_p)
    addon_dir = Path(__file__).resolve().parents[2]
    candidates = [addon_dir / fname, addon_dir / "native" / fname]
    for d in _runtime_search_dirs():
        candidates.extend([d / fname, d / "scripts" / "addons_core" / "angelo_agent" / fname])
    exe_dir = Path(sys.executable).resolve().parent
    candidates.extend([
        exe_dir / fname, exe_dir / "lib" / fname, exe_dir / "blender.shared" / fname,
        exe_dir.parent / "Resources" / "lib" / fname, exe_dir.parent / "lib" / fname,
    ])
    for idx in range(1, min(len(exe_dir.parents), 6)):
        par = exe_dir.parents[idx]
        candidates.extend([par / "lib" / fname, par / "Resources" / "lib" / fname, par / "blender.shared" / fname])
    seen = set()
    for cand in candidates:
        key = str(cand)
        if key not in seen:
            seen.add(key)
            if cand.is_file():
                return cand
    return None


def load_anyhair_library(*, retry=False):
    """Load, bind, and ABI-verify ``bf_intern_angelo_anyhair`` safely across macOS, Windows & Linux."""
    global _LIB_CACHE, _LIB_TRIED, _LIB_PATH, _LIB_ERROR
    if _LIB_TRIED and not retry:
        return _LIB_CACHE
    if retry:
        _LIB_CACHE, _LIB_PATH, _LIB_ERROR = None, "", ""
    layout_err = verify_ctypes_layout()
    if layout_err:
        _LIB_TRIED, _LIB_ERROR = True, layout_err
        return None
    try:
        path = find_anyhair_library()
    except OSError as err:
        if _is_script_confined(err):
            raise
        _LIB_TRIED, _LIB_ERROR = True, str(err)
        return None
    if path is None:
        _LIB_TRIED, _LIB_ERROR = True, "library_not_found"
        return None
    if sys.platform == "win32":
        add_dir = getattr(os, "add_dll_directory", None)
        if add_dir is not None:
            key = str(path.parent)
            if key not in _DLL_DIRS_ADDED and path.parent.is_dir():
                try:
                    _DLL_HANDLES.append(add_dir(key))
                    _DLL_DIRS_ADDED.add(key)
                except OSError:
                    pass
    try:
        lib = C.CDLL(str(path))
    except OSError as err:
        if _is_script_confined(err):
            raise
        _LIB_TRIED, _LIB_ERROR = True, str(err)
        return None
    try:
        for fn_name, argtypes, restype in _SIGS:
            fn = getattr(lib, fn_name)
            fn.argtypes, fn.restype = argtypes, restype
    except AttributeError as err:
        _LIB_TRIED, _LIB_ERROR = True, f"missing_export:{err}"
        return None
    g_ver = int(lib.mtg_abi_version())
    c_ver = int(lib.ah_cards_abi_version_v2())
    if g_ver != MTG_ABI_VERSION or c_ver != AH_CARDS_ABI_VERSION_2:
        _LIB_TRIED, _LIB_ERROR = True, f"abi_mismatch:groom={g_ver},cards_v2={c_ver}"
        return None
    _LIB_CACHE, _LIB_TRIED, _LIB_PATH, _LIB_ERROR = lib, True, str(path), ""
    return lib


def anyhair_backend_info():
    """Return full internal status dict for ``bf_intern_angelo_anyhair``."""
    lib = load_anyhair_library()
    avail = lib is not None
    return {
        "available": avail,
        "groom_abi": int(lib.mtg_abi_version()) if avail else 0,
        "cards_v2_abi": int(lib.ah_cards_abi_version_v2()) if avail else 0,
        "cpu_threads": int(os.cpu_count() or 1),
        "deterministic_cpu_bvh4": avail,
        "path": _LIB_PATH,
        "error": _LIB_ERROR,
    }


def _sanitize_loader_error(raw):
    text = str(raw or "").strip()
    if not text:
        return ""
    if text.startswith("abi_mismatch:"):
        return text.split()[0][:64]
    if text.startswith("missing_export:"):
        return "missing_export"
    if "not found" in text.lower() or "no such file" in text.lower():
        return "library_not_found"
    return "library_load_failed"


def anyhair_backend_public_info():
    """Sanitized status dict safe for ``SYSTEM_READINESS`` and agent queries (zero raw filesystem paths)."""
    info = anyhair_backend_info()
    return {
        "available": bool(info.get("available")),
        "groom_abi": int(info.get("groom_abi") or 0),
        "cards_v2_abi": int(info.get("cards_v2_abi") or 0),
        "cpu_threads": int(info.get("cpu_threads") or 0),
        "deterministic_cpu_bvh4": bool(info.get("deterministic_cpu_bvh4")),
        "diagnostic": _sanitize_loader_error(info.get("error")),
    }
