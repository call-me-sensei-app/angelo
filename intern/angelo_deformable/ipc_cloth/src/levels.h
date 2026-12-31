// SPDX-License-Identifier: MIT OR Apache-2.0
// The coarse system of a preconditioner, again in levels. Its nodes are parts of the
// cloth that move and turn as a whole. Up to `size` neighbours and those strongly tied
// to them are solved exactly, all clusters at once; above them the same with each
// cluster as one node, until one is left (multilevel additive Schwarz, Dryja and
// Widlund 1991; for cloth Wu, Wang and Wang 2022). Every piece is a small inverse of
// its own, made again only if its matrix has changed.
#pragma once
#include "base.h"
#include <algorithm>
#include <array>
#include <atomic>
#include <deque>
#include <vector>

namespace cloth {
// The inverse of a symmetric matrix with a minimum (n x n, by rows; a is used up),
// by elimination in place, four rows at a time. False if a pivot is left with nothing.
inline bool invert(std::vector<double> &a, int n, std::vector<float> &out) {
  constexpr int wide = 4;
  std::vector<double> size(n);
  for (int i = 0; i < n; i++)
    size[i] = a[size_t(i) * n + i];
  auto row = [&](int i) { return a.data() + size_t(i) * n; };
  for (int k = 0; k < n; k += wide) {
    int e = std::min(k + wide, n);
    for (int q = k; q < e; q++) { // the four among themselves
      double *r = row(q), d = r[q];
      if (!(d > 1e-12 * size[q]))
        return false;
      r[q] = 1;
#pragma omp simd
      for (int j = 0; j < n; j++)
        r[j] /= d;
      for (int i = k; i < e; i++)
        if (i != q) {
          double *s = row(i), f = s[q];
          s[q] = 0;
#pragma omp simd
          for (int j = 0; j < n; j++)
            s[j] -= f * r[j];
        }
    }
    const double *r = row(k);
    for (int i = 0; i < n; i++)
      if (i < k || i >= e) {
        double *s = row(i), f[wide]{};
        for (int q = k; q < e; q++)
          f[q - k] = s[q], s[q] = 0;
        if (e - k == wide)
#pragma omp simd
          for (int j = 0; j < n; j++) {
            double z = s[j];
            for (int q = 0; q < wide; q++)
              z -= f[q] * r[size_t(q) * n + j];
            s[j] = z;
          }
        else
          for (int q = 0; q < e - k; q++)
            for (int j = 0; j < n; j++)
              s[j] -= f[q] * r[size_t(q) * n + j];
      }
  }
  out.assign(a.begin(), a.end());
  return true;
}

class Levels {
public:
  using M6 = std::array<double, 36>;
  struct Block { int j; M6 m; };
  using Rows = std::vector<std::vector<Block>>; // of node i, both halves of the matrix

  // Nodes at x that reach `far` around it: a node's turn is counted by how far it
  // moves its rim. `fresh` if they are others than last time.
  bool factor(const std::vector<V3> &x, const std::vector<double> &far, const Rows &a, bool fresh) {
    if (fresh || level.empty())
      level.assign(1, {});
    level[0].x = x, level[0].far = far;
    const Rows *rows = &a;
    for (size_t l = 0;; l++) {
      auto &q = level[l];
      int n = q.x.size();
      if (q.of.empty())
        cut(q);
      if (!solve(q, *rows))
        return false;
      if (q.core.size() <= 1)
        return true;
      if (l + 1 == level.size())
        level.push_back({});
      lift(level[l], level[l + 1], n);
      level[l + 1].rows = above(level[l], *rows);
      rows = &level[l + 1].rows;
    }
  }

  // x = M r.
  void solve(const std::vector<double> &r, std::vector<double> &x) {
    for (auto &q : level)
      q.in.assign(6 * q.x.size(), 0), q.out.assign(6 * q.x.size(), 0), q.part.resize(q.item.size());
    if (!level.empty())
      std::copy(r.begin(), r.end(), level[0].in.begin());
    for (size_t l = 0; l + 1 < level.size(); l++)
      for (size_t i = 0; i < level[l].x.size(); i++) {
        auto &q = level[l];
        const double *g = &q.in[6 * i];
        V3 f{g[0], g[1], g[2]}, t = cross(q.arm[i], f) + V3{g[3], g[4], g[5]} * q.share[i];
        double *o = &level[l + 1].in[6 * q.of[i]];
        for (int u = 0; u < 3; u++)
          o[u] += f[u], o[3 + u] += t[u];
      }
    for (auto &q : level)
      deal(q.item.size(), 1, [&](int64_t p) {
        int m = 6 * q.item[p].size();
        static thread_local std::vector<float> a;
        a.resize(m), q.part[p].resize(m);
        for (int k = 0; k < m; k++)
          a[k] = float(q.in[6 * q.item[p][k / 6] + k % 6]);
        for (int i = 0; i < m; i++) {
          float s = 0;
          const float *w = &q.inverse[p][size_t(i) * m];
#pragma omp simd reduction(+ : s)
          for (int k = 0; k < m; k++)
            s += w[k] * a[k];
          q.part[p][i] = s;
        }
      });
    for (size_t l = level.size(); l--;) {
      auto &q = level[l];
      for (size_t p = 0; p < q.item.size(); p++)
        for (size_t k = 0; k < q.part[p].size(); k++)
          q.out[6 * q.item[p][k / 6] + k % 6] += q.part[p][k];
      if (l + 1 < level.size())
        for (size_t i = 0; i < q.x.size(); i++) {
          const double *g = &level[l + 1].out[6 * q.of[i]];
          V3 h{g[3], g[4], g[5]}, s = V3{g[0], g[1], g[2]} + cross(h, q.arm[i]);
          for (int u = 0; u < 3; u++)
            q.out[6 * i + u] += s[u], q.out[6 * i + 3 + u] += h[u] * q.share[i];
        }
    }
    if (!level.empty())
      std::copy(level[0].out.begin(), level[0].out.end(), x.begin());
  }

private:
  static constexpr int size = 32;
  static constexpr double keep = .3; // as for the patches
  struct Level {
    std::vector<V3> x;
    std::vector<double> far;
    std::vector<int> of; // the cluster of a node
    std::vector<std::vector<int>> core, item;
    std::vector<std::vector<float>> inverse, solved;
    std::vector<V3> arm;       // from the middle of the cluster, over its reach
    std::vector<double> share; // reach of the node over that of the cluster
    Rows rows;
    std::vector<double> in, out;
    std::vector<std::vector<float>> part;
  };
  std::deque<Level> level; // stays in place as it grows

  static void cut(Level &q) {
    std::vector<int> id(q.x.size());
    for (size_t i = 0; i < id.size(); i++)
      id[i] = i;
    q.of.assign(id.size(), 0), q.core.clear();
    halve(q, id, 0, id.size());
    q.item.assign(q.core.size(), {}), q.inverse.assign(q.core.size(), {}), q.solved.assign(q.core.size(), {});
  }
  static void halve(Level &q, std::vector<int> &id, int a, int b) {
    if (b - a <= size) {
      for (int k = a; k < b; k++)
        q.of[id[k]] = q.core.size();
      if (a < b)
        q.core.push_back({id.begin() + a, id.begin() + b});
      return;
    }
    V3 lo = q.x[id[a]], hi = lo;
    for (int k = a; k < b; k++)
      for (int u = 0; u < 3; u++)
        lo[u] = std::min(lo[u], q.x[id[k]][u]), hi[u] = std::max(hi[u], q.x[id[k]][u]);
    V3 s = hi - lo;
    int u = s.x >= s.y && s.x >= s.z ? 0 : s.y >= s.z ? 1 : 2, m = (a + b) / 2;
    std::nth_element(id.begin() + a, id.begin() + m, id.begin() + b, [&](int i, int j) {
      return q.x[i][u] < q.x[j][u] || q.x[i][u] == q.x[j][u] && i < j;
    });
    halve(q, id, a, m), halve(q, id, m, b);
  }

  static bool solve(Level &q, const Rows &a) {
    int n = q.x.size();
    std::vector<double> own(n);
    auto trace = [](const M6 &m) { return m[0] + m[7] + m[14]; };
    for (int i = 0; i < n; i++)
      for (auto &b : a[i])
        if (b.j == i)
          own[i] += trace(b.m);
    std::atomic<bool> good{true};
    deal(q.core.size(), 1, [&](int64_t p) {
        static thread_local std::vector<int> spot; // -1 but in here
        auto in = q.core[p];
        for (int i : q.core[p])
          for (auto &b : a[i])
            if (double s = trace(b.m); q.of[b.j] != int(p) && s * s > .04 * own[i] * own[b.j])
              in.push_back(b.j);
        auto mid = in.begin() + q.core[p].size();
        std::sort(mid, in.end()), in.erase(std::unique(mid, in.end()), in.end());
        int m = 6 * in.size();
        std::vector<double> w(size_t(m) * m);
        if (int(spot.size()) < n)
          spot.resize(n, -1);
        for (size_t k = 0; k < in.size(); k++)
          spot[in[k]] = k;
        for (size_t k = 0; k < in.size(); k++)
          for (auto &b : a[in[k]])
            if (int j = spot[b.j]; j >= 0)
              for (int u = 0; u < 6; u++)
                for (int v = 0; v < 6; v++)
                  w[(6 * k + u) * m + 6 * j + v] += b.m[6 * u + v];
        for (int i : in)
          spot[i] = -1;
        if (in == q.item[p]) {
          auto &b = q.solved[p];
          double off = 0;
          for (int i = 0; i < m; i++) {
            double s = 0;
            for (int j = 0; j < m; j++)
              s += std::abs(w[size_t(i) * m + j] - b[size_t(i) * m + j]) / b[size_t(j) * m + j];
            off = std::max(off, s);
          }
          if (off < keep)
            return;
        }
        q.solved[p].assign(w.begin(), w.end()), q.item[p] = in;
        if (!invert(w, m, q.inverse[p]))
          q.item[p].clear(), good = false;
    });
    return good;
  }

  static void lift(Level &q, Level &up, int n) {
    int m = q.core.size();
    up.x.assign(m, {}), up.far.assign(m, 1e-9), q.arm.resize(n), q.share.resize(n);
    for (int p = 0; p < m; p++) {
      for (int i : q.core[p])
        up.x[p] += q.x[i] * (1. / q.core[p].size());
      for (int i : q.core[p])
        up.far[p] = std::max(up.far[p], norm(q.x[i] - up.x[p]) + q.far[i]);
      for (int i : q.core[p])
        q.arm[i] = (q.x[i] - up.x[p]) * (1 / up.far[p]), q.share[i] = q.far[i] / up.far[p];
    }
  }

  // What the matrix is for the motions of whole clusters.
  static Rows above(const Level &q, const Rows &a) {
    Rows out(q.core.size());
    // Column v of a node's motions by the six of its cluster.
    auto motion = [&](int i) {
      M6 l{};
      for (int v = 0; v < 3; v++) {
        V3 e, s;
        e[v] = 1, s = cross(e, q.arm[i]);
        l[7 * v] = 1, l[6 * (3 + v) + 3 + v] = q.share[i];
        for (int u = 0; u < 3; u++)
          l[6 * u + 3 + v] = s[u];
      }
      return l;
    };
    deal(q.core.size(), 1, [&](int64_t p) {
      for (int i : q.core[p]) {
        M6 l = motion(i);
        for (auto &b : a[i]) {
          M6 r = motion(b.j), t{};
          for (int u = 0; u < 6; u++)
            for (int v = 0; v < 6; v++)
              for (int k = 0; k < 6; k++)
                t[6 * u + v] += b.m[6 * u + k] * r[6 * k + v];
          double *w = nullptr;
          for (auto &e : out[p])
            if (e.j == q.of[b.j])
              w = e.m.data();
          if (!w)
            out[p].push_back({q.of[b.j], {}}), w = out[p].back().m.data();
          for (int u = 0; u < 6; u++)
            for (int v = 0; v < 6; v++)
              for (int k = 0; k < 6; k++)
                w[6 * u + v] += l[6 * k + u] * t[6 * k + v];
        }
      }
    });
    // One cluster alone, or a straight one, hardly turns in some direction.
    for (size_t p = 0; p < out.size(); p++)
      for (auto &e : out[p])
        if (e.j == int(p)) {
          double most = 0;
          for (int u = 0; u < 6; u++)
            most = std::max(most, e.m[7 * u]);
          for (int u = 0; u < 6; u++)
            e.m[7 * u] += 1e-9 * most;
        }
    return out;
  }
};
} // namespace cloth
