# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Settings edits bind objects in Pose Mode; every other kernel keeps Object Mode (``program_admission``).

A settings edit (``action_catalog.SETTINGS_EDIT_KINDS``) is replayed by the settings log under the memfile Undo of a
settings commit, which restores Pose Mode, so an animator's rig takes a plain setting without leaving Pose Mode. The
policy is one function of the program (``admitted_modes``), read at bind and at every recheck, so a binding is never
admitted at one and refused at the other. A program with any operation whose kernel requires Object Mode keeps
requiring it for every bound object. ``test_blender_settings_owners.py`` proves it in the built app.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_native_shared_data_mode_holders import Data, Obj, Scene  # noqa: E402

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core"
sys.path.insert(0, str(ADDON))
from angelo_agent import action_catalog, exact_fence, program_admission  # noqa: E402
from angelo_agent.program_jobs import ProgramError  # noqa: E402

SETTING = {"kind": "property_set", "target": "o3", "parameters": {"values": {"show_in_front": True}}}
KEYED = {"kind": "property_keyframe", "target": "o3", "parameters": {"values": {"hide_render": True}, "frame": 1}}
MOVE = {"kind": "transform", "target": "o3", "parameters": {"location": [0, 0, 1]}}


def program(*operations):
    return {"operations": list(operations), "read_set": [], "write_set": [{"handle": "o3", "revision": "r"}]}


def bind(obj, prog, scene=None, dependency=False):
    scene = scene or Scene(obj)
    modes = program_admission.admitted_modes(prog)
    with patch.object(program_admission, "_bpy", lambda: scene), \
         patch.object(program_admission, "assert_supported_custom_links", lambda _obj: None):
        program_admission.admit_input(obj, (10, 10, 10), dependency=dependency, handle="o3", modes=modes)
        program_admission.assert_still_admitted(obj, "o3", dependency, modes)


class PoseModeSettingsTests(unittest.TestCase):
    def tearDown(self):
        exact_fence.end()

    def test_settings_kernels_declare_no_object_mode_requirement(self):
        for operation in (SETTING, KEYED):
            self.assertFalse(action_catalog.resource_dependencies(operation)["requires_object_mode"], operation)
        self.assertTrue(action_catalog.resource_dependencies(MOVE)["requires_object_mode"])

    def test_a_rig_in_pose_mode_takes_a_setting_at_bind_and_recheck(self):
        rig = Obj("Rig", "POSE", Data("Armature"), kind="ARMATURE")
        for prog in (program(SETTING), program(KEYED), program(SETTING, KEYED)):
            bind(rig, prog)
            bind(rig, prog, dependency=True)

    def test_any_kernel_that_needs_object_mode_keeps_it_for_the_whole_program(self):
        rig = Obj("Rig", "POSE", Data("Armature"), kind="ARMATURE")
        for prog in (program(MOVE), program(SETTING, MOVE), program()):
            with self.assertRaises(ProgramError) as caught:
                bind(rig, prog)
            self.assertEqual(caught.exception.code, "UNSUPPORTED")
            self.assertIn("typed programs bind objects only in Object Mode", str(caught.exception))

    def test_other_modes_stay_refused_for_settings(self):
        for mode in ("EDIT", "SCULPT", "WEIGHT_PAINT", "VERTEX_PAINT"):
            obj = Obj("Busy", mode, Data("Mesh", editing=mode == "EDIT"))
            with self.assertRaises(ProgramError) as caught:
                bind(obj, program(SETTING))
            self.assertIn("only in Object or Pose Mode", str(caught.exception))
            self.assertEqual(caught.exception.details["held_by"], "Busy")

    def test_an_invalid_operation_keeps_object_mode(self):
        broken = {"kind": "property_set", "target": "o3", "parameters": {}}
        self.assertEqual(program_admission.admitted_modes(program(broken)), program_admission.OBJECT_MODE)


if __name__ == "__main__":
    unittest.main()
