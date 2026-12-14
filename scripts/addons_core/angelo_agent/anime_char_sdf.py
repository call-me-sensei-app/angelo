# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Genshin / Star-Rail style 2D Anime Face Shadow SDF generator & Blender 5.3 Shader Node Group.

Generates a crisp, landmark-aligned, bilaterally mirrorable 2D Face Shadow SDF threshold map
packed into a Blender Image and wired into an EEVEE Next + Cycles compatible Shader Node Group
with linear-decoded AgX/Standard palette, subtle forehead bangs AO shadow, rosy cheek blush,
Fresnel rim, chin-to-neck continuity, and optional live light_target tracking.
"""

import math
import struct
import zlib

import bpy
import numpy as np
from mathutils import Vector

from . import color_spaces, material_display_sync
from .action_anime_shaders import _by_id, _ensure_node_tree
from .anime_char_common import read_landmarks
from .anime_char_shaders import build_toon_material, srgb_to_linear_rgba


def _math(tree, op, a=None, b=None, clamp=False):
    n = tree.nodes.new('ShaderNodeMath')
    n.operation = op
    n.use_clamp = clamp
    for idx, val in ((0, a), (1, b)):
        if val is None:
            continue
        if isinstance(val, (int, float)):
            n.inputs[idx].default_value = float(val)
        else:
            tree.links.new(val, n.inputs[idx])
    return n.outputs['Value']


def _vmath(tree, op, a=None, b=None, scale=None):
    n = tree.nodes.new('ShaderNodeVectorMath')
    n.operation = op
    if a is not None:
        tree.links.new(a, n.inputs[0])
    if b is not None:
        tree.links.new(b, n.inputs[1])
    if scale is not None:
        if isinstance(scale, (int, float)):
            n.inputs['Scale'].default_value = float(scale)
        else:
            tree.links.new(scale, n.inputs['Scale'])
    return n.outputs['Value'] if op == 'DOT_PRODUCT' else n.outputs['Vector']


def _mix_rgba(tree, fac, a, b, blend='MIX', clamp_res=False):
    n = tree.nodes.new('ShaderNodeMix')
    n.data_type = 'RGBA'
    n.blend_type = blend
    n.clamp_factor = True
    n.clamp_result = clamp_res
    tree.links.new(fac, _by_id(n.inputs, 'Factor_Float'))
    tree.links.new(a, _by_id(n.inputs, 'A_Color'))
    tree.links.new(b, _by_id(n.inputs, 'B_Color'))
    return _by_id(n.outputs, 'Result_Color')


def _gaussian_blur_2d(arr, sigma):
    """Fast separable 2D Gaussian smooth in pure NumPy (zero scipy dependency)."""
    radius = max(1, int(math.ceil(2.5 * sigma)))
    x = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (x / max(sigma, 1e-4)) ** 2)
    kernel /= kernel.sum()
    padded = np.pad(arr, ((0, 0), (radius, radius)), mode='edge')
    tmp = sum(w * padded[:, k:k + arr.shape[1]] for k, w in enumerate(kernel))
    padded2 = np.pad(tmp, ((radius, radius), (0, 0)), mode='edge')
    return sum(w * padded2[k:k + arr.shape[0], :] for k, w in enumerate(kernel))


def _smin(a, b, k):
    """Polynomial smooth minimum for crisp organic SDF feature blending."""
    h = np.clip(0.5 + 0.5 * (b - a) / np.maximum(k, 1e-5), 0.0, 1.0)
    return b * (1.0 - h) + a * h - k * h * (1.0 - h)


def _smoothstep_np(e0, e1, x):
    t = np.clip((x - e0) / np.maximum(e1 - e0, 1e-6), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def generate_face_sdf_pixels(
    resolution, v_lo=0.44, v_hi=0.94, *, nose_fy=0.34, eye_fy=0.45, brow_fy=0.57, mouth_fy=0.22,
):
    """Generate a crisp, landmark-aligned 2D Anime Face Shadow SDF map (res x res, float32 RGBA).

    Encoded for light from the character's right (-X, U < 0.5 lit, U > 0.5 shadow).
    Calibrated so 25-40 deg portrait key lighting engages a crisp stylized anime nose triangle
    and gentle far-cheek wrap, while 55-90 deg sweeps smoothly across the far cheek with a lit
    under-eye pocket. Mirrored cleanly across U = 0.5 when light moves to the left (+X).
    """
    res = int(resolution)
    u, v = np.meshgrid(np.linspace(0.0, 1.0, res, dtype=np.float32),
                       np.linspace(0.0, 1.0, res, dtype=np.float32))
    fx = (u - 0.5) / 0.44
    fy = (v - v_lo) / max(v_hi - v_lo, 0.1)

    # Smooth base cheek sweep: U=0.25 (fx=-0.57) -> ~0.82, U=0.75 (fx=+0.57) -> ~0.23.
    sdf = 0.53 - 0.52 * np.clip(fx, -1.04, 1.04)

    # 1. Crisp triangular anime nose shadow on shadow side (engages cleanly at 24-38 deg key!).
    ny_lo, ny_hi = float(nose_fy) - 0.048, float(nose_fy) + 0.115
    ny_t = np.clip((fy - ny_lo) / max(ny_hi - ny_lo, 0.04), 0.0, 1.0)
    # Tapered right-triangle width: wider near nose tip, sharp delicate tip at upper bridge.
    nose_w = 0.155 * (1.0 - 0.80 * (ny_t ** 0.85))
    in_y = _smoothstep_np(ny_lo - 0.018, ny_lo + 0.018, fy) * (1.0 - _smoothstep_np(ny_hi - 0.025, ny_hi + 0.018, fy))
    in_x_left = _smoothstep_np(-0.022, 0.012, fx)
    in_x_right = 1.0 - _smoothstep_np(nose_w - 0.024, nose_w + 0.024, fx)
    nose_mask = in_y * in_x_left * in_x_right
    nose_target = 0.095 + 0.045 * (fx / np.maximum(nose_w, 0.02)) + 0.045 * ny_t
    sdf = _smin(sdf, np.where(nose_mask > 0.01, nose_target + (1.0 - nose_mask) * 0.55, 1.0), 0.045)

    # 2. Painterly far-cheek S-curve + bright under-eye cheek pocket (Rembrandt anime curve).
    eye_pocket = np.exp(-((fy - (float(eye_fy) - 0.07)) / 0.11) ** 2) * np.exp(-((fx - 0.34) / 0.24) ** 2)
    sdf += 0.115 * eye_pocket
    # Temple & far-jaw sculptural wrap so 35-45 deg lighting frames the far side cleanly.
    temple_wrap = np.exp(-((fy - (float(brow_fy) + 0.04)) / 0.20) ** 2) * _smoothstep_np(0.28, 0.72, fx)
    jaw_wrap = _smoothstep_np(0.25, 0.75, fx) * (1.0 - _smoothstep_np(0.06, 0.32, fy))
    sdf -= 0.12 * temple_wrap + 0.11 * jaw_wrap

    # 3. Subtle under-lip crease shadow (only appears gently under oblique side light, never a chin mole!)
    lip_mask = np.exp(-((fy - (float(mouth_fy) - 0.012)) / 0.018) ** 2) * np.exp(-((fx - 0.04) / 0.11) ** 2)
    sdf = _smin(sdf, 0.34 + (1.0 - lip_mask) * 0.50, 0.05)
    brow_oh = np.exp(-((fy - (float(brow_fy) - 0.025)) / 0.036) ** 2) * np.exp(-((fx - 0.24) / 0.26) ** 2)
    sdf -= 0.085 * brow_oh

    # Light anti-alias blur only (preserves crisp cel anime nose/cheek silhouette).
    sdf = np.clip(_gaussian_blur_2d(np.clip(sdf, 0.02, 0.98), max(0.55, res / 260.0)), 0.01, 0.99).astype(np.float32)
    rgba = np.ones((res, res, 4), dtype=np.float32)
    rgba[:, :, :3] = sdf[:, :, None]
    return rgba.ravel()


def _encode_sdf_png(sdf_2d):
    """Encode a 2D float32 [0..1] array (bottom-to-top rows) into a compact 8-bit grayscale PNG."""
    h, w = sdf_2d.shape
    u8 = np.clip(np.rint(sdf_2d[::-1, :] * 255.0), 0, 255).astype(np.uint8)
    raw = np.empty((h, w + 1), dtype=np.uint8)
    raw[:, 0] = 0
    raw[:, 1:] = u8

    def _chunk(tag, payload):
        return struct.pack('>I', len(payload)) + tag + payload + struct.pack('>I', zlib.crc32(tag + payload) & 0xffffffff)

    ihdr = struct.pack('>IIBBBBB', w, h, 8, 0, 0, 0, 0)
    return b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', ihdr) + _chunk(b'IDAT', zlib.compress(raw.tobytes(), 6)) + _chunk(b'IEND', b'')


def _create_sdf_image(context, name, resolution, v_lo, v_hi, feat_fy):
    pixels = generate_face_sdf_pixels(resolution, v_lo=v_lo, v_hi=v_hi, **feat_fy)
    sdf_2d = pixels.reshape((int(resolution), int(resolution), 4))[:, :, 0]
    png_bytes = _encode_sdf_png(sdf_2d)
    img = context.track_id(bpy.data.images.new(name, width=resolution, height=resolution, alpha=False, float_buffer=False))
    img.filepath = f'//{name}.png'
    img.file_format = 'PNG'
    color_spaces.mark_stored(img.colorspace_settings)
    img.pack(data=png_bytes, data_len=len(png_bytes))
    img.source = 'FILE'
    return img


def _add_group_socket(tree, name, in_out, socket_type, default=None):
    sock = tree.interface.new_socket(name=name, in_out=in_out, socket_type=socket_type)
    if default is not None and hasattr(sock, 'default_value'):
        sock.default_value = default
    return sock


def _add_uv_blush_mask(tree, u_sock, v_sock, v_blush):
    """Build bilaterally symmetric soft rosy anime upper-cheek blush mask in UV space."""
    abs_u = _math(tree, 'ABSOLUTE', _math(tree, 'SUBTRACT', u_sock, 0.5))
    sx = _math(tree, 'DIVIDE', _math(tree, 'SUBTRACT', abs_u, 0.190), 0.115)
    sy = _math(tree, 'DIVIDE', _math(tree, 'SUBTRACT', v_sock, v_blush), 0.038)
    r2 = _math(tree, 'ADD', _math(tree, 'MULTIPLY', sx, sx), _math(tree, 'MULTIPLY', sy, sy))
    mr = tree.nodes.new('ShaderNodeMapRange')
    mr.clamp, mr.interpolation_type = True, 'SMOOTHSTEP'
    mr.inputs['From Min'].default_value, mr.inputs['From Max'].default_value = 0.0, 1.0
    mr.inputs['To Min'].default_value, mr.inputs['To Max'].default_value = 1.0, 0.0
    tree.links.new(r2, mr.inputs['Value'])
    return mr.outputs['Result']


def _add_forehead_bangs_ao(ng, lit_sock, v_sock, v_eye, v_brow):
    """Subtle AO-driven forehead shadow drop from overhanging bangs (100% EEVEE Next + Cycles safe)."""
    ao = ng.nodes.new('ShaderNodeAmbientOcclusion')
    ao.samples = 8
    ao.only_local = False
    ao.inputs['Distance'].default_value = 0.048

    ao_mr = ng.nodes.new('ShaderNodeMapRange')
    ao_mr.clamp, ao_mr.interpolation_type = True, 'SMOOTHSTEP'
    ao_mr.inputs['From Min'].default_value = 0.44
    ao_mr.inputs['From Max'].default_value = 0.90
    ao_mr.inputs['To Min'].default_value = 0.22
    ao_mr.inputs['To Max'].default_value = 1.0
    ng.links.new(ao.outputs['AO'], ao_mr.inputs['Value'])

    # Gate strongly to upper forehead/temples (above eyes) so bald faces and eye sockets stay spotless.
    fore_mr = ng.nodes.new('ShaderNodeMapRange')
    fore_mr.clamp, fore_mr.interpolation_type = True, 'SMOOTHSTEP'
    fore_mr.inputs['From Min'].default_value = float(v_eye)
    fore_mr.inputs['From Max'].default_value = float(v_brow) + 0.025
    fore_mr.inputs['To Min'].default_value = 0.0
    fore_mr.inputs['To Max'].default_value = 0.88
    ng.links.new(v_sock, fore_mr.inputs['Value'])

    # mix(1.0, ao_mr, fore_mr) -> 1.0 below eyes, ao_mr under bangs on forehead.
    mix_ao = ng.nodes.new('ShaderNodeMix')
    mix_ao.data_type = 'FLOAT'
    mix_ao.clamp_factor = True
    ng.links.new(fore_mr.outputs['Result'], _by_id(mix_ao.inputs, 'Factor_Float'))
    _by_id(mix_ao.inputs, 'A_Float').default_value = 1.0
    ng.links.new(ao_mr.outputs['Result'], _by_id(mix_ao.inputs, 'B_Float'))
    return _math(ng, 'MULTIPLY', lit_sock, _by_id(mix_ao.outputs, 'Result_Float'), clamp=True)


def _build_face_sdf_node_group(context, group_name, sdf_img, v_blush, v_eye, v_brow):
    """Build reusable Blender 5.3 AnimeFaceSDF ShaderNodeTree (100% EEVEE Next + Cycles safe)."""
    ng = context.track_id(bpy.data.node_groups.new(group_name, 'ShaderNodeTree'))
    _add_group_socket(ng, 'LightDir', 'INPUT', 'NodeSocketVector', (0.52, -0.74, 0.42))
    _add_group_socket(ng, 'SkinColor', 'INPUT', 'NodeSocketColor', srgb_to_linear_rgba((0.98, 0.85, 0.78, 1.0)))
    _add_group_socket(ng, 'ShadowColor', 'INPUT', 'NodeSocketColor', srgb_to_linear_rgba((0.82, 0.62, 0.62, 1.0)))
    _add_group_socket(ng, 'BlushColor', 'INPUT', 'NodeSocketColor', srgb_to_linear_rgba((0.96, 0.56, 0.58, 1.0)))
    _add_group_socket(ng, 'BlushStrength', 'INPUT', 'NodeSocketFloat', 0.35)
    _add_group_socket(ng, 'ShadowSoftness', 'INPUT', 'NodeSocketFloat', 0.015)
    _add_group_socket(ng, 'RimColor', 'INPUT', 'NodeSocketColor', srgb_to_linear_rgba((1.0, 0.96, 0.92, 1.0)))
    _add_group_socket(ng, 'RimStrength', 'INPUT', 'NodeSocketFloat', 0.22)
    _add_group_socket(ng, 'Shader', 'OUTPUT', 'NodeSocketShader')

    g_in = ng.nodes.new('NodeGroupInput')
    g_out = ng.nodes.new('NodeGroupOutput')

    def _world_axis(vec, label):
        vt = ng.nodes.new('ShaderNodeVectorTransform')
        vt.name = vt.label = label
        vt.vector_type, vt.convert_from, vt.convert_to = 'VECTOR', 'OBJECT', 'WORLD'
        vt.inputs['Vector'].default_value = vec
        return _vmath(ng, 'NORMALIZE', vt.outputs['Vector'])

    head_fwd = _world_axis((0.0, -1.0, 0.0), 'HeadForward')
    head_right = _world_axis((-1.0, 0.0, 0.0), 'HeadRight')
    head_up = _world_axis((0.0, 0.0, 1.0), 'HeadUp')

    l_norm = _vmath(ng, 'NORMALIZE', g_in.outputs['LightDir'])
    l_vert = _vmath(ng, 'SCALE', head_up, scale=_vmath(ng, 'DOT_PRODUCT', l_norm, head_up))
    l_horiz = _vmath(ng, 'NORMALIZE', _vmath(
        ng, 'ADD', _vmath(ng, 'SUBTRACT', l_norm, l_vert), _vmath(ng, 'SCALE', head_fwd, scale=1e-4),
    ))
    f_dot = _vmath(ng, 'DOT_PRODUCT', head_fwd, l_horiz)
    r_dot = _vmath(ng, 'DOT_PRODUCT', head_right, l_horiz)

    f_clamp = ng.nodes.new('ShaderNodeClamp')
    f_clamp.inputs['Min'].default_value, f_clamp.inputs['Max'].default_value = -0.9999, 0.9999
    ng.links.new(f_dot, f_clamp.inputs['Value'])
    thr = _math(ng, 'DIVIDE', _math(ng, 'ARCCOSINE', f_clamp.outputs['Result']), math.pi)

    tc = ng.nodes.new('ShaderNodeTexCoord')
    sep = ng.nodes.new('ShaderNodeSeparateXYZ')
    ng.links.new(tc.outputs['UV'], sep.inputs['Vector'])

    is_left = _math(ng, 'LESS_THAN', r_dot, 0.0)
    u_flip = _math(ng, 'SUBTRACT', 1.0, sep.outputs['X'])
    u_pick = ng.nodes.new('ShaderNodeMix')
    u_pick.data_type = 'FLOAT'
    ng.links.new(is_left, _by_id(u_pick.inputs, 'Factor_Float'))
    ng.links.new(sep.outputs['X'], _by_id(u_pick.inputs, 'A_Float'))
    ng.links.new(u_flip, _by_id(u_pick.inputs, 'B_Float'))

    uv_comb = ng.nodes.new('ShaderNodeCombineXYZ')
    ng.links.new(_by_id(u_pick.outputs, 'Result_Float'), uv_comb.inputs['X'])
    ng.links.new(sep.outputs['Y'], uv_comb.inputs['Y'])

    tex = ng.nodes.new('ShaderNodeTexImage')
    tex.name = tex.label = 'FaceShadowSDF'
    tex.image, tex.interpolation, tex.extension = sdf_img, 'Linear', 'EXTEND'
    ng.links.new(uv_comb.outputs['Vector'], tex.inputs['Vector'])

    diff = _math(ng, 'SUBTRACT', tex.outputs['Color'], thr)
    lit_mask = ng.nodes.new('ShaderNodeMapRange')
    lit_mask.clamp, lit_mask.interpolation_type = True, 'SMOOTHSTEP'
    lit_mask.inputs['To Min'].default_value, lit_mask.inputs['To Max'].default_value = 0.0, 1.0
    ng.links.new(diff, lit_mask.inputs['Value'])
    ng.links.new(_math(ng, 'MULTIPLY', g_in.outputs['ShadowSoftness'], -1.0), lit_mask.inputs['From Min'])
    ng.links.new(g_in.outputs['ShadowSoftness'], lit_mask.inputs['From Max'])

    eff_lit = _add_forehead_bangs_ao(ng, lit_mask.outputs['Result'], sep.outputs['Y'], v_eye, v_brow)
    skin_col = _mix_rgba(ng, eff_lit, g_in.outputs['ShadowColor'], g_in.outputs['SkinColor'])

    blush_uv = _add_uv_blush_mask(ng, sep.outputs['X'], sep.outputs['Y'], v_blush)
    blush_fac = _math(ng, 'MULTIPLY', blush_uv, _math(ng, 'MULTIPLY', g_in.outputs['BlushStrength'], 0.65), clamp=True)
    blushed = _mix_rgba(ng, blush_fac, skin_col, g_in.outputs['BlushColor'])

    lw = ng.nodes.new('ShaderNodeLayerWeight')
    lw.inputs['Blend'].default_value = 0.44
    rim_mr = ng.nodes.new('ShaderNodeMapRange')
    rim_mr.clamp, rim_mr.interpolation_type = True, 'SMOOTHSTEP'
    rim_mr.inputs['From Min'].default_value, rim_mr.inputs['From Max'].default_value = 0.70, 0.92
    ng.links.new(lw.outputs['Facing'], rim_mr.inputs['Value'])
    rim_fac = _math(ng, 'MULTIPLY', rim_mr.outputs['Result'],
                    _math(ng, 'MULTIPLY', g_in.outputs['RimStrength'], 0.38), clamp=True)
    final_col = _mix_rgba(ng, rim_fac, blushed, g_in.outputs['RimColor'], blend='ADD', clamp_res=True)

    emit = ng.nodes.new('ShaderNodeEmission')
    emit.inputs['Strength'].default_value = 0.90
    ng.links.new(final_col, emit.inputs['Color'])
    ng.links.new(emit.outputs['Emission'], g_out.inputs['Shader'])
    return ng


def _light_direction(params, target_obj, light_obj):
    if light_obj is not None:
        l_type = getattr(getattr(light_obj, 'data', None), 'type', 'SUN')
        if l_type == 'POINT':
            lm = read_landmarks(target_obj)
            vec = light_obj.matrix_world.translation - (target_obj.matrix_world @ Vector(lm['head_center']))
            if vec.length > 1e-6:
                return vec.normalized()
        vec = light_obj.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0))
        if vec.length > 1e-6:
            return vec.normalized()
    az = math.radians(float(params['light_azimuth_deg']))
    el = math.radians(float(params['light_elevation_deg']))
    return Vector((-math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el))).normalized()


def _attach_native_light_drivers(tree, light_obj, group_node):
    """Bind 3 native TRANSFORMS drivers (no Python!) so rotating a SUN/SPOT/AREA light updates the SDF live."""
    if getattr(getattr(light_obj, 'data', None), 'type', 'SUN') == 'POINT':
        return False
    comb = tree.nodes.new('ShaderNodeCombineXYZ')
    comb.name = comb.label = 'LightWorldEuler'
    rot = tree.nodes.new('ShaderNodeVectorRotate')
    rot.name = rot.label = 'LightDirFromEuler'
    rot.rotation_type = 'EULER_XYZ'
    rot.inputs['Vector'].default_value = (0.0, 0.0, 1.0)
    euler = light_obj.matrix_world.to_euler('XYZ')
    for axis, tr_type, val in (('X', 'ROT_X', euler.x), ('Y', 'ROT_Y', euler.y), ('Z', 'ROT_Z', euler.z)):
        vnode = tree.nodes.new('ShaderNodeValue')
        vnode.name = vnode.label = f'LightRot{axis}'
        vnode.outputs[0].default_value = float(val)
        fcu = vnode.outputs[0].driver_add('default_value')
        fcu.driver.type = 'AVERAGE'
        var = fcu.driver.variables.new()
        var.name, var.type = f'r{axis.lower()}', 'TRANSFORMS'
        var.targets[0].id = light_obj
        var.targets[0].transform_type = tr_type
        var.targets[0].transform_space = 'WORLD_SPACE'
        var.targets[0].rotation_mode = 'XYZ'
        tree.links.new(vnode.outputs[0], comb.inputs[axis])
    tree.links.new(comb.outputs['Vector'], rot.inputs['Rotation'])
    tree.links.new(rot.outputs['Vector'], group_node.inputs['LightDir'])
    return True


def _detect_face_uv_range(obj):
    mesh = obj.data
    vg = obj.vertex_groups.get('angelo_face')
    if vg is not None and mesh.uv_layers:
        face_verts = {v.index for v in mesh.vertices if any(g.group == vg.index and g.weight > 0.5 for g in v.groups)}
        uv_data = mesh.uv_layers.active.data
        vs = [uv_data[lp.index].uv[1] for lp in mesh.loops if lp.vertex_index in face_verts]
        if vs and (max(vs) - min(vs)) > 0.15:
            return min(vs), max(vs)
    return (0.44, 0.94) if obj.get('angelo_anime_landmarks') else (0.05, 0.95)


def _landmark_feature_fy(obj, v_lo, v_hi):
    """Map actual head landmarks into normalized SDF fy in [0, 1] so nose/brow shadows sit exact."""
    lm = read_landmarks(obj)
    cz = float(lm['head_center'][2])
    rz = max(float(lm.get('head_radii', [0.1, 0.11, 0.12])[2]), 1e-4)
    span = max(v_hi - v_lo, 0.1)

    def _to_fy(z_val):
        v_est = 0.44 + 0.50 * max(0.0, min(1.0, (z_val - (cz - rz)) / (2.0 * rz)))
        return max(0.08, min(0.92, (v_est - v_lo) / span))

    return {
        'nose_fy': _to_fy(float(lm['nose_tip'][2])),
        'eye_fy': _to_fy(float(lm['eye_l'][2])),
        'brow_fy': _to_fy(float(lm['brow_l'][2])),
        'mouth_fy': _to_fy(float(lm['mouth_center'][2])),
    }


def apply_face_sdf_shader(context, obj, params, light_obj=None):
    """Build SDF image + ShaderNodeGroup + matched face/body materials and assign cleanly to ``obj``."""
    mesh = obj.data
    v_lo, v_hi = _detect_face_uv_range(obj)
    feat_fy = _landmark_feature_fy(obj, v_lo, v_hi) if obj.get('angelo_anime_landmarks') else {
        'nose_fy': 0.34, 'eye_fy': 0.45, 'brow_fy': 0.57, 'mouth_fy': 0.22,
    }
    res = int(params['sdf_resolution'])
    base_name = obj.name[:40]
    sdf_img = _create_sdf_image(context, f'{base_name}_FaceSDF_{res}', res, v_lo, v_hi, feat_fy)

    span = v_hi - v_lo
    v_eye = v_lo + feat_fy['eye_fy'] * span
    v_brow = v_lo + feat_fy['brow_fy'] * span
    v_blush = v_lo + max(0.22, feat_fy['eye_fy'] - 0.085) * span
    ng = _build_face_sdf_node_group(context, f'{base_name}_FaceSDF_Group', sdf_img, v_blush, v_eye, v_brow)

    face_mat = context.track_id(bpy.data.materials.new(f'{base_name}_FaceSDF'))
    tree = _ensure_node_tree(context, face_mat)
    tree.nodes.clear()
    gnode = tree.nodes.new('ShaderNodeGroup')
    gnode.name = gnode.label = 'AnimeFaceSDF'
    gnode.node_tree = ng
    ldir = _light_direction(params, obj, light_obj)
    gnode.inputs['LightDir'].default_value = (ldir.x, ldir.y, ldir.z)
    gnode.inputs['SkinColor'].default_value = srgb_to_linear_rgba(params['skin_color'])
    gnode.inputs['ShadowColor'].default_value = srgb_to_linear_rgba(params['shadow_color'])
    gnode.inputs['BlushColor'].default_value = srgb_to_linear_rgba(params['blush_color'])
    gnode.inputs['BlushStrength'].default_value = float(params['blush_strength'])
    gnode.inputs['ShadowSoftness'].default_value = float(params['shadow_softness'])
    gnode.inputs['RimColor'].default_value = srgb_to_linear_rgba(params['rim_color'])
    gnode.inputs['RimStrength'].default_value = float(params['rim_strength'])

    driven = _attach_native_light_drivers(tree, light_obj, gnode) if light_obj is not None else False
    out = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(gnode.outputs['Shader'], out.inputs['Surface'])
    material_display_sync.sync(face_mat, material_display_sync.CREATED)

    outline_mods = [m for m in obj.modifiers if m.type == 'SOLIDIFY' and m.material_offset > 0]
    ink_mat = mesh.materials[-1] if (outline_mods and len(mesh.materials) > 0) else None

    face_vg = obj.vertex_groups.get('angelo_face')
    face_vert_ids = ({v.index for v in mesh.vertices if any(g.group == face_vg.index and g.weight > 0.5 for g in v.groups)}
                     if face_vg is not None else None)
    has_body = bool(face_vert_ids and len(face_vert_ids) < len(mesh.vertices))

    mesh.materials.clear()
    mesh.materials.append(face_mat)
    body_mat = None
    if has_body:
        # Energy-conserving BodySkin calibrated directly to FaceSDF's linear radiance for seamless chin->neck.
        body_mat = build_toon_material(
            context, f'{base_name}_BodySkin', params['skin_color'], params['shadow_color'],
            params['rim_color'], float(params['rim_strength']) * 0.65,
            shadow_size=0.62, shadow_smooth=0.05, fill_strength=0.84,
        )
        mesh.materials.append(body_mat)
    if ink_mat is not None:
        mesh.materials.append(ink_mat)
        for m in outline_mods:
            m.material_offset = len(mesh.materials) - 1

    for poly in mesh.polygons:
        if has_body:
            poly.material_index = 0 if sum(1 for vi in poly.vertices if vi in face_vert_ids) >= (len(poly.vertices) + 1) // 2 else 1
        else:
            poly.material_index = 0
    obj.active_material_index = 0
    return {
        'material': face_mat.name,
        'body_material': body_mat.name if body_mat else None,
        'node_group': ng.name,
        'sdf_image': sdf_img.name,
        'sdf_resolution': res,
        'light_direction': [round(ldir.x, 5), round(ldir.y, 5), round(ldir.z, 5)],
        'light_driven': driven,
        'supported_engines': 'eevee_and_cycles',
    }
