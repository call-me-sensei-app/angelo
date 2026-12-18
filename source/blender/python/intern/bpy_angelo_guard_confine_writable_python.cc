/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <Python.h>

#include <cstddef>
#include <string>

#ifdef _WIN32
#  include <cstdio>
#else
#  include <fcntl.h>
#  include <unistd.h>
#endif

#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_vouches.hh"
#include "bpy_angelo_guard_confine_writable_intern.hh"

namespace blender::angelo_guard {

using writable::angelo_calling;
using writable::key_of;
using writable::names_a_parent;
using writable::normalized;
using writable::text_argument;

bool writable::text_argument(PyObject *arg, std::string &out)
{
  PyObject *bytes = nullptr;
  if (!PyUnicode_FSConverter(arg, &bytes)) {
    PyErr_Clear();
    return false;
  }
  out = PyBytes_AS_STRING(bytes);
  Py_DECREF(bytes);
  return !out.empty() && out.find('\0') == std::string::npos;
}

/** `script_made(path)`: whether a confined script wrote, moved or linked the path (C's change record). */
static PyObject *guard_script_made(PyObject * /*self*/, PyObject *arg)
{
  std::string path;
  if (!text_argument(arg, path)) {
    Py_RETURN_TRUE; /* Unreadable: fail closed. */
  }
  return PyBool_FromLong(folders().agent_made(path));
}

/** `script_wrote(path)`: whether a confined script authored this file (by identity and path, never by bytes). */
static PyObject *guard_script_wrote(PyObject * /*self*/, PyObject *arg)
{
  std::string path;
  if (!text_argument(arg, path)) {
    Py_RETURN_TRUE; /* Unreadable: fail closed. */
  }
  return PyBool_FromLong(folders().script_wrote(path));
}

bool writable::angelo_calling()
{
  return !confined_now() && !frames_confined();
}

/** `adopt_dir(path)`: record an existing folder Angelo's own tools use (an engine project's working folder, a
 * document's downloads folder), made in an earlier session, as Angelo's, by identity: a real folder (no link at its
 * name), nothing on the way made by a script, never too wide, never one scripts may not write. */
static PyObject *guard_adopt_dir(PyObject * /*self*/, PyObject *arg)
{
  if (!angelo_calling()) {
    refuse(GUARD, "adopt_dir");
    return nullptr;
  }
  std::string path;
  if (!text_argument(arg, path) || names_a_parent(path)) {
    Py_RETURN_FALSE;
  }
  if (owned_exactly(path)) {
    Py_RETURN_TRUE; /* Already Angelo's (made, or adopted earlier in this process). */
  }
  const std::string plain = normalized(path), key = key_of(path, true);
  const vouches::Facts facts = vouches::facts_of(path);
  if (key.empty() || !facts.directory || facts.link || too_wide(key) || write_script_made_on_the_way(plain) ||
      write_script_made_on_the_way(key) || born_since_first_region(path) || folders().judge(path, true) != Refusal::None)
  {
    Py_RETURN_FALSE; /* Not a real folder; one a script made (or made a way to), or could have since a script ran;
                      * or one scripts may not write. */
  }
  return PyBool_FromLong(record_owned(path));
}

/** `document_folder(path)`: whether the path is, or lies in, the open document's folder (the file tools' own
 * folder, anchored by their descriptors; never a folder other writers may use). */
static PyObject *guard_document_folder(PyObject * /*self*/, PyObject *arg)
{
  std::string path;
  if (!text_argument(arg, path)) {
    Py_RETURN_FALSE;
  }
  const std::string key = key_of(path, true);
  return PyBool_FromLong(!key.empty() && !write_link_at(path) && write_in_document_folder(key));
}

/** `create_beside(named, name)`: a new file `name` (one name, made exclusively, never an existing one) in the folder of
 * `named`, a file Angelo may write (`may_write`), recorded as Angelo's: a temporary file or an output Angelo then
 * writes and renames onto `named`, in a folder that is not otherwise writable. Its path, or None. */
static PyObject *guard_create_beside(PyObject * /*self*/, PyObject *args)
{
  PyObject *named_arg, *name_arg;
  if (!PyArg_ParseTuple(args, "OO:create_beside", &named_arg, &name_arg)) {
    return nullptr;
  }
  if (!angelo_calling()) {
    refuse(GUARD, "create_beside");
    return nullptr;
  }
  std::string named, name;
  if (!text_argument(named_arg, named) || !text_argument(name_arg, name) ||
      name.find_first_of("/\\") != std::string::npos || name == "." || name == ".." || !may_write(named))
  {
    Py_RETURN_NONE;
  }
  const std::string key = key_of(named, false);
  const size_t cut = key.find_last_of(SEP);
  if (cut == std::string::npos) {
    Py_RETURN_NONE;
  }
  const std::string path = key.substr(0, cut == 0 ? 1 : cut) + (cut == 0 ? "" : std::string(1, SEP)) + name;
#ifdef _WIN32
  if (!lookup_may_touch(path)) {
    Py_RETURN_NONE; /* A remote name on a share nobody connected: never created (remote.hh). */
  }
  std::FILE *file = BLI_fopen(path.c_str(), "wbx"); /* Exclusive: never an existing file (nor a link put there). */
  if (file == nullptr) {
    Py_RETURN_NONE;
  }
  std::fclose(file);
#else
  const int fd = open(path.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
  if (fd < 0) {
    Py_RETURN_NONE;
  }
  close(fd);
#endif
  if (!record_owned(path)) {
    BLI_delete(path.c_str(), false, false);
    Py_RETURN_NONE;
  }
  return PyUnicode_DecodeFSDefault(path.c_str());
}

PyMethodDef writable_methods[] = {
    {"may_write", writable::guard_may_write, METH_O,
     "may_write(path) -> bool: whether Angelo's own code may write, replace or remove the path (private, made by "
     "Angelo, or named by the person), whatever Python state named it."},
    {"vouch_path", (PyCFunction)writable::guard_vouch_path, METH_VARARGS,
     "vouch_path(path, folder=False, persist=True) -> bool: the person, or a program they connected, gave Angelo "
     "this file to write, for this process (refused while a script runs); persist=False: for one call, and only "
     "then a folder."},
    {"vouch_program", writable::guard_vouch_program, METH_O,
     "vouch_program(path) -> bool: a program Angelo found or the person chose, its real file (never a link), to "
     "start only: never a path any writer may write (refused while a script runs). It runs only while it is that "
     "file unchanged; found again after a script ran, a changed one stays refused."},
    {"program_changed", writable::guard_program_changed, METH_O,
     "program_changed(path) -> bool: whether the program path resolves to was recorded to run and has changed on "
     "disk since (it stays refused in this process: restart Angelo to start it)."},
    {"may_run", writable::guard_may_run, METH_O,
     "may_run(path) -> bool: whether Angelo's own code may start the program (installed, named, or on PATH; never "
     "one a script made), whatever Python state named it."},
    {"script_made", guard_script_made, METH_O,
     "script_made(path) -> bool: whether a confined script wrote, moved or linked the path."},
    {"script_wrote", guard_script_wrote, METH_O,
     "script_wrote(path) -> bool: whether a confined script authored the file (by identity and path, never bytes)."},
    {"unvouch_path", (PyCFunction)writable::guard_unvouch_path, METH_VARARGS,
     "unvouch_path(path, transient_only=False): forget a named path (narrowing); transient_only: one call's only."},
    {"script_set", guard_script_set, METH_VARARGS,
     "script_set(owner, type, identifier) -> bool: whether a confined script set that RNA property in the given "
     "Blender ID or made the ID. The type is the RNA type's identifier."},
    {"script_originated", guard_script_originated, METH_O,
     "script_originated(owner) -> bool: whether the given Blender ID originated in a confined script."},
    {"derived_ineligible", guard_derived_ineligible, METH_O,
     "derived_ineligible(owner) -> bool: whether the given Blender ID originated in a confined script or "
     "was loaded from a .blend while agent origin was active (ineligible to derive S1 write roots)."},
    {"asset_library_script_set", guard_asset_library_script_set, METH_O,
     "asset_library_script_set(library) -> bool: whether the given UserAssetLibrary was added or "
     "modified while agent origin was active."},
    {"strip_script_set", guard_strip_script_set, METH_VARARGS,
     "strip_script_set(strip, prop=None) -> bool: whether a confined script (or script-opened file picker) "
     "created this specific Sequencer strip or set its given path property."},
    {"output_allowed_for", guard_output_allowed_for, METH_VARARGS,
     "output_allowed_for(path, owner, data, identifier) -> bool: whether a writer may write the path it read from "
     "the RNA data in the given Blender ID. Makes and records new files below accepted folders."},
    {"folder_allowed_for", guard_folder_allowed_for, METH_VARARGS,
     "folder_allowed_for(folder, owner, data, identifier) -> bool: whether a writer may write into the folder it "
     "read from the RNA data in the given Blender ID. Makes and records new folders below accepted folders."},
    {"make_dir_beside", guard_make_dir_beside, METH_VARARGS,
     "make_dir_beside(anchor, name, mode=0o700) -> str | None: the folder name (fixed parts) below an anchor C "
     "accepts, made by C following no link, or an existing real one no script made; recorded as Angelo's."},
    {"adopt_dir", guard_adopt_dir, METH_O,
     "adopt_dir(path) -> bool: record an existing real folder (no link on the way, not a script's) as Angelo's."},
    {"register_writable", writable::guard_register_writable, METH_O,
     "register_writable(path) -> bool: a fixed folder Angelo writes into, named before any script region."},
    {"vouch_project_folder", writable::guard_vouch_project_folder, METH_O,
     "vouch_project_folder(path) -> bool: record a human-configured project save folder (startup or active Pick)."},
    {"unvouch_project_folder", writable::guard_unvouch_project_folder, METH_O,
     "unvouch_project_folder(path): clear a recorded human project save folder."},
    {"document_folder", guard_document_folder, METH_O,
     "document_folder(path) -> bool: whether the path is in the open document's folder (the file tools')."},
    {"create_beside", guard_create_beside, METH_VARARGS,
     "create_beside(named, name) -> str | None: a new file beside a file Angelo may write, made exclusively and "
     "recorded as Angelo's (a temporary to rename onto it)."},
    {"writer_staging", writable::guard_writer_staging, METH_VARARGS,
     "writer_staging(path, descriptor, add, adopt=False, retire=False) -> bool: manage a staging denial or grant."},
    {"writable_store", writable::guard_writable_store, METH_O,
     "writable_store(path) -> bool: the private file earlier builds kept vouches in (removed; never written)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace blender::angelo_guard
