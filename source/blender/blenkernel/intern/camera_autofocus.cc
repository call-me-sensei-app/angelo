/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Angelo camera autofocus; the contract is in BKE_camera_autofocus.hh and
 * doc/angelo/camera_look.rst ("Autofocus").
 */

#include <cmath>
#include <limits>

#include "DNA_camera_types.h"
#include "DNA_layer_types.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "BLI_bounds_types.hh"
#include "BLI_kdopbvh.hh"
#include "BLI_math_geom.hh"
#include "BLI_math_matrix.hh"
#include "BLI_math_vector.hh"
#include "BLI_task.hh"
#include "BLI_virtual_array.hh"

#include "BKE_attribute.hh"
#include "BKE_bvhutils.hh"
#include "BKE_camera.h"
#include "BKE_camera_autofocus.hh"
#include "BKE_mesh.hh"
#include "BKE_mesh_types.hh"
#include "BKE_mesh_wrapper.hh"
#include "BKE_object.hh"
#include "BKE_object_types.hh"
#include "BKE_scene.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

namespace blender::bke::camera_autofocus {

/** Shortest focus distance, as #BKE_camera_object_dof_distance clamps it. */
static constexpr float min_distance = 1e-5f;

bool is_active(const Camera &camera)
{
  return (camera.dof.flag & CAM_DOF_AUTOFOCUS) != 0;
}

bool maps_frame_point(const Camera &camera)
{
  return ELEM(camera.type, CAM_PERSP, CAM_ORTHO);
}

/** The camera's placement without scale, as engines use it for the view: its three axes made unit
 * length, its location kept (math::normalize on a 4x4 would normalize the location column too). */
static float4x4 camera_frame_matrix(const Object &camera_object)
{
  float4x4 placement = camera_object.object_to_world();
  placement.x_axis() = math::normalize(placement.x_axis());
  placement.y_axis() = math::normalize(placement.y_axis());
  placement.z_axis() = math::normalize(placement.z_axis());
  return placement;
}

Ray frame_point_ray(const Object &camera_object,
                    const float2 point,
                    const int winx,
                    const int winy,
                    const float aspx,
                    const float aspy)
{
  const Camera &camera = *id_cast<const Camera *>(camera_object.data);
  const float4x4 camera_to_world = camera_frame_matrix(camera_object);
  const float3 location = camera_to_world.location();
  const float3 forward = -math::normalize(camera_to_world.z_axis());
  const float clip_start = math::max(camera.clip_start, 0.0f);

  if (!maps_frame_point(camera)) {
    /* Panoramic and custom projections are the render engine's: the view axis. */
    return {location + forward * clip_start, forward};
  }

  CameraParams params;
  BKE_camera_params_init(&params);
  BKE_camera_params_from_object(&params, &camera_object);
  BKE_camera_params_compute_viewplane(&params,
                                      math::max(winx, 1),
                                      math::max(winy, 1),
                                      math::max(aspx, 1e-6f),
                                      math::max(aspy, 1e-6f));

  const rctf &plane = params.viewplane;
  const float2 share = math::clamp(point, float2(-0.5f), float2(0.5f)) + float2(0.5f);
  const float x = plane.xmin + (plane.xmax - plane.xmin) * share.x;
  const float y = plane.ymin + (plane.ymax - plane.ymin) * share.y;
  const float3x3 rotation = float3x3(camera_to_world);

  if (params.is_ortho) {
    return {location + rotation * float3(x, y, -clip_start), forward};
  }
  /* The perspective view plane lies at the near clip distance. The direction comes from the
   * camera-space point alone (no translation), so a tiny clip start at a large coordinate keeps
   * its precision; the ray starts where it crosses the near plane. */
  const float3 local = math::normalize(float3(x, y, -params.clip_start));
  const float3 direction = math::normalize(rotation * local);
  const float to_near = params.clip_start / math::max(-local.z, 1e-12f);
  return {location + direction * to_near, direction};
}

float view_depth(const float4x4 &camera_to_world, const float3 &point)
{
  const float3 forward = -math::normalize(camera_to_world.z_axis());
  return math::dot(point - camera_to_world.location(), forward);
}

std::optional<float2> ray_box(const float3 &origin,
                              const float3 &direction,
                              const float3 &box_min,
                              const float3 &box_max)
{
  float near = -std::numeric_limits<float>::infinity();
  float far = std::numeric_limits<float>::infinity();
  for (int axis = 0; axis < 3; axis++) {
    if (direction[axis] == 0.0f) {
      /* Parallel to this slab: inside it (faces included) or a miss. */
      if (origin[axis] < box_min[axis] || origin[axis] > box_max[axis]) {
        return std::nullopt;
      }
      continue;
    }
    const float inverse = 1.0f / direction[axis];
    float t0 = (box_min[axis] - origin[axis]) * inverse;
    float t1 = (box_max[axis] - origin[axis]) * inverse;
    if (t0 > t1) {
      std::swap(t0, t1);
    }
    near = math::max(near, t0);
    far = math::min(far, t1);
    if (near > far) {
      return std::nullopt;
    }
  }
  if (far < 0.0f) {
    return std::nullopt;
  }
  return float2(near, far);
}

/** The tree's ray callback: an exact, watertight ray-triangle test whatever the cast's radius (Blender's
 * stock mesh callback is watertight at radius 0 but casts a sphere at a positive radius, which the padded
 * traversal below uses), so a ray through an edge two triangles share hits one of them, as the triangle
 * path does. */
struct WatertightCast {
  IsectRayPrecalc precalc;
  Span<float3> positions;
  Span<int> corner_verts;
  Span<int3> tris;
};

static void watertight_ray_callback(void *userdata,
                                    const int index,
                                    const BVHTreeRay *ray,
                                    BVHTreeRayHit *hit)
{
  const WatertightCast &cast = *static_cast<const WatertightCast *>(userdata);
  const int3 &tri = cast.tris[index];
  float lambda;
  if (isect_ray_tri_watertight_v3(ray->origin,
                                  &cast.precalc,
                                  cast.positions[cast.corner_verts[tri[0]]],
                                  cast.positions[cast.corner_verts[tri[1]]],
                                  cast.positions[cast.corner_verts[tri[2]]],
                                  &lambda,
                                  nullptr) &&
      lambda >= 0.0f && lambda < hit->dist)
  {
    hit->index = index;
    hit->dist = lambda;
  }
}

/** Whether the tree's traversal would take a direction component as exactly parallel although it
 * is not (it treats one under FLT_EPSILON as zero, culling boxes such a ray grazes into). */
static bool tree_rounds_direction(const float3 &direction)
{
  for (int axis = 0; axis < 3; axis++) {
    const float component = std::abs(direction[axis]);
    if (component > 0.0f && component < 2.0f * FLT_EPSILON) {
      return true;
    }
  }
  return false;
}

std::optional<float3> ray_cast_mesh(const Mesh &mesh,
                                    const float4x4 &object_to_world,
                                    const Ray &ray,
                                    const float max_distance,
                                    const bool build_tree,
                                    const Faces faces)
{
  if (mesh.faces_num == 0) {
    return std::nullopt;
  }
  const float4x4 world_to_object = math::invert(object_to_world);
  const float3 origin = math::transform_point(world_to_object, ray.origin);
  const float3 direction_scaled = math::transform_direction(world_to_object, ray.direction);
  const float direction_length = math::length(direction_scaled);
  if (!(direction_length > 0.0f) || !std::isfinite(direction_length)) {
    return std::nullopt;
  }
  const float3 direction = direction_scaled / direction_length;
  /* The farthest allowed hit, in this mesh's space along its unit direction. */
  const float limit = max_distance * direction_length;

  /* The bounds reject most objects before any triangle is read. */
  const std::optional<Bounds<float3>> bounds = mesh.bounds_min_max();
  if (!bounds) {
    return std::nullopt;
  }
  const std::optional<float2> box = ray_box(origin, direction, bounds->min, bounds->max);
  if (!box || box->x > limit) {
    return std::nullopt;
  }

  float nearest = std::numeric_limits<float>::infinity();
  const bool visible_only = faces == Faces::Visible;
  const bool cached = visible_only ? mesh.runtime->bvh_cache_corner_tris_no_hidden.is_cached() :
                                     mesh.runtime->bvh_cache_corner_tris.is_cached();
  if ((build_tree || cached) && !tree_rounds_direction(direction)) {
    BVHTreeFromMesh tree = visible_only ? mesh.bvh_corner_tris_no_hidden() : mesh.bvh_corner_tris();
    if (tree.tree != nullptr) {
      WatertightCast cast{{}, mesh.vert_positions(), mesh.corner_verts(), mesh.corner_tris()};
      isect_ray_tri_watertight_v3_precalc(&cast.precalc, direction);
      BVHTreeRayHit hit;
      hit.index = -1;
      hit.dist = std::isfinite(limit) ? limit : std::numeric_limits<float>::max();
      /* A conservative box test: Blender's fast traversal (radius 0) rejects a box whose face the ray
       * runs along exactly (a zero direction component times FLT_MAX), so an axis-aligned ray on a
       * shared edge at the bounds would miss here and hit by the triangle path. A radius a few float
       * steps of the coordinates wide takes the padded, inclusive slab test instead; the watertight
       * callback still decides every hit exactly. */
      const float scale = math::reduce_max(math::max(math::abs(bounds->min), math::abs(bounds->max))) +
                          math::reduce_max(math::abs(origin));
      const float pad = 8.0f * FLT_EPSILON * scale + FLT_MIN;
      BLI_bvhtree_ray_cast(tree.tree, origin, direction, pad, &hit, watertight_ray_callback, &cast);
      if (hit.index != -1) {
        nearest = hit.dist;
      }
    }
  }
  else {
    const Span<float3> positions = mesh.vert_positions();
    const Span<int> corner_verts = mesh.corner_verts();
    const Span<int3> tris = mesh.corner_tris();
    VArray<bool> hidden;
    if (visible_only) {
      hidden = *mesh.attributes().lookup<bool>(".hide_poly", AttrDomain::Face);
    }
    const VArraySpan<bool> hide_poly(hidden);
    const Span<int> tri_faces = hide_poly.is_empty() ? Span<int>() : mesh.corner_tri_faces();
    IsectRayPrecalc precalc;
    isect_ray_tri_watertight_v3_precalc(&precalc, direction);
    const float start = std::isfinite(limit) ? limit : std::numeric_limits<float>::infinity();
    nearest = threading::parallel_reduce(
        tris.index_range(),
        8192,
        start,
        [&](const IndexRange range, float best) {
          for (const int i : range) {
            if (!tri_faces.is_empty() && hide_poly[tri_faces[i]]) {
              continue;
            }
            const int3 &tri = tris[i];
            float lambda;
            if (isect_ray_tri_watertight_v3(origin,
                                            &precalc,
                                            positions[corner_verts[tri[0]]],
                                            positions[corner_verts[tri[1]]],
                                            positions[corner_verts[tri[2]]],
                                            &lambda,
                                            nullptr) &&
                lambda >= 0.0f && lambda < best)
            {
              best = lambda;
            }
          }
          return best;
        },
        [](const float a, const float b) { return math::min(a, b); });
    if (!(nearest < start)) {
      nearest = std::numeric_limits<float>::infinity();
    }
  }
  if (!std::isfinite(nearest)) {
    return std::nullopt;
  }
  const float3 hit = math::transform_point(object_to_world, origin + direction * nearest);
  if (math::dot(hit - ray.origin, ray.direction) > max_distance) {
    return std::nullopt;
  }
  return hit;
}

float rack_follow(const float previous, const float target, const float seconds, const float rack_time)
{
  if (!(rack_time > 0.0f)) {
    return target;
  }
  if (!(seconds > 0.0f)) {
    return previous;
  }
  /* exp(-3) leaves 5% of the change after the rack time. */
  const float remaining = std::exp(-3.0f * seconds / rack_time);
  const float dioptre_target = 1.0f / math::max(target, min_distance);
  const float dioptre_previous = 1.0f / math::max(previous, min_distance);
  const float dioptre = dioptre_target + (dioptre_previous - dioptre_target) * remaining;
  return 1.0f / dioptre;
}

/** The scene's render engine, for the visibility rules that differ between engines. */
enum class Engine { Cycles, Eevee, Workbench };

/**
 * Whether the camera sees the object's own surface, by the scene's render engine's rules: its own
 * surface rendering at all (an instancer or particle emitter with Show Instancer off is not a
 * surface); its own camera visibility, which Cycles and EEVEE honour and Workbench does not; and,
 * with Cycles, its instancer's camera visibility and a collection set to Indirect Only, which
 * Cycles' camera rays honour and EEVEE does not (EEVEE reads the instance's own flag and draws
 * Indirect Only collections).
 */
static bool object_can_be_hit(const Object &object,
                              const Object *instancer,
                              const Object &camera_object_orig,
                              const eEvaluationMode mode,
                              const Engine engine)
{
  if (DEG_get_original(&object) == &camera_object_orig) {
    return false;
  }
  if (engine != Engine::Workbench && (object.visibility_flag & OB_HIDE_CAMERA)) {
    return false;
  }
  if (engine == Engine::Cycles) {
    if (instancer != nullptr && (instancer->visibility_flag & OB_HIDE_CAMERA)) {
      return false;
    }
    const Object &base_owner = instancer ? *instancer : object;
    const bool holdout = (base_owner.base_flag & BASE_HOLDOUT) ||
                         (base_owner.visibility_flag & OB_HOLDOUT);
    if (!holdout && (base_owner.base_flag & BASE_INDIRECT_ONLY)) {
      return false;
    }
  }
  return (BKE_object_visibility(&object, mode) & OB_VISIBLE_SELF) != 0;
}

/** The nearest visible surface on the ray, as a world-space point. */
static std::optional<float3> nearest_surface(Depsgraph &depsgraph,
                                             const Object &camera_object_eval,
                                             const Ray &ray,
                                             const float max_distance)
{
  const Object *camera_object_orig = DEG_get_original(&camera_object_eval);
  const uint64_t update_count = DEG_get_update_count(&depsgraph);
  const eEvaluationMode mode = DEG_get_mode(&depsgraph);
  const char *engine_name = DEG_get_evaluated_scene(&depsgraph)->r.engine;
  const Engine engine = STREQ(engine_name, "CYCLES")            ? Engine::Cycles :
                        STREQ(engine_name, "BLENDER_WORKBENCH") ? Engine::Workbench :
                                                                 Engine::Eevee;
  std::optional<float3> nearest;
  float nearest_distance = max_distance;

  DEGObjectIterSettings settings = {nullptr};
  settings.depsgraph = &depsgraph;
  settings.flags = DEG_OBJECT_ITER_FOR_RENDER_ENGINE_FLAGS;
  DEG_OBJECT_ITER_BEGIN (&settings, object) {
    /* An instance's instancer (the iterator's dupli parent), whose visibility it inherits. */
    const Object *instancer = data_.dupli_object_current ? data_.dupli_parent : nullptr;
    if (!object_can_be_hit(*object, instancer, *camera_object_orig, mode, engine)) {
      continue;
    }
    Mesh *mesh = BKE_object_get_evaluated_mesh(object);
    if (mesh == nullptr) {
      continue;
    }
    if (mesh->runtime->wrapper_type == ME_WRAPPER_TYPE_BMESH) {
      BKE_mesh_wrapper_ensure_mdata(mesh);
    }
    /* A viewport in Edit or Sculpt Mode draws no hidden face; a render draws them all. */
    const Faces faces = (mode == DAG_EVAL_VIEWPORT && (object->mode & (OB_MODE_EDIT | OB_MODE_SCULPT))) ?
                            Faces::Visible :
                            Faces::All;
    /* A mesh whose geometry this evaluation did not change is likely static: its tree, built
     * once, serves every later frame. One evaluated in this pass may deform every frame. */
    const bool static_geometry = object->runtime->last_update_geometry != update_count;
    const std::optional<float3> hit = ray_cast_mesh(
        *mesh, object->object_to_world(), ray, nearest_distance, static_geometry, faces);
    if (hit) {
      nearest = hit;
      nearest_distance = math::dot(*hit - ray.origin, ray.direction);
    }
  }
  DEG_OBJECT_ITER_END;
  return nearest;
}

void evaluate(Depsgraph &depsgraph, const Span<Object *> camera_objects_eval)
{
  const Scene *scene = DEG_get_evaluated_scene(&depsgraph);
  int winx = 1, winy = 1;
  BKE_render_resolution(&scene->r, false, &winx, &winy);

  for (Object *camera_object : camera_objects_eval) {
    CameraAutofocusRuntime &result = camera_object->runtime->camera_autofocus;
    if (camera_object->type != OB_CAMERA || camera_object->data == nullptr ||
        !is_active(*id_cast<const Camera *>(camera_object->data)))
    {
      result = {};
      continue;
    }
    const Camera &camera = *id_cast<const Camera *>(camera_object->data);
    const Ray ray = frame_point_ray(
        *camera_object, float2(camera.dof.autofocus_point), winx, winy, scene->r.xasp, scene->r.yasp);
    /* Rays start at the clip start and end at the clip end, as rendered rays do. */
    const float4x4 camera_to_world = camera_frame_matrix(*camera_object);
    const float axis_share = math::max(
        math::dot(ray.direction, -math::normalize(camera_to_world.z_axis())), 1e-6f);
    const float clip_start = math::max(camera.clip_start, 0.0f);
    const float max_distance = math::max(camera.clip_end - clip_start, 0.0f) / axis_share;
    const std::optional<float3> hit = nearest_surface(depsgraph, *camera_object, ray, max_distance);
    result.has_distance = true;
    result.missed = !hit.has_value();
    result.distance = math::max(hit ? view_depth(camera_to_world, *hit) : camera.dof.focus_distance,
                                min_distance);
  }
}

}  // namespace blender::bke::camera_autofocus
