// SPDX-License-Identifier: MIT OR Apache-2.0
// What solids hold with: rubber's law in cubes. Per volume at rest, with F the change of
// shape at a place, j how much larger it has become there and J how much the whole cube:
//   mu/2 (|F|^2 - 3) - mu log j + lambda/2 (J - 1)^2
// The volume is held for the cube and not at every place of it, so that it bends freely though it
// can't be compressed (mean dilatation: Nagtegaal, Parks and Rice 1974, Simo, Taylor and Pister 1985).
// That alone lets a cube fold inside out in one place and swell in another. The logarithm is there against it: what is
// pressed flat resists without end. Below a hundredth it goes on as a parabola, so that what has folded comes back.
// A cube with little in it has corners that nothing in it feels. The empty part takes them along: it resists by a
// hundredth, but only to changing its shape in another way than the filled part does as a whole, so that no shape
// that is the same all over costs anything (in the spirit of ghost penalties, Burman 2010).
#pragma once
#include "cloth.h"

namespace cloth {
class Inside {
public:
  void start(const Scene &s, int points) {
    cell = s.cells, hang = s.hangs;
    for (auto &q : s.stuffs) {
      double mu = q.young / 2 / (1 + q.poisson), lame = q.young * q.poisson / (1 + q.poisson) / (1 - 2 * q.poisson);
      stuff.push_back({mu, lame, q.damping, q.density});
    }
    // Which of the eight corners of which cube, and which of the eleven of which spring, a point is.
    auto list = [&](auto &all, auto of, int wide, std::vector<int> &from, std::vector<int> &at) {
      from.assign(points + 1, 0);
      for (auto &a : all)
        for (int i : of(a))
          from[i + 1]++;
      for (int i = 0; i < points; i++)
        from[i + 1] += from[i];
      at.resize(from[points]);
      auto next = from;
      for (size_t k = 0; k < all.size(); k++)
        for (int j = 0; j < int(of(all[k]).size()); j++)
          at[next[of(all[k])[j]]++] = k * wide + j;
    };
    list(cell, [](auto &a) -> auto & { return a.corner; }, 8, cellFrom, cellAt);
    list(hang, [](auto &a) -> auto & { return a.v; }, 16, hangFrom, hangAt);
    young.assign(points, 0);
    for (auto &e : hang)
      for (int j = 0; j < 3; j++)
        young[e.v[j]] = s.stuffs[cell[cellAt[cellFrom[e.v[3]]] / 8].stuff].young;
  }
  bool none() const { return cell.empty() && hang.empty(); }
  double mass(int i) const {
    double m = 0;
    for (int k = cellFrom[i]; k < cellFrom[i + 1]; k++) {
      auto &c = cell[cellAt[k] / 8];
      for (auto &p : c.place)
        m += stuff[c.stuff].density * p.volume * weight(p, cellAt[k] % 8);
    }
    return m;
  }
  // kg/m2 that a touch of the skin has to deal with at once: the outer half of a cube.
  double behind(int i) const {
    double m = 0;
    for (int k = hangFrom[i]; k < hangFrom[i + 1]; k++)
      if (auto &q = hang[hangAt[k] / 16]; hangAt[k] % 16 < 3)
        for (int e = cellFrom[q.v[3]]; e < cellFrom[q.v[3] + 1]; e++)
          m = std::max(m, stuff[cell[cellAt[e] / 8].stuff].density * cell[cellAt[e] / 8].size / 2);
    return m;
  }
  // An eighth of a full cube here, kg.
  double whole(int i) const {
    double m = 0;
    for (int k = cellFrom[i]; k < cellFrom[i + 1]; k++)
      if (auto &c = cell[cellAt[k] / 8]; true)
        m = std::max(m, stuff[c.stuff].density * c.size * c.size * c.size / 8);
    return m;
  }
  // N/m that the empty part of the cubes here puts against a move of this corner alone.
  double hollow(int i) const {
    double w = 0;
    for (int k = cellFrom[i]; k < cellFrom[i + 1]; k++) {
      auto &c = cell[cellAt[k] / 8];
      double all = 0;
      for (auto &p : c.place)
        all += p.volume;
      if (Rest z = rest(c, all); z.some)
        for (int q = 0; q < 8; q++)
          w += stuff[c.stuff].mu * z.k[q] * dot(z.slope[q][cellAt[k] % 8], z.slope[q][cellAt[k] % 8]);
    }
    return w;
  }
  // Young's modulus of what this skin is around, 0: of nothing.
  double firm(int i) const { return none() ? 0 : young[i]; }

  double energy(const std::vector<V3> &x, const std::vector<V3> &x0, double h) const {
    double e = sum(cell.size(), [&](int64_t k) {
      auto &c = cell[k];
      auto &m = stuff[c.stuff];
      double all = 0, now = 0, e = 0;
      for (auto &p : c.place) {
        if (!(p.volume > 0))
          continue;
        M3 f = shape(c, p, x);
        double j = det(f);
        all += p.volume, now += p.volume * j, e += p.volume * m.mu * ((square(f) - 3) / 2 + flat(j)[0]);
        if (m.damp > 0)
          e += p.volume * m.mu * m.damp / h * square(stretch(f) + stretch(shape(c, p, x0)) * -1);
      }
      if (Rest z = rest(c, all); z.some)
        for (int q = 0; q < 8; q++)
          e += m.mu * z.k[q] / 2 * square(shape(c, z.slope[q], x));
      double j = now / all - 1;
      return e + all * m.lambda / 2 * j * j;
    });
    return e + sum(hang.size(), [&](int64_t k) {
      V3 u = off(hang[k], x);
      return hang[k].k * dot(u, u) / 2;
    });
  }

  // Forces and what row() needs, at x. `safe`: the share of the negative curvature that is left out.
  void look(const std::vector<V3> &x, const std::vector<V3> &x0, double h, double safe) {
    state.resize(cell.size()), force.resize(cell.size()), pull.resize(hang.size());
    each(cell.size(), [&](int64_t k) {
      auto &c = cell[k];
      auto &m = stuff[c.stuff];
      auto &s = state[k];
      double now = 0;
      s.all = 0, s.grow = {};
      for (int q = 0; q < 8; q++) {
        auto &p = c.place[q];
        s.f[q] = shape(c, p, x);
        double j = p.volume > 0 ? det(s.f[q]) : 1;
        auto l = flat(j);
        s.all += p.volume, now += p.volume * j, s.press[q] = m.mu * l[1], s.steep[q] = m.mu * l[2] * p.volume;
        s.still[q] = m.damp > 0 ? stretch(shape(c, p, x0)) : M3{};
      }
      for (double &p : s.press)
        p += m.lambda * (now / s.all - 1);
      s.visc = 2 * m.mu * m.damp / h, s.keep = 1 - safe;
      auto &g = force[k];
      g = {};
      for (int q = 0; q < 8; q++) {
        auto &p = c.place[q];
        if (!(p.volume > 0))
          continue;
        M3 shear = s.f[q] * m.mu;
        s.co[q] = cofactor(s.f[q]);
        if (m.damp > 0)
          s.still[q] = (stretch(s.f[q]) + s.still[q] * -1) * s.visc, shear += times(s.f[q], s.still[q]);
        for (int a = 0; a < 8; a++) {
          V3 b = slope(c, p, a) * p.volume;
          V3 out = s.co[q] * b;
          s.grow[a] += out, g[a] += shear * b + out * s.press[q];
        }
      }
      s.side = {};
      if (Rest z = rest(c, s.all); z.some)
        for (int q = 0; q < 8; q++) {
          M3 f = shape(c, z.slope[q], x) * (m.mu * z.k[q]);
          for (int a = 0; a < 8; a++) {
            g[a] += f * z.slope[q][a];
            for (int b = 0; b < 8; b++)
              s.side[8 * a + b] += m.mu * z.k[q] * dot(z.slope[q][a], z.slope[q][b]);
          }
        }
      s.lift.clear();
      if (safe > 0)
        for (int q = 0; q < 8; q++)
          if (c.place[q].volume > 0)
            raise(s.f[q], m.mu, s.press[q], safe * c.place[q].volume, q, s.lift);
    });
    each(hang.size(), [&](int64_t k) { pull[k] = off(hang[k], x) * hang[k].k; });
  }
  V3 gradient(int i) const {
    V3 g;
    for (int k = cellFrom[i]; k < cellFrom[i + 1]; k++)
      g += force[cellAt[k] / 8][cellAt[k] % 8];
    for (int k = hangFrom[i]; k < hangFrom[i + 1]; k++)
      g += pull[hangAt[k] / 16] * hang[hangAt[k] / 16].w[hangAt[k] % 16];
    return g;
  }
  // add(j, block) for all that point i feels.
  template <class F> void row(int i, F add) const {
    for (int k = cellFrom[i]; k < cellFrom[i + 1]; k++) {
      int a = cellAt[k] % 8;
      auto &c = cell[cellAt[k] / 8];
      auto &s = state[cellAt[k] / 8];
      auto &m = stuff[c.stuff];
      M3 b[8];
      for (int j = 0; j < 8; j++)
        b[j] = outer(s.grow[a], s.grow[j]) * (m.lambda / s.all) + eye(s.side[8 * a + j]);
      for (int q = 0; q < 8; q++) {
        auto &p = c.place[q];
        if (!(p.volume > 0))
          continue;
        const M3 &f = s.f[q];
        V3 ga = slope(c, p, a), sa = s.still[q] * ga, fa = f * ga, out = s.co[q] * ga * s.steep[q];
        M3 ff = m.damp > 0 ? times(f, transposed(f)) : M3{};
        for (int j = 0; j < 8; j++) {
          V3 gj = slope(c, p, j), t = f * cross(ga, gj) * (-s.press[q] * p.volume);
          double side = m.mu * dot(ga, gj);
          if (m.damp > 0) {
            side += dot(sa, gj) * s.keep;
            b[j] += (ff * dot(ga, gj) + outer(f * gj, fa)) * (s.visc / 2 * p.volume);
          }
          b[j] += outer(out, s.co[q] * gj);
          b[j] += M3{{side * p.volume, -t.z, t.y, t.z, side * p.volume, -t.x, -t.y, t.x, side * p.volume}};
        }
      }
      for (auto &l : s.lift) {
        V3 u = l.e * slope(c, c.place[l.q], a) * l.k;
        for (int j = 0; j < 8; j++)
          b[j] += outer(u, l.e * slope(c, c.place[l.q], j));
      }
      for (int j = 0; j < 8; j++)
        add(c.corner[j], b[j]);
    }
    for (int k = hangFrom[i]; k < hangFrom[i + 1]; k++) {
      auto &q = hang[hangAt[k] / 16];
      for (int j = 0; j < 11; j++)
        add(q.v[j], eye(q.k * q.w[hangAt[k] % 16] * q.w[j]));
    }
  }
  // Which points these are, without what they feel.
  template <class F> void partners(int i, F add) const {
    for (int k = cellFrom[i]; k < cellFrom[i + 1]; k++)
      for (int j : cell[cellAt[k] / 8].corner)
        add(j);
    for (int k = hangFrom[i]; k < hangFrom[i + 1]; k++)
      for (int j : hang[hangAt[k] / 16].v)
        add(j);
  }

private:
  using Cell = Scene::Cell;
  using Place = Scene::Place;
  using Hang = Scene::Hang;
  struct Law { double mu, lambda, damp, density; };
  std::vector<Law> stuff;
  std::vector<Cell> cell;
  std::vector<Hang> hang;
  std::vector<double> young;
  std::vector<int> cellFrom, cellAt, hangFrom, hangAt;
  struct Lift { int q; double k; M3 e; };
  struct State {
    M3 f[8], co[8], still[8]; // change of shape, its cofactors, and the viscous stress
    double press[8], steep[8], all, visc, keep;
    std::array<V3, 8> grow; // of the volume with each corner's move
    std::array<double, 64> side; // of the empty part
    std::vector<Lift> lift;
  };
  std::vector<State> state;
  std::vector<std::array<V3, 8>> force;
  std::vector<V3> pull;

  // -log j and how it goes on: the slope and the curvature.
  static std::array<double, 3> flat(double j) {
    const double low = .01, d = std::min(0., j - low), l = std::max(j, low);
    return {-log(l) - d / low + d * d / (2 * low * low), -1 / l + d / (low * low), 1 / (l * l)};
  }
  static double weight(const Place &p, int k) {
    return (k & 1 ? p.at[0] : 1 - p.at[0]) * (k & 2 ? p.at[1] : 1 - p.at[1]) * (k & 4 ? p.at[2] : 1 - p.at[2]);
  }
  static V3 slope(const Cell &c, const Place &p, int k) {
    double x = k & 1 ? p.at[0] : 1 - p.at[0], y = k & 2 ? p.at[1] : 1 - p.at[1], z = k & 4 ? p.at[2] : 1 - p.at[2], s = 1 / c.size;
    return {(k & 1 ? s : -s) * y * z, (k & 2 ? s : -s) * x * z, (k & 4 ? s : -s) * x * y};
  }
  static M3 shape(const Cell &c, const Place &p, const std::vector<V3> &x) {
    M3 f;
    if (p.volume > 0)
      for (int k = 0; k < 8; k++)
        f += outer(x[c.corner[k]] - x[c.corner[0]], slope(c, p, k));
    return f;
  }
  // The empty part: how the shape at the middle of each eighth differs from the mean of the filled part.
  struct Rest { bool some = false; double k[8]; std::array<V3, 8> slope[8]; };
  static Rest rest(const Cell &c, double all) {
    Rest r;
    const double full = c.size * c.size * c.size / 8;
    if (all > 8 * full * (1 - 1e-6))
      return r;
    r.some = true;
    V3 mean[8];
    for (int a = 0; a < 8; a++)
      for (auto &p : c.place)
        mean[a] += slope(c, p, a) * (p.volume / all);
    for (int q = 0; q < 8; q++) {
      r.k[q] = .01 * std::max(0., full - c.place[q].volume);
      Place p{0, {q & 1 ? .75 : .25, q & 2 ? .75 : .25, q & 4 ? .75 : .25}};
      for (int a = 0; a < 8; a++)
        r.slope[q][a] = slope(c, p, a) - mean[a];
    }
    return r;
  }
  static M3 shape(const Cell &c, const std::array<V3, 8> &slope, const std::vector<V3> &x) {
    M3 f;
    for (int k = 0; k < 8; k++)
      f += outer(x[c.corner[k]] - x[c.corner[0]], slope[k]);
    return f;
  }
  static V3 off(const Hang &q, const std::vector<V3> &x) {
    V3 u;
    for (int j = 0; j < 11; j++)
      u += (x[q.v[j]] - x[q.v[3]]) * q.w[j];
    return u;
  }
  static M3 times(const M3 &a, const M3 &b) {
    M3 c;
    for (int i = 0; i < 3; i++)
      for (int j = 0; j < 3; j++)
        for (int k = 0; k < 3; k++)
          c.m[3 * i + j] += a.m[3 * i + k] * b.m[3 * k + j];
    return c;
  }
  static double square(const M3 &a) {
    double s = 0;
    for (double q : a.m)
      s += q * q;
    return s;
  }
  static M3 stretch(const M3 &f) { return (times(transposed(f), f) + eye(-1)) * .5; }
  static M3 cofactor(const M3 &f) {
    auto &m = f.m;
    return {{m[4] * m[8] - m[5] * m[7], m[5] * m[6] - m[3] * m[8], m[3] * m[7] - m[4] * m[6],
             m[2] * m[7] - m[1] * m[8], m[0] * m[8] - m[2] * m[6], m[1] * m[6] - m[0] * m[7],
             m[1] * m[5] - m[2] * m[4], m[2] * m[3] - m[0] * m[5], m[0] * m[4] - m[1] * m[3]}};
  }
  static double det(const M3 &f) {
    M3 c = cofactor(f);
    return f.m[0] * c.m[0] + f.m[1] * c.m[1] + f.m[2] * c.m[2];
  }
  // Eigenvalues and vectors (columns) of a symmetric matrix, by turning (Jacobi 1846).
  static void eigen(M3 a, V3 &w, M3 &v) {
    v = eye(1);
    for (int sweep = 0; sweep < 12; sweep++)
      for (int p = 0; p < 2; p++)
        for (int q = p + 1; q < 3; q++) {
          double b = a.m[3 * p + q];
          if (std::abs(b) <= 1e-15 * (std::abs(a.m[4 * p]) + std::abs(a.m[4 * q])))
            continue;
          double t = (a.m[4 * q] - a.m[4 * p]) / (2 * b);
          t = (t < 0 ? -1 : 1) / (std::abs(t) + sqrt(1 + t * t));
          double c = 1 / sqrt(1 + t * t), s = t * c;
          M3 r = eye(1);
          r.m[4 * p] = r.m[4 * q] = c, r.m[3 * p + q] = s, r.m[3 * q + p] = -s;
          a = times(transposed(r), times(a, r)), v = times(v, r);
        }
    w = {a.m[0], a.m[4], a.m[8]};
  }
  // What it takes that mu |F|^2/2 + press J doesn't curve down at f. The curvature of J has these directions: three
  // that shear and three that turn, seen along the main axes of f, and three that stretch those.
  static void raise(const M3 &f, double mu, double press, double k, int q, std::vector<Lift> &out) {
    V3 s;
    M3 v;
    eigen(times(transposed(f), f), s, v);
    auto column = [](const M3 &a, int i) { return V3{a.m[i], a.m[3 + i], a.m[6 + i]}; };
    int o[3] = {0, 1, 2};
    std::sort(o, o + 3, [&](int a, int b) { return s[a] > s[b] || s[a] == s[b] && a < b; });
    V3 b[3] = {column(v, o[0]), column(v, o[1]), {}}, u[3];
    b[2] = cross(b[0], b[1]);
    double w[3] = {sqrt(std::max(0., s[o[0]])), sqrt(std::max(0., s[o[1]])), 0};
    u[0] = w[0] > 0 ? unit(f * b[0]) : V3{1, 0, 0};
    u[1] = f * b[1], u[1] -= u[0] * dot(u[1], u[0]);
    if (norm(u[1]) <= 1e-9 * w[0] || !(w[0] > 0))
      u[1] = cross(u[0], std::abs(u[0].x) < .7 ? V3{1, 0, 0} : V3{0, 1, 0});
    u[1] = unit(u[1]), u[2] = cross(u[0], u[1]), w[2] = dot(u[2], f * b[2]);
    auto add = [&](double value, const M3 &e) {
      if (value < 0)
        out.push_back({q, -value * k, e});
    };
    for (int i = 0; i < 3; i++) {
      int a = (i + 1) % 3, c = (i + 2) % 3;
      add(mu - press * w[i], (outer(u[a], b[c]) + outer(u[c], b[a])) * sqrt(.5));
      add(mu + press * w[i], (outer(u[a], b[c]) + outer(u[c], b[a]) * -1) * sqrt(.5));
    }
    V3 l;
    M3 e;
    eigen({{0, press * w[2], press * w[1], press * w[2], 0, press * w[0], press * w[1], press * w[0], 0}}, l, e);
    for (int i = 0; i < 3; i++)
      add(mu + l[i], outer(u[0], b[0]) * e.m[i] + outer(u[1], b[1]) * e.m[3 + i] + outer(u[2], b[2]) * e.m[6 + i]);
  }
};
} // namespace cloth
