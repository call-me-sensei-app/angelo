/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Angelo (2.3.0, reviews r37/r38 of the bake follow-ups): code that resumes in the open document after
 * calling code it does not control. A scene evaluation runs handlers and drivers, a job's init runs
 * an evaluation, a timer step runs a job's callbacks; any of them can ask to replace the document
 * (open a file, restore a checkpoint, Undo or Redo), which frees the Main, scenes, graphs, previews,
 * windows or timers the caller resumes in. While such code runs (`DocumentResumeScope`, main thread
 * only: the document is replaced only there), the shared gate (BKE_angelo_document_replacement.hh)
 * refuses every replacement with #document_replacement_busy_message: the scope registers its holder
 * on first use. Once the code has returned, nothing changes.
 */

#include "BLI_threads.hh"

#include "BKE_angelo_document_replacement.hh"

namespace blender::bke::angelo {

/** Main thread only. */
inline int document_resume_depth = 0;

/** The gate's holder for #DocumentResumeScope. */
inline const char *document_resume_hold()
{
  return document_resume_depth > 0 ? document_replacement_busy_message() : nullptr;
}

/** Registers #document_resume_hold once (idempotent; a function-local static is one per program). */
inline void document_resume_hold_register()
{
  static const bool registered = (document_replacement_hold_register(&document_resume_hold), true);
  (void)registered;
}

/** Marks the main thread as running code that resumes in the document afterwards. */
class DocumentResumeScope {
  bool counted_;

 public:
  DocumentResumeScope() : counted_(BLI_thread_is_main())
  {
    if (counted_) {
      document_resume_hold_register();
      document_resume_depth++;
    }
  }
  ~DocumentResumeScope()
  {
    if (counted_) {
      document_resume_depth--;
    }
  }
  DocumentResumeScope(const DocumentResumeScope &) = delete;
  DocumentResumeScope &operator=(const DocumentResumeScope &) = delete;
};

}  // namespace blender::bke::angelo
