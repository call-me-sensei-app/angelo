/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 *
 * Padding of the UV inspection: a face is too close when one of its island's boundary edges lies closer than the
 * gap to a boundary edge of another island in the same tile (the closest points of two disjoint regions are on
 * their boundaries; overlapping ones are at distance 0). Islands of one stack are never too close to each other.
 * The boundary edges are in a tree inflated by half the gap, an edge coinciding exactly with another of its stack
 * once, grouped by tile and stack: every boundary edge probes the edges of the other stacks of its tile near it and
 * stops at its first violation. Probes have a visit budget (#StepBudget) that only such edges (and the few tree nodes
 * above them) can spend: one cut short reports its face, the safe side.
 */

#include <algorithm>

#include <cstring>
#include <memory>

#include "BLI_math_vector.hh"
#include "BLI_array.hh"
#include "BLI_hash.hh"
#include "BLI_map.hh"
#include "BLI_set.hh"
#include "BLI_task.hh"

#include "GEO_uv_inspect.hh"

#include "uv_inspect_box_tree.hh"
#include "uv_inspect_intern.hh"

namespace blender::geometry::uv_inspect_intern {

void find_padding(const PaddingInput &in, MutableSpan<uint8_t> flags)
{
  if (in.gap <= 0.0f || cancelled(in.cancel)) {
    return;
  }
  const Span<UVSegment> segments = in.segments;
  if (segments.is_empty()) {
    return;
  }
  const float half_gap = in.gap * 0.5f;
  /* Every island's own boundary edges, stack copies included (a copy's edge may lie within the gap of a third island
   * where its representative's does not), once per stack: an edge coinciding exactly with one already in, of an
   * island of the same stack in the same tile, adds nothing, so a probe meets one edge per stack there, not one per
   * copy. Each face
   * still probes with its own edges. */
  struct EdgeKey {
    int stack;
    int64_t tile; /* An edge in one tile is not the same texture's edge as one in another. */
    uint32_t co[4];
    bool operator==(const EdgeKey &other) const
    {
      return stack == other.stack && tile == other.tile && std::equal(co, co + 4, other.co);
    }
    uint64_t hash() const
    {
      return get_default_hash(stack, tile, co[0], co[1], co[2], co[3]);
    }
  };
  auto edge_key = [&](const UVSegment &seg) {
    /* Either direction: the copy may walk its boundary the other way. */
    float2 a = seg.co[0], b = seg.co[1];
    if (b.x < a.x || (b.x == a.x && b.y < a.y)) {
      std::swap(a, b);
    }
    EdgeKey key;
    const int island = in.face_island[seg.face];
    key.stack = in.island_stack[island];
    key.tile = in.islands[island].tile_key;
    std::memcpy(key.co + 0, &a.x, 4);
    std::memcpy(key.co + 1, &a.y, 4);
    std::memcpy(key.co + 2, &b.x, 4);
    std::memcpy(key.co + 3, &b.y, 4);
    return key;
  };
  /* The candidate edges, grouped by tile and, within a tile, by stack: a probe looks only at the edges of other
   * stacks in its own tile, the only ones that can be too close to it, so nothing else ever spends its budget
   * (r10/r11 reviews: with a gap larger than an island, an island's own edges, or a neighbouring tile's, met every
   * probe and spent it). A tile with fewer than two stacks is not searched at all. */
  struct GroupKey {
    int64_t tile;
    int stack;
    bool operator==(const GroupKey &other) const
    {
      return tile == other.tile && stack == other.stack;
    }
    uint64_t hash() const
    {
      return get_default_hash(tile, stack);
    }
  };
  Map<GroupKey, int> group_of_key;
  Vector<GroupKey> group_keys;
  Vector<int> candidates, candidate_group;
  /* Per edge, the edge that probes for it (-1: in no texture): itself, or the first edge equal to it in its stack and
   * tile. Equal edges have equal verdicts, so an edge shared by thousands of exact copies is searched once (r14
   * review: each copy repeated its representative's search). */
  Array<int> probe_of(segments.size(), -1);
  {
    Map<EdgeKey, int> first_of_key;
    for (const int s : segments.index_range()) {
      if ((s & 4095) == 0 && cancelled(in.cancel)) {
        return;
      }
      const int island = in.face_island[segments[s].face];
      const int stack = in.island_stack[island];
      const int64_t tile = in.islands[island].tile_key;
      if (tile == NO_TILE) {
        continue; /* In no texture: never too close to anything. */
      }
      /* Only edges of a stack with copies can coincide with an edge of another island of it. */
      probe_of[s] = (stack != island || in.stack_has_copies[island]) ?
                        first_of_key.lookup_or_add(edge_key(segments[s]), s) :
                        s;
      if (probe_of[s] != s) {
        continue; /* A duplicate: neither a candidate nor a probe of its own. */
      }
      const int group = group_of_key.lookup_or_add_cb({tile, stack}, [&]() {
        group_keys.append({tile, stack});
        return int(group_keys.size()) - 1;
      });
      candidates.append(s);
      candidate_group.append(group);
    }
  }
  const int groups_num = int(group_keys.size());
  /* Groups ordered by tile: each tile's groups are a contiguous range. */
  Array<int> group_order(groups_num);
  for (const int g : IndexRange(groups_num)) {
    group_order[g] = g;
  }
  /* A total order (ties broken by index), so the polled merge sort gives the order any sort would. */
  uint64_t sort_steps = 0;
  if (!sort_polled(
          group_order.as_mutable_span(),
          [&](const int x, const int y) {
            return group_keys[x].tile != group_keys[y].tile ? group_keys[x].tile < group_keys[y].tile : x < y;
          },
          [&]() { return (++sort_steps & 1023) != 0 || !cancelled(in.cancel); }))
  {
    return;
  }
  Map<int64_t, IndexRange> tile_groups; /* Positions in `group_order`. */
  for (int i = 0; i < groups_num;) {
    int j = i;
    while (j < groups_num && group_keys[group_order[j]].tile == group_keys[group_order[i]].tile) {
      j++;
    }
    if (j - i >= 2) {
      tile_groups.add(group_keys[group_order[i]].tile, IndexRange(i, j - i));
    }
    i = j;
  }
  if (tile_groups.is_empty() || cancelled(in.cancel)) {
    return; /* Padding is between stacks of one tile. */
  }
  /* Candidates by group (counting sort), each group's box, and each group's edges in a tree of their own. */
  Array<int> group_start(groups_num + 1, 0);
  for (const int g : candidate_group) {
    group_start[g + 1]++;
  }
  for (const int g : IndexRange(groups_num)) {
    group_start[g + 1] += group_start[g];
  }
  Array<int> by_group(candidates.size());
  {
    Array<int> fill(groups_num, 0);
    for (const int i : candidates.index_range()) {
      by_group[group_start[candidate_group[i]] + fill[candidate_group[i]]++] = candidates[i];
    }
  }
  auto box_of = [&](const UVSegment &seg) {
    return Box2{math::min(seg.co[0], seg.co[1]), math::max(seg.co[0], seg.co[1])};
  };
  auto group_edges = [&](const int g) {
    return by_group.as_span().slice(group_start[g], group_start[g + 1] - group_start[g]);
  };
  Array<Box2> group_box(groups_num);
  /* A group with more edges than this searches them through a tree; smaller ones are scanned. */
  constexpr int SCAN_EDGES = 16;
  Array<std::unique_ptr<BoxTree>> group_tree(groups_num);
  threading::parallel_for(IndexRange(groups_num), 256, [&](const IndexRange range) {
    for (const int g : range) {
      if (cancelled(in.cancel)) {
        return;
      }
      const Span<int> edges = group_edges(g);
      Array<Box2> boxes(edges.size());
      for (const int i : edges.index_range()) {
        boxes[i] = box_of(segments[edges[i]]);
      }
      Box2 box = boxes[0];
      for (const Box2 &edge : boxes) {
        box.min = math::min(box.min, edge.min);
        box.max = math::max(box.max, edge.max);
      }
      group_box[g] = box;
      if (edges.size() > SCAN_EDGES && tile_groups.contains(group_keys[g].tile)) {
        group_tree[g] = std::make_unique<BoxTree>(boxes, half_gap, in.cancel);
      }
    }
  });
  if (cancelled(in.cancel)) {
    return;
  }
  /* Per searched tile, a tree of its groups' boxes. */
  Map<int64_t, std::unique_ptr<BoxTree>> tile_tree;
  for (const auto item : tile_groups.items()) {
    if (cancelled(in.cancel)) {
      return;
    }
    Array<Box2> boxes(item.value.size());
    for (const int i : item.value.index_range()) {
      boxes[i] = group_box[group_order[item.value[i]]];
    }
    tile_tree.add(item.key, std::make_unique<BoxTree>(boxes, half_gap, in.cancel));
  }
  std::atomic<uint64_t> visits_used{0};
  StepBudget budget(segments.size(), visits_used);
  Array<bool> close(segments.size(), false);
  threading::parallel_for(segments.index_range(), 512, [&](const IndexRange range) {
    StepBudget::Lease lease(budget);
    for (const int s : range) {
      if (cancelled(in.cancel)) { /* Before every probe: its queries are budgeted, so checks are bounded apart. */
        return;
      }
      const UVSegment &a = segments[s];
      const int island_a = in.face_island[a.face];
      const int64_t tile = in.islands[island_a].tile_key;
      const int own_stack = in.island_stack[island_a];
      const IndexRange *range_of_tile = probe_of[s] != s ? nullptr : tile_groups.lookup_ptr(tile);
      if (range_of_tile == nullptr) {
        continue; /* Probed for by an equal edge, or no other stack in its tile. */
      }
      const bool shared = in.island_stack[island_a] != island_a || in.stack_has_copies[island_a];
      if (!shared && flag_test(flags, a.face, UV_INSPECT_PADDING)) {
        continue; /* Already reported, and no copy waits for this verdict. */
      }
      const IndexRange groups = *range_of_tile;
      const BoxTree &groups_tree = *tile_tree.lookup(tile);
      const Box2 probe = box_of(a);
      const uint64_t granted = lease.take();
      uint64_t visits = granted;
      /* Whether an edge of another stack of this tile is closer than the gap to `a` (#segments_closer_than: the same
       * answer for an edge and its reversed copy, so equal edges can share one verdict). */
      auto too_close = [&](const int t) {
        const UVSegment &b = segments[t];
        return segments_closer_than(a.co[0], a.co[1], b.co[0], b.co[1], in.gap);
      };
      /* Boxes in the trees are grown by half the gap: the probe reaches one if it lies within the gap (Euclidean) of
       * the box's own bounds (r14 review: a rectangular margin admitted every edge of a shell diagonally farther
       * than the gap). */
      auto reaches = [&](const Box2 &box) {
        return segment_within_box(a.co[0], a.co[1], box, half_gap, in.gap);
      };
      const BoxTree::Result result = groups_tree.query(probe, half_gap, visits, [&](const int i) {
        const int g = group_order[groups[i]];
        if (group_keys[g].stack == own_stack) {
          return BoxTree::Next::Continue;
        }
        if (!group_tree[g]) {
          for (const int t : group_edges(g)) {
            if (visits == 0) {
              return BoxTree::Next::Stop; /* Cut short: reported below like a find. */
            }
            visits--;
            if (too_close(t)) {
              return BoxTree::Next::Stop;
            }
          }
          return BoxTree::Next::Continue;
        }
        const Span<int> edges = group_edges(g);
        const BoxTree::Result inner = group_tree[g]->query(
            probe,
            half_gap,
            visits,
            [&](const int k) { return too_close(edges[k]) ? BoxTree::Next::Stop : BoxTree::Next::Continue; },
            reaches);
        /* Found, or cut short (reported below like a find). */
        return inner == BoxTree::Result::Done ? BoxTree::Next::Continue : BoxTree::Next::Stop;
      },
      reaches);
      lease.give_back(granted, visits);
      /* Found, or cut short with edges of other stacks in this tile still unresolved (the safe side: reported). */
      if (result != BoxTree::Result::Done) {
        close[s] = true;
        flag_set(flags, a.face, UV_INSPECT_PADDING);
      }
    }
  });
  if (cancelled(in.cancel)) {
    return;
  }
  /* Edges probed for by an equal edge take its verdict: equal edges (same stack, tile and endpoints, either
   * direction) are equally close to everything (#segments_closer_than). Edges, not faces: an exact copy can have
   * boundary edges its representative lacks (a slit), so a face's padding is not its counterpart's. */
  threading::parallel_for(segments.index_range(), 4096, [&](const IndexRange range) {
    if (cancelled(in.cancel)) {
      return;
    }
    for (const int s : range) {
      if ((s & 4095) == 0 && cancelled(in.cancel)) {
        return;
      }
      if (probe_of[s] != -1 && probe_of[s] != s && close[probe_of[s]]) {
        flag_set(flags, segments[s].face, UV_INSPECT_PADDING);
      }
    }
  });
}

}  // namespace blender::geometry::uv_inspect_intern
