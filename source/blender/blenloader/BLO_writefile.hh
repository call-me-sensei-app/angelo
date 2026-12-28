/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup blenloader
 * \brief external `writefile.cc` function prototypes.
 */

#include "BLI_set.hh"
#include "BLI_sys_types.hh"

namespace blender {

struct BlendThumbnail;
struct FileIdentity;
struct ID;
struct Main;
struct MemFile;
struct ReportList;
struct wmWindow;
struct wmWindowManager;

/* -------------------------------------------------------------------- */
/** \name BLO Write File API
 *
 * \see #BLO_read_from_file for file reading.
 * \{ */

/**
 * Adjust paths when saving (kept unless #BlendFileWriteParams.use_save_as_copy is set).
 */
enum eBLO_WritePathRemap {
  /** No path manipulation. */
  BLO_WRITE_PATH_REMAP_NONE = 0,
  /** Remap existing relative paths (default). */
  BLO_WRITE_PATH_REMAP_RELATIVE = 1,
  /** Remap paths making all paths relative to the new location. */
  BLO_WRITE_PATH_REMAP_RELATIVE_ALL = 2,
  /** Make all paths absolute. */
  BLO_WRITE_PATH_REMAP_ABSOLUTE = 3,
};

/** Similar to #BlendFileReadParams. */
struct BlendFileWriteParams {
  eBLO_WritePathRemap remap_mode = {};
  /** Save `.blend1`, `.blend2`... etc. */
  uint use_save_versions : 1 = false;
  /** On write, restore paths after editing them (see #BLO_WRITE_PATH_REMAP_RELATIVE). */
  uint use_save_as_copy : 1 = false;
  uint use_userdef : 1 = false;
  /** This is writing a copy/paste buffer, not a regular blendfile. */
  uint is_copypaste_buffer : 1 = false;
  /**
   * Put the file and its folder on the storage device before the save counts as done, so a power
   * loss right after it cannot leave a truncated file (see #BLI_file_sync). Interactive saves,
   * auto-save, startup file, preferences, and quit.blend enable this; temporary files (copy
   * buffers, stage bundles) and `--background` mainfile saves skip the hardware cache flush by
   * default across macOS, Windows, and Linux unless `ANGELO_DURABLE_BACKGROUND_SAVE=1` is set.
   */
  uint use_durable : 1 = false;
  const BlendThumbnail *thumb = nullptr;
  /** With G_FILE_COMPRESS, keep files at or below this byte size uncompressed.
   * Zero preserves unconditional compression. Only temporary stage bundles opt in. */
  size_t compression_min_size = 0;
  /**
   * Angelo: when set, the identity (#BLI_file_identity_held) of the file written: the finished
   * temporary file, held open across its rename over `filepath` and identified after it, and
   * `*written_valid` whether it could be taken. A stat of `filepath` afterwards (a `save_post`
   * handler's) could find a file another program put there since.
   */
  FileIdentity *written = nullptr;
  bool *written_valid = nullptr;
  /**
   * Angelo: when set, only these IDs are written: the local ones, and the linked ones' placeholders
   * with the libraries listed here or holding one of them; each from its own data, exactly as a
   * save writes it. The parallel merge's privacy check reads what a save would write of the
   * datablocks a merge keeps at their own cost, never the whole document's (worker_merge_verify).
   */
  const blender::Set<const ID *> *only_ids = nullptr;
};

/**
 * Angelo: one admission every path-based .blend write passes (saves, auto-save, `quit.blend`,
 * partial library writes). The window manager installs it so nothing writes a restored document's
 * file before the person confirmed it (wm_files.cc, "the document after a Restore"). Returning
 * false refuses the write with a report; nothing is written.
 */
using BLOWriteAdmitFn = bool (*)(const char *filepath, ReportList *reports);
void BLO_write_admit_set(BLOWriteAdmitFn admit);

/**
 * For tests only: replaces the two syncs of a durable save (#BlendFileWriteParams.use_durable).
 * Called with the temporary file's descriptor and a null `dirpath` before the file is closed and
 * renamed, then with -1 and the target's folder after the rename. Returns 0, or -1 with `errno`
 * set, as #BLI_file_sync_barrier and #BLI_dir_sync do. Null restores the real syncs.
 */
using BLOWriteSyncFn = int (*)(int file, const char *dirpath);
void BLO_write_sync_hook_set(BLOWriteSyncFn sync);

#ifdef WITH_GTESTS
/**
 * Angelo, for tests only (compiled only into test builds: a release binary has no such hook):
 * called by a save that identifies its file (#BlendFileWriteParams::written) with the temporary
 * file's path, once with `stage` 0 after the file is held and before its check and version
 * backups, and once with `stage` 1 after the backups and before the rename. Null: none.
 */
using BLOWriteStageFn = void (*)(int stage, const char *tempname);
void BLO_write_stage_hook_set(BLOWriteStageFn stage);
#endif

/**
 * \return Success.
 */
extern bool BLO_write_file(Main *mainvar,
                           const char *filepath,
                           int write_flags,
                           const BlendFileWriteParams *params,
                           ReportList *reports);

/**
 * Serialize a prepared Main to a borrowed descriptor, keeping the normal disk buffer enabled.
 *
 * Call synchronously on the main thread with exclusive access to the live Main and descriptor.
 * The caller must retain a freshly created, writable binary descriptor and a stable, absolute
 * logical filepath for this call. Admission checks only regular-file type, empty content and
 * current offset zero; they cannot establish creation provenance, writability or exclusive access.
 *
 * Require no path remapping, save versions, UserDef, thumbnail, clipboard or compression options,
 * including a zero compression_min_size, and require use_save_as_copy. Invalid options are refused
 * before mutable Main preparation. The logical filepath provides serializer context/diagnostics,
 * not BASE pathname ownership. This function never opens, closes, duplicates, truncates, renames
 * or removes the BASE destination. The caller owns descriptor closure and any partial output
 * cleanup.
 *
 * Existing preparation and ID writers may modify Main or perform external I/O. Flags keep their
 * serializer meanings: AUTOPACK does not perform resource packing here, NO_UI does not omit UI
 * IDs, and RECOVER_WRITE serializes Main.filepath and G.fileflags' compression preference even
 * though the output stream is uncompressed. No ordinary Save handlers or success bookkeeping run
 * here.
 *
 * \return Stream success only: all serialization buffers were accepted. This is not durability,
 * publication, verification, checkpoint completeness or SAVE_POST. Failure can leave preparation
 * effects and a partial prefix; neither success nor failure closes the borrowed descriptor.
 */
bool BLO_write_file_to_descriptor(Main *mainvar,
                                  const char *logical_filepath,
                                  int descriptor,
                                  int write_flags,
                                  const BlendFileWriteParams *params,
                                  ReportList *reports);

#ifdef WITH_GTESTS
/** Per-call test injection, using the same retained descriptor and serializer as the public API.
 */
struct BlendFileDescriptorTestHooks {
  /** Return write(2) semantics; accepted bytes must actually be written to the supplied
   * descriptor. */
  int64_t (*write)(int descriptor, const void *buffer, size_t size, void *user_data) = nullptr;
  void *user_data = nullptr;
  /** Runs after serialization, before error reporting, to test independence from ambient errno. */
  void (*after_stream)(void *user_data) = nullptr;
};

bool BLO_write_file_to_descriptor_for_test(Main *mainvar,
                                           const char *logical_filepath,
                                           int descriptor,
                                           int write_flags,
                                           const BlendFileWriteParams *params,
                                           ReportList *reports,
                                           const BlendFileDescriptorTestHooks &hooks);
#endif

/**
 * Angelo: the window whose scene an Undo memfile records as the scene its step was made in
 * (#43424: Undo or Redo that finds that scene shown in no window brings it into the current one).
 * Blender takes the window with the OS focus, which for work done in another window's context
 * (`temp_override`, an agent's edit applied to the chat's window) is the wrong one: once the focused
 * window closed, Undo or Redo switched the working window to that window's scene (b6edc4dae33 Mac
 * rechecks, the attachment suite). While a scope lives, an Undo write records `window` when it is
 * one of the written window manager's windows; scopes nest, and a null `window` keeps the outer
 * one. Held for a whole Undo push (`BKE_undosys_step_push_with_type`: its implicit memfile steps
 * too) and by every Angelo capture.
 */
class BLO_UndoWindowScope {
 public:
  explicit BLO_UndoWindowScope(const wmWindow *window);
  ~BLO_UndoWindowScope();
  BLO_UndoWindowScope(const BLO_UndoWindowScope &) = delete;
  BLO_UndoWindowScope &operator=(const BLO_UndoWindowScope &) = delete;

 private:
  const wmWindow *previous_;
};

/**
 * The window an Undo write of a Main whose window manager is `wm` records (writefile's
 * `current_screen_compat`): the innermost #BLO_UndoWindowScope's when it is one of `wm`'s windows,
 * else the first window with the OS focus, else the first window; null without windows.
 */
wmWindow *BLO_undo_write_window(wmWindowManager *wm);

/**
 * \return Success.
 */
extern bool BLO_write_file_mem(Main *mainvar, MemFile *compare, MemFile *current, int write_flags);

enum class BlendMemFileWriteResult { Success, BudgetExceeded, InvalidArguments, WriteError };

/**
 * Private standalone checkpoint witness writer; ordinary Save/Undo use BLO_write_file_mem.
 * Requires an empty destination. Failure frees partial output; invalid arguments leave it alone.
 * Admits writer-owned allocation requests before growth, using a conservative cumulative charge
 * (including freed scratch/replaced tables). Retained shared backing is not newly allocated.
 * Allocator overhead, stack, Main synchronization and ID-writer-private allocations need a separate
 * caller reserve. This is not a process/OS memory limit. No previous Undo MemFile is modified.
 * Serializer-owned GLOB/REND header identities are generated independently of the caller's
 * stack. All payload bytes and persistent source addresses retain normal Undo semantics.
 */
BlendMemFileWriteResult BLO_write_file_mem_bounded(Main *mainvar,
                                                  MemFile *current,
                                                  int write_flags,
                                                  size_t max_added_bytes,
                                                  size_t *r_accounted_bytes = nullptr);

/** \} */

}  // namespace blender
