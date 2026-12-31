// SPDX-License-Identifier: MIT OR Apache-2.0
// Preconditioner for the linear system. The points are split into patches of
// neighbours; each patch is solved exactly, and so is the system in which every
// patch moves and turns as a whole: folds cost next to nothing, and shifts alone would
// have to stretch the cloth between patches to show one. The sum of both answers is the preconditioned residual.
// (Two-level additive Schwarz, Dryja and Widlund 1987; for cloth with contact as
// in Wu, Wang and Wang 2022.) One point at a time hardly sees a stiff contact
// between two soft points, nor how a whole sheet moves.
#pragma once
#include "levels.h"
#include <atomic>
#include <numeric>

namespace cloth {
class Schwarz {
public:
  // Points that move, by position in patches of at most `size` neighbours.
  // row(i, add) calls add(j, M) for every block of row i. False if the matrix has
  // no minimum.
  // `bare` is the same without the springs that come and go, extra(add) gives those.
  template <class F, class F0, class G>
  bool build(const std::vector<char> &held, const std::vector<V3> &x, int size, F row, F0 bare, G extra) {
    int n = held.size();
    std::vector<int> id;
    for (int i = 0; i < n; i++)
      if (!held[i])
        id.push_back(i);
    if (id != free || int(patch.size()) != n) {
      recut = true;
      free = id, patch.assign(n, -1), field.assign(n, -1), patches = fields = 0;
      if (!id.empty())
        halve(x, id, 0, id.size(), size, 0);
      core.assign(patches, {}), wide.assign(fields, {});
      for (int i : id)
        core[patch[i]].push_back(i), wide[field[i]].push_back(i);
      item.assign(patches, {}), fine.assign(patches, {}), solved.assign(patches, {});
    }
    whole.assign(fields, {}), middle.resize(fields), reach.resize(fields);
    arm.assign(n, {}), own.assign(n, 0);
    each(fields, [&](int64_t p) {
      V3 mid;
      for (int i : wide[p])
        mid += x[i] * (1. / wide[p].size());
      middle[p] = mid;
      double far = 1e-9;
      for (int i : wide[p])
        far = std::max(far, norm(x[i] - mid));
      reach[p] = far;
      for (int i : wide[p])
        arm[i] = (x[i] - mid) * (1 / far), own[i] = stiffness(i, row);
    }, 1);
    std::vector<char> bad(patches);
    deal(patches, 1, [&](int64_t p) { bad[p] = !solve(p, row); });
    deal(fields, 1, [&](int64_t p) {
      for (int i : wide[p])
        bare(i, [&](int j, const M3 &b) {
          if (field[j] >= 0)
            gather(i, j, b);
        });
      // Few points don't turn in every direction. The rest gets a little hold.
      double turn = 0, *w = couple(p, p);
      for (int u = 0; u < 6; u++)
        turn = std::max(turn, w[7 * u]);
      for (int u = 0; u < 6; u++)
        w[7 * u] += 1e-9 * turn;
    });
    if (std::count(bad.begin(), bad.end(), 1))
      return false;
    share();
    return factor(extra);
  }

  // The next build cuts new patches, from where the points are then.
  void forget() { free.clear(), patch.clear(); }

  // The matrix of the last build and some contacts more. Only the patches of the
  // `points` at which it changed since the last call are solved anew. extra(add)
  // calls add(i, j, M) for all that the contacts add to that of the last build.
  template <class F, class G> bool amend(const std::vector<int> &points, F row, G extra) {
    std::vector<char> changed(patches), mark(patch.size());
    for (int i : points)
      mark[i] = patch[i] >= 0;
    deal(mark.size(), 16, [&](int64_t i) {
      if (mark[i])
        own[i] = stiffness(i, row);
    });
    for (size_t i = 0; i < mark.size(); i++)
      if (mark[i]) {
        changed[patch[i]] = 1;
        for (int k = from[i]; k < from[i + 1]; k++)
          changed[slot[k].first] = 1;
      }
    std::vector<int> todo;
    for (int p = 0; p < patches; p++)
      if (changed[p])
        todo.push_back(p);
    std::vector<char> bad(todo.size());
    deal(todo.size(), 1, [&](int64_t e) { bad[e] = !solve(todo[e], row); });
    if (std::count(bad.begin(), bad.end(), 1))
      return false;
    share();
    return factor(extra);
  }
  // The coarse system with the springs that come and go.
  template <class G> bool factor(G extra) {
    auto plain = whole;
    deal(fields, 1, [&](int64_t p) {
      for (int i : wide[p])
        extra(i, [&](int j, const M3 &b) {
          if (patch[j] >= 0)
            gather(i, j, b);
        });
    });
    bool good = coarse.factor(middle, reach, whole, recut);
    recut = false;
    whole = std::move(plain);
    return good;
  }

  void apply(const std::vector<V3> &r, std::vector<V3> &z) {
    int m = 6 * fields;
    std::vector<double> sum(m), move(m);
    part.resize(patches);
    each(fields, [&](int64_t p) {
      for (int i : wide[p]) {
        V3 f = r[i], t = cross(arm[i], f);
        for (int u = 0; u < 3; u++)
          sum[6 * p + u] += f[u], sum[6 * p + 3 + u] += t[u];
      }
    }, 8);
    coarse.solve(sum, move);
    deal(patches, 1, [&](int64_t p) {
      static thread_local std::vector<float> a;
      int l = 3 * item[p].size();
      a.resize(l), part[p].resize(l);
      for (int k = 0; k < l; k++)
        a[k] = float(r[item[p][k / 3]][k % 3]);
      for (int i = 0; i < l; i++)
        part[p][i] = product(&fine[p][size_t(i) * l], a.data(), l);
    });
    each(free.size(), [&](int64_t e) {
      int i = free[e];
      const double *g = &move[6 * field[i]];
      V3 s = V3{g[0], g[1], g[2]} + cross(V3{g[3], g[4], g[5]}, arm[i]);
      for (int k = from[i]; k < from[i + 1]; k++) {
        const float *q = &part[slot[k].first][3 * slot[k].second];
        s += V3{q[0], q[1], q[2]};
      }
      z[i] = s;
    });
  }

private:
  template <class F> static double stiffness(int i, F row) {
    double s = 0;
    row(i, [&](int j, const M3 &b) { s += j == i ? b.m[0] + b.m[4] + b.m[8] : 0; });
    return s;
  }
  // A patch and all points outside that are strongly tied to one of it, solved
  // exactly. Without them a stiff contact or thread between two patches belongs to
  // neither, and one such place takes hundreds of iterations.
  template <class F> bool solve(int p, F row) {
    auto in = core[p];
    std::vector<std::pair<int, double>> tie;
    for (int i : core[p]) {
      tie.clear();
      row(i, [&](int j, const M3 &b) {
        if (patch[j] < 0 || patch[j] == p)
          return;
        double s = b.m[0] + b.m[4] + b.m[8];
        for (auto &e : tie)
          if (e.first == j)
            return void(e.second += s);
        tie.push_back({j, s});
      });
      for (auto [j, s] : tie)
        if (s * s > .04 * own[i] * own[j])
          in.push_back(j);
    }
    std::sort(in.begin() + core[p].size(), in.end());
    in.erase(std::unique(in.begin() + core[p].size(), in.end()), in.end());
    static thread_local std::vector<int> spot;
    spot.resize(patch.size(), -1);
    for (size_t k = 0; k < in.size(); k++)
      spot[in[k]] = k;
    int m = 3 * in.size();
    std::vector<double> a(size_t(m) * m);
    for (size_t k = 0; k < in.size(); k++)
      row(in[k], [&](int j, const M3 &b) {
        if (spot[j] >= 0)
          for (int u = 0; u < 3; u++)
            for (int v = 0; v < 3; v++)
              a[(3 * k + u) * m + 3 * spot[j] + v] += b.m[3 * u + v];
      });
    for (int i : in)
      spot[i] = -1;
    // As long as its matrix has hardly changed the old answer will do.
    if (in == item[p]) {
      auto &b = solved[p];
      double off = 0;
      for (int i = 0; i < m; i++) {
        double s = 0;
        for (int j = 0; j < m; j++)
          s += std::abs(a[size_t(i) * m + j] - b[size_t(i) * m + j]) / b[size_t(j) * m + j];
        off = std::max(off, s);
      }
      if (off < keep)
        return true;
    }
    solved[p].assign(a.begin(), a.end()), item[p] = in;
    made++;
    if (invert(a, m, fine[p]))
      return true;
    item[p].clear();
    return false;
  }
  // In which patches a point is, and as which of their points.
  void share() {
    int n = patch.size();
    from.assign(n + 1, 0);
    for (auto &l : item)
      for (int i : l)
        from[i + 1]++;
    for (int i = 0; i < n; i++)
      from[i + 1] += from[i];
    slot.resize(from[n]);
    auto to = from;
    for (int p = 0; p < patches; p++)
      for (size_t k = 0; k < item[p].size(); k++)
        slot[to[item[p][k]]++] = {p, int(k)};
  }
  // What block (i, j) is for the motions of both patches.
  void gather(int i, int j, const M3 &b) {
    double *w = couple(field[i], field[j]);
    V3 e[6] = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}};
    for (int v = 0; v < 3; v++)
      e[3 + v] = cross(e[v], arm[j]);
    for (int v = 0; v < 6; v++) {
      V3 f = b * e[v], t = cross(arm[i], f);
      for (int u = 0; u < 3; u++) {
        w[6 * u + v] += f[u];
        w[6 * u + 18 + v] += t[u];
      }
    }
  }
  double *couple(int p, int q) {
    for (auto &e : whole[p])
      if (e.j == q)
        return e.m.data();
    whole[p].push_back({q, {}});
    return whole[p].back().m.data();
  }
  static constexpr double keep = .3; // a patch is solved again if a row of its matrix moved more
  static constexpr int span = 64; // points that move as one in the coarse system
  int patches = 0, fields = 0;
  std::vector<int> free;
  std::vector<std::vector<float>> solved; // the matrix that `fine` belongs to
public:
  std::atomic<int> made{0};
private:
  std::vector<int> patch; // the one a point belongs to
  std::vector<int> field; // its part of the coarse system
  std::vector<std::vector<int>> wide;
  std::vector<std::vector<int>> core, item; // points of a patch, and with those tied to them
  std::vector<int> from;
  std::vector<std::pair<int, int>> slot;
  std::vector<double> own;               // stiffness of a point
  std::vector<std::vector<float>> part;  // answers of the patches
  std::vector<std::vector<float>> fine; // inverses
  Levels::Rows whole; // the coarse matrix of the last build
  std::vector<V3> middle;
  Levels coarse;
  std::vector<double> reach; // of a part around its middle
  bool recut = true;
  std::vector<V3> arm; // from the middle of the patch, over its size

  void halve(const std::vector<V3> &x, std::vector<int> &id, int a, int b, int size, int before) {
    // `before`: how many points the part had that this one was cut from
    if (b - a <= span && (before > span || !before)) {
      for (int k = a; k < b; k++)
        field[id[k]] = fields;
      fields++;
    }
    if (b - a <= size) {
      for (int k = a; k < b; k++)
        patch[id[k]] = patches;
      patches++;
      return;
    }
    V3 lo = x[id[a]], hi = lo;
    for (int k = a; k < b; k++)
      for (int u = 0; u < 3; u++)
        lo[u] = std::min(lo[u], x[id[k]][u]), hi[u] = std::max(hi[u], x[id[k]][u]);
    V3 s = hi - lo;
    int u = s.x >= s.y && s.x >= s.z ? 0 : s.y >= s.z ? 1 : 2, m = (a + b) / 2;
    std::nth_element(id.begin() + a, id.begin() + m, id.begin() + b, [&](int i, int j) {
      return x[i][u] < x[j][u] || x[i][u] == x[j][u] && i < j;
    });
    halve(x, id, a, m, size, b - a), halve(x, id, m, b, size, b - a);
  }
  static float product(const float *a, const float *b, int n) {
    float s = 0;
#pragma omp simd reduction(+ : s)
    for (int k = 0; k < n; k++)
      s += a[k] * b[k];
    return s;
  }
};
} // namespace cloth
