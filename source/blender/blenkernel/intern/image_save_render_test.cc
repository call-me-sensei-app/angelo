/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Angelo: a render stopped before its passes were filled (the status bar's cancel, `_angelo_jobs.stop`, a time
 * budget, during Cycles' sync) still has its still written, and each pass's buffer is allocated only when data
 * arrives (`RenderPass::ibuf`). `BKE_image_render_write_exr` read through the missing buffer and crashed (a bake
 * check picture stopped mid-render, b6edc4dae33 recheck 4); it now skips the pass, and with no channel the EXR is
 * refused, not written. A filled pass is the control: the writer does reach the file. Upstream main has the same
 * unguarded read. */

#include <filesystem>
#include <random>
#include <string>

#include "BLI_listbase.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_tempfile.hh"

#include "BKE_gtest_base.hh"
#include "BKE_image_save.hh"

#include "DNA_scene_types.h"

#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"

#include "MEM_guardedalloc.h"

#include "RE_pipeline.h"

#include "testing/testing.h"

namespace blender::bke::tests {

class ImageSaveRenderTest : public BlenderGTestBase {};

/* A folder of this invocation's own under the system's temporary directory, removed with everything in it at scope
 * exit: parallel or repeated runs (ctest -j, two build trees on one machine) never share or leave a file (2026-12-01
 * audit, #311). `create_directory` is false for a name that exists, so a taken name is never reused. Never under
 * `BKE_tempdir_base()`: a focused GTest run leaves it empty, so the folder would be relative to CTest's working
 * directory, read-only in an installation (review 15 of 15a56a40f4d). Paths are UTF-8 both ways. */
struct OwnTempFolder {
  std::filesystem::path path;

  OwnTempFolder()
  {
    std::random_device seed;
    char tempdir[FILE_MAX];
    BLI_temp_directory_path_get(tempdir, sizeof(tempdir));
    const std::filesystem::path base(reinterpret_cast<const char8_t *>(tempdir));
    do {
      path = base / ("angelo_exr_stopped_test_" + std::to_string(seed()) + "_" + std::to_string(seed()));
    } while (!std::filesystem::create_directory(path));
  }

  ~OwnTempFolder()
  {
    std::error_code ignored;
    std::filesystem::remove_all(path, ignored);
  }
};

static RenderResult *result_with_one_pass(const bool filled)
{
  RenderResult *rr = MEM_new<RenderResult>(__func__);
  rr->rectx = rr->recty = 4;
  RenderLayer *rl = MEM_new<RenderLayer>(__func__);
  rl->rectx = rl->recty = 4;
  BLI_addtail(&rr->layers, rl);
  RenderPass *rp = MEM_new<RenderPass>(__func__);
  rp->channels = 4;
  rp->rectx = rp->recty = 4;
  STRNCPY(rp->name, RE_PASSNAME_COMBINED);
  STRNCPY(rp->chan_id, "RGBA");
  if (filled) {
    rp->ibuf = IMB_allocImBuf(4, 4, ImBufFlags::Zero);
    rp->ibuf->channels = 4;
    rp->ibuf->assign_float_data(MEM_new_array_zeroed<float>(4 * 4 * 4, __func__));
  }
  BLI_addtail(&rl->passes, rp);
  return rr;
}

static void free_result(RenderResult *rr)
{
  for (RenderLayer &rl : rr->layers) {
    for (RenderPass &rp : rl.passes) {
      if (rp.ibuf) {
        IMB_freeImBuf(rp.ibuf);
      }
    }
    while (RenderPass *rp = static_cast<RenderPass *>(BLI_pophead(&rl.passes))) {
      MEM_delete(rp);
    }
  }
  while (RenderLayer *rl = static_cast<RenderLayer *>(BLI_pophead(&rr->layers))) {
    MEM_delete(rl);
  }
  MEM_delete(rr);
}

TEST_F(ImageSaveRenderTest, StoppedRenderPassWithoutBufferIsNotWritten)
{
  ImageFormatData imf;
  imf.imtype = R_IMF_IMTYPE_OPENEXR;
  imf.depth = R_IMF_CHAN_DEPTH_32;
  const OwnTempFolder folder;

  for (const bool filled : {false, true}) {
    const std::filesystem::path file = folder.path / (filled ? "filled.exr" : "unfilled.exr");
    const std::u8string utf8 = file.u8string();
    const char *path = reinterpret_cast<const char *>(utf8.c_str());
    RenderResult *rr = result_with_one_pass(filled);
    const bool written = BKE_image_render_write_exr(nullptr, rr, path, &imf, false, nullptr, -1);
    free_result(rr);
    EXPECT_EQ(written, filled) << path;
    EXPECT_EQ(std::filesystem::exists(file), filled) << path;
  }
}

}  // namespace blender::bke::tests
