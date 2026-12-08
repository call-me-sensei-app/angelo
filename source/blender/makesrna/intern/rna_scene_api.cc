/* SPDX-FileCopyrightText: 2009 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cmath>
#include <cstdlib>

#include "BLI_kdopbvh.hh"
#include "BLI_path_utils.hh"

#include "RNA_define.hh"
#include "RNA_enum_types.hh"

#include "DNA_scene_types.h"

#include "rna_internal.hh" /* own include */

/** Angelo camera autofocus: room for the names an admission refusal lists. */
#define ANGELO_AUTOFOCUS_NAMES_MAX 1024

#ifdef RNA_RUNTIME

#  include "DNA_anim_types.h"
#  include "DNA_camera_types.h"
#  include "DNA_screen_types.h"

#  include "BLI_array.hh"
#  include "BLI_listbase.hh"
#  include "BLI_math_base.hh"
#  include "BLI_math_matrix_c.hh"
#  include "BLI_math_vector_c.hh"
#  include "BLI_threads.hh"
#  include "BLI_vector.hh"

#  include <cstring>
#  include <string>

#  include "BKE_angelo_stage_links.hh"
#  include "BKE_anim_data.hh"
#  include "BKE_camera_autofocus.hh"
#  include "BKE_editmesh.hh"
#  include "BKE_global.hh"
#  include "BKE_image.hh"
#  include "BKE_image_format.hh"
#  include "BKE_layer.hh"
#  include "BKE_main.hh"
#  include "BKE_report.hh"
#  include "BKE_scene.hh"
#  include "BKE_screen.hh"
#  include "BKE_undo_system.hh"

#  include "DEG_depsgraph_query.hh"

#  include "ED_mesh.hh"
#  include "ED_transform.hh"
#  include "ED_transform_snap_object_context.hh"
#  include "ED_uvedit.hh"

#  include "MOV_write.hh"

#  include "SEQ_prefetch.hh"
#  include "SEQ_sequencer.hh"

#  include "WM_api.hh"
#  include "WM_types.hh"

#  ifdef WITH_PYTHON
#    include "BPY_extern.hh"
#  endif

namespace blender {

/** Angelo camera autofocus: what both sampling entries refuse before building any graph. False,
 * with a report, when the arguments or the moment are not admitted. */
static bool rna_Scene_angelo_autofocus_admitted(Scene *scene,
                                                ReportList *reports,
                                                ViewLayer *view_layer,
                                                Object *camera)
{
  if (!BLI_thread_is_main()) {
    BKE_report(reports, RPT_ERROR, "Autofocus sampling runs on the main thread only");
    return false;
  }
  if (!DEG_is_original(scene) || !DEG_is_original(camera)) {
    BKE_report(
        reports, RPT_ERROR, "Autofocus sampling takes original data, not an evaluated copy");
    return false;
  }
  if (camera->type != OB_CAMERA) {
    BKE_reportf(reports, RPT_ERROR, "Object '%s' is not a camera", camera->id.name + 2);
    return false;
  }
  if (BKE_view_layer_find(scene, view_layer->name) != view_layer) {
    BKE_report(reports, RPT_ERROR, "The view layer is not one of this scene's");
    return false;
  }
  if (BKE_angelo_is_stage_scene(*scene)) {
    /* A stage's evaluation is admitted only through its own routing (BKE_angelo_stage_links.hh).
     */
    BKE_report(reports, RPT_ERROR, "An Angelo stage scene is not sampled");
    return false;
  }
  return true;
}

/** Whether a render or a job could change a scene's frame or data while sampling sets the scene's
 * frame and camera: any render (whichever scene owns it; a Sequencer render sets its strips'
 * source scenes' frames, and the transient render flag is cleared between nested renders), and
 * any running job (the actual jobs, of any owner) outside the few that only read files or draw
 * the interface. A job type added later counts as busy until it is known not to. */
static bool rna_Scene_angelo_autofocus_busy(Main *bmain)
{
  if (G.is_rendering) {
    return true;
  }
  const wmWindowManager *wm = bmain->wm.first();
  if (wm == nullptr) {
    return false;
  }
  /* Jobs that only read files or draw the interface; a preview render is not one of them (an
   * Action preview poses the original rig and evaluates the live graph). */
  return WM_jobs_any_running(wm, [](const eWM_JobType type) {
    return !ELEM(type,
                 WM_JOB_TYPE_LOAD_PREVIEW,
                 WM_JOB_TYPE_FILESEL_READDIR,
                 WM_JOB_TYPE_ASSET_LIBRARY_LOAD,
                 WM_JOB_TYPE_ASSET_LIBRARY_GLOBAL_LISTING_LOAD,
                 WM_JOB_TYPE_SHADER_COMPILATION,
                 WM_JOB_TYPE_STUDIOLIGHT,
                 WM_JOB_TYPE_FSMENU_BOOKMARK_VALIDATE,
                 WM_JOB_TYPE_SEQ_DRAW_THUMBNAIL);
  });
}

static int angelo_autofocus_refusal_code(const bke::camera_autofocus::SampleRefusal refusal)
{
  switch (refusal) {
    case bke::camera_autofocus::SampleRefusal::None:
      return 0;
    case bke::camera_autofocus::SampleRefusal::NotInLayer:
      return 1;
    case bke::camera_autofocus::SampleRefusal::Simulation:
      return 2;
    case bke::camera_autofocus::SampleRefusal::Stage:
      return 3;
    case bke::camera_autofocus::SampleRefusal::Image:
      return 5;
  }
  return 1;
}

static void rna_Scene_angelo_autofocus_admission(Scene *scene,
                                                 Main *bmain,
                                                 ReportList *reports,
                                                 ViewLayer *view_layer,
                                                 Object *camera,
                                                 int *r_code,
                                                 char *r_names)
{
  *r_code = 1;
  r_names[0] = '\0';
  if (!rna_Scene_angelo_autofocus_admitted(scene, reports, view_layer, camera)) {
    return;
  }
  if (rna_Scene_angelo_autofocus_busy(bmain)) {
    *r_code = 4;
    return;
  }
  const bke::camera_autofocus::SampleAdmission admission = bke::camera_autofocus::admit(
      *bmain, *scene, *view_layer, *camera);
  *r_code = angelo_autofocus_refusal_code(admission.refusal);
  /* One name per line, whole names only, within the output's size. */
  size_t used = 0;
  for (const std::string &name : admission.names) {
    if (used + name.size() + 2 > ANGELO_AUTOFOCUS_NAMES_MAX) {
      break;
    }
    memcpy(r_names + used, name.data(), name.size());
    used += name.size();
    r_names[used++] = '\n';
  }
  r_names[used] = '\0';
}

/** Angelo camera autofocus: Bake's frames sampled in a temporary graph (BKE_camera_autofocus.hh).
 */
static void rna_Scene_angelo_autofocus_sample(Scene *scene,
                                              Main *bmain,
                                              ReportList *reports,
                                              ViewLayer *view_layer,
                                              Object *camera,
                                              const float *frames,
                                              const int frames_num,
                                              const int staged,
                                              float **r_distances,
                                              int *r_distances_num,
                                              int **r_following,
                                              int *r_following_num,
                                              float **r_rack_times,
                                              int *r_rack_times_num,
                                              float **r_times,
                                              int *r_times_num)
{
  *r_distances = nullptr;
  *r_following = nullptr;
  *r_rack_times = nullptr;
  *r_times = nullptr;
  *r_distances_num = *r_following_num = *r_rack_times_num = *r_times_num = 0;
  if (!rna_Scene_angelo_autofocus_admitted(scene, reports, view_layer, camera)) {
    return;
  }
  /* The frames as given: the parameter's range is unlimited, so Python never clamps one. */
  for (const int i : IndexRange(frames_num)) {
    if (!std::isfinite(frames[i]) || frames[i] < MINAFRAME || frames[i] > MAXFRAME) {
      BKE_report(reports, RPT_ERROR, "Frames must be finite scene frames");
      return;
    }
  }
  if (rna_Scene_angelo_autofocus_busy(bmain)) {
    BKE_report(reports, RPT_ERROR, "A render or another job is running");
    return;
  }
  /* Staged keys bound for the sample (Bake's check): only this camera's, under the action it had
   * assigned when they were staged (#bke::camera_autofocus::bound). */
  std::optional<bke::camera_autofocus::BoundAction> bound;
  if (staged != 0) {
    if (camera->type == OB_CAMERA && camera->data != nullptr) {
      bound = bke::camera_autofocus::bound(*bmain, *id_cast<Camera *>(camera->data), staged);
    }
    if (!bound) {
      BKE_report(reports,
                 RPT_ERROR,
                 "No keys of this camera are staged under that handle, or the camera changed "
                 "since they were staged");
      return;
    }
  }
  /* Sequencer prefetch evaluates a graph of its own from the same scenes on its own threads:
   * stopped first, as a Sequencer cache invalidation stops it (it starts again when the Sequencer
   * draws), with Python's lock released while it waits, so a prefetch worker inside a Python
   * driver can finish. */
#  ifdef WITH_PYTHON
  BPy_BEGIN_ALLOW_THREADS;
#  endif
  for (Scene &each : bmain->scenes) {
    seq::prefetch_stop(&each);
  }
#  ifdef WITH_PYTHON
  BPy_END_ALLOW_THREADS;
#  endif
  Array<bke::camera_autofocus::FocusSample> samples(frames_num);
  const bke::camera_autofocus::SampleAdmission admission = bke::camera_autofocus::sample(
      *bmain,
      *scene,
      *view_layer,
      *camera,
      Span<float>(frames, frames_num),
      samples,
      bound ? &*bound : nullptr);
  switch (admission.refusal) {
    case bke::camera_autofocus::SampleRefusal::None:
      break;
    case bke::camera_autofocus::SampleRefusal::NotInLayer:
      BKE_reportf(
          reports, RPT_ERROR, "Camera '%s' is not in this view layer", camera->id.name + 2);
      return;
    case bke::camera_autofocus::SampleRefusal::Simulation:
      BKE_reportf(reports,
                  RPT_ERROR,
                  "'%s' simulates (a point cache, particles, rigid bodies, or simulation or bake "
                  "nodes), which is not sampled",
                  admission.names.first().c_str());
      return;
    case bke::camera_autofocus::SampleRefusal::Stage:
      BKE_report(reports, RPT_ERROR, "An Angelo stage scene is part of this evaluation");
      return;
    case bke::camera_autofocus::SampleRefusal::Image:
      BKE_reportf(
          reports,
          RPT_ERROR,
          "Image '%s' has unsaved pixels or packed files that do not match it: save or repack "
          "it first",
          admission.names.first().c_str());
      return;
  }
  *r_distances = MEM_new_array_uninitialized<float>(size_t(frames_num), __func__);
  *r_following = MEM_new_array_uninitialized<int>(size_t(frames_num), __func__);
  *r_rack_times = MEM_new_array_uninitialized<float>(size_t(frames_num), __func__);
  *r_times = MEM_new_array_uninitialized<float>(size_t(frames_num), __func__);
  for (const int i : samples.index_range()) {
    (*r_distances)[i] = samples[i].distance;
    (*r_following)[i] = samples[i].following;
    (*r_rack_times)[i] = samples[i].rack_time;
    (*r_times)[i] = samples[i].time;
  }
  *r_distances_num = *r_following_num = *r_rack_times_num = *r_times_num = frames_num;
}

static void rna_Scene_frame_set(
    Scene *scene, Main *bmain, ReportList *reports, int frame, float subframe)
{
  if (!BLI_thread_is_main() && BKE_undosys_restore_protects_main(bmain)) {
    BKE_report(reports, RPT_ERROR, BKE_undosys_restore_refusal_message());
    return;
  }
  double cfra = double(frame) + double(subframe);

  CLAMP(cfra, MINAFRAME, MAXFRAME);
  BKE_scene_frame_set(scene, cfra);

#  ifdef WITH_PYTHON
  BPy_BEGIN_ALLOW_THREADS;
#  endif

  for (ViewLayer *view_layer = scene->view_layers.first(); view_layer != nullptr;
       view_layer = view_layer->next)
  {
    Depsgraph *depsgraph = BKE_scene_ensure_depsgraph(bmain, scene, view_layer);
    BKE_scene_graph_update_for_newframe(depsgraph);
  }

#  ifdef WITH_PYTHON
  BPy_END_ALLOW_THREADS;
#  endif

  if (BKE_scene_camera_switch_update(scene)) {
    for (bScreen *screen = bmain->screens.first(); screen;
         screen = static_cast<bScreen *>(screen->id.next))
    {
      BKE_screen_view3d_scene_sync(screen, scene);
    }
  }

  /* don't do notifier when we're rendering, avoid some viewport crashes
   * redrawing while the data is being modified for render */
  if (!G.is_rendering) {
    /* can't use NC_SCENE|ND_FRAME because this causes wm_event_do_notifiers to call
     * BKE_scene_graph_update_for_newframe which will lose any un-keyed changes #24690. */
    // WM_main_add_notifier(NC_SCENE|ND_FRAME, scene);

    /* instead just redraw the views */
    WM_main_add_notifier(NC_WINDOW, nullptr);
  }
}

static void rna_Scene_uvedit_aspect(Scene * /*scene*/, Object *ob, float aspect[2])
{
  if ((ob->type == OB_MESH) && (ob->mode == OB_MODE_EDIT)) {
    Mesh *mesh = id_cast<Mesh *>(ob->data);
    if (EDBM_uv_check(mesh)) {
      ED_uvedit_get_aspect(ob, aspect, aspect + 1);
      return;
    }
  }

  aspect[0] = aspect[1] = 1.0f;
}

static void rna_SceneRender_get_frame_path(ID *id,
                                           RenderData *rd,
                                           Main *bmain,
                                           ReportList *reports,
                                           int frame,
                                           bool preview,
                                           const char *view,
                                           char *filepath)
{
  Scene *scene = reinterpret_cast<Scene *>(id);
  const char *suffix = BKE_scene_multiview_view_suffix_get(rd, view);

  /* avoid nullptr pointer */
  if (!suffix) {
    suffix = "";
  }

  if (BKE_imtype_is_movie(rd->im_format.imtype)) {
    BKE_blender_project_read_callback(bmain, [&](const bke::BlenderProject *project) {
      MOV_filepath_from_settings(filepath, scene, project, rd, preview != 0, suffix, reports);
    });
  }
  else {
    bke::path_templates::VariableMap template_variables;
    BKE_blender_project_read_callback(bmain, [&](const bke::BlenderProject *project) {
      BKE_add_template_variables_general(template_variables, &scene->id, project);
    });
    BKE_add_template_variables_for_render_path(template_variables, *scene);

    const char *relbase = BKE_main_blendfile_path(bmain);

    const Vector<bke::path_templates::Error> errors = BKE_image_path_from_imformat(
        filepath,
        rd->pic,
        relbase,
        &template_variables,
        (frame == INT_MIN) ? rd->cfra : frame,
        &rd->im_format,
        (rd->scemode & R_EXTENSION) != 0,
        true,
        suffix);

    if (!errors.is_empty()) {
      BKE_report_path_template_errors(reports, RPT_ERROR, rd->pic, errors);
    }
  }
}

static void rna_Scene_ray_cast(Scene * /*scene*/,
                               Depsgraph *depsgraph,
                               const float origin[3],
                               const float direction[3],
                               float ray_dist,
                               bool *r_success,
                               float r_location[3],
                               float r_normal[3],
                               int *r_index,
                               Object **r_ob,
                               float r_obmat[16])
{
  float direction_unit[3];
  normalize_v3_v3(direction_unit, direction);
  ed::transform::SnapObjectContext *sctx = ed::transform::snap_object_context_create();

  ed::transform::SnapObjectParams snap_object_params{};
  snap_object_params.snap_target_select = SCE_SNAP_TARGET_ALL;
  snap_object_params.ignore_editmode_filtering = true;

  bool ret = ed::transform::snap_object_project_ray_ex(sctx,
                                                       depsgraph,
                                                       nullptr,
                                                       &snap_object_params,
                                                       origin,
                                                       direction_unit,
                                                       &ray_dist,
                                                       r_location,
                                                       r_normal,
                                                       r_index,
                                                       (const Object **)(r_ob),
                                                       (float (*)[4])r_obmat);

  ed::transform::snap_object_context_destroy(sctx);

  if (r_ob != nullptr && *r_ob != nullptr) {
    *r_ob = DEG_get_original(*r_ob);
  }

  if (ret) {
    *r_success = true;
  }
  else {
    *r_success = false;

    unit_m4(reinterpret_cast<float (*)[4]>(r_obmat));
    zero_v3(r_location);
    zero_v3(r_normal);
  }
}

static void rna_Scene_sequencer_editing_free(Scene *scene)
{
  seq::editing_free(scene, true);
}

}  // namespace blender

#else

namespace blender {

/** Angelo camera autofocus: angelo_autofocus_admission's answers. */
static const EnumPropertyItem angelo_autofocus_admission_items[] = {
    {0, "OK", 0, "OK", "The frames can be sampled"},
    {1, "NOT_IN_LAYER", 0, "Not in Layer", "The camera is not in the view layer's graph"},
    {2,
     "SIMULATION",
     0,
     "Simulation",
     "An evaluated object simulates (a point cache, particles, rigid bodies, or simulation or "
     "bake nodes)"},
    {3, "STAGE", 0, "Stage", "An Angelo stage scene is part of the evaluation"},
    {4, "BUSY", 0, "Busy", "A render or a job is running that could change a scene meanwhile"},
    {5,
     "IMAGE",
     0,
     "Image",
     "An evaluated image has unsaved pixels or packed files that do not match it"},
    {0, nullptr, 0, nullptr, nullptr},
};

void RNA_api_scene(StructRNA *srna)
{
  FunctionRNA *func;
  PropertyRNA *parm;

  func = RNA_def_function(srna, "frame_set", "rna_Scene_frame_set");
  RNA_def_function_ui_description(
      func, "Set scene frame updating all objects and view layers immediately");
  parm = RNA_def_int(
      func, "frame", 0, MINAFRAME, MAXFRAME, "", "Frame number to set", MINAFRAME, MAXFRAME);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  RNA_def_float(
      func, "subframe", 0.0, 0.0, 1.0, "", "Subframe time, between 0.0 and 1.0", 0.0, 1.0);
  RNA_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_REPORTS);

  func = RNA_def_function(
      srna, "angelo_autofocus_admission", "rna_Scene_angelo_autofocus_admission");
  RNA_def_function_ui_description(
      func,
      "Whether angelo_autofocus_sample would sample a camera in a view layer of this scene now, "
      "judged against every object its graph evaluates; building that graph resolves driver paths "
      "on original data, as any relations rebuild does (Angelo camera autofocus, Bake Autofocus: "
      "stated limits)");
  RNA_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_REPORTS);
  parm = RNA_def_pointer(func, "view_layer", "ViewLayer", "", "The view layer to evaluate");
  RNA_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = RNA_def_pointer(func, "camera", "Object", "", "The camera object");
  RNA_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = RNA_def_enum(func, "code", angelo_autofocus_admission_items, 0, "Code", "The answer");
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_OUTPUT);
  parm = RNA_def_string(func,
                        "names",
                        nullptr,
                        ANGELO_AUTOFOCUS_NAMES_MAX,
                        "Names",
                        "The objects a refusal is about, one per line");
  RNA_def_parameter_flags(parm, PROP_THICK_WRAP, PARM_OUTPUT);

  func = RNA_def_function(srna, "angelo_autofocus_sample", "rna_Scene_angelo_autofocus_sample");
  RNA_def_function_ui_description(
      func,
      "What a camera focuses at in each frame, in order, sampled in a temporary graph of a view "
      "layer of this scene: the scene's frame and every original value stay as they were (except "
      "what an image's first read always initializes); it runs no frame-change "
      "handler and refuses what angelo_autofocus_admission refuses (Angelo camera autofocus, "
      "Bake Autofocus)");
  RNA_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_REPORTS);
  parm = RNA_def_pointer(func, "view_layer", "ViewLayer", "", "The view layer to evaluate");
  RNA_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = RNA_def_pointer(func, "camera", "Object", "", "The camera object");
  RNA_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  /* Unlimited here, so Python passes every frame as given; the function refuses one outside the
   * scene's frame limits instead of clamping it. */
  parm = RNA_def_float_array(func,
                             "frames",
                             1,
                             nullptr,
                             -FLT_MAX,
                             FLT_MAX,
                             "",
                             "Scene frames, in order",
                             MINAFRAME,
                             MAXFRAME);
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_REQUIRED);
  RNA_def_int(func,
              "staged",
              0,
              0,
              INT_MAX,
              "",
              "Keys of this camera staged by Camera.angelo_autofocus_stage, bound for the sample "
              "(the camera's own Focus Distance curve holds them, or its new action is bound, "
              "swapped in without a tag and put back), autofocus and the focus object off; 0 for "
              "none",
              0,
              INT_MAX);
  parm = RNA_def_float_array(
      func, "distances", 1, nullptr, 0.0f, FLT_MAX, "", "Distance in focus", 0.0f, FLT_MAX);
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_OUTPUT);
  parm = RNA_def_int_array(
      func, "following", 1, nullptr, 0, 1, "", "Autofocus on in that frame", 0, 1);
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_OUTPUT);
  parm = RNA_def_float_array(
      func, "rack_times", 1, nullptr, 0.0f, FLT_MAX, "", "Rack time in that frame", 0.0f, FLT_MAX);
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_OUTPUT);
  parm = RNA_def_float_array(func,
                             "times",
                             1,
                             nullptr,
                             -FLT_MAX,
                             FLT_MAX,
                             "",
                             "Animation time of the frame",
                             -FLT_MAX,
                             FLT_MAX);
  RNA_def_parameter_flags(parm, PROP_DYNAMIC, PARM_OUTPUT);

  func = RNA_def_function(srna, "uvedit_aspect", "rna_Scene_uvedit_aspect");
  RNA_def_function_ui_description(func, "Get uv aspect for current object");
  parm = RNA_def_pointer(func, "object", "Object", "", "Object");
  RNA_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = RNA_def_float_vector(
      func, "result", 2, nullptr, 0.0f, FLT_MAX, "", "aspect", 0.0f, FLT_MAX);
  RNA_def_parameter_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  RNA_def_function_output(func, parm);

  /* Ray Cast */
  func = RNA_def_function(srna, "ray_cast", "rna_Scene_ray_cast");
  RNA_def_function_ui_description(func, "Cast a ray onto evaluated geometry in world-space");

  parm = RNA_def_pointer(func, "depsgraph", "Depsgraph", "", "The current dependency graph");
  RNA_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  /* ray start and end */
  parm = RNA_def_float_vector(func, "origin", 3, nullptr, -FLT_MAX, FLT_MAX, "", "", -1e4, 1e4);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = RNA_def_float_vector(func, "direction", 3, nullptr, -FLT_MAX, FLT_MAX, "", "", -1e4, 1e4);
  RNA_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  RNA_def_float(func,
                "distance",
                BVH_RAYCAST_DIST_MAX,
                0.0,
                BVH_RAYCAST_DIST_MAX,
                "",
                "Maximum distance",
                0.0,
                BVH_RAYCAST_DIST_MAX);
  /* return location and normal */
  parm = RNA_def_boolean(func, "result", false, "", "");
  RNA_def_function_output(func, parm);
  parm = RNA_def_float_vector(func,
                              "location",
                              3,
                              nullptr,
                              -FLT_MAX,
                              FLT_MAX,
                              "Location",
                              "The hit location of this ray cast",
                              -1e4,
                              1e4);
  RNA_def_parameter_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  RNA_def_function_output(func, parm);
  parm = RNA_def_float_vector(func,
                              "normal",
                              3,
                              nullptr,
                              -FLT_MAX,
                              FLT_MAX,
                              "Normal",
                              "The face normal at the ray cast hit location",
                              -1e4,
                              1e4);
  RNA_def_parameter_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  RNA_def_function_output(func, parm);
  parm = RNA_def_int(
      func, "index", 0, 0, 0, "", "The face index, -1 when original data isn't available", 0, 0);
  RNA_def_function_output(func, parm);
  parm = RNA_def_pointer(func,
                         "object",
                         "Object",
                         "",
                         "The original (un-evaluated) object that was hit. "
                         "Note that ``location``, ``normal``, and ``index`` "
                         "correspond to the evaluated object's mesh.");
  RNA_def_function_output(func, parm);
  parm = RNA_def_float_matrix(func, "matrix", 4, 4, nullptr, 0.0f, 0.0f, "", "Matrix", 0.0f, 0.0f);
  RNA_def_function_output(func, parm);

  /* Sequencer. */
  func = RNA_def_function(srna, "sequence_editor_create", "seq::editing_ensure");
  RNA_def_function_ui_description(func, "Ensure sequence editor is valid in this scene");
  parm = RNA_def_pointer(func, "sequence_editor", "SequenceEditor", "", "Sequence editor data");
  RNA_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  RNA_def_function_return(func, parm);

  func = RNA_def_function(srna, "sequence_editor_clear", "rna_Scene_sequencer_editing_free");
  RNA_def_function_ui_description(func, "Clear sequence editor in this scene");
}

void RNA_api_scene_render(StructRNA *srna)
{
  FunctionRNA *func;
  PropertyRNA *parm;

  func = RNA_def_function(srna, "frame_path", "rna_SceneRender_get_frame_path");
  RNA_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_MAIN | FUNC_USE_REPORTS);
  RNA_def_function_ui_description(
      func, "Return the absolute path to the filename to be written for a given frame");
  RNA_def_int(func,
              "frame",
              INT_MIN,
              INT_MIN,
              INT_MAX,
              "",
              "Frame number to use, if unset the current frame will be used",
              MINAFRAME,
              MAXFRAME);
  RNA_def_boolean(func, "preview", false, "Preview", "Use preview range");
  RNA_def_string_file_path(func,
                           "view",
                           nullptr,
                           FILE_MAX,
                           "View",
                           "The name of the view to use to replace the \"%\" chars");
  parm = RNA_def_string_file_path(func,
                                  "filepath",
                                  nullptr,
                                  FILE_MAX,
                                  "File Path",
                                  "The resulting filepath from the scenes render settings");
  RNA_def_parameter_flags(
      parm, PROP_THICK_WRAP, ParameterFlag(0)); /* needed for string return value */
  RNA_def_function_output(func, parm);
}

}  // namespace blender

#endif
