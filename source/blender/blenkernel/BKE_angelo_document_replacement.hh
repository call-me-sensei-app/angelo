/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Angelo: the one gate before the open document is replaced. Replacing Main (a file read, a checkpoint Restore, a
 * memfile Undo step) frees every ID, the scenes, their depsgraphs and, for a file read, the window manager. Code that
 * holds any of them and could call such a replacement from inside (a handler or driver an evaluation runs, a timer, a
 * job's init, a wrapped operation of Angelo's) would then resume on freed memory. Each such holder registers a
 * #DocumentHold; every path that replaces the document asks #document_replacement_admit first, before it changes any
 * state, and is refused with the holder's reason while one holds. From its admission until it ends, a replacement
 * is in progress (#ScopedDocumentReplacement): a holder never starts holding then (a load or undo pre handler that
 * would start one is refused), so nothing can hold the document when it is actually replaced
 * (#BKE_blender_globals_main_replace, the file reader's setup assert this in debug builds).
 *
 * Main thread only: asked from another thread, the gate refuses, and a registration from another thread is ignored.
 * Registration is idempotent and meant for start-up or a holder's first use. A holder only reads state: it never
 * registers another holder, never logs and never changes anything while the gate asks it. The reason is a catalog msgid
 * (#document_replacement_busy_message for every holder that has nothing more specific to say), translated by the
 * report that carries it. Paths that tear down live state before they replace the document (editor Undo stops jobs
 * and runs its pre handlers; a checkpoint Restore quiesces jobs while it prepares) ask before that teardown too.
 */

namespace blender {
struct ReportList;
}

namespace blender::bke {

/** Why the open document cannot be replaced now (a short sentence for a report), or nullptr when nothing holds. */
using DocumentHold = const char *(*)();

/** The refusal every holder may return: the open document is held by code that is still running. */
inline const char *document_replacement_busy_message()
{
  return "Angelo can't replace the open file from code that a running job, timer or scene update runs. Try again "
         "once that code has finished.";
}

/** Add a holder (idempotent: the same function twice is one holder). */
void document_replacement_hold_register(DocumentHold hold);
/** The first registered holder's reason (#document_replacement_busy_message off the main thread), or nullptr when
 * the document may be replaced now. */
const char *document_replacement_refusal();
/** False, with the holder's reason reported as an error, translated (when `reports` is not null), while something
 * holds the document; true otherwise. Every path that replaces the document calls this before it changes any state. */
bool document_replacement_admit(ReportList *reports);

/** True on the main thread while an admitted replacement runs: a holder must not start holding then. */
bool document_replacement_in_progress();

/** Marks an admitted replacement as in progress for its lifetime (nested scopes count; main thread only). */
class ScopedDocumentReplacement {
 public:
  ScopedDocumentReplacement();
  ~ScopedDocumentReplacement();
  ScopedDocumentReplacement(const ScopedDocumentReplacement &) = delete;
  ScopedDocumentReplacement &operator=(const ScopedDocumentReplacement &) = delete;
};

}  // namespace blender::bke
