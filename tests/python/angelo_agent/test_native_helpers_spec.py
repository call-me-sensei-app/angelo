# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quick Helpers' arithmetic (``helpers_spec``), without Blender. Contract: doc/angelo/helpers.rst.

Origin and alignment rules, continuous contact of projected triangles, assembly roots, object-name JSON, spacing,
affine reflection, straight-line points, repeated faces, and numbered versions.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import helpers_contact as contact, helpers_spec as spec  # noqa: E402

BOX = ((-1.0, -2.0, 0.5), (3.0, 2.0, 4.5))


def apply(matrix, point):
    return tuple(sum(matrix[r][c] * (list(point) + [1.0])[c] for c in range(4)) for r in range(3))


class OriginTests(unittest.TestCase):
    def test_bottom_is_the_middle_of_the_underside(self):
        self.assertEqual(spec.origin_point("BOTTOM", BOX), (1.0, 0.0, 0.5))

    def test_center_cursor_world_and_selection(self):
        self.assertEqual(spec.origin_point("CENTER", BOX), (1.0, 0.0, 2.5))
        self.assertEqual(spec.origin_point("CURSOR", BOX, cursor=(4, 5, 6)), (4, 5, 6))
        self.assertEqual(spec.origin_point("WORLD", BOX), (0.0, 0.0, 0.0))
        self.assertEqual(spec.origin_point("SELECTION", BOX, selection=(1, 2, 3)), (1, 2, 3))

    def test_selection_needs_selected_points(self):
        with self.assertRaisesRegex(spec.HelperError, "^origin_no_selection$"):
            spec.origin_point("SELECTION", BOX)
        with self.assertRaises(spec.HelperError):
            spec.origin_point("TOP", BOX)

    def test_bounds(self):
        self.assertEqual(spec.bounds([(0, 1, 2), (-1, 5, 0)]), ((-1, 1, 0), (0, 5, 2)))
        with self.assertRaises(spec.HelperError):
            spec.bounds([])


class DropTests(unittest.TestCase):
    def test_empty_evaluated_surfaces_make_no_spans(self):
        self.assertEqual(contact.triangle_spans([], []).shape, (0, 2))
        self.assertIsNone(contact.first_contact(lambda _limits: iter(()),
                                                lambda _distance: self.fail("nothing to enclose")))

    def test_edge_crossings_without_vertex_face_contact(self):
        mover = [(-3, -1, 5), (3, -1, 5), (3, 1, 5)]
        support = [(-1, -3, 1), (1, 3, 1), (-1, 3, 1)]
        self.assertEqual(contact.triangle_spans([mover], [support]).tolist(), [[4.0, 4.0]])
        # Held-out skewed, translated and rescaled footprint with the same support gap.
        affine = np.array([[0.12, -2.0, 0.0], [1.3, 0.8, 0.0], [0.0, 0.0, 3.0]])
        transform = lambda points: np.asarray(points) @ affine.T + (52, -91, 17)
        np.testing.assert_allclose(contact.triangle_spans([transform(mover)], [transform(support)]), [[12, 12]])

    def test_height_extrema_on_either_triangle_and_disjoint_footprints(self):
        face = [(-3, -3, 7), (4, -3, 7), (0, 4, 7)]
        peak = [(0, 0, 3), (0.5, 0.1, 1), (0.1, 0.6, -1)]
        np.testing.assert_allclose(contact.triangle_spans([face], [peak]), [[4, 8]])
        np.testing.assert_allclose(contact.triangle_spans([peak], [face]), [[-8, -4]])
        self.assertEqual(len(contact.triangle_spans([face], [np.asarray(peak) + (9, 7, 0)])), 0)

    def test_vertical_and_collinear_projected_features(self):
        wire = [(-3, 0, 3), (3, 0, 9), (0, 0, 6)]
        wall = [(1, 0, 2), (2, 0, 2), (1, 0, 5)]
        np.testing.assert_allclose(contact.triangle_spans([wire], [wall]), [[2, 6]])
        point = [(1, 0, 8)] * 3
        np.testing.assert_allclose(contact.triangle_spans([point], [wall]), [[3, 6]])

    def test_broad_phase_keeps_late_contact_in_sparse_grid(self):
        movers = np.array([[(-2, -1, 9), (3, -1, 9), (0, 3, 9)]])
        far = movers + np.array([(6 * i, -12, -1) for i in range(1, 97)])[:, None, :]
        supports = np.concatenate((far, movers + (1, 1, -4)))
        left = contact.Footprint(movers.reshape(-1, 3), np.arange(3).reshape(-1, 3))
        right = contact.Footprint(supports.reshape(-1, 3), np.arange(supports.size // 3).reshape(-1, 3))
        self.assertEqual(np.concatenate(list(left.spans(right))).tolist(), [[4, 4]])

    def test_settle_below_overhead_and_lift_out_of_containment(self):
        outside = lambda _distance: False

        def distance(spans, contains):
            return contact.first_contact(lambda _limits: (np.array([span], dtype=float) for span in spans), contains)

        self.assertEqual(distance([(3.5, 5.0), (-4.0, 0.0), (1.3, 2.4)], outside), 1.3)
        self.assertIsNone(distance([(-4.0, -1.0)], outside))
        self.assertEqual(distance([(-0.5, 1.2), (2, 5)], outside), -0.5)
        self.assertEqual(distance([(-5.0, -3.0), (1.0, 2.0)], lambda _distance: True), -5.0)
        self.assertEqual(distance([(-5, -3), (-1, 1), (3, 4)], lambda d: -3 < d < -1), -5)
        self.assertEqual(distance([(-9, -6), (-4, 1), (-7, -3), (4, 5)], outside), -9)

    def test_projected_boundaries_cannot_lift_side_by_side_faces(self):
        frame = np.array([[1.0, -2.0, 0], [2.0, 1.0, 0], [0, 0, 1.0]])
        a = np.array([(0, 0, 0), (3, 0, 0), (0, 3, 2)], dtype=float) @ frame
        b = np.array([(0, 0, 1), (-2, 0, 3), (0, 3, 1)], dtype=float) @ frame
        primitive = np.array([[0, 1, 2]])
        front = contact.Footprint(a, primitive)
        self.assertFalse(any(len(batch) for batch in front.spans(contact.Footprint(b, primitive))))
        b += (0.25, -0.5, 0)
        self.assertTrue(any(len(batch) for batch in front.spans(contact.Footprint(b, primitive))))

    def test_even_odd_containment_at_a_sloped_face_with_reversed_winding(self):
        points = np.array([(0, 0, 0), (4, 0, 0), (0, 4, 0), (0, 0, 6)], dtype=float)
        faces = np.array([(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)])
        mixed = faces.copy()
        mixed[1] = mixed[1, ::-1]
        for triangles in (faces, faces[:, ::-1], mixed):
            volume = contact.Footprint(points, triangles)
            self.assertTrue(volume.inside(np.array([0.75, 0.25, 3.75])))
            self.assertFalse(volume.inside(np.array([0.75, 0.25, 5.25])))

    def test_the_proven_lower_bound_ends_the_stream(self):
        def batches(_limits):
            yield np.array([(3.0, 3.0)])
            self.fail("an achieved lower bound needs no further batches")

        self.assertEqual(contact.first_contact(batches, lambda _distance: False, lower_bound=3), 3)

    def test_sweep_band_prunes_separated_triangles_with_the_planned_shift(self):
        points = np.array([(0, 0, 6), (1, 0, 6), (0, 1, 6)], dtype=float)
        moving = contact.Footprint(points, np.array([[0, 1, 2]]))
        levels = np.concatenate([points + (0, 0, z) for z in (10, -1, -5)])
        support = contact.Footprint(levels, np.arange(9).reshape(-1, 3))
        spans = list(moving.spans(support, shift=2, limits=lambda: (0, 4)))
        np.testing.assert_allclose(np.concatenate(spans), [[3, 3]])

    def test_clearance_continues_when_disjoint_intervals_exceed_memory_allowance(self):
        spans = np.array([(-12, -11), (-7, -3), (-9, -6), (-4, 1), (-30, -20), (1, 2)], dtype=float)
        for cap in (1, contact.LIFT_INTERVALS):
            def batches(limits):
                for span in spans:
                    start, end = limits()
                    if span[0] <= end and span[1] >= start:
                        yield span[None, :]

            with patch.object(contact, "LIFT_INTERVALS", cap):
                self.assertEqual(contact.first_contact(batches, lambda _distance: False), -9)


class LineUpTests(unittest.TestCase):
    ITEMS = [(((2, 2, 2), (4, 3, 5)), (3, 2.5, 2)), (((-5, 0, -1), (-4, 1, 0)), (-4.5, 0.5, -1))]
    TARGET = (((0, 0, 0), (1, 1, 1)), (0.5, 0.5, 0.0))

    def test_centres_on_chosen_axes_only(self):
        moves = spec.line_up_moves(self.ITEMS, self.TARGET, ["X"])
        self.assertEqual(moves, [(-2.5, 0.0, 0.0), (5.0, 0.0, 0.0)])

    def test_put_on_top(self):
        moves = spec.line_up_moves(self.ITEMS, self.TARGET, ["Z"], "MIN", "MAX")
        self.assertEqual([m[2] for m in moves], [-1.0, 2.0])

    def test_origins_to_a_point(self):
        point = (7, 7, 7)
        moves = spec.line_up_moves(self.ITEMS, ((point, point), point), ["X", "Y", "Z"], "ORIGIN")
        self.assertEqual(moves[0], (4, 4.5, 5))

    def test_refusals(self):
        with self.assertRaises(spec.HelperError):
            spec.line_up_moves(self.ITEMS, self.TARGET, ["W"])
        with self.assertRaises(spec.HelperError):
            spec.line_up_moves(self.ITEMS, self.TARGET, [], "CENTER")
        with self.assertRaises(spec.HelperError):
            spec.line_up_moves(self.ITEMS, self.TARGET, ["X"], "MIDDLE")

    def test_resolve_fixed_ancestors_before_removing_carried_children(self):
        parents = {"head": None, "hinge": "head", "target": "hinge", "tip": "target", "spur": "hinge",
                   "unselected": "spur", "spur_child": "unselected", "separate": None}
        chosen = ["head", "target", "hinge", "tip", "spur_child", "spur", "separate", "tip"]
        self.assertEqual(spec.movement_roots(chosen, parents.get, "target"), ["tip", "spur", "separate"])
        self.assertEqual(spec.movement_roots(chosen, parents.get, "head"), ["hinge", "separate"])
        self.assertEqual(spec.movement_roots(["hinge", "head"], parents.get, "target"), [])


def box(low, size):
    return ((low, 0, 0), (low + size, size, size)), (low + size / 2, 0, 0)


class DistributeTests(unittest.TestCase):
    def test_equal_gaps_between_different_sizes(self):
        items = [box(0, 1), box(1.2, 3), box(9, 0.5), box(4.5, 2)]
        moves, spacing = spec.distribute_moves(items, "X", "GAPS")
        self.assertEqual(spacing, "GAPS")
        placed = sorted((b[0][0][0] + m[0], b[0][1][0] + m[0]) for b, m in zip(items, moves))
        gaps = [b[0] - a[1] for a, b in zip(placed, placed[1:])]
        self.assertTrue(max(gaps) - min(gaps) < 1e-12, gaps)
        self.assertEqual(placed[0], (0, 1))
        self.assertEqual(placed[-1], (9, 9.5))

    def test_even_centres(self):
        items = [box(0, 1), box(1, 1), box(10, 1)]
        moves, spacing = spec.distribute_moves(items, "X", "CENTER")
        self.assertEqual(spacing, "CENTER")
        self.assertEqual(moves[1], (4.0, 0.0, 0.0))

    def test_order_is_kept_and_two_do_not_move(self):
        items = [box(10, 1), box(0, 1), box(3, 1)]
        moves, _spacing = spec.distribute_moves(items, "X", "MIN")
        self.assertEqual(moves[2], (2.0, 0.0, 0.0))
        self.assertEqual(spec.distribute_moves(items[:2], "X")[0], [(0.0, 0.0, 0.0)] * 2)

    def test_overfilled_span_keeps_identity_order_and_end_centers(self):
        items = [box(0.9, 0.2), box(-4, 8), box(1.95, 0.1), box(-3.5, 13)]
        moves, spacing = spec.distribute_moves(items, "X", "GAPS")
        self.assertEqual(spacing, "CENTER")
        self.assertEqual([item[1][0] + move[0] for item, move in zip(items, moves)], [1.0, 0.0, 2.0, 3.0])


class ReflectionTests(unittest.TestCase):
    def test_world_axis_through_a_point(self):
        matrix = spec.reflection("X", (2, 0, 0))
        self.assertEqual(apply(matrix, (3, 1, 1)), (1.0, 1.0, 1.0))

    def test_tilted_plane_keeps_points_on_it_and_flips_the_normal(self):
        normal = (math.cos(0.6), math.sin(0.6), 0.0)
        basis = [normal, (-normal[1], normal[0], 0.0), (0.0, 0.0, 1.0)]
        centre = (1.0, -2.0, 3.0)
        matrix = spec.reflection("X", centre, basis)
        on_plane = tuple(centre[i] + 2 * basis[1][i] + 0.5 * basis[2][i] for i in range(3))
        for a, b in zip(apply(matrix, on_plane), on_plane):
            self.assertAlmostEqual(a, b)
        off = tuple(centre[i] + normal[i] for i in range(3))
        for a, b in zip(apply(matrix, off), (centre[i] - normal[i] for i in range(3))):
            self.assertAlmostEqual(a, b)

    def test_unnormalised_axis_and_zero_axis(self):
        matrix = spec.reflection("Y", (0, 0, 0), [(1, 0, 0), (0, 5, 0), (0, 0, 1)])
        self.assertEqual(apply(matrix, (0, 2, 0)), (0.0, -2.0, 0.0))
        with self.assertRaises(spec.HelperError):
            spec.reflection("Y", (0, 0, 0), [(1, 0, 0), (0, 0, 0), (0, 0, 1)])

    def test_sheared_left_handed_basis_reflects_the_local_coordinate(self):
        basis = np.asarray(((3, 1, 0), (0.5, -2, 1), (0.7, 1, 0.2)))
        center = np.array([4, -7, 1.5])
        middle = center + 0.2 * basis[0] - 3 * basis[2]
        matrix = spec.reflection("Y", center, basis)
        np.testing.assert_allclose(apply(matrix, middle), middle)
        np.testing.assert_allclose(apply(matrix, middle + 2 * basis[1]), middle - 2 * basis[1])
        self.assertAlmostEqual(np.linalg.det(np.asarray(matrix)[:3, :3]), -1.0)


class ObjectNamesTests(unittest.TestCase):
    def test_explicit_selection_defaults_and_ordered_deduplication(self):
        self.assertEqual(spec.object_names(""), [])
        self.assertEqual(spec.object_names("[]"), [])
        self.assertEqual(spec.object_names('["梁.002", "Shelf", "梁.002", "Shelf", "Pin"]'), ["梁.002", "Shelf", "Pin"])

    def test_non_arrays_and_non_string_elements_are_refused(self):
        for encoded in ("null", "{}", "42", '"Shelf"', "[null]", '["Shelf", 3]', "["):
            with self.subTest(encoded=encoded), self.assertRaisesRegex(spec.HelperError, "^object_names_json$"):
                spec.object_names(encoded)


class TidyTests(unittest.TestCase):
    def test_straight(self):
        self.assertTrue(spec.straight((0, 0, 0), (1, 0, 0), (2, 0, 0)))
        self.assertTrue(spec.straight((0, 0, 0), (1, 1e-4, 0), (2, 0, 0)))   # Under 0.1 degrees.
        self.assertFalse(spec.straight((0, 0, 0), (1, 0.01, 0), (2, 0, 0)))
        self.assertFalse(spec.straight((0, 0, 0), (1, 0, 0), (0, 0, 0)))   # Doubling back is a turn.

    def test_duplicate_faces_in_any_winding(self):
        faces = [(0, 1, 2, 3), (3, 2, 1, 0), (1, 2, 3, 0), (0, 1, 2), (4, 5, 6, 7)]
        self.assertEqual(spec.duplicate_faces(faces), [1, 2])


class VersionTests(unittest.TestCase):
    def test_numbering(self):
        self.assertEqual(spec.version_name("Shot", []), "Shot v001.blend")
        names = ["Shot v001.blend", "Shot v009.blend", "shot v010.blend", "Other v050.blend", "Shot v2.blend1"]
        self.assertEqual(spec.version_name("Shot", names), "Shot v011.blend")
        self.assertEqual(spec.version_name("a+b (1)", ["a+b (1) v004.blend"]), "a+b (1) v005.blend")
        self.assertEqual(spec.versions_folder("Shot"), "Shot versions")


class SaveContinueContractTests(unittest.TestCase):
    """Host regressions for Save Version continuation, cross-window attribution, nested saves and modal reporting
    (review r9 MUST 1, 2, 3, 4)."""

    def _load_save_continue(self, *, question=0, answer=0, in_flight=(), open_questions=(), depth=0):
        import importlib.util
        import types
        from contextlib import nullcontext
        from unittest.mock import Mock

        wm = types.SimpleNamespace(angelo_save_question=question, angelo_save_answer=answer, windows=[])
        timers = []
        fake_handlers = types.SimpleNamespace(
            persistent=lambda fn: fn,
            save_post=[],
            save_post_fail=[],
            load_pre=[],
            load_post=[],
            load_post_fail=[],
        )
        def _unregister_timer(fn):
            timers[:] = [item for item in timers if item[0] is not fn]

        fake_timers = types.SimpleNamespace(
            register=lambda fn, first_interval=0: timers.append((fn, first_interval)),
            is_registered=lambda fn: any(item[0] is fn for item in timers),
            unregister=_unregister_timer,
        )
        fake_bpy = types.ModuleType("bpy")
        fake_bpy.context = types.SimpleNamespace(
            window_manager=wm, window=None, temp_override=lambda **_k: nullcontext())
        fake_bpy.app = types.SimpleNamespace(handlers=fake_handlers, timers=fake_timers)
        fake_bpy.path = types.SimpleNamespace(abspath=lambda p: p)
        fake_bpy.ops = types.SimpleNamespace(angelo=types.SimpleNamespace(save_version_publish=Mock()))
        fake_app_handlers = types.ModuleType("bpy.app.handlers")
        fake_app_handlers.persistent = lambda fn: fn

        in_flight_set = set(in_flight)
        open_set = set(open_questions)
        depth_box = [depth]
        hook_box = [None]
        fake_saved = types.SimpleNamespace(
            set_pre_save_post=lambda cb: hook_box.__setitem__(0, cb),
            save_answer_in_flight=lambda q: q in in_flight_set,
            save_question_open=lambda q: q in open_set,
            write_depth=lambda: depth_box[0],
        )
        fake_underscore_bpy = types.ModuleType("_bpy")
        fake_underscore_bpy._angelo_saved = fake_saved

        published = []
        fake_files = types.ModuleType("angelo_agent.helpers_files")
        fake_files.publish_version = lambda p: (published.append(p) or {"saved": p, "version": p + " v001.blend"})
        fake_files._publish = lambda *args: (published.append(args) or {"saved": args[3], "version": "direct v001.blend"})

        patches = {
            "bpy": fake_bpy,
            "bpy.app": fake_bpy.app,
            "bpy.app.handlers": fake_app_handlers,
            "_bpy": fake_underscore_bpy,
            "angelo_agent.helpers_files": fake_files,
        }
        prior = {name: sys.modules.get(name) for name in patches}
        sys.modules.update(patches)

        def restore():
            for name in reversed(list(patches)):
                if prior[name] is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = prior[name]

        self.addCleanup(restore)
        path = ROOT / "scripts/addons_core/angelo_agent/helpers_save_continue.py"
        module_spec = importlib.util.spec_from_file_location("angelo_agent._test_save_continue", path)
        module = importlib.util.module_from_spec(module_spec)
        module.__package__ = "angelo_agent"
        module_spec.loader.exec_module(module)
        module.register()
        self.addCleanup(module.unregister)
        return module, wm, timers, published, in_flight_set, open_set, depth_box, fake_bpy

    def test_modal_publish_never_reads_event_timer_and_has_cancel(self):
        """MUST 1: Blender's Event RNA has no .timer property."""
        import ast
        source = (ROOT / "scripts/addons_core/angelo_agent/helpers_ui.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        cls = next(node for node in tree.body
                   if isinstance(node, ast.ClassDef) and node.name == "ANGELO_OT_save_version_publish")
        methods = {node.name: node for node in cls.body if isinstance(node, ast.FunctionDef)}
        self.assertIn("modal", methods)
        self.assertIn("cancel", methods)
        attrs = {(n.value.id, n.attr) for n in ast.walk(methods["modal"])
                 if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
        self.assertNotIn(("event", "timer"), attrs)
        # Empty bl_description so internal modal does not add untranslated UI text.
        descs = [n.value.value for n in cls.body if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "bl_description" for t in n.targets)
                 and isinstance(n.value, ast.Constant)]
        self.assertEqual(descs, [""])
        # Status-bar reporter only: no filepath property, no publish_version fallback, and refused under confinement.
        prop_names = {n.target.id for n in cls.body
                      if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)}
        self.assertNotIn("filepath", prop_names)
        calls = {n.func.attr for n in ast.walk(cls) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        self.assertNotIn("publish_version", calls)
        for name in ("invoke", "modal"):
            fn_calls = {n.func.attr for n in ast.walk(methods[name])
                        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
            self.assertIn("confined", fn_calls)
            self.assertIn("agent_modal", fn_calls)

    def test_cpp_binds_question_per_popup_and_operator_and_hooks_before_save_post(self):
        """MUST 2, 3, 4 native contracts in wm_files.cc and bpy_angelo_saved.cc."""
        wm_files = (ROOT / "source/blender/windowmanager/intern/wm_files.cc").read_text(encoding="utf-8")
        self.assertNotIn("static int wm_angelo_restored_question", wm_files)
        self.assertNotIn("wm_angelo_save_answer = wm_angelo_save_question;", wm_files)
        self.assertIn("struct SaveFileOverwriteData", wm_files)
        self.assertIn("wm_angelo_restored_questions", wm_files)
        self.assertIn("ot->cancel = wm_save_mainfile_cancel;", wm_files)
        # Post-write hook runs after BLO_write_file and before BKE_CB_EVT_SAVE_POST dispatch inside wm_file_write.
        write_fn = wm_files[wm_files.index("static bool wm_file_write("):]
        write_fn = write_fn[:write_fn.index("\n}\n")]
        self.assertLess(write_fn.index("BLO_write_file("), write_fn.index("wm_angelo_post_write("))
        self.assertLess(write_fn.index("wm_angelo_post_write("),
                        write_fn.index("success ? BKE_CB_EVT_SAVE_POST : BKE_CB_EVT_SAVE_POST_FAIL"))
        # Overwrite question number increments only when a new popup is created, and snapshots warning flags.
        dlg = wm_files[wm_files.index("void wm_save_file_overwrite_dialog("):]
        dlg = dlg[:dlg.index("\n}\n")]
        self.assertLess(dlg.index("popup_block_name_exists"), dlg.index("++wm_angelo_save_question"))
        self.assertIn("save_file_overwrite_info_from_main", dlg)
        self.assertIn("wm_angelo_open_questions.add", dlg)
        # review-mac2-0095 MUST 1: bind displayed path and approval to captured document+destination,
        # and invalidate open overwrite/restored popups when Save As changes destination or a document loads.
        self.assertIn("wm_angelo_document_gen", wm_files)
        self.assertIn("wm_angelo_invalidate_save_popups", wm_files)
        self.assertIn("wm_angelo_question_matches_document", wm_files)
        self.assertIn("data->filepath.c_str()", wm_files)
        self.assertIn("popup_block_name_close", wm_files)
        # Restored-question entry is consumed before save admission so an early refusal cannot leak it (r10 SHOULD).
        exec_fn = wm_files[wm_files.index("static wmOperatorStatus wm_save_as_mainfile_exec("):]
        exec_fn = exec_fn[:exec_fn.index("\n}\n")]
        self.assertLess(exec_fn.index("wm_angelo_restored_questions.pop_default"),
                        exec_fn.index("wm_save_restore_admit("))
        saved_cc = (ROOT / "source/blender/python/intern/bpy_angelo_saved.cc").read_text(encoding="utf-8")
        for sym in ("set_pre_save_post", "write_version_copy", "save_answer_in_flight",
                    "save_question_open", "write_depth"):
            self.assertIn(sym, saved_cc)

    def test_cross_window_and_duplicate_popup_attribution(self):
        """r9 MUST 2 & r10 MUST 1: approving window A's Save never consumes window B's still-open Save Version;
        approving B afterwards publishes exactly one numbered copy, while cancelling B retires it."""
        mod, wm, timers, published, _in_flight, open_q, _depth, _bpy = self._load_save_continue(
            question=1, open_questions=(1,))
        # Same-screen already-open popup does not increment question -> wait_for_save must not hijack it.
        mod.wait_for_save("/proj/A.blend", before_question=1)
        self.assertIsNone(mod.pending())

        # Window A Save (q=1), Window B Save Version (q=2): approve A, then approve B -> 1 copy after B!
        wm.angelo_save_question = 2
        open_q.add(2)
        mod.wait_for_save("/proj/A.blend", before_question=1)
        self.assertEqual(mod.pending(), "/proj/A.blend")
        open_q.discard(1)
        mod._after_write("/proj/A.blend", 1, False)
        self.assertEqual(published, [])
        self.assertEqual(mod.pending(), "/proj/A.blend")   # B's popup is still open!
        open_q.discard(2)
        mod._after_write("/proj/A.blend", 2, False)
        self.assertEqual(published, ["/proj/A.blend"])
        self.assertIsNone(mod.pending())
        self.assertEqual(mod.take_outcome(), ("ok", {"saved": "/proj/A.blend", "version": "/proj/A.blend v001.blend"}))
        self.assertTrue(timers)

        # Cancelled Save Version (q=3 closed) followed by ordinary File > Save (answer=0): 0 copies and cleared.
        published.clear()
        wm.angelo_save_question = 3
        open_q.add(3)
        mod.wait_for_save("/proj/A.blend", before_question=2)
        open_q.discard(3)
        mod._after_write("/proj/A.blend", 0, False)
        self.assertEqual(published, [])
        self.assertIsNone(mod.pending())

        # Reverse: Window A Save Version (q=4), Window B Save (q=5): approving A (answer=4) publishes A.
        wm.angelo_save_question = 4
        open_q.add(4)
        mod.wait_for_save("/proj/A.blend", before_question=3)
        wm.angelo_save_question = 5
        open_q.add(5)
        open_q.discard(4)
        mod._after_write("/proj/A.blend", 4, False)
        self.assertEqual(published, ["/proj/A.blend"])
        self.assertEqual(mod.take_outcome(), ("ok", {"saved": "/proj/A.blend", "version": "/proj/A.blend v001.blend"}))

    def test_two_save_version_prompts_keyed_by_question_and_cancel_either(self):
        """review-mac2-0095 MUST 2: opening Save Version in both windows preserves both requests keyed by question;
        cancelling either keeps the other, approving both publishes twice, and Save As to a new path retires both."""
        mod, wm, _timers, published, _in_flight, open_q, _depth, _bpy = self._load_save_continue(
            question=10, open_questions=(10,))
        mod.wait_for_save("/proj/A.blend", before_question=9)
        wm.angelo_save_question = 11
        open_q.add(11)
        mod.wait_for_save("/proj/A.blend", before_question=10)
        self.assertEqual(mod.pending_questions(), {10: "/proj/A.blend", 11: "/proj/A.blend"})

        # Cancel second (11), approve first (10) -> publishes once and clears both.
        open_q.discard(11)
        open_q.discard(10)
        mod._after_write("/proj/A.blend", 10, False)
        self.assertEqual(published, ["/proj/A.blend"])
        self.assertEqual(mod.pending_questions(), {})

        # Open both again (12, 13): cancel first (12), approve second (13) -> publishes once.
        published.clear()
        wm.angelo_save_question = 12
        open_q.add(12)
        mod.wait_for_save("/proj/A.blend", before_question=11)
        wm.angelo_save_question = 13
        open_q.add(13)
        mod.wait_for_save("/proj/A.blend", before_question=12)
        open_q.discard(12)
        open_q.discard(13)
        mod._after_write("/proj/A.blend", 13, False)
        self.assertEqual(published, ["/proj/A.blend"])
        self.assertEqual(mod.pending_questions(), {})

        # Open both again (14, 15): approve 14 while 15 remains open, then approve 15 -> publishes twice.
        published.clear()
        wm.angelo_save_question = 14
        open_q.add(14)
        mod.wait_for_save("/proj/A.blend", before_question=13)
        wm.angelo_save_question = 15
        open_q.add(15)
        mod.wait_for_save("/proj/A.blend", before_question=14)
        open_q.discard(14)
        mod._after_write("/proj/A.blend", 14, False)
        self.assertEqual(published, ["/proj/A.blend"])
        self.assertEqual(mod.pending_questions(), {15: "/proj/A.blend"})
        open_q.discard(15)
        mod._after_write("/proj/A.blend", 15, False)
        self.assertEqual(published, ["/proj/A.blend", "/proj/A.blend"])
        self.assertEqual(mod.pending_questions(), {})

        # Save As to a different path retires open requests once their popups close.
        published.clear()
        wm.angelo_save_question = 16
        open_q.add(16)
        mod.wait_for_save("/proj/Original.blend", before_question=15)
        open_q.discard(16)
        mod._after_write("/proj/Copy.blend", 0, False)
        self.assertEqual(published, [])
        self.assertEqual(mod.pending_questions(), {})

    def test_report_timer_retires_across_file_load_and_unregistered_handle(self):
        """review-mac2-0095 SHOULD 3 & r13 MUST 1: a successful file load (load_post) clears _report_timer so later
        approved saves still report, whereas load_pre / load_post_fail never drop it."""
        import types
        mod, wm, timers, _published, _in_flight, _open_q, _depth, fake_bpy = self._load_save_continue()
        live = types.SimpleNamespace(screen=types.SimpleNamespace(areas=[], is_temporary=False), as_pointer=lambda: 77, session_uid=77)
        wm.windows = [live]
        fake_bpy.context.window = live
        mod._queue_outcome("ok", {"saved": "/proj/A.blend", "version": "A v001.blend"})
        self.assertEqual(len(timers), 1)
        # Failed Open fires load_pre + load_post_fail without replacing the document: timer stays queued.
        for handler in fake_bpy.app.handlers.load_pre:
            handler("/proj/missing.blend")
        for handler in fake_bpy.app.handlers.load_post_fail:
            handler("/proj/missing.blend")
        self.assertIsNotNone(mod._report_timer)
        self.assertEqual(len(timers), 1)
        # Successful load clears non-persistent timers and fires load_post.
        timers.clear()
        for handler in fake_bpy.app.handlers.load_post:
            handler("/proj/B.blend")
        self.assertIsNone(mod._report_timer)
        mod._queue_outcome("ok", {"saved": "/proj/B.blend", "version": "B v001.blend"})
        self.assertEqual(len(timers), 1)
        self.assertIsNone(timers[0][0]())
        fake_bpy.ops.angelo.save_version_publish.assert_called_once_with('INVOKE_DEFAULT')

    def test_failed_open_preserves_pending_and_successful_reload_retires_it(self):
        """r13 MUST 1: a failed Open (load_pre + load_post_fail) never drops a live Save Version request, while a
        successful reload (load_post) retires pending requests, queued outcomes, and the report timer."""
        mod, wm, timers, published, _in_flight, open_q, _depth, fake_bpy = self._load_save_continue(
            question=20, open_questions=(20,))
        self.assertEqual(fake_bpy.app.handlers.load_pre, [])
        self.assertEqual(len(fake_bpy.app.handlers.load_post), 1)
        mod.wait_for_save("/proj/Assembly.blend", before_question=19)
        self.assertEqual(mod.pending_questions(), {20: "/proj/Assembly.blend"})

        # Failed Open fires load_pre then load_post_fail; current document and B's popup stay open.
        for handler in fake_bpy.app.handlers.load_pre:
            handler("/proj/corrupt.blend")
        for handler in fake_bpy.app.handlers.load_post_fail:
            handler("/proj/corrupt.blend")
        self.assertEqual(mod.pending_questions(), {20: "/proj/Assembly.blend"})
        open_q.discard(20)
        mod._after_write("/proj/Assembly.blend", 20, False)
        self.assertEqual(published, ["/proj/Assembly.blend"])
        self.assertEqual(mod.pending_questions(), {})

        # Successful reload fires load_post and retires pending request, outcomes, and report timer.
        published.clear()
        wm.angelo_save_question = 21
        open_q.add(21)
        mod.wait_for_save("/proj/Assembly.blend", before_question=20)
        self.assertEqual(mod.pending_questions(), {21: "/proj/Assembly.blend"})
        self.assertTrue(timers)
        open_q.discard(21)
        for handler in fake_bpy.app.handlers.load_post:
            handler("/proj/Assembly.blend")
        self.assertEqual(mod.pending_questions(), {})
        self.assertIsNone(mod.take_outcome())
        self.assertIsNone(mod._report_timer)
        self.assertEqual(timers, [])

    def test_r7_memory_probe_portable_without_resource_and_consistent_units(self):
        """r13 MUST 2: test_blender_helpers_r7 makes resource optional (Windows-safe), converts macOS ru_maxrss bytes
        to MiB as peak RSS, and never mixes current and peak RSS in one comparison."""
        import ast
        import tempfile
        import types
        source = (ROOT / "tests/python/angelo_agent/test_blender_helpers_r7.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        top_imports = [alias.name for node in tree.body if isinstance(node, ast.Import) for alias in node.names]
        self.assertNotIn("resource", top_imports)
        ns = {"Path": Path, "sys": sys, "resource": None}
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in ("_memory_sample", "_rss_delta"):
                exec(compile(ast.Module(body=[node], type_ignores=[]), "<r7>", "exec"), ns)
        sample, delta = ns["_memory_sample"], ns["_rss_delta"]
        missing = Path("/nonexistent/proc/self/status")

        # Windows (no /proc/self/status, no resource): returns unavailable + reason, never raises.
        win_a = sample(status_path=missing, platform="win32", resource_mod=None)
        win_b = sample(status_path=missing, platform="win32", resource_mod=None)
        self.assertIsNone(win_a["kind"])
        self.assertTrue(win_a["reason"])
        d_win, k_win, r_win = delta(win_a, win_b)
        self.assertIsNone(d_win)
        self.assertIsNone(k_win)
        self.assertIn("win32", r_win)

        # macOS: ru_maxrss is peak bytes (256 MiB = 256 * 1024 * 1024 bytes -> 256.0 MiB, NOT 262144.0).
        fake_res = types.SimpleNamespace(
            RUSAGE_SELF=0,
            getrusage=lambda _who: types.SimpleNamespace(ru_maxrss=256 * 1024 * 1024),
        )
        mac = sample(status_path=missing, platform="darwin", resource_mod=fake_res)
        self.assertEqual(mac["kind"], "peak_rss_mib")
        self.assertAlmostEqual(mac["mib"], 256.0)

        # Linux: /proc/self/status VmRSS is current KiB -> current_rss_mib.
        with tempfile.TemporaryDirectory() as tmp:
            proc_file = Path(tmp) / "status"
            proc_file.write_text("Name:\tblender\nVmRSS:\t  102400 kB\n", encoding="utf-8")
            lin = sample(status_path=proc_file, platform="linux", resource_mod=fake_res)
        self.assertEqual(lin["kind"], "current_rss_mib")
        self.assertAlmostEqual(lin["mib"], 100.0)

        # Mixing current_rss_mib and peak_rss_mib is refused.
        d_mix, k_mix, r_mix = delta(lin, mac)
        self.assertIsNone(d_mix)
        self.assertIsNone(k_mix)
        self.assertIn("mismatched", r_mix)

    def test_angled_cad_tube_prunes_candidates_before_scalar_contact(self):
        """review-mac2-0095 MUST 3 & r13 SHOULD: angled CAD tube (r=1 & 0.9, L=20 & 10, axis (1,1,1), 1024 segs) runs
        0 scalar _on_surface calls with a fail-fast budget counter, while touching skinny/degenerate faces still hit."""
        ax = np.array([1.0, 1.0, 1.0], dtype=np.float64)
        ax /= np.linalg.norm(ax)
        u = np.cross(ax, np.array([1.0, 0.0, 0.0], dtype=np.float64))
        u /= np.linalg.norm(u)
        v = np.cross(ax, u)

        def cyl(radius, length, segments):
            angles = np.linspace(0.0, 2.0 * math.pi, segments, endpoint=False)
            ring = np.cos(angles)[:, None] * u[None, :] + np.sin(angles)[:, None] * v[None, :]
            verts = np.vstack([-0.5 * length * ax + radius * ring, 0.5 * length * ax + radius * ring,
                               (-0.5 * length * ax)[None, :], (0.5 * length * ax)[None, :]])
            bc, tc = 2 * segments, 2 * segments + 1
            faces = []
            for i in range(segments):
                j = (i + 1) % segments
                faces.extend(((i, j, segments + j), (i, segments + j, segments + i),
                              (bc, j, i), (tc, segments + i, segments + j)))
            return verts, np.array(faces, dtype=np.int32)

        outer_pts, outer_faces = cyl(1.0, 20.0, 1024)
        inner_pts, _inner_faces = cyl(0.9, 10.0, 1024)
        calls = [0]
        budget = 64

        def counted(pt, tri):
            calls[0] += 1
            if calls[0] > budget:
                raise AssertionError(f"scalar _on_surface budget ({budget}) exceeded")
            return contact._on_surface(pt, tri)

        self.assertFalse(contact.surface_touch(outer_pts, outer_faces, inner_pts, counted))
        self.assertEqual(calls[0], 0)
        # Verify per-triangle plane/OBB filter rejects distant faces even when PCA cannot align (two skewed tubes).
        outer_pts2 = outer_pts @ np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
        combined_pts = np.vstack([outer_pts, outer_pts2])
        combined_faces = np.vstack([outer_faces, outer_faces + len(outer_pts)])
        calls[0] = 0
        self.assertFalse(contact.surface_touch(combined_pts, combined_faces, inner_pts[:64], counted))
        self.assertEqual(calls[0], 0)
        # Degenerate segment interior and skinny touching triangle still report True.
        deg = np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [2.0, 0.0, 0.0]], dtype=np.float64)
        self.assertTrue(contact.surface_touch(deg, np.array([[0, 1, 2]], dtype=np.int32), np.array([[1.0, 0.0, 0.0]])))
        s = 2.0 ** -9 + 2.0 ** -25
        skinny = np.array([[0.0, 0.0, 0.0], [-1.0, 0.0, 1.0], [-1.0, s, 1.0]], dtype=np.float64)
        self.assertTrue(contact.surface_touch(skinny, np.array([[0, 1, 2]], dtype=np.int32),
                                              np.array([[-0.5, s / 8.0, 0.5]])))

    def test_surface_touch_builds_frames_only_for_surviving_leaves(self):
        """r13 SHOULD: on a dense nested cavity with surviving leaves, _triangle_frames runs only on leaf subsets
        (<= 32 faces), never upfront on the full shell."""
        ax = np.array([1.0, 1.0, 1.0], dtype=np.float64)
        ax /= np.linalg.norm(ax)
        u = np.cross(ax, np.array([1.0, 0.0, 0.0], dtype=np.float64))
        u /= np.linalg.norm(u)
        v = np.cross(ax, u)

        def dense_cyl(radius, length, segs, rings):
            angles = np.linspace(0.0, 2.0 * math.pi, segs, endpoint=False)
            zs = np.linspace(-0.5 * length, 0.5 * length, rings + 1)
            ring = np.cos(angles)[:, None] * u[None, :] + np.sin(angles)[:, None] * v[None, :]
            pts = (zs[:, None, None] * ax[None, None, :] + radius * ring[None, :, :]).reshape(-1, 3)
            r = np.arange(rings, dtype=np.int32)[:, None]
            s = np.arange(segs, dtype=np.int32)[None, :]
            s1 = (s + 1) % segs
            i00, i01 = (r * segs + s).ravel(), (r * segs + s1).ravel()
            i10, i11 = ((r + 1) * segs + s).ravel(), ((r + 1) * segs + s1).ravel()
            faces = np.vstack([np.column_stack([i00, i01, i11]), np.column_stack([i00, i11, i10])])
            return pts, faces

        outer_pts, outer_faces = dense_cyl(1.0, 20.0, 128, 64)   # 16,384 triangles.
        # Inner points plus one point 0.01% inward from a face centroid so at least one leaf survives 6-axis bounds.
        mid = outer_pts[outer_faces[0]].mean(axis=0)
        inner_pts = np.vstack([dense_cyl(0.999, 10.0, 32, 8)[0], (mid * 0.9999)[None, :]])
        tf_sizes = []
        orig_tf = contact._triangle_frames

        def spy_tf(tris_s, pad):
            tf_sizes.append(len(tris_s))
            return orig_tf(tris_s, pad)

        with patch.object(contact, "_triangle_frames", new=spy_tf):
            self.assertFalse(contact.surface_touch(outer_pts, outer_faces, inner_pts))
        self.assertTrue(tf_sizes, "expected at least one surviving leaf candidate")
        self.assertLessEqual(max(tf_sizes), 32)

    def test_nested_save_pre_backup_copy_does_not_consume_pending(self):
        """r9 MUST 3: a save_pre backup copy (and any nested save while the answer is in flight) leaves _pending intact."""
        mod, _wm, _timers, published, in_flight, open_q, _depth, _bpy = self._load_save_continue(
            question=5, open_questions=(5,))
        mod.wait_for_save("/proj/A.blend", before_question=4)
        open_q.discard(5)
        in_flight.add(5)
        # Inner backup Save Copy during save_pre.
        mod._after_write("/proj/backup.blend", 0, True)
        self.assertEqual(mod.pending(), "/proj/A.blend")
        self.assertEqual(published, [])
        # Even a nested non-copy save while outer answer 5 is still in flight keeps _pending intact.
        mod._after_write("/proj/other.blend", 0, False)
        self.assertEqual(mod.pending(), "/proj/A.blend")
        # Outer working save lands with answer=5 -> publishes immediately before save_post.
        in_flight.discard(5)
        mod._after_write("/proj/A.blend", 5, False)
        self.assertEqual(published, ["/proj/A.blend"])
        self.assertIsNone(mod.pending())

    def test_direct_capture_ignores_reentrant_same_path_save_and_delivers_via_live_windows(self):
        """r9 MUST 4, r10 MUST 4, r10 SHOULD 5: direct Save Version uses write depth so a re-entrant same-path
        save_pre write cannot steal capture; deferred reporting uses live_windows.deferred with live fallback."""
        import types
        mod, wm, timers, published, _in_flight, _open_q, depth, fake_bpy = self._load_save_continue(depth=0)
        args = (Path("/proj/A.blend"), Path("/proj/A versions"), (1, 2), "/proj/A.blend", None)
        with mod.capture_direct("/proj/A.blend", args) as box:
            depth[0] = 2   # Inner re-entrant non-copy save_pre to the same path must NOT steal capture.
            mod._after_write("/proj/A.blend", 0, False)
            self.assertFalse(box["done"])
            depth[0] = 1   # Outer working write lands -> captures and publishes.
            mod._after_write("/proj/A.blend", 0, False)
            self.assertTrue(box["done"])
            self.assertEqual(box["receipt"], {"saved": "/proj/A.blend", "version": "direct v001.blend"})
        self.assertEqual(published, [args])

        # Deferred report waits while owning window is screenless, then falls back to another live window when closed.
        owning_screenless = types.SimpleNamespace(screen=None, as_pointer=lambda: 101, session_uid=101)
        fallback_live = types.SimpleNamespace(screen=types.SimpleNamespace(areas=[], is_temporary=False),
                                              as_pointer=lambda: 202, session_uid=202)
        wm.windows = [owning_screenless, fallback_live]
        fake_bpy.context.window = owning_screenless
        mod._queue_outcome("ok", {"saved": "/proj/A.blend", "version": "A v001.blend"})
        step = timers[-1][0]
        self.assertEqual(step(), 0.05)   # Waiting for screenless owning window to settle.
        self.assertFalse(fake_bpy.ops.angelo.save_version_publish.called)
        wm.windows = [fallback_live]     # Owning window closed -> falls back to live window.
        self.assertIsNone(step())
        fake_bpy.ops.angelo.save_version_publish.assert_called_once_with('INVOKE_DEFAULT')

    def test_tidy_uses_shared_attribute_types_bmesh_layers_table(self):
        from angelo_agent import attribute_types
        known = set(attribute_types.FIELDS) | set(attribute_types.UNREAD)
        self.assertTrue(set(attribute_types.BMESH_LAYERS) <= known)
        tidy_src = (ROOT / "scripts/addons_core/angelo_agent/helpers_tidy.py").read_text(encoding="utf-8")
        self.assertIn("LAYER_TYPES = attribute_types.BMESH_LAYERS", tidy_src)
        reports_src = (ROOT / "scripts/addons_core/angelo_agent/helpers_reports.py").read_text(encoding="utf-8")
        self.assertIn("Answer Angelo's question about saving; the numbered copy follows the save", reports_src)
        self.assertNotIn("Answer Blender's question about saving", reports_src)


if __name__ == "__main__":
    unittest.main()
