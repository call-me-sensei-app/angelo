# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Angelo v2.7.0 tracks: Multi-Physics, Fracture, Neural, Groom, Creature, Terrain, Crowd, Sculpt, Textures, Math AST & CAD (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_keep_clear, card_kit as kit, ui_text  # noqa: E402
from angelo_agent.action_catalog import estimated_work, validate_operation  # noqa: E402
from angelo_agent.action_v260_registry import V260_SCHEMAS, V260_SCENE_KINDS  # noqa: E402
from angelo_agent.v27_char_card import Snapshot as CharSnap, V27CharCard  # noqa: E402
from angelo_agent.v27_physics_card import Snapshot as PhysSnap, V27PhysicsCard  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402

MESH = "obj:" + "1" * 32 + ":0"
ARM = "obj:" + "2" * 32 + ":0"
SCENE = "scn:" + "3" * 32 + ":0"


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class FakePhysSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return PhysSnap(mesh_name="WallSlab", selected_count=2, keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, material, _host=None, params=None):
        self.calls.append((action, material))
        self.last_params = params
        return (True, "success", "Done", "")


class FakeCharSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return CharSnap(mesh_name="WolfMesh", keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, creature_type, _host=None, params=None):
        self.calls.append((action, creature_type))
        self.last_params = params
        return (True, "success", "Done", "")


class V27HostTests(unittest.TestCase):
    def test_v27_physics_and_char_schemas(self):
        op_mp = validate_operation({
            "kind": "multiphysics_coupled_sim", "target": SCENE,
            "parameters": {"cloth_objects": [MESH], "material_preset": "SILK_CHIFFON", "frames": 10, "enable_tearing": True},
        })
        self.assertTrue(op_mp["parameters"]["enable_tearing"])
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "multiphysics_coupled_sim", "target": SCENE,
                "parameters": {"frames": 8, "airflow": {"enabled": False}},
            })

        validate_operation({
            "kind": "material_fracture_sim", "target": MESH,
            "parameters": {"material_type": "WOOD_SPLINTERS", "shard_count": 10, "impact_impulse_ns": 200.0},
        })
        validate_operation({
            "kind": "neural_deformer_ops", "target": MESH,
            "parameters": {"operation": "TRAIN_FROM_SIM", "armature": ARM, "pose_samples": 12},
        })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "neural_deformer_ops", "target": MESH,
                "parameters": {"operation": "EXPORT_WEIGHTS"},
            })
        validate_operation({
            "kind": "groom_stack_ops", "target": MESH,
            "parameters": {"groom_type": "PROCEDURAL_FEATHERS", "strand_count": 24, "segments_per_strand": 8},
        })
        validate_operation({
            "kind": "mesh_to_hair_groom", "target": MESH,
            "parameters": {"output_mode": "CURVES", "chroma_key_mode": "AUTO", "strand_count": 128},
        })
        validate_operation({
            "kind": "creature_rig_locomotion", "target": SCENE,
            "parameters": {"creature_type": "ARACHNID", "leg_count": 8, "terrain_object": MESH},
        })

    def test_v27_world_sculpt_math_and_cad_schemas(self):
        validate_operation({
            "kind": "terrain_erosion_sim", "target": MESH,
            "parameters": {"grid_size": 32, "hydraulic_steps": 16, "thermal_steps": 8},
        })
        validate_operation({
            "kind": "crowd_navmesh_sim", "target": SCENE,
            "parameters": {"terrain_object": MESH, "agent_count": 8, "frames": 20},
        })
        validate_operation({
            "kind": "sculpt_layer_ops", "target": MESH,
            "parameters": {"operation": "STAMP_BRUSH", "layer_name": "Pores", "strength": 0.8},
        })
        validate_operation({
            "kind": "proc_texture_graph", "target": MESH,
            "parameters": {"pattern": "BRICK_MORTAR", "resolution": 128},
        })
        validate_operation({
            "kind": "geonodes_math_expr", "target": MESH,
            "parameters": {"expression": "sin(x * 2.0) + cos(y)", "output_target": "OFFSET_Z"},
        })
        validate_operation({
            "kind": "attribute_visualizer", "target": MESH,
            "parameters": {"attribute_name": "flow_mask", "mode": "HEATMAP_COLOR", "palette": "TURBO"},
        })
        validate_operation({
            "kind": "cad_import_ops", "target": SCENE,
            "parameters": {"format": "STEP", "cad_text": "ISO-10303-21; DATA; ENDSEC;", "unit_scale_m": 0.001},
        })
        validate_operation({
            "kind": "cad_import_ops", "target": SCENE,
            "parameters": {"format": "AUTO", "filepath": "/tmp/bracket.stp", "unit_scale_m": 0.001},
        })
        with self.assertRaises(ValueError):
            validate_operation({"kind": "cad_import_ops", "target": SCENE, "parameters": {"format": "STEP"}})

    def test_v27_cards_layout_ltr_rtl_and_actions(self):
        for card_cls, src_cls, choice_act, choice_val, run_act in (
            (V27PhysicsCard, FakePhysSource, "material", "WOOD_SPLINTERS", "fracture"),
            (V27CharCard, FakeCharSource, "creature_type", "HEXAPOD", "creature_rig"),
        ):
            src = src_cls()
            card = card_cls(src)
            host = FakeHost()
            for rtl in (False, True):
                with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                    plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                    self.assertGreater(plan.card[2], 200)
                    self.assertLessEqual(plan.card[2], 535)
            card.act(choice_act, choice_val, host)
            card.act(run_act, None, host)
            self.assertEqual(src.calls[0], (run_act, choice_val))
            card.act("done", None, host)
            self.assertEqual(host.closed, "done")

    def test_estimated_work_succeeds_for_all_v260_to_v300_kinds(self):
        from angelo_agent.action_v260_registry import v260_work_counts
        self.assertGreaterEqual(len(V260_SCHEMAS), 68)
        for kind in sorted(V260_SCHEMAS):
            counts = v260_work_counts(kind, {}, (64, 128, 64))
            with self.subTest(kind=kind):
                self.assertIsInstance(counts, tuple)
                self.assertEqual(len(counts), 3)
                self.assertTrue(all(isinstance(x, int) and x >= 0 for x in counts))
        samples = (
            {"kind": "blockout_video_render", "target": SCENE, "parameters": {"preset": "VIDEO_GEN_4PASS"}},
            {"kind": "pbr_paint_layer", "target": MESH, "parameters": {"operation": "INIT_STACK"}},
            {"kind": "openpbr_material", "target": MESH, "parameters": {"operation": "INSPECT"}},
            {"kind": "mograph_cloner_effector", "target": MESH, "parameters": {"mode": "GRID", "count_x": 3, "count_y": 3}},
            {"kind": "live_primitive_update", "target": MESH, "parameters": {"primitive_type": "GEAR"}},
            {"kind": "skin_voxel_bind", "target": MESH, "parameters": {"armature": ARM}},
            {"kind": "material_fracture_sim", "target": MESH, "parameters": {"material_type": "WOOD_SPLINTERS", "shard_count": 12}},
            {"kind": "terrain_erosion_sim", "target": MESH, "parameters": {"grid_size": 32}},
            {"kind": "fluid_smoke_fire_sim", "target": SCENE, "parameters": {"sim_mode": "SMOKE", "grid_res": 16}},
            {"kind": "fluid_liquid_sim", "target": SCENE, "parameters": {"particle_count": 128}},
            {"kind": "usd_stage_edit", "target": SCENE, "parameters": {"operation": "INSPECT_STAGE", "stage_path": "/tmp/a.usda"}},
            {"kind": "deep_exr_exchange", "target": SCENE, "parameters": {"operation": "EXPORT_DEEP_AND_COMP", "output_dir": "/tmp/d"}},
        )
        for op in samples:
            res = estimated_work(op, {"vertices": 64, "edges": 128, "faces": 64})
            with self.subTest(sample=op["kind"]):
                self.assertGreaterEqual(res["evaluated_vertices"], 64)


if __name__ == "__main__":
    unittest.main()
