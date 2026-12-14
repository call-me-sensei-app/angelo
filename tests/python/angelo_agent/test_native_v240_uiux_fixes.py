# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side regression tests for v2.4.0 UI/UX P0 & high-impact P1 fixes (no Blender required).

Covers:
- card_host_input / card_kit_header callable drag guard (no AttributeError on cards without drag())
- HandGrabCard & ShapeKeyCard drag(x, top) / undrag() + SESSION["anchor"] + open title_handle
- BusyCard RTL-exempt "screen"-wrapped opaque backdrop
- card_host.request() active same-kind deduplication + addon_server_notice no trailing newline / dedup
- BevelEditCard cancel/close/dismiss handled before source is None check (while Tab cancel stays intact)
- decal_tool region.session_uid draw guard, shading restore on exit, and Alt+LMB/Ctrl+Z/NUMPAD/NDOF pass-through
- light_place_tool Alt+LMB/Ctrl+Z/NUMPAD/NDOF pass-through
- pixel_art_ui Alt+LMB emulate-3-button pass-through and ESC/RMB mid-stroke texel rollback + CANCELLED
- flow_pick_ui translated FlowError/ValueError via rpt_() and calm OSError message without path leak
- bake_maps_card_targets bound scene/view_layer preference over raw bpy.context
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "scripts/addons_core"), str(HERE)]

from blender_stand_in import StandIn  # noqa: E402
from angelo_agent import card_host_input as card_input, card_kit as kit  # noqa: E402
from test_native_notice_cards import VIEW  # noqa: E402


class _NoDragCard(kit.BaseCard):
    """A card that declares drag_action without implementing drag()/undrag()."""
    kind, modal, priority, cancel_action = "nodrag", False, 1, "done"
    drag_action = "move"

    def layout(self, view, region_w, region_h, scale, ui):
        b = kit.Builder(view, scale, 300 * scale, ui)
        b.title_handle("move", 40 * scale, click="title", card=self)
        b.heading("No Drag", 16)
        b.buttons([("done", None, "Done", "primary", True)])
        return b.place(20 * scale, 20 * scale + b.height(), False, (region_w, region_h))

    def act(self, action, value, host):
        pass


class CardChromeAndCardsTests(unittest.TestCase):
    def test_unguarded_drag_card_does_not_crash_host_input_or_header(self):
        card = _NoDragCard()
        plan = card.layout(VIEW, 1200, 800, 1.0, kit.UiState())
        # title_handle with card lacking drag() degrades to plain click action, not drag action.
        hit_actions = {action for _rect, action, _val in plan.hits}
        self.assertIn("title", hit_actions)
        self.assertNotIn("move", hit_actions)
        # pointer_for never returns SCROLL_XY for a card without callable drag().
        self.assertNotEqual(card_input.pointer_for(card, ("move", None)), "SCROLL_XY")
        state = SimpleNamespace(card=card, ui=kit.UiState(pressed=("move", None)), plan=plan,
                                drag=None, pointer=(50.0, 50.0))
        self.assertFalse(card_input.dragged(state, (120.0, 80.0), SimpleNamespace(tag_redraw=lambda: None)))
        state.drag = (0.0, 0.0, 20.0, 200.0, True)
        card_input.rebased(state)   # Must not raise AttributeError.

    def test_hand_grab_and_shape_key_cards_drag_and_persist_anchor(self):
        with StandIn(("hand_grab_card", "shape_key_card", "card_fold", "card_keep_clear",
                      "card_kit_header", "card_kit_section", "card_scene")) as mods:
            hg_mod = mods["hand_grab_card"]
            sk_mod = mods["shape_key_card"]
            hg_mod.SESSION["anchor"] = None
            sk_mod.SESSION["anchor"] = None
            self.addCleanup(hg_mod.SESSION.__setitem__, "anchor", None)
            self.addCleanup(sk_mod.SESSION.__setitem__, "anchor", None)

            hg_state = hg_mod.Snapshot(armature="Rig", props=("Cup",))
            hg_card = hg_mod.HandGrabCard(SimpleNamespace(snapshot=lambda: hg_state))
            self.assertTrue(callable(getattr(hg_card, "drag", None)))
            self.assertTrue(callable(getattr(hg_card, "undrag", None)))
            hg_card.layout(VIEW, 1200, 800, 1.0, kit.UiState())
            hg_card.drag(140.0, 520.0)
            self.assertEqual(hg_mod.SESSION["anchor"], (140.0, 280.0))
            hg_plan = hg_card.layout(VIEW, 1200, 800, 1.0, kit.UiState())
            self.assertIn(hg_card.drag_action, {a for _r, a, _v in hg_plan.hits})
            self.assertAlmostEqual(hg_plan.card[0], 140.0, delta=2.0)
            hg_card.undrag()
            self.assertIsNone(hg_mod.SESSION["anchor"])

            sk_state = sk_mod.Snapshot(active_name="Head", key_count=2)
            sk_card = sk_mod.ShapeKeyCard(SimpleNamespace(snapshot=lambda: sk_state))
            self.assertTrue(callable(getattr(sk_card, "drag", None)))
            self.assertTrue(callable(getattr(sk_card, "undrag", None)))
            sk_card.layout(VIEW, 1200, 800, 1.0, kit.UiState())
            sk_card.drag(180.0, 560.0)
            self.assertEqual(sk_mod.SESSION["anchor"], (180.0, 240.0))
            sk_plan = sk_card.layout(VIEW, 1200, 800, 1.0, kit.UiState())
            self.assertIn(sk_card.drag_action, {a for _r, a, _v in sk_plan.hits})
            self.assertAlmostEqual(sk_plan.card[0], 180.0, delta=2.0)
            sk_card.undrag()
            self.assertIsNone(sk_mod.SESSION["anchor"])

    def test_headless_busy_card_wraps_opaque_backdrop_in_rtl_exempt_screen_op(self):
        from angelo_agent import headless_busy_card
        card = headless_busy_card.BusyCard("Work", "Running", [("stop", "Stop", "primary")])
        plan = card.layout(VIEW, 1200, 800, 1.0, kit.UiState())
        self.assertTrue(plan.ops)
        first = plan.ops[0]
        self.assertEqual(first[0], "screen")
        self.assertEqual(first[1][0], "shape")
        self.assertEqual(first[1][1], (0, 0, 1200, 800))
        self.assertEqual(first[1][2], card.backdrop)

    def test_card_host_request_deduplicates_active_same_kind_and_notice_trims_newline(self):
        with StandIn(("card_host", "addon_server_notice")) as mods:
            host = mods["card_host"]
            notice = mods["addon_server_notice"]
            host._queue.clear()
            host._active = None
            closed = []
            with mock.patch.object(host, "close", lambda how="done", requeue=False, wake=True:
                                   (closed.append((how, requeue)), setattr(host, "_active", None))):
                # Active modal of same kind ignores duplicate request.
                modal_card = SimpleNamespace(kind="dup_modal", priority=50, modal=True)
                host._active = SimpleNamespace(card=modal_card)
                host.request(SimpleNamespace(kind="dup_modal", priority=50, modal=True))
                self.assertEqual(host._queue, [])
                self.assertEqual(closed, [])

                # Active non-modal of same kind replaces without requeueing old card.
                non_modal = SimpleNamespace(kind="dup_notice", priority=10, modal=False)
                host._active = SimpleNamespace(card=non_modal)
                replacement = SimpleNamespace(kind="dup_notice", priority=10, modal=False)
                host.request(replacement)
                self.assertEqual(closed, [("replaced", False)])
                self.assertEqual([item[2] for item in host._queue], [replacement])

            # addon_server_notice trims trailing newline when contact is empty.
            _title, body = notice.text(["my_addon"], {"my_addon"}, "")
            self.assertFalse(body.endswith("\n"))
            _title2, body2 = notice.text(["my_addon"], {"my_addon"}, "   ")
            self.assertFalse(body2.endswith("\n"))
            _title3, body3 = notice.text(["my_addon"], {"my_addon"}, "IT Helpdesk")
            self.assertTrue(body3.endswith("\nIT Helpdesk"))

    def test_bevel_edit_card_handles_cancel_close_dismiss_when_source_is_none(self):
        with StandIn(("bevel_edit_card", "card_fold", "card_keep_clear")) as mods:
            bec = mods["bevel_edit_card"]
            card = bec.BevelEditCard.__new__(bec.BevelEditCard)
            card.source = None
            card.area_pointer = 999
            card.phase = "edit"
            closed = []
            host = SimpleNamespace(close=lambda how: closed.append(how), area_pointer=111)
            for action in ("cancel", "close", "dismiss"):
                closed.clear()
                card.act(action, None, host)
                self.assertEqual(closed, ["cancelled"])


class ViewportToolsAndBakeTargetsTests(unittest.TestCase):
    def test_decal_tool_region_uid_shading_restore_and_nav_passthrough(self):
        with StandIn(("decal_tool", "decal", "decal_images", "decal_material", "decal_ops",
                      "decal_preview", "decal_props", "decal_sources", "decal_spec", "decal_verify",
                      "input_policy", "live_target", "live_windows", "card_scene", "launch_view")) as mods:
            dt = mods["decal_tool"]
            bpy = sys.modules["bpy"]
            op = dt.ANGELO_OT_decal_place()
            op._region_uid = 42
            op.hit = (SimpleNamespace(), [0, 0, 0], [0, 0, 1])
            op.preview = None
            op._box = mock.MagicMock()

            # Different region.session_uid skips _draw cleanly without calling _box.
            bpy.context = SimpleNamespace(region=SimpleNamespace(session_uid=99, width=800, height=600))
            op._draw()
            op._box.assert_not_called()

            # Shading restore reverts MATERIAL -> SOLID on teardown.
            space = SimpleNamespace(type="VIEW_3D", shading=SimpleNamespace(type="MATERIAL"))
            area = SimpleNamespace(session_uid=7, spaces=SimpleNamespace(active=space), tag_redraw=lambda: None)
            op._handle = "h"
            op._shading_restore = (7, "SOLID")
            dt.placing[0] = 1
            bpy.types.SpaceView3D.draw_handler_remove = lambda *a: None
            op._teardown(SimpleNamespace(area=area, space_data=space, workspace=SimpleNamespace(status_text_set=lambda *a: None)))
            self.assertEqual(space.shading.type, "SOLID")
            self.assertEqual(dt.placing[0], 0)

            # Modal navigation pass-through: Ctrl+Z, Alt+LMB (emulate 3 button), NUMPAD_1, NDOF_MOTION.
            op._left_scene = lambda ctx: ""
            region = SimpleNamespace(x=0, y=0, width=800, height=600, session_uid=42)
            ctx = SimpleNamespace(
                window_manager=SimpleNamespace(keyconfigs=None),
                area=area, region=region,
                preferences=SimpleNamespace(inputs=SimpleNamespace(use_mouse_emulate_3_button=True)),
            )
            with mock.patch.object(mods["input_policy"], "overlay_passes", lambda *a: False), \
                    mock.patch.object(mods["input_policy"], "over_region", lambda *a: True):
                for ev in (
                    SimpleNamespace(type="Z", value="PRESS", ctrl=True, oskey=False, alt=False, shift=False),
                    SimpleNamespace(type="LEFTMOUSE", value="PRESS", ctrl=False, oskey=False, alt=True, shift=False),
                    SimpleNamespace(type="NUMPAD_1", value="PRESS", ctrl=False, oskey=False, alt=False, shift=False),
                    SimpleNamespace(type="NDOF_MOTION", value="NOTHING", ctrl=False, oskey=False, alt=False, shift=False),
                ):
                    self.assertEqual(op.modal(ctx, ev), {"PASS_THROUGH"}, ev.type)

    def test_light_place_tool_nav_passthrough(self):
        with mock.patch.dict(sys.modules, {"_bpy_types": None}), \
                StandIn(("light_place_tool", "light_spec", "light_system", "light_place_card",
                         "input_policy", "card_scene", "launch_view")) as mods:
            lp = mods["light_place_tool"]
            op = lp.ANGELO_OT_light_place()
            scene = SimpleNamespace(session_uid=1)
            op.scope = SimpleNamespace(scene=scene, layer_ref=lambda: SimpleNamespace())
            op._held = lambda: SimpleNamespace()
            area = SimpleNamespace(tag_redraw=lambda: None)
            region = SimpleNamespace(x=0, y=0, width=800, height=600)
            ctx = SimpleNamespace(
                window_manager=SimpleNamespace(keyconfigs=None),
                window=SimpleNamespace(scene=scene),
                scene=scene, area=area, region=region,
                preferences=SimpleNamespace(inputs=SimpleNamespace(use_mouse_emulate_3_button=True)),
            )
            with mock.patch.object(mods["input_policy"], "overlay_passes", lambda *a: False), \
                    mock.patch.object(mods["input_policy"], "over_region", lambda *a: True), \
                    mock.patch.object(mods["launch_view"], "shows", lambda *a: True):
                for ev in (
                    SimpleNamespace(type="Z", value="PRESS", ctrl=True, oskey=False, alt=False, shift=False),
                    SimpleNamespace(type="LEFTMOUSE", value="PRESS", ctrl=False, oskey=False, alt=True, shift=False),
                    SimpleNamespace(type="NUMPAD_7", value="PRESS", ctrl=False, oskey=False, alt=False, shift=False),
                    SimpleNamespace(type="NDOF_MOTION", value="NOTHING", ctrl=False, oskey=False, alt=False, shift=False),
                ):
                    self.assertEqual(op.modal(ctx, ev), {"PASS_THROUGH"}, ev.type)

    def test_pixel_art_ui_alt_lmb_passthrough_and_esc_reverts_texels(self):
        with StandIn(("pixel_art_ui", "pixel_art", "pixel_art_card", "pixel_art_cursor",
                      "pixel_art_export", "pixel_art_history", "pixel_art_ops",
                      "pixel_art_paint", "pixel_art_thumbnail", "input_policy")) as mods:
            pui = mods["pixel_art_ui"]
            pp = mods["pixel_art_paint"]
            restored = []
            closed = []
            fake_texels = SimpleNamespace(
                is_open=lambda: True,
                restore=lambda img, tile, coords: restored.append((img, tile, sorted(coords))),
            )
            pp.texels = fake_texels

            op = pui.ANGELO_OT_pixel_paint()
            ctx = SimpleNamespace(
                preferences=SimpleNamespace(inputs=SimpleNamespace(use_mouse_emulate_3_button=True)),
                window_manager=SimpleNamespace(keyconfigs=None),
                space_data=SimpleNamespace(type="VIEW_3D"),
            )
            alt_ev = SimpleNamespace(type="LEFTMOUSE", value="PRESS", alt=True, ctrl=False)
            self.assertEqual(op.invoke(ctx, alt_ev), {"PASS_THROUGH"})

            # Tracked texels revert and return CANCELLED on ESC PRESS.
            img = object()
            stroke = SimpleNamespace(image=img, close=lambda: closed.append(True),
                                     apply=lambda groups: sum(len(p) for p, _r in groups.values()))
            op._stroke, op._painted, op._space = stroke, {}, "VIEW_3D"
            op._track_apply(stroke)
            stroke.apply({0: ([(1, 2), (3, 4)], [])})
            with mock.patch.object(mods["input_policy"], "overlay_passes", lambda *a: False):
                res = op.modal(ctx, SimpleNamespace(type="ESC", value="PRESS"))
            self.assertEqual(res, {"CANCELLED"})
            self.assertEqual(restored, [(img, 0, [(1, 2), (3, 4)])])
            self.assertEqual(closed, [True])

            # LEFTMOUSE RELEASE commits and returns FINISHED without restoring.
            restored.clear()
            closed.clear()
            op._stroke, op._painted = stroke, {0: {(5, 6)}}
            with mock.patch.object(mods["input_policy"], "overlay_passes", lambda *a: False):
                res = op.modal(ctx, SimpleNamespace(type="LEFTMOUSE", value="RELEASE"))
            self.assertEqual(res, {"FINISHED"})
            self.assertEqual(restored, [])
            self.assertEqual(closed, [True])

    def test_flow_pick_ui_translates_errors_and_hides_raw_oserror_paths(self):
        with StandIn(("flow_pick_ui", "flow_host", "flow_nodes", "flow_spec")) as mods:
            fp = mods["flow_pick_ui"]
            op = fp.ANGELO_OT_flow_pick_image_file()
            op.filepath = "/secret/private/path.png"
            op.tree, op.node, op.input = "T", "N", "image"
            reports = []
            op.report = lambda kind, msg: reports.append((kind, msg))

            # OSError must NEVER leak filesystem paths.
            mods["flow_host"].library = lambda: SimpleNamespace(
                import_image=lambda _p: (_ for _ in ()).throw(PermissionError(13, "denied", "/secret/private/path.png")))
            self.assertEqual(op.execute(SimpleNamespace()), {"CANCELLED"})
            self.assertEqual(len(reports), 1)
            self.assertNotIn("/secret/private/path.png", reports[0][1])
            self.assertEqual(reports[0][1], fp.UNREADABLE_IMAGE)

            # ValueError goes through rpt_().
            reports.clear()
            mods["flow_host"].library = lambda: SimpleNamespace(
                import_image=lambda _p: (_ for _ in ()).throw(ValueError("Select a regular image file")))
            with mock.patch.object(fp, "rpt_", lambda s: "TR:" + s):
                self.assertEqual(op.execute(SimpleNamespace()), {"CANCELLED"})
            self.assertEqual(reports, [({"ERROR"}, "TR:Select a regular image file")])

    def test_bake_maps_card_targets_prefers_bound_scene_and_view_layer(self):
        with StandIn(("bake_maps_card_targets", "card_scene", "bake_cage", "bake_maps_facts")) as mods:
            bmt = mods["bake_maps_card_targets"]
            bpy = sys.modules["bpy"]
            ctx_bake = SimpleNamespace(cage_extrusion=0.0, max_ray_distance=0.0, use_cage=False, cage_object=None)
            bound_bake = SimpleNamespace(cage_extrusion=0.25, max_ray_distance=0.5, use_cage=False, cage_object=None)
            ctx_scene = SimpleNamespace(render=SimpleNamespace(bake=ctx_bake))
            bound_scene = SimpleNamespace(render=SimpleNamespace(bake=bound_bake))
            bound_layer = SimpleNamespace(depsgraph="BOUND_DG")
            ctx_layer = SimpleNamespace(depsgraph="CTX_DG")
            bpy.context = SimpleNamespace(scene=ctx_scene, view_layer=ctx_layer)

            scope = SimpleNamespace(scene=bound_scene, view_layer=lambda: bound_layer)
            card = SimpleNamespace(
                scene_scope=scope, high_to_low=True, pairs=[("Low", ["High"])], active="Low",
                objects=["Low", "High"], held=SimpleNamespace(label=str),
            )
            scene, layer = bmt._scene_and_layer(card)
            self.assertIs(scene, bound_scene)
            self.assertIs(layer, bound_layer)

            # Unbound card safely falls back to bpy.context.
            unbound = SimpleNamespace(high_to_low=True, pairs=[], active="Low", objects=["Low"])
            u_scene, u_layer = bmt._scene_and_layer(unbound)
            self.assertIs(u_scene, ctx_scene)
            self.assertIs(u_layer, ctx_layer)


if __name__ == "__main__":
    unittest.main()
