/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>

#include "testing/testing.h"

#include "BLI_fileops.hh"
#include "BLI_math_half.hh"
#include "BLI_path_utils.hh"
#include "BLI_vector.hh"

#include "MEM_guardedalloc.h"

#include "DNA_scene_types.h"

#include "BKE_appdir.hh"
#include "BKE_gtest_base.hh"

#include "IMB_colormanagement.hh"
#include "IMB_imbuf.hh"
#include "IMB_openexr.hh"

namespace blender::imbuf::tests {

class OpenExrWriteBandTest : public bke::BlenderGTestBase {
 public:
  static void SetUpTestSuite()
  {
    bke::BlenderGTestBase::SetUpTestSuite();
    BKE_tempdir_init(nullptr);
  }

  static void TearDownTestSuite()
  {
    BKE_tempdir_session_purge();
    bke::BlenderGTestBase::TearDownTestSuite();
  }
};

namespace {

void verify_multilayer_roundtrip(const int width,
                                 const int height,
                                 const bool write_multipart,
                                 const int codec)
{
  const size_t num_pixels = size_t(width) * size_t(height);

  /* Pass 1: 4-channel RGBA half-float. */
  Vector<float> rgba_half(num_pixels * 4);
  /* Pass 2: 3-channel RGB half-float. */
  Vector<float> rgb_half(num_pixels * 3);
  /* Pass 3: 4-channel RGBA full-float (mixed float+half in same part when single-part). */
  Vector<float> rgba_float(num_pixels * 4);
  /* Pass 4: 1-channel Depth full-float. */
  Vector<float> depth_float(num_pixels);

  for (int y = 0; y < height; y++) {
    for (int x = 0; x < width; x++) {
      const size_t p = size_t(y) * size_t(width) + size_t(x);
      const float fx = float(x) / float(width);
      const float fy = float(y) / float(height);
      rgba_half[p * 4 + 0] = fx * 2.5f - 0.5f;
      rgba_half[p * 4 + 1] = fy * 3.0f;
      rgba_half[p * 4 + 2] = (fx + fy) * 0.75f;
      rgba_half[p * 4 + 3] = 1.0f - 0.5f * fx;

      rgb_half[p * 3 + 0] = (x & 1) ? 12.25f : -4.5f;
      rgb_half[p * 3 + 1] = float((x * 13 + y * 7) % 251) / 32.0f;
      rgb_half[p * 3 + 2] = 0.001f * float(y);

      rgba_float[p * 4 + 0] = fx * 100000.0f + 0.123456f;
      rgba_float[p * 4 + 1] = -fy * 50000.0f;
      rgba_float[p * 4 + 2] = float(p) * 0.0001f;
      rgba_float[p * 4 + 3] = 0.5f;

      depth_float[p] = 1.0f + fx * 100.0f + fy * 10.0f;
    }
  }

  char filepath[FILE_MAX];
  char filename[128];
  snprintf(filename,
           sizeof(filename),
           "exr_band_%dx%d_mp%d_c%d.exr",
           width,
           height,
           int(write_multipart),
           codec);
  BLI_path_join(filepath, sizeof(filepath), BKE_tempdir_session(), filename);

  const double ppm[2] = {3779.527559, 3779.527559};
  ExrWriteHandle *wh = IMB_exr_write_begin(write_multipart);
  ASSERT_NE(wh, nullptr);
  IMB_exr_write_pass(wh,
                     "ViewLayer.Combined",
                     "RGBA",
                     "",
                     "",
                     4,
                     size_t(width) * 4,
                     rgba_half.data(),
                     true);
  IMB_exr_write_pass(wh,
                     "ViewLayer.Diffuse",
                     "RGB",
                     "",
                     "",
                     3,
                     size_t(width) * 3,
                     rgb_half.data(),
                     true);
  IMB_exr_write_pass(wh,
                     "ViewLayer.Position",
                     "RGBA",
                     "",
                     "",
                     4,
                     size_t(width) * 4,
                     rgba_float.data(),
                     false);
  IMB_exr_write_pass(wh,
                     "ViewLayer.Depth",
                     "Z",
                     "",
                     "",
                     1,
                     size_t(width),
                     depth_float.data(),
                     false);

  ASSERT_TRUE(IMB_exr_write_end(wh, filepath, width, height, ppm, codec, 0, nullptr));

  ExrReadHandle *rh = IMB_exr_open_multilayer(filepath);
  ASSERT_NE(rh, nullptr);
  EXPECT_EQ(IMB_exr_get_size(rh), int2(width, height));

  Vector<ExrPassInfo> passes = IMB_exr_get_passes(rh);
  ASSERT_EQ(passes.size(), 4);
  IMB_exr_read_passes(rh, passes);

  for (const ExrPassInfo &p : passes) {
    ASSERT_NE(p.ibuf, nullptr);
    const float *got = p.ibuf->float_data();
    ASSERT_NE(got, nullptr);

    if (p.pass == "Combined") {
      ASSERT_EQ(p.channels, 4);
      for (size_t i = 0; i < num_pixels * 4; i++) {
        const uint16_t h = math::float_to_half(rgba_half[i]);
        const float expected = math::half_to_float(h);
        ASSERT_EQ(memcmp(&got[i], &expected, sizeof(float)), 0)
            << "Combined mismatch at " << i << " got=" << got[i] << " expected=" << expected;
      }
    }
    else if (p.pass == "Diffuse") {
      ASSERT_EQ(p.channels, 3);
      for (size_t i = 0; i < num_pixels * 3; i++) {
        const uint16_t h = math::float_to_half(rgb_half[i]);
        const float expected = math::half_to_float(h);
        ASSERT_EQ(memcmp(&got[i], &expected, sizeof(float)), 0)
            << "Diffuse mismatch at " << i << " got=" << got[i] << " expected=" << expected;
      }
    }
    else if (p.pass == "Position") {
      ASSERT_EQ(p.channels, 4);
      ASSERT_EQ(memcmp(got, rgba_float.data(), num_pixels * 4 * sizeof(float)), 0);
    }
    else if (p.pass == "Depth") {
      ASSERT_EQ(p.channels, 1);
      ASSERT_EQ(memcmp(got, depth_float.data(), num_pixels * sizeof(float)), 0);
    }
    else {
      ADD_FAILURE() << "Unexpected pass: " << p.pass;
    }
    IMB_freeImBuf(p.ibuf);
  }

  IMB_exr_close(rh);
  BLI_delete(filepath, false, false);
}

}  // namespace

TEST_F(OpenExrWriteBandTest, MixedHalfAndFloatOddHeightBitExact)
{
  /* Height 131 exercises partial final scanline band across 64-row bands and multiple codecs. */
  const int codecs[] = {
      R_IMF_EXR_CODEC_NONE,
      R_IMF_EXR_CODEC_ZIP,
      R_IMF_EXR_CODEC_PIZ,
      R_IMF_EXR_CODEC_ZIPS,
      R_IMF_EXR_CODEC_RLE,
  };
  for (const bool multipart : {false, true}) {
    for (const int codec : codecs) {
      SCOPED_TRACE("multipart=" + std::to_string(multipart) + " codec=" + std::to_string(codec));
      verify_multilayer_roundtrip(100, 131, multipart, codec);
    }
  }
  /* Also test heights smaller than one band (17 rows) and exact multiple of 64 (128 rows). */
  verify_multilayer_roundtrip(73, 17, false, R_IMF_EXR_CODEC_ZIP);
  verify_multilayer_roundtrip(64, 128, false, R_IMF_EXR_CODEC_ZIP);
}

TEST_F(OpenExrWriteBandTest, Multilayer4K16ChannelPeakStaging)
{
  constexpr int kWidth = 3840;
  constexpr int kHeight = 2160;
  constexpr size_t kPixels = size_t(kWidth) * size_t(kHeight);

  /* Share a single 4-channel source buffer across 4 passes (16 half-float channels total) so
   * source buffers stay small while EXR half-float staging exercises 16 channels at 4K. */
  Vector<float> src(kPixels * 4);
  for (size_t i = 0; i < kPixels * 4; i++) {
    src[i] = float((i * 17) & 1023) / 1024.0f;
  }

  char filepath[FILE_MAX];
  BLI_path_join(filepath, sizeof(filepath), BKE_tempdir_session(), "exr_4k_16ch_bench.exr");
  const double ppm[2] = {3779.527559, 3779.527559};

  ExrWriteHandle *wh = IMB_exr_write_begin(false);
  ASSERT_NE(wh, nullptr);
  const char *pass_names[4] = {
      "ViewLayer.Combined", "ViewLayer.DiffDir", "ViewLayer.GlossDir", "ViewLayer.Emit"};
  for (const char *name : pass_names) {
    IMB_exr_write_pass(wh, name, "RGBA", "", "", 4, size_t(kWidth) * 4, src.data(), true);
  }

  const size_t mem_before = MEM_get_memory_in_use();
  MEM_reset_peak_memory();
  const auto t0 = std::chrono::steady_clock::now();
  const bool ok = IMB_exr_write_end(
      wh, filepath, kWidth, kHeight, ppm, R_IMF_EXR_CODEC_NONE, 0, nullptr);
  const auto t1 = std::chrono::steady_clock::now();
  const size_t peak_after = MEM_get_peak_memory();
  const size_t peak_delta = (peak_after > mem_before) ? (peak_after - mem_before) : 0;
  const double elapsed_ms =
      std::chrono::duration_cast<std::chrono::microseconds>(t1 - t0).count() / 1000.0;

  ASSERT_TRUE(ok);
  /* Banded 64-row staging uses ~7.5 MiB for 4K 16-ch half-float instead of ~254 MiB full-frame. */
  EXPECT_LT(peak_delta, size_t(32) * 1024 * 1024);
  printf("[EXR 4K 16CH HALF] write=%.2fms peak_guardedalloc_delta=%.2f MiB (%zu bytes)\n",
         elapsed_ms,
         double(peak_delta) / (1024.0 * 1024.0),
         peak_delta);
  fflush(stdout);

  /* Quick sanity verify on corners/rows straddling multiple 64-row band boundaries. */
  ExrReadHandle *rh = IMB_exr_open_multilayer(filepath);
  ASSERT_NE(rh, nullptr);
  EXPECT_EQ(IMB_exr_get_size(rh), int2(kWidth, kHeight));
  Vector<ExrPassInfo> passes = IMB_exr_get_passes(rh);
  ASSERT_EQ(passes.size(), 4);
  Vector<ExrPassInfo> first_pass = {passes[0]};
  IMB_exr_read_passes(rh, first_pass);
  ASSERT_NE(first_pass[0].ibuf, nullptr);
  const float *got = first_pass[0].ibuf->float_data();
  ASSERT_NE(got, nullptr);
  const int check_rows[] = {0, 1, 63, 64, 65, 127, 128, 255, 256, kHeight - 1};
  const int check_cols[] = {0, 1, kWidth / 2, kWidth - 1};
  for (const int y : check_rows) {
    for (const int x : check_cols) {
      const size_t base = (size_t(y) * size_t(kWidth) + size_t(x)) * 4;
      for (int c = 0; c < 4; c++) {
        const float expected = math::half_to_float(math::float_to_half(src[base + c]));
        ASSERT_EQ(memcmp(&got[base + c], &expected, sizeof(float)), 0)
            << "4K band boundary mismatch at (" << x << "," << y << ") ch=" << c;
      }
    }
  }
  IMB_freeImBuf(first_pass[0].ibuf);
  IMB_exr_close(rh);
  BLI_delete(filepath, false, false);
}

TEST_F(OpenExrWriteBandTest, LossyCodecsAndMultiBandHeightsRoundtrip)
{
  /* Exercise DWAB (256-line blocks), DWAA (32-line), B44/B44A (32-line), and PXR24 (16-line)
   * across both 131-row (non-multiple of 64) and 300-row (crosses 256-line DWAB boundary). */
  const int codecs[] = {
      R_IMF_EXR_CODEC_PXR24,
      R_IMF_EXR_CODEC_B44,
      R_IMF_EXR_CODEC_DWAA,
      R_IMF_EXR_CODEC_DWAB,
  };
  const int heights[] = {131, 300};
  constexpr int kWidth = 64;
  const double ppm[2] = {3779.527559, 3779.527559};

  for (const int height : heights) {
    const size_t num_pixels = size_t(kWidth) * size_t(height);
    Vector<float> rgba(num_pixels * 4);
    for (int y = 0; y < height; y++) {
      for (int x = 0; x < kWidth; x++) {
        const size_t p = (size_t(y) * size_t(kWidth) + size_t(x)) * 4;
        rgba[p + 0] = float(x) / float(kWidth);
        rgba[p + 1] = float(y) / float(height);
        rgba[p + 2] = 0.5f;
        rgba[p + 3] = 1.0f;
      }
    }
    for (const bool multipart : {false, true}) {
      for (const int codec : codecs) {
        SCOPED_TRACE("h=" + std::to_string(height) + " mp=" + std::to_string(multipart) +
                     " codec=" + std::to_string(codec));
        char filepath[FILE_MAX];
        char filename[128];
        snprintf(filename,
                 sizeof(filename),
                 "exr_lossy_h%d_mp%d_c%d.exr",
                 height,
                 int(multipart),
                 codec);
        BLI_path_join(filepath, sizeof(filepath), BKE_tempdir_session(), filename);

        ExrWriteHandle *wh = IMB_exr_write_begin(multipart);
        ASSERT_NE(wh, nullptr);
        IMB_exr_write_pass(wh,
                           "ViewLayer.Combined",
                           "RGBA",
                           "",
                           "",
                           4,
                           size_t(kWidth) * 4,
                           rgba.data(),
                           true);
        ASSERT_TRUE(IMB_exr_write_end(wh, filepath, kWidth, height, ppm, codec, 0, nullptr));

        ExrReadHandle *rh = IMB_exr_open_multilayer(filepath);
        ASSERT_NE(rh, nullptr);
        EXPECT_EQ(IMB_exr_get_size(rh), int2(kWidth, height));
        Vector<ExrPassInfo> passes = IMB_exr_get_passes(rh);
        ASSERT_EQ(passes.size(), 1);
        IMB_exr_read_passes(rh, passes);
        ASSERT_NE(passes[0].ibuf, nullptr);
        const float *got = passes[0].ibuf->float_data();
        ASSERT_NE(got, nullptr);

        /* Verify pixels across band boundaries match within lossy codec tolerance. */
        const float tol = (codec == R_IMF_EXR_CODEC_PXR24) ? 0.002f : 0.05f;
        for (int y : {0, 63, 64, 127, 128, height - 1}) {
          for (int x : {0, kWidth / 2, kWidth - 1}) {
            const size_t base = (size_t(y) * size_t(kWidth) + size_t(x)) * 4;
            for (int c = 0; c < 4; c++) {
              EXPECT_NEAR(got[base + c], rgba[base + c], tol)
                  << "at (" << x << "," << y << ") ch=" << c;
            }
          }
        }
        IMB_freeImBuf(passes[0].ibuf);
        IMB_exr_close(rh);
        BLI_delete(filepath, false, false);
      }
    }
  }
}

TEST_F(OpenExrWriteBandTest, PaddedStrideAndWriteErrorPropagation)
{
  constexpr int kWidth = 37;
  constexpr int kHeight = 75;
  /* Add 11 sentinel floats of padding at the end of every row to verify ystride handling. */
  constexpr size_t kRowFloats = size_t(kWidth) * 4 + 11;
  Vector<float> padded_float(kRowFloats * size_t(kHeight), -999.0f);
  Vector<float> padded_half(kRowFloats * size_t(kHeight), -999.0f);
  for (int y = 0; y < kHeight; y++) {
    for (int x = 0; x < kWidth; x++) {
      const size_t p = size_t(y) * kRowFloats + size_t(x) * 4;
      padded_float[p + 0] = float(x) + 0.125f;
      padded_float[p + 1] = float(y) + 0.25f;
      padded_float[p + 2] = float(x + y) * 0.5f;
      padded_float[p + 3] = 1.0f;
      padded_half[p + 0] = float(x) * 0.25f;
      padded_half[p + 1] = float(y) * 0.25f;
      padded_half[p + 2] = 0.75f;
      padded_half[p + 3] = 0.5f;
    }
  }

  char filepath[FILE_MAX];
  BLI_path_join(filepath, sizeof(filepath), BKE_tempdir_session(), "exr_padded_stride.exr");
  const double ppm[2] = {3779.527559, 3779.527559};

  ExrWriteHandle *wh = IMB_exr_write_begin(false);
  ASSERT_NE(wh, nullptr);
  IMB_exr_write_pass(
      wh, "ViewLayer.FloatPass", "RGBA", "", "", 4, kRowFloats, padded_float.data(), false);
  IMB_exr_write_pass(
      wh, "ViewLayer.HalfPass", "RGBA", "", "", 4, kRowFloats, padded_half.data(), true);
  ASSERT_TRUE(
      IMB_exr_write_end(wh, filepath, kWidth, kHeight, ppm, R_IMF_EXR_CODEC_ZIP, 0, nullptr));

  ExrReadHandle *rh = IMB_exr_open_multilayer(filepath);
  ASSERT_NE(rh, nullptr);
  Vector<ExrPassInfo> passes = IMB_exr_get_passes(rh);
  ASSERT_EQ(passes.size(), 2);
  IMB_exr_read_passes(rh, passes);
  for (const ExrPassInfo &p : passes) {
    ASSERT_NE(p.ibuf, nullptr);
    const float *got = p.ibuf->float_data();
    ASSERT_NE(got, nullptr);
    const bool is_float = (p.pass == "FloatPass");
    const Vector<float> &src = is_float ? padded_float : padded_half;
    for (int y = 0; y < kHeight; y++) {
      for (int x = 0; x < kWidth; x++) {
        const size_t src_p = size_t(y) * kRowFloats + size_t(x) * 4;
        const size_t dst_p = (size_t(y) * size_t(kWidth) + size_t(x)) * 4;
        for (int c = 0; c < 4; c++) {
          const float expected =
              is_float ? src[src_p + c] : math::half_to_float(math::float_to_half(src[src_p + c]));
          ASSERT_EQ(memcmp(&got[dst_p + c], &expected, sizeof(float)), 0)
              << "Padded stride mismatch in " << p.pass << " at (" << x << "," << y << ")";
        }
      }
    }
    IMB_freeImBuf(p.ibuf);
  }
  IMB_exr_close(rh);
  BLI_delete(filepath, false, false);

  /* Writing to a non-existent directory must propagate failure and return false. */
  char bad_path[FILE_MAX];
  BLI_path_join(bad_path,
                sizeof(bad_path),
                BKE_tempdir_session(),
                "nonexistent_dir_exr_test",
                "should_fail.exr");
  ExrWriteHandle *wh_fail = IMB_exr_write_begin(false);
  ASSERT_NE(wh_fail, nullptr);
  IMB_exr_write_pass(
      wh_fail, "ViewLayer.FloatPass", "RGBA", "", "", 4, kRowFloats, padded_float.data(), false);
  EXPECT_FALSE(
      IMB_exr_write_end(wh_fail, bad_path, kWidth, kHeight, ppm, R_IMF_EXR_CODEC_NONE, 0, nullptr));
}

}  // namespace blender::imbuf::tests
