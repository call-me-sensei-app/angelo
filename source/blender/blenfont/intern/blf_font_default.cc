/* SPDX-FileCopyrightText: 2011 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blf
 *
 * API for loading default font files.
 */

#include <cstdio>

#include "BLF_api.hh"

#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh" /* BLI_path_cmp is BLI_strcasecmp on Windows. */
#include "BLI_vector.hh"

#include "BKE_appdir.hh"

#ifdef WIN32
#  include "BLI_winstuff.hh"
#endif

namespace blender {

static int blf_load_font_default(const char *filename,
                                 const bool unique,
                                 const FontFlags private_flags = FontFlags(0))
{
  const std::optional<std::string> dir = BKE_appdir_folder_id(BLENDER_DATAFILES,
                                                              BLF_DATAFILES_FONTS_DIR);
  if (!dir.has_value()) {
    fprintf(stderr,
            "%s: 'fonts' data path not found for '%s', will not be able to display text\n",
            __func__,
            filename);
    return -1;
  }

  char filepath[FILE_MAX];
  BLI_path_join(filepath, sizeof(filepath), dir->c_str(), filename);

  if (private_flags) {
    return BLF_load_unique_flags(filepath, private_flags);
  }
  return (unique) ? BLF_load_unique(filepath) : BLF_load(filepath);
}

int BLF_load_default(const bool unique)
{
  int font_id = blf_load_font_default(BLF_DEFAULT_PROPORTIONAL_FONT, unique);
  BLF_enable(font_id, BLF_DEFAULT);
  return font_id;
}

int BLF_load_mono_default_private()
{
  return blf_load_font_default(
      BLF_DEFAULT_MONOSPACED_FONT, true, BLF_MONOSPACED | BLF_PRIVATE | BLF_NO_FALLBACK);
}

int BLF_load_mono_default(const bool unique)
{
  int font_id = blf_load_font_default(BLF_DEFAULT_MONOSPACED_FONT, unique);
  BLF_enable(font_id, BLF_MONOSPACED | BLF_DEFAULT);
  return font_id;
}

/**
 * Angelo: the glyph fallback stack owns its fonts (#BLF_load_fallback: unique, never shared by a
 * lookup, never anyone's primary font). It is loaded once per BLF session (until #BLF_exit) and
 * never changed while text may be drawn on other threads: no fallback candidate disappears under a
 * lookup and no glyph a font cached from it outlives it. Fonts added to the fonts folder are
 * picked up on the next start, as Blender's other bundled data. Main thread only.
 */
static Vector<int> &fallback_stack_fonts()
{
  static Vector<int> fonts;
  return fonts;
}

/** Whether this session's one stack load ran, even when it found no fonts (see above). */
static bool fallback_stack_loaded = false;

void blf_font_stack_forget()
{
  fallback_stack_fonts().clear();
  fallback_stack_loaded = false;
}

void BLF_load_font_stack()
{
  if (fallback_stack_loaded) {
    return;
  }
  /* Once per session even if nothing loads: candidates published one by one later, while other
   * threads draw, could leave glyphs cached as missing. A missing fonts folder needs a restart. */
  fallback_stack_loaded = true;
  const std::optional<std::string> dir = BKE_appdir_folder_id(BLENDER_DATAFILES,
                                                              BLF_DATAFILES_FONTS_DIR);
  if (!dir.has_value()) {
    fprintf(stderr,
            "Font data directory \"%s\" could not be detected!\n",
            BLF_DATAFILES_FONTS_DIR SEP_STR);
    return;
  }

  /* The default fonts first (fallback lookup follows the order of the font slots), then the rest
   * of the fonts folder. */
  Vector<std::pair<std::string, FontFlags>> wanted;
  auto want = [&](const std::string &filepath, const FontFlags flags) {
    for (const auto &item : wanted) {
      if (BLI_path_cmp(item.first.c_str(), filepath.c_str()) == 0) {
        return;
      }
    }
    wanted.append({filepath, flags});
  };
  char filepath[FILE_MAX];
  BLI_path_join(filepath, sizeof(filepath), dir->c_str(), BLF_DEFAULT_PROPORTIONAL_FONT);
  want(filepath, BLF_NONE);
  BLI_path_join(filepath, sizeof(filepath), dir->c_str(), BLF_DEFAULT_MONOSPACED_FONT);
  want(filepath, BLF_MONOSPACED);
  direntry *file_list;
  const uint file_list_num = BLI_filelist_dir_contents(dir->c_str(), &file_list);
  for (uint i = 0; i < file_list_num; i++) {
    if (S_ISDIR(file_list[i].s.st_mode)) {
      continue;
    }
    const char *path = file_list[i].path;
    if (BLI_path_extension_check_n(path, ".ttf", ".otf", ".woff", ".woff2", nullptr)) {
      want(path, BLF_NONE);
    }
  }
  BLI_filelist_free(file_list, file_list_num);

  for (const auto &[path, flags] : wanted) {
    if (!BLI_exists(path.c_str())) {
      continue;
    }
    const int fontid = BLF_load_fallback(path.c_str(), flags);
    if (fontid == -1) {
      fprintf(stderr, "Unable to load font: %s\n", path.c_str());
      continue;
    }
    fallback_stack_fonts().append(fontid);
  }
}

}  // namespace blender
