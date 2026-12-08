# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A setting read as a computed value beside an AUTO mode is not an effect of a commit (``program_transfers``).

Blender pairs some settings with an enum ``<name>_mode`` whose AUTO item makes the setting's getter compute what it
reports (``render.threads`` reports the core count while ``threads_mode`` is AUTO). The preview's effect list shows
every scene setting whose read changed, so switching such a mode to FIXED used to list the setting too, though its
stored value never moved. One rule (``computed_by_mode``) drops an unwritten path whose mode is AUTO on either side,
for any pair; a path the program wrote, and a pair whose modes are both fixed, still show. ``test_blender_property_set``
proves it with the real ``render.threads`` in the built app. Without Blender.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as Holder
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import program_transfers, rna_rules  # noqa: E402


def walk(owner, path):
    holder = owner
    for name in path.split(".")[:-1]:
        holder = getattr(holder, name)
    leaf = path.rpartition(".")[2]
    if not hasattr(holder, leaf):
        raise AttributeError(path)
    return holder, Holder(identifier=leaf, type="ENUM" if leaf.endswith("_mode") else "INT")


def read(owner, path):
    holder, prop = walk(owner, path)
    return getattr(holder, prop.identifier)


class Backend:
    def __init__(self, scene):
        self.scene = scene  # The live side, so the whole scene settings list is read.

    def _live_value(self, owner, path):
        return read(owner, path)

    def _staged_value(self, _stage, owner, path):
        return read(owner, path)


def scene(threads, threads_mode, tiles, tiles_mode):
    return Holder(render=Holder(threads=threads, threads_mode=threads_mode),
                  cycles=Holder(tile_size=tiles, tile_size_mode=tiles_mode))


CANDIDATES = (  # The scene settings list the live scene reads.
    "render.threads", "render.threads_mode", "cycles.tile_size", "cycles.tile_size_mode")


class ComputedReadTests(unittest.TestCase):
    def test_leaving_auto_shows_the_mode_not_the_computed_value(self):
        live, staged = scene(16, "AUTO", 64, "AUTO"), scene(7, "FIXED", 64, "AUTO")
        effects = self._unwritten(live, staged, ("render.threads_mode",))
        self.assertEqual(set(effects), {"render.threads_mode"})

    def test_any_pair_follows_the_same_rule(self):
        live, staged = scene(7, "FIXED", 256, "AUTO"), scene(7, "FIXED", 32, "FIXED")
        effects = self._unwritten(live, staged, ("cycles.tile_size_mode",))
        self.assertEqual(set(effects), {"cycles.tile_size_mode"})

    def test_a_written_path_always_shows(self):
        live, staged = scene(16, "AUTO", 64, "AUTO"), scene(4, "FIXED", 64, "AUTO")
        effects = self._unwritten(live, staged, ("render.threads_mode", "render.threads"))
        self.assertEqual(set(effects), {"render.threads_mode", "render.threads"})

    def test_a_change_between_fixed_modes_still_shows(self):
        live, staged = scene(7, "FIXED", 64, "FIXED"), scene(3, "FIXED", 128, "FIXED")
        effects = self._unwritten(live, staged, ("render.threads_mode",))
        self.assertEqual(set(effects), {"render.threads_mode", "render.threads", "cycles.tile_size"})

    def test_a_setting_without_a_mode_is_never_computed(self):
        holder = Holder(render=Holder(fps=24))
        with patch.object(rna_rules, "resolve", lambda owner, path, allocate=True: walk(owner, path)):
            self.assertFalse(program_transfers.computed_by_mode(holder, "render.fps"))

    def _unwritten(self, live, staged, written):
        """The rule as the live scene meets it: every candidate is read; ``written`` paths are the program's."""
        backend = Backend(live)
        with patch.object(program_transfers, "touched_paths", lambda _resources: written), \
             patch.object(rna_rules, "resolve", lambda owner, path, allocate=True: walk(owner, path)), \
             patch.dict(sys.modules, {"angelo_agent.scene_settings": Holder(
                 SCENE_PATHS=CANDIDATES, generic_values=lambda _scene: ())}), \
             patch.object(program_transfers, "data_family", lambda _path: None):
            return program_transfers.settings_delta(backend, None, live, staged, None)


if __name__ == "__main__":
    unittest.main()
