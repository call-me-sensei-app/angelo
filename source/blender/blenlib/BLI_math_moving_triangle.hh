/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bli
 *
 * Angelo: continuous contact of a moving point with a moving triangle, every point moving linearly
 * over one step (the Flesh modifier's push test, which must count a face carried across a push as
 * well as a still one).
 */

#include <algorithm>
#include <cmath>
#include <limits>

#include "BLI_math_vector.hh"
#include "BLI_math_vector_types.hh"

namespace blender::math {

namespace moving_triangle_detail {

/** The roots in (0, 1) of `q2 t^2 + q1 t + q0`, appended to `r_roots`; the numerically stable
 * form, so a tiny `q2` (a nearly linear polynomial) loses neither root. */
inline void roots_in_unit(
    const double q2, const double q1, const double q0, double *r_roots, int &r_count)
{
  auto add = [&](const double t) {
    if (t > 0.0 && t < 1.0) {
      r_roots[r_count++] = t;
    }
  };
  if (q2 == 0.0) {
    if (q1 != 0.0) {
      add(-q0 / q1);
    }
    return;
  }
  const double disc = q1 * q1 - 4.0 * q2 * q0;
  if (disc < 0.0) {
    return;
  }
  const double q = -0.5 * (q1 + std::copysign(std::sqrt(disc), q1));
  if (q != 0.0) { /* q == 0 only for q1 == 0 and disc == 0: a double root at 0, outside (0, 1). */
    add(q / q2);
    add(q0 / q);
  }
}

inline double cross2(const double2 &u, const double2 &v)
{
  return u.x * v.y - u.y * v.x;
}

/** A closed interval of reals enclosing a value: every operation widens its rounded result by one
 * unit in the last place on each side, which encloses the exact result whether or not the
 * compiler fuses a multiply and an add (either rounds once, by at most half a unit). */
struct Interval {
  double lo, hi;
};

inline double below(const double x)
{
  return std::nextafter(x, -std::numeric_limits<double>::infinity());
}

inline double above(const double x)
{
  return std::nextafter(x, std::numeric_limits<double>::infinity());
}

inline Interval operator+(const Interval &a, const Interval &b)
{
  return {below(a.lo + b.lo), above(a.hi + b.hi)};
}

inline Interval operator-(const Interval &a, const Interval &b)
{
  return {below(a.lo - b.hi), above(a.hi - b.lo)};
}

inline Interval operator-(const Interval &a)
{
  return {-a.hi, -a.lo};
}

inline Interval operator*(const Interval &a, const Interval &b)
{
  const double p0 = a.lo * b.lo, p1 = a.lo * b.hi, p2 = a.hi * b.lo, p3 = a.hi * b.hi;
  return {below(std::min({p0, p1, p2, p3})), above(std::max({p0, p1, p2, p3}))};
}

struct Interval3 {
  Interval x, y, z;
};

inline Interval3 operator+(const Interval3 &u, const Interval3 &v)
{
  return {u.x + v.x, u.y + v.y, u.z + v.z};
}

inline Interval3 operator-(const Interval3 &u, const Interval3 &v)
{
  return {u.x - v.x, u.y - v.y, u.z - v.z};
}

inline Interval3 operator-(const Interval3 &u)
{
  return {-u.x, -u.y, -u.z};
}

inline Interval3 operator*(const Interval3 &u, const Interval &s)
{
  return {u.x * s, u.y * s, u.z * s};
}

inline Interval3 cross(const Interval3 &u, const Interval3 &v)
{
  return {u.y * v.z - u.z * v.y, u.z * v.x - u.x * v.z, u.x * v.y - u.y * v.x};
}

inline Interval dot(const Interval3 &u, const Interval3 &v)
{
  return u.x * v.x + u.y * v.y + u.z * v.z;
}

/** `x - y` enclosed: exact when the rounded difference lost nothing (Knuth's two-sum error is
 * zero), else widened by a unit on each side. */
inline Interval difference(const double x, const double y)
{
  const double s = x - y, bv = s - x;
  if ((x - (s - bv)) + (-y - bv) == 0.0) {
    return {s, s};
  }
  return {below(s), above(s)};
}

inline Interval3 difference(const double3 &x, const double3 &y)
{
  return {difference(x.x, y.x), difference(x.y, y.y), difference(x.z, y.z)};
}

/** A polynomial in t of degree at most 4 with interval coefficients (lowest first): a function of
 * the shared time variable, so bounding it over a time interval keeps every term's dependence on
 * the same t (a naive interval evaluation loses it, which near-parallel sweeps need). */
struct IntervalPoly {
  Interval c[5] = {{0, 0}, {0, 0}, {0, 0}, {0, 0}, {0, 0}};
  int degree = 0;
};

inline IntervalPoly operator+(const IntervalPoly &a, const IntervalPoly &b)
{
  IntervalPoly r;
  r.degree = std::max(a.degree, b.degree);
  for (int i = 0; i <= r.degree; i++) {
    r.c[i] = a.c[i] + b.c[i];
  }
  return r;
}

inline IntervalPoly operator-(const IntervalPoly &a, const IntervalPoly &b)
{
  IntervalPoly r;
  r.degree = std::max(a.degree, b.degree);
  for (int i = 0; i <= r.degree; i++) {
    r.c[i] = a.c[i] - b.c[i];
  }
  return r;
}

inline IntervalPoly operator*(const IntervalPoly &a, const IntervalPoly &b)
{
  IntervalPoly r;
  r.degree = std::min(a.degree + b.degree, 4);
  for (int i = 0; i <= a.degree; i++) {
    for (int j = 0; j <= b.degree && i + j <= 4; j++) {
      r.c[i + j] = r.c[i + j] + a.c[i] * b.c[j];
    }
  }
  return r;
}

struct IntervalPoly3 {
  IntervalPoly x, y, z;
};

inline IntervalPoly3 operator-(const IntervalPoly3 &u, const IntervalPoly3 &v)
{
  return {u.x - v.x, u.y - v.y, u.z - v.z};
}

inline IntervalPoly3 cross(const IntervalPoly3 &u, const IntervalPoly3 &v)
{
  return {u.y * v.z - u.z * v.y, u.z * v.x - u.x * v.z, u.x * v.y - u.y * v.x};
}

inline IntervalPoly dot(const IntervalPoly3 &u, const IntervalPoly3 &v)
{
  return u.x * v.x + u.y * v.y + u.z * v.z;
}

inline IntervalPoly3 linear(const Interval3 &x0, const Interval3 &x1)
{
  IntervalPoly3 r;
  r.x.c[0] = x0.x, r.x.c[1] = x1.x, r.x.degree = 1;
  r.y.c[0] = x0.y, r.y.c[1] = x1.y, r.y.degree = 1;
  r.z.c[0] = x0.z, r.z.c[1] = x1.z, r.z.degree = 1;
  return r;
}

/** An enclosure of `p` over [lo, hi]: the hull of its Bernstein coefficients there (each a convex
 * combination's bound), computed in interval arithmetic: p(lo + w s) expanded in s, then the
 * Bernstein basis on s in [0, 1]. */
inline Interval bound_over(const IntervalPoly &p, const double lo, const double hi)
{
  static constexpr double binomial[5][5] = {
      {1, 0, 0, 0, 0}, {1, 1, 0, 0, 0}, {1, 2, 1, 0, 0}, {1, 3, 3, 1, 0}, {1, 4, 6, 4, 1}};
  const int n = p.degree;
  const Interval l{lo, lo};
  const Interval w = difference(hi, lo);
  Interval l_power[5], w_power[5];
  l_power[0] = w_power[0] = {1, 1};
  for (int i = 1; i <= n; i++) {
    l_power[i] = l_power[i - 1] * l;
    w_power[i] = w_power[i - 1] * w;
  }
  Interval q[5];
  for (int j = 0; j <= n; j++) {
    q[j] = {0, 0};
    for (int i = j; i <= n; i++) {
      const Interval k{binomial[i][j], binomial[i][j]};
      q[j] = q[j] + p.c[i] * k * l_power[i - j] * w_power[j];
    }
  }
  double low = std::numeric_limits<double>::infinity(), high = -low;
  for (int k = 0; k <= n; k++) {
    Interval b{0, 0};
    for (int j = 0; j <= k; j++) {
      const double ratio = binomial[k][j] / binomial[n][j];
      b = b + q[j] * Interval{below(ratio), above(ratio)};
    }
    low = std::min(low, b.lo);
    high = std::max(high, b.hi);
  }
  return {low, high};
}

/** Whether a widened float input lies outside float's range (a magnitude above 2^128, just past
 * float's largest, or a nonzero one below its smallest subnormal): Flesh's inputs never do; such
 * doubles could push the products here to overflow or flush to zero, so they go to the exact
 * decision. */
inline bool outside_float_range(const double3 &v)
{
  for (int i = 0; i < 3; i++) {
    const double m = std::abs(v[i]);
    if (m > 0x1p128 || (m != 0.0 && m < 0x1p-149)) {
      return true;
    }
  }
  return false;
}

/** The point of segment (u, v) nearest to `p` (`u` for a segment of no length). */
inline double3 nearest_on_segment(const double3 &p, const double3 &u, const double3 &v)
{
  const double3 e = v - u;
  const double ee = math::dot(e, e);
  return ee > 0.0 ? u + e * std::clamp(math::dot(p - u, e) / ee, 0.0, 1.0) : u;
}

/** The point of triangle (0, `b`, `c`) nearest to `p`, for any triangle, collapsed ones included
 * (the nearest of its edges' nearest points and, for a face with area, the projection when inside):
 * in doubles, only a candidate direction for the certified separation test. */
inline double3 nearest_on_triangle(const double3 &p, const double3 &b, const double3 &c)
{
  const double3 origin(0.0);
  double3 best = nearest_on_segment(p, origin, b);
  for (const double3 &q : {nearest_on_segment(p, origin, c), nearest_on_segment(p, b, c)}) {
    if (math::length_squared(p - q) < math::length_squared(p - best)) {
      best = q;
    }
  }
  const double3 n = math::cross(b, c);
  const double nn = math::dot(n, n);
  if (nn > 0.0) {
    const double3 q = p - n * (math::dot(n, p) / nn);
    if (math::dot(math::cross(b, q), n) >= 0.0 && math::dot(math::cross(c - b, q - b), n) >= 0.0 &&
        math::dot(math::cross(-c, q - c), n) >= 0.0 && math::length_squared(p - q) < math::length_squared(p - best))
    {
      best = q;
    }
  }
  return best;
}

/** `x + y` into `r_sum`, and whether it is exact (Knuth's two-sum error zero). */
inline bool exact_sum(const double x, const double y, double &r_sum)
{
  const double s = x + y, bv = s - x;
  r_sum = s;
  return (x - (s - bv)) + (y - bv) == 0.0;
}

/** The position of `x + t dx` relative to `a + t da` at an end of the step (t = 0, or 1 for
 * `end`), exactly; false where rounding loses it. */
inline bool exact_relative_end(const double3 &x,
                               const double3 &dx,
                               const double3 &a,
                               const double3 &da,
                               const bool end,
                               double3 &r_relative)
{
  for (int i = 0; i < 3; i++) {
    double xe = x[i], ae = a[i];
    if (end && !(exact_sum(x[i], dx[i], xe) && exact_sum(a[i], da[i], ae))) {
      return false;
    }
    if (!exact_sum(xe, -ae, r_relative[i])) {
      return false;
    }
  }
  return true;
}

/** Whether `cross(u, w)` of exact doubles is exactly zero: each component's two products compared
 * with their exact rounding errors (std::fma), valid for inputs in float's range. */
inline bool cross_is_zero(const double3 &u, const double3 &w)
{
  auto same = [](const double x, const double y, const double z, const double v) {
    const double xy = x * y, zv = z * v;
    return xy == zv && std::fma(x, y, -xy) == std::fma(z, v, -zv);
  };
  return same(u.y, w.z, u.z, w.y) && same(u.z, w.x, u.x, w.z) && same(u.x, w.y, u.y, w.x);
}

/** cross(x0 + x1 t, y0 + y1 t) divided by the factor an exact zero at an end of the step gives
 * it: t (`at_start`), 1 - t (`at_end`) or both; a linear vector polynomial. */
inline IntervalPoly3 cross_quotient(const Interval3 &x0,
                                    const Interval3 &x1,
                                    const Interval3 &y0,
                                    const Interval3 &y1,
                                    const bool at_start,
                                    const bool at_end)
{
  const Interval3 k0 = cross(x0, y0), k1 = cross(x0, y1) + cross(x1, y0), k2 = cross(x1, y1);
  const Interval3 none{};
  /* k0 + k1 t + k2 t^2 = (1 - t)(k0 - k2 t), t (k1 + k2 t) or t (1 - t)(-k2). */
  return at_start && at_end ? linear(-k2, none) : (at_end ? linear(k0, -k2) : linear(k1, k2));
}

}  // namespace moving_triangle_detail

/** Whether a moving point meets a moving triangle: no, yes, or unknown (see
 * #moving_point_meets_triangle_ex). */
enum class MovingContact { No, Yes, Unknown };

/** The exact decision in rational arithmetic (math_moving_triangle.cc, GMP): #MovingContact::Unknown
 * only past its work budget or when Blender is built without GMP. Called by
 * #moving_point_meets_triangle_ex for what it cannot decide otherwise. */
MovingContact moving_point_meets_triangle_exact(const double3 &p,
                                                const double3 &dp,
                                                const double3 &a,
                                                const double3 &da,
                                                const double3 &b,
                                                const double3 &db,
                                                const double3 &c,
                                                const double3 &dc);

/** Counts a caller's pass held for an undecided contact, for the ANGELO_FLESH_EXACT_STATS report
 * (math_moving_triangle.cc); a measurement aid with no behaviour. */
void moving_triangle_note_held_pass();

/**
 * Whether point `p`, moving by `dp`, meets triangle (`a`, `b`, `c`), whose corners move by `da`,
 * `db` and `dc`, at some time `t` in [0, 1] (every position `x + t * dx`).
 *
 * Everything is computed relative to the first corner: B = b - a, C = c - a, P = p - a, each
 * linear in t, so a displacement common to all four cancels. The point and the face are coplanar
 * where f(t) = dot(cross(B, C), P), a cubic, vanishes; they meet where, in addition, the face has
 * area and the point is on its side of every edge (the edge functions, e.g.
 * dot(cross(B, P), cross(B, C)), at least zero).
 *
 * Three stages:
 * Inputs outside float's range go to the exact decision at once (Flesh's never are).
 * 1. "Yes", in doubles, only when every relative input is exact (a rounded collapse can look like a
 *    face holding the point): the step's ends, the in-plane case (the inside test between the roots of
 *    the edge and orientation quadratics of all three axis projections) and the roots of f
 *    (isolated by Bernstein subdivision from f and f' at each interval's ends, refined to adjacent
 *    doubles) are tested for a meeting: on the face's plane and inside the face within 1e-9 of the
 *    face's own size (a near graze counts as meeting: it only tightens the caller's limit), on a
 *    face that is no sliver there (its area at least 2^-30 of its squared size).
 * 2. Certified, whatever rounding did to the inputs: interval arithmetic (every operation widened
 *    outward by a unit) encloses f and the edge functions over a time interval (first naively,
 *    then, where that cannot decide, as polynomials in the shared t bounded by their Bernstein
 *    coefficients on the interval). An interval holds no meeting where f's enclosure excludes zero,
 *    an edge function's is below zero, the point's box is apart from the face corners' box on an
 *    axis, or the point is beyond every corner along the direction from the face's nearest point
 *    at the interval's middle (a face collapsing to a segment or a point under a flat press). A
 *    face that collapses exactly at an end of the step (decided exactly) has that end's factor
 *    divided out of n, and, where the point lands on the collapsed face's line, out of each edge
 *    function's cross product, so the exclusions do not vanish there. It holds a meeting ("yes")
 *    where f changes sign strictly across it while every edge function plus the allowance
 *    (1e-9 of |n|^2) stays above zero; or at a step end or a split, where the double stage's test
 *    (on the plane within 1e-9 of the size, inside within the allowance, no sliver) holds in
 *    intervals. Intervals neither decides are split off-centre (at most 512); when every piece
 *    holds no meeting, the answer is "no".
 * 3. Otherwise, the exact decision (#moving_point_meets_triangle_exact): yes or no, or
 *    #MovingContact::Unknown only past its budget or without GMP.
 */
inline MovingContact moving_point_meets_triangle_ex(const double3 &p,
                                                    const double3 &dp,
                                                    const double3 &a,
                                                    const double3 &da,
                                                    const double3 &b,
                                                    const double3 &db,
                                                    const double3 &c,
                                                    const double3 &dc)
{
  using namespace moving_triangle_detail;
  for (const double3 *v : {&p, &dp, &a, &da, &b, &db, &c, &dc}) {
    if (outside_float_range(*v)) {
      return moving_point_meets_triangle_exact(p, dp, a, da, b, db, c, dc);
    }
  }
  const double3 b0 = b - a, b1 = db - da;
  const double3 c0 = c - a, c1 = dc - da;
  const double3 p0 = p - a, p1 = dp - da;
  const double size = std::max(
      {length(b0) + length(b1), length(c0) + length(c1), length(p0) + length(p1)});
  if (!(size > 0.0) || !std::isfinite(size)) {
    return MovingContact::No;
  }

  /* Whether every relative input is exact (Knuth's two-sum error of each difference zero): the
   * double stage below reads the geometry those differences describe, which rounding could have
   * changed (a rounded collapse can look like a face holding the point), so it runs only then. */
  bool inputs_exact = true;
  for (const auto &[x, y] : {std::pair{&b, &a}, {&db, &da}, {&c, &a}, {&dc, &da}, {&p, &a}, {&dp, &da}}) {
    for (int i = 0; i < 3; i++) {
      const double s = (*x)[i] - (*y)[i], bv = s - (*x)[i];
      inputs_exact &= ((*x)[i] - (s - bv)) + (-(*y)[i] - bv) == 0.0;
    }
  }

  /* 1. A meeting found in doubles. */
  struct At {
    double3 p, b, c; /* Relative to the first corner, which stays at the origin. */
  };
  auto at = [&](const double t) { return At{p0 + p1 * t, b0 + b1 * t, c0 + c1 * t}; };
  auto meets_at = [&](const double t) {
    const At x = at(t);
    const double3 n = cross(x.b, x.c);
    const double nn = dot(n, n);
    const double extent = std::max({length(x.b), length(x.c), length(x.p)});
    const double edge_extent = std::max(length(x.b), length(x.c));
    if (!(nn > 0.0) || std::sqrt(nn) < 0x1p-30 * edge_extent * edge_extent) {
      return false; /* No face, or a sliver: left to the certified stages. */
    }
    if (std::abs(dot(n, x.p)) > 1e-9 * extent * std::sqrt(nn)) {
      return false; /* Off the face's plane. */
    }
    const double tolerance = -1e-9 * nn;
    return dot(cross(x.b, x.p), n) >= tolerance && dot(cross(x.c - x.b, x.p - x.b), n) >= tolerance &&
           dot(cross(-x.c, x.p - x.c), n) >= tolerance;
  };
  auto f = [&](const double t) {
    const At x = at(t);
    return dot(cross(x.b, x.c), x.p);
  };
  if (inputs_exact && (meets_at(0.0) || meets_at(1.0))) {
    return MovingContact::Yes;
  }
  if (inputs_exact) {
    /* In one plane (f negligible next to the motion's size): the inside test between the roots of
     * the edge and orientation quadratics of all three projections. */
    const double3 n0 = cross(b0, c0), n1 = cross(b0, c1) + cross(b1, c0), n2 = cross(b1, c1);
    const double k0 = dot(n0, p0), k1 = dot(n0, p1) + dot(n1, p0),
                 k2 = dot(n1, p1) + dot(n2, p0), k3 = dot(n2, p1);
    if (std::max({std::abs(k0), std::abs(k1), std::abs(k2), std::abs(k3)}) <=
        1e-14 * size * size * size)
    {
      double times[2 + 3 * 4 * 2] = {0.0, 1.0};
      int count = 2;
      for (int drop = 0; drop < 3; drop++) {
        auto flat = [&](const double3 &v) {
          return drop == 0 ? double2(v.y, v.z) : (drop == 1 ? double2(v.z, v.x) : double2(v.x, v.y));
        };
        const double2 P0 = flat(p0), P1 = flat(p1), B0 = flat(b0), B1 = flat(b1), C0 = flat(c0),
                      C1 = flat(c1);
        auto add_roots = [&](const double2 &u0,
                             const double2 &u1,
                             const double2 &v0,
                             const double2 &v1) {
          roots_in_unit(
              cross2(u1, v1), cross2(u0, v1) + cross2(u1, v0), cross2(u0, v0), times, count);
        };
        add_roots(B0, B1, C0, C1);
        add_roots(B0, B1, P0, P1);
        add_roots(C0 - B0, C1 - B1, P0 - B0, P1 - B1);
        add_roots(-C0, -C1, P0 - C0, P1 - C1);
      }
      std::sort(times, times + count);
      for (int i = 0; i < count; i++) {
        if (meets_at(times[i]) || (i + 1 < count && meets_at(0.5 * (times[i] + times[i + 1])))) {
          return MovingContact::Yes;
        }
      }
    }
  }
  if (inputs_exact) {
    /* The roots of f, by Bernstein subdivision (its control coefficients from f and f' at each
     * interval's ends, exact for a cubic), each refined to adjacent doubles and tested. */
    auto f_and_slope = [&](const double t, double &r_f, double &r_slope) {
      const At x = at(t);
      const double3 n = cross(x.b, x.c);
      r_f = dot(n, x.p);
      r_slope = dot(cross(b1, x.c) + cross(x.b, c1), x.p) + dot(n, p1);
    };
    auto refine = [&](double lo, double hi) {
      const bool rising = f(lo) < 0.0;
      for (int step = 0; step < 1100; step++) { /* To adjacent doubles, for any in [0, 1]. */
        const double mid = 0.5 * (lo + hi);
        if (!(mid > lo && mid < hi)) {
          break;
        }
        if ((f(mid) < 0.0) == rising) {
          lo = mid;
        }
        else {
          hi = mid;
        }
      }
      return meets_at(lo) || meets_at(hi);
    };
    constexpr int work_limit = 256;
    double stack[2 * (work_limit + 2)];
    int top = 0, work = 0;
    stack[top++] = 0.0;
    stack[top++] = 1.0;
    while (top > 0 && ++work <= work_limit) {
      const double hi = stack[--top], lo = stack[--top];
      double f_lo, s_lo, f_hi, s_hi;
      f_and_slope(lo, f_lo, s_lo);
      f_and_slope(hi, f_hi, s_hi);
      const double h = hi - lo;
      const double control[4] = {f_lo, f_lo + h * s_lo / 3.0, f_hi - h * s_hi / 3.0, f_hi};
      int changes = 0;
      double last = 0.0;
      for (const double value : control) {
        if (value != 0.0) {
          changes += (last != 0.0 && (value < 0.0) != (last < 0.0));
          last = value;
        }
      }
      if ((f_lo == 0.0 && meets_at(lo)) || (f_hi == 0.0 && meets_at(hi))) {
        return MovingContact::Yes;
      }
      if (changes == 0) {
        continue;
      }
      if (changes == 1 && f_lo != 0.0 && f_hi != 0.0 && (f_lo < 0.0) != (f_hi < 0.0)) {
        if (refine(lo, hi)) {
          return MovingContact::Yes;
        }
        continue;
      }
      const double mid = 0.5 * (lo + hi);
      if (!(mid > lo && mid < hi)) {
        if (meets_at(lo) || meets_at(hi)) {
          return MovingContact::Yes;
        }
        continue;
      }
      stack[top++] = mid;
      stack[top++] = hi;
      stack[top++] = lo;
      stack[top++] = mid;
    }
  }

  /* 2. Certified by interval arithmetic, whatever rounding did to the inputs. */
  {
    const Interval3 B0 = difference(b, a), B1 = difference(db, da);
    const Interval3 C0 = difference(c, a), C1 = difference(dc, da);
    const Interval3 P0 = difference(p, a), P1 = difference(dp, da);

    /* A face collapsing exactly at an end of the step (a flat press bringing its corners to a
     * segment or a point there): n(t) = cross(B, C) has the factor (1 - t) (or t, or both), the
     * face has no area at that end, and f and the edge functions divided by that factor keep their
     * signs everywhere else, so the exclusions read the quotients, which, unlike the functions
     * themselves, need not vanish at the collapse. Decided exactly, or not at all. */
    bool collapses[2] = {false, false}, lands[2] = {false, false};
    for (const int end : {0, 1}) {
      double3 be, ce, pe;
      collapses[end] = exact_relative_end(b, db, a, da, end == 1, be) &&
                       exact_relative_end(c, dc, a, da, end == 1, ce) && cross_is_zero(be, ce);
      /* The point on the collapsed face's line there too (it lands on the segment): each edge
       * function's cross product then has the same factor. */
      lands[end] = collapses[end] && exact_relative_end(p, dp, a, da, end == 1, pe) &&
                   cross_is_zero(be, pe) && cross_is_zero(ce, pe);
    }
    if (collapses[0] && collapses[1]) {
      double3 b1, c1;
      if (exact_relative_end(db, double3(0.0), da, double3(0.0), false, b1) &&
          exact_relative_end(dc, double3(0.0), da, double3(0.0), false, c1) && cross_is_zero(b1, c1))
      {
        return MovingContact::No; /* n is zero throughout: a face that never has area. */
      }
    }

    /* f and the edge functions as interval polynomials in t, built when a piece first needs them:
     * for the exclusions (divided by a collapse's factor, see above), and, for the certified "yes",
     * f and each edge function plus the near-graze allowance of the double stage (1e-9 of |n|^2,
     * the weights' tolerance where the point is on the face's plane). */
    bool have_polys = false;
    IntervalPoly f_poly, graze_poly[3], f_test, edge_test[3];
    auto build_polys = [&]() {
      const IntervalPoly3 Bp = linear(B0, B1), Cp = linear(C0, C1), Pp = linear(P0, P1);
      const IntervalPoly3 np = cross(Bp, Cp);
      const IntervalPoly3 zero{};
      auto edges = [&](const IntervalPoly3 &normal, IntervalPoly r_edges[3]) {
        r_edges[0] = dot(cross(Bp, Pp), normal);
        r_edges[1] = dot(cross(Cp - Bp, Pp - Bp), normal);
        r_edges[2] = dot(cross(zero - Cp, Pp - Cp), normal);
      };
      f_poly = dot(np, Pp);
      IntervalPoly edge_poly[3];
      edges(np, edge_poly);
      IntervalPoly allowance;
      allowance.c[0] = {1e-9, 1e-9};
      const IntervalPoly nn_allowance = dot(np, np) * allowance;
      for (int i = 0; i < 3; i++) {
        graze_poly[i] = edge_poly[i] + nn_allowance;
      }
      if (collapses[0] || collapses[1]) {
        const IntervalPoly3 quotient = cross_quotient(B0, B1, C0, C1, collapses[0], collapses[1]);
        f_test = dot(quotient, Pp);
        if (lands[0] || lands[1]) {
          const Interval3 none{};
          const Interval3 CB0 = C0 - B0, CB1 = C1 - B1;
          edge_test[0] = dot(cross_quotient(B0, B1, P0, P1, lands[0], lands[1]), quotient);
          edge_test[1] = dot(cross_quotient(CB0, CB1, P0 - B0, P1 - B1, lands[0], lands[1]),
                             quotient);
          edge_test[2] = dot(cross_quotient(none - C0, none - C1, P0 - C0, P1 - C1, lands[0], lands[1]),
                             quotient);
        }
        else {
          edges(quotient, edge_test);
        }
      }
      else {
        f_test = f_poly;
        for (int i = 0; i < 3; i++) {
          edge_test[i] = edge_poly[i];
        }
      }
      have_polys = true;
    };

    /* A meeting at one time, certified: the double stage's test there (on the face's plane within
     * 1e-9 of its size, inside within the allowance, on a face that is no sliver) in intervals. */
    auto meets_at_certified = [&](const double s) {
      const Interval T{s, s};
      const Interval3 B = B0 + B1 * T, C = C0 + C1 * T, P = P0 + P1 * T;
      const Interval3 n = cross(B, C);
      const Interval nn = dot(n, n), F = dot(n, P);
      const Interval bb = dot(B, B), cc = dot(C, C), pp = dot(P, P);
      const Interval edge2{std::max(bb.hi, cc.hi), std::max(bb.hi, cc.hi)};
      if (!(nn.lo > (edge2 * edge2 * Interval{0x1p-60, 0x1p-60}).hi)) {
        return false; /* No face, or a sliver. */
      }
      const double extent2 = std::max({bb.lo, cc.lo, pp.lo, 0.0});
      if (!((F * F).hi <= (Interval{1e-18, 1e-18} * Interval{extent2, extent2} * Interval{nn.lo, nn.lo}).lo)) {
        return false; /* Possibly off the face's plane. */
      }
      const Interval allowance = nn * Interval{1e-9, 1e-9};
      return (dot(cross(B, P), n) + allowance).lo >= 0.0 &&
             (dot(cross(C - B, P - B), n) + allowance).lo >= 0.0 &&
             (dot(cross(-C, P - C), n) + allowance).lo >= 0.0;
    };

    constexpr int work_limit = 512;
    double stack[2 * (work_limit + 2)];
    int top = 0, work = 0;
    stack[top++] = 0.0;
    stack[top++] = 1.0;
    bool certified = true, tried_ends[2] = {false, false};
    while (top > 0) {
      if (++work > work_limit) {
        certified = false;
        break;
      }
      const double hi = stack[--top], lo = stack[--top];
      const Interval T{lo, hi};
      const Interval3 B = B0 + B1 * T, C = C0 + C1 * T, P = P0 + P1 * T;
      const Interval3 n = cross(B, C);
      const Interval F = dot(n, P);
      if (F.lo > 0.0 || F.hi < 0.0) {
        continue; /* No crossing of the face's plane in [lo, hi]. */
      }
      /* The point's box apart from the box of the face's corners on some axis (the first corner
       * is the origin): outside the face throughout, even where the face collapses. */
      auto apart = [](const Interval &q, const Interval &u, const Interval &v) {
        return q.lo > std::max({0.0, u.hi, v.hi}) || q.hi < std::min({0.0, u.lo, v.lo});
      };
      if (apart(P.x, B.x, C.x) || apart(P.y, B.y, C.y) || apart(P.z, B.z, C.z)) {
        continue;
      }
      if (dot(cross(B, P), n).hi < 0.0 || dot(cross(C - B, P - B), n).hi < 0.0 ||
          dot(cross(-C, P - C), n).hi < 0.0)
      {
        continue; /* The point outside an edge throughout [lo, hi]. */
      }
      /* A separating direction: from the face's nearest point to the point at the middle of
       * [lo, hi] (in doubles, only a candidate), then checked over [lo, hi] in intervals: the point
       * beyond every corner along it is outside the face throughout, even where the face collapses
       * to a segment or a point (where f and the edge functions all vanish). Along a fixed
       * direction each distance is linear in t, so its ends bound it. */
      {
        const double mid = 0.5 * (lo + hi);
        const double3 pm = p0 + p1 * mid;
        const double3 d = pm - nearest_on_triangle(pm, b0 + b1 * mid, c0 + c1 * mid);
        if (dot(d, d) > 0.0) {
          const Interval3 D{{d.x, d.x}, {d.y, d.y}, {d.z, d.z}};
          auto beyond = [&](const Interval3 &v0, const Interval3 &v1) {
            const Interval g0 = dot(D, P0 - v0), g1 = dot(D, P1 - v1);
            return (g0 + g1 * Interval{lo, lo}).lo > 0.0 && (g0 + g1 * Interval{hi, hi}).lo > 0.0;
          };
          const Interval3 zero{};
          if (beyond(zero, zero) && beyond(B0, B1) && beyond(C0, C1)) {
            continue;
          }
        }
      }
      /* The same tests on the functions of the shared t (the naive enclosures above treat each
       * term's t separately, which a near-parallel sweep needs kept together). */
      if (!have_polys) {
        build_polys();
      }
      const Interval F_poly = bound_over(f_test, lo, hi);
      if (F_poly.lo > 0.0 || F_poly.hi < 0.0 || bound_over(edge_test[0], lo, hi).hi < 0.0 ||
          bound_over(edge_test[1], lo, hi).hi < 0.0 || bound_over(edge_test[2], lo, hi).hi < 0.0)
      {
        continue;
      }
      /* A certified meeting across [lo, hi]: f changes sign strictly while every edge function
       * stays above minus the allowance (all three vanish on a face without area, so it has area),
       * so by continuity the point crosses the face, within the near graze the double stage
       * counts. */
      const Interval f_lo = bound_over(f_poly, lo, lo), f_hi = bound_over(f_poly, hi, hi);
      if (((f_lo.hi < 0.0 && f_hi.lo > 0.0) || (f_lo.lo > 0.0 && f_hi.hi < 0.0)) &&
          bound_over(graze_poly[0], lo, hi).lo > 0.0 && bound_over(graze_poly[1], lo, hi).lo > 0.0 &&
          bound_over(graze_poly[2], lo, hi).lo > 0.0)
      {
        return MovingContact::Yes;
      }
      /* Or a certified meeting at one time: the step's ends (a press ending on the face) and every
       * split (a point moving in the face's plane). */
      for (const int end : {0, 1}) {
        if (!tried_ends[end] && (end == 0 ? lo == 0.0 : hi == 1.0)) {
          tried_ends[end] = true;
          if (meets_at_certified(double(end))) {
            return MovingContact::Yes;
          }
        }
      }
      /* Split off-centre (at sqrt(2) - 1 of the width), so a crossing at a simple fraction of the
       * step (a half, a quarter) never falls on a split, where neither side shows a strict sign
       * change. */
      const double mid = lo + 0.41421356237309503 * (hi - lo);
      if (!(mid > lo && mid < hi)) {
        certified = false;
        break;
      }
      if (meets_at_certified(mid)) {
        return MovingContact::Yes;
      }
      stack[top++] = mid;
      stack[top++] = hi;
      stack[top++] = lo;
      stack[top++] = mid;
    }
    if (certified) {
      return MovingContact::No;
    }
  }

  /* 3. The exact decision. */
  return moving_point_meets_triangle_exact(p, dp, a, da, b, db, c, dc);
}

/** #moving_point_meets_triangle_ex as a conservative yes/no: unknown counts as meeting. */
inline bool moving_point_meets_triangle(const double3 &p,
                                        const double3 &dp,
                                        const double3 &a,
                                        const double3 &da,
                                        const double3 &b,
                                        const double3 &db,
                                        const double3 &c,
                                        const double3 &dc)
{
  return moving_point_meets_triangle_ex(p, dp, a, da, b, db, c, dc) != MovingContact::No;
}

}  // namespace blender::math
