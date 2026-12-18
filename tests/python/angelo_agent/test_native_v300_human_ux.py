# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Comprehensive host unit tests for Angelo v3.0.0 Human Artist UI/UX & Discovery Unifier. No Blender."""

import suite_isolation  # noqa: F401

import ast
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    arch_cad_card,
    blockout_video_card,
    card_keep_clear,
    card_kit as kit,
    feature_guide,
    game_dev_card,
    learn_routes_v300,
    mograph_fields_card,
    openpbr_card,
    pbr_paint_card,
    pro_scene_card,
    skin_voxel_card,
    studio_command_palette as pal,
    ui_text,
    v27_char_card,
    v27_physics_card,
    v30_fluids_card,
    v30_pipeline_card,
)
from angelo_agent.v300_path_guard import server_confinement  # noqa: E402
from notices_fakes import Notices  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402


class _FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason="done"):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class _FakeKeyEvent:
    def __init__(self, kind, unicode="", value="PRESS", shift=False, ctrl=False, oskey=False,
                 mouse_x=0, mouse_y=0, is_repeat=False):
        self.type = kind
        self.unicode = unicode
        self.value = value
        self.shift = shift
        self.ctrl = ctrl
        self.alt = False
        self.oskey = oskey
        self.mouse_x = mouse_x
        self.mouse_y = mouse_y
        self.is_repeat = is_repeat


def _render_card_both_directions(testcase, card, scales=(1.0, 2.0)):
    for rtl in (False, True):
        for sc in scales:
            with patch.object(ui_text, "is_rtl", return_value=rtl):
                plan = card.layout(VIEW, 1280, 900, sc, kit.UiState())
                testcase.assertGreater(plan.card[2], 200 * sc)
                testcase.assertLessEqual(plan.card[2], 535 * sc)
                testcase.assertGreater(plan.card[3], 80 * sc)


class DiscoveryAndRoutingTests(unittest.TestCase):
    def test_feature_guide_covers_all_v300_cards_and_new_studios(self):
        expected = {
            "pbr_paint", "skin_voxel", "pro_scene", "mograph_fields",
            "v27_char", "blockout_video", "openpbr_fx", "v30_fluids",
            "v30_pipeline", "v27_physics", "game_dev", "arch_cad", "places",
        }
        by_id = {g.id: g for g in feature_guide.GUIDES}
        missing = expected - set(by_id.keys())
        self.assertEqual(missing, set())
        for gid in expected:
            g = by_id[gid]
            self.assertTrue(g.what.strip(), f"Empty what for {gid}")
            self.assertTrue(g.paths, f"Missing reach paths for {gid}")

    def test_view3d_menu_registers_all_requested_tools_and_guards_missing_ops(self):
        with Notices(chat_view=SimpleNamespace(_views={})):
            from angelo_agent import view3d_angelo_menu
            all_ops = {
                op_id for group in (
                    view3d_angelo_menu.HUB_OPS,
                    view3d_angelo_menu.MODEL_OPS,
                    view3d_angelo_menu.RIG_OPS,
                    view3d_angelo_menu.PHYSICS_OPS,
                    view3d_angelo_menu.RENDER_OPS,
                    view3d_angelo_menu.PIPELINE_OPS,
                )
                for op_id in group
            }
            required = {
                "angelo.pbr_paint_card", "angelo.skin_voxel_card", "angelo.pro_scene_card",
                "angelo.mograph_fields_card", "angelo.v27_char_card", "angelo.blockout_video_card",
                "angelo.openpbr_card", "angelo.v30_fluids_card", "angelo.v30_pipeline_card",
                "angelo.v27_physics_card", "angelo.studio_command_palette", "angelo.hair_texture_show",
                "angelo.foliage_studio", "angelo.motion_combo", "angelo.places_card",
                "angelo.game_dev_card", "angelo.arch_cad_card",
            }
            self.assertEqual(required - all_ops, set())

            drawn = []

            class _FakeLayout:
                operator_context = ""

                def operator(self, op_id):
                    drawn.append(op_id)

            fake_bpy = SimpleNamespace(
                types=SimpleNamespace(ANGELO_OT_existing_op=object()),
                ops=SimpleNamespace(angelo=SimpleNamespace(existing_op=lambda: None)),
            )
            with patch.object(view3d_angelo_menu, "bpy", fake_bpy):
                view3d_angelo_menu._draw_ops(
                    _FakeLayout(),
                    ("angelo.existing_op", "angelo.not_registered_yet"),
                )
            self.assertEqual(drawn, ["angelo.existing_op"])

    def test_studio_command_palette_routes_and_keymaps_and_output_resolution(self):
        by_id = {c["id"]: c for c in pal.STUDIO_COMMANDS}
        self.assertEqual((by_id["game_dev_kit"]["card_kind"], by_id["game_dev_kit"]["operator"]), ("game_dev", "angelo.game_dev_card"))
        self.assertEqual((by_id["arch_bim_kit"]["card_kind"], by_id["arch_bim_kit"]["operator"]), ("arch_cad", "angelo.arch_cad_card"))
        self.assertEqual((by_id["pro_dcc_kit"]["card_kind"], by_id["pro_dcc_kit"]["operator"]), ("pro_scene", "angelo.pro_scene_card"))
        self.assertEqual((by_id["places"]["card_kind"], by_id["places"]["operator"]), ("places", "angelo.places_card"))

        class _FakeKmiList(list):
            def new(self, idname, key_type, value, **mods):
                item = SimpleNamespace(
                    idname=idname, type=key_type, value=value,
                    ctrl=mods.get("ctrl", False), shift=mods.get("shift", False),
                    alt=mods.get("alt", False), oskey=mods.get("oskey", False),
                )
                self.append(item)
                return item

        class _FakeKeymaps:
            def __init__(self):
                self.km = SimpleNamespace(keymap_items=_FakeKmiList())

            def new(self, name="", space_type=""):
                self.name, self.space_type = name, space_type
                return self.km

        fake_kc = SimpleNamespace(keymaps=_FakeKeymaps())
        pal.unregister_keymaps()
        added1 = pal.register_keymaps(fake_kc)
        added2 = pal.register_keymaps(fake_kc)
        self.assertGreaterEqual(len(added1), 1)
        self.assertEqual(len(added2), 0)
        self.assertEqual(fake_kc.keymaps.name, "3D View")
        self.assertEqual(fake_kc.keymaps.space_type, "VIEW_3D")
        pal.unregister_keymaps()
        self.assertEqual(len(fake_kc.keymaps.km.keymap_items), 0)

        with tempfile.TemporaryDirectory() as td:
            with server_confinement(td):
                scoped = pal.resolve_project_output_dir("Exports/GameDev")
                self.assertTrue(Path(scoped).is_relative_to(Path(td).resolve()))
            custom = pal.resolve_project_output_dir("Exports", custom_path=td, filename="out.png")
            self.assertEqual(Path(custom), Path(td) / "out.png")
            from angelo_agent import places_card
            with patch.object(places_card, "place_for", return_value=td):
                from_places = pal.resolve_project_output_dir("Exports/GameDev")
                self.assertEqual(Path(from_places), Path(td).resolve() / "GameDev")
            fallback = pal.resolve_project_output_dir("Exports/GameDev")
            self.assertNotIn("/tmp/", fallback.replace(tempfile.gettempdir(), ""))

    def test_learn_routes_v300_fixes_misrouted_and_covers_all_wave_actions(self):
        routes = learn_routes_v300.V300_ANGELO_ROUTES
        self.assertEqual(routes["proc_texture_graph"][1][-1], "pbr_paint")
        self.assertEqual(routes["attribute_visualizer"][1][-1], "arch_cad")
        self.assertEqual(routes["cad_import_ops"][1][-1], "arch_cad")
        self.assertEqual(routes["engine_asset_link"][1][-1], "game_dev")
        self.assertEqual(routes["flesh_dynamic_sim"][1][-1], "flesh")
        for kind, expected_card in (
            ("game_cage_bake", "game_dev"),
            ("game_lod_impostor", "game_dev"),
            ("game_collision_hulls", "game_dev"),
            ("game_uv_kit", "game_dev"),
            ("game_preflight_export", "game_dev"),
            ("arch_bim_build", "arch_cad"),
            ("arch_ifc_io", "arch_cad"),
            ("arch_sun_study", "arch_cad"),
            ("arch_2d_drawing", "arch_cad"),
            ("arch_site_context", "arch_cad"),
            ("mpm_continuum_sim", "v27_physics"),
            ("wedge_dependency_graph", "v30_pipeline"),
            ("digital_asset_package", "v30_pipeline"),
            ("edit_poly_stack", "pro_scene"),
            ("modular_rail_sweep", "pro_scene"),
            ("frustum_scatter", "pro_scene"),
            ("anim_polish_ops", "animator_pack"),
            ("scene_checkpoint", "v30_pipeline"),
            ("scene_verify_snapshot", "v30_pipeline"),
            ("action_catalog_search", "v30_pipeline"),
            ("stylized_hair_texture", "stylized_hair"),
        ):
            self.assertIn(kind, routes)
            self.assertEqual(routes[kind][1][-1], expected_card)


class NonModalKeyboardTests(unittest.TestCase):
    def setUp(self):
        self.notices = Notices(chat_view=SimpleNamespace(_views={}))
        self.n = self.notices.__enter__()
        self.addCleanup(self.notices.__exit__, None, None, None)
        self.host = self.n.card_host
        self.wm = self.n.bpy.context.window_manager
        self.window = self.wm.windows[0]
        self.context = SimpleNamespace(window=self.window, window_manager=self.wm)
        self.host._queue.clear()
        self.host.history.clear()
        self.n.bpy.ops.angelo.card_host = self._invoke

    def _invoke(self, _mode):
        self.operator = self.host.ANGELO_OT_card_host()
        return self.operator.invoke(self.context, _FakeKeyEvent("NONE", value="NOTHING"))

    def _show(self, card):
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self.host._active.plan = card.layout(VIEW, 1200, 800, 1.0, self.host._active.ui)
        return card

    def test_non_modal_studio_card_keys_via_real_card_host_modal(self):
        class _Src:
            def __init__(self):
                self.calls = []

            def snapshot(self):
                return game_dev_card.Snapshot("HeroMesh", "GN_Wall", "/project/Exports/GameDev", card_keep_clear.NOTHING)

            def apply(self, action, params, _host=None):
                self.calls.append((action, params))
                return (True, "success", "ok", "")

        card = self._show(game_dev_card.GameDevCard(_Src()))
        state = self.host._active
        cx, cy, cw, ch = state.plan.card
        inside = (int(cx + cw * 0.5), int(cy + ch * 0.5))
        outside = (5, 5)

        def _send(ev):
            ev.mouse_prev_y = ev.mouse_y
            return self.operator.modal(self.context, ev)

        # Unfocused + pointer outside: TAB / RET / ESC / G / R / S all PASS_THROUGH.
        for key in ("TAB", "RET", "ESC", "G", "R", "S"):
            self.assertEqual(
                _send(_FakeKeyEvent(key, mouse_x=outside[0], mouse_y=outside[1])),
                {"PASS_THROUGH"},
                f"{key} outside unfocused card must pass through to 3D View",
            )

        # Pointer over card: G/R/S still pass through, while TAB focuses first control.
        for key in ("G", "R", "S"):
            self.assertEqual(
                _send(_FakeKeyEvent(key, mouse_x=inside[0], mouse_y=inside[1])),
                {"PASS_THROUGH"},
                f"Viewport hotkey {key} must never be hijacked",
            )

        self.assertEqual(_send(_FakeKeyEvent("TAB", mouse_x=inside[0], mouse_y=inside[1])), {"RUNNING_MODAL"})
        self.assertTrue(state.keyboard)
        self.assertIsNotNone(state.ui.focus)
        first_focus = state.ui.focus

        # Shift+Tab cycles focus backward while focused, even if pointer moves outside.
        self.assertEqual(_send(_FakeKeyEvent("TAB", shift=True, mouse_x=outside[0], mouse_y=outside[1])), {"RUNNING_MODAL"})
        self.assertNotEqual(state.ui.focus, first_focus)

        # Text field typing & TAB blur inside Live Engine Link tab.
        card.act("tab", "LIVE_LINK", _FakeHost())
        state.plan = card.layout(VIEW, 1200, 800, 1.0, state.ui)
        card.act("field", "modifier", _FakeHost())
        self.assertTrue(card.modifier_field.editing)
        self.assertEqual(_send(_FakeKeyEvent("A", unicode="M", mouse_x=outside[0], mouse_y=outside[1])), {"RUNNING_MODAL"})
        self.assertEqual(card.modifier_field.text, "M")
        self.assertEqual(_send(_FakeKeyEvent("TAB", mouse_x=outside[0], mouse_y=outside[1])), {"RUNNING_MODAL"})
        self.assertFalse(card.modifier_field.editing)

        # ESC closes the non-modal studio card cleanly when pointer is over card or focused.
        self.assertEqual(_send(_FakeKeyEvent("ESC", mouse_x=inside[0], mouse_y=inside[1])), {"RUNNING_MODAL"})
        self.assertIsNone(self.host.active_card())


class DedicatedStudioCardsTests(unittest.TestCase):
    def test_game_dev_card_both_tabs_controls_and_ui_module_contract(self):
        class _Src:
            def __init__(self):
                self.calls = []

            def snapshot(self):
                return game_dev_card.Snapshot("HeroArmor", "GN_Armor", "/proj/Exports/GameDev", card_keep_clear.NOTHING)

            def apply(self, action, params, _host=None):
                self.calls.append((action, params))
                return (True, "success", f"ran {action}", "")

        src = _Src()
        card = game_dev_card.GameDevCard(src)
        host = _FakeHost()
        _render_card_both_directions(self, card)
        self.assertEqual(card.output_field.text, "/proj/Exports/GameDev")

        card.act("engine_profile", "UNITY_HUMANOID", host)
        card.act("uv_op", "TRIM_SHEET_SNAP", host)
        card.act("hull_mode", "FIT_CAPSULE", host)
        card.act("slider_inc", "cage_offset", host)
        card.act("slider_inc", "bake_res", host)
        card.act("slider_dec", "lod_levels", host)
        card.act("slider_inc", "lod_ratio", host)
        card.act("toggle_impostor", None, host)
        for act in ("cage_bake", "uv_prep", "lod_chain", "collision_hulls", "preflight"):
            card.act(act, None, host)
        self.assertEqual([c[0] for c in src.calls], ["cage_bake", "uv_prep", "lod_chain", "collision_hulls", "preflight"])
        self.assertEqual(src.calls[0][1]["engine_profile"], "UNITY_HUMANOID")
        self.assertEqual(src.calls[0][1]["uv_op"], "TRIM_SHEET_SNAP")
        self.assertTrue(src.calls[0][1]["bake_impostor"])

        card.act("tab", "LIVE_LINK", host)
        _render_card_both_directions(self, card)
        card.act("link_engine", "GODOT", host)
        card.act("field", "modifier", host)
        card.key_event(_FakeKeyEvent("G", unicode="G"), host)
        card.act("field", "token", host)
        card.key_event(_FakeKeyEvent("T", unicode="s"), host)
        card.act("reveal", "token", host)
        self.assertTrue(card.token_field.revealed)
        card.act("export_link", None, host)
        self.assertEqual(src.calls[-1][0], "export_link")
        self.assertEqual(src.calls[-1][1]["link_engine"], "GODOT")
        self.assertEqual(src.calls[-1][1]["modifier_name"], "G")
        self.assertEqual(src.calls[-1][1]["auth_token"], "s")

        # Verify UI module contract without importing bpy.
        ui_src = (ADDON / "game_dev_ui.py").read_text(encoding="utf-8")
        self.assertIn('bl_idname = "angelo.game_dev_card"', ui_src)
        self.assertIn("WAVE2_CHAT_DESTINATION", ui_src)
        self.assertIn("chat_destinations.Feature", ui_src)

    def test_arch_cad_card_both_tabs_section_selection_guard_and_ui_contract(self):
        class _Src:
            def __init__(self, sel_count=0):
                self.sel_count = sel_count
                self.calls = []
                self.browsed = 0

            def snapshot(self):
                return arch_cad_card.Snapshot("Wall_01", self.sel_count, "/proj/Exports/ArchCAD", card_keep_clear.NOTHING)

            def browse_file(self, _host=None):
                self.browsed += 1
                return (True, "done", "picked", "")

            def apply(self, action, params, _host=None):
                self.calls.append((action, params))
                return (True, "success", f"ran {action}", "")

        src = _Src(sel_count=0)
        card = arch_cad_card.ArchCadCard(src)
        host = _FakeHost()
        _render_card_both_directions(self, card)

        # CAD/Attr/BIM tab
        card.act("cad_format", "STEP", host)
        card.set_picked_file("/proj/part.step")
        card.act("browse_file", None, host)
        self.assertEqual(src.browsed, 1)
        card.act("attr_mode", "BOTH", host)
        card.act("bim_element", "STAIR_STRAIGHT", host)
        card.act("slider_inc", "bim_height", host)
        for act in ("import_cad", "export_dxf", "inspect_attr", "build_bim", "import_ifc", "export_ifc"):
            card.act(act, None, host)
        self.assertEqual(src.calls[0][1]["cad_format"], "STEP")
        self.assertEqual(src.calls[0][1]["filepath"], "/proj/part.step")

        # Section/2D/Sun tab: section_cut MUST be disabled when selected_meshes == 0!
        card.act("tab", "SUN_PLANS", host)
        plan_no_sel = card.layout(VIEW, 1280, 900, 1.0, kit.UiState())
        self.assertNotIn(("section_cut", None), [(h[1], h[2]) for h in plan_no_sel.hits])

        src.sel_count = 2
        plan_sel = card.layout(VIEW, 1280, 900, 1.0, kit.UiState())
        self.assertIn(("section_cut", None), [(h[1], h[2]) for h in plan_sel.hits])
        _render_card_both_directions(self, card)

        card.act("slider_inc", "cut_height", host)
        card.act("slider_inc", "latitude", host)
        card.act("slider_inc", "hour", host)
        for act in ("section_cut", "export_2d", "solar_sky", "daylight_map"):
            card.act(act, None, host)
        self.assertEqual([c[0] for c in src.calls[-4:]], ["section_cut", "export_2d", "solar_sky", "daylight_map"])

        ui_src = (ADDON / "arch_cad_ui.py").read_text(encoding="utf-8")
        self.assertIn('bl_idname = "angelo.arch_cad_card"', ui_src)
        self.assertIn('bl_idname = "angelo.arch_cad_pick_file"', ui_src)
        self.assertIn("WAVE2_CHAT_DESTINATION", ui_src)
        self.assertIn("chat_destinations.Feature", ui_src)


class UpgradedKitchenSinkCardsAndNoTmpTests(unittest.TestCase):
    def test_v27_char_time_editor_and_upgraded_controls(self):
        class _Src:
            def __init__(self):
                self.calls = []

            def snapshot(self):
                return v27_char_card.Snapshot("HeroMesh", card_keep_clear.NOTHING, "HeroRig", "/proj/Exports/Neural", "Walk", "Run")

            def apply(self, action, creature, _host=None, params=None):
                self.calls.append((action, creature, params))
                return (True, "success", "ok", "")

        src = _Src()
        card = v27_char_card.V27CharCard(src)
        host = _FakeHost()
        _render_card_both_directions(self, card)
        card.act("groom_type", "PROCEDURAL_FEATHERS", host)
        card.act("tissue_preset", "CHEEK_JIGGLE", host)
        card.act("slider_inc", "hair_length", host)
        card.act("slider_inc", "inertia_scale", host)
        card.act("groom_hair", None, host)
        self.assertEqual(src.calls[-1][2]["groom_type"], "PROCEDURAL_FEATHERS")
        self.assertEqual(src.calls[-1][2]["tissue_preset"], "CHEEK_JIGGLE")

        card.act("tab", "TIME_EDITOR", host)
        _render_card_both_directions(self, card)
        card.act("time_op", "CROSSFADE", host)
        card.act("slider_inc", "blend_frames", host)
        card.act("slider_inc", "speed_scale", host)
        card.act("time_editor", None, host)
        self.assertEqual(src.calls[-1][0], "time_editor")
        self.assertEqual(src.calls[-1][2]["time_op"], "CROSSFADE")
        self.assertEqual(src.calls[-1][2]["clip_a"], "Walk")
        self.assertEqual(src.calls[-1][2]["clip_b"], "Run")

    def test_remaining_nine_upgraded_cards_expose_real_artist_controls(self):
        host = _FakeHost()

        # 1. V27PhysicsCard
        p_calls = []
        p_src = SimpleNamespace(
            snapshot=lambda: v27_physics_card.Snapshot("ClothMesh", 1, card_keep_clear.NOTHING),
            apply=lambda a, m, _h=None, params=None: (p_calls.append((a, m, params)) or (True, "success", "ok", "")),
        )
        p_card = v27_physics_card.V27PhysicsCard(p_src)
        _render_card_both_directions(self, p_card)
        p_card.act("cloth_material", "SILK_CHIFFON", host)
        p_card.act("mpm_material", "WET_SAND", host)
        p_card.act("slider_inc", "substeps", host)
        p_card.act("mpm_sim", None, host)
        self.assertEqual(p_calls[-1][2]["mpm_material"], "WET_SAND")
        self.assertEqual(p_calls[-1][2]["cloth_material"], "SILK_CHIFFON")

        # 2. V30FluidsCard
        f_calls = []
        f_src = SimpleNamespace(
            snapshot=lambda: v30_fluids_card.Snapshot("SimMesh", card_keep_clear.NOTHING, "/proj/Exports/VDB"),
            apply=lambda a, pr, _h=None, params=None: (f_calls.append((a, pr, params)) or (True, "success", "ok", "")),
        )
        f_card = v30_fluids_card.V30FluidsCard(f_src)
        _render_card_both_directions(self, f_card)
        f_card.act("math_preset", "cos(x * 2.0) * sin(y * 2.0) * 0.3", host)
        f_card.act("slider_inc", "buoyancy", host)
        f_card.act("math_expr", None, host)
        self.assertEqual(f_calls[-1][2]["expression"], "cos(x * 2.0) * sin(y * 2.0) * 0.3")

        # 3. V30PipelineCard
        pl_calls = []
        pl_src = SimpleNamespace(
            snapshot=lambda: v30_pipeline_card.Snapshot("Hero", 3, card_keep_clear.NOTHING, "/proj/Exports/Pipeline"),
            apply=lambda a, e, _h=None, params=None: (pl_calls.append((a, e, params)) or (True, "success", "ok", "")),
        )
        pl_card = v30_pipeline_card.V30PipelineCard(pl_src)
        _render_card_both_directions(self, pl_card)
        pl_card.act("slider_inc", "exr_frames", host)
        pl_card.act("save_ckpt", None, host)
        self.assertEqual(pl_calls[-1][0], "save_ckpt")
        self.assertEqual(pl_calls[-1][2]["exr_frames"], 2)

        # 4. ProSceneCard
        ps_calls = []
        ps_src = SimpleNamespace(
            snapshot=lambda: pro_scene_card.Snapshot("GearMesh", "MESH", 2, card_keep_clear.NOTHING),
            apply=lambda a, pt, _h=None, params=None: (ps_calls.append((a, pt, params)) or (True, "success", "ok", "")),
        )
        ps_card = pro_scene_card.ProSceneCard(ps_src)
        _render_card_both_directions(self, ps_card)
        ps_card.act("slider_inc", "segments", host)
        ps_card.act("slider_inc", "chamfer_width", host)
        ps_card.act("quad_chamfer", None, host)
        self.assertEqual(ps_calls[-1][0], "quad_chamfer")
        self.assertEqual(ps_calls[-1][2]["segments"], 26)

        # 5. BlockoutGuideCard
        bv_calls = []
        bv_src = SimpleNamespace(
            snapshot=lambda: blockout_video_card.Snapshot("Cam", 1, 24, 24, card_keep_clear.NOTHING, "/proj/Exports/Blockout"),
            apply=lambda a, v, opts, _h=None: (bv_calls.append((a, v, opts)) or (True, "success", "ok", "")),
        )
        bv_card = blockout_video_card.BlockoutGuideCard(bv_src)
        _render_card_both_directions(self, bv_card)
        bv_card.act("res_preset", "1280x720", host)
        bv_card.act("slider_inc", "fps", host)
        bv_card.act("export", None, host)
        self.assertEqual((bv_calls[-1][2]["width"], bv_calls[-1][2]["height"]), (1280, 720))
        self.assertEqual(bv_calls[-1][2]["output_dir"], "/proj/Exports/Blockout")

        # 6. OpenPbrCard
        op_calls = []
        op_src = SimpleNamespace(
            snapshot=lambda: openpbr_card.Snapshot("Vase", "Porcelain", card_keep_clear.NOTHING, "/proj/Exports/MaterialX"),
            apply=lambda a, pr, _h=None, params=None: (op_calls.append((a, pr, params)) or (True, "success", "ok", "")),
        )
        op_card = openpbr_card.OpenPbrCard(op_src)
        _render_card_both_directions(self, op_card)
        op_card.act("slider_inc", "coat_weight", host)
        op_card.act("slider_inc", "pom_steps", host)
        op_card.act("export_mtlx", None, host)
        self.assertEqual(op_calls[-1][2]["pom_steps"], 16)
        self.assertEqual(op_calls[-1][2]["output_dir"], "/proj/Exports/MaterialX")

        # 7. PbrPaintCard
        pb_calls = []
        pb_src = SimpleNamespace(
            snapshot=lambda: pbr_paint_card.Snapshot("Shield", 1, card_keep_clear.NOTHING),
            apply=lambda a, pr, _h=None, params=None: (pb_calls.append((a, pr, params)) or (True, "success", "ok", "")),
        )
        pb_card = pbr_paint_card.PbrPaintCard(pb_src)
        _render_card_both_directions(self, pb_card)
        pb_card.act("tex_res", "1024", host)
        pb_card.act("mask_source", "CURVATURE_EDGES", host)
        pb_card.act("blend_mode", "OVERLAY", host)
        pb_card.act("apply_smart", None, host)
        self.assertEqual(pb_calls[-1][2]["resolution"], 1024)
        self.assertEqual(pb_calls[-1][2]["mask_source"], "CURVATURE_EDGES")
        self.assertEqual(pb_calls[-1][2]["blend_mode"], "OVERLAY")

        # 8. SkinVoxelCard
        sv_calls = []
        sv_src = SimpleNamespace(
            snapshot=lambda: skin_voxel_card.Snapshot("Body", "Rig", 1, card_keep_clear.NOTHING, 0.5),
            apply=lambda a, vr, _h=None, params=None: (sv_calls.append((a, vr, params)) or (True, "success", "ok", "")),
        )
        sv_card = skin_voxel_card.SkinVoxelCard(sv_src)
        _render_card_both_directions(self, sv_card)
        sv_card.act("bind_mode", "HYBRID_HEAT", host)
        sv_card.act("slider_inc", "max_influences", host)
        sv_card.act("slider_inc", "cache_step", host)
        sv_card.act("voxel_bind", None, host)
        self.assertEqual(sv_calls[-1][2]["bind_mode"], "HYBRID_HEAT")
        self.assertEqual(sv_calls[-1][2]["max_influences"], 5)
        self.assertEqual(sv_calls[-1][2]["cache_step"], 2)

        # 9. MoGraphFieldsCard
        mg_calls = []
        mg_src = SimpleNamespace(
            snapshot=lambda: mograph_fields_card.Snapshot("Hex", 1, card_keep_clear.NOTHING),
            apply=lambda a, cm, _h=None, params=None: (mg_calls.append((a, cm, params)) or (True, "success", "ok", "")),
        )
        mg_card = mograph_fields_card.MoGraphFieldsCard(mg_src)
        _render_card_both_directions(self, mg_card)
        mg_card.act("field_type", "NOISE", host)
        mg_card.act("effector_type", "RANDOM", host)
        mg_card.text_field.text = "STUDIO"
        mg_card.act("motion_text", None, host)
        self.assertEqual(mg_calls[-1][2]["field_type"], "NOISE")
        self.assertEqual(mg_calls[-1][2]["effector_type"], "RANDOM")
        self.assertEqual(mg_calls[-1][2]["motion_text"], "STUDIO")

    def test_zero_hardcoded_tmp_or_bare_gettempdir_in_all_studio_ui_adapters(self):
        ui_files = (
            "game_dev_ui.py", "arch_cad_ui.py", "v27_char_ui.py", "v27_physics_ui.py",
            "v30_fluids_ui.py", "v30_pipeline_ui.py", "pro_scene_ui.py", "blockout_video_ui.py",
            "openpbr_ui.py", "pbr_paint_ui.py", "skin_voxel_ui.py", "mograph_fields_ui.py",
        )
        for fname in ui_files:
            src = (ADDON / fname).read_text(encoding="utf-8")
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn("/tmp/", node.value, f"Hardcoded /tmp/ in {fname}")
                if isinstance(node, ast.Attribute) and node.attr == "gettempdir":
                    self.fail(f"Bare tempfile.gettempdir() in {fname}; use studio_command_palette.resolve_project_output_dir")


if __name__ == "__main__":
    unittest.main()
