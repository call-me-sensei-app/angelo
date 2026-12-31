# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 runtime kernels for v4.1.0 GNM Portrait PBR Bake, 31-mm Sliders, History & Anchored Facial Hair."""

from __future__ import annotations

import json
import math
import os
import time
from typing import Any
import uuid

import bpy
from mathutils import Matrix, Vector
import numpy as np

from ... import color_spaces
from ...mesh_to_hair_materials import _build_hair_curves_material
from ...refusal_codes import RefusalError
from ...ui_shell.receipts import make_error_receipt, make_success_receipt
from ...v300_path_guard import require_read_path
from .facial_hair import (
    _darboux_frames,
    build_strand_ribbon_mesh,
    encode_barycentric_anchors,
    generate_anchored_facial_hair,
    refit_strands_from_anchors,
)
from .materials import (
    ensure_pbr_skin_material,
    paint_anatomical_skin_tint,
)
from .model import (
    UDIM_TILES,
    apply_gnm_identity_params,
    build_gnm_head_data,
    load_external_gnm_npz,
    merge_gnm_params,
)
from .skin_pbr import (
    estimate_multiview_fallback_cameras,
    gnm_camera_to_blender_camera,
    synthesize_multiview_skin_pbr,
)
from .sliders_mm import apply_millimeter_sliders
from .sliders_spec import (
    append_history_snapshot,
    resolve_history_version,
    slider_catalog_summary,
    validate_keep_sliders,
    validate_sliders_mm,
)

FACIAL_HAIR_META_PROP = "angelo_gnm_facial_hair_v1"
FACIAL_HAIR_OBJ_SUFFIX = "_FacialHair"
GNM_META_PROP = "angelo_gnm_head_v1"
BASE_REF_SHAPE_KEY = "_Angelo_Base_Ref"
MAX_IMAGE_FILE_BYTES = 64 * 1024 * 1024
MAX_DECODED_PIXELS = 4096 * 4096
MAX_DECODED_EDGE = 4096


def read_head_meta(head_obj) -> dict[str, Any]:
    raw = head_obj.get(GNM_META_PROP) if head_obj is not None else None
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            return json.loads(raw)
        except Exception:
            return {}
    return {}


def write_head_meta(head_obj, meta: dict[str, Any]) -> None:
    head_obj[GNM_META_PROP] = json.dumps(meta)


def ensure_head_owner_uid(scene, head_obj, meta: dict[str, Any] | None = None) -> str:
    """Return a scene-unique persistent owner UID for ``head_obj`` (regenerating cleanly on Shift+D duplicates)."""
    m = meta if meta is not None else read_head_meta(head_obj)
    uid = str(m.get("owner_uid") or "").strip()
    if uid and scene is not None:
        # Detect Shift+D duplication where another scene object already owns this UID
        for other in getattr(scene, "objects", ()):
            if other is head_obj or other.type != "MESH":
                continue
            om = read_head_meta(other)
            if str(om.get("owner_uid") or "").strip() == uid:
                uid = ""
                break
    if not uid:
        uid = uuid.uuid4().hex[:12]
        m["owner_uid"] = uid
        if meta is None:
            write_head_meta(head_obj, m)
    return uid


def _norm_path_key(fp: str) -> str:
    raw = str(fp or "").strip()
    if not raw:
        return ""
    if raw.startswith("//") and bpy is not None:
        try:
            raw = bpy.path.abspath(raw)
        except Exception:
            pass
    try:
        return os.path.normcase(os.path.realpath(raw))
    except OSError:
        return os.path.normcase(os.path.normpath(raw))


def collect_photo_paths(p: dict[str, Any]) -> list[str]:
    """Normalize ``photo_paths`` (1-5) and legacy ``photo_path`` into a canonicalized deduplicated list."""
    out: list[str] = []
    seen: set[str] = set()
    single = str(p.get("photo_path") or "").strip()
    if single:
        k = _norm_path_key(single)
        if k not in seen:
            seen.add(k)
            out.append(single)
    raw_list = p.get("photo_paths")
    if isinstance(raw_list, (list, tuple)):
        for item in raw_list:
            s = str(item or "").strip()
            if not s:
                continue
            k = _norm_path_key(s)
            if k not in seen:
                seen.add(k)
                out.append(s)
    return out[:5]


def _load_image_rgb(filepath: str) -> np.ndarray:
    """Load an image file into ``(H, W, 3)`` top-origin float32 sRGB array with OOM and corrupt-file guards."""
    raw_fp = str(filepath or "").strip()
    if raw_fp.startswith("//"):
        raw_fp = bpy.path.abspath(raw_fp)
    path = str(require_read_path(raw_fp, forbid_symlinks=True))
    if not path or not os.path.isfile(path):
        raise RefusalError(f"gnm_head_studio: photo not found: {path!r}", code="IO_ERROR")
    try:
        fsize = os.path.getsize(path)
    except OSError as exc:
        raise RefusalError(f"gnm_head_studio: unable to stat photo {path!r}: {exc}", code="IO_ERROR") from exc
    if fsize <= 0 or fsize > MAX_IMAGE_FILE_BYTES:
        raise RefusalError(
            f"gnm_head_studio: photo size {fsize} bytes exceeds safety limit ({MAX_IMAGE_FILE_BYTES // (1024 * 1024)} MB).",
            code="VALIDATION",
        )
    try:
        img = bpy.data.images.load(path, check_existing=False)
    except RuntimeError as exc:
        raise RefusalError(f"gnm_head_studio: could not decode photo {path!r}: {exc}", code="IO_ERROR") from exc
    try:
        w, h = int(img.size[0]), int(img.size[1])
        if w < 16 or h < 16:
            raise RefusalError(f"gnm_head_studio: photo too small ({w}x{h})", code="VALIDATION")
        # Bound decoded RAM before calling img.pixels.foreach_get (prevents 16K PNG OOM crashes!)
        if w * h > MAX_DECODED_PIXELS or max(w, h) > MAX_DECODED_EDGE:
            scale = min(2048.0 / float(max(w, h)), math.sqrt(float(MAX_DECODED_PIXELS) / float(w * h)))
            nw, nh = max(64, int(round(w * scale))), max(64, int(round(h * scale)))
            img.scale(nw, nh)
            w, h = int(img.size[0]), int(img.size[1])
        raw = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(raw)
        rgb = raw.reshape(h, w, 4)[::-1, :, :3].copy()
        if not np.all(np.isfinite(rgb)):
            rgb = np.nan_to_num(rgb, nan=0.5, posinf=1.0, neginf=0.0)
        return np.clip(rgb, 0.0, 1.0)
    except RefusalError:
        raise
    except RuntimeError as exc:
        raise RefusalError(f"gnm_head_studio: failed reading pixel buffer for {path!r}: {exc}", code="IO_ERROR") from exc
    finally:
        try:
            bpy.data.images.remove(img)
        except Exception:
            pass


def _create_packed_image(
    name: str,
    rgb_or_gray: np.ndarray,
    *,
    is_data: bool = False,
    flip_vertical: bool = False,
    owner_uid: str | None = None,
):
    """Create or safely update an owned packed Blender Image using OCIO-safe color_spaces helpers."""
    arr = np.asarray(rgb_or_gray, dtype=np.float32)
    if arr.ndim == 2:
        h, w = arr.shape
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[..., 0] = arr
        rgba[..., 1] = arr
        rgba[..., 2] = arr
    else:
        h, w = arr.shape[:2]
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[..., :3] = np.clip(arr[..., :3], 0.0, 1.0)
    if flip_vertical:
        rgba = rgba[::-1, :, :].copy()

    # Reuse existing image IN-PLACE only when explicitly owned by this same head & matching dimensions
    img = None
    existing = bpy.data.images.get(name)
    if existing is not None:
        rec_owner = str(existing.get("angelo_gnm_owner_uid", "") or "")
        if owner_uid and rec_owner == str(owner_uid):
            if int(existing.size[0]) == w and int(existing.size[1]) == h:
                img = existing
            elif existing.users == 0:
                bpy.data.images.remove(existing)
        elif existing.users == 0 and not rec_owner:
            bpy.data.images.remove(existing)

    if img is None:
        img = bpy.data.images.new(name=name, width=w, height=h, alpha=False, float_buffer=False)
    if owner_uid:
        img["angelo_gnm_owner_uid"] = str(owner_uid)
    img.pixels.foreach_set(rgba.ravel())
    img.update()
    img.pack()
    if is_data:
        color_spaces.mark_stored(img.colorspace_settings)
    else:
        color_spaces.mark_srgb(img.colorspace_settings)
    return img


def _extract_mesh_local_arrays(head_obj, *, strict_udim_1001: bool = False):
    """Extract local-space verts ``(N,3)``, faces, loop-tris ``(T,3)``, tri UVs ``(T,3,2)``, and skin tri mask."""
    me = head_obj.data
    nv = len(me.vertices)
    co = np.empty(nv * 3, dtype=np.float32)
    if me.shape_keys and "Basis" in me.shape_keys.key_blocks:
        me.shape_keys.key_blocks["Basis"].data.foreach_get("co", co)
    else:
        me.vertices.foreach_get("co", co)
    verts = co.reshape(nv, 3).astype(np.float64)

    faces = [tuple(int(vi) for vi in poly.vertices) for poly in me.polygons]
    me.calc_loop_triangles()
    nt = len(me.loop_triangles)
    tv = np.empty(nt * 3, dtype=np.int32)
    tl = np.empty(nt * 3, dtype=np.int32)
    me.loop_triangles.foreach_get("vertices", tv)
    me.loop_triangles.foreach_get("loops", tl)
    tris = tv.reshape(nt, 3)
    loops = tl.reshape(nt, 3)

    uv_layer = next((ul for ul in me.uv_layers if getattr(ul, "active_render", False)), None)
    if uv_layer is None:
        uv_layer = me.uv_layers.active or (me.uv_layers[0] if len(me.uv_layers) else None)
    has_uvs = uv_layer is not None and len(me.loops) > 0
    if has_uvs:
        all_uv = np.empty(len(me.loops) * 2, dtype=np.float32)
        uv_layer.data.foreach_get("uv", all_uv)
        tri_uvs = all_uv.reshape(-1, 2).astype(np.float64)[loops]
    else:
        tri_uvs = np.zeros((nt, 3, 2), dtype=np.float64)

    # Identify UDIM 1001 / material slot 0 skin triangles strictly (both U and V inside [0, 1])
    poly_idx = np.empty(nt, dtype=np.int32)
    me.loop_triangles.foreach_get("polygon_index", poly_idx)
    mat_idx = np.empty(len(me.polygons), dtype=np.int32)
    if len(me.polygons) > 0:
        me.polygons.foreach_get("material_index", mat_idx)
        skin_mat_mask = mat_idx[poly_idx] == 0
    else:
        skin_mat_mask = np.ones(nt, dtype=bool)
    uv_1001 = (
        has_uvs
        & (np.min(tri_uvs[:, :, 0], axis=1) >= -0.02)
        & (np.max(tri_uvs[:, :, 0], axis=1) <= 1.02)
        & (np.min(tri_uvs[:, :, 1], axis=1) >= -0.02)
        & (np.max(tri_uvs[:, :, 1], axis=1) <= 1.02)
    )
    # Require non-degenerate UV area on eligible triangles
    du1 = tri_uvs[:, 1, 0] - tri_uvs[:, 0, 0]
    dv1 = tri_uvs[:, 1, 1] - tri_uvs[:, 0, 1]
    du2 = tri_uvs[:, 2, 0] - tri_uvs[:, 0, 0]
    dv2 = tri_uvs[:, 2, 1] - tri_uvs[:, 0, 1]
    uv_area = 0.5 * np.abs(du1 * dv2 - dv1 * du2)
    uv_ok = uv_1001 & (uv_area > 1e-10)
    skin_tri_mask = skin_mat_mask & uv_ok
    if not np.any(skin_tri_mask) and not strict_udim_1001:
        skin_tri_mask = uv_ok if np.any(uv_ok) else np.ones(nt, dtype=bool)
    elif not np.any(skin_tri_mask) and strict_udim_1001:
        skin_tri_mask = uv_ok  # Still strictly requires valid non-degenerate UDIM 1001 UVs
    return verts, faces, tris, tri_uvs, skin_tri_mask


def _get_or_create_base_ref_verts(head_obj) -> np.ndarray:
    """Immutable muted ``_Angelo_Base_Ref`` shape key storing pre-slider vertices for non-template meshes."""
    me = head_obj.data
    nv = len(me.vertices)
    if me.shape_keys and BASE_REF_SHAPE_KEY in me.shape_keys.key_blocks:
        buf = np.empty(nv * 3, dtype=np.float32)
        me.shape_keys.key_blocks[BASE_REF_SHAPE_KEY].data.foreach_get("co", buf)
        return buf.reshape(nv, 3)

    # First slider edit on a non-template/custom mesh: snapshot current Basis permanently!
    buf = np.empty(nv * 3, dtype=np.float32)
    if me.shape_keys and "Basis" in me.shape_keys.key_blocks:
        me.shape_keys.key_blocks["Basis"].data.foreach_get("co", buf)
    else:
        me.vertices.foreach_get("co", buf)
        head_obj.shape_key_add(name="Basis", from_mix=False)
    ref_kb = head_obj.shape_key_add(name=BASE_REF_SHAPE_KEY, from_mix=False)
    ref_kb.data.foreach_set("co", buf)
    ref_kb.value = 0.0
    ref_kb.mute = True
    return buf.reshape(nv, 3)


def _child_eye_centers(scene, head_obj) -> tuple[np.ndarray, np.ndarray] | None:
    """Read local-space centers of ``_Eye_L`` / ``_Eye_R`` children if present (accurate frame on CC0 heads)."""
    if scene is None or head_obj is None:
        return None
    el = scene.objects.get(f"{head_obj.name}_Eye_L")
    er = scene.objects.get(f"{head_obj.name}_Eye_R")
    if el is not None and er is not None:
        return (
            np.array(tuple(float(c) for c in el.location), dtype=np.float64),
            np.array(tuple(float(c) for c in er.location), dtype=np.float64),
        )
    return None


def _resolve_base_head_geometry(head_obj, meta: dict[str, Any], *, pack_path=None, override_preset=None, override_params=None):
    """Deterministically reconstruct the pre-slider base vertices, faces & vgroups for ``head_obj``."""
    from .ops import _load_cc0_realistic_head_template

    nv = len(head_obj.data.vertices)
    schema = str(meta.get("schema") or "")
    preset = str(override_preset if override_preset is not None else meta.get("preset") or "NEUTRAL_ADULT").upper()
    params = dict(override_params if override_params is not None else (meta.get("params") or {}))
    params["preset"] = preset

    if schema == "CC0_HEAD_ANIMATION_REALISTIC":
        cc0 = _load_cc0_realistic_head_template()
        if cc0 is not None and len(cc0["verts"]) == nv:
            _pr, merged = merge_gnm_params(params, explicit_zero=True)
            base_v = apply_gnm_identity_params(cc0["verts"], merged)
            return base_v, cc0["faces"], None, cc0["neck_ring"], preset, merged, cc0.get("parts")

    # Try Google GNM v4.0 .npz pack only when schema matches GOOGLE_GNM_V4 / EXTERNAL_NPZ_PACK and vertex count matches
    if schema in ("GOOGLE_GNM_V4", "LEGACY_NPZ", ""):
        ext = load_external_gnm_npz(pack_path)
        if ext is not None and len(ext["verts_mean"]) == nv:
            _pr, merged = merge_gnm_params(params, explicit_zero=True)
            if ext.get("schema") == "GOOGLE_GNM_V4":
                base_v, _j = apply_gnm_identity_params(
                    ext["verts_mean"],
                    merged,
                    id_basis=ext.get("vertex_identity_basis"),
                    vgroups=ext.get("vgroups"),
                    joint_positions=ext.get("joint_positions"),
                    joint_id_basis=ext.get("joint_identity_basis"),
                )
                return base_v, ext["faces"], ext.get("vgroups"), ext.get("neck_ring", []), preset, merged, None
            base_v = apply_gnm_identity_params(ext["verts_mean"], merged)
            return base_v, ext["faces"], None, ext.get("neck_ring", []), preset, merged, None

    if schema in ("NUMPY_FALLBACK", ""):
        data = build_gnm_head_data(params, pack_path=pack_path, explicit_zero=True)
        if len(data["verts"]) == nv:
            return data["verts"], data["faces"], data.get("vgroups"), data.get("neck_ring", []), data["preset"], data["params"], None

    # Generic / GNM Body / custom mesh: use immutable _Angelo_Base_Ref shape key so edits NEVER compound!
    base_v = _get_or_create_base_ref_verts(head_obj)
    faces = [tuple(int(vi) for vi in poly.vertices) for poly in head_obj.data.polygons]
    return base_v.astype(np.float32), faces, None, meta.get("neck_ring", []), preset, params, None


def _apply_vertex_positions_and_shape_keys(head_obj, new_verts: np.ndarray) -> np.ndarray:
    """Update ``head_obj`` mesh vertices + all expression shape keys by exact delta (keeping ``_Angelo_Base_Ref`` immutable)."""
    nv = len(head_obj.data.vertices)
    old_co = np.empty((nv, 3), dtype=np.float32)
    if head_obj.data.shape_keys and "Basis" in head_obj.data.shape_keys.key_blocks:
        head_obj.data.shape_keys.key_blocks["Basis"].data.foreach_get("co", old_co.ravel())
    else:
        head_obj.data.vertices.foreach_get("co", old_co.ravel())
    nv_f32 = np.asarray(new_verts, dtype=np.float32)
    delta = nv_f32 - old_co
    head_obj.data.vertices.foreach_set("co", nv_f32.ravel())
    if head_obj.data.shape_keys and head_obj.data.shape_keys.key_blocks:
        buf = np.empty((nv, 3), dtype=np.float32)
        for kb in head_obj.data.shape_keys.key_blocks:
            if kb.name == BASE_REF_SHAPE_KEY:
                continue
            kb.data.foreach_get("co", buf.ravel())
            buf += delta
            kb.data.foreach_set("co", buf.ravel())
    head_obj.data.update()
    return delta


def refit_eye_rig_bones(head_obj, eye_l_delta: np.ndarray, eye_r_delta: np.ndarray) -> bool:
    """Shift ``Eye.L``/``Eye.R`` edit bones inside the head's Armature so gaze pivots track eye slider shifts cleanly."""
    if head_obj is None:
        return False
    dl = np.asarray(eye_l_delta, dtype=np.float64).reshape(3)
    dr = np.asarray(eye_r_delta, dtype=np.float64).reshape(3)
    if float(np.linalg.norm(dl)) <= 1e-6 and float(np.linalg.norm(dr)) <= 1e-6:
        return False
    arm_obj = head_obj.parent if (head_obj.parent is not None and head_obj.parent.type == "ARMATURE") else None
    if arm_obj is None:
        for mod in getattr(head_obj, "modifiers", ()):
            if mod.type == "ARMATURE" and mod.object is not None and mod.object.type == "ARMATURE":
                arm_obj = mod.object
                break
    if arm_obj is None or arm_obj.data is None:
        return False

    # Use Blender 5.3 edit_bones safely via temp_override (works in headless background & live UI without mode flicker)
    prev_active = None
    prev_mode = None
    try:
        vl = bpy.context.view_layer
        prev_active = vl.objects.active if vl is not None else None
        prev_mode = getattr(prev_active, "mode", "OBJECT") if prev_active is not None else "OBJECT"
        if prev_active is not None and prev_mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        if vl is not None:
            vl.objects.active = arm_obj
        bpy.ops.object.mode_set(mode="EDIT")
        ebones = arm_obj.data.edit_bones
        moved = False
        for cands, shift_v in (
            (("Eye.L", "eye.L", "LeftEye"), dl),
            (("Eye.R", "eye.R", "RightEye"), dr),
        ):
            if float(np.linalg.norm(shift_v)) <= 1e-6:
                continue
            eb = next((ebones[c] for c in cands if c in ebones), None)
            if eb is not None:
                v_shift = Vector((float(shift_v[0]), float(shift_v[1]), float(shift_v[2])))
                eb.head = eb.head + v_shift
                eb.tail = eb.tail + v_shift
                moved = True
        bpy.ops.object.mode_set(mode="OBJECT")
        if vl is not None and prev_active is not None and prev_active.name in bpy.data.objects:
            vl.objects.active = prev_active
            if prev_mode and prev_mode != "OBJECT":
                try:
                    bpy.ops.object.mode_set(mode=prev_mode)
                except Exception:
                    pass
        return moved
    except Exception:
        try:
            if bpy.context.active_object and bpy.context.active_object.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass
        return False


def _shift_eye_submeshes(scene, head_obj, eye_l_delta: np.ndarray, eye_r_delta: np.ndarray) -> None:
    """Keep CC0 eyeball submeshes AND armature eye bones aligned when millimeter eye sliders shift eye positions."""
    if float(np.linalg.norm(eye_l_delta)) > 1e-6:
        dl = Vector(tuple(float(c) for c in eye_l_delta))
        for sfx in ("_Eye_L", "_Iris_L"):
            eo = scene.objects.get(f"{head_obj.name}{sfx}")
            if eo is not None and (eo.parent is head_obj or eo.parent is head_obj.parent):
                eo.location = eo.location + dl
    if float(np.linalg.norm(eye_r_delta)) > 1e-6:
        dr = Vector(tuple(float(c) for c in eye_r_delta))
        for sfx in ("_Eye_R", "_Iris_R"):
            eo = scene.objects.get(f"{head_obj.name}{sfx}")
            if eo is not None and (eo.parent is head_obj or eo.parent is head_obj.parent):
                eo.location = eo.location + dr
    refit_eye_rig_bones(head_obj, eye_l_delta, eye_r_delta)


def _is_owned_facial_hair(head_obj, cand, owner_uid: str) -> bool:
    """Verify ``cand`` is a genuine facial-hair child owned by ``head_obj`` (never an unrelated or duplicated object!)."""
    if cand is None or cand.type not in ("CURVES", "MESH"):
        return False
    if cand.parent is not head_obj:
        return False
    raw_fh = cand.get(FACIAL_HAIR_META_PROP)
    if not (isinstance(raw_fh, str) and raw_fh.startswith("{")):
        return False
    try:
        fh_m = json.loads(raw_fh)
    except Exception:
        return False
    rec_owner = str(fh_m.get("owner_uid") or "").strip()
    if owner_uid and rec_owner and rec_owner != owner_uid:
        return False
    return True


def _find_facial_hair_object(scene, head_obj):
    meta = read_head_meta(head_obj)
    owner_uid = str(meta.get("owner_uid") or "").strip()
    fh = meta.get("facial_hair")
    if isinstance(fh, dict) and fh.get("object_name"):
        ob = scene.objects.get(str(fh["object_name"]))
        if _is_owned_facial_hair(head_obj, ob, owner_uid):
            return ob
    # Search direct children of head_obj with matching metadata (handles renamed objects safely)
    for child in getattr(head_obj, "children", ()):
        if _is_owned_facial_hair(head_obj, child, owner_uid):
            return child
    cand = scene.objects.get(f"{head_obj.name}{FACIAL_HAIR_OBJ_SUFFIX}")
    if _is_owned_facial_hair(head_obj, cand, owner_uid):
        return cand
    return None


def _write_rest_darboux_attrs(cd, verts: np.ndarray, anchor_vidx: np.ndarray, anchor_bary: np.ndarray) -> None:
    """Store per-curve rest Darboux frames so the live GN deformer preserves Curves Sculpt Mode combing in real time."""
    root, T, B, N = _darboux_frames(np.asarray(verts, dtype=np.float64), anchor_vidx, anchor_bary)
    for name, arr in (
        ("angelo_rest_o", root),
        ("angelo_rest_t1", T),
        ("angelo_rest_t2", B),
        ("angelo_rest_n", N),
    ):
        attr = cd.attributes.get(name) or cd.attributes.new(name, "FLOAT_VECTOR", "CURVE")
        attr.data.foreach_set("vector", arr.astype(np.float32).ravel())


def _ensure_live_curves_deformer(fh_obj, head_obj) -> bool:
    """Attach a live Geometry Nodes Darboux deformer on ``CURVES`` (deforms with expressions/rigs AND keeps live Sculpt combing)."""
    try:
        mod_name = "Angelo_FacialHair_Anchor"
        mod = fh_obj.modifiers.get(mod_name)
        if mod is None:
            mod = fh_obj.modifiers.new(name=mod_name, type="NODES")
        ng_name = f"Angelo_FH_Darboux_{head_obj.name[:24]}"
        ng = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
        ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        nodes, links = ng.nodes, ng.links

        n_in = nodes.new("NodeGroupInput")
        n_out = nodes.new("NodeGroupOutput")
        n_set = nodes.new("GeometryNodeSetPosition")
        links.new(n_in.outputs[0], n_set.inputs["Geometry"])
        links.new(n_set.outputs["Geometry"], n_out.inputs[0])

        # Sample evaluated head vertex positions at angelo_vidx0/1/2
        n_obj = nodes.new("GeometryNodeObjectInfo")
        n_obj.transform_space = "ORIGINAL"
        n_obj.inputs["Object"].default_value = head_obj
        n_pos_head = nodes.new("GeometryNodeInputPosition")

        def _sample_v(attr_name: str):
            na = nodes.new("GeometryNodeInputNamedAttribute")
            na.data_type = "INT"
            na.inputs["Name"].default_value = attr_name
            si = nodes.new("GeometryNodeSampleIndex")
            si.domain = "POINT"
            si.data_type = "FLOAT_VECTOR"
            links.new(n_obj.outputs["Geometry"], si.inputs["Geometry"])
            links.new(n_pos_head.outputs["Position"], si.inputs["Value"])
            links.new(na.outputs["Attribute"], si.inputs["Index"])
            return si.outputs["Value"]

        def _vec_attr(attr_name: str):
            na = nodes.new("GeometryNodeInputNamedAttribute")
            na.data_type = "FLOAT_VECTOR"
            na.inputs["Name"].default_value = attr_name
            return na.outputs["Attribute"]

        def _vmath(op_name: str, a, b=None, scale_sock=None):
            vm = nodes.new("ShaderNodeVectorMath")
            vm.operation = op_name
            links.new(a, vm.inputs[0])
            if b is not None:
                links.new(b, vm.inputs[1])
            if scale_sock is not None:
                links.new(scale_sock, vm.inputs["Scale"])
            return vm.outputs["Value"] if op_name == "DOT_PRODUCT" else vm.outputs[0]

        p0 = _sample_v("angelo_vidx0")
        p1 = _sample_v("angelo_vidx1")
        p2 = _sample_v("angelo_vidx2")

        # Evaluated triangle root & Darboux frame (t1, t2, nrm)
        sep_b = nodes.new("ShaderNodeSeparateXYZ")
        links.new(_vec_attr("angelo_bary"), sep_b.inputs["Vector"])
        r0 = _vmath("SCALE", p0, scale_sock=sep_b.outputs["X"])
        r1 = _vmath("SCALE", p1, scale_sock=sep_b.outputs["Y"])
        r2 = _vmath("SCALE", p2, scale_sock=sep_b.outputs["Z"])
        root = _vmath("ADD", _vmath("ADD", r0, r1), r2)

        e1 = _vmath("SUBTRACT", p1, p0)
        e2 = _vmath("SUBTRACT", p2, p0)
        t1 = _vmath("NORMALIZE", e1)
        nrm = _vmath("NORMALIZE", _vmath("CROSS_PRODUCT", e1, e2))
        t2 = _vmath("NORMALIZE", _vmath("CROSS_PRODUCT", nrm, t1))

        # Project live curve Position (including live Curves Sculpt Mode combing!) into rest Darboux frame
        n_pos_curve = nodes.new("GeometryNodeInputPosition")
        d_rest = _vmath("SUBTRACT", n_pos_curve.outputs["Position"], _vec_attr("angelo_rest_o"))
        lx = _vmath("DOT_PRODUCT", d_rest, _vec_attr("angelo_rest_t1"))
        ly = _vmath("DOT_PRODUCT", d_rest, _vec_attr("angelo_rest_t2"))
        lz = _vmath("DOT_PRODUCT", d_rest, _vec_attr("angelo_rest_n"))

        off_x = _vmath("SCALE", t1, scale_sock=lx)
        off_y = _vmath("SCALE", t2, scale_sock=ly)
        off_z = _vmath("SCALE", nrm, scale_sock=lz)
        final_pos = _vmath("ADD", root, _vmath("ADD", _vmath("ADD", off_x, off_y), off_z))
        links.new(final_pos, n_set.inputs["Position"])

        mod.node_group = ng
        return True
    except Exception:
        return False


def _ensure_surface_deform_for_mesh_strands(fh_obj, head_obj) -> bool:
    """Attach & bind a Blender ``SURFACE_DEFORM`` modifier on ``MESH_STRANDS`` so ribbons deform with expressions."""
    try:
        mod = fh_obj.modifiers.get("Angelo_FacialHair_SurfaceDeform")
        if mod is None:
            mod = fh_obj.modifiers.new(name="Angelo_FacialHair_SurfaceDeform", type="SURFACE_DEFORM")
        mod.target = head_obj
        mod.falloff = 4.0
        vl = bpy.context.view_layer
        prev_active = vl.objects.active if vl is not None else None
        if vl is not None:
            vl.objects.active = fh_obj
            vl.update()
        try:
            bpy.ops.object.surfacedeform_bind(modifier=mod.name)
        finally:
            if vl is not None and prev_active is not None and prev_active.name in bpy.data.objects:
                vl.objects.active = prev_active
        return bool(mod.is_bound)
    except Exception:
        return False


def refit_anchored_facial_hair(scene, head_obj, *, prev_head_verts: np.ndarray | None = None) -> dict[str, Any]:
    """Re-evaluate barycentric-anchored 3D facial hair strands safely, preserving manual Curves combing edits."""
    fh_obj = _find_facial_hair_object(scene, head_obj)
    if fh_obj is None or fh_obj.data is None:
        return {"refit": False, "strands_refit": 0}
    raw_fh = fh_obj.get(FACIAL_HAIR_META_PROP)
    fh_meta = json.loads(raw_fh) if isinstance(raw_fh, str) and raw_fh.startswith("{") else {}
    n_s = int(fh_meta.get("total_strands") or 0)
    seg = int(fh_meta.get("segments") or 6)
    if n_s <= 0:
        return {"refit": False, "strands_refit": 0}

    nv = len(head_obj.data.vertices)
    co = np.empty(nv * 3, dtype=np.float32)
    if head_obj.data.shape_keys and "Basis" in head_obj.data.shape_keys.key_blocks:
        head_obj.data.shape_keys.key_blocks["Basis"].data.foreach_get("co", co)
    else:
        head_obj.data.vertices.foreach_get("co", co)
    verts = co.reshape(nv, 3).astype(np.float64)

    if fh_obj.type == "CURVES":
        cd = fh_obj.data
        attrs = cd.attributes
        req_attrs = ("angelo_vidx0", "angelo_vidx1", "angelo_vidx2", "angelo_bary", "angelo_local_pos", "position")
        if not all(k in attrs for k in req_attrs):
            return {"refit": False, "strands_refit": 0, "reason": "missing_anchor_attributes"}
        # Bounds-check live curve & point counts so Sculpt Mode additions/deletions NEVER crash foreach_get!
        actual_curves = len(cd.curves)
        actual_points = len(cd.points)
        if actual_curves == 0 or actual_points == 0:
            return {"refit": False, "strands_refit": 0, "reason": "empty_curves"}
        if (
            len(attrs["angelo_vidx0"].data) != actual_curves
            or len(attrs["angelo_bary"].data) != actual_curves
            or len(attrs["angelo_local_pos"].data) != actual_points
            or actual_points != actual_curves * seg
        ):
            return {
                "refit": False,
                "strands_refit": 0,
                "reason": "sculpt_topology_changed",
                "actual_curves": actual_curves,
                "actual_points": actual_points,
            }
        v0 = np.empty(actual_curves, dtype=np.int32)
        v1 = np.empty(actual_curves, dtype=np.int32)
        v2 = np.empty(actual_curves, dtype=np.int32)
        bary = np.empty(actual_curves * 3, dtype=np.float32)
        loc = np.empty(actual_points * 3, dtype=np.float32)
        attrs["angelo_vidx0"].data.foreach_get("value", v0)
        attrs["angelo_vidx1"].data.foreach_get("value", v1)
        attrs["angelo_vidx2"].data.foreach_get("value", v2)
        attrs["angelo_bary"].data.foreach_get("vector", bary)
        attrs["angelo_local_pos"].data.foreach_get("vector", loc)
        vidx = np.column_stack((v0, v1, v2))
        if int(vidx.max()) >= nv or int(vidx.min()) < 0:
            return {"refit": False, "strands_refit": 0, "reason": "vertex_index_out_of_range"}

        bary_2d = bary.reshape(actual_curves, 3).astype(np.float64)
        loc_3d = loc.reshape(actual_curves, seg, 3).astype(np.float64)

        # Preserve manual combing edits made in Curves Sculpt Mode before transferring to the deformed head!
        if prev_head_verts is not None and len(prev_head_verts) == nv:
            cur_pos = np.empty(actual_points * 3, dtype=np.float32)
            attrs["position"].data.foreach_get("vector", cur_pos)
            cur_strands = cur_pos.reshape(actual_curves, seg, 3).astype(np.float64)
            expected_prev = refit_strands_from_anchors(prev_head_verts.astype(np.float64), vidx, bary_2d, loc_3d)
            if float(np.max(np.abs(cur_strands - expected_prev))) > 1e-4:
                # Re-encode local Darboux coordinates from artist's combed strands against prev_head_verts!
                loc_3d = encode_barycentric_anchors(
                    prev_head_verts.astype(np.float64),
                    cur_strands,
                    vidx,
                    bary_2d,
                )
                attrs["angelo_local_pos"].data.foreach_set("vector", loc_3d.reshape(-1, 3).astype(np.float32).ravel())

        new_strands = refit_strands_from_anchors(verts, vidx, bary_2d, loc_3d)
        attrs["position"].data.foreach_set("vector", new_strands.reshape(-1, 3).astype(np.float32).ravel())
        _write_rest_darboux_attrs(cd, verts, vidx, bary_2d)
        cd.update_tag()
        return {"refit": True, "object_name": fh_obj.name, "output_mode": "CURVES", "strands_refit": actual_curves}

    if fh_obj.type == "MESH" and fh_meta.get("output_mode") == "MESH_STRANDS":
        vidx_raw = fh_meta.get("anchor_vidx")
        bary_raw = fh_meta.get("anchor_bary")
        loc_raw = fh_meta.get("local_offsets")
        rad_raw = fh_meta.get("strand_radii")
        if not (vidx_raw and bary_raw and loc_raw and rad_raw):
            return {"refit": False, "strands_refit": 0}
        vidx = np.asarray(vidx_raw, dtype=np.int32)
        if len(vidx) == 0 or int(vidx.max()) >= nv or int(vidx.min()) < 0:
            return {"refit": False, "strands_refit": 0}
        new_strands = refit_strands_from_anchors(
            verts, vidx, np.asarray(bary_raw, dtype=np.float64), np.asarray(loc_raw, dtype=np.float64),
        )
        m_verts, _m_quads, _m_uvs = build_strand_ribbon_mesh(
            new_strands, np.asarray(rad_raw, dtype=np.float64), head_center=np.mean(verts, axis=0),
        )
        if len(m_verts) == len(fh_obj.data.vertices):
            fh_obj.data.vertices.foreach_set("co", m_verts.ravel())
            fh_obj.data.update()
            return {"refit": True, "object_name": fh_obj.name, "output_mode": "MESH_STRANDS", "strands_refit": len(vidx)}
    return {"refit": False, "strands_refit": 0}


def bake_head_skin_pbr(
    context,
    scene,
    head_obj,
    p: dict[str, Any],
    *,
    solved_views: list[dict[str, Any]] | None = None,
    t0: float | None = None,
) -> dict[str, Any]:
    """Bake 4-map relightable skin PBR (Base Color, Normal, Roughness, AO) on UDIM 1001 from 1-5 photos."""
    t_start = time.perf_counter() if t0 is None else t0
    meta = read_head_meta(head_obj)
    owner_uid = ensure_head_owner_uid(scene, head_obj, meta)

    # Reuse persisted GLR calibrated cameras when standalone BAKE_SKIN_PBR re-bakes the same portrait photos!
    effective_solved_views = solved_views if solved_views else meta.get("calibrated_views")

    photo_paths = collect_photo_paths(p)
    if not photo_paths and effective_solved_views:
        photo_paths = [str(v.get("filepath") or "").strip() for v in effective_solved_views if v.get("accepted", True) and v.get("filepath")]
    if not photo_paths:
        return make_error_receipt(
            "gnm_head_studio", "PHOTO_REQUIRED",
            "BAKE_SKIN_PBR requires at least one portrait image in photo_path or photo_paths.",
            field="photo_path",
        )

    photos_rgb: list[np.ndarray] = []
    valid_paths: list[str] = []
    skipped_photos: list[str] = []
    try:
        for idx, fp in enumerate(photo_paths):
            try:
                rgb = _load_image_rgb(fp)
            except RefusalError:
                if idx == 0:
                    raise
                skipped_photos.append(fp)
                continue
            photos_rgb.append(rgb)
            valid_paths.append(fp)
    except RefusalError as exc:
        return make_error_receipt("gnm_head_studio", exc.code or "IO_ERROR", str(exc), field="photo_path")

    verts, _faces, tris, tri_uvs, skin_tri_mask = _extract_mesh_local_arrays(head_obj, strict_udim_1001=True)
    if len(tris) == 0:
        return make_error_receipt("gnm_head_studio", "VALIDATION", f"Head '{head_obj.name}' has no triangles.", field="head_name")
    if not np.any(skin_tri_mask):
        return make_error_receipt(
            "gnm_head_studio", "NO_VALID_SKIN_UVS",
            f"Head '{head_obj.name}' has no non-degenerate UDIM 1001 skin UVs. Unwrap skin onto tile [0..1] first.",
            field="head_name",
        )

    # Resolve GNM vertex groups if available for anatomical ear/lip/nose/eye-socket PBR zoning
    vgroups = None
    ext = load_external_gnm_npz(p.get("pack_path"))
    if ext is not None and ext.get("schema") == "GOOGLE_GNM_V4" and len(ext["verts_mean"]) == len(verts):
        vgroups = ext.get("vgroups")

    # Build per-view cameras using cross-platform normalized path matching (Windows case/slash safe, zero mis-pairing!)
    cameras: list[dict[str, Any]] = []
    cam_source = "pnp_fallback"
    if effective_solved_views:
        by_norm = {
            _norm_path_key(str(v.get("filepath") or "")): v
            for v in effective_solved_views
            if v.get("accepted", True) and v.get("filepath")
        }
        matched_cams = []
        matched_rgbs = []
        exact_len_match = len(valid_paths) == len(effective_solved_views) and not skipped_photos
        for idx, (fp, rgb) in enumerate(zip(valid_paths, photos_rgb)):
            sv = by_norm.get(_norm_path_key(fp))
            if sv is None and exact_len_match and effective_solved_views[idx].get("accepted", True):
                sv = effective_solved_views[idx]
            if sv is not None and sv.get("R_gnm") is not None and sv.get("tvec") is not None:
                cam_bl = gnm_camera_to_blender_camera(
                    sv["R_gnm"], sv["tvec"],
                    float(sv.get("focal_px") or 900.0),
                    float(sv.get("cx") or (0.5 * rgb.shape[1])),
                    float(sv.get("cy") or (0.5 * rgb.shape[0])),
                    int(rgb.shape[1]), int(rgb.shape[0]),
                )
                cam_bl["yaw_deg"] = float(sv.get("yaw_deg") or 0.0)
                matched_cams.append(cam_bl)
                matched_rgbs.append(rgb)
        if matched_cams:
            cameras = matched_cams
            photos_rgb = matched_rgbs
            cam_source = "glr_multiview"

    if not cameras:
        shapes = [(int(im.shape[0]), int(im.shape[1])) for im in photos_rgb]
        yaws = list(p.get("view_yaws_deg") or ()) or None
        lms = p.get("landmarks_2d") or None
        cameras, _lm3 = estimate_multiview_fallback_cameras(verts, shapes, landmarks_2d=lms, view_yaws_deg=yaws)

    res = int(p.get("pbr_resolution", 1024))
    # Stable per-head PBR skin seed independent of facial_hair_seed!
    pbr_seed = int(int(owner_uid[:8], 16) % 100000) if owner_uid else 19
    try:
        pbr = synthesize_multiview_skin_pbr(
            verts,
            tris,
            tri_uvs,
            photos_rgb,
            cameras,
            resolution=res,
            vgroups=vgroups,
            skin_tri_mask=skin_tri_mask,
            delight_strength=float(p.get("delight_strength", 0.78)),
            specular_removal=float(p.get("specular_removal", 0.85)),
            pore_strength=float(p.get("pore_strength", 0.65)),
            ao_strength=float(p.get("ao_strength", 0.45)),
            skin_roughness=float(p.get("skin_roughness", 0.50)),
            lip_roughness=float(p.get("lip_roughness", 0.33)),
            seed=pbr_seed,
        )
    except ValueError as exc:
        return make_error_receipt("gnm_head_studio", "PBR_BAKE_FAILED", str(exc), field="head_name")

    # Refuse zero-coverage bakes BEFORE touching existing head images or materials!
    if int(pbr.get("views_used", 0)) < 1 or float(pbr.get("observed_uv_frac", 0.0)) < 0.01:
        return make_error_receipt(
            "gnm_head_studio", "ZERO_PHOTO_COVERAGE",
            "Portrait projection produced zero visible skin coverage on UDIM 1001; existing material preserved.",
            field="photo_path",
        )

    # Collision-safe per-head stem using owner UID suffix so two long/duplicated heads never clobber each other!
    stem = f"{head_obj.name[:28]}_{owner_uid[:6]}_SkinPBR"
    img_a = _create_packed_image(f"{stem}_BaseColor", pbr["albedo_srgb"], is_data=False, owner_uid=owner_uid)
    img_n = _create_packed_image(f"{stem}_Normal", pbr["normal_gl"], is_data=True, owner_uid=owner_uid)
    img_r = _create_packed_image(f"{stem}_Roughness", pbr["roughness"], is_data=True, owner_uid=owner_uid)
    img_ao = _create_packed_image(f"{stem}_AO", pbr["ao"], is_data=True, owner_uid=owner_uid)
    mat = ensure_pbr_skin_material(
        f"{stem}_Mat", img_a, img_n, img_r, img_ao,
        ao_strength=float(p.get("ao_strength", 0.45)),
        owner_uid=owner_uid,
    )

    created_imgs = [img_a, img_n, img_r, img_ao]
    if hasattr(context, "track_id"):
        for im in created_imgs:
            context.track_id(im)
        context.track_id(mat)
    if hasattr(context, "extras"):
        context.extras.setdefault("v330_keep_images", []).extend(im.name for im in created_imgs)

    if len(head_obj.data.materials) == 0:
        head_obj.data.materials.append(mat)
    else:
        head_obj.data.materials[0] = mat

    pbr_meta = {
        "material": mat.name,
        "resolution": int(pbr["resolution"]),
        "camera_source": cam_source,
        "views_used": int(pbr["views_used"]),
        "visible_uv_frac": float(pbr["visible_uv_frac"]),
        "observed_uv_frac": float(pbr["observed_uv_frac"]),
        "synthesized_uv_frac": float(pbr["synthesized_uv_frac"]),
        "side_contrib_frac": float(pbr["side_contrib_frac"]),
        "fine_skin_std": float(pbr["fine_skin_std"]),
        "images": {
            "base_color": img_a.name,
            "normal": img_n.name,
            "roughness": img_r.name,
            "ao": img_ao.name,
        },
        "packed": all(im.packed_file is not None for im in created_imgs),
        "photo_count": len(valid_paths),
        "skipped_photos": skipped_photos,
    }
    meta["pbr_maps"] = pbr_meta
    if solved_views:
        meta["calibrated_views"] = solved_views
    write_head_meta(head_obj, meta)

    return make_success_receipt(
        "gnm_head_studio",
        changed=[{"name": head_obj.name, "type": "OBJECT"}],
        checks=[
            {"name": "pbr_maps_packed", "actual": pbr_meta["packed"], "passed": bool(pbr_meta["packed"])},
            {"name": "views_projected", "actual": pbr_meta["views_used"], "passed": pbr_meta["views_used"] >= 1},
            {"name": "observed_skin_coverage", "actual": pbr_meta["observed_uv_frac"], "passed": pbr_meta["observed_uv_frac"] >= 0.05},
        ],
        elapsed_ms=(time.perf_counter() - t_start) * 1000.0,
        details={"head_name": head_obj.name, **pbr_meta},
    )


def apply_head_sliders_mm(context, scene, head_obj, p: dict[str, Any], *, t0: float) -> dict[str, Any]:
    """Apply millimeter anatomical sliders + coupled ``keep_sliders`` solve + versioned snapshot + hair refit."""
    meta = read_head_meta(head_obj)
    ensure_head_owner_uid(scene, head_obj, meta)
    prev_sliders = dict(meta.get("sliders_mm") or {})
    raw_sliders = p.get("sliders_mm")
    relative = bool(p.get("relative", False))
    try:
        next_sliders = validate_sliders_mm(raw_sliders, base_values=prev_sliders, relative=relative)
        # Non-relative update merges supplied slider keys onto existing sliders unless sliders_mm == {} (explicit reset!)
        if not relative and isinstance(raw_sliders, dict) and len(raw_sliders) == 0:
            next_sliders = {}
        # Persist existing pin set when keep_sliders is omitted, allow explicit list/empty list override
        raw_keep = p.get("keep_sliders")
        keep_list = validate_keep_sliders(raw_keep) if raw_keep is not None else list(meta.get("keep_sliders") or ())
    except ValueError as exc:
        return make_error_receipt("gnm_head_studio", "VALIDATION", str(exc), field="sliders_mm")

    # Snapshot current head verts before edit so refit_anchored_facial_hair preserves artist combing!
    nv = len(head_obj.data.vertices)
    prev_co = np.empty(nv * 3, dtype=np.float32)
    if head_obj.data.shape_keys and "Basis" in head_obj.data.shape_keys.key_blocks:
        head_obj.data.shape_keys.key_blocks["Basis"].data.foreach_get("co", prev_co)
    else:
        head_obj.data.vertices.foreach_get("co", prev_co)
    prev_head_verts = prev_co.reshape(nv, 3)

    base_v, faces, vgroups, neck_ring, preset, merged_params, _cc0_parts = _resolve_base_head_geometry(
        head_obj, meta, pack_path=p.get("pack_path"),
    )
    prev_eye_l = np.asarray(meta.get("eye_l_shift_m") or (0.0, 0.0, 0.0), dtype=np.float32)
    prev_eye_r = np.asarray(meta.get("eye_r_shift_m") or (0.0, 0.0, 0.0), dtype=np.float32)
    # Subtract previous eye shifts to recover base eye centers for accurate CC0 framing
    raw_eye_ctrs = _child_eye_centers(scene, head_obj)
    base_eye_ctrs = (
        (raw_eye_ctrs[0] - prev_eye_l.astype(np.float64), raw_eye_ctrs[1] - prev_eye_r.astype(np.float64))
        if raw_eye_ctrs is not None
        else None
    )

    # Preserve previously achieved nonzero measurements for pinned controls instead of zeroing them out!
    edited_keys = set(validate_sliders_mm(raw_sliders).keys()) if isinstance(raw_sliders, dict) else set()
    keep_targets = {k: float(prev_sliders.get(k, 0.0)) for k in keep_list if k not in edited_keys}
    solve_sliders = {k: v for k, v in next_sliders.items() if k not in keep_targets}

    solved = apply_millimeter_sliders(
        base_v,
        solve_sliders,
        keep_sliders=keep_list,
        keep_targets_mm=keep_targets,
        faces=faces,
        vgroups=vgroups,
        eye_centers=base_eye_ctrs,
    )
    _apply_vertex_positions_and_shape_keys(head_obj, solved["verts"])
    if not meta.get("pbr_maps"):
        paint_anatomical_skin_tint(head_obj.data, solved["verts"], preset=preset, vgroups=vgroups)

    new_eye_l = np.asarray(solved["eye_l_delta"], dtype=np.float32)
    new_eye_r = np.asarray(solved["eye_r_delta"], dtype=np.float32)
    _shift_eye_submeshes(scene, head_obj, new_eye_l - prev_eye_l, new_eye_r - prev_eye_r)

    hair_refit = refit_anchored_facial_hair(scene, head_obj, prev_head_verts=prev_head_verts)

    label = str(p.get("snapshot_label") or "").strip()
    if not label:
        keys_preview = ", ".join(list(next_sliders.keys())[:3]) if next_sliders else "Reset sliders"
        label = f"Sliders: {keys_preview}"[:64]

    history = list(meta.get("history") or [])
    if not history:
        history, _ = append_history_snapshot(
            [], label="Base Head", preset=preset, params=merged_params, sliders_mm={}, max_delta_mm=0.0,
        )
    history, entry = append_history_snapshot(
        history,
        label=label,
        preset=preset,
        params=merged_params,
        sliders_mm=next_sliders,
        keep_sliders=keep_list,
        max_delta_mm=solved["max_vertex_shift_mm"],
    )

    meta.update({
        "preset": preset,
        "params": merged_params,
        "neck_ring": neck_ring,
        "sliders_mm": next_sliders,
        "keep_sliders": keep_list,
        "eye_l_shift_m": [round(float(c), 6) for c in new_eye_l.tolist()],
        "eye_r_shift_m": [round(float(c), 6) for c in new_eye_r.tolist()],
        "history": history,
        "active_version": entry["version_id"],
    })
    write_head_meta(head_obj, meta)

    changed = [{"name": head_obj.name, "type": "OBJECT"}]
    if hair_refit.get("refit") and hair_refit.get("object_name"):
        changed.append({"name": str(hair_refit["object_name"]), "type": "OBJECT"})

    return make_success_receipt(
        "gnm_head_studio",
        changed=changed,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        details={
            "head_name": head_obj.name,
            "version_id": entry["version_id"],
            "history_count": len(history),
            "applied_sliders_mm": next_sliders,
            "achieved_mm": solved["achieved_mm"],
            "keep_drift_mm": solved["keep_drift_mm"],
            "max_vertex_shift_mm": solved["max_vertex_shift_mm"],
            "sharpness_guarded": solved["sharpness_guarded"],
            "facial_hair_refit": hair_refit,
        },
    )


def revert_head_history(context, scene, head_obj, p: dict[str, Any], *, t0: float) -> dict[str, Any]:
    """Restore any non-destructive revision snapshot (``v001``, stepped ``PREV``, ``BASE``, etc.) & refit facial hair."""
    meta = read_head_meta(head_obj)
    ensure_head_owner_uid(scene, head_obj, meta)
    history = list(meta.get("history") or [])
    if not history:
        return make_error_receipt(
            "gnm_head_studio", "NO_HISTORY",
            f"Head '{head_obj.name}' has no recorded edit history.",
            field="version_id",
        )
    target = resolve_history_version(
        history,
        p.get("version_id") or "PREV",
        active_version=meta.get("active_version"),
    )
    if target is None:
        return make_error_receipt(
            "gnm_head_studio", "VERSION_NOT_FOUND",
            f"Version '{p.get('version_id')}' not found in head history ({[h.get('version_id') for h in history]}).",
            field="version_id",
        )

    nv = len(head_obj.data.vertices)
    prev_co = np.empty(nv * 3, dtype=np.float32)
    if head_obj.data.shape_keys and "Basis" in head_obj.data.shape_keys.key_blocks:
        head_obj.data.shape_keys.key_blocks["Basis"].data.foreach_get("co", prev_co)
    else:
        head_obj.data.vertices.foreach_get("co", prev_co)
    prev_head_verts = prev_co.reshape(nv, 3)

    tgt_preset = str(target.get("preset") or meta.get("preset") or "NEUTRAL_ADULT")
    tgt_params = dict(target.get("params") or {})
    tgt_sliders = dict(target.get("sliders_mm") or {})
    tgt_keep = list(target.get("keep_sliders") or [])

    base_v, faces, vgroups, neck_ring, preset, merged_params, cc0_parts = _resolve_base_head_geometry(
        head_obj, meta, pack_path=p.get("pack_path"), override_preset=tgt_preset, override_params=tgt_params,
    )
    prev_eye_l = np.asarray(meta.get("eye_l_shift_m") or (0.0, 0.0, 0.0), dtype=np.float32)
    prev_eye_r = np.asarray(meta.get("eye_r_shift_m") or (0.0, 0.0, 0.0), dtype=np.float32)
    raw_eye_ctrs = _child_eye_centers(scene, head_obj)
    base_eye_ctrs = (
        (raw_eye_ctrs[0] - prev_eye_l.astype(np.float64), raw_eye_ctrs[1] - prev_eye_r.astype(np.float64))
        if raw_eye_ctrs is not None
        else None
    )

    solved = apply_millimeter_sliders(
        base_v, tgt_sliders, keep_sliders=tgt_keep, faces=faces, vgroups=vgroups, eye_centers=base_eye_ctrs,
    )
    _apply_vertex_positions_and_shape_keys(head_obj, solved["verts"])
    if not meta.get("pbr_maps"):
        paint_anatomical_skin_tint(head_obj.data, solved["verts"], preset=preset, vgroups=vgroups)

    new_eye_l = np.asarray(solved["eye_l_delta"], dtype=np.float32)
    new_eye_r = np.asarray(solved["eye_r_delta"], dtype=np.float32)
    # On CC0 heads, also reset base eye centers for the reverted identity preset before applying slider offsets
    if cc0_parts:
        hw_s = 1.0 + 0.10 * float(merged_params.get("head_width", 0.0)) + 0.035 * float(merged_params.get("gender_spectrum", 0.0))
        for key, sfx, d_eye in (
            ("sclera.L", "_Eye_L", new_eye_l),
            ("sclera.R", "_Eye_R", new_eye_r),
            ("iris.L", "_Iris_L", new_eye_l),
            ("iris.R", "_Iris_R", new_eye_r),
        ):
            eo = scene.objects.get(f"{head_obj.name}{sfx}")
            if eo is not None and key in cc0_parts and (eo.parent is head_obj or eo.parent is head_obj.parent):
                c = cc0_parts[key]["center"].copy()
                c[0] *= hw_s
                eo.location = Vector((float(c[0] + d_eye[0]), float(c[1] + d_eye[1]), float(c[2] + d_eye[2])))
        refit_eye_rig_bones(head_obj, new_eye_l - prev_eye_l, new_eye_r - prev_eye_r)
    else:
        _shift_eye_submeshes(scene, head_obj, new_eye_l - prev_eye_l, new_eye_r - prev_eye_r)

    hair_refit = refit_anchored_facial_hair(scene, head_obj, prev_head_verts=prev_head_verts)

    meta.update({
        "preset": preset,
        "params": merged_params,
        "neck_ring": neck_ring,
        "sliders_mm": tgt_sliders,
        "keep_sliders": tgt_keep,
        "eye_l_shift_m": [round(float(c), 6) for c in new_eye_l.tolist()],
        "eye_r_shift_m": [round(float(c), 6) for c in new_eye_r.tolist()],
        "active_version": target["version_id"],
    })
    write_head_meta(head_obj, meta)

    changed = [{"name": head_obj.name, "type": "OBJECT"}]
    if hair_refit.get("refit") and hair_refit.get("object_name"):
        changed.append({"name": str(hair_refit["object_name"]), "type": "OBJECT"})
    return make_success_receipt(
        "gnm_head_studio",
        changed=changed,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        details={
            "head_name": head_obj.name,
            "reverted_to": target["version_id"],
            "label": target.get("label", ""),
            "sliders_mm": tgt_sliders,
            "history_count": len(history),
            "facial_hair_refit": hair_refit,
        },
    )


def inspect_head_state(scene, head_obj, *, t0: float) -> dict[str, Any]:
    """Read-only live-verified head telemetry: topology, sliders_mm, history, PBR maps & facial hair."""
    meta = read_head_meta(head_obj)
    nv = len(head_obj.data.vertices)
    fh_obj = _find_facial_hair_object(scene, head_obj)
    fh_info = None
    if fh_obj is not None:
        raw_fh = fh_obj.get(FACIAL_HAIR_META_PROP)
        fh_m = json.loads(raw_fh) if isinstance(raw_fh, str) and raw_fh.startswith("{") else {}
        anchors_valid = True
        if fh_obj.type == "CURVES" and fh_obj.data is not None:
            attrs = fh_obj.data.attributes
            anchors_valid = all(k in attrs for k in ("angelo_vidx0", "angelo_bary", "angelo_local_pos"))
        fh_info = {
            "object_name": fh_obj.name,
            "object_type": fh_obj.type,
            "preset": fh_m.get("preset", ""),
            "output_mode": fh_m.get("output_mode", fh_obj.type),
            "total_strands": int(fh_m.get("total_strands") or 0),
            "region_counts": fh_m.get("region_counts") or {},
            "anchors_valid": bool(anchors_valid),
            "live_deformer": bool(
                fh_obj.modifiers.get("Angelo_FacialHair_Anchor")
                or fh_obj.modifiers.get("Angelo_FacialHair_SurfaceDeform")
            ),
        }

    # Live-verify recorded PBR material & packed images instead of trusting stale metadata blindly
    pbr_meta = meta.get("pbr_maps")
    pbr_live = None
    if isinstance(pbr_meta, dict):
        mat_name = str(pbr_meta.get("material") or "")
        cur_mat0 = head_obj.data.materials[0].name if len(head_obj.data.materials) and head_obj.data.materials[0] else ""
        imgs_dict = pbr_meta.get("images") or {}
        imgs_present = all(bpy.data.images.get(str(nm)) is not None for nm in imgs_dict.values()) if imgs_dict else False
        imgs_packed = all(
            (bpy.data.images.get(str(nm)) is not None and bpy.data.images.get(str(nm)).packed_file is not None)
            for nm in imgs_dict.values()
        ) if imgs_dict else False
        pbr_live = {
            **pbr_meta,
            "material_attached": bool(mat_name and cur_mat0 == mat_name),
            "images_present": bool(imgs_present),
            "packed": bool(imgs_packed),
        }

    # Live-verify face animation & stabilization state (read-only)
    face_anim_state = None
    try:
        from ..mocap_studio.blender.apply import clean_face_mesh_action, inspect_face_smoothing_state
        st_face = inspect_face_smoothing_state(head_obj)
        if st_face.get("has_animation"):
            chk_face = clean_face_mesh_action(scene, head_obj, check_only=True)
            face_anim_state = {
                **st_face,
                "jitter_rms": float(chk_face.get("jitter_rms", 0.0)),
                "blink_peaks_total": int(chk_face.get("blink_peaks_total", 0)),
                "channels": int(chk_face.get("channels", 0)),
                "frames": chk_face.get("frames", [0, 0]),
            }
        else:
            face_anim_state = st_face
    except Exception:
        face_anim_state = None

    return make_success_receipt(
        "gnm_head_studio",
        scene_changed=False,
        undo_steps=0,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        details={
            "head_name": head_obj.name,
            "owner_uid": str(meta.get("owner_uid") or ""),
            "vertex_count": nv,
            "polygon_count": len(head_obj.data.polygons),
            "tier": meta.get("tier", "UNKNOWN"),
            "schema": meta.get("schema", "UNKNOWN"),
            "preset": meta.get("preset", "NEUTRAL_ADULT"),
            **({"face_animation": face_anim_state} if face_anim_state is not None else {}),
            "params": meta.get("params") or {},
            "has_identity_beta": bool((meta.get("params") or {}).get("identity_beta")),
            "calibrated_views_count": len(meta.get("calibrated_views") or ()),
            "sliders_mm": meta.get("sliders_mm") or {},
            "keep_sliders": meta.get("keep_sliders") or [],
            "active_version": meta.get("active_version") or "v001",
            "history": meta.get("history") or [],
            "pbr_maps": pbr_live,
            "facial_hair": fh_info,
            "udim_tiles": list((meta.get("udim_tiles") or UDIM_TILES).keys()),
        },
    )


def list_sliders_receipt(scene, head_obj, *, t0: float) -> dict[str, Any]:
    """Read-only 31-slider millimeter catalog (plus current values & history when ``head_obj`` exists)."""
    det = slider_catalog_summary()
    if head_obj is not None and head_obj.type == "MESH":
        meta = read_head_meta(head_obj)
        det["head_name"] = head_obj.name
        det["current_sliders_mm"] = meta.get("sliders_mm") or {}
        det["keep_sliders"] = meta.get("keep_sliders") or []
        det["active_version"] = meta.get("active_version") or "v001"
        det["history"] = [
            {"version_id": h.get("version_id"), "label": h.get("label"), "max_delta_mm": h.get("max_delta_mm", 0.0)}
            for h in (meta.get("history") or [])
        ]
    return make_success_receipt(
        "gnm_head_studio",
        scene_changed=False,
        undo_steps=0,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        details=det,
    )


def _remove_facial_hair_object(old) -> str | None:
    if old is None:
        return None
    removed_name = old.name
    data_blk = old.data
    obs_type = old.type
    # Also clean up owned Geometry Nodes deformer tree if single-user
    gn_trees = []
    for mod in getattr(old, "modifiers", ()):
        if mod.type == "NODES" and getattr(mod, "node_group", None) is not None and mod.node_group.name.startswith("Angelo_FH_Darboux_"):
            gn_trees.append(mod.node_group)
    bpy.data.objects.remove(old, do_unlink=True)
    if data_blk is not None and getattr(data_blk, "users", 1) == 0:
        if obs_type == "CURVES":
            bpy.data.hair_curves.remove(data_blk)
        elif obs_type == "MESH":
            bpy.data.meshes.remove(data_blk)
    for ng in gn_trees:
        if getattr(ng, "users", 1) == 0:
            try:
                bpy.data.node_groups.remove(ng)
            except Exception:
                pass
    return removed_name


def _remove_existing_facial_hair(scene, head_obj) -> str | None:
    old = _find_facial_hair_object(scene, head_obj)
    if old is None:
        return None
    removed_name = _remove_facial_hair_object(old)
    meta = read_head_meta(head_obj)
    meta.pop("facial_hair", None)
    write_head_meta(head_obj, meta)
    return removed_name


def _build_strand_mesh_material(name: str, base_rgb: tuple[float, float, float], *, owner_uid: str | None = None, use_vertex_color: bool = True):
    existing = bpy.data.materials.get(name)
    if existing is not None:
        rec_owner = str(existing.get("angelo_gnm_owner_uid", "") or "")
        if owner_uid and rec_owner and rec_owner != str(owner_uid):
            mat = bpy.data.materials.new(name)
        elif owner_uid and not rec_owner and existing.users > 0:
            mat = bpy.data.materials.new(name)
        else:
            mat = existing
    else:
        mat = bpy.data.materials.new(name)
    if owner_uid:
        mat["angelo_gnm_owner_uid"] = str(owner_uid)
    mat.use_nodes = True
    # Double-sided glTF ribbon visibility!
    if hasattr(mat, "use_backface_culling"):
        mat.use_backface_culling = False
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (420, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (120, 0)
    bsdf.inputs["Base Color"].default_value = (float(base_rgb[0]), float(base_rgb[1]), float(base_rgb[2]), 1.0)
    if use_vertex_color:
        vc = nt.nodes.new("ShaderNodeVertexColor")
        vc.layer_name = "COLOR_0"
        vc.location = (-180, 120)
        nt.links.new(vc.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.42
    if "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = 0.35
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def groom_head_facial_hair(context, scene, head_obj, p: dict[str, Any], *, t0: float) -> dict[str, Any]:
    """Generate, update, or remove standalone barycentric-anchored 3D eyebrows/eyelashes/mustache/beard/stubble."""
    meta = read_head_meta(head_obj)
    owner_uid = ensure_head_owner_uid(scene, head_obj, meta)
    preset = str(p.get("facial_hair_preset") or "BROWS_LASHES").upper()
    if bool(p.get("remove_facial_hair", False)) or preset == "NONE":
        removed = _remove_existing_facial_hair(scene, head_obj)
        return make_success_receipt(
            "gnm_head_studio",
            changed=[{"name": head_obj.name, "type": "OBJECT"}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"head_name": head_obj.name, "removed": removed, "total_strands": 0, "preset": "NONE"},
        )

    verts, faces, _tris, _uvs, _sm = _extract_mesh_local_arrays(head_obj)
    vgroups = None
    ext = load_external_gnm_npz(p.get("pack_path"))
    if ext is not None and ext.get("schema") == "GOOGLE_GNM_V4" and len(ext["verts_mean"]) == len(verts):
        vgroups = ext.get("vgroups")

    gen = generate_anchored_facial_hair(
        verts,
        faces,
        vgroups=vgroups,
        preset=preset,
        region_overrides=p.get("facial_hair_regions"),
        global_color=p.get("facial_hair_color"),
        segments=6,
        seed=int(p.get("facial_hair_seed", 23)),
    )

    # Validate non-empty generation BEFORE removing any existing groom (atomic swap!)
    n_s = int(gen["total_strands"])
    seg = int(gen["segments"])
    if n_s == 0:
        return make_error_receipt(
            "gnm_head_studio",
            "NO_HAIR_REGIONS",
            f"No eligible facial-hair skin regions were found on '{head_obj.name}' for preset '{preset}'; existing groom preserved.",
            field="facial_hair_preset",
        )

    prev_fh = _find_facial_hair_object(scene, head_obj)
    out_mode = str(p.get("facial_hair_output") or "CURVES").upper()
    fh_name = f"{head_obj.name}{FACIAL_HAIR_OBJ_SUFFIX}"
    base_col = tuple(float(c) for c in np.mean(gen["strand_colors"], axis=0).tolist())
    live_deformer = False

    if out_mode == "MESH_STRANDS":
        m_verts, m_quads, m_uvs = build_strand_ribbon_mesh(
            gen["strands"], gen["strand_radii"], head_center=np.mean(verts, axis=0),
        )
        me = bpy.data.meshes.new(f"{fh_name}_Mesh")
        me.from_pydata(m_verts.tolist(), [], m_quads.tolist())
        me.update()
        uv_layer = me.uv_layers.new(name="UVMap")
        if len(me.loops) > 0:
            loop_v = np.empty(len(me.loops), dtype=np.int32)
            me.loops.foreach_get("vertex_index", loop_v)
            uv_layer.data.foreach_set("uv", m_uvs[loop_v].ravel())
        # Per-region/per-strand COLOR_0 vertex color attribute so GLB ribbons keep dark lashes vs beard tone!
        if len(me.vertices) == n_s * seg * 2:
            v_cols = np.ones((n_s, seg * 2, 4), dtype=np.float32)
            v_cols[:, :, :3] = np.clip(gen["strand_colors"], 0.0, 1.0).astype(np.float32)[:, None, :]
            col_a = me.color_attributes.new(name="COLOR_0", type="FLOAT_COLOR", domain="POINT")
            col_a.data.foreach_set("color", v_cols.reshape(-1, 4).ravel())
        for poly in me.polygons:
            poly.use_smooth = True
        mat = _build_strand_mesh_material(f"{fh_name}_{owner_uid[:6]}_Mat", base_col, owner_uid=owner_uid, use_vertex_color=True)
        me.materials.append(mat)
        fh_obj = bpy.data.objects.new(fh_name, me)
        scene.collection.objects.link(fh_obj)
        fh_obj[FACIAL_HAIR_META_PROP] = json.dumps({
            "owner_uid": owner_uid,
            "preset": preset,
            "output_mode": "MESH_STRANDS",
            "total_strands": n_s,
            "segments": seg,
            "region_counts": gen["region_counts"],
            "anchor_vidx": gen["anchor_vidx"].tolist(),
            "anchor_bary": np.round(gen["anchor_bary"], 5).tolist(),
            "local_offsets": np.round(gen["local_offsets"], 6).tolist(),
            "strand_radii": np.round(gen["strand_radii"], 6).tolist(),
        })
    else:
        cd = bpy.data.hair_curves.new(f"{fh_name}_Curves")
        cd.add_curves([seg] * n_s)
        cd.attributes["position"].data.foreach_set("vector", gen["strands"].reshape(-1, 3).astype(np.float32).ravel())

        t_prof = np.linspace(0.0, 1.0, seg, dtype=np.float32)
        taper = np.maximum(1.0 - 0.84 * (t_prof ** 1.25), 0.14)
        radii_pt = (gen["strand_radii"][:, None].astype(np.float32) * taper[None, :]).ravel()
        rad_attr = cd.attributes.get("radius") or cd.attributes.new("radius", "FLOAT", "POINT")
        rad_attr.data.foreach_set("value", radii_pt)

        rid_attr = cd.attributes.new("hair_region_id", "INT", "CURVE")
        rid_attr.data.foreach_set("value", gen["region_ids"].astype(np.int32))
        rgba = np.ones((n_s, 4), dtype=np.float32)
        rgba[:, :3] = np.clip(gen["strand_colors"], 0.0, 1.0).astype(np.float32)
        col_attr = cd.attributes.new("strand_color", "FLOAT_COLOR", "CURVE")
        col_attr.data.foreach_set("color", rgba.ravel())

        # Native barycentric Darboux anchors directly on Blender CURVES attributes
        v0_a = cd.attributes.new("angelo_vidx0", "INT", "CURVE")
        v1_a = cd.attributes.new("angelo_vidx1", "INT", "CURVE")
        v2_a = cd.attributes.new("angelo_vidx2", "INT", "CURVE")
        v0_a.data.foreach_set("value", gen["anchor_vidx"][:, 0].astype(np.int32))
        v1_a.data.foreach_set("value", gen["anchor_vidx"][:, 1].astype(np.int32))
        v2_a.data.foreach_set("value", gen["anchor_vidx"][:, 2].astype(np.int32))
        b_a = cd.attributes.new("angelo_bary", "FLOAT_VECTOR", "CURVE")
        b_a.data.foreach_set("vector", gen["anchor_bary"].astype(np.float32).ravel())
        l_a = cd.attributes.new("angelo_local_pos", "FLOAT_VECTOR", "POINT")
        l_a.data.foreach_set("vector", gen["local_offsets"].reshape(-1, 3).astype(np.float32).ravel())
        _write_rest_darboux_attrs(cd, verts, gen["anchor_vidx"], gen["anchor_bary"])

        mat = _build_hair_curves_material(f"{fh_name}_{owner_uid[:6]}_HairMat", "PRINCIPLED_HAIR_HUANG", base_col, use_strand_color=True)
        cd.materials.append(mat)
        cd.surface = head_obj
        fh_obj = bpy.data.objects.new(fh_name, cd)
        scene.collection.objects.link(fh_obj)
        fh_obj[FACIAL_HAIR_META_PROP] = json.dumps({
            "owner_uid": owner_uid,
            "preset": preset,
            "output_mode": "CURVES",
            "total_strands": n_s,
            "segments": seg,
            "region_counts": gen["region_counts"],
        })

    # Parent facial hair cleanly in head local space BEFORE binding live deformers
    fh_obj.parent = head_obj
    fh_obj.matrix_parent_inverse = Matrix.Identity(4)
    fh_obj.location = Vector((0.0, 0.0, 0.0))

    if out_mode == "CURVES":
        live_deformer = _ensure_live_curves_deformer(fh_obj, head_obj)
    else:
        live_deformer = _ensure_surface_deform_for_mesh_strands(fh_obj, head_obj)

    # Atomic swap: remove superseded groom only AFTER replacement is completely built & linked!
    if prev_fh is not None and prev_fh is not fh_obj:
        _remove_facial_hair_object(prev_fh)
        if fh_obj.name != fh_name and scene.objects.get(fh_name) is None:
            fh_obj.name = fh_name

    if hasattr(context, "track_id"):
        context.track_id(fh_obj)
        context.track_id(fh_obj.data)
        context.track_id(mat)

    meta["facial_hair"] = {
        "object_name": fh_obj.name,
        "output_mode": out_mode,
        "preset": preset,
        "total_strands": n_s,
        "region_counts": gen["region_counts"],
        "live_deformer": bool(live_deformer),
    }
    write_head_meta(head_obj, meta)

    return make_success_receipt(
        "gnm_head_studio",
        changed=[{"name": head_obj.name, "type": "OBJECT"}, {"name": fh_obj.name, "type": "OBJECT"}],
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        details={
            "head_name": head_obj.name,
            "facial_hair_object": fh_obj.name,
            "output_mode": out_mode,
            "preset": preset,
            "total_strands": n_s,
            "region_counts": gen["region_counts"],
            "barycentric_anchored": True,
            "live_deformer": bool(live_deformer),
        },
    )
