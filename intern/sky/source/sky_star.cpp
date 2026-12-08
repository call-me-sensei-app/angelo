/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup intern_sky_modal
 *
 * Angelo: the sky lit by a star of another colour temperature (see sky_nishita.h).
 */

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

#include "sky_nishita.h"

/* Spectral radiance of a blackbody at `wavelength_nm` and `temperature` (K), up to a constant factor: Planck's law,
 * 1 / (lambda^5 (exp(hc / (lambda k T)) - 1)), in double precision (the exponent reaches about 30). */
static double planck(const double wavelength_nm, const double temperature)
{
  const double hc_over_k = 1.438776877e-2; /* Second radiation constant c2 = hc/k (m K), CODATA 2018. */
  const double lambda = wavelength_nm * 1e-9;
  return 1.0 / (std::pow(lambda, 5.0) * std::expm1(hc_over_k / (lambda * temperature)));
}

void SKY_star_weights(const float temperature,
                      const int count,
                      const float *wavelengths,
                      const float *irradiance,
                      const float *y_bar,
                      float *r_weights)
{
  /* Not a number, or not positive: the sun (`!(x > 0)` is true for NaN). */
  const double star = !(temperature > 0.0f) ?
                          double(SKY_SUN_TEMPERATURE) :
                          std::clamp(double(temperature),
                                     double(SKY_STAR_TEMPERATURE_MIN),
                                     double(SKY_STAR_TEMPERATURE_MAX));
  if (star == double(SKY_SUN_TEMPERATURE)) {
    std::fill(r_weights, r_weights + count, 1.0f);
    return;
  }
  /* Ratios kept in double until normalised: at the cool end they are far below float's range before the scale. */
  std::vector<double> ratios(count);
  double sun_luminance = 0.0;
  double star_luminance = 0.0;
  for (int i = 0; i < count; i++) {
    ratios[i] = planck(wavelengths[i], star) / planck(wavelengths[i], double(SKY_SUN_TEMPERATURE));
    sun_luminance += double(irradiance[i]) * y_bar[i];
    star_luminance += double(irradiance[i]) * y_bar[i] * ratios[i];
  }
  const double scale = star_luminance > 0.0 ? sun_luminance / star_luminance : 1.0;
  for (int i = 0; i < count; i++) {
    r_weights[i] = float(ratios[i] * scale);
  }
}

float SKY_limb_coefficient(const float coefficient)
{
  uint32_t bits;
  std::memcpy(&bits, &coefficient, sizeof(bits));
  if ((bits & 0x7f800000u) == 0x7f800000u) { /* Not a number, or infinite. */
    return SKY_SUN_LIMB;
  }
  /* Both ends on the bits, never a floating-point comparison (which, with denormals flushed, sees a subnormal as 0, and
   * which an optimizer may lower to a min that flushes it): below 0 by the sign bit (-0 and a negative subnormal give
   * +0); above 1 by the encoding, as non-negative floats order like their bits; anything else as it is. */
  if (bits & 0x80000000u) {
    return 0.0f;
  }
  return bits > 0x3f800000u ? 1.0f : coefficient;
}
