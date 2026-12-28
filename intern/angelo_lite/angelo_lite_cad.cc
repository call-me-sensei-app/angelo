/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "angelo_lite_cad.hh"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#ifdef WITH_MANIFOLD
#  include "manifold/manifold.h"
#endif

namespace angelo::lite {
namespace {

using angelo::gltf::Json;
using angelo::gltf::path_from_utf8;
namespace fs = std::filesystem;

constexpr double kPi = 3.14159265358979323846;

static double j_num(const Json &j, const char *key, double def)
{
  if (!j.is_object()) return def;
  auto it = j.find(key);
  if (it == j.end() || !it->is_number()) return def;
  double v = it->get<double>();
  return std::isfinite(v) ? v : def;
}

static int j_int(const Json &j, const char *key, int def)
{
  if (!j.is_object()) return def;
  auto it = j.find(key);
  if (it == j.end() || !it->is_number()) return def;
  return int(std::llround(it->get<double>()));
}

static bool j_bool(const Json &j, const char *key, bool def)
{
  if (!j.is_object()) return def;
  auto it = j.find(key);
  return (it != j.end() && it->is_boolean()) ? it->get<bool>() : def;
}

static std::string j_str(const Json &j, const char *key, const std::string &def = "")
{
  if (!j.is_object()) return def;
  auto it = j.find(key);
  return (it != j.end() && it->is_string()) ? it->get<std::string>() : def;
}

static bool j_vec3(const Json &j, const char *key, double out[3])
{
  if (!j.is_object()) return false;
  auto it = j.find(key);
  if (it == j.end()) return false;
  if (it->is_number()) {
    double s = it->get<double>();
    if (!std::isfinite(s)) return false;
    out[0] = out[1] = out[2] = s;
    return true;
  }
  if (!it->is_array() || it->size() != 3) return false;
  for (int i = 0; i < 3; ++i) {
    if (!(*it)[i].is_number()) return false;
    double v = (*it)[i].get<double>();
    if (!std::isfinite(v)) return false;
    out[i] = v;
  }
  return true;
}

static bool j_color4(const Json &j, const char *key, double out[4])
{
  if (!j.is_object()) return false;
  auto it = j.find(key);
  if (it == j.end() || !it->is_array() || (it->size() != 3 && it->size() != 4)) return false;
  for (size_t i = 0; i < it->size(); ++i) {
    if (!(*it)[i].is_number()) return false;
    out[i] = std::clamp((*it)[i].get<double>(), 0.0, 1.0);
  }
  if (it->size() == 3) out[3] = 1.0;
  return true;
}

#ifdef WITH_MANIFOLD

using manifold::Manifold;
using manifold::MeshGL;
using manifold::OpType;
using manifold::Polygons;
using manifold::SimplePolygon;
using manifold::vec2;
using manifold::vec3;

static Polygons parse_polygons(const Json &node)
{
  Polygons polys;
  auto it = node.find("polygons");
  if (it == node.end() || !it->is_array()) {
    auto pit = node.find("polygon");
    if (pit != node.end() && pit->is_array()) {
      SimplePolygon sp;
      for (const auto &pt : *pit) {
        if (pt.is_array() && pt.size() >= 2 && pt[0].is_number() && pt[1].is_number()) {
          sp.emplace_back(pt[0].get<double>(), pt[1].get<double>());
        }
      }
      if (sp.size() >= 3) polys.push_back(std::move(sp));
      return polys;
    }
    throw std::runtime_error("extrude/revolve requires 'polygons' (array of 2D point rings)");
  }
  for (const auto &ring : *it) {
    if (!ring.is_array()) continue;
    SimplePolygon sp;
    for (const auto &pt : ring) {
      if (pt.is_array() && pt.size() >= 2 && pt[0].is_number() && pt[1].is_number()) {
        sp.emplace_back(pt[0].get<double>(), pt[1].get<double>());
      }
    }
    if (sp.size() >= 3) polys.push_back(std::move(sp));
  }
  if (polys.empty()) {
    throw std::runtime_error("extrude/revolve requires at least one valid 2D polygon with >=3 points");
  }
  return polys;
}

static Manifold make_torus(double major_r, double minor_r, int major_seg, int minor_seg)
{
  major_seg = std::clamp(major_seg, 6, 256);
  minor_seg = std::clamp(minor_seg, 6, 128);
  SimplePolygon profile;
  profile.reserve(size_t(minor_seg));
  for (int i = 0; i < minor_seg; ++i) {
    double a = (2.0 * kPi * double(i)) / double(minor_seg);
    profile.emplace_back(major_r + minor_r * std::cos(a), minor_r * std::sin(a));
  }
  return Manifold::Revolve(Polygons{std::move(profile)}, major_seg, 360.0);
}

static Manifold apply_inline_transforms(Manifold m, const Json &node)
{
  double v[3];
  if (j_vec3(node, "scale", v)) {
    m = m.Scale(vec3(v[0], v[1], v[2]));
  }
  if (j_vec3(node, "mirror", v)) {
    m = m.Mirror(vec3(v[0], v[1], v[2]));
  }
  if (j_vec3(node, "rotate_deg", v) || j_vec3(node, "rotate", v)) {
    m = m.Rotate(v[0], v[1], v[2]);
  }
  if (j_vec3(node, "translate", v) || j_vec3(node, "location", v)) {
    m = m.Translate(vec3(v[0], v[1], v[2]));
  }
  int refine_n = j_int(node, "refine", 0);
  if (refine_n > 1) {
    m = m.Refine(std::min(refine_n, 16));
  }
  return m;
}

static Manifold eval_node(const Json &node, int depth = 0)
{
  if (depth > 32) {
    throw std::runtime_error("CSG tree depth exceeds limit (32)");
  }
  if (!node.is_object()) {
    throw std::runtime_error("CSG node must be a JSON object");
  }
  std::string kind = j_str(node, "op");
  if (kind.empty()) kind = j_str(node, "primitive");
  if (kind.empty()) kind = j_str(node, "type");
  std::transform(kind.begin(), kind.end(), kind.begin(), [](unsigned char c) { return char(std::tolower(c)); });

  Manifold m;
  if (kind == "box" || kind == "cube") {
    double sz[3] = {1.0, 1.0, 1.0};
    if (!j_vec3(node, "size", sz)) {
      sz[0] = j_num(node, "width", j_num(node, "x", 1.0));
      sz[1] = j_num(node, "depth", j_num(node, "y", 1.0));
      sz[2] = j_num(node, "height", j_num(node, "z", 1.0));
    }
    bool center = j_bool(node, "center", true);
    m = Manifold::Cube(vec3(sz[0], sz[1], sz[2]), center);
  }
  else if (kind == "cylinder" || kind == "cone") {
    double h = j_num(node, "height", 1.0);
    double r = j_num(node, "radius", 0.5);
    double r_low = j_num(node, "radius_bottom", j_num(node, "radius_low", r));
    double r_high = (kind == "cone") ? j_num(node, "radius_top", j_num(node, "radius_high", 0.0)) :
                                       j_num(node, "radius_top", j_num(node, "radius_high", r_low));
    int segs = std::clamp(j_int(node, "segments", 32), 3, 256);
    bool center = j_bool(node, "center", true);
    m = Manifold::Cylinder(h, r_low, r_high, segs, center);
  }
  else if (kind == "sphere") {
    double r = j_num(node, "radius", 0.5);
    int segs = std::clamp(j_int(node, "segments", 32), 4, 256);
    m = Manifold::Sphere(r, segs);
  }
  else if (kind == "torus") {
    double major_r = j_num(node, "major_radius", 1.0);
    double minor_r = j_num(node, "minor_radius", 0.25);
    int major_seg = j_int(node, "major_segments", j_int(node, "segments", 32));
    int minor_seg = j_int(node, "minor_segments", 16);
    m = make_torus(major_r, minor_r, major_seg, minor_seg);
  }
  else if (kind == "extrude") {
    Polygons polys = parse_polygons(node);
    double h = j_num(node, "height", 1.0);
    int divs = std::clamp(j_int(node, "divisions", 0), 0, 256);
    double twist = j_num(node, "twist_deg", 0.0);
    double sx = 1.0, sy = 1.0;
    auto st = node.find("scale_top");
    if (st != node.end()) {
      if (st->is_number()) sx = sy = st->get<double>();
      else if (st->is_array() && st->size() >= 2) {
        sx = (*st)[0].get<double>();
        sy = (*st)[1].get<double>();
      }
    }
    m = Manifold::Extrude(polys, h, divs, twist, vec2(sx, sy));
    if (j_bool(node, "center", false)) {
      m = m.Translate(vec3(0.0, 0.0, -0.5 * h));
    }
  }
  else if (kind == "revolve") {
    Polygons polys = parse_polygons(node);
    int segs = std::clamp(j_int(node, "segments", 32), 3, 256);
    double deg = j_num(node, "revolve_deg", 360.0);
    m = Manifold::Revolve(polys, segs, deg);
  }
  else if (kind == "union" || kind == "difference" || kind == "subtract" || kind == "intersect") {
    std::vector<Manifold> items;
    if (node.contains("base") && node["base"].is_object()) {
      items.push_back(eval_node(node["base"], depth + 1));
    }
    const char *list_key = node.contains("children") ? "children" :
                           (node.contains("cutters") ? "cutters" :
                                                       (node.contains("operands") ? "operands" : ""));
    if (list_key[0] != '\0' && node[list_key].is_array()) {
      for (const auto &ch : node[list_key]) {
        items.push_back(eval_node(ch, depth + 1));
      }
    }
    if (items.empty()) {
      throw std::runtime_error("boolean '" + kind + "' requires non-empty children/base+cutters");
    }
    if (kind == "union") {
      m = Manifold::BatchBoolean(items, OpType::Add);
    }
    else if (kind == "intersect") {
      m = Manifold::BatchBoolean(items, OpType::Intersect);
    }
    else {
      if (items.size() == 1) {
        m = items[0];
      }
      else {
        std::vector<Manifold> cutters(items.begin() + 1, items.end());
        Manifold cut_union = (cutters.size() == 1) ? cutters[0] : Manifold::BatchBoolean(cutters, OpType::Add);
        m = items[0] - cut_union;
      }
    }
  }
  else if (kind == "hull") {
    std::vector<Manifold> items;
    if (node.contains("children") && node["children"].is_array()) {
      for (const auto &ch : node["children"]) items.push_back(eval_node(ch, depth + 1));
    }
    else if (node.contains("child") && node["child"].is_object()) {
      items.push_back(eval_node(node["child"], depth + 1));
    }
    if (items.empty()) throw std::runtime_error("hull requires child or children");
    m = Manifold::Hull(items);
  }
  else if (kind == "transform" || kind == "translate" || kind == "rotate" || kind == "scale") {
    if (!node.contains("child") || !node["child"].is_object()) {
      throw std::runtime_error("transform node requires 'child'");
    }
    m = eval_node(node["child"], depth + 1);
  }
  else {
    throw std::runtime_error("unsupported CAD op/primitive: '" + kind + "'");
  }

  return apply_inline_transforms(std::move(m), node);
}

struct CadPartOut {
  std::string name;
  std::vector<float> positions; /* 3 floats/vert, glTF Y-up */
  std::vector<float> normals;   /* 3 floats/vert, glTF Y-up */
  std::vector<uint32_t> indices;
  float min_pos[3] = {0, 0, 0};
  float max_pos[3] = {0, 0, 0};
  std::string mat_name;
  double base_color[4] = {0.8, 0.8, 0.8, 1.0};
  double metallic = 0.0;
  double roughness = 0.5;
  bool has_material = false;
  double volume = 0.0;
  double surface_area = 0.0;
  bool watertight = false;
};

static CadPartOut extract_part(const std::string &name,
                               const Manifold &solid,
                               const Json *mat_json,
                               bool z_up_to_y_up,
                               double crease_deg)
{
  CadPartOut part;
  part.name = name;
  part.watertight = (solid.Status() == Manifold::Error::NoError) && !solid.IsEmpty();
  part.volume = solid.Volume();
  part.surface_area = solid.SurfaceArea();

  Manifold with_n = solid.CalculateNormals(0, crease_deg);
  MeshGL gl = with_n.GetMeshGL(0);
  const uint32_t stride = std::max<uint32_t>(3, gl.numProp);
  const size_t nverts = (stride > 0) ? (gl.vertProperties.size() / size_t(stride)) : 0;
  const bool has_norm = (stride >= 6);

  part.positions.resize(nverts * 3);
  part.normals.resize(nverts * 3);
  part.indices = gl.triVerts;

  float mn[3] = {std::numeric_limits<float>::infinity(),
                 std::numeric_limits<float>::infinity(),
                 std::numeric_limits<float>::infinity()};
  float mx[3] = {-std::numeric_limits<float>::infinity(),
                 -std::numeric_limits<float>::infinity(),
                 -std::numeric_limits<float>::infinity()};

  for (size_t i = 0; i < nverts; ++i) {
    const float x = gl.vertProperties[i * stride + 0];
    const float y = gl.vertProperties[i * stride + 1];
    const float z = gl.vertProperties[i * stride + 2];
    const float px = z_up_to_y_up ? x : x;
    const float py = z_up_to_y_up ? z : y;
    const float pz = z_up_to_y_up ? -y : z;
    part.positions[i * 3 + 0] = px;
    part.positions[i * 3 + 1] = py;
    part.positions[i * 3 + 2] = pz;
    mn[0] = std::min(mn[0], px); mn[1] = std::min(mn[1], py); mn[2] = std::min(mn[2], pz);
    mx[0] = std::max(mx[0], px); mx[1] = std::max(mx[1], py); mx[2] = std::max(mx[2], pz);

    float nx = has_norm ? gl.vertProperties[i * stride + 3] : 0.0f;
    float ny = has_norm ? gl.vertProperties[i * stride + 4] : 0.0f;
    float nz = has_norm ? gl.vertProperties[i * stride + 5] : 1.0f;
    float len = std::sqrt(nx * nx + ny * ny + nz * nz);
    if (len > 1e-12f) { nx /= len; ny /= len; nz /= len; }
    else { nx = 0.0f; ny = 0.0f; nz = 1.0f; }
    part.normals[i * 3 + 0] = z_up_to_y_up ? nx : nx;
    part.normals[i * 3 + 1] = z_up_to_y_up ? nz : ny;
    part.normals[i * 3 + 2] = z_up_to_y_up ? -ny : nz;
  }
  if (nverts > 0) {
    std::memcpy(part.min_pos, mn, sizeof(mn));
    std::memcpy(part.max_pos, mx, sizeof(mx));
  }

  if (mat_json && mat_json->is_object()) {
    part.has_material = true;
    part.mat_name = j_str(*mat_json, "name", name + "_Mat");
    j_color4(*mat_json, "base_color", part.base_color);
    part.metallic = std::clamp(j_num(*mat_json, "metallic", 0.0), 0.0, 1.0);
    part.roughness = std::clamp(j_num(*mat_json, "roughness", 0.5), 0.0, 1.0);
  }
  return part;
}

static size_t append_aligned(std::vector<uint8_t> &bin, const void *data, size_t nbytes)
{
  while ((bin.size() & 3u) != 0) bin.push_back(0);
  const size_t offset = bin.size();
  const auto *p = static_cast<const uint8_t *>(data);
  bin.insert(bin.end(), p, p + nbytes);
  while ((bin.size() & 3u) != 0) bin.push_back(0);
  return offset;
}

static uint64_t write_parts_glb(const std::vector<CadPartOut> &parts, const std::string &out_path)
{
  std::vector<uint8_t> bin;
  Json buffer_views = Json::array();
  Json accessors = Json::array();
  Json materials = Json::array();
  Json meshes = Json::array();
  Json nodes = Json::array();
  Json scene_nodes = Json::array();

  for (size_t idx = 0; idx < parts.size(); ++idx) {
    const CadPartOut &p = parts[idx];
    const size_t nverts = p.positions.size() / 3;
    const size_t nidx = p.indices.size();

    const size_t pos_off = append_aligned(bin, p.positions.data(), p.positions.size() * sizeof(float));
    const int pos_bv = int(buffer_views.size());
    buffer_views.push_back({{"buffer", 0}, {"byteOffset", pos_off}, {"byteLength", p.positions.size() * sizeof(float)}, {"target", 34962}});
    const int pos_acc = int(accessors.size());
    accessors.push_back({
        {"bufferView", pos_bv},
        {"componentType", 5126},
        {"count", nverts},
        {"type", "VEC3"},
        {"min", {p.min_pos[0], p.min_pos[1], p.min_pos[2]}},
        {"max", {p.max_pos[0], p.max_pos[1], p.max_pos[2]}},
    });

    const size_t nrm_off = append_aligned(bin, p.normals.data(), p.normals.size() * sizeof(float));
    const int nrm_bv = int(buffer_views.size());
    buffer_views.push_back({{"buffer", 0}, {"byteOffset", nrm_off}, {"byteLength", p.normals.size() * sizeof(float)}, {"target", 34962}});
    const int nrm_acc = int(accessors.size());
    accessors.push_back({
        {"bufferView", nrm_bv},
        {"componentType", 5126},
        {"count", nverts},
        {"type", "VEC3"},
    });

    int idx_acc = -1;
    if (nverts < 65535) {
      std::vector<uint16_t> idx16(nidx);
      for (size_t k = 0; k < nidx; ++k) idx16[k] = uint16_t(p.indices[k]);
      const size_t idx_off = append_aligned(bin, idx16.data(), idx16.size() * sizeof(uint16_t));
      const int idx_bv = int(buffer_views.size());
      buffer_views.push_back({{"buffer", 0}, {"byteOffset", idx_off}, {"byteLength", idx16.size() * sizeof(uint16_t)}, {"target", 34963}});
      idx_acc = int(accessors.size());
      accessors.push_back({{"bufferView", idx_bv}, {"componentType", 5123}, {"count", nidx}, {"type", "SCALAR"}});
    }
    else {
      const size_t idx_off = append_aligned(bin, p.indices.data(), p.indices.size() * sizeof(uint32_t));
      const int idx_bv = int(buffer_views.size());
      buffer_views.push_back({{"buffer", 0}, {"byteOffset", idx_off}, {"byteLength", p.indices.size() * sizeof(uint32_t)}, {"target", 34963}});
      idx_acc = int(accessors.size());
      accessors.push_back({{"bufferView", idx_bv}, {"componentType", 5125}, {"count", nidx}, {"type", "SCALAR"}});
    }

    Json prim = {
        {"attributes", {{"POSITION", pos_acc}, {"NORMAL", nrm_acc}}},
        {"indices", idx_acc},
        {"mode", 4},
    };
    if (p.has_material) {
      const int mat_idx = int(materials.size());
      materials.push_back({
          {"name", p.mat_name},
          {"pbrMetallicRoughness",
           {
               {"baseColorFactor", {p.base_color[0], p.base_color[1], p.base_color[2], p.base_color[3]}},
               {"metallicFactor", p.metallic},
               {"roughnessFactor", p.roughness},
           }},
      });
      prim["material"] = mat_idx;
    }

    const int mesh_idx = int(meshes.size());
    meshes.push_back({{"name", p.name}, {"primitives", Json::array({std::move(prim)})}});
    const int node_idx = int(nodes.size());
    nodes.push_back({{"name", p.name}, {"mesh", mesh_idx}});
    scene_nodes.push_back(node_idx);
  }

  Json gltf = {
      {"asset", {{"version", "2.0"}, {"generator", "Angelo-Lite 4.0.1 Native Manifold CAD"}}},
      {"scene", 0},
      {"scenes", Json::array({{{"name", "Scene"}, {"nodes", std::move(scene_nodes)}}})},
      {"nodes", std::move(nodes)},
      {"meshes", std::move(meshes)},
      {"accessors", std::move(accessors)},
      {"bufferViews", std::move(buffer_views)},
      {"buffers", Json::array({{{"byteLength", bin.size()}}})},
  };
  if (!materials.empty()) gltf["materials"] = std::move(materials);

  std::string json_str = gltf.dump(-1, ' ', false, Json::error_handler_t::replace);
  while ((json_str.size() & 3u) != 0) json_str.push_back(' ');
  while ((bin.size() & 3u) != 0) bin.push_back(0);

  const uint32_t json_len = uint32_t(json_str.size());
  const uint32_t bin_len = uint32_t(bin.size());
  const uint32_t total_len = 12u + 8u + json_len + 8u + bin_len;

  const fs::path dst = path_from_utf8(out_path);
  if (dst.has_parent_path()) {
    std::error_code ec;
    fs::create_directories(dst.parent_path(), ec);
  }
  std::ofstream ofs(dst, std::ios::binary | std::ios::trunc);
  if (!ofs) throw std::runtime_error("cannot open output GLB for writing: " + out_path);

  auto write_u32 = [&](uint32_t v) {
    uint8_t b[4] = {uint8_t(v & 0xFFu), uint8_t((v >> 8) & 0xFFu), uint8_t((v >> 16) & 0xFFu), uint8_t((v >> 24) & 0xFFu)};
    ofs.write(reinterpret_cast<const char *>(b), 4);
  };
  write_u32(0x46546C67u); /* "glTF" */
  write_u32(2u);
  write_u32(total_len);
  write_u32(json_len);
  write_u32(0x4E4F534Au); /* "JSON" */
  ofs.write(json_str.data(), std::streamsize(json_len));
  write_u32(bin_len);
  write_u32(0x004E4942u); /* "BIN\0" */
  if (bin_len > 0) ofs.write(reinterpret_cast<const char *>(bin.data()), std::streamsize(bin_len));
  ofs.flush();
  if (!ofs) throw std::runtime_error("failed while writing output GLB: " + out_path);
  return uint64_t(total_len);
}

#endif /* WITH_MANIFOLD */

}  // namespace

CommandOutput run_cad_json(const Json &spec, const std::string &out_path_override)
{
  CommandOutput out;
#ifndef WITH_MANIFOLD
  (void)spec;
  (void)out_path_override;
  out.exit_code = 1;
  out.json = {{"ok", false}, {"error", "angelo-lite was compiled without WITH_MANIFOLD"}};
  return out;
#else
  const auto t0 = std::chrono::steady_clock::now();
  try {
    if (!spec.is_object()) {
      out.exit_code = 80;
      out.json = {{"ok", false}, {"error", "CAD spec must be a JSON object"}};
      return out;
    }
    std::string out_path = out_path_override.empty() ? j_str(spec, "output", j_str(spec, "out")) : out_path_override;
    if (out_path.empty()) {
      out.exit_code = 80;
      out.json = {{"ok", false}, {"error", "missing output GLB path (pass -o <out.glb> or spec.output)"}};
      return out;
    }
    const bool z_up_to_y_up = !j_bool(spec, "y_up", false);
    const double crease_deg = std::clamp(j_num(spec, "crease_deg", 35.0), 0.0, 180.0);

    std::vector<CadPartOut> parts;
    if (spec.contains("parts") && spec["parts"].is_array() && !spec["parts"].empty()) {
      int idx = 0;
      for (const auto &pnode : spec["parts"]) {
        std::string pname = j_str(pnode, "name", "Part_" + std::to_string(idx++));
        const Json &tree = (pnode.contains("tree") && pnode["tree"].is_object()) ? pnode["tree"] : pnode;
        const Json *mat = (pnode.contains("material") && pnode["material"].is_object()) ? &pnode["material"] : nullptr;
        Manifold solid = eval_node(tree, 0);
        parts.push_back(extract_part(pname, solid, mat, z_up_to_y_up, crease_deg));
      }
    }
    else {
      std::string pname = j_str(spec, "name", "Part");
      const Json &tree = (spec.contains("tree") && spec["tree"].is_object()) ? spec["tree"] : spec;
      const Json *mat = (spec.contains("material") && spec["material"].is_object()) ? &spec["material"] : nullptr;
      Manifold solid = eval_node(tree, 0);
      parts.push_back(extract_part(pname, solid, mat, z_up_to_y_up, crease_deg));
    }

    const uint64_t bytes = write_parts_glb(parts, out_path);
    const double elapsed_ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();

    size_t total_verts = 0, total_tris = 0;
    double total_vol = 0.0;
    bool all_watertight = true;
    Json parts_report = Json::array();
    for (const auto &p : parts) {
      total_verts += p.positions.size() / 3;
      total_tris += p.indices.size() / 3;
      total_vol += p.volume;
      all_watertight = all_watertight && p.watertight;
      parts_report.push_back({
          {"name", p.name},
          {"verts", p.positions.size() / 3},
          {"tris", p.indices.size() / 3},
          {"watertight", p.watertight},
          {"volume", p.volume},
          {"surface_area", p.surface_area},
          {"bbox_size_yup", {p.max_pos[0] - p.min_pos[0], p.max_pos[1] - p.min_pos[1], p.max_pos[2] - p.min_pos[2]}},
      });
    }

    out.exit_code = 0;
    out.json = {
        {"ok", true},
        {"output", out_path},
        {"bytes", bytes},
        {"solver", "MANIFOLD"},
        {"part_count", parts.size()},
        {"verts", total_verts},
        {"tris", total_tris},
        {"watertight", all_watertight},
        {"volume", total_vol},
        {"elapsed_ms", std::round(elapsed_ms * 100.0) / 100.0},
        {"parts", std::move(parts_report)},
    };
    return out;
  }
  catch (const std::exception &ex) {
    out.exit_code = 1;
    out.json = {{"ok", false}, {"error", ex.what()}};
    return out;
  }
#endif
}

CommandOutput run_cad_file(const std::string &spec_path, const std::string &out_path_override)
{
  CommandOutput out;
  try {
    std::string raw;
    if (spec_path == "-") {
      std::ostringstream ss;
      ss << std::cin.rdbuf();
      raw = ss.str();
    }
    else {
      std::ifstream ifs(path_from_utf8(spec_path));
      if (!ifs) {
        out.exit_code = 1;
        out.json = {{"ok", false}, {"error", "cannot open CAD spec file: " + spec_path}};
        return out;
      }
      std::ostringstream ss;
      ss << ifs.rdbuf();
      raw = ss.str();
    }
    Json spec = Json::parse(raw);
    return run_cad_json(spec, out_path_override);
  }
  catch (const std::exception &ex) {
    out.exit_code = 1;
    out.json = {{"ok", false}, {"error", ex.what()}};
    return out;
  }
}

}  // namespace angelo::lite
