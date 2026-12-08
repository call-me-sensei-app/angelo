/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0 */

/* Angelo: the Sky Texture's limb-darkening coefficient as Cycles and EEVEE take it (SKY_limb_coefficient). */

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>

#include "sky_nishita.h"

#if defined(__SSE2__) || defined(_M_X64)
#  include <pmmintrin.h>
#  include <xmmintrin.h>
#elif defined(_M_ARM64)
#  include <intrin.h>
#endif

CCL_NAMESPACE_BEGIN

namespace {

/* Denormals flushed (FTZ and DAZ on x86, FZ on arm64), as Blender's worker threads run, or kept (``flush`` false),
 * whatever the thread had; put back on destruction. */
class FlushDenormals {
 public:
  explicit FlushDenormals(const bool flush = true)
  {
#if defined(__SSE2__) || defined(_M_X64)
    saved_ = _mm_getcsr();
    _mm_setcsr(flush ? (saved_ | 0x8040u) : (saved_ & ~0x8040u)); /* FTZ (bit 15) and DAZ (bit 6). */
#elif defined(__aarch64__)
    __asm__ __volatile__("mrs %0, fpcr" : "=r"(saved_));
    const uint64_t bit = uint64_t(1) << 24; /* FZ. */
    const uint64_t mode = flush ? (saved_ | bit) : (saved_ & ~bit);
    __asm__ __volatile__("msr fpcr, %0" : : "r"(mode));
#elif defined(_M_ARM64)
    saved_ = _ReadStatusReg(ARM64_FPCR);
    const int64_t bit = int64_t(1) << 24; /* FZ. */
    _WriteStatusReg(ARM64_FPCR, flush ? (saved_ | bit) : (saved_ & ~bit));
#endif
  }

  /* Whether denormals are flushed now: a negative subnormal compares equal to zero (the comparison the sanitizer must
   * never rely on), so a case counts as exercised in the mode it asked for. */
  static bool active()
  {
    volatile float negative_tiny = -1e-40f;
    return negative_tiny == 0.0f;
  }
  ~FlushDenormals()
  {
#if defined(__SSE2__) || defined(_M_X64)
    _mm_setcsr(saved_);
#elif defined(__aarch64__)
    __asm__ __volatile__("msr fpcr, %0" : : "r"(saved_));
#elif defined(_M_ARM64)
    _WriteStatusReg(ARM64_FPCR, saved_);
#endif
  }

 private:
#if defined(__aarch64__)
  uint64_t saved_ = 0;
#elif defined(_M_ARM64)
  int64_t saved_ = 0;
#else
  unsigned int saved_ = 0;
#endif
};

uint32_t bits_of(const float value)
{
  uint32_t bits;
  std::memcpy(&bits, &value, sizeof(bits));
  return bits;
}

float from_bits(const uint32_t bits)
{
  float value;
  std::memcpy(&value, &bits, sizeof(value));
  return value;
}

}  // namespace

TEST(scene_sky_limb, domain)
{
  EXPECT_EQ(SKY_limb_coefficient(0.6f), 0.6f);
  EXPECT_EQ(SKY_limb_coefficient(0.0f), 0.0f);
  EXPECT_EQ(SKY_limb_coefficient(1.0f), 1.0f);
  EXPECT_EQ(SKY_limb_coefficient(3.0f), 1.0f);
  EXPECT_EQ(SKY_limb_coefficient(-0.5f), 0.0f);
  EXPECT_EQ(SKY_limb_coefficient(std::numeric_limits<float>::quiet_NaN()), SKY_SUN_LIMB);
  EXPECT_EQ(SKY_limb_coefficient(std::numeric_limits<float>::infinity()), SKY_SUN_LIMB);
  EXPECT_EQ(SKY_limb_coefficient(-std::numeric_limits<float>::infinity()), SKY_SUN_LIMB);
  /* Signed zero by its bits: -0 gives +0 (float equality would accept either). */
  EXPECT_EQ(bits_of(SKY_limb_coefficient(from_bits(0x80000000u))), 0x00000000u);
  EXPECT_EQ(bits_of(SKY_limb_coefficient(from_bits(0x3f800001u))), bits_of(1.0f)); /* Just above 1. */
}

TEST(scene_sky_limb, subnormals_in_both_modes)
{
  /* Each mode set explicitly and proven: a negative subnormal gives +0 and a positive one itself, whether denormals
   * are flushed (where they compare equal to 0, and a floating-point finiteness test reads them as zero: x == 2x) or
   * kept. Bit equality also rules out the SKY_SUN_LIMB fallback. */
  for (const bool flush : {false, true}) {
    FlushDenormals mode(flush);
    ASSERT_EQ(FlushDenormals::active(), flush) << "the requested mode did not take";
    for (const uint32_t bits : {0x80000001u, 0x807fffffu}) {
      EXPECT_EQ(bits_of(SKY_limb_coefficient(from_bits(bits))), 0x00000000u) << bits << " flush " << flush;
    }
    for (const uint32_t bits : {0x00000001u, 0x0011c10fu, 0x007fffffu}) {
      EXPECT_EQ(bits_of(SKY_limb_coefficient(from_bits(bits))), bits) << bits << " flush " << flush;
    }
  }
}

CCL_NAMESPACE_END
