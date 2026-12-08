/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Angelo (2.3.0, bake follow-ups reviews r35-r38): the document is never replaced under code that
 * resumes in it, and a job's init can ask to kill its own job. State assertions, no window:
 * - the shared gate (BKE_angelo_document_replacement.hh) refuses inside a resume scope
 *   (BKE_angelo_document_resume.hh, one of its holders), nested or not, counted on the main thread
 *   only, and allows again once every scope has returned; its admission reports the refusal;
 * - a job's init runs inside such a scope (a driver it evaluates cannot replace the document);
 * - a kill asked from inside the init (#WM_jobs_kill_all, as a driver can) is done once the init
 *   returns, before #WM_jobs_start does, with no thread: init, end and free once each, the job gone;
 *   a run asked for before the kill is dropped with it.
 */

#include "testing/testing.h"

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstring>
#include <mutex>
#include <thread>

#include "BKE_angelo_document_resume.hh"
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_gtest_base.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_report.hh"
#include "BKE_wm_runtime.hh"

#include "BLI_listbase.hh"
#include "BLI_threads.hh"

#include "DNA_windowmanager_types.h"

#include "MEM_guardedalloc.h"

#include "ED_util.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "wm_window.hh"


namespace blender::wm::angelo::tests {

class WmDocumentGateTest : public bke::BlenderGTestBase {
 protected:
  Main *main_previous_ = nullptr;
  Main *main_ = nullptr;

  void SetUp() override
  {
    BLI_threadapi_init();
    /* #WM_jobs_kill_all stops sequencer prefetch in every scene of the global Main. */
    main_previous_ = G_MAIN;
    main_ = BKE_main_new();
    G_MAIN = main_;
  }
  void TearDown() override
  {
    G_MAIN = main_previous_;
    BKE_main_free(main_);
  }
};

TEST_F(WmDocumentGateTest, refuses_only_inside_resume_scopes_on_the_main_thread)
{
  using namespace bke::angelo;
  EXPECT_TRUE(bke::document_replacement_refusal() == nullptr);
  {
    const DocumentResumeScope outer;
    EXPECT_FALSE(bke::document_replacement_refusal() == nullptr);
    {
      const DocumentResumeScope inner;
      EXPECT_FALSE(bke::document_replacement_refusal() == nullptr);
    }
    EXPECT_FALSE(bke::document_replacement_refusal() == nullptr);
  }
  EXPECT_TRUE(bke::document_replacement_refusal() == nullptr);
  /* Another thread's scope does not count: the document is replaced on the main thread only.
   * Checked while that scope is still open (the thread waits for the check). */
  std::mutex mutex;
  std::condition_variable changed;
  bool in_scope = false, checked = false;
  std::thread other([&]() {
    const DocumentResumeScope scope;
    std::unique_lock lock(mutex);
    in_scope = true;
    changed.notify_all();
    changed.wait(lock, [&]() { return checked; });
  });
  {
    std::unique_lock lock(mutex);
    changed.wait(lock, [&]() { return in_scope; });
    EXPECT_TRUE(bke::document_replacement_refusal() == nullptr)
        << "a scope open on another thread must not close the main thread's gate";
    EXPECT_EQ(document_resume_depth, 0);
    checked = true;
    changed.notify_all();
  }
  other.join();
  EXPECT_TRUE(bke::document_replacement_refusal() == nullptr);
}

TEST_F(WmDocumentGateTest, admission_reports_the_refusal)
{
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  EXPECT_TRUE(bke::document_replacement_admit(&reports));
  EXPECT_TRUE(reports.list.is_empty());
  {
    const bke::angelo::DocumentResumeScope scope;
    EXPECT_FALSE(bke::document_replacement_admit(&reports));
  }
  ASSERT_FALSE(reports.list.is_empty());
  EXPECT_EQ(std::strcmp(reports.list.last()->message,
                        bke::document_replacement_busy_message()),
            0);
  EXPECT_TRUE(bke::document_replacement_admit(&reports));
  BKE_reports_free(&reports);
}

/* A job whose init kills it, as a driver the init evaluates can. */
struct InitKill {
  wmWindowManager *wm = nullptr;
  int inits = 0, starts = 0, ends = 0, frees = 0;
  bool init_saw_gate_closed = false;
  /* Checked inside the init, after its kill: the run is still listed and running (the kill was
   * deferred to the init's return, never done under it). */
  bool listed_after_the_kill = false;
  bool running_after_the_kill = false;
  bool ask_a_run_before_the_kill = false;
  wmJob *job = nullptr;
};
static InitKill *init_kill = nullptr;

static void init_kill_free(void *customdata)
{
  init_kill->frees++;
  MEM_delete(static_cast<int *>(customdata));
}
static void init_kill_start(void * /*customdata*/, wmJobWorkerStatus * /*worker_status*/)
{
  init_kill->starts++;
}
static void init_kill_end(void * /*customdata*/)
{
  init_kill->ends++;
}
static void init_kill_init(void * /*customdata*/)
{
  init_kill->inits++;
  init_kill->init_saw_gate_closed = (bke::document_replacement_refusal() != nullptr);
  if (init_kill->ask_a_run_before_the_kill) {
    /* A run asked for while this one starts (a restart), then the kill. */
    WM_jobs_customdata_set(init_kill->job, MEM_new<int>(__func__), init_kill_free);
  }
  WM_jobs_kill_all(init_kill->wm);
  init_kill->listed_after_the_kill = BLI_findindex(&init_kill->wm->runtime->jobs, init_kill->job) != -1;
  init_kill->running_after_the_kill = init_kill->listed_after_the_kill &&
                                      WM_jobs_is_running(init_kill->job);
}

static void run_init_kill(InitKill &state)
{
  wmWindowManager wm = {};
  wm.runtime = MEM_new<bke::WindowManagerRuntime>(__func__);
  state.wm = &wm;
  init_kill = &state;
  static int owner;
  state.job = WM_jobs_get(&wm, nullptr, &owner, "Init kill", eWM_JobFlag(0), WM_JOB_TYPE_RENDER_PREVIEW);
  WM_jobs_customdata_set(state.job, MEM_new<int>(__func__), init_kill_free);
  WM_jobs_callbacks(state.job, init_kill_start, init_kill_init, nullptr, init_kill_end);
  WM_jobs_start(&wm, state.job);
  EXPECT_TRUE(wm.runtime->jobs.is_empty()) << "the job ended and was removed before the start returned";
  EXPECT_TRUE(bke::document_replacement_refusal() == nullptr);
  WM_jobs_kill_all(&wm);
  MEM_delete(wm.runtime);
  init_kill = nullptr;
}

TEST_F(WmDocumentGateTest, a_kill_from_the_jobs_own_init_ends_it_when_the_init_returns)
{
  InitKill state;
  run_init_kill(state);
  EXPECT_EQ(state.inits, 1);
  EXPECT_TRUE(state.init_saw_gate_closed);
  EXPECT_TRUE(state.listed_after_the_kill) << "the kill is deferred while the init runs";
  EXPECT_TRUE(state.running_after_the_kill);
  EXPECT_EQ(state.starts, 0) << "no thread started for a killed run";
  EXPECT_EQ(state.ends, 1);
  EXPECT_EQ(state.frees, 1);
}

TEST_F(WmDocumentGateTest, a_run_asked_before_the_kill_is_dropped_with_it)
{
  InitKill state;
  state.ask_a_run_before_the_kill = true;
  run_init_kill(state);
  EXPECT_EQ(state.inits, 1) << "the dropped run never starts";
  EXPECT_TRUE(state.listed_after_the_kill);
  EXPECT_EQ(state.starts, 0);
  EXPECT_EQ(state.ends, 1);
  EXPECT_EQ(state.frees, 2) << "the killed run's data and the dropped run's";
}

/* A timer removed by code a timer pass runs (a job's step) stays listed, tagged, until the outermost
 * pass ends, also through a nested pass that code runs (events processed from a callback), then is
 * deleted: no pass's iterator steps onto freed memory (#wm_timers_processing). */
struct TimerRemoval {
  const bContext *C = nullptr;
  wmWindowManager *wm = nullptr;
  wmTimer *other = nullptr;
  std::atomic<bool> release{false};
  int steps = 0;
  bool listed_during_the_pass = false;
  bool tagged_during_the_pass = false;
  bool listed_after_a_nested_pass = false;
};
static TimerRemoval *timer_removal = nullptr;

static void timer_removal_start(void * /*customdata*/, wmJobWorkerStatus *worker_status)
{
  while (!timer_removal->release.load() && !worker_status->stop) {
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }
}
static void timer_removal_step(void * /*customdata*/)
{
  TimerRemoval &state = *timer_removal;
  if (state.steps++ == 0) {
    WM_event_timer_remove(state.wm, nullptr, state.other);
    state.listed_during_the_pass = BLI_findindex(&state.wm->runtime->timers, state.other) != -1;
    state.tagged_during_the_pass = (state.other->flags & WM_TIMER_TAGGED_FOR_REMOVAL) != 0;
    int sleep_us = 0;
    wm_window_timers_process(state.C, &sleep_us); /* A nested pass, as a callback processing events. */
    state.listed_after_a_nested_pass = BLI_findindex(&state.wm->runtime->timers, state.other) != -1;
  }
  state.release = true;
}

TEST_F(WmDocumentGateTest, a_timer_removed_during_a_pass_is_deleted_when_the_pass_ends)
{
  wmWindowManager wm = {};
  wm.runtime = MEM_new<bke::WindowManagerRuntime>(__func__);
  bContext *C = CTX_create();
  CTX_wm_manager_set(C, &wm);
  CTX_data_main_set(C, main_);
  TimerRemoval state;
  state.C = C;
  state.wm = &wm;
  timer_removal = &state;
  state.other = WM_event_timer_add(&wm, nullptr, TIMER, 1000.0); /* Far in the future: never due. */

  static int owner;
  wmJob *job = WM_jobs_get(&wm, nullptr, &owner, "Timer removal", eWM_JobFlag(0), WM_JOB_TYPE_RENDER_PREVIEW);
  WM_jobs_customdata_set(job, MEM_new<int>(__func__), [](void *data) { MEM_delete(static_cast<int *>(data)); });
  WM_jobs_timer(job, 0.0, 0, 0, timer_removal_step);
  WM_jobs_callbacks(job, timer_removal_start, nullptr, nullptr, nullptr);
  WM_jobs_start(&wm, job);
  for (int pass = 0; pass < 2000 && state.steps == 0; pass++) {
    int sleep_us = 0;
    wm_window_timers_process(C, &sleep_us);
    if (state.steps == 0) {
      std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
  }
  ASSERT_GE(state.steps, 1) << "the job's step ran in a timer pass";
  EXPECT_TRUE(state.listed_during_the_pass) << "removed inside the pass: still listed";
  EXPECT_TRUE(state.tagged_during_the_pass) << "removed inside the pass: tagged";
  EXPECT_TRUE(state.listed_after_a_nested_pass) << "a nested pass's end does not delete it";
  EXPECT_EQ(BLI_findindex(&wm.runtime->timers, state.other), -1) << "deleted when the pass ended";

  WM_jobs_kill_all(&wm);
  timer_removal = nullptr;
  CTX_free(C);
  wm_window_timers_delete_removed(&wm);
  MEM_delete(wm.runtime);
}

/* The finder batches use to find IDs again (ED_util.hh): the same IDs while nothing is freed, a
 * freed ID gone, the others still found, a type that does not match never returned. */
class WmIDsFoundAgainTest : public bke::BlenderGTestBase {};

TEST_F(WmIDsFoundAgainTest, finds_ids_again_and_never_a_freed_one)
{
  Main *bmain = BKE_main_new();
  bContext *C = CTX_create();
  CTX_data_main_set(C, bmain);
  ID *a = static_cast<ID *>(BKE_id_new(bmain, ID_GR, "A"));
  ID *b = static_cast<ID *>(BKE_id_new(bmain, ID_GR, "B"));
  const uint32_t uid_a = a->session_uid, uid_b = b->session_uid;
  ED_IDsFoundAgain finder;
  EXPECT_EQ(finder.find(C, ID_GR, uid_a), a);
  EXPECT_EQ(finder.find(C, ID_GR, uid_b), b);
  EXPECT_EQ(finder.find(C, ID_MA, uid_a), nullptr) << "the type must match";
  BKE_id_free(bmain, a);
  EXPECT_EQ(finder.find(C, ID_GR, uid_a), nullptr) << "a freed ID is never returned";
  EXPECT_EQ(finder.find(C, ID_GR, uid_b), b);
  ID *c = static_cast<ID *>(BKE_id_new(bmain, ID_GR, "C"));
  EXPECT_EQ(finder.find(C, ID_GR, c->session_uid), nullptr)
      << "made after the last free: not in the map (a batch only finds IDs it gathered before)";
  CTX_free(C);
  BKE_main_free(bmain);
}

/* A batch's gathered pointers stay in use until an ID leaves its Main: frees of IDs outside any
 * Main (a preview's scratch copy) or in another Main never cut a search list short (review r40). */
TEST_F(WmIDsFoundAgainTest, gathered_pointers_survive_unrelated_frees)
{
  Main *bmain = BKE_main_new();
  bContext *C = CTX_create();
  CTX_data_main_set(C, bmain);
  ID *a = static_cast<ID *>(BKE_id_new(bmain, ID_GR, "A"));
  ID *b = static_cast<ID *>(BKE_id_new(bmain, ID_GR, "B"));
  const uint32_t uid_a = a->session_uid, uid_b = b->session_uid;
  ED_IDsFoundAgain finder(C);
  /* Unrelated frees: a scratch copy outside any Main, an ID of another Main. */
  BKE_id_free(nullptr, BKE_id_new_nomain(ID_GR, "Scratch"));
  Main *other = BKE_main_new();
  BKE_id_free(other, BKE_id_new(other, ID_GR, "Other"));
  BKE_main_free(other);
  /* A pointer that is not the ID (never dereferenced) shows the hint is used as is. */
  ID *marker = reinterpret_cast<ID *>(uintptr_t(0x10));
  EXPECT_EQ(finder.find(C, ID_GR, uid_a, marker), marker) << "nothing left the Main: the hint stands";
  EXPECT_EQ(finder.find(C, ID_GR, uid_b, b), b);
  /* Once an ID leaves the Main, hints are checked: a freed one is gone, the others found. */
  BKE_id_free(bmain, a);
  EXPECT_EQ(finder.find(C, ID_GR, uid_a, a), nullptr);
  EXPECT_EQ(finder.find(C, ID_GR, uid_b, marker), b);
  CTX_free(C);
  BKE_main_free(bmain);
}

/* Every way an ID leaves a Main invalidates the gathered pointers (review r41): deleted (data
 * removal, Outliner Delete: #BKE_id_delete), deleted in a batch (batch removal, Purge Orphans:
 * #BKE_id_multi_tagged_delete), moved out (#BKE_libblock_management_main_remove). */
TEST_F(WmIDsFoundAgainTest, every_way_an_id_leaves_the_main_is_seen)
{
  enum class Leave { Delete, MultiDelete, MoveOut };
  for (const Leave leave : {Leave::Delete, Leave::MultiDelete, Leave::MoveOut}) {
    Main *bmain = BKE_main_new();
    bContext *C = CTX_create();
    CTX_data_main_set(C, bmain);
    ID *a = static_cast<ID *>(BKE_id_new(bmain, ID_GR, "A"));
    ID *b = static_cast<ID *>(BKE_id_new(bmain, ID_GR, "B"));
    const uint32_t uid_a = a->session_uid, uid_b = b->session_uid;
    ED_IDsFoundAgain finder(C);
    const uint64_t before = bmain->angelo_id_free_generation.load();
    switch (leave) {
      case Leave::Delete:
        BKE_id_delete(bmain, a);
        break;
      case Leave::MultiDelete:
        BKE_main_id_tag_all(bmain, ID_TAG_DOIT, false);
        a->tag |= ID_TAG_DOIT;
        BKE_id_multi_tagged_delete(bmain);
        break;
      case Leave::MoveOut:
        BKE_libblock_management_main_remove(bmain, a);
        break;
    }
    EXPECT_GT(bmain->angelo_id_free_generation.load(), before) << int(leave);
    EXPECT_EQ(finder.find(C, ID_GR, uid_a, a), nullptr) << int(leave);
    EXPECT_EQ(finder.find(C, ID_GR, uid_b, b), b) << int(leave);
    if (leave == Leave::MoveOut) {
      BKE_id_free(nullptr, a); /* Out of any Main now. */
    }
    CTX_free(C);
    BKE_main_free(bmain);
  }
}

}  // namespace blender::wm::angelo::tests
