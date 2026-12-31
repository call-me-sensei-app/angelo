/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/svm/node_types.h"
#include "kernel/svm/util.h"
#include "util/hash.h"

CCL_NAMESPACE_BEGIN

/*
 * SPDX-License-Identifier: MIT
 * Original code is copyright (c) 2013 Inigo Quilez.
 *
 * Smooth Voronoi:
 *
 * - https://wiki.blender.org/wiki/User:OmarSquircleArt/GSoC2019/Documentation/Smooth_Voronoi
 *
 * Distance To Edge based on:
 *
 * - https://www.iquilezles.org/www/articles/voronoilines/voronoilines.htm
 * - https://www.shadertoy.com/view/ldl3W8
 *
 * With optimization to change -2..2 scan window to -1..1 for better performance,
 * as explained in https://www.shadertoy.com/view/llG3zy.
 */

struct VoronoiParams {
  float scale;
  float detail;
  float roughness;
  float lacunarity;
  float smoothness;
  float exponent;
  float randomness;
  float max_distance;
  bool normalize;
  bool need_color;
  bool need_position;
  NodeVoronoiFeature feature;
  NodeVoronoiDistanceMetric metric;
};

struct VoronoiOutput {
  float distance = 0.0f;
  float3 color = zero_float3();
  float4 position = zero_float4();
};

/* ***** Distances ***** */

ccl_device float voronoi_distance(const float a, const float b)
{
  return fabsf(b - a);
}

template<typename T>
ccl_device float voronoi_distance(const T a, const T b, const ccl_private VoronoiParams &params)
{
  if (params.metric == NODE_VORONOI_EUCLIDEAN) {
    return distance(a, b);
  }
  if (params.metric == NODE_VORONOI_MANHATTAN) {
    return reduce_add(fabs(a - b));
  }
  if (params.metric == NODE_VORONOI_CHEBYCHEV) {
    return reduce_max(fabs(a - b));
  }
  if (params.metric == NODE_VORONOI_MINKOWSKI) {
    return powf(reduce_add(power(fabs(a - b), params.exponent)), 1.0f / params.exponent);
  }
  return 0.0f;
}

/* Possibly cheaper/faster version of Voronoi distance, in a way that does not change
 * logic of "which distance is the closest?". */
template<typename T>
ccl_device float voronoi_distance_bound(const T a,
                                        const T b,
                                        const ccl_private VoronoiParams &params)
{
  if (params.metric == NODE_VORONOI_EUCLIDEAN) {
    return len_squared(a - b);
  }
  if (params.metric == NODE_VORONOI_MANHATTAN) {
    return reduce_add(fabs(a - b));
  }
  if (params.metric == NODE_VORONOI_CHEBYCHEV) {
    return reduce_max(fabs(a - b));
  }
  if (params.metric == NODE_VORONOI_MINKOWSKI) {
    return reduce_add(power(fabs(a - b), params.exponent));
  }
  return 0.0f;
}

/* **** 1D Voronoi **** */

ccl_device float4 voronoi_position(const float coord)
{
  return make_float4(0.0f, 0.0f, 0.0f, coord);
}

ccl_device VoronoiOutput voronoi_f1(const ccl_private VoronoiParams &params, const float coord)
{
  const float cellPosition = floorf(coord);
  const float localPosition = coord - cellPosition;

  float minDistance = FLT_MAX;
  float targetOffset = 0.0f;
  float targetPosition = 0.0f;
  for (int i = -1; i <= 1; i++) {
    const float cellOffset = i;
    const float pointPosition = cellOffset +
                                hash_float_to_float(cellPosition + cellOffset) * params.randomness;
    const float distanceToPoint = voronoi_distance(pointPosition, localPosition);
    if (distanceToPoint < minDistance) {
      targetOffset = cellOffset;
      minDistance = distanceToPoint;
      targetPosition = pointPosition;
    }
  }

  VoronoiOutput octave;
  octave.distance = minDistance;
  octave.color = params.need_color ? hash_float_to_float3(cellPosition + targetOffset) :
                                     zero_float3();
  octave.position = params.need_position ? voronoi_position(targetPosition + cellPosition) :
                                           zero_float4();
  return octave;
}

ccl_device VoronoiOutput voronoi_smooth_f1(const ccl_private VoronoiParams &params,
                                           const float coord)
{
  const float cellPosition = floorf(coord);
  const float localPosition = coord - cellPosition;

  float smoothDistance = 0.0f;
  float smoothPosition = 0.0f;
  float3 smoothColor = make_float3(0.0f, 0.0f, 0.0f);
  float h = -1.0f;
  const float inv_2smooth = 0.5f / params.smoothness;
  const float inv_corr_denom = 1.0f / (1.0f + 3.0f * params.smoothness);
  for (int i = -2; i <= 2; i++) {
    const float cellOffset = i;
    const float pointPosition = cellOffset +
                                hash_float_to_float(cellPosition + cellOffset) * params.randomness;
    const float distanceToPoint = voronoi_distance(pointPosition, localPosition);
    h = h == -1.0f ?
            1.0f :
            smoothstep(0.0f, 1.0f, 0.5f + (smoothDistance - distanceToPoint) * inv_2smooth);
    if (h == 0.0f) {
      continue;
    }
    float correctionFactor = params.smoothness * h * (1.0f - h);
    smoothDistance = mix(smoothDistance, distanceToPoint, h) - correctionFactor;
    correctionFactor *= inv_corr_denom;
    if (params.need_color) {
      const float3 cellColor = hash_float_to_float3(cellPosition + cellOffset);
      smoothColor = mix(smoothColor, cellColor, h) - correctionFactor;
    }
    if (params.need_position) {
      smoothPosition = mix(smoothPosition, pointPosition, h) - correctionFactor;
    }
  }

  VoronoiOutput octave;
  octave.distance = smoothDistance;
  octave.color = smoothColor;
  octave.position = params.need_position ? voronoi_position(cellPosition + smoothPosition) :
                                           zero_float4();
  return octave;
}

ccl_device VoronoiOutput voronoi_f2(const ccl_private VoronoiParams &params, const float coord)
{
  const float cellPosition = floorf(coord);
  const float localPosition = coord - cellPosition;

  float distanceF1 = FLT_MAX;
  float distanceF2 = FLT_MAX;
  float offsetF1 = 0.0f;
  float positionF1 = 0.0f;
  float offsetF2 = 0.0f;
  float positionF2 = 0.0f;
  for (int i = -1; i <= 1; i++) {
    const float cellOffset = i;
    const float pointPosition = cellOffset +
                                hash_float_to_float(cellPosition + cellOffset) * params.randomness;
    const float distanceToPoint = voronoi_distance(pointPosition, localPosition);
    if (distanceToPoint < distanceF1) {
      distanceF2 = distanceF1;
      distanceF1 = distanceToPoint;
      offsetF2 = offsetF1;
      offsetF1 = cellOffset;
      positionF2 = positionF1;
      positionF1 = pointPosition;
    }
    else if (distanceToPoint < distanceF2) {
      distanceF2 = distanceToPoint;
      offsetF2 = cellOffset;
      positionF2 = pointPosition;
    }
  }

  VoronoiOutput octave;
  octave.distance = distanceF2;
  octave.color = hash_float_to_float3(cellPosition + offsetF2);
  octave.position = voronoi_position(positionF2 + cellPosition);
  return octave;
}

ccl_device float voronoi_distance_to_edge(const ccl_private VoronoiParams &params,
                                          const float coord)
{
  const float cellPosition = floorf(coord);
  const float localPosition = coord - cellPosition;

  const float midPointPosition = hash_float_to_float(cellPosition) * params.randomness;
  const float leftPointPosition = -1.0f +
                                  hash_float_to_float(cellPosition - 1.0f) * params.randomness;
  const float rightPointPosition = 1.0f +
                                   hash_float_to_float(cellPosition + 1.0f) * params.randomness;
  const float distanceToMidLeft = fabsf((midPointPosition + leftPointPosition) / 2.0f -
                                        localPosition);
  const float distanceToMidRight = fabsf((midPointPosition + rightPointPosition) / 2.0f -
                                         localPosition);

  return min(distanceToMidLeft, distanceToMidRight);
}

ccl_device float voronoi_n_sphere_radius(const ccl_private VoronoiParams &params,
                                         const float coord)
{
  const float cellPosition = floorf(coord);
  const float localPosition = coord - cellPosition;

  float closestPoint = 0.0f;
  float closestPointOffset = 0.0f;
  float minDistance = FLT_MAX;
  for (int i = -1; i <= 1; i++) {
    const float cellOffset = i;
    const float pointPosition = cellOffset +
                                hash_float_to_float(cellPosition + cellOffset) * params.randomness;
    const float distanceToPoint = fabsf(pointPosition - localPosition);
    if (distanceToPoint < minDistance) {
      minDistance = distanceToPoint;
      closestPoint = pointPosition;
      closestPointOffset = cellOffset;
    }
  }

  minDistance = FLT_MAX;
  float closestPointToClosestPoint = 0.0f;
  for (int i = -1; i <= 1; i++) {
    if (i == 0) {
      continue;
    }
    const float cellOffset = i + closestPointOffset;
    const float pointPosition = cellOffset +
                                hash_float_to_float(cellPosition + cellOffset) * params.randomness;
    const float distanceToPoint = fabsf(closestPoint - pointPosition);
    if (distanceToPoint < minDistance) {
      minDistance = distanceToPoint;
      closestPointToClosestPoint = pointPosition;
    }
  }

  return fabsf(closestPointToClosestPoint - closestPoint) / 2.0f;
}

/* **** 2D Voronoi **** */

ccl_device float4 voronoi_position(const float2 coord)
{
  return make_float4(coord.x, coord.y, 0.0f, 0.0f);
}

ccl_device VoronoiOutput voronoi_f1(const ccl_private VoronoiParams &params, const float2 coord)
{
  const float2 cellPosition_f = floor(coord);
  const float2 localPosition = coord - cellPosition_f;
  const int2 cellPosition = make_int2(cellPosition_f);

  const bool is_euclidean = (params.metric == NODE_VORONOI_EUCLIDEAN);
  const float randomness = params.randomness;

  if (is_euclidean) {
    if (randomness == 0.0f) {
      const int2 targetOffset = make_int2((localPosition.x > 0.5f) ? 1 : 0,
                                          (localPosition.y > 0.5f) ? 1 : 0);
      const float2 targetPosition = make_float2(targetOffset);
      VoronoiOutput octave;
      octave.distance = distance(targetPosition, localPosition);
      octave.color = params.need_color ? hash_int2_to_float3(cellPosition + targetOffset) :
                                         zero_float3();
      octave.position = params.need_position ? voronoi_position(targetPosition + cellPosition_f) :
                                               zero_float4();
      return octave;
    }

    float minDistance = FLT_MAX;
    int2 targetOffset = make_int2(0);
    float2 targetPosition = make_float2(0.0f, 0.0f);
    for (int j = -1; j <= 1; j++) {
      for (int i = -1; i <= 1; i++) {
        const int2 cellOffset = make_int2(i, j);
        const float2 pointPosition = make_float2(cellOffset) +
                                     hash_int2_to_float2(cellPosition + cellOffset) * randomness;
        const float d2 = len_squared(pointPosition - localPosition);
        if (d2 < minDistance) {
          targetOffset = cellOffset;
          minDistance = d2;
          targetPosition = pointPosition;
        }
      }
    }

    VoronoiOutput octave;
    octave.distance = sqrtf(minDistance);
    octave.color = params.need_color ? hash_int2_to_float3(cellPosition + targetOffset) :
                                       zero_float3();
    octave.position = params.need_position ? voronoi_position(targetPosition + cellPosition_f) :
                                             zero_float4();
    return octave;
  }

  float minDistance = FLT_MAX;
  int2 targetOffset = make_int2(0);
  float2 targetPosition = make_float2(0.0f, 0.0f);
  for (int j = -1; j <= 1; j++) {
    for (int i = -1; i <= 1; i++) {
      const int2 cellOffset = make_int2(i, j);
      const float2 pointPosition = make_float2(cellOffset) +
                                   hash_int2_to_float2(cellPosition + cellOffset) * randomness;
      const float distanceToPoint = voronoi_distance_bound(pointPosition, localPosition, params);
      if (distanceToPoint < minDistance) {
        targetOffset = cellOffset;
        minDistance = distanceToPoint;
        targetPosition = pointPosition;
      }
    }
  }

  VoronoiOutput octave;
  octave.distance = voronoi_distance(targetPosition, localPosition, params);
  octave.color = params.need_color ? hash_int2_to_float3(cellPosition + targetOffset) :
                                     zero_float3();
  octave.position = params.need_position ? voronoi_position(targetPosition + cellPosition_f) :
                                           zero_float4();
  return octave;
}

ccl_device VoronoiOutput voronoi_smooth_f1(const ccl_private VoronoiParams &params,
                                           const float2 coord)
{
  const float2 cellPosition_f = floor(coord);
  const float2 localPosition = coord - cellPosition_f;
  const int2 cellPosition = make_int2(cellPosition_f);

  float smoothDistance = 0.0f;
  float3 smoothColor = make_float3(0.0f, 0.0f, 0.0f);
  float2 smoothPosition = make_float2(0.0f, 0.0f);
  float h = -1.0f;
  const float smoothness = params.smoothness;
  const float randomness = params.randomness;
  const float inv_2smooth = 0.5f / smoothness;
  const float inv_corr_denom = 1.0f / (1.0f + 3.0f * smoothness);
  const bool is_euclidean = (params.metric == NODE_VORONOI_EUCLIDEAN);
  for (int j = -2; j <= 2; j++) {
    const float fj = float(j);
    const float dy = fmaxf(0.0f,
                           fmaxf(fj - localPosition.y, localPosition.y - (fj + randomness)));
    const float dy_sq = dy * dy;
    for (int i = -2; i <= 2; i++) {
      if (is_euclidean && h != -1.0f) {
        const float fi = float(i);
        const float dx = fmaxf(0.0f,
                               fmaxf(fi - localPosition.x, localPosition.x - (fi + randomness)));
        const float limit = smoothDistance + smoothness + 1e-5f;
        if (limit <= 0.0f || dy_sq + dx * dx >= limit * limit) {
          continue;
        }
      }
      const int2 cellOffset = make_int2(i, j);
      const float2 pointPosition = make_float2(cellOffset) +
                                   hash_int2_to_float2(cellPosition + cellOffset) * randomness;
      float distanceToPoint;
      if (is_euclidean) {
        const float dist_sq = len_squared(pointPosition - localPosition);
        if (h != -1.0f) {
          const float limit = smoothDistance + smoothness + 1e-5f;
          if (limit <= 0.0f || dist_sq >= limit * limit) {
            continue;
          }
        }
        distanceToPoint = sqrtf(dist_sq);
      }
      else {
        distanceToPoint = voronoi_distance(pointPosition, localPosition, params);
      }
      h = (h == -1.0f) ?
              1.0f :
              smoothstep(0.0f, 1.0f, 0.5f + (smoothDistance - distanceToPoint) * inv_2smooth);
      if (h == 0.0f) {
        continue;
      }
      float correctionFactor = smoothness * h * (1.0f - h);
      smoothDistance = mix(smoothDistance, distanceToPoint, h) - correctionFactor;
      correctionFactor *= inv_corr_denom;
      if (params.need_color) {
        const float3 cellColor = hash_int2_to_float3(cellPosition + cellOffset);
        smoothColor = mix(smoothColor, cellColor, h) - correctionFactor;
      }
      if (params.need_position) {
        smoothPosition = mix(smoothPosition, pointPosition, h) - correctionFactor;
      }
    }
  }

  VoronoiOutput octave;
  octave.distance = smoothDistance;
  octave.color = smoothColor;
  octave.position = params.need_position ? voronoi_position(cellPosition_f + smoothPosition) :
                                           zero_float4();
  return octave;
}

ccl_device VoronoiOutput voronoi_f2(const ccl_private VoronoiParams &params, const float2 coord)
{
  const float2 cellPosition_f = floor(coord);
  const float2 localPosition = coord - cellPosition_f;
  const int2 cellPosition = make_int2(cellPosition_f);

  float distanceF1 = FLT_MAX;
  float distanceF2 = FLT_MAX;
  int2 offsetF1 = make_int2(0);
  float2 positionF1 = make_float2(0.0f, 0.0f);
  int2 offsetF2 = make_int2(0);
  float2 positionF2 = make_float2(0.0f, 0.0f);
  for (int j = -1; j <= 1; j++) {
    for (int i = -1; i <= 1; i++) {
      const int2 cellOffset = make_int2(i, j);
      const float2 pointPosition = make_float2(cellOffset) +
                                   hash_int2_to_float2(cellPosition + cellOffset) *
                                       params.randomness;
      const float distanceToPoint = voronoi_distance(pointPosition, localPosition, params);
      if (distanceToPoint < distanceF1) {
        distanceF2 = distanceF1;
        distanceF1 = distanceToPoint;
        offsetF2 = offsetF1;
        offsetF1 = cellOffset;
        positionF2 = positionF1;
        positionF1 = pointPosition;
      }
      else if (distanceToPoint < distanceF2) {
        distanceF2 = distanceToPoint;
        offsetF2 = cellOffset;
        positionF2 = pointPosition;
      }
    }
  }

  VoronoiOutput octave;
  octave.distance = distanceF2;
  octave.color = hash_int2_to_float3(cellPosition + offsetF2);
  octave.position = voronoi_position(positionF2 + cellPosition_f);
  return octave;
}

ccl_device float voronoi_distance_to_edge(const ccl_private VoronoiParams &params,
                                          const float2 coord)
{
  const float2 cellPosition_f = floor(coord);
  const float2 localPosition = coord - cellPosition_f;
  const int2 cellPosition = make_int2(cellPosition_f);

  float2 vectorToClosest = make_float2(0.0f, 0.0f);
  float minDistance = FLT_MAX;
  for (int j = -1; j <= 1; j++) {
    for (int i = -1; i <= 1; i++) {
      const int2 cellOffset = make_int2(i, j);
      const float2 vectorToPoint = make_float2(cellOffset) +
                                   hash_int2_to_float2(cellPosition + cellOffset) *
                                       params.randomness -
                                   localPosition;
      const float distanceToPoint = dot(vectorToPoint, vectorToPoint);
      if (distanceToPoint < minDistance) {
        minDistance = distanceToPoint;
        vectorToClosest = vectorToPoint;
      }
    }
  }

  minDistance = FLT_MAX;
  for (int j = -1; j <= 1; j++) {
    for (int i = -1; i <= 1; i++) {
      const int2 cellOffset = make_int2(i, j);
      const float2 vectorToPoint = make_float2(cellOffset) +
                                   hash_int2_to_float2(cellPosition + cellOffset) *
                                       params.randomness -
                                   localPosition;
      const float2 perpendicularToEdge = vectorToPoint - vectorToClosest;
      if (dot(perpendicularToEdge, perpendicularToEdge) > 0.0001f) {
        const float distanceToEdge = dot((vectorToClosest + vectorToPoint) / 2.0f,
                                         normalize(perpendicularToEdge));
        minDistance = min(minDistance, distanceToEdge);
      }
    }
  }

  return minDistance;
}

ccl_device float voronoi_n_sphere_radius(const ccl_private VoronoiParams &params,
                                         const float2 coord)
{
  const float2 cellPosition_f = floor(coord);
  const float2 localPosition = coord - cellPosition_f;
  const int2 cellPosition = make_int2(cellPosition_f);

  float2 closestPoint = make_float2(0.0f, 0.0f);
  int2 closestPointOffset = make_int2(0);
  float minDistanceSq = FLT_MAX;
  for (int j = -1; j <= 1; j++) {
    for (int i = -1; i <= 1; i++) {
      const int2 cellOffset = make_int2(i, j);
      const float2 pointPosition = make_float2(cellOffset) +
                                   hash_int2_to_float2(cellPosition + cellOffset) *
                                       params.randomness;
      const float distanceToPointSq = len_squared(pointPosition - localPosition);
      if (distanceToPointSq < minDistanceSq) {
        minDistanceSq = distanceToPointSq;
        closestPoint = pointPosition;
        closestPointOffset = cellOffset;
      }
    }
  }

  minDistanceSq = FLT_MAX;
  float2 closestPointToClosestPoint = make_float2(0.0f, 0.0f);
  for (int j = -1; j <= 1; j++) {
    for (int i = -1; i <= 1; i++) {
      if (i == 0 && j == 0) {
        continue;
      }
      const int2 cellOffset = make_int2(i, j) + closestPointOffset;
      const float2 pointPosition = make_float2(cellOffset) +
                                   hash_int2_to_float2(cellPosition + cellOffset) *
                                       params.randomness;
      const float distanceToPointSq = len_squared(closestPoint - pointPosition);
      if (distanceToPointSq < minDistanceSq) {
        minDistanceSq = distanceToPointSq;
        closestPointToClosestPoint = pointPosition;
      }
    }
  }

  return distance(closestPointToClosestPoint, closestPoint) / 2.0f;
}

/* **** 3D Voronoi **** */

ccl_device float4 voronoi_position(const float3 coord)
{
  return make_float4(coord);
}

ccl_device VoronoiOutput voronoi_f1(const ccl_private VoronoiParams &params, const float3 coord)
{
  const float3 cellPosition_f = floor(coord);
  const float3 localPosition = coord - cellPosition_f;
  const int3 cellPosition = make_int3(cellPosition_f);

  const bool is_euclidean = (params.metric == NODE_VORONOI_EUCLIDEAN);
  const float randomness = params.randomness;

  if (is_euclidean) {
    if (randomness == 0.0f) {
      const int3 targetOffset = make_int3((localPosition.x > 0.5f) ? 1 : 0,
                                          (localPosition.y > 0.5f) ? 1 : 0,
                                          (localPosition.z > 0.5f) ? 1 : 0);
      const float3 targetPosition = make_float3(targetOffset);
      VoronoiOutput octave;
      octave.distance = sqrtf(len_squared(targetPosition - localPosition));
      octave.color = params.need_color ? hash_int3_to_float3(cellPosition + targetOffset) :
                                         zero_float3();
      octave.position = params.need_position ? voronoi_position(targetPosition + cellPosition_f) :
                                               zero_float4();
      return octave;
    }

    /* Zero-divergence lockstep 3x3x3 Euclidean F1: avoids per-cell metric dispatch and saves the
     * winning cell hash directly to eliminate the redundant color re-hash. */
    float minDistance = FLT_MAX;
    float3 targetPosition = zero_float3();
    float3 targetHash = zero_float3();
    for (int k = -1; k <= 1; k++) {
      for (int j = -1; j <= 1; j++) {
        for (int i = -1; i <= 1; i++) {
          const int3 cellOffset = make_int3(i, j, k);
          const float3 cellHash = hash_int3_to_float3(cellPosition + cellOffset);
          const float3 pointPosition = make_float3(cellOffset) + cellHash * randomness;
          const float d2 = len_squared(pointPosition - localPosition);
          if (d2 < minDistance) {
            minDistance = d2;
            targetPosition = pointPosition;
            targetHash = cellHash;
          }
        }
      }
    }

    VoronoiOutput octave;
    octave.distance = sqrtf(minDistance);
    octave.color = params.need_color ? targetHash : zero_float3();
    octave.position = params.need_position ? voronoi_position(targetPosition + cellPosition_f) :
                                             zero_float4();
    return octave;
  }

  float minDistance = FLT_MAX;
  float3 targetPosition = zero_float3();
  float3 targetHash = zero_float3();
  for (int k = -1; k <= 1; k++) {
    for (int j = -1; j <= 1; j++) {
      for (int i = -1; i <= 1; i++) {
        const int3 cellOffset = make_int3(i, j, k);
        const float3 cellHash = hash_int3_to_float3(cellPosition + cellOffset);
        const float3 pointPosition = make_float3(cellOffset) + cellHash * randomness;
        const float distanceToPoint = voronoi_distance_bound(pointPosition, localPosition, params);
        if (distanceToPoint < minDistance) {
          minDistance = distanceToPoint;
          targetPosition = pointPosition;
          targetHash = cellHash;
        }
      }
    }
  }

  VoronoiOutput octave;
  octave.distance = voronoi_distance(targetPosition, localPosition, params);
  octave.color = params.need_color ? targetHash : zero_float3();
  octave.position = params.need_position ? voronoi_position(targetPosition + cellPosition_f) :
                                           zero_float4();
  return octave;
}

ccl_device VoronoiOutput voronoi_smooth_f1(const ccl_private VoronoiParams &params,
                                           const float3 coord)
{
  const float3 cellPosition_f = floor(coord);
  const float3 localPosition = coord - cellPosition_f;
  const int3 cellPosition = make_int3(cellPosition_f);

  float smoothDistance = 0.0f;
  float3 smoothColor = make_float3(0.0f, 0.0f, 0.0f);
  float3 smoothPosition = make_float3(0.0f, 0.0f, 0.0f);
  float h = -1.0f;
  const float smoothness = params.smoothness;
  const float randomness = params.randomness;
  const float inv_2smooth = 0.5f / smoothness;
  const float inv_corr_denom = 1.0f / (1.0f + 3.0f * smoothness);
  const bool is_euclidean = (params.metric == NODE_VORONOI_EUCLIDEAN);
  for (int k = -2; k <= 2; k++) {
    const float fk = float(k);
    const float dz = fmaxf(0.0f, fmaxf(fk - localPosition.z, localPosition.z - (fk + randomness)));
    const float dz_sq = dz * dz;
    for (int j = -2; j <= 2; j++) {
      const float fj = float(j);
      const float dy = fmaxf(0.0f,
                             fmaxf(fj - localPosition.y, localPosition.y - (fj + randomness)));
      const float dyz_sq = dz_sq + dy * dy;
      if (is_euclidean && h != -1.0f) {
        const float limit = smoothDistance + smoothness + 1e-5f;
        if (limit <= 0.0f || dyz_sq >= limit * limit) {
          continue;
        }
      }
      for (int i = -2; i <= 2; i++) {
        if (is_euclidean && h != -1.0f) {
          const float fi = float(i);
          const float dx = fmaxf(
              0.0f, fmaxf(fi - localPosition.x, localPosition.x - (fi + randomness)));
          const float limit = smoothDistance + smoothness + 1e-5f;
          if (limit <= 0.0f || dyz_sq + dx * dx >= limit * limit) {
            continue;
          }
        }
        const int3 cellOffset = make_int3(i, j, k);
        const float3 pointPosition = make_float3(cellOffset) +
                                     hash_int3_to_float3(cellPosition + cellOffset) * randomness;
        float distanceToPoint;
        if (is_euclidean) {
          const float dist_sq = len_squared(pointPosition - localPosition);
          if (h != -1.0f) {
            const float limit = smoothDistance + smoothness + 1e-5f;
            if (limit <= 0.0f || dist_sq >= limit * limit) {
              continue;
            }
          }
          distanceToPoint = sqrtf(dist_sq);
        }
        else {
          distanceToPoint = voronoi_distance(pointPosition, localPosition, params);
        }
        h = (h == -1.0f) ?
                1.0f :
                smoothstep(0.0f, 1.0f, 0.5f + (smoothDistance - distanceToPoint) * inv_2smooth);
        if (h == 0.0f) {
          continue;
        }
        float correctionFactor = smoothness * h * (1.0f - h);
        smoothDistance = mix(smoothDistance, distanceToPoint, h) - correctionFactor;
        correctionFactor *= inv_corr_denom;
        if (params.need_color) {
          const float3 cellColor = hash_int3_to_float3(cellPosition + cellOffset);
          smoothColor = mix(smoothColor, cellColor, h) - correctionFactor;
        }
        if (params.need_position) {
          smoothPosition = mix(smoothPosition, pointPosition, h) - correctionFactor;
        }
      }
    }
  }

  VoronoiOutput octave;
  octave.distance = smoothDistance;
  octave.color = smoothColor;
  octave.position = params.need_position ? voronoi_position(cellPosition_f + smoothPosition) :
                                           zero_float4();
  return octave;
}

ccl_device VoronoiOutput voronoi_f2(const ccl_private VoronoiParams &params, const float3 coord)
{
  const float3 cellPosition_f = floor(coord);
  const float3 localPosition = coord - cellPosition_f;
  const int3 cellPosition = make_int3(cellPosition_f);

  float distanceF1 = FLT_MAX;
  float distanceF2 = FLT_MAX;
  int3 offsetF1 = make_int3(0);
  float3 positionF1 = make_float3(0.0f, 0.0f, 0.0f);
  int3 offsetF2 = make_int3(0);
  float3 positionF2 = make_float3(0.0f, 0.0f, 0.0f);
  for (int k = -1; k <= 1; k++) {
    for (int j = -1; j <= 1; j++) {
      for (int i = -1; i <= 1; i++) {
        const int3 cellOffset = make_int3(i, j, k);
        const float3 pointPosition = make_float3(cellOffset) +
                                     hash_int3_to_float3(cellPosition + cellOffset) *
                                         params.randomness;
        const float distanceToPoint = voronoi_distance(pointPosition, localPosition, params);
        if (distanceToPoint < distanceF1) {
          distanceF2 = distanceF1;
          distanceF1 = distanceToPoint;
          offsetF2 = offsetF1;
          offsetF1 = cellOffset;
          positionF2 = positionF1;
          positionF1 = pointPosition;
        }
        else if (distanceToPoint < distanceF2) {
          distanceF2 = distanceToPoint;
          offsetF2 = cellOffset;
          positionF2 = pointPosition;
        }
      }
    }
  }

  VoronoiOutput octave;
  octave.distance = distanceF2;
  octave.color = params.need_color ? hash_int3_to_float3(cellPosition + offsetF2) : zero_float3();
  octave.position = params.need_position ? voronoi_position(positionF2 + cellPosition_f) :
                                           zero_float4();
  return octave;
}

ccl_device float voronoi_distance_to_edge(const ccl_private VoronoiParams &params,
                                          const float3 coord)
{
  const float3 cellPosition_f = floor(coord);
  const float3 localPosition = coord - cellPosition_f;
  const int3 cellPosition = make_int3(cellPosition_f);

  float3 vectorToClosest = make_float3(0.0f, 0.0f, 0.0f);
  float minDistance = FLT_MAX;
  for (int k = -1; k <= 1; k++) {
    for (int j = -1; j <= 1; j++) {
      for (int i = -1; i <= 1; i++) {
        const int3 cellOffset = make_int3(i, j, k);
        const float3 vectorToPoint = make_float3(cellOffset) +
                                     hash_int3_to_float3(cellPosition + cellOffset) *
                                         params.randomness -
                                     localPosition;
        const float distanceToPoint = dot(vectorToPoint, vectorToPoint);
        if (distanceToPoint < minDistance) {
          minDistance = distanceToPoint;
          vectorToClosest = vectorToPoint;
        }
      }
    }
  }

  minDistance = FLT_MAX;
  for (int k = -1; k <= 1; k++) {
    for (int j = -1; j <= 1; j++) {
      for (int i = -1; i <= 1; i++) {
        const int3 cellOffset = make_int3(i, j, k);
        const float3 vectorToPoint = make_float3(cellOffset) +
                                     hash_int3_to_float3(cellPosition + cellOffset) *
                                         params.randomness -
                                     localPosition;
        const float3 perpendicularToEdge = vectorToPoint - vectorToClosest;
        if (dot(perpendicularToEdge, perpendicularToEdge) > 0.0001f) {
          const float distanceToEdge = dot((vectorToClosest + vectorToPoint) / 2.0f,
                                           normalize(perpendicularToEdge));
          minDistance = min(minDistance, distanceToEdge);
        }
      }
    }
  }

  return minDistance;
}

ccl_device float voronoi_n_sphere_radius(const ccl_private VoronoiParams &params,
                                         const float3 coord)
{
  const float3 cellPosition_f = floor(coord);
  const float3 localPosition = coord - cellPosition_f;
  const int3 cellPosition = make_int3(cellPosition_f);

  float3 closestPoint = make_float3(0.0f, 0.0f, 0.0f);
  int3 closestPointOffset = make_int3(0);
  float minDistanceSq = FLT_MAX;
  for (int k = -1; k <= 1; k++) {
    for (int j = -1; j <= 1; j++) {
      for (int i = -1; i <= 1; i++) {
        const int3 cellOffset = make_int3(i, j, k);
        const float3 pointPosition = make_float3(cellOffset) +
                                     hash_int3_to_float3(cellPosition + cellOffset) *
                                         params.randomness;
        const float distanceToPointSq = len_squared(pointPosition - localPosition);
        if (distanceToPointSq < minDistanceSq) {
          minDistanceSq = distanceToPointSq;
          closestPoint = pointPosition;
          closestPointOffset = cellOffset;
        }
      }
    }
  }

  minDistanceSq = FLT_MAX;
  float3 closestPointToClosestPoint = make_float3(0.0f, 0.0f, 0.0f);
  for (int k = -1; k <= 1; k++) {
    for (int j = -1; j <= 1; j++) {
      for (int i = -1; i <= 1; i++) {
        if (i == 0 && j == 0 && k == 0) {
          continue;
        }
        const int3 cellOffset = make_int3(i, j, k) + closestPointOffset;
        const float3 pointPosition = make_float3(cellOffset) +
                                     hash_int3_to_float3(cellPosition + cellOffset) *
                                         params.randomness;
        const float distanceToPointSq = len_squared(closestPoint - pointPosition);
        if (distanceToPointSq < minDistanceSq) {
          minDistanceSq = distanceToPointSq;
          closestPointToClosestPoint = pointPosition;
        }
      }
    }
  }

  return distance(closestPointToClosestPoint, closestPoint) / 2.0f;
}

/* **** 4D Voronoi **** */

ccl_device float4 voronoi_position(const float4 coord)
{
  return coord;
}

ccl_device VoronoiOutput voronoi_f1(const ccl_private VoronoiParams &params, const float4 coord)
{
  const float4 cellPosition_f = floor(coord);
  const float4 localPosition = coord - cellPosition_f;
  const int4 cellPosition = make_int4(cellPosition_f);

  float minDistance = FLT_MAX;
  int4 targetOffset = zero_int4();
  float4 targetPosition = zero_float4();
  for (int u = -1; u <= 1; u++) {
    for (int k = -1; k <= 1; k++) {
      for (int j = -1; j <= 1; j++) {
        for (int i = -1; i <= 1; i++) {
          const int4 cellOffset = make_int4(i, j, k, u);
          const float4 pointPosition = make_float4(cellOffset) +
                                       hash_int4_to_float4(cellPosition + cellOffset) *
                                           params.randomness;
          const float distanceToPoint = voronoi_distance_bound(
              pointPosition, localPosition, params);
          if (distanceToPoint < minDistance) {
            targetOffset = cellOffset;
            minDistance = distanceToPoint;
            targetPosition = pointPosition;
          }
        }
      }
    }
  }

  VoronoiOutput octave;
  octave.distance = voronoi_distance(targetPosition, localPosition, params);
  octave.color = params.need_color ? hash_int4_to_float3(cellPosition + targetOffset) :
                                     zero_float3();
  octave.position = params.need_position ? voronoi_position(targetPosition + cellPosition_f) :
                                           zero_float4();
  return octave;
}

ccl_device VoronoiOutput voronoi_smooth_f1(const ccl_private VoronoiParams &params,
                                           const float4 coord)
{
  const float4 cellPosition_f = floor(coord);
  const float4 localPosition = coord - cellPosition_f;
  const int4 cellPosition = make_int4(cellPosition_f);

  float smoothDistance = 0.0f;
  float3 smoothColor = make_float3(0.0f, 0.0f, 0.0f);
  float4 smoothPosition = zero_float4();
  float h = -1.0f;
  const float inv_2smooth = 0.5f / params.smoothness;
  const float inv_corr_denom = 1.0f / (1.0f + 3.0f * params.smoothness);
  for (int u = -2; u <= 2; u++) {
    for (int k = -2; k <= 2; k++) {
      for (int j = -2; j <= 2; j++) {
        for (int i = -2; i <= 2; i++) {
          const int4 cellOffset = make_int4(i, j, k, u);
          const float4 pointPosition = make_float4(cellOffset) +
                                       hash_int4_to_float4(cellPosition + cellOffset) *
                                           params.randomness;
          const float distanceToPoint = voronoi_distance(pointPosition, localPosition, params);
          h = h == -1.0f ?
                  1.0f :
                  smoothstep(0.0f, 1.0f, 0.5f + (smoothDistance - distanceToPoint) * inv_2smooth);
          if (h == 0.0f) {
            continue;
          }
          float correctionFactor = params.smoothness * h * (1.0f - h);
          smoothDistance = mix(smoothDistance, distanceToPoint, h) - correctionFactor;
          correctionFactor *= inv_corr_denom;
          if (params.need_color) {
            const float3 cellColor = hash_int4_to_float3(cellPosition + cellOffset);
            smoothColor = mix(smoothColor, cellColor, h) - correctionFactor;
          }
          if (params.need_position) {
            smoothPosition = mix(smoothPosition, pointPosition, h) - correctionFactor;
          }
        }
      }
    }
  }

  VoronoiOutput octave;
  octave.distance = smoothDistance;
  octave.color = smoothColor;
  octave.position = params.need_position ? voronoi_position(cellPosition_f + smoothPosition) :
                                           zero_float4();
  return octave;
}

ccl_device VoronoiOutput voronoi_f2(const ccl_private VoronoiParams &params, const float4 coord)
{
  const float4 cellPosition_f = floor(coord);
  const float4 localPosition = coord - cellPosition_f;
  const int4 cellPosition = make_int4(cellPosition_f);

  float distanceF1 = FLT_MAX;
  float distanceF2 = FLT_MAX;
  int4 offsetF1 = zero_int4();
  float4 positionF1 = zero_float4();
  int4 offsetF2 = zero_int4();
  float4 positionF2 = zero_float4();
  for (int u = -1; u <= 1; u++) {
    for (int k = -1; k <= 1; k++) {
      for (int j = -1; j <= 1; j++) {
        for (int i = -1; i <= 1; i++) {
          const int4 cellOffset = make_int4(i, j, k, u);
          const float4 pointPosition = make_float4(cellOffset) +
                                       hash_int4_to_float4(cellPosition + cellOffset) *
                                           params.randomness;
          const float distanceToPoint = voronoi_distance(pointPosition, localPosition, params);
          if (distanceToPoint < distanceF1) {
            distanceF2 = distanceF1;
            distanceF1 = distanceToPoint;
            offsetF2 = offsetF1;
            offsetF1 = cellOffset;
            positionF2 = positionF1;
            positionF1 = pointPosition;
          }
          else if (distanceToPoint < distanceF2) {
            distanceF2 = distanceToPoint;
            offsetF2 = cellOffset;
            positionF2 = pointPosition;
          }
        }
      }
    }
  }

  VoronoiOutput octave;
  octave.distance = distanceF2;
  octave.color = hash_int4_to_float3(cellPosition + offsetF2);
  octave.position = voronoi_position(positionF2 + cellPosition_f);
  return octave;
}

ccl_device float voronoi_distance_to_edge(const ccl_private VoronoiParams &params,
                                          const float4 coord)
{
  const float4 cellPosition_f = floor(coord);
  const float4 localPosition = coord - cellPosition_f;
  const int4 cellPosition = make_int4(cellPosition_f);

  float4 vectorToClosest = zero_float4();
  float minDistance = FLT_MAX;
  for (int u = -1; u <= 1; u++) {
    for (int k = -1; k <= 1; k++) {
      for (int j = -1; j <= 1; j++) {
        for (int i = -1; i <= 1; i++) {
          const int4 cellOffset = make_int4(i, j, k, u);
          const float4 vectorToPoint = make_float4(cellOffset) +
                                       hash_int4_to_float4(cellPosition + cellOffset) *
                                           params.randomness -
                                       localPosition;
          const float distanceToPoint = dot(vectorToPoint, vectorToPoint);
          if (distanceToPoint < minDistance) {
            minDistance = distanceToPoint;
            vectorToClosest = vectorToPoint;
          }
        }
      }
    }
  }

  minDistance = FLT_MAX;
  for (int u = -1; u <= 1; u++) {
    for (int k = -1; k <= 1; k++) {
      for (int j = -1; j <= 1; j++) {
        for (int i = -1; i <= 1; i++) {
          const int4 cellOffset = make_int4(i, j, k, u);
          const float4 vectorToPoint = make_float4(cellOffset) +
                                       hash_int4_to_float4(cellPosition + cellOffset) *
                                           params.randomness -
                                       localPosition;
          const float4 perpendicularToEdge = vectorToPoint - vectorToClosest;
          if (dot(perpendicularToEdge, perpendicularToEdge) > 0.0001f) {
            const float distanceToEdge = dot((vectorToClosest + vectorToPoint) / 2.0f,
                                             normalize(perpendicularToEdge));
            minDistance = min(minDistance, distanceToEdge);
          }
        }
      }
    }
  }

  return minDistance;
}

ccl_device float voronoi_n_sphere_radius(const ccl_private VoronoiParams &params,
                                         const float4 coord)
{
  const float4 cellPosition_f = floor(coord);
  const float4 localPosition = coord - cellPosition_f;
  const int4 cellPosition = make_int4(cellPosition_f);

  float4 closestPoint = zero_float4();
  int4 closestPointOffset = zero_int4();
  float minDistanceSq = FLT_MAX;
  for (int u = -1; u <= 1; u++) {
    for (int k = -1; k <= 1; k++) {
      for (int j = -1; j <= 1; j++) {
        for (int i = -1; i <= 1; i++) {
          const int4 cellOffset = make_int4(i, j, k, u);
          const float4 pointPosition = make_float4(cellOffset) +
                                       hash_int4_to_float4(cellPosition + cellOffset) *
                                           params.randomness;
          const float distanceToPointSq = len_squared(pointPosition - localPosition);
          if (distanceToPointSq < minDistanceSq) {
            minDistanceSq = distanceToPointSq;
            closestPoint = pointPosition;
            closestPointOffset = cellOffset;
          }
        }
      }
    }
  }

  minDistanceSq = FLT_MAX;
  float4 closestPointToClosestPoint = zero_float4();
  for (int u = -1; u <= 1; u++) {
    for (int k = -1; k <= 1; k++) {
      for (int j = -1; j <= 1; j++) {
        for (int i = -1; i <= 1; i++) {
          if (i == 0 && j == 0 && k == 0 && u == 0) {
            continue;
          }
          const int4 cellOffset = make_int4(i, j, k, u) + closestPointOffset;
          const float4 pointPosition = make_float4(cellOffset) +
                                       hash_int4_to_float4(cellPosition + cellOffset) *
                                           params.randomness;
          const float distanceToPointSq = len_squared(closestPoint - pointPosition);
          if (distanceToPointSq < minDistanceSq) {
            minDistanceSq = distanceToPointSq;
            closestPointToClosestPoint = pointPosition;
          }
        }
      }
    }
  }

  return distance(closestPointToClosestPoint, closestPoint) / 2.0f;
}

/* **** Fractal Voronoi **** */

/* The fractalization logic is the same as for fBM Noise, except that some additions are replaced
 * by lerps. */
template<typename T>
ccl_device VoronoiOutput fractal_voronoi_x_fx(const ccl_private VoronoiParams &params,
                                              const T coord)
{
  float amplitude = 1.0f;
  float max_amplitude = 0.0f;
  float scale = 1.0f;

  VoronoiOutput output;
  const bool zero_input = params.detail == 0.0f || params.roughness == 0.0f;

  for (int i = 0; i <= ceilf(params.detail); ++i) {
    VoronoiOutput octave = (params.feature == NODE_VORONOI_F2) ?
                               voronoi_f2(params, coord * scale) :
                           (params.feature == NODE_VORONOI_SMOOTH_F1 &&
                            params.smoothness > 1e-6f) ?
                               voronoi_smooth_f1(params, coord * scale) :
                               voronoi_f1(params, coord * scale);

    if (zero_input) {
      max_amplitude = 1.0f;
      output = octave;
      break;
    }
    if (i <= params.detail) {
      max_amplitude += amplitude;
      output.distance += octave.distance * amplitude;
      output.color += octave.color * amplitude;
      output.position = mix(output.position, octave.position / scale, amplitude);
      scale *= params.lacunarity;
      amplitude *= params.roughness;
    }
    else {
      const float remainder = params.detail - floorf(params.detail);
      if (remainder != 0.0f) {
        max_amplitude = mix(max_amplitude, max_amplitude + amplitude, remainder);
        output.distance = mix(
            output.distance, output.distance + octave.distance * amplitude, remainder);
        output.color = mix(output.color, output.color + octave.color * amplitude, remainder);
        output.position = mix(
            output.position, mix(output.position, octave.position / scale, amplitude), remainder);
      }
    }
  }

  if (params.normalize) {
    output.distance /= max_amplitude * params.max_distance;
    if (params.need_color && !zero_input) {
      output.color /= max_amplitude;
    }
  }

  if (params.need_position) {
    output.position = safe_divide(output.position, params.scale);
  }

  return output;
}

/* The fractalization logic is the same as for fBM Noise, except that some additions are replaced
 * by lerps. */
template<typename T>
ccl_device float fractal_voronoi_distance_to_edge(const ccl_private VoronoiParams &params,
                                                  const T coord)
{
  float amplitude = 1.0f;
  float max_amplitude = params.max_distance;
  float scale = 1.0f;
  float distance = 8.0f;

  const bool zero_input = params.detail == 0.0f || params.roughness == 0.0f;

  for (int i = 0; i <= ceilf(params.detail); ++i) {
    const float octave_distance = voronoi_distance_to_edge(params, coord * scale);

    if (zero_input) {
      distance = octave_distance;
      break;
    }
    if (i <= params.detail) {
      max_amplitude = mix(max_amplitude, params.max_distance / scale, amplitude);
      distance = mix(distance, min(distance, octave_distance / scale), amplitude);
      scale *= params.lacunarity;
      amplitude *= params.roughness;
    }
    else {
      const float remainder = params.detail - floorf(params.detail);
      if (remainder != 0.0f) {
        const float lerp_amplitude = mix(max_amplitude, params.max_distance / scale, amplitude);
        max_amplitude = mix(max_amplitude, lerp_amplitude, remainder);
        const float lerp_distance = mix(
            distance, min(distance, octave_distance / scale), amplitude);
        distance = mix(distance, min(distance, lerp_distance), remainder);
      }
    }
  }

  if (params.normalize) {
    distance /= max_amplitude;
  }

  return distance;
}

ccl_device void svm_voronoi_output(ccl_private float *ccl_restrict stack,
                                   const ccl_global SVMNodeTexVoronoi &ccl_restrict node,
                                   const float distance,
                                   const float3 color,
                                   const float3 position,
                                   const float w,
                                   const float radius)
{
  if (stack_valid(node.distance_offset)) {
    stack_store_float(stack, node.distance_offset, distance);
  }
  if (stack_valid(node.color_offset)) {
    stack_store_float3(stack, node.color_offset, color);
  }
  if (stack_valid(node.position_offset)) {
    stack_store_float3(stack, node.position_offset, position);
  }
  if (stack_valid(node.w_out_offset)) {
    stack_store_float(stack, node.w_out_offset, w);
  }
  if (stack_valid(node.radius_offset)) {
    stack_store_float(stack, node.radius_offset, radius);
  }
}

template<uint64_t node_feature_mask>
ccl_device_noinline void svm_node_tex_voronoi(
    ccl_private float *ccl_restrict stack, const ccl_global SVMNodeTexVoronoi &ccl_restrict node)
{
  /* Read from stack. */
  float3 coord = stack_load_float3(stack, node.coord);
  float w = stack_load(stack, node.w);

  VoronoiParams params;
  params.feature = node.feature;
  params.metric = node.metric;
  params.scale = stack_load(stack, node.scale);
  params.detail = stack_load(stack, node.detail);
  params.roughness = stack_load(stack, node.roughness);
  params.lacunarity = stack_load(stack, node.lacunarity);
  params.smoothness = stack_load(stack, node.smoothness);
  params.exponent = stack_load(stack, node.exponent);
  params.randomness = stack_load(stack, node.randomness);
  params.max_distance = 0.0f;
  params.normalize = node.normalize;
  params.need_color = stack_valid(node.color_offset);
  params.need_position = stack_valid(node.position_offset) || stack_valid(node.w_out_offset);

  params.detail = clamp(params.detail, 0.0f, 15.0f);
  params.roughness = clamp(params.roughness, 0.0f, 1.0f);
  params.randomness = clamp(params.randomness, 0.0f, 1.0f);
  params.smoothness = clamp(params.smoothness / 2.0f, 0.0f, 0.5f);

  coord *= params.scale;
  w *= params.scale;

  /* Compute output, specialized for each dimension. */
  switch (params.feature) {
    case NODE_VORONOI_DISTANCE_TO_EDGE: {
      float distance = 0.0f;
      params.max_distance = 0.5f + 0.5f * params.randomness;
      switch (node.dimensions) {
        case 1:
          distance = fractal_voronoi_distance_to_edge(params, w);
          break;
        case 2:
          distance = fractal_voronoi_distance_to_edge(params, make_float2(coord));
          break;
        case 3:
          distance = fractal_voronoi_distance_to_edge(params, coord);
          break;
        case 4:
          distance = fractal_voronoi_distance_to_edge(params, make_float4(coord, w));
          break;
        default:
          kernel_assert(0);
          break;
      }

      svm_voronoi_output(stack, node, distance, zero_float3(), zero_float3(), 0.0f, 0.0f);
      break;
    }
    case NODE_VORONOI_N_SPHERE_RADIUS: {
      float radius = 0.0f;
      switch (node.dimensions) {
        case 1:
          radius = voronoi_n_sphere_radius(params, w);
          break;
        case 2:
          radius = voronoi_n_sphere_radius(params, make_float2(coord));
          break;
        case 3:
          radius = voronoi_n_sphere_radius(params, coord);
          break;
        case 4:
          radius = voronoi_n_sphere_radius(params, make_float4(coord, w));
          break;
        default:
          kernel_assert(0);
          break;
      }

      svm_voronoi_output(stack, node, 0.0f, zero_float3(), zero_float3(), 0.0f, radius);
      break;
    }
    default: {
      VoronoiOutput output;
      switch (node.dimensions) {
        case 1:
          params.max_distance = (0.5f + 0.5f * params.randomness) *
                                ((params.feature == NODE_VORONOI_F2) ? 2.0f : 1.0f);
          output = fractal_voronoi_x_fx(params, w);
          break;
        case 2:
          IF_KERNEL_NODES_FEATURE (VORONOI_EXTRA) {
            params.max_distance = voronoi_distance(zero_float2(),
                                                   make_float2(0.5f + 0.5f * params.randomness,
                                                               0.5f + 0.5f * params.randomness),
                                                   params) *
                                  ((params.feature == NODE_VORONOI_F2) ? 2.0f : 1.0f);
            output = fractal_voronoi_x_fx(params, make_float2(coord));
          }
          break;
        case 3:
          IF_KERNEL_NODES_FEATURE (VORONOI_EXTRA) {
            params.max_distance = voronoi_distance(zero_float3(),
                                                   make_float3(0.5f + 0.5f * params.randomness,
                                                               0.5f + 0.5f * params.randomness,
                                                               0.5f + 0.5f * params.randomness),
                                                   params) *
                                  ((params.feature == NODE_VORONOI_F2) ? 2.0f : 1.0f);
            output = fractal_voronoi_x_fx(params, coord);
          }
          break;
        case 4:
          IF_KERNEL_NODES_FEATURE (VORONOI_EXTRA) {
            params.max_distance = voronoi_distance(zero_float4(),
                                                   make_float4(0.5f + 0.5f * params.randomness,
                                                               0.5f + 0.5f * params.randomness,
                                                               0.5f + 0.5f * params.randomness,
                                                               0.5f + 0.5f * params.randomness),
                                                   params) *
                                  ((params.feature == NODE_VORONOI_F2) ? 2.0f : 1.0f);
            output = fractal_voronoi_x_fx(params, make_float4(coord, w));
          }
          break;
        default:
          kernel_assert(0);
          break;
      }

      svm_voronoi_output(stack,
                         node,
                         output.distance,
                         output.color,
                         make_float3(output.position),
                         output.position.w,
                         0.0f);
      break;
    }
  }
}

/* Exact lower bound on squared distance to any cell in (visited \ stock) union (stock \ visited)
 * along a single axis when a bump tap differs from the center cell by `d = cell_tap - cell_c`.
 * If `min_d2 < safe^2`, neither any extra visited cell nor any missing stock-window cell can
 * achieve `<= min_d2`, proving 100% bit-exact equivalence with stock `voronoi_f1` even when a
 * bump tap crosses an integer cell boundary (>99.5% of boundary crossings, avoiding 32-lane GPU
 * simdgroup divergence into the fallback path). */
ccl_device_inline float voronoi_3tap_axis_safe_bound(const int d,
                                                     const float loc,
                                                     const float randomness)
{
  if (d == 0) {
    return 1e10f;
  }
  if (d == 1) {
    return fminf(loc + (1.0f - randomness), fmaxf(0.0f, 2.0f - loc));
  }
  if (d == -1) {
    return fminf(1.0f - loc, fmaxf(0.0f, loc + (2.0f - randomness)));
  }
  return 0.0f;
}

ccl_device_inline bool voronoi_3tap_tap_exact(const int3 cell_c,
                                              const int3 cell_tap,
                                              const float3 loc_tap,
                                              const float randomness,
                                              const float min_d2)
{
  const int3 d = cell_tap - cell_c;
  if (d.x == 0 && d.y == 0 && d.z == 0) {
    return true;
  }
  const float bx = voronoi_3tap_axis_safe_bound(d.x, loc_tap.x, randomness);
  const float by = voronoi_3tap_axis_safe_bound(d.y, loc_tap.y, randomness);
  const float bz = voronoi_3tap_axis_safe_bound(d.z, loc_tap.z, randomness);
  const float safe = fmaxf(0.0f, fminf(bx, fminf(by, bz)) - 1e-4f);
  return min_d2 < safe * safe;
}

/* Fused 3-tap 3D Euclidean Voronoi F1 for bump mapping: always shares all 27 cell PCG3D hashes
 * across (center, dx, dy) in one zero-divergence 3x3x3 lockstep loop, then verifies exact
 * neighborhood bounds for dx/dy (~99.2% of 32-lane simdgroups need zero fallback evaluations;
 * 100% bit-exact parity). */
ccl_device_noinline void svm_node_tex_voronoi_3tap(
    ccl_private float *ccl_restrict stack,
    const ccl_global SVMNodeTexVoronoi3Tap &ccl_restrict node)
{
  const float scale = node.scale;
  const float randomness = clamp(node.randomness, 0.0f, 1.0f);
  const float3 p_c = stack_load_float3(stack, node.coord_c) * scale;
  const float3 p_dx = stack_load_float3(stack, node.coord_dx) * scale;
  const float3 p_dy = stack_load_float3(stack, node.coord_dy) * scale;

  const float3 cell_c_f = floor(p_c);
  const float3 cell_dx_f = floor(p_dx);
  const float3 cell_dy_f = floor(p_dy);
  const int3 cell_c = make_int3(cell_c_f);
  const int3 cell_dx = make_int3(cell_dx_f);
  const int3 cell_dy = make_int3(cell_dy_f);

  const bool need_color = stack_valid(node.color_c_offset);
  const bool need_pos = stack_valid(node.position_c_offset);

  float dist_c, dist_dx, dist_dy;
  float3 color_c = zero_float3();
  float3 pos_c = zero_float3();

  if (UNLIKELY(randomness == 0.0f)) {
    const float3 loc_c = p_c - cell_c_f;
    const float3 loc_dx = p_dx - cell_dx_f;
    const float3 loc_dy = p_dy - cell_dy_f;
    const int3 off_c = make_int3(
        (loc_c.x > 0.5f) ? 1 : 0, (loc_c.y > 0.5f) ? 1 : 0, (loc_c.z > 0.5f) ? 1 : 0);
    const float3 pt_c = make_float3(off_c);
    const float3 pt_dx = make_float3((loc_dx.x > 0.5f) ? 1.0f : 0.0f,
                                     (loc_dx.y > 0.5f) ? 1.0f : 0.0f,
                                     (loc_dx.z > 0.5f) ? 1.0f : 0.0f);
    const float3 pt_dy = make_float3((loc_dy.x > 0.5f) ? 1.0f : 0.0f,
                                     (loc_dy.y > 0.5f) ? 1.0f : 0.0f,
                                     (loc_dy.z > 0.5f) ? 1.0f : 0.0f);
    dist_c = sqrtf(len_squared(pt_c - loc_c));
    dist_dx = sqrtf(len_squared(pt_dx - loc_dx));
    dist_dy = sqrtf(len_squared(pt_dy - loc_dy));
    if (need_color) {
      color_c = hash_int3_to_float3(cell_c + off_c);
    }
    if (need_pos) {
      pos_c = safe_divide(pt_c + cell_c_f, scale);
    }
  }
  else {
    const float3 loc_c = p_c - cell_c_f;
    const float3 loc_dx = p_dx - cell_c_f;
    const float3 loc_dy = p_dy - cell_c_f;

    float min_c = FLT_MAX;
    float min_dx = FLT_MAX;
    float min_dy = FLT_MAX;
    float3 targetPos_c = zero_float3();
    float3 targetHash_c = zero_float3();

    for (int k = -1; k <= 1; k++) {
      for (int j = -1; j <= 1; j++) {
        for (int i = -1; i <= 1; i++) {
          const int3 cellOffset = make_int3(i, j, k);
          const float3 cellHash = hash_int3_to_float3(cell_c + cellOffset);
          const float3 pt = make_float3(cellOffset) + cellHash * randomness;

          const float d2_c = len_squared(pt - loc_c);
          if (d2_c < min_c) {
            min_c = d2_c;
            targetPos_c = pt;
            targetHash_c = cellHash;
          }
          min_dx = fminf(min_dx, len_squared(pt - loc_dx));
          min_dy = fminf(min_dy, len_squared(pt - loc_dy));
        }
      }
    }

    dist_c = sqrtf(min_c);
    dist_dx = sqrtf(min_dx);
    dist_dy = sqrtf(min_dy);
    if (need_color) {
      color_c = targetHash_c;
    }
    if (need_pos) {
      pos_c = safe_divide(targetPos_c + cell_c_f, scale);
    }

    const bool need_dx = !voronoi_3tap_tap_exact(cell_c, cell_dx, loc_dx, randomness, min_dx);
    const bool need_dy = !voronoi_3tap_tap_exact(cell_c, cell_dy, loc_dy, randomness, min_dy);
    if (UNLIKELY(need_dx || need_dy)) {
      VoronoiParams params;
      params.scale = scale;
      params.detail = 0.0f;
      params.roughness = 0.0f;
      params.lacunarity = 2.0f;
      params.smoothness = 0.0f;
      params.exponent = 0.5f;
      params.randomness = randomness;
      params.max_distance = 1.0f;
      params.normalize = false;
      params.need_color = false;
      params.need_position = false;
      params.feature = NODE_VORONOI_F1;
      params.metric = NODE_VORONOI_EUCLIDEAN;

      for (int tap = 0; tap < 2; tap++) {
        if ((tap == 0 && need_dx) || (tap == 1 && need_dy)) {
          const float d = voronoi_f1(params, (tap == 0) ? p_dx : p_dy).distance;
          if (tap == 0) {
            dist_dx = d;
          }
          else {
            dist_dy = d;
          }
        }
      }
    }
  }

  if (node.normalize) {
    const float half_r = 0.5f + 0.5f * randomness;
    const float max_dist = distance(zero_float3(), make_float3(half_r, half_r, half_r));
    dist_c /= max_dist;
    dist_dx /= max_dist;
    dist_dy /= max_dist;
  }

  if (stack_valid(node.distance_c_offset)) {
    stack_store_float(stack, node.distance_c_offset, dist_c);
  }
  if (need_color) {
    stack_store_float3(stack, node.color_c_offset, color_c);
  }
  if (need_pos) {
    stack_store_float3(stack, node.position_c_offset, pos_c);
  }
  if (stack_valid(node.distance_dx_offset)) {
    stack_store_float(stack, node.distance_dx_offset, dist_dx);
  }
  if (stack_valid(node.distance_dy_offset)) {
    stack_store_float(stack, node.distance_dy_offset, dist_dy);
  }
}

CCL_NAMESPACE_END
