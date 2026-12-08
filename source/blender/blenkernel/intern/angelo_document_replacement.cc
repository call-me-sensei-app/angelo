/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include "BLI_threads.hh"
#include "BLI_vector.hh"


#include "BKE_angelo_document_replacement.hh"
#include "BKE_report.hh"

namespace blender::bke {

static int replacing = 0; /* Admitted replacements running now (main thread only). */

static Vector<DocumentHold> &holders()
{
  static Vector<DocumentHold> registered;
  return registered;
}

void document_replacement_hold_register(const DocumentHold hold)
{
  if (!BLI_thread_is_main()) {
    return; /* The registry is the main thread's: never changed from another (another thread is refused anyway). */
  }
  if (hold != nullptr && !holders().contains(hold)) {
    holders().append(hold);
  }
}

const char *document_replacement_refusal()
{
  if (!BLI_thread_is_main()) {
    return document_replacement_busy_message(); /* The document is the main thread's; never replaced from another. */
  }
  for (const DocumentHold hold : holders()) {
    if (const char *reason = hold()) {
      return reason;
    }
  }
  return nullptr;
}

bool document_replacement_admit(ReportList *reports)
{
  const char *reason = document_replacement_refusal();
  if (reason == nullptr) {
    return true;
  }
  if (reports != nullptr) {
    BKE_report(reports, RPT_ERROR, reason); /* Translated by the report itself, its English kept beside it. */
  }
  return false;
}

bool document_replacement_in_progress()
{
  return BLI_thread_is_main() && replacing > 0;
}

ScopedDocumentReplacement::ScopedDocumentReplacement()
{
  if (BLI_thread_is_main()) {
    replacing++;
  }
}

ScopedDocumentReplacement::~ScopedDocumentReplacement()
{
  if (BLI_thread_is_main() && replacing > 0) {
    replacing--;
  }
}

}  // namespace blender::bke
