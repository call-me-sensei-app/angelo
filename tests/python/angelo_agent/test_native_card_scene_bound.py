# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cards act in their own scene and view layer, never the context's (doc/angelo/ui_kit.rst, "Which window a card
shows in" and "Cards hold user data by identity").

Each case puts the card's window (or a timer's context) on another scene B while the card belongs to scene A:
selection is read and written in A's view layer, named in every call (a ``select_set`` without ``view_layer`` here
raises, as Blender does for an object outside the context's layer); overrides are nested (window outside, scene and
view layer inside: the flat form raises the context guard's TypeError); a late callback never writes into B. Found
by the maintainer's 2.2.0 audits of 6434e7ca097 (face rig Stop and Key after a switch, Bake Maps' Unwrap timer,
Scatter's Library download, Use Baked Material); the other cards follow the same rule.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from suite_isolation import next_session_uid  # Stub session ids: never reused (suite_isolation).

import sys
import unittest
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest import mock

import card_gallery
from test_native_card_identity import Blocks, Trap, block, fake_bpy


class Obj(SimpleNamespace):
    """An object whose selection lives per view layer; without ``view_layer`` it is the context's (B here)."""

    def select_set(self, state, view_layer=None):
        if view_layer is None:
            raise RuntimeError("Object '%s' can't be selected because it is not in View Layer 'B'" % self.name)
        view_layer.selected[self.name] = state

    def select_get(self, view_layer=None):
        if view_layer is None:
            raise RuntimeError("not in the context's view layer")
        return view_layer.selected.get(self.name, False)


def obj(name, type='MESH', **extra):
    made = Obj(name=name, type=type, mode='OBJECT', data=SimpleNamespace(uv_layers=["UVMap"], users=1),
               material_slots=[SimpleNamespace(material=None, link='DATA')], **extra)
    made.session_uid = next_session_uid()
    return made


def layer(name, *objects):
    found = SimpleNamespace(name=name, selected={}, objects=SimpleNamespace(active=None))
    found.objects = Members(objects)
    return found


class Members(list):
    active = None

    @property
    def selected(self):
        return [o for o in self if False]


class Overrides:
    """``bpy.context.temp_override`` as Blender's guard sees it: a window given beside a scene or view layer of
    another scene is refused (bpy_rna_context.cc), so only the nested form gets through."""

    def __init__(self):
        self.calls = []

    @contextmanager
    def __call__(self, **kwargs):
        if "window" in kwargs and ({"scene", "view_layer"} & set(kwargs)):
            raise TypeError("Context override: window's scene differs from the given scene")
        self.calls.append(sorted(kwargs))
        yield


class FaceRunTests(Trap):
    def test_stop_and_key_after_a_switch_selects_in_the_faces_layer_inside_nested_overrides(self):
        stack = self.enterContext(ExitStack())
        card_gallery._face(stack)
        from angelo_agent import card_scene, face_rig_card, face_rig_card_run, live_windows
        face, part = obj("Face"), obj("Brow")
        layer_a, layer_b = layer("A", face, part), layer("B")
        scene_a = SimpleNamespace(name="A", view_layers=[layer_a])
        window = SimpleNamespace(scene=SimpleNamespace(name="B"), view_layer=layer_b)   # Switched to B.
        bpy = fake_bpy([face, part])
        bpy.context.temp_override = Overrides()
        record = mock.Mock(return_value={"FINISHED"})
        bpy.ops.angelo = SimpleNamespace(face_live_record=record)
        self.use(bpy, face_rig_card, face_rig_card_run)
        self.enterContext(mock.patch.object(card_scene, "scene_of", lambda card: scene_a))
        self.enterContext(mock.patch.object(live_windows, "areas", lambda window: []))
        card = face_rig_card.FaceCard(face, [part])
        reason = card._run(face, "record_stop", SimpleNamespace(window=lambda: window))
        self.assertEqual(reason, "")
        record.assert_called_once_with("EXEC_DEFAULT", action="STOP")
        self.assertEqual(layer_a.selected, {"Face": True, "Brow": True})   # A's layer; B's untouched.
        self.assertEqual(layer_b.selected, {})
        self.assertIs(layer_a.objects.active, face)
        self.assertEqual(bpy.context.temp_override.calls[0], ["window"])
        self.assertIn("view_layer", bpy.context.temp_override.calls[1])

    def test_the_large_button_answers_only_its_own_refusal(self):
        stack = self.enterContext(ExitStack())
        card = card_gallery._face(stack)
        card.large, card.large_error, card.error = "find", "too many vertices", "This card was opened for “A”"
        self.assertNotEqual(card.error, card.large_error)   # Drawn without Run Anyway (face_rig_card._draw).


class UnwrapWatchTests(Trap):
    def test_the_timer_puts_the_selection_back_in_its_layer_and_never_raises(self):
        stack = self.enterContext(ExitStack())
        module = card_gallery._blender(stack, "bake_maps_card_unwrap")
        crate, other = obj("Crate"), obj("Other")
        layer_a = layer("A", crate, other)
        card = SimpleNamespace(_version=0, unwrap_layer=lambda: layer_a,
                               unwrap_selection=([other.session_uid], other.session_uid))
        host = SimpleNamespace(redraw=lambda: None)
        self.assertIsNone(module._watch(card, host))
        self.assertEqual(layer_a.selected, {"Crate": False, "Other": True})
        self.assertIs(layer_a.objects.active, other)
        broken = obj("Gone")
        broken.select_set = mock.Mock(side_effect=RuntimeError("freed"))
        card.unwrap_layer, card.unwrap_selection = (lambda: layer("A", broken)), ([1], None)
        self.assertIsNone(module._watch(card, host))   # A timer that raises would be dropped by Blender: never.


class ScatterAddTests(Trap):
    def card(self):
        from angelo_agent import library_host, scatter_card
        surface = block("Terrain")
        self.use(fake_bpy([surface]))
        library = SimpleNamespace(get=lambda item_id: {"title": "Rock", "id": item_id}, fetches=[])
        library.fetch = lambda item, done: library.fetches.append(done)
        self.enterContext(mock.patch.object(library_host, "library", lambda: library))
        importer = self.enterContext(mock.patch.object(scatter_card, "import_for_layer", return_value=[]))
        card = scatter_card.ScatterCard(surface, [])
        card.found = ("Stones", [])
        card._add("qa:1", SimpleNamespace(window=lambda: None, redraw=lambda: None))
        return card, library.fetches[0], importer

    def test_a_download_ending_after_close_links_nothing(self):
        card, done, importer = self.card()
        card.closed("closed")
        done({}, None)
        importer.assert_not_called()

    def test_a_download_ending_after_a_scene_switch_links_nothing_there(self):
        from angelo_agent import card_scene
        card, done, importer = self.card()
        with mock.patch.object(card_scene, "refused", return_value=True) as refused:
            done({}, None)
        refused.assert_called_once()
        importer.assert_not_called()
        with mock.patch.object(card_scene, "refused", return_value=False):   # Control: its own scene imports.
            done({}, None)
        importer.assert_called_once()

    def test_the_system_actions_write_only_the_cards_scene(self):
        from angelo_agent import scatter_card
        for action in ("scatter", "add", "use_selection", "strength", "direction", "speed", "sway", "realize",
                       "restore", "rebuild"):
            self.assertIn(action, scatter_card.ScatterCard.scene_actions)


class UseBakedMaterialTests(Trap):
    def card(self, target, material, record=None):
        stack = self.enterContext(ExitStack())
        module = card_gallery._blender(stack, "bake_maps_card")
        from angelo_agent import bake_maps_card_use, card_scene
        self.use(fake_bpy([target], [material]), module, bake_maps_card_use)
        self.scene = SimpleNamespace(objects=[target])
        self.enterContext(mock.patch.object(card_scene, "scene_of", lambda card: self.scene))
        card = module.BakeMapsCard([target], target)
        card.phase, card.job = "done", "job-1"
        card.record = record or {"id": "job-1", "status": "done", "receipt": {
            "materials": [material.name], "material_uids": [material.session_uid]}}
        return card

    def test_use_is_a_scene_action(self):
        stack = self.enterContext(ExitStack())
        module = card_gallery._blender(stack, "bake_maps_card")
        self.assertIn("use", module.BakeMapsCard.scene_actions)

    def test_a_target_no_longer_in_the_cards_scene_refuses_everything(self):
        crate, baked = obj("Crate"), obj("Crate baked", type='MATERIAL')
        card = self.card(crate, baked)
        self.scene.objects = []   # Unlinked from the card's scene (it lives on in another).
        card._use_material()
        self.assertIsNone(crate.material_slots[0].material)
        self.assertIn("Crate", card.error)
        self.bpy.ops.ed.undo_push.assert_not_called()

    def test_a_stale_or_unfinished_result_changes_nothing(self):
        crate, baked = obj("Crate"), obj("Crate baked", type='MATERIAL')
        for record in ({"id": "another job", "status": "done", "receipt": {}},
                       {"id": "job-1", "status": "running", "receipt": {}}):
            card = self.card(crate, baked, record)
            card.record["receipt"] = {"materials": [baked.name], "material_uids": [baked.session_uid]}
            card._use_material()
            self.assertIsNone(crate.material_slots[0].material)

    def test_a_shared_mesh_gets_the_material_on_this_objects_own_slots(self):
        crate, baked = obj("Crate"), obj("Crate baked", type='MATERIAL')
        crate.data.users = 2   # A linked duplicate shares the mesh, maybe in another scene.
        card = self.card(crate, baked)
        card._use_material()
        self.assertEqual((crate.material_slots[0].link, crate.material_slots[0].material), ('OBJECT', baked))
        crate.material_slots[0].link, crate.data.users = 'DATA', 1   # Control: its own mesh keeps its link.
        crate.material_slots[0].material = None
        card._use_material()
        self.assertEqual((crate.material_slots[0].link, crate.material_slots[0].material), ('DATA', baked))


class LiveErrorStopTests(Trap):
    def test_an_error_stop_keys_the_recording_into_the_scene_it_started_in(self):
        stack = self.enterContext(ExitStack())
        card_gallery._face(stack)
        from angelo_agent import face_rig_live as live
        scene_a, scene_b = SimpleNamespace(name="A"), SimpleNamespace(name="B")
        self.use(SimpleNamespace(context=SimpleNamespace(scene=scene_b)), live)
        receiver = SimpleNamespace(status=lambda: {"recording": True})
        self.enterContext(mock.patch.dict(live._state, {"receiver": receiver}))
        self.enterContext(mock.patch.object(live, "recording_scene", lambda: scene_a))
        keyed = self.enterContext(mock.patch.object(live, "record_stop", return_value=(1, 1)))
        self.enterContext(mock.patch.object(live, "stop"))
        self.enterContext(mock.patch.object(live, "_apply_frame", side_effect=RuntimeError("read-only")))
        live._apply.__wrapped__()
        keyed.assert_called_once_with(scene_a)   # Never the context's scene B.

    def test_the_recordings_scene_is_held_by_identity(self):
        stack = self.enterContext(ExitStack())
        card_gallery._face(stack)
        from angelo_agent import face_rig_live as live
        scene_a, scene_b = block("A", 'SCENE'), block("B", 'SCENE')
        face = block("Face", users_scene=(scene_a,))
        bpy = fake_bpy([face])
        bpy.data.scenes = Blocks(scene_a, scene_b)
        self.use(bpy, live)
        with mock.patch.dict(live._state, {"targets": (face.session_uid,), "scene_uid": scene_b.session_uid}):
            self.assertIs(live.recording_scene(), scene_b)   # Record started there.
            live._state["scene_uid"] = None
            self.assertIs(live.recording_scene(), scene_a)   # Else the faces' own one scene.
            face.users_scene = (scene_a, scene_b)
            self.assertIsNone(live.recording_scene())   # Not one scene: refused, never a guess.
            removed = scene_b.session_uid   # Read before it is freed (a freed block raises, as in Blender).
            bpy.data.scenes.remove(scene_b)
            live._state["scene_uid"] = removed
            self.assertIsNone(live.recording_scene())   # Gone.


class MotionPoseKeysTests(Trap):
    def test_pose_keys_read_the_cards_scene(self):
        stack = self.enterContext(ExitStack())
        card = card_gallery._motion(stack)
        from angelo_agent import card_scene, motion_between_card, motion_card
        scene_a = SimpleNamespace(render=SimpleNamespace(fps=24, fps_base=1.0), frame_current=10)
        scene_b = SimpleNamespace(render=SimpleNamespace(fps=24, fps_base=1.0), frame_current=500)
        self.use(SimpleNamespace(context=SimpleNamespace(scene=scene_b)), motion_card)
        self.enterContext(mock.patch.object(card_scene, "scene_of", lambda card: scene_a))
        self.enterContext(mock.patch.object(motion_between_card, "key_frames", lambda rig: [12, 520]))
        inside, first, _last, _kept = card.pose_keys(object())
        self.assertEqual((first, inside), (10, [12]))


class BakeRestoreTests(Trap):
    """A restore record names the same local material live or proves it through the saved scene's reference."""

    class ID(SimpleNamespace):
        class IDPropertyGroup(dict):
            pass

        def __contains__(self, key):
            return key in self.properties

        def get(self, key):
            return self.properties.get(key)

        def __setitem__(self, key, value):
            self.properties[key] = self.IDPropertyGroup(value) if isinstance(value, dict) else value

        def __delitem__(self, key):
            del self.properties[key]

    class Material(ID):
        pass

    def material(self, name, *nodes):
        return self.Material(name=name, type='MATERIAL', library=None, session_uid=next_session_uid(),
                             properties={}, node_tree=SimpleNamespace(nodes=tuple(nodes)))

    def reopened_material(self, material):
        again = self.material(material.name, *material.node_tree.nodes)
        for key, value in material.properties.items():
            again[key] = value
        return again

    def held(self, *materials):
        self.use(fake_bpy([], list(materials)))
        self.bpy.types = SimpleNamespace(Material=self.Material)
        from angelo_agent import bake_maps_held
        return bake_maps_held

    def scene(self):
        return self.ID(session_uid=next_session_uid(), properties={})

    def reopened_scene(self, held, saved, record, material):
        scene = self.scene()
        scene[held.REFERENCES] = {record["ref"]: material}
        scene[held.OWNERSHIP] = saved.get(held.OWNERSHIP)
        return scene

    def test_in_its_process_a_renamed_material_is_followed_never_one_that_took_its_name(self):
        paint = self.material("Paint", "Angelo bake emit")
        held = self.held(paint)
        record = held.hold(paint)
        impostor = self.arm(paint, "Paint.renamed", "materials")
        self.assertIs(held.resolve("materials", record), paint)
        self.assertIsNot(held.resolve("materials", record), impostor)

    def test_a_file_reopened_in_the_same_process_uses_the_saved_reference(self):
        paint = self.material("Paint", "Angelo bake emit")
        held = self.held(paint)
        saved = self.scene()
        record = held.hold(paint, saved)
        paint.name = "Renamed paint"
        again = self.reopened_material(paint)
        linked = self.material(record["name"], "Angelo bake emit")
        linked.library = SimpleNamespace(name="Designs.blend")
        self.bpy.data.materials.items[:] = [linked, again]
        scene = self.reopened_scene(held, saved, record, again)
        self.assertIs(self.bpy.data.materials.get(record["name"]), linked)
        self.assertIsNone(held.resolve("materials", record, scene))
        found = held.resolve("materials", record, scene, recover=True)
        self.assertIs(found, again)
        held.release(found, record, scene)
        self.assertNotIn(held.REFERENCES, scene)
        self.assertNotIn(held.OWNERSHIP, scene)
        self.assertFalse(again.properties)

    def test_another_process_never_trusts_a_stored_session_id(self):
        paint = self.material("Paint", "Angelo bake emit")
        held = self.held(paint)
        saved = self.scene()
        record = dict(held.hold(paint, saved), process="an earlier Angelo")
        unrelated = self.material("Other")
        unrelated.session_uid = record["uid"]
        again = self.reopened_material(paint)
        self.bpy.data.materials.items[:] = [unrelated, again]
        scene = self.reopened_scene(held, saved, record, again)
        self.assertIs(held.resolve("materials", record, scene, recover=True), again)

    def test_a_local_namesake_holding_copied_bake_nodes_has_no_recovery_authority(self):
        paint = self.material("Paint", "Albedo", "Angelo Bake Target", "Angelo Bake Emission")
        held = self.held(paint)
        saved = self.scene()
        record = held.hold(paint, saved)
        namesake = self.material("Paint", *paint.node_tree.nodes)
        self.bpy.data.materials.items[:] = [namesake]
        for reference in (None, namesake):
            with self.subTest(remapped=reference is namesake):
                scene = self.reopened_scene(held, saved, record, reference)
                self.assertIsNone(held.resolve("materials", record, scene, recover=True))
                self.assertIs(scene.get(held.REFERENCES)[record["ref"]], reference)
        self.assertFalse(namesake.properties)


if __name__ == "__main__":
    unittest.main()
