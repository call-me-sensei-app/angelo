# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decals from a person's own pictures without Blender (doc/angelo/decals.rst, "Your own pictures").

Covered on pictures drawn here, of kinds and sizes chosen to differ (none is a fixture the code was tuned on): the
AUTO mask (transparency a picture uses, ink on paper, light on black, a photograph, a mid-grey background, an opaque
picture with an unused alpha channel, a linear float picture) and its levels; normal-map recognition; a relief's
normal map; one pixel density for a batch and its fit to the host; the reading-order layout of a set; the placement
description with pictures (sets, refusals, copies); the agent declaration's picture parameters; the photo drop
card's Use as decals row; the Decals card's Your Pictures group. ``test_blender_decal_pictures.py`` proves them in Blender.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import decal_ops as ops, decal_sources as src, decal_spec as spec  # noqa: E402
from angelo_agent import photo_drop_choices as choices  # noqa: E402

RNG = np.random.default_rng(7)


def canvas(width, height, rgb, alpha=1.0):
    rgba = np.empty((height, width, 4), dtype=np.float32)
    rgba[..., :3] = rgb
    rgba[..., 3] = alpha
    return rgba


def disc(width, height, radius, centre=(0.5, 0.5)):
    y, x = np.mgrid[0:height, 0:width]
    return np.hypot(x / width - centre[0], y / height - centre[1]) < radius


def picture_item(name, use="COLOR", mask="ALPHA", pixels=(512, 256)):
    return spec.Item("image:" + name, src.KIND_OF_USE[use], name, (), pixels[0] / pixels[1], image=name, use=use,
                     mask=mask, pixels=pixels, preset="PAINT" if use == "MASK" else "")


class Detect(unittest.TestCase):
    def test_used_transparency_is_the_mask(self):
        logo = canvas(64, 48, (0.9, 0.2, 0.1), 0.0)
        logo[disc(64, 48, 0.3)] = (0.9, 0.2, 0.1, 1.0)
        self.assertEqual(src.detect(logo)[0], "ALPHA")

    def test_ink_on_paper_shows_its_dark_parts_through_measured_levels(self):
        paper = canvas(60, 40, 0.88) + RNG.normal(0, 0.01, (40, 60, 4)).astype(np.float32)
        paper[..., 3] = 1.0
        paper[12:28, 10:50, :3] = 0.08   # A dark stroke, off the border.
        mask, (low, high) = src.detect(paper)
        self.assertEqual(mask, "DARK")
        self.assertLess(low, 0.35)
        self.assertTrue(0.7 < high < float(src.tone(np.array([0.88] * 3))), high)   # The paper maps fully clear.

    def test_light_on_black_shows_its_light_parts(self):
        night = canvas(40, 70, 0.03)
        night[disc(40, 70, 0.25)] = (0.95, 0.95, 0.6, 1.0)
        mask, (low, high) = src.detect(night)
        self.assertEqual(mask, "LUMINANCE")
        self.assertTrue(0.03 < low < high <= 1.0)

    def test_a_photograph_shows_whole(self):
        photo = np.clip(RNG.random((50, 50, 4)), 0, 1).astype(np.float32)
        photo[..., 3] = 1.0
        self.assertEqual(src.detect(photo), ("NONE", (0.0, 1.0)))

    def test_a_plain_mid_grey_background_is_not_taken_for_paper_or_night(self):
        grey = canvas(32, 32, 0.2)   # Linear 0.2 is a mid grey on screen.
        grey[8:24, 8:24, :3] = 0.01
        self.assertEqual(src.detect(grey)[0], "NONE")

    def test_a_flat_swatch_shows_whole(self):   # Review r1: nothing stands out from its border, so nothing is ink.
        for value in (0.95, 0.002, 0.4):
            self.assertEqual(src.detect(canvas(40, 24, value))[0], "NONE", value)

    def test_an_unused_alpha_channel_is_not_the_mask(self):
        sheet = canvas(48, 48, 0.97, 1.0)
        sheet[20:28, 4:44, :3] = 0.2
        self.assertEqual(src.detect(sheet)[0], "DARK")

    def test_one_tone_for_detection_previews_and_the_material(self):
        # Clamped per channel, display tone, Rec. 709 (review r1: an HDR red no longer counts twice).
        self.assertAlmostEqual(float(src.tone(np.array([4.0, 0.0, 0.0]))), 0.2126, places=4)
        self.assertAlmostEqual(float(src.tone(np.array([-1.0, 1.0, 0.0]))), 0.7152, places=4)
        self.assertAlmostEqual(float(src.tone(np.array([0.5] * 3))), 0.5 ** (1 / 2.2), places=4)
        encoded = np.array([0.0, 0.04045, 0.5, 1.0], dtype=np.float32)
        self.assertTrue(np.allclose(src.srgb_to_linear(encoded), [0.0, 0.0031308, 0.21404, 1.0], atol=1e-5))


class Reading(unittest.TestCase):   # Review r2: the colour the Image Texture gives, and the live buffer's average.
    def test_premultiplied_colour_is_divided_by_alpha_before_tone(self):
        stored = np.array([[[0.5, 0.5, 0.5, 0.5], [0.0, 0.0, 0.0, 0.0]]], dtype=np.float32)
        colour = src.to_scene(stored, "linear", premul=True)
        self.assertTrue(np.allclose(colour[0, 0], (1.0, 1.0, 1.0, 0.5)))   # Half-transparent white, as EEVEE sees it.
        self.assertTrue(np.allclose(colour[0, 1], 0.0))
        self.assertTrue(np.allclose(src.to_scene(stored, "linear")[0, 0, :3], 0.5))
        self.assertAlmostEqual(float(src.to_scene(np.full((1, 1, 4), 0.5, np.float32), "srgb")[0, 0, 0]), 0.21404, 4)

    def test_shrink_averages_whole_blocks(self):
        pixels = np.arange(4 * 6 * 4, dtype=np.float32).reshape(4, 6, 4)
        small = src.shrink(pixels, (3, 2))
        self.assertEqual(small.shape, (2, 3, 4))
        self.assertTrue(np.allclose(small[0, 0], pixels[0:2, 0:2].mean(axis=(0, 1))))
        self.assertTrue(np.allclose(src.shrink(pixels, (6, 4)), pixels))


class NormalMaps(unittest.TestCase):
    def test_normal_maps_are_recognised(self):
        flat = canvas(32, 32, (0.5, 0.5, 1.0))
        bumpy = src.relief_normals(np.dstack([RNG.random((32, 32))] * 3 + [np.ones((32, 32))]))
        self.assertTrue(src.looks_normal(flat))
        self.assertTrue(src.looks_normal(bumpy))

    def test_a_steep_normal_map_is_recognised(self):
        slope = np.tile(np.sin(np.linspace(0, 12 * np.pi, 96)) * 2.5, (40, 1))   # Up to about 68 degrees.
        normal = np.dstack((-slope, np.zeros_like(slope), np.ones_like(slope)))
        normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
        picture = np.dstack((np.round((normal * 0.5 + 0.5) * 255) / 255, np.ones(slope.shape)))
        self.assertTrue(src.looks_normal(picture))

    def test_other_pictures_are_not(self):
        for rgb in ((0.5, 0.5, 0.5), (0.2, 0.3, 0.9), (0.9, 0.1, 0.1), (0.95, 0.95, 0.95)):
            self.assertFalse(src.looks_normal(canvas(16, 16, rgb)), rgb)
        photo = RNG.random((24, 24, 4)).astype(np.float32)
        self.assertFalse(src.looks_normal(photo))
        self.assertFalse(src.looks_normal(canvas(16, 16, (0.5, 0.5, 1.0), alpha=0.0)))   # Nothing covered.

    def test_normal_maps_with_padding_averaging_or_signs_are_recognised(self):   # Review r1.
        slope = np.tile(np.sin(np.linspace(0, 4 * np.pi, 64)) * 0.8, (64, 1))
        normal = np.dstack((-slope, np.zeros_like(slope), np.ones_like(slope)))
        normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
        encoded = np.dstack((normal * 0.5 + 0.5, np.ones(slope.shape)))
        padded = np.zeros((96, 96, 4))
        padded[16:80, 16:80] = encoded           # Transparent padding round a normal map.
        averaged = encoded.copy()
        averaged[..., :3] = (normal * 0.7) * 0.5 + 0.5   # Vectors shortened as a scaled copy averages them.
        signed = np.dstack((normal, np.ones(slope.shape)))   # A float map holding the vectors themselves.
        for picture in (padded, averaged, signed):
            self.assertTrue(src.looks_normal(picture))

    def test_a_relief_one_pixel_across_is_flat(self):   # Review r1: np.gradient raised on a singleton axis.
        for shape in ((1, 40), (40, 1), (1, 1)):
            picture = np.dstack([RNG.random(shape)] * 3 + [np.ones(shape)]).astype(np.float32)
            normals = src.relief_normals(picture)
            self.assertEqual(normals.shape[:2], shape)
            self.assertTrue(np.isfinite(normals).all())

    def test_relief_normals_are_unit_flat_where_level_and_face_away_from_the_rise(self):
        width, height = 80, 40
        ramp = np.tile(np.clip((np.arange(width) - 30) / 20, 0, 1), (height, 1))
        picture = np.dstack([ramp] * 3 + [np.ones((height, width))]).astype(np.float32)
        normals = src.relief_normals(picture)[..., :3] * 2 - 1
        self.assertTrue(np.allclose(np.linalg.norm(normals, axis=-1), 1.0, atol=1e-4))
        self.assertTrue(np.allclose(normals[:, :20], (0, 0, 1), atol=1e-6))
        self.assertTrue(np.all(normals[:, 35:45, 0] < -0.01))   # Light is high: the slope rising in x faces -x.

    def test_transparent_parts_are_flat_and_keep_their_alpha(self):
        picture = canvas(30, 30, 1.0, 0.0)
        picture[disc(30, 30, 0.2)] = (1, 1, 1, 1)
        normals = src.relief_normals(picture)
        self.assertTrue(np.array_equal(normals[..., 3], picture[..., 3]))
        self.assertTrue(np.allclose(normals[:3, :3, :3], (0.5, 0.5, 1.0)))

    def test_relief_resolution_keeps_shape_under_its_cap(self):
        self.assertEqual(src.relief_resolution(640, 480), (640, 480))
        width, height = src.relief_resolution(8000, 2000)
        self.assertEqual(max(width, height), src.MAX_RELIEF_PIXELS)
        self.assertAlmostEqual(width / height, 4.0, places=2)


class Sizes(unittest.TestCase):
    def test_a_batch_keeps_one_pixel_density(self):
        pixels = [(1024, 512), (256, 256), (300, 900)]
        for diagonal in (0.3, 2.0, 45.0):
            sizes = src.natural_sizes(pixels, diagonal)
            densities = {round(p[0] / s[0], 6) for p, s in zip(pixels, sizes)} | \
                {round(p[1] / s[1], 6) for p, s in zip(pixels, sizes)}
            self.assertEqual(len(densities), 1, (diagonal, densities))
            self.assertAlmostEqual(max(sizes[0]), src.REFERENCE_SHARE * diagonal, places=9)

    def test_a_batch_fits_the_host(self):
        diagonal = 1.7
        huge = src.natural_sizes([(16000, 9000), (2000, 2000)], diagonal)
        self.assertAlmostEqual(max(max(s) for s in huge), src.LARGEST * diagonal)
        tiny = src.natural_sizes([(24, 24), (64, 32)], diagonal)
        self.assertAlmostEqual(min(max(s) for s in tiny), src.SMALLEST * diagonal)
        self.assertLessEqual(max(max(s) for s in tiny), src.LARGEST * diagonal + 1e-12)

    def test_a_given_density_is_kept_as_is(self):
        self.assertEqual(src.natural_sizes([(500, 250)], 3.0, density=1000.0), [(0.5, 0.25)])

    def test_fit_keeps_shape(self):
        for size, box, expected in (((2.0, 1.0), (0.5, 0.5), (0.5, 0.25)), ((1.0, 3.0), (0.5, 0.6), (0.2, 0.6))):
            self.assertTrue(np.allclose(src.fit(size, box), expected), (size, box))


class SetLayout(unittest.TestCase):
    def test_a_row_is_centred_with_no_overlap(self):
        sizes = [(0.3, 0.1), (0.1, 0.1), (0.2, 0.4)]
        centres = src.set_offsets(sizes, 1, offset=(1.0, -0.5))
        lefts = [u - w / 2 for (u, _), (w, _) in zip(centres, sizes)]
        rights = [u + w / 2 for (u, _), (w, _) in zip(centres, sizes)]
        self.assertTrue(all(rights[k] < lefts[k + 1] for k in range(len(sizes) - 1)))
        self.assertAlmostEqual((lefts[0] + rights[-1]) / 2, 1.0)
        self.assertTrue(all(v == -0.5 for _, v in centres))

    def test_rows_read_from_the_top_and_split_evenly(self):
        sizes = [(0.1, 0.1)] * 5
        centres = src.set_offsets(sizes, 2)
        rows = sorted({round(v, 9) for _, v in centres}, reverse=True)
        self.assertEqual(len(rows), 2)
        self.assertEqual([round(v, 9) for _, v in centres], [rows[0]] * 3 + [rows[1]] * 2)
        self.assertAlmostEqual(sum(rows) / 2, 0.0)

    def test_exactly_the_rows_asked_for(self):   # Review r1: six in four rows made three.
        for count, rows in ((6, 4), (5, 2), (7, 7), (3, 1), (10, 3)):
            centres = src.set_offsets([(0.1, 0.1)] * count, rows)
            self.assertEqual(len({round(v, 9) for _, v in centres}), rows, (count, rows))

    def test_a_default_set_fits_its_host(self):
        sizes = src.natural_sizes([(4096, 4096)] * 4, 1.0)
        offsets = src.set_offsets(sizes, 1)
        fitted, placed = src.fit_set(sizes, offsets, 1.0)
        left = min(u - w / 2 for (u, _), (w, _) in zip(placed, fitted))
        right = max(u + w / 2 for (u, _), (w, _) in zip(placed, fitted))
        self.assertAlmostEqual(right - left, src.FIT_SHARE)
        density = {round(4096 / w, 6) for w, _ in fitted}
        self.assertEqual(len(density), 1)   # Still one pixel density.
        small = src.natural_sizes([(256, 256)] * 2, 1.0)
        self.assertEqual(src.fit_set(small, src.set_offsets(small, 1), 1.0)[0], small)   # Fits already: unchanged.
        self.assertEqual([src.auto_rows(n) for n in (1, 2, 4, 5, 9, 12)], [1, 1, 2, 2, 3, 3])

    def test_spacing_is_centre_to_centre(self):
        centres = src.set_offsets([(0.1, 0.1), (0.4, 0.2), (0.2, 0.1)], 1, spacing=(0.5, 0.0))
        self.assertEqual([round(u, 9) for u, _ in centres], [-0.5, 0.0, 0.5])


class Description(unittest.TestCase):
    def own(self, name, use, mask):
        if name not in ("logo", "badge", "scan"):
            return None
        wrong = src.check_choice("COLOR" if use == "AUTO" else use, mask)
        if wrong:
            raise spec.Refused(wrong)
        return picture_item(name, "COLOR" if use == "AUTO" else use, "ALPHA" if mask == "AUTO" else mask)

    def test_one_picture_is_copied_and_a_set_is_one_each(self):
        one = spec.validate({"images": ["logo"], "columns": 3, "rows": 2}, own=self.own)
        self.assertEqual((one["item"].image, spec.copies(one)), ("logo", 6))
        many = spec.validate({"images": ["logo", "badge", "scan"], "rows": 2}, own=self.own)
        self.assertEqual([item.image for item in many["items"]], ["logo", "badge", "scan"])
        self.assertEqual(spec.copies(many), 3)

    def test_refusals_name_the_first_thing_wrong(self):
        cases = [({"images": ["nope"]}, "no image named 'nope'"),
                 ({"images": "logo"}, "images must be a list"),
                 ({"images": ["logo", "badge"], "columns": 2}, "columns copies one picture"),
                 ({"images": ["logo", "badge"], "rows": 3}, "rows 3 is more than"),
                 ({"images": ["logo"], "use": "RELIEF", "mask": "DARK"}, "masked by ALPHA or NONE"),
                 ({"images": ["logo"], "use": "PAINT"}, "use must be one of"),
                 ({"images": ["logo"], "mask": "EDGES"}, "mask must be one of"),
                 ({"images": ["logo"], "density": -1}, "density must be"),
                 ({"images": ["logo", "badge"], "material": "Steel"}, "material applies to material decals"),
                 ({"images": ["x"] * (spec.MAX_IMAGES + 1)}, "more than %d in one set" % spec.MAX_IMAGES)]
        for given, expected in cases:
            with self.assertRaises(spec.Refused, msg=given) as raised:
                spec.validate(given, own=self.own)
            self.assertIn(expected, str(raised.exception), given)
        with self.assertRaises(spec.Refused):
            spec.validate({"images": ["logo"]})   # No resolver: outside Blender.

    def test_a_mask_picture_takes_a_material(self):
        full = spec.validate({"images": ["scan"], "use": "MASK", "mask": "DARK", "material": "Rust"}, own=self.own)
        self.assertEqual((full["item"].kind, full["item"].preset), ("MATERIAL", "PAINT"))

    def test_library_placements_are_unchanged(self):
        full = spec.validate({"decal": "rivet", "columns": 4})
        self.assertEqual((full["item"].id, full["items"], spec.copies(full)), ("rivet", [spec.BY_ID["rivet"]], 4))

    def test_default_size_of_a_picture_follows_its_pixels(self):
        wide, tall = picture_item("a", pixels=(2048, 512)), picture_item("b", pixels=(256, 1024))
        self.assertAlmostEqual(spec.default_size(wide, 2.0)[0] / spec.default_size(wide, 2.0)[1], 4.0)
        self.assertAlmostEqual(spec.default_size(tall, 2.0)[1], src.REFERENCE_SHARE * 2.0)
        self.assertEqual(spec.default_size(spec.BY_ID["rivet"], 2.0), [0.2, 0.2])

    def test_choices_are_checked_together(self):
        self.assertEqual(src.check_choice("COLOR", "DARK"), "")
        self.assertIn("masked by", src.check_choice("NORMAL_MAP", "LUMINANCE"))
        self.assertEqual(src.resolve_mask("AUTO", "RELIEF", "DARK", False), "NONE")
        self.assertEqual(src.resolve_mask("AUTO", "NORMAL_MAP", "ALPHA", True), "ALPHA")
        self.assertEqual(src.resolve_mask("AUTO", "COLOR", "DARK", False), "DARK")
        self.assertEqual(src.resolve_mask("LUMINANCE", "MASK", "DARK", False), "LUMINANCE")


class Declaration(unittest.TestCase):
    def test_picture_parameters_reach_the_description(self):
        given = dict(ops.PARAMETERS_DEFAULTS, images=["logo", "badge"], use="RELIEF", mask="NONE", density=800.0)
        description = ops.to_spec(given)
        self.assertEqual((description["images"], description["use"], description["mask"], description["density"]),
                         (["logo", "badge"], "RELIEF", "NONE", 800.0))
        self.assertEqual(ops.to_spec(ops.PARAMETERS_DEFAULTS)["images"], [])

    def test_schema_enums_are_the_choices(self):
        properties = ops.PARAMETERS["properties"]
        self.assertEqual(properties["use"]["enum"], ["AUTO"] + list(src.USES))
        self.assertEqual(properties["mask"]["enum"], list(src.MASKS))
        self.assertIn("images", ops.WRAPPED_OPS[0]["levers"])

    def test_a_set_counts_one_decal_a_picture(self):
        after = {"host": {}, "decals": []}
        checks = ops.placement_checks({"images": ["a", "b", "c"], "rows": 2}, {"host": {}}, after)
        self.assertEqual(checks[1]["detail"], "0 of 3 decal(s) placed")
        checks = ops.placement_checks({"images": ["a"], "columns": 2, "rows": 2}, {"host": {}}, after)
        self.assertEqual(checks[1]["detail"], "0 of 4 decal(s) placed")


class PhotoDrop(unittest.TestCase):
    def facts(self, **given):
        return choices.Facts(name="logo.png", model_photo=True, **given)

    def test_use_as_decals_sits_before_add_as_a_picture(self):
        rows = choices.rows(self.facts(decal_target="Crate"))
        self.assertEqual([r.action for r in rows][-2:], [choices.DECAL, choices.PICTURE])

    def test_a_partial_placement_warns_and_keeps_the_row_done(self):   # Review r2: no second placement.
        from types import SimpleNamespace
        from angelo_agent.photo_drop_card import PhotoDropCard
        runs = []

        def run(action, card):
            runs.append(action)
            card.warning = "Placed 1 of 2 pictures"
        card = PhotoDropCard(self.facts(decal_target="Crate"), (300, 200), run, count=2, area=1)
        closed = []
        host = SimpleNamespace(close=lambda how="done": closed.append(how), redraw=lambda: None)
        card.act(choices.DECAL, None, host)
        card.act(choices.DECAL, None, host)
        self.assertEqual((runs, closed, card.warning, card.consumed), ([choices.DECAL], [], "Placed 1 of 2 pictures",
                                                                         {choices.DECAL}))

    def test_the_row_says_what_it_does_or_why_not(self):
        def row(**given):
            return next(r for r in choices.rows(self.facts(**given)) if r.action == choices.DECAL)
        self.assertEqual((row(decal_target="Crate").subtitle, row(decal_target="Crate").fields),
                         (choices.DECAL_ON, (("object", "Crate"),)))
        self.assertEqual(row(decal_target="Crate", several=True).subtitle, choices.DECALS_ON)
        self.assertEqual((row().enabled, row().subtitle), (False, choices.NO_DECAL_TARGET))
        self.assertEqual((row(decal_target="Crate", decal_photo=False).enabled,
                          row(decal_target="Crate", decal_photo=False).subtitle), (False, choices.NOT_A_DECAL_PICTURE))


class _Host:
    def __init__(self):
        self.closed, self.redraws = [], 0

    def close(self, how):
        self.closed.append(how)

    def redraw(self):
        self.redraws += 1


class _Pictures:
    def __init__(self, names):
        self.chosen = {"image:" + n: ("COLOR", "AUTO") for n in names}
        self.added, self.placed, self.result = 0, [], ("placed", "")

    def listed(self):
        return [(picture_item(i[6:], use, "ALPHA" if mask == "AUTO" else mask), mask)
                for i, (use, mask) in self.chosen.items()]

    def choose(self, item_id, use, mask):
        self.chosen[item_id] = (use, mask)
        return self.listed()

    def painter(self, item):
        return ("painter", item.use, item.mask)

    def remove(self, item_id):
        del self.chosen[item_id]
        return self.listed()

    def add(self):
        self.added += 1

    def place_all(self, host):
        self.placed.append(host)
        return self.result


class Card(unittest.TestCase):
    def card(self, names=("logo", "badge"), start=""):
        from angelo_agent import decal_card
        placed = []
        card = decal_card.DecalCard("Crate", 0, False, lambda item, *_: placed.append(item), *[lambda *a: None] * 2,
                                    pictures=_Pictures(names), start=start)
        card.opened(None)
        return card, placed

    def test_yours_lists_the_pictures_and_places_the_chosen_one(self):
        card, placed = self.card()
        host = _Host()
        card.act("group", "OWN", host)
        self.assertEqual([item.id for item in card.items()], ["image:logo", "image:badge"])
        self.assertEqual(card.item, "image:logo")
        card.act("pick", "image:badge", host)
        card.act("place", None, host)
        self.assertEqual((placed, host.closed), (["image:badge"], ["done"]))

    def test_a_relief_choice_drops_a_mask_it_cannot_take(self):
        card, _ = self.card(start="image:badge")
        host = _Host()
        self.assertEqual((card.group, card.item), ("OWN", "image:badge"))
        card.act("mask", "DARK", host)
        self.assertEqual(card._pictures.chosen["image:badge"], ("COLOR", "DARK"))
        card.act("use", "RELIEF", host)
        self.assertEqual(card._pictures.chosen["image:badge"], ("RELIEF", "AUTO"))
        self.assertEqual(card.painters["image:badge"], ("painter", "RELIEF", "ALPHA"))

    def test_place_all_says_what_happened(self):   # Review r1: misses were dropped silently.
        for result, closed, error, warning in ((("partly", "Placed 2 of 3"), [], "", "Placed 2 of 3"),
                                               (("refused", "No decal found a surface"), [], "No decal found a surface",
                                                "")):
            card, _ = self.card()
            card._pictures.result = result
            host = _Host()
            card.act("group", "OWN", host)
            card.act("place_all", None, host)
            self.assertEqual((host.closed, card.error, card.warning), (closed, error, warning))

    def test_the_library_pages_never_read_the_pictures(self):   # Review r1: tiles only when Your Pictures shows.
        card, _ = self.card()
        self.assertEqual((card.own, [k for k in card.painters if k.startswith("image:")]), ([], []))
        card.act("group", "OWN", _Host())
        self.assertEqual(len(card.own), 2)

    def test_add_and_place_all(self):
        card, _ = self.card()
        host = _Host()
        card.act("group", "OWN", host)
        card.act("place_all", None, host)
        card.act("add_pictures", None, _Host())
        self.assertEqual((card._pictures.placed, host.closed, card._pictures.added), (["Crate"], ["done"], 1))

    def test_yours_lays_out_its_controls(self):
        from angelo_agent import card_kit as kit
        from test_native_photo_drop import FakeView
        card, _ = self.card(start="image:logo")
        actions = {hit[1] for hit in card.layout(FakeView(), 1600, 900, 1.0, kit.UiState()).hits}
        self.assertTrue({"pick", "use", "mask_open", "add_pictures", "remove_picture", "place_all", "place"} <= actions,
                        actions)
        card.act("use", "NORMAL_MAP", _Host())
        card.select_open = True
        options = {hit[2] for hit in card.layout(FakeView(), 1600, 900, 1.0, kit.UiState()).hits if hit[1] == "mask"}
        self.assertEqual(options, {"AUTO", "ALPHA", "NONE"})   # A normal map takes no tone mask.
        empty, _ = self.card(names=())
        empty.act("group", "OWN", _Host())
        actions = {hit[1] for hit in empty.layout(FakeView(), 1600, 900, 1.0, kit.UiState()).hits}
        self.assertIn("add_pictures", actions)
        self.assertFalse({"place_all", "use", "mask_open", "remove_picture"} & actions)

    def test_remove_picture_takes_the_chosen_one_off_and_chooses_its_neighbour(self):
        card, _ = self.card(names=("logo", "badge", "scan"), start="image:badge")
        card.act("remove_picture", None, _Host())
        self.assertEqual(([item.id for item in card.items()], card.item), (["image:logo", "image:scan"], "image:scan"))
        card.act("remove_picture", None, _Host())
        card.act("remove_picture", None, _Host())
        self.assertEqual((card.items(), card.item), ([], ""))
        card.act("remove_picture", None, _Host())   # Nothing chosen: nothing happens.

    def test_a_missing_picture_is_listed_removable_and_never_placed(self):   # Review r2.
        card, placed = self.card(names=("logo",), start="image:logo")
        card.own = [(spec.Item("image:gone", "IMAGE", "gone.png", (), image="gone.png", image_key="gone",
                               missing=True), "AUTO")] + card.own
        card._pictures.chosen["image:gone"] = ("COLOR", "AUTO")
        host = _Host()
        for action, value in (("pick", "image:gone"), ("place", None), ("use", "RELIEF")):
            card.act(action, value, host)
        self.assertEqual((placed, host.closed, card._pictures.chosen["image:gone"]), ([], [], ("COLOR", "AUTO")))
        card.act("remove_picture", None, host)
        self.assertNotIn("image:gone", card._pictures.chosen)

    def test_an_empty_yours_group_chooses_nothing_and_places_nothing(self):
        card, placed = self.card(names=())
        host = _Host()
        card.act("group", "OWN", host)
        self.assertEqual((card.items(), card.item, card.chosen()), ([], "", None))
        card.act("place", None, host)
        self.assertEqual((placed, host.closed), ([], []))
        card.act("group", "IMAGE", host)
        self.assertEqual(card.item, "hazard_stripes")


if __name__ == "__main__":
    unittest.main()
