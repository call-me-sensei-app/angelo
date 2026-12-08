/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0 */

/* Angelo: the Sky Texture's sun disc keeps its energy at every angular diameter (audit #306). Its radiance is the
 * star's irradiance over the disc's solid angle, so luminance times the true solid angle is the same at any size; at
 * the smallest diameters a float 1 - cos(d / 2) lost about half of it. */

#include <gtest/gtest.h>

#include <cmath>
#include <functional>

#include "sky_nishita.h"

CCL_NAMESPACE_BEGIN

namespace {

/* The disc's solid angle in double: 4 pi sin^2(d / 4). */
double true_solid_angle(const double diameter)
{
  const double s = std::sin(diameter / 4.0);
  return 4.0 * 3.14159265358979323846 * s * s;
}

/* Luminance (XYZ's Y) at the disc's middle, the mean of its lowest and highest pixel, times its solid angle. */
double disc_energy(const std::function<void(float, float *, float *)> &precompute, const float diameter)
{
  float bottom[3], top[3];
  precompute(diameter, bottom, top);
  return 0.5 * (double(bottom[1]) + double(top[1])) * true_solid_angle(diameter);
}

void expect_conserved(const std::function<void(float, float *, float *)> &precompute, const char *model)
{
  const double reference = disc_energy(precompute, 0.0093f); /* About the sun's diameter. */
  ASSERT_GT(reference, 0.0) << model;
  /* The smallest diameter Sky and Sun draws (sky_star.MIN_ANGLE, 0.0005 rad), up to the sun's. The sky's
   * transmittance at the disc's lowest and highest points moves with the size, a few parts in ten thousand here. */
  for (const float diameter : {0.0005f, 0.00075f, 0.001f, 0.002f, 0.005f}) {
    EXPECT_NEAR(disc_energy(precompute, diameter) / reference, 1.0, 2e-3)
        << model << " diameter " << diameter;
  }
}

}  // namespace

TEST(scene_sky_disc_energy, multiple_scattering_conserved_across_diameters)
{
  expect_conserved(
      [](const float diameter, float *bottom, float *top) {
        SKY_multiple_scattering_precompute_sun(0.5f, diameter, 100.0f, 1.0f, 1.0f, 1.0f, bottom, top);
      },
      "multiple scattering");
}

TEST(scene_sky_disc_energy, the_horizon_dips_at_every_altitude)
{
  /* The angle below horizontal at which the ground starts, pi / 2 - asin(R / (R + h)), against its double value: in
   * float kilometres R + h rounded to R at low altitudes and the dip came out zero. */
  const double radius = 6371.0;
  for (const float altitude : {0.2f, 1.0f, 10.0f, 100.0f, 10000.0f, 99999.0f}) {
    const double height = double(altitude) / 1000.0;
    const double exact = std::acos(radius / (radius + height));
    EXPECT_NEAR(SKY_earth_intersection_angle(altitude) / exact, 1.0, 1e-4) << "altitude " << altitude;
  }
}

TEST(scene_sky_disc_energy, single_scattering_conserved_across_diameters)
{
  expect_conserved(
      [](const float diameter, float *bottom, float *top) {
        SKY_single_scattering_precompute_sun(0.5f, diameter, 100.0f, 1.0f, 1.0f, bottom, top);
      },
      "single scattering");
}

TEST(scene_sky_disc_energy, a_stars_disc_conserved_across_diameters)
{
  /* The native star (Angelo's sun_temperature): a hot star's small disc is where the cancellation showed (audit #306,
   * 12,000 K), and a cool one's for contrast. */
  for (const float temperature : {12000.0f, 3200.0f}) {
    expect_conserved(
        [temperature](const float diameter, float *bottom, float *top) {
          SKY_multiple_scattering_precompute_sun(
              0.5f, diameter, 100.0f, 1.0f, 1.0f, 1.0f, bottom, top, temperature);
        },
        "multiple scattering, a star");
    expect_conserved(
        [temperature](const float diameter, float *bottom, float *top) {
          SKY_single_scattering_precompute_sun(0.5f, diameter, 100.0f, 1.0f, 1.0f, bottom, top, temperature);
        },
        "single scattering, a star");
  }
}

CCL_NAMESPACE_END
