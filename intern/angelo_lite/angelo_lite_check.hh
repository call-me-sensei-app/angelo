/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <string>
#include <vector>

#include "angelo_gltf_core.hh"

namespace angelo::lite {

struct CheckOptions {
  double want_height = 0.0;
  double want_width = 0.0;
  double want_depth = 0.0;
  int want_tris = 0;
  std::vector<std::string> want_parts;
  std::string against_path;
  bool no_ground = false;
  bool no_texture = false;
  bool closed = false;
  std::string profile; /* "", "web", "mobile", "desktop", "unreal", "godot", "unity", "roblox" */
  int max_tris = 0;
  int max_texture = 0;
  double max_texture_mb = 0.0;
  int max_materials = 0;
  int max_draw_calls = 0;
  bool pow2 = false;
  bool check_humanoid = false;
  bool check_arkit = false;
  bool check_anim = false;
  int jobs = 0; /* 0 = auto */
};

struct CommandOutput {
  int exit_code = 0; /* 0 = clean, 1 = input unreadable, 2 = issues found, 80 = usage error */
  angelo::gltf::Json json;
};

/* Inspect full file inventory (no pixel decode unless header read fails). */
CommandOutput run_inspect(const std::string &path);

/* Check a single file (optionally --against another file). */
CommandOutput run_check_single(const std::string &path, const CheckOptions &opts);

/* Check multiple files / directories in parallel (--jobs N). */
CommandOutput run_check_many(const std::vector<std::string> &inputs, const CheckOptions &opts);

/* Measure AABB gap or overlap between two named parts. */
CommandOutput run_gap(const std::string &path,
                      const std::string &part_a,
                      const std::string &part_b,
                      double max_gap,
                      double max_overlap);

/* Per-part texel density (texels per meter) vs model median. */
CommandOutput run_density(const std::string &path, double tolerance);

/* Check LOD set: monotonic triangle counts, footprint preservation, and Hausdorff surface error. */
CommandOutput run_lods(const std::vector<std::string> &paths, double tolerance = 0.05);

/* Check 2D scene layout JSON (rotated OBB yaw overlaps + road overlaps). */
CommandOutput run_scene_check(const std::string &layout_path, const std::string &models_dir);

}  // namespace angelo::lite
