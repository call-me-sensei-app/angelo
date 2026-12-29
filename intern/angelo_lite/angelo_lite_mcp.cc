/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "angelo_lite_mcp.hh"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#ifdef _WIN32
#  include <fcntl.h>
#  include <io.h>
#endif

#include "angelo_gltf_core.hh"
#include "angelo_lite_cad.hh"
#include "angelo_lite_check.hh"
#include "angelo_lite_render.hh"
#include "angelo_lite_write.hh"

namespace angelo::lite {
namespace {

using namespace angelo::gltf;

static std::string base64_encode(const std::vector<uint8_t> &buf)
{
  static const char kTab[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  std::string out;
  out.reserve(((buf.size() + 2) / 3) * 4);
  for (size_t i = 0; i < buf.size(); i += 3) {
    uint32_t v = uint32_t(buf[i]) << 16;
    if (i + 1 < buf.size()) v |= uint32_t(buf[i + 1]) << 8;
    if (i + 2 < buf.size()) v |= uint32_t(buf[i + 2]);
    out.push_back(kTab[(v >> 18) & 63]);
    out.push_back(kTab[(v >> 12) & 63]);
    out.push_back((i + 1 < buf.size()) ? kTab[(v >> 6) & 63] : '=');
    out.push_back((i + 2 < buf.size()) ? kTab[v & 63] : '=');
  }
  return out;
}

static Json make_tool_schema(const char *name, const char *desc, Json props, Json req = Json::array())
{
  return {
      {"name", name},
      {"description", desc},
      {"inputSchema",
       {
           {"type", "object"},
           {"properties", std::move(props)},
           {"required", std::move(req)},
       }},
  };
}

static Json build_tools_list()
{
  Json tools = Json::array();
  tools.push_back(make_tool_schema(
      "angelo_lite_inspect",
      "Inspect a glTF/GLB asset inventory (parts, bounds, triangles, materials, textures, rigs, morphs, animations) without booting Blender.",
      {{"path", {{"type", "string"}, {"description", "Path to .glb or .gltf file"}}}},
      {"path"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_check",
      "Validate one or more glTF/GLB files for geometry, grounding, scale, UV, texture, rig, ARKit morph, animation, and engine budget issues.",
      {
          {"path", {{"type", "string"}, {"description", "Single file or directory path"}}},
          {"paths", {{"type", "array"}, {"items", {{"type", "string"}}}, {"description", "Multiple file or directory paths"}}},
          {"profile", {{"type", "string"}, {"enum", {"web", "mobile", "desktop", "unreal", "godot", "unity", "roblox"}}}},
          {"against", {{"type", "string"}, {"description", "Reference glTF/GLB for regression comparison"}}},
          {"want_height", {{"type", "number"}}},
          {"want_width", {{"type", "number"}}},
          {"want_depth", {{"type", "number"}}},
          {"want_tris", {{"type", "integer"}}},
          {"want_parts", {{"type", "array"}, {"items", {{"type", "string"}}}}},
          {"max_tris", {{"type", "integer"}}},
          {"max_texture", {{"type", "integer"}}},
          {"max_texture_mb", {{"type", "number"}}},
          {"max_materials", {{"type", "integer"}}},
          {"max_draw_calls", {{"type", "integer"}}},
          {"no_ground", {{"type", "boolean"}}},
          {"no_texture", {{"type", "boolean"}}},
          {"closed", {{"type", "boolean"}}},
          {"pow2", {{"type", "boolean"}}},
          {"rig_humanoid", {{"type", "boolean"}}},
          {"morphs_arkit", {{"type", "boolean"}}},
          {"check_anim", {{"type", "boolean"}}},
          {"jobs", {{"type", "integer"}}},
      }));

  tools.push_back(make_tool_schema(
      "angelo_lite_fix",
      "Normalize model origin (base/center/none) and scale/height, writing a verified GLB/glTF.",
      {
          {"in_path", {{"type", "string"}}},
          {"out_path", {{"type", "string"}}},
          {"origin", {{"type", "string"}, {"enum", {"base", "center", "none"}}}},
          {"height", {{"type", "number"}}},
          {"scale", {{"type", "number"}}},
          {"verify", {{"type", "boolean"}}},
      },
      {"in_path", "out_path"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_weld",
      "Deduplicate identical vertices across all attributes, optimize vertex cache, and repack into a compact GLB (supports Draco and meshopt inputs).",
      {
          {"in_path", {{"type", "string"}}},
          {"out_path", {{"type", "string"}}},
          {"optimize_cache", {{"type", "boolean"}}},
      },
      {"in_path", "out_path"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_optimize",
      "Generate an optimized LOD or vertex-cache-optimized GLB using meshoptimizer.",
      {
          {"in_path", {{"type", "string"}}},
          {"out_path", {{"type", "string"}}},
          {"ratio", {{"type", "number"}, {"description", "Triangle keep ratio 0.01..1.0"}}},
          {"target_tris", {{"type", "integer"}}},
          {"max_error", {{"type", "number"}}},
          {"lock_borders", {{"type", "boolean"}}},
          {"sloppy", {{"type", "boolean"}}},
          {"optimize_cache", {{"type", "boolean"}}},
          {"optimize_overdraw", {{"type", "boolean"}}},
      },
      {"in_path", "out_path"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_shrink",
      "Downscale oversized textures in a glTF/GLB while preserving RGBA alpha transparency.",
      {
          {"in_path", {{"type", "string"}}},
          {"out_path", {{"type", "string"}}},
          {"max_texture", {{"type", "integer"}}},
          {"filter", {{"type", "string"}, {"enum", {"box", "bilinear", "nearest"}}}},
      },
      {"in_path", "out_path"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_convert",
      "Convert between .gltf and .glb formats.",
      {
          {"in_path", {{"type", "string"}}},
          {"out_path", {{"type", "string"}}},
          {"embed", {{"type", "boolean"}}},
      },
      {"in_path", "out_path"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_gap",
      "Measure the 3D AABB gap or overlap between two named parts in a glTF/GLB.",
      {
          {"path", {{"type", "string"}}},
          {"part_a", {{"type", "string"}}},
          {"part_b", {{"type", "string"}}},
          {"max_gap", {{"type", "number"}}},
          {"max_overlap", {{"type", "number"}}},
      },
      {"path", "part_a", "part_b"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_density",
      "Audit per-part texel density (texels/meter) relative to model median.",
      {
          {"path", {{"type", "string"}}},
          {"tolerance", {{"type", "number"}}},
      },
      {"path"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_lods",
      "Validate a LOD chain (monotonic triangle count, footprint match, Hausdorff surface error).",
      {
          {"paths", {{"type", "array"}, {"items", {{"type", "string"}}}}},
          {"tolerance", {{"type", "number"}, {"description", "Max drift fraction of LOD0 diagonal (default 0.05)"}}},
      },
      {"paths"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_silhouette",
      "Render 5 orthographic silhouette views, compute fill/symmetry, and optionally compare IoU against a reference asset.",
      {
          {"path", {{"type", "string"}}},
          {"against", {{"type", "string"}}},
          {"out_path", {{"type", "string"}}},
          {"size", {{"type", "integer"}}},
          {"min_iou", {{"type", "number"}}},
          {"return_image", {{"type", "boolean"}}},
      },
      {"path"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_shot",
      "Software-render a glTF/GLB preview or 2x2 contact sheet PNG without a GPU or Blender.",
      {
          {"path", {{"type", "string"}}},
          {"out_path", {{"type", "string"}}},
          {"view", {{"type", "string"}, {"enum", {"three-quarter", "front", "back", "left", "right", "top", "bottom", "sheet"}}}},
          {"width", {{"type", "integer"}}},
          {"height", {{"type", "integer"}}},
          {"azimuth", {{"type", "number"}}},
          {"elevation", {{"type", "number"}}},
          {"fov", {{"type", "number"}}},
          {"bg", {{"type", "array"}, {"items", {{"type", "integer"}}}, {"description", "Background RGB [r, g, b] 0..255"}}},
          {"transparent_bg", {{"type", "boolean"}}},
          {"retro", {{"type", "boolean"}}},
          {"dusk", {{"type", "boolean"}}},
          {"flat", {{"type", "boolean"}}},
          {"ortho", {{"type", "boolean"}}},
          {"return_image", {{"type", "boolean"}}},
      },
      {"path"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_render",
      "Software-render a multi-asset scene layout JSON (supports --retro, --dusk, --fog, and parallel --orbit frames).",
      {
          {"layout_path", {{"type", "string"}}},
          {"models_dir", {{"type", "string"}}},
          {"out_path", {{"type", "string"}}},
          {"width", {{"type", "integer"}}},
          {"height", {{"type", "integer"}}},
          {"fov", {{"type", "number"}}},
          {"eye", {{"type", "array"}, {"items", {{"type", "number"}}}, {"description", "Camera eye [x, y, z]"}}},
          {"target", {{"type", "array"}, {"items", {{"type", "number"}}}, {"description", "Camera target [x, y, z]"}}},
          {"retro", {{"type", "boolean"}}},
          {"dusk", {{"type", "boolean"}}},
          {"fog", {{"type", "boolean"}}},
          {"fog_start", {{"type", "number"}}},
          {"fog_end", {{"type", "number"}}},
          {"orbit", {{"type", "integer"}}},
          {"jobs", {{"type", "integer"}}},
          {"return_image", {{"type", "boolean"}}},
      },
      {"layout_path"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_cad",
      "Build watertight parametric/CSG solids (box, cylinder, sphere, cone, torus, extrude, revolve, union/difference/intersect/hull) via native C++ Manifold and write a binary .glb in milliseconds (zero Blender/Python/GPU).",
      {
          {"spec", {{"type", "object"}, {"description", "Parametric CSG tree or multi-part spec"}}},
          {"spec_path", {{"type", "string"}, {"description", "Optional path to JSON CAD spec file"}}},
          {"out_path", {{"type", "string"}, {"description", "Output .glb path"}}},
      }));

  tools.push_back(make_tool_schema(
      "angelo_lite_diff",
      "Compare two PNG/JPEG/WebP images pixel-by-pixel and optionally emit a visual diff image.",
      {
          {"a", {{"type", "string"}}},
          {"b", {{"type", "string"}}},
          {"out_path", {{"type", "string"}}},
          {"threshold", {{"type", "integer"}}},
          {"max_changed_pct", {{"type", "number"}}},
          {"max_mean_error", {{"type", "number"}}},
          {"return_image", {{"type", "boolean"}}},
      },
      {"a", "b"}));

  tools.push_back(make_tool_schema(
      "angelo_lite_scene",
      "Check a 2D scene layout JSON for rotated OBB overlaps and road intersections.",
      {
          {"layout_path", {{"type", "string"}}},
          {"models_dir", {{"type", "string"}}},
      },
      {"layout_path"}));

  return tools;
}

static std::string arg_str(const Json &args, const char *key, const std::string &def = {})
{
  auto it = args.find(key);
  if (it == args.end() || it->is_null()) return def;
  if (!it->is_string()) {
    throw std::invalid_argument(std::string("argument '") + key + "' must be a string");
  }
  return it->get<std::string>();
}

static int arg_int(const Json &args, const char *key, int def = 0)
{
  auto it = args.find(key);
  if (it == args.end() || it->is_null()) return def;
  if (it->is_boolean() || !it->is_number_integer()) {
    throw std::invalid_argument(std::string("argument '") + key + "' must be an integer");
  }
  if (it->is_number_unsigned()) {
    uint64_t u = it->get<uint64_t>();
    if (u > static_cast<uint64_t>(std::numeric_limits<int>::max())) {
      throw std::invalid_argument(std::string("argument '") + key + "' integer out of range");
    }
    return static_cast<int>(u);
  }
  int64_t v = it->get<int64_t>();
  if (v < std::numeric_limits<int>::min() || v > std::numeric_limits<int>::max()) {
    throw std::invalid_argument(std::string("argument '") + key + "' integer out of range");
  }
  return static_cast<int>(v);
}

static double arg_f64(const Json &args, const char *key, double def = 0.0)
{
  auto it = args.find(key);
  if (it == args.end() || it->is_null()) return def;
  if (it->is_boolean() || !it->is_number()) {
    throw std::invalid_argument(std::string("argument '") + key + "' must be a number");
  }
  double v = it->get<double>();
  if (!std::isfinite(v)) {
    throw std::invalid_argument(std::string("argument '") + key + "' must be finite");
  }
  return v;
}

static float arg_f32(const Json &args, const char *key, float def = 0.0f)
{
  double v = arg_f64(args, key, double(def));
  float f = static_cast<float>(v);
  if (!std::isfinite(f)) {
    throw std::invalid_argument(std::string("argument '") + key + "' out of float range");
  }
  return f;
}

static bool arg_bool(const Json &args, const char *key, bool def = false)
{
  auto it = args.find(key);
  if (it == args.end() || it->is_null()) return def;
  if (!it->is_boolean()) {
    throw std::invalid_argument(std::string("argument '") + key + "' must be a boolean");
  }
  return it->get<bool>();
}

static void arg_str_array(const Json &args, const char *key, std::vector<std::string> &out)
{
  auto it = args.find(key);
  if (it == args.end() || it->is_null()) return;
  if (!it->is_array()) {
    throw std::invalid_argument(std::string("argument '") + key + "' must be an array of strings");
  }
  for (const auto &el : *it) {
    if (!el.is_string()) {
      throw std::invalid_argument(std::string("argument '") + key + "' elements must be strings");
    }
    out.push_back(el.get<std::string>());
  }
}

static bool arg_has_non_null(const Json &args, const char *key)
{
  auto it = args.find(key);
  return it != args.end() && !it->is_null();
}

static bool arg_vec3(const Json &args, const char *key, float out[3])
{
  auto it = args.find(key);
  if (it == args.end() || it->is_null()) return false;
  if (!it->is_array() || it->size() != 3) {
    throw std::invalid_argument(std::string("argument '") + key + "' must be a 3-number array");
  }
  for (int i = 0; i < 3; ++i) {
    const auto &el = (*it)[size_t(i)];
    if (el.is_boolean() || !el.is_number()) {
      throw std::invalid_argument(std::string("argument '") + key + "' elements must be numbers");
    }
    double v = el.get<double>();
    if (!std::isfinite(v)) {
      throw std::invalid_argument(std::string("argument '") + key + "' elements must be finite");
    }
    out[i] = float(v);
  }
  return true;
}

static bool arg_rgb(const Json &args, const char *key, uint8_t rgb[3])
{
  auto it = args.find(key);
  if (it == args.end() || it->is_null()) return false;
  const auto &v = *it;
  if (v.is_array() && v.size() == 3) {
    for (int i = 0; i < 3; ++i) {
      const auto &el = v[size_t(i)];
      if (el.is_boolean() || !el.is_number()) {
        throw std::invalid_argument(std::string("argument '") + key + "' RGB elements must be numbers");
      }
      double c = el.get<double>();
      if (!std::isfinite(c)) {
        throw std::invalid_argument(std::string("argument '") + key + "' RGB elements must be finite");
      }
      rgb[i] = uint8_t(std::clamp(int(std::lround(c)), 0, 255));
    }
    return true;
  }
  if (v.is_string()) {
    const std::string s = v.get<std::string>();
    if (s.size() == 7 && s[0] == '#') {
      auto hex = [](char ch) -> int {
        if (ch >= '0' && ch <= '9') return ch - '0';
        if (ch >= 'a' && ch <= 'f') return 10 + (ch - 'a');
        if (ch >= 'A' && ch <= 'F') return 10 + (ch - 'A');
        return -1;
      };
      for (int i = 0; i < 3; ++i) {
        int hi = hex(s[size_t(1 + i * 2)]);
        int lo = hex(s[size_t(2 + i * 2)]);
        if (hi < 0 || lo < 0) {
          throw std::invalid_argument(std::string("argument '") + key + "' has invalid hex color");
        }
        rgb[i] = uint8_t((hi << 4) | lo);
      }
      return true;
    }
  }
  throw std::invalid_argument(std::string("argument '") + key + "' must be [r,g,b] or '#RRGGBB'");
}

static Json dispatch_tool_call(const std::string &name, const Json &args)
try {
  CommandOutput out;
  std::vector<uint8_t> png_bytes;

  if (name == "angelo_lite_inspect") {
    out = run_inspect(arg_str(args, "path"));
  }
  else if (name == "angelo_lite_check") {
    CheckOptions o;
    o.profile = arg_str(args, "profile");
    o.against_path = arg_str(args, "against");
    o.want_height = arg_f64(args, "want_height", 0.0);
    o.want_width = arg_f64(args, "want_width", 0.0);
    o.want_depth = arg_f64(args, "want_depth", 0.0);
    o.want_tris = arg_int(args, "want_tris", 0);
    o.max_tris = arg_int(args, "max_tris", 0);
    o.max_texture = arg_int(args, "max_texture", 0);
    o.max_texture_mb = arg_f64(args, "max_texture_mb", 0.0);
    o.max_materials = arg_int(args, "max_materials", 0);
    o.max_draw_calls = arg_int(args, "max_draw_calls", 0);
    o.no_ground = arg_bool(args, "no_ground", false);
    o.no_texture = arg_bool(args, "no_texture", false);
    o.closed = arg_bool(args, "closed", false);
    o.pow2 = arg_bool(args, "pow2", false);
    o.check_humanoid = arg_bool(args, "rig_humanoid", false);
    o.check_arkit = arg_bool(args, "morphs_arkit", false);
    o.check_anim = arg_bool(args, "check_anim", false);
    o.jobs = arg_int(args, "jobs", 0);
    arg_str_array(args, "want_parts", o.want_parts);
    std::vector<std::string> inputs;
    arg_str_array(args, "paths", inputs);
    std::string single_path = arg_str(args, "path");
    if (inputs.empty() && !single_path.empty()) {
      inputs.push_back(std::move(single_path));
    }
    if (inputs.empty()) {
      out.exit_code = 80;
      out.json = {{"ok", false}, {"error", "missing path or paths"}};
    }
    else {
      out = run_check_many(inputs, o);
    }
  }
  else if (name == "angelo_lite_fix") {
    FixOptions o;
    o.origin = arg_str(args, "origin", "base");
    o.target_height = arg_f64(args, "height", 0.0);
    o.scale = arg_f64(args, "scale", 0.0);
    o.verify = arg_bool(args, "verify", true);
    out = run_fix(arg_str(args, "in_path"), arg_str(args, "out_path"), o);
  }
  else if (name == "angelo_lite_weld") {
    WeldOptions o;
    o.optimize_cache = arg_bool(args, "optimize_cache", true);
    out = run_weld(arg_str(args, "in_path"), arg_str(args, "out_path"), o);
  }
  else if (name == "angelo_lite_optimize") {
    OptimizeOptions o;
    o.ratio = arg_f64(args, "ratio", 1.0);
    o.target_tris = arg_int(args, "target_tris", 0);
    o.max_error = arg_f32(args, "max_error", 0.02f);
    o.lock_borders = arg_bool(args, "lock_borders", true);
    o.sloppy = arg_bool(args, "sloppy", false);
    o.optimize_cache = arg_bool(args, "optimize_cache", true);
    o.optimize_overdraw = arg_bool(args, "optimize_overdraw", true);
    out = run_optimize(arg_str(args, "in_path"), arg_str(args, "out_path"), o);
  }
  else if (name == "angelo_lite_shrink") {
    ShrinkOptions o;
    o.max_texture = arg_int(args, "max_texture", 1024);
    o.filter = arg_str(args, "filter", "box");
    out = run_shrink(arg_str(args, "in_path"), arg_str(args, "out_path"), o);
  }
  else if (name == "angelo_lite_convert") {
    ConvertOptions o;
    o.embed = arg_bool(args, "embed", false);
    out = run_convert(arg_str(args, "in_path"), arg_str(args, "out_path"), o);
  }
  else if (name == "angelo_lite_gap") {
    out = run_gap(arg_str(args, "path"),
                  arg_str(args, "part_a"),
                  arg_str(args, "part_b"),
                  arg_f64(args, "max_gap", 0.05),
                  arg_f64(args, "max_overlap", 0.05));
  }
  else if (name == "angelo_lite_density") {
    out = run_density(arg_str(args, "path"), arg_f64(args, "tolerance", 2.0));
  }
  else if (name == "angelo_lite_lods") {
    std::vector<std::string> paths;
    arg_str_array(args, "paths", paths);
    out = run_lods(paths, arg_f64(args, "tolerance", 0.05));
  }
  else if (name == "angelo_lite_silhouette") {
    SilhouetteOptions o;
    o.against_path = arg_str(args, "against");
    o.out_path = arg_str(args, "out_path");
    o.size = arg_int(args, "size", 256);
    o.min_iou = arg_f64(args, "min_iou", 0.0);
    o.return_png_bytes = arg_bool(args, "return_image", true);
    o.out_png_bytes = &png_bytes;
    out = run_silhouette(arg_str(args, "path"), o);
  }
  else if (name == "angelo_lite_shot") {
    ShotOptions o;
    o.out_path = arg_str(args, "out_path");
    o.view = arg_str(args, "view", "three-quarter");
    o.width = arg_int(args, "width", 512);
    o.height = arg_int(args, "height", 512);
    if (arg_has_non_null(args, "azimuth") || arg_has_non_null(args, "elevation")) {
      o.has_custom_angles = true;
      o.azimuth_deg = arg_f32(args, "azimuth", 35.0f);
      o.elevation_deg = arg_f32(args, "elevation", 22.0f);
    }
    o.fov_deg = arg_f32(args, "fov", 38.0f);
    arg_rgb(args, "bg", o.bg);
    o.transparent_bg = arg_bool(args, "transparent_bg", false);
    o.retro = arg_bool(args, "retro", false);
    o.dusk = arg_bool(args, "dusk", false);
    o.flat = arg_bool(args, "flat", false);
    o.ortho = arg_bool(args, "ortho", false);
    o.return_png_bytes = arg_bool(args, "return_image", true);
    o.out_png_bytes = &png_bytes;
    out = run_shot(arg_str(args, "path"), o);
  }
  else if (name == "angelo_lite_render") {
    RenderOptions o;
    o.models_dir = arg_str(args, "models_dir");
    o.out_path = arg_str(args, "out_path");
    o.width = arg_int(args, "width", 640);
    o.height = arg_int(args, "height", 360);
    o.fov_deg = arg_f32(args, "fov", 50.0f);
    if (arg_vec3(args, "eye", o.eye)) o.has_eye = true;
    if (arg_vec3(args, "target", o.target)) o.has_target = true;
    o.retro = arg_bool(args, "retro", false);
    o.dusk = arg_bool(args, "dusk", false);
    o.fog = arg_bool(args, "fog", false);
    if (arg_has_non_null(args, "fog_start")) {
      o.fog_start = arg_f32(args, "fog_start", 40.0f);
      o.fog = true;
    }
    if (arg_has_non_null(args, "fog_end")) {
      o.fog_end = arg_f32(args, "fog_end", 160.0f);
      o.fog = true;
    }
    o.orbit_frames = arg_int(args, "orbit", 0);
    o.jobs = arg_int(args, "jobs", 0);
    o.return_png_bytes = (o.orbit_frames == 0) && arg_bool(args, "return_image", true);
    o.out_png_bytes = &png_bytes;
    out = run_render(arg_str(args, "layout_path"), o);
  }
  else if (name == "angelo_lite_diff") {
    DiffOptions o;
    o.out_path = arg_str(args, "out_path");
    o.threshold = arg_int(args, "threshold", 4);
    o.max_changed_pct = arg_f64(args, "max_changed_pct", -1.0);
    o.max_mean_error = arg_f64(args, "max_mean_error", -1.0);
    o.return_png_bytes = arg_bool(args, "return_image", true);
    o.out_png_bytes = &png_bytes;
    out = run_diff(arg_str(args, "a"), arg_str(args, "b"), o);
  }
  else if (name == "angelo_lite_scene") {
    out = run_scene_check(arg_str(args, "layout_path"), arg_str(args, "models_dir"));
  }
  else if (name == "angelo_lite_cad") {
    std::string out_p = arg_str(args, "out_path");
    if (args.contains("spec") && args["spec"].is_object()) {
      out = run_cad_json(args["spec"], out_p);
    }
    else if (args.contains("spec_path") && args["spec_path"].is_string()) {
      out = run_cad_file(args["spec_path"].get<std::string>(), out_p);
    }
    else {
      out = run_cad_json(args, out_p);
    }
  }
  else {
    return {
        {"content", Json::array({{{"type", "text"}, {"text", "Unknown tool: " + name}}})},
        {"isError", true},
    };
  }

  Json content = Json::array();
  content.push_back({{"type", "text"}, {"text", out.json.dump(-1, ' ', false, Json::error_handler_t::replace)}});
  if (!png_bytes.empty()) {
    content.push_back({
        {"type", "image"},
        {"mimeType", "image/png"},
        {"data", base64_encode(png_bytes)},
    });
  }
  return {
      {"content", std::move(content)},
      {"isError", out.exit_code == 1 || out.exit_code == 80},
  };
}
catch (const std::exception &ex) {
  return {
      {"content", Json::array({{{"type", "text"}, {"text", std::string("Tool execution error: ") + ex.what()}}})},
      {"isError", true},
  };
}

static bool ascii_istarts_with(std::string_view s, std::string_view prefix)
{
  if (s.size() < prefix.size()) return false;
  for (size_t i = 0; i < prefix.size(); ++i) {
    if (std::tolower(static_cast<unsigned char>(s[i])) !=
        std::tolower(static_cast<unsigned char>(prefix[i])))
    {
      return false;
    }
  }
  return true;
}

static bool parse_content_length(std::string_view val, size_t max_bytes, size_t &out_len)
{
  size_t i = 0;
  while (i < val.size() && (val[i] == ' ' || val[i] == '\t')) ++i;
  size_t end = val.size();
  while (end > i && (val[end - 1] == ' ' || val[end - 1] == '\t' || val[end - 1] == '\r')) --end;
  if (i >= end) return false;
  uint64_t acc = 0;
  for (size_t k = i; k < end; ++k) {
    char c = val[k];
    if (c < '0' || c > '9') return false;
    acc = acc * 10ULL + uint64_t(c - '0');
    if (acc > max_bytes) return false;
  }
  out_len = static_cast<size_t>(acc);
  return true;
}

static void write_rpc_response(const Json &resp, bool framed)
{
  std::string out_str = resp.dump(-1, ' ', false, Json::error_handler_t::replace);
  if (framed) {
    std::cout << "Content-Length: " << out_str.size() << "\r\n\r\n" << out_str << std::flush;
  }
  else {
    std::cout << out_str << "\n" << std::flush;
  }
}

}  // namespace

int run_mcp_stdio()
{
#ifdef _WIN32
  /* Switch stdin/stdout to binary mode so \r\n framing is not corrupted by CRT text translation. */
  _setmode(_fileno(stdin), _O_BINARY);
  _setmode(_fileno(stdout), _O_BINARY);
#endif
  std::ios::sync_with_stdio(false);
  std::cin.tie(nullptr);

  static constexpr size_t kMaxMcpPayloadBytes = 16ULL * 1024ULL * 1024ULL;

  std::string line;
  while (std::getline(std::cin, line)) {
    while (!line.empty() && (line.back() == '\r' || line.back() == '\n' || line.back() == ' ')) {
      line.pop_back();
    }
    if (line.empty()) continue;

    bool framed = false;
    std::string payload;
    if (ascii_istarts_with(line, "content-length:")) {
      framed = true;
      size_t len = 0;
      bool len_ok = parse_content_length(std::string_view(line).substr(15), kMaxMcpPayloadBytes, len);
      /* Consume remaining headers until blank line. */
      std::string hdr;
      bool got_blank = false;
      while (std::getline(std::cin, hdr)) {
        while (!hdr.empty() && (hdr.back() == '\r' || hdr.back() == '\n')) hdr.pop_back();
        if (hdr.empty()) {
          got_blank = true;
          break;
        }
      }
      if (!len_ok) {
        Json err = {
            {"jsonrpc", "2.0"},
            {"id", nullptr},
            {"error", {{"code", -32600}, {"message", "Invalid or oversized Content-Length (max 16 MiB)"}}},
        };
        write_rpc_response(err, true);
        break; /* Stream framing cannot be safely resynchronized after an invalid Content-Length. */
      }
      if (!got_blank) break;
      payload.resize(len);
      if (len > 0 && !std::cin.read(payload.data(), std::streamsize(len))) break;
    }
    else {
      if (line.size() > kMaxMcpPayloadBytes) {
        Json err = {
            {"jsonrpc", "2.0"},
            {"id", nullptr},
            {"error", {{"code", -32600}, {"message", "Request exceeds 16 MiB limit"}}},
        };
        write_rpc_response(err, false);
        continue;
      }
      payload = line;
    }

    Json req;
    try {
      req = Json::parse(payload);
    }
    catch (const std::exception &ex) {
      Json err = {
          {"jsonrpc", "2.0"},
          {"id", nullptr},
          {"error", {{"code", -32700}, {"message", std::string("Parse error: ") + ex.what()}}},
      };
      write_rpc_response(err, framed);
      continue;
    }
    if (!req.is_object()) {
      Json err = {
          {"jsonrpc", "2.0"},
          {"id", nullptr},
          {"error", {{"code", -32600}, {"message", "Invalid Request: expected JSON object"}}},
      };
      write_rpc_response(err, framed);
      continue;
    }

    /* Per JSON-RPC 2.0 §4.1: only requests omitting "id" are notifications ("id": null requires a reply). */
    bool has_id = req.contains("id");
    if (!has_id) {
      continue;
    }

    Json resp = {{"jsonrpc", "2.0"}, {"id", req["id"]}};
    try {
      if (!req.contains("method") || !req["method"].is_string()) {
        resp["error"] = {{"code", -32600}, {"message", "Invalid Request: missing string method"}};
      }
      else {
        std::string method = req["method"].get<std::string>();
        Json params = (req.contains("params") && req["params"].is_object()) ? req["params"] : Json::object();

        if (method == "initialize") {
          std::string pver = json_str(params, "protocolVersion", "2024-11-05");
          resp["result"] = {
              {"protocolVersion", pver},
              {"capabilities", {{"tools", {{"listChanged", false}}}}},
              {"serverInfo", {{"name", "angelo-lite"}, {"version", "4.0.2"}}},
              {"instructions",
               "Standalone C++20 glTF/GLB validator, optimizer, software renderer, and scene checker "
               "(zero Blender/Python/GPU required). Call tools/list to discover available angelo_lite_* tools."},
          };
        }
        else if (method == "ping") {
          resp["result"] = Json::object();
        }
        else if (method == "tools/list") {
          resp["result"] = {{"tools", build_tools_list()}};
        }
        else if (method == "resources/list") {
          resp["result"] = {{"resources", Json::array()}};
        }
        else if (method == "prompts/list") {
          resp["result"] = {{"prompts", Json::array()}};
        }
        else if (method == "tools/call") {
          if (!params.contains("name") || !params["name"].is_string()) {
            resp["error"] = {{"code", -32602}, {"message", "Invalid params: missing tool name"}};
          }
          else if (params.contains("arguments") && !params["arguments"].is_null() && !params["arguments"].is_object()) {
            resp["error"] = {{"code", -32602}, {"message", "Invalid params: arguments must be a JSON object"}};
          }
          else {
            std::string tname = params["name"].get<std::string>();
            Json targs = (params.contains("arguments") && params["arguments"].is_object()) ?
                             params["arguments"] :
                             Json::object();
            resp["result"] = dispatch_tool_call(tname, targs);
          }
        }
        else {
          resp["error"] = {{"code", -32601}, {"message", "Method not found: " + method}};
        }
      }
    }
    catch (const std::exception &ex) {
      resp.erase("result");
      resp["error"] = {{"code", -32603}, {"message", std::string("Internal error: ") + ex.what()}};
    }

    write_rpc_response(resp, framed);
  }
  return 0;
}

}  // namespace angelo::lite
