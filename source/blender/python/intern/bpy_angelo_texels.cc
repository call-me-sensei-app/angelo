/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The Pixel Pencil's Python binding and native image Undo stroke lifetime.
 */

#include <Python.h>

#include <cstring>
#include <memory>
#include <vector>

#include "BLI_endian_defines.hh"
#include "BLI_utildefines.hh"

#include "BKE_callbacks.hh"
#include "BKE_global.hh"
#include "BKE_image.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_paint_types.hh"
#include "BKE_undo_system.hh"

#include "DEG_depsgraph.hh"

#include "DNA_ID.h"
#include "DNA_scene_types.h"

#include "ED_paint.hh"
#include "ED_undo.hh"

#include "IMB_imbuf_types.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "../generic/py_capi_utils.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_texels.hh"
#include "bpy_angelo_texels_guard.hh"
#include "bpy_angelo_texels_image.hh"

namespace blender {

using angelo::texels::HeldBuffer;
using angelo::texels::HeldPyBuffer;
using angelo::texels::discard_pending_image_step;
using angelo::texels::image_argument;
using angelo::texels::paintable_source;
using OwnedPyObject = std::unique_ptr<PyObject, decltype(&Py_DecRef)>;

/** The stack owns the pending step. The binding remembers the canvas and its source revision. */
struct TexelStroke {
  Main *main = nullptr;
  const UndoStack *stack = nullptr;
  const UndoStep *step = nullptr;
  uint32_t image_uid = 0;
  uint64_t source_revision = 0;
};

static TexelStroke stroke;
static constexpr char stroke_name[] = "Pixel Pencil";
static uint64_t stroke_generation = 0;
/** Preserve the stale-stroke error after is_open() or end() notices the loss. */
static bool stroke_lost = false;

static void forget_stroke()
{
  stroke = {};
  stroke_lost = true;
}

static void observe_file_loads()
{
  /* Process lifetime, like the Blender callback list. Keep no Python references here. */
  static bCallbackFuncStore on_load{};
  if (on_load.func == nullptr) {
    on_load.func = [](Main *bmain, PointerRNA **, int, void *) {
      if (stroke.main != nullptr && stroke.main != bmain) {
        forget_stroke();
      }
    };
    BKE_callback_add(&on_load, BKE_CB_EVT_LOAD_POST);
  }
}

static UndoStack *current_undo_stack()
{
  return G_MAIN != nullptr && !G_MAIN->wm.is_empty() ? ED_undo_stack_get() : nullptr;
}

static Image *stroke_canvas()
{
  if (stroke.main == nullptr) {
    return nullptr;
  }
  if (G_MAIN != stroke.main) {
    forget_stroke();
    return nullptr;
  }
  UndoStack *stack = current_undo_stack();
  UndoStep *pending = stack != nullptr ? stack->step_init : nullptr;
  /* A different step can reuse the freed step's address. Check its type and label as well. */
  if (stack != stroke.stack || pending != stroke.step ||
      (pending != nullptr &&
       (pending->type != BKE_UNDOSYS_TYPE_IMAGE || !STREQ(pending->name, stroke_name))))
  {
    forget_stroke();
    return nullptr;
  }
  auto *image = reinterpret_cast<Image *>(
      BKE_libblock_find_session_uid(stroke.main, ID_IM, stroke.image_uid));
  if (image != nullptr && image->runtime->angelo_source_revision.load(std::memory_order_relaxed) ==
                              stroke.source_revision)
  {
    return image;
  }
  if (pending != nullptr && !discard_pending_image_step(*stack)) {
    return nullptr;
  }
  forget_stroke();
  return nullptr;
}

static bool undo_write_allowed(const UndoStack *stack)
{
  if (BKE_undosys_restore_protects_main(G_MAIN) ||
      (stack != nullptr && BKE_undosys_restore_protects_stack(stack)))
  {
    PyErr_SetString(PyExc_ValueError, BKE_undosys_restore_refusal_message());
    return false;
  }
  return true;
}

/** Call after Python argument conversions, which can run user code and change the document. */
static Image *stroke_image(PyObject *object, const uint64_t generation)
{
  Image *canvas = generation == stroke_generation ? stroke_canvas() : nullptr;
  if (canvas == nullptr) {
    const bool lost = stroke_lost || generation != stroke_generation;
    PyErr_SetString(lost ? PyExc_ValueError : PyExc_RuntimeError,
                    lost ? "the stroke is gone; begin a new stroke" : "no stroke is open");
    return nullptr;
  }
  const Image *argument = image_argument(object);  /* Compare addresses only. */
  if (argument != nullptr && argument != canvas) {
    PyErr_SetString(PyExc_RuntimeError, "a stroke is open on another image");
  }
  return argument == canvas ? canvas : nullptr;
}

static bool parse_texel_buffer(PyObject *object, std::vector<int> &r_xy)
{
  HeldPyBuffer buffer;
  Py_buffer &view = buffer.view;
  if (PyObject_GetBuffer(object, &view, PyBUF_C_CONTIGUOUS | PyBUF_FORMAT) != 0) {
    return false;
  }
  static_assert(sizeof(int) == 4);
  constexpr Py_ssize_t item_size = sizeof(int);
  const char *format = view.format;
  const char *native_endian_i = ENDIAN_ORDER == L_ENDIAN ? "<i" : ">i";
  const char *native_endian_l = ENDIAN_ORDER == L_ENDIAN ? "<l" : ">l";
  const bool valid_i = format != nullptr &&
                       (STREQ(format, "i") || STREQ(format, "@i") || STREQ(format, "=i") ||
                        STREQ(format, native_endian_i));
  /* On Windows (LLP64), sizeof(long) == 4 and NumPy int32 exposes PEP 3118 format "l". */
  const bool valid_l = format != nullptr &&
                       (STREQ(format, "=l") || STREQ(format, native_endian_l) ||
                        (sizeof(long) == item_size &&
                         (STREQ(format, "l") || STREQ(format, "@l"))));
  const bool valid_format = valid_i || valid_l;
  const bool valid = valid_format && view.itemsize == item_size && view.len >= 0 &&
                     view.len % (2 * item_size) == 0;
  if (valid && view.len != 0) {
    r_xy.resize(view.len / item_size);
    /* A contiguous buffer can start at an unaligned byte offset. */
    std::memcpy(r_xy.data(), view.buf, size_t(view.len));
  }
  if (!valid) {
    PyErr_SetString(PyExc_TypeError, "texels must be native int32 (x, y) pairs");
  }
  return valid;
}

static bool parse_texels(PyObject *object, std::vector<int> &r_xy)
{
  if (PyObject_CheckBuffer(object)) {
    return parse_texel_buffer(object, r_xy);
  }

  constexpr const char *error = "texels must be (x, y) pairs";
  const OwnedPyObject fast(PySequence_Fast(object, error), Py_DecRef);
  if (!fast) {
    return false;
  }
  const Py_ssize_t count = PySequence_Fast_GET_SIZE(fast.get());
  r_xy.reserve(size_t(count) * 2);
  for (Py_ssize_t i = 0; i < count; i++) {
    /* A pair's iterator or __index__ can mutate the outer sequence. */
    const OwnedPyObject item(PySequence_GetItem(fast.get(), i), Py_DecRef);
    if (!item) {
      return false;
    }
    const OwnedPyObject pair(PySequence_Fast(item.get(), error), Py_DecRef);
    if (!pair) {
      return false;
    }
    if (PySequence_Fast_GET_SIZE(pair.get()) != 2) {
      PyErr_SetString(PyExc_TypeError, error);
      return false;
    }
    const OwnedPyObject x(Py_NewRef(PySequence_Fast_GET_ITEM(pair.get(), 0)), Py_DecRef);
    const OwnedPyObject y(Py_NewRef(PySequence_Fast_GET_ITEM(pair.get(), 1)), Py_DecRef);
    const int x_value = PyC_Long_AsI32(x.get());
    if (PyErr_Occurred()) {
      return false;
    }
    const int y_value = PyC_Long_AsI32(y.get());
    if (PyErr_Occurred()) {
      return false;
    }
    r_xy.push_back(x_value);
    r_xy.push_back(y_value);
  }
  return true;
}

static bool parse_color(PyObject *object, float r_color[4])
{
  r_color[3] = 1.0f;
  if (!PyArg_ParseTuple(object, "fff|f", &r_color[0], &r_color[1], &r_color[2], &r_color[3])) {
    PyErr_Clear();
    PyErr_SetString(PyExc_TypeError, "the colour is (r, g, b) or (r, g, b, a), display values");
    return false;
  }
  return true;
}

PyDoc_STRVAR(texels_begin_doc,
             "begin(image, space='3D'): open a stroke on a file, generated, or tiled image. One "
             "Undo step of Texture Paint ('3D') or the Image Editor's paint mode ('2D'), closed "
             "by ``end``. Returns False when there is no Undo stack, as in background Blender.");
static PyObject *texels_begin(PyObject * /*self*/, PyObject *args, PyObject *kwds)
{
  if (angelo_guard::refuse_if_confined("_angelo_texels.begin")) {
    return nullptr;
  }
  static const char *keywords[] = {"image", "space", nullptr};
  PyObject *py_image;
  const char *space = "3D";
  if (!PyArg_ParseTupleAndKeywords(
          args, kwds, "O|s:begin", const_cast<char **>(keywords), &py_image, &space))
  {
    return nullptr;
  }
  if (stroke_canvas() != nullptr) {
    PyErr_SetString(PyExc_RuntimeError, "a stroke is already open");
    return nullptr;
  }
  Image *image = image_argument(py_image);
  if (image == nullptr || !paintable_source(*image)) {
    return nullptr;
  }
  if (G_MAIN == nullptr || G_MAIN->wm.is_empty() ||
      image->id.session_uid == MAIN_ID_SESSION_UID_UNSET || !BKE_id_is_in_global_main(&image->id))
  {
    PyErr_SetString(PyExc_ValueError, "the image must belong to the open Blender document");
    return nullptr;
  }
  const bool flat = STREQ(space, "2D");
  if (!flat && !STREQ(space, "3D")) {
    PyErr_SetString(PyExc_ValueError, "space is '3D' (Texture Paint) or '2D' (Image Editor)");
    return nullptr;
  }
  UndoStack *stack = ED_undo_stack_get();
  /* The image begin helper assumes the Undo system accepted the push. */
  if (!undo_write_allowed(stack)) {
    return nullptr;
  }
  if (stack != nullptr && stack->step_init != nullptr) {
    PyErr_SetString(PyExc_ValueError, "finish the current undo step before beginning a stroke");
    return nullptr;
  }
  UndoStep *step = nullptr;
  if (stack != nullptr) {
    ED_image_undo_push_begin(stroke_name, flat ? PaintMode::Texture2D : PaintMode::Texture3D);
    step = stack->step_init;
    if (step == nullptr) {
      PyErr_SetString(PyExc_ValueError, "Blender could not open an undo step for the stroke");
      return nullptr;
    }
  }
  ED_imapaint_clear_partial_redraw();
  observe_file_loads();
  stroke = {G_MAIN,
            stack,
            step,
            image->id.session_uid,
            image->runtime->angelo_source_revision.load(std::memory_order_relaxed)};
  stroke_generation++;
  stroke_lost = false;
  return PyBool_FromLong(step != nullptr);
}

PyDoc_STRVAR(texels_end_doc,
             "end(image=None): close the open stroke, pushing its Undo step. With ``image``, the "
             "stroke must be that image's. Does nothing if the stroke is already closed or lost.");
static PyObject *texels_end(PyObject * /*self*/, PyObject *args)
{
  if (angelo_guard::refuse_if_confined("_angelo_texels.end")) {
    return nullptr;
  }
  PyObject *py_image = Py_None;
  if (!PyArg_ParseTuple(args, "|O:end", &py_image)) {
    return nullptr;
  }
  Image *image = stroke_canvas();
  if (image == nullptr) {
    Py_RETURN_NONE;
  }
  if ((py_image != Py_None && stroke_image(py_image, stroke_generation) == nullptr) ||
      !undo_write_allowed(stroke.stack))
  {
    return nullptr;
  }
  const TexelStroke finished = stroke;
  stroke = {};
  if (finished.step != nullptr) {
    ED_image_undo_push_end();
  }
  if (G_MAIN == finished.main) {
    DEG_id_tag_update(&image->id, 0);
    WM_main_add_notifier(NC_IMAGE | NA_EDITED, &image->id);
  }
  Py_RETURN_NONE;
}

PyDoc_STRVAR(texels_paint_doc,
             "paint(image, tile, texels, color): write ``color`` (display r, g, b[, a]) into each "
             "(x, y) texel of ``tile`` (0 for a single image, else a UDIM number) inside the open "
             "stroke. ``texels``: a contiguous native int32 buffer or a sequence of pairs. Texels "
             "outside the image are skipped. Returns how many were written.");
static PyObject *texels_paint(PyObject * /*self*/, PyObject *args)
{
  if (angelo_guard::refuse_if_confined("_angelo_texels.paint")) {
    return nullptr;
  }
  const uint64_t generation = stroke_generation;
  PyObject *py_image, *py_texels, *py_color;
  int tile;
  if (!PyArg_ParseTuple(args, "OiOO:paint", &py_image, &tile, &py_texels, &py_color)) {
    return nullptr;
  }
  float color[4];
  std::vector<int> xy;
  if (!parse_color(py_color, color) || !parse_texels(py_texels, xy)) {
    return nullptr;
  }
  Image *image = stroke_image(py_image, generation);
  if (image == nullptr || !undo_write_allowed(stroke.stack) || !paintable_source(*image)) {
    return nullptr;
  }
  HeldBuffer held(image, tile);
  if (held.ibuf == nullptr) {
    return nullptr;
  }
  return PyLong_FromSize_t(angelo::texels::paint(held, xy, color, stroke.step != nullptr));
}

PyDoc_STRVAR(texels_restore_doc,
             "restore(image, tile, texels): put each (x, y) texel back as it was when the open "
             "stroke began (its Undo tile; a stroke that records Undo only). Returns how many were "
             "put back.");
static PyObject *texels_restore(PyObject * /*self*/, PyObject *args)
{
  if (angelo_guard::refuse_if_confined("_angelo_texels.restore")) {
    return nullptr;
  }
  const uint64_t generation = stroke_generation;
  PyObject *py_image, *py_texels;
  int tile;
  if (!PyArg_ParseTuple(args, "OiO:restore", &py_image, &tile, &py_texels)) {
    return nullptr;
  }
  std::vector<int> xy;
  if (!parse_texels(py_texels, xy)) {
    return nullptr;
  }
  Image *image = stroke_image(py_image, generation);
  if (image == nullptr || !undo_write_allowed(stroke.stack) || !paintable_source(*image)) {
    return nullptr;
  }
  if (stroke.step == nullptr) {
    PyErr_SetString(PyExc_RuntimeError, "the stroke records no Undo, so it has nothing to put back");
    return nullptr;
  }
  HeldBuffer held(image, tile);
  if (held.ibuf == nullptr) {
    return nullptr;
  }
  return PyLong_FromSize_t(angelo::texels::restore(held, xy));
}

PyDoc_STRVAR(texels_fill_doc,
             "fill(image, tile, x, y, color, diagonal=False, mask=None): inside the open stroke, "
             "write ``color`` into the texel at (x, y) and every texel of exactly its colour "
             "connected to it (4-connected, or 8 with ``diagonal``). ``mask``: a bytes-like of "
             "width * height, rows from the bottom; the fill stays where it is non-zero. Returns "
             "how many texels were written.");
static PyObject *texels_fill(PyObject * /*self*/, PyObject *args, PyObject *kwds)
{
  if (angelo_guard::refuse_if_confined("_angelo_texels.fill")) {
    return nullptr;
  }
  const uint64_t generation = stroke_generation;
  static const char *keywords[] = {"image", "tile", "x", "y", "color", "diagonal", "mask", nullptr};
  PyObject *py_image, *py_color, *py_mask = Py_None;
  int tile, x, y, diagonal = 0;
  if (!PyArg_ParseTupleAndKeywords(args,
                                 kwds,
                                 "OiiiO|pO:fill",
                                 const_cast<char **>(keywords),
                                 &py_image,
                                 &tile,
                                 &x,
                                 &y,
                                 &py_color,
                                 &diagonal,
                                 &py_mask))
  {
    return nullptr;
  }
  float color[4];
  HeldPyBuffer mask;
  if (!parse_color(py_color, color) ||
      (py_mask != Py_None && PyObject_GetBuffer(py_mask, &mask.view, PyBUF_C_CONTIGUOUS) != 0))
  {
    return nullptr;
  }
  Image *image = stroke_image(py_image, generation);
  if (image == nullptr || !undo_write_allowed(stroke.stack) || !paintable_source(*image)) {
    return nullptr;
  }
  HeldBuffer held(image, tile);
  if (held.ibuf == nullptr) {
    return nullptr;
  }
  const int64_t total = int64_t(held.ibuf->x) * held.ibuf->y;
  if (py_mask != Py_None && mask.view.len != total) {
    PyErr_SetString(PyExc_ValueError, "the mask has one byte per texel of the tile");
    return nullptr;
  }
  const auto *allowed = static_cast<const uchar *>(mask.view.buf);
  const auto count = angelo::texels::fill(
      held, x, y, color, diagonal != 0, allowed, stroke.step != nullptr);
  return count ? PyLong_FromSize_t(*count) : PyErr_NoMemory();
}

PyDoc_STRVAR(texels_is_open_doc, "is_open(): whether a stroke is still open on this document.");
static PyObject *texels_is_open(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyBool_FromLong(stroke_canvas() != nullptr);
}

using angelo::texels::guarded;
using angelo::texels::with_keywords;

static PyMethodDef methods[] = {
    {"begin", with_keywords<texels_begin>(), METH_VARARGS | METH_KEYWORDS, texels_begin_doc},
    {"end", guarded<texels_end>, METH_VARARGS, texels_end_doc},
    {"paint", guarded<texels_paint>, METH_VARARGS, texels_paint_doc},
    {"restore", guarded<texels_restore>, METH_VARARGS, texels_restore_doc},
    {"fill", with_keywords<texels_fill>(), METH_VARARGS | METH_KEYWORDS, texels_fill_doc},
    {"read", guarded<angelo::texels::read>, METH_VARARGS,
     "read(image, tile, x, y): display RGBA of one texel, or None outside the image."},
    {"read_pixels", guarded<angelo::texels::read_pixels>, METH_VARARGS,
     "read_pixels(image, buffer): write display RGBA to a contiguous (height, width, 4) float32 buffer."},
    {"is_open", texels_is_open, METH_NOARGS, texels_is_open_doc},
    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef module = {
    PyModuleDef_HEAD_INIT,
    "_bpy._angelo_texels",
    "Whole texels written as one native paint stroke (doc/angelo/pixel_art.rst).",
    0,
    methods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

PyObject *BPY_angelo_texels_module()
{
  return PyModule_Create(&module);
}

}  // namespace blender
