/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include <gtest/gtest.h>

#include "kernel/device/cpu/globals.h"
#include "kernel/light/light.h"

#include "util/profiling.h"

CCL_NAMESPACE_BEGIN

TEST(KernelLightIntersect, ParallelTangentAndInside)
{
  const KernelBoundingBox box = {make_float3(-1.0f), make_float3(1.0f)};
  const float3 D = make_float3(0.0f, 0.0f, 1.0f);
  EXPECT_TRUE(light_intersects_box(make_float3(1.0f, 1.0f, -3.0f), D, box));
  EXPECT_TRUE(light_intersects_box(zero_float3(), normalize(make_float3(1.0f)), box));
  EXPECT_FALSE(light_intersects_box(make_float3(1.5f, 0.0f, -3.0f), D, box));
  EXPECT_FALSE(light_intersects_box(make_float3(0.0f, -1.5f, -3.0f), D, box));
  EXPECT_FALSE(light_intersects_box(
      make_float3(3.0f, 0.0f, 0.0f), normalize(make_float3(1.0f, 1.0f, 0.0f)), box));
  /* Overflow in the exact intersection math is outside the broad phase's remit. */
  EXPECT_TRUE(light_intersects_box(make_float3(1.0e20f, 0.0f, 0.0f), D, box));
}

TEST(KernelLightIntersect, BoxRetainsSphereAndFacingDiskHits)
{
  for (const float offset : {0.0f, -4096.0f, 16777216.0f}) {
    const float3 center = make_float3(offset, -offset, offset);
    for (const float radius : {0.01f, 1.0f, 4.0f}) {
      /* At large offsets the two corners can round to the same coordinates. */
      const KernelBoundingBox bounds = {center - radius, center + radius};
      KernelLight light = {};
      light.co = center;
      light.spot.radius = radius;
      Ray ray = {};
      ray.P = center + make_float3(8.0f, -6.0f, 2.0f);
      ray.tmax = FLT_MAX;
      for (const bool sphere : {false, true}) {
        light.spot.is_sphere = sphere;
        int hits = 0;
        for (int i = -16; i <= 16; i++) {
          ray.D = normalize((center - ray.P) + make_float3(0.0f, 0.0f, radius * i / 8.0f));
          float t;
          if (point_light_intersect(&light, &ray, &t)) {
            EXPECT_TRUE(light_intersects_box(ray.P, ray.D, bounds));
            hits++;
          }
        }
        EXPECT_GT(hits, 0);
      }
    }
  }
}

TEST(KernelLightIntersect, TreePreservesOrderedScan)
{
  constexpr int visibility = LIGHT_INTERSECT_CAMERA | LIGHT_INTERSECT_INDIRECT;
  KernelLight lamps[2] = {};
  for (int i = 0; i < 2; i++) {
    lamps[i].type = LIGHT_POINT;
    lamps[i].co = zero_float3();
    lamps[i].object_id = 10 + i;
    lamps[i].shader_id = SHADER_USE_MIS;
    lamps[i].spot.radius = 1.0f;
    lamps[i].spot.is_sphere = true;
  }

  /* Visit lamp 1 before lamp 0, with a mesh in the same leaf as lamp 1. Its embedded
   * subtree must be skipped, even when processing every emitter in the leaf. */
  KernelLightTreeEmitter emitters[3] = {};
  emitters[0].light.id = ~1;
  emitters[1].mesh.object_id = 42;
  emitters[1].object_id = OBJECT_NONE;
  emitters[2].light.id = ~0;
  KernelLightTreeNode nodes[6] = {};
  nodes[0].type = LIGHT_TREE_INNER;
  nodes[0].inner = {1, 5};
  nodes[1].type = LIGHT_TREE_INNER;
  nodes[1].inner = {2, 4};
  nodes[1].skip_index = 5;
  nodes[1].bbox = {make_float3(-1.0f), make_float3(1.0f)};
  nodes[1].light_intersection_flags = visibility;
  nodes[2].type = LIGHT_TREE_LEAF;
  nodes[2].leaf.first_emitter = 0;
  nodes[2].num_emitters = 2;
  nodes[2].skip_index = 4;
  nodes[2].bbox = nodes[1].bbox;
  nodes[2].light_intersection_flags = visibility;
  nodes[3].type = LIGHT_TREE_INSTANCE;
  nodes[3].skip_index = 5;
  nodes[4].type = LIGHT_TREE_LEAF;
  nodes[4].leaf.first_emitter = 2;
  nodes[4].num_emitters = 1;
  nodes[4].skip_index = 5;
  nodes[4].bbox = nodes[1].bbox;
  nodes[4].light_intersection_flags = visibility;
  nodes[5].type = LIGHT_TREE_DISTANT;

  KernelGlobalsCPU globals;
  globals.lights = {lamps, 2};
  globals.light_tree_emitters = {emitters, 3};
  globals.light_tree_nodes = {nodes, 6};
  globals.data.integrator.num_lights = 2;
  Profiler profiler;
  ThreadKernelGlobalsCPU kg(globals, nullptr, profiler, 0);
  Ray ray = {};
  ray.P = make_float3(0.0f, 0.0f, -5.0f);
  ray.D = make_float3(0.0f, 0.0f, 1.0f);
  ray.tmax = FLT_MAX;
  auto intersect = [&](const PathRayVisibility path, Intersection isect) {
    lights_intersect_impl<true>(&kg,
                                &ray,
                                &isect,
                                PRIM_NONE,
                                OBJECT_NONE,
                                PRIMITIVE_NONE,
                                path,
                                0,
                                PATH_MNEE_NONE,
                                OBJECT_NONE,
                                nullptr,
                                0);
    return isect;
  };

  const Intersection miss = {FLT_MAX, 0, 0, PRIM_NONE, OBJECT_NONE, PRIMITIVE_NONE};
  const Intersection triangle = {4.0f, 0, 0, 22, 3, PRIMITIVE_TRIANGLE};
  for (const int flags : {visibility, visibility | LIGHT_INTERSECT_TREE}) {
    kg.data.integrator.light_intersection_flags = flags;
    lamps[0].shader_id = SHADER_USE_MIS;
    const Intersection lamp = intersect(PATH_RAY_VISIBILITY_CAMERA, miss);
    EXPECT_EQ(lamp.type, PRIMITIVE_LAMP);
    EXPECT_EQ(lamp.prim, 0);
    EXPECT_EQ(lamp.object, 10);
    EXPECT_EQ(lamp.t, 4.0f);
    EXPECT_EQ(intersect(PATH_RAY_VISIBILITY_CAMERA, triangle).prim, triangle.prim);

    /* Camera visibility and indirect MIS eligibility are independent. */
    lamps[0].shader_id = SHADER_EXCLUDE_CAMERA | SHADER_USE_MIS;
    EXPECT_EQ(intersect(PATH_RAY_VISIBILITY_CAMERA, miss).prim, 1);
    EXPECT_EQ(intersect(PATH_RAY_VISIBILITY_DIFFUSE, miss).prim, 0);
    lamps[0].shader_id = 0;
    EXPECT_EQ(intersect(PATH_RAY_VISIBILITY_CAMERA, miss).prim, 0);
    EXPECT_EQ(intersect(PATH_RAY_VISIBILITY_DIFFUSE, miss).prim, 1);
  }

  /* A zero-energy lamp can be missing from the sampling bounds. */
  nodes[4].bbox = {make_float3(2.0f), make_float3(3.0f)};
  nodes[4].light_intersection_flags |= LIGHT_INTERSECT_UNBOUNDED;
  EXPECT_EQ(intersect(PATH_RAY_VISIBILITY_CAMERA, miss).prim, 0);
}

CCL_NAMESPACE_END
