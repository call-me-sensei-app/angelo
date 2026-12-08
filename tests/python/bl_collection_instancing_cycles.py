# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Angelo: a collection is never put inside what it shows through nested instancers.

Blender's own checks followed child collections and one level of instancing, so linking an empty whose instance
collection shows the target through a second instancer was accepted, and evaluating the scene then recursed without
end (the process stopped). Every way in is refused with a message saying why, and every caller keeps the data it had:
the data API (objects and child collections, any depth), Move/Link to Collection, Link Objects to Collections, Add
Collection Instance (which used to loop for ever when even the scene collection was shown), rigid-body constraints,
and an ``ID.user_remap`` that would close a cycle. Sharing a kit, nesting kits and instancing a sibling stay allowed.
Runs in the background with no fixtures:
``blender -b --factory-startup --python tests/python/bl_collection_instancing_cycles.py``.
"""

import sys
import unittest

import bpy


def empty_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


def instancer(name, collection):
    """An empty instancing ``collection``, in no collection yet."""
    ob = bpy.data.objects.new(name, None)
    ob.instance_type = 'COLLECTION'
    ob.instance_collection = collection
    return ob


def collection(name, parent=None):
    made = bpy.data.collections.new(name)
    if parent is not None:
        parent.children.link(made)
    return made


def chain(target, depth):
    """A kit that shows ``target`` through ``depth`` nested instancers: Kit0 -> Inst0 -> Kit1 -> ... -> target."""
    shown = target
    for level in reversed(range(depth)):
        kit = collection("Kit%d" % level)
        kit.objects.link(instancer("Inst%d" % level, shown))
        shown = kit
    return shown


def select_only(*objects):
    """Exactly ``objects`` selected, the last active (objects just linked: the view layer is synced first)."""
    bpy.context.view_layer.update()
    for ob in bpy.context.view_layer.objects:
        ob.select_set(ob in objects)
    bpy.context.view_layer.objects.active = objects[-1]
    assert {ob.name for ob in bpy.context.selected_objects} == {ob.name for ob in objects}


def evaluate():
    bpy.context.view_layer.update()   # Recursed without end on a cycle: the process stopped.


class DataAPITests(unittest.TestCase):
    def setUp(self):
        self.scene = empty_scene()
        self.target = collection("Target", self.scene.collection)

    def test_an_object_showing_its_collection_through_nested_instancers_is_refused(self):
        for depth in (2, 3, 5):
            with self.subTest(depth=depth):
                outer = instancer("Outer%d" % depth, chain(self.target, depth))
                with self.assertRaisesRegex(RuntimeError, "dependency cycle"):
                    self.target.objects.link(outer)
                self.assertNotIn(outer, self.target.objects[:])
                evaluate()

    def test_an_object_showing_an_ancestor_of_its_collection_is_refused(self):
        inner = collection("Inner", self.target)
        outer = instancer("Outer", chain(self.target, 2))
        with self.assertRaisesRegex(RuntimeError, "dependency cycle"):
            inner.objects.link(outer)
        evaluate()

    def test_a_child_collection_showing_its_new_parent_through_nested_instancers_is_refused(self):
        for depth in (2, 3):
            with self.subTest(depth=depth):
                kit = chain(self.target, depth)
                with self.assertRaisesRegex(RuntimeError, "dependency cycle"):
                    self.target.children.link(kit)
                self.assertNotIn(kit, self.target.children[:])
                evaluate()

    def test_a_duplicate_is_still_reported_as_a_duplicate(self):
        ob = bpy.data.objects.new("Plain", None)
        self.target.objects.link(ob)
        with self.assertRaisesRegex(RuntimeError, "already in collection"):
            self.target.objects.link(ob)

    def test_setting_the_instance_collection_last_is_refused_as_before(self):
        """The order that sets the instance collection after linking: its own check already followed nesting."""
        outer = bpy.data.objects.new("Outer", None)
        outer.instance_type = 'COLLECTION'
        self.target.objects.link(outer)
        kit = chain(self.target, 2)
        with self.assertRaisesRegex(RuntimeError, "dependency cycle"):   # Raised, never a silent no-op.
            outer.instance_collection = kit
        self.assertIsNone(outer.instance_collection)
        evaluate()

    def test_a_stale_instanced_cache_never_lets_a_cycle_through(self):
        """The setter read the kit's cached instanced objects: warmed before an edit inside the kit, it missed it."""
        kit = collection("Kit")
        inner = bpy.data.objects.new("Inner", None)
        inner.instance_type = 'COLLECTION'
        kit.objects.link(inner)
        spare = bpy.data.objects.new("Spare", None)
        spare.instance_type = 'COLLECTION'
        spare.instance_collection = kit   # Builds the kit's cache.
        inner.instance_collection = self.target   # Now the kit shows Target.
        outer = bpy.data.objects.new("Outer", None)
        outer.instance_type = 'COLLECTION'
        self.target.objects.link(outer)
        with self.assertRaisesRegex(RuntimeError, "dependency cycle"):
            outer.instance_collection = kit
        self.assertIsNone(outer.instance_collection)
        evaluate()

    def test_sharing_and_nesting_kits_stay_allowed(self):
        """No cycle: the same kit in several collections, a kit instancing another kit, a sibling instanced."""
        leaf = collection("Leaf")
        leaf.objects.link(bpy.data.objects.new("Rock", None))
        kit = collection("Kit")
        kit.objects.link(instancer("LeafInKit", leaf))
        sibling = collection("Sibling", self.scene.collection)
        for name, where in (("A", self.target), ("B", self.target), ("C", sibling)):
            where.objects.link(instancer(name, kit))
        self.target.objects.link(instancer("SiblingShown", sibling))
        self.target.children.link(kit)
        evaluate()
        self.assertEqual(len(self.target.objects), 3)


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.scene = empty_scene()
        self.target = collection("Target", self.scene.collection)
        self.home = collection("Home", self.scene.collection)
        self.outer = instancer("Outer", chain(self.target, 2))
        self.home.objects.link(self.outer)
        bpy.context.view_layer.objects.active = self.outer
        self.outer.select_set(True)

    def test_move_to_collection_refused_leaves_the_object_where_it_was(self):
        with self.assertRaisesRegex(RuntimeError, "dependency cycle"):
            bpy.ops.object.move_to_collection(collection_uid=self.target.session_uid)
        self.assertEqual([c.name for c in self.outer.users_collection], ["Home"])
        evaluate()

    def test_link_to_collection_refused(self):
        with self.assertRaisesRegex(RuntimeError, "dependency cycle"):
            bpy.ops.object.link_to_collection(collection_uid=self.target.session_uid)
        self.assertEqual([c.name for c in self.outer.users_collection], ["Home"])
        evaluate()

    def test_link_objects_to_collections_refused_keeps_the_objects_collections(self):
        """Link/Transfer Data > Link Objects to Collections cleared every collection before adding."""
        source = bpy.data.objects.new("Source", None)
        self.target.objects.link(source)
        source.select_set(True)
        bpy.context.view_layer.objects.active = source
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            bpy.ops.object.make_links_data(type='GROUPS')
        self.assertIn("Skipped some collections because of cycle detected", printed.getvalue())
        self.assertEqual([c.name for c in self.outer.users_collection], ["Home"])
        evaluate()

    def test_link_objects_to_collections_keeps_where_a_linked_collection_places_it(self):
        """Review r10: a source in a linked collection C (under editable P) and in editable Q. An add to C lands
        in P, which already held the destination: that is no refusal, and P is kept (stock left it in P and Q)."""
        import os
        import tempfile
        library = os.path.join(tempfile.mkdtemp(), "kit-library.blend")
        source_in_library = bpy.data.objects.new("LinkedSource", None)
        holder = collection("C")
        holder.objects.link(source_in_library)
        bpy.data.libraries.write(library, {holder, source_in_library})
        bpy.data.collections.remove(holder)
        bpy.data.objects.remove(source_in_library)
        with bpy.data.libraries.load(library, link=True) as (data_from, data_to):
            data_to.collections = ["C"]
        linked = data_to.collections[0]
        source = linked.objects["LinkedSource"]
        p = collection("P", self.scene.collection)
        p.children.link(linked)
        q = collection("Q", self.scene.collection)
        q.objects.link(source)
        dest = bpy.data.objects.new("Dest", None)
        p.objects.link(dest)
        select_only(dest, source)
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            bpy.ops.object.make_links_data(type='GROUPS')
        self.assertNotIn("cycle", printed.getvalue())
        self.assertEqual(sorted(c.name for c in dest.users_collection), ["P", "Q"])
        evaluate()

    def test_link_instance_collection_refused_keeps_the_destination_and_its_users(self):
        """Link/Transfer Data > Link Instance Collection set the pointer directly, and never released the old one."""
        old = collection("Old")
        dest = instancer("Dest", old)
        self.target.objects.link(dest)
        source = instancer("Source", chain(self.target, 2))
        self.home.objects.link(source)
        users = old.users
        select_only(dest, source)
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            bpy.ops.object.make_links_data(type='DUPLICOLLECTION')
        self.assertIn("the instance collection shows a collection they are in", printed.getvalue())
        self.assertEqual(dest.instance_collection, old)
        self.assertEqual(old.users, users)
        evaluate()

    def test_link_instance_collection_releases_the_previous_one(self):
        old = collection("Old")
        dest = instancer("Dest", old)
        self.home.objects.link(dest)
        source = instancer("Source", collection("Fine"))
        self.home.objects.link(source)
        users = old.users
        select_only(dest, source)
        bpy.ops.object.make_links_data(type='DUPLICOLLECTION')
        self.assertEqual(dest.instance_collection.name, "Fine")
        self.assertEqual(old.users, users - 1)

    def test_a_partial_refusal_moves_the_rest_and_finishes(self):
        plain = bpy.data.objects.new("Plain", None)
        self.home.objects.link(plain)
        plain.select_set(True)
        self.assertEqual(bpy.ops.object.move_to_collection(collection_uid=self.target.session_uid), {'FINISHED'})
        self.assertEqual([c.name for c in plain.users_collection], ["Target"])
        self.assertEqual([c.name for c in self.outer.users_collection], ["Home"])
        evaluate()

    def test_a_refused_move_into_a_new_collection_leaves_no_collection(self):
        with self.assertRaisesRegex(RuntimeError, "dependency cycle"):
            bpy.ops.object.move_to_collection(collection_uid=self.target.session_uid, is_new=True,
                                              new_collection_name="Fresh")
        self.assertNotIn("Fresh", bpy.data.collections)
        self.assertEqual([c.name for c in self.outer.users_collection], ["Home"])

    def test_add_collection_instance_where_even_the_scene_collection_is_shown(self):
        """An empty instancing the scene collection inside the kit: every collection shows the kit. It looped for
        ever walking up to the scene collection; now it refuses at once."""
        kit = collection("SceneKit")
        kit.objects.link(instancer("ShowsScene", self.scene.collection))
        with self.assertRaisesRegex(RuntimeError, "dependency cycle"):   # CTest's timeout bounds a hang.
            bpy.ops.object.collection_instance_add(collection=kit.name)

    def test_add_collection_instance_moves_up_past_what_it_shows(self):
        inner = collection("InnerTarget", self.target)
        layer = bpy.context.view_layer.layer_collection.children["Target"].children["InnerTarget"]
        bpy.context.view_layer.active_layer_collection = layer
        bpy.ops.object.collection_instance_add(collection=chain(self.target, 2).name)
        added = bpy.context.view_layer.objects.active
        self.assertEqual([c.name for c in added.users_collection], ["Scene Collection"])
        self.assertNotIn(added, inner.objects[:])
        evaluate()

    def test_rigid_body_constraint_on_an_instancer_showing_the_constraints_collection(self):
        bpy.ops.rigidbody.world_add()
        anchor = bpy.data.objects.new("Anchor", None)
        self.home.objects.link(anchor)
        bpy.context.view_layer.objects.active = anchor
        bpy.ops.rigidbody.constraint_add(type='FIXED')
        constraints = self.scene.rigidbody_world.constraints
        shower = instancer("ShowsConstraints", chain(constraints, 2))
        self.home.objects.link(shower)
        bpy.context.view_layer.objects.active = shower
        with self.assertRaisesRegex(RuntimeError, "dependency cycle"):
            bpy.ops.rigidbody.constraint_add(type='FIXED')
        self.assertIsNone(shower.rigid_body_constraint)
        self.assertNotIn(shower, constraints.objects[:])
        evaluate()


class RemapTests(unittest.TestCase):
    def test_a_remap_that_would_close_a_cycle_drops_the_link_and_its_user(self):
        scene = empty_scene()
        target = collection("Target", scene.collection)
        old = collection("Old", target)
        kit = chain(target, 2)
        before = kit.users
        old.user_remap(kit)   # Target's child Old becomes the kit, which shows Target: dropped.
        self.assertNotIn(kit, target.children[:])
        self.assertEqual(kit.users, before)
        evaluate()

    def test_a_remap_closing_an_instance_only_cycle_breaks_it(self):
        """A shows B shows Old; Old becomes A: A shows B shows A, with no child link to drop."""
        scene = empty_scene()
        a = collection("A", scene.collection)
        b, old = collection("B"), collection("Old")
        ea, eb = instancer("EA", b), instancer("EB", old)
        a.objects.link(ea)
        b.objects.link(eb)
        users = {"A": a.users, "B": b.users}
        old.user_remap(a)
        self.assertEqual(sum(ob.instance_collection is None for ob in (ea, eb)), 1)
        self.assertEqual(a.users + b.users, users["A"] + users["B"])   # The broken link's user went.
        evaluate()

    def test_an_object_remap_closing_a_cycle_breaks_it(self):
        """An object in Target replaced by an instancer whose kit shows Target: the replacement leaves Target and
        keeps its own kit (valid where it already was)."""
        scene = empty_scene()
        target = collection("Target", scene.collection)
        home = collection("Home", scene.collection)
        plain = bpy.data.objects.new("Plain", None)
        target.objects.link(plain)
        kit = chain(target, 2)
        outer = instancer("Outer", kit)
        home.objects.link(outer)
        plain.user_remap(outer)
        self.assertIs(outer.instance_collection, kit)
        self.assertEqual([c.name for c in outer.users_collection], ["Home"])
        evaluate()

    def remap_warnings(self, old, new):
        """``old.user_remap(new)`` from Python, and the RuntimeWarnings it gives (its repairs, in English)."""
        import warnings
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            old.user_remap(new)
        return [str(w.message) for w in caught if issubclass(w.category, RuntimeWarning)]

    def outer_and_plain(self, outer_in_home=True):
        scene = empty_scene()
        target = collection("Target", scene.collection)
        home = collection("Home", scene.collection)
        plain = bpy.data.objects.new("Plain", None)
        target.objects.link(plain)
        outer = instancer("Outer", chain(target, 2))
        if outer_in_home:
            home.objects.link(outer)
        return target, plain, outer

    def test_an_object_remap_repair_reaches_the_script(self):
        """Review r6: the warning was drained into a report list Python discards: a script changed the scene
        silently."""
        _target, plain, outer = self.outer_and_plain()
        self.assertEqual(self.remap_warnings(plain, outer), [
            "Removed object 'Outer' from collection 'Target': it instances what shows that collection, a "
            "dependency cycle"])
        self.assertEqual([c.name for c in outer.users_collection], ["Home"])

    def test_an_object_held_only_where_it_closes_the_cycle_keeps_its_place_and_says_so(self):
        target, plain, outer = self.outer_and_plain(outer_in_home=False)
        self.assertEqual(self.remap_warnings(plain, outer), [
            "Cleared the instance collection 'Kit0' of object 'Outer': a dependency cycle"])
        self.assertEqual(list(outer.users_collection), [target])
        self.assertIsNone(outer.instance_collection)
        evaluate()
        # Review r12 MUST 1: the cleared pointer was Kit0's only user; the kit survives a save and a reopen.
        import os
        import tempfile
        path = os.path.join(tempfile.mkdtemp(prefix="instancing-cycle-kit-"), "kit.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.assertIn("Kit0", bpy.data.collections)

    def test_a_collection_remap_repair_reaches_the_script(self):
        scene = empty_scene()
        target = collection("Target", scene.collection)
        old = collection("Old", target)
        kit = chain(target, 2)
        self.assertEqual(self.remap_warnings(old, kit),
                         ["Removed child collection 'Kit0' of 'Target': a dependency cycle"])

    def test_a_remap_reports_only_its_own_repairs(self):
        """Nothing is kept for a later caller: a remap that repairs nothing says nothing, after one that did."""
        _target, plain, outer = self.outer_and_plain()
        self.assertTrue(self.remap_warnings(plain, outer))
        spare, other = bpy.data.objects.new("Spare", None), bpy.data.objects.new("Other", None)
        self.assertEqual(self.remap_warnings(spare, other), [])

    def test_a_remap_after_reopening_the_file_breaks_the_cycle(self):
        """Review r6: after a file read the collections have no object maps, and a remap leaves them dirty while
        its repair counts an object's holders (an assert-enabled build stopped there)."""
        import os
        import tempfile
        self.outer_and_plain()
        path = os.path.join(tempfile.mkdtemp(prefix="instancing-cycle-reopen-"), "reopen.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        plain, outer = bpy.data.objects["Plain"], bpy.data.objects["Outer"]
        self.assertEqual(len(self.remap_warnings(plain, outer)), 1)
        self.assertEqual([c.name for c in outer.users_collection], ["Home"])
        evaluate()

    def test_remap_users_reports_its_repairs(self):
        """The Outliner's Remap Users reports what its remap removed, as a warning of the operator."""
        import contextlib
        import io
        _target, plain, outer = self.outer_and_plain()
        window = bpy.context.window_manager.windows[0]
        outliner = next(area for area in window.screen.areas if area.type == "OUTLINER")
        region = next(region for region in outliner.regions if region.type == "WINDOW")
        with contextlib.redirect_stdout(io.StringIO()) as printed, \
                bpy.context.temp_override(window=window, area=outliner, region=region):
            result = bpy.ops.outliner.id_remap(
                'EXEC_DEFAULT', id_type='OBJECT', old_id=plain.session_uid, new_id=outer.session_uid)
        self.assertEqual(result, {'FINISHED'})
        self.assertIn("Removed object 'Outer' from collection 'Target'", printed.getvalue())
        self.assertEqual([c.name for c in outer.users_collection], ["Home"])

    def test_append_with_instance_collections_and_reused_local_data(self):
        """Tree appended and active; then Forest (an empty instancing Tree) appended with Instance Collections and
        Re-Use Local Data: its reference resolves to the local Tree, so its empty, placed in Tree, closed Tree ->
        Forest -> Tree (it was assigned with no check). It goes to the scene collection instead. Tree holds no
        object: Re-Use Local Data never reuses a collection that holds one (objects are not reusable)."""
        import os
        import tempfile
        empty_scene()
        tree = collection("Tree")
        collection("Branch", tree)
        forest = collection("Forest")
        forest.objects.link(instancer("TreeInForest", tree))
        library = os.path.join(tempfile.mkdtemp(prefix="instancing-cycle-append-"), "forest.blend")
        bpy.data.libraries.write(library, {tree, forest}, fake_user=True)
        empty_scene()
        bpy.ops.wm.append(directory=library + "/Collection/", filename="Tree")
        layer = bpy.context.view_layer.layer_collection.children["Tree"]
        bpy.context.view_layer.active_layer_collection = layer
        bpy.ops.wm.append(directory=library + "/Collection/", filename="Forest", instance_collections=True,
                          do_reuse_local_id=True)
        self.assertEqual(sorted(c.name for c in bpy.data.collections if c.name.startswith("Tree")), ["Tree"])
        empties = [ob for ob in bpy.data.objects
                   if ob.instance_collection and ob.instance_collection.name.startswith("Forest")]
        self.assertTrue(empties)
        local_tree = bpy.data.collections["Tree"]
        for empty in empties:
            self.assertNotIn(local_tree, empty.users_collection)
        evaluate()


class AppendPlacementTests(unittest.TestCase):
    """Appending places what shows the active collection in the scene collection, or nowhere with a warning."""

    def library(self, build):
        import os
        import tempfile
        empty_scene()
        build()
        path = os.path.join(tempfile.mkdtemp(prefix="instancing-cycle-placement-"), "kits.blend")
        bpy.data.libraries.write(path, set(bpy.data.collections) | set(bpy.data.objects), fake_user=True)
        return path

    def append(self, path, kind, name, **options):
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as out:
            bpy.ops.wm.append(directory=path + "/" + kind + "/", filename=name, **options)
        return out.getvalue()

    def tree_and_kit(self, depth):
        """Tree holds only a child collection, so appending it again re-uses the local one (Re-Use Local Data never
        reuses a collection holding an object)."""
        tree = collection("Tree")
        collection("Branch", tree)
        chain(tree, depth)   # Kit0 -> ... -> Tree

    def assert_tree_reused(self):
        self.assertEqual(sorted(c.name for c in bpy.data.collections if c.name.startswith("Tree")), ["Tree"])

    def activate_appended_tree(self, path):
        self.append(path, "Collection", "Tree")
        layer = bpy.context.view_layer.layer_collection.children["Tree"]
        bpy.context.view_layer.active_layer_collection = layer

    def test_a_collection_appended_as_a_child_goes_to_the_scene_collection(self):
        path = self.library(lambda: self.tree_and_kit(3))
        empty_scene()
        self.activate_appended_tree(path)
        self.append(path, "Collection", "Kit0", do_reuse_local_id=True)
        self.assert_tree_reused()
        kit = bpy.data.collections["Kit0"]
        self.assertIn(kit, bpy.context.scene.collection.children[:])
        self.assertNotIn(kit, bpy.data.collections["Tree"].children_recursive)
        evaluate()

    def test_an_appended_instancer_goes_to_the_scene_collection(self):
        def build():
            self.tree_and_kit(2)
            bpy.data.objects.new("Planter", None)
            bpy.data.objects["Planter"].instance_type = 'COLLECTION'
            bpy.data.objects["Planter"].instance_collection = bpy.data.collections["Kit0"]
        path = self.library(build)
        empty_scene()
        self.activate_appended_tree(path)
        self.append(path, "Object", "Planter", do_reuse_local_id=True)
        self.assert_tree_reused()
        planter = bpy.data.objects["Planter"]
        self.assertEqual([c.name for c in planter.users_collection], ["Scene Collection"])
        evaluate()

    def test_nowhere_safe_is_reported_and_nothing_is_placed(self):
        """Kit0 shows the active, re-used Tree, and the scene's own collection belongs to a collection importer (not
        editable): no collection may hold Kit0, so it is reported and not placed."""
        path = self.library(lambda: self.tree_and_kit(2))
        empty_scene()
        self.append(path, "Collection", "Tree")
        tree, root = bpy.data.collections["Tree"], bpy.context.scene.collection
        root.children.unlink(tree)   # An importer needs an empty collection.
        with bpy.context.temp_override(collection=root):
            self.assertEqual(bpy.ops.collection.importer_add(name="IO_FH_fbx"), {"FINISHED"})
        self.assertIsNotNone(root.importer)
        # The data API refuses children of the importer's collection; the Outliner's New Collection makes one.
        window = bpy.context.window_manager.windows[0]
        outliner = next(area for area in window.screen.areas if area.type == "OUTLINER")
        region = next(region for region in outliner.regions if region.type == "WINDOW")
        before = set(bpy.data.collections)
        with bpy.context.temp_override(window=window, area=outliner, region=region):
            self.assertEqual(bpy.ops.outliner.collection_new(nested=False), {"FINISHED"})
        (holder,) = set(bpy.data.collections) - before
        holder.children.link(tree)
        layer = bpy.context.view_layer.layer_collection.children[holder.name].children["Tree"]
        bpy.context.view_layer.active_layer_collection = layer
        printed = self.append(path, "Collection", "Kit0", do_reuse_local_id=True)
        self.assert_tree_reused()
        self.assertIn("Collection 'Kit0' was not placed", printed)
        kit = bpy.data.collections["Kit0"]
        self.assertNotIn(kit, root.children_recursive)
        self.assertNotIn(kit, bpy.data.collections["Tree"].children_recursive)
        evaluate()


class StalenessTests(unittest.TestCase):
    """The check's cached lists (one per collection) follow every kind of change: a cycle made right after a
    check warmed them is still refused."""

    def setUp(self):
        self.scene = empty_scene()
        self.target = collection("Target", self.scene.collection)
        self.kit = collection("Kit")
        self.inner = bpy.data.objects.new("Inner", None)
        self.inner.instance_type = 'COLLECTION'
        self.kit.objects.link(self.inner)
        home = collection("Home", self.scene.collection)
        home.objects.link(instancer("Warm", self.kit))   # A check that walked Kit: its list is cached.

    def refused(self):
        with self.assertRaisesRegex(RuntimeError, "dependency cycle"):
            self.target.objects.link(instancer("Outer", self.kit))
        evaluate()

    def test_after_the_setter_points_an_object_in_the_kit_at_target(self):
        self.inner.instance_collection = self.target
        self.refused()

    def test_after_an_instancer_of_target_is_linked_into_the_kit(self):
        self.kit.objects.link(instancer("Added", self.target))
        self.refused()

    def test_after_a_child_showing_target_is_linked_under_the_kit(self):
        sub = collection("Sub")
        sub.objects.link(instancer("SubInner", self.target))
        self.kit.children.link(sub)
        self.refused()

    def test_after_a_remap_points_the_kit_at_target(self):
        old = collection("Old")
        self.inner.instance_collection = old
        self.scene.collection.objects.link(instancer("Warm2", self.kit))   # Warm again after the setter.
        old.user_remap(self.target)
        self.refused()

    def test_the_new_set_link_loop_keeps_other_lists_and_still_refuses(self):
        """New empties in no collection reset nothing; the cycle through the kit is still found."""
        for i in range(20):
            ob = bpy.data.objects.new("Loop%d" % i, None)
            ob.instance_type = 'COLLECTION'
            ob.instance_collection = self.kit
            self.scene.collection.objects.link(ob)
        self.inner.instance_collection = self.target
        self.refused()

if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []))
