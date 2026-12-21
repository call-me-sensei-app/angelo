/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "angelo_lite_render.hh"

#include <algorithm>
#include <array>
#include <atomic>
#include <climits>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <memory>
#include <sstream>
#include <thread>
#include <unordered_map>

#include "angelo_lite_decoders.hh"
#include "angelo_lite_image.hh"

namespace angelo::lite {
namespace {

using namespace angelo::gltf;

constexpr float kPi = 3.14159265358979323846f;
namespace fs = std::filesystem;

/* -------------------------------------------------------------------- */
/* Non-throwing JSON readers (malformed assets/layouts must never throw). */

static bool jv_index_value(const Json &v, int &out)
{
  if (v.is_number_unsigned()) {
    const uint64_t u = v.get<uint64_t>();
    if (u > uint64_t(INT_MAX)) return false;
    out = int(u);
    return true;
  }
  if (v.is_number_integer()) {
    const int64_t s = v.get<int64_t>();
    if (s < int64_t(INT_MIN) || s > int64_t(INT_MAX)) return false;
    out = int(s);
    return true;
  }
  return false;
}

static int jv_int(const Json &j, const char *key, int def)
{
  if (!j.is_object()) return def;
  auto it = j.find(key);
  if (it == j.end()) return def;
  int v = 0;
  return jv_index_value(*it, v) ? v : def;
}

static bool jv_num_value(const Json &v, float &out)
{
  if (!v.is_number()) return false;
  const double d = v.get<double>();
  if (!std::isfinite(d)) return false;
  out = float(d);
  return true;
}

static float jv_f32(const Json &j, const char *key, float def)
{
  if (!j.is_object()) return def;
  auto it = j.find(key);
  float v = def;
  return (it != j.end() && jv_num_value(*it, v)) ? v : def;
}

static bool jv_bool(const Json &j, const char *key, bool def)
{
  if (!j.is_object()) return def;
  auto it = j.find(key);
  return (it != j.end() && it->is_boolean()) ? it->get<bool>() : def;
}

static std::string jv_str(const Json &j, const char *key, const std::string &def)
{
  if (!j.is_object()) return def;
  auto it = j.find(key);
  return (it != j.end() && it->is_string()) ? it->get<std::string>() : def;
}

static const Json *jv_obj(const Json &j, const char *key)
{
  if (!j.is_object()) return nullptr;
  auto it = j.find(key);
  return (it != j.end() && it->is_object()) ? &*it : nullptr;
}

static const Json *jv_arr(const Json &j, const char *key)
{
  if (!j.is_object()) return nullptr;
  auto it = j.find(key);
  return (it != j.end() && it->is_array()) ? &*it : nullptr;
}

/* Reads a numeric array of exactly/at least `n` finite elements into out[0..n). */
static bool jv_vec(const Json &j, const char *key, size_t n, float *out, bool exact = true)
{
  const Json *a = jv_arr(j, key);
  if (!a || a->size() < n || (exact && a->size() != n)) return false;
  float tmp[16];
  for (size_t i = 0; i < n && i < 16; ++i) {
    if (!jv_num_value((*a)[i], tmp[i])) return false;
  }
  for (size_t i = 0; i < n && i < 16; ++i) out[i] = tmp[i];
  return true;
}

/* -------------------------------------------------------------------- */
/* Draco normalization helper (honors glTF accessor normalized flag)     */

static void maybe_normalize_draco_attr(const Json &doc_json,
                                       const Json &attrs,
                                       const std::string &attr_name,
                                       uint32_t draco_norm_mask,
                                       uint32_t bit,
                                       int stride,
                                       std::vector<float> &vals)
{
  if (vals.empty() || (draco_norm_mask & bit) != 0 || stride <= 0) return;
  const int acc_idx = jv_int(attrs, attr_name.c_str(), -1);
  const Json *accs = jv_arr(doc_json, "accessors");
  if (!accs || acc_idx < 0 || size_t(acc_idx) >= accs->size()) return;
  const Json &acc = (*accs)[size_t(acc_idx)];
  if (!jv_bool(acc, "normalized", false)) return;
  const int comp = jv_int(acc, "componentType", 0);
  float scale = 1.0f;
  bool signed_clamp = false;
  switch (comp) {
    case COMP_UBYTE:
      scale = 1.0f / 255.0f;
      break;
    case COMP_BYTE:
      scale = 1.0f / 127.0f;
      signed_clamp = true;
      break;
    case COMP_USHORT:
      scale = 1.0f / 65535.0f;
      break;
    case COMP_SHORT:
      scale = 1.0f / 32767.0f;
      signed_clamp = true;
      break;
    default:
      return;
  }
  const int acc_w = accessor_type_width(jv_str(acc, "type", {}));
  const int limit = (acc_w > 0 && acc_w < stride) ? acc_w : stride;
  for (size_t i = 0; i + size_t(stride) <= vals.size(); i += size_t(stride)) {
    for (int k = 0; k < limit; ++k) {
      float v = vals[i + size_t(k)] * scale;
      if (signed_clamp) v = std::max(v, -1.0f);
      vals[i + size_t(k)] = v;
    }
  }
}

struct Vec2 {
  float x = 0.0f, y = 0.0f;
};

struct Vec3 {
  float x = 0.0f, y = 0.0f, z = 0.0f;
};

struct Vec4 {
  float x = 0.0f, y = 0.0f, z = 0.0f, w = 1.0f;
};

inline Vec3 operator+(Vec3 a, Vec3 b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
inline Vec3 operator-(Vec3 a, Vec3 b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
inline Vec3 operator*(Vec3 a, float s) { return {a.x * s, a.y * s, a.z * s}; }
inline float dot3(Vec3 a, Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
inline Vec3 cross3(Vec3 a, Vec3 b)
{
  return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline float len3(Vec3 a) { return std::sqrt(dot3(a, a)); }
inline Vec3 norm3(Vec3 a)
{
  float l = len3(a);
  return (l > 1e-12f) ? (a * (1.0f / l)) : Vec3{0.0f, 1.0f, 0.0f};
}

inline uint8_t clamp_u8(float v)
{
  if (!(v > 0.0f)) return 0;
  if (v >= 255.0f) return 255;
  return static_cast<uint8_t>(v + 0.5f);
}

inline float linear_to_srgb(float c)
{
  if (c <= 0.0f) return 0.0f;
  if (c >= 1.0f) return 1.0f;
  return (c <= 0.0031308f) ? (c * 12.92f) : (1.055f * std::pow(c, 1.0f / 2.4f) - 0.055f);
}

inline float srgb_to_linear_u8(uint8_t v)
{
  static const std::array<float, 256> lut = []() {
    std::array<float, 256> t{};
    for (int i = 0; i < 256; ++i) {
      float s = float(i) / 255.0f;
      t[size_t(i)] = (s <= 0.04045f) ? (s / 12.92f) : std::pow((s + 0.055f) / 1.055f, 2.4f);
    }
    return t;
  }();
  return lut[v];
}

struct TexTransform {
  float off_u = 0.0f, off_v = 0.0f;
  float scale_u = 1.0f, scale_v = 1.0f;
  float cos_r = 1.0f, sin_r = 0.0f;
  bool active = false;
  int tex_coord = -1; /* KHR_texture_transform.texCoord override (-1 = none) */

  inline void apply(float &u, float &v) const
  {
    if (!active) return;
    float su = u * scale_u;
    float sv = v * scale_v;
    float ru = su * cos_r + sv * sin_r;
    float rv = -su * sin_r + sv * cos_r;
    u = ru + off_u;
    v = rv + off_v;
  }
};

enum class AlphaMode : uint8_t {
  Opaque = 0,
  Mask = 1,
  Blend = 2,
};

struct RenderMaterial {
  float base_color[4] = {0.82f, 0.82f, 0.84f, 1.0f};
  float emissive[3] = {0.0f, 0.0f, 0.0f};
  float metallic = 0.0f;
  float roughness = 0.7f;
  AlphaMode alpha_mode = AlphaMode::Opaque;
  float alpha_cutoff = 0.5f;
  bool double_sided = false;
  bool unlit = false;
  int base_tex = -1;
  int base_uv = 0;
  TexTransform base_xform;
  int emissive_tex = -1;
  int emissive_uv = 0;
  TexTransform emissive_xform;
};

struct RenderPrim {
  std::vector<Vec3> pos;
  std::vector<Vec3> norm;
  std::vector<Vec2> uv0;
  std::vector<Vec2> uv1;
  std::vector<std::array<float, 4>> col0;
  std::vector<uint32_t> idx;
  int mat_idx = -1;
  Vec3 bmin{1e30f, 1e30f, 1e30f};
  Vec3 bmax{-1e30f, -1e30f, -1e30f};
  bool has_normals = false;
  bool has_uv0 = false;
  bool has_uv1 = false;
  bool has_col0 = false;
};

struct RenderModel {
  std::vector<RenderPrim> prims;
  std::vector<RenderMaterial> materials;
  std::vector<ImageRGBA> textures;
  Vec3 bmin{1e30f, 1e30f, 1e30f};
  Vec3 bmax{-1e30f, -1e30f, -1e30f};
  uint64_t total_tris = 0;

  bool empty() const { return total_tris == 0 || bmin.x > bmax.x; }
};

static TexTransform parse_tex_transform(const Json &tex_info)
{
  TexTransform xf;
  if (!tex_info.is_object() || !tex_info.contains("extensions") || !tex_info["extensions"].is_object()) {
    return xf;
  }
  const auto &exts = tex_info["extensions"];
  if (!exts.contains("KHR_texture_transform") || !exts["KHR_texture_transform"].is_object()) {
    return xf;
  }
  const auto &kt = exts["KHR_texture_transform"];
  xf.active = true;
  float v2[2];
  if (jv_vec(kt, "offset", 2, v2)) {
    xf.off_u = v2[0];
    xf.off_v = v2[1];
  }
  if (jv_vec(kt, "scale", 2, v2)) {
    xf.scale_u = v2[0];
    xf.scale_v = v2[1];
  }
  const float r = jv_f32(kt, "rotation", 0.0f);
  xf.cos_r = std::cos(r);
  xf.sin_r = std::sin(r);
  xf.tex_coord = jv_int(kt, "texCoord", -1);
  return xf;
}

static int resolve_texture_image_index(const Json &j, int tex_idx)
{
  if (!j.contains("textures") || !j["textures"].is_array() ||
      tex_idx < 0 || size_t(tex_idx) >= j["textures"].size())
  {
    return -1;
  }
  const auto &jt = j["textures"][size_t(tex_idx)];
  if (!jt.is_object()) return -1;
  if (jt.contains("extensions") && jt["extensions"].is_object()) {
    const auto &exts = jt["extensions"];
    if (exts.contains("EXT_texture_webp") && exts["EXT_texture_webp"].is_object()) {
      int s = jv_int(exts["EXT_texture_webp"], "source", -1);
      if (s >= 0) return s;
    }
  }
  return jv_int(jt, "source", -1);
}

static bool load_render_model(const std::string &path,
                              int max_tex_side,
                              bool load_textures,
                              RenderModel &out,
                              std::string &err)
{
  Document doc;
  if (!doc.load(path, &native_decoder_hooks())) {
    err = doc.error.empty() ? "failed to load glTF/GLB" : doc.error;
    return false;
  }

  /* Decode images on demand. */
  std::unordered_map<int, int> img_to_tex;
  auto ensure_image = [&](int tex_idx) -> int {
    if (!load_textures || tex_idx < 0) return -1;
    int img_idx = resolve_texture_image_index(doc.json, tex_idx);
    if (img_idx < 0) return -1;
    auto it = img_to_tex.find(img_idx);
    if (it != img_to_tex.end()) return it->second;
    ByteSpan sp{};
    std::vector<uint8_t> scratch;
    std::string mime, name;
    if (!doc.get_image_bytes(img_idx, sp, scratch, mime, name) || sp.empty()) {
      img_to_tex[img_idx] = -1;
      return -1;
    }
    ImageRGBA im;
    std::string ierr;
    if (!decode_image(sp.data, sp.size, im, ierr, max_tex_side) || im.empty()) {
      img_to_tex[img_idx] = -1;
      return -1;
    }
    int slot = int(out.textures.size());
    out.textures.push_back(std::move(im));
    img_to_tex[img_idx] = slot;
    return slot;
  };

  /* Materials. */
  if (doc.json.contains("materials") && doc.json["materials"].is_array()) {
    out.materials.reserve(doc.json["materials"].size());
    for (const auto &jm : doc.json["materials"]) {
      RenderMaterial rm;
      if (jm.is_object()) {
        if (jm.contains("pbrMetallicRoughness") && jm["pbrMetallicRoughness"].is_object()) {
          const auto &pbr = jm["pbrMetallicRoughness"];
          jv_vec(pbr, "baseColorFactor", 4, rm.base_color);
          rm.metallic = std::clamp(jv_f32(pbr, "metallicFactor", 1.0f), 0.0f, 1.0f);
          rm.roughness = std::clamp(jv_f32(pbr, "roughnessFactor", 1.0f), 0.0f, 1.0f);
          if (pbr.contains("baseColorTexture") && pbr["baseColorTexture"].is_object()) {
            const auto &bt = pbr["baseColorTexture"];
            rm.base_tex = ensure_image(jv_int(bt, "index", -1));
            rm.base_xform = parse_tex_transform(bt);
            rm.base_uv = (rm.base_xform.tex_coord >= 0) ? rm.base_xform.tex_coord : jv_int(bt, "texCoord", 0);
          }
        }
        jv_vec(jm, "emissiveFactor", 3, rm.emissive);
        float em_strength = 1.0f;
        if (jm.contains("extensions") && jm["extensions"].is_object()) {
          const auto &exts = jm["extensions"];
          if (exts.contains("KHR_materials_emissive_strength") &&
              exts["KHR_materials_emissive_strength"].is_object())
          {
            em_strength = std::max(0.0f, jv_f32(exts["KHR_materials_emissive_strength"], "emissiveStrength", 1.0f));
          }
          if (exts.contains("KHR_materials_unlit")) {
            rm.unlit = true;
          }
        }
        for (int k = 0; k < 3; ++k) rm.emissive[k] *= em_strength;
        if (jm.contains("emissiveTexture") && jm["emissiveTexture"].is_object()) {
          const auto &et = jm["emissiveTexture"];
          rm.emissive_tex = ensure_image(jv_int(et, "index", -1));
          rm.emissive_xform = parse_tex_transform(et);
          rm.emissive_uv = (rm.emissive_xform.tex_coord >= 0) ? rm.emissive_xform.tex_coord : jv_int(et, "texCoord", 0);
        }
        const std::string am = jv_str(jm, "alphaMode", "OPAQUE");
        if (am == "MASK") rm.alpha_mode = AlphaMode::Mask;
        else if (am == "BLEND") rm.alpha_mode = AlphaMode::Blend;
        rm.alpha_cutoff = jv_f32(jm, "alphaCutoff", 0.5f);
        rm.double_sided = jv_bool(jm, "doubleSided", false);
      }
      out.materials.push_back(rm);
    }
  }

  /* Collect world-transformed mesh instances. */
  const bool has_nodes = doc.json.contains("nodes") && doc.json["nodes"].is_array();
  const bool has_meshes = doc.json.contains("meshes") && doc.json["meshes"].is_array();
  if (!has_meshes) return true;

  std::vector<std::pair<int, Mat4>> mesh_instances;
  if (has_nodes && !doc.json["nodes"].empty()) {
    const auto &jnodes = doc.json["nodes"];
    std::vector<int> roots;
    if (const Json *scenes = jv_arr(doc.json, "scenes"); scenes && !scenes->empty()) {
      int sidx = jv_int(doc.json, "scene", 0);
      if (sidx < 0 || size_t(sidx) >= scenes->size()) sidx = 0;
      if (const Json *sn = jv_arr((*scenes)[size_t(sidx)], "nodes")) {
        for (const auto &ni : *sn) {
          int v = -1;
          if (jv_index_value(ni, v) && v >= 0 && size_t(v) < jnodes.size()) roots.push_back(v);
        }
      }
    }
    if (roots.empty()) {
      std::vector<uint8_t> is_child(jnodes.size(), 0);
      for (const auto &jn : jnodes) {
        if (const Json *ch = jv_arr(jn, "children")) {
          for (const auto &c : *ch) {
            int ci = -1;
            if (jv_index_value(c, ci) && ci >= 0 && size_t(ci) < is_child.size()) is_child[size_t(ci)] = 1;
          }
        }
      }
      for (size_t i = 0; i < is_child.size(); ++i) {
        if (!is_child[i]) roots.push_back(int(i));
      }
    }

    /* Iterative DFS with permanent visited set (no exponential DAG blow-up or recursion overflow). */
    std::vector<uint8_t> visited(jnodes.size(), 0);
    std::vector<std::pair<int, Mat4>> stack;
    for (auto it = roots.rbegin(); it != roots.rend(); ++it) {
      stack.push_back({*it, Mat4::identity()});
    }
    while (!stack.empty()) {
      const auto [ni, parent_m] = stack.back();
      stack.pop_back();
      if (ni < 0 || size_t(ni) >= jnodes.size() || visited[size_t(ni)]) continue;
      visited[size_t(ni)] = 1;
      const auto &jn = jnodes[size_t(ni)];
      if (!jn.is_object()) continue;
      const Mat4 world = Mat4::mul(parent_m, Document::node_local_matrix(jn));
      const int midx = jv_int(jn, "mesh", -1);
      if (midx >= 0) mesh_instances.push_back({midx, world});
      if (const Json *ch = jv_arr(jn, "children")) {
        for (auto it = ch->rbegin(); it != ch->rend(); ++it) {
          int ci = -1;
          if (jv_index_value(*it, ci)) stack.push_back({ci, world});
        }
      }
    }
  }
  else {
    for (size_t i = 0; i < doc.json["meshes"].size(); ++i) {
      mesh_instances.push_back({int(i), Mat4::identity()});
    }
  }

  /* Cache decoded raw primitives per mesh index so instanced meshes decode once. */
  struct RawPrim {
    std::vector<float> pos;
    std::vector<float> norm;
    std::vector<float> uv0;
    std::vector<float> uv1;
    std::vector<float> col0;
    int col_w = 0;
    std::vector<uint32_t> idx;
    int mat_idx = -1;
  };
  std::unordered_map<int, std::vector<RawPrim>> decoded_meshes;

  auto get_raw_mesh = [&](int midx) -> const std::vector<RawPrim> & {
    auto it = decoded_meshes.find(midx);
    if (it != decoded_meshes.end()) return it->second;
    std::vector<RawPrim> rlist;
    if (midx >= 0 && size_t(midx) < doc.json["meshes"].size()) {
      const auto &jm = doc.json["meshes"][size_t(midx)];
      if (const Json *prims = jv_arr(jm, "primitives")) {
        for (const auto &jp : *prims) {
          const Json *attrs_p = jv_obj(jp, "attributes");
          if (!attrs_p) continue;
          const Json &attrs = *attrs_p;
          if (!attrs.contains("POSITION")) continue;
          const int mode = jv_int(jp, "mode", 4);
          if (mode != 4 && mode != 5 && mode != 6) continue;

          RawPrim rp;
          rp.mat_idx = jv_int(jp, "material", -1);

          bool decoded = false;
          if (const Json *pe = jv_obj(jp, "extensions")) {
            if (const Json *dext = jv_obj(*pe, "KHR_draco_mesh_compression")) {
              const int dvi = jv_int(*dext, "bufferView", -1);
              ByteSpan dbv{};
              int dstride = 0;
              bool dexp = false;
              std::string derr;
              if (doc.get_buffer_view(dvi, dbv, dstride, dexp, derr) && native_decoder_hooks().draco_decode) {
                std::unordered_map<std::string, int> attr_ids;
                if (const Json *da = jv_obj(*dext, "attributes")) {
                  for (auto ait = da->begin(); ait != da->end(); ++ait) {
                    int id = -1;
                    if (jv_index_value(ait.value(), id)) attr_ids[ait.key()] = id;
                  }
                }
                DecodedDracoPrimitive dp;
                if (native_decoder_hooks().draco_decode(dbv.data, dbv.size, attr_ids, dp) &&
                    !dp.positions.empty() && dp.positions.size() % 3 == 0)
                {
                  const size_t nv = dp.positions.size() / 3;
                  maybe_normalize_draco_attr(doc.json, attrs, "POSITION", dp.draco_normalized_mask,
                                             DecodedDracoPrimitive::NORM_POSITION, 3, dp.positions);
                  maybe_normalize_draco_attr(doc.json, attrs, "NORMAL", dp.draco_normalized_mask,
                                             DecodedDracoPrimitive::NORM_NORMAL, 3, dp.normals);
                  maybe_normalize_draco_attr(doc.json, attrs, "TEXCOORD_0", dp.draco_normalized_mask,
                                             DecodedDracoPrimitive::NORM_TEXCOORD0, 2, dp.texcoord0);
                  maybe_normalize_draco_attr(doc.json, attrs, "TEXCOORD_1", dp.draco_normalized_mask,
                                             DecodedDracoPrimitive::NORM_TEXCOORD1, 2, dp.texcoord1);
                  maybe_normalize_draco_attr(doc.json, attrs, "COLOR_0", dp.draco_normalized_mask,
                                             DecodedDracoPrimitive::NORM_COLOR0, 4, dp.color0);
                  rp.pos = std::move(dp.positions);
                  if (dp.normals.size() == nv * 3) rp.norm = std::move(dp.normals);
                  if (dp.texcoord0.size() == nv * 2) rp.uv0 = std::move(dp.texcoord0);
                  if (dp.texcoord1.size() == nv * 2) rp.uv1 = std::move(dp.texcoord1);
                  if (dp.color0.size() == nv * 4) {
                    rp.col0 = std::move(dp.color0);
                    rp.col_w = 4;
                  }
                  /* Draco always decodes triangle lists (mode = 4). */
                  expand_primitive_triangles(4, dp.indices, rp.idx);
                  decoded = true;
                }
              }
            }
          }

          if (!decoded) {
            std::string aerr;
            const int pacc = jv_int(attrs, "POSITION", -1);
            int pw = 0;
            uint32_t pcnt = 0;
            if (pacc < 0 || !doc.read_accessor_f32(pacc, rp.pos, pw, pcnt, aerr) || pw != 3 || pcnt == 0) {
              continue;
            }
            const int nacc = jv_int(attrs, "NORMAL", -1);
            if (nacc >= 0) {
              int nw = 0;
              uint32_t ncnt = 0;
              if (!doc.read_accessor_f32(nacc, rp.norm, nw, ncnt, aerr) || nw != 3 || ncnt != pcnt) {
                rp.norm.clear();
              }
            }
            const int u0acc = load_textures ? jv_int(attrs, "TEXCOORD_0", -1) : -1;
            if (u0acc >= 0) {
              int uw = 0;
              uint32_t ucnt = 0;
              if (!doc.read_accessor_f32(u0acc, rp.uv0, uw, ucnt, aerr) || uw != 2 || ucnt != pcnt) {
                rp.uv0.clear();
              }
            }
            const int u1acc = load_textures ? jv_int(attrs, "TEXCOORD_1", -1) : -1;
            if (u1acc >= 0) {
              int uw = 0;
              uint32_t ucnt = 0;
              if (!doc.read_accessor_f32(u1acc, rp.uv1, uw, ucnt, aerr) || uw != 2 || ucnt != pcnt) {
                rp.uv1.clear();
              }
            }
            const int c0acc = load_textures ? jv_int(attrs, "COLOR_0", -1) : -1;
            if (c0acc >= 0) {
              int cw = 0;
              uint32_t ccnt = 0;
              if (doc.read_accessor_f32(c0acc, rp.col0, cw, ccnt, aerr) && (cw == 3 || cw == 4) && ccnt == pcnt) {
                rp.col_w = cw;
              }
              else {
                rp.col0.clear();
              }
            }
            std::vector<uint32_t> raw_idx;
            if (jp.contains("indices")) {
              const int iacc = jv_int(jp, "indices", -1);
              if (iacc < 0 || !doc.read_accessor_u32(iacc, raw_idx, aerr)) continue;
            }
            else {
              raw_idx.resize(pcnt);
              for (uint32_t i = 0; i < pcnt; ++i) raw_idx[i] = i;
            }
            expand_primitive_triangles(mode, raw_idx, rp.idx);
          }

          if (!rp.idx.empty()) {
            rlist.push_back(std::move(rp));
          }
        }
      }
    }
    return decoded_meshes.emplace(midx, std::move(rlist)).first->second;
  };

  for (const auto &[midx, world] : mesh_instances) {
    const auto &raw_list = get_raw_mesh(midx);
    /* Normal transform matrix = cofactor of upper 3x3 (handles non-uniform scale & mirrors). */
    float a00 = world.m[0], a01 = world.m[4], a02 = world.m[8];
    float a10 = world.m[1], a11 = world.m[5], a12 = world.m[9];
    float a20 = world.m[2], a21 = world.m[6], a22 = world.m[10];
    float det = a00 * (a11 * a22 - a12 * a21) - a01 * (a10 * a22 - a12 * a20) + a02 * (a10 * a21 - a11 * a20);
    bool flip_winding = (det < 0.0f);
    float n00 = (a11 * a22 - a12 * a21), n01 = -(a10 * a22 - a12 * a20), n02 = (a10 * a21 - a11 * a20);
    float n10 = -(a01 * a22 - a02 * a21), n11 = (a00 * a22 - a02 * a20), n12 = -(a00 * a21 - a01 * a20);
    float n20 = (a01 * a12 - a02 * a11), n21 = -(a00 * a12 - a02 * a10), n22 = (a00 * a11 - a01 * a10);
    if (det < 0.0f) {
      n00 = -n00; n01 = -n01; n02 = -n02;
      n10 = -n10; n11 = -n11; n12 = -n12;
      n20 = -n20; n21 = -n21; n22 = -n22;
    }

    for (const auto &rp : raw_list) {
      RenderPrim p;
      p.mat_idx = rp.mat_idx;
      const size_t nv = rp.pos.size() / 3;
      p.pos.resize(nv);
      for (size_t i = 0; i < nv; ++i) {
        float tx, ty, tz;
        world.transform_point(rp.pos[i * 3 + 0], rp.pos[i * 3 + 1], rp.pos[i * 3 + 2], tx, ty, tz);
        Vec3 v{tx, ty, tz};
        if (!std::isfinite(v.x) || !std::isfinite(v.y) || !std::isfinite(v.z)) {
          v = {0.0f, 0.0f, 0.0f};
        }
        p.pos[i] = v;
        p.bmin.x = std::min(p.bmin.x, v.x);
        p.bmin.y = std::min(p.bmin.y, v.y);
        p.bmin.z = std::min(p.bmin.z, v.z);
        p.bmax.x = std::max(p.bmax.x, v.x);
        p.bmax.y = std::max(p.bmax.y, v.y);
        p.bmax.z = std::max(p.bmax.z, v.z);
      }
      if (!rp.norm.empty() && rp.norm.size() == nv * 3) {
        p.has_normals = true;
        p.norm.resize(nv);
        for (size_t i = 0; i < nv; ++i) {
          float nx = rp.norm[i * 3 + 0], ny = rp.norm[i * 3 + 1], nz = rp.norm[i * 3 + 2];
          Vec3 tn{n00 * nx + n01 * ny + n02 * nz,
                  n10 * nx + n11 * ny + n12 * nz,
                  n20 * nx + n21 * ny + n22 * nz};
          p.norm[i] = norm3(tn);
        }
      }
      if (!rp.uv0.empty() && rp.uv0.size() == nv * 2) {
        p.has_uv0 = true;
        p.uv0.resize(nv);
        for (size_t i = 0; i < nv; ++i) p.uv0[i] = {rp.uv0[i * 2 + 0], rp.uv0[i * 2 + 1]};
      }
      if (!rp.uv1.empty() && rp.uv1.size() == nv * 2) {
        p.has_uv1 = true;
        p.uv1.resize(nv);
        for (size_t i = 0; i < nv; ++i) p.uv1[i] = {rp.uv1[i * 2 + 0], rp.uv1[i * 2 + 1]};
      }
      if (!rp.col0.empty() && rp.col_w >= 3) {
        p.has_col0 = true;
        p.col0.resize(nv);
        for (size_t i = 0; i < nv; ++i) {
          float r = rp.col0[i * size_t(rp.col_w) + 0];
          float g = rp.col0[i * size_t(rp.col_w) + 1];
          float b = rp.col0[i * size_t(rp.col_w) + 2];
          float a = (rp.col_w == 4) ? rp.col0[i * 4 + 3] : 1.0f;
          p.col0[i] = {
              std::isfinite(r) ? std::clamp(r, 0.0f, 1.0f) : 1.0f,
              std::isfinite(g) ? std::clamp(g, 0.0f, 1.0f) : 1.0f,
              std::isfinite(b) ? std::clamp(b, 0.0f, 1.0f) : 1.0f,
              std::isfinite(a) ? std::clamp(a, 0.0f, 1.0f) : 1.0f,
          };
        }
      }

      p.idx = rp.idx;
      if (flip_winding) {
        for (size_t i = 0; i + 2 < p.idx.size(); i += 3) {
          std::swap(p.idx[i + 1], p.idx[i + 2]);
        }
      }
      /* Clamp out-of-range indices defensively. */
      size_t valid_end = 0;
      for (size_t i = 0; i + 2 < p.idx.size(); i += 3) {
        if (p.idx[i] < nv && p.idx[i + 1] < nv && p.idx[i + 2] < nv) {
          p.idx[valid_end++] = p.idx[i];
          p.idx[valid_end++] = p.idx[i + 1];
          p.idx[valid_end++] = p.idx[i + 2];
        }
      }
      p.idx.resize(valid_end);
      if (!p.idx.empty()) {
        out.bmin.x = std::min(out.bmin.x, p.bmin.x);
        out.bmin.y = std::min(out.bmin.y, p.bmin.y);
        out.bmin.z = std::min(out.bmin.z, p.bmin.z);
        out.bmax.x = std::max(out.bmax.x, p.bmax.x);
        out.bmax.y = std::max(out.bmax.y, p.bmax.y);
        out.bmax.z = std::max(out.bmax.z, p.bmax.z);
        out.total_tris += p.idx.size() / 3;
        out.prims.push_back(std::move(p));
      }
    }
  }
  return true;
}

/* -------------------------------------------------------------------- */
/* Camera & Software Rasterizer                                          */

struct Camera {
  Vec3 eye{};
  Vec3 right{1, 0, 0};
  Vec3 up{0, 1, 0};
  Vec3 forward{0, 0, -1};
  bool ortho = false;
  float fov_y_rad = 38.0f * kPi / 180.0f;
  float ortho_half_h = 1.0f;
  float near_z = 0.05f;
  float far_z = 2000.0f;
  int width = 512;
  int height = 512;

  float fx = 1.0f;
  float fy = 1.0f;
  float cx = 256.0f;
  float cy = 256.0f;

  void build(Vec3 e, Vec3 target, Vec3 world_up, int w, int h, bool is_ortho, float fov_deg, float ohh, float nz, float fz)
  {
    eye = e;
    width = std::max(1, w);
    height = std::max(1, h);
    ortho = is_ortho;
    fov_y_rad = std::clamp(fov_deg, 5.0f, 150.0f) * kPi / 180.0f;
    ortho_half_h = std::max(1e-4f, ohh);
    near_z = std::max(1e-4f, nz);
    far_z = std::max(near_z + 1.0f, fz);

    forward = norm3(target - eye);
    if (std::fabs(dot3(forward, world_up)) > 0.999f) {
      world_up = {0.0f, 0.0f, -1.0f};
    }
    right = norm3(cross3(forward, world_up));
    up = cross3(right, forward);

    cx = float(width) * 0.5f;
    cy = float(height) * 0.5f;
    if (ortho) {
      fy = (float(height) * 0.5f) / ortho_half_h;
      fx = fy;
    }
    else {
      fy = (float(height) * 0.5f) / std::tan(fov_y_rad * 0.5f);
      fx = fy;
    }
  }

  /* Camera-space point: +x right, +y up, +z depth along forward. */
  inline Vec3 to_cam(Vec3 p) const
  {
    Vec3 d = p - eye;
    return {dot3(d, right), dot3(d, up), dot3(d, forward)};
  }

  inline bool aabb_in_frustum(Vec3 bmin, Vec3 bmax) const
  {
    float min_x = 1e30f, max_x = -1e30f, min_y = 1e30f, max_y = -1e30f, min_z = 1e30f, max_z = -1e30f;
    for (int i = 0; i < 8; ++i) {
      Vec3 c{(i & 1) ? bmax.x : bmin.x, (i & 2) ? bmax.y : bmin.y, (i & 4) ? bmax.z : bmin.z};
      Vec3 cp = to_cam(c);
      min_z = std::min(min_z, cp.z);
      max_z = std::max(max_z, cp.z);
      if (ortho) {
        float sx = cx + cp.x * fx;
        float sy = cy - cp.y * fy;
        min_x = std::min(min_x, sx);
        max_x = std::max(max_x, sx);
        min_y = std::min(min_y, sy);
        max_y = std::max(max_y, sy);
      }
      else {
        float zc = std::max(near_z, cp.z);
        float sx = cx + (cp.x / zc) * fx;
        float sy = cy - (cp.y / zc) * fy;
        min_x = std::min(min_x, sx);
        max_x = std::max(max_x, sx);
        min_y = std::min(min_y, sy);
        max_y = std::max(max_y, sy);
      }
    }
    if (max_z < near_z || min_z > far_z) return false;
    if (!ortho && min_z < near_z) return true; /* straddles near plane: keep */
    if (max_x < 0.0f || min_x >= float(width) || max_y < 0.0f || min_y >= float(height)) return false;
    return true;
  }
};

struct ShadeSettings {
  bool retro = false;
  bool dusk = false;
  bool flat = false;
  bool fog = false;
  float fog_start = 40.0f;
  float fog_end = 160.0f;
  float fog_color[3] = {0.14f, 0.16f, 0.22f};
  Vec3 key_dir = norm3({0.55f, 0.78f, 0.42f});
  Vec3 fill_dir = norm3({-0.65f, 0.35f, -0.55f});
  float key_col[3] = {1.05f, 1.00f, 0.94f};
  float fill_col[3] = {0.28f, 0.34f, 0.46f};
  float sky_col[3] = {0.22f, 0.26f, 0.34f};
  float ground_col[3] = {0.11f, 0.10f, 0.12f};
};

struct Framebuffer {
  int w = 0, h = 0;
  ImageRGBA color;
  std::vector<float> depth;

  void init(int width, int height, uint8_t bg_r, uint8_t bg_g, uint8_t bg_b, uint8_t bg_a)
  {
    w = width;
    h = height;
    color.w = w;
    color.h = h;
    color.has_alpha = (bg_a < 255);
    color.px.resize(size_t(w) * size_t(h) * 4);
    depth.assign(size_t(w) * size_t(h), std::numeric_limits<float>::infinity());
    for (size_t i = 0; i < size_t(w) * size_t(h); ++i) {
      color.px[i * 4 + 0] = bg_r;
      color.px[i * 4 + 1] = bg_g;
      color.px[i * 4 + 2] = bg_b;
      color.px[i * 4 + 3] = bg_a;
    }
  }

  void fill_sky_gradient(bool dusk, bool retro)
  {
    for (int y = 0; y < h; ++y) {
      float t = float(y) / float(std::max(1, h - 1));
      if (retro) t = std::floor(t * 8.0f) / 8.0f;
      uint8_t r, g, b;
      if (dusk) {
        r = clamp_u8(22.0f + (1.0f - t) * 26.0f + t * 88.0f * (1.0f - std::fabs(t - 0.58f) * 2.2f));
        g = clamp_u8(24.0f + (1.0f - t) * 18.0f + t * 38.0f * (1.0f - std::fabs(t - 0.58f) * 2.2f));
        b = clamp_u8(46.0f + (1.0f - t) * 42.0f);
      }
      else {
        r = clamp_u8(24.0f + (1.0f - t) * 18.0f);
        g = clamp_u8(28.0f + (1.0f - t) * 20.0f);
        b = clamp_u8(36.0f + (1.0f - t) * 26.0f);
      }
      uint8_t *row = color.px.data() + size_t(y) * size_t(w) * 4;
      for (int x = 0; x < w; ++x) {
        row[x * 4 + 0] = r;
        row[x * 4 + 1] = g;
        row[x * 4 + 2] = b;
        row[x * 4 + 3] = 255;
      }
    }
  }
};

struct ClipVert {
  Vec3 cam;
  Vec3 normal;
  Vec2 uv;
  Vec2 euv;
  float col[4];
};

static inline ClipVert lerp_vert(const ClipVert &a, const ClipVert &b, float t)
{
  ClipVert r;
  r.cam = {a.cam.x + (b.cam.x - a.cam.x) * t,
           a.cam.y + (b.cam.y - a.cam.y) * t,
           a.cam.z + (b.cam.z - a.cam.z) * t};
  r.normal = {a.normal.x + (b.normal.x - a.normal.x) * t,
              a.normal.y + (b.normal.y - a.normal.y) * t,
              a.normal.z + (b.normal.z - a.normal.z) * t};
  r.uv = {a.uv.x + (b.uv.x - a.uv.x) * t, a.uv.y + (b.uv.y - a.uv.y) * t};
  r.euv = {a.euv.x + (b.euv.x - a.euv.x) * t, a.euv.y + (b.euv.y - a.euv.y) * t};
  for (int k = 0; k < 4; ++k) r.col[k] = a.col[k] + (b.col[k] - a.col[k]) * t;
  return r;
}

static inline void sample_tex(const ImageRGBA &im, float u, float v, bool nearest, float out_rgba[4])
{
  u -= std::floor(u);
  v -= std::floor(v);
  if (nearest) {
    int x = std::clamp(int(u * float(im.w)), 0, im.w - 1);
    int y = std::clamp(int(v * float(im.h)), 0, im.h - 1);
    const uint8_t *p = &im.px[(size_t(y) * size_t(im.w) + size_t(x)) * 4];
    out_rgba[0] = srgb_to_linear_u8(p[0]);
    out_rgba[1] = srgb_to_linear_u8(p[1]);
    out_rgba[2] = srgb_to_linear_u8(p[2]);
    out_rgba[3] = float(p[3]) * (1.0f / 255.0f);
    return;
  }
  float fx = u * float(im.w) - 0.5f;
  float fy = v * float(im.h) - 0.5f;
  int x0 = int(std::floor(fx));
  int y0 = int(std::floor(fy));
  float tx = fx - float(x0);
  float ty = fy - float(y0);
  auto wrap = [](int c, int m) -> int {
    int r = c % m;
    return (r < 0) ? (r + m) : r;
  };
  int ix0 = wrap(x0, im.w), ix1 = wrap(x0 + 1, im.w);
  int iy0 = wrap(y0, im.h), iy1 = wrap(y0 + 1, im.h);
  const uint8_t *p00 = &im.px[(size_t(iy0) * size_t(im.w) + size_t(ix0)) * 4];
  const uint8_t *p10 = &im.px[(size_t(iy0) * size_t(im.w) + size_t(ix1)) * 4];
  const uint8_t *p01 = &im.px[(size_t(iy1) * size_t(im.w) + size_t(ix0)) * 4];
  const uint8_t *p11 = &im.px[(size_t(iy1) * size_t(im.w) + size_t(ix1)) * 4];
  float w00 = (1.0f - tx) * (1.0f - ty);
  float w10 = tx * (1.0f - ty);
  float w01 = (1.0f - tx) * ty;
  float w11 = tx * ty;
  out_rgba[0] = srgb_to_linear_u8(p00[0]) * w00 + srgb_to_linear_u8(p10[0]) * w10 +
                srgb_to_linear_u8(p01[0]) * w01 + srgb_to_linear_u8(p11[0]) * w11;
  out_rgba[1] = srgb_to_linear_u8(p00[1]) * w00 + srgb_to_linear_u8(p10[1]) * w10 +
                srgb_to_linear_u8(p01[1]) * w01 + srgb_to_linear_u8(p11[1]) * w11;
  out_rgba[2] = srgb_to_linear_u8(p00[2]) * w00 + srgb_to_linear_u8(p10[2]) * w10 +
                srgb_to_linear_u8(p01[2]) * w01 + srgb_to_linear_u8(p11[2]) * w11;
  out_rgba[3] = (float(p00[3]) * w00 + float(p10[3]) * w10 + float(p01[3]) * w01 + float(p11[3]) * w11) * (1.0f / 255.0f);
}

static void rasterize_tri_clipped(const ClipVert &v0,
                                  const ClipVert &v1,
                                  const ClipVert &v2,
                                  const Camera &cam,
                                  const RenderMaterial &mat,
                                  bool has_buv,
                                  bool has_euv,
                                  const std::vector<ImageRGBA> &textures,
                                  const ShadeSettings &shade,
                                  bool pass_blend,
                                  bool silhouette_only,
                                  Framebuffer &fb,
                                  std::vector<uint8_t> *mask_out)
{
  auto project = [&](const ClipVert &v, float &sx, float &sy, float &inv_z) {
    if (cam.ortho) {
      sx = cam.cx + v.cam.x * cam.fx;
      sy = cam.cy - v.cam.y * cam.fy;
      inv_z = 1.0f;
    }
    else {
      inv_z = 1.0f / v.cam.z;
      sx = cam.cx + v.cam.x * inv_z * cam.fx;
      sy = cam.cy - v.cam.y * inv_z * cam.fy;
    }
  };

  float x0, y0, iz0, x1, y1, iz1, x2, y2, iz2;
  project(v0, x0, y0, iz0);
  project(v1, x1, y1, iz1);
  project(v2, x2, y2, iz2);
  if (!std::isfinite(x0) || !std::isfinite(y0) || !std::isfinite(x1) || !std::isfinite(y1) ||
      !std::isfinite(x2) || !std::isfinite(y2))
  {
    return;
  }

  float area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0);
  if (!std::isfinite(area) || std::fabs(area) < 1e-6f) return;
  bool back_facing = (area > 0.0f); /* screen +y down -> CCW front-facing has area < 0 */
  if (back_facing && !mat.double_sided && !silhouette_only) return;
  float inv_area = 1.0f / area;

  /* Clamp float bounds before converting to int so extreme projected coordinates never cause UB. */
  const float fmin_x = std::clamp(std::floor(std::min({x0, x1, x2})), 0.0f, float(fb.w));
  const float fmax_x = std::clamp(std::ceil(std::max({x0, x1, x2})), -1.0f, float(fb.w - 1));
  const float fmin_y = std::clamp(std::floor(std::min({y0, y1, y2})), 0.0f, float(fb.h));
  const float fmax_y = std::clamp(std::ceil(std::max({y0, y1, y2})), -1.0f, float(fb.h - 1));
  const int min_x = int(fmin_x);
  const int max_x = int(fmax_x);
  const int min_y = int(fmin_y);
  const int max_y = int(fmax_y);
  if (min_x > max_x || min_y > max_y) return;

  const ImageRGBA *base_tex =
      (has_buv && mat.base_tex >= 0 && size_t(mat.base_tex) < textures.size()) ? &textures[size_t(mat.base_tex)] : nullptr;
  const ImageRGBA *em_tex =
      (has_euv && mat.emissive_tex >= 0 && size_t(mat.emissive_tex) < textures.size()) ? &textures[size_t(mat.emissive_tex)] : nullptr;
  const bool nearest = shade.retro;
  const float nflip = back_facing ? -1.0f : 1.0f;
  const Vec3 view_dir{-cam.forward.x, -cam.forward.y, -cam.forward.z};
  const Vec3 spec_hdir = norm3(shade.key_dir + view_dir);

  /* Edge function increments. */
  float e0_dx = y1 - y2, e0_dy = x2 - x1;
  float e1_dx = y2 - y0, e1_dy = x0 - x2;
  float e2_dx = y0 - y1, e2_dy = x1 - x0;

  float px0 = float(min_x) + 0.5f;
  float py0 = float(min_y) + 0.5f;
  float e0_row = (px0 - x1) * (y2 - y1) - (py0 - y1) * (x2 - x1);
  float e1_row = (px0 - x2) * (y0 - y2) - (py0 - y2) * (x0 - x2);
  float e2_row = (px0 - x0) * (y1 - y0) - (py0 - y0) * (x1 - x0);
  /* Match sign convention with `area = (x1-x0)*(y2-y0) - (y1-y0)*(x2-x0)`:
   * (p - x0) x (p1 - p0) has same sign as area when inside!
   * Note: e2_row = (p-p0)x(p1-p0) = (px-x0)*(y1-y0)-(py-y0)*(x1-x0). Wait:
   * for p = p2: (x2-x0)*(y1-y0)-(y2-y0)*(x1-x0) = -area!
   * So negate all edge functions so inside has same sign as +area (i.e. w >= 0 when multiplied by -inv_area). */
  e0_row = -e0_row; e1_row = -e1_row; e2_row = -e2_row;
  float s_e0_dx = -(y2 - y1), s_e0_dy = (x2 - x1);
  float s_e1_dx = -(y0 - y2), s_e1_dy = (x0 - x2);
  float s_e2_dx = -(y1 - y0), s_e2_dy = (x1 - x0);
  (void)e0_dx; (void)e0_dy; (void)e1_dx; (void)e1_dy; (void)e2_dx; (void)e2_dy;

  if (area < 0.0f) {
    e0_row = -e0_row; e1_row = -e1_row; e2_row = -e2_row;
    s_e0_dx = -s_e0_dx; s_e0_dy = -s_e0_dy;
    s_e1_dx = -s_e1_dx; s_e1_dy = -s_e1_dy;
    s_e2_dx = -s_e2_dx; s_e2_dy = -s_e2_dy;
    inv_area = -inv_area;
  }

  for (int y = min_y; y <= max_y; ++y) {
    float w0 = e0_row;
    float w1 = e1_row;
    float w2 = e2_row;
    size_t row_idx = size_t(y) * size_t(fb.w);
    for (int x = min_x; x <= max_x; ++x) {
      if (w0 >= 0.0f && w1 >= 0.0f && w2 >= 0.0f) {
        float b0 = w0 * inv_area;
        float b1 = w1 * inv_area;
        float b2 = w2 * inv_area;

        float z;
        float p0, p1, p2;
        if (cam.ortho) {
          z = b0 * v0.cam.z + b1 * v1.cam.z + b2 * v2.cam.z;
          p0 = b0; p1 = b1; p2 = b2;
        }
        else {
          float iz = b0 * iz0 + b1 * iz1 + b2 * iz2;
          z = 1.0f / iz;
          p0 = b0 * iz0 * z;
          p1 = b1 * iz1 * z;
          p2 = b2 * iz2 * z;
        }

        size_t pidx = row_idx + size_t(x);
        if (z < fb.depth[pidx] && z >= cam.near_z && z <= cam.far_z) {
          if (silhouette_only) {
            if (mat.alpha_mode == AlphaMode::Mask && base_tex != nullptr) {
              float u = p0 * v0.uv.x + p1 * v1.uv.x + p2 * v2.uv.x;
              float v = p0 * v0.uv.y + p1 * v1.uv.y + p2 * v2.uv.y;
              mat.base_xform.apply(u, v);
              float tcol[4];
              sample_tex(*base_tex, u, v, true, tcol);
              if (tcol[3] * mat.base_color[3] < mat.alpha_cutoff) {
                w0 += s_e0_dx; w1 += s_e1_dx; w2 += s_e2_dx;
                continue;
              }
            }
            fb.depth[pidx] = z;
            if (mask_out) (*mask_out)[pidx] = 1;
            w0 += s_e0_dx; w1 += s_e1_dx; w2 += s_e2_dx;
            continue;
          }

          float br = mat.base_color[0] * (p0 * v0.col[0] + p1 * v1.col[0] + p2 * v2.col[0]);
          float bg = mat.base_color[1] * (p0 * v0.col[1] + p1 * v1.col[1] + p2 * v2.col[1]);
          float bb = mat.base_color[2] * (p0 * v0.col[2] + p1 * v1.col[2] + p2 * v2.col[2]);
          float ba = mat.base_color[3] * (p0 * v0.col[3] + p1 * v1.col[3] + p2 * v2.col[3]);

          if (base_tex != nullptr) {
            float u = p0 * v0.uv.x + p1 * v1.uv.x + p2 * v2.uv.x;
            float v = p0 * v0.uv.y + p1 * v1.uv.y + p2 * v2.uv.y;
            mat.base_xform.apply(u, v);
            float tcol[4];
            sample_tex(*base_tex, u, v, nearest, tcol);
            br *= tcol[0]; bg *= tcol[1]; bb *= tcol[2]; ba *= tcol[3];
          }

          if (mat.alpha_mode == AlphaMode::Mask && ba < mat.alpha_cutoff) {
            w0 += s_e0_dx; w1 += s_e1_dx; w2 += s_e2_dx;
            continue;
          }

          float cr = br, cg = bg, cb = bb;
          if (!mat.unlit) {
            Vec3 n = norm3({(p0 * v0.normal.x + p1 * v1.normal.x + p2 * v2.normal.x) * nflip,
                            (p0 * v0.normal.y + p1 * v1.normal.y + p2 * v2.normal.y) * nflip,
                            (p0 * v0.normal.z + p1 * v1.normal.z + p2 * v2.normal.z) * nflip});
            float ndl = std::max(0.0f, dot3(n, shade.key_dir));
            float ndf = std::max(0.0f, dot3(n, shade.fill_dir));
            if (shade.retro) {
              ndl = std::floor(ndl * 3.5f + 0.35f) / 3.5f;
              ndf = std::floor(ndf * 2.0f) / 2.0f;
            }
            float hemi = n.y * 0.5f + 0.5f;
            float ar = shade.ground_col[0] * (1.0f - hemi) + shade.sky_col[0] * hemi;
            float ag = shade.ground_col[1] * (1.0f - hemi) + shade.sky_col[1] * hemi;
            float ab = shade.ground_col[2] * (1.0f - hemi) + shade.sky_col[2] * hemi;

            float lr = ar + shade.key_col[0] * ndl + shade.fill_col[0] * ndf;
            float lg = ag + shade.key_col[1] * ndl + shade.fill_col[1] * ndf;
            float lb = ab + shade.key_col[2] * ndl + shade.fill_col[2] * ndf;

            /* Subtle metallic specular sheen. */
            float diff_scale = 1.0f - 0.35f * mat.metallic;
            cr = br * lr * diff_scale;
            cg = bg * lg * diff_scale;
            cb = bb * lb * diff_scale;
            if (ndl > 0.0f && mat.roughness < 0.85f) {
              float ndh = std::max(0.0f, dot3(n, spec_hdir));
              float gloss = std::max(2.0f, 32.0f * (1.0f - mat.roughness));
              float spec = std::pow(ndh, gloss) * (0.12f + 0.45f * mat.metallic);
              cr += spec * (0.5f + 0.5f * br);
              cg += spec * (0.5f + 0.5f * bg);
              cb += spec * (0.5f + 0.5f * bb);
            }
          }

          /* Emissive contribution. */
          float er = mat.emissive[0], eg = mat.emissive[1], eb = mat.emissive[2];
          if (em_tex != nullptr) {
            float u = p0 * v0.euv.x + p1 * v1.euv.x + p2 * v2.euv.x;
            float v = p0 * v0.euv.y + p1 * v1.euv.y + p2 * v2.euv.y;
            mat.emissive_xform.apply(u, v);
            float ecol[4];
            sample_tex(*em_tex, u, v, nearest, ecol);
            er *= ecol[0]; eg *= ecol[1]; eb *= ecol[2];
          }
          cr += er; cg += eg; cb += eb;

          if (shade.fog) {
            float f = std::clamp((z - shade.fog_start) / std::max(1e-3f, shade.fog_end - shade.fog_start), 0.0f, 1.0f);
            cr = cr * (1.0f - f) + shade.fog_color[0] * f;
            cg = cg * (1.0f - f) + shade.fog_color[1] * f;
            cb = cb * (1.0f - f) + shade.fog_color[2] * f;
          }

          /* Soft Reinhard tone map -> sRGB. */
          cr = linear_to_srgb(cr / (1.0f + 0.25f * cr));
          cg = linear_to_srgb(cg / (1.0f + 0.25f * cg));
          cb = linear_to_srgb(cb / (1.0f + 0.25f * cb));

          uint8_t *dst = &fb.color.px[pidx * 4];
          if (pass_blend && ba < 0.999f) {
            const float sa = std::clamp(ba, 0.0f, 1.0f);
            if (sa > 1e-4f) {
              /* Straight-alpha Porter-Duff "over" compositing (handles transparent backgrounds cleanly). */
              const float da = float(dst[3]) * (1.0f / 255.0f);
              const float da_rem = da * (1.0f - sa);
              const float out_a = sa + da_rem;
              if (out_a > 1e-6f) {
                const float inv_out = 1.0f / out_a;
                dst[0] = clamp_u8((cr * 255.0f * sa + float(dst[0]) * da_rem) * inv_out);
                dst[1] = clamp_u8((cg * 255.0f * sa + float(dst[1]) * da_rem) * inv_out);
                dst[2] = clamp_u8((cb * 255.0f * sa + float(dst[2]) * da_rem) * inv_out);
                dst[3] = clamp_u8(out_a * 255.0f);
              }
            }
          }
          else {
            fb.depth[pidx] = z;
            dst[0] = clamp_u8(cr * 255.0f);
            dst[1] = clamp_u8(cg * 255.0f);
            dst[2] = clamp_u8(cb * 255.0f);
            dst[3] = 255;
          }
        }
      }
      w0 += s_e0_dx;
      w1 += s_e1_dx;
      w2 += s_e2_dx;
    }
    e0_row += s_e0_dy;
    e1_row += s_e1_dy;
    e2_row += s_e2_dy;
  }
}

static void clip_and_rasterize(const ClipVert tri[3],
                               const Camera &cam,
                               const RenderMaterial &mat,
                               bool has_buv,
                               bool has_euv,
                               const std::vector<ImageRGBA> &textures,
                               const ShadeSettings &shade,
                               bool pass_blend,
                               bool silhouette_only,
                               Framebuffer &fb,
                               std::vector<uint8_t> *mask_out)
{
  const float nz = cam.near_z;
  bool in0 = (tri[0].cam.z >= nz);
  bool in1 = (tri[1].cam.z >= nz);
  bool in2 = (tri[2].cam.z >= nz);
  int count = int(in0) + int(in1) + int(in2);
  if (count == 0) return;
  if (count == 3) {
    rasterize_tri_clipped(tri[0], tri[1], tri[2], cam, mat, has_buv, has_euv, textures, shade, pass_blend, silhouette_only, fb, mask_out);
    return;
  }
  /* Sutherland-Hodgman clip against z >= near_z. */
  ClipVert poly[4];
  int np = 0;
  for (int i = 0; i < 3; ++i) {
    const ClipVert &a = tri[i];
    const ClipVert &b = tri[(i + 1) % 3];
    bool ia = (a.cam.z >= nz);
    bool ib = (b.cam.z >= nz);
    if (ia) poly[np++] = a;
    if (ia != ib) {
      float t = (nz - a.cam.z) / (b.cam.z - a.cam.z);
      poly[np++] = lerp_vert(a, b, t);
    }
  }
  if (np >= 3) {
    rasterize_tri_clipped(poly[0], poly[1], poly[2], cam, mat, has_buv, has_euv, textures, shade, pass_blend, silhouette_only, fb, mask_out);
  }
  if (np == 4) {
    rasterize_tri_clipped(poly[0], poly[2], poly[3], cam, mat, has_buv, has_euv, textures, shade, pass_blend, silhouette_only, fb, mask_out);
  }
}

static void render_model_transformed(const RenderModel &model,
                                     const Mat4 *xform,
                                     const Camera &cam,
                                     const ShadeSettings &shade,
                                     bool silhouette_only,
                                     Framebuffer &fb,
                                     std::vector<uint8_t> *mask_out)
{
  /* Cofactor normal matrix + mirror-winding detection for instance transforms. */
  bool flip_winding = false;
  float n00 = 1, n01 = 0, n02 = 0;
  float n10 = 0, n11 = 1, n12 = 0;
  float n20 = 0, n21 = 0, n22 = 1;
  if (xform != nullptr) {
    const float a00 = xform->m[0], a01 = xform->m[4], a02 = xform->m[8];
    const float a10 = xform->m[1], a11 = xform->m[5], a12 = xform->m[9];
    const float a20 = xform->m[2], a21 = xform->m[6], a22 = xform->m[10];
    const float det = xform->det3();
    flip_winding = (det < 0.0f);
    n00 = (a11 * a22 - a12 * a21); n01 = -(a10 * a22 - a12 * a20); n02 = (a10 * a21 - a11 * a20);
    n10 = -(a01 * a22 - a02 * a21); n11 = (a00 * a22 - a02 * a20); n12 = -(a00 * a21 - a01 * a20);
    n20 = (a01 * a12 - a02 * a11); n21 = -(a00 * a12 - a02 * a10); n22 = (a00 * a11 - a01 * a10);
    if (flip_winding) {
      n00 = -n00; n01 = -n01; n02 = -n02;
      n10 = -n10; n11 = -n11; n12 = -n12;
      n20 = -n20; n21 = -n21; n22 = -n22;
    }
  }

  RenderMaterial default_mat;
  auto draw_pass = [&](bool pass_blend) {
    for (const auto &p : model.prims) {
      const RenderMaterial &mat =
          (p.mat_idx >= 0 && size_t(p.mat_idx) < model.materials.size()) ? model.materials[size_t(p.mat_idx)] : default_mat;
      bool is_blend = (mat.alpha_mode == AlphaMode::Blend);
      if (silhouette_only) {
        if (pass_blend) continue;
      }
      else if (is_blend != pass_blend) {
        continue;
      }

      /* Coarse AABB frustum cull. */
      if (xform == nullptr) {
        if (!cam.aabb_in_frustum(p.bmin, p.bmax)) continue;
      }
      else {
        Vec3 tbmin{1e30f, 1e30f, 1e30f}, tbmax{-1e30f, -1e30f, -1e30f};
        for (int c = 0; c < 8; ++c) {
          float tp[3];
          xform->transform_point((c & 1) ? p.bmax.x : p.bmin.x,
                                 (c & 2) ? p.bmax.y : p.bmin.y,
                                 (c & 4) ? p.bmax.z : p.bmin.z,
                                 tp[0], tp[1], tp[2]);
          tbmin.x = std::min(tbmin.x, tp[0]); tbmin.y = std::min(tbmin.y, tp[1]); tbmin.z = std::min(tbmin.z, tp[2]);
          tbmax.x = std::max(tbmax.x, tp[0]); tbmax.y = std::max(tbmax.y, tp[1]); tbmax.z = std::max(tbmax.z, tp[2]);
        }
        if (!cam.aabb_in_frustum(tbmin, tbmax)) continue;
      }

      const size_t nv = p.pos.size();
      std::vector<Vec3> cam_pos(nv);
      std::vector<Vec3> w_pos;
      if (!p.has_normals || shade.flat) w_pos.resize(nv);

      for (size_t i = 0; i < nv; ++i) {
        Vec3 wp = p.pos[i];
        if (xform != nullptr) {
          float tx, ty, tz;
          xform->transform_point(wp.x, wp.y, wp.z, tx, ty, tz);
          wp = {tx, ty, tz};
        }
        if (!w_pos.empty()) w_pos[i] = wp;
        cam_pos[i] = cam.to_cam(wp);
      }

      auto select_uv = [&](int tc) -> const std::vector<Vec2> * {
        if (tc == 0) return p.has_uv0 ? &p.uv0 : nullptr;
        if (tc == 1) return p.has_uv1 ? &p.uv1 : nullptr;
        return nullptr;
      };
      const std::vector<Vec2> *buv = select_uv(mat.base_uv);
      const std::vector<Vec2> *euv = select_uv(mat.emissive_uv);

      for (size_t i = 0; i + 2 < p.idx.size(); i += 3) {
        uint32_t i0 = p.idx[i], i1 = p.idx[i + 1], i2 = p.idx[i + 2];
        if (flip_winding) std::swap(i1, i2);
        if (cam_pos[i0].z < cam.near_z && cam_pos[i1].z < cam.near_z && cam_pos[i2].z < cam.near_z) continue;
        if (cam_pos[i0].z > cam.far_z && cam_pos[i1].z > cam.far_z && cam_pos[i2].z > cam.far_z) continue;

        Vec3 fn{0, 1, 0};
        if (!silhouette_only && (!p.has_normals || shade.flat)) {
          fn = norm3(cross3(w_pos[i1] - w_pos[i0], w_pos[i2] - w_pos[i0]));
        }

        ClipVert tri[3];
        uint32_t ids[3] = {i0, i1, i2};
        for (int k = 0; k < 3; ++k) {
          uint32_t vi = ids[k];
          tri[k].cam = cam_pos[vi];
          if (!silhouette_only) {
            if (p.has_normals && !shade.flat) {
              Vec3 wn = p.norm[vi];
              if (xform != nullptr) {
                wn = norm3({n00 * wn.x + n01 * wn.y + n02 * wn.z,
                            n10 * wn.x + n11 * wn.y + n12 * wn.z,
                            n20 * wn.x + n21 * wn.y + n22 * wn.z});
              }
              tri[k].normal = wn;
            }
            else {
              tri[k].normal = fn;
            }
          }
          tri[k].uv = buv ? (*buv)[vi] : Vec2{0, 0};
          tri[k].euv = euv ? (*euv)[vi] : Vec2{0, 0};
          if (p.has_col0 && !silhouette_only) {
            const auto &c = p.col0[vi];
            tri[k].col[0] = c[0];
            tri[k].col[1] = c[1];
            tri[k].col[2] = c[2];
            tri[k].col[3] = c[3];
          }
          else {
            tri[k].col[0] = tri[k].col[1] = tri[k].col[2] = tri[k].col[3] = 1.0f;
          }
        }
        clip_and_rasterize(tri, cam, mat, buv != nullptr, euv != nullptr, model.textures, shade, pass_blend, silhouette_only, fb, mask_out);
      }
    }
  };

  draw_pass(false);
  if (!silhouette_only) draw_pass(true);
}

static Camera frame_model_camera(const Vec3 &bmin,
                                 const Vec3 &bmax,
                                 int w,
                                 int h,
                                 float az_deg,
                                 float el_deg,
                                 float fov_deg,
                                 bool ortho)
{
  Vec3 center = (bmin + bmax) * 0.5f;
  Vec3 ext = (bmax - bmin) * 0.5f;
  float radius = std::max(1e-3f, len3(ext));

  float az = az_deg * kPi / 180.0f;
  float el = std::clamp(el_deg, -89.5f, 89.5f) * kPi / 180.0f;
  Vec3 dir{std::cos(el) * std::sin(az), std::sin(el), std::cos(el) * std::cos(az)};

  float aspect = float(w) / float(std::max(1, h));
  float half_fov = std::clamp(fov_deg, 5.0f, 150.0f) * 0.5f * kPi / 180.0f;
  float dist = radius / std::sin(half_fov) * 1.15f;
  if (aspect < 1.0f) dist /= aspect;

  Camera cam;
  Vec3 world_up = (std::fabs(el_deg) > 85.0f) ? Vec3{0.0f, 0.0f, -1.0f} : Vec3{0.0f, 1.0f, 0.0f};
  float ohh = radius * 1.15f;
  if (aspect < 1.0f) ohh /= aspect;
  cam.build(center + dir * (ortho ? (radius * 3.0f) : dist),
            center,
            world_up,
            w,
            h,
            ortho,
            fov_deg,
            ohh,
            std::max(1e-4f, radius * 0.01f),
            std::max(10.0f, dist + radius * 4.0f));
  return cam;
}

static bool is_valid_shot_view(const std::string &view)
{
  return view == "three-quarter" || view == "3/4" || view == "front" || view == "back" ||
         view == "left" || view == "right" || view == "top" || view == "bottom" || view == "sheet";
}

static void view_angles(const std::string &view, float &az, float &el)
{
  if (view == "front") { az = 0.0f; el = 0.0f; }
  else if (view == "back") { az = 180.0f; el = 0.0f; }
  else if (view == "right") { az = 90.0f; el = 0.0f; }
  else if (view == "left") { az = -90.0f; el = 0.0f; }
  else if (view == "top") { az = 0.0f; el = 89.0f; }
  else if (view == "bottom") { az = 0.0f; el = -89.0f; }
  else { az = 35.0f; el = 22.0f; }
}

static ShadeSettings make_shade_settings(bool retro, bool dusk, bool flat, bool fog, float fstart, float fend)
{
  ShadeSettings s;
  s.retro = retro;
  s.dusk = dusk;
  s.flat = flat;
  s.fog = fog || retro;
  s.fog_start = fstart;
  s.fog_end = fend;
  if (dusk) {
    s.key_dir = norm3({-0.6f, 0.25f, -0.75f});
    s.key_col[0] = 1.15f; s.key_col[1] = 0.62f; s.key_col[2] = 0.42f;
    s.fill_col[0] = 0.20f; s.fill_col[1] = 0.28f; s.fill_col[2] = 0.52f;
    s.sky_col[0] = 0.16f; s.sky_col[1] = 0.20f; s.sky_col[2] = 0.36f;
    s.ground_col[0] = 0.08f; s.ground_col[1] = 0.07f; s.ground_col[2] = 0.12f;
    s.fog_color[0] = 0.12f; s.fog_color[1] = 0.11f; s.fog_color[2] = 0.20f;
  }
  return s;
}

static void blit_image(ImageRGBA &dst, const ImageRGBA &src, int ox, int oy)
{
  for (int y = 0; y < src.h; ++y) {
    int dy = oy + y;
    if (dy < 0 || dy >= dst.h) continue;
    for (int x = 0; x < src.w; ++x) {
      int dx = ox + x;
      if (dx < 0 || dx >= dst.w) continue;
      std::memcpy(&dst.px[(size_t(dy) * size_t(dst.w) + size_t(dx)) * 4],
                  &src.px[(size_t(y) * size_t(src.w) + size_t(x)) * 4],
                  4);
    }
  }
}

}  // namespace

/* -------------------------------------------------------------------- */
/* Public commands                                                       */

CommandOutput run_shot(const std::string &path, const ShotOptions &opts)
try {
  CommandOutput res;
  if (!opts.has_custom_angles && !is_valid_shot_view(opts.view)) {
    res.exit_code = 80;
    res.json = {
        {"ok", false},
        {"error", "invalid --view '" + opts.view + "' (expected three-quarter, front, back, left, right, top, bottom, or sheet)"},
        {"file", path},
    };
    return res;
  }
  RenderModel model;
  std::string err;
  int max_tex = opts.retro ? std::min(opts.max_tex_side, 256) : opts.max_tex_side;
  if (!load_render_model(path, max_tex, true, model, err)) {
    res.exit_code = 1;
    res.json = {{"ok", false}, {"error", err}, {"file", path}};
    return res;
  }
  if (model.empty()) {
    res.exit_code = 1;
    res.json = {{"ok", false}, {"error", "model contains no renderable triangles"}, {"file", path}};
    return res;
  }

  int w = std::clamp(opts.width, 16, 4096);
  int h = std::clamp(opts.height, 16, 4096);
  ShadeSettings shade = make_shade_settings(opts.retro, opts.dusk, opts.flat, false, 100.0f, 400.0f);
  if (opts.retro) {
    float radius = std::max(0.1f, len3((model.bmax - model.bmin) * 0.5f));
    shade.fog_start = radius * 3.0f;
    shade.fog_end = radius * 12.0f;
  }

  ImageRGBA final_img;
  if (!opts.has_custom_angles && opts.view == "sheet") {
    int cw = std::max(32, w / 2);
    int ch = std::max(32, h / 2);
    final_img.w = cw * 2;
    final_img.h = ch * 2;
    final_img.has_alpha = opts.transparent_bg;
    final_img.px.assign(size_t(final_img.w) * size_t(final_img.h) * 4, 255);
    const std::array<std::pair<const char *, std::pair<float, float>>, 4> views = {{
        {"FRONT", {0.0f, 0.0f}},
        {"RIGHT", {90.0f, 0.0f}},
        {"BACK", {180.0f, 0.0f}},
        {"3/4", {35.0f, 22.0f}},
    }};
    for (int i = 0; i < 4; ++i) {
      Framebuffer fb;
      fb.init(cw, ch, opts.bg[0], opts.bg[1], opts.bg[2], opts.transparent_bg ? 0 : 255);
      if (!opts.transparent_bg && opts.dusk) fb.fill_sky_gradient(true, opts.retro);
      Camera cam = frame_model_camera(model.bmin, model.bmax, cw, ch,
                                      views[size_t(i)].second.first, views[size_t(i)].second.second,
                                      opts.fov_deg, opts.ortho);
      render_model_transformed(model, nullptr, cam, shade, false, fb, nullptr);
      draw_text_5x7(fb.color, 8, 8, views[size_t(i)].first, 240, 244, 252, 255, 1);
      blit_image(final_img, fb.color, (i % 2) * cw, (i / 2) * ch);
    }
  }
  else {
    float az = opts.azimuth_deg, el = opts.elevation_deg;
    if (!opts.has_custom_angles) view_angles(opts.view, az, el);
    Framebuffer fb;
    fb.init(w, h, opts.bg[0], opts.bg[1], opts.bg[2], opts.transparent_bg ? 0 : 255);
    if (!opts.transparent_bg && opts.dusk) fb.fill_sky_gradient(true, opts.retro);
    Camera cam = frame_model_camera(model.bmin, model.bmax, w, h, az, el, opts.fov_deg, opts.ortho);
    render_model_transformed(model, nullptr, cam, shade, false, fb, nullptr);
    final_img = std::move(fb.color);
  }

  if (!opts.out_path.empty()) {
    if (!write_png_file(opts.out_path, final_img, err)) {
      res.exit_code = 1;
      res.json = {{"ok", false}, {"error", err}, {"out", opts.out_path}};
      return res;
    }
  }
  if (opts.return_png_bytes && opts.out_png_bytes != nullptr) {
    if (!encode_png_bytes(final_img, *opts.out_png_bytes, err, opts.transparent_bg)) {
      res.exit_code = 1;
      res.json = {{"ok", false}, {"error", err.empty() ? "PNG encode failed" : err}, {"file", path}};
      return res;
    }
  }

  res.exit_code = 0;
  res.json = {
      {"ok", true},
      {"file", path},
      {"out", opts.out_path},
      {"view", opts.view},
      {"width", final_img.w},
      {"height", final_img.h},
      {"triangles", model.total_tris},
      {"retro", opts.retro},
  };
  return res;
}
catch (const std::exception &ex) {
  CommandOutput res;
  res.exit_code = 1;
  res.json = {{"ok", false}, {"error", std::string("shot failed: ") + ex.what()}, {"file", path}};
  return res;
}

CommandOutput run_silhouette(const std::string &path, const SilhouetteOptions &opts)
try {
  CommandOutput res;
  RenderModel m_a;
  std::string err;
  if (!load_render_model(path, 256, true, m_a, err) || m_a.empty()) {
    res.exit_code = 1;
    res.json = {{"ok", false}, {"error", err.empty() ? "no geometry" : err}, {"file", path}};
    return res;
  }

  bool has_b = !opts.against_path.empty();
  RenderModel m_b;
  if (has_b) {
    if (!load_render_model(opts.against_path, 256, true, m_b, err) || m_b.empty()) {
      res.exit_code = 1;
      res.json = {{"ok", false}, {"error", err.empty() ? "reference has no geometry" : err}, {"against", opts.against_path}};
      return res;
    }
  }

  Vec3 bmin = m_a.bmin, bmax = m_a.bmax;
  if (has_b) {
    bmin.x = std::min(bmin.x, m_b.bmin.x); bmin.y = std::min(bmin.y, m_b.bmin.y); bmin.z = std::min(bmin.z, m_b.bmin.z);
    bmax.x = std::max(bmax.x, m_b.bmax.x); bmax.y = std::max(bmax.y, m_b.bmax.y); bmax.z = std::max(bmax.z, m_b.bmax.z);
  }

  const int sz = std::clamp(opts.size, 32, 1024);
  const std::array<std::pair<const char *, std::pair<float, float>>, 5> views = {{
      {"front", {0.0f, 0.0f}},
      {"back", {180.0f, 0.0f}},
      {"left", {-90.0f, 0.0f}},
      {"right", {90.0f, 0.0f}},
      {"top", {0.0f, 89.0f}},
  }};

  ShadeSettings shade;
  Json jviews = Json::object();
  double iou_sum = 0.0;
  double min_view_iou = 1.0;

  ImageRGBA sheet;
  bool want_sheet = !opts.out_path.empty() || opts.return_png_bytes;
  if (want_sheet) {
    sheet.w = sz * 5;
    sheet.h = sz;
    sheet.has_alpha = false;
    sheet.px.assign(size_t(sheet.w) * size_t(sheet.h) * 4, 255);
  }

  for (int vi = 0; vi < 5; ++vi) {
    Camera cam = frame_model_camera(bmin, bmax, sz, sz,
                                    views[size_t(vi)].second.first, views[size_t(vi)].second.second,
                                    35.0f, true);
    Framebuffer fb_a;
    fb_a.init(sz, sz, 20, 22, 28, 255);
    std::vector<uint8_t> mask_a(size_t(sz) * size_t(sz), 0);
    render_model_transformed(m_a, nullptr, cam, shade, true, fb_a, &mask_a);

    uint64_t area_a = 0;
    int x0 = sz, y0 = sz, x1 = 0, y1 = 0;
    for (int y = 0; y < sz; ++y) {
      for (int x = 0; x < sz; ++x) {
        if (mask_a[size_t(y) * size_t(sz) + size_t(x)]) {
          area_a++;
          x0 = std::min(x0, x); y0 = std::min(y0, y);
          x1 = std::max(x1, x + 1); y1 = std::max(y1, y + 1);
        }
      }
    }
    double total_px = double(sz) * double(sz);
    double bbox_px = (x1 > x0 && y1 > y0) ? double(x1 - x0) * double(y1 - y0) : 1.0;
    double fill = (area_a > 0) ? (double(area_a) / bbox_px) : 0.0;
    double aspect = (y1 > y0) ? (double(x1 - x0) / double(y1 - y0)) : 0.0;

    /* Horizontal symmetry around occupied bbox center. */
    uint64_t sym_inter = 0, sym_union = 0;
    if (x1 > x0) {
      for (int y = y0; y < y1; ++y) {
        for (int x = x0; x < x1; ++x) {
          int mx = x0 + (x1 - 1 - (x - x0));
          bool a = mask_a[size_t(y) * size_t(sz) + size_t(x)] != 0;
          bool b = mask_a[size_t(y) * size_t(sz) + size_t(mx)] != 0;
          if (a && b) sym_inter++;
          if (a || b) sym_union++;
        }
      }
    }
    double symmetry = (sym_union > 0) ? (double(sym_inter) / double(sym_union)) : 1.0;

    Json jv = {
        {"area_ratio", double(area_a) / total_px},
        {"fill", fill},
        {"symmetry", symmetry},
        {"aspect", aspect},
    };

    std::vector<uint8_t> mask_b;
    if (has_b) {
      Framebuffer fb_b;
      fb_b.init(sz, sz, 20, 22, 28, 255);
      mask_b.assign(size_t(sz) * size_t(sz), 0);
      render_model_transformed(m_b, nullptr, cam, shade, true, fb_b, &mask_b);
      uint64_t inter = 0, uni = 0;
      for (size_t i = 0; i < mask_a.size(); ++i) {
        bool a = mask_a[i] != 0, b = mask_b[i] != 0;
        if (a && b) inter++;
        if (a || b) uni++;
      }
      double iou = (uni > 0) ? (double(inter) / double(uni)) : 1.0;
      jv["iou"] = iou;
      iou_sum += iou;
      min_view_iou = std::min(min_view_iou, iou);
    }

    if (want_sheet) {
      ImageRGBA tile;
      tile.w = sz; tile.h = sz;
      tile.px.resize(size_t(sz) * size_t(sz) * 4);
      for (size_t i = 0; i < mask_a.size(); ++i) {
        bool a = mask_a[i] != 0;
        bool b = has_b ? (mask_b[i] != 0) : false;
        uint8_t *p = &tile.px[i * 4];
        if (!has_b) {
          p[0] = a ? 235 : 22;
          p[1] = a ? 240 : 25;
          p[2] = a ? 248 : 32;
        }
        else if (a && b) {
          p[0] = 225; p[1] = 232; p[2] = 240; /* overlap = neutral light */
        }
        else if (a) {
          p[0] = 72; p[1] = 216; p[2] = 128; /* added in subject = green */
        }
        else if (b) {
          p[0] = 232; p[1] = 82; p[2] = 82; /* missing vs reference = red */
        }
        else {
          p[0] = 20; p[1] = 23; p[2] = 30;
        }
        p[3] = 255;
      }
      draw_text_5x7(tile, 6, 6, views[size_t(vi)].first, 250, 250, 255, 255, 1);
      blit_image(sheet, tile, vi * sz, 0);
    }

    jviews[views[size_t(vi)].first] = jv;
  }

  if (!opts.out_path.empty()) {
    if (!write_png_file(opts.out_path, sheet, err)) {
      res.exit_code = 1;
      res.json = {{"ok", false}, {"error", err}, {"out", opts.out_path}};
      return res;
    }
  }
  if (opts.return_png_bytes && opts.out_png_bytes != nullptr) {
    if (!encode_png_bytes(sheet, *opts.out_png_bytes, err, false)) {
      res.exit_code = 1;
      res.json = {{"ok", false}, {"error", err.empty() ? "PNG encode failed" : err}, {"file", path}};
      return res;
    }
  }

  Json issues = Json::array();
  if (has_b && opts.min_iou > 0.0 && (iou_sum / 5.0) < opts.min_iou) {
    issues.push_back({
        {"code", "silhouette_iou_low"},
        {"severity", "error"},
        {"message", "mean silhouette IoU below threshold"},
        {"mean_iou", iou_sum / 5.0},
        {"min_iou", opts.min_iou},
    });
  }

  res.exit_code = issues.empty() ? 0 : 2;
  res.json = {
      {"ok", issues.empty()},
      {"file", path},
      {"views", jviews},
      {"issues", issues},
  };
  if (has_b) {
    res.json["against"] = opts.against_path;
    res.json["mean_iou"] = iou_sum / 5.0;
    res.json["min_view_iou"] = min_view_iou;
  }
  if (!opts.out_path.empty()) res.json["out"] = opts.out_path;
  return res;
}
catch (const std::exception &ex) {
  CommandOutput res;
  res.exit_code = 1;
  res.json = {{"ok", false}, {"error", std::string("silhouette failed: ") + ex.what()}, {"file", path}};
  return res;
}

CommandOutput run_render(const std::string &layout_path, const RenderOptions &opts)
try {
  CommandOutput res;
  std::ifstream ifs(path_from_utf8(layout_path));
  if (!ifs) {
    res.exit_code = 1;
    res.json = {{"ok", false}, {"error", "cannot open layout file"}, {"file", layout_path}};
    return res;
  }
  Json layout;
  try {
    ifs >> layout;
  }
  catch (const std::exception &e) {
    res.exit_code = 1;
    res.json = {{"ok", false}, {"error", std::string("invalid JSON: ") + e.what()}, {"file", layout_path}};
    return res;
  }

  /* Confine untrusted layout paths: opts.models_dir (CLI/MCP) is trusted, layout JSON models_dir is confined. */
  std::string base_anchor = layout_path;
  if (!opts.models_dir.empty()) {
    base_anchor = utf8_from_path(path_from_utf8(opts.models_dir) / "__anchor__");
  }
  else if (layout.is_object() && layout.contains("models_dir")) {
    if (!layout["models_dir"].is_string()) {
      res.exit_code = 1;
      res.json = {{"ok", false}, {"error", "layout models_dir must be a string"}, {"file", layout_path}};
      return res;
    }
    const std::string lmd = layout["models_dir"].get<std::string>();
    if (!lmd.empty() && lmd != "." && lmd != "./") {
      std::string resolved_dir;
      if (!resolve_confined_uri(layout_path, lmd, resolved_dir)) {
        res.exit_code = 1;
        res.json = {{"ok", false}, {"error", "layout models_dir escapes layout directory: " + lmd}, {"file", layout_path}};
        return res;
      }
      base_anchor = utf8_from_path(path_from_utf8(resolved_dir) / "__anchor__");
    }
  }

  const Json *items = nullptr;
  if (layout.is_object()) {
    if (const Json *p = jv_arr(layout, "placements")) items = p;
    else if (const Json *o = jv_arr(layout, "objects")) items = o;
    else if (const Json *i = jv_arr(layout, "items")) items = i;
  }
  else if (layout.is_array()) {
    items = &layout;
  }

  if (!items || items->empty()) {
    res.exit_code = 1;
    res.json = {{"ok", false}, {"error", "layout contains no placements/objects"}, {"file", layout_path}};
    return res;
  }

  struct Instance {
    const RenderModel *model = nullptr;
    Mat4 xform = Mat4::identity();
  };
  struct CachedModel {
    std::unique_ptr<RenderModel> model;
    std::string error;
  };

  std::unordered_map<std::string, CachedModel> cache;
  std::vector<Instance> instances;
  Json skipped = Json::array();
  Vec3 scene_min{1e30f, 1e30f, 1e30f}, scene_max{-1e30f, -1e30f, -1e30f};
  uint64_t total_tris = 0;

  const int max_tex = opts.retro ? std::min(opts.max_tex_side, 256) : opts.max_tex_side;
  for (size_t idx = 0; idx < items->size(); ++idx) {
    const auto &it = (*items)[idx];
    if (!it.is_object()) {
      skipped.push_back({{"index", idx}, {"reason", "item is not an object"}});
      continue;
    }
    std::string mfile = jv_str(it, "model", "");
    if (mfile.empty()) mfile = jv_str(it, "file", "");
    if (mfile.empty()) {
      skipped.push_back({{"index", idx}, {"reason", "missing model/file"}});
      continue;
    }
    std::string full;
    if (!resolve_confined_uri(base_anchor, mfile, full)) {
      skipped.push_back({{"index", idx}, {"model", mfile}, {"reason", "model path escapes models directory"}});
      continue;
    }

    auto cit = cache.find(full);
    if (cit == cache.end()) {
      CachedModel cm;
      auto m = std::make_unique<RenderModel>();
      std::string merr;
      if (!load_render_model(full, max_tex, true, *m, merr)) {
        cm.error = merr.empty() ? "failed to load model" : merr;
      }
      else if (m->empty()) {
        cm.error = "model contains no renderable triangles";
      }
      else {
        cm.model = std::move(m);
      }
      cit = cache.emplace(full, std::move(cm)).first;
    }
    if (!cit->second.model) {
      skipped.push_back({{"index", idx}, {"model", mfile}, {"reason", cit->second.error}});
      continue;
    }

    /* Scale (scalar or 3-vector; reject zero or non-finite). */
    float s[3] = {1.0f, 1.0f, 1.0f};
    if (it.contains("scale")) {
      float sc = 1.0f;
      if (jv_num_value(it["scale"], sc)) {
        s[0] = s[1] = s[2] = sc;
      }
      else if (!jv_vec(it, "scale", 3, s)) {
        skipped.push_back({{"index", idx}, {"model", mfile}, {"reason", "invalid scale"}});
        continue;
      }
    }
    if (std::fabs(s[0]) < 1e-9f || std::fabs(s[1]) < 1e-9f || std::fabs(s[2]) < 1e-9f) {
      skipped.push_back({{"index", idx}, {"model", mfile}, {"reason", "zero scale is not allowed"}});
      continue;
    }

    const RenderModel *rm = cit->second.model.get();

    /* Position: supports unified scene `at: [x, y]` + `size: [w, d]` + optional `h`, `position: [x, y, z]`, and `x/y/z`. */
    float x = 0.0f, y = 0.0f, z = 0.0f;
    float at2[2];
    float pos3[3];
    if (jv_vec(it, "at", 2, at2, false)) {
      float sz2[2];
      float w_fp = 0.0f, d_fp = 0.0f;
      if (jv_vec(it, "size", 2, sz2, false) && sz2[0] > 0.0f && sz2[1] > 0.0f) {
        w_fp = sz2[0];
        d_fp = sz2[1];
      }
      else {
        w_fp = std::max(0.0f, (rm->bmax.x - rm->bmin.x) * std::fabs(s[0]));
        d_fp = std::max(0.0f, (rm->bmax.z - rm->bmin.z) * std::fabs(s[2]));
      }
      x = at2[0] + w_fp * 0.5f;
      y = it.contains("h") ? jv_f32(it, "h", 0.0f) : jv_f32(it, "y", 0.0f);
      z = at2[1] + d_fp * 0.5f;
    }
    else if (jv_vec(it, "position", 3, pos3, false)) {
      x = pos3[0];
      y = pos3[1];
      z = pos3[2];
    }
    else {
      x = jv_f32(it, "x", 0.0f);
      y = it.contains("y") ? jv_f32(it, "y", 0.0f) : jv_f32(it, "h", 0.0f);
      z = jv_f32(it, "z", 0.0f);
    }

    const float yaw_deg = it.contains("yaw") ? jv_f32(it, "yaw", 0.0f) : jv_f32(it, "rotation", 0.0f);
    const float sy = std::sin(yaw_deg * 0.5f * kPi / 180.0f);
    const float cy = std::cos(yaw_deg * 0.5f * kPi / 180.0f);
    const float t[3] = {x, y, z};
    const float q[4] = {0.0f, sy, 0.0f, cy};
    const Mat4 xm = Mat4::from_trs(t, q, s);

    for (int c = 0; c < 8; ++c) {
      float tp[3];
      xm.transform_point((c & 1) ? rm->bmax.x : rm->bmin.x,
                         (c & 2) ? rm->bmax.y : rm->bmin.y,
                         (c & 4) ? rm->bmax.z : rm->bmin.z,
                         tp[0], tp[1], tp[2]);
      scene_min.x = std::min(scene_min.x, tp[0]); scene_min.y = std::min(scene_min.y, tp[1]); scene_min.z = std::min(scene_min.z, tp[2]);
      scene_max.x = std::max(scene_max.x, tp[0]); scene_max.y = std::max(scene_max.y, tp[1]); scene_max.z = std::max(scene_max.z, tp[2]);
    }
    total_tris += rm->total_tris;
    instances.push_back({rm, xm});
  }

  if (instances.empty()) {
    res.exit_code = 1;
    res.json = {{"ok", false}, {"error", "no valid models loaded from layout"}, {"file", layout_path}};
    if (!skipped.empty()) res.json["skipped"] = skipped;
    return res;
  }

  const int w = std::clamp(opts.width, 32, 4096);
  const int h = std::clamp(opts.height, 32, 4096);
  Vec3 center = (scene_min + scene_max) * 0.5f;
  float radius = std::max(1.0f, len3((scene_max - scene_min) * 0.5f));
  ShadeSettings shade = make_shade_settings(opts.retro, opts.dusk, false, opts.fog || opts.retro,
                                            opts.fog ? opts.fog_start : radius * 0.9f,
                                            opts.fog ? opts.fog_end : radius * 3.8f);

  auto render_one_frame = [&](const Camera &cam) -> ImageRGBA {
    Framebuffer fb;
    fb.init(w, h, 26, 30, 40, 255);
    fb.fill_sky_gradient(opts.dusk, opts.retro);
    for (const auto &inst : instances) {
      render_model_transformed(*inst.model, &inst.xform, cam, shade, false, fb, nullptr);
    }
    return std::move(fb.color);
  };

  if (opts.orbit_frames > 0) {
    const int nframes = std::clamp(opts.orbit_frames, 1, 360);
    int hw = int(std::thread::hardware_concurrency());
    if (hw < 1) hw = 1;
    int nthreads = opts.jobs > 0 ? opts.jobs : hw;
    /* Cap concurrency to stay within a ~512 MiB framebuffer + PNG working-set budget. */
    constexpr size_t kOrbitMemBudget = 512ULL * 1024ULL * 1024ULL;
    const size_t per_thread = std::max<size_t>(1, size_t(w) * size_t(h) * 12ULL);
    const int max_mem_threads = int(std::max<size_t>(1, kOrbitMemBudget / per_thread));
    nthreads = std::clamp(nthreads, 1, std::min(nframes, max_mem_threads));

    std::vector<std::string> out_files(static_cast<size_t>(nframes));
    const fs::path out_p = opts.out_path.empty() ? fs::path("orbit") : path_from_utf8(opts.out_path);
    const bool is_dir = opts.out_path.empty() || !out_p.has_extension();
    {
      std::error_code ec;
      if (is_dir) {
        fs::create_directories(out_p, ec);
      }
      else if (out_p.has_parent_path()) {
        fs::create_directories(out_p.parent_path(), ec);
      }
    }

    std::atomic<int> next_idx{0};
    std::atomic<int> failures{0};
    auto worker = [&]() {
      try {
        while (true) {
          const int fi = next_idx.fetch_add(1);
          if (fi >= nframes) break;
          const float az = float(fi) * (360.0f / float(nframes));
          Camera cam = frame_model_camera(scene_min, scene_max, w, h, az, 24.0f, opts.fov_deg, false);
          ImageRGBA img = render_one_frame(cam);
          std::ostringstream oss;
          oss << std::setw(3) << std::setfill('0') << fi << ".png";
          const fs::path fp = is_dir ? (out_p / path_from_utf8("frame_" + oss.str())) :
                                       (out_p.parent_path() / path_from_utf8(utf8_from_path(out_p.stem()) + "_" + oss.str()));
          const std::string fp_u8 = utf8_from_path(fp);
          std::string werr;
          if (!write_png_file(fp_u8, img, werr)) {
            failures.fetch_add(1);
          }
          else {
            out_files[size_t(fi)] = fp_u8;
          }
        }
      }
      catch (...) {
        failures.fetch_add(1);
      }
    };

    std::vector<std::thread> pool;
    pool.reserve(size_t(nthreads));
    struct ThreadJoiner {
      std::vector<std::thread> &threads;
      ~ThreadJoiner()
      {
        for (auto &th : threads) {
          if (th.joinable()) th.join();
        }
      }
    } joiner{pool};
    try {
      for (int t = 0; t < nthreads; ++t) pool.emplace_back(worker);
    }
    catch (...) {
      /* If thread creation fails partway, drain remaining frames on this thread after joining. */
      worker();
    }
    for (auto &th : pool) {
      if (th.joinable()) th.join();
    }

    res.exit_code = (failures.load() == 0) ? 0 : 1;
    res.json = {
        {"ok", failures.load() == 0},
        {"file", layout_path},
        {"frames", nframes},
        {"width", w},
        {"height", h},
        {"instances", instances.size()},
        {"triangles", total_tris},
        {"outputs", out_files},
    };
    if (!skipped.empty()) res.json["skipped"] = skipped;
    return res;
  }

  Camera cam;
  if (opts.has_eye || opts.has_target) {
    Vec3 eye = opts.has_eye ? Vec3{opts.eye[0], opts.eye[1], opts.eye[2]} : (center + Vec3{radius, radius * 0.6f, radius});
    Vec3 tgt = opts.has_target ? Vec3{opts.target[0], opts.target[1], opts.target[2]} : center;
    cam.build(eye, tgt, {0, 1, 0}, w, h, false, opts.fov_deg, 1.0f, 0.1f, std::max(200.0f, radius * 8.0f));
  }
  else {
    cam = frame_model_camera(scene_min, scene_max, w, h, 35.0f, 24.0f, opts.fov_deg, false);
  }

  ImageRGBA img = render_one_frame(cam);
  std::string err;
  if (!opts.out_path.empty()) {
    if (!write_png_file(opts.out_path, img, err)) {
      res.exit_code = 1;
      res.json = {{"ok", false}, {"error", err}, {"out", opts.out_path}};
      return res;
    }
  }
  if (opts.return_png_bytes && opts.out_png_bytes != nullptr) {
    if (!encode_png_bytes(img, *opts.out_png_bytes, err, false)) {
      res.exit_code = 1;
      res.json = {{"ok", false}, {"error", err.empty() ? "PNG encode failed" : err}, {"file", layout_path}};
      return res;
    }
  }

  res.exit_code = 0;
  res.json = {
      {"ok", true},
      {"file", layout_path},
      {"out", opts.out_path},
      {"width", w},
      {"height", h},
      {"instances", instances.size()},
      {"triangles", total_tris},
      {"retro", opts.retro},
  };
  if (!skipped.empty()) res.json["skipped"] = skipped;
  return res;
}
catch (const std::exception &ex) {
  CommandOutput res;
  res.exit_code = 1;
  res.json = {{"ok", false}, {"error", std::string("render failed: ") + ex.what()}, {"file", layout_path}};
  return res;
}

CommandOutput run_diff(const std::string &path_a, const std::string &path_b, const DiffOptions &opts)
try {
  CommandOutput res;
  ImageRGBA a, b;
  std::string err;
  if (!load_image_file(path_a, a, err)) {
    res.exit_code = 1;
    res.json = {{"ok", false}, {"error", err}, {"a", path_a}};
    return res;
  }
  if (!load_image_file(path_b, b, err)) {
    res.exit_code = 1;
    res.json = {{"ok", false}, {"error", err}, {"b", path_b}};
    return res;
  }
  bool build_vis = !opts.out_path.empty() || opts.return_png_bytes;
  ImageDiffResult dr = diff_images(a, b, opts.threshold, build_vis);
  if (!dr.ok) {
    res.exit_code = 1;
    res.json = {{"ok", false}, {"error", dr.error}, {"a", path_a}, {"b", path_b}};
    return res;
  }
  if (!opts.out_path.empty()) {
    if (!write_png_file(opts.out_path, dr.vis, err)) {
      res.exit_code = 1;
      res.json = {{"ok", false}, {"error", err}, {"out", opts.out_path}};
      return res;
    }
  }
  if (opts.return_png_bytes && opts.out_png_bytes != nullptr) {
    if (!encode_png_bytes(dr.vis, *opts.out_png_bytes, err, false)) {
      res.exit_code = 1;
      res.json = {{"ok", false}, {"error", err.empty() ? "PNG encode failed" : err}, {"a", path_a}, {"b", path_b}};
      return res;
    }
  }

  Json issues = Json::array();
  if (opts.max_changed_pct >= 0.0 && dr.changed_pct > opts.max_changed_pct) {
    issues.push_back({
        {"code", "diff_changed_pct_exceeded"},
        {"severity", "error"},
        {"changed_pct", dr.changed_pct},
        {"limit", opts.max_changed_pct},
    });
  }
  if (opts.max_mean_error >= 0.0 && dr.mean_error > opts.max_mean_error) {
    issues.push_back({
        {"code", "diff_mean_error_exceeded"},
        {"severity", "error"},
        {"mean_error", dr.mean_error},
        {"limit", opts.max_mean_error},
    });
  }
  if (opts.max_changed_pct < 0.0 && opts.max_mean_error < 0.0 && dr.changed_pixels > 0) {
    issues.push_back({
        {"code", "images_differ"},
        {"severity", "error"},
        {"changed_pixels", dr.changed_pixels},
        {"changed_pct", dr.changed_pct},
    });
  }

  res.exit_code = issues.empty() ? 0 : 2;
  res.json = {
      {"ok", issues.empty()},
      {"a", path_a},
      {"b", path_b},
      {"width", dr.w},
      {"height", dr.h},
      {"threshold", opts.threshold},
      {"total_pixels", dr.total_pixels},
      {"changed_pixels", dr.changed_pixels},
      {"changed_pct", dr.changed_pct},
      {"mean_error", dr.mean_error},
      {"max_error", dr.max_error},
      {"bbox", {dr.bbox[0], dr.bbox[1], dr.bbox[2], dr.bbox[3]}},
      {"issues", issues},
  };
  if (!opts.out_path.empty()) res.json["out"] = opts.out_path;
  return res;
}
catch (const std::exception &ex) {
  CommandOutput res;
  res.exit_code = 1;
  res.json = {{"ok", false}, {"error", std::string("diff failed: ") + ex.what()}, {"a", path_a}, {"b", path_b}};
  return res;
}

}  // namespace angelo::lite
