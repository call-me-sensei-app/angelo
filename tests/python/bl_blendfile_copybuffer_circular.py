# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Angelo (upstream 0cb6498d8a0, #163647, taken before the 5.4 base: scripts/angelo/early_adoption.json): copying
objects whose dependencies are linked FROM a file and pasting them INTO that file resolves those dependencies to the
file's own local data.

Before it, the pasted object lost its parent and its constraint target (both linked from the file it was pasted
into). Angelo's own cases: the destination's IDs keep their extra users; pasted data is never placed inside what it
shows (an instancer of the active collection, directly or through nested instancers, goes to the scene collection,
else is not placed), Paste counts only placed objects, and an empty clipboard changes nothing. Runs in the background
with no fixtures:
``blender -b --factory-startup --python tests/python/bl_blendfile_copybuffer_circular.py``.
"""

import contextlib
import io
import re
import os
import shutil
import sys
import tempfile
import unittest

import bpy


CLIPBOARD = tempfile.mkdtemp(prefix="copybuffer-circular-clipboard-")


def own_clipboard():
    """The viewport clipboard (``<temporary directory>/copybuffer.blend``) in this process's own folder: never the
    shared one another Blender or test process uses. Factory settings reset it, so it follows every reset."""
    bpy.context.preferences.filepaths.temporary_directory = CLIPBOARD
    assert_own_clipboard()


def assert_own_clipboard():
    """Blender falls back to the system's temporary folder when it refuses the preference (a path too long for its
    field, say): the session folder it actually uses must be inside ours before anything is copied or pasted."""
    session, ours = os.path.realpath(bpy.app.tempdir), os.path.realpath(CLIPBOARD)
    if os.path.commonpath([session, ours]) != ours:
        raise AssertionError("Blender's temporary folder %r is not this test's %r" % (session, ours))


@contextlib.contextmanager
def printed():
    """What Python's standard output gets meanwhile (``bpy.ops`` writes an operator's reports there in a background
    run), as a list holding one string once the block ends."""
    out = []
    with contextlib.redirect_stdout(io.StringIO()) as capture:
        try:
            yield out
        finally:
            out.append(capture.getvalue())


def pasted_count(report):
    """The count in Paste's report ("N object(s) pasted"), exactly; there must be one such line."""
    counts = re.findall(r"^Info: (\d+) object\(s\) pasted$", report, re.M)
    assert len(counts) == 1, report
    return int(counts[0])


def view3d():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                region = next(region for region in area.regions if region.type == "WINDOW")
                return {"window": window, "area": area, "region": region}
    raise AssertionError("no 3D View in the startup file: the copy and paste operators need one")


def empty_scene():
    bpy.ops.wm.read_factory_settings(use_empty=False)
    own_clipboard()
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob)


def add(name, parent=None):
    ob = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(ob)
    ob.parent = parent
    return ob


def copy(objects):
    bpy.context.view_layer.update()
    for ob in bpy.context.view_layer.objects:
        ob.select_set(ob in objects)
    bpy.context.view_layer.objects.active = objects[0]   # Paste makes it active again.
    assert_own_clipboard()
    with bpy.context.temp_override(**view3d()):
        assert bpy.ops.view3d.copybuffer() == {"FINISHED"}


def paste_into(path, active_collection=None, expect="FINISHED", keep=(), opened=None):
    """Open ``path`` and paste; ``keep``: names of objects left selected (the first active), with an Undo step
    recorded before the paste so a test can undo it; ``opened``: called on the opened file before the paste."""
    bpy.ops.wm.open_mainfile(filepath=path)
    if opened is not None:
        opened()
    for ob in bpy.context.view_layer.objects:
        ob.select_set(ob.name in keep)
    if keep:
        bpy.context.view_layer.objects.active = bpy.data.objects[keep[0]]
        with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
            bpy.ops.ed.undo_push(message="Before paste")
    if active_collection is not None:
        layer = bpy.context.view_layer.layer_collection.children[active_collection]
        bpy.context.view_layer.active_layer_collection = layer
    assert_own_clipboard()
    view3d()   # The startup screen has a 3D View, as the interface's Paste has.
    # True: its Undo step, as from the interface. Window only: a background run has no redo panel to add to an
    # area (an undo-pushing call with one there stops Blender in background mode), and Paste needs the scene only.
    with printed() as out, bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        result = bpy.ops.view3d.pastebuffer("EXEC_DEFAULT", True)
    assert result == {expect}, result
    return out[0]


class CopyBufferCircular(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="copybuffer-circular-")
        self.path = os.path.join(self.folder.name, "home.blend")

    def tearDown(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        own_clipboard()
        self.folder.cleanup()

    def save_home(self, *names):
        empty_scene()
        for name in names:
            add(name)
        bpy.ops.wm.save_as_mainfile(filepath=self.path)

    def link_from_home(self, *names):
        empty_scene()
        with bpy.data.libraries.load(self.path, link=True) as (_source, into):
            into.objects = list(names)
        return {ob.name: ob for ob in into.objects}

    def assert_nothing_linked_from_home(self):
        """The destination never links from itself, and nothing in it stays linked."""
        home = os.path.realpath(self.path)
        self.assertEqual([lib.filepath for lib in bpy.data.libraries
                          if os.path.realpath(bpy.path.abspath(lib.filepath)) == home], [])
        self.assertEqual([ob.name for ob in bpy.data.objects if ob.library], [])

    def assert_local(self, ob, name):
        self.assertIsNotNone(ob, name)
        self.assertEqual(ob.name, name)
        self.assertIsNone(ob.library, name)

    def test_parent_and_constraint_target_linked_from_the_destination(self):
        self.save_home("Target", "Holder")
        linked = self.link_from_home("Target", "Holder")
        pasted = add("Pasted", parent=linked["Holder"])
        pasted.constraints.new("COPY_LOCATION").target = linked["Target"]
        copy([pasted])
        self.assertEqual(pasted_count(paste_into(self.path)), 1)
        pasted = bpy.data.objects["Pasted"]
        self.assertIsNone(pasted.library)
        self.assert_local(pasted.parent, "Holder")
        self.assert_local(pasted.constraints[0].target, "Target")
        self.assertEqual(sorted(ob.name for ob in bpy.data.objects), ["Holder", "Pasted", "Target"])
        self.assert_nothing_linked_from_home()

    def test_a_chain_of_pasted_objects_around_linked_ones(self):
        """Two pasted objects, one parented to the other, each constrained to a different object of the destination."""
        self.save_home("A", "B")
        linked = self.link_from_home("A", "B")
        top = add("Top")
        top.constraints.new("TRACK_TO").target = linked["A"]
        child = add("Child", parent=top)
        child.constraints.new("COPY_ROTATION").target = linked["B"]
        copy([top, child])
        self.assertEqual(pasted_count(paste_into(self.path)), 2)
        top, child = bpy.data.objects["Top"], bpy.data.objects["Child"]
        self.assertIs(child.parent, top)
        self.assert_local(top.constraints[0].target, "A")
        self.assert_local(child.constraints[0].target, "B")
        self.assertEqual(sorted(ob.name for ob in bpy.data.objects), ["A", "B", "Child", "Top"])
        self.assert_nothing_linked_from_home()

    def test_a_destination_image_only_an_editor_shows_survives_the_cleared_indirect_use(self):
        """A pasted object's material stays linked from another file and used the destination's image: that use is
        cleared, but the image the destination's Image Editor shows keeps its user, and saving keeps it."""
        self.save_home()   # The destination, with one image an Image Editor shows and nothing else uses.
        bpy.ops.wm.open_mainfile(filepath=self.path)
        image = bpy.data.images.new("Shown", 4, 4)
        image.pack()
        editor = bpy.context.window_manager.windows[0].screen.areas[0]
        editor.type = "IMAGE_EDITOR"
        editor.spaces.active.image = image
        bpy.ops.wm.save_mainfile()

        middle = os.path.join(self.folder.name, "middle.blend")   # A material using the destination's image.
        empty_scene()
        with bpy.data.libraries.load(self.path, link=True) as (_source, into):
            into.images = ["Shown"]
        material = bpy.data.materials.new("Uses Shown")
        material.use_nodes = True
        material.node_tree.nodes.new("ShaderNodeTexImage").image = into.images[0]
        material.use_fake_user = True
        bpy.ops.wm.save_as_mainfile(filepath=middle)

        empty_scene()   # The copy: an object whose material is linked from the middle file.
        with bpy.data.libraries.load(middle, link=True) as (_source, into):
            into.materials = ["Uses Shown"]
        mesh = bpy.data.meshes.new("Painted")
        mesh.materials.append(into.materials[0])
        pasted = bpy.data.objects.new("Painted", mesh)
        bpy.context.scene.collection.objects.link(pasted)
        copy([pasted])

        paste_into(self.path)
        image = bpy.data.images["Shown"]
        self.assertIsNone(image.library)
        material = bpy.data.objects["Painted"].data.materials[0]
        self.assertEqual((material.name, material.library is not None), ("Uses Shown", True))   # Still linked,
        texture = next(node for node in material.node_tree.nodes if node.type == "TEX_IMAGE")
        self.assertIsNone(texture.image)   # but its use of the destination's image is cleared.
        editor = bpy.context.window_manager.windows[0].screen.areas[0].spaces.active
        self.assertEqual(editor.image, image)
        self.assertEqual(image.users, 1)   # The editor's, exactly: neither lost nor counted twice.
        bpy.ops.wm.save_mainfile()
        bpy.ops.wm.open_mainfile(filepath=self.path)
        self.assertIn("Shown", bpy.data.images)

    def test_an_instancer_of_the_active_collection_goes_to_the_scene_collection(self):
        """Pasting back an empty that instances a destination collection while that collection is active: placing
        it there would be a cycle, so it goes to the scene's own collection, never left in no collection."""
        empty_scene()
        kit = bpy.data.collections.new("Kit")
        bpy.context.scene.collection.children.link(kit)
        kit.objects.link(bpy.data.objects.new("Part", None))
        bpy.ops.wm.save_as_mainfile(filepath=self.path)
        empty_scene()
        with bpy.data.libraries.load(self.path, link=True) as (_source, into):
            into.collections = ["Kit"]
        instancer = add("Instancer")
        instancer.instance_type = "COLLECTION"
        instancer.instance_collection = into.collections[0]
        copy([instancer])
        self.assertEqual(pasted_count(paste_into(self.path, active_collection="Kit")), 1)
        instancer, kit = bpy.data.objects["Instancer"], bpy.data.collections["Kit"]
        self.assertIs(instancer.instance_collection, kit)
        self.assertIsNone(kit.library)
        self.assert_placed_in_the_scene_collection(instancer)
        self.assert_nothing_linked_from_home()

    def test_an_instancer_whose_collection_shows_the_active_one_through_an_instancer(self):
        """Nested: the pasted empty instances Kit, whose own empty instances Target, and Target is active. Inside
        Target it would show itself through Kit: it goes to the scene's own collection."""
        empty_scene()
        kit, target = bpy.data.collections.new("Kit"), bpy.data.collections.new("Target")
        for collection in (kit, target):
            bpy.context.scene.collection.children.link(collection)
        target.objects.link(bpy.data.objects.new("Piece", None))
        inner = bpy.data.objects.new("Inner", None)
        inner.instance_type, inner.instance_collection = "COLLECTION", target
        kit.objects.link(inner)
        bpy.ops.wm.save_as_mainfile(filepath=self.path)
        empty_scene()
        with bpy.data.libraries.load(self.path, link=True) as (_source, into):
            into.collections = ["Kit"]
        outer = add("Outer")
        outer.instance_type, outer.instance_collection = "COLLECTION", into.collections[0]
        copy([outer])
        self.assertEqual(pasted_count(paste_into(self.path, active_collection="Target")), 1)
        outer = bpy.data.objects["Outer"]
        self.assertIs(outer.instance_collection, bpy.data.collections["Kit"])
        self.assertIsNone(outer.instance_collection.library)
        self.assert_placed_in_the_scene_collection(outer)
        self.assertEqual([ob.name for ob in bpy.data.collections["Target"].objects], ["Piece"])
        self.assert_nothing_linked_from_home()

    @unittest.skipUnless(bpy.app.build_options.io_fbx, "the FBX collection importer is not in this build")
    def test_a_scene_with_no_collection_that_can_hold_it_pastes_nothing(self):
        """The scene's only collection belongs to a collection importer (not editable): the object can be placed
        nowhere, and Paste counts only what the scene holds (0) instead of an object no collection of it holds."""
        empty_scene()
        root = bpy.context.scene.collection
        for child in list(root.children):
            root.children.unlink(child)
        with bpy.context.temp_override(collection=root):
            self.assertEqual(bpy.ops.collection.importer_add(name="IO_FH_fbx"), {"FINISHED"})
        self.assertIsNotNone(root.importer)
        bpy.ops.wm.save_as_mainfile(filepath=self.path)
        empty_scene()
        copy([add("Loose")])
        # It changed the file (appended data, selection): one Undo step, and it says 0 were pasted.
        report = paste_into(self.path, keep=())
        self.assertEqual(pasted_count(report), 0)
        self.assertNotIn("Loose", bpy.context.view_layer.objects)
        self.assertEqual([ob.name for ob in bpy.context.scene.collection.all_objects], [])

    def kit_and_target_home(self, protected_root=False):
        """The destination: sibling collections Kit and Target, Kit's empty Inner instancing Target. With
        ``protected_root`` the scene's own collection belongs to a collection importer (Kit and Target, made
        after, stay editable)."""
        empty_scene()
        root = bpy.context.scene.collection
        if protected_root:
            for child in list(root.children):
                root.children.unlink(child)
            with bpy.context.temp_override(collection=root):
                self.assertEqual(bpy.ops.collection.importer_add(name="IO_FH_fbx"), {"FINISHED"})
        if protected_root:   # The data API refuses children here; the Outliner's New Collection makes them.
            outliner = next(area for area in bpy.context.window_manager.windows[0].screen.areas
                            if area.type == "OUTLINER")
            region = next(region for region in outliner.regions if region.type == "WINDOW")
            made = []
            for name in ("Kit", "Target"):
                before = set(bpy.data.collections)
                with bpy.context.temp_override(window=bpy.context.window_manager.windows[0], area=outliner,
                                               region=region):
                    self.assertEqual(bpy.ops.outliner.collection_new(nested=False), {"FINISHED"})
                (new,) = set(bpy.data.collections) - before
                new.name = name
                made.append(new)
            kit, target = made
            self.assertEqual(sorted(child.name for child in root.children), ["Kit", "Target"])
        else:
            kit, target = bpy.data.collections.new("Kit"), bpy.data.collections.new("Target")
            for collection in (kit, target):
                root.children.link(collection)
        target.objects.link(bpy.data.objects.new("Piece", None))
        inner = bpy.data.objects.new("Inner", None)
        inner.instance_type, inner.instance_collection = "COLLECTION", target
        kit.objects.link(inner)
        bpy.ops.wm.save_as_mainfile(filepath=self.path)

    def outer_instancing_linked_kit(self):
        empty_scene()
        with bpy.data.libraries.load(self.path, link=True) as (_source, into):
            into.collections = ["Kit"]
        outer = bpy.data.objects.new("Outer", None)
        outer.instance_type, outer.instance_collection = "COLLECTION", into.collections[0]
        return outer

    def assert_no_cycle_through_target(self):
        target = bpy.data.collections["Target"]
        self.assertEqual([ob.name for ob in target.all_objects], ["Piece"])
        self.assertEqual(list(target.children), [])

    @unittest.skipUnless(bpy.app.build_options.io_fbx, "the FBX collection importer is not in this build")
    def test_with_a_protected_scene_collection_a_cycle_is_never_placed(self):
        """Nested, as above, but the scene's own collection belongs to an importer: nowhere is safe, so the
        empty is not placed (Paste counts it out) rather than placed inside Target. The paste is one Undo step:
        undoing it brings back the selection and active object it cleared."""
        self.kit_and_target_home(protected_root=True)
        outer = self.outer_instancing_linked_kit()
        bpy.context.scene.collection.objects.link(outer)
        copy([outer])
        report = paste_into(self.path, active_collection="Target", keep=("Piece",))
        self.assertEqual(pasted_count(report), 0)
        outer = bpy.data.objects["Outer"]
        self.assertIs(outer.instance_collection, bpy.data.collections["Kit"])
        self.assertEqual(list(outer.users_collection), [])
        self.assert_no_cycle_through_target()
        with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
            self.assertEqual(bpy.ops.ed.undo(), {"FINISHED"})
        self.assertNotIn("Outer", bpy.data.objects)
        piece = bpy.data.objects["Piece"]
        self.assertTrue(piece.select_get())
        self.assertEqual(bpy.context.view_layer.objects.active, piece)

    def test_the_scene_collection_is_never_a_fallback_inside_what_it_shows(self):
        """Kit (in no scene collection) holds Inner, which instances the scene's own collection: an empty
        instancing Kit would show the scene's collection, so neither Target nor the scene's collection may hold
        it, and it is not placed."""
        empty_scene()
        kit, target = bpy.data.collections.new("Kit"), bpy.data.collections.new("Target")
        kit.use_fake_user = True   # Kept in the file though no scene holds it.
        bpy.context.scene.collection.children.link(target)
        target.objects.link(bpy.data.objects.new("Piece", None))
        kit.objects.link(bpy.data.objects.new("Inner", None))
        bpy.ops.wm.save_as_mainfile(filepath=self.path)
        outer = self.outer_instancing_linked_kit()
        bpy.context.scene.collection.objects.link(outer)
        copy([outer])

        def inner_instances_the_scene_collection():   # Live only: a file keeps no pointer to it.
            inner = bpy.data.objects["Inner"]
            inner.instance_type, inner.instance_collection = "COLLECTION", bpy.context.scene.collection
            self.assertIs(inner.instance_collection, bpy.context.scene.collection)
        report = paste_into(self.path, active_collection="Target", opened=inner_instances_the_scene_collection)
        self.assertEqual(pasted_count(report), 0)
        outer = bpy.data.objects["Outer"]
        self.assertIs(outer.instance_collection, bpy.data.collections["Kit"])
        self.assertEqual(list(outer.users_collection), [])
        self.assertNotIn("Outer", [ob.name for ob in bpy.context.scene.collection.all_objects])

    def test_a_paste_that_places_one_object_and_not_another_counts_one(self):
        """As above, with a plain object pasted alongside: it lands in the active Target, the instancer nowhere."""
        empty_scene()
        kit, target = bpy.data.collections.new("Kit"), bpy.data.collections.new("Target")
        kit.use_fake_user = True
        bpy.context.scene.collection.children.link(target)
        target.objects.link(bpy.data.objects.new("Piece", None))
        kit.objects.link(bpy.data.objects.new("Inner", None))
        bpy.ops.wm.save_as_mainfile(filepath=self.path)
        outer = self.outer_instancing_linked_kit()
        bpy.context.scene.collection.objects.link(outer)
        copy([outer, add("Plain")])

        def inner_instances_the_scene_collection():
            inner = bpy.data.objects["Inner"]
            inner.instance_type, inner.instance_collection = "COLLECTION", bpy.context.scene.collection
        report = paste_into(self.path, active_collection="Target", opened=inner_instances_the_scene_collection)
        self.assertEqual(pasted_count(report), 1)
        self.assertEqual([c.name for c in bpy.data.objects["Plain"].users_collection], ["Target"])
        self.assertEqual(list(bpy.data.objects["Outer"].users_collection), [])

    def test_an_object_only_a_pasted_scene_holds_counts_as_pasted(self):
        """The copied object points at another scene (an ID property) that holds it in its own collection: the
        paste brings that scene along, the object is placed there and not in the active scene, and it counts."""
        empty_scene()
        bpy.ops.wm.save_as_mainfile(filepath=self.path)
        empty_scene()
        other = bpy.data.scenes.new("Other")
        held = add("Held")
        other.collection.objects.link(held)
        held["scene"] = other
        copy([held])
        self.assertEqual(pasted_count(paste_into(self.path)), 1)
        held = bpy.data.objects["Held"]
        holders = [scene for scene in bpy.data.scenes if held.name in scene.collection.all_objects]
        self.assertEqual(len(holders), 1)
        self.assertIsNot(holders[0], bpy.context.scene)
        self.assertNotIn(held.name, bpy.context.scene.collection.all_objects)

    def test_a_clipboard_without_objects_leaves_the_selection(self):
        """Nothing to paste (a buffer with only a material): the viewport's Paste cancels and changes nothing,
        the selection included."""
        self.save_home("Selected")
        material = bpy.data.materials.new("Only a material")
        assert_own_clipboard()
        bpy.data.libraries.write(os.path.join(CLIPBOARD, "copybuffer.blend"), {material})
        paste_into(self.path, expect="CANCELLED", keep=("Selected",))
        selected = bpy.data.objects["Selected"]
        self.assertTrue(selected.select_get())
        self.assertEqual(bpy.context.view_layer.objects.active, selected)

    def test_a_pasted_collection_never_lands_inside_what_it_shows(self):
        """The Outliner's paste of a collection Wrapper holding Outer (instancing Kit, whose Inner instances
        Target), with Target active: Wrapper inside Target would show Target through Kit; it goes to the scene's
        own collection."""
        self.kit_and_target_home()
        outer = self.outer_instancing_linked_kit()
        wrapper = bpy.data.collections.new("Wrapper")
        bpy.context.scene.collection.children.link(wrapper)
        wrapper.objects.link(outer)
        assert_own_clipboard()   # The Outliner's clipboard is the viewport's file: what its Copy would write.
        bpy.data.libraries.write(os.path.join(CLIPBOARD, "copybuffer.blend"), {wrapper}, path_remap="ABSOLUTE")
        bpy.ops.wm.open_mainfile(filepath=self.path)
        layer = bpy.context.view_layer.layer_collection.children["Target"]
        bpy.context.view_layer.active_layer_collection = layer
        outliner = next(area for area in bpy.context.window_manager.windows[0].screen.areas
                        if area.type == "OUTLINER")
        region = next(region for region in outliner.regions if region.type == "WINDOW")
        assert_own_clipboard()
        with bpy.context.temp_override(window=bpy.context.window_manager.windows[0], area=outliner, region=region):
            self.assertEqual(bpy.ops.outliner.id_paste(), {"FINISHED"})
        wrapper = bpy.data.collections["Wrapper"]
        self.assertEqual([child.name for child in bpy.context.scene.collection.children if child == wrapper],
                         ["Wrapper"])
        self.assertIs(bpy.data.objects["Outer"].instance_collection, bpy.data.collections["Kit"])
        self.assert_no_cycle_through_target()
        self.assert_nothing_linked_from_home()

    def test_the_data_api_refuses_a_cycle_through_a_nested_instancer(self):
        """Blender's own collection API (every caller: paste, rigid-body collections, scripts): an empty instancing
        Kit, whose Inner instances Target, can be neither in Target nor in a collection made Target's child."""
        empty_scene()
        root = bpy.context.scene.collection
        kit, target, wrapper = (bpy.data.collections.new(name) for name in ("Kit", "Target", "Wrapper"))
        root.children.link(kit)
        root.children.link(target)
        inner = bpy.data.objects.new("Inner", None)
        inner.instance_type, inner.instance_collection = "COLLECTION", target
        kit.objects.link(inner)
        outer = bpy.data.objects.new("Outer", None)
        outer.instance_type, outer.instance_collection = "COLLECTION", kit
        with contextlib.suppress(RuntimeError):
            target.objects.link(outer)
        self.assertNotIn(outer, list(target.objects))
        wrapper.objects.link(outer)
        with contextlib.suppress(RuntimeError):
            target.children.link(wrapper)
        self.assertNotIn(wrapper, list(target.children))
        root.children.link(wrapper)   # Anywhere outside what it shows is fine.
        self.assertIn(wrapper, list(root.children))

    @unittest.skipUnless(bpy.app.build_options.bullet, "rigid bodies are not in this build")
    def test_a_rigid_body_constraints_collection_never_holds_a_cycle(self):
        """Target is the destination's rigid-body constraints collection and the pasted empty has a rigid-body
        constraint: its own placement and the constraints collection both refuse the cycle."""
        self.kit_and_target_home()
        bpy.ops.wm.open_mainfile(filepath=self.path)
        scene = bpy.context.scene
        with bpy.context.temp_override(scene=scene):
            self.assertEqual(bpy.ops.rigidbody.world_add(), {"FINISHED"})
        scene.rigidbody_world.constraints = bpy.data.collections["Target"]
        bpy.ops.wm.save_mainfile()
        outer = self.outer_instancing_linked_kit()
        bpy.context.scene.collection.objects.link(outer)
        bpy.context.view_layer.objects.active = outer
        with bpy.context.temp_override(scene=bpy.context.scene):   # The source file's own world.
            self.assertEqual(bpy.ops.rigidbody.world_add(), {"FINISHED"})
        with bpy.context.temp_override(object=outer, active_object=outer, selected_objects=[outer]):
            self.assertEqual(bpy.ops.rigidbody.constraint_add(), {"FINISHED"})
        self.assertIsNotNone(outer.rigid_body_constraint)
        copy([outer])
        self.assertEqual(pasted_count(paste_into(self.path, active_collection="Target")), 1)
        outer = bpy.data.objects["Outer"]
        self.assertIs(outer.instance_collection, bpy.data.collections["Kit"])
        self.assertIsNone(outer.instance_collection.library)
        self.assertIsNotNone(outer.rigid_body_constraint)   # Kept, though the constraints collection refused it.
        self.assertEqual([c.name for c in outer.users_collection], [bpy.context.scene.collection.name])
        self.assert_no_cycle_through_target()

    def assert_placed_in_the_scene_collection(self, ob):
        self.assertEqual([collection.name for collection in ob.users_collection], [bpy.context.scene.collection.name])
        self.assertIn(ob.name, bpy.context.view_layer.objects)
        self.assertTrue(ob.select_get())
        self.assertIs(bpy.context.view_layer.objects.active, ob)

    def test_into_another_file_the_dependencies_stay_linked(self):
        """The unchanged case: pasted elsewhere, the dependencies stay linked from their own file."""
        self.save_home("Target")
        linked = self.link_from_home("Target")
        pasted = add("Pasted")
        pasted.constraints.new("COPY_LOCATION").target = linked["Target"]
        copy([pasted])
        other = os.path.join(self.folder.name, "other.blend")
        empty_scene()
        bpy.ops.wm.save_as_mainfile(filepath=other)
        paste_into(other)
        target = bpy.data.objects["Pasted"].constraints[0].target
        self.assertIsNotNone(target)
        self.assertEqual(target.name, "Target")
        self.assertIsNotNone(target.library)
        self.assertEqual(os.path.realpath(bpy.path.abspath(target.library.filepath)), os.path.realpath(self.path))


if __name__ == "__main__":
    try:
        unittest.main(argv=[sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []))
    finally:
        shutil.rmtree(CLIPBOARD, ignore_errors=True)
