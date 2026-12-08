/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Native definitions gated in place (bpy_angelo_guard_confine_defs.hh). A definition carries no closure, so each gated
 * one takes an entry of a fixed pool, whose trampoline (one per calling convention) finds its original and policy by
 * its index. Definitions are changed under the interpreter lock, before any script holds them; a call reads the
 * definition's function when it is made, so objects made earlier go through the gate too.
 */

#include <array>
#include <set>
#include <utility>

#include "bpy_angelo_guard_confine_defs.hh"

namespace blender::angelo_guard {

namespace {

constexpr int METHOD_POOL = 192; /* ctypes, the Windows address entries, the render internals. */
constexpr int GETSET_POOL = 32;

struct MethodEntry {
  PyCFunction original;
  int flags;
  const DefPolicy *policy;
  const PyMethodDef *def;
};
MethodEntry method_entries[METHOD_POOL];
int method_count = 0;

struct GetsetEntry {
  getter get;
  setter set;
  int (*before)(PyObject *self);
};
GetsetEntry getset_entries[GETSET_POOL];
int getset_count = 0;

std::set<const void *> &gated_defs()
{
  static std::set<const void *> defs;
  return defs;
}

/** The first argument of a call in the tuple or plain conventions, or null. */
PyObject *first_of(const int flags, PyObject *arg)
{
  if (flags & METH_O) {
    return arg;
  }
  if ((flags & METH_VARARGS) && arg != nullptr && PyTuple_Check(arg) && PyTuple_GET_SIZE(arg) > 0) {
    return PyTuple_GET_ITEM(arg, 0);
  }
  return nullptr;
}

PyObject *finish(const MethodEntry &entry, PyObject *first, PyObject *result, const DefToken &token)
{
  if (entry.policy->after != nullptr) {
    entry.policy->after(entry.def, first, result, &token);
  }
  return result;
}

template<int I> PyObject *m_plain(PyObject *self, PyObject *arg)
{
  const MethodEntry &entry = method_entries[I];
  PyObject *first = first_of(entry.flags, arg);
  DefToken token;
  if (entry.policy->before(entry.def, first, &token) != 0) {
    return finish(entry, first, nullptr, token);
  }
  return finish(entry, first, entry.original(self, arg), token);
}

template<int I> PyObject *m_keywords(PyObject *self, PyObject *args, PyObject *kwargs)
{
  const MethodEntry &entry = method_entries[I];
  PyObject *first = first_of(entry.flags, args);
  DefToken token;
  if (entry.policy->before(entry.def, first, &token) != 0) {
    return finish(entry, first, nullptr, token);
  }
  return finish(
      entry, first, ((PyCFunctionWithKeywords)(void (*)(void))entry.original)(self, args, kwargs), token);
}

template<int I> PyObject *m_fast(PyObject *self, PyObject *const *args, Py_ssize_t count)
{
  const MethodEntry &entry = method_entries[I];
  PyObject *first = count > 0 ? args[0] : nullptr;
  DefToken token;
  if (entry.policy->before(entry.def, first, &token) != 0) {
    return finish(entry, first, nullptr, token);
  }
  return finish(entry, first, ((PyCFunctionFast)(void (*)(void))entry.original)(self, args, count), token);
}

template<int I>
PyObject *m_fast_keywords(PyObject *self, PyObject *const *args, Py_ssize_t count, PyObject *names)
{
  const MethodEntry &entry = method_entries[I];
  PyObject *first = count > 0 ? args[0] : nullptr;
  DefToken token;
  if (entry.policy->before(entry.def, first, &token) != 0) {
    return finish(entry, first, nullptr, token);
  }
  return finish(entry,
                first,
                ((PyCFunctionFastWithKeywords)(void (*)(void))entry.original)(self, args, count, names),
                token);
}

template<int I>
PyObject *m_method(PyObject *self, PyTypeObject *defining, PyObject *const *args, size_t count, PyObject *names)
{
  const MethodEntry &entry = method_entries[I];
  PyObject *first = PyVectorcall_NARGS(count) > 0 ? args[0] : nullptr;
  DefToken token;
  if (entry.policy->before(entry.def, first, &token) != 0) {
    return finish(entry, first, nullptr, token);
  }
  return finish(
      entry, first, ((PyCMethod)(void (*)(void))entry.original)(self, defining, args, count, names), token);
}

enum Signature { PLAIN, KEYWORDS, FAST, FAST_KEYWORDS, METHOD };

bool signature_of(const int flags, Signature *r_signature)
{
  const int call = flags & (METH_VARARGS | METH_KEYWORDS | METH_NOARGS | METH_O | METH_FASTCALL | METH_METHOD);
  if (call == (METH_METHOD | METH_FASTCALL | METH_KEYWORDS)) {
    *r_signature = METHOD;
  }
  else if (call == (METH_FASTCALL | METH_KEYWORDS)) {
    *r_signature = FAST_KEYWORDS;
  }
  else if (call == METH_FASTCALL) {
    *r_signature = FAST;
  }
  else if (call == (METH_VARARGS | METH_KEYWORDS)) {
    *r_signature = KEYWORDS;
  }
  else if (call == METH_NOARGS || call == METH_O || call == METH_VARARGS) {
    *r_signature = PLAIN;
  }
  else {
    return false;
  }
  return true;
}

/** Pool entry `I`'s trampoline for a signature (named functions: stock MSVC refuses a C-style cast written onto a
 * lambda, test_native_msvc_lambda_casts). */
template<int I> PyCFunction method_trampoline(const Signature signature)
{
  switch (signature) {
    case PLAIN:
      return m_plain<I>;
    case KEYWORDS:
      return (PyCFunction)(void (*)(void))m_keywords<I>;
    case FAST:
      return (PyCFunction)(void (*)(void))m_fast<I>;
    case FAST_KEYWORDS:
      return (PyCFunction)(void (*)(void))m_fast_keywords<I>;
    case METHOD:
      return (PyCFunction)(void (*)(void))m_method<I>;
  }
  return nullptr;
}

template<int... I>
PyCFunction method_lookup(const int index, const Signature signature, std::integer_sequence<int, I...>)
{
  static const std::array<PyCFunction (*)(Signature), sizeof...(I)> table = {{method_trampoline<I>...}};
  return table[size_t(index)](signature);
}

template<int I> PyObject *g_get(PyObject *self, void *closure)
{
  const GetsetEntry &entry = getset_entries[I];
  if (entry.before(self) != 0) {
    return nullptr;
  }
  return entry.get(self, closure);
}

template<int I> int g_set(PyObject *self, PyObject *value, void *closure)
{
  const GetsetEntry &entry = getset_entries[I];
  if (entry.before(self) != 0) {
    return -1;
  }
  return entry.set(self, value, closure);
}

template<int... I>
std::pair<getter, setter> getset_lookup(const int index, std::integer_sequence<int, I...>)
{
  static const std::array<getter, sizeof...(I)> gets = {{g_get<I>...}};
  static const std::array<setter, sizeof...(I)> sets = {{g_set<I>...}};
  return {gets[size_t(index)], sets[size_t(index)]};
}

}  // namespace

bool def_gated(const void *def)
{
  return gated_defs().count(def) != 0;
}

bool gate_method_def(PyMethodDef *def, const DefPolicy *policy)
{
  if (def == nullptr || def_gated(def)) {
    return def != nullptr;
  }
  Signature signature;
  if (method_count >= METHOD_POOL || !signature_of(def->ml_flags, &signature)) {
    return false;
  }
  const int index = method_count++;
  method_entries[index] = MethodEntry{def->ml_meth, def->ml_flags, policy, def};
  def->ml_meth = method_lookup(index, signature, std::make_integer_sequence<int, METHOD_POOL>{});
  gated_defs().insert(def);
  return true;
}

bool gate_getset_def(PyGetSetDef *def, int (*before)(PyObject *self))
{
  if (def == nullptr || def_gated(def)) {
    return def != nullptr;
  }
  if (getset_count >= GETSET_POOL) {
    return false;
  }
  const int index = getset_count++;
  getset_entries[index] = GetsetEntry{def->get, def->set, before};
  const auto [get, set] = getset_lookup(index, std::make_integer_sequence<int, GETSET_POOL>{});
  if (def->get != nullptr) {
    def->get = get;
  }
  if (def->set != nullptr) {
    def->set = set;
  }
  gated_defs().insert(def);
  return true;
}

}  // namespace blender::angelo_guard
