# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A texture set's lighting and node maps without Blender: requests, channels, files, depths and stored ranges.

The bakes' numbers are ``test_blender_bake_light_node_maps.py``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

import numpy

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import bake_maps_extra as extra  # noqa: E402
from angelo_agent import bake_maps_pack as pack  # noqa: E402
from angelo_agent import bake_maps_spec as spec  # noqa: E402
from angelo_agent.job_spec import JOB_TOOLS, JobRequestError, fields_by_kind, validate_job  # noqa: E402

A = "scn:" + "a" * 32 + ":1"


def start(person=False, **fields):
    return validate_job("angelo_job_start", dict(kind="BAKE_MAPS", target=A, output="maps", **fields), person=person)


class Requests(unittest.TestCase):
    def test_declared_to_the_agent_and_canonical(self):
        properties = JOB_TOOLS[0]["inputSchema"]["properties"]
        self.assertIn("light_maps", properties)
        self.assertIn("node_maps", properties)
        self.assertIn("light_maps", fields_by_kind())
        request = start(light_maps=[{"map": "COMBINED"}, {"map": "SHADOW"}, {"map": "GLOSSY", "passes": ["INDIRECT"]}],
                        node_maps=[{"material": "Rust", "node": "Mask Ramp", "output": "Color"}])
        self.assertEqual(request["light_maps"], [
            {"map": "COMBINED", "passes": ["DIRECT", "INDIRECT", "DIFFUSE", "GLOSSY", "TRANSMISSION", "EMIT"]},
            {"map": "SHADOW"}, {"map": "GLOSSY", "passes": ["INDIRECT"]}])
        # The default file name is derived during planning, so the canonical item still matches the declaration.
        self.assertEqual(request["node_maps"], [{"material": "Rust", "node": "Mask Ramp", "output": "Color"}])
        named = start(person=True, node_maps=[dict(request["node_maps"][0], name="MaskRampColor")])
        self.assertEqual(named["node_maps"][0]["name"], "MaskRampColor")   # Explicit even if it matches the default.
        self.assertEqual(validate_job("angelo_job_start", named, person=True), named)
        node_schema = JOB_TOOLS[0]["inputSchema"]["properties"]["node_maps"]["items"]
        self.assertEqual(set(node_schema["properties"]), {"material", "node", "output"})
        self.assertEqual(validate_job("angelo_job_start", request), request)   # The executor validates it again.

    def test_declaration_states_the_pass_rules(self):
        # What the schema cannot say; the finer pass rules are refused with their fix (check_light), never declared.
        for rule in ("Passes default to all", "SHADOW none", "COMBINED no COLOR"):
            self.assertIn(rule, extra.DESCRIPTION)
        self.assertIn(extra.DESCRIPTION, JOB_TOOLS[0]["description"])

    def test_passes_kept_in_blenders_order(self):
        request = start(light_maps=[{"map": "DIFFUSE", "passes": ["COLOR", "DIRECT"]}])
        self.assertEqual(request["light_maps"][0]["passes"], ["DIRECT", "COLOR"])

    def test_component_and_combined_filters_follow_the_bake_operator(self):
        for name in ("DIFFUSE", "GLOSSY", "TRANSMISSION"):
            for part in ("DIRECT", "INDIRECT", "COLOR"):
                item = {"map": name, "passes": [part]}
                self.assertEqual(start(light_maps=[item])["light_maps"], [item])
            with self.assertRaisesRegex(JobRequestError, f"{name}'s passes are from: DIRECT, INDIRECT, COLOR"):
                start(light_maps=[{"map": name, "passes": ["DIRECT", "EMIT"]}])
        for parts in (["EMIT"], ["GLOSSY", "EMIT"], ["DIRECT", "DIFFUSE"], ["INDIRECT", "TRANSMISSION"],
                      ["DIRECT", "INDIRECT", "GLOSSY"]):
            item = {"map": "COMBINED", "passes": parts}
            self.assertEqual(start(light_maps=[item])["light_maps"], [item])
        for parts in ([], ["DIRECT", "INDIRECT"], ["DIFFUSE", "GLOSSY", "TRANSMISSION"]):
            with self.assertRaisesRegex(JobRequestError, "COMBINED needs EMIT"):
                start(light_maps=[{"map": "COMBINED", "passes": parts}])
        with self.assertRaisesRegex(JobRequestError, "COMBINED's passes are from:"):
            start(light_maps=[{"map": "COMBINED", "passes": ["COLOR", "EMIT"]}])

    def test_refusals_name_the_fix(self):
        cases = [
            ([{"map": "SHADOW", "passes": ["DIRECT"]}], None, "takes no passes"),
            ([{"map": "COMBINED", "passes": ["DIRECT"]}], None, "COMBINED needs EMIT"),
            ([{"map": "COMBINED", "passes": ["DIFFUSE"]}], None, "COMBINED needs EMIT"),
            ([{"map": "DIFFUSE", "passes": []}], None, "DIFFUSE needs one of"),
            ([{"map": "DIFFUSE", "passes": ["EMIT"]}], None, "passes are from"),
            ([{"map": "AO"}], None, "one of: COMBINED"),
            ([{"map": "DIFFUSE"}, {"map": "DIFFUSE", "passes": ["DIRECT", "INDIRECT", "COLOR"]}], None, "twice"),
            ([{"map": "DIFFUSE", "extra": 1}], None, "{map, passes"),
            ([], None, "1 to 8"),
            (None, [{"material": "M", "node": "N", "name": "BaseColor"}], "give the node map another name"),
            (None, [{"material": "M", "node": "N", "name": "roughness"}], "give the node map another name"),
            (None, [{"material": "M", "node": "N", "name": "MaskMap"}], "give the node map another name"),
            (None, [{"material": "M", "node": "A", "name": "X"}, {"material": "M", "node": "B", "name": "x"}],
             "two files named"),
            (None, [{"material": "M", "node": "N", "name": "bad name"}], "letters, digits"),
            (None, [{"material": "M"}], "{material, node"),
            (None, [{"material": "", "node": "N"}], "1 to 63 bytes"),
        ]
        for light, node, words in cases:
            fields = {}
            if light is not None:
                fields["light_maps"] = light
            if node is not None:
                fields["node_maps"] = node
            with self.assertRaises(JobRequestError, msg=str(fields)) as caught:
                start(**fields)
            self.assertIn(words, str(caught.exception), fields)

    def test_a_custom_packed_map_never_shares_a_node_maps_name(self):
        with self.assertRaises(JobRequestError) as caught:
            start(node_maps=[{"material": "M", "node": "N", "name": "Mask"}], pack_files=["mask:AO,AO,AO"])
        self.assertIn("give the custom packed map another name", str(caught.exception))

    def test_a_custom_pack_cannot_claim_a_lighting_filename_case_insensitively(self):
        with self.assertRaises(JobRequestError) as caught:
            start(light_maps=[{"map": "SHADOW"}], pack_files=["shadow:METALLIC,AO,0"])
        self.assertEqual(str(caught.exception), "Shadow is already one of this texture set's files (packing SEPARATE); "
                         "give the custom packed map another name")

    def test_the_card_may_bake_lighting_or_node_maps_alone(self):
        request = start(person=True, maps=[], light_maps=[{"map": "SHADOW"}])
        self.assertEqual(request["maps"], [])
        with self.assertRaises(JobRequestError):
            start(person=True, maps=[])


class Files(unittest.TestCase):
    def test_default_uses_the_resolved_display_name(self):
        item = {"material": "Rust", "node": "Mask Ramp"}
        for request_item in (item, dict(item, output="Socket_2"), dict(item, output="Blend Factor")):
            request = start(node_maps=[request_item])
            self.assertEqual(extra.request_names(request), {})
            self.assertEqual(extra.node_files(request, ["Blend Factor"]), ["MaskRampBlendFactor"])

    def test_defaults_avoid_reserved_names_in_every_packing(self):
        for packing in spec.PACKINGS:
            for name, _slots, _colour in spec.files(packing, spec.CHANNELS):
                base = name.lower()
                with self.subTest(packing=packing, name=name):
                    item = {"material": "Paint", "node": base[:-1], "output": base[-1]}
                    request = start(node_maps=[item])
                    self.assertEqual(extra.node_files(request, [base[-1]]), [base + "Node"])
                    with self.assertRaisesRegex(JobRequestError, "give the node map another name"):
                        start(node_maps=[dict(item, name=base)])

    def test_defaults_avoid_lighting_custom_packed_and_other_node_maps(self):
        request = start(light_maps=[{"map": "SHADOW"}], pack_files=["DetailMask:AO,AO,AO"], node_maps=[
            {"material": "Paint", "node": "Sha"}, {"material": "Paint", "node": "Detail"},
            {"material": "Paint", "node": "Other"}, {"material": "Paint", "node": "OTHER"},
            {"material": "Paint", "node": "Named", "name": "otherfac"},
        ])
        self.assertEqual(extra.request_names(request), {"shadow": "Shadow", "otherfac": "otherfac"})
        self.assertEqual(extra.node_files(request, ["dow", "Mask", "Fac", "FAC", "Value"]),
                         ["ShadowNode", "DetailMaskNode", "OtherFacNode", "OTHERFACNode-2", "otherfac"])

    def test_names_with_suffixes_stay_within_the_file_name_limit(self):
        base = "A" * extra.MAX_NAME
        request = start(node_maps=[{"material": "Paint", "node": base}] * 3)
        names = extra.node_files(request, ["Value"] * 3)
        self.assertEqual(names, [base, base[:-4] + "Node", base[:-6] + "Node-2"])
        self.assertTrue(all(extra.NAME.fullmatch(name) for name in names))

    def test_an_explicit_lighting_collision_names_both_spellings(self):
        request = {"light_maps": [{"map": "DIFFUSE", "passes": ["COLOR"]}],
                   "node_maps": [{"material": "Paint", "node": "Ramp", "name": "diffusepasscolor"}]}
        message = "diffusepasscolor conflicts with map file DiffusePassColor"
        with self.assertRaisesRegex(JobRequestError, message):
            start(**request)
        with self.assertRaisesRegex(extra.ExtraError, message):
            extra.node_files(request, ["Color"])

    def test_names_widths_colour_and_depths(self):
        request = start(light_maps=[{"map": "COMBINED"}, {"map": "DIFFUSE", "passes": ["DIRECT", "INDIRECT"]},
                                    {"map": "SHADOW"}, {"map": "TRANSMISSION"}],
                        node_maps=[{"material": "M", "node": "Fac Ramp", "name": "Wear"}])
        channels = ["BASE_COLOR", *extra.light_channels(request), extra.node_channel("VALUE", "Wear"),
                    extra.node_channel("COLOR", "Tint")]
        written = {name: (len(slots), colour) for name, slots, colour in spec.files("SEPARATE", channels)}
        self.assertEqual(written, {"BaseColor": (3, True), "Combined": (3, True), "DiffusePassDirectIndirect": (3, True),
                                   "Shadow": (3, False), "TransmissionPass": (3, True), "Wear": (1, False),
                                   "Tint": (3, True)})
        depths = {name: spec.depth_of(name, request) for name in written}
        self.assertEqual(depths, {"BaseColor": 8, "Combined": 16, "DiffusePassDirectIndirect": 16, "Shadow": 16,
                                  "TransmissionPass": 16, "Wear": 8, "Tint": 8})
        self.assertEqual(spec.depth_of("Combined", dict(request, format="OPEN_EXR")), 32)

    def test_lighting_or_node_maps_alone_write_no_material_file(self):
        channels = [extra.light_channel("SHADOW"), extra.node_channel("VALUE", "Mask")]
        self.assertEqual([name for name, _s, _c in spec.files("ORM", channels)], ["Shadow", "Mask"])
        self.assertEqual([name for name, _s, _c in spec.files("ORM", ["CURVATURE", *channels])],
                         ["Curvature", "Shadow", "Mask"])

    def test_empty_target_has_no_preset_files_but_explicit_constant_packs_keep_theirs(self):
        for packing in spec.PACKINGS:
            self.assertEqual(spec.files(packing, []), [])
            self.assertEqual([name for name, _slots, _colour in spec.files(packing, [], ["White:1,1,1"])], ["White"])

    def test_every_channel_has_a_width_default_and_neutral(self):
        for channel, width, default in ((extra.light_channel("SHADOW"), 3, 1.0),   # Attenuation per channel.
                                        (extra.light_channel("GLOSSY", ["COLOR"]), 3, 0.0),
                                        (extra.node_channel("VECTOR", "V"), 3, 0.0),
                                        (extra.node_channel("VALUE", "V"), 1, 0.0)):
            self.assertEqual(spec.width_of(channel), width)
            self.assertEqual(spec.default_of(channel), default)
        self.assertEqual(spec.width_of("NORMAL"), 3)
        self.assertEqual(spec.default_of("AO"), 1.0)

    def test_pass_filter_is_the_maps_own(self):
        self.assertEqual(extra.pass_filter(extra.light_channel("SHADOW")), {"NONE"})
        self.assertEqual(extra.pass_filter(extra.light_channel("DIFFUSE", ["DIRECT", "COLOR"])), {"DIRECT", "COLOR"})


class Stored(unittest.TestCase):
    def test_within_zero_to_one_is_kept(self):
        value = numpy.linspace(0, 1, 12, dtype=numpy.float32).reshape(2, 2, 3)
        stored, facts = pack.stored_range(value, "PNG")
        self.assertIs(stored, value)
        self.assertIsNone(facts)

    def test_above_one_and_below_zero_come_back(self):
        rng = numpy.random.default_rng(7)
        for low, high in ((0.0, 9.0), (-2.0, 0.5), (-0.25, 3.5)):
            value = rng.uniform(low, high, (5, 7, 3)).astype(numpy.float32)
            stored, facts = pack.stored_range(value, "PNG")
            self.assertGreaterEqual(float(stored.min()), 0.0)
            self.assertLessEqual(float(stored.max()), 1.0 + 1e-6)
            numpy.testing.assert_allclose(stored * facts["scale"] + facts["offset"], value, atol=1e-5)
        stored, facts = pack.stored_range(value, "OPEN_EXR")
        self.assertIs(stored, value)
        self.assertIsNone(facts)

    def test_finish_reports_each_stored_file(self):
        light = extra.light_channel("COMBINED", ["EMIT"])
        node = extra.node_channel("VALUE", "Mask")
        sums = {light: numpy.full((2, 2, 3), 4.0, numpy.float32), node: numpy.full((2, 2, 1), 0.25, numpy.float32)}
        channels, facts = pack.finish(sums, (2, 2), "PNG")
        self.assertEqual(facts["stored"], {"CombinedEmit": {"offset": 0.0, "scale": 4.0}})
        self.assertAlmostEqual(float(channels[light].max()), 1.0)
        self.assertAlmostEqual(float(channels[node].max()), 0.25)
        pixels = pack.compose(channels, spec.files("SEPARATE", [light])[0][1], (2, 2))
        self.assertEqual(pixels.shape, (2, 2, 3))


if __name__ == "__main__":
    unittest.main()
