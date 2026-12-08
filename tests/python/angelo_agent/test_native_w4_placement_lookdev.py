# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side pure-Python unit tests for Wave 4 Placement & Look-Dev native actions.

Covers:
1. ``material_pbr_preset``: 20 presets, overrides, 3-float RGB auto-promotion, bare
   face_selector shortcuts, also/shared rules, derived material checks, GEOMETRY_KEEPS.
2. ``scene_studio_setup``: SCENE_KINDS auto-binding, read-only subjects, camera_alias,
   dynamic scene property deps, exact projective framing math across off-center/scaled/
   portrait/wide-angle subjects, inverse-square softbox sizing & CAMERA_ONLY.
3. ``object_place_on_surface``: read-only surface dep, direction/self-surface validation,
   all contact_mode/up_axis enums, unkeyed_writes guards.
4. ``object_arrange``: MIRROR_GEOMETRY (copy & merge_into_target), RING, ARC, STACK
   validation, mode defaults, copy aliases/budgets, linked_edits, angle spacing.
5. Guardrails: deferred registration, LEAN_PLAN_BUDGET_BYTES unchanged, module <= 500
   lines, zero stray legacy branding strings.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import json
import math
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'scripts/addons_core'))
sys.path.insert(0, str(ROOT / 'tests/python/angelo_agent'))

from angelo_agent import (  # noqa: E402
    action_pbr_spec,
    action_placement_spec,
    action_studio_spec,
    codex_reference,
    derived_checks,
    derived_everyday,
    derived_geometry,
    kind_notes,
    plan_schema,
    program_frames,
    scene_binding,
)
from angelo_agent.action_catalog import (  # noqa: E402
    ACTION_SCHEMAS,
    affected_references,
    catalog,
    estimated_work,
    resource_dependencies,
    validate_operation,
    written_references,
)
from angelo_agent.program_spec import validate_program  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.tool_specs import native_plan_schema  # noqa: E402
from plan_budgets import LEAN_PLAN_BUDGET_BYTES  # noqa: E402

OBJ_A = 'scn:' + 'a' * 32 + ':7'
OBJ_B = 'scn:' + 'a' * 32 + ':8'
SURF = 'scn:' + 'a' * 32 + ':9'
REV_A = 'b' * 64
REV_B = 'c' * 64
REV_S = 'd' * 64
SCENE = 'scn:' + 'a' * 32 + ':1'
SCENE_REV = 'e' * 64


class MaterialPbrPresetSpecTests(unittest.TestCase):
    def test_all_20_presets_validate_and_resolve_cleanly(self):
        self.assertEqual(len(action_pbr_spec.PBR_PRESETS), 20)
        for preset in action_pbr_spec.PBR_PRESETS:
            with self.subTest(preset=preset):
                op = validate_operation({
                    'kind': 'material_pbr_preset',
                    'target': OBJ_A,
                    'parameters': {'preset': preset.lower()},
                })
                self.assertEqual(op['parameters']['preset'], preset)
                self.assertIsNone(op['parameters']['name'])
                self.assertEqual(op['parameters']['scale'], 1.0)
                self.assertEqual(op['parameters']['wear'], 0.0)
                self.assertEqual(op['parameters']['slot'], -1)
                self.assertEqual(op['parameters']['shared'], 'REFUSE')
                cfg = action_pbr_spec.resolved_preset_values(op['parameters'])
                self.assertEqual(len(cfg['color']), 4)
                self.assertEqual(len(cfg['secondary']), 4)
                self.assertEqual(cfg['transmissive'], preset in ('GLASS_CLEAR', 'GLASS_FROSTED', 'WATER'))

    def test_ergonomics_rgb_promotion_face_selector_and_also_refs(self):
        op = validate_operation({
            'kind': 'material_pbr_preset',
            'target': OBJ_A,
            'parameters': {
                'preset': 'wood',
                'name': 'WalnutFloor',
                'color': [0.35, 0.18, 0.09],
                'secondary_color': [0.15, 0.07, 0.03],
                'roughness': 0.55,
                'metallic': 0.0,
                'scale': 2.5,
                'bump_strength': 0.3,
                'wear': 0.4,
                'face_selector': 'top',
                'also': [OBJ_B],
                'shared': 'all_users',
            },
        })
        p = op['parameters']
        self.assertEqual(p['preset'], 'WOOD')
        self.assertEqual(p['color'], [0.35, 0.18, 0.09, 1.0])
        self.assertEqual(p['secondary_color'], [0.15, 0.07, 0.03, 1.0])
        self.assertEqual(p['face_selector']['preset'], 'TOP')
        self.assertEqual(p['shared'], 'ALL_USERS')
        self.assertEqual(affected_references(op), (OBJ_A, OBJ_B))
        self.assertEqual(written_references(op), (OBJ_A, OBJ_B))
        deps = resource_dependencies(op)
        self.assertEqual(deps['creates'], ['material'])
        self.assertTrue(deps['private_mesh'])

        # Derived material_assignment check emitted for both target and also when named
        checks = derived_checks.derive_checks([op])
        mat_checks = [c for c in checks if c['kind'] == 'material_assignment']
        self.assertEqual({c['target'] for c in mat_checks}, {OBJ_A, OBJ_B})
        self.assertTrue(all(c['material'] == 'WalnutFloor' for c in mat_checks))

        # Unnamed preset derives no name-bound check
        unnamed = validate_operation({'kind': 'material_pbr_preset', 'target': OBJ_A, 'parameters': {'preset': 'CHROME'}})
        self.assertEqual([c for c in derived_checks.derive_checks([unnamed]) if c['kind'] == 'material_assignment'], [])

    def test_also_cannot_repeat_target_and_geometry_keeps_registered(self):
        with self.assertRaises(ValueError):
            validate_operation({
                'kind': 'material_pbr_preset', 'target': OBJ_A,
                'parameters': {'preset': 'GOLD', 'also': [OBJ_A]},
            })
        self.assertIn('material_pbr_preset', derived_geometry.GEOMETRY_KEEPS)
        self.assertIn('material_pbr_preset', derived_checks.TRANSFORM_KEEPS)
        self.assertIn('material_pbr_preset', derived_checks.DIMENSIONS_KEEPS)
        self.assertNotIn('material_pbr_preset', derived_checks.NODE_GRAPH_KEEPS)


class SceneStudioSetupSpecTests(unittest.TestCase):
    def test_scene_binding_read_only_subjects_and_camera_alias(self):
        self.assertIn('scene_studio_setup', scene_binding.SCENE_KINDS)
        table = SimpleNamespace(scene_handle=SCENE)
        filled = scene_binding.implicit_targets({
            'mode': 'APPLY',
            'operations': [{
                'kind': 'scene_studio_setup',
                'parameters': {
                    'subjects': [OBJ_A, OBJ_B],
                    'preset': 'dark_showcase',
                    'backdrop': 'cyclorama',
                    'backdrop_color': [0.08, 0.08, 0.1],
                    'color_management': 'agx_punchy',
                    'turntable_frames': 72,
                    'camera_alias': 'hero_cam',
                },
            }],
        }, table)
        self.assertEqual(filled['operations'][0]['target'], SCENE)

        op = validate_operation(filled['operations'][0])
        self.assertEqual(op['parameters']['preset'], 'DARK_SHOWCASE')
        self.assertEqual(op['parameters']['backdrop_color'], [0.08, 0.08, 0.1, 1.0])
        self.assertEqual(op['parameters']['color_management'], 'AGX_PUNCHY')
        self.assertEqual(affected_references(op), (SCENE, OBJ_A, OBJ_B))
        self.assertEqual(written_references(op), (SCENE,))
        deps = resource_dependencies(op)
        self.assertEqual(deps['mutates'], ['scene'])
        self.assertIn('camera', deps['properties'])
        self.assertIn('frame_end', deps['properties'])
        self.assertIn('view_settings.view_transform', deps['properties'])
        self.assertIn('view_settings.look', deps['properties'])

        # Full program validation: subjects in read_set ONLY, downstream op uses $hero_cam!
        prog = validate_program('angelo_scene_program', {
            'mode': 'APPLY',
            'read_set': [{'handle': OBJ_A, 'revision': REV_A}, {'handle': OBJ_B, 'revision': REV_B}],
            'write_set': [{'handle': SCENE, 'revision': SCENE_REV}],
            'operations': [
                op,
                {'kind': 'camera_configure', 'target': '$hero_cam', 'parameters': {'settings': {'lens': 85.0}}},
            ],
        })
        self.assertEqual(len(prog['operations']), 2)

        # Keep-only camera_only without active/turntable/cm touches zero scene properties
        op_min = validate_operation({
            'kind': 'scene_studio_setup', 'target': SCENE,
            'parameters': {
                'subjects': [OBJ_A], 'preset': 'CAMERA_ONLY',
                'make_active_camera': False, 'color_management': 'KEEP',
            },
        })
        self.assertEqual(resource_dependencies(op_min)['properties'], [])

    def test_exact_projective_framing_math_across_scales_aspects_and_lenses(self):
        cases = [
            ('off_center_16_9', [3.0, -4.0, 1.0], [5.0, -2.0, 4.0], 50.0, 35.0, 22.0, 0.72, 1920, 1080),
            ('tiny_watch', [-0.02, -0.02, 0.0], [0.02, 0.02, 0.015], 85.0, 40.0, 25.0, 0.75, 1080, 1080),
            ('giant_bus', [-6.0, -1.5, 0.0], [6.0, 1.5, 3.2], 35.0, -35.0, 18.0, 0.70, 1920, 1080),
            ('portrait_9_16', [-0.5, -0.5, 0.0], [0.5, 0.5, 2.0], 50.0, 25.0, 15.0, 0.72, 1080, 1920),
            ('extreme_wide_no_clip', [-1.0, -1.0, -1.0], [1.0, 1.0, 1.0], 12.0, 45.0, 30.0, 0.95, 1920, 1080),
        ]
        for label, bmin, bmax, lens, az, el, fill, rx, ry in cases:
            with self.subTest(label=label):
                f = action_studio_spec.compute_studio_framing(bmin, bmax, lens, az, el, fill, rx, ry)
                self.assertLessEqual(f['max_ndc'], 0.985)
                if label != 'extreme_wide_no_clip':
                    self.assertAlmostEqual(f['projected_fill'], fill, delta=1e-3)
                else:
                    self.assertLessEqual(f['projected_fill'], fill + 1e-3)
                self.assertGreater(f['distance'], 0.0)
                self.assertGreater(f['clip_end'], f['distance'] + f['radius'])
                self.assertLess(f['clip_start'], f['distance'])

        # Softbox inverse-square scaling: 2x distance -> 4x energy; CAMERA_ONLY -> 0 lights
        sb1 = action_studio_spec.compute_softbox_specs([0, 0, 0], 1.0, 4.0, 35.0, 'PRODUCT_STUDIO', 'S')
        sb2 = action_studio_spec.compute_softbox_specs([0, 0, 0], 2.0, 8.0, 35.0, 'PRODUCT_STUDIO', 'S')
        self.assertEqual(len(sb1), 3)
        self.assertAlmostEqual(sb2[0]['energy'] / sb1[0]['energy'], 4.0, places=4)
        self.assertAlmostEqual(sb2[0]['size'] / sb1[0]['size'], 2.0, places=4)
        self.assertEqual(action_studio_spec.compute_softbox_specs([0, 0, 0], 1.0, 4.0, 35.0, 'CAMERA_ONLY', 'S'), [])


class PlacementAndArrangeSpecTests(unittest.TestCase):
    def test_object_place_on_surface_validation_read_only_surface_and_frames(self):
        op = validate_operation({
            'kind': 'object_place_on_surface',
            'target': OBJ_A,
            'parameters': {
                'surface': SURF,
                'direction': [0, 0, -1],
                'contact_mode': 'min_footprint',
                'align_normal': True,
                'normal_blend': 0.8,
                'up_axis': '-y',
                'offset': 0.02,
                'ray_start_offset': 1.5,
            },
        })
        self.assertEqual(op['parameters']['contact_mode'], 'MIN_FOOTPRINT')
        self.assertEqual(op['parameters']['up_axis'], '-Y')
        self.assertEqual(affected_references(op), (OBJ_A, SURF))
        self.assertEqual(written_references(op), (OBJ_A,))
        self.assertEqual(resource_dependencies(op)['mutates'], ['object', 'transforms'])
        self.assertFalse(resource_dependencies(op)['private_mesh'])

        # Program with surface in read_set ONLY succeeds
        validate_program('angelo_scene_program', {
            'mode': 'APPLY',
            'read_set': [{'handle': SURF, 'revision': REV_S}],
            'write_set': [{'handle': OBJ_A, 'revision': REV_A}],
            'operations': [op],
        })

        # Unkeyed writes include rotation when align_normal=True, location-only when False
        uw_rot = program_frames.unkeyed_writes(op)
        self.assertIn((OBJ_A, 'location'), uw_rot)
        self.assertIn((OBJ_A, 'rotation_euler'), uw_rot)
        op_no_rot = validate_operation({'kind': 'object_place_on_surface', 'target': OBJ_A, 'parameters': {'surface': SURF}})
        self.assertEqual(program_frames.unkeyed_writes(op_no_rot), [(OBJ_A, 'location')])

        # Invalid self-surface and zero direction refused
        with self.assertRaises(ValueError):
            validate_operation({'kind': 'object_place_on_surface', 'target': OBJ_A, 'parameters': {'surface': OBJ_A}})
        with self.assertRaises(ValueError):
            validate_operation({'kind': 'object_place_on_surface', 'target': OBJ_A,
                                'parameters': {'surface': SURF, 'direction': [0, 0, 0]}})

    def test_object_arrange_modes_defaults_aliases_and_linked_guards(self):
        # MIRROR_GEOMETRY defaults: linked=False, axis='X', read-only sources unless merge_into_target=True
        m_copy = validate_operation({'kind': 'object_arrange', 'parameters': {
            'sources': [OBJ_A], 'mode': 'mirror_geometry', 'pivot_object': OBJ_B,
        }})
        self.assertIsNone(m_copy['target'])
        self.assertEqual(m_copy['parameters']['linked'], False)
        self.assertEqual(m_copy['parameters']['axis'], 'X')
        self.assertEqual(affected_references(m_copy), (OBJ_A, OBJ_B))
        self.assertEqual(written_references(m_copy), ())

        # MIRROR_GEOMETRY with linked=True refused
        with self.assertRaises(ValueError):
            validate_operation({'kind': 'object_arrange', 'parameters': {
                'sources': [OBJ_A], 'mode': 'MIRROR_GEOMETRY', 'linked': True,
            }})

        # MIRROR_GEOMETRY merge_into_target=True writes sources' mesh, creates 0 copies
        m_merge = validate_operation({'kind': 'object_arrange', 'parameters': {
            'sources': [OBJ_A], 'mode': 'MIRROR_GEOMETRY', 'merge_into_target': True,
        }})
        self.assertEqual(written_references(m_merge), (OBJ_A,))
        deps_m = resource_dependencies(m_merge)
        self.assertEqual(deps_m['mutates'], ['object', 'mesh'])
        self.assertEqual(deps_m['creates'], [])
        self.assertEqual(estimated_work(m_merge, {'vertices': 10, 'edges': 12, 'faces': 6})['vertices'], 20)

        # RING / ARC / STACK defaults & angles
        ring = validate_operation({'kind': 'object_arrange', 'parameters': {
            'sources': [OBJ_A], 'mode': 'ring', 'count': 6, 'radius': 2.0, 'orient': 'outward',
        }})
        self.assertEqual(ring['parameters']['linked'], True)
        self.assertEqual(ring['parameters']['axis'], 'Z')
        self.assertEqual(ring['parameters']['sweep_angle_deg'], 360.0)
        self.assertEqual(written_references(ring), (OBJ_A,))
        self.assertEqual(action_placement_spec.arrange_angles_deg('RING', 4, 0.0, 360.0), [0.0, 90.0, 180.0, 270.0])
        self.assertEqual(action_placement_spec.arrange_angles_deg('ARC', 5, 0.0, 180.0), [0.0, 45.0, 90.0, 135.0, 180.0])

        stack = validate_operation({'kind': 'object_arrange', 'parameters': {
            'sources': [OBJ_A], 'mode': 'stack', 'count': 4, 'gap': 0.1, 'align': 'center',
        }})
        self.assertEqual(written_references(stack), ())

        # Copy aliases registered in validate_program & linked_edits blocks later mesh edit on linked copy
        prog = validate_program('angelo_scene_program', {
            'mode': 'APPLY',
            'operations': [
                {'kind': 'create_primitive', 'parameters': {'primitive': 'CUBE', 'alias': 'post', 'name': 'Post'}},
                {'kind': 'object_arrange', 'parameters': {'sources': ['$post'], 'mode': 'STACK', 'count': 3, 'gap': 0.1}},
                {'kind': 'transform', 'target': '$post_2', 'parameters': {'location': [1, 0, 0]}},
            ],
        })
        self.assertEqual(len(prog['operations']), 3)

        with self.assertRaises(RefusalError):
            validate_program('angelo_scene_program', {
                'mode': 'APPLY',
                'operations': [
                    {'kind': 'create_primitive', 'parameters': {'primitive': 'CUBE', 'alias': 'post', 'name': 'Post'}},
                    {'kind': 'object_arrange', 'parameters': {'sources': ['$post'], 'mode': 'STACK', 'count': 3}},
                    {'kind': 'mesh_extrude', 'target': '$post_2',
                     'parameters': {'face_selector': 'top', 'translation': [0, 0, 1]}},
                ],
            })

        # Displaced derived checks dropped when RING moves source
        c_op = validate_operation({'kind': 'create_primitive', 'parameters': {'primitive': 'CUBE', 'alias': 'p', 'location': [0, 0, 0]}})
        r_op = validate_operation({'kind': 'object_arrange', 'parameters': {'sources': ['$p'], 'mode': 'RING', 'count': 4, 'radius': 2.0}})
        d_checks = derived_checks.derive_checks([c_op, r_op])
        self.assertFalse(any(c['kind'] == 'transform' and c['target'] == '$p' for c in d_checks))


class GuardrailsAndBudgetsTests(unittest.TestCase):
    def test_deferred_registration_notes_budgets_line_limits_and_clean_naming(self):
        new_kinds = ('material_pbr_preset', 'scene_studio_setup', 'object_place_on_surface', 'object_arrange')
        ref = codex_reference.program_reference()
        for kind in new_kinds:
            with self.subTest(kind=kind):
                self.assertIn(kind, ACTION_SCHEMAS)
                self.assertIn(kind, plan_schema.DEFERRED_ACTIONS)
                self.assertIn(kind, plan_schema.CLAUDE_DEFERRED_ACTIONS)
                self.assertIn(kind, ref)
                self.assertTrue(kind_notes.note(kind))
                self.assertIn('note', catalog(kind))

        lean_bytes = len(json.dumps(native_plan_schema(lean=True), separators=(',', ':'), ensure_ascii=False).encode())
        self.assertLessEqual(lean_bytes, LEAN_PLAN_BUDGET_BYTES)
        self.assertEqual(LEAN_PLAN_BUDGET_BYTES, 2800)

        addon = ROOT / 'scripts/addons_core/angelo_agent'
        new_files = (
            'action_pbr_spec.py', 'action_pbr_ops.py',
            'action_studio_spec.py', 'action_studio_ops.py',
            'action_placement_spec.py', 'action_placement_ops.py',
            'action_mesh_winding.py', 'action_parametric_checks.py', 'action_mesh_loops.py',
        )
        for fname in new_files:
            text = (addon / fname).read_text(encoding='utf-8')
            self.assertLessEqual(len(text.splitlines()), 500, fname)
            self.assertNotIn('for' + 'ma', text.lower(), fname)


class AuditC04RegressionTests(unittest.TestCase):
    def test_studio_utf8_limits_dynamic_creates_stale_property_checks_and_small_scale_framing(self):
        # UTF-8 63-byte camera_name limit enforced; prefix byte limit derives dynamically from generated suffixes!
        with self.assertRaises(ValueError):
            validate_operation({'kind': 'scene_studio_setup', 'target': SCENE, 'parameters': {
                'subjects': [OBJ_A], 'camera_name': 'あ' * 22,  # 66 UTF-8 bytes
            }})
        # 17-char Japanese prefix (51 UTF-8 bytes) fits CAMERA_ONLY (prefix unused!) and no-turntable rig (51+12=63).
        op_jp_cam = validate_operation({'kind': 'scene_studio_setup', 'target': SCENE, 'parameters': {
            'subjects': [OBJ_A], 'preset': 'CAMERA_ONLY', 'prefix': 'あ' * 17,
        }})
        self.assertEqual(op_jp_cam['parameters']['prefix'], 'あ' * 17)
        op_jp_rig = validate_operation({'kind': 'scene_studio_setup', 'target': SCENE, 'parameters': {
            'subjects': [OBJ_A], 'preset': 'PRODUCT_STUDIO', 'prefix': 'あ' * 17,
        }})
        self.assertEqual(op_jp_rig['parameters']['prefix'], 'あ' * 17)
        # Same 51-byte prefix with turntable (_TurntablePivot = 15 bytes -> 66 > 63) or 54-byte full rig (54+12=66) fails!
        with self.assertRaises(ValueError):
            validate_operation({'kind': 'scene_studio_setup', 'target': SCENE, 'parameters': {
                'subjects': [OBJ_A], 'preset': 'CAMERA_ONLY', 'turntable_frames': 24, 'prefix': 'あ' * 17,
            }})
        with self.assertRaises(ValueError):
            validate_operation({'kind': 'scene_studio_setup', 'target': SCENE, 'parameters': {
                'subjects': [OBJ_A], 'preset': 'PRODUCT_STUDIO', 'prefix': 'あ' * 18,  # 54 + 12 = 66 > 63
            }})

        # Dynamic creates & properties: CAMERA_ONLY vs full rig + turntable (includes frame_step!)
        op_cam = validate_operation({'kind': 'scene_studio_setup', 'target': SCENE, 'parameters': {
            'subjects': [OBJ_A], 'preset': 'CAMERA_ONLY',
        }})
        self.assertEqual(resource_dependencies(op_cam)['creates'], ['object', 'camera'])
        self.assertNotIn('frame_step', resource_dependencies(op_cam)['properties'])

        op_full = validate_operation({'kind': 'scene_studio_setup', 'target': SCENE, 'parameters': {
            'subjects': [OBJ_A], 'preset': 'PRODUCT_STUDIO', 'backdrop': 'CYCLORAMA',
            'include_lights': True, 'turntable_frames': 72,
        }})
        self.assertEqual(
            set(resource_dependencies(op_full)['creates']),
            {'object', 'camera', 'light', 'mesh', 'material', 'action_if_absent'},
        )
        self.assertTrue({'frame_end', 'frame_step'} <= set(resource_dependencies(op_full)['properties']))

        # Stale scene property checks (frame_end, frame_step) dropped when turntable overwrites them, kept when unrelated
        prop_end = validate_operation({'kind': 'property_set', 'target': SCENE, 'parameters': {
            'values': {'frame_end': 250, 'frame_step': 2},
        }})
        prop_res = validate_operation({'kind': 'property_set', 'target': SCENE, 'parameters': {
            'values': {'render.resolution_x': 1920},
        }})
        studio_tt = validate_operation({'kind': 'scene_studio_setup', 'target': SCENE, 'parameters': {
            'subjects': [OBJ_A], 'turntable_frames': 72, 'color_management': 'KEEP',
        }})
        checks_dropped = derived_checks.derive_checks([prop_end, studio_tt])
        self.assertFalse(any(c['kind'] == 'property' and ('frame_end' in c['values'] or 'frame_step' in c['values'])
                             for c in checks_dropped))
        checks_kept = derived_checks.derive_checks([prop_res, studio_tt])
        self.assertTrue(any(c['kind'] == 'property' and c['values'].get('render.resolution_x') == 1920
                            for c in checks_kept))

        # Small-scale 0.001 & miniature 0.0001 cubes achieve exact 0.72 fill (previously 0.12346!)
        for half_ext in (0.0005, 0.00005):
            f_tiny = action_studio_spec.compute_studio_framing(
                [-half_ext, -half_ext, -half_ext], [half_ext, half_ext, half_ext],
                lens=50.0, azimuth_deg=0.0, elevation_deg=0.0, fill_ratio=0.72,
            )
            self.assertAlmostEqual(f_tiny['projected_fill'], 0.72, delta=1e-3)
            self.assertLess(f_tiny['clip_start'], f_tiny['distance'] - half_ext)

        # Elongated 6 x 0.1 x 0.1 subject with turntable=True stays uncropped at every azimuth (including off-axis)!
        f_still = action_studio_spec.compute_studio_framing(
            [-0.05, -3.0, -0.05], [0.05, 3.0, 0.05],
            lens=50.0, azimuth_deg=0.0, elevation_deg=0.0, fill_ratio=0.72, turntable=False,
        )
        for az0 in (0.0, 17.0):
            f_tt = action_studio_spec.compute_studio_framing(
                [-0.05, -3.0, -0.05], [0.05, 3.0, 0.05],
                lens=50.0, azimuth_deg=az0, elevation_deg=0.0, fill_ratio=0.72, turntable=True,
            )
            self.assertGreater(f_tt['distance'], f_still['distance'] * 2.0)
            self.assertLessEqual(f_tt['max_ndc'], 0.985)
            self.assertAlmostEqual(f_tt['projected_fill'], 0.72, delta=1e-2)

    def test_placement_default_contact_arrange_geometry_and_shared_aliases(self):
        from angelo_agent import batch_spec

        # Release default contact_mode is MIN_FOOTPRINT
        op_place = validate_operation({'kind': 'object_place_on_surface', 'target': OBJ_A, 'parameters': {
            'surface': SURF,
        }})
        self.assertEqual(op_place['parameters']['contact_mode'], 'MIN_FOOTPRINT')

        # MIRROR_GEOMETRY merge_into_target=True tracked as unverified geometry edit in derived_geometry
        op_merge = validate_operation({'kind': 'object_arrange', 'parameters': {
            'sources': [OBJ_A, OBJ_B], 'mode': 'MIRROR_GEOMETRY', 'merge_into_target': True,
        }})
        self.assertEqual(derived_geometry.geometry_references(op_merge), [OBJ_A, OBJ_B])
        rows = derived_geometry.unchecked_geometry([op_merge], [])
        self.assertEqual({r['root']['target'] for r in rows}, {OBJ_A, OBJ_B})

        # batch after copying object_arrange gets ordinal 2 in batch_spec.checks (matches runtime $copy2_0_2!)
        op_arr = validate_operation({'kind': 'object_arrange', 'parameters': {
            'sources': [OBJ_A], 'mode': 'STACK', 'count': 3,
        }})
        op_bat = validate_operation({'kind': 'batch', 'parameters': {
            'sources': [OBJ_B], 'array': [{'step': [1, 0, 0], 'count': 3}],
        }})
        bat_checks = batch_spec.checks([op_arr, op_bat], 1, set(ACTION_SCHEMAS))
        self.assertEqual(bat_checks[0][0]['alias'], '$copy2_0')

        # Shared operation_created_aliases enumerates object_arrange copies AND scene_studio_setup camera_alias!
        prog = validate_program('angelo_scene_program', {
            'mode': 'APPLY',
            'read_set': [{'handle': OBJ_A, 'revision': REV_A}],
            'write_set': [{'handle': SCENE, 'revision': SCENE_REV}],
            'operations': [
                {'kind': 'create_primitive', 'parameters': {'primitive': 'CUBE', 'alias': 'leg'}},
                {'kind': 'object_arrange', 'parameters': {'sources': ['$leg'], 'mode': 'STACK', 'count': 3}},
                {'kind': 'scene_studio_setup', 'target': SCENE, 'parameters': {
                    'subjects': [OBJ_A], 'camera_alias': 'hero_cam',
                }},
                {'kind': 'transform', 'target': '$leg_3', 'parameters': {'location': [0, 0, 5]}},
                {'kind': 'transform', 'target': '$hero_cam', 'parameters': {'location': [0, -5, 2]}},
            ],
        })
        state, collected = {}, set()
        for op in prog['operations']:
            for a in batch_spec.operation_created_aliases(op, state):
                collected.add(a if a.startswith('$') else '$' + a)
        self.assertTrue({'$leg', '$leg_2', '$leg_3', '$hero_cam'} <= collected)

    def test_material_display_evaluates_ao_and_geometry_pointiness_without_unknown_degradation(self):
        from angelo_agent import material_display

        class _Sock:
            def __init__(self, name, value=None, link=None, identifier=None, stype='VALUE'):
                self.name = name
                self.identifier = identifier or name
                self.type = stype
                self.default_value = value
                self.is_linked = link is not None
                self.links = [link] if link is not None else []

        class _SockList(list):
            def get(self, name, default=None):
                for s in self:
                    if s.identifier == name or s.name == name:
                        return s
                return default

            def __getitem__(self, key):
                if isinstance(key, str):
                    found = self.get(key)
                    if found is None:
                        raise KeyError(key)
                    return found
                return super().__getitem__(key)

        node_seq = [0]

        class _Node:
            def __init__(self, ntype, inputs=(), **attrs):
                node_seq[0] += 1
                self.type = ntype
                self.name = attrs.pop("name", f"{ntype}.{node_seq[0]:03d}")
                self.inputs = _SockList(inputs)
                self.outputs = _SockList()
                for k, v in attrs.items():
                    setattr(self, k, v)

        class _Link:
            def __init__(self, node, name, identifier=None, stype='VALUE'):
                self.from_node = node
                self.from_socket = SimpleNamespace(name=name, identifier=identifier or name, type=stype)
                self.is_valid = True

        # Build a release wear mix chain covering crevice AO and Geometry Pointiness
        # so Solid-view material_display_sync preserves base color and roughness instead of degrading to unknown.
        def _eval_wear(wear_val):
            ao = _Node('AMBIENT_OCCLUSION', [_Sock('Color', (1, 1, 1, 1), stype='RGBA')])
            inv_ao = _Node('MATH', [
                _Sock('Value', 1.0),
                _Sock('Value', 0.0, _Link(ao, 'AO', 'AO', 'VALUE')),
            ], operation='SUBTRACT', use_clamp=True)
            geom = _Node('NEW_GEOMETRY')
            edge = _Node('MAP_RANGE', [
                _Sock('Value', 0.5, _Link(geom, 'Pointiness', 'Pointiness', 'VALUE')),
                _Sock('From Min', 0.50), _Sock('From Max', 0.62),
                _Sock('To Min', 0.0), _Sock('To Max', 1.0),
            ], data_type='FLOAT', clamp=True)
            geom_mask = _Node('MATH', [
                _Sock('Value', 0.0, _Link(inv_ao, 'Value', 'Value', 'VALUE')),
                _Sock('Value', 0.0, _Link(edge, 'Result', 'Result', 'VALUE')),
            ], operation='MAXIMUM', use_clamp=True)
            scale_w = _Node('MATH', [
                _Sock('Value', 0.0, _Link(geom_mask, 'Value', 'Value', 'VALUE')),
                _Sock('Value', wear_val),
            ], operation='MULTIPLY', use_clamp=True)
            mix_col = _Node('MIX', [
                _Sock('Factor', 0.0, _Link(scale_w, 'Value', 'Value', 'VALUE'), identifier='Factor_Float'),
                _Sock('A', (0.95, 0.98, 1.0, 1.0), identifier='A_Color', stype='RGBA'),
                _Sock('B', (0.10, 0.10, 0.10, 1.0), identifier='B_Color', stype='RGBA'),
            ], data_type='RGBA', blend_type='MIX', clamp_factor=True)
            mix_rough = _Node('MATH', [
                _Sock('Value', 0.0, _Link(scale_w, 'Value', 'Value', 'VALUE')),
                _Sock('Value', 0.4),
                _Sock('Value', 0.02),
            ], operation='MULTIPLY_ADD', use_clamp=True)
            bsdf = _Node('BSDF_PRINCIPLED', [
                _Sock('Base Color', (1, 1, 1, 1), _Link(mix_col, 'Result', 'Result_Color', 'RGBA'), stype='RGBA'),
                _Sock('Metallic', 0.0),
                _Sock('Roughness', 0.5, _Link(mix_rough, 'Value', 'Value', 'VALUE')),
                _Sock('Alpha', 1.0),
            ])
            out = _Node('OUTPUT_MATERIAL', [
                _Sock('Surface', None, _Link(bsdf, 'BSDF', 'BSDF', 'SHADER'), stype='SHADER'),
            ], is_active_output=True, target='ALL')
            tree = SimpleNamespace(nodes=[ao, inv_ao, geom, edge, geom_mask, scale_w, mix_col, mix_rough, bsdf, out])
            return material_display.derive(tree)

        d_tiny = _eval_wear(1e-5)
        d_high = _eval_wear(0.5)
        self.assertIsNotNone(d_tiny['color'])
        self.assertIsNotNone(d_high['color'])
        # Tiny wear preserves base color and roughness (not degraded to 0.5 / None!)
        self.assertAlmostEqual(d_tiny['color'][0], 0.95, delta=1e-3)
        self.assertIsNotNone(d_tiny['roughness'])
        self.assertAlmostEqual(d_tiny['roughness'], 0.02, delta=1e-3)
        # Substantial wear visibly shifts color and roughness
        self.assertLess(d_high['color'][0], d_tiny['color'][0] - 0.05)
        self.assertGreater(d_high['roughness'], d_tiny['roughness'] + 0.03)

        # r6 limit notes: dense-shell cavity winding limits are documented.
        from angelo_agent.action_mesh_hygiene_spec import HYGIENE_NOTES
        self.assertIn('many cavities', HYGIENE_NOTES['mesh_cleanup'])
        self.assertIn('many cavities', HYGIENE_NOTES['mesh_bridge_fill'])


if __name__ == '__main__':
    unittest.main()
