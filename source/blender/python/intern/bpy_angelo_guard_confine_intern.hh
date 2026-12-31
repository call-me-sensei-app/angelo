/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * Shared between the confinement's files (module, hook, wrappers). Every piece of state here is C: nothing in
 * Python can reach or rebind it (doc/angelo/script_confinement.rst).
 */

#include <Python.h>

#include <cstdint>

#include <array>
#include <atomic>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include "BLI_fileops.hh"

#include "bpy_angelo_guard_confine_native.hh"
#include "bpy_angelo_guard_confine_wrappers.hh"

namespace blender {
struct ID;
struct PropertyRNA;
namespace angelo_writers {
enum class Property : uint8_t;
enum class PropertyEditKind;
struct PropertyValue;
}
}

namespace blender::angelo_guard {

/* The refusals, English (the agent reads them; the person's interface translates them: script_confinement.REASONS
 * and the catalogues hold the same text). */
extern const char *const PRIVATE;
extern const char *const PROGRAMS;
extern const char *const NATIVE;
extern const char *const GUARD;
extern const char *const STARTUP;
extern const char *const OS_STARTUP;
extern const char *const TOOL_OUTPUT;
extern const char *const AUTORUN;
extern const char *const OPERATOR;
extern const char *const WRITE;
extern const char *const WRITE_STEERED;
extern const char *const GRANT;
/** GRANT's sentence for what aims the person's click (a pointer move, a popup): not a grant. */
extern const char POINTER[];
extern const char *const NETWORK;
extern const char *const PROCESS;
extern const char *const PREFERENCES;
extern const char *const DRIVER_CODE;
extern const char *const STYLE_MODULE;
/** A deny-read rule of the person's or their organization's file policy covers the path. */
extern const char *const POLICY;

/** The file name every agent script compiles under (script_source.SCRIPT_FILE) and a driver expression's. */
extern const char *const MARK;
extern const char *const DRIVER;

/** One of this thread's "confined here" states (`depth`, `pending`, `held`), with every change also keeping the
 * process-wide `BLI_fileops_confine_open` in step: it counts each state that is set on some thread, so it is nonzero
 * whenever any thread is confined. Hot paths read it before asking `confined_now` (BLI_fileops.hh). The count lives
 * in the type, so no write to the state can miss it. Constant-initialized and trivially destroyed, so a
 * `thread_local` one costs a plain read; a thread that ends with its state set leaves its count, which only keeps
 * the hot paths asking. */
template<typename T> class ConfineState {
 public:
  constexpr ConfineState() = default;
  ConfineState(const ConfineState &) = delete;
  ConfineState &operator=(const ConfineState &) = delete;
  operator T() const
  {
    return value_;
  }
  ConfineState &operator=(T value)
  {
    value_ = value;
    sync();
    return *this;
  }
  ConfineState &operator+=(T by)
  {
    return *this = T(value_ + by);
  }
  ConfineState &operator-=(T by)
  {
    return *this = T(value_ - by);
  }
  T operator++(int)
  {
    const T was = value_;
    *this = T(value_ + 1);
    return was;
  }
  T operator--(int)
  {
    const T was = value_;
    *this = T(value_ - 1);
    return was;
  }

 private:
  T value_{};
  bool counted_ = false;

  void sync()
  {
    const bool now = value_ != T();
    if (now != counted_) {
      counted_ = now;
      BLI_fileops_confine_open.fetch_add(now ? 1 : -1, std::memory_order_relaxed);
    }
  }
};

/* `depth` and `pending` are declared without `constinit` here, and defined with it (bpy_angelo_guard_confine.cc): a
 * reader in another file then goes through the thread wrapper, a few instructions, where a `constinit` declaration has
 * Apple's toolchain call `_tlv_get_addr` at every read: the allocator hook (record.cc) reads `depth` at each
 * allocation a script makes, which cost a generator-heavy script ~7% on macOS (v210-rc bench, 2026-11-22). */
/** A thread's flag that keeps its share of `hook_event_work` in step with every assignment (as `ConfineState`
 * keeps the hot-path count): constant-initialized and trivially destroyed; a thread that ends with it set leaves its
 * count, which only keeps the hook reading its own flag. */
class CountedFlag {
 public:
  constexpr CountedFlag() = default;
  CountedFlag(const CountedFlag &) = delete;
  CountedFlag &operator=(const CountedFlag &) = delete;
  operator bool() const
  {
    return value_;
  }
  CountedFlag &operator=(bool value);

 private:
  bool value_ = false;
};

/** This thread's depth: inside `run_confined`, a trampoline, or a job a confined thread started. */
extern thread_local ConfineState<int> depth;
/** A script ran on this thread outside `run_confined` (someone rebound the executor): confined until the next
 * `run_confined` ends, failing closed. */
extern thread_local ConfineState<bool> pending;
/** Re-entrance: the hook's own work raises events too. */
extern thread_local bool busy;
/** The confinement's own work at a region's end: still confined, but not journaled. */
extern thread_local bool quiet;
/** The namespace of the extension module `_imp.exec_dynamic`/`exec_builtin` is filling on this thread (one a
 * confined import just created), or null: what its own C initialization adds there is its definition. */
extern thread_local PyObject *defining_namespace;
/** `_imp.create_*`/`exec_*` running on this thread: an extension module's native initialization (pybind11, nanobind,
 * any C extension) setting up its module and types, however it was loaded. */
extern thread_local int extension_initializing;

/** A confined region on this thread (bpy_angelo_guard_confine_region.cc): `region_enter` raises the depth and,
 * outermost, starts recording what the thread makes; `region_leave` lowers it and, outermost, puts back what the
 * region rebound (the journal, from `journal`) and makes what it left alive safe. */
struct RegionMark {
  size_t journal;
  bool outermost;
};
RegionMark region_enter();
void region_leave(const RegionMark &mark, PyObject *findings, PyObject *script_namespace = nullptr);
/** What a trampoline runs and what a confining descriptor holds (borrowed), or null. */
PyObject *deferred_function(PyObject *value);
PyObject *confined_attr_original(PyObject *value);
int region_types_ready();
/** Older objects are frozen while regions run (bpy_angelo_guard_confine_region.cc). */
extern bool regions_frozen;
/** What the outermost region made and left alive, made safe (bpy_angelo_guard_confine_leftovers.cc); `last`: no
 * other region runs, so older holders may be searched. */
void confine_leftovers(PyObject *findings, bool last, PyObject *script_namespace, PyObject *objects);
/** A `gc` function, called as the confinement (the hook lets these through). */
PyObject *gc_call(const char *function, PyObject *argument = nullptr);
/** Whether a confined region made `object`: known only while a region's end is settled (`settle_made`). */
bool made_in_region(PyObject *object);
/** Whether the script's own code made `object` (the innermost Python code running when it was allocated was agent
 * code); false for what installed code made, on the script's behalf or not. Settled like `made_in_region`. */
bool made_by_script(PyObject *object);
/** Forget the cached verdicts on which code is the script's (a code object was just tainted). */
void verdicts_forget();
/** The function a `functools.lru_cache` wrapper really calls (borrowed; its `__wrapped__` is only a settable copy),
 * or null for any other object (bpy_angelo_guard_confine_attr.cc). */
PyObject *lru_function(PyObject *value);
/** Match what confined threads allocated against the young objects (a list), so `made_in_region` answers; undo with
 * `unsettle_made`. `recorded_any`: anything recorded at all. `recording_reset`: forget it (no region runs). */
void settle_made(PyObject *young);
void unsettle_made();
bool recorded_any();
void recording_reset();
/** Wrap the object allocator to record what confined threads allocate; false when this interpreter's object layout
 * is not the one provenance assumes (then every script is refused: fail closed). */
bool recording_install();
bool recording_works();
/** `ConfinedAttr` (bpy_angelo_guard_confine_attr.cc). */
extern PyTypeObject confined_attr_type;
extern PyTypeObject confined_data_attr_type;
int attr_types_ready();
/** A new confining descriptor for a class attribute (data descriptor when `original` is one). */
PyObject *confined_attr_new(PyObject *original);
/** A class a region made: what in it is not installed code becomes a confining descriptor (attr.cc). */
void confine_class(PyTypeObject *type);
/** A function whose code is installed (not the agent's, under the installed folders). */
bool installed_function(PyObject *value);
/** A trampoline, a confining descriptor or a work item: already confined. */
bool confining(PyObject *value);
/** The load-time texts as a region starts (bpy_angelo_guard_confine_texts.cc): a .blend written while confined keeps
 * a text's run-at-load only if the text was so, with the same content, when the region started. */
void region_text_snapshot();
/** A text's content, hashed (bpy_angelo_guard_confine_texts.cc). */
uint64_t text_content(const void *text); /* `Text *` */
/** Python a project carries (bpy_angelo_guard_confine_carriers.cc): noted when the outermost region starts, kept or
 * made inert when written while confined and at the script's end; writing one refused while confined. */
void carriers_snapshot();
void carriers_sweep(PyObject *findings);
bool driver_kept(const void *fcurve);
bool style_module_kept(const void *module);
const char *new_library_refusal();
/** `expression` null: the driver's own; `type` < 0: the driver's own. */
const char *driver_refusal(const void *driver, const char *expression, int type);
bool load_time_kept(const void *text);
/** The person's trusted run-at-load content (bpy_angelo_autorun_trust.cc): the file gate's two entries. */
bool autorun_trusted(const void *text);
void autorun_trust(void *text);
/** Whether any agent code has run in this process: until then the hook returns at once. */
extern std::atomic<bool> armed;

/** For good: every hot path asks from now on, at 2.0.0's cost (BLI_fileops.hh, `BLI_fileops_confine_always`). */
void confine_ask_always();

/**
 * Set while the audit event being judged on this thread is a compile or an unmarshal whose input provenance proved is
 * an installed file's own content (a `.pyc` equal to the installed file, a source equal to the file it is compiled
 * under, a frozen module's bytes); cleared when `compile` returns and at the next audit event on the thread, so after
 * an unmarshal it lasts until then (every Python-level way to make a code object raises an event first; C code
 * making one meanwhile, such as a traceback's empty code, is exempt with it). Code objects made meanwhile are that
 * file's, not the agent's (`born_confined`). Decided by the bytes, never by the importing objects, which a script can
 * build (BREAKIT break-it-confine-fixes-b31e34840ca MUST-1).
 */
extern thread_local CountedFlag installed_bytes_verified;
/** The audit hook's per-event work, as one word it reads once per event (Ruling 17: the coordinator's (Q), after the
 * macOS bench, 2026-11-22): nonzero while Strict script protection is on (`HOOK_WORK_STRICT`, kept by `store_strict`,
 * added before the flag turns on and taken off after it turns off) or while any thread has `installed_bytes_verified`
 * set (one each, kept by `CountedFlag`). With it zero, the usual event pays one relaxed load and nothing else: no
 * Strict read, no thread-local access, no write. The thread that set its mark sees its own count first, so its next
 * event clears it, as clearing at every event did. */
extern std::atomic<int> hook_event_work;
inline constexpr int HOOK_WORK_STRICT = 1 << 20;

/**
 * Whether `path` names a URL or a protocol rather than a file: a scheme of two or more letters, digits, `+`, `-`, `.`
 * or `,` before a `:` (`http://`, `tcp:`, `concat:`, `subfile,,...:`; a Windows drive letter is one letter, so `C:\` is
 * a file). A confined script's path that names one is refused (`NETWORK`), whatever the library: FFmpeg, and any
 * other reader that takes URLs, would open it natively, where no Python socket event is raised (BREAKIT
 * reread-r210-1c2c4edaf48 M-1). `file:` is refused too: a script names files by path.
 */
bool names_a_url(const char *path);

/** Whether a code object's file name is a trusted file's (an installed path, or `<frozen ...>`). */
bool trusted_name(PyObject *name);

/** Count `code` and its nested code constants, however deep, that are now named as agent code (MARK, DRIVER), each
 * once by identity, while they live (bpy_angelo_guard_confine.cc, `counted_codes`). Called after a rename: the
 * watcher read their names when they were made. GIL. */
bool count_agent_code_tree(PyObject *code);

/** `_angelo_guard.ScriptConfined` (a PermissionError subclass with `reason` and `what`). */
extern PyObject *script_confined_type;
/** `_angelo_guard.Deferred`: a callable run confined (the trampoline). */
extern PyTypeObject deferred_type;

/** Set `ScriptConfined(reason, what)` as the current exception; returns -1 (for the hook) . */
int refuse(const char *reason, const char *what);

/** Whether `code` is agent code: compiled under MARK or DRIVER, or tainted (made or run while confined). */
bool agent_code(PyCodeObject *code);
/** Record `code` and every code object it holds as agent code. */
bool taint(PyObject *code);
/** Record a file name as agent code's (a text or file the confined thread compiled). */
void taint_name(PyObject *name);
/** Whether a frame of agent code is on this thread's stack (GIL). */
bool frames_confined();
/** Whether this thread is confined now (GIL). */
bool confined_now();

/** A new reference to `function` run confined (an existing trampoline comes back as it is). */
PyObject *defer(PyObject *function);
/** `defer`, for chat `chat` (a handle; 0: none) instead of this thread's: a class attribute runs for the chat whose
 * script made the class (attr.cc). */
PyObject *defer_for(PyObject *function, int chat);

/** `_angelo_guard.WorkItem` and `run_work` (bpy_angelo_guard_confine_work.cc). */
extern PyTypeObject work_item_type;
int work_item_type_ready();
PyObject *run_work(PyObject *self, PyObject *args);

/** The namespace journal (bpy_angelo_guard_confine_journal.cc). */
size_t journal_mark();
void journal_undo(size_t mark, PyObject *findings);
void journal_watch_loaded();
/** Whether the journal watches this module namespace (an installed module's). */
bool journal_watches(PyObject *dict);
PyObject *guard_watch_modules(PyObject *self, PyObject *names);

/** Whether `name` (a code object's file name) marks agent code: MARK, DRIVER or a tainted name. */
bool agent_name(PyObject *name);

/** Where code comes from (bpy_angelo_guard_confine_provenance.cc): each returns -1 with ScriptConfined set when
 * refused (called while confined). */
void provenance_install();
/** Whether the running code is an installed import's own work (bpy_angelo_guard_confine_journal.cc): an extension's
 * native initialization (`extension_initializing`), or, walking out from the innermost frame, an installed module's
 * top level or the import system's frame executing a module (`_load_unlocked`, `_exec`) is reached with no agent
 * frame on the way. A module's top level, the helpers it calls (`Tf.PrepareModule`, `enum._convert_`, a class's
 * `__init_subclass__`), pybind11 setting its classes' methods, the import system's own `sys.modules` bookkeeping,
 * however the module was loaded; never what a script, or an import hook or loader it left, does. */
bool in_installed_import();
/** The namespace of the installed module whose top level is running (as `in_installed_import` finds it), borrowed;
 * null when it is not one (the import system's own frames, or agent code first). */
PyObject *installed_import_globals();
/** Set when the script itself changed installed code (a module's namespace, the builtins, an installed class) in
 * this thread's region: from then on no installed module is imported afresh in it (bpy_angelo_guard_confine_hook.cc),
 * so no import runs what the script chose. Reset when the outermost region starts. */
extern thread_local bool region_seeded;
/** Refuse a fresh import (or a module body run) in a seeded region, naming what seeded it (journal.cc). */
int refuse_seeded_import();
/** An installed file's (or a frozen module's) top level (journal.cc). */
bool installed_body(PyCodeObject *code);
void import_frames_install();
/** The whole process's state (bpy_angelo_guard_confine_process.cc): noted when the first confined region starts, put
 * back when the last one ends; and the wrappers for what no event shows or what is refused. */
void process_snapshot();
void process_restore(PyObject *findings);
void install_process_wrappers();
/** Suspended work a region left (bpy_angelo_guard_confine_resume.cc): `resume_install` takes the confinement's
 * `sys.monitoring` tool; `resume_note` notes a generator, coroutine or async generator the region made, so each later
 * step of it that starts outside a region runs as one (false: not one, or no tool). */
void resume_install();
/** `os.environ` and `os.environb` as views of the C environment (bpy_angelo_guard_confine_environ.cc). */
void install_environ_view();
/** `io.open_code`'s hook: code Angelo itself loads from a file a script wrote is refused (_hook.cc). */
void install_open_code_hook();
/** Windows' pipe pair a process makes for itself (bpy_angelo_guard_confine_hook.cc): the `CreateNamedPipe` wrapper
 * marks its own judged call, and the name it made, which one `CreateFile` of this thread may then connect to. */
void local_pipe_creating(bool creating);
void local_pipe_created(const std::string &name);
std::string pipe_key(const char *name);
bool environ_view(PyObject *object);
bool resume_ready();
bool resume_note(PyObject *object);
/** `sys.monitoring.<name>` as Python had it (borrowed; the wrappers in bpy_angelo_guard_confine_wrap_io.cc refuse a
 * confined thread's calls). */
PyObject *monitoring_original(const char *name);
/** -1 with RecursionError set when this thread's native stack is nearly used up: every trampoline entry asks first
 * (a script's callable can re-enter itself through C alone, faster than CPython's recursion count notices). */
int native_stack_check();
/** Whether the first region's snapshot is held (a region runs on some thread). */
bool process_snapshot_taken();
/** A change to the whole process from confined code (not an installed import's own work): -1 with ScriptConfined
 * set when refused; `always`: refused inside a region too (the environment, the working folder, the file-creation
 * mask), else only outside one (nothing would put it back). 0 to go on. */
int process_change_refused(const char *what, bool always);
/** Signals, the socket timeout and the warning filters (bpy_angelo_guard_confine_signals.cc): snapshot and restore
 * with the process's; this thread's signal mask when its region ends; -1 with ScriptConfined set when a confined
 * `signal.signal` is refused (outside a region, or over a native handler). */
void signals_snapshot();
void signals_restore(PyObject *findings);
void signals_restore_dispositions(PyObject *findings);
void signals_thread_restore(PyObject *findings);
int signal_change_noted(PyObject *args);
void install_signal_wrappers();
/** `_signal.signal` as Python had it (borrowed; bpy_angelo_guard_confine_wrap.cc). */
PyObject *guard_original_signal();
/** Shared by the module's files (bpy_angelo_guard_confine.cc and its _run, _roots, _deferred). */
bool refuse_if_confined(const char *what);
/** A network share a script was refused: for the person (console, `network_shares_refused()`), never the agent. */
void person_network_share_refused(const std::string &share);
/** Whether Python code runs on this thread now (a frame on its stack); false without the GIL. Any thread. */
bool python_on_stack();
bool name_is(PyObject *name, const char *text);
int deferred_type_ready();
bool add_each(PyObject *items, void (*add)(const std::string &));
PyObject *guard_run_confined(PyObject *self, PyObject *args, PyObject *kwargs);
PyObject *guard_set_compiler(PyObject *self, PyObject *function);
PyObject *guard_set_sweep(PyObject *self, PyObject *args);
PyObject *guard_add_roots(PyObject *self, PyObject *args);
PyObject *guard_add_policy(PyObject *self, PyObject *args);
PyObject *guard_add_chat_workspaces(PyObject *self, PyObject *args);
PyObject *guard_chat_workspace(PyObject *self, PyObject *arg);
PyObject *guard_run_chat(PyObject *self, PyObject *args);
PyObject *guard_retire_chat(PyObject *self, PyObject *arg);
PyObject *guard_judge_path(PyObject *self, PyObject *args);
/** What a script reads of the code around it (bpy_angelo_guard_confine_opaque.cc): frames not its own are opaque to
 * it, Angelo's package can't be imported by name. `angelo_package(name)` names the package at install; each module
 * of it the import system adds later is Angelo's too. */
PyObject *guard_angelo_package(PyObject *self, PyObject *name);
void opaque_module_added(PyObject *key, PyObject *module);
int install_wrappers_opaque();
/** `own_path`, `owned_path`, `disown_path`, `process_ours` (bpy_angelo_guard_confine_owned.cc). */
extern PyMethodDef owned_methods[];
/** Whether the nearest frame, walking out, is a script's before it is Angelo's (opaque.cc). */
bool script_calling();
/** Whether a frame of Angelo's own package is on this thread's stack (opaque.cc): a call that comes through Angelo's
 * code, not another add-on's or a test harness's own. */
bool angelo_on_stack();
/** Whether `key` (a resolved path) is, or lies inside, a file or folder Angelo made (owned.cc). */
bool owned_or_inside_owned(const std::string &key);
/** Whether `path` itself (not a folder above it) is a file or folder Angelo recorded, by identity (owned.cc). */
bool owned_exactly(const std::string &path);
/** Record `path` as Angelo's by identity (owned.cc); the caller decided it may. */
bool record_owned(const std::string &path);
#ifndef _WIN32
struct FileIdentity {
  long long dev = 0;
  uint64_t ino = 0;

  bool operator<(const FileIdentity &other) const
  {
    return dev < other.dev || (dev == other.dev && ino < other.ino);
  }
  bool operator==(const FileIdentity &other) const
  {
    return dev == other.dev && ino == other.ino;
  }
};
/** Close and forget a pinned owned non-directory file record by exact `(device, inode)` after removal (owned.cc). */
bool retire_owned_file(long long device, uint64_t inode);
/** Close and forget any pinned owned non-directory file records in `targets` whose last link is gone, in one
 * locked pass over the ownership registry (owned.cc). Returns the retired identities. */
std::vector<FileIdentity> retire_owned_files(std::vector<FileIdentity> targets);
/** End this process's record of an owned directory by exact `(device, inode)` (owned.cc). */
bool release_owned_directory(long long device, uint64_t inode);
/** Self-test `retire_file_records`'s `close_uncertain` latch on a disposable local record (owned.cc). */
bool test_retire_file_close_error_latch(const std::string &path);
/** Self-test that `retire_file_records` refuses unpinned (`fd < 0`) identity-only records (owned.cc). */
bool test_retire_file_refuses_unpinned();
/** Self-test `retire_file_records` batch pass with mixed retired, latched close-error, unpinned, and live records. */
bool test_retire_files_batch_mixed(const std::string &retire_path,
                                   const std::string &latch_path,
                                   const std::string &live_path);
#endif
/** Whether `path` was born since this process's first script region began (or its birth time is unknown): a
 * script could have made it (C's change record keeps no folder made). */
bool born_since_first_region(const std::string &path);
/** Where Angelo's code may write a path (writable_access.cc): private, made, or named by the person. */
bool may_write(const std::string &path);
enum class Refusal;
/** As above, using the verdict already obtained for a tagged writer's final path (beside.cc). */
bool may_write_with_verdict(const std::string &path, Refusal verdict);
/** `may_write` for a writer that reads the property `*tag` (`typed_tag`): also a path the person typed there, and
 * with `allow_staging` a held job staging directory (`writer_staging`). */
bool may_write_for(const std::string &path, const std::string *tag, bool allow_staging = false);
bool may_write_confirmed_output(const std::string &path);
/** writable_paths.cc's reading of a path, shared with beside.cc: the one spelling C judges (Windows' forms folded;
 * empty: refused), its resolved key (empty: unanswerable), whether its last part is a link, whether `key` lies in
 * `folder`, whether confinement acts in this process (a script region began), whether `key` is or lies in the open
 * document's folder, whether a folder is too wide to name whole, and whether a script made `plain` or a folder above
 * it. */
std::string write_plain(const std::string &path);
std::string write_key(const std::string &path, bool folder);
bool write_link_at(const std::string &path);
bool write_inside(const std::string &key, const std::string &folder);
bool write_confinement_active();
std::string global_blendfile_path();
bool write_in_document_folder(const std::string &key);
bool too_wide(const std::string &key);
bool write_script_made_on_the_way(const std::string &plain);
/** tagged.cc: the file gate records data-blocks and RNA property sets from confined threads. */
void script_id_made(unsigned int session_uid, const char *source_file);
void script_property_set(const PointerRNA &ptr, const char *identifier);
void script_native_property_set(unsigned int owner_session_uid,
                                const void *struct_type,
                                const char *identifier);
void strip_provenance_set(uint64_t strip_uid, const char *prop, bool is_agent);
void strip_provenance_copy(uint64_t src_uid, uint64_t dst_uid);
void asset_library_origin_set(const void *library, bool is_agent);
void asset_library_origin_forget(const void *library);
bool id_script_originated(unsigned int session_uid);
void script_owner_property_propagate(unsigned int src_uid,
                                     unsigned int dst_uid,
                                     const char *struct_name,
                                     const char *identifier,
                                     const char *value_str,
                                     bool force_taint);
bool file_script_wrote(const char *filepath);
uint64_t strip_provenance_snapshot(uint64_t strip_uid);
void strip_provenance_restore(uint64_t strip_uid, uint64_t bits);
void strip_provenance_prune(const uint64_t *keep_uids, size_t keep_count);
void *script_property_edit_begin(const PointerRNA &ptr, const char *identifier, angelo_writers::PropertyEditKind kind);
bool script_property_edit_end(void *edit, const PointerRNA &ptr, bool accepted,
                              const angelo_writers::PropertyValue *requested = nullptr);
void finish_pending_writer_store();
angelo_writers::Property writer_property_for_set(std::string_view type, std::string_view identifier);
using WriterValueDigest = std::array<uint8_t, 32>;
std::optional<WriterValueDigest> writer_property_value(PointerRNA &ptr, PropertyRNA *prop);
std::optional<WriterValueDigest> writer_requested_value(const angelo_writers::PropertyValue &requested);
inline constexpr char unidentified_writer_instance[] = "?";
std::string writer_instance_key(const PointerRNA &ptr);
enum class RNAPlace { None, Network, Folder, NamePart };
RNAPlace rna_place_kind(PropertyRNA *prop);
PyObject *guard_script_set(PyObject *self, PyObject *args);
PyObject *guard_script_originated(PyObject *self, PyObject *arg);
PyObject *guard_derived_ineligible(PyObject *self, PyObject *arg);
PyObject *guard_asset_library_script_set(PyObject *self, PyObject *arg);
PyObject *guard_strip_script_set(PyObject *self, PyObject *args);
PyObject *guard_workspace_keep_alias(PyObject *self, PyObject *arg);
PyObject *guard_workspace_dependency_is_remote(PyObject *self, PyObject *arg);
/** beside.cc: person's last opened/saved document filepath (for live `//` resolution on main thread). */
std::string person_document_filepath();
/** beside.cc: true when a script/agent modal replaced the open document and the person has not
 * subsequently opened or saved one (OP1-06). */
bool document_replaced_by_agent();
/** beside.cc: `output_allowed_for(path, owner_pointer, data_pointer, identifier)`, the writers' judge from Python. */
PyObject *guard_output_allowed_for(PyObject *self, PyObject *args);
PyObject *guard_folder_allowed_for(PyObject *self, PyObject *args);
/** The Python method `make_dir_beside` (beside.cc), in `writable_methods`. */
PyObject *guard_make_dir_beside(PyObject *self, PyObject *args);
/** The tag of the property `identifier` of the data at `data` in the data-block `owner`, as a typed path is kept
 * under it (writable_vouches.cc). */
std::string typed_tag(const ID *owner, const void *data, const char *identifier);
/** Record a path the person (or a program they connected) gave Angelo to write, for this process only: a file, or
 * (`persist` false: one call's) a folder of Blender's own. */
bool vouch(const std::string &path, bool folder, bool persist);
/** Record a program Angelo found or the person chose, to start only (`may_run`), never to write: its real file, not a
 * link. Once a script region has run, a program already recorded keeps the facts it had then (`add_program`). */
bool vouch_program(const std::string &path);
/** A script region began (owned.cc's region start): from now on `may_write` judges. */
void writable_region_began();
/** writers.cc: the chat a write on this thread is for: its job's (begun by that chat's code), else the chat whose
 * region runs here; 0 for none (the person's later write, Angelo's own writers). */
int writing_chat();

/** The writers' gate (bpy_angelo_guard_confine_writers.cc, `BLI_angelo_writers.hh`): how many outermost regions run
 * (a writer job that begins meanwhile begins inside one), and its installation. */
void writers_region_entered();
void writers_region_left();
void writers_install();
extern PyMethodDef writers_methods[];
extern PyMethodDef writable_methods[];
/** `os.kill` / `os.killpg`: a confined thread signals nothing; Angelo's own code only itself and its descendants. */
int signal_refused(const char *event, PyObject *args, bool confined);
/** This thread's outermost region begins: what Angelo records while it runs must be made since (_owned.cc). */
void owned_region_began();

/** The C audit hook. */
int hook(const char *event, PyObject *args, void *user_data);
/** Replace the Python entry points a script could use to escape unseen (os.open's descriptor folder,
 * `_posixsubprocess.fork_exec`, thread starts, atexit, signal handlers, codec searches). Originals stay in C. */
int install_wrappers();

}  // namespace blender::angelo_guard

namespace blender {
/** The denied operators' refusal for an operator (`WM_OT_url_open` and its Python form `wm.url_open`), or null. */
const char *BPY_angelo_guard_operator_refusal_id(const char *idname, const char *py_idname);
}  // namespace blender
