/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 *
 * Angelo: the exact decision of #moving_point_meets_triangle_ex, in rational arithmetic, for the
 * inputs the double-precision path cannot certify (a face thin or collapsing where the point
 * crosses it, a crossing between two adjacent doubles, a geometry changing scale by over 2^24 in
 * one step). Every input double is an exact rational, so the answer is exact: the coplanarity
 * polynomial f(t) = det(B, C, P) and the face's edge functions and squared area are polynomials
 * with exact coefficients; the roots of f in [0, 1] are isolated by Bernstein subdivision of its
 * square-free part, and at each root the signs of the area and the edge functions are decided by
 * narrowing the root's interval until each has one sign over it (or shares the root, by gcd).
 */

#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

#include "BLI_math_moving_triangle.hh"

namespace blender::math {

namespace {

/* Counts reported at exit when ANGELO_FLESH_EXACT_STATS is set (how often the exact decision runs,
 * and how often it ends past its budget: a measurement aid, no behaviour). */
std::atomic<int64_t> exact_calls{0}, exact_budget_exits{0}, held_passes{0};
struct ExactStats {
  ~ExactStats()
  {
    if (std::getenv("ANGELO_FLESH_EXACT_STATS") != nullptr) {
      std::fprintf(stderr,
                   "FLESH_EXACT_STATS {\"calls\": %lld, \"budget_exits\": %lld, \"held_passes\": %lld}\n",
                   (long long)exact_calls.load(),
                   (long long)exact_budget_exits.load(),
                   (long long)held_passes.load());
    }
  }
} exact_stats;

}  // namespace

void moving_triangle_note_held_pass()
{
  held_passes++;
}

}  // namespace blender::math

#ifdef WITH_GMP

#  include <algorithm>
#  include <array>
#  include <set>
#  include <utility>
#  include <vector>

#  include "gmpxx.h"

namespace blender::math {

namespace {

using Poly = std::vector<mpq_class>; /* Lowest degree first. */

struct Budget {};

Poly trim(Poly a)
{
  while (a.size() > 1 && a.back() == 0) {
    a.pop_back();
  }
  if (a.empty()) {
    a.push_back(0);
  }
  return a;
}

bool is_zero(const Poly &a)
{
  for (const mpq_class &c : a) {
    if (c != 0) {
      return false;
    }
  }
  return true;
}

Poly add(const Poly &a, const Poly &b)
{
  Poly r(std::max(a.size(), b.size()), 0);
  for (size_t i = 0; i < a.size(); i++) {
    r[i] += a[i];
  }
  for (size_t i = 0; i < b.size(); i++) {
    r[i] += b[i];
  }
  return r;
}

Poly sub(const Poly &a, const Poly &b)
{
  Poly r(std::max(a.size(), b.size()), 0);
  for (size_t i = 0; i < a.size(); i++) {
    r[i] += a[i];
  }
  for (size_t i = 0; i < b.size(); i++) {
    r[i] -= b[i];
  }
  return r;
}

Poly mul(const Poly &a, const Poly &b)
{
  Poly r(a.size() + b.size() - 1, 0);
  for (size_t i = 0; i < a.size(); i++) {
    if (a[i] == 0) {
      continue;
    }
    for (size_t j = 0; j < b.size(); j++) {
      r[i + j] += a[i] * b[j];
    }
  }
  return r;
}

mpq_class eval(const Poly &a, const mpq_class &t)
{
  mpq_class r = 0;
  for (size_t i = a.size(); i-- > 0;) {
    r = r * t + a[i];
  }
  return r;
}

Poly derivative(const Poly &a)
{
  if (a.size() < 2) {
    return Poly{0};
  }
  Poly r(a.size() - 1);
  for (size_t i = 1; i < a.size(); i++) {
    r[i - 1] = a[i] * int(i);
  }
  return r;
}

/** Quotient and remainder of a / b (b not zero). */
void divide(Poly a, Poly b, Poly &r_quotient, Poly &r_remainder)
{
  a = trim(std::move(a));
  b = trim(std::move(b));
  r_quotient.assign(a.size() >= b.size() ? a.size() - b.size() + 1 : 1, 0);
  while (a.size() >= b.size() && !is_zero(a)) {
    const size_t k = a.size() - b.size();
    const mpq_class c = a.back() / b.back();
    r_quotient[k] = c;
    for (size_t i = 0; i < b.size(); i++) {
      a[i + k] -= c * b[i];
    }
    a.pop_back();
    a = trim(std::move(a));
    if (a.size() < b.size()) {
      break;
    }
  }
  r_quotient = trim(std::move(r_quotient));
  r_remainder = trim(std::move(a));
}

Poly gcd(Poly a, Poly b)
{
  a = trim(std::move(a));
  b = trim(std::move(b));
  while (!is_zero(b)) {
    Poly q, r;
    divide(a, b, q, r);
    a = std::move(b);
    b = std::move(r);
  }
  if (is_zero(a)) {
    return a;
  }
  const mpq_class lead = a.back();
  for (mpq_class &c : a) {
    c /= lead;
  }
  return a;
}

/** The square-free part: the same roots, each simple. */
Poly square_free(const Poly &a)
{
  if (a.size() <= 2) {
    return a;
  }
  Poly q, r;
  divide(a, gcd(a, derivative(a)), q, r);
  return trim(std::move(q));
}

mpq_class binomial(const int n, const int k)
{
  mpz_class r = 1;
  for (int i = 1; i <= k; i++) {
    r = r * (n - k + i) / i;
  }
  return mpq_class(r);
}

/** The Bernstein coefficients of `a` on [l, h]. */
Poly bernstein(const Poly &a, const mpq_class &l, const mpq_class &h)
{
  const int n = int(a.size()) - 1;
  const mpq_class d = h - l;
  Poly m(n + 1, 0);
  for (int i = 0; i <= n; i++) {
    if (a[i] == 0) {
      continue;
    }
    mpq_class l_power = 1; /* l^(i - j), built from the top. */
    std::vector<mpq_class> l_powers(i + 1);
    for (int k = 0; k <= i; k++) {
      l_powers[k] = l_power;
      l_power *= l;
    }
    mpq_class d_power = 1;
    for (int j = 0; j <= i; j++) {
      m[j] += a[i] * binomial(i, j) * l_powers[i - j] * d_power;
      d_power *= d;
    }
  }
  Poly b(n + 1, 0);
  for (int k = 0; k <= n; k++) {
    for (int j = 0; j <= k; j++) {
      b[k] += binomial(k, j) / binomial(n, j) * m[j];
    }
  }
  return b;
}

int variations(const Poly &b)
{
  int count = 0, last = 0;
  for (const mpq_class &c : b) {
    const int s = sgn(c);
    if (s != 0) {
      count += (last != 0 && s != last);
      last = s;
    }
  }
  return count;
}

struct Work {
  int done = 0;
  int limit = 4000;
  void step()
  {
    if (++done > limit) {
      throw Budget();
    }
  }
};

/** The sign of `g` at the one simple root of `f` in (l, h), where f(l) and f(h) differ in sign. */
int sign_at_root(const Poly &g, const Poly &f, mpq_class l, mpq_class h, Work &work)
{
  /* A root g shares with f (a factor in common changing sign over the bracket): zero there. */
  const Poly common = gcd(f, g);
  if (common.size() > 1) {
    const int a = sgn(eval(common, l)), b = sgn(eval(common, h));
    if (a == 0 || b == 0 || a != b) {
      return 0;
    }
  }
  int f_l = sgn(eval(f, l));
  for (int i = 0; i < 400; i++) {
    work.step();
    const Poly b = bernstein(g, l, h);
    bool all_positive = true, all_negative = true;
    for (const mpq_class &c : b) {
      all_positive &= c > 0;
      all_negative &= c < 0;
    }
    if (all_positive) {
      return 1;
    }
    if (all_negative) {
      return -1;
    }
    const mpq_class m = (l + h) / 2;
    const int f_m = sgn(eval(f, m));
    if (f_m == 0) {
      return sgn(eval(g, m));
    }
    if (f_m == f_l) {
      l = m;
    }
    else {
      h = m;
    }
  }
  throw Budget(); /* Both signs over a tiny bracket of a root g does not share: past the budget. */
}

using Poly3 = std::array<Poly, 3>;

Poly3 cross(const Poly3 &u, const Poly3 &v)
{
  return {sub(mul(u[1], v[2]), mul(u[2], v[1])),
          sub(mul(u[2], v[0]), mul(u[0], v[2])),
          sub(mul(u[0], v[1]), mul(u[1], v[0]))};
}

Poly dot(const Poly3 &u, const Poly3 &v)
{
  return trim(add(add(mul(u[0], v[0]), mul(u[1], v[1])), mul(u[2], v[2])));
}

Poly3 minus(const Poly3 &u, const Poly3 &v)
{
  return {sub(u[0], v[0]), sub(u[1], v[1]), sub(u[2], v[2])};
}

Poly3 negate(const Poly3 &u)
{
  return minus({Poly{0}, Poly{0}, Poly{0}}, u);
}

/** Isolates the roots of `g` in [0, 1]: exact rational roots, and intervals each holding one simple
 * root of its square-free part `r_square_free` with opposite signs at their ends. */
void isolate(const Poly &g,
             Work &work,
             std::vector<mpq_class> &r_points,
             std::vector<std::pair<mpq_class, mpq_class>> &r_intervals,
             Poly &r_square_free)
{
  r_square_free = square_free(trim(g));
  if (r_square_free.size() <= 1) {
    return;
  }
  std::set<mpq_class> points;
  std::vector<std::pair<mpq_class, mpq_class>> stack{{0, 1}};
  while (!stack.empty()) {
    const auto [l, h] = stack.back();
    stack.pop_back();
    work.step();
    for (const mpq_class &t : {l, h}) {
      if (eval(r_square_free, t) == 0) {
        points.insert(t);
      }
    }
    const int v = variations(bernstein(r_square_free, l, h));
    if (v == 0) {
      continue;
    }
    const int s_l = sgn(eval(r_square_free, l)), s_h = sgn(eval(r_square_free, h));
    if (v == 1 && s_l != 0 && s_h != 0 && s_l != s_h) {
      r_intervals.emplace_back(l, h);
      continue;
    }
    const mpq_class m = (l + h) / 2;
    stack.emplace_back(m, h);
    stack.emplace_back(l, m);
  }
  r_points.assign(points.begin(), points.end());
}

/** In one plane throughout: a meeting exists iff some t in [0, 1] has a positive area and every
 * edge function at least zero. Their signs change only at their roots, the roots of their product:
 * its distinct roots are isolated once (square-free, so a root two of them share is one event), and
 * the condition is tested at each root and between consecutive ones. */
MovingContact coplanar(const Poly &nn, const std::array<Poly, 3> &edges, Work &work)
{
  auto ok_at = [&](const mpq_class &t) {
    if (eval(nn, t) <= 0) {
      return false;
    }
    for (const Poly &e : edges) {
      if (eval(e, t) < 0) {
        return false;
      }
    }
    return true;
  };
  if (ok_at(0) || ok_at(1)) {
    return MovingContact::Yes;
  }
  Poly product{1};
  for (const Poly *g : {&nn, &edges[0], &edges[1], &edges[2]}) {
    if (!is_zero(*g)) {
      product = trim(mul(product, *g));
    }
  }
  std::vector<mpq_class> points;
  std::vector<std::pair<mpq_class, mpq_class>> intervals;
  Poly square;
  isolate(product, work, points, intervals, square);
  /* Between consecutive events (sorted; isolating intervals of distinct roots never overlap). */
  std::vector<mpq_class> cuts{0, 1};
  for (const mpq_class &t : points) {
    cuts.push_back(t);
  }
  for (const auto &[l, h] : intervals) {
    cuts.push_back(l);
    cuts.push_back(h);
  }
  std::sort(cuts.begin(), cuts.end());
  for (size_t i = 0; i + 1 < cuts.size(); i++) {
    if (cuts[i] < cuts[i + 1]) {
      work.step();
      if (ok_at((cuts[i] + cuts[i + 1]) / 2)) {
        return MovingContact::Yes;
      }
    }
  }
  for (const mpq_class &t : points) {
    if (ok_at(t)) {
      return MovingContact::Yes;
    }
  }
  for (const auto &[l, h] : intervals) {
    if (sign_at_root(nn, square, l, h, work) <= 0) {
      continue;
    }
    bool inside = true;
    for (const Poly &edge : edges) {
      inside &= sign_at_root(edge, square, l, h, work) >= 0;
    }
    if (inside) {
      return MovingContact::Yes;
    }
  }
  return MovingContact::No;
}


}  // namespace

MovingContact moving_point_meets_triangle_exact(const double3 &p,
                                                const double3 &dp,
                                                const double3 &a,
                                                const double3 &da,
                                                const double3 &b,
                                                const double3 &db,
                                                const double3 &c,
                                                const double3 &dc)
{
  auto relative = [](const double3 &x, const double3 &dx, const double3 &y, const double3 &dy) {
    Poly3 r;
    for (int i = 0; i < 3; i++) {
      r[i] = Poly{mpq_class(x[i]) - mpq_class(y[i]), mpq_class(dx[i]) - mpq_class(dy[i])};
    }
    return r;
  };
  const Poly3 B = relative(b, db, a, da), C = relative(c, dc, a, da), P = relative(p, dp, a, da);
  const Poly3 n = cross(B, C);
  const Poly f = dot(n, P);
  const Poly nn = dot(n, n);
  const std::array<Poly, 3> edges{
      dot(cross(B, P), n), dot(cross(minus(C, B), minus(P, B)), n), dot(cross(negate(C), minus(P, C)), n)};
  exact_calls++;
  Work work;
  try {
    if (is_zero(f)) {
      return coplanar(nn, edges, work);
    }
    auto meets_at_point = [&](const mpq_class &t) {
      if (eval(nn, t) <= 0) {
        return false;
      }
      for (const Poly &e : edges) {
        if (eval(e, t) < 0) {
          return false;
        }
      }
      return true;
    };
    std::vector<mpq_class> points;
    std::vector<std::pair<mpq_class, mpq_class>> intervals;
    Poly square;
    isolate(f, work, points, intervals, square);
    for (const mpq_class &t : points) {
      if (meets_at_point(t)) {
        return MovingContact::Yes;
      }
    }
    for (const auto &[l, h] : intervals) {
      if (sign_at_root(nn, square, l, h, work) <= 0) {
        continue;
      }
      bool inside = true;
      for (const Poly &e : edges) {
        inside &= sign_at_root(e, square, l, h, work) >= 0;
      }
      if (inside) {
        return MovingContact::Yes;
      }
    }
    return MovingContact::No;
  }
  catch (const Budget &) {
    exact_budget_exits++;
    return MovingContact::Unknown;
  }
}

}  // namespace blender::math

#else

namespace blender::math {

MovingContact moving_point_meets_triangle_exact(const double3 & /*p*/,
                                                const double3 & /*dp*/,
                                                const double3 & /*a*/,
                                                const double3 & /*da*/,
                                                const double3 & /*b*/,
                                                const double3 & /*db*/,
                                                const double3 & /*c*/,
                                                const double3 & /*dc*/)
{
  return MovingContact::Unknown; /* Built without GMP: no exact fallback. */
}

}  // namespace blender::math

#endif
