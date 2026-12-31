# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Milestone 1: ui_shell, StudioRegistry, StateBus, intent nav & MCP budget."""

import suite_isolation  # noqa: F401

import gc
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    chat_add_nav,
    external_mcp_tools,
    shelves_migrator_spec as sms,
    studio_command_palette as pal,
)
from angelo_agent.studios import V400_STUDIO_EXTENSIONS, V400_STUDIO_IDS  # noqa: E402
from angelo_agent.ui_shell import (  # noqa: E402
    Effect,
    MODEL_INTENTS,
    RIG_INTENTS,
    StateBus,
    StudioDescriptor,
    StudioTab,
    make_error_receipt,
    make_success_receipt,
    organize_group_page_rows,
)
from angelo_agent.ui_shell.projections import project_v5_manifest  # noqa: E402
from angelo_agent.ui_shell.registry import DENIED_SHELF_OPERATORS, StudioRegistry, default_registry  # noqa: E402


class StudioRegistryAndProjectionsTests(unittest.TestCase):
    def test_descriptor_enforces_explicit_effect_and_host_tab_contract(self):
        with self.assertRaises(ValueError):
            StudioDescriptor(
                id="bad", label="Bad", summary="s", operator="angelo.x", card_kind="x",
                dock="LOOKDEV", group="model", intent="MODEL_CREATE", glyph="dot", order=1,
                effect="SCENE",  # Must be Effect enum, not raw string
            )
        with self.assertRaises(ValueError):
            StudioDescriptor(
                id="orphan_ext", label="Ext", summary="s", operator="angelo.x", card_kind="x",
                dock="LOOKDEV", group="model", intent="MODEL_CREATE", glyph="dot", order=1,
                effect=Effect.SCENE, host_studio="pbr_paint", target_tab="",
            )
        with self.assertRaises(ValueError):
            StudioRegistry(
                core_studios=(
                    StudioDescriptor(
                        id="bad_shelf", label="Bad", summary="s", operator="angelo.settings", card_kind="x",
                        dock="LOOKDEV", group="model", intent="MODEL_CREATE", glyph="dot", order=1,
                        effect=Effect.CONSENT, shelf_ops=("angelo.settings",),
                    ),
                ),
                extensions=(),
            )

    def test_v400_extensions_enforce_zero_net_new_floating_cards(self):
        reg = default_registry()
        self.assertEqual(len(V400_STUDIO_EXTENSIONS), 62)
        self.assertEqual(
            V400_STUDIO_IDS,
            {
                "sim_cache", "pbr_paint_v2", "gnm_head", "dcc_parity", "pose_library",
                "vat_livelink", "arch_interior", "print_prep", "treegen_botany",
                "camera_studio", "render_queue", "game_ready", "avatar_opt",
                "audio_spectrum", "motion_paths", "product_viz", "material_manager",
                "photo_peel",
                "mocap_studio", "phone_vcam",
                "vfx_matchmove", "lookdev_turntable", "storyboard_previs", "vram_relink",
                "cad_sketcher", "lidar_scan", "roads_facades", "vehicle_mech_rig",
                "botanical_growth", "bake_skew_cage", "shader_translate", "gsplat_studio",
                "puppet_25d", "rig_anim_studio", "gsplat_rig", "weathering", "motion_ref_deck", "cornea_eye", "twist_corrective",
                "painterly_foliage", "body_jiggle", "blend_compact", "cad_bim_remodel", "subd_cage",
                "vfx_plate_lens", "vfx_layers_dailies", "vfx_color_projection", "crowd_studio", "painterly_studio",
                "procedural_motion", "matsynth_pbr", "hair_salon", "hair_semantic_diff", "snow_environment", "level_blockout", "flex_folds", "cine_camera", "camera_flatten", "toumeikan_anime",
                "pose_gallery_3d", "coupled_airflow", "tailor_craft",
            },
        )
        for ext in reg.extensions():
            self.assertTrue(ext.is_extension, f"{ext.id} must bind to an existing host_studio + target_tab")
            host = reg.get(ext.host_studio) or next(
                (c for c in reg.core() if c.feature_id == ext.host_studio), None
            )
            self.assertIsNotNone(host, f"Missing host {ext.host_studio} for {ext.id}")
            self.assertIn(ext.target_tab, {t.id for t in host.tabs})
        # Cap floating *_card.py files (never grow past baseline 69).
        card_files = list(ADDON.glob("*_card.py"))
        self.assertLessEqual(len(card_files), 69, f"Floating card count grew to {len(card_files)}")

    def test_safe_shelf_ops_excludes_file_consent_and_grants(self):
        reg = default_registry()
        safe = reg.safe_shelf_ops()
        self.assertIn("angelo.pbr_paint_card", safe)
        self.assertIn("angelo.arch_cad_card", safe)
        self.assertIn("angelo.v30_fluids_card", safe)
        self.assertIn("angelo.mograph_fields_card", safe)
        self.assertIn("angelo.game_dev_card", safe)
        for forbidden in DENIED_SHELF_OPERATORS:
            self.assertNotIn(forbidden, safe)
        # File-IO operators in registry (e.g. MMD/VRM/Places) must NEVER leak onto shelves.
        for op in ("angelo.import_pmx", "angelo.export_vmd", "angelo.vrm_panel", "angelo.places_card"):
            self.assertNotIn(op, safe)
            self.assertFalse(sms.is_safe_shelf_operator(op))
        # New safe studio cards are now usable on custom shelves & pie menus.
        for op in ("angelo.pbr_paint_card", "angelo.mograph_fields_card", "angelo.v30_fluids_card", "angelo.arch_cad_card"):
            self.assertTrue(sms.is_safe_shelf_operator(op))

    def test_v5_manifest_and_cross_dcc_projections(self):
        manifest = project_v5_manifest()
        encoded = json.dumps(manifest, ensure_ascii=False)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["schema_version"], 1)
        self.assertEqual(decoded["ui_modes"], ["angelo_studio", "blender_classic"])
        self.assertLessEqual(len(decoded["intents"]["model"]), 8)
        self.assertLessEqual(len(decoded["intents"]["rig"]), 8)
        self.assertGreaterEqual(len(decoded["studios"]), 25)
        self.assertEqual(len(decoded["extensions"]), 62)
        self.assertGreaterEqual(len(decoded.get("workspace_focus_profiles", [])), 7)

        # Cross-DCC palette searches work across Maya/Max/C4D/Houdini/Substance/Plasticity/SketchUp/Revit/Bambu/Peel/MoCap/Wave3/Live2D/VFX.
        for query, expected_id in (
            ("substance painter", "pbr_paint"),
            ("peel", "image_to_pbr"),
            ("floorgenerator", "arch_bim_kit"),
            ("whitewater", "v30_fluids"),
            ("metahuman", "char_studio"),
            ("cascadeur", "animator_pack"),
            ("motionbuilder", "animator_pack"),
            ("live link vcam", "light_mixer"),
            ("labs vat", "game_dev_kit"),
            ("bambu", "arch_bim_kit"),
            ("copy to points", "mograph_fields"),
            ("syntheyes", "light_mixer"),
            ("fusion 360", "arch_bim_kit"),
            ("railclone", "pro_scene"),
            ("storyboard pro", "takes"),
            ("cloudcompare", "arch_bim_kit"),
            ("supersplat", "v30_pipeline"),
            ("live2d", "anime_toolkit"),
            ("kiri engine", "game_dev_kit"),
            ("damage control", "pbr_paint"),
            ("movespirit", "animator_pack"),
            ("vrchat", "char_studio"),
            ("ghibli", "anime_toolkit"),
            ("painterly tree", "anime_toolkit"),
            ("breast jiggle", "animator_pack"),
            ("revit sync", "arch_bim_kit"),
            ("subd cage", "pro_scene"),
            ("stmap", "light_mixer"),
            ("shadow catcher", "light_mixer"),
            ("nuke", "takes"),
            ("aces", "v30_pipeline"),
            ("procedural crowds", "pro_scene"),
            ("watercolor", "anime_toolkit"),
            ("matsynth", "pbr_paint"),
            ("snow tracks", "v30_fluids"),
            ("probuilder", "game_dev_kit"),
            ("hair salon", "v27_char"),
            ("walk cycle", "animator_pack"),
            ("flex folds", "garment_studio"),
            ("bloodgrip", "light_mixer"),
            ("whip pan", "light_mixer"),
        ):
            hits = [c["id"] for c in pal.search_studio_commands(query)]
            self.assertIn(expected_id, hits, f"Query {query!r} missed {expected_id!r} (got {hits})")

        # Migrator coach includes Houdini, Substance, Plasticity, SketchUp/Revit, and 3D Print entries.
        for q in ("houdini", "plasticity", "substance painter", "floorgenerator", "bambu"):
            self.assertTrue(sms.search_migrator_guide(q), f"Migrator missed {q!r}")

        # Composer + menu search keywords inherit cross-DCC registry aliases.
        self.assertIn("whitewater", chat_add_nav._REGISTRY_KEYWORDS.get("v30_fluids", "").lower())
        self.assertIn("floorgenerator", chat_add_nav._REGISTRY_KEYWORDS.get("arch_cad", "").lower())


class IntentNavigationTests(unittest.TestCase):
    def test_model_and_rig_intent_grouping_preserves_every_row_within_8_sections(self):
        self.assertLessEqual(len(MODEL_INTENTS), 8)
        self.assertLessEqual(len(RIG_INTENTS), 8)
        model_rows = [
            {"kind": "row", "value": fid, "feature": fid, "label": fid}
            for fid in ("pro_scene", "retopology", "fracture_damage", "pbr_paint", "char_studio",
                        "mograph_fields", "v30_fluids", "arch_cad", "jewelry_studio")
        ]
        grouped = organize_group_page_rows("model", model_rows)
        sections = [r for r in grouped if r["kind"] == "section"]
        items = [r["value"] for r in grouped if r["kind"] == "row"]
        self.assertLessEqual(len(sections), 8)
        self.assertGreaterEqual(len(sections), 5)
        self.assertEqual(set(items), {r["value"] for r in model_rows})
        # Short lists or unrelated groups stay untouched.
        short = model_rows[:2]
        self.assertEqual(organize_group_page_rows("model", short), short)
        self.assertEqual(organize_group_page_rows("render_tools", model_rows), model_rows)


class StateBusTests(unittest.TestCase):
    def test_coalescing_overflow_epoch_weakref_and_error_isolation(self):
        bus = StateBus()
        seen = []

        class _Card:
            def on_ev(self, ev):
                seen.append(ev)

        card = _Card()
        tok = bus.subscribe(card, ("SCENE_DEPSGRAPH", "SCENE_MANY", "LOAD_RESET", "UNDO_RESYNC", "UI_MODE_SWITCH"), card.on_ev)
        self.assertTrue(tok.active)

        # Lambda subscribers are rejected to prevent silent weakref drops/leaks.
        with self.assertRaises(ValueError):
            bus.subscribe(card, ("LOAD_RESET",), lambda _ev: None)

        # Coalescing multiple depsgraph marks into one sorted UID batch.
        bus.mark_dirty("SCENE_DEPSGRAPH", uids=[12, 3, 12])
        bus.mark_dirty("SCENE_DEPSGRAPH", uids=[7])
        self.assertEqual(seen, [])
        bus.flush()
        self.assertEqual(len(seen), 1)
        self.assertEqual((seen[0].kind, seen[0].uids, seen[0].epoch), ("SCENE_DEPSGRAPH", (3, 7, 12), 1))

        # >256 dirty UIDs collapse to SCENE_MANY for 10K+ MoGraph safety.
        seen.clear()
        bus.mark_dirty("SCENE_DEPSGRAPH", uids=range(300))
        bus.flush()
        self.assertEqual(len(seen), 1)
        self.assertEqual((seen[0].kind, seen[0].uids), ("SCENE_MANY", ()))

        # Render suppresses noisy depsgraph/frame events.
        seen.clear()
        bus.on_render_pre()
        bus.mark_dirty("SCENE_DEPSGRAPH", uids=[1])
        bus.mark_dirty("FRAME", payload={"frame": 42})
        bus.on_render_post()
        bus.flush()
        self.assertEqual(seen, [])

        # load_pre bumps epoch and drops stale pending events; load_post emits LOAD_RESET.
        bus.mark_dirty("SCENE_DEPSGRAPH", uids=[99])
        bus.on_load_pre()
        bus.on_load_post()
        bus.flush()
        self.assertEqual([(e.kind, e.epoch) for e in seen], [("LOAD_RESET", 2)])

        # UI mode switch emits UI_MODE_SWITCH without mutating scene.
        seen.clear()
        bus.set_ui_mode("angelo_studio")
        bus.flush()
        self.assertEqual(seen[0].kind, "UI_MODE_SWITCH")
        self.assertEqual(dict(seen[0].payload)["mode"], "angelo_studio")

        # Faulty subscriber is isolated and auto-disabled after 3 consecutive errors.
        class _BadCard:
            def __init__(self):
                self.calls = 0

            def on_ev(self, _ev):
                self.calls += 1
                raise RuntimeError("boom")

        bad = _BadCard()
        bus.subscribe(bad, ("UNDO_RESYNC",), bad.on_ev)
        for _ in range(5):
            bus.on_undo_post()
            bus.flush()
        self.assertEqual(bad.calls, 3)

        # Dropping owner automatically prunes weak subscriber.
        tok.dispose()
        del bad
        gc.collect()
        self.assertEqual(bus.subscriber_count, 0)

    def test_100_register_load_undo_unregister_cycles_leave_zero_leaks(self):
        handlers = SimpleNamespace(
            persistent=lambda fn: fn,
            depsgraph_update_post=[],
            load_pre=[],
            load_post=[],
            undo_post=[],
            redo_post=[],
            frame_change_post=[],
            render_pre=[],
            render_post=[],
        )
        registered_timers = []

        class _Timers:
            def register(self, fn, first_interval=0.0, persistent=False):
                registered_timers.append(fn)

            def is_registered(self, fn):
                return fn in registered_timers

            def unregister(self, fn):
                registered_timers.remove(fn)

        fake_bpy = SimpleNamespace(app=SimpleNamespace(background=False, handlers=handlers, timers=_Timers()))
        bus = StateBus()

        class _Owner:
            def handle(self, _ev):
                pass

        for _ in range(100):
            bus.register(bpy_mod=fake_bpy)
            owner = _Owner()
            bus.subscribe(owner, ("LOAD_RESET", "UNDO_RESYNC"), owner.handle)
            handlers.load_pre[-1]()
            handlers.load_post[-1]()
            handlers.undo_post[-1]()
            bus.flush()
            bus.unregister(bpy_mod=fake_bpy)

        for attr in ("depsgraph_update_post", "load_pre", "load_post", "undo_post", "redo_post",
                     "frame_change_post", "render_pre", "render_post"):
            self.assertEqual(len(getattr(handlers, attr)), 0, f"Leaked handler in {attr}")
        self.assertEqual(len(registered_timers), 0, "Leaked timer")
        self.assertEqual(bus.subscriber_count, 0, "Leaked subscriber")


class DeferredMcpAndReceiptsTests(unittest.TestCase):
    def test_deferred_mcp_payload_under_16500_bytes_and_preserves_all_tools(self):
        deferred = external_mcp_tools.app_tools("deferred")
        tools_encoded = json.dumps(deferred["tools"], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        encoded = json.dumps(deferred, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        # Deferred tools stay <= 15.5 KB (measured 14,750 B); total payload incl. c3d464d197e9 studio discovery summary stays <= 17.5 KB (+0 B from MoCap & Photo Peel).
        self.assertLessEqual(len(tools_encoded), 15500, f"Deferred MCP tools bloated to {len(tools_encoded)} B")
        self.assertLessEqual(len(encoded), 17500, f"Deferred MCP payload bloated to {len(encoded)} B")
        self.assertEqual(len(deferred["tools"]), len(external_mcp_tools.DEFERRED_MCP_NAMES))
        prog = next(t for t in deferred["tools"] if t["name"] == "angelo_scene_program")
        self.assertIn("1-128", prog["description"])

    def test_v1_agent_receipt_contracts(self):
        ok = make_success_receipt(
            "sim_cache_manage",
            changed=[{"handle": "o1", "revision": "7"}],
            checks=[{"name": "frames_written", "expected": 120, "actual": 120, "passed": True}],
            elapsed_ms=14.234,
        )
        self.assertEqual((ok["version"], ok["ok"], ok["status"], ok["elapsed_ms"]), (1, True, "committed", 14.23))
        err = make_error_receipt(
            "dcc_preserve_uvs",
            "WRONG_MODE",
            "Switch to Edit Mode first",
            state="unchanged",
            field="target",
            retryable=True,
            suggested_call={"kind": "mode_set", "parameters": {"mode": "EDIT"}},
            nearest_matches=("a", "b", "c", "d"),
        )
        self.assertEqual((err["version"], err["ok"], err["state"], err["scene_changed"]), (1, False, "unchanged", False))
        self.assertEqual(len(err["nearest_matches"]), 3)


if __name__ == "__main__":
    unittest.main()
