/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* The writers' gate (BLI_angelo_writers.hh): the data decides. A write is judged when an input its path is built
 * from was set by a script (or its data-block came from a script region), or its job began inside a region. */

#include <atomic>
#include <cstring>
#include <set>
#include <map>
#include <string>
#include <thread>
#include <utility>

#include "testing/testing.h"

#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"
#include "BLI_task_c.hh"
#include "BLI_threads.hh"

namespace blender::angelo_writers::tests {

static std::atomic<int> fake_regions{0};
static thread_local bool fake_inside = false;
/* What a script set: (owner, "Type/prop"); a whole data-block a script made: (owner, ""). */
static std::set<std::pair<const void *, std::string>> fake_set;
static std::string fake_allowed;
static std::string fake_allowed_folder;
static int lookups = 0;
static int fake_own = 0;
static int fake_chat = 0;
static const char *const REFUSED = "refused";
static const char *const CHOOSE_AGAIN = "choose again";
static const char *const CHOOSE_ELSEWHERE = "choose elsewhere";

static const Gate fake_gate = {
    [] { return fake_regions.load(); },
    [] { return fake_inside; },
    [](const Input &input, FunctionRef<const void *()> /*original_data*/) {
      lookups++;
      const bool made = input.kind == InputKind::Location && fake_set.count({input.owner, ""}) > 0;
      const bool set = input.type && input.prop &&
                       fake_set.count({input.owner, std::string(input.type) + "/" + input.prop}) > 0;
      return made || set ? 0 : NOT_STEERED;
    },
    [](const char *path, const Input & /*tag*/, int /*steering*/, bool folder,
       const DerivedPath * /*derived*/, bool /*create*/) {
      return (folder ? fake_allowed_folder : fake_allowed) == path ? PathAccess::Allowed :
                                                                    PathAccess::Refused;
    },
    REFUSED,
    [] { return fake_own; },
    [] { return fake_chat; },
};

/* Two data-blocks: the person's scene and an object. */
static const int scene_id = 0, object_id = 0;
static const Input render_inputs[] = {
    {InputKind::Location, &scene_id, nullptr, Property::RenderSettings_filepath},
    {InputKind::NamePart, &scene_id, nullptr, Property::SceneRenderView_file_suffix}};

class AngeloWritersTest : public testing::Test {
 protected:
  void SetUp() override
  {
    fake_regions = 0;
    fake_inside = false;
    fake_own = 0;
    fake_chat = 0;
    fake_set.clear();
    fake_allowed = "/own/frame.png";
    fake_allowed_folder = "/own";
    lookups = 0;
    gate_set(&fake_gate);
  }
  void TearDown() override
  {
    gate_set(nullptr);
  }
};

TEST_F(AngeloWritersTest, NoGateNeverRefuses)
{
  gate_set(nullptr);
  fake_set.insert({&scene_id, "RenderSettings/filepath"});
  EXPECT_EQ(refusal_for("/person/taxes.png", render_inputs), nullptr);
}

TEST_F(AngeloWritersTest, PersonsDataWritesWhileScriptsRun)
{
  const OwnJob job;
  fake_regions = 1; /* An agent script runs while the person's render writes. */
  EXPECT_EQ(refusal_for("/person/renders/frame_0002.png", render_inputs), nullptr);
}

TEST_F(AngeloWritersTest, ScriptSetInputJudged)
{
  const OwnJob job;
  fake_set.insert({&scene_id, "SceneRenderView/file_suffix"}); /* A view suffix: no path property, still an input. */
  EXPECT_EQ(refusal_for("/person/thesis.docx", render_inputs), REFUSED);
  EXPECT_EQ(refusal_for("/own/frame.png", render_inputs), nullptr);
}

TEST_F(AngeloWritersTest, AnotherDataBlocksSetDoesNotJudge)
{
  const OwnJob job;
  fake_set.insert({&object_id, "Image/filepath"}); /* A relinked texture elsewhere: this render's data is untouched. */
  EXPECT_EQ(refusal_for("/person/renders/frame_0001.png", render_inputs), nullptr);
}

TEST_F(AngeloWritersTest, SameNameOnAnotherTypeDoesNotJudge)
{
  /* The re-read of 0a0d4e95743, MUST-5: a script relinks a movie strip (`filepath`, owner the scene) or renames a
   * view: the scene's own render output is untouched, so the person's render is not judged. */
  const OwnJob job;
  fake_set.insert({&scene_id, "MovieStrip/filepath"});
  fake_set.insert({&scene_id, "Node/name"});
  EXPECT_EQ(refusal_for("/person/renders/frame_0001.png", render_inputs), nullptr);
  fake_set.insert({&scene_id, "RenderSettings/filepath"});
  EXPECT_EQ(refusal_for("/person/renders/frame_0001.png", render_inputs), REFUSED);
}

TEST_F(AngeloWritersTest, WholeDataBlockInputJudgedWhenScriptMadeIt)
{
  const OwnJob job;
  const Input inputs[] = {{InputKind::Location, &object_id, nullptr, Property::MultiresModifier_filepath},
                          {InputKind::Location, &scene_id, nullptr, Property::None}};
  EXPECT_EQ(refusal_for("/person/sculpt.btx", inputs), nullptr);
  fake_set.insert({&scene_id, "Mesh/anything"}); /* A property set on it: not what a whole-block input asks. */
  EXPECT_EQ(refusal_for("/person/sculpt.btx", inputs), nullptr);
  fake_set.insert({&scene_id, ""}); /* Made by a script. */
  EXPECT_EQ(refusal_for("/person/sculpt.btx", inputs), REFUSED);
}

TEST_F(AngeloWritersTest, JobBegunInsideJudged)
{
  fake_inside = true;
  const OwnJob job;
  fake_inside = false;
  EXPECT_EQ(refusal_for("/person/taxes.png", render_inputs), REFUSED);
  EXPECT_EQ(refusal_for("/own/frame.png", render_inputs), nullptr);
}

TEST_F(AngeloWritersTest, JobBegunWhileARegionRanJudged)
{
  fake_regions = 1;
  const OwnJob job;
  fake_regions = 0;
  EXPECT_EQ(refusal_for("/person/taxes.png", render_inputs), REFUSED);
}

TEST_F(AngeloWritersTest, ZeroedJobFailsClosed)
{
  const Job never_begun{};
  const JobScope scope(&never_begun);
  EXPECT_EQ(refusal_for("/person/taxes.png", render_inputs), REFUSED);
}

TEST_F(AngeloWritersTest, JobKeepsWhetherAngelosOwnWriterBeganIt)
{
  /* The mark travels with the job to its threads (the confinement reads it there: the path is Angelo's own). */
  fake_own = 7; /* The handle of the roots Angelo's code named. */
  const Job own = job_begin();
  fake_own = 0;
  const Job persons = job_begin();
  EXPECT_EQ(own.own, 7);
  EXPECT_EQ(persons.own, 0);
  const Job never_begun{};
  EXPECT_EQ(never_begun.own, 0); /* Fail closed: a job nobody began is nobody's own. */
  const JobScope scope(&own);
  EXPECT_EQ(current_job()->own, 7);
}

TEST_F(AngeloWritersTest, JobKeepsTheChatWhoseCodeBeganIt)
{
  fake_chat = 3;
  const Job chats = job_begin();
  fake_chat = 0;
  EXPECT_EQ(chats.chat, 3);
  EXPECT_EQ(job_begin().chat, 0);
  const Job never_begun{};
  EXPECT_EQ(never_begun.chat, 0); /* No chat: every chat's folder stays closed to it. */
}

TEST_F(AngeloWritersTest, AgentCodeWithoutJobJudgedByItsInputs)
{
  fake_inside = true; /* A script's own write with no job: its own path argument is the file gate's. */
  EXPECT_EQ(refusal_for("/person/taxes.png", {}), nullptr);
  fake_set.insert({&scene_id, "RenderSettings/filepath"}); /* What it writes from data it set is judged (MUST-D). */
  EXPECT_EQ(refusal_for("/person/taxes.png", render_inputs), REFUSED);
}

TEST_F(AngeloWritersTest, InputScopeReachesDeeperWrites)
{
  fake_set.insert({&scene_id, "RenderSettings/filepath"});
  EXPECT_EQ(refusal("/person/taxes.png"), nullptr); /* No scope: no inputs, no job. */
  {
    const InputScope scope(render_inputs);
    EXPECT_EQ(refusal("/person/taxes.png"), REFUSED);
    {
      const Input other[] = {{InputKind::Location, &object_id, nullptr, Property::PointCache_filepath}};
      const InputScope inner(other); /* A nested writer's own inputs replace the outer ones. */
      EXPECT_EQ(refusal("/person/taxes.png"), nullptr);
    }
    EXPECT_EQ(refusal("/person/taxes.png"), REFUSED);
  }
  EXPECT_EQ(refusal("/person/taxes.png"), nullptr);
}

static void task_writes(TaskPool *__restrict /*pool*/, void *taskdata)
{
  *static_cast<const char **>(taskdata) = refusal_for("/person/cache_000002_00.bphys", render_inputs);
}

TEST_F(AngeloWritersTest, TaskOfAJobBegunInsideIsThatJobs)
{
  fake_inside = true;
  const OwnJob job; /* A script's own bake: the depsgraph's tasks write for it. */
  fake_inside = false;
  const char *seen = nullptr;
  BLI_threadapi_init();
  TaskPool *pool = BLI_task_pool_create(nullptr, TASK_PRIORITY_HIGH);
  BLI_task_pool_push(pool, task_writes, &seen, false, nullptr);
  BLI_task_pool_work_and_wait(pool);
  BLI_task_pool_free(pool);
  BLI_threadapi_exit();
  EXPECT_EQ(seen, REFUSED);
}

TEST_F(AngeloWritersTest, TaskOfThePersonsJobWritesWhileAnAgentJobRuns)
{
  fake_inside = true;
  const HeldJob agents; /* An agent's job, elsewhere. */
  fake_inside = false;
  const OwnJob persons; /* The person's own bake on this thread. */
  fake_regions = 1;
  const char *seen = REFUSED;
  BLI_threadapi_init();
  TaskPool *pool = BLI_task_pool_create(nullptr, TASK_PRIORITY_HIGH);
  BLI_task_pool_push(pool, task_writes, &seen, false, nullptr);
  BLI_task_pool_work_and_wait(pool);
  BLI_task_pool_free(pool);
  BLI_threadapi_exit();
  EXPECT_EQ(seen, nullptr);
}

TEST_F(AngeloWritersTest, TaskWithNoJobRunsWithNoneOnAThreadThatHasOne)
{
  /* The re-read of 0a0d4e95743, SHOULD-8: a task pushed by a thread with no job runs with none, even on a thread
   * that writes for a job begun inside a region (a waiting thread runs the pool's tasks: work stealing). */
  const char *seen[64];
  for (const char *&slot : seen) {
    slot = REFUSED;
  }
  BLI_threadapi_init();
  TaskPool *pool = BLI_task_pool_create_suspended(nullptr, TASK_PRIORITY_HIGH);
  std::thread pusher([&] {
    for (const char *&slot : seen) {
      BLI_task_pool_push(pool, task_writes, &slot, false, nullptr);
    }
  });
  pusher.join();
  {
    fake_inside = true;
    const OwnJob agents; /* The waiting thread writes for an agent's job. */
    fake_inside = false;
    BLI_task_pool_work_and_wait(pool); /* Runs the tasks, some (all without threads) on this thread. */
  }
  BLI_task_pool_free(pool);
  BLI_threadapi_exit();
  int refused = 0;
  for (const char *slot : seen) {
    refused += slot != nullptr;
  }
  EXPECT_EQ(refused, 0);
}

TEST_F(AngeloWritersTest, UnknownJobJudgedByInputsAlone)
{
  fake_inside = true;
  const HeldJob agents; /* An agent's job runs; this thread knows no job. */
  fake_inside = false;
  const char *untagged = REFUSED, *tagged = nullptr;
  std::thread worker([&] {
    untagged = refusal_for("/person/cache_000002_00.bphys", render_inputs);
    fake_set.insert({&scene_id, "RenderSettings/filepath"});
    tagged = refusal_for("/person/cache_000002_00.bphys", render_inputs);
  });
  worker.join();
  EXPECT_EQ(untagged, nullptr);
  EXPECT_EQ(tagged, REFUSED);
}

TEST_F(AngeloWritersTest, FoldersUseTheFolderJudge)
{
  const Input inputs[] = {
      {InputKind::Location, &object_id, nullptr, Property::FluidDomainSettings_cache_directory}};
  fake_set.insert({&object_id, "FluidDomainSettings/cache_directory"});
  EXPECT_EQ(refusal_folder("/own", inputs), nullptr);
  EXPECT_EQ(refusal_folder("/own/frame.png", inputs), REFUSED); /* The file judge is never asked for a folder. */
}

TEST_F(AngeloWritersTest, OneLookupPerInput)
{
  const OwnJob job;
  refusal_for("/person/renders/frame_0001.png", render_inputs);
  EXPECT_EQ(lookups, 2);
}

TEST_F(AngeloWritersTest, RefusalMessageUsesThePathDecisionAndJobOrigin)
{
  Gate gate = fake_gate;
  gate.steered_refusal = CHOOSE_AGAIN;
  gate.workspace_refusal = CHOOSE_ELSEWHERE;
  gate.unsteered_owned_job_allowed = [](const char *, int) { return false; };
  static int setter;
  static PathAccess access;
  gate.input_setter = [](const Input &, FunctionRef<const void *()>) { return setter; };
  gate.path_access = [](const char *, const Input &, int, bool, const DerivedPath *, bool) {
    return access;
  };
  gate_set(&gate);

  const Input path{InputKind::Location, &scene_id, nullptr, Property::RenderSettings_filepath};
  const Input size{InputKind::Refinement, &scene_id, nullptr, Property::RenderSettings_resolution_x};
  const Span<Input> location(&path, 1), refinement(&size, 1);
  const Job never_begun{}, person{false, true, 0, 0}, agent{true, true, 0, 1}, owned{false, true, 7, 0};
  const struct {
    const char *name;
    Span<Input> inputs;
    int setter;
    const Job *job;
    bool inside;
    PathAccess access;
    const char *expected;
  } cases[] = {
      {"person without a job", location, 1, nullptr, false, PathAccess::Refused, CHOOSE_AGAIN},
      {"person's job", location, 1, &person, false, PathAccess::Refused, CHOOSE_AGAIN},
      {"only a refinement", refinement, 1, &person, false, PathAccess::Refused, REFUSED},
      {"unknown provenance", location, 0, &person, false, PathAccess::Refused, REFUSED},
      {"malformed declaration", location, INVALID_INPUT, &person, false, PathAccess::Refused, REFUSED},
      {"confined thread", location, 1, &person, true, PathAccess::Refused, REFUSED},
      {"confined job", location, 1, &agent, false, PathAccess::Refused, REFUSED},
      {"zeroed job", location, 1, &never_begun, false, PathAccess::Refused, REFUSED},
      {"no confirmable setting", location, 1, &person, false, PathAccess::Unconfirmable, REFUSED},
      {"owned job with steered input", location, 1, &owned, false, PathAccess::OwnedJob, REFUSED},
      {"owned job without steering", location, NOT_STEERED, &owned, false, PathAccess::OwnedJob, REFUSED},
      {"person's write into a chat workspace", location, 1, &person, false,
       PathAccess::ChatWorkspace, CHOOSE_ELSEWHERE},
      {"agent's write into a chat workspace", location, 1, &agent, false,
       PathAccess::ChatWorkspace, REFUSED},
  };
  for (const auto &test : cases) {
    SCOPED_TRACE(test.name);
    const JobScope job(test.job);
    setter = test.setter;
    access = test.access;
    fake_inside = test.inside;
    EXPECT_STREQ(refusal_for("/test/frame.png", test.inputs), test.expected);
  }
}

TEST_F(AngeloWritersTest, BakeRecordsFirstRefusalAcrossEvaluationTasks)
{
  fake_inside = true;
  RefusalScope writes;
  fake_inside = false;
  const char *seen = nullptr;
  BLI_threadapi_init();
  TaskPool *pool = BLI_task_pool_create(nullptr, TASK_PRIORITY_HIGH);
  BLI_task_pool_push(pool, task_writes, &seen, false, nullptr);
  BLI_task_pool_work_and_wait(pool);
  BLI_task_pool_free(pool);
  BLI_threadapi_exit();
  record_failure("later write failed", "/other/cache");
  EXPECT_STREQ(seen, REFUSED);
  EXPECT_STREQ(writes.message(), REFUSED);
  EXPECT_STREQ(writes.path(), "/person/cache_000002_00.bphys");
}

}  // namespace blender::angelo_writers::tests

namespace blender::angelo_writers::tests {

/* S1 review MUST-2: a writer job begun inside a confined run carries that run (the gate's pin) for its own writes and
 * for the task-pool threads that run under it; it is released when the job ends, and nothing is bound outside a
 * run. */
static std::map<const void *, const void *> bound_pins;
static int live_pins = 0;

static void *capture_pin()
{
  live_pins++;
  return new int(7);
}

static void release_pin(void *pin)
{
  live_pins--;
  delete static_cast<int *>(pin);
}

static void bind_pin(const void *job, const void *pin)
{
  if (pin) {
    bound_pins[job] = pin;
  }
  else {
    bound_pins.erase(job);
  }
}

TEST_F(AngeloWritersTest, WriterJobsCarryTheirRunToPoolThreads)
{
  BLI_FileGate file_gate{};
  file_gate.capture_job = capture_pin;
  file_gate.release_job = release_pin;
  file_gate.bind_job = bind_pin;
  BLI_fileops_gate_set(&file_gate);
  bound_pins.clear();
  live_pins = 0;

  fake_inside = true;
  {
    const OwnJob own;
    const Job *job = current_job();
    ASSERT_NE(job, nullptr);
    EXPECT_EQ(bound_pins.count(job), 1u);
    const Job *seen = nullptr;
    std::thread pool([&] {
      const JobScope scope(job); /* What task_pool.cc does for a pushed task. */
      seen = current_job();
    });
    pool.join();
    EXPECT_EQ(seen, job);
    EXPECT_EQ(bound_pins.count(seen), 1u);
    {
      const OwnJob nested; /* Runs under the outer job: no second binding. */
      EXPECT_EQ(current_job(), job);
      EXPECT_EQ(bound_pins.size(), 1u);
    }
  }
  EXPECT_TRUE(bound_pins.empty());
  EXPECT_EQ(live_pins, 0);
  {
    const HeldJob held;
    EXPECT_EQ(bound_pins.count(held.get()), 1u);
  }
  EXPECT_TRUE(bound_pins.empty());
  EXPECT_EQ(live_pins, 0);

  fake_inside = false; /* The person's own job: no run to carry. */
  {
    const OwnJob own;
    EXPECT_TRUE(bound_pins.empty());
  }
  EXPECT_EQ(live_pins, 0);
  BLI_fileops_gate_set(nullptr);
}

}  // namespace blender::angelo_writers::tests
