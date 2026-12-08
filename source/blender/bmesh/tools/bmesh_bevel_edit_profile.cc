/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bmesh
 *
 * Reading a removed bevel's profile, and carrying the supports' UVs to the restored edge
 * (`doc/angelo/bevel_edit.rst`, "Removing a bevel").
 */

#include <algorithm>
#include <array>
#include <cmath>
#include <limits>

#include "BLI_map.hh"
#include "BLI_math_geom_c.hh"
#include "BLI_math_matrix_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_vector.hh"

#include "BKE_customdata.hh"

#include "bmesh.hh"
#include "bmesh_bevel_edit_intern.hh"

namespace blender::bmesh::bevel_edit {

/* Match BM_mesh_bevel's superellipse branches. The near-square interval is the same curve. */
static constexpr float square_profile = 0.950f;
static constexpr float inward_exponent = 1e-4f;

float profile_from_point(const float a, const float b)
{
  if (a < -1e-6f || b < -1e-6f || !std::isfinite(a) || !std::isfinite(b)) {
    return -1.0f;
  }
  if (a <= 0.0f || b <= 0.0f) {
    return 0.0f;
  }
  if (a >= 1.0f || b >= 1.0f) {
    return 1.0f;
  }
  /* a^r + b^r - 1 falls from 1 to -1: bisect on log(r) through the kernel's full range. */
  float lo = std::log(inward_exponent), hi = std::log(1.0e4f);
  for (int i = 0; i < 24; i++) {
    const float mid = 0.5f * (lo + hi);
    const float r = std::exp(mid);
    if (std::pow(a, r) + std::pow(b, r) > 1.0f) {
      lo = mid;
    }
    else {
      hi = mid;
    }
  }
  const float r = std::exp(0.5f * (lo + hi));
  /* Blender's bevel: r = -log(2) / log(sqrt(profile)), so profile = 2^(-2 / r). */
  return std::clamp(std::pow(2.0f, -2.0f / r), 0.0f, 1.0f);
}

/**
 * Profile samples from one cross-section: rails `a`, `b`, the restored corner `c`, and the inner
 * vertices between them. Blender's bevel draws a superellipse x^r + y^r = 1 in the parallelogram
 * with origin O = A + B - C and axes u = A - O, v = B - O.
 */
void collect_profile_samples(const float a[3],
                             const float b[3],
                             const float c[3],
                             const Span<BMVert *> inner,
                             Vector<float> &r_readings,
                             Vector<ProfileSample> *r_interior)
{
  float u[3], v[3];
  sub_v3_v3v3(u, c, b);
  sub_v3_v3v3(v, c, a);
  const float uu = dot_v3v3(u, u), uv = dot_v3v3(u, v), vv = dot_v3v3(v, v);
  const float det = uu * vv - uv * uv;
  if (det <= 1e-12f * uu * vv) {
    return;
  }
  for (BMVert *p : inner) {
    float d[3];
    sub_v3_v3v3(d, p->co, c);
    add_v3_v3(d, u);
    add_v3_v3(d, v);
    const float du = dot_v3v3(d, u), dv = dot_v3v3(d, v);
    const float x = (vv * du - uv * dv) / det;
    const float y = (uu * dv - uv * du) / det;
    const float profile = profile_from_point(x, y);
    if (profile >= 0.0f) {
      r_readings.append(profile);
    }
    if (r_interior != nullptr && std::isfinite(x) && std::isfinite(y)) {
      madd_v3_v3fl(d, u, -x);
      madd_v3_v3fl(d, v, -y);
      r_interior->append({x, y, uu, uv, vv, len_squared_v3(d)});
    }
  }
}

struct ProfileCurve {
  const float exponent;
  const bool square;

  explicit ProfileCurve(const float profile)
      : exponent(profile > 0.0f && profile < square_profile ? -2.0f / std::log2(profile) : 0.0f),
        square(profile >= square_profile)
  {
  }

  float across(const float coordinate, const float along) const
  {
    if (square) {
      return coordinate == 1.0f ? along : 1.0f;
    }
    if (exponent < inward_exponent) {
      return coordinate == 0.0f ? along : 0.0f;
    }
    if (coordinate == 0.0f) {
      return 1.0f;
    }
    /* (1 - coordinate^r)^(1/r), preserving the small difference near an endpoint. */
    return std::pow(-std::expm1(exponent * std::log(coordinate)), 1.0f / exponent);
  }

  float squared_error(const ProfileSample &sample) const
  {
    const float x = std::clamp(sample.x, 0.0f, 1.0f);
    const float y = std::clamp(sample.y, 0.0f, 1.0f);
    /* Probe the curve along both frame axes and keep the shorter geometric distance. This also
     * covers the two axis-aligned segments of either square, including at their endpoints. */
    const auto distance_squared = [&](const float dx, const float dy) {
      return sample.uu * dx * dx + 2.0f * sample.uv * dx * dy + sample.vv * dy * dy;
    };
    return sample.plane_distance_squared +
           std::max(0.0f,
                    std::min(distance_squared(sample.x - across(y, x), sample.y - y),
                             distance_squared(sample.x - x, sample.y - across(x, y))));
  }
};

struct ProfileResidual {
  double mean_square;
  float peak_square;
};

static ProfileResidual residuals(const Span<ProfileSample> samples, const ProfileCurve &curve)
{
  double sum = 0.0;
  float peak = 0.0f;
  for (const ProfileSample &sample : samples) {
    const float square = curve.squared_error(sample);
    sum += square;
    peak = std::max(peak, square);
  }
  return {sum / double(samples.size()), peak};
}

template<typename Error>
static float search_profile(const Error &error, const float min_intercept = 0, const float max_intercept = 1)
{
  float best = -1.0f;
  double best_error = std::numeric_limits<double>::infinity();
  const auto error_at = [&](const float profile) {
    const double value = error(ProfileCurve(profile));
    if (value < best_error) {
      best_error = value;
      best = profile;
    }
    return value;
  };
  if (max_intercept >= 1.0f && min_intercept <= 1.0f) {
    error_at(1.0f);
  }
  /* Search by the curve's diagonal intercept (sqrt(profile)), which spaces the candidates by
   * geometric change. Treat the discontinuous square branch separately. */
  constexpr int steps = 16;
  const float limit = std::sqrt(std::nextafter(square_profile, 0.0f));
  const float start = std::max(min_intercept, 0.0f);
  const float end = std::min(max_intercept, limit);
  if (start > end) {
    return best;
  }
  const float step = (end - start) / steps;
  const auto intercept_at = [&](const int i) { return i == steps ? end : start + i * step; };
  const auto at_intercept = [&](const float intercept) {
    return error_at(std::min(intercept * intercept, std::nextafter(square_profile, 0.0f)));
  };
  std::array<double, steps + 1> sampled;
  for (int i = 0; i <= steps; i++) {
    sampled[i] = at_intercept(intercept_at(i));
  }
  /* Axis probes can switch branches between samples. Refine each sampled basin. */
  for (int i = 0; i <= steps; i++) {
    const int first = std::max(i - 1, 0);
    const int last = std::min(i + 1, steps);
    if (sampled[i] > sampled[first] || sampled[i] > sampled[last] ||
        (sampled[i] == sampled[first] && sampled[i] == sampled[last]))
    {
      continue;
    }
    float low = intercept_at(first);
    float high = intercept_at(last);
    for (int iteration = 0; iteration < 21; iteration++) {
      const float a = (2.0f * low + high) / 3.0f;
      const float b = (low + 2.0f * high) / 3.0f;
      const double left = at_intercept(a);
      const double right = at_intercept(b);
      if (left <= right) {
        high = b;
      }
      else {
        low = a;
      }
    }
  }
  return best;
}

float fit_shared_profile(const Span<Span<ProfileSample>> samples, const Span<float> corner_intercepts)
{
  struct Errors {
    double rms;
    double peak;
  };
  const auto errors = [](const ProfileResidual &residual) -> Errors {
    return {std::sqrt(residual.mean_square), std::sqrt(double(residual.peak_square))};
  };
  Vector<Errors> own;
  for (const Span<ProfileSample> strip : samples) {
    const float profile = search_profile([&](const ProfileCurve &curve) {
      return residuals(strip, curve).mean_square;
    });
    if (samples.size() == 1 && corner_intercepts.is_empty()) {
      return profile;
    }
    own.append(errors(residuals(strip, ProfileCurve(profile))));
  }
  const auto worst_excess = [&](const ProfileCurve &curve) {
    double worst = 0.0;
    for (const int i : samples.index_range()) {
      const Errors shared = errors(residuals(samples[i], curve));
      worst = std::max({worst, shared.rms - own[i].rms, shared.peak - own[i].peak});
    }
    return worst;
  };
  float min_intercept = 0.0f, max_intercept = 1.0f;
  for (const float corner : corner_intercepts) {
    min_intercept = std::max(min_intercept, corner - corner_scatter);
    max_intercept = std::min(max_intercept, corner + corner_scatter);
  }
  const float profile = search_profile(worst_excess, min_intercept, max_intercept);
  /* The one-degree support limit projects to 1.745% across a strip. No strip can spend
   * another strip's allowance. The independent fit has already accounted for its own noise. */
  return profile >= 0.0f && worst_excess(ProfileCurve(profile)) <= std::sin(support_angle) ?
             profile : -1.0f;
}

static float profile_intercept(const float profile)
{
  return profile >= square_profile ? 1.0f : std::sqrt(profile);
}

static float group_profile(const Span<Strip> strips,
                           const Span<int> group,
                           const Span<Vector<ProfileSample>> interior)
{
  Vector<Span<ProfileSample>> evidence;
  Vector<float> corners;
  for (const int i : group) {
    if (strips[i].segments <= 1) {
      continue; /* One facet cannot determine the underlying curve. */
    }
    if (!interior[i].is_empty()) {
      evidence.append(interior[i]);
    }
    else if (strips[i].profile >= 0.0f) {
      corners.append(profile_intercept(strips[i].profile));
    }
    else {
      return -1.0f;
    }
  }
  if (!evidence.is_empty()) {
    return fit_shared_profile(evidence, corners);
  }
  if (corners.is_empty()) {
    return 0.5f;
  }
  std::sort(corners.begin(), corners.end());
  if (corners.last() - corners.first() > corner_scatter) {
    return -1.0f;
  }
  const float intercept = corners[corners.size() / 2];
  return intercept * intercept;
}

int choose_rebuild_settings(const MutableSpan<Strip> strips,
                            const Span<int> strip_groups,
                            const Span<Vector<ProfileSample>> interior,
                            const RebevelParams &params,
                            Set<int> &refused)
{
  struct Group {
    int segments = 0;
    Vector<int> strips;
  };
  Map<int, Group> groups;
  const int already_refused = refused.size();
  for (const int i : strips.index_range()) {
    const int group = strip_groups[i];
    if (refused.contains(group)) {
      continue;
    }
    Group &settings = groups.lookup_or_add_default(group);
    const int segments = params.segments > 0 ? params.segments : std::max(strips[i].segments, 1);
    const float width = params.width > 0.0f ? params.width : strips[i].width * params.width_scale;
    if (!(width > 0.0f) || !std::isfinite(width) ||
        (settings.segments > 0 && settings.segments != segments))
    {
      refused.add(group);
      continue;
    }
    settings.segments = segments;
    settings.strips.append(i);
  }
  for (const auto item : groups.items()) {
    if (refused.contains(item.key)) {
      continue;
    }
    float profile = params.profile;
    if (profile < 0.0f) {
      profile = item.value.segments > 1 ?
                    group_profile(strips, item.value.strips, interior) : 0.5f;
    }
    if (profile < 0.0f) {
      refused.add(item.key);
      continue;
    }
    for (const int i : item.value.strips) {
      strips[i].rebuild_profile = profile;
    }
  }
  return refused.size() - already_refused;
}

/**
 * New UVs for the support faces' corners that move to a restored edge or corner. Within one face a
 * UV map is affine, so each face's map is fitted (least squares over its corners, in the face's
 * plane) on the positions before anything moves, and evaluated where its moving corners go: the
 * supports' textures carry on to the sharp edge instead of stretching.
 */
void plan_support_uvs(BMesh *bm,
                             const Vector<Cluster> &clusters,
                             const Set<int> &moving,
                             const Set<BMFace *> &bevel_faces,
                             const Map<BMVert *, int> &cluster_of_vert,
                             Vector<UvUpdate> &r_updates)
{
  const int layers = CustomData_number_of_layers(&bm->ldata, CD_PROP_FLOAT2);
  if (layers == 0) {
    return;
  }
  Set<BMFace *> done;
  for (const int c : moving) {
    for (BMVert *v : clusters[c].verts) {
      BMIter iter;
      BMFace *f;
      BM_ITER_ELEM (f, &iter, v, BM_FACES_OF_VERT) {
        if (bevel_faces.contains(f) || !done.add(f)) {
          continue;
        }
        /* The face's plane frame. */
        float centre[3], e1[3], e2[3];
        BM_face_calc_center_median(f, centre);
        ortho_basis_v3v3_v3(e1, e2, f->no);
        /* Normal equations for uv = a * t + b * s + c, per layer. */
        double ata[3][3] = {{0}};
        Vector<std::array<double, 3>> rows;
        BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
        do {
          float d[3];
          sub_v3_v3v3(d, l->v->co, centre);
          const std::array<double, 3> row = {dot_v3v3(d, e1), dot_v3v3(d, e2), 1.0};
          rows.append(row);
          for (int i = 0; i < 3; i++) {
            for (int j = 0; j < 3; j++) {
              ata[i][j] += row[i] * row[j];
            }
          }
        } while ((l = l->next) != first);
        float m[3][3], m_inv[3][3];
        for (int i = 0; i < 3; i++) {
          for (int j = 0; j < 3; j++) {
            m[i][j] = float(ata[i][j]);
          }
        }
        if (!invert_m3_m3(m_inv, m)) {
          continue;
        }
        for (int layer = 0; layer < layers; layer++) {
          const int offset = CustomData_get_n_offset(&bm->ldata, CD_PROP_FLOAT2, layer);
          float atb[2][3] = {{0}};
          int k = 0;
          l = first;
          do {
            const float *uv = BM_ELEM_CD_GET_FLOAT_P(l, offset);
            for (int i = 0; i < 3; i++) {
              atb[0][i] += float(rows[k][i]) * uv[0];
              atb[1][i] += float(rows[k][i]) * uv[1];
            }
            k++;
          } while ((l = l->next) != first);
          float coef[2][3];
          mul_v3_m3v3(coef[0], m_inv, atb[0]);
          mul_v3_m3v3(coef[1], m_inv, atb[1]);
          l = first;
          do {
            const int *cluster = cluster_of_vert.lookup_ptr(l->v);
            if (cluster == nullptr || !moving.contains(*cluster)) {
              continue;
            }
            float d[3];
            sub_v3_v3v3(d, clusters[*cluster].co, centre);
            const float t = dot_v3v3(d, e1), u = dot_v3v3(d, e2);
            UvUpdate update{l, offset, {0.0f, 0.0f}};
            for (int axis = 0; axis < 2; axis++) {
              update.uv[axis] = coef[axis][0] * t + coef[axis][1] * u + coef[axis][2];
            }
            r_updates.append(update);
          } while ((l = l->next) != first);
        }
      }
    }
  }
}

}  // namespace blender::bmesh::bevel_edit
