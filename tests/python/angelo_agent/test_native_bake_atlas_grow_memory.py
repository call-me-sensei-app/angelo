# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake Maps admission counts an atlas's growth into its margin at what ``bake_maps_atlas.grow`` really uses (W-19).

Measured here with tracemalloc (numpy's buffers are traced), on the fills that cost most (a sparse 2% fill, the
largest growth) and on held-out ones (stripes, a one-texel checkerboard, a rectangular tile), at small and large
margins: one ``grow`` call's workspace stays within ``GROW_TEXEL_BYTES`` a tile texel, its result is two int64 arrays
per grown texel, and applying it within ``GROW_APPLY_COMPONENT_BYTES`` a grown component. The constants also stay
close to the worst case measured, so a texture set that fits is not refused for a margin it never needs.
``measure_atlas_grow.py`` measures the full grid (up to 4096x1024 tiles); ``bake_maps_facts._atlas_storage`` uses the
constants (test_native_bake_light_node_start pins that sum).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib.util
import tracemalloc
import unittest
from pathlib import Path

import numpy

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "bake_maps_atlas_measured", ROOT / "scripts/addons_core/angelo_agent/bake_maps_atlas.py")
atlas = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(atlas)   # Needs numpy only at import.


def fill(name, height, width):
    filled = numpy.zeros((height, width), dtype=bool)
    if name == "sparse":
        filled[:] = numpy.random.default_rng(7).random((height, width)) < 0.02
    elif name == "stripes":
        for row in range(0, height, 12):
            filled[row:row + 3] = True
    elif name == "checker":
        filled[::2, ::2] = True
        filled[1::2, 1::2] = True
    elif name == "diamonds":   # Review r34: radius-2 diamonds tiling the tile, most texels grown on the last step.
        rows, cols = numpy.indices((height, width))
        filled[:] = (cols + 5 * rows) % 13 == 0
    elif name == "stripes21":   # Review r36: two rows filled, one empty (two thirds of the texels frontier).
        filled[:] = True
        filled[2::3] = False
    elif name == "holes":   # Review r36: one texel in five unfilled, each filled one beside a hole (the most frontier).
        rows, cols = numpy.indices((height, width))
        filled[:] = (rows + 2 * cols) % 5 != 0
    elif name == "cols110":   # Review r37: columns two filled, one empty (thin tiles: the border is as large as it).
        filled[:] = True
        filled[:, 2::3] = False
    elif name == "onehole":   # Review r37: everything filled but one texel.
        filled[:] = True
        filled[height // 2, width // 2] = False
    return filled


def measure(height, width, margin, name, components=4):
    """``(workspace, kept, grown, apply, retained)`` bytes: one grow call's transient peak beyond its result, the
    result, the texels it grew, the peak of applying it to a float32 array of ``components``, and what the call left
    allocated (its result and anything that result keeps alive)."""
    filled = fill(name, height, width)
    values = numpy.zeros((height, width, components), dtype=numpy.float32)
    tracemalloc.start()
    try:
        base = tracemalloc.get_traced_memory()[0]
        source = atlas.grow(filled, margin)
        current, peak = tracemalloc.get_traced_memory()
        peak -= base
        retained = current - base
        targets, origins = source
        kept = targets.nbytes + origins.nbytes
        tracemalloc.reset_peak()
        base = tracemalloc.get_traced_memory()[0]
        flat = values.reshape(-1, components)
        flat[targets] = flat[origins]
        apply = tracemalloc.get_traced_memory()[1] - base
    finally:
        tracemalloc.stop()
    return peak - kept, kept, targets.size, apply, retained


class GrowMemoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # NumPy keeps small caches from its first calls (ufunc dispatch): made here, never counted as retained.
        atlas.grow(fill("sparse", 64, 64), 2)
    CASES = [(512, 512, margin, name) for margin in (1, 8, 32) for name in ("sparse", "stripes", "checker")]
    CASES += [(384, 768, 7, "sparse"), (384, 768, 24, "stripes")]   # Held out: a rectangular tile.
    CASES += [(512, 512, 2, "diamonds"), (390, 650, 2, "diamonds")]   # Review r34's adversarial fill.
    # Review r35 S4: tiles whose arrays stay under NumPy's 256 KiB temporary-elision threshold, so a temporary an
    # expression makes counts here on every platform, as it does on a build that never elides (Windows).
    CASES += [(96, 96, 32, "sparse"), (160, 128, 7, "diamonds"), (96, 96, 2, "checker"), (176, 176, 1, "stripes")]
    # Review r36: fills with more frontier than the checkerboard, small (no elision) and large.
    CASES += [(96, 96, 2, "holes"), (512, 512, 3, "holes"), (160, 128, 1, "stripes21"), (384, 768, 4, "stripes21")]
    # Review r37: tiles one texel (or two) thin, where the crop's border is as large as the tile.
    CASES += [(1, 3000, 1, "cols110"), (1, 4096, 2, "onehole"), (2, 3000, 1, "cols110"), (3000, 1, 1, "stripes21"),
              (4096, 1, 3, "onehole")]

    def test_the_counted_bytes_bound_what_growing_uses_and_stay_close_to_it(self):
        worst = 0.0
        for height, width, margin, name in self.CASES:
            with self.subTest(size=(width, height), margin=margin, fill=name):
                workspace, kept, grown, apply, retained = measure(height, width, margin, name)
                tile = height * width
                self.assertGreater(grown, 0)
                self.assertLessEqual(workspace, atlas.grow_workspace_bytes(height, width))
                self.assertEqual(kept, 2 * 8 * grown)   # int64 targets and origins, cached until the last key.
                # Review r36 S1: and nothing more stays allocated (a view of a larger buffer would keep all of it).
                self.assertLessEqual(retained, kept + 1024)
                # What bake_maps_facts reserves for applying (per tile texel and component); the per-grown constant
                # itself only where enough texels grow for NumPy's fixed overhead not to dominate.
                self.assertLessEqual(apply, atlas.GROW_APPLY_COMPONENT_BYTES * 4 * tile)
                if grown >= 1000:
                    self.assertLessEqual(apply, atlas.GROW_APPLY_COMPONENT_BYTES * 4 * grown)
                if min(height, width) > 2:   # The per-texel constant's own margin, on tiles the border doesn't fill.
                    worst = max(worst, workspace / tile)
        # Within 1.5x of the worst measured: the margin is a stated allowance, not a guess.
        self.assertGreaterEqual(worst * 1.5, atlas.GROW_TEXEL_BYTES)

    def test_the_whole_growth_phase_stays_within_its_reservation(self):
        # Atlas.result for one array key on one tile: the mask's hashed copy, grow, its cached result and applying
        # it, against what bake_maps_facts._atlas_storage reserves for that phase (cache + the larger of a grow's
        # workspace, the apply copy and the mask copy). Review r34's adversarial fill and the costliest sampled one.
        for height, width, margin, name in ((512, 512, 2, "diamonds"), (512, 512, 32, "sparse"),
                                            (384, 768, 24, "stripes")):
            with self.subTest(size=(width, height), margin=margin, fill=name):
                set_ = atlas.Atlas("Set", ["Base Color"], [], (width, height), margin, {}, {"K": 3}, {})
                _acc, filled = set_._acc("K", 1001, 3)
                filled[:] = fill(name, height, width)
                tile = height * width
                reserved = tile * 1 * 2 * 8 + max(atlas.grow_workspace_bytes(height, width),
                                                   tile * 3 * atlas.GROW_APPLY_COMPONENT_BYTES, tile)
                tracemalloc.start()
                try:
                    base = tracemalloc.get_traced_memory()[0]
                    sums, _facts = set_.result()
                    peak = tracemalloc.get_traced_memory()[1] - base
                finally:
                    tracemalloc.stop()
                self.assertTrue(sums["K"])
                self.assertLessEqual(peak, reserved)

    def test_no_margin_grows_nothing(self):
        self.assertIsNone(atlas.grow(fill("sparse", 64, 64), 0))


if __name__ == "__main__":
    unittest.main()
