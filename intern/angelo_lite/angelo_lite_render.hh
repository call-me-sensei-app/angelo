/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <string>
#include <vector>

#include "angelo_lite_check.hh"

namespace angelo::lite {

struct ShotOptions {
  std::string out_path;
  int width = 512;
  int height = 512;
  std::string view = "three-quarter"; /* front, back, left, right, top, bottom, three-quarter, sheet */
  float azimuth_deg = 35.0f;
  float elevation_deg = 22.0f;
  bool has_custom_angles = false;
  float fov_deg = 38.0f;
  bool ortho = false;
  bool retro = false;
  bool dusk = false;
  bool flat = false;
  uint8_t bg[3] = {28, 31, 38};
  bool transparent_bg = false;
  int max_tex_side = 1024;
  bool return_png_bytes = false; /* used by MCP to attach base64 image */
  std::vector<uint8_t> *out_png_bytes = nullptr;
};

struct SilhouetteOptions {
  std::string against_path;
  std::string out_path;
  int size = 256;
  double min_iou = 0.0;
  bool return_png_bytes = false;
  std::vector<uint8_t> *out_png_bytes = nullptr;
};

struct RenderOptions {
  std::string models_dir;
  std::string out_path;
  int width = 640;
  int height = 360;
  float fov_deg = 50.0f;
  bool has_eye = false;
  float eye[3] = {0.0f, 10.0f, 20.0f};
  bool has_target = false;
  float target[3] = {0.0f, 0.0f, 0.0f};
  bool retro = false;
  bool dusk = false;
  bool fog = false;
  float fog_start = 40.0f;
  float fog_end = 160.0f;
  int orbit_frames = 0; /* >0 renders N orbit frames in parallel */
  int jobs = 0;
  int max_tex_side = 512;
  bool return_png_bytes = false;
  std::vector<uint8_t> *out_png_bytes = nullptr;
};

struct DiffOptions {
  std::string out_path;
  int threshold = 4;
  double max_changed_pct = -1.0;
  double max_mean_error = -1.0;
  bool return_png_bytes = false;
  std::vector<uint8_t> *out_png_bytes = nullptr;
};

CommandOutput run_shot(const std::string &path, const ShotOptions &opts);
CommandOutput run_silhouette(const std::string &path, const SilhouetteOptions &opts);
CommandOutput run_render(const std::string &layout_path, const RenderOptions &opts);
CommandOutput run_diff(const std::string &path_a, const std::string &path_b, const DiffOptions &opts);

}  // namespace angelo::lite
