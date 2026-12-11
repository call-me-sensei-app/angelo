/* SPDX-FileCopyrightText: Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edphys
 */

#include <cstdlib>
#include <cstring>
#include <sys/stat.h>

#include "MEM_guardedalloc.h"

/* types */
#include "DNA_object_types.h"

#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_string_utf8.hh"
#include "BLI_time.hh"
#include "BLI_utildefines.hh"

#include "BLT_translation.hh"

#include "BKE_context.hh"
#include "BKE_fluid.h"
#include "BKE_global.hh"
#include "BKE_main.hh"
#include "BKE_modifier.hh"
#include "BKE_angelo_writer_inputs.hh"
#include "BKE_report.hh"
#include "BKE_screen.hh"

#include "DEG_depsgraph.hh"

#include "ED_object.hh"
#include "ED_screen.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "physics_intern.hh" /* own include */

#include "DNA_fluid_types.h"
#include "DNA_scene_types.h"

namespace blender {

#ifdef WITH_FLUID
void manta_cache_directory(char (&directory)[FILE_MAX], const char *base, const char *subdirectory);
#endif

#define FLUID_JOB_BAKE_ALL "FLUID_OT_bake_all"
#define FLUID_JOB_BAKE_DATA "FLUID_OT_bake_data"
#define FLUID_JOB_BAKE_NOISE "FLUID_OT_bake_noise"
#define FLUID_JOB_BAKE_MESH "FLUID_OT_bake_mesh"
#define FLUID_JOB_BAKE_PARTICLES "FLUID_OT_bake_particles"
#define FLUID_JOB_BAKE_GUIDES "FLUID_OT_bake_guides"
#define FLUID_JOB_FREE_ALL "FLUID_OT_free_all"
#define FLUID_JOB_FREE_DATA "FLUID_OT_free_data"
#define FLUID_JOB_FREE_NOISE "FLUID_OT_free_noise"
#define FLUID_JOB_FREE_MESH "FLUID_OT_free_mesh"
#define FLUID_JOB_FREE_PARTICLES "FLUID_OT_free_particles"
#define FLUID_JOB_FREE_GUIDES "FLUID_OT_free_guides"
#define FLUID_JOB_BAKE_PAUSE "FLUID_OT_pause_bake"

struct FluidJob {
  /* from wmJob */
  void *owner;
  bool *stop, *do_update;
  float *progress;
  const char *type;
  const char *name;

  Main *bmain;
  Scene *scene;
  Depsgraph *depsgraph;
  Object *ob;

  FluidModifierData *fmd;

  int success;
  double start;

  int *pause_frame;
  bool interface_locked;
  bool started;
  bool cache_write_failed;
};

static inline bool fluid_is_bake_all(FluidJob *job)
{
  return STREQ(job->type, FLUID_JOB_BAKE_ALL);
}
static inline bool fluid_is_bake_data(FluidJob *job)
{
  return STREQ(job->type, FLUID_JOB_BAKE_DATA);
}
static inline bool fluid_is_bake_noise(FluidJob *job)
{
  return STREQ(job->type, FLUID_JOB_BAKE_NOISE);
}
static inline bool fluid_is_bake_mesh(FluidJob *job)
{
  return STREQ(job->type, FLUID_JOB_BAKE_MESH);
}
static inline bool fluid_is_bake_particle(FluidJob *job)
{
  return STREQ(job->type, FLUID_JOB_BAKE_PARTICLES);
}
static inline bool fluid_is_bake_guiding(FluidJob *job)
{
  return STREQ(job->type, FLUID_JOB_BAKE_GUIDES);
}
static inline bool fluid_is_free_all(FluidJob *job)
{
  return STREQ(job->type, FLUID_JOB_FREE_ALL);
}
static inline bool fluid_is_free_data(FluidJob *job)
{
  return STREQ(job->type, FLUID_JOB_FREE_DATA);
}
static inline bool fluid_is_free_noise(FluidJob *job)
{
  return STREQ(job->type, FLUID_JOB_FREE_NOISE);
}
static inline bool fluid_is_free_mesh(FluidJob *job)
{
  return STREQ(job->type, FLUID_JOB_FREE_MESH);
}
static inline bool fluid_is_free_particles(FluidJob *job)
{
  return STREQ(job->type, FLUID_JOB_FREE_PARTICLES);
}
static inline bool fluid_is_free_guiding(FluidJob *job)
{
  return STREQ(job->type, FLUID_JOB_FREE_GUIDES);
}

static bool fluid_job_init(
    bContext *C, FluidJob *job, wmOperator *op, char *error_msg, int error_msg_maxncpy)
{
  FluidModifierData *fmd = nullptr;
  FluidDomainSettings *fds;
  Object *ob = ed::object::context_active_object(C);

  fmd = reinterpret_cast<FluidModifierData *>(BKE_modifiers_findby_type(ob, eModifierType_Fluid));
  if (!fmd) {
    BLI_strncpy_utf8(error_msg, N_("No Fluid modifier found"), error_msg_maxncpy);
    return false;
  }
  fds = fmd->domain;
  if (!fds) {
    BLI_strncpy_utf8(error_msg, N_("Invalid domain"), error_msg_maxncpy);
    return false;
  }
  if (fds->cache_flag & (FLUID_DOMAIN_BAKING_DATA | FLUID_DOMAIN_BAKING_NOISE |
                         FLUID_DOMAIN_BAKING_MESH | FLUID_DOMAIN_BAKING_PARTICLES))
  {
    BKE_report(op->reports, RPT_ERROR, "Pending bake jobs found");
    return false;
  }

  job->bmain = CTX_data_main(C);
  job->scene = CTX_data_scene(C);
  job->depsgraph = CTX_data_depsgraph_pointer(C);
  job->ob = ob;
  job->fmd = fmd;
  job->type = op->type->idname;
  job->name = op->type->name;

  return true;
}

static bool fluid_validate_paths(FluidJob *job, ReportList *reports)
{
  FluidDomainSettings *fds = job->fmd->domain;
  char temp_dir[FILE_MAX];
  STRNCPY(temp_dir, fds->cache_directory);

  const char *relbase = BKE_modifier_path_relbase(job->bmain, job->ob);

  /* We do not accept empty paths, they can end in random places silently, see #51176. */
  const bool use_default = temp_dir[0] == '\0';
  if (use_default) {
    char cache_name[64];
    BKE_fluid_cache_new_name_for_current_session(sizeof(cache_name), cache_name);
    BKE_modifier_path_init(temp_dir, sizeof(temp_dir), cache_name);
  }

  const bool is_relative = BLI_path_abs(temp_dir, relbase);

  if (!BLI_is_dir(temp_dir)) {
    if (const char *refusal = angelo_writers::refusal_folder(
            temp_dir, BKE_fluid_angelo_cache_inputs(job->ob, fds)))
    {
      BKE_angelo_report_write_error(reports, refusal, temp_dir);
      return false;
    }
  }

  /* Ensure whole path exists */
  const bool dir_exists = BLI_dir_create_recursive(temp_dir);

  /* We change path to some presumably valid default value, but do not allow bake process to
   * continue, this gives user chance to set manually another path. */
  if (!dir_exists) {
    char cache_name[64];
    BKE_fluid_cache_new_name_for_current_session(sizeof(cache_name), cache_name);
    BKE_modifier_path_init(fds->cache_directory, sizeof(fds->cache_directory), cache_name);

    BKE_reportf(reports,
                RPT_ERROR,
                "Fluid: Could not create cache directory '%s', reset to default '%s'",
                temp_dir,
                fds->cache_directory);

    /* Ensure whole path exists and is writable. */
    if (!BLI_dir_create_recursive(temp_dir)) {
      BKE_reportf(reports,
                  RPT_ERROR,
                  "Fluid: Could not use default cache directory '%s', "
                  "please define a valid cache path manually",
                  temp_dir);
      return false;
    }
    /* Copy final dir back into domain settings */
    BLI_strncpy(fds->cache_directory, temp_dir, FILE_MAXDIR);

    return false;
  }

  /* Change path back to is original state (ie relative or absolute). */
  if (is_relative) {
    BLI_path_rel(temp_dir, relbase);
  }

  /* Copy final dir back into domain settings only when filling an empty default path; overwriting
   * an explicit path with BLI_path_abs's slash-normalized copy on Windows would invalidate the
   * writer guard's recorded string digest for FluidDomainSettings.cache_directory. */
  if (use_default) {
    BLI_strncpy(fds->cache_directory, temp_dir, FILE_MAXDIR);
    BKE_reportf(reports, RPT_WARNING, "Fluid: Empty cache path, reset to default '%s'", temp_dir);
  }
  return true;
}

static void fluid_job_free(void *customdata)
{
  FluidJob *job = static_cast<FluidJob *>(customdata);
  MEM_delete(job);
}

static FluidJob *fluid_job_create(bContext *C, wmOperator *op)
{
  FluidJob *job = MEM_new_zeroed<FluidJob>("FluidJob");
  char error_msg[256] = "\0";

  if (!fluid_job_init(C, job, op, error_msg, sizeof(error_msg))) {
    if (error_msg[0]) {
      BKE_report(op->reports, RPT_ERROR, error_msg);
    }
    fluid_job_free(job);
    return nullptr;
  }
  WM_report_banners_cancel(job->bmain);
  return job;
}

/**
 * Angelo: a fluid job's end report, as #WM_global_reportf showed it (the format and the job's name
 * translated for the person), with Blender's English beside it (#Report::message_untranslated):
 * the name is translated in the operator context, which the report code cannot undo. Takes and
 * frees both texts.
 */
static void fluid_job_report_texts(const eReportType type,
                                   char *message,
                                   char *message_untranslated)
{
  WM_global_report_translated(type, RPT_(message), message_untranslated);
  MEM_delete(message_untranslated);
  MEM_delete(message);
}

/**
 * `format` is an `N_` message ID literal whose first conversion is the job's name; the English
 * text is formatted from the literal, so the compiler checks the arguments against it. The
 * arguments are evaluated twice: pass values, never calls (both texts must say the same).
 */
#define FLUID_JOB_REPORT(job, type, format, ...) \
  fluid_job_report_texts((type), \
                         BLI_sprintfN(RPT_(format), \
                                      CTX_RPT_(BLT_I18NCONTEXT_OPERATOR_DEFAULT, (job)->name), \
                                      __VA_ARGS__), \
                         BLI_sprintfN(format, (job)->name, __VA_ARGS__))

static void fluid_bake_sequence(FluidJob *job, const angelo_writers::RefusalScope &writes)
{
  FluidDomainSettings *fds = job->fmd->domain;
  Scene *scene = job->scene;
  int frame = 1, orig_frame;
  int frames;
  int *pause_frame = nullptr;
  bool is_first_frame;

  frames = fds->cache_frame_end - fds->cache_frame_start + 1;

  if (frames <= 0) {
    STRNCPY_UTF8(fds->error, N_("No frames to bake"));
    job->success = 0;
    return;
  }

  /* Show progress bar. */
  if (job->do_update) {
    *(job->do_update) = true;
  }

  /* Get current pause frame (pointer) - depending on bake type. */
  pause_frame = job->pause_frame;

  /* Set frame to start point (depending on current pause frame value). */
  is_first_frame = ((*pause_frame) == 0);
  frame = is_first_frame ? fds->cache_frame_start : (*pause_frame);

  /* Save orig frame and update scene frame. */
  orig_frame = scene->r.cfra;
  scene->r.cfra = frame;

  /* Loop through selected frames. */
  for (; frame <= fds->cache_frame_end; frame++) {
    const float progress = (frame - fds->cache_frame_start) / float(frames);

    /* Keep track of pause frame - needed to init future loop. */
    (*pause_frame) = frame;

    /* If user requested stop, quit baking. */
    if (G.is_break) {
      job->success = 0;
      return;
    }

    /* Update progress bar. */
    if (job->do_update) {
      *(job->do_update) = true;
    }
    if (job->progress) {
      *(job->progress) = progress;
    }

    scene->r.cfra = frame;

    /* Update animation system. */
    ED_update_for_newframe(job->bmain, job->depsgraph);

    /* If user requested stop, quit baking. */
    if (G.is_break) {
      job->success = 0;
      return;
    }
    if (writes.message()) {
      job->success = 0;
      break;
    }
  }

  /* Restore frame position that we were on before bake. */
  scene->r.cfra = orig_frame;
}

static void fluid_bake_endjob(void *customdata)
{
  FluidJob *job = static_cast<FluidJob *>(customdata);
  if (!job->started) {
    if (job->interface_locked) {
      WM_locked_interface_set(G_MAIN->wm.first(), false);
    }
    return;
  }
  FluidDomainSettings *fds = job->fmd->domain;

  const auto finish_cache = [&](bool selected,
                                eFluidDomain_CacheFlag baking,
                                eFluidDomain_CacheFlag baked,
                                eFluidDomain_CacheFlag outdated,
                                int &pause_frame) {
    if (!selected && !fluid_is_bake_all(job)) {
      return;
    }
    fds->cache_flag &= ~baking;
    if (job->cache_write_failed) {
      fds->cache_flag &= ~baked;
      fds->cache_flag |= outdated;
      pause_frame = 0;
    }
    else {
      /* A user pause keeps Blender's resumable bake. A refused write cannot be resumed. */
      fds->cache_flag |= baked;
      fds->cache_flag &= ~outdated;
    }
  };
  finish_cache(fluid_is_bake_noise(job), FLUID_DOMAIN_BAKING_NOISE, FLUID_DOMAIN_BAKED_NOISE,
               FLUID_DOMAIN_OUTDATED_NOISE, fds->cache_frame_pause_noise);
  finish_cache(fluid_is_bake_mesh(job), FLUID_DOMAIN_BAKING_MESH, FLUID_DOMAIN_BAKED_MESH,
               FLUID_DOMAIN_OUTDATED_MESH, fds->cache_frame_pause_mesh);
  finish_cache(fluid_is_bake_particle(job), FLUID_DOMAIN_BAKING_PARTICLES, FLUID_DOMAIN_BAKED_PARTICLES,
               FLUID_DOMAIN_OUTDATED_PARTICLES, fds->cache_frame_pause_particles);
  finish_cache(fluid_is_bake_guiding(job), FLUID_DOMAIN_BAKING_GUIDE, FLUID_DOMAIN_BAKED_GUIDE,
               FLUID_DOMAIN_OUTDATED_GUIDE, fds->cache_frame_pause_guide);
  finish_cache(fluid_is_bake_data(job), FLUID_DOMAIN_BAKING_DATA, FLUID_DOMAIN_BAKED_DATA,
               FLUID_DOMAIN_OUTDATED_DATA, fds->cache_frame_pause_data);
  DEG_id_tag_update(&job->ob->id, ID_RECALC_GEOMETRY);

  G.is_rendering = false;
  WM_locked_interface_set(G_MAIN->wm.first(), false);

  /* Bake was successful:
   * Report for ended bake and how long it took. */
  if (job->cache_write_failed) {
    return; /* The worker already reported the failed output. */
  }
  if (job->success) {
    /* Show bake info. */
    const double seconds = BLI_time_now_seconds() - job->start;
    FLUID_JOB_REPORT(job, RPT_INFO, N_("Fluid: %s complete (%.2fs)"), seconds);
  }
  else {
    if (fds->error[0] != '\0') {
      FLUID_JOB_REPORT(job,
                       RPT_ERROR,
                       N_("Fluid: %s failed at frame %d: %s"),
                       *job->pause_frame,
                       static_cast<const char *>(fds->error));
    }
    else { /* User canceled the bake. */
      FLUID_JOB_REPORT(
          job, RPT_WARNING, N_("Fluid: %s canceled at frame %d!"), *job->pause_frame);
    }
  }
}

static void fluid_bake_startjob(void *customdata, wmJobWorkerStatus *worker_status)
{
  FluidJob *job = static_cast<FluidJob *>(customdata);
  FluidDomainSettings *fds = job->fmd->domain;

  char temp_dir[FILE_MAX];
  char cache_base[FILE_MAX];

  job->stop = &worker_status->stop;
  job->do_update = &worker_status->do_update;
  job->progress = &worker_status->progress;
  job->start = BLI_time_now_seconds();

  angelo_writers::RefusalScope writes;
  if (!fluid_validate_paths(job, worker_status->reports)) {
    worker_status->stop = true;
    return;
  }
  STRNCPY(cache_base, fds->cache_directory);
  BLI_path_abs(cache_base, BKE_modifier_path_relbase(job->bmain, job->ob));

  const bool all = fluid_is_bake_all(job);
  const bool noise = all || fluid_is_bake_noise(job);
  const bool mesh = all || fluid_is_bake_mesh(job);
  const bool particles = all || fluid_is_bake_particle(job);
  const bool guiding = all || fluid_is_bake_guiding(job);
  const bool data = all || fluid_is_bake_data(job);
  const bool script = data && bool(fds->flags & FLUID_DOMAIN_EXPORT_MANTA_SCRIPT);
  const auto inputs = BKE_fluid_angelo_cache_inputs(job->ob, fds);
  const struct {
    const char *name;
    bool needed;
  } directories[] = {{FLUID_DOMAIN_DIR_NOISE, noise},
                     {FLUID_DOMAIN_DIR_MESH, mesh},
                     {FLUID_DOMAIN_DIR_PARTICLES, particles},
                     {FLUID_DOMAIN_DIR_GUIDE, guiding},
                     {FLUID_DOMAIN_DIR_CONFIG, data},
                     {FLUID_DOMAIN_DIR_DATA, data},
                     {FLUID_DOMAIN_DIR_SCRIPT, script}};
  /* Angelo: the cache base can contain unrelated folders. Judge every directory this job creates
   * (and Mantaflow's sanitized path when different) before creating any on disk. */
  for (const auto &directory : directories) {
    if (!directory.needed) {
      continue;
    }
    BLI_path_join(temp_dir, sizeof(temp_dir), cache_base, directory.name);
    const char *refusal = angelo_writers::refusal_folder(temp_dir, inputs);
#ifdef WITH_FLUID
    if (!refusal) {
      char writer_dir[FILE_MAX];
      /* The frame writer sanitizes the entire path, including the blend file's directory. */
      manta_cache_directory(writer_dir, cache_base, directory.name);
      if (!STREQ(temp_dir, writer_dir)) {
        refusal = angelo_writers::refusal_folder(writer_dir, inputs);
        if (refusal) {
          STRNCPY(temp_dir, writer_dir);
        }
      }
    }
#endif
    if (refusal) {
      BKE_angelo_report_write_error(worker_status->reports, refusal, temp_dir);
      worker_status->stop = true;
      return;
    }
  }
  for (const auto &directory : directories) {
    if (!directory.needed) {
      continue;
    }
    BLI_path_join(temp_dir, sizeof(temp_dir), cache_base, directory.name);
    if (!BLI_dir_create_recursive(temp_dir)) {
      BKE_angelo_report_write_error(
          worker_status->reports, N_("Could not write the fluid cache"), temp_dir);
      worker_status->stop = true;
      return;
    }
  }
  job->started = true;
  job->success = 1;

  G.is_break = false;
  G.is_rendering = true;
  BKE_spacedata_draw_locks(REGION_DRAW_LOCK_BAKING);

  if (noise) {
    fds->cache_flag &= ~(FLUID_DOMAIN_BAKED_NOISE | FLUID_DOMAIN_OUTDATED_NOISE);
    fds->cache_flag |= FLUID_DOMAIN_BAKING_NOISE;
    job->pause_frame = &fds->cache_frame_pause_noise;
  }
  if (mesh) {
    fds->cache_flag &= ~(FLUID_DOMAIN_BAKED_MESH | FLUID_DOMAIN_OUTDATED_MESH);
    fds->cache_flag |= FLUID_DOMAIN_BAKING_MESH;
    job->pause_frame = &fds->cache_frame_pause_mesh;
  }
  if (particles) {
    fds->cache_flag &= ~(FLUID_DOMAIN_BAKED_PARTICLES | FLUID_DOMAIN_OUTDATED_PARTICLES);
    fds->cache_flag |= FLUID_DOMAIN_BAKING_PARTICLES;
    job->pause_frame = &fds->cache_frame_pause_particles;
  }
  if (guiding) {
    fds->cache_flag &= ~(FLUID_DOMAIN_BAKED_GUIDE | FLUID_DOMAIN_OUTDATED_GUIDE);
    fds->cache_flag |= FLUID_DOMAIN_BAKING_GUIDE;
    job->pause_frame = &fds->cache_frame_pause_guide;
  }
  if (data) {
    fds->cache_flag &= ~(FLUID_DOMAIN_BAKED_DATA | FLUID_DOMAIN_OUTDATED_DATA);
    fds->cache_flag |= FLUID_DOMAIN_BAKING_DATA;
    job->pause_frame = &fds->cache_frame_pause_data;
  }
  DEG_id_tag_update(&job->ob->id, ID_RECALC_GEOMETRY);

  fluid_bake_sequence(job, writes);
  if (const char *message = writes.message()) {
    BKE_angelo_report_write_error(worker_status->reports, message, writes.path());
    job->cache_write_failed = true;
  }

  worker_status->do_update = true;
  worker_status->stop = job->cache_write_failed;
}

static void fluid_free_endjob(void *customdata)
{
  FluidJob *job = static_cast<FluidJob *>(customdata);
  if (job->started) {
    G.is_rendering = false;
  }
  if (job->started || job->interface_locked) {
    WM_locked_interface_set(G_MAIN->wm.first(), false);
  }
  if (!job->success) {
    return;
  }

  /* Reflect the now empty cache in the viewport too. */
  DEG_id_tag_update(&job->ob->id, ID_RECALC_GEOMETRY);

  /* Free was successful:
   *  Report for ended free job and how long it took */
  const double seconds = BLI_time_now_seconds() - job->start;
  FLUID_JOB_REPORT(job, RPT_INFO, N_("Fluid: %s complete (%.2fs)"), seconds);
}

static void fluid_free_startjob(void *customdata, wmJobWorkerStatus *worker_status)
{
  FluidJob *job = static_cast<FluidJob *>(customdata);
  FluidDomainSettings *fds = job->fmd->domain;

  job->stop = &worker_status->stop;
  job->do_update = &worker_status->do_update;
  job->progress = &worker_status->progress;
  job->start = BLI_time_now_seconds();
  angelo_writers::RefusalScope writes;
  if (!fluid_validate_paths(job, worker_status->reports)) {
    worker_status->stop = true;
    return;
  }
  job->started = true;

  G.is_break = false;
  G.is_rendering = true;
  BKE_spacedata_draw_locks(REGION_DRAW_LOCK_BAKING);

  int cache_map = 0;

  if (fluid_is_free_data(job) || fluid_is_free_all(job)) {
    cache_map |= (FLUID_DOMAIN_OUTDATED_DATA | FLUID_DOMAIN_OUTDATED_NOISE |
                  FLUID_DOMAIN_OUTDATED_MESH | FLUID_DOMAIN_OUTDATED_PARTICLES);
  }
  if (fluid_is_free_noise(job) || fluid_is_free_all(job)) {
    cache_map |= FLUID_DOMAIN_OUTDATED_NOISE;
  }
  if (fluid_is_free_mesh(job) || fluid_is_free_all(job)) {
    cache_map |= FLUID_DOMAIN_OUTDATED_MESH;
  }
  if (fluid_is_free_particles(job) || fluid_is_free_all(job)) {
    cache_map |= FLUID_DOMAIN_OUTDATED_PARTICLES;
  }
  if (fluid_is_free_guiding(job) || fluid_is_free_all(job)) {
    cache_map |= (FLUID_DOMAIN_OUTDATED_DATA | FLUID_DOMAIN_OUTDATED_NOISE |
                  FLUID_DOMAIN_OUTDATED_MESH | FLUID_DOMAIN_OUTDATED_PARTICLES |
                  FLUID_DOMAIN_OUTDATED_GUIDE);
  }
#ifdef WITH_FLUID
  BKE_fluid_cache_free(fds, job->ob, cache_map);
  if (const char *message = writes.message()) {
    BKE_angelo_report_write_error(worker_status->reports, message, writes.path());
    worker_status->stop = true;
    return;
  }
#else
  UNUSED_VARS(fds);
  UNUSED_VARS(cache_map);
#endif
  job->success = 1;

  worker_status->do_update = true;
  worker_status->stop = false;

  /* Update scene so that viewport shows freed up scene */
  ED_update_for_newframe(job->bmain, job->depsgraph);
}

/***************************** Operators ******************************/

static wmOperatorStatus fluid_bake_exec(bContext *C, wmOperator *op)
{
  FluidJob *job = fluid_job_create(C, op);
  if (job == nullptr) {
    return OPERATOR_CANCELLED;
  }

  wmJobWorkerStatus worker_status = {};
  worker_status.reports = op->reports;
  fluid_bake_startjob(job, &worker_status);
  fluid_bake_endjob(job);
  const bool failed = !job->started || job->cache_write_failed;
  fluid_job_free(job);

  return failed ? OPERATOR_CANCELLED : OPERATOR_FINISHED;
}

static wmOperatorStatus fluid_bake_invoke(bContext *C, wmOperator *op, const wmEvent * /*_event*/)
{
  FluidJob *job = fluid_job_create(C, op);
  if (job == nullptr) {
    return OPERATOR_CANCELLED;
  }

  wmJob *wm_job = WM_jobs_get(CTX_wm_manager(C),
                              CTX_wm_window(C),
                              CTX_data_scene(C),
                              "Baking fluid...",
                              WM_JOB_PROGRESS,
                              WM_JOB_TYPE_OBJECT_SIM_FLUID);

  WM_jobs_customdata_set(wm_job, job, fluid_job_free);
  WM_jobs_timer(wm_job, 0.01, NC_OBJECT | ND_MODIFIER, NC_OBJECT | ND_MODIFIER);
  WM_jobs_callbacks(wm_job, fluid_bake_startjob, nullptr, nullptr, fluid_bake_endjob);

  WM_locked_interface_set_with_flags(CTX_wm_manager(C), REGION_DRAW_LOCK_BAKING);
  job->interface_locked = true;

  WM_jobs_start(CTX_wm_manager(C), wm_job);
  WM_event_add_modal_handler(C, op);

  return OPERATOR_RUNNING_MODAL;
}

static wmOperatorStatus fluid_bake_modal(bContext *C, wmOperator * /*op*/, const wmEvent *event)
{
  /* No running blender, remove handler and pass through. */
  if (!WM_jobs_has_running(CTX_wm_manager(C), CTX_data_scene(C), WM_JOB_TYPE_OBJECT_SIM_FLUID)) {
    return OPERATOR_FINISHED | OPERATOR_PASS_THROUGH;
  }

  switch (event->type) {
    case EVT_ESCKEY:
      return OPERATOR_RUNNING_MODAL;
    default: {
      break;
    }
  }
  return OPERATOR_PASS_THROUGH;
}

static wmOperatorStatus fluid_free_exec(bContext *C, wmOperator *op)
{
  FluidJob *job = fluid_job_create(C, op);
  if (job == nullptr) {
    return OPERATOR_CANCELLED;
  }

  wmJobWorkerStatus worker_status = {};
  worker_status.reports = op->reports;
  fluid_free_startjob(job, &worker_status);
  fluid_free_endjob(job);
  const bool success = job->success;
  fluid_job_free(job);

  return success ? OPERATOR_FINISHED : OPERATOR_CANCELLED;
}

static wmOperatorStatus fluid_free_invoke(bContext *C, wmOperator *op, const wmEvent * /*_event*/)
{
  FluidJob *job = fluid_job_create(C, op);
  if (job == nullptr) {
    return OPERATOR_CANCELLED;
  }

  wmJob *wm_job = WM_jobs_get(CTX_wm_manager(C),
                              CTX_wm_window(C),
                              CTX_data_scene(C),
                              "Freeing fluid...",
                              WM_JOB_PROGRESS,
                              WM_JOB_TYPE_OBJECT_SIM_FLUID);

  WM_jobs_customdata_set(wm_job, job, fluid_job_free);
  WM_jobs_timer(wm_job, 0.01, NC_OBJECT | ND_MODIFIER, NC_OBJECT | ND_MODIFIER);
  WM_jobs_callbacks(wm_job, fluid_free_startjob, nullptr, nullptr, fluid_free_endjob);

  WM_locked_interface_set_with_flags(CTX_wm_manager(C), REGION_DRAW_LOCK_BAKING);
  job->interface_locked = true;

  WM_jobs_start(CTX_wm_manager(C), wm_job);
  WM_event_add_modal_handler(C, op);

  return OPERATOR_RUNNING_MODAL;
}

static wmOperatorStatus fluid_free_modal(bContext *C, wmOperator * /*op*/, const wmEvent *event)
{
  /* No running blender, remove handler and pass through. */
  if (!WM_jobs_has_running(CTX_wm_manager(C), CTX_data_scene(C), WM_JOB_TYPE_OBJECT_SIM_FLUID)) {
    return OPERATOR_FINISHED | OPERATOR_PASS_THROUGH;
  }

  switch (event->type) {
    case EVT_ESCKEY:
      return OPERATOR_RUNNING_MODAL;
    default: {
      break;
    }
  }
  return OPERATOR_PASS_THROUGH;
}

static wmOperatorStatus fluid_pause_exec(bContext *C, wmOperator *op)
{
  FluidModifierData *fmd = nullptr;
  FluidDomainSettings *fds;
  Object *ob = ed::object::context_active_object(C);

  /*
   * Get modifier data
   */
  fmd = reinterpret_cast<FluidModifierData *>(BKE_modifiers_findby_type(ob, eModifierType_Fluid));
  if (!fmd) {
    BKE_report(op->reports, RPT_ERROR, "Bake free failed: no Fluid modifier found");
    return OPERATOR_CANCELLED;
  }
  fds = fmd->domain;
  if (!fds) {
    BKE_report(op->reports, RPT_ERROR, "Bake free failed: invalid domain");
    return OPERATOR_CANCELLED;
  }

  G.is_break = true;

  return OPERATOR_FINISHED;
}

void FLUID_OT_bake_all(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Bake All";
  ot->description = "Bake Entire Fluid Simulation";
  ot->idname = FLUID_JOB_BAKE_ALL;

  /* API callbacks. */
  ot->exec = fluid_bake_exec;
  ot->invoke = fluid_bake_invoke;
  ot->modal = fluid_bake_modal;
  ot->poll = ED_operator_object_active_editable;
}

void FLUID_OT_free_all(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Free All";
  ot->description = "Free Entire Fluid Simulation";
  ot->idname = FLUID_JOB_FREE_ALL;

  /* API callbacks. */
  ot->exec = fluid_free_exec;
  ot->invoke = fluid_free_invoke;
  ot->modal = fluid_free_modal;
  ot->poll = ED_operator_object_active_editable;
}

void FLUID_OT_bake_data(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Bake Data";
  ot->description = "Bake Fluid Data";
  ot->idname = FLUID_JOB_BAKE_DATA;

  /* API callbacks. */
  ot->exec = fluid_bake_exec;
  ot->invoke = fluid_bake_invoke;
  ot->modal = fluid_bake_modal;
  ot->poll = ED_operator_object_active_editable;
}

void FLUID_OT_free_data(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Free Data";
  ot->description = "Free Fluid Data";
  ot->idname = FLUID_JOB_FREE_DATA;

  /* API callbacks. */
  ot->exec = fluid_free_exec;
  ot->poll = ED_operator_object_active_editable;
}

void FLUID_OT_bake_noise(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Bake Noise";
  ot->description = "Bake Fluid Noise";
  ot->idname = FLUID_JOB_BAKE_NOISE;

  /* API callbacks. */
  ot->exec = fluid_bake_exec;
  ot->invoke = fluid_bake_invoke;
  ot->modal = fluid_bake_modal;
  ot->poll = ED_operator_object_active_editable;
}

void FLUID_OT_free_noise(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Free Noise";
  ot->description = "Free Fluid Noise";
  ot->idname = FLUID_JOB_FREE_NOISE;

  /* API callbacks. */
  ot->exec = fluid_free_exec;
  ot->poll = ED_operator_object_active_editable;
}

void FLUID_OT_bake_mesh(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Bake Mesh";
  ot->description = "Bake Fluid Mesh";
  ot->idname = FLUID_JOB_BAKE_MESH;

  /* API callbacks. */
  ot->exec = fluid_bake_exec;
  ot->invoke = fluid_bake_invoke;
  ot->modal = fluid_bake_modal;
  ot->poll = ED_operator_object_active_editable;
}

void FLUID_OT_free_mesh(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Free Mesh";
  ot->description = "Free Fluid Mesh";
  ot->idname = FLUID_JOB_FREE_MESH;

  /* API callbacks. */
  ot->exec = fluid_free_exec;
  ot->poll = ED_operator_object_active_editable;
}

void FLUID_OT_bake_particles(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Bake Particles";
  ot->description = "Bake Fluid Particles";
  ot->idname = FLUID_JOB_BAKE_PARTICLES;

  /* API callbacks. */
  ot->exec = fluid_bake_exec;
  ot->invoke = fluid_bake_invoke;
  ot->modal = fluid_bake_modal;
  ot->poll = ED_operator_object_active_editable;
}

void FLUID_OT_free_particles(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Free Particles";
  ot->description = "Free Fluid Particles";
  ot->idname = FLUID_JOB_FREE_PARTICLES;

  /* API callbacks. */
  ot->exec = fluid_free_exec;
  ot->poll = ED_operator_object_active_editable;
}

void FLUID_OT_bake_guides(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Bake Guides";
  ot->description = "Bake Fluid Guiding";
  ot->idname = FLUID_JOB_BAKE_GUIDES;

  /* API callbacks. */
  ot->exec = fluid_bake_exec;
  ot->invoke = fluid_bake_invoke;
  ot->modal = fluid_bake_modal;
  ot->poll = ED_operator_object_active_editable;
}

void FLUID_OT_free_guides(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Free Guides";
  ot->description = "Free Fluid Guiding";
  ot->idname = FLUID_JOB_FREE_GUIDES;

  /* API callbacks. */
  ot->exec = fluid_free_exec;
  ot->poll = ED_operator_object_active_editable;
}

void FLUID_OT_pause_bake(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Pause Bake";
  ot->description = "Pause Bake";
  ot->idname = FLUID_JOB_BAKE_PAUSE;

  /* API callbacks. */
  ot->exec = fluid_pause_exec;
  ot->poll = ED_operator_object_active_editable;
}

}  // namespace blender
