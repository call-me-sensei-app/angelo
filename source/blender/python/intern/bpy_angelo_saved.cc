/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The file a document save wrote, as the save itself identified it (`_bpy._angelo_saved`, read by
 * the add-on's `document_file_identity.py`).
 *
 * - `saved_file()`: while a save's `save_post` handlers run, `(path, st_dev, st_ino, st_size,
 *   st_mtime_ns, st_birthtime_ns)` of the file it wrote, held open across its rename and
 *   identified through that handle (#BlendFileWriteParams::written), in the values CPython's
 *   `os.stat` reports (#BLI_file_identity_held); None otherwise. A handler's own stat of the path
 *   comes after the rename and could find a file another program put there since.
 * - `read_file()`: the same fields of the file the last document load (or other main read)
 *   read, identified on the descriptor it read through as it opened it (#BLO_angelo_last_read);
 *   None when there is none. A stat of the path before or after the load could be of another
 *   file than the one read.
 * - `write_only(path, ids)`: only the given datablocks of the open file written to `path`,
 *   uncompressed, each from its own data exactly as a save writes it (the save's writer over the
 *   same datablocks, never copies: #BlendFileWriteParams::only_ids), with nothing else of a save
 *   done (no handler, thumbnail, autopack or path remap); the Edit or Sculpt Mode data of an
 *   object written (or whose data is) flushed first, as a save does, and never another's. The
 *   parallel merge's privacy check (`worker_merge_verify.saved_copy`) reads what a save would
 *   write of the datablocks a merge keeps at their own cost, never the whole document's. Refused
 *   to a confined script and off the main thread.
 *
 * Main thread only.
 */

#include <Python.h>

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <limits>
#include <string>
#include <vector>

#include "MEM_guardedalloc.h"

#include "BLI_fileops.hh"
#include "BLI_set.hh"
#include "BLI_threads.hh"

#include "BKE_global.hh"
#include "BKE_image.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_report.hh"

#include "BLO_readfile.hh"
#include "BLO_writefile.hh"

#include "DNA_ID.h"
#include "DNA_image_types.h"
#include "DNA_object_types.h"

#include "IMB_imbuf_types.hh"

#include "ED_util.hh"

#include "WM_api.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_saved.hh"
#include "bpy_rna.hh"

namespace blender {

static PyObject *identity_tuple(const std::string &path, const FileIdentity &identity)
{
  PyObject *device = identity.device_signed ?
                         PyLong_FromLongLong(static_cast<long long>(identity.device)) :
                         PyLong_FromUnsignedLongLong(identity.device);
  /* `st_ino` is `(index_high << 64) | index_low`, as CPython builds a 128-bit Windows file ID. */
  PyObject *low = PyLong_FromUnsignedLongLong(identity.index_low);
  PyObject *high = PyLong_FromUnsignedLongLong(identity.index_high);
  PyObject *shift = PyLong_FromLong(64);
  PyObject *shifted = (high && shift) ? PyNumber_Lshift(high, shift) : nullptr;
  PyObject *inode = (shifted && low) ? PyNumber_Or(shifted, low) : nullptr;
  Py_XDECREF(low);
  Py_XDECREF(high);
  Py_XDECREF(shift);
  Py_XDECREF(shifted);
  /* As `os.fsdecode`: bytes that aren't UTF-8 (POSIX) are kept, escaped. */
  PyObject *name = PyUnicode_DecodeFSDefault(path.c_str());
  if (device == nullptr || inode == nullptr || name == nullptr) {
    Py_XDECREF(device);
    Py_XDECREF(inode);
    Py_XDECREF(name);
    return nullptr;
  }
  return Py_BuildValue("(NNNLLL)",
                       name,
                       device,
                       inode,
                       static_cast<long long>(identity.size),
                       static_cast<long long>(identity.modified_ns),
                       static_cast<long long>(identity.created_ns));
}

static PyObject *saved_file(PyObject * /*self*/, PyObject * /*args*/)
{
  std::string path;
  FileIdentity identity;
  if (!WM_angelo_saved_file(&path, &identity)) {
    Py_RETURN_NONE;
  }
  return identity_tuple(path, identity);
}

static PyObject *read_file(PyObject * /*self*/, PyObject * /*args*/)
{
  std::string path;
  FileIdentity identity;
  if (!BLO_angelo_last_read(&path, &identity)) {
    Py_RETURN_NONE;
  }
  return identity_tuple(path, identity);
}

static bool parse_identity_tuple(PyObject *obj, FileIdentity *r_identity)
{
  if (obj == nullptr || obj == Py_None) {
    return false;
  }
  PyObject *seq = PySequence_Fast(obj, "original_file must be a 5-tuple or None");
  if (seq == nullptr) {
    return false;
  }
  if (PySequence_Fast_GET_SIZE(seq) != 5) {
    Py_DECREF(seq);
    PyErr_SetString(PyExc_ValueError, "original_file must have 5 integer fields");
    return false;
  }
  PyObject *dev_obj = PySequence_Fast_GET_ITEM(seq, 0);
  PyObject *ino_obj = PySequence_Fast_GET_ITEM(seq, 1);
  PyObject *size_obj = PySequence_Fast_GET_ITEM(seq, 2);
  PyObject *mtime_obj = PySequence_Fast_GET_ITEM(seq, 3);
  PyObject *ctime_obj = PySequence_Fast_GET_ITEM(seq, 4);
  if (!PyLong_Check(dev_obj) || !PyLong_Check(ino_obj) || !PyLong_Check(size_obj) ||
      !PyLong_Check(mtime_obj) || !PyLong_Check(ctime_obj))
  {
    Py_DECREF(seq);
    PyErr_SetString(PyExc_TypeError, "original_file fields must be integers");
    return false;
  }
  FileIdentity id{};
  int overflow = 0;
  long long dev_signed = PyLong_AsLongLongAndOverflow(dev_obj, &overflow);
  if (overflow == 0 && !PyErr_Occurred() && dev_signed < 0) {
    id.device = static_cast<uint64_t>(dev_signed);
    id.device_signed = true;
  }
  else {
    PyErr_Clear();
    unsigned long long dev_unsigned = PyLong_AsUnsignedLongLong(dev_obj);
    if (PyErr_Occurred()) {
      Py_DECREF(seq);
      return false;
    }
    id.device = static_cast<uint64_t>(dev_unsigned);
    id.device_signed = false;
  }
  /* Extract unsigned 128-bit file index (`(index_high << 64) | index_low`). */
  PyObject *zero = PyLong_FromLong(0);
  const int is_neg = zero ? PyObject_RichCompareBool(ino_obj, zero, Py_LT) : -1;
  Py_XDECREF(zero);
  if (is_neg != 0) {
    Py_DECREF(seq);
    if (is_neg > 0) {
      PyErr_SetString(PyExc_ValueError, "original_file inode must be non-negative");
    }
    return false;
  }
  PyObject *mask = PyLong_FromUnsignedLongLong(UINT64_MAX);
  PyObject *shift = PyLong_FromLong(64);
  PyObject *low_obj = (mask) ? PyNumber_And(ino_obj, mask) : nullptr;
  PyObject *high_obj = (shift) ? PyNumber_Rshift(ino_obj, shift) : nullptr;
  const unsigned long long low = low_obj ? PyLong_AsUnsignedLongLong(low_obj) : 0;
  const unsigned long long high = (high_obj && !PyErr_Occurred()) ?
                                      PyLong_AsUnsignedLongLong(high_obj) :
                                      0;
  Py_XDECREF(mask);
  Py_XDECREF(shift);
  Py_XDECREF(low_obj);
  Py_XDECREF(high_obj);
  if (PyErr_Occurred()) {
    Py_DECREF(seq);
    return false;
  }
  id.index_low = static_cast<uint64_t>(low);
  id.index_high = static_cast<uint64_t>(high);
  id.size = PyLong_AsLongLong(size_obj);
  id.modified_ns = PyLong_AsLongLong(mtime_obj);
  id.created_ns = PyLong_AsLongLong(ctime_obj);
  Py_DECREF(seq);
  if (PyErr_Occurred()) {
    return false;
  }
  *r_identity = id;
  return true;
}

static PyObject *set_document_id(PyObject * /*self*/, PyObject *args)
{
  PyObject *id_obj = nullptr;
  int stamped = 0;
  PyObject *orig_obj = Py_None;
  if (!PyArg_ParseTuple(args, "O|pO:set_document_id", &id_obj, &stamped, &orig_obj)) {
    return nullptr;
  }
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "set_document_id: main thread only");
    return nullptr;
  }
  if (BPY_angelo_guard_thread_confined()) {
    BPY_angelo_guard_raise("a confined script can't change the open document's identity",
                           "_bpy._angelo_saved.set_document_id");
    return nullptr;
  }
  if (id_obj == Py_None) {
    WM_angelo_document_id_set(nullptr);
    Py_RETURN_NONE;
  }
  if (!PyUnicode_Check(id_obj)) {
    PyErr_SetString(PyExc_TypeError, "set_document_id: expected a 32-hex string or None");
    return nullptr;
  }
  Py_ssize_t len = 0;
  const char *text = PyUnicode_AsUTF8AndSize(id_obj, &len);
  if (text == nullptr) {
    return nullptr;
  }
  if (len == 0) {
    WM_angelo_document_id_set(nullptr);
    Py_RETURN_NONE;
  }
  if (len != 32) {
    PyErr_SetString(PyExc_ValueError, "set_document_id: expected 32 lowercase hex characters");
    return nullptr;
  }
  for (Py_ssize_t i = 0; i < 32; i++) {
    const char ch = text[i];
    if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) {
      PyErr_SetString(PyExc_ValueError, "set_document_id: expected 32 lowercase hex characters");
      return nullptr;
    }
  }
  FileIdentity orig_identity{};
  bool has_orig = false;
  if (orig_obj != nullptr && orig_obj != Py_None) {
    if (!parse_identity_tuple(orig_obj, &orig_identity)) {
      return nullptr;
    }
    has_orig = true;
  }
  WM_angelo_document_id_set(text, stamped != 0, has_orig ? &orig_identity : nullptr);
  Py_RETURN_NONE;
}

static PyObject *recovered_document(PyObject * /*self*/, PyObject * /*args*/)
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "recovered_document: main thread only");
    return nullptr;
  }
  if (BPY_angelo_guard_thread_confined()) {
    BPY_angelo_guard_raise("a confined script can't read the recovered document's identity",
                           "_bpy._angelo_saved.recovered_document");
    return nullptr;
  }
  std::string doc_id;
  std::string original_path;
  bool stamped = false;
  FileIdentity orig_identity{};
  bool orig_identity_valid = false;
  if (!WM_angelo_recovered_document(
          &doc_id, &original_path, &stamped, &orig_identity, &orig_identity_valid))
  {
    Py_RETURN_NONE;
  }
  PyObject *py_id = PyUnicode_FromStringAndSize(doc_id.data(), Py_ssize_t(doc_id.size()));
  PyObject *py_path = PyUnicode_DecodeFSDefault(original_path.c_str());
  PyObject *py_stamped = PyBool_FromLong(stamped ? 1 : 0);
  PyObject *py_orig = nullptr;
  if (orig_identity_valid) {
    py_orig = identity_tuple(original_path, orig_identity);
  }
  else {
    Py_INCREF(Py_None);
    py_orig = Py_None;
  }
  if (py_id == nullptr || py_path == nullptr || py_stamped == nullptr || py_orig == nullptr) {
    Py_XDECREF(py_id);
    Py_XDECREF(py_path);
    Py_XDECREF(py_stamped);
    Py_XDECREF(py_orig);
    return nullptr;
  }
  return Py_BuildValue("(NNNN)", py_id, py_path, py_stamped, py_orig);
}

static PyObject *write_only(PyObject * /*self*/, PyObject *args)
{
  PyObject *path_object = nullptr, *ids_object = nullptr;
  if (!PyArg_ParseTuple(args, "O&O:write_only", PyUnicode_FSConverter, &path_object, &ids_object)) {
    return nullptr;
  }
  const std::string path(PyBytes_AS_STRING(path_object));
  Py_DECREF(path_object);
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "write_only: the open document is written on the main thread only");
    return nullptr;
  }
  if (BPY_angelo_guard_thread_confined()) {
    BPY_angelo_guard_raise("a confined script can't write the document's datablocks to a file",
                           "_bpy._angelo_saved.write_only");
    return nullptr;
  }
  Main *bmain = G_MAIN;
  Set<const ID *> in_main;
  ID *id;
  FOREACH_MAIN_ID_BEGIN (bmain, id) {
    in_main.add(id);
  }
  FOREACH_MAIN_ID_END;
  PyObject *items = PySequence_Fast(ids_object, "write_only: ids must be a sequence of datablocks");
  if (items == nullptr) {
    return nullptr;
  }
  Set<const ID *> only;
  const Py_ssize_t count = PySequence_Fast_GET_SIZE(items);
  for (Py_ssize_t index = 0; index < count; index++) {
    ID *item = nullptr;
    /* Only a datablock of the open file: never a pointer it no longer holds. */
    if (!pyrna_id_FromPyObject(PySequence_Fast_GET_ITEM(items, index), &item) || item == nullptr ||
        !in_main.contains(item))
    {
      Py_DECREF(items);
      PyErr_SetString(PyExc_TypeError, "write_only: every id must be a datablock of the open file");
      return nullptr;
    }
    only.add(item);
  }
  Py_DECREF(items);
  /* As a save does first, for what is written only: an object asked for, or whose data is, has its Edit or Sculpt
   * Mode data flushed to it. Never the person's own objects: flushing those costs their whole edit (a large mesh's
   * BMesh written back, a multires or dyntopo sculpt) on every merge, and changes their data. */
  for (Object &object : bmain->objects) {
    if (only.contains(&object.id) || (object.data && only.contains(static_cast<const ID *>(object.data)))) {
      ED_editors_flush_edits_for_object(bmain, &object);
    }
  }
  BlendFileWriteParams params{};
  params.remap_mode = BLO_WRITE_PATH_REMAP_NONE;
  params.use_save_as_copy = true;
  params.only_ids = &only;
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  const bool written = BLO_write_file(
      bmain, path.c_str(), G.fileflags & ~G_FILE_COMPRESS, &params, &reports);
  std::string message;
  if (!written) {
    if (char *text = BKE_reports_string(&reports, RPT_ERROR)) {
      message = text;
      MEM_delete(text);
    }
  }
  BKE_reports_free(&reports);
  if (!written) {
    PyErr_Format(PyExc_OSError, "write_only: %s", message.empty() ? "the write failed" : message.c_str());
    return nullptr;
  }
  Py_RETURN_TRUE;
}

static PyObject *pre_save_post_cb = nullptr;

static void pre_save_post_trampoline(const char *filepath,
                                     const int save_answer,
                                     const bool is_copy)
{
  if (!Py_IsInitialized() || pre_save_post_cb == nullptr) {
    return;
  }
  PyGILState_STATE gilstate = PyGILState_Ensure();
  PyObject *callback = Py_XNewRef(pre_save_post_cb);
  if (callback != nullptr) {
    PyObject *path = PyUnicode_DecodeFSDefault(filepath ? filepath : "");
    if (path != nullptr) {
      PyObject *ret = PyObject_CallFunction(
          callback, "OiO", path, save_answer, is_copy ? Py_True : Py_False);
      Py_DECREF(path);
      if (ret == nullptr) {
        PyErr_PrintEx(0);
      }
      else {
        Py_DECREF(ret);
      }
    }
    else {
      PyErr_PrintEx(0);
    }
    Py_DECREF(callback);
  }
  PyGILState_Release(gilstate);
}

static PyObject *set_pre_save_post(PyObject * /*self*/, PyObject *args)
{
  PyObject *callback = nullptr;
  if (!PyArg_ParseTuple(args, "O:set_pre_save_post", &callback)) {
    return nullptr;
  }
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "set_pre_save_post: main thread only");
    return nullptr;
  }
  if (BPY_angelo_guard_thread_confined()) {
    BPY_angelo_guard_raise("a confined script can't register a save hook",
                           "_bpy._angelo_saved.set_pre_save_post");
    return nullptr;
  }
  if (callback == Py_None) {
    WM_angelo_post_write_set(nullptr);
    Py_CLEAR(pre_save_post_cb);
    Py_RETURN_NONE;
  }
  if (!PyCallable_Check(callback)) {
    PyErr_SetString(PyExc_TypeError, "set_pre_save_post: expected a callable or None");
    return nullptr;
  }
  PyObject *old = pre_save_post_cb;
  pre_save_post_cb = Py_NewRef(callback);
  WM_angelo_post_write_set(pre_save_post_trampoline);
  Py_XDECREF(old);
  Py_RETURN_NONE;
}

static PyObject *write_version_copy(PyObject * /*self*/, PyObject *args)
{
  PyObject *path_object = nullptr;
  if (!PyArg_ParseTuple(args, "O&:write_version_copy", PyUnicode_FSConverter, &path_object)) {
    return nullptr;
  }
  const std::string path(PyBytes_AS_STRING(path_object));
  Py_DECREF(path_object);
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "write_version_copy: the open document is written on the main thread only");
    return nullptr;
  }
  if (BPY_angelo_guard_thread_confined()) {
    BPY_angelo_guard_raise("a confined script can't write a version copy of the document",
                           "_bpy._angelo_saved.write_version_copy");
    return nullptr;
  }
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  const bool written = WM_angelo_write_version_copy(path.c_str(), &reports);
  std::string message;
  if (!written) {
    if (char *text = BKE_reports_string(&reports, RPT_ERROR)) {
      message = text;
      MEM_delete(text);
    }
  }
  BKE_reports_free(&reports);
  if (!written) {
    PyErr_Format(
        PyExc_OSError, "write_version_copy: %s", message.empty() ? "the write failed" : message.c_str());
    return nullptr;
  }
  Py_RETURN_TRUE;
}

static PyObject *save_answer_in_flight(PyObject * /*self*/, PyObject *args)
{
  int question = 0;
  if (!PyArg_ParseTuple(args, "i:save_answer_in_flight", &question)) {
    return nullptr;
  }
  return PyBool_FromLong(WM_angelo_save_answer_in_flight(question));
}

static PyObject *save_question_open(PyObject * /*self*/, PyObject *args)
{
  int question = 0;
  if (!PyArg_ParseTuple(args, "i:save_question_open", &question)) {
    return nullptr;
  }
  return PyBool_FromLong(WM_angelo_save_question_open(question));
}

static PyObject *write_depth(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyLong_FromLong(WM_angelo_write_depth());
}

/** Single-pass ASCII-case-insensitive multi-anchor scan for `worker_merge_scan.Scanner`.
 * Replaces Python's `chunk.lower()` allocation + N full-chunk `bytes.find()` passes with one
 * linear pass using an L1-resident 8 KiB 2-byte bigram bitset, GIL released. */
static PyObject *scan_anchors(PyObject * /*self*/, PyObject *args)
{
  Py_buffer view{};
  PyObject *anchors_obj = nullptr;
  Py_ssize_t own = 0;
  Py_ssize_t reach = 0;
  Py_ssize_t piece = 0;
  if (!PyArg_ParseTuple(
          args, "y*Onnn:scan_anchors", &view, &anchors_obj, &own, &reach, &piece))
  {
    return nullptr;
  }
  if (BPY_angelo_guard_thread_confined()) {
    PyBuffer_Release(&view);
    BPY_angelo_guard_raise("a confined script can't invoke the merge anchor scanner",
                           "_bpy._angelo_saved.scan_anchors");
    return nullptr;
  }
  if (own <= 0 || reach < 0 || piece < 2 || view.len <= 0) {
    PyBuffer_Release(&view);
    return PyList_New(0);
  }
  if (own > view.len) {
    own = view.len;
  }

  PyObject *seq = PySequence_Fast(anchors_obj, "scan_anchors: anchors must be a sequence of bytes");
  if (seq == nullptr) {
    PyBuffer_Release(&view);
    return nullptr;
  }
  const Py_ssize_t n_anchors = PySequence_Fast_GET_SIZE(seq);
  if (n_anchors == 0) {
    Py_DECREF(seq);
    PyBuffer_Release(&view);
    return PyList_New(0);
  }

  struct AnchorSpec {
    std::vector<uint8_t> bytes;
    size_t stop = 0;
    size_t dense = 1;
    uint8_t b0 = 0;
    uint8_t b1 = 0;
  };
  std::vector<AnchorSpec> anchors;
  anchors.reserve(size_t(n_anchors));

  for (Py_ssize_t i = 0; i < n_anchors; i++) {
    PyObject *item = PySequence_Fast_GET_ITEM(seq, i);
    if (!PyBytes_Check(item)) {
      Py_DECREF(seq);
      PyBuffer_Release(&view);
      PyErr_SetString(PyExc_TypeError, "scan_anchors: every anchor must be bytes");
      return nullptr;
    }
    const Py_ssize_t alen = PyBytes_GET_SIZE(item);
    if (alen < 2) {
      Py_DECREF(seq);
      PyBuffer_Release(&view);
      Py_RETURN_NONE;
    }
    const auto *raw = reinterpret_cast<const uint8_t *>(PyBytes_AS_STRING(item));
    AnchorSpec spec;
    spec.bytes.resize(size_t(alen));
    for (Py_ssize_t j = 0; j < alen; j++) {
      uint8_t c = raw[j];
      if (c >= 'A' && c <= 'Z') {
        c = uint8_t(c + ('a' - 'A'));
      }
      spec.bytes[size_t(j)] = c;
    }
    spec.b0 = spec.bytes[0];
    spec.b1 = spec.bytes[1];
    const size_t raw_stop = size_t(own) + size_t(alen) - 1;
    spec.stop = std::min(size_t(view.len), raw_stop);
    const size_t denom = 2 * size_t(reach) + size_t(alen);
    spec.dense = (denom > 0 ? size_t(own) / denom : size_t(own)) + 1;
    anchors.push_back(std::move(spec));
  }
  Py_DECREF(seq);

  struct Hit {
    size_t start;
    size_t end;
    int anchor_idx;
  };
  std::vector<Hit> all_hits;
  const auto *buf = static_cast<const uint8_t *>(view.buf);
  const size_t buf_len = size_t(view.len);
  const size_t own_u = size_t(own);
  const size_t half_piece = size_t(piece / 2);

  Py_BEGIN_ALLOW_THREADS

  uint8_t to_lower[256];
  for (int i = 0; i < 256; i++) {
    to_lower[i] = (i >= 'A' && i <= 'Z') ? uint8_t(i + ('a' - 'A')) : uint8_t(i);
  }

  /* 8 KiB L1-resident bitset over lowered 2-byte bigrams + per-first-byte intrusive linked list. */
  uint64_t bigram_mask[1024] = {};
  int head[256];
  std::fill(std::begin(head), std::end(head), -1);
  std::vector<int> next_anchor(anchors.size(), -1);
  for (int idx = int(anchors.size()) - 1; idx >= 0; idx--) {
    const uint16_t pair = (uint16_t(anchors[idx].b0) << 8) | uint16_t(anchors[idx].b1);
    bigram_mask[pair >> 6] |= (uint64_t(1) << (pair & 63));
    next_anchor[idx] = head[anchors[idx].b0];
    head[anchors[idx].b0] = idx;
  }

  std::vector<std::vector<size_t>> per_anchor(anchors.size());
  std::vector<uint8_t> saturated(anchors.size(), 0);

  if (buf_len >= 2) {
    const size_t scan_limit = std::min(own_u, buf_len - 1);
    uint8_t b0 = to_lower[buf[0]];
    for (size_t pos = 0; pos < scan_limit; pos++) {
      const uint8_t b1 = to_lower[buf[pos + 1]];
      const uint16_t pair = (uint16_t(b0) << 8) | uint16_t(b1);
      if ((bigram_mask[pair >> 6] & (uint64_t(1) << (pair & 63))) != 0) {
        for (int idx = head[b0]; idx >= 0; idx = next_anchor[idx]) {
          if (saturated[idx]) {
            continue;
          }
          const AnchorSpec &spec = anchors[idx];
          if (spec.b1 != b1) {
            continue;
          }
          const size_t alen = spec.bytes.size();
          if (pos + alen > spec.stop) {
            continue;
          }
          bool match = true;
          for (size_t j = 2; j < alen; j++) {
            if (to_lower[buf[pos + j]] != spec.bytes[j]) {
              match = false;
              break;
            }
          }
          if (match) {
            per_anchor[idx].push_back(pos);
            if (per_anchor[idx].size() >= spec.dense) {
              saturated[idx] = 1;
            }
          }
        }
      }
      b0 = b1;
    }
  }

  for (int idx = 0; idx < int(anchors.size()); idx++) {
    if (saturated[idx]) {
      for (size_t at = 0; at < own_u; at += half_piece) {
        all_hits.push_back({at, std::min(own_u, at + half_piece), idx});
      }
    }
    else {
      const size_t alen = anchors[idx].bytes.size();
      for (const size_t at : per_anchor[idx]) {
        all_hits.push_back({at, at + alen, idx});
      }
    }
  }

  Py_END_ALLOW_THREADS
  PyBuffer_Release(&view);

  PyObject *out = PyList_New(Py_ssize_t(all_hits.size()));
  if (out == nullptr) {
    return nullptr;
  }
  for (size_t i = 0; i < all_hits.size(); i++) {
    PyObject *tup = Py_BuildValue("(nni)",
                                  Py_ssize_t(all_hits[i].start),
                                  Py_ssize_t(all_hits[i].end),
                                  all_hits[i].anchor_idx);
    if (tup == nullptr) {
      Py_DECREF(out);
      return nullptr;
    }
    PyList_SET_ITEM(out, Py_ssize_t(i), tup);
  }
  return out;
}

/** Extract top-to-bottom 8-bit RGBA PNG scanlines (each row prefixed by filter byte 0x00) directly
 * from an Image's `ImBuf::byte_data()` without Python float32 conversion or numpy copies.
 * Returns `(width, height, scanlines_bytes)` or `None` if the image is not an 8-bit 4-channel byte
 * buffer (caller falls back to existing Python/Blender encoding). */
static PyObject *image_png_scanlines(PyObject * /*self*/, PyObject *args)
{
  PyObject *image_obj = nullptr;
  if (!PyArg_ParseTuple(args, "O:image_png_scanlines", &image_obj)) {
    return nullptr;
  }
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "image_png_scanlines: main thread only");
    return nullptr;
  }
  if (BPY_angelo_guard_thread_confined()) {
    BPY_angelo_guard_raise("a confined script can't read raw image scanlines",
                           "_bpy._angelo_saved.image_png_scanlines");
    return nullptr;
  }
  ID *id = nullptr;
  if (!pyrna_id_FromPyObject(image_obj, &id) || id == nullptr || GS(id->name) != ID_IM) {
    Py_RETURN_NONE;
  }
  Image *ima = id_cast<Image *>(id);
  void *lock = nullptr;
  ImBuf *ibuf = BKE_image_acquire_ibuf(ima, nullptr, &lock);
  if (ibuf == nullptr || ibuf->float_data() != nullptr || ibuf->byte_data() == nullptr ||
      ibuf->channels != 4 || ibuf->x <= 0 || ibuf->y <= 0)
  {
    BKE_image_release_ibuf(ima, ibuf, lock);
    Py_RETURN_NONE;
  }
  const int width = ibuf->x;
  const int height = ibuf->y;
  const uint64_t row_bytes = uint64_t(width) * 4;
  const uint64_t stride = row_bytes + 1;
  const uint64_t total_bytes = uint64_t(height) * stride;
  if (total_bytes == 0 || total_bytes > uint64_t(std::numeric_limits<Py_ssize_t>::max()) ||
      uint64_t(width) * uint64_t(height) > (uint64_t(1) << 27))
  {
    BKE_image_release_ibuf(ima, ibuf, lock);
    Py_RETURN_NONE;
  }

  PyObject *bytes_obj = PyBytes_FromStringAndSize(nullptr, Py_ssize_t(total_bytes));
  if (bytes_obj == nullptr) {
    BKE_image_release_ibuf(ima, ibuf, lock);
    return nullptr;
  }
  auto *dst = reinterpret_cast<uint8_t *>(PyBytes_AS_STRING(bytes_obj));
  const uint8_t *src = ibuf->byte_data();
  for (int y = 0; y < height; y++) {
    uint8_t *row_out = dst + uint64_t(y) * stride;
    row_out[0] = 0; /* PNG filter type 0 (None). */
    memcpy(row_out + 1, src + uint64_t(height - 1 - y) * row_bytes, size_t(row_bytes));
  }
  BKE_image_release_ibuf(ima, ibuf, lock);
  return Py_BuildValue("(iiN)", width, height, bytes_obj);
}

static void saved_module_free(void * /*module*/)
{
  WM_angelo_post_write_set(nullptr);
  Py_CLEAR(pre_save_post_cb);
}

static PyMethodDef methods[] = {
    {"saved_file",
     saved_file,
     METH_NOARGS,
     "saved_file(): (path, st_dev, st_ino, st_size, st_mtime_ns, st_birthtime_ns) of the file the "
     "document save whose save_post handlers run now wrote, through a handle held across its "
     "rename; None outside "
     "them."},
    {"read_file",
     read_file,
     METH_NOARGS,
     "read_file(): (path, st_dev, st_ino, st_size, st_mtime_ns, st_birthtime_ns) of the file the "
     "last document load read, identified on the descriptor it read through; None when there is "
     "none."},
    {"set_document_id",
     set_document_id,
     METH_VARARGS,
     "set_document_id(id, stamped=False, original_file=None): record the open document's 32-hex "
     "identity, stamped flag, and optional 5-tuple OS file identity (or None to clear) for "
     "Auto Save and quit.blend private receipts; refused to confined scripts."},
    {"recovered_document",
     recovered_document,
     METH_NOARGS,
     "recovered_document(): while a recovered file's load_post handlers run, return "
     "(doc_id, original_path, stamped, original_file_or_None) from its verified private receipt; "
     "None otherwise; main-thread only and refused to confined scripts."},
    {"write_only",
     write_only,
     METH_VARARGS,
     "write_only(path, ids): only these datablocks of the open file written to path, uncompressed, "
     "each as a save writes it, and nothing else of a save done; refused to a confined script."},
    {"set_pre_save_post",
     set_pre_save_post,
     METH_VARARGS,
     "set_pre_save_post(callback): register or clear the internal hook run immediately after "
     "BLO_write_file succeeds and before save_post handlers run; refused to a confined script."},
    {"write_version_copy",
     write_version_copy,
     METH_VARARGS,
     "write_version_copy(path): write a Save Version copy of the open document with relative path "
     "remapping and matching compression and thumbnail, without save handlers; refused to a "
     "confined script."},
    {"save_answer_in_flight",
     save_answer_in_flight,
     METH_VARARGS,
     "save_answer_in_flight(question): whether an outer wm_file_write for question is currently "
     "in flight on the call stack."},
    {"save_question_open",
     save_question_open,
     METH_VARARGS,
     "save_question_open(question): whether Save's confirmation question is still open in a live "
     "popup or dialog."},
    {"write_depth",
     write_depth,
     METH_NOARGS,
     "write_depth(): current nesting depth of active wm_file_write calls on the main thread."},
    {"scan_anchors",
     scan_anchors,
     METH_VARARGS,
     "scan_anchors(data, anchors, own, reach, piece): single-pass ASCII-case-insensitive multi-anchor "
     "scan for worker_merge_scan; refused to a confined script."},
    {"image_png_scanlines",
     image_png_scanlines,
     METH_VARARGS,
     "image_png_scanlines(image): extract top-to-bottom 8-bit RGBA PNG filter-0 scanlines directly "
     "from ImBuf byte_data without float32 conversion; returns (w, h, bytes) or None."},
    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef module = {
    PyModuleDef_HEAD_INIT,
    "_bpy._angelo_saved",
    nullptr,
    0,
    methods,
    nullptr,
    nullptr,
    nullptr,
    saved_module_free,
};

PyObject *BPY_angelo_saved_module()
{
  return PyModule_Create(&module);
}

}  // namespace blender
