/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 */

#include <cfloat>
#include <cmath>

#include "BLI_array.hh"
#include "BLI_math_vector.hh"
#include "BLI_task.hh"

#include "uv_inspect_box_tree.hh"

namespace blender::geometry::uv_inspect_intern {

namespace {

/** Leaves of a subtree over `count` candidates (ranges halve until they fit a leaf). */
int leaves_of(const int count, const int leaf_size)
{
  return count <= leaf_size ? 1 : leaves_of(count / 2, leaf_size) + leaves_of(count - count / 2, leaf_size);
}

/** Builds the nodes over `order` (candidate indices) in preorder, splitting each range in place at its median
 * centre. A subtree's shape depends only on its count, so each half knows where its nodes go and large halves
 * build in parallel. */
struct Builder {
  Span<Box2> boxes; /* Grown. */
  Span<float2> centres;
  MutableSpan<int> order;
  MutableSpan<Box2> node_boxes;
  MutableSpan<int2> node_ranges; /* Leaf: (first slot, count). Inner: (right child, 0); the left child follows. */
  int leaf_size;
  const std::atomic<bool> *cancel;

  void build(const int node, const int first, const int count) const
  {
    if (cancel != nullptr && cancel->load(std::memory_order_relaxed)) {
      return; /* The tree is dropped (#BoxTree::BoxTree): a node's own work is at most a pass over its range. */
    }
    Box2 bounds = boxes[order[first]];
    float2 centre_min = centres[order[first]], centre_max = centre_min;
    for (int k = first; k < first + count; k++) {
      const Box2 &box = boxes[order[k]];
      bounds.min = math::min(bounds.min, box.min);
      bounds.max = math::max(bounds.max, box.max);
      centre_min = math::min(centre_min, centres[order[k]]);
      centre_max = math::max(centre_max, centres[order[k]]);
    }
    node_boxes[node] = bounds;
    if (count <= leaf_size) {
      node_ranges[node] = int2(first, count);
      return;
    }
    /* Split at the median centre along the axis the centres spread most on (any order when they all coincide: the
     * halves still halve the count, so the depth stays logarithmic). */
    const int axis = (centre_max.x - centre_min.x) >= (centre_max.y - centre_min.y) ? 0 : 1;
    const int half = count / 2;
    int *begin = order.data() + first;
    std::nth_element(begin, begin + half, begin + count, [&](const int a, const int b) {
      return centres[a][axis] < centres[b][axis];
    });
    const int left = node + 1;
    const int right = left + 2 * leaves_of(half, leaf_size) - 1;
    node_ranges[node] = int2(right, 0);
    if (count > 8192) {
      threading::parallel_invoke([&]() { this->build(left, first, half); },
                                 [&]() { this->build(right, first + half, count - half); });
    }
    else {
      build(left, first, half);
      build(right, first + half, count - half);
    }
  }
};

}  // namespace

BoxTree::BoxTree(const Span<Box2> boxes, const float pad, const std::atomic<bool> *cancel)
{
  const int num = int(boxes.size());
  if (num == 0) {
    return;
  }
  Array<Box2> grown(num);
  Array<float2> centres(num);
  Array<int> order(num);
  threading::parallel_for(boxes.index_range(), 4096, [&](const IndexRange range) {
    for (const int i : range) {
      grown[i] = {boxes[i].min - float2(pad), boxes[i].max + float2(pad)};
      /* Halves of each bound (their sum can overflow); a centre that is not a number sorts as zero. */
      float2 centre = 0.5f * boxes[i].min + 0.5f * boxes[i].max;
      for (int k = 0; k < 2; k++) {
        centre[k] = std::isfinite(centre[k]) ? centre[k] : 0.0f;
      }
      centres[i] = centre;
      order[i] = i;
    }
  });
  const int nodes_num = 2 * leaves_of(num, LEAF_SIZE) - 1;
  Array<Box2> node_boxes(nodes_num);
  Array<int2> node_ranges(nodes_num);
  Builder{grown, centres, order, node_boxes, node_ranges, LEAF_SIZE, cancel}.build(0, 0, num);
  if (cancel != nullptr && cancel->load(std::memory_order_relaxed)) {
    return; /* Cancelled while building, perhaps part way: left empty, so every query finds nothing at once. */
  }
  nodes_.reinitialize(nodes_num);
  boxes_.reinitialize(num);
  items_.reinitialize(num);
  threading::parallel_for(IndexRange(nodes_num), 4096, [&](const IndexRange range) {
    for (const int n : range) {
      nodes_[n] = {node_boxes[n], node_ranges[n].x, node_ranges[n].y};
    }
  });
  threading::parallel_for(IndexRange(num), 4096, [&](const IndexRange range) {
    for (const int k : range) {
      boxes_[k] = grown[order[k]];
      items_[k] = order[k];
    }
  });
}

/** Slack for a test against a box: the stored bounds were grown and rounded in float, so a box may sit a few float
 * steps inside where its exact bounds lie (r14 review: a box grown by half the gap, rounded, then tested against the
 * other half in double, could miss a pair just inside the gap). Several float steps of the largest magnitude
 * involved, which is far below any distance the inspection judges. */
static double float_slack(const double2 lo, const double2 hi, const double2 *points, const int num)
{
  double magnitude = std::max({std::abs(lo.x), std::abs(lo.y), std::abs(hi.x), std::abs(hi.y)});
  for (int k = 0; k < num; k++) {
    magnitude = std::max({magnitude, std::abs(points[k].x), std::abs(points[k].y)});
  }
  return 8.0 * double(FLT_EPSILON) * magnitude + 1e-300;
}

/** Whether the points' projections on `axis` miss the box's (centre `centre`, half sizes `half`) by more than
 * `slack` times the axis length. */
static bool separated_on(const double2 axis,
                         const double2 *points,
                         const int num,
                         const double2 centre,
                         const double2 half,
                         const double slack)
{
  double lo = DBL_MAX, hi = -DBL_MAX;
  for (int k = 0; k < num; k++) {
    const double p = axis.x * points[k].x + axis.y * points[k].y;
    lo = std::min(lo, p);
    hi = std::max(hi, p);
  }
  const double c = axis.x * centre.x + axis.y * centre.y;
  const double r = std::abs(axis.x) * half.x + std::abs(axis.y) * half.y;
  const double room = slack * (std::abs(axis.x) + std::abs(axis.y));
  return lo > c + r + room || hi < c - r - room;
}

/** Whether a convex point set (a segment or a triangle) meets the box `lo`-`hi`, within `slack`. */
static bool points_meet_box(
    const double2 *points, const int num, const double2 lo, const double2 hi, const double slack)
{
  const double2 centre = (lo + hi) * 0.5, half = (hi - lo) * 0.5;
  if (separated_on(double2(1.0, 0.0), points, num, centre, half, slack) ||
      separated_on(double2(0.0, 1.0), points, num, centre, half, slack))
  {
    return false;
  }
  for (int k = 0; k < num - (num == 2 ? 1 : 0); k++) {
    const double2 edge = points[(k + 1) % num] - points[k];
    if (separated_on(double2(-edge.y, edge.x), points, num, centre, half, slack)) {
      return false;
    }
  }
  return true;
}

bool triangle_meets_box(const float2 tri[3], const Box2 &box, const float margin)
{
  const double2 points[3] = {double2(tri[0]), double2(tri[1]), double2(tri[2])};
  const double2 lo = double2(box.min) - double(margin), hi = double2(box.max) + double(margin);
  return points_meet_box(points, 3, lo, hi, float_slack(lo, hi, points, 3));
}

bool segment_meets_box(const float2 &a, const float2 &b, const Box2 &box, const float margin)
{
  const double2 points[2] = {double2(a), double2(b)};
  const double2 lo = double2(box.min) - double(margin), hi = double2(box.max) + double(margin);
  return points_meet_box(points, 2, lo, hi, float_slack(lo, hi, points, 2));
}

static double dist_point_box(const double2 p, const double2 lo, const double2 hi)
{
  const double dx = std::max({lo.x - p.x, 0.0, p.x - hi.x});
  const double dy = std::max({lo.y - p.y, 0.0, p.y - hi.y});
  return std::sqrt(dx * dx + dy * dy);
}

static double dist_point_segment(const double2 p, const double2 a, const double2 b)
{
  const double2 ab = b - a;
  const double len_sq = ab.x * ab.x + ab.y * ab.y;
  double t = len_sq > 0.0 ? ((p.x - a.x) * ab.x + (p.y - a.y) * ab.y) / len_sq : 0.0;
  t = std::clamp(t, 0.0, 1.0);
  const double2 q = a + ab * t;
  return std::sqrt((p.x - q.x) * (p.x - q.x) + (p.y - q.y) * (p.y - q.y));
}

bool segment_within_box(
    const float2 &a, const float2 &b, const Box2 &box, const float inset, const float distance)
{
  double2 lo = double2(box.min) + double(inset), hi = double2(box.max) - double(inset);
  for (int k = 0; k < 2; k++) {
    if (lo[k] > hi[k]) {
      lo[k] = hi[k] = 0.5 * (lo[k] + hi[k]);
    }
  }
  const double2 points[2] = {double2(a), double2(b)};
  const double slack = float_slack(lo, hi, points, 2);
  if (points_meet_box(points, 2, lo, hi, slack)) {
    return true;
  }
  /* Disjoint convex sets: the closest pair has a corner of one of them. */
  const double reach = double(distance) + slack;
  if (dist_point_box(points[0], lo, hi) <= reach || dist_point_box(points[1], lo, hi) <= reach) {
    return true;
  }
  const double2 corners[4] = {lo, double2(hi.x, lo.y), hi, double2(lo.x, hi.y)};
  for (const double2 &corner : corners) {
    if (dist_point_segment(corner, points[0], points[1]) <= reach) {
      return true;
    }
  }
  return false;
}

}  // namespace blender::geometry::uv_inspect_intern
