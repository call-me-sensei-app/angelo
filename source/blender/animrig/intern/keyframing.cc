/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup animrig
 */

#include <cmath>
#include <cstring>
#include <string>

#include <fmt/format.h>

#include "ANIM_action.hh"
#include "ANIM_action_layers.hh"
#include "ANIM_action_iterators.hh"
#include "ANIM_animdata.hh"
#include "ANIM_fcurve.hh"
#include "ANIM_keyframing.hh"
#include "ANIM_rna.hh"
#include "ANIM_visualkey.hh"

#include "BKE_action.hh"
#include "BKE_anim_data.hh"
#include "BKE_animsys.hh"
#include "BKE_fcurve.hh"
#include "BKE_idtype.hh"
#include "BKE_lib_id.hh"
#include "BKE_nla.hh"
#include "BKE_report.hh"

#include "DNA_scene_types.h"

#include "BLI_listbase_iterator.hh"
#include "BLI_map.hh"
#include "BLI_math_base_c.hh"
#include "BLI_math_rotation_c.hh"
#include "BLI_task.hh"
#include "BLI_utildefines.hh"
#include "BLT_translation.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"
#include "DNA_anim_types.h"
#include "MEM_guardedalloc.h"

#include <limits>
#include "RNA_access.hh"
#include "RNA_path.hh"
#include "RNA_prototypes.hh"

#include "WM_types.hh"

namespace blender::animrig {

void generate_single_keying_result_report(const SingleKeyingResult result, ReportList *reports)
{
  switch (result) {
    case SingleKeyingResult::SUCCESS:
      BKE_reportf(reports, RPT_INFO, "Successfully inserted a key.");
      break;
    case SingleKeyingResult::UNKNOWN_FAILURE:
      BKE_reportf(reports, RPT_ERROR, "Keyframe insertion failed for an unknown reason.");
      break;
    case SingleKeyingResult::CANNOT_CREATE_FCURVE:
      BKE_reportf(reports, RPT_ERROR, "Failed to create the F-Curve.");
      break;
    case SingleKeyingResult::FCURVE_NOT_KEYFRAMEABLE:
      BKE_reportf(reports, RPT_ERROR, "The F-Curve is not keyable. It may be locked or sampled.");
      break;
    case SingleKeyingResult::NO_KEY_NEEDED:
      BKE_reportf(
          reports, RPT_ERROR, "Due to the setting 'Only Insert Needed' no keyframe was inserted.");
      break;
    case SingleKeyingResult::UNABLE_TO_INSERT_TO_NLA_STACK:
      BKE_reportf(reports, RPT_ERROR, "Due to the NLA stack setup, no key was inserted.");
      break;
    case SingleKeyingResult::ID_NOT_EDITABLE:
      BKE_reportf(
          reports, RPT_ERROR, "Inserting key has been skipped because the ID cannot be edited.");
      break;
    case SingleKeyingResult::ID_NOT_ANIMATABLE:
      BKE_reportf(
          reports, RPT_ERROR, "Inserting key has been skipped because the ID cannot be keyed.");
      break;
    case SingleKeyingResult::NO_VALID_LAYER:
      BKE_reportf(reports, RPT_ERROR, "No valid layer. Cannot insert key.");
      break;
    case SingleKeyingResult::NO_VALID_STRIP:
      BKE_reportf(reports, RPT_ERROR, "No valid strip. Cannot insert key.");
      break;
    case SingleKeyingResult::NO_VALID_SLOT:
      BKE_reportf(reports, RPT_ERROR, "No valid slot. Cannot insert key.");
      break;
    case SingleKeyingResult::CANNOT_RESOLVE_PATH:
      BKE_reportf(reports, RPT_ERROR, "Invalid RNA path. Cannot insert key.");
      break;
    case SingleKeyingResult::_KEYING_RESULT_MAX:
      break;
  }
}

CombinedKeyingResult::CombinedKeyingResult()
{
  result_counter.fill(0);
}

void CombinedKeyingResult::add(const SingleKeyingResult result, const int count)
{
  result_counter[int(result)] += count;
}

void CombinedKeyingResult::merge(const CombinedKeyingResult &other)
{
  for (int i = 0; i < result_counter.size(); i++) {
    result_counter[i] += other.result_counter[i];
  }
}

int CombinedKeyingResult::get_count(const SingleKeyingResult result) const
{
  return result_counter[int(result)];
}

bool CombinedKeyingResult::has_errors() const
{
  /* For loop starts at 1 to skip the SUCCESS flag. Assumes that SUCCESS is 0 and the rest of the
   * enum are sequential values. */
  static_assert(int(SingleKeyingResult::SUCCESS) == 0);
  for (int i = 1; i < result_counter.size(); i++) {
    if (result_counter[i] > 0) {
      return true;
    }
  }
  return false;
}

void CombinedKeyingResult::generate_reports(ReportList *reports, const eReportType report_level)
{
  if (!this->has_errors() && this->get_count(SingleKeyingResult::SUCCESS) == 0) {
    BKE_reportf(
        reports, RPT_WARNING, "No keys have been inserted and no errors have been reported.");
    return;
  }

  Vector<std::string> errors;
  if (this->get_count(SingleKeyingResult::UNKNOWN_FAILURE) > 0) {
    const int error_count = this->get_count(SingleKeyingResult::UNKNOWN_FAILURE);
    errors.append(fmt::format(
        fmt::runtime(RPT_("There were {:d} keying failures for unknown reasons.")), error_count));
  }

  if (this->get_count(SingleKeyingResult::CANNOT_CREATE_FCURVE) > 0) {
    const int error_count = this->get_count(SingleKeyingResult::CANNOT_CREATE_FCURVE);
    errors.append(fmt::format(
        fmt::runtime(RPT_("Could not create {:d} F-Curve(s). This can happen when only "
                          "inserting to available F-Curves.")),
        error_count));
  }

  if (this->get_count(SingleKeyingResult::FCURVE_NOT_KEYFRAMEABLE) > 0) {
    const int error_count = this->get_count(SingleKeyingResult::FCURVE_NOT_KEYFRAMEABLE);
    errors.append(
        fmt::format(fmt::runtime(RPT_(
                        "{:d} F-Curve(s) are not keyframeable. They might be locked or sampled.")),
                    error_count));
  }

  if (this->get_count(SingleKeyingResult::NO_KEY_NEEDED) > 0) {
    const int error_count = this->get_count(SingleKeyingResult::NO_KEY_NEEDED);
    errors.append(fmt::format(
        fmt::runtime(RPT_(
            "Due to the setting 'Only Insert Needed', {:d} keyframe(s) have not been inserted.")),
        error_count));
  }

  if (this->get_count(SingleKeyingResult::UNABLE_TO_INSERT_TO_NLA_STACK) > 0) {
    const int error_count = this->get_count(SingleKeyingResult::UNABLE_TO_INSERT_TO_NLA_STACK);
    errors.append(fmt::format(
        fmt::runtime(RPT_("Due to the NLA stack setup, {:d} keyframe(s) have not been inserted.")),
        error_count));
  }

  if (this->get_count(SingleKeyingResult::ID_NOT_EDITABLE) > 0) {
    const int error_count = this->get_count(SingleKeyingResult::ID_NOT_EDITABLE);
    errors.append(fmt::format(
        fmt::runtime(RPT_("Inserting keys on {:d} data-block(s) has been skipped because "
                          "they are not editable.")),
        error_count));
  }

  if (this->get_count(SingleKeyingResult::ID_NOT_ANIMATABLE) > 0) {
    const int error_count = this->get_count(SingleKeyingResult::ID_NOT_ANIMATABLE);
    errors.append(fmt::format(
        fmt::runtime(RPT_("Inserting keys on {:d} data-block(s) has been skipped because "
                          "they cannot be animated.")),
        error_count));
  }

  if (this->get_count(SingleKeyingResult::CANNOT_RESOLVE_PATH) > 0) {
    const int error_count = this->get_count(SingleKeyingResult::CANNOT_RESOLVE_PATH);
    errors.append(fmt::format(
        fmt::runtime(RPT_("Inserting keys on {:d} data-block(s) has been skipped because "
                          "the RNA path wasn't valid for them.")),
        error_count));
  }

  if (this->get_count(SingleKeyingResult::NO_VALID_LAYER) > 0) {
    const int error_count = this->get_count(SingleKeyingResult::NO_VALID_LAYER);
    errors.append(fmt::format(
        fmt::runtime(RPT_("Inserting keys on {:d} data-block(s) has been skipped because "
                          "there were no layers that could accept the keys.")),
        error_count));
  }

  if (this->get_count(SingleKeyingResult::NO_VALID_STRIP) > 0) {
    const int error_count = this->get_count(SingleKeyingResult::NO_VALID_STRIP);
    errors.append(fmt::format(
        fmt::runtime(RPT_("Inserting keys on {:d} data-block(s) has been skipped because "
                          "there were no strips that could accept the keys.")),
        error_count));
  }

  if (this->get_count(SingleKeyingResult::NO_VALID_SLOT) > 0) {
    const int error_count = this->get_count(SingleKeyingResult::NO_VALID_SLOT);
    errors.append(fmt::format(
        fmt::runtime(RPT_("Inserting keys on {:d} data-block(s) has been skipped because "
                          "of missing action slots.")),
        error_count));
  }

  if (errors.is_empty()) {
    BKE_report(reports, RPT_WARNING, "Encountered unhandled error during keyframing");
    return;
  }

  if (errors.size() == 1) {
    BKE_report(reports, report_level, errors[0].c_str());
    return;
  }

  std::string error_message = RPT_("Inserting keyframes failed:");
  for (const std::string &error : errors) {
    error_message.append(fmt::format("\n- {}", error));
  }
  BKE_report(reports, report_level, error_message.c_str());
}

std::optional<StringRefNull> default_channel_group_for_path(const PointerRNA *animated_struct,
                                                            const StringRef prop_rna_path)
{
  if (animated_struct->type == RNA_PoseBone) {
    bPoseChannel *pose_channel = static_cast<bPoseChannel *>(animated_struct->data);
    return pose_channel->name;
  }

  if (animated_struct->type == RNA_Object) {
    if (prop_rna_path.find("location") != StringRef::not_found ||
        prop_rna_path.find("rotation") != StringRef::not_found ||
        prop_rna_path.find("scale") != StringRef::not_found)
    {
      /* NOTE: Keep this label in sync with the "ID" case in
       * _keyingsets_utils.py :: get_transform_generators_base_info()
       */
      return "Object Transforms";
    }
  }

  return std::nullopt;
}

void update_autoflags_fcurve_direct(FCurve *fcu, const PropertyType prop_type)
{
  /* First clear out all the flags that should be updated by this function, before setting just the
   * ones suitable for this property type. */
  fcu->flag &= ~(FCURVE_INT_VALUES | FCURVE_DISCRETE_VALUES);
  fcu->flag |= fcurve_flags_for_property_type(prop_type);
}

bool is_keying_flag(const Scene *scene, const eKeying_Flag flag)
{
  if (scene) {
    return (scene->toolsettings->keying_flag & flag) || (U.keying_flag & flag);
  }
  return U.keying_flag & flag;
}

eInsertKeyFlags get_keyframing_flags(Scene *scene)
{
  eInsertKeyFlags flag = INSERTKEY_NOFLAGS;

  /* Visual keying. */
  if (is_keying_flag(scene, KEYING_FLAG_VISUALKEY)) {
    flag |= INSERTKEY_MATRIX;
  }

  /* Cycle-aware keyframe insertion - preserve cycle period and flow. */
  if (is_keying_flag(scene, KEYING_FLAG_CYCLEAWARE)) {
    flag |= INSERTKEY_CYCLE_AWARE;
  }

  if (is_keying_flag(scene, MANUALKEY_FLAG_INSERTNEEDED)) {
    flag |= INSERTKEY_NEEDED;
  }

  return flag;
}

/**
 * Checks whether the Action assigned to `adt` (if any) has any keyframes at the
 * given frame. Since we're only concerned whether a keyframe exists, we can
 * simply loop until a match is found.
 *
 * For layered actions, this only checks for keyframes in the assigned slot.
 */
static bool assigned_action_has_keyframe_at(AnimData &adt, const float frame)
{
  if (adt.action == nullptr) {
    return false;
  }

  if (adt.action->flag & ACT_MUTED) {
    return false;
  }

  const Span<FCurve *> fcurves = animrig::fcurves_for_assigned_action(&adt);
  /* 1024 is a common value for memory bandwidth limited tasks. The number isn't critical: 512
   * works fine here, but 128 and 4096 seem to work equally well in testing. */
  return threading::parallel_reduce<bool>(
      fcurves.index_range(),
      512,
      false,
      [&](const IndexRange range, const bool is_found) {
        if (is_found) {
          return true;
        }
        for (FCurve *fcu : fcurves.slice(range)) {
          if (fcurve_frame_has_keyframe(fcu, frame)) {
            return true;
          }
        }
        return false;
      },
      std::logical_or<bool>());
}

/* Checks whether an Object has a keyframe for a given frame. */
static bool object_frame_has_keyframe(Object *ob, const float frame)
{
  if (ob == nullptr) {
    return false;
  }

  /* Check its own animation data - specifically, the action it contains. */
  if ((ob->adt) && (ob->adt->action)) {
    /* #41525 - When the active action is a NLA strip being edited,
     * we need to correct the frame number to "look inside" the
     * remapped action
     */
    const float ob_frame = BKE_nla_tweakedit_remap(ob->adt, frame, NLATIME_CONVERT_UNMAP);

    if (assigned_action_has_keyframe_at(*ob->adt, ob_frame)) {
      return true;
    }
  }

  /* nothing found */
  return false;
}

bool id_frame_has_keyframe(ID *id, float frame)
{
  if (id == nullptr) {
    return false;
  }

  /* Perform special checks for 'macro' types. */
  switch (GS(id->name)) {
    case ID_OB:
      return object_frame_has_keyframe(id_cast<Object *>(id), frame);

    default: {
      AnimData *adt = BKE_animdata_from_id(id);

      /* only check keyframes in active action */
      if (adt) {
        return assigned_action_has_keyframe_at(*adt, frame);
      }
      break;
    }
  }

  return false;
}

bool key_insertion_may_create_fcurve(const eInsertKeyFlags insert_key_flags)
{
  return (insert_key_flags & (INSERTKEY_REPLACE | INSERTKEY_AVAILABLE)) == 0;
}

Vector<float> get_property_values(PointerRNA *ptr, PropertyRNA *prop, const bool visual_key)
{
  Vector<float> values;

  if (visual_key && visualkey_can_use(ptr, prop)) {
    /* Visual-keying is only available for object data-blocks and pose-channels,
     * as it works by key-framing using a value extracted from the final matrix
     * instead of using the kt system to extract a value. */
    values = visualkey_get_values(ptr, prop);
  }
  else {
    values = get_rna_values(ptr, prop);
  }
  return values;
}

static float nla_time_remap(float time,
                            const AnimationEvalContext *anim_eval_context,
                            PointerRNA *id_ptr,
                            AnimData *adt,
                            bAction *act,
                            ListBaseT<NlaKeyframingContext> *nla_cache,
                            NlaKeyframingContext **r_nla_context)
{
  if (adt && adt->action == act) {
    *r_nla_context = BKE_animsys_get_nla_keyframing_context(
        nla_cache, id_ptr, adt, anim_eval_context);

    const float remapped_frame = BKE_nla_tweakedit_remap(adt, time, NLATIME_CONVERT_UNMAP);
    return remapped_frame;
  }

  *r_nla_context = nullptr;
  return time;
}

SingleKeyingResult insert_keyframe_direct(PointerRNA &ptr,
                                          PropertyRNA &prop,
                                          FCurve &fcu,
                                          const float fcurve_frame,
                                          const eBezTriple_KeyframeType keytype,
                                          const eInsertKeyFlags flag)
{
  if (!ptr) {
    BLI_assert_unreachable();
    return SingleKeyingResult::UNKNOWN_FAILURE;
  }

  if (!BKE_fcurve_is_keyframable(fcu)) {
    return SingleKeyingResult::FCURVE_NOT_KEYFRAMEABLE;
  }

  /* Update F-Curve flags to ensure proper behavior for property type. */
  update_autoflags_fcurve_direct(&fcu, RNA_property_type(&prop));

  const bool visual_keyframing = flag & INSERTKEY_MATRIX;
  Vector<float> values = get_property_values(&ptr, &prop, visual_keyframing);

  /* The component the curve writes: a single-value property's curve writes its one value whatever
   * array index it stores (a file can hold any); an array index the property does not have writes
   * nothing. */
  const int index = RNA_property_array_check(&prop) ? fcu.array_index : 0;
  if (index < 0 || index >= values.size()) {
    return SingleKeyingResult::UNKNOWN_FAILURE;
  }

  KeyframeSettings settings = get_keyframe_settings((flag & INSERTKEY_NO_USERPREF) == 0);
  settings.keyframe_type = keytype;

  return insert_vert_fcurve(&fcu, {fcurve_frame, values[index]}, settings, flag);
}

/* ************************************************** */
/* KEYFRAME DELETION */

/* Main Keyframing API call:
 * Use this when validation of necessary animation data isn't necessary as it
 * already exists. It will delete a keyframe at the current frame.
 *
 * The flag argument is used for special settings that alter the behavior of
 * the keyframe deletion. These include the quick refresh options.
 */

static void deg_tag_after_keyframe_delete(Main *bmain, ID *id, AnimData *adt)
{
  if (adt->action == nullptr) {
    /* In the case last f-curve was removed need to inform dependency graph
     * about relations update, since it needs to get rid of animation operation
     * for this data-block. */
    DEG_id_tag_update_ex(bmain, id, ID_RECALC_ANIMATION_NO_FLUSH);
    DEG_relations_tag_update(bmain);
  }
  else {
    DEG_id_tag_update_ex(bmain, &adt->action->id, ID_RECALC_ANIMATION_NO_FLUSH);
  }
}

int delete_keyframe(Main *bmain, ReportList *reports, ID *id, const RNAPath &rna_path, float cfra)
{
  AnimData *adt = BKE_animdata_from_id(id);

  if (ELEM(nullptr, id, adt)) {
    BKE_report(reports, RPT_ERROR, "No ID block and/or AnimData to delete keyframe from");
    return 0;
  }

  PointerRNA ptr;
  PropertyRNA *prop;
  PointerRNA id_ptr = RNA_id_pointer_create(id);
  if (RNA_path_resolve_property(&id_ptr, rna_path.path.c_str(), &ptr, &prop) == false) {
    BKE_reportf(
        reports,
        RPT_ERROR,
        "Could not delete keyframe, as RNA path is invalid for the given ID (ID = %s, path = %s)",
        id->name,
        rna_path.path.c_str());
    return 0;
  }

  if (!adt->action) {
    BKE_reportf(reports, RPT_ERROR, "No action to delete keyframes from for ID = %s", id->name);
    return 0;
  }
  bAction *act = adt->action;
  cfra = BKE_nla_tweakedit_remap(adt, cfra, NLATIME_CONVERT_UNMAP);
  int array_index = rna_path.index.value_or(0);
  int array_index_max = array_index + 1;

  if (!rna_path.index.has_value()) {
    array_index_max = RNA_property_array_length(&ptr, prop);
    /* For single properties, increase max_index so that the property itself gets included,
     * but don't do this for standard arrays since that can cause corruption issues
     * (extra unused curves).
     */
    if (array_index_max == array_index) {
      array_index_max++;
    }
  }

  Action &action = act->wrap();
  Vector<FCurve *> modified_fcurves;
  /* Just being defensive in the face of the NLA shenanigans above. This
   * probably isn't necessary, but it doesn't hurt. */
  BLI_assert(adt->action == act && action.slot_for_handle(adt->slot_handle) != nullptr);

  Span<FCurve *> fcurves = fcurves_for_action_slot(action, adt->slot_handle);
  /* This loop's clause is copied from the pre-existing code for legacy
   * actions below, to ensure behavioral consistency between the two code
   * paths. In the future when legacy actions are removed, we can restructure
   * it to be clearer. */
  for (; array_index < array_index_max; array_index++) {
    FCurve *fcurve = fcurve_find(fcurves, {rna_path.path, array_index});
    if (fcurve == nullptr) {
      continue;
    }
    if (fcurve_delete_keyframe_at_time(fcurve, cfra)) {
      modified_fcurves.append(fcurve);
    }
  }

  if (!modified_fcurves.is_empty()) {
    for (FCurve *fcurve : modified_fcurves) {
      if (BKE_fcurve_is_empty(fcurve)) {
        animdata_fcurve_delete(adt, fcurve);
      }
    }
    deg_tag_after_keyframe_delete(bmain, id, adt);
  }

  return modified_fcurves.size();
}

/* ************************************************** */
/* KEYFRAME CLEAR */

int clear_keyframe(Main *bmain, ReportList *reports, ID *id, const RNAPath &rna_path)
{
  AnimData *adt = BKE_animdata_from_id(id);

  if (ELEM(nullptr, id, adt)) {
    BKE_report(reports, RPT_ERROR, "No ID block and/or AnimData to delete keyframe from");
    return 0;
  }

  PointerRNA ptr;
  PropertyRNA *prop;
  PointerRNA id_ptr = RNA_id_pointer_create(id);
  if (RNA_path_resolve_property(&id_ptr, rna_path.path.c_str(), &ptr, &prop) == false) {
    BKE_reportf(
        reports,
        RPT_ERROR,
        "Could not clear keyframe, as RNA path is invalid for the given ID (ID = %s, path = %s)",
        id->name,
        rna_path.path.c_str());
    return 0;
  }

  if (!adt->action) {
    BKE_reportf(reports, RPT_ERROR, "No action to delete keyframes from for ID = %s", id->name);
    return 0;
  }
  bAction *act = adt->action;

  Action &action = act->wrap();
  int key_count = 0;

  if (adt->slot_handle) {
    Vector<FCurve *> fcurves;
    foreach_fcurve_in_action_slot_editable(action, adt->slot_handle, [&](FCurve &fcurve) {
      if (rna_path.index.has_value() && rna_path.index.value() != fcurve.array_index) {
        return;
      }
      if (rna_path.path != fcurve.rna_path()) {
        return;
      }
      fcurves.append(&fcurve);
    });

    for (FCurve *fcu : fcurves) {
      if (action_fcurve_remove(action, *fcu)) {
        key_count++;
      }
    }
  }

  if (key_count) {
    deg_tag_after_keyframe_delete(bmain, id, adt);
  }

  return key_count;
}

struct KeyInsertData {
  float2 position;
  int array_index;
};

struct FCurveLookupKey {
  StringRef rna_path;
  int array_index;

  bool operator==(const FCurveLookupKey &other) const
  {
    return this->array_index == other.array_index && this->rna_path == other.rna_path;
  }

  uint64_t hash() const
  {
    return get_default_hash(this->rna_path, this->array_index);
  }
};

static eInsertKeyFlags compute_adjusted_insert_key_flags(
    const eInsertKeyFlags insert_key_flags,
    const bool force_all,
    const float nla_frame,
    const StringRef rna_path,
    const int values_num,
    const FunctionRef<const FCurve *(const FCurveLookupKey &)> lookup_fcurve)
{
  /* Handle the `force_all` condition (e.g. coupled quaternion components under NLA remapping),
   * ensuring all-or-nothing behavior against the target slot's existing F-Curves. */
  eInsertKeyFlags adjusted = insert_key_flags;
  if (!force_all || !(insert_key_flags & (INSERTKEY_REPLACE | INSERTKEY_AVAILABLE))) {
    return adjusted;
  }

  bool at_least_one_would_succeed = false;
  for (int i = 0; i < values_num; i++) {
    const FCurve *fcu = lookup_fcurve({rna_path, i});
    if (!fcu) {
      continue;
    }

    /* We found an F-Curve and "Only Replace" is not set, so at least one element will succeed. */
    if (!(insert_key_flags & INSERTKEY_REPLACE)) {
      at_least_one_would_succeed = true;
      break;
    }

    /* "Only Replace" is set: succeed only if an existing keyframe is present at nla_frame. */
    bool replace = false;
    BKE_fcurve_bezt_binarysearch_index(fcu->bezt, nla_frame, fcu->totvert, &replace);
    if (replace) {
      at_least_one_would_succeed = true;
      break;
    }
  }

  if (at_least_one_would_succeed) {
    adjusted &= ~(INSERTKEY_REPLACE | INSERTKEY_AVAILABLE);
  }
  return adjusted;
}

static SingleKeyingResult insert_key_layer(Main *bmain,
                                           Action &action,
                                           Layer &layer,
                                           const Slot &slot,
                                           const std::string &rna_path,
                                           const PropertyType prop_type,
                                           const PropertySubType prop_subtype,
                                           const std::optional<StringRefNull> channel_group,
                                           const KeyInsertData &key_data,
                                           const KeyframeSettings &key_settings,
                                           const eInsertKeyFlags insert_key_flags,
                                           Map<FCurveLookupKey, FCurve *> *fcurve_map = nullptr)
{
  assert_baklava_phase_1_invariants(layer);
  BLI_assert(layer.strips().size() == 1);

  const bool do_cyclic = (insert_key_flags & INSERTKEY_CYCLE_AWARE) && action.is_cyclic();

  const FCurveDescriptor descriptor = {
      rna_path, key_data.array_index, prop_type, prop_subtype, channel_group};
  const std::optional<float2> cycle_range = do_cyclic ? std::optional(action.get_frame_range()) :
                                                        std::nullopt;

  Strip *strip = layer.strip(0);
  StripKeyframeData &strip_data = strip->data<StripKeyframeData>(action);

  if (fcurve_map != nullptr && !rna_path.empty()) {
    if (FCurve *existing_fcurve = fcurve_map->lookup_default({rna_path, key_data.array_index},
                                                             nullptr))
    {
      return strip_data.keyframe_insert_fcurve(*existing_fcurve,
                                               slot,
                                               descriptor,
                                               key_data.position,
                                               key_settings,
                                               insert_key_flags,
                                               cycle_range);
    }
    if (!key_insertion_may_create_fcurve(insert_key_flags)) {
      return SingleKeyingResult::CANNOT_CREATE_FCURVE;
    }
    FCurve &created = strip_data.channelbag_for_slot_ensure(slot).fcurve_ensure(bmain, descriptor);
    fcurve_map->add({created.rna_path(), created.array_index}, &created);
    return strip_data.keyframe_insert_fcurve(
        created, slot, descriptor, key_data.position, key_settings, insert_key_flags, cycle_range);
  }

  return strip_data.keyframe_insert(
      bmain, slot, descriptor, key_data.position, key_settings, insert_key_flags, cycle_range);
}

static std::pair<Layer *, Slot *> prep_action_layer_for_keying(Action &action, ID &animated_id)
{
  BLI_assert_msg(
      ELEM(get_action(animated_id), &action, nullptr),
      "The animated ID should not be using another Action than the one passed to this function");

  Slot *slot = assign_action_ensure_slot_for_keying(action, animated_id);
  BLI_assert_msg(
      slot,
      "The conditions that would cause this Slot assignment to fail (such as the ID not being "
      "animatible) should have been caught and handled by higher-level functions.");

  action.layer_keystrip_ensure();

  /* TODO: we currently assume this will always successfully find a layer.
   * However, that may not be true in the future when we implement features like
   * layer locking: if layers already exist, but they are all locked, then the
   * default layer won't be added by the line above, but there also won't be any
   * layers we can insert keys into. */
  Layer *layer = action.get_layer_for_keyframing();
  BLI_assert(layer != nullptr);

  return std::make_pair(layer, slot);
}

static CombinedKeyingResult insert_key_layered_action(
    Main *bmain,
    Action &action,
    Layer &layer,
    const Slot &slot,
    const PropertyType prop_type,
    const PropertySubType prop_subtype,
    const std::optional<StringRefNull> channel_group,
    const std::string &rna_path,
    const float frame,
    const Span<float> values,
    const eInsertKeyFlags insert_key_flags,
    const KeyframeSettings &key_settings,
    const BitSpan keying_mask,
    Map<FCurveLookupKey, FCurve *> *fcurve_map = nullptr)
{
  BLI_assert(bmain != nullptr);

  int property_array_index = 0;
  CombinedKeyingResult combined_result;
  for (float value : values) {
    if (!keying_mask[property_array_index]) {
      combined_result.add(SingleKeyingResult::UNABLE_TO_INSERT_TO_NLA_STACK);
      property_array_index++;
      continue;
    }
    const KeyInsertData key_data = {{frame, value}, property_array_index};
    const SingleKeyingResult result = insert_key_layer(bmain,
                                                       action,
                                                       layer,
                                                       slot,
                                                       rna_path,
                                                       prop_type,
                                                       prop_subtype,
                                                       channel_group,
                                                       key_data,
                                                       key_settings,
                                                       insert_key_flags,
                                                       fcurve_map);

    combined_result.add(result);
    property_array_index++;
  }
  return combined_result;
}

CombinedKeyingResult insert_keyframes(Main *bmain,
                                      PointerRNA *struct_pointer,
                                      const std::optional<StringRefNull> channel_group,
                                      const Span<RNAPath> rna_paths,
                                      const std::optional<float> scene_frame,
                                      const AnimationEvalContext &anim_eval_context,
                                      const eBezTriple_KeyframeType key_type,
                                      const eInsertKeyFlags insert_key_flags)

{
  ID *id = struct_pointer->owner_id;
  PointerRNA id_pointer = RNA_id_pointer_create(id);
  CombinedKeyingResult combined_result;

  if (!BKE_id_is_editable(bmain, id)) {
    combined_result.add(SingleKeyingResult::ID_NOT_EDITABLE, rna_paths.size());
    return combined_result;
  }

  /* Init animdata if none available yet. */
  AnimData *adt = BKE_animdata_ensure_id(id);
  if (adt == nullptr) {
    combined_result.add(SingleKeyingResult::ID_NOT_ANIMATABLE);
    return combined_result;
  }

  if ((adt->action == nullptr) && (insert_key_flags & INSERTKEY_AVAILABLE)) {
    combined_result.add(SingleKeyingResult::CANNOT_CREATE_FCURVE, rna_paths.size());
    return combined_result;
  }

  if (const bAction *action = adt->action) {
    if (ID_IS_LINKED(action) || ID_IS_OVERRIDE_LIBRARY(action)) {
      combined_result.add(SingleKeyingResult::ID_NOT_EDITABLE, rna_paths.size());
      return combined_result;
    }
  }

  bAction *dna_action = id_action_ensure(bmain, id);
  BLI_assert(dna_action != nullptr);

  KeyframeSettings key_settings = get_keyframe_settings(
      (insert_key_flags & INSERTKEY_NO_USERPREF) == 0);
  key_settings.keyframe_type = key_type;

  /* NOTE: keyframing functions can deal with the nla_context being a nullptr. */
  ListBaseT<NlaKeyframingContext> nla_cache = {nullptr, nullptr};
  NlaKeyframingContext *nla_context = nullptr;
  const float nla_frame = nla_time_remap(scene_frame.value_or(anim_eval_context.eval_time),
                                         &anim_eval_context,
                                         &id_pointer,
                                         adt,
                                         dna_action,
                                         &nla_cache,
                                         &nla_context);
  const bool visual_keyframing = insert_key_flags & INSERTKEY_MATRIX;

  /* Build a temporary O(1) (rna_path, array_index) lookup map for multi-channel keyframe
   * inserts, and batch-create missing F-Curves in O(N + G) via #Channelbag::fcurve_create_many.
   * Resolve and read all RNA properties first so Python property getters cannot mutate or free
   * F-Curves / Actions / Slots while raw pointers are borrowed in #fcurve_map. */
  /* Angelo: the batch path writes the posed values as they are, so only a single-layer Action
   * takes it; with several layers every path goes through the per-path keying below, which
   * anchors and solves each value through the layer stack (#layer_keying_anchor,
   * #layer_keying_values), or keying `x = 6` over a base at 5 under an Offset layer would play 11. */
  if (rna_paths.size() > 1 && dna_action->wrap().layers().size() <= 1) {
    struct ResolvedKeyPath {
      PropertyType prop_type;
      PropertySubType prop_subtype;
      std::string rna_path_id_to_prop;
      Vector<float> rna_values;
      BitVector<> rna_values_mask;
      bool force_all = false;
      std::optional<std::string> channel_group_storage;
      eInsertKeyFlags adjusted_flags = INSERTKEY_NOFLAGS;
    };
    Vector<ResolvedKeyPath> resolved_paths;
    resolved_paths.reserve(rna_paths.size());

    for (const RNAPath &rna_path : rna_paths) {
      PointerRNA ptr;
      PropertyRNA *prop = nullptr;
      if (!RNA_path_resolve_property(struct_pointer, rna_path.path.c_str(), &ptr, &prop)) {
        combined_result.add(SingleKeyingResult::CANNOT_RESOLVE_PATH);
        continue;
      }

      /* Snapshot property metadata before running value getters, which may invoke Python callbacks
       * that modify RNA/IDs. */
      const PropertyType prop_type = RNA_property_type(prop);
      const PropertySubType prop_subtype = RNA_property_subtype(prop);

      Vector<float> rna_values = get_property_values(&ptr, prop, visual_keyframing);
      BitVector<> rna_values_mask(rna_values.size(), false);
      bool force_all = false;

      BKE_animsys_nla_remap_keyframe_values(nla_context,
                                            &ptr,
                                            prop,
                                            rna_values.as_mutable_span(),
                                            rna_path.index.value_or(-1),
                                            &anim_eval_context,
                                            &force_all,
                                            rna_values_mask);

      std::optional<std::string> rna_path_id_to_prop = RNA_path_from_ID_to_property(&ptr, prop);
      if (!rna_path_id_to_prop.has_value()) {
        if (struct_pointer->data != id) {
          continue;
        }
        rna_path_id_to_prop = rna_path.path;
      }

      const std::optional<StringRefNull> raw_group =
          channel_group.has_value() ? channel_group :
                                      default_channel_group_for_path(&ptr, *rna_path_id_to_prop);
      std::optional<std::string> owned_group =
          raw_group.has_value() ? std::optional<std::string>(std::string(*raw_group)) :
                                  std::nullopt;

      resolved_paths.append({prop_type,
                             prop_subtype,
                             std::move(*rna_path_id_to_prop),
                             std::move(rna_values),
                             std::move(rna_values_mask),
                             force_all,
                             std::move(owned_group),
                             insert_key_flags});
    }

    /* Reacquire the Action, Layer, Slot, and Channelbag after all callback-capable RNA reads have
     * completed so no borrowed FCurve* or StringRef can be invalidated mid-batch. */
    if (const bAction *current_action = adt->action) {
      if (ID_IS_LINKED(current_action) || ID_IS_OVERRIDE_LIBRARY(current_action)) {
        BKE_animsys_free_nla_keyframing_context_cache(&nla_cache);
        combined_result.add(SingleKeyingResult::ID_NOT_EDITABLE, resolved_paths.size());
        return combined_result;
      }
    }
    dna_action = id_action_ensure(bmain, id);
    BLI_assert(dna_action != nullptr);
    Action &action = dna_action->wrap();
    auto [layer, slot] = prep_action_layer_for_keying(action, *struct_pointer->owner_id);
    assert_baklava_phase_1_invariants(*layer);
    BLI_assert(layer->strips().size() == 1);
    StripKeyframeData &strip_data = layer->strip(0)->data<StripKeyframeData>(action);

    Map<FCurveLookupKey, FCurve *> fcurve_map;
    if (Channelbag *channels = strip_data.channelbag_for_slot(*slot)) {
      const Span<FCurve *> existing_fcurves = channels->fcurves();
      fcurve_map.reserve(existing_fcurves.size() + resolved_paths.size() * 3);
      for (FCurve *fcu : existing_fcurves) {
        fcurve_map.add({fcu->rna_path(), fcu->array_index}, fcu);
      }
    }

    auto lookup_in_map = [&](const FCurveLookupKey &key) -> const FCurve * {
      return fcurve_map.lookup_default(key, nullptr);
    };
    for (ResolvedKeyPath &entry : resolved_paths) {
      entry.adjusted_flags = compute_adjusted_insert_key_flags(insert_key_flags,
                                                               entry.force_all,
                                                               nla_frame,
                                                               entry.rna_path_id_to_prop,
                                                               int(entry.rna_values.size()),
                                                               lookup_in_map);
    }

    if (!resolved_paths.is_empty()) {
      Vector<FCurveDescriptor> missing_descriptors;
      for (const ResolvedKeyPath &entry : resolved_paths) {
        if (!key_insertion_may_create_fcurve(entry.adjusted_flags) ||
            entry.rna_path_id_to_prop.empty())
        {
          continue;
        }
        const std::optional<StringRefNull> entry_group =
            entry.channel_group_storage.has_value() ?
                std::optional<StringRefNull>(*entry.channel_group_storage) :
                std::nullopt;
        for (int idx = 0; idx < entry.rna_values.size(); idx++) {
          if (!entry.rna_values_mask[idx]) {
            continue;
          }
          if (!fcurve_map.contains({entry.rna_path_id_to_prop, idx})) {
            missing_descriptors.append({entry.rna_path_id_to_prop,
                                        idx,
                                        entry.prop_type,
                                        entry.prop_subtype,
                                        entry_group});
          }
        }
      }
      if (!missing_descriptors.is_empty()) {
        Channelbag &channels = strip_data.channelbag_for_slot_ensure(*slot);
        const Vector<FCurve *> created = channels.fcurve_create_many(bmain, missing_descriptors);
        for (FCurve *fcu : created) {
          if (fcu != nullptr) {
            fcurve_map.add({fcu->rna_path(), fcu->array_index}, fcu);
          }
        }
      }
    }

    for (const ResolvedKeyPath &entry : resolved_paths) {
      const std::optional<StringRefNull> entry_group =
          entry.channel_group_storage.has_value() ?
              std::optional<StringRefNull>(*entry.channel_group_storage) :
              std::nullopt;
      const CombinedKeyingResult result = insert_key_layered_action(bmain,
                                                                    action,
                                                                    *layer,
                                                                    *slot,
                                                                    entry.prop_type,
                                                                    entry.prop_subtype,
                                                                    entry_group,
                                                                    entry.rna_path_id_to_prop,
                                                                    nla_frame,
                                                                    entry.rna_values,
                                                                    entry.adjusted_flags,
                                                                    key_settings,
                                                                    entry.rna_values_mask,
                                                                    &fcurve_map);
      combined_result.merge(result);
    }

    BKE_animsys_free_nla_keyframing_context_cache(&nla_cache);

    if (combined_result.get_count(SingleKeyingResult::SUCCESS) > 0) {
      DEG_id_tag_update(&dna_action->id, ID_RECALC_ANIMATION_NO_FLUSH);
      if (!ELEM(adt->action, nullptr, dna_action)) {
        DEG_id_tag_update(&adt->action->id, ID_RECALC_ANIMATION_NO_FLUSH);
      }
    }
    return combined_result;
  }

  Action &action = dna_action->wrap();
  auto [layer, slot] = prep_action_layer_for_keying(action, *struct_pointer->owner_id);

  for (const RNAPath &rna_path : rna_paths) {
    PointerRNA ptr;
    PropertyRNA *prop = nullptr;
    const bool path_resolved = RNA_path_resolve_property(
        struct_pointer, rna_path.path.c_str(), &ptr, &prop);
    if (!path_resolved) {
      combined_result.add(SingleKeyingResult::CANNOT_RESOLVE_PATH);
      continue;
    }

    const PropertyType prop_type = RNA_property_type(prop);
    const PropertySubType prop_subtype = RNA_property_subtype(prop);

    Vector<float> rna_values = get_property_values(&ptr, prop, visual_keyframing);
    const Vector<float> posed = ELEM(prop_type, PROP_BOOLEAN, PROP_INT, PROP_ENUM) ?
                                    rna_values :
                                    Vector<float>();
    BitVector<> rna_values_mask(rna_values.size(), false);
    bool force_all = false;
    /* Angelo: an Offset layer blends a quaternion as one rotation, so a key of any element keys
     * all four, as Blender's NLA Combine keying does; all four are asked of the NLA remapping, and
     * the key needs all four to remap. The blend that applies decides, as Merge Down's does: the
     * Action's bottom layer plays its values as they are, whatever its mix mode, so each of its
     * elements is keyed alone. */
    const bool whole_quaternion = action.layers().size() > 1 && prop_subtype == PROP_QUATERNION &&
                                  rna_values.size() == 4 &&
                                  layer->mix_mode() == Layer::MixMode::Offset &&
                                  layer != action.layer(0);

    /* NOTE: this function call is complex with interesting/non-obvious effects.
     * Please see its documentation for details. */
    BKE_animsys_nla_remap_keyframe_values(nla_context,
                                          &ptr,
                                          prop,
                                          rna_values.as_mutable_span(),
                                          whole_quaternion ? -1 : rna_path.index.value_or(-1),
                                          &anim_eval_context,
                                          &force_all,
                                          rna_values_mask);
    if (whole_quaternion) {
      int remapped = 0;
      for (const int index : rna_values.index_range()) {
        remapped += rna_values_mask[index] ? 1 : 0;
      }
      if (remapped != 0 && remapped != 4) {
        /* The NLA stack takes some of the rotation and not the rest: no part of it is keyed. */
        combined_result.add(SingleKeyingResult::UNABLE_TO_INSERT_TO_NLA_STACK);
        continue;
      }
    }

    std::optional<std::string> rna_path_id_to_prop = RNA_path_from_ID_to_property(&ptr, prop);
    if (!rna_path_id_to_prop.has_value()) {
      /* In the case of nested RNA properties the path cannot be reconstructed in all cases. There
       * may be a system in place in the future, see #122427. */
      if (struct_pointer->data != id) {
        continue;
      }
      /* However if the struct pointer happens to be an ID pointer we can use the path that was
       * passed in. This fixes issues like #132195. */
      rna_path_id_to_prop = rna_path.path;
    }

    StripKeyframeData &strip_data = layer->strip(0)->data<StripKeyframeData>(action);
    Channelbag *target_channels = strip_data.channelbag_for_slot(*slot);
    const eInsertKeyFlags insert_key_flags_adjusted = compute_adjusted_insert_key_flags(
        insert_key_flags,
        force_all,
        nla_frame,
        *rna_path_id_to_prop,
        int(rna_values.size()),
        [&](const FCurveLookupKey &key) -> const FCurve * {
          return target_channels ?
                     target_channels->fcurve_find({*rna_path_id_to_prop, key.array_index}) :
                     nullptr;
        });

    /* Angelo: with several layers, key what the active layer needs for the whole stack to show the
     * current values (the layers below inverted through its blend, those above through theirs). The
     * key is a transaction: every curve it may touch is saved whole (keys, flags, modifiers, the
     * active key), the anchors and the key are written by Blender's own writers (their flags,
     * masks, locks and NLA remapping), and the stack is evaluated at the frame; a failed solve or
     * write, or a requested element that does not play what was wanted, puts every touched curve
     * back and the key is refused as Blender refuses one the NLA stack cannot take. */
    const bool layered = action.layers().size() > 1;
    struct CurveUndo {
      Layer *layer;
      int index;
      FCurve *saved; /* A copy of the curve as it was, or null when the key made it. */
      Vector<FModifier *> modifiers; /* Its own modifier nodes (a writer can add one: Cycles). */
    };
    Vector<CurveUndo> undo;
    const auto bag_of = [&](Layer &owner) -> Channelbag * {
      return owner.strips().is_empty() ?
                 nullptr :
                 owner.strip(0)->data<StripKeyframeData>(action).channelbag_for_slot(*slot);
    };
    const auto remember = [&](Layer &owner, const int index) {
      for (const CurveUndo &saved : undo) {
        if (saved.layer == &owner && saved.index == index) {
          return;
        }
      }
      const Channelbag *bag = bag_of(owner);
      const FCurve *existing = bag ? bag->fcurve_find({*rna_path_id_to_prop, index}) : nullptr;
      Vector<FModifier *> modifiers;
      if (existing) {
        for (FModifier &modifier : const_cast<FCurve *>(existing)->modifiers) {
          modifiers.append(&modifier);
        }
      }
      undo.append({&owner, index, existing ? BKE_fcurve_copy(existing) : nullptr, modifiers});
    };
    /* Every curve in `entries` comes back as it was: one the key made is removed, one it changed
     * gets its saved copy back (keys, flags, the active key). The modifiers stay the live curve's
     * own nodes (RNA references point at them, and each knows its curve), less any a writer added
     * (Cycle-aware keying adds Cycles); the copy's duplicates, which know no curve, are freed. */
    const auto roll_back = [&](MutableSpan<CurveUndo> entries) {
      for (CurveUndo &saved : entries) {
        Channelbag *bag = bag_of(*saved.layer);
        FCurve *fcurve = bag ? bag->fcurve_find({*rna_path_id_to_prop, saved.index}) : nullptr;
        if (fcurve != nullptr && saved.saved == nullptr) {
          bag->fcurve_remove(*fcurve);
        }
        else if (fcurve != nullptr) {
          for (FModifier *modifier = fcurve->modifiers.first(); modifier != nullptr;) {
            FModifier *next = modifier->next;
            if (!saved.modifiers.contains(modifier)) {
              remove_fmodifier(&fcurve->modifiers, modifier);
            }
            modifier = next;
          }
          FCurve written = *fcurve;
          *fcurve = *saved.saved;
          fcurve->grp = written.grp;
          fcurve->next = written.next;
          fcurve->prev = written.prev;
          std::swap(fcurve->modifiers, written.modifiers);
          *saved.saved = written;
          saved.saved->grp = nullptr;
        }
        if (saved.saved) {
          BKE_fcurve_free(saved.saved);
          saved.saved = nullptr;
        }
      }
    };
    /* Whether a committed write changed any touched curve: a curve made, a key added or moved (an
     * anchor, Cycle-aware keying's range completion), a modifier added. Such a key is an edit, so a
     * success, whatever its writer reported. */
    const auto changed_curves = [&]() {
      for (const CurveUndo &saved : undo) {
        Channelbag *bag = bag_of(*saved.layer);
        const FCurve *fcurve = bag ? bag->fcurve_find({*rna_path_id_to_prop, saved.index}) :
                                     nullptr;
        if (fcurve == nullptr) {
          continue;
        }
        if (saved.saved == nullptr) {
          return true;
        }
        if (fcurve->totvert != saved.saved->totvert ||
            (fcurve->totvert > 0 &&
             memcmp(fcurve->bezt, saved.saved->bezt, sizeof(BezTriple) * fcurve->totvert) != 0))
        {
          return true;
        }
        for (FModifier &modifier : const_cast<FCurve *>(fcurve)->modifiers) {
          if (!saved.modifiers.contains(&modifier)) {
            return true;
          }
        }
      }
      return false;
    };
    bool refused = false;
    Vector<float> wanted;
    /* What playback reads of the Action: under an NLA remapping that corrects values, the remapped
     * values are the Action output the NLA blend consumes (component by component, raw), not what
     * RNA shows. The remapping's own decision counts: in tweak mode a full-influence Replace strip
     * with no upper tracks passes the Action's output to RNA as it is (BKE_animsys). */
    const bool nla_remapped = !BKE_animsys_nla_remap_is_identity(nla_context);
    /* A key layer at influence 0 plays nothing of its keys: it takes the posed value (after NLA
     * remapping) as it is, with no layer inverted for it and no anchor. */
    const bool silent = layer->influence <= 0.0f;
    /* The elements the anchors wrote, and whether any did (Only Insert Needed can then leave the
     * key layer's own key as it is, and the key still changed what plays). */
    Vector<bool> anchored(rna_values.size(), false);
    int anchors_written = 0;
    /* A whole Offset quaternion passes through to RNA as a rotation when NLA does not remap it,
     * or when all four components pass through (full-influence Replace strip with no playing upper
     * curve for any component). */
    bool quaternion_passes_through = !nla_remapped;
    if (whole_quaternion && nla_remapped) {
      quaternion_passes_through = true;
      for (int i = 0; i < 4; i++) {
        if (!BKE_animsys_nla_remap_channel_passes_through(
                nla_context, *rna_path_id_to_prop, i))
        {
          quaternion_passes_through = false;
          break;
        }
      }
    }
    /* Whether the stack plays `wanted` for `elements`, compared as the key is: a quaternion an
     * Offset layer blends whole as one rotation (by its angle, in double precision as the solver
     * measures it), unless an NLA blend consumes its components; a discrete element raw and
     * exactly; a float within float precision. A non-finite value never plays what was wanted. */
    const auto stack_plays_wanted = [&](const auto &elements) {
      Vector<bool> animated(wanted.size(), false);
      const Vector<float> played = layer_stack_values(
          id_pointer, action, slot->handle, nla_frame, *rna_path_id_to_prop, wanted.size(), animated);
      if (whole_quaternion && quaternion_passes_through) {
        double a[4], b[4], na = 0.0, nb = 0.0, dot = 0.0;
        for (int i = 0; i < 4; i++) {
          a[i] = animated[i] ? played[i] : wanted[i];
          b[i] = wanted[i];
          na += a[i] * a[i];
          nb += b[i] * b[i];
        }
        if (!(na > 0.0 && nb > 0.0 && std::isfinite(na) && std::isfinite(nb))) {
          return false;
        }
        for (int i = 0; i < 4; i++) {
          dot += (a[i] / std::sqrt(na)) * (b[i] / std::sqrt(nb));
        }
        return 2.0 * std::acos(std::min(1.0, std::fabs(dot))) <= 1e-5;
      }
      const bool discrete = ELEM(prop_type, PROP_BOOLEAN, PROP_INT, PROP_ENUM);
      for (const int index : wanted.index_range()) {
        /* A quaternion keyed whole is written whole, so all four components count. */
        const bool asked = whole_quaternion || bool(elements[index]);
        if (!asked || !animated[index]) {
          continue;
        }
        const float p = played[index], w = wanted[index];
        if (!std::isfinite(p) || !std::isfinite(w)) {
          return false;
        }
        if (discrete) {
          /* The raw output exactly: the stack composes the key with the same float steps it
           * played the wanted value with, and an NLA blend or a layer above reads it raw. */
          if (p != w) {
            return false;
          }
        }
        else if (!(fabsf(p - w) <= 1e-5f * fabsf(w) + 1e-6f)) {
          return false;
        }
      }
      return true;
    };
    if (layered && !silent) {
      /* A discrete value shown as the stack plays it (or after forward NLA evaluation when NLA
       * remaps it) is solved as the raw value the Action's layer stack already outputs, so keying
       * what is shown moves no other frame (#layer_keying_targets). Float channels skip the check,
       * and unmasked elements stay untouched. */
      if (ELEM(prop_type, PROP_BOOLEAN, PROP_INT, PROP_ENUM)) {
        Vector<float> raw_targets = rna_values;
        layer_keying_targets(id_pointer,
                             action,
                             slot->handle,
                             nla_frame,
                             *rna_path_id_to_prop,
                             ptr,
                             prop,
                             raw_targets,
                             nla_context,
                             &anim_eval_context,
                             posed);
        for (const int i : rna_values.index_range()) {
          if (rna_values_mask[i]) {
            rna_values[i] = raw_targets[i];
          }
        }
      }
      wanted = rna_values;
      /* A channel no layer below animates is first anchored in the bottom playing layer, at the
       * value that keeps what the stack plays with the key layer as it is, so the key layer starts
       * from the value the channel has instead of its default (the one anchor rule,
       * #layer_keying_anchor). Only the elements this key writes. An anchor its layer cannot hold
       * exactly (the key layer's own key hides what is below, a value a curve keeping whole numbers
       * cannot give) is not written: the key layer then takes the pose over what plays below, and
       * the replay below decides. An anchor its writer refuses refuses the key, and one written is
       * replayed before the key layer is solved over it, so the key never conceals it. */
      if (!(insert_key_flags & (INSERTKEY_AVAILABLE | INSERTKEY_REPLACE))) {
        const std::optional<StringRefNull> anchor_group =
            channel_group.has_value() ? channel_group :
                                        default_channel_group_for_path(&ptr, *rna_path_id_to_prop);
        Map<Layer *, std::pair<Vector<float>, Vector<bool>>> anchor_values;
        for (const int index : rna_values.index_range()) {
          if (!rna_values_mask[index]) {
            continue;
          }
          Layer *anchor = layer_keying_anchor(
              action, *layer, slot->handle, *rna_path_id_to_prop, index);
          if (anchor == nullptr) {
            continue;
          }
          if (prop_subtype == PROP_QUATERNION && rna_values.size() == 4 &&
              anchor->mix_mode() == Layer::MixMode::Offset && anchor != action.layer(0))
          {
            /* The anchor layer blends the rotation whole: a part of it written alone would be
             * completed from the identity there. Anchored only when all four are keyed. */
            bool all = true;
            for (const int element : rna_values.index_range()) {
              all &= bool(rna_values_mask[element]);
            }
            if (!all) {
              continue;
            }
          }
          const auto &solved = anchor_values.lookup_or_add_cb(anchor, [&]() {
            Vector<bool> unsolved(rna_values.size(), false);
            Vector<float> values = layer_keying_values(id_pointer,
                                                       action,
                                                       *anchor,
                                                       slot->handle,
                                                       nla_frame,
                                                       *rna_path_id_to_prop,
                                                       prop,
                                                       rna_values,
                                                       nullptr,
                                                       unsolved,
                                                       true);
            return std::make_pair(std::move(values), std::move(unsolved));
          });
          if (solved.second[index]) {
            continue;
          }
          remember(*anchor, index);
          if (anchor->strips().is_empty()) {
            anchor->strip_add(action, Strip::Type::Keyframe);
          }
          const SingleKeyingResult written = insert_key_layer(
              bmain,
              action,
              *anchor,
              *slot,
              *rna_path_id_to_prop,
              prop_type,
              prop_subtype,
              anchor_group,
              {{nla_frame, solved.first[index]}, index},
              key_settings,
              insert_key_flags_adjusted);
          if (!ELEM(written, SingleKeyingResult::SUCCESS, SingleKeyingResult::NO_KEY_NEEDED)) {
            refused = true;
            break;
          }
          anchored[index] = true;
          anchors_written += written == SingleKeyingResult::SUCCESS ? 1 : 0;
        }
        if (!refused && anchors_written > 0 && !stack_plays_wanted(anchored)) {
          /* The anchors as written do not play what was solved (a writer gave the curve flags that
           * round it, a quaternion's part held by the layer): taken back out, and the key layer
           * takes the pose over what played below before. */
          roll_back(undo);
          undo.clear();
          anchored.fill(false);
          anchors_written = 0;
        }
      }
      if (!refused) {
        Vector<bool> unsolved(rna_values.size(), false);
        rna_values = layer_keying_values(id_pointer,
                                         action,
                                         *layer,
                                         slot->handle,
                                         nla_frame,
                                         *rna_path_id_to_prop,
                                         prop,
                                         rna_values,
                                         nullptr,
                                         unsolved,
                                         true);
        for (const int index : rna_values.index_range()) {
          if (rna_values_mask[index]) {
            /* A requested element no key of this layer gives (Multiply over 0): refused, the
             * replay's tolerance must not pass it. */
            refused |= unsolved[index];
            remember(*layer, index);
          }
        }
      }
    }
    else if (layered) {
      wanted = rna_values;
      for (const int index : rna_values.index_range()) {
        if (rna_values_mask[index]) {
          remember(*layer, index);
        }
      }
    }

    CombinedKeyingResult result;

    const std::optional<StringRefNull> this_rna_path_channel_group =
        channel_group.has_value() ? channel_group :
                                    default_channel_group_for_path(&ptr, *rna_path_id_to_prop);

    if (!refused) {
      result = insert_key_layered_action(bmain,
                                         action,
                                         *layer,
                                         *slot,
                                         prop_type,
                                         prop_subtype,
                                         this_rna_path_channel_group,
                                         *rna_path_id_to_prop,
                                         nla_frame,
                                         rna_values,
                                         insert_key_flags_adjusted,
                                         key_settings,
                                         rna_values_mask);
    }

    if (layered && !refused) {
      /* Every requested element written (or not needed): insert_key_layered_action reports each
       * element outside the mask as not inserted, so only a failure beyond those is this key's. */
      int unmasked = 0;
      for (const int index : wanted.index_range()) {
        unmasked += rna_values_mask[index] ? 0 : 1;
      }
      for (int code = 1; code < int(SingleKeyingResult::_KEYING_RESULT_MAX); code++) {
        const SingleKeyingResult kind = SingleKeyingResult(code);
        const int allowed = kind == SingleKeyingResult::NO_KEY_NEEDED ?
                                std::numeric_limits<int>::max() :
                                (kind == SingleKeyingResult::UNABLE_TO_INSERT_TO_NLA_STACK ? unmasked : 0);
        refused |= result.get_count(kind) > allowed;
      }
      /* What the stack plays now against what was wanted, for the requested elements only (a
       * component another layer owns is not this key's). A key layer at influence 0 plays nothing
       * of its keys, so it takes the posed value as it is and only its writes count. */
      if (!refused && !silent) {
        refused = !stack_plays_wanted(rna_values_mask);
      }
      if (!refused && result.get_count(SingleKeyingResult::SUCCESS) == 0 && changed_curves()) {
        /* An anchor changed what plays (Only Insert Needed left the key layer's own key), or a
         * writer completed a cycle range or added a modifier: the key succeeded, and the Action is
         * tagged as a key is. */
        result.add(SingleKeyingResult::SUCCESS);
      }
    }
    if (refused) {
      roll_back(undo);
      result = CombinedKeyingResult();
      result.add(SingleKeyingResult::UNABLE_TO_INSERT_TO_NLA_STACK);
    }
    for (CurveUndo &saved : undo) {
      if (saved.saved) {
        BKE_fcurve_free(saved.saved);
      }
    }

    combined_result.merge(result);
  }

  BKE_animsys_free_nla_keyframing_context_cache(&nla_cache);

  if (combined_result.get_count(SingleKeyingResult::SUCCESS) > 0) {
    /* NOTE: this is NOT using ID_RECALC_ANIMATION on purpose, because that would be quite annoying
     * in the following case:
     *
     * - Key Cube's loc/rot/scale.
     * - Go to another frame.
     * - Translate, rotate, and scale the cube.
     * - Hover over the loc/rot/scale properties and one by one press 'I' to
     *   insert a key there.
     *
     * If ID_RECALC_ANIMATION were used, keying the location would immediately cause a flush of the
     * animation data, popping the rotation and scale back to their animated values. */
    DEG_id_tag_update(&dna_action->id, ID_RECALC_ANIMATION_NO_FLUSH);

    /* TODO: it's not entirely clear why the action we got wouldn't be the same
     * as the action in AnimData. Further, it's not clear why it would need to
     * be tagged for a depsgraph update regardless. This code is here because it
     * was part of the function this one was refactored from, but at some point
     * this should be investigated and either documented or removed. */
    if (!ELEM(adt->action, nullptr, dna_action)) {
      DEG_id_tag_update(&adt->action->id, ID_RECALC_ANIMATION_NO_FLUSH);
    }
  }

  return combined_result;
}

}  // namespace blender::animrig
