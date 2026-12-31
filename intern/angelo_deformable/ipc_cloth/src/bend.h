// SPDX-License-Identifier: MIT OR Apache-2.0
// Quadratic bending energy on triangles without extra unknowns.
//
// Slope field as in the discrete Kirchhoff triangle (Batoz, Bathe, Ho 1980):
// quadratic over each triangle from the slopes at corners and edge middles, the
// slope along an edge taken from the cubic through its ends. The corner slopes
// are recovered from the neighbouring points by a quadratic fit instead of
// being unknowns. Applied to positions as vectors, as in quadratic isometric
// bending (Bergou et al. 2006), the energy is x'Kx/2 with a constant K.
//
// Warp and weft bend differently, twist costs 2 sqrt(B1 B2) (Huber 1923). A
// narrow strip cut at an angle a then has the stiffness Peirce (1930) gives for
// cloth, 1 / sqrt(B) = cos^2 a / sqrt(B1) + sin^2 a / sqrt(B2).
#pragma once
#include "cloth.h"
#include <map>

namespace cloth {
struct Csr {
  std::vector<int> start, col;
  std::vector<double> val;
};

struct Rigid { // of one triangle
  double warp = 0, weft = 0; // N m
  V3 grain;          // along the warp
  bool flat = false;         // rest shape, else as drawn
  double size = 1;           // of the rest shape against the points
  double damping = 0;        // s, viscosity over stiffness
};

struct Bend {
  Csr k;
  std::vector<double> slow; // of each entry the sum of the triangles' stiffness times their damping. None: nothing is damped
  // Curved rest shape: nine curvature rows a triangle and their rest vectors
  // in the triangle's own frame.
  struct Curved {
    int tri;
    std::vector<int> id;
    std::vector<double> row; // 9 x id.size(), already times sqrt(weight)
    V3 rest[9];
  };
  std::vector<Curved> curved;
  std::vector<int> from; // the first entry of each curved triangle among those of all, and their count
  Csr gather;            // point -> its entries among those
};

inline void frame(const V3 *p, V3 &e1, V3 &e2, V3 &n) {
  e1 = unit(p[1] - p[0]);
  n = unit(cross(p[1] - p[0], p[2] - p[0]));
  e2 = cross(n, e1);
}

struct Slopes { // gradient at a point as a sum over neighbours, in fan axes
  std::vector<int> id;
  std::vector<V2> g;
  std::map<int, double> angle; // fan angle of each one-ring neighbour
};

inline std::vector<Slopes> recover(int n, const std::vector<V3> &x,
                                   const std::vector<Tri> &tri) {
  std::map<std::pair<int, int>, int> across; // directed edge -> far corner
  std::vector<std::vector<std::pair<int, int>>> star(n);
  for (auto t : tri)
    for (int k = 0; k < 3; k++) {
      int a = t[k], b = t[(k + 1) % 3], c = t[(k + 2) % 3];
      across[{a, b}] = c;
      star[a].push_back({b, c});
    }
  std::vector<Slopes> out(n);
  for (int v = 0; v < n; v++) {
    if (star[v].empty())
      continue;
    // Order the fan. An open one starts at its first border.
    std::map<int, int> next;
    std::map<int, char> has;
    for (auto [b, c] : star[v])
      next[b] = c, has[c] = 1;
    int first = star[v][0].first;
    bool closed = true;
    for (auto [b, c] : star[v])
      if (!has.count(b)) {
        first = b;
        closed = false;
        break;
      }
    std::vector<int> ring{first};
    std::vector<double> phi{0};
    for (int b = first; next.count(b);) {
      int c = next[b];
      V3 p = x[b] - x[v], q = x[c] - x[v];
      double a = std::atan2(norm(cross(p, q)), dot(p, q));
      phi.push_back(phi.back() + a);
      next.erase(b);
      ring.push_back(c);
      b = c;
      if (c == first)
        break;
    }
    if (closed && ring.back() == first && ring.size() > 2) {
      double s = 2 * pi / phi.back();
      for (auto &a : phi)
        a *= s;
    } else
      closed = false;
    std::vector<int> id;
    std::vector<V2> p;
    int count = int(ring.size()) - (closed ? 1 : 0);
    for (int i = 0; i < count; i++) {
      double l = norm(x[ring[i]] - x[v]);
      id.push_back(ring[i]);
      p.push_back({l * std::cos(phi[i]), l * std::sin(phi[i])});
      out[v].angle[ring[i]] = phi[i];
    }
    // Unfold further triangles until a quadratic is well determined, which one
    // ring does inside a regular mesh and two or three do at a border.
    struct Edge {
      int b, c;
      V2 pb, pc;
    };
    std::vector<Edge> front;
    std::map<int, char> placed{{v, 1}};
    for (int i : id)
      placed[i] = 1;
    for (size_t i = 0; i + 1 < ring.size(); i++)
      front.push_back({ring[i], ring[i + 1], p[i], p[(i + 1) % count]});
    double scale = 0;
    for (auto q : p)
      scale += std::sqrt(dot(q, q)) / p.size();
    std::vector<std::array<double, 5>> row;
    std::vector<double> w;
    double A[5][5]{}, L[5][5];
    auto factor = [&] {
      double worst = 1;
      for (int i = 0; i < 5; i++)
        for (int j = 0; j <= i; j++) {
          double s = A[i][j] * (i == j && i > 1 ? 1 + 1e-9 : 1);
          for (int k = 0; k < j; k++)
            s -= L[i][k] * L[j][k];
          if (i == j)
            worst = std::min(worst, s / A[i][i]);
          L[i][j] = i == j ? std::sqrt(std::max(s, 1e-12 * A[i][i])) : s / L[j][j];
        }
      return worst;
    };
    auto fit = [&] {
      for (size_t j = row.size(); j < id.size(); j++) {
        V2 q = p[j] * (1 / scale);
        row.push_back({q.x, q.y, q.x * q.x / 2, q.x * q.y, q.y * q.y / 2});
        w.push_back(1 / dot(q, q));
        for (int a = 0; a < 5; a++)
          for (int b = 0; b < 5; b++)
            A[a][b] += w[j] * row[j][a] * row[j][b];
      }
      return factor();
    };
    double sure = fit();
    for (int level = 0; sure < .05 && level < 4 && !front.empty(); level++, sure = fit()) {
      std::vector<Edge> further;
      for (auto &f : front) {
        auto far = across.find({f.c, f.b});
        if (far == across.end())
          continue;
        int o = far->second;
        V2 e = f.pc - f.pb;
        double l = std::sqrt(dot(e, e));
        V3 u = unit(x[f.c] - x[f.b]), d = x[o] - x[f.b];
        double along = dot(d, u), off = norm(d - u * along);
        // The fan turns counterclockwise, so outside is right of b->c.
        V2 q = f.pb + e * (along / l) + V2{e.y / l, -e.x / l} * off;
        if (!placed.emplace(o, 1).second)
          continue;
        if (dot(q, q) > 1e-6 * scale * scale) // else its own other half, round the end of a cut
          id.push_back(o), p.push_back(q);
        further.push_back({f.b, o, f.pb, q});
        further.push_back({o, f.c, q, f.pc});
      }
      front.swap(further);
    }
    // On a shred or a strip the points say nothing about the curvature in some direction. There it is none: a stiff
    // hold on it, along the axes of what is left of the fit when the slope is taken out.
    if (sure < 1e-3) {
      double C[3][3], all = 0, det = A[0][0] * A[1][1] - A[0][1] * A[0][1];
      for (int i = 0; i < 3; i++) {
        all += A[i + 2][i + 2];
        for (int j = 0; j < 3; j++) {
          double a = A[i + 2][0], b = A[i + 2][1], c = A[j + 2][0], d = A[j + 2][1];
          C[i][j] = A[i + 2][j + 2] - (a * (A[1][1] * c - A[0][1] * d) + b * (A[0][0] * d - A[0][1] * c)) / det;
        }
      }
      double V[3][3] = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}};
      for (int turn = 0; turn < 30; turn++) { // Jacobi
        int i = turn % 3 == 2, j = turn % 3 ? 2 : 1;
        double z = std::atan2(2 * C[i][j], C[i][i] - C[j][j]) / 2, co = std::cos(z), si = std::sin(z);
        for (int k = 0; k < 3; k++) {
          double a = C[k][i], b = C[k][j], c = V[k][i], d = V[k][j];
          C[k][i] = co * a + si * b, C[k][j] = co * b - si * a, V[k][i] = co * c + si * d, V[k][j] = co * d - si * c;
        }
        for (int k = 0; k < 3; k++) {
          double a = C[i][k], b = C[j][k];
          C[i][k] = co * a + si * b, C[j][k] = co * b - si * a;
        }
      }
      for (int k = 0; k < 3; k++)
        if (C[k][k] < .01 * all)
          for (int i = 0; i < 3; i++)
            for (int j = 0; j < 3; j++)
              A[i + 2][j + 2] += 1e6 * all * V[i][k] * V[j][k];
      factor();
    }
    int m = id.size();
    V2 self;
    for (int j = 0; j < m; j++) {
      double y[5];
      for (int i = 0; i < 5; i++) {
        y[i] = w[j] * row[j][i];
        for (int k = 0; k < i; k++)
          y[i] -= L[i][k] * y[k];
        y[i] /= L[i][i];
      }
      for (int i = 4; i >= 0; i--) {
        for (int k = i + 1; k < 5; k++)
          y[i] -= L[k][i] * y[k];
        y[i] /= L[i][i];
      }
      V2 g{y[0] / scale, y[1] / scale};
      out[v].id.push_back(id[j]);
      out[v].g.push_back(g);
      self = self - g;
    }
    out[v].id.push_back(v);
    out[v].g.push_back(self);
  }
  return out;
}

inline Bend bending(int n, const std::vector<V3> &x,
                    const std::vector<Tri> &tri, const std::vector<Rigid> &d) {
  auto slope = recover(n, x, tri);
  Bend out;
  std::vector<std::map<int, std::array<double, 2>>> rows(n);
  for (size_t t = 0; t < tri.size(); t++) {
    V3 p3[3] = {x[tri[t][0]], x[tri[t][1]], x[tri[t][2]]}, e1, e2, nn;
    frame(p3, e1, e2, nn);
    V2 P[3];
    for (int k = 0; k < 3; k++)
      P[k] = {dot(p3[k] - p3[0], e1), dot(p3[k] - p3[0], e2)};
    double area = cross(P[1] - P[0], P[2] - P[0]) / 2;
    if (!(area > 0))
      continue;
    std::map<int, int> slot;
    std::vector<int> id;
    for (int v : tri[t])
      for (int j : slope[v].id)
        if (slot.emplace(j, int(id.size())).second)
          id.push_back(j);
    int m = id.size();
    // Six slope nodes: corners, then middle of the edge opposite corner k.
    std::vector<V2> S[6];
    for (auto &s : S)
      s.assign(m, {});
    for (int k = 0; k < 3; k++) {
      int v = tri[t][k];
      double sx = 0, sy = 0;
      for (int j = 1; j < 3; j++) {
        V2 e = P[(k + j) % 3] - P[k];
        double a = std::atan2(e.y, e.x) - slope[v].angle[tri[t][(k + j) % 3]];
        sx += std::cos(a), sy += std::sin(a);
      }
      double l = std::hypot(sx, sy), c = sx / l, s = sy / l;
      for (size_t j = 0; j < slope[v].id.size(); j++) {
        V2 g = slope[v].g[j];
        S[k][slot[slope[v].id[j]]] = {c * g.x - s * g.y, s * g.x + c * g.y};
      }
    }
    for (int k = 0; k < 3; k++) {
      int a = (k + 1) % 3, b = (k + 2) % 3;
      V2 e = P[b] - P[a];
      double l = std::sqrt(dot(e, e));
      V2 u = e * (1 / l), w{-u.y, u.x};
      for (int j = 0; j < m; j++) {
        double along = -.25 * (dot(S[a][j], u) + dot(S[b][j], u));
        if (id[j] == tri[t][b])
          along += 1.5 / l;
        if (id[j] == tri[t][a])
          along -= 1.5 / l;
        S[3 + k][j] =
            u * along + w * (.5 * (dot(S[a][j], w) + dot(S[b][j], w)));
      }
    }
    V2 dl[3];
    for (int k = 0; k < 3; k++) {
      V2 e = P[(k + 2) % 3] - P[(k + 1) % 3];
      dl[k] = {-e.y / (2 * area), e.x / (2 * area)};
    }
    std::vector<double> row(9 * m);
    double wt = std::sqrt(area / 3) / d[t].size, most = std::max(d[t].warp, d[t].weft);
    double c1 = dot(d[t].grain, e1), s1 = dot(d[t].grain, e2);
    double r1 = std::sqrt(d[t].warp), r2 = std::sqrt(d[t].weft), r12 = std::sqrt(r1 * r2);
    for (int q = 0; q < 3; q++) { // middle of the edge opposite corner q
      double l[3] = {.5, .5, .5};
      l[q] = 0;
      V2 dn[6];
      for (int k = 0; k < 3; k++) {
        int a = (k + 1) % 3, b = (k + 2) % 3;
        dn[k] = dl[k] * (4 * l[k] - 1);
        dn[3 + k] = (dl[a] * l[b] + dl[b] * l[a]) * 4;
      }
      for (int j = 0; j < m; j++) {
        double uu = 0, vv = 0, uv = 0;
        for (int k = 0; k < 6; k++) {
          uu += dn[k].x * S[k][j].x;
          vv += dn[k].y * S[k][j].y;
          uv += dn[k].x * S[k][j].y + dn[k].y * S[k][j].x;
        }
        // Turned to the threads. uv is twice the twist.
        double warp = c1 * c1 * uu + s1 * s1 * vv + c1 * s1 * uv;
        double weft = s1 * s1 * uu + c1 * c1 * vv - c1 * s1 * uv;
        double twist = 2 * c1 * s1 * (vv - uu) + (c1 * c1 - s1 * s1) * uv;
        row[(3 * q) * m + j] = wt * r1 * warp;
        row[(3 * q + 1) * m + j] = wt * r2 * weft;
        row[(3 * q + 2) * m + j] = wt * r12 * twist * std::sqrt(.5);
      }
    }
    for (int i = 0; i < m; i++)
      for (int j = 0; j < m; j++) {
        double s = 0;
        for (int r = 0; r < 9; r++)
          s += row[r * m + i] * row[r * m + j];
        auto &r = rows[id[i]][id[j]];
        r[0] += s, r[1] += s * d[t].damping;
      }
    Bend::Curved c;
    double size = 0;
    for (int r = 0; r < 9; r++) {
      V3 k;
      for (int j = 0; j < m; j++)
        k += (x[id[j]] - p3[0]) * (row[r * m + j] * d[t].size); // drawn smaller it is the same shape, as much smaller
      c.rest[r] = {dot(k, e1), dot(k, e2), dot(k, nn)};
      size += dot(k, k);
    }
    // Fold angles below 1e-4 over the triangle count as flat.
    if (!d[t].flat && size > 1e-8 * most) {
      c.tri = t;
      c.id = id;
      c.row = row;
      out.curved.push_back(c);
    }
  }
  out.k.start.push_back(0);
  for (auto &r : rows) {
    for (auto [j, v] : r)
      out.k.col.push_back(j), out.k.val.push_back(v[0]), out.slow.push_back(v[1]);
    out.k.start.push_back(out.k.col.size());
  }
  if (std::none_of(d.begin(), d.end(), [](auto &k) { return k.damping > 0; }))
    out.slow = {};
  std::vector<std::vector<int>> at(n);
  int count = 0;
  for (auto &c : out.curved) {
    out.from.push_back(count);
    for (int i : c.id)
      at[i].push_back(count++);
  }
  out.from.push_back(count);
  out.gather.start.push_back(0);
  for (auto &a : at) {
    out.gather.col.insert(out.gather.col.end(), a.begin(), a.end());
    out.gather.start.push_back(out.gather.col.size());
  }
  return out;
}
} // namespace cloth
