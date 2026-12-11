/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Native C++ parallel in-memory image encoding fast path for `io_scene_gltf2`.
 *
 * Replaces per-image temporary `bpy.data.images` creation, float32 `foreach_get`/`foreach_set`
 * roundtrips, and synchronous temp-directory disk writes with zero-copy `ImBuf` snapshots,
 * direct channel packing, and multi-core `IMB_save_image_to_buffer` encoding.
 */

#include <Python.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <string>

#include "BLI_array.hh"
#include "BLI_fileops.hh"
#include "BLI_index_range.hh"
#include "BLI_map.hh"
#include "BLI_math_base_c.hh"
#include "BLI_string_utf8.hh"
#include "BLI_task.hh"
#include "BLI_threads.hh"
#include "BLI_vector.hh"

#include "BKE_colortools.hh"
#include "BKE_image.hh"
#include "BKE_image_format.hh"

#include "DNA_image_types.h"
#include "DNA_scene_types.h"

#include "IMB_colormanagement.hh"
#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "bpy_gltf_fast.hh"
#include "bpy_rna.hh"

/* Match stock NumPy float32 rounding (one rounding per operation, no FMA contraction) for RGB2BW
 * and float channel conversions. */
#if defined(__clang__)
#  pragma clang fp contract(off)
#elif defined(__GNUC__)
#  pragma GCC optimize("fp-contract=off")
#elif defined(_MSC_VER)
#  pragma fp_contract(off)
#endif

namespace blender {

namespace {

struct ImBufDeleter {
  void operator()(ImBuf *ibuf) const
  {
    if (ibuf != nullptr) {
      IMB_freeImBuf(ibuf);
    }
  }
};
using ScopedImBuf = std::unique_ptr<ImBuf, ImBufDeleter>;

enum class JobKind : uint8_t {
  Unsupported = 0,
  Happy = 1,
  Unhappy = 2,
  Numpy = 3,
  PassthroughFile = 4,
};

enum class FillKind : uint8_t {
  White = 0,
  Const = 1,
  Image = 2,
  Rgb2Bw = 3,
};

struct ChannelFill {
  FillKind kind = FillKind::White;
  int src_idx = -1;
  int src_chan = 0;
  float const_value = 1.0f;
  bool apply_alpha = false;
};

struct EncodeJob {
  JobKind kind = JobKind::Unsupported;
  bool valid = false;
  char target_imtype = R_IMF_IMTYPE_PNG;
  int width = 0;
  int height = 0;
  bool has_alpha = false;
  bool has_im_format = false;
  ImageFormatData im_format{};

  /* Happy path source snapshot (owned zero-copy duplicate). */
  ScopedImBuf happy_ibuf;
  std::string metadata_source_path;

  /* Unhappy path 4-channel recipe. */
  ChannelFill fills[4];

  /* Numpy path contiguous float32 pixel copy (view released before threads start, or borrowed while
   * GIL is held). We keep a Py_buffer owned on the main thread when using Numpy jobs. */
  bool has_py_buffer = false;
  Py_buffer py_buffer{};

  /* File passthrough path. */
  std::string passthrough_path;
  std::string passthrough_format;

  /* Encoded result populated by worker thread. */
  bool ok = false;
  Vector<uint8_t> encoded;

  ~EncodeJob()
  {
    if (has_im_format) {
      BKE_image_format_free(&im_format);
    }
    if (has_py_buffer) {
      PyBuffer_Release(&py_buffer);
    }
  }
};

static Image *extract_validated_image_ptr(PyObject *py_image, bool &r_error_set)
{
  r_error_set = false;
  if (!BPy_StructRNA_Check(py_image)) {
    PyErr_SetString(PyExc_TypeError, "expected a bpy.types.Image");
    r_error_set = true;
    return nullptr;
  }
  BPy_StructRNA *srna = reinterpret_cast<BPy_StructRNA *>(py_image);
  if (pyrna_struct_validity_check(srna) == -1) {
    r_error_set = true;
    return nullptr;
  }
  if (!RNA_struct_is_a(srna->ptr->type, RNA_Image)) {
    PyErr_SetString(PyExc_TypeError, "expected a bpy.types.Image");
    r_error_set = true;
    return nullptr;
  }
  return static_cast<Image *>(srna->ptr->data);
}

static const Scene *extract_validated_scene_ptr(PyObject *py_scene, bool &r_error_set)
{
  r_error_set = false;
  if (!BPy_StructRNA_Check(py_scene)) {
    PyErr_SetString(PyExc_TypeError, "expected a bpy.types.Scene");
    r_error_set = true;
    return nullptr;
  }
  BPy_StructRNA *srna = reinterpret_cast<BPy_StructRNA *>(py_scene);
  if (pyrna_struct_validity_check(srna) == -1) {
    r_error_set = true;
    return nullptr;
  }
  if (!RNA_struct_is_a(srna->ptr->type, RNA_Scene)) {
    PyErr_SetString(PyExc_TypeError, "expected a bpy.types.Scene");
    r_error_set = true;
    return nullptr;
  }
  return static_cast<const Scene *>(srna->ptr->data);
}

static bool parse_file_format(const char *fmt_str, char &r_imtype)
{
  if (fmt_str == nullptr) {
    return false;
  }
  if (STREQ(fmt_str, "PNG")) {
    r_imtype = R_IMF_IMTYPE_PNG;
    return true;
  }
  if (STREQ(fmt_str, "JPEG")) {
    r_imtype = R_IMF_IMTYPE_JPEG90;
    return true;
  }
#ifdef WITH_IMAGE_WEBP
  if (STREQ(fmt_str, "WEBP")) {
    r_imtype = R_IMF_IMTYPE_WEBP;
    return true;
  }
#endif
  return false;
}

static bool check_magic_bytes(const uint8_t *data, const size_t size, const std::string &fmt)
{
  if (fmt == "PNG") {
    return size >= 4 && std::memcmp(data, "\x89PNG", 4) == 0;
  }
  if (fmt == "JPEG") {
    return size >= 3 && data[0] == 0xff && data[1] == 0xd8 && data[2] == 0xff;
  }
  if (fmt == "WEBP") {
    return size >= 12 && std::memcmp(data + 8, "WEBP", 4) == 0;
  }
  if (fmt == "KTX2") {
    return size >= 12 && std::memcmp(data, "\xABKTX 20\xBB\r\n\x1A\n", 12) == 0;
  }
  return false;
}

static bool peek_file_matches_magic(const std::string &path, const std::string &fmt)
{
  FILE *fp = BLI_fopen(path.c_str(), "rb");
  if (fp == nullptr) {
    return false;
  }
  uint8_t header[12] = {};
  const size_t nread = std::fread(header, 1, sizeof(header), fp);
  std::fclose(fp);
  return check_magic_bytes(header, nread, fmt);
}

static bool read_file_matching_magic(const std::string &path,
                                     const std::string &fmt,
                                     Vector<uint8_t> &r_out)
{
  FILE *fp = BLI_fopen(path.c_str(), "rb");
  if (fp == nullptr) {
    return false;
  }
  if (std::fseek(fp, 0, SEEK_END) != 0) {
    std::fclose(fp);
    return false;
  }
  const long file_size = std::ftell(fp);
  if (file_size <= 0) {
    std::fclose(fp);
    return false;
  }
  if (std::fseek(fp, 0, SEEK_SET) != 0) {
    std::fclose(fp);
    return false;
  }
  Vector<uint8_t> buf;
  buf.resize(static_cast<int64_t>(file_size));
  const size_t nread = std::fread(buf.data(), 1, size_t(file_size), fp);
  std::fclose(fp);
  if (nread != size_t(file_size)) {
    return false;
  }
  if (!check_magic_bytes(buf.data(), buf.size(), fmt)) {
    return false;
  }
  r_out = std::move(buf);
  return true;
}

static void init_save_format_for_ibuf(ImageFormatData &im_format,
                                      const ImBuf *ibuf,
                                      const Scene *scene,
                                      const char target_imtype,
                                      const int quality_arg,
                                      const char *ima_colorspace,
                                      const bool is_generated)
{
  BKE_image_format_from_imbuf(&im_format, ibuf);

  const char *cs = ima_colorspace;
  if (is_generated && !IMB_colormanagement_space_name_is_data(cs)) {
    cs = IMB_colormanagement_role_colorspace_name_get(COLOR_ROLE_DEFAULT_BYTE);
  }

  BKE_image_format_color_management_copy_from_scene(&im_format, scene);
  IMB_colormanagement_colorspace_settings_set(&im_format.linear_colorspace_settings, cs);
  im_format.color_management = R_IMF_COLOR_MANAGEMENT_FOLLOW_SCENE;

  if (!ELEM(im_format.color_mode, ImColorMode::BW, ImColorMode::RGB, ImColorMode::RGBA)) {
    im_format.color_mode = ImColorMode::RGBA;
  }
  if (im_format.quality == 0) {
    im_format.quality = scene->r.im_format.quality;
  }
  if (ELEM(target_imtype, R_IMF_IMTYPE_JPEG90, R_IMF_IMTYPE_WEBP) && quality_arg != 0) {
    im_format.quality = clamp_i(quality_arg, 0, 100);
  }
}

static void init_save_format_for_new_byte_image(ImageFormatData &im_format,
                                                const Scene *scene,
                                                const char target_imtype,
                                                const bool has_alpha,
                                                const int quality_arg)
{
  /* Matches `bpy.data.images.new(..., alpha=has_alpha)` followed by
   * `tmp_image.file_format = file_format` and `tmp_image.save(quality=...)`. */
  BKE_image_format_init(&im_format);
  im_format.media_type = MEDIA_TYPE_IMAGE;
  im_format.imtype = target_imtype;
  im_format.depth = R_IMF_CHAN_DEPTH_8;
  im_format.color_mode = has_alpha ? ImColorMode::RGBA : ImColorMode::RGB;
  im_format.compress = 15;
  im_format.quality = 90;

  BKE_image_format_color_management_copy_from_scene(&im_format, scene);
  const char *default_byte_cs = IMB_colormanagement_role_colorspace_name_get(
      COLOR_ROLE_DEFAULT_BYTE);
  IMB_colormanagement_colorspace_settings_set(&im_format.linear_colorspace_settings,
                                              default_byte_cs);
  im_format.color_management = R_IMF_COLOR_MANAGEMENT_FOLLOW_SCENE;

  if (im_format.quality == 0) {
    im_format.quality = scene->r.im_format.quality;
  }
  if (ELEM(target_imtype, R_IMF_IMTYPE_JPEG90, R_IMF_IMTYPE_WEBP) && quality_arg != 0) {
    im_format.quality = clamp_i(quality_arg, 0, 100);
  }
}

static Vector<uint8_t> encode_imbuf_matching_save(ImBuf *work, const ImageFormatData &im_format)
{
  if (work == nullptr || (!work->byte_data() && !work->float_data())) {
    return {};
  }

  /* Match `image_save_single`: dirty RGBA images run `BKE_imbuf_alpha_test` before
   * `IMB_colormanagement_imbuf_for_write`, and `BKE_imbuf_write_as` applies `im_format.color_mode`
   * and `BKE_image_format_to_imbuf` before writing. */
  if ((im_format.color_mode == ImColorMode::RGBA) && (work->userflags & IB_BITMAPDIRTY)) {
    work->color_mode = BKE_imbuf_alpha_test(work) ? ImColorMode::RGBA : ImColorMode::RGB;
  }

  ImBuf *cm = IMB_colormanagement_imbuf_for_write(work, false, true, &im_format);
  if (cm == nullptr) {
    return {};
  }

  cm->color_mode = im_format.color_mode;
  BKE_image_format_to_imbuf(cm, &im_format);
  Vector<uint8_t> result = IMB_save_image_to_buffer(cm, ImBufFlags::ByteData);

  if (cm != work) {
    IMB_freeImBuf(cm);
  }
  return result;
}

static bool run_unhappy_job(EncodeJob &job, const Span<ScopedImBuf> sources)
{
  const int width = job.width;
  const int height = job.height;
  if (width <= 0 || height <= 0) {
    return false;
  }
  const int64_t num_pixels = int64_t(width) * int64_t(height);

  /* Fast integer path: when every referenced source image is already byte-only at the exact
   * target dimensions and no channel uses RGB2BW, direct uint8 channel copying is bit-exact with
   * `foreach_get` (`b * (1/255)`) -> `foreach_set` (`unit_float_to_uchar_clamp`) while using 4x
   * less memory bandwidth and avoiding float32 allocations entirely. */
  bool can_fast_byte = true;
  for (int c = 0; c < 4; ++c) {
    const ChannelFill &f = job.fills[c];
    if (f.kind == FillKind::Rgb2Bw) {
      can_fast_byte = false;
      break;
    }
    if (f.kind == FillKind::Image) {
      const ImBuf *src = sources[f.src_idx].get();
      if (src == nullptr || src->float_data() != nullptr || src->byte_data() == nullptr ||
          src->x != width || src->y != height || src->channels != 4)
      {
        can_fast_byte = false;
        break;
      }
    }
  }

  ScopedImBuf out(IMB_allocImBuf(width, height, ImBufFlags::ByteData | ImBufFlags::UninitializedPixels));
  if (!out) {
    return false;
  }
  out->channels = 4;
  out->color_mode = job.has_alpha ? ImColorMode::RGBA : ImColorMode::RGB;
  out->byte_buffer.colorspace = colormanage_colorspace_get_roled(COLOR_ROLE_DEFAULT_BYTE);
  out->userflags |= IB_BITMAPDIRTY;

  uint8_t *dst = out->byte_data_for_write();

  if (can_fast_byte) {
    const uint8_t *src_ptrs[4] = {nullptr, nullptr, nullptr, nullptr};
    int src_chans[4] = {0, 0, 0, 0};
    uint8_t const_bytes[4] = {255, 255, 255, 255};

    for (int c = 0; c < 4; ++c) {
      const ChannelFill &f = job.fills[c];
      if (f.kind == FillKind::Image) {
        src_ptrs[c] = sources[f.src_idx]->byte_data();
        src_chans[c] = f.src_chan;
      }
      else if (f.kind == FillKind::Const) {
        const_bytes[c] = unit_float_to_uchar_clamp(f.const_value);
      }
      else {
        const_bytes[c] = 255;
      }
    }

    const uint8_t *s0 = src_ptrs[0];
    const uint8_t *s1 = src_ptrs[1];
    const uint8_t *s2 = src_ptrs[2];
    const uint8_t *s3 = src_ptrs[3];
    const int c0 = src_chans[0];
    const int c1 = src_chans[1];
    const int c2 = src_chans[2];
    const int c3 = src_chans[3];
    const uint8_t k0 = const_bytes[0];
    const uint8_t k1 = const_bytes[1];
    const uint8_t k2 = const_bytes[2];
    const uint8_t k3 = const_bytes[3];

    if (s0 && s1 && s2 && !s3) {
      /* Common ORM / RGB-packed case (R, G, B from images; A constant 255). */
      for (int64_t p = 0; p < num_pixels; ++p) {
        const int64_t off = p * 4;
        dst[off + 0] = s0[off + c0];
        dst[off + 1] = s1[off + c1];
        dst[off + 2] = s2[off + c2];
        dst[off + 3] = k3;
      }
    }
    else if (s0 && s1 && s2 && s3) {
      /* Common BaseColor + Alpha packed case. */
      for (int64_t p = 0; p < num_pixels; ++p) {
        const int64_t off = p * 4;
        dst[off + 0] = s0[off + c0];
        dst[off + 1] = s1[off + c1];
        dst[off + 2] = s2[off + c2];
        dst[off + 3] = s3[off + c3];
      }
    }
    else {
      for (int64_t p = 0; p < num_pixels; ++p) {
        const int64_t off = p * 4;
        dst[off + 0] = s0 ? s0[off + c0] : k0;
        dst[off + 1] = s1 ? s1[off + c1] : k1;
        dst[off + 2] = s2 ? s2[off + c2] : k2;
        dst[off + 3] = s3 ? s3[off + c3] : k3;
      }
    }
  }
  else {
    /* General float32 path: matches stock `encode_image.py:__encode_unhappy` (including
     * `IMB_scale(..., IMBScaleFilter::Box, false)` and non-FMA RGB2BW). */
    Array<float> out_f(num_pixels * 4, 1.0f);

    /* Deduplicate scaled copies per unique source index within this job. */
    Map<int, ScopedImBuf> scaled_cache;
    auto get_sized_ibuf = [&](const int src_idx) -> const ImBuf * {
      const ImBuf *src = sources[src_idx].get();
      if (src == nullptr) {
        return nullptr;
      }
      if (src->x == width && src->y == height) {
        return src;
      }
      if (ScopedImBuf *existing = scaled_cache.lookup_ptr(src_idx)) {
        return existing->get();
      }
      ScopedImBuf dup(IMB_dupImBuf(src));
      if (!dup) {
        return nullptr;
      }
      /* Ensure editable buffers before in-place scale. */
      if (dup->float_data()) {
        dup->float_data_for_write();
      }
      if (dup->byte_data()) {
        dup->byte_data_for_write();
      }
      IMB_scale(dup.get(), width, height, IMBScaleFilter::Box, false);
      const ImBuf *ptr = dup.get();
      scaled_cache.add_new(src_idx, std::move(dup));
      return ptr;
    };

    for (int c = 0; c < 4; ++c) {
      const ChannelFill &f = job.fills[c];
      if (f.kind == FillKind::White) {
        continue; /* Already initialized to 1.0f. */
      }
      if (f.kind == FillKind::Const) {
        const float val = f.const_value;
        for (int64_t p = 0; p < num_pixels; ++p) {
          out_f[p * 4 + c] = val;
        }
        continue;
      }

      const ImBuf *src = get_sized_ibuf(f.src_idx);
      if (src == nullptr || src->channels != 4) {
        return false;
      }
      const float *src_f = src->float_data();
      const uint8_t *src_b = src->byte_data();
      if (src_f == nullptr && src_b == nullptr) {
        return false;
      }

      if (f.kind == FillKind::Image) {
        const int sc = f.src_chan;
        if (src_f != nullptr) {
          for (int64_t p = 0; p < num_pixels; ++p) {
            out_f[p * 4 + c] = src_f[p * 4 + sc];
          }
        }
        else {
          constexpr float inv255 = 1.0f / 255.0f;
          for (int64_t p = 0; p < num_pixels; ++p) {
            out_f[p * 4 + c] = src_b[p * 4 + sc] * inv255;
          }
        }
      }
      else if (f.kind == FillKind::Rgb2Bw) {
        const bool apply_alpha = f.apply_alpha;
        if (src_f != nullptr) {
          for (int64_t p = 0; p < num_pixels; ++p) {
            const int64_t off = p * 4;
            float bw = (src_f[off + 0] * 0.2989f) + (src_f[off + 1] * 0.5870f) +
                       (src_f[off + 2] * 0.1140f);
            if (apply_alpha) {
              bw *= src_f[off + 3];
            }
            out_f[off + c] = bw;
          }
        }
        else {
          constexpr float inv255 = 1.0f / 255.0f;
          for (int64_t p = 0; p < num_pixels; ++p) {
            const int64_t off = p * 4;
            const float r = src_b[off + 0] * inv255;
            const float g = src_b[off + 1] * inv255;
            const float b = src_b[off + 2] * inv255;
            float bw = (r * 0.2989f) + (g * 0.5870f) + (b * 0.1140f);
            if (apply_alpha) {
              bw *= (src_b[off + 3] * inv255);
            }
            out_f[off + c] = bw;
          }
        }
      }
    }

    const int64_t total_elems = num_pixels * 4;
    for (int64_t i = 0; i < total_elems; ++i) {
      dst[i] = unit_float_to_uchar_clamp(out_f[i]);
    }
  }

  job.encoded = encode_imbuf_matching_save(out.get(), job.im_format);
  return !job.encoded.is_empty();
}

static bool run_numpy_job(EncodeJob &job)
{
  const int width = job.width;
  const int height = job.height;
  if (width <= 0 || height <= 0 || !job.has_py_buffer) {
    return false;
  }
  const int64_t total_elems = int64_t(width) * int64_t(height) * 4;
  if (job.py_buffer.len < Py_ssize_t(total_elems * int64_t(sizeof(float)))) {
    return false;
  }

  ScopedImBuf out(IMB_allocImBuf(width, height, ImBufFlags::ByteData | ImBufFlags::UninitializedPixels));
  if (!out) {
    return false;
  }
  out->channels = 4;
  out->color_mode = job.has_alpha ? ImColorMode::RGBA : ImColorMode::RGB;
  out->byte_buffer.colorspace = colormanage_colorspace_get_roled(COLOR_ROLE_DEFAULT_BYTE);
  out->userflags |= IB_BITMAPDIRTY;

  const float *src = static_cast<const float *>(job.py_buffer.buf);
  uint8_t *dst = out->byte_data_for_write();
  for (int64_t i = 0; i < total_elems; ++i) {
    dst[i] = unit_float_to_uchar_clamp(src[i]);
  }

  job.encoded = encode_imbuf_matching_save(out.get(), job.im_format);
  return !job.encoded.is_empty();
}

}  // namespace

PyObject *py_gltf_fast_encode_images_batch(PyObject * /*self*/, PyObject *args)
{
  PyObject *py_jobs = nullptr;
  PyObject *py_scene = nullptr;

  if (!PyArg_ParseTuple(args, "OO:encode_images_batch", &py_jobs, &py_scene)) {
    return nullptr;
  }

  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "_bpy._gltf_fast.encode_images_batch must run on the main thread");
    return nullptr;
  }

  bool error_set = false;
  const Scene *scene = extract_validated_scene_ptr(py_scene, error_set);
  if (error_set) {
    return nullptr;
  }
  if (scene == nullptr) {
    Py_RETURN_NONE;
  }

  PyObject *jobs_seq = PySequence_Fast(py_jobs, "jobs must be a sequence");
  if (jobs_seq == nullptr) {
    return nullptr;
  }

  const Py_ssize_t num_jobs = PySequence_Fast_GET_SIZE(jobs_seq);
  if (num_jobs == 0) {
    Py_DECREF(jobs_seq);
    return PyList_New(0);
  }

  try {
    Array<EncodeJob> jobs(num_jobs);
    Vector<ScopedImBuf> shared_sources;
    Map<Image *, int> source_map;

    auto register_source_image = [&](Image *ima) -> int {
      if (ima == nullptr || ima->type == IMA_TYPE_R_RESULT ||
          ELEM(ima->source, IMA_SRC_VIEWER, IMA_SRC_TILED) || BKE_image_is_multiview(ima))
      {
        return -1;
      }
      if (const int *existing = source_map.lookup_ptr(ima)) {
        return *existing;
      }
      void *lock = nullptr;
      ImBuf *ibuf = BKE_image_acquire_ibuf(ima, nullptr, &lock);
      if (ibuf == nullptr || (!ibuf->byte_data() && !ibuf->float_data()) || ibuf->x <= 0 ||
          ibuf->y <= 0)
      {
        BKE_image_release_ibuf(ima, ibuf, lock);
        return -1;
      }
      ScopedImBuf dup(IMB_dupImBuf(ibuf));
      BKE_image_release_ibuf(ima, ibuf, lock);
      if (!dup) {
        return -1;
      }
      const int idx = int(shared_sources.size());
      shared_sources.append(std::move(dup));
      source_map.add_new(ima, idx);
      return idx;
    };

    /* Phase 1 (Main thread, GIL held): parse job specs and acquire zero-copy ImBuf snapshots. */
    for (Py_ssize_t i = 0; i < num_jobs; ++i) {
      PyObject *item = PySequence_Fast_GET_ITEM(jobs_seq, i);
      if (!PyTuple_Check(item) || PyTuple_GET_SIZE(item) < 2) {
        continue;
      }
      const long kind_raw = PyLong_AsLong(PyTuple_GET_ITEM(item, 0));
      if (kind_raw == -1 && PyErr_Occurred()) {
        Py_DECREF(jobs_seq);
        return nullptr;
      }

      EncodeJob &job = jobs[i];

      if (kind_raw == 0) {
        /* Happy path: (0, bpy_image, file_format, quality, passthrough_path_or_None) */
        if (PyTuple_GET_SIZE(item) != 5) {
          continue;
        }
        PyObject *py_img = PyTuple_GET_ITEM(item, 1);
        const char *fmt_str = PyUnicode_AsUTF8(PyTuple_GET_ITEM(item, 2));
        const long quality = PyLong_AsLong(PyTuple_GET_ITEM(item, 3));
        PyObject *py_pass = PyTuple_GET_ITEM(item, 4);
        if (fmt_str == nullptr || (quality == -1 && PyErr_Occurred())) {
          Py_DECREF(jobs_seq);
          return nullptr;
        }

        const char *pass_str = nullptr;
        if (py_pass != Py_None) {
          pass_str = PyUnicode_AsUTF8(py_pass);
          if (pass_str == nullptr) {
            Py_DECREF(jobs_seq);
            return nullptr;
          }
          if (pass_str[0] != '\0' && peek_file_matches_magic(pass_str, fmt_str)) {
            job.kind = JobKind::PassthroughFile;
            job.passthrough_path = pass_str;
            job.passthrough_format = fmt_str;
            job.valid = true;
            continue;
          }
        }

        char target_imtype = R_IMF_IMTYPE_PNG;
        if (!parse_file_format(fmt_str, target_imtype)) {
          continue;
        }

        Image *ima = extract_validated_image_ptr(py_img, error_set);
        if (error_set) {
          Py_DECREF(jobs_seq);
          return nullptr;
        }
        if (ima == nullptr || ima->type == IMA_TYPE_R_RESULT ||
            ELEM(ima->source, IMA_SRC_VIEWER, IMA_SRC_TILED) || BKE_image_is_multiview(ima))
        {
          continue;
        }

        void *lock = nullptr;
        ImBuf *src_ibuf = BKE_image_acquire_ibuf(ima, nullptr, &lock);
        if (src_ibuf == nullptr || (!src_ibuf->byte_data() && !src_ibuf->float_data()) ||
            src_ibuf->x <= 0 || src_ibuf->y <= 0)
        {
          BKE_image_release_ibuf(ima, src_ibuf, lock);
          continue;
        }
        ScopedImBuf dup(IMB_dupImBuf(src_ibuf));
        BKE_image_release_ibuf(ima, src_ibuf, lock);
        if (!dup) {
          continue;
        }

        /* Apply target format just as `tmp_image.file_format = file_format` does. */
        ImbFormatOptions foptions;
        const eImbFileType target_ftype = BKE_imtype_to_ftype(target_imtype, &foptions);
        dup->ftype = target_ftype;
        dup->foptions = foptions;

        init_save_format_for_ibuf(job.im_format,
                                  dup.get(),
                                  scene,
                                  target_imtype,
                                  int(quality),
                                  ima->colorspace_settings.name,
                                  ima->source == IMA_SRC_GENERATED);
        job.has_im_format = true;
        job.target_imtype = target_imtype;
        if (target_imtype == R_IMF_IMTYPE_JPEG90 && ima->source == IMA_SRC_FILE &&
            !(dup->userflags & IB_BITMAPDIRTY) && dup->metadata() == nullptr &&
            pass_str != nullptr && pass_str[0] != '\0')
        {
          job.metadata_source_path = pass_str;
        }
        job.happy_ibuf = std::move(dup);
        job.kind = JobKind::Happy;
        job.valid = true;
      }
      else if (kind_raw == 1) {
        /* Unhappy path: (1, width, height, has_alpha, file_format, quality, fills_4tuple) */
        if (PyTuple_GET_SIZE(item) != 7) {
          continue;
        }
        const long width = PyLong_AsLong(PyTuple_GET_ITEM(item, 1));
        const long height = PyLong_AsLong(PyTuple_GET_ITEM(item, 2));
        const int has_alpha = PyObject_IsTrue(PyTuple_GET_ITEM(item, 3));
        const char *fmt_str = PyUnicode_AsUTF8(PyTuple_GET_ITEM(item, 4));
        const long quality = PyLong_AsLong(PyTuple_GET_ITEM(item, 5));
        PyObject *py_fills = PyTuple_GET_ITEM(item, 6);
        if (fmt_str == nullptr || has_alpha == -1 ||
            ((width == -1 || height == -1 || quality == -1) && PyErr_Occurred()))
        {
          Py_DECREF(jobs_seq);
          return nullptr;
        }
        if (width <= 0 || height <= 0 || !PyTuple_Check(py_fills) ||
            PyTuple_GET_SIZE(py_fills) != 4)
        {
          continue;
        }

        char target_imtype = R_IMF_IMTYPE_PNG;
        if (!parse_file_format(fmt_str, target_imtype)) {
          continue;
        }

        bool fills_ok = true;
        for (int c = 0; c < 4; ++c) {
          PyObject *fitem = PyTuple_GET_ITEM(py_fills, c);
          if (!PyTuple_Check(fitem) || PyTuple_GET_SIZE(fitem) < 1) {
            fills_ok = false;
            break;
          }
          const long fkind = PyLong_AsLong(PyTuple_GET_ITEM(fitem, 0));
          if (fkind == -1 && PyErr_Occurred()) {
            Py_DECREF(jobs_seq);
            return nullptr;
          }
          if (fkind == 0) {
            job.fills[c].kind = FillKind::White;
          }
          else if (fkind == 1 && PyTuple_GET_SIZE(fitem) == 2) {
            const double val = PyFloat_AsDouble(PyTuple_GET_ITEM(fitem, 1));
            if (val == -1.0 && PyErr_Occurred()) {
              Py_DECREF(jobs_seq);
              return nullptr;
            }
            job.fills[c].kind = FillKind::Const;
            job.fills[c].const_value = float(val);
          }
          else if (fkind == 2 && PyTuple_GET_SIZE(fitem) == 3) {
            Image *ima = extract_validated_image_ptr(PyTuple_GET_ITEM(fitem, 1), error_set);
            if (error_set) {
              Py_DECREF(jobs_seq);
              return nullptr;
            }
            const long src_chan = PyLong_AsLong(PyTuple_GET_ITEM(fitem, 2));
            if (src_chan == -1 && PyErr_Occurred()) {
              Py_DECREF(jobs_seq);
              return nullptr;
            }
            if (src_chan < 0 || src_chan > 3) {
              fills_ok = false;
              break;
            }
            const int src_idx = register_source_image(ima);
            if (src_idx < 0) {
              fills_ok = false;
              break;
            }
            job.fills[c].kind = FillKind::Image;
            job.fills[c].src_idx = src_idx;
            job.fills[c].src_chan = int(src_chan);
          }
          else if (fkind == 3 && PyTuple_GET_SIZE(fitem) == 3) {
            Image *ima = extract_validated_image_ptr(PyTuple_GET_ITEM(fitem, 1), error_set);
            if (error_set) {
              Py_DECREF(jobs_seq);
              return nullptr;
            }
            const int apply_alpha = PyObject_IsTrue(PyTuple_GET_ITEM(fitem, 2));
            if (apply_alpha == -1) {
              Py_DECREF(jobs_seq);
              return nullptr;
            }
            const int src_idx = register_source_image(ima);
            if (src_idx < 0) {
              fills_ok = false;
              break;
            }
            job.fills[c].kind = FillKind::Rgb2Bw;
            job.fills[c].src_idx = src_idx;
            job.fills[c].apply_alpha = (apply_alpha != 0);
          }
          else {
            fills_ok = false;
            break;
          }
        }
        if (!fills_ok) {
          continue;
        }

        init_save_format_for_new_byte_image(
            job.im_format, scene, target_imtype, has_alpha != 0, int(quality));
        job.has_im_format = true;
        job.target_imtype = target_imtype;
        job.width = int(width);
        job.height = int(height);
        job.has_alpha = (has_alpha != 0);
        job.kind = JobKind::Unhappy;
        job.valid = true;
      }
      else if (kind_raw == 2) {
        /* Numpy path: (2, buffer_obj, width, height, has_alpha, file_format, quality) */
        if (PyTuple_GET_SIZE(item) != 7) {
          continue;
        }
        PyObject *py_buf = PyTuple_GET_ITEM(item, 1);
        const long width = PyLong_AsLong(PyTuple_GET_ITEM(item, 2));
        const long height = PyLong_AsLong(PyTuple_GET_ITEM(item, 3));
        const int has_alpha = PyObject_IsTrue(PyTuple_GET_ITEM(item, 4));
        const char *fmt_str = PyUnicode_AsUTF8(PyTuple_GET_ITEM(item, 5));
        const long quality = PyLong_AsLong(PyTuple_GET_ITEM(item, 6));
        if (fmt_str == nullptr || has_alpha == -1 ||
            ((width == -1 || height == -1 || quality == -1) && PyErr_Occurred()))
        {
          Py_DECREF(jobs_seq);
          return nullptr;
        }
        char target_imtype = R_IMF_IMTYPE_PNG;
        if (width <= 0 || height <= 0 || !parse_file_format(fmt_str, target_imtype)) {
          continue;
        }
        if (PyObject_GetBuffer(py_buf, &job.py_buffer, PyBUF_SIMPLE) != 0) {
          PyErr_Clear();
          continue;
        }
        job.has_py_buffer = true;
        init_save_format_for_new_byte_image(
            job.im_format, scene, target_imtype, has_alpha != 0, int(quality));
        job.has_im_format = true;
        job.target_imtype = target_imtype;
        job.width = int(width);
        job.height = int(height);
        job.has_alpha = (has_alpha != 0);
        job.kind = JobKind::Numpy;
        job.valid = true;
      }
      else if (kind_raw == 3) {
        /* File passthrough: (3, filepath, expected_format) */
        if (PyTuple_GET_SIZE(item) != 3) {
          continue;
        }
        const char *pass_str = PyUnicode_AsUTF8(PyTuple_GET_ITEM(item, 1));
        const char *fmt_str = PyUnicode_AsUTF8(PyTuple_GET_ITEM(item, 2));
        if (pass_str == nullptr || fmt_str == nullptr) {
          Py_DECREF(jobs_seq);
          return nullptr;
        }
        job.kind = JobKind::PassthroughFile;
        job.passthrough_path = pass_str;
        job.passthrough_format = fmt_str;
        job.valid = true;
      }
    }

    Py_DECREF(jobs_seq);
    jobs_seq = nullptr;

    /* Phase 2 (Worker threads, GIL released): run all independent image packs & encodes in
     * parallel across CPU cores. */
    const Span<ScopedImBuf> sources_span = shared_sources.as_span();
    Py_BEGIN_ALLOW_THREADS
    threading::parallel_for(IndexRange(num_jobs), 1, [&](const IndexRange range) {
      for (const int64_t idx : range) {
        EncodeJob &job = jobs[idx];
        if (!job.valid) {
          continue;
        }
        switch (job.kind) {
          case JobKind::PassthroughFile:
            job.ok = read_file_matching_magic(
                job.passthrough_path, job.passthrough_format, job.encoded);
            break;
          case JobKind::Happy: {
            ImBuf *work = job.happy_ibuf.get();
            if (work != nullptr) {
              if (!job.metadata_source_path.empty()) {
                /* Match `make_temp_image_copy`'s fresh file load metadata (header-only test read)
                 * when converting a freshly saved FILE image to JPEG. */
                ScopedImBuf meta_ibuf(IMB_load_image_from_filepath(
                    job.metadata_source_path.c_str(), ImBufFlags::Test | ImBufFlags::Metadata));
                if (meta_ibuf) {
                  if (meta_ibuf->metadata() != nullptr) {
                    work->metadata_ptr = meta_ibuf->metadata_ptr;
                    work->metadata_sharing_info = meta_ibuf->metadata_sharing_info;
                    work->flags |= ImBufFlags::Metadata;
                  }
                  if (meta_ibuf->ppm[0] > 0.0 && meta_ibuf->ppm[1] > 0.0) {
                    work->ppm[0] = meta_ibuf->ppm[0];
                    work->ppm[1] = meta_ibuf->ppm[1];
                  }
                }
              }
              if (work->float_data() != nullptr && work->byte_data() != nullptr) {
                /* Match `make_temp_image_copy`'s `tmp_image.update()`. */
                work->byte_data_for_write();
                IMB_byte_from_float(work);
              }
              job.encoded = encode_imbuf_matching_save(work, job.im_format);
              job.ok = !job.encoded.is_empty();
            }
            break;
          }
          case JobKind::Unhappy:
            job.ok = run_unhappy_job(job, sources_span);
            break;
          case JobKind::Numpy:
            job.ok = run_numpy_job(job);
            break;
          case JobKind::Unsupported:
            break;
        }
      }
    });
    Py_END_ALLOW_THREADS

    /* Phase 3 (Main thread, GIL held): return a Python list of `bytes` or `None` (fallback). */
    PyObject *result_list = PyList_New(num_jobs);
    if (result_list == nullptr) {
      return nullptr;
    }
    for (Py_ssize_t i = 0; i < num_jobs; ++i) {
      const EncodeJob &job = jobs[i];
      if (job.ok) {
        PyObject *py_bytes = PyBytes_FromStringAndSize(
            reinterpret_cast<const char *>(job.encoded.data()), Py_ssize_t(job.encoded.size()));
        if (py_bytes == nullptr) {
          Py_DECREF(result_list);
          return nullptr;
        }
        PyList_SET_ITEM(result_list, i, py_bytes);
      }
      else {
        Py_INCREF(Py_None);
        PyList_SET_ITEM(result_list, i, Py_None);
      }
    }
    return result_list;
  }
  catch (const std::bad_alloc &) {
    Py_XDECREF(jobs_seq);
    PyErr_NoMemory();
    return nullptr;
  }
  catch (...) {
    Py_XDECREF(jobs_seq);
    Py_RETURN_NONE;
  }
}

}  // namespace blender
