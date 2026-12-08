/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include <gtest/gtest.h>

#include <cassert>
#include <set>

#include "util/math.h"
#include "util/types.h"

#include "kernel/device/cpu/compat.h"

#include "kernel/sample/branched_index.h"
#include "kernel/sample/sobol_burley.h"

CCL_NAMESPACE_BEGIN

static const uint sequence_lengths[] = {1, 2, 7, 8, 13, 64, 100};
static const uint branch_counts[] = {1, 2, 3, 8, 16, 64};

/* With one branch, the branched index is exactly the path sample index of `blue_noise_indexing`
 * (sample/pattern.h), so everything sampled without branches is unchanged. */
TEST(KernelSampleBranchedIndex, OneBranchIsThePathSampleIndex)
{
  for (const uint length : sequence_lengths) {
    /* Integrator::device_update's `sobol_index_mask` for `length` path samples. */
    const uint path_mask = reverse_integer_bits(next_power_of_two(length - 1) - 1);
    /* Small pixel indices and scrambled ones near 2^32 (whose sections pass 2^32): with one
     * branch the index wraps exactly as the path sample's does. */
    for (const uint pixel : {0u, 1u, 7u, 63u, 299u, 0x9e3779b9u, 0xfffffff0u, 0xffffffffu}) {
      for (uint sample = 0; sample < length; sample++) {
        const uint3 sobol = sobol_branched_sequence_index(
            SAMPLING_PATTERN_SOBOL_BURLEY, length, pixel, sample, 0, 1);
        EXPECT_EQ(sobol.x, sample);
        EXPECT_EQ(sobol.y, pixel);
        EXPECT_EQ(sobol.z, path_mask);

        const uint3 pure = sobol_branched_sequence_index(
            SAMPLING_PATTERN_BLUE_NOISE_PURE, length, pixel, sample, 0, 1);
        EXPECT_EQ(pure.x, uint(sample + pixel * length));
        EXPECT_EQ(pure.y, 0);
        EXPECT_EQ(pure.z, 0xffffffff);

        const uint3 first = sobol_branched_sequence_index(
            SAMPLING_PATTERN_BLUE_NOISE_FIRST, length, pixel, sample, 0, 1);
        if (sample == 0) {
          EXPECT_EQ(first.x, pixel);
          EXPECT_EQ(first.y, 0x0cd0519f);
        }
        else {
          EXPECT_EQ(first.x, uint((sample - 1) + pixel * length));
          EXPECT_EQ(first.y, 0);
        }
        EXPECT_EQ(first.z, 0xffffffff);
      }
    }
  }
}

/* The blue-noise patterns: no two (pixel, sample, branch) of neighboring pixels (neighboring
 * sections) share an index of the shared sequence, so they never trace the same branched rays. */
TEST(KernelSampleBranchedIndex, BlueNoisePixelsShareNoSamples)
{
  for (const int pattern : {SAMPLING_PATTERN_BLUE_NOISE_PURE, SAMPLING_PATTERN_BLUE_NOISE_FIRST}) {
    for (const uint length : sequence_lengths) {
      for (const uint branches : branch_counts) {
        std::set<std::pair<uint, uint>> seen; /* (seed, index) */
        size_t count = 0;
        /* FIRST's `length` is the remaining samples' section (length - 1 of the AA samples). */
        const uint samples = (pattern == SAMPLING_PATTERN_BLUE_NOISE_FIRST) ? length + 1 : length;
        for (uint pixel = 0; pixel < 64; pixel++) {
          for (uint sample = 0; sample < samples; sample++) {
            for (uint branch = 0; branch < branches; branch++) {
              const uint3 index = sobol_branched_sequence_index(
                  pattern, length, pixel, sample, branch, branches);
              seen.insert({index.y, index.x});
              count++;
            }
          }
        }
        EXPECT_EQ(seen.size(), count) << "pattern " << pattern << " length " << length
                                      << " branches " << branches;
      }
    }
  }
}

/* Sobol-Burley: every branch of every path sample is a distinct point of the pixel's sequence
 * after shuffling and masking (the path samples' mask alone keeps only `length` of them). */
TEST(KernelSampleBranchedIndex, SobolBurleyBranchesAreDistinct)
{
  for (const uint length : sequence_lengths) {
    for (const uint branches : branch_counts) {
      for (const uint seed : {0u, 0x9e3779b9u, 12345u}) {
        std::set<uint> seen;
        for (uint sample = 0; sample < length; sample++) {
          for (uint branch = 0; branch < branches; branch++) {
            const uint3 index = sobol_branched_sequence_index(
                SAMPLING_PATTERN_SOBOL_BURLEY, length, seed, sample, branch, branches);
            /* As in sobol_burley_sample_2D. */
            const uint shuffled = reversed_bit_owen(reverse_integer_bits(index.x),
                                                    index.y ^ 0xf8ade99a) &
                                  index.z;
            seen.insert(shuffled);
          }
        }
        EXPECT_EQ(seen.size(), length * branches)
            << "length " << length << " branches " << branches;
      }
    }
  }
}

/* Past 2^32 indices (pixels x samples x branches), a 32-bit section would wrap: pixels one 2^32
 * block apart would trace identical node samples. Their high word must pick another sequence. */
TEST(KernelSampleBranchedIndex, BlueNoiseSectionsPast32BitsShareNoSamples)
{
  /* 64 samples x 16 branches = 2^10 indices per pixel: the index passes 2^32 at pixel 2^22. */
  const uint length = 64, branches = 16, block = 1u << 22;
  for (const int pattern : {SAMPLING_PATTERN_BLUE_NOISE_PURE, SAMPLING_PATTERN_BLUE_NOISE_FIRST}) {
    std::set<std::pair<uint, uint>> seen; /* (seed, index) */
    size_t count = 0;
    const uint samples = (pattern == SAMPLING_PATTERN_BLUE_NOISE_FIRST) ? length + 1 : length;
    for (uint k = 0; k < 4; k++) {
      for (uint j = 0; j < 4; j++) {
        const uint pixel = k * block + j;
        for (uint sample = 0; sample < samples; sample++) {
          for (uint branch = 0; branch < branches; branch++) {
            const uint3 index = sobol_branched_sequence_index(
                pattern, length, pixel, sample, branch, branches);
            seen.insert({index.y, index.x});
            count++;
          }
        }
      }
    }
    EXPECT_EQ(seen.size(), count) << "pattern " << pattern;
  }
  /* Inside one 2^32 block the pixels share one sequence (their blue-noise relation): the first
   * block's last index is still in seed 0's sequence, the next block's first is not. */
  const uint3 last = sobol_branched_sequence_index(
      SAMPLING_PATTERN_BLUE_NOISE_PURE, length, block - 1, length - 1, branches - 1, branches);
  const uint3 next = sobol_branched_sequence_index(
      SAMPLING_PATTERN_BLUE_NOISE_PURE, length, block, 0, 0, branches);
  EXPECT_EQ(last.x, 0xffffffffu);
  EXPECT_EQ(last.y, 0);
  EXPECT_EQ(next.x, 0);
  EXPECT_NE(next.y, 0);
}

/* Each 2^32 block's sequence is its own: distinct high words give distinct seeds, and only the
 * first block keeps the path dimensions' seed. */
TEST(KernelSampleBranchedIndex, BlockSeedsAreDistinct)
{
  EXPECT_EQ(sobol_branched_block_seed(0), 0u);
  std::set<uint> seeds;
  for (uint high = 1; high <= (1u << 20); high++) {
    const uint seed = sobol_branched_block_seed(high);
    EXPECT_NE(seed, 0u) << "high " << high;
    seeds.insert(seed);
  }
  EXPECT_EQ(seeds.size(), size_t(1u << 20));
  /* The top of the range too. */
  for (uint high = 0xffffffffu; high > 0xffffffffu - (1u << 16); high--) {
    EXPECT_NE(sobol_branched_block_seed(high), 0u) << "high " << high;
  }
}

/* Sobol-Burley: a count past 2^31 (OSL passes any sample count) takes the whole index, and an
 * index past 2^32 another sequence, so no branch folds onto another. */
TEST(KernelSampleBranchedIndex, SobolBurleyLargeCounts)
{
  const uint length = (1u << 20) + 1, branches = 1u << 13; /* 2^33 + 2^13 indices */
  const uint3 low = sobol_branched_sequence_index(
      SAMPLING_PATTERN_SOBOL_BURLEY, length, 7, 1, 0, branches);
  const uint3 high = sobol_branched_sequence_index(
      SAMPLING_PATTERN_SOBOL_BURLEY, length, 7, (1u << 19) + 1, 0, branches);
  EXPECT_EQ(low.z, 0xffffffffu);
  EXPECT_EQ(high.z, 0xffffffffu);
  EXPECT_EQ(low.x, high.x); /* Same low word (2^32 apart)... */
  EXPECT_NE(low.y, high.y); /* ...in another sequence. */
}

/* A pattern this indexing does not serve (Tabulated Sobol has its own) is a programming error. */
TEST(KernelSampleBranchedIndex, UnknownPatternIsAnError)
{
#ifdef NDEBUG
  const uint3 index = sobol_branched_sequence_index(
      SAMPLING_PATTERN_TABULATED_SOBOL, 8, 3, 1, 2, 4);
  EXPECT_EQ(index.x, 0);
  EXPECT_EQ(index.y, 0);
  EXPECT_EQ(index.z, 0);
#else
  EXPECT_DEATH(sobol_branched_sequence_index(SAMPLING_PATTERN_TABULATED_SOBOL, 8, 3, 1, 2, 4),
               "");
#endif
}

CCL_NAMESPACE_END
