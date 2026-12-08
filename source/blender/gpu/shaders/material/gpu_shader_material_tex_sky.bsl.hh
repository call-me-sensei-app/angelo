/* SPDX-FileCopyrightText: 2019-2022 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "gpu_shader_compat.hh"
#include "gpu_shader_material_interface.bsl.hh"
#include "gpu_shader_math_base.bsl.hh"
#include "gpu_shader_math_constants.bsl.hh"

float sky_angle_between(float thetav, float phiv, float theta, float phi)
{
  float cospsi = sin(thetav) * sin(theta) * cos(phi - phiv) + cos(thetav) * cos(theta);

  if (cospsi > 1.0f) {
    return 0.0f;
  }
  if (cospsi < -1.0f) {
    return M_PI;
  }

  return acos(cospsi);
}

/* Angle between two unit vectors. Stable at the small angles the Sun disc needs, where
 * acos(dot()) loses most of its precision. Matches precise_angle() in the Cycles kernel. */
float sky_precise_angle(float3 a, float3 b)
{
  return 2.0f * atan(length(a - b), length(a + b));
}

/* Angelo: the star disc is filtered to the sample footprint (screen pixel or world-probe texel) so the sum of its
 * samples matches the disc's flux at every size and bearing without steps across sizes or texel crossings:
 *  - helper closed forms (0c6c): ``sky_star_limb`` (linear limb law clamped at the rim), ``sky_star_ramp_flux``
 *    (exact plane integral of the 1-texel rim ramp so ramped discs keep hard-disc flux), ``sky_star_visible`` and
 *    ``sky_star_moment`` (closed-form limb-weighted horizon visibility and centroid lift);
 *  - disc regime (J3): selected explicitly by pass (``sd.ray_type == RAY_TYPE_CAMERA``): camera uses a [1, 2] px C1
 *    hand-over to a pure hard disc at >= 2 px (keeping the asked footprint); probe capture evaluates the effective
 *    probe texel once at ``sun_dir`` (max of cubemap face and 2N octahedral texel) and hands over C1-continuously
 *    across [3, 4] probe texels to a 1-texel rim-ramped disc with exact ramp-flux normalisation and horizon column
 *    clipping. Both passes use the closed-form horizon visibility and centroid lift in the Gaussian branch. */

/* The linear limb law, 1 at the centre: the star's brightness at ``x`` of its radius. Beyond the radius it
 * returns the edge's value, 1 - u: the anti-aliasing ramp just outside the disc keeps the edge's brightness, as
 * sky_star_ramp_flux counts it. */
float sky_star_limb(float x, float u)
{
  float c = min(x, 1.0f);
  return 1.0f - u * (1.0f - sqrt(max(1.0f - c * c, 0.0f)));
}

/* The plane integral of limb(d / r) times the edge ramp clamp((r - d) / p + 0.5): the inner disc in closed form, the
 * ramp's part inside the disc by four-point Gauss-Legendre and outside it (where the limb is 1 - u) in closed form. */
float sky_star_ramp_flux(float r, float p, float u)
{
  float a = r - 0.5f * p;
  float e = 0.5f * p;
  float q = max(1.0f - (a / r) * (a / r), 0.0f);
  float inner = M_PI * a * a * (1.0f - u) + 2.0f * M_PI * u * (r * r / 3.0f) * (1.0f - q * sqrt(q));
  float half_w = 0.5f * (r - a);
  float middle = 0.5f * (r + a);
  float4 nodes = float4(-0.8611363116f, -0.3399810436f, 0.3399810436f, 0.8611363116f);
  float4 weights = float4(0.3478548451f, 0.6521451549f, 0.6521451549f, 0.3478548451f);
  float ramp_in = 0.0f;
  for (int i = 0; i < 4; i++) {
    float d = middle + half_w * nodes[i];
    ramp_in += weights[i] * ((r + e - d) / p) * sky_star_limb(d / r, u) * 2.0f * M_PI * d;
  }
  float ramp_out = (1.0f - u) * 2.0f * M_PI / p * (r * e * e * 0.5f + e * e * e / 6.0f);
  return inner + half_w * ramp_in + ramp_out;
}

/* An antiderivative in y of the limb-weighted light across a unit disc's chord at height y: (1 - u) times the
 * chord's width plus u times the integral of the limb's cosine along it, (pi / 2)(1 - y^2). The light above y is
 * F(1) - F(y); the caller divides by the whole disc's F(1) - F(-1). */
float sky_star_visible(float y, float u)
{
  y = clamp(y, -1.0f, 1.0f);
  return (1.0f - u) * (y * sqrt(max(1.0f - y * y, 0.0f)) + asin(y)) + u * (M_PI * 0.5f) * (y - y * y * y / 3.0f);
}

/* Its first moment in y (closed form, up to a constant). */
float sky_star_moment(float y, float u)
{
  y = clamp(y, -1.0f, 1.0f);
  float q = max(1.0f - y * y, 0.0f);
  return (1.0f - u) * (-(2.0f / 3.0f) * q * sqrt(q)) + u * (M_PI * 0.5f) * (y * y * 0.5f - y * y * y * y * 0.25f);
}

float3 sky_spherical_coordinates(float3 dir)
{
  return float3(M_PI_2 - atan(dir.z, length(dir.xy)), atan(dir.x, dir.y), 0.0f);
}

/* Preetham */
/* lam03+lam4: 5 floats passed as vec4+float */
float sky_perez_function(float4 lam03, float lam4, float theta, float gamma)
{
  float ctheta = cos(theta);
  float cgamma = cos(gamma);

  return (1.0f + lam03[0] * exp(lam03[1] / ctheta)) *
         (1.0f + lam03[2] * exp(lam03[3] * gamma) + lam4 * cgamma * cgamma);
}

float3 xyY_to_xyz(float x, float y, float Y)
{
  float X, Z;

  if (y != 0.0f) {
    X = (x / y) * Y;
  }
  else {
    X = 0.0f;
  }

  if (y != 0.0f && Y != 0.0f) {
    Z = ((1.0f - x - y) / y) * Y;
  }
  else {
    Z = 0.0f;
  }

  return float3(X, Y, Z);
}

[[node]]
void node_tex_sky_preetham(float3 co,
                           float4 config_Y03,
                           float config_Y4,
                           float4 config_x03,
                           float config_x4,
                           float4 config_y03,
                           float config_y4,
                           float2 sun_angles,
                           float3 radiance,
                           float3 xyz_to_r,
                           float3 xyz_to_g,
                           float3 xyz_to_b,
                           float4 &color)
{
  /* convert vector to spherical coordinates */
  float3 spherical = sky_spherical_coordinates(co);
  float theta = spherical[0];
  float phi = spherical[1];

  float suntheta = sun_angles[0];
  float sunphi = sun_angles[1];

  /* angle between sun direction and dir */
  float gamma = sky_angle_between(theta, phi, suntheta, sunphi);

  /* clamp theta to horizon */
  theta = min(theta, M_PI_2 - 0.001f);

  /* compute xyY color space values */
  float Y = radiance[0] * sky_perez_function(config_Y03, config_Y4, theta, gamma);
  float x = radiance[1] * sky_perez_function(config_x03, config_x4, theta, gamma);
  float y = radiance[2] * sky_perez_function(config_y03, config_y4, theta, gamma);

  /* convert to RGB */
  float3 xyz = xyY_to_xyz(x, y, Y);
  color = float4(dot(xyz_to_r, xyz), dot(xyz_to_g, xyz), dot(xyz_to_b, xyz), 1);
}

/* Hosek / Wilkie */
float sky_radiance_hosekwilkie(
    float4 config03, float4 config47, float config8, float theta, float gamma)
{
  float ctheta = cos(theta);
  float cgamma = cos(gamma);

  float expM = exp(config47[0] * gamma);
  float rayM = cgamma * cgamma;
  float mieM = (1.0f + rayM) / pow((1.0f + config8 * config8 - 2.0f * config8 * cgamma), 1.5f);
  float zenith = sqrt(ctheta);

  return (1.0f + config03[0] * exp(config03[1] / (ctheta + 0.01f))) *
         (config03[2] + config03[3] * expM + config47[1] * rayM + config47[2] * mieM +
          config47[3] * zenith);
}

[[node]]
void node_tex_sky_hosekwilkie(float3 co,
                              float4 config_x03,
                              float4 config_x47,
                              float4 config_y03,
                              float4 config_y47,
                              float4 config_z03,
                              float4 config_z47,
                              float3 config_xyz8,
                              float2 sun_angles,
                              float3 radiance,
                              float3 xyz_to_r,
                              float3 xyz_to_g,
                              float3 xyz_to_b,
                              float4 &color)
{
  /* convert vector to spherical coordinates */
  float3 spherical = sky_spherical_coordinates(co);
  float theta = spherical[0];
  float phi = spherical[1];

  float suntheta = sun_angles[0];
  float sunphi = sun_angles[1];

  /* angle between sun direction and dir */
  float gamma = sky_angle_between(theta, phi, suntheta, sunphi);

  /* clamp theta to horizon */
  theta = min(theta, M_PI_2 - 0.001f);

  float3 xyz;
  xyz.x = sky_radiance_hosekwilkie(config_x03, config_x47, config_xyz8[0], theta, gamma) *
          radiance.x;
  xyz.y = sky_radiance_hosekwilkie(config_y03, config_y47, config_xyz8[1], theta, gamma) *
          radiance.y;
  xyz.z = sky_radiance_hosekwilkie(config_z03, config_z47, config_xyz8[2], theta, gamma) *
          radiance.z;

  color = float4(dot(xyz_to_r, xyz), dot(xyz_to_g, xyz), dot(xyz_to_b, xyz), 1);
}

[[node]]
void node_tex_sky_nishita(float3 co,
                          float /*sky_type*/,
                          float sun_rotation,
                          float3 xyz_to_r,
                          float3 xyz_to_g,
                          float3 xyz_to_b,
                          float3 sun_pixel_bottom,
                          float3 sun_pixel_top,
                          float4 sun_params,
                          float limb_coefficient,
                          sampler2DArray ima,
                          float layer,
                          const ShadingData &sd,
                          float4 &color)
{
  float3 spherical = sky_spherical_coordinates(co);
  float3 xyz;
  float dir_elevation = M_PI_2 - spherical.x;
  float x = (spherical.y + M_PI + sun_rotation) / (2.0f * M_PI);
  float fade = 1.0f;
  float y;

  /* Undo the non-linear transformation from the sky LUT. */
  float dir_elevation_abs = (dir_elevation < 0.0f) ? -dir_elevation : dir_elevation;
  y = sqrt(dir_elevation_abs / M_PI_2) * sign(dir_elevation) * 0.5f + 0.5f;

  /* Look up color in the precomputed map and convert to RGB. */
  float3x3 xyz_to_rgb = transpose(float3x3(xyz_to_r, xyz_to_g, xyz_to_b));
  xyz = fade * texture(ima, float3(x, y, layer)).rgb;
  float3 rgb = xyz_to_rgb * xyz;

  /* Angelo: the angular size of the pixel this is sampled in (a texel of the world probe EEVEE captures the sky into
   * and extracts its sun light from, or a screen pixel), read in uniform control flow: derivatives are undefined in
   * a branch the fragments of a quad take differently. 0 where a stage has none.
   * For a cubemap face of resolution N, |dfdx(dir) x dfdy(dir)| = (2 / N)^2 * m^3 where m = max(|dir.x|, |dir.y|,
   * |dir.z|), so face_step recovers 2 / N identically on every fragment of all six faces. */
  float pixel = 0.0f;
  float face_step = 0.0f;
#if defined(GPU_FRAGMENT_SHADER) || defined(GLSL_CPP_STUBS)
  {
    float3 sample_dir = normalize(co);
    float3 dx = gpu_dfdx(sample_dir);
    float3 dy = gpu_dfdy(sample_dir);
    pixel = max(length(dx), length(dy));
    float3 a = abs(sample_dir);
    float m = max(a.x, max(a.y, a.z));
    face_step = (m > 0.0f) ? sqrt(length(cross(dx, dy))) / (m * sqrt(m)) : 0.0f;
  }
#endif

  /* The Sun disc covers about half a degree, too small to survive baking into the map, so it's
   * drawn here instead. */
  float sun_elevation = sun_params.x;
  float angular_diameter = sun_params.y;
  float sun_intensity = sun_params.z;
  float earth_intersection_angle = sun_params.w;
  if (angular_diameter > 0.0f) {
    float cos_elevation = cos(sun_elevation);
    float3 sun_dir = float3(
        -cos_elevation * sin(sun_rotation), cos_elevation * cos(sun_rotation), sin(sun_elevation));
    float3 view_dir = normalize(co);
    float sun_angle = sky_precise_angle(view_dir, sun_dir);
    float r = angular_diameter * 0.5f;
    float limb_u = clamp(limb_coefficient, 0.0f, 1.0f);
    /* The flux of the hard disc, colour aside: its centre is sun_intensity * (0.8 / (1 - u / 3)), so the star keeps
     * the flux the sun has at its coefficient 0.6, whatever its own. */
    float flux = M_PI * r * r * sun_intensity * (1.0f - 0.6f / 3.0f);
    /* Angelo: select explicitly by pass (sd.ray_type == RAY_TYPE_CAMERA, matching eevee_surf_world.bsl.hh):
     * - Camera view (RAY_TYPE_CAMERA): pixel-wide Gaussian (sigma = pixel) for sub-pixel discs (<= 1 px), C1
     *   smoothstep hand-over across [1, 2] * pixel at constant flux, and a pure hard disc at >= 2 px so camera discs
     *   keep the footprint asked for.
     * - Probe capture (non-camera ray): evaluate the probe's effective texel angular size ONCE at sun_dir as the
     *   coarser of the cubemap face texel and the 2N octahedral remap texel (where cubemap corners are coarser in
     *   the octahedral map than on the cubemap face). Every fragment of the disc sees the same probe_pixel, blend,
     *   and sigma (avoiding split-disc pulses), hands over C1-continuously across [3, 4] * probe_pixel with
     *   sigma = max(probe_pixel, 0.6 * r), and draws resolved probe discs with a 1-texel rim ramp normalised via
     *   sky_star_ramp_flux and clipped to the disc's horizon column. */
    float blend;
    float sigma;
    float edge_width = 0.0f;
    if (sd.ray_type == RAY_TYPE_CAMERA) {
      blend = (r >= 2.0f * pixel) ? 1.0f : smoothstep(1.0f, 2.0f, r / pixel);
      sigma = pixel;
    }
    else {
      float3 sa = abs(sun_dir);
      float s_max = max(sa.x, max(sa.y, sa.z));
      float s_min = min(sa.x, min(sa.y, sa.z));
      float l1 = sa.x + sa.y + sa.z;
      float pixel_cube = face_step * s_max * sqrt(max(1.0f - s_min * s_min, 0.0f));
      float dxz = sa.x - sa.z;
      float dyz = sa.y - sa.z;
      float pixel_oct = 0.5f * face_step * l1 * sqrt(max(2.0f - min(dxz * dxz, dyz * dyz), 0.0f));
      float probe_pixel = (face_step > 0.0f) ? max(pixel_cube, pixel_oct) : pixel;
      blend = (r >= 4.0f * probe_pixel) ? 1.0f : smoothstep(3.0f, 4.0f, r / probe_pixel);
      sigma = max(probe_pixel, 0.6f * r);
      edge_width = probe_pixel;
    }
    if (blend > 0.0f && sun_angle < r + 0.5f * edge_width) {
      float above = 0.0f;
      if (edge_width > 0.0f) {
        /* The share of the disc's own part of this texel's column that is above the horizon: zero for a disc wholly
         * below it, however close (r9); a texel wholly above the horizon is not cut, keeping its upper skirt (r10). */
        float dy = dir_elevation - sun_elevation;
        float top = sun_elevation + sqrt(max(r * r - max(sun_angle * sun_angle - dy * dy, 0.0f), 0.0f));
        float reach = min(dir_elevation + 0.5f * edge_width, top);
        float column = reach - (dir_elevation - 0.5f * edge_width);
        above = dir_elevation - 0.5f * edge_width >= earth_intersection_angle ? 1.0f :
                column > 0.0f ?
                    clamp((reach - max(dir_elevation - 0.5f * edge_width, earth_intersection_angle)) / column,
                          0.0f,
                          1.0f) :
                    0.0f;
      }
      else if (dir_elevation > earth_intersection_angle) {
        above = 1.0f;
      }
      if (above > 0.0f) {
        float limb = sky_star_limb(sun_angle / r, limb_u);
        float sun_y = clamp((dir_elevation - sun_elevation) / angular_diameter + 0.5f, 0.0f, 1.0f);
        float disc_scale;
        if (edge_width > 0.0f) {
          float edge = clamp((r - sun_angle) / edge_width + 0.5f, 0.0f, 1.0f);
          disc_scale = (flux / sky_star_ramp_flux(r, edge_width, limb_u)) * edge;
        }
        else {
          disc_scale = sun_intensity * ((1.0f - 0.6f / 3.0f) / (1.0f - limb_u / 3.0f));
        }
        float3 disc = mix(sun_pixel_bottom, sun_pixel_top, sun_y) * disc_scale * limb * above;
        rgb += xyz_to_rgb * (blend * disc);
      }
    }
    if (blend < 1.0f) {
      /* The part above the horizon: from y = -s of the unit disc, s its centre's height in radii. */
      float s = (sun_elevation - earth_intersection_angle) / r;
      float whole = sky_star_visible(1.0f, limb_u) - sky_star_visible(-1.0f, limb_u);
      float shown = sky_star_visible(1.0f, limb_u) - sky_star_visible(-s, limb_u);
      float visible = clamp(shown / whole, 0.0f, 1.0f);
      if (visible > 0.0f) {
        float lift = (sky_star_moment(1.0f, limb_u) - sky_star_moment(-s, limb_u)) / max(shown, 1e-8f);
        float centre_elevation = sun_elevation + lift * r;
        float cos_centre = cos(centre_elevation);
        float3 centre_dir = float3(-cos_centre * sin(sun_rotation),
                                   cos_centre * cos(sun_rotation),
                                   sin(centre_elevation));
        float d = sky_precise_angle(view_dir, centre_dir);
        if (d < 4.0f * sigma) {
          float g = exp(-0.5f * (d / sigma) * (d / sigma)) /
                    (2.0f * M_PI * sigma * sigma * (1.0f - exp(-8.0f)));
          float3 disc = mix(sun_pixel_bottom, sun_pixel_top, clamp(0.5f + 0.5f * lift, 0.0f, 1.0f)) * flux *
                        visible * g;
          rgb += xyz_to_rgb * ((1.0f - blend) * disc);
        }
      }
    }
  }

  color = float4(rgb, 1.0f);
}
