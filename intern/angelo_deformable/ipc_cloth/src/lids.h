// SPDX-License-Identifier: MIT OR Apache-2.0
// What of a mesh has an inside. People draw things that are almost closed: a head with holes behind the eyes, letters whose
// front isn't joined to their sides, a jar without a bottom, two blocks with the wall between them left in. Seen from
// within, such a skin is all around but for a little (its winding number is nearly 1, Jacobson, Kavan and Sorkine-Hornung
// 2013), so it is the skin of a solid. Its open rims get lids here, which nobody sees or touches: they only say where the
// matter ends. A sheet, a shallow bowl or a wire has nothing inside.
#pragma once
#include "near.h"
#include "tangle.h"
#include <algorithm>
#include <map>
#include <numeric>
#include <tuple>
#include <vector>

namespace cloth {
class Lids {
public:
  std::vector<V3> x;       // the points, then one for each lid
  std::vector<Tri> tri;    // the faces, turned to look outside, then those of the lids of all that is full
  std::vector<char> full;  // of each face: matter lies behind it
  std::vector<int> same;   // of each point: the first one of those at its place, where rims of full parts meet
  double volume = 0;       // m3 of all that is full, parts that overlap twice

  // `all`: whatever it looks like, it is meant to be a solid.
  Lids(const std::vector<V3> &rest, const std::vector<Tri> &sheet, bool all) : x(rest), tri(sheet), full(sheet.size()), same(rest.size()) {
    std::iota(same.begin(), same.end(), 0);
    weld();
    islands();
    for (auto &p : part)
      close(p);
    judge(all);
    for (size_t i = 0; i < part.size(); i++)
      if (auto &p = part[i]; p.full) {
        volume += p.room;
        for (int t : p.tri)
          full[t] = 1;
        tri.insert(tri.end(), p.lid.begin(), p.lid.end());
      }
    std::vector<char> on(same.size());
    for (size_t t = 0; t < full.size(); t++)
      if (full[t])
        for (int k : tri[t])
          on[k] = 1;
    // Only what is full grows together, and never two corners of one triangle.
    std::vector<int> first(same.size(), -1);
    for (size_t i = 0; i < same.size(); i++) {
      int &f = first[same[i]];
      if (on[i] && f < 0)
        f = i;
      same[i] = on[i] ? f : int(i);
    }
    for (size_t t = 0; t < full.size(); t++)
      if (auto [a, b, c] = tri[t]; full[t] && a != b && b != c && c != a && (same[a] == same[b] || same[b] == same[c] || same[c] == same[a]))
        same[a] = a, same[b] = b, same[c] = c;
  }

private:
  // Faces that hang together over edges that have just two of them.
  struct Part {
    std::vector<int> tri;
    std::vector<Tri> lid;
    std::vector<std::pair<int, int>> rim; // a point on it and its lid's
    double room = 0, area = 0;
    bool full = false;
  };
  std::vector<Part> part;
  static bool slim(const Tri &t) { return t[0] == t[1] || t[1] == t[2] || t[2] == t[0]; }

  static int find(std::vector<int> &root, int i) {
    while (root[i] != i)
      i = root[i] = root[root[i]];
    return i;
  }
  // The sides of the triangles, those between the same two points one after the other: f(first, last).
  struct Edge { int a, b, face, k; };
  template <class T, class F> static void edges(const std::vector<Tri> &t, T counts, F f) {
    std::vector<Edge> e;
    for (int i = 0; i < int(t.size()); i++)
      if (counts(i))
        for (int k = 0; k < 3; k++)
          e.push_back({std::min(t[i][k], t[i][(k + 1) % 3]), std::max(t[i][k], t[i][(k + 1) % 3]), i, k});
    std::sort(e.begin(), e.end(), [](auto &p, auto &q) { return std::tie(p.a, p.b, p.face) < std::tie(q.a, q.b, q.face); });
    for (size_t i = 0, j; i < e.size(); i = j) {
      for (j = i; j < e.size() && e[j].a == e[i].a && e[j].b == e[i].b; j++) {}
      f(&e[i], &e[i] + (j - i));
    }
  }

  // Points at the same place on edges that don't have two faces are one.
  void weld() {
    std::vector<char> open(x.size());
    edges(tri, [&](int i) { return !slim(tri[i]); }, [&](Edge *e, Edge *end) {
      if (end - e != 2)
        open[e->a] = open[e->b] = 1;
    });
    V3 lo{1e300, 1e300, 1e300}, hi = lo * -1;
    std::vector<std::pair<double, int>> at;
    for (size_t i = 0; i < x.size(); i++)
      if (open[i]) {
        at.push_back({dot(x[i], V3{.3571, .4807, .8009}), int(i)}); // askew, so that few points lie level
        for (int a = 0; a < 3; a++)
          lo[a] = std::min(lo[a], x[i][a]), hi[a] = std::max(hi[a], x[i][a]);
      }
    std::sort(at.begin(), at.end());
    const double near = 1e-5 * std::max({hi.x - lo.x, hi.y - lo.y, hi.z - lo.z, 0.});
    for (size_t i = 0; i < at.size(); i++)
      for (size_t j = i + 1; j < at.size() && at[j].first - at[i].first <= near; j++)
        if (int a = find(same, at[i].second), b = find(same, at[j].second); a != b && norm(x[at[i].second] - x[at[j].second]) <= near)
          same[std::max(a, b)] = std::min(a, b);
    for (size_t i = 0; i < same.size(); i++)
      same[i] = find(same, i);
  }

  std::vector<int> twin;                 // the first of the faces between the same points, -1: it has no area
  std::vector<std::array<int, 3>> next;  // over each side of a face the other one there, -1: none, or several
  void islands() {
    const int m = tri.size();
    std::vector<Tri> t(m);
    std::vector<std::pair<Tri, int>> key;
    twin.assign(m, -1), next.assign(m, {-1, -1, -1});
    for (int i = 0; i < m; i++) {
      for (int k = 0; k < 3; k++)
        t[i][k] = same[tri[i][k]];
      if (slim(t[i]))
        continue;
      Tri q = t[i];
      std::sort(q.begin(), q.end()), key.push_back({q, i});
    }
    std::sort(key.begin(), key.end());
    for (size_t i = 0; i < key.size(); i++)
      twin[key[i].second] = i && key[i].first == key[i - 1].first ? twin[key[i - 1].second] : key[i].second;
    edges(t, [&](int i) { return twin[i] == i; }, [&](Edge *e, Edge *end) {
      if (end - e == 2)
        next[e[0].face][e[0].k] = e[1].face, next[e[1].face][e[1].k] = e[0].face;
    });
    auto runs = [&](int f, int a, int b) { // from a to b
      for (int k = 0; k < 3; k++)
        if (t[f][k] == a && t[f][(k + 1) % 3] == b)
          return true;
      return false;
    };
    std::vector<int> of(m, -1);
    std::vector<char> turn(m);
    for (int s = 0; s < m; s++) {
      if (twin[s] != s || of[s] >= 0)
        continue;
      Part p;
      p.tri = {s}, of[s] = part.size();
      for (size_t n = 0; n < p.tri.size(); n++)
        for (int k = 0; k < 3; k++)
          if (int f = p.tri[n], g = next[f][k]; g >= 0 && of[g] < 0)
            of[g] = of[f], turn[g] = turn[f] ^ runs(g, t[f][k], t[f][(k + 1) % 3]), p.tri.push_back(g);
      // As most of them were drawn.
      if (2 * std::count_if(p.tri.begin(), p.tri.end(), [&](int f) { return turn[f]; }) > int64_t(p.tri.size()))
        for (int f : p.tri)
          turn[f] ^= 1;
      part.push_back(std::move(p));
    }
    for (int i = 0; i < m; i++)
      if (int f = twin[i]; f >= 0) {
        if (f != i)
          part[of[f]].tri.push_back(i), turn[i] = turn[f] ^ !runs(i, t[f][0], t[f][1]);
        if (turn[i])
          std::swap(tri[i][1], tri[i][2]);
      }
  }

  // Each rim is drawn together to its middle. Whatever its shape, no line finds the whole open then.
  void close(Part &p) {
    std::vector<std::array<int, 3>> side; // the lower point, the higher one, 1 if it is gone from there
    for (int f : p.tri)
      if (twin[f] == f)
        for (int k = 0; k < 3; k++) {
          int a = same[tri[f][k]], b = same[tri[f][(k + 1) % 3]];
          side.push_back({std::min(a, b), std::max(a, b), a < b ? 1 : -1});
        }
    std::sort(side.begin(), side.end());
    std::vector<std::array<int, 3>> rim; // and how much more often from there than back
    for (size_t i = 0, j; i < side.size(); i = j) {
      int n = 0;
      for (j = i; j < side.size() && side[j][0] == side[i][0] && side[j][1] == side[i][1]; j++)
        n += side[j][2];
      if (n)
        rim.push_back({side[i][0], side[i][1], n});
    }
    std::map<int, int> root;
    for (auto [a, b, _] : rim)
      root[a] = a, root[b] = b;
    auto first = [&](int i) {
      while (root[i] != i)
        i = root[i] = root[root[i]];
      return i;
    };
    for (auto [a, b, _] : rim)
      root[first(a)] = first(b);
    struct Lid { V3 sum; double all = 0; int at = -1; };
    std::map<int, Lid> lids;
    for (auto [a, b, _] : rim) {
      auto &q = lids[first(a)];
      double l = norm(x[b] - x[a]);
      q.sum += (x[a] + x[b]) * (l / 2), q.all += l;
    }
    for (auto &[_, q] : lids)
      q.at = x.size(), x.push_back(q.sum * (1 / q.all));
    for (auto [a, b, n] : rim)
      for (int k = 0; k < std::abs(n); k++)
        p.lid.push_back(n > 0 ? Tri{b, a, lids[first(a)].at} : Tri{a, b, lids[first(a)].at});
    for (auto &[i, _] : root)
      p.rim.push_back({i, lids[first(i)].at});
    V3 o = x[tri[p.tri[0]][0]];
    auto room = [&](const Tri &t) { return dot(x[t[0]] - o, cross(x[t[1]] - o, x[t[2]] - o)) / 6; };
    for (int f : p.tri)
      if (twin[f] == f)
        p.room += room(tri[f]), p.area += norm(cross(x[tri[f][1]] - x[tri[f][0]], x[tri[f][2]] - x[tri[f][0]])) / 2;
    for (auto &t : p.lid)
      p.room += room(t);
  }
  void flip(Part &p) {
    p.room = -p.room;
    for (int f : p.tri)
      std::swap(tri[f][1], tri[f][2]);
    for (auto &t : p.lid)
      std::swap(t[1], t[2]);
  }

  // Winding numbers of some faces.
  struct Around {
    Tree tree;
    Winding wind;
    Around(const std::vector<V3> &x, const std::vector<Tri> &t) {
      std::vector<V3> mid;
      for (auto &q : t)
        mid.push_back((x[q[0]] + x[q[1]] + x[q[2]]) * (1 / 3.));
      tree.build(mid);
      wind.build(tree, [&](int f) { return std::array<V3, 3>{x[t[f][0]], x[t[f][1]], x[t[f][2]]}; });
    }
    Around(const Around &) = delete; // wind knows where the tree is
  };
  void skin(const Part &p, std::vector<Tri> &t) const {
    for (int f : p.tri)
      if (twin[f] == f)
        t.push_back(tri[f]);
  }
  std::vector<Tri> matter() const {
    std::vector<Tri> t;
    for (auto &p : part)
      if (p.full)
        skin(p, t), t.insert(t.end(), p.lid.begin(), p.lid.end());
    return t;
  }

  // How far the skin is around what is behind it: the mean winding number halfway through, from places all over it.
  double around(const Part &p) const {
    std::vector<Tri> bare, whole;
    skin(p, bare), whole = bare, whole.insert(whole.end(), p.lid.begin(), p.lid.end());
    Around q(x, bare);
    const int many = 48;
    double area = 0, sum = 0;
    int got = 0;
    for (auto &t : bare) {
      V3 z = cross(x[t[1]] - x[t[0]], x[t[2]] - x[t[0]]);
      double l = norm(z);
      area += l / 2;
      if (area / p.area * many < got + .5)
        continue;
      V3 from = (x[t[0]] + x[t[1]] + x[t[2]]) * (1 / 3.), way = z * (-1 / l);
      double least = 1e300; // to the other side
      for (auto &o : whole) {
        V3 e = x[o[1]] - x[o[0]], g = x[o[2]] - x[o[0]], m = cross(way, g), b = from - x[o[0]];
        double d = dot(e, m), u = dot(b, m) / d, v = dot(way, cross(b, e)) / d, s = dot(g, cross(b, e)) / d;
        if (&o != &whole[&t - &bare[0]] && d != 0 && u >= 0 && v >= 0 && u + v <= 1 && s > 0)
          least = std::min(least, s);
      }
      const int now = area / p.area * many + .5; // a large one stands for several
      if (least < 1e300)
        sum += (now - got) * q.wind(from + way * (least / 2));
      got = now;
    }
    return sum / many;
  }

  void judge(bool all) {
    // As seen from outside, all of it: what is drawn the other way than the rest is the wall of a hollow, if it lies inside.
    double sum = 0;
    for (auto &p : part)
      sum += p.room;
    std::vector<Part *> back, open;
    for (auto &p : part) {
      if ((p.room < 0) != (sum < 0))
        back.push_back(&p);
      if (p.room < 0)
        flip(p);
      p.full = all || p.room > 1e-6 * std::pow(p.area, 1.5) && (p.lid.empty() || around(p) > enough);
      if (!p.full && !p.rim.empty())
        open.push_back(&p);
    }
    std::erase_if(back, [](Part *p) { return !p->full; });
    for (auto p : back)
      p->full = false;
    if (auto t = matter(); t.size()) {
      Around m(x, t);
      for (auto p : back) {
        bool in = true;
        for (size_t i = 0; i < p->tri.size() && in; i += 1 + p->tri.size() / 64)
          in = m.wind(x[tri[p->tri[i]][0]]) > .5;
        if (in)
          flip(*p);
      }
    }
    for (auto p : back)
      p->full = true;
    // An open part whose rims end within the matter of others has no open side: an eye in its socket, a wall between two rooms.
    if (auto t = matter(); t.size() && !open.empty()) {
      Around m(x, t);
      for (auto p : open) {
        size_t in = 0, of = 0;
        for (size_t i = 0; i < p->rim.size(); i += 1 + p->rim.size() / 64)
          of++, in += m.wind(x[p->rim[i].first] + (x[p->rim[i].second] - x[p->rim[i].first]) * .02) > .5;
        p->full = 4 * in >= 3 * of;
      }
    }
  }
  static constexpr double enough = .78; // see around(). A box without its lid has .83, text without its back .85, a monkey .98; a pan .73, half a ball .62
};
} // namespace cloth
