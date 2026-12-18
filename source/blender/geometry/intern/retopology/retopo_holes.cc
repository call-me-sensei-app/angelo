/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 *
 * Closing the holes the finished mesh has where its input has none. See `retopo_extract.hh`.
 *
 * A border of the result is either the input's own border, followed, or a hole: a lost face next
 * to a border, the notch a symmetry seam leaves when one half's border row dips, a gap where the
 * extraction refused a cycle. A border loop is the input's when most of its vertices lie within an
 * output edge of an input border loop the output can show (at least four edges around, or three
 * edges around a tube/arch mouth whose rim faces stand perpendicular to the opening); any other
 * loop is a hole. A loop through a vertex where two border loops touch is split into simple cycles
 * first.
 */

#include <algorithm>
#include <cmath>
#include <unordered_map>

#include "retopo_edges.hh"
#include "retopo_extract.hh"

namespace blender::geometry::retopo {

/** The longest hole closed (in edges). Longer border loops of a closed input outline a part
 * thinner than the output face that the lattice dropped (a strut of a CT-scanned bone); a cap that
 * large would stand far from the surface it replaces. */
static constexpr int MAX_HOLE = 48;
/** A result vertex within this share of the output edge of an input border lies on that border:
 * the result's border follows the input's to within an edge, coarser than it. */
static constexpr double BORDER_DISTANCE_OF_EDGE = 1.0;
/** An input border loop shorter than this many output edges is an opening below the output scale
 * (a quad mesh's smallest hole, one lost quad, has four edges): the result may close it, as it
 * closes any other structure smaller than a face (2026-11-18: a spinning wheel's 50 openings 1.5
 * to 3.6 edges around). */
static constexpr double MIN_BORDER_OF_EDGE = 4.0;
/** Narrower open rims (thin open tubes, open arch mouths) whose surrounding rim faces stand
 * perpendicular to the opening plane are kept open down to three local edges around. */
static constexpr double MIN_THIN_BORDER_OF_EDGE = 3.0;
/** Maximum 3D DDA voxel steps for one border segment before placing it in the fallback list. */
static constexpr int MAX_DDA_STEPS_PER_SEGMENT = 2048;
/** Total grid-entry budget across all border segments to bound memory on adversarial inputs. */
static constexpr size_t MAX_BORDER_GRID_ENTRIES = 2'000'000;

namespace {

/** The input's border loops, as edges in a uniform grid (indexed via 3D DDA traversal so each
 * segment touches O(L) cells rather than O(L^3) AABB volume) with each loop's total perimeter. */
class BorderGrid {
  double cell_;
  Vec3 origin_;
  std::vector<std::array<Vec3, 2>> segments_;
  std::vector<double> segment_loop_len_;
  std::unordered_map<uint64_t, std::vector<int>> cells_;
  std::vector<int> long_segments_;
  size_t total_entries_ = 0;

  uint64_t key(const int x, const int y, const int z) const
  {
    return (uint64_t(uint32_t(x) & 0x1fffff) << 42) | (uint64_t(uint32_t(y) & 0x1fffff) << 21) |
           uint64_t(uint32_t(z) & 0x1fffff);
  }
  int coord(const double v, const double o) const
  {
    return int(std::floor((v - o) / cell_));
  }
  void insert_segment_dda(const int seg_idx, const Vec3 &a, const Vec3 &b)
  {
    int x = coord(a[0], origin_[0]);
    int y = coord(a[1], origin_[1]);
    int z = coord(a[2], origin_[2]);
    const int gx = coord(b[0], origin_[0]);
    const int gy = coord(b[1], origin_[1]);
    const int gz = coord(b[2], origin_[2]);

    const int manhattan = std::abs(gx - x) + std::abs(gy - y) + std::abs(gz - z);
    if (manhattan > MAX_DDA_STEPS_PER_SEGMENT ||
        total_entries_ + size_t(manhattan) + 1 > MAX_BORDER_GRID_ENTRIES)
    {
      long_segments_.push_back(seg_idx);
      return;
    }

    auto emit = [&](const int cx, const int cy, const int cz) {
      cells_[key(cx, cy, cz)].push_back(seg_idx);
      total_entries_++;
    };
    emit(x, y, z);
    if (manhattan == 0) {
      return;
    }

    const Vec3 d = b - a;
    int step[3];
    double t_max[3], t_delta[3];
    const int cur[3] = {x, y, z};
    for (int k = 0; k < 3; k++) {
      if (d[k] > 0.0) {
        step[k] = 1;
        const double next_boundary = origin_[k] + double(cur[k] + 1) * cell_;
        t_max[k] = (next_boundary - a[k]) / d[k];
        t_delta[k] = cell_ / d[k];
      }
      else if (d[k] < 0.0) {
        step[k] = -1;
        const double next_boundary = origin_[k] + double(cur[k]) * cell_;
        t_max[k] = (next_boundary - a[k]) / d[k];
        t_delta[k] = -cell_ / d[k];
      }
      else {
        step[k] = 0;
        t_max[k] = 1e300;
        t_delta[k] = 1e300;
      }
    }

    const int max_steps = manhattan + 4;
    for (int s = 0; s < max_steps && (x != gx || y != gy || z != gz); s++) {
      if (t_max[0] <= t_max[1] && t_max[0] <= t_max[2]) {
        if (x == gx) {
          t_max[0] = 1e300;
          continue;
        }
        x += step[0];
        t_max[0] += t_delta[0];
      }
      else if (t_max[1] <= t_max[2]) {
        if (y == gy) {
          t_max[1] = 1e300;
          continue;
        }
        y += step[1];
        t_max[1] += t_delta[1];
      }
      else {
        if (z == gz) {
          t_max[2] = 1e300;
          continue;
        }
        z += step[2];
        t_max[2] += t_delta[2];
      }
      emit(x, y, z);
    }
    if (x != gx || y != gy || z != gz) {
      emit(gx, gy, gz);
    }
  }

  bool segment_near(const int s,
                    const Vec3 &p,
                    const double radius_sq,
                    const double min_loop_len) const
  {
    if (segment_loop_len_[size_t(s)] < min_loop_len) {
      return false;
    }
    const Vec3 &a = segments_[size_t(s)][0], &b = segments_[size_t(s)][1];
    const Vec3 ab = b - a;
    const double t = std::clamp(
        dot(p - a, ab) / std::max(length_squared(ab), 1e-300), 0.0, 1.0);
    return distance_squared(p, a + ab * t) <= radius_sq;
  }

 public:
  BorderGrid(const Surface &input, const double cell) : cell_(cell)
  {
    EdgeTris et;
    et.build(input.tris);
    /* Border edges joined into loops (connected through their vertices), and each loop's length. */
    std::vector<int> root(input.positions.size());
    for (size_t v = 0; v < root.size(); v++) {
      root[v] = int(v);
    }
    auto find = [&](int v) {
      while (root[size_t(v)] != v) {
        root[size_t(v)] = root[size_t(root[size_t(v)])];
        v = root[size_t(v)];
      }
      return v;
    };
    std::vector<int> border;
    Vec3 lo(1e300, 1e300, 1e300);
    for (int e = 0; e < et.edges_num(); e++) {
      if (et.count(e) == 1) {
        border.push_back(e);
        const int a = edge_key_v0(et.keys[size_t(e)]), b = edge_key_v1(et.keys[size_t(e)]);
        root[size_t(find(a))] = find(b);
        lo = min_v(lo, min_v(input.positions[size_t(a)], input.positions[size_t(b)]));
      }
    }
    if (border.empty()) {
      return;
    }
    origin_ = lo;
    std::unordered_map<int, double> loop_length;
    for (const int e : border) {
      const int a = edge_key_v0(et.keys[size_t(e)]), b = edge_key_v1(et.keys[size_t(e)]);
      loop_length[find(a)] += distance(input.positions[size_t(a)], input.positions[size_t(b)]);
    }
    segments_.reserve(border.size());
    segment_loop_len_.reserve(border.size());
    for (const int e : border) {
      const double len = loop_length[find(edge_key_v0(et.keys[size_t(e)]))];
      const Vec3 &a = input.positions[size_t(edge_key_v0(et.keys[size_t(e)]))];
      const Vec3 &b = input.positions[size_t(edge_key_v1(et.keys[size_t(e)]))];
      const int s = int(segments_.size());
      segments_.push_back({a, b});
      segment_loop_len_.push_back(len);
      insert_segment_dda(s, a, b);
    }
  }

  bool empty() const
  {
    return segments_.empty();
  }

  /** Whether a border segment from a loop of length >= `min_loop_len` passes within `radius` (at
   * most one cell) of `p`. */
  bool near(const Vec3 &p, const double radius, const double min_loop_len) const
  {
    const double radius_sq = radius * radius;
    const int cx = coord(p[0], origin_[0]);
    const int cy = coord(p[1], origin_[1]);
    const int cz = coord(p[2], origin_[2]);
    for (int x = cx - 1; x <= cx + 1; x++) {
      for (int y = cy - 1; y <= cy + 1; y++) {
        for (int z = cz - 1; z <= cz + 1; z++) {
          const auto it = cells_.find(key(x, y, z));
          if (it == cells_.end()) {
            continue;
          }
          for (const int s : it->second) {
            if (segment_near(s, p, radius_sq, min_loop_len)) {
              return true;
            }
          }
        }
      }
    }
    for (const int s : long_segments_) {
      if (segment_near(s, p, radius_sq, min_loop_len)) {
        return true;
      }
    }
    return false;
  }
};

/** The border loops of `m` as simple cycles, each walked the way a face filling it would run. */
std::vector<std::vector<int>> border_cycles(const PolyMesh &m)
{
  std::vector<std::pair<uint64_t, std::array<int, 2>>> half;
  for (int f = 0; f < m.faces_num(); f++) {
    const int n = m.face_size(f);
    for (int c = 0; c < n; c++) {
      const int a = m.corner_verts[size_t(m.face_offsets[size_t(f)] + c)];
      const int b = m.corner_verts[size_t(m.face_offsets[size_t(f)] + (c + 1) % n)];
      half.push_back({edge_key(a, b), {a, b}});
    }
  }
  std::sort(half.begin(), half.end());
  /* A filling face runs each border edge the other way round: b -> a. */
  std::vector<std::vector<int>> out(m.positions.size());
  for (size_t i = 0; i < half.size(); i++) {
    const bool single = (i == 0 || half[i - 1].first != half[i].first) &&
                        (i + 1 == half.size() || half[i + 1].first != half[i].first);
    if (single) {
      out[size_t(half[i].second[1])].push_back(half[i].second[0]);
    }
  }
  std::vector<std::vector<int>> cycles;
  std::vector<int> place(m.positions.size(), -1); /* index on the current path, or -1 */
  for (size_t start = 0; start < out.size(); start++) {
    while (!out[start].empty()) {
      std::vector<int> path = {int(start)};
      place[start] = 0;
      int v = int(start);
      while (!out[size_t(v)].empty()) {
        const int w = out[size_t(v)].back();
        out[size_t(v)].pop_back();
        if (place[size_t(w)] >= 0) {
          /* Back at a vertex of the path: the part since it is a simple cycle. */
          const int from = place[size_t(w)];
          cycles.emplace_back(path.begin() + from, path.end());
          for (size_t i = size_t(from) + 1; i < path.size(); i++) {
            place[size_t(path[i])] = -1;
          }
          path.resize(size_t(from) + 1);
          v = w;
          continue;
        }
        place[size_t(w)] = int(path.size());
        path.push_back(w);
        v = w;
      }
      /* A chain that never closed (a border through a non-manifold edge): nothing to fill. */
      for (const int u : path) {
        place[size_t(u)] = -1;
      }
    }
  }
  return cycles;
}

/** True when every vertex of `loop` lies on one of the active symmetry cut planes. */
bool loop_on_symmetry_cut(const PolyMesh &m, const std::vector<int> &loop, const int symmetry_axes)
{
  if (symmetry_axes == 0 || loop.empty()) {
    return false;
  }
  for (int axis = 0; axis < 3; axis++) {
    if ((symmetry_axes & (1 << axis)) == 0) {
      continue;
    }
    bool all_on = true;
    for (const int v : loop) {
      if (std::fabs(m.positions[size_t(v)][axis]) > 1e-6) {
        all_on = false;
        break;
      }
    }
    if (all_on) {
      return true;
    }
  }
  return false;
}

}  // namespace

/** Fill the even `loop` (in filling order) with quads: split by the chord between two opposite
 * vertices (through a new vertex in its middle when that keeps both halves even) until each part
 * is one quad. The chord is the one through the loop's vertices on a symmetry plane when it has
 * them (it maps to itself, so a seam hole's fill stays mirrored); else the one with the fewest ends
 * already at valence four or more (an end below four lacks the edge the chord gives it), the
 * shortest of those. New vertices go on the surface. */
static void fill_even(PolyMesh &m,
                      std::vector<int> &valence,
                      const std::vector<int> &loop,
                      const ClosestPointTree &surface,
                      const double edge,
                      const int symmetry_axes)
{
  const int n = int(loop.size());
  if (n == 4) {
    m.add_face(loop.data(), 4);
    return;
  }
  const int half = n / 2;
  auto on_plane = [&](const Vec3 &p, const int axis) {
    return (symmetry_axes & (1 << axis)) && p[axis] == 0.0;
  };
  int best = 0, best_axis = -1, best_full = 3;
  double best_length = 1e300;
  for (int i = 0; i < half; i++) {
    const int va = loop[size_t(i)], vb = loop[size_t(i + half)];
    const Vec3 &a = m.positions[size_t(va)];
    const Vec3 &b = m.positions[size_t(vb)];
    for (int axis = 0; axis < 3; axis++) {
      if (on_plane(a, axis) && on_plane(b, axis) && best_axis < 0) {
        best = i;
        best_axis = axis;
      }
    }
    const int full = (valence[size_t(va)] >= 4) + (valence[size_t(vb)] >= 4);
    if (best_axis < 0 &&
        (full < best_full || (full == best_full && distance(a, b) < best_length)))
    {
      best_full = full;
      best_length = distance(a, b);
      best = i;
    }
  }
  const int i = best, j = best + half;
  /* Each part has half + 1 loop vertices and the chord's middle vertices: one when half is even. */
  std::vector<int> chord; /* from loop[i] towards loop[j] */
  if ((half + 1) % 2 == 1) {
    const Vec3 &a = m.positions[size_t(loop[size_t(i)])];
    const Vec3 &b = m.positions[size_t(loop[size_t(j)])];
    Vec3 mid = (a + b) * 0.5;
    const ClosestPointTree::Hit hit = surface.closest(mid, 2.0 * std::max(distance(a, b), edge));
    if (hit.primitive >= 0) {
      mid = hit.point;
    }
    if (best_axis >= 0) {
      mid[best_axis] = 0.0;
    }
    chord.push_back(int(m.positions.size()));
    m.positions.push_back(mid);
    valence.push_back(2);
  }
  valence[size_t(loop[size_t(i)])]++;
  valence[size_t(loop[size_t(j)])]++;
  std::vector<int> first, second;
  for (int k = i; k <= j; k++) {
    first.push_back(loop[size_t(k)]);
  }
  first.insert(first.end(), chord.rbegin(), chord.rend());
  for (int k = j; k <= i + n; k++) {
    second.push_back(loop[size_t(k % n)]);
  }
  second.insert(second.end(), chord.begin(), chord.end());
  fill_even(m, valence, first, surface, edge, symmetry_axes);
  fill_even(m, valence, second, surface, edge, symmetry_axes);
}

int close_holes(PolyMesh &m,
                const Surface &input,
                const ClosestPointTree &surface,
                const double edge,
                const int symmetry_axes,
                const bool allow_odd_ngons,
                const bool protect_symmetry_cuts)
{
  const double near = BORDER_DISTANCE_OF_EDGE * edge;
  const BorderGrid borders(input, std::max(near, 1e-12));

  /* Per-vertex average incident face normal on `m` to distinguish perpendicular tube/arch mouths
   * from in-plane sub-scale pinholes (e.g. small wheel openings 1.5-3.6 edges around). */
  std::vector<Vec3> vert_normals(m.positions.size());
  for (int f = 0; f < m.faces_num(); f++) {
    const int n = m.face_size(f);
    const int off = m.face_offsets[size_t(f)];
    Vec3 fc;
    for (int c = 0; c < n; c++) {
      fc += m.positions[size_t(m.corner_verts[size_t(off + c)])];
    }
    fc = fc / double(n);
    Vec3 fn;
    for (int c = 0; c < n; c++) {
      const Vec3 &a = m.positions[size_t(m.corner_verts[size_t(off + c)])];
      const Vec3 &b = m.positions[size_t(m.corner_verts[size_t(off + (c + 1) % n)])];
      fn += cross(a - fc, b - fc);
    }
    const Vec3 unit = normalized(fn);
    for (int c = 0; c < n; c++) {
      vert_normals[size_t(m.corner_verts[size_t(off + c)])] += unit;
    }
  }

  auto loop_is_tube_mouth = [&](const std::vector<int> &loop, const double local_edge) {
    Vec3 centroid;
    for (const int v : loop) {
      centroid += m.positions[size_t(v)];
    }
    centroid = centroid / double(loop.size());
    Vec3 poly_n;
    for (size_t i = 0; i < loop.size(); i++) {
      const Vec3 &a = m.positions[size_t(loop[i])];
      const Vec3 &b = m.positions[size_t(loop[(i + 1) % loop.size()])];
      poly_n += cross(a - centroid, b - centroid);
    }
    if (length_squared(poly_n) <= 0.0) {
      return false;
    }
    const Vec3 cap_n = normalized(poly_n);
    /* Rim walls around a tube or arch mouth point radially (perpendicular to cap_n); a flat
     * pinhole's rim faces point parallel to cap_n. */
    double align_sum = 0.0;
    int counted = 0;
    for (const int v : loop) {
      if (length_squared(vert_normals[size_t(v)]) > 0.0) {
        align_sum += std::fabs(dot(normalized(vert_normals[size_t(v)]), cap_n));
        counted++;
      }
    }
    if (counted > 0 && (align_sum / double(counted)) > 0.5) {
      return false;
    }
    const ClosestPointTree::Hit hit = surface.closest(centroid, 0.5 * local_edge);
    if (hit.primitive < 0) {
      return true;
    }
    const auto &t = input.tris[size_t(hit.primitive)];
    const Vec3 tri_n = normalized(
        cross(input.positions[size_t(t[1])] - input.positions[size_t(t[0])],
              input.positions[size_t(t[2])] - input.positions[size_t(t[0])]));
    return length_squared(tri_n) > 0.0 && std::fabs(dot(cap_n, tri_n)) < 0.25;
  };

  /* Each vertex's edge count, kept up to date by the fills. */
  std::vector<int> valence(m.positions.size(), 0);
  {
    std::vector<uint64_t> keys;
    for (int f = 0; f < m.faces_num(); f++) {
      const int n = m.face_size(f);
      for (int c = 0; c < n; c++) {
        keys.push_back(edge_key(m.corner_verts[size_t(m.face_offsets[size_t(f)] + c)],
                                m.corner_verts[size_t(m.face_offsets[size_t(f)] + (c + 1) % n)]));
      }
    }
    std::sort(keys.begin(), keys.end());
    keys.erase(std::unique(keys.begin(), keys.end()), keys.end());
    for (const uint64_t key : keys) {
      valence[size_t(edge_key_v0(key))]++;
      valence[size_t(edge_key_v1(key))]++;
    }
  }
  int closed = 0;
  for (std::vector<int> &loop : border_cycles(m)) {
    if (loop.size() < 3 || int(loop.size()) > MAX_HOLE) {
      continue;
    }
    if (protect_symmetry_cuts && loop_on_symmetry_cut(m, loop, symmetry_axes)) {
      continue; /* open symmetry cut seam that mirror() will stitch */
    }
    if (!borders.empty()) {
      double loop_perim = 0.0;
      for (size_t i = 0; i < loop.size(); i++) {
        loop_perim += distance(m.positions[size_t(loop[i])],
                               m.positions[size_t(loop[(i + 1) % loop.size()])]);
      }
      const double loop_edge = loop_perim / double(loop.size());
      /* Use the loop's own local edge scale so recovered thin open parts keep their mouths open
       * even when `edge` belongs to a much coarser primary shell. */
      const double local_edge = std::min(edge, std::max(loop_edge, 1e-12));
      const double local_near = BORDER_DISTANCE_OF_EDGE * local_edge;
      int beside = 0;
      for (const int v : loop) {
        beside += borders.near(m.positions[size_t(v)], near, MIN_BORDER_OF_EDGE * edge);
      }
      if (2 * beside >= int(loop.size())) {
        continue; /* the input's own border */
      }
      int local_beside = 0;
      for (const int v : loop) {
        local_beside += borders.near(
            m.positions[size_t(v)], local_near, MIN_BORDER_OF_EDGE * local_edge);
      }
      if (2 * local_beside >= int(loop.size())) {
        continue; /* recovered thin part's own open border */
      }
      int thin_beside = 0;
      for (const int v : loop) {
        thin_beside += borders.near(
            m.positions[size_t(v)], local_near, MIN_THIN_BORDER_OF_EDGE * local_edge);
      }
      if (4 * thin_beside >= 3 * int(loop.size()) && loop_is_tube_mouth(loop, local_edge)) {
        continue; /* narrow open tube mouth or arch opening */
      }
    }
    if (loop.size() % 2 == 1) {
      if (!allow_odd_ngons) {
        continue; /* keep pure-quad postcondition intact */
      }
      /* An odd loop has no quad filling. */
      m.add_face(loop.data(), int(loop.size()));
    }
    else {
      fill_even(m, valence, loop, surface, edge, symmetry_axes);
    }
    closed++;
  }
  return closed;
}

}  // namespace blender::geometry::retopo
