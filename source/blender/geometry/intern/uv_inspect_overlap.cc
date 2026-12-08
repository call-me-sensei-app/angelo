/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 *
 * The overlap stage of the UV inspection. Comparing every triangle with its neighbours costs most of the
 * inspection on a dense mesh, so islands that provably overlap nothing skip it:
 *
 * - An island is *clean* when every triangle has the island's orientation, its boundary segments neither cross
 *   nor touch except where consecutive, they chain into loops unambiguously, and exactly one loop winds with the
 *   island (the outer one; holes wind against it). Each point is then covered by as many triangles as the
 *   boundary's winding number, which is at most one: a clean island cannot overlap itself.
 * - Two clean islands overlap only if their boundaries meet, or a boundary loop of one lies inside the other
 *   (the intersection of two regions with disjoint boundaries is either empty or bounded by a boundary inside
 *   the other region). A loop that does not meet the other boundary is wholly inside or outside it, so its first
 *   point decides.
 * - An island that is not clean marks every island whose box meets its box.
 *
 * Only the islands so marked probe their triangles. An exact copy (rings equal to its class representative's)
 * covers what that island covers, so it shares the representative's boundary, box and activation; a copy that
 * matches its stack only within the tolerance is judged on its own geometry, like any island. Pairs within one
 * stack are never overlaps.
 */

#include <algorithm>
#include <atomic>
#include <cstring>
#include <array>
#include <cfloat>

#include "BLI_hash.hh"
#include "BLI_map.hh"
#include "BLI_math_vector.hh"
#include "BLI_sort.hh"
#include "BLI_task.hh"

#include "GEO_uv_inspect.hh"

#include "uv_inspect_box_tree.hh"
#include "uv_inspect_intern.hh"

namespace blender::geometry::uv_inspect_intern {

/* -------------------------------------------------------------------- */
/** \name 2D predicates
 * \{ */

bool tri_tri_overlap(const float2 a[3], const float2 b[3], const float tol)
{
  /* Separating axes: the six edge normals, in double precision relative to a's first corner (so the answer does not
   * depend on which tile the pair is in). Touching (overlap no deeper than `tol`) counts as separated. */
  const double2 origin(a[0]);
  double2 pa[3], pb[3];
  /* Float rounding at these coordinates, per axis: two steps of the largest magnitude on that axis. A depth along a
   * normal below its projection is rounding, not geometry, so it also counts as touching. */
  double2 rounding(0.0);
  for (int k = 0; k < 3; k++) {
    pa[k] = double2(a[k]) - origin;
    pb[k] = double2(b[k]) - origin;
    rounding.x = std::max({rounding.x, std::abs(double(a[k].x)), std::abs(double(b[k].x))});
    rounding.y = std::max({rounding.y, std::abs(double(a[k].y)), std::abs(double(b[k].y))});
  }
  rounding *= 2.0 * double(FLT_EPSILON);
  for (int pass = 0; pass < 2; pass++) {
    const double2 *t = pass == 0 ? pa : pb;
    for (int i = 0; i < 3; i++) {
      const double2 e = t[(i + 1) % 3] - t[i];
      const double2 n(-e.y, e.x);
      const double len = math::length(n);
      if (len <= 0.0) {
        continue;
      }
      double min_a = DBL_MAX, max_a = -DBL_MAX, min_b = DBL_MAX, max_b = -DBL_MAX;
      for (int k = 0; k < 3; k++) {
        const double da = math::dot(n, pa[k]);
        const double db = math::dot(n, pb[k]);
        min_a = std::min(min_a, da);
        max_a = std::max(max_a, da);
        min_b = std::min(min_b, db);
        max_b = std::max(max_b, db);
      }
      const double slack = double(tol) * len + std::abs(n.x) * rounding.x + std::abs(n.y) * rounding.y;
      if (std::min(max_a, max_b) - std::max(min_a, min_b) <= slack) {
        return false;
      }
    }
  }
  return true;
}

static float dist_sq_point_segment(const float2 &p, const float2 &a, const float2 &b)
{
  const float2 ab = b - a;
  const float len_sq = math::length_squared(ab);
  float t = len_sq > 0.0f ? math::dot(p - a, ab) / len_sq : 0.0f;
  t = std::clamp(t, 0.0f, 1.0f);
  return math::distance_squared(p, a + ab * t);
}

float dist_sq_segment_segment(const float2 &a0, const float2 &a1, const float2 &b0, const float2 &b1)
{
  const float o1 = orient(a0, a1, b0);
  const float o2 = orient(a0, a1, b1);
  const float o3 = orient(b0, b1, a0);
  const float o4 = orient(b0, b1, a1);
  if (((o1 > 0.0f && o2 < 0.0f) || (o1 < 0.0f && o2 > 0.0f)) &&
      ((o3 > 0.0f && o4 < 0.0f) || (o3 < 0.0f && o4 > 0.0f)))
  {
    return 0.0f;
  }
  return std::min({dist_sq_point_segment(a0, b0, b1),
                   dist_sq_point_segment(a1, b0, b1),
                   dist_sq_point_segment(b0, a0, a1),
                   dist_sq_point_segment(b1, a0, a1)});
}

static bool uv_near(const float2 &a, const float2 &b, const float limit)
{
  return std::abs(a.x - b.x) < limit && std::abs(a.y - b.y) < limit;
}

/** \} */

uint64_t find_overlaps(const OverlapInput &in, MutableSpan<uint8_t> flags)
{
  std::atomic<uint64_t> visits_used{0};
  const int islands_num = in.islands.size();
  const Span<UVTri> tris = in.tris;
  const Span<UVSegment> segments = in.segments;
  auto group = [&](const int island) { return in.island_group[island]; };
  auto is_rep = [&](const int island) { return in.island_group[island] == island; };
  auto island_sign = [&](const int island) {
    return in.islands[island].signed_area >= 0.0 ? 1 : -1;
  };

  /* Per stack representative. Written from many threads. */
  Array<uint8_t> unclean(islands_num, 0);
  Array<uint8_t> active(islands_num, 0);
  /* Activation only prunes which triangles are probed, so activating more is always safe. Every tree query below
   * has a visit budget (#StepBudget: candidates rejected count as much as candidates met, r9 review), and a probe of
   * steps 3-5 stops after meeting #MAX_ACTIVATING_HITS boxes or segments of other islands (tens of thousands of
   * nested islands). A probe cut short either way takes the conservative branch: its island is treated as one that
   * may overlap itself (steps 3, 4), or every island becomes active (step 5). */
  constexpr uint MAX_ACTIVATING_HITS = 64;
  std::atomic<bool> all_active{false};

  /* 0. An island joined across an edge whose UVs matched only within the connect limit: its interior edges need not
   * cancel, so the argument does not hold. */
  for (const int island : IndexRange(islands_num)) {
    if (in.islands[island].inexact) {
      unclean[group(island)] = 1;
    }
  }

  /* 1. Orientation: a triangle against its island's orientation means a fold. */
  for (const int t : tris.index_range()) {
    if ((t & 4095) == 4095 && cancelled(in.cancel)) {
      return visits_used.load();
    }
    const UVTri &tri = tris[t];
    const int island = in.face_island[tri.face];
    if (tri.sign != 0 && tri.sign != island_sign(island)) {
      unclean[group(island)] = 1;
    }
  }

  /* 2. Boundary loops of the representatives. */
  Vector<int> rep_segments;
  for (const int s : segments.index_range()) {
    if ((s & 4095) == 4095 && cancelled(in.cancel)) {
      return visits_used.load();
    }
    if (is_rep(in.face_island[segments[s].face])) {
      rep_segments.append(s);
    }
  }
  struct LoopStart {
    int island;
    float2 point;
  };
  Vector<LoopStart> loop_starts;
  {
    /* The representatives' segments sorted by (global vertex they start at, island): a segment's continuation is
     * looked up among its own island's segments at its end vertex only. An island with more than
     * #MAX_CONTINUATIONS segments starting at one vertex is not proven clean (its boundary may or may not touch
     * itself in UV space there): it takes the unclean island's checks instead, so every lookup is bounded whatever
     * the mesh (r10 review: 100,000 one-triangle islands sharing one vertex scanned each other's segments). */
    constexpr int MAX_CONTINUATIONS = 8;
    int meshes_num = 0;
    for (const int s : rep_segments) {
      meshes_num = std::max(meshes_num, segments[s].mesh + 1);
    }
    Array<int64_t> vert_offset(meshes_num + 1, 0);
    for (const int s : rep_segments) {
      const UVSegment &seg = segments[s];
      vert_offset[seg.mesh + 1] = std::max(vert_offset[seg.mesh + 1], int64_t(std::max(seg.v0, seg.v1)) + 1);
    }
    for (const int m : IndexRange(meshes_num)) {
      vert_offset[m + 1] += vert_offset[m];
    }
    auto vert_key = [&](const int mesh, const int v) { return vert_offset[mesh] + v; };
    struct Start {
      int64_t vert;
      int island;
      int segment;
    };
    Array<Start> starts(rep_segments.size());
    for (const int i : rep_segments.index_range()) {
      const UVSegment &seg = segments[rep_segments[i]];
      starts[i] = {vert_key(seg.mesh, seg.v0), in.face_island[seg.face], rep_segments[i]};
    }
    auto start_less = [](const Start &x, const Start &y) {
      return x.vert != y.vert ? x.vert < y.vert : (x.island != y.island ? x.island < y.island : x.segment < y.segment);
    };
    parallel_sort(starts.begin(), starts.end(), start_less);
    if (cancelled(in.cancel)) {
      return visits_used.load();
    }
    /* `next[s]`: the segment continuing segment `s`'s loop (indices into `segments`). */
    Array<int> next(segments.size(), -1);
    Array<int> in_degree(segments.size(), 0);
    for (const int i : rep_segments.index_range()) {
      if ((i & 4095) == 0 && cancelled(in.cancel)) {
        return visits_used.load();
      }
      const int s = rep_segments[i];
      const UVSegment &seg = segments[s];
      const int island = in.face_island[seg.face];
      const Start key{vert_key(seg.mesh, seg.v1), island, -1};
      const Start *first = std::lower_bound(starts.begin(), starts.end(), key, start_less);
      int found = -1, count = 0, scanned = 0;
      for (const Start *cand = first; cand != starts.end() && cand->vert == key.vert && cand->island == island;
           ++cand)
      {
        if (++scanned > MAX_CONTINUATIONS) {
          count = 0; /* Ambiguous: not clean. */
          break;
        }
        if (uv_near(segments[cand->segment].co[0], seg.co[1], in.connect_limit)) {
          found = cand->segment;
          count++;
        }
      }
      if (count != 1) {
        unclean[island] = 1;
        continue;
      }
      next[s] = found;
      in_degree[found]++;
    }
    for (const int s : rep_segments) {
      if (in_degree[s] > 1) {
        unclean[in.face_island[segments[s].face]] = 1;
      }
    }
    /* Walk the loops of islands still clean: exactly one may wind with the island. */
    Array<int> winding_loops(islands_num, 0);
    Array<bool> visited(segments.size(), false);
    for (const int s : rep_segments) {
      const int island = in.face_island[segments[s].face];
      if (unclean[island] || visited[s]) {
        continue;
      }
      double area2 = 0.0;
      int cur = s;
      bool closed = false;
      while (true) {
        if (visited[cur]) {
          closed = cur == s;
          break;
        }
        visited[cur] = true;
        const UVSegment &seg = segments[cur];
        area2 += double(seg.co[0].x) * seg.co[1].y - double(seg.co[1].x) * seg.co[0].y;
        if (next[cur] == -1) {
          break;
        }
        cur = next[cur];
      }
      if (!closed) {
        unclean[island] = 1;
        continue;
      }
      if (area2 * island_sign(island) > DEGENERATE_AREA2) {
        winding_loops[island]++;
      }
      loop_starts.append({island, segments[s].co[0]});
    }
    for (const int island : IndexRange(islands_num)) {
      if (is_rep(island) && !unclean[island] && winding_loops[island] != 1) {
        unclean[island] = 1;
      }
    }
  }

  const float tol = in.tol;
  auto other_stack = [&](const int a, const int b) { return in.island_stack[a] != in.island_stack[b]; };
  auto box_of_island = [&](const int island) { return Box2{in.islands[island].min, in.islands[island].max}; };
  auto box_of_points = [](const float2 *co, const int num) {
    Box2 box{co[0], co[0]};
    for (int k = 1; k < num; k++) {
      box.min = math::min(box.min, co[k]);
      box.max = math::max(box.max, co[k]);
    }
    return box;
  };

  /* 3. Boundaries meeting: between stacks (both active), or within an island away from its neighbours. */
  if (!rep_segments.is_empty()) {
    Array<Box2> boxes(rep_segments.size());
    for (const int i : rep_segments.index_range()) {
      boxes[i] = box_of_points(segments[rep_segments[i]].co, 2);
    }
    const BoxTree tree(boxes, tol, in.cancel);
    StepBudget budget(rep_segments.size(), visits_used);
    const float tol_sq = tol * tol;
    threading::parallel_for(rep_segments.index_range(), 256, [&](const IndexRange range) {
      StepBudget::Lease lease(budget);
      for (const int i : range) {
        if (cancelled(in.cancel)) { /* Before every query: one query makes at most #StepBudget::QUERY_VISITS visits. */
          return;
        }
        const int s = rep_segments[i];
        const UVSegment &a = segments[s];
        const int island_a = in.face_island[a.face];
        /* An island already known not to be clean gains nothing here: its triangles are all probed, and step 5
         * activates every island whose box meets its box. Skipping it keeps a boundary folded onto itself (thousands
         * of coincident edges) from being enumerated pair by pair. */
        if (flag_test(unclean, island_a, 1)) {
          continue;
        }
        uint hits = 0; /* Segments of other islands met by this probe. */
        const uint64_t granted = lease.take();
        uint64_t visits = granted;
        const BoxTree::Result result = tree.query(boxes[i], tol, visits, [&](const int j) {
          const int t = rep_segments[j];
          if (t == s) {
            return BoxTree::Next::Continue;
          }
          const UVSegment &b = segments[t];
          const int island_b = in.face_island[b.face];
          if (flag_test(unclean, island_b, 1)) {
            return BoxTree::Next::Continue; /* Step 5 activates whatever meets an unclean island's box. */
          }
          if (island_a != island_b && !other_stack(island_a, island_b)) {
            return BoxTree::Next::Continue; /* A near copy on its representative: one stack. */
          }
          if (island_a == island_b) {
            /* Consecutive segments share an end: they may meet there and nowhere else (one folding back along the
             * other does). */
            const float limit = in.connect_limit;
            if (a.mesh == b.mesh && a.v1 == b.v0 && uv_near(a.co[1], b.co[0], limit)) {
              if (dist_sq_point_segment(a.co[0], b.co[0], b.co[1]) > tol_sq &&
                  dist_sq_point_segment(b.co[1], a.co[0], a.co[1]) > tol_sq)
              {
                return BoxTree::Next::Continue;
              }
            }
            else if (a.mesh == b.mesh && a.v0 == b.v1 && uv_near(a.co[0], b.co[1], limit)) {
              if (dist_sq_point_segment(a.co[1], b.co[0], b.co[1]) > tol_sq &&
                  dist_sq_point_segment(b.co[0], a.co[0], a.co[1]) > tol_sq)
              {
                return BoxTree::Next::Continue;
              }
            }
          }
          if (dist_sq_segment_segment(a.co[0], a.co[1], b.co[0], b.co[1]) > tol_sq) {
            return BoxTree::Next::Continue;
          }
          if (island_a == island_b) {
            atomic_fetch_and_or_uint8(&unclean[island_a], 1);
            return BoxTree::Next::Stop; /* Unclean now, so this probe has nothing left to find. */
          }
          atomic_fetch_and_or_uint8(&active[island_a], 1);
          atomic_fetch_and_or_uint8(&active[island_b], 1);
          return ++hits >= MAX_ACTIVATING_HITS ? BoxTree::Next::Stop : BoxTree::Next::Continue;
        },
        [&](const Box2 &box) { return segment_meets_box(a.co[0], a.co[1], box, tol); });
        lease.give_back(granted, visits);
        if (result == BoxTree::Result::Exhausted || hits >= MAX_ACTIVATING_HITS) {
          /* Cut short: the island is treated as one that may overlap itself. Its triangles are all probed, and step
           * 5 activates every island whose box meets its box, which includes every island this probe did not
           * reach. */
          atomic_fetch_and_or_uint8(&unclean[island_a], 1);
        }
      }
    });
  }

  if (cancelled(in.cancel)) {
    return visits_used.load();
  }
  /* Island boxes of the representatives. */
  Vector<int> reps;
  for (const int island : IndexRange(islands_num)) {
    if (is_rep(island)) {
      reps.append(island);
    }
  }
  Array<Box2> rep_boxes(reps.size());
  for (const int i : reps.index_range()) {
    rep_boxes[i] = box_of_island(reps[i]);
  }
  const BoxTree box_tree(rep_boxes, tol, in.cancel);

  /* 4. Containment candidates: a loop's first point inside another stack's box marks both. Exact containment is
   * left to the triangle probes; this only has to never miss a pair. */
  {
    StepBudget budget(loop_starts.size(), visits_used);
    threading::parallel_for(loop_starts.index_range(), 64, [&](const IndexRange range) {
      StepBudget::Lease lease(budget);
      for (const int i : range) {
        if (all_active.load(std::memory_order_relaxed) || cancelled(in.cancel)) {
          return;
        }
        const int island = loop_starts[i].island;
        uint hits = 0;
        const uint64_t granted = lease.take();
        uint64_t visits = granted;
        const Box2 point{loop_starts[i].point, loop_starts[i].point};
        const BoxTree::Result result = box_tree.query(point, tol, visits, [&](const int j) {
              const int other = reps[j];
              if (other == island || !other_stack(other, island)) {
                return BoxTree::Next::Continue;
              }
              atomic_fetch_and_or_uint8(&active[island], 1);
              atomic_fetch_and_or_uint8(&active[other], 1);
              return ++hits >= MAX_ACTIVATING_HITS ? BoxTree::Next::Stop : BoxTree::Next::Continue;
            });
        lease.give_back(granted, visits);
        if (hits >= MAX_ACTIVATING_HITS) {
          all_active.store(true, std::memory_order_relaxed);
        }
        else if (result == BoxTree::Result::Exhausted) {
          /* Cut short: every island containing this point meets this island's box, so step 5 reaches it. */
          atomic_fetch_and_or_uint8(&unclean[island], 1);
        }
      }
    });
  }

  /* 5. Islands that may overlap themselves, and every island whose box meets theirs. */
  {
    StepBudget budget(reps.size(), visits_used);
    StepBudget::Lease lease(budget);
    for (const int island : reps) {
      if (!unclean[island]) {
        continue;
      }
      active[island] = 1;
      if (all_active.load(std::memory_order_relaxed) || cancelled(in.cancel)) {
        continue;
      }
      uint hits = 0;
      const uint64_t granted = lease.take();
      uint64_t visits = granted;
      const BoxTree::Result result = box_tree.query(box_of_island(island), tol, visits, [&](const int j) {
        active[reps[j]] = 1;
        if (reps[j] == island) {
          return BoxTree::Next::Continue;
        }
        return ++hits >= MAX_ACTIVATING_HITS ? BoxTree::Next::Stop : BoxTree::Next::Continue;
      });
      lease.give_back(granted, visits);
      if (hits >= MAX_ACTIVATING_HITS || result == BoxTree::Result::Exhausted) {
        all_active.store(true, std::memory_order_relaxed);
      }
    }
    if (all_active.load(std::memory_order_relaxed)) {
      active.fill(1);
    }
  }

  /* Per clean active stack: the boxes of the active islands of other stacks its box meets, listed up to
   * #MAX_LISTED_PARTNERS (an island with more, or whose listing ran out of budget, asks the box tree per triangle
   * instead, so the list stays bounded). Islands of the island's own stack are no partners: overlaps within a stack
   * are never reported, and a clean island cannot overlap itself (r9 review: listing them made a disjoint stack of
   * near copies probe its own copies once every island was active). */
  constexpr int MAX_LISTED_PARTNERS = 32;
  Array<int> partner_offsets(islands_num + 1, 0);
  Array<bool> many_partners(islands_num, false);
  Vector<int> partners;
  {
    StepBudget budget(reps.size(), visits_used);
    StepBudget::Lease lease(budget);
    for (const int island : IndexRange(islands_num)) {
      partner_offsets[island] = partners.size();
      if (!is_rep(island) || !active[island] || unclean[island] || cancelled(in.cancel)) {
        continue;
      }
      int listed = 0;
      const uint64_t granted = lease.take();
      uint64_t visits = granted;
      const BoxTree::Result result = box_tree.query(box_of_island(island), tol, visits, [&](const int j) {
        const int other = reps[j];
        if (other == island || !active[other] || !other_stack(other, island)) {
          return BoxTree::Next::Continue;
        }
        if (++listed > MAX_LISTED_PARTNERS) {
          return BoxTree::Next::Stop;
        }
        partners.append(other);
        return BoxTree::Next::Continue;
      });
      lease.give_back(granted, visits);
      if (listed > MAX_LISTED_PARTNERS || result == BoxTree::Result::Exhausted) {
        many_partners[island] = true;
      }
    }
    partner_offsets[islands_num] = partners.size();
  }

  /* Which triangles can take part in an overlap: every triangle of an island that may overlap itself, and the
   * triangles of a clean active island that meet the box of an active island of another stack (a clean island cannot
   * overlap itself, and a triangle overlaps only within its partner's box). The same set builds the tree (exact
   * copies aside, see below) and probes it, so of any overlapping pair one triangle probes and the other is in the
   * tree. A per-triangle question that runs out of budget answers yes. */
  Array<bool> needed(tris.size(), false);
  {
    StepBudget budget(tris.size(), visits_used);
    threading::parallel_for(tris.index_range(), 1024, [&](const IndexRange range) {
      StepBudget::Lease lease(budget);
      if (cancelled(in.cancel)) {
        return;
      }
      for (const int t : range) {
        if (cancelled(in.cancel)) { /* Before every query: one query makes at most #StepBudget::QUERY_VISITS visits. */
          return;
        }
        const UVTri &tri = tris[t];
        if (tri.sign == 0 || in.face_counterpart[tri.face] != -1) {
          continue; /* Degenerate, or an exact copy's (it takes its counterpart's verdict). */
        }
        const int tri_group = group(in.face_island[tri.face]);
        if (!active[tri_group]) {
          continue;
        }
        if (unclean[tri_group]) {
          needed[t] = true;
          continue;
        }
        const Box2 tri_box = box_of_points(tri.co, 3);
        if (!many_partners[tri_group]) {
          const float2 tri_min = tri_box.min - tol, tri_max = tri_box.max + tol;
          for (int i = partner_offsets[tri_group]; i < partner_offsets[tri_group + 1]; i++) {
            const IslandStats &box = in.islands[partners[i]];
            if (tri_min.x <= box.max.x && tri_max.x >= box.min.x && tri_min.y <= box.max.y &&
                tri_max.y >= box.min.y)
            {
              needed[t] = true;
              break;
            }
          }
          continue;
        }
        /* Many partners: ask the box tree. */
        bool found = false;
        const uint64_t granted = lease.take();
        uint64_t visits = granted;
        const BoxTree::Result result = box_tree.query(tri_box, tol, visits, [&](const int j) {
          const int other = reps[j];
          found = other != tri_group && active[other] && other_stack(other, tri_group);
          return found ? BoxTree::Next::Stop : BoxTree::Next::Continue;
        },
        [&](const Box2 &box) { return triangle_meets_box(tri.co, box, tol); });
        lease.give_back(granted, visits);
        needed[t] = found || result == BoxTree::Result::Exhausted;
      }
    });
  }

  /* An exact copy's triangles are its class representative's: every island of an exact class is triangulated in
   * its faces' canonical readings (uv_inspect.cc), so they are the same triangles. Only the representative's enter
   * the tree and probe it, so a probe meets one coincident triangle per exact class, not one per copy, and the
   * copies take the representative's verdicts (step 6). */
  auto in_tree = [&](const int t) {
    const int island = in.face_island[tris[t].face];
    return needed[t] && in.island_group[island] == island;
  };
  if (cancelled(in.cancel)) {
    return visits_used.load(); /* `needed` may be partly filled. */
  }
  Vector<int> tree_tris;
  for (const int t : tris.index_range()) {
    if ((t & 4095) == 4095 && cancelled(in.cancel)) {
      return visits_used.load();
    }
    if (in_tree(t)) {
      tree_tris.append(t);
    }
  }
  if (tree_tris.is_empty() || cancelled(in.cancel)) {
    return visits_used.load();
  }
  Array<Box2> tri_boxes(tree_tris.size());
  for (const int i : tree_tris.index_range()) {
    tri_boxes[i] = box_of_points(tris[tree_tris[i]].co, 3);
  }
  const BoxTree tri_tree(tri_boxes, 0.0f, in.cancel);

  /* 6. Triangle probes: each stops at its first real overlap. A probe that runs out of budget (more triangles
   * around it than any layout of separate faces has, such as thousands of near copies stacked on one spot, each
   * compared one by one) reports its face: the safe side, stated in the contract. Exact copies do not probe: their
   * triangles are their class representative's (same canonical tessellation), so every verdict about them is the
   * representative's, and a copy's face overlaps exactly when its counterpart does (below; r14 review: thousands of
   * copies beside a dense seam each repeated their representative's search and spent the step's allowance). */
  /* A triangle of an exact copy's face paired with its counterpart (uv_inspect.cc): not searched for. */
  auto is_copy = [&](const int t) { return in.face_counterpart[tris[t].face] != -1; };
  {
    int64_t probes_num = 0;
    for (const int t : tris.index_range()) {
      probes_num += needed[t] && !is_copy(t) ? 1 : 0;
    }
    StepBudget budget(probes_num, visits_used);
    threading::parallel_for(tris.index_range(), 512, [&](const IndexRange range) {
      StepBudget::Lease lease(budget);
      if (cancelled(in.cancel)) {
        return;
      }
      for (const int t : range) {
        if (cancelled(in.cancel)) { /* Before every query: one query makes at most #StepBudget::QUERY_VISITS visits. */
          return;
        }
        const UVTri &a = tris[t];
        if (!needed[t] || is_copy(t) || flag_test(flags, a.face, UV_INSPECT_OVERLAP)) {
          continue;
        }
        const int island_a = in.face_island[a.face];
        int partner = -1;
        const uint64_t granted = lease.take();
        uint64_t visits = granted;
        const BoxTree::Result result = tri_tree.query(box_of_points(a.co, 3), 0.0f, visits, [&](const int j) {
          const int index_b = tree_tris[j];
          const UVTri &b = tris[index_b];
          /* A face's own triangles tile it, unless its ring touches itself. */
          if (a.face == b.face && (index_b == t || !in.face_nonsimple[a.face])) {
            return BoxTree::Next::Continue;
          }
          const int island_b = in.face_island[b.face];
          if (island_a != island_b && !other_stack(island_a, island_b)) {
            return BoxTree::Next::Continue; /* Within one stack: intentional. */
          }
          if (!tri_tri_overlap(a.co, b.co, in.tol)) {
            return BoxTree::Next::Continue;
          }
          partner = index_b;
          return BoxTree::Next::Stop;
        },
        [&](const Box2 &box) { return triangle_meets_box(a.co, box, in.tol); });
        lease.give_back(granted, visits);
        if (partner != -1) {
          flag_set(flags, a.face, UV_INSPECT_OVERLAP);
          flag_set(flags, tris[partner].face, UV_INSPECT_OVERLAP);
        }
        else if (result == BoxTree::Result::Exhausted) {
          flag_set(flags, a.face, UV_INSPECT_OVERLAP);
        }
      }
    });
  }
  if (cancelled(in.cancel)) {
    return visits_used.load();
  }
  /* Exact copies take their counterparts' verdicts, face by face along the verified pairing: whatever overlaps the
   * representative's face (a third island, or the representative folding onto itself) overlaps the copy's face the
   * same way, and pairs within the stack are never overlaps. */
  threading::parallel_for(IndexRange(in.face_counterpart.size()), 4096, [&](const IndexRange range) {
    if (cancelled(in.cancel)) {
      return;
    }
    for (const int f : range) {
      if ((f & 4095) == 0 && cancelled(in.cancel)) {
        return;
      }
      const int counterpart = in.face_counterpart[f];
      if (counterpart != -1 && flag_test(flags, counterpart, UV_INSPECT_OVERLAP)) {
        flag_set(flags, f, UV_INSPECT_OVERLAP);
      }
    }
  });
  return visits_used.load();
}

}  // namespace blender::geometry::uv_inspect_intern
