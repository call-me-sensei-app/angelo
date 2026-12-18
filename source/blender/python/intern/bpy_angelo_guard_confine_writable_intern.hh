/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <Python.h>

#include <atomic>
#include <string>

namespace blender {
struct bNode;
struct ID;
struct Scene;
}  // namespace blender

namespace blender::angelo_guard::writable {

/** Whether a script region has ever begun in this process. */
extern std::atomic<bool> any_region;

/** Native spelling without redundant components. */
std::string normalized(const std::string &path);
/** Resolve existing ancestors while keeping the file's last component as named. */
std::string key_of(const std::string &path, bool folder);
/** Whether `path` and `previous` resolve to the same writer destination (preserving prefix vs directory
 * output semantics for non-folder patterns and expanding path templates in the writer's context). */
bool same_typed_destination(const char *path,
                            const char *previous,
                            bool folder,
                            const char *blendfile,
                            const ID *owner,
                            const Scene *scene,
                            const bNode *node,
                            bool supports_templates);
bool names_a_stream(const std::string &path);
bool names_a_parent(const std::string &path);

bool text_argument(PyObject *arg, std::string &out);
bool angelo_calling();

PyObject *guard_may_write(PyObject *self, PyObject *arg);
PyObject *guard_writer_staging(PyObject *self, PyObject *args);
PyObject *guard_writable_store(PyObject *self, PyObject *arg);
PyObject *guard_may_run(PyObject *self, PyObject *arg);
PyObject *guard_program_changed(PyObject *self, PyObject *arg);
PyObject *guard_vouch_path(PyObject *self, PyObject *args);
PyObject *guard_vouch_program(PyObject *self, PyObject *arg);
PyObject *guard_unvouch_path(PyObject *self, PyObject *args);
PyObject *guard_register_writable(PyObject *self, PyObject *arg);
PyObject *guard_vouch_project_folder(PyObject *self, PyObject *arg);
PyObject *guard_unvouch_project_folder(PyObject *self, PyObject *arg);

}  // namespace blender::angelo_guard::writable
