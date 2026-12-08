/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 *
 * A static tree of 2D boxes for the overlap stage whose every query has a visit budget (r9 review).
 *
 * The overlap stage asks many box queries whose callbacks reject most candidates (another stack's copy, a segment
 * farther than the tolerance, an inactive island). A tree query that counts only accepted candidates can do
 * quadratic work in total on layouts where many boxes meet, so here every node and every candidate box a query
 * looks at is one visit, and a query past its budget ends with #BoxTree::Result::Exhausted. The caller then takes
 * its conservative branch (more islands active or probed, or a face reported), never a silent one.
 *
 * Nodes split at the median centre along the axis on which the centres spread most, so the depth stays
 * logarithmic whatever the layout (nested squares included, whose boxes share one centre line).
 */

#pragma once

#include <algorithm>
#include <atomic>
#include <cstdint>

#include "BLI_array.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

namespace blender::geometry::uv_inspect_intern {

struct Box2 {
  float2 min, max;
};

/** Whether triangle `tri` meets `box` grown by `margin` on every side (separating axes: the box's two and the
 * triangle's three edge normals, in double precision with a little slack, so never false for a box it touches). */
bool triangle_meets_box(const float2 tri[3], const Box2 &box, float margin);

/** Whether segment `a`-`b` meets `box` grown by `margin` (separating axes: the box's two and the segment's normal). */
bool segment_meets_box(const float2 &a, const float2 &b, const Box2 &box, float margin);

/** Whether segment `a`-`b` lies within `distance` (Euclidean) of `box` shrunk by `inset` on every side: for a tree
 * whose boxes were grown by `inset`, whether the segment can be within `distance` of anything inside one. Never
 * false when it is (slack for the boxes' float rounding). */
bool segment_within_box(const float2 &a, const float2 &b, const Box2 &box, float inset, float distance);

class BoxTree {
 public:
  enum class Result {
    /** Every candidate meeting the query box was offered. */
    Done,
    /** The callback asked to stop. */
    Stopped,
    /** The budget ran out first: some candidates were never offered. */
    Exhausted,
  };

  /** Callback answers. */
  enum class Next { Continue, Stop };

  /** A tree of `boxes`, each grown by `pad` on every side; a candidate's index is its position in `boxes`. Building
   * checks `cancel` at every node; a cancelled tree is empty (the caller's result is cancelled and never read). */
  BoxTree(Span<Box2> boxes, float pad, const std::atomic<bool> *cancel = nullptr);

  bool is_empty() const
  {
    return nodes_.is_empty();
  }

  /**
   * Offers `fn` every candidate whose (grown) box meets `query` grown by `pad`, until `fn` returns #Next::Stop
   * or `budget` visits (nodes entered and candidate boxes tested) are spent. `budget` is decreased by the visits
   * made, so one budget can span several queries.
   */
  template<typename Fn> Result query(const Box2 &query, const float pad, uint64_t &budget, Fn &&fn) const
  {
    return this->query(query, pad, budget, fn, [](const Box2 & /*box*/) { return true; });
  }

  /**
   * As above, and a node or candidate is entered only if `reaches` its (grown) box: a test of the probe's own shape
   * (#triangle_meets_box, #segment_meets_box), so a search follows the shape, not its bounding box (r13 review: a
   * large diagonal face's box covered a dense grid it never comes near, and its search spent its budget there).
   * `reaches` must be conservative: true for every box holding a candidate the search must offer.
   */
  template<typename Fn, typename Reaches>
  Result query(const Box2 &query, const float pad, uint64_t &budget, Fn &&fn, Reaches &&reaches) const
  {
    if (nodes_.is_empty()) {
      return Result::Done;
    }
    const float2 qmin = query.min - float2(pad), qmax = query.max + float2(pad);
    int stack[STACK_SIZE];
    int top = 0;
    stack[top++] = 0;
    while (top > 0) {
      if (budget == 0) {
        return Result::Exhausted;
      }
      budget--;
      const int index = stack[--top];
      const Node &node = nodes_[index];
      if (!meets(node.box, qmin, qmax) || !reaches(node.box)) {
        continue;
      }
      if (node.count > 0) {
        for (int k = node.first; k < node.first + node.count; k++) {
          if (budget == 0) {
            return Result::Exhausted;
          }
          budget--;
          if (meets(boxes_[k], qmin, qmax) && reaches(boxes_[k]) && fn(items_[k]) == Next::Stop) {
            return Result::Stopped;
          }
        }
        continue;
      }
      stack[top++] = node.first; /* The right child. */
      stack[top++] = index + 1;  /* The left one, which follows its parent. */
    }
    return Result::Done;
  }

 private:
  /** Median splits bound the depth by log2 of the count: 64 levels hold any count an `int` indexes. */
  static constexpr int STACK_SIZE = 72;
  static constexpr int LEAF_SIZE = 4;

  struct Node {
    Box2 box;
    /** A leaf: its first candidate slot (`count` > 0). An inner node: its right child (the left one follows the
     * node, in preorder). */
    int first;
    int count;
  };

  static bool meets(const Box2 &box, const float2 &qmin, const float2 &qmax)
  {
    return box.min.x <= qmax.x && box.max.x >= qmin.x && box.min.y <= qmax.y && box.max.y >= qmin.y;
  }

  Array<Node> nodes_;
  /** Per slot: the candidate's grown box and its index, in tree order. */
  Array<Box2> boxes_;
  Array<int> items_;
};

/** The visits a step's tree queries may make (#BoxTree::query). Every query may make #FLOOR_VISITS of its own,
 * whatever other queries did, so one crowded region never cuts short a search elsewhere that needs no more than that
 * (past it, searches share the allowance; r12 review: a shared
 * allowance drained by one UDIM tile made searches in another start with nothing and report their faces). A query
 * that needs more draws on the step's shared allowance, #VISITS_PER_QUERY per query plus 2^24, up to #QUERY_VISITS
 * in all. So a query is cut short only when its own neighbourhood needs more than its floor and the allowance is
 * spent, and a step makes at most #FLOOR_VISITS per query plus its allowance. An ordinary query makes a few dozen.
 * Threads draw on the allowance in blocks through a #Lease, so queries rarely touch the shared count. */
class StepBudget {
 public:
  static constexpr int64_t FLOOR_VISITS = 1024;
  static constexpr int64_t QUERY_VISITS = int64_t(1) << 16;
  static constexpr int64_t VISITS_PER_QUERY = 1024;
  static constexpr int64_t BLOCK = int64_t(1) << 18;

  /** `used` adds up the visits made (a diagnostic of the whole stage). */
  StepBudget(const int64_t queries, std::atomic<uint64_t> &used)
      : left_(VISITS_PER_QUERY * queries + (int64_t(1) << 24)), used_(used)
  {
  }

  /** One thread's share, returned to the step when the lease ends. */
  class Lease {
   public:
    explicit Lease(StepBudget &step) : step_(step) {}
    ~Lease()
    {
      step_.left_.fetch_add(held_, std::memory_order_relaxed);
      step_.used_.fetch_add(used_, std::memory_order_relaxed);
    }
    Lease(const Lease &) = delete;
    Lease &operator=(const Lease &) = delete;

    /** The visits one query may make: its floor, plus what the shared allowance still has (up to the cap). */
    uint64_t take()
    {
      if (held_ < QUERY_VISITS - FLOOR_VISITS && !dry_) {
        const int64_t before = step_.left_.fetch_sub(BLOCK, std::memory_order_relaxed);
        const int64_t got = std::clamp<int64_t>(before, 0, BLOCK);
        if (got < BLOCK) {
          step_.left_.fetch_add(BLOCK - got, std::memory_order_relaxed);
          dry_ = true;
        }
        held_ += got;
      }
      return uint64_t(FLOOR_VISITS + std::min(held_, QUERY_VISITS - FLOOR_VISITS));
    }
    /** Settles a query given `granted` visits that left `unused` of them: what it spent past its floor came from
     * the allowance. */
    void give_back(const uint64_t granted, const uint64_t unused)
    {
      const int64_t spent = int64_t(granted - unused);
      held_ -= std::max<int64_t>(0, spent - FLOOR_VISITS);
      used_ += uint64_t(spent);
    }

   private:
    StepBudget &step_;
    int64_t held_ = 0;
    uint64_t used_ = 0;
    bool dry_ = false;
  };

 private:
  std::atomic<int64_t> left_;
  std::atomic<uint64_t> &used_;
};

}  // namespace blender::geometry::uv_inspect_intern
