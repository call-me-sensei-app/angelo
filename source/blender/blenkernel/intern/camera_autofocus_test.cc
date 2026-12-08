/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <cmath>
#include <cstring>

#include "BLI_math_matrix.hh"
#include "BLI_math_rotation.hh"
#include "BLI_math_vector.hh"

#include "BKE_attribute.hh"
#include "BKE_bvhutils.hh"
#include "BKE_camera.h"
#include "BKE_camera_autofocus.hh"
#include "BKE_gtest_base.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_mesh.h"
#include "BKE_mesh.hh"
#include "BKE_mesh_types.hh"
#include "BKE_object.hh"
#include "BKE_object_types.hh"

#include "DNA_camera_types.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"

namespace blender::bke::camera_autofocus::tests {

/* ---------------------------------------------------------------------------------------- */
/* Rack. */

TEST(camera_autofocus_rack, zero_rack_time_follows_at_once)
{
  EXPECT_FLOAT_EQ(rack_follow(2.0f, 8.0f, 0.04f, 0.0f), 8.0f);
}

TEST(camera_autofocus_rack, covers_95_percent_in_dioptres_over_the_rack_time)
{
  const float result = rack_follow(1.0f, 4.0f, 1.5f, 1.5f);
  const float covered = (1.0f / 1.0f - 1.0f / result) / (1.0f / 1.0f - 1.0f / 4.0f);
  EXPECT_NEAR(covered, 1.0f - std::exp(-3.0f), 1e-5f);
}

TEST(camera_autofocus_rack, any_split_of_the_same_time_agrees)
{
  const float once = rack_follow(1.0f, 10.0f, 0.5f, 2.0f);
  float stepped = 1.0f;
  for (int i = 0; i < 12; i++) {
    stepped = rack_follow(stepped, 10.0f, 0.5f / 12.0f, 2.0f);
  }
  EXPECT_NEAR(once, stepped, 1e-4f);
}

TEST(camera_autofocus_rack, stays_between_previous_and_target)
{
  for (const float seconds : {0.01f, 0.1f, 1.0f, 10.0f}) {
    const float near_to_far = rack_follow(0.5f, 30.0f, seconds, 1.0f);
    EXPECT_GE(near_to_far, 0.5f);
    EXPECT_LE(near_to_far, 30.0f);
    const float far_to_near = rack_follow(30.0f, 0.5f, seconds, 1.0f);
    EXPECT_GE(far_to_near, 0.5f);
    EXPECT_LE(far_to_near, 30.0f);
  }
}

/* ---------------------------------------------------------------------------------------- */
/* Frame rays and hits. */

class CameraAutofocusTest : public BlenderGTestBase {
 public:
  Main *bmain = nullptr;
  Object *camera_object = nullptr;
  Camera *camera = nullptr;

  void SetUp() override
  {
    bmain = BKE_main_new();
    camera_object = BKE_object_add_only_object(bmain, OB_CAMERA, "Camera");
    camera = BKE_camera_add(bmain, "Camera");
    camera_object->data = &camera->id;
    camera->lens = 50.0f;
    camera->sensor_x = 36.0f;
    camera->sensor_fit = CAMERA_SENSOR_FIT_AUTO;
    camera->clip_start = 0.1f;
    camera->clip_end = 1000.0f;
    camera_object->runtime->object_to_world = float4x4::identity();
  }

  void TearDown() override
  {
    BKE_main_free(bmain);
  }

  static Mesh *square(const float half_size)
  {
    Mesh *mesh = BKE_mesh_new_nomain(4, 0, 1, 4);
    MutableSpan<float3> positions = mesh->vert_positions_for_write();
    positions[0] = float3(-half_size, -half_size, 0.0f);
    positions[1] = float3(half_size, -half_size, 0.0f);
    positions[2] = float3(half_size, half_size, 0.0f);
    positions[3] = float3(-half_size, half_size, 0.0f);
    mesh->face_offsets_for_write().copy_from({0, 4});
    mesh->corner_verts_for_write().copy_from({0, 1, 2, 3});
    mesh->tag_positions_changed();
    mesh->tag_topology_changed();
    return mesh;
  }
};

TEST_F(CameraAutofocusTest, centre_ray_is_the_view_axis_from_the_clip_start)
{
  const Ray ray = frame_point_ray(*camera_object, float2(0.0f), 1920, 1080, 1.0f, 1.0f);
  EXPECT_NEAR(ray.direction.x, 0.0f, 1e-6f);
  EXPECT_NEAR(ray.direction.y, 0.0f, 1e-6f);
  EXPECT_NEAR(ray.direction.z, -1.0f, 1e-6f);
  EXPECT_NEAR(ray.origin.z, -0.1f, 1e-6f);
}

TEST_F(CameraAutofocusTest, corner_ray_follows_the_sensor_and_frame_aspect)
{
  /* Horizontal fit: at depth d the frame spans +-(18 / 50) d across and 1080 / 1920 of that up. */
  const Ray ray = frame_point_ray(*camera_object, float2(0.5f, 0.5f), 1920, 1080, 1.0f, 1.0f);
  const float3 expected = math::normalize(float3(0.36f, 0.36f * 1080.0f / 1920.0f, -1.0f));
  EXPECT_NEAR(ray.direction.x, expected.x, 1e-5f);
  EXPECT_NEAR(ray.direction.y, expected.y, 1e-5f);
  EXPECT_NEAR(ray.direction.z, expected.z, 1e-5f);

  /* A portrait frame fits the sensor vertically. */
  const Ray tall = frame_point_ray(*camera_object, float2(0.5f, 0.5f), 1080, 1920, 1.0f, 1.0f);
  const float3 tall_expected = math::normalize(float3(0.36f * 1080.0f / 1920.0f, 0.36f, -1.0f));
  EXPECT_NEAR(tall.direction.x, tall_expected.x, 1e-5f);
  EXPECT_NEAR(tall.direction.y, tall_expected.y, 1e-5f);
}

TEST_F(CameraAutofocusTest, a_moved_scaled_camera_casts_from_its_own_location)
{
  /* Placed away from the origin, turned to look along +Y and scaled: the ray starts at the camera
   * (plus the clip start along the view) and looks along +Y, whatever the scale. */
  camera_object->runtime->object_to_world = math::from_loc_rot_scale<float4x4>(
      float3(0.3f, -6.37f, 1.1f), math::EulerXYZ(float(M_PI_2), 0.0f, 0.0f), float3(2.5f));
  const Ray ray = frame_point_ray(*camera_object, float2(0.0f), 1920, 1080, 1.0f, 1.0f);
  EXPECT_NEAR(ray.origin.x, 0.3f, 1e-5f);
  EXPECT_NEAR(ray.origin.y, -6.37f + 0.1f, 1e-5f);
  EXPECT_NEAR(ray.origin.z, 1.1f, 1e-5f);
  EXPECT_NEAR(ray.direction.y, 1.0f, 1e-5f);
  camera->type = CAM_ORTHO;
  camera->ortho_scale = 4.0f;
  const Ray ortho = frame_point_ray(*camera_object, float2(0.5f, 0.0f), 1000, 1000, 1.0f, 1.0f);
  EXPECT_NEAR(ortho.origin.x, 0.3f + 2.0f, 1e-5f);
  EXPECT_NEAR(ortho.origin.z, 1.1f, 1e-5f);
}

TEST_F(CameraAutofocusTest, lens_shift_moves_the_frame)
{
  camera->shiftx = 0.1f;
  const Ray ray = frame_point_ray(*camera_object, float2(0.0f), 1920, 1080, 1.0f, 1.0f);
  /* Shift is in shares of the larger frame side: 0.1 * 36 mm over 50 mm per unit of depth. */
  EXPECT_NEAR(ray.direction.x / -ray.direction.z, 0.1f * 36.0f / 50.0f, 1e-5f);
}

TEST_F(CameraAutofocusTest, orthographic_rays_are_parallel_and_offset)
{
  camera->type = CAM_ORTHO;
  camera->ortho_scale = 10.0f;
  const Ray ray = frame_point_ray(*camera_object, float2(0.5f, 0.0f), 1000, 1000, 1.0f, 1.0f);
  EXPECT_NEAR(ray.origin.x, 5.0f, 1e-5f);
  EXPECT_NEAR(ray.direction.z, -1.0f, 1e-6f);
}

TEST_F(CameraAutofocusTest, rotated_camera_looks_along_its_own_axis)
{
  /* Rotated 90 degrees about X: the camera's -Z looks along world +Y. */
  camera_object->runtime->object_to_world = math::from_location<float4x4>(float3(1, 2, 3)) *
                                           math::from_rotation<float4x4>(
                                               math::EulerXYZ(float(M_PI_2), 0.0f, 0.0f));
  const Ray ray = frame_point_ray(*camera_object, float2(0.0f), 1920, 1080, 1.0f, 1.0f);
  EXPECT_NEAR(ray.direction.y, 1.0f, 1e-5f);
  const float depth = view_depth(camera_object->object_to_world(), float3(1, 12, 3));
  EXPECT_NEAR(depth, 10.0f, 1e-4f);
}

TEST_F(CameraAutofocusTest, ray_hits_a_placed_mesh_by_brute_force_and_by_bvh)
{
  Mesh *mesh = square(1.0f);
  /* The square scaled by 2 and placed 7 units in front of the camera. */
  const float4x4 placement = math::from_loc_scale<float4x4>(float3(0.0f, 0.0f, -7.0f),
                                                             float3(2.0f));
  const Ray ray{float3(0.0f), float3(0.0f, 0.0f, -1.0f)};

  const std::optional<float3> brute = ray_cast_mesh(*mesh, placement, ray, 100.0f);
  ASSERT_TRUE(brute.has_value());
  EXPECT_NEAR(brute->z, -7.0f, 1e-5f);

  EXPECT_FALSE(mesh->runtime->bvh_cache_corner_tris.is_cached());   /* Brute force built none. */
  /* Asked to build it (a static mesh), the tree is cached and gives the same hit. */
  const std::optional<float3> built = ray_cast_mesh(*mesh, placement, ray, 100.0f, true);
  ASSERT_TRUE(built.has_value());
  EXPECT_NEAR(built->z, -7.0f, 1e-5f);
  ASSERT_TRUE(mesh->runtime->bvh_cache_corner_tris.is_cached());
  const std::optional<float3> tree = ray_cast_mesh(*mesh, placement, ray, 100.0f);
  ASSERT_TRUE(tree.has_value());
  EXPECT_NEAR(tree->z, -7.0f, 1e-5f);

  /* Off the scaled square (half size 2), and beyond the allowed distance. */
  const Ray aside{float3(2.5f, 0.0f, 0.0f), float3(0.0f, 0.0f, -1.0f)};
  EXPECT_FALSE(ray_cast_mesh(*mesh, placement, aside, 100.0f).has_value());
  const Ray inside_scale{float3(1.5f, 0.0f, 0.0f), float3(0.0f, 0.0f, -1.0f)};
  EXPECT_TRUE(ray_cast_mesh(*mesh, placement, inside_scale, 100.0f).has_value());
  EXPECT_FALSE(ray_cast_mesh(*mesh, placement, ray, 6.0f).has_value());
  /* Behind the ray's start. */
  const Ray away{float3(0.0f), float3(0.0f, 0.0f, 1.0f)};
  EXPECT_FALSE(ray_cast_mesh(*mesh, placement, away, 100.0f).has_value());

  BKE_id_free(nullptr, &mesh->id);
}

TEST_F(CameraAutofocusTest, dof_distance_reads_autofocus_only_while_asked)
{
  camera->dof.focus_distance = 3.0f;
  CameraAutofocusRuntime &state = camera_object->runtime->camera_autofocus;
  state.has_distance = true;
  state.distance = 6.5f;
  /* Autofocus off: the camera's own distance, whatever a stale result says. */
  EXPECT_FLOAT_EQ(BKE_camera_object_dof_distance(camera_object), 3.0f);
  camera->dof.flag |= CAM_DOF_AUTOFOCUS;
  EXPECT_FLOAT_EQ(BKE_camera_object_dof_distance(camera_object), 6.5f);
  EXPECT_FLOAT_EQ(BKE_camera_object_dof_target_distance(camera_object), 3.0f);
  /* No result yet (an object never evaluated with autofocus): the camera's own distance. */
  state = {};
  EXPECT_FLOAT_EQ(BKE_camera_object_dof_distance(camera_object), 3.0f);
  /* A rack time alone is a bake setting: it never turns the pass on. */
  camera->dof.flag &= ~CAM_DOF_AUTOFOCUS;
  camera->dof.autofocus_rack_time = 1.0f;
  EXPECT_FALSE(is_active(*camera));
}

TEST_F(CameraAutofocusTest, new_cameras_and_older_files_start_without_autofocus)
{
  /* A file without the fields reads them as zeros: autofocus off, centre point, no rack. */
  Camera older;
  std::memset(&older.dof.autofocus_point, 0, sizeof(older.dof.autofocus_point));
  older.dof.autofocus_rack_time = 0.0f;
  older.dof.flag = eCamera_DOF_Flag(0);
  EXPECT_FALSE(is_active(older));
  older.dof.focus_object = camera_object;
  EXPECT_FALSE(is_active(older));
  EXPECT_EQ(camera->dof.flag & CAM_DOF_AUTOFOCUS, 0);
  EXPECT_FLOAT_EQ(camera->dof.autofocus_point[0], 0.0f);
  EXPECT_FLOAT_EQ(camera->dof.autofocus_point[1], 0.0f);
  EXPECT_FLOAT_EQ(camera->dof.autofocus_rack_time, 0.0f);
  EXPECT_FALSE(is_active(*camera));
}

TEST_F(CameraAutofocusTest, only_perspective_and_orthographic_map_a_frame_point)
{
  EXPECT_TRUE(maps_frame_point(*camera));
  camera->type = CAM_ORTHO;
  EXPECT_TRUE(maps_frame_point(*camera));
  for (const eCamera_Type type : {CAM_PANO, CAM_CUSTOM}) {
    camera->type = type;
    EXPECT_FALSE(maps_frame_point(*camera));
    /* Any point gives the view axis. */
    const Ray ray = frame_point_ray(*camera_object, float2(0.4f, -0.3f), 1920, 1080, 1.0f, 1.0f);
    EXPECT_NEAR(ray.direction.z, -1.0f, 1e-6f);
  }
}

TEST_F(CameraAutofocusTest, a_tiny_clip_start_far_from_the_origin_keeps_the_ray)
{
  camera->clip_start = 1e-4f;
  camera_object->runtime->object_to_world = math::from_location<float4x4>(float3(1.0e5f, -2.0e5f, 3.0e4f));
  const Ray ray = frame_point_ray(*camera_object, float2(0.5f, 0.5f), 1920, 1080, 1.0f, 1.0f);
  const float3 expected = math::normalize(float3(0.36f, 0.36f * 1080.0f / 1920.0f, -1.0f));
  EXPECT_NEAR(ray.direction.x, expected.x, 1e-5f);
  EXPECT_NEAR(ray.direction.y, expected.y, 1e-5f);
  EXPECT_NEAR(ray.direction.z, expected.z, 1e-5f);
}

TEST(camera_autofocus_box, rays_on_and_parallel_to_faces)
{
  const float3 lo(-1.0f), hi(1.0f);
  /* Parallel to x and lying exactly on the box's maximum x face: a hit, not a miss. */
  const std::optional<float2> on_face = ray_box(float3(1.0f, 0.0f, 5.0f), float3(0, 0, -1), lo, hi);
  ASSERT_TRUE(on_face.has_value());
  EXPECT_FLOAT_EQ(on_face->x, 4.0f);
  EXPECT_FLOAT_EQ(on_face->y, 6.0f);
  /* Parallel and just outside: a miss. */
  EXPECT_FALSE(ray_box(float3(1.001f, 0.0f, 5.0f), float3(0, 0, -1), lo, hi).has_value());
  /* Starting inside: the near parameter is behind, the far one ahead. */
  const std::optional<float2> inside = ray_box(float3(0.0f), float3(1, 0, 0), lo, hi);
  ASSERT_TRUE(inside.has_value());
  EXPECT_LT(inside->x, 0.0f);
  EXPECT_FLOAT_EQ(inside->y, 1.0f);
  /* Wholly behind. */
  EXPECT_FALSE(ray_box(float3(0, 0, 5), float3(0, 0, 1), lo, hi).has_value());
  /* A diagonal through a corner. */
  EXPECT_TRUE(ray_box(float3(-2, -2, 0), math::normalize(float3(1, 1, 0)), lo, hi).has_value());
}

/** A grid of `n` by `n` quads (two triangles each) on z = 0, spanning -1..1 in x and y. */
static Mesh *grid_mesh(const int n)
{
  const int verts = (n + 1) * (n + 1);
  Mesh *mesh = BKE_mesh_new_nomain(verts, 0, n * n, n * n * 4);
  MutableSpan<float3> positions = mesh->vert_positions_for_write();
  for (const int y : IndexRange(n + 1)) {
    for (const int x : IndexRange(n + 1)) {
      positions[y * (n + 1) + x] = float3(-1.0f + 2.0f * x / n, -1.0f + 2.0f * y / n, 0.0f);
    }
  }
  MutableSpan<int> offsets = mesh->face_offsets_for_write();
  MutableSpan<int> corner_verts = mesh->corner_verts_for_write();
  for (const int y : IndexRange(n)) {
    for (const int x : IndexRange(n)) {
      const int face = y * n + x;
      offsets[face] = face * 4;
      const int v = y * (n + 1) + x;
      corner_verts.slice(face * 4, 4).copy_from({v, v + 1, v + n + 2, v + n + 1});
    }
  }
  offsets.last() = n * n * 4;
  mesh->tag_positions_changed();
  mesh->tag_topology_changed();
  return mesh;
}

TEST_F(CameraAutofocusTest, rays_through_shared_edges_and_vertices_always_hit_by_both_paths)
{
  /* Every ray aims exactly at a grid line, a vertex, or a quad's diagonal (the edge its two
   * triangles share): a watertight test hits one of the triangles, never neither. */
  Mesh *mesh = grid_mesh(4);
  const float4x4 placement = math::from_location<float4x4>(float3(0.0f, 0.0f, -5.0f));
  int rays = 0;
  for (const float x : {-0.5f, 0.0f, 0.25f, 0.5f, 0.75f}) {
    for (const float y : {-0.5f, 0.0f, 0.25f, 0.5f, 0.75f}) {
      for (const float3 direction :
           {float3(0, 0, -1), math::normalize(float3(0.1f, 0.0f, -1.0f)), math::normalize(float3(-0.07f, 0.05f, -1.0f))})
      {
        /* Start so that the ray crosses z = -5 exactly at (x, y). */
        const float3 origin = float3(x, y, -5.0f) - direction * (5.0f / -direction.z);
        const Ray ray{origin, direction};
        mesh->tag_positions_changed();   /* No cached tree: the triangle path. */
        const std::optional<float3> brute = ray_cast_mesh(*mesh, placement, ray, 100.0f, false);
        const std::optional<float3> tree = ray_cast_mesh(*mesh, placement, ray, 100.0f, true);
        ASSERT_TRUE(brute.has_value()) << x << " " << y;
        ASSERT_TRUE(tree.has_value()) << x << " " << y;
        EXPECT_NEAR(brute->z, -5.0f, 1e-4f);
        EXPECT_NEAR(tree->z, -5.0f, 1e-4f);
        rays++;
      }
    }
  }
  EXPECT_EQ(rays, 75);
  BKE_id_free(nullptr, &mesh->id);
}

TEST_F(CameraAutofocusTest, an_axis_aligned_ray_along_an_edge_hits_without_a_tree_built_and_cached)
{
  /* A grid from 0 to 4 in x and y (four quads a side) placed at z = 0. Orthographic rays straight
   * down -Z run exactly along shared edges, inside (x = 1, 2) and on the bounds' faces (x = 0, 4,
   * y = 4): every one must hit, with no tree, a tree built by the cast, and the cached tree. */
  /* The grid itself spans 0 to 4 (identity placement), so the edges sit at x = 4 in the mesh's own
   * coordinates, where the tree's padding is a float step of 4, not of 1. */
  Mesh *mesh = grid_mesh(4);
  for (float3 &position : mesh->vert_positions_for_write()) {
    position = position * 2.0f + float3(2.0f, 2.0f, 0.0f);
  }
  mesh->tag_positions_changed();
  const float4x4 placement = float4x4::identity();
  for (const float2 at : {float2(4.0f, 0.0f), float2(4.0f, 4.0f), float2(0.0f, 2.0f), float2(1.0f, 3.0f),
                          float2(2.0f, 2.0f), float2(3.0f, 4.0f)})
  {
    const Ray ray{float3(at.x, at.y, 5.0f), float3(0.0f, 0.0f, -1.0f)};
    mesh->tag_positions_changed();   /* Drop any cached tree: the triangle path first. */
    const std::optional<float3> none = ray_cast_mesh(*mesh, placement, ray, 100.0f, false);
    const std::optional<float3> built = ray_cast_mesh(*mesh, placement, ray, 100.0f, true);
    const std::optional<float3> warm = ray_cast_mesh(*mesh, placement, ray, 100.0f, false);
    ASSERT_TRUE(mesh->runtime->bvh_cache_corner_tris.is_cached());
    ASSERT_TRUE(none.has_value()) << at.x << " " << at.y;
    ASSERT_TRUE(built.has_value()) << at.x << " " << at.y;
    ASSERT_TRUE(warm.has_value()) << at.x << " " << at.y;
    EXPECT_NEAR(warm->z, 0.0f, 1e-5f);
  }
  BKE_id_free(nullptr, &mesh->id);
}

TEST_F(CameraAutofocusTest, a_near_axis_parallel_ray_grazing_into_the_box_hits_by_both_paths)
{
  /* A ray just outside the grid's x = 1 boundary, leaning into it by less than FLT_EPSILON per unit
   * of travel: it crosses the plane 2e-7 inside the edge. A tree traversal that rounds the lean to
   * zero would cull it; the cast must still hit, cached tree or not. */
  Mesh *mesh = grid_mesh(2);
  const float4x4 identity = float4x4::identity();
  const float3 direction = math::normalize(float3(-1.0e-7f, 0.0f, -1.0f));
  const Ray ray{float3(1.0f + 3.0e-7f, 0.3f, 5.0f), direction};
  const std::optional<float3> brute = ray_cast_mesh(*mesh, identity, ray, 100.0f, false);
  mesh->bvh_corner_tris();   /* A tree is cached: the cast must still take the exact path for this ray. */
  ASSERT_TRUE(mesh->runtime->bvh_cache_corner_tris.is_cached());
  const std::optional<float3> tree = ray_cast_mesh(*mesh, identity, ray, 100.0f, false);
  ASSERT_TRUE(brute.has_value());
  ASSERT_TRUE(tree.has_value());
  EXPECT_NEAR(tree->z, 0.0f, 1e-5f);
  BKE_id_free(nullptr, &mesh->id);
}

TEST_F(CameraAutofocusTest, hidden_faces_are_left_out_only_when_asked)
{
  /* Two squares, near (z = -3) and far (z = -6); the near one hidden. */
  Mesh *mesh = BKE_mesh_new_nomain(8, 0, 2, 8);
  MutableSpan<float3> positions = mesh->vert_positions_for_write();
  for (const int i : IndexRange(2)) {
    const float z = i == 0 ? -3.0f : -6.0f;
    positions[i * 4 + 0] = float3(-1, -1, z);
    positions[i * 4 + 1] = float3(1, -1, z);
    positions[i * 4 + 2] = float3(1, 1, z);
    positions[i * 4 + 3] = float3(-1, 1, z);
  }
  mesh->face_offsets_for_write().copy_from({0, 4, 8});
  mesh->corner_verts_for_write().copy_from({0, 1, 2, 3, 4, 5, 6, 7});
  bke::SpanAttributeWriter<bool> hide = mesh->attributes_for_write().lookup_or_add_for_write_span<bool>(
      ".hide_poly", bke::AttrDomain::Face);
  hide.span[0] = true;
  hide.finish();
  mesh->tag_positions_changed();
  mesh->tag_topology_changed();
  const Ray ray{float3(0.0f), float3(0, 0, -1)};
  const float4x4 identity = float4x4::identity();
  EXPECT_NEAR(ray_cast_mesh(*mesh, identity, ray, 100.0f, false, Faces::All)->z, -3.0f, 1e-5f);
  EXPECT_NEAR(ray_cast_mesh(*mesh, identity, ray, 100.0f, false, Faces::Visible)->z, -6.0f, 1e-5f);
  /* The trees agree with the triangle tests. */
  EXPECT_NEAR(ray_cast_mesh(*mesh, identity, ray, 100.0f, true, Faces::All)->z, -3.0f, 1e-5f);
  EXPECT_NEAR(ray_cast_mesh(*mesh, identity, ray, 100.0f, true, Faces::Visible)->z, -6.0f, 1e-5f);
  /* The allowed distance cuts the far square off. */
  EXPECT_FALSE(ray_cast_mesh(*mesh, identity, ray, 5.0f, false, Faces::Visible).has_value());
  BKE_id_free(nullptr, &mesh->id);
}

}  // namespace blender::bke::camera_autofocus::tests
