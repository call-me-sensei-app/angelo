# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a card's identity holds cost as it draws, in a file of 10,000 objects (doc/angelo/ui_kit.rst, "Cards hold
user data by identity"; the feature performance bar).

Cards read their held blocks every draw (names they show, rects they keep clear of). A block is found by a name
lookup (its last-seen name, accepted when the session id matches): drawing never walks ``bpy.data``. Only a
rename walks it, once, stopping at the block; a deleted block is walked for once per document epoch (Undo, Redo
or a load changes it). The 2.2.0 review of fb7d84d6965 measured the Lights card at about 80 walks of 10,000
objects per frame; these counts keep it from coming back.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from package_isolation import stubbed_modules
from test_native_card_identity import Block, free

N = 10_000


class Counted:
    """A ``bpy.data`` collection stand-in that counts the blocks its walks visit and the name lookups."""

    def __init__(self, blocks):
        self.items, self.visited, self.lookups = list(blocks), 0, 0

    def __iter__(self):
        for block in list(self.items):
            self.visited += 1
            yield block

    def get(self, name, default=None):
        self.lookups += 1
        return next((block for block in self.items if block.name == name), default) if name else default

    def remove(self, block):
        self.items.remove(block)
        free(block)


def block(index):
    made = Block(name="Object.%05d" % index, type='MESH')
    made.session_uid = index + 1
    return made


class CostTests(unittest.TestCase):
    def setUp(self):
        import angelo_agent
        from angelo_agent import card_identity
        self.identity = card_identity
        self.objects = Counted(block(i) for i in range(N))
        bpy = SimpleNamespace(data=SimpleNamespace(objects=self.objects))
        self.epoch = ["e1"]
        queries = SimpleNamespace(document_epoch=lambda: self.epoch[0])
        self.enterContext(stubbed_modules({"bpy": bpy, "angelo_agent.scene_queries": queries}))
        self.enterContext(mock.patch.object(angelo_agent, "scene_queries", queries, create=True))
        self.enterContext(mock.patch.dict(card_identity._GONE, {"epoch": None, "gone": set()}))

    def draw(self, light, held):
        """What a Lights card and a Bake Maps card read per draw: the pick once per layout and its rect, and the
        held objects' resolve for the names, missing UVs and the node choice."""
        light.get()
        light.name
        for _ in range(3):
            held.resolve()

    def test_drawing_never_walks_or_looks_up(self):
        light = self.identity.Ref(self.objects.items[7000])
        held = self.identity.Held(self.objects.items[5000:5006])
        self.objects.items[7000].name = "Key light"   # A rename is the same block: still no lookup.
        for _ in range(60):   # A second of frames while the person orbits.
            self.draw(light, held)
        self.assertEqual((self.objects.visited, self.objects.lookups), (0, 0))
        self.assertEqual(light.name, "Key light")

    def test_a_block_undo_re_read_is_found_by_its_name_then_held_again(self):
        light = self.identity.Ref(self.objects.items[7000])
        old = self.objects.items[7000]
        again = block(7000)   # Memfile Undo re-reads it: a new Python object, the same session id and name.
        free(old)
        self.objects.items[7000] = again
        self.assertIs(light.get(), again)
        self.assertEqual((self.objects.visited, self.objects.lookups), (0, 1))
        for _ in range(60):
            light.get()
        self.assertEqual((self.objects.visited, self.objects.lookups), (0, 1))

    def test_a_block_re_read_under_another_name_walks_once_and_stops_at_it(self):
        light = self.identity.Ref(self.objects.items[7000])
        again = block(7000)
        again.name = "Key light"   # Renamed before an Undo re-read it.
        free(self.objects.items[7000])
        self.objects.items[7000] = again
        self.assertIs(light.get(), again)
        self.assertEqual(self.objects.visited, 7001)   # Stopped at it, not the whole file.

    def test_a_deleted_block_is_walked_for_once_per_document_epoch(self):
        gone = self.identity.Ref(self.objects.items[9999])
        self.objects.remove(self.objects.items[9999])
        for _ in range(60):
            self.assertIsNone(gone.get())
        self.assertEqual((self.objects.visited, self.objects.lookups), (N - 1, 1))   # One walk, one lookup.
        self.epoch[0] = "e2"   # Undo or Redo may bring it back: walked for again, once.
        gone.get()
        self.assertEqual(self.objects.visited, 2 * (N - 1))

    def test_without_an_epoch_nothing_is_cached(self):
        self.epoch[0] = None   # A stand-in with no document epoch: correct first, so walked each time.
        gone = self.identity.Ref(self.objects.items[0])
        self.objects.remove(self.objects.items[0])
        gone.get()
        gone.get()
        self.assertEqual(self.objects.visited, 2 * (N - 1))


if __name__ == "__main__":
    unittest.main()
