# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side pure-Python unit tests for Wave 2.5 Anime & Stylized Production Toolkit.

Covers:
1. Native Blender 5.3 NPR & ColorRamp (VAL_TO_RGB) shader node schemas, stop validation,
   shader link rules, and node_generic allowlist checks.
2. All 6 deferred anime production ops (anime_cel_shader, anime_outline, anime_face_normals,
   anime_lineart, anime_hair_strand, anime_lighting): strict schemas, cross-field rules,
   resource dependencies, work bounds, scene binding, and forgiving ergonomics.
3. Deferred schema registration, capability metadata, kind notes, and end-to-end
   angelo_scene_program validation.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import copy
import json
import math
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    action_anime_spec,
    action_npr_nodes,
    codex_reference,
    kind_notes,
    node_generic,
    plan_schema,
    scene_binding,
)
from angelo_agent.action_catalog import (  # noqa: E402
    CAPABILITIES,
    SHADER_NODE_TYPES,
    affected_references,
    catalog,
    estimated_work,
    resource_dependencies,
    validate_operation,
)
from angelo_agent.program_spec import validate_program  # noqa: E402
from angelo_agent.tool_specs import native_plan_schema  # noqa: E402
from plan_budgets import CLAUDE_LEAN_INSTRUCTION_BUDGET_BYTES, LEAN_PLAN_BUDGET_BYTES  # noqa: E402

OBJ = 'scn:' + 'a' * 32 + ':7'
REV = 'b' * 64
SCENE = 'scn:' + 'a' * 32 + ':1'
SCENE_REV = 'c' * 64
IMG_ID = 'dat:' + 'd' * 32 + ':IMAGE:42'


class NPRAndColorRampNodeTests(unittest.TestCase):
    def test_all_npr_nodes_registered_typed_and_not_denied_in_generic(self):
        expected_typed = (
            'VAL_TO_RGB', 'SHADER_TO_RGB', 'BSDF_TOON', 'BSDF_DIFFUSE', 'LAYER_WEIGHT',
            'EMISSION', 'GEOMETRY', 'LIGHT_INFO', 'LIGHT_EVALUATION', 'LIGHT_ACCUMULATION',
            'RAYCAST', 'SHADOW_RAYCAST', 'OUTPUT_AOV',
        )
        for key in expected_typed:
            with self.subTest(key=key):
                self.assertIn(key, SHADER_NODE_TYPES)
                bl_idname = SHADER_NODE_TYPES[key][0]
                self.assertNotIn(bl_idname, node_generic.DENIED_NODES)
                node_generic.check_type(bl_idname, 'SHADER')

    def test_valid_eevee_cel_colorramp_shader_graph(self):
        op = {
            'kind': 'shader_nodes',
            'target': OBJ,
            'parameters': {
                'name': 'HeroCel',
                'nodes': [
                    {'id': 'diff', 'type': 'BSDF_DIFFUSE', 'inputs': {'Color': [1, 1, 1, 1]}},
                    {'id': 's2r', 'type': 'SHADER_TO_RGB'},
                    {'id': 'ramp', 'type': 'VAL_TO_RGB', 'settings': {
                        'interpolation': 'CONSTANT',
                        'color_mode': 'HSV',
                        'stops': [
                            [0.0, [0.4, 0.25, 0.35, 1.0]],
                            [0.45, [0.95, 0.78, 0.72, 1.0]],
                            [0.85, [1.0, 0.96, 0.92, 1.0]],
                        ],
                    }},
                    {'id': 'emit', 'type': 'EMISSION', 'inputs': {'Strength': 1.0}},
                    {'id': 'out', 'type': 'OUTPUT_MATERIAL'},
                ],
                'links': [
                    {'from_node': 'diff', 'from_socket': 'BSDF', 'to_node': 's2r', 'to_socket': 'Shader'},
                    {'from_node': 's2r', 'from_socket': 'Color', 'to_node': 'ramp', 'to_socket': 'Fac'},
                    {'from_node': 'ramp', 'from_socket': 'Color', 'to_node': 'emit', 'to_socket': 'Color'},
                    {'from_node': 'emit', 'from_socket': 'Emission', 'to_node': 'out', 'to_socket': 'Surface'},
                ],
            },
        }
        canonical = validate_operation(op)
        ramp_settings = canonical['parameters']['nodes'][2]['settings']
        self.assertEqual(ramp_settings['interpolation'], 'CONSTANT')
        self.assertEqual(ramp_settings['color_mode'], 'HSV')
        self.assertEqual(len(ramp_settings['stops']), 3)

    def test_valid_blender_53_per_light_npr_and_raycast_graph(self):
        op = {
            'kind': 'shader_nodes',
            'target': OBJ,
            'parameters': {
                'name': 'NPRLightGraph',
                'nodes': [
                    {'id': 'geom', 'type': 'GEOMETRY'},
                    {'id': 'linfo', 'type': 'LIGHT_INFO'},
                    {'id': 'leval', 'type': 'LIGHT_EVALUATION', 'settings': {'mode': 'DIFFUSE'}},
                    {'id': 'sray', 'type': 'SHADOW_RAYCAST', 'inputs': {'Softness': 0.1}},
                    {'id': 'rcast', 'type': 'RAYCAST', 'settings': {'only_local': True}},
                    {'id': 'ramp', 'type': 'VAL_TO_RGB', 'settings': {'interpolation': 'LINEAR'}},
                    {'id': 'mix1', 'type': 'MIX_RGB', 'settings': {'blend_type': 'MULTIPLY'}, 'inputs': {'Fac': 1.0}},
                    {'id': 'mix2', 'type': 'MIX_RGB', 'settings': {'blend_type': 'MULTIPLY'}, 'inputs': {'Fac': 1.0}},
                    {'id': 'lacc', 'type': 'LIGHT_ACCUMULATION'},
                    {'id': 'aov', 'type': 'OUTPUT_AOV', 'settings': {'aov_name': 'CelMask'}},
                    {'id': 'out', 'type': 'OUTPUT_MATERIAL'},
                ],
                'links': [
                    {'from_node': 'geom', 'from_socket': 'Normal', 'to_node': 'leval', 'to_socket': 'Normal'},
                    {'from_node': 'geom', 'from_socket': 'Position', 'to_node': 'sray', 'to_socket': 'Position'},
                    {'from_node': 'geom', 'from_socket': 'Position', 'to_node': 'rcast', 'to_socket': 'Position'},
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
            },
        }
        canonical = validate_operation(op)
        self.assertEqual(len(canonical['parameters']['nodes']), 11)
        self.assertEqual(len(canonical['parameters']['links']), 12)

    def test_colorramp_stop_validation_and_ergonomic_dict_stops(self):
        # Forgiving dict stop form + 3-element RGB -> canonical [pos, [r, g, b, 1.0]]
        op = {
            'kind': 'shader_nodes',
            'target': OBJ,
            'parameters': {
                'nodes': [
                    {'id': 'ramp', 'type': 'VAL_TO_RGB', 'settings': {
                        'stops': [
                            {'position': 0.0, 'color': [0.2, 0.1, 0.3]},
                            {'pos': 0.5, 'color': [0.9, 0.8, 0.7, 1.0]},
                        ],
                    }},
                    {'id': 'emit', 'type': 'EMISSION'},
                    {'id': 'out', 'type': 'OUTPUT_MATERIAL'},
                ],
                'links': [
                    {'from_node': 'ramp', 'from_socket': 'Color', 'to_node': 'emit', 'to_socket': 'Color'},
                    {'from_node': 'emit', 'from_socket': 'Emission', 'to_node': 'out', 'to_socket': 'Surface'},
                ],
            },
        }
        canonical = validate_operation(op)
        self.assertEqual(canonical['parameters']['nodes'][0]['settings']['stops'], [
            [0.0, [0.2, 0.1, 0.3, 1.0]],
            [0.5, [0.9, 0.8, 0.7, 1.0]],
        ])

        # Invalid stops: too few, too many, out of range, bad color, NaN
        bad_stops = [
            [[0.0, [0, 0, 0, 1]]],
            [[i / 17.0, [0, 0, 0, 1]] for i in range(17)],
            [[-0.1, [0, 0, 0, 1]], [1.0, [1, 1, 1, 1]]],
            [[0.0, [0, 0, 0, 1]], [1.2, [1, 1, 1, 1]]],
            [[0.0, [0, 0, 0, 1]], [math.nan, [1, 1, 1, 1]]],
            [[[0, 0, 0, 1], 0.0], [1.0, [1, 1, 1, 1]]],
        ]
        for stops in bad_stops:
            with self.subTest(stops=stops), self.assertRaises(ValueError):
                action_npr_nodes.validate_color_ramp_stops(stops)

    def test_invalid_shader_socket_links_are_rejected(self):
        # Data socket into ShaderToRGB.Shader must fail; BSDF into ColorRamp.Fac must fail
        for bad_link in (
            {'from_node': 'ramp', 'from_socket': 'Color', 'to_node': 's2r', 'to_socket': 'Shader'},
            {'from_node': 'diff', 'from_socket': 'BSDF', 'to_node': 'ramp', 'to_socket': 'Fac'},
        ):
            op = {
                'kind': 'shader_nodes',
                'target': OBJ,
                'parameters': {
                    'nodes': [
                        {'id': 'diff', 'type': 'BSDF_DIFFUSE'},
                        {'id': 's2r', 'type': 'SHADER_TO_RGB'},
                        {'id': 'ramp', 'type': 'VAL_TO_RGB'},
                        {'id': 'emit', 'type': 'EMISSION'},
                        {'id': 'out', 'type': 'OUTPUT_MATERIAL'},
                    ],
                    'links': [
                        bad_link,
                        {'from_node': 'emit', 'from_socket': 'Emission', 'to_node': 'out', 'to_socket': 'Surface'},
                    ],
                },
            }
            with self.subTest(bad_link=bad_link), self.assertRaises(ValueError):
                validate_operation(op)


class AnimeOpsSpecAndErgonomicsTests(unittest.TestCase):
    def test_anime_cel_shader_validation_aliases_and_rules(self):
        # Aliases: cel_color -> base_color, name -> material_name, 3-float RGB -> RGBA, lowercase style
        op = validate_operation({
            'kind': 'anime_cel_shader',
            'target': OBJ,
            'parameters': {
                'name': 'SkinCel',
                'cel_color': [0.95, 0.8, 0.75],
                'shadow_color': [0.6, 0.45, 0.55],
                'bands': 3,
                'shadow_threshold': 0.4,
                'highlight_threshold': 0.85,
                'rim_strength': 1.2,
                'hair_specular': True,
                'base_texture': IMG_ID,
                'style': 'npr_light',
            },
        })
        p = op['parameters']
        self.assertEqual(p['material_name'], 'SkinCel')
        self.assertEqual(p['base_color'], [0.95, 0.8, 0.75, 1.0])
        self.assertEqual(p['shadow_color'], [0.6, 0.45, 0.55, 1.0])
        self.assertEqual(p['style'], 'NPR_LIGHT')
        self.assertEqual(p['base_texture'], IMG_ID)

        # color alias -> base_color; default style is Blender 5.3 NPR_LIGHT with subtle directional rim
        op2 = validate_operation({
            'kind': 'anime_cel_shader', 'target': OBJ, 'parameters': {'color': [0.2, 0.3, 0.8, 1.0]},
        })
        self.assertEqual(op2['parameters']['base_color'], [0.2, 0.3, 0.8, 1.0])
        self.assertEqual(op2['parameters']['style'], 'NPR_LIGHT')
        self.assertAlmostEqual(op2['parameters']['rim_strength'], 0.25)
        self.assertIn('node_group', action_anime_spec.ANIME_CREATES['anime_cel_shader'])

        # default_terminator_linear derives warm coral-peach for skin & neutral low-chroma for white cloth
        from angelo_agent import anime_npr_shader_group as npr_grp
        term = npr_grp.default_terminator_linear([0.85, 0.58, 0.50, 1.0], [0.32, 0.20, 0.30, 1.0])
        self.assertEqual(len(term), 4)
        self.assertTrue(all(math.isfinite(c) and 0.0 <= c <= 1.0 for c in term))
        self.assertGreater(term[0], term[2])
        term_white = npr_grp.default_terminator_linear([0.96, 0.96, 0.98, 1.0], [0.65, 0.66, 0.74, 1.0])
        self.assertLess(abs(term_white[0] - term_white[2]), 0.15)
        self.assertGreater(npr_grp.hl_threshold_from_toon_size(0.56), npr_grp.hl_threshold_from_toon_size(0.75))

        # Conflicting alias + canonical must refuse
        with self.assertRaises(ValueError):
            validate_operation({
                'kind': 'anime_cel_shader', 'target': OBJ,
                'parameters': {'color': [1, 0, 0, 1], 'base_color': [0, 1, 0, 1]},
            })

        # 3-band highlight_threshold <= shadow_threshold must refuse
        with self.assertRaises(ValueError):
            validate_operation({
                'kind': 'anime_cel_shader', 'target': OBJ,
                'parameters': {'bands': 3, 'shadow_threshold': 0.6, 'highlight_threshold': 0.5},
            })

    def test_anime_outline_validation_aliases_and_work_bound(self):
        op = validate_operation({
            'kind': 'anime_outline',
            'target': OBJ,
            'parameters': {'t': 0.012, 'ink_color': [0.05, 0.02, 0.06], 'vertex_group': 'OutlineWeight'},
        })
        self.assertAlmostEqual(op['parameters']['thickness'], 0.012)
        self.assertEqual(op['parameters']['color'], [0.05, 0.02, 0.06, 1.0])
        self.assertEqual(op['parameters']['thickness_factor'], 0.2)
        work = estimated_work(op, {'vertices': 100, 'edges': 200, 'faces': 100})
        self.assertEqual(work['evaluated_vertices'], 400 * 3)

        with self.assertRaises(ValueError):
            validate_operation({'kind': 'anime_outline', 'target': OBJ, 'parameters': {'thickness': 0.0}})

    def test_anime_face_normals_validation(self):
        op = validate_operation({
            'kind': 'anime_face_normals',
            'target': OBJ,
            'parameters': {'vertex_group': 'Face', 'center': [0, 0, 1.5], 'radii': [0.12, 0.14, 0.16], 'apply': True},
        })
        self.assertEqual(op['parameters']['mix_factor'], 1.0)
        self.assertTrue(op['parameters']['apply'])
        with self.assertRaises(ValueError):
            validate_operation({'kind': 'anime_face_normals', 'target': OBJ, 'parameters': {'radii': [0.0, 0.1, 0.1]}})

    def test_anime_lineart_targets_and_scene_binding(self):
        # OBJECT mode targets an object
        op_obj = validate_operation({
            'kind': 'anime_lineart', 'target': OBJ,
            'parameters': {'name': 'CharLineArt', 'alias': 'la', 'source_type': 'object', 'thickness': 12},
        })
        self.assertEqual(op_obj['parameters']['source_type'], 'OBJECT')
        self.assertFalse(scene_binding.scene_only(op_obj))

        # SCENE / COLLECTION mode targets the bound scene (and implicit_targets auto-fills it)
        raw_scene = {'kind': 'anime_lineart', 'parameters': {'source_type': 'SCENE', 'color': [0.01, 0.01, 0.02]}}
        self.assertTrue(scene_binding.scene_only(raw_scene))
        table = SimpleNamespace(scene_handle=SCENE)
        filled = scene_binding.implicit_targets({'operations': [raw_scene]}, table)['operations'][0]
        self.assertEqual(filled['target'], SCENE)
        canonical = validate_operation(filled)
        self.assertEqual(canonical['parameters']['color'], [0.01, 0.01, 0.02, 1.0])

        # collection without source_type COLLECTION must fail
        with self.assertRaises(ValueError):
            validate_operation({
                'kind': 'anime_lineart', 'target': OBJ,
                'parameters': {'source_type': 'OBJECT', 'collection': 'Characters'},
            })

    def test_anime_hair_strand_profiles_aliases_and_counts(self):
        for profile in ('diamond', 'crescent', 'flat_ribbon', 'oval'):
            op = validate_operation({
                'kind': 'anime_hair_strand',
                'target': None,
                'parameters': {'profile': profile, 'w': 0.08, 't': 0.03, 'segs': 10, 'pos': [0, 0, 1.7]},
            })
            self.assertEqual(op['parameters']['profile'], profile.upper())
            self.assertAlmostEqual(op['parameters']['width'], 0.08)
            self.assertAlmostEqual(op['parameters']['thickness'], 0.03)
            self.assertEqual(op['parameters']['segments'], 10)
            work = estimated_work(op)
            self.assertGreater(work['faces'], 0)
            self.assertEqual(affected_references(op), ())

    def test_anime_lighting_scene_binding_and_resource_deps(self):
        raw = {'kind': 'anime_lighting', 'parameters': {
            'view_transform': 'standard', 'key_color': [1.0, 0.95, 0.9, 1.0], 'key_angle_deg': 1.2,
        }}
        self.assertTrue(scene_binding.scene_only(raw))
        table = SimpleNamespace(scene_handle=SCENE)
        filled = scene_binding.implicit_targets({'operations': [raw]}, table)['operations'][0]
        self.assertEqual(filled['target'], SCENE)
        canonical = validate_operation(filled)
        self.assertEqual(canonical['parameters']['view_transform'], 'Standard')
        self.assertEqual(canonical['parameters']['key_color'], [1.0, 0.95, 0.9])
        deps = resource_dependencies(canonical)
        self.assertEqual(deps['mutates'], ['scene'])
        self.assertEqual(deps['properties'], ['view_settings.view_transform', 'view_settings.look'])

    def test_deferred_registration_notes_and_lean_budgets(self):
        anime_kinds = tuple(action_anime_spec.ANIME_SCHEMAS)
        for kind in anime_kinds:
            with self.subTest(kind=kind):
                self.assertIn(kind, plan_schema.DEFERRED_ACTIONS)
                self.assertIn(kind, plan_schema.CLAUDE_DEFERRED_ACTIONS)
                self.assertIsNotNone(kind_notes.note(kind))
                detail = catalog(kind)
                self.assertIn('note', detail)
        looked = plan_schema.lookup('ACTIONS', list(anime_kinds))
        self.assertEqual([a['kind'] for a in looked['actions']], list(anime_kinds))
        self.assertIn('anime', CAPABILITIES)

        lean_bytes = len(json.dumps(native_plan_schema(lean=True), separators=(',', ':')).encode())
        self.assertLessEqual(lean_bytes, LEAN_PLAN_BUDGET_BYTES)
        ref_text = codex_reference.lean_tool_reference(None, short_identifiers=True)
        self.assertIn('anime_cel_shader', ref_text)
        self.assertIn('anime_*', ref_text)

    def test_full_anime_character_scene_program_validates(self):
        program = validate_program('angelo_scene_program', {
            'mode': 'APPLY',
            'write_set': [{'handle': SCENE, 'revision': SCENE_REV}],
            'operations': [
                {'kind': 'create_primitive', 'target': None, 'parameters': {
                    'primitive': 'UV_SPHERE', 'alias': 'head', 'name': 'AnimeHead', 'radius': 0.14,
                    'location': [0, 0, 1.55],
                }},
                {'kind': 'anime_face_normals', 'target': '$head', 'parameters': {'apply': True}},
                {'kind': 'anime_cel_shader', 'target': '$head', 'parameters': {
                    'material_name': 'SkinCel', 'bands': 3, 'rim_strength': 0.6, 'style': 'EEVEE_CEL',
                }},
                {'kind': 'anime_outline', 'target': '$head', 'parameters': {'thickness': 0.004}},
                {'kind': 'anime_hair_strand', 'target': None, 'parameters': {
                    'name': 'FrontBang', 'alias': 'bang', 'profile': 'DIAMOND', 'length': 0.22,
                    'location': [0.0, -0.13, 1.66],
                }},
                {'kind': 'anime_cel_shader', 'target': '$bang', 'parameters': {
                    'material_name': 'HairCel', 'base_color': [0.18, 0.22, 0.45, 1.0],
                    'shadow_color': [0.08, 0.09, 0.24, 1.0], 'hair_specular': True, 'style': 'NPR_LIGHT',
                }},
                {'kind': 'anime_lineart', 'target': '$head', 'parameters': {
                    'name': 'HeadLineArt', 'alias': 'lineart', 'source_type': 'OBJECT', 'thickness': 8,
                }},
                {'kind': 'anime_lighting', 'target': SCENE, 'parameters': {
                    'key_angle_deg': 1.0, 'view_transform': 'Standard',
                }},
            ],
        })
        self.assertEqual(len(program['operations']), 8)

    def test_w25_anime_audit_regressions_lighting_rules_sockets_nullable_vt_and_work(self):
        # 1. Internal-only sockets LightIndex and Weight are rejected on typed NPR lighting nodes
        for ntype, bad_input in (
            ('LIGHT_INFO', {'LightIndex': 0}),
            ('LIGHT_EVALUATION', {'LightIndex': 0}),
            ('LIGHT_ACCUMULATION', {'LightIndex': 0}),
            ('LIGHT_ACCUMULATION', {'Weight': 0.5}),
            ('SHADOW_RAYCAST', {'LightIndex': 0}),
        ):
            with self.subTest(ntype=ntype, bad_input=bad_input), self.assertRaises(ValueError):
                validate_operation({
                    'kind': 'shader_nodes', 'target': OBJ, 'parameters': {
                        'nodes': [
                            {'id': 'n', 'type': ntype, 'inputs': bad_input},
                            {'id': 'e', 'type': 'EMISSION'},
                            {'id': 'o', 'type': 'OUTPUT_MATERIAL'},
                        ],
                        'links': [{'from_node': 'e', 'from_socket': 'Emission', 'to_node': 'o', 'to_socket': 'Surface'}],
                    },
                })

        # 2. Blender 5.3 shader_tree_link_error lighting-node rules
        bad_graphs = [
            # Lighting node -> Emission -> OutputMaterial.Surface (without LightAccumulation)
            (
                [{'id': 'le', 'type': 'LIGHT_EVALUATION'}, {'id': 'em', 'type': 'EMISSION'}, {'id': 'o', 'type': 'OUTPUT_MATERIAL'}],
                [{'from_node': 'le', 'from_socket': 'Factor', 'to_node': 'em', 'to_socket': 'Strength'},
                 {'from_node': 'em', 'from_socket': 'Emission', 'to_node': 'o', 'to_socket': 'Surface'}],
            ),
            # Lighting node -> LightAccumulation.Diffuse Color
            (
                [{'id': 'li', 'type': 'LIGHT_INFO'}, {'id': 'la', 'type': 'LIGHT_ACCUMULATION'}, {'id': 'o', 'type': 'OUTPUT_MATERIAL'}],
                [{'from_node': 'li', 'from_socket': 'Color', 'to_node': 'la', 'to_socket': 'Diffuse Color'},
                 {'from_node': 'la', 'from_socket': 'Shader', 'to_node': 'o', 'to_socket': 'Surface'}],
            ),
            # LightAccumulation -> ShaderToRGB -> OutputMaterial.Surface
            (
                [{'id': 'la', 'type': 'LIGHT_ACCUMULATION'}, {'id': 's2r', 'type': 'SHADER_TO_RGB'},
                 {'id': 'em', 'type': 'EMISSION'}, {'id': 'o', 'type': 'OUTPUT_MATERIAL'}],
                [{'from_node': 'la', 'from_socket': 'Shader', 'to_node': 's2r', 'to_socket': 'Shader'},
                 {'from_node': 's2r', 'from_socket': 'Color', 'to_node': 'em', 'to_socket': 'Color'},
                 {'from_node': 'em', 'from_socket': 'Emission', 'to_node': 'o', 'to_socket': 'Surface'}],
            ),
            # Lighting node -> OutputAOV
            (
                [{'id': 'li', 'type': 'LIGHT_INFO'}, {'id': 'aov', 'type': 'OUTPUT_AOV'},
                 {'id': 'em', 'type': 'EMISSION'}, {'id': 'o', 'type': 'OUTPUT_MATERIAL'}],
                [{'from_node': 'li', 'from_socket': 'Color', 'to_node': 'aov', 'to_socket': 'Color'},
                 {'from_node': 'em', 'from_socket': 'Emission', 'to_node': 'o', 'to_socket': 'Surface'}],
            ),
        ]
        for idx, (nodes, links) in enumerate(bad_graphs):
            with self.subTest(bad_graph=idx), self.assertRaises(ValueError):
                validate_operation({'kind': 'shader_nodes', 'target': OBJ, 'parameters': {'nodes': nodes, 'links': links}})

        # 3. anime_lighting nullable view_transform default=None leaves scene color management untouched
        op_null = validate_operation({'kind': 'anime_lighting', 'target': SCENE, 'parameters': {}})
        self.assertIsNone(op_null['parameters']['view_transform'])
        self.assertEqual(resource_dependencies(op_null)['properties'], [])

        # 4. Curve hair work estimate counts beveled resolution, and live face_normals adds 24x16 proxy
        op_curve = validate_operation({'kind': 'anime_hair_strand', 'target': None, 'parameters': {'convert_to_mesh': False}})
        w_curve = estimated_work(op_curve)
        self.assertGreater(w_curve['faces'], 100)
        op_fn_live = validate_operation({'kind': 'anime_face_normals', 'target': OBJ, 'parameters': {'apply': False}})
        op_fn_bake = validate_operation({'kind': 'anime_face_normals', 'target': OBJ, 'parameters': {'apply': True}})
        w_live = estimated_work(op_fn_live, {'vertices': 100, 'edges': 200, 'faces': 100})
        w_bake = estimated_work(op_fn_bake, {'vertices': 100, 'edges': 200, 'faces': 100})
        self.assertEqual(w_live['faces'] - w_bake['faces'], 384)


if __name__ == '__main__':
    unittest.main()
