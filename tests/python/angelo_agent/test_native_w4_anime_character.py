# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side pure-Python unit tests for Wave 4 Production Anime Character Pipeline.

Covers all 6 deferred Wave 4 native action kinds:
1. ``anime_character_base`` — parametric clean-quad anime head + body presets & sliders.
2. ``anime_eye_kit`` — layered parallax eyes, sculpted lashes, brows, and mouth interior.
3. ``anime_hair_style`` — 4-layer deterministic BVH-cleared anime hairstyle system.
4. ``anime_face_sdf_shader`` — packed 2D Face Shadow SDF shader (EEVEE + Cycles).
5. ``anime_garment_fit`` — zero-clipping starter & custom garment conform, mask, weights, shape-key sync.
6. ``anime_character_check`` — quantitative read-only anime character QC verification.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    anime_char_spec,
    codex_reference,
    derived_checks,
    derived_geometry,
    kind_notes,
    plan_schema,
)
from angelo_agent.action_catalog import (  # noqa: E402
    affected_references,
    catalog,
    estimated_work,
    resource_dependencies,
    validate_operation,
    written_references,
)
from angelo_agent.program_spec import validate_program  # noqa: E402
from angelo_agent.tool_specs import native_plan_schema  # noqa: E402
from plan_budgets import LEAN_PLAN_BUDGET_BYTES  # noqa: E402

OBJ = 'scn:' + 'a' * 32 + ':7'
REV = 'b' * 64
OTHER = 'scn:' + 'a' * 32 + ':9'
OTHER_REV = 'd' * 64
THIRD = 'scn:' + 'a' * 32 + ':11'
THIRD_REV = 'e' * 64
SCENE = 'scn:' + 'a' * 32 + ':1'
SCENE_REV = 'c' * 64


class AnimeCharBaseSpecTests(unittest.TestCase):
    def test_defaults_presets_sliders_and_ergonomics(self):
        for style in ('genshin_tall', 'genshin_medium', 'shonen', 'shojo', 'chibi'):
            op = validate_operation({
                'kind': 'anime_character_base',
                'target': None,
                'parameters': {
                    'style': style,
                    'body_type': 'female',
                    'part': 'full_body',
                    'pose': 'a_pose',
                    'skin_color': [0.98, 0.85, 0.78],
                    'eye_scale': 1.15,
                    'chin_sharpness': 0.65,
                    'cheek_fullness': 0.45,
                    'nose_height': 0.35,
                    'shoulder_width': 0.95,
                    'waist_ratio': 0.88,
                    'hip_ratio': 1.05,
                    'bust_size': 0.45,
                    'leg_ratio': 1.05,
                    'subdiv_levels': 1,
                    'name': 'HeroBase',
                    'alias': 'hero',
                },
            })
            p = op['parameters']
            self.assertEqual(p['style'], style.upper())
            self.assertEqual(p['body_type'], 'FEMALE')
            self.assertEqual(p['part'], 'FULL_BODY')
            self.assertEqual(p['pose'], 'A_POSE')
            self.assertEqual(p['skin_color'], [0.98, 0.85, 0.78, 1.0])
            self.assertEqual(p['subdiv_levels'], 1)
            self.assertIsNone(op['target'])
            self.assertEqual(affected_references(op), ())
            self.assertEqual(written_references(op), ())
            work = estimated_work(op)
            self.assertGreater(work['faces'], 1000)

    def test_slider_bounds_and_invalid_values_refused(self):
        bad_params = [
            {'style': 'REALISTIC'},
            {'body_type': 'ROBOT'},
            {'part': 'HANDS_ONLY'},
            {'pose': 'C_POSE'},
            {'height_m': 0.2},
            {'height_m': 3.5},
            {'eye_scale': 0.3},
            {'eye_scale': 2.0},
            {'chin_sharpness': 1.5},
            {'bust_size': -0.1},
            {'subdiv_levels': 3},
            {'subdiv_levels': 1.0},
        ]
        for params in bad_params:
            with self.subTest(params=params), self.assertRaises(ValueError):
                validate_operation({'kind': 'anime_character_base', 'target': None, 'parameters': params})


class AnimeEyeAndHairSpecTests(unittest.TestCase):
    def test_anime_eye_kit_validation_and_read_only_target(self):
        for shape in ('round', 'almond', 'cat', 'star', 'droopy'):
            for hl in ('round', 'star', 'heart', 'dual'):
                op = validate_operation({
                    'kind': 'anime_eye_kit',
                    'target': OBJ,
                    'parameters': {
                        'eye_shape': shape,
                        'highlight_style': hl,
                        'iris_color': [0.15, 0.45, 0.90],
                        'iris_secondary_color': [0.55, 0.88, 1.0],
                        'sclera_color': [0.99, 0.98, 0.99],
                        'lash_color': [0.06, 0.04, 0.08],
                        'brow_color': [0.18, 0.14, 0.24],
                        'eye_scale': 1.05,
                        'brow_angle_deg': -4.0,
                        'include_mouth_interior': True,
                        'name_prefix': 'HeroEyes',
                        'alias': 'eyes',
                    },
                })
                p = op['parameters']
                self.assertEqual(p['eye_shape'], shape.upper())
                self.assertEqual(p['highlight_style'], hl.upper())
                self.assertEqual(p['iris_color'], [0.15, 0.45, 0.90, 1.0])
                self.assertEqual(affected_references(op), (OBJ,))
                self.assertEqual(written_references(op), ())

    def test_anime_hair_style_all_combos_and_read_only_target(self):
        op = validate_operation({
            'kind': 'anime_hair_style',
            'target': OBJ,
            'parameters': {
                'bangs': 'm_bangs',
                'back_style': 'twintails',
                'side_locks': 'long',
                'ahoge': True,
                'length': 1.25,
                'volume': 1.1,
                'strand_count': 32,
                'curl': 0.2,
                'clearance_mm': 3.0,
                'seed': 777,
                'hair_color': [0.18, 0.22, 0.45],
                'tip_color': [0.55, 0.72, 0.98],
                'angel_ring_strength': 0.75,
                'create_physics_bones': True,
                'name': 'HeroHair',
                'alias': 'hair',
            },
        })
        p = op['parameters']
        self.assertEqual(p['bangs'], 'M_BANGS')
        self.assertEqual(p['back_style'], 'TWINTAILS')
        self.assertEqual(p['side_locks'], 'LONG')
        self.assertEqual(p['hair_color'], [0.18, 0.22, 0.45, 1.0])
        self.assertEqual(p['tip_color'], [0.55, 0.72, 0.98, 1.0])
        self.assertEqual(affected_references(op), (OBJ,))
        self.assertEqual(written_references(op), ())
        self.assertGreater(estimated_work(op)['faces'], 500)

        # Out-of-bounds strand count / clearance refused
        for bad in ({'strand_count': 4}, {'strand_count': 100}, {'clearance_mm': 0.1}, {'length': 3.0}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation({'kind': 'anime_hair_style', 'target': OBJ, 'parameters': bad})

    def test_hair_presets_resolve_before_approval_and_keep_explicit_overrides(self):
        def validated(**params):
            op = validate_operation({'kind': 'anime_hair_style', 'target': OBJ, 'parameters': params})
            self.assertEqual(validate_operation(op), op)
            return op['parameters']

        for style in ('BUZZ', 'CROP', 'CURLY_TOP', 'SPIKY_SHONEN'):
            p = validated(back_style=style)
            self.assertEqual((p['side_locks'], p['bangs']), ('NONE', 'NONE'))
        self.assertEqual(validated(back_style='short_bob', bangs='cover_right')['side_locks'], 'NONE')
        self.assertEqual(validated(back_style='crop', side_locks='long')['side_locks'], 'LONG')
        self.assertEqual(validated()['side_locks'], 'MEDIUM')
        self.assertEqual(validated()['bangs'], 'M_BANGS')

    def test_custom_hair_guides_are_bounded_and_counted(self):
        def op(**params):
            return validate_operation({'kind': 'anime_hair_style', 'target': OBJ, 'parameters': params})

        path = [[0, 0, 1], [0, 0, 1.3], [0.3, -0.1, 1.6]]
        guide = {'points': path, 'roll': 30}
        custom = op(back_style='CUSTOM', guides=[guide], scalp_cap=False)
        self.assertEqual(validate_operation(custom), custom)
        self.assertEqual(written_references(custom), ())
        self.assertEqual(estimated_work(op(guides=[guide]))['vertices'] - estimated_work(op())['vertices'], 24)
        for bad in ({'back_style': 'CUSTOM'}, {'back_style': 'BUZZ', 'scalp_cap': False},
                    {'guides': [guide] * 97}, {'guides': [{'points': path[:1]}]},
                    {'guides': [{'points': [[0, 0, 1], [0, 0, 1]]}]},
                    {'guides': [{'points': [[0, 0, 1], [0, 13, 1]]}]},
                    {'guides': [dict(guide, width=-1)]}, {'guides': [dict(guide, mystery=True)]},
                    {'fringe_length': 0.1}):
            with self.subTest(keys=list(bad)), self.assertRaises(ValueError):
                op(**bad)


class AnimeFaceSDFAndGarmentSpecTests(unittest.TestCase):
    def test_anime_face_sdf_shader_light_target_and_self_pointer_refusal(self):
        op = validate_operation({
            'kind': 'anime_face_sdf_shader',
            'target': OBJ,
            'parameters': {
                'skin_color': [0.98, 0.85, 0.78],
                'shadow_color': [0.85, 0.62, 0.62],
                'blush_color': [0.96, 0.56, 0.58],
                'blush_strength': 0.38,
                'shadow_softness': 0.035,
                'rim_color': [1.0, 0.96, 0.94],
                'rim_strength': 0.28,
                'light_azimuth_deg': 45.0,
                'light_elevation_deg': 20.0,
                'sdf_resolution': 256,
                'light_target': {'object': OTHER},
            },
        })
        self.assertEqual(op['parameters']['light_target'], OTHER)
        self.assertEqual(op['parameters']['skin_color'], [0.98, 0.85, 0.78, 1.0])
        self.assertEqual(affected_references(op), (OBJ, OTHER))
        self.assertEqual(written_references(op), (OBJ,))
        self.assertEqual(resource_dependencies(op)['mutates'], ['object', 'mesh', 'materials', 'node_groups'])

        with self.assertRaises(ValueError):
            validate_operation({
                'kind': 'anime_face_sdf_shader',
                'target': OBJ,
                'parameters': {'light_target': OBJ},
            })

    def test_anime_garment_fit_mutual_exclusion_and_mask_mutability(self):
        # Preset mode with mask_covered_body=True mutates target
        op_preset = validate_operation({
            'kind': 'anime_garment_fit',
            'target': OBJ,
            'parameters': {
                'garment_preset': 'pleated_skirt',
                'color': [0.14, 0.16, 0.30],
                'secondary_color': [0.92, 0.88, 0.78],
                'clearance_mm': 3.5,
                'hem_length': 1.0,
                'pleat_count': 20,
                'mask_covered_body': True,
                'alias': 'skirt',
            },
        })
        self.assertEqual(op_preset['parameters']['garment_preset'], 'PLEATED_SKIRT')
        self.assertEqual(op_preset['parameters']['color'], [0.14, 0.16, 0.30, 1.0])
        self.assertEqual(affected_references(op_preset), (OBJ,))
        self.assertEqual(written_references(op_preset), (OBJ,))

        # Custom garment_object with mask_covered_body=False leaves target read-only
        op_custom = validate_operation({
            'kind': 'anime_garment_fit',
            'target': OBJ,
            'parameters': {
                'garment_object': {'object': OTHER},
                'mask_covered_body': False,
                'alias': 'custom_fit',
            },
        })
        self.assertEqual(op_custom['parameters']['garment_object'], OTHER)
        self.assertEqual(affected_references(op_custom), (OBJ, OTHER))
        self.assertEqual(written_references(op_custom), ())

        # Neither preset nor object -> refused
        with self.assertRaises(ValueError):
            validate_operation({'kind': 'anime_garment_fit', 'target': OBJ, 'parameters': {}})

        # Both preset and object -> refused
        with self.assertRaises(ValueError):
            validate_operation({
                'kind': 'anime_garment_fit',
                'target': OBJ,
                'parameters': {'garment_preset': 'TUNIC_TOP', 'garment_object': OTHER},
            })

        # Self-pointer garment_object == target -> refused
        with self.assertRaises(ValueError):
            validate_operation({
                'kind': 'anime_garment_fit',
                'target': OBJ,
                'parameters': {'garment_object': OBJ},
            })

    def test_anime_character_check_references_and_read_only(self):
        op = validate_operation({
            'kind': 'anime_character_check',
            'target': OBJ,
            'parameters': {
                'eyes': [{'object': OTHER}],
                'hair': [THIRD],
                'garments': [{'object': OTHER}, THIRD],
            },
        })
        self.assertEqual(op['parameters']['eyes'], [OTHER])
        self.assertEqual(op['parameters']['hair'], [THIRD])
        self.assertEqual(op['parameters']['garments'], [OTHER, THIRD])
        self.assertEqual(affected_references(op), (OBJ, OTHER, THIRD))
        self.assertEqual(written_references(op), ())
        self.assertEqual(resource_dependencies(op)['mutates'], [])

        # Self-pointer refused
        for bad in ({'eyes': [OBJ]}, {'hair': [OBJ]}, {'garments': [OBJ]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation({'kind': 'anime_character_check', 'target': OBJ, 'parameters': bad})


class Wave4RegistrationAndProgramTests(unittest.TestCase):
    def test_all_six_kinds_deferred_documented_and_within_lean_budget(self):
        w4_kinds = tuple(anime_char_spec.ANIME_CHAR_SCHEMAS)
        self.assertEqual(w4_kinds, (
            'anime_character_base', 'anime_eye_kit', 'anime_hair_style',
            'anime_face_sdf_shader', 'anime_garment_fit', 'anime_character_check',
        ))
        for kind in w4_kinds:
            with self.subTest(kind=kind):
                self.assertIn(kind, plan_schema.DEFERRED_ACTIONS)
                self.assertIn(kind, plan_schema.CLAUDE_DEFERRED_ACTIONS)
                self.assertIn(kind, derived_geometry.GEOMETRY_KEEPS)
                self.assertIsNotNone(kind_notes.note(kind))
                detail = catalog(kind)
                self.assertIn('note', detail)

        looked = plan_schema.lookup('ACTIONS', list(w4_kinds))
        self.assertEqual([a['kind'] for a in looked['actions']], list(w4_kinds))

        lean_bytes = len(json.dumps(native_plan_schema(lean=True), separators=(',', ':')).encode())
        self.assertLessEqual(lean_bytes, LEAN_PLAN_BUDGET_BYTES)
        ref_text = codex_reference.lean_tool_reference(None, short_identifiers=True)
        for kind in w4_kinds:
            self.assertIn(kind, ref_text)

    def test_full_character_sheet_program_validates_end_to_end(self):
        program = validate_program('angelo_scene_program', {
            'mode': 'APPLY',
            'write_set': [{'handle': SCENE, 'revision': SCENE_REV}],
            'operations': [
                {'kind': 'anime_character_base', 'target': None, 'parameters': {
                    'style': 'GENSHIN_TALL', 'body_type': 'FEMALE', 'pose': 'A_POSE',
                    'name': 'HeroBase', 'alias': 'hero',
                }},
                {'kind': 'anime_eye_kit', 'target': '$hero', 'parameters': {
                    'eye_shape': 'ALMOND', 'highlight_style': 'DUAL',
                    'iris_color': [0.16, 0.42, 0.88], 'alias': 'eyes',
                }},
                {'kind': 'anime_hair_style', 'target': '$hero', 'parameters': {
                    'bangs': 'M_BANGS', 'back_style': 'MEDIUM_LAYERED', 'side_locks': 'MEDIUM',
                    'ahoge': True, 'seed': 101, 'alias': 'hair',
                }},
                {'kind': 'light_create', 'target': None, 'parameters': {
                    'name': 'KeySun', 'alias': 'sun', 'settings': {'light_type': 'SUN'},
                    'location': [2.0, -3.0, 3.0], 'look_at': [0.0, 0.0, 1.5],
                }},
                {'kind': 'anime_face_sdf_shader', 'target': '$hero', 'parameters': {
                    'light_target': '$sun', 'blush_strength': 0.35, 'sdf_resolution': 256,
                }},
                {'kind': 'anime_garment_fit', 'target': '$hero', 'parameters': {
                    'garment_preset': 'TUNIC_TOP', 'color': [0.95, 0.96, 0.98],
                    'secondary_color': [0.16, 0.24, 0.48], 'alias': 'top',
                }},
                {'kind': 'anime_garment_fit', 'target': '$hero', 'parameters': {
                    'garment_preset': 'PLEATED_SKIRT', 'color': [0.15, 0.19, 0.36],
                    'secondary_color': [0.92, 0.86, 0.72], 'alias': 'skirt',
                }},
                {'kind': 'anime_garment_fit', 'target': '$hero', 'parameters': {
                    'garment_preset': 'BOOTS', 'color': [0.12, 0.10, 0.14], 'alias': 'boots',
                }},
                {'kind': 'anime_character_check', 'target': '$hero', 'parameters': {
                    'eyes': ['$eyes'], 'hair': ['$hair'], 'garments': ['$top', '$skirt', '$boots'],
                }},
            ],
        })
        self.assertEqual(len(program['operations']), 9)
        checks = derived_checks.derive_checks(program['operations'])
        self.assertIsInstance(checks, list)


if __name__ == '__main__':
    unittest.main()
