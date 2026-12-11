# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A capability lookup answers an unknown name with where it does live (``capability_where``, ``see``).

Evidence (2.2.0, 14 live sessions over four lanes): the model asked ACTIONS for ``modifier_add:DISPLACE`` (a check's
``kind:VARIANT`` form), FEATURES for ``BAKE_MAPS`` and ``angelo_job_start``, and TOOLS and FEATURES for Pose Body under
seven guessed names (``angelo_rig_body_pose``, ``PoseBody``, ``Pose-Body`` ...), got a bare ``unknown_names``, and gave
up or asked the person. The checks below use those names and, as held-out cases the fix was never shaped on, other
features' operators, other spellings and other families' names.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import capability_where as W, plan_schema  # noqa: E402
from angelo_agent.team_library_spec import TEAM_NAMES  # noqa: E402
from angelo_agent.tool_specs import TOOL_MAP  # noqa: E402


def see(family, names, hidden=frozenset(), available=None):
    return plan_schema.lookup(family, names, hidden, available, see=lambda: available).get("see", {})


class WordsTests(unittest.TestCase):
    def test_spellings_read_alike(self):
        for name in ("pose_body", "PoseBody", "Pose-Body", "angelo_pose_body", "POSE_BODY", "pose body"):
            self.assertEqual(W.words(name), {"pose", "body"}, name)


class WhereTests(unittest.TestCase):
    def test_a_features_operator_under_a_guessed_name_points_to_its_feature(self):
        for family, name in (("TOOLS", "angelo_rig_body_pose"), ("TOOLS", "angelo_pose_body"), ("FEATURES", "PoseBody"),
                             ("FEATURES", "Pose-Body"), ("ACTIONS", "pose_body"), ("TOOLS", "pose_body")):
            self.assertIn("FEATURES rigging (bpy.ops.angelo.pose_body)", see(family, [name]).get(name, []),
                          (family, name))

    def test_held_out_operators_and_spellings(self):
        cases = {("TOOLS", "angelo_retarget_animation"): "FEATURES rigging (bpy.ops.angelo.retarget_animation)",
                 ("TOOLS", "ShapeCut"): "FEATURES shape_cut", ("TOOLS", "uv-checker"): "FEATURES uv_checker",
                 ("TOOLS", "camera_create"): "ACTIONS camera_create", ("FEATURES", "BAKE_MAPS"): "FEATURES bake_maps"}
        for (family, name), pointer in cases.items():
            self.assertIn(pointer, see(family, [name]).get(name, []), (family, name))

    def test_a_variant_on_an_action_names_the_kind_and_the_value(self):
        self.assertEqual(see("ACTIONS", ["modifier_add:DISPLACE"])["modifier_add:DISPLACE"][0],
                         "ACTIONS modifier_add (DISPLACE: a value of type)")
        self.assertEqual(see("ACTIONS", ["modifier_add:BEVEL"])["modifier_add:BEVEL"][0],   # Held out.
                         "ACTIONS modifier_add (BEVEL: a value of type)")
        # A value the schema doesn't list (any other modifier type of the build matches a pattern) is never called
        # wrong: the pointer says where the values are.
        self.assertEqual(see("ACTIONS", ["modifier_add:NOT_LISTED"])["modifier_add:NOT_LISTED"][0],
                         "ACTIONS modifier_add (its parameters say the values it takes)")

    def test_a_tool_asked_as_a_feature_points_to_the_tool(self):
        if "angelo_job_start" in TOOL_MAP:
            self.assertIn("TOOLS angelo_job_start", see("FEATURES", ["angelo_job_start"])["angelo_job_start"])

    def test_nothing_is_invented_and_hidden_or_absent_things_are_never_pointed_at(self):
        self.assertEqual(see("FEATURES", ["teleporter"]), {})
        self.assertEqual(see("CHECKS", ["modifier:NOPE"]), {})   # A check's variant is the check's own business.
        for name in TEAM_NAMES:
            pointers = [p for ps in see("TOOLS", [name], hidden=TEAM_NAMES).values() for p in ps]
            self.assertFalse([p for p in pointers if p.split(" ")[1] in TEAM_NAMES], name)
        # A feature this build lacks (its operator unregistered) is never pointed at.
        self.assertNotIn("rigging", " ".join(see("TOOLS", ["angelo_pose_body"], available=set()).get(
            "angelo_pose_body", [])))

    def test_a_features_operators_are_found_however_its_text_writes_them(self):
        """SHOULD-3 of the Claude review of R1: only "name(" calls were read, so a guide that writes its operators
        bare, after one bpy.ops.angelo. in a "/" list, or as required, gave no pointer; and json.loads,
        os.path.abspath read as operators (N9). Held-out: every guide that names bpy.ops.angelo is checked."""
        from angelo_agent import feature_guide
        guides = {guide.id: guide for guide in feature_guide.GUIDES}
        for feature, operator in (("helpers", "distribute"), ("helpers", "place_origin"),   # A "/" list.
                                  ("cloth_refit", "cloth_refit_clipping"), ("detail_kit", "detail_cables"),
                                  ("camera_look", "camera_look"), ("rigging", "pose_body"),   # Bare, called.
                                  ("anime_toolkit", "anime_outline"), ("anime_toolkit", "anime_lighting"),   # ", and".
                                  ("cloth_refit", "cloth_refit_export"), ("shape_keys", "shape_key_preset_load"),
                                  ("shape_keys", "shape_key_preset_save")):   # Each
            # prefixed in a ", " list: the next bpy.ops.angelo. is never taken for a list's element.
            self.assertIn(operator, W.operators_of(guides[feature]), (feature, operator))
        for guide in feature_guide.GUIDES:
            for word in ("loads", "dumps", "abspath", "about", "stop"):
                self.assertNotIn(word, W.operators_of(guide, registered=None if word in ("loads", "dumps", "abspath")
                                                      else {"about", "stop"}), (guide.id, word))
        # With the build's registry, an operator it doesn't register is never a feature's.
        self.assertEqual(W.operators_of(guides["helpers"], registered={"set_down"}), ("set_down",))
        self.assertIn("FEATURES helpers (bpy.ops.angelo.distribute)", see("TOOLS", ["angelo_distribute"]).get(
            "angelo_distribute", []))

    def test_a_parameter_named_like_an_operator_is_not_that_operator(self):
        """Codex review of 3b7d37f637c, SHOULD-3: a bare snake_case word was taken for an operator, so a guide's
        parameter ("frame_start/frame_end" in Sky's text) that shared a registered operator's name pointed at it."""
        import types
        from angelo_agent import feature_guide
        guides = {guide.id: guide for guide in feature_guide.GUIDES}
        self.assertEqual(W.operators_of(guides["sky"], registered={"sky", "frame_start", "frame_end"}), ("sky",))
        oxford = types.SimpleNamespace(agent="bpy.ops.angelo.a_one, b_two, and c_three run it.", requires=())
        listed = ("a_one", "b_two", "c_three")   # An Oxford comma's "and" is the list's, never an element.
        self.assertEqual(W.operators_of(oxford, registered=set(listed)), listed)
        cables = {"detail_cables", "panel_size", "greeble_chance"}
        self.assertEqual(W.operators_of(guides["detail_kit"], registered=cables), ("detail_cables",))

    def test_the_registry_is_blenders_when_it_runs_and_one_snapshot_serves_a_lookup(self):
        """Codex review of 3b7d37f637c, SHOULD-1/2: in Blender the registry is bpy.ops.angelo as it is (empty
        included, never the add-on's declarations); a stub bpy is not Blender; a lookup reads it once."""
        import types
        from unittest import mock
        ops = types.SimpleNamespace(angelo=types.SimpleNamespace(distribute=None, set_down=None))
        class App(tuple):   # Blender's bpy.app: a struct sequence.
            binary_path = "/x/angelo"
        live = types.SimpleNamespace(app=App(), ops=ops)
        with mock.patch.dict(sys.modules, {"bpy": live}):
            self.assertEqual(W.registry(), {"distribute", "set_down"})
            ops.angelo = types.SimpleNamespace()
            self.assertEqual(W.registry(), frozenset())
        for stub in (mock.MagicMock(), types.SimpleNamespace(app=types.SimpleNamespace(binary_path="/x/Angelo"))):
            with mock.patch.dict(sys.modules, {"bpy": stub}):   # A host stub, a string path included, is not Blender.
                self.assertIn("pose_body", W.registry())
        calls = []
        with mock.patch.object(W, "registry", side_effect=lambda: calls.append(1) or {"distribute"}):
            W.where(["angelo_distribute", "frobnicate"], "TOOLS")
        self.assertEqual(len(calls), 1)

    def test_at_most_three_pointers_and_only_when_asked(self):
        for pointers in see("TOOLS", ["SUBSURF", "angelo_rig_body_pose"]).values():
            self.assertLessEqual(len(pointers), W.MOST)
        # Hosts that build prompts from lookups (rejection prompts) get no pointers: only the capabilities tool asks.
        self.assertNotIn("see", plan_schema.lookup("TOOLS", ["angelo_rig_body_pose"]))
        # SUMMARY's per-family rounds keep their pointers to themselves; the answer has one "see" of its own.
        summary = plan_schema.lookup("SUMMARY", ["angelo_rig_body_pose"], see=lambda: None)
        self.assertEqual(summary["unknown_names"], ["angelo_rig_body_pose"])
        self.assertIn("FEATURES rigging (bpy.ops.angelo.pose_body)", summary["see"]["angelo_rig_body_pose"])


if __name__ == "__main__":
    unittest.main()
