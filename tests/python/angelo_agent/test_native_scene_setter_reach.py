# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene settings exempt from the sequencer/compositor refusal reach no stored data past the Scene's own link.

A settings commit seals the Scene's projected storage; sequencer strips and compositor effects are not in it, so a
Scene write whose setter or update could change them is refused while the scene has such data
(``program_preimages._check_scene_coverage``). A write is exempt only when its RNA setter and update write the
Scene's own link and runtime state (``PROJECTION_LOCAL_SCENE_PATHS``). This scan reads each exempt property's
definition in ``rna_scene.cc``: its setter must be the plain DNA write (or a function calling only allowed helpers)
and its update may only sync windows, tag the depsgraph and add notifiers. It also proves it would catch a reaching
setter (the frame range's update invalidates strips). Source-level and dependency-free.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import program_preimages  # noqa: E402

RNA = ROOT / "source/blender/makesrna/intern/rna_scene.cc"
# Where each exempt path's property is defined: (RNA struct, identifier).
ANCHORS = {"camera": ("Scene", "camera"), "render.bake.cage_object": ("BakeSettings", "cage_object")}
# Calls that write no stored data: window/scene sync of the active camera, depsgraph tags, notifiers, casts.
ALLOWED = {"WM_windows_scene_data_sync", "DEG_id_tag_update", "DEG_id_tag_update_ex", "DEG_relations_tag_update",
           "WM_main_add_notifier", "static_cast", "id_cast", "first"}
CALL = re.compile(r"\b([A-Za-z_][\w:]*)\s*\(")
NOT_CALLS = {"if", "for", "while", "switch", "return", "sizeof"}


def definition(struct, identifier):
    text = RNA.read_text(encoding="utf-8")
    start = text.index('RNA_def_struct(brna, "%s"' % struct)
    begin = text.index('RNA_def_property(srna, "%s"' % identifier, start)
    end = text.index("RNA_def_property(", begin + 1)
    return text[begin:end]


def body(function):
    text = RNA.read_text(encoding="utf-8")
    match = re.search(r"\n(?:static )?[\w:<> *]+\b%s\(([^)]*)\)\s*\n\{" % re.escape(function), text)
    assert match, function
    depth, index = 1, match.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        index += 1
    return text[match.end():index - 1]


def functions(block):
    """(setter, update) names a property definition registers, None for the plain DNA write / no update."""
    update = re.search(r'RNA_def_property_update\(prop,[^,]+,\s*(?:"(\w+)"|nullptr)\)', block)
    pointer = re.search(r"RNA_def_property_(?:pointer|int|float|boolean|enum)_funcs\(prop,\s*([^)]*)\)", block)
    setter = None
    if pointer:
        names = [part.strip().strip('"') for part in pointer.group(1).split(",")]
        setter = names[1] if len(names) > 1 and names[1] != "nullptr" else None
    return setter, (update.group(1) if update else None)


def reaching_calls(function):
    if function is None:
        return set()
    return {name for name in CALL.findall(body(function)) if name not in NOT_CALLS} - ALLOWED


class SceneSetterReachTests(unittest.TestCase):
    def test_every_exempt_path_is_anchored(self):
        self.assertEqual(set(ANCHORS), set(program_preimages.PROJECTION_LOCAL_SCENE_PATHS))

    def test_exempt_setters_and_updates_write_only_the_link(self):
        for path, (struct, identifier) in ANCHORS.items():
            setter, update = functions(definition(struct, identifier))
            self.assertEqual(reaching_calls(setter) | reaching_calls(update), set(), path)

    def test_the_scan_sees_a_setter_that_reaches_the_sequencer(self):
        _setter, update = functions(definition("Scene", "frame_end"))
        self.assertEqual(update, "rna_Scene_frame_range_update")
        self.assertIn("seq::relations_invalidate_scene_strips", reaching_calls(update))
        self.assertNotIn("frame_end", program_preimages.PROJECTION_LOCAL_SCENE_PATHS)


if __name__ == "__main__":
    unittest.main()
