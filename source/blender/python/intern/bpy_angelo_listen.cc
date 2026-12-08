/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The native side of `AllowAddOnServers` (bpy_angelo_listen.hh): what every interposed `listen()` asks, and
 * `_bpy._angelo_listen`, through which Python's guard (`angelo_agent.addon_servers`) drives it.
 *
 * Only the code holding the token `claim()` handed out once (the guard, built by the system startup module before any
 * add-on or user script runs) can refuse, lift or allow; anyone may read the refusals. Code written to get round the
 * policy can still reach the token as it can reach any of Angelo's state (doc: "Not a sandbox").
 */

#include <Python.h>

#include <atomic>
#include <cstring>
#include <mutex>

#include "bpy_angelo_listen.hh"

namespace blender::angelo_listen {

namespace {

std::atomic<bool> refusing{false};

/** Descriptors Angelo's own code is listening on right now, as `fd + 1` (0: free). Its listens are few and short. */
constexpr int SLOTS = 32;
std::atomic<intptr_t> allowed[SLOTS];

/** Recent refusals' images: a small ring, overwritten oldest first. */
constexpr size_t RING = 16;
std::mutex ring_lock;
char ring[RING][PATH_SIZE];
size_t ring_start = 0, ring_count = 0;

void record(const void *caller)
{
  char path[PATH_SIZE];
  image_of(caller, path, sizeof(path));
  std::lock_guard<std::mutex> lock(ring_lock);
  const size_t index = (ring_start + ring_count) % RING;
  std::memcpy(ring[index], path, sizeof(path));
  if (ring_count < RING) {
    ring_count++;
  }
  else {
    ring_start = (ring_start + 1) % RING;
  }
}

}  // namespace

bool may_listen(const intptr_t fd, const void *caller)
{
  if (!refusing.load(std::memory_order_relaxed)) {
    return true;
  }
  for (std::atomic<intptr_t> &slot : allowed) {
    if (slot.load(std::memory_order_acquire) == fd + 1) {
      return true;
    }
  }
  record(caller);
  return false;
}

void set_refused(const bool refused)
{
  refusing.store(refused, std::memory_order_seq_cst);
}

bool allow(const intptr_t fd)
{
  for (std::atomic<intptr_t> &slot : allowed) {
    intptr_t empty = 0;
    if (slot.compare_exchange_strong(empty, fd + 1, std::memory_order_acq_rel)) {
      return true;
    }
  }
  return false;
}

void done(const intptr_t fd)
{
  for (std::atomic<intptr_t> &slot : allowed) {
    intptr_t mine = fd + 1;
    if (slot.compare_exchange_strong(mine, 0, std::memory_order_acq_rel)) {
      return;
    }
  }
}

size_t take_refusals(char (*out)[PATH_SIZE], const size_t count)
{
  std::lock_guard<std::mutex> lock(ring_lock);
  size_t taken = 0;
  while (ring_count > 0 && taken < count) {
    std::memcpy(out[taken++], ring[ring_start], PATH_SIZE);
    ring_start = (ring_start + 1) % RING;
    ring_count--;
  }
  return taken;
}

}  // namespace blender::angelo_listen

namespace blender {

void BPY_angelo_listen_install()
{
  angelo_listen::install();
}

/* -------------------------------------------------------------------- */
/** \name `_bpy._angelo_listen`
 * \{ */

static PyObject *claimed_token = nullptr;

static bool is_holder(PyObject *token)
{
  if (claimed_token != nullptr && token == claimed_token) {
    return true;
  }
  PyErr_SetString(PyExc_PermissionError, "only the add-on server guard drives this");
  return false;
}

static PyObject *py_claim(PyObject * /*self*/, PyObject * /*args*/)
{
  if (claimed_token != nullptr) {
    PyErr_SetString(PyExc_PermissionError, "already claimed");
    return nullptr;
  }
  claimed_token = PyBaseObject_Type.tp_alloc(&PyBaseObject_Type, 0);
  if (claimed_token == nullptr) {
    return nullptr;
  }
  Py_INCREF(claimed_token); /* Kept here for the process. */
  return claimed_token;
}

static PyObject *py_set_refused(PyObject * /*self*/, PyObject *args)
{
  PyObject *token;
  int refused;
  if (!PyArg_ParseTuple(args, "Op:set_refused", &token, &refused) || !is_holder(token)) {
    return nullptr;
  }
  angelo_listen::set_refused(refused != 0);
  Py_RETURN_NONE;
}

static PyObject *py_allow(PyObject * /*self*/, PyObject *args)
{
  PyObject *token;
  long long fd;
  if (!PyArg_ParseTuple(args, "OL:allow", &token, &fd) || !is_holder(token)) {
    return nullptr;
  }
  return PyBool_FromLong(angelo_listen::allow(intptr_t(fd)));
}

static PyObject *py_done(PyObject * /*self*/, PyObject *args)
{
  PyObject *token;
  long long fd;
  if (!PyArg_ParseTuple(args, "OL:done", &token, &fd) || !is_holder(token)) {
    return nullptr;
  }
  angelo_listen::done(intptr_t(fd));
  Py_RETURN_NONE;
}

static PyObject *py_refusals(PyObject * /*self*/, PyObject * /*args*/)
{
  char paths[16][angelo_listen::PATH_SIZE]; /* 16 KiB: this call's own (another thread may take its own). */
  size_t taken;
  Py_BEGIN_ALLOW_THREADS;
  taken = angelo_listen::take_refusals(paths, 16);
  Py_END_ALLOW_THREADS;
  PyObject *list = PyList_New(Py_ssize_t(taken));
  for (size_t i = 0; list != nullptr && i < taken; i++) {
    paths[i][angelo_listen::PATH_SIZE - 1] = '\0';
    PyObject *text = PyUnicode_DecodeFSDefault(paths[i]);
    if (text == nullptr) {
      Py_DECREF(list);
      return nullptr;
    }
    PyList_SET_ITEM(list, Py_ssize_t(i), text);
  }
  return list;
}

static PyObject *py_installed(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyBool_FromLong(angelo_listen::installed());
}

static PyObject *py_rescan(PyObject * /*self*/, PyObject * /*args*/)
{
  angelo_listen::rescan();
  Py_RETURN_NONE;
}

static PyMethodDef methods[] = {
    {"claim", py_claim, METH_NOARGS,
     "claim(): the token the add-on server guard drives this with; once per process, PermissionError after."},
    {"set_refused", py_set_refused, METH_VARARGS,
     "set_refused(token, refused): refuse every listen() but those allowed (or stop refusing)."},
    {"allow", py_allow, METH_VARARGS,
     "allow(token, fd): fd may listen until done(token, fd); False when the table is full."},
    {"done", py_done, METH_VARARGS, "done(token, fd): fd's allowed listen ended."},
    {"refusals", py_refusals, METH_NOARGS,
     "refusals(): the files of the code whose listen() was refused since the last call, oldest first."},
    {"installed", py_installed, METH_NOARGS, "installed(): whether every listen() in the process is judged here."},
    {"rescan", py_rescan, METH_NOARGS, "rescan(): Windows: judge the listens of modules loaded since the last look."},
    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef module = {
    PyModuleDef_HEAD_INIT,
    "_bpy._angelo_listen",
    "AllowAddOnServers in native code (bpy_angelo_listen.hh).",
    0,
    methods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

PyObject *BPY_angelo_listen_module()
{
  return PyModule_Create(&module);
}

/** \} */

}  // namespace blender
