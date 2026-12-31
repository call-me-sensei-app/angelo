# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wave 3 Localized Native UI Cards (Anime & Stylized, Hand Grab, Shape Key Toolkit): host tests without Blender.

Covers all three non-modal corner cards across LTR (en_US) and RTL (ar_EG) at UI scales 1.0 and 2.0:
layout bounds, RTL corner mirroring, fold/expand & subject-overlap auto-fold, empty/partial selection
guards, Cycles EEVEE-only shader warning, every control and action state transition, error/status
notices, scene-switch refusal (``card_scene``), clearance lookup, 4-band cel ramp generation, custom
vector glyphs, and operator metadata.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import contextlib
import importlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    anime_card,
    card_host_input,
    card_kit as kit,
    card_scene,
    hand_grab_card,
    shape_key_card,
    ui_text,
    w3_card_glyphs,
)


class FakeView:
    """Measuring surface matching ``chat_view``: deterministic half-em width, greedy space wrap."""

    _font = _mono = 0

    def measure(self, text, size, font=None):
        return len(str(text)) * size * 0.5

    def wrap(self, value, width, size, font):
        rows, line = [], ""
        for word in str(value).split():
            candidate = (line + " " + word).strip()
            if line and self.measure(candidate, size) > width:
                rows.append((line, None))
                line = word
            else:
                line = candidate
        return rows + [(line, None)]


class FakeHost:
    def __init__(self, scene=None):
        self.closed = []
        self.redraws = 0
        self._scene = scene

    def window(self):
        return SimpleNamespace(scene=self._scene) if self._scene is not None else None

    def close(self, how="done"):
        self.closed.append(how)

    def redraw(self):
        self.redraws += 1


class FakeAnimeSource:
    def __init__(self, **overrides):
        params = dict(names=("Hero", "Hair"), engine="BLENDER_EEVEE")
        params.update(overrides)
        self.state = anime_card.Snapshot(**params)
        self.calls = []
        self.reply = (True, "Applied")

    def snapshot(self):
        return self.state

    def apply(self, action, options, host):
        self.calls.append((action, dict(options)))
        return self.reply


class FakeHandGrabSource:
    def __init__(self, **overrides):
        params = dict(armature="HeroRig", props=("Sword",), frame_start=1, frame_end=48)
        params.update(overrides)
        self.state = hand_grab_card.Snapshot(**params)
        self.calls = []
        self.reply = (True, "Wrapped 5 digits · max penetration 0.000 mm")

    def snapshot(self):
        return self.state

    def apply(self, options, host):
        self.calls.append(dict(options))
        return self.reply


class FakeShapeKeySource:
    def __init__(self, **overrides):
        params = dict(
            active_name="Body",
            target_names=("Jacket", "Shirt"),
            key_count=58,
            categories=(("ARKIT", 52), ("CORRECTIVE", 4), ("OTHER", 2)),
            driven_count=12,
            locked_count=2,
        )
        params.update(overrides)
        self.state = shape_key_card.Snapshot(**params)
        self.calls = []
        self.reply = (True, "Done")

    def snapshot(self):
        return self.state

    def apply(self, action, options, host):
        self.calls.append((action, dict(options)))
        return self.reply


def _hits(plan):
    return {hit[1] for hit in plan.hits}


def _hit_pairs(plan):
    return {(hit[1], hit[2]) for hit in plan.hits}


def _notices(plan):
    found = []
    for op in plan.ops:
        if op[0] == "kit" and len(op) > 1 and op[1] == "notice":
            for item in op[2:]:
                if isinstance(item, dict) and "kind" in item:
                    found.append((item.get("kind", ""), item.get("title", ""), item.get("body", "")))
    return found


def _hit_rect(plan, action):
    return next(rect for rect, act, _val in plan.hits if act == action)


@contextlib.contextmanager
def _patch_locale(code):
    rtl_on = code.split("_")[0] in ui_text.RTL_LANGUAGES
    with patch.object(ui_text, "language", return_value=code), patch.object(ui_text, "is_rtl", return_value=rtl_on):
        yield


class CommonCornerCardTests(unittest.TestCase):
    """All three Wave 3 cards share non-modal corner geometry, LTR/RTL mirroring, and fold contracts."""

    def _make_card(self, name):
        if name == "anime":
            return anime_card.AnimeCard(FakeAnimeSource(engine="CYCLES"))
        if name == "hand_grab":
            return hand_grab_card.HandGrabCard(FakeHandGrabSource())
        return shape_key_card.ShapeKeyCard(FakeShapeKeySource())

    def test_ltr_and_rtl_layout_at_scales_1_and_2(self):
        for name in ("anime", "hand_grab", "shape_keys"):
            sample = self._make_card(name)
            self.assertFalse(sample.modal, name)
            self.assertFalse(sample.outside_dismisses, name)
            self.assertEqual(sample.cancel_action, "done", name)
            self.assertEqual(sample.drag_action, "move", name)
            for scale in (1.0, 2.0):
                region_w, region_h = int(1600 * scale), int(960 * scale)
                with _patch_locale("en_US"):
                    ltr = self._make_card(name).layout(FakeView(), region_w, region_h, scale, kit.UiState())
                with _patch_locale("ar_EG"):
                    rtl = self._make_card(name).layout(FakeView(), region_w, region_h, scale, kit.UiState())
                for label, plan in (("LTR", ltr), ("RTL", rtl)):
                    x, y, w, h = plan.card
                    with self.subTest(card=name, scale=scale, dir=label):
                        self.assertGreaterEqual(x, 0)
                        self.assertGreaterEqual(y, 0)
                        self.assertLessEqual(x + w, region_w + 1)
                        self.assertLessEqual(y + h, region_h + 1)
                        self.assertGreater(w, 100 * scale)
                        self.assertGreater(h, 100 * scale)
                        for rect, action, _val in plan.hits:
                            rx, ry, rw, rh = rect
                            self.assertGreater(rw, 0, action)
                            self.assertGreater(rh, 0, action)
                # Corner card stays in its viewport corner in both directions, while card_host_input
                # mirrors every control about the card's own rectangle in RTL (card_room.axis).
                self.assertEqual(ltr.card[0], rtl.card[0], (name, scale))
                with _patch_locale("en_US"):
                    ltr_axis = card_host_input.mirror_axis(ltr)
                    ltr_drawn = {a: r for r, a, _v in card_host_input.drawn_hits(ltr.hits, ltr_axis)}
                with _patch_locale("ar_EG"):
                    rtl_axis = card_host_input.mirror_axis(rtl)
                    rtl_drawn = {a: r for r, a, _v in card_host_input.drawn_hits(rtl.hits, rtl_axis)}
                self.assertIsNone(ltr_axis)
                self.assertIsNotNone(rtl_axis)
                mid_x = ltr.card[0] + ltr.card[2] * 0.5
                self.assertGreater(ltr_drawn["done"][0], mid_x, (name, scale))
                self.assertLess(rtl_drawn["done"][0], mid_x, (name, scale))

    def test_manual_fold_and_auto_fold_in_ltr_and_rtl(self):
        for name in ("anime", "hand_grab", "shape_keys"):
            for locale in ("en_US", "ar_EG"):
                card = self._make_card(name)
                host = FakeHost()
                with _patch_locale(locale):
                    expanded = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
                    v0 = card.version()
                    card.act("collapse", None, host)
                    v1 = card.version()
                    self.assertNotEqual(v0, v1, (name, locale))
                    self.assertTrue(card.fold.folded)
                    folded = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
                    self.assertLess(folded.card[3], expanded.card[3], (name, locale))
                    self.assertTrue({"collapse", "done"} <= _hits(folded), (name, locale))
                    # Folded title bar binds drag/click to expand.
                    self.assertTrue(any(act == "move" for act, _val in _hit_pairs(folded)), (name, locale))
                    card.act("expand", None, host)
                    self.assertFalse(card.fold.folded)

        # Auto-fold when the active subject target covers > FOLD_SHARE (25%) in every corner.
        # screen tuple is (keep_clear_rects, target_rect, edges) in a compact viewport.
        overlap_screen = ((), (0.0, 0.0, 760.0, 580.0), (0, 0, 0))
        for name, card in (
            ("anime", anime_card.AnimeCard(FakeAnimeSource(keep_clear=overlap_screen))),
            ("hand_grab", hand_grab_card.HandGrabCard(FakeHandGrabSource(keep_clear=overlap_screen))),
            ("shape_keys", shape_key_card.ShapeKeyCard(FakeShapeKeySource(keep_clear=overlap_screen))),
        ):
            with _patch_locale("en_US"):
                card.layout(FakeView(), 760, 580, 1.0, kit.UiState())
            self.assertTrue(card.fold.folded, f"{name} should auto-fold when overlapping subject")

    def test_scene_switch_refuses_only_scene_actions(self):
        scene_a = SimpleNamespace(name="SceneA")
        scene_b = SimpleNamespace(name="SceneB")
        host_a, host_b = FakeHost(scene=scene_a), FakeHost(scene=scene_b)
        for card, mutating, safe in (
            (anime_card.AnimeCard(FakeAnimeSource()), "apply_cel", "style"),
            (hand_grab_card.HandGrabCard(FakeHandGrabSource()), "apply", "side"),
            (shape_key_card.ShapeKeyCard(FakeShapeKeySource()), "cleanup", "preview_cleanup"),
        ):
            card.opened_scene = lambda s=scene_a: s
            self.assertTrue(card_scene.refused(card, mutating, host_b))
            self.assertTrue(card.error)
            card.error = ""
            self.assertFalse(card_scene.refused(card, mutating, host_a))
            self.assertFalse(card_scene.refused(card, safe, host_b))
            self.assertFalse(card_scene.refused(card, "done", host_b))
            self.assertFalse(card_scene.refused(card, "collapse", host_b))


class AnimeCardTests(unittest.TestCase):
    def test_cycles_warning_tracks_engine_and_style(self):
        source = FakeAnimeSource(engine="CYCLES")
        card = anime_card.AnimeCard(source)
        host = FakeHost()
        with _patch_locale("en_US"):
            # Default NPR_LIGHT on Cycles -> non-blocking warning banner present.
            self.assertEqual(card.style, "NPR_LIGHT")
            plan = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
            self.assertTrue(any(kind == "warn" and "EEVEE-only shader nodes" in (t + b) for kind, t, b in _notices(plan)))

            # EEVEE_CEL on Cycles -> warning still present.
            card.act("style", "EEVEE_CEL", host)
            plan = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
            self.assertTrue(any(kind == "warn" and "EEVEE-only shader nodes" in (t + b) for kind, t, b in _notices(plan)))

            # CYCLES_TOON on Cycles -> warning clears.
            card.act("style", "CYCLES_TOON", host)
            plan = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
            self.assertFalse(any(kind == "warn" for kind, _t, _b in _notices(plan)))

            # NPR_LIGHT on EEVEE -> no warning.
            source.state = anime_card.Snapshot(names=("Hero",), engine="BLENDER_EEVEE")
            card.act("style", "NPR_LIGHT", host)
            plan = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
            self.assertFalse(any(kind == "warn" for kind, _t, _b in _notices(plan)))

    def test_empty_selection_disables_mesh_only_actions(self):
        card = anime_card.AnimeCard(FakeAnimeSource(names=()))
        with _patch_locale("en_US"):
            hits = _hits(card.layout(FakeView(), 1600, 900, 1.0, kit.UiState()))
        self.assertNotIn("apply_cel", hits)
        self.assertNotIn("apply_outline", hits)
        self.assertNotIn("apply_normals", hits)
        self.assertTrue({"add_lineart", "add_hair", "add_lighting", "done"} <= hits)

    def test_all_controls_and_error_banner_state_machine(self):
        source = FakeAnimeSource()
        card = anime_card.AnimeCard(source)
        host = FakeHost()

        # Choice popover closes before card dismisses.
        card.act("choice_open", "style", host)
        self.assertEqual(card.open_choice, "style")
        card.act("done", None, host)
        self.assertIsNone(card.open_choice)
        self.assertEqual(host.closed, [])

        card.act("style", "CYCLES_TOON", host)
        card.act("bands", 4, host)
        card.act("outline", "bold", host)
        card.act("normals_mode", "bake", host)
        for action in ("apply_cel", "apply_outline", "apply_normals", "add_lineart", "add_hair", "add_lighting"):
            card.act(action, None, host)

        self.assertEqual([call[0] for call in source.calls],
                         ["apply_cel", "apply_outline", "apply_normals", "add_lineart", "add_hair", "add_lighting"])
        self.assertEqual(source.calls[0][1], {
            "style": "CYCLES_TOON", "bands": 4, "thickness": 0.016, "apply_bake": True,
        })
        self.assertEqual(card.status, ("success", "Applied", ""))   # The card kit's (kind, title, body).
        self.assertEqual(card.error, "")

        # Error state replaces success notice and draws in layout.
        source.reply = (False, "Leave Edit Mode on Hero first")
        card.act("apply_cel", None, host)
        self.assertEqual(card.error, "Leave Edit Mode on Hero first")
        self.assertIsNone(card.status)
        with _patch_locale("en_US"):
            plan = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
            self.assertTrue(any(kind == "error" and "Leave Edit Mode on Hero first" in (t + b)
                                for kind, t, b in _notices(plan)))

        card.act("done", None, host)
        self.assertEqual(host.closed, ["done"])

    def test_cel_ramp_stops_support_2_3_and_4_bands(self):
        fake_bpy = SimpleNamespace()
        fake_mathutils = SimpleNamespace(Vector=object, Matrix=object, Euler=object)
        saved = sys.modules.pop("angelo_agent.action_anime_shaders", None)
        try:
            with patch.dict(sys.modules, {"bpy": fake_bpy, "mathutils": fake_mathutils}):
                shaders = importlib.import_module("angelo_agent.action_anime_shaders")
                base = (0.9, 0.8, 0.7, 1.0)
                shadow = (0.4, 0.3, 0.4, 1.0)
                hi = (1.0, 0.98, 0.95, 1.0)
                for bands, soft, expected_stops in ((2, 0.0, 2), (3, 0.0, 3), (4, 0.0, 4),
                                                    (2, 0.02, 2), (3, 0.02, 4), (4, 0.02, 6)):
                    params = {
                        "bands": bands, "shadow_threshold": 0.45, "shadow_softness": soft,
                        "highlight_threshold": 0.85, "highlight_softness": soft,
                    }
                    interp, stops = shaders._cel_ramp_stops(params, base, shadow, hi)
                    self.assertEqual(interp, "CONSTANT" if soft == 0.0 else "LINEAR")
                    self.assertEqual(len(stops), expected_stops)
                    positions = [pos for pos, _col in stops]
                    self.assertEqual(positions, sorted(positions))
        finally:
            sys.modules.pop("angelo_agent.action_anime_shaders", None)
            if saved is not None:
                sys.modules["angelo_agent.action_anime_shaders"] = saved


class HandGrabCardTests(unittest.TestCase):
    def test_missing_armature_and_missing_prop_prompts(self):
        # No armature -> Apply disabled, friendly prompt notice shown.
        card = hand_grab_card.HandGrabCard(FakeHandGrabSource(armature="", props=()))
        with _patch_locale("en_US"):
            plan = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
        self.assertNotIn("apply", _hits(plan))
        self.assertTrue(any(kind == "info" and "Select a character armature" in (t + b)
                            for kind, t, b in _notices(plan)))

        # Armature without prop -> disabled in WRAP, enabled in RELEASE!
        source = FakeHandGrabSource(armature="HeroRig", props=())
        card = hand_grab_card.HandGrabCard(source)
        host = FakeHost()
        with _patch_locale("en_US"):
            plan = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
        self.assertNotIn("apply", _hits(plan))
        self.assertTrue(any(kind == "info" and "HeroRig" in (t + b) for kind, t, b in _notices(plan)))

        card.act("mode", "RELEASE", host)
        with _patch_locale("en_US"):
            plan = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
        self.assertIn("apply", _hits(plan))
        self.assertNotIn("thumb_opposition", _hits(plan))

    def test_options_and_apply_dispatch(self):
        source = FakeHandGrabSource()
        card = hand_grab_card.HandGrabCard(source)
        host = FakeHost()

        card.act("side", "RIGHT", host)
        card.act("mode", "RESOLVE", host)
        card.act("clearance", "4mm", host)
        card.act("thumb_opposition", None, host)   # True -> False -> SURFACE
        card.act("multi_frame", None, host)        # False -> True
        card.act("apply", None, host)

        self.assertEqual(source.calls, [{
            "side": "RIGHT",
            "mode": "RESOLVE",
            "clearance_mm": 4.0,
            "grip_style": "SURFACE",
            "multi_frame": True,
        }])
        self.assertEqual((len(card.status), card.status[0], card.status[2]), (3, "success", ""))
        self.assertIn("0.000 mm", card.status[1])

        # Flush clearance preset maps to 0.0 and thumb opposition on maps to AUTO.
        card.act("clearance", "flush", host)
        card.act("thumb_opposition", None, host)
        card.act("apply", None, host)
        self.assertEqual(source.calls[-1]["clearance_mm"], 0.0)
        self.assertEqual(source.calls[-1]["grip_style"], "AUTO")

        # Failure notice path.
        source.reply = (False, "No hand bones found")
        card.act("apply", None, host)
        self.assertEqual(card.error, "No hand bones found")
        self.assertIsNone(card.status)

    def test_a_mesh_problem_disables_apply_and_says_why(self):
        # The operator would refuse (no mesh, or several, deformed by the armature): Apply is off, the reason shown.
        card = hand_grab_card.HandGrabCard(FakeHandGrabSource(problem="Several meshes are deformed by HeroRig"))
        with _patch_locale("en_US"):
            plan = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
        self.assertNotIn("apply", _hits(plan))
        self.assertIn("Several meshes", card._subtitle(card.source.snapshot()))
        card.act("mode", "RELEASE", FakeHost())
        with _patch_locale("en_US"):
            self.assertNotIn("apply", _hits(card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())))

    def test_clearance_presets_mapping(self):
        # The presets are the millimetres their labels say (the operator converts them per hand: clearance_mm).
        self.assertEqual(hand_grab_card.clearance_mm("flush"), 0.0)
        self.assertEqual(hand_grab_card.clearance_mm("1mm"), 1.0)
        self.assertEqual(hand_grab_card.clearance_mm("2mm"), 2.0)
        self.assertEqual(hand_grab_card.clearance_mm("4mm"), 4.0)


class ShapeKeyCardTests(unittest.TestCase):
    def test_empty_mesh_and_zero_keys_disable_controls(self):
        empty = shape_key_card.ShapeKeyCard(FakeShapeKeySource(active_name="", target_names=(), key_count=0, categories=()))
        with _patch_locale("en_US"):
            hits = _hits(empty.layout(FakeView(), 1600, 900, 1.0, kit.UiState()))
        for disabled in ("sync", "preview_cleanup", "cleanup", "sort", "zero_all", "save_preset", "load_preset"):
            self.assertNotIn(disabled, hits)
        self.assertIn("done", hits)

        # Mesh with 0 keys + target selected: LINK disabled, UNLINK allowed.
        no_keys = shape_key_card.ShapeKeyCard(FakeShapeKeySource(active_name="Body", target_names=("Coat",), key_count=0, categories=()))
        host = FakeHost()
        with _patch_locale("en_US"):
            self.assertNotIn("sync", _hits(no_keys.layout(FakeView(), 1600, 900, 1.0, kit.UiState())))
        no_keys.act("sync_mode", "UNLINK", host)
        with _patch_locale("en_US"):
            self.assertIn("sync", _hits(no_keys.layout(FakeView(), 1600, 900, 1.0, kit.UiState())))

    def test_sync_cleanup_preview_sort_batch_and_presets(self):
        source = FakeShapeKeySource()
        card = shape_key_card.ShapeKeyCard(source)
        host = FakeHost()

        # Preview cleanup sets info notice; cleanup sets success notice.
        source.reply = (True, "Preview: 3 removable (2 empty, 0 duplicate, 1 broken drivers), 12 protected")
        card.act("preview_cleanup", None, host)
        self.assertEqual((len(card.status), card.status[0], card.status[2]), (3, "info", ""))
        self.assertIn("3 removable", card.status[1])

        source.reply = (True, "Cleaned up Body")
        card.act("cleanup", None, host)
        self.assertEqual(card.status, ("success", "Cleaned up Body", ""))

        # Disabling all 3 cleanup checkboxes disables preview_cleanup and cleanup, keeps sort.
        card.act("remove_empty", None, host)           # True -> False
        card.act("remove_broken_drivers", None, host)  # True -> False
        with _patch_locale("en_US"):
            hits = _hits(card.layout(FakeView(), 1600, 900, 1.0, kit.UiState()))
        self.assertNotIn("preview_cleanup", hits)
        self.assertNotIn("cleanup", hits)
        self.assertIn("sort", hits)

        # Sync, sort, zero_all, save_preset, load_preset dispatch cleanly.
        card.act("sync_mode", "COPY_VALUES", host)
        for action in ("sync", "sort", "zero_all", "save_preset", "load_preset"):
            card.act(action, None, host)
        self.assertEqual([c[0] for c in source.calls[-5:]],
                         ["sync", "sort", "zero_all", "save_preset", "load_preset"])
        self.assertEqual(source.calls[-5][1]["sync_mode"], "COPY_VALUES")

        # Category summary helper.
        with _patch_locale("en_US"):
            summary = shape_key_card.category_summary((("ARKIT", 52), ("CORRECTIVE", 4), ("OTHER", 0)))
        self.assertIn("ARKit 52", summary)
        self.assertIn("Corrective 4", summary)
        self.assertNotIn("Other", summary)


class GlyphAndOperatorContractTests(unittest.TestCase):
    def test_custom_vector_glyphs_draw_distinct_shapes(self):
        recorded = {}
        for glyph in ("anime_style", "hand_grab", "shape_keys"):
            ops = []
            view = SimpleNamespace(
                shape=lambda *a, **k: ops.append(("shape", a[:4])),
                stroke=lambda *a, **k: ops.append(("stroke", a[:4])),
            )
            self.assertTrue(w3_card_glyphs.draw_tile(view, glyph, 10.0, 20.0))
            self.assertGreaterEqual(len(ops), 4, glyph)
            recorded[glyph] = tuple(ops)
        self.assertEqual(len(set(recorded.values())), 3)
        self.assertFalse(w3_card_glyphs.draw_tile(view, "unknown_glyph", 0.0, 0.0))

    def test_wave3_operators_declare_register_undo_label_and_description(self):
        expected = {
            "anime_ui.py": {"ANGELO_OT_anime_card": ("angelo.anime_card", {"REGISTER"})},
            "hand_grab_ui.py": {"ANGELO_OT_hand_grab_card": ("angelo.hand_grab_card", {"REGISTER"})},
            "shape_key_ui.py": {
                "ANGELO_OT_shape_key_card": ("angelo.shape_key_card", {"REGISTER"}),
                "ANGELO_OT_shape_key_sort": ("angelo.shape_key_sort", {"REGISTER", "UNDO"}),
            },
            "anime_card_ops.py": {
                "ANGELO_OT_anime_cel_shader": ("angelo.anime_cel_shader", {"REGISTER", "UNDO"}),
                "ANGELO_OT_anime_outline": ("angelo.anime_outline", {"REGISTER", "UNDO"}),
                "ANGELO_OT_anime_face_normals": ("angelo.anime_face_normals", {"REGISTER", "UNDO"}),
                "ANGELO_OT_anime_lineart": ("angelo.anime_lineart", {"REGISTER", "UNDO"}),
                "ANGELO_OT_anime_hair_strand": ("angelo.anime_hair_strand", {"REGISTER", "UNDO"}),
                "ANGELO_OT_anime_lighting": ("angelo.anime_lighting", {"REGISTER", "UNDO"}),
            },
        }
        for filename, classes in expected.items():
            tree = ast.parse((ADDON / filename).read_text(encoding="utf-8"))
            by_name = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
            for cls_name, (idname, req_opts) in classes.items():
                self.assertIn(cls_name, by_name, (filename, cls_name))
                attrs = {}
                for stmt in by_name[cls_name].body:
                    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                        attrs[stmt.targets[0].id] = ast.literal_eval(stmt.value)
                self.assertEqual(attrs.get("bl_idname"), idname, cls_name)
                self.assertTrue(attrs.get("bl_label"), cls_name)
                self.assertTrue(attrs.get("bl_description"), cls_name)
                self.assertTrue(req_opts <= set(attrs.get("bl_options", ())), (cls_name, attrs.get("bl_options")))

    def test_choice_dropdown_dismissal_replay_never_reopens_closed_or_replaced_choice(self):
        """SHOULD-2: AnimeCard, HandGrabCard and ShapeKeyCard pass idempotent close_action to b.choice so replaying
        dismissal against a retained plan after closing or replacing the choice never reopens the old picker."""
        from angelo_agent import ui_kit_select

        class WideLabelView(FakeView):
            def measure(self, text, size, font=None):
                return len(str(text)) * size * 1.6   # Long translated labels: forces b.choice into dropdown mode.

        view = WideLabelView()
        cases = (
            (anime_card.AnimeCard(FakeAnimeSource()), "style", "outline"),
            (hand_grab_card.HandGrabCard(FakeHandGrabSource()), "side", "mode"),
            (shape_key_card.ShapeKeyCard(FakeShapeKeySource()), "sync_mode", None),
        )
        for card, first_choice, second_choice in cases:
            with self.subTest(card=card.kind):
                host = FakeHost()
                card.open_choice = first_choice
                ui = kit.UiState(view_w=240.0)
                with _patch_locale("en_US"):
                    retained = card.layout(view, 240, 700, 1.0, ui)   # Narrow width (dropdown); room for kit rhythm.
                self.assertIsNotNone(retained.open_select, "wide labels must render choice as dropdown")
                self.assertEqual(retained.open_select["close_action"], "choice_close")
                # Replay dismissal after picker is already closed: must stay closed.
                card.open_choice = None
                ui_kit_select.dismiss_popover(retained, kit.UiState(), lambda a, v: card.act(a, v, host))
                self.assertIsNone(card.open_choice)
                # Replay dismissal after another choice replaced it: must keep the replacement open.
                if second_choice is not None:
                    card.open_choice = first_choice
                    with _patch_locale("en_US"):
                        retained2 = card.layout(view, 240, 700, 1.0, kit.UiState(view_w=240.0))
                    card.open_choice = second_choice
                    ui_kit_select.dismiss_popover(retained2, kit.UiState(), lambda a, v: card.act(a, v, host))
                    self.assertEqual(card.open_choice, second_choice)

    def test_every_builder_select_and_choice_call_declares_idempotent_close_action_and_live_open(self):
        """r6 structural guard + NIT: every picker opener (b.select, b.choice, b.register_picker) across the add-on
        passes an idempotent close_action and a live callable open predicate (accepting non-constant lambdas and bound
        methods like self._key_open, rejecting raw values and constant lambdas), every b.popup binds select_key, and
        only ui_kit_builder / card_kit_fit / ui_kit_select touch raw select_popover."""
        def is_live_open(expr):
            if isinstance(expr, ast.Lambda):
                return not isinstance(expr.body, ast.Constant)
            return isinstance(expr, ast.Attribute) or (isinstance(expr, ast.Name) and expr.id not in ("True", "False", "None"))

        missing_close, static_open, unbound_popup, direct_popover, restricted_close = [], [], [], [], []
        allowed_popover_files = {"ui_kit_builder.py", "card_kit_fit.py", "ui_kit_select.py"}
        for path in sorted(ADDON.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            restricted, close_actions = set(), set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id in ("scene_actions", "grants"):
                            for sub in ast.walk(node.value):
                                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                                    restricted.add(sub.value)
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name) and node.func.value.id in ("b", "builder")):
                    kws = {kw.arg: kw.value for kw in node.keywords}
                    if node.func.attr in ("select", "choice", "register_picker"):
                        close_kw = kws.get("close_action")
                        if close_kw is None or (isinstance(close_kw, ast.Constant) and close_kw.value is None):
                            missing_close.append(f"{path.name}:{node.lineno}")
                        elif isinstance(close_kw, ast.Constant) and isinstance(close_kw.value, str):
                            close_actions.add(close_kw.value)
                        if "open" not in kws or not is_live_open(kws["open"]):
                            static_open.append(f"{path.name}:{node.lineno}")
                    elif node.func.attr == "popup":
                        sk = kws.get("select_key")
                        if sk is None or (isinstance(sk, ast.Constant) and sk.value is None):
                            unbound_popup.append(f"{path.name}:{node.lineno}")
                if (path.name not in allowed_popover_files
                        and isinstance(node, ast.Constant) and node.value == "select_popover"):
                    direct_popover.append(f"{path.name}:{node.lineno}")
            if overlap := sorted(restricted & close_actions):
                restricted_close.append(f"{path.name}: {overlap}")
        self.assertEqual(missing_close, [])
        self.assertEqual(static_open, [])
        self.assertEqual(unbound_popup, [])
        self.assertEqual(direct_popover, [])
        self.assertEqual(restricted_close, [])

    def test_picker_bound_method_open_and_available_auto_close_structural(self):
        """r6 structural guarantee + NIT: select_popover rejects unregistered picker keys; bound-method open/available
        predicates transition cleanly across open -> source-removed auto-close -> source-restored stays closed."""
        from angelo_agent import ui_kit_select_state as sel_state

        view = FakeView()
        b_raw = kit.Builder(view, 1.0, 320, kit.UiState())
        with self.assertRaises(ValueError):
            b_raw.select_popover("unregistered", 10, 10, 120, 24, [("a", "A")], "a")

        class SourceGatedCard:
            def __init__(self):
                self.source_on = True
                self.picking = False
                self.closed_calls = []

            def _is_available(self):
                return self.source_on

            def _is_open(self):
                return self.picking and self.source_on

            def layout(self, ui):
                b = kit.Builder(view, 1.0, 320, ui)
                if self.source_on:
                    b.select("pick_open", None, [("a", "Alpha"), ("b", "Beta")], "a",
                             open=self._is_open, available=self._is_available,
                             option_action="pick_val", close_action="pick_close")
                return b.place(20, 420, False, (600, 500))

            def act(self, action, value):
                if action == "pick_open":
                    self.picking = not self.picking
                elif action == "pick_close":
                    self.picking = False
                    self.closed_calls.append((action, value))
                elif action == "hide_source":
                    self.source_on = False   # Intentionally omits self.picking = False to prove structural auto-close.
                elif action == "show_source":
                    self.source_on = True

        card, ui = SourceGatedCard(), kit.UiState()
        plan = card.layout(ui)
        sel_state.sync_plan_selects(plan, ui)
        self.assertFalse(sel_state.has_live_popover(plan, ui))
        # Open via trigger before first draw -> registered immediately.
        card.act("pick_open", None)
        sel_state.invalidate_popover(plan, ui, action="pick_open", value=None, close=card.act)
        self.assertTrue(sel_state.has_live_popover(plan, ui))
        # Action removes source without clearing card.picking -> structural close_action fires and resets card.picking!
        card.act("hide_source", None)
        sel_state.invalidate_popover(plan, ui, action="hide_source", value=None, close=card.act)
        self.assertEqual(card.closed_calls, [("pick_close", None)])
        self.assertFalse(card.picking)
        self.assertFalse(sel_state.has_live_popover(plan, ui))
        # Re-enabling the source later must NOT pop the stale picker back open.
        card.act("show_source", None)
        plan2 = card.layout(ui)
        sel_state.sync_plan_selects(plan2, ui)
        self.assertFalse(card.picking)
        self.assertIsNone(plan2.open_select)
        self.assertFalse(sel_state.has_live_popover(plan2, ui))

    def test_drag_undrag_and_guarded_drag_host_input(self):
        """P0 #1: Wave 3 cards support drag/undrag in folded and expanded states, and card_host_input safely ignores
        cards that declare drag_action without implementing drag()."""
        for name, mod, card in (
            ("anime", anime_card, anime_card.AnimeCard(FakeAnimeSource())),
            ("hand_grab", hand_grab_card, hand_grab_card.HandGrabCard(FakeHandGrabSource())),
            ("shape_keys", shape_key_card, shape_key_card.ShapeKeyCard(FakeShapeKeySource())),
        ):
            mod.SESSION["anchor"] = None
            self.addCleanup(mod.SESSION.__setitem__, "anchor", None)
            with self.subTest(card=name), _patch_locale("en_US"):
                expanded = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
                self.assertIn("move", _hits(expanded), "expanded title bar exposes drag handle")
                v0 = card.version()
                card.drag(140.0, 860.0)   # Room below for the tallest card (anime, with the kit's rhythm, 4.1.0).
                self.assertEqual(mod.SESSION["anchor"], (140.0, 900 - 860.0))
                self.assertNotEqual(card.version(), v0)
                anchored_open = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
                self.assertAlmostEqual(anchored_open.card[0], 140.0, delta=1.0)
                self.assertAlmostEqual(anchored_open.card[1] + anchored_open.card[3], 860.0, delta=1.0)
                card.act("collapse", None, FakeHost())
                card.drag(220.0, 640.0)
                anchored_folded = card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())
                self.assertAlmostEqual(anchored_folded.card[0], 220.0, delta=1.0)
                self.assertAlmostEqual(anchored_folded.card[1] + anchored_folded.card[3], 640.0, delta=1.0)
                card.undrag()
                self.assertIsNone(mod.SESSION["anchor"])

        no_drag_card = SimpleNamespace(drag_action="move")
        self.assertEqual(card_host_input.pointer_for(no_drag_card, ("move", "expand")), "HAND")
        plan = kit.Plan(card=(100.0, 100.0, 240.0, 60.0), scale=1.0)
        ui = kit.UiState()
        ui.pressed = ("move", "expand")
        state = SimpleNamespace(card=no_drag_card, ui=ui, plan=plan, pointer=(120.0, 130.0), rebase=True)
        area = SimpleNamespace(tag_redraw=lambda: None)
        self.assertFalse(card_host_input.dragged(state, (160.0, 180.0), area))
        card_host_input.rebased(state)
        self.assertFalse(state.rebase)

    def test_anime_lighting_scopes_lookup_to_active_scene(self):
        """P0 #5: anime_card_ops lighting reuses lights only from context.scene.objects, never bpy.data.objects."""
        source = (ADDON / "anime_card_ops.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ANGELO_OT_anime_lighting")
        text = ast.unparse(cls)
        self.assertIn("context.scene.objects.get(base_name)", text)
        self.assertNotIn("bpy.data.objects.get(base_name)", text)


if __name__ == "__main__":
    unittest.main()
