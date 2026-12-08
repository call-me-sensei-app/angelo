/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* The one gate before the document is replaced (BKE_angelo_document_replacement.hh): a registered holder refuses
 * with its reason, and the blenkernel paths that replace Main ask it first, before they look at their arguments. */

#include <thread>

#include "testing/testing.h"

#include "BLI_listbase.hh"

#include "BKE_angelo_document_replacement.hh"
#include "BKE_gtest_base.hh"
#include "BKE_report.hh"
#include "BKE_undo_system.hh"

namespace blender::bke::tests {

static bool holding = false;
static int asked = 0;

static const char *test_hold()
{
  asked++;
  return holding ? "QA: the test holds the document" : nullptr;
}

/* Blender's test set-up (logging, threads: this thread is the main thread, as in the app), so a report or undo call
 * never logs into a context another suite's teardown has closed. */
class AngeloDocumentReplacementTest : public BlenderGTestBase {
 protected:
  void SetUp() override
  {
    document_replacement_hold_register(&test_hold);
    holding = false;
  }
  void TearDown() override
  {
    holding = false;
  }
};

TEST_F(AngeloDocumentReplacementTest, a_holder_refuses_with_its_reason)
{
  EXPECT_EQ(document_replacement_refusal(), nullptr);
  EXPECT_TRUE(document_replacement_admit(nullptr));
  holding = true;
  EXPECT_STREQ(document_replacement_refusal(), "QA: the test holds the document");
  EXPECT_FALSE(document_replacement_admit(nullptr));
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  EXPECT_FALSE(document_replacement_admit(&reports));
  EXPECT_EQ(BLI_listbase_count(&reports.list), 1);
  BKE_reports_free(&reports);
}

TEST_F(AngeloDocumentReplacementTest, registering_twice_is_one_holder)
{
  document_replacement_hold_register(&test_hold);
  document_replacement_hold_register(nullptr);
  asked = 0;
  document_replacement_refusal();
  EXPECT_EQ(asked, 1);
}

TEST_F(AngeloDocumentReplacementTest, another_thread_is_refused)
{
  const char *reason = nullptr;
  std::thread worker([&]() { reason = document_replacement_refusal(); });
  worker.join();
  EXPECT_STREQ(reason, document_replacement_busy_message());
  EXPECT_EQ(document_replacement_refusal(), nullptr); /* The main thread, nothing holding. */
}

TEST_F(AngeloDocumentReplacementTest, undo_steps_ask_the_gate_first)
{
  holding = true;
  /* Each path consults the gate (the holder is asked) and is refused before it looks at its stack or target. */
  asked = 0;
  EXPECT_FALSE(BKE_undosys_step_load_data_ex(nullptr, nullptr, nullptr, nullptr, false));
  EXPECT_EQ(asked, 1);
  bool history_owns_before = true;
  asked = 0;
  EXPECT_FALSE(
      BKE_undosys_capture_restore_before(nullptr, nullptr, nullptr, nullptr, &history_owns_before, nullptr));
  EXPECT_EQ(asked, 1);
  EXPECT_FALSE(history_owns_before);
}

static const char *other_thread_hold()
{
  return "QA: registered from another thread";
}

TEST_F(AngeloDocumentReplacementTest, another_threads_registration_is_ignored)
{
  std::thread worker([]() { document_replacement_hold_register(&other_thread_hold); });
  worker.join();
  EXPECT_EQ(document_replacement_refusal(), nullptr); /* Never registered: the registry is the main thread's. */
}

TEST_F(AngeloDocumentReplacementTest, a_replacement_is_in_progress_for_its_scope)
{
  EXPECT_FALSE(document_replacement_in_progress());
  {
    const ScopedDocumentReplacement replacing;
    EXPECT_TRUE(document_replacement_in_progress());
    {
      const ScopedDocumentReplacement nested; /* A file read inside an operator that admitted it first. */
      EXPECT_TRUE(document_replacement_in_progress());
    }
    EXPECT_TRUE(document_replacement_in_progress());
    bool on_worker = true;
    std::thread worker([&]() { on_worker = document_replacement_in_progress(); });
    worker.join();
    EXPECT_FALSE(on_worker); /* The main thread's state. */
  }
  EXPECT_FALSE(document_replacement_in_progress());
}

}  // namespace blender::bke::tests
