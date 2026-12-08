/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include "BLI_math_moving_triangle.hh"

namespace blender::math::tests {

static const double3 still(0.0);

/* The answer a case that needs the exact decision must give. With GMP (release builds), exactly
 * it; without (the lite preset), unknown is allowed too, but never the opposite definite answer.
 * Every other case asserts its answer exactly in both builds (EXPECT_EQ). */
#ifdef WITH_GMP
#  define EXPECT_CONTACT(expected, result) EXPECT_EQ(expected, result)
#else
#  define EXPECT_CONTACT(expected, result) \
    do { \
      const MovingContact contact_ = (result); \
      EXPECT_TRUE(contact_ == (expected) || contact_ == MovingContact::Unknown); \
    } while (false)
#endif

/* The test as Flesh calls it: every input a float widened to double (positions and pushes are
 * floats). */
static MovingContact meets_float(const double3 &p,
                        const double3 &dp,
                        const double3 &a,
                        const double3 &da,
                        const double3 &b,
                        const double3 &db,
                        const double3 &c,
                        const double3 &dc)
{
  auto f = [](const double3 &v) { return double3(float3(v)); };
  return moving_point_meets_triangle_ex(f(p), f(dp), f(a), f(da), f(b), f(db), f(c), f(dc));
}

/* A still face: the point crosses it, misses it, or stops short of it. */
TEST(math_moving_triangle, StillFace)
{
  const double3 a(-1, -1, 0), b(1, -1, 0), c(0, 1, 0);
  EXPECT_EQ(MovingContact::Yes, moving_point_meets_triangle_ex({0, 0, 1}, {0, 0, -2}, a, still, b, still, c, still));
  EXPECT_EQ(MovingContact::No, moving_point_meets_triangle_ex({3, 0, 1}, {0, 0, -2}, a, still, b, still, c, still));
  EXPECT_EQ(MovingContact::No, moving_point_meets_triangle_ex({0, 0, 1}, {0, 0, -0.5}, a, still, b, still, c, still));
  /* Sliding along the face's plane above it never meets it. */
  EXPECT_EQ(MovingContact::No, moving_point_meets_triangle_ex({-2, 0, 0.1}, {4, 0, 0}, a, still, b, still, c, still));
}

/* The same crossings at any scale: no fixed epsilon rejects a short move across a small face. */
TEST(math_moving_triangle, ScaleFree)
{
  for (const double scale : {1e-6, 1e-3, 1.0, 1e3, 1e6}) {
    const double3 a = double3(-1, -1, 0) * scale, b = double3(1, -1, 0) * scale,
                  c = double3(0, 1, 0) * scale;
    EXPECT_EQ(MovingContact::Yes, meets_float(double3(0.2, 0.1, 0.3) * scale,
                                            double3(0, 0, -0.6) * scale,
                                            a,
                                            still,
                                            b,
                                            still,
                                            c,
                                            still));
    EXPECT_EQ(MovingContact::No, meets_float(double3(0.2, 0.1, 0.3) * scale,
                                             double3(0, 0, -0.2) * scale,
                                             a,
                                             still,
                                             b,
                                             still,
                                             c,
                                             still));
  }
}

/* A face carried across a still point's short move, and one carried away from it. */
TEST(math_moving_triangle, TranslatingFace)
{
  const double3 a(1, -1, -1), b(1, 1, -1), c(1, 0, 1);
  const double3 toward(-1.5, 0, 0), away(1.5, 0, 0);
  EXPECT_EQ(MovingContact::Yes,
            meets_float({0, 0, 0}, {0.1, 0, 0}, a, toward, b, toward, c, toward));
  EXPECT_EQ(MovingContact::No, meets_float({0, 0, 0}, {0.1, 0, 0}, a, away, b, away, c, away));
}

/* Corners moving differently: only one corner swings across the point's path. The initial face,
 * and the face moved by the motion at its nearest point to the start, both miss the path; the
 * moving face does not. */
TEST(math_moving_triangle, UnequalCornerMotion)
{
  const double3 a(0.1, 0, 0.02), b(0.3, -0.2, 0.02), c(0.3, 0.2, 0.02);
  const double3 swing(-0.32, 0, 0);
  const double3 p(0, 0, 0), dp(0.29, 0.30, 0.04);
  EXPECT_EQ(MovingContact::Yes, moving_point_meets_triangle_ex(p, dp, a, still, b, still, c, swing));
  EXPECT_EQ(MovingContact::No, moving_point_meets_triangle_ex(p, dp, a, still, b, still, c, still));
  /* The same motion turned and scaled (a held-out frame): still met. */
  auto turn = [](const double3 &v) { return double3(-v.y, v.x, v.z) * 250.0; };
  EXPECT_EQ(MovingContact::Yes, moving_point_meets_triangle_ex(
      turn(p), turn(dp), turn(a), still, turn(b), still, turn(c), turn(swing)));
}

/* A face that collapses to a line at the moment of meeting is never met. */
TEST(math_moving_triangle, DegenerateAtMeeting)
{
  const double3 a(-1, 0, 0), b(1, 0, 0), c(0, 1, 0);
  EXPECT_CONTACT(MovingContact::No, moving_point_meets_triangle_ex(
      {0, 0.5, 1}, {0, 0, -2}, a, still, b, still, c, double3(0, -2, 0)));
}

/* The point slides through the face in its own plane: met (an exact in-plane test, the cubic being
 * zero throughout); sliding past it in the plane: not met. */
TEST(math_moving_triangle, CoplanarMotion)
{
  const double3 a(0, 0, 0), b(1, 0, 0), c(0, 1, 0);
  EXPECT_EQ(MovingContact::Yes, moving_point_meets_triangle_ex({-1, 0.25, 0}, {3, 0, 0}, a, still, b, still, c, still));
  EXPECT_EQ(MovingContact::No, moving_point_meets_triangle_ex({-1, 2, 0}, {3, 0, 0}, a, still, b, still, c, still));
}

/* A cubic whose cubic term is tiny next to the rest: the crossings near t = 0.5 are isolated by
 * subdivision, at two scales. */
TEST(math_moving_triangle, NearlyQuadraticCubic)
{
  const double eps = std::ldexp(1.0, -60);
  for (const double scale : {1.0, 7.0}) {
    EXPECT_EQ(MovingContact::Yes, moving_point_meets_triangle_ex(double3(0.75, 0, 0.25) * scale,
                                            double3(-1, 1, -0.25) * scale,
                                            still,
                                            still,
                                            double3(1, 0, 0) * scale,
                                            double3(0, 0, 1) * scale,
                                            double3(0, 1, 0) * scale,
                                            double3(-eps, 0, 0) * scale));
  }
}

/* A face that collapses to a line while the point stays a unit above it: the collapse is no
 * meeting, whatever double the root search lands on (rates 15 and 7, held out). */
TEST(math_moving_triangle, CollapseOffThePlane)
{
  for (const double rate : {15.0, 7.0}) {
    EXPECT_CONTACT(MovingContact::No, moving_point_meets_triangle_ex(
        {0.25, 0, 1}, {0.25, 0, 0}, still, still, {1, 0, 0}, still, {0, 1, 0}, {0, -rate, 0}));
  }
}

/* A small face with the point a quarter of its width above its plane throughout: the cubic is
 * negligible next to the motion's size, but the point is never on the face (held out: turned and
 * scaled, and a narrower face). */
TEST(math_moving_triangle, SmallFaceNotCoplanar)
{
  for (const int bits : {20, 24}) {
    const double w = std::ldexp(1.0, -bits);
    const double3 b(1, 0, 0), c(0, w, 0), p(-1, w / 4, w / 4), dp(3, 0, 0);
    EXPECT_EQ(MovingContact::No, moving_point_meets_triangle_ex(p, dp, still, still, b, still, c, still));
    auto turn = [](const double3 &v) { return double3(v.z, -v.x, v.y) * 3.0; };
    EXPECT_EQ(MovingContact::No, moving_point_meets_triangle_ex(
        turn(p), turn(dp), still, still, turn(b), still, turn(c), still));
    /* The same face with the point in its plane: met. */
    EXPECT_EQ(MovingContact::Yes, moving_point_meets_triangle_ex(
        double3(-1, w / 4, 0), dp, still, still, b, still, c, still));
  }
}

/* The point stays in the face's plane while the plane turns; it meets the face at t = 0.5, where
 * the projection along the plane's largest normal over the step is edge-on (held out: the turn
 * about another axis). */
TEST(math_moving_triangle, TurningPlane)
{
  const double3 b(1, 0, 0), c(0, 1, 0), dc(0, -2, 0.5), dp = dc + double3(1, 0, 0);
  EXPECT_EQ(MovingContact::Yes, moving_point_meets_triangle_ex(
      c + double3(-0.5, 0, 0), dp, still, still, b, still, c, dc));
  auto swap = [](const double3 &v) { return double3(v.z, v.y, v.x); };
  EXPECT_EQ(MovingContact::Yes, moving_point_meets_triangle_ex(swap(c + double3(-0.5, 0, 0)),
                                          swap(dp),
                                          still,
                                          still,
                                          swap(b),
                                          still,
                                          swap(c),
                                          swap(dc)));
  /* The same turn with the point off the face's side: never met. */
  EXPECT_EQ(MovingContact::No, moving_point_meets_triangle_ex(
      c + double3(-2.5, 0, 0), dp, still, still, b, still, c, dc));
}

/* A crossing very near the start of the step (2^-100 and 2^-70 of it, both representable times):
 * found in doubles, in every build. */
TEST(math_moving_triangle, CrossingNearStart)
{
  for (const int bits : {100, 70}) {
    const double L = std::ldexp(1.0, bits);
    EXPECT_EQ(MovingContact::Yes, moving_point_meets_triangle_ex({0.25, 0.25, 1},
                                            {0, 0, -L},
                                            still,
                                            still,
                                            {1, 0, 0},
                                            {L, 0, 0},
                                            {0, 1, 0},
                                            {0, L, 0}));
  }
}

/* A crossing strictly inside the step, at no end and no turning point: found by refinement. */
TEST(math_moving_triangle, CrossingNeedsRefinement)
{
  const double3 a(-1, -1, 0), b(1, -1, 0), c(0, 1, 0);
  EXPECT_EQ(MovingContact::Yes, meets_float({0.1, 0, 1}, {0, 0, -3.3}, a, still, b, still, c, still));
  /* Two corners moving across each other: the cubic is -(u^3 - 0.36 u) / 2 with u = t - 0.5, its
   * turning points near 0.15 and 0.85, its one root in the step at 0.5 between them, where the
   * point is a quarter of the way along each moving edge (held out: moved and scaled by 3). */
  const double3 p(0.375, 0.375, -0.0275), dp(-0.25, 0, 0.555);
  const double3 b1(1, 0, 0), db1(0, 1, 0), c1(0, 1, 0), dc1(0, 0, 2);
  EXPECT_EQ(MovingContact::Yes, meets_float(p, dp, still, still, b1, db1, c1, dc1));
  const double3 shift(1, -2, 3);
  EXPECT_EQ(MovingContact::Yes, meets_float(
      p * 3.0 + shift, dp * 3.0, shift, still, b1 * 3.0 + shift, db1 * 3.0, c1 * 3.0 + shift, dc1 * 3.0));
}

/* A cubic negligible next to the motion's size whose face is large at every sampled time but met
 * at a time where it is small (2^-23 and, held out, 2^-30): the near-coplanar search finds no
 * contact, and the root search still runs. */
TEST(math_moving_triangle, NearZeroCubicRealRoot)
{
  for (const int bits : {23, 30}) {
    const double e = std::ldexp(1.0, -bits);
    /* u = t - 1/8: B = (u, e, 0), C = (0, u, e), P = (2u - 7e/4, (u + e)/4, e/4); met at u = e. */
    const double u0 = -0.125;
    const double3 b(u0, e, 0), db(1, 0, 0), c(0, u0, e), dc(0, 1, 0);
    const double3 p(2 * u0 - 1.75 * e, (u0 + e) / 4, e / 4), dp(2, 0.25, 0);
    EXPECT_EQ(MovingContact::Yes, moving_point_meets_triangle_ex(p, dp, still, still, b, db, c, dc));
  }
}

/* Corners moving far in one step, the crossing just before its end (at 1 - 2^-40, 2^-53, 2^-54 (no
 * double in forward time), 2^-60, 2^-80): the face's extent changes by more than 2^24 over the step,
 * so the exact decision finds it (ExactFallback). */
TEST(math_moving_triangle, CrossingNearEnd)
{
  for (const int bits : {53, 40, 54, 60, 80}) {
    const double L = std::ldexp(1.0, bits);
    /* x = L (1 - t): A = (0, 0, 1), B = (x, 0, 1), C = (0, x, 1), P = (.25, .25, x). */
    EXPECT_CONTACT(MovingContact::Yes, moving_point_meets_triangle_ex({0.25, 0.25, L},
                                            {0, 0, -L},
                                            {0, 0, 1},
                                            still,
                                            {L, 0, 1},
                                            {-L, 0, 0},
                                            {0, L, 1},
                                            {0, -L, 0}));
  }
}

/* Three crossings of the face's plane packed around mid-step, u (u - d) (u + d) with u = t - 1/2,
 * the face degenerate and the cubic exactly zero at u = 0; the point is inside the face only at
 * u = -d, a quarter along each edge (the face collapses at u = d). Isolated by subdivision
 * (d = 2^-30 and 2^-34; 2^-26, whose turning points doubles still separate, is a nearby control). */
TEST(math_moving_triangle, CollapsedTurningPoints)
{
  for (const int bits : {30, 26, 34}) {
    const double d = std::ldexp(1.0, -bits);
    const double3 a(0, d, -d);
    EXPECT_CONTACT(MovingContact::Yes, moving_point_meets_triangle_ex(a + double3(-d / 4, -d / 2, -0.5 + d),
                                            {0, 0, 1},
                                            a,
                                            still,
                                            a + double3(-0.5, 0, 0),
                                            {1, 0, 0},
                                            a + double3(0, -0.5 - d, 0),
                                            {0, 1, 0}));
    /* The same motion with the point off the face's side at u = -d: never met. */
    EXPECT_CONTACT(MovingContact::No, moving_point_meets_triangle_ex(a + double3(d, -d / 2, -0.5 + d),
                                             {0, 0, 1},
                                             a,
                                             still,
                                             a + double3(-0.5, 0, 0),
                                             {1, 0, 0},
                                             a + double3(0, -0.5 - d, 0),
                                             {0, 1, 0}));
  }
}

/* Roots packed around mid-step with a nonzero cubic at the rounded turning point,
 * (u + 11d)(u - 6d)(u - 5d) with u = t - 1/2: the point is a quarter along each edge at u = 5d, two
 * roots on the same side of mid-step (d = 2^-36; 2^-30 and 2^-40 held out). The same motion with
 * the point off the face's side is never met. */
TEST(math_moving_triangle, ClusteredRoots)
{
  for (const int bits : {36, 30, 40}) {
    const double d = std::ldexp(1.0, -bits), u0 = -0.5;
    const double3 b(u0 + 11 * d, 0, 0), c(0, u0 - 6 * d, 0);
    EXPECT_CONTACT(MovingContact::Yes, moving_point_meets_triangle_ex(
        {4 * d, -d / 4, u0 - 5 * d}, {0, 0, 1}, still, still, b, {1, 0, 0}, c, {0, 1, 0}));
    EXPECT_CONTACT(MovingContact::No, moving_point_meets_triangle_ex(
        {-4 * d, -d / 4, u0 - 5 * d}, {0, 0, 1}, still, still, b, {1, 0, 0}, c, {0, 1, 0}));
  }
}

/* All four carried by one huge displacement (2^54 along X; 2^60 and 2^40 held out), the point also
 * rising through the face: met at t = 0.75. The frame relative to the first corner cancels the
 * common motion exactly. */
TEST(math_moving_triangle, CommonDisplacement)
{
  for (const int bits : {54, 60, 40}) {
    const double3 shift(std::ldexp(1.0, bits), 0, 0);
    EXPECT_EQ(MovingContact::Yes, moving_point_meets_triangle_ex({0.75, 0.25, -3},
                                            shift + double3(0, 0, 4),
                                            still,
                                            shift,
                                            {1.5, 0, 0},
                                            shift,
                                            {0, 1, 0},
                                            shift));
  }
}

/* What doubles cannot certify is decided exactly (rational arithmetic): an off-face point with an
 * extent changing by over 2^24 in one step (no); a face growing from nothing with the point inside
 * throughout (yes); roots packed 2^-140 apart with no contact (no); a near-axis residue next to
 * unit coordinates decided as usual; a positive cubic whose interval midpoints pass near the face,
 * 2^-28 off its plane, outside the graze tolerance (no midpoint is ever taken for a root). */
TEST(math_moving_triangle, ExactFallback)
{
  const double L = std::ldexp(1.0, 60);
  EXPECT_CONTACT(MovingContact::No,
            moving_point_meets_triangle_ex(
                {-3, 0.25, L}, {0, 0, -L}, {0, 0, 1}, still, {L, 0, 1}, {-L, 0, 0}, {0, L, 1}, {0, -L, 0}));
  const double d = std::ldexp(1.0, -60);
  /* A near-axis residue next to unit coordinates (0.1 cos(pi / 2) in float is about 6e-18): decided
   * as usual in every build (its rounding is far below every feature here). */
  const double residue = double(float(6.123233995736766e-18)); /* 0.1 cos(pi / 2) in double. */
  EXPECT_EQ(MovingContact::Yes,
            moving_point_meets_triangle_ex(
                {0.25, 0.25, 1}, {0, 0, -2}, {residue, 0, 0}, still, {1, residue, 0}, still, {0, 1, residue}, still));
  EXPECT_EQ(MovingContact::No,
            moving_point_meets_triangle_ex(
                {0.75, 0.75, 1}, {0, 0, -2}, {residue, 0, 0}, still, {1, residue, 0}, still, {0, 1, residue}, still));
  /* Inside throughout, the face growing from nothing in Y (extent ratio 2/d): met. */
  EXPECT_CONTACT(MovingContact::Yes,
            moving_point_meets_triangle_ex(
                {1, 1, 0}, {-1, d / 4, 0}, {0, 1, 0}, still, {1, 1, 0}, {-1, 0, 0}, {2, 1, 0}, {-2, d, 0}));
  const double e = std::ldexp(1.0, -140);
  EXPECT_CONTACT(MovingContact::No,
            moving_point_meets_triangle_ex(
                {-1, 0, -2 * e}, {0, 0, 1}, still, still, {1, 0, 0}, still, {0, -e, 0}, {0, 1, 0}));
  const double u0 = -(0.25 + std::ldexp(1.0, -16)), r = -std::ldexp(1.0, -17);
  EXPECT_CONTACT(MovingContact::No,
            moving_point_meets_triangle_ex({r - u0, 0.25, r * u0 + std::ldexp(1.0, -28)},
                                           {-1, 0, r},
                                           still,
                                           still,
                                           {1, 0, u0},
                                           {0, 0, 1},
                                           {0, 1, 0},
                                           still));
  EXPECT_CONTACT(MovingContact::No, moving_point_meets_triangle_ex({-1, 2, 0}, {3, 0, 0}, still, still, {1, 0, 0}, still, {0, 1, 0}, still));
}

/* Faces too thin or collapsing where the point crosses them for doubles to see it, all met exactly:
 * a face 2^-60 thin crossed between two adjacent doubles (u = 7t - 29/8); a face collapsing at the
 * step's end, crossed 2^-55 before it; coordinates 1 and 2^-60 in one axis, whose difference doubles
 * round. The same face at 2^-50 is a control the double path already meets (within the graze
 * tolerance). */
TEST(math_moving_triangle, ThinAndCollapsingFaces)
{
  for (const int bits : {60, 50}) {
    const double e = std::ldexp(1.0, -bits);
    EXPECT_CONTACT(MovingContact::Yes,
              moving_point_meets_triangle_ex(
                  {0.25, 29.0 / 8, e / 4}, {0, -7, 0}, still, still, {1, 0, 0}, still, {0, -29.0 / 8, e}, {0, 7, 0}));
  }
  const double d = std::ldexp(1.0, -55);
  EXPECT_CONTACT(MovingContact::Yes,
            moving_point_meets_triangle_ex(
                {0.25, 2, 1}, {0, -2, -1}, still, still, {1, 7 * d, 4 * d}, still, {0, 1, 0}, {0, -1, 0}));
  const double g = std::ldexp(1.0, -60);
  EXPECT_CONTACT(MovingContact::Yes,
            moving_point_meets_triangle_ex(
                {0.25, g / 4, 1}, {0, 0, -1}, {0, 0, g}, still, {1, 0, g}, still, {0, 1, g}, {0, -1, 0}));
}

/* A near-axis residue whose subtraction rounds away flips f's sign (two roots near mid-step, both
 * inside a well-shaped face; e = 2^-60; at 2^-40 a control whose subtraction is exact); and a small
 * well-shaped face (2^-22) crossed between two adjacent doubles where both fail the plane test. */
TEST(math_moving_triangle, RoundingAtTheCrossing)
{
  for (const int bits : {60, 40}) {
    const double e = std::ldexp(1.0, -bits);
    EXPECT_CONTACT(MovingContact::Yes,
              moving_point_meets_triangle_ex(
                  {0.75, 1.0 / 16, 0.25}, {-1, 0, 0}, {0, e, 0}, still, {1, -0.25, 0}, {0, 1, 0}, {0, 0, 1}, still));
  }
  const double w = std::ldexp(1.0, -22);
  EXPECT_CONTACT(MovingContact::Yes,
            moving_point_meets_triangle_ex(
                {w / 4, w / 4, -29.0 / 8}, {0, 0, 7}, still, still, {w, 0, 0}, still, {0, w, 0}, still));
}

/* Round 13's witnesses: rounding of the positions at mid-step hides two roots from the subdivision
 * (a near-tangent sweep), rounding of an in-plane edge quadratic loses its two roots, a root
 * bracketed between adjacent doubles where both samples miss decisively but the point is on an
 * edge at the root (a nearly collapsed face, and a tiny well-shaped one); and planar collapses where
 * the area and an edge function share a root, decided "no" (never past the budget). */
TEST(math_moving_triangle, CertifiedNo)
{
  const double e = std::ldexp(1.0, -60);
  EXPECT_CONTACT(MovingContact::Yes,
                 moving_point_meets_triangle_ex(
                     {0.5, 1.0 / 16, 0.125}, {-0.5, 0, 0}, still, still, {1, e, 0}, {0, 0.5, 0}, {0, -e, 1}, still));
  EXPECT_CONTACT(MovingContact::Yes,
                 moving_point_meets_triangle_ex(
                     {1, -e, 0.25}, {-1, 0.25, 0}, still, still, {1, -0.25, 0}, {0, 1, 0}, {0, -e, 1}, still));
  const double d = std::ldexp(1.0, -55), e3 = 3 * d;
  EXPECT_CONTACT(MovingContact::Yes,
                 moving_point_meets_triangle_ex(
                     {0.75, 9.0 / 64, 0}, {-1, e3, 0}, still, still, {1, e3, 0}, {0, 1, 0}, {-1, -2, 0}, still));
  EXPECT_CONTACT(MovingContact::Yes,
                 moving_point_meets_triangle_ex({29.0 / 32, e / 4, 0},
                                                {-7.0 / 4, 0, 0},
                                                still,
                                                still,
                                                {-29.0 / 8, e, 0},
                                                {7, 0, 0},
                                                {0, -29.0 / 8, e},
                                                {0, 7, 0}));
  const double w = std::ldexp(1.0, -56);
  EXPECT_CONTACT(MovingContact::Yes,
                 moving_point_meets_triangle_ex(
                     {-29.0 / 8, w / 4, -29.0 / 8}, {7, 0, 7}, still, still, {w, w, 0}, still, {-w, w, 0}, still));
  /* Planar collapses beside a clear point: certified by the boxes in every build. */
  EXPECT_EQ(MovingContact::No,
            moving_point_meets_triangle_ex(
                {0, 0.25, 0}, still, still, still, {1, 0, 0}, still, {0, 1.0 / 8, 0}, {0, -3.0 / 8, 0}));
  EXPECT_EQ(MovingContact::No,
            moving_point_meets_triangle_ex(
                {17.0 / 16, 0, 0}, still, still, still, {1, 0, 0}, still, {0, 1, 0}, {0, -3, 0}));
}

/* Round 14's witnesses: a bisection midpoint whose determinant rounds to zero must not lose the
 * real root (the point hits a corner of a small face, s = 2^-18; and a near-tangent sweep whose
 * products round equal at a midpoint, d = 2^-40); exactly planar sweeps that stay clear of the face
 * are a definite "no" in every build (the interval certificate, no exact decision needed); and a
 * face collapsing at the step's end, whose rounded end position looks like a face holding the
 * point, is no meeting. */
TEST(math_moving_triangle, CertifiedByIntervals)
{
  const double s = std::ldexp(1.0, -18), m = 1 + std::ldexp(1.0, -19), u0 = -29.0 / 8;
  EXPECT_CONTACT(MovingContact::Yes,
                 moving_point_meets_triangle_ex(
                     {m * u0, u0, u0}, {7 * m, 7, 7}, still, still, {s, s, 0}, still, {0, 0, s}, still));
  const double d = std::ldexp(1.0, -40), g = std::ldexp(1.0, -19);
  EXPECT_CONTACT(MovingContact::Yes,
                 moving_point_meets_triangle_ex(
                     {0.5, d / 4, -0.5 + g}, {0, 0.25, 1}, still, {0, d, 0}, {1, 0, 0}, {0, 0.5, 0}, {0, 0, 1}, {0, d, 0}));
  EXPECT_EQ(MovingContact::No,
            moving_point_meets_triangle_ex(
                {-1.0 / 64, -1.0 / 64, 0}, {1.0 / 8, 0, 0}, still, still, {1, 0, 0}, still, {0, 1, 0}, still));
  EXPECT_EQ(MovingContact::No,
            moving_point_meets_triangle_ex(
                {0.25, -1.0 / 8, 0}, {0, 1.0 / 16, 0}, still, still, {1, 0, 0}, still, {0, 1, 0}, still));
  const double e = std::ldexp(1.0, -53);
  EXPECT_CONTACT(MovingContact::No,
                 moving_point_meets_triangle_ex(
                     {0.5, 0.5, 0.5}, {0, 0, -0.5}, still, still, {1, 1, 0}, {0, e, 0}, {3, 3, 1}, {0, 3 * e, -1}));
}

/* Round 15's witnesses: a collapse whose relative subtraction rounds into a face that seems to
 * hold the point (no double "yes" from inexact inputs: "no"); near-parallel planar sweeps that stay
 * clear of an edge, certified in every build (the edge bounded as a function of the shared t);
 * and doubles outside float's range (underflow, overflow), decided exactly. */
TEST(math_moving_triangle, RoundingAndRange)
{
  const double e = std::ldexp(1.0, -60), L = 1.0 / 16;
  EXPECT_CONTACT(MovingContact::No,
                 moving_point_meets_triangle_ex(
                     {-3 * e / 4, -e / 2, L}, {0, 0, -L}, {-e, -e, 0}, still, {L, 0, 0}, {-L, 0, 0}, {0, L, 0}, {0, -L, 0}));
  const double g = std::ldexp(1.0, -54);
  EXPECT_CONTACT(MovingContact::No,
                 moving_point_meets_triangle_ex(
                     {g / 4, -g, 0}, {g / 4, 0, 0}, {0, -g, 0}, still, {g, 1, 0}, {0, -1, 0}, {2 * g, g, g}, {0, 0, -g}));
  const double d = std::ldexp(1.0, -12), h = std::ldexp(1.0, -16);
  EXPECT_EQ(MovingContact::No,
            moving_point_meets_triangle_ex(
                {0.25, 0.25 - d, 0}, {0.5, 0.5 + d / 2, 0}, still, still, {1, 1, 0}, still, {0, 1, 0}, still));
  EXPECT_EQ(MovingContact::No,
            moving_point_meets_triangle_ex(
                {0.25, 0.75 + h, 0}, {0.5, -0.5, 0}, still, still, {1, 0, 0}, still, {0, 1, 0}, still));
  for (const int bits : {-600, -550, 512}) {
    const double s = std::ldexp(1.0, bits);
    EXPECT_CONTACT(MovingContact::Yes,
                   moving_point_meets_triangle_ex(
                       {s / 4, s / 4, s}, {0, 0, -2 * s}, still, still, {s, 0, 0}, still, {0, s, 0}, still));
  }
  const double big = std::ldexp(1.0, 300);
  EXPECT_CONTACT(MovingContact::No,
                 moving_point_meets_triangle_ex(
                     {big / 4, big / 4, big}, still, still, still, {big, 0, 0}, still, {0, big, 0}, still));
}

/* Round 16's witnesses, definite in every build: clear crossings whose relative subtraction rounds
 * (a near-axis residue, a 1e-9 offset next to unit coordinates), met by the certified "yes"; and
 * faces a flat press collapses to a segment at the step's end, the point clear of it, apart by the
 * separating direction (f and every edge function vanish there). */
TEST(math_moving_triangle, PressedFlat)
{
  const double residue = double(float(6.123233995736766e-18));
  EXPECT_EQ(MovingContact::Yes,
            moving_point_meets_triangle_ex(
                {0.25, 0.25, 1.0 / 16}, {0, 0, -1.0 / 8}, {residue, 0, 0}, still, {1, 0, 0}, still, {0, 1, 0}, still));
  const double e = double(float(1e-9));
  EXPECT_EQ(MovingContact::Yes,
            moving_point_meets_triangle_ex(
                {5.0 / 16, 0.25, 0.25}, {-1.0 / 8, 0, 0}, {-e, 0, 0}, still, {1, 1, 0}, still, {-e, 0, 1}, still));
  const double3 up4(0, 0, 0.25), x4(0.25, 0, 0);
  EXPECT_EQ(MovingContact::No,
            moving_point_meets_triangle_ex({0.5, 7.0 / 16, -5.0 / 16}, {0, 0, 5.0 / 16}, {0, 0, -0.25}, up4,
                                           {1, 1, -0.25}, up4, {0, 0, -3.0 / 8}, {0, 0, 3.0 / 8}));
  EXPECT_EQ(MovingContact::No,
            moving_point_meets_triangle_ex({0.75, 9.0 / 16, 7.0 / 16}, x4, {0.75, 0, 0}, x4, {0.75, 1, 1}, x4,
                                           {15.0 / 16, 0.5, 0.5}, {1.0 / 16, 0, 0}));
}

/* Round 17's witnesses, definite in every build: flat presses bringing a vertical strip to one
 * height, so a face collapses to a segment exactly at the step's end with the neighbouring point
 * landing on it (no meeting: no area there; the exact collapse factored out); a press ending on a
 * face whose relative inputs round, and a sideways press through a face in its own plane (met at
 * a certified time). */
TEST(math_moving_triangle, CollapsedAtTheEnd)
{
  const double3 up(0, 0, 0.25), up38(0, 0, 3.0 / 8);
  EXPECT_EQ(MovingContact::No,
            moving_point_meets_triangle_ex({0.25, 0, -1.0 / 8}, {0, 0, 1.0 / 8}, {0, 0, -0.25}, up,
                                           {1, 0, -0.25}, up, {0, 0, -3.0 / 8}, up38));
  EXPECT_EQ(MovingContact::No,
            moving_point_meets_triangle_ex({0.5, 0, 13.0 / 16}, {0, 0, 3.0 / 16}, {0, 0, 0.75}, up,
                                           {1, 0, 0.75}, up, {0, 0, 5.0 / 8}, up38));
  /* The same strip with the point landing inside the face before it collapses: met. */
  EXPECT_EQ(MovingContact::Yes,
            moving_point_meets_triangle_ex({0.25, 0, -5.0 / 16}, {0, 0, 1.0 / 2}, {0, 0, -0.25}, up,
                                           {1, 0, -0.25}, up, {0, 0, -3.0 / 8}, up38));
  const double r = double(float(6.123233995736766e-18));
  EXPECT_EQ(MovingContact::Yes,
            moving_point_meets_triangle_ex({0.25, 0.25, 13.0 / 16}, {0, 0, 3.0 / 16}, {r, 0, 0.75}, up,
                                           {1, 0, 0.75}, up, {0, 1, 0.75}, up));
  EXPECT_EQ(MovingContact::Yes,
            moving_point_meets_triangle_ex({-1.0 / 16, 0.25, 0}, {3.0 / 16, 0, 0}, {r, 0, 0}, still,
                                           {1, 0, 0}, still, {r, 1, 0}, still));
  /* Met only between the step's ends, so at a certified split: a sideways press through the face
   * in its own plane, outside at both ends; and a point entering a strip before the strip collapses,
   * a rounded relative input hiding the collapse (inside for t in (2/3, 11/15)). */
  EXPECT_EQ(MovingContact::Yes,
            moving_point_meets_triangle_ex({-1.0 / 16, 0.25, 0}, {1, 0, 0}, {r, 0, 0}, still,
                                           {1, 0, 0}, still, {r, 1, 0}, still));
  EXPECT_EQ(MovingContact::Yes,
            moving_point_meets_triangle_ex({0.25, 0, 0}, {0, 0, -1.0 / 8}, {r, 0, -0.25}, up,
                                           {1, 0, -0.25}, up, {0, 0, -3.0 / 8}, up38));
  /* A face with no area at any time: never met. */
  EXPECT_EQ(MovingContact::No,
            moving_point_meets_triangle_ex({0.5, 0, 0}, {0, 0, 0.25}, {0, 0, 0}, up, {1, 0, 0}, up,
                                           {0.5, 0, 0}, up));
}

}  // namespace blender::math::tests
