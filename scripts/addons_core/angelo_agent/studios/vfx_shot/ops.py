# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender dispatch for ``vfx_shot_ops`` (Angelo v4.0.0 VFX Shot Studio — 6 pure-native pillars).

Zero literal color-space/view/display names (all OCIO writes/checks route through ``color_spaces.py``).
All disk IO is strictly confined via ``v300_path_guard`` (``require_read_path`` / ``require_write_path``).
Every compositor stage is wired on one owned, guaranteed-connected Blender 5.3 ``CompositorNodeTree``.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import tempfile
import time

import numpy as np

from ... import color_spaces
from ...refusal_codes import RefusalError
from ...studio_command_palette import resolve_project_output_dir
from ...v300_path_guard import current_server_scope, require_read_path, require_write_path, safe_filename
from .._shared.image_io import read_bpy_image_rgba
from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from .color_math import (
    MACBETH_24_LINEAR_SRGB,
    MACBETH_24_NAMES,
    apply_cube_lut,
    classify_texture_role,
    parse_cube_lut_header,
    sample_macbeth_grid_from_image,
    solve_macbeth_calibration,
    srgb_to_linear,
)
from .comp_bridge_emit import (
    AOV_PRESET_PASSES,
    BLENDER_53_PASS_NAMES,
    emit_fusion_comp,
    emit_nuke_script,
    estimate_aov_memory_mb,
)
from .lens_stmap_math import (
    build_stmap_pair,
    compute_overscan_geometry,
    compute_vertical_fov_deg,
    convert_camera_transform_for_dcc,
    solve_lens_grid_distortion,
    verify_stmap_roundtrip,
    write_float32_exr,
)
from .lookdev_hdri_math import analyze_and_unclip_hdri, lookdev_rig_layout
from .plate_grain_math import (
    analyze_plate_grain,
    estimate_plate_levels,
    extract_temporal_median_clean_plate,
)
from .projection_dailies import (
    apply_burnin_bar_rgb_u8,
    build_publish_manifest,
    compute_vfx_queue_preflight,
    encode_png_rgb_u8_bytes,
    fps_to_blender_rate,
    parse_edl_timeline,
    parse_otio_timeline,
    render_dailies_review_html,
    render_vfx_slate_rgb_u8,
    write_png_rgb_u8,
)
from .spec import VFX_OP_PARAM_GUIDE, VFX_READ_ONLY_OPS, VFX_SHOT_OPS, VFX_SHOT_SCHEMA

OVERSCAN_PROP = "angelo_vfx_overscan_v1"
LAYERS_PROP = "angelo_vfx_layers_v1"
SHOT_META_PROP = "angelo_vfx_shot_v1"
PLATE_META_PROP = "angelo_vfx_plate_v1"
STMAP_META_PROP = "angelo_vfx_stmap_v1"
HDRI_SRC_PROP = "angelo_vfx_hdri_src_v1"
COMP_STATE_PROP = "angelo_vfx_comp_state_v1"
LOOKDEV_COLLECTION = "Angelo_VFX_LookDev_Rig"
VFX_COMP_GROUP = "Angelo_VFX_Shot_Comp"
BLENDER_MAX_FRAME = 1_048_574
_SEQ_DIGITS_RE = re.compile(r"^(.*?)(\d{2,8})$")


# ---------------------------------------------------------------------------
# Safe JSON, Path, Image & Resolution Helpers
# ---------------------------------------------------------------------------

def _read_scene_json(scene, key, default=None):
    """Safely deserialize a JSON custom property from ``scene``, returning ``default`` if missing or corrupt."""
    if scene is None or key not in scene:
        return default
    raw = scene.get(key)
    if not isinstance(raw, str):
        return default
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


def _resolve_camera(context, name=None):
    scene = context.scene
    if name:
        obj = scene.objects.get(name)
        return obj if (obj is not None and obj.type == "CAMERA") else None
    if getattr(scene, "camera", None) is not None and scene.camera.type == "CAMERA":
        return scene.camera
    act = getattr(context, "active_object", None)
    if act is not None and act.type == "CAMERA":
        return act
    return next((o for o in scene.objects if o.type == "CAMERA"), None)


def _resolve_view_layer(context, scene, layer_name=None):
    if layer_name:
        return scene.view_layers.get(str(layer_name).strip())
    return getattr(context, "view_layer", None) or scene.view_layers[0]


def _resolve_out_dir(p, subdir="Exports/VFX"):
    """Resolve a writable output directory cleanly, including unsaved scenes without private-root crashes."""
    explicit_file = str(p.get("output_path") or "").strip()
    if explicit_file:
        fp = require_write_path(explicit_file, forbid_symlinks=True)
        fp.parent.mkdir(parents=True, exist_ok=True)
        return fp.parent, fp

    raw = str(p.get("output_dir") or "").strip()
    target = resolve_project_output_dir(subdir, custom_path=raw)
    try:
        out_dir = require_write_path(target, forbid_symlinks=True)
    except RefusalError:
        # Unsaved scene whose workspace fallback landed inside Angelo's private config root:
        # fall back safely to tempdir/Angelo_Exports when caller didn't pass an explicit path or server scope.
        if raw or current_server_scope() is not None:
            raise
        fallback = Path(tempfile.gettempdir()) / "Angelo_Exports" / subdir
        out_dir = require_write_path(fallback, forbid_symlinks=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir, None


def _atomic_write_text(path, content):
    """Write UTF-8 text atomically via temp file + ``os.replace``, refusing symlinks."""
    fp = require_write_path(path, forbid_symlinks=True)
    fp.parent.mkdir(parents=True, exist_ok=True)
    tmp = fp.with_name(fp.name + ".tmp")
    if tmp.is_symlink():
        raise RefusalError(f"Refusing to overwrite symlink temp path: {tmp}", code="READ_ONLY")
    try:
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, fp)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return fp.resolve()


def _load_or_make_image_rgb(path_str, *, max_dim=8192, top_down=False, linearize_8bit=False):
    """Load an image file into float32 ``(H, W, 4)`` via Blender's image loader without 2048px silent downscale."""
    import bpy

    fp = require_read_path(path_str, forbid_symlinks=True)
    existing = {im.name for im in bpy.data.images}
    img = bpy.data.images.load(str(fp), check_existing=True)
    created = img.name not in existing
    try:
        rgba = read_bpy_image_rgba(img, max_dim=max_dim, top_down=top_down)
        if linearize_8bit and not getattr(img, "is_float", False):
            ck = color_spaces.kind(img.colorspace_settings)
            if ck not in {"linear", "data"}:
                rgba = rgba.copy()
                rgba[:, :, :3] = srgb_to_linear(rgba[:, :, :3]).astype(np.float32)
    finally:
        if created and img.users == 0:
            bpy.data.images.remove(img)
    return rgba, fp


def _detect_image_sequence(fp):
    """Detect sibling numbered image sequence frames matching ``fp`` (e.g. ``shot.1001.exr``)."""
    m = _SEQ_DIGITS_RE.match(fp.stem)
    if not m:
        return False, 1, 1
    prefix, digits = m.group(1), m.group(2)
    pat = re.compile(rf"^{re.escape(prefix)}(\d{{{len(digits)}}})$")
    frames = []
    try:
        for child in fp.parent.iterdir():
            if child.suffix.lower() != fp.suffix.lower() or not child.is_file():
                continue
            cm = pat.match(child.stem)
            if cm:
                frames.append(int(cm.group(1)))
    except OSError:
        return False, 1, 1
    if len(frames) >= 2:
        frames.sort()
        return True, int(frames[-1] - frames[0] + 1), int(frames[0])
    return False, 1, int(digits)


def _linear_to_srgb_u8(rgb_f):
    """Convert linear float RGB [0, 1+] to display sRGB uint8 cleanly for burn-in preview."""
    arr = np.clip(np.asarray(rgb_f, dtype=np.float64), 0.0, 1.0)
    srgb = np.where(arr <= 0.0031308, arr * 12.92, 1.055 * np.power(np.maximum(arr, 1e-8), 1.0 / 2.4) - 0.055)
    return np.clip(np.round(srgb * 255.0), 0, 255).astype(np.uint8)


def _resize_rgb_nearest(rgb, target_h, target_w):
    h, w = rgb.shape[:2]
    if h == target_h and w == target_w:
        return rgb
    ys = np.clip((np.arange(target_h) * (h / float(target_h))).astype(np.int32), 0, h - 1)
    xs = np.clip((np.arange(target_w) * (w / float(target_w))).astype(np.int32), 0, w - 1)
    return np.ascontiguousarray(rgb[ys[:, None], xs[None, :]])


def _get_overscan_map(scene):
    """Return per-camera overscan dict ``{cam_name: geom_dict}`` (migrating legacy flat dict seamlessly)."""
    raw = _read_scene_json(scene, OVERSCAN_PROP, None)
    if not isinstance(raw, dict):
        return {}
    if "cameras" in raw and isinstance(raw["cameras"], dict):
        return dict(raw["cameras"])
    if "base_width" in raw:
        cname = str(raw.get("camera") or "_default")
        return {cname: raw}
    return {}


def _set_overscan_map(scene, cam_map):
    if not cam_map:
        if OVERSCAN_PROP in scene:
            del scene[OVERSCAN_PROP]
    else:
        scene[OVERSCAN_PROP] = json.dumps({"cameras": cam_map})


def _effective_base_resolution(scene, cam=None):
    """Return un-overscanned base ``(width, height, overscan_pct)`` so STMaps never double-apply overscan."""
    cam_map = _get_overscan_map(scene)
    entry = None
    if cam is not None and cam.name in cam_map:
        entry = cam_map[cam.name]
    elif cam_map:
        entry = next(iter(cam_map.values()))
    if isinstance(entry, dict) and entry.get("base_width") and entry.get("base_height"):
        if (
            int(scene.render.resolution_x) == int(entry.get("overscan_width", -1))
            and int(scene.render.resolution_y) == int(entry.get("overscan_height", -1))
        ):
            return int(entry["base_width"]), int(entry["base_height"]), float(entry.get("overscan_percent", 0.0))
    return int(scene.render.resolution_x), int(scene.render.resolution_y), 0.0


# ---------------------------------------------------------------------------
# Owned Blender 5.3 VFX Compositor Chain (100% Connected, Zero Orphan Nodes)
# ---------------------------------------------------------------------------

def _find_input_by_id(node, ident):
    for sock in node.inputs:
        if getattr(sock, "identifier", "") == ident:
            return sock
    return node.inputs.get(ident)


def _ensure_vfx_compositor_group(scene):
    """Ensure a Blender 5.3 CompositorNodeTree exists with Image output and Render Layers node."""
    import bpy

    if hasattr(scene, "use_nodes"):
        try:
            scene.use_nodes = True
        except Exception:
            pass
    scene.render.use_compositing = True
    group = getattr(scene, "compositing_node_group", None)
    if group is None:
        group = bpy.data.node_groups.new(VFX_COMP_GROUP, "CompositorNodeTree")
        group.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        scene.compositing_node_group = group
    else:
        has_out = any(
            it.item_type == "SOCKET" and it.in_out == "OUTPUT"
            for it in getattr(group.interface, "items_tree", ())
        )
        if not has_out:
            group.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")

    rl = next((n for n in group.nodes if n.bl_idname == "CompositorNodeRLayers"), None)
    if rl is None:
        rl = group.nodes.new("CompositorNodeRLayers")
        rl.location = (-900, 120)
    out = next((n for n in group.nodes if n.bl_idname == "NodeGroupOutput"), None)
    if out is None:
        out = group.nodes.new("NodeGroupOutput")
        out.location = (1200, 0)
    return group, rl, out


def _new_vfx_node(tree, name, bl_idname, loc=(0, 0)):
    node = tree.nodes.new(bl_idname)
    node.name = name
    node.label = name
    node.location = loc
    node["angelo_vfx_node"] = True
    return node


def _new_mix_rgba(tree, name, blend_type, loc=(0, 0), fac=1.0):
    node = _new_vfx_node(tree, name, "ShaderNodeMix", loc)
    node.data_type = "RGBA"
    node.blend_type = blend_type
    node.inputs[0].default_value = float(fac)
    return node, node.inputs[6], node.inputs[7], node.outputs[2]


def _new_vec_math(tree, name, operation, loc=(0, 0), v0=None, v1=None):
    node = _new_vfx_node(tree, name, "ShaderNodeVectorMath", loc)
    node.operation = operation
    if v0 is not None:
        node.inputs[0].default_value = tuple(float(c) for c in v0)
    if v1 is not None:
        node.inputs[1].default_value = tuple(float(c) for c in v1)
    out_sock = node.outputs["Value"] if operation == "DOT_PRODUCT" else node.outputs["Vector"]
    return node, node.inputs[0], node.inputs[1], out_sock


def _new_math(tree, name, operation, loc=(0, 0), v0=None, v1=None, use_clamp=False):
    node = _new_vfx_node(tree, name, "ShaderNodeMath", loc)
    node.operation = operation
    node.use_clamp = bool(use_clamp)
    if v0 is not None:
        node.inputs[0].default_value = float(v0)
    if v1 is not None:
        node.inputs[1].default_value = float(v1)
    return node, node.inputs[0], node.inputs[1], node.outputs[0]


def _set_blur_radius(blur_node, rad_px):
    """Set float blur radius on Blender 5.3 ``CompositorNodeBlur`` without truncating subpixel blurs."""
    r = max(0.0, float(rad_px))
    size_in = _find_input_by_id(blur_node, "Size")
    if size_in is not None:
        try:
            n_comp = len(size_in.default_value)
            size_in.default_value = (r, r) if n_comp == 2 else (r, r, 0.0)
            return
        except Exception:
            pass
    if hasattr(blur_node, "size_x"):
        ir = max(0, int(round(r)))
        blur_node.size_x = ir
        blur_node.size_y = ir


def _set_color_balance_cdl(node, slope=(1.0, 1.0, 1.0), offset=(0.0, 0.0, 0.0), power=(1.0, 1.0, 1.0)):
    """Configure ASC-CDL (Offset/Power/Slope) on Blender 5.3 ``CompositorNodeColorBalance`` by socket identifier."""
    sl = tuple(float(x) for x in slope)
    of = tuple(float(x) for x in offset)
    pw = tuple(float(x) for x in power)

    type_in = _find_input_by_id(node, "Type")
    if type_in is not None:
        for cand in ("Offset/Power/Slope (ASC-CDL)", "OFFSET_POWER_SLOPE"):
            try:
                type_in.default_value = cand
                break
            except Exception:
                continue
    elif hasattr(node, "correction_method"):
        try:
            node.correction_method = "OFFSET_POWER_SLOPE"
        except Exception:
            pass

    for ident, val in (("Base Slope", 1.0), ("Base Offset", 0.0), ("Base Power", 1.0)):
        sock = _find_input_by_id(node, ident)
        if sock is not None:
            try:
                sock.default_value = val
            except Exception:
                pass

    for ident, rgb, attr in (
        ("Color Slope", sl, "slope"),
        ("Color Offset", of, "offset"),
        ("Color Power", pw, "power"),
    ):
        sock = _find_input_by_id(node, ident)
        if sock is not None:
            try:
                n_comp = len(sock.default_value)
                sock.default_value = (rgb[0], rgb[1], rgb[2], 1.0) if n_comp == 4 else rgb
            except Exception:
                pass
        elif hasattr(node, attr):
            try:
                setattr(node, attr, rgb)
            except Exception:
                pass


def _sync_vfx_compositor_chain(scene, view_layer, state_update=None):
    """Rebuild Angelo's single owned Blender 5.3 VFX compositor pipeline from declarative scene state.

    Guarantees that EVERY ``angelo_vfx_node`` is cleanly connected on the live path to ``NodeGroupOutput``
    with zero orphaned or disconnected nodes.
    """
    import bpy

    state = _read_scene_json(scene, COMP_STATE_PROP, {})
    if not isinstance(state, dict):
        state = {}
    if state_update:
        state.update(state_update)
    scene[COMP_STATE_PROP] = json.dumps(state)

    group, rl, out = _ensure_vfx_compositor_group(scene)
    if getattr(rl, "layer", None) is not None and view_layer is not None:
        try:
            rl.layer = view_layer.name
        except Exception:
            pass

    # Cleanly remove prior Angelo VFX nodes before rebuilding the unified connected chain.
    for old in [n for n in list(group.nodes) if n.get("angelo_vfx_node")]:
        group.nodes.remove(old)

    created = []

    def _track(node):
        created.append(node.name)
        return node

    # 1. CG Branch: either full Blender 5.3 AOV Beauty Rebuild or combined Image pass.
    cg_sock = rl.outputs.get(BLENDER_53_PASS_NAMES["combined"]) or rl.outputs[0]
    cg_alpha = rl.outputs.get("Alpha")

    if state.get("aov_rebuild"):
        terms = []
        for tag, d_key, i_key, c_key, y_pos in (
            ("Diff", "diffuse_direct", "diffuse_indirect", "diffuse_color", 420),
            ("Gloss", "glossy_direct", "glossy_indirect", "glossy_color", 240),
            ("Trans", "transmission_direct", "transmission_indirect", "transmission_color", 60),
        ):
            s_dir = rl.outputs.get(BLENDER_53_PASS_NAMES[d_key])
            s_ind = rl.outputs.get(BLENDER_53_PASS_NAMES[i_key])
            s_col = rl.outputs.get(BLENDER_53_PASS_NAMES[c_key])
            if s_dir is not None and s_col is not None:
                if s_ind is not None:
                    n_add, a, b, o = _new_mix_rgba(group, f"Angelo_VFX_AOV_{tag}Sum", "ADD", (-620, y_pos))
                    _track(n_add)
                    group.links.new(s_dir, a)
                    group.links.new(s_ind, b)
                    light_sock = o
                else:
                    light_sock = s_dir
                n_mul, ma, mb, mo = _new_mix_rgba(group, f"Angelo_VFX_AOV_{tag}Mul", "MULTIPLY", (-420, y_pos))
                _track(n_mul)
                group.links.new(light_sock, ma)
                group.links.new(s_col, mb)
                terms.append(mo)
        for tag, key, y_pos in (
            ("VolDir", "volume_direct", -100),
            ("VolInd", "volume_indirect", -180),
            ("Emit", "emission", -260),
            ("Env", "environment", -340),
        ):
            s = rl.outputs.get(BLENDER_53_PASS_NAMES[key])
            if s is not None:
                terms.append(s)
        if terms:
            acc = terms[0]
            for ti, nxt in enumerate(terms[1:], start=1):
                n_s, sa, sb, so = _new_mix_rgba(group, f"Angelo_VFX_AOV_BeautySum_{ti}", "ADD", (-200 + ti * 60, 260))
                _track(n_s)
                group.links.new(acc, sa)
                group.links.new(nxt, sb)
                acc = so
            if cg_alpha is not None:
                sa_n = _track(_new_vfx_node(group, "Angelo_VFX_AOV_RestoreAlpha", "CompositorNodeSetAlpha", (80, 260)))
                t_in = _find_input_by_id(sa_n, "Type")
                if t_in is not None:
                    try:
                        t_in.default_value = "Replace Alpha"
                    except Exception:
                        pass
                group.links.new(acc, sa_n.inputs["Image"])
                group.links.new(cg_alpha, sa_n.inputs["Alpha"])
                cg_sock = sa_n.outputs["Image"]
            else:
                cg_sock = acc

    # 2. Plate Branch (Plate Image -> Optional Macbeth 3x3 Matrix -> Optional Show CDL & Saturation).
    plate_sock = None
    plate_cfg = state.get("plate")
    if isinstance(plate_cfg, dict) and plate_cfg.get("image_name"):
        img_name = plate_cfg.get("lut_image_name") or plate_cfg["image_name"]
        p_img = bpy.data.images.get(img_name) or bpy.data.images.get(plate_cfg["image_name"])
        if p_img is not None:
            plate_n = _track(_new_vfx_node(group, "Angelo_VFX_Plate_Image", "CompositorNodeImage", (-900, -280)))
            plate_n.image = p_img
            if plate_cfg.get("is_sequence"):
                try:
                    plate_n.frame_duration = int(plate_cfg.get("frame_duration", 100))
                    plate_n.frame_start = int(plate_cfg.get("frame_start", 1))
                    plate_n.use_auto_refresh = True
                except Exception:
                    pass
            plate_sock = plate_n.outputs[0]

    # Macbeth 3x3 Color Matrix (applied to plate if present, else CG).
    mb_mat = state.get("macbeth_matrix_3x3")
    if isinstance(mb_mat, list) and len(mb_mat) == 3:
        target_in = plate_sock if plate_sock is not None else cg_sock
        rows_out = []
        for ri, ch_name in enumerate(("R", "G", "B")):
            row = [float(x) for x in mb_mat[ri][:3]]
            dn, da, _db, do = _new_vec_math(
                group, f"Angelo_VFX_Macbeth_Row{ch_name}", "DOT_PRODUCT", (-660, -240 - ri * 90), v1=row,
            )
            _track(dn)
            group.links.new(target_in, da)
            rows_out.append(do)
        comb = _track(_new_vfx_node(group, "Angelo_VFX_Macbeth_Matrix", "CompositorNodeCombineColor", (-460, -300)))
        group.links.new(rows_out[0], comb.inputs["Red"])
        group.links.new(rows_out[1], comb.inputs["Green"])
        group.links.new(rows_out[2], comb.inputs["Blue"])
        comb.inputs["Alpha"].default_value = 1.0
        if plate_sock is not None:
            plate_sock = comb.outputs["Image"]
        else:
            cg_sock = comb.outputs["Image"]

    # Show ASC-CDL + Saturation (applied to plate if present, else CG).
    cdl_cfg = state.get("cdl")
    if isinstance(cdl_cfg, dict):
        target_in = plate_sock if plate_sock is not None else cg_sock
        cdl_n = _track(_new_vfx_node(group, "Angelo_VFX_Show_CDL", "CompositorNodeColorBalance", (-260, -300)))
        _set_color_balance_cdl(
            cdl_n,
            slope=cdl_cfg.get("slope", (1.0, 1.0, 1.0)),
            offset=cdl_cfg.get("offset", (0.0, 0.0, 0.0)),
            power=cdl_cfg.get("power", (1.0, 1.0, 1.0)),
        )
        group.links.new(target_in, _find_input_by_id(cdl_n, "Image") or cdl_n.inputs[0])
        graded = cdl_n.outputs[0]
        sat = float(cdl_cfg.get("saturation", 1.0))
        if abs(sat - 1.0) > 1e-4:
            hsv_n = _track(_new_vfx_node(group, "Angelo_VFX_Show_CDL_Sat", "CompositorNodeHueSat", (-80, -300)))
            hsv_n.inputs["Saturation"].default_value = max(0.0, min(3.0, sat))
            group.links.new(graded, hsv_n.inputs["Image"])
            graded = hsv_n.outputs["Image"]
        if plate_sock is not None:
            plate_sock = graded
        else:
            cg_sock = graded

    # 3. Shadow Catcher Pro (Exact Zero-Brightening Physical Separation).
    plate_lit = plate_sock
    sc_cfg = state.get("shadow_catcher")
    if isinstance(sc_cfg, dict):
        sc_sock = rl.outputs.get(BLENDER_53_PASS_NAMES["shadow_catcher"]) or rl.outputs[0]
        ao_sock = rl.outputs.get(BLENDER_53_PASS_NAMES["ambient_occlusion"])
        tint = tuple(float(c) for c in sc_cfg.get("shadow_tint", (0.88, 0.93, 1.0)))
        dens = max(0.0, float(sc_cfg.get("shadow_density", 1.0)))
        gi_gain = max(0.0, float(sc_cfg.get("gi_bounce_gain", 1.0)))
        ao_str = max(0.0, float(sc_cfg.get("ao_strength", 0.35)))

        # shadow_clamped = clamp(sc, 0, 1) -> zero background brightening on sc > 1!
        n_hi, a_hi, _b_hi, o_hi = _new_vec_math(group, "Angelo_VFX_SC_ClampHi", "MINIMUM", (-260, -520), v1=(1.0, 1.0, 1.0))
        _track(n_hi)
        group.links.new(sc_sock, a_hi)
        n_lo, a_lo, _b_lo, o_clamped = _new_vec_math(group, "Angelo_VFX_SC_ClampLo", "MAXIMUM", (-100, -520), v1=(0.0, 0.0, 0.0))
        _track(n_lo)
        group.links.new(o_hi, a_lo)

        # shadow_mask = 1 - shadow_clamped (0 outside shadows, 1 in full shadow).
        n_msk, _a_msk, b_msk, o_mask = _new_vec_math(group, "Angelo_VFX_SC_ShadowMask", "SUBTRACT", (60, -520), v0=(1.0, 1.0, 1.0))
        _track(n_msk)
        group.links.new(o_clamped, b_msk)

        # shadow_atten = clamp(1 - shadow_mask * shadow_density, 0, 1).
        n_sd, a_sd, _b_sd, o_sd = _new_vec_math(group, "Angelo_VFX_SC_DensityMul", "MULTIPLY", (220, -460), v1=(dens, dens, dens))
        _track(n_sd)
        group.links.new(o_mask, a_sd)
        n_at0, _a_at0, b_at0, o_at0 = _new_vec_math(group, "Angelo_VFX_SC_AttenSub", "SUBTRACT", (360, -460), v0=(1.0, 1.0, 1.0))
        _track(n_at0)
        group.links.new(o_sd, b_at0)
        n_at1, a_at1, _b_at1, o_atten = _new_vec_math(group, "Angelo_VFX_SC_AttenClamp", "MAXIMUM", (500, -460), v1=(0.0, 0.0, 0.0))
        _track(n_at1)
        group.links.new(o_at0, a_at1)

        # tint_mult = (1 - shadow_mask) + shadow_mask * shadow_tint -> EXACT (1,1,1) outside shadows!
        n_unsh, _a_unsh, b_unsh, o_unsh = _new_vec_math(group, "Angelo_VFX_SC_Unshadowed", "SUBTRACT", (220, -620), v0=(1.0, 1.0, 1.0))
        _track(n_unsh)
        group.links.new(o_mask, b_unsh)
        n_tm, a_tm, _b_tm, o_tm = _new_vec_math(group, "Angelo_VFX_SC_ShadowTint", "MULTIPLY", (220, -720), v1=tint)
        _track(n_tm)
        group.links.new(o_mask, a_tm)
        n_tadd, a_tadd, b_tadd, o_tint = _new_vec_math(group, "Angelo_VFX_SC_TintMix", "ADD", (380, -660))
        _track(n_tadd)
        group.links.new(o_unsh, a_tadd)
        group.links.new(o_tm, b_tadd)

        n_comb, a_comb, b_comb, o_total_atten = _new_vec_math(group, "Angelo_VFX_SC_TotalAtten", "MULTIPLY", (540, -580))
        _track(n_comb)
        group.links.new(o_atten, a_comb)
        group.links.new(o_tint, b_comb)

        # Contact AO darkening: ao_mod = clamp(1 - ao_strength * (1 - AO), 0, 1).
        if ao_sock is not None and ao_str > 1e-4:
            n_iao, _a_iao, b_iao, o_iao = _new_vec_math(group, "Angelo_VFX_SC_InvAO", "SUBTRACT", (220, -860), v0=(1.0, 1.0, 1.0))
            _track(n_iao)
            group.links.new(ao_sock, b_iao)
            n_sao, a_sao, _b_sao, o_sao = _new_vec_math(group, "Angelo_VFX_SC_ScaleAO", "MULTIPLY", (360, -860), v1=(ao_str, ao_str, ao_str))
            _track(n_sao)
            group.links.new(o_iao, a_sao)
            n_aom0, _a_aom0, b_aom0, o_aom0 = _new_vec_math(group, "Angelo_VFX_SC_AOModSub", "SUBTRACT", (500, -860), v0=(1.0, 1.0, 1.0))
            _track(n_aom0)
            group.links.new(o_sao, b_aom0)
            n_aom1, a_aom1, _b_aom1, o_aom1 = _new_vec_math(group, "Angelo_VFX_SC_AOModClampLo", "MAXIMUM", (620, -860), v1=(0.0, 0.0, 0.0))
            _track(n_aom1)
            group.links.new(o_aom0, a_aom1)
            n_aom2, a_aom2, _b_aom2, o_aom = _new_vec_math(group, "Angelo_VFX_SC_AOModClampHi", "MINIMUM", (740, -860), v1=(1.0, 1.0, 1.0))
            _track(n_aom2)
            group.links.new(o_aom1, a_aom2)
            n_t2, a_t2, b_t2, o_total_atten = _new_vec_math(group, "Angelo_VFX_SC_AttenAO", "MULTIPLY", (740, -600))
            _track(n_t2)
            group.links.new(n_comb.outputs["Vector"], a_t2)
            group.links.new(o_aom, b_t2)

        # GI bounce excess: bounce = max(sc - 1, 0) * gi_bounce_gain.
        n_b0, a_b0, _b_b0, o_b0 = _new_vec_math(group, "Angelo_VFX_SC_BounceSub", "SUBTRACT", (-100, -720), v1=(1.0, 1.0, 1.0))
        _track(n_b0)
        group.links.new(sc_sock, a_b0)
        n_b1, a_b1, _b_b1, o_b1 = _new_vec_math(group, "Angelo_VFX_SC_BouncePos", "MAXIMUM", (60, -720), v1=(0.0, 0.0, 0.0))
        _track(n_b1)
        group.links.new(o_b0, a_b1)
        n_b2, a_b2, _b_b2, o_bounce = _new_vec_math(group, "Angelo_VFX_SC_BounceGain", "MULTIPLY", (540, -740), v1=(gi_gain, gi_gain, gi_gain))
        _track(n_b2)
        group.links.new(o_b1, a_b2)

        # Modulate plate (or clean neutral white fallback if Shadow Catcher enabled before plate ingest).
        base_bg = plate_sock
        if base_bg is None:
            rgb_n = _track(_new_vfx_node(group, "Angelo_VFX_SC_FallbackPlate", "ShaderNodeRGB", (540, -400)))
            rgb_n.outputs[0].default_value = (1.0, 1.0, 1.0, 1.0)
            base_bg = rgb_n.outputs[0]

        n_ps, a_ps, b_ps, o_ps = _new_mix_rgba(group, "Angelo_VFX_Shadow_Over_Plate", "MULTIPLY", (860, -520), fac=1.0)
        _track(n_ps)
        group.links.new(base_bg, a_ps)
        group.links.new(o_total_atten, b_ps)

        n_pb, a_pb, b_pb, o_pb = _new_mix_rgba(group, "Angelo_VFX_SC_Bounce_Plate", "MULTIPLY", (860, -700), fac=1.0)
        _track(n_pb)
        group.links.new(base_bg, a_pb)
        group.links.new(o_bounce, b_pb)

        n_pl, a_pl, b_pl, o_pl = _new_mix_rgba(group, "Angelo_VFX_SC_Plate_Lit", "ADD", (1020, -580), fac=1.0)
        _track(n_pl)
        group.links.new(o_ps, a_pl)
        group.links.new(o_pb, b_pl)
        plate_lit = o_pl

    # 4. CG Integration (Black/White Floor, Optical Light Wrap, Subpixel Edge Soften, Chromatic Aberration).
    integ = state.get("integration")
    if isinstance(integ, dict):
        bf = [float(x) for x in integ.get("black_floor_rgb", (0.0, 0.0, 0.0))]
        wc = [float(x) for x in integ.get("white_ceiling_rgb", (1.0, 1.0, 1.0))]
        slope = tuple(max(0.01, wc[i] - bf[i]) for i in range(3))
        if any(abs(bf[i]) > 1e-5 for i in range(3)) or any(abs(wc[i] - 1.0) > 1e-5 for i in range(3)):
            bw_n = _track(_new_vfx_node(group, "Angelo_VFX_CG_BlackWhite", "CompositorNodeColorBalance", (180, 160)))
            _set_color_balance_cdl(bw_n, slope=slope, offset=bf, power=(1.0, 1.0, 1.0))
            group.links.new(cg_sock, _find_input_by_id(bw_n, "Image") or bw_n.inputs[0])
            cg_sock = bw_n.outputs[0]

        wrap_int = max(0.0, float(integ.get("light_wrap_intensity", 0.0)))
        wrap_rad = max(1.0, float(integ.get("light_wrap_radius_px", 14.0)))
        if wrap_int > 1e-4 and plate_lit is not None:
            pb_n = _track(_new_vfx_node(group, "Angelo_VFX_LightWrap_Blur", "CompositorNodeBlur", (360, 260)))
            _set_blur_radius(pb_n, wrap_rad)
            group.links.new(plate_lit, pb_n.inputs["Image"])

            wrap_fac_sock = None
            if cg_alpha is not None:
                inv_a, _ia0, ia1, o_inva = _new_math(group, "Angelo_VFX_LightWrap_InvAlpha", "SUBTRACT", (220, 400), v0=1.0, use_clamp=True)
                _track(inv_a)
                group.links.new(cg_alpha, ia1)
                ab_n = _track(_new_vfx_node(group, "Angelo_VFX_LightWrap_AlphaBlur", "CompositorNodeBlur", (380, 400)))
                _set_blur_radius(ab_n, wrap_rad)
                group.links.new(o_inva, ab_n.inputs["Image"])
                sep_a = _track(_new_vfx_node(group, "Angelo_VFX_LightWrap_MaskSep", "CompositorNodeSeparateColor", (520, 400)))
                group.links.new(ab_n.outputs["Image"], sep_a.inputs["Image"])
                wm_n, wm0, wm1, o_wm = _new_math(group, "Angelo_VFX_LightWrap_Mask", "MULTIPLY", (660, 400), use_clamp=True)
                _track(wm_n)
                group.links.new(sep_a.outputs["Red"], wm0)
                group.links.new(cg_alpha, wm1)
                ws_n, ws0, _ws1, o_ws = _new_math(group, "Angelo_VFX_LightWrap_Gain", "MULTIPLY", (780, 400), v1=wrap_int, use_clamp=True)
                _track(ws_n)
                group.links.new(o_wm, ws0)
                wrap_fac_sock = o_ws

            w_mix, wa, wb, wout = _new_mix_rgba(group, "Angelo_VFX_LightWrap_Add", "ADD", (560, 180), fac=min(1.0, wrap_int))
            _track(w_mix)
            if wrap_fac_sock is not None:
                group.links.new(wrap_fac_sock, w_mix.inputs[0])
            group.links.new(cg_sock, wa)
            group.links.new(pb_n.outputs["Image"], wb)
            cg_sock = wout

        eb_px = max(0.0, float(integ.get("edge_soften_px", 0.0)))
        if eb_px > 1e-4 and cg_alpha is not None:
            eb_n = _track(_new_vfx_node(group, "Angelo_VFX_Edge_Soften", "CompositorNodeBlur", (700, 260)))
            _set_blur_radius(eb_n, eb_px)
            group.links.new(cg_alpha, eb_n.inputs["Image"])
            sep_eb = _track(_new_vfx_node(group, "Angelo_VFX_Edge_SoftenSep", "CompositorNodeSeparateColor", (840, 260)))
            group.links.new(eb_n.outputs["Image"], sep_eb.inputs["Image"])
            sa_eb = _track(_new_vfx_node(group, "Angelo_VFX_Edge_SetAlpha", "CompositorNodeSetAlpha", (960, 180)))
            t_in = _find_input_by_id(sa_eb, "Type")
            if t_in is not None:
                try:
                    t_in.default_value = "Replace Alpha"
                except Exception:
                    pass
            group.links.new(cg_sock, sa_eb.inputs["Image"])
            group.links.new(sep_eb.outputs["Red"], sa_eb.inputs["Alpha"])
            cg_sock = sa_eb.outputs["Image"]

        ca = max(0.0, float(integ.get("chromatic_aberration", 0.0)))
        if ca > 1e-6:
            ca_n = _track(_new_vfx_node(group, "Angelo_VFX_Lens_Chromatic", "CompositorNodeLensdist", (1020, 180)))
            disp_in = _find_input_by_id(ca_n, "Dispersion")
            if disp_in is not None:
                disp_in.default_value = ca
            group.links.new(cg_sock, ca_n.inputs["Image"])
            cg_sock = ca_n.outputs["Image"]

    # 5. Composite CG over Plate Lit (AlphaOver).
    if plate_lit is not None:
        over_n = _track(_new_vfx_node(group, "Angelo_VFX_CG_Over_Plate", "CompositorNodeAlphaOver", (1140, -120)))
        bg_in = _find_input_by_id(over_n, "Background") or over_n.inputs[0]
        fg_in = _find_input_by_id(over_n, "Foreground") or over_n.inputs[1]
        group.links.new(plate_lit, bg_in)
        group.links.new(cg_sock, fg_in)
        comp_sock = over_n.outputs[0]
    else:
        comp_sock = cg_sock

    # 6. Sampled Plate Grain (real Blender 5.3 procedural 4D RGB film grain).
    grain_cfg = state.get("grain")
    if isinstance(grain_cfg, dict) and float(grain_cfg.get("grain_strength", 1.0)) > 1e-5:
        sig = grain_cfg.get("sigma_rgb") or [0.008, 0.0075, 0.0085]
        g_str = max(0.0, float(grain_cfg.get("grain_strength", 1.0)))
        g_size = max(0.5, float(grain_cfg.get("grain_size_px", 1.25)))
        # Measured ShaderNodeTexNoise 4D Color std ≈ 0.078 -> scale directly to exact target sigma_rgb.
        scale_rgb = tuple(max(0.0, float(sig[i]) / 0.078) * g_str for i in range(3))

        tn = _track(_new_vfx_node(group, "Angelo_VFX_Plate_Grain_Noise", "ShaderNodeTexNoise", (960, -340)))
        tn.noise_dimensions = "4D"
        tn.inputs["Scale"].default_value = max(20.0, min(2000.0, 240.0 / g_size))
        tn.inputs["Detail"].default_value = 0.0
        # Drive W per-frame so grain animates organically on sequences without static freeze!
        try:
            drv = tn.inputs["W"].driver_add("default_value").driver
            drv.type = "SCRIPTED"
            drv.expression = "frame * 0.73"
        except Exception:
            tn.inputs["W"].default_value = float(scene.frame_current) * 0.73

        g_sub, ga_sub, _gb_sub, o_gsub = _new_vec_math(group, "Angelo_VFX_Plate_Grain_Center", "SUBTRACT", (1120, -340), v1=(0.5, 0.5, 0.5))
        _track(g_sub)
        group.links.new(tn.outputs["Color"], ga_sub)

        g_scl, ga_scl, _gb_scl, o_gscl = _new_vec_math(group, "Angelo_VFX_Plate_Grain_Scale", "MULTIPLY", (1260, -340), v1=scale_rgb)
        _track(g_scl)
        group.links.new(o_gsub, ga_scl)

        grain_src = o_gscl
        if g_size > 1.5:
            gb_n = _track(_new_vfx_node(group, "Angelo_VFX_Plate_Grain_Soften", "CompositorNodeBlur", (1380, -340)))
            _set_blur_radius(gb_n, (g_size - 1.0) * 0.5)
            group.links.new(grain_src, gb_n.inputs["Image"])
            grain_src = gb_n.outputs["Image"]

        g_mix, gma, gmb, gmout = _new_mix_rgba(group, "Angelo_VFX_Plate_Grain_Mix", "ADD", (1460, -120), fac=1.0)
        _track(g_mix)
        group.links.new(comp_sock, gma)
        group.links.new(grain_src, gmb)
        comp_sock = gmout

    # Wire final output cleanly to NodeGroupOutput.
    out.location = (1680, -120)
    if out.inputs:
        for lk in list(out.inputs[0].links):
            group.links.remove(lk)
        group.links.new(comp_sock, out.inputs[0])

    # Reverse-BFS reachability audit from NodeGroupOutput across all angelo_vfx_node instances.
    reachable = set()
    stack = [out]
    while stack:
        cur = stack.pop()
        if cur.name in reachable:
            continue
        reachable.add(cur.name)
        for inp in cur.inputs:
            for lk in inp.links:
                if lk.from_node is not None and lk.from_node.name not in reachable:
                    stack.append(lk.from_node)
    vfx_nodes = [n.name for n in group.nodes if n.get("angelo_vfx_node")]
    orphans = [nm for nm in vfx_nodes if nm not in reachable]

    return {
        "group": group.name,
        "nodes": created,
        "vfx_node_count": len(vfx_nodes),
        "reachable_vfx_nodes": len(vfx_nodes) - len(orphans),
        "orphan_vfx_nodes": orphans,
    }


def _audit_scene_color(scene):
    """Side-effect-free OCIO / ACES / texture colorspace audit across the active scene."""
    import bpy

    view_info = color_spaces.inspect_ocio_view(scene.view_settings, getattr(scene, "display_settings", None))
    img_sockets = {}
    for mat in bpy.data.materials:
        nt = getattr(mat, "node_tree", None) if getattr(mat, "use_nodes", False) else None
        if nt is None:
            continue
        for node in nt.nodes:
            if node.type != "TEX_IMAGE" or getattr(node, "image", None) is None:
                continue
            iname = node.image.name
            bucket = img_sockets.setdefault(iname, set())
            for out_s in node.outputs:
                # Inspect ONLY Color output links; Alpha links (foliage/decals/hair opacity) never make RGB a data map!
                if str(getattr(out_s, "name", "")).strip().lower() != "color":
                    continue
                for lk in out_s.links:
                    to_n = lk.to_node
                    if to_n.type in {"NORMAL_MAP", "BUMP", "DISPLACEMENT", "VECTOR_DISPLACEMENT"}:
                        bucket.add(to_n.type.lower().replace("_", " "))
                    else:
                        bucket.add(str(lk.to_socket.name).strip().lower())

    issues = []
    audited_images = 0
    for img in bpy.data.images:
        if img.name in {"Render Result", "Viewer Node"}:
            continue
        audited_images += 1
        socks = tuple(sorted(img_sockets.get(img.name, ())))
        expected_role, reason = classify_texture_role(img.name, socks)
        cur_kind = color_spaces.kind(img.colorspace_settings)
        if expected_role == "data" and cur_kind != "data":
            issues.append({
                "kind": "DATA_TEXTURE_NOT_RAW",
                "image": img.name,
                "current_colorspace": str(img.colorspace_settings.name),
                "current_kind": cur_kind,
                "expected_kind": "data",
                "reason": reason,
            })

    img_set = scene.render.image_settings
    fmt = str(getattr(img_set, "file_format", ""))
    if fmt not in {"OPEN_EXR", "OPEN_EXR_MULTILAYER"}:
        issues.append({
            "kind": "NON_EXR_VFX_OUTPUT",
            "current_format": fmt,
            "recommended": "OPEN_EXR_MULTILAYER",
            "reason": "Linear VFX compositing requires 16-bit/32-bit OpenEXR output",
        })

    return {
        "ocio_view": view_info,
        "audited_images": audited_images,
        "issue_count": len(issues),
        "issues": issues,
        "vfx_ready": len(issues) == 0,
    }


def _collect_enabled_pass_flags(view_layer):
    enabled = []
    cyc = getattr(view_layer, "cycles", None)
    for preset in AOV_PRESET_PASSES.values():
        for fl in preset["view_layer_flags"]:
            if fl not in enabled and bool(getattr(view_layer, fl, False)):
                enabled.append(fl)
        for fl in preset["cycles_flags"]:
            if fl not in enabled and cyc is not None and bool(getattr(cyc, fl, False)):
                enabled.append(fl)
    return enabled


def _set_action_linear_interpolation(id_data):
    """Set LINEAR interpolation on all fcurves belonging to ``id_data``'s animation action (Blender 5.3 safe)."""
    ad = getattr(id_data, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    if act is None:
        return
    fcurves = list(getattr(act, "fcurves", ()) or ())
    # Blender 5.x layered actions expose fcurves under layers -> strips -> channelbags.
    for layer in getattr(act, "layers", ()) or ():
        for strip in getattr(layer, "strips", ()) or ():
            for bag in getattr(strip, "channelbags", ()) or ():
                fcurves.extend(getattr(bag, "fcurves", ()) or ())
    for fc in fcurves:
        for kp in getattr(fc, "keyframe_points", ()) or ():
            try:
                kp.interpolation = "LINEAR"
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Main Dispatch
# ---------------------------------------------------------------------------

def apply_vfx_shot_ops(context, operation):
    """Execute ``vfx_shot_ops`` across all 6 pure-native VFX pillars."""
    import bpy
    from mathutils import Euler, Vector

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    bad = validate_allowed_keys(p, VFX_SHOT_SCHEMA["properties"].keys(), "vfx_shot_ops")
    if bad is not None:
        return bad
    op = str(p.get("operation") or "INSPECT").upper()
    scene = context.scene
    if scene is None:
        return make_error_receipt("vfx_shot_ops", "NOT_FOUND", "No active scene available")
    is_read_only = op in VFX_READ_ONLY_OPS or (
        op == "MANAGE_LAYERS" and str(p.get("layer_action") or "").upper() == "LIST"
    )
    if not is_read_only and getattr(scene, "library", None) is not None:
        return make_error_receipt("vfx_shot_ops", "LINKED_DATA", "Cannot mutate a linked scene")

    layer_name_arg = p.get("layer_name")
    view_layer = _resolve_view_layer(context, scene, layer_name_arg if op in {
        "APPLY_AOV_PRESET", "VALIDATE_AOVS", "EXPORT_COMP_SCRIPT", "PREFLIGHT_VFX_QUEUE",
    } else None)
    if view_layer is None:
        return make_error_receipt(
            "vfx_shot_ops", "NOT_FOUND", f"View layer {layer_name_arg!r} not found", field="layer_name",
        )

    # ------------------------------------------------------------------
    # Discovery & Inspection (Read-Only)
    # ------------------------------------------------------------------
    if op == "HELP":
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "operations": list(VFX_SHOT_OPS),
                "read_only_ops": sorted(VFX_READ_ONLY_OPS),
                "param_guide": {k: {"required": list(v["required"]), "optional": list(v["optional"])}
                                for k, v in VFX_OP_PARAM_GUIDE.items()},
                "pillars": {
                    "1_color_ocio": ["AUDIT_COLOR", "FIX_COLOR", "SET_OCIO_PROFILE", "INGEST_PLATE", "CALIBRATE_MACBETH"],
                    "2_lens_stmap": ["SET_OVERSCAN", "CLEAR_OVERSCAN", "SOLVE_LENS_GRID", "GENERATE_STMAPS", "VERIFY_STMAP_ROUNDTRIP", "EXPORT_VFX_CAMERA"],
                    "3_lookdev_hdri": ["SPAWN_LOOKDEV_RIG", "REMOVE_LOOKDEV_RIG", "BUILD_LOOKDEV_WEDGE", "UNCLIP_HDRI"],
                    "4_plate_integrate": ["SETUP_SHADOW_CATCHER_PRO", "MATCH_PLATE_GRAIN", "TUNE_INTEGRATION"],
                    "5_layers_bridge": ["MANAGE_LAYERS", "APPLY_AOV_PRESET", "VALIDATE_AOVS", "EXPORT_COMP_SCRIPT"],
                    "6_proj_dailies": ["SETUP_PROJECTION", "BAKE_PROJECTION", "EXTRACT_CLEAN_PLATE", "SETUP_GSPLAT_SET_EXT", "INGEST_TIMELINE", "EXPORT_DAILIES", "PREFLIGHT_VFX_QUEUE"],
                },
            },
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "INSPECT":
        cam = _resolve_camera(context, p.get("camera_object"))
        color_rep = _audit_scene_color(scene)
        enabled_passes = _collect_enabled_pass_flags(view_layer)
        lgs = [lg.name for lg in getattr(view_layer, "lightgroups", ())]
        shadow_catchers = [o.name for o in scene.objects if getattr(o, "is_shadow_catcher", False)]
        ov_map = _get_overscan_map(scene)
        overscan_meta = ov_map.get(cam.name) if (cam is not None and cam.name in ov_map) else (next(iter(ov_map.values()), None))
        shot_meta = _read_scene_json(scene, SHOT_META_PROP, None)
        plate_meta = _read_scene_json(scene, PLATE_META_PROP, None)
        stmap_meta = _read_scene_json(scene, STMAP_META_PROP, None)
        comp_state = _read_scene_json(scene, COMP_STATE_PROP, {}) or {}
        measured = {
            "camera": cam.name if cam else None,
            "resolution": [int(scene.render.resolution_x), int(scene.render.resolution_y)],
            "frame_range": [int(scene.frame_start), int(scene.frame_end)],
            "fps": round(float(scene.render.fps) / max(1e-6, float(scene.render.fps_base)), 3),
            "render_engine": str(scene.render.engine),
            "ocio_view": color_rep["ocio_view"],
            "color_issues": color_rep["issue_count"],
            "overscan": overscan_meta,
            "shot_meta": shot_meta,
            "plate_meta": plate_meta,
            "stmap_meta": stmap_meta,
            "compositor_stages": sorted(k for k, v in comp_state.items() if v),
            "shadow_catchers": shadow_catchers,
            "view_layers": [vl.name for vl in scene.view_layers],
            "active_view_layer": view_layer.name,
            "enabled_pass_count": len(enabled_passes),
            "light_groups": lgs,
            "has_lookdev_rig": LOOKDEV_COLLECTION in bpy.data.collections,
        }
        return make_measured_receipt(
            "vfx_shot_ops", op, measured=measured,
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # ------------------------------------------------------------------
    # Pillar 1: Color / OCIO / ACES / Plate Ingest / Macbeth Calibration
    # ------------------------------------------------------------------
    if op == "AUDIT_COLOR":
        report = _audit_scene_color(scene)
        return make_measured_receipt(
            "vfx_shot_ops", op, measured=report,
            checks=[{"name": "vfx_color_audit_clean", "passed": report["vfx_ready"], "actual": report["issue_count"]}],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "FIX_COLOR":
        report = _audit_scene_color(scene)
        fixed_images = []
        for issue in report["issues"]:
            if issue["kind"] == "DATA_TEXTURE_NOT_RAW":
                img = bpy.data.images.get(issue["image"])
                if img is not None and img.library is None:
                    color_spaces.mark_stored(img.colorspace_settings)
                    fixed_images.append(img.name)
        exr_updated = False
        if bool(p.get("fix_exr_output", False)):
            img_set = scene.render.image_settings
            if hasattr(img_set, "media_type"):
                try:
                    img_set.media_type = "MULTI_LAYER_IMAGE"
                except Exception:
                    pass
            img_set.file_format = "OPEN_EXR_MULTILAYER"
            img_set.color_depth = "16" if bool(p.get("exr_half_float", True)) else "32"
            if hasattr(img_set, "exr_codec"):
                try:
                    img_set.exr_codec = str(p.get("exr_codec", "DWAA"))
                except Exception:
                    pass
            exr_updated = True
        after = _audit_scene_color(scene)
        data_remaining = sum(1 for i in after["issues"] if i["kind"] == "DATA_TEXTURE_NOT_RAW")
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "fixed_images": fixed_images,
                "exr_updated": exr_updated,
                "remaining_data_issues": data_remaining,
                "remaining_issues": after["issue_count"],
            },
            checks=[{
                "name": "post_fix_data_textures_clean",
                "passed": data_remaining == 0,
                "actual": data_remaining,
            }],
            scene_changed=bool(fixed_images or exr_updated),
            undo_steps=1 if (fixed_images or exr_updated) else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SET_OCIO_PROFILE":
        prof = str(p.get("ocio_profile") or "ACES_2_0").upper()
        applied, exact = color_spaces.apply_vfx_view_profile(scene.view_settings, prof)
        info = color_spaces.inspect_ocio_view(scene.view_settings, getattr(scene, "display_settings", None))
        warns = [] if exact else [f"Requested OCIO profile {prof} fell back to available view transform {applied!r}"]
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "requested_profile": prof,
                "applied_view_transform": applied,
                "exact_match": exact,
                "ocio_view": info,
            },
            checks=[{"name": "view_transform_applied", "passed": bool(applied), "actual": applied}],
            warnings=warns,
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "INGEST_PLATE":
        plate_path = p.get("plate_path")
        if not plate_path:
            return make_error_receipt("vfx_shot_ops", "VALIDATION", "INGEST_PLATE requires plate_path", field="plate_path")
        fp = require_read_path(plate_path, forbid_symlinks=True)
        cam = _resolve_camera(context, p.get("camera_object"))
        if cam is None:
            return make_error_receipt("vfx_shot_ops", "NOT_FOUND", "INGEST_PLATE requires a scene camera")

        # Validate optional .cube LUT BEFORE mutating camera/scene!
        lut_info = None
        lut_fp = None
        if p.get("lut_path"):
            lut_fp = require_read_path(p["lut_path"], forbid_symlinks=True)
            try:
                lut_info = parse_cube_lut_header(lut_fp)
            except ValueError as err:
                return make_error_receipt("vfx_shot_ops", "VALIDATION", str(err), field="lut_path")

        img = bpy.data.images.load(str(fp), check_existing=True)
        is_seq, seq_dur, seq_start = _detect_image_sequence(fp)
        if is_seq:
            try:
                img.source = "SEQUENCE"
            except Exception:
                is_seq = False
        log_prof = str(p.get("log_profile") or "ARRI_LOGC4").upper()
        applied_cs, exact_cs = color_spaces.apply_vfx_log_profile(img.colorspace_settings, log_prof)

        # Evaluate genuine .cube 1D/3D LUT onto a float32 graded image buffer when lut_path is provided.
        lut_image_name = None
        if lut_fp is not None:
            raw_rgba = read_bpy_image_rgba(img, max_dim=8192, top_down=False)
            graded_rgb, lut_info = apply_cube_lut(raw_rgba[:, :, :3], lut_fp)
            lut_rgba = raw_rgba.copy()
            lut_rgba[:, :, :3] = graded_rgb.astype(np.float32)
            lut_img_name = f"Angelo_VFX_LUT_{safe_filename(img.name)}"
            old_lut = bpy.data.images.get(lut_img_name)
            if old_lut is not None:
                bpy.data.images.remove(old_lut)
            lh, lw = int(lut_rgba.shape[0]), int(lut_rgba.shape[1])
            lut_img = bpy.data.images.new(lut_img_name, width=lw, height=lh, alpha=True, float_buffer=True)
            color_spaces.apply_vfx_log_profile(lut_img.colorspace_settings, "LINEAR_EXR")
            lut_img.pixels.foreach_set(np.ascontiguousarray(lut_rgba, dtype=np.float32).ravel())
            lut_img.pack()
            lut_image_name = lut_img.name

        cam.data.show_background_images = True
        bg = next((b for b in cam.data.background_images if b.image == img), None)
        if bg is None:
            bg = cam.data.background_images.new()
        bg.image = img
        bg.alpha = 1.0
        bg.display_depth = "BACK"
        bg.frame_method = "FIT"
        if is_seq and getattr(bg, "image_user", None) is not None:
            bg.image_user.frame_duration = seq_dur
            bg.image_user.frame_start = seq_start
            bg.image_user.use_auto_refresh = True

        cdl = {
            "slope": [float(x) for x in (p.get("cdl_slope") or [1.0, 1.0, 1.0])],
            "offset": [float(x) for x in (p.get("cdl_offset") or [0.0, 0.0, 0.0])],
            "power": [float(x) for x in (p.get("cdl_power") or [1.0, 1.0, 1.0])],
            "saturation": float(p.get("cdl_saturation", 1.0)),
        }
        plate_state = {
            "image_name": img.name,
            "lut_image_name": lut_image_name,
            "is_sequence": is_seq,
            "frame_duration": seq_dur,
            "frame_start": seq_start,
        }
        comp_rep = _sync_vfx_compositor_chain(scene, view_layer, {"plate": plate_state, "cdl": cdl})

        meta = {
            "plate_path": str(fp),
            "image_name": img.name,
            "lut_image_name": lut_image_name,
            "is_sequence": is_seq,
            "sequence_frames": seq_dur,
            "size": [int(img.size[0]), int(img.size[1])],
            "log_profile": log_prof,
            "applied_colorspace": applied_cs,
            "exact_colorspace_match": exact_cs,
            "lut": lut_info,
            "cdl": cdl,
            "compositor": comp_rep,
        }
        scene[PLATE_META_PROP] = json.dumps(meta)
        warns = [] if exact_cs else [f"Log profile {log_prof} fell back to colorspace {applied_cs!r}"]
        return make_measured_receipt(
            "vfx_shot_ops", op, measured=meta,
            checks=[
                {"name": "plate_attached", "passed": True, "actual": img.name},
                {"name": "compositor_zero_orphans", "passed": len(comp_rep["orphan_vfx_nodes"]) == 0, "actual": len(comp_rep["orphan_vfx_nodes"])},
            ],
            warnings=warns,
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CALIBRATE_MACBETH":
        samples = p.get("macbeth_samples") or []
        if not samples and p.get("plate_path") and len(p.get("macbeth_corners") or []) == 4:
            rgba, _fp = _load_or_make_image_rgb(p["plate_path"], max_dim=8192, top_down=True, linearize_8bit=True)
            samples = sample_macbeth_grid_from_image(rgba, p["macbeth_corners"]).tolist()
        if len(samples) < 4:
            return make_error_receipt(
                "vfx_shot_ops", "VALIDATION",
                "CALIBRATE_MACBETH requires macbeth_samples (24 full or 6 neutral RGB triples) or plate_path + 4 macbeth_corners",
                field="macbeth_samples",
            )
        try:
            cal = solve_macbeth_calibration(samples)
        except ValueError as err:
            return make_error_receipt("vfx_shot_ops", "VALIDATION", str(err), field="macbeth_samples")

        comp_rep = _sync_vfx_compositor_chain(scene, view_layer, {"macbeth_matrix_3x3": cal["matrix_3x3"]})
        scene["angelo_vfx_macbeth_cal_v1"] = json.dumps(cal)
        return make_measured_receipt(
            "vfx_shot_ops", op, measured={**cal, "compositor": comp_rep},
            checks=[
                {"name": "macbeth_rms_improved", "passed": cal["rms_after"] <= cal["rms_before"] + 1e-6, "actual": cal["rms_after"]},
                {"name": "compositor_zero_orphans", "passed": len(comp_rep["orphan_vfx_nodes"]) == 0, "actual": len(comp_rep["orphan_vfx_nodes"])},
            ],
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # ------------------------------------------------------------------
    # Pillar 2: Native Camera Overscan, Lens Grid, 32-Bit STMaps & Camera Exchange
    # ------------------------------------------------------------------
    if op == "SET_OVERSCAN":
        cam = _resolve_camera(context, p.get("camera_object"))
        if cam is None:
            return make_error_receipt("vfx_shot_ops", "NOT_FOUND", "SET_OVERSCAN requires a scene camera")
        cam_map = _get_overscan_map(scene)
        prev = cam_map.get(cam.name)
        warns = []
        if (
            isinstance(prev, dict)
            and int(scene.render.resolution_x) == int(prev.get("overscan_width", -1))
            and int(scene.render.resolution_y) == int(prev.get("overscan_height", -1))
        ):
            bw, bh = int(prev["base_width"]), int(prev["base_height"])
            bs_w = float(prev["base_sensor_mm"])
            bs_h = float(prev.get("base_sensor_h_mm", cam.data.sensor_height))
            b_shift = prev.get("base_shift") or [cam.data.shift_x, cam.data.shift_y]
            b_sx, b_sy = float(b_shift[0]), float(b_shift[1])
            b_ortho = float(prev.get("base_ortho_scale", cam.data.ortho_scale))
        else:
            if isinstance(prev, dict):
                warns.append("Scene resolution changed since prior overscan; re-capturing current resolution as base.")
            bw, bh = int(scene.render.resolution_x), int(scene.render.resolution_y)
            bs_w = float(cam.data.sensor_width)
            bs_h = float(cam.data.sensor_height)
            b_sx = float(cam.data.shift_x)
            b_sy = float(cam.data.shift_y)
            b_ortho = float(cam.data.ortho_scale)

        pct = float(p["overscan_percent"]) if p.get("overscan_percent") is not None else 10.0
        geom = compute_overscan_geometry(
            bw, bh, bs_w, pct,
            base_sensor_h_mm=bs_h,
            sensor_fit=str(getattr(cam.data, "sensor_fit", "AUTO")),
            pixel_aspect_x=float(getattr(scene.render, "pixel_aspect_x", 1.0)),
            pixel_aspect_y=float(getattr(scene.render, "pixel_aspect_y", 1.0)),
            shift_x=b_sx, shift_y=b_sy, ortho_scale=b_ortho,
        )
        geom["base_ortho_scale"] = round(b_ortho, 6)
        scene.render.resolution_x = geom["overscan_width"]
        scene.render.resolution_y = geom["overscan_height"]
        cam.data.sensor_width = geom["overscan_sensor_mm"]
        cam.data.sensor_height = geom["overscan_sensor_h_mm"]
        cam.data.shift_x = geom["overscan_shift"][0]
        cam.data.shift_y = geom["overscan_shift"][1]
        if cam.data.type == "ORTHO" and geom.get("overscan_ortho_scale") is not None:
            cam.data.ortho_scale = geom["overscan_ortho_scale"]
        cam.data.show_passepartout = True
        geom["camera"] = cam.name
        cam_map[cam.name] = geom
        _set_overscan_map(scene, cam_map)

        fit_key = "overscan_sensor_h_mm" if geom["is_vertical_fit"] else "overscan_sensor_mm"
        base_key = "base_sensor_h_mm" if geom["is_vertical_fit"] else "base_sensor_mm"
        active_axis_ratio = (
            geom["overscan_height"] / float(bh)
            if geom["is_vertical_fit"]
            else geom["overscan_width"] / float(bw)
        )
        sensor_ratio = geom[fit_key] / max(1e-6, geom[base_key])
        return make_measured_receipt(
            "vfx_shot_ops", op, measured=geom,
            checks=[
                {"name": "resolution_expanded", "passed": scene.render.resolution_x >= bw, "actual": scene.render.resolution_x},
                {"name": "fov_preserved", "passed": abs(sensor_ratio - active_axis_ratio) < 1e-4, "actual": round(sensor_ratio, 5)},
            ],
            warnings=warns,
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "CLEAR_OVERSCAN":
        cam_map = _get_overscan_map(scene)
        if not cam_map:
            return make_measured_receipt(
                "vfx_shot_ops", op, measured={"cleared": False, "note": "No active overscan metadata"},
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        cam = _resolve_camera(context, p.get("camera_object"))
        key = cam.name if (cam is not None and cam.name in cam_map) else next(iter(cam_map.keys()))
        base = cam_map.pop(key)
        target_cam = _resolve_camera(context, base.get("camera") or key)
        scene.render.resolution_x = int(base["base_width"])
        scene.render.resolution_y = int(base["base_height"])
        if target_cam is not None:
            target_cam.data.sensor_width = float(base["base_sensor_mm"])
            if "base_sensor_h_mm" in base:
                target_cam.data.sensor_height = float(base["base_sensor_h_mm"])
            if isinstance(base.get("base_shift"), (list, tuple)) and len(base["base_shift"]) >= 2:
                target_cam.data.shift_x = float(base["base_shift"][0])
                target_cam.data.shift_y = float(base["base_shift"][1])
            if "base_ortho_scale" in base and target_cam.data.type == "ORTHO":
                target_cam.data.ortho_scale = float(base["base_ortho_scale"])
        _set_overscan_map(scene, cam_map)
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "cleared": True, "camera": target_cam.name if target_cam else key,
                "restored_resolution": [scene.render.resolution_x, scene.render.resolution_y],
            },
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SOLVE_LENS_GRID":
        obs = p.get("grid_observed") or []
        idl = p.get("grid_ideal") or []
        cam = _resolve_camera(context, p.get("camera_object"))
        base_w, base_h, _ = _effective_base_resolution(scene, cam)
        w = int(p["stmap_width"]) if p.get("stmap_width") is not None else base_w
        h = int(p["stmap_height"]) if p.get("stmap_height") is not None else base_h
        try:
            solved = solve_lens_grid_distortion(obs, idl, width=w, height=h)
        except ValueError as err:
            return make_error_receipt("vfx_shot_ops", "VALIDATION", str(err), field="grid_observed")
        return make_measured_receipt(
            "vfx_shot_ops", op, measured=solved,
            checks=[{"name": "lens_rms_subpixel", "passed": solved["rms_error_px"] < 1.0, "actual": solved["rms_error_px"]}],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "VERIFY_STMAP_ROUNDTRIP":
        cam = _resolve_camera(context, p.get("camera_object"))
        base_w, base_h, active_ov = _effective_base_resolution(scene, cam)
        w = int(p["stmap_width"]) if p.get("stmap_width") is not None else base_w
        h = int(p["stmap_height"]) if p.get("stmap_height") is not None else base_h
        ov_pct = float(p["overscan_percent"]) if p.get("overscan_percent") is not None else (active_ov if active_ov > 0.0 else 10.0)
        res = verify_stmap_roundtrip(
            w, h,
            k1=float(p.get("k1", 0.0)),
            k2=float(p.get("k2", 0.0)),
            p1=float(p.get("p1", 0.0)),
            p2=float(p.get("p2", 0.0)),
            principal_offset=tuple(p.get("principal_offset") or (0.0, 0.0)),
            overscan_percent=ov_pct,
        )
        return make_measured_receipt(
            "vfx_shot_ops", op, measured=res,
            checks=[
                {"name": "stmap_roundtrip_passed", "passed": res["passed"], "actual": res["max_roundtrip_error_px"]},
                {"name": "stmap_no_foldover", "passed": not res["foldover_detected"], "actual": res["min_jacobian_det"]},
            ],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "GENERATE_STMAPS":
        out_dir, _explicit = _resolve_out_dir(p, "Exports/VFX/STMaps")
        cam = _resolve_camera(context, p.get("camera_object"))
        base_w, base_h, active_ov = _effective_base_resolution(scene, cam)
        w = int(p["stmap_width"]) if p.get("stmap_width") is not None else base_w
        h = int(p["stmap_height"]) if p.get("stmap_height") is not None else base_h
        k1, k2 = float(p.get("k1", 0.0)), float(p.get("k2", 0.0))
        p1, p2 = float(p.get("p1", 0.0)), float(p.get("p2", 0.0))
        po = tuple(p.get("principal_offset") or (0.0, 0.0))
        ov_pct = float(p["overscan_percent"]) if p.get("overscan_percent") is not None else (active_ov if active_ov > 0.0 else 10.0)

        undist, redist, ov = build_stmap_pair(
            w, h, k1=k1, k2=k2, p1=p1, p2=p2, principal_offset=po, overscan_percent=ov_pct,
        )
        verify = verify_stmap_roundtrip(
            w, h, k1=k1, k2=k2, p1=p1, p2=p2, principal_offset=po, overscan_percent=ov_pct,
        )
        shot_meta = _read_scene_json(scene, SHOT_META_PROP, {}) or {}
        stem = safe_filename(str(p.get("shot_name") or shot_meta.get("shot") or "SH010"))
        meta = {
            "angeloSTMapModel": "brown_conrady_nuke",
            "angeloLensK1K2P1P2": f"{k1:.6f},{k2:.6f},{p1:.6f},{p2:.6f}",
            "angeloOverscanPct": f"{ov_pct:.3f}",
        }
        u_path = require_write_path(out_dir / f"{stem}_undistort_stmap.exr", forbid_symlinks=True)
        r_path = require_write_path(out_dir / f"{stem}_redistort_stmap.exr", forbid_symlinks=True)
        u_res = write_float32_exr(u_path, undist, metadata={**meta, "angeloSTMapDir": "undistort"})
        r_res = write_float32_exr(r_path, redist, metadata={**meta, "angeloSTMapDir": "redistort"})
        scene[STMAP_META_PROP] = json.dumps({
            "undistort_path": u_res["path"],
            "redistort_path": r_res["path"],
            "overscan": ov,
            "k1": k1, "k2": k2, "p1": p1, "p2": p2, "principal_offset": list(po),
        })
        warns = []
        if verify["foldover_detected"]:
            warns.append("Lens polynomial folds over in corners; reduce distortion magnitude or use smaller overscan.")
        elif not verify["passed"]:
            warns.append(f"STMap round-trip coverage {verify['overscan_coverage_pct']}% or error {verify['max_roundtrip_error_px']}px outside tolerance; increase overscan_percent.")
        artifacts = [u_res["path"], r_res["path"]]
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "undistort_stmap": u_res,
                "redistort_stmap": r_res,
                "overscan": ov,
                "roundtrip_verification": verify,
            },
            artifacts=artifacts,
            external_effects=artifacts,
            checks=[
                {"name": "undistort_written", "passed": Path(u_res["path"]).is_file(), "actual": u_res["bytes"]},
                {"name": "redistort_written", "passed": Path(r_res["path"]).is_file(), "actual": r_res["bytes"]},
                {"name": "roundtrip_passed", "passed": verify["passed"], "actual": verify["max_roundtrip_error_px"]},
            ],
            warnings=warns,
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "EXPORT_VFX_CAMERA":
        cam = _resolve_camera(context, p.get("camera_object"))
        if cam is None:
            return make_error_receipt("vfx_shot_ops", "NOT_FOUND", "EXPORT_VFX_CAMERA requires a scene camera")
        out_dir, _explicit = _resolve_out_dir(p, "Exports/VFX/Camera")
        fs = int(p["frame_start"]) if p.get("frame_start") is not None else int(scene.frame_start)
        fe = int(p["frame_end"]) if p.get("frame_end") is not None else int(scene.frame_end)
        if fe < fs:
            return make_error_receipt("vfx_shot_ops", "VALIDATION", "frame_end must be >= frame_start")
        dcc = str(p.get("exchange_target") or "NUKE").upper()
        fmts = [str(f).upper() for f in (p.get("export_formats") or ["ABC", "CHAN"])]
        sub_samples = max(1, int(p.get("subframe_samples", 1)))
        shot_meta = _read_scene_json(scene, SHOT_META_PROP, {}) or {}
        shot_id = str(p.get("shot_name") or shot_meta.get("shot") or "SH010")
        stem = safe_filename(f"{shot_id}_{cam.name}_{dcc.lower()}")
        orig_f = scene.frame_current
        orig_sub = getattr(scene, "frame_subframe", 0.0)
        chan_rows = []
        track_frames = []
        rx_res = int(scene.render.resolution_x)
        ry_res = int(scene.render.resolution_y)
        pax = float(getattr(scene.render, "pixel_aspect_x", 1.0))
        pay = float(getattr(scene.render, "pixel_aspect_y", 1.0))
        try:
            for f in range(fs, fe + 1):
                for si in range(sub_samples):
                    sub = float(si) / float(sub_samples)
                    scene.frame_set(f, subframe=sub)
                    conv = convert_camera_transform_for_dcc(cam.matrix_world, target_dcc=dcc)
                    tx, ty, tz = conv["translation"]
                    rx, ry, rz = conv["rotation_zxy_deg"]
                    vfov = compute_vertical_fov_deg(
                        cam.data.lens, cam.data.sensor_width, cam.data.sensor_height, rx_res, ry_res,
                        sensor_fit=str(getattr(cam.data, "sensor_fit", "AUTO")),
                        pixel_aspect_x=pax, pixel_aspect_y=pay,
                    )
                    frame_lbl = f"{f}" if si == 0 else f"{f + sub:.3f}"
                    if si == 0:
                        chan_rows.append(f"{f}\t{tx:.6f}\t{ty:.6f}\t{tz:.6f}\t{rx:.5f}\t{ry:.5f}\t{rz:.5f}\t{vfov:.5f}")
                    track_frames.append({
                        "frame": f if si == 0 else round(f + sub, 4),
                        "frame_label": frame_lbl,
                        "translation": conv["translation"],
                        "rotation_zxy_deg": conv["rotation_zxy_deg"],
                        "focal_mm": round(float(cam.data.lens), 4),
                        "sensor_width_mm": round(float(cam.data.sensor_width), 4),
                        "sensor_height_mm": round(float(cam.data.sensor_height), 4),
                        "lens_shift": [round(float(cam.data.shift_x), 6), round(float(cam.data.shift_y), 6)],
                        "vfov_deg": round(vfov, 5),
                    })
        finally:
            scene.frame_set(orig_f, subframe=orig_sub)

        written = {}
        export_errors = {}
        if "CHAN" in fmts:
            chan_p = _atomic_write_text(out_dir / f"{stem}.chan", "\n".join(chan_rows) + "\n")
            written["chan"] = str(chan_p)

        fps_val = round(float(scene.render.fps) / max(1e-6, float(scene.render.fps_base)), 3)
        manifest_data = {
            "camera": cam.name, "target_dcc": dcc,
            "up_axis": "-Y" if dcc == "AFTER_EFFECTS" else "+Y",
            "handedness": "LEFT" if dcc == "AFTER_EFFECTS" else "RIGHT",
            "unit_scale": 100.0 if dcc in {"MAYA", "AFTER_EFFECTS"} else 1.0,
            "shutter_angle_deg": float(p.get("shutter_angle_deg", 180.0)),
            "subframe_samples": sub_samples,
            "resolution": [rx_res, ry_res],
            "fps": fps_val, "frame_start": fs, "frame_end": fe, "frames": track_frames,
        }
        manifest_p = _atomic_write_text(out_dir / f"{stem}_camera_manifest.json", json.dumps(manifest_data, indent=2))
        written["manifest"] = str(manifest_p)

        if dcc == "AFTER_EFFECTS":
            ae_lines = [
                "// Angelo VFX After Effects Camera Import Helper (ExtendScript)",
                f"var camData = {json.dumps(manifest_data)};",
                "app.beginUndoGroup('Import Angelo VFX Camera');",
                "var comp = app.project.activeItem;",
                "if (comp && comp instanceof CompItem) {",
                "  var cam = comp.layers.addCamera(camData.camera, [comp.width/2, comp.height/2]);",
                "  for (var i = 0; i < camData.frames.length; i++) {",
                "    var fr = camData.frames[i];",
                "    var t = (fr.frame - camData.frame_start) / camData.fps;",
                "    cam.position.setValueAtTime(t, fr.translation);",
                "    cam.orientation.setValueAtTime(t, fr.rotation_zxy_deg);",
                "  }",
                "}",
                "app.endUndoGroup();",
            ]
            jsx_p = _atomic_write_text(out_dir / f"{stem}_ae_import.jsx", "\n".join(ae_lines) + "\n")
            written["after_effects_jsx"] = str(jsx_p)

        if "ABC" in fmts or "USD" in fmts:
            prev_sel = [o for o in scene.objects if o.select_get(view_layer=view_layer)]
            prev_act = view_layer.objects.active
            try:
                for o in prev_sel:
                    o.select_set(False, view_layer=view_layer)
                cam.select_set(True, view_layer=view_layer)
                for tname in (p.get("target_objects") or ()):
                    tobj = scene.objects.get(tname)
                    if tobj is not None:
                        tobj.select_set(True, view_layer=view_layer)
                view_layer.objects.active = cam
                if "ABC" in fmts:
                    abc_p = require_write_path(out_dir / f"{stem}.abc", forbid_symlinks=True)
                    try:
                        bpy.ops.wm.alembic_export(
                            filepath=str(abc_p), selected=True, start=fs, end=fe,
                            xsamples=sub_samples, gsamples=sub_samples,
                            global_scale=100.0 if dcc in {"MAYA", "AFTER_EFFECTS"} else 1.0,
                        )
                        if abc_p.is_file():
                            written["abc"] = str(abc_p.resolve())
                        else:
                            export_errors["abc"] = "Alembic export completed without producing output file"
                    except Exception as err:
                        export_errors["abc"] = f"{type(err).__name__}: {err}"
                if "USD" in fmts:
                    usd_p = require_write_path(out_dir / f"{stem}.usda", forbid_symlinks=True)
                    try:
                        bpy.ops.wm.usd_export(
                            filepath=str(usd_p), selected_objects_only=True,
                            export_animation=True, export_cameras=True,
                        )
                        if usd_p.is_file():
                            written["usd"] = str(usd_p.resolve())
                        else:
                            export_errors["usd"] = "USD export completed without producing output file"
                    except Exception as err:
                        export_errors["usd"] = f"{type(err).__name__}: {err}"
            finally:
                for o in scene.objects:
                    o.select_set(o in prev_sel, view_layer=view_layer)
                view_layer.objects.active = prev_act

        artifacts = list(written.values())
        warns = [f"{k.upper()} export failed: {msg}" for k, msg in export_errors.items()]
        checks = [{"name": "camera_files_written", "passed": bool(written) and not export_errors, "actual": sorted(written.keys())}]
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "camera": cam.name, "target_dcc": dcc, "frame_count": len(track_frames),
                "written_files": written, "export_errors": export_errors,
                "sample_frame_first": track_frames[0] if track_frames else None,
            },
            artifacts=artifacts, external_effects=artifacts,
            checks=checks, warnings=warns,
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # ------------------------------------------------------------------
    # Pillar 3: Calibrated LookDev Reference Rig, Turntable Wedge & Clipped-HDRI Extractor
    # ------------------------------------------------------------------
    if op == "SPAWN_LOOKDEV_RIG":
        cam = _resolve_camera(context, p.get("camera_object"))
        if cam is None:
            return make_error_receipt("vfx_shot_ops", "NOT_FOUND", "SPAWN_LOOKDEV_RIG requires a scene camera")
        aspect = float(scene.render.resolution_x) / max(1.0, float(scene.render.resolution_y))
        layout = lookdev_rig_layout(
            float(p.get("rig_scale", 0.12)),
            float(p.get("rig_distance", 1.5)),
            focal_mm=float(cam.data.lens),
            sensor_width_mm=float(cam.data.sensor_width),
            aspect=aspect,
        )
        coll = bpy.data.collections.get(LOOKDEV_COLLECTION)
        if coll is None:
            coll = bpy.data.collections.new(LOOKDEV_COLLECTION)
        if coll.name not in scene.collection.children:
            scene.collection.children.link(coll)
        # Clean previous rig objects and their orphan meshes for strict idempotency.
        for old in list(coll.objects):
            old_mesh = old.data if old.type == "MESH" else None
            bpy.data.objects.remove(old, do_unlink=True)
            if old_mesh is not None and old_mesh.users == 0:
                bpy.data.meshes.remove(old_mesh)

        def _make_sphere(name, pos, base_rgb, metallic, roughness, coat=0.0):
            import bmesh
            mesh = bpy.data.meshes.new(name)
            bm = bmesh.new()
            bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=16, radius=layout["radius"])
            bm.to_mesh(mesh)
            bm.free()
            for poly in mesh.polygons:
                poly.use_smooth = True
            obj = bpy.data.objects.new(name, mesh)
            coll.objects.link(obj)
            obj.parent = cam
            obj.location = Vector(pos)
            if hasattr(obj, "visible_shadow"):
                obj.visible_shadow = False
            mat = bpy.data.materials.get(f"Mat_{name}") or bpy.data.materials.new(f"Mat_{name}")
            mat.use_nodes = True
            bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is not None:
                bsdf.inputs["Base Color"].default_value = (base_rgb[0], base_rgb[1], base_rgb[2], 1.0)
                bsdf.inputs["Metallic"].default_value = float(metallic)
                bsdf.inputs["Roughness"].default_value = float(roughness)
                if "Coat Weight" in bsdf.inputs:
                    bsdf.inputs["Coat Weight"].default_value = float(coat)
            obj.data.materials.append(mat)
            return obj

        grey = _make_sphere("VFX_GreyBall_18pct", layout["grey_18_pos"], (0.18, 0.18, 0.18), 0.0, 0.65)
        chrome_m = _make_sphere("VFX_ChromeBall_Mirror", layout["chrome_mirror_pos"], (0.95, 0.95, 0.95), 1.0, 0.0)
        chrome_r = _make_sphere("VFX_ChromeBall_Real", layout["chrome_real_pos"], (0.92, 0.92, 0.92), 1.0, layout["chrome_real_roughness"], coat=0.15)

        # Build true 24-patch linear Macbeth ColorChecker mesh card with matte-black backing card (slot 24).
        mw, mh = layout["macbeth_size"]
        mb_mesh = bpy.data.meshes.new("VFX_Macbeth_ColorChecker24")
        verts, faces, mat_indices = [], [], []
        pw, ph = mw / 6.0, mh / 4.0
        for row in range(4):
            for col in range(6):
                idx = row * 6 + col
                x0 = -0.5 * mw + col * pw + 0.04 * pw
                x1 = -0.5 * mw + (col + 1) * pw - 0.04 * pw
                y1 = 0.5 * mh - row * ph - 0.04 * ph
                y0 = 0.5 * mh - (row + 1) * ph + 0.04 * ph
                vi = len(verts)
                verts.extend([(x0, y0, 0.0), (x1, y0, 0.0), (x1, y1, 0.0), (x0, y1, 0.0)])
                faces.append((vi, vi + 1, vi + 2, vi + 3))
                mat_indices.append(idx)
                rgb = MACBETH_24_LINEAR_SRGB[idx]
                pmat = bpy.data.materials.get(f"VFX_Macbeth_{idx + 1:02d}") or bpy.data.materials.new(f"VFX_Macbeth_{idx + 1:02d}")
                pmat.use_nodes = True
                bsdf = next((n for n in pmat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if bsdf is not None:
                    bsdf.inputs["Base Color"].default_value = (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0)
                    bsdf.inputs["Roughness"].default_value = 0.85
                    if "Specular IOR Level" in bsdf.inputs:
                        bsdf.inputs["Specular IOR Level"].default_value = 0.15
                mb_mesh.materials.append(pmat)

        # Matte-black frame backing card slightly behind the 24 swatches so gaps aren't transparent.
        pad_x, pad_y = 0.06 * mw, 0.06 * mh
        bi = len(verts)
        verts.extend([
            (-0.5 * mw - pad_x, -0.5 * mh - pad_y, -0.002),
            (0.5 * mw + pad_x, -0.5 * mh - pad_y, -0.002),
            (0.5 * mw + pad_x, 0.5 * mh + pad_y, -0.002),
            (-0.5 * mw - pad_x, 0.5 * mh + pad_y, -0.002),
        ])
        faces.append((bi, bi + 1, bi + 2, bi + 3))
        mat_indices.append(24)
        bmat = bpy.data.materials.get("VFX_Macbeth_Backing") or bpy.data.materials.new("VFX_Macbeth_Backing")
        bmat.use_nodes = True
        bbsdf = next((n for n in bmat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bbsdf is not None:
            bbsdf.inputs["Base Color"].default_value = (0.015, 0.015, 0.015, 1.0)
            bbsdf.inputs["Roughness"].default_value = 0.95
        mb_mesh.materials.append(bmat)

        mb_mesh.from_pydata(verts, [], faces)
        for poly, mi in zip(mb_mesh.polygons, mat_indices):
            poly.material_index = mi
        mb_mesh.update()
        mb_obj = bpy.data.objects.new("VFX_Macbeth_ColorChecker24", mb_mesh)
        coll.objects.link(mb_obj)
        mb_obj.parent = cam
        mb_obj.location = Vector(layout["macbeth_pos"])
        if hasattr(mb_obj, "visible_shadow"):
            mb_obj.visible_shadow = False

        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "collection": coll.name, "camera": cam.name,
                "objects": [grey.name, chrome_m.name, chrome_r.name, mb_obj.name],
                "macbeth_patches": len(MACBETH_24_NAMES), "layout": layout,
            },
            checks=[{"name": "lookdev_rig_spawned", "passed": len(coll.objects) == 4, "actual": len(coll.objects)}],
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "REMOVE_LOOKDEV_RIG":
        coll = bpy.data.collections.get(LOOKDEV_COLLECTION)
        removed = 0
        purged_meshes = 0
        purged_mats = 0
        if coll is not None:
            meshes = []
            mats = set()
            for obj in list(coll.objects):
                if obj.type == "MESH" and obj.data is not None:
                    meshes.append(obj.data)
                    for m in obj.data.materials:
                        if m is not None and (m.name.startswith("Mat_VFX_") or m.name.startswith("VFX_Macbeth_")):
                            mats.add(m)
                bpy.data.objects.remove(obj, do_unlink=True)
                removed += 1
            bpy.data.collections.remove(coll)
            for msh in meshes:
                if msh.users == 0:
                    bpy.data.meshes.remove(msh)
                    purged_meshes += 1
            for mat in mats:
                if mat.users == 0:
                    bpy.data.materials.remove(mat)
                    purged_mats += 1
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={"removed_objects": removed, "purged_meshes": purged_meshes, "purged_materials": purged_mats},
            scene_changed=bool(removed), undo_steps=1 if removed else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BUILD_LOOKDEV_WEDGE":
        target = scene.objects.get(p["target_object"]) if p.get("target_object") else getattr(context, "active_object", None)
        if target is None:
            return make_error_receipt("vfx_shot_ops", "NOT_FOUND", "BUILD_LOOKDEV_WEDGE requires a target_object or active object")

        hdri_loaded = []
        for hp in (p.get("hdri_paths") or ()):
            hfp = require_read_path(hp, forbid_symlinks=True)
            himg = bpy.data.images.load(str(hfp), check_existing=True)
            hdri_loaded.append({"path": str(hfp), "image": himg.name})

        n_frames = max(8, int(p.get("turntable_frames", 72)))
        half = n_frames // 2
        fs = int(p["frame_start"]) if p.get("frame_start") is not None else 1
        scene.frame_start = fs
        scene.frame_end = fs + n_frames - 1

        # Create non-destructive turntable pivot with EXACT matrix_parent_inverse (no 2x position jump!).
        pivot_name = f"Angelo_LookDev_Pivot_{target.name}"
        pivot = scene.objects.get(pivot_name)
        if pivot is None:
            pivot = bpy.data.objects.new(pivot_name, None)
            scene.collection.objects.link(pivot)
        orig_world = target.matrix_world.copy()
        pivot.location = orig_world.translation.copy()
        pivot.rotation_mode = "XYZ"
        pivot.rotation_euler = (0.0, 0.0, 0.0)
        view_layer.update()
        if target.parent != pivot:
            old_parent = target.parent
            if old_parent is not None and old_parent != pivot:
                pivot.parent = old_parent
                pivot.matrix_parent_inverse = old_parent.matrix_world.inverted()
                view_layer.update()
            target.parent = pivot
            target.matrix_parent_inverse = pivot.matrix_world.inverted()
            target.matrix_world = orig_world
            view_layer.update()

        pivot.rotation_euler = (0.0, 0.0, 0.0)
        pivot.keyframe_insert("rotation_euler", frame=fs)
        pivot.rotation_euler = (0.0, 0.0, 2.0 * math.pi)
        pivot.keyframe_insert("rotation_euler", frame=fs + half)
        pivot.rotation_euler = (0.0, 0.0, 2.0 * math.pi)
        pivot.keyframe_insert("rotation_euler", frame=fs + n_frames - 1)
        _set_action_linear_interpolation(pivot)

        # Ensure World Mapping node exists & animate Z rotation on second half of turntable.
        world_spun = False
        world = scene.world
        if world is None:
            world = bpy.data.worlds.new("Angelo_LookDev_World")
            scene.world = world
        if world is not None:
            if hasattr(world, "use_nodes"):
                try:
                    world.use_nodes = True
                except Exception:
                    pass
            nt = world.node_tree
            if nt is not None:
                mapping = next((n for n in nt.nodes if n.type == "MAPPING"), None)
                env_n = next((n for n in nt.nodes if n.type == "TEX_ENVIRONMENT"), None)
                if env_n is None and hdri_loaded:
                    env_n = nt.nodes.new("ShaderNodeTexEnvironment")
                    env_n.location = (-300, 120)
                    env_n.image = bpy.data.images.get(hdri_loaded[0]["image"])
                    bg_n = next((n for n in nt.nodes if n.type == "BACKGROUND"), None)
                    if bg_n is not None:
                        nt.links.new(env_n.outputs["Color"], bg_n.inputs["Color"])
                if mapping is None and env_n is not None:
                    tc_n = next((n for n in nt.nodes if n.type == "TEX_COORD"), None) or nt.nodes.new("ShaderNodeTexCoord")
                    tc_n.location = (-740, 120)
                    mapping = nt.nodes.new("ShaderNodeMapping")
                    mapping.location = (-520, 120)
                    nt.links.new(tc_n.outputs["Generated"], mapping.inputs["Vector"])
                    nt.links.new(mapping.outputs["Vector"], env_n.inputs["Vector"])
                if mapping is not None:
                    mapping.inputs["Rotation"].default_value[2] = 0.0
                    mapping.inputs["Rotation"].keyframe_insert("default_value", index=2, frame=fs + half)
                    mapping.inputs["Rotation"].default_value[2] = 2.0 * math.pi
                    mapping.inputs["Rotation"].keyframe_insert("default_value", index=2, frame=fs + n_frames - 1)
                    _set_action_linear_interpolation(nt)
                    world_spun = True

        clay_mat_name = None
        if bool(p.get("include_wire_clay", True)):
            cmat = bpy.data.materials.get("Angelo_VFX_Clay_Override") or bpy.data.materials.new("Angelo_VFX_Clay_Override")
            cmat.use_nodes = True
            cbsdf = next((n for n in cmat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if cbsdf is not None:
                cbsdf.inputs["Base Color"].default_value = (0.18, 0.18, 0.18, 1.0)
                cbsdf.inputs["Roughness"].default_value = 0.65
            clay_mat_name = cmat.name

        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "target": target.name, "pivot": pivot.name,
                "target_world_location": [round(float(v), 5) for v in target.matrix_world.translation],
                "frame_start": fs, "frame_end": fs + n_frames - 1,
                "asset_spin_frames": [fs, fs + half],
                "hdri_spin_frames": [fs + half, fs + n_frames - 1],
                "world_hdri_animated": world_spun,
                "hdri_count": len(hdri_loaded),
                "loaded_hdris": hdri_loaded,
                "clay_override_material": clay_mat_name,
            },
            checks=[{
                "name": "target_position_preserved",
                "passed": (target.matrix_world.translation - orig_world.translation).length < 1e-4,
                "actual": round(float((target.matrix_world.translation - orig_world.translation).length), 6),
            }],
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "UNCLIP_HDRI":
        hdri_path = p.get("hdri_path")
        world = scene.world
        nt = world.node_tree if (world is not None and getattr(world, "use_nodes", False)) else None
        world_rot_z = 0.0
        if nt is not None:
            mapping = next((n for n in nt.nodes if n.type == "MAPPING"), None)
            if mapping is not None and "Rotation" in mapping.inputs:
                world_rot_z = float(mapping.inputs["Rotation"].default_value[2])

        env_img = None
        source_path_str = None
        if hdri_path:
            rgba, fp = _load_or_make_image_rgb(hdri_path, max_dim=8192)
            stem = safe_filename(fp.stem)
            source_path_str = str(fp)
        else:
            # Reuse saved original source HDRI when re-running UNCLIP_HDRI so repeated clicks never degrade!
            saved_src = _read_scene_json(scene, HDRI_SRC_PROP, None)
            if isinstance(saved_src, dict) and saved_src.get("source_path") and Path(saved_src["source_path"]).is_file():
                rgba, fp = _load_or_make_image_rgb(saved_src["source_path"], max_dim=8192)
                stem = safe_filename(fp.stem)
                source_path_str = str(fp)
            else:
                if nt is not None:
                    env_node = next((n for n in nt.nodes if n.type == "TEX_ENVIRONMENT" and n.image is not None), None)
                    if env_node is not None:
                        env_img = env_node.image
                if env_img is None:
                    return make_error_receipt(
                        "vfx_shot_ops", "VALIDATION",
                        "UNCLIP_HDRI requires hdri_path or an active World Environment Texture image",
                        field="hdri_path",
                    )
                rgba = read_bpy_image_rgba(env_img, max_dim=8192)
                stem = safe_filename(Path(env_img.name).stem or "world_hdri")
                if getattr(env_img, "filepath", ""):
                    raw_ep = bpy.path.abspath(env_img.filepath)
                    if raw_ep and Path(raw_ep).is_file():
                        source_path_str = str(Path(raw_ep).resolve())

        unclipped, rep = analyze_and_unclip_hdri(
            rgba,
            clip_threshold=float(p.get("clip_threshold", 10.0)),
            sun_boost=float(p.get("sun_boost", 8.0)),
            world_rot_z_rad=world_rot_z,
        )
        out_dir, explicit_fp = _resolve_out_dir(p, "Exports/VFX/HDRI")
        out_fp = explicit_fp or require_write_path(out_dir / f"{stem}_unclipped.exr", forbid_symlinks=True)
        written = write_float32_exr(out_fp, unclipped, metadata={"angeloHDRIUnclipped": "true"})

        sun_name = "Angelo_VFX_Extracted_Sun"
        sun_obj = scene.objects.get(sun_name)
        if sun_obj is None or sun_obj.type != "LIGHT":
            sun_data = bpy.data.lights.new(sun_name, type="SUN")
            sun_obj = bpy.data.objects.new(sun_name, sun_data)
            scene.collection.objects.link(sun_obj)
        else:
            sun_data = sun_obj.data
            sun_data.type = "SUN"
        sun_data.energy = float(rep["sun_energy"])
        sun_data.color = tuple(float(c) for c in rep["sun_color_rgb"])
        sun_data.angle = math.radians(float(rep["sun_angular_diameter_deg"]))
        sun_obj.rotation_mode = "XYZ"
        sun_obj.rotation_euler = Euler(tuple(float(a) for a in rep["sun_euler_xyz_rad"]), "XYZ")

        world_updated = False
        if nt is not None:
            env_node = next((n for n in nt.nodes if n.type == "TEX_ENVIRONMENT"), None)
            if env_node is not None:
                env_node.image = bpy.data.images.load(written["path"], check_existing=True)
                world_updated = True
        if source_path_str:
            scene[HDRI_SRC_PROP] = json.dumps({"source_path": source_path_str, "unclipped_path": written["path"]})

        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                **rep, "world_rot_z_deg": round(math.degrees(world_rot_z), 3),
                "unclipped_hdri": written, "sun_light": sun_obj.name, "world_updated": world_updated,
            },
            artifacts=[written["path"]], external_effects=[written["path"]],
            checks=[
                {"name": "unclipped_exr_written", "passed": Path(written["path"]).is_file(), "actual": written["bytes"]},
                {"name": "hotspot_suppressed", "passed": rep["peak_luma_after"] <= rep["peak_luma_before"] + 1e-4, "actual": rep["peak_luma_after"]},
            ],
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # ------------------------------------------------------------------
    # Pillar 4: CG-to-Plate Integration & Shadow Catcher Pro
    # ------------------------------------------------------------------
    if op == "SETUP_SHADOW_CATCHER_PRO":
        if str(scene.render.engine).upper() != "CYCLES":
            return make_error_receipt(
                "vfx_shot_ops", "UNSUPPORTED",
                f"Shadow Catcher Pro requires Cycles render engine (active engine is {scene.render.engine!r}). Switch render engine to CYCLES first.",
                field="operation",
            )
        names = list(p.get("shadow_catchers") or ())
        if not names and p.get("target_object"):
            names = [p["target_object"]]
        if not names:
            names = [o.name for o in scene.objects if o.type == "MESH" and o.select_get(view_layer=view_layer)]
        if not names:
            import bmesh
            mesh = bpy.data.meshes.new("Angelo_VFX_ShadowCatcher")
            bm = bmesh.new()
            bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=6.0)
            bm.to_mesh(mesh)
            bm.free()
            sc_obj = bpy.data.objects.new("Angelo_VFX_ShadowCatcher", mesh)
            scene.collection.objects.link(sc_obj)
            names = [sc_obj.name]

        configured = []
        for nm in names:
            obj = scene.objects.get(nm)
            if obj is not None and obj.type == "MESH":
                obj.is_shadow_catcher = True
                configured.append(obj.name)
        if not configured:
            return make_error_receipt("vfx_shot_ops", "NOT_FOUND", "No valid mesh objects found for Shadow Catcher Pro")

        scene.render.film_transparent = True
        view_layer.use_pass_ambient_occlusion = True
        view_layer.use_pass_diffuse_indirect = True
        view_layer.use_pass_glossy_indirect = True
        if getattr(view_layer, "cycles", None) is not None:
            view_layer.cycles.use_pass_shadow_catcher = True

        sc_state = {
            "shadow_tint": [float(c) for c in (p.get("shadow_tint") or [0.88, 0.93, 1.0])],
            "shadow_density": float(p.get("shadow_density", 1.0)),
            "gi_bounce_gain": float(p.get("gi_bounce_gain", 1.0)),
            "ao_strength": float(p.get("ao_strength", 0.35)),
        }
        comp_rep = _sync_vfx_compositor_chain(scene, view_layer, {"shadow_catcher": sc_state})

        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "shadow_catchers": configured,
                "film_transparent": True,
                "shadow_catcher_pass_enabled": bool(getattr(getattr(view_layer, "cycles", None), "use_pass_shadow_catcher", False)),
                "compositor_nodes": comp_rep["nodes"],
                "compositor": comp_rep,
                **sc_state,
            },
            checks=[
                {"name": "shadow_catcher_pass_enabled", "passed": bool(getattr(getattr(view_layer, "cycles", None), "use_pass_shadow_catcher", False)), "actual": True},
                {"name": "compositor_zero_orphans", "passed": len(comp_rep["orphan_vfx_nodes"]) == 0, "actual": len(comp_rep["orphan_vfx_nodes"])},
            ],
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "MATCH_PLATE_GRAIN":
        plate_path = p.get("plate_path")
        if not plate_path:
            pm = _read_scene_json(scene, PLATE_META_PROP, {}) or {}
            plate_path = pm.get("plate_path")
        if plate_path:
            rgba, _fp = _load_or_make_image_rgb(plate_path, max_dim=8192, linearize_8bit=True)
            grain_stats = analyze_plate_grain(rgba, patch_uv=tuple(p.get("grain_patch_uv") or (0.4, 0.4, 0.6, 0.6)))
            levels = estimate_plate_levels(rgba)
        else:
            sigma = 0.008 * float(p.get("grain_strength", 1.0))
            grain_stats = {
                "patch_px": [0, 0, 0, 0],
                "sigma_rgb": [round(sigma, 6), round(sigma * 0.92, 6), round(sigma * 1.08, 6)],
                "sigma_luma": round(sigma, 6),
                "estimated_grain_size_px": float(p.get("grain_size_px", 1.25)),
                "patch_mean_rgb": [0.18, 0.18, 0.18],
            }
            levels = None

        grain_state = {
            **grain_stats,
            "grain_strength": float(p.get("grain_strength", 1.0)),
            "grain_size_px": float(p.get("grain_size_px", grain_stats.get("estimated_grain_size_px", 1.25))),
            "levels": levels,
        }
        comp_rep = _sync_vfx_compositor_chain(scene, view_layer, {"grain": grain_state})
        scene["angelo_vfx_grain_v1"] = json.dumps(grain_state)
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "grain": grain_stats, "plate_levels": levels,
                "compositor_node": "Angelo_VFX_Plate_Grain_Mix", "compositor": comp_rep,
            },
            checks=[{"name": "compositor_zero_orphans", "passed": len(comp_rep["orphan_vfx_nodes"]) == 0, "actual": len(comp_rep["orphan_vfx_nodes"])}],
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "TUNE_INTEGRATION":
        cfg = {
            "light_wrap_intensity": float(p.get("light_wrap_intensity", 0.35)),
            "light_wrap_radius_px": max(1.0, float(p.get("light_wrap_radius_px", 14.0))),
            "black_floor_rgb": [float(x) for x in (p.get("black_floor_rgb") or [0.01, 0.01, 0.012])],
            "white_ceiling_rgb": [float(x) for x in (p.get("white_ceiling_rgb") or [1.0, 1.0, 1.0])],
            "edge_soften_px": max(0.0, float(p.get("edge_soften_px", 0.35))),
            "chromatic_aberration": max(0.0, float(p.get("chromatic_aberration", 0.002))),
        }
        comp_rep = _sync_vfx_compositor_chain(scene, view_layer, {"integration": cfg})
        scene["angelo_vfx_integration_v1"] = json.dumps(cfg)
        return make_measured_receipt(
            "vfx_shot_ops", op, measured={**cfg, "nodes": comp_rep["nodes"], "compositor": comp_rep},
            checks=[{"name": "compositor_zero_orphans", "passed": len(comp_rep["orphan_vfx_nodes"]) == 0, "actual": len(comp_rep["orphan_vfx_nodes"])}],
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # ------------------------------------------------------------------
    # Pillar 5: VFX View Layers, Holdouts, AOV Presets & Nuke/Fusion Comp Bridge
    # ------------------------------------------------------------------
    if op == "MANAGE_LAYERS":
        l_action = str(p.get("layer_action") or "CREATE_OR_UPDATE").upper()
        store = _read_scene_json(scene, LAYERS_PROP, {"layers": {}})
        if not isinstance(store, dict) or not isinstance(store.get("layers"), dict):
            store = {"layers": {}}

        if l_action == "LIST":
            return make_measured_receipt(
                "vfx_shot_ops", op,
                measured={"view_layers": [vl.name for vl in scene.view_layers], "manifest": store},
                scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        lname = str(p.get("layer_name") or "HERO_CG").strip() or "HERO_CG"
        if l_action == "DELETE":
            vl = scene.view_layers.get(lname)
            if vl is None:
                return make_error_receipt("vfx_shot_ops", "NOT_FOUND", f"View layer {lname!r} not found", field="layer_name")
            if len(scene.view_layers) <= 1:
                return make_error_receipt("vfx_shot_ops", "VALIDATION", "Cannot delete the last remaining View Layer in the scene", field="layer_name")
            scene.view_layers.remove(vl)
            store["layers"].pop(lname, None)
            scene[LAYERS_PROP] = json.dumps(store)
            return make_measured_receipt(
                "vfx_shot_ops", op, measured={"deleted": lname, "remaining": [v.name for v in scene.view_layers]},
                scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        def _apply_layer_rules(target_vl, rules, links):
            def _find_lc(root_lc, coll_name):
                if root_lc.collection.name == coll_name:
                    return root_lc
                for ch in root_lc.children:
                    hit = _find_lc(ch, coll_name)
                    if hit is not None:
                        return hit
                return None

            applied_r, missing_colls = [], []
            for r in rules:
                lc = _find_lc(target_vl.layer_collection, r["collection"])
                if lc is None:
                    missing_colls.append(r["collection"])
                    continue
                role = str(r["role"]).upper()
                lc.exclude = (role == "EXCLUDE")
                lc.holdout = (role == "HOLDOUT")
                lc.indirect_only = (role == "INDIRECT_ONLY")
                applied_r.append({"collection": r["collection"], "role": role})

            applied_l, missing_links = [], []
            for lk in links:
                lobj = scene.objects.get(lk["light"])
                coll = bpy.data.collections.get(lk["collection"])
                if lobj is not None and lobj.type == "LIGHT" and coll is not None and hasattr(lobj, "light_linking"):
                    if bool(lk.get("shadow_link", False)):
                        lobj.light_linking.blocker_collection = coll
                    else:
                        lobj.light_linking.receiver_collection = coll
                    applied_l.append(lk)
                else:
                    missing_links.append({"light": lk.get("light"), "collection": lk.get("collection")})
            return applied_r, applied_l, missing_colls, missing_links

        if l_action == "RESYNC":
            synced, all_missing_c, all_missing_l = [], [], []
            for nm, spec_d in store["layers"].items():
                vl = scene.view_layers.get(nm)
                if vl is not None:
                    _ar, _al, mc, ml = _apply_layer_rules(vl, spec_d.get("collection_rules", ()), spec_d.get("light_links", ()))
                    synced.append(nm)
                    all_missing_c.extend(mc)
                    all_missing_l.extend(ml)
            warns = []
            if all_missing_c:
                warns.append(f"Collections not found during resync: {', '.join(sorted(set(all_missing_c)))}")
            return make_measured_receipt(
                "vfx_shot_ops", op,
                measured={"resynced_layers": synced, "missing_collections": sorted(set(all_missing_c)), "missing_light_links": all_missing_l},
                warnings=warns, scene_changed=bool(synced), undo_steps=1 if synced else 0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        vl = scene.view_layers.get(lname)
        if vl is None:
            vl = scene.view_layers.new(name=lname)
        rules = list(p.get("collection_rules") or ())
        links = list(p.get("light_links") or ())
        ar, al, missing_c, missing_l = _apply_layer_rules(vl, rules, links)
        store["layers"][lname] = {"collection_rules": rules, "light_links": links}
        scene[LAYERS_PROP] = json.dumps(store)
        warns = []
        if missing_c:
            warns.append(f"Collections not found in view layer: {', '.join(missing_c)}")
        if missing_l:
            warns.append(f"Skipped {len(missing_l)} light-link rule(s) with missing light or collection")
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "layer": vl.name, "applied_rules": ar, "applied_light_links": al,
                "missing_collections": missing_c, "missing_light_links": missing_l,
                "all_layers": [v.name for v in scene.view_layers],
            },
            warnings=warns, scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "APPLY_AOV_PRESET":
        preset_id = str(p.get("aov_preset") or "VFX_COMP_STANDARD").upper()
        spec_p = AOV_PRESET_PASSES.get(preset_id)
        if spec_p is None:
            return make_error_receipt("vfx_shot_ops", "VALIDATION", f"Unknown AOV preset: {preset_id}")
        enabled = []
        for fl in spec_p["view_layer_flags"]:
            if hasattr(view_layer, fl):
                setattr(view_layer, fl, True)
                enabled.append(fl)
        cyc = getattr(view_layer, "cycles", None)
        if cyc is not None:
            for fl in spec_p["cycles_flags"]:
                if hasattr(cyc, fl):
                    setattr(cyc, fl, True)
                    enabled.append(fl)
        c_levels = int(spec_p["crypto_levels"])
        if hasattr(view_layer, "pass_cryptomatte_depth"):
            view_layer.pass_cryptomatte_depth = c_levels

        img_set = scene.render.image_settings
        if hasattr(img_set, "media_type"):
            try:
                img_set.media_type = "MULTI_LAYER_IMAGE"
            except Exception:
                pass
        img_set.file_format = "OPEN_EXR_MULTILAYER"
        img_set.color_depth = "16" if bool(p.get("exr_half_float", True)) else "32"
        if hasattr(img_set, "exr_codec"):
            try:
                img_set.exr_codec = str(p.get("exr_codec", "DWAA"))
            except Exception:
                pass

        lgs = [lg.name for lg in getattr(view_layer, "lightgroups", ())]
        mem = estimate_aov_memory_mb(
            scene.render.resolution_x, scene.render.resolution_y, enabled,
            light_groups=lgs, half_float=bool(p.get("exr_half_float", True)), crypto_levels=c_levels,
        )
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "preset": preset_id, "view_layer": view_layer.name,
                "enabled_passes": enabled, "light_groups": lgs, "memory": mem,
            },
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "VALIDATE_AOVS":
        enabled = _collect_enabled_pass_flags(view_layer)
        lgs = [lg.name for lg in getattr(view_layer, "lightgroups", ())]
        img_set = scene.render.image_settings
        fmt = str(getattr(img_set, "file_format", ""))
        half = str(getattr(img_set, "color_depth", "16")) == "16"
        c_levels = int(getattr(view_layer, "pass_cryptomatte_depth", 6))
        mem = estimate_aov_memory_mb(
            scene.render.resolution_x, scene.render.resolution_y, enabled,
            light_groups=lgs, half_float=half, crypto_levels=c_levels,
        )
        has_crypto = any("cryptomatte" in fl for fl in enabled)
        required_beauty = (
            "use_pass_diffuse_direct", "use_pass_diffuse_indirect", "use_pass_diffuse_color",
            "use_pass_glossy_direct", "use_pass_glossy_indirect", "use_pass_glossy_color",
            "use_pass_emit",
        )
        missing_beauty = [fl for fl in required_beauty if fl not in enabled]
        beauty_ready = (len(missing_beauty) == 0) or bool(lgs)
        exr_ok = fmt in {"OPEN_EXR", "OPEN_EXR_MULTILAYER"}
        warns = []
        if not exr_ok:
            warns.append(f"Render format is {fmt!r}; multi-layer AOV compositing requires OPEN_EXR_MULTILAYER.")
        if not beauty_ready:
            warns.append(f"Missing passes for beauty rebuild: {', '.join(missing_beauty)}")
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "view_layer": view_layer.name,
                "file_format": fmt,
                "exr_multilayer_ready": exr_ok,
                "enabled_passes": enabled,
                "light_groups": lgs,
                "cryptomatte_depth": c_levels,
                "has_cryptomatte": has_crypto,
                "beauty_rebuild_complete": beauty_ready,
                "missing_for_beauty_rebuild": missing_beauty,
                "memory": mem,
            },
            checks=[
                {"name": "beauty_rebuild_passes_enabled", "passed": beauty_ready, "actual": len(missing_beauty)},
                {"name": "exr_output_configured", "passed": exr_ok, "actual": fmt},
            ],
            warnings=warns,
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "EXPORT_COMP_SCRIPT":
        target = str(p.get("comp_target") or "NUKE").upper()
        if target == "BLENDER":
            comp_rep = _sync_vfx_compositor_chain(scene, view_layer, {"aov_rebuild": True})
            return make_measured_receipt(
                "vfx_shot_ops", op,
                measured={
                    "comp_target": "BLENDER",
                    "view_layer": view_layer.name,
                    "compositor_group": comp_rep["group"],
                    "nodes": comp_rep["nodes"],
                    "compositor": comp_rep,
                },
                checks=[{"name": "compositor_zero_orphans", "passed": len(comp_rep["orphan_vfx_nodes"]) == 0, "actual": len(comp_rep["orphan_vfx_nodes"])}],
                scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        out_dir, explicit_fp = _resolve_out_dir(p, "Exports/VFX/Comp")
        shot_meta = _read_scene_json(scene, SHOT_META_PROP, {}) or {}
        plate_meta = _read_scene_json(scene, PLATE_META_PROP, {}) or {}
        stmap_meta = _read_scene_json(scene, STMAP_META_PROP, {}) or {}

        stem = safe_filename(str(p.get("shot_name") or shot_meta.get("shot") or "SH010"))
        ver = int(p["version"]) if p.get("version") is not None else int(shot_meta.get("version", 1))
        fs = int(p["frame_start"]) if p.get("frame_start") is not None else int(scene.frame_start)
        fe = int(p["frame_end"]) if p.get("frame_end") is not None else int(scene.frame_end)
        fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))

        exr_src = str(p.get("exr_source_pattern") or (out_dir / f"{stem}_cg.%04d.exr"))
        out_comp_exr = str(out_dir / f"{stem}_comp_v{ver:03d}.%04d.exr")
        plate_path = str(p.get("plate_path") or plate_meta.get("plate_path") or "")
        redist_path = ""
        if bool(p.get("include_stmap_redistort", True)) and stmap_meta.get("redistort_path"):
            redist_path = str(stmap_meta["redistort_path"])

        lgs = [lg.name for lg in getattr(view_layer, "lightgroups", ())]
        enabled = _collect_enabled_pass_flags(view_layer)
        has_sc = "use_pass_shadow_catcher" in enabled
        has_crypto = any("cryptomatte" in fl for fl in enabled)
        has_vol = any(f in enabled for f in ("use_pass_volume_direct", "use_pass_volume_indirect"))
        has_env = "use_pass_environment" in enabled
        work_cs = color_spaces.working_colorspace_name(scene.view_settings)
        plate_cs = str(plate_meta.get("applied_colorspace") or "")

        try:
            if target == "NUKE":
                text_out = emit_nuke_script(
                    exr_path=exr_src, out_path=out_comp_exr, view_layer=view_layer.name,
                    width=scene.render.resolution_x, height=scene.render.resolution_y,
                    fps=fps, frame_start=fs, frame_end=fe, light_groups=lgs,
                    has_aov_split=True, has_shadow_catcher=has_sc, has_cryptomatte=has_crypto,
                    has_volume=has_vol, has_environment=has_env,
                    plate_path=plate_path, redistort_stmap_path=redist_path,
                    ocio_colorspace=work_cs, plate_colorspace=plate_cs,
                )
                script_p = _atomic_write_text(explicit_fp or (out_dir / f"{stem}_v{ver:03d}_comp.nk"), text_out)
                chk_name = "nuke_script_written"
            elif target == "FUSION":
                text_out = emit_fusion_comp(
                    exr_path=exr_src, out_path=out_comp_exr, view_layer=view_layer.name,
                    width=scene.render.resolution_x, height=scene.render.resolution_y,
                    fps=fps, frame_start=fs, frame_end=fe, light_groups=lgs,
                    has_shadow_catcher=has_sc, plate_path=plate_path, redistort_stmap_path=redist_path,
                )
                script_p = _atomic_write_text(explicit_fp or (out_dir / f"{stem}_v{ver:03d}_comp.comp"), text_out)
                chk_name = "fusion_comp_written"
            else:
                return make_error_receipt("vfx_shot_ops", "VALIDATION", f"Unsupported comp_target: {target}", field="comp_target")
        except ValueError as err:
            return make_error_receipt("vfx_shot_ops", "VALIDATION", str(err))

        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "comp_target": target, "view_layer": view_layer.name,
                "script_path": str(script_p), "bytes": script_p.stat().st_size,
                "light_groups": lgs, "working_colorspace": work_cs,
            },
            artifacts=[str(script_p)], external_effects=[str(script_p)],
            checks=[{"name": chk_name, "passed": script_p.is_file(), "actual": script_p.stat().st_size}],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # ------------------------------------------------------------------
    # Pillar 6: 2.5D Feathered Projection, Clean Plate, 3DGS Set Ext, OTIO & Dailies
    # ------------------------------------------------------------------
    if op == "SETUP_PROJECTION":
        cam = _resolve_camera(context, p.get("camera_object"))
        target = scene.objects.get(p["target_object"]) if p.get("target_object") else getattr(context, "active_object", None)
        if cam is None or target is None or target.type != "MESH":
            return make_error_receipt("vfx_shot_ops", "VALIDATION", "SETUP_PROJECTION requires a scene camera and target MESH object")
        images = [str(im).strip() for im in (p.get("projection_images") or ()) if str(im).strip()]
        if not images:
            return make_error_receipt(
                "vfx_shot_ops", "VALIDATION",
                "SETUP_PROJECTION requires at least 1 valid image in projection_images",
                field="projection_images",
            )
        # Validate ALL projection image paths BEFORE mutating scene/materials!
        validated_images = [require_read_path(im, forbid_symlinks=True) for im in images]
        frames = [int(f) for f in (p.get("projection_frames") or [scene.frame_current])]
        if len(frames) < len(validated_images):
            frames.extend(frames[-1] + i + 1 for i in range(len(validated_images) - len(frames)))
        frames = frames[:len(validated_images)]
        falloff = max(0.5, float(p.get("grazing_falloff", 2.0)))

        orig_f = scene.frame_current
        proj_cams = []
        try:
            for idx, (pf, ifp) in enumerate(zip(frames, validated_images)):
                scene.frame_set(pf)
                cname = f"Angelo_ProjCam_{target.name}_F{pf}"
                pcam = scene.objects.get(cname)
                if pcam is None:
                    cdata = cam.data.copy()
                    cdata.name = cname
                    pcam = bpy.data.objects.new(cname, cdata)
                    scene.collection.objects.link(pcam)
                pcam.matrix_world = cam.matrix_world.copy()
                pcam.data.lens = cam.data.lens
                pcam.data.sensor_width = cam.data.sensor_width
                uv_name = f"ProjUV_F{pf}"
                if uv_name not in target.data.uv_layers:
                    if len(target.data.uv_layers) >= 8:
                        return make_error_receipt(
                            "vfx_shot_ops", "VALIDATION",
                            f"Target mesh {target.name!r} reached Blender's 8 UV map limit; remove unused UVs or reduce projection_frames.",
                        )
                    target.data.uv_layers.new(name=uv_name)
                mod_name = f"Angelo_UVProj_F{pf}"
                mod = target.modifiers.get(mod_name) or target.modifiers.new(mod_name, "UV_PROJECT")
                mod.uv_layer = uv_name
                mod.projector_count = 1
                mod.projectors[0].object = pcam
                mod.aspect_x = float(scene.render.resolution_x)
                mod.aspect_y = float(scene.render.resolution_y)
                proj_cams.append({
                    "frame": pf, "camera": pcam.name, "uv_layer": uv_name,
                    "image": str(ifp), "cam_pos": [float(c) for c in pcam.matrix_world.translation],
                })
        finally:
            scene.frame_set(orig_f)

        # Preserve prior slot-0 material reference cleanly so artist never loses original shader.
        if target.data.materials and target.data.materials[0] is not None:
            cur_m = target.data.materials[0]
            if not cur_m.name.startswith("Angelo_VFX_ProjMat_"):
                target["angelo_vfx_prev_mat"] = cur_m.name

        # Build true per-projector grazing-angle dot(N, normalize(cam_pos - P))^falloff normalized blend shader!
        mat_name = f"Angelo_VFX_ProjMat_{target.name}"
        mat = bpy.data.materials.get(mat_name) or bpy.data.materials.new(mat_name)
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out_m = nt.nodes.new("ShaderNodeOutputMaterial")
        out_m.location = (860, 0)
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (560, 0)
        bsdf.inputs["Roughness"].default_value = 0.9
        nt.links.new(bsdf.outputs["BSDF"], out_m.inputs["Surface"])

        geom_n = nt.nodes.new("ShaderNodeNewGeometry")
        geom_n.location = (-900, 120)

        weighted_cols = []
        weights_out = []
        for idx, pc in enumerate(proj_cams):
            y0 = -idx * 340
            uv_n = nt.nodes.new("ShaderNodeUVMap")
            uv_n.uv_map = pc["uv_layer"]
            uv_n.location = (-740, y0)
            tex_n = nt.nodes.new("ShaderNodeTexImage")
            tex_n.extension = "CLIP"
            tex_n.location = (-460, y0)
            tex_n.image = bpy.data.images.load(pc["image"], check_existing=True)
            nt.links.new(uv_n.outputs["UV"], tex_n.inputs["Vector"])

            # Grazing weight = max(0, dot(Normal, normalize(proj_cam_pos - WorldPos)))^falloff
            sub_v = nt.nodes.new("ShaderNodeVectorMath")
            sub_v.operation = "SUBTRACT"
            sub_v.location = (-680, y0 - 160)
            sub_v.inputs[0].default_value = tuple(pc["cam_pos"])
            nt.links.new(geom_n.outputs["Position"], sub_v.inputs[1])

            nrm_v = nt.nodes.new("ShaderNodeVectorMath")
            nrm_v.operation = "NORMALIZE"
            nrm_v.location = (-500, y0 - 160)
            nt.links.new(sub_v.outputs["Vector"], nrm_v.inputs[0])

            dot_v = nt.nodes.new("ShaderNodeVectorMath")
            dot_v.operation = "DOT_PRODUCT"
            dot_v.location = (-320, y0 - 160)
            nt.links.new(geom_n.outputs["Normal"], dot_v.inputs[0])
            nt.links.new(nrm_v.outputs["Vector"], dot_v.inputs[1])

            pos_w = nt.nodes.new("ShaderNodeMath")
            pos_w.operation = "MAXIMUM"
            pos_w.location = (-160, y0 - 160)
            pos_w.inputs[1].default_value = 0.0001
            nt.links.new(dot_v.outputs["Value"], pos_w.inputs[0])

            pow_w = nt.nodes.new("ShaderNodeMath")
            pow_w.operation = "POWER"
            pow_w.location = (0, y0 - 160)
            pow_w.inputs[1].default_value = falloff
            nt.links.new(pos_w.outputs["Value"], pow_w.inputs[0])

            # Multiply weight by texture alpha (CLIP outside [0,1] UV yields alpha=0 -> automatic frustum mask!).
            w_mask = nt.nodes.new("ShaderNodeMath")
            w_mask.operation = "MULTIPLY"
            w_mask.location = (140, y0 - 160)
            nt.links.new(pow_w.outputs["Value"], w_mask.inputs[0])
            nt.links.new(tex_n.outputs["Alpha"], w_mask.inputs[1])

            sc_col = nt.nodes.new("ShaderNodeVectorMath")
            sc_col.operation = "SCALE"
            sc_col.location = (180, y0)
            nt.links.new(tex_n.outputs["Color"], sc_col.inputs[0])
            nt.links.new(w_mask.outputs["Value"], sc_col.inputs["Scale"])

            weighted_cols.append(sc_col.outputs["Vector"])
            weights_out.append(w_mask.outputs["Value"])

        if len(weighted_cols) == 1:
            # Single projector: wire texture color directly so no division artifact on frustum edge.
            single_tex = next(n for n in nt.nodes if n.type == "TEX_IMAGE")
            nt.links.new(single_tex.outputs["Color"], bsdf.inputs["Base Color"])
        else:
            col_acc = weighted_cols[0]
            w_acc = weights_out[0]
            for i in range(1, len(weighted_cols)):
                ca = nt.nodes.new("ShaderNodeVectorMath")
                ca.operation = "ADD"
                ca.location = (320, -i * 120)
                nt.links.new(col_acc, ca.inputs[0])
                nt.links.new(weighted_cols[i], ca.inputs[1])
                col_acc = ca.outputs["Vector"]

                wa = nt.nodes.new("ShaderNodeMath")
                wa.operation = "ADD"
                wa.location = (320, -340 - i * 80)
                nt.links.new(w_acc, wa.inputs[0])
                nt.links.new(weights_out[i], wa.inputs[1])
                w_acc = wa.outputs["Value"]

            w_safe = nt.nodes.new("ShaderNodeMath")
            w_safe.operation = "MAXIMUM"
            w_safe.location = (420, -340)
            w_safe.inputs[1].default_value = 1e-5
            nt.links.new(w_acc, w_safe.inputs[0])

            inv_w = nt.nodes.new("ShaderNodeMath")
            inv_w.operation = "DIVIDE"
            inv_w.location = (420, -200)
            inv_w.inputs[0].default_value = 1.0
            nt.links.new(w_safe.outputs["Value"], inv_w.inputs[1])

            norm_c = nt.nodes.new("ShaderNodeVectorMath")
            norm_c.operation = "SCALE"
            norm_c.location = (420, 0)
            nt.links.new(col_acc, norm_c.inputs[0])
            nt.links.new(inv_w.outputs["Value"], norm_c.inputs["Scale"])
            nt.links.new(norm_c.outputs["Vector"], bsdf.inputs["Base Color"])

        if target.data.materials:
            target.data.materials[0] = mat
        else:
            target.data.materials.append(mat)

        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "target": target.name, "material": mat.name,
                "projections": [{k: v for k, v in pc.items() if k != "cam_pos"} for pc in proj_cams],
                "grazing_falloff": falloff,
            },
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "BAKE_PROJECTION":
        target = scene.objects.get(p["target_object"]) if p.get("target_object") else getattr(context, "active_object", None)
        if target is None or target.type != "MESH":
            return make_error_receipt("vfx_shot_ops", "NOT_FOUND", "BAKE_PROJECTION requires a target MESH object")
        mat = target.data.materials[0] if (target.data.materials and target.data.materials[0] is not None) else None
        if mat is None or not getattr(mat, "use_nodes", False) or mat.node_tree is None:
            return make_error_receipt(
                "vfx_shot_ops", "VALIDATION",
                f"Target mesh {target.name!r} has no node-based projection material; run SETUP_PROJECTION first",
            )

        out_dir, explicit_fp = _resolve_out_dir(p, "Exports/VFX/ProjectionBake")
        res = max(256, min(8192, int(p.get("bake_resolution", 1024))))
        img_name = f"Angelo_ProjBake_{safe_filename(target.name)}"
        old_img = bpy.data.images.get(img_name)
        if old_img is not None:
            bpy.data.images.remove(old_img)
        bake_img = bpy.data.images.new(img_name, width=res, height=res, alpha=True, float_buffer=True)
        color_spaces.apply_vfx_log_profile(bake_img.colorspace_settings, "LINEAR_EXR")

        # Ensure a dedicated clean bake UV map exists & is active for baking.
        bake_uv_name = "Angelo_BakeUV"
        created_bake_uv = False
        if bake_uv_name not in target.data.uv_layers:
            if len(target.data.uv_layers) < 8:
                uv_layer = target.data.uv_layers.new(name=bake_uv_name)
                created_bake_uv = True
            else:
                uv_layer = target.data.uv_layers.active or target.data.uv_layers[0]
                bake_uv_name = uv_layer.name
        else:
            uv_layer = target.data.uv_layers[bake_uv_name]

        prev_sel = [o for o in scene.objects if o.select_get(view_layer=view_layer)]
        prev_act = view_layer.objects.active
        prev_engine = scene.render.engine
        prev_samples = getattr(scene.cycles, "samples", 32)
        prev_active_uv = target.data.uv_layers.active
        nt = mat.node_tree
        bake_node = nt.nodes.new("ShaderNodeTexImage")
        bake_node.name = "Angelo_VFX_BakeTarget"
        bake_node.image = bake_img
        bake_node.location = (560, -260)
        prev_active_node = nt.nodes.active

        try:
            for o in prev_sel:
                o.select_set(False, view_layer=view_layer)
            target.select_set(True, view_layer=view_layer)
            view_layer.objects.active = target
            target.data.uv_layers.active = uv_layer

            if created_bake_uv:
                # Generate clean planar/box UV coordinates directly on bake_uv so headless bake never depends on 3DView poll!
                me = target.data
                verts_co = np.array([v.co[:] for v in me.vertices], dtype=np.float64)
                if len(verts_co) > 0:
                    vmin = verts_co.min(axis=0)
                    vspan = np.maximum(verts_co.max(axis=0) - vmin, 1e-6)
                    uv_data = uv_layer.data
                    for poly in me.polygons:
                        n = poly.normal
                        ax = int(np.argmax(np.abs([n.x, n.y, n.z])))
                        u_ax, v_ax = ((1, 2) if ax == 0 else ((0, 2) if ax == 1 else (0, 1)))
                        for li in poly.loop_indices:
                            co = me.vertices[me.loops[li].vertex_index].co
                            uv_data[li].uv = (
                                float((co[u_ax] - vmin[u_ax]) / vspan[u_ax]),
                                float((co[v_ax] - vmin[v_ax]) / vspan[v_ax]),
                            )

            for n in nt.nodes:
                n.select = False
            bake_node.select = True
            nt.nodes.active = bake_node

            scene.render.engine = "CYCLES"
            scene.cycles.samples = 4
            scene.render.bake.use_pass_direct = False
            scene.render.bake.use_pass_indirect = False
            scene.render.bake.use_pass_color = True
            scene.render.bake.margin = 4
            bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, margin=4, use_clear=True)
        finally:
            nt.nodes.remove(bake_node)
            nt.nodes.active = prev_active_node
            if prev_active_uv is not None:
                target.data.uv_layers.active = prev_active_uv
            scene.render.engine = prev_engine
            try:
                scene.cycles.samples = prev_samples
            except Exception:
                pass
            for o in scene.objects:
                o.select_set(o in prev_sel, view_layer=view_layer)
            view_layer.objects.active = prev_act

        rgba_baked = read_bpy_image_rgba(bake_img, max_dim=8192, top_down=False)
        nonzero_pct = 100.0 * float(np.mean(np.max(rgba_baked[:, :, :3], axis=2) > 1e-5))
        out_p = explicit_fp or require_write_path(out_dir / f"{img_name}.exr", forbid_symlinks=True)
        written = write_float32_exr(out_p, rgba_baked, metadata={"angeloProjectionBake": target.name, "angeloBakeUV": bake_uv_name})
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "target": target.name, "baked_image": bake_img.name, "bake_uv": bake_uv_name,
                "output_path": written["path"], "resolution": res, "bytes": written["bytes"],
                "nonzero_coverage_pct": round(nonzero_pct, 3),
            },
            artifacts=[written["path"]], external_effects=[written["path"]],
            checks=[
                {"name": "projection_bake_written", "passed": Path(written["path"]).is_file(), "actual": written["bytes"]},
                {"name": "projection_bake_nonzero", "passed": nonzero_pct > 0.1, "actual": round(nonzero_pct, 3)},
            ],
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "EXTRACT_CLEAN_PLATE":
        paths = list(p.get("clean_plate_paths") or ())
        if len(paths) < 3:
            return make_error_receipt(
                "vfx_shot_ops", "VALIDATION",
                "EXTRACT_CLEAN_PLATE requires at least 3 aligned clean_plate_paths",
                field="clean_plate_paths",
            )
        stack = []
        base_shape = None
        for fp_str in paths:
            rgba, _fp = _load_or_make_image_rgb(fp_str, max_dim=8192)
            if base_shape is None:
                base_shape = rgba.shape
            elif rgba.shape != base_shape:
                return make_error_receipt("vfx_shot_ops", "VALIDATION", f"Frame resolution mismatch: {rgba.shape} vs {base_shape}")
            stack.append(rgba)
        median_rgba, stats = extract_temporal_median_clean_plate(np.stack(stack, axis=0))
        out_dir, explicit_fp = _resolve_out_dir(p, "Exports/VFX/CleanPlates")
        shot_meta = _read_scene_json(scene, SHOT_META_PROP, {}) or {}
        stem = safe_filename(str(p.get("shot_name") or shot_meta.get("shot") or "SH010"))
        out_fp = explicit_fp or require_write_path(out_dir / f"{stem}_clean_plate.exr", forbid_symlinks=True)
        written = write_float32_exr(out_fp, median_rgba, metadata={"angeloCleanPlate": "temporal_median"})
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={**stats, "clean_plate_exr": written},
            artifacts=[written["path"]], external_effects=[written["path"]],
            checks=[{"name": "clean_plate_written", "passed": Path(written["path"]).is_file(), "actual": written["bytes"]}],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SETUP_GSPLAT_SET_EXT":
        gname = p.get("gsplat_object") or p.get("target_object")
        gobj = scene.objects.get(gname) if gname else getattr(context, "active_object", None)
        if gobj is None:
            return make_error_receipt("vfx_shot_ops", "NOT_FOUND", "SETUP_GSPLAT_SET_EXT requires a gsplat_object or active object")

        f_pct = max(0.0, min(25.0, float(p.get("floater_percentile", 2.5))))
        if gobj.type == "MESH" and gobj.data is not None and len(gobj.data.vertices) >= 4:
            mw = gobj.matrix_world
            pts = np.array([(mw @ v.co)[:] for v in gobj.data.vertices], dtype=np.float64)
            z_lo = float(np.percentile(pts[:, 2], f_pct))
            z_hi = float(np.percentile(pts[:, 2], 100.0 - f_pct))
            inliers = pts[(pts[:, 2] >= z_lo) & (pts[:, 2] <= z_hi)]
            if len(inliers) < 4:
                inliers = pts
            xs, ys, zs = inliers[:, 0], inliers[:, 1], inliers[:, 2]
            cx, cy = 0.5 * (float(xs.min()) + float(xs.max())), 0.5 * (float(ys.min()) + float(ys.max()))
            sx, sy = max(0.5, float(xs.max() - xs.min())), max(0.5, float(ys.max() - ys.min()))
            min_z = z_lo
        else:
            bb = [gobj.matrix_world @ Vector(corner) for corner in gobj.bound_box]
            xs = [v.x for v in bb]
            ys = [v.y for v in bb]
            zs = [v.z for v in bb]
            cx, cy = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys))
            sx, sy = max(0.5, max(xs) - min(xs)), max(0.5, max(ys) - min(ys))
            min_z = min(zs)

        # Honor proxy_budget_tris cleanly (2 * segs^2 triangles, clamped to 4..64 per axis).
        budget_tris = max(32, int(p.get("proxy_budget_tris", 12000)))
        segs = max(4, min(64, int(math.sqrt(budget_tris / 2.0))))
        import bmesh
        proxy_name = f"Angelo_3DGS_ShadowProxy_{gobj.name}"
        pobj = scene.objects.get(proxy_name)
        if pobj is None or pobj.type != "MESH":
            pmesh = bpy.data.meshes.new(proxy_name)
            pobj = bpy.data.objects.new(proxy_name, pmesh)
            scene.collection.objects.link(pobj)
        else:
            pmesh = pobj.data
        bm = bmesh.new()
        bmesh.ops.create_grid(bm, x_segments=segs, y_segments=segs, size=0.5)
        for v in bm.verts:
            v.co.x = cx + v.co.x * sx
            v.co.y = cy + v.co.y * sy
            v.co.z = min_z
        bm.to_mesh(pmesh)
        bm.free()
        pmesh.update()
        pobj.is_shadow_catcher = True
        scene.render.film_transparent = True
        if getattr(view_layer, "cycles", None) is not None:
            view_layer.cycles.use_pass_shadow_catcher = True
        tri_count = len(pmesh.polygons) * 2
        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "gsplat_object": gobj.name, "shadow_proxy": pobj.name,
                "footprint_m": [round(sx, 3), round(sy, 3)], "floor_z_m": round(min_z, 4),
                "floater_percentile": f_pct, "proxy_triangles": tri_count, "grid_segments": segs,
            },
            scene_changed=True, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "INGEST_TIMELINE":
        tpath = p.get("timeline_path")
        if not tpath:
            return make_error_receipt(
                "vfx_shot_ops", "VALIDATION",
                "INGEST_TIMELINE requires timeline_path (.otio or .edl)",
                field="timeline_path",
            )
        fp = require_read_path(tpath, forbid_symlinks=True)
        ext = fp.suffix.lower()
        handles = int(p["handles"]) if p.get("handles") is not None else 8
        fps = float(p["fps"]) if p.get("fps") is not None else 24.0
        try:
            parsed = parse_otio_timeline(fp, default_fps=fps, handles=handles) if ext == ".otio" else parse_edl_timeline(fp, fps=fps, handles=handles)
        except (ValueError, json.JSONDecodeError) as err:
            return make_error_receipt("vfx_shot_ops", "VALIDATION", str(err), field="timeline_path")

        applied_shot = None
        warns = []
        if parsed["shots"]:
            wanted = str(p.get("shot_name") or "").strip()
            if wanted:
                applied_shot = next((s for s in parsed["shots"] if s["name"].lower() == wanted.lower()), None)
                if applied_shot is None:
                    avail = [s["name"] for s in parsed["shots"][:12]]
                    return make_error_receipt(
                        "vfx_shot_ops", "NOT_FOUND",
                        f"Shot {wanted!r} not found in timeline (available: {', '.join(avail)})",
                        field="shot_name",
                    )
            else:
                applied_shot = parsed["shots"][0]

            fs = int(applied_shot["frame_start"])
            fe = int(applied_shot["frame_end"])
            ci = int(applied_shot["cut_in"])
            if fe > BLENDER_MAX_FRAME or fs > BLENDER_MAX_FRAME:
                warns.append(f"Timeline frames ({fs}-{fe}) exceeded Blender MAXFRAME ({BLENDER_MAX_FRAME}) and were clamped.")
                fs = min(fs, BLENDER_MAX_FRAME)
                fe = min(fe, BLENDER_MAX_FRAME)
                ci = min(ci, BLENDER_MAX_FRAME)

            scene.frame_start = max(0, fs)
            scene.frame_end = max(scene.frame_start, fe)
            scene.frame_current = max(scene.frame_start, min(scene.frame_end, ci))
            b_fps, b_base = fps_to_blender_rate(float(applied_shot["fps"]))
            scene.render.fps = b_fps
            scene.render.fps_base = b_base
            scene[SHOT_META_PROP] = json.dumps({
                "show": str(p.get("show_name") or "ANGELO_VFX"),
                "sequence": str(p.get("sequence_name") or parsed["timeline_name"]),
                "shot": applied_shot["name"],
                "version": int(p["version"]) if p.get("version") is not None else 1,
                "artist": str(p.get("artist_name") or "Artist"),
                **applied_shot,
            })

        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={"timeline": parsed, "applied_shot": applied_shot},
            checks=[{"name": "timeline_shots_parsed", "passed": parsed["shot_count"] > 0, "actual": parsed["shot_count"]}],
            warnings=warns,
            scene_changed=bool(applied_shot), undo_steps=1 if applied_shot else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "EXPORT_DAILIES":
        dfmt = str(p.get("dailies_format") or "PNG_SLATE").upper()
        if dfmt in {"MP4", "PRORES_MOV"}:
            return make_error_receipt(
                "vfx_shot_ops", "UNSUPPORTED",
                f"dailies_format={dfmt!r} requires a rendered image sequence & FFmpeg video muxer; use 'PNG_SLATE' or 'REVIEW_HTML' for direct OCIO slate/burn-in dailies export.",
                field="dailies_format",
            )
        out_dir, explicit_fp = _resolve_out_dir(p, "Exports/VFX/Dailies")
        shot_meta = _read_scene_json(scene, SHOT_META_PROP, {}) or {}
        plate_meta = _read_scene_json(scene, PLATE_META_PROP, {}) or {}
        show = str(p.get("show_name") or shot_meta.get("show") or "ANGELO_VFX")
        seq = str(p.get("sequence_name") or shot_meta.get("sequence") or "SQ010")
        shot = str(p.get("shot_name") or shot_meta.get("shot") or "SH010")
        ver = int(p["version"]) if p.get("version") is not None else int(shot_meta.get("version", 1))
        artist = str(p.get("artist_name") or shot_meta.get("artist") or "Artist")
        fs = int(p["frame_start"]) if p.get("frame_start") is not None else int(scene.frame_start)
        fe = int(p["frame_end"]) if p.get("frame_end") is not None else int(scene.frame_end)
        handles = int(p["handles"]) if p.get("handles") is not None else int(shot_meta.get("handles", 8))
        fps = float(p["fps"]) if p.get("fps") is not None else (float(scene.render.fps) / max(1e-6, float(scene.render.fps_base)))
        cam = _resolve_camera(context, p.get("camera_object"))
        focal_mm = float(cam.data.lens) if cam is not None else 35.0
        ocio_view = color_spaces.inspect_ocio_view(scene.view_settings, getattr(scene, "display_settings", None))["view_transform"]
        _bw, _bh, ov_pct = _effective_base_resolution(scene, cam)

        slate_w = min(1920, max(640, int(scene.render.resolution_x)))
        slate_h = min(1080, max(360, int(scene.render.resolution_y)))
        slate_rgb = render_vfx_slate_rgb_u8(
            slate_w, slate_h, show=show, sequence=seq, shot=shot, version=ver, artist=artist,
            frame_start=fs, frame_end=fe, handles=handles, fps=fps, ocio_view=ocio_view,
            focal_mm=focal_mm, notes=str(p.get("burnin_notes") or ""),
        )
        # Apply burn-in onto actual loaded plate frame if available; otherwise clearly mark as slate preview.
        burnin_base = slate_rgb
        burnin_source = "slate_preview"
        plate_for_burnin = p.get("plate_path") or plate_meta.get("plate_path")
        if plate_for_burnin and Path(str(plate_for_burnin)).is_file():
            try:
                p_rgba, _pfp = _load_or_make_image_rgb(plate_for_burnin, max_dim=1920, top_down=True)
                burnin_base = _resize_rgb_nearest(_linear_to_srgb_u8(p_rgba[:, :, :3]), slate_h, slate_w)
                burnin_source = "plate"
            except Exception:
                burnin_base = slate_rgb

        stem = safe_filename(f"{shot}_v{ver:03d}")
        slate_path = require_write_path(out_dir / f"{stem}_slate.png", forbid_symlinks=True)
        burnin_path = require_write_path(out_dir / f"{stem}_burnin_f{fs:04d}.png", forbid_symlinks=True)
        slate_res = write_png_rgb_u8(slate_path, slate_rgb)
        burnin_preview = apply_burnin_bar_rgb_u8(
            burnin_base, shot=shot, version=ver, frame=fs, fps=fps, ocio_view=ocio_view, focal_mm=focal_mm,
        )
        burnin_res = write_png_rgb_u8(burnin_path, burnin_preview)

        outputs = [slate_res["path"], burnin_res["path"]]
        manifest = build_publish_manifest(
            show=show, sequence=seq, shot=shot, version=ver, artist=artist,
            frame_start=fs, frame_end=fe, handles=handles, fps=fps, ocio_view=ocio_view,
            files=outputs, camera_focal_mm=focal_mm, overscan_percent=ov_pct,
            notes=str(p.get("burnin_notes") or ""),
        )

        review_html_path = None
        if dfmt == "REVIEW_HTML":
            html_str = render_dailies_review_html(
                manifest=manifest,
                slate_png_bytes=encode_png_rgb_u8_bytes(slate_rgb),
                burnin_png_bytes=encode_png_rgb_u8_bytes(burnin_preview),
            )
            hp = _atomic_write_text(explicit_fp or (out_dir / f"{stem}_dailies_review.html"), html_str)
            review_html_path = str(hp)
            outputs.append(review_html_path)
            manifest["outputs"] = list(outputs)

        manifest_path = None
        if bool(p.get("kitsu_ayon_manifest", True)):
            mp = _atomic_write_text(out_dir / f"{stem}_publish_manifest.json", json.dumps(manifest, indent=2))
            manifest_path = str(mp)
            outputs.append(manifest_path)

        checks = [
            {"name": "slate_png_written", "passed": Path(slate_res["path"]).is_file(), "actual": slate_res["bytes"]},
            {"name": "burnin_png_written", "passed": Path(burnin_res["path"]).is_file(), "actual": burnin_res["bytes"]},
        ]
        if dfmt == "REVIEW_HTML":
            checks.append({"name": "review_html_written", "passed": bool(review_html_path and Path(review_html_path).is_file()), "actual": review_html_path})

        return make_measured_receipt(
            "vfx_shot_ops", op,
            measured={
                "dailies_format": dfmt, "shot": shot, "version": ver,
                "burnin_source": burnin_source,
                "slate_png": slate_res, "burnin_png": burnin_res,
                "review_html": review_html_path,
                "publish_manifest": manifest_path, "ocio_view": ocio_view, "focal_mm": focal_mm,
            },
            artifacts=outputs, external_effects=outputs,
            checks=checks,
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "PREFLIGHT_VFX_QUEUE":
        enabled = _collect_enabled_pass_flags(view_layer)
        lgs = [lg.name for lg in getattr(view_layer, "lightgroups", ())]
        pct = max(1, int(getattr(scene.render, "resolution_percentage", 100))) / 100.0
        eff_w = max(1, int(round(scene.render.resolution_x * pct)))
        eff_h = max(1, int(round(scene.render.resolution_y * pct)))
        c_levels = int(getattr(view_layer, "pass_cryptomatte_depth", 6))
        mem = estimate_aov_memory_mb(eff_w, eff_h, enabled, light_groups=lgs, crypto_levels=c_levels)

        tex_bytes = 0
        for img in bpy.data.images:
            if img.name in {"Render Result", "Viewer Node"}:
                continue
            iw, ih = int(img.size[0]), int(img.size[1])
            tiles = max(1, len(getattr(img, "tiles", ()))) if getattr(img, "source", "") == "TILED" else 1
            if iw > 0 and ih > 0:
                tex_bytes += iw * ih * 4 * (4 if getattr(img, "is_float", False) else 1) * tiles
            elif getattr(img, "filepath", ""):
                # Unloaded external texture conservative estimate (2K RGBA8 per tile).
                tex_bytes += 2048 * 2048 * 4 * tiles

        total_polys = 0
        max_subd = 0
        for obj in scene.objects:
            if obj.type == "MESH" and not obj.hide_render:
                base_p = len(obj.data.polygons)
                obj_mult = 1
                for m in obj.modifiers:
                    if m.type == "SUBSURF" and getattr(m, "show_render", True):
                        lvl = max(0, min(6, int(getattr(m, "render_levels", 0))))
                        max_subd = max(max_subd, lvl)
                        obj_mult *= (4 ** lvl)
                total_polys += base_p * obj_mult
        fs = int(p["frame_start"]) if p.get("frame_start") is not None else int(scene.frame_start)
        fe = int(p["frame_end"]) if p.get("frame_end") is not None else int(scene.frame_end)
        pf = compute_vfx_queue_preflight(
            width=eff_w, height=eff_h,
            frame_count=max(1, fe - fs + 1), aov_channels=mem["total_channels"],
            texture_bytes=tex_bytes, total_polygons=total_polys,
            max_subsurf_levels=max_subd, vram_budget_gb=float(p.get("vram_budget_gb", 16.0)),
        )
        return make_measured_receipt(
            "vfx_shot_ops", op, measured={**pf, "effective_resolution": [eff_w, eff_h], "view_layer": view_layer.name},
            checks=[{"name": "vfx_queue_vram_ok", "passed": pf["ok_for_budget"], "actual": pf["estimated_peak_vram_gb"]}],
            scene_changed=False, undo_steps=0, elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return make_error_receipt("vfx_shot_ops", "VALIDATION", f"Unknown vfx_shot_ops operation: {op}")
