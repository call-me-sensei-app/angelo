/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Display colour reads for Pixel Art Export, Check and the Pixel Pencil.
 */

#include <Python.h>

#include <cstring>

#include "BLI_endian_defines.hh"
#include "BLI_math_color_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_task.hh"
#include "BLI_threads.hh"
#include "BLI_utildefines.hh"

#include "IMB_colormanagement.hh"
#include "IMB_imbuf_types.hh"

#include "bpy_angelo_texels_guard.hh"
#include "bpy_angelo_texels_image.hh"

namespace blender::angelo::texels {

/** Scene-linear floats are premultiplied. Bytes are straight and in the buffer's colour space.
 * Capture the transform once so a bulk read and Pick apply it identically. */
class DisplayTexels {
  const float *floats_;
  const uchar *bytes_;
  bool encode_srgb_ = false;
  ColormanageProcessor byte_to_linear_;

 public:
  explicit DisplayTexels(const HeldBuffer &held)
      : floats_(held.ibuf->float_data()), bytes_(held.ibuf->byte_data())
  {
    if (held.ibuf->colorspace_is_data() ||
        IMB_colormanagement_space_name_is_data(held.image->colorspace_settings.name))
    {
      return;
    }
    if (floats_ != nullptr) {
      encode_srgb_ = true;
      return;
    }
    const ColorSpace &space = held.ibuf->byte_colorspace();
    if (!IMB_colormanagement_space_is_data(&space) && !IMB_colormanagement_space_is_srgb(&space)) {
      byte_to_linear_ = ColormanageProcessor::colorspace_processor_to_scene_linear_new(space);
      encode_srgb_ = true;
    }
  }

  void read(const int64_t index, float r_display[4]) const
  {
    if (floats_ != nullptr) {
      copy_v4_v4(r_display, floats_ + 4 * index);
      if (r_display[3] > 0.0f) {
        for (int channel = 0; channel < 3; channel++) {
          r_display[channel] /= r_display[3];
        }
      }
    }
    else {
      rgba_uchar_to_float(r_display, bytes_ + 4 * index);
      if (encode_srgb_) {
        byte_to_linear_.apply_v3(r_display);
      }
    }
    if (encode_srgb_) {
      IMB_colormanagement_scene_linear_to_srgb_v3(r_display, r_display);
    }
  }
};

static bool main_thread()
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "texel reads must run on Blender's main thread");
    return false;
  }
  return true;
}

PyObject *read(PyObject * /*self*/, PyObject *args)
{
  PyObject *py_image;
  int tile, x, y;
  if (!main_thread() || !PyArg_ParseTuple(args, "Oiii:read", &py_image, &tile, &x, &y)) {
    return nullptr;
  }
  Image *image = image_argument(py_image);
  if (image == nullptr) {
    return nullptr;
  }
  HeldBuffer held(image, tile);
  if (held.ibuf == nullptr) {
    return nullptr;
  }
  if (!held.inside(x, y)) {
    Py_RETURN_NONE;
  }
  float display[4];
  DisplayTexels(held).read(held.index(x, y), display);
  return Py_BuildValue("(ffff)", display[0], display[1], display[2], display[3]);
}

PyObject *read_pixels(PyObject * /*self*/, PyObject *args)
{
  PyObject *py_image, *py_buffer;
  if (!main_thread() || !PyArg_ParseTuple(args, "OO:read_pixels", &py_image, &py_buffer)) {
    return nullptr;
  }
  HeldPyBuffer output;
  Py_buffer &view = output.view;
  /* Buffer acquisition can call Python. Resolve the image only after it has returned. */
  if (PyObject_GetBuffer(py_buffer, &view, PyBUF_C_CONTIGUOUS | PyBUF_FORMAT | PyBUF_WRITABLE) != 0) {
    return nullptr;
  }
  Image *image = image_argument(py_image);
  if (image == nullptr) {
    return nullptr;
  }
  HeldBuffer held(image);
  const ImBuf *ibuf = held.ibuf;
  if (ibuf == nullptr) {
    return nullptr;
  }
  if (ibuf->channels != 4 || ibuf->x <= 0 || ibuf->y <= 0) {
    PyErr_SetString(PyExc_ValueError, "the image has no readable RGBA pixels");
    return nullptr;
  }
  static_assert(sizeof(float) == 4);
  const char *format = view.format;
  const char *native_endian = ENDIAN_ORDER == L_ENDIAN ? "<f" : ">f";
  const bool native_float = format != nullptr &&
                            (STREQ(format, "f") || STREQ(format, "@f") || STREQ(format, "=f") ||
                             STREQ(format, native_endian));
  const int64_t count = int64_t(ibuf->x) * ibuf->y;
  constexpr Py_ssize_t channel_bytes = sizeof(float);
  constexpr Py_ssize_t texel_bytes = 4 * channel_bytes;
  if (!native_float || view.itemsize != channel_bytes || view.ndim != 3 || view.shape == nullptr ||
      view.buf == nullptr || view.shape[0] != ibuf->y || view.shape[1] != ibuf->x || view.shape[2] != 4 ||
      count > PY_SSIZE_T_MAX / texel_bytes || view.len != count * texel_bytes)
  {
    PyErr_SetString(PyExc_ValueError, "expected a contiguous (height, width, 4) native float32 buffer");
    return nullptr;
  }
  const DisplayTexels texels(held);
  auto *destination = static_cast<char *>(view.buf);
  /* In parallel chunks: a non-sRGB byte texture converts every texel through its colour space (a 4096^2 export
   * would otherwise take seconds on one core). No Python runs here; the held buffer stays put for the call. */
  threading::parallel_for(IndexRange(count), 1 << 16, [&](const IndexRange range) {
    for (const int64_t index : range) {
      float display[4];
      texels.read(index, display);
      /* Contiguous Python buffers can still start at an unaligned address. */
      std::memcpy(destination + index * texel_bytes, display, texel_bytes);
    }
  });
  Py_RETURN_NONE;
}

}  // namespace blender::angelo::texels
