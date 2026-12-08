# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Ambient Occlusion and Bevel nodes' samples reach Cycles' branched sequence indexing, read from the sources.

Under the blue-noise patterns each pixel owns a section of one shared sample sequence. The two nodes take several
samples within one path sample, and Blender indexed them ``sample * num_branches + branch`` inside the pixel's
section, which ran into the neighbouring pixels' sections: neighbouring texels traced the same rays and their noise
correlated (doc/angelo/render_engines.rst, "Ambient Occlusion and Bevel node samples"). The index arithmetic is
unit-tested in intern/cycles/test/kernel_sample_branched_index_test.cpp. This file pins the wiring those tests
cannot see: the nodes' calls go through ``path_branched_rng_*``, which hand the path sample, the branch and the
branch count to ``path_rng_branched_*`` (never a pre-multiplied sample), which use the branched indexing for every
pattern but Tabulated Sobol; and the new header ships with the kernel sources that GPU runtime compiles read.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
KERNEL = "intern/cycles/kernel"


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def body(text, signature):
    match = re.search(re.escape(signature) + r".*?\n\}", text, re.S)
    assert match, signature
    return match.group(0)


def code(text):
    """``text`` without comments, whitespace collapsed."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\n]*", " ", text)
    return re.sub(r"\s+", " ", text)


class BranchedSamplingWiringTest(unittest.TestCase):
    def test_the_nodes_take_their_samples_through_the_branched_calls(self):
        ao = code(body(read(KERNEL + "/svm/ao.h"), "ccl_device float svm_ao("))
        self.assertIn("path_branched_rng_2D( kg, &rng_state, sample, num_samples, PRNG_SURFACE_AO)", ao)
        bevel = code(body(read(KERNEL + "/svm/bevel.h"), "ccl_device float3 svm_bevel("))
        self.assertIn("path_branched_rng_2D( kg, &rng_state, sample, num_samples, PRNG_SURFACE_BEVEL)", bevel)

    def test_path_state_hands_the_branch_to_the_branched_indexing(self):
        state = read(KERNEL + "/integrator/path_state.h")
        for d in ("1D", "2D", "3D"):
            with self.subTest(dimensions=d):
                function = code(body(state, "path_branched_rng_%s(KernelGlobals kg," % d))
                self.assertIn("return path_rng_branched_%s(kg, rng_state->rng_pixel, rng_state->sample, branch, "
                              "num_branches, rng_state->rng_offset + dimension);" % d, function)
                self.assertNotIn("sample * num_branches", function,
                                 "a pre-multiplied sample index runs into the neighbouring pixels' sections")

    def test_every_pattern_but_tabulated_sobol_uses_the_branched_sections(self):
        pattern = read(KERNEL + "/sample/pattern.h")
        self.assertIn('#include "kernel/sample/branched_index.h"', pattern)
        indexing = code(body(pattern, "ccl_device_forceinline uint3 blue_noise_branched_indexing("))
        self.assertIn("return sobol_branched_sequence_index(kernel_data.integrator.sampling_pattern, "
                      "kernel_data.integrator.blue_noise_sequence_length, pixel_index, sample, branch, "
                      "num_branches);", indexing)
        for d in ("1D", "2D", "3D"):
            with self.subTest(dimensions=d):
                function = code(body(pattern, "path_rng_branched_%s(KernelGlobals kg," % d))
                tabulated = function.index("SAMPLING_PATTERN_TABULATED_SOBOL")
                branched = function.index("blue_noise_branched_indexing(kg, rng_pixel, sample, branch, "
                                          "num_branches)")
                self.assertLess(tabulated, branched)
                self.assertIn("sobol_burley_sample_%s(index.x, dimension, index.y, index.z)" % d, function)

    def test_the_header_ships_with_the_kernel_sources_and_its_test_builds(self):
        sources = read(KERNEL + "/CMakeLists.txt")
        headers = re.search(r"set\(SRC_KERNEL_SAMPLE_HEADERS(.*?)\)", sources, re.S).group(1).split()
        self.assertIn("sample/branched_index.h", headers)
        tests = re.search(r"set\(SRC(.*?)\)", read("intern/cycles/test/CMakeLists.txt"), re.S).group(1).split()
        self.assertIn("kernel_sample_branched_index_test.cpp", tests)


if __name__ == "__main__":
    unittest.main()
