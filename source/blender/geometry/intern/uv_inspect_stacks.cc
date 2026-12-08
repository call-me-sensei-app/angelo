/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 *
 * Stacks of the UV inspection: islands lying exactly on another one are intentional (Angelo's UV Layout stacks
 * congruent and mirrored parts), so overlaps and padding within a stack are not reported.
 *
 * Exact copies first: islands with the same face count and signature (the sum of their faces' ring hashes) whose
 * faces are equal rings (any start, either direction; paired through a ring hash, compared in canonical readings)
 * form *exact classes*, independent of the order faces or islands come
 * in. Then whole classes join stacks: statistics (face count, centroid, box, area) only nominate, and a candidate
 * class joins a stack representative only if every face coincides, corner for corner, with its own face of the
 * representative within half the tolerance, which is the overlap stage's own: any two islands of a stack then
 * coincide within the tolerance of each other (the corner pairings compose through the representative), so the
 * overlaps the stack leaves unreported are below it for every pair, not only for pairs with the representative
 * (r9 review: two copies on either side of it differ by twice its admission; equal corner sets with different faces
 * are different shapes). Faces are paired by a matching that finds a pairing whenever one exists, within a bounded
 * candidate budget. Classes are compared with representatives only, so a chain of near copies cannot carry a stack
 * beyond the tolerance. In the overlap stage a
 * class's first island stands for the class (same coverage); any other copy keeps its own geometry there (it can
 * overlap a third island where its representative does not).
 */

#include <algorithm>
#include <array>
#include <cfloat>
#include <cmath>
#include <cstring>
#include <memory>

#include "BLI_hash.hh"
#include "BLI_map.hh"

#include "uv_inspect_intern.hh"

namespace blender::geometry::uv_inspect_intern {

static bool nominated(const IslandStats &a, const IslandStats &b, const double tol)
{
  if (a.faces != b.faces) {
    return false;
  }
  const double pos_tol = 2.0 * tol + 1e-12;
  if (std::abs(a.centroid.x - b.centroid.x) > pos_tol || std::abs(a.centroid.y - b.centroid.y) > pos_tol) {
    return false;
  }
  for (int k = 0; k < 2; k++) {
    if (std::abs(a.min[k] - b.min[k]) > pos_tol || std::abs(a.max[k] - b.max[k]) > pos_tol) {
      return false;
    }
  }
  const double size = std::max(double(a.max.x - a.min.x), double(a.max.y - a.min.y));
  return std::abs(a.area - b.area) <= 16.0 * tol * size + 1e-12;
}

/** Whether two UV positions coincide for joining a stack: exactly, or within half of `tol` along each axis, or of
 * the rounding of the two coordinates on that axis if that is more (two float steps at them: a moved copy carries
 * their rounding, and a pair far out on V must not stack more loosely along U). Half, so that two positions each
 * within it of a third are within the whole of each other (a stack's members are compared with its representative
 * only). */
static bool uv_coincide(const float2 &p, const float2 &q, const float tol, const bool exact)
{
  if (exact) {
    return p == q;
  }
  const float tx = 0.5f * std::max(tol, 2.0f * FLT_EPSILON * std::max(std::abs(p.x), std::abs(q.x)));
  const float ty = 0.5f * std::max(tol, 2.0f * FLT_EPSILON * std::max(std::abs(p.y), std::abs(q.y)));
  return std::abs(p.x - q.x) <= tx && std::abs(p.y - q.y) <= ty;
}

/** Work done by one comparison, counted so long scans poll `cancel` every #POLL_EVERY steps. */
struct Work {
  const std::atomic<bool> *cancel;
  uint64_t steps = 0;
  /** The budget of the comparison or stage running: steps past this end it. A comparison narrows it for its own
   * duration (#BudgetScope) and the stage's budget applies again after it. */
  uint64_t limit = UINT64_MAX;
  bool stop = false;

  bool over() const
  {
    return steps > limit;
  }
  /** One more step; true once past the budget or cancelled (cancellation stays). */
  bool step()
  {
    ++steps;
    if (!stop && (steps & 4095) == 0) {
      stop = cancelled(cancel);
    }
    return stop || over();
  }
};

/** Narrows `work`'s budget to `budget` more steps (never past the enclosing one) until the scope ends. */
struct BudgetScope {
  Work &work;
  uint64_t outer;
  BudgetScope(Work &work, const uint64_t budget) : work(work), outer(work.limit)
  {
    work.limit = std::min(outer, work.steps + budget);
  }
  ~BudgetScope()
  {
    work.limit = outer;
  }
  BudgetScope(const BudgetScope &) = delete;
  BudgetScope &operator=(const BudgetScope &) = delete;
};

/** Whether two faces' UV rings coincide (#uv_coincide), corner for corner, from some start in either direction
 * (a mirrored copy walks its ring the other way). The ring is walked one corner at a time with explicit
 * wrapping, so no index arithmetic grows with the ring; every corner compared is a step of `work`. */
static bool rings_coincide(
    const Span<float2> a, const Span<float2> b, const float tol, const bool exact, Work &work)
{
  const int n = int(a.size());
  if (n != int(b.size())) {
    return false;
  }
  for (const int shift : IndexRange(n)) {
    if (work.step()) {
      return false;
    }
    if (!uv_coincide(a[0], b[shift], tol, exact)) {
      continue;
    }
    for (const bool forward : {true, false}) {
      bool all = true;
      int j = shift;
      for (int i = 1; i < n && all; i++) {
        if (work.step()) {
          return false;
        }
        j = forward ? (j + 1 == n ? 0 : j + 1) : (j == 0 ? n - 1 : j - 1);
        all = uv_coincide(a[i], b[j], tol, exact);
      }
      if (all) {
        return true;
      }
    }
  }
  return false;
}

static uint64_t uv_hash(const float2 &uv)
{
  /* + 0.0f: -0.0 becomes +0.0, so values that compare equal hash equally. */
  const float ux = uv.x + 0.0f, uy = uv.y + 0.0f;
  uint32_t x, y;
  std::memcpy(&x, &ux, 4);
  std::memcpy(&y, &uy, 4);
  uint64_t h = (uint64_t(x) << 32 | y) * 0x9E3779B97F4A7C15ull;
  return h ^ (h >> 29);
}

static bool uv_less(const float2 &a, const float2 &b)
{
  return a.x < b.x || (a.x == b.x && a.y < b.y);
}

/** Where a ring's lexicographically least rotation starts, reading it forwards (`forward`) or backwards from corner 0
 * (Booth's algorithm: linear, also when corners repeat). `failure` is scratch of twice the ring's size. */
static int least_rotation(const Span<float2> ring, const bool forward, MutableSpan<int> failure)
{
  const int n = int(ring.size());
  auto at = [&](const int i) -> const float2 & {
    const int r = i % n;
    return forward ? ring[r] : ring[r == 0 ? 0 : n - r];
  };
  failure.fill(-1);
  int k = 0;
  for (int j = 1; j < 2 * n; j++) {
    const float2 &sj = at(j);
    int i = failure[j - k - 1];
    while (i != -1 && sj != at(k + i + 1)) {
      if (uv_less(sj, at(k + i + 1))) {
        k = j - i - 1;
      }
      i = failure[i];
    }
    if (sj != at(k + i + 1)) { /* i == -1 */
      if (uv_less(sj, at(k))) {
        k = j;
      }
      failure[j - k] = -1;
    }
    else {
      failure[j - k] = i + 1;
    }
  }
  return k % n;
}

CanonicalRing canonical_ring(const Span<float2> ring, Vector<int> &scratch)
{
  const int n = int(ring.size());
  scratch.resize(2 * n);
  const CanonicalRing fwd{least_rotation(ring, true, scratch), true};
  const CanonicalRing bwd{least_rotation(ring, false, scratch), false};
  for (int t = 0; t < n; t++) {
    const float2 &a = canonical_at(ring, fwd, t), &b = canonical_at(ring, bwd, t);
    if (a != b) {
      return uv_less(b, a) ? bwd : fwd;
    }
  }
  return fwd;
}

/** A hash of a UV ring's canonical reading: equal rings (any start, either direction) hash equally, and different
 * walks over the same corners (a retraced excursion moved elsewhere) read differently. */
static uint64_t canonical_hash(const Span<float2> ring, const CanonicalRing &c)
{
  uint64_t h = uint64_t(ring.size()) * 0xC2B2AE3D27D4EB4Full;
  for (const int t : ring.index_range()) {
    h = (h ^ uv_hash(canonical_at(ring, c, t))) * 0x100000001B3ull + 0x9E3779B97F4A7C15ull;
  }
  return h ^ (h >> 31);
}

uint64_t ring_hash(const Span<float2> ring, Vector<int> &scratch)
{
  return canonical_hash(ring, canonical_ring(ring, scratch));
}

/** One island's faces: their corner UVs in ring order, face `i` at `uvs[offsets[i]..offsets[i + 1]]`, each face's
 * box cells and a map from box cell and size to faces (near matching), and each face's canonical reading with a map
 * from its hash to faces (exact matching). */
struct IslandFaces {
  Vector<float2> uvs;
  Vector<int> offsets;
  /** False when reading or indexing stopped early (cancelled, or the stage's budget spent): such an island is never
   * compared, so it stays alone and its overlaps are reported. */
  bool complete = true;
  /** Per face: its box's corners, as cells of the near-matching index. */
  Vector<std::array<int64_t, 4>> box_cells;
  Vector<CanonicalRing> canonical;
  Map<uint64_t, Vector<int>> cells;
  Map<uint64_t, Vector<int>> by_ring;

  int faces_num() const
  {
    return int(offsets.size()) - 1;
  }
  Span<float2> face(const int i) const
  {
    return uvs.as_span().slice(offsets[i], offsets[i + 1] - offsets[i]);
  }
};

/** A cell of the near-matching index: faces with `corners` corners whose box corners lie in these cells (only faces
 * of equal size can coincide, and coinciding faces have boxes within the tolerance of each other). */
static uint64_t cell_hash(const std::array<int64_t, 4> &box, const int64_t corners)
{
  return get_default_hash(box[0], box[1], box[2], box[3], corners);
}

/** A finite cell index for a coordinate (non-finite coordinates never reach here: their faces are left out). */
static int64_t cell_of(const double value, const double cell)
{
  const double scaled = std::floor(value / cell);
  return int64_t(std::clamp(scaled, -4.0e18, 4.0e18));
}

/** Whether face `j` of `a` and face `i` of `b` are equal rings (any start, either direction): their canonical
 * readings match corner for corner. Linear in the ring. */
static bool canonical_equal(const IslandFaces &a, const int j, const IslandFaces &b, const int i, Work &work)
{
  const Span<float2> ra = a.face(j), rb = b.face(i);
  if (ra.size() != rb.size()) {
    return false;
  }
  for (const int t : ra.index_range()) {
    if (work.step()) {
      return false;
    }
    if (canonical_at(ra, a.canonical[j], t) != canonical_at(rb, b.canonical[i], t)) {
      return false;
    }
  }
  return true;
}

/** Whether every face of `b` equals (as a ring, any start, either direction) its own face of `a`, each face of `a`
 * used once. Equal rings are interchangeable, so each face takes the next free equal face of its hash bucket: linear
 * in the faces, even when thousands of them are equal. A hash collision can pin a bucket's cursor behind an unequal
 * ring and make later lookups rescan (r8 review), so the comparison has a budget of 64 steps per corner of the two
 * islands plus 65536: past it the islands are not an exact class (each can still join a stack by near matching,
 * else its overlaps are reported). Same face counts. */
static bool exact_faces_coincide(const IslandFaces &a, const IslandFaces &b, Work &work)
{
  if (!a.complete || !b.complete) {
    return false;
  }
  const BudgetScope scope(work, 64 * uint64_t(a.uvs.size() + b.uvs.size()) + 65536);
  Map<uint64_t, int> cursor; /* Per bucket: faces before this index are taken or unequal to the last asked. */
  Array<bool> taken(a.faces_num(), false);
  for (const int i : IndexRange(b.faces_num())) {
    const Span<float2> ring = b.face(i);
    const uint64_t hash = canonical_hash(ring, b.canonical[i]);
    const Vector<int> *bucket = a.by_ring.lookup_ptr(hash);
    if (bucket == nullptr) {
      return false;
    }
    int &next = cursor.lookup_or_add(hash, 0);
    bool found = false;
    /* Free faces equal to this ring come first in the bucket's remaining part unless a collision interleaves an
     * unequal one: those are skipped without moving the cursor past free equal faces. */
    for (int k = next; k < bucket->size(); k++) {
      if (work.step()) {
        return false;
      }
      const int j = (*bucket)[k];
      if (taken[j]) {
        if (k == next) {
          next++;
        }
        continue;
      }
      if (canonical_equal(a, j, b, i, work)) {
        taken[j] = true;
        if (k == next) {
          next++;
        }
        found = true;
        break;
      }
    }
    if (!found) {
      return false;
    }
  }
  return true;
}

/** Whether every face of `b` coincides within the tolerance (#rings_coincide) with its own face of `a`, each face
 * of `a` used once. Candidates are the faces of `a` of the same size whose box corners lie in the cells next to the
 * face's (cells at least twice the coincidence tolerance, which bounds how far coinciding boxes differ). A face may
 * match several, so the pairing is a bipartite matching grown one face at a time along breadth-first augmenting
 * paths: a pairing is found whenever one exists, whatever order the faces come in, within a budget per island pair: at most 16 stored candidates per face plus
 * 4096 in all, and at most 64 steps (candidates tried, corners compared, search steps) per corner of the two islands
 * plus 65536. A pair that needs more (thousands of faces stacked on one spot within the tolerance) is not matched,
 * and its copies are reported as overlapping rather than spend unbounded time or memory. Same face counts. */
static bool near_faces_coincide(
    const IslandFaces &a, const IslandFaces &b, const float tol, Work &work)
{
  if (!a.complete || !b.complete) {
    return false;
  }
  const int faces_num = b.faces_num();
  /* Stored candidates and work (candidates tried, corners compared, search steps) are both bounded per pair. */
  const int64_t budget = 16 * int64_t(faces_num) + 4096;
  const uint64_t work_budget = 64 * uint64_t(a.uvs.size() + b.uvs.size()) + 65536;
  /* Every step below (each corner compared inside #rings_coincide included) counts against it, within the stage's
   * own budget (#find_stacks). */
  const BudgetScope scope(work, work_budget);
  auto over_budget = [&]() { return work.over(); };
  int64_t listed = 0;
  /* Candidates per face of `b`, grown face by face as they are found: storage follows the work done, so a pair
   * rejected at its first face costs that face only (r9 review: per-face storage set up front made rejected pairs
   * cost every face). */
  Vector<int> options_flat;
  Vector<int> option_starts = {0};
  auto options = [&](const int i) {
    return options_flat.as_span().slice(option_starts[i], option_starts[i + 1] - option_starts[i]);
  };
  for (const int i : IndexRange(faces_num)) {
    const Span<float2> ring = b.face(i);
    const std::array<int64_t, 4> &box = b.box_cells[i];
    /* The 3^4 neighbouring cells of the face's box corners, each lookup a step. */
    for (int neighbour = 0; neighbour < 81; neighbour++) {
      if (work.step()) {
        return false;
      }
      std::array<int64_t, 4> near_box = box;
      for (int k = 0, rest = neighbour; k < 4; k++, rest /= 3) {
        near_box[k] += rest % 3 - 1;
      }
      {
        const Vector<int> *faces = a.cells.lookup_ptr(cell_hash(near_box, ring.size()));
        if (faces == nullptr) {
          continue;
        }
        for (const int j : *faces) {
          if (work.step() || over_budget()) {
            return false;
          }
          if (rings_coincide(a.face(j), ring, tol, false, work)) {
            if (++listed > budget) {
              return false;
            }
            options_flat.append(j);
          }
          if (work.stop || over_budget()) {
            return false;
          }
        }
      }
    }
    option_starts.append(int(options_flat.size()));
    if (options(i).is_empty()) {
      return false;
    }
  }
  Array<int> match_of_a(a.faces_num(), -1);
  Array<int> seen(a.faces_num(), -1); /* The search that last reached a face of `a`. */
  Array<int> came_from(a.faces_num(), -1);
  Vector<int> queue;
  for (const int start : IndexRange(faces_num)) {
    /* Breadth first from `start` over faces of `a`: reach a free one, then flip the path back to `start`. */
    queue.clear();
    int free = -1;
    for (const int j : options(start)) {
      if (work.step()) {
        return false;
      }
      if (seen[j] != start) {
        seen[j] = start;
        came_from[j] = -1;
        queue.append(j);
      }
    }
    for (int q = 0; q < queue.size() && free == -1; q++) {
      const int j = queue[q];
      if (match_of_a[j] == -1) {
        free = j;
        break;
      }
      for (const int k : options(match_of_a[j])) {
        if (work.step() || over_budget()) {
          return false;
        }
        if (seen[k] != start) {
          seen[k] = start;
          came_from[k] = j;
          queue.append(k);
        }
      }
    }
    if (free == -1) {
      return false;
    }
    /* Flip: each face of `a` on the path takes the face of `b` its predecessor held. */
    for (int j = free; j != -1;) {
      if (work.step()) {
        return false;
      }
      const int previous = came_from[j];
      match_of_a[j] = previous == -1 ? start : match_of_a[previous];
      j = previous;
    }
  }
  return true;
}

Array<int> find_stacks(const Span<IslandStats> islands,
                       const FunctionRef<void(int island, Vector<float2> &r_uvs, Vector<int> &r_offsets)>
                           island_faces,
                       const FunctionRef<uint64_t(int island)> island_signature,
                       const float tol,
                       const float nominate_tol,
                       const std::atomic<bool> *cancel,
                       int &r_stacked,
                       Array<int> &r_exact_of,
                       uint64_t &r_steps)
{
  const int islands_num = islands.size();
  Array<int> rep_of(islands_num, -1);
  r_exact_of = Array<int>(islands_num, -1);
  r_stacked = 0;
  if (islands_num == 0) {
    return rep_of;
  }
  /* Nominated pairs lie within 2 tol in centroid x: sort by (faces, x cell, y) with cells of 4 tol, and compare an
   * island with the islands after it in its cell and in the next one, within the cell size in y. */
  const double cell = 4.0 * double(nominate_tol) + 1e-12;
  struct Key {
    int faces;
    int64_t cell_x;
    double y;
    int island;
  };
  Array<Key> keys(islands_num);
  for (const int i : IndexRange(islands_num)) {
    if ((i & 4095) == 4095 && cancelled(cancel)) {
      return rep_of;
    }
    keys[i] = {islands[i].faces, cell_of(islands[i].centroid.x, cell), islands[i].centroid.y, i};
  }
  auto less = [](const Key &a, const Key &b) {
    if (a.faces != b.faces) {
      return a.faces < b.faces;
    }
    if (a.cell_x != b.cell_x) {
      return a.cell_x < b.cell_x;
    }
    return a.y < b.y;
  };
  std::sort(keys.begin(), keys.end(), less);
  if (cancelled(cancel)) {
    return rep_of;
  }

  /* Faces, read for a candidate's islands only (a stable home per island). */
  Array<std::unique_ptr<IslandFaces>> faces_of(islands_num);
  const double cell_size = 2.0 * double(nominate_tol) + 1e-12;
  Work work{cancel};
  /* Every return below reports the work done. */
  struct Report {
    const Work &work;
    uint64_t &steps;
    ~Report()
    {
      steps = work.steps;
    }
  } report{work, r_steps};
  Vector<int> scratch;
  auto faces = [&](const int island) -> const IslandFaces & {
    if (!faces_of[island]) {
      auto made = std::make_unique<IslandFaces>();
      island_faces(island, made->uvs, made->offsets);
      made->offsets.append(int(made->uvs.size()));
      if (cancelled(cancel)) {
        /* Reading may have stopped part way: the faces are partial. */
        work.stop = true;
      }
      const int faces_num = made->faces_num();
      for (const int i : IndexRange(faces_num)) {
        float2 lo(FLT_MAX), hi(-FLT_MAX);
        bool spent = work.stop || work.over();
        for (const float2 &uv : made->face(i)) {
          if (spent) {
            break;
          }
          spent = work.step(); /* Polls cancellation while a large island is indexed. */
          lo = math::min(lo, uv);
          hi = math::max(hi, uv);
        }
        if (spent) {
          /* Cancelled or out of budget: keep the faces indexed so far (consistent) and never compare the island. */
          made->offsets.resize(i + 1);
          made->complete = false;
          break;
        }
        const std::array<int64_t, 4> box = {
            cell_of(lo.x, cell_size), cell_of(lo.y, cell_size), cell_of(hi.x, cell_size), cell_of(hi.y, cell_size)};
        made->box_cells.append(box);
        made->cells.lookup_or_add_default(cell_hash(box, made->face(i).size())).append(i);
        const CanonicalRing canonical = canonical_ring(made->face(i), scratch);
        made->canonical.append(canonical);
        made->by_ring.lookup_or_add_default(canonical_hash(made->face(i), canonical)).append(i);
      }
      faces_of[island] = std::move(made);
    }
    return *faces_of[island];
  };
  /* Every nominated candidate of the island at `oi`: the islands after it in its cell, and in the next cell within
   * the cell size in y. `visit` returns false to stop (cancelled). */
  auto for_candidates = [&](const int oi, const FunctionRef<bool(int island)> visit) -> bool {
    const Key &a = keys[oi];
    for (int oj = oi + 1; oj < islands_num; oj++) {
      if ((oj & 255) == 0 && cancelled(cancel)) {
        return false;
      }
      const Key &b = keys[oj];
      if (b.faces != a.faces || b.cell_x != a.cell_x || b.y - a.y > cell) {
        break;
      }
      if (!visit(b.island)) {
        return false;
      }
    }
    const Key probe{a.faces, a.cell_x + 1, a.y - cell, -1};
    int visited = 0;
    for (const Key *b = std::lower_bound(keys.begin(), keys.end(), probe, less); b != keys.end(); ++b) {
      if ((++visited & 255) == 0 && cancelled(cancel)) {
        return false;
      }
      if (b->faces != a.faces || b->cell_x != a.cell_x + 1 || b->y - a.y > cell) {
        break;
      }
      if (!visit(b->island)) {
        return false;
      }
    }
    return !cancelled(cancel);
  };

  /* 1. Exact classes first: equal rings are interchangeable, so the classes do not depend on the order islands are
   * met in, and an approximate match below can never split one. Exact copies have the same face count and the same
   * signature (the sum of their faces' #ring_hash, independent of face order, ring start and direction), so those
   * (not the area centroid, which rounding moves on a ring of almost no area, nor the box, which unrelated islands
   * share) find each other's class; equality is then verified face by face. Distinct classes share a signature only
   * on a hash collision: an island is compared with at most #MAX_CLASSES_PER_SIGNATURE of them, past that it stays
   * a class of its own (it can still join a stack below). */
  constexpr int MAX_CLASSES_PER_SIGNATURE = 16;
  /* Exact copies also share their box bit for bit: an island alone with its face count and box has none, and its
   * signature is never computed (most islands of most layouts). */
  struct BoxKey {
    int faces;
    uint32_t bits[4];
    bool operator==(const BoxKey &other) const
    {
      return faces == other.faces && std::equal(bits, bits + 4, other.bits);
    }
    uint64_t hash() const
    {
      return get_default_hash(faces, bits[0], bits[1], bits[2], bits[3]);
    }
  };
  auto box_key = [&](const int island) {
    BoxKey key;
    key.faces = islands[island].faces;
    /* + 0.0f: -0.0 becomes +0.0 (copies may meet the signed zeros of one corner in either order). */
    const float box[4] = {islands[island].min.x + 0.0f,
                          islands[island].min.y + 0.0f,
                          islands[island].max.x + 0.0f,
                          islands[island].max.y + 0.0f};
    std::memcpy(key.bits, box, 16);
    return key;
  };
  Map<BoxKey, int> box_count;
  for (const int island : IndexRange(islands_num)) {
    if ((island & 4095) == 4095 && cancelled(cancel)) {
      return rep_of;
    }
    box_count.lookup_or_add(box_key(island), 0)++;
  }
  Map<std::pair<int, uint64_t>, Vector<int>> classes_by_signature;
  for (const int oi : keys.index_range()) {
    if ((oi & 255) == 0 && cancelled(cancel)) {
      return rep_of;
    }
    const int island = keys[oi].island;
    if (box_count.lookup(box_key(island)) == 1) {
      r_exact_of[island] = island;
      continue;
    }
    const uint64_t signature = island_signature(island);
    if (cancelled(cancel)) {
      return rep_of; /* The signature may be partial. */
    }
    Vector<int> &classes = classes_by_signature.lookup_or_add_default({islands[island].faces, signature});
    r_exact_of[island] = island;
    for (const int rep : classes) {
      const IslandFaces &rep_faces = faces(rep);
      if (work.stop) {
        return rep_of;
      }
      if (exact_faces_coincide(rep_faces, faces(island), work)) {
        r_exact_of[island] = rep;
        break;
      }
      if (work.stop) {
        return rep_of;
      }
    }
    if (r_exact_of[island] == island && classes.size() < MAX_CLASSES_PER_SIGNATURE) {
      classes.append(island);
    }
  }
  /* 2. Whole classes join a stack: a class's first island is compared with stack representatives only. Candidates
   * share a centroid window, which unrelated islands can fill (100,000 concentric squares, r8 review), so the stage
   * has one budget: every candidate visited and every step of every comparison counts, 256 per face of all islands
   * plus 2^22. An ordinary layout uses a small part of it (a near copy matches in a few steps per corner). Past it no
   * further island joins a stack: islands not yet verified stay alone and their overlaps are reported (fail safe). */
  int64_t faces_total = 0;
  for (const IslandStats &island : islands) {
    faces_total += island.faces;
  }
  work.limit = work.steps + 256 * uint64_t(faces_total) + (uint64_t(1) << 22);
  bool exhausted = false;
  for (const int oi : keys.index_range()) {
    const int island = keys[oi].island;
    if (r_exact_of[island] != island || rep_of[island] != -1) {
      continue;
    }
    rep_of[island] = island;
    if (exhausted) {
      continue;
    }
    const bool done = for_candidates(oi, [&](const int other) {
      if (work.step()) {
        return false; /* Cancelled, or the stage's budget is spent. */
      }
      if (r_exact_of[other] == other && rep_of[other] == -1 &&
          nominated(islands[island], islands[other], nominate_tol))
      {
        /* Each island is read before the next one only if nothing stopped. */
        const IslandFaces &island_faces_read = faces(island);
        if (!work.stop && !work.over() &&
            near_faces_coincide(island_faces_read, faces(other), tol, work))
        {
          rep_of[other] = island;
        }
      }
      return !work.stop && !work.over();
    });
    if (work.stop || (!done && cancelled(cancel))) {
      return rep_of;
    }
    exhausted = work.over();
  }
  work.limit = UINT64_MAX;
  for (const int i : IndexRange(islands_num)) {
    rep_of[i] = rep_of[r_exact_of[i]];
  }

  Array<int> stack_size(islands_num, 0);
  for (const int i : IndexRange(islands_num)) {
    stack_size[rep_of[i]]++;
  }
  for (const int i : IndexRange(islands_num)) {
    r_stacked += stack_size[rep_of[i]] > 1 ? 1 : 0;
  }
  return rep_of;
}

}  // namespace blender::geometry::uv_inspect_intern
