/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 *
 * Joining the faces around one mesh edge into islands (#join_edge_corners). Comparing every pair of faces on an edge
 * costs k^2/2 for k faces: an edge 10,000 faces share took 50 million comparisons that nothing could interrupt, and
 * closing the UV editor waited for them. Corners with equal UVs are sorted into groups and joined whole; only distinct
 * groups whose two ends lie in neighbouring cells of a grid are compared, the cells found by binary search in the
 * groups sorted by cell. No hashing, so no input can make a table degrade; the sorts are merge sorts counted element
 * by element, so every pass polls the cancel flag. The joins and flags are the ones every pair compared gives
 * (GEO_uv_inspect_edges_test.cc compares the two).
 */

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <utility>

#include "uv_inspect_intern.hh"

namespace blender::geometry::uv_inspect_intern {

namespace {

/** Up to this many corners, every pair is compared directly (fewer steps than sorting them). */
constexpr int PAIRWISE_MAX = 16;

using Key4 = std::array<int64_t, 4>;

bool within(const float2 &a, const float2 &b, const float limit)
{
  return std::abs(a.x - b.x) < limit && std::abs(a.y - b.y) < limit;
}

/** A float's bits, both zeros as +0 (compared, not computed, so any rounding mode): equal keys are equal values. */
int64_t float_key(const float f)
{
  const float value = f == 0.0f ? 0.0f : f;
  uint32_t bits;
  memcpy(&bits, &value, sizeof(bits));
  return int64_t(bits);
}

}  // namespace

bool join_edge_corners(MutableSpan<EdgeCorner> corners,
                       const float limit,
                       const FunctionRef<void(int face_a, int face_b)> join,
                       uint64_t &r_steps,
                       const std::atomic<bool> *cancel)
{
  auto step = [&]() { return (++r_steps & 1023) != 0 || !cancelled(cancel); };
  const int n = int(corners.size());
  if (n < 2) {
    return true;
  }
  if (!step()) {
    return false;
  }
  if (n <= PAIRWISE_MAX) {
    for (int i = 1; i < n; i++) {
      for (int j = 0; j < i; j++) {
        if (!step()) {
          return false;
        }
        EdgeCorner &a = corners[i], &b = corners[j];
        if (!within(a.lo, b.lo, limit) || !within(a.hi, b.hi, limit)) {
          continue;
        }
        join(a.face, b.face);
        a.joined = b.joined = true;
        if (a.lo != b.lo || a.hi != b.hi || a.forward == b.forward) {
          a.inexact = b.inexact = true;
        }
      }
    }
    return true;
  }

  /* Groups of equal UVs: runs of the corners sorted by their UVs. Within a group every pair matches; a pair is exact
   * only if it walks the edge the opposite way, so a corner is inexact when another corner of its group walks it the
   * same way. */
  Array<Key4> uv_keys(n);
  Array<int> order(n);
  for (const int i : corners.index_range()) {
    if (!step()) {
      return false;
    }
    const EdgeCorner &c = corners[i];
    uv_keys[i] = {float_key(c.lo.x), float_key(c.lo.y), float_key(c.hi.x), float_key(c.hi.y)};
    order[i] = i;
  }
  if (!sort_polled(order.as_mutable_span(), [&](const int a, const int b) { return uv_keys[a] < uv_keys[b]; }, step))
  {
    return false;
  }
  struct Group {
    int first;
    int size = 0;
    int forward = 0;
    bool matched = false;
  };
  Vector<Group> groups;
  groups.reserve(n); /* Before any is added: appending never moves the ones already made. */
  Array<int> group_of(n);
  for (int k = 0; k < n; k++) {
    if (!step()) {
      return false;
    }
    const int i = order[k];
    if (k == 0 || uv_keys[i] != uv_keys[order[k - 1]]) {
      groups.append({i});
    }
    Group &group = groups.last();
    if (group.size > 0) {
      join(corners[group.first].face, corners[i].face);
    }
    group.size++;
    group.forward += corners[i].forward ? 1 : 0;
    group_of[i] = int(groups.size()) - 1;
  }

  /* Distinct groups join within the limit and never exactly. A group meets only the groups whose two ends lie in its
   * own or a neighbouring cell of a grid twice the limit wide, along all four coordinates: two values within the limit
   * are less than half a cell apart (rounding of the float difference and of the scaling adds parts per million), so
   * their cells differ by at most one. Groups sorted by cell; for each run of one cell, the cells after it (the offset's
   * first non-zero coordinate positive, so each pair of cells is met once) are found by binary search, the last
   * coordinate's three neighbours as one range. */
  const int groups_num = int(groups.size());
  const double inv_cell = 0.5 / double(limit);
  auto cell = [&](const float value) { return int64_t(std::floor(double(value) * inv_cell)); };
  Array<Key4> cells(groups_num);
  Array<int> by_cell(groups_num);
  for (const int g : groups.index_range()) {
    if (!step()) {
      return false;
    }
    const EdgeCorner &c = corners[groups[g].first];
    cells[g] = {cell(c.lo.x), cell(c.lo.y), cell(c.hi.x), cell(c.hi.y)};
    by_cell[g] = g;
  }
  if (!sort_polled(by_cell.as_mutable_span(), [&](const int a, const int b) { return cells[a] < cells[b]; }, step)) {
    return false;
  }
  /* The first position in `by_cell` whose cell is not less than `key`. */
  auto lower_bound = [&](const Key4 &key, int &r_pos) {
    int lo = 0, hi = groups_num;
    while (lo < hi) {
      if (!step()) {
        return false;
      }
      const int mid = lo + (hi - lo) / 2;
      if (cells[by_cell[mid]] < key) {
        lo = mid + 1;
      }
      else {
        hi = mid;
      }
    }
    r_pos = lo;
    return true;
  };
  auto compare = [&](const int g, const int h) {
    const EdgeCorner &a = corners[groups[g].first], &b = corners[groups[h].first];
    if (within(a.lo, b.lo, limit) && within(a.hi, b.hi, limit)) {
      join(a.face, b.face);
      groups[g].matched = groups[h].matched = true;
    }
  };
  for (int run = 0; run < groups_num;) {
    const Key4 home = cells[by_cell[run]];
    int run_end = run;
    while (run_end < groups_num && cells[by_cell[run_end]] == home) {
      if (!step()) {
        return false;
      }
      run_end++;
    }
    /* Pairs within the cell. */
    for (int i = run; i < run_end; i++) {
      for (int j = i + 1; j < run_end; j++) {
        if (!step()) {
          return false;
        }
        compare(by_cell[i], by_cell[j]);
      }
    }
    /* The cells after it: offsets (p0, p1, p2) with a positive first non-zero, the last coordinate -1 to 1; and
     * (0, 0, 0) with the last +1. */
    for (int p = 0; p < 27; p++) {
      const int64_t p0 = p % 3 - 1, p1 = p / 3 % 3 - 1, p2 = p / 9 - 1;
      const int64_t first_nonzero = p0 != 0 ? p0 : (p1 != 0 ? p1 : p2);
      if (first_nonzero < 0) {
        continue;
      }
      const int64_t last_from = first_nonzero == 0 ? 1 : -1;
      const Key4 from = {home[0] + p0, home[1] + p1, home[2] + p2, home[3] + last_from};
      const Key4 to = {home[0] + p0, home[1] + p1, home[2] + p2, home[3] + 1};
      int pos;
      if (!lower_bound(from, pos)) {
        return false;
      }
      for (; pos < groups_num && !(to < cells[by_cell[pos]]); pos++) {
        for (int i = run; i < run_end; i++) {
          if (!step()) {
            return false;
          }
          compare(by_cell[i], by_cell[pos]);
        }
      }
    }
    run = run_end;
  }

  for (const int i : corners.index_range()) {
    if (!step()) {
      return false;
    }
    const Group &group = groups[group_of[i]];
    const int same_way = corners[i].forward ? group.forward : group.size - group.forward;
    corners[i].joined = group.size >= 2 || group.matched;
    corners[i].inexact = same_way >= 2 || group.matched;
  }
  return true;
}

}  // namespace blender::geometry::uv_inspect_intern
