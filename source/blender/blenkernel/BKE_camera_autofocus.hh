/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Angelo camera autofocus (doc/angelo/camera_look.rst, "Autofocus").
 *
 * After each dependency graph evaluation that changed something, every camera object whose camera
 * asks for it (#CAM_DOF_AUTOFOCUS) gets a focus distance computed natively from that graph's
 * evaluated scene: the depth, along the camera's view axis, of the nearest rendered surface under
 * a point of the camera's frame. The result is a function of that evaluation alone, so scrubbing,
 * playback, a still and an animation render focus every frame identically. It lives on the
 * evaluated object's runtime (#bke::CameraAutofocusRuntime), where #BKE_camera_object_dof_distance
 * and Cycles read it, so every engine focuses at the same depth; readers resolve the camera
 * through their own graph. Nothing is keyed. A rack time eases the focus between subjects only in
 * the keys Bake Autofocus writes (#rack_follow), the deterministic place for it.
 */

#include <optional>
#include <string>

#include "BLI_function_ref.hh"
#include "BLI_math_matrix_types.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

namespace blender {

struct Camera;
struct FCurve;
struct bAction;
struct Depsgraph;
struct Main;
struct Mesh;
struct Object;
struct Scene;
struct ViewLayer;
struct ID;
struct AnimData;
namespace animrig {
class Action;
class Slot;
}  // namespace animrig

namespace bke::camera_autofocus {

/** Whether the camera's focus distance comes from the autofocus pass. */
bool is_active(const Camera &camera);

/** Whether the camera's projection maps a frame point (perspective or orthographic). */
bool maps_frame_point(const Camera &camera);

/** A world-space ray with a unit direction. */
struct Ray {
  float3 origin;
  float3 direction;
};

/**
 * The ray through a point of a camera object's frame, as rendered at `winx` by `winy` pixels with
 * the pixel aspect `aspx`:`aspy`. `point` is the offset from the frame's centre in shares of its
 * width and height (-0.5 to 0.5). The ray starts at the camera's clip start, as rendered rays
 * do. Lens shift, sensor fit and roll are the camera's own. Only perspective and orthographic
 * projections are mapped (#maps_frame_point): any other uses its view axis for every point.
 */
Ray frame_point_ray(
    const Object &camera_object, float2 point, int winx, int winy, float aspx, float aspy);

/** Depth of a world-space point along the camera's view axis (positive in front). */
float view_depth(const float4x4 &camera_to_world, const float3 &point);

/**
 * The parameter range where a ray (unit or not) crosses an axis-aligned box, faces included, with
 * a ray parallel to a slab handled exactly; nullopt when it misses or the box is wholly behind.
 */
std::optional<float2> ray_box(const float3 &origin,
                              const float3 &direction,
                              const float3 &box_min,
                              const float3 &box_max);

/** Which triangles a cast tests. */
enum class Faces { All, Visible };

/**
 * The nearest hit of `ray` on the mesh's triangles, placed by `object_to_world`, as a world-space
 * point no farther than `max_distance` along the ray. Uses the mesh's triangle BVH when it is
 * cached, or builds and caches it when `build_tree` (the caller knows the mesh did not change in
 * this evaluation, so the tree serves the next frames); otherwise it tests every triangle in
 * parallel, so a mesh that deforms every frame never pays for a tree it would rebuild each time.
 * `Faces::Visible` leaves out hidden faces (a viewport in Edit Mode draws none of them).
 */
std::optional<float3> ray_cast_mesh(const Mesh &mesh,
                                    const float4x4 &object_to_world,
                                    const Ray &ray,
                                    float max_distance,
                                    bool build_tree = false,
                                    Faces faces = Faces::All);

/**
 * One rack step, used by Bake Autofocus: the distance after following from `previous` towards
 * `target` for `seconds`. The focus moves in dioptres (1 / distance), as a focus ring does, and
 * covers 95% of the change in `rack_time` seconds; it is exact over any split of the same time
 * when the target holds. A rack time of zero follows at once.
 */
float rack_follow(float previous, float target, float seconds, float rack_time);

/** What a camera focuses at in one sampled frame (#sample). */
struct FocusSample {
  /** The distance in focus (#BKE_camera_object_dof_distance of the evaluated camera). */
  float distance = 0.0f;
  /** Whether autofocus is on in that frame's evaluation (animation included). */
  bool following = false;
  /** The camera's rack time in that frame's evaluation (it may be animated). */
  float rack_time = 0.0f;
  /** The animation time the frame evaluated at (after Time Remapping): where a key belongs. */
  float time = 0.0f;
  /** The frame the evaluated scene held (its frame and sub-frame): what simulations and other
   * readers of the evaluated scene's time read. Equals the requested frame. */
  float scene_frame = 0.0f;
};

/** Why #sample does not evaluate (#admit). */
enum class SampleRefusal {
  None,
  /** The camera is not in the view layer's graph: there is no evaluated focus to sample. */
  NotInLayer,
  /** An object the graph evaluates has a point cache (cloth, soft body, dynamic paint, fluid,
   * particles; baked or not), a particle system other than static hair, simulation or bake nodes,
   * or a scene it evaluates has a rigid body world with a collection. Their caches and edit state
   * are shared with the scene, and evaluating them (reading a bake included) writes that state:
   * they are not sampled. Static hair counts only while no animation can turn its dynamics on and
   * it has no particle edit state. */
  Simulation,
  /** A scene the graph evaluates is an Angelo stage scene, whose evaluation is admitted only
   * through its own routing (BKE_angelo_stage_links.hh). */
  Stage,
  /** An image the graph evaluates holds unsaved pixels, or packed files that do not match what
   * loading it expects (#BKE_image_packed_layout_matches): reading it shares the original's
   * buffers and packed files (a read can evict the cache, a load frees mismatched packed files),
   * so it is refused until the person saves or repacks it. */
  Image,
};

struct SampleAdmission {
  SampleRefusal refusal = SampleRefusal::None;
  /** The objects (ID names without their prefix) the refusal is about, each once. */
  Vector<std::string> names;
};

/**
 * Staged keys to sample the camera's data with (Bake's check of its keys before anything is
 * published): during #sample the camera's own Focus Distance curve (`curve`) takes `staged`'s keys
 * (the key arrays swapped, no tag), with autofocus and the focus object off, directly on the
 * original and put back before returning, so no other graph sees them and nothing is published.
 * With no `curve`, the camera's assigned slot has no such curve yet: it is made for the sample
 * (with any layer, strip and channelbag it needs, no tag) and removed after, as the publication
 * would make it.
 */
struct BoundAction {
  FCurve *curve = nullptr;
  FCurve *staged = nullptr;
};

/**
 * Whether #sample would evaluate `camera` in a temporary graph of `scene`'s `view_layer`, judged
 * against that graph's actual contents before anything is evaluated: every object it evaluates
 * (instanced collections, set scenes and relations included), not only the view layer's own.
 * Builds the graph and frees it; changes nothing. Main thread only; original data.
 */
SampleAdmission admit(Main &bmain, Scene &scene, ViewLayer &view_layer, const Object &camera);

/**
 * Samples what `camera` focuses at in each of `frames` (scene frames; a fraction is a sub-frame),
 * in order, in a temporary dependency graph of `scene`'s `view_layer`, built and evaluated as the
 * viewport evaluates it. That graph is never the active one, so its animation is never written
 * back to original data: every original value (unkeyed edits included) and every other graph stay
 * as they were. As a render does, the scene's frame, sub-frame and marker camera are set to each
 * sample's for its evaluation (time-dependent evaluation reads the input scene; the evaluated
 * scene holds the full frame) and put back before returning, with the scene's recalculation tags.
 * The Sequencer's pending temporary frame of every scene the graph evaluates (Scene strips'
 * sources included) is held aside while sampling, so no evaluation drops it or the cached image it
 * marks. First it refuses what #admit refuses, with nothing evaluated, and judges the graph again
 * after a marker camera rebuilds its relations. Python frame-change handlers are not run (callers
 * that need playback's handlers must refuse them). The drivers' flags (a failed path marks the
 * original driver invalid) and what a file saves of every image (type, flags, views, last read
 * frame) are put back. With `bound`, the camera data is sampled with that action (#BoundAction).
 * Main thread only; `scene`, `view_layer` and `camera` must be original data; the caller ensures
 * no render or job runs that could change a scene's frame or data meanwhile. `r_samples` is
 * untouched on a refusal.
 */
SampleAdmission sample(Main &bmain,
                       Scene &scene,
                       ViewLayer &view_layer,
                       const Object &camera,
                       Span<float> frames,
                       MutableSpan<FocusSample> r_samples,
                       const BoundAction *bound = nullptr);

/** Why #stage stages nothing. */
enum class StageRefusal {
  None,
  /** The camera data is an evaluated copy, outside the file, linked or overridden, or its action
   * is linked or overridden. */
  NotOriginal,
  /** The camera data has no action: Bake keys into an existing action (the person keys Focus
   * Distance once first). */
  NoAction,
  /** The camera data has an action but no slot of it assigned (or that slot is gone). */
  NoSlot,
  /** The camera data's slot also animates other data. */
  SharedSlot,
  /** Other objects use the camera data. */
  SharedData,
  /** The camera's Focus Distance curve is baked to samples or is a driver: no keys to write. */
  NotKeyframed,
  /** The action's layers are not one place that plays Bake's keys as keyed: several layers
   * (Animation Layers), a layer with several strips, a muted or zero-influence layer, or a strip
   * that does not cover every frame or is offset in time (#own_curve_find). */
  DestinationLayer,
};

/** Bake's staged keys (#stage), held natively under a handle and never given to Python as data:
 * only #bound, #evaluate, #publish and #discard reach them, each refusing a handle the camera did
 * not stage. #bound, #evaluate and #publish also refuse, and retire (freeing its storage), a
 * handle whose camera changed since staging: its data no longer original or editable, another
 * action or slot assigned, the slot gone or shared, or its own Focus Distance curve replaced or
 * its keys or flags edited. Main thread only. */
struct Staged {
  /** 0 when refused. */
  int handle = 0;
  StageRefusal refusal = StageRefusal::None;
  /** When the staged curve does not hold the keys asked for (a merge, say): the time of the first
   * that differs. The keys stay staged: the caller discards them. */
  std::optional<float> failed_time;
};

/**
 * Stages Bake's keys for `data` outside Main, without a tag: a copy of the camera's Focus Distance
 * curve in its assigned slot (keys, settings, modifiers), or a new curve as an ordinary insertion
 * makes one; no other part of the action is copied, so no other data-block gains a user. Camera
 * data without an action is refused (#StageRefusal::NoAction). The keys at `times` (animation
 * times, increasing) are written with `values` as an ordinary insertion makes them, keys between
 * the first and last time replaced and keys outside kept, then the curve is sorted, merged and its
 * handles recalculated as an update of it does.
 */
Staged stage(Main &bmain, Camera &data, Span<float> times, Span<float> values);
/**
 * What #sample binds to check `handle`'s keys on `data` (#BoundAction): its own Focus Distance
 * curve holding them (made for the sample when its slot has none). None when
 * the handle is not `data`'s or `data` changed since staging (#Staged).
 */
std::optional<BoundAction> bound(Main &bmain, Camera &data, int handle);
/** The staged curve evaluated at `times` (its modifiers included); false for a handle #bound
 * refuses. */
bool evaluate(
    Main &bmain, Camera &data, int handle, Span<float> times, MutableSpan<float> r_values);
enum class Published {
  /** Nothing changed: a handle #bound refuses (a curve added after staging, among others, makes
   * it stale) or an assignment Blender refuses. A curve absent at staging is made
   * (#SwappedIntoNewCurve). */
  Refused,
  /** The camera's own Focus Distance curve took the keys (the key arrays swapped whole); the
   * caller tags its action and data as a key edit does. */
  Swapped,
  /** As #Swapped, into the curve the publication made where the camera's slot had none (with
   * any layer, keyframe strip and channelbag it needed); the caller also tags relations. */
  SwappedIntoNewCurve,
};
/** Publishes `handle`'s keys on `data` in one step that completes or changes nothing; the staged
 * storage goes either way unless refused. */
Published publish(Main &bmain, Camera &data, int handle);
/** Frees `handle`'s staged keys; false (and nothing freed) for a handle `data` did not stage. */
bool discard(const Camera &data, int handle);
/** Frees every staged handle (exit). */
void discard_all();

/** Calls `fn` with every data-block of `bmain` that has animation data, and each embedded node
 * tree that has, whatever its type. */
void foreach_animation_data(Main &bmain, FunctionRef<void(ID &, AnimData &)> fn);

/** `action`'s Focus Distance curve in `slot`, made if missing with the structure Bake's check and
 * publication give it (a layer named "Layer", a keyframe strip, a channelbag), without a tag. */
FCurve &own_curve_ensure(animrig::Action &action, const animrig::Slot &slot);

/** The Focus Distance curve `adt`'s assigned slot has where #own_curve_ensure makes it (the first
 * layer's keyframe strip), or null: none there, or an action whose layers Bake refuses
 * (#StageRefusal::DestinationLayer). Finding, binding, sampling and publication all use this one place. */
FCurve *own_curve_find(const AnimData &adt);

/**
 * Computes the autofocus distance of every evaluated camera object in `camera_objects_eval` that
 * asks for it, from the fully evaluated `depsgraph`, and clears it on those that no longer ask.
 */
void evaluate(Depsgraph &depsgraph, Span<Object *> camera_objects_eval);

}  // namespace bke::camera_autofocus
}  // namespace blender
