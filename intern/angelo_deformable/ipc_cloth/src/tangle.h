// SPDX-License-Identifier: MIT OR Apache-2.0
// Surfaces that already cut through each other.
//
// The curve where they cut is given a tension, so that it shrinks and vanishes
// (Volino, Magnenat-Thalmann 2006, intersection contour minimisation), here as
// an energy, tension times length. It needs no notion of a right side. Whether
// a place is inside a body is told by the winding number (Jacobson et al.
// 2013), with far triangles taken together (Barill et al. 2018).
#pragma once
#include "near.h"

namespace cloth {
// One end of the piece of curve two triangles share: where an edge passes
// through a triangle, or a corner both have.
struct Cut {
  int v[5]{}; // edge, then triangle. v[1] < 0: the corner v[0]
  double w[5]{};
  V3 x, u, n; // place, edge vector, and n = triangle normal / (normal . u)

  // How far the place runs for a small move. Without end if the edge lies in
  // the triangle's plane, so what it does is scaled to at most thirty.
  double calm() const {
    double l = v[1] < 0 ? 1 : std::sqrt(dot(u, u) * dot(n, n));
    return l > 30 ? 30 / l : 1;
  }
  // Derivative of b . x with respect to point j.
  V3 pull(int j, V3 b) const {
    if (v[1] < 0)
      return j ? V3{} : b;
    V3 t = n * dot(u, b);
    return j < 2 ? (b - t) * w[j] : t * w[j];
  }
};

// The exact sign of a sum of products, kept as a sum of doubles that do not
// overlap (Shewchuk 1997, grow-expansion).
struct Exact {
  double part[220];
  int n = 0;
  void add(double b) {
    int m = 0;
    for (int i = 0; i < n; i++) {
      double a = part[i], t = a + b, z = t - a, low = (a - (t - z)) + (b - z);
      b = t;
      if (low != 0)
        part[m++] = low;
    }
    if (b != 0)
      part[m++] = b;
    n = m;
  }
  void add(double a, double b, double c) {
    double p = a * b, q = std::fma(a, b, -p);
    for (double r : {q, p}) {
      double u = r * c;
      add(std::fma(r, c, -u)), add(u);
    }
  }
  int sign() const { return n ? part[n - 1] > 0 ? 1 : -1 : 0; }
};

// Sign of the determinant of four rows (x, y, z, h).
inline int volume(const V3 *r, const double *h) {
  Exact e;
  for (int out = 0; out < 4; out++) {
    if (h[out] == 0)
      continue;
    V3 q[3];
    for (int i = 0, k = 0; i < 4; i++)
      if (i != out)
        q[k++] = r[i];
    double s = out % 2 ? -1 : 1;
    for (int i = 0; i < 3; i++) {
      int j = (i + 1) % 3, k = (i + 2) % 3;
      e.add(s * q[0][i], q[1][j], q[2][k]), e.add(-s * q[0][i], q[1][k], q[2][j]);
    }
  }
  return e.sign();
}

// Which way round four points lie. The answer is exact, and points in one plane
// count as moved out of it by a hair, the lower their number the further
// (simulation of simplicity, Edelsbrunner and Muecke 1990). So all triangles
// agree, and a sheet that lies flat does not cut itself.
inline bool turned(const V3 *x, int a, int b, int c, int d) {
  int q[4] = {a, b, c, d};
  bool odd = false;
  for (int i = 0; i < 3; i++)
    for (int j = 3; j > i; j--)
      if (q[j] < q[j - 1])
        std::swap(q[j], q[j - 1]), odd = !odd;
  V3 o = x[q[0]], u = x[q[1]] - o, v = x[q[2]] - o, w = x[q[3]] - o;
  double g = dot(cross(u, v), w);
  auto size = [](V3 a) { return std::abs(a.x) + std::abs(a.y) + std::abs(a.z); };
  if (std::abs(g) > 4e-15 * size(u) * size(v) * size(w))
    return g > 0 != odd;
  const V3 r[4] = {o, x[q[1]], x[q[2]], x[q[3]]};
  const double one[4] = {1, 1, 1, 1};
  int side = volume(r, one);
  // Moving all points along one direction changes the volume linearly.
  for (V3 way : {V3{0, 0, 1}, V3{0, 1, 0}, V3{1, 0, 0}})
    for (int i = 0; i < 4 && !side; i++) {
      V3 z[4] = {r[0], r[1], r[2], r[3]};
      double h[4] = {1, 1, 1, 1};
      z[i] = way, h[i] = 0;
      side = volume(z, h);
    }
  return side > 0 != odd;
}

inline bool through(const V3 *x, int a, int b, const Tri &t, Cut &c) {
  if (turned(x, a, t[0], t[1], t[2]) == turned(x, b, t[0], t[1], t[2]))
    return false;
  bool side = turned(x, a, b, t[0], t[1]);
  if (side != turned(x, a, b, t[1], t[2]) || side != turned(x, a, b, t[2], t[0]))
    return false;
  V3 p = x[a], u = x[b] - p, e = x[t[1]] - x[t[0]], f = x[t[2]] - x[t[0]];
  V3 n = cross(e, f), o = p - x[t[0]];
  double k = dot(n, u);
  if (k == 0) // cut by that hair only: anywhere on it will do, and it pulls nowhere
    k = 1e-300, n = {};
  double s = std::clamp(-dot(n, o) / k, 0., 1.);
  V3 q = cross(o, u);
  double v = std::clamp(dot(f, q) / k, 0., 1.);
  double w = std::clamp(-dot(e, q) / k, 0., 1. - v);
  c = {{a, b, t[0], t[1], t[2]}, {1 - s, s, 1 - v - w, v, w}, p + u * s, u, n * (1 / k)};
  return true;
}

// The two ends of the curve in a pair of triangles, false if they don't cut.
inline bool cut(const V3 *x, const Tri &a, const Tri &b, Cut *c) {
  int same = 0, k = 0;
  for (int i : a)
    for (int j : b)
      if (i == j) {
        same++;
        c[k] = {{i, -1, -1, -1, -1}, {1, 0, 0, 0, 0}, x[i], {}, {}};
      }
  if (same > 1)
    return false;
  k = same;
  for (int side = 0; side < 2; side++) {
    auto &p = side ? b : a, &q = side ? a : b;
    if (q[0] == q[1] || q[1] == q[2] || q[2] == q[0])
      continue; // nothing goes through a wire or a loose point, and they have edges without length
    for (int j = 0; j < 3 && k < 2; j++) {
      int i0 = std::min(p[j], p[(j + 1) % 3]), i1 = std::max(p[j], p[(j + 1) % 3]);
      if (i0 == i1 || same && (i0 == c[0].v[0] || i1 == c[0].v[0]))
        continue;
      k += through(x, i0, i1, q, c[k]);
    }
  }
  return k == 2;
}

// How often a closed surface goes round a point: 0 outside, 1 or -1 inside.
struct Winding {
  const Tree *tree = nullptr;
  std::vector<V3> area, mid;
  std::vector<double> size;
  std::vector<std::array<V3, 3>> tri; // of each leaf node

  template <class F> void build(const Tree &t, F corners) {
    tree = &t;
    int n = t.node.size();
    area.assign(n, {}), mid.assign(n, {}), size.assign(n, 0), tri.resize(n);
    std::vector<double> sum(n);
    for (int k = n - 1; k >= 0; k--) {
      if (t.node[k].item >= 0) {
        auto q = tri[k] = corners(t.node[k].item);
        area[k] = cross(q[1] - q[0], q[2] - q[0]) * .5;
        mid[k] = (q[0] + q[1] + q[2]) * (1 / 3.);
        sum[k] = norm(area[k]);
        for (V3 p : q)
          size[k] = std::max(size[k], norm(p - mid[k]));
      } else {
        int a = k + 1, b = t.node[k].right;
        sum[k] = sum[a] + sum[b];
        area[k] = area[a] + area[b];
        mid[k] = sum[k] > 0 ? (mid[a] * sum[a] + mid[b] * sum[b]) * (1 / sum[k]) : mid[a];
        size[k] = std::max(norm(mid[a] - mid[k]) + size[a], norm(mid[b] - mid[k]) + size[b]);
      }
    }
  }

  double operator()(V3 p) const {
    double w = 0;
    for (int k = 0, n = area.size(); k < n;) {
      V3 r = mid[k] - p;
      double l = norm(r);
      if (l > 3 * size[k]) {
        w += dot(area[k], r) / (l * l * l);
        k = tree->node[k].skip;
      } else {
        if (tree->node[k].item >= 0) {
          V3 a = tri[k][0] - p, b = tri[k][1] - p, c = tri[k][2] - p;
          double x = norm(a), y = norm(b), z = norm(c);
          w += 2 * std::atan2(dot(a, cross(b, c)),
                              x * y * z + dot(a, b) * z + dot(b, c) * x + dot(c, a) * y);
        }
        k++;
      }
    }
    return w / (4 * pi);
  }
};
} // namespace cloth
