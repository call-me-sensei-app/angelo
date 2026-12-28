/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Cross-platform GIL-free movie decoder (`_bpy._angelo_movie`) backed by Blender's own
 * `MOV_open_file` / `MOV_decode_frame` / `MOV_close` (identical on macOS, Windows, and Linux).
 *
 * Each open movie receives a monotonic integer handle backed by a per-handle mutex so worker
 * threads decoding different reference clips run in parallel outside the GIL without polluting
 * `bpy.data.images` or stalling the viewport on reverse-scrub seeks.
 */

#include <Python.h>

#include <algorithm>
#include <atomic>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <memory>
#include <mutex>
#include <new>
#include <shared_mutex>
#include <string>
#include <unordered_map>
#include <vector>

#include "BLI_path_utils.hh"
#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"
#include "MOV_read.hh"

#include "bpy_angelo_movie.hh"

namespace blender {

namespace {

constexpr size_t MAX_OPEN_MOVIES = 64;
constexpr size_t MAX_MOVIE_FILEPATH = 1024;
constexpr int MAX_DECODE_DIM = 4096;
constexpr int MAX_SOURCE_DIM = 8192;
constexpr int64_t MAX_SOURCE_PIXELS = int64_t(8192) * int64_t(8192);

struct MovieSlot {
  std::mutex mutex;
  MovieReader *reader = nullptr;
  int width = 0;
  int height = 0;
  int frame_count = 0;
  int fps_num = 24;
  float fps_den = 1.0f;
  float fps = 24.0f;

  ~MovieSlot()
  {
    if (reader != nullptr) {
      MOV_close(reader);
      reader = nullptr;
    }
  }
};

struct MovieRegistry {
  std::shared_mutex lifecycle_mutex;
  std::atomic<bool> shutting_down{false};
  std::mutex mutex;
  int64_t next_handle = 1;
  std::unordered_map<int64_t, std::shared_ptr<MovieSlot>> slots;
};

MovieRegistry &movie_registry()
{
  static MovieRegistry reg;
  return reg;
}

bool is_forbidden_movie_path(const std::string &path)
{
  if (path.empty() || path.size() >= MAX_MOVIE_FILEPATH || path.find('\0') != std::string::npos) {
    return true;
  }
  const char *cstr = path.c_str();
  /* Reject Blender `//` relative, NT `\??\`, device `\\.\` / `//./` / `//?/` and UNC paths. */
  if (BLI_path_is_rel(cstr) || BLI_path_is_unc(cstr)) {
    return true;
  }
  if (path.rfind("\\??\\", 0) == 0 || path.rfind("\\\\.\\", 0) == 0 ||
      path.rfind("//?/", 0) == 0 || path.rfind("//./", 0) == 0)
  {
    return true;
  }
  if (path.rfind("\\\\?\\", 0) == 0) {
    /* Only permit Windows local extended-length `\\?\C:\...`, never `\\?\UNC\...`. */
    const bool local_ext = path.size() >= 7 &&
                           std::isalpha(static_cast<unsigned char>(path[4])) &&
                           path[5] == ':' && (path[6] == '\\' || path[6] == '/');
    if (!local_ext) {
      return true;
    }
  }
  if (!BLI_path_is_abs_from_cwd(cstr)) {
    return true;
  }
#ifdef _WIN32
  /* Reject drive-relative `C:foo.mp4` on Windows. */
  if (path.size() >= 2 && std::isalpha(static_cast<unsigned char>(path[0])) && path[1] == ':') {
    if (path.size() < 3 || (path[2] != '\\' && path[2] != '/')) {
      return true;
    }
  }
#endif
  return false;
}

bool dict_set_steal(PyObject *dict, const char *key, PyObject *val)
{
  if (val == nullptr) {
    return false;
  }
  const int rc = PyDict_SetItemString(dict, key, val);
  Py_DECREF(val);
  return rc == 0;
}

void close_all_slots(bool mark_shutdown)
{
  MovieRegistry &reg = movie_registry();
  std::unique_lock<std::shared_mutex> life_lock(reg.lifecycle_mutex);
  if (mark_shutdown) {
    reg.shutting_down.store(true, std::memory_order_release);
  }
  std::unordered_map<int64_t, std::shared_ptr<MovieSlot>> drained;
  {
    std::lock_guard<std::mutex> lock(reg.mutex);
    drained.swap(reg.slots);
  }
  for (auto &kv : drained) {
    if (kv.second) {
      std::lock_guard<std::mutex> slock(kv.second->mutex);
      if (kv.second->reader != nullptr) {
        MOV_close(kv.second->reader);
        kv.second->reader = nullptr;
      }
    }
  }
}

void compute_target_dims(int src_w, int src_h, int max_w, int max_h, int &out_w, int &out_h)
{
  out_w = std::clamp(src_w, 1, MAX_DECODE_DIM);
  out_h = std::clamp(src_h, 1, MAX_DECODE_DIM);
  const int lim_w = (max_w > 0) ? std::min(max_w, MAX_DECODE_DIM) : MAX_DECODE_DIM;
  const int lim_h = (max_h > 0) ? std::min(max_h, MAX_DECODE_DIM) : MAX_DECODE_DIM;
  if (out_w > lim_w || out_h > lim_h) {
    const double sx = double(lim_w) / double(out_w);
    const double sy = double(lim_h) / double(out_h);
    const double s = std::min(sx, sy);
    out_w = std::max(1, int(std::lround(double(out_w) * s)));
    out_h = std::max(1, int(std::lround(double(out_h) * s)));
  }
}

PyObject *py_movie_open(PyObject * /*self*/, PyObject *args)
{
  PyObject *path_bytes = nullptr;
  if (!PyArg_ParseTuple(args, "O&:open", PyUnicode_FSConverter, &path_bytes)) {
    return nullptr;
  }
  const char *raw_ptr = PyBytes_AS_STRING(path_bytes);
  const Py_ssize_t raw_len = PyBytes_GET_SIZE(path_bytes);
  std::string path_str;
  if (raw_ptr != nullptr && raw_len > 0) {
    path_str.assign(raw_ptr, size_t(raw_len));
  }
  Py_DECREF(path_bytes);

  if (path_str.empty()) {
    PyErr_SetString(PyExc_ValueError, "filepath must be non-empty");
    return nullptr;
  }
  if (path_str.find('\0') != std::string::npos) {
    PyErr_SetString(PyExc_ValueError, "filepath must not contain NUL bytes");
    return nullptr;
  }
  if (path_str.size() >= MAX_MOVIE_FILEPATH) {
    PyErr_SetString(PyExc_ValueError, "filepath exceeds maximum supported length");
    return nullptr;
  }
  if (is_forbidden_movie_path(path_str)) {
    PyErr_SetString(PyExc_ValueError, "Absolute local movie filepath required (relative, UNC, and device paths are refused)");
    return nullptr;
  }

  MovieRegistry &reg = movie_registry();
  if (reg.shutting_down.load(std::memory_order_acquire)) {
    PyErr_SetString(PyExc_RuntimeError, "Movie decoder is shutting down");
    return nullptr;
  }
  {
    std::lock_guard<std::mutex> lock(reg.mutex);
    if (reg.slots.size() >= MAX_OPEN_MOVIES) {
      PyErr_SetString(PyExc_RuntimeError, "Too many open motion reference movies");
      return nullptr;
    }
  }

  MovieReader *reader = nullptr;
  ImBuf *probe = nullptr;
  int width = 0;
  int height = 0;
  int duration = 0;
  short fps_num = 24;
  float fps_den = 1.0f;
  float fps = 24.0f;
  bool valid = false;
  bool dims_exceeded = false;
  bool shutting_down = false;

  Py_BEGIN_ALLOW_THREADS
  {
    std::shared_lock<std::shared_mutex> life_lock(reg.lifecycle_mutex);
    if (reg.shutting_down.load(std::memory_order_acquire)) {
      shutting_down = true;
    }
    else {
      reader = MOV_open_file(path_str.c_str(), ImBufFlags::Zero, 0, true, nullptr);
      if (reader != nullptr) {
        const int n_streams = MOV_get_video_stream_count(reader);
        if (n_streams > 0 && MOV_is_initialized_and_valid(reader)) {
          width = MOV_get_image_width(reader);
          height = MOV_get_image_height(reader);
          if (width > MAX_SOURCE_DIM || height > MAX_SOURCE_DIM ||
              (width > 0 && height > 0 && int64_t(width) * int64_t(height) > MAX_SOURCE_PIXELS))
          {
            dims_exceeded = true;
          }
          else {
            probe = MOV_decode_frame(reader, 0, IMB_PROXY_NONE);
            if (probe != nullptr && probe->x > 0 && probe->y > 0) {
              if (width <= 0 || height <= 0) {
                width = probe->x;
                height = probe->y;
              }
              if (width > MAX_SOURCE_DIM || height > MAX_SOURCE_DIM ||
                  int64_t(width) * int64_t(height) > MAX_SOURCE_PIXELS)
              {
                dims_exceeded = true;
              }
              else {
                valid = true;
              }
            }
            if (probe != nullptr) {
              IMB_freeImBuf(probe);
              probe = nullptr;
            }
          }
        }
        if (valid) {
          duration = std::max(1, MOV_get_duration_frames(reader));
          const bool got_rat = MOV_get_fps_num_denom(reader, fps_num, fps_den) &&
                               fps_num > 0 && std::isfinite(fps_den) && fps_den > 0.0f &&
                               std::isfinite(float(fps_num) / fps_den) &&
                               (float(fps_num) / fps_den) > 0.0f;
          if (!got_rat) {
            fps = MOV_get_fps(reader);
            if (fps <= 0.0f || !std::isfinite(fps)) {
              fps = 24.0f;
            }
            fps_num = short(std::clamp(int(std::lround(fps * 1000.0f)), 1, 30000));
            fps_den = 1000.0f;
          }
          else {
            fps = float(fps_num) / fps_den;
          }
        }
        else {
          MOV_close(reader);
          reader = nullptr;
        }
      }
    }
  }
  Py_END_ALLOW_THREADS

  if (shutting_down) {
    PyErr_SetString(PyExc_RuntimeError, "Movie decoder is shutting down");
    return nullptr;
  }
  if (dims_exceeded) {
    PyErr_SetString(PyExc_ValueError, "Movie frame dimensions exceed safety limit");
    return nullptr;
  }
  if (!valid || reader == nullptr || width <= 0 || height <= 0) {
    PyErr_SetString(PyExc_OSError, "Could not open or decode movie file");
    return nullptr;
  }

  std::shared_ptr<MovieSlot> slot;
  try {
    slot = std::make_shared<MovieSlot>();
  }
  catch (const std::bad_alloc &) {
    Py_BEGIN_ALLOW_THREADS
    {
      std::shared_lock<std::shared_mutex> life_lock(reg.lifecycle_mutex);
      if (!reg.shutting_down.load(std::memory_order_acquire)) {
        MOV_close(reader);
      }
    }
    Py_END_ALLOW_THREADS
    return PyErr_NoMemory();
  }
  slot->reader = reader;
  slot->width = width;
  slot->height = height;
  slot->frame_count = duration;
  slot->fps_num = int(fps_num);
  slot->fps_den = fps_den;
  slot->fps = fps;

  int64_t handle = 0;
  bool limit_hit = false;
  bool closed_at_shutdown = false;
  {
    std::lock_guard<std::mutex> lock(reg.mutex);
    if (reg.shutting_down.load(std::memory_order_acquire)) {
      closed_at_shutdown = true;
    }
    else if (reg.slots.size() >= MAX_OPEN_MOVIES) {
      limit_hit = true;
    }
    else {
      handle = reg.next_handle++;
    }
  }
  if (closed_at_shutdown || limit_hit) {
    Py_BEGIN_ALLOW_THREADS
    {
      std::shared_lock<std::shared_mutex> life_lock(reg.lifecycle_mutex);
      if (!reg.shutting_down.load(std::memory_order_acquire) && slot->reader != nullptr) {
        MOV_close(slot->reader);
        slot->reader = nullptr;
      }
      else {
        slot->reader = nullptr;
      }
    }
    Py_END_ALLOW_THREADS
    PyErr_SetString(PyExc_RuntimeError,
                    closed_at_shutdown ? "Movie decoder is shutting down" :
                                         "Too many open motion reference movies");
    return nullptr;
  }

  PyObject *res = PyDict_New();
  const bool dict_ok = res != nullptr &&
                       dict_set_steal(res, "handle", PyLong_FromLongLong(handle)) &&
                       dict_set_steal(res, "width", PyLong_FromLong(width)) &&
                       dict_set_steal(res, "height", PyLong_FromLong(height)) &&
                       dict_set_steal(res, "fps_num", PyLong_FromLong(int(fps_num))) &&
                       dict_set_steal(res, "fps_den", PyFloat_FromDouble(double(fps_den))) &&
                       dict_set_steal(res, "fps", PyFloat_FromDouble(double(fps))) &&
                       dict_set_steal(res, "frame_count", PyLong_FromLong(duration));
  if (!dict_ok) {
    Py_XDECREF(res);
    Py_BEGIN_ALLOW_THREADS
    {
      std::shared_lock<std::shared_mutex> life_lock(reg.lifecycle_mutex);
      if (!reg.shutting_down.load(std::memory_order_acquire) && slot->reader != nullptr) {
        MOV_close(slot->reader);
      }
      slot->reader = nullptr;
    }
    Py_END_ALLOW_THREADS
    return nullptr;
  }

  {
    std::lock_guard<std::mutex> lock(reg.mutex);
    if (reg.shutting_down.load(std::memory_order_acquire) || reg.slots.size() >= MAX_OPEN_MOVIES) {
      limit_hit = true;
    }
    else {
      reg.slots.emplace(handle, slot);
    }
  }
  if (limit_hit) {
    Py_DECREF(res);
    Py_BEGIN_ALLOW_THREADS
    {
      std::shared_lock<std::shared_mutex> life_lock(reg.lifecycle_mutex);
      if (!reg.shutting_down.load(std::memory_order_acquire) && slot->reader != nullptr) {
        MOV_close(slot->reader);
      }
      slot->reader = nullptr;
    }
    Py_END_ALLOW_THREADS
    PyErr_SetString(PyExc_RuntimeError, "Too many open motion reference movies");
    return nullptr;
  }
  return res;
}

PyObject *py_movie_decode(PyObject * /*self*/, PyObject *args)
{
  long long handle = 0;
  int frame = 0;
  int max_w = 0;
  int max_h = 0;
  if (!PyArg_ParseTuple(args, "Li|ii:decode", &handle, &frame, &max_w, &max_h)) {
    return nullptr;
  }

  std::shared_ptr<MovieSlot> slot;
  {
    std::lock_guard<std::mutex> lock(movie_registry().mutex);
    auto it = movie_registry().slots.find(int64_t(handle));
    if (it != movie_registry().slots.end()) {
      slot = it->second;
    }
  }
  if (!slot) {
    PyErr_SetString(PyExc_KeyError, "Invalid or closed movie handle");
    return nullptr;
  }

  int out_w = 0;
  int out_h = 0;
  std::vector<float> rgba;
  bool ok = false;
  bool oom = false;

  MovieRegistry &reg = movie_registry();
  Py_BEGIN_ALLOW_THREADS
  {
    std::shared_lock<std::shared_mutex> life_lock(reg.lifecycle_mutex);
    if (!reg.shutting_down.load(std::memory_order_acquire)) {
      std::lock_guard<std::mutex> slock(slot->mutex);
      if (slot->reader != nullptr) {
        const int clamped_frame = std::clamp(frame, 0, std::max(0, slot->frame_count - 1));
        ImBuf *ibuf = MOV_decode_frame(slot->reader, clamped_frame, IMB_PROXY_NONE);
        if (ibuf != nullptr) {
          if (ibuf->x > 0 && ibuf->y > 0 && ibuf->x <= MAX_SOURCE_DIM &&
              ibuf->y <= MAX_SOURCE_DIM &&
              int64_t(ibuf->x) * int64_t(ibuf->y) <= MAX_SOURCE_PIXELS)
          {
            int tgt_w = ibuf->x;
            int tgt_h = ibuf->y;
            compute_target_dims(ibuf->x, ibuf->y, max_w, max_h, tgt_w, tgt_h);
            if (tgt_w != ibuf->x || tgt_h != ibuf->y) {
              IMB_scale(ibuf, tgt_w, tgt_h, IMBScaleFilter::Box, false);
            }
            out_w = ibuf->x;
            out_h = ibuf->y;
            const size_t px_count = size_t(out_w) * size_t(out_h);
            if (px_count > 0 && px_count <= size_t(MAX_DECODE_DIM) * size_t(MAX_DECODE_DIM)) {
              try {
                rgba.resize(px_count * 4);
              }
              catch (const std::bad_alloc &) {
                oom = true;
              }
              if (!oom) {
                if (const float *fsrc = ibuf->float_data()) {
                  const int ch = (ibuf->channels > 0) ? ibuf->channels : 4;
                  if (ch >= 4) {
                    std::memcpy(rgba.data(), fsrc, px_count * 4 * sizeof(float));
                  }
                  else {
                    for (size_t i = 0; i < px_count; i++) {
                      rgba[i * 4 + 0] = fsrc[i * ch + 0];
                      rgba[i * 4 + 1] = (ch > 1) ? fsrc[i * ch + 1] : fsrc[i * ch + 0];
                      rgba[i * 4 + 2] = (ch > 2) ? fsrc[i * ch + 2] : fsrc[i * ch + 0];
                      rgba[i * 4 + 3] = 1.0f;
                    }
                  }
                  ok = true;
                }
                else if (const uint8_t *bsrc = ibuf->byte_data()) {
                  constexpr float inv255 = 1.0f / 255.0f;
                  for (size_t i = 0; i < px_count * 4; i++) {
                    rgba[i] = float(bsrc[i]) * inv255;
                  }
                  ok = true;
                }
              }
            }
          }
          IMB_freeImBuf(ibuf);
        }
      }
    }
  }
  Py_END_ALLOW_THREADS

  if (oom) {
    return PyErr_NoMemory();
  }
  if (!ok || out_w <= 0 || out_h <= 0) {
    PyErr_SetString(PyExc_RuntimeError, "Failed to decode movie frame");
    return nullptr;
  }

  PyObject *buf = PyBytes_FromStringAndSize(
      reinterpret_cast<const char *>(rgba.data()), Py_ssize_t(rgba.size() * sizeof(float)));
  if (buf == nullptr) {
    return nullptr;
  }
  PyObject *ret = Py_BuildValue("(iiN)", out_w, out_h, buf);
  return ret;
}

PyObject *py_movie_close(PyObject * /*self*/, PyObject *args)
{
  long long handle = 0;
  if (!PyArg_ParseTuple(args, "L:close", &handle)) {
    return nullptr;
  }
  std::shared_ptr<MovieSlot> slot;
  {
    std::lock_guard<std::mutex> lock(movie_registry().mutex);
    auto it = movie_registry().slots.find(int64_t(handle));
    if (it != movie_registry().slots.end()) {
      slot = std::move(it->second);
      movie_registry().slots.erase(it);
    }
  }
  if (slot) {
    MovieRegistry &reg = movie_registry();
    Py_BEGIN_ALLOW_THREADS
    {
      std::shared_lock<std::shared_mutex> life_lock(reg.lifecycle_mutex);
      std::lock_guard<std::mutex> slock(slot->mutex);
      if (slot->reader != nullptr) {
        if (!reg.shutting_down.load(std::memory_order_acquire)) {
          MOV_close(slot->reader);
        }
        slot->reader = nullptr;
      }
    }
    Py_END_ALLOW_THREADS
  }
  Py_RETURN_NONE;
}

PyObject *py_movie_close_all(PyObject * /*self*/, PyObject * /*args*/)
{
  Py_BEGIN_ALLOW_THREADS
  close_all_slots(false);
  Py_END_ALLOW_THREADS
  Py_RETURN_NONE;
}

void movie_module_free(void * /*m*/)
{
  close_all_slots(true);
}

PyMethodDef movie_methods[] = {
    {"open", py_movie_open, METH_VARARGS, "Open a movie file for GIL-free frame decoding."},
    {"decode", py_movie_decode, METH_VARARGS, "Decode a frame to float32 RGBA bytes: (w, h, bytes)."},
    {"close", py_movie_close, METH_VARARGS, "Close an open movie handle."},
    {"close_all", py_movie_close_all, METH_NOARGS, "Close all open movie handles."},
    {nullptr, nullptr, 0, nullptr},
};

PyModuleDef movie_module_def = {
    PyModuleDef_HEAD_INIT,
    "_bpy._angelo_movie",
    "Cross-platform GIL-free movie frame decoder for Angelo Motion Reference Deck.",
    -1,
    movie_methods,
    nullptr,
    nullptr,
    nullptr,
    movie_module_free,
};

}  // namespace

void BPY_angelo_movie_close_all()
{
  close_all_slots(true);
}

PyObject *BPY_angelo_movie_module()
{
  return PyModule_Create(&movie_module_def);
}

}  // namespace blender
