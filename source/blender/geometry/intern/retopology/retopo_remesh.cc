/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 *
 * The retopology pipeline: intake, symmetry cut, features, refinement, fields, extraction,
 * dislocation cleanup, finishing, thin-part recovery, mirror, facts.
 */

#include <algorithm>
#include <chrono>
#include <cmath>
#include <string>
#include <unordered_map>

#include "retopo_edges.hh"
#include "retopo_extract.hh"
#include "retopo_parallel.hh"

namespace blender::geometry::retopo {

/** Refine the input until every edge is at most this share of the lattice spacing. */
static constexpr double MAX_EDGE_OF_SCALE = 0.35;
/** Refinement never grows the working surface past this many triangles (the result then notes it).
 */
static constexpr int MAX_WORKING_TRIANGLES = 24'000'000;
/** Longest row of coarse quads removed or inserted to cancel a pole pair: past it, the row has
 * left its patch. */
static constexpr int MAX_STRIP_QUADS = 48;
/** When the finished mesh would miss the face target by more than this share, the hierarchy and
 * fields are built again at a corrected spacing, at most MAX_RESOLVES times... */
static constexpr double FACES_TOLERANCE = 0.1;
static constexpr int MAX_RESOLVES = 2;
/** ...within these shares of the first spacing (at most about eight times, at least about half the
 * faces per unit of area). */
static constexpr double MIN_SPACING_OF_SCALE = 0.35;
static constexpr double MAX_SPACING_OF_SCALE = 1.4;
/** Maximum number of uncovered macroscopic separate thin parts recovered per run. */
static constexpr int MAX_RECOVERED_PARTS = 24;
/** At least five coarse faces around a curved tube/arch cross-section (~2*pi*r / 5 = 1.26*r)
 * so thin tubes and arches extract closed and intact regardless of lattice phase. */
static constexpr double TUBE_SPACING_OF_RADIUS = 1.25;
/** Minimum diagonal-to-effective-radius ratio for a dominant shell to count as a slender tube or
 * arch (excludes compact spheres at 4*sqrt(3) ~ 6.93 and cubes at ~5.44 so low face targets stay
 * accurate). */
static constexpr double MIN_SLENDERNESS_RATIO = 8.0;

namespace {

class Clock {
  std::chrono::steady_clock::time_point start_ = std::chrono::steady_clock::now();

 public:
  double lap()
  {
    const auto now = std::chrono::steady_clock::now();
    const double ms = std::chrono::duration<double, std::milli>(now - start_).count();
    start_ = now;
    return ms;
  }
};

/** Effective mean curvature radius `area / |sum(signed_dihedral * edge_len)|` of the dominant
 * macroscopic shell (`diagonal >= min_diag`). Equals radius `r` on smooth cylinders/arches/open
 * half-tubes and `~0.64 * width` on square tubes, while convex and concave scan noise cancels out
 * and sub-scale pores/specks are ignored. Deterministic: shells are sorted by first triangle. */
double dominant_shell_tube_radius(const Surface &s,
                                  const double min_diag,
                                  const bool require_slender = true)
{
  if (s.tris.empty()) {
    return 1e30;
  }
  EdgeTris et;
  et.build(s.tris);
  UnionFind uf(int(s.tris.size()));
  for (int e = 0; e < et.edges_num(); e++) {
    const int begin = et.offsets[size_t(e)], end = et.offsets[size_t(e) + 1];
    for (int i = begin + 1; i < end; i++) {
      uf.join(et.tris[size_t(begin)], et.tris[size_t(i)]);
    }
  }
  struct ShellStats {
    int first_tri = -1;
    double area = 0.0;
    double signed_curv = 0.0;
    Vec3 lo = Vec3(1e300, 1e300, 1e300);
    Vec3 hi = Vec3(-1e300, -1e300, -1e300);
  };
  std::unordered_map<int, ShellStats> stats_map;
  std::vector<Vec3> tri_normals(s.tris.size());
  for (size_t t = 0; t < s.tris.size(); t++) {
    const Vec3 &a = s.positions[size_t(s.tris[t][0])];
    const Vec3 &b = s.positions[size_t(s.tris[t][1])];
    const Vec3 &c = s.positions[size_t(s.tris[t][2])];
    const Vec3 cr = cross(b - a, c - a);
    ShellStats &st = stats_map[uf.find(int(t))];
    if (st.first_tri < 0) {
      st.first_tri = int(t);
    }
    st.area += 0.5 * length(cr);
    st.lo = min_v(st.lo, min_v(a, min_v(b, c)));
    st.hi = max_v(st.hi, max_v(a, max_v(b, c)));
    tri_normals[t] = normalized(cr);
  }
  auto traverses = [](const std::array<int, 3> &tri, const int a, const int b) {
    return (tri[0] == a && tri[1] == b) || (tri[1] == a && tri[2] == b) ||
           (tri[2] == a && tri[0] == b);
  };
  for (int e = 0; e < et.edges_num(); e++) {
    if (et.count(e) != 2) {
      continue;
    }
    const int t0 = et.tris[size_t(et.offsets[size_t(e)])];
    const int t1 = et.tris[size_t(et.offsets[size_t(e)] + 1)];
    const int a = edge_key_v0(et.keys[size_t(e)]);
    const int b = edge_key_v1(et.keys[size_t(e)]);
    const Vec3 ev = s.positions[size_t(b)] - s.positions[size_t(a)];
    const double len = length(ev);
    if (len <= 0.0) {
      continue;
    }
    const bool t0_fwd = traverses(s.tris[size_t(t0)], a, b);
    const Vec3 &nf = tri_normals[size_t(t0_fwd ? t0 : t1)];
    const Vec3 &nr = tri_normals[size_t(t0_fwd ? t1 : t0)];
    const Vec3 ed = ev / len;
    const double s_sin = dot(cross(nf, nr), ed);
    const double s_cos = std::clamp(dot(nf, nr), -1.0, 1.0);
    stats_map[uf.find(t0)].signed_curv += std::atan2(s_sin, s_cos) * len;
  }
  std::vector<ShellStats> shells;
  shells.reserve(stats_map.size());
  for (const auto &kv : stats_map) {
    shells.push_back(kv.second);
  }
  std::sort(shells.begin(), shells.end(), [](const ShellStats &a, const ShellStats &b) {
    return a.first_tri < b.first_tri;
  });
  double total_macro_area = 0.0;
  const ShellStats *dominant = nullptr;
  for (const ShellStats &st : shells) {
    if (distance(st.lo, st.hi) < min_diag) {
      continue;
    }
    total_macro_area += st.area;
    if (!dominant || st.area > dominant->area) {
      dominant = &st;
    }
  }
  if (!dominant || dominant->area < 0.5 * total_macro_area) {
    return 1e30;
  }
  const double mag = std::fabs(dominant->signed_curv);
  if (mag <= 1e-12 || dominant->area <= 0.0) {
    return 1e30;
  }
  const double r_eff = dominant->area / mag;
  if (require_slender && distance(dominant->lo, dominant->hi) / std::max(r_eff, 1e-12) < MIN_SLENDERNESS_RATIO) {
    return 1e30;
  }
  return r_eff;
}

void append_polymesh(PolyMesh &dst, const PolyMesh &src)
{
  const int v_offset = int(dst.positions.size());
  dst.positions.insert(dst.positions.end(), src.positions.begin(), src.positions.end());
  std::vector<int> face;
  for (int f = 0; f < src.faces_num(); f++) {
    const int n = src.face_size(f);
    face.resize(size_t(n));
    for (int c = 0; c < n; c++) {
      face[size_t(c)] = src.corner_verts[size_t(src.face_offsets[size_t(f)] + c)] + v_offset;
    }
    dst.add_face(face.data(), n);
  }
}

Surface extract_subsurface(const Surface &src,
                           const std::vector<int> &tri_indices,
                           const std::vector<std::array<int, 2>> &marked_in,
                           std::vector<std::array<int, 2>> &marked_out)
{
  Surface sub;
  std::vector<int> remap(src.positions.size(), -1);
  sub.tris.reserve(tri_indices.size());
  for (const int t : tri_indices) {
    std::array<int, 3> tri = src.tris[size_t(t)];
    for (int &v : tri) {
      if (remap[size_t(v)] < 0) {
        remap[size_t(v)] = int(sub.positions.size());
        sub.positions.push_back(src.positions[size_t(v)]);
      }
      v = remap[size_t(v)];
    }
    sub.tris.push_back(tri);
  }
  marked_out.clear();
  for (const auto &e : marked_in) {
    if (e[0] >= 0 && e[0] < int(remap.size()) && e[1] >= 0 && e[1] < int(remap.size())) {
      const int a = remap[size_t(e[0])], b = remap[size_t(e[1])];
      if (a >= 0 && b >= 0 && a != b) {
        marked_out.push_back({std::min(a, b), std::max(a, b)});
      }
    }
  }
  std::sort(marked_out.begin(), marked_out.end());
  marked_out.erase(std::unique(marked_out.begin(), marked_out.end()), marked_out.end());
  sub.lo = Vec3(1e300, 1e300, 1e300);
  sub.hi = Vec3(-1e300, -1e300, -1e300);
  for (const Vec3 &p : sub.positions) {
    sub.lo = min_v(sub.lo, p);
    sub.hi = max_v(sub.hi, p);
  }
  return sub;
}

/** Mirror triangle surface `s` across `axis = 0` so post-mirror hole closing sees symmetric input
 * borders even when the raw source mesh was asymmetric across the symmetry plane. */
Surface mirror_surface(const Surface &s, const int axis)
{
  Surface out;
  out.positions = s.positions;
  out.tris = s.tris;
  std::vector<int> twin(s.positions.size());
  for (size_t v = 0; v < s.positions.size(); v++) {
    if (std::fabs(s.positions[v][axis]) <= 1e-6) {
      twin[v] = int(v);
      continue;
    }
    Vec3 p = s.positions[v];
    p[axis] = -p[axis];
    twin[v] = int(out.positions.size());
    out.positions.push_back(p);
  }
  out.tris.reserve(s.tris.size() * 2);
  for (const auto &t : s.tris) {
    out.tris.push_back({twin[size_t(t[0])], twin[size_t(t[2])], twin[size_t(t[1])]});
  }
  out.lo = Vec3(1e300, 1e300, 1e300);
  out.hi = Vec3(-1e300, -1e300, -1e300);
  for (const Vec3 &p : out.positions) {
    out.lo = min_v(out.lo, p);
    out.hi = max_v(out.hi, p);
  }
  return out;
}

ClosestPointTree build_polymesh_tree(const PolyMesh &m)
{
  std::vector<std::array<int, 3>> tris;
  tris.reserve(m.corner_verts.size());
  for (int f = 0; f < m.faces_num(); f++) {
    const int n = m.face_size(f);
    const int off = m.face_offsets[size_t(f)];
    const int v0 = m.corner_verts[size_t(off)];
    for (int c = 1; c + 1 < n; c++) {
      tris.push_back({v0, m.corner_verts[size_t(off + c)], m.corner_verts[size_t(off + c + 1)]});
    }
  }
  ClosestPointTree tree;
  tree.build_triangles(m.positions, tris);
  return tree;
}

}  // namespace

/** Mirror `m` across `axis = 0`. Border vertices exactly on the plane are shared; faces are
 * reversed. */
static PolyMesh mirror(const PolyMesh &m, const int axis)
{
  std::vector<std::pair<uint64_t, int>> uses;
  for (int f = 0; f < m.faces_num(); f++) {
    const int n = m.face_size(f);
    for (int c = 0; c < n; c++) {
      const int a = m.corner_verts[size_t(m.face_offsets[size_t(f)] + c)];
      const int b = m.corner_verts[size_t(m.face_offsets[size_t(f)] + (c + 1) % n)];
      uses.emplace_back((uint64_t(std::min(a, b)) << 32) | uint64_t(std::max(a, b)), f);
    }
  }
  std::sort(uses.begin(), uses.end());
  std::vector<uint8_t> border(m.positions.size(), 0);
  for (size_t i = 0; i < uses.size(); i++) {
    const bool single = (i == 0 || uses[i - 1].first != uses[i].first) &&
                        (i + 1 == uses.size() || uses[i + 1].first != uses[i].first);
    if (single) {
      border[size_t(uses[i].first >> 32)] = 1;
      border[size_t(uses[i].first & 0xffffffffu)] = 1;
    }
  }
  PolyMesh out = m;
  std::vector<int> twin(m.positions.size());
  for (size_t v = 0; v < m.positions.size(); v++) {
    if (border[v] && m.positions[v][axis] == 0.0) {
      twin[v] = int(v);
      continue;
    }
    Vec3 p = m.positions[v];
    p[axis] = -p[axis];
    twin[v] = int(out.positions.size());
    out.positions.push_back(p);
  }
  std::vector<int> face;
  for (int f = 0; f < m.faces_num(); f++) {
    const int n = m.face_size(f);
    face.resize(size_t(n));
    for (int c = 0; c < n; c++) {
      face[size_t(c)] =
          twin[size_t(m.corner_verts[size_t(m.face_offsets[size_t(f)] + n - 1 - c)])];
    }
    out.add_face(face.data(), n);
  }
  return out;
}

/** Solve fields, extract, clean dislocations and finish one surface (`work`) at spacing starting at
 * `initial_spacing`. Returns false on cancellation; sets `mesh_out` (possibly empty on failure). */
static bool solve_surface(Surface &work,
                          const std::vector<std::array<int, 2>> &marked,
                          const Params &params,
                          const Constraints &constraints,
                          const double edge,
                          const double initial_spacing,
                          const double min_spacing,
                          const double max_spacing,
                          const double wanted,
                          const int max_resolves,
                          const bool primary,
                          Result &r,
                          Clock &clock,
                          const std::function<bool()> &cancelled,
                          const std::function<void(float)> &progress,
                          PolyMesh &mesh_out,
                          double &used_spacing_out)
{
  const double lo_spacing = std::max(min_spacing, 1e-12);
  const double hi_spacing = std::max(lo_spacing, max_spacing);
  const double start_spacing = std::clamp(initial_spacing, lo_spacing, hi_spacing);

  const double feature_edge = std::min(edge, params.pure_quads ? 0.5 * start_spacing : start_spacing);
  detect_features(work, marked, params.sharp_angle_degrees, feature_edge);
  const int refined = refine(work, MAX_EDGE_OF_SCALE * start_spacing, MAX_WORKING_TRIANGLES);
  if (primary) {
    r.intake.refined_edges = refined;
    if (int(work.tris.size()) * 4 > MAX_WORKING_TRIANGLES * 3) {
      r.notes.push_back(
          "Refinement stopped at the working-size limit: the face target is very high for this "
          "mesh.");
    }
  }
  work.finalize();
  apply_guides(work, constraints.guides, 0.5 * feature_edge);
  if (primary) {
    r.intake.feature_edges = int(work.feature_edges.size());
    r.times.intake_ms += clock.lap();
    progress(0.1f);
  }
  if (cancelled()) {
    return false;
  }

  Hierarchy hierarchy;
  Fields fields;
  auto solve_all = [&](const double s, const bool same_surface) {
    r.field_solves++;
    if (same_surface) {
      update_curvature(work, hierarchy, s);
    }
    else {
      hierarchy = build_hierarchy(work, s);
    }
    r.times.hierarchy_ms += clock.lap();
    if (primary) {
      progress(0.2f);
    }
    if (cancelled()) {
      return false;
    }
    return solve_fields(hierarchy, s, params, fields, cancelled, [&](const int stage) {
      if (stage == 0) {
        r.times.orientation_ms += clock.lap();
        if (primary) {
          progress(0.45f);
        }
      }
      else {
        r.times.position_ms += clock.lap();
        if (primary) {
          progress(0.7f);
        }
      }
    });
  };
  if (!solve_all(start_spacing, false)) {
    return false;
  }

  ClosestPointTree tree;
  tree.build_triangles(work.positions, work.tris);
  auto finished_faces = [&](const PolyMesh &m) {
    return params.pure_quads ? int(m.corner_verts.size()) : m.faces_num();
  };
  double spacing = start_spacing, previous_spacing = 0.0, previous_ratio = 0.0;
  Extracted extracted;
  DislocationCleanup dislocations;
  const bool protect_sym = params.symmetry_axes != 0;
  for (int round = 0;; round++) {
    extracted = extract(work, tree, fields, spacing);
    dislocations = cancel_dislocations(
        extracted, spacing, MAX_STRIP_QUADS, wanted, params.pure_quads);
    r.times.extraction_ms += clock.lap();
    PolyMesh closed = extracted.mesh;
    close_holes(closed, work, tree, spacing, params.symmetry_axes, true, protect_sym);
    const double ratio = wanted > 0.0 ? double(finished_faces(closed)) / wanted : 0.0;
    if (round == max_resolves || (ratio > 0.0 && std::fabs(ratio - 1.0) <= FACES_TOLERANCE)) {
      break;
    }
    double next;
    if (ratio <= 0.0) {
      /* Extraction yielded zero faces (part thinner than lattice spacing): shrink spacing and retry. */
      next = std::max(spacing * 0.5, lo_spacing);
    }
    else {
      double k = 2.0;
      if (previous_spacing > 0.0 && previous_ratio > 0.0) {
        const double measured = std::log(ratio / previous_ratio) /
                                std::log(previous_spacing / spacing);
        if (measured > 0.5 && measured < 8.0) {
          k = measured;
        }
      }
      next = std::clamp(spacing * std::pow(ratio, 1.0 / k), lo_spacing, hi_spacing);
    }
    if (next == spacing) {
      break;
    }
    previous_spacing = spacing;
    previous_ratio = ratio;
    spacing = next;
    const int split = refine(work, MAX_EDGE_OF_SCALE * spacing, MAX_WORKING_TRIANGLES);
    if (primary) {
      r.intake.refined_edges += split;
    }
    if (split > 0) {
      work.finalize();
      apply_guides(work, constraints.guides, 0.5 * feature_edge);
    }
    if (!solve_all(spacing, split == 0)) {
      return false;
    }
    if (split > 0) {
      tree = ClosestPointTree();
      tree.build_triangles(work.positions, work.tris);
    }
    if (cancelled()) {
      return false;
    }
  }
  hierarchy = Hierarchy();
  used_spacing_out = spacing;
  if (primary) {
    if (dislocations.rows_removed + dislocations.rows_inserted > 0) {
      r.notes.push_back(std::to_string(dislocations.rows_removed + dislocations.rows_inserted) +
                        " pole pairs were cancelled by removing or inserting the row between them.");
    }
    if (extracted.holes_filled > 0) {
      r.notes.push_back(std::to_string(extracted.holes_filled) +
                        " gaps in the extracted mesh were closed with n-gons.");
    }
  }
  if (extracted.mesh.faces_num() == 0) {
    mesh_out = PolyMesh();
    return true;
  }
  if (params.pure_quads) {
    /* Close coarse interior holes before quad-splitting so slender axial slits on thin tubes
     * stay within MAX_HOLE and odd holes split into pure quads during finish(). */
    close_holes(extracted.mesh, work, tree, spacing, params.symmetry_axes, true, protect_sym);
    extracted.feature_kind.resize(extracted.mesh.positions.size(), FeatureKind::None);
  }
  FinishSettings finish_settings;
  finish_settings.pure_quads = params.pure_quads;
  finish_settings.relax_iterations = params.relax_iterations;
  finish_settings.edge_length = params.pure_quads ? 0.5 * spacing : spacing;
  mesh_out = finish(work, tree, extracted, finish_settings);
  return true;
}

struct RecoveryOutcome {
  bool cancelled = false;
  /** Suggested tighter global spacing if a welded thin feature on a single shell was left
   * uncovered and needs a single-shell whole-surface refinement pass (0.0 when none needed). */
  double welded_retry_spacing = 0.0;
};

/** Recover macroscopic separate thin tubes, arches, handles or open shells whose triangles were
 * left uncovered by the primary coarse lattice solve. Welded uncovered parts on a single shell are
 * never detached into floating overlapping islands; instead, `welded_retry_spacing` triggers one
 * bounded whole-surface solve when `allow_welded_retry` is true. */
static RecoveryOutcome recover_uncovered_parts(const Surface &clipped,
                                               const std::vector<std::array<int, 2>> &marked,
                                               const Params &params,
                                               const Constraints &constraints,
                                               const double edge,
                                               const double scale,
                                               const double used_spacing,
                                               const bool allow_welded_retry,
                                               PolyMesh &mesh,
                                               Result &r,
                                               Clock &clock,
                                               const std::function<bool()> &cancelled,
                                               const std::function<void(float)> &progress)
{
  RecoveryOutcome outcome;
  if (mesh.faces_num() == 0 || clipped.tris.empty()) {
    return outcome;
  }
  if (cancelled()) {
    outcome.cancelled = true;
    return outcome;
  }

  EdgeTris et;
  et.build(clipped.tris);
  UnionFind shell_uf(int(clipped.tris.size()));
  for (int e = 0; e < et.edges_num(); e++) {
    const int begin = et.offsets[size_t(e)], end = et.offsets[size_t(e) + 1];
    for (int i = begin + 1; i < end; i++) {
      shell_uf.join(et.tris[size_t(begin)], et.tris[size_t(i)]);
    }
  }
  std::vector<int> tri_shell(clipped.tris.size());
  std::unordered_map<int, int> shell_tris_count;
  for (size_t t = 0; t < clipped.tris.size(); t++) {
    const int sid = shell_uf.find(int(t));
    tri_shell[t] = sid;
    shell_tris_count[sid]++;
  }
  if (cancelled()) {
    outcome.cancelled = true;
    return outcome;
  }

  ClosestPointTree clipped_tree;
  clipped_tree.build_triangles(clipped.positions, clipped.tris);
  std::unordered_map<int, int> shell_output_hits;
  const double hit_limit = std::max(used_spacing, 2.0 * edge);
  for (int f = 0; f < mesh.faces_num(); f++) {
    const int n = mesh.face_size(f);
    const int off = mesh.face_offsets[size_t(f)];
    Vec3 fc;
    for (int c = 0; c < n; c++) {
      fc += mesh.positions[size_t(mesh.corner_verts[size_t(off + c)])];
    }
    fc = fc / double(n);
    const ClosestPointTree::Hit hit = clipped_tree.closest(fc, hit_limit);
    if (hit.primitive >= 0) {
      shell_output_hits[tri_shell[size_t(hit.primitive)]]++;
    }
  }
  if (cancelled()) {
    outcome.cancelled = true;
    return outcome;
  }

  const ClosestPointTree out_tree = build_polymesh_tree(mesh);
  const double cover_tol = std::max(0.85 * used_spacing, 1.5 * edge);
  std::vector<uint8_t> uncovered(clipped.tris.size(), 0);
  parallel_for(int64_t(clipped.tris.size()), 4096, [&](const int64_t t) {
    const int sid = tri_shell[size_t(t)];
    const auto it = shell_output_hits.find(sid);
    if (it == shell_output_hits.end() || it->second == 0) {
      uncovered[size_t(t)] = 1;
      return;
    }
    const auto &tri = clipped.tris[size_t(t)];
    const Vec3 c = (clipped.positions[size_t(tri[0])] + clipped.positions[size_t(tri[1])] +
                    clipped.positions[size_t(tri[2])]) /
                   3.0;
    if (out_tree.closest(c, cover_tol).primitive < 0) {
      uncovered[size_t(t)] = 1;
    }
  });
  int uncovered_count = 0;
  for (const uint8_t u : uncovered) {
    uncovered_count += u;
  }
  if (uncovered_count == 0) {
    return outcome;
  }

  /* Group uncovered triangles into connected components on `clipped`. */
  UnionFind uf(int(clipped.tris.size()));
  for (int e = 0; e < et.edges_num(); e++) {
    const int begin = et.offsets[size_t(e)], end = et.offsets[size_t(e) + 1];
    int first = -1;
    for (int i = begin; i < end; i++) {
      const int t = et.tris[size_t(i)];
      if (uncovered[size_t(t)]) {
        if (first < 0) {
          first = t;
        }
        else {
          uf.join(first, t);
        }
      }
    }
  }

  std::unordered_map<int, std::vector<int>> comps;
  for (size_t t = 0; t < clipped.tris.size(); t++) {
    if (uncovered[t]) {
      comps[uf.find(int(t))].push_back(int(t));
    }
  }
  struct Part {
    double diag;
    int first_tri;
    bool partial_shell;
    std::vector<int> tris;
  };
  std::vector<Part> separate_parts;
  std::vector<Part> welded_parts;
  const double min_part_diag = 2.0 * edge;
  for (auto &kv : comps) {
    Vec3 lo(1e300, 1e300, 1e300), hi(-1e300, -1e300, -1e300);
    for (const int t : kv.second) {
      for (const int v : clipped.tris[size_t(t)]) {
        lo = min_v(lo, clipped.positions[size_t(v)]);
        hi = max_v(hi, clipped.positions[size_t(v)]);
      }
    }
    const double d = distance(lo, hi);
    if (d < min_part_diag) {
      continue;
    }
    const int first_tri = kv.second[0];
    const int sid = tri_shell[size_t(first_tri)];
    const bool partial = int(kv.second.size()) < shell_tris_count[sid];
    if (partial) {
      welded_parts.push_back({d, first_tri, true, std::move(kv.second)});
    }
    else {
      separate_parts.push_back({d, first_tri, false, std::move(kv.second)});
    }
  }

  /* Welded uncovered macroscopic parts on a single shell: request one bounded whole-surface
   * refinement retry so the output remains one connected watertight shell rather than appending a
   * detached overlapping island. */
  if (!welded_parts.empty()) {
    std::sort(welded_parts.begin(), welded_parts.end(), [](const Part &a, const Part &b) {
      return a.diag != b.diag ? a.diag > b.diag : a.first_tri < b.first_tri;
    });
    if (allow_welded_retry) {
      double best_r = 1e30;
      for (const Part &wp : welded_parts) {
        std::vector<std::array<int, 2>> dummy_marked;
        Surface sub = extract_subsurface(clipped, wp.tris, marked, dummy_marked);
        const double r_sub = dominant_shell_tube_radius(sub, 0.0, false);
        if (r_sub < best_r) {
          best_r = r_sub;
        }
      }
      const double min_retry = std::max(0.20 * scale, 1e-12);
      const double max_retry = std::max(min_retry, 0.65 * used_spacing);
      const double desired = (best_r < 1e10) ? TUBE_SPACING_OF_RADIUS * best_r : 0.45 * used_spacing;
      const double candidate = std::clamp(desired, min_retry, max_retry);
      if (candidate < 0.92 * used_spacing) {
        outcome.welded_retry_spacing = candidate;
        return outcome;
      }
    }
    r.uncovered_parts_skipped += int(welded_parts.size());
    r.notes.push_back(
        std::to_string(welded_parts.size()) +
        " thin attached part(s) were below the mesh-wide face budget; increase Faces or separate "
        "them into their own mesh parts to preserve them.");
  }

  if (separate_parts.empty()) {
    return outcome;
  }
  /* Deterministic order: largest extent first, tie-broken by first triangle index. */
  std::sort(separate_parts.begin(), separate_parts.end(), [](const Part &a, const Part &b) {
    return a.diag != b.diag ? a.diag > b.diag : a.first_tri < b.first_tri;
  });
  if (int(separate_parts.size()) > MAX_RECOVERED_PARTS) {
    r.uncovered_parts_skipped += int(separate_parts.size()) - MAX_RECOVERED_PARTS;
    separate_parts.resize(MAX_RECOVERED_PARTS);
  }

  /* Shared face budget across all recovered separate parts so multi-part scenes stay bounded. */
  const int recovery_face_budget = std::max(params.target_faces * 2, 4000);
  int recovery_faces_used = 0;
  int recovered = 0;
  const bool protect_sym = params.symmetry_axes != 0;
  for (size_t idx = 0; idx < separate_parts.size(); idx++) {
    if (cancelled()) {
      outcome.cancelled = true;
      return outcome;
    }
    progress(0.85f + 0.10f * float(idx) / float(separate_parts.size()));
    const Part &part = separate_parts[idx];
    const int remaining_budget = recovery_face_budget - recovery_faces_used;
    if (remaining_budget < 8) {
      r.uncovered_parts_skipped += int(separate_parts.size() - idx);
      break;
    }

    std::vector<std::array<int, 2>> sub_marked;
    Surface sub = extract_subsurface(clipped, part.tris, marked, sub_marked);
    const Surface sub_orig = sub;
    const double sub_area = surface_area(sub.positions, sub.tris);
    if (sub_area <= 0.0) {
      continue;
    }
    const double sub_r = dominant_shell_tube_radius(sub, 0.0, false);
    const double max_sub_scale = std::max(0.75 * used_spacing, 1e-12);
    const double min_sub_scale = std::min(max_sub_scale,
                                          std::max(0.08 * used_spacing, part.diag / 80.0));
    double sub_scale = (sub_r < 1e10) ? std::min(0.65 * used_spacing, TUBE_SPACING_OF_RADIUS * sub_r) :
                                        0.45 * used_spacing;
    sub_scale = std::clamp(sub_scale, min_sub_scale, max_sub_scale);
    const double sub_edge = params.pure_quads ? 0.5 * sub_scale : sub_scale;
    const double sub_wanted = std::clamp(
        sub_area / (sub_edge * sub_edge), 8.0, double(remaining_budget));
    const double sub_min = std::min(sub_scale, std::max(0.35 * sub_scale, min_sub_scale * 0.5));
    PolyMesh sub_mesh;
    double sub_used = sub_scale;
    if (!solve_surface(sub,
                       sub_marked,
                       params,
                       constraints,
                       sub_edge,
                       sub_scale,
                       sub_min,
                       sub_scale,
                       sub_wanted,
                       1,
                       false,
                       r,
                       clock,
                       cancelled,
                       [](float) {},
                       sub_mesh,
                       sub_used))
    {
      outcome.cancelled = true;
      return outcome;
    }
    if (sub_mesh.faces_num() > 0) {
      ClosestPointTree sub_tree;
      sub_tree.build_triangles(sub_orig.positions, sub_orig.tris);
      close_holes(sub_mesh,
                  sub_orig,
                  sub_tree,
                  params.pure_quads ? 0.5 * sub_used : sub_used,
                  params.symmetry_axes,
                  !params.pure_quads,
                  protect_sym);
      append_polymesh(mesh, sub_mesh);
      recovery_faces_used += sub_mesh.faces_num();
      recovered++;
    }
  }
  r.recovered_parts += recovered;
  if (recovered > 0) {
    r.notes.push_back(std::to_string(recovered) +
                      " thin or open part(s) were remeshed at finer local spacing to preserve their shape.");
  }
  if (r.uncovered_parts_skipped > 0 && welded_parts.empty()) {
    r.notes.push_back(std::to_string(r.uncovered_parts_skipped) +
                      " uncovered thin part(s) exceeded the part or face recovery budget.");
  }
  return outcome;
}

Result remesh(const TriMesh &input,
              const Params &params,
              const Constraints &constraints,
              const Callbacks &callbacks)
{
  Result r;
  Clock clock;
  auto cancelled = [&]() { return callbacks.cancelled && callbacks.cancelled(); };
  auto progress = [&](const float f) {
    if (callbacks.progress) {
      callbacks.progress(f);
    }
  };
  if (cancelled()) {
    r.status = Status::Cancelled;
    return r;
  }

  /* Intake. */
  std::vector<std::array<int, 2>> marked;
  Surface base = intake(input, constraints.marked_edges, params, r.intake, marked);
  if (base.tris.empty()) {
    r.status = Status::EmptyInput;
    r.notes.push_back(input.tris.empty() ?
                          "The mesh has no faces." :
                          "No face of the mesh has an area, or every part is below the size "
                          "threshold.");
    r.times.intake_ms = clock.lap();
    return r;
  }
  const double area = surface_area(base.positions, base.tris);
  const int target = std::max(params.target_faces, 1);
  const double edge = std::sqrt(area / target);
  const double scale = params.pure_quads ? 2.0 * edge : edge;
  r.target_edge_length = edge;

  Surface work = base;
  for (int axis = 0; axis < 3; axis++) {
    if (params.symmetry_axes & (1 << axis)) {
      work = clip_positive(work, axis, marked);
    }
  }
  if (work.tris.empty()) {
    r.status = Status::EmptyInput;
    r.notes.push_back("Nothing of the mesh lies on the kept side of the symmetry plane.");
    return r;
  }
  if (r.intake.flap_triangles > 0) {
    r.notes.push_back(
        std::to_string(r.intake.flap_triangles) +
        " triangles hanging off non-manifold edges, smaller than one output face, were left out.");
  }
  if (r.intake.shells_dropped > 0) {
    r.notes.push_back(std::to_string(r.intake.shells_dropped) +
                      " separate parts below the size threshold were left out.");
  }

  const Surface clipped = work;
  const double work_area = surface_area(work.positions, work.tris);
  const double wanted = work_area / (edge * edge);
  const double r_eff = dominant_shell_tube_radius(work, 2.0 * edge, true);
  double initial_spacing = scale;
  double max_spacing = MAX_SPACING_OF_SCALE * scale;
  if (work.diagonal() >= 2.0 * edge && TUBE_SPACING_OF_RADIUS * r_eff < scale) {
    /* Slender tube or arch whose cross-section cannot hold five coarse faces at `scale`: cap the
     * lattice spacing at its resolvable radius so it extracts intact on the first solve. */
    initial_spacing = std::max(0.15 * scale, TUBE_SPACING_OF_RADIUS * r_eff);
    max_spacing = initial_spacing;
    r.spacing_adapted = true;
    r.notes.push_back(
        "Lattice spacing was tightened to preserve a slender tube or arch cross-section.");
  }
  const double min_spacing = std::min(MIN_SPACING_OF_SCALE * scale, 0.4 * initial_spacing);

  PolyMesh mesh;
  double used_spacing = initial_spacing;
  if (!solve_surface(work,
                     marked,
                     params,
                     constraints,
                     edge,
                     initial_spacing,
                     min_spacing,
                     max_spacing,
                     wanted,
                     MAX_RESOLVES,
                     true,
                     r,
                     clock,
                     cancelled,
                     progress,
                     mesh,
                     used_spacing))
  {
    r.status = Status::Cancelled;
    return r;
  }
  if (mesh.faces_num() == 0) {
    r.status = Status::Failed;
    r.notes.push_back(
        "The field produced no faces: the face target may be too low for this mesh.");
    return r;
  }
  progress(0.85f);
  if (cancelled()) {
    r.status = Status::Cancelled;
    return r;
  }

  RecoveryOutcome rec = recover_uncovered_parts(clipped,
                                                marked,
                                                params,
                                                constraints,
                                                edge,
                                                scale,
                                                used_spacing,
                                                true,
                                                mesh,
                                                r,
                                                clock,
                                                cancelled,
                                                progress);
  if (rec.cancelled) {
    r.status = Status::Cancelled;
    return r;
  }
  if (rec.welded_retry_spacing > 0.0) {
    /* One bounded whole-surface retry so welded thin handles/arches stay connected & watertight. */
    Surface retry_work = clipped;
    PolyMesh retry_mesh;
    double retry_used = rec.welded_retry_spacing;
    const double retry_min = std::min(rec.welded_retry_spacing, 0.5 * rec.welded_retry_spacing);
    if (!solve_surface(retry_work,
                       marked,
                       params,
                       constraints,
                       edge,
                       rec.welded_retry_spacing,
                       retry_min,
                       rec.welded_retry_spacing,
                       wanted,
                       0,
                       false,
                       r,
                       clock,
                       cancelled,
                       progress,
                       retry_mesh,
                       retry_used))
    {
      r.status = Status::Cancelled;
      return r;
    }
    if (retry_mesh.faces_num() > 0) {
      mesh = std::move(retry_mesh);
      used_spacing = retry_used;
      r.spacing_adapted = true;
      r.notes.push_back(
          "Whole-surface spacing was tightened once to keep a thin attached part connected.");
    }
    RecoveryOutcome second = recover_uncovered_parts(clipped,
                                                     marked,
                                                     params,
                                                     constraints,
                                                     edge,
                                                     scale,
                                                     used_spacing,
                                                     false,
                                                     mesh,
                                                     r,
                                                     clock,
                                                     cancelled,
                                                     progress);
    if (second.cancelled) {
      r.status = Status::Cancelled;
      return r;
    }
  }

  for (int axis = 2; axis >= 0; axis--) {
    if (params.symmetry_axes & (1 << axis)) {
      mesh = mirror(mesh, axis);
    }
  }
  {
    Surface hole_ref = (params.symmetry_axes != 0) ? clipped : base;
    if (params.symmetry_axes != 0) {
      for (int axis = 2; axis >= 0; axis--) {
        if (params.symmetry_axes & (1 << axis)) {
          hole_ref = mirror_surface(hole_ref, axis);
        }
      }
    }
    ClosestPointTree full;
    full.build_triangles(hole_ref.positions, hole_ref.tris);
    const int closed = close_holes(mesh,
                                   hole_ref,
                                   full,
                                   params.pure_quads ? 0.5 * used_spacing : used_spacing,
                                   params.symmetry_axes,
                                   !params.pure_quads,
                                   false);
    if (closed > 0) {
      r.notes.push_back(std::to_string(closed) +
                        " holes in the result, where the input has no border, were closed.");
    }
  }
  r.mesh = std::move(mesh);
  r.times.finish_ms += clock.lap();

  /* Facts, against the cleaned input (both sides of any symmetry plane). */
  TriMesh reference;
  reference.positions = base.positions;
  reference.tris = base.tris;
  r.facts = measure(r.mesh, reference, params.target_faces);
  r.times.facts_ms = clock.lap();
  progress(1.0f);
  r.status = Status::Ok;
  return r;
}

}  // namespace blender::geometry::retopo
