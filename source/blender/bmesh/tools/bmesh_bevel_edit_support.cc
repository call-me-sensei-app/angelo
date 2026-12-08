/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bmesh
 *
 * Find where the support planes around a bevel's cross-section or corner meet.
 */

#include <algorithm>
#include <cmath>
#include <optional>
#include <tuple>

#include "BLI_math_matrix_c.hh"
#include "BLI_math_vector_c.hh"

#include "bmesh_bevel_edit_intern.hh"

namespace blender::bmesh::bevel_edit {

struct SupportGroups {
  Vector<SupportPlane> distinct;
  Vector<SupportPlane> representatives;
};

static std::optional<SupportGroups> support_plane_groups(const Span<SupportPlane> planes,
                                                         const float diameter,
                                                         const float flat_angle)
{
  const float sin_flat = std::sin(flat_angle);
  const float offset_tolerance = sin_flat * diameter;
  /* Sorting puts exact duplicates together, so tessellation does not give a plane extra weight. */
  Vector<SupportPlane> sorted;
  sorted.extend(planes);
  std::sort(sorted.begin(), sorted.end(), [](const SupportPlane &a, const SupportPlane &b) {
    return std::tie(a.normal, a.offset) < std::tie(b.normal, b.offset);
  });
  SupportGroups result;
  Vector<Vector<int>> groups;
  for (const int i : sorted.index_range()) {
    const SupportPlane &plane = sorted[i];
    if (i > 0 && plane.normal == sorted[i - 1].normal && plane.offset == sorted[i - 1].offset) {
      continue;
    }
    result.distinct.append(plane);
    const auto coplanar = [&](const int j) {
      const SupportPlane &other = sorted[j];
      float cross[3];
      cross_v3_v3v3(cross, plane.normal.data(), other.normal.data());
      return dot_v3v3(plane.normal.data(), other.normal.data()) > 0.0f &&
             len_v3(cross) <= sin_flat && std::abs(plane.offset - other.offset) <= offset_tolerance;
    };
    /* Admit coplanarity only when it partitions the planes into disjoint groups. A partial match
     * or a bridge between groups has no partition that both keeps every match and separates
     * every mismatch. Refuse it regardless of which plane was seen first. */
    Vector<int> *match = nullptr;
    for (Vector<int> &members : groups) {
      const int matches = std::count_if(members.begin(), members.end(), coplanar);
      if (matches == 0) {
        continue;
      }
      if (match != nullptr || matches != members.size()) {
        return std::nullopt;
      }
      match = &members;
    }
    if (match == nullptr) {
      groups.append({i});
    }
    else {
      match->append(i);
    }
  }
  for (const Vector<int> &members : groups) {
    double normal[3] = {}, offset = 0.0;
    for (const int i : members) {
      for (const int axis : {0, 1, 2}) {
        normal[axis] += sorted[i].normal[axis];
      }
      offset += sorted[i].offset;
    }
    const double length = std::hypot(normal[0], normal[1], normal[2]);
    if (length == 0.0) {
      result.representatives.append(sorted[members.first()]);
      continue;
    }
    result.representatives.append({{float(normal[0] / length),
                                    float(normal[1] / length),
                                    float(normal[2] / length)},
                                   float(offset / length)});
  }
  return result;
}

int count_support_planes(const Span<SupportPlane> planes,
                         const float diameter,
                         const float flat_angle)
{
  const std::optional<SupportGroups> groups = support_plane_groups(planes, diameter, flat_angle);
  return groups ? groups->representatives.size() : -1;
}

static bool has_support_angle(const Span<SupportPlane> planes)
{
  const float min_sin = std::sin(support_angle);
  for (const int i : planes.index_range()) {
    for (int j = i + 1; j < planes.size(); j++) {
      float cross[3];
      cross_v3_v3v3(cross, planes[i].normal.data(), planes[j].normal.data());
      if (len_v3(cross) >= min_sin) {
        return true;
      }
    }
  }
  return false;
}

Refusal solve_cluster(Cluster &cluster, const Set<BMFace *> &bevel_faces, const float flat_angle)
{
  double centre[3] = {};
  for (BMVert *v : cluster.verts) {
    for (int axis = 0; axis < 3; axis++) {
      centre[axis] += v->co[axis];
    }
  }
  for (double &value : centre) {
    value /= double(cluster.verts.size());
  }
  auto relative_to_centre = [&](const BMVert &v, float r_offset[3]) {
    for (int axis = 0; axis < 3; axis++) {
      r_offset[axis] = float(double(v.co[axis]) - centre[axis]);
    }
  };
  float diameter = 0.0f;
  Set<BMFace *> seen;
  Vector<SupportPlane> planes;
  for (BMVert *v : cluster.verts) {
    float relative[3];
    relative_to_centre(*v, relative);
    diameter = std::max(diameter, 2.0f * len_v3(relative));
    BMIter iter;
    BMFace *face;
    BM_ITER_ELEM (face, &iter, v, BM_FACES_OF_VERT) {
      if (bevel_faces.contains(face) || !seen.add(face)) {
        continue;
      }
      /* The face's median projected on its normal, with no subtraction of large world offsets. */
      const BMLoop *first = BM_FACE_FIRST_LOOP(face);
      const BMLoop *loop = first;
      double offset = 0.0;
      do {
        for (int axis = 0; axis < 3; axis++) {
          offset += (double(loop->v->co[axis]) - centre[axis]) * face->no[axis];
        }
      } while ((loop = loop->next) != first);
      planes.append({{face->no[0], face->no[1], face->no[2]}, float(offset / face->len)});
    }
  }
  if (planes.size() < 2) {
    return Refusal::FewSupports;
  }
  const std::optional<SupportGroups> groups = support_plane_groups(planes, diameter, flat_angle);
  if (!groups) {
    return Refusal::PlanesDisagree;
  }
  const Span<SupportPlane> supports = groups->representatives;
  /* Inspect the angular range of the actual supports. Selecting one sample by its coordinates
   * can move a pair across the cutoff when the same mesh is rigidly turned. */
  if (supports.size() < 2 || !has_support_angle(groups->distinct)) {
    return Refusal::Parallel;
  }
  cluster.support_planes = supports.size();
  /* One equation per classified support. A coplanar fan contributes the same as an n-gon. */
  const float lambda = 1e-6f * float(supports.size());
  float m[3][3] = {{lambda, 0, 0}, {0, lambda, 0}, {0, 0, lambda}};
  float rhs[3] = {};
  for (const SupportPlane &plane : supports) {
    for (int r = 0; r < 3; r++) {
      for (int c = 0; c < 3; c++) {
        m[r][c] += plane.normal[r] * plane.normal[c];
      }
      rhs[r] += plane.normal[r] * plane.offset;
    }
  }
  float m_inv[3][3];
  if (!invert_m3_m3(m_inv, m)) {
    return Refusal::Parallel;
  }
  float relative[3];
  mul_v3_m3v3(relative, m_inv, rhs);
  /* The 170 degree turn limit puts a true corner up to ~5.7 cross-section diameters away. */
  if (len_v3(relative) > 8.0f * diameter + 1e-6f) {
    return Refusal::TooFar;
  }
  for (int axis = 0; axis < 3; axis++) {
    cluster.co[axis] = float(centre[axis] + relative[axis]);
  }
  for (const SupportPlane &plane : planes) {
    cluster.plane_error = std::max(
        cluster.plane_error, std::abs(dot_v3v3(plane.normal.data(), relative) - plane.offset));
  }
  /* Supports that disagree by more than a quarter of the bevel are not one corner. */
  return cluster.plane_error <= 0.25f * diameter + 1e-6f ? Refusal::None : Refusal::PlanesDisagree;
}

}  // namespace blender::bmesh::bevel_edit
