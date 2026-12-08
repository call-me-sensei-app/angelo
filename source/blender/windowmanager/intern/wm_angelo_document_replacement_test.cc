/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* The window manager's document replacements ask the one gate first (BKE_angelo_document_replacement.hh): a file
 * read (every open, revert, recover and home-file read goes through the same admission) and a checkpoint Restore are
 * refused while a holder holds, before they look at the context or their file. */

#include "testing/testing.h"

#include "BLI_listbase.hh"

#include "BKE_angelo_document_replacement.hh"
#include "BKE_gtest_base.hh"
#include "BKE_report.hh"

#include "WM_api.hh"

#include "wm_checkpoint.hh"

namespace blender::tests {

static bool holding = false;

static const char *test_hold()
{
  return holding ? "QA: the test holds the document" : nullptr;
}

/* Blender's test set-up (logging, threads: this thread is the main thread), so the refusals' reports never log into
 * a context another suite's teardown has closed. */
class AngeloDocumentReplacementWM : public bke::BlenderGTestBase {};

TEST_F(AngeloDocumentReplacementWM, file_read_and_checkpoint_restore_ask_the_gate_first)
{
  bke::document_replacement_hold_register(&test_hold);
  holding = true;
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  EXPECT_FALSE(WM_file_read(nullptr, "/nonexistent/qa.blend", false, &reports));
  bool replaced = true;
  EXPECT_FALSE(WM_checkpoint_restore(
      nullptr, nullptr, "/nonexistent/qa.blend",
      [](Main &, WMCheckpointContentScope) { return true; }, [](Main &) { return true; },
      [](Main &, CheckpointCaptureOwner *) { return true; }, [](Main &, CheckpointCaptureOwner *) { return true; },
      [](Main &, CheckpointCaptureOwner *) { return true; }, []() {}, &reports, &replaced, nullptr, nullptr));
  EXPECT_FALSE(replaced);
  /* Both refused by the gate itself (its holder's words), never by an argument check. */
  ASSERT_EQ(BLI_listbase_count(&reports.list), 2);
  for (const Report &report : reports.list) {
    EXPECT_STREQ(report.message, "QA: the test holds the document");
  }
  BKE_reports_free(&reports);
  holding = false;
}

}  // namespace blender::tests
