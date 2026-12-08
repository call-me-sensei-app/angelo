/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include <cmath>
#include <limits>

#include "BLI_array.hh"
#include "BLI_index_mask.hh"
#include "BLI_kdopbvh.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_offset_indices.hh"
#include "BLI_vector.hh"

#include "BKE_bvh.hh"
#include "BKE_bvhutils.hh"

#ifdef WITH_EMBREE
#  include <embree4/rtcore.h>
#endif

namespace blender::bke::bvh::tests {

#ifdef WITH_EMBREE

/**
 * Embree rejects a call with a null handle by throwing and catching a C++ exception inside the
 * call, then records the error for the calling thread, which this reads and clears. A tree that was
 * never built (default-constructed or moved from) holds no handles, and every Mesh copy destroys
 * such trees, so the unwinding made each copy several times slower on Blender 5.3.
 */
static RTCError take_thread_error()
{
  return rtcGetDeviceError(nullptr);
}

TEST(bvh_tree, empty_tree_destruction_makes_no_embree_call)
{
  take_thread_error();
  {
    Tree tree;
  }
  EXPECT_EQ(take_thread_error(), RTC_ERROR_NONE);
}

TEST(bvh_tree, moved_from_tree_makes_no_embree_call)
{
  take_thread_error();
  {
    Tree source;
    Tree moved(std::move(source));
    Tree assigned;
    assigned = std::move(moved);
  }
  EXPECT_EQ(take_thread_error(), RTC_ERROR_NONE);
}

TEST(bvh_tree, empty_tree_queries_find_nothing_without_embree_calls)
{
  const Tree tree;
  take_thread_error();
  const Ray ray(float3(0.0f, 0.0f, -1.0f), float3(0.0f, 0.0f, 1.0f));
  EXPECT_FALSE(tree.ray_intersect(ray).has_value());
  int hits = 0;
  tree.ray_intersect_all(ray, [&](const RayHit & /*hit*/) { hits++; });
  EXPECT_FALSE(tree.closest_point(float3(0.0f), 10.0f).has_value());
  tree.range_query(float3(0.0f), 10.0f, [&](const int /*index*/) {
    hits++;
    return true;
  });
  EXPECT_EQ(hits, 0);
  EXPECT_EQ(take_thread_error(), RTC_ERROR_NONE);
}

#endif /* WITH_EMBREE */

TEST(bvh_tree, corner_tris_parallel_full_and_masked_equivalence)
{
  /* 100x100 quad grid = 20,000 triangles (> 4096 parallel insertion threshold). */
  constexpr int grid_n = 100;
  constexpr int verts_per_side = grid_n + 1;
  Array<float3> positions(verts_per_side * verts_per_side);
  for (int y = 0; y < verts_per_side; y++) {
    for (int x = 0; x < verts_per_side; x++) {
      const float fx = float(x) / float(grid_n) * 10.0f - 5.0f;
      const float fy = float(y) / float(grid_n) * 10.0f - 5.0f;
      const float fz = 0.25f * std::sin(fx * 1.3f) * std::cos(fy * 1.1f);
      positions[y * verts_per_side + x] = float3(fx, fy, fz);
    }
  }

  constexpr int faces_num = grid_n * grid_n;
  Array<int> face_offsets_data(faces_num + 1);
  Array<int> corner_verts(faces_num * 4);
  Array<int3> corner_tris(faces_num * 2);
  for (int y = 0; y < grid_n; y++) {
    for (int x = 0; x < grid_n; x++) {
      const int f = y * grid_n + x;
      face_offsets_data[f] = f * 4;
      const int c0 = f * 4;
      corner_verts[c0 + 0] = y * verts_per_side + x;
      corner_verts[c0 + 1] = y * verts_per_side + (x + 1);
      corner_verts[c0 + 2] = (y + 1) * verts_per_side + (x + 1);
      corner_verts[c0 + 3] = (y + 1) * verts_per_side + x;
      corner_tris[f * 2 + 0] = int3(c0 + 0, c0 + 1, c0 + 2);
      corner_tris[f * 2 + 1] = int3(c0 + 0, c0 + 2, c0 + 3);
    }
  }
  face_offsets_data[faces_num] = faces_num * 4;
  const OffsetIndices<int> faces(face_offsets_data);

  /* Reference full tree built via sequential BLI_bvhtree_insert. */
  BVHTree *ref_full = BLI_bvhtree_new(corner_tris.size(), 0.0f, 2, 6);
  ASSERT_NE(ref_full, nullptr);
  for (const int t : corner_tris.index_range()) {
    float co[3][3];
    copy_v3_v3(co[0], positions[corner_verts[corner_tris[t][0]]]);
    copy_v3_v3(co[1], positions[corner_verts[corner_tris[t][1]]]);
    copy_v3_v3(co[2], positions[corner_verts[corner_tris[t][2]]]);
    BLI_bvhtree_insert(ref_full, t, co[0], 3);
  }
  BLI_bvhtree_balance(ref_full);

  /* Full parallel tree via bke::bvhtree_from_mesh_corner_tris_ex. */
  const IndexMask full_mask(faces_num);
  BVHTreeFromMesh par_full = bvhtree_from_mesh_corner_tris_ex(
      positions, faces, corner_verts, corner_tris, full_mask, true);
  ASSERT_NE(par_full.tree, nullptr);
  EXPECT_EQ(BLI_bvhtree_get_len(par_full.tree), corner_tris.size());

  float ref_min[3], ref_max[3], par_min[3], par_max[3];
  BLI_bvhtree_get_bounding_box(ref_full, ref_min, ref_max);
  BLI_bvhtree_get_bounding_box(par_full.tree, par_min, par_max);
  for (int axis = 0; axis < 3; axis++) {
    EXPECT_FLOAT_EQ(par_min[axis], ref_min[axis]);
    EXPECT_FLOAT_EQ(par_max[axis], ref_max[axis]);
  }

  for (int i = 0; i < 64; i++) {
    const float qx = -4.8f + (9.6f * float(i % 8)) / 7.0f;
    const float qy = -4.8f + (9.6f * float(i / 8)) / 7.0f;
    const float origin[3] = {qx, qy, 5.0f};
    const float dir[3] = {0.0f, 0.0f, -1.0f};
    BVHTreeRayHit ref_hit{};
    ref_hit.index = -1;
    ref_hit.dist = 100.0f;
    BVHTreeRayHit par_hit = ref_hit;
    BLI_bvhtree_ray_cast(
        ref_full, origin, dir, 0.0f, &ref_hit, par_full.raycast_callback, &par_full);
    BLI_bvhtree_ray_cast(
        par_full.tree, origin, dir, 0.0f, &par_hit, par_full.raycast_callback, &par_full);
    EXPECT_EQ(par_hit.index, ref_hit.index);
    EXPECT_FLOAT_EQ(par_hit.dist, ref_hit.dist);

    const float query[3] = {qx, qy, 0.7f};
    BVHTreeNearest ref_near{};
    ref_near.index = -1;
    ref_near.dist_sq = 100.0f;
    BVHTreeNearest par_near = ref_near;
    BLI_bvhtree_find_nearest(ref_full, query, &ref_near, par_full.nearest_callback, &par_full);
    BLI_bvhtree_find_nearest(
        par_full.tree, query, &par_near, par_full.nearest_callback, &par_full);
    EXPECT_EQ(par_near.index, ref_near.index);
    EXPECT_FLOAT_EQ(par_near.dist_sq, ref_near.dist_sq);
  }
  BLI_bvhtree_free(ref_full);

  /* Masked faces (> 4096 tris): every even face, testing both map_global_indices=true and false. */
  IndexMaskMemory memory;
  const IndexMask even_faces = IndexMask::from_predicate(
      IndexRange(faces_num), memory, [](const int f) { return (f & 1) == 0; });
  ASSERT_EQ(even_faces.size(), faces_num / 2);

  BVHTree *ref_masked_global = BLI_bvhtree_new(even_faces.size() * 2, 0.0f, 2, 6);
  BVHTree *ref_masked_local = BLI_bvhtree_new(even_faces.size() * 2, 0.0f, 2, 6);
  int local_i = 0;
  even_faces.foreach_index([&](const int f) {
    for (int sub = 0; sub < 2; sub++) {
      const int t = f * 2 + sub;
      float co[3][3];
      copy_v3_v3(co[0], positions[corner_verts[corner_tris[t][0]]]);
      copy_v3_v3(co[1], positions[corner_verts[corner_tris[t][1]]]);
      copy_v3_v3(co[2], positions[corner_verts[corner_tris[t][2]]]);
      BLI_bvhtree_insert(ref_masked_global, t, co[0], 3);
      BLI_bvhtree_insert(ref_masked_local, local_i++, co[0], 3);
    }
  });
  BLI_bvhtree_balance(ref_masked_global);
  BLI_bvhtree_balance(ref_masked_local);

  BVHTreeFromMesh par_masked_global = bvhtree_from_mesh_corner_tris_ex(
      positions, faces, corner_verts, corner_tris, even_faces, true);
  BVHTreeFromMesh par_masked_local = bvhtree_from_mesh_corner_tris_ex(
      positions, faces, corner_verts, corner_tris, even_faces, false);
  EXPECT_EQ(BLI_bvhtree_get_len(par_masked_global.tree), even_faces.size() * 2);
  EXPECT_EQ(BLI_bvhtree_get_len(par_masked_local.tree), even_faces.size() * 2);

  for (int i = 0; i < 32; i++) {
    const float qx = -4.5f + (9.0f * float(i)) / 31.0f;
    const float qy = -4.5f + (9.0f * float((i * 7) % 32)) / 31.0f;
    const float origin[3] = {qx, qy, 5.0f};
    const float dir[3] = {0.0f, 0.0f, -1.0f};
    BVHTreeRayHit ref_hit{};
    ref_hit.index = -1;
    ref_hit.dist = 100.0f;
    BVHTreeRayHit par_hit = ref_hit;
    BLI_bvhtree_ray_cast(ref_masked_global,
                         origin,
                         dir,
                         0.0f,
                         &ref_hit,
                         par_masked_global.raycast_callback,
                         &par_masked_global);
    BLI_bvhtree_ray_cast(par_masked_global.tree,
                         origin,
                         dir,
                         0.0f,
                         &par_hit,
                         par_masked_global.raycast_callback,
                         &par_masked_global);
    EXPECT_EQ(par_hit.index, ref_hit.index);
    EXPECT_FLOAT_EQ(par_hit.dist, ref_hit.dist);

    BVHTreeRayHit ref_local_hit{};
    ref_local_hit.index = -1;
    ref_local_hit.dist = 100.0f;
    BVHTreeRayHit par_local_hit = ref_local_hit;
    BLI_bvhtree_ray_cast(ref_masked_local,
                         origin,
                         dir,
                         0.0f,
                         &ref_local_hit,
                         par_masked_local.raycast_callback,
                         &par_masked_local);
    BLI_bvhtree_ray_cast(par_masked_local.tree,
                         origin,
                         dir,
                         0.0f,
                         &par_local_hit,
                         par_masked_local.raycast_callback,
                         &par_masked_local);
    EXPECT_EQ(par_local_hit.index, ref_local_hit.index);
    EXPECT_FLOAT_EQ(par_local_hit.dist, ref_local_hit.dist);
    if (par_local_hit.index >= 0) {
      EXPECT_FLOAT_EQ(par_local_hit.co[0], ref_local_hit.co[0]);
      EXPECT_FLOAT_EQ(par_local_hit.co[1], ref_local_hit.co[1]);
      EXPECT_FLOAT_EQ(par_local_hit.co[2], ref_local_hit.co[2]);
    }
  }

  BLI_bvhtree_free(ref_masked_global);
  BLI_bvhtree_free(ref_masked_local);
}

TEST(bvh_tree, masked_local_indices_non_prefix_callbacks_exact)
{
  /* Two separated triangle faces: face 0 at x in [-5, -4], face 1 at x in [+4, +5].
   * Mask selects ONLY face 1 (non-prefix), with map_global_indices=false.
   * Production raycast and nearest callbacks MUST intersect face 1 at local index 0, NOT face 0! */
  Array<float3> positions = {
      {-5.0f, 0.0f, 0.0f},
      {-4.0f, 0.0f, 0.0f},
      {-4.5f, 1.0f, 0.0f},
      {4.0f, 0.0f, 0.0f},
      {5.0f, 0.0f, 0.0f},
      {4.5f, 1.0f, 0.0f},
  };
  Array<int> face_offsets_data = {0, 3, 6};
  Array<int> corner_verts = {0, 1, 2, 3, 4, 5};
  Array<int3> corner_tris = {int3(0, 1, 2), int3(3, 4, 5)};
  const OffsetIndices<int> faces(face_offsets_data);

  IndexMaskMemory memory;
  const IndexMask second_face_only = IndexMask::from_indices<int>({1}, memory);
  BVHTreeFromMesh local_tree = bvhtree_from_mesh_corner_tris_ex(
      positions, faces, corner_verts, corner_tris, second_face_only, false);
  ASSERT_NE(local_tree.tree, nullptr);
  ASSERT_EQ(BLI_bvhtree_get_len(local_tree.tree), 1);

  /* Ray aimed at face 1 must hit local index 0 at exact position (4.5, 0.3, 0.0), dist = 2.0. */
  const float ray_org[3] = {4.5f, 0.3f, 2.0f};
  const float ray_dir[3] = {0.0f, 0.0f, -1.0f};
  BVHTreeRayHit hit{};
  hit.index = -1;
  hit.dist = 100.0f;
  BLI_bvhtree_ray_cast(
      local_tree.tree, ray_org, ray_dir, 0.0f, &hit, local_tree.raycast_callback, &local_tree);
  EXPECT_EQ(hit.index, 0);
  EXPECT_NEAR(hit.dist, 2.0f, 1e-5f);
  EXPECT_NEAR(hit.co[0], 4.5f, 1e-5f);
  EXPECT_NEAR(hit.co[1], 0.3f, 1e-5f);
  EXPECT_NEAR(hit.co[2], 0.0f, 1e-5f);

  /* Nearest point query near face 1 must return local index 0 and point on face 1. */
  const float near_q[3] = {4.5f, 0.3f, 1.5f};
  BVHTreeNearest nearest{};
  nearest.index = -1;
  nearest.dist_sq = 100.0f;
  BLI_bvhtree_find_nearest(
      local_tree.tree, near_q, &nearest, local_tree.nearest_callback, &local_tree);
  EXPECT_EQ(nearest.index, 0);
  EXPECT_NEAR(nearest.dist_sq, 2.25f, 1e-5f);
  EXPECT_NEAR(nearest.co[0], 4.5f, 1e-5f);
  EXPECT_NEAR(nearest.co[1], 0.3f, 1e-5f);
  EXPECT_NEAR(nearest.co[2], 0.0f, 1e-5f);
}

TEST(bvh_tree, nonfinite_triangle_between_valid_neighbors_and_capacity_guard)
{
  /* Triangle 0 at x in [-5, -4], Triangle 1 has NaN/Inf vertices, Triangle 2 at x in [+4, +5].
   * The malformed middle triangle MUST NOT poison parent bounds or hide either valid neighbor. */
  const float qnan = std::numeric_limits<float>::quiet_NaN();
  const float pinf = std::numeric_limits<float>::infinity();
  Array<float3> positions = {
      {-5.0f, 0.0f, 0.0f},
      {-4.0f, 0.0f, 0.0f},
      {-4.5f, 1.0f, 0.0f},
      {qnan, 0.0f, 0.0f},
      {0.0f, pinf, 0.0f},
      {0.0f, 0.0f, 0.0f},
      {4.0f, 0.0f, 0.0f},
      {5.0f, 0.0f, 0.0f},
      {4.5f, 1.0f, 0.0f},
  };
  Array<int> face_offsets_data = {0, 3, 6, 9};
  Array<int> corner_verts = {0, 1, 2, 3, 4, 5, 6, 7, 8};
  Array<int3> corner_tris = {int3(0, 1, 2), int3(3, 4, 5), int3(6, 7, 8)};
  const OffsetIndices<int> faces(face_offsets_data);

  BVHTreeFromMesh tree = bvhtree_from_mesh_corner_tris_ex(
      positions, faces, corner_verts, corner_tris, IndexMask(3), true);
  ASSERT_NE(tree.tree, nullptr);

  /* Both valid triangles must be hit cleanly by rays and nearest queries. */
  for (const auto &[qx, expected_tri] : std::initializer_list<std::pair<float, int>>{
           {-4.5f, 0}, {4.5f, 2}})
  {
    const float org[3] = {qx, 0.3f, 2.0f};
    const float dir[3] = {0.0f, 0.0f, -1.0f};
    BVHTreeRayHit hit{};
    hit.index = -1;
    hit.dist = 100.0f;
    BLI_bvhtree_ray_cast(tree.tree, org, dir, 0.0f, &hit, tree.raycast_callback, &tree);
    EXPECT_EQ(hit.index, expected_tri);
    EXPECT_NEAR(hit.dist, 2.0f, 1e-5f);

    BVHTreeNearest nearest{};
    nearest.index = -1;
    nearest.dist_sq = 100.0f;
    BLI_bvhtree_find_nearest(tree.tree, org, &nearest, tree.nearest_callback, &tree);
    EXPECT_EQ(nearest.index, expected_tri);
    EXPECT_NEAR(nearest.dist_sq, 4.0f, 1e-5f);
  }

  /* BLI_bvhtree_prepare_aabb_leafs must accept allocated leaf capacity and reject excess that
   * would leave insufficient room for branches. */
  BVHTree *small_tree = BLI_bvhtree_new(10, 0.0f, 2, 6);
  ASSERT_NE(small_tree, nullptr);
  EXPECT_TRUE(BLI_bvhtree_prepare_aabb_leafs(small_tree, 10));
  EXPECT_EQ(BLI_bvhtree_get_len(small_tree), 10);
  BLI_bvhtree_free(small_tree);

#ifdef NDEBUG
  /* In release builds verify runtime rejection returns false without mutating leaf_num. */
  BVHTree *overflow_tree = BLI_bvhtree_new(10, 0.0f, 2, 6);
  ASSERT_NE(overflow_tree, nullptr);
  EXPECT_FALSE(BLI_bvhtree_prepare_aabb_leafs(overflow_tree, 15));
  EXPECT_EQ(BLI_bvhtree_get_len(overflow_tree), 0);
  BLI_bvhtree_free(overflow_tree);
#endif
}

}  // namespace blender::bke::bvh::tests
