/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

#include "angelo_gltf_core.hh"
#include "angelo_lite_cad.hh"
#include "angelo_lite_check.hh"
#include "angelo_lite_mcp.hh"
#include "angelo_lite_render.hh"
#include "angelo_lite_write.hh"

namespace {

using namespace angelo::gltf;
using namespace angelo::lite;

constexpr const char *kVersion = "4.0.3";

static bool parse_int_strict(const std::string &s, int &out)
{
  if (s.empty()) return false;
  try {
    size_t pos = 0;
    int v = std::stoi(s, &pos, 10);
    if (pos != s.size()) return false;
    out = v;
    return true;
  }
  catch (...) {
    return false;
  }
}

static bool parse_double_strict(const std::string &s, double &out)
{
  if (s.empty()) return false;
  try {
    size_t pos = 0;
    double v = std::stod(s, &pos);
    if (pos != s.size() || !std::isfinite(v)) return false;
    out = v;
    return true;
  }
  catch (...) {
    return false;
  }
}

static bool parse_float_strict(const std::string &s, float &out)
{
  double d = 0.0;
  if (!parse_double_strict(s, d)) return false;
  float f = static_cast<float>(d);
  if (!std::isfinite(f)) return false;
  out = f;
  return true;
}

static bool parse_size_wxh(const std::string &s, int &w, int &h)
{
  auto x = s.find('x');
  if (x == std::string::npos) x = s.find('X');
  if (x == std::string::npos) {
    int v = 0;
    if (!parse_int_strict(s, v) || v <= 0) return false;
    w = v;
    h = v;
    return true;
  }
  int pw = 0, ph = 0;
  if (!parse_int_strict(s.substr(0, x), pw) || !parse_int_strict(s.substr(x + 1), ph)) {
    return false;
  }
  if (pw <= 0 || ph <= 0) return false;
  w = pw;
  h = ph;
  return true;
}

static bool parse_footprint_wxd(const std::string &s, double &w, double &d)
{
  auto x = s.find('x');
  if (x == std::string::npos) x = s.find('X');
  if (x == std::string::npos) return false;
  double pw = 0.0, pd = 0.0;
  if (!parse_double_strict(s.substr(0, x), pw) || !parse_double_strict(s.substr(x + 1), pd)) {
    return false;
  }
  if (pw <= 0.0 || pd <= 0.0) return false;
  w = pw;
  d = pd;
  return true;
}

static bool parse_vec3_csv(const std::string &s, float out[3])
{
  size_t start = 0;
  for (int i = 0; i < 3; ++i) {
    size_t comma = s.find(',', start);
    if (i < 2 && comma == std::string::npos) return false;
    if (i == 2 && comma != std::string::npos) return false;
    std::string tok = (comma == std::string::npos) ? s.substr(start) : s.substr(start, comma - start);
    if (!parse_float_strict(tok, out[i])) return false;
    if (comma != std::string::npos) start = comma + 1;
  }
  return true;
}

static bool parse_rgb(const std::string &s, uint8_t rgb[3])
{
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
      if (hi < 0 || lo < 0) return false;
      rgb[i] = uint8_t((hi << 4) | lo);
    }
    return true;
  }
  float v[3];
  if (parse_vec3_csv(s, v)) {
    for (int i = 0; i < 3; ++i) rgb[i] = uint8_t(std::clamp(int(std::lround(v[i])), 0, 255));
    return true;
  }
  return false;
}

static bool is_valid_profile(std::string_view p)
{
  return p == "web" || p == "mobile" || p == "desktop" || p == "unreal" ||
         p == "godot" || p == "unity" || p == "roblox";
}

static bool is_valid_origin(std::string_view o)
{
  return o == "base" || o == "center" || o == "none";
}

static bool is_valid_filter(std::string_view f)
{
  return f == "box" || f == "bilinear" || f == "nearest";
}

static bool is_valid_view(std::string_view v)
{
  return v == "three-quarter" || v == "front" || v == "back" || v == "left" ||
         v == "right" || v == "top" || v == "bottom" || v == "sheet";
}

static int emit(const CommandOutput &out, bool pretty)
{
  if (pretty) {
    std::cout << out.json.dump(2, ' ', false, Json::error_handler_t::replace) << "\n";
  }
  else {
    std::cout << out.json.dump(-1, ' ', false, Json::error_handler_t::replace) << "\n";
  }
  return out.exit_code;
}

static int usage_error(const std::string &msg, bool pretty)
{
  CommandOutput out;
  out.exit_code = 80;
  out.json = {{"ok", false}, {"error", msg}};
  return emit(out, pretty);
}

static Json build_help_json()
{
  return {
      {"name", "angelo-lite"},
      {"version", kVersion},
      {"tier", "tier3-edge-native"},
      {"description", "Standalone C++20 glTF/GLB validator, optimizer, software renderer, and MCP server (zero Blender/Python/GPU)."},
      {"exit_codes", {{"0", "clean"}, {"1", "input_unreadable_or_io_error"}, {"2", "issues_found"}, {"80", "invalid_arguments"}}},
      {"commands",
       {
           {"inspect", "angelo-lite inspect <file>"},
           {"check", "angelo-lite check <file|dir>... [--profile web|mobile|desktop|unreal|godot|unity|roblox] [--against <ref>] [--want-height M] [--want-width M] [--want-depth M] [--footprint WxD] [--want-tris|--tris N] [--want-part|--part NAME] [--parts A,B,...] [--max-tris N] [--max-texture N] [--max-texture-mb F] [--max-materials N] [--max-draw-calls N] [--no-ground] [--no-texture] [--pow2] [--rig humanoid] [--morphs arkit] [--anim] [--closed] [--jobs N]"},
           {"fix", "angelo-lite fix <in> [<out> | -o <out>] [--origin base|center|none] [--height M | --scale F] [--no-verify]"},
           {"weld", "angelo-lite weld <in> [<out> | -o <out>] [--no-cache-opt]"},
           {"optimize", "angelo-lite optimize <in> [<out> | -o <out>] [--ratio F | --target-tris N] [--max-error F] [--unlock-borders] [--sloppy] [--no-cache-opt] [--no-overdraw-opt]"},
           {"shrink", "angelo-lite shrink <in> [<out> | -o <out>] [--max-texture N] [--filter box|bilinear|nearest]"},
           {"convert", "angelo-lite convert <in> [<out> | -o <out>] [--embed]"},
           {"gap", "angelo-lite gap <file> <part_a> <part_b> [--max-gap M] [--max-overlap M]"},
           {"density", "angelo-lite density <file> [--tolerance F]"},
           {"lods", "angelo-lite lods <lod0> <lod1> ... [--tolerance F]"},
           {"silhouette", "angelo-lite silhouette <file> [--against <ref>] [--out <png>] [--size N] [--min-iou F]"},
           {"shot", "angelo-lite shot <file> [--out <png>] [--view three-quarter|front|back|left|right|top|bottom|sheet] [--size WxH] [--azimuth DEG] [--elevation DEG] [--fov DEG] [--bg #RRGGBB|R,G,B] [--retro] [--dusk] [--flat] [--ortho] [--transparent]"},
           {"render", "angelo-lite render <layout.json> [--models-dir DIR] [--out PATH] [--size WxH] [--fov DEG] [--eye X,Y,Z] [--target X,Y,Z] [--retro] [--dusk] [--fog] [--fog-start M] [--fog-end M] [--orbit N] [--jobs N]"},
           {"diff", "angelo-lite diff <a.png> <b.png> [--out <diff.png>] [--threshold N] [--max-changed-pct F] [--max-mean-error F]"},
           {"scene", "angelo-lite scene <layout.json> [--models-dir DIR]"},
           {"cad", "angelo-lite cad <spec.json | -> [-o <out.glb>] [--spec '<json>'] (native C++ Manifold CSG -> GLB)"},
           {"mcp", "angelo-lite mcp (in-process JSON-RPC 2.0 MCP server on stdin/stdout)"},
           {"guide", "angelo-lite guide [--human]"},
           {"help-json", "angelo-lite help-json"},
           {"version", "angelo-lite version"},
       }},
  };
}

static void print_human_guide()
{
  std::cout <<
      "angelo-lite " << kVersion << " — Standalone Native C++20 3D Edge CLI & MCP Server\n\n"
      "Zero Blender, zero Python, zero GPU required. Runs in milliseconds.\n\n"
      "Common workflows:\n"
      "  angelo-lite inspect asset.glb\n"
      "  angelo-lite check asset.glb --profile unreal --rig humanoid --morphs arkit --anim\n"
      "  angelo-lite check ./assets/ --jobs 8 --profile mobile\n"
      "  angelo-lite fix raw.glb grounded.glb --origin base --height 1.75\n"
      "  angelo-lite weld draco_in.glb clean.glb\n"
      "  angelo-lite optimize hero.glb hero_lod1.glb --ratio 0.5 --max-error 0.02\n"
      "  angelo-lite shrink heavy.glb light.glb --max-texture 1024 --filter box\n"
      "  angelo-lite shot hero.glb --view sheet --size 1024x1024 --out sheet.png\n"
      "  angelo-lite silhouette v2.glb --against v1.glb --out sil_diff.png\n"
      "  angelo-lite render city.json --retro --dusk --orbit 24 --out frames/\n"
      "  angelo-lite mcp\n\n"
      "Exit codes: 0 = clean, 1 = unreadable/IO error, 2 = asset issues found, 80 = bad CLI arguments.\n"
      "Run `angelo-lite help-json` for machine-readable command schemas.\n";
}

}  // namespace

int main(int argc, char **argv)
{
  bool pretty = false;
  try {
    std::vector<std::string> args;
    args.reserve(size_t(argc));
    for (int i = 1; i < argc; ++i) {
      if (std::strcmp(argv[i], "--pretty") == 0) {
        pretty = true;
      }
      else {
        args.emplace_back(argv[i]);
      }
    }

    if (args.empty() || args[0] == "--help" || args[0] == "-h" || args[0] == "help") {
      print_human_guide();
      return 0;
    }

    const std::string cmd = args[0];
    auto take_val = [&](size_t &i, std::string &val) -> bool {
      if (i + 1 >= args.size()) return false;
      val = args[++i];
      return true;
    };

    if (cmd == "version" || cmd == "--version" || cmd == "-v") {
      CommandOutput out;
      out.exit_code = 0;
      out.json = {{"name", "angelo-lite"}, {"version", kVersion}, {"formats", {"glb", "gltf"}}, {"decoders", {"draco", "meshopt", "ktx2-header", "png", "jpeg", "webp"}}};
      return emit(out, pretty);
    }

    if (cmd == "help-json") {
      CommandOutput out;
      out.exit_code = 0;
      out.json = build_help_json();
      return emit(out, true);
    }

    if (cmd == "guide") {
      bool human = false;
      for (size_t i = 1; i < args.size(); ++i) {
        if (args[i] == "--human") human = true;
        else if (!args[i].empty() && args[i][0] == '-') return usage_error("unknown flag for guide: " + args[i], pretty);
      }
      if (human) {
        print_human_guide();
        return 0;
      }
      CommandOutput out;
      out.exit_code = 0;
      out.json = build_help_json();
      return emit(out, pretty);
    }

    if (cmd == "mcp") {
      return run_mcp_stdio();
    }

    if (cmd == "inspect") {
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        if (!args[i].empty() && args[i][0] == '-') return usage_error("unknown flag for inspect: " + args[i], pretty);
        pos.push_back(args[i]);
      }
      if (pos.empty()) return usage_error("usage: angelo-lite inspect <file>", pretty);
      return emit(run_inspect(pos[0]), pretty);
    }

    if (cmd == "check") {
      CheckOptions o;
      std::vector<std::string> inputs;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--profile") {
          if (!take_val(i, v)) return usage_error("missing value for --profile", pretty);
          if (!is_valid_profile(v)) return usage_error("unknown --profile value: " + v, pretty);
          o.profile = v;
        }
        else if (a == "--against") {
          if (!take_val(i, v)) return usage_error("missing value for --against", pretty);
          o.against_path = v;
        }
        else if (a == "--want-height" || a == "--height") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          if (!parse_double_strict(v, o.want_height) || o.want_height <= 0.0) {
            return usage_error("invalid " + a + ": " + v, pretty);
          }
        }
        else if (a == "--want-width" || a == "--width") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          if (!parse_double_strict(v, o.want_width) || o.want_width <= 0.0) {
            return usage_error("invalid " + a + ": " + v, pretty);
          }
        }
        else if (a == "--want-depth" || a == "--depth") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          if (!parse_double_strict(v, o.want_depth) || o.want_depth <= 0.0) {
            return usage_error("invalid " + a + ": " + v, pretty);
          }
        }
        else if (a == "--footprint") {
          if (!take_val(i, v)) return usage_error("missing value for --footprint", pretty);
          if (!parse_footprint_wxd(v, o.want_width, o.want_depth)) {
            return usage_error("invalid --footprint (expected WxD): " + v, pretty);
          }
        }
        else if (a == "--want-tris" || a == "--tris") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          if (!parse_int_strict(v, o.want_tris) || o.want_tris <= 0) {
            return usage_error("invalid " + a + ": " + v, pretty);
          }
        }
        else if (a == "--want-part" || a == "--part") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          o.want_parts.push_back(v);
        }
        else if (a == "--parts") {
          if (!take_val(i, v)) return usage_error("missing value for --parts", pretty);
          std::stringstream ss(v);
          std::string tok;
          while (std::getline(ss, tok, ',')) {
            if (!tok.empty()) o.want_parts.push_back(tok);
          }
        }
        else if (a == "--max-tris") {
          if (!take_val(i, v)) return usage_error("missing value for --max-tris", pretty);
          if (!parse_int_strict(v, o.max_tris) || o.max_tris <= 0) {
            return usage_error("invalid --max-tris: " + v, pretty);
          }
        }
        else if (a == "--max-texture") {
          if (!take_val(i, v)) return usage_error("missing value for --max-texture", pretty);
          if (!parse_int_strict(v, o.max_texture) || o.max_texture <= 0) {
            return usage_error("invalid --max-texture: " + v, pretty);
          }
        }
        else if (a == "--max-texture-mb") {
          if (!take_val(i, v)) return usage_error("missing value for --max-texture-mb", pretty);
          if (!parse_double_strict(v, o.max_texture_mb) || o.max_texture_mb <= 0.0) {
            return usage_error("invalid --max-texture-mb: " + v, pretty);
          }
        }
        else if (a == "--max-materials") {
          if (!take_val(i, v)) return usage_error("missing value for --max-materials", pretty);
          if (!parse_int_strict(v, o.max_materials) || o.max_materials <= 0) {
            return usage_error("invalid --max-materials: " + v, pretty);
          }
        }
        else if (a == "--max-draw-calls") {
          if (!take_val(i, v)) return usage_error("missing value for --max-draw-calls", pretty);
          if (!parse_int_strict(v, o.max_draw_calls) || o.max_draw_calls <= 0) {
            return usage_error("invalid --max-draw-calls: " + v, pretty);
          }
        }
        else if (a == "--jobs" || a == "-j") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          if (!parse_int_strict(v, o.jobs) || o.jobs < 0) {
            return usage_error("invalid --jobs: " + v, pretty);
          }
        }
        else if (a == "--no-ground") o.no_ground = true;
        else if (a == "--no-texture") o.no_texture = true;
        else if (a == "--closed") o.closed = true;
        else if (a == "--pow2") o.pow2 = true;
        else if (a == "--rig") {
          if (!take_val(i, v)) return usage_error("missing value for --rig", pretty);
          if (v == "humanoid") o.check_humanoid = true;
          else return usage_error("unknown --rig value: " + v, pretty);
        }
        else if (a == "--morphs") {
          if (!take_val(i, v)) return usage_error("missing value for --morphs", pretty);
          if (v == "arkit") o.check_arkit = true;
          else return usage_error("unknown --morphs value: " + v, pretty);
        }
        else if (a == "--anim") o.check_anim = true;
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for check: " + a, pretty);
        else inputs.push_back(a);
      }
      if (inputs.empty()) return usage_error("usage: angelo-lite check <file|dir>... [flags]", pretty);
      return emit(run_check_many(inputs, o), pretty);
    }

    if (cmd == "fix") {
      FixOptions o;
      std::string out_path;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--out" || a == "-o") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          out_path = v;
        }
        else if (a == "--origin") {
          if (!take_val(i, v)) return usage_error("missing value for --origin", pretty);
          if (!is_valid_origin(v)) return usage_error("invalid --origin (expected base|center|none): " + v, pretty);
          o.origin = v;
        }
        else if (a == "--height") {
          if (!take_val(i, v)) return usage_error("missing value for --height", pretty);
          if (!parse_double_strict(v, o.target_height) || o.target_height <= 0.0) {
            return usage_error("invalid --height: " + v, pretty);
          }
        }
        else if (a == "--scale") {
          if (!take_val(i, v)) return usage_error("missing value for --scale", pretty);
          if (!parse_double_strict(v, o.scale) || o.scale <= 0.0) {
            return usage_error("invalid --scale: " + v, pretty);
          }
        }
        else if (a == "--no-verify") o.verify = false;
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for fix: " + a, pretty);
        else pos.push_back(a);
      }
      if (out_path.empty() && pos.size() >= 2) out_path = pos[1];
      if (pos.empty() || out_path.empty()) {
        return usage_error("usage: angelo-lite fix <in> <out> [--origin base|center|none] [--height M|--scale F]", pretty);
      }
      return emit(run_fix(pos[0], out_path, o), pretty);
    }

    if (cmd == "weld") {
      WeldOptions o;
      std::string out_path;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--out" || a == "-o") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          out_path = v;
        }
        else if (a == "--no-cache-opt") o.optimize_cache = false;
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for weld: " + a, pretty);
        else pos.push_back(a);
      }
      if (out_path.empty() && pos.size() >= 2) out_path = pos[1];
      if (pos.empty() || out_path.empty()) return usage_error("usage: angelo-lite weld <in> <out>", pretty);
      return emit(run_weld(pos[0], out_path, o), pretty);
    }

    if (cmd == "optimize") {
      OptimizeOptions o;
      std::string out_path;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--out" || a == "-o") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          out_path = v;
        }
        else if (a == "--ratio" || a == "--lod-ratio") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          if (!parse_double_strict(v, o.ratio) || o.ratio <= 0.0 || o.ratio > 1.0) {
            return usage_error("invalid " + a + " (expected 0..1]: " + v, pretty);
          }
        }
        else if (a == "--target-tris") {
          if (!take_val(i, v)) return usage_error("missing value for --target-tris", pretty);
          if (!parse_int_strict(v, o.target_tris) || o.target_tris <= 0) {
            return usage_error("invalid --target-tris: " + v, pretty);
          }
        }
        else if (a == "--max-error") {
          if (!take_val(i, v)) return usage_error("missing value for --max-error", pretty);
          if (!parse_float_strict(v, o.max_error) || o.max_error < 0.0f) {
            return usage_error("invalid --max-error: " + v, pretty);
          }
        }
        else if (a == "--unlock-borders") o.lock_borders = false;
        else if (a == "--sloppy") o.sloppy = true;
        else if (a == "--no-cache-opt") o.optimize_cache = false;
        else if (a == "--no-overdraw-opt") o.optimize_overdraw = false;
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for optimize: " + a, pretty);
        else pos.push_back(a);
      }
      if (out_path.empty() && pos.size() >= 2) out_path = pos[1];
      if (pos.empty() || out_path.empty()) {
        return usage_error("usage: angelo-lite optimize <in> <out> [--ratio F|--target-tris N]", pretty);
      }
      return emit(run_optimize(pos[0], out_path, o), pretty);
    }

    if (cmd == "shrink") {
      ShrinkOptions o;
      std::string out_path;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--out" || a == "-o") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          out_path = v;
        }
        else if (a == "--max-texture") {
          if (!take_val(i, v)) return usage_error("missing value for --max-texture", pretty);
          if (!parse_int_strict(v, o.max_texture) || o.max_texture <= 0) {
            return usage_error("invalid --max-texture: " + v, pretty);
          }
        }
        else if (a == "--filter") {
          if (!take_val(i, v)) return usage_error("missing value for --filter", pretty);
          if (!is_valid_filter(v)) return usage_error("invalid --filter (expected box|bilinear|nearest): " + v, pretty);
          o.filter = v;
        }
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for shrink: " + a, pretty);
        else pos.push_back(a);
      }
      if (out_path.empty() && pos.size() >= 2) out_path = pos[1];
      if (pos.empty() || out_path.empty()) {
        return usage_error("usage: angelo-lite shrink <in> <out> [--max-texture N] [--filter box|bilinear|nearest]", pretty);
      }
      return emit(run_shrink(pos[0], out_path, o), pretty);
    }

    if (cmd == "convert") {
      ConvertOptions o;
      std::string out_path;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--out" || a == "-o") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          out_path = v;
        }
        else if (a == "--embed") o.embed = true;
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for convert: " + a, pretty);
        else pos.push_back(a);
      }
      if (out_path.empty() && pos.size() >= 2) out_path = pos[1];
      if (pos.empty() || out_path.empty()) return usage_error("usage: angelo-lite convert <in> <out> [--embed]", pretty);
      return emit(run_convert(pos[0], out_path, o), pretty);
    }

    if (cmd == "gap") {
      double max_gap = 0.05, max_overlap = 0.05;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--max-gap") {
          if (!take_val(i, v)) return usage_error("missing value for --max-gap", pretty);
          if (!parse_double_strict(v, max_gap)) return usage_error("invalid --max-gap: " + v, pretty);
        }
        else if (a == "--max-overlap") {
          if (!take_val(i, v)) return usage_error("missing value for --max-overlap", pretty);
          if (!parse_double_strict(v, max_overlap)) return usage_error("invalid --max-overlap: " + v, pretty);
        }
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for gap: " + a, pretty);
        else pos.push_back(a);
      }
      if (pos.size() < 3) return usage_error("usage: angelo-lite gap <file> <part_a> <part_b>", pretty);
      return emit(run_gap(pos[0], pos[1], pos[2], max_gap, max_overlap), pretty);
    }

    if (cmd == "density") {
      double tol = 2.0;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--tolerance") {
          if (!take_val(i, v)) return usage_error("missing value for --tolerance", pretty);
          if (!parse_double_strict(v, tol) || tol <= 0.0) {
            return usage_error("invalid --tolerance (must be > 0): " + v, pretty);
          }
        }
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for density: " + a, pretty);
        else pos.push_back(a);
      }
      if (pos.empty()) return usage_error("usage: angelo-lite density <file> [--tolerance F]", pretty);
      return emit(run_density(pos[0], tol), pretty);
    }

    if (cmd == "lods") {
      double tol = 0.05;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--tolerance") {
          if (!take_val(i, v)) return usage_error("missing value for --tolerance", pretty);
          if (!parse_double_strict(v, tol) || tol <= 0.0) {
            return usage_error("invalid --tolerance (must be > 0): " + v, pretty);
          }
        }
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for lods: " + a, pretty);
        else pos.push_back(a);
      }
      if (pos.size() < 2) return usage_error("usage: angelo-lite lods <lod0> <lod1> ... [--tolerance F]", pretty);
      return emit(run_lods(pos, tol), pretty);
    }

    if (cmd == "silhouette") {
      SilhouetteOptions o;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--against") {
          if (!take_val(i, v)) return usage_error("missing value for --against", pretty);
          o.against_path = v;
        }
        else if (a == "--out" || a == "-o") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          o.out_path = v;
        }
        else if (a == "--size") {
          if (!take_val(i, v)) return usage_error("missing value for --size", pretty);
          if (!parse_int_strict(v, o.size) || o.size <= 0) {
            return usage_error("invalid --size: " + v, pretty);
          }
        }
        else if (a == "--min-iou") {
          if (!take_val(i, v)) return usage_error("missing value for --min-iou", pretty);
          if (!parse_double_strict(v, o.min_iou) || o.min_iou < 0.0 || o.min_iou > 1.0) {
            return usage_error("invalid --min-iou (expected 0..1): " + v, pretty);
          }
        }
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for silhouette: " + a, pretty);
        else pos.push_back(a);
      }
      if (pos.empty()) return usage_error("usage: angelo-lite silhouette <file> [--against <ref>] [--out <png>]", pretty);
      return emit(run_silhouette(pos[0], o), pretty);
    }

    if (cmd == "shot") {
      ShotOptions o;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--out" || a == "-o") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          o.out_path = v;
        }
        else if (a == "--view") {
          if (!take_val(i, v)) return usage_error("missing value for --view", pretty);
          if (!is_valid_view(v)) return usage_error("invalid --view: " + v, pretty);
          o.view = v;
        }
        else if (a == "--size") {
          if (!take_val(i, v)) return usage_error("missing value for --size", pretty);
          if (!parse_size_wxh(v, o.width, o.height)) return usage_error("invalid --size: " + v, pretty);
        }
        else if (a == "--azimuth") {
          if (!take_val(i, v)) return usage_error("missing value for --azimuth", pretty);
          if (!parse_float_strict(v, o.azimuth_deg)) return usage_error("invalid --azimuth: " + v, pretty);
          o.has_custom_angles = true;
        }
        else if (a == "--elevation") {
          if (!take_val(i, v)) return usage_error("missing value for --elevation", pretty);
          if (!parse_float_strict(v, o.elevation_deg)) return usage_error("invalid --elevation: " + v, pretty);
          o.has_custom_angles = true;
        }
        else if (a == "--fov") {
          if (!take_val(i, v)) return usage_error("missing value for --fov", pretty);
          if (!parse_float_strict(v, o.fov_deg) || o.fov_deg <= 0.0f || o.fov_deg >= 180.0f) {
            return usage_error("invalid --fov: " + v, pretty);
          }
        }
        else if (a == "--bg") {
          if (!take_val(i, v)) return usage_error("missing value for --bg", pretty);
          if (!parse_rgb(v, o.bg)) return usage_error("invalid --bg color: " + v, pretty);
        }
        else if (a == "--ortho") o.ortho = true;
        else if (a == "--retro") o.retro = true;
        else if (a == "--dusk") o.dusk = true;
        else if (a == "--flat") o.flat = true;
        else if (a == "--transparent") o.transparent_bg = true;
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for shot: " + a, pretty);
        else pos.push_back(a);
      }
      if (pos.empty()) return usage_error("usage: angelo-lite shot <file> [--out <png>] [--view ...]", pretty);
      if (o.out_path.empty() && pos.size() >= 2) o.out_path = pos[1];
      return emit(run_shot(pos[0], o), pretty);
    }

    if (cmd == "render") {
      RenderOptions o;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--models-dir") {
          if (!take_val(i, v)) return usage_error("missing value for --models-dir", pretty);
          o.models_dir = v;
        }
        else if (a == "--out" || a == "-o") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          o.out_path = v;
        }
        else if (a == "--size") {
          if (!take_val(i, v)) return usage_error("missing value for --size", pretty);
          if (!parse_size_wxh(v, o.width, o.height)) return usage_error("invalid --size: " + v, pretty);
        }
        else if (a == "--fov") {
          if (!take_val(i, v)) return usage_error("missing value for --fov", pretty);
          if (!parse_float_strict(v, o.fov_deg) || o.fov_deg <= 0.0f || o.fov_deg >= 180.0f) {
            return usage_error("invalid --fov: " + v, pretty);
          }
        }
        else if (a == "--eye") {
          if (!take_val(i, v)) return usage_error("missing value for --eye", pretty);
          if (!parse_vec3_csv(v, o.eye)) return usage_error("invalid --eye: " + v, pretty);
          o.has_eye = true;
        }
        else if (a == "--target") {
          if (!take_val(i, v)) return usage_error("missing value for --target", pretty);
          if (!parse_vec3_csv(v, o.target)) return usage_error("invalid --target: " + v, pretty);
          o.has_target = true;
        }
        else if (a == "--fog-start") {
          if (!take_val(i, v)) return usage_error("missing value for --fog-start", pretty);
          if (!parse_float_strict(v, o.fog_start)) return usage_error("invalid --fog-start: " + v, pretty);
          o.fog = true;
        }
        else if (a == "--fog-end") {
          if (!take_val(i, v)) return usage_error("missing value for --fog-end", pretty);
          if (!parse_float_strict(v, o.fog_end)) return usage_error("invalid --fog-end: " + v, pretty);
          o.fog = true;
        }
        else if (a == "--orbit") {
          if (!take_val(i, v)) return usage_error("missing value for --orbit", pretty);
          if (!parse_int_strict(v, o.orbit_frames) || o.orbit_frames < 0) {
            return usage_error("invalid --orbit: " + v, pretty);
          }
        }
        else if (a == "--jobs" || a == "-j") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          if (!parse_int_strict(v, o.jobs) || o.jobs < 0) {
            return usage_error("invalid --jobs: " + v, pretty);
          }
        }
        else if (a == "--retro") o.retro = true;
        else if (a == "--dusk") o.dusk = true;
        else if (a == "--fog") o.fog = true;
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for render: " + a, pretty);
        else pos.push_back(a);
      }
      if (pos.empty()) return usage_error("usage: angelo-lite render <layout.json> [--out <png|dir>]", pretty);
      if (o.out_path.empty() && pos.size() >= 2) o.out_path = pos[1];
      return emit(run_render(pos[0], o), pretty);
    }

    if (cmd == "diff") {
      DiffOptions o;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--out" || a == "-o") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          o.out_path = v;
        }
        else if (a == "--threshold") {
          if (!take_val(i, v)) return usage_error("missing value for --threshold", pretty);
          if (!parse_int_strict(v, o.threshold) || o.threshold < 0) {
            return usage_error("invalid --threshold: " + v, pretty);
          }
        }
        else if (a == "--max-changed-pct") {
          if (!take_val(i, v)) return usage_error("missing value for --max-changed-pct", pretty);
          if (!parse_double_strict(v, o.max_changed_pct) || o.max_changed_pct < 0.0) {
            return usage_error("invalid --max-changed-pct: " + v, pretty);
          }
        }
        else if (a == "--max-mean-error") {
          if (!take_val(i, v)) return usage_error("missing value for --max-mean-error", pretty);
          if (!parse_double_strict(v, o.max_mean_error) || o.max_mean_error < 0.0) {
            return usage_error("invalid --max-mean-error: " + v, pretty);
          }
        }
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for diff: " + a, pretty);
        else pos.push_back(a);
      }
      if (pos.size() < 2) return usage_error("usage: angelo-lite diff <a.png> <b.png> [--out <diff.png>]", pretty);
      return emit(run_diff(pos[0], pos[1], o), pretty);
    }

    if (cmd == "scene") {
      std::string models_dir;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--models-dir") {
          if (!take_val(i, v)) return usage_error("missing value for --models-dir", pretty);
          models_dir = v;
        }
        else if (!a.empty() && a[0] == '-') return usage_error("unknown flag for scene: " + a, pretty);
        else pos.push_back(a);
      }
      if (pos.empty()) return usage_error("usage: angelo-lite scene <layout.json> [--models-dir DIR]", pretty);
      return emit(run_scene_check(pos[0], models_dir), pretty);
    }

    if (cmd == "cad") {
      std::string out_path, inline_spec;
      std::vector<std::string> pos;
      for (size_t i = 1; i < args.size(); ++i) {
        const std::string &a = args[i];
        std::string v;
        if (a == "--out" || a == "-o") {
          if (!take_val(i, v)) return usage_error("missing value for " + a, pretty);
          out_path = v;
        }
        else if (a == "--spec") {
          if (!take_val(i, v)) return usage_error("missing value for --spec", pretty);
          inline_spec = v;
        }
        else if (!a.empty() && a[0] == '-' && a != "-") return usage_error("unknown flag for cad: " + a, pretty);
        else pos.push_back(a);
      }
      if (!inline_spec.empty()) {
        if (out_path.empty() && !pos.empty()) out_path = pos[0];
        return emit(run_cad_json(Json::parse(inline_spec), out_path), pretty);
      }
      if (pos.empty()) return usage_error("usage: angelo-lite cad <spec.json | -> [-o <out.glb>] | --spec '<json>' -o <out.glb>", pretty);
      if (out_path.empty() && pos.size() >= 2) out_path = pos[1];
      return emit(run_cad_file(pos[0], out_path), pretty);
    }

    return usage_error("unknown command: " + cmd + " (run `angelo-lite guide --human`)", pretty);
  }
  catch (const std::exception &ex) {
    CommandOutput err_out;
    err_out.exit_code = 1;
    err_out.json = {{"ok", false}, {"error", ex.what()}};
    return emit(err_out, pretty);
  }
}
