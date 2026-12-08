# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mirror-origin edge roles in real bounded scene captures; native proof is separate."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import inspect
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_native_scene_queries as fixtures

queries = fixtures.queries
# The shared fake-bpy fixture restores sys.modules after import. Reuse its
# existing owner/globals; a second import would create a different document epoch.
fingerprint_globals = inspect.unwrap(queries._fingerprints.capture).__globals__
metadata_globals = queries._metadata.settings.__func__.__globals__


def modifier(kind, **values):
    return SimpleNamespace(type=kind, name=kind, show_viewport=True, show_render=True,
                           show_in_editmode=False, show_on_cage=False, **values)


class MirrorDependencyTests(unittest.TestCase):
    def setUp(self):
        for namespace in (fingerprint_globals, metadata_globals):
            context = patch.dict(namespace, {"bpy": fixtures.fake_bpy})
            context.start()
            self.addCleanup(context.stop)
        queries.invalidate()
        self.owner = fixtures.FakeObject(101, "Owner", mesh=True)
        self.origin = fixtures.FakeObject(102, "Origin", mesh=True)
        self.other = fixtures.FakeObject(103, "Other", mesh=True)
        self.window = fixtures.window([self.owner, self.origin, self.other])
        self.window.scene.render = SimpleNamespace(use_simplify=True, simplify_subdivision=2, simplify_subdivision_render=2,
                                                   frame_map_old=100, frame_map_new=100, fps=24, fps_base=1.0)
        self.origin.modifiers = [modifier("SUBSURF", levels=1, render_levels=1)]
        self.owner.modifiers = [modifier("MIRROR", mirror_object=self.origin)]

    def targets(self):
        unsupported = []
        result = fingerprint_globals["_dependency_targets"](self.owner, unsupported)
        return result, unsupported

    def capture(self, budget=None):
        return queries._fingerprints.capture(self.window, self.owner, budget or queries._read_budget())

    def revision(self):
        return queries.object_revision(self.window, self.owner)

    def test_one_and_repeated_mirror_edges_keep_one_exclusive_target_and_charge(self):
        first_budget = queries._read_budget()
        first = self.capture(first_budget)
        self.assertTrue(first["exact"])
        self.owner.modifiers.append(modifier("MIRROR", mirror_object=self.origin))
        second_budget = queries._read_budget()
        second = self.capture(second_budget)
        self.assertEqual(self.targets(), ({102: (self.origin, True)}, []))
        self.assertTrue(second["exact"])
        self.assertEqual(second["captured"]["dependencies"], first["captured"]["dependencies"])
        # Only the extra owner's modifier is charged; the target is still read once.
        self.assertEqual(first_budget.items - second_budget.items, 1)
        self.assertEqual(first_budget.elements, second_budget.elements)
        self.assertEqual(first_budget.packed, second_budget.packed)

    def test_ordinary_modifier_role_dominates_before_and_after_mirror(self):
        mirror = self.owner.modifiers[0]
        boolean = modifier("BOOLEAN", object=self.origin)
        for stack in ([mirror, boolean], [boolean, mirror], [mirror, boolean, mirror]):
            with self.subTest(types=[m.type for m in stack]):
                self.owner.modifiers = stack
                self.assertEqual(self.targets()[0], {102: (self.origin, False)})
                with self.assertRaisesRegex(ValueError, "nested_dependency_configuration"):
                    self.revision()

    def test_roles_are_per_target_and_do_not_transfer_between_objects(self):
        self.owner.modifiers.append(modifier("BOOLEAN", object=self.other))
        self.assertEqual(self.targets()[0], {102: (self.origin, True), 103: (self.other, False)})
        self.assertTrue(self.capture()["exact"])
        self.other.modifiers = [modifier("SUBSURF")]
        with self.assertRaisesRegex(ValueError, "nested_dependency_configuration"):
            self.revision()

    def test_null_missing_self_and_nonobject_values_do_not_become_targets(self):
        self.owner.modifiers = [modifier("MIRROR", mirror_object=None), modifier("MIRROR"),
                                modifier("MIRROR", mirror_object=self.owner), modifier("BEVEL", width=.1)]
        self.assertEqual(self.targets(), ({}, []))

    def test_exact_modifier_type_and_field_qualify_not_other_object_fields(self):
        self.owner.modifiers = [modifier("MIRROR", use_axis=self.origin)]
        self.assertEqual(self.targets()[0], {102: (self.origin, False)})
        self.owner.modifiers = [modifier("ARRAY", offset_object=self.origin)]
        self.assertEqual(self.targets()[0], {102: (self.origin, False)})

    def test_parent_camera_focus_and_constraint_edges_remain_ordinary(self):
        for edge in ("parent", "focus", "target", "pole_target", "space_object", "targets", "pose"):
            with self.subTest(edge=edge):
                self.owner.parent, self.owner.constraints, self.owner.pose = None, [], None
                self.owner.type, self.owner.data = "MESH", fixtures.FakeMesh(1101)
                if edge == "parent":
                    self.owner.parent = self.origin
                elif edge == "focus":
                    self.owner.type = "CAMERA"
                    self.owner.data = SimpleNamespace(dof=SimpleNamespace(focus_object=self.origin))
                elif edge == "pose":
                    self.owner.pose = SimpleNamespace(bones=[SimpleNamespace(constraints=[
                        SimpleNamespace(type="COPY_LOCATION", target=self.origin)])])
                else:
                    values = {edge: [SimpleNamespace(target=self.origin)] if edge == "targets" else self.origin}
                    self.owner.constraints = [SimpleNamespace(type="COPY_LOCATION", **values)]
                self.assertEqual(self.targets()[0], {102: (self.origin, False)})

    def test_generic_modifier_particle_and_unknown_constraint_edges_retained(self):
        generic = modifier("UNKNOWN")
        settings = SimpleNamespace()
        constraint = SimpleNamespace(type="UNKNOWN")
        for edge in ("modifier", "particle", "constraint"):
            with self.subTest(edge=edge):
                self.owner.modifiers = [modifier("MIRROR", mirror_object=self.origin)]
                self.owner.particle_systems, self.owner.constraints = [], []
                if edge == "modifier":
                    self.owner.modifiers.append(generic)
                    expected = generic
                elif edge == "particle":
                    self.owner.particle_systems = [SimpleNamespace(settings=settings), SimpleNamespace(settings=None)]
                    expected = settings
                else:
                    self.owner.constraints = [constraint]
                    expected = constraint
                pointers = Mock(return_value=[self.origin])
                with patch.dict(fingerprint_globals, {"object_pointers": pointers}):
                    self.assertEqual(self.targets()[0], {102: (self.origin, False)})
                    pointers.assert_called_once_with(expected)

    def test_collections_keep_limitation_and_each_reference_getter_is_read_once(self):
        class CountedMirror:
            type = "MIRROR"
            reads = 0

            @property
            def mirror_object(inner):
                inner.reads += 1
                return self.origin

        counted = CountedMirror()
        collection = fixtures.FakeCollection(201, "Collection")
        self.owner.modifiers = [counted, modifier("BOOLEAN", collection=collection)]
        self.assertEqual(self.targets(), ({102: (self.origin, True)}, ["collection_instance_or_modifier_dependency"]))
        self.assertEqual(counted.reads, 1)

    def test_registered_collection_hashes_nested_links_geometry_and_modifier_settings(self):
        collection, child = fixtures.FakeCollection(201, "Contact"), fixtures.FakeCollection(202, "Nested")
        collection.objects, collection.children = [], [child]
        child.objects, child.children = [self.origin], []
        self.owner.modifiers = [modifier("FLESH", collection=collection)]
        before = self.revision()
        self.assertTrue({201, 202, self.origin.session_uid} <= queries.dependency_ids(self.capture()))
        self.origin.data.vertices[0].co[0] += .25
        reshaped = self.revision()
        self.assertNotEqual(before, reshaped)
        self.origin.modifiers[0].levels += 1
        subdivided = self.revision()
        self.assertNotEqual(reshaped, subdivided)
        collection.objects.append(self.origin)  # The same recursive set, with an extra direct link.
        relinked = self.revision()
        self.assertNotEqual(subdivided, relinked)
        child.objects.append(self.other)
        expanded = self.revision()
        self.assertNotEqual(relinked, expanded)
        self.window.scene.render.simplify_subdivision = 0
        simplified = self.revision()
        self.assertNotEqual(expanded, simplified)

        self.window.scene.objects.remove(self.origin)  # The collider collection links have not changed.
        deleted = self.revision()
        self.assertNotEqual(simplified, deleted)
        self.assertNotIn(self.origin.session_uid, queries.dependency_ids(self.capture()))
        self.origin.data.vertices[0].co[0] += .25
        self.assertEqual(deleted, self.revision())

    def test_a_beveled_collider_is_fingerprinted_exactly_by_its_settings(self):
        """Review of 46484ba7a97, MUST 2: the typed route's revision of a Flesh body reads a still collider with a
        Bevel by its settings (exact, no refusal), so a changed width or segment count is a new revision."""
        collection = fixtures.FakeCollection(201, "Contact")
        collection.objects, collection.children = [self.origin], []
        self.origin.modifiers = [modifier("BEVEL", width=.02, segments=2, profile_type="SUPERELLIPSE",
                                          miter_outer="MITER_SHARP", miter_inner="MITER_SHARP")]
        self.owner.modifiers = [modifier("FLESH", collection=collection)]
        captured = self.capture()
        self.assertTrue(captured["exact"], captured)
        before = self.revision()
        self.origin.modifiers[0].segments = 3
        more = self.revision()
        self.assertNotEqual(before, more)
        self.origin.modifiers[0].width = .03
        self.assertNotEqual(more, self.revision())

    def test_a_mirrored_and_beveled_collider_is_one_exact_revision_of_both(self):
        """Review of a4ea29ae04e, MUST: a still collider with a Mirror then a Bevel is read by both modifiers'
        settings (exact), so changing either one is a new revision of the Flesh body."""
        collection = fixtures.FakeCollection(201, "Contact")
        collection.objects, collection.children = [self.origin], []
        self.origin.modifiers = [modifier("MIRROR", use_axis=[True, False, False], use_bisect_axis=[False] * 3),
                                 modifier("BEVEL", width=.02, segments=2, profile_type="SUPERELLIPSE",
                                          miter_outer="MITER_SHARP", miter_inner="MITER_SHARP")]
        self.owner.modifiers = [modifier("FLESH", collection=collection)]
        captured = self.capture()
        self.assertTrue(captured["exact"], captured)
        before = self.revision()
        self.origin.modifiers[0].use_axis = [True, True, False]
        mirrored = self.revision()
        self.assertNotEqual(before, mirrored)
        self.origin.modifiers[1].segments = 3
        self.assertNotEqual(mirrored, self.revision())

    def test_a_custom_bevel_profile_is_part_of_the_colliders_exact_revision(self):
        """Review of d8a439be85a: a custom-profile Bevel on a still collider is read by its profile's points and
        sampling (Blender copies them with the modifier), so the capture is exact and moving a point is a new
        revision."""
        collection = fixtures.FakeCollection(201, "Contact")
        collection.objects, collection.children = [self.origin], []
        points = [SimpleNamespace(location=[0.0, 1.0], handle_type_1="AUTO", handle_type_2="AUTO"),
                  SimpleNamespace(location=[0.5, 0.5], handle_type_1="VECTOR", handle_type_2="VECTOR"),
                  SimpleNamespace(location=[1.0, 0.0], handle_type_1="AUTO", handle_type_2="AUTO")]
        profile = SimpleNamespace(points=points, preset="CUSTOM", use_clip=True, use_sample_straight_edges=False,
                                  use_sample_even_lengths=False)
        self.origin.modifiers = [modifier("BEVEL", width=.02, segments=2, profile_type="CUSTOM", custom_profile=profile,
                                          miter_outer="MITER_SHARP", miter_inner="MITER_SHARP")]
        self.owner.modifiers = [modifier("FLESH", collection=collection)]
        captured = self.capture()
        self.assertTrue(captured["exact"], captured)
        before = self.revision()
        points[1].location[0] = 0.4
        self.assertNotEqual(before, self.revision())

    def test_a_colliders_pivot_is_fenced_in_the_bodys_revision(self):
        """Review of d8a439be85a, MUST 2 (option A): a still collider mirrored about another object reads that
        object's placement, so the pivot is a dependency of the Flesh body's revision: moving it is a new revision
        (an accepted preview is then stale at commit)."""
        pivot = fixtures.FakeObject(104, "Pivot")
        self.window.scene.objects.append(pivot)
        collection = fixtures.FakeCollection(201, "Contact")
        collection.objects, collection.children = [self.origin], []
        mirror = modifier("MIRROR", use_axis=[True, False, False], use_bisect_axis=[False] * 3, mirror_object=pivot,
                          bl_rna=SimpleNamespace(properties=[SimpleNamespace(
                              identifier="mirror_object", type="POINTER", fixed_type=SimpleNamespace(identifier="Object"),
                              is_readonly=False)]))
        self.origin.modifiers = [mirror]
        self.owner.modifiers = [modifier("FLESH", collection=collection)]
        captured = self.capture()
        self.assertTrue(captured["exact"], captured)
        self.assertIn(104, queries.dependency_ids(captured))
        before = self.revision()
        pivot.matrix_world = [[1., 0., 0., .5], [0., 1., 0., 0.], [0., 0., 1., 0.], [0., 0., 0., 1.]]
        pivot.location = [.5, 0., 0.]
        self.assertNotEqual(before, self.revision())

    def test_a_parented_or_constrained_collider_is_exact_with_what_it_reads(self):
        """Opus collider review B2/B3 (option A step 3): a collider parented to a still Empty, and one constrained to
        another, are exact revisions of the Flesh body: the parent and the constraint target are rows, so moving
        either is a new revision; a collider parented to the body itself stays blocked (its copy would read the
        body's stale self)."""
        chair = fixtures.FakeObject(104, "Chair Root")
        target = fixtures.FakeObject(105, "Target")
        self.window.scene.objects.extend([chair, target])
        collection = fixtures.FakeCollection(201, "Contact")
        collection.objects, collection.children = [self.origin, self.other], []
        self.origin.parent = chair
        follow = SimpleNamespace(type="COPY_LOCATION", name="Follow", mute=False, influence=1.0, target=target,
                                 subtarget="", bl_rna=SimpleNamespace(properties=[SimpleNamespace(
                                     identifier="target", type="POINTER", is_readonly=False,
                                     fixed_type=SimpleNamespace(identifier="Object"))]))
        self.other.constraints = [follow]
        self.owner.modifiers = [modifier("FLESH", collection=collection)]
        captured = self.capture()
        self.assertTrue(captured["exact"], captured)
        self.assertTrue({104, 105} <= set(queries.dependency_ids(captured)))
        before = self.revision()
        chair.matrix_world = [[1., 0., 0., 0.], [0., 1., 0., .3], [0., 0., 1., 0.], [0., 0., 0., 1.]]
        chair.location = [0., .3, 0.]
        moved_parent = self.revision()
        self.assertNotEqual(before, moved_parent)
        target.matrix_world = [[1., 0., 0., .2], [0., 1., 0., 0.], [0., 0., 1., 0.], [0., 0., 0., 1.]]
        target.location = [.2, 0., 0.]
        self.assertNotEqual(moved_parent, self.revision())

    def test_a_control_rig_read_through_armature_constraint_targets_is_a_row(self):
        """tk-flesh4 MUST 7: an Armature constraint names its objects in its ``targets`` collection, not in a pointer
        of its own. The collection-aware walk gives that control rig a row, so moving it changes the body's revision
        at the same frame (the collider's own matrix and settings unchanged)."""
        control = fixtures.FakeObject(105, "Control Rig")
        self.window.scene.objects.append(control)
        collection = fixtures.FakeCollection(201, "Contact")
        collection.objects, collection.children = [self.origin], []
        pointer = SimpleNamespace(identifier="target", type="POINTER", is_readonly=False,
                                  fixed_type=SimpleNamespace(identifier="Object"))
        entry = SimpleNamespace(target=control, subtarget="", weight=1.0, bl_rna=SimpleNamespace(properties=[pointer]))
        skin = SimpleNamespace(type="ARMATURE", name="Skin", mute=False, influence=1.0, targets=[entry],
                               bl_rna=SimpleNamespace(identifier="ArmatureConstraint", properties=[SimpleNamespace(
                                   identifier="targets", type="COLLECTION", is_readonly=True,
                                   fixed_type=SimpleNamespace(identifier="ArmatureConstraintTargets"))]))
        self.origin.constraints = [skin]
        self.owner.modifiers = [modifier("FLESH", collection=collection)]
        captured = self.capture()
        self.assertTrue(captured["exact"], captured)
        self.assertIn(105, queries.dependency_ids(captured))
        before = self.revision()
        control.matrix_world = [[1., 0., 0., 0.], [0., 1., 0., .4], [0., 0., 1., 0.], [0., 0., 0., 1.]]
        control.location = [0., .4, 0.]
        self.assertNotEqual(before, self.revision())

    def test_a_colliders_texture_contents_are_part_of_the_bodys_revision(self):
        """tk-flesh4 MUST 1: a collider's Displace samples a Clouds texture. The body's revision is exact and records
        the texture's settings (``collider_textures``), so editing the same texture ID's noise scale is a new
        revision, while the body's own textured Displace keeps its ordinary limitation."""
        from angelo_agent import program_dependencies
        collection = fixtures.FakeCollection(201, "Contact")
        collection.objects, collection.children = [self.origin], []
        clouds = fixtures.FakeID(301, "Clouds")
        clouds.users, clouds.noise_scale, clouds.image, clouds.animation_data = 1, 0.25, None, None
        clouds.bl_rna = SimpleNamespace(
            identifier="CloudsTexture",
            properties=[SimpleNamespace(identifier="session_uid", type="INT", is_readonly=True,
                                        is_python_callback=False)],
        )
        pointer = SimpleNamespace(identifier="texture", type="POINTER", is_readonly=False,
                                  fixed_type=SimpleNamespace(identifier="Texture"))
        displace = modifier("DISPLACE", texture=clouds, strength=.1, mid_level=.5, direction="NORMAL", space="LOCAL",
                            vertex_group="", invert_vertex_group=False, texture_coords="LOCAL",
                            texture_coords_object=None, texture_coords_bone="", uv_layer="",
                            bl_rna=SimpleNamespace(identifier="DisplaceModifier", properties=[pointer]))
        self.origin.modifiers = [displace]
        self.owner.modifiers = [modifier("FLESH", collection=collection)]
        settings = lambda value, budget=None: [value.name, value.noise_scale]
        with patch.object(program_dependencies, "_rna_values", side_effect=settings):
            captured = self.capture()
            self.assertTrue(captured["exact"], captured)
            before = self.revision()
            clouds.noise_scale = 0.5
            self.assertNotEqual(before, self.revision())
            self.origin.modifiers = []
            self.owner.modifiers = [modifier("FLESH", collection=collection), displace]
            with self.assertRaisesRegex(ValueError, "displace_texture_dependency"):
                self.revision()

    def test_an_unsupported_indirect_target_offers_flesh_detach(self):
        """tk-flesh4 MUST 8: a collider's Shrinkwrap target is read only through the collider. Once that target gains
        a modifier no revision can read (a Boolean), the body has no exact revision, and the Flesh assignment
        reaching it is offered for detaching, so the agent can still clear or remove that Flesh."""
        collection = fixtures.FakeCollection(201, "Contact")
        collection.objects, collection.children = [self.origin], []
        wrap = modifier("SHRINKWRAP", target=self.other, wrap_method="NEAREST_SURFACEPOINT", wrap_mode="ON_SURFACE",
                        offset=0.0, vertex_group="", auxiliary_target=None,
                        bl_rna=SimpleNamespace(properties=[SimpleNamespace(
                            identifier="target", type="POINTER", is_readonly=False,
                            fixed_type=SimpleNamespace(identifier="Object"))]))
        self.origin.modifiers = [wrap]
        flesh = modifier("FLESH", collection=collection)
        self.owner.modifiers = [flesh]
        self.assertTrue(self.capture()["exact"])
        self.other.modifiers = [modifier("BOOLEAN", object=None, operand_type="OBJECT")]
        summary = self.capture()["summary"]
        self.assertIsNone(summary["object_revision"])
        self.assertEqual(summary["flesh_detach"]["modifiers"], [flesh.name])
        detached = queries.object_revision(self.window, self.owner, detaching=(flesh.name,))
        self.assertEqual(detached, summary["flesh_detach"]["revision"])

    def test_a_shared_indirect_chain_offers_every_layer_for_detaching_in_either_order(self):
        """Review tk-flesh6 MUST 4: layer 1 presses with A, which shrinkwraps to B; layer 2 presses with B, which
        shrinkwraps to C. A Boolean on C stops the revision; both layers reach C, so both are offered for detaching,
        whichever layer the observation visits first, and the projected revision detaching both is exact."""
        target = lambda value: modifier("SHRINKWRAP", target=value, wrap_method="NEAREST_SURFACEPOINT",
                                        wrap_mode="ON_SURFACE", offset=0.0, vertex_group="", auxiliary_target=None,
                                        bl_rna=SimpleNamespace(properties=[SimpleNamespace(
                                            identifier="target", type="POINTER", is_readonly=False,
                                            fixed_type=SimpleNamespace(identifier="Object"))]))
        fitting = fixtures.FakeObject(104, "Fitting", mesh=True)
        self.window.scene.objects.append(fitting)
        first, second = fixtures.FakeCollection(201, "Proxy"), fixtures.FakeCollection(202, "Garment")
        first.objects, first.children = [self.origin], []
        second.objects, second.children = [self.other], []
        self.origin.modifiers, self.other.modifiers = [target(self.other)], [target(fitting)]
        fitting.modifiers = [modifier("BOOLEAN", object=None, operand_type="OBJECT")]
        layers = [modifier("FLESH", collection=first), modifier("FLESH", collection=second)]
        layers[0].name, layers[1].name = "Proxy Flesh", "Garment Flesh"
        for order in (layers, layers[::-1]):
            with self.subTest(first=order[0].name):
                queries.invalidate()
                self.owner.modifiers = list(order)
                summary = self.capture()["summary"]
                self.assertIsNone(summary["object_revision"])
                self.assertEqual(summary["flesh_detach"]["modifiers"], ["Garment Flesh", "Proxy Flesh"])

    def test_a_refusal_of_an_unreadable_collider_names_it_and_the_way_out(self):
        """Review tk-flesh6 MUST 5: whichever layer refuses first, the agent learns which collider input stopped the
        body's revision, why, and the way out; an armature's Rest Position is part of its row (MUST 2)."""
        from angelo_agent import program_flesh
        from angelo_agent.program_jobs import ProgramError
        from angelo_agent.refusal_codes import refusal_code
        from angelo_agent.scene_read_values import unreadable_revision
        collection = fixtures.FakeCollection(201, "Seat")
        collection.objects, collection.children = [self.origin], []
        self.origin.modifiers = [modifier("BOOLEAN", object=None, operand_type="OBJECT")]
        self.owner.modifiers = [modifier("FLESH", collection=collection)]
        state = self.capture()
        self.assertEqual([(row["object"], row["modifier"], row["collection"])
                          for row in state["captured"]["flesh_blockers"]], [("Origin", "FLESH", "Seat")])
        error = program_flesh.revision_refusal(self.window, self.owner,
                                               unreadable_revision(["nested_dependency_configuration"]), state)
        self.assertIsInstance(error, ProgramError)
        self.assertEqual(refusal_code(error), "UNSUPPORTED")
        for words in ("nested_dependency_configuration", "'Origin'", "'Seat'", "remove that collider",
                      "flesh_detach", "script"):
            self.assertIn(words, str(error))
        plain = unreadable_revision(["nested_dependency_configuration"])
        self.owner.modifiers = [modifier("SUBSURF", levels=1, render_levels=1)]
        self.assertIs(program_flesh.revision_refusal(self.window, self.owner, plain, state), plain)
        rig = SimpleNamespace(constraints=[], vertex_groups=[], type="ARMATURE", mode="OBJECT", pose=None,
                              data=SimpleNamespace(bones=[], pose_position="POSE"))
        posed = queries._metadata.rig(rig, queries._read_budget())
        rig.data.pose_position = "REST"
        self.assertNotEqual(posed, queries._metadata.rig(rig, queries._read_budget()))

    def test_a_new_object_joining_a_collider_collection_is_refused(self):
        """Review tk-flesh8 MUST 1 & tk-flesh9 SHOULD 1: a duplicate keeps its source's collections, so duplicating a
        read-only collider would add a collider at commit that no preview pressed with; moving the copy elsewhere in
        the same program is fine, and an unrelated local collection sharing a name with a linked collider child is
        distinguished by collection UID as commit resolves destinations."""
        from angelo_agent import program_flesh
        from angelo_agent.program_jobs import ProgramError
        seat = fixtures.FakeCollection(201, "Seat")
        linked_parts = fixtures.FakeCollection(202, "Parts")
        linked_parts.library, linked_parts.children = SimpleNamespace(name="lib.blend"), []
        local_parts = fixtures.FakeCollection(203, "Parts")
        local_parts.library, local_parts.children = None, []
        props = fixtures.FakeCollection(204, "Props")
        props.library, props.children = None, []
        seat.library = None
        seat.children = [linked_parts]
        master = fixtures.FakeCollection(200, "Scene Collection")
        master.children = [seat, local_parts, props]
        scene = SimpleNamespace(collection=master)
        binding = SimpleNamespace(scene=scene, memberships=(
            ("Seat", 201, ((201, ("Seat", (102,), (202,))), (202, ("Parts", (), ()))), (102,)),))
        extras = {"memberships": {"$copy": ["Seat"]}, "duplicate_sources": {}}
        stage = SimpleNamespace(binding={"colliders": binding}, extras=extras,
                                context=SimpleNamespace(aliases={"copy": object()}))
        with self.assertRaisesRegex(ProgramError, "would join the collider collection 'Seat'"):
            program_flesh.guard_new_memberships(stage)
        # Same-name local collection "Parts" (uid 203) resolves to local_parts at commit, NOT linked_parts (uid 202):
        extras["memberships"]["$copy"] = ["Parts"]
        program_flesh.guard_new_memberships(stage)
        # Without the unrelated local "Parts", "Parts" resolves to linked_parts (uid 202), which IS protected:
        master.children = [seat, props]
        with self.assertRaisesRegex(ProgramError, "'Parts'"):
            program_flesh.guard_new_memberships(stage)
        extras["memberships"]["$copy"] = ["Props"]   # Moved elsewhere in the same program.
        program_flesh.guard_new_memberships(stage)
        extras["memberships"] = {}
        extras["duplicate_sources"] = {"$copy": "plate-handle"}   # A duplicate of a bound (read-only) collider
        extras["live_memberships"] = {"plate-handle": ["Seat"]}   # inherits its source's live collections.
        with self.assertRaises(ProgramError):
            program_flesh.guard_new_memberships(stage)

    def test_collider_textures_non_native_meters_per_tile_and_stops_early(self):
        """Review tk-flesh9 MUST 1: non-native fallback meters each tile's own storage/channels and stops before
        reading remaining tiles once over budget; native path delegates metering to _held(..., max_bytes=...)."""
        from angelo_agent import collider_textures
        from angelo_agent.program_jobs import ProgramError
        from angelo_agent.refusal_codes import refusal_code
        visited = []

        class Tile:
            def __init__(self, idx, w, h, is_float=False, channels=4):
                self._idx, self._size, self.is_float, self.channels = idx, (w, h), is_float, channels
                self.number = 1001 + idx

            @property
            def size(self):
                visited.append(self._idx)
                return self._size

        # Tile 0 is small byte (16x16x4 = 1024); Tile 1 is float (64x64x4x4 = 65536 > 10000); Tile 2 never visited!
        tiles = [Tile(0, 16, 16, False, 4), Tile(1, 64, 64, True, 4), Tile(2, 16, 16, False, 4)]
        img = SimpleNamespace(source="TILED", tiles=tiles, channels=4, is_float=False, size=(16, 16))
        fake_mod = SimpleNamespace(NATIVE=None, _held=lambda *a, **k: 0)
        with patch.dict(sys.modules, {"angelo_agent.export_baked_images": fake_mod}):
            with self.assertRaises(ProgramError) as raised:
                collider_textures._sampled(img, None, 1, None, [100, 10000])
        self.assertEqual(refusal_code(raised.exception), "LIMIT_EXCEEDED")
        self.assertEqual(visited, [0, 1])   # Stopped at tile 1 without touching tile 2!
        # Native path never accesses image.size or tile.size at all:
        visited.clear()
        calls = []

        def fake_held(image, user, frame, hasher, render, *, max_bytes=None):
            calls.append(max_bytes)
            raise OverflowError("exceeds")

        fake_native = SimpleNamespace(NATIVE=SimpleNamespace(pixels=object()), _held=fake_held)
        with patch.dict(sys.modules, {"angelo_agent.export_baked_images": fake_native}):
            with self.assertRaises(ProgramError) as raised2:
                collider_textures._sampled(img, None, 1, None, [100, 2048])
        self.assertEqual(refusal_code(raised2.exception), "LIMIT_EXCEEDED")
        self.assertEqual(calls, [2048])
        self.assertEqual(visited, [])   # Zero tile.size accesses on native path!

    def test_a_collider_the_route_cannot_stage_refuses_with_what_unblocks_the_edit(self):
        """Review tk-flesh5 (decision S): every program staging a Flesh body evaluates its contact exactly. One that
        edits no Flesh, on a body whose existing collider the route cannot stage (a Text collider), is refused with the
        collider's reason, the collection, and what unblocks it; a Flesh edit keeps the plain admission refusal."""
        from angelo_agent import program_flesh, stage_links
        from angelo_agent.program_jobs import ProgramError
        from angelo_agent.refusal_codes import RefusalError, refusal_code
        sign = fixtures.FakeCollection(202, "Sign")
        sign.objects, sign.children = [self.origin], []
        self.owner.modifiers = [modifier("FLESH", collection=sign)]
        reason = RefusalError("FLESH collider 'Origin' needs a mesh with bounded topology: a FONT collider is not "
                              "supported in this version", code="UNSUPPORTED")
        move = {"kind": "transform", "target": "h", "parameters": {"location": [1, 0, 0]}}
        add = {"kind": "modifier_configure", "target": "h",
               "parameters": {"type": "FLESH", "modifier": "FLESH", "settings": {"strength": 0.5}}}
        management = SimpleNamespace(MASTER_COLLECTION="Scene Collection")
        self.window.scene.collection = fixtures.FakeCollection(200, "Scene Collection")
        with patch.object(program_flesh, "_read_collections", side_effect=reason), \
                patch.object(program_flesh, "_scene_roots", return_value={"Sign": sign}), \
                patch.object(stage_links, "available", return_value=True), \
                patch.dict(sys.modules, {"angelo_agent.action_object_management": management}):
            with self.assertRaises(ProgramError) as raised:
                program_flesh.bind(self.window.scene, {"h": self.owner}, {"operations": [move]}, [1, 1], {})
            message = str(raised.exception)
            self.assertEqual(refusal_code(raised.exception), "UNSUPPORTED")
            for words in ("FONT collider", "'Sign'", "remove that collider from the collection", "script"):
                self.assertIn(words, message)
            with self.assertRaises(RefusalError) as raised:
                program_flesh.bind(self.window.scene, {"h": self.owner}, {"operations": [add]}, [1, 1], {})
            self.assertNotIn("does not edit Flesh", str(raised.exception))

    def test_other_collection_pointers_and_shared_ordinary_edges_keep_their_guards(self):
        collection = fixtures.FakeCollection(201, "Operands")
        collection.objects, collection.children = [self.origin], []
        self.owner.modifiers = [modifier("BOOLEAN", operand_type="COLLECTION", collection=collection)]
        with self.assertRaisesRegex(ValueError, "collection_instance_or_modifier_dependency"):
            self.revision()
        self.owner.modifiers = [modifier("FLESH", collection=collection), modifier("BOOLEAN", object=self.origin)]
        with self.assertRaisesRegex(ValueError, "nested_dependency_configuration"):
            self.revision()

    def test_flesh_detach_binds_the_scope_observed_when_the_opening_detaches_more(self):
        """Only the first assignment blocked the observation; the program opens by detaching both. Once the first's
        collider is readable again, the observed first-only scope still binds (program_flesh.bind_revision), recovered
        from the record the observation made, rehashed once (no search over scopes)."""
        from angelo_agent import program_flesh

        abandoned, kept = fixtures.FakeCollection(201, "Contact A"), fixtures.FakeCollection(202, "Contact B")
        abandoned.objects, abandoned.children = [self.origin], []
        kept.objects, kept.children = [self.other], []
        self.origin.parent = self.owner
        first, second = modifier("FLESH", collection=abandoned), modifier("FLESH", collection=kept)
        first.name, second.name = "First", "Second"
        self.owner.modifiers = [first, second]
        proof = self.capture()["summary"]["flesh_detach"]
        self.assertEqual(proof["modifiers"], [first.name])
        self.origin.parent = None   # What blocked the observation is readable now: no proof today.
        self.assertNotIn("flesh_detach", self.capture()["summary"])
        backend = SimpleNamespace(window=self.window, store=SimpleNamespace(object_revision=None),
                                  _revision=lambda obj, handle: self.fail("the scoped path must bind"))
        # The fixture's own fingerprint module (imported once under the fake bpy; a second import would be another).
        modules = {"bpy": fixtures.fake_bpy,
                   "angelo_agent.scene_fingerprints": SimpleNamespace(
                       require_exact=fingerprint_globals["require_exact"],
                       observed_detach_scope=fingerprint_globals["observed_detach_scope"])}
        with patch.dict(sys.modules, modules):
            revision, scope = program_flesh.bind_revision(backend, self.owner, "handle", proof["revision"],
                                                          (first.name, second.name))
            self.assertEqual((revision, scope), (proof["revision"], (first.name,)))
            # A revision no covered scope matches is still refused (the exact one differs).
            revision, scope = program_flesh.bind_revision(backend, self.owner, "handle", "not-observed",
                                                          (first.name, second.name))
        self.assertNotEqual(revision, "not-observed")

    def test_flesh_detach_observation_fences_body_pointer_and_retained_geometry(self):
        from angelo_agent.identifiers import IdentifierTable

        abandoned, kept = fixtures.FakeCollection(201, "Contact A"), fixtures.FakeCollection(202, "Contact B")
        abandoned.objects, abandoned.children = [self.origin], []
        kept.objects, kept.children = [self.other], []
        self.origin.parent = self.owner
        first, second = modifier("FLESH", collection=abandoned), modifier("FLESH", collection=kept)
        first.name, second.name = "First", "Second"
        self.owner.modifiers = [first, second]

        summary = self.capture()["summary"]
        self.assertIsNone(summary["object_revision"])
        proof = summary["flesh_detach"]
        self.assertEqual(proof["modifiers"], [first.name])
        table = IdentifierTable()
        compact = table.compact(proof)
        self.assertEqual(table.revision(table.handle(compact["handle"]), compact["revision"]), proof["revision"])
        detached = lambda: queries.object_revision(self.window, self.owner, detaching=(first.name,))
        self.assertEqual(detached(), proof["revision"])
        self.origin.data.vertices[0].co[0] += 0.5
        self.assertEqual(detached(), proof["revision"])
        self.other.data.vertices[0].co[0] += 0.25
        retained_revision = detached()
        self.assertNotEqual(retained_revision, proof["revision"])
        self.owner.add_rest_position_attribute = True
        rest_revision = detached()
        self.assertNotEqual(rest_revision, retained_revision)
        first.collection = kept
        self.assertNotEqual(detached(), rest_revision)

        # The same object reached by a non-collider modifier is still an ordinary dependency.
        first.collection = abandoned
        self.owner.modifiers.append(modifier("BOOLEAN", object=self.origin))
        self.assertNotIn("flesh_detach", self.capture()["summary"])

    def test_flesh_detach_and_field_encodings_preserve_both_native_and_dependency_contracts(self):
        """Combined merge contract: unified capture() keeps r10's native=False and field_encodings (including
        dependency reader labels across Flesh collider collections) alongside Flesh's detaching/offer_detach."""
        from angelo_agent import recovery_evidence
        from angelo_agent.scene_coverage import captured_row
        from angelo_agent.scene_query_results import delta_changes

        encodings_mod = fingerprint_globals["field_encodings"]
        native_pass = fingerprint_globals["native_scene_pass"]
        abandoned, kept = fixtures.FakeCollection(201, "Contact A"), fixtures.FakeCollection(202, "Contact B")
        abandoned.objects, abandoned.children = [self.origin], []
        kept.objects, kept.children = [self.other], []
        self.origin.parent = self.owner
        first, second = modifier("FLESH", collection=abandoned), modifier("FLESH", collection=kept)
        first.name, second.name = "First", "Second"
        self.owner.modifiers = [first, second]
        origin_handle = queries.object_handle(self.origin)
        other_handle = queries.object_handle(self.other)
        owner_handle = queries.object_handle(self.owner)

        with patch.object(native_pass, "capture_single_object", return_value=None) as single:
            # native=False skips native re-entry, still computes flesh_detach and dependency encodings.
            with recovery_evidence.collect() as records:
                blocked = queries._fingerprints.capture(
                    self.window, self.owner, queries._read_budget(), offer_detach=True, native=False)
            self.assertEqual(single.call_count, 0)
            self.assertFalse(blocked["exact"])
            self.assertEqual(blocked["summary"]["flesh_detach"]["modifiers"], ["First"])
            self.assertEqual(blocked["encoding"], encodings_mod.PYTHON)
            self.assertEqual(blocked["encodings"]["context"], "context:unproven")
            self.assertEqual(blocked["encodings"]["dependencies"],
                             encodings_mod.dependencies_label({origin_handle: "mesh:python",
                                                               other_handle: "mesh:python"}))
            self.assertEqual(records, {})  # Neither the inexact capture nor its detached projection pollutes evidence.

            # native=True with detaching still skips the native fast pass, tags only retained targets,
            # and never writes a scoped detach revision into recovery_evidence.
            with recovery_evidence.collect() as records:
                detached = queries._fingerprints.capture(
                    self.window, self.owner, queries._read_budget(),
                    detaching=("First",), offer_detach=False, native=True)
            self.assertEqual(single.call_count, 0)
            self.assertTrue(detached["exact"])
            self.assertEqual(detached["encodings"]["context"], encodings_mod.CONTEXT)
            self.assertEqual(detached["encodings"]["dependencies"],
                             encodings_mod.dependencies_label({other_handle: "mesh:python"}))
            self.assertEqual(records, {})

            # Exact Flesh capture with native=True asks the native pass once (which declines), records
            # recovery evidence with encodings, and compares Flesh collider changes via field_encodings.
            self.origin.parent = None
            with recovery_evidence.collect() as records:
                before = queries._fingerprints.capture(
                    self.window, self.owner, queries._read_budget(), offer_detach=True, native=True)
            self.assertEqual(single.call_count, 1)
            self.assertTrue(before["exact"])
            self.assertEqual(before["encodings"]["dependencies"],
                             encodings_mod.dependencies_label({origin_handle: "mesh:python",
                                                               other_handle: "mesh:python"}))
            self.assertEqual(records[owner_handle]["encodings"]["dependencies"], before["encodings"]["dependencies"])

            # Removing a Flesh collider collection member is an exact dependency/collection change.
            abandoned.objects.clear()
            after_removed = queries._fingerprints.capture(
                self.window, self.owner, queries._read_budget(), native=False)
            snap = lambda st: {"objects": {owner_handle: captured_row(st)}, "membership_complete": True}
            changes, _, uncertain = delta_changes(snap(before), snap(after_removed))
            self.assertEqual(uncertain, 0)
            self.assertEqual(len(changes), 1)
            self.assertTrue(changes[0]["exact"])
            self.assertTrue({"dependencies", "modifier_collections"} <= set(changes[0]["fields"]))

            # A retained Flesh collider switching geometry readers (e.g. Edit Mode) leaves dependencies uncompared.
            abandoned.objects.append(self.origin)
            real_mesh = queries._fingerprints.geometry.mesh

            def edit_origin(obj, work, *args, **kwargs):
                result = real_mesh(obj, work, *args, **kwargs)
                if obj is self.origin and result:
                    return dict(result, source="LIVE_EDIT_MESH", geometry_revision="edit:1")
                return result

            with patch.object(queries._fingerprints.geometry, "mesh", side_effect=edit_origin):
                after_edit = queries._fingerprints.capture(
                    self.window, self.owner, queries._read_budget(), native=False)
            changes, _, uncertain = delta_changes(snap(before), snap(after_edit))
            self.assertEqual(uncertain, 1)
            self.assertNotIn("dependencies", changes[0].get("fields", ()))
            self.assertFalse(changes[0].get("exact", False))

    def test_parent_constraint_and_pose_refusals_are_not_exempted(self):
        for field, value in (("parent", self.other),
                             ("constraints", [SimpleNamespace(name="Copy", type="COPY_LOCATION", target=self.other)]),
                             ("pose", SimpleNamespace(bones=[SimpleNamespace(constraints=[object()])]))):
            with self.subTest(field=field), patch.object(self.origin, field, value):
                with self.assertRaisesRegex(ValueError, "nested_dependency_configuration"):
                    self.revision()

    def test_physics_excludes_only_new_modifier_exemption(self):
        for field in ("rigid_body", "rigid_body_constraint"):
            with self.subTest(field=field), patch.object(self.origin, field, object(), create=True):
                with self.assertRaisesRegex(ValueError, "nested_dependency_configuration"):
                    self.revision()
                # This owner capture's historical plain-origin behavior is unchanged.
                with patch.object(self.origin, "modifiers", []):
                    self.assertTrue(self.capture()["exact"])

    def test_sculpt_and_unknown_data_refusals_remain(self):
        with patch.object(self.origin, "mode", "SCULPT"):
            with self.assertRaisesRegex(ValueError, "live_sculpt_dependency"):
                self.revision()
        with patch.object(self.origin, "type", "VOLUME"):
            with self.assertRaisesRegex(ValueError, "unfingerprinted_dependency_data"):
                self.revision()

    def test_driver_metadata_refuses_without_reading_expression_or_evaluating(self):
        class Driver:
            type = "SCRIPTED"
            variables = []

            @property
            def expression(self):
                raise AssertionError("Must not read or evaluate a driver expression")

        driver = SimpleNamespace(data_path="location", array_index=0, driver=Driver(), mute=False, is_valid=True)
        self.origin.animation_data = SimpleNamespace(action=None, nla_tracks=[], drivers=[driver])
        with self.assertRaisesRegex(ValueError, "animation_driver_expressions"):
            self.revision()

    def test_retained_dependency_capture_and_invalidation_ids(self):
        state = self.capture()
        dependency = state["captured"]["dependencies"][0]
        self.assertEqual(set(dependency), {"object", "matrix_world", "transform", "geometry", "mesh_limitations",
                         "rig", "animation", "data_animation", "shape_key_animation", "materials"})
        self.assertEqual(state["captured"]["dependency_ids"], [102])
        self.assertTrue({1, 101, 102, self.owner.data.session_uid}.issubset(queries.dependency_ids(state)))
        self.assertIsNotNone(dependency["geometry"])

    def test_original_data_transform_and_identity_change_revision_a_still_objects_frame_does_not(self):
        previous = self.revision()
        self.origin.data.vertices[0].co[0] += .25
        changed = self.revision()
        self.assertNotEqual(previous, changed)
        self.origin.location[0] += 2
        self.origin.matrix_world[0][3] += 2
        moved = self.revision()
        self.assertNotEqual(changed, moved)
        # Nothing moves the owner or its mirror origin in time, so the frame is not in its revision
        # (scene_fingerprints.context_field); test_native_frame_free_revisions covers the time-dependent side.
        self.window.scene.frame_current = 2
        self.assertEqual(moved, self.revision())
        self.assertEqual(queries.object_revision_at_frame(self.window, self.owner, 1), moved)
        self.owner.modifiers[0].mirror_object = self.other
        self.assertNotEqual(moved, queries.object_revision_at_frame(self.window, self.owner, 1))

    def test_origin_modifier_configuration_keeps_separate_full_revision(self):
        owner_before, origin_before = self.revision(), queries.object_revision(self.window, self.origin)
        self.origin.modifiers[0].levels = 2
        # The origin's separately observed revision still binds its complete modifier settings.
        self.assertNotEqual(queries.object_revision(self.window, self.origin), origin_before)
        self.assertEqual(self.revision(), owner_before)

    def test_frame_recovery_reads_the_object_once(self):
        at_one = self.revision()
        self.window.scene.frame_current = 2
        capture = queries._fingerprints.capture
        with patch.object(queries._fingerprints, "capture", wraps=capture) as counted:
            self.assertEqual(queries.object_revision_at_frame(self.window, self.owner, 1), at_one)
        self.assertEqual(counted.call_count, 1, "One capture both gates exactness and is hashed")

    def test_an_incomplete_frame_capture_is_never_hashed_as_exact(self):
        at_one = self.revision()
        self.window.scene.frame_current = 2
        with patch.object(queries, "MAX_ELEMENTS", 1):
            exhausted = queries._read_budget()
        with self.assertRaisesRegex(ValueError, "original_state_work_budget"):
            queries._fingerprints.revision_at_frame(self.window, self.owner, exhausted, 1)
        # Through the public read: a pass that ran out of budget refuses, whichever capture it is.
        budgets = iter([queries._read_budget(), exhausted, exhausted])
        with patch.object(queries, "_read_budget", side_effect=lambda deadline=None: next(budgets)):
            try:
                revision = queries.object_revision_at_frame(self.window, self.owner, 1)
            except ValueError as error:
                self.assertIn("original_state_work_budget", str(error))
            else:
                self.assertEqual(revision, at_one, "A returned revision is the exact one, never a partial hash")

    def test_budget_exhaustion_and_epoch_replacement_still_refuse(self):
        with patch.object(queries, "MAX_ELEMENTS", 1):
            with self.assertRaisesRegex(ValueError, "original_state_work_budget"):
                self.revision()
        capture = queries._fingerprints
        with patch.object(capture, "current_epoch", side_effect=[1, 2]):
            with self.assertRaisesRegex(ValueError, "Document IDs were replaced"):
                self.capture()


if __name__ == "__main__":
    unittest.main()
