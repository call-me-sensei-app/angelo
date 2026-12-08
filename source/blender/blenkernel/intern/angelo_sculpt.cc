/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include <algorithm>
#include <array>
#include <cfloat>
#include <cmath>
#include <cstdint>
#include <memory>
#include <mutex>
#include <vector>

#include "BKE_angelo_sculpt.hh"
#include "BKE_attribute.hh"
#include "BKE_attribute_storage.hh"
#include "BKE_blender.hh"
#include "BKE_mesh.hh"
#include "BKE_mesh_runtime.hh"
#include "BKE_object_types.hh"
#include "BKE_paint.hh"
#include "BKE_paint_bvh.hh"
#include "BKE_subdiv_ccg.hh"
#include "BLI_implicit_sharing_ptr.hh"
#include "BLI_math_geom.hh"
#include "BLI_math_vector.hh"
#include "BLI_math_vector_c.hh"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"

namespace blender::bke::angelo {

namespace {

/* -------------------------------------------------------------------- */
/** \name Bit-Exact Lazy Per-Leaf Mini-BVH for Mesh PBVH Raycasts
 *
 * Each Mesh PBVH leaf holds ~400-2000 triangles. Repeated #surface_query raycasts
 * (e.g., silhouette/probe scans between strokes) previously linearly scanned every
 * triangle in every intersected PBVH leaf. We lazily build a compact 32-byte-node
 * binary AABB mini-BVH per leaf on first ray hit, keyed on O(1)
 * #WeakImplicitSharingPtr versions (position, corners, face offsets, hide_poly)
 * plus PBVH/leaf identity and bounds so any sculpt stroke, hide edit, or rebuild
 * invalidates cleanly with zero ABA risk.
 *
 * Pruning uses strict `tmin > best_dist` (never `>=`) on conservatively padded
 * AABBs and resolves exact distance ties by original linear scan order (`order_idx`),
 * matching #pbvh::node_raycast_mesh bit-for-bit.
 * \{ */

constexpr int MINI_BVH_MIN_TRIS = 16;
constexpr int MINI_BVH_LEAF_MAX = 8;
constexpr int MINI_BVH_MAX_DEPTH = 24;
constexpr size_t MINI_BVH_MAX_CACHED_TREES = 4;

struct MiniBVHTri {
  int v0;
  int v1;
  int v2;
  int face_idx;
  uint32_t order_idx;
};

struct MiniBVHNode {
  float min_x;
  float min_y;
  float min_z;
  int first; /* >= 0: leaf start in `tris`; < 0: internal node, right child = ~first (left = idx + 1) */
  float max_x;
  float max_y;
  float max_z;
  int count; /* > 0: leaf tri count; 0: internal node */
};

struct LeafMiniBVH {
  bool built = false;
  bool use_linear = false;
  Bounds<float3> bounds{};
  uint32_t node_flag = 0;
  const int *faces_ptr = nullptr;
  int64_t faces_num = 0;
  Vector<MiniBVHNode> nodes;
  Vector<MiniBVHTri> tris;
};

struct TreeMiniBVHCache {
  std::mutex mutex;
  const pbvh::Tree *tree = nullptr;
  const pbvh::MeshNode *nodes_ptr = nullptr;
  int nodes_num = 0;
  uint32_t object_uid = 0;
  uint32_t mesh_uid = 0;
  int verts_num = 0;
  int faces_num = 0;
  int corners_num = 0;
  const int3 *triangles_ptr = nullptr;
  int64_t triangles_num = 0;
  const bool *hidden_ptr = nullptr;
  int64_t hidden_num = 0;
  WeakImplicitSharingPtr pos_info;
  int64_t pos_version = 0;
  WeakImplicitSharingPtr corners_info;
  int64_t corners_version = 0;
  WeakImplicitSharingPtr face_offsets_info;
  int64_t face_offsets_version = 0;
  WeakImplicitSharingPtr hide_info;
  int64_t hide_version = 0;
  Vector<LeafMiniBVH> leaves;
};

struct MiniBVHCacheStore {
  std::mutex mutex;
  std::vector<std::shared_ptr<TreeMiniBVHCache>> entries;
  std::once_flag atexit_flag;
};

static MiniBVHCacheStore &mini_bvh_store()
{
  static MiniBVHCacheStore store;
  return store;
}

static void mini_bvh_clear_atexit(void * /*user_data*/)
{
  MiniBVHCacheStore &store = mini_bvh_store();
  std::lock_guard<std::mutex> lock(store.mutex);
  store.entries.clear();
}

static const ImplicitSharingInfo *mesh_attr_sharing_info(const Mesh &mesh, const StringRef name)
{
  const Attribute *attribute = mesh.attribute_storage.wrap().lookup(name);
  if (attribute == nullptr) {
    return nullptr;
  }
  return std::visit([](const auto &data) { return data.sharing_info.get(); }, attribute->data());
}

static WeakImplicitSharingPtr make_weak_sharing(const ImplicitSharingInfo *info)
{
  if (info != nullptr) {
    info->add_weak_user();
  }
  return WeakImplicitSharingPtr(info);
}

static std::shared_ptr<TreeMiniBVHCache> acquire_tree_cache(const Object &object,
                                                            const Mesh &mesh,
                                                            const pbvh::Tree &tree,
                                                            const Span<pbvh::MeshNode> mesh_nodes,
                                                            const Span<float3> positions,
                                                            const Span<int3> triangles,
                                                            const Span<bool> hidden)
{
  /* Only cache when raycasting directly against the Mesh's version-tracked base positions. */
  if (positions.data() != mesh.vert_positions().data()) {
    return nullptr;
  }
  const ImplicitSharingInfo *pos_info = mesh_attr_sharing_info(mesh, "position");
  const ImplicitSharingInfo *corners_info = mesh_attr_sharing_info(mesh, ".corner_vert");
  const ImplicitSharingInfo *face_offsets_info = mesh.runtime->face_offsets_sharing_info;
  const ImplicitSharingInfo *hide_info = mesh_attr_sharing_info(mesh, ".hide_poly");
  if (pos_info == nullptr || corners_info == nullptr ||
      (!hidden.is_empty() && hide_info == nullptr))
  {
    return nullptr;
  }

  const int64_t pos_ver = pos_info->version();
  const int64_t corners_ver = corners_info->version();
  const int64_t face_offsets_ver = face_offsets_info ? face_offsets_info->version() : 0;
  const int64_t hide_ver = hide_info ? hide_info->version() : 0;

  MiniBVHCacheStore &store = mini_bvh_store();
  std::call_once(store.atexit_flag,
                 []() { BKE_blender_atexit_register(mini_bvh_clear_atexit, nullptr); });

  std::lock_guard<std::mutex> lock(store.mutex);

  /* Drop any cached entries whose Mesh position buffer was already freed. */
  store.entries.erase(
      std::remove_if(store.entries.begin(),
                     store.entries.end(),
                     [](const std::shared_ptr<TreeMiniBVHCache> &entry) {
                       return !entry || (entry->pos_info && entry->pos_info->strong_users() == 0);
                     }),
      store.entries.end());

  for (size_t i = 0; i < store.entries.size(); i++) {
    const std::shared_ptr<TreeMiniBVHCache> &entry = store.entries[i];
    if (entry->tree == &tree && entry->nodes_ptr == mesh_nodes.data() &&
        entry->nodes_num == int(mesh_nodes.size()) && entry->object_uid == object.id.session_uid &&
        entry->mesh_uid == mesh.id.session_uid && entry->verts_num == mesh.verts_num &&
        entry->faces_num == mesh.faces_num && entry->corners_num == mesh.corners_num &&
        entry->triangles_ptr == triangles.data() && entry->triangles_num == triangles.size() &&
        entry->hidden_ptr == hidden.data() && entry->hidden_num == hidden.size() &&
        entry->pos_info.get() == pos_info && entry->pos_version == pos_ver &&
        entry->corners_info.get() == corners_info && entry->corners_version == corners_ver &&
        entry->face_offsets_info.get() == face_offsets_info &&
        entry->face_offsets_version == face_offsets_ver && entry->hide_info.get() == hide_info &&
        entry->hide_version == hide_ver)
    {
      if (i != 0) {
        std::rotate(store.entries.begin(), store.entries.begin() + ptrdiff_t(i),
                    store.entries.begin() + ptrdiff_t(i + 1));
      }
      return store.entries[0];
    }
  }

  /* Evict any stale entry for the same tree/mesh before inserting the fresh generation. */
  store.entries.erase(std::remove_if(store.entries.begin(),
                                     store.entries.end(),
                                     [&](const std::shared_ptr<TreeMiniBVHCache> &entry) {
                                       return entry->tree == &tree ||
                                              entry->mesh_uid == mesh.id.session_uid;
                                     }),
                      store.entries.end());
  while (store.entries.size() >= MINI_BVH_MAX_CACHED_TREES) {
    store.entries.pop_back();
  }

  auto fresh = std::make_shared<TreeMiniBVHCache>();
  fresh->tree = &tree;
  fresh->nodes_ptr = mesh_nodes.data();
  fresh->nodes_num = int(mesh_nodes.size());
  fresh->object_uid = object.id.session_uid;
  fresh->mesh_uid = mesh.id.session_uid;
  fresh->verts_num = mesh.verts_num;
  fresh->faces_num = mesh.faces_num;
  fresh->corners_num = mesh.corners_num;
  fresh->triangles_ptr = triangles.data();
  fresh->triangles_num = triangles.size();
  fresh->hidden_ptr = hidden.data();
  fresh->hidden_num = hidden.size();
  fresh->pos_info = make_weak_sharing(pos_info);
  fresh->pos_version = pos_ver;
  fresh->corners_info = make_weak_sharing(corners_info);
  fresh->corners_version = corners_ver;
  fresh->face_offsets_info = make_weak_sharing(face_offsets_info);
  fresh->face_offsets_version = face_offsets_ver;
  fresh->hide_info = make_weak_sharing(hide_info);
  fresh->hide_version = hide_ver;
  fresh->leaves.resize(mesh_nodes.size());

  store.entries.insert(store.entries.begin(), fresh);
  return fresh;
}

static inline bool is_finite_point(const float3 &p)
{
  return std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.z);
}

static void build_leaf_mini_bvh(LeafMiniBVH &leaf,
                                const pbvh::MeshNode &node,
                                const Span<float3> positions,
                                const OffsetIndices<int> faces,
                                const Span<int> corners,
                                const Span<int3> triangles,
                                const Span<bool> hidden)
{
  leaf.built = true;
  leaf.use_linear = false;
  leaf.bounds = node.bounds();
  leaf.node_flag = uint32_t(node.flag_);
  leaf.faces_ptr = node.faces().data();
  leaf.faces_num = node.faces().size();
  leaf.nodes.clear();
  leaf.tris.clear();

  const Span<int> face_indices = node.faces();
  leaf.tris.reserve(face_indices.size() * 2);

  uint32_t order_idx = 0;
  for (const int face_i : face_indices) {
    if (!hidden.is_empty() && hidden[face_i]) {
      continue;
    }
    for (const int tri_i : mesh::face_triangles_range(faces, face_i)) {
      const int3 &tri = triangles[tri_i];
      leaf.tris.append(
          {corners[tri[0]], corners[tri[1]], corners[tri[2]], face_i, order_idx++});
    }
  }

  const int tris_num = int(leaf.tris.size());
  if (tris_num <= MINI_BVH_MIN_TRIS) {
    return;
  }

  struct TriBuild {
    float3 bmin;
    float3 bmax;
    float3 centroid;
    int orig_pos;
  };
  Vector<TriBuild> build(tris_num);
  for (int i = 0; i < tris_num; i++) {
    const MiniBVHTri &t = leaf.tris[i];
    const float3 &p0 = positions[t.v0];
    const float3 &p1 = positions[t.v1];
    const float3 &p2 = positions[t.v2];
    if (!is_finite_point(p0) || !is_finite_point(p1) || !is_finite_point(p2)) [[unlikely]] {
      leaf.use_linear = true;
      leaf.nodes.clear();
      return;
    }
    const float3 bmin = math::min(math::min(p0, p1), p2);
    const float3 bmax = math::max(math::max(p0, p1), p2);
    build[i] = {bmin, bmax, (bmin + bmax) * 0.5f, i};
  }

  leaf.nodes.reserve(size_t(tris_num));

  auto build_recursive = [&](auto &self, const int begin, const int end, const int depth) -> void {
    const int node_idx = int(leaf.nodes.size());
    leaf.nodes.append({});

    float3 bmin(FLT_MAX);
    float3 bmax(-FLT_MAX);
    float3 cmin(FLT_MAX);
    float3 cmax(-FLT_MAX);
    for (int i = begin; i < end; i++) {
      bmin = math::min(bmin, build[i].bmin);
      bmax = math::max(bmax, build[i].bmax);
      cmin = math::min(cmin, build[i].centroid);
      cmax = math::max(cmax, build[i].centroid);
    }

    /* Conservative inflation guarantees zero false-negative misses on grazing hits. */
    const float pad_x = 1e-5f * (1.0f + std::max(std::abs(bmin.x), std::abs(bmax.x)));
    const float pad_y = 1e-5f * (1.0f + std::max(std::abs(bmin.y), std::abs(bmax.y)));
    const float pad_z = 1e-5f * (1.0f + std::max(std::abs(bmin.z), std::abs(bmax.z)));
    leaf.nodes[node_idx].min_x = bmin.x - pad_x;
    leaf.nodes[node_idx].min_y = bmin.y - pad_y;
    leaf.nodes[node_idx].min_z = bmin.z - pad_z;
    leaf.nodes[node_idx].max_x = bmax.x + pad_x;
    leaf.nodes[node_idx].max_y = bmax.y + pad_y;
    leaf.nodes[node_idx].max_z = bmax.z + pad_z;

    const int count = end - begin;
    if (count <= MINI_BVH_LEAF_MAX || depth >= MINI_BVH_MAX_DEPTH) {
      leaf.nodes[node_idx].first = begin;
      leaf.nodes[node_idx].count = count;
      return;
    }

    const float3 extent = cmax - cmin;
    int axis = 0;
    if (extent.y > extent.x) {
      axis = 1;
    }
    if (extent.z > extent[axis]) {
      axis = 2;
    }

    const float split = 0.5f * (cmin[axis] + cmax[axis]);
    auto it_mid = std::partition(build.begin() + begin,
                                 build.begin() + end,
                                 [axis, split](const TriBuild &item) {
                                   return item.centroid[axis] < split;
                                 });
    int mid = int(it_mid - build.begin());
    if (mid == begin || mid == end) {
      mid = begin + count / 2;
      std::nth_element(build.begin() + begin,
                       build.begin() + mid,
                       build.begin() + end,
                       [axis](const TriBuild &a, const TriBuild &b) {
                         return a.centroid[axis] < b.centroid[axis];
                       });
    }

    self(self, begin, mid, depth + 1);
    const int right_idx = int(leaf.nodes.size());
    leaf.nodes[node_idx].first = ~right_idx;
    leaf.nodes[node_idx].count = 0;
    self(self, mid, end, depth + 1);
  };

  build_recursive(build_recursive, 0, tris_num, 0);

  Vector<MiniBVHTri> reordered(tris_num);
  for (int i = 0; i < tris_num; i++) {
    reordered[i] = leaf.tris[build[i].orig_pos];
  }
  leaf.tris = std::move(reordered);
}

static inline bool ray_mini_aabb_tmin(const MiniBVHNode &node,
                                      const float3 &origin,
                                      const float3 &ray,
                                      const float3 &inv_dir,
                                      const float best_dist,
                                      float &r_tmin)
{
  float tmin = 0.0f;
  float tmax = best_dist;

  if (ray.x == 0.0f) {
    if (origin.x < node.min_x || origin.x > node.max_x) {
      return false;
    }
  }
  else {
    float t0 = (node.min_x - origin.x) * inv_dir.x;
    float t1 = (node.max_x - origin.x) * inv_dir.x;
    if (t0 > t1) {
      std::swap(t0, t1);
    }
    tmin = std::max(tmin, t0);
    tmax = std::min(tmax, t1);
  }

  if (ray.y == 0.0f) {
    if (origin.y < node.min_y || origin.y > node.max_y) {
      return false;
    }
  }
  else {
    float t0 = (node.min_y - origin.y) * inv_dir.y;
    float t1 = (node.max_y - origin.y) * inv_dir.y;
    if (t0 > t1) {
      std::swap(t0, t1);
    }
    tmin = std::max(tmin, t0);
    tmax = std::min(tmax, t1);
  }

  if (ray.z == 0.0f) {
    if (origin.z < node.min_z || origin.z > node.max_z) {
      return false;
    }
  }
  else {
    float t0 = (node.min_z - origin.z) * inv_dir.z;
    float t1 = (node.max_z - origin.z) * inv_dir.z;
    if (t0 > t1) {
      std::swap(t0, t1);
    }
    tmin = std::max(tmin, t0);
    tmax = std::min(tmax, t1);
  }

  /* Strict `>` pruning (never `>=`) preserves exact distance ties. */
  if (tmin > tmax || tmin > best_dist) {
    return false;
  }
  r_tmin = tmin;
  return true;
}

static bool raycast_leaf_mini_bvh(const LeafMiniBVH &leaf,
                                  const Span<float3> positions,
                                  const float3 &origin,
                                  const float3 &ray,
                                  const float3 &inv_dir,
                                  const IsectRayPrecalc *precalc,
                                  SurfaceSample &sample)
{
  if (leaf.tris.is_empty()) {
    return false;
  }

  const float initial_dist = sample.distance;
  float best_dist = initial_dist;
  uint32_t best_order = UINT32_MAX;
  const MiniBVHTri *best_tri = nullptr;

  auto test_range = [&](const int first, const int count) {
    const MiniBVHTri *tri_ptr = leaf.tris.data() + first;
    for (int i = 0; i < count; i++) {
      const MiniBVHTri &t = tri_ptr[i];
      float depth_test;
      if (isect_ray_tri_watertight_v3(origin,
                                      precalc,
                                      positions[t.v0],
                                      positions[t.v1],
                                      positions[t.v2],
                                      &depth_test,
                                      nullptr) &&
          depth_test < initial_dist &&
          (depth_test < best_dist || (depth_test == best_dist && t.order_idx < best_order)))
      {
        best_dist = depth_test;
        best_order = t.order_idx;
        best_tri = &t;
      }
    }
  };

  if (leaf.nodes.is_empty()) {
    test_range(0, int(leaf.tris.size()));
  }
  else {
    float root_tmin = 0.0f;
    if (ray_mini_aabb_tmin(leaf.nodes[0], origin, ray, inv_dir, best_dist, root_tmin)) {
      struct StackItem {
        int node_idx;
        float tmin;
      };
      StackItem stack[64];
      int stack_top = 0;
      stack[stack_top++] = {0, root_tmin};

      while (stack_top > 0) {
        const StackItem item = stack[--stack_top];
        /* Strict `>` keeps any box that might hold an exact-distance tie with smaller order_idx. */
        if (item.tmin > best_dist) {
          continue;
        }
        const MiniBVHNode &node = leaf.nodes[item.node_idx];
        if (node.count > 0) {
          test_range(node.first, node.count);
          continue;
        }
        const int left_idx = item.node_idx + 1;
        const int right_idx = ~node.first;
        float left_tmin = 0.0f;
        float right_tmin = 0.0f;
        const bool hit_left = ray_mini_aabb_tmin(
            leaf.nodes[left_idx], origin, ray, inv_dir, best_dist, left_tmin);
        const bool hit_right = ray_mini_aabb_tmin(
            leaf.nodes[right_idx], origin, ray, inv_dir, best_dist, right_tmin);
        if (hit_left && hit_right) {
          if (left_tmin <= right_tmin) {
            stack[stack_top++] = {right_idx, right_tmin};
            stack[stack_top++] = {left_idx, left_tmin};
          }
          else {
            stack[stack_top++] = {left_idx, left_tmin};
            stack[stack_top++] = {right_idx, right_tmin};
          }
        }
        else if (hit_left) {
          stack[stack_top++] = {left_idx, left_tmin};
        }
        else if (hit_right) {
          stack[stack_top++] = {right_idx, right_tmin};
        }
      }
    }
  }

  if (best_tri == nullptr) {
    return false;
  }

  /* Compute normal & closest vertex identically to #pbvh::calc_mesh_intersect_data. */
  sample.distance = best_dist;
  const std::array<int, 3> verts = {best_tri->v0, best_tri->v1, best_tri->v2};
  const std::array<const float *, 3> co = {
      positions[verts[0]], positions[verts[1]], positions[verts[2]]};
  normal_tri_v3(sample.normal, co[0], co[1], co[2]);
  const float3 location = origin + ray * best_dist;
  float3 nearest_vertex_co(0.0f);
  for (int i = 0; i < 3; i++) {
    if (i == 0 ||
        len_squared_v3v3(location, co[i]) < len_squared_v3v3(location, nearest_vertex_co))
    {
      nearest_vertex_co = co[i];
      sample.vertex = verts[i];
      sample.face = best_tri->face_idx;
    }
  }
  return true;
}

/** \} */

}  // namespace

/** The live base-mesh positions the PBVH reads (#pbvh::vert_positions_eval). */
static Span<float3> live_mesh_positions(const FunctionRef<const Depsgraph &()> depsgraph,
                                        const Object &object)
{
  Span<float3> positions;
  if (!pbvh::vert_positions_eval_without_depsgraph(object, positions)) {
    positions = pbvh::vert_positions_eval(depsgraph(), object);
  }
  return positions;
}

std::optional<float3> surface_vertex(const FunctionRef<const Depsgraph &()> depsgraph,
                                     Object &object,
                                     const int index)
{
  const SculptSession *ss = object.runtime->sculpt_session;
  if (!ss || ss->bm || index < 0) {
    return std::nullopt;
  }
  const Span<float3> positions = ss->subdiv_ccg ? ss->subdiv_ccg->positions.as_span() :
                                                  live_mesh_positions(depsgraph, object);
  return index < positions.size() ? std::make_optional(positions[index]) : std::nullopt;
}

std::optional<float3> surface_vertex(const Depsgraph &depsgraph, Object &object, const int index)
{
  return surface_vertex([&]() -> const Depsgraph & { return depsgraph; }, object, index);
}

std::optional<SurfaceSample> surface_query(const Depsgraph &depsgraph,
                                           Object &object,
                                           const float3 &origin,
                                           const float3 &direction,
                                           const float max_distance)
{
  return surface_query(
      [&]() -> const Depsgraph & { return depsgraph; }, object, origin, direction, max_distance);
}

std::optional<SurfaceSample> surface_query(const FunctionRef<const Depsgraph &()> depsgraph,
                                           Object &object,
                                           const float3 &origin,
                                           const float3 &direction,
                                           const float max_distance)
{
  pbvh::Tree *tree = bke::object::pbvh_get(object);
  if (!tree || tree->type() == pbvh::Type::BMesh || tree->nodes_num() == 0) {
    return std::nullopt;
  }
  Mesh &mesh = *id_cast<Mesh *>(object.data);
  const SculptSession &ss = *object.runtime->sculpt_session;
  const SubdivCCG *ccg = ss.subdiv_ccg;
  Span<float3> positions;
  if (tree->type() == pbvh::Type::Grids) {
    /* Updating CCG normals also stitches duplicated grid-boundary positions.
     * Target the same canonical live surface whether or not a caller took a
     * mesh snapshot between strokes. Otherwise a near-seam Pose seed can
     * change between a grouped program and separate, observed passes. The
     * PBVH tracks dirty nodes, so subsequent queries do not repeat the work. */
    pbvh::update_normals(depsgraph(), object, *tree);
    tree->update_bounds(depsgraph(), object);
    positions = ccg->positions.as_span();
  }
  else {
    /* What #pbvh::Tree::update_bounds does for a mesh tree, without asking for the dependency
     * graph when the positions do not depend on it. */
    const Span<float3> mesh_positions = live_mesh_positions(depsgraph, object);
    tree->update_bounds_mesh(mesh_positions);
    positions = ccg ? ccg->positions.as_span() : mesh_positions;
  }
  const OffsetIndices<int> faces = mesh.faces();
  const Span<int> corners = mesh.corner_verts();
  const Span<int3> triangles = ccg ? Span<int3>() : mesh.corner_tris();
  const VArraySpan<bool> hidden = *mesh.attributes().lookup<bool>(".hide_poly", AttrDomain::Face);
  SurfaceSample sample;
  sample.distance = max_distance;
  bool found = false;
  if (math::length_squared(direction) > 1e-16f) {
    const float3 ray = math::normalize(direction);
    const float3 inv_dir(ray.x != 0.0f ? 1.0f / ray.x : 0.0f,
                         ray.y != 0.0f ? 1.0f / ray.y : 0.0f,
                         ray.z != 0.0f ? 1.0f / ray.z : 0.0f);
    IsectRayPrecalc precalc;
    isect_ray_tri_watertight_v3_precalc(&precalc, ray);
    const Span<pbvh::MeshNode> mesh_nodes =
        (!ccg && tree->type() == pbvh::Type::Mesh) ? tree->nodes<pbvh::MeshNode>() :
                                                     Span<pbvh::MeshNode>();
    std::shared_ptr<TreeMiniBVHCache> mini_cache =
        !mesh_nodes.is_empty() ?
            acquire_tree_cache(object, mesh, *tree, mesh_nodes, positions, triangles, hidden) :
            nullptr;
    std::unique_lock<std::mutex> cache_lock;
    if (mini_cache) {
      cache_lock = std::unique_lock<std::mutex>(mini_cache->mutex);
    }
    pbvh::raycast(
        *tree,
        [&](pbvh::Node &node, float *distance) {
          /* #pbvh::raycast visits leaves nearest-first and stops at the first one whose bounds
           * start at or beyond `*distance`. Publishing the caller's limit (narrowed by any hit so
           * far) before the leaf is searched keeps the `max_distance` cutoff for later leaves;
           * this leaf can only report hits nearer than `sample.distance` anyway. */
          *distance = std::min(*distance, sample.distance);
          if (node.flag_ & pbvh::Node::FullyHidden) {
            return;
          }
          bool hit = false;
          if (ccg) {
            SubdivCCGCoord vertex;
            hit = pbvh::node_raycast_grids(*ccg,
                                           static_cast<pbvh::GridsNode &>(node),
                                           {},
                                           origin,
                                           ray,
                                           &precalc,
                                           &sample.distance,
                                           vertex,
                                           sample.grid,
                                           sample.normal);
            if (hit) {
              sample.vertex = vertex.to_index(BKE_subdiv_ccg_key_top_level(*ccg));
              sample.face = ccg->grid_to_face_map[sample.grid];
            }
          }
          else {
            const auto &mesh_node = static_cast<pbvh::MeshNode &>(node);
            bool used_mini = false;
            if (mini_cache) {
              const ptrdiff_t leaf_idx = &mesh_node - mesh_nodes.data();
              if (leaf_idx >= 0 && leaf_idx < mini_cache->leaves.size()) {
                LeafMiniBVH &leaf = mini_cache->leaves[leaf_idx];
                const Bounds<float3> &cur_bounds = mesh_node.bounds();
                if (!leaf.built || leaf.bounds.min != cur_bounds.min ||
                    leaf.bounds.max != cur_bounds.max ||
                    leaf.node_flag != uint32_t(mesh_node.flag_) ||
                    leaf.faces_ptr != mesh_node.faces().data() ||
                    leaf.faces_num != mesh_node.faces().size())
                {
                  build_leaf_mini_bvh(
                      leaf, mesh_node, positions, faces, corners, triangles, hidden);
                }
                if (!leaf.use_linear) {
                  hit = raycast_leaf_mini_bvh(
                      leaf, positions, origin, ray, inv_dir, &precalc, sample);
                  used_mini = true;
                }
              }
            }
            if (!used_mini) {
              hit = pbvh::node_raycast_mesh(mesh_node,
                                            {},
                                            positions,
                                            faces,
                                            corners,
                                            triangles,
                                            hidden,
                                            origin,
                                            ray,
                                            &precalc,
                                            &sample.distance,
                                            sample.vertex,
                                            sample.face,
                                            sample.normal);
            }
          }
          if (hit) {
            found = true;
            *distance = sample.distance;
          }
        },
        origin,
        ray,
        false);
    sample.position = origin + ray * sample.distance;
  }
  else {
    float best_sq = max_distance * max_distance;
    auto test_triangle = [&](const int a, const int b, const int c, const int face, const int grid) {
      float3 nearest;
      closest_on_tri_to_point_v3(nearest, origin, positions[a], positions[b], positions[c]);
      const float distance_sq = math::distance_squared(nearest, origin);
      if (distance_sq > best_sq) {
        return;
      }
      best_sq = distance_sq;
      found = true;
      sample.position = nearest;
      normal_tri_v3(sample.normal, positions[a], positions[b], positions[c]);
      sample.face = face;
      sample.grid = grid;
      sample.vertex = a;
      for (const int candidate : {b, c}) {
        if (math::distance_squared(nearest, positions[candidate]) <
            math::distance_squared(nearest, positions[sample.vertex])) {
          sample.vertex = candidate;
        }
      }
    };
    auto bounds_distance = [&](const pbvh::Node &node) {
      const Bounds<float3> &bounds = node.bounds();
      return math::distance_squared(origin, math::clamp(origin, bounds.min, bounds.max));
    };
    auto visit = [&](auto nodes) {
      Vector<int, 64> stack;
      stack.append(0);
      while (!stack.is_empty()) {
        const auto &node = nodes[stack.pop_last()];
        /* Visibility flags describe leaf primitives only. Empty internal
         * GridsNode ranges can carry FullyHidden even with visible children. */
        if (BKE_pbvh_node_fully_hidden_get(node) || bounds_distance(node) > best_sq) {
          continue;
        }
        if (!(node.flag_ & pbvh::Node::Leaf)) {
          const int a = node.children_offset_, b = a + 1;
          const bool a_first = bounds_distance(nodes[a]) < bounds_distance(nodes[b]);
          stack.append(a_first ? b : a);
          stack.append(a_first ? a : b);
          continue;
        }
        if constexpr (std::is_same_v<std::decay_t<decltype(node)>, pbvh::MeshNode>) {
          for (const int face : node.faces()) {
            if (!hidden.is_empty() && hidden[face]) {
              continue;
            }
            for (const int index : mesh::face_triangles_range(faces, face)) {
              const int3 tri = triangles[index];
              test_triangle(corners[tri[0]], corners[tri[1]], corners[tri[2]], face, -1);
            }
          }
        }
        else {
          for (const int grid : node.grids()) {
            const int face = ccg->grid_to_face_map[grid];
            if (!hidden.is_empty() && hidden[face]) {
              continue;
            }
            for (const int y : IndexRange(ccg->grid_size - 1)) {
              for (const int x : IndexRange(ccg->grid_size - 1)) {
                if (!ccg->grid_hidden.is_empty() &&
                    BKE_paint_is_grid_face_hidden(ccg->grid_hidden[grid], ccg->grid_size, x, y))
                {
                  continue;
                }
                const int a = grid * ccg->grid_area + y * ccg->grid_size + x;
                const int b = a + ccg->grid_size, c = b + 1, d = a + 1;
                /* Match the native grid ray-cast diagonal and winding. */
                test_triangle(b, c, d, face, grid);
                test_triangle(b, d, a, face, grid);
              }
            }
          }
        }
      }
    };
    if (ccg) {
      visit(tree->nodes<pbvh::GridsNode>());
    }
    else {
      visit(tree->nodes<pbvh::MeshNode>());
    }
    sample.distance = std::sqrt(best_sq);
  }
  return found ? std::make_optional(sample) : std::nullopt;
}
}  // namespace blender::bke::angelo
