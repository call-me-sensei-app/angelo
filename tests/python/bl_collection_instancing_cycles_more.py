# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Angelo: dependency-cycle cases beyond ``bl_collection_instancing_cycles.py``.

Make Instances Real places every copy, even one whose source instances a kit that shows the destination.

The instancing cycle guard refuses an object in a collection its instance collection shows. Make Instances Real copied
each instanced object, placed the copy and only then cleared its instance collection, so a copy of an empty whose kit
shows the instancer's own collection was refused there, while the placement still reported success. The operator then
read a missing base and the process stopped. The copy's instance collection is now cleared before placement, and a
placement that every collection refuses falls back to the scene collection. Realized copies survive Undo and Redo.

Remapping a child collection to its own parent turns the parent's link into a link to itself, which the remap removes;
that removal reaches a Python caller as a RuntimeWarning, as every other cycle repair does.
Runs in the background with no fixtures:
``blender -b --factory-startup --python tests/python/bl_collection_instancing_cycles_more.py``.
"""

import sys
import unittest

import bpy


def collection(name, parent=None):
    made = bpy.data.collections.new(name)
    if parent is not None:
        parent.children.link(made)
    return made


def instancer(name, shown):
    ob = bpy.data.objects.new(name, None)
    ob.instance_type = 'COLLECTION'
    ob.instance_collection = shown
    return ob


def select_only(ob):
    bpy.context.view_layer.update()
    for other in bpy.context.view_layer.objects:
        other.select_set(other == ob)
    bpy.context.view_layer.objects.active = ob


class MakeInstancesRealTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        self.home = collection("Home", scene.collection)
        props = collection("Props", scene.collection)

        # A one-vertex mesh in Home instancing its children at its vertices.
        mesh = bpy.data.meshes.new("Points")
        mesh.from_pydata([(0.0, 0.0, 0.0)], [], [])
        self.points = bpy.data.objects.new("Points", mesh)
        self.points.instance_type = 'VERTS'
        self.home.objects.link(self.points)

        # A kit that shows Home through a second instancer, instanced by an empty in another collection that is a
        # child of the mesh. The collection graph has no cycle: Home holds only the mesh.
        self.kit = collection("Kit")
        self.kit.objects.link(instancer("ShowsHome", self.home))
        self.child = instancer("Child", self.kit)
        props.objects.link(self.child)
        self.child.parent = self.points
        bpy.context.view_layer.update()

    def realized(self):
        """The copies in Home, read by name: Undo and Redo replace the data-blocks a test held."""
        return sorted(ob.name for ob in bpy.data.collections["Home"].objects if ob.name.startswith("Child."))

    def test_copies_of_an_instancer_whose_kit_shows_the_destination_are_placed(self):
        select_only(self.points)
        bpy.ops.ed.undo_push(message="Before")
        kit_users = self.kit.users
        self.assertEqual(bpy.ops.object.duplicates_make_real('EXEC_DEFAULT', True), {'FINISHED'})

        made = self.realized()
        self.assertTrue(made, "no copy of the child empty reached the instancer's collection")
        for name in made:
            copy = bpy.data.objects[name]
            self.assertIsNone(copy.instance_collection)
            self.assertTrue(copy.select_get())
            self.assertIn(copy.name, bpy.context.view_layer.objects)
        self.assertEqual(self.kit.users, kit_users, "a cleared copy kept a user of the kit")
        bpy.context.view_layer.update()

        self.assertEqual(bpy.ops.ed.undo(), {'FINISHED'})
        self.assertEqual(self.realized(), [])
        self.assertEqual(bpy.ops.ed.redo(), {'FINISHED'})
        self.assertEqual(self.realized(), made)
        for name in made:
            self.assertIsNone(bpy.data.objects[name].instance_collection)
        bpy.context.view_layer.update()


class RemapToParentTests(unittest.TestCase):
    def test_remapping_a_child_to_its_parent_says_what_it_removed(self):
        import warnings
        bpy.ops.wm.read_factory_settings(use_empty=True)
        parent = collection("Parent", bpy.context.scene.collection)
        child = collection("Child", parent)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            child.user_remap(parent)
        said = [str(w.message) for w in caught if issubclass(w.category, RuntimeWarning)]
        self.assertEqual(said, ["Removed child collection 'Child' of 'Parent': a dependency cycle"])
        self.assertEqual(list(parent.children), [])
        bpy.context.view_layer.update()


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []))
