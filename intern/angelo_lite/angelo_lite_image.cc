/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "angelo_lite_image.hh"

#include "angelo_gltf_core.hh"

#include <algorithm>
#include <cmath>
#include <csetjmp>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <limits>

#include <jpeglib.h>
#include <png.h>
#include <webp/decode.h>

namespace angelo::lite {

namespace {

/* -------------------------------------------------------------------- */
/* PNG decode                                                            */

struct PngMemReader {
  const uint8_t *data;
  size_t size;
  size_t pos;
};

static void png_read_mem(png_structp png_ptr, png_bytep out, png_size_t len)
{
  auto *r = static_cast<PngMemReader *>(png_get_io_ptr(png_ptr));
  if (len > r->size - r->pos) {
    png_error(png_ptr, "truncated PNG");
  }
  std::memcpy(out, r->data + r->pos, len);
  r->pos += len;
}

/* Inner PNG decode helper: holds ZERO non-trivial C++ local objects across setjmp/longjmp. */
static bool decode_png_impl(png_structp png_ptr,
                            png_infop info_ptr,
                            const uint8_t *data,
                            size_t size,
                            int max_side,
                            ImageRGBA &tmp,
                            std::vector<uint8_t> &row_buf,
                            std::vector<uint64_t> &band_acc,
                            std::vector<int> &x0_map,
                            std::vector<int> &x1_map,
                            std::vector<png_bytep> &rows,
                            const char **err_msg)
{
  if (setjmp(png_jmpbuf(png_ptr))) {
    *err_msg = "corrupt PNG stream";
    return false;
  }

  PngMemReader reader{data, size, 0};
  png_set_read_fn(png_ptr, &reader, png_read_mem);
  png_read_info(png_ptr, info_ptr);

  png_uint_32 w = png_get_image_width(png_ptr, info_ptr);
  png_uint_32 h = png_get_image_height(png_ptr, info_ptr);
  int bit_depth = png_get_bit_depth(png_ptr, info_ptr);
  int color_type = png_get_color_type(png_ptr, info_ptr);

  if (w == 0 || h == 0 || w > 16384 || h > 16384 || uint64_t(w) * uint64_t(h) > 67108864ULL) {
    *err_msg = "PNG dimensions out of range";
    return false;
  }

  bool has_alpha = (color_type & PNG_COLOR_MASK_ALPHA) != 0 ||
                   png_get_valid(png_ptr, info_ptr, PNG_INFO_tRNS) != 0;

  if (bit_depth == 16) png_set_strip_16(png_ptr);
  if (color_type == PNG_COLOR_TYPE_PALETTE) png_set_palette_to_rgb(png_ptr);
  if (color_type == PNG_COLOR_TYPE_GRAY && bit_depth < 8) png_set_expand_gray_1_2_4_to_8(png_ptr);
  if (png_get_valid(png_ptr, info_ptr, PNG_INFO_tRNS)) png_set_tRNS_to_alpha(png_ptr);
  if (color_type == PNG_COLOR_TYPE_RGB || color_type == PNG_COLOR_TYPE_GRAY ||
      color_type == PNG_COLOR_TYPE_PALETTE)
  {
    png_set_filler(png_ptr, 0xFF, PNG_FILLER_AFTER);
  }
  if (color_type == PNG_COLOR_TYPE_GRAY || color_type == PNG_COLOR_TYPE_GRAY_ALPHA) {
    png_set_gray_to_rgb(png_ptr);
  }
  int passes = png_set_interlace_handling(png_ptr);
  png_read_update_info(png_ptr, info_ptr);

  if (png_get_rowbytes(png_ptr, info_ptr) != size_t(w) * 4) {
    *err_msg = "unexpected PNG RGBA row stride";
    return false;
  }

  /* Stream box-downsample huge non-interlaced PNGs row-by-row into a reusable band accumulator
   * (reads every pixel with alpha-weighted RGB averaging in O(w + dw) scratch memory). */
  if (passes == 1 && max_side > 0 && (int(w) > max_side || int(h) > max_side)) {
    int dw = int(w);
    int dh = int(h);
    if (dw >= dh) {
      dh = std::max(1, int(std::lround(double(dh) * max_side / double(dw))));
      dw = max_side;
    }
    else {
      dw = std::max(1, int(std::lround(double(dw) * max_side / double(dh))));
      dh = max_side;
    }
    dw = std::min(dw, int(w));
    dh = std::min(dh, int(h));
    tmp.w = dw;
    tmp.h = dh;
    tmp.has_alpha = has_alpha;
    tmp.px.resize(size_t(dw) * size_t(dh) * 4);
    row_buf.resize(size_t(w) * 4);
    band_acc.resize(size_t(dw) * 8);
    x0_map.resize(size_t(dw));
    x1_map.resize(size_t(dw));
    for (int dx = 0; dx < dw; ++dx) {
      int sx0 = int((uint64_t(dx) * w) / uint64_t(dw));
      int sx1 = int((uint64_t(dx + 1) * w) / uint64_t(dw));
      x0_map[size_t(dx)] = sx0;
      x1_map[size_t(dx)] = std::min(int(w), std::max(sx0 + 1, sx1));
    }
    for (int dy = 0; dy < dh; ++dy) {
      png_uint_32 y0 = png_uint_32((uint64_t(dy) * h) / uint64_t(dh));
      png_uint_32 y1 = png_uint_32((uint64_t(dy + 1) * h) / uint64_t(dh));
      if (y1 <= y0) y1 = std::min(h, y0 + 1);
      std::fill(band_acc.begin(), band_acc.end(), 0ULL);
      for (png_uint_32 y = y0; y < y1; ++y) {
        png_read_row(png_ptr, row_buf.data(), nullptr);
        for (int dx = 0; dx < dw; ++dx) {
          uint64_t *acc = band_acc.data() + size_t(dx) * 8;
          int sx0 = x0_map[size_t(dx)];
          int sx1 = x1_map[size_t(dx)];
          for (int sx = sx0; sx < sx1; ++sx) {
            const uint8_t *p = row_buf.data() + size_t(sx) * 4;
            uint64_t a = p[3];
            acc[0] += uint64_t(p[0]) * a;
            acc[1] += uint64_t(p[1]) * a;
            acc[2] += uint64_t(p[2]) * a;
            acc[3] += a;
            acc[4] += p[0];
            acc[5] += p[1];
            acc[6] += p[2];
            acc[7] += 1;
          }
        }
      }
      uint8_t *dst_row = tmp.px.data() + size_t(dy) * size_t(dw) * 4;
      for (int dx = 0; dx < dw; ++dx) {
        const uint64_t *acc = band_acc.data() + size_t(dx) * 8;
        uint8_t *dp = dst_row + size_t(dx) * 4;
        uint64_t cnt = acc[7];
        uint64_t sa = acc[3];
        if (cnt == 0) {
          dp[0] = dp[1] = dp[2] = dp[3] = 0;
        }
        else if (has_alpha && sa > 0) {
          dp[0] = uint8_t((acc[0] + sa / 2) / sa);
          dp[1] = uint8_t((acc[1] + sa / 2) / sa);
          dp[2] = uint8_t((acc[2] + sa / 2) / sa);
          dp[3] = uint8_t((sa + cnt / 2) / cnt);
        }
        else {
          dp[0] = uint8_t((acc[4] + cnt / 2) / cnt);
          dp[1] = uint8_t((acc[5] + cnt / 2) / cnt);
          dp[2] = uint8_t((acc[6] + cnt / 2) / cnt);
          dp[3] = uint8_t((sa + cnt / 2) / cnt);
        }
      }
    }
    return true;
  }

  tmp.w = int(w);
  tmp.h = int(h);
  tmp.has_alpha = has_alpha;
  tmp.px.resize(size_t(w) * size_t(h) * 4);
  rows.resize(h);
  for (png_uint_32 y = 0; y < h; ++y) {
    rows[y] = tmp.px.data() + size_t(y) * size_t(w) * 4;
  }
  png_read_image(png_ptr, rows.data());
  png_read_end(png_ptr, nullptr);
  return true;
}

static bool decode_png(const uint8_t *data, size_t size, ImageRGBA &out, std::string &err, int max_side = 0)
{
  if (size < 8 || png_sig_cmp(data, 0, 8) != 0) {
    err = "not a PNG";
    return false;
  }
  png_structp png_ptr = png_create_read_struct(PNG_LIBPNG_VER_STRING, nullptr, nullptr, nullptr);
  if (!png_ptr) {
    err = "png_create_read_struct failed";
    return false;
  }
  png_infop info_ptr = png_create_info_struct(png_ptr);
  if (!info_ptr) {
    png_destroy_read_struct(&png_ptr, nullptr, nullptr);
    err = "png_create_info_struct failed";
    return false;
  }

  ImageRGBA tmp;
  std::vector<uint8_t> row_buf;
  std::vector<uint64_t> band_acc;
  std::vector<int> x0_map;
  std::vector<int> x1_map;
  std::vector<png_bytep> rows;
  const char *err_msg = nullptr;
  bool ok = decode_png_impl(
      png_ptr, info_ptr, data, size, max_side, tmp, row_buf, band_acc, x0_map, x1_map, rows, &err_msg);
  png_destroy_read_struct(&png_ptr, &info_ptr, nullptr);
  if (!ok) {
    err = err_msg ? err_msg : "corrupt PNG stream";
    return false;
  }
  out = std::move(tmp);
  return true;
}

/* -------------------------------------------------------------------- */
/* JPEG decode                                                           */

struct JpegErrMgr {
  jpeg_error_mgr pub;
  jmp_buf jmp;
};

static void jpeg_err_exit(j_common_ptr cinfo)
{
  auto *em = reinterpret_cast<JpegErrMgr *>(cinfo->err);
  longjmp(em->jmp, 1);
}

static void jpeg_output_noop(j_common_ptr /*cinfo*/) {}

/* Inner JPEG decode helper: holds ZERO non-trivial C++ local objects across setjmp/longjmp. */
static bool decode_jpeg_impl(const uint8_t *data,
                             unsigned long size,
                             int max_side,
                             ImageRGBA &tmp,
                             std::vector<uint8_t> &row,
                             const char **err_msg)
{
  jpeg_decompress_struct cinfo{};
  JpegErrMgr jerr{};
  cinfo.err = jpeg_std_error(&jerr.pub);
  jerr.pub.error_exit = jpeg_err_exit;
  jerr.pub.output_message = jpeg_output_noop;
  if (setjmp(jerr.jmp)) {
    jpeg_destroy_decompress(&cinfo);
    *err_msg = "corrupt JPEG stream";
    return false;
  }
  jpeg_create_decompress(&cinfo);
  jpeg_mem_src(&cinfo, data, size);
  jpeg_read_header(&cinfo, TRUE);

  if (cinfo.jpeg_color_space == JCS_CMYK || cinfo.jpeg_color_space == JCS_YCCK) {
    jpeg_destroy_decompress(&cinfo);
    *err_msg = "CMYK JPEG is not supported";
    return false;
  }
  if (cinfo.image_width == 0 || cinfo.image_height == 0 ||
      cinfo.image_width > 65536 || cinfo.image_height > 65536)
  {
    jpeg_destroy_decompress(&cinfo);
    *err_msg = "JPEG dimensions out of range";
    return false;
  }

  /* Fast DCT downscaling when max_side cap is requested! */
  if (max_side > 0) {
    uint64_t longest = std::max(uint64_t(cinfo.image_width), uint64_t(cinfo.image_height));
    uint64_t ms = uint64_t(max_side);
    if (longest >= ms * 8) {
      cinfo.scale_num = 1; cinfo.scale_denom = 8;
    }
    else if (longest >= ms * 4) {
      cinfo.scale_num = 1; cinfo.scale_denom = 4;
    }
    else if (longest >= ms * 2) {
      cinfo.scale_num = 1; cinfo.scale_denom = 2;
    }
  }
  cinfo.out_color_space = JCS_RGB;
  /* Validate scaled dimensions BEFORE jpeg_start_decompress allocates internal buffers. */
  jpeg_calc_output_dimensions(&cinfo);
  if (cinfo.output_width == 0 || cinfo.output_height == 0 ||
      cinfo.output_width > 16384 || cinfo.output_height > 16384 ||
      uint64_t(cinfo.output_width) * uint64_t(cinfo.output_height) > 67108864ULL)
  {
    jpeg_destroy_decompress(&cinfo);
    *err_msg = "JPEG dimensions out of range";
    return false;
  }

  jpeg_start_decompress(&cinfo);

  int w = int(cinfo.output_width);
  int h = int(cinfo.output_height);
  tmp.w = w;
  tmp.h = h;
  tmp.has_alpha = false;
  tmp.px.resize(size_t(w) * size_t(h) * 4);
  row.resize(size_t(w) * 3);
  while (cinfo.output_scanline < cinfo.output_height) {
    int y = int(cinfo.output_scanline);
    JSAMPROW ptr = row.data();
    jpeg_read_scanlines(&cinfo, &ptr, 1);
    uint8_t *dst = tmp.px.data() + size_t(y) * size_t(w) * 4;
    for (int x = 0; x < w; ++x) {
      dst[x * 4 + 0] = row[size_t(x) * 3 + 0];
      dst[x * 4 + 1] = row[size_t(x) * 3 + 1];
      dst[x * 4 + 2] = row[size_t(x) * 3 + 2];
      dst[x * 4 + 3] = 255;
    }
  }
  jpeg_finish_decompress(&cinfo);
  jpeg_destroy_decompress(&cinfo);
  return true;
}

static bool decode_jpeg(const uint8_t *data, size_t size, ImageRGBA &out, std::string &err, int max_side)
{
  if (size > size_t(std::numeric_limits<unsigned long>::max())) {
    err = "JPEG buffer too large";
    return false;
  }
  ImageRGBA tmp;
  std::vector<uint8_t> row;
  const char *err_msg = nullptr;
  if (!decode_jpeg_impl(data, static_cast<unsigned long>(size), max_side, tmp, row, &err_msg)) {
    err = err_msg ? err_msg : "corrupt JPEG stream";
    return false;
  }
  out = std::move(tmp);
  return true;
}

/* -------------------------------------------------------------------- */
/* WebP decode                                                           */

static bool decode_webp(const uint8_t *data, size_t size, ImageRGBA &out, std::string &err, int max_side)
{
  WebPBitstreamFeatures feat{};
  if (WebPGetFeatures(data, size, &feat) != VP8_STATUS_OK) {
    err = "corrupt WebP stream";
    return false;
  }
  if (feat.width <= 0 || feat.height <= 0 || feat.width > 16384 || feat.height > 16384 ||
      uint64_t(feat.width) * uint64_t(feat.height) > 67108864ULL)
  {
    err = "WebP dimensions out of range";
    return false;
  }
  WebPDecoderConfig cfg;
  if (!WebPInitDecoderConfig(&cfg)) {
    err = "WebPInitDecoderConfig failed";
    return false;
  }
  int dw = feat.width;
  int dh = feat.height;
  if (max_side > 0 && std::max(dw, dh) > max_side) {
    if (dw >= dh) {
      dh = std::max(1, int(std::lround(double(dh) * max_side / double(dw))));
      dw = max_side;
    }
    else {
      dw = std::max(1, int(std::lround(double(dw) * max_side / double(dh))));
      dh = max_side;
    }
    cfg.options.use_scaling = 1;
    cfg.options.scaled_width = dw;
    cfg.options.scaled_height = dh;
  }
  cfg.output.colorspace = MODE_RGBA;
  ImageRGBA tmp;
  tmp.w = dw;
  tmp.h = dh;
  tmp.has_alpha = (feat.has_alpha != 0);
  tmp.px.resize(size_t(dw) * size_t(dh) * 4);
  cfg.output.u.RGBA.rgba = tmp.px.data();
  cfg.output.u.RGBA.stride = dw * 4;
  cfg.output.u.RGBA.size = tmp.px.size();
  cfg.output.is_external_memory = 1;

  VP8StatusCode st = WebPDecode(data, size, &cfg);
  WebPFreeDecBuffer(&cfg.output);
  if (st != VP8_STATUS_OK) {
    err = "WebPDecode failed";
    return false;
  }
  out = std::move(tmp);
  return true;
}

/* -------------------------------------------------------------------- */
/* PNG & JPEG encode helpers                                             */

static void png_write_vec(png_structp png_ptr, png_bytep data, png_size_t len)
{
  auto *vec = static_cast<std::vector<uint8_t> *>(png_get_io_ptr(png_ptr));
  try {
    vec->insert(vec->end(), data, data + len);
  }
  catch (...) {
    png_error(png_ptr, "out of memory");
  }
}

static void png_flush_noop(png_structp /*png_ptr*/) {}

/* Inner PNG encode helper: holds ZERO non-trivial C++ local objects across setjmp/longjmp. */
static bool encode_png_impl(png_structp png_ptr,
                            png_infop info_ptr,
                            const ImageRGBA &img,
                            bool write_rgba,
                            std::vector<uint8_t> &out,
                            std::vector<uint8_t> &rgb_row)
{
  if (setjmp(png_jmpbuf(png_ptr))) {
    return false;
  }
  png_set_write_fn(png_ptr, &out, png_write_vec, png_flush_noop);
  png_set_compression_level(png_ptr, 3);
  png_set_IHDR(png_ptr,
               info_ptr,
               png_uint_32(img.w),
               png_uint_32(img.h),
               8,
               write_rgba ? PNG_COLOR_TYPE_RGBA : PNG_COLOR_TYPE_RGB,
               PNG_INTERLACE_NONE,
               PNG_COMPRESSION_TYPE_DEFAULT,
               PNG_FILTER_TYPE_DEFAULT);
  png_write_info(png_ptr, info_ptr);

  if (write_rgba) {
    for (int y = 0; y < img.h; ++y) {
      png_write_row(png_ptr, const_cast<png_bytep>(img.px.data() + size_t(y) * size_t(img.w) * 4));
    }
  }
  else {
    rgb_row.resize(size_t(img.w) * 3);
    for (int y = 0; y < img.h; ++y) {
      const uint8_t *src = img.px.data() + size_t(y) * size_t(img.w) * 4;
      for (int x = 0; x < img.w; ++x) {
        rgb_row[size_t(x) * 3 + 0] = src[size_t(x) * 4 + 0];
        rgb_row[size_t(x) * 3 + 1] = src[size_t(x) * 4 + 1];
        rgb_row[size_t(x) * 3 + 2] = src[size_t(x) * 4 + 2];
      }
      png_write_row(png_ptr, rgb_row.data());
    }
  }
  png_write_end(png_ptr, nullptr);
  return true;
}

/* Inner JPEG encode helper: holds ZERO non-trivial C++ local objects across setjmp/longjmp. */
static bool encode_jpeg_impl(const ImageRGBA &img,
                             int quality,
                             std::vector<uint8_t> &rgb_row,
                             unsigned char **mem_buf,
                             unsigned long *mem_size)
{
  jpeg_compress_struct cinfo{};
  JpegErrMgr jerr{};
  cinfo.err = jpeg_std_error(&jerr.pub);
  jerr.pub.error_exit = jpeg_err_exit;
  jerr.pub.output_message = jpeg_output_noop;
  if (setjmp(jerr.jmp)) {
    jpeg_destroy_compress(&cinfo);
    return false;
  }
  jpeg_create_compress(&cinfo);
  jpeg_mem_dest(&cinfo, mem_buf, mem_size);
  cinfo.image_width = JDIMENSION(img.w);
  cinfo.image_height = JDIMENSION(img.h);
  cinfo.input_components = 3;
  cinfo.in_color_space = JCS_RGB;
  jpeg_set_defaults(&cinfo);
  jpeg_set_quality(&cinfo, quality, TRUE);
  jpeg_start_compress(&cinfo, TRUE);

  rgb_row.resize(size_t(img.w) * 3);
  while (cinfo.next_scanline < cinfo.image_height) {
    const uint8_t *src = img.px.data() + size_t(cinfo.next_scanline) * size_t(img.w) * 4;
    for (int x = 0; x < img.w; ++x) {
      rgb_row[size_t(x) * 3 + 0] = src[size_t(x) * 4 + 0];
      rgb_row[size_t(x) * 3 + 1] = src[size_t(x) * 4 + 1];
      rgb_row[size_t(x) * 3 + 2] = src[size_t(x) * 4 + 2];
    }
    JSAMPROW row_ptr = rgb_row.data();
    jpeg_write_scanlines(&cinfo, &row_ptr, 1);
  }
  jpeg_finish_compress(&cinfo);
  jpeg_destroy_compress(&cinfo);
  return true;
}

}  // namespace

/* -------------------------------------------------------------------- */
/* Public image API                                                      */

ImageRGBA resize_image(const ImageRGBA &src, int dst_w, int dst_h, std::string_view filter)
{
  ImageRGBA out{};
  if (src.empty() || dst_w <= 0 || dst_h <= 0) return out;
  if (src.w == dst_w && src.h == dst_h) return src;
  out.w = dst_w;
  out.h = dst_h;
  out.has_alpha = src.has_alpha;
  out.px.resize(size_t(dst_w) * size_t(dst_h) * 4);

  if (filter == "nearest") {
    for (int y = 0; y < dst_h; ++y) {
      int sy = int((int64_t(y) * src.h) / dst_h);
      const uint8_t *srow = src.px.data() + size_t(sy) * size_t(src.w) * 4;
      uint8_t *drow = out.px.data() + size_t(y) * size_t(dst_w) * 4;
      for (int x = 0; x < dst_w; ++x) {
        int sx = int((int64_t(x) * src.w) / dst_w);
        std::memcpy(drow + size_t(x) * 4, srow + size_t(sx) * 4, 4);
      }
    }
    return out;
  }

  if (filter == "box" && dst_w <= src.w && dst_h <= src.h) {
    /* Area / box filter with alpha weighting for clean edges on transparent textures. */
    const double sx_scale = double(src.w) / double(dst_w);
    const double sy_scale = double(src.h) / double(dst_h);
    const bool weight_alpha = src.has_alpha;
    for (int y = 0; y < dst_h; ++y) {
      int y0 = int(std::floor(y * sy_scale));
      int y1 = std::min(src.h, std::max(y0 + 1, int(std::ceil((y + 1) * sy_scale))));
      uint8_t *drow = out.px.data() + size_t(y) * size_t(dst_w) * 4;
      for (int x = 0; x < dst_w; ++x) {
        int x0 = int(std::floor(x * sx_scale));
        int x1 = std::min(src.w, std::max(x0 + 1, int(std::ceil((x + 1) * sx_scale))));
        uint64_t sr = 0, sg = 0, sb = 0, sa = 0;
        uint64_t ur = 0, ug = 0, ub = 0;
        uint64_t cnt = 0;
        for (int sy = y0; sy < y1; ++sy) {
          const uint8_t *srow = src.px.data() + size_t(sy) * size_t(src.w) * 4;
          for (int sx = x0; sx < x1; ++sx) {
            const uint8_t *p = srow + size_t(sx) * 4;
            uint64_t a = p[3];
            sr += uint64_t(p[0]) * a;
            sg += uint64_t(p[1]) * a;
            sb += uint64_t(p[2]) * a;
            sa += a;
            ur += p[0]; ug += p[1]; ub += p[2];
            cnt++;
          }
        }
        uint8_t *dp = drow + size_t(x) * 4;
        if (weight_alpha && sa > 0) {
          dp[0] = uint8_t((sr + sa / 2) / sa);
          dp[1] = uint8_t((sg + sa / 2) / sa);
          dp[2] = uint8_t((sb + sa / 2) / sa);
        }
        else {
          dp[0] = uint8_t((ur + cnt / 2) / cnt);
          dp[1] = uint8_t((ug + cnt / 2) / cnt);
          dp[2] = uint8_t((ub + cnt / 2) / cnt);
        }
        dp[3] = uint8_t((sa + cnt / 2) / cnt);
      }
    }
    return out;
  }

  /* Bilinear */
  for (int y = 0; y < dst_h; ++y) {
    float fy = (float(y) + 0.5f) * float(src.h) / float(dst_h) - 0.5f;
    int y0 = std::clamp(int(std::floor(fy)), 0, src.h - 1);
    int y1 = std::min(y0 + 1, src.h - 1);
    float wy = std::clamp(fy - float(y0), 0.0f, 1.0f);
    uint8_t *drow = out.px.data() + size_t(y) * size_t(dst_w) * 4;
    for (int x = 0; x < dst_w; ++x) {
      float fx = (float(x) + 0.5f) * float(src.w) / float(dst_w) - 0.5f;
      int x0 = std::clamp(int(std::floor(fx)), 0, src.w - 1);
      int x1 = std::min(x0 + 1, src.w - 1);
      float wx = std::clamp(fx - float(x0), 0.0f, 1.0f);
      const uint8_t *p00 = src.px.data() + (size_t(y0) * size_t(src.w) + size_t(x0)) * 4;
      const uint8_t *p10 = src.px.data() + (size_t(y0) * size_t(src.w) + size_t(x1)) * 4;
      const uint8_t *p01 = src.px.data() + (size_t(y1) * size_t(src.w) + size_t(x0)) * 4;
      const uint8_t *p11 = src.px.data() + (size_t(y1) * size_t(src.w) + size_t(x1)) * 4;
      uint8_t *dp = drow + size_t(x) * 4;
      for (int c = 0; c < 4; ++c) {
        float top = p00[c] * (1.0f - wx) + p10[c] * wx;
        float bot = p01[c] * (1.0f - wx) + p11[c] * wx;
        dp[c] = uint8_t(std::clamp(int(std::lround(top * (1.0f - wy) + bot * wy)), 0, 255));
      }
    }
  }
  return out;
}

bool decode_image(const uint8_t *data, size_t size, ImageRGBA &out, std::string &err, int max_side)
{
  if (data == nullptr || size < 12) {
    err = "image buffer too small";
    return false;
  }
  bool ok = false;
  if (data[0] == 0x89 && data[1] == 'P' && data[2] == 'N' && data[3] == 'G') {
    ok = decode_png(data, size, out, err, max_side);
  }
  else if (data[0] == 0xFF && data[1] == 0xD8) {
    ok = decode_jpeg(data, size, out, err, max_side);
  }
  else if (std::memcmp(data, "RIFF", 4) == 0 && std::memcmp(data + 8, "WEBP", 4) == 0) {
    ok = decode_webp(data, size, out, err, max_side);
  }
  else {
    err = "unsupported image format";
    return false;
  }
  if (!ok) return false;

  if (max_side > 0 && std::max(out.w, out.h) > max_side) {
    int dw = out.w;
    int dh = out.h;
    if (dw >= dh) {
      dh = std::max(1, int(std::lround(double(dh) * max_side / double(dw))));
      dw = max_side;
    }
    else {
      dw = std::max(1, int(std::lround(double(dw) * max_side / double(dh))));
      dh = max_side;
    }
    out = resize_image(out, dw, dh, "box");
  }
  return true;
}

bool load_image_file(const std::string &path, ImageRGBA &out, std::string &err, int max_side)
{
  std::ifstream ifs(angelo::gltf::path_from_utf8(path), std::ios::binary | std::ios::ate);
  if (!ifs) {
    err = "cannot open image: " + path;
    return false;
  }
  auto sz = ifs.tellg();
  if (sz <= 0 || uint64_t(sz) > 256ULL * 1024ULL * 1024ULL) {
    err = "empty or oversized image: " + path;
    return false;
  }
  std::vector<uint8_t> buf(static_cast<size_t>(sz));
  ifs.seekg(0, std::ios::beg);
  if (!ifs.read(reinterpret_cast<char *>(buf.data()), sz)) {
    err = "cannot read image: " + path;
    return false;
  }
  return decode_image(buf.data(), buf.size(), out, err, max_side);
}

bool encode_png_bytes(const ImageRGBA &img, std::vector<uint8_t> &out, std::string &err, bool force_rgba)
{
  out.clear();
  if (img.empty()) {
    err = "empty image";
    return false;
  }
  png_structp png_ptr = png_create_write_struct(PNG_LIBPNG_VER_STRING, nullptr, nullptr, nullptr);
  if (!png_ptr) {
    err = "png_create_write_struct failed";
    return false;
  }
  png_infop info_ptr = png_create_info_struct(png_ptr);
  if (!info_ptr) {
    png_destroy_write_struct(&png_ptr, nullptr);
    err = "png_create_info_struct failed";
    return false;
  }
  const bool write_rgba = force_rgba || img.has_alpha;
  std::vector<uint8_t> rgb_row;
  bool ok = encode_png_impl(png_ptr, info_ptr, img, write_rgba, out, rgb_row);
  png_destroy_write_struct(&png_ptr, &info_ptr);
  if (!ok) {
    out.clear();
    err = "PNG encode failed";
    return false;
  }
  return true;
}

bool write_png_file(const std::string &path, const ImageRGBA &img, std::string &err)
{
  std::vector<uint8_t> bytes;
  if (!encode_png_bytes(img, bytes, err, img.has_alpha)) return false;
  std::ofstream ofs(angelo::gltf::path_from_utf8(path), std::ios::binary);
  if (!ofs || !ofs.write(reinterpret_cast<const char *>(bytes.data()), std::streamsize(bytes.size()))) {
    err = "cannot write PNG: " + path;
    return false;
  }
  ofs.flush();
  if (!ofs) {
    err = "cannot flush PNG: " + path;
    return false;
  }
  return true;
}

bool encode_jpeg_bytes(const ImageRGBA &img, int quality, std::vector<uint8_t> &out, std::string &err)
{
  out.clear();
  if (img.empty()) {
    err = "empty image";
    return false;
  }
  int q = std::clamp(quality, 1, 100);
  std::vector<uint8_t> rgb_row;
  unsigned char *mem_buf = nullptr;
  unsigned long mem_size = 0;
  struct FreeGuard {
    unsigned char **ptr;
    ~FreeGuard()
    {
      if (*ptr) std::free(*ptr);
    }
  } guard{&mem_buf};

  if (!encode_jpeg_impl(img, q, rgb_row, &mem_buf, &mem_size) || mem_buf == nullptr || mem_size == 0) {
    err = "JPEG encode failed";
    return false;
  }
  out.assign(mem_buf, mem_buf + mem_size);
  return true;
}

ImageDiffResult diff_images(const ImageRGBA &a, const ImageRGBA &b, int threshold, bool build_vis)
{
  ImageDiffResult res{};
  if (a.empty() || b.empty()) {
    res.error = "empty image";
    return res;
  }
  if (a.w != b.w || a.h != b.h) {
    res.error = "image sizes differ: " + std::to_string(a.w) + "x" + std::to_string(a.h) + " vs " +
                std::to_string(b.w) + "x" + std::to_string(b.h);
    return res;
  }
  res.ok = true;
  res.w = a.w;
  res.h = a.h;
  res.total_pixels = uint64_t(a.w) * uint64_t(a.h);
  int min_x = a.w, min_y = a.h, max_x = -1, max_y = -1;
  uint64_t sum_err = 0;

  if (build_vis) {
    res.vis.w = a.w;
    res.vis.h = a.h;
    res.vis.has_alpha = false;
    res.vis.px.resize(size_t(a.w) * size_t(a.h) * 4);
  }

  const bool include_alpha = a.has_alpha || b.has_alpha;
  for (int y = 0; y < a.h; ++y) {
    for (int x = 0; x < a.w; ++x) {
      size_t idx = (size_t(y) * size_t(a.w) + size_t(x)) * 4;
      int dr = std::abs(int(a.px[idx + 0]) - int(b.px[idx + 0]));
      int dg = std::abs(int(a.px[idx + 1]) - int(b.px[idx + 1]));
      int db = std::abs(int(a.px[idx + 2]) - int(b.px[idx + 2]));
      int da = std::abs(int(a.px[idx + 3]) - int(b.px[idx + 3]));
      int m = std::max({dr, dg, db, da});
      sum_err += uint64_t(dr + dg + db + (include_alpha ? da : 0));
      if (m > res.max_error) res.max_error = m;
      bool changed = (m > threshold);
      if (changed) {
        res.changed_pixels++;
        if (x < min_x) min_x = x;
        if (y < min_y) min_y = y;
        if (x > max_x) max_x = x;
        if (y > max_y) max_y = y;
      }
      if (build_vis) {
        uint8_t *dst = res.vis.px.data() + idx;
        if (changed) {
          dst[0] = 255;
          dst[1] = uint8_t(std::min(255, m * 2));
          dst[2] = 64;
          dst[3] = 255;
        }
        else {
          uint8_t gray = uint8_t((int(b.px[idx]) + int(b.px[idx + 1]) + int(b.px[idx + 2])) / 6);
          dst[0] = gray; dst[1] = gray; dst[2] = gray; dst[3] = 255;
        }
      }
    }
  }
  res.changed_pct = res.total_pixels ? (100.0 * double(res.changed_pixels) / double(res.total_pixels)) : 0.0;
  double ch_div = include_alpha ? 4.0 : 3.0;
  res.mean_error = res.total_pixels ? (double(sum_err) / (ch_div * double(res.total_pixels))) : 0.0;
  if (res.changed_pixels > 0) {
    res.bbox[0] = min_x;
    res.bbox[1] = min_y;
    res.bbox[2] = max_x + 1;
    res.bbox[3] = max_y + 1;
  }
  return res;
}

void compare_textures_grid(const ImageRGBA &a, const ImageRGBA &b, double &out_mean, double &out_pct_over32)
{
  out_mean = 0.0;
  out_pct_over32 = 0.0;
  if (a.empty() || b.empty()) return;
  int gw = std::min({a.w, b.w, 512});
  int gh = std::min({a.h, b.h, 512});
  uint64_t total = 0;
  uint64_t bad = 0;
  for (int y = 0; y < gh; ++y) {
    int ay = int((int64_t(y) * a.h) / gh);
    int by = int((int64_t(y) * b.h) / gh);
    const uint8_t *arow = a.px.data() + size_t(ay) * size_t(a.w) * 4;
    const uint8_t *brow = b.px.data() + size_t(by) * size_t(b.w) * 4;
    for (int x = 0; x < gw; ++x) {
      int ax = int((int64_t(x) * a.w) / gw);
      int bx = int((int64_t(x) * b.w) / gw);
      const uint8_t *pa = arow + size_t(ax) * 4;
      const uint8_t *pb = brow + size_t(bx) * 4;
      int dr = std::abs(int(pa[0]) - int(pb[0]));
      int dg = std::abs(int(pa[1]) - int(pb[1]));
      int db = std::abs(int(pa[2]) - int(pb[2]));
      total += uint64_t(dr + dg + db);
      if (dr > 32 || dg > 32 || db > 32) bad++;
    }
  }
  double n = double(gw) * double(gh);
  out_mean = double(total) / (3.0 * n);
  out_pct_over32 = 100.0 * double(bad) / n;
}

/* Minimal 5x7 ASCII font (uppercase, digits, punctuation). */
static const uint8_t *glyph_5x7(char c)
{
  if (c >= 'a' && c <= 'z') c = char(c - 'a' + 'A');
  static const uint8_t kBlank[7] = {0, 0, 0, 0, 0, 0, 0};
  static const uint8_t kDigits[10][7] = {
      {0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E}, /* 0 */
      {0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E}, /* 1 */
      {0x0E, 0x11, 0x01, 0x02, 0x04, 0x08, 0x1F}, /* 2 */
      {0x1E, 0x01, 0x01, 0x0E, 0x01, 0x01, 0x1E}, /* 3 */
      {0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02}, /* 4 */
      {0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E}, /* 5 */
      {0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E}, /* 6 */
      {0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08}, /* 7 */
      {0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E}, /* 8 */
      {0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C}, /* 9 */
  };
  static const uint8_t kAlpha[26][7] = {
      {0x0E, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11}, /* A */
      {0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E}, /* B */
      {0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E}, /* C */
      {0x1C, 0x12, 0x11, 0x11, 0x11, 0x12, 0x1C}, /* D */
      {0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x1F}, /* E */
      {0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x10}, /* F */
      {0x0E, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0E}, /* G */
      {0x11, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11}, /* H */
      {0x0E, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E}, /* I */
      {0x07, 0x02, 0x02, 0x02, 0x02, 0x12, 0x0C}, /* J */
      {0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11}, /* K */
      {0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1F}, /* L */
      {0x11, 0x1B, 0x15, 0x15, 0x11, 0x11, 0x11}, /* M */
      {0x11, 0x19, 0x15, 0x13, 0x11, 0x11, 0x11}, /* N */
      {0x0E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E}, /* O */
      {0x1E, 0x11, 0x11, 0x1E, 0x10, 0x10, 0x10}, /* P */
      {0x0E, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0D}, /* Q */
      {0x1E, 0x11, 0x11, 0x1E, 0x14, 0x12, 0x11}, /* R */
      {0x0F, 0x10, 0x10, 0x0E, 0x01, 0x01, 0x1E}, /* S */
      {0x1F, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04}, /* T */
      {0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E}, /* U */
      {0x11, 0x11, 0x11, 0x11, 0x11, 0x0A, 0x04}, /* V */
      {0x11, 0x11, 0x11, 0x15, 0x15, 0x1B, 0x11}, /* W */
      {0x11, 0x11, 0x0A, 0x04, 0x0A, 0x11, 0x11}, /* X */
      {0x11, 0x11, 0x0A, 0x04, 0x04, 0x04, 0x04}, /* Y */
      {0x1F, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1F}, /* Z */
  };
  static const uint8_t kDot[7] = {0, 0, 0, 0, 0, 0x0C, 0x0C};
  static const uint8_t kDash[7] = {0, 0, 0, 0x1F, 0, 0, 0};
  static const uint8_t kSlash[7] = {0x01, 0x02, 0x02, 0x04, 0x08, 0x08, 0x10};
  static const uint8_t kColon[7] = {0, 0x0C, 0x0C, 0, 0x0C, 0x0C, 0};
  static const uint8_t kUnder[7] = {0, 0, 0, 0, 0, 0, 0x1F};
  if (c >= '0' && c <= '9') return kDigits[c - '0'];
  if (c >= 'A' && c <= 'Z') return kAlpha[c - 'A'];
  if (c == '.') return kDot;
  if (c == '-') return kDash;
  if (c == '/') return kSlash;
  if (c == ':') return kColon;
  if (c == '_') return kUnder;
  return kBlank;
}

void draw_text_5x7(ImageRGBA &img,
                   int x,
                   int y,
                   std::string_view text,
                   uint8_t r,
                   uint8_t g,
                   uint8_t b,
                   uint8_t a,
                   int scale)
{
  if (img.empty() || scale < 1) return;
  int cx = x;
  for (char ch : text) {
    const uint8_t *rows = glyph_5x7(ch);
    for (int ry = 0; ry < 7; ++ry) {
      uint8_t bits = rows[ry];
      for (int rx = 0; rx < 5; ++rx) {
        if ((bits & (1u << (4 - rx))) == 0) continue;
        for (int sy = 0; sy < scale; ++sy) {
          int py = y + ry * scale + sy;
          if (py < 0 || py >= img.h) continue;
          for (int sx = 0; sx < scale; ++sx) {
            int px = cx + rx * scale + sx;
            if (px < 0 || px >= img.w) continue;
            uint8_t *dst = img.px.data() + (size_t(py) * size_t(img.w) + size_t(px)) * 4;
            dst[0] = r; dst[1] = g; dst[2] = b; dst[3] = a;
          }
        }
      }
    }
    cx += 6 * scale;
  }
}

}  // namespace angelo::lite
