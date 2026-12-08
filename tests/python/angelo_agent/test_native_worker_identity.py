# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Original-ID keys in evaluated reads and ownership across a merge's evaluation callback."""

import suite_isolation  # noqa: F401  First: no real provider login (provider_isolation.py).

from contextlib import contextmanager
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_native_swap_instances import BPY, FakeGeometrySet, Item, collection, material, obj
from angelo_agent import worker_material_check, worker_materials, worker_merge
from angelo_agent.refusal_codes import RefusalError


class EvaluationIdentityTests(unittest.TestCase):
    def test_object_and_collection_references_keep_distinct_original_keys(self):
        first, second = obj("First instance"), obj("Second instance")
        first_copy, second_copy = first.evaluated_get(None), second.evaluated_get(None)
        first_copy.session_uid = second_copy.session_uid = 0
        first_collection = collection("First collection", first)
        second_collection = collection("Second collection", second)
        first_group = collection("First evaluated collection", first_copy)
        second_group = collection("Second evaluated collection", second_copy)
        first_group.original, second_group.original = first_collection, second_collection
        first_group.is_evaluated = second_group.is_evaluated = True
        first_group.session_uid = second_group.session_uid = 0
        a, b = obj("Collection instancer A", collection=first_group), obj("Collection instancer B", collection=second_group)
        root = obj("Geometry instances", kind="MESH")
        geometry = SimpleNamespace(mesh=None, curves=None, pointcloud=None, volume=None, grease_pencil=None,
                                   instances_pointcloud=lambda: SimpleNamespace(attributes={}),
                                   instance_references=lambda: (first_copy, second_copy, first_group, second_group))
        view = worker_material_check.View(object(), {})
        with (patch.dict(sys.modules, {"bpy": BPY}),
              patch.object(FakeGeometrySet, "from_evaluated_object", return_value=geometry)):
            root_uid = view.read(root)
            view.read(a)
            view.read(b)
            self.assertEqual([uid for _, uid, _ in view.links(root_uid)],
                             [first.session_uid, second.session_uid, first.session_uid, second.session_uid])
            self.assertEqual(view.members, {first_collection.session_uid: [first.session_uid],
                                            second_collection.session_uid: [second.session_uid]})
            self.assertIs(view.objects[first.session_uid], first)
            self.assertIs(view.objects[second.session_uid], second)

    def test_evaluated_slots_use_the_flag_even_if_copy_and_original_share_a_uid(self):
        red, blue = material("Red"), material("Blue")
        equal, different = obj("Equal", slots=[blue]), obj("Different", slots=[red])
        hidden = obj("Not evaluated", slots=[red], evaluated=False)
        for block, uid, shown in ((equal, equal.session_uid, red), (different, 0, blue)):
            copy = block.evaluated_get(None)
            copy.session_uid = uid
            copy.material_slots = [SimpleNamespace(material=Item("Evaluated material", original=shown, session_uid=0,
                                                                 is_evaluated=True))]
        self.assertEqual(worker_materials.evaluated_slots([equal.evaluated_get(None), different, hidden], object()),
                         {equal.session_uid: [red], different.session_uid: [blue]})


class MergeCallbackTests(unittest.TestCase):
    def test_refused_merge_removes_its_own_allocations_and_leaves_the_handlers(self):
        resident, independent = Item("Existing"), Item("Handler ID")
        imported, indirect, copy = Item("Appended"), Item("Indirect dependency"), Item("Placement copy")
        imported_in_callback = Item("Import callback ID")
        objects = [resident]
        handlers = SimpleNamespace(blend_import_pre=[], blend_import_post=[])

        @contextmanager
        def load(_path, **_options):
            yield SimpleNamespace(objects=["Part"], materials=[]), SimpleNamespace()

        def remove(blocks):
            for block in blocks:
                objects.remove(block)

        data = SimpleNamespace(objects=objects, libraries=SimpleNamespace(load=load), batch_remove=remove,
                               user_map=lambda subset: {block: set() for block in subset})

        def evaluate():
            objects.append(independent)
            objects.remove(imported)

        scene = Item("Scene")
        layer = SimpleNamespace(angelo_lifetime=97, update=evaluate)
        window = SimpleNamespace(scene=scene, view_layer=layer, session_uid=210, screen=object())
        bpy = SimpleNamespace(data=data, app=SimpleNamespace(handlers=handlers),
                              context=SimpleNamespace(window_manager=SimpleNamespace(windows=[window])))
        handlers.blend_import_post.append(lambda _context: objects.append(imported_in_callback))

        def append(part, _path, _scene, _name, _layout, _private, allocations):
            with allocations.importing():
                for callback in handlers.blend_import_pre:
                    callback(None)
                objects.extend((imported, indirect))
                for callback in handlers.blend_import_post:
                    callback(None)
            objects.append(allocations.own(copy))
            return {"part": part, "brought": {}, "view": worker_merge.clean_view(None), "objects": [imported],
                    "instances": [{imported: copy}], "mirrors": [{}], "by_name": {}, "groups": {}}

        with (patch.dict(sys.modules, {"bpy": bpy, "angelo_agent.scene_queries": SimpleNamespace(document_epoch=lambda: 8)}),
              patch.object(worker_material_check, "added_kinds", return_value=["objects"]),
              patch.object(worker_merge, "refuse_away"), patch.object(worker_merge, "_append", append),
              patch.object(worker_merge.placement_check, "needs_evaluation", return_value=True),
              patch.object(worker_merge.worker_merge_privacy, "verify"),
              patch.object(worker_merge.worker_merge_privacy.paths, "PrivateFolders"),
              patch.object(worker_merge.parallel_sessions, "parts_merged") as record):
            with self.assertRaises(RefusalError) as caught:
                worker_merge.merge(None, window, {"parts": [{"worker": 1}]}, {1: (None, "/tmp/part.blend")}, str)
        self.assertEqual(caught.exception.code, "STALE_DEPENDENCY")
        self.assertFalse(caught.exception.partial_changes_possible)
        self.assertEqual(objects, [resident, imported_in_callback, independent])
        self.assertEqual(len(handlers.blend_import_post), 1)
        self.assertEqual(handlers.blend_import_pre, [])
        record.assert_not_called()


if __name__ == "__main__":
    unittest.main()
