# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which Cycles bakes bake, which fail and why: real Cycles CPU bakes of every source object type.

Run through ``run_native_suites.py --include test_blender_bake_targets`` or an isolated Angelo with
--background --factory-startup --python-exit-code 1 --python <this file> -- <receipt.json>.

doc/angelo/render_engines.rst, "A bake whose render device fails". Covered:
- Selected to Active from every source type Blender accepts (mesh, metaball family, text, curve, surface): each
  bakes its surface into the target. Sources no texel takes its result from (metaballs other than the family's
  basis, empty text, a source beside the target) are skipped, never failed: Blender stops a Selected to Active bake
  at the first source that fails.
- An object texels take their result from but Cycles does not render fails with the reason Cycles left it out for
  (every ray visibility off, an instancer not shown in renders) and writes nothing.
- Simplify's camera and distance culling never leave out the object baked from (a target, a Selected to Active
  source), wherever the scene camera points; any other object they cull stays out of the bake as in a render.
- A bake bakes from the target itself, never from an instance of it synced before it (a collection instance whose
  collection comes first), culled or not.
- With Persistent Data, a bake after an F12 render that had Cryptomatte and AOV passes (the bake reuses the render's
  session) bakes exactly what a bake without Persistent Data bakes, for an Emit and an AO bake each after its own
  render (the render's pass state must not reach the bake's kernel), and the next render still renders.
- One bake into two images (two materials) bakes both.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import unittest

import bpy
import mathutils
import numpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use an isolated factory-startup background instance"

N = 32
OLD = (0.2, 0.4, 0.6, 1.0)
REASON = "Cycles does not render this object, so nothing was baked from it"
NO_RAYS, NOT_SHOWN = "Ray Visibility options", "not shown in renders"
# The bakes run with ``use_clear=False`` where a failure must leave the image untouched: Clear Image empties the
# target images before the bake starts, whatever its outcome.


def reset():
    """An empty scene. Data is removed, not the file reloaded: a reload from a running script frees the context."""
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for collection in (bpy.data.objects, bpy.data.meshes, bpy.data.metaballs, bpy.data.curves, bpy.data.materials,
                       bpy.data.images, bpy.data.cameras, bpy.data.lights):
        for block in list(collection):
            if block.name != "Render Result":
                collection.remove(block)
    scene = bpy.context.scene
    layer = bpy.context.view_layer
    layer.use_pass_cryptomatte_object = layer.use_pass_cryptomatte_material = False
    layer.use_pass_cryptomatte_asset = False
    while layer.aovs:
        layer.aovs.remove(layer.aovs[0])
    scene.render.use_persistent_data = False
    scene.render.use_simplify = False
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 1
    scene.render.resolution_x = scene.render.resolution_y = 16
    scene.render.bake.margin = 0
    return scene


def emission(name, color):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    emit = nodes.new("ShaderNodeEmission")
    emit.inputs["Color"].default_value = color
    out = nodes.new("ShaderNodeOutputMaterial")
    material.node_tree.links.new(emit.outputs[0], out.inputs["Surface"])
    return material


def target_plane(name="Target", images=1):
    """A 2 x 2 plane at the origin whose UVs fill the image; one image per material slot."""
    mesh = bpy.data.meshes.new(name)
    if images == 2:
        # Two quads, left and right, one per material slot.
        corners = [(-1, -1, 0), (0, -1, 0), (0, 1, 0), (-1, 1, 0), (1, -1, 0), (1, 1, 0)]
        mesh.from_pydata(corners, [], [(0, 1, 2, 3), (1, 4, 5, 2)])
    else:
        mesh.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new(name="UVMap")
    for loop in mesh.loops:
        x, y, _z = mesh.vertices[loop.vertex_index].co
        uv.data[loop.index].uv = ((x + 1.0) / 2.0, (y + 1.0) / 2.0)
    plane = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(plane)
    made = []
    for index in range(images):
        image = bpy.data.images.new("%s.%d" % (name, index), N, N, float_buffer=True)
        image.pixels.foreach_set(numpy.tile(numpy.array(OLD, numpy.float32), N * N))
        material = emission("%s.%d" % (name, index), (0.0, 0.0, 0.0, 1.0))
        node = material.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        material.node_tree.nodes.active = node
        plane.data.materials.append(material)
        made.append(image)
    for polygon in plane.data.polygons:
        polygon.material_index = 0 if polygon.center.x < 0 or images == 1 else 1
    return plane, made


def pixels(image):
    values = numpy.empty(N * N * 4, numpy.float32)
    image.pixels.foreach_get(values)
    return values.reshape(N, N, 4)


def emitted_share(image, color):
    """Share of texels holding ``color`` (RGB)."""
    rgb = pixels(image)[..., :3]
    return float(numpy.mean(numpy.all(numpy.abs(rgb - numpy.array(color[:3])) < 2e-3, axis=-1)))


def select(objects, active):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = active


def bake_selected_to_active(sources, target, **options):
    select(list(sources) + [target], target)
    bpy.ops.object.bake(type="EMIT", use_selected_to_active=True, cage_extrusion=0.2, margin=0, **options)


def above(obj, z=0.05):
    """Put the lowest point of the object's evaluated surface at ``z`` (a surface patch sits above its origin)."""
    obj.location.z = 0.0
    bpy.context.view_layer.update()
    corners = [obj.matrix_world @ mathutils.Vector(corner) for corner in obj.bound_box]
    obj.location.z = z - min(corner.z for corner in corners)
    bpy.context.view_layer.update()
    return obj


class SourceTypes(unittest.TestCase):
    """Selected to Active from each source type Blender accepts."""

    COLOR = (0.9, 0.3, 0.1, 1.0)

    def setUp(self):
        reset()
        self.material = emission("Source", self.COLOR)

    def source(self, obj):
        if hasattr(obj.data, "materials"):
            obj.data.materials.append(self.material)
        return above(obj)

    def check_bakes(self, sources, least=0.5):
        target, (image,) = target_plane()
        bake_selected_to_active(sources, target)
        self.assertGreaterEqual(emitted_share(image, self.COLOR), least, "the sources' surface was not baked")
        return image

    def test_mesh(self):
        bpy.ops.mesh.primitive_plane_add(size=2.0)
        self.check_bakes([self.source(bpy.context.active_object)], least=0.99)

    def test_metaball_family(self):
        # Only the basis ("Ball") carries the family's surface; the other two have none of their own.
        balls = []
        for x in (-0.5, 0.0, 0.5):
            bpy.ops.object.metaball_add(type="BALL", radius=0.8, location=(x, 0.0, 0.0))
            balls.append(bpy.context.active_object)
        names = sorted(ball.name for ball in balls)
        self.assertEqual(len({name.split(".")[0] for name in names}), 1, "one metaball family")
        for ball in balls:
            ball.data.materials.append(self.material)
            ball.location.z = 0.0
        bpy.context.view_layer.update()
        self.check_bakes(balls, least=0.2)

    def test_text_and_empty_text(self):
        bpy.ops.object.text_add()
        text = self.source(bpy.context.active_object)
        text.data.body = "HH"
        text.data.size = 1.5
        text.location.x = -1.0
        bpy.ops.object.text_add()
        empty = self.source(bpy.context.active_object)
        empty.data.body = ""
        self.check_bakes([text, empty], least=0.05)

    def test_curve_with_bevel(self):
        bpy.ops.curve.primitive_bezier_curve_add()
        curve = self.source(bpy.context.active_object)
        curve.data.bevel_depth = 0.3
        curve.data.fill_mode = "FULL"
        self.check_bakes([curve], least=0.05)

    def test_surface(self):
        # The default patch is curved and smaller than the target: part of it lies within the cage.
        bpy.ops.surface.primitive_nurbs_surface_surface_add(radius=1.5)
        self.check_bakes([self.source(bpy.context.active_object)], least=0.05)

    def test_a_source_beside_the_target_is_skipped(self):
        bpy.ops.mesh.primitive_plane_add(size=2.0)
        inside = self.source(bpy.context.active_object)
        bpy.ops.mesh.primitive_plane_add(size=2.0, location=(10.0, 0.0, 0.0))
        beside = self.source(bpy.context.active_object)
        self.check_bakes([inside, beside], least=0.99)


class NotRendered(unittest.TestCase):
    """Texels take their result from the object, but Cycles does not render it: fail with the reason."""

    def setUp(self):
        reset()

    def check_fails(self, bake, image, cause):
        before = pixels(image).copy()
        with self.assertRaises(RuntimeError) as raised:
            bake()
        self.assertIn(REASON, str(raised.exception))
        self.assertIn(cause, str(raised.exception))
        numpy.testing.assert_array_equal(pixels(image), before, "a failed bake wrote its image")

    def test_every_ray_visibility_off(self):
        target, (image,) = target_plane()
        for ray in ("camera", "diffuse", "glossy", "transmission", "volume_scatter", "shadow", "raycast"):
            setattr(target, "visible_" + ray, False)
        select([target], target)
        self.check_fails(lambda: bpy.ops.object.bake(type="EMIT", margin=0, use_clear=False), image, NO_RAYS)

    def test_instancer_not_shown_in_renders(self):
        target, (image,) = target_plane()
        bpy.ops.mesh.primitive_cube_add(size=0.2, location=(5.0, 0.0, 0.0))
        bpy.context.active_object.parent = target
        target.instance_type = "VERTS"
        target.show_instancer_for_render = False
        select([target], target)
        self.check_fails(lambda: bpy.ops.object.bake(type="EMIT", margin=0, use_clear=False), image, NOT_SHOWN)


class SimplifyCulling(unittest.TestCase):
    """Simplify's culling is measured from the scene camera, which a bake does not look through: it never leaves out
    the object baked from, and leaves out every other object it culls, as in a render."""

    HOW = ("camera", "distance")

    @staticmethod
    def scene():
        """The camera 5 m above the origin looks up, away from it: anything at the origin is outside its view and
        farther than the 1 m distance margin."""
        scene = reset()
        scene.render.use_simplify = True
        bpy.ops.object.camera_add(location=(0.0, 0.0, 5.0), rotation=(3.14159, 0.0, 0.0))
        scene.camera = bpy.context.active_object
        return scene

    @staticmethod
    def cull(obj, how):
        cycles = bpy.context.scene.cycles
        if how == "camera":
            cycles.use_camera_cull = obj.cycles.use_camera_cull = True
        else:
            cycles.use_distance_cull = obj.cycles.use_distance_cull = True
            cycles.distance_cull_margin = 1.0

    def test_a_culled_target_bakes(self):
        for how in self.HOW:
            with self.subTest(how):
                self.scene()
                target, (image,) = target_plane()
                target.data.materials[0].node_tree.nodes["Emission"].inputs["Color"].default_value = (0, 1, 0, 1)
                self.cull(target, how)
                select([target], target)
                bpy.ops.object.bake(type="EMIT", margin=0, use_clear=False)
                self.assertEqual(emitted_share(image, (0.0, 1.0, 0.0)), 1.0)

    def test_a_culled_selected_to_active_source_bakes(self):
        for how in self.HOW:
            with self.subTest(how):
                self.scene()
                target, (image,) = target_plane()
                bpy.ops.mesh.primitive_plane_add(size=2.0)
                source = above(bpy.context.active_object)
                source.data.materials.append(emission("Source", (1.0, 0.0, 0.0, 1.0)))
                self.cull(source, how)
                self.cull(target, how)
                bake_selected_to_active([source], target, use_clear=False)
                self.assertGreater(emitted_share(image, (1.0, 0.0, 0.0)), 0.99)

    def test_a_culled_object_not_baked_from_stays_out(self):
        # An ambient occlusion bake under a wide plane: with the plane culled the target sees open sky (exactly
        # 1); the same plane not culled occludes it, which also shows the scene culls in a bake at all.
        for how in self.HOW:
            for culled in (True, False):
                with self.subTest(how=how, culled=culled):
                    self.scene().cycles.samples = 16
                    target, (image,) = target_plane()
                    bpy.ops.mesh.primitive_plane_add(size=20.0, location=(0.0, 0.0, 0.2))
                    if culled:
                        self.cull(bpy.context.active_object, how)
                    self.cull(target, how)
                    select([target], target)
                    bpy.ops.object.bake(type="AO", margin=0, use_clear=False)
                    occlusion = float(numpy.mean(pixels(image)[..., :3]))
                    if culled:
                        self.assertAlmostEqual(occlusion, 1.0, places=5)
                    else:
                        self.assertLess(occlusion, 0.2)

    def test_an_instance_of_the_target_is_not_baked_from(self):
        # The target's collection is also instanced 50 m away, under a wide plane, by an instancer whose collection
        # comes first, so the instance is synced before the target: the AO bake must still bake the target where it
        # is (open sky, exactly 1), culled instance or not.
        for culled in (False, True):
            with self.subTest(culled=culled):
                scene = self.scene()
                scene.cycles.samples = 16
                host, source = bpy.data.collections.new("Host"), bpy.data.collections.new("Source")
                scene.collection.children.link(host)
                scene.collection.children.link(source)
                target, (image,) = target_plane()
                scene.collection.objects.unlink(target)
                source.objects.link(target)
                instancer = bpy.data.objects.new("Instancer", None)
                instancer.instance_type, instancer.instance_collection = "COLLECTION", source
                instancer.location = (50.0, 0.0, 0.0)
                host.objects.link(instancer)
                bpy.ops.mesh.primitive_plane_add(size=20.0, location=(50.0, 0.0, 0.2))
                order = [(i.object.name, i.is_instance) for i in bpy.context.evaluated_depsgraph_get().object_instances]
                self.assertLess(order.index(("Target", True)), order.index(("Target", False)), order)
                if culled:
                    # An instance takes its culling setting from the object it instances.
                    self.cull(target, "camera")
                    self.cull(instancer, "camera")
                select([target], target)
                bpy.ops.object.bake(type="AO", margin=0, use_clear=False)
                self.assertAlmostEqual(float(numpy.mean(pixels(image)[..., :3])), 1.0, places=5)


class PersistentData(unittest.TestCase):
    """A bake after a Persistent Data render bakes what a plain bake bakes."""

    def scene(self, persistent):
        scene = reset()
        scene.render.use_persistent_data = persistent
        layer = bpy.context.view_layer
        layer.use_pass_cryptomatte_object = layer.use_pass_cryptomatte_material = True
        layer.use_pass_cryptomatte_asset = True
        aov = layer.aovs.add()
        aov.name = "mask"
        target, (image,) = target_plane()
        material = target.data.materials[0]
        tree = material.node_tree
        tree.nodes["Emission"].inputs["Color"].default_value = (0.3, 0.6, 0.9, 1.0)
        out = tree.nodes.new("ShaderNodeOutputAOV")
        out.aov_name = "mask"
        bpy.ops.object.camera_add(location=(0.0, 0.0, 4.0))
        scene.camera = bpy.context.active_object
        bpy.ops.object.light_add(type="SUN")
        select([target], target)
        return scene, target, image

    def bake(self, target, kind):
        select([target], target)
        bpy.ops.object.bake(type=kind, margin=0)

    def test_render_then_bake(self):
        expected = {}
        for kind in ("EMIT", "AO"):
            _scene, target, image = self.scene(False)
            self.bake(target, kind)
            expected[kind] = pixels(image).copy()
        # A bake frees the engine it used, so only the first bake after a render reuses its session: each kind gets
        # its own render first.
        for kind in ("EMIT", "AO"):
            scene, target, image = self.scene(True)
            bpy.ops.render.render()
            self.bake(target, kind)
            numpy.testing.assert_array_equal(pixels(image), expected[kind], kind)
        # The next render renders (the bake ended the Persistent Data session).
        still = Path(tempfile.mkdtemp(prefix="bake-targets-")) / "after.png"
        scene.render.filepath = str(still)
        bpy.ops.render.render(write_still=True)
        self.assertGreater(still.stat().st_size, 0)


class TwoImages(unittest.TestCase):
    def test_both_images_bake(self):
        reset()
        target, images = target_plane(images=2)
        for index, image in enumerate(images):
            target.data.materials[index].node_tree.nodes["Emission"].inputs["Color"].default_value = (
                (1.0, 0.0, 0.0, 1.0) if index == 0 else (0.0, 1.0, 0.0, 1.0))
        select([target], target)
        bpy.ops.object.bake(type="EMIT", margin=0)
        self.assertGreater(emitted_share(images[0], (1.0, 0.0, 0.0)), 0.4)
        self.assertGreater(emitted_share(images[1], (0.0, 1.0, 0.0)), 0.4)


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    folder = Path(os.environ.get("ANGELO_QA_DIR", tempfile.gettempdir()))
    receipt = Path(arguments[0]) if arguments else folder / "bake-targets.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(case)
                               for case in (SourceTypes, NotRendered, SimplifyCulling, PersistentData, TwoImages))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    receipt.write_text(json.dumps({"success": result.wasSuccessful(), "tests": result.testsRun,
                                   "failures": [str(test) for test, _trace in result.failures],
                                   "errors": [str(test) for test, _trace in result.errors],
                                   "blender": bpy.app.version_string}, indent=2) + "\n")
    print("RECEIPT " + receipt.read_text())
    if not result.wasSuccessful():
        raise AssertionError("Bake target checks failed; see the receipt and process log")
