/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace angelo::lite {

struct ImageRGBA {
  int w = 0;
  int h = 0;
  bool has_alpha = false;
  std::vector<uint8_t> px; /* 4 * w * h bytes, RGBA8 */

  bool empty() const { return w <= 0 || h <= 0 || px.size() < size_t(w) * size_t(h) * 4; }
};

/* Decode PNG, JPEG, or WebP from memory into RGBA8. If max_side > 0 and max(w, h) > max_side,
 * downscales immediately (keeping aspect ratio) to bound memory usage. */
bool decode_image(const uint8_t *data,
                  size_t size,
                  ImageRGBA &out,
                  std::string &err,
                  int max_side = 0);

bool load_image_file(const std::string &path, ImageRGBA &out, std::string &err, int max_side = 0);

/* Encode RGBA8 (or opaque RGB8 when !img.has_alpha) to PNG bytes or file. */
bool encode_png_bytes(const ImageRGBA &img, std::vector<uint8_t> &out, std::string &err, bool force_rgba = false);
bool write_png_file(const std::string &path, const ImageRGBA &img, std::string &err);

/* Encode RGB8 (from RGBA8 buffer) to JPEG bytes (quality 1..100). */
bool encode_jpeg_bytes(const ImageRGBA &img, int quality, std::vector<uint8_t> &out, std::string &err);

/* Alpha-preserving downscale / resize ("box", "bilinear", "nearest"). */
ImageRGBA resize_image(const ImageRGBA &src, int dst_w, int dst_h, std::string_view filter = "box");

/* Image diff result. */
struct ImageDiffResult {
  bool ok = false;
  std::string error;
  int w = 0;
  int h = 0;
  uint64_t total_pixels = 0;
  uint64_t changed_pixels = 0;
  double changed_pct = 0.0;
  double mean_error = 0.0;
  int max_error = 0;
  int bbox[4] = {0, 0, 0, 0}; /* x0, y0, x1, y1 (exclusive) */
  ImageRGBA vis;
};

ImageDiffResult diff_images(const ImageRGBA &a, const ImageRGBA &b, int threshold = 4, bool build_vis = false);

/* Texture comparison on <= 512x512 common grid (for check --against). */
void compare_textures_grid(const ImageRGBA &a, const ImageRGBA &b, double &out_mean, double &out_pct_over32);

/* Crisp 5x7 bitmap text drawing into an RGBA8 canvas. */
void draw_text_5x7(ImageRGBA &img,
                   int x,
                   int y,
                   std::string_view text,
                   uint8_t r,
                   uint8_t g,
                   uint8_t b,
                   uint8_t a = 255,
                   int scale = 1);

}  // namespace angelo::lite
