/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Angelo camera autofocus: sampling frames for Bake Autofocus in a temporary dependency graph
 * (BKE_camera_autofocus.hh, doc/angelo/camera_look.rst "Bake Autofocus").
 */

#include <cstring>
#include <optional>

#include "DNA_anim_types.h"
#include "DNA_camera_types.h"
#include "DNA_image_types.h"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_particle_types.h"
#include "DNA_pointcache_types.h"
#include "DNA_rigidbody_types.h"
#include "DNA_scene_types.h"

#include "DNA_ID.h"

#include "BLI_listbase.hh"
#include "BLI_listbase_iterator.hh"
#include "BLI_memory_utils.hh"
#include "BLI_set.hh"
#include "BLI_string.hh"
#include "BLI_vector.hh"

#include "ANIM_action.hh"
#include "BKE_angelo_stage_links.hh"

#include "BKE_anim_data.hh"
#include "BKE_camera.h"
#include "BKE_camera_autofocus.hh"
#include "BKE_global.hh"
#include "BKE_image.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_node_legacy_types.hh"
#include "BKE_node_runtime.hh"
#include "BKE_pointcache.h"
#include "BKE_scene.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"
#include "DEG_depsgraph_query.hh"

#include "SEQ_sequencer.hh"

namespace blender::bke::camera_autofocus {

/** Whether a node tree (or a group it uses) holds a simulation zone or a bake node: their caches
 * live on the modifier's runtime, shared with the scene. */
static bool tree_simulates(const bNodeTree *tree, Set<const bNodeTree *> &seen)
{
  if (tree == nullptr || !seen.add(tree)) {
    return false;
  }
  for (const bNode &node : tree->nodes) {
    if (ELEM(node.type_legacy, GEO_NODE_SIMULATION_OUTPUT, GEO_NODE_BAKE)) {
      return true;
    }
    if (node.is_group() && node.id != nullptr &&
        tree_simulates(reinterpret_cast<const bNodeTree *>(node.id), seen))
    {
      return true;
    }
  }
  return false;
}

/** Whether a particle system is static hair the sample may evaluate: hair without dynamics that
 * no animation can turn on (`hair_dynamics_animated`), with no particle edit state (hair
 * evaluation frees or flags the original's edit state). Every other particle system steps or
 * resets through caches and state it shares with the scene. */
static bool static_hair(const ParticleSystem &psys, const bool hair_dynamics_animated)
{
  return psys.part != nullptr && psys.part->type == PART_HAIR &&
         !(psys.flag & PSYS_HAIR_DYNAMICS) && !hair_dynamics_animated && psys.edit == nullptr &&
         (psys.pointcache == nullptr || psys.pointcache->edit == nullptr) &&
         /* Physics None and Keyed clear the shared cache whatever the type (psys_prepare_physics).
          */
         !ELEM(psys.part->phystype, PART_PHYS_NO, PART_PHYS_KEYED);
}

/** Whether any animation or driver of `id` writes a particle system's Hair Dynamics toggle (by
 * its RNA path, whatever the owner it reaches it through). */
static bool writes_hair_dynamics(ID &id)
{
  bool found = false;
  BKE_fcurves_id_cb(&id, [&](ID * /*owner*/, FCurve *fcurve) {
    if (fcurve->rna_path().find("use_hair_dynamics") != StringRef::not_found) {
      found = true;
    }
  });
  return found;
}

/** The refusal for a built, not yet evaluated graph, judged against every ID it holds. */
static SampleAdmission judge(Depsgraph &graph, Scene &scene, const Object &camera)
{
  bool camera_found = false, staged = false, hair_dynamics_animated = false;
  Vector<std::string> simulated, images;
  Vector<Object *> objects;
  const auto note = [&](const ID &id) {
    std::string name = id.name + 2;
    if (!simulated.contains(name)) {
      simulated.append(std::move(name));
    }
  };
  DEG_foreach_ID(&graph, [&](ID *id) {
    if (id == &camera.id) {
      camera_found = true;
    }
    hair_dynamics_animated = hair_dynamics_animated || writes_hair_dynamics(*id);
    if (GS(id->name) == ID_SCE) {
      const Scene &graph_scene = *reinterpret_cast<const Scene *>(id);
      staged = staged || BKE_angelo_is_stage_scene(graph_scene);
      /* A world with a collection, muted or not: Blender simulates it whenever the evaluated world
       * is unmuted (BKE_scene_check_rigidbody_active), which animation can do in the sampled
       * frames, and its cache is the scene's. A world without one never runs. */
      const RigidBodyWorld *world = graph_scene.rigidbody_world;
      if (world != nullptr && world->group != nullptr) {
        note(*id);
      }
    }
    else if (GS(id->name) == ID_OB) {
      objects.append(reinterpret_cast<Object *>(id));
    }
    else if (GS(id->name) == ID_IM) {
      Image &image = *reinterpret_cast<Image *>(id);
      if (BKE_image_is_dirty(&image) || !BKE_image_packed_layout_matches(&image)) {
        images.append(id->name + 2);
      }
    }
  });
  for (Object *object : objects) {
    for (const ModifierData &md : object->modifiers) {
      if (md.type == eModifierType_Nodes) {
        Set<const bNodeTree *> seen;
        if (tree_simulates(reinterpret_cast<const NodesModifierData &>(md).node_group, seen)) {
          note(object->id);
        }
      }
    }
    for (const ParticleSystem &psys : object->particlesystem) {
      if (psys.part != nullptr && !static_hair(psys, hair_dynamics_animated)) {
        note(object->id);
      }
    }
    /* Every point cache of the object itself (instances are their own IDs in the graph), baked
     * or not: reading a bake allocates its frame inventory and sets its range and state. */
    BKE_ptcache_foreach_object_cache(*object, scene, false, [&](PTCacheID &pid, ModifierData *) {
      if (pid.type == PTCACHE_TYPE_RIGIDBODY) {
        return true; /* The world's cache: judged with its scene above (it runs only with a
                        collection). */
      }
      const bool hair = pid.type == PTCACHE_TYPE_PARTICLES &&
                        static_hair(*static_cast<const ParticleSystem *>(pid.calldata),
                                    hair_dynamics_animated);
      if (pid.cache != nullptr && !hair) {
        note(object->id);
      }
      return true;
    });
  }
  if (!camera_found) {
    return {SampleRefusal::NotInLayer, {}};
  }
  if (staged) {
    return {SampleRefusal::Stage, {}};
  }
  if (!simulated.is_empty()) {
    return {SampleRefusal::Simulation, std::move(simulated)};
  }
  if (!images.is_empty()) {
    return {SampleRefusal::Image, std::move(images)};
  }
  return {};
}

/** The Sequencer's pending temporary frame of every scene a graph evaluates, held aside while
 * sampling: a Sequencer evaluation at another frame drops it, with the cached image it marks, on
 * the original scene (seq::eval_strips). */
class HeldSequencerFrames {
  Vector<std::pair<Editing *, std::optional<float>>> held_;

 public:
  void hold(Depsgraph &graph)
  {
    DEG_foreach_ID(&graph, [&](ID *id) {
      if (GS(id->name) != ID_SCE) {
        return;
      }
      Editing *editing = seq::editing_get(reinterpret_cast<Scene *>(id));
      if (editing == nullptr) {
        return;
      }
      for (const auto &item : held_) {
        if (item.first == editing) {
          return;
        }
      }
      held_.append({editing, editing->runtime->temporary_animation_frame});
      editing->runtime->temporary_animation_frame.reset();
    });
  }

  ~HeldSequencerFrames()
  {
    for (const auto &[editing, frame] : held_) {
      editing->runtime->temporary_animation_frame = frame;
    }
  }
};

/** Whether two image view lists name the same views and files, in order. */
static bool same_views(const ListBaseT<ImageView> &a, const ListBaseT<ImageView> &b)
{
  const ImageView *x = a.first(), *y = b.first();
  for (; x != nullptr && y != nullptr; x = x->next, y = y->next) {
    if (!STREQ(x->name, y->name) || !STREQ(x->filepath, y->filepath)) {
      return false;
    }
  }
  return x == nullptr && y == nullptr;
}

/** What a file saves of an image that reading one of its frames can change: its type, flags, views
 * (a multilayer EXR frame in a sequence turns the image into a multilayer one with that frame's
 * views) and the frame it last read. Images are not copied for evaluation, so a sample reads
 * them on the original. */
struct ImageState {
  Image *image;
  eImageType type;
  eImage_Flag flag;
  int lastframe;
  eImageFormat_ViewsFormat views_format;
  bool loaded;
  ListBaseT<ImageView> views = {nullptr, nullptr};

  explicit ImageState(Image &image)
      : image(&image),
        type(image.type),
        flag(image.flag),
        lastframe(image.lastframe),
        views_format(image.views_format),
        loaded(BKE_image_has_loaded_ibuf(&image))
  {
    BLI_duplicatelist(&views, &image.views);
  }

  /** Put back; an image whose saved description changed also drops the buffers read meanwhile
   * (runtime only: the next draw or render reads them again for the description put back), unless
   * it holds unsaved pixels, which are kept. */
  void restore()
  {
    image->lastframe = lastframe;
    /* First read while sampling, with Automatically Pack Resources held off: its buffers go, so
     * the next ordinary read loads it again and packs it, as it would have. */
    if (!loaded && (G.fileflags & G_FILE_AUTOPACK) && !BKE_image_has_packedfile(image) &&
        !BKE_image_is_dirty(image))
    {
      BKE_image_free_buffers(image);
    }
    if (image->type == type && image->flag == flag && image->views_format == views_format &&
        same_views(image->views, views))
    {
      views.free_no_destruct();
      return;
    }
    image->type = type;
    image->flag = flag;
    image->views_format = views_format;
    BKE_image_free_views(image);
    image->views = views;
    views = {nullptr, nullptr};
    if (!BKE_image_is_dirty(image)) {
      BKE_image_free_buffers(image);
    }
  }
};

/** The flags of every driver of the IDs a graph evaluates (a driver whose path fails to resolve
 * marks the original invalid, which the person's own graph would then skip), and what a file
 * saves of every image that reading a frame can change (#ImageState): put back after sampling. */
class HeldOriginalState {
  Vector<std::pair<ChannelDriver *, eDriver_Flags>> drivers_;
  Set<const ChannelDriver *> seen_;
  Vector<ImageState> images_;

 public:
  explicit HeldOriginalState(Main &bmain)
  {
    for (Image &image : bmain.images) {
      images_.append(ImageState(image));
    }
  }

  HeldOriginalState(const HeldOriginalState &) = delete;
  HeldOriginalState &operator=(const HeldOriginalState &) = delete;

  void hold(Depsgraph &graph)
  {
    DEG_foreach_ID(&graph, [&](ID *id) {
      AnimData *adt = BKE_animdata_from_id(id);
      if (adt == nullptr) {
        return;
      }
      for (FCurve &fcurve : adt->drivers) {
        if (fcurve.driver != nullptr && seen_.add(fcurve.driver)) {
          drivers_.append({fcurve.driver, eDriver_Flags(fcurve.driver->flag)});
        }
      }
    });
  }

  ~HeldOriginalState()
  {
    for (const auto &[driver, flag] : drivers_) {
      driver->flag = flag;
    }
    for (ImageState &state : images_) {
      state.restore();
    }
  }
};

/** The camera data sampled with staged keys in its own Focus Distance curve (#BoundAction), on the
 * original without tags, put back when this goes. */
class BoundCameraData {
  ID *id_ = nullptr;
  Camera *camera_ = nullptr;
  eCamera_DOF_Flag flag_ = eCamera_DOF_Flag(0);
  Object *focus_object_ = nullptr;
  FCurve *curve_ = nullptr;
  FCurve *staged_ = nullptr;
  /* What #make_own_curve made, removed by #remove_own_curve. */
  animrig::Action *own_ = nullptr;
  animrig::Channelbag *bag_ = nullptr;
  bool made_bag_ = false, made_strip_ = false, made_layer_ = false, made_curve_ = false;
  /* The action's raw active-layer index before #make_own_curve, put back after its layer goes. */
  int active_layer_index_ = -1;

  /** The camera's own action gets a Focus Distance curve in its assigned slot (Baklava's first
   * layer and keyframe strip, made if missing), no tag. */
  FCurve *make_own_curve()
  {
    AnimData *adt = BKE_animdata_from_id(id_);
    own_ = &adt->action->wrap();
    const animrig::Slot &slot = *own_->slot_for_handle(adt->slot_handle);
    /* As the publication makes them (bpy_extras.anim_utils.action_ensure_channelbag_for_slot): a
     * layer named "Layer", whatever the interface language, and a keyframe strip. */
    made_layer_ = own_->layers().is_empty();
    active_layer_index_ = own_->layer_active_index;
    if (made_layer_) {
      own_->layer_add("Layer");
    }
    made_strip_ = own_->layer(0)->strips().is_empty();
    if (made_strip_) {
      own_->layer(0)->strip_add(*own_, animrig::Strip::Type::Keyframe);
    }
    animrig::StripKeyframeData &data = own_->layer(0)->strip(0)->data<animrig::StripKeyframeData>(
        *own_);
    made_bag_ = data.channelbag_for_slot(slot) == nullptr;
    bag_ = &data.channelbag_for_slot_ensure(slot);
    /* Only called when #own_curve_find found none in this one place, so the curve is made here; a
     * curve already there is never taken for one this made (and never freed by #remove_own_curve). */
    made_curve_ = bag_->fcurve_find({"dof.focus_distance", 0}) == nullptr;
    BLI_assert(made_curve_);
    return &bag_->fcurve_ensure(nullptr, {"dof.focus_distance", 0});
  }

  void remove_own_curve()
  {
    if (own_ == nullptr) {
      return;
    }
    if (made_curve_) {
      bag_->fcurve_remove(*curve_);
    }
    animrig::Layer &layer = *own_->layer(0);
    if (made_bag_) {
      layer.strip(0)->data<animrig::StripKeyframeData>(*own_).channelbag_remove(*bag_);
    }
    if (made_layer_) {
      own_->layer_remove(layer);
      own_->layer_active_index = active_layer_index_;
    }
    else if (made_strip_) {
      layer.strip_remove(*own_, *layer.strip(0));
    }
  }

 public:
  BoundCameraData(const Object &camera, const BoundAction *bound)
  {
    if (bound == nullptr || bound->staged == nullptr || camera.data == nullptr) {
      return;
    }
    id_ = camera.data;
    camera_ = id_cast<Camera *>(camera.data);
    flag_ = eCamera_DOF_Flag(camera_->dof.flag);
    focus_object_ = camera_->dof.focus_object;
    camera_->dof.flag &= ~CAM_DOF_AUTOFOCUS;
    camera_->dof.focus_object = nullptr;
    staged_ = bound->staged;
    curve_ = bound->curve != nullptr ? bound->curve : make_own_curve();
    std::swap(curve_->bezt, staged_->bezt);
    std::swap(curve_->totvert, staged_->totvert);
  }

  ~BoundCameraData()
  {
    if (id_ == nullptr) {
      return;
    }
    camera_->dof.flag = flag_;
    camera_->dof.focus_object = focus_object_;
    std::swap(curve_->bezt, staged_->bezt);
    std::swap(curve_->totvert, staged_->totvert);
    remove_own_curve();
  }
};

static Depsgraph *build(Main &bmain, Scene &scene, ViewLayer &view_layer)
{
  BKE_view_layer_synced_ensure(bmain, &scene, &view_layer);
  Depsgraph *graph = DEG_graph_new(&bmain, &scene, &view_layer, DAG_EVAL_VIEWPORT);
  DEG_graph_build_from_view_layer(graph);
  return graph;
}

SampleAdmission admit(Main &bmain, Scene &scene, ViewLayer &view_layer, const Object &camera)
{
  Depsgraph *graph = build(bmain, scene, view_layer);
  BLI_SCOPED_DEFER([&]() { DEG_graph_free(graph); });
  return judge(*graph, scene, camera);
}

SampleAdmission sample(Main &bmain,
                       Scene &scene,
                       ViewLayer &view_layer,
                       const Object &camera,
                       const Span<float> frames,
                       MutableSpan<FocusSample> r_samples,
                       const BoundAction *bound)
{
  BLI_assert(frames.size() == r_samples.size());
  /* Before the graph is built: the graph is built from, and copies, the bound state. */
  BoundCameraData bound_data(camera, bound);
  /* A graph of its own, as a render's is: not the active one, so evaluation writes nothing back to
   * original data (animation write-back is for the active graph only). As a render does for each
   * frame (RE_engine_frame_set), the scene's own frame and marker camera are set to the sample's
   * before evaluating: time-dependent evaluation (Build, Scene Time, constraints that follow the
   * scene camera) reads the input scene. Nothing evaluates the active graph meanwhile, and
   * everything the samples touch on the scene is put back before returning, so the person's scene
   * ends exactly as it was. The autofocus pass runs after each evaluation, as in any graph that
   * holds a camera asking for it. */
  Depsgraph *graph = build(bmain, scene, view_layer);
  BLI_SCOPED_DEFER([&]() { DEG_graph_free(graph); });
  SampleAdmission admission = judge(*graph, scene, camera);
  if (admission.refusal != SampleRefusal::None) {
    return admission;
  }

  const int cfra = scene.r.cfra;
  const float subframe = scene.r.subframe;
  Object *scene_camera = scene.camera;
  const unsigned int recalc = scene.id.recalc;
  /* Destroyed before the graph is freed, after the scene's own values below are put back. */
  HeldSequencerFrames sequencer_frames;
  sequencer_frames.hold(*graph);
  HeldOriginalState original_state(bmain);
  /* A first read of an image would pack it into the file under Automatically Pack Resources (and
   * drop its autosave copy): off while sampling, the person's setting put back after. */
  const int fileflags = G.fileflags;
  G.fileflags &= ~G_FILE_AUTOPACK;
  BLI_SCOPED_DEFER([&]() { G.fileflags = fileflags; });
  original_state.hold(*graph);
  BLI_SCOPED_DEFER([&]() {
    scene.r.cfra = cfra;
    scene.r.subframe = subframe;
    scene.camera = scene_camera;
    scene.id.recalc = recalc;
  });

  Vector<FocusSample> samples(frames.size());
  for (const int i : frames.index_range()) {
    BKE_scene_frame_set(&scene, frames[i]);
    /* Playback switches the scene camera at markers before evaluating (ED_update_for_newframe). */
    Object *marked = BKE_scene_camera_switch_find(&scene, int(BKE_scene_ctime_get(&scene)));
    if (marked != nullptr && marked != scene.camera) {
      scene.camera = marked;
      DEG_graph_tag_relations_update(graph);
      DEG_graph_relations_update(graph);
      /* The rebuilt graph is judged again, and its scenes' Sequencer frames held too. */
      admission = judge(*graph, scene, camera);
      if (admission.refusal != SampleRefusal::None) {
        return admission;
      }
      sequencer_frames.hold(*graph);
      original_state.hold(*graph);
      /* This graph only: the original scene's own recalculation state is not touched. */
      DEG_id_tag_update_for_side_effect_request(
          graph, &scene.id, ID_RECALC_SYNC_TO_EVAL | ID_RECALC_PARAMETERS);
    }
    /* The full frame, sub-frame included, as Blender's frame change passes it: the evaluated
     * scene takes its frame and sub-frame from it (the Build modifier and drivers of the scene's
     * frame read it). */
    DEG_evaluate_on_framechange(graph, BKE_scene_frame_get(&scene));
    const Object *camera_eval = DEG_get_evaluated(graph, &camera);
    if (camera_eval == &camera || camera_eval->type != OB_CAMERA || camera_eval->data == nullptr) {
      return {SampleRefusal::NotInLayer, {}};
    }
    const Camera *data_eval = id_cast<const Camera *>(camera_eval->data);
    samples[i].distance = BKE_camera_object_dof_distance(camera_eval);
    samples[i].following = (data_eval->dof.flag & CAM_DOF_AUTOFOCUS) != 0;
    samples[i].rack_time = data_eval->dof.autofocus_rack_time;
    samples[i].time = DEG_get_ctime(graph);
    samples[i].scene_frame = BKE_scene_frame_get(DEG_get_evaluated_scene(graph));
  }
  r_samples.copy_from(samples);
  return {};
}

}  // namespace blender::bke::camera_autofocus
