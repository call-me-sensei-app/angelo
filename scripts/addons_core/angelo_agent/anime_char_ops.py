# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 staged kernels for the 6 Wave 4 anime character pipeline operations.

All operations run strictly on disposable staged IDs owned by ``StagedActionContext``
and commit atomically with full rollback/Undo support across Metal, Vulkan and OpenGL.
"""

import json
import math

import bmesh
import bpy

from . import perf_flags

from .action_budget import _modifier_bound, _update_stage
from .action_context import _mesh, _readback, _require_subdivision, _set_initial_transform
from .anime_char_body import build_anime_body
from .anime_char_check import evaluate_anime_character_check
from .anime_char_common import LANDMARK_PROP, compute_proportions
from .anime_char_eyes import create_anime_eye_kit
from .anime_char_garment import create_anime_garment_fit
from .anime_char_hair import create_anime_hair_style
from .anime_char_head import build_anime_head
from .anime_char_sdf import apply_face_sdf_shader
from .anime_char_shaders import build_toon_material
from .program_names import name_created
from .refusal_codes import RefusalError


def _register_created_object(context, obj, wanted_name, alias_raw, kind):
    """Link ``obj`` into stage, register optional ``alias`` and exact program-ordered name."""
    context.add_object(obj, alias_raw)
    alias = ('$' + alias_raw) if alias_raw else None
    committed = name_created(context, obj, wanted_name, alias, bpy.data.objects.get)
    if committed != wanted_name:
        raise RefusalError(f'{kind} NAME_TAKEN: another object is named {wanted_name[:64]!r}', code='VALIDATION')
    return committed, alias


def _bake_subdiv_levels(context, obj, levels):
    """Apply smooth Catmull-Clark subdivision into ``obj.data`` preserving UVs and vertex groups."""
    _require_subdivision(levels)
    mod = obj.modifiers.new('_AngeloBaseSubdiv', 'SUBSURF')
    mod.levels = levels
    mod.render_levels = levels
    mod.subdivision_type = 'CATMULL_CLARK'
    _update_stage(context)
    eval_obj = obj.evaluated_get(context.view_layer.depsgraph)
    eval_mesh = eval_obj.to_mesh(preserve_all_data_layers=True, depsgraph=context.view_layer.depsgraph)
    try:
        bm = bmesh.new()
        try:
            bm.from_mesh(eval_mesh)
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            bm.to_mesh(obj.data)
        finally:
            bm.free()
    finally:
        eval_obj.to_mesh_clear()
    obj.modifiers.remove(mod)
    obj.data.shade_smooth()


def apply_anime_character_base(context, operation):
    """Generate a parametric clean-quad anime head + stylized body with stored anatomical landmarks."""
    params = operation['parameters']
    prop = compute_proportions(params)
    mesh = context.track_id(bpy.data.meshes.new(params['name']))

    vgroup_sets = {
        'angelo_head': set(), 'angelo_scalp': set(), 'angelo_face': set(),
        'angelo_eye_socket_l': set(), 'angelo_eye_socket_r': set(), 'angelo_mouth': set(),
        'angelo_torso': set(), 'angelo_legs': set(), 'angelo_arms': set(),
    }
    bm = bmesh.new()
    try:
        uv_layer = bm.loops.layers.uv.new('UVMap')
        neck_ring, landmarks = build_anime_head(bm, prop, uv_layer, vgroup_sets)
        build_anime_body(bm, neck_ring, prop, uv_layer, vgroup_sets, landmarks)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.verts.index_update()
        vg_indices = {name: sorted(v.index for v in verts if v.is_valid) for name, verts in vgroup_sets.items()}
        n_faces = len(bm.faces)
        n_quads = sum(1 for f in bm.faces if len(f.verts) == 4)
        bm.to_mesh(mesh)
    finally:
        bm.free()

    mesh.shade_smooth()
    skin_mat = build_toon_material(
        context, f"{params['name'][:52]}_Skin", params['skin_color'],
        shadow_color=[params['skin_color'][0] * 0.84, params['skin_color'][1] * 0.72,
                      params['skin_color'][2] * 0.76, float(params['skin_color'][3])],
        rim_strength=0.16, shadow_size=0.62, shadow_smooth=0.05, fill_strength=0.78,
    )
    mesh.materials.append(skin_mat)

    obj = context.track_id(bpy.data.objects.new(params['name'], mesh))
    _set_initial_transform(obj, params)
    if perf_flags.p1_treegen_tiers() and params.get('rotation_deg') is not None:
        obj.rotation_mode = 'XYZ'
        obj.rotation_euler = [math.radians(float(a)) for a in params['rotation_deg']]
    for vg_name, idxs in vg_indices.items():
        vg = obj.vertex_groups.new(name=vg_name)
        if idxs:
            vg.add(idxs, 1.0, 'REPLACE')
    obj[LANDMARK_PROP] = json.dumps(landmarks, sort_keys=True)

    committed, alias = _register_created_object(context, obj, params['name'], params['alias'], 'anime_character_base')
    subdiv = int(params['subdiv_levels'])
    if subdiv > 0:
        _bake_subdiv_levels(context, obj, subdiv)
        n_faces = len(mesh.polygons)
        n_quads = sum(1 for p in mesh.polygons if len(p.vertices) == 4)

    return _readback(
        obj, operation,
        created=True,
        alias=alias,
        object=committed,
        name=committed,
        style=params['style'],
        body_type=params['body_type'],
        part=params['part'],
        pose=params['pose'],
        subdiv_levels=subdiv,
        quad_ratio=round(n_quads / max(1, n_faces), 5),
        material=skin_mat.name,
        landmarks=landmarks,
    )


def apply_anime_eye_kit(context, obj, operation):
    """Attach curved sclera, procedural parallax iris, 3D lashes, brows & mouth interior to ``obj``."""
    _mesh(context, obj, readonly=True)
    params = operation['parameters']
    kit_obj, mats = create_anime_eye_kit(context, obj, params)
    committed, alias = _register_created_object(context, kit_obj, params['name_prefix'], params['alias'], 'anime_eye_kit')
    return _readback(
        kit_obj, operation,
        target_read_only=True,
        created=True,
        alias=alias,
        object=committed,
        name=committed,
        eye_shape=params['eye_shape'],
        highlight_style=params['highlight_style'],
        face_curve_preset=params.get('face_curve_preset', 'NONE'),
        face_curves_built=int(kit_obj.get('angelo_face_curves_count', 0)),
        pupil_shape=str(kit_obj.get('angelo_pupil_shape', params.get('pupil_shape', 'CIRCLE'))),
        pupil_accents=int(kit_obj.get('angelo_pupil_accents', 0)),
        include_mouth_interior=bool(params['include_mouth_interior']),
        materials=[m.name for m in mats],
    )


def apply_anime_hair_style(context, obj, operation):
    """Create a fitted hairstyle and report its resolved cut and guide settings."""
    _mesh(context, obj, readonly=True)
    params = operation['parameters']
    hair_obj, hair_mat, arm_obj = create_anime_hair_style(context, obj, params)
    committed, alias = _register_created_object(context, hair_obj, params['name'], params['alias'], 'anime_hair_style')
    arm_name = None
    if arm_obj is not None:
        arm_name = name_created(context, arm_obj, arm_obj.name, None, bpy.data.objects.get)
    return _readback(
        hair_obj, operation,
        target_read_only=True,
        created=True,
        alias=alias,
        object=committed,
        name=committed,
        bangs=params['bangs'],
        back_style=params['back_style'],
        length=params['length'],
        fringe_length=params['fringe_length'],
        guide_count=len(params['guides']),
        scalp_cap=params['scalp_cap'],
        side_locks=params['side_locks'],
        ahoge=bool(params['ahoge']),
        seed=int(params['seed']),
        clearance_mm=float(params['clearance_mm']),
        material=hair_mat.name,
        physics_armature=arm_name,
    )


def apply_anime_face_sdf_shader(context, obj, operation):
    """Generate and assign the 2D Anime Face Shadow SDF texture & EEVEE/Cycles Shader Node Group."""
    _mesh(context, obj, slots=True)
    params = operation['parameters']
    light_obj = None
    if params['light_target'] is not None:
        light_obj = context.resolve(params['light_target'])
        if light_obj.type != 'LIGHT':
            raise RefusalError('anime_face_sdf_shader light_target must resolve to a LIGHT object', code='VALIDATION')
    info = apply_face_sdf_shader(context, obj, params, light_obj=light_obj)
    return _readback(obj, operation, **info)


def apply_anime_garment_fit(context, obj, operation):
    """Fit a starter preset or custom garment onto ``obj`` with BVH zero-clipping & non-destructive mask."""
    params = operation['parameters']
    mask_body = bool(params['mask_covered_body'])
    _mesh(context, obj, readonly=(not mask_body))
    custom_obj = None
    if params['garment_object'] is not None:
        custom_obj = context.resolve(params['garment_object'])
        _mesh(context, custom_obj, readonly=True)
    garment_obj, info = create_anime_garment_fit(context, obj, params, custom_garment_obj=custom_obj)
    committed, alias = _register_created_object(context, garment_obj, params['name'], params['alias'], 'anime_garment_fit')
    if mask_body:
        _modifier_bound(context, obj, prospective=True)
    extra = {'target_read_only': True} if not mask_body else {}
    return _readback(
        garment_obj, operation,
        created=True,
        alias=alias,
        object=committed,
        name=committed,
        **extra,
        **info,
    )


def apply_anime_character_check(context, obj, operation):
    """Run read-only quantitative anime character QC across base, eyes, hair & garments."""
    _mesh(context, obj, readonly=True)
    params = operation['parameters']
    eye_objs = [context.resolve(ref) for ref in params['eyes']]
    hair_objs = [context.resolve(ref) for ref in params['hair']]
    garment_objs = [context.resolve(ref) for ref in params['garments']]
    for item in eye_objs + hair_objs + garment_objs:
        _mesh(context, item, readonly=True)
    _update_stage(context)
    report = evaluate_anime_character_check(obj, eye_objs, hair_objs, garment_objs)
    return _readback(obj, operation, target_read_only=True, **report)


def dispatch_anime_character_op(context, obj, operation):
    """Dispatch the 5 target-taking Wave 4 anime character kernels."""
    kind = operation['kind']
    if kind == 'anime_eye_kit':
        return apply_anime_eye_kit(context, obj, operation)
    if kind == 'anime_hair_style':
        return apply_anime_hair_style(context, obj, operation)
    if kind == 'anime_face_sdf_shader':
        return apply_anime_face_sdf_shader(context, obj, operation)
    if kind == 'anime_garment_fit':
        return apply_anime_garment_fit(context, obj, operation)
    if kind == 'anime_character_check':
        return apply_anime_character_check(context, obj, operation)
    raise RefusalError(f'Unknown anime character op: {kind!r}', code='INTERNAL_ERROR')
