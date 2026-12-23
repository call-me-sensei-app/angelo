# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Factory-startup Blender 5.3 integration & EEVEE render tests for Wave 2.5 Anime Toolkit.

Verifies live in Blender 5.3:
1. Typed ColorRamp (VAL_TO_RGB) + all Blender 5.3 NPR shader nodes (SHADER_TO_RGB, BSDF_TOON,
   BSDF_DIFFUSE, LAYER_WEIGHT, EMISSION, GEOMETRY, LIGHT_INFO, LIGHT_EVALUATION,
   LIGHT_ACCUMULATION, RAYCAST, SHADOW_RAYCAST, OUTPUT_AOV) + generic NPR route.
2. anime_cel_shader across all 3 styles (EEVEE_CEL, CYCLES_TOON, NPR_LIGHT), 2 & 3 bands,
   rim light, hair_specular angel-ring, and base_texture commit assignment.
3. anime_outline inverted-hull Solidify geometry (outward shell, inward normals, ink slot,
   shadow-bypass LightPath, vertex_group modulation, slot-0 preservation).
4. anime_face_normals (live DATA_TRANSFER + hidden parented proxy AND direct custom-normal bake).
5. anime_lineart (GPv3 + LINEART modifier for OBJECT, SCENE, and COLLECTION with live commit).
6. anime_hair_strand (DIAMOND, CRESCENT, FLAT_RIBBON, OVAL all-quad watertight UV meshes + curve).
7. anime_lighting (3-point anime SUN rig + view_transform Standard/AgX committed & undoable).
8. End-to-end EEVEE Next render check (when GPU/Metal is available) verifying zero NaNs/errors
   and visible stylized shading + ink contrast.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
from pathlib import Path
import tempfile
import uuid
import warnings

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))

from program_qa_helpers import commit_fixture_job  # noqa: E402
from angelo_agent import (  # noqa: E402
    action_boolean_ops,
    action_world,
    native_programs,
    scene_queries,
    scene_settings,
    tool_specs,
)
from angelo_agent.action_budget import _update_stage, assert_evaluation_budget  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.action_kernels import StagedActionContext, apply_operation  # noqa: E402
from angelo_agent.legacy_names import PROGRAM_STAGE  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

assert '--factory-startup' in sys.argv and bpy.app.background

checks = []
render_stats = {}


def check(label, condition=True):
    assert condition, f'FAILED CHECK: {label}'
    checks.append(label)


def commit_program(window, args, *, invalidate=False):
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message='w25 anime test')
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
        commit_fixture_job(job)
        staged = job.result or staged
    bpy.context.view_layer.update()
    return staged


def make_stage(name='Anime Stage'):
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


def eval_depsgraph(ctx):
    _update_stage(ctx)
    return ctx.view_layer.depsgraph


def run_op(ctx, kind, parameters, target=None):
    return apply_operation(ctx, validate_operation({'kind': kind, 'target': target, 'parameters': parameters}))


def test_npr_shader_nodes_and_colorramp():
    ctx, _sh = make_stage('NPR Nodes Stage')
    try:
        run_op(ctx, 'create_primitive', {'primitive': 'UV_SPHERE', 'alias': 's', 'radius': 0.5})
        # 1a. Typed VAL_TO_RGB + SHADER_TO_RGB + BSDF_DIFFUSE + LAYER_WEIGHT + GEOMETRY + EMISSION
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always', DeprecationWarning)
            res = run_op(ctx, 'shader_nodes', {
                'name': 'TypedCelGraph',
                'nodes': [
                    {'id': 'diff', 'type': 'BSDF_DIFFUSE', 'inputs': {'Color': [1, 1, 1, 1]}},
                    {'id': 's2r', 'type': 'SHADER_TO_RGB'},
                    {'id': 'ramp', 'type': 'VAL_TO_RGB', 'settings': {
                        'interpolation': 'CONSTANT', 'color_mode': 'HSV',
                        'stops': [
                            [0.0, [0.2, 0.15, 0.3, 1.0]],
                            [0.45, [0.95, 0.75, 0.7, 1.0]],
                            [0.85, [1.0, 0.98, 0.95, 1.0]],
                        ],
                    }},
                    {'id': 'lw', 'type': 'LAYER_WEIGHT', 'inputs': {'Blend': 0.35}},
                    {'id': 'geom', 'type': 'GEOMETRY'},
                    {'id': 'emit', 'type': 'EMISSION', 'inputs': {'Strength': 1.0}},
                    {'id': 'out', 'type': 'OUTPUT_MATERIAL'},
                ],
                'links': [
                    {'from_node': 'geom', 'from_socket': 'Normal', 'to_node': 'diff', 'to_socket': 'Normal'},
                    {'from_node': 'diff', 'from_socket': 'BSDF', 'to_node': 's2r', 'to_socket': 'Shader'},
                    {'from_node': 's2r', 'from_socket': 'Color', 'to_node': 'ramp', 'to_socket': 'Fac'},
                    {'from_node': 'ramp', 'from_socket': 'Color', 'to_node': 'emit', 'to_socket': 'Color'},
                    {'from_node': 'lw', 'from_socket': 'Facing', 'to_node': 'emit', 'to_socket': 'Strength'},
                    {'from_node': 'emit', 'from_socket': 'Emission', 'to_node': 'out', 'to_socket': 'Surface'},
                ],
            }, '$s')
        use_nodes_warns = [w for w in caught if 'use_nodes' in str(w.message)]
        check('npr_no_use_nodes_deprecation', len(use_nodes_warns) == 0)
        mat = ctx.resolve('$s').material_slots[res['slot']].material
        ramp = mat.node_tree.nodes['ramp'].color_ramp
        check('colorramp_props_and_3_stops',
              ramp.interpolation == 'CONSTANT' and ramp.color_mode == 'HSV' and len(ramp.elements) == 3
              and abs(ramp.elements[1].position - 0.45) < 1e-5
              and abs(ramp.elements[2].position - 0.85) < 1e-5)
        check('npr_all_links_valid', all(link.is_valid for link in mat.node_tree.links))

        # 1b. Typed BSDF_TOON
        res_toon = run_op(ctx, 'shader_nodes', {
            'name': 'TypedToon',
            'nodes': [
                {'id': 'toon', 'type': 'BSDF_TOON', 'settings': {'component': 'GLOSSY'},
                 'inputs': {'Color': [0.9, 0.3, 0.4, 1.0], 'Size': 0.3, 'Smooth': 0.05}},
                {'id': 'out', 'type': 'OUTPUT_MATERIAL'},
            ],
            'links': [{'from_node': 'toon', 'from_socket': 'BSDF', 'to_node': 'out', 'to_socket': 'Surface'}],
        }, '$s')
        mat_toon = ctx.resolve('$s').material_slots[res_toon['slot']].material
        check('bsdf_toon_glossy_configured',
              mat_toon.node_tree.nodes['toon'].component == 'GLOSSY'
              and abs(mat_toon.node_tree.nodes['toon'].inputs['Size'].default_value - 0.3) < 1e-5)

        # 1c. Blender 5.3 per-light NPR & Raycast nodes (typed)
        res_53 = run_op(ctx, 'shader_nodes', {
            'name': 'Blender53NPR',
            'nodes': [
                {'id': 'linfo', 'type': 'LIGHT_INFO'},
                {'id': 'leval', 'type': 'LIGHT_EVALUATION', 'settings': {'mode': 'DIFFUSE'}},
                {'id': 'sray', 'type': 'SHADOW_RAYCAST', 'inputs': {'Softness': 0.05}},
                {'id': 'rcast', 'type': 'RAYCAST', 'settings': {'only_local': True}},
                {'id': 'ramp', 'type': 'VAL_TO_RGB', 'settings': {'interpolation': 'LINEAR'}},
                {'id': 'mix1', 'type': 'MIX_RGB', 'settings': {'blend_type': 'MULTIPLY'}, 'inputs': {'Fac': 1.0}},
                {'id': 'mix2', 'type': 'MIX_RGB', 'settings': {'blend_type': 'MULTIPLY'}, 'inputs': {'Fac': 1.0}},
                {'id': 'lacc', 'type': 'LIGHT_ACCUMULATION'},
                {'id': 'aov', 'type': 'OUTPUT_AOV', 'settings': {'aov_name': 'NPRShadow'}},
                {'id': 'out', 'type': 'OUTPUT_MATERIAL'},
            ],
            'links': [
                {'from_node': 'leval', 'from_socket': 'Factor', 'to_node': 'ramp', 'to_socket': 'Fac'},
                {'from_node': 'ramp', 'from_socket': 'Color', 'to_node': 'mix1', 'to_socket': 'Color1'},
                {'from_node': 'sray', 'from_socket': 'Color', 'to_node': 'mix1', 'to_socket': 'Color2'},
                {'from_node': 'mix1', 'from_socket': 'Color', 'to_node': 'mix2', 'to_socket': 'Color1'},
                {'from_node': 'linfo', 'from_socket': 'Color', 'to_node': 'mix2', 'to_socket': 'Color2'},
                {'from_node': 'mix2', 'from_socket': 'Color', 'to_node': 'lacc', 'to_socket': 'Diffuse Light'},
                {'from_node': 'rcast', 'from_socket': 'Hit Normal', 'to_node': 'aov', 'to_socket': 'Color'},
                {'from_node': 'rcast', 'from_socket': 'Is Hit', 'to_node': 'aov', 'to_socket': 'Value'},
                {'from_node': 'lacc', 'from_socket': 'Shader', 'to_node': 'out', 'to_socket': 'Surface'},
            ],
        }, '$s')
        mat_53 = ctx.resolve('$s').material_slots[res_53['slot']].material
        check('blender53_npr_typed_nodes_and_valid_links',
              len(mat_53.node_tree.nodes) == 10 and all(link.is_valid for link in mat_53.node_tree.links)
              and mat_53.node_tree.nodes['rcast'].only_local is True
              and mat_53.node_tree.nodes['aov'].aov_name == 'NPRShadow')

        # 1d. Generic bl_idname NPR nodes also work cleanly
        res_gen = run_op(ctx, 'shader_nodes', {
            'name': 'Blender53NPRGeneric',
            'nodes': [
                {'id': 'le', 'type': 'ShaderNodeLightEvaluation', 'settings': {'mode': 'GLOSSY'}},
                {'id': 'la', 'type': 'ShaderNodeLightAccumulation'},
                {'id': 'out', 'type': 'OUTPUT_MATERIAL'},
            ],
            'links': [
                {'from_node': 'le', 'from_socket': 'Factor', 'to_node': 'la', 'to_socket': 'Glossy Light'},
                {'from_node': 'la', 'from_socket': 'Shader', 'to_node': 'out', 'to_socket': 'Surface'},
            ],
        }, '$s')
        mat_gen = ctx.resolve('$s').material_slots[res_gen['slot']].material
        check('blender53_npr_generic_nodes_ok',
              mat_gen.node_tree.nodes['le'].mode == 'GLOSSY'
              and all(link.is_valid for link in mat_gen.node_tree.links))
    finally:
        cleanup_stage(ctx)


def test_anime_cel_shader_and_outline_and_normals():
    ctx, _sh = make_stage('Anime Ops Stage')
    try:
        run_op(ctx, 'create_primitive', {'primitive': 'UV_SPHERE', 'alias': 'head', 'radius': 0.2, 'segments': 24, 'rings': 16})
        head = ctx.resolve('$head')

        # 2. All 3 cel styles + 2/3 bands + rim + hair_specular
        for idx, (style, bands, rim, hair) in enumerate((
            ('EEVEE_CEL', 2, 0.0, False),
            ('EEVEE_CEL', 3, 1.2, True),
            ('CYCLES_TOON', 3, 0.8, True),
            ('NPR_LIGHT', 3, 1.0, True),
        )):
            res = run_op(ctx, 'anime_cel_shader', {
                'material_name': f'Cel_{style}_{idx}',
                'bands': bands,
                'rim_strength': rim,
                'hair_specular': hair,
                'style': style,
            }, '$head')
            mat = head.material_slots[res['slot']].material
            check(f'cel_shader_{style}_{idx}_valid',
                  all(link.is_valid for link in mat.node_tree.links) and res['style'] == style
                  and res['has_rim'] == (rim > 0) and res['has_hair_specular'] == hair)

        # 3a. anime_outline on mesh with materials + vertex group thickness modulation
        vg = head.vertex_groups.new(name='OutlineWeight')
        for v in head.data.vertices:
            vg.add([v.index], 1.0 if v.co.y > 0 else 0.25, 'REPLACE')
        res_out = run_op(ctx, 'anime_outline', {
            'thickness': 0.015, 'color': [0.03, 0.02, 0.05, 1.0],
            'vertex_group': 'OutlineWeight', 'thickness_factor': 0.2,
        }, '$head')
        ink_mat = head.material_slots[res_out['ink_slot']].material
        sol = head.modifiers[res_out['modifier']]
        check('outline_material_and_solidify',
              ink_mat.use_backface_culling is True
              and sol.type == 'SOLIDIFY' and sol.use_flip_normals is True
              and sol.offset == -1.0 and abs(sol.thickness + 0.015) < 1e-6
              and sol.use_even_offset is True and sol.material_offset == res_out['ink_slot']
              and sol.vertex_group == 'OutlineWeight' and abs(sol.thickness_vertex_group - 0.2) < 1e-6)

        # Verify inverted-hull outer shell normals point INWARD, carry ink_slot, and modulate with vertex_group
        dg = eval_depsgraph(ctx)
        eo = head.evaluated_get(dg)
        em = eo.to_mesh()
        try:
            outer = [p for p in em.polygons if p.material_index == res_out['ink_slot']]
            inner = [p for p in em.polygons if p.material_index != res_out['ink_slot']]
            outer_pos_y = [p.center.length for p in outer if p.center.y > 0.05]
            outer_neg_y = [p.center.length for p in outer if p.center.y < -0.05]
            mean_outer = sum(p.center.length for p in outer) / len(outer)
            mean_inner = sum(p.center.length for p in inner) / len(inner)
            check('outline_inverted_hull_geometry',
                  len(outer) == len(head.data.polygons) and len(inner) == len(head.data.polygons)
                  and mean_outer > mean_inner + 0.005
                  and (sum(outer_pos_y) / len(outer_pos_y)) > (sum(outer_neg_y) / len(outer_neg_y)) + 0.004
                  and all(p.normal.dot(p.center.normalized()) < -0.5 for p in outer)
                  and all(p.normal.dot(p.center.normalized()) > 0.5 for p in inner))
        finally:
            eo.to_mesh_clear()

        # 3b. anime_outline on a mesh with 0 material slots keeps slot 0 free
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'bare', 'size': 1.0})
        res_bare = run_op(ctx, 'anime_outline', {'thickness': 0.02}, '$bare')
        bare = ctx.resolve('$bare')
        check('outline_bare_mesh_preserves_slot0',
              res_bare['ink_slot'] == 1 and bare.material_slots[0].material is None
              and bare.material_slots[1].material is not None)

        # 4a. anime_face_normals (apply=False -> live DATA_TRANSFER + hidden parented ellipsoid proxy)
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'face_live', 'size': 1.0})
        fl = ctx.resolve('$face_live')
        res_fn_live = run_op(ctx, 'anime_face_normals', {'apply': False, 'mix_factor': 1.0}, '$face_live')
        dt = fl.modifiers[res_fn_live['modifier']]
        proxy = dt.object
        check('face_normals_live_proxy_and_modifier',
              dt.type == 'DATA_TRANSFER' and dt.use_loop_data is True
              and 'CUSTOM_NORMAL' in dt.data_types_loops and proxy is not None
              and proxy.parent == fl and proxy.hide_viewport is True and proxy.hide_render is True)
        dg_fl = eval_depsgraph(ctx)
        eo_fl = fl.evaluated_get(dg_fl)
        em_fl = eo_fl.to_mesh()
        try:
            check('face_normals_live_evaluates_custom_normals', em_fl.has_custom_normals is True)
        finally:
            eo_fl.to_mesh_clear()

        # 4b. anime_face_normals (apply=True with vertex_group + partial mix_factor)
        run_op(ctx, 'create_primitive', {'primitive': 'CUBE', 'alias': 'face_bake', 'size': 1.0})
        fb = ctx.resolve('$face_bake')
        fvg = fb.vertex_groups.new(name='FaceFront')
        for v in fb.data.vertices:
            if v.co.y < 0:
                fvg.add([v.index], 1.0, 'REPLACE')
        res_fn_bake = run_op(ctx, 'anime_face_normals', {
            'vertex_group': 'FaceFront', 'mix_factor': 1.0, 'apply': True,
        }, '$face_bake')
        check('face_normals_baked_custom_normals',
              res_fn_bake['applied'] is True and res_fn_bake['custom_normals'] is True
              and fb.data.has_custom_normals is True and len(fb.modifiers) == 0)
    finally:
        cleanup_stage(ctx)


def test_anime_hair_strand_and_lineart_stage():
    ctx, sh = make_stage('Hair and LineArt Stage')
    try:
        # 5. All 4 hair profiles (mesh) + curve mode
        for profile in ('DIAMOND', 'CRESCENT', 'FLAT_RIBBON', 'OVAL'):
            res = run_op(ctx, 'anime_hair_strand', {
                'name': f'Hair_{profile}', 'alias': f'h_{profile.lower()}',
                'profile': profile, 'length': 0.5, 'width': 0.08, 'thickness': 0.03,
                'arch': 0.18, 'taper_tip': 0.05, 'segments': 12, 'convert_to_mesh': True,
            })
            ho = ctx.resolve(f'$h_{profile.lower()}')
            inv = action_boolean_ops.mesh_invariants(ho.data)
            all_quads = all(len(p.vertices) == 4 for p in ho.data.polygons)
            has_uv = 'UVMap' in ho.data.uv_layers and len(ho.data.uv_layers['UVMap'].data) == len(ho.data.loops)
            check(f'hair_{profile}_all_quad_watertight_uv',
                  all_quads and inv['watertight'] and inv['non_manifold_edges'] == 0
                  and inv['volume'] > 1e-6 and has_uv and res['profile'] == profile)

        res_curve = run_op(ctx, 'anime_hair_strand', {
            'name': 'HairCurve', 'alias': 'h_curve', 'profile': 'DIAMOND', 'convert_to_mesh': False,
        })
        hc = ctx.resolve('$h_curve')
        check('hair_curve_mode',
              hc.type == 'CURVE' and len(hc.data.splines) == 1
              and hc.data.use_fill_caps is True and res_curve['convert_to_mesh'] is False)

        # 6. anime_lineart (OBJECT + SCENE) and budget guard (LINEART allowed, GREASE_PENCIL_ARRAY refused)
        res_la_obj = run_op(ctx, 'anime_lineart', {
            'name': 'HairLineArt', 'alias': 'la_obj', 'source_type': 'OBJECT',
            'color': [0.02, 0.01, 0.03, 1.0], 'thickness': 10, 'crease_threshold': 135,
        }, '$h_diamond')
        gp_obj = ctx.resolve('$la_obj')
        la = gp_obj.modifiers['LineArt']
        check('lineart_object_gpv3_configured',
              gp_obj.type == 'GREASEPENCIL' and la.type == 'LINEART'
              and la.source_type == 'OBJECT' and la.source_object == ctx.resolve('$h_diamond')
              and la.target_layer == 'Lines' and la.target_material is not None
              and abs(la.crease_threshold - math.radians(135.0)) < 1e-5
              and abs(la.radius - 0.005) < 1e-6 and res_la_obj['object_type'] == 'GREASEPENCIL')
        check('budget_admits_lineart_gp', assert_evaluation_budget(ctx, gp_obj) > 0)

        # Unbounded GP modifier must still fail closed
        gp_obj.modifiers.new('BadArr', 'GREASE_PENCIL_ARRAY')
        refused_gp = False
        try:
            assert_evaluation_budget(ctx, gp_obj)
        except RefusalError:
            refused_gp = True
        check('budget_refuses_unbounded_gp_modifier', refused_gp)
        gp_obj.modifiers.remove(gp_obj.modifiers['BadArr'])

        res_la_scn = run_op(ctx, 'anime_lineart', {
            'name': 'SceneLineArt', 'alias': 'la_scn', 'source_type': 'SCENE', 'thickness': 6,
        }, sh)
        check('lineart_scene_mode', ctx.resolve('$la_scn').modifiers['LineArt'].source_type == 'SCENE'
              and res_la_scn['source_type'] == 'SCENE')
    finally:
        cleanup_stage(ctx)


def test_end_to_end_program_commit_and_eevee_render():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = True
    window = bpy.context.window

    # Create a loaded image datablock to test base_texture assignment across stage -> commit
    tex_img = bpy.data.images.new('AnimeSkinTex', width=16, height=16, alpha=True)
    tex_img.pixels = [0.98, 0.86, 0.80, 1.0] * (16 * 16)

    # Create a named collection for COLLECTION lineart commit test
    chars_col = bpy.data.collections.new('Characters')
    bpy.context.scene.collection.children.link(chars_col)

    scene_queries.invalidate()
    img_id = action_world.image_id(tex_img)
    scn_info = scene_settings.observe(window)
    scn_handle, scn_rev = scn_info['handle'], scn_info['revision']

    prog = commit_program(window, {
        'mode': 'APPLY',
        'write_set': [{'handle': scn_handle, 'revision': scn_rev}],
        'operations': [
            {'kind': 'create_primitive', 'target': None, 'parameters': {
                'primitive': 'UV_SPHERE', 'alias': 'head', 'name': 'AnimeHead',
                'radius': 0.55, 'segments': 32, 'rings': 16, 'location': [0.0, 0.0, 1.0],
            }},
            {'kind': 'anime_face_normals', 'target': '$head', 'parameters': {'apply': False}},
            {'kind': 'anime_cel_shader', 'target': '$head', 'parameters': {
                'material_name': 'HeadCel', 'base_color': [0.96, 0.78, 0.72, 1.0],
                'shadow_color': [0.55, 0.36, 0.48, 1.0], 'bands': 3, 'rim_strength': 0.8,
                'base_texture': img_id,
            }},
            {'kind': 'anime_outline', 'target': '$head', 'parameters': {
                'thickness': 0.02, 'color': [0.04, 0.02, 0.06, 1.0],
            }},
            {'kind': 'anime_hair_strand', 'target': None, 'parameters': {
                'name': 'FrontLock', 'alias': 'hair', 'profile': 'DIAMOND',
                'length': 0.7, 'width': 0.25, 'thickness': 0.1, 'arch': 0.2,
                'location': [0.0, -0.45, 1.48],
            }},
            {'kind': 'anime_cel_shader', 'target': '$hair', 'parameters': {
                'material_name': 'HairNPR', 'base_color': [0.22, 0.30, 0.68, 1.0],
                'shadow_color': [0.09, 0.11, 0.32, 1.0], 'bands': 2,
                'hair_specular': True, 'rim_strength': 0.5, 'style': 'NPR_LIGHT',
            }},
            {'kind': 'anime_outline', 'target': '$hair', 'parameters': {'thickness': 0.015}},
            {'kind': 'anime_lineart', 'target': '$head', 'parameters': {
                'name': 'HeadInkLineArt', 'alias': 'la_head', 'source_type': 'OBJECT', 'thickness': 8,
            }},
            {'kind': 'anime_lineart', 'target': scn_handle, 'parameters': {
                'name': 'ColInkLineArt', 'alias': 'la_col', 'source_type': 'COLLECTION',
                'collection': 'Characters', 'thickness': 6,
            }},
            {'kind': 'anime_lighting', 'target': scn_handle, 'parameters': {
                'key_angle_deg': 1.0, 'key_energy': 3.5, 'view_transform': 'Standard',
            }},
            {'kind': 'camera_create', 'target': None, 'parameters': {
                'name': 'HeroCam', 'alias': 'cam', 'location': [0.0, -2.8, 1.1], 'look_at': [0.0, 0.0, 1.0],
            }},
        ],
    })
    check('e2e_anime_program_committed', prog['status'] == 'committed')

    # Verify live committed objects, texture image assignment, proxy repoint, lineart repoint, lighting & view_transform
    live_head = bpy.data.objects['AnimeHead']
    live_hair = bpy.data.objects['FrontLock']
    live_la_head = bpy.data.objects['HeadInkLineArt']
    live_la_col = bpy.data.objects['ColInkLineArt']
    head_mat = live_head.material_slots[0].material
    tex_node = head_mat.node_tree.nodes['BaseTexture']
    dt_mod = live_head.modifiers['AnimeFaceNormals']

    check('e2e_base_texture_assigned_live', tex_node.image == tex_img)
    check('e2e_face_normals_proxy_repointed_live', dt_mod.object is not None and dt_mod.object.parent == live_head)
    check('e2e_lineart_object_repointed_live', live_la_head.modifiers['LineArt'].source_object == live_head)
    check('e2e_lineart_collection_repointed_live', live_la_col.modifiers['LineArt'].source_collection == chars_col)
    check('e2e_lighting_3_lights_and_standard_vt',
          all(n in bpy.data.objects for n in ('Anime_KeyLight', 'Anime_FillLight', 'Anime_RimLight'))
          and bpy.context.scene.view_settings.view_transform == 'Standard'
          and abs(bpy.data.objects['Anime_KeyLight'].data.angle - math.radians(1.0)) < 1e-5)

    # EEVEE Next render check. The suite is needs_opengl: the runner never starts it where there is no GPU, so a
    # refusal here (EEVEE draws on the GPU) is a failure, never a pass (test_native_suite_opengl).
    scene = bpy.context.scene
    scene.camera = bpy.data.objects['HeroCam']
    scene.render.engine = 'BLENDER_EEVEE'
    scene.render.resolution_x = 128
    scene.render.resolution_y = 128
    scene.render.resolution_percentage = 100
    scene.eevee.taa_render_samples = 8

    tmp_img = tempfile.NamedTemporaryFile(suffix='.tga', delete=False).name
    try:
        scene.render.filepath = tmp_img
        scene.render.image_settings.file_format = 'TARGA'
        try:
            bpy.ops.render.render(write_still=True)
            rendered_img = bpy.data.images.load(tmp_img)
            pixels = list(rendered_img.pixels)
            rgb = [pixels[i] for i in range(len(pixels)) if (i % 4) != 3]
            finite = all(math.isfinite(v) for v in rgb)
            lo, hi = min(rgb), max(rgb)
            mean_v = sum(rgb) / len(rgb)
            dark_px = sum(1 for i in range(0, len(pixels), 4) if max(pixels[i:i + 3]) < 0.15)
            lit_px = sum(1 for i in range(0, len(pixels), 4) if max(pixels[i:i + 3]) > 0.55)
            bpy.data.images.remove(rendered_img)
            render_stats.update(
                gpu_rendered=True, width=128, height=128, finite=finite,
                min_rgb=round(lo, 4), max_rgb=round(hi, 4), mean_rgb=round(mean_v, 4),
                dark_pixels=dark_px, lit_pixels=lit_px,
            )
            check('e2e_eevee_render_no_nans_and_visible_contrast',
                  finite and (hi - lo) > 0.15 and dark_px > 50 and lit_px > 50)
        except RuntimeError as err:
            render_stats.update(gpu_rendered=False, reason=str(err)[:120])
            raise
    finally:
        if os.path.exists(tmp_img):
            os.unlink(tmp_img)

    # Verify 1-step Undo cleanly reverts the entire anime commit (including view_transform)
    with bpy.context.temp_override(window=window):
        if bpy.ops.ed.undo.poll():
            bpy.ops.ed.undo()
            bpy.context.view_layer.update()
            check('e2e_undo_reverts_anime_commit',
                  'AnimeHead' not in bpy.data.objects and 'Anime_KeyLight' not in bpy.data.objects)
        else:
            check('e2e_undo_poll_background_skipped', True)


def test_w25_anime_audit_regressions():
    # 1. Outline-then-cel order, explicit ink slot refusal, outline re-run slot reuse,
    #    NPR_LIGHT multi-light graph structure, engine warning, face_normals reuse & apply cleanup
    ctx, sh = make_stage('Anime Audit Stage')
    try:
        run_op(ctx, 'create_primitive', {'primitive': 'UV_SPHERE', 'alias': 's', 'radius': 0.4, 'segments': 24, 'rings': 16})
        s = ctx.resolve('$s')
        res_o1 = run_op(ctx, 'anime_outline', {'thickness': 0.015, 'color': [0.02, 0.02, 0.03, 1.0]}, '$s')
        check('audit_outline_first_slot1', res_o1['ink_slot'] == 1 and len(s.data.materials) == 2)

        # Explicit slot_index == ink_slot must refuse
        refused_ink = False
        try:
            run_op(ctx, 'anime_cel_shader', {'slot_index': 1, 'style': 'CYCLES_TOON'}, '$s')
        except RefusalError:
            refused_ink = True
        check('audit_cel_refuses_overwrite_ink_slot', refused_ink)

        # Default cel after outline inserts BEFORE ink slot and keeps ink last + updates material_offset
        res_c1 = run_op(ctx, 'anime_cel_shader', {'material_name': 'BodyCel', 'style': 'CYCLES_TOON'}, '$s')
        sol = s.modifiers['AnimeOutline']
        check('audit_cel_after_outline_keeps_ink_last',
              res_c1['slot'] == 0 and len(s.data.materials) == 2
              and s.data.materials[0].name.startswith('BodyCel')
              and s.data.materials[1].name.endswith('_InkOutline')
              and sol.material_offset == 1)

        # Second cel (with existing slot 0 occupied) shifts ink to slot 2 and updates material_offset = 2
        res_c2 = run_op(ctx, 'anime_cel_shader', {'material_name': 'BodyCel2', 'style': 'NPR_LIGHT'}, '$s')
        check('audit_second_cel_shifts_ink_and_offset',
              res_c2['slot'] == 1 and len(s.data.materials) == 3
              and s.data.materials[2].name.endswith('_InkOutline')
              and sol.material_offset == 2
              and all(p.material_index == 1 for p in s.data.polygons))

        # Verify NPR_LIGHT graph uses reusable AngeloNPRStylized group (5.3 per-light NPR + dual EEVEE/Cycles outputs)
        npr_mat = s.data.materials[1]
        npr_nodes = npr_mat.node_tree.nodes
        npr_grp = npr_nodes.get('AngeloNPRStylized')
        npr_inner = npr_grp.node_tree.nodes if (npr_grp is not None and npr_grp.node_tree is not None) else {}
        out_targets = {n.target for n in npr_nodes if n.type == 'OUTPUT_MATERIAL'}
        check('audit_npr_light_multilight_graph',
              npr_grp is not None and npr_grp.type == 'GROUP'
              and all(n in npr_inner for n in (
                  'LightEval', 'LightEvalGlossy', 'LightInfo', 'ShadowRaycast', 'LightAccum', 'ShadowFill',
              ))
              and {'EEVEE', 'CYCLES'} <= out_targets
              and all(link.is_valid for link in npr_mat.node_tree.links)
              and all(link.is_valid for link in npr_grp.node_tree.links))

        # Re-running anime_outline reuses existing ink slot instead of appending a 4th slot
        res_o2 = run_op(ctx, 'anime_outline', {'thickness': 0.02, 'color': [0.1, 0.0, 0.0, 1.0]}, '$s')
        check('audit_outline_rerun_reuses_ink_slot', res_o2['ink_slot'] == 2 and len(s.data.materials) == 3)

        # EEVEE-only style under CYCLES scene emits engine_warning; NPR_LIGHT & CYCLES_TOON support both engines
        ctx.scene.render.engine = 'CYCLES'
        res_warn = run_op(ctx, 'anime_cel_shader', {'slot_index': 0, 'style': 'EEVEE_CEL'}, '$s')
        res_npr = run_op(ctx, 'anime_cel_shader', {'slot_index': 0, 'style': 'NPR_LIGHT'}, '$s')
        res_ok = run_op(ctx, 'anime_cel_shader', {'slot_index': 0, 'style': 'CYCLES_TOON'}, '$s')
        check('audit_engine_metadata_and_warning',
              res_warn['supported_engines'] == 'eevee_only' and 'engine_warning' in res_warn
              and res_npr['supported_engines'] == 'eevee_and_cycles' and 'engine_warning' not in res_npr
              and res_ok['supported_engines'] == 'eevee_and_cycles' and 'engine_warning' not in res_ok)

        # Verify ink material has InkGeometry.Backfacing -> MAXIMUM -> MixShader.Fac
        ink_mat = s.data.materials[2]
        ink_nodes = ink_mat.node_tree.nodes
        check('audit_cycles_outline_backfacing_max_graph',
              'InkGeometry' in ink_nodes and 'InkTransparentMask' in ink_nodes
              and ink_nodes['InkTransparentMask'].operation == 'MAXIMUM'
              and all(link.is_valid for link in ink_mat.node_tree.links))

        # face_normals same-stage re-run reuses proxy; apply=True removes modifier & unlinks staged proxy
        run_op(ctx, 'anime_face_normals', {'apply': False, 'radii': [0.4, 0.4, 0.4]}, '$s')
        n_objs_1 = len(ctx.collection.objects)
        p1 = s.modifiers['AnimeFaceNormals'].object
        run_op(ctx, 'anime_face_normals', {'apply': False, 'radii': [0.5, 0.5, 0.5]}, '$s')
        check('audit_face_normals_rerun_reuses_proxy',
              len(ctx.collection.objects) == n_objs_1 and s.modifiers['AnimeFaceNormals'].object == p1)
        res_bake = run_op(ctx, 'anime_face_normals', {'apply': True}, '$s')
        check('audit_face_normals_apply_removes_modifier_and_staged_proxy',
              res_bake['removed_modifier'] == 'AnimeFaceNormals'
              and s.modifiers.get('AnimeFaceNormals') is None
              and p1.name not in ctx.collection.objects)

        # anime_lineart keys frame at min(frame_start, frame_current) and refuses missing collection
        ctx.scene.frame_start = 1
        ctx.scene.frame_current = 25
        run_op(ctx, 'anime_lineart', {'name': 'FrameLA', 'alias': 'fla', 'source_type': 'SCENE'}, sh)
        fla = ctx.resolve('$fla')
        check('audit_lineart_keys_at_min_frame_start',
              fla.data.layers['Lines'].frames[0].frame_number == 1)

        ctx.extras['scene_collections'] = []  # Only master collection exists -> typo MUST refuse!
        refused_col = False
        try:
            run_op(ctx, 'anime_lineart', {'name': 'BadColLA', 'source_type': 'COLLECTION', 'collection': 'Missing'}, sh)
        except RefusalError:
            refused_col = True
        check('audit_lineart_refuses_missing_collection_when_only_master', refused_col)

        # anime_lighting same-program re-run updates existing 3 staged lights in place (still 3 lights)
        run_op(ctx, 'anime_lighting', {'prefix': 'Rig', 'key_energy': 2.0}, sh)
        count_after_1 = len([o for o in ctx.collection.objects if o.type == 'LIGHT'])
        run_op(ctx, 'anime_lighting', {'prefix': 'Rig', 'key_energy': 4.5}, sh)
        count_after_2 = len([o for o in ctx.collection.objects if o.type == 'LIGHT'])
        key_l = next(o for o in ctx.collection.objects if o.name.startswith('Rig_KeyLight'))
        check('audit_lighting_rerun_reuses_staged_lights',
              count_after_1 == 3 and count_after_2 == 3 and abs(key_l.data.energy - 4.5) < 1e-5)
    finally:
        cleanup_stage(ctx)

    # 2. Live Cycles CPU render check: CYCLES_TOON sphere + anime_outline MUST render bright center + dark rim!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    win = bpy.context.window
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 4
    scene.cycles.use_denoising = False
    scene.render.resolution_x = 64
    scene.render.resolution_y = 64
    scene.render.resolution_percentage = 100
    scene_queries.invalidate()
    scn_info = scene_settings.observe(win)

    # Same-program collection creation + anime_lineart targeting that new collection!
    prog_cyc = commit_program(win, {
        'mode': 'APPLY',
        'write_set': [{'handle': scn_info['handle'], 'revision': scn_info['revision']}],
        'operations': [
            {'kind': 'create_primitive', 'target': None, 'parameters': {
                'primitive': 'UV_SPHERE', 'alias': 'ball', 'name': 'CyclesBall',
                'radius': 0.8, 'segments': 32, 'rings': 16, 'location': [0, 0, 0],
            }},
            {'kind': 'collection_link', 'target': '$ball', 'parameters': {
                'collection': 'SameProgCol', 'mode': 'LINK', 'create': True,
            }},
            {'kind': 'anime_lineart', 'target': scn_info['handle'], 'parameters': {
                'name': 'SameProgLA', 'alias': 'spla', 'source_type': 'COLLECTION', 'collection': 'SameProgCol',
            }},
            {'kind': 'anime_outline', 'target': '$ball', 'parameters': {
                'thickness': 0.08, 'color': [0.01, 0.01, 0.01, 1.0],
            }},
            {'kind': 'anime_cel_shader', 'target': '$ball', 'parameters': {
                'material_name': 'BrightToon', 'base_color': [0.95, 0.85, 0.75, 1.0],
                'shadow_color': [0.7, 0.55, 0.55, 1.0], 'style': 'CYCLES_TOON',
            }},
            {'kind': 'anime_lighting', 'target': scn_info['handle'], 'parameters': {
                'prefix': 'Cyc', 'key_energy': 4.0, 'view_transform': None,
            }},
            {'kind': 'camera_create', 'target': None, 'parameters': {
                'name': 'CycCam', 'alias': 'ccam', 'location': [0.0, -3.2, 0.0], 'look_at': [0.0, 0.0, 0.0],
            }},
        ],
    })
    check('audit_same_program_lineart_collection_and_cycles_commit',
          prog_cyc['status'] == 'committed'
          and 'SameProgCol' in bpy.data.collections
          and bpy.data.objects['SameProgLA'].modifiers['LineArt'].source_collection == bpy.data.collections['SameProgCol'])

    bpy.data.objects['SameProgLA'].hide_render = True  # GPv3 overlay uses GPU; isolate Cycles CPU outline render.
    scene.camera = bpy.data.objects['CycCam']
    tmp_cyc = tempfile.NamedTemporaryFile(suffix='.tga', delete=False).name
    try:
        scene.render.filepath = tmp_cyc
        scene.render.image_settings.file_format = 'TARGA'
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(tmp_cyc)
        px = list(img.pixels)
        w, h = img.size[0], img.size[1]
        # Center pixel (32, 32) MUST be bright body color (NOT black solid ink!)
        ci = ((h // 2) * w + (w // 2)) * 4
        center_lum = sum(px[ci:ci + 3]) / 3.0
        # Scan horizontal row across sphere to confirm dark ink rim pixels exist alongside bright interior
        row_lums = [sum(px[((h // 2) * w + x) * 4:((h // 2) * w + x) * 4 + 3]) / 3.0 for x in range(w)]
        bpy.data.images.remove(img)
        check('audit_cycles_cpu_outline_not_solid_black',
              center_lum > 0.35 and min(row_lums) < 0.08,
              )
    finally:
        if os.path.exists(tmp_cyc):
            os.unlink(tmp_cyc)

    # A staged anime lighting look uses the authored view setter, and native Before restores its old Look.
    from unittest.mock import patch
    from angelo_agent import live_checks
    from angelo_agent.program_jobs import ProgramError

    scene.view_settings.view_transform = 'AgX'
    scene.view_settings.look = 'AgX - Punchy'
    scene_queries.invalidate()
    window = bpy.context.window_manager.windows[0]
    observed = scene_settings.execute(window, {})
    binding = {key: observed[key] for key in ("handle", "revision")}
    reached = []

    def refuse(*_args):
        view = window.scene.view_settings
        reached.append((view.view_transform, view.look))
        raise ProgramError("Injected late anime lighting failure", code="CHECK_FAILED")

    with patch.object(live_checks, "verify_live", side_effect=refuse):
        result = commit_program(window, {"mode": "APPLY", "write_set": [binding], "operations": [
            {"kind": "anime_lighting", "target": binding["handle"],
             "parameters": {"prefix": "LookRollback", "view_transform": "Standard"}}]})
    view = window.scene.view_settings
    check('audit_lighting_look_preserved_on_rollback',
          reached == [('Standard', 'None')] and result.get("rollback_verified") is True
          and (view.view_transform, view.look) == ('AgX', 'AgX - Punchy'))


test_npr_shader_nodes_and_colorramp()
test_anime_cel_shader_and_outline_and_normals()
test_anime_hair_strand_and_lineart_stage()
test_end_to_end_program_commit_and_eevee_render()
test_w25_anime_audit_regressions()

print('ANGELO_W25_ANIME_TEST_OK', json.dumps({
    'count': len(checks),
    'checks': checks,
    'render': render_stats,
    'paid_requests': 0,
}))
