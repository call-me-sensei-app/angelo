# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Angelo v3.0.0 tracks: Smoke/Fire, PBF Liquid, Field Particles, OpenUSD, Batch Flows, Engine Assets, Flesh, Time Editor, Heavy Proxy & Deep EXR (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_keep_clear, card_kit as kit, ui_text  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.v30_fluids_card import Snapshot as FluidSnap, V30FluidsCard  # noqa: E402
from angelo_agent.v30_pipeline_card import Snapshot as PipeSnap, V30PipelineCard  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402

MESH = "obj:" + "4" * 32 + ":0"
ARM = "obj:" + "5" * 32 + ":0"
SCENE = "scn:" + "6" * 32 + ":0"


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class FakeFluidSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return FluidSnap(mesh_name="EmitterBox", keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, preset, _host=None, params=None):
        self.calls.append((action, preset))
        self.last_params = params
        return (True, "success", "Done", "")


class FakePipeSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return PipeSnap(mesh_name="HeroAsset", scene_meshes=12, keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, engine, _host=None, params=None):
        self.calls.append((action, engine))
        self.last_params = params
        return (True, "success", "Done", "")


class V30HostTests(unittest.TestCase):
    def test_v30_fluids_and_pipeline_schemas(self):
        validate_operation({
            "kind": "fluid_smoke_fire_sim", "target": SCENE,
            "parameters": {"sim_mode": "FIRE_EXPLOSION", "grid_res": 16, "frames": 10},
        })
        validate_operation({
            "kind": "fluid_liquid_sim", "target": SCENE,
            "parameters": {"particle_count": 120, "frames": 12, "collider_objects": [MESH], "surface_mesh": True},
        })
        validate_operation({
            "kind": "field_particle_sim", "target": SCENE,
            "parameters": {"emitter_object": MESH, "particle_count": 64, "frames": 10},
        })
        validate_operation({
            "kind": "usd_stage_edit", "target": SCENE,
            "parameters": {"operation": "ADD_SUBLAYER", "stage_path": "/tmp/root.usda", "sublayer_path": "/tmp/sub.usda"},
        })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "usd_stage_edit", "target": SCENE,
                "parameters": {"operation": "ADD_SUBLAYER", "stage_path": "/tmp/root.usda"},
            })
        validate_operation({
            "kind": "batch_pipeline_flow", "target": SCENE,
            "parameters": {"input_files": ["/tmp/a.obj"], "output_dir": "/tmp/out",
                           "steps": ["VALIDATE_BUDGET", "RETOPOLOGY_DECIMATE", "EXPORT_GLB"]},
        })
        validate_operation({
            "kind": "engine_asset_link", "target": SCENE,
            "parameters": {"operation": "EXPORT_ASSET_BRIDGE", "target_object": "EnginePillar", "target_engine": "ALL", "output_dir": "/tmp/eng"},
        })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "engine_asset_link", "target": SCENE,
                "parameters": {"operation": "EXPORT_ASSET_BRIDGE", "target_object": "EnginePillar", "target_engine": "UNITY"},
            })

    def test_v30_anim_perf_and_deep_exr_schemas(self):
        validate_operation({
            "kind": "flesh_dynamic_sim", "target": MESH,
            "parameters": {"armature": ARM, "tissue_preset": "ADIPOSE_SOFT", "frames": 10},
        })
        validate_operation({
            "kind": "time_editor_clips", "target": SCENE,
            "parameters": {"operation": "STITCH_ROOT_MOTION", "armature": ARM,
                           "clip_a_action": "WalkA", "clip_b_action": "TurnB", "blend_frames": 6},
        })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "time_editor_clips", "target": SCENE,
                "parameters": {"operation": "STITCH_ROOT_MOTION", "armature": ARM, "clip_a_action": "WalkA"},
            })
        validate_operation({
            "kind": "heavy_scene_perf", "target": SCENE,
            "parameters": {"operation": "INCREMENTAL_UNDO_SAVE", "target_object": MESH},
        })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "heavy_scene_perf", "target": SCENE,
                "parameters": {"operation": "INCREMENTAL_UNDO_REVERT"},
            })
        validate_operation({
            "kind": "deep_exr_exchange", "target": SCENE,
            "parameters": {"operation": "EXPORT_DEEP_AND_COMP", "output_dir": "/tmp/deep", "depth_slices": 4},
        })

    def test_v30_cards_layout_ltr_rtl_and_actions(self):
        for card_cls, src_cls, choice_act, choice_val, run_act in (
            (V30FluidsCard, FakeFluidSource, "preset", "FIRE_EXPLOSION", "smoke_sim"),
            (V30PipelineCard, FakePipeSource, "engine", "GODOT", "export_engine"),
        ):
            src = src_cls()
            card = card_cls(src)
            host = FakeHost()
            self.assertIn(run_act, card.scene_actions)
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

    def test_path_guard_sanitizes_and_confines(self):
        import tempfile
        from angelo_agent import v300_path_guard as pg
        from angelo_agent.refusal_codes import RefusalError
        self.assertEqual(pg.safe_filename("../../evil/name:*.mtlx"), "evil_name___mtlx")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            inside = root / "out.json"
            with pg.server_confinement(root, allowed_input_roots=(root,)):
                self.assertEqual(pg.require_write_path(inside), inside)
                with self.assertRaises(RefusalError):
                    pg.require_write_path(root.parent / "escape.json")
                with self.assertRaises(RefusalError):
                    pg.require_read_path(root.parent / "secret.blend")


if __name__ == "__main__":
    unittest.main()
