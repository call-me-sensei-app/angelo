# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Human UI reachability fixes for v2.3.0 R13 (audit-human-ui-accessibility-v230.md). No Blender."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import ast
import sys
import tempfile
import types
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))

from angelo_agent import (api_connections, canvas_rtl, chat_add_draw, chat_add_nav, chat_destinations as cd,  # noqa: E402
                          credential_binding, display_text, feature_guide, model_routes,
                          native_suggestions as suggest, rig_auto_receipt, rtl_text, ui_text, ui_tokens)
from angelo_agent.connections import ConnectionStore  # noqa: E402
from blender_stand_in import StandIn  # noqa: E402
from i18n import po, pseudo  # noqa: E402
from test_native_feature_guide import defined_operators  # noqa: E402
from test_native_grant_operators import AUDIT as GUARDED_OPERATORS  # noqa: E402
from test_native_suggestions import ui_definition  # noqa: E402


class DismissGeminiTests(unittest.TestCase):
    """B1: Dismissing Connect Gemini persists cleanly, and operator errors never kill the AI Providers modal."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = ConnectionStore(self.directory.name)

    def test_dismiss_gemini_persists_and_hides_offer(self):
        with mock.patch("angelo_agent.gemini_subscription.offerable", return_value=True):
            offers_before = [o["mode"] for o in suggest.connect_offers(self.store, {})]
            self.assertIn("gemini_subscription", offers_before)
            self.store.dismiss_native("gemini_subscription")
            reloaded = ConnectionStore(self.directory.name)
            self.assertIn("gemini_subscription", reloaded.ignored_native_modes)
            offers_after = [o["mode"] for o in suggest.connect_offers(reloaded, {})]
            self.assertNotIn("gemini_subscription", offers_after)

    def test_dismiss_operator_accepts_gemini_subscription(self):
        redraws, reports = [], []
        operator = ui_definition("ANGELO_OT_dismiss_native_suggestion", {
            "connections": lambda: self.store, "native_suggestions": suggest,
            "preferences_ui": SimpleNamespace(redraw=lambda: redraws.append(True))})
        gemini = SimpleNamespace(mode="gemini_subscription", report=lambda *args: reports.append(args))
        self.assertEqual(operator.execute(gemini, None), {'FINISHED'})
        self.assertEqual((reports, redraws), ([], [True]))
        self.assertIn("gemini_subscription", ConnectionStore(self.directory.name).ignored_native_modes)

    def test_providers_page_act_catches_runtime_error(self):
        source = (ADDON / "providers_page_host.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        act_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_act")
        modal_cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ANGELO_OT_providers_page_input")
        modal_fn = next(n for n in modal_cls.body if isinstance(n, ast.FunctionDef) and n.name == "modal")
        catches = lambda fn: any(   # noqa: E731
            isinstance(handler.type, ast.Name) and handler.type.id == "RuntimeError"
            or isinstance(handler.type, ast.Tuple) and any(isinstance(e, ast.Name) and e.id == "RuntimeError"
                                                           for e in handler.type.elts)
            for node in ast.walk(fn) if isinstance(node, ast.Try) for handler in node.handlers)
        self.assertFalse(catches(act_fn), "direct _act callers must still see grant_guard RuntimeError")
        self.assertTrue(catches(modal_fn), "modal must catch RuntimeError so a refused operator never kills it")


class PlusMenuPollTests(unittest.TestCase):
    """G3: A + menu row whose operator poll('INVOKE_DEFAULT') fails keeps the menu open and shows a clear reason."""

    def _run_dispatch(self, *, poll_ok, op_class=None, mode="EDIT_MESH", name="decals"):
        called, poll_args = [], []

        class FakeOp:
            def poll(self, exec_ctx='EXEC_DEFAULT'):
                poll_args.append(exec_ctx)
                return poll_ok

            def __call__(self, *args, **kwargs):
                called.append((args, kwargs))
                return {'FINISHED'}

        fake_bpy = types.ModuleType("bpy")
        fake_bpy.ops = SimpleNamespace(angelo=SimpleNamespace(**{name: FakeOp()}))
        fake_bpy.types = SimpleNamespace(**({f"ANGELO_OT_{name}": op_class} if op_class is not None else {}))
        popup = {"kind": "add", "rows": [{"action": "popup_add_open", "value": name,
                                          "operator": f"angelo.{name}", "properties": ()}]}
        state = {"popover": popup}
        redraws = []
        ctx = SimpleNamespace(mode=mode, area=SimpleNamespace(tag_redraw=lambda: redraws.append(True)))
        controller = SimpleNamespace(version=0)
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            chat_add_nav.dispatch(ctx, controller, state, "popup_add_open", name)
        return called, poll_args, state, popup, redraws

    def test_poll_failure_reads_poll_message_set_from_operator_class_with_invoke_default(self):
        class FakeCollisionOp:
            @classmethod
            def poll(cls, context):
                cls.poll_message_set("Scaled to nothing")
                return False

        called, poll_args, state, popup, redraws = self._run_dispatch(
            poll_ok=False, op_class=FakeCollisionOp, mode="OBJECT", name="fit_collision")
        self.assertEqual(called, [])
        self.assertEqual(poll_args, ["INVOKE_DEFAULT"])
        self.assertIn("popover", state)
        self.assertEqual(popup.get("notice"), "Scaled to nothing")
        self.assertTrue(redraws)

    def test_poll_failure_without_message_gives_fallback_notice(self):
        called, poll_args, state, popup, _ = self._run_dispatch(poll_ok=False, mode="EDIT_MESH")
        self.assertEqual(called, [])
        self.assertEqual(poll_args, ["INVOKE_DEFAULT"])
        self.assertIn("popover", state)
        self.assertIn("Object Mode", popup.get("notice", ""))
        called2, _, state2, popup2, _ = self._run_dispatch(poll_ok=False, mode="OBJECT")
        self.assertEqual(called2, [])
        self.assertIn("popover", state2)
        self.assertTrue(popup2.get("notice"))

    def test_compact_mode_bar_renders_notice_in_amber_across_top_scrolled_page_and_search(self):
        def render_bar(popup):
            drawn, carets = [], []

            class View:
                def shape(self, x, y, w, h, color, *args):
                    if w == 1.5 and color == ui_tokens.TEAL:
                        carets.append((x, y))

                def stroke(self, *args): pass
                def measure(self, text, size, shaped=True): return len(text) * 6
                def elide(self, text, width, size): return text
                def text(self, text, x, y, size, color=None, shaped=True): drawn.append((text, color))

            geometry = {"search": (10, 10, 260, 34), "attach": (), "strip_lines": 0}
            chat_add_draw._bar(View(), {"popup_hits": []}, popup, geometry, [], 300, 300)
            return drawn, carets

        notice = "Scaled to nothing"
        # Top level, scrolled Model page, and scrolled Search results all pin the refusal in amber outside scroll.
        for label, popup in (
            ("top", {"notice": notice, "query": ""}),
            ("scrolled_page", {"notice": notice, "page": "model", "scroll": 240, "query": ""}),
            ("scrolled_search", {"notice": notice, "query": "coll", "scroll": 240}),
        ):
            with self.subTest(layout=label):
                drawn, carets = render_bar(popup)
                self.assertTrue(any(text == notice and color == ui_tokens.AMBER for text, color in drawn), drawn)
                self.assertEqual(carets, [], "caret must not overlap compact notice")
        # Typing clears the refusal and restores the search query in the bar.
        search_popup = {"notice": notice, "query": "coll", "scroll": 240}
        chat_add_nav.set_query(search_popup, "colli")
        self.assertNotIn("notice", search_popup)
        drawn, carets = render_bar(search_popup)
        self.assertTrue(any(text == "colli" and color == ui_tokens.TEXT for text, color in drawn), drawn)
        self.assertTrue(carets)

    def test_reset_clears_notice(self):
        popup = {"notice": "Switch to Object Mode first", "page": "model"}
        chat_add_nav.back(popup)
        self.assertNotIn("notice", popup)


class BakeAutofocusReachTests(unittest.TestCase):
    """G4: Bake Autofocus is reachable from Angelo's + > Render menu."""

    def test_bake_autofocus_in_render_group_and_guide(self):
        self.assertEqual(cd.PARENTS.get("camera_autofocus_bake"), cd.RENDER_GROUP)
        entry = next(g for g in feature_guide.GUIDES if g.id == "camera_autofocus")
        self.assertIn("camera_autofocus_bake", entry.menu)
        self.assertIn(("Create", "Render", "Bake Autofocus"), entry.paths)


class PoseBodyReachTests(unittest.TestCase):
    """G1: Pose Body has a working invoke props dialog prefilled from role bones and a + > Rig > Pose Body row."""

    def test_pose_body_in_rig_group_guide_and_default_i18n_context(self):
        self.assertEqual(cd.PARENTS.get("rig_pose_body"), cd.RIG_GROUP)
        entry = next(g for g in feature_guide.GUIDES if g.id == "rigging")
        self.assertIn("rig_pose_body", entry.menu)
        self.assertTrue(any("Pose Body" in (step if isinstance(step, tuple) else (step,))
                            for path in entry.paths for step in path))
        _, ja_entries = po.read(ROOT / "locale/angelo/po/ja.po")
        by_key = {e.key: e.str for e in ja_entries if not e.obsolete}
        self.assertTrue(by_key.get(("", "Pose Body")), "Pose Body must be translated in default context for + > Rig")

    def test_prefill_pose_targets_unpacks_three_tuple_role_map_and_sets_world_coords(self):
        class FakeMat:
            def __matmul__(self, vec):
                return (vec[0] + 10.0, vec[1] + 20.0, vec[2] + 30.0)

        fake_obj = SimpleNamespace(
            matrix_world=FakeMat(),
            pose=SimpleNamespace(bones={
                "pelvis": SimpleNamespace(head=(0.0, 0.0, 1.0)),
                "hand.R": SimpleNamespace(head=(0.4, -0.2, 1.3)),
            }),
        )
        op = SimpleNamespace(targets=set(), hips=(0.0, 0.0, 0.0), head=(0.0, 0.0, 0.0),
                             left_hand=(0.0, 0.0, 0.0), right_hand=(0.0, 0.0, 0.0),
                             left_foot=(0.0, 0.0, 0.0), right_foot=(0.0, 0.0, 0.0))
        pose_targets = (("HIPS", "Hips", "hips"), ("HEAD", "Head", "head"),
                        ("LEFT_HAND", "LeftHand", "left_hand"), ("RIGHT_HAND", "RightHand", "right_hand"),
                        ("LEFT_FOOT", "LeftFoot", "left_foot"), ("RIGHT_FOOT", "RightFoot", "right_foot"))
        fake_body_pose = types.ModuleType("angelo_agent.body_pose")
        fake_body_pose.role_map = lambda obj: ({"Hips": "pelvis", "RightHand": "hand.R"}, object(), {})
        with mock.patch.dict(sys.modules, {"angelo_agent.body_pose": fake_body_pose}):
            rig_auto_receipt.prefill_pose_targets(op, fake_obj, pose_targets)
        self.assertEqual(op.hips, (10.0, 20.0, 31.0))
        self.assertEqual(op.right_hand, (10.4, 19.8, 31.3))
        self.assertEqual(op.targets, {"RIGHT_HAND"})

    def test_pose_body_invoke_opens_dialog_with_transformed_world_fields_and_draws_them(self):
        class FakeMat:
            def __matmul__(self, vec):
                # 90-degree Z rotation + world offset (10, 20, 30).
                return (-vec[1] + 10.0, vec[0] + 20.0, vec[2] + 30.0)

        fake_obj = SimpleNamespace(
            type='ARMATURE',
            matrix_world=FakeMat(),
            pose=SimpleNamespace(bones={
                "pelvis": SimpleNamespace(head=(0.0, 0.0, 1.0)),
                "hand.R": SimpleNamespace(head=(0.4, -0.2, 1.3)),
                "head": SimpleNamespace(head=(0.0, 0.0, 1.7)),
            }),
        )
        dialog_ops, drawn_props = [], []
        with StandIn(("rigging_ops", "body_pose")) as modules:
            ro = modules["rigging_ops"]
            bp = modules["body_pose"]
            op = ro.ANGELO_OT_pose_body()
            op.armature = ""
            op.targets = set()
            for _, _, prop in ro.POSE_TARGETS:
                setattr(op, prop, (0.0, 0.0, 0.0))
            op.pin_feet = op.limits = op.balance = True
            op.report = lambda *args: None
            op.layout = SimpleNamespace(prop=lambda target, prop: drawn_props.append((target, prop)))
            ctx = SimpleNamespace(
                active_object=fake_obj,
                window_manager=SimpleNamespace(
                    invoke_props_dialog=lambda target: (dialog_ops.append(target), {'RUNNING_MODAL'})[1]
                ),
            )
            with mock.patch.object(bp, "role_map", return_value=(
                {"Hips": "pelvis", "RightHand": "hand.R", "Head": "head"}, object(), {}
            )):
                result = op.invoke(ctx, None)
            self.assertEqual(result, {'RUNNING_MODAL'})
            self.assertEqual(dialog_ops, [op])
            self.assertEqual(op.hips, (10.0, 20.0, 31.0))
            self.assertEqual(op.right_hand, (10.2, 20.4, 31.3))
            self.assertEqual(op.head, (10.0, 20.0, 31.7))
            self.assertEqual(op.targets, {"RIGHT_HAND"})
            op.draw(ctx)
            prop_names = [prop for _, prop in drawn_props]
            self.assertIn("targets", prop_names)
            self.assertIn("right_hand", prop_names)
            self.assertNotIn("hips", prop_names)
            self.assertTrue({"pin_feet", "limits", "balance"}.issubset(prop_names))
        rigging_doc = (ROOT / "doc/angelo/rigging.rst").read_text(encoding="utf-8")
        self.assertIn("typed ``body_pose`` operation", rigging_doc)


class View3DAngeloMenuTests(unittest.TestCase):
    """G2: Face Expressions is not INTERNAL, and VIEW3D_MT_view has an Angelo submenu covering real F3 operators."""

    def test_face_card_is_not_internal(self):
        tree = ast.parse((ADDON / "face_rig_card.py").read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ANGELO_OT_face_card")
        options = next(n.value for n in cls.body if isinstance(n, ast.Assign)
                       and any(getattr(t, "id", "") == "bl_options" for t in n.targets))
        self.assertNotIn("INTERNAL", ast.literal_eval(options))

    def test_view3d_angelo_menu_f3_entries_are_real_unguarded_and_open_expected_surfaces(self):
        with StandIn(("view3d_angelo_menu", "splat_mesh", "face_rig_card", "face_rig_live")) as modules:
            import bpy
            menu_mod = modules["view3d_angelo_menu"]
            splat_mod = modules["splat_mesh"]
            face_card_mod = modules["face_rig_card"]
            live_mod = modules["face_rig_live"]
            defined = defined_operators()
            for idname in defined:
                if "." in idname:
                    group, name = idname.split(".", 1)
                    setattr(bpy.types, f"{group.upper()}_OT_{name}", object)
            by_idname = {cls.bl_idname: cls for cls in menu_mod.CLASSES}

            # Traverse the menu tree as Blender's F3 menu search does (with Developer Extras off).
            collected = []

            def collect(menu_cls):
                entries = []

                class FakeLayout:
                    operator_context = 'INVOKE_DEFAULT'

                    def separator(self): pass

                    def menu(self, child_id):
                        collect(by_idname[child_id])

                    def operator(self, idname, text="", translate=True):
                        props = SimpleNamespace()
                        entries.append((idname, text, props))
                        return props

                inst = menu_cls()
                inst.layout = FakeLayout()
                inst.draw(SimpleNamespace())
                collected.extend(entries)

            live_mod._state["receiver"] = None
            collect(menu_mod.ANGELO_MT_view3d_tools)
            ops_collected = {idname for idname, _, _ in collected}
            unknown = sorted(op for op in ops_collected if op not in defined)
            self.assertEqual(unknown, [], "Unregistered / misspelled operator IDs in view3d_angelo_menu.py")
            # F3 invokes menu items through menu_search_exec_fn (no native button ticket), so no guarded
            # grant operator may be placed directly in the submenu.
            guarded_in_menu = sorted(op for op in ops_collected if op in GUARDED_OPERATORS)
            self.assertEqual(guarded_in_menu, [], "Guarded grant operators in View > Angelo fail from F3")
            required = {
                "angelo.anime_card", "angelo.hand_grab_card", "angelo.shape_key_card",
                "angelo.helper_wheel", "angelo.pixel_art", "angelo.flesh",
                "angelo.ai_motion", "angelo.ai_inbetween", "angelo.face_card",
                "angelo.face_markers", "angelo.face_expressions", "angelo.face_controls",
                "angelo.face_capture", "angelo.face_live_record",
                "angelo.scatter", "angelo.camera_look", "angelo.camera_autofocus", "angelo.camera_autofocus_bake",
                "angelo.sky", "angelo.light_rig", "angelo.light_place", "angelo.light_list",
                "angelo.detail_card", "angelo.detail_panels", "angelo.detail_cables",
                "angelo.detail_pieces", "angelo.detail_kit", "angelo.decals",
                "angelo.uv_layout", "angelo.skeleton_check", "angelo.splat_to_mesh",
                "angelo.export_splat_ply", "angelo.fit_collision", "angelo.shape_cut",
                "angelo.pose_body", "angelo.auto_rig", "angelo.bake_maps", "angelo.retopology",
                "angelo.learn", "angelo.learn_coach",
            }
            self.assertEqual(sorted(required - ops_collected), [], "Missing documented F3 operators")

            # F3 routes Markers Look Right & Live Face Capture through angelo.face_card (unguarded).
            by_label = {text: (idname, props) for idname, text, props in collected if text}
            self.assertEqual(by_label["Markers Look Right"][0], "angelo.face_card")
            self.assertEqual(by_label["Live Face Capture"][0], "angelo.face_card")
            self.assertEqual(by_label["Record Live Face"][0], "angelo.face_live_record")
            self.assertEqual(by_label["Record Live Face"][1].action, "START")

            # Activating Face Expressions from F3 (no grant ticket) opens the card cleanly.
            requested = []
            fake_head = SimpleNamespace(type="MESH", name="Head")
            fake_scope = SimpleNamespace(active=lambda: fake_head, selected=lambda: [fake_head], take=lambda objs: None)
            card_host_stub = SimpleNamespace(
                is_active=lambda kind: False,
                request=lambda card, scope=None: requested.append((card, scope)),
                pump=lambda fn: None,
            )
            card_scene_stub = SimpleNamespace(resolve=lambda ctx: fake_scope, Refused=RuntimeError)
            with mock.patch.dict(sys.modules, {
                "angelo_agent.card_host": card_host_stub,
                "angelo_agent.card_scene": card_scene_stub,
            }):
                with mock.patch.object(face_card_mod.fb, "face_of_object", return_value=fake_head), \
                        mock.patch.object(face_card_mod, "FaceCard", side_effect=lambda f, p: ("FaceCard", f, p)):
                    fc_op = face_card_mod.ANGELO_OT_face_card()
                    fc_op.report = lambda *args: None
                    self.assertEqual(fc_op.execute(SimpleNamespace()), {"FINISHED"})
            self.assertEqual(len(requested), 1)
            self.assertEqual(requested[0][0], ("FaceCard", fake_head, []))

            # Selecting Export Splats (.ply) from F3 opens the file browser with a .ply path.
            splat_attrs = {"radiance:base": object(), "scale": object()}
            splat_obj = SimpleNamespace(type="POINTCLOUD", name="SceneCloud",
                                        data=SimpleNamespace(attributes=splat_attrs))
            file_ops = []
            splat_ctx = SimpleNamespace(
                active_object=splat_obj,
                window_manager=SimpleNamespace(fileselect_add=lambda target: file_ops.append(target)),
            )
            bpy.data.filepath = "/tmp/demo.blend"
            self.assertTrue(splat_mod.ANGELO_OT_export_splat_ply.poll(splat_ctx))
            export_op = splat_mod.ANGELO_OT_export_splat_ply()
            export_op.filepath = ""
            self.assertEqual(export_op.invoke(splat_ctx, None), {'RUNNING_MODAL'})
            self.assertEqual(file_ops, [export_op])
            self.assertTrue(export_op.filepath.endswith("SceneCloud.ply"), export_op.filepath)

        face_doc = (ROOT / "doc/angelo/face_expressions.rst").read_text(encoding="utf-8")
        self.assertIn("View --> Angelo --> Rig --> Face Expressions", face_doc)
        self.assertIn("Stop and Key", face_doc)

    def test_learn_and_coach_operators_are_not_internal_and_hook_chat_menu(self):
        source = (ADDON / "learn_ui.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        for cls_name in ("ANGELO_OT_learn", "ANGELO_OT_learn_coach"):
            cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls_name)
            options = next((n.value for n in cls.body if isinstance(n, ast.Assign)
                            and any(getattr(t, "id", "") == "bl_options" for t in n.targets)), None)
            if options is not None:
                self.assertNotIn("INTERNAL", ast.literal_eval(options), cls_name)
        self.assertIn("ANGELO_MT_chat", source)
        self.assertIn("_draw_chat_menu", source)


class KeyRefusalTranslationTests(unittest.TestCase):
    """G6: Key refusals in credential_binding and api_connections are translatable Text and rendered via shown()."""

    def setUp(self):
        saved = dict(ui_text._pgettext)
        for kind in ("iface", "tip", "rpt"):
            ui_text._pgettext[kind] = lambda message, context=None: pseudo.pseudo(message)
        self.addCleanup(lambda: (ui_text._pgettext.clear(), ui_text._pgettext.update(saved)))

    def test_credential_binding_refusals_translate_via_shown(self):
        cases = (
            ("sk-regular-key", {"mode": "minimax_plan"}),
            ("sk-cp-1234567890", {"mode": "minimax_api"}),
            ("sk-ant-1234567890", {"mode": "codex_api"}),
            ("sk-ant-1234567890", {"route": {"kind": "personal_server", "destination": "http://127.0.0.1:8000"}}),
        )
        for secret, kwargs in cases:
            with self.subTest(secret=secret, kwargs=kwargs):
                with self.assertRaises(ValueError) as ctx:
                    credential_binding.check_issuer_mismatch(secret, **kwargs)
                self.assertIsInstance(ctx.exception.args[0], display_text.Text)
                self.assertIn("Key rejected:", str(ctx.exception))
                self.assertIn("\u27e6", display_text.shown(ctx.exception.args[0]))

    def test_plan_entitlement_and_http_401_403_refusals_translate_and_redact_secrets(self):
        with self.assertRaises(api_connections.ConnectionCheckError) as ctx:
            api_connections._verify_plan_entitlement("minimax_plan", {"base_resp": {"status_code": 1}})
        self.assertIsInstance(ctx.exception.args[0], display_text.Text)
        self.assertIn("\u27e6", display_text.shown(ctx.exception.args[0]))
        for code in (401, 403):
            err = urllib.error.HTTPError("https://api.example/v1", code, "err", {}, None)
            with mock.patch("urllib.request.build_opener") as build:
                build.return_value.open.side_effect = err
                with self.assertRaises(api_connections.ConnectionCheckError) as hctx:
                    api_connections.read_probe(SimpleNamespace(full_url="https://api.example/v1"))
            msg = api_connections._check_message(hctx.exception, "secret-token-123")
            self.assertIsInstance(msg, display_text.Text)
            self.assertIn("\u27e6", display_text.shown(msg))
        leaked = ValueError(display_text.Text("Bad key secret-token-123"))
        redacted = api_connections._check_message(leaked, "secret-token-123")
        self.assertNotIn("secret-token-123", redacted)
        self.assertIn("[REDACTED]", redacted)

    def test_providers_sheet_uses_shown_for_key_refusal(self):
        source = (ADDON / "providers_sheet.py").read_text(encoding="utf-8")
        self.assertIn("display_text.shown(error.args[0])", source)


class ModelRoutesDisplayTests(unittest.TestCase):
    """G7: Media Studio model route badge translates and price precedes account name in LTR and Arabic RTL."""

    def test_picker_description_puts_price_before_account(self):
        model = {"connection": "c1", "mode": "seedream_api", "id": "dola-seedream-5-5-261028",
                 "account": "Very Long Studio Account Name"}
        state = {"kind": "IMAGE", "aspect": "1:1", "resolution": "2K", "references": ()}
        desc = model_routes.picker_description(model, state)
        self.assertEqual(desc, "BytePlus · direct · ≈ $0.04 · Very Long Studio Account Name")

    def test_picker_description_keeps_price_visible_when_elided_at_328px_in_arabic(self):
        _, entries = po.read(ROOT / "locale/angelo/po/ar.po")
        ar_map = {e.key: e.str for e in entries if not e.obsolete and e.str}
        saved = dict(ui_text._pgettext)
        ui_text._pgettext["iface"] = lambda msg, context=None: ar_map.get((context or "", msg), msg)
        try:
            account = "حساب الاستوديو الطويل جداً للإنتاج السينمائي المتقدم"
            model = {"connection": "c1", "mode": "seedream_api", "id": "dola-seedream-5-5-261028",
                     "account": account}
            state = {"kind": "IMAGE", "aspect": "1:1", "resolution": "2K", "references": ()}
            desc = model_routes.picker_description(model, state)
            measure = lambda text: len(text) * 6.5
            drawn = []
            with StandIn(("studio", "studio_draw")) as modules:
                sd = modules["studio_draw"]
                canvas_stub = SimpleNamespace(
                    shape=lambda *a, **k: None,
                    icon=lambda *a, **k: None,
                    elide=lambda text, max_w, size: canvas_rtl.elide(text, measure, max_w),
                    text=lambda text, x, y, size, color=None: drawn.append((text, size)),
                )
                with mock.patch.object(sd, "canvas", canvas_stub):
                    popup_state = {
                        "popover": {
                            "title": "Model",
                            "anchor": (20, 380),
                            "entries": [{"label": "Seedream 5.5", "value": "m1", "description": desc}],
                        }
                    }
                    sd.popup(popup_state, 400, 400)
            rendered = next(text for text, size in drawn if size == 11)
            self.assertGreater(measure(desc), 328 - 32, "long Arabic account must overflow the 296px row")
            self.assertLessEqual(measure(rendered), 328 - 32)
            # Visual rendered row retains BytePlus, complete price, and ellipsis.
            self.assertIn("BytePlus", rendered)
            self.assertIn("0.04$", rendered)
            self.assertIn("≈", rendered)
            self.assertIn("…", rendered)
            # Logical-order decode proves the account prefix is retained and the account tail is truncated.
            full_logical, _ = rtl_text.logical_for_cut(desc)
            clipped_logical, _ = rtl_text.logical_for_cut(rendered)
            self.assertIn("حساب الاستوديو", full_logical)
            self.assertIn("المتقدم", full_logical)
            self.assertIn("≈ $0.04", clipped_logical)
            self.assertIn("حساب الاستوديو", clipped_logical)
            self.assertNotIn("المتقدم", clipped_logical)
        finally:
            ui_text._pgettext.clear()
            ui_text._pgettext.update(saved)

    def test_route_label_translates_without_leaking_to_catalog_metadata(self):
        saved = dict(ui_text._pgettext)
        for kind in ("iface", "tip", "rpt"):
            ui_text._pgettext[kind] = lambda message, context=None: pseudo.pseudo(message)
        try:
            self.assertIn("\u27e6", model_routes.route_label("seedream_api"))
            self.assertIn("\u27e6", model_routes.route_label("fal_team"))
            meta = model_routes.catalog_metadata({"mode": "seedream_api", "id": "dola-seedream-5-5-261028"})
            self.assertNotIn("\u27e6", meta["route_label"])
            self.assertEqual(meta["route_label"], "BytePlus · direct")
        finally:
            ui_text._pgettext.clear()
            ui_text._pgettext.update(saved)


class WindowsHiddenWindowDocTests(unittest.TestCase):
    """G8: CHANGELOG, release_notes.json and external_mcp.rst explain how to bring up a hidden Windows session."""

    def test_docs_mention_opening_from_start_menu(self):
        phrase = "opening Angelo again from the Start menu"
        self.assertIn(phrase, (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
        self.assertIn(phrase, (ADDON / "assets/release_notes.json").read_text(encoding="utf-8"))
        self.assertIn(phrase, (ROOT / "doc/angelo/external_mcp.rst").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
