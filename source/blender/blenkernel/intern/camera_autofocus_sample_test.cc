/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Bake Autofocus's sampler (BKE_camera_autofocus.hh, #bke::camera_autofocus::sample): frames
 * evaluated in a graph of their own, with nothing written back to original data. */

#include <limits>

#include "ANIM_action.hh"
#include "ANIM_fcurve.hh"

#include "BKE_anim_data.hh"
#include "BKE_camera_autofocus.hh"
#include "BKE_collection.hh"
#ifndef WITH_BULLET
#  include "BKE_effect.h"
#endif
#include "BKE_fcurve.hh"
#include "BKE_fcurve_driver.h"
#include "BKE_gtest_base.hh"
#include "BKE_idprop.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_mesh.h"
#include "BKE_mesh.hh"
#include "BKE_modifier.hh"
#include "BKE_object.hh"
#include "BKE_particle.h"
#ifndef WITH_BULLET
#  include "BKE_pointcache.h"
#endif
#include "BKE_rigidbody.h"
#include "BKE_scene.hh"

#include "BLI_array.hh"
#include "BLI_listbase.hh"
#include "BLI_string.hh"

#include "MEM_guardedalloc.h"

#include "DNA_anim_enums.h"
#include "DNA_anim_types.h"
#include "DNA_camera_types.h"
#include "DNA_collection_types.h"
#include "DNA_curve_enums.h"
#include "DNA_curve_types.h"
#include "DNA_lightprobe_types.h"
#include "DNA_mesh_types.h"
#include "DNA_modifier_types.h"
#include "DNA_object_types.h"
#include "DNA_particle_types.h"
#include "DNA_pointcache_types.h"
#include "DNA_rigidbody_types.h"
#include "DNA_scene_types.h"
#include "DNA_sequence_types.h"
#include "DNA_userdef_types.h"

#include "SEQ_sequencer.hh"

#include "testing/testing.h"

namespace blender::bke::camera_autofocus::tests {

class CameraAutofocusSampleTest : public BlenderGTestBase {
 protected:
  Main *bmain = nullptr;
  Scene *scene = nullptr;
  ViewLayer *view_layer = nullptr;
  Object *camera = nullptr;
  Object *target = nullptr;

  void SetUp() override
  {
    bmain = BKE_main_new();
    scene = BKE_scene_add(bmain, "Scene");
    view_layer = scene->view_layers.first();
    /* A camera at the origin looks down -Z (no rotation); it focuses on an empty in front. */
    camera = BKE_object_add(bmain, scene, view_layer, OB_CAMERA, "Camera");
    target = BKE_object_add(bmain, scene, view_layer, OB_EMPTY, "Target");
    Camera *data = id_cast<Camera *>(camera->data);
    data->dof.flag |= CAM_DOF_ENABLED;
    data->dof.focus_object = target;
  }

  void TearDown() override
  {
    BKE_main_free(bmain);
  }

  /** The target walks from 2 to 12 units in front of the camera over frames 1 to 11, linearly. */
  void key_walk()
  {
    animrig::Action &action = animrig::action_add(*bmain, "Walk");
    ASSERT_TRUE(animrig::assign_action(&action, target->id));
    FCurve &curve = animrig::action_fcurve_ensure(bmain, action, target->id, {"location", 2});
    animrig::KeyframeSettings settings = animrig::get_keyframe_settings(false);
    settings.interpolation = BEZT_IPO_LIN;
    animrig::insert_vert_fcurve(&curve, {1.0f, -2.0f}, settings, INSERTKEY_NOFLAGS);
    animrig::insert_vert_fcurve(&curve, {11.0f, -12.0f}, settings, INSERTKEY_NOFLAGS);
  }

  /** A cloth square in a collection the view layer does not hold, seen only through an instancer
   * that is in the scene: the graph evaluates the cloth object all the same. */
  ClothModifierData *instanced_cloth()
  {
    Mesh *square = BKE_mesh_new_nomain(4, 0, 1, 4);
    square->vert_positions_for_write().copy_from(
        {{-1.0f, -1.0f, -5.0f}, {1.0f, -1.0f, -5.0f}, {1.0f, 1.0f, -5.0f}, {-1.0f, 1.0f, -5.0f}});
    square->face_offsets_for_write().copy_from({0, 4});
    square->corner_verts_for_write().copy_from({0, 1, 2, 3});
    mesh_calc_edges(*square, false, false);
    Object *cloth = BKE_object_add_only_object(bmain, OB_MESH, "Cloth");
    Mesh *data = BKE_mesh_add(bmain, "Cloth");
    cloth->data = &data->id;
    BKE_mesh_nomain_to_mesh(square, data, cloth);
    ModifierData *md = BKE_modifier_new(eModifierType_Cloth);
    BLI_addtail(&cloth->modifiers, md);
    Collection *hidden = BKE_collection_add(bmain, nullptr, "Hidden");
    BKE_collection_object_add(bmain, hidden, cloth);
    Object *instancer = BKE_object_add(bmain, scene, view_layer, OB_EMPTY, "Instancer");
    instancer->instance_collection = hidden;
    instancer->transflag |= OB_DUPLICOLLECTION;
    return reinterpret_cast<ClothModifierData *>(md);
  }
};

TEST_F(CameraAutofocusSampleTest, follows_the_animation_and_writes_nothing_back)
{
  key_walk();
  target->loc[2] = -99.0f; /* An unkeyed edit: a frame change of the scene would replace it. */
  scene->r.cfra = 5;
  scene->r.subframe = 0.4f; /* A fractional playhead: never added to a sample's time. */
  id_cast<Camera *>(camera->data)->dof.autofocus_rack_time = 0.75f;
  const Array<float> frames = {1.0f, 6.0f, 11.0f, 3.5f};
  Array<FocusSample> samples(4);
  ASSERT_EQ(sample(*bmain, *scene, *view_layer, *camera, frames, samples).refusal,
            SampleRefusal::None);
  EXPECT_NEAR(samples[0].distance, 2.0f, 1e-4f);
  EXPECT_NEAR(samples[1].distance, 7.0f, 1e-4f);
  EXPECT_NEAR(samples[2].distance, 12.0f, 1e-4f);
  EXPECT_NEAR(samples[3].distance, 4.5f, 1e-4f); /* A sub-frame between keys. */
  for (const int i : samples.index_range()) {
    EXPECT_FALSE(samples[i].following);
    EXPECT_FLOAT_EQ(samples[i].time, frames[i]); /* No Time Remapping: the frame itself. */
    EXPECT_FLOAT_EQ(samples[i].rack_time, 0.75f);
  }
  /* Nothing outside the temporary graph changed: the unkeyed edit, the scene's frame and
   * sub-frame. */
  EXPECT_EQ(target->loc[2], -99.0f);
  EXPECT_EQ(scene->r.cfra, 5);
  EXPECT_FLOAT_EQ(scene->r.subframe, 0.4f);
}

TEST_F(CameraAutofocusSampleTest, reports_autofocus_and_the_remapped_time)
{
  Camera *data = id_cast<Camera *>(camera->data);
  data->dof.flag |= CAM_DOF_AUTOFOCUS; /* Nothing to hit: autofocus uses the focus distance. */
  data->dof.focus_object = nullptr;
  data->dof.focus_distance = 3.25f;
  scene->r.framapto = 50; /* Time Remapping: 100 old frames map to 50 new ones. */
  scene->r.images = 100;
  scene->r.framelen = 0.5f; /* As RNA derives it: framapto / images. */
  const Array<float> frames = {10.0f, -0.5f};
  Array<FocusSample> samples(2);
  ASSERT_EQ(sample(*bmain, *scene, *view_layer, *camera, frames, samples).refusal,
            SampleRefusal::None);
  EXPECT_TRUE(samples[0].following);
  EXPECT_NEAR(samples[0].distance, 3.25f, 1e-5f);
  EXPECT_FLOAT_EQ(samples[0].time, 5.0f);   /* 10 old frames are 5 new ones. */
  EXPECT_FLOAT_EQ(samples[1].time, -0.25f); /* A negative sub-frame, remapped. */
}

TEST_F(CameraAutofocusSampleTest, refuses_a_camera_outside_the_view_layer)
{
  Scene *other = BKE_scene_add(bmain, "Other");
  Object *elsewhere = BKE_object_add(
      bmain, other, other->view_layers.first(), OB_CAMERA, "Elsewhere");
  const Array<float> frames = {1.0f};
  Array<FocusSample> samples(1);
  EXPECT_EQ(sample(*bmain, *scene, *view_layer, *elsewhere, frames, samples).refusal,
            SampleRefusal::NotInLayer);
  EXPECT_EQ(admit(*bmain, *scene, *view_layer, *elsewhere).refusal, SampleRefusal::NotInLayer);
  /* The control. */
  EXPECT_EQ(sample(*bmain, *scene, *view_layer, *camera, frames, samples).refusal,
            SampleRefusal::None);
  EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::None);
}

TEST_F(CameraAutofocusSampleTest, the_evaluated_scene_holds_the_sub_frame)
{
  /* Readers of the evaluated scene's time read its frame and sub-frame, which the graph sets from
   * the frame it is given: a fractional sample after the first one (the scene copy already
   * expanded) must reach it whole. */
  key_walk();
  const Array<float> frames = {1.0f, 3.5f, 7.25f};
  Array<FocusSample> samples(3);
  ASSERT_EQ(sample(*bmain, *scene, *view_layer, *camera, frames, samples).refusal,
            SampleRefusal::None);
  for (const int i : samples.index_range()) {
    EXPECT_FLOAT_EQ(samples[i].scene_frame, frames[i]);
  }
}

TEST_F(CameraAutofocusSampleTest, refuses_a_simulation_reached_through_an_instance)
{
  ClothModifierData *cloth = instanced_cloth();
  const Array<float> frames = {1.0f, 2.0f};
  Array<FocusSample> samples(2);
  samples[0].distance = -1.0f;
  const SampleAdmission refused = sample(*bmain, *scene, *view_layer, *camera, frames, samples);
  EXPECT_EQ(refused.refusal, SampleRefusal::Simulation);
  ASSERT_EQ(refused.names.size(), 1);
  EXPECT_EQ(refused.names[0], "Cloth");
  EXPECT_EQ(samples[0].distance, -1.0f); /* Nothing sampled. */
  EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::Simulation);
  /* Nothing was evaluated: the scene's cache was neither validated nor written. */
  EXPECT_EQ(cloth->point_cache->flag & PTCACHE_SIMULATION_VALID, 0);
  EXPECT_TRUE(BLI_listbase_is_empty(&cloth->point_cache->mem_cache));
}

TEST_F(CameraAutofocusSampleTest, refuses_a_baked_cache_and_leaves_it_as_it_was)
{
  /* Reading a bake writes the shared cache (its frame inventory, range and state), so a baked or
   * external cache is refused like any other, before anything reads it. */
  ClothModifierData *cloth = instanced_cloth();
  PointCache &cache = *cloth->point_cache;
  const int both = int(PTCACHE_BAKED) | int(PTCACHE_EXTERNAL);
  for (const int baked : {int(PTCACHE_BAKED), int(PTCACHE_EXTERNAL), both}) {
    cache.flag = ePointCache_Flag((int(cache.flag) & ~both) | baked);
    const ePointCache_Flag flag = cache.flag;
    EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::Simulation);
    const Array<float> frames = {1.0f, 2.0f};
    Array<FocusSample> samples(2);
    EXPECT_EQ(sample(*bmain, *scene, *view_layer, *camera, frames, samples).refusal,
              SampleRefusal::Simulation);
    EXPECT_EQ(cache.flag, flag);
    EXPECT_EQ(cache.cached_frames, nullptr);
    EXPECT_EQ(cache.cached_frames_len, 0u);
  }
}

TEST_F(CameraAutofocusSampleTest, admits_static_hair_only)
{
  /* Static hair is admitted; dynamics on, dynamics any animation can turn on, edit state, or an
   * emitter (which steps or resets through state it shares with the scene) are refused. */
  Object *head = BKE_object_add(bmain, scene, view_layer, OB_MESH, "Head");
  object_add_particle_system(bmain, scene, head, "Hair");
  ParticleSystem *psys = head->particlesystem.first();
  ASSERT_NE(psys, nullptr);
  psys->part->type = PART_HAIR;
  EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::None);

  psys->flag |= PSYS_HAIR_DYNAMICS;
  SampleAdmission refused = admit(*bmain, *scene, *view_layer, *camera);
  EXPECT_EQ(refused.refusal, SampleRefusal::Simulation);
  ASSERT_EQ(refused.names.size(), 1);
  EXPECT_EQ(refused.names[0], "Head");
  psys->flag &= ~PSYS_HAIR_DYNAMICS;

  /* Keyed off now and on later: the original flag says nothing about the range. */
  animrig::Action &action = animrig::action_add(*bmain, "Dynamics");
  ASSERT_TRUE(animrig::assign_action(&action, head->id));
  animrig::action_fcurve_ensure(
      bmain, action, head->id, {"particle_systems[\"Hair\"].use_hair_dynamics", 0});
  EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::Simulation);
  ASSERT_TRUE(animrig::unassign_action(head->id));
  EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::None);

  /* Physics None and Keyed clear the shared cache whatever the type (switched to Hair after). */
  for (const eParticlePhysicsType physics : {PART_PHYS_NO, PART_PHYS_KEYED}) {
    psys->part->phystype = physics;
    EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::Simulation);
  }
  psys->part->phystype = PART_PHYS_NEWTON;
  EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::None);
  psys->part->type = PART_EMITTER;
  for (const eParticlePhysicsType physics : {PART_PHYS_NO, PART_PHYS_KEYED, PART_PHYS_NEWTON}) {
    psys->part->phystype = physics;
    EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::Simulation);
  }
}

TEST_F(CameraAutofocusSampleTest, refuses_a_stage_scene_in_the_evaluation)
{
  Scene *stage = BKE_scene_add(bmain, "Stage");
  IDP_AddToGroup(IDP_EnsureProperties(&stage->id),
                 bke::idprop::create_bool("_angelo_program_stage", true).release());
  scene->set = stage;
  EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::Stage);
  scene->set = nullptr;
  EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::None);
}

/** Creates a #RigidBodyWorld for admission tests. Without Bullet (`blender_lite`),
 * #BKE_rigidbody_create_world is a null-returning stub, yet loaded files still carry DNA rigid
 * body worlds that #admit inspects unconditionally; construct the minimal DNA/runtime layout
 * expected by depsgraph, pointcache and #BKE_rigidbody_free_world. */
#ifdef WITH_BULLET
static RigidBodyWorld *make_rigidbody_world(Scene *scene)
{
  return BKE_rigidbody_create_world(scene);
}

static RigidBodyOb *make_rigidbody_object(Scene *scene, Object *ob, const eRigidBodyOb_Type type)
{
  return BKE_rigidbody_create_object(scene, ob, type);
}
#else
static RigidBodyWorld *make_rigidbody_world(Scene * /*scene*/)
{
  RigidBodyWorld *rbw = MEM_new<RigidBodyWorld>(__func__);
  rbw->shared = MEM_new<RigidBodyWorld_Shared>(__func__);
  rbw->effector_weights = BKE_effector_add_weights(nullptr);
  rbw->shared->pointcache = BKE_ptcache_add(&rbw->shared->ptcaches);
  rbw->shared->pointcache->step = 1;
  BKE_rigidbody_world_init_runtime(rbw);
  return rbw;
}

static RigidBodyOb *make_rigidbody_object(Scene * /*scene*/,
                                          Object * /*ob*/,
                                          const eRigidBodyOb_Type type)
{
  RigidBodyOb *rbo = MEM_new<RigidBodyOb>(__func__);
  rbo->shared = MEM_new<RigidBodyOb_Shared>(__func__);
  rbo->type = type;
  return rbo;
}
#endif

TEST_F(CameraAutofocusSampleTest, refuses_a_rigid_body_world_in_any_evaluated_scene)
{
  /* A world in the Background Set, muted: animation could turn it on in the sampled frames, and
   * its cache is the scene's. Without a collection it never runs and is admitted. */
  Scene *set = BKE_scene_add(bmain, "Set");
  set->rigidbody_world = make_rigidbody_world(set);
  ASSERT_NE(set->rigidbody_world, nullptr);
  set->rigidbody_world->flag |= RBW_FLAG_MUTED;
  scene->set = set;
  EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::None);
  set->rigidbody_world->group = BKE_collection_add(bmain, nullptr, "RigidBodyWorld");
  const SampleAdmission refused = admit(*bmain, *scene, *view_layer, *camera);
  EXPECT_EQ(refused.refusal, SampleRefusal::Simulation);
  ASSERT_EQ(refused.names.size(), 1);
  EXPECT_EQ(refused.names[0], "Set");
  scene->set = nullptr;
  EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::None);

  /* The root scene's world without a collection, an object still holding rigid body settings: the
   * world never runs, so neither the scene nor the object's share of its cache refuses. */
  scene->rigidbody_world = make_rigidbody_world(scene);
  ASSERT_NE(scene->rigidbody_world, nullptr);
  Object *box = BKE_object_add(bmain, scene, view_layer, OB_MESH, "Box");
  box->rigidbody_object = make_rigidbody_object(scene, box, RBO_TYPE_ACTIVE);
  ASSERT_NE(box->rigidbody_object, nullptr);
  EXPECT_EQ(admit(*bmain, *scene, *view_layer, *camera).refusal, SampleRefusal::None);
}

TEST_F(CameraAutofocusSampleTest, a_failing_driver_stays_valid_on_the_original)
{
  /* A driver whose destination does not resolve: evaluation marks the original driver invalid,
   * which the person's own graph would then skip; sampling puts its flags back. */
  AnimData *adt = BKE_animdata_ensure_id(&target->id);
  FCurve *driven = BKE_fcurve_create();
  driven->rna_path_set("no_such_property");
  driven->driver = MEM_new<ChannelDriver>(__func__);
  driven->driver->type = DRIVER_TYPE_AVERAGE;
  BLI_addtail(&adt->drivers, driven);
  const int flag = driven->driver->flag;
  const Array<float> frames = {1.0f, 2.0f};
  Array<FocusSample> samples(2);
  ASSERT_EQ(sample(*bmain, *scene, *view_layer, *camera, frames, samples).refusal,
            SampleRefusal::None);
  EXPECT_EQ(driven->driver->flag, flag);
  EXPECT_FALSE(driven->driver->flag & DRIVER_FLAG_INVALID);
}

/** Gives the camera data an action with a camera slot and no curves (Bake keys into an existing
 * action). */
static bAction &give_action(Main &bmain, Camera &data)
{
  animrig::Action &action = animrig::action_add(bmain, "Shot");
  animrig::Slot &slot = action.slot_add_for_id(data.id);
  EXPECT_EQ(animrig::assign_action_and_slot(&action, &slot, data.id),
            animrig::ActionSlotAssignmentResult::OK);
  return action;
}

TEST_F(CameraAutofocusSampleTest, staged_keys_are_sampled_without_touching_the_camera)
{
  /* Bake's check: the camera's own Focus Distance curve, made for the sample in a slot that has
   * none, holds staged keys, autofocus and the focus object off for the sample only; afterwards
   * the action has no layer again and the settings are as they were. */
  Camera *data = id_cast<Camera *>(camera->data);
  data->dof.flag |= CAM_DOF_AUTOFOCUS;
  bAction &action = give_action(*bmain, *data);
  FCurve *staged = animrig::create_fcurve_for_channel({"dof.focus_distance", 0});
  animrig::KeyframeSettings settings = animrig::get_keyframe_settings(false);
  settings.interpolation = BEZT_IPO_LIN;
  animrig::insert_vert_fcurve(staged, {1.0f, 3.0f}, settings, INSERTKEY_NOFLAGS);
  animrig::insert_vert_fcurve(staged, {5.0f, 7.0f}, settings, INSERTKEY_NOFLAGS);
  const int flag = data->dof.flag;
  const Array<float> frames = {1.0f, 3.0f, 5.0f};
  Array<FocusSample> samples(3);
  BoundAction bound;
  bound.staged = staged;
  ASSERT_EQ(sample(*bmain, *scene, *view_layer, *camera, frames, samples, &bound).refusal,
            SampleRefusal::None);
  EXPECT_NEAR(samples[0].distance, 3.0f, 1e-4f);
  EXPECT_NEAR(samples[1].distance, 5.0f, 1e-4f);
  EXPECT_NEAR(samples[2].distance, 7.0f, 1e-4f);
  for (const FocusSample &each : samples) {
    EXPECT_FALSE(each.following);
  }
  EXPECT_TRUE(action.wrap().layers().is_empty());
  EXPECT_EQ(staged->totvert, 2) << "the staged keys came back";
  EXPECT_EQ(data->dof.flag, flag);
  EXPECT_EQ(data->dof.focus_object, target);
  BKE_fcurve_free(staged);
}

TEST_F(CameraAutofocusSampleTest, keeps_every_scenes_pending_sequencer_frame)
{
  /* A Sequencer-input Scene strip's source with a pending preview frame at another time than its
   * playhead: the sample graph evaluates its Sequencer too, which would drop that frame (and the
   * cached image it marks) on the original. */
  Scene *source = BKE_scene_add(bmain, "Source");
  source->r.cfra = 7;
  Editing *source_editing = seq::editing_ensure(source);
  source_editing->runtime->temporary_animation_frame = 3.0f;
  Editing *editing = seq::editing_ensure(scene);
  Strip *strip = seq::strip_alloc(&editing->seqbase, 1, 1, STRIP_TYPE_SCENE);
  strip->scene = source;
  strip->flag |= SEQ_SCENE_STRIPS; /* Sequencer input: the source's own strips are evaluated. */
  /* As seq::add_scene_strip sets it: the source's view layer the strip shows. */
  strip->scene_view_layer_name = BLI_strdup(BKE_view_layer_default_render(source)->name);
  strip->len = 50;
  editing->runtime->temporary_animation_frame = 4.0f;
  const Array<float> frames = {1.0f, 2.0f};
  Array<FocusSample> samples(2);
  ASSERT_EQ(sample(*bmain, *scene, *view_layer, *camera, frames, samples).refusal,
            SampleRefusal::None);
  EXPECT_EQ(source_editing->runtime->temporary_animation_frame, std::optional<float>(3.0f));
  EXPECT_EQ(editing->runtime->temporary_animation_frame, std::optional<float>(4.0f));
}

TEST_F(CameraAutofocusSampleTest, marker_cuts_change_what_the_frame_evaluates)
{
  /* Two marker cameras, and a target whose depth a driver reads from the scene camera: a frame
   * after the cut focuses where the second camera puts the target. The scene camera, frame and
   * the scene's own (non-zero) recalculation tags are all put back. */
  Object *first = BKE_object_add(bmain, scene, view_layer, OB_CAMERA, "First");
  Object *second = BKE_object_add(bmain, scene, view_layer, OB_CAMERA, "Second");
  first->loc[2] = -3.0f;
  second->loc[2] = -9.0f;
  for (const auto &[frame, marked] : {std::pair{1, first}, std::pair{5, second}}) {
    TimeMarker *marker = MEM_new<TimeMarker>("TimeMarker");
    marker->frame = frame;
    marker->camera = marked;
    BLI_addtail(&scene->markers, marker);
  }
  AnimData *adt = BKE_animdata_ensure_id(&target->id);
  FCurve *driven = BKE_fcurve_create();
  driven->rna_path_set("location");
  driven->array_index = 2;
  driven->driver = MEM_new<ChannelDriver>(__func__);
  driven->driver->type = DRIVER_TYPE_AVERAGE;
  DriverVar *variable = driver_add_new_variable(driven->driver);
  driver_change_variable_type(variable, DVAR_TYPE_SINGLE_PROP);
  variable->targets[0].idtype = ID_SCE;
  variable->targets[0].id = &scene->id;
  variable->targets[0].rna_path = BLI_strdup("camera.location[2]");
  BLI_addtail(&adt->drivers, driven);

  scene->camera = first;
  scene->r.cfra = 2;
  scene->id.recalc = ID_RECALC_PARAMETERS;
  const Array<float> frames = {1.0f, 4.5f, 6.0f, 9.0f};
  Array<FocusSample> samples(4);
  ASSERT_EQ(sample(*bmain, *scene, *view_layer, *camera, frames, samples).refusal,
            SampleRefusal::None);
  EXPECT_NEAR(samples[0].distance, 3.0f, 1e-4f);
  EXPECT_NEAR(samples[1].distance, 3.0f, 1e-4f);
  EXPECT_NEAR(samples[2].distance, 9.0f, 1e-4f);
  EXPECT_NEAR(samples[3].distance, 9.0f, 1e-4f);
  EXPECT_EQ(scene->camera, first);
  EXPECT_EQ(scene->r.cfra, 2);
  EXPECT_EQ(scene->id.recalc, uint(ID_RECALC_PARAMETERS));
}

TEST_F(CameraAutofocusSampleTest, keys_are_staged_outside_main)
{
  /* Bake's staged keys: camera data without an action is refused (Bake keys into an existing one);
   * with one, a handle and nothing new in Main, the keys at the times asked; discarded once;
   * published into the slot's curve, made there when it had none. */
  Camera *data = id_cast<Camera *>(camera->data);
  const Array<float> times = {1.0f, 2.0f, 3.0f};
  const Array<float> values = {4.0f, 5.0f, 6.0f};
  Staged refused = stage(*bmain, *data, times, values);
  EXPECT_EQ(refused.handle, 0);
  EXPECT_EQ(refused.refusal, StageRefusal::NoAction);
  EXPECT_EQ(data->adt, nullptr) << "nothing made";
  give_action(*bmain, *data);
  const int actions_before = BLI_listbase_count(&bmain->actions);

  Staged staged = stage(*bmain, *data, times, values);
  ASSERT_GT(staged.handle, 0);
  EXPECT_FALSE(staged.failed_time.has_value());
  EXPECT_EQ(BLI_listbase_count(&bmain->actions), actions_before);
  std::optional<BoundAction> binding = bound(*bmain, *data, staged.handle);
  ASSERT_TRUE(binding.has_value());
  EXPECT_EQ(binding->curve, nullptr) << "the slot has no curve yet";
  ASSERT_NE(binding->staged, nullptr);
  Array<float> played(3);
  ASSERT_TRUE(evaluate(*bmain, *data, staged.handle, times, played));
  EXPECT_FLOAT_EQ(played[1], 5.0f);
  EXPECT_TRUE(discard(*data, staged.handle));
  EXPECT_FALSE(discard(*data, staged.handle)) << "freed once only";
  EXPECT_FALSE(bound(*bmain, *data, staged.handle).has_value());

  staged = stage(*bmain, *data, times, values);
  ASSERT_EQ(publish(*bmain, *data, staged.handle), Published::SwappedIntoNewCurve);
  EXPECT_EQ(BLI_listbase_count(&bmain->actions), actions_before);
  EXPECT_EQ(data->adt->action->id.us, 1);
  EXPECT_FALSE(discard(*data, staged.handle)) << "published keys are the camera's";

  /* With an action of its own: only its Focus Distance curve is copied, so an ID the action
   * references gains no user; the camera's keys stay until publication swaps them in. */
  bAction *own_action = data->adt->action;
  IDP_AddToGroup(IDP_EnsureProperties(&own_action->id),
                 bke::idprop::create("held", &camera->id).release());
  const int held_users = camera->id.us;
  FCurve *own = animrig::fcurve_find_in_action_slot(
      own_action, data->adt->slot_handle, {"dof.focus_distance", 0});
  ASSERT_NE(own, nullptr);
  const Array<float> other = {7.0f, 8.0f, 9.0f};
  Staged copy = stage(*bmain, *data, times, other);
  EXPECT_EQ(camera->id.us, held_users);
  EXPECT_EQ(BLI_listbase_count(&bmain->actions), actions_before);
  binding = bound(*bmain, *data, copy.handle);
  ASSERT_TRUE(binding.has_value());
  EXPECT_EQ(binding->curve, own);
  ASSERT_NE(binding->staged, nullptr);
  EXPECT_FLOAT_EQ(binding->staged->bezt[0].vec[1][1], 7.0f);
  EXPECT_FLOAT_EQ(own->bezt[0].vec[1][1], 4.0f);
  ASSERT_EQ(publish(*bmain, *data, copy.handle), Published::Swapped);
  EXPECT_FLOAT_EQ(own->bezt[0].vec[1][1], 7.0f);
  EXPECT_EQ(camera->id.us, held_users);

  /* Another camera data-block cannot use or discard the handle; this one, once changed, retires
   * it (refused from then on, its storage freed): another action assigned, a key edited anywhere
   * on its own curve, its slot shared with other data, or its slot gone. */
  Staged later = stage(*bmain, *data, times, values);
  Camera *other_data = BKE_id_new<Camera>(bmain, "Other");
  EXPECT_FALSE(bound(*bmain, *other_data, later.handle).has_value());
  EXPECT_FALSE(discard(*other_data, later.handle));
  EXPECT_TRUE(bound(*bmain, *data, later.handle).has_value()) << "still staged";
  bAction *swap = data->adt->action;
  data->adt->action = nullptr;
  EXPECT_FALSE(bound(*bmain, *data, later.handle).has_value());
  data->adt->action = swap;
  EXPECT_FALSE(bound(*bmain, *data, later.handle).has_value()) << "retired";
  EXPECT_FALSE(discard(*data, later.handle)) << "retired storage is already freed";

  Staged edited = stage(*bmain, *data, times, values);
  own->bezt[own->totvert - 1].vec[1][1] += 1.0f; /* A key outside the staged range, edited. */
  EXPECT_EQ(publish(*bmain, *data, edited.handle), Published::Refused);
  own->bezt[own->totvert - 1].vec[1][1] -= 1.0f;
  EXPECT_FALSE(bound(*bmain, *data, edited.handle).has_value());

  Staged shared = stage(*bmain, *data, times, values);
  ASSERT_EQ(animrig::assign_action_and_slot(&swap->wrap(),
                                            swap->wrap().slot_for_handle(data->adt->slot_handle),
                                            other_data->id),
            animrig::ActionSlotAssignmentResult::OK);
  EXPECT_FALSE(bound(*bmain, *data, shared.handle).has_value());
  EXPECT_EQ(stage(*bmain, *data, times, values).refusal, StageRefusal::SharedSlot);
  EXPECT_TRUE(animrig::unassign_action(other_data->id));

  Staged gone = stage(*bmain, *data, times, values);
  ASSERT_GT(gone.handle, 0);
  swap->wrap().slot_remove(*swap->wrap().slot_for_handle(data->adt->slot_handle));
  EXPECT_FALSE(bound(*bmain, *data, gone.handle).has_value()) << "its slot is gone";
  EXPECT_EQ(stage(*bmain, *data, times, values).refusal, StageRefusal::NoSlot);
  EXPECT_TRUE(animrig::unassign_action(data->id));

  /* Times Blender would merge: reported, the staged keys still freed by their discard. */
  give_action(*bmain, *data);
  const Array<float> close = {1.0f, 1.005f};
  const Array<float> two = {1.0f, 2.0f};
  Staged merged = stage(*bmain, *data, close, two);
  EXPECT_TRUE(merged.failed_time.has_value());
  EXPECT_TRUE(discard(*data, merged.handle));

  /* A curve baked to samples has no keys to write: refused before anything is staged. */
  ASSERT_EQ(animrig::assign_action_and_slot(&swap->wrap(), nullptr, data->id),
            animrig::ActionSlotAssignmentResult::OK);
  animrig::Slot &slot = swap->wrap().slot_add_for_id(data->id);
  ASSERT_EQ(animrig::assign_action_slot(&slot, data->id), animrig::ActionSlotAssignmentResult::OK);
  FCurve &sampled_curve = swap->wrap()
                              .layer(0)
                              ->strip(0)
                              ->data<animrig::StripKeyframeData>(swap->wrap())
                              .channelbag_for_slot_ensure(slot)
                              .fcurve_ensure(nullptr, {"dof.focus_distance", 0});
  animrig::KeyframeSettings settings = animrig::get_keyframe_settings(true);
  animrig::insert_vert_fcurve(&sampled_curve, {1.0f, 2.0f}, settings, INSERTKEY_NOFLAGS);
  fcurve_store_samples(&sampled_curve, nullptr, 1, 3, fcurve_samplingcb_evalcurve);
  Staged sampled = stage(*bmain, *data, times, values);
  EXPECT_EQ(sampled.handle, 0);
  EXPECT_EQ(sampled.refusal, StageRefusal::NotKeyframed);

  /* An evaluated copy of the camera data is never staged on (nor published to). */
  data->id.tag |= ID_TAG_COPIED_ON_EVAL;
  EXPECT_EQ(stage(*bmain, *data, times, values).refusal, StageRefusal::NotOriginal);
  data->id.tag &= ~ID_TAG_COPIED_ON_EVAL;
}

TEST_F(CameraAutofocusSampleTest, publication_makes_a_missing_curve_and_sees_every_change)
{
  /* An action whose slot has no Focus Distance curve: publication makes it (layer, strip,
   * channelbag) in its one step. A modifier edited after staging retires the handle. A slot
   * another camera's assignment parked by NLA Tweak Mode uses is shared. */
  Camera *data = id_cast<Camera *>(camera->data);
  bAction *dna_action = BKE_id_new<bAction>(bmain, "Bare");
  animrig::Action &action = dna_action->wrap();
  animrig::Slot &slot = action.slot_add_for_id(data->id);
  ASSERT_EQ(animrig::assign_action_and_slot(&action, &slot, data->id),
            animrig::ActionSlotAssignmentResult::OK);
  const Array<float> times = {1.0f, 2.0f};
  const Array<float> values = {3.0f, 4.0f};
  Staged staged = stage(*bmain, *data, times, values);
  ASSERT_GT(staged.handle, 0);
  EXPECT_TRUE(action.layers().is_empty()) << "nothing made before publication";
  ASSERT_EQ(publish(*bmain, *data, staged.handle), Published::SwappedIntoNewCurve);
  const FCurve *made = animrig::fcurve_find_in_action_slot(
      dna_action, slot.handle, {"dof.focus_distance", 0});
  ASSERT_NE(made, nullptr);
  ASSERT_EQ(made->totvert, 2);
  EXPECT_FLOAT_EQ(made->bezt[1].vec[1][1], 4.0f);

  FCurve *own = const_cast<FCurve *>(made);
  FModifier *noise = add_fmodifier(&own->modifiers, FMODIFIER_TYPE_NOISE, own);
  Staged edited = stage(*bmain, *data, times, values);
  static_cast<FMod_Noise *>(noise->data)->strength += 1.0f;
  EXPECT_FALSE(bound(*bmain, *data, edited.handle).has_value()) << "a modifier edited";

  Camera *other = BKE_id_new<Camera>(bmain, "Parked");
  AnimData *other_adt = BKE_animdata_ensure_id(&other->id);
  other_adt->tmpact = dna_action;
  other_adt->tmp_slot_handle = slot.handle;
  EXPECT_EQ(stage(*bmain, *data, times, values).refusal, StageRefusal::SharedSlot);
  other_adt->tmpact = nullptr;
  EXPECT_GT(stage(*bmain, *data, times, values).handle, 0) << "the parked assignment gone";
  discard_all();
}

TEST_F(CameraAutofocusSampleTest, shared_camera_data_and_every_animated_type)
{
  /* Camera data another object uses is refused at staging and retires a handle staged before the
   * second object came; the walk of animation data reaches a light probe's (a type a fixed list
   * of types missed). */
  Camera *data = id_cast<Camera *>(camera->data);
  give_action(*bmain, *data);
  const Array<float> times = {1.0f, 2.0f};
  const Array<float> values = {3.0f, 4.0f};
  Staged staged = stage(*bmain, *data, times, values);
  ASSERT_GT(staged.handle, 0);
  Object *twin = BKE_object_add_only_object(bmain, OB_CAMERA, "Twin");
  twin->data = &data->id;
  id_us_plus(&data->id);
  EXPECT_FALSE(bound(*bmain, *data, staged.handle).has_value()) << "shared after staging";
  EXPECT_EQ(stage(*bmain, *data, times, values).refusal, StageRefusal::SharedData);
  twin->data = nullptr;
  id_us_min(&data->id);
  EXPECT_GT(stage(*bmain, *data, times, values).handle, 0) << "single-user again";

  LightProbe *probe = BKE_id_new<LightProbe>(bmain, "Probe");
  BKE_animdata_ensure_id(&probe->id);
  bool visited = false;
  foreach_animation_data(
      *bmain, [&](ID &id, AnimData & /*adt*/) { visited = visited || &id == &probe->id; });
  EXPECT_TRUE(visited);
  discard_all();
}

TEST_F(CameraAutofocusSampleTest, staged_keys_are_made_as_insertion_makes_them)
{
  /* Every field of a staged key equals the key an ordinary insertion makes at that time and value
   * under the same preferences (a Back easing interpolation among them). */
  Camera *data = id_cast<Camera *>(camera->data);
  const auto ipo = U.ipo_new;
  U.ipo_new = BEZT_IPO_BACK;
  give_action(*bmain, *data);
  const Array<float> times = {1.0f, 2.0f};
  const Array<float> values = {4.0f, 5.0f};
  Staged staged = stage(*bmain, *data, times, values);
  std::optional<BoundAction> binding = bound(*bmain, *data, staged.handle);
  ASSERT_TRUE(binding.has_value());
  const FCurve *fcu = binding->staged;
  ASSERT_NE(fcu, nullptr);
  FCurve *inserted = animrig::create_fcurve_for_channel({"dof.focus_distance", 0});
  const animrig::KeyframeSettings settings = animrig::get_keyframe_settings(true);
  for (const int i : times.index_range()) {
    animrig::insert_vert_fcurve(
        inserted, float2(times[i], values[i]), settings, INSERTKEY_NOFLAGS);
  }
  BKE_fcurve_handles_recalc(*inserted);
  ASSERT_EQ(fcu->totvert, inserted->totvert);
  for (const int i : IndexRange(fcu->totvert)) {
    const BezTriple &a = fcu->bezt[i], &b = inserted->bezt[i];
    EXPECT_EQ(a.ipo, b.ipo);
    EXPECT_EQ(a.easing, b.easing);
    EXPECT_EQ(a.back, b.back);
    EXPECT_EQ(a.amplitude, b.amplitude);
    EXPECT_EQ(a.period, b.period);
    EXPECT_EQ(a.h1, b.h1);
    EXPECT_EQ(a.h2, b.h2);
    EXPECT_EQ(a.auto_handle_type, b.auto_handle_type);
    EXPECT_EQ(BEZKEYTYPE(&a), BEZKEYTYPE(&b));
    EXPECT_EQ(a.f1, b.f1);
    EXPECT_EQ(a.f2, b.f2);
    EXPECT_EQ(a.f3, b.f3);
    EXPECT_FLOAT_EQ(a.tilt, b.tilt);
    EXPECT_FLOAT_EQ(a.weight, b.weight);
    EXPECT_FLOAT_EQ(a.radius, b.radius);
    for (const int j : IndexRange(3)) {
      for (const int k : IndexRange(3)) {
        EXPECT_FLOAT_EQ(a.vec[j][k], b.vec[j][k]);
      }
    }
  }
  EXPECT_FLOAT_EQ(evaluate_fcurve(fcu, 1.5f), evaluate_fcurve(inserted, 1.5f));
  BKE_fcurve_free(inserted);
  EXPECT_TRUE(discard(*data, staged.handle));
  U.ipo_new = ipo;
}

TEST_F(CameraAutofocusSampleTest, a_layered_action_is_refused_and_keeps_its_curve)
{
  /* Animation Layers (r40 MUST 1, r41 SHOULD 1): Focus Distance keys on the bottom layer, a second
   * layer added and the BOTTOM one kept active, so only the layer count can refuse. Bake's keys
   * have one place, so the action is refused before anything is staged; handles staged while it
   * had one layer (one for binding, one for publication) are both refused once it has two; the
   * bottom curve keeps every key, its out-of-range ones included, and nothing is made anywhere. */
  Camera *data = id_cast<Camera *>(camera->data);
  animrig::Action &action = give_action(*bmain, *data).wrap();
  FCurve &curve = own_curve_ensure(action, *action.slot_for_handle(data->adt->slot_handle));
  const animrig::KeyframeSettings settings = animrig::get_keyframe_settings(false);
  animrig::insert_vert_fcurve(&curve, {1.0f, 3.0f}, settings, INSERTKEY_NOFLAGS);
  animrig::insert_vert_fcurve(&curve, {90.0f, 9.0f}, settings, INSERTKEY_NOFLAGS);
  const Array<float> times = {2.0f, 3.0f};
  const Array<float> values = {4.0f, 5.0f};

  action.layer_active_index = -1; /* One layer, none marked active: still the one place. */
  const int for_binding = stage(*bmain, *data, times, values).handle;
  const int for_publication = stage(*bmain, *data, times, values).handle;
  ASSERT_GT(for_binding, 0);
  ASSERT_GT(for_publication, 0);
  std::optional<BoundAction> binding = bound(*bmain, *data, for_binding);
  ASSERT_TRUE(binding.has_value());
  EXPECT_EQ(binding->curve, &curve) << "found in the first layer whatever the active index";

  animrig::Layer &bottom = *action.layer(0);
  animrig::Layer &top = action.layer_add("Top");
  action.layer_active_set(bottom);
  EXPECT_FALSE(bound(*bmain, *data, for_binding).has_value()) << "retired once layered";
  EXPECT_EQ(publish(*bmain, *data, for_publication), Published::Refused);
  Staged refused = stage(*bmain, *data, times, values);
  EXPECT_EQ(refused.handle, 0);
  EXPECT_EQ(refused.refusal, StageRefusal::DestinationLayer);
  EXPECT_EQ(own_curve_find(*data->adt), nullptr) << "no single destination";
  ASSERT_EQ(action.layers().size(), 2);
  const animrig::Channelbag *bag =
      bottom.strip(0)->data<animrig::StripKeyframeData>(action).channelbag_for_slot(
          data->adt->slot_handle);
  ASSERT_NE(bag, nullptr);
  EXPECT_EQ(bag->fcurve_find({"dof.focus_distance", 0}), &curve) << "the bottom curve is kept";
  EXPECT_EQ(curve.totvert, 2);
  EXPECT_EQ(curve.bezt[1].vec[1][0], 90.0f);
  EXPECT_TRUE(top.strips().is_empty()) << "nothing made on the other layer";
}

TEST_F(CameraAutofocusSampleTest, a_single_layer_that_does_not_play_as_keyed_is_refused)
{
  /* r41 MUST 1: one layer, but its keys would not play as keyed: muted, at zero influence, holding
   * two strips, or a strip offset in time or limited to some frames. Each is refused before
   * anything is staged, and a handle staged while it played is refused once it does not. The
   * static Focus Distance equals every staged value, so no comparison of values could catch it. */
  Camera *data = id_cast<Camera *>(camera->data);
  animrig::Action &action = give_action(*bmain, *data).wrap();
  FCurve &curve = own_curve_ensure(action, *action.slot_for_handle(data->adt->slot_handle));
  animrig::insert_vert_fcurve(
      &curve, {1.0f, 4.0f}, animrig::get_keyframe_settings(false), INSERTKEY_NOFLAGS);
  data->dof.focus_distance = 4.0f;
  const Array<float> times = {2.0f, 3.0f};
  const Array<float> values = {4.0f, 4.0f};
  animrig::Layer &layer = *action.layer(0);
  animrig::Strip &strip = *layer.strip(0);
  auto refused = [&](const char *what) {
    const Staged staged = stage(*bmain, *data, times, values);
    EXPECT_EQ(staged.handle, 0) << what;
    EXPECT_EQ(staged.refusal, StageRefusal::DestinationLayer) << what;
    EXPECT_EQ(own_curve_find(*data->adt), nullptr) << what;
  };
  /* Staged while it played, then muted: each consumer of a handle checks for itself (a fresh
   * handle each, since a refusal retires the handle it was given). */
  const int for_binding = stage(*bmain, *data, times, values).handle;
  const int for_evaluation = stage(*bmain, *data, times, values).handle;
  const int for_publication = stage(*bmain, *data, times, values).handle;
  ASSERT_GT(for_binding, 0);
  ASSERT_GT(for_evaluation, 0);
  ASSERT_GT(for_publication, 0);
  layer.layer_flags |= uint8_t(animrig::Layer::Flags::Mute);
  EXPECT_FALSE(bound(*bmain, *data, for_binding).has_value()) << "muted after staging";
  Array<float> played(2);
  EXPECT_FALSE(evaluate(*bmain, *data, for_evaluation, times, played)) << "muted after staging";
  EXPECT_EQ(publish(*bmain, *data, for_publication), Published::Refused) << "muted after staging";
  refused("muted");
  layer.layer_flags &= ~uint8_t(animrig::Layer::Flags::Mute);
  layer.influence = 0.0f;
  refused("zero influence");
  layer.influence = 0.5f; /* One layer above zero influence plays as keyed (evaluate_action). */
  const int partial = stage(*bmain, *data, times, values).handle;
  EXPECT_GT(partial, 0) << "partial influence, one layer";
  EXPECT_TRUE(discard(*data, partial));
  layer.influence = 1.0f;
  strip.frame_offset = 1.0f;
  refused("offset strip");
  strip.frame_offset = 0.0f;
  strip.frame_end = 50.0f;
  refused("limited strip");
  strip.frame_end = std::numeric_limits<float>::infinity();
  ASSERT_TRUE(strip.is_infinite());
  layer.strip_add(action, animrig::Strip::Type::Keyframe);
  refused("two strips");
  EXPECT_EQ(curve.totvert, 1) << "the curve kept its key throughout";
}

TEST_F(CameraAutofocusSampleTest, sampling_puts_back_what_it_made_and_the_active_index)
{
  /* r41 SHOULD 1/2: sampling a staged handle on an action with no layer makes a layer, strip,
   * channelbag and curve for the sample and removes them after; the action's raw active-layer
   * index (-1 here, "none") comes back as it was. */
  Camera *data = id_cast<Camera *>(camera->data);
  animrig::Action &action = give_action(*bmain, *data).wrap();
  action.layer_active_index = -1;
  const Array<float> times = {1.0f, 5.0f};
  const Array<float> values = {3.0f, 7.0f};
  const int handle = stage(*bmain, *data, times, values).handle;
  ASSERT_GT(handle, 0);
  std::optional<BoundAction> binding = bound(*bmain, *data, handle);
  ASSERT_TRUE(binding.has_value());
  EXPECT_EQ(binding->curve, nullptr);
  const Array<float> frames = {1.0f, 5.0f};
  Array<FocusSample> samples(2);
  ASSERT_EQ(sample(*bmain, *scene, *view_layer, *camera, frames, samples, &*binding).refusal,
            SampleRefusal::None);
  EXPECT_NEAR(samples[1].distance, 7.0f, 1e-4f) << "the staged keys were sampled";
  EXPECT_TRUE(action.layers().is_empty()) << "the sample's layer removed";
  EXPECT_EQ(action.layer_active_index, -1) << "the raw index as it was";
  EXPECT_TRUE(discard(*data, handle));
}

}  // namespace blender::bke::camera_autofocus::tests
