/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The texel writer's Python entry points never let a C++ exception unwind into CPython.
 */

#pragma once

#include <Python.h>

#include <exception>
#include <new>

namespace blender::angelo::texels {

/** Keep C++ exceptions, including std::bad_alloc from standard containers, out of CPython. */
inline PyObject *python_error_from_exception()
{
  try {
    throw;
  }
  catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
  catch (const std::exception &error) {
    PyErr_SetString(PyExc_RuntimeError, error.what());
  }
  catch (...) {
    PyErr_SetString(PyExc_RuntimeError, "the texel writer failed");
  }
  return nullptr;
}

template<PyObject *(*Function)(PyObject *, PyObject *)>
PyObject *guarded(PyObject *self, PyObject *args)
{
  try {
    return Function(self, args);
  }
  catch (...) {
    return python_error_from_exception();
  }
}

template<PyObject *(*Function)(PyObject *, PyObject *, PyObject *)>
PyObject *guarded_keywords(PyObject *self, PyObject *args, PyObject *kwds)
{
  try {
    return Function(self, args, kwds);
  }
  catch (...) {
    return python_error_from_exception();
  }
}

/** A guarded METH_VARARGS | METH_KEYWORDS entry point, as the method table stores it. */
template<PyObject *(*Function)(PyObject *, PyObject *, PyObject *)> PyCFunction with_keywords()
{
  return reinterpret_cast<PyCFunction>(reinterpret_cast<void *>(guarded_keywords<Function>));
}

/** Release an acquired Python buffer even when a later allocation throws. */
struct HeldPyBuffer {
  Py_buffer view = {};

  HeldPyBuffer() = default;
  HeldPyBuffer(const HeldPyBuffer &) = delete;
  HeldPyBuffer &operator=(const HeldPyBuffer &) = delete;
  ~HeldPyBuffer()
  {
    PyBuffer_Release(&view);
  }
};

}  // namespace blender::angelo::texels
