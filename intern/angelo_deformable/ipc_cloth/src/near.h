// SPDX-License-Identifier: MIT OR Apache-2.0
// Which pieces are near, how near, and how far each point may move.
#pragma once
#include "cloth.h"
#include <numeric>

namespace cloth {
struct Box {
  V3 lo{1e300, 1e300, 1e300}, hi{-1e300, -1e300, -1e300};
  void add(V3 p) {
    for (int i = 0; i < 3; i++)
      lo[i] = std::min(lo[i], p[i]), hi[i] = std::max(hi[i], p[i]);
  }
  void add(const Box &b) { // an empty one adds nothing
    for (int i = 0; i < 3; i++)
      lo[i] = std::min(lo[i], b.lo[i]), hi[i] = std::max(hi[i], b.hi[i]);
  }
  void grow(double r) { lo -= V3{r, r, r}, hi += V3{r, r, r}; }
  bool meets(const Box &b) const {
    return lo.x <= b.hi.x && b.lo.x <= hi.x && lo.y <= b.hi.y &&
           b.lo.y <= hi.y && lo.z <= b.hi.z && b.lo.z <= hi.z;
  }
  bool holds(V3 p) const {
    return p.x >= lo.x && p.x <= hi.x && p.y >= lo.y && p.y <= hi.y &&
           p.z >= lo.z && p.z <= hi.z;
  }
};

// Built once from the rest shape, refitted afterwards. Depth-first order with
// skip links, so a walk needs no stack.
struct Tree {
  struct Node {
    int skip, item, right; // item < 0 inside
  };
  std::vector<Node> node;
  std::vector<Box> box;

  // Always split in the middle: a branch over m items has 2 m - 1 nodes, so each knows its place and branches are built side by side.
  void build(const std::vector<V3> &mid) {
    std::vector<int> id(mid.size());
    std::iota(id.begin(), id.end(), 0);
    node.assign(id.empty() ? 0 : 2 * id.size() - 1, {0, -1, -1});
    struct Branch { int a, b, k; };
    std::vector<Branch> now;
    if (!id.empty())
      now.push_back({0, int(id.size()), 0});
    while (!now.empty()) { // the big ones split side by side, level by level, the small ones each to its end
      std::vector<Branch> then(2 * now.size());
      deal(now.size(), 1, [&](int64_t i) {
        auto [a, b, k] = now[i];
        if (b - a <= 2000)
          return split(mid, id, a, b, k);
        int m = halve(mid, id, a, b, k);
        then[2 * i] = {a, m, k + 1}, then[2 * i + 1] = {m, b, node[k].right};
      });
      std::erase_if(then, [](const Branch &q) { return q.a == q.b; });
      now = std::move(then);
    }
    box.resize(node.size());
  }
  void split(const std::vector<V3> &mid, std::vector<int> &id, int a, int b, int k) {
    if (b - a == 1) {
      node[k].skip = k + 1, node[k].item = id[a];
      return;
    }
    int m = halve(mid, id, a, b, k);
    split(mid, id, a, m, k + 1), split(mid, id, m, b, node[k].right);
  }
  // One node over the items a to b. Returns where its second branch begins.
  int halve(const std::vector<V3> &mid, std::vector<int> &id, int a, int b, int k) {
    Box all;
    for (int i = a; i < b; i++)
      all.add(mid[id[i]]);
    V3 s = all.hi - all.lo;
    int axis = s.x >= s.y && s.x >= s.z ? 0 : s.y >= s.z ? 1 : 2;
    int m = (a + b) / 2;
    std::nth_element(id.begin() + a, id.begin() + m, id.begin() + b,
                     [&](int i, int j) {
                       double u = mid[i][axis], v = mid[j][axis];
                       return u < v || u == v && i < j;
                     });
    node[k].skip = k + 2 * (b - a) - 1, node[k].right = k + 2 * (m - a);
    return m;
  }
  void refit(const std::vector<Box> &leaf) {
    for (int k = int(node.size()) - 1; k >= 0; k--)
      if (node[k].item >= 0)
        box[k] = leaf[node[k].item];
      else {
        box[k] = box[k + 1];
        box[k].add(box[node[k].right]);
      }
  }
  template <class F> void walk(const Box &b, F f) const {
    for (int k = 0, n = node.size(); k < n;)
      if (!b.meets(box[k]))
        k = node[k].skip;
      else {
        if (node[k].item >= 0)
          f(node[k].item);
        k++;
      }
  }
};

// Closest points. Weights sum to one on each side. Corners may lie on each other:
// skin drawn on to a crease has such edges and triangles.
inline void pointTriangle(V3 p, V3 a, V3 b, V3 c, double *w) {
  V3 ab = b - a, ac = c - a, ap = p - a;
  double l1 = dot(ab, ab), l2 = dot(ac, ac), l3 = dot(ab, ac);
  if (l1 * l2 - l3 * l3 <= 1e-12 * l1 * l2) { // no area: the nearest place on its sides
    V3 q[3] = {a, b, c};
    double best = 1e300;
    for (int k = 0; k < 3; k++) {
      V3 e = q[(k + 1) % 3] - q[k];
      double l = dot(e, e), v = l > 0 ? std::clamp(dot(p - q[k], e) / l, 0., 1.) : 0;
      if (double g = norm(q[k] + e * v - p); g < best)
        best = g, w[k] = 1 - v, w[(k + 1) % 3] = v, w[(k + 2) % 3] = 0;
    }
    return;
  }
  double d1 = dot(ab, ap), d2 = dot(ac, ap);
  if (d1 <= 0 && d2 <= 0)
    return void((w[0] = 1, w[1] = w[2] = 0));
  V3 bp = p - b;
  double d3 = dot(ab, bp), d4 = dot(ac, bp);
  if (d3 >= 0 && d4 <= d3)
    return void((w[1] = 1, w[0] = w[2] = 0));
  double vc = d1 * d4 - d3 * d2;
  if (vc <= 0 && d1 >= 0 && d3 <= 0) {
    double v = d1 / (d1 - d3);
    return void((w[0] = 1 - v, w[1] = v, w[2] = 0));
  }
  V3 cp = p - c;
  double d5 = dot(ab, cp), d6 = dot(ac, cp);
  if (d6 >= 0 && d5 <= d6)
    return void((w[2] = 1, w[0] = w[1] = 0));
  double vb = d5 * d2 - d1 * d6;
  if (vb <= 0 && d2 >= 0 && d6 <= 0) {
    double v = d2 / (d2 - d6);
    return void((w[0] = 1 - v, w[1] = 0, w[2] = v));
  }
  double va = d3 * d6 - d5 * d4;
  if (va <= 0 && d4 - d3 >= 0 && d5 - d6 >= 0) {
    double v = (d4 - d3) / ((d4 - d3) + (d5 - d6));
    return void((w[0] = 0, w[1] = 1 - v, w[2] = v));
  }
  double s = 1 / (va + vb + vc);
  w[1] = vb * s, w[2] = vc * s, w[0] = 1 - w[1] - w[2];
}

inline void edgeEdge(V3 p, V3 q, V3 r, V3 s, double *w) {
  V3 d1 = q - p, d2 = s - r, o = p - r;
  double a = dot(d1, d1), e = dot(d2, d2), f = dot(d2, o), c = dot(d1, o),
         b = dot(d1, d2), den = a * e - b * b;
  double u = den > 1e-14 * a * e ? std::clamp((b * f - c * e) / den, 0., 1.) : 0;
  double v = e > 0 ? (b * u + f) / e : -1; // no length: the point r against p q
  if (v < 0)
    v = 0, u = a > 0 ? std::clamp(-c / a, 0., 1.) : 0;
  else if (v > 1)
    v = 1, u = a > 0 ? std::clamp((b - c) / a, 0., 1.) : 0;
  w[0] = 1 - u, w[1] = u, w[2] = 1 - v, w[3] = v;
}

// Up to four points in two groups: point | triangle, or edge | edge.
struct Pair {
  int v[4]{};
  bool edges = false;
  float body = 0;    // 1 if one side is a body
  double reach = 0;  // the barrier acts below this distance
  double area = 0;
  double blunt = 0;  // edge pairs fade out when nearly parallel
  double push = 0; // Pa, nominal contact pressure
  double core = 0; // no closer than this, the threads don't give way further
  double from = 1; // gap at the start of the step, as below, at most 1
  double begin = 1, stiff = 0; // the line that touches its force curve at the nominal pressure
  // The gap as a share of the layer that gives way: 0 at the core, 1 at the reach.
  double layer() const { return reach - core; }
  double gap(double d) const { return (d - core) / layer(); }
};
struct Near {
  V3 n;        // from the second group to the first
  double w[4]{}; // signed, so that sum w x = n d
  double d = 0;
};
inline Near nearest(const Pair &p, const V3 *x) {
  Near r;
  V3 a = x[p.v[0]], b = x[p.v[1]], c = x[p.v[2]], d = x[p.v[3]];
  if (p.edges) {
    edgeEdge(a, b, c, d, r.w);
    r.w[2] = -r.w[2], r.w[3] = -r.w[3];
  } else {
    r.w[0] = 1;
    pointTriangle(a, b, c, d, r.w + 1);
    for (int i = 1; i < 4; i++)
      r.w[i] = -r.w[i];
  }
  V3 o = a * r.w[0] + b * r.w[1] + c * r.w[2] + d * r.w[3];
  r.d = norm(o);
  r.n = r.d > 0 ? o * (1 / r.d) : V3{};
  return r;
}

// True if the straight moves x + d t keep the pair at least `margin` apart at
// every moment. One plane with a fixed direction proves it when it separates
// both ends of the move. Parts that turn need a plane that turns as well, so a
// move without one is halved in time until each piece has its own.
inline bool apart(const Pair &p, const std::vector<V3> &x, const std::vector<V3> &d,
                  const std::vector<double> &t, double margin, double *met = nullptr) {
  V3 a[4], u[4];
  for (int j = 0; j < 4; j++)
    a[j] = x[p.v[j]], u[j] = d[p.v[j]] * t[p.v[j]];
  Pair q = p;
  for (int j = 0; j < 4; j++)
    q.v[j] = j;
  int k = p.edges ? 2 : 1;
  auto separated = [&](V3 n, double s) {
    double lo = 1e300, hi = -1e300;
    for (int j = 0; j < 4; j++) {
      double e = dot(n, a[j] + u[j] * s);
      j < k ? lo = std::min(lo, e) : hi = std::max(hi, e);
    }
    return lo - hi >= margin;
  };
  constexpr int parts = 4096;
  for (int at = 0, step = parts; at < parts;) {
    // The direction between the closest points half way through the piece.
    double s0 = double(at) / parts, s1 = double(at + step) / parts;
    V3 b[4];
    for (int j = 0; j < 4; j++)
      b[j] = a[j] + u[j] * ((s0 + s1) / 2);
    V3 n = nearest(q, b).n;
    if (separated(n, s0) && separated(n, s1)) {
      at += step;
      while (step < parts && at % (2 * step) == 0)
        step *= 2;
    } else if (step == 1) {
      if (met)
        *met = s0;
      return false;
    }
    else
      step /= 2;
  }
  return true;
}

// The gap that a move has to leave: a tenth, but as long as there is more, not
// less than a twentieth of the reach. There the contact pushes with some twenty
// times its nominal pressure. Closer than that only wrecks the next rounds,
// which can do no more than double a tiny gap.
inline double spare(const Pair &p, double d) {
  double g = d - p.core;
  return p.core + std::max(.1 * g, std::min(.05 * p.layer(), .9 * g));
}

// Shorten the moves d by a factor t for each point so that no pair crosses.
//
// The direction n between the closest points separates the pair now. The parts
// move in straight lines at constant speed, so n·x is linear in time. If n also
// separates the ends, it separates throughout. Where it would not, a plane
// normal to n is put between the ends, no closer to either side than half of
// `spare`, and points beyond it are shortened to reach it.
inline int shorten(const std::vector<Pair> &pair, const std::vector<Near> &near,
                   const std::vector<V3> &x, const std::vector<V3> &d,
                   const std::vector<char> &fixed, std::vector<double> &t) {
  int64_t m = pair.size();
  std::vector<char> close(m);
  each(m, [&](int64_t i) {
    auto &p = pair[i];
    double g = 0, h = 0;
    int k = p.edges ? 2 : 1;
    for (int j = 0; j < 4; j++)
      (j < k ? g : h) = std::max(j < k ? g : h, norm(d[p.v[j]]));
    close[i] = g + h > near[i].d - spare(p, near[i].d);
  });
  std::vector<int> list;
  for (int64_t i = 0; i < m; i++)
    if (close[i])
      list.push_back(i);
  int rounds = 0;
  for (; rounds < 60; rounds++) {
    // After some rounds fall back to a plane fixed in space, which needs no
    // agreement between neighbours and always ends.
    bool still = rounds >= 40;
    int changed = 0;
    std::vector<int> bad;
    std::vector<char> hit(list.size());
    each(list.size(), [&](int64_t q) {
      auto &p = pair[list[q]];
      auto &c = near[list[q]];
      int k = p.edges ? 2 : 1;
      double a = 1e300, b = -1e300;
      for (int j = 0; j < 4; j++) {
        double s = dot(c.n, x[p.v[j]] + d[p.v[j]] * t[p.v[j]]);
        if (j < k)
          a = std::min(a, s);
        else
          b = std::max(b, s);
      }
      double keep = spare(p, c.d) * (1 - 1e-9);
      hit[q] = a - b < keep && !apart(p, x, d, t, keep);
    });
    for (size_t q = 0; q < list.size(); q++)
      if (hit[q])
        bad.push_back(list[q]);
    if (bad.empty())
      break;
    // Ordered minimum, so the result is the same on any number of threads.
    std::vector<double> before = t;
    for (int i : bad) {
      auto &p = pair[i];
      auto &c = near[i];
      int k = p.edges ? 2 : 1;
      double a0 = 1e300, b0 = -1e300, a1 = 1e300, b1 = -1e300;
      bool fa = false, fb = false;
      for (int j = 0; j < 4; j++) {
        int v = p.v[j];
        double s = dot(c.n, x[v]), e = s + dot(c.n, d[v]) * before[v];
        if (j < k)
          a0 = std::min(a0, s), a1 = std::min(a1, e), fa |= fixed[v];
        else
          b0 = std::max(b0, s), b1 = std::max(b1, e), fb |= fixed[v];
      }
      // Share the room in proportion to how fast each side closes. A body goes
      // where it must if the cloth can yield.
      double keep = spare(p, c.d), half = keep / 2, ca = a0 - a1, cb = b1 - b0;
      double s = ca <= 0   ? a1 - half
                 : cb <= 0 ? b1 + half
                 : fa != fb
                     ? (fa ? a1 - half : b1 + half)
                     : b0 + half + (c.d - keep) * cb / (ca + cb);
      s = std::clamp(s, b0 + half, a0 - half);
      if (still)
        s = (a0 + b0) / 2;
      for (int j = 0; j < 4; j++) {
        int v = p.v[j];
        double side = j < k ? 1 : -1;
        double from = side * (dot(c.n, x[v]) - s) - half,
               move = side * dot(c.n, d[v]);
        if (move < 0 && from + move * t[v] < 0) {
          double q = std::max(0., from / -move) * (1 - 1e-12);
          if (q < t[v])
            t[v] = q, changed++;
        }
      }
    }
    if (!changed && !still)
      rounds = std::max(rounds, 39);
  }
  return rounds;
}
} // namespace cloth
