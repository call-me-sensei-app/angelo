/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>
#include <cstring>

#include "RNA_define.hh"

#include "rna_internal.hh" /* own include */

#ifdef RNA_RUNTIME

#  include "DNA_scene_types.h"

#  include "BLI_math_vector_c.hh"

#  include "DNA_anim_types.h"

#  include "BKE_anim_data.hh"
#  include "BKE_camera.h"
#  include "BKE_camera_autofocus.hh"
#  include "BKE_context.hh"
#  include "BKE_object.hh"
#  include "BKE_report.hh"

#  include "BLI_array.hh"
#  include "BLI_threads.hh"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"

#  include "MEM_guardedalloc.h"

#  include "WM_api.hh"
#  include "WM_types.hh"

#  include <cmath>

namespace blender {

static void rna_camera_view_frame(Camera *camera,
                                  Scene *scene,
                                  float r_vec1[3],
                                  float r_vec2[3],
                                  float r_vec3[3],
                                  float r_vec4[3])
{
  float vec[4][3];

  BKE_camera_view_frame(scene, camera, vec);

  copy_v3_v3(r_vec1, vec[0]);
  copy_v3_v3(r_vec2, vec[1]);
  copy_v3_v3(r_vec3, vec[2]);
  copy_v3_v3(r_vec4, vec[3]);
}

static float rna_camera_angelo_autofocus_rack(Camera *camera,
                                              const float previous,
                                              const float target,
                                              const float seconds,
                                              const float rack_time)
{
  /* A negative rack time (the default) means this camera's own; Bake passes each frame's evaluated
   * one, since the rack time may be animated. */
  return bke::camera_autofocus::rack_follow(
      previous, target, seconds, rack_time < 0.0f ? camera->dof.autofocus_rack_time : rack_time);
}

/** Bake Autofocus's staged keys, by handle (BKE_camera_autofocus.hh, #bke::camera_autofocus). */
static void rna_camera_angelo_autofocus_stage(Camera *camera,
                                              Main *bmain,
                                              ReportList *reports,
                                              const float *times,
                                              const int times_num,
                                              const float *values,
                                              const int values_num,
                                              int *r_handle,
                                              bool *r_failed,
                                              float *r_failed_time)
{
  *r_handle = 0;
  *r_failed = false;
  *r_failed_time = 0.0f;
  if (!BLI_thread_is_main()) {
    BKE_report(reports, RPT_ERROR, "Bake keys are staged on the main thread only");
    return;
  }
  if (times_num == 0 || times_num != values_num || ID_IS_LINKED(&camera->id)) {
    BKE_report(reports, RPT_ERROR, "Staging needs as many values as times, on local camera data");
    return;
  }
  for (const int i : IndexRange(times_num)) {
    if (!std::isfinite(times[i]) || !std::isfinite(values[i]) ||
        (i > 0 && times[i] <= times[i - 1]))
    {
      BKE_report(reports, RPT_ERROR, "Staging needs finite values at increasing times");
      return;
    }
  }
  const bke::camera_autofocus::Staged staged = bke::camera_autofocus::stage(
      *bmain, *camera, Span<float>(times, times_num), Span<float>(values, values_num));
  switch (staged.refusal) {
    case bke::camera_autofocus::StageRefusal::None:
      break;
    case bke::camera_autofocus::StageRefusal::NotOriginal:
      BKE_report(reports,
                 RPT_ERROR,
                 "Only the file's own, editable camera data and action take Bake keys (not an "
                 "evaluated copy, linked or overridden data)");
      return;
    case bke::camera_autofocus::StageRefusal::NoAction:
      BKE_report(reports,
                 RPT_ERROR,
                 "The camera data has no action: key its Focus Distance once before baking");
      return;
    case bke::camera_autofocus::StageRefusal::NoSlot:
      BKE_report(reports, RPT_ERROR, "The camera data's action has no slot assigned");
      return;
    case bke::camera_autofocus::StageRefusal::SharedSlot:
      BKE_report(reports, RPT_ERROR, "The camera data's animation slot also animates other data");
      return;
    case bke::camera_autofocus::StageRefusal::SharedData:
      BKE_report(reports, RPT_ERROR, "Other objects use this camera data");
      return;
    case bke::camera_autofocus::StageRefusal::NotKeyframed:
      BKE_report(reports,
                 RPT_ERROR,
                 "The camera's Focus Distance curve is baked to samples or is a driver");
      return;
    case bke::camera_autofocus::StageRefusal::DestinationLayer:
      BKE_report(reports,
                 RPT_ERROR,
                 "Bake keys into the camera data's action only when it has at most one animation layer, "
                 "which plays (not muted, influence above 0), with at most one keyframe strip, which "
                 "covers every frame with no time offset (Bake makes a missing layer and strip)");
      return;
  }
  *r_handle = staged.handle;
  *r_failed = staged.failed_time.has_value();
  *r_failed_time = staged.failed_time.value_or(0.0f);
}

static void rna_camera_angelo_autofocus_evaluate(Camera *camera,
                                                 Main *bmain,
                                                 ReportList *reports,
                                                 const int handle,
                                                 const float *times,
                                                 const int times_num,
                                                 float **r_played,
                                                 int *r_played_num)
{
  *r_played = nullptr;
  *r_played_num = 0;
  if (!BLI_thread_is_main()) {
    BKE_report(reports, RPT_ERROR, "Staged keys are read on the main thread only");
    return;
  }
  Array<float> values(times_num);
  if (!bke::camera_autofocus::evaluate(
          *bmain, *camera, handle, Span<float>(times, times_num), values))
  {
    BKE_report(reports,
               RPT_ERROR,
               "No keys of this camera are staged under that handle, or the camera changed since "
               "they were staged");
    return;
  }
  *r_played = MEM_new_array_uninitialized<float>(size_t(times_num), __func__);
  std::copy(values.begin(), values.end(), *r_played);
  *r_played_num = times_num;
}

static bool rna_camera_angelo_autofocus_publish(Camera *camera, Main *bmain, const int handle)
{
  if (!BLI_thread_is_main()) {
    return false;
  }
  const AnimData *adt_before = BKE_animdata_from_id(&camera->id);
  bAction *own = adt_before != nullptr ? adt_before->action : nullptr;
  switch (bke::camera_autofocus::publish(*bmain, *camera, handle)) {
    case bke::camera_autofocus::Published::Refused:
      return false;
    case bke::camera_autofocus::Published::SwappedIntoNewCurve:
      /* As making a curve (and any channelbag) in an action tags (Channelbag::fcurve_create). */
      DEG_relations_tag_update(bmain);
      ATTR_FALLTHROUGH;
    case bke::camera_autofocus::Published::Swapped:
      /* As a key edit of the curve tags (rna_fcurve.cc rna_tag_animation_update). */
      DEG_id_tag_update_ex(bmain, &own->id, ID_RECALC_ANIMATION);
      DEG_id_tag_update_ex(bmain, &camera->id, ID_RECALC_ANIMATION);
      WM_main_add_notifier(NC_ANIMATION | ND_KEYFRAME | NA_EDITED, nullptr);
      return true;
  }
  return false;
}

static bool rna_camera_angelo_autofocus_discard(Camera *camera, const int handle)
{
  return BLI_thread_is_main() && bke::camera_autofocus::discard(*camera, handle);
}

}  // namespace blender

#else

namespace blender {

void RNA_api_camera(StructRNA *srna)
{
  FunctionRNA *func;
  PropertyRNA *parm;

  func = RNA_def_function(srna, "view_frame", "rna_camera_view_frame");
  RNA_def_function_ui_description(
      func, "Return 4 points for the cameras frame (before object transformation)");

  RNA_def_pointer(func,
                  "scene",
                  "Scene",
                  "",
                  "Scene to use for aspect calculation, when omitted 1:1 aspect is used");

  /* return location and normal */
  parm = RNA_def_float_vector(
      func, "result_1", 3, nullptr, -FLT_MAX, FLT_MAX, "Result", nullptr, -1e4, 1e4);
  RNA_def_property_flag(parm, PROP_THICK_WRAP);
  RNA_def_function_output(func, parm);

  parm = RNA_def_float_vector(
      func, "result_2", 3, nullptr, -FLT_MAX, FLT_MAX, "Result", nullptr, -1e4, 1e4);
  RNA_def_property_flag(parm, PROP_THICK_WRAP);
  RNA_def_function_output(func, parm);

  parm = RNA_def_float_vector(
      func, "result_3", 3, nullptr, -FLT_MAX, FLT_MAX, "Result", nullptr, -1e4, 1e4);
  RNA_def_property_flag(parm, PROP_THICK_WRAP);
  RNA_def_function_output(func, parm);

  parm = RNA_def_float_vector(
      func, "result_4", 3, nullptr, -FLT_MAX, FLT_MAX, "Result", nullptr, -1e4, 1e4);
  RNA_def_property_flag(parm, PROP_THICK_WRAP);
  RNA_def_function_output(func, parm);

  func = RNA_def_function(srna, "angelo_autofocus_rack", "rna_camera_angelo_autofocus_rack");
  RNA_def_function_ui_description(func,
                                  "The focus distance after following from a previous distance "
                                  "towards a target for some seconds with this camera's rack "
                                  "time (the rule Bake Autofocus keys with)");
  parm = RNA_def_float(func, "previous", 1.0f, 0.0f, FLT_MAX, "Previous", "", 0.0f, 1e4f);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = RNA_def_float(func, "target", 1.0f, 0.0f, FLT_MAX, "Target", "", 0.0f, 1e4f);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = RNA_def_float(func, "seconds", 0.0f, 0.0f, FLT_MAX, "Seconds", "", 0.0f, 1e4f);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  RNA_def_float(func,
                "rack_time",
                -1.0f,
                -1.0f,
                FLT_MAX,
                "Rack Time",
                "Rack time to follow with (negative: this camera's)",
                -1.0f,
                60.0f);
  parm = RNA_def_float(func, "distance", 0.0f, 0.0f, FLT_MAX, "Distance", "", 0.0f, 1e4f);
  RNA_def_function_return(func, parm);

  func = RNA_def_function(srna, "angelo_autofocus_stage", "rna_camera_angelo_autofocus_stage");
  RNA_def_function_ui_description(
      func,
      "Stage Bake Autofocus's Focus Distance keys natively, outside the file, under a handle: "
      "nothing in the file or any live graph changes or is tagged until they are published or "
      "discarded; only this camera's angelo_autofocus functions and the sampler reach them, and "
      "they are refused once the camera changes");
  RNA_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_REPORTS);
  parm = RNA_def_float_array(
      func, "times", 1, nullptr, -FLT_MAX, FLT_MAX, "", "Animation times, increasing", -1e6, 1e6);
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_REQUIRED);
  parm = RNA_def_float_array(
      func, "distances", 1, nullptr, -FLT_MAX, FLT_MAX, "", "Focus distances", 0.0f, 1e4f);
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_REQUIRED);
  parm = RNA_def_int(
      func, "handle", 0, 0, INT_MAX, "", "The staged keys (publish or discard them)", 0, INT_MAX);
  RNA_def_function_output(func, parm);
  parm = RNA_def_boolean(func, "failed", false, "", "The keys could not all be written");
  RNA_def_function_output(func, parm);
  parm = RNA_def_float(func,
                       "failed_time",
                       0.0f,
                       -FLT_MAX,
                       FLT_MAX,
                       "",
                       "Time of the first key that differs",
                       -1e6,
                       1e6);
  RNA_def_function_output(func, parm);

  func = RNA_def_function(
      srna, "angelo_autofocus_evaluate", "rna_camera_angelo_autofocus_evaluate");
  RNA_def_function_ui_description(
      func, "What the staged Focus Distance curve plays at each time (its modifiers included)");
  RNA_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_REPORTS);
  parm = RNA_def_int(func, "handle", 0, 0, INT_MAX, "", "Staged keys of this camera", 0, INT_MAX);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = RNA_def_float_array(
      func, "times", 1, nullptr, -FLT_MAX, FLT_MAX, "", "Animation times", -1e6, 1e6);
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_REQUIRED);
  parm = RNA_def_float_array(
      func, "played", 1, nullptr, -FLT_MAX, FLT_MAX, "", "The curve's values", -FLT_MAX, FLT_MAX);
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_OUTPUT);

  func = RNA_def_function(srna, "angelo_autofocus_publish", "rna_camera_angelo_autofocus_publish");
  RNA_def_function_ui_description(
      func,
      "Publish staged keys in one step that completes or changes nothing: the camera's own Focus "
      "Distance curve takes them whole (made first, when its slot has none)");
  RNA_def_function_flag(func, FUNC_USE_MAIN);
  parm = RNA_def_int(func, "handle", 0, 0, INT_MAX, "", "Staged keys of this camera", 0, INT_MAX);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = RNA_def_boolean(func, "published", false, "", "Whether they were published");
  RNA_def_function_return(func, parm);

  func = RNA_def_function(srna, "angelo_autofocus_discard", "rna_camera_angelo_autofocus_discard");
  RNA_def_function_ui_description(
      func, "Free staged keys this camera staged (no tag, nothing else freed)");
  parm = RNA_def_int(func, "handle", 0, 0, INT_MAX, "", "Staged keys", 0, INT_MAX);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = RNA_def_boolean(
      func, "discarded", false, "", "Whether they were staged and are now freed");
  RNA_def_function_return(func, parm);
}

}  // namespace blender

#endif
