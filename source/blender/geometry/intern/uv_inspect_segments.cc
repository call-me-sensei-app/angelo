/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 *
 * Whether two UV segments come closer than the gap, decided exactly (r16 review: rounding moved pairs at the gap,
 * which pixel-aligned layouts reach exactly, to either side of it). A double-precision pass decides every comparison
 * that is not within a relative hair of its threshold; a pair with any comparison that close is decided again in
 * exact integer arithmetic on the float inputs (all UVs and the gap are floats, so they are integers times one power
 * of two, and every comparison is a polynomial in them).
 */

#include <algorithm>
#include <array>
#include <cmath>
#include <climits>
#include <cstdint>

#include "uv_inspect_intern.hh"

namespace blender::geometry::uv_inspect_intern {

namespace {

/** A signed integer of up to #LIMBS 32-bit limbs: enough for the degree-4 comparisons of float coordinates within
 * the inspected range (the inputs span at most about 200 bits, their products under 900). */
class ExactInt {
 public:
  static constexpr int LIMBS = 30;

  ExactInt() = default;

  /** `v` (a float) divided by 2^`exponent`, which must make it an integer. */
  static ExactInt from_float(const float v, const int exponent)
  {
    ExactInt r;
    if (v == 0.0f) {
      return r;
    }
    r.neg_ = v < 0.0f;
    int ex;
    std::frexp(v, &ex);
    const int own = std::max(ex - 24, -149);
    const uint64_t m = uint64_t(std::ldexp(std::abs(double(v)), -own)); /* Exact: at most 24 bits. */
    const int shift = own - exponent;
    const int limb = shift / 32, bit = shift % 32;
    const uint64_t lo = m << bit; /* m < 2^24, bit < 32: fits in 56 bits. */
    r.mag_[limb] = uint32_t(lo);
    r.mag_[limb + 1] = uint32_t(lo >> 32);
    return r;
  }

  int sign() const
  {
    for (const uint32_t limb : mag_) {
      if (limb != 0) {
        return neg_ ? -1 : 1;
      }
    }
    return 0;
  }

  friend ExactInt operator-(const ExactInt &a)
  {
    ExactInt r = a;
    r.neg_ = !a.neg_;
    return r;
  }
  friend ExactInt operator+(const ExactInt &a, const ExactInt &b)
  {
    if (a.neg_ == b.neg_) {
      ExactInt r = add_mag(a, b);
      r.neg_ = a.neg_;
      return r;
    }
    if (cmp_mag(a, b) >= 0) {
      ExactInt r = sub_mag(a, b);
      r.neg_ = a.neg_;
      return r;
    }
    ExactInt r = sub_mag(b, a);
    r.neg_ = b.neg_;
    return r;
  }
  friend ExactInt operator-(const ExactInt &a, const ExactInt &b)
  {
    return a + (-b);
  }
  friend ExactInt operator*(const ExactInt &a, const ExactInt &b)
  {
    ExactInt r;
    for (int i = 0; i < LIMBS; i++) {
      if (a.mag_[i] == 0) {
        continue;
      }
      uint64_t carry = 0;
      for (int j = 0; i + j < LIMBS; j++) {
        const uint64_t t = uint64_t(a.mag_[i]) * b.mag_[j] + r.mag_[i + j] + carry;
        r.mag_[i + j] = uint32_t(t);
        carry = t >> 32;
      }
    }
    r.neg_ = a.neg_ != b.neg_;
    return r;
  }
  friend bool operator<(const ExactInt &a, const ExactInt &b)
  {
    return (a - b).sign() < 0;
  }

 private:
  std::array<uint32_t, LIMBS> mag_{};
  bool neg_ = false;

  static int cmp_mag(const ExactInt &a, const ExactInt &b)
  {
    for (int i = LIMBS - 1; i >= 0; i--) {
      if (a.mag_[i] != b.mag_[i]) {
        return a.mag_[i] < b.mag_[i] ? -1 : 1;
      }
    }
    return 0;
  }
  static ExactInt add_mag(const ExactInt &a, const ExactInt &b)
  {
    ExactInt r;
    uint64_t carry = 0;
    for (int i = 0; i < LIMBS; i++) {
      const uint64_t t = uint64_t(a.mag_[i]) + b.mag_[i] + carry;
      r.mag_[i] = uint32_t(t);
      carry = t >> 32;
    }
    return r;
  }
  static ExactInt sub_mag(const ExactInt &a, const ExactInt &b)
  {
    ExactInt r;
    int64_t borrow = 0;
    for (int i = 0; i < LIMBS; i++) {
      int64_t t = int64_t(a.mag_[i]) - b.mag_[i] - borrow;
      borrow = t < 0 ? 1 : 0;
      if (t < 0) {
        t += int64_t(1) << 32;
      }
      r.mag_[i] = uint32_t(t);
    }
    return r;
  }
};

/** The comparisons of the predicate on numbers of type `T`. `uncertain` is set when a double comparison falls within
 * a relative hair of its threshold (never for exact integers). */
struct DoubleCompare {
  bool *uncertain;
  /** Whether a < b, given the magnitude `scale` its terms have. */
  bool less(const double a, const double b, const double scale) const
  {
    if (std::abs(a - b) <= 1e-9 * scale || !(scale > 1e-280)) {
      *uncertain = true;
    }
    return a < b;
  }
  /** Signs choose which distance applies (an end or the foot on the segment) and whether the segments cross; near
   * a sign's boundary both choices give the same distance, so only the final comparisons need certainty. */
  int sign(const double v, const double /*scale*/) const
  {
    return v > 0.0 ? 1 : (v < 0.0 ? -1 : 0);
  }
  static double mag(const double v)
  {
    return std::abs(v);
  }
};

struct ExactCompare {
  bool less(const ExactInt &a, const ExactInt &b, const ExactInt & /*scale*/) const
  {
    return a < b;
  }
  int sign(const ExactInt &v, const ExactInt & /*scale*/) const
  {
    return v.sign();
  }
  static ExactInt mag(const ExactInt &v)
  {
    return v.sign() < 0 ? -v : v;
  }
};

template<typename T> struct Vec {
  T x, y;
};
template<typename T> Vec<T> sub(const Vec<T> &a, const Vec<T> &b)
{
  return {a.x - b.x, a.y - b.y};
}
template<typename T> T dot(const Vec<T> &a, const Vec<T> &b)
{
  return a.x * b.x + a.y * b.y;
}
template<typename T> T cross(const Vec<T> &a, const Vec<T> &b)
{
  return a.x * b.y - a.y * b.x;
}

/** Whether point `p` lies closer than the gap (squared: `gap_sq`) to segment `s0`-`s1`. */
template<typename T, typename Compare>
bool point_closer(const Vec<T> &p, const Vec<T> &s0, const Vec<T> &s1, const T &gap_sq, const Compare &c)
{
  const Vec<T> e = sub(s1, s0), d0 = sub(p, s0), d1 = sub(p, s1);
  const T len_sq = dot(e, e);
  const T d0_sq = dot(d0, d0), d1_sq = dot(d1, d1);
  auto mag2 = [&](const Vec<T> &u, const Vec<T> &v) {
    return Compare::mag(u.x * v.x) + Compare::mag(u.y * v.y);
  };
  if (c.sign(len_sq, len_sq) == 0 || c.sign(dot(d0, e), mag2(d0, e)) <= 0) {
    return c.less(d0_sq, gap_sq, d0_sq + gap_sq);
  }
  if (c.sign(dot(d1, e), mag2(d1, e)) >= 0) {
    return c.less(d1_sq, gap_sq, d1_sq + gap_sq);
  }
  /* The foot lies inside: distance^2 = cross^2 / |e|^2, compared without dividing. */
  const T cr = cross(e, d0);
  const T lhs = cr * cr, rhs = gap_sq * len_sq;
  return c.less(lhs, rhs, lhs + rhs);
}

template<typename T, typename Compare>
bool closer(const Vec<T> pts[4], const T &gap_sq, const Compare &c)
{
  const Vec<T> &a = pts[0], &b = pts[1], &p = pts[2], &q = pts[3];
  auto orient = [&](const Vec<T> &o, const Vec<T> &u, const Vec<T> &v) {
    const Vec<T> du = sub(u, o), dv = sub(v, o);
    return c.sign(cross(du, dv), Compare::mag(du.x * dv.y) + Compare::mag(du.y * dv.x));
  };
  const int o1 = orient(a, b, p), o2 = orient(a, b, q), o3 = orient(p, q, a), o4 = orient(p, q, b);
  if (o1 * o2 < 0 && o3 * o4 < 0) {
    return true; /* Crossing: distance 0. */
  }
  return point_closer(a, p, q, gap_sq, c) || point_closer(b, p, q, gap_sq, c) ||
         point_closer(p, a, b, gap_sq, c) || point_closer(q, a, b, gap_sq, c);
}

}  // namespace

bool segments_closer_than(
    const float2 &a0, const float2 &a1, const float2 &b0, const float2 &b1, const float gap)
{
  /* One fixed order of endpoints and segments: the answer depends only on the two point sets. */
  auto less = [](const float2 &x, const float2 &y) { return x.x != y.x ? x.x < y.x : x.y < y.y; };
  float2 p[2] = {a0, a1}, q[2] = {b0, b1};
  if (less(p[1], p[0])) {
    std::swap(p[0], p[1]);
  }
  if (less(q[1], q[0])) {
    std::swap(q[0], q[1]);
  }
  if (less(q[0], p[0]) || (q[0] == p[0] && less(q[1], p[1]))) {
    std::swap(p, q);
  }
  if (!std::isfinite(gap)) {
    return gap > 0.0f; /* An infinite gap: everything is too close; not a number: nothing is. */
  }
  const float2 pts[4] = {p[0], p[1], q[0], q[1]};
  {
    /* Relative to the least endpoint. The double pass is certain only if every difference is exact (a float minus a
     * float is exact in double unless their magnitudes differ by more than about 29 bits, r17 review: a tiny offset
     * beside 3/4 vanished): its products and sums then round by a few parts in 2^53, far inside the margin of the
     * final comparisons, and near a sign that chooses a branch both branches agree. Otherwise it is decided exactly. */
    Vec<double> d[4];
    bool uncertain = false;
    auto exact_difference = [&](const float a, const float b) {
      /* Knuth's two-sum: `error` is exactly what rounding took from the difference. */
      const double x = double(a), y = -double(b);
      const double r = x + y;
      const double y_part = r - x, x_part = r - y_part;
      const double error = (x - x_part) + (y - y_part);
      if (error != 0.0) {
        uncertain = true;
      }
      return r;
    };
    for (int k = 0; k < 4; k++) {
      d[k] = {exact_difference(pts[k].x, pts[0].x), exact_difference(pts[k].y, pts[0].y)};
    }
    if (!uncertain) {
      const bool result = closer(d, double(gap) * double(gap), DoubleCompare{&uncertain});
      if (!uncertain) {
        return result;
      }
    }
  }
  /* Exact: every value is an integer times 2^exponent for the least exponent among them. */
  int exponent = INT32_MAX;
  auto own_exponent = [](const float v) {
    int ex;
    std::frexp(v, &ex);
    return std::max(ex - 24, -149);
  };
  for (const float2 &pt : pts) {
    for (const float v : {pt.x, pt.y}) {
      if (v != 0.0f) {
        exponent = std::min(exponent, own_exponent(v));
      }
    }
  }
  exponent = std::min(exponent, own_exponent(gap));
  Vec<ExactInt> e[4];
  for (int k = 0; k < 4; k++) {
    e[k] = {ExactInt::from_float(pts[k].x, exponent), ExactInt::from_float(pts[k].y, exponent)};
  }
  const ExactInt g = ExactInt::from_float(gap, exponent);
  return closer(e, g * g, ExactCompare{});
}

}  // namespace blender::geometry::uv_inspect_intern
