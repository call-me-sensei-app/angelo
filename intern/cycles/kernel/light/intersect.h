/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/types.h"

CCL_NAMESPACE_BEGIN

/* Test the infinite line against the box, so parallel rays need no reciprocal and hits at the
 * current distance are never discarded. Project onto the three separating axes D x axis_i.
 * Allow for roundoff in constructing the box, subtracting the origin and projecting the hit.
 * At scales where squared distances can overflow, leave the decision to the exact lamp test. */
ccl_device_inline bool light_intersects_box(const float3 P,
                                            const float3 D,
                                            const KernelBoundingBox box)
{
  const float3 lo = box.min;
  const float3 hi = box.max;
  const float scale = reduce_max(max(fabs(P), max(fabs(lo), fabs(hi))));
  if (!(scale < 1.0e18f)) {
    return true;
  }
  const float padding = 32.0f * FLT_EPSILON * fmaxf(1.0f, scale);
  const float3 extent = (hi - lo) * 0.5f + make_float3(padding);
  const float3 distance = fabs(cross(D, (hi + lo) * 0.5f - P));
  const float3 a = fabs(D);
  return !(distance.x > a.y * extent.z + a.z * extent.y ||
           distance.y > a.z * extent.x + a.x * extent.z ||
           distance.z > a.x * extent.y + a.y * extent.x);
}

CCL_NAMESPACE_END
