/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <chrono>
#include <cstdio>
#include <sstream>

#include "testing/testing.h"

#include "BLI_fileops.hh"
#include "BLI_index_range.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_vector.hh"

#include "DNA_color_types.h"
#include "DNA_image_types.h"

#include "BKE_appdir.hh"
#include "BKE_blender_project.hh"
#include "BKE_gtest_base.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"

#include "IMB_colormanagement.hh"
#include "IMB_imbuf.hh"

#include "OCIO_colorspace.hh"
#include "OCIO_config.hh"

#include "intern/IMB_colormanagement_intern.hh"

namespace blender::imbuf::tests {

static std::string blender_config_path()
{
  char configfile[FILE_MAX];
  BLI_path_join(configfile,
                sizeof(configfile),
                blender::tests::flags_test_release_dir().c_str(),
                "datafiles",
                "colormanagement",
                BCM_CONFIG_FILE);
  return configfile;
}

class ColorManagementConfigSwitchTest : public bke::BlenderGTestBase {
 public:
  static void SetUpTestSuite()
  {
    BLI_setenv("OCIO", blender_config_path().c_str());
    bke::BlenderGTestBase::SetUpTestSuite();
    BKE_tempdir_init(nullptr);
  }

  static void TearDownTestSuite()
  {
    BKE_tempdir_session_purge();
    bke::BlenderGTestBase::TearDownTestSuite();
    BLI_setenv("OCIO", nullptr);
  }

 protected:
  void TearDown() override
  {
    IMB_colormanagement_switch_config(blender_config_path().c_str());
  }
};

TEST_F(ColorManagementConfigSwitchTest, colorspace_pointers_survive_switch)
{
  const std::string config = blender_config_path();

  struct TrackedBuffer {
    ImBuf *ibuf;
    const ColorSpace *byte_colorspace;
    const ColorSpace *float_colorspace;
    std::string byte_name;
    std::string float_name;
  };

  const char *byte_role = IMB_colormanagement_role_colorspace_name_get(COLOR_ROLE_DEFAULT_BYTE);

  Vector<TrackedBuffer> buffers;
  for (const int float_role : {COLOR_ROLE_SCENE_LINEAR, COLOR_ROLE_DATA}) {
    ImBuf *ibuf = IMB_allocImBuf(4, 4, ImBufFlags::ByteData | ImBufFlags::FloatData);
    IMB_colormanagement_assign_byte_colorspace(ibuf, byte_role);
    IMB_colormanagement_assign_float_colorspace(
        ibuf, IMB_colormanagement_role_colorspace_name_get(float_role));

    ASSERT_NE(ibuf->byte_buffer.colorspace, nullptr);
    ASSERT_NE(ibuf->float_buffer.colorspace, nullptr);
    buffers.append({ibuf,
                    ibuf->byte_buffer.colorspace,
                    ibuf->float_buffer.colorspace,
                    ibuf->byte_buffer.colorspace->name(),
                    ibuf->float_buffer.colorspace->name()});
  }

  /* Switch twice, the second time to verify repeated switching does not break anything either. */
  for (int i = 0; i < 2; i++) {
    SCOPED_TRACE("switch " + std::to_string(i));
    ASSERT_TRUE(IMB_colormanagement_switch_config(config.c_str()));

    for (const TrackedBuffer &tracked : buffers) {
      EXPECT_EQ(tracked.ibuf->byte_buffer.colorspace, tracked.byte_colorspace);
      EXPECT_EQ(tracked.ibuf->float_buffer.colorspace, tracked.float_colorspace);
      EXPECT_EQ(tracked.byte_colorspace->name(), tracked.byte_name);
      EXPECT_EQ(tracked.float_colorspace->name(), tracked.float_name);
      EXPECT_EQ(IMB_colormanagement_space_get_named(tracked.byte_name.c_str()),
                tracked.byte_colorspace);
      EXPECT_EQ(IMB_colormanagement_space_get_named(tracked.float_name.c_str()),
                tracked.float_colorspace);
    }
  }

  for (const TrackedBuffer &tracked : buffers) {
    IMB_freeImBuf(tracked.ibuf);
  }
}

static const char *extra_colorspace_name = "test_extra_space";

static std::string write_config_with_extra_colorspace(const std::string &config_path)
{
  /* Read config. */
  fstream config_stream(config_path, std::ios::in);
  if (!config_stream.is_open()) {
    return "";
  }

  std::stringstream config_buffer;
  config_buffer << config_stream.rdbuf();
  std::string config_text = config_buffer.str();

  /* Insert an extra colorspace at the start of the colorspaces: section.
   * Simple colorspace that multiples scene linear by 2. */
  const std::string marker = "\ncolorspaces:\n";
  const size_t marker_pos = config_text.find(marker);
  if (marker_pos == std::string::npos) {
    return "";
  }

  const std::string extra_colorspace =
      "  - !<ColorSpace>\n"
      "    name: " +
      std::string(extra_colorspace_name) +
      "\n"
      "    family: Test\n"
      "    bitdepth: 32f\n"
      "    isdata: false\n"
      "    from_scene_reference: !<MatrixTransform> {matrix: [2, 0, 0, 0, 0, 2, 0, 0, 0, 0, 2, 0, "
      "0, 0, 0, 1]}\n";
  config_text.insert(marker_pos + marker.size(), extra_colorspace);

  /* Write modified config to temporary directory. */
  char extra_config_path[FILE_MAX];
  BLI_path_join(extra_config_path,
                sizeof(extra_config_path),
                BKE_tempdir_session(),
                "test_extra_config.ocio");

  fstream extra_config_stream(extra_config_path, std::ios::out | std::ios::trunc);
  if (!extra_config_stream.is_open()) {
    return "";
  }
  extra_config_stream << config_text;
  return extra_config_path;
}

TEST_F(ColorManagementConfigSwitchTest, removed_colorspace_is_retained)
{
  const std::string config = blender_config_path();
  const std::string extra_config = write_config_with_extra_colorspace(config);

  /* Switch from blender config to a new config with an extra colorspace, and:
   * - Create an imbuf with this color space
   * - Compute the result of converting to this color space */
  ASSERT_TRUE(IMB_colormanagement_switch_config(extra_config.c_str()));
  ASSERT_NE(IMB_colormanagement_space_get_named(extra_colorspace_name), nullptr);

  ImBuf *ibuf = IMB_allocImBuf(4, 4, ImBufFlags::FloatData);
  IMB_colormanagement_assign_float_colorspace(ibuf, extra_colorspace_name);
  const ColorSpace *colorspace = ibuf->float_buffer.colorspace;
  ASSERT_NE(colorspace, nullptr);

  float expected_pixel[3] = {0.5f, 0.25f, 0.125f};
  IMB_colormanagement_colorspace_to_scene_linear_v3(expected_pixel, colorspace);
  ASSERT_NE(expected_pixel[0], 0.5f);

  /* Switch back to the blender config and verify conversion still has:
   * - A matching color space in the ImBuf
   * - Converting to this color space continues to work as before, even though it
   *   does not exist in the blender config. */
  ASSERT_TRUE(IMB_colormanagement_switch_config(config.c_str()));

  EXPECT_EQ(ibuf->float_buffer.colorspace, colorspace);
  EXPECT_EQ(IMB_colormanagement_space_get_named(extra_colorspace_name), nullptr);

  float pixel[3] = {0.5f, 0.25f, 0.125f};
  IMB_colormanagement_colorspace_to_scene_linear_v3(pixel, colorspace);
  EXPECT_V3_NEAR(pixel, expected_pixel, 1e-6f);

  IMB_freeImBuf(ibuf);
}

TEST_F(ColorManagementConfigSwitchTest, active_inactive_color_spaces_by_index)
{
  /* Check inactive color spaces have an index after active color spaces. */
  const ColorManagedConfig &config = IMB_colormanagement_get_config();
  ASSERT_GT(config.get_num_all_color_spaces(), config.get_num_active_color_spaces());

  for (const int i : IndexRange(config.get_num_all_color_spaces())) {
    const ColorSpace *colorspace = config.get_color_space_by_index(i);
    ASSERT_NE(colorspace, nullptr);
    EXPECT_EQ(colorspace->index, i);
  }
  EXPECT_EQ(config.get_color_space_by_index(config.get_num_all_color_spaces()), nullptr);
}

class ColorManagementInteropIDTest : public ColorManagementConfigSwitchTest {
 protected:
  Main *bmain_ = nullptr;

  void SetUp() override
  {
    bmain_ = BKE_main_new();
  }

  void TearDown() override
  {
    BKE_main_free(bmain_);
    ColorManagementConfigSwitchTest::TearDown();
  }
};

TEST_F(ColorManagementInteropIDTest, stored_color_spaces_resolve_by_interop_id)
{
  Image *image = BKE_id_new<Image>(bmain_, "image");
  ColorManagedColorspaceSettings &settings = image->colorspace_settings;

  /* Resolve as if reading a file storing name and interop_id. */
  auto resolve = [&](const char *name, const char *interop_id) -> std::string {
    STRNCPY(settings.name, name);
    STRNCPY(settings.interop_id, interop_id);
    IMB_colormanagement_check_file_config(bmain_);
    return settings.name;
  };

  /* Set along with the name, except for roles. */
  IMB_colormanagement_colorspace_settings_set(&settings, "Non-Color");
  EXPECT_STREQ(settings.interop_id, "data");
  IMB_colormanagement_colorspace_settings_set(&settings, "scene_linear");
  EXPECT_STREQ(settings.interop_id, "");
  /* Color spaces with non-primary interop IDs don't store it. */
  IMB_colormanagement_colorspace_settings_set(&settings, "Filmic sRGB");
  EXPECT_STREQ(settings.interop_id, "");

  /* The interop ID takes precedence name. */
  EXPECT_EQ(resolve("sRGB", "lin_rec709_scene"), "Linear Rec.709");
  /* Unknown interop IDs fall back to the name. */
  EXPECT_EQ(resolve("sRGB", "unknown_scene"), "sRGB");
  EXPECT_EQ(resolve("Unknown", "unknown_scene"), "");

  /* Names of another config found by interop ID. */
  EXPECT_EQ(resolve("Raw", "data"), "Non-Color");
  EXPECT_STREQ(settings.interop_id, "data");
  EXPECT_EQ(resolve("Linear Rec.709 (sRGB)", "lin_rec709_scene"), "Linear Rec.709");
  /* Alternate interop ID is preserved. */
  EXPECT_EQ(resolve("sRGB - Texture", "srgb_rec709_scene"), "sRGB");
  EXPECT_STREQ(settings.interop_id, "srgb_rec709_scene");

  /* Names set in the same config resolve to themselves. */
  for (const char *name : {"Filmic sRGB", "AgX Base sRGB", "sRGB", "Non-Color"}) {
    IMB_colormanagement_colorspace_settings_set(&settings, "Linear Rec.709");
    IMB_colormanagement_colorspace_settings_set(&settings, name);
    const std::string interop_id = settings.interop_id;
    EXPECT_EQ(resolve(name, interop_id.c_str()), name);
  }

  /* Interop ID index of named color spaces. */
  EXPECT_EQ(IMB_colormanagement_colorspace_get_interop_id_index("Linear Rec.709", ""),
            IMB_colormanagement_colorspace_get_named_index("Linear Rec.709"));
  EXPECT_EQ(IMB_colormanagement_colorspace_get_interop_id_index("scene_linear", ""),
            IMB_colormanagement_colorspace_get_named_index("Linear Rec.709"));
  EXPECT_EQ(IMB_colormanagement_colorspace_get_interop_id_index("Filmic sRGB", ""), -1);
  EXPECT_EQ(IMB_colormanagement_colorspace_get_interop_id_index("Unknown", ""), -1);
  EXPECT_EQ(IMB_colormanagement_colorspace_get_interop_id_index("", ""), -1);

  /* Test the other way around. */
  ASSERT_TRUE(IMB_colormanagement_switch_config("ocio://default"));
  EXPECT_EQ(resolve("Linear Rec.2020", "lin_rec2020_scene"), "Linear Rec.2020");
  EXPECT_EQ(resolve("ACEScg", "lin_ap1_scene"), "ACEScg");
  EXPECT_EQ(resolve("Some ACEScct", "acescct_ap1"), "ACEScct");
}

TEST_F(ColorManagementConfigSwitchTest, alternate_interop_id)
{
  auto alternate = [](const char *name) -> std::string {
    return IMB_colormanagement_space_get_named(name)->alternate_interop_id();
  };

  /* Scene or display variant that is an alias of the color space. */
  EXPECT_EQ(alternate("sRGB"), "srgb_rec709_scene");
  EXPECT_EQ(alternate("Linear Rec.709"), "lin_rec709_display");

  /* No alias, or a separate color space. */
  EXPECT_EQ(alternate("ACEScg"), "");
  EXPECT_EQ(alternate("Rec.1886"), "");

  /* Separate color spaces for scene and display. */
  EXPECT_EQ(IMB_colormanagement_space_from_interop_id("g24_rec709_display")->name(), "Rec.1886");
  EXPECT_EQ(IMB_colormanagement_space_from_interop_id("g24_rec709_scene")->name(),
            "Gamma 2.4 Encoded Rec.709");
}

class ColorManagementProjectConfigTest : public bke::BlenderGTestBase {
 public:
  static void SetUpTestSuite()
  {
    /* Point at the release datafiles, so startup finds the blender config. */
    char datafiles[FILE_MAX];
    BLI_path_join(datafiles,
                  sizeof(datafiles),
                  blender::tests::flags_test_release_dir().c_str(),
                  "datafiles");
    BLI_setenv("BLENDER_SYSTEM_DATAFILES", datafiles);
    bke::BlenderGTestBase::SetUpTestSuite();
    BKE_tempdir_init(nullptr);
  }

  static void TearDownTestSuite()
  {
    BKE_tempdir_session_purge();
    bke::BlenderGTestBase::TearDownTestSuite();
    BLI_setenv("BLENDER_SYSTEM_DATAFILES", nullptr);
  }

 protected:
  Main *bmain_ = nullptr;

  void SetUp() override
  {
    bmain_ = BKE_main_new();
    BKE_blender_project_init("test", BKE_tempdir_session());

    colormanage_environment_setup_for_test(std::nullopt, std::nullopt);
    colormanage_config_reload(bmain_);
  }

  void TearDown() override
  {
    colormanage_environment_setup_for_test(std::nullopt, std::nullopt);
    switch_to_blender_config();
    BKE_main_free(bmain_);
  }

  /* Switch to the config at #path, a file path or `ocio://` URI. */
  bool switch_to_project_config(const StringRef path)
  {
    BKE_blender_project_write_callback(
        bmain_, [&](bke::BlenderProject *project) { project->set_ocio_config_path(path); });
    return colormanage_config_reload(bmain_) &&
           IMB_colormanagement_config_source_get() == ColorManagedConfigSource::Project;
  }

  /* Switch back to the blender config, by leaving the project. */
  bool switch_to_blender_config()
  {
    BKE_blender_project_clear();
    return colormanage_config_reload(bmain_) &&
           IMB_colormanagement_config_source_get() == ColorManagedConfigSource::Blender;
  }

  /* Expect #source and #unresolved_path to be active, with `OCIO` set to
   * #resolved_path so that OpenColorIO and subprocesses see the same config. */
  static void expect_active_config(const ColorManagedConfigSource source,
                                   const StringRef unresolved_path,
                                   const StringRef resolved_path)
  {
    EXPECT_EQ(IMB_colormanagement_config_source_get(), source);
    EXPECT_EQ(IMB_colormanagement_config_path_get(), unresolved_path);

    const char *ocio_env = BLI_getenv("OCIO");
    ASSERT_NE(ocio_env, nullptr);
    EXPECT_EQ(BLI_path_cmp_normalized(ocio_env, std::string(resolved_path).c_str()), 0)
        << ocio_env << " != " << resolved_path;
  }

  static void expect_active_config(const ColorManagedConfigSource source, const StringRef path)
  {
    expect_active_config(source, path, path);
  }
};

TEST_F(ColorManagementProjectConfigTest, blender_config_without_environment)
{
  expect_active_config(ColorManagedConfigSource::Blender, blender_config_path());
}

TEST_F(ColorManagementProjectConfigTest, ocio_env_is_used)
{
  colormanage_environment_setup_for_test(std::nullopt, "ocio://default");
  EXPECT_TRUE(colormanage_config_reload(bmain_));
  expect_active_config(ColorManagedConfigSource::EnvOCIO, "ocio://default");
}

TEST_F(ColorManagementProjectConfigTest, blender_ocio_env_replaces_ocio_env)
{
  /* Not tried alongside `OCIO`, so a broken `BLENDER_OCIO` does not reach it. */
  colormanage_environment_setup_for_test("ocio://default", "/does/not/exist/config.ocio");
  EXPECT_TRUE(colormanage_config_reload(bmain_));
  expect_active_config(ColorManagedConfigSource::EnvBlenderOCIO, "ocio://default");

  colormanage_environment_setup_for_test("/does/not/exist/config.ocio", "ocio://default");
  colormanage_config_reload(bmain_);
  expect_active_config(ColorManagedConfigSource::Blender, blender_config_path());
}

TEST_F(ColorManagementProjectConfigTest, empty_blender_ocio_env_hides_ocio_env)
{
  colormanage_environment_setup_for_test("", "ocio://default");
  colormanage_config_reload(bmain_);
  expect_active_config(ColorManagedConfigSource::Blender, blender_config_path());
}

TEST_F(ColorManagementProjectConfigTest, broken_ocio_env_falls_back_to_blender)
{
  colormanage_environment_setup_for_test(std::nullopt, "/does/not/exist/config.ocio");
  colormanage_config_reload(bmain_);
  expect_active_config(ColorManagedConfigSource::Blender, blender_config_path());
}

TEST_F(ColorManagementProjectConfigTest, broken_ocio_env_falls_back_to_project)
{
  /* A stale `OCIO` must not cost the user their project's config. */
  colormanage_environment_setup_for_test(std::nullopt, "/does/not/exist/config.ocio");
  ASSERT_TRUE(switch_to_project_config("ocio://default"));
  expect_active_config(ColorManagedConfigSource::Project, "ocio://default");
}

TEST_F(ColorManagementProjectConfigTest, project_config_through_project_root)
{
  /* A config shipped inside the project. */
  char color_dir[FILE_MAX];
  BLI_path_join(color_dir, sizeof(color_dir), BKE_tempdir_session(), "color");
  char config_path[FILE_MAX];
  BLI_path_join(config_path, sizeof(config_path), color_dir, BCM_CONFIG_FILE);
  ASSERT_TRUE(BLI_dir_create_recursive(color_dir));
  ASSERT_EQ(BLI_copy(blender_config_path().c_str(), config_path), 0);

  ASSERT_TRUE(switch_to_project_config("{project_root}/color/" BCM_CONFIG_FILE));
  expect_active_config(
      ColorManagedConfigSource::Project, "{project_root}/color/" BCM_CONFIG_FILE, config_path);
}

TEST_F(ColorManagementProjectConfigTest, broken_project_config_falls_back_to_blender)
{
  EXPECT_FALSE(switch_to_project_config("{project_root}/missing/config.ocio"));
  expect_active_config(ColorManagedConfigSource::Blender, blender_config_path());
}

TEST_F(ColorManagementProjectConfigTest, config_follows_project)
{
  ASSERT_TRUE(switch_to_project_config("ocio://default"));
  expect_active_config(ColorManagedConfigSource::Project, "ocio://default");

  ASSERT_TRUE(switch_to_project_config(blender_config_path()));
  expect_active_config(ColorManagedConfigSource::Project, blender_config_path());

  ASSERT_TRUE(switch_to_blender_config());
  expect_active_config(ColorManagedConfigSource::Blender, blender_config_path());
}

TEST_F(ColorManagementProjectConfigTest, reload_only_when_config_changes)
{
  /* Check we don't do unnecessary reloads. */
  EXPECT_FALSE(colormanage_config_reload(bmain_));

  ASSERT_TRUE(switch_to_project_config("ocio://default"));
  EXPECT_FALSE(colormanage_config_reload(bmain_));
  EXPECT_FALSE(switch_to_project_config("ocio://default"));
}

TEST_F(ColorManagementConfigSwitchTest, icc_profile_cache_parity_and_reload)
{
  const ColorSpace *p3 = IMB_colormanagement_space_get_named("Display P3");
  ASSERT_NE(p3, nullptr);
  const ColorSpace *rec2020 = IMB_colormanagement_space_get_named("Rec.2020");
  ASSERT_NE(rec2020, nullptr);

  const Vector<char> p3_first = IMB_colormanagement_space_to_icc_profile(p3);
  ASSERT_FALSE(p3_first.is_empty());
  const Vector<char> rec2020_first = IMB_colormanagement_space_to_icc_profile(rec2020);
  ASSERT_FALSE(rec2020_first.is_empty());

  constexpr int kIters = 1000;
  const auto t0 = std::chrono::steady_clock::now();
  for (int i = 0; i < kIters; i++) {
    const Vector<char> prof = IMB_colormanagement_space_to_icc_profile((i & 1) ? p3 : rec2020);
    ASSERT_EQ(prof, (i & 1) ? p3_first : rec2020_first);
  }
  const auto t1 = std::chrono::steady_clock::now();
  const double elapsed_ms =
      std::chrono::duration_cast<std::chrono::microseconds>(t1 - t0).count() / 1000.0;
  printf("[ICC PROFILE] %dx lookups=%.2fms (%.4fms/lookup)\n",
         kIters,
         elapsed_ms,
         elapsed_ms / kIters);
  fflush(stdout);

  /* Reloading OCIO config must invalidate cache and return identical profile cleanly. */
  ASSERT_TRUE(IMB_colormanagement_switch_config(blender_config_path().c_str()));
  const ColorSpace *p3_after = IMB_colormanagement_space_get_named("Display P3");
  ASSERT_NE(p3_after, nullptr);
  EXPECT_EQ(IMB_colormanagement_space_to_icc_profile(p3_after), p3_first);
}

TEST_F(ColorManagementConfigSwitchTest, icc_profile_cache_distinct_config_and_file_updates)
{
  /* Write a modified copy of Blender's OCIO config where Display P3 uses Rec.2020's interop_id,
   * so switching configs retains the SAME `const ColorSpace *` pointer while changing its ICC
   * profile bytes. */
  const std::string base_config_path = blender_config_path();
  const ColorSpace *p3 = IMB_colormanagement_space_get_named("Display P3");
  const ColorSpace *rec2020 = IMB_colormanagement_space_get_named("Rec.2020");
  ASSERT_NE(p3, nullptr);
  ASSERT_NE(rec2020, nullptr);

  const Vector<char> p3_bytes = IMB_colormanagement_space_to_icc_profile(p3);
  const Vector<char> rec2020_bytes = IMB_colormanagement_space_to_icc_profile(rec2020);
  ASSERT_FALSE(p3_bytes.is_empty());
  ASSERT_FALSE(rec2020_bytes.is_empty());
  ASSERT_NE(p3_bytes, rec2020_bytes);

  const std::string p3_interop = p3->interop_id();
  const std::string rec2020_interop = rec2020->interop_id();
  ASSERT_FALSE(p3_interop.empty());
  ASSERT_FALSE(rec2020_interop.empty());
  ASSERT_NE(p3_interop, rec2020_interop);

  fstream base_stream(base_config_path, std::ios::in);
  ASSERT_TRUE(base_stream.is_open());
  std::stringstream ss;
  ss << base_stream.rdbuf();
  std::string mod_text = ss.str();

  /* Keep search_path pointing to the release colormanagement directories so OCIO resolves ICC
   * and LUT files from the temporary config location. */
  char cm_dir[FILE_MAX];
  BLI_path_join(cm_dir,
                sizeof(cm_dir),
                blender::tests::flags_test_release_dir().c_str(),
                "datafiles",
                "colormanagement");
  const std::string sp_old = "search_path: \"icc:luts:filmic\"";
  const size_t sp_pos = mod_text.find(sp_old);
  ASSERT_NE(sp_pos, std::string::npos);
  const std::string sp_new = std::string("search_path: \"") + cm_dir + "/icc:" + cm_dir +
                             "/luts:" + cm_dir + "/filmic\"";
  mod_text.replace(sp_pos, sp_old.size(), sp_new);

  const std::string target_line = "interop_id: " + p3_interop;
  const size_t pos = mod_text.find(target_line);
  ASSERT_NE(pos, std::string::npos);
  mod_text.replace(pos, target_line.size(), "interop_id: " + rec2020_interop);

  const std::string icc_line = "icc_profile_name: srgb_p3d65_display.icc";
  const size_t icc_pos = mod_text.find(icc_line);
  ASSERT_NE(icc_pos, std::string::npos);
  mod_text.replace(icc_pos, icc_line.size(), "icc_profile_name: g24_rec2020_display.icc");

  char mod_config_path[FILE_MAX];
  BLI_path_join(
      mod_config_path, sizeof(mod_config_path), BKE_tempdir_session(), "distinct_icc_config.ocio");
  {
    fstream out(mod_config_path, std::ios::out | std::ios::trunc);
    ASSERT_TRUE(out.is_open());
    out << mod_text;
  }

  ASSERT_TRUE(IMB_colormanagement_switch_config(mod_config_path));
  const ColorSpace *p3_switched = IMB_colormanagement_space_get_named("Display P3");
  /* Pointer stability across config switch: same pointer MUST now yield Rec.2020 ICC bytes. */
  EXPECT_EQ(p3_switched, p3);
  EXPECT_EQ(IMB_colormanagement_space_to_icc_profile(p3_switched), rec2020_bytes);

  /* Switch back and confirm original Display P3 ICC bytes are restored. */
  ASSERT_TRUE(IMB_colormanagement_switch_config(base_config_path.c_str()));
  EXPECT_EQ(IMB_colormanagement_space_to_icc_profile(p3), p3_bytes);
  BLI_delete(mod_config_path, false, false);
}

TEST_F(ColorManagementProjectConfigTest, icc_profile_cache_reloads_replaced_and_restored_file)
{
  /* Point BLENDER_SYSTEM_DATAFILES to a writable temp colormanagement tree so we can test
   * missing -> restored (negative lookup not cached) and in-place file replacement (mtime/size
   * identity invalidation). */
  char temp_datafiles[FILE_MAX];
  char temp_cm_dir[FILE_MAX];
  char temp_icc_dir[FILE_MAX];
  BLI_path_join(temp_datafiles, sizeof(temp_datafiles), BKE_tempdir_session(), "cm_icc_test_df");
  BLI_path_join(temp_cm_dir, sizeof(temp_cm_dir), temp_datafiles, "colormanagement");
  BLI_path_join(temp_icc_dir, sizeof(temp_icc_dir), temp_cm_dir, "icc");
  ASSERT_TRUE(BLI_dir_create_recursive(temp_icc_dir));

  char temp_cfg[FILE_MAX];
  BLI_path_join(temp_cfg, sizeof(temp_cfg), temp_cm_dir, BCM_CONFIG_FILE);
  ASSERT_EQ(BLI_copy(blender_config_path().c_str(), temp_cfg), 0);

  const ColorSpace *p3_orig = IMB_colormanagement_space_get_named("Display P3");
  ASSERT_NE(p3_orig, nullptr);
  const std::string p3_interop = p3_orig->interop_id();
  ASSERT_FALSE(p3_interop.empty());

  char icc_file[FILE_MAX];
  BLI_path_join(icc_file, sizeof(icc_file), temp_icc_dir, (p3_interop + ".icc").c_str());

  const char *prev_df = BLI_getenv("BLENDER_SYSTEM_DATAFILES");
  std::string saved_df = prev_df ? prev_df : "";
  BLI_setenv("BLENDER_SYSTEM_DATAFILES", temp_datafiles);

  ASSERT_TRUE(IMB_colormanagement_switch_config(temp_cfg));
  const ColorSpace *p3 = IMB_colormanagement_space_get_named("Display P3");
  ASSERT_NE(p3, nullptr);

  /* File absent -> returns empty, and MUST NOT permanently cache empty result. */
  EXPECT_TRUE(IMB_colormanagement_space_to_icc_profile(p3).is_empty());

  /* Create ICC file -> next lookup loads bytes immediately. */
  const std::string payload_v1 = "FAKE_ICC_PROFILE_V1_PAYLOAD";
  {
    fstream f(icc_file, std::ios::out | std::ios::binary | std::ios::trunc);
    ASSERT_TRUE(f.is_open());
    f.write(payload_v1.data(), std::streamsize(payload_v1.size()));
  }
  const Vector<char> got_v1 = IMB_colormanagement_space_to_icc_profile(p3);
  ASSERT_EQ(std::string(got_v1.data(), got_v1.size()), payload_v1);

  /* Overwrite ICC file with different size/contents -> identity check invalidates and reloads. */
  const std::string payload_v2 = "FAKE_ICC_PROFILE_V2_REPLACED_LONGER_PAYLOAD";
  {
    fstream f(icc_file, std::ios::out | std::ios::binary | std::ios::trunc);
    ASSERT_TRUE(f.is_open());
    f.write(payload_v2.data(), std::streamsize(payload_v2.size()));
  }
  const Vector<char> got_v2 = IMB_colormanagement_space_to_icc_profile(p3);
  ASSERT_EQ(std::string(got_v2.data(), got_v2.size()), payload_v2);

  /* Restore environment before TearDown. */
  BLI_setenv("BLENDER_SYSTEM_DATAFILES", saved_df.empty() ? nullptr : saved_df.c_str());
}

}  // namespace blender::imbuf::tests
