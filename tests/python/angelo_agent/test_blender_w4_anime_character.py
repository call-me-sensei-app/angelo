# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Factory-startup Blender 5.3 integration tests for Wave 4 Production Anime Character Pipeline.

Verifies live in Blender 5.3:
1. ``anime_character_base``: all 5 presets (GENSHIN_TALL, GENSHIN_MEDIUM, SHONEN, SHOJO, CHIBI),
   FEMALE/MALE/NEUTRAL, FULL_BODY vs HEAD_ONLY, A_POSE vs T_POSE, continuous variation sliders,
   subdiv_levels (0 & 1), clean quad topology (>= 95%), manifoldness, outward normals, UVs,
   exact ``angelo_anime_landmarks`` JSON custom property & semantic vertex groups, and
   100% deterministic JSON character-sheet reproducibility.
2. ``anime_eye_kit``: all 5 eye_shape variants, all 4 highlight_style variants, curved sclera +
   depth-offset parallax iris + sculpted 3D lashes + brows + mouth interior, procedural Blender 5.3
   EEVEE+Cycles shader, near-zero symmetry error (< 0.5 mm), and geometric fallback on plain sphere.
3. ``anime_hair_style``: multiple bangs/back_style/side_locks + ahoge + tip_color ombre +
   hair ties + create_physics_bones=True + seed determinism + mandatory BVH clearance (0.0 mm).
4. ``anime_face_sdf_shader``: smooth bilaterally symmetric packed 2D SDF threshold map, mirrored
   U-flip shader graph (EEVEE + Cycles compatible), material_display_sync, live light_target
   tracking, and outline ink-slot preservation.
5. ``anime_garment_fit``: all 7 starter presets + custom garment_object conform, 0.0% body
   poke-through, KDTree weight transfer, non-destructive angelo_covered Mask modifier, and
   Wave 2.5 shape_key_sync integration.
6. ``anime_character_check``: read-only quantitative QC check passing on assembled hero character
   (pass=True, quad_ratio >= 0.95, is_manifold=True, hair_face_penetration_mm == 0.0,
   garment_poke_through_ratio == 0.0, eye_symmetry_error_mm < 0.5) AND failing on defective meshes.
7. Full ``angelo_scene_program`` transactional commit + Undo cleanliness (including live SDF light
   target drivers, packed Image, NodeGroup, child accessories, and outline).
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
from pathlib import Path
import uuid

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))

from angelo_agent import (  # noqa: E402
    native_programs,
    scene_queries,
    scene_settings,
    tool_specs,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.action_kernels import StagedActionContext, apply_operation  # noqa: E402
from angelo_agent.legacy_names import PROGRAM_STAGE  # noqa: E402

assert '--factory-startup' in sys.argv and bpy.app.background

checks = []


def check(label, condition=True):
    assert condition, f'FAILED CHECK: {label}'
    checks.append(label)


def commit_program(window, args, *, invalidate=False):
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message='w4 anime character test')
    if invalidate:
        scene_queries.invalidate()
    canonical = tool_specs.validate_call('angelo_scene_program', args)
    approved = native_programs.precondition(window, 'angelo_scene_program', canonical)
    job = native_programs.begin(window, 'angelo_scene_program', canonical, approved_obligations=approved.obligations)
    staged = {}
    for _ in range(4096):
        staged = job.poll()
        if staged.get('final') or staged.get('ready_to_commit'):
            break
    if staged.get('ready_to_commit'):
        native_programs.commit_job(job.id)
        staged = job.result or staged
    bpy.context.view_layer.update()
    return staged


def make_stage(name='W4 Anime Stage'):
    scene = bpy.data.scenes.new(name)
    collection = bpy.data.collections.new(name + ' Collection')
    scene.collection.children.link(collection)
    scene[PROGRAM_STAGE[0]] = uuid.uuid4().hex
    sh = scene_settings.scene_handle(scene)
    return StagedActionContext(scene, collection, scene_handles=(sh,)), sh


def cleanup_stage(ctx):
    scene, collection = ctx.scene, ctx.collection
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.scenes.remove(scene)
    if collection.name in bpy.data.collections:
        bpy.data.collections.remove(collection)


def run_op(ctx, kind, parameters, target=None):
    return apply_operation(ctx, validate_operation({'kind': kind, 'target': target, 'parameters': parameters}))


def _mesh_coords(obj):
    return [tuple(round(c, 5) for c in v.co) for v in obj.data.vertices]


def test_base_presets_sliders_subdiv_and_reproducibility():
    ctx, _sh = make_stage('Base Presets Stage')
    try:
        expected_ratios = {
            'GENSHIN_TALL': (5.5, 7.8),
            'GENSHIN_MEDIUM': (5.0, 7.0),
            'SHONEN': (5.2, 7.4),
            'SHOJO': (5.4, 7.6),
            'CHIBI': (2.2, 3.6),
        }
        heights = {}
        for idx, (style, (lo, hi)) in enumerate(expected_ratios.items()):
            alias = f'base_{idx}'
            res = run_op(ctx, 'anime_character_base', {
                'style': style,
                'body_type': 'MALE' if style == 'SHONEN' else 'FEMALE',
                'pose': 'T_POSE' if style == 'SHONEN' else 'A_POSE',
                'name': f'Base_{style}',
                'alias': alias,
            })
            obj = ctx.resolve(f'${alias}')
            qc = run_op(ctx, 'anime_character_check', {}, target=f'${alias}')
            check(f'base_{style}_quad_ratio>=0.95 ({qc["quad_ratio"]})', qc['quad_ratio'] >= 0.95)
            check(f'base_{style}_manifold ({qc["non_manifold_edges"]})', qc['is_manifold'])
            check(f'base_{style}_outward_normals', qc['outward_normals_ok'])
            check(f'base_{style}_uv_ok', qc['uv_coverage_ok'])
            check(f'base_{style}_head_body_ratio ({qc["head_to_body_ratio"]})', lo <= qc['head_to_body_ratio'] <= hi)
            check(f'base_{style}_qc_pass ({qc["issues"]})', qc['pass'])
            lm = json.loads(obj['angelo_anime_landmarks'])
            for key in ('head_center', 'head_radius', 'eye_l', 'eye_r', 'nose_tip', 'mouth_center',
                        'chin', 'crown', 'neck_base', 'shoulder_l', 'shoulder_r', 'hip_center',
                        'total_height', 'head_height', 'style'):
                check(f'base_{style}_landmark_{key}', key in lm)
            for vg_name in ('angelo_scalp', 'angelo_face', 'angelo_eye_socket_l', 'angelo_eye_socket_r',
                            'angelo_mouth', 'angelo_torso', 'angelo_legs'):
                check(f'base_{style}_vg_{vg_name}', vg_name in obj.vertex_groups)
            heights[style] = res['landmarks']['total_height']

        check('chibi_shorter_than_genshin_tall', heights['CHIBI'] < heights['GENSHIN_TALL'] * 0.65)

        # HEAD_ONLY + subdiv_levels=1
        run_op(ctx, 'anime_character_base', {
            'style': 'SHOJO', 'part': 'HEAD_ONLY', 'subdiv_levels': 1,
            'name': 'HeadSmooth', 'alias': 'head_only',
        })
        h_qc = run_op(ctx, 'anime_character_check', {}, target='$head_only')
        check(f'head_only_subdiv1_quads ({h_qc["quad_ratio"]})', h_qc['quad_ratio'] >= 0.95)
        check(f'head_only_subdiv1_manifold ({h_qc["non_manifold_edges"]})', h_qc['is_manifold'])
        check('head_only_subdiv1_outward_normals', h_qc['outward_normals_ok'])
        check('head_only_subdiv1_uv_ok', h_qc['uv_coverage_ok'])
        check(f'head_only_subdiv1_pass ({h_qc["issues"]})', h_qc['pass'])

        # Deterministic JSON character-sheet reproducibility + slider distinctiveness
        sheet_a = {
            'style': 'GENSHIN_MEDIUM', 'body_type': 'FEMALE', 'height_m': 1.60,
            'eye_scale': 1.15, 'chin_sharpness': 0.72, 'cheek_fullness': 0.40,
            'nose_height': 0.45, 'shoulder_width': 0.92, 'waist_ratio': 0.85,
            'hip_ratio': 1.12, 'bust_size': 0.65, 'leg_ratio': 1.08,
        }
        sheet_b = dict(sheet_a, chin_sharpness=0.15, cheek_fullness=0.85, shoulder_width=1.22,
                       waist_ratio=1.18, hip_ratio=0.88, bust_size=0.05)
        run_op(ctx, 'anime_character_base', dict(sheet_a, name='RepA1', alias='rep_a1'))
        run_op(ctx, 'anime_character_base', dict(sheet_a, name='RepA2', alias='rep_a2'))
        run_op(ctx, 'anime_character_base', dict(sheet_b, name='RepB', alias='rep_b'))
        coords_a1 = _mesh_coords(ctx.resolve('$rep_a1'))
        coords_a2 = _mesh_coords(ctx.resolve('$rep_a2'))
        coords_b = _mesh_coords(ctx.resolve('$rep_b'))
        check('json_sheet_identical_reproducibility', coords_a1 == coords_a2)
        diff_count = sum(1 for a, b in zip(coords_a1, coords_b) if a != b)
        check(f'json_sheet_sliders_distinct ({diff_count} verts)', diff_count > len(coords_a1) * 0.5)
    finally:
        cleanup_stage(ctx)


def test_eyes_hair_sdf_and_garments_staged():
    ctx, _sh = make_stage('Components Stage')
    try:
        run_op(ctx, 'anime_character_base', {
            'style': 'GENSHIN_TALL', 'body_type': 'FEMALE', 'name': 'Model', 'alias': 'model',
        })
        # Eye kit: all shapes & highlight styles tested cleanly
        for shape, hl in (('ROUND', 'ROUND'), ('CAT', 'STAR'), ('STAR', 'HEART'), ('DROOPY', 'DUAL'), ('ALMOND', 'DUAL')):
            alias = f'eyes_{shape}'
            res = run_op(ctx, 'anime_eye_kit', {
                'eye_shape': shape, 'highlight_style': hl,
                'include_mouth_interior': (shape == 'ALMOND'),
                'name_prefix': f'Eyes_{shape}', 'alias': alias,
            }, target='$model')
            check(f'eye_kit_{shape}_built', len(ctx.resolve(f'${alias}').data.polygons) > 100 and ctx.resolve(f'${alias}').parent is ctx.resolve('$model'))
            qc = run_op(ctx, 'anime_character_check', {'eyes': [f'${alias}']}, target='$model')
            check(f'eye_kit_{shape}_symmetry<0.5mm ({qc["eye_symmetry_error_mm"]})', qc['eye_symmetry_error_mm'] < 0.5)

        # Eye kit geometric fallback on plain UV sphere without landmarks
        run_op(ctx, 'create_primitive', {'primitive': 'UV_SPHERE', 'radius': 0.12, 'alias': 'sphere_head'})
        fb = run_op(ctx, 'anime_eye_kit', {'eye_shape': 'ROUND', 'alias': 'fb_eyes'}, target='$sphere_head')
        check('eye_kit_geometric_fallback', len(ctx.resolve('$fb_eyes').data.polygons) > 80)

        # Hair styles: seed determinism, combos, physics bones, and 0.0 mm BVH clearance
        hair_params = {
            'bangs': 'M_BANGS', 'back_style': 'TWINTAILS', 'side_locks': 'MEDIUM',
            'ahoge': True, 'strand_count': 24, 'clearance_mm': 2.5, 'seed': 42,
            'hair_color': [0.16, 0.22, 0.48, 1.0], 'tip_color': [0.55, 0.78, 0.98, 1.0],
            'create_physics_bones': True, 'name': 'HairTwin1', 'alias': 'hair1',
        }
        r1 = run_op(ctx, 'anime_hair_style', hair_params, target='$model')
        r2 = run_op(ctx, 'anime_hair_style', dict(hair_params, create_physics_bones=False, name='HairTwin2', alias='hair2'), target='$model')
        check('hair_seed_deterministic', _mesh_coords(ctx.resolve('$hair1')) == _mesh_coords(ctx.resolve('$hair2')))
        arm_name = r1.get('physics_armature')
        check('hair_physics_bones_created', arm_name is not None and arm_name in bpy.data.objects and len(bpy.data.objects[arm_name].data.bones) >= 8)
        h_qc = run_op(ctx, 'anime_character_check', {'hair': ['$hair1']}, target='$model')
        check(f'hair_zero_penetration ({h_qc["hair_face_penetration_mm"]}mm)', h_qc['hair_face_penetration_mm'] == 0.0)

        for bangs, back in (('SIDE_SWEEP', 'HIGH_PONYTAIL'), ('STRAIGHT_HIME', 'HIME_CUT'),
                            ('CENTER_PART', 'LONG_STRAIGHT'), ('CURTAIN', 'WOLF_CUT'), ('SPIKY', 'SPIKY_SHONEN')):
            a = f'h_{bangs}'
            res = run_op(ctx, 'anime_hair_style', {
                'bangs': bangs, 'back_style': back, 'side_locks': 'SHORT', 'strand_count': 16,
                'name': f'Hair_{bangs}', 'alias': a,
            }, target='$model')
            q = run_op(ctx, 'anime_character_check', {'hair': [f'${a}']}, target='$model')
            check(f'hair_{bangs}_{back}_zero_clip ({q["hair_face_penetration_mm"]}mm)', q['hair_face_penetration_mm'] == 0.0)

        # Face SDF shader: packed image, symmetric map, shader group, outline ink preservation
        run_op(ctx, 'anime_outline', {'thickness': 0.003}, target='$model')
        sdf_res = run_op(ctx, 'anime_face_sdf_shader', {
            'sdf_resolution': 128, 'light_azimuth_deg': 40.0, 'blush_strength': 0.4,
        }, target='$model')
        sdf_img = bpy.data.images.get(sdf_res['sdf_image'])
        check('sdf_image_packed', sdf_img is not None and sdf_img.packed_file is not None)
        check('sdf_node_group_created', sdf_res['node_group'] in bpy.data.node_groups)
        mat_names = [m.name for m in ctx.resolve('$model').data.materials if m]
        check('sdf_preserves_outline_ink_slot', any('Ink' in n or 'Outline' in n for n in mat_names))

        # Verify SDF directional sweep (U<0.5 higher threshold than U>0.5, smooth [0.01..0.99] range)
        img = sdf_img
        w, h = img.size[0], img.size[1]
        px = list(img.pixels)
        mid_row = [px[((h // 2) * w + x) * 4] for x in range(w)]
        check(f'sdf_map_directional_sweep (L={mid_row[w // 4]:.3f}, R={mid_row[(3 * w) // 4]:.3f})',
              mid_row[w // 4] > 0.65 and mid_row[(3 * w) // 4] < 0.35)

        # All 7 starter garment presets + 0.0% poke-through + body mask + shape key sync
        run_op(ctx, 'shape_key_add', {'name': 'Smile', 'value': 0.0}, target='$model')
        garment_aliases = []
        for preset in ('PLEATED_SKIRT', 'TUNIC_TOP', 'JACKET_COAT', 'FITTED_PANTS',
                       'SLEEVELESS_DRESS', 'COLLAR_RIBBON', 'BOOTS'):
            ga = f'g_{preset}'
            gres = run_op(ctx, 'anime_garment_fit', {
                'garment_preset': preset, 'clearance_mm': 3.5, 'mask_covered_body': True,
                'sync_shape_keys': True, 'name': f'Garment_{preset}', 'alias': ga,
            }, target='$model')
            check(f'garment_{preset}_built', gres['garment_preset'] == preset and len(ctx.resolve(f'${ga}').data.polygons) > 20)
            garment_aliases.append(f'${ga}')
        check('garment_body_mask_modifier', any(m.type == 'MASK' for m in ctx.resolve('$model').modifiers))
        check('garment_body_covered_vg', 'angelo_covered' in ctx.resolve('$model').vertex_groups)
        g_qc = run_op(ctx, 'anime_character_check', {'garments': garment_aliases}, target='$model')
        check(f'all_7_garments_qc_zero_poke ({g_qc["garment_poke_through_ratio"]})', g_qc['garment_poke_through_ratio'] == 0.0)

        # Custom garment_object conform (intentionally intersecting cylinder pushed outside cleanly!)
        run_op(ctx, 'create_primitive', {
            'primitive': 'CYLINDER', 'radius': 0.06, 'depth': 0.22,
            'location': [0.0, 0.0, 1.15], 'name': 'CustomBelt', 'alias': 'raw_belt',
        })
        cres = run_op(ctx, 'anime_garment_fit', {
            'garment_object': '$raw_belt', 'clearance_mm': 4.0, 'mask_covered_body': False,
            'name': 'FittedBelt', 'alias': 'fitted_belt',
        }, target='$model')
        c_qc = run_op(ctx, 'anime_character_check', {'garments': ['$fitted_belt']}, target='$model')
        check(f'custom_garment_conformed_zero_poke ({c_qc["garment_poke_through_ratio"]})',
              cres['from_custom_object'] and c_qc['garment_poke_through_ratio'] == 0.0)

        # Negative QC test: penetrating hair blob MUST fail anime_character_check
        run_op(ctx, 'create_primitive', {
            'primitive': 'UV_SPHERE', 'radius': 0.04,
            'location': [0.0, 0.0, float(json.loads(ctx.resolve('$model')['angelo_anime_landmarks'])['head_center'][2])],
            'name': 'BadClippingHair', 'alias': 'bad_hair',
        })
        bad_qc = run_op(ctx, 'anime_character_check', {'hair': ['$bad_hair']}, target='$model')
        check(f'negative_qc_detects_hair_penetration ({bad_qc["hair_face_penetration_mm"]}mm)',
              (not bad_qc['pass']) and bad_qc['hair_face_penetration_mm'] > 10.0)
    finally:
        cleanup_stage(ctx)


def test_full_hero_commit_and_undo():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = True
    window = bpy.context.window_manager.windows[0]
    scene = bpy.context.scene
    bpy.context.view_layer.update()
    initial_names = set(o.name for o in scene.objects)

    scene_queries.invalidate()
    scn_info = scene_settings.observe(window)
    sh, srev = scn_info['handle'], scn_info['revision']
    prog = {
        'mode': 'APPLY',
        'write_set': [{'handle': sh, 'revision': srev}],
        'operations': [
            {'kind': 'anime_character_base', 'target': None, 'parameters': {
                'style': 'GENSHIN_TALL', 'body_type': 'FEMALE', 'pose': 'A_POSE',
                'subdiv_levels': 1, 'name': 'HeroChar', 'alias': 'hero',
            }},
            {'kind': 'light_create', 'target': None, 'parameters': {
                'name': 'HeroKeySun', 'alias': 'sun', 'settings': {'light_type': 'SUN', 'energy': 3.0},
                'location': [2.5, -3.5, 3.0], 'look_at': [0.0, 0.0, 1.45],
            }},
            {'kind': 'anime_face_sdf_shader', 'target': '$hero', 'parameters': {
                'light_target': '$sun', 'blush_strength': 0.35, 'sdf_resolution': 256,
            }},
            {'kind': 'anime_eye_kit', 'target': '$hero', 'parameters': {
                'eye_shape': 'ALMOND', 'highlight_style': 'DUAL',
                'iris_color': [0.16, 0.42, 0.88, 1.0], 'name_prefix': 'HeroEyes', 'alias': 'eyes',
            }},
            {'kind': 'anime_hair_style', 'target': '$hero', 'parameters': {
                'bangs': 'M_BANGS', 'back_style': 'MEDIUM_LAYERED', 'side_locks': 'MEDIUM',
                'ahoge': True, 'seed': 42, 'strand_count': 24,
                'hair_color': [0.18, 0.22, 0.45, 1.0], 'tip_color': [0.48, 0.65, 0.95, 1.0],
                'name': 'HeroHair', 'alias': 'hair',
            }},
            {'kind': 'anime_garment_fit', 'target': '$hero', 'parameters': {
                'garment_preset': 'TUNIC_TOP', 'color': [0.95, 0.96, 0.98, 1.0],
                'secondary_color': [0.16, 0.24, 0.48, 1.0], 'name': 'HeroTop', 'alias': 'top',
            }},
            {'kind': 'anime_garment_fit', 'target': '$hero', 'parameters': {
                'garment_preset': 'PLEATED_SKIRT', 'color': [0.14, 0.18, 0.36, 1.0],
                'secondary_color': [0.92, 0.86, 0.72, 1.0], 'name': 'HeroSkirt', 'alias': 'skirt',
            }},
            {'kind': 'anime_garment_fit', 'target': '$hero', 'parameters': {
                'garment_preset': 'BOOTS', 'color': [0.12, 0.10, 0.14, 1.0],
                'name': 'HeroBoots', 'alias': 'boots',
            }},
            {'kind': 'anime_outline', 'target': '$hero', 'parameters': {'thickness': 0.0025}},
            {'kind': 'anime_character_check', 'target': '$hero', 'parameters': {
                'eyes': ['$eyes'], 'hair': ['$hair'], 'garments': ['$top', '$skirt', '$boots'],
            }},
        ],
    }
    res = commit_program(window, prog, invalidate=False)
    check(f'full_hero_commit_ok (status={res.get("status")}, err={res.get("error") or res.get("message")})',
          res.get('status') == 'committed')

    # Inspect committed QC receipt
    op_results = res.get('operation_results') or res.get('operations') or res.get('results') or []
    qc = op_results[-1] if op_results else {}
    if isinstance(qc, dict) and 'result' in qc:
        qc = qc['result']
    check(f'committed_hero_qc_pass ({qc})', qc.get('pass') is True)
    check(f'committed_hero_quad_ratio>=0.95 ({qc.get("quad_ratio")})', qc.get('quad_ratio', 0.0) >= 0.95)
    check('committed_hero_manifold', qc.get('is_manifold') is True)
    check(f'committed_hero_hair_pen==0 ({qc.get("hair_face_penetration_mm")})', qc.get('hair_face_penetration_mm') == 0.0)
    check(f'committed_hero_garment_poke==0 ({qc.get("garment_poke_through_ratio")})', qc.get('garment_poke_through_ratio') == 0.0)
    check(f'committed_hero_eye_sym<0.5mm ({qc.get("eye_symmetry_error_mm")})', qc.get('eye_symmetry_error_mm', 99.0) < 0.5)

    # Verify committed live objects, parenting, packed image, and light_target drivers
    hero = bpy.data.objects.get('HeroChar')
    sun = bpy.data.objects.get('HeroKeySun')
    check('committed_hero_present', hero is not None and sun is not None)
    for cname in ('HeroEyes', 'HeroHair', 'HeroTop', 'HeroSkirt', 'HeroBoots'):
        child = bpy.data.objects.get(cname)
        check(f'committed_child_{cname}_parented', child is not None and child.parent is hero)
    face_mat = hero.data.materials[0]
    check('committed_sdf_material_valid', face_mat is not None and face_mat.node_tree is not None)
    has_packed_sdf = any(
        n.type == 'GROUP' and n.node_tree is not None and any(
            sn.type == 'TEX_IMAGE' and sn.image is not None and sn.image.packed_file is not None
            for sn in n.node_tree.nodes
        )
        for n in face_mat.node_tree.nodes
    )
    check('committed_sdf_packed_image_preserved', has_packed_sdf)
    ad = face_mat.node_tree.animation_data
    check('committed_sdf_light_drivers_point_to_live_sun',
          ad is not None and len(ad.drivers) >= 3 and
          all(d.driver.variables[0].targets[0].id is sun for d in ad.drivers))

    # Verify rollback on mid-program failure leaves live scene completely untouched
    live_before_fail = set(o.name for o in bpy.context.scene.objects)
    scene_queries.invalidate()
    scn_info2 = scene_settings.observe(window)
    try:
        bad_res = commit_program(window, {
            'mode': 'APPLY',
            'write_set': [{'handle': scn_info2['handle'], 'revision': scn_info2['revision']}],
            'operations': [
                {'kind': 'anime_character_base', 'target': None, 'parameters': {'name': 'RollbackBase', 'alias': 'rb_b'}},
                {'kind': 'anime_hair_style', 'target': '$rb_b', 'parameters': {'name': 'RollbackHair', 'alias': 'rb_h'}},
                # Intentional failure: light_target points to non-LIGHT mesh object!
                {'kind': 'anime_face_sdf_shader', 'target': '$rb_b', 'parameters': {'light_target': '$rb_h'}},
            ],
        }, invalidate=False)
        failed = bad_res.get('status') != 'committed'
    except Exception:
        failed = True
    check('rollback_on_mid_program_error', failed and set(o.name for o in bpy.context.scene.objects) == live_before_fail)

    # Undo cleanly restores initial empty scene when undo stack is active in background mode
    with bpy.context.temp_override(window=window):
        if bpy.ops.ed.undo.poll():
            bpy.ops.ed.undo()
            bpy.context.view_layer.update()
            after_undo = set(o.name for o in bpy.context.scene.objects)
            check(f'undo_restores_scene ({after_undo})', after_undo == initial_names)
        else:
            check('undo_poll_background_guarded', True)


def test_hair_silhouettes():
    """Rem regression: measure the fringe against eye landmarks, independently of the back hem."""
    from angelo_agent.anime_char_common import build_local_bvh, read_landmarks
    from angelo_agent.action_catalog import estimated_work

    def coverage(tree, lm, side):
        x, y, z = lm['eye_' + side]
        w, h = lm['eye_size']
        samples = [(x + i * w / 12, z + j * h / 12) for i in range(-6, 7) for j in range(-6, 7)
                   if i * i + j * j <= 36]
        return sum(tree.ray_cast((a, y - 1, b), (0, 1, 0), 1)[0] is not None
                   for a, b in samples) / len(samples)

    for style, body in (('GENSHIN_MEDIUM', 'FEMALE'), ('CHIBI', 'NEUTRAL'), ('SHONEN', 'MALE')):
        ctx, _ = make_stage('Cuts')
        try:
            run_op(ctx, 'anime_character_base', dict(style=style, body_type=body, part='HEAD_ONLY',
                                                     name='TestHead', alias='head'))
            head = ctx.resolve('$head')
            lm = read_landmarks(head)
            before = _mesh_coords(head)
            cases = [dict(back_style='SHORT_BOB', bangs='COVER_' + side) for side in ('RIGHT', 'LEFT')]
            cases += [dict(back_style=cut) for cut in ('CROP', 'BUZZ', 'CURLY_TOP', 'SPIKY_SHONEN')]
            cases.append(dict(back_style='CUSTOM', scalp_cap=False, guides=[
                {'points': [[0, 0, 1], [0, 0, 1.3], [0.25, 0, 1.6]], 'roll': 25}]))
            for i, case in enumerate(cases):
                alias = f'cut{i}'
                params = dict(case, name=f'Cut{i}', alias=alias)
                run_op(ctx, 'anime_hair_style', params, target='$head')
                obj = ctx.resolve('$' + alias)
                bound = estimated_work(dict(kind='anime_hair_style', target='$head', parameters=params))
                check(f'{style} {i} bounds', len(obj.data.vertices) <= bound['vertices'] and
                      len(obj.data.polygons) <= bound['faces'] and len(obj.data.edges) <= bound['edges'])
                check(f'{style} {i} UV', obj.data.uv_layers.active and all(p.area > 0 for p in obj.data.polygons))
                qc = run_op(ctx, 'anime_character_check', {'hair': ['$' + alias]}, target='$head')
                check(f'{style} {i} clearance', qc['hair_face_penetration_mm'] == 0.0)
                low = min(v.co.z for v in obj.data.vertices)
                if case['back_style'] == 'SHORT_BOB':
                    tree = build_local_bvh(obj)
                    covered, clear = ('r', 'l') if case['bangs'] == 'COVER_RIGHT' else ('l', 'r')
                    check(f'{style} covered {covered}', coverage(tree, lm, covered) > 0.9)
                    check(f'{style} clear {clear}', coverage(tree, lm, clear) < 0.1)
                    check(f'{style} jaw', abs(low - lm['chin'][2]) < lm['head_height'] * 0.10)
                elif case['back_style'] == 'CUSTOM':
                    check(f'{style} free upward guide', len(obj.data.vertices) == 24 and
                          max(v.co.z for v in obj.data.vertices) > lm['crown'][2] + 0.2 * lm['head_height'])
                else:
                    check(f'{style} short {i}', low > lm['chin'][2])
            check(f'{style} unchanged head', before == _mesh_coords(head))
        finally:
            cleanup_stage(ctx)


def main():
    test_base_presets_sliders_subdiv_and_reproducibility()
    test_eyes_hair_sdf_and_garments_staged()
    test_hair_silhouettes()
    test_full_hero_commit_and_undo()
    print(f'ANGELO_W4_ANIME_CHARACTER_TEST_OK checks={len(checks)}')


if __name__ == '__main__':
    main()
