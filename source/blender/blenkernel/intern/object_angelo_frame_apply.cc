/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Angelo: whether a multi-user Apply Transform keeps another user's shape and place (doc/angelo/detail_kit.rst,
 * "Native frame"). Blender gives that user the channels it decomposes from local_b * inverse(local_a) (both users'
 * own matrices: the parents cancel) and bakes the active user's applied part into the shared mesh. Whether the
 * user ends where it was is a question about real arithmetic, so it is answered in double precision from the
 * channels: float rounding of Blender's own computation (up to a few hundred float ulps under rotated parents) never
 * decides it; a real change (a shear Blender's channels cannot hold, a zero axis) is refused once it exceeds what the
 * users' float channels can hold (KEPT).
 */

#include <algorithm>
#include <cmath>

#include "BLI_math_matrix_c.hh"
#include "BLI_math_matrix.hh"

#include "BKE_object.hh"
#include "BKE_object_angelo_frame.hh"

#include "DNA_defs.h"
#include "DNA_object_types.h"

namespace blender {

namespace {

/** The column lengths Blender's float decomposition keeps: len_v3 squares a column in float (overflowing past
 * 1.8e19) and normalize_v3 sets a column whose squared length is under 1e-35 to zero (lost under ~3.2e-18). */
constexpr double FLOAT_LENGTH = 1.8e19;
constexpr double FLOAT_SHORTEST = 3.2e-18;

/** Relative change a kept axis or location may show: 8 float ulps, what the users' float channels can hold. The
 * channels themselves are floats, so users scaled "proportionally" or turned "alike" agree only to an ulp or two in
 * real arithmetic (a common rotation with proportional scales measures up to 1.3 ulps); a real change Blender's
 * channels cannot hold is larger (a twelfth of a degree between users on a wall: 24 ulps; a 1/16384 scale moved onto
 * another axis: 512 ulps). Float rounding of Blender's own computation (hundreds of ulps under rotated parents) is
 * not measured at all: this is computed in double. */
constexpr double KEPT = 8.0 * 1.1920928955078125e-7;

bool finite(const double3 &v)
{
  return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z);
}

/** The nearest rotation to \a m (polar factor, Newton's iteration): exact in double for a float rotation, and for the
 * normalized columns of a matrix Blender decomposes. False when \a m is singular or not near a rotation. */
bool polar(const double3x3 &m, double3x3 &r_rotation)
{
  double3x3 r = m;
  for (int i = 0; i < 8; i++) {
    bool ok = false;
    const double3x3 inverse = math::invert(r, ok);
    if (!ok) {
      return false;
    }
    r = (r + math::transpose(inverse)) * 0.5;
  }
  r_rotation = r;
  return math::determinant(r) > 0.5;
}

struct Channels {
  double3 location;  /* loc + dloc */
  double3x3 rotation; /* drot * rot, as a rotation */
  double3 scale;     /* scale * dscale */
};

bool channels(const Object &ob, Channels &r_channels)
{
  float rot[3][3];
  BKE_object_rot_to_mat3(&ob, rot, true);
  if (!polar(double3x3(float3x3(rot)), r_channels.rotation)) {
    return false;
  }
  for (int i = 0; i < 3; i++) {
    r_channels.location[i] = double(ob.loc[i]) + double(ob.dloc[i]);
    r_channels.scale[i] = double(ob.scale[i]) * double(ob.dscale[i]);
  }
  return finite(r_channels.location) && finite(r_channels.scale);
}

double4x4 compose(const double3 &location, const double3x3 &rotation, const double3 &scale)
{
  double4x4 m = double4x4::identity();
  for (int c = 0; c < 3; c++) {
    m[c] = double4(rotation[c] * scale[c], 0.0);
  }
  m.location() = location;
  return m;
}

double3x3 diagonal(const double3 &v)
{
  double3x3 m = double3x3::identity();
  m[0][0] = v.x;
  m[1][1] = v.y;
  m[2][2] = v.z;
  return m;
}

/** apply_objects_matrix (object_transform.cc) in double: the matrix the active user's applied channels move into the
 * mesh. False when only the rotation is applied and its scale cannot be inverted. */
bool bake(const Channels &active, const bool loc, const bool rot, const bool scale, double4x4 &r_bake)
{
  const double3x3 s = diagonal(active.scale);
  double3x3 rs = double3x3::identity();
  bool ok = true;
  if (scale && rot) {
    rs = active.rotation * s;
  }
  else if (scale) {
    rs = s;
  }
  else if (rot) {
    const double3x3 s_inverse = math::invert(s, ok);
    if (!ok) {
      return false;
    }
    rs = s_inverse * active.rotation * s;
  }
  r_bake = double4x4(rs);
  if (loc) {
    double3 location = active.location;
    if (!(scale && rot)) {
      const double3x3 object = active.rotation * s;
      const double3x3 object_inverse = math::invert(object, ok);
      if (!ok) {
        return false;
      }
      location = (rs * object_inverse) * location;
    }
    r_bake.location() = location;
  }
  return true;
}

/** The rotation \a ob ends with once Blender writes \a normalized (the decomposed matrix's columns, each normalized
 * on its own, exactly what mat3_to_rot_size hands on: not the nearest rotation, which differs once the matrix is
 * sheared) into its rotation channels (BKE_object_mat3_to_rot in its rotation mode, the delta rotation taken out)
 * and reads it back: a conversion that loses or invents an angle shows here as Blender would leave it. */
bool stored_rotation(const Object &ob, const double3x3 &normalized, double3x3 &r_rotation)
{
  Object scratch = dna::shallow_copy(ob);
  float written[3][3];
  copy_m3_m3(written, float3x3(normalized).ptr());
  normalize_m3(written);
  BKE_object_mat3_to_rot(&scratch, written, false);
  float back[3][3];
  BKE_object_rot_to_mat3(&scratch, back, true);
  return polar(double3x3(float3x3(back)), r_rotation);
}

/** Blender's inversions on this path succeed: the active user's world matrix (the compensation multiplies by its
 * inverse) and \a ob's parent matrix times its parent inverse (the decomposition takes it out). A failed one gives a
 * zero matrix there, collapsing the user. */
bool inversions_succeed(const Object &ob, const Object &active)
{
  float inverse[4][4];
  if (!invert_m4_m4(inverse, active.object_to_world().ptr())) {
    return false;
  }
  if (ob.parent != nullptr) {
    float parent[4][4], with_inverse[4][4];
    BKE_object_get_parent_matrix(&ob, ob.parent, parent);
    mul_m4_m4m4(with_inverse, parent, ob.parentinv);
    if (!invert_m4_m4(inverse, with_inverse)) {
      return false;
    }
  }
  return true;
}

}  // namespace

bool BKE_object_angelo_frame_shared_apply_keeps(
    const Object &ob, const Object &active, const bool loc, const bool rot, const bool scale)
{
  if (!inversions_succeed(ob, active)) {
    return false;
  }
  Channels own{double3(0.0), double3x3::identity(), double3(1.0)};
  Channels act = own;
  if (!channels(ob, own) || !channels(active, act)) {
    return false;
  }
  const double4x4 before = compose(own.location, own.rotation, own.scale);
  const double4x4 active_local = compose(act.location, act.rotation, act.scale);
  double4x4 shared = double4x4::identity();
  if (!bake(act, loc, rot, scale, shared)) {
    return false;
  }
  bool ok = false;
  const double4x4 active_inverse = math::invert(active_local, ok);
  if (!ok) {
    return false;
  }
  /* What Blender decomposes for this user (BKE_object_apply_mat4_ex: location, then size from the column lengths and
   * the rotation from the normalized columns, both negated for a reflection; deltas are taken out and put back). The
   * compensation multiplies the active user's world inverse by its parent matrix and parent inverse; evaluation
   * ignores a parent inverse once the parent is gone (deleted after Keep Transform), while that product still holds
   * it, so a stale one is part of what this user is given. */
  double4x4 stale = double4x4::identity();
  if (active.parent == nullptr) {
    stale = double4x4(float4x4(active.parentinv));
  }
  const double4x4 given = before * active_inverse * stale;
  const double3x3 linear(given);
  const double sign = math::determinant(linear) < 0.0 ? -1.0 : 1.0;
  double3 size(0.0);
  double3x3 normalized = double3x3::identity();
  for (int c = 0; c < 3; c++) {
    size[c] = math::length(linear[c]);
    if (!(size[c] > FLOAT_SHORTEST) || !(size[c] < FLOAT_LENGTH)) {
      return false; /* An axis Blender's float decomposition would lose or overflow: no channels can hold it. */
    }
    normalized[c] = linear[c] * (sign / size[c]);
  }
  size *= sign;
  if (scale) {
    for (int i = 0; i < 3; i++) {
      if (active.dscale[i] == 0.0f || ob.dscale[i] == 0.0f) {
        return false; /* Blender leaves a zero Delta Scale axis in place: that axis is lost. */
      }
    }
  }
  /* The channels as Blender stores them: floats, the deltas taken out (a scale that overflows its float, or a
   * rotation its mode cannot hold, is what Blender would leave). */
  double3 location = own.location, stored_scale = own.scale;
  if (loc) {
    for (int i = 0; i < 3; i++) {
      location[i] = double(float(given.location()[i] - double(ob.dloc[i]))) + double(ob.dloc[i]);
    }
  }
  if (scale) {
    for (int i = 0; i < 3; i++) {
      const float channel = float(size[i] / double(ob.dscale[i]));
      if (!std::isfinite(channel)) {
        return false;
      }
      stored_scale[i] = double(channel) * double(ob.dscale[i]);
    }
  }
  double3x3 stored = own.rotation;
  if (rot && !stored_rotation(ob, normalized, stored)) {
    return false;
  }
  const double4x4 after = compose(location, stored, stored_scale);
  const double4x4 kept = after * shared;
  /* Compared per axis against its own length and the products that made it, per location component against every
   * magnitude the location was computed from. */
  double reach = math::length(before.location()) + math::length(after.location());
  for (int c = 0; c < 3; c++) {
    const double3 was = before[c].xyz();
    double made = 0.0;
    for (int j = 0; j < 3; j++) {
      made += math::length(after[j].xyz()) * std::abs(shared[c][j]);
    }
    const double length = math::length(was);
    if (!(length > 0.0) || !(math::length(kept[c].xyz() - was) <= KEPT * std::max(length, made))) {
      return false;
    }
    reach += math::length(after[c].xyz()) * std::abs(shared[3][c]);
  }
  reach += math::length(double3(ob.dloc[0], ob.dloc[1], ob.dloc[2]));
  return math::length(kept.location() - before.location()) <= KEPT * reach;
}

}  // namespace blender
