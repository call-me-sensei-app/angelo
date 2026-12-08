/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file Confinement's Python wrappers and their shared installation helpers. */

#include <Python.h>

#include <string>
#include <vector>

namespace blender::angelo_guard {

/** Whether `value` is evidently the script's code: a function of agent or uninstalled code, or a method, static or
 * class method, property, `lru_cache`, partial or callable object whose class calls one (attr.cc). */
bool agent_callable(PyObject *value, int level = 0);
/** Whether `value` is installed code as an attribute (an installed function, a method of one on an object the
 * script didn't make, a descriptor or builtin of a module or class): never a builtin bound to the script's data. */
bool installed_attribute(PyObject *value);
/** `weakref.finalize._registry` as this thread's outermost region found it, and every record added since judged at
 * its end: a genuine record runs confined and never at exit, anything else is removed (_leftovers.cc). */
void finalize_snapshot();
void finalize_settle(PyObject *findings);
PyObject *guard_add_bytecode_loaders(PyObject *self, PyObject *codes);
bool in_bytecode_loader();
int provenance_compile(PyObject *args);
int provenance_code_new(PyObject *args);
int provenance_marshal(const char *event, PyObject *args);
/** A confined thread's new SQLite connection: no database can be attached to it (bpy_angelo_guard_confine_wrap_io). */
void sqlite_connected(PyObject *connection);
/** Inside `_imp.get_frozen_object` for a frozen module's own bytes on this thread (bpy_angelo_guard_confine_wrap.cc). */
extern thread_local int loading_frozen;
/** Inside `socket.socketpair` on this thread: its own socket events may be allowed (`socketpair_event_allowed`). */
extern thread_local int making_socketpair;
/** Whether network event `name` (`args`) is `socket.socketpair`'s own, made while this thread is inside it: only
 * `socket.__new__`, and `socket.bind` / `socket.connect` to a loopback address, with every Python frame between the
 * event and the socketpair call the standard library's own `socket.py` code, never agent code (break-it-confine-
 * reparse 36bcdd2 read MUST-4: the allowance was thread-wide, and a `__del__`, a gc callback or a signal handler run
 * inside socketpair could open a connection). */
bool socketpair_event_allowed(const char *name, PyObject *args);
/** The second set of wrappers (bpy_angelo_guard_confine_wrap_io.cc). */
int install_wrappers_io();
/** `shutil.move` with its paths as text before its own event (bpy_angelo_guard_confine_wrap_move.cc). */
int install_wrappers_move();
/** Whether a move's source, as its audit event carries it, is text the hook can judge (`str` or `bytes`). */
bool move_argument_readable(PyObject *value);
/** The stat family's wrappers (bpy_angelo_guard_confine_wrap_lookup.cc): those only the network check needs are
 * installed only with Strict script protection on (`install_strict_lookups`). */
int install_wrappers_lookup();
/** The wrappers only Strict script protection needs (Ruling 17), when it turns on (or already is at install): the
 * stat family's and `os.DirEntry`'s network check, and the descriptor-ownership layer (wrap_io.cc, made.cc). Each
 * once; needs the GIL. */
void install_strict_lookups();
/** Those wrappers removed again when Strict script protection turns off: every module attribute and reference the
 * install replaced holds the original again (one walk), so the stat family is CPython's own. Needs the GIL. */
void remove_strict_lookups();
/** `os.DirEntry`'s original methods back (bpy_angelo_guard_confine_wrap_lookup_entry.cc). */
void remove_wrappers_entry();
/** `os.DirEntry`'s wrappers, installed with the strict lookups (bpy_angelo_guard_confine_wrap_lookup_entry.cc). */
int install_wrappers_entry();
/** For the file gate (`BLI_FileGate::lookup_refused`): a confined thread's lookup that would reach the network. */
bool lookup_refused_by_gate(const char *path, bool follow_last);
/** Native file entry points and SQLite (bpy_angelo_guard_confine_wrap_native.cc). */
void install_native_entries();
/** The pipeline modules' path gates (bpy_angelo_guard_confine_wrap_pipeline.cc). */
void install_pipeline_entries();
/** Cycles' file functions, judged as Cycles uses their paths (bpy_angelo_guard_confine_wrap_cycles.cc). */
void install_cycles_entries();
/** Put `wrapper` where `module_name.name` is `original`, and every other reference to it. */
void put_in(const char *module_name, const char *name, PyObject *wrapper, PyObject *original);
/** `module_name.name` is `original` again where it is `wrapper` (the reverse of `put_in`'s own attribute). */
void put_back(const char *module_name, const char *name, PyObject *wrapper, PyObject *original);
/** `put_in` for a wrapper only Strict script protection needs (Head 20 read R-4): recorded, so turning the switch off
 * puts every original back (`remove_strict_installs`). */
void put_in_strict(const char *module_name, const char *name, PyObject *wrapper, PyObject *original);
/** A type's method replaced for Strict script protection only, recorded the same way. */
void set_method_strict(PyTypeObject *type, const char *name, PyObject *method, PyObject *original);
/** Every recorded Strict-only install undone: attributes, the references `put_in` replaced, type methods. */
void remove_strict_installs();
/** Whether `object` is a wrapper Strict script protection installed and has not removed (another may stand over it). */
bool installed_by_strict(PyObject *object);
/** The descriptor-ownership layer's descriptor, handle and `_overlapped` wrappers (wrap_io.cc): with the switch. */
void install_strict_io();
/** Judge a path argument (str, bytes or PathLike) for a confined thread: -1 with ScriptConfined set when refused. */
int judge_entry_path(PyObject *value, bool write);
/** Point every loaded module's reference to `original` (and `__wrapped__`) at `wrapper`. */
void replace_references(PyObject *original, PyObject *wrapper);
/** Between these, replacements are collected and the loaded modules walked once for all of them at the end. */
void replace_references_begin();
void replace_references_end();
/** The modules whose functions were replaced (bpy_angelo_guard_confine_wrap_owners.cc): `original`'s module is noted
 * by every replacement; a confined `_imp.create_builtin`/`create_dynamic` of one is refused. */
void note_wrapped_owner(PyObject *original);
/** An install site's module (the one it imported to replace something in): noted, and listed apart from what the
 * replacements noted (`install_site_modules`), so a test can check the noting against the sites. */
void note_install_site(const char *module_name);
std::vector<std::string> install_site_modules();
bool names_a_wrapped_module(const char *name, bool dynamic);
std::vector<std::string> wrapped_module_names();
/** A spec of Angelo's own holding what `spec` answered once (its exact `name`, `origin`, ...), new reference or null;
 * `r_name` is that name. `steady_spec_prepare` takes the namespace type before any script runs. */
PyObject *steady_spec(PyObject *spec, std::string &r_name);
void steady_spec_prepare();

/** `_ctypes` closed to confined threads (bpy_angelo_guard_confine_ctypes.cc): `module` sealed when it is one (by its
 * function pointer type, under any name; once per module object), and every one loaded already. */
void seal_ctypes(PyObject *module);
void seal_loaded_ctypes();
/** Windows' memory addresses and thread pool waits a confined thread passes: only its own
 * (bpy_angelo_guard_confine_wrap_address.cc). */
void install_address_wrappers();
/** `_cycles` and `_bpy_hydra`'s session and engine functions, gated in place (bpy_angelo_guard_confine_render.cc). */
void install_render_internals();
/** Drop the views and waits handed to confined code (the first region's start, the last's end). */
void address_numbers_forget();
/** This thread's outermost region began: what it is handed is this region's (wrap_address.cc). */
void address_region_began();
/** This thread's outermost region ended: its views and waits are no one's (wrap_address.cc). */
void address_region_ended();
/** `ctypes_sealed()` -> int: how many `_ctypes` modules are sealed (for the suites). */
PyObject *guard_ctypes_sealed(PyObject *self, PyObject *args);
/** `render_internals_refused()` -> int: how many render engine internals were refused (for the suites). */
PyObject *guard_render_internals_refused(PyObject *self, PyObject *args);
/** `thread_cpu_ns()` -> int or None: the calling thread's CPU time in nanoseconds (thread_clock.cc). */
PyObject *guard_thread_cpu_ns(PyObject *self, PyObject *args);

}  // namespace blender::angelo_guard
