# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Texture sets of several objects, without Blender: high-to-low pairs, one shared set, mesh maps, pairing by name.

Contract: doc/angelo/long_jobs.rst, "Texture sets", "One texture set for several
objects" and "Mesh maps". The bakes themselves are ``test_blender_bake_sets.py``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import types
import unittest
from pathlib import Path

import numpy

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import bake_maps_atlas as atlas  # noqa: E402
from angelo_agent import bake_maps_spec as spec  # noqa: E402
from angelo_agent import bake_maps_names as naming  # noqa: E402
from angelo_agent.job_spec import JOB_TOOLS, MAX_SOURCES, JobRequestError, validate_job  # noqa: E402

A, B, C, D, E = ("scn:" + letter * 32 + ":1" for letter in "abcde")


def start(person=False, **fields):
    return validate_job("angelo_job_start", dict(kind="BAKE_MAPS", output="m", **fields), person=person)


class PairsTests(unittest.TestCase):
    def test_pairs_validate_to_themselves(self):
        pairs = [{"target": A, "sources": [B]}, {"target": C, "sources": [D, B], "cage": E}]
        request = start(pairs=pairs, atlas=True)
        self.assertEqual(request["pairs"], pairs)
        self.assertNotIn("target", request)
        self.assertTrue(request["atlas"])
        # A pointer's {"object": handle} form, as read-backs show pointers, is the same pair.
        wrapped = [{"target": {"object": A}, "sources": [{"object": B}]},
                   {"target": C, "sources": [D, {"object": B}], "cage": {"object": E}}]
        self.assertEqual(start(pairs=wrapped, atlas=True)["pairs"], pairs)
        again = dict(request)
        del again["kind"]
        self.assertEqual(validate_job("angelo_job_start", dict(again, kind="BAKE_MAPS")), request)   # Canonical.

    def test_short_handles_in_pairs_are_resolved_like_target_and_sources(self):
        # A model is shown short handles (o4); the one inbound resolver expands them in every field the tool types as
        # an object handle. Pairs typed as plain strings were left unexpanded, and every pair a model sent with the
        # handles it was shown was refused (the bake-pieces live run, 2026-11-27).
        from angelo_agent.identifiers import IdentifierTable, expand_call
        table = IdentifierTable()
        short = {handle: table.short_handle(handle) for handle in (A, B, C, D, E)}
        self.assertTrue(all(value.startswith("o") for value in short.values()))
        arguments = {"kind": "BAKE_MAPS", "output": "m", "atlas": True,
                     "pairs": [{"target": short[A], "sources": [short[B]]},
                               {"target": short[C], "sources": [short[D], short[B]], "cage": short[E]}]}
        expanded = expand_call("angelo_job_start", arguments, table)
        self.assertEqual(expanded["pairs"], [{"target": A, "sources": [B]}, {"target": C, "sources": [D, B], "cage": E}])
        request = validate_job("angelo_job_start", expanded)
        self.assertEqual([pair["target"] for pair in request["pairs"]], [A, C])
        # Wrapped as read-backs show pointers ({"object": o4}): expanded inside the wrapper, the same request.
        wrapped = dict(arguments, pairs=[{"target": {"object": short[A]}, "sources": [{"object": short[B]}]},
                                         {"target": short[C], "sources": [short[D], {"object": short[B]}],
                                          "cage": {"object": short[E]}}])
        request = validate_job("angelo_job_start", expand_call("angelo_job_start", wrapped, table))
        self.assertEqual(request["pairs"], [{"target": A, "sources": [B]}, {"target": C, "sources": [D, B], "cage": E}])

    def test_pair_refusals_name_the_fix(self):
        cases = [(dict(pairs=[]), "1 to"),
                 (dict(pairs=[{"target": A}]), "target, sources"),
                 (dict(pairs=[{"target": A, "sources": [A]}]), "other objects"),
                 (dict(pairs=[{"target": A, "sources": [B]}, {"target": A, "sources": [C]}]), "each target once"),
                 (dict(pairs=[{"target": A, "sources": [B]}, {"target": B, "sources": [C]}]), "never another"),
                 (dict(pairs=[{"target": A, "sources": [B], "cage": B}]), "cage is its own"),
                 (dict(pairs=[{"target": A, "sources": [B]}], target=C), "leave target"),
                 (dict(pairs=[{"target": A, "sources": [B], "extra": 1}]), "target, sources"),
                 (dict(pairs=[{"target": A, "sources": [B] * (MAX_SOURCES + 1)}]), "1 to %d" % MAX_SOURCES),
                 (dict(target=A, atlas=True), "two or more"),
                 (dict(target=A, sources=[B], extrusion=0.1, pairs=[{"target": C, "sources": [D]}]), "leave"),
                 # Each pair names its sources: the refusal names the pairs' own rule, never "name the objects to bake
                 # from" (2.2.0 bake review, N5).
                 (dict(extrusion=0.1, pairs=[{"target": C, "sources": [D]}]), "not taken with pairs"),
                 (dict(ray_distance=0.5, pairs=[{"target": C, "sources": [D]}]), "scene's bake extrusion")]
        for fields, message in cases:
            with self.subTest(fields=fields), self.assertRaisesRegex(JobRequestError, message):
                start(**fields)

    def test_the_agent_makes_one_set_of_objects_baked_from_their_own_surfaces(self):
        # The card could, the agent could not (2.2.0 bake review, S4: target with atlas wanted two, targets was the
        # card's): now targets with atlas, and targets without it names the route (one job per object).
        request = start(targets=[A, B], atlas=True)
        self.assertEqual((request["targets"], request["atlas"]), ([A, B], True))
        with self.assertRaisesRegex(JobRequestError, "set atlas true; for separate sets start one BAKE_MAPS job"):
            start(targets=[A, B])
        with self.assertRaisesRegex(JobRequestError, "set atlas true"):
            start(targets=[A, B], atlas=False)
        self.assertEqual(start(person=True, targets=[A, B])["targets"], [A, B])   # The card's separate sets.
        properties = JOB_TOOLS[0]["inputSchema"]["properties"]
        self.assertEqual((properties["targets"]["minItems"], properties["targets"]["maxItems"]), (2, spec.MAX_TARGETS))

    def test_the_declaration_offers_pairs_atlas_and_mesh_maps(self):
        properties = JOB_TOOLS[0]["inputSchema"]["properties"]
        self.assertEqual(properties["pairs"]["items"]["required"], ["target", "sources"])
        self.assertEqual(properties["mesh_maps"]["items"]["enum"], list(spec.MESH_CHANNELS))
        self.assertIn("atlas", properties)
        self.assertNotIn("maps", properties)   # The card's own list; an agent gets every map the materials use.
        for name in ("pairs", "atlas", "mesh_maps"):
            self.assertIn(name, JOB_TOOLS[0]["description"])


class MeshMapTests(unittest.TestCase):
    def names(self, packing, channels):
        return [name for name, _slots, _colour in spec.files(packing, channels)]

    def test_mesh_maps_are_files_of_their_own_in_every_packing(self):
        for packing in spec.PACKINGS:
            names = self.names(packing, ["BASE_COLOR", "ROUGHNESS", *spec.MESH_CHANNELS])
            self.assertEqual(names[-4:], ["MaterialID", "Curvature", "Thickness", "ObjectNormal"], packing)
        colours = {name: colour for name, _slots, colour in spec.files("SEPARATE", spec.CHANNELS)}
        self.assertTrue(colours["MaterialID"])
        self.assertFalse(colours["Curvature"] or colours["Thickness"] or colours["ObjectNormal"])

    def test_mesh_maps_alone_write_no_material_file(self):
        self.assertEqual(self.names("ORM", ["CURVATURE"]), ["Curvature"])

    def test_mesh_maps_request(self):
        request = start(target=A, mesh_maps=["THICKNESS", "MATERIAL_ID"])
        self.assertEqual(request["mesh_maps"], ["MATERIAL_ID", "THICKNESS"])   # In channel order.
        person = start(person=True, target=A, maps=[], mesh_maps=["CURVATURE"])
        self.assertEqual(person["maps"], [])
        for fields, message in [(dict(target=A, mesh_maps=["BASE_COLOR"]), "MATERIAL_ID"),
                                (dict(target=A, mesh_maps=[]), "MATERIAL_ID"),
                                (dict(target=A, maps=[]), "empty only")]:
            with self.subTest(fields=fields), self.assertRaisesRegex(JobRequestError, message):
                start(person=True, **fields)
        with self.assertRaisesRegex(JobRequestError, "CURVATURE: mesh maps go in mesh_maps"):
            start(person=True, target=A, maps=["CURVATURE"])

    def test_card_request(self):
        request = spec.card_request(1024, "ORM", "PNG", 8, True, None, False, "Crate", {"CURVATURE"}, atlas=True)
        self.assertEqual((request["mesh_maps"], request["atlas"]), (["CURVATURE"], True))
        self.assertNotIn("maps", request)
        self.assertEqual(validate_job("angelo_job_start", dict(request, targets=[A, B]), person=True)["atlas"], True)


class PackFilesTests(unittest.TestCase):
    """Custom packed files (doc/angelo/long_jobs.rst, "Custom packed files")."""

    def test_a_file_reads_channels_inverted_parts_and_numbers(self):
        name, slots = spec.parse_pack("Mask:METALLIC,AO,0,1-ROUGHNESS")
        self.assertEqual(name, "Mask")
        self.assertEqual(slots, (("METALLIC", 0, ""), ("AO", 0, ""), 0.0, ("ROUGHNESS", 0, "invert")))
        self.assertEqual(spec.parse_pack("Tint:BASE_COLOR.g,CURVATURE,THICKNESS")[1][0], ("BASE_COLOR", 1, ""))

    def test_files_come_after_the_packing_and_bake_what_they_read(self):
        names = [name for name, _slots, _colour in spec.files("GLTF", ["BASE_COLOR"], ["Mask:METALLIC,AO,0"])]
        self.assertEqual(names, ["BaseColor", "OcclusionRoughnessMetallic", "Mask"])
        self.assertEqual(spec.pack_channels(["Mask:METALLIC,1-AO,0.5", "B:SHEEN,COAT,COAT"]),
                         ["METALLIC", "AO", "SHEEN", "COAT", "COAT"])

    def test_requests(self):
        request = start(target=A, pack_files=["Mask: METALLIC, AO, 0, 1-ROUGHNESS"])
        self.assertEqual(request["pack_files"], ["Mask:METALLIC,AO,0,1-ROUGHNESS"])
        for files, message in [(["Mask"], "R,G,B"), (["Mask:AO,AO"], "R,G,B"), (["Mask:AO,AO,GLOSS"], "not a channel"),
                               (["Mask:AO,AO,1.5"], "from 0 to 1"), (["Mask:AO.g,AO,AO"], "one component"),
                               (["M:AO,AO,AO", "m:AO,AO,AO"], "once"), ([], "1 to")]:
            with self.subTest(files=files), self.assertRaisesRegex(JobRequestError, message):
                start(target=A, pack_files=files)

    def test_a_file_named_like_another_is_refused_before_baking(self):
        with self.assertRaisesRegex(spec.BakeMapsError, "both be written"):
            spec.set_files("SEPARATE", ".png", [("Crate", ["BASE_COLOR"], [])], ["BaseColor:AO,AO,AO"])

    def test_a_name_the_packing_writes_itself_is_refused_with_the_fix(self):
        # Every packing, every file it may write (material, layer and mesh maps), in any case: the request is
        # refused at once with "another name", never left to fail as two objects' clash after the bake.
        for packing in spec.PACKINGS:
            for name, _slots, _colour in spec.files(packing, spec.CHANNELS):
                for spelling in (name, name.lower(), name.upper()):
                    with self.subTest(packing=packing, name=spelling), \
                            self.assertRaisesRegex(JobRequestError, "another name"):
                        start(target=A, packing=packing, pack_files=[spelling + ":AO,AO,AO"])
            self.assertEqual(start(target=A, packing=packing, pack_files=["Mask:AO,AO,AO"])["pack_files"],
                             ["Mask:AO,AO,AO"])
        with self.assertRaisesRegex(JobRequestError, "packing UNREAL"):   # An engine's packing is checked too.
            start(target=A, for_engine="UNREAL", pack_files=["ORM:AO,ROUGHNESS,METALLIC"])

    def test_the_baked_material_is_wired_only_from_the_packings_own_files(self):
        # A packed preset writes no Alpha, Metallic or Roughness file, so those names are a custom map's to take; the
        # baked material looks a file up only among the packing's own (2.2.0 bake review, S5: a custom "Alpha" of AO
        # turned it transparent where AO is dark).
        material = (ROOT / "scripts/addons_core/angelo_agent/bake_maps_material.py").read_text(encoding="utf-8")
        self.assertIn("own = {name for name, _slots, _colour in files(packing, channels)}", material)
        self.assertIn("        if name not in own:\n            return None", material)
        for packing in ("ORM", "GLTF", "UNREAL", "UNITY"):
            own = {name for name, _slots, _colour in spec.files(packing, spec.CHANNELS)}
            with self.subTest(packing=packing):
                self.assertFalse({"Alpha", "Metallic", "Roughness"} & own)
                self.assertEqual(start(target=A, packing=packing, pack_files=["Alpha:AO,AO,AO"])["pack_files"],
                                 ["Alpha:AO,AO,AO"])

    def test_the_cards_file_name_holds_only_what_a_request_takes(self):
        from angelo_agent import bake_maps_card_pack as pack
        cases = {"My Mask": "My_Mask", "a/b:c,d": "abcd", "マスク": "", "x" * 60: "x" * pack.MAX_NAME,
                 "Mask-2_b": "Mask-2_b", "tab\there": "tab_here"}
        for typed, kept in cases.items():
            with self.subTest(typed=typed):
                self.assertEqual(pack.clean(typed), kept)
        editor = pack.PackEditor()
        editor.expanded = True
        for typed in ["My Mask", "マスク", "__lead", "a/b"]:
            editor.name.text = typed
            name = editor.files()[0].partition(":")[0]
            with self.subTest(typed=typed):
                self.assertEqual(spec.parse_pack(editor.files()[0])[0], name)   # Always a request's name.


class PairByNameTests(unittest.TestCase):
    def test_conventions(self):
        cases = {("Crate_low", "Crate_high", "Crate_high.001"): [("Crate_low", ["Crate_high", "Crate_high.001"])],
                 ("Lid_LP", "Lid_HP", "Body.lo", "Body.hi"): [("Lid_LP", ["Lid_HP"]), ("Body.lo", ["Body.hi"])],
                 ("Crate", "Crate_hp"): [("Crate", ["Crate_hp"])],
                 ("BoltLow", "BoltHigh"): [("BoltLow", ["BoltHigh"])],
                 ("high-Gun", "low-Gun"): [("low-Gun", ["high-Gun"])],
                 ("Hull lowpoly", "Hull highpoly"): [("Hull lowpoly", ["Hull highpoly"])]}
        for names, pairs in cases.items():
            with self.subTest(names=names):
                self.assertEqual(naming.pair_by_name(list(names)), pairs)

    def test_names_that_are_not_pairs(self):
        for names in (["Cube", "Sphere"], ["A_low", "A_high", "B"], ["A_low", "B_high"], ["A_low", "A_lp", "A_high"],
                      ["Halo", "Silo"], ["Crate", "Crate_high", "crate_low"]):
            with self.subTest(names=names):
                self.assertIsNone(naming.pair_by_name(names))

    def test_a_word_inside_a_name_is_no_marker(self):
        # "Halo" ends in "lo" and "Chip" in "hi" with no separator: plain names, not low and high pieces.
        self.assertEqual(naming.pair_by_name(["Halo", "Halo_high"]), [("Halo", ["Halo_high"])])
        self.assertIsNone(naming.pair_by_name(["Chip", "Chilo"]))


def plain(value, shape=(8, 8), width=1):
    return numpy.full((*shape, width), value, dtype=numpy.float32)


class AtlasTests(unittest.TestCase):
    """Two targets in one 8x8 set: the left one's faces in columns 0-2, the right one's in 5-7, margins of 1."""

    def coverage(self, columns):
        values = numpy.zeros((8, 8, 1), dtype=numpy.float32)
        values[:, columns] = 1.0
        return [(None, values)]

    def mask(self, columns):
        mask = numpy.zeros((8, 8), dtype=bool)
        mask[:, columns] = True
        return [(None, mask)]

    def make(self, constants=None, margin=1):
        return atlas.Atlas("Set", ["ROUGHNESS"], [], (8, 8), margin, constants or {}, {"ROUGHNESS": 1}, {})

    def test_faces_beat_margins_and_margins_never_cover_faces(self):
        merged = self.make()
        # Left: faces 0-2, its bake's margin reaches column 3 and 4 (as Blender's margin would, into empty texels).
        merged.merge("Left", {atlas.COVERAGE: self.coverage(slice(0, 3)), "ROUGHNESS": [(None, plain(0.2))]},
                     {"ROUGHNESS": self.mask(slice(0, 5))}, {})
        # Right: faces 4-7 (column 4 is its face), margin back to column 3.
        merged.merge("Right", {atlas.COVERAGE: self.coverage(slice(4, 8)), "ROUGHNESS": [(None, plain(0.9))]},
                     {"ROUGHNESS": self.mask(slice(3, 8))}, {})
        sums, facts = merged.result()
        row = sums["ROUGHNESS"][0][1][0, :, 0]
        numpy.testing.assert_allclose(row, [0.2, 0.2, 0.2, 0.2, 0.9, 0.9, 0.9, 0.9])
        self.assertEqual(facts["targets"], ["Left", "Right"])
        self.assertNotIn("overlap", facts)

    def test_overlapping_faces_are_reported_and_the_later_kept(self):
        merged = self.make()
        merged.merge("Left", {atlas.COVERAGE: self.coverage(slice(0, 4)), "ROUGHNESS": [(None, plain(0.2))]},
                     {"ROUGHNESS": self.mask(slice(0, 4))}, {})
        merged.merge("Right", {atlas.COVERAGE: self.coverage(slice(2, 8)), "ROUGHNESS": [(None, plain(0.9))]},
                     {"ROUGHNESS": self.mask(slice(2, 8))}, {})
        sums, facts = merged.result()
        self.assertAlmostEqual(facts["overlap"]["Right"], 2 / 6, places=4)
        self.assertAlmostEqual(float(sums["ROUGHNESS"][0][1][0, 2, 0]), 0.9)

    def test_a_lighting_map_takes_overlapping_faces_only_where_its_rays_hit(self):
        # Two targets' faces overlap in columns 2-4; the later one's rays missed its source there (its coverage pass
        # is 0), so its neutral Shadow (1, lit) never replaces the earlier target's shadow (review r3 M1). Where it
        # covered, the later one is kept, and the overlap is still reported by the faces.
        shadow = "LIGHT:SHADOW:"
        merged = atlas.Atlas("Set", [shadow], [], (8, 8), 1, {}, {shadow: 3}, {shadow: (1.0, 1.0, 1.0)})
        left = numpy.zeros((8, 8, 3), dtype=numpy.float32)
        merged.merge("Left", {atlas.COVERAGE: self.coverage(slice(0, 5)), shadow: [(None, left)]},
                     {shadow: self.mask(slice(0, 5))}, {})
        right = numpy.ones((8, 8, 3), dtype=numpy.float32)
        right[:, 4:] = 0.3   # Column 4 missed, but its margin filled it from the hits next to it (review r4 M1).
        merged.merge("Right", {atlas.COVERAGE: self.coverage(slice(2, 8)), shadow: [(None, right)]},
                     {shadow: self.mask(slice(4, 8)), (atlas.HITS, shadow): self.mask(slice(5, 8))}, {})
        sums, facts = merged.result()
        # Its hits (5-7) win; the padding in column 4 never covers the earlier target's shadow there.
        numpy.testing.assert_allclose(sums[shadow][0][1][0, :, 0], [0, 0, 0, 0, 0, 0.3, 0.3, 0.3])
        self.assertAlmostEqual(facts["overlap"]["Right"], 3 / 6, places=4)

    def test_a_constant_is_written_over_its_own_texels(self):
        merged = self.make()
        merged.merge("Left", {atlas.COVERAGE: self.coverage(slice(0, 3))}, {atlas.COVERAGE: self.mask(slice(0, 3))},
                     {"ROUGHNESS": (0.3, 0.3, 0.3)})
        merged.merge("Right", {atlas.COVERAGE: self.coverage(slice(5, 8)), "ROUGHNESS": [(None, plain(0.7))]},
                     {"ROUGHNESS": self.mask(slice(5, 8))}, {})
        row = merged.result()[0]["ROUGHNESS"][0][1][0, :, 0]
        # Columns 3 and 4 are no face's: grown one texel from each side (margin 1).
        numpy.testing.assert_allclose(row, [0.3, 0.3, 0.3, 0.3, 0.7, 0.7, 0.7, 0.7])

    def test_shared_constants_stay_constants(self):
        plans = [types.SimpleNamespace(constants={"METALLIC": (0.0,) * 3, "ROUGHNESS": (0.5,) * 3}),
                 types.SimpleNamespace(constants={"METALLIC": (0.0,) * 3, "ROUGHNESS": (0.4,) * 3})]
        self.assertEqual(atlas.shared_constants(plans, {"METALLIC", "ROUGHNESS"}), {"METALLIC": (0.0,) * 3})

    def test_tiles_of_every_target(self):
        plans = [types.SimpleNamespace(tiles=[]), types.SimpleNamespace(tiles=[1001, 1002])]
        self.assertEqual(atlas.union_tiles(plans), [1001, 1002])
        self.assertEqual(atlas.union_tiles([types.SimpleNamespace(tiles=[])] * 2), [])


class GrowTests(unittest.TestCase):
    def test_grows_up_to_the_margin_without_wrapping(self):
        filled = numpy.zeros((1, 6), dtype=bool)
        filled[0, 0] = True
        targets, origins = atlas.grow(filled, 2)
        self.assertEqual(sorted(targets.tolist()), [1, 2])   # Never column 5 (a wrap from column 0).
        self.assertTrue(all(origin == 0 for origin in origins))
        self.assertIsNone(atlas.grow(numpy.ones((2, 2), dtype=bool), 4))

    def test_each_texel_copies_its_nearest_side(self):
        filled = numpy.zeros((1, 5), dtype=bool)
        filled[0, [0, 4]] = True
        targets, origins = atlas.grow(filled, 2)
        found = dict(zip(targets.tolist(), origins.tolist()))
        self.assertEqual((found[1], found[3]), (0, 4))


class MaterialIdTests(unittest.TestCase):
    def test_colours_stay_apart_for_any_number_of_materials(self):
        for count in (2, 5, 12, 30):
            linear, hexes = naming.id_colours(["M%02d" % index for index in range(count)])
            self.assertEqual(len(set(hexes.values())), count)
            rgb = numpy.asarray([[int(h[i:i + 2], 16) for i in (1, 3, 5)] for h in hexes.values()], dtype=float)
            gaps = numpy.linalg.norm(rgb[:, None] - rgb[None], axis=-1) + numpy.eye(count) * 1e9
            self.assertGreater(gaps.min(), 12.0 if count > 12 else 40.0, count)
            self.assertEqual(set(linear), set(hexes))

    def test_the_file_holds_the_named_colour(self):
        from angelo_agent import bake_maps_encode
        linear, hexes = naming.id_colours(["Paint", "Rubber", "Steel"])
        for name, colour in linear.items():
            stored = bake_maps_encode.srgb_encode(numpy.asarray(colour, dtype=numpy.float32))
            codes = tuple(int(round(float(value) * 255)) for value in stored)
            self.assertEqual("#%02X%02X%02X" % codes, hexes[name])


if __name__ == "__main__":
    unittest.main()
