# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure catalog contracts: closed schemas, exact defaults and work bounds."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import copy
import ast
import json
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
from angelo_agent.action_catalog import (
    ACTION_SCHEMAS, CAPABILITIES, action_capabilities, affected_references,
    catalog, estimated_work, resource_dependencies, validate_operation,
)


def action(kind, parameters=None, target='doc:object:abc'):
    return {'kind': kind, 'target': target, 'parameters': parameters or {}}


def geometry_chain(levels):
    nodes = [{'id': 'input', 'type': 'GROUP_INPUT'}, {'id': 'output', 'type': 'GROUP_OUTPUT'}]
    links, previous = [], 'input'
    for index, level in enumerate(levels):
        identifier = 'sub' + str(index)
        nodes.append({'id': identifier, 'type': 'SUBDIVIDE_MESH', 'inputs': {'Level': level}})
        links.append({'from_node': previous, 'from_socket': 'Geometry' if previous == 'input' else 'Mesh',
                      'to_node': identifier, 'to_socket': 'Mesh'})
        previous = identifier
    links.append({'from_node': previous, 'from_socket': 'Geometry' if previous == 'input' else 'Mesh',
                  'to_node': 'output', 'to_socket': 'Geometry'})
    return action('geometry_nodes', {'nodes': nodes, 'links': links})


class NativeActionCatalogTests(unittest.TestCase):
    def test_public_catalog_facade_keeps_single_schema_owner(self):
        from angelo_agent import action_catalog, action_schema_types, action_schemas
        for name in ('ACTION_SCHEMAS', 'OPERATION_SCHEMAS', 'PARAMETER_SCHEMAS', 'CAPABILITIES',
                     'MODIFIER_SETTINGS', 'SHADER_NODE_TYPES', 'GEOMETRY_NODE_TYPES'):
            self.assertIs(getattr(action_catalog, name), getattr(action_schemas, name))
        self.assertIs(action_catalog.number, action_schema_types.number)
        self.assertIs(action_catalog.HANDLE, action_schema_types.HANDLE)

    def test_action_modules_are_bounded_and_use_explicit_imports(self):
        addon = Path(__file__).resolve().parents[3] / 'scripts/addons_core/angelo_agent'
        names = ('action_catalog', 'action_schema_types', 'action_schemas', 'action_kernels',
                 'action_context', 'action_budget', 'action_node_graphs', 'action_nodes',
                 'action_modifiers', 'action_edit_context', 'action_mesh', 'action_object',
                 'action_camera_light_spec', 'action_camera_light',
                 'action_selectors', 'action_spatial_spec', 'action_spatial',
                 'action_boolean_spec', 'action_boolean_ops', 'action_ergonomics',
                 'action_npr_nodes', 'action_anime_spec', 'action_anime_shaders', 'action_anime_ops',
                 'action_hair_ops', 'hair_sculpt_spec', 'hair_sculpt_math', 'hair_sculpt_braid_math',
                 'action_w4_registry',
                 'action_parametric_spec', 'action_parametric_math', 'action_parametric_ops',
                 'action_mesh_hygiene_spec', 'action_mesh_hygiene_ops',
                 'action_pbr_spec', 'action_pbr_ops', 'action_studio_spec', 'action_studio_ops',
                 'action_placement_spec', 'action_placement_ops')
        pure = {'action_catalog', 'action_schema_types', 'action_schemas', 'action_camera_light_spec',
                'action_properties', 'action_world_spec', 'action_selectors', 'action_spatial_spec',
                'action_boolean_spec', 'action_ergonomics', 'action_npr_nodes', 'action_anime_spec',
                'hair_sculpt_spec', 'hair_sculpt_math', 'hair_sculpt_braid_math',
                'action_w4_registry',
                'action_parametric_spec', 'action_parametric_math', 'action_mesh_hygiene_spec',
                'action_pbr_spec', 'action_studio_spec', 'action_placement_spec'}
        for name in names:
            source = (addon / (name + '.py')).read_text()
            with self.subTest(module=name):
                self.assertLessEqual(len(source.splitlines()), 500)
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.ImportFrom):
                        self.assertNotIn('*', [alias.name for alias in node.names])
                        if name in pure:
                            self.assertNotIn(node.module, {'bpy', 'bmesh', 'mathutils'})
                    elif isinstance(node, ast.Import) and name in pure:
                        self.assertFalse({'bpy', 'bmesh', 'mathutils'} & {alias.name for alias in node.names})

    def test_all_actions_have_strict_schema_and_bounded_discovery(self):
        self.assertEqual(set(ACTION_SCHEMAS), set(CAPABILITIES['kinds']))
        discovery = action_capabilities()
        encoded = json.dumps(discovery, allow_nan=False)
        # The complete catalog is internal; discovery returns the bounded index. 160,000: the typed torus
        # took it past 150,000. 161,000: the scene camera's {"object": handle} form, in every schema that
        # holds property values, took it 159,668 -> 160,150 (measured). 170,000: every typed object pointer
        # also takes that form (action_schema_types.POINTER), written out in full here: 160,150 -> 167,850
        # (measured). 185,000: semantic face/edge selectors, PIPE primitive and 4 new deferred kinds
        # (object_align, mesh_boolean, pattern_linear, pattern_radial) took it 167,850 -> 178,547 (measured).
        # 205,000: typed Blender 5.3 NPR/ColorRamp shader nodes and 6 deferred anime production ops took it
        # 178,547 -> 196,833 (measured). 210,000: adding hand_grab_prop and 3 shape key toolkit kinds (78 total)
        # took it 196,833 -> 205,554 (measured). 245,000: Wave 4 Top-8 + 6 Anime Character Pipeline ops (92 total).
        # 255,000: Wave 5 anim_layer + 3 wrapped kinds (96 total).
        # 280,000: v2.4.0 Stylized Hair (5 kinds) + Profile-Free Clothing Refit (3 kinds) = 104 total.
        # 355,000: v2.5.0 Multi-Layer Cloth, Garment Studio, Wrinkle Maps, Char Precision, Takes,
        # Light Mixer, Animator Pack, Volume Array, Shelves Migrator, Pattern Tools, Flat Retopo,
        # Procedural Garment Shell, Unified Deformable Physics, Tactile Hand Feel, Puppet Body Pose,
        # Character Conform & Rig Transfer (131 total).
        # 480,000: v3.0.0 (v2.6.0–v3.0.0) Blockout Video, 3D PBR Painting, OpenPBR/MaterialX/POM,
        # Universal Fields & Motion Graphics, Group Objects/Primitives/Splines, Geodesic Skinning & Playback,
        # Multi-Physics/Fracture/Neural/Groom/Creature Rig, Terrain/Crowd/Sculpt/ProcTex/AST Math/CAD,
        # Sparse Smoke/Fire, PBF Liquid, Field Particles, Live USD, Batch Flows, Engine Link, Flesh, Deep EXR,
        # Foliage, Garment Pattern Graph, Jewelry Studio, Soft Leg Anti-Pop, Animation Sliders & Motion Tools (203 total).
        # v3.3.0 End-to-End Stylized & Avatar Hair Studio (+8 verbs: hair_analyze_strands, hair_strip_uv,
        # hair_optimize_strands, hair_rhythm_vary, hair_texture_studio, hair_physics_rig, hair_refit_avatar,
        # hair_custom_shapekeys = 211 total).
        # v3.3.0 Coding-Agent Optimization (+22 verbs: mesh_from_data, mesh_profile, mesh_heightfield,
        # mesh_parametric, repeat, generate, scene_assemble, bone_constraint_manage, ik_setup, bones_from_data,
        # skin_bind, weights_op, driver_set, keyframes_set, modifier_input_set, node_graph_patch,
        # material_pbr_setup, image_manage, attribute_fill, rigidbody_setup, gp_draw, scene_hygiene_ops = 233 total).
        # v3.3.0 Image to PBR Studio (+1 verb: image_to_pbr = 234 total).
        # v3.3.0 Anime Hair HM & Live Ring Studio (+1 verb: hair_hm_studio = 235 total).
        # v3.3.0 Character Anatomy, Skinning & Textile Studio (+6 verbs: char_measure, char_proportion_sculpt,
        # char_extremity_detail, char_skin_reduce, garment_textile_bake, garment_fit_map = 241 total).
        # v3.3.0 Procedural Fracture & Edge Damage (+2 verbs: fracture_edge_damage, fracture_bake_shards = 243 total;
        # measured 825,594).
        # v3.3.0 Wave 2B/2C (+7 verbs: asset_import, asset_export, texture_bake, mesh_loop_cut, mesh_remesh,
        # shape_key_edit, fcurve_edit + Selectors v2 + widened ARRAY/BOOLEAN/BEVEL/DISPLACE = 250 total).
        # v3.3.0 Universal GGML Motion, Incremental Prompt Timeline & Audition Studio (+3 verbs:
        # motion_prompt_timeline, motion_preview_mannequin, motion_backend_inspect = 253 total).
        # v3.3.0 Pillars 14-17 Character Motion, Facial Hair/UE5 Groom, Eye Motion, Portrait PBR, Morph LODs & glTF 2.0
        # (+7 verbs: hand_motion_catalog, hand_motion_apply, face_eye_motion, char_pose_support,
        # char_portrait_skin_bake, char_lod_chain, gltf_conformance_check = 260 total).
        # v3.3.0 Pillar 19 Hair Card Studio (+4 verbs: create_hair_cards, edit_hair_cards, view_hair_cards,
        # inspect_hair_cards = 264 total).
        # v3.3.0 Pillar 22 Reference & Fold Sandbox (+3 verbs: ref_sandbox_stage, ref_sandbox_pose,
        # ref_sandbox_look = 267 total).
        # v4.0.0 9 Studio Actions (+9 verbs: sim_cache_manage, fluid_whitewater_sim, fluid_vdb_sequence,
        # gnm_head_studio, dcc_parity_tools, pose_library_ops, vat_livelink_ops, arch_interior_suite,
        # print_prep_ops = 276 total).
        # v4.0.0 Wave 2 Community Suite (+8 verbs: camera_studio_ops, render_queue_ops, game_ready_pipeline,
        # avatar_optimize_ops, audio_spectrum_ops, motion_path_ops, product_viz_ops, material_manager_ops = 284 total).
        # v4.0.0 Cross-Platform MoCap Studio (+1 unified verb: mocap_studio_ops = 285 total).
        # v4.0.0 Wave 3 Community Studios (+12 unified verbs: vfx_matchmove_ops, bake_skew_cage_ops, cad_sketcher_ops,
        # vehicle_mech_rig_ops, vram_relink_ops, botanical_growth_ops, roads_facades_ops, storyboard_previs_ops,
        # lidar_scan_ops, lookdev_turntable_ops, shader_translate_ops, gsplat_studio_ops = 297 total).
        # v4.0.0 2.5D Layered Puppet & 2D-Look 3D Camera Cheat Studio (+1 verb: puppet_25d_ops = 298 total; measured 982,917).
        # v4.0.0 Animated Mesh-to-3DGS & Triangle-Bound Splat Studio (+1 verb: gsplat_rig_ops = 299 total).
        # v4.0.0 Unified Headless MCP (+1 typed verb: object_shade = 314 total).
        # v4.0.0 Photo Peel Studio (+1 verb: photo_peel_ops = 315 total).
        # v4.0.0 Cross-Platform VFX Shot Studio (+1 unified verb: vfx_shot_ops = 316 total).
        # v4.0.0 Procedural Crowd Studio (+1 verb: crowd_studio_ops = 317 total).
        # v4.0.0 3D Painterly Brushstroke Studio (+1 verb: painterly_studio_ops = 318 total).
        # v4.0.0 Modular Procedural Rig, Layered Skinning, Shot Sculpt & Live Cage Studio (+1 verb: rig_anim_studio_ops = 319 total).
        # v4.1.0 Exact IPC + Jolt 5.6 + Weight Inpaint + Pose Gallery + Hair Guide Cage + Coupled Airflow/Tailor/Pipeline IR (+0 new verbs = 326 total).
        self.assertLess(len(encoded), 1290000)
        from angelo_agent.action_catalog import action_index
        index = action_index()
        self.assertLess(len(json.dumps(index, allow_nan=False)), 56500)
        self.assertEqual([entry['kind'] for entry in index['actions']], list(ACTION_SCHEMAS))
        self.assertEqual(len(discovery["actions"]), 326)
        discovery['summary']['kinds'].clear()
        self.assertEqual(len(CAPABILITIES["kinds"]), 326)
        for kind in ACTION_SCHEMAS:
            detail = catalog(kind)
            detail['parameters'].clear()
            self.assertTrue(ACTION_SCHEMAS[kind])

    def test_creation_defaults_are_explicit_independent_and_idempotent(self):
        source = action('create_primitive', {'primitive': 'CUBE', 'alias': 'body'}, None)
        canonical = validate_operation(source)
        self.assertEqual(canonical['parameters']['size'], 2)
        self.assertEqual(canonical['parameters']['rotation'], [0, 0, 0])
        self.assertEqual(canonical['parameters']['scale'], [1, 1, 1])
        self.assertEqual(validate_operation(canonical), canonical)
        canonical['parameters']['location'][0] = 77
        self.assertNotIn('location', source['parameters'])
        self.assertEqual(affected_references(source), ())
        self.assertEqual(resource_dependencies(source)['creates'], ['object', 'mesh'])

    def test_unknown_fields_kinds_and_name_lookup_targets_are_rejected(self):
        inputs = [action('execute_python', {'code': 'print(1)'}),
                  action('transform', {'location': [0, 0, 0], 'data_path': 'name'}),
                  action('create_primitive', {'primitive': 'CUBE', 'radius': 1}, None),
                  action('transform', {'location': [0, 0, 0]}, 'Artist Cube'),
                  action('transform', {'location': [0, 0, 0]}, '../path'),
                  action('create_primitive', {'primitive': 'CUBE'}, 'doc:object:abc'),
                  dict(action('transform', {'location': [0, 0, 0]}), code='exec(1)')]
        for value in inputs:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_operation(value)

    def test_finite_numeric_limits_booleans_and_singular_scales(self):
        for bad in (math.nan, math.inf, -math.inf, True, 10 ** 1000, -1, 1001):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation(action('create_primitive', {'primitive': 'CUBE', 'size': bad}, None))
        for bad in ([0, 1, 1], [1, math.nan, 1], [1, True, 1], [1, 1, 1001]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation(action('transform', {'scale': bad}))
        for value in (action('transform'), action('mesh_extrude', {'face_indices': [0], 'translation': [0, 0, 0]}),
                      action('keyframe_insert', {'property': 'rotation_euler', 'value': [0, 100001, 0]}),
                      action('modifier_add', {'type': 'MIRROR', 'settings': {'axes': [False] * 3}})):
            with self.assertRaises(ValueError):
                validate_operation(value)
        # A key takes the value its schema states: three turns of a wheel are 6 pi (it once stopped at 2 pi).
        spin = validate_operation(action('keyframe_insert', {'property': 'rotation_euler', 'value': [0, 6 * math.pi, 0]}))
        self.assertEqual(spin['parameters']['value'][1], 6 * math.pi)

    def test_index_scope_defaults_and_rule_selector_normalization(self):
        value = validate_operation(action('mesh_extrude', {'face_indices': [0], 'translation': [0, 0, 1]}))
        self.assertEqual(value['parameters']['index_scope'], 'INITIAL')
        self.assertEqual(value['parameters']['topology_step'], 0)
        with self.assertRaises(ValueError):
            validate_operation(action('mesh_bevel', {'edge_indices': [0], 'index_scope': 'INITIAL', 'topology_step': 1}))
        selector = validate_operation(action('mesh_inset', {'face_selector': {'normal': [0, 0, .5]}}))
        self.assertEqual(selector['parameters']['face_selector']['normal'], [0, 0, 1])
        for parameters in ({'face_indices': [0, 0]}, {'face_indices': [True]}, {'face_indices': list(range(4097))},
                           {'face_indices': [0], 'face_selector': {'normal': [0, 0, 1]}},
                           {'face_selector': {'normal': [0, 0, 0]}}, {'face_selector': {'area_min': 2, 'area_max': 1}}):
            with self.subTest(parameters=parameters), self.assertRaises(ValueError):
                validate_operation(action('mesh_inset', parameters))

    def test_resource_dependencies_include_all_staged_operands(self):
        examples = [
            (action('modifier_add', {'type': 'BOOLEAN', 'settings': {'operand': '$cutter'}}), '$cutter'),
            (action('parent_set', {'parent': 'doc:object:parent'}), 'doc:object:parent'),
            (action('constraint_add', {'type': 'COPY_LOCATION', 'target': '$leader'}), '$leader'),
            (action('armature_bind', {'armature': '$rig', 'groups': [
                {'bone': 'Root', 'weights': [{'vertex': 0, 'weight': 1}]}]}), '$rig'),
        ]
        for operation, operand in examples:
            with self.subTest(operation=operation):
                self.assertEqual(affected_references(operation), ('doc:object:abc', operand))
        self.assertTrue(resource_dependencies(action('keyframe_insert', {'property': 'location', 'value': [0, 0, 0]}))['private_action'])
        self.assertTrue(resource_dependencies(action('material_principled'))['private_mesh'])

    def test_modifier_and_constraint_whitelists_have_no_rna_escape(self):
        for value in (action('modifier_add', {'type': 'SKIN', 'settings': {'bad path': 1}}),
                      action('modifier_add', {'type': 'skin'}), action('modifier_add', {'type': 'ARRAY', 'settings': {'fit_type': 'FIT_CURVE'}}),
                      action('modifier_add', {'type': 'ARRAY', 'settings': {'count': 65}}),
                      action('modifier_add', {'type': 'SHRINKWRAP', 'settings': {}}),
                      action('modifier_add', {'type': 'DISPLACE', 'settings': {'texture': 'Clouds'}}),
                      action('modifier_add', {'type': 'SUBSURF', 'settings': {'levels': 4}}),
                      action('modifier_configure', {'type': 'BEVEL', 'modifier': 'Bevel', 'settings': {'path': 'width'}}),
                      action('modifier_add', {'type': 'BOOLEAN', 'settings': {'operand': 'doc:object:abc'}}),
                      action('constraint_add', {'type': 'PYTHON'}),
                      action('constraint_add', {'type': 'TRACK_TO', 'target': '$a', 'settings': {'track_axis': 'TRACK_Z', 'up_axis': 'UP_Z'}})):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_operation(value)

    def test_nodes_are_closed_acyclic_and_have_typed_link_endpoints(self):
        value = validate_operation(geometry_chain([1]))
        self.assertEqual(value['parameters']['nodes'][2]['inputs']['Level'], 1)
        for mutate in [lambda p: p['nodes'].append({'id': 'evil', 'type': 'SCRIPT'}),
                       lambda p: p['links'][0].update(to_node='missing'),
                       lambda p: p['links'][0].update(from_socket='python'),
                       lambda p: p['links'].append({'from_node': 'sub0', 'from_socket': 'Mesh', 'to_node': 'sub0', 'to_socket': 'Mesh'}),
                       lambda p: p['nodes'].append({'id': 'output', 'type': 'GROUP_OUTPUT'})]:
            bad = geometry_chain([1]); mutate(bad['parameters'])
            with self.assertRaises(ValueError):
                validate_operation(bad)

    def test_work_preflight_reports_large_acyclic_expansion(self):
        work = estimated_work(geometry_chain([2, 2, 2, 2]), {'vertices': 8, 'edges': 12, 'faces': 6})
        self.assertGreater(work['evaluated_vertices'], 500000)
        cube = estimated_work(action('create_primitive', {'primitive': 'CUBE'}, None))
        self.assertEqual((cube['vertices'], cube['edges'], cube['faces']), (8, 12, 6))
        with self.assertRaises(ValueError):
            estimated_work(action('transform', {'location': [0, 0, 0]}), {'vertices': True})

    def test_bones_and_explicit_weights_are_bounded_acyclic_and_normalized(self):
        params = {'bones': [{'name': 'Root', 'head': [0, 0, 0], 'tail': [0, 0, 1]},
                            {'name': 'Tip', 'head': [0, 0, 1], 'tail': [0, 0, 2], 'parent': 'Root', 'connected': True}]}
        canonical = validate_operation(action('armature_create', params, None))
        self.assertEqual(canonical['parameters']['bones'][0]['roll'], 0)
        for mutation in (lambda p: p['bones'][0].update(tail=[0, 0, 0]),
                         lambda p: p['bones'][0].update(parent='Tip'),
                         lambda p: p['bones'][1].update(head=[1, 0, 1]),
                         lambda p: p['bones'][1].update(name='Root')):
            bad = copy.deepcopy(params); mutation(bad)
            with self.assertRaises(ValueError):
                validate_operation(action('armature_create', bad, None))
        with self.assertRaises(ValueError):
            validate_operation(action('armature_bind', {'armature': '$rig', 'groups': [
                {'bone': 'Root', 'weights': [{'vertex': 0, 'weight': .7}]},
                {'bone': 'Tip', 'weights': [{'vertex': 0, 'weight': .7}]}]}))


if __name__ == '__main__':
    unittest.main()
