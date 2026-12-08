# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fasteners, grilles and cloth without Blender (``detail_pieces_spec``, ``detail_pieces_ops``, the card's Pieces
page): parameters, refusals with a reason, automatic sizes in proportion to the faces, the moved-in outline and the
heads and cells a call makes, the declaration (registers, schema valid, every parameter an operator property of
``angelo.detail_pieces`` with the same default), the checks naming each fault, and the card's page fitting with
the parameters it hands the operator. Contract: doc/angelo/detail_kit.rst, "Fasteners, grilles and cloth".

Held-out shapes: none of the outlines below (a concave L, a sliver, a skewed quad, a 1 cm plate, a 40 m wall) is
the shape the node was written on.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
import sys
import unittest
from pathlib import Path

import numpy as np

try:
    import jsonschema
except ImportError:  # CI installs it (run_host_tests --max-skips 0).
    jsonschema = None
from host_test_policy import required_skip  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import card_kit as kit, detail_card, detail_pieces_ops as ops  # noqa: E402
from angelo_agent import detail_pieces_spec as spec, detail_spec, wrapped_ops  # noqa: E402
from test_native_detail_card import enabled, layout  # noqa: E402
from test_native_detail_ops import _default  # noqa: E402
from test_native_scatter_card import VIEW, texts  # noqa: E402

Z = np.array([0.0, 0.0, 1.0])


def rect(w, h, origin=(0.0, 0.0)):
    x, y = origin
    return np.array([[x, y, 0.0], [x + w, y, 0.0], [x + w, y + h, 0.0], [x, y + h, 0.0]])


class ParameterTests(unittest.TestCase):
    def test_defaults_fill_and_every_kind_checks(self):
        for kind in spec.KINDS:
            out = spec.check_pieces({"kind": kind})
            self.assertEqual(set(out), set(spec.PIECE_DEFAULTS))
            self.assertEqual(out["kind"], kind)

    def test_another_kinds_value_is_refused_not_ignored(self):
        with self.assertRaises(detail_spec.DetailError) as raised:
            spec.check_pieces({"kind": "GRILLE", "size": 0.1})
        self.assertIn("size", str(raised.exception))
        self.assertIn("GRILLE", str(raised.exception))
        spec.check_pieces({"kind": "GRILLE", "margin": 0.1})   # Read by GRILLE and FASTENERS alike.
        spec.check_pieces({"kind": "CLOTH", "size": 0.0})       # A default is never stray.
        spec.check_pieces({"kind": "CLOTH", "opening": 0.6000000238418579})   # Nor a float32 default.
        with self.assertRaises(detail_spec.DetailError):
            spec.check_pieces({"kind": "GRILLE", "seed": 3})   # Nothing in a grille is seeded.

    def test_values_out_of_range_are_refused(self):
        for params in ({"opening": 0.99}, {"kind": "CLOTH", "variation": 2.0}, {"head": "NAIL"},
                       {"kind": "GRILLE", "through": 1}, {"seed": -1}, {"faces": "ATTRIBUTE"}, {"size": -1.0},
                       {"faces": "ATTRIBUTE", "attribute": ".select_poly"}):
            with self.assertRaises(detail_spec.DetailError, msg=params):
                spec.check_pieces(dict({"kind": "FASTENERS"}, **params) if "kind" not in params else params)

    def test_automatic_sizes_follow_the_faces(self):
        for kind in spec.KINDS:
            small = spec.resolve_pieces(spec.check_pieces({"kind": kind}), 0.01)
            large = spec.resolve_pieces(spec.check_pieces({"kind": kind}), 100.0)
            for key in {"FASTENERS": ("size", "spacing", "margin"), "GRILLE": ("cell_size", "depth", "margin"),
                        "CLOTH": ("cell_size", "puff")}[kind]:
                self.assertAlmostEqual(large[key] / small[key], 100.0, places=6, msg=(kind, key))

    def test_no_area_and_overlapping_heads_are_refused_with_a_reason(self):
        with self.assertRaises(detail_spec.DetailError) as raised:
            spec.resolve_pieces(spec.check_pieces({}), 0.0)
        self.assertEqual(raised.exception.details["reason"], "no_area")
        with self.assertRaises(detail_spec.DetailError) as raised:
            spec.resolve_pieces(spec.check_pieces({"size": 0.1, "spacing": 0.05}), 1.0)
        self.assertEqual(raised.exception.details["reason"], "spacing_too_close")
        spec.resolve_pieces(spec.check_pieces({"size": 0.1, "spacing": 0.05, "layout": "CORNERS"}), 1.0)


class OutlineTests(unittest.TestCase):
    def test_a_rectangles_outline_moves_in_by_the_margin(self):
        moved = spec.inset_outline(rect(2.0, 1.0), Z, 0.1)
        np.testing.assert_allclose(moved[:, :2], [[0.1, 0.1], [1.9, 0.1], [1.9, 0.9], [0.1, 0.9]], atol=1e-12)

    def test_every_moved_corner_is_the_margin_from_both_its_sides(self):
        skewed = np.array([[0.0, 0.0, 0.0], [3.0, 0.0, 0.0], [3.6, 1.7, 0.0], [0.4, 2.2, 0.0]])
        moved = spec.inset_outline(skewed, Z, 0.05)
        for i in range(4):
            for a, b in ((skewed[i], skewed[(i + 1) % 4]), (skewed[i - 1], skewed[i])):
                side = (b - a) / np.linalg.norm(b - a)
                self.assertAlmostEqual(abs(np.cross(side, moved[i] - a)[2]), 0.05, places=9)

    def test_a_concave_corner_moves_inside(self):
        ell = np.array([[0, 0, 0], [2, 0, 0], [2, 1, 0], [1, 1, 0], [1, 2, 0], [0, 2, 0]], dtype=float)
        moved = spec.inset_outline(ell, Z, 0.1)
        np.testing.assert_allclose(moved[3, :2], [0.9, 0.9], atol=1e-12)

    def test_a_sharp_corner_is_capped_at_the_miter_limit(self):
        sliver = np.array([[0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [0.0, 0.2, 0.0]])
        moved = spec.inset_outline(sliver, Z, 0.01)
        self.assertLessEqual(np.linalg.norm(moved[1] - sliver[1]), spec.MITER_LIMIT * 0.01 + 1e-12)


class CountTests(unittest.TestCase):
    def test_rows_and_corners_on_a_rectangle(self):
        rows = spec.fastener_counts(rect(2.0, 1.0), Z, 0.1, 0.2, True)
        np.testing.assert_array_equal(rows, [9, 4, 9, 4])   # 1.8 / 0.2 and 0.8 / 0.2, each side's first head.
        np.testing.assert_array_equal(spec.fastener_counts(rect(2.0, 1.0), Z, 0.1, 0.2, False), [1, 1, 1, 1])

    def test_a_face_too_small_for_its_margin_gets_none(self):
        self.assertEqual(spec.fastener_counts(rect(0.15, 2.0), Z, 0.1, 0.2, True).sum(), 0)
        self.assertGreater(spec.fastener_counts(rect(0.25, 2.0), Z, 0.1, 0.2, True).sum(), 0)

    def test_heads_scale_with_the_shape_not_its_units(self):
        for scale in (0.01, 1.0, 40.0):   # A 1 cm plate to a 40 m wall: the same layout at the same ratios.
            counts = spec.fastener_counts(rect(2.0 * scale, 1.0 * scale), Z, 0.1 * scale, 0.2 * scale, True)
            np.testing.assert_array_equal(counts, [9, 4, 9, 4])

    def test_only_strictly_convex_quads_take_a_grid(self):
        self.assertTrue(spec.convex_quad(rect(3.0, 1.0)))
        skewed = np.array([[0.0, 0.0, 0.0], [3.0, 0.0, 0.0], [3.6, 1.7, 0.4], [0.4, 2.2, -0.2]])   # Also warped.
        self.assertTrue(spec.convex_quad(skewed))
        dart = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.5, 0.5, 0.0], [0.0, 2.0, 0.0]])   # Concave at (0.5, 0.5).
        self.assertFalse(spec.convex_quad(dart))
        self.assertFalse(spec.convex_quad(dart[::-1]))   # Either winding.
        flat = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [2.0, 0.0, 0.0], [1.0, 1.0, 0.0]])   # A straight corner.
        self.assertFalse(spec.convex_quad(flat))
        self.assertFalse(spec.convex_quad(rect(1.0, 1.0)[:3]))   # A triangle.
        self.assertEqual(spec.quad_sides(rect(3.0, 1.0)), (3.0, 1.0))

    def test_grid_counts_keep_a_border_and_slots_run_along(self):
        grille = spec.resolve_pieces(spec.check_pieces({"kind": "GRILLE", "cell_size": 0.2, "margin": 0.1}), 1.0)
        self.assertEqual(spec.grid_counts(2.0, 1.0, grille), (9, 4))
        slots = dict(grille, grille_pattern="SLOT")
        self.assertEqual(spec.grid_counts(2.0, 1.0, slots), (2, 4))   # 1.8 / 0.8 along, 0.8 / 0.2 across.
        self.assertEqual(spec.grid_counts(1.0, 2.0, slots), (4, 2))
        self.assertEqual(spec.grid_counts(0.25, 2.0, grille), (0, 0))   # No room inside the border.
        thin = dict(grille, margin=0.0)   # The border is never thinner than BORDER_SHARE of a cell.
        self.assertEqual(spec.grid_counts(2.0, 1.0, thin), (10, 5))
        cloth = spec.resolve_pieces(spec.check_pieces({"kind": "CLOTH", "cell_size": 0.5}), 1.0)
        self.assertEqual(spec.grid_counts(2.0, 0.2, cloth), (4, 1))   # At least one cell each way.

    def test_a_tie_goes_to_the_side_nearer_world_x_whatever_the_winding(self):
        x, y = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
        self.assertTrue(spec.long_u(1.0, 1.0, x, y))
        self.assertFalse(spec.long_u(1.0, 1.0, y, x))
        self.assertTrue(spec.long_u(2.0, 1.0, y, x))   # Not a tie: the longer side.
        self.assertFalse(spec.long_u(1.0, 1.0 + 1e-3, x, y))   # Lengths, not a tie.
        slots = spec.resolve_pieces(spec.check_pieces({"kind": "GRILLE", "grille_pattern": "SLOT",
                                                       "cell_size": 0.2, "margin": 0.1}), 1.0)
        square = rect(2.0, 2.0)
        turned = square[[0, 3, 2, 1]]   # The same face wound the other way (an Apply Scale on a mirror).
        self.assertEqual(spec.estimate([square], [Z], slots), spec.estimate([turned], [-np.array(Z)], slots))
        self.assertEqual(spec.grid_counts(2.0, 2.0, slots, y, x), (9, 2))   # Slots along X, the second side.

    def test_a_grille_reaches_at_least_its_depth_floor(self):
        grille = spec.resolve_pieces(spec.check_pieces({"kind": "GRILLE", "cell_size": 0.2, "depth": 1e-8}), 1.0)
        self.assertGreaterEqual(spec.reach("GRILLE", grille), spec.DEPTH_FLOOR * 0.2)

    def test_the_depth_floor_is_the_deepest_taken_quads_narrower_cell(self):
        """Each quad's floor is a hundredth of its narrower cell side, as grid_counts lays the cells (held out: two
        sizes, slots, a skewed quad, a quad too small to take a grid)."""
        def expected(quads, params):
            floors = []
            for quad in quads:
                length_u, length_v = spec.quad_sides(quad)
                count_u, count_v = spec.grid_counts(length_u, length_v, params)
                if count_u:
                    border = max(params["margin"], spec.BORDER_SHARE * params["cell_size"])
                    inner_u = length_u * (1.0 - 2.0 * min(border / length_u, 0.45))
                    inner_v = length_v * (1.0 - 2.0 * min(border / length_v, 0.45))
                    floors.append(spec.DEPTH_FLOOR * min(inner_u / count_u, inner_v / count_v))
            return max(floors, default=0.0)
        skew = np.array([[0.0, 0.0, 0.0], [1.2, 0.0, 0.0], [1.6, 0.7, 0.0], [0.4, 0.7, 0.0]])
        for pattern in ("ROUND", "SLOT"):
            params = spec.resolve_pieces(spec.check_pieces({"kind": "GRILLE", "cell_size": 0.13, "depth": 1e-6,
                                                            "grille_pattern": pattern}), 1.0)
            for quads in ([rect(1.0, 1.0)], [rect(0.37, 2.9), rect(3.0, 1.1, (5.0, 0.0))], [skew],
                          [rect(1.0, 1.0), rect(0.02, 0.02, (4.0, 0.0))]):
                groups = {4: (np.array(quads), np.tile(Z, (len(quads), 1)))}
                floor = spec.depth_floor(groups, params)
                self.assertGreater(floor, params["depth"], (pattern, len(quads)))
                self.assertAlmostEqual(floor, expected(quads, params), delta=1e-12)
        params = spec.resolve_pieces(spec.check_pieces({"kind": "GRILLE", "cell_size": 0.13}), 1.0)
        self.assertEqual(spec.depth_floor({4: (np.array([rect(0.02, 0.02)]), np.array([Z]))}, params), 0.0)
        self.assertEqual(spec.depth_floor({3: (np.zeros((1, 3, 3)), np.array([Z]))}, params), 0.0)
        cloth = spec.resolve_pieces(spec.check_pieces({"kind": "CLOTH", "cell_size": 0.13}), 1.0)
        self.assertEqual(spec.depth_floor({4: (np.array([rect(1.0, 1.0)]), np.array([Z]))}, cloth), 0.0)

    def test_estimates_count_heads_and_cells(self):
        faces = [rect(2.0, 1.0), rect(1.0, 1.0, (5.0, 0.0))]
        fast = spec.resolve_pieces(spec.check_pieces({"size": 0.05, "spacing": 0.2, "margin": 0.1}), 1.0)
        self.assertEqual(spec.estimate(faces, [Z, Z], fast), 26 + 16)
        grille = spec.resolve_pieces(spec.check_pieces({"kind": "GRILLE", "cell_size": 0.2, "margin": 0.1}), 1.0)
        self.assertEqual(spec.estimate(faces, [Z, Z], grille), 36 + 16)
        tri = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 2.0, 0.0]])
        dart = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.5, 0.5, 0.0], [0.0, 2.0, 0.0]])
        self.assertEqual(spec.estimate([tri, dart], [Z, Z], grille), 0)   # Faces that stay as they are.

    def test_the_one_pass_count_matches_the_per_face_count(self):
        rng = np.random.default_rng(7)   # Random convex, concave and warped faces of 3 to 7 corners, any units.
        polygons, normals = [], []
        for k in (3, 4, 4, 4, 5, 6, 7) * 30:
            angles = np.sort(rng.uniform(0.0, 2.0 * math.pi, k))
            radius = rng.uniform(0.2, 1.0, k) * 10.0 ** rng.uniform(-2, 2)
            poly = np.stack([radius * np.cos(angles), radius * np.sin(angles), rng.normal(0.0, 0.01, k)], axis=1)
            polygons.append(poly)
            normals.append(Z)
        for params in ({"size": 0.05, "spacing": 0.2, "margin": 0.08}, {"layout": "CORNERS", "margin": 0.3},
                       {"kind": "GRILLE", "cell_size": 0.1, "margin": 0.05},
                       {"kind": "GRILLE", "cell_size": 0.3, "grille_pattern": "SLOT"},
                       {"kind": "CLOTH", "cell_size": 0.25}):
            resolved = spec.resolve_pieces(spec.check_pieces(params), 1.0)
            per_face = 0
            for poly, normal in zip(polygons, normals):
                if resolved["kind"] == "FASTENERS":
                    per_face += int(spec.fastener_counts(poly, normal, resolved["margin"], resolved["spacing"],
                                                         resolved["layout"] == "ROWS").sum())
                elif spec.convex_quad(poly):
                    unit = lambda v: v / np.linalg.norm(v)   # noqa: E731
                    u, w = spec.grid_counts(*spec.quad_sides(poly), resolved, unit(poly[1] - poly[0]),
                                            unit(poly[3] - poly[0]))
                    per_face += u * w
            self.assertEqual(spec.estimate(polygons, normals, resolved), per_face, params)

    def test_every_refusal_has_a_reason_for_the_card(self):
        reasons = set()
        for call in (lambda: spec.resolve_pieces(spec.check_pieces({}), 0.0),
                     lambda: spec.resolve_pieces(spec.check_pieces({"size": 1.0, "spacing": 0.5}), 1.0)):
            try:
                call()
            except detail_spec.DetailError as error:
                reasons.add(error.details["reason"])
        self.assertEqual(reasons, {"no_area", "spacing_too_close"})


def operator_properties():
    import ast
    tree = ast.parse((HERE.parents[2] / "scripts/addons_core/angelo_agent/detail_pieces_ui.py").read_text("utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ANGELO_OT_detail_pieces")
    found = {}
    for item in cls.body:
        if isinstance(item, ast.AnnAssign) and isinstance(item.annotation, ast.Call):
            keywords = {k.arg: k.value for k in item.annotation.keywords}
            node = keywords.get("default")
            if isinstance(node, ast.Subscript) and getattr(node.value, "id", "") == "D":
                found[item.target.id] = spec.PIECE_DEFAULTS[ast.literal_eval(node.slice)]
            else:
                found[item.target.id] = _default(node) if node is not None else None
    return found


class NameAndOrderTests(unittest.TestCase):
    def test_every_working_name_is_reset_at_the_input(self):
        """Each ``_angelo_*`` name a pieces module writes is in spec.PRIVATE, which the groups remove at their input."""
        import ast
        addon = HERE.parents[2] / "scripts" / "addons_core" / "angelo_agent"
        found = set()
        for path in sorted(addon.glob("detail_pieces_*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("_angelo_"):
                    found.add(node.value)
        self.assertTrue(found)
        self.assertEqual(sorted(found - set(spec.PRIVATE)), [])

    def test_pieces_builders_use_no_optional_boolean_solver(self):
        """Pieces node builders never emit GeometryNodeMeshBoolean (MANIFOLD/EXACT are optional CMake deps whose
        missing solver silently produces empty screw heads on builds with WITH_MANIFOLD=OFF)."""
        import ast
        addon = HERE.parents[2] / "scripts" / "addons_core" / "angelo_agent"
        offenders = []
        for path in sorted(addon.glob("detail_pieces_*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and node.value in ("GeometryNodeMeshBoolean", "MANIFOLD"):
                    offenders.append((path.name, node.value))
        self.assertEqual(offenders, [])

    def test_the_axis_order_needs_no_winding(self):
        """Swapping the two sides never changes which comes first (held out: walls in YZ and XZ, mirrored squares,
        random pairs), and two distinct sides always have an order."""
        r2 = math.sqrt(0.5)
        pairs = [((0, 1, 0), (0, 0, 1)), ((1, 0, 0), (0, 0, 1)), ((0, r2, r2), (0, r2, -r2)),
                 ((r2, r2, 0), (-r2, r2, 0))]
        rng = np.random.default_rng(7)
        for _ in range(500):
            a, b = rng.normal(size=3), rng.normal(size=3)
            pairs.append((a / np.linalg.norm(a), b / np.linalg.norm(b)))
        for a, b in pairs:
            self.assertNotEqual(bool(spec.axis_first(a, b)), bool(spec.axis_first(b, a)), (a, b))
        a, b = np.array([p[0] for p in pairs], dtype=float), np.array([p[1] for p in pairs], dtype=float)
        np.testing.assert_array_equal(spec.long_u(np.ones(len(a)), np.ones(len(a)), a, b),
                                      ~spec.long_u(np.ones(len(a)), np.ones(len(a)), b, a))


class DeclarationTests(unittest.TestCase):
    def test_it_registers(self):
        self.assertEqual(sorted(wrapped_ops.register(ops.WRAPPED_OPS)), ["detail_pieces"])

    def test_the_schema_is_valid_and_its_defaults_validate(self):
        if jsonschema is None:
            self.skipTest(required_skip("jsonschema"))
        schema = ops.PIECE_PARAMETERS
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.validate({k: v["default"] for k, v in schema["properties"].items()}, schema)

    def test_every_parameter_is_an_operator_property_with_the_same_default(self):
        properties = operator_properties()
        self.assertEqual(set(ops.PIECE_PARAMETERS["properties"]), set(spec.PIECE_DEFAULTS))
        for name, item in ops.PIECE_PARAMETERS["properties"].items():
            self.assertIn(name, properties)
            default = properties[name]
            default = list(default) if isinstance(default, (list, tuple)) else default
            self.assertEqual(default, item["default"], name)
            spec_default = spec.PIECE_DEFAULTS[name]
            self.assertEqual(list(spec_default) if isinstance(spec_default, tuple) else spec_default,
                             item["default"], name)


def snapshots(kind="FASTENERS", **changes):
    receipt = {"object": "Hull", "modifier": "Angelo Fasteners", "kind": kind, "pieces": 40, "unit": "heads",
               "chosen_faces": 6, "unchosen_faces": 4, "input_faces": 10, "capped": False, "limit": spec.limit(kind),
               "kept_faces": 10 if kind == "FASTENERS" else 4, "reach": 0.045, "mesh_unchanged": True,
               "bounds": [[-1, -1, -1], [1, 1, 1.04]], "source_bounds": [[-1, -1, -1], [1, 1, 1]],
               "sizes": {}, "seed": 0}
    receipt.update(changes)
    before = {"target": {"digest": "d", "modifiers": []}}
    after = {"target": {"digest": "d", "modifiers": [["Angelo Fasteners", "NODES"]]}, "detail": receipt}
    return before, after


def failed(checks):
    return [c["name"] for c in checks if not c["passed"]]


class CheckTests(unittest.TestCase):
    def test_a_good_result_passes_for_every_kind(self):
        for kind in spec.KINDS:
            self.assertEqual(failed(ops.piece_checks({}, *snapshots(kind))), [], kind)
        self.assertEqual(set(ops.piece_receipt(snapshots()[1])),
                         {"object", "modifier", "kind", "pieces", "unit", "sizes", "seed"})
        after = snapshots("GRILLE")[1]
        after["detail"].update(notes=["depth raised"], depth_floor=0.002)
        self.assertEqual(ops.piece_receipt(after)["notes"], ["depth raised"])   # The agent sees the notice.
        self.assertEqual(ops.piece_receipt(after)["depth_floor"], 0.002)

    def test_each_fault_is_named(self):
        for changes, name in (({"pieces": 0}, "pieces_made"), ({"mesh_unchanged": False}, "mesh_unchanged"),
                              ({"kept_faces": 9}, "faces_kept"), ({"capped": True}, "within_limit"),
                              ({"pieces": spec.MAX_FASTENERS + 1}, "within_limit"),
                              ({"bounds": [[-1, -1, -1], [1, 1, 1.2]]}, "within_reach")):
            self.assertIn(name, failed(ops.piece_checks({}, *snapshots(**changes))), changes)
        before, after = snapshots()
        after["target"]["modifiers"].append(["Other", "NODES"])
        self.assertIn("one_modifier", failed(ops.piece_checks({}, before, after)))

    def test_a_grid_keeps_at_least_the_faces_outside_the_choice(self):
        self.assertEqual(failed(ops.piece_checks({}, *snapshots("GRILLE", kept_faces=6))), [])   # Some left as were.
        self.assertIn("faces_kept", failed(ops.piece_checks({}, *snapshots("GRILLE", kept_faces=3))))
        grown = snapshots("GRILLE", reach=0.0, bounds=[[-1, -1, -1], [1, 1, 1.01]])
        self.assertIn("within_reach", failed(ops.piece_checks({}, *grown)))

    def test_the_reach_covers_each_kinds_whole_shape(self):
        system = spec
        self.assertGreaterEqual(system.reach("FASTENERS", {"size": 1.0}), (0.5 ** 2 + 0.42 ** 2) ** 0.5)
        self.assertGreaterEqual(system.reach("CLOTH", {"puff": 0.1, "cell_size": 1.0}), 0.1 + 0.03 * 1.5)
        self.assertEqual(system.reach("GRILLE", {"depth": 0.2, "cell_size": 0.2}), 0.2)


class CardTests(unittest.TestCase):
    def test_the_page_waits_for_a_mesh_and_names_its_add(self):
        plan = layout(self, detail_card.DetailCard("pieces", None, []))
        self.assertIn("Make a mesh active to add pieces", texts(plan))
        self.assertFalse(enabled(plan, "apply", "pieces"))
        card = detail_card.DetailCard("pieces", "Hull", [])
        for kind, label in (("FASTENERS", "Add Fasteners"), ("GRILLE", "Add Grille"), ("CLOTH", "Add Cloth")):
            card.state["piece_kind"] = kind
            plan = layout(self, card)
            self.assertTrue(any(label in str(op) for op in plan.ops), label)   # The button's own label.
            self.assertTrue(enabled(plan, "apply", "pieces"))

    def test_each_kinds_choices_hand_the_operator_checked_parameters(self):
        card = detail_card.DetailCard("pieces", "Hull", [])
        for kind, extra in (("FASTENERS", {"head": "BOLT", "layout": "CORNERS"}), ("GRILLE", {"grille": "mesh"}),
                            ("CLOTH", {"cloth": "DIAMONDS"})):
            card.state.update(piece_kind=kind, faces="FACING", **extra)
            params, scale = detail_card.piece_params(card.state)
            checked = spec.check_pieces(params)   # Never another kind's value.
            self.assertEqual(checked["kind"], kind)
            self.assertEqual(checked["direction"], [0.0, 0.0, 1.0])
            self.assertEqual(scale, 1.0)
        self.assertEqual((checked["cloth_pattern"]), "DIAMONDS")
        card.state.update(piece_kind="GRILLE", grille="mesh")
        params = spec.check_pieces(detail_card.piece_params(card.state)[0])
        self.assertEqual((params["grille_pattern"], params["through"]), ("SQUARE", True))

    def test_it_fits_small_regions_and_large_scales(self):
        card = detail_card.DetailCard("pieces", "A mesh with a rather long name", [])
        for kind in spec.KINDS:
            card.state["piece_kind"] = kind
            for region, scale in (((480, 900), 0.8), ((1200, 900), 1.0), ((1600, 1400), 2.0), ((2400, 2200), 4.0)):
                layout(self, card, region, scale)

    def test_a_grilles_result_offers_no_new_seed(self):
        card = detail_card.DetailCard("pieces", "Hull", [])
        card.result, card.made = "18 grille openings on Hull", None   # What Add leaves for a grille.
        plan = card.layout(VIEW, 1200, 900, 1.0, kit.UiState())
        self.assertFalse(any(name == "reseed" for _rect, name, _value in plan.hits))
        self.assertIn("Change any value on the modifier.", texts(plan))
        self.assertNotIn("New Seed", texts(plan))
        card.made = ("Hull", "Angelo Cloth")
        plan = card.layout(VIEW, 1200, 900, 1.0, kit.UiState())
        self.assertTrue(any(name == "reseed" for _rect, name, _value in plan.hits))

    def test_the_refusal_reads_in_the_persons_words(self):
        error = detail_spec.DetailError("about 99999 heads", code="LIMIT_EXCEEDED",
                                        details={"reason": "too_many_pieces"})
        self.assertIn("too many pieces", detail_card.refusal_text(error, "Hull"))
        room = detail_spec.DetailError("no chosen face has room", code="VALIDATION", details={"reason": "no_room"})
        self.assertIn("has room", detail_card.refusal_text(room, "Hull", "pieces"))
        instances = detail_spec.DetailError("instances", code="VALIDATION", details={"reason": "has_instances"})
        self.assertIn("adding pieces", detail_card.refusal_text(instances, "Hull", "pieces"))
        self.assertIn("adding panels", detail_card.refusal_text(instances, "Hull", "panels"))
        self.assertIn("add pieces", texts(layout(self, detail_card.DetailCard("pieces", None, []))))


if __name__ == "__main__":
    unittest.main()
