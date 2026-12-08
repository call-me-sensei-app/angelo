/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Angelo: whether a bake can use a world matrix (BKE_object_angelo_bake_matrix_usable), the rule
 * the bake operator and a bake's admission both apply. */

#include <cmath>
#include <cstdint>
#include <utility>
#include <limits>

#include "testing/testing.h"

#include "BLI_math_matrix_c.hh"
#include "BLI_math_vector_c.hh"

#include "BKE_object.hh"

namespace blender::bke::tests {

static void diagonal(float r_mat[4][4], const float x, const float y, const float z)
{
  unit_m4(r_mat);
  r_mat[0][0] = x;
  r_mat[1][1] = y;
  r_mat[2][2] = z;
}

TEST(angelo_bake_matrix, an_ordinary_transform_is_usable)
{
  float m[4][4];
  diagonal(m, 1.0f, 1.0f, 1.0f);
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, true));
  diagonal(m, 1e-3f, 1e-3f, 1e-3f);
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, true));
  diagonal(m, -2.0f, 3.0f, 0.5f);
  m[3][0] = 100.0f;
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, true));
}

/* Defined below: the bake's rays through Blender's inverse, checked against a reference. */
static bool rays_through_blenders_inverse_are_sound(const float m[4][4]);

TEST(angelo_bake_matrix, ordinary_transforms_have_sound_rays)
{
  float m[4][4];
  diagonal(m, 1.0f, 1.0f, 1.0f);
  EXPECT_TRUE(rays_through_blenders_inverse_are_sound(m));
  diagonal(m, 1e-3f, 1e-3f, 1e-3f);
  EXPECT_TRUE(rays_through_blenders_inverse_are_sound(m));
  diagonal(m, -2.0f, 3.0f, 0.5f);
  m[3][0] = 100.0f;
  EXPECT_TRUE(rays_through_blenders_inverse_are_sound(m));
}

TEST(angelo_bake_matrix, a_zero_scale_has_no_inverse_but_moves_forward)
{
  float m[4][4];
  diagonal(m, 1.0f, 1.0f, 0.0f);
  EXPECT_FALSE(BKE_object_angelo_bake_matrix_usable(m, true));
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, false)); /* A custom cage, a flat target. */
}

TEST(angelo_bake_matrix, a_non_finite_element_is_never_usable)
{
  float m[4][4];
  diagonal(m, 1.0f, 1.0f, 1.0f);
  m[3][1] = std::numeric_limits<float>::quiet_NaN(); /* The translation. */
  EXPECT_FALSE(BKE_object_angelo_bake_matrix_usable(m, true));
  EXPECT_FALSE(BKE_object_angelo_bake_matrix_usable(m, false));
  diagonal(m, std::numeric_limits<float>::infinity(), 1.0f, 1.0f);
  EXPECT_FALSE(BKE_object_angelo_bake_matrix_usable(m, false));
}

TEST(angelo_bake_matrix, an_overflowed_inverse_is_refused)
{
  /* Eigen's determinant overflows (2^150 in single precision) and it returns a zero block. */
  float m[4][4];
  diagonal(m, std::ldexp(1.0f, 50), std::ldexp(1.0f, 50), std::ldexp(1.0f, 50));
  EXPECT_FALSE(BKE_object_angelo_bake_matrix_usable(m, true));
}

TEST(angelo_bake_matrix, a_scale_that_zeroes_or_overflows_rays_through_the_inverse_is_refused)
{
  /* 2^62 along Z: a ray along Z through the inverse is 2^-62 long; Blender's normalization zeroes
   * any vector whose squared length is under 1e-35. 2^-70: such a ray is 2^70 long, and its
   * squared length overflows single precision. The bounds are the singular values. */
  float m[4][4];
  diagonal(m, 1.0f, 1.0f, std::ldexp(1.0f, 62));
  EXPECT_FALSE(BKE_object_angelo_bake_matrix_usable(m, true));
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, false));
  diagonal(m, 1.0f, 1.0f, std::ldexp(1.0f, -70));
  EXPECT_FALSE(BKE_object_angelo_bake_matrix_usable(m, true));
  /* A shear of 2^75 is refused alike (a documented rule: admission can't know which directions the
   * bake will send through the inverse). */
  diagonal(m, 1.0f, 1.0f, std::ldexp(1.0f, -60));
  m[0][1] = -std::ldexp(1.0f, 75);
  EXPECT_FALSE(BKE_object_angelo_bake_matrix_usable(m, true));
}

TEST(angelo_bake_matrix, non_diagonal_stretches_are_bounded_both_ways)
{
  /* Codex r6: a sheared map whose inverse stretches a ray by about 2^70 (its squared length
   * overflows single precision) is refused, though its Gram matrix rounds 1 + 2^-140 to 1; and a
   * sheared map whose inverse stretches by about 2^30 is usable. */
  float m[4][4];
  diagonal(m, 1.0f, std::ldexp(1.0f, -70), 1.0f);
  m[0][1] = 1.0f;
  EXPECT_FALSE(BKE_object_angelo_bake_matrix_usable(m, true));
  const float e = std::ldexp(1.0f, -30);
  diagonal(m, 3.0f, e, 3.0f);
  m[1][0] = e;
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, true));
}

/* A matrix given by its rows (math order), stored column-major as Blender keeps it. */
static void from_rows(float r_mat[4][4], const double rows[3][3])
{
  unit_m4(r_mat);
  for (int r = 0; r < 3; r++) {
    for (int c = 0; c < 3; c++) {
      r_mat[c][r] = float(rows[r][c]);
    }
  }
}

/* The direction a world ray should take through the matrix's inverse: the linear system solved in
 * double precision with partial pivoting, normalized. False when the system is singular there. */
static bool reference_direction(const float m[4][4], const double ray[3], double r_dir[3])
{
  double a[3][4];
  for (int r = 0; r < 3; r++) {
    for (int c = 0; c < 3; c++) {
      a[r][c] = double(m[c][r]);
    }
    a[r][3] = ray[r];
  }
  for (int col = 0; col < 3; col++) {
    int pivot = col;
    for (int r = col + 1; r < 3; r++) {
      if (std::abs(a[r][col]) > std::abs(a[pivot][col])) {
        pivot = r;
      }
    }
    if (a[pivot][col] == 0.0) {
      return false;
    }
    for (int c = 0; c < 4; c++) {
      std::swap(a[col][c], a[pivot][c]);
    }
    for (int r = col + 1; r < 3; r++) {
      const double f = a[r][col] / a[col][col];
      for (int c = col; c < 4; c++) {
        a[r][c] -= f * a[col][c];
      }
    }
  }
  for (int r = 2; r >= 0; r--) {
    double v = a[r][3];
    for (int c = r + 1; c < 3; c++) {
      v -= a[r][c] * r_dir[c];
    }
    r_dir[r] = v / a[r][r];
  }
  const double length = std::sqrt(r_dir[0] * r_dir[0] + r_dir[1] * r_dir[1] + r_dir[2] * r_dir[2]);
  if (!(length > 0.0) || !std::isfinite(length)) {
    return false;
  }
  for (int i = 0; i < 3; i++) {
    r_dir[i] /= length;
  }
  return true;
}

/* What the bake needs of a matrix it accepts, checked on Blender's own inverse and Blender's own
 * single-precision multiply and normalization: the inverse is an inverse both ways (within
 * 1e-3), and every unit ray of a spread (the axes, diagonals, the reviews' rays and a
 * deterministic scatter) keeps a direction after normalization, within about 2.6 degrees of the
 * double-precision solve. */
static bool rays_through_blenders_inverse_are_sound(const float m[4][4])
{
  if (!BKE_object_angelo_bake_matrix_usable(m, true)) {
    return false; /* Every caller asks of a matrix the rule must accept. */
  }
  float inverse[4][4];
  if (!invert_m4_m4(inverse, m)) {
    return false;
  }
  for (int r = 0; r < 3; r++) {
    for (int c = 0; c < 3; c++) {
      double forward = 0.0, backward = 0.0;
      for (int k = 0; k < 3; k++) {
        forward += double(m[k][r]) * double(inverse[c][k]);
        backward += double(inverse[k][r]) * double(m[c][k]);
      }
      const double expected = r == c ? 1.0 : 0.0;
      if (!(std::abs(forward - expected) <= 1e-3) || !(std::abs(backward - expected) <= 1e-3)) {
        return false;
      }
    }
  }
  double rays[40][3] = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}, {1, 1, 0}, {1, 0, 1}, {0, 1, 1},
                        {1, 1, 1}, {4, 1, 1}, {1, -1, 0}, {-1, 2, 3}};
  uint32_t state = 12345u;
  for (int i = 10; i < 40; i++) {
    for (int j = 0; j < 3; j++) {
      state = state * 1664525u + 1013904223u;
      rays[i][j] = double(state >> 8) / double(1u << 24) * 2.0 - 1.0;
    }
  }
  for (const double *ray_in : rays) {
    const double norm = std::sqrt(ray_in[0] * ray_in[0] + ray_in[1] * ray_in[1] +
                                  ray_in[2] * ray_in[2]);
    const double ray[3] = {ray_in[0] / norm, ray_in[1] / norm, ray_in[2] / norm};
    const float ray_f[3] = {float(ray[0]), float(ray[1]), float(ray[2])};
    float local[3];
    mul_v3_mat3_m4v3(local, inverse, ray_f);
    if (normalize_v3(local) == 0.0f) {
      return false;
    }
    double expected[3];
    if (!reference_direction(m, ray, expected)) {
      return false;
    }
    const double agree = double(local[0]) * expected[0] + double(local[1]) * expected[1] +
                         double(local[2]) * expected[2];
    if (!(agree >= 0.999)) {
      return false;
    }
  }
  return true;
}

TEST(angelo_bake_matrix, an_accepted_matrix_has_a_sound_inverse)
{
  /* Codex r7 MUST 1: within both stretch bounds, but Eigen's single-precision inverse can round
   * (1 + h)^2 to 1 + 2h, get the determinant's sign and size wrong and send a unit Z ray to about
   * 2^67, whose squared length overflows. Whatever this platform's inverse is, the rule accepts
   * the matrix only if that inverse is sound. */
  const double u = std::ldexp(1.0, -29), h = std::ldexp(1.0, -12), g = std::ldexp(1.0, -23),
               d = std::ldexp(1.0, -38);
  const double rows[3][3] = {
      {u, 0.0, u}, {u * (1 + h), u, 0.0}, {u * (1 + 2 * h + g), u * (1 + h), u * (g - d)}};
  float m[4][4];
  from_rows(m, rows);
  EXPECT_TRUE(!BKE_object_angelo_bake_matrix_usable(m, true) ||
              rays_through_blenders_inverse_are_sound(m));
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, false));
}

TEST(angelo_bake_matrix, a_near_singular_matrix_is_judged_by_its_single_precision_inverse)
{
  /* Codex r7 MUST 2: determinant 2^-56, which a double-precision cofactor expansion loses to
   * rounding; no determinant decides. Single precision can't represent this inverse (its entries
   * are near 2^56 and cancel): the rule accepts it only where Blender's inverse is sound. The same
   * shape with a determinant single precision keeps (2^-8) is usable. */
  const double e = std::ldexp(1.0, -56);
  const double rows[3][3] = {{1.0, 1.0, e}, {1.0, 1.0, 0.0}, {0.0, 1.0, 1.0}};
  float m[4][4];
  from_rows(m, rows);
  EXPECT_TRUE(!BKE_object_angelo_bake_matrix_usable(m, true) ||
              rays_through_blenders_inverse_are_sound(m));
  const double kept = std::ldexp(1.0, -8);
  const double usable[3][3] = {{1.0, 1.0, kept}, {1.0, 1.0, 0.0}, {0.0, 1.0, 1.0}};
  from_rows(m, usable);
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, true));
  EXPECT_TRUE(rays_through_blenders_inverse_are_sound(m));
}

TEST(angelo_bake_matrix, rays_keep_their_direction_through_single_precision)
{
  /* Codex r8 MUST 1: the inverse's product with the matrix is close to the identity one way and
   * off by 4 the other way, so a ray along (0, 1, 1) is cast about 76 degrees off. MUST 2: an
   * exact inverse whose large terms cancel in the single-precision multiply, zeroing a ray along
   * (4, 1, 1). Either way the rule accepts only an inverse whose rays are sound. */
  const double e = std::ldexp(1.0, -28), k = std::ldexp(1.0, -26);
  const double turned[3][3] = {{e, 1.0, k}, {0.0, 1.0, 1.0}, {0.0, 0.0, 1.0}};
  float m[4][4];
  from_rows(m, turned);
  EXPECT_TRUE(!BKE_object_angelo_bake_matrix_usable(m, true) ||
              rays_through_blenders_inverse_are_sound(m));
  const double L = std::ldexp(1.0, 30), S = std::ldexp(1.0, 57);
  const double cancelling[3][3] = {
      {0.5, 0.5, 0.0}, {1.0 / (2.0 * L), -1.0 / (2.0 * L), S}, {0.0, 0.0, S}};
  from_rows(m, cancelling);
  EXPECT_TRUE(!BKE_object_angelo_bake_matrix_usable(m, true) ||
              rays_through_blenders_inverse_are_sound(m));
}

TEST(angelo_bake_matrix, a_ray_just_over_the_normalization_threshold_keeps_room)
{
  /* Codex r9: the Y stretch squared just under 1e35 (9203329 * 2^35, squared about 9.99976e34);
   * the inverse's error (its determinant rounded in single precision) then leaves a Y ray with a
   * squared length of about 9.99996e-36, which normalize_v3 zeroes. The bound keeps 1% of room,
   * so this is refused; whatever is accepted keeps its rays. */
  const double L = 9203329.0 * std::ldexp(1.0, 35), e = std::ldexp(1.0, -8);
  const double rows[3][3] = {{1.0, 0.0, 1.0}, {0.0, L, 0.0}, {1.0, 0.0, 1.0 + e}};
  float m[4][4];
  from_rows(m, rows);
  EXPECT_FALSE(BKE_object_angelo_bake_matrix_usable(m, true));
  const double room[3][3] = {{1.0, 0.0, 1.0}, {0.0, L * 0.99, 0.0}, {1.0, 0.0, 1.0 + e}};
  from_rows(m, room);
  EXPECT_TRUE(!BKE_object_angelo_bake_matrix_usable(m, true) ||
              rays_through_blenders_inverse_are_sound(m));
}

TEST(angelo_bake_matrix, a_stretch_just_under_the_cap_is_usable)
{
  /* Codex r10: pins the cap itself. 3.1464e17 squared is about 9.8998e34, just under 9.9e34. */
  float m[4][4];
  diagonal(m, 1.0f, 3.1464e17f, 1.0f);
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, true));
  EXPECT_TRUE(rays_through_blenders_inverse_are_sound(m));
}

TEST(angelo_bake_matrix, every_accepted_case_here_has_sound_rays)
{
  /* The usable cases of this file, judged by what the bake will do with them. */
  float m[4][4];
  diagonal(m, -2.0f, 3.0f, 0.5f);
  m[3][0] = 100.0f;
  EXPECT_TRUE(rays_through_blenders_inverse_are_sound(m));
  diagonal(m, std::ldexp(1.0f, 58), std::ldexp(1.0f, 58), 1.0f);
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, true));
  EXPECT_TRUE(rays_through_blenders_inverse_are_sound(m));
  diagonal(m, 1e-12f, 1e-12f, 1e-12f);
  EXPECT_TRUE(rays_through_blenders_inverse_are_sound(m));
  const float e = std::ldexp(1.0f, -30);
  diagonal(m, 3.0f, e, 3.0f);
  m[1][0] = e;
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, true));
  EXPECT_TRUE(rays_through_blenders_inverse_are_sound(m));
  /* The same rotation, 0.1 radians in the plane of the two extreme scales, on both sides of the
   * bound: 100 : 0.01 mixes to about 2e3 (usable and sound), 1e4 : 1e-4 to about 2e7 (refused,
   * its rotated large terms cancel). */
  const double c = std::cos(0.1), s = std::sin(0.1);
  const double mixed[3][3] = {{100.0 * c, -0.01 * s, 0.0}, {100.0 * s, 0.01 * c, 0.0}, {0.0, 0.0, 1.0}};
  from_rows(m, mixed);
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, true));
  EXPECT_TRUE(rays_through_blenders_inverse_are_sound(m));
  const double mixed_far[3][3] = {
      {1e4 * c, -1e-4 * s, 0.0}, {1e4 * s, 1e-4 * c, 0.0}, {0.0, 0.0, 1.0}};
  from_rows(m, mixed_far);
  EXPECT_FALSE(BKE_object_angelo_bake_matrix_usable(m, true));
}

TEST(angelo_bake_matrix, a_far_translation_is_judged_relative_to_itself)
{
  /* A rotated, scaled object 1e5 from the origin: its inverse's translation carries rounding in
   * proportion to that distance, and is still an inverse. */
  float m[4][4];
  const double c = std::cos(0.7), s = std::sin(0.7);
  const double rows[3][3] = {{2.0 * c, -2.0 * s, 0.0}, {2.0 * s, 2.0 * c, 0.0}, {0.0, 0.0, 0.5}};
  from_rows(m, rows);
  m[3][0] = 1e5f;
  m[3][1] = -3e4f;
  m[3][2] = 7e3f;
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, true));
  EXPECT_TRUE(rays_through_blenders_inverse_are_sound(m));
}

TEST(angelo_bake_matrix, large_but_usable_scales_are_accepted)
{
  /* 2^58 (about 2.9e17): every ray through the inverse keeps a squared length above 1e-35. */
  float m[4][4];
  diagonal(m, std::ldexp(1.0f, 58), std::ldexp(1.0f, 58), 1.0f);
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, true));
  diagonal(m, 1e-12f, 1e-12f, 1e-12f);
  EXPECT_TRUE(BKE_object_angelo_bake_matrix_usable(m, true));
}

}  // namespace blender::bke::tests
