/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Angelo: Limit Rotation's Swing Twist (Y) mode (BKE_constraint_rotlimit_twist_y,
 * BKE_constraint_twist_y_correction). */

#include <cmath>

#include "testing/testing.h"

#include "BLI_math_matrix_c.hh"
#include "BLI_math_rotation_c.hh"
#include "BLI_math_vector_c.hh"

#include "BKE_constraint.h"

namespace blender::bke::tests {

static float deg(const float d)
{
  return d * float(M_PI) / 180.0f;
}

/* A rotation that swings by `swing` degrees about `axis` (an X/Z direction) after twisting by `twist` degrees about
 * its own Y, with `loc` and `size`. */
static void build(float r_mat[4][4],
                  const float swing,
                  const float axis[3],
                  const float twist,
                  const float loc[3],
                  const float size[3])
{
  float q_swing[4], q_twist[4], q[4];
  axis_angle_to_quat(q_swing, axis, deg(swing));
  axis_angle_to_quat_single(q_twist, 'Y', deg(twist));
  mul_qt_qtqt(q, q_swing, q_twist);
  loc_quat_size_to_mat4(r_mat, loc, q, size);
}

/* The twist of `mat` in its frame anchored on the Y column (X with its Y part taken out, Z = X x Y). */
static float twist_of(const float mat[4][4])
{
  float rot[3][3], q[4];
  copy_v3_v3(rot[1], mat[1]);
  normalize_v3(rot[1]);
  copy_v3_v3(rot[0], mat[0]);
  madd_v3_v3fl(rot[0], rot[1], -dot_v3v3(rot[0], rot[1]));
  normalize_v3(rot[0]);
  cross_v3_v3v3(rot[2], rot[0], rot[1]);
  mat3_normalized_to_quat(q, rot);
  return quat_split_swing_and_twist(q, 1, nullptr, nullptr);
}

static void y_axis(const float mat[4][4], float r_y[3])
{
  copy_v3_v3(r_y, mat[1]);
  normalize_v3(r_y);
}

TEST(angelo_constraint_twist, bent_elbow_twist_is_held_and_swing_kept)
{
  /* A forearm bent 150 degrees at the elbow (swing about X) and twisted 120: held to 80, the bend kept. An Euler Y
   * limit reads this pose's twist half a turn away and would flip it. */
  const float x[3] = {1.0f, 0.0f, 0.0f}, loc[3] = {0.1f, 0.2f, 0.3f}, size[3] = {1.0f, 2.0f, 0.5f};
  float mat[4][4], before_y[3], after_y[3];
  build(mat, 150.0f, x, 120.0f, loc, size);
  y_axis(mat, before_y);
  BKE_constraint_rotlimit_twist_y(mat, deg(-80.0f), deg(80.0f));
  y_axis(mat, after_y);
  EXPECT_NEAR(twist_of(mat), deg(80.0f), 1e-4f);
  EXPECT_V3_NEAR(before_y, after_y, 1e-5f);
  float out_size[3];
  mat4_to_size(out_size, mat);
  EXPECT_V3_NEAR(out_size, size, 1e-5f);
  EXPECT_V3_NEAR(mat[3], loc, 1e-6f);
}

TEST(angelo_constraint_twist, any_swing_direction_keeps_the_axis)
{
  const float loc[3] = {0.0f, 0.0f, 0.0f}, size[3] = {1.0f, 1.0f, 1.0f};
  for (int i = 0; i < 12; i++) {
    const float a = deg(30.0f * i);
    const float axis[3] = {std::cos(a), 0.0f, std::sin(a)};
    for (const float swing : {20.0f, 90.0f, 135.0f, 170.0f}) {
      float mat[4][4], before_y[3], after_y[3];
      build(mat, swing, axis, -150.0f, loc, size);
      y_axis(mat, before_y);
      BKE_constraint_rotlimit_twist_y(mat, deg(-45.0f), deg(45.0f));
      y_axis(mat, after_y);
      EXPECT_NEAR(twist_of(mat), deg(-45.0f), 1e-4f);
      EXPECT_V3_NEAR(before_y, after_y, 1e-5f);
    }
  }
}

TEST(angelo_constraint_twist, inside_the_range_nothing_changes)
{
  const float z[3] = {0.0f, 0.0f, 1.0f}, loc[3] = {1.0f, 0.0f, 0.0f}, size[3] = {1.0f, 1.0f, 1.0f};
  float mat[4][4], copy[4][4];
  build(mat, 100.0f, z, 30.0f, loc, size);
  copy_m4_m4(copy, mat);
  BKE_constraint_rotlimit_twist_y(mat, deg(-40.0f), deg(40.0f));
  EXPECT_M4_NEAR(mat, copy, 1e-6f);
}

TEST(angelo_constraint_twist, a_range_across_the_half_turn_loops)
{
  /* A range from 150 to 210 degrees (across the half turn): 170 is inside, 100 goes to 150, -100 (260) to 210. */
  const float x[3] = {1.0f, 0.0f, 0.0f}, loc[3] = {0.0f, 0.0f, 0.0f}, size[3] = {1.0f, 1.0f, 1.0f};
  const float cases[3][2] = {{170.0f, 170.0f}, {100.0f, 150.0f}, {-100.0f, -150.0f}};
  for (const auto &c : cases) {
    float mat[4][4];
    build(mat, 40.0f, x, c[0], loc, size);
    BKE_constraint_rotlimit_twist_y(mat, deg(150.0f), deg(210.0f));
    const float got = twist_of(mat);
    EXPECT_NEAR(std::cos(got), std::cos(deg(c[1])), 1e-4f);
    EXPECT_NEAR(std::sin(got), std::sin(deg(c[1])), 1e-4f);
  }
}

TEST(angelo_constraint_twist, a_mirrored_basis_stays_mirrored)
{
  /* A negative Z scale (a mirrored bone): held, its determinant stays negative, its Y direction and its signed scale
   * are kept, and its twist is the held one. */
  const float x[3] = {1.0f, 0.0f, 0.0f}, loc[3] = {0.5f, 0.0f, 0.0f}, size[3] = {1.0f, 1.5f, -2.0f};
  float mat[4][4], before_y[3], after_y[3], out_size[3];
  build(mat, 60.0f, x, 120.0f, loc, size);
  y_axis(mat, before_y);
  BKE_constraint_rotlimit_twist_y(mat, deg(-80.0f), deg(80.0f));
  y_axis(mat, after_y);
  EXPECT_LT(determinant_m4(mat), 0.0f);
  EXPECT_V3_NEAR(before_y, after_y, 1e-5f);
  EXPECT_NEAR(twist_of(mat), deg(80.0f), 1e-4f);
  mat4_to_size(out_size, mat);
  EXPECT_NEAR(out_size[0], 1.0f, 1e-5f);
  EXPECT_NEAR(out_size[1], 1.5f, 1e-5f);
  EXPECT_NEAR(out_size[2], 2.0f, 1e-5f);
  EXPECT_V3_NEAR(mat[3], loc, 1e-6f);
}

/* `mat`'s 3x3 columns turned by `degrees` about the world Y axis. */
static void turn_y(float mat[4][4], const float degrees)
{
  float rot[3][3];
  axis_angle_to_mat3_single(rot, 'Y', deg(degrees));
  for (int i = 0; i < 3; i++) {
    mul_m3_v3(rot, mat[i]);
  }
}

TEST(angelo_constraint_twist, a_sheared_basis_keeps_its_shear)
{
  /* X (1, 0, 0), Y (0, 1, 0), Z (1, 0, 1): twist 0 within +-10, nothing changes (no shear cleanup in this mode);
   * the same basis turned 50 about Y is turned back by exactly -40, every column with it, so its shear stays. */
  float mat[4][4], before[4][4];
  unit_m4(mat);
  mat[2][0] = 1.0f;
  copy_m4_m4(before, mat);
  BKE_constraint_rotlimit_twist_y(mat, deg(-10.0f), deg(10.0f));
  EXPECT_M4_NEAR(mat, before, 1e-6f);
  turn_y(mat, 50.0f);
  EXPECT_NEAR(BKE_constraint_twist_y_correction(mat, nullptr, deg(-10.0f), deg(10.0f)), deg(-40.0f), 1e-5f);
  BKE_constraint_rotlimit_twist_y(mat, deg(-10.0f), deg(10.0f));
  turn_y(before, 10.0f);
  EXPECT_M4_NEAR(mat, before, 1e-5f);
}

TEST(angelo_constraint_twist, a_collapsed_x_reads_the_frame_from_z)
{
  /* No X column: the frame comes from Y x Z, so a basis turned 60 about Y is held at 20 and its Z column kept. */
  float mat[4][4];
  unit_m4(mat);
  zero_v3(mat[0]);
  turn_y(mat, 60.0f);
  BKE_constraint_rotlimit_twist_y(mat, deg(-20.0f), deg(20.0f));
  const float z[3] = {std::sin(deg(20.0f)), 0.0f, std::cos(deg(20.0f))};
  EXPECT_V3_NEAR(mat[2], z, 1e-5f);
  EXPECT_NEAR(len_v3(mat[0]), 0.0f, 1e-6f);
}

TEST(angelo_constraint_twist, an_undefined_twist_is_left_alone)
{
  /* No Y column, or a half-turn swing (where the twist has no value): the input is returned as it is. */
  float mat[4][4], before[4][4];
  unit_m4(mat);
  zero_v3(mat[1]);
  copy_m4_m4(before, mat);
  BKE_constraint_rotlimit_twist_y(mat, deg(-5.0f), deg(5.0f));
  EXPECT_M4_NEAR(mat, before, 0.0f);
  const float x[3] = {1.0f, 0.0f, 0.0f}, loc[3] = {0.0f, 0.0f, 0.0f}, size[3] = {1.0f, 1.0f, 1.0f};
  build(mat, 180.0f, x, 60.0f, loc, size);
  float angle;
  EXPECT_FALSE(BKE_constraint_twist_y_angle(mat, nullptr, &angle));
  copy_m4_m4(before, mat);
  BKE_constraint_rotlimit_twist_y(mat, deg(-5.0f), deg(5.0f));
  EXPECT_M4_NEAR(mat, before, 0.0f);
}

TEST(angelo_constraint_twist, the_frame_rule_is_relative_to_the_basis)
{
  /* A Y column under a millionth of the largest component is undefined; a uniformly tiny basis keeps its frame. */
  float mat[4][4], angle;
  unit_m4(mat);
  turn_y(mat, 30.0f);
  mul_v3_fl(mat[1], 1e-7f);
  EXPECT_FALSE(BKE_constraint_twist_y_angle(mat, nullptr, &angle));
  unit_m4(mat);
  turn_y(mat, 30.0f);
  for (int i = 0; i < 3; i++) {
    mul_v3_fl(mat[i], 1e-9f);
  }
  ASSERT_TRUE(BKE_constraint_twist_y_angle(mat, nullptr, &angle));
  EXPECT_NEAR(angle, deg(30.0f), 1e-4f);
  /* The roll uses the axis the rule accepted: held at 10, the basis's size kept. */
  BKE_constraint_rotlimit_twist_y(mat, deg(-10.0f), deg(10.0f));
  ASSERT_TRUE(BKE_constraint_twist_y_angle(mat, nullptr, &angle));
  EXPECT_NEAR(angle, deg(10.0f), 1e-4f);
  EXPECT_NEAR(len_v3(mat[1]), 1e-9f, 1e-14f);
}

TEST(angelo_constraint_twist, endpoints_near_the_half_turn_stay_cyclic)
{
  /* Endpoints are always real and the range a directed arc, as Blender's other rotation limits read them: with a
   * lower end at the half turn, 170 goes to the half turn (10 away); a range across the half turn (150 to 210) holds
   * 170 as it is; a range written a full turn down ([-370, -350], i.e. -10 to 10) holds neutral as it is. */
  const float x[3] = {1.0f, 0.0f, 0.0f}, loc[3] = {0.0f, 0.0f, 0.0f}, size[3] = {1.0f, 1.0f, 1.0f};
  float mat[4][4];
  build(mat, 30.0f, x, 170.0f, loc, size);
  EXPECT_NEAR(BKE_constraint_twist_y_correction(mat, nullptr, -float(M_PI), deg(45.0f)), deg(10.0f), 1e-4f);
  EXPECT_NEAR(BKE_constraint_twist_y_correction(mat, nullptr, deg(150.0f), deg(210.0f)), 0.0f, 1e-6f);
  build(mat, 30.0f, x, 0.0f, loc, size);
  EXPECT_NEAR(BKE_constraint_twist_y_correction(mat, nullptr, deg(-370.0f), deg(-350.0f)), 0.0f, 1e-5f);
  /* A fixed endpoint across the seam is reached the short way: 170 to -170 (or 190) is +20, never -340, so a
   * fractional influence scales the short roll; -170 to 170 is -20. */
  build(mat, 30.0f, x, 170.0f, loc, size);
  EXPECT_NEAR(BKE_constraint_twist_y_correction(mat, nullptr, deg(-170.0f), deg(-170.0f)), deg(20.0f), 1e-4f);
  EXPECT_NEAR(BKE_constraint_twist_y_correction(mat, nullptr, deg(190.0f), deg(190.0f)), deg(20.0f), 1e-4f);
  build(mat, 30.0f, x, -170.0f, loc, size);
  EXPECT_NEAR(BKE_constraint_twist_y_correction(mat, nullptr, deg(170.0f), deg(170.0f)), deg(-20.0f), 1e-4f);
  /* Just under a half turn either way keeps its sign (no float rounding up to the half turn). */
  const float under = std::nextafter(float(M_PI), 0.0f);
  build(mat, 0.0f, x, 0.0f, loc, size);
  EXPECT_GT(BKE_constraint_twist_y_correction(mat, nullptr, under, under), deg(179.0f));
  EXPECT_LT(BKE_constraint_twist_y_correction(mat, nullptr, -under, -under), deg(-179.0f));
  /* Distinct endpoints a float hair apart in distance: the truly nearer one is chosen (here the
   * upper, wrapped to -135), and two bounds either side of the half turn still roll a neutral basis. */
  EXPECT_LT(BKE_constraint_twist_y_correction(mat, nullptr, 2.3561944961547852f, 3.9269909858703613f),
            deg(-134.0f));
  const float over = std::nextafter(float(M_PI), 4.0f);
  EXPECT_GT(std::fabs(BKE_constraint_twist_y_correction(mat, nullptr, under, over)), deg(179.0f));
  /* A twist a hair inside the half turn (quaternion (2^-28, 0, -1, 0): 7.45e-9 above -pi) is read inside it,
   * so +-45 takes the nearer lower end: a positive roll of about 135, never -135. */
  float q[4] = {std::ldexp(1.0f, -28), 0.0f, -1.0f, 0.0f};
  normalize_qt(q);
  float rot[3][3];
  quat_to_mat3(rot, q);
  unit_m4(mat);
  copy_m4_m3(mat, rot);
  EXPECT_GT(BKE_constraint_twist_y_correction(mat, nullptr, deg(-45.0f), deg(45.0f)), deg(134.0f));
}

TEST(angelo_constraint_twist, the_correction_is_read_against_a_reference)
{
  /* A frame turned 100 about Y against a reference turned 30: its twist is 70, so +-20 needs -50. */
  float mat[4][4], ref[3][3];
  unit_m4(mat);
  turn_y(mat, 100.0f);
  axis_angle_to_mat3_single(ref, 'Y', deg(30.0f));
  EXPECT_NEAR(BKE_constraint_twist_y_correction(mat, ref, deg(-20.0f), deg(20.0f)), deg(-50.0f), 1e-5f);
  EXPECT_NEAR(BKE_constraint_twist_y_correction(mat, ref, deg(-90.0f), deg(90.0f)), 0.0f, 1e-7f);
}

}  // namespace blender::bke::tests
