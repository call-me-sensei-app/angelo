/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <string>

#include "angelo_lite_check.hh"

namespace angelo::lite {

struct ConvertOptions {
  bool embed = false; /* when writing .gltf, embed buffer as data URI instead of sibling .bin */
};

struct FixOptions {
  std::string origin = "base"; /* "base", "center", "none" */
  double target_height = 0.0;  /* >0 scales model so Y height == target_height */
  double scale = 0.0;          /* >0 explicit uniform scale factor */
  bool verify = true;          /* read-back verification after writing */
};

struct WeldOptions {
  bool optimize_cache = true;
};

struct OptimizeOptions {
  double ratio = 1.0;        /* triangle keep ratio (0.01..1.0); 1.0 = cache/fetch optimize only */
  int target_tris = 0;       /* optional global triangle target (overrides ratio when > 0) */
  float max_error = 0.02f;   /* meshopt relative simplification error threshold */
  bool lock_borders = true;
  bool sloppy = false;
  bool optimize_cache = true;
  bool optimize_overdraw = true;
};

struct ShrinkOptions {
  int max_texture = 1024;
  std::string filter = "box"; /* "box", "bilinear", "nearest" */
  bool preserve_alpha = true;
};

CommandOutput run_convert(const std::string &in_path, const std::string &out_path, const ConvertOptions &opts);
CommandOutput run_fix(const std::string &in_path, const std::string &out_path, const FixOptions &opts);
CommandOutput run_weld(const std::string &in_path, const std::string &out_path, const WeldOptions &opts);
CommandOutput run_optimize(const std::string &in_path, const std::string &out_path, const OptimizeOptions &opts);
CommandOutput run_shrink(const std::string &in_path, const std::string &out_path, const ShrinkOptions &opts);

}  // namespace angelo::lite
