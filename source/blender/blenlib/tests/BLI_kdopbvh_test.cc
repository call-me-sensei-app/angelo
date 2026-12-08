/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "testing/testing.h"

/* TODO: ray intersection, overlap ... etc. */

#include <algorithm>
#include <array>
#include <cmath>
#include <condition_variable>
#include <memory>
#include <mutex>
#include <set>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include "MEM_guardedalloc.h"

#include "BLI_compiler_attrs.hh"
#include "BLI_kdopbvh.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_rand_c.hh"
#include "BLI_task_c.hh"
#include "BLI_threads.hh"

namespace blender {

/* -------------------------------------------------------------------- */
/* Helper Functions */

static void rng_v3_round(float *coords, int coords_len, RNG *rng, int round, float scale)
{
  for (int i = 0; i < coords_len; i++) {
    float f = BLI_rng_get_float(rng) * 2.0f - 1.0f;
    coords[i] = (float(int(f * round)) / float(round)) * scale;
  }
}

/* -------------------------------------------------------------------- */
/* Tests */

TEST(kdopbvh, Empty)
{
  BVHTree *tree = BLI_bvhtree_new(0, 0.0, 8, 8);
  BLI_bvhtree_balance(tree);
  EXPECT_EQ(0, BLI_bvhtree_get_len(tree));
  BLI_bvhtree_free(tree);
}

TEST(kdopbvh, Single)
{
  BVHTree *tree = BLI_bvhtree_new(1, 0.0, 8, 8);
  {
    float co[3] = {0};
    BLI_bvhtree_insert(tree, 0, co, 1);
  }

  EXPECT_EQ(BLI_bvhtree_get_len(tree), 1);

  BLI_bvhtree_balance(tree);
  BLI_bvhtree_free(tree);
}

static void optimal_check_callback(void *userdata,
                                   int index,
                                   const float co[3],
                                   BVHTreeNearest *nearest)
{
  float (*points)[3] = static_cast<float (*)[3]>(userdata);

  /* BVH_NEAREST_OPTIMAL_ORDER should hit the right node on the first try */
  EXPECT_EQ(nearest->index, -1);
  EXPECT_EQ_ARRAY(co, points[index], 3);

  nearest->index = index;
  nearest->dist_sq = len_squared_v3v3(co, points[index]);
}

/**
 * Note that a small epsilon is added to the BVH nodes bounds, even if we pass in zero.
 * Use rounding to ensure very close nodes don't cause the wrong node to be found as nearest.
 */
static void find_nearest_points_test(
    int points_len, float scale, int round, int random_seed, bool optimal = false)
{
  RNG *rng = BLI_rng_new(random_seed);
  BVHTree *tree = BLI_bvhtree_new(points_len, 0.0, 8, 8);

  void *mem = MEM_new_array_uninitialized<float[3]>(size_t(points_len), __func__);
  float (*points)[3] = static_cast<float (*)[3]>(mem);

  for (int i = 0; i < points_len; i++) {
    rng_v3_round(points[i], 3, rng, round, scale);
    BLI_bvhtree_insert(tree, i, points[i], 1);
  }
  BLI_bvhtree_balance(tree);

  /* first find each point */
  BVHTree_NearestPointCallback callback = optimal ? optimal_check_callback : nullptr;
  int flags = optimal ? BVH_NEAREST_OPTIMAL_ORDER : 0;

  for (int i = 0; i < points_len; i++) {
    const int j = BLI_bvhtree_find_nearest_ex(tree, points[i], nullptr, callback, points, flags);
    if (j != i) {
#if 0
      const float dist = len_v3v3(points[i], points[j]);
      if (dist > (1.0f / float(round))) {
        printf("%.15f (%d %d)\n", dist, i, j);
        print_v3_id(points[i]);
        print_v3_id(points[j]);
        fflush(stdout);
      }
#endif
      EXPECT_GE(j, 0);
      EXPECT_LT(j, points_len);
      EXPECT_EQ_ARRAY(points[i], points[j], 3);
    }
  }
  BLI_bvhtree_free(tree);
  BLI_rng_free(rng);
  MEM_delete(points);
}

TEST(kdopbvh, FindNearest_1)
{
  find_nearest_points_test(1, 1.0, 1000, 1234);
}
TEST(kdopbvh, FindNearest_2)
{
  find_nearest_points_test(2, 1.0, 1000, 123);
}
TEST(kdopbvh, FindNearest_500)
{
  find_nearest_points_test(500, 1.0, 1000, 12);
}

TEST(kdopbvh, OptimalFindNearest_1)
{
  find_nearest_points_test(1, 1.0, 1000, 1234, true);
}
TEST(kdopbvh, OptimalFindNearest_2)
{
  find_nearest_points_test(2, 1.0, 1000, 123, true);
}
TEST(kdopbvh, OptimalFindNearest_500)
{
  find_nearest_points_test(500, 1.0, 1000, 12, true);
}

static constexpr std::array<char, 5> kAllKdopAxes = {6, 8, 14, 18, 26};

struct PointQueryData {
  const std::vector<std::array<float, 3>> *points;
};

/**
 * Temporarily configures `BLI_task_scheduler` with an explicit thread override for the scope of a
 * fixture.
 *
 * Precondition: the harness enters uncapped (`BLI_system_num_threads_override_get() == 0`, with no
 * live Blender-owned `tbb::global_control` cap, as in `BLI_test`). `BLI_task_scheduler_init()`
 * overwrites its internal `task_scheduler_global_control` pointer without freeing any pre-existing
 * cap, and no public API reports whether a cap is currently allocated.
 *
 * On exit, this guard releases the temporary cap it created and restores the two reported values
 * (`BLI_task_scheduler_num_threads()` and `BLI_system_num_threads_override_get()`).
 */
class ScopedTaskScheduler {
 public:
  explicit ScopedTaskScheduler(const int threads_num)
      : prev_override_(BLI_system_num_threads_override_get()),
        prev_threads_(BLI_task_scheduler_num_threads()),
        active_(prev_override_ == 0)
  {
    EXPECT_EQ(prev_override_, 0)
        << "ScopedTaskScheduler assumes uncapped entry (no active Blender-owned TBB cap).";
    if (active_) {
      BLI_system_num_threads_override_set(threads_num);
      BLI_task_scheduler_init();
    }
  }
  ~ScopedTaskScheduler()
  {
    if (!active_) {
      return;
    }
    /* `BLI_task_scheduler_exit()` frees this guard's temporary `tbb::global_control` cap without
     * resetting the internal `task_scheduler_num_threads` counter. Briefly re-initialize with the
     * previous thread count and release the temporary cap so subsequent tests in the same
     * `BLI_test` process observe the prior reported `BLI_task_scheduler_num_threads()` and
     * `BLI_system_num_threads_override_get()` values with no active cap left behind. */
    BLI_task_scheduler_exit();
    BLI_system_num_threads_override_set(std::max(prev_threads_, 1));
    BLI_task_scheduler_init();
    BLI_task_scheduler_exit();
    BLI_system_num_threads_override_set(prev_override_);
  }
  ScopedTaskScheduler(const ScopedTaskScheduler &) = delete;
  ScopedTaskScheduler &operator=(const ScopedTaskScheduler &) = delete;

 private:
  int prev_override_;
  int prev_threads_;
  bool active_;
};

class StartLatch {
 public:
  explicit StartLatch(const int count) : remaining_(count) {}
  void arrive_and_wait()
  {
    std::unique_lock<std::mutex> lock(mutex_);
    if (--remaining_ == 0) {
      cv_.notify_all();
    }
    else {
      cv_.wait(lock, [this]() { return remaining_ == 0; });
    }
  }

 private:
  std::mutex mutex_;
  std::condition_variable cv_;
  int remaining_;
};

static void point_raycast_cb(void *userdata,
                             int index,
                             const BVHTreeRay *ray,
                             BVHTreeRayHit *hit)
{
  const auto *data = static_cast<const PointQueryData *>(userdata);
  ASSERT_GE(index, 0);
  ASSERT_LT(size_t(index), data->points->size());
  const float *pt = (*data->points)[size_t(index)].data();
  float diff[3];
  sub_v3_v3v3(diff, pt, ray->origin);
  const float proj = dot_v3v3(diff, ray->direction);
  if (proj < 0.0f || proj >= hit->dist) {
    return;
  }
  float closest[3];
  madd_v3_v3v3fl(closest, ray->origin, ray->direction, proj);
  const float perp_sq = len_squared_v3v3(closest, pt);
  const float tol = std::max(ray->radius, 1e-3f);
  if (perp_sq <= tol * tol) {
    hit->index = index;
    hit->dist = proj;
    copy_v3_v3(hit->co, pt);
  }
}

static void point_raycast_collect_cb(void *userdata,
                                     int index,
                                     const BVHTreeRay * /*ray*/,
                                     BVHTreeRayHit * /*hit*/)
{
  auto *hits = static_cast<std::vector<int> *>(userdata);
  hits->push_back(index);
}

static void range_collect_cb(void *userdata, int index, const float /*co*/[3], float /*dist_sq*/)
{
  auto *hits = static_cast<std::vector<int> *>(userdata);
  hits->push_back(index);
}

static void nearest_point_cb(void *userdata, int index, const float co[3], BVHTreeNearest *nearest)
{
  const auto *data = static_cast<const PointQueryData *>(userdata);
  ASSERT_GE(index, 0);
  ASSERT_LT(size_t(index), data->points->size());
  const float *pt = (*data->points)[size_t(index)].data();
  const float dist_sq = len_squared_v3v3(co, pt);
  if (dist_sq < nearest->dist_sq) {
    nearest->index = index;
    nearest->dist_sq = dist_sq;
    copy_v3_v3(nearest->co, pt);
  }
}

struct NearestFirstOrderData {
  std::vector<int> visited;
  bool accept_first = false;
};

static void nearest_first_order_cb(void *userdata,
                                   int index,
                                   const float /*co*/[3],
                                   BVHTreeNearest *nearest)
{
  auto *data = static_cast<NearestFirstOrderData *>(userdata);
  data->visited.push_back(index);
  if (data->accept_first) {
    nearest->index = index;
    nearest->dist_sq = 0.0f;
  }
}

struct RngDeleter {
  void operator()(RNG *rng) const
  {
    BLI_rng_free(rng);
  }
};

static void verify_kdop_tree_queries(const char axis,
                                     const char tree_type,
                                     const int points_len,
                                     const float epsilon,
                                     const int seed)
{
  SCOPED_TRACE(testing::Message() << "axis=" << int(axis) << " tree_type=" << int(tree_type)
                                  << " points_len=" << points_len << " epsilon=" << epsilon);
  std::unique_ptr<BVHTree, BVHTreeDeleter> tree(
      BLI_bvhtree_new(points_len, epsilon, tree_type, axis));
  ASSERT_NE(tree, nullptr);

  if (points_len == 0) {
    BLI_bvhtree_balance(tree.get());
    EXPECT_EQ(BLI_bvhtree_get_len(tree.get()), 0);
    return;
  }

  std::unique_ptr<RNG, RngDeleter> rng(BLI_rng_new(seed));
  std::vector<std::array<float, 3>> points(static_cast<size_t>(points_len));
  float expected_min[3] = {FLT_MAX, FLT_MAX, FLT_MAX};
  float expected_max[3] = {-FLT_MAX, -FLT_MAX, -FLT_MAX};

  /* Mix extreme alternating points at adjacent indices with deterministic interior points so any
   * cross-node bound overlap immediately corrupts neighboring AABBs. */
  for (int i = 0; i < points_len; i++) {
    if (i == 0 && points_len >= 4) {
      points[size_t(i)] = {-500.0f, -400.0f, -300.0f};
    }
    else if (i == 1 && points_len >= 4) {
      points[size_t(i)] = {500.0f, 400.0f, 300.0f};
    }
    else if (i == 2 && points_len >= 6) {
      /* Deterministic leaves on the x = 0 plane and collinear along +Z for known plane & ray-all
       * hits, well outside the [-10, 10] random cloud. */
      points[size_t(i)] = {0.0f, 200.0f, 0.0f};
    }
    else if (i == 3 && points_len >= 6) {
      points[size_t(i)] = {0.0f, 200.0f, 5.0f};
    }
    else if (i == points_len - 2 && points_len >= 4) {
      points[size_t(i)] = {-250.0f, 350.0f, -150.0f};
    }
    else if (i == points_len - 1 && points_len >= 4) {
      points[size_t(i)] = {250.0f, -350.0f, 150.0f};
    }
    else {
      rng_v3_round(points[size_t(i)].data(), 3, rng.get(), 1000, 10.0f);
    }
    for (int d = 0; d < 3; d++) {
      expected_min[d] = std::min(expected_min[d], points[size_t(i)][size_t(d)]);
      expected_max[d] = std::max(expected_max[d], points[size_t(i)][size_t(d)]);
    }
    BLI_bvhtree_insert(tree.get(), i, points[size_t(i)].data(), 1);
  }
  BLI_bvhtree_balance(tree.get());
  EXPECT_EQ(BLI_bvhtree_get_len(tree.get()), points_len);

  const float effective_eps = BLI_bvhtree_get_epsilon(tree.get());
  float bb_min[3] = {0.0f, 0.0f, 0.0f};
  float bb_max[3] = {0.0f, 0.0f, 0.0f};
  BLI_bvhtree_get_bounding_box(tree.get(), bb_min, bb_max);
  for (int d = 0; d < 3; d++) {
    EXPECT_NEAR(bb_min[d], expected_min[d] - effective_eps, 1e-4f);
    EXPECT_NEAR(bb_max[d], expected_max[d] + effective_eps, 1e-4f);
  }

  PointQueryData qdata{&points};

  const int step = std::max(1, points_len / 37);
  std::vector<int> sample_indices;
  for (int i = 0; i < points_len; i += step) {
    sample_indices.push_back(i);
  }
  if (sample_indices.back() != points_len - 1) {
    sample_indices.push_back(points_len - 1);
  }
  if (points_len >= 2) {
    sample_indices.push_back(1);
  }

  for (const int idx : sample_indices) {
    const float *pt = points[size_t(idx)].data();
    const bool strictly_inflated =
        (pt[0] - effective_eps < pt[0] && pt[0] + effective_eps > pt[0]) &&
        (pt[1] - effective_eps < pt[1] && pt[1] + effective_eps > pt[1]) &&
        (pt[2] - effective_eps < pt[2] && pt[2] + effective_eps > pt[2]);

    /* Default DFS find_nearest. */
    const int nearest_dfs = BLI_bvhtree_find_nearest(tree.get(), pt, nullptr, nullptr, nullptr);
    ASSERT_GE(nearest_dfs, 0);
    ASSERT_LT(nearest_dfs, points_len);
    EXPECT_EQ_ARRAY(pt, points[size_t(nearest_dfs)].data(), 3);

    /* Optimal heap find_nearest with callback. */
    BVHTreeNearest nearest{};
    nearest.index = -1;
    nearest.dist_sq = FLT_MAX;
    const int nearest_opt = BLI_bvhtree_find_nearest_ex(
        tree.get(), pt, &nearest, nearest_point_cb, &qdata, BVH_NEAREST_OPTIMAL_ORDER);
    ASSERT_GE(nearest_opt, 0);
    ASSERT_LT(nearest_opt, points_len);
    EXPECT_EQ_ARRAY(pt, points[size_t(nearest_opt)].data(), 3);
    EXPECT_FLOAT_EQ(nearest.dist_sq, 0.0f);

    /* Zero-radius axis-aligned raycast (`fast_ray_nearest_hit`) and `find_nearest_first`
     * (`isect_aabb_v3`) both require non-degenerate inflated leaf intervals in float32. */
    const float ray_origin[3] = {pt[0], pt[1], pt[2] - 2.0f};
    const float ray_dir[3] = {0.0f, 0.0f, 1.0f};
    if (strictly_inflated) {
      const int first_hit = BLI_bvhtree_find_nearest_first(tree.get(), pt, 1.0f, nullptr, nullptr);
      ASSERT_GE(first_hit, 0);
      ASSERT_LT(first_hit, points_len);
      for (int d = 0; d < 3; d++) {
        EXPECT_LE(std::fabs(points[size_t(first_hit)][size_t(d)] - pt[d]), effective_eps + 1e-4f);
      }

      BVHTreeRayHit hit{};
      hit.index = -1;
      hit.dist = 10.0f;
      const int ray_idx = BLI_bvhtree_ray_cast(
          tree.get(), ray_origin, ray_dir, 0.0f, &hit, point_raycast_cb, &qdata);
      ASSERT_GE(ray_idx, 0);
      ASSERT_LT(ray_idx, points_len);
      EXPECT_LE(hit.dist, 2.0f + 1e-3f);
    }

    /* Raycast with positive radius (`ray_nearest_hit`) works even for `epsilon == 0.0f`. */
    BVHTreeRayHit hit_rad{};
    hit_rad.index = -1;
    hit_rad.dist = 10.0f;
    const int ray_rad_idx = BLI_bvhtree_ray_cast(
        tree.get(), ray_origin, ray_dir, 0.05f, &hit_rad, point_raycast_cb, &qdata);
    ASSERT_GE(ray_rad_idx, 0);
    ASSERT_LT(ray_rad_idx, points_len);

    /* Range query around `pt` must include `idx`. */
    std::vector<int> range_hits;
    const int range_count = BLI_bvhtree_range_query(
        tree.get(), pt, 0.05f, range_collect_cb, &range_hits);
    EXPECT_GE(range_count, 1);
    EXPECT_NE(std::find(range_hits.begin(), range_hits.end(), idx), range_hits.end());
  }

  /* Raycast well outside the bounding box must miss. */
  const float miss_origin[3] = {expected_max[0] + 50.0f, expected_max[1] + 50.0f, 0.0f};
  const float miss_dir[3] = {1.0f, 0.0f, 0.0f};
  std::vector<int> miss_hits;
  BLI_bvhtree_ray_cast_all(
      tree.get(), miss_origin, miss_dir, 0.0f, 100.0f, point_raycast_collect_cb, &miss_hits);
  EXPECT_TRUE(miss_hits.empty());

  /* Known ray-all hit: verify expected leaf IDs are reported. */
  if (points_len >= 6) {
    const float hit_origin[3] = {0.0f, 200.0f, -5.0f};
    const float hit_dir[3] = {0.0f, 0.0f, 1.0f};
    std::vector<int> ray_all_hits;
    BLI_bvhtree_ray_cast_all(
        tree.get(), hit_origin, hit_dir, 0.05f, 20.0f, point_raycast_collect_cb, &ray_all_hits);
    std::sort(ray_all_hits.begin(), ray_all_hits.end());
    EXPECT_EQ(ray_all_hits, (std::vector<int>{2, 3}));

    if (epsilon > 0.0f) {
      std::vector<int> ray_all_zero_hits;
      BLI_bvhtree_ray_cast_all(
          tree.get(), hit_origin, hit_dir, 0.0f, 20.0f, point_raycast_collect_cb, &ray_all_zero_hits);
      std::sort(ray_all_zero_hits.begin(), ray_all_zero_hits.end());
      EXPECT_EQ(ray_all_zero_hits, (std::vector<int>{2, 3}));
    }
  }
  else {
    const float hit_origin[3] = {points[0][0], points[0][1], points[0][2] - 2.0f};
    const float hit_dir[3] = {0.0f, 0.0f, 1.0f};
    std::vector<int> ray_all_hits;
    BLI_bvhtree_ray_cast_all(
        tree.get(), hit_origin, hit_dir, 0.05f, 10.0f, point_raycast_collect_cb, &ray_all_hits);
    EXPECT_NE(std::find(ray_all_hits.begin(), ray_all_hits.end(), 0), ray_all_hits.end());
  }

  /* Plane intersection on x = 0 must find the deterministic plane leaves (2 and 3) and only
   * leaves straddling the plane. */
  if (points_len >= 6) {
    float plane[4] = {1.0f, 0.0f, 0.0f, 0.0f};
    uint isect_len = 0;
    int *isect = BLI_bvhtree_intersect_plane(tree.get(), plane, &isect_len);
    ASSERT_NE(isect, nullptr);
    ASSERT_GE(isect_len, 2u);
    bool found_leaf2 = false;
    bool found_leaf3 = false;
    for (uint k = 0; k < isect_len; k++) {
      ASSERT_GE(isect[k], 0);
      ASSERT_LT(isect[k], points_len);
      EXPECT_LE(std::fabs(points[size_t(isect[k])][0]), effective_eps + 1e-3f);
      if (isect[k] == 2) {
        found_leaf2 = true;
      }
      if (isect[k] == 3) {
        found_leaf3 = true;
      }
    }
    EXPECT_TRUE(found_leaf2);
    EXPECT_TRUE(found_leaf3);
    MEM_SAFE_DELETE(isect);
  }

  if (points_len >= 4) {
    /* Update leaf 0 (both static and moving endpoints separated by sqrt(300) ~= 17.32) and refit
     * bottom-up; verify root bounds, both endpoints independently with a small radius, eviction
     * from the old position, and integrity of adjacent leaf 1. */
    const float moved_a[3] = {-700.0f, -600.0f, -500.0f};
    const float moved_b[3] = {-690.0f, -590.0f, -490.0f};
    EXPECT_TRUE(BLI_bvhtree_update_node(tree.get(), 0, moved_a, moved_b, 1));
    BLI_bvhtree_update_tree(tree.get());
    BLI_bvhtree_get_bounding_box(tree.get(), bb_min, bb_max);
    EXPECT_NEAR(bb_min[0], -700.0f - effective_eps, 1e-3f);
    EXPECT_NEAR(bb_min[1], -600.0f - effective_eps, 1e-3f);
    EXPECT_NEAR(bb_min[2], -500.0f - effective_eps, 1e-3f);
    EXPECT_NEAR(bb_max[0], expected_max[0] + effective_eps, 1e-3f);

    /* Query the moving endpoint with radius 1.0f (< 17.32f separation from moved_a) so this
     * fails if only the static endpoint was merged into the refitted leaf hull. Note: range
     * queries test Cartesian AABB refit only; diagonal-slab moving refit for 18/26-DOP is tested
     * directly in `SlabGeometryAndInflationAllAxes`. */
    std::vector<int> moving_hits;
    const int moving_count = BLI_bvhtree_range_query(
        tree.get(), moved_b, 1.0f, range_collect_cb, &moving_hits);
    EXPECT_EQ(moving_count, 1);
    EXPECT_EQ(moving_hits, (std::vector<int>{0}));

    std::vector<int> static_hits;
    const int static_count = BLI_bvhtree_range_query(
        tree.get(), moved_a, 1.0f, range_collect_cb, &static_hits);
    EXPECT_EQ(static_count, 1);
    EXPECT_EQ(static_hits, (std::vector<int>{0}));

    std::vector<int> old_hits;
    const int old_count = BLI_bvhtree_range_query(
        tree.get(), points[0].data(), 1.0f, range_collect_cb, &old_hits);
    EXPECT_EQ(old_count, 0);
    EXPECT_TRUE(old_hits.empty());

    /* Adjacent leaf 1 must still be found at its original position. */
    const int leaf1_hit = BLI_bvhtree_find_nearest(
        tree.get(), points[1].data(), nullptr, nullptr, nullptr);
    EXPECT_EQ(leaf1_hit, 1);
  }
}

TEST(kdopbvh, AllAxisLayoutsQueriesAndBounds)
{
  for (const char axis : kAllKdopAxes) {
    verify_kdop_tree_queries(axis, 4, 0, 0.0f, 100 + axis);
    verify_kdop_tree_queries(axis, 4, 1, 0.01f, 200 + axis);
    verify_kdop_tree_queries(axis, 2, 2, 0.01f, 300 + axis);
    verify_kdop_tree_queries(axis, 2, 257, 0.01f, 400 + axis);
    verify_kdop_tree_queries(axis, 4, 513, 0.01f, 500 + axis);
    verify_kdop_tree_queries(axis, 8, 513, 0.01f, 600 + axis);
  }
}

TEST(kdopbvh, FindNearestFirstBranchOrder)
{
  /* Build a 2-leaf binary tree along each Cartesian split axis with both inflated leaves
   * containing the query point. Using negative coordinates places `children[0]->bv[max] < 0`, so
   * an uninitialized zeroed `data.proj` in `BLI_bvhtree_find_nearest_first` takes the reverse
   * branch and invokes leaf 1 before leaf 0. */
  for (const char axis : kAllKdopAxes) {
    for (int split_axis = 0; split_axis < 3; split_axis++) {
      for (const float base : {-10.0f, 10.0f}) {
        SCOPED_TRACE(testing::Message()
                     << "axis=" << int(axis) << " split_axis=" << split_axis << " base=" << base);
        std::unique_ptr<BVHTree, BVHTreeDeleter> tree(BLI_bvhtree_new(2, 1.0f, 2, axis));
        ASSERT_NE(tree, nullptr);

        float co_low[3] = {0.0f, 0.0f, 0.0f};
        float co_high[3] = {0.0f, 0.0f, 0.0f};
        float co_mid[3] = {0.0f, 0.0f, 0.0f};
        float co_only_high[3] = {0.0f, 0.0f, 0.0f};
        co_low[split_axis] = base - 0.25f;
        co_high[split_axis] = base + 0.25f;
        co_mid[split_axis] = base;
        co_only_high[split_axis] = base + 1.0f;

        /* Insert the higher leaf first so child order depends strictly on split-axis sorting. */
        BLI_bvhtree_insert(tree.get(), 1, co_high, 1);
        BLI_bvhtree_insert(tree.get(), 0, co_low, 1);
        BLI_bvhtree_balance(tree.get());

        NearestFirstOrderData visit_all{};
        visit_all.accept_first = false;
        EXPECT_EQ(BLI_bvhtree_find_nearest_first(
                      tree.get(), co_mid, 1.0f, nearest_first_order_cb, &visit_all),
                  -1);
        EXPECT_EQ(visit_all.visited, (std::vector<int>{0, 1}));

        NearestFirstOrderData accept_first{};
        accept_first.accept_first = true;
        EXPECT_EQ(BLI_bvhtree_find_nearest_first(
                      tree.get(), co_mid, 1.0f, nearest_first_order_cb, &accept_first),
                  0);
        EXPECT_EQ(accept_first.visited, (std::vector<int>{0}));

        EXPECT_EQ(BLI_bvhtree_find_nearest_first(tree.get(), co_mid, 1.0f, nullptr, nullptr), 0);

        NearestFirstOrderData high_only{};
        high_only.accept_first = true;
        EXPECT_EQ(BLI_bvhtree_find_nearest_first(
                      tree.get(), co_only_high, 1.0f, nearest_first_order_cb, &high_only),
                  1);
        EXPECT_EQ(high_only.visited, (std::vector<int>{1}));

        /* 3-child reverse traversal check: place child 0 below the query so
         * `co[main_axis] > children[0]->bv[max]` forces reverse iteration (`i = 2, 1, 0`) while
         * both children 1 and 2 contain the query. Forcing forward traversal everywhere or
         * comparing against zeroed `data.proj` at `base = +10.0f` visits `{1, 2}` instead of
         * `{2, 1}` and fails immediately. */
        std::unique_ptr<BVHTree, BVHTreeDeleter> tree3(BLI_bvhtree_new(3, 1.0f, 4, axis));
        ASSERT_NE(tree3, nullptr);
        float co0[3] = {0.0f, 0.0f, 0.0f};
        float co1[3] = {0.0f, 0.0f, 0.0f};
        float co2[3] = {0.0f, 0.0f, 0.0f};
        float co_reverse[3] = {0.0f, 0.0f, 0.0f};
        float co_forward[3] = {0.0f, 0.0f, 0.0f};
        co0[split_axis] = base - 2.0f;    /* inflated: [base - 3.00, base - 1.00] */
        co1[split_axis] = base - 0.25f;   /* inflated: [base - 1.25, base + 0.75] */
        co2[split_axis] = base + 0.25f;   /* inflated: [base - 0.75, base + 1.25] */
        co_reverse[split_axis] = base;    /* > children[0]->bv[max], inside children 1 & 2 */
        co_forward[split_axis] = base - 1.125f; /* <= children[0]->bv[max], inside children 0 & 1 */

        /* Scramble insertion order so child slots depend strictly on split-axis partitioning. */
        BLI_bvhtree_insert(tree3.get(), 2, co2, 1);
        BLI_bvhtree_insert(tree3.get(), 0, co0, 1);
        BLI_bvhtree_insert(tree3.get(), 1, co1, 1);
        BLI_bvhtree_balance(tree3.get());

        NearestFirstOrderData reverse_all{};
        reverse_all.accept_first = false;
        EXPECT_EQ(BLI_bvhtree_find_nearest_first(
                      tree3.get(), co_reverse, 1.0f, nearest_first_order_cb, &reverse_all),
                  -1);
        EXPECT_EQ(reverse_all.visited, (std::vector<int>{2, 1}));

        NearestFirstOrderData reverse_accept{};
        reverse_accept.accept_first = true;
        EXPECT_EQ(BLI_bvhtree_find_nearest_first(
                      tree3.get(), co_reverse, 1.0f, nearest_first_order_cb, &reverse_accept),
                  2);
        EXPECT_EQ(reverse_accept.visited, (std::vector<int>{2}));
        EXPECT_EQ(
            BLI_bvhtree_find_nearest_first(tree3.get(), co_reverse, 1.0f, nullptr, nullptr), 2);

        NearestFirstOrderData forward_all{};
        forward_all.accept_first = false;
        EXPECT_EQ(BLI_bvhtree_find_nearest_first(
                      tree3.get(), co_forward, 1.0f, nearest_first_order_cb, &forward_all),
                  -1);
        EXPECT_EQ(forward_all.visited, (std::vector<int>{0, 1}));
      }
    }
  }
}

struct ParallelRangeSchedulerProbe {
  static constexpr int kRangeLen = 64;
  std::mutex mutex;
  std::array<int, kRangeLen> visit_counts{};
  std::set<std::thread::id> worker_tids;
};

static void parallel_range_scheduler_probe_cb(void *__restrict userdata,
                                              const int index,
                                              const TaskParallelTLS *__restrict /*tls*/)
{
  /* Lightweight deterministic work so idle TBB workers may steal chunks for diagnostics. */
  volatile int acc = 0;
  for (int k = 0; k < 4096; k++) {
    acc += (index ^ k) & 7;
  }
  (void)acc;
  auto *probe = static_cast<ParallelRangeSchedulerProbe *>(userdata);
  std::lock_guard<std::mutex> lock(probe->mutex);
  if (index >= 0 && index < ParallelRangeSchedulerProbe::kRangeLen) {
    probe->visit_counts[size_t(index)]++;
  }
  probe->worker_tids.insert(std::this_thread::get_id());
}

TEST(kdopbvh, AllAxisLayoutsParallelBalanceLargeTree)
{
  const int prev_threads = BLI_task_scheduler_num_threads();
  const int prev_override = BLI_system_num_threads_override_get();
  {
    /* Configure the scheduler for 4 threads (assuming uncapped entry). With `WITH_TBB=ON`,
     * `BLI_task_parallel_range` dispatches through TBB, though TBB may legitimately complete any
     * range on the calling thread on a busy or CPU-constrained runner. With `WITH_TBB=OFF`,
     * `BLI_task_parallel_range` falls back to serial execution, providing serial correctness
     * coverage for the large-tree balance/refit paths in non-TBB builds. */
    ScopedTaskScheduler scheduler(4);
    EXPECT_EQ(BLI_task_scheduler_num_threads(), 4);

    /* Scheduler evidence: verify a standalone `BLI_task_parallel_range` executes every index once
     * under the 4-thread scheduler and record observed distinct OS threads as diagnostics only.
     * Pass criteria depend strictly on results, never on TBB spreading work onto multiple OS
     * threads. Actual worker participation inside `BLI_bvhtree_balance` itself is not observable
     * through the public BVH API and remains a known coverage limit. */
    ParallelRangeSchedulerProbe probe;
    TaskParallelSettings probe_settings;
    BLI_parallel_range_settings_defaults(&probe_settings);
    probe_settings.min_iter_per_thread = 1;
    BLI_task_parallel_range(0,
                            ParallelRangeSchedulerProbe::kRangeLen,
                            &probe,
                            parallel_range_scheduler_probe_cb,
                            &probe_settings);
    for (int i = 0; i < ParallelRangeSchedulerProbe::kRangeLen; i++) {
      EXPECT_EQ(probe.visit_counts[size_t(i)], 1) << "Scheduler probe index " << i;
    }
    RecordProperty("scheduler_threads", BLI_task_scheduler_num_threads());
    RecordProperty("scheduler_probe_distinct_threads", int(probe.worker_tids.size()));
#ifdef WITH_TBB
    RecordProperty("execution_mode", "tbb_parallel");
    EXPECT_GE(probe.worker_tids.size(), 1u);
#else
    RecordProperty("execution_mode", "serial_fallback");
    EXPECT_EQ(probe.worker_tids.size(), 1u);
    if (!probe.worker_tids.empty()) {
      EXPECT_EQ(*probe.worker_tids.begin(), std::this_thread::get_id());
    }
#endif

    /* >= 32768 leaves exercises both `parallel_for` in `BLI_bvhtree_new` and `parallel_reduce` in
     * `refit_kdop_hull`, plus multi-level parallel balancing in `non_recursive_bvh_div_nodes`. */
    constexpr int kPoints = 33000;
    for (const char axis : kAllKdopAxes) {
      verify_kdop_tree_queries(axis, 4, kPoints, 0.005f, 4200 + axis);
    }
    /* Also exercise zero-epsilon clamping (`FLT_EPSILON`) on a 33000-leaf 18-DOP tree and a deep
     * binary tree (`tree_type = 2`, depth 12) with concurrent branch refits. */
    verify_kdop_tree_queries(18, 4, kPoints, 0.0f, 4218);
    verify_kdop_tree_queries(18, 2, 4096, 0.005f, 9918);
  }
  /* Confirm the two reported scheduler values were restored for subsequent tests in `BLI_test`. */
  EXPECT_EQ(BLI_task_scheduler_num_threads(), prev_threads);
  EXPECT_EQ(BLI_system_num_threads_override_get(), prev_override);
}

struct OverlapWorkerMatchData {
  std::mutex mutex;
  std::set<int> task_slots;
  std::set<std::thread::id> worker_tids;
};

static bool overlap_index_match_record_workers_cb(void *userdata,
                                                  int index_a,
                                                  int index_b,
                                                  int thread)
{
  if (index_a != index_b) {
    return false;
  }
  auto *data = static_cast<OverlapWorkerMatchData *>(userdata);
  std::lock_guard<std::mutex> lock(data->mutex);
  data->task_slots.insert(thread);
  data->worker_tids.insert(std::this_thread::get_id());
  return true;
}

TEST(kdopbvh, CrossAxisOverlapMatrix)
{
  constexpr int kOverlapPoints = 256;
  RNG *rng = BLI_rng_new(7331);
  std::vector<std::array<float, 3>> points(kOverlapPoints);
  std::vector<std::array<float, 3>> shifted_points(kOverlapPoints);
  for (int i = 0; i < kOverlapPoints; i++) {
    rng_v3_round(points[size_t(i)].data(), 3, rng, 1000, 10.0f);
    shifted_points[size_t(i)] = {
        points[size_t(i)][0] + 100.0f, points[size_t(i)][1], points[size_t(i)][2]};
  }
  BLI_rng_free(rng);

  auto build_tree = [](const char axis, const std::vector<std::array<float, 3>> &pts) {
    BVHTree *tree = BLI_bvhtree_new(int(pts.size()), 0.01f, 4, axis);
    for (int i = 0; i < int(pts.size()); i++) {
      BLI_bvhtree_insert(tree, i, pts[size_t(i)].data(), 1);
    }
    BLI_bvhtree_balance(tree);
    return tree;
  };

  std::array<BVHTree *, 5> trees_a{};
  std::array<BVHTree *, 5> trees_b{};
  std::array<BVHTree *, 5> trees_disjoint{};
  for (size_t i = 0; i < kAllKdopAxes.size(); i++) {
    trees_a[i] = build_tree(kAllKdopAxes[i], points);
    trees_b[i] = build_tree(kAllKdopAxes[i], points);
    trees_disjoint[i] = build_tree(kAllKdopAxes[i], shifted_points);
  }

  /* Verify all 25 `(axis1, axis2)` pairs find every coincident `(k, k)` pair and zero disjoint
   * pairs. */
  for (size_t i = 0; i < kAllKdopAxes.size(); i++) {
    for (size_t j = 0; j < kAllKdopAxes.size(); j++) {
      SCOPED_TRACE(testing::Message()
                   << "axis1=" << int(kAllKdopAxes[i]) << " axis2=" << int(kAllKdopAxes[j]));
      uint overlap_len = 0;
      BVHTreeOverlap *overlap = BLI_bvhtree_overlap(
          trees_a[i], trees_b[j], &overlap_len, nullptr, nullptr);
      ASSERT_NE(overlap, nullptr);
      ASSERT_GE(overlap_len, uint(kOverlapPoints));
      std::vector<bool> seen_diag(kOverlapPoints, false);
      for (uint k = 0; k < overlap_len; k++) {
        if (overlap[k].indexA == overlap[k].indexB && overlap[k].indexA >= 0 &&
            overlap[k].indexA < kOverlapPoints)
        {
          seen_diag[size_t(overlap[k].indexA)] = true;
        }
      }
      for (int idx = 0; idx < kOverlapPoints; idx++) {
        EXPECT_TRUE(seen_diag[size_t(idx)]) << "Missing coincident overlap for leaf " << idx;
      }
      MEM_SAFE_DELETE(overlap);

      uint disjoint_len = 0;
      BVHTreeOverlap *disjoint = BLI_bvhtree_overlap(
          trees_a[i], trees_disjoint[j], &disjoint_len, nullptr, nullptr);
      EXPECT_EQ(disjoint, nullptr);
      EXPECT_EQ(disjoint_len, 0u);
      MEM_SAFE_DELETE(disjoint);
    }
  }

  /* Verify self-overlap on all 5 axis layouts with 16 intentional duplicate pairs + 16 isolated
   * leaves. */
  for (const char axis : kAllKdopAxes) {
    SCOPED_TRACE(testing::Message() << "self_overlap axis=" << int(axis));
    constexpr int kPairs = 16;
    constexpr int kIsolated = 16;
    BVHTree *tree = BLI_bvhtree_new(kPairs * 2 + kIsolated, 0.01f, 4, axis);
    ASSERT_NE(tree, nullptr);
    for (int p = 0; p < kPairs; p++) {
      const float co[3] = {float(p) * 5.0f, 0.0f, 0.0f};
      BLI_bvhtree_insert(tree, p * 2, co, 1);
      BLI_bvhtree_insert(tree, p * 2 + 1, co, 1);
    }
    for (int s = 0; s < kIsolated; s++) {
      const float co[3] = {float(s) * 5.0f, 50.0f, 0.0f};
      BLI_bvhtree_insert(tree, kPairs * 2 + s, co, 1);
    }
    BLI_bvhtree_balance(tree);

    uint self_len = 0;
    BVHTreeOverlap *self_ov = BLI_bvhtree_overlap_self(tree, &self_len, nullptr, nullptr);
    EXPECT_EQ(self_len, uint(kPairs));
    std::set<std::pair<int, int>> found_pairs;
    for (uint k = 0; k < self_len; k++) {
      found_pairs.insert(
          {std::min(self_ov[k].indexA, self_ov[k].indexB),
           std::max(self_ov[k].indexA, self_ov[k].indexB)});
    }
    for (int p = 0; p < kPairs; p++) {
      EXPECT_EQ(found_pairs.count({p * 2, p * 2 + 1}), 1u);
    }
    MEM_SAFE_DELETE(self_ov);
    BLI_bvhtree_free(tree);
  }

  /* Exercise callback (`tree_overlap_traverse_cb`), bounded interaction (`tree_overlap_traverse_num`),
   * and parallel overlap dispatch (`leaf_num > 1024` in Release builds) across 18-DOP and 26-DOP.
   * With `WITH_TBB=ON`, tasks dispatch through TBB (though TBB may legitimately complete a 4-task
   * range on the calling thread on a busy or CPU-constrained runner); with `WITH_TBB=OFF`,
   * `BLI_task_parallel_range` runs serially. Pass criteria check exact overlap pairs and all 4
   * root-child dispatch slots (`0..3`) independently per invocation; distinct worker thread counts
   * are reported as diagnostics only. */
  {
    const int prev_threads = BLI_task_scheduler_num_threads();
    const int prev_override = BLI_system_num_threads_override_get();
    std::set<std::thread::id> observed_worker_tids;
    int max_call_distinct_threads = 0;
    {
      ScopedTaskScheduler scheduler(4);
      EXPECT_EQ(BLI_task_scheduler_num_threads(), 4);

      constexpr int kThreadedPoints = 2048;
      RNG *trng = BLI_rng_new(8484);
      std::vector<std::array<float, 3>> tpts(kThreadedPoints);
      for (int i = 0; i < kThreadedPoints; i++) {
        rng_v3_round(tpts[size_t(i)].data(), 3, trng, 1000, 20.0f);
      }
      BLI_rng_free(trng);

      std::unique_ptr<BVHTree, BVHTreeDeleter> t18_a(build_tree(18, tpts));
      std::unique_ptr<BVHTree, BVHTreeDeleter> t18_b(build_tree(18, tpts));
      std::unique_ptr<BVHTree, BVHTreeDeleter> t26_b(build_tree(26, tpts));

      const std::set<int> kExpectedTaskSlots = {0, 1, 2, 3};
      auto verify_diagonal_overlap =
          [&](const char *label,
              const BVHTreeOverlap *ov,
              const uint len,
              const OverlapWorkerMatchData &call_data) {
            SCOPED_TRACE(label);
            ASSERT_NE(ov, nullptr);
            ASSERT_EQ(len, uint(kThreadedPoints));
            std::vector<bool> seen(kThreadedPoints, false);
            for (uint k = 0; k < len; k++) {
              EXPECT_EQ(ov[k].indexA, ov[k].indexB);
              if (ov[k].indexA == ov[k].indexB && ov[k].indexA >= 0 &&
                  ov[k].indexA < kThreadedPoints)
              {
                seen[size_t(ov[k].indexA)] = true;
              }
            }
            for (int idx = 0; idx < kThreadedPoints; idx++) {
              EXPECT_TRUE(seen[size_t(idx)]) << "Missing overlap pair for leaf " << idx;
            }
            /* Check all 4 root-child dispatch slots on each invocation independently so neither
             * unbounded nor bounded overlap can mask a serial dispatch regression. */
            EXPECT_EQ(call_data.task_slots, kExpectedTaskSlots);
#ifdef WITH_TBB
            EXPECT_GE(call_data.worker_tids.size(), 1u);
#else
            EXPECT_EQ(call_data.worker_tids.size(), 1u);
            if (!call_data.worker_tids.empty()) {
              EXPECT_EQ(*call_data.worker_tids.begin(), std::this_thread::get_id());
            }
#endif
            observed_worker_tids.insert(call_data.worker_tids.begin(),
                                        call_data.worker_tids.end());
            max_call_distinct_threads = std::max(max_call_distinct_threads,
                                                 int(call_data.worker_tids.size()));
          };

      struct ThreadedOverlapCase {
        const char *name;
        const BVHTree *tree1;
        const BVHTree *tree2;
      };
      const std::array<ThreadedOverlapCase, 3> cases = {{
          {"18_vs_18", t18_a.get(), t18_b.get()},
          {"18_vs_26", t18_a.get(), t26_b.get()},
          {"26_vs_18", t26_b.get(), t18_a.get()},
      }};

      for (const ThreadedOverlapCase &tc : cases) {
        SCOPED_TRACE(tc.name);
        EXPECT_EQ(BLI_bvhtree_overlap_thread_num(tc.tree1), 4);

        OverlapWorkerMatchData unbounded_data;
        uint cb_len = 0;
        BVHTreeOverlap *cb_ov = BLI_bvhtree_overlap(
            tc.tree1, tc.tree2, &cb_len, overlap_index_match_record_workers_cb, &unbounded_data);
        verify_diagonal_overlap("unbounded", cb_ov, cb_len, unbounded_data);
        MEM_SAFE_DELETE(cb_ov);

        OverlapWorkerMatchData bounded_data;
        uint max1_len = 0;
        BVHTreeOverlap *max1_ov = BLI_bvhtree_overlap_ex(
            tc.tree1,
            tc.tree2,
            &max1_len,
            overlap_index_match_record_workers_cb,
            &bounded_data,
            1,
            BVH_OVERLAP_USE_THREADING | BVH_OVERLAP_RETURN_PAIRS);
        verify_diagonal_overlap("bounded_max1", max1_ov, max1_len, bounded_data);
        MEM_SAFE_DELETE(max1_ov);
      }
    }
    /* Confirm the two reported scheduler values were restored for subsequent tests in
     * `BLI_test`. */
    EXPECT_EQ(BLI_task_scheduler_num_threads(), prev_threads);
    EXPECT_EQ(BLI_system_num_threads_override_get(), prev_override);

    RecordProperty("overlap_distinct_threads", int(observed_worker_tids.size()));
    RecordProperty("overlap_max_call_distinct_threads", max_call_distinct_threads);
#ifdef WITH_TBB
    RecordProperty("execution_mode", "tbb_parallel");
    EXPECT_GE(observed_worker_tids.size(), 1u);
#else
    RecordProperty("execution_mode", "serial_fallback");
    EXPECT_EQ(observed_worker_tids.size(), 1u);
#endif
  }

  for (size_t i = 0; i < kAllKdopAxes.size(); i++) {
    BLI_bvhtree_free(trees_a[i]);
    BLI_bvhtree_free(trees_b[i]);
    BLI_bvhtree_free(trees_disjoint[i]);
  }
}

struct OverlapPairRecorder {
  std::mutex mutex;
  std::vector<std::pair<int, int>> seen;
};

static bool overlap_record_all_cb(void *userdata, int index_a, int index_b, int /*thread*/)
{
  auto *recorder = static_cast<OverlapPairRecorder *>(userdata);
  std::lock_guard<std::mutex> lock(recorder->mutex);
  recorder->seen.emplace_back(index_a, index_b);
  return true;
}

TEST(kdopbvh, SlabGeometryAndInflationAllAxes)
{
  auto make_poly_tree = [](const char axis,
                           const float epsilon,
                           const std::vector<float> &flat_verts) {
    BVHTree *tree = BLI_bvhtree_new(1, epsilon, 4, axis);
    BLI_bvhtree_insert(tree, 0, flat_verts.data(), int(flat_verts.size() / 3));
    BLI_bvhtree_balance(tree);
    return tree;
  };

  /* Build a 2-leaf tree with leaf 0 = test polygon and leaf 1 = shared coincident anchor far away
   * so the roots always overlap and diagonal pruning is exercised below the root during traversal. */
  auto make_poly_with_coincident_leaf_tree = [](const char axis,
                                                const float epsilon,
                                                const std::vector<float> &flat_verts) {
    static constexpr float kCoincidentAnchor[3] = {100.0f, 100.0f, 100.0f};
    BVHTree *tree = BLI_bvhtree_new(2, epsilon, 4, axis);
    BLI_bvhtree_insert(tree, 0, flat_verts.data(), int(flat_verts.size() / 3));
    BLI_bvhtree_insert(tree, 1, kCoincidentAnchor, 1);
    BLI_bvhtree_balance(tree);
    return tree;
  };

  auto trees_overlap = [](const BVHTree *a, const BVHTree *b) {
    uint len = 0;
    BVHTreeOverlap *ov = BLI_bvhtree_overlap(a, b, &len, nullptr, nullptr);
    const bool hit = (len > 0);
    MEM_SAFE_DELETE(ov);
    return hit;
  };

  auto expect_exact_overlap_pairs = [](const BVHTree *a,
                                       const BVHTree *b,
                                       const std::set<std::pair<int, int>> &expected,
                                       const bool check_cb_and_bounded) {
    auto collect_pairs = [](const BVHTreeOverlap *ov, const uint len) {
      std::set<std::pair<int, int>> pairs;
      for (uint k = 0; k < len; k++) {
        pairs.emplace(ov[k].indexA, ov[k].indexB);
      }
      return pairs;
    };

    uint plain_len = 0;
    BVHTreeOverlap *plain_ov = BLI_bvhtree_overlap(a, b, &plain_len, nullptr, nullptr);
    EXPECT_EQ(plain_len, uint(expected.size()));
    EXPECT_EQ(collect_pairs(plain_ov, plain_len), expected);
    MEM_SAFE_DELETE(plain_ov);

    if (check_cb_and_bounded) {
      OverlapPairRecorder cb_rec;
      uint cb_len = 0;
      BVHTreeOverlap *cb_ov = BLI_bvhtree_overlap(a, b, &cb_len, overlap_record_all_cb, &cb_rec);
      EXPECT_EQ(cb_len, uint(expected.size()));
      EXPECT_EQ(collect_pairs(cb_ov, cb_len), expected);
      const std::set<std::pair<int, int>> cb_seen(cb_rec.seen.begin(), cb_rec.seen.end());
      EXPECT_EQ(cb_seen, expected);
      EXPECT_EQ(cb_rec.seen.size(), expected.size());
      MEM_SAFE_DELETE(cb_ov);

      OverlapPairRecorder bounded_rec;
      uint bounded_len = 0;
      BVHTreeOverlap *bounded_ov = BLI_bvhtree_overlap_ex(
          a,
          b,
          &bounded_len,
          overlap_record_all_cb,
          &bounded_rec,
          1,
          BVH_OVERLAP_USE_THREADING | BVH_OVERLAP_RETURN_PAIRS);
      EXPECT_EQ(bounded_len, uint(expected.size()));
      EXPECT_EQ(collect_pairs(bounded_ov, bounded_len), expected);
      const std::set<std::pair<int, int>> bounded_seen(bounded_rec.seen.begin(),
                                                       bounded_rec.seen.end());
      EXPECT_EQ(bounded_seen, expected);
      EXPECT_EQ(bounded_rec.seen.size(), expected.size());
      MEM_SAFE_DELETE(bounded_ov);
    }
  };

  /* Verify all 6 face diagonals (axes 7..12, stored at slots 3..8 in 18-DOP and 7..12 in 26-DOP).
   * Each pair of parallel quads lies on `dot(p, n) = 0` and `dot(p, n) = 1.0` with wide extent
   * along the perpendicular Cartesian axis so 6/8/14-DOP bounds overlap while 18/26-DOP separate
   * them cleanly. */
  struct FaceDiagCase {
    int a;
    int b;
    float sign_b;
    int perp;
  };
  const FaceDiagCase face_cases[6] = {
      {0, 1, 1.0f, 2},   /* axis 7:  {1,  1,  0} */
      {0, 2, 1.0f, 1},   /* axis 8:  {1,  0,  1} */
      {1, 2, 1.0f, 0},   /* axis 9:  {0,  1,  1} */
      {0, 1, -1.0f, 2},  /* axis 10: {1, -1,  0} */
      {0, 2, -1.0f, 1},  /* axis 11: {1,  0, -1} */
      {1, 2, -1.0f, 0},  /* axis 12: {0,  1, -1} */
  };

  const std::set<std::pair<int, int>> kCoincidentOnly = {{1, 1}};
  const std::set<std::pair<int, int>> kBothLeaves = {{0, 0}, {1, 1}};

  for (int c = 0; c < 6; c++) {
    const FaceDiagCase &fc = face_cases[c];
    SCOPED_TRACE(testing::Message() << "face_diagonal_case=" << c);

    /* Quad A on `x_a + sign_b * x_b = 0`, Quad B shifted by `0.5` along `a` and `0.5 * sign_b`
     * along `b`, so `dot(B, n) = 1.0` (Euclidean plane separation = 1 / sqrt(2) ~= 0.7071). */
    std::vector<float> quad_a(12, 0.0f);
    std::vector<float> quad_b(12, 0.0f);
    const float ts[2] = {-1.5f, 1.5f};
    const float ps[2] = {-4.0f, 4.0f};
    int v = 0;
    for (const float t : ts) {
      for (const float p : ps) {
        const size_t base = size_t(v) * 3;
        quad_a[base + size_t(fc.a)] = t;
        quad_a[base + size_t(fc.b)] = -fc.sign_b * t;
        quad_a[base + size_t(fc.perp)] = p;

        quad_b[base + 0] = quad_a[base + 0];
        quad_b[base + 1] = quad_a[base + 1];
        quad_b[base + 2] = quad_a[base + 2];
        quad_b[base + size_t(fc.a)] += 0.5f;
        quad_b[base + size_t(fc.b)] += 0.5f * fc.sign_b;
        v++;
      }
    }

    /* With small epsilon (0.05), 6/8/14-DOP must overlap while 18-DOP and 26-DOP (including
     * cross-layout 18 vs 26 and 26 vs 18) must separate the quads at the root. */
    std::array<BVHTree *, 5> ta{};
    std::array<BVHTree *, 5> tb{};
    std::array<BVHTree *, 5> ta_multi{};
    std::array<BVHTree *, 5> tb_multi{};
    for (size_t i = 0; i < kAllKdopAxes.size(); i++) {
      ta[i] = make_poly_tree(kAllKdopAxes[i], 0.05f, quad_a);
      tb[i] = make_poly_tree(kAllKdopAxes[i], 0.05f, quad_b);
      ta_multi[i] = make_poly_with_coincident_leaf_tree(kAllKdopAxes[i], 0.05f, quad_a);
      tb_multi[i] = make_poly_with_coincident_leaf_tree(kAllKdopAxes[i], 0.05f, quad_b);
    }
    EXPECT_TRUE(trees_overlap(ta[0], tb[0]));   /* 6 vs 6 */
    EXPECT_TRUE(trees_overlap(ta[1], tb[1]));   /* 8 vs 8 */
    EXPECT_TRUE(trees_overlap(ta[2], tb[2]));   /* 14 vs 14 */
    EXPECT_FALSE(trees_overlap(ta[3], tb[3]));  /* 18 vs 18 */
    EXPECT_FALSE(trees_overlap(ta[4], tb[4]));  /* 26 vs 26 */
    EXPECT_FALSE(trees_overlap(ta[3], tb[4]));  /* 18 vs 26 */
    EXPECT_FALSE(trees_overlap(ta[4], tb[3]));  /* 26 vs 18 */
    EXPECT_TRUE(trees_overlap(ta[3], tb[0]));   /* 18 vs 6 (Cartesian only) */
    EXPECT_TRUE(trees_overlap(ta[3], tb[1]));   /* 18 vs 8 (Cartesian only) */
    EXPECT_TRUE(trees_overlap(ta[3], tb[2]));   /* 18 vs 14 (Cartesian only) */
    EXPECT_TRUE(trees_overlap(ta[2], tb[3]));   /* 14 vs 18 (Cartesian only) */

    /* Below-root diagonal pruning: roots overlap via coincident leaf 1, so traversal must
     * descend and prune `(0, 0)` across plain, callback, and bounded paths without ever invoking
     * the callback on `(0, 0)`. */
    expect_exact_overlap_pairs(ta_multi[3], tb_multi[3], kCoincidentOnly, true); /* 18 vs 18 */
    expect_exact_overlap_pairs(ta_multi[4], tb_multi[4], kCoincidentOnly, true); /* 26 vs 26 */
    expect_exact_overlap_pairs(ta_multi[3], tb_multi[4], kCoincidentOnly, true); /* 18 vs 26 */
    expect_exact_overlap_pairs(ta_multi[4], tb_multi[3], kCoincidentOnly, true); /* 26 vs 18 */
    expect_exact_overlap_pairs(ta_multi[0], tb_multi[0], kBothLeaves, false);    /* 6 vs 6 */
    expect_exact_overlap_pairs(ta_multi[1], tb_multi[1], kBothLeaves, false);    /* 8 vs 8 */
    expect_exact_overlap_pairs(ta_multi[2], tb_multi[2], kBothLeaves, false);    /* 14 vs 14 */
    expect_exact_overlap_pairs(ta_multi[3], tb_multi[0], kBothLeaves, false);    /* 18 vs 6 */
    expect_exact_overlap_pairs(ta_multi[3], tb_multi[1], kBothLeaves, false);    /* 18 vs 8 */
    expect_exact_overlap_pairs(ta_multi[3], tb_multi[2], kBothLeaves, false);    /* 18 vs 14 */
    expect_exact_overlap_pairs(ta_multi[2], tb_multi[3], kBothLeaves, false);    /* 14 vs 18 */

    /* Moving-refit diagonal slab check: build a moving quad on `dot(p, n) = 0` whose Cartesian
     * coordinates (`[-0.5, 0.5]` on `a`/`b`, `[-4, 4]` on `perp`) lie inside or on `quad_b`'s
     * original Cartesian bounds (strictly inside on `a`/`b`, sharing the `[-4, 4]` endpoints on
     * `perp`), so updating leaf 0 with `co_moving` leaves the swept Cartesian bounds unchanged and
     * changes 18/26-DOP overlap from separated to overlapping ONLY if diagonal slabs are refit
     * both at the leaf (`BLI_bvhtree_update_node`) and bottom-up (`BLI_bvhtree_update_tree`). */
    std::vector<float> quad_b_moving(12, 0.0f);
    const float moving_ts[2] = {-0.5f, 0.5f};
    int mv = 0;
    for (const float t : moving_ts) {
      for (const float p : ps) {
        const size_t base = size_t(mv) * 3;
        quad_b_moving[base + size_t(fc.a)] = t;
        quad_b_moving[base + size_t(fc.b)] = -fc.sign_b * t;
        quad_b_moving[base + size_t(fc.perp)] = p;
        mv++;
      }
    }
    for (const size_t idx : {size_t(3), size_t(4)}) {
      float bb_min_before[3] = {0.0f, 0.0f, 0.0f};
      float bb_max_before[3] = {0.0f, 0.0f, 0.0f};
      BLI_bvhtree_get_bounding_box(tb[idx], bb_min_before, bb_max_before);
      EXPECT_TRUE(BLI_bvhtree_update_node(tb[idx], 0, quad_b.data(), quad_b_moving.data(), 4));
      BLI_bvhtree_update_tree(tb[idx]);
      float bb_min_after[3] = {0.0f, 0.0f, 0.0f};
      float bb_max_after[3] = {0.0f, 0.0f, 0.0f};
      BLI_bvhtree_get_bounding_box(tb[idx], bb_min_after, bb_max_after);
      EXPECT_EQ_ARRAY(bb_min_after, bb_min_before, 3);
      EXPECT_EQ_ARRAY(bb_max_after, bb_max_before, 3);
      EXPECT_TRUE(
          BLI_bvhtree_update_node(tb_multi[idx], 0, quad_b.data(), quad_b_moving.data(), 4));
      BLI_bvhtree_update_tree(tb_multi[idx]);
    }
    EXPECT_TRUE(trees_overlap(ta[3], tb[3]));   /* 18 vs 18 after moving refit */
    EXPECT_TRUE(trees_overlap(ta[4], tb[4]));   /* 26 vs 26 after moving refit */
    EXPECT_TRUE(trees_overlap(ta[3], tb[4]));   /* 18 vs 26 after moving refit */
    EXPECT_TRUE(trees_overlap(ta[4], tb[3]));   /* 26 vs 18 after moving refit */
    expect_exact_overlap_pairs(ta_multi[3], tb_multi[3], kBothLeaves, true);
    expect_exact_overlap_pairs(ta_multi[4], tb_multi[4], kBothLeaves, true);
    expect_exact_overlap_pairs(ta_multi[3], tb_multi[4], kBothLeaves, true);
    expect_exact_overlap_pairs(ta_multi[4], tb_multi[3], kBothLeaves, true);

    /* Refitting back to the static quad without `co_moving` must tighten the diagonal slabs and
     * separate all 18/26-DOP combinations again. */
    for (const size_t idx : {size_t(3), size_t(4)}) {
      EXPECT_TRUE(BLI_bvhtree_update_node(tb[idx], 0, quad_b.data(), nullptr, 4));
      BLI_bvhtree_update_tree(tb[idx]);
      EXPECT_TRUE(BLI_bvhtree_update_node(tb_multi[idx], 0, quad_b.data(), nullptr, 4));
      BLI_bvhtree_update_tree(tb_multi[idx]);
    }
    EXPECT_FALSE(trees_overlap(ta[3], tb[3]));
    EXPECT_FALSE(trees_overlap(ta[4], tb[4]));
    EXPECT_FALSE(trees_overlap(ta[3], tb[4]));
    EXPECT_FALSE(trees_overlap(ta[4], tb[3]));
    expect_exact_overlap_pairs(ta_multi[3], tb_multi[3], kCoincidentOnly, true);
    expect_exact_overlap_pairs(ta_multi[4], tb_multi[4], kCoincidentOnly, true);
    expect_exact_overlap_pairs(ta_multi[3], tb_multi[4], kCoincidentOnly, true);
    expect_exact_overlap_pairs(ta_multi[4], tb_multi[3], kCoincidentOnly, true);

    for (size_t i = 0; i < kAllKdopAxes.size(); i++) {
      BLI_bvhtree_free(ta[i]);
      BLI_bvhtree_free(tb[i]);
      BLI_bvhtree_free(ta_multi[i]);
      BLI_bvhtree_free(tb_multi[i]);
    }

    /* Exact sqrt(2) inflation check on 18-DOP: threshold is eps = 1 / (2 * sqrt(2)) ~= 0.3536.
     * Using wrong length sqrt(3) would erroneously overlap at eps = 0.34. */
    BVHTree *t18_below_a = make_poly_tree(18, 0.34f, quad_a);
    BVHTree *t18_below_b = make_poly_tree(18, 0.34f, quad_b);
    EXPECT_FALSE(trees_overlap(t18_below_a, t18_below_b));
    BLI_bvhtree_free(t18_below_a);
    BLI_bvhtree_free(t18_below_b);

    BVHTree *t18_above_a = make_poly_tree(18, 0.36f, quad_a);
    BVHTree *t18_above_b = make_poly_tree(18, 0.36f, quad_b);
    EXPECT_TRUE(trees_overlap(t18_above_a, t18_above_b));
    BLI_bvhtree_free(t18_above_a);
    BLI_bvhtree_free(t18_above_b);
  }

  /* Verify corner diagonal `{1, 1, 1}` (axis 3): two triangles on `x + y + z = 0` and
   * `x + y + z = 1` whose Cartesian and all 6 face-diagonal slabs overlap. */
  const std::vector<float> tri_a = {
      2.0f,  -1.0f, -1.0f,
      -1.0f, 2.0f,  -1.0f,
      -1.0f, -1.0f, 2.0f,
  };
  const std::vector<float> tri_b = {
      2.0f + 1.0f / 3.0f,  -1.0f + 1.0f / 3.0f, -1.0f + 1.0f / 3.0f,
      -1.0f + 1.0f / 3.0f, 2.0f + 1.0f / 3.0f,  -1.0f + 1.0f / 3.0f,
      -1.0f + 1.0f / 3.0f, -1.0f + 1.0f / 3.0f, 2.0f + 1.0f / 3.0f,
  };

  std::array<BVHTree *, 5> ca{};
  std::array<BVHTree *, 5> cb{};
  std::array<BVHTree *, 5> ca_multi{};
  std::array<BVHTree *, 5> cb_multi{};
  for (size_t i = 0; i < kAllKdopAxes.size(); i++) {
    ca[i] = make_poly_tree(kAllKdopAxes[i], 0.05f, tri_a);
    cb[i] = make_poly_tree(kAllKdopAxes[i], 0.05f, tri_b);
    ca_multi[i] = make_poly_with_coincident_leaf_tree(kAllKdopAxes[i], 0.05f, tri_a);
    cb_multi[i] = make_poly_with_coincident_leaf_tree(kAllKdopAxes[i], 0.05f, tri_b);
  }
  EXPECT_TRUE(trees_overlap(ca[0], cb[0]));   /* 6 vs 6 */
  EXPECT_FALSE(trees_overlap(ca[1], cb[1]));  /* 8 vs 8 (includes axis 3) */
  EXPECT_FALSE(trees_overlap(ca[2], cb[2]));  /* 14 vs 14 */
  EXPECT_TRUE(trees_overlap(ca[3], cb[3]));   /* 18 vs 18 (no corner diagonals) */
  EXPECT_FALSE(trees_overlap(ca[4], cb[4]));  /* 26 vs 26 */
  EXPECT_FALSE(trees_overlap(ca[2], cb[4]));  /* 14 vs 26 */
  EXPECT_FALSE(trees_overlap(ca[1], cb[4]));  /* 8 vs 26 */

  expect_exact_overlap_pairs(ca_multi[0], cb_multi[0], kBothLeaves, false);     /* 6 vs 6 */
  expect_exact_overlap_pairs(ca_multi[1], cb_multi[1], kCoincidentOnly, true);  /* 8 vs 8 */
  expect_exact_overlap_pairs(ca_multi[2], cb_multi[2], kCoincidentOnly, true);  /* 14 vs 14 */
  expect_exact_overlap_pairs(ca_multi[3], cb_multi[3], kBothLeaves, false);     /* 18 vs 18 */
  expect_exact_overlap_pairs(ca_multi[4], cb_multi[4], kCoincidentOnly, true);  /* 26 vs 26 */
  expect_exact_overlap_pairs(ca_multi[2], cb_multi[4], kCoincidentOnly, true);  /* 14 vs 26 */
  expect_exact_overlap_pairs(ca_multi[4], cb_multi[2], kCoincidentOnly, true);  /* 26 vs 14 */
  expect_exact_overlap_pairs(ca_multi[1], cb_multi[4], kCoincidentOnly, true);  /* 8 vs 26 */
  expect_exact_overlap_pairs(ca_multi[4], cb_multi[1], kCoincidentOnly, true);  /* 26 vs 8 */
  expect_exact_overlap_pairs(ca_multi[3], cb_multi[4], kBothLeaves, true);      /* 18 vs 26 */
  expect_exact_overlap_pairs(ca_multi[4], cb_multi[3], kBothLeaves, true);      /* 26 vs 18 */

  for (size_t i = 0; i < kAllKdopAxes.size(); i++) {
    BLI_bvhtree_free(ca[i]);
    BLI_bvhtree_free(cb[i]);
    BLI_bvhtree_free(ca_multi[i]);
    BLI_bvhtree_free(cb_multi[i]);
  }
}

static void concurrent_nearest_cb(void *userdata,
                                  const int index,
                                  const float co[3],
                                  BVHTreeNearest *nearest)
{
  const auto *data = static_cast<const PointQueryData *>(userdata);
  if (index < 0 || size_t(index) >= data->points->size()) {
    return;
  }
  const float *pt = (*data->points)[size_t(index)].data();
  const float dist_sq = len_squared_v3v3(co, pt);
  if (dist_sq < nearest->dist_sq) {
    nearest->index = index;
    nearest->dist_sq = dist_sq;
    copy_v3_v3(nearest->co, pt);
  }
}

static void concurrent_raycast_cb(void *userdata,
                                  const int index,
                                  const BVHTreeRay *ray,
                                  BVHTreeRayHit *hit)
{
  const auto *data = static_cast<const PointQueryData *>(userdata);
  if (index < 0 || size_t(index) >= data->points->size()) {
    return;
  }
  const float *pt = (*data->points)[size_t(index)].data();
  float diff[3];
  sub_v3_v3v3(diff, pt, ray->origin);
  const float proj = dot_v3v3(diff, ray->direction);
  if (proj < 0.0f || proj >= hit->dist) {
    return;
  }
  float closest[3];
  madd_v3_v3v3fl(closest, ray->origin, ray->direction, proj);
  const float perp_sq = len_squared_v3v3(closest, pt);
  const float tol = std::max(ray->radius, 1e-3f);
  if (perp_sq <= tol * tol) {
    hit->index = index;
    hit->dist = proj;
    copy_v3_v3(hit->co, pt);
  }
}

static bool concurrent_overlap_match_cb(void *userdata,
                                        const int index_a,
                                        const int index_b,
                                        const int /*thread*/)
{
  if (index_a != index_b) {
    return false;
  }
  auto *match_count = static_cast<int *>(userdata);
  (*match_count)++;
  return true;
}

TEST(kdopbvh, ConcurrentReadOnlyQueriesAllAxes)
{
  /* Deterministic multi-thread concurrency test on shared read-only BVH trees: launch explicit
   * `std::thread` workers synchronized through a condition-variable latch so true concurrent
   * execution is guaranteed independently of TBB scheduling or runner core count. */
  constexpr int kPoints = 256;
  constexpr int kWorkerThreads = 4;
  constexpr float kEpsilon = 0.01f;

  std::unique_ptr<RNG, RngDeleter> rng(BLI_rng_new(9191));
  std::vector<std::array<float, 3>> points(kPoints);
  for (int i = 0; i < kPoints; i++) {
    if (i == 0) {
      points[size_t(i)] = {-500.0f, -400.0f, -300.0f};
    }
    else if (i == 1) {
      points[size_t(i)] = {500.0f, 400.0f, 300.0f};
    }
    else if (i == 2) {
      points[size_t(i)] = {0.0f, 200.0f, 0.0f};
    }
    else if (i == 3) {
      points[size_t(i)] = {0.0f, 200.0f, 5.0f};
    }
    else {
      rng_v3_round(points[size_t(i)].data(), 3, rng.get(), 1000, 10.0f);
    }
  }

  auto build_tree = [&](const char axis) {
    std::unique_ptr<BVHTree, BVHTreeDeleter> tree(BLI_bvhtree_new(kPoints, kEpsilon, 4, axis));
    for (int i = 0; i < kPoints; i++) {
      BLI_bvhtree_insert(tree.get(), i, points[size_t(i)].data(), 1);
    }
    BLI_bvhtree_balance(tree.get());
    return tree;
  };

  std::array<std::unique_ptr<BVHTree, BVHTreeDeleter>, 5> shared_trees;
  for (size_t i = 0; i < kAllKdopAxes.size(); i++) {
    shared_trees[i] = build_tree(kAllKdopAxes[i]);
    ASSERT_NE(shared_trees[i], nullptr);
  }
  std::unique_ptr<BVHTree, BVHTreeDeleter> shared_18_b = build_tree(18);
  std::unique_ptr<BVHTree, BVHTreeDeleter> shared_26_b = build_tree(26);
  ASSERT_NE(shared_18_b, nullptr);
  ASSERT_NE(shared_26_b, nullptr);

  struct WorkerResult {
    std::thread::id tid;
    int checks = 0;
    std::string error;
  };

  StartLatch start_latch(kWorkerThreads);
  std::array<WorkerResult, kWorkerThreads> results;
  std::vector<std::thread> workers;
  workers.reserve(kWorkerThreads);

  for (int w = 0; w < kWorkerThreads; w++) {
    workers.emplace_back([&, w]() {
      WorkerResult &res = results[size_t(w)];
      res.tid = std::this_thread::get_id();
      start_latch.arrive_and_wait();

      auto fail = [&](const std::string &msg) {
        if (res.error.empty()) {
          res.error = msg;
        }
      };

      PointQueryData qdata{&points};
      const float ray_all_origin[3] = {0.0f, 200.0f, -5.0f};
      const float ray_dir[3] = {0.0f, 0.0f, 1.0f};

      for (size_t axis_i = 0; axis_i < kAllKdopAxes.size(); axis_i++) {
        const BVHTree *tree = shared_trees[axis_i].get();
        const float effective_eps = BLI_bvhtree_get_epsilon(tree);

        for (int idx = w; idx < kPoints; idx += kWorkerThreads) {
          const float *pt = points[size_t(idx)].data();

          const int nearest_dfs = BLI_bvhtree_find_nearest(tree, pt, nullptr, nullptr, nullptr);
          if (nearest_dfs < 0 || nearest_dfs >= kPoints ||
              len_squared_v3v3(pt, points[size_t(nearest_dfs)].data()) > 1e-8f)
          {
            fail("find_nearest mismatch");
            return;
          }

          BVHTreeNearest nearest{};
          nearest.index = -1;
          nearest.dist_sq = FLT_MAX;
          const int nearest_opt = BLI_bvhtree_find_nearest_ex(
              tree, pt, &nearest, concurrent_nearest_cb, &qdata, BVH_NEAREST_OPTIMAL_ORDER);
          if (nearest_opt < 0 || nearest_opt >= kPoints || nearest.dist_sq > 1e-8f) {
            fail("find_nearest_ex optimal mismatch");
            return;
          }

          const int first_hit = BLI_bvhtree_find_nearest_first(tree, pt, 1.0f, nullptr, nullptr);
          if (first_hit < 0 || first_hit >= kPoints ||
              std::fabs(points[size_t(first_hit)][0] - pt[0]) > effective_eps + 1e-4f ||
              std::fabs(points[size_t(first_hit)][1] - pt[1]) > effective_eps + 1e-4f ||
              std::fabs(points[size_t(first_hit)][2] - pt[2]) > effective_eps + 1e-4f)
          {
            fail("find_nearest_first mismatch");
            return;
          }

          const float ray_origin[3] = {pt[0], pt[1], pt[2] - 2.0f};
          BVHTreeRayHit hit{};
          hit.index = -1;
          hit.dist = 10.0f;
          const int ray_idx = BLI_bvhtree_ray_cast(
              tree, ray_origin, ray_dir, 0.0f, &hit, concurrent_raycast_cb, &qdata);
          if (ray_idx < 0 || ray_idx >= kPoints || hit.dist > 2.0f + 1e-3f) {
            fail("ray_cast zero-radius mismatch");
            return;
          }

          std::vector<int> range_hits;
          const int range_count = BLI_bvhtree_range_query(
              tree, pt, 0.05f, range_collect_cb, &range_hits);
          if (range_count < 1 ||
              std::find(range_hits.begin(), range_hits.end(), idx) == range_hits.end())
          {
            fail("range_query missing queried leaf");
            return;
          }
          res.checks++;
        }

        std::vector<int> ray_all_hits;
        BLI_bvhtree_ray_cast_all(
            tree, ray_all_origin, ray_dir, 0.05f, 20.0f, point_raycast_collect_cb, &ray_all_hits);
        std::sort(ray_all_hits.begin(), ray_all_hits.end());
        if (ray_all_hits != (std::vector<int>{2, 3})) {
          fail("ray_cast_all mismatch");
          return;
        }

        float plane[4] = {1.0f, 0.0f, 0.0f, 0.0f};
        uint isect_len = 0;
        int *isect = BLI_bvhtree_intersect_plane(tree, plane, &isect_len);
        bool found2 = false;
        bool found3 = false;
        if (isect != nullptr) {
          for (uint k = 0; k < isect_len; k++) {
            if (isect[k] == 2) {
              found2 = true;
            }
            if (isect[k] == 3) {
              found3 = true;
            }
          }
          MEM_SAFE_DELETE(isect);
        }
        if (!found2 || !found3) {
          fail("intersect_plane missing deterministic plane leaves");
          return;
        }
        res.checks++;
      }

      /* Concurrent read-only overlap queries across shared 18-DOP and 26-DOP trees (both
       * unbounded callback and bounded `max_interactions = 1` traversal). */
      auto check_diag_pairs = [&](const BVHTreeOverlap *ov, const uint len) {
        if (ov == nullptr || len != uint(kPoints)) {
          return false;
        }
        std::vector<bool> seen(kPoints, false);
        for (uint k = 0; k < len; k++) {
          if (ov[k].indexA != ov[k].indexB || ov[k].indexA < 0 || ov[k].indexA >= kPoints) {
            return false;
          }
          seen[size_t(ov[k].indexA)] = true;
        }
        return std::all_of(seen.begin(), seen.end(), [](const bool v) { return v; });
      };
      const std::array<std::pair<const BVHTree *, const BVHTree *>, 3> overlap_pairs = {{
          {shared_trees[3].get(), shared_18_b.get()},
          {shared_trees[3].get(), shared_26_b.get()},
          {shared_26_b.get(), shared_trees[3].get()},
      }};
      for (const auto &pair : overlap_pairs) {
        int cb_matches = 0;
        uint cb_len = 0;
        BVHTreeOverlap *cb_ov = BLI_bvhtree_overlap_ex(pair.first,
                                                       pair.second,
                                                       &cb_len,
                                                       concurrent_overlap_match_cb,
                                                       &cb_matches,
                                                       0,
                                                       BVH_OVERLAP_RETURN_PAIRS);
        const bool cb_ok = (cb_matches == kPoints && check_diag_pairs(cb_ov, cb_len));
        MEM_SAFE_DELETE(cb_ov);
        if (!cb_ok) {
          fail("concurrent overlap callback mismatch");
          return;
        }

        int bounded_matches = 0;
        uint bounded_len = 0;
        BVHTreeOverlap *bounded_ov = BLI_bvhtree_overlap_ex(pair.first,
                                                            pair.second,
                                                            &bounded_len,
                                                            concurrent_overlap_match_cb,
                                                            &bounded_matches,
                                                            1,
                                                            BVH_OVERLAP_RETURN_PAIRS);
        const bool bounded_ok = (bounded_matches == kPoints &&
                                 check_diag_pairs(bounded_ov, bounded_len));
        MEM_SAFE_DELETE(bounded_ov);
        if (!bounded_ok) {
          fail("concurrent bounded overlap mismatch");
          return;
        }
        res.checks++;
      }
    });
  }

  for (std::thread &worker : workers) {
    worker.join();
  }

  std::set<std::thread::id> distinct_tids;
  for (int w = 0; w < kWorkerThreads; w++) {
    distinct_tids.insert(results[size_t(w)].tid);
    EXPECT_TRUE(results[size_t(w)].error.empty())
        << "Worker " << w << " failed: " << results[size_t(w)].error;
    EXPECT_GT(results[size_t(w)].checks, 0) << "Worker " << w;
  }
  EXPECT_EQ(distinct_tids.size(), size_t(kWorkerThreads));
  RecordProperty("concurrent_query_threads", int(distinct_tids.size()));
}

}  // namespace blender
