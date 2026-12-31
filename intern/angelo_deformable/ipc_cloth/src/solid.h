// SPDX-License-Identifier: MIT OR Apache-2.0
// A skin filled with equal cubes, closed where it is open. A cube counts with the part of it that is
// inside (finite cell method: Parvizian, Duester and Rank 2007), and where the inside doesn't
// hang together in it, it is there once for each piece (virtual nodes: Molino, Bao and
// Fedkiw 2004). Points of the skin hang on the cubes by springs.
#pragma once
#include "cloth.h"
#include "lids.h"
#include <climits>
#include <map>
#include <memory>
#include <numeric>
#include <stdexcept>
#include <utility>

namespace cloth {
class Fill {
public:
  // What is inside of `skin`, whose cubes get sides of about `size`. Parts may overlap.
  // Turned the wrong way round it is the same.
  Fill(const std::vector<V3> &rest, const std::vector<Tri> &skin, double size) : h(size) {
    V3 lo{1e300, 1e300, 1e300}, hi = lo * -1;
    for (auto &t : skin)
      for (int k : t)
        for (int a = 0; a < 3; a++)
          lo[a] = std::min(lo[a], rest[k][a]), hi[a] = std::max(hi[a], rest[k][a]);
    for (int a = 0; a < 3; a++) {
      n[a] = std::max(1., std::ceil((hi[a] - lo[a]) / h - 1e-6));
      from[a] = (lo[a] + hi[a]) / 2 - n[a] * h / 2;
    }
    if (double(n[0]) * n[1] * n[2] > 1e8)
      throw std::runtime_error("the cubes in a solid are too small for its size");
    for (int a = 0; a < 3; a++)
      scan(rest, skin, a);
    boxes();
    pieces();
    corners();
  }

  std::vector<V3> node;
  std::vector<std::array<int, 8>> cell; // corners, x fastest
  using Place = Scene::Place;
  std::vector<std::array<Place, 8>> place;
  double volume = 0;
  int broken = 0; // lines that find the skin open
  int loose = 0;  // pieces of more than a cube that hang on nothing, though the skin around them is one: what joins them is too thin for these cubes

  // The corners of the cube that holds the matter next to p, a point of the skin whose outside is along `out`.
  std::array<double, 8> hang(V3 p, V3 out, std::array<int, 8> &to) const {
    V3 q = (p - from) * (4 / h), in = q - out * .5;
    int b[3], best = -1;
    double least = 1e300;
    for (int a = 0; a < 3; a++)
      b[a] = int(std::floor(in[a]));
    for (int far = 1; far <= 8 && best < 0; far *= 2)
      for (int z = b[2] - far; z <= b[2] + far; z++)
        for (int y = b[1] - far; y <= b[1] + far; y++)
          for (int x = b[0] - far; x <= b[0] + far; x++) {
            int c = owner(x, y, z);
            V3 d = V3{x + .5, y + .5, z + .5} - in;
            if (double l = dot(d, d); c >= 0 && l < least)
              least = l, best = c;
          }
    if (best < 0)
      throw std::runtime_error("a point of a solid's skin has nothing inside next to it");
    to = cell[best];
    V3 u = (p - node[to[0]]) * (1 / h);
    return shape(&u.x);
  }
  static std::array<double, 8> shape(const double *u) {
    std::array<double, 8> w;
    for (int k = 0; k < 8; k++)
      w[k] = (k & 1 ? u[0] : 1 - u[0]) * (k & 2 ? u[1] : 1 - u[1]) * (k & 4 ? u[2] : 1 - u[2]);
    return w;
  }

private:
  double h;
  int n[3];
  V3 from;
  struct Cross { double at; int turn; };
  std::vector<std::vector<Cross>> line[3]; // through the middle of the boxes along each axis, four by four to a cube
  std::vector<int> index;                  // of each cube of the grid, among those with anything in them
  std::vector<std::array<int, 3>> where;
  struct Box { float part = 0, along[3] = {}, off[3] = {}; char in = 0, seen = 0, cut = 0, on = 0; int piece = -1; };
  std::vector<std::array<Box, 64>> box; // cut: bit a, the skin is between this one's middle and the next one's along a. on: bit a, matter goes on there from this one into the next

  int grid(int x, int y, int z) const { return x < 0 || y < 0 || z < 0 || x >= n[0] || y >= n[1] || z >= n[2] ? -1 : (z * n[1] + y) * n[0] + x; }
  const Box *look(int x, int y, int z) const {
    int g = grid(x >> 2, y >> 2, z >> 2);
    return g < 0 || index[g] < 0 ? nullptr : &box[index[g]][(z & 3) * 16 + (y & 3) * 4 + (x & 3)];
  }
  Box *look(int x, int y, int z) { return const_cast<Box *>(std::as_const(*this).look(x, y, z)); }
  int owner(int x, int y, int z) const {
    auto b = look(x, y, z);
    return b ? b->piece : -1;
  }

  void scan(const std::vector<V3> &rest, const std::vector<Tri> &skin, int a) {
    int u = (a + 1) % 3, v = (a + 2) % 3, nu = 4 * n[u], nv = 4 * n[v];
    line[a].assign(size_t(nu) * nv, {});
    double s = 4 / h;
    for (auto &t : skin) {
      double p[3][3];
      for (int k = 0; k < 3; k++)
        // A hair off the middle, so that no line runs along an edge.
        p[k][0] = (rest[t[k]][u] - from[u]) * s - .5 + 1.37e-7, p[k][1] = (rest[t[k]][v] - from[v]) * s - .5 + 2.71e-7, p[k][2] = (rest[t[k]][a] - from[a]) * s;
      double all = (p[1][0] - p[0][0]) * (p[2][1] - p[0][1]) - (p[1][1] - p[0][1]) * (p[2][0] - p[0][0]);
      if (all == 0)
        continue;
      auto [u0, u1] = std::minmax({p[0][0], p[1][0], p[2][0]});
      auto [v0, v1] = std::minmax({p[0][1], p[1][1], p[2][1]});
      for (int j = std::max(0., std::ceil(v0)); j <= std::min(nv - 1., v1); j++)
        for (int i = std::max(0., std::ceil(u0)); i <= std::min(nu - 1., u1); i++) {
          double w[3];
          bool in = true;
          for (int k = 0; k < 3; k++) {
            int b = (k + 1) % 3, c = (k + 2) % 3;
            bool turn = t[b] > t[c]; // the same number for both triangles at an edge
            if (turn)
              std::swap(b, c);
            w[k] = (p[b][0] - i) * (p[c][1] - j) - (p[b][1] - j) * (p[c][0] - i);
            if (turn)
              w[k] = -w[k];
            in &= all > 0 ? w[k] > 0 : w[k] < 0;
          }
          if (in)
            line[a][size_t(j) * nu + i].push_back({(w[0] * p[0][2] + w[1] * p[1][2] + w[2] * p[2][2]) / (w[0] + w[1] + w[2]), all > 0 ? -1 : 1});
        }
    }
    for (auto &l : line[a]) {
      std::sort(l.begin(), l.end(), [](Cross p, Cross q) { return p.at < q.at; });
      int wind = 0;
      for (auto &c : l)
        wind += c.turn;
      if (wind)
        broken++, l.assign(1, {-1, 0});
    }
  }

  // f(a, box along a, i, j, from, to) for the pieces of every line that are inside, in boxes.
  template <class F> void inside(F f) const {
    for (int a = 0; a < 3; a++) {
      int u = (a + 1) % 3, v = (a + 2) % 3, nu = 4 * n[u];
      for (size_t k = 0; k < line[a].size(); k++) {
        int wind = 0;
        auto &l = line[a][k];
        for (size_t e = 0; e + 1 < l.size(); e++) {
          wind += l[e].turn;
          if (wind && l[e + 1].at > l[e].at)
            for (int b = std::max(0., std::floor(l[e].at)); b < std::min(4. * n[a], l[e + 1].at); b++) {
              int q[3];
              q[a] = b, q[u] = k % nu, q[v] = k / nu;
              f(a, q, std::max(double(b), l[e].at) - b, std::min(b + 1., l[e + 1].at) - b);
            }
        }
      }
    }
  }

  void boxes() {
    index.assign(size_t(n[0]) * n[1] * n[2], -1);
    inside([&](int, int *q, double, double) {
      if (int &k = index[grid(q[0] >> 2, q[1] >> 2, q[2] >> 2)]; k < 0)
        k = where.size(), where.push_back({q[0] >> 2, q[1] >> 2, q[2] >> 2});
    });
    box.assign(where.size(), {});
    inside([&](int a, int *q, double s, double e) {
      auto &b = *look(q[0], q[1], q[2]);
      b.along[a] += e - s, b.off[a] += (e - s) * ((e + s) / 2 - .5), b.in += s < .5 && e >= .5, b.on |= (e >= 1) << a;
    });
    for (int a = 0; a < 3; a++) {
      int u = (a + 1) % 3, v = (a + 2) % 3, nu = 4 * n[u], nv = 4 * n[v];
      for (int j = 0; j < nv; j++)
        for (int i = 0; i < nu; i++) {
          auto &l = line[a][size_t(j) * nu + i];
          int q[3];
          q[u] = i, q[v] = j;
          bool good = !(l.size() == 1 && l[0].turn == 0);
          for (int k = 0; good && k < 4 * n[a]; k++) {
            q[a] = k;
            if (auto b = look(q[0], q[1], q[2]))
              b->seen++;
          }
          int wind = 0;
          for (auto &c : l)
            if (int k = int(std::floor(c.at - .5)), before = std::exchange(wind, wind + c.turn); good && (!before || !wind) && k >= 0 && k < 4 * n[a]) {
              q[a] = k;
              if (auto b = look(q[0], q[1], q[2]))
                b->cut |= 1 << a;
            }
        }
    }
    for (auto &c : box)
      for (auto &b : c)
        if (b.seen) {
          b.in = 2 * b.in > b.seen;
          // A line that meets the skin in here knows better how much is inside than one that passes by.
          int met = 0;
          for (float q : b.along)
            if (q > 0 && q < 1)
              b.part += q, met++;
          b.part = met ? b.part / met : b.in;
          for (int a = 0; a < 3; a++)
            b.off[a] = b.along[a] > 0 ? b.off[a] / b.along[a] * b.part : 0;
        }
  }

  // Boxes hang together if nothing of the skin is between their middles.
  void pieces() {
    for (size_t c = 0; c < box.size(); c++) {
      auto &b = box[c];
      int first = cell.size();
      auto grow = [&](auto from, auto joined) {
        for (int k = 0; k < 64; k++) {
          if (!from(b[k]) || b[k].piece >= 0)
            continue;
          int id = cell.size();
          cell.push_back({}), home.push_back(c);
          std::vector<int> todo{k};
          b[k].piece = id;
          while (!todo.empty()) {
            int i = todo.back(), at[3] = {i & 3, i >> 2 & 3, i >> 4};
            todo.pop_back();
            for (int a = 0; a < 3; a++)
              for (int d : {-1, 1}) {
                if (at[a] + d < 0 || at[a] + d > 3)
                  continue;
                int j = i + d * (1 << 2 * a);
                if (from(b[j]) && b[j].piece < 0 && joined(b[d > 0 ? i : j], a))
                  b[j].piece = id, todo.push_back(j);
              }
          }
        }
      };
      grow([](const Box &q) { return q.in != 0; }, [](const Box &q, int a) { return !(q.cut >> a & 1); });
      if (int(cell.size()) == first) // a corner that reaches in
        grow([](const Box &q) { return q.part > 0; }, [](const Box &, int) { return true; });
      // What is left of the boxes at the skin goes to the nearest.
      for (int k = 0; k < 64; k++)
        if (b[k].piece < 0 && b[k].part > 0) {
          int least = 100, to = -1;
          for (int j = 0; j < 64; j++)
            if (b[j].in) {
              int l = 0;
              for (int a = 0; a < 3; a++)
                l += std::pow((k >> 2 * a & 3) - (j >> 2 * a & 3), 2);
              if (l < least)
                least = l, to = b[j].piece;
            }
          if (to >= 0)
            b[k].piece = to;
        }
    }
    double side = h / 4;
    place.assign(cell.size(), {});
    for (size_t c = 0; c < box.size(); c++)
      for (int k = 0; k < 64; k++)
        if (auto &b = box[c][k]; b.piece >= 0) {
          int at[3] = {k & 3, k >> 2 & 3, k >> 4};
          auto &p = place[b.piece][(at[0] >> 1) + (at[1] >> 1) * 2 + (at[2] >> 1) * 4];
          p.volume += b.part;
          for (int a = 0; a < 3; a++)
            p.at[a] += (b.part * (at[a] + .5) + b.off[a]) / 4;
        }
    for (auto &c : place)
      for (auto &p : c)
        if (p.volume > 0) {
          for (double &q : p.at)
            q = std::clamp(q / p.volume, 0., 1.);
          p.volume *= side * side * side, volume += p.volume;
        }
  }
  std::vector<int> home; // which cube of the grid each is

  // Two cubes side by side share the corners between them if what is in them touches there.
  void corners() {
    std::vector<int> root(8 * cell.size());
    std::iota(root.begin(), root.end(), 0);
    auto find = [&](int i) {
      while (root[i] != i)
        i = root[i] = root[root[i]];
      return i;
    };
    std::vector<std::array<int, 3>> beside; // two pieces that touch, and along which axis
    for (size_t c = 0; c < box.size(); c++)
      for (int a = 0; a < 3; a++) {
        auto w = where[c];
        w[a]++;
        int g = grid(w[0], w[1], w[2]);
        if (g < 0 || index[g] < 0)
          continue;
        auto &next = box[index[g]];
        for (int k = 0; k < 64; k++) {
          if ((k >> 2 * a & 3) != 3)
            continue;
          auto &p = box[c][k], &q = next[k - (3 << 2 * a)];
          // The line through both knows. If it finds nothing in either, what is beside it may go on.
          if (p.piece < 0 || q.piece < 0 || !(p.on >> a & 1) && (p.along[a] > 0 || q.along[a] > 0))
            continue;
          if (std::array<int, 3> two{p.piece, q.piece, a}; beside.empty() || beside.back() != two)
            beside.push_back(two);
          for (int j = 0; j < 8; j++)
            if (j >> a & 1) {
              int x = find(8 * p.piece + j), y = find(8 * q.piece + (j ^ 1 << a));
              root[std::max(x, y)] = std::min(x, y);
            }
        }
      }
    give(beside);
    std::vector<int> id(root.size(), -1);
    for (size_t i = 0; i < root.size(); i++) {
      if (gone[i / 8])
        continue;
      int &k = id[find(i)];
      if (k < 0) {
        auto &w = where[home[i / 8]];
        k = node.size(), node.push_back(from + V3{double(w[0] + (i & 1)), double(w[1] + (i >> 1 & 1)), double(w[2] + (i >> 2 & 1))} * h);
      }
      cell[i / 8][i % 8] = k;
    }
    // Those that are left close up.
    std::vector<int> now(cell.size());
    size_t m = 0;
    for (size_t i = 0; i < cell.size(); i++)
      if (now[i] = m; !gone[i])
        cell[m] = cell[i], place[m] = place[i], home[m] = home[i], m++;
    for (size_t i = 0; i < gone.size(); i++)
      if (gone[i])
        now[i] = now[gone[i] - 1];
    for (auto &c : box)
      for (auto &b : c)
        if (b.piece >= 0)
          b.piece = now[b.piece];
    cell.resize(m), place.resize(m), home.resize(m);
  }

  // A cube with next to nothing in it has corners that next to nothing holds, and they flutter. What is in it goes to the
  // cube beside it, whose shape goes on that far (cell aggregation: Badia, Verdugo and Martin 2018). But not if a neck between
  // two lumps, or a fin that reaches further out, hangs on it: that would be cut off where it begins. One that stays costs far
  // more than it is worth: a letter S with 17 of them, less than a hundredth full, took 160 steps a frame in free fall and ran
  // away, without them 65. What hangs on nothing at all goes to the nearest: the skin is one, so in truth it is joined to the
  // rest, by something that no line has met.
  std::vector<int> gone; // to which, counted from 1
  void give(const std::vector<std::array<int, 3>> &beside) {
    const int m = cell.size();
    std::vector<double> in(m);
    for (int i = 0; i < m; i++)
      for (auto &p : place[i])
        in[i] += p.volume / (h * h * h);
    gone.assign(m, 0);
    std::vector<int> root(m), far(m, -1), by(m, -1), row;
    auto fresh = [&] { std::iota(root.begin(), root.end(), 0); };
    auto find = [&](int i) {
      while (root[i] != i)
        i = root[i] = root[root[i]];
      return i;
    };
    // The full ones that hang together, and from them outwards: how far it is, by which cube, and to which lump.
    fresh();
    for (auto [p, q, a] : beside)
      if (in[p] >= few && in[q] >= few)
        root[find(p)] = find(q);
    std::vector<int> lump(m, -1);
    for (int i = 0; i < m; i++)
      if (in[i] >= few)
        far[i] = 0, by[i] = i, lump[i] = find(i), row.push_back(i);
    for (int l = 1; ; l++) {
      const size_t was = row.size();
      for (auto [p, q, a] : beside)
        for (int k = 0; k < 2; k++, std::swap(p, q))
          if (far[q] == l - 1 && (far[p] < 0 || far[p] == l && in[q] > in[by[p]])) {
            if (far[p] < 0)
              row.push_back(p);
            far[p] = l, by[p] = q, lump[p] = lump[q];
          }
      if (row.size() == was)
        break;
    }
    std::vector<char> stay(m);
    for (auto [p, q, a] : beside)
      if (far[p] >= 0 && far[q] >= 0 && lump[p] != lump[q])
        stay[p] = stay[q] = 1;
    for (size_t k = row.size(); k-- > 0;)
      if (int i = row[k]; far[i] > 4 || stay[i])
        stay[i] = stay[by[i]] = 1;
    for (int i : row)
      if (far[i] && !stay[i])
        gone[i] = far[i] == 1 ? by[i] + 1 : gone[by[i]] ? gone[by[i]] : by[i] + 1;
    fresh();
    for (auto [p, q, a] : beside)
      root[find(p)] = find(q);
    std::vector<double> all(m);
    for (int i = 0; i < m; i++)
      all[find(i)] += in[i];
    const int most = std::max_element(all.begin(), all.end()) - all.begin();
    for (int i = 0; i < m; i++) {
      if (find(i) == most)
        continue;
      if (all[find(i)] >= 1) {
        loose += i == find(i);
        continue;
      }
      int64_t least = INT64_MAX;
      for (int j = 0; j < m; j++)
        if (find(j) == most && !gone[j]) {
          int64_t l = 0;
          for (int e = 0; e < 3; e++)
            l += int64_t(where[home[i]][e] - where[home[j]][e]) * (where[home[i]][e] - where[home[j]][e]);
          if (l < least)
            least = l, gone[i] = j + 1;
        }
    }
    for (int i = 0; i < m; i++)
      if (gone[i])
        for (auto p : place[i])
          if (p.volume > 0) {
            for (int e = 0; e < 3; e++)
              p.at[e] = std::clamp(p.at[e] + where[home[i]][e] - where[home[gone[i] - 1]][e], 0., 1.);
            auto &q = place[gone[i] - 1][(p.at[0] >= .5) + (p.at[1] >= .5) * 2 + (p.at[2] >= .5) * 4];
            for (int e = 0; e < 3; e++)
              q.at[e] = (q.at[e] * q.volume + p.at[e] * p.volume) / (q.volume + p.volume);
            q.volume += p.volume;
          }
  }
  static constexpr double few = .2;
};

// Which body each triangle is the skin of, from 0 on. One body is what hangs together, what cuts it and what lies in it: the wall of a hollow
// belongs to the skin around it. The letters of a word are several.
inline std::vector<int> bodies(const std::vector<V3> &x, const std::vector<Tri> &tri, const std::vector<int> &same) {
  std::vector<int> root(x.size());
  std::iota(root.begin(), root.end(), 0);
  auto find = [&](int i) {
    if (i < int(same.size()))
      i = same[i];
    while (root[i] != i)
      i = root[i] = root[root[i]];
    return i;
  };
  for (auto &t : tri)
    root[find(t[0])] = find(t[1]), root[find(t[2])] = find(t[1]);
  struct Skin { std::vector<int> tri; Box box; Tree tree; Winding wind; };
  std::map<int, int> number;
  std::vector<Skin> skin;
  for (size_t t = 0; t < tri.size(); t++) {
    auto [e, fresh] = number.insert({find(tri[t][0]), int(skin.size())});
    if (fresh)
      skin.emplace_back();
    skin[e->second].tri.push_back(t);
    for (int k : tri[t])
      skin[e->second].box.add(x[k]);
  }
  auto look = [&](Skin &s) {
    if (!s.tree.node.empty())
      return;
    std::vector<V3> mid;
    std::vector<Box> leaf(s.tri.size());
    for (size_t i = 0; i < s.tri.size(); i++) {
      auto &t = tri[s.tri[i]];
      mid.push_back((x[t[0]] + x[t[1]] + x[t[2]]) * (1 / 3.));
      for (int k : t)
        leaf[i].add(x[k]);
    }
    s.tree.build(mid), s.tree.refit(leaf);
    s.wind.build(s.tree, [&](int i) { auto &t = tri[s.tri[i]]; return std::array<V3, 3>{x[t[0]], x[t[1]], x[t[2]]}; });
  };
  auto lies = [&](Skin &a, Skin &b) { // a in b
    look(b);
    for (size_t i = 0; i < a.tri.size(); i += 1 + a.tri.size() / 16)
      if (std::abs(b.wind(x[tri[a.tri[i]][0]])) > .9)
        return true;
    return false;
  };
  auto cuts = [&](Skin &a, Skin &b) {
    look(b);
    bool hit = false;
    Cut line[2];
    for (size_t i = 0; i < a.tri.size() && !hit; i++) {
      Box q;
      for (int k : tri[a.tri[i]])
        q.add(x[k]);
      if (q.meets(b.box))
        b.tree.walk(q, [&](int f) { hit = hit || cut(x.data(), tri[a.tri[i]], tri[b.tri[f]], line); });
    }
    return hit;
  };
  std::vector<int> row(skin.size());
  std::iota(row.begin(), row.end(), 0);
  std::sort(row.begin(), row.end(), [&](int a, int b) { return skin[a].box.lo.x < skin[b].box.lo.x; });
  for (size_t i = 0; i < row.size(); i++)
    for (size_t j = i + 1; j < row.size() && skin[row[j]].box.lo.x <= skin[row[i]].box.hi.x; j++) {
      auto &a = skin[row[i]], &b = skin[row[j]];
      if (int p = find(tri[a.tri[0]][0]), q = find(tri[b.tri[0]][0]); p != q && a.box.meets(b.box) && (lies(a, b) || lies(b, a) || cuts(a, b)))
        root[p] = q;
    }
  std::vector<int> of(tri.size());
  number.clear();
  for (size_t t = 0; t < tri.size(); t++)
    of[t] = number.insert({find(tri[t][0]), int(number.size())}).first->second;
  return of;
}

// How thick the matter behind a skin is, straight in from places all over it, with the area that each stands for. The first `bare`
// of the triangles are seen, the others are lids. Takes the same time however fine the mesh is.
inline std::vector<std::pair<double, double>> thickness(const std::vector<V3> &x, const std::vector<Tri> &tri, size_t bare) {
  std::vector<V3> mid;
  std::vector<Box> leaf(tri.size());
  double area = 0, sum = 0;
  for (size_t t = 0; t < tri.size(); t++) {
    V3 a = x[tri[t][0]], b = x[tri[t][1]], c = x[tri[t][2]];
    mid.push_back((a + b + c) * (1 / 3.)), leaf[t].add(a), leaf[t].add(b), leaf[t].add(c);
    if (t < bare)
      area += norm(cross(b - a, c - a)) / 2;
  }
  Tree tree;
  tree.build(mid), tree.refit(leaf);
  std::vector<std::pair<double, double>> all;
  const double many = std::min<double>(bare, 4000);
  int64_t got = 0;
  for (size_t t = 0; t < bare; t++) {
    V3 a = x[tri[t][0]], b = x[tri[t][1]], c = x[tri[t][2]], z = cross(b - a, c - a);
    const double l = norm(z);
    sum += l / 2;
    const int64_t now = std::ceil(sum / area * many);
    if (!(l > 0) || bare > many && now == got)
      continue;
    const double share = bare > many ? (now - got) * area / many : l / 2;
    got = now;
    V3 from = a * .31 + b * .36 + c * .33, way = z * (-1 / l); // beside the middle, or it would meet the edges of what is drawn evenly
    std::vector<std::pair<double, int>> hit{{0, 1}};           // how far, and whether it goes in or out there
    for (int k = 0, n = tree.node.size(); k < n;) {
      double lo = -1e300, hi = 1e300;
      for (int e = 0; e < 3; e++)
        if (way[e] != 0) {
          double p = (tree.box[k].lo[e] - from[e]) / way[e], q = (tree.box[k].hi[e] - from[e]) / way[e];
          lo = std::max(lo, std::min(p, q)), hi = std::min(hi, std::max(p, q));
        } else if (from[e] < tree.box[k].lo[e] || from[e] > tree.box[k].hi[e])
          hi = -1e300;
      if (lo > hi + 1e-9 * std::abs(hi)) {
        k = tree.node[k].skip;
        continue;
      }
      if (int f = tree.node[k].item; f >= 0 && f != int(t)) {
        V3 o = x[tri[f][0]], u = x[tri[f][1]] - o, v = x[tri[f][2]] - o, m = cross(way, v), w = from - o;
        double d = dot(u, m), p = dot(w, m) / d, q = dot(way, cross(w, u)) / d;
        if (d != 0 && p >= 0 && q >= 0 && p + q <= 1)
          hit.push_back({dot(v, cross(w, u)) / d, d > 0 ? 1 : -1});
      }
      k++;
    }
    std::sort(hit.begin(), hit.end());
    int wind = 0;
    double begin = 0, found = 0;
    const double none = 1e-7 * norm(tree.box[0].hi - tree.box[0].lo); // where bodies touch they are one
    for (auto [s, turn] : hit) {
      if (!wind)
        begin = s;
      wind += turn;
      if (!wind && !found && begin <= none && s > none)
        found = s - begin;
    }
    if (!wind && found > none) // else it went along an edge
      all.push_back({found, share});
  }
  std::sort(all.begin(), all.end());
  return all;
}

// Fills the skins that the last Scene::skin triangles are. Adds the cubes and their corners, which go between
// the cloth's points and the body's. `stuff` of each of these triangles; those of the same stuff that
// make one body are filled together, each body with cubes of its own size.
inline void fill(Scene &s, const std::vector<int> &stuff) {
  if (int(stuff.size()) != s.skin)
    throw std::runtime_error("stuff: wrong count");
  const int c = s.cloth, first = s.sheet.size() - s.skin;
  s.weld.resize(c), std::iota(s.weld.begin(), s.weld.end(), 0);
  std::vector<V3> more, begin; // the corners of the cubes at rest, and where they start
  for (int m = 0; m < int(s.stuffs.size()); m++) {
    auto &q = s.stuffs[m];
    if (!(q.density > 0 && q.young > 0 && q.poisson > -1 && q.poisson < .5 && q.damping >= 0 && q.shrink > 0))
      throw std::runtime_error("a solid's material doesn't exist");
    std::vector<Tri> whole;
    for (int t = 0; t < s.skin; t++)
      if (stuff[t] == m)
        whole.push_back(s.sheet[first + t]);
    if (whole.empty())
      continue;
    Lids lids(s.rest, whole, true);
    for (size_t t = 0, k = 0; t < stuff.size(); t++)
      if (stuff[t] == m) {
        whole[k] = s.sheet[first + t] = lids.tri[k], k++;
        for (int i : s.sheet[first + t])
          s.weld[i] = lids.same[i];
      }
    // Its bodies: the triangles that are seen, with their lids behind them.
    struct Body { std::vector<Tri> tri; size_t bare = 0; double area = 0, room = 0; Box box; };
    std::vector<Body> body;
    auto of = bodies(lids.x, lids.tri, lids.same);
    for (size_t t = 0; t < of.size(); t++) {
      body.resize(std::max<size_t>(body.size(), of[t] + 1));
      auto &e = body[of[t]];
      auto &[i, j, k] = lids.tri[t];
      e.tri.push_back(lids.tri[t]), e.room += dot(lids.x[i] - lids.x[0], cross(lids.x[j] - lids.x[0], lids.x[k] - lids.x[0])) / 6;
      if (t < whole.size())
        e.bare++, e.area += norm(cross(lids.x[j] - lids.x[i], lids.x[k] - lids.x[i])) / 2;
      for (int k : lids.tri[t])
        e.box.add(lids.x[k]);
    }
    double room = 0, area = 0;
    for (auto &e : body)
      room += std::abs(e.room), area += e.area;
    for (auto &e : body) {
      const std::vector<Tri> skin(e.tri.begin(), e.tri.begin() + e.bare);
      const V3 wide = e.box.hi - e.box.lo;
      const double longest = std::max({wide.x, wide.y, wide.z});
      if (skin.empty())
        continue;
      auto even = [&](double h) { return longest / std::ceil(longest / h - 1e-6); };
      const double most = 1.5e7; // places in a grid
      // As large as the triangles, but three across where it is thin (a tenth of the matter may be thinner). Many are slow and
      // hardly truer, and how finely a skin is cut says nothing about what is in it (the rounded edge of a letter): 4,000 are enough
      // where that leaves three across, and 10,000 unless they'd be wider than one and a half times what is thin. A strip that hangs by its
      // end is .9 to 1.2 times as stiff as a beam with those, .8 to 1.1 with such as it is thick, but 2 and 6 with 2 and 3 times that.
      double h = q.size;
      if (!(h > 0)) {
        h = std::max(sqrt(4 / sqrt(3.) * e.area / skin.size()), longest / 200);
        double sum = 0, all = 0, thin = 0;
        auto thick = thickness(lids.x, e.tri, e.bare);
        for (auto &[w, l] : thick) // by the matter that is there: a fin has much skin, but it's little of the whole
          all += w * l;
        for (auto &[w, l] : thick)
          if ((sum += w * l) > all / 10) {
            h = std::min(h, w / 3), thin = w;
            break;
          }
        h = std::max(h, std::cbrt(wide.x * wide.y * wide.z / most));
        for (double n; (n = room / (h * h * h) + area / 2 / (h * h)) > 70000 || (n > 10000 && h < 1.5 * thin) || (n > 4000 && h < thin / 3);)
          h *= 1.02;
      }
      h = even(h);
      auto in_ = std::make_unique<Fill>(lids.x, e.tri, h);
      // Did they find all there is? A wire is easily missed, and what joins two lumps. Then finer ones, if that helps.
      for (double l = h; !(q.size > 0) && (in_->loose || in_->volume < std::abs(e.room) / 4);) {
        l = even(l * .6);
        if (in_->cell.size() * std::pow(h / l, 3) > 100000 || wide.x * wide.y * wide.z / (l * l * l) > most)
          break;
        if (auto finer = std::make_unique<Fill>(lids.x, e.tri, l); !finer->loose && finer->volume >= std::abs(e.room) / 4)
          in_ = std::move(finer), h = l;
      }
      const Fill &in = *in_;
      if (in.cell.empty())
        throw std::runtime_error("a solid has no inside");
      const int base = c + more.size(), hung = s.hangs.size();
      more.insert(more.end(), in.node.begin(), in.node.end());
      if (!s.start.empty()) { // as the skin does, by the affine map that is nearest to what it does
        std::vector<char> seen(c, 0);
        V3 from, to;
        double n = 0;
        for (auto &t : skin)
          for (int i : t)
            if (!seen[i])
              seen[i] = 1, from += s.rest[i], to += s.start[i], n++;
        from = from * (1 / n), to = to * (1 / n);
        M3 a = eye(1e-12 * longest * longest * n), b = eye(0), back;
        for (int i = 0; i < c; i++)
          if (seen[i])
            a += outer(s.rest[i] - from, s.rest[i] - from), b += outer(s.start[i] - s.rest[i] - (to - from), s.rest[i] - from);
        if (!inverse(a, back))
          throw std::runtime_error("a solid has no inside");
        for (V3 p : in.node)
          begin.push_back(p + (to - from) + b * (back * (p - from)));
      }
      for (size_t k = 0; k < in.cell.size(); k++) {
        auto v = in.cell[k];
        for (int &i : v)
          i += base;
        s.cells.push_back({v, m, h, in.place[k]});
      }
      // The skin hangs on the cubes at its points, by springs that give a tenth as much as the cube behind them does
      // when pressed, with no way out to the sides: measured by how it stretches, a ball that hits the floor sank into its own skin. Where a
      // triangle is larger than a cube, what presses on the middle of it has to arrive there, too. It does so as softly as
      // matter under a patch of that size: the cubes bend between the corners, which a flat triangle doesn't show.
      // A corner of triangles hangs on one cube only, that behind most of what is around it: from two it would tie those together.
      std::map<int, std::vector<std::pair<double, Scene::Hang>>> corner;
      const double press = q.young * (1 - q.poisson) / (1 + q.poisson) / (1 - 2 * q.poisson), firm = 10 * press / h, held = 3 * press / h;
      // Where the skin is held the cubes feel its springs: three times as firm as a cube is enough there, a bar hangs as far to 1 % and takes half the rounds.
      for (auto &t : skin) {
        V3 p[3] = {s.rest[t[0]], s.rest[t[1]], s.rest[t[2]]}, z = cross(p[1] - p[0], p[2] - p[0]) * .5;
        double l = norm(z); // the area
        if (!(l > 0))
          continue;
        auto hold = [&](std::array<double, 3> w, double k) {
          Scene::Hang e{};
          std::array<int, 8> to;
          auto g = in.hang(p[0] * w[0] + p[1] * w[1] + p[2] * w[2], z * (1 / l), to);
          for (int k = 0; k < 3; k++)
            e.v[k] = s.weld[t[k]], e.w[k] = w[k];
          for (int k = 0; k < 8; k++)
            e.v[3 + k] = base + to[k], e.w[3 + k] = -g[k];
          e.k = 0;
          for (int j = 0; j < 3; j++)
            if (w[j] == 1) {
              const int i = s.weld[t[j]];
              e.v[0] = e.v[1] = e.v[2] = i, e.w[0] = 1, e.w[1] = e.w[2] = 0;
              for (auto &[sum, other] : corner[i])
                if (std::equal(e.v.begin() + 3, e.v.end(), other.v.begin() + 3))
                  return void(sum += k);
              return void(corner[i].push_back({k, e}));
            }
          e.k = k, s.hangs.push_back(e);
        };
        int a = 0; // the longest side is that from a to b
        double most = 0;
        for (int k = 0; k < 3; k++) {
          double e = norm(p[k] - p[(k + 1) % 3]);
          if (e > most)
            most = e, a = k;
          hold({double(k == 0), double(k == 1), double(k == 2)}, (!s.pinned.empty() && s.pinned[t[k]] ? held : firm) * l / 3);
        }
        const bool still = !s.pinned.empty() && s.pinned[t[0]] && s.pinned[t[1]] && s.pinned[t[2]]; // held flat: nothing bends
        int b = (a + 1) % 3, d = (a + 2) % 3, rows = std::max(1., std::ceil(2 * l / most / h - .5)), long_ = std::ceil(most / h - .5);
        for (int j = 0; long_ > 1 && j < rows; j++) {
          double up = (j + .5) / rows, wide = 1 - up;
          int many = std::max(1., std::ceil(long_ * wide - .5));
          for (int i = 0; i < many; i++) {
            std::array<double, 3> w;
            w[d] = up, w[a] = wide * (i + .5) / many, w[b] = wide - w[a];
            hold(w, (still ? held : press / most) * l * 2 * wide / rows / many);
          }
        }
      }
      for (auto &[i, all] : corner) {
        auto most = std::max_element(all.begin(), all.end(), [](auto &a, auto &b) { return a.first < b.first; });
        for (auto &q : all)
          most->second.k += q.first;
        most->second.k = std::min(most->second.k, (!s.pinned.empty() && s.pinned[i] ? held : firm) * h * h); // not more than on a whole side of that cube, or it is firm for nothing
        s.hangs.push_back(most->second);
      }
      for (size_t k = hung; k < s.hangs.size(); k++)
        s.hangs[k].k *= q.shrink; // areas against lengths
    }
  }
  for (auto &k : s.cells) {
    const double z = s.stuffs[k.stuff].shrink;
    k.size *= z;
    for (auto &p : k.place)
      p.volume *= z * z * z;
  }
  for (auto &q : s.stuffs)
    q.density /= q.shrink * q.shrink * q.shrink;
  const int m = more.size();
  s.rest.insert(s.rest.begin() + c, more.begin(), more.end());
  auto put = [&](auto &a, auto what) {
    if (!a.empty())
      a.insert(a.end(), m, what);
  };
  if (!s.start.empty())
    s.start.insert(s.start.end(), begin.begin(), begin.end());
  put(s.pinned, 0), put(s.tie, 0.);
  for (int i = 0; i < m; i++)
    s.weld.push_back(c + i);
  for (int i = 0; i < m && !s.twin.empty(); i++)
    s.twin.push_back(c + i);
  for (auto &t : s.body)
    for (int &k : t)
      k += m;
  s.cloth += m;
}
} // namespace cloth
