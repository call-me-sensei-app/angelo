/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <cstdint>

/** \file
 * The confinement of agent scripts, kept in C (doc/angelo/script_confinement.rst).
 *
 * A thread is confined while it runs agent code: from `_angelo_guard.run_confined` until it returns, inside a
 * trampoline (`_angelo_guard.defer`: what a script leaves for later), or while a frame of agent code is on its
 * stack. The audit hook, the operator gate, the registration points (timers, message bus, draw handlers) and the
 * file gate (`BLI_fileops_gate_set`) read it. No Python object holds any of it.
 */

struct _object;

namespace blender {
template<typename Function> class FunctionRef;
namespace angelo_writers {
struct Input;
}

struct bContext;
enum class BLI_FileOperation;
struct ID;
struct PointerRNA;
struct PropertyRNA;
struct RenderEngine;
struct StructRNA;
struct wmOperatorType;

bool BPY_angelo_guard_move_destination_refused(const char *from, const char *to, bool *r_rename_only);

/** Register the confinement's audit hook (a C callback). Call before Python starts (`BPY_python_start`). */
void BPY_angelo_guard_confine_install();
/** Add the confinement's methods to `_bpy._angelo_guard`. */
void BPY_angelo_guard_confine_add(_object *module);

/** Whether this thread runs agent code now: its depth, or a frame of agent code on its stack. Needs the GIL. */
bool BPY_angelo_guard_confined();
/** A class about to be registered with RNA (`bpy.utils.register_class`, before the native registrar runs and RNA
 * publishes it; looking up its attributes may already have run Python): one a confined thread registers is the script's while it lives, from now on, so no dispatch into it can come
 * first. Returns whether this call marked it; pass that to `..._register_failed` if RNA refuses the class. Needs the
 * GIL (bpy_angelo_guard_confine_render.cc). */
bool BPY_angelo_guard_class_registering(_object *py_class);
/** RNA refused the class `..._registering` was told of: a mark that call made goes again, unless RNA published the
 * class meanwhile (a nested registration of it succeeded): a published script class keeps its mark for life. */
void BPY_angelo_guard_class_register_failed(_object *py_class, bool marked);
/** A class RNA registered (`srna` its new type): one registered outside any script has the Python functions it holds
 * for `srna`'s registrable callbacks recorded, for this registration only. Needs the GIL. */
void BPY_angelo_guard_class_registered(_object *py_class, const StructRNA *srna);
/** Inside a render engine's internal a confined thread reached (bpy_angelo_guard_confine_render.cc): whether the
 * engine Blender dispatched the callback to is `owner`, the render engine the session or engine in use belongs to.
 * False with a Python error (a refusal) if not. Always true outside scripts. Needs the GIL. */
bool BPY_angelo_guard_render_owner_ok(const RenderEngine *owner);
/** A class whose RNA extension goes (unregistered, replaced, freed): its recorded callbacks go (a script's mark stays
 * while the class lives). */
void BPY_angelo_guard_class_unregistered(_object *py_class);
/** Around Blender's whole dispatch into a registered class (`bpy_class_call`, from making its instance to converting
 * its result): a script's class's dispatch, and everything inside it, never reaches the render engines' internals.
 * `end` takes what `begin` returned. Needs the GIL. */
bool BPY_angelo_guard_class_dispatch_begin(_object *py_class);
void BPY_angelo_guard_class_dispatch_end(bool began);
/** Around Blender's own call into a registered class's method (`bpy_class_call`): `callable` is what it calls for
 * the RNA method `method` (a static string), on the native struct `owner` (the instance's data: a render engine's
 * `RenderEngine`). The render engines' internals are reached only from inside such a call
 * (bpy_angelo_guard_confine_render.cc). Needs the GIL. */
bool BPY_angelo_guard_class_call_enter(_object *py_class,
                                       _object *callable,
                                       const char *method,
                                       const void *owner);
/** `entered`: what the matching `BPY_angelo_guard_class_call_enter` returned. */
void BPY_angelo_guard_class_call_leave(bool entered);
/** A confined script writing to Preferences or the keymap (any property, item, slice or function of theirs): the
 * refusal, or null. */
const char *BPY_angelo_guard_write_refusal(const PointerRNA *ptr);
/** A function that moves the person's pointer or opens a popup under it (`Window.cursor_warp`,
 * `WindowManager.popup_menu`...), called by an agent script: its reason, else null (the 2.0.0
 * break-it review's clickjacking: the person's next click must go where they aimed it). */
const char *BPY_angelo_guard_input_refusal(const PointerRNA *ptr, const char *function);
/** A value a confined script sets that brings Python into the project: a driver expression that needs Python (or the
 * driver's type made scripted over one), a style module's script, or switching on a style module. Null: allowed. */
const char *BPY_angelo_guard_value_refusal(const PointerRNA *ptr,
                                           PropertyRNA *prop,
                                           const char *string_value,
                                           int int_value,
                                           bool pointer_set);
/** `bpy.data.libraries.write` while confined, with a library the script linked that brings code which runs when a file
 * opens: the refusal, or null. */
const char *BPY_angelo_guard_library_write_refusal();
/** Around a call that runs without the GIL (an operator): when this thread is confined (agent code on its stack
 * included), it stays confined inside, where its frames can't be read. Returns whether it held; then release. */
bool BPY_angelo_guard_hold();
void BPY_angelo_guard_release();
/** Arm the confinement's checks now (before a driver's Python first runs). */
void BPY_angelo_guard_arm();
/** This thread's depth alone (no GIL needed): the file gate and window-manager jobs read it. */
bool BPY_angelo_guard_thread_confined();
/** The state to give a job thread a confined thread started (`WM_jobs_start`): 0 when not confined, else odd, the
 * chat its region runs for in the bits above (doc/angelo/script_confinement.rst, "Each chat's own folder"). */
int BPY_angelo_guard_thread_depth();
/** Run confined with what `BPY_angelo_guard_thread_depth` gave (a job's thread: what its starter had; 0: nothing),
 * for the chat it names; `leave` with the same value. */
void BPY_angelo_guard_thread_enter(int depth);
void BPY_angelo_guard_thread_leave(int depth);

/** `function` (a new reference) wrapped to run confined wherever it runs later, when this thread is confined; else
 * `function` itself (a new reference). For registration points: timers, the message bus, draw handlers. */
_object *BPY_angelo_guard_defer_if_confined(_object *function);
/** The callable a trampoline (`_angelo_guard.defer`) runs (borrowed), or null when `value` is not one. Read-only, runs
 * nobody's code: for what Blender inspects of a callable it holds (a handler's persistence mark and argument count, a
 * timer's identity), never to call or hand out the unwrapped callable. */
_object *BPY_angelo_guard_deferred_function(_object *value);

/** Why a confined thread may never call operator `ot` by its idname alone (programs, installs,
 * preferences, grants), checked before binding operator properties so an unconditionally denied
 * operator fails with its operator/grant refusal rather than a path-argument refusal. */
const char *BPY_angelo_guard_operator_id_refusal(wmOperatorType *ot);
/** Why a confined thread may not run operator `ot` with properties `ptr` (an English refusal), or null when it may
 * or the thread is not confined: the denied operators (programs, installs, preferences, grants), every file and
 * folder path property, and the file an operator writes from context (a text's, an image's, the render output). */
const char *BPY_angelo_guard_operator_refusal(bContext *C, wmOperatorType *ot, PointerRNA *ptr);
/** Why a confined thread may not set file or folder path property `prop` to `value`, or null. Every RNA path a
 * Blender writer later uses (a text's or image's file, the render output, a cache folder, a library) is judged here,
 * when it is set. */
const char *BPY_angelo_guard_path_property_refusal(PropertyRNA *prop, const char *value);
/** A confined thread sets the string property `prop` of `ptr` (data, never a function's parameter) to `value`: a
 * path is set as asked (it is tagged as the script's where every property is set, and writers judge what they
 * write from it); any other string may only lead down from where a writer joins it (no `..` part, leading separator,
 * drive or share). The refusal, or null (output.cc). */
const char *BPY_angelo_guard_output_path_refusal(const PointerRNA *ptr, PropertyRNA *prop, const char *value);
/** A confined thread setting `ptr[key] = value` via IDProperty subscript on `OperatorProperties`,
 * `IDPropertyWrapPtr`, or a mapped path RNA property: refusal reason, or null. */
const char *BPY_angelo_guard_subscript_path_refusal(const PointerRNA *ptr,
                                                    const char *key,
                                                    const char *value);
/* Round 3 (the re-read of f9f24cc6ffd, "the data decides, not the place"): what a writer asks. Any thread, no GIL.
 * A writer judges a write iff any input its output path is built from is script-set (`script_set` of its owner and
 * property), or its owner is script-originated, or its job started inside a script region; then it asks
 * `output_allowed` with the path it is about to write and the property it read it from. A person's job on the
 * person's own data is never judged. */

/** Whether a confined thread set the property `prop` (its RNA identifier) of data of the RNA type `type` (or a type
 * refining it) in the data-block `owner`, or `owner` is script-originated (all a null `type` or `prop` asks).
 * False for a null `owner`. */
bool BPY_angelo_guard_script_set(const ID *owner, const char *type, const char *prop);
/** Who set this input on the original data-block. Locations and escaping name parts can use its maker.
 * `angelo_writers::NOT_STEERED` when no script supplied it, 0 when no one chat can be attributed. */
int BPY_angelo_guard_script_setter(const ID *owner,
                                  const angelo_writers::Input &input,
                                  FunctionRef<const void *()> original_data);
/** Whether this input property's current value on the original data-block holds an agent setter vote itself
 * (excluding owner-maker fallback and refinement-only steering). */
bool BPY_angelo_guard_current_value_is_agent_chosen(const ID *owner,
                                                    const angelo_writers::Input &input);
/** Whether the data-block `id` was created, copied, appended or linked inside a script region (by its session
 * uid): every path value it holds counts as script-set. False for null. */
bool BPY_angelo_guard_script_originated(const ID *id);
/** Whether `id` is ineligible to derive S1 write roots: either script-originated OR loaded from any
 * `.blend` file while `BLI_angelo_agent_origin_active()`. False for null. */
bool BPY_angelo_guard_derived_ineligible(const ID *id);
/** Whether the given `bUserAssetLibrary *` was added or modified by an agent / agent modal. */
bool BPY_angelo_guard_asset_library_script_set(const void *library);
/** Whether the specific Sequencer strip `strip` (or its property `prop`, e.g. "directory", "filepath",
 * "sound", "proxy.directory", "proxy.filepath") was authored by an agent script or a script-opened
 * file-picker/modal (or its owning `scene` is script-originated). Per-strip only: never taints other strips. */
bool BPY_angelo_guard_strip_script_set(const ID *scene, uint64_t strip_uid, const char *prop);
/** Whether a writer may write `path` (absolute, as expanded: frame, view, extension, templates), read from the
 * property `prop` of `data` in `owner` (the tag): what the person typed into THAT property (a typed pattern covers its
 * own expansions: frames, views, camera); then, when the path itself is the script's (`steering`: the stable chat
 * identity agreed on by the inputs, 0 for mixed or unknown, `angelo_writers::NOT_STEERED` otherwise), never a
 * place the script could not change (private, startup, tool-output, a share, a chat's folder unless that chat alone
 * steered it and writes now); then a place C says Angelo may write, or a new file below an accepted anchor (the open
 * document's folder,
 * a person-named file's folder), which C makes and records. */
bool BPY_angelo_guard_output_allowed(
    const char *path, const ID *owner, const void *data, const char *prop, int steering);

/** The folder judge for writers that write into a folder they read from data (a cache, a bake, a sequence of
 * proxies): the folder the person typed into THAT property; when `steering`, never a place the script could not
 * change; a folder C says Angelo may write, or a NEW folder below an accepted anchor, which C makes here (each part,
 * following no link) and records as Angelo's. Any thread. */
bool BPY_angelo_guard_folder_allowed(
    const char *dir, const ID *owner, const void *data, const char *prop, int steering);
/** As `BPY_angelo_guard_folder_allowed`, without creating a missing folder on disk. Any thread. */
bool BPY_angelo_guard_folder_check(
    const char *dir, const ID *owner, const void *data, const char *prop, int steering);
/** The window manager opened or saved the document (main thread, after load-post / a successful save): its folder
 * is the create-beside anchor when the person did it, and none when a script's turn did (beside.cc). */
void BPY_angelo_guard_document_settled();
/** Before the first document loads (WM_init, before the startup file; no Python needed): the share connections
 * Windows has now are the person's, the only deviceless ones that count later (remote.hh; head-10/11 re-read). */
void BPY_angelo_guard_connections_at_start();
/** Before a document is read (a startup file of the person's, or any file): the start snapshot is complete, so what
 * the document's own paths connect while it loads never counts (Head 20 read R-8). Waits only while it is still being
 * taken; the factory startup reads no file and never waits. */
void BPY_angelo_guard_connections_ready();
/** The refusal for a confined thread making code run when a file opens (a text's `use_module` set True), or null. */
const char *BPY_angelo_guard_load_time_refusal(PointerRNA *ptr, PropertyRNA *prop);
/** Whether `idname` (`ANGELO_OT_x` or `angelo.x`) is a grant operator (the registry the grant guard passed to
 * `add_denied_operators`). No GIL needed: the interface refuses to draw such a button while confined. */
bool BPY_angelo_guard_is_grant_operator(const char *idname);
/** Set `ScriptConfined(reason, what)` as the current Python exception. */
void BPY_angelo_guard_raise(const char *reason, const char *what);
/** A Python-facing loader of Blender's (`bpy.utils.previews.load`) reads `path` for a confined thread: judged as a
 * read when it is asked, as `open` is (head-12 re-read SHOULD). True with the refusal raised; false otherwise. */
bool BPY_angelo_guard_read_refused_raise(const char *path);

/** A native address given to a Python entry as a number: true, with the refusal raised,
 * while a script is confined; false otherwise. `what` names the entry (bpy_angelo_guard_confine_pointers.cc). */
bool BPY_angelo_guard_number_pointer_refused(const char *what);
/** A Blender data argument of a Python entry: the data of a `bpy_struct` of `type` (or a subtype), or, outside a
 * confined script, a number (an older caller's `as_pointer()`). Null with a Python error set otherwise. */
void *BPY_angelo_guard_data_arg(_object *value, const StructRNA *type, const char *what);

/** Whether the file gate refuses the operation on a confined thread (depth, no GIL). */
bool BPY_angelo_guard_path_refused(const char *path, BLI_FileOperation operation, int mode);

/** Blender is reading preferences (true around the add-on reset of a read that loads them, false after): a cause
 * Strict script protection may turn off for (bpy_angelo_guard_strict.cc). Main thread. */
void BPY_angelo_guard_preferences_read(bool reading);
/** Why a confined thread may not change the RNA definition of `srna` (register, unregister, redefine or remove a
 * property of Preferences, add-on preferences or the keymap), or null (the review of a121c9a, M2). */
const char *BPY_angelo_guard_definition_refusal(const StructRNA *srna);

}  // namespace blender
