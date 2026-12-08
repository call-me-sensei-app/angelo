/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/types.h"

#include "util/hash.h"
#include "util/math_base.h"

CCL_NAMESPACE_BEGIN

/* The seed offset of the sequence a 2^32 block of branched indices draws from: a bijection with
 * only 0 mapping to 0 (Hash Prospector's mixer without hash_hp_uint's final constant), so every
 * block has a sequence of its own and the first block keeps the path dimensions' sequence. */
ccl_device_inline uint sobol_branched_block_seed(const uint high)
{
  return hash_hp_uint(high) ^ 0xe6fe3beb;
}

/* Sequence index, seed and index mask for the samples a shader node takes several of within one
 * path sample (the Ambient Occlusion and Bevel nodes): branch `branch` of `num_branches` in path
 * sample `sample`, for the Sobol-Burley and blue-noise patterns. `sequence_length` is
 * `KernelIntegrator::blue_noise_sequence_length`, which Integrator::device_update sets to the AA
 * sample count for Sobol-Burley and Blue-Noise (Pure) and to one less for Blue-Noise (First). The
 * result feeds `sobol_burley_sample_*D` as (index, seed, mask), like `blue_noise_indexing`.
 *
 * The blue-noise patterns give each pixel a section of `sequence_length` samples of one shared
 * sequence, and neighboring pixels get neighboring sections. Indexing the branched samples as
 * `sample * num_branches + branch` within that section would run `num_branches - 1` sections into
 * the following pixels, which then trace the same rays: the noise of neighboring pixels correlates
 * and no longer averages out (or denoises) across them, in renders and bakes alike. So a branched
 * dimension gets sections `num_branches` times longer: every pixel's samples stay its own, and
 * the branched samples keep the sequence's blue-noise distribution across pixels.
 *
 * The sections are counted in 64 bits. A 32-bit index wraps once pixels x samples x branches
 * passes 2^32 (a 4096 x 4096 bake at 64 samples with 16 AO samples), and pixels whose sections
 * then coincide would trace each other's rays again; the high word instead picks another
 * sequence (the seed, through `sobol_branched_block_seed`), so pixels inside one 2^32 block keep
 * the blue-noise relation and no two blocks draw from the same sequence. `pixel_index` is a
 * scrambled 32-bit value, so the blocks' bounds fall anywhere in an image: one image usually spans
 * one or two of them, each blue-noise distributed.
 * With one branch the node's samples are path samples: they keep the path dimensions' 32-bit index
 * and seed (and its bound, which `blue_noise_indexing` shares), so they are unchanged.
 *
 * Sobol-Burley's index mask is sized for the path samples, so the branched index takes a mask
 * sized for all of its samples (the whole index past 2^31 of them), or the branches past the path
 * sample count repeat earlier ones.
 *
 * With one branch every case reduces to `blue_noise_indexing`. */
ccl_device_inline uint3 sobol_branched_sequence_index(const int sampling_pattern,
                                                      const uint sequence_length,
                                                      const uint pixel_index,
                                                      const uint sample,
                                                      const uint branch,
                                                      const uint num_branches)
{
  uint64_t index;
  uint seed;
  uint mask = 0xffffffffu;
  if (sampling_pattern == SAMPLING_PATTERN_SOBOL_BURLEY) {
    /* One sequence per pixel (its seed), all its path samples' branches. */
    const uint64_t count = uint64_t(sequence_length) * num_branches;
    if (count != 0 && count <= 0x80000000u) {
      mask = reverse_integer_bits(next_power_of_two(uint(count) - 1) - 1);
    }
    index = uint64_t(sample) * num_branches + branch;
    seed = pixel_index;
  }
  else if (sampling_pattern == SAMPLING_PATTERN_BLUE_NOISE_FIRST && sample == 0) {
    /* The first sample's own one-sample-per-pixel sequence, now `num_branches` per pixel. */
    index = uint64_t(pixel_index) * num_branches + branch;
    seed = 0x0cd0519f;
  }
  else if (sampling_pattern == SAMPLING_PATTERN_BLUE_NOISE_PURE ||
           sampling_pattern == SAMPLING_PATTERN_BLUE_NOISE_FIRST)
  {
    const uint first = (sampling_pattern == SAMPLING_PATTERN_BLUE_NOISE_FIRST) ? 1 : 0;
    index = uint64_t(pixel_index) * (uint64_t(sequence_length) * num_branches) +
            uint64_t(sample - first) * num_branches + branch;
    seed = 0;
  }
  else {
    kernel_assert(false);
    return make_uint3(0, 0, 0);
  }
  const uint high = uint(index >> 32);
  if (num_branches > 1) {
    seed ^= sobol_branched_block_seed(high);
  }
  return make_uint3(uint(index), seed, mask);
}

CCL_NAMESPACE_END
