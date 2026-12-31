// SPDX-License-Identifier: MIT OR Apache-2.0
// What gives way: cloth that tears where the caller has cut the mesh, closed seams that open, springs that let go
// and struts that break. The solver knows none of it. Two points that are sewn together at the same place are one
// for it, and after a step the caller's scene without what has carried too much becomes the scene it goes on with.
#pragma once
#include "cloth.h"
#include <algorithm>
#include <functional>
#include <map>
#include <numeric>

namespace cloth {
struct Parting {
  const Scene &full;                    // as the caller has it
  std::vector<double> seam, hold, strut; // N/m, N and N that each can take. None or 0: everything
  std::vector<char> gone;               // edges of tears, then seams, holds and struts that may break
  std::vector<int> frail;               // of each strut which of those it is, -1: none
  std::vector<int> of, one;             // the solver's number of a point of the caller, and the first of the other way
  std::vector<int> face;                // the solver's number of a triangle of the caller
  std::vector<int> rank;                // `of` of a state that was loaded: its points keep their places. None: see nearby()
  std::vector<int> thread, bar;         // seams and struts of the solver: which they are of the caller's
  // Two sides of triangles that are sewn to each other along their length.
  struct Edge { std::array<int, 2> side[2]; int a[2], b[2], seam[2]; };
  std::vector<Edge> edge;
  std::vector<char> along; // seams that belong to one

  explicit Parting(const Scene &s) : full(s) {}

  void start() {
    along.assign(full.seams.size(), 0);
    auto at = [&](int i) { return full.start.empty() ? full.rest[i] : full.start[i]; };
    std::vector<std::vector<std::array<int, 2>>> with(full.cloth); // the point at the same place, and the seam
    for (int i = 0; i < int(full.seams.size()); i++) {
      auto [a, b] = full.seams[i];
      if (norm(full.rest[a] - full.rest[b]) < 1e-7 && norm(at(a) - at(b)) < 1e-7)
        with[a].push_back({b, i}), with[b].push_back({a, i});
    }
    std::map<std::pair<int, int>, std::array<int, 2>> sides;
    for (int t = 0; t < int(full.sheet.size()); t++)
      for (int k = 0; k < 3; k++)
        sides[{full.sheet[t][(k + 1) % 3], full.sheet[t][(k + 2) % 3]}] = {t, k};
    for (auto [p, side] : sides) {
      auto [a, b] = p;
      for (auto [c, i] : with[a])
        for (auto [d, j] : with[b])
          for (auto q : {std::pair{d, c}, std::pair{c, d}}) // the other way round, as two faces that look the same way
            if (auto other = sides.find(q); other != sides.end() && side < other->second) {
              edge.push_back({{side, other->second}, {a, c}, {b, d}, {i, j}}), along[i] = along[j] = 1;
              break;
            }
    }
    // Springs that never break aren't counted: a state fits a scene with more or fewer of them.
    int may = 0;
    frail.assign(full.struts.size(), -1);
    for (size_t i = 0; i < strut.size(); i++)
      if (strut[i] > 0)
        frail[i] = may++;
    gone.assign(edge.size() + full.seams.size() + full.cloth + may, 0);
  }
  char &sewn(int i) { return gone[edge.size() + i]; }
  char &held(int i) { return gone[edge.size() + full.seams.size() + i]; }
  char &barred(int i) { return gone[edge.size() + full.seams.size() + full.cloth + frail[i]]; }
  bool any() const { return !edge.empty() || !seam.empty() || !hold.empty() || !strut.empty(); }

  // The scene for the solver, and the numbers.
  Scene scene() {
    const int c = full.cloth;
    std::vector<int> root(c);
    std::iota(root.begin(), root.end(), 0);
    auto find = [&](int i) {
      while (root[i] != i)
        i = root[i] = root[root[i]];
      return i;
    };
    for (int i = 0; i < int(full.weld.size()); i++)
      root[find(i)] = find(full.weld[i]);
    auto join = [&](bool all) {
      for (size_t i = 0; i < edge.size(); i++)
        if (auto &e = edge[i]; all || !gone[i])
          for (auto [a, b] : {std::pair{e.a[0], e.a[1]}, std::pair{e.b[0], e.b[1]}})
            a = find(a), b = find(b), root[std::max(a, b)] = std::min(a, b);
    };
    join(false);
    of.assign(c, -1), one.clear();
    for (int i = 0; i < c; i++)
      if (find(i) == i)
        one.push_back(i);
    // What lies side by side in the cloth lies side by side in memory: a mesh that was cut finer has its new points at the end.
    nearby(one);
    for (int k = 0; k < int(one.size()); k++)
      of[one[k]] = k;
    for (int i = 0; i < c; i++)
      of[i] = of[find(i)];
    join(true);
    std::vector<int> twin;
    if (!edge.empty())
      for (int i : one)
        twin.push_back(find(i));
    if (!full.pinned.empty())
      for (int i = 0; i < c; i++) // who is held says where to
        if (full.pinned[i] && !full.pinned[one[of[i]]])
          one[of[i]] = i;
    Scene s = full;
    s.cloth = one.size(), s.twin = twin;
    auto pick = [&](auto &to, const auto &from) {
      if (from.empty())
        return;
      to.assign(one.size() + from.size() - std::min<size_t>(from.size(), c), {});
      for (size_t i = 0; i < to.size(); i++)
        to[i] = from[i < one.size() ? one[i] : i - one.size() + c];
    };
    pick(s.rest, full.rest), pick(s.start, full.start), pick(s.pinned, full.pinned), pick(s.tie, full.tie);
    pick(s.mass, full.mass), pick(s.drag, full.drag), pick(s.calm, full.calm);
    if (!s.mass.empty()) { // points that are one weigh as much as all of them
      std::fill(s.mass.begin(), s.mass.end(), 0);
      for (int i = 0; i < c; i++)
        s.mass[of[i]] += full.mass[i];
    }
    for (int i = 0; i < c; i++)
      if (!full.tie.empty())
        if (double k = held(i) ? 0 : full.tie[i]; one[of[i]] == i)
          s.tie[of[i]] = k;
    for (auto &t : s.sheet)
      for (int &k : t)
        k = of[k];
    std::vector<int> order(s.sheet.size());
    std::iota(order.begin(), order.end(), 0);
    auto first = [&](int t) { return *std::min_element(s.sheet[t].begin(), s.sheet[t].end()); };
    std::stable_sort(order.begin(), order.end() - s.skin - s.net, [&](int a, int b) { return first(a) < first(b); }); // nets and skins stay last
    face.resize(order.size());
    for (size_t k = 0; k < order.size(); k++)
      face[order[k]] = k;
    auto sorted = [&](auto &all) {
      auto had = all;
      for (size_t k = 0; k < had.size(); k++)
        all[k] = had[order[k]];
    };
    sorted(s.sheet), sorted(s.grain), sorted(s.shrink), sorted(s.times), sorted(s.fabric), sorted(s.blown), sorted(s.ghost);
    for (auto &t : s.body)
      for (int &k : t)
        k += s.cloth - c;
    for (auto &e : s.cells)
      for (int &k : e.corner)
        k = of[k];
    for (auto &e : s.hangs)
      for (int &k : e.v)
        k = of[k];
    s.seams.clear(), s.thread.clear(), s.struts.clear(), thread.clear(), bar.clear();
    for (int i = 0; i < int(full.seams.size()); i++) {
      auto [a, b] = full.seams[i];
      if (sewn(i) || along[i] || of[a] == of[b])
        continue;
      s.seams.push_back({of[a], of[b]}), thread.push_back(i);
      if (!full.thread.empty())
        s.thread.push_back(full.thread[i]);
    }
    for (int i = 0; i < int(full.struts.size()); i++) {
      auto k = full.struts[i];
      if (frail[i] >= 0 && barred(i) || of[k.a] == of[k.b])
        continue;
      k.a = of[k.a], k.b = of[k.b], s.struts.push_back(k), bar.push_back(i);
    }
    return s;
  }

  // Points along a curve that fills space (Morton 1966), corners of cubes behind all others.
  void nearby(std::vector<int> &id) const {
    if (!rank.empty())
      return std::stable_sort(id.begin(), id.end(), [&](int a, int b) { return rank[a] < rank[b]; });
    V3 lo{1e30, 1e30, 1e30}, hi{-1e30, -1e30, -1e30};
    for (int i : id)
      for (int a = 0; a < 3; a++)
        lo[a] = std::min(lo[a], full.rest[i][a]), hi[a] = std::max(hi[a], full.rest[i][a]);
    double size = std::max({hi.x - lo.x, hi.y - lo.y, hi.z - lo.z, 1e-9});
    std::vector<std::pair<uint64_t, int>> key;
    std::vector<char> corner(full.rest.size());
    for (auto &k : full.cells)
      for (int i : k.corner)
        corner[i] = 1;
    for (int i : id) {
      uint64_t k = uint64_t(corner[i]) << 63;
      for (int a = 0; a < 3; a++) {
        auto q = uint64_t((full.rest[i][a] - lo[a]) / size * ((1 << 21) - 1));
        for (int b = 0; b < 21; b++)
          k |= (q >> b & 1) << (3 * b + a);
      }
      key.push_back({k, i});
    }
    std::sort(key.begin(), key.end());
    for (size_t k = 0; k < id.size(); k++)
      id[k] = key[k].second;
  }

  // Whatever carries too much goes. True if something did.
  bool yield(Solver &q, const Scene &now, const std::vector<V3> &goal) {
    bool some = false;
    if (!seam.empty() && !edge.empty()) {
      std::vector<int> id;
      std::vector<std::array<int, 2>> side;
      for (int i = 0; i < int(edge.size()); i++)
        if (!gone[i] && seam[edge[i].seam[0]] > 0 && seam[edge[i].seam[1]] > 0)
          id.push_back(i), side.push_back({face[edge[i].side[0][0]], edge[i].side[0][1]}), side.push_back({face[edge[i].side[1][0]], edge[i].side[1][1]});
      auto load = q.across(side);
      std::vector<double> share(id.size());
      // One after the other: in cloth that hangs together only the most loaded edge opens, and all is judged again when it
      // is open, because what it carried is carried elsewhere now. Several at once would each answer to a load that the
      // others have taken away, and cut the cloth into crumbs (sequentially linear analysis, Rots 2001).
      std::vector<int> root(one.size());
      std::iota(root.begin(), root.end(), 0);
      auto find = [&](int i) {
        while (root[i] != i)
          i = root[i] = root[root[i]];
        return i;
      };
      auto ends = [&](int i) { return std::array{of[edge[id[i]].a[0]], of[edge[id[i]].b[0]]}; };
      for (auto &f : now.sheet)
        for (int k : f)
          root[find(k)] = find(f[0]);
      for (int i = 0; i < int(id.size()); i++) {
        auto &e = edge[id[i]];
        share[i] = (load[2 * i] + load[2 * i + 1]) / (seam[e.seam[0]] + seam[e.seam[1]]);
      }
      std::map<int, int> most;
      for (int i = 0; i < int(id.size()); i++)
        if (share[i] > 1)
          if (auto [at, fresh] = most.insert({find(ends(i)[0]), i}); !fresh && share[i] > share[at->second])
            at->second = i;
      std::vector<char> rim(one.size()); // where a tear already is
      for (size_t i = 0; i < edge.size(); i++)
        if (gone[i])
          for (int k : {edge[i].a[0], edge[i].a[1], edge[i].b[0], edge[i].b[1]})
            rim[of[k]] = 1;
      // One edge away from a tear is still its end: the mesh only had no edge there that lies across the pull. So it goes
      // on from its end, and leaves no bridge.
      std::map<int, int> way; // from such a point back to the tear
      for (auto [_, i] : most)
        if (auto [a, b] = ends(i); !rim[a] && !rim[b])
          way[a] = way[b] = -1;
      if (!way.empty())
        for (int i = 0; i < int(id.size()); i++)
          for (auto [a, b] : {std::pair{ends(i)[0], ends(i)[1]}, std::pair{ends(i)[1], ends(i)[0]}})
            if (auto w = way.find(a); w != way.end() && rim[b] && (w->second < 0 || share[i] > share[w->second]))
              w->second = i;
      for (auto [_, i] : most) {
        gone[id[i]] = 1, some = true;
        int back = -1;
        for (int k : ends(i))
          if (auto w = way.find(k); w != way.end() && w->second >= 0 && (back < 0 || share[w->second] > share[back]))
            back = w->second;
        if (back >= 0)
          gone[id[back]] = 1;
      }
    }
    auto much = [&](double force, double can, char &g) {
      if (can > 0)
        some |= force > can, g |= force > can;
    };
    if (!seam.empty()) {
      auto load = q.threads();
      for (size_t i = 0; i < load.size(); i++)
        much(load[i], seam[thread[i]], sewn(thread[i]));
    }
    if (!hold.empty() && !full.tie.empty())
      for (size_t i = 0; i < one.size(); i++)
        if (auto &g = held(one[i]); !g)
          much(full.tie[one[i]] * norm(q.position()[i] - goal[one[i]]), hold[one[i]], g);
    if (!strut.empty())
      for (int i : bar) {
        if (frail[i] < 0)
          continue;
        auto &k = full.struts[i];
        much(k.pull * (norm(q.position()[of[k.a]] - q.position()[of[k.b]]) - k.length), strut[i], barred(i));
      }
    return some;
  }

  // Of the solver's points to the caller's, and back.
  std::vector<V3> spread(const std::vector<V3> &x) const {
    std::vector<V3> y(full.cloth);
    for (int i = 0; i < full.cloth; i++)
      y[i] = x[of[i]];
    return y;
  }
  std::vector<V3> pick(const std::vector<V3> &x) const {
    std::vector<V3> y;
    for (int i : one)
      y.push_back(x[i]);
    y.insert(y.end(), x.begin() + full.cloth, x.end());
    return y;
  }
};
} // namespace cloth
