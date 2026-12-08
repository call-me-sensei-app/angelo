/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/**
 * Angelo's font loading contract: a lookup and its new reference happen in one load-lock scope
 * (#BLF_load_flags), flags given for a new font are set before anyone else can see it, and the
 * font table can be read for cache clearing while other threads load and unload their own fonts. A
 * unique font is its owner's: no lookup shares it, no other caller releases it, and glyph fallback
 * never draws from it.
 */

#include <atomic>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <thread>
#ifndef _WIN32
#  include <unistd.h>
#else
#  include <process.h>
#  define getpid _getpid
#endif

#include "BLF_api.hh"

#include "MEM_guardedalloc.h"

#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"
#include "BLI_vector.hh"

#include "BKE_gtest_base.hh"

#include "testing/testing.h"

#include <ft2build.h>
#include FT_FREETYPE_H

#include "../intern/blf_internal.hh"
#include "../intern/blf_internal_types.hh"

namespace blender::tests {

static std::string angelo_font_path(const char *font_name)
{
  char path[FILE_MAX];
  BLI_path_join(path, sizeof(path), tests::flags_test_asset_dir().c_str(), "blenfont", font_name);
  return std::string(path);
}

class AngeloBlfLoadTest : public bke::BlenderGTestBase {
 protected:
  /** Memory a test's fonts read, freed only after #BLF_exit (whatever the test's outcome). */
  Vector<void *> buffers_;
  /** A folder of this test's own (unique per run), removed after #BLF_exit. */
  std::filesystem::path scratch_;

  void SetUp() override
  {
    BLF_init();
  }
  void TearDown() override
  {
    BLF_exit();
    for (void *buffer : buffers_) {
      MEM_delete_void(buffer);
    }
    if (!scratch_.empty()) {
      std::error_code error;
      std::filesystem::remove_all(scratch_, error);
    }
  }
  /** A new empty folder for this test only. */
  std::filesystem::path scratch()
  {
    if (scratch_.empty()) {
      const std::string name = "angelo_blf_" + std::to_string(getpid()) + "_" +
                               ::testing::UnitTest::GetInstance()->current_test_info()->name();
      scratch_ = std::filesystem::temp_directory_path() / name;
      std::filesystem::remove_all(scratch_);
      std::filesystem::create_directories(scratch_);
    }
    return scratch_;
  }
  /** Write `content` to `path`, checked. */
  static void write_file(const std::filesystem::path &path, const std::string &content)
  {
    std::ofstream file(path, std::ios::binary);
    file << content;
    file.close();
    ASSERT_TRUE(file.good()) << path;
  }
  const uchar *own(void *buffer)
  {
    buffers_.append(buffer);
    return static_cast<const uchar *>(buffer);
  }
};

TEST_F(AngeloBlfLoadTest, new_font_flags_apply_only_to_a_font_this_call_creates)
{
  const std::string path = angelo_font_path("Ahem.ttf");

  /* Created by this call: script-owned, so an interface font reload keeps it. */
  const int owned = BLF_load_flags(path.c_str(), BLF_SCRIPT_OWNED);
  ASSERT_NE(owned, -1);
  BLF_unload_all();
  EXPECT_TRUE(BLF_is_loaded_id(owned));
  EXPECT_TRUE(BLF_unload_id(owned));

  /* Already loaded by someone else: found and referenced, its flags untouched. */
  const int shared = BLF_load(path.c_str());
  ASSERT_NE(shared, -1);
  EXPECT_EQ(BLF_load_flags(path.c_str(), BLF_SCRIPT_OWNED), shared);
  BLF_unload_all();
  EXPECT_FALSE(BLF_is_loaded_id(shared));
}

TEST_F(AngeloBlfLoadTest, load_and_unload_of_one_path_from_many_threads_balance)
{
  const std::string path = angelo_font_path("Ahem.ttf");
  std::atomic<int> bad = 0;
  Vector<std::thread> threads;
  for (int t = 0; t < 4; t++) {
    threads.append(std::thread([&]() {
      for (int i = 0; i < 200; i++) {
        const int id = BLF_load(path.c_str());
        if (id == -1 || !BLF_is_loaded_id(id)) {
          bad++;
          continue;
        }
        BLF_unload_id(id);
      }
    }));
  }
  for (std::thread &thread : threads) {
    thread.join();
  }
  EXPECT_EQ(bad.load(), 0);
  EXPECT_FALSE(BLF_is_loaded(path.c_str()));
}

/** How many font slots are in use. */
static int loaded_font_count()
{
  int count = 0;
  for (int i = 0; i < BLF_MAX_FONT; i++) {
    count += BLF_is_loaded_id(i) ? 1 : 0;
  }
  return count;
}

TEST_F(AngeloBlfLoadTest, cache_clear_while_other_threads_load_and_unload_their_own_fonts)
{
  const std::string path = angelo_font_path("Ahem.ttf");
  /* The fixture font loads and measures at all, or the stress below would prove nothing. */
  const int probe = BLF_load_unique(path.c_str());
  ASSERT_NE(probe, -1);
  BLF_size(probe, 12.0f);
  ASSERT_GT(BLF_width(probe, "Angelo", 6), 0.0f);
  ASSERT_TRUE(BLF_unload_id(probe));

  const int loaded_before = loaded_font_count();
  constexpr int workers = 3;
  constexpr int rounds = 40;
  std::atomic<int> failed = 0;
  /* Each round, every worker holds a loaded font with a populated glyph cache while the main
   * thread sweeps, then measures again after the sweep, then unloads it. */
  std::atomic<int> ready = 0, swept = 0, done = 0;
  Vector<std::thread> threads;
  for (int t = 0; t < workers; t++) {
    threads.append(std::thread([&]() {
      for (int round = 0; round < rounds; round++) {
        const int id = BLF_load_unique(path.c_str());
        BLF_size(id, 12.0f);
        if (id == -1 || BLF_width(id, "Angelo", 6) <= 0.0f) {
          failed++;
        }
        ready++;
        while (swept.load() <= round) {
          std::this_thread::yield();
        }
        if (id != -1 && (BLF_width(id, "Angelo", 6) <= 0.0f || !BLF_unload_id(id))) {
          failed++;
        }
        done++;
      }
    }));
  }
  for (int round = 0; round < rounds; round++) {
    while (ready.load() < workers * (round + 1)) {
      std::this_thread::yield();
    }
    EXPECT_GE(loaded_font_count(), loaded_before + workers); /* All workers hold a font now. */
    for (int i = 0; i < 20; i++) {
      BLF_cache_clear();
    }
    swept++;
  }
  for (std::thread &thread : threads) {
    thread.join();
  }
  EXPECT_EQ(done.load(), workers * rounds);
  EXPECT_EQ(failed.load(), 0);
  /* Every worker font was released: the same slots are in use as before. */
  EXPECT_EQ(loaded_font_count(), loaded_before);
}

TEST_F(AngeloBlfLoadTest, a_unique_font_is_released_only_by_its_owner)
{
  const std::string path = angelo_font_path("Ahem.ttf");
  const int unique = BLF_load_unique(path.c_str());
  ASSERT_NE(unique, -1);
  /* Not shared by a lookup by path. */
  EXPECT_FALSE(BLF_is_loaded(path.c_str()));
  const int shared = BLF_load(path.c_str());
  ASSERT_NE(shared, -1);
  EXPECT_NE(shared, unique);
  /* Unloading by path releases the shared instance only. */
  BLF_unload(path.c_str());
  EXPECT_FALSE(BLF_is_loaded_id(shared));
  EXPECT_TRUE(BLF_is_loaded_id(unique));
  /* Neither the interface's reload nor a file load's reset releases it. */
  BLF_unload_all();
  EXPECT_TRUE(BLF_is_loaded_id(unique));
  const int interface_default = BLF_load(angelo_font_path("Roboto.ttf").c_str());
  ASSERT_NE(interface_default, -1);
  BLF_default_set(interface_default);
  BLF_reset_fonts();
  EXPECT_TRUE(BLF_is_loaded_id(unique));
  BLF_default_set(-1);
  BLF_unload_id(interface_default);
  /* Its owner does. */
  EXPECT_TRUE(BLF_unload_id(unique));
  EXPECT_FALSE(BLF_is_loaded_id(unique));
}

/** The font a missing glyph is taken from, starting at `fontid`. */
static int fallback_font_for(const int fontid, const uint charcode)
{
  std::scoped_lock lock(ft_lib_mutex);
  FontBLF *font = global_font[fontid];
  if (blf_glyph_index_from_charcode(&font, charcode) == 0) {
    return -1;
  }
  for (int i = 0; i < BLF_MAX_FONT; i++) {
    if (global_font[i] == font) {
      return i;
    }
  }
  return -1;
}

TEST_F(AngeloBlfLoadTest, glyph_fallback_draws_only_from_the_fallback_stack)
{
  /* Ahem has no Cyrillic; Roboto has. */
  const uint cyrillic_zhe = 0x0416;
  const std::string roboto = angelo_font_path("Roboto.ttf");
  const int primary = BLF_load(angelo_font_path("Ahem.ttf").c_str());
  ASSERT_NE(primary, -1);

  /* A unique font marked as a default font, as the render stamps' and a String to Image node's
   * built-in font are: another thread may be drawing with it. */
  const int unique = BLF_load_unique(roboto.c_str());
  ASSERT_NE(unique, -1);
  BLF_enable(unique, BLF_DEFAULT);
  /* A shared font marked as a default font (a script's or the interface's): someone draws with it.
   */
  const int shared = BLF_load(roboto.c_str());
  ASSERT_NE(shared, -1);
  BLF_enable(shared, BLF_DEFAULT);
  EXPECT_EQ(fallback_font_for(primary, cyrillic_zhe), -1);

  /* The fallback stack's own instance of the same file is the candidate. */
  const int stack = BLF_load_fallback(roboto.c_str(), BLF_NONE);
  ASSERT_NE(stack, -1);
  EXPECT_EQ(fallback_font_for(primary, cyrillic_zhe), stack);

  EXPECT_TRUE(BLF_unload_id(stack));
  EXPECT_TRUE(BLF_unload_id(shared));
  EXPECT_TRUE(BLF_unload_id(unique));
  EXPECT_TRUE(BLF_unload_id(primary));
}

TEST_F(AngeloBlfLoadTest, memory_fonts_share_only_the_same_bytes_and_hold_a_reference)
{
  size_t size = 0;
  void *bytes = BLI_file_read_binary_as_mem(angelo_font_path("Ahem.ttf").c_str(), 0, &size);
  ASSERT_NE(bytes, nullptr);
  const uchar *mem = own(bytes);
  void *other_bytes = MEM_new_uninitialized(size, __func__);
  memcpy(other_bytes, bytes, size);
  const uchar *other_mem = own(other_bytes);

  /* A unique memory font is not found by name. */
  const int unique = BLF_load_mem_unique("AngeloMem", mem, int(size));
  ASSERT_NE(unique, -1);
  EXPECT_FALSE(BLF_is_loaded_mem("AngeloMem"));

  /* Two loads of the same name and bytes share one font, each with its own reference. */
  const int shared = BLF_load_mem("AngeloMem", mem, int(size));
  ASSERT_NE(shared, -1);
  EXPECT_NE(shared, unique);
  EXPECT_EQ(BLF_load_mem("AngeloMem", mem, int(size)), shared);
  EXPECT_FALSE(BLF_unload_id(shared)); /* The first release leaves the second caller's font. */
  EXPECT_TRUE(BLF_is_loaded_id(shared));

  /* The same name with other bytes is another font. */
  const int other = BLF_load_mem("AngeloMem", other_mem, int(size));
  ASSERT_NE(other, -1);
  EXPECT_NE(other, shared);

  /* The same name and address with another valid length is another font (the font file followed
   * by padding parses the same); no length is refused. */
  void *padded_bytes = MEM_new_zeroed(size + 64, __func__);
  memcpy(padded_bytes, bytes, size);
  const uchar *padded = own(padded_bytes);
  const int exact = BLF_load_mem("AngeloPadded", padded, int(size));
  const int longer = BLF_load_mem("AngeloPadded", padded, int(size) + 64);
  ASSERT_NE(exact, -1);
  ASSERT_NE(longer, -1);
  EXPECT_NE(exact, longer);
  EXPECT_TRUE(BLF_unload_id(longer));
  EXPECT_TRUE(BLF_unload_id(exact));
  EXPECT_EQ(BLF_load_mem("AngeloMem", mem, 0), -1);
  EXPECT_EQ(BLF_load_mem("AngeloMem", mem, -1), -1);

  EXPECT_TRUE(BLF_unload_id(other));
  EXPECT_TRUE(BLF_unload_id(shared));
  EXPECT_TRUE(BLF_unload_id(unique));
}

TEST_F(AngeloBlfLoadTest, slot_zero_is_only_the_interface_font)
{
  const std::string path = angelo_font_path("Ahem.ttf");
  /* Nothing but the interface's font takes slot 0, even when it is free. */
  const int unique = BLF_load_unique(path.c_str());
  const int shared = BLF_load(angelo_font_path("Roboto.ttf").c_str());
  ASSERT_NE(unique, -1);
  ASSERT_NE(shared, -1);
  EXPECT_NE(unique, 0);
  EXPECT_NE(shared, 0);
  EXPECT_EQ(BLF_load_interface(path.c_str(), BLF_NONE), 0);
  /* Released and loaded again (an interface reload), it is font 0 again. */
  EXPECT_TRUE(BLF_unload_id(0));
  const int worker = BLF_load_unique(path.c_str());
  ASSERT_NE(worker, -1);
  EXPECT_NE(worker, 0);
  EXPECT_EQ(BLF_load_interface(path.c_str(), BLF_NONE), 0);
  EXPECT_TRUE(BLF_unload_id(0));
  EXPECT_TRUE(BLF_unload_id(worker));
  EXPECT_TRUE(BLF_unload_id(shared));
  EXPECT_TRUE(BLF_unload_id(unique));
  EXPECT_EQ(loaded_font_count(), 0);
}

TEST_F(AngeloBlfLoadTest, the_first_font_is_replaced_in_one_step_or_kept)
{
  const std::string path = angelo_font_path("Ahem.ttf");
  const int first = BLF_load_unique(path.c_str());
  ASSERT_GT(first, 0);
  BLF_size(first, 11.0f);
  const float width = BLF_width(first, "Angelo", 6);
  ASSERT_GT(width, 0.0f);
  ASSERT_TRUE(BLF_interface_font_set_first(first));
  EXPECT_TRUE(BLF_is_loaded_id(0));
  BLF_size(0, 11.0f);
  EXPECT_EQ(BLF_width(0, "Angelo", 6), width) << "the same font, measuring the same, as font 0";
  EXPECT_FALSE(BLF_is_loaded_id(first)); /* Moved, not copied. */

  /* A replacement takes slot 0 in one step; the previous first font is freed. */
  const int next = BLF_load_unique(angelo_font_path("Roboto.ttf").c_str());
  ASSERT_GT(next, 0);
  const int loaded = loaded_font_count();
  ASSERT_TRUE(BLF_interface_font_set_first(next));
  EXPECT_TRUE(BLF_is_loaded_id(0));
  EXPECT_FALSE(BLF_is_loaded_id(next));
  EXPECT_EQ(loaded_font_count(), loaded - 1);

  /* Nothing to move (a failed load, a shared font): font 0 stays. */
  EXPECT_FALSE(BLF_interface_font_set_first(-1));
  const int shared = BLF_load(path.c_str());
  ASSERT_GT(shared, 0);
  EXPECT_FALSE(BLF_interface_font_set_first(shared));
  EXPECT_TRUE(BLF_is_loaded_id(0));
  EXPECT_TRUE(BLF_is_loaded_id(shared));
  EXPECT_TRUE(BLF_unload_id(shared));
  EXPECT_TRUE(BLF_unload_id(0));
}

TEST_F(AngeloBlfLoadTest, a_font_that_cannot_be_sized_says_so)
{
  const int id = BLF_load_unique(angelo_font_path("Ahem.ttf").c_str());
  ASSERT_NE(id, -1);
  EXPECT_TRUE(BLF_size_checked(id, 12.0f));
  EXPECT_FALSE(BLF_size_checked(-1, 12.0f));
  EXPECT_TRUE(BLF_unload_id(id));
  EXPECT_FALSE(BLF_size_checked(id, 12.0f));
}

/** Sets an environment variable for one test and restores it after. */
class ScopedEnv {
  std::string name_, previous_;
  bool had_ = false;

 public:
  ScopedEnv(const char *name, const char *value) : name_(name)
  {
    if (const char *previous = BLI_getenv(name)) {
      had_ = true;
      previous_ = previous;
    }
    BLI_setenv(name, value);
  }
  ~ScopedEnv()
  {
    BLI_setenv(name_.c_str(), had_ ? previous_.c_str() : nullptr);
  }
};

TEST_F(AngeloBlfLoadTest, the_fallback_stack_loads_once_per_session)
{
  /* The build's bundled fonts folder (bin/<version>/datafiles/fonts), as Blender finds it; the
   * user folder variable has priority, so both point there. */
  char datafiles[FILE_MAX];
  BLI_path_join(
      datafiles, sizeof(datafiles), tests::flags_test_release_dir().c_str(), "datafiles");
  ScopedEnv user("BLENDER_USER_DATAFILES", datafiles);
  ScopedEnv system("BLENDER_SYSTEM_DATAFILES", datafiles);

  BLF_load_font_stack();
  const int stack = loaded_font_count();
  EXPECT_GT(stack, 1) << "the bundled fonts folder at " << datafiles;
  /* The default font is a candidate: Ahem's missing Cyrillic comes from the stack. */
  const int primary = BLF_load_unique(angelo_font_path("Ahem.ttf").c_str());
  ASSERT_NE(primary, -1);
  const int candidate = fallback_font_for(primary, 0x0416);
  EXPECT_NE(candidate, -1);
  /* Interface reloads ask again: nothing added or replaced, the same candidate. */
  BLF_load_font_stack();
  BLF_load_font_stack();
  EXPECT_EQ(loaded_font_count(), stack + 1);
  EXPECT_EQ(fallback_font_for(primary, 0x0416), candidate);
  EXPECT_TRUE(BLF_unload_id(primary));
  /* A new session (exit, init) loads it again. */
  BLF_exit();
  BLF_init();
  EXPECT_EQ(loaded_font_count(), 0);
  BLF_load_font_stack();
  EXPECT_EQ(loaded_font_count(), stack);
}

TEST_F(AngeloBlfLoadTest, a_font_that_cannot_open_is_never_promoted)
{
  /* A damaged file named like a bundled font: published without opening (its coverage is known),
   * so only promotion's sizing finds it unusable. */
  const std::string bad = (scratch() / "Noto Sans CJK Regular.woff2").string();
  write_file(bad, "not a font");

  /* Before any font holds slot 0: refused and released, slot 0 stays empty. */
  const int damaged_first = BLF_load_unique(bad.c_str());
  ASSERT_NE(damaged_first, -1) << "published without opening";
  EXPECT_FALSE(BLF_interface_font_promote(damaged_first, 11.0f));
  EXPECT_FALSE(BLF_is_loaded_id(damaged_first));
  EXPECT_FALSE(BLF_is_loaded_id(0));

  const int good = BLF_load_unique(angelo_font_path("Roboto.ttf").c_str());
  ASSERT_TRUE(BLF_interface_font_promote(good, 11.0f));
  BLF_size(0, 11.0f);
  const float width = BLF_width(0, "Angelo", 6);
  EXPECT_GT(width, 0.0f);

  /* With a font in slot 0: refused and released, font 0 unchanged. */
  const int damaged = BLF_load_unique(bad.c_str());
  ASSERT_NE(damaged, -1);
  EXPECT_FALSE(BLF_interface_font_promote(damaged, 11.0f));
  EXPECT_FALSE(BLF_is_loaded_id(damaged)) << "a rejected candidate is released";
  BLF_size(0, 11.0f);
  EXPECT_EQ(BLF_width(0, "Angelo", 6), width) << "font 0 is the previous font, still usable";

  /* A usable replacement measures right after it takes font 0. */
  const int next = BLF_load_unique(angelo_font_path("Ahem.ttf").c_str());
  ASSERT_TRUE(BLF_interface_font_promote(next, 11.0f));
  BLF_size(0, 11.0f);
  EXPECT_GT(BLF_width(0, "Angelo", 6), 0.0f);
  EXPECT_TRUE(BLF_unload_id(0));
}

TEST_F(AngeloBlfLoadTest, a_damaged_monospaced_replacement_keeps_the_working_font)
{
  /* The interface's monospaced (and render stamp) reload, as style_init runs it: the working font
   * stays loaded until a replacement is known usable (BLF_keep_if_usable); a damaged replacement
   * (a file named like a bundled font, published without opening) is released and the working
   * font kept. */
  const std::string bad = (scratch() / "Noto Sans CJK Regular.woff2").string();
  write_file(bad, "not a font");
  const int working = BLF_keep_if_usable(BLF_load_unique(angelo_font_path("Ahem.ttf").c_str()),
                                         11.0f);
  ASSERT_NE(working, -1);
  const float width = BLF_width(working, "Angelo", 6);
  ASSERT_GT(width, 0.0f);

  const int loaded = loaded_font_count();
  const int damaged = BLF_load_unique(bad.c_str());
  ASSERT_NE(damaged, -1) << "published without opening";
  EXPECT_EQ(BLF_keep_if_usable(damaged, 11.0f), -1);
  EXPECT_FALSE(BLF_is_loaded_id(damaged)) << "the rejected replacement is released";
  EXPECT_EQ(loaded_font_count(), loaded);
  EXPECT_TRUE(BLF_is_loaded_id(working)) << "the working font is kept";
  EXPECT_EQ(BLF_width(working, "Angelo", 6), width);
  EXPECT_EQ(BLF_keep_if_usable(-1, 11.0f), -1);

  /* A usable replacement is kept, sized. */
  const int next = BLF_keep_if_usable(BLF_load_unique(angelo_font_path("Roboto.ttf").c_str()),
                                      11.0f);
  ASSERT_NE(next, -1);
  EXPECT_GT(BLF_width(next, "Angelo", 6), 0.0f);
  EXPECT_TRUE(BLF_unload_id(next));
  EXPECT_TRUE(BLF_unload_id(working));
}

TEST_F(AngeloBlfLoadTest, promotion_leaves_fonts_that_are_not_staged_untouched)
{
  const std::string path = angelo_font_path("Roboto.ttf");
  /* A fallback stack font, a font shared by two loads, font 0 itself, -1: none is sized, swapped
   * or released. */
  const int stack = BLF_load_fallback(path.c_str(), BLF_NONE);
  const int shared = BLF_load(angelo_font_path("Ahem.ttf").c_str());
  ASSERT_NE(stack, -1);
  ASSERT_NE(shared, -1);
  ASSERT_EQ(BLF_load(angelo_font_path("Ahem.ttf").c_str()), shared);
  EXPECT_FALSE(BLF_interface_font_promote(stack, 11.0f));
  EXPECT_FALSE(BLF_interface_font_promote(shared, 11.0f));
  EXPECT_FALSE(BLF_interface_font_promote(-1, 11.0f));
  EXPECT_FALSE(BLF_is_loaded_id(0));
  const int first = BLF_load_unique(path.c_str());
  ASSERT_TRUE(BLF_interface_font_promote(first, 11.0f));
  EXPECT_FALSE(BLF_interface_font_promote(0, 11.0f));
  EXPECT_TRUE(BLF_is_loaded_id(0));
  EXPECT_TRUE(BLF_is_loaded_id(stack));
  EXPECT_TRUE(BLF_is_loaded_id(shared));
  EXPECT_FALSE(BLF_unload_id(shared)); /* Still both references. */
  EXPECT_TRUE(BLF_unload_id(shared));
  EXPECT_TRUE(BLF_unload_id(stack));
  EXPECT_TRUE(BLF_unload_id(0));
}

TEST_F(AngeloBlfLoadTest, an_empty_first_stack_load_stays_empty_until_the_next_session)
{
  /* A fonts folder that exists but holds nothing: the session's one stack load finds nothing, and
   * a later reload (here with the real folder) does not publish candidates while text may be
   * drawn; the next session (exit, init) loads them. */
  const std::filesystem::path empty = scratch() / "datafiles";
  std::filesystem::create_directories(empty / "fonts");
  char real[FILE_MAX];
  BLI_path_join(real, sizeof(real), tests::flags_test_release_dir().c_str(), "datafiles");
  const int primary_before = BLF_load_unique(angelo_font_path("Ahem.ttf").c_str());
  ASSERT_NE(primary_before, -1);
  {
    ScopedEnv user("BLENDER_USER_DATAFILES", empty.string().c_str());
    ScopedEnv system("BLENDER_SYSTEM_DATAFILES", empty.string().c_str());
    BLF_load_font_stack();
    EXPECT_EQ(loaded_font_count(), 1);
  }
  {
    ScopedEnv user("BLENDER_USER_DATAFILES", real);
    ScopedEnv system("BLENDER_SYSTEM_DATAFILES", real);
    BLF_load_font_stack();
    EXPECT_EQ(loaded_font_count(), 1) << "once per session";
    EXPECT_EQ(fallback_font_for(primary_before, 0x0416), -1);
    BLF_exit();
    BLF_init();
    BLF_load_font_stack();
    EXPECT_GT(loaded_font_count(), 1);
    const int primary = BLF_load_unique(angelo_font_path("Ahem.ttf").c_str());
    ASSERT_NE(primary, -1);
    EXPECT_NE(fallback_font_for(primary, 0x0416), -1);
    EXPECT_TRUE(BLF_unload_id(primary));
  }
}

TEST_F(AngeloBlfLoadTest, cache_clear_while_fonts_are_loaded_and_released_unsynchronized)
{
  /* Registry changes racing the sweeps (the rendezvous test above parks the workers). */
  const std::string path = angelo_font_path("Ahem.ttf");
  const int loaded_before = loaded_font_count();
  constexpr int rounds = 200;
  std::atomic<int> failed = 0, done = 0;
  std::atomic<bool> sweeping = false;
  Vector<std::thread> threads;
  for (int t = 0; t < 3; t++) {
    threads.append(std::thread([&]() {
      while (!sweeping) { /* Start once the sweeps have. */
        std::this_thread::yield();
      }
      for (int round = 0; round < rounds; round++) {
        const int id = BLF_load_unique(path.c_str());
        BLF_size(id, 12.0f);
        if (id == -1 || BLF_width(id, "Angelo", 6) <= 0.0f || !BLF_unload_id(id)) {
          failed++;
        }
        done++;
      }
    }));
  }
  int sweeps = 0;
  sweeping = true;
  do {
    BLF_cache_clear();
    sweeps++;
  } while (done.load() < 3 * rounds);
  for (std::thread &thread : threads) {
    thread.join();
  }
  EXPECT_GT(sweeps, 0);
  EXPECT_EQ(failed.load(), 0);
  EXPECT_EQ(loaded_font_count(), loaded_before);
}

}  // namespace blender::tests
