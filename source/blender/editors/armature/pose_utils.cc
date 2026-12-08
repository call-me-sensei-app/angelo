/* SPDX-FileCopyrightText: 2009 Blender Authors, Joshua Leung.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edarmature
 */

#include <variant>

#include <fmt/format.h>

#include "MEM_guardedalloc.h"

#include "BLI_listbase.hh"
#include "BLI_map.hh"
#include "BLI_math_rotation_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_set.hh"
#include "BLI_string.hh"
#include "BLI_vector.hh"

#include "DNA_anim_types.h"
#include "DNA_armature_types.h"
#include "DNA_object_types.h"

#include "BKE_action.hh"
#include "BKE_anim_data.hh"
#include "BKE_idprop.hh"
#include "BKE_layer.hh"
#include "BKE_object.hh"

#include "BKE_context.hh"

#include "DEG_depsgraph.hh"

#include "RNA_access.hh"
#include "RNA_path.hh"
#include "RNA_prototypes.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_anim_api.hh"
#include "ED_anim_transformable.hh"
#include "ED_armature.hh"
#include "ED_keyframing.hh"
#include "ED_object.hh"

#include "ANIM_action.hh"
#include "ANIM_action_iterators.hh"
#include "ANIM_action_layers.hh"
#include "ANIM_keyframing.hh"
#include "ANIM_keyingsets.hh"
#include "ANIM_pose.hh"
#include "ANIM_rna.hh"

#include "armature_intern.hh"

namespace blender {

/* *********************************************** */
/* Contents of this File:
 *
 * This file contains methods shared between Pose Slide and Pose Lib;
 * primarily the functions in question concern Animato <-> Pose
 * convenience functions, such as applying/getting pose values
 * and/or inserting keyframes for these.
 */
/* *********************************************** */
/* FCurves <-> PoseChannels Links */

/* Angelo: exact B-Bone properties snapshotted and slid by pose-slide (`pchan_to_slide_subject`).
 * Matching only these avoids admitting unrelated add-on properties sharing the `bbone_` prefix
 * (e.g. a registered `bbone_settings` PointerProperty group). */
constexpr const char *POSE_SLIDE_BBONE_PROPERTIES[] = {
    "bbone_rollin",
    "bbone_rollout",
    "bbone_curveinx",
    "bbone_curveoutx",
    "bbone_curveinz",
    "bbone_curveoutz",
    "bbone_easein",
    "bbone_easeout",
    "bbone_scalein",
    "bbone_scaleout",
};

enum class SlideSubjectMode {
  /** Pose sliding (Breakdown, Push, Relax, Blend to Neighbor, Blend with Rest):
   * retains only curves targeting properties snapshotted and slid by pose-slide.
   * Known limit: Breakdown doesn't slide add-on scalar/vector properties; key them directly. */
  SLIDE,
  /** Pose Propagate: copies F-Curves directly without pose-slide snapshots, so retains valid
   * active candidate channels on evaluated layers (including active add-on/nested paths) while
   * rejecting muted/non-soloed/zero-influence layers and muted, disabled, empty, or malformed
   * curves write-free. */
  PROPAGATE,
};

/**
 * Angelo: whether the first member segment of `parsed` (after `base_item_count`) names a
 * registered runtime add-on property on `ptr` (e.g. `bbone_settings`, `bbone_gain`, or
 * `qa_settings`), excluding built-in DNA properties such as `constraints`. Strictly write-free.
 */
static bool pose_member_path_is_runtime_addon_property(PointerRNA &ptr,
                                                       const ParsedRNAPathRef parsed,
                                                       const int64_t base_item_count)
{
  if (parsed.size() <= base_item_count) {
    return false;
  }
  const auto *first_member = std::get_if<rna_path::Member>(&parsed[base_item_count]);
  if (first_member == nullptr) {
    return false;
  }
  PropertyRNA *first_prop = RNA_struct_find_property(&ptr, first_member->identifier);
  return first_prop != nullptr && !RNA_property_is_idprop(first_prop) &&
         RNA_property_is_runtime(first_prop);
}

/**
 * Fills the `r_curves` vector with curves used by the given `ptr`.
 * The returned flags indicate which properties are animated.
 * Angelo: `r_rejected` (optional) counts recognized candidate curves left out (malformed target,
 * out-of-range array index, filtered non-slide add-on/nested paths in SLIDE mode, or curves on
 * unevaluated layers / muted, disabled, empty, or malformed curves in PROPAGATE mode) so an
 * explicit selection does not fall back to unselected visible bones.
 */
static eAction_TransformFlags get_item_transform_flags_and_fcurves(
    ID &id,
    PointerRNA &ptr,
    Vector<FCurve *> &r_curves,
    const SlideSubjectMode mode = SlideSubjectMode::SLIDE,
    int *r_rejected = nullptr,
    Vector<FCurve *> *r_propagate_extra_curves = nullptr,
    const Set<const animrig::Layer *> *playable_layers = nullptr)
{
  AnimData *adt = BKE_animdata_from_id(&id);
  if (!adt || !adt->action) {
    return eAction_TransformFlags(0);
  }
  animrig::Action &action = adt->action->wrap();

  short flags = 0;

  /* Get the basic path to the properties of interest. */
  const std::optional<std::string> path_to_struct = RNA_path_from_ID_to_struct(&ptr);
  StringRef base_path;
  int64_t base_item_count = 0;
  if (RNA_struct_is_ID(ptr.type)) {
    base_path = "";
  }
  else {
    if (!path_to_struct.has_value()) {
      BLI_assert_unreachable();
      return eAction_TransformFlags(0);
    }
    base_path = path_to_struct.value();
    const std::optional<ParsedRNAPath<>> parsed_base = ParsedRNAPath<>::from_string(
        path_to_struct.value());
    if (!parsed_base.has_value()) {
      BLI_assert_unreachable();
      return eAction_TransformFlags(0);
    }
    base_item_count = parsed_base->items.size();
  }

  auto visit_fcurve = [&](const bool layer_playable, FCurve &fcurve) {
    const StringRefNull fcurve_path = fcurve.rna_path();
    if (!base_path.is_empty() && !fcurve_path.startswith(base_path)) {
      return;
    }
    StringRef property_name;
    bool is_member_path = false;
    bool is_bracket_path = false;
    if (base_path.is_empty()) {
      property_name = fcurve_path;
      is_bracket_path = property_name.startswith("[\"");
      is_member_path = !is_bracket_path;
    }
    else {
      /* Normal properties are separated by a dot, custom properties don't have that. */
      const char sep = fcurve_path[base_path.size()];
      if (sep == '.') {
        property_name = fcurve_path.substr(base_path.size() + 1);
        is_member_path = true;
      }
      else if (sep == '[') {
        property_name = fcurve_path.substr(base_path.size());
        is_bracket_path = property_name.startswith("[\"");
      }
      else {
        return;
      }
    }

    const ParsedRNAPathRef parsed = fcurve.rna_path_parsed();

    if (mode == SlideSubjectMode::PROPAGATE) {
      /* Angelo: Propagate writes F-Curves directly without pose-slide snapshots, so retain valid
       * active channels on evaluated layers (including active add-on `bbone_*` / runtime
       * properties and nested custom paths) while rejecting unevaluated layers and muted,
       * disabled, empty, or malformed curves write-free. Newly admitted non-`bbone_` runtime
       * add-on channels go into `r_propagate_extra_curves` so they receive propagated values
       * without participating in target-frame discovery (keeping target frames strictly base). */
      short candidate_flag = 0;
      bool is_base_target_curve = false;
      if (is_member_path) {
        if (property_name == "location") {
          candidate_flag = ACT_TRANS_LOC;
          is_base_target_curve = true;
        }
        else if (property_name == "scale") {
          candidate_flag = ACT_TRANS_SCALE;
          is_base_target_curve = true;
        }
        else if (ELEM(property_name,
                      "rotation_euler",
                      "rotation_quaternion",
                      "rotation_axis_angle"))
        {
          candidate_flag = ACT_TRANS_ROT;
          is_base_target_curve = true;
        }
        else if (property_name.startswith("bbone_")) {
          candidate_flag = ACT_TRANS_BBONE;
          is_base_target_curve = true;
        }
        else if (pose_member_path_is_runtime_addon_property(ptr, parsed, base_item_count)) {
          candidate_flag = ACT_TRANS_PROP;
        }
      }
      else if (is_bracket_path) {
        candidate_flag = ACT_TRANS_PROP;
        is_base_target_curve = true;
      }
      if (candidate_flag == 0) {
        return;
      }

      if (!layer_playable || !animrig::pose_fcurve_is_evaluatable(fcurve) ||
          parsed.size() <= base_item_count ||
          !animrig::rna_path_writes_component_write_free(
              ptr, parsed.drop_front(base_item_count), fcurve.array_index))
      {
        if (r_rejected) {
          (*r_rejected)++;
        }
        return;
      }

      flags |= candidate_flag;
      if (is_base_target_curve || r_propagate_extra_curves == nullptr) {
        r_curves.append(&fcurve);
      }
      else {
        r_propagate_extra_curves->append(&fcurve);
      }
      return;
    }

    /* Angelo: SLIDE mode classifies slide-candidate paths using the exact properties pose-slide
     * snapshots and resolves them write-free directly on `ptr` so PointerProperty groups are never
     * allocated during lookup. Known limit: Breakdown doesn't slide add-on scalar/vector
     * properties; key them directly. Excluded add-on/nested paths stay out of `r_curves` while
     * incrementing `r_rejected` so selection is preserved; unrelated built-in paths (e.g.
     * constraint influence) return without incrementing `r_rejected`. */
    short candidate_flag = 0;
    PropertyRNA *prop = nullptr;
    if (is_member_path) {
      const char *member_name = nullptr;
      if (property_name == "location") {
        candidate_flag = ACT_TRANS_LOC;
        member_name = "location";
      }
      else if (property_name == "scale") {
        candidate_flag = ACT_TRANS_SCALE;
        member_name = "scale";
      }
      else if (property_name == "rotation_euler") {
        candidate_flag = ACT_TRANS_ROT;
        member_name = "rotation_euler";
      }
      else if (property_name == "rotation_quaternion") {
        candidate_flag = ACT_TRANS_ROT;
        member_name = "rotation_quaternion";
      }
      else if (property_name == "rotation_axis_angle") {
        candidate_flag = ACT_TRANS_ROT;
        member_name = "rotation_axis_angle";
      }
      else if (ptr.type == RNA_PoseBone) {
        for (const char *bbone_name : POSE_SLIDE_BBONE_PROPERTIES) {
          if (property_name == bbone_name) {
            candidate_flag = ACT_TRANS_BBONE;
            member_name = bbone_name;
            break;
          }
        }
      }
      if (candidate_flag == 0) {
        if (property_name.startswith("bbone_") ||
            pose_member_path_is_runtime_addon_property(ptr, parsed, base_item_count))
        {
          if (r_rejected) {
            (*r_rejected)++;
          }
        }
        return;
      }
      prop = RNA_struct_find_property(&ptr, member_name);
    }
    else if (is_bracket_path) {
      /* Direct custom properties on `ptr` only; nested paths (e.g. `["target"].settings.gain`)
       * are not snapshotted or slid by pose-slide and must not traverse PointerProperties, but
       * still increment `r_rejected` so selection is preserved. */
      if (parsed.size() > base_item_count + 1) {
        if (r_rejected) {
          (*r_rejected)++;
        }
        return;
      }
      candidate_flag = ACT_TRANS_PROP;
      if (parsed.size() == base_item_count + 1) {
        if (const auto *lookup_key = std::get_if<rna_path::LookupKey>(&parsed[base_item_count])) {
          IDProperty *group = RNA_struct_idprops(&ptr, false);
          if (group != nullptr) {
            prop = reinterpret_cast<PropertyRNA *>(
                IDP_GetPropertyFromGroup(group, lookup_key->key.c_str()));
          }
        }
      }
    }
    else {
      return;
    }

    /* Angelo: only a curve that writes a component of its target property counts. Rejected
     * slide-candidate curves (missing target such as a deleted custom property, non-animatable
     * property, or out-of-range array index) increment `r_rejected` so an explicit selection whose
     * candidates all fail validation does not fall back to unselected visible bones. */
    if (!animrig::rna_property_writes_component(ptr, prop, fcurve.array_index)) {
      if (r_rejected) {
        (*r_rejected)++;
      }
      return;
    }

    flags |= candidate_flag;
    r_curves.append(&fcurve);
  };

  if (mode == SlideSubjectMode::PROPAGATE) {
    for (animrig::Layer *layer : action.layers()) {
      const bool layer_playable = playable_layers != nullptr ?
                                      playable_layers->contains(layer) :
                                      (animrig::layer_is_evaluated(action, *layer) &&
                                       layer->influence > 0.0f);
      for (animrig::Strip *strip : layer->strips()) {
        if (strip->type() != animrig::Strip::Type::Keyframe) {
          continue;
        }
        for (animrig::Channelbag *bag :
             strip->data<animrig::StripKeyframeData>(action).channelbags())
        {
          if (bag->slot_handle != adt->slot_handle) {
            continue;
          }
          for (FCurve *fcu : bag->fcurves()) {
            BLI_assert(fcu != nullptr);
            visit_fcurve(layer_playable, *fcu);
          }
        }
      }
    }
  }
  else {
    animrig::foreach_fcurve_in_action_slot(
        action, adt->slot_handle, [&](FCurve &fcurve) { visit_fcurve(true, fcurve); });
  }

  /* return flags found */
  return eAction_TransformFlags(flags);
}
/**
 * Stores a `PropertySnapshot` of the property with the given `property_name` in the given Vector.
 * If the property does not exist in the `ptr` the function doesn't do anything. Also the property
 * has to be supported by `ed::rna_property_get_as_float`.
 */
static void store_property_snapshot(PointerRNA &ptr,
                                    const StringRef property_name,
                                    Vector<PropertySnapshot> &snapshots)
{

  PropertyRNA *prop = RNA_struct_find_property(&ptr, property_name.data());
  if (!prop) {
    return;
  }
  Array<float> property_values = animrig::rna_property_get_as_float(ptr, *prop);
  if (property_values.size() == 0) {
    /* Unsupported property type. */
    return;
  }
  snapshots.append({prop, std::move(property_values)});
}

static void store_starting_transform(SlideSubject &slide_subject,
                                     ed::AnimTransformable &transformable)
{
  slide_subject.old_loc = transformable.get_property(
      ed::AnimTransformable::PropertyType::LOCATION);
  slide_subject.old_rot = transformable.get_rotation();
  slide_subject.old_scale = transformable.get_property(ed::AnimTransformable::PropertyType::SCALE);
}

/**
 * `id_properties` and `system_properties` can be a nullptr and are skipped if they are.
 * Angelo: snapshot only properties with a matching eligible F-Curve in `slide_subject.fcurves` so
 * unkeyed controls (e.g. an unkeyed `bone["ik_fk"]` or stored add-on properties) are neither
 * snapshotted nor passed to `slide_subjects_autokey`. Breakdown doesn't slide add-on scalar/vector
 * properties; key them directly.
 */
static void store_id_properties(SlideSubject &slide_subject,
                                PointerRNA &ptr,
                                IDProperty *id_properties,
                                IDProperty *system_properties)
{
  Set<StringRef> animated_paths;
  for (const FCurve *fcu : slide_subject.fcurves) {
    animated_paths.add(fcu->rna_path());
  }

  auto store_if_animated = [&](PropertyRNA *prop, Vector<PropertySnapshot> &snapshots) {
    if (prop == nullptr) {
      return;
    }
    const std::optional<std::string> path = RNA_path_from_ID_to_property(&ptr, prop);
    if (!path.has_value() || !animated_paths.contains(*path)) {
      return;
    }
    Array<float> property_values = animrig::rna_property_get_as_float(ptr, *prop);
    if (property_values.is_empty()) {
      /* Unsupported property type. */
      return;
    }
    snapshots.append({prop, std::move(property_values)});
  };

  if (id_properties) {
    for (const IDProperty &id_prop : id_properties->data.group) {
      char name_escaped[MAX_IDPROP_NAME * 2];
      BLI_str_escape(name_escaped, id_prop.name, sizeof(name_escaped));
      std::string property_name_with_brackets = fmt::format("[\"{}\"]", name_escaped);
      PropertyRNA *prop = RNA_struct_find_property(&ptr, property_name_with_brackets.c_str());
      store_if_animated(prop, slide_subject.properties);
    }
  }
  if (system_properties) {
    for (const IDProperty &id_prop : system_properties->data.group) {
      PropertyRNA *prop = RNA_struct_find_property(&ptr, id_prop.name);
      if (prop == nullptr || RNA_property_is_idprop(prop) || !RNA_property_is_runtime(prop)) {
        continue;
      }
      store_if_animated(prop, slide_subject.system_properties);
    }
  }
}

/* helper for slide_subjects_get() -> get the relevant F-Curves per PoseChannel.
 * Angelo: returns whether the bone has curves of its own, valid or not (`r_rejected`). */
static bool pchan_to_slide_subject(ListBaseT<SlideSubject> &slide_subjects,
                                   Object &ob,
                                   bPoseChannel &pchan,
                                   const SlideSubjectMode mode,
                                   const Set<const animrig::Layer *> *playable_layers = nullptr)
{
  PointerRNA bone_ptr = RNA_pointer_create_discrete(&ob.id, RNA_PoseBone, &pchan);
  Vector<FCurve *> curves;
  Vector<FCurve *> propagate_extra_curves;
  int rejected = 0;
  const eAction_TransformFlags transFlags = get_item_transform_flags_and_fcurves(
      ob.id,
      bone_ptr,
      curves,
      mode,
      &rejected,
      mode == SlideSubjectMode::PROPAGATE ? &propagate_extra_curves : nullptr,
      playable_layers);

  if (curves.is_empty() && propagate_extra_curves.is_empty()) {
    return rejected > 0;
  }

  SlideSubject *slide_subject = MEM_new<SlideSubject>("SlideSubject");
  BLI_addtail(&slide_subjects, slide_subject);
  slide_subject->fcurves = std::move(curves);
  slide_subject->propagate_extra_fcurves = std::move(propagate_extra_curves);

  ed::AnimTransformable *transformable = MEM_new<ed::AnimTransformable>(
      "transformable_pose_bone", ob, pchan);
  slide_subject->transformable = transformable;

  /* Set pchan's transform flags. */
  slide_subject->transform_flag = transFlags;
  slide_subject->ptr = bone_ptr;

  if (mode == SlideSubjectMode::SLIDE) {
    store_starting_transform(*slide_subject, *transformable);

    if (transFlags & ACT_TRANS_BBONE) {
      for (const char *bbone_name : POSE_SLIDE_BBONE_PROPERTIES) {
        store_property_snapshot(bone_ptr, bbone_name, slide_subject->additional_properties);
      }
    }

    /* Make copy of custom properties. */
    if (transFlags & ACT_TRANS_PROP) {
      store_id_properties(*slide_subject, bone_ptr, pchan.prop, pchan.system_properties);
    }
  }
  return true;
}

static Object *animated_armature_ob_get(Object *ob_)
{
  Object *ob = BKE_object_pose_armature_get(ob_);
  if (!ELEM(nullptr, ob, ob->data, ob->adt, ob->adt->action)) {
    return ob;
  }
  return nullptr;
}

static const Set<const animrig::Layer *> *get_propagate_playable_layers(
    const SlideSubjectMode mode,
    bAction *action_dna,
    Map<const animrig::Action *, Set<const animrig::Layer *>> &cache)
{
  if (mode != SlideSubjectMode::PROPAGATE || action_dna == nullptr) {
    return nullptr;
  }
  animrig::Action &action = action_dna->wrap();
  return &cache.lookup_or_add_cb(&action, [&]() {
    Set<const animrig::Layer *> playable;
    for (animrig::Layer *layer : animrig::evaluated_layers(action)) {
      if (layer->influence > 0.0f) {
        playable.add(layer);
      }
    }
    return playable;
  });
}

static void get_pose_bones_for_slide(bContext *C,
                                     ListBaseT<SlideSubject> &slide_subjects,
                                     const SlideSubjectMode mode)
{
  /* For each Pose-Channel which gets affected, get the F-Curves for that channel
   * and set the relevant transform flags... */
  Object *prev_ob, *ob_pose_armature;

  prev_ob = nullptr;
  ob_pose_armature = nullptr;
  /* Used to avoid duplicates when using mirroring. */
  Set<bPoseChannel *> inserted_bones;
  /* Angelo: compute layer playback eligibility once per Action in Propagate mode only. */
  Map<const animrig::Action *, Set<const animrig::Layer *>> playable_layers_by_action;
  const Set<const animrig::Layer *> *playable_layers = nullptr;
  /* Angelo: whether a selected bone has curves of its own (valid or not). The fallback to every visible bone is for
   * a selection without animation; a selection whose curves are all malformed or filtered keeps its explicit selection
   * (else Breakdown would move/Auto Key, and Propagate overwrite, bones the artist did not select). */
  bool selection_has_curves = false;
  CTX_DATA_BEGIN_WITH_ID (C, bPoseChannel *, pchan, selected_pose_bones, Object *, ob) {
    BLI_assert(pchan != nullptr);
    if (ob != prev_ob) {
      prev_ob = ob;
      ob_pose_armature = animated_armature_ob_get(ob);
      playable_layers = (ob_pose_armature != nullptr && ob_pose_armature->adt != nullptr) ?
                            get_propagate_playable_layers(
                                mode, ob_pose_armature->adt->action, playable_layers_by_action) :
                            nullptr;
    }

    if (ob_pose_armature == nullptr) {
      continue;
    }
    if (!ob_pose_armature->adt || !ob_pose_armature->adt->action) {
      /* No action means no FCurves. */
      continue;
    }

    if (!inserted_bones.add(pchan)) {
      continue;
    }
    selection_has_curves |= pchan_to_slide_subject(
        slide_subjects, *ob_pose_armature, *pchan, mode, playable_layers);

    if (ob_pose_armature->pose->flag & POSE_MIRROR_EDIT) {
      bPoseChannel *pchan_mirror = BKE_pose_channel_get_mirrored(ob->pose, pchan->name);
      if (pchan_mirror && inserted_bones.add(pchan_mirror)) {
        selection_has_curves |= pchan_to_slide_subject(
            slide_subjects, *ob_pose_armature, *pchan_mirror, mode, playable_layers);
      }
    }
  }
  CTX_DATA_END;

  /* If no PoseChannels were found, try a second pass, doing visible ones instead.
   * i.e. if nothing selected, do whole pose.
   */
  if (slide_subjects.is_empty() && !selection_has_curves) {
    prev_ob = nullptr;
    ob_pose_armature = nullptr;
    playable_layers = nullptr;
    CTX_DATA_BEGIN_WITH_ID (C, bPoseChannel *, pchan, visible_pose_bones, Object *, ob) {
      BLI_assert(pchan != nullptr);
      if (ob != prev_ob) {
        prev_ob = ob;
        ob_pose_armature = animated_armature_ob_get(ob);
        playable_layers = (ob_pose_armature != nullptr && ob_pose_armature->adt != nullptr) ?
                              get_propagate_playable_layers(
                                  mode, ob_pose_armature->adt->action, playable_layers_by_action) :
                              nullptr;
      }

      if (ob_pose_armature == nullptr) {
        continue;
      }
      if (!ob_pose_armature->adt || !ob_pose_armature->adt->action) {
        /* No action means no FCurves. */
        continue;
      }

      pchan_to_slide_subject(slide_subjects, *ob_pose_armature, *pchan, mode, playable_layers);
    }
    CTX_DATA_END;
  }
}

static void get_objects_for_slide(bContext *C, ListBaseT<SlideSubject> &slider_data)
{
  CTX_DATA_BEGIN (C, Object *, ob, selected_objects) {
    PointerRNA object_ptr = RNA_pointer_create_discrete(&ob->id, RNA_Object, ob);

    Vector<FCurve *> curves;
    const eAction_TransformFlags transFlags = get_item_transform_flags_and_fcurves(
        ob->id, object_ptr, curves, SlideSubjectMode::SLIDE);

    if (!transFlags) {
      continue;
    }

    SlideSubject *slide_subject = MEM_new<SlideSubject>("TransformableFCurveLink");
    BLI_addtail(&slider_data, slide_subject);
    slide_subject->fcurves = curves;

    ed::AnimTransformable *transformable = MEM_new<ed::AnimTransformable>("transformable_object",
                                                                          *ob);
    slide_subject->transformable = transformable;
    slide_subject->transform_flag = transFlags;

    store_starting_transform(*slide_subject, *transformable);
    slide_subject->ptr = object_ptr;

    if (transFlags & ACT_TRANS_PROP) {
      store_id_properties(*slide_subject, object_ptr, ob->id.properties, ob->id.system_properties);
    }
  }
  CTX_DATA_END;
}

void slide_subjects_get(bContext *C, ListBaseT<SlideSubject> *r_transformable_list)
{
  BLI_assert(r_transformable_list != nullptr);
  const eContextObjectMode mode = CTX_data_mode_enum(C);
  switch (mode) {
    case CTX_MODE_POSE:
    case CTX_MODE_PAINT_WEIGHT:
      get_pose_bones_for_slide(C, *r_transformable_list, SlideSubjectMode::SLIDE);
      break;
    case CTX_MODE_OBJECT:
      get_objects_for_slide(C, *r_transformable_list);
      break;

    default:
      /* Not implemented. */
      BLI_assert_unreachable();
      break;
  }
}

void pose_propagate_subjects_get(bContext *C, ListBaseT<SlideSubject> *r_transformable_list)
{
  BLI_assert(r_transformable_list != nullptr);
  get_pose_bones_for_slide(C, *r_transformable_list, SlideSubjectMode::PROPAGATE);
}

void slide_subjects_free(ListBaseT<SlideSubject> *slide_subjects)
{
  SlideSubject *slide_subject, *pfln = nullptr;

  /* free the temp pchan links and their data */
  for (slide_subject = slide_subjects->first(); slide_subject; slide_subject = pfln) {
    pfln = slide_subject->next;

    MEM_delete(slide_subject->transformable);

    /* We cannot use BLI_freelinkN because that casts the SlideSubject to a C-style
     * struct causing MEM_delete to do a C-style delete and not deallocate the Vector. */
    BLI_remlink(slide_subjects, slide_subject);
    MEM_delete(slide_subject);
  }
}

/* ------------------------- */

void slide_subjects_refresh(bContext *C, const SlideSubject &slide_subject)
{
  ID *id = slide_subject.ptr.owner_id;
  DEG_id_tag_update(id, ID_RECALC_GEOMETRY);
  DEG_id_tag_update(id, ID_RECALC_TRANSFORM);
  switch (slide_subject.transformable->type()) {
    case ed::AnimTransformable::Type::POSE_BONE:
      WM_event_add_notifier(C, NC_OBJECT | ND_POSE, id_cast<Object *>(id));
      break;
    case ed::AnimTransformable::Type::OBJECT:
      WM_event_add_notifier(C, NC_OBJECT | ND_TRANSFORM, id_cast<Object *>(id));
      break;
  }

  AnimData *adt = BKE_animdata_from_id(id);
  if (adt && adt->action) {
    DEG_id_tag_update(&adt->action->id, ID_RECALC_ANIMATION_NO_FLUSH);
  }
}

void slide_subjects_reset(ListBaseT<SlideSubject> *slide_subjects)
{
  /* Iterate over each transformable affected, restoring all channels to their original values. */
  for (SlideSubject &slide_subject : *slide_subjects) {
    ed::AnimTransformable *transformable = slide_subject.transformable;

    /* just copy all the values over regardless of whether they changed or not */
    transformable->set_property(ed::AnimTransformable::PropertyType::LOCATION,
                                slide_subject.old_loc,
                                ed::AXIS_MUTABLE_ALL);
    transformable->set_rotation(slide_subject.old_rot);
    transformable->set_property(
        ed::AnimTransformable::PropertyType::SCALE, slide_subject.old_scale, ed::AXIS_MUTABLE_ALL);

    for (PropertySnapshot &extra_prop : slide_subject.additional_properties) {
      animrig::rna_property_set_as_float(
          slide_subject.ptr, *extra_prop.property, extra_prop.values);
    }

    for (PropertySnapshot &custom_prop : slide_subject.properties) {
      animrig::rna_property_set_as_float(
          slide_subject.ptr, *custom_prop.property, custom_prop.values);
    }
    for (PropertySnapshot &custom_prop : slide_subject.system_properties) {
      animrig::rna_property_set_as_float(
          slide_subject.ptr, *custom_prop.property, custom_prop.values);
    }
  }
}

void slide_subjects_autokey(bContext *C,
                            Scene *scene,
                            const ListBaseT<SlideSubject> *slide_subjects)
{
  bool anything_to_key = false;
  for (SlideSubject &slide_subject : *slide_subjects) {
    if (!animrig::autokeyframe_cfra_can_key(scene, slide_subject.ptr.owner_id)) {
      continue;
    }
    anything_to_key = true;
    break;
  }
  /* If there is nothing to key, return before deselecting any keys. */
  if (!anything_to_key) {
    return;
  }

  ANIM_deselect_keys_in_animation_editors(C);

  /* Insert keyframes as necessary if auto-key-framing. */
  for (SlideSubject &slide_subject : *slide_subjects) {
    PointerRNA &ptr = slide_subject.ptr;
    if (!animrig::autokeyframe_cfra_can_key(scene, slide_subject.ptr.owner_id)) {
      continue;
    }

    Vector<RNAPath> paths;
    /* The transform flags tell us which properties have keys. Properties without keys cannot pose
     * slide, so should not be auto keyed. */
    if (slide_subject.transform_flag & ACT_TRANS_LOC) {
      paths.append({"location"});
    }
    if (slide_subject.transform_flag & ACT_TRANS_ROT) {
      paths.append(
          {animrig::get_rotation_mode_path(slide_subject.transformable->get_rotation_mode())});
    }
    if (slide_subject.transform_flag & ACT_TRANS_SCALE) {
      paths.append({"scale"});
    }

    /* No need to check the transform_flag here, because those vectors are only filled if the flag
     * was set in the first place (and custom/system snapshots are restricted to properties with
     * matching eligible curves in `slide_subject.fcurves`). */
    for (const PropertySnapshot &snapshot : slide_subject.additional_properties) {
      paths.append({RNA_property_identifier(snapshot.property)});
    }
    for (const PropertySnapshot &snapshot : slide_subject.properties) {
      char name_escaped[MAX_IDPROP_NAME * 2];
      BLI_str_escape(
          name_escaped, RNA_property_identifier(snapshot.property), sizeof(name_escaped));
      paths.append({fmt::format("[\"{}\"]", name_escaped)});
    }
    for (const PropertySnapshot &snapshot : slide_subject.system_properties) {
      paths.append({RNA_property_identifier(snapshot.property)});
    }

    switch (slide_subject.transformable->type()) {
      case ed::AnimTransformable::Type::POSE_BONE:
        animrig::autokeyframe_pose_channel(C,
                                           scene,
                                           id_cast<Object *>(ptr.owner_id),
                                           static_cast<bPoseChannel *>(ptr.data),
                                           paths,
                                           false);
        break;
      case ed::AnimTransformable::Type::OBJECT:
        animrig::autokeyframe_object(C, scene, id_cast<Object *>(ptr.owner_id), paths);
        break;
    }
  }

  Vector<Object *> objects;
  for (SlideSubject &slide_subject : *slide_subjects) {
    ID *owner_id = slide_subject.transformable->owner_id();
    if (GS(owner_id->name) != ID_OB) {
      continue;
    }
    objects.append(id_cast<Object *>(owner_id));
  }
  /* This includes all motion paths for bones. Could be more fine grained in the future to avoid
   * needless updates to data that was not changed. */
  ed::object::motion_paths_recalc(C, scene, objects);
  WM_event_add_notifier(C, NC_ANIMATION | ND_KEYFRAME | NA_ADDED, nullptr);
}

/* *********************************************** */

}  // namespace blender
