# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cards hold user data by identity (doc/angelo/ui_kit.rst, "Cards hold user data by identity").

Each card here holds a block chosen at its request, then the block is renamed and another block, in another scene,
takes the old name (the trap a name lookup falls into; each test asserts the trap is armed: ``data.get(old)`` IS
the impostor). The card must act on the renamed block, never the impostor, and refuse with the block's name once
it is deleted. Found by the maintainer's 2.2.0 audit (Bake Maps' Use Baked Material overwrote another scene's
object); the cards beyond Bake Maps are the same class, swept by the same rule.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from suite_isolation import next_session_uid  # Stub session ids: never reused (suite_isolation).

import ast
import sys
import unittest
import weakref
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import card_gallery
from package_isolation import stubbed_modules


class Blocks:
    """A ``bpy.data`` collection stand-in: by name (``get``, ``[]``, ``in``), iterating gives the blocks."""

    def __init__(self, *blocks):
        self.items = list(blocks)

    def __iter__(self):
        return iter(list(self.items))

    def get(self, name, default=None):
        return next((block for block in self.items if block.name == name), default)

    def __getitem__(self, name):
        found = self.get(name)
        if found is None:
            raise KeyError(name)
        return found

    def __contains__(self, name):
        return self.get(name) is not None

    def add(self, block):
        self.items.append(block)
        return block

    def remove(self, block):
        self.items.remove(block)
        free(block)


class Block(SimpleNamespace):
    """A data-block stand-in that, once freed, raises on every read as Blender's Python object of a freed ID does
    (BPY_id_release: "StructRNA of type Object has been removed")."""

    def __getattribute__(self, name):
        if object.__getattribute__(self, "__dict__").get("_freed") and name != "__dict__":
            raise ReferenceError("StructRNA of type Object has been removed")
        return object.__getattribute__(self, name)


def free(block):
    if isinstance(block, Block):
        block.__dict__["_freed"] = True


def block(name, kind='MESH', scene="Main", **extra):
    made = Block(name=name, type=kind, scene=scene, data=SimpleNamespace(uv_layers=["UVMap"], users=1),
                 material_slots=[SimpleNamespace(material=None)], **extra)
    made.session_uid = next_session_uid()
    return made


def swap_modules(test, mapping):
    """Install ``mapping`` in ``sys.modules`` for the rest of ``test`` without disturbing other imports."""
    test.enterContext(stubbed_modules(mapping))


def fake_bpy(objects, materials=(), worlds=()):
    data = SimpleNamespace(objects=Blocks(*objects), materials=Blocks(*materials), worlds=Blocks(*worlds),
                           scenes=Blocks())
    ops = SimpleNamespace(ed=SimpleNamespace(undo_push=mock.Mock()))
    return SimpleNamespace(data=data, ops=ops, path=SimpleNamespace(clean_name=lambda name: name),
                           context=SimpleNamespace(scene=None, window=None, selected_objects=[]))


class Trap(unittest.TestCase):
    """A stand-in ``bpy`` for the card's lazy imports (``card_identity`` among them), and the rename trap."""

    def use(self, bpy, *modules):
        self.enterContext(stubbed_modules({"bpy": bpy}))
        for module in modules:
            if hasattr(module, "bpy"):
                self.enterContext(mock.patch.object(module, "bpy", bpy))
        self.bpy = bpy

    def arm(self, held, new_name, collection="objects"):
        """Renames ``held`` and puts an impostor of its old name in another scene; returns the impostor."""
        blocks = getattr(self.bpy.data, collection)
        old, held.name = held.name, new_name
        impostor = blocks.add(block(old, held.type, scene="Other"))
        self.assertIs(blocks.get(old), impostor, "the trap is armed: a name lookup finds the impostor")
        return impostor


class HeldTests(Trap):
    def test_ref_follows_a_rename_and_is_none_once_deleted(self):
        from angelo_agent.card_identity import Held, Ref
        crate = block("Crate")
        self.use(fake_bpy([crate]))
        ref, held = Ref(crate), Held([crate])
        impostor = self.arm(crate, "Crate.renamed")
        self.assertIs(ref.get(), crate)
        self.assertEqual(ref.name, "Crate.renamed")
        self.assertEqual(held.resolve(), {"Crate": crate})
        self.assertEqual(held.names_now(["Crate"]), (["Crate.renamed"], []))
        self.bpy.data.objects.remove(crate)
        self.assertIsNone(ref.get())
        self.assertEqual(ref.name, "Crate.renamed")   # Its last name, never the impostor's.
        self.assertEqual(held.names_now(["Crate"])[1], ["Crate.renamed"])
        self.assertIsNot(held.get("Crate"), impostor)

    def test_two_blocks_of_one_name_get_their_own_keys(self):
        from angelo_agent.card_identity import Held
        local, linked = block("Rock"), block("Rock")
        self.use(fake_bpy([local, linked]))
        held = Held([local, linked])
        self.assertEqual(len(held.keys()), 2)
        self.assertEqual(sorted(map(id, held.resolve().values())), sorted((id(local), id(linked))))

    def test_object_ref_follows_rename_and_undo_without_returning_the_impostor(self):
        from angelo_agent import card_identity, live_target

        class NativeObject(Block):
            is_evaluated = False

        body = NativeObject(name="Hull", type="MESH", session_uid=85)
        bpy = fake_bpy([body])
        bpy.types = SimpleNamespace(Object=NativeObject)
        self.use(bpy)
        self.enterContext(mock.patch.dict(card_identity._GONE, {"epoch": None, "gone": set()}))
        epoch = self.enterContext(mock.patch.object(card_identity, "_epoch", return_value=1))
        held = live_target.object_ref(body)
        impostor = self.arm(body, "Pressure Hull")
        with mock.patch.object(Blocks, "__iter__", side_effect=AssertionError("draw scanned Main")):
            self.assertIs(held(), body)
        bpy.data.objects.remove(body)
        self.assertIsNone(held())

        restored = bpy.data.objects.add(NativeObject(name="Hull restored", type="MESH", session_uid=85))
        epoch.return_value = 2
        self.assertIs(held(), restored)
        self.assertIs(bpy.data.objects.get("Hull"), impostor)
        self.assertIs(live_target.object_ref(impostor)(), impostor)   # Non-Blender fixture passthrough.
        self.assertIsNone(live_target.object_ref(None)())

    def test_object_ref_proves_main_membership_and_rechecks_stage_moves_in_the_same_epoch(self):
        from angelo_agent import card_identity, live_target

        class NativeObject(Block):
            is_evaluated = False

        body = NativeObject(name="Hull", session_uid=851)
        evaluated = NativeObject(name="Hull", session_uid=body.session_uid, is_evaluated=True)
        temporary = NativeObject(name="Private hull", session_uid=852)
        bpy = fake_bpy([body])
        bpy.types = SimpleNamespace(Object=NativeObject)
        self.use(bpy)
        self.enterContext(mock.patch.dict(card_identity._GONE, {"epoch": None, "gone": set()}))
        self.enterContext(mock.patch.object(card_identity, "_epoch", return_value=1))
        self.assertIsNone(live_target.object_ref(evaluated)())
        self.assertIsNone(live_target.object_ref(temporary)())
        held = live_target.object_ref(body)
        many = card_identity.Held([body])
        bpy.data.objects.items.remove(body)   # The same RNA object survives a private stage detach.
        card_identity.stage_membership_changed()
        self.assertIsNone(held())
        self.assertIsNone(many.get(body.name))
        self.assertIsNone(card_identity.find("objects", body.session_uid, body.name))
        bpy.data.objects.add(body)
        card_identity.stage_membership_changed()
        self.assertIs(held(), body)
        self.assertIs(many.get(body.name), body)

    def test_transient_collections_do_not_share_cached_misses(self):
        from angelo_agent import card_identity

        key_light = block("Key", 'LIGHT')
        self.use(fake_bpy([key_light]))
        self.enterContext(mock.patch.dict(card_identity._GONE, {"epoch": None, "gone": set()}))
        self.enterContext(mock.patch.object(card_identity, "_epoch", return_value=1))
        # Force the same address for two wrappers with disjoint membership.
        self.enterContext(mock.patch.object(card_identity, "id", return_value=17, create=True))
        first = Blocks()
        dropped = weakref.ref(first)
        self.assertIsNone(card_identity.find(first, key_light.session_uid, "Old key"))
        del first
        self.assertIsNone(dropped())
        second = Blocks(key_light)
        self.assertIs(card_identity.find(second, key_light.session_uid, "Old key"), key_light)


class BakeMapsTests(Trap):
    def card(self, crate, material):
        stack = self.enterContext(ExitStack())
        module = card_gallery._blender(stack, "bake_maps_card")
        from angelo_agent import bake_maps_card_use, card_scene
        self.use(fake_bpy([crate], [material]), module, bake_maps_card_use)
        self.enterContext(mock.patch.object(card_scene, "scene_of", lambda card: SimpleNamespace(objects=[crate])))
        card = module.BakeMapsCard([crate], crate)
        card.phase, card.job = "done", "job-1"   # Its own finished job (bake_maps_card_use.pairs).
        card.record = {"id": "job-1", "status": "done", "receipt": {"materials": [material.name],
                                                                    "material_uids": [material.session_uid]}}
        return module, card

    def test_use_baked_material_follows_the_renamed_target_never_the_impostor(self):
        crate, baked = block("Crate"), block("Crate baked", 'MATERIAL')
        module, card = self.card(crate, baked)
        impostor = self.arm(crate, "Crate.renamed")
        self.bpy.data.materials.add(block("Crate baked", 'MATERIAL', scene="Other"))   # A material of its name too.
        card.act("use", None, SimpleNamespace(redraw=lambda: None))
        self.assertIs(crate.material_slots[0].material, baked)
        self.assertIsNone(impostor.material_slots[0].material)
        self.bpy.ops.ed.undo_push.assert_called_once()
        self.assertEqual(card.shown(card.objects), "Crate.renamed")   # Its name now, as the card draws it.

    def test_a_deleted_target_refuses_and_changes_nothing(self):
        crate, baked = block("Crate"), block("Crate baked", 'MATERIAL')
        module, card = self.card(crate, baked)
        impostor = self.arm(crate, "Crate.renamed")
        card.held.resolve()   # Drawn once under its new name.
        self.bpy.data.objects.remove(crate)
        card.act("use", None, SimpleNamespace(redraw=lambda: None))
        self.assertIsNone(impostor.material_slots[0].material)
        self.assertIn("Crate.renamed", card.error)
        self.bpy.ops.ed.undo_push.assert_not_called()

    def test_a_deleted_material_refuses_and_changes_nothing(self):
        crate, baked = block("Crate"), block("Crate baked", 'MATERIAL')
        module, card = self.card(crate, baked)
        self.bpy.data.materials.remove(baked)
        self.bpy.data.materials.add(block("Crate baked", 'MATERIAL'))   # Another of its name: never used.
        card.act("use", None, SimpleNamespace(redraw=lambda: None))
        self.assertIsNone(crate.material_slots[0].material)
        self.assertIn("Crate baked", card.error)

    def test_bake_refuses_a_deleted_object_and_never_bakes_the_impostor(self):
        crate, baked = block("Crate"), block("Crate baked", 'MATERIAL')
        module, card = self.card(crate, baked)
        card.phase = "compose"
        self.arm(crate, "Crate.renamed")
        self.bpy.data.objects.remove(crate)
        with mock.patch.object(module.target_options, "fields") as fields:
            card._bake(SimpleNamespace(window=lambda: None), None)
        fields.assert_not_called()
        self.assertIn("Crate", card.error)
        self.assertEqual(card.phase, "compose")


class MotionTests(Trap):
    def card(self, rig, where_kind, where):
        stack = self.enterContext(ExitStack())
        module = card_gallery._blender(stack, "motion_card")
        from angelo_agent import motion_card_actions, motion_install
        card_gallery._patch(stack, module, "threading", SimpleNamespace(Thread=lambda *a, **k: SimpleNamespace(
            start=lambda: None)))
        card_gallery._patch(stack, motion_install, "root", lambda: None)
        import importlib
        from angelo_agent import scene_queries
        importlib.import_module("angelo_agent.scene_queries")   # In sys.modules now, before it is stood in.
        handle = lambda obj: "handle:" + obj.name   # noqa: E731
        # The package's attribute and sys.modules' entry may be two loads (card_identity's epoch read imports it):
        # the code reads ``from .scene_queries import object_handle`` through sys.modules, so both are stood in.
        for queries in {id(m): m for m in (scene_queries, sys.modules.get("angelo_agent.scene_queries")) if m}.values():
            card_gallery._patch(stack, queries, "object_handle", handle)
        self.use(fake_bpy([rig] + ([where] if where is not None else [])), module, motion_card_actions)
        return module, motion_card_actions, module.MotionCard(rig, (where_kind, where))

    def test_generate_follows_the_renamed_rig_and_refuses_a_deleted_one(self):
        rig = block("Hero", 'ARMATURE')
        _module, actions, card = self.card(rig, "free", None)
        impostor = self.arm(rig, "Hero.renamed")
        self.assertIs(card.rig_object(), rig)
        self.assertEqual(card.rig, "Hero.renamed")
        self.bpy.data.objects.remove(rig)
        with mock.patch.object(actions, "_submit") as submit:
            actions._generate(card, SimpleNamespace())
        submit.assert_not_called()
        self.assertIn("Hero.renamed", card.error)
        self.assertIsNot(card.rig_object(), impostor)

    def test_a_deleted_destination_refuses_never_a_free_motion_or_the_impostor(self):
        rig, goal = block("Hero", 'ARMATURE'), block("Goal", 'EMPTY')
        _module, actions, card = self.card(rig, "reach", goal)
        self.arm(goal, "Goal.renamed")
        with mock.patch.object(actions, "_submit") as submit:
            actions._generate(card, SimpleNamespace())
        arguments = submit.call_args.args[2]
        self.assertEqual((arguments["target"], arguments["reach"][0]["to"]), ("handle:Hero", "handle:Goal.renamed"))
        self.bpy.data.objects.remove(goal)
        with mock.patch.object(actions, "_submit") as submit:
            actions._generate(card, SimpleNamespace())
        submit.assert_not_called()
        self.assertIn("Goal.renamed", card.error)


class ScatterTests(Trap):
    def test_scatter_names_the_held_objects_now_and_refuses_a_deleted_one(self):
        import json
        from angelo_agent import scatter_card, scatter_spec
        surface, rock = block("Terrain"), block("Rock")
        self.use(fake_bpy([surface, rock]))
        layers = SimpleNamespace(selection_layers=lambda names, density: [{"objects": list(names)}])
        self.enterContext(stubbed_modules({"angelo_agent.scatter_ui": layers}))
        self.enterContext(mock.patch.object(sys.modules["angelo_agent"], "scatter_ui", layers, create=True))
        card = scatter_card.ScatterCard(surface, [surface, rock])
        self.arm(rock, "Rock.renamed")
        layers = json.loads(card.request()["layers"])
        self.assertIn("Rock.renamed", json.dumps(layers))
        self.assertNotIn('"Rock"', json.dumps(layers))
        self.bpy.data.objects.remove(rock)
        with self.assertRaises(scatter_spec.ScatterError) as raised:
            card.request()
        self.assertIn("Rock.renamed", str(raised.exception))
        self.arm(surface, "Terrain.renamed")
        self.assertEqual(card.surface, "Terrain.renamed")


class DetailTests(Trap):
    def test_add_refuses_a_deleted_mesh_and_cable_object(self):
        from angelo_agent import detail_card
        hull, pole, post = block("Hull"), block("Pole", 'EMPTY'), block("Post", 'EMPTY')
        self.use(fake_bpy([hull, pole, post]))
        card = detail_card.DetailCard("panels", hull, [pole, post])
        self.arm(hull, "Hull.renamed")
        self.assertIs(card.mesh_object(), hull)
        self.assertEqual(card.mesh, "Hull.renamed")
        self.assertIsNone(card.gone("panels"))
        self.bpy.data.objects.remove(hull)
        self.assertEqual(card.gone("panels"), "Hull.renamed")
        card._apply("panels", SimpleNamespace(window=lambda: None))
        self.assertIn("Hull.renamed", card.error)
        self.arm(pole, "Pole.renamed")
        self.assertEqual(card.anchors, ["Pole.renamed", "Post"])   # The cable gets their names now.
        self.bpy.data.objects.remove(pole)
        self.assertEqual(card.gone("cables"), "Pole.renamed")


class LightTests(Trap):
    def test_the_pick_follows_a_rename_and_is_dropped_once_deleted(self):
        from angelo_agent import light_card
        from angelo_agent.card_identity import GONE
        from angelo_agent.ui_text import iface_
        key = block("Key", 'LIGHT')
        bpy = fake_bpy([key])
        self.use(bpy)
        scene = SimpleNamespace(objects=bpy.data.objects, world=None, name="Main")
        self.enterContext(mock.patch.object(light_card.LightCard, "_scene", lambda card: scene))
        card = light_card.LightCard(None, [])   # Its rows read from the scene, as in the app.
        self.enterContext(mock.patch.object(light_card.LightCard, "_rows", lambda card: [{"name": "Key"}]))
        card.picked = "Key"   # The row the person clicked, read once now.
        self.arm(key, "Key.renamed")
        self.assertEqual(card.picked, "Key.renamed")
        self.bpy.data.objects.remove(key)
        runs, host = [], SimpleNamespace(redraw=lambda: None, closed=None)
        host.close = lambda how="done": setattr(host, "closed", how)
        with mock.patch.object(card, "_run", lambda *args, **kwargs: runs.append((args, kwargs))):
            card.act("place", None, host)
            card.act("place", None, host)   # Second queued click before redraw stays refused too.
        self.assertIsNone(card.picked)   # Never the impostor that took "Key".
        self.assertEqual((runs, host.closed, card.error), ([], None, iface_(GONE, name="Key.renamed")))
        # Clicking a cached list row whose light was deleted (or replaced by a mesh) sets GONE, never a zombie pick.
        bpy.data.objects.add(block("Vanished", 'MESH'))
        card.picked = "Vanished"
        self.assertIsNone(card.picked)
        self.assertEqual(card.error, iface_(GONE, name="Vanished"))


class FaceTests(Trap):
    def test_parts_are_the_held_objects_never_one_that_took_a_name(self):
        stack = self.enterContext(ExitStack())
        card_gallery._face(stack)   # Loads the card module on its stand-ins.
        from angelo_agent import face_rig_card
        face, brow = block("Face"), block("Brow")
        self.use(fake_bpy([face, brow]), face_rig_card)
        card = face_rig_card.FaceCard(face, [brow])
        impostor = self.arm(brow, "Brow.renamed")
        self.assertEqual(card.part_objects(), [brow])
        self.bpy.data.objects.remove(brow)
        self.assertEqual(card.part_objects(), [])
        self.assertNotIn(impostor, card.part_objects())
        self.arm(face, "Face.renamed")
        self.assertIs(card._face(), face)
        self.assertEqual(card.head, "Face.renamed")


def ids_as_session_uids(source):
    """Lines where ``source`` gives a ``session_uid`` from ``id(...)``: assigned (``x.session_uid = id(x)``) or passed
    (``SimpleNamespace(session_uid=id(self))``)."""
    def from_id(value):
        return isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "id"
    hits = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [t.attr if isinstance(t, ast.Attribute) else getattr(t, "id", None) for t in targets]
            if "session_uid" in names and from_id(node.value):
                hits.append(node.lineno)
        elif isinstance(node, ast.keyword) and node.arg == "session_uid" and from_id(node.value):
            hits.append(node.value.lineno)
    return hits


class StubSessionIdTests(unittest.TestCase):
    """2.2.0 F5final17d: stubs that took ``id()`` as ``session_uid`` collided once an object was freed and its id
    reused; ``card_identity`` remembered the earlier test's deleted block under it, and a later test in the same
    process (test_native_card_scene_bound's BakeRestoreTests, after other modules) found its own block "gone"."""

    def test_no_test_file_gives_a_stub_its_id_as_its_session_id(self):
        root = Path(__file__).resolve().parent
        texts = {path: path.read_text(encoding="utf-8") for path in sorted(root.rglob("*.py"))}
        found = {path.relative_to(root).as_posix(): lines for path, text in texts.items()
                 if "session_uid" in text and (lines := ids_as_session_uids(text))}
        self.assertEqual(found, {}, "use suite_isolation.next_session_uid(): id() is reused once an object is freed")

    def test_the_scan_finds_both_forms(self):   # The negative control: the guard above can fail.
        source = "a.session_uid = id(a)\nb = Namespace(session_uid=id(b))\nc.session_uid = next_session_uid()\n"
        self.assertEqual(ids_as_session_uids(source), [1, 2])

    def test_session_ids_are_never_reused_even_after_the_stub_is_freed(self):
        seen = {block("A").session_uid for _ in range(1000)}   # Each freed at once: id() would repeat here.
        self.assertEqual(len(seen), 1000)

    def test_every_test_starts_with_no_deleted_block_remembered(self):
        from angelo_agent import card_identity
        card_identity._GONE.update(epoch="left by an earlier test", gone={("materials", 7)})
        seen = []

        class Probe(unittest.TestCase):
            def test_probe(self):
                seen.append((card_identity._GONE["epoch"], set(card_identity._GONE["gone"])))

        Probe("test_probe").run(unittest.TestResult())
        self.assertEqual(seen, [(None, set())])


if __name__ == "__main__":
    unittest.main()
