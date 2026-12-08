/* SPDX-FileCopyrightText: 2020-2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup intern_sky_modal
 */

#pragma once

/* Angelo: the star the sky is lit by, by its colour temperature (K). The sun's is 5772 K (IAU 2015 nominal effective
 * temperature); at any other temperature each wavelength of the sun's irradiance is scaled by the ratio of the two
 * blackbodies' spectral radiance (Planck), normalised so the star's irradiance at the top of the atmosphere keeps the
 * sun's luminance (CIE Y). The light that reaches the ground can differ in luminance as well as colour: the
 * atmosphere transmits and scatters each wavelength differently (a red star's sky is less blue and less bright). Both
 * models' sky and disc are linear in the source spectrum per wavelength, so the scaled spectrum is exact, not a tint.
 * The temperature is clamped to [SKY_STAR_TEMPERATURE_MIN, SKY_STAR_TEMPERATURE_MAX] (the node's range) wherever it
 * enters, so callers that bypass RNA (Cycles XML) get the same sky as the nearest valid value; one that is not a number
 * or not positive is the sun's. */
#define SKY_SUN_TEMPERATURE 5772.0f
#define SKY_STAR_TEMPERATURE_MIN 800.0f
#define SKY_STAR_TEMPERATURE_MAX 40000.0f

/* The sun's linear limb-darkening coefficient (Blender's disc). */
#define SKY_SUN_LIMB 0.6f

/* A limb-darkening coefficient as every renderer takes it: clamped to [0, 1] (the node's range), and the sun's 0.6 when
 * it is not a number or infinite. Finiteness and sign are read from the bits, so a subnormal is the finite value it is
 * (a negative one 0) on a thread that flushes denormals to zero, where floating-point tests could take it for NaN or
 * for 0. */
float SKY_limb_coefficient(float coefficient);

/* Weights of ``count`` wavelengths (nm) for ``temperature``, normalised to the luminance of ``irradiance`` under the
 * CIE Y weights ``y_bar``. All 1 at the sun's temperature, or one that is not a number or not positive. */
void SKY_star_weights(float temperature,
                      int count,
                      const float *wavelengths,
                      const float *irradiance,
                      const float *y_bar,
                      float *r_weights);

void SKY_single_scattering_precompute_texture(float *pixels,
                                              int stride,
                                              int width,
                                              int height,
                                              float sun_elevation,
                                              float altitude,
                                              float air_density,
                                              float aerosol_density,
                                              float ozone_density,
                                              float sun_temperature = SKY_SUN_TEMPERATURE);

void SKY_single_scattering_precompute_sun(float sun_elevation,
                                          float angular_diameter,
                                          float altitude,
                                          float air_density,
                                          float aerosol_density,
                                          float r_pixel_bottom[3],
                                          float r_pixel_top[3],
                                          float sun_temperature = SKY_SUN_TEMPERATURE);

void SKY_multiple_scattering_precompute_texture(float *pixels,
                                                int stride,
                                                int width,
                                                int height,
                                                float sun_elevation,
                                                float altitude,
                                                float air_density,
                                                float aerosol_density,
                                                float ozone_density,
                                                float sun_temperature = SKY_SUN_TEMPERATURE);

void SKY_multiple_scattering_precompute_sun(float sun_elevation,
                                            float angular_diameter,
                                            float altitude,
                                            float air_density,
                                            float aerosol_density,
                                            float ozone_density,
                                            float r_pixel_bottom[3],
                                            float r_pixel_top[3],
                                            float sun_temperature = SKY_SUN_TEMPERATURE);

float SKY_earth_intersection_angle(float altitude);
