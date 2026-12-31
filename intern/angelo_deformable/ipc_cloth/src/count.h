// SPDX-License-Identifier: MIT OR Apache-2.0
#pragma once
#include "tangle.h"
#include <algorithm>

namespace cloth {
// How many pairs of triangles cut each other: cloth and cloth, cloth and the
// surface that holds it. Exact, over all pairs, with none of the solver's lists.
// Pairs that `pass` each other, see Solver::passes, aren't counted.
// Where body parts overlap that surface gives way and is not the drawn one.
template <class F> std::array<int, 2> crossed(const std::vector<V3> &x, const std::vector<Tri> &sheet,
                                  const std::vector<Tri> &skin, F pass) {
  std::array<int, 2> all{};
  for (int side = 0; side < 2; side++) {
    auto &other = side ? skin : sheet;
    auto box = [&](const Tri &t) {
      Box b;
      for (int i : t)
        b.add(x[i]);
      return b;
    };
    std::vector<std::pair<Box, int>> by;
    double wide = 0;
    for (size_t i = 0; i < other.size(); i++)
      by.push_back({box(other[i]), int(i)}), wide = std::max(wide, by.back().first.hi.x - by.back().first.lo.x);
    std::sort(by.begin(), by.end(), [](auto &a, auto &b) { return a.first.lo.x < b.first.lo.x; });
    std::atomic<int> count = 0;
    deal(sheet.size(), 64, [&](int64_t i) {
      Box a = box(sheet[i]);
      auto at = std::lower_bound(by.begin(), by.end(), a.lo.x - wide, [](auto &b, double v) { return b.first.lo.x < v; });
      for (; at != by.end() && at->first.lo.x <= a.hi.x; ++at) {
        auto &[b, j] = *at;
        Cut c[2];
        if ((side || j > int(i)) && b.hi.x >= a.lo.x && b.lo.y <= a.hi.y && b.hi.y >= a.lo.y &&
            b.lo.z <= a.hi.z && b.hi.z >= a.lo.z && cut(x.data(), sheet[i], other[j], c) && !pass(side, int(i), j))
          count++;
      }
    });
    all[side] = count;
  }
  return all;
}
inline std::array<int, 2> crossed(const std::vector<V3> &x, const std::vector<Tri> &sheet, const std::vector<Tri> &skin) {
  return crossed(x, sheet, skin, [](int, int, int) { return false; });
}
} // namespace cloth
