# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The automatic cage of a high-to-low texture set, with real Cycles bakes (doc/angelo/long_jobs.rst, "Automatic
cage").

Run through ``run_native_suites.py --include test_blender_bake_auto_cage`` or an isolated Angelo with --background
--factory-startup --python-exit-code 1 --python <this file> -- <receipt.json>.

A dense plane is baked from a thin slab over it (one material) and one narrow part rising far above one vertex
(another material), rarer than the single extrusion's quantile: the measured distances leave it out
(``missed_share``), so the bake uses a per-vertex cage, and the texel over that vertex holds the tall part's colour,
where one extrusion bakes the slab's or nothing. The same on a held-out shape: a low sphere under a high sphere
with one long spike. Nothing of the cage stays behind, and the person's bake settings are as they were.

Mirrored sources (an object scaled -1 on one axis, which Blender draws by its faces' own winding): an open sheet
above the plane, wound either way, is reached (two-sided, as Blender's bake ray meets it) and baked; a mirrored closed
slab holding the plane keeps inside and outside (its faces read as drawn). Held out: a mirrored plane under an
unmirrored slab. Before 2.3.0 the measurement read world winding: the mirrored slab and plane came out uncovered.

The walk, on Blender's own BVH (``bake_cage_host``): a ray crossing exactly ``MAX_HITS`` (256) surfaces is measured, one
crossing 257 is refused with the translated reason before any bake; a thin slab beyond the one holding the plane is
counted (both its faces) with a source far off to the side, whose size never widens the step past a hit; an oblique
ray far from the origin keeps to its line over 256 restarts, a reach holds across restarts rounded up and down
(either side of the 257th surface; to the end of the sources, every surface), and a hit is placed by Blender's own
distance, never its rounded position; a flat
polygon is probed along Blender's own normal for it, read from the mesh (a warped quad's, not its triangles'). A target
changed after its distances were measured (scaled, flattened, scaled unevenly or moved between a job's steps): the
step refuses (``bake_maps_steps.TARGET_CHANGED``, a start refusal with its template), never raising otherwise and
never baking with the old distances. Distances under bake_cage.RESOLVE single-precision steps at the target's
largest coordinate (where its rays start) are refused (a million units out), the same offsets near the origin
measured, a source far off (the thin-slab case) never counting. A cage walk past the
cap (its rays run on below the surface, where no
measurement walks) reaches admission's refusal.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import bpy
import numpy
from mathutils import Matrix

assert "--factory-startup" in sys.argv and bpy.app.background, "Use an isolated factory-startup background instance"
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bake_maps_fixtures as fx  # noqa: E402
from angelo_agent import bake_cage_host  # noqa: E402

SIZE = 128
RESULTS = {"DEV": {}, "HELD_OUT": {}}
REQUEST = {"resolution": [SIZE, SIZE], "margin": 2, "packing": "SEPARATE", "format": "PNG", "output": "maps",
           "maps": ["BASE_COLOR"]}
SLAB, TALL = (0.8, 0.1, 0.1), (0.1, 0.2, 0.9)


def coloured(name, colour):
    material = bpy.data.materials.new(name)
    material.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (*colour, 1.0)
    return material


def box(name, size, location, material):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=location)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = size
    bpy.ops.object.transform_apply(scale=True)
    obj.data.materials.append(material)
    return obj


class Case(unittest.TestCase):
    group = "DEV"

    def setUp(self):
        fx.scene_setup()
        self.folder = Path(tempfile.mkdtemp(prefix="bake-auto-cage-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.record = RESULTS[self.group].setdefault(self.id().rsplit(".", 1)[-1], {})

    def bake_at(self, low, sources, uv):
        before = sorted(obj.name for obj in bpy.data.objects), sorted(mesh.name for mesh in bpy.data.meshes)
        plan, _entries, _facts, sums = fx.bake([low], REQUEST, self.folder, sources, measure=True)[0]
        self.record["measured"] = plan.measured
        after = sorted(obj.name for obj in bpy.data.objects), sorted(mesh.name for mesh in bpy.data.meshes)
        self.assertEqual(after, before, "the cage stayed behind")
        bake = bpy.context.scene.render.bake
        self.assertEqual((bake.cage_extrusion, bake.max_ray_distance), (0.0, 0.0))
        colour = sums["BASE_COLOR"][0][1]
        u, v = uv
        texel = colour[int(v * SIZE), int(u * SIZE)]
        self.record["texel"] = [round(float(c), 3) for c in texel]
        return plan, texel


class DevCases(Case):
    def test_a_tall_part_over_one_vertex(self):
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=41, y_subdivisions=41, size=40.0)
        low = bpy.context.active_object
        low.data.materials.append(bpy.data.materials.new("Low"))
        slab = box("Slab", (40.0, 40.0, 0.1), (0.0, 0.0, 0.0), coloured("Slab", SLAB))
        tall = box("Tall", (1.0, 1.0, 4.0), (0.0, 0.0, 2.0), coloured("Tall", TALL))
        plan, texel = self.bake_at(low, [slab, tall], (0.5, 0.5))
        self.assertGreater(plan.measured["missed_share"], 0.0, "one extrusion leaves the tall part out")
        self.assertIn("cage", plan.measured)
        self.assertEqual(plan.measured["cage"]["missed_share"], 0.0)
        numpy.testing.assert_allclose(texel[:3], TALL, atol=0.03)

    def test_a_target_also_in_an_excluded_collection(self):
        # The cage goes where the view layer evaluates it: a collection of the target's that is excluded (here
        # its first) would leave the cage unevaluated and the bake without it.
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=41, y_subdivisions=41, size=40.0)
        low = bpy.context.active_object
        low.data.materials.append(bpy.data.materials.new("Low"))
        scene = bpy.context.scene
        excluded, shown = bpy.data.collections.new("Excluded"), bpy.data.collections.new("Shown")
        for collection in (excluded, shown):
            scene.collection.children.link(collection)
        for collection in list(low.users_collection):
            collection.objects.unlink(low)
        excluded.objects.link(low)
        shown.objects.link(low)
        bpy.context.view_layer.layer_collection.children["Excluded"].exclude = True
        self.assertEqual(bake_cage_host._home(low, bpy.context), shown)
        slab = box("Slab", (40.0, 40.0, 0.1), (0.0, 0.0, 0.0), coloured("Slab", SLAB))
        tall = box("Tall", (1.0, 1.0, 4.0), (0.0, 0.0, 2.0), coloured("Tall", TALL))
        plan, texel = self.bake_at(low, [slab, tall], (0.5, 0.5))
        self.assertIn("cage", plan.measured)
        numpy.testing.assert_allclose(texel[:3], TALL, atol=0.03)


def sheet(name, half, z, material, down=False):
    bpy.ops.mesh.primitive_plane_add(size=2.0 * half, location=(0.0, 0.0, z))
    obj = bpy.context.active_object
    obj.name = name
    if down:
        obj.data.flip_normals()
    obj.data.materials.append(material)
    return obj


def decoy():
    """A small part far beyond any reach, of another colour: with it the sources' colour varies, so the bake reads the
    texel instead of writing one constant colour; the measurement never reaches it."""
    return box("Decoy", (0.1, 0.1, 0.1), (60.0, 60.0, 60.0), coloured("Decoy", (0.2, 0.9, 0.2)))


def mirrored(obj):
    obj.scale.x = -obj.scale.x
    bpy.context.view_layer.update()
    return obj


class MirroredCases(Case):
    def plane(self):
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=21, y_subdivisions=21, size=4.0)
        low = bpy.context.active_object
        low.data.materials.append(bpy.data.materials.new("Low"))
        return low

    def test_a_mirrored_sheet_above_either_way(self):
        for down in (True, False):
            with self.subTest(down=down):
                fx.scene_setup()
                low = self.plane()
                source = mirrored(sheet("Sheet", 2.5, 0.1, coloured("Sheet", TALL), down=down))
                plan, texel = self.bake_at(low, [source, decoy()], (0.5, 0.5))
                self.record["down" if down else "up"] = plan.measured
                self.assertEqual(plan.measured["covered_share"], 1.0)
                self.assertAlmostEqual(plan.measured["outward"], 0.1, places=4)
                numpy.testing.assert_allclose(texel[:3], TALL, atol=0.03)

    def test_a_scaled_plane_measures_in_its_own_units(self):
        # A uniform scale of 0.5 (mirrored): Blender pushes by the extrusion in the plane's own space, so the measured
        # extrusion is twice the world distance, and the texel bakes.
        low = self.plane()
        low.scale = (-0.5, 0.5, 0.5)
        bpy.context.view_layer.update()
        source = sheet("Sheet", 2.5, 0.1, coloured("Sheet", TALL), down=True)
        plan, texel = self.bake_at(low, [source, decoy()], (0.5, 0.5))
        self.assertAlmostEqual(plan.measured["extrusion"], 0.2 * 1.1, places=4)
        numpy.testing.assert_allclose(texel[:3], TALL, atol=0.03)

    def test_a_mirrored_closed_slab_holds_the_plane(self):
        low = self.plane()
        slab = mirrored(box("Slab", (5.0, 5.0, 0.1), (0.0, 0.0, 0.0), coloured("Slab", SLAB)))
        plan, texel = self.bake_at(low, [slab, decoy()], (0.5, 0.5))
        self.assertEqual(plan.measured["covered_share"], 1.0)
        self.assertAlmostEqual(plan.measured["outward"], 0.05, places=4)
        numpy.testing.assert_allclose(texel[:3], SLAB, atol=0.03)


class RefusalCases(Case):
    """A target whose world matrix is not a similarity (an unapplied non-uniform scale or a shear, its own or a
    parent's): no single extrusion fits, so the bake is refused with the reason and what to do, never baked with
    Blender's defaults. A scale uniform within bake_cage.SIMILAR is measured."""

    def refused(self, low, sources):
        from angelo_agent import bake_maps_facts
        from angelo_agent.job_spec import JobRequestError
        with self.assertRaises(JobRequestError) as raised:
            fx.bake([low], REQUEST, self.folder, sources, measure=True)
        error = raised.exception
        self.record["refusal"] = str(error)
        self.assertEqual((error.template, error.fields), (bake_maps_facts.NON_UNIFORM_SCALE, {"target": low.name}))
        self.assertIn(low.name, str(error))

    def low(self, parent_matrix=None, scale=(1.0, 1.0, 1.0), turn=0.0):
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=21, y_subdivisions=21, size=4.0)
        low = bpy.context.active_object
        low.data.materials.append(bpy.data.materials.new("Low"))
        low.scale, low.rotation_euler = scale, (0.0, 0.0, turn)
        if parent_matrix is not None:
            parent = bpy.data.objects.new("Parent", None)
            bpy.context.scene.collection.objects.link(parent)
            parent.matrix_world = parent_matrix
            low.parent = parent
        bpy.context.view_layer.update()
        return low

    def sources(self):
        return [sheet("Sheet", 2.5, 0.1, coloured("Sheet", TALL), down=True), decoy()]

    def test_a_non_uniform_scale_on_a_parent_only(self):
        self.refused(self.low(Matrix.Diagonal((1.0, 1.0, 3.0, 1.0))), self.sources())

    def test_a_negative_non_uniform_scale(self):
        self.refused(self.low(scale=(-1.0, 2.0, 1.0)), self.sources())

    def test_a_shear_from_a_parent_chain(self):
        self.refused(self.low(Matrix.Diagonal((2.0, 1.0, 1.0, 1.0)), turn=0.785398), self.sources())

    def test_a_collapsed_scale_is_refused_not_raised(self):   # (1, 1, 0): no inverse; refused before any mesh read.
        self.refused(self.low(scale=(1.0, 1.0, 0.0)), self.sources())

    def test_a_nearly_uniform_scale_is_measured(self):
        low = self.low(scale=(1.0, 1.0, 1.0 + 1e-6))
        plan, texel = self.bake_at(low, self.sources(), (0.5, 0.5))
        self.assertAlmostEqual(plan.measured["extrusion"], 0.1 * 1.1, places=4)
        numpy.testing.assert_allclose(texel[:3], TALL, atol=0.03)

    def test_the_card_says_it_before_the_bake(self):
        from types import SimpleNamespace
        from angelo_agent import bake_maps_card_targets, bake_maps_facts
        from angelo_agent.ui_text import iface_
        low = self.low(Matrix.Diagonal((1.0, 1.0, 3.0, 1.0)))
        said = []
        builder = SimpleNamespace(gap=lambda *_args: None, paragraph=lambda text, *_args: said.append(text))
        card = SimpleNamespace(high_to_low=True, pairs=[], active="Low", objects=["Low", "Sheet"],
                               blocks=lambda keys: {key: low for key in keys}, held=SimpleNamespace(label=str))
        bake_maps_card_targets._unmeasurable(card, builder)
        self.assertEqual(said, [iface_(bake_maps_facts.NON_UNIFORM_SCALE, target="Low")])
        low.parent.matrix_world = Matrix.Identity(4)   # Uniform again: nothing said.
        bpy.context.view_layer.update()
        said.clear()
        bake_maps_card_targets._unmeasurable(card, builder)
        self.assertEqual(said, [])


def doubled_triangle(name, z, material, copies=2):
    """``copies`` coincident triangles at height ``z``, each with its own vertices, wound facing -Z, covering the 4 x 4
    plane (a card doubled, as an exporter or a duplicate-in-place leaves it)."""
    corners = [(-10.0, -10.0, 0.0), (0.0, 10.0, 0.0), (10.0, -10.0, 0.0)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(corners * copies, [], [(3 * n, 3 * n + 1, 3 * n + 2) for n in range(copies)])
    mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.location.z = z
    bpy.context.view_layer.update()
    return obj


class DoubledCardCases(Case):
    """A card doubled on the same corners measures exactly as the single card: it is open (two-sided), never a closed
    volume the target is inside (Codex r1 on the release line: the BVH meets both copies as one crossing)."""
    group = "HELD_OUT"

    def measured(self, copies):
        fx.scene_setup()
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=21, y_subdivisions=21, size=4.0)
        low = bpy.context.active_object
        upper = doubled_triangle("Upper", 0.10, coloured("Upper", TALL), copies)
        lower = sheet("Lower", 2.5, -0.05, coloured("Lower", SLAB))
        bpy.context.view_layer.update()
        return bake_cage_host.measure(bpy.context.evaluated_depsgraph_get(), low, [upper, lower])

    def test_a_doubled_card_measures_as_one(self):
        single, doubled = self.measured(1), self.measured(2)
        self.record["measured"] = {"single": single, "doubled": doubled}
        self.assertEqual(doubled, single)


class InverseRefusals(Case):
    """Blender's bake uses an object's inverse world matrix to project onto a target, to cast into a source, and to
    turn normals into object space; when that inverse fails (a zero scale on an axis, a NaN) its rays have no direction
    and every texel gets the map's neutral value, which reads as baked. The bake itself now refuses there
    (object_bake_api.cc), whatever chose the distances, so nothing is published."""
    group = "HELD_OUT"

    def plane(self, name, scale):
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=7, y_subdivisions=7, size=4.0)
        obj = bpy.context.active_object
        obj.name, obj.scale = name, scale
        obj.data.materials.append(coloured(name, SLAB))
        bpy.context.view_layer.update()
        return obj

    def refused(self, target, request, sources=(), name=None):
        with self.assertRaises(Exception) as raised:
            fx.bake([target], request, self.folder, list(sources))
        self.record.setdefault("refusals", []).append(str(raised.exception))
        self.assertIn("%s\" has a zero or invalid scale" % (name or target.name), str(raised.exception))
        self.assertEqual([path for path in self.folder.rglob("*") if path.is_file()], [], "nothing is published")

    def test_a_collapsed_target_with_explicit_distances(self):
        request = dict(REQUEST, maps=["NORMAL"], extrusion=0.05, ray_distance=0.2)
        for scale in ((1.0, 1.0, 0.0), (1.0, float("nan"), 1.0)):
            with self.subTest(scale=scale):
                fx.scene_setup()
                self.refused(self.plane("Low", scale), request, [sheet("Sheet", 2.5, 0.1, coloured("S", TALL))])

    def test_a_collapsed_source(self):
        request = dict(REQUEST, maps=["NORMAL"], extrusion=0.05, ray_distance=0.2)
        source = sheet("Sheet", 2.5, 0.1, coloured("S", TALL))
        source.scale = (1.0, 0.0, 1.0)
        bpy.context.view_layer.update()
        self.refused(self.plane("Low", (1.0, 1.0, 1.0)), request, [source], name="Sheet")

    def test_object_space_normals_of_a_collapsed_object_by_itself(self):
        self.refused(self.plane("Low", (1.0, 1.0, 0.0)), dict(REQUEST, maps=["OBJECT_NORMAL"]))

    def test_a_flat_object_baked_by_itself_still_bakes(self):
        # A varying colour (a checker), so the map needs Blender's bake (a constant would be folded, never baked).
        flat = self.plane("Flat", (1.0, 1.0, 0.0))
        tree = flat.data.materials[0].node_tree
        checker = tree.nodes.new("ShaderNodeTexChecker")
        checker.inputs["Color1"].default_value, checker.inputs["Color2"].default_value = (*SLAB, 1.0), (*TALL, 1.0)
        tree.links.new(checker.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])
        _plan, _entries, _facts, sums = fx.bake([flat], REQUEST, self.folder)[0]
        colour = numpy.asarray(sums["BASE_COLOR"][0][1])
        self.assertEqual(colour.ndim, 3, "baked by Blender, not folded to a constant")
        seen = {tuple(numpy.round(colour[y, x, :3], 1)) for y in range(0, SIZE, 7) for x in range(0, SIZE, 7)}
        self.assertTrue(any(numpy.allclose(c, SLAB, atol=0.1) for c in seen), seen)
        self.assertTrue(any(numpy.allclose(c, TALL, atol=0.1) for c in seen), seen)

    def test_admission_applies_the_bakes_own_rule(self):
        from angelo_agent import job_bake_targets
        from angelo_agent.job_spec import JobRequestError
        check = job_bake_targets.check_transforms
        source = sheet("Sheet", 2.5, 0.1, coloured("S", TALL))
        flat = self.plane("Flat", (1.0, 1.0, 0.0))
        with self.assertRaises(JobRequestError):   # Projected onto by extrusion: inverted.
            check(flat, [source], None, project=True, object_normals=False)
        good_cage, bad_cage = self.plane("Cage", (1.0, 1.0, 0.0)), self.plane("NaNCage", (1.0, float("nan"), 1.0))
        check(flat, [source], good_cage, project=True, object_normals=False)   # A cage is only moved forward.
        with self.assertRaises(JobRequestError) as raised:
            check(flat, [source], bad_cage, project=True, object_normals=False)
        self.assertIn("NaNCage has a zero or invalid scale", str(raised.exception))
        collapsed = sheet("Collapsed", 2.5, 0.2, coloured("C", TALL))
        collapsed.scale.y = 0.0
        bpy.context.view_layer.update()
        with self.assertRaises(JobRequestError):   # Every source is inverted.
            check(self.plane("Low", (1.0, 1.0, 1.0)), [collapsed], None, project=True, object_normals=False)
        check(flat, [], None, project=False, object_normals=False)   # Baked by itself: only moved forward.
        with self.assertRaises(JobRequestError):   # Object-space normals invert it.
            check(flat, [], None, project=False, object_normals=True)
        with self.assertRaises(JobRequestError):   # Never a non-finite matrix, even moved forward.
            check(self.plane("NaNLow", (1.0, float("nan"), 1.0)), [], None, project=False, object_normals=False)

    def test_a_flat_target_with_a_custom_cage_bakes(self):
        # A custom cage's rays run between forward-placed points: the target's own inverse is never used.
        # The invoked counterpart (INVOKE_DEFAULT with custom cage renamed in object_bake_pre) lives in the GUI
        # suite test_blender_bake_maps_agent_start.py (bake_copy_scope_fixtures.flat_target_invoked_custom_cage_rename)
        # because --background dispatches bake_exec rather than bake_invoke.
        low = self.plane("Low", (1.0, 1.0, 0.0))
        cage = self.plane("Cage", (1.0, 1.0, 1.0))
        cage.location.z = 0.2
        bpy.context.view_layer.update()
        source = sheet("Sheet", 2.5, 0.1, coloured("S", TALL))
        _plan, _entries, _facts, sums = fx.bake([low], REQUEST, self.folder, [source, decoy()], cage=cage)[0]
        colour = numpy.asarray(sums["BASE_COLOR"][0][1])
        numpy.testing.assert_allclose(colour[SIZE // 2, SIZE // 2][:3], TALL, atol=0.05)


def slabs(name, count, material, gap=0.05, thick=0.01):
    """One source mesh of ``count`` closed slabs stacked along +Z, the first holding the plane (z = 0): a ray up from
    the plane crosses ``2 * count - 1`` faces."""
    import bmesh
    bm = bmesh.new()
    for index in range(count):
        matrix = Matrix.Translation((0.0, 0.0, index * gap)) @ Matrix.Diagonal((5.0, 5.0, thick, 1.0))
        bmesh.ops.create_cube(bm, size=1.0, matrix=matrix)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.data.materials.append(material)
    bpy.context.view_layer.update()
    return obj


class WalkCases(Case):
    def plane(self):
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=9, y_subdivisions=9, size=4.0)
        low = bpy.context.active_object
        low.data.materials.append(bpy.data.materials.new("Low"))
        return low

    def measured(self, low, sources):
        return bake_cage_host.measure(bpy.context.evaluated_depsgraph_get(), low, sources)

    def test_exactly_the_cap_is_measured_one_more_refused(self):
        from angelo_agent import bake_cage, bake_maps_facts
        from angelo_agent.job_spec import JobRequestError
        self.assertEqual(bake_cage_host.MAX_HITS, 256)
        low = self.plane()
        stack = slabs("Stack", 128, coloured("Stack", SLAB))   # 255 faces up from every point, and an open sheet: 256.
        top = sheet("Top", 2.5, 128 * 0.05 + 0.1, coloured("Top", TALL))
        result = self.measured(low, [stack, top])
        self.record["at_cap"] = result
        self.assertNotIn("refused", result)
        self.assertEqual(result["covered_share"], 1.0)
        self.assertAlmostEqual(result["outward"], 0.005, places=5)   # Out of the slab holding it.
        bpy.data.objects.remove(stack)
        bpy.data.objects.remove(top)
        more = slabs("More", 129, coloured("More", SLAB))   # 257: one past the cap.
        self.assertEqual(self.measured(low, [more]), {"refused": bake_cage.UNMEASURABLE})
        with self.assertRaises(JobRequestError) as raised:   # Through admission: refused, translated, nothing baked.
            fx.bake([low], REQUEST, self.folder, [more], measure=True)
        self.assertEqual((raised.exception.template, raised.exception.fields),
                         (bake_maps_facts.TOO_MANY_SURFACES, {"target": low.name}))

    def test_a_thin_slab_beyond_with_a_source_far_off(self):
        low = self.plane()
        holding = box("Holding", (5.0, 5.0, 0.1), (0.0, 0.0, 0.0), coloured("Holding", SLAB))
        thin = box("Thin", (5.0, 5.0, 0.001), (0.0, 0.0, 0.5), coloured("Thin", TALL))   # 1 mm, past the margin.
        far = box("Far", (1.0, 1.0, 1.0), (10000.0, 0.0, 0.0), coloured("Far", TALL))
        result = self.measured(low, [holding, thin, far])
        self.record["thin_beyond"] = result
        self.assertEqual(result["covered_share"], 1.0)
        self.assertAlmostEqual(result["outward"], 0.05, places=4)   # The holding slab's top, never the thin one's.

    def test_a_warped_quad_is_probed_along_its_own_normal(self):
        import bmesh
        bm = bmesh.new()
        corners = [bm.verts.new(co) for co in ((-1, -1, 0), (1, -1, 0.4), (1, 1, 0), (-1, 1, 0.4))]
        bm.faces.new(corners)
        mesh = bpy.data.meshes.new("Warped")
        bm.to_mesh(mesh)
        bm.free()
        low = bpy.data.objects.new("Warped", mesh)
        bpy.context.scene.collection.objects.link(low)
        low.rotation_euler = (0.3, 0.0, 0.7)   # Turned: the normal goes to the world with the object.
        bpy.context.view_layer.update()
        world, _tris, _vertex_normals, faces = bake_cage_host._world(low, bpy.context.evaluated_depsgraph_get(),
                                                                     normals=True)
        expected = (low.matrix_world.to_3x3() @ mesh.polygons[0].normal).normalized()
        self.assertEqual(len(faces), 2)
        for normal in faces:   # Both triangles carry the polygon's normal, not their own (they differ: warped).
            numpy.testing.assert_allclose(normal, expected, atol=1e-5)
        tri = world[_tris[0]]
        own = numpy.cross(tri[1] - tri[0], tri[2] - tri[0])
        self.assertLess(abs(float(numpy.dot(own / numpy.linalg.norm(own), expected))), 0.9999)

    def test_a_step_refuses_a_target_changed_since_it_was_measured(self):
        from angelo_agent import bake_maps_facts, bake_maps_plan, bake_maps_steps
        from angelo_agent.job_spec import JobRequestError
        for name, change in (("doubled", ("scale", (2.0, 2.0, 2.0))), ("collapsed", ("scale", (1.0, 1.0, 0.0))),
                             ("non_uniform", ("scale", (1.0, 2.0, 1.0))), ("moved", ("location", (0.0, 0.0, 0.3)))):
            with self.subTest(name):
                fx.scene_setup()
                low = self.plane()
                sources = [sheet("Sheet", 2.5, 0.1, coloured("Sheet", TALL), down=True), decoy()]
                request = dict(REQUEST, extrusion=0.0, ray_distance=0.0)
                plan = bake_maps_plan.plan(low, sources, None, request)
                bake_maps_facts.set_reach([plan], bake_maps_facts.reach(None, bpy.context.scene,
                                                                        [(low, sources, None)], {}))
                self.assertEqual(plan.scale, 1.0)
                setattr(low, *change)   # As an animation or a driver changes it between two steps.
                bpy.context.view_layer.update()
                run = bake_maps_steps.StepRun(plan, plan.steps[0], tuple(request["resolution"]),
                                              bake_maps_steps.new_notes(), None)
                try:
                    with self.assertRaises(JobRequestError) as raised:   # A first step's: kept as a start refusal.
                        run.prepare()
                finally:
                    run.undo()
                self.assertEqual((str(raised.exception), raised.exception.template, raised.exception.code),
                                 (bake_maps_steps.TARGET_CHANGED, bake_maps_steps.TARGET_CHANGED, "STALE_REVISION"))
                self.assertFalse([obj for obj in bpy.data.objects if obj.name.startswith("Angelo Bake Cage")])

    def test_an_oblique_walk_far_from_the_origin_keeps_to_its_ray(self):
        # From x = 65536 (where single precision steps 1/128) along a ray leaning 1/256 in x: 256 wide sheets half a
        # unit apart, then a narrow one the true ray crosses at x = 65536.502. Restarts taken from the rounded hits
        # stay at x = 65536 and miss it.
        from mathutils.bvhtree import BVHTree
        from angelo_agent import bake_cage
        verts, faces = [], []

        def sheet_at(z, x0, x1):
            i = len(verts)
            verts.extend([(x0, -1.0, z), (x1, -1.0, z), (x1, 1.0, z), (x0, 1.0, z)])
            faces.extend([(i, i + 1, i + 2), (i, i + 2, i + 3)])
        for k in range(1, 257):
            sheet_at(0.5 * k, 65530.0, 65545.0)
        sheet_at(128.5, 65536.375, 65536.625)
        hits = bake_cage_host._caster(BVHTree.FromPolygons(verts, faces, all_triangles=True), 200.0,
                                      [None] * len(faces))
        way = numpy.array([1.0 / 256.0, 0.0, 1.0])
        way /= numpy.linalg.norm(way)
        self.assertEqual(len(hits((65536.0, 0.0, 0.0), way, 128.25)), 256)   # Every wide sheet, nothing skipped.
        with self.assertRaises(bake_cage.TooManyCrossings):   # The narrow 257th is on the ray, within its reach.
            hits((65536.0, 0.0, 0.0), way, 129.0)

    def test_the_reach_holds_across_rounded_restarts(self):
        # 257 sheets one unit apart, the 257th exactly 257 from the origin, cast along +X from where single precision
        # steps 1/128: restarts that round up (from x = 65535) and down (from x = 66743). The reach is measured from
        # the origin; a surface within bake_cage_host.PRECISION of the coordinates past it counts as at it.
        from mathutils.bvhtree import BVHTree
        from angelo_agent import bake_cage
        for start in (65535.0, 66743.0):
            verts, faces = [], []
            for k in range(257):
                x, i = start + 1.0 + k, len(verts)
                verts.extend([(x, -1.0, -1.0), (x, 1.0, -1.0), (x, 1.0, 1.0), (x, -1.0, 1.0)])
                faces.extend([(i, i + 1, i + 2), (i, i + 2, i + 3)])
            hits = bake_cage_host._caster(BVHTree.FromPolygons(verts, faces, all_triangles=True), 400.0,
                                          [None] * len(faces))
            origin, way = (start, 0.0, 0.0), numpy.array([1.0, 0.0, 0.0])
            # Short of the 257th by more than the precision (3/32: Blender returns it within the asked distance, and
            # the walk discards it): 256 hits.
            for reach in (256.5, 257.0 - 0.25, 257.0 - 3.0 / 32.0):
                with self.subTest(start=start, reach=reach):
                    self.assertEqual(len(hits(origin, way, reach)), 256)
            # At it, within the precision (1/32 short), or past it: on the walk.
            for reach in (257.0 - 1.0 / 32.0, 257.0, 257.0 + 2.0 ** -26, 257.0 + 1.0 / 512.0, 258.0):
                with self.subTest(start=start, reach=reach), self.assertRaises(bake_cage.TooManyCrossings):
                    hits(origin, way, reach)
            with self.subTest(start=start, reach=None), self.assertRaises(bake_cage.TooManyCrossings):
                hits(origin, way, None)   # To the end of the sources: every surface, whatever the diagonal says.

    def test_the_walk_ends_where_its_rounded_restart_is(self):
        # Hit 256 at x = 65791; the next start, rounded, lies at 256.265625, and a sheet at 65791.2734375 is within
        # the precision of a reach of 256.25 from there: the 257th surface is on the walk.
        from mathutils.bvhtree import BVHTree
        from angelo_agent import bake_cage
        verts, faces = [], []
        for x in [65536.0 + k for k in range(256)] + [65791.2734375]:
            i = len(verts)
            verts.extend([(x, -1.0, -1.0), (x, 1.0, -1.0), (x, 1.0, 1.0), (x, -1.0, 1.0)])
            faces.extend([(i, i + 1, i + 2), (i, i + 2, i + 3)])
        hits = bake_cage_host._caster(BVHTree.FromPolygons(verts, faces, all_triangles=True), 400.0,
                                      [None] * len(faces))
        with self.assertRaises(bake_cage.TooManyCrossings):
            hits((65535.0, 0.0, 0.0), numpy.array([1.0, 0.0, 0.0]), 256.25)

    def test_the_reach_is_the_casts_own_and_never_the_scenes(self):
        from mathutils.bvhtree import BVHTree

        def sheet(x):
            return [(x, -1.0, -1.0), (x, 1.0, -1.0), (x, 1.0, 1.0), (x, -1.0, 1.0)], [(0, 1, 2), (0, 2, 3)]
        way = numpy.array([1.0, 0.0, 0.0])
        # A sheet exactly at the reach (and strictly inside it) from the origin: single-precision rounding of the
        # distance asked for never drops it.
        hits = bake_cage_host._caster(BVHTree.FromPolygons(*sheet(1.0), all_triangles=True), 3.0, [None, None])
        for reach in (1.0, 1.0 + 2.0 ** -26):
            with self.subTest(reach=reach):
                self.assertEqual(len(hits((0.0, 0.0, 0.0), way, reach)), 1)
        # A scene a million units across (a source the ray never meets) never widens the reach of a cast at the
        # origin: a sheet half again past a reach of 0.001 is not on the walk.
        hits = bake_cage_host._caster(BVHTree.FromPolygons(*sheet(0.0015), all_triangles=True), 1e6, [None, None])
        self.assertEqual(hits((0.0, 0.0, 0.0), way, 0.001), [])

    def test_to_the_end_of_the_sources_is_past_any_diagonal(self):
        # A closed box whose far wall single precision rounds outward (to x = 65538) with an open sheet inside: the
        # walk to the end meets the sheet and then the wall where the BVH holds it, past the diagonal measured before
        # the rounding.
        from mathutils.bvhtree import BVHTree
        x0, x1, h = 65536.0 - 7.0 / 1024.0, 65538.0 - 7.0 / 2048.0, 1.0 / 128.0
        corners = [(x, y, z) for x in (x0, x1) for y in (-h, h) for z in (-h, h)]
        quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
        tris = [t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))]
        corners += [(65537.0, -h, -h), (65537.0, h, -h), (65537.0, h, h), (65537.0, -h, h)]
        tris += [(8, 9, 10), (8, 10, 11)]
        hits = bake_cage_host._caster(BVHTree.FromPolygons(corners, tris, all_triangles=True), 2.0035,
                                      [0] * 12 + [None, None])
        found = hits((65536.0 - 1.0 / 256.0, 0.0, 0.0), numpy.array([1.0, 0.0, 0.0]), None)
        self.assertEqual([round(distance, 6) for distance, _piece in found], [1.003906, 2.003906])
        self.assertEqual([piece for _distance, piece in found], [None, 0])

    def test_a_hit_is_placed_by_blenders_distance_not_its_rounded_position(self):
        # Along (1, 0, 1)/sqrt(2) from x = 65536 to a sheet at z = 1 + 3/512: the hit's x rounds to 65537.0078125,
        # which projected would put it past a reach of 1.423; Blender's own distance (about 1.4225) is within it.
        from mathutils.bvhtree import BVHTree
        z = 1.0 + 3.0 / 512.0
        tree = BVHTree.FromPolygons([(65530.0, -5.0, z), (65545.0, -5.0, z), (65545.0, 5.0, z), (65530.0, 5.0, z)],
                                    [(0, 1, 2), (0, 2, 3)], all_triangles=True)
        hits = bake_cage_host._caster(tree, 20.0, [None, None])
        way = numpy.array([1.0, 0.0, 1.0]) / numpy.sqrt(2.0)
        found = hits((65536.0, 0.0, 0.0), way, 1.423)
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(found[0][0], z * numpy.sqrt(2.0), delta=1e-3)

    def test_distances_finer_than_single_precision_where_the_scene_lies_are_refused(self):
        # The same plane and sheet 0.5 above it: near the origin measured; a million units out (single precision
        # steps 1/16 there, 64 steps = 4 units) refused with what to do, never baked with distances Blender's BVH
        # can't resolve. Held out: the same refusal for a scene far along a negative axis.
        from angelo_agent import bake_cage, bake_maps_facts
        from angelo_agent.job_spec import JobRequestError
        for name, place, refused in (("origin", (0.0, 0.0, 0.0), False), ("far_x", (1e6, 0.0, 0.0), True),
                                     ("far_negative_y", (0.0, -2e6, 0.0), True)):
            with self.subTest(name):
                fx.scene_setup()
                bake_cage_host._measured.clear()
                bake_cage_host._by_target.clear()
                low = self.plane()
                low.location = place
                source = sheet("Sheet", 2.5, 0.5, coloured("Sheet", TALL), down=True)
                source.location = (place[0], place[1], 0.5)
                bpy.context.view_layer.update()
                result = self.measured(low, [source])
                self.record[name] = result
                self.assertEqual(result.get("refused") == bake_cage.BELOW_RESOLUTION, refused, result)
                if refused:
                    with self.assertRaises(JobRequestError) as raised:
                        fx.bake([low], REQUEST, self.folder, [source], measure=True)
                    self.assertEqual(raised.exception.template, bake_maps_facts.TOO_FINE)

    def test_a_hit_on_a_triangle_whose_corners_lie_far_out_counts_their_precision(self):
        # A sheet 0.125 above a small target at the origin: with corners 5 units out, measured; with corners about a
        # million units out (single precision steps 1/8 there), the hit near the origin is no finer than the
        # triangle's corners, so the push is refused. The target's own coordinates alone would admit it.
        from angelo_agent import bake_cage
        for half, refused in ((5.0, False), (float(2 ** 20), True)):
            with self.subTest(half=half):
                fx.scene_setup()
                bake_cage_host._measured.clear()
                bake_cage_host._by_target.clear()
                low = self.plane()
                low.scale = (0.25, 0.25, 0.25)
                bpy.context.view_layer.update()
                verts = [(-half, -half, 0.125), (half, -half, 0.125), (half, half, 0.125), (-half, half, 0.125)]
                mesh = bpy.data.meshes.new("Wide")
                mesh.from_pydata(verts, [], [(3, 2, 1, 0)])
                wide = bpy.data.objects.new("Wide", mesh)
                bpy.context.scene.collection.objects.link(wide)
                bpy.context.view_layer.update()
                result = self.measured(low, [wide])
                self.record["wide_%g" % half] = result
                self.assertEqual(result.get("refused") == bake_cage.BELOW_RESOLUTION, refused, result)
                if not refused:   # Measured, not merely unrefused: the sheet 0.125 out.
                    self.assertAlmostEqual(result["outward"], 0.125, places=4)

    def test_a_cage_offset_finer_than_single_precision_is_refused(self):
        # Only the cage trips the guard: its true offsets (never the six-decimal one its facts show) are under 64
        # steps at the target's largest coordinate while the single extrusion and both ray distances are above.
        from unittest import mock
        from angelo_agent import bake_cage, bake_maps_facts
        from angelo_agent.job_spec import JobRequestError
        bake_cage_host._measured.clear()
        bake_cage_host._by_target.clear()
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=41, y_subdivisions=41, size=40.0)
        low = bpy.context.active_object
        low.data.materials.append(bpy.data.materials.new("Low"))
        slab = box("Slab", (40.0, 40.0, 0.1), (0.0, 0.0, 0.0), coloured("Slab", SLAB))
        tall = box("Tall", (1.0, 1.0, 4.0), (0.0, 0.0, 2.0), coloured("Tall", TALL))   # One extrusion misses it.
        limit = bake_cage.RESOLVE * float(numpy.spacing(numpy.float32(20.0)))   # Largest |coordinate|: 20 (corners).
        count = len(low.data.vertices)
        # The facts' largest_offset is injected deliberately above the cutoff (twice it), the true offsets below
        # (half): the guard must read the offsets the cage is made with.
        tiny = (numpy.full(count, limit / 2.0), {"covered_vertex_share": 1.0, "ray_distance": 5.0,
                                                 "largest_offset": round(limit * 2.0, 6), "missed_share": 0.0})
        with mock.patch.object(bake_cage, "vertex_cage", return_value=tiny):
            self.assertEqual(self.measured(low, [slab, tall]), {"refused": bake_cage.BELOW_RESOLUTION})
            with self.assertRaises(JobRequestError) as raised:
                fx.bake([low], REQUEST, self.folder, [slab, tall], measure=True)
        self.assertEqual(raised.exception.template, bake_maps_facts.TOO_FINE)

    def test_a_cage_walk_past_the_cap_refuses_the_request(self):
        # Only the cage's walk reaches the cap: its rays run from the cage down through the surface point as far as
        # its ray distance, into a stack of thin slabs below the slab holding the plane, where no measurement walks
        # (every point is inside that slab, so each walks only outward). The refusal must reach admission.
        from unittest import mock
        from angelo_agent import bake_cage, bake_maps_facts
        from angelo_agent.job_spec import JobRequestError
        import bmesh
        bake_cage_host._measured.clear()   # The same scene measured by an earlier case: never its kept result.
        bake_cage_host._by_target.clear()
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=41, y_subdivisions=41, size=40.0)
        low = bpy.context.active_object
        low.data.materials.append(bpy.data.materials.new("Low"))
        slab = box("Slab", (40.0, 40.0, 0.1), (0.0, 0.0, 0.0), coloured("Slab", SLAB))
        tall = box("Tall", (1.0, 1.0, 4.0), (0.0, 0.0, 2.0), coloured("Tall", TALL))   # One extrusion misses it.
        bm = bmesh.new()
        for index in range(129):   # 258 faces below, within the cage's reach.
            matrix = Matrix.Translation((0.0, 0.0, -0.06 - 0.003 * index)) @ Matrix.Diagonal((40.0, 40.0, 0.001, 1.0))
            bmesh.ops.create_cube(bm, size=1.0, matrix=matrix)
        mesh = bpy.data.meshes.new("Below")
        bm.to_mesh(mesh)
        bm.free()
        below = bpy.data.objects.new("Below", mesh)
        bpy.context.scene.collection.objects.link(below)
        below.data.materials.append(coloured("Below", SLAB))
        bpy.context.view_layer.update()
        sources = [slab, tall, below]
        with mock.patch.object(bake_cage, "vertex_cage", wraps=bake_cage.vertex_cage) as cage:
            self.assertEqual(self.measured(low, sources), {"refused": bake_cage.UNMEASURABLE})
        self.assertTrue(cage.called, "the single extrusion measured; only the cage's walk refused")
        with self.assertRaises(JobRequestError) as raised:
            fx.bake([low], REQUEST, self.folder, sources, measure=True)
        self.assertEqual(raised.exception.template, bake_maps_facts.TOO_MANY_SURFACES)


class HeldOutCases(Case):
    group = "HELD_OUT"

    def test_a_spike_on_a_sphere(self):
        bpy.ops.mesh.primitive_uv_sphere_add(radius=1.0, segments=48, ring_count=24)
        low = bpy.context.active_object
        low.data.materials.append(bpy.data.materials.new("Low"))
        bpy.ops.mesh.primitive_uv_sphere_add(radius=1.02, segments=96, ring_count=48)
        shell = bpy.context.active_object
        shell.name = "Shell"
        shell.data.materials.append(coloured("Shell", SLAB))
        spike = box("Spike", (0.08, 0.08, 1.6), (0.0, 0.0, 1.0), coloured("Spike", TALL))   # Through the pole.
        plan, texel = self.bake_at(low, [shell, spike], (0.5, 0.995))   # The north pole's row of the UV sphere.
        self.assertIn("cage", plan.measured)
        self.assertLess(plan.measured["cage"]["missed_share"], plan.measured["missed_share"])
        numpy.testing.assert_allclose(texel[:3], TALL, atol=0.05)

    def test_a_mirrored_plane_under_a_slab(self):
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=21, y_subdivisions=21, size=4.0)
        low = mirrored(bpy.context.active_object)
        low.data.materials.append(bpy.data.materials.new("Low"))
        slab = box("Slab", (5.0, 5.0, 0.1), (0.0, 0.0, 0.0), coloured("Slab", SLAB))
        plan, texel = self.bake_at(low, [slab, decoy()], (0.5, 0.5))
        self.assertEqual(plan.measured["covered_share"], 1.0)
        self.assertAlmostEqual(plan.measured["outward"], 0.05, places=4)
        numpy.testing.assert_allclose(texel[:3], SLAB, atol=0.03)


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    receipt = Path(arguments[0]) if arguments else Path(os.environ["ANGELO_QA_DIR"]) / "bake-auto-cage.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(DevCases),
                                unittest.defaultTestLoader.loadTestsFromTestCase(MirroredCases),
                                unittest.defaultTestLoader.loadTestsFromTestCase(RefusalCases),
                                unittest.defaultTestLoader.loadTestsFromTestCase(WalkCases),
                                unittest.defaultTestLoader.loadTestsFromTestCase(HeldOutCases),
                                unittest.defaultTestLoader.loadTestsFromTestCase(DoubledCardCases),
                                unittest.defaultTestLoader.loadTestsFromTestCase(InverseRefusals)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    receipt.write_text(json.dumps({"success": result.wasSuccessful(), "tests": result.testsRun,
                                   "failures": [str(test) for test, _trace in result.failures],
                                   "errors": [str(test) for test, _trace in result.errors],
                                   "numbers": RESULTS, "blender": bpy.app.version_string}, indent=2,
                                  default=str) + "\n")
    print("RECEIPT " + receipt.read_text())
    if not result.wasSuccessful():
        raise AssertionError("Automatic cage failed; see the receipt and process log")
