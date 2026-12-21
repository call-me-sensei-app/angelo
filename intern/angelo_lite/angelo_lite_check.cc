/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "angelo_lite_check.hh"

#include "angelo_lite_decoders.hh"
#include "angelo_lite_image.hh"

#include <algorithm>
#include <array>
#include <atomic>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>
#include <map>
#include <numeric>
#include <queue>
#include <set>
#include <thread>
#include <unordered_map>
#include <unordered_set>

namespace angelo::lite {

using namespace angelo::gltf;
namespace fs = std::filesystem;

namespace {

/* -------------------------------------------------------------------- */
/* Ultra-fast open-addressed 64-bit flat hash map & set (zero node alloc)*/

inline uint64_t splitmix64(uint64_t x)
{
  x += 0x9e3779b97f4a7c15ULL;
  x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
  x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
  return x ^ (x >> 31);
}

struct FlatMap64 {
  static constexpr uint64_t kEmpty = ~uint64_t(0);
  std::vector<uint64_t> keys;
  std::vector<uint32_t> vals;
  size_t mask = 0;
  size_t count = 0;
  bool has_empty = false;
  uint32_t empty_val = 0;

  void reserve(size_t expected)
  {
    size_t cap = 16;
    size_t need = (expected < (std::numeric_limits<size_t>::max() / 2)) ? (expected * 2) : expected;
    while (cap < need && cap < (size_t(1) << 30)) cap <<= 1;
    if (keys.empty()) {
      keys.assign(cap, kEmpty);
      vals.assign(cap, 0);
      mask = cap - 1;
      count = 0;
    }
    else if (cap > keys.size()) {
      rehash(cap);
    }
  }

  void rehash(size_t new_cap)
  {
    std::vector<uint64_t> old_k = std::move(keys);
    std::vector<uint32_t> old_v = std::move(vals);
    keys.assign(new_cap, kEmpty);
    vals.assign(new_cap, 0);
    mask = new_cap - 1;
    count = 0;
    for (size_t i = 0; i < old_k.size(); ++i) {
      if (old_k[i] != kEmpty) {
        size_t slot = size_t(splitmix64(old_k[i])) & mask;
        while (keys[slot] != kEmpty) slot = (slot + 1) & mask;
        keys[slot] = old_k[i];
        vals[slot] = old_v[i];
        count++;
      }
    }
  }

  uint32_t &get_or_insert(uint64_t key, uint32_t def_val, bool *inserted = nullptr)
  {
    if (key == kEmpty) {
      if (!has_empty) {
        has_empty = true;
        empty_val = def_val;
        if (inserted) *inserted = true;
      }
      else if (inserted) {
        *inserted = false;
      }
      return empty_val;
    }
    if ((count + 1) * 10 >= keys.size() * 7) {
      rehash(keys.empty() ? 64 : keys.size() * 2);
    }
    size_t slot = size_t(splitmix64(key)) & mask;
    while (true) {
      if (keys[slot] == kEmpty) {
        keys[slot] = key;
        vals[slot] = def_val;
        count++;
        if (inserted) *inserted = true;
        return vals[slot];
      }
      if (keys[slot] == key) {
        if (inserted) *inserted = false;
        return vals[slot];
      }
      slot = (slot + 1) & mask;
    }
  }

  uint32_t find_or(uint64_t key, uint32_t def_val) const
  {
    if (key == kEmpty) return has_empty ? empty_val : def_val;
    if (keys.empty()) return def_val;
    size_t slot = size_t(splitmix64(key)) & mask;
    while (keys[slot] != kEmpty) {
      if (keys[slot] == key) return vals[slot];
      slot = (slot + 1) & mask;
    }
    return def_val;
  }
};

/* Exact 96-bit canonical triangle set (zero vertex-ID truncation up to UINT32_MAX - 1). */
struct FlatTriSet96 {
  struct Entry {
    uint32_t a = ~uint32_t(0);
    uint32_t b = 0;
    uint32_t c = 0;
  };
  static constexpr uint32_t kEmpty = ~uint32_t(0);
  std::vector<Entry> table;
  size_t mask = 0;
  size_t count = 0;

  static inline uint64_t hash3(uint32_t a, uint32_t b, uint32_t c)
  {
    uint64_t h = splitmix64((uint64_t(a) << 32) | uint64_t(b));
    return splitmix64(h ^ (uint64_t(c) * 0x9e3779b97f4a7c15ULL));
  }

  void reserve(size_t expected)
  {
    size_t cap = 16;
    size_t need = (expected < (std::numeric_limits<size_t>::max() / 2)) ? (expected * 2) : expected;
    while (cap < need && cap < (size_t(1) << 30)) cap <<= 1;
    if (table.empty()) {
      table.assign(cap, Entry{});
      mask = cap - 1;
      count = 0;
    }
    else if (cap > table.size()) {
      rehash(cap);
    }
  }

  void rehash(size_t new_cap)
  {
    std::vector<Entry> old = std::move(table);
    table.assign(new_cap, Entry{});
    mask = new_cap - 1;
    count = 0;
    for (const auto &e : old) {
      if (e.a != kEmpty) {
        size_t slot = size_t(hash3(e.a, e.b, e.c)) & mask;
        while (table[slot].a != kEmpty) slot = (slot + 1) & mask;
        table[slot] = e;
        count++;
      }
    }
  }

  bool insert(uint32_t a, uint32_t b, uint32_t c)
  {
    if ((count + 1) * 10 >= table.size() * 7) {
      rehash(table.empty() ? 64 : table.size() * 2);
    }
    size_t slot = size_t(hash3(a, b, c)) & mask;
    while (true) {
      if (table[slot].a == kEmpty) {
        table[slot] = Entry{a, b, c};
        count++;
        return true;
      }
      if (table[slot].a == a && table[slot].b == b && table[slot].c == c) {
        return false;
      }
      slot = (slot + 1) & mask;
    }
  }
};

/* -------------------------------------------------------------------- */
/* Extracted part & scene representation for fast checks                 */

struct PrimGeom {
  std::vector<float> pos;      /* 3 * nv, world space (y-up) */
  std::vector<float> uv;       /* 2 * nv, optional */
  std::vector<uint32_t> tris;  /* 3 * nt */
  int material = -1;
  int base_img = -1;
  bool has_base_tex = false;
  bool has_uv = false;
  bool has_skin = false;
  int skin_idx = -1;
  bool mirrored = false;
  bool non_finite = false;
  uint32_t loose_verts = 0;
  std::vector<uint16_t> joints0;
  std::vector<float> weights0;
  bool has_joints1 = false;
  std::vector<uint16_t> joints1;
  std::vector<float> weights1;
  bool bad_skin_attr = false;
};

struct PartInfo {
  std::string name;
  uint64_t tris = 0;
  uint64_t textured_tris = 0;
  uint64_t with_uv_tris = 0;
  int first_base_img = -1;
  float lo[3] = {1e30f, 1e30f, 1e30f};
  float hi[3] = {-1e30f, -1e30f, -1e30f};
  std::vector<PrimGeom> prims;
};

struct ImageMeta {
  int idx = -1;
  std::string name;
  std::string mime;
  ImageHeaderInfo hdr;
  size_t raw_bytes = 0;
  bool readable = false;
  bool decoded = false;
  ImageRGBA rgba;
};

struct ExtractedModel {
  Document doc;
  std::vector<PartInfo> parts;
  std::vector<ImageMeta> images;
  float lo[3] = {1e30f, 1e30f, 1e30f};
  float hi[3] = {-1e30f, -1e30f, -1e30f};
  uint64_t total_tris = 0;
  uint64_t total_verts = 0;
  int total_materials = 0;
  int total_prims = 0;
  bool any_non_finite = false;
  bool any_quantized = false;
  std::vector<std::string> notes;
};

static inline double r3(double v)
{
  return std::round(v * 1000.0) / 1000.0;
}

static inline bool is_pow2(int v)
{
  return v > 0 && (v & (v - 1)) == 0;
}

static int mat_texture_image(const Json &doc_json, const Json &tex_info)
{
  if (!tex_info.is_object() || !tex_info.contains("index") || !tex_info["index"].is_number_integer()) {
    return -1;
  }
  int ti = json_int(tex_info, "index", -1);
  if (!doc_json.contains("textures") || !doc_json["textures"].is_array() ||
      ti < 0 || size_t(ti) >= doc_json["textures"].size())
  {
    return -1;
  }
  const Json &jt = doc_json["textures"][size_t(ti)];
  if (!jt.is_object()) return -1;
  int img_idx = -1;
  if (jt.contains("extensions") && jt["extensions"].is_object()) {
    const auto &exts = jt["extensions"];
    if (exts.contains("EXT_texture_webp") && exts["EXT_texture_webp"].is_object() &&
        exts["EXT_texture_webp"].contains("source"))
    {
      img_idx = json_int(exts["EXT_texture_webp"], "source", -1);
    }
    else if (exts.contains("KHR_texture_basisu") && exts["KHR_texture_basisu"].is_object() &&
             exts["KHR_texture_basisu"].contains("source"))
    {
      img_idx = json_int(exts["KHR_texture_basisu"], "source", -1);
    }
  }
  if (img_idx < 0) {
    img_idx = json_int(jt, "source", -1);
  }
  if (!doc_json.contains("images") || !doc_json["images"].is_array() ||
      img_idx < 0 || size_t(img_idx) >= doc_json["images"].size())
  {
    return -1;
  }
  return img_idx;
}

static int resolve_tex_coord_index(const Json &tex_info)
{
  if (!tex_info.is_object()) return 0;
  if (tex_info.contains("extensions") && tex_info["extensions"].is_object()) {
    const auto &exts = tex_info["extensions"];
    if (exts.contains("KHR_texture_transform") && exts["KHR_texture_transform"].is_object()) {
      const auto &tt = exts["KHR_texture_transform"];
      if (tt.contains("texCoord") && tt["texCoord"].is_number_integer()) {
        int tc = json_int(tt, "texCoord", 0);
        if (tc >= 0) return tc;
      }
    }
  }
  int tc = json_int(tex_info, "texCoord", 0);
  return tc >= 0 ? tc : 0;
}

static void apply_texture_transform(const Json &tex_info, std::vector<float> &uv)
{
  if (!tex_info.is_object() || !tex_info.contains("extensions") || !tex_info["extensions"].is_object()) return;
  const auto &exts = tex_info["extensions"];
  if (!exts.contains("KHR_texture_transform") || !exts["KHR_texture_transform"].is_object()) return;
  const auto &tt = exts["KHR_texture_transform"];
  float ox = 0.0f, oy = 0.0f, sx = 1.0f, sy = 1.0f, rot = 0.0f;
  if (tt.contains("offset") && tt["offset"].is_array() && tt["offset"].size() == 2) {
    if (tt["offset"][0].is_number()) ox = float(tt["offset"][0].get<double>());
    if (tt["offset"][1].is_number()) oy = float(tt["offset"][1].get<double>());
  }
  if (tt.contains("scale") && tt["scale"].is_array() && tt["scale"].size() == 2) {
    if (tt["scale"][0].is_number()) sx = float(tt["scale"][0].get<double>());
    if (tt["scale"][1].is_number()) sy = float(tt["scale"][1].get<double>());
  }
  rot = json_f32(tt, "rotation", 0.0f);
  float c = std::cos(rot), s = std::sin(rot);
  for (size_t i = 0; i + 1 < uv.size(); i += 2) {
    float u = uv[i] * sx;
    float v = uv[i + 1] * sy;
    uv[i] = c * u + s * v + ox;
    uv[i + 1] = -s * u + c * v + oy;
  }
}

/* Normalize Draco integer attributes if the glTF accessor declares normalized:true
 * and the Draco bitstream did not already mark the attribute normalized. */
static void maybe_normalize_draco_attr(const Json &doc_json,
                                       const Json &attrs,
                                       const std::string &attr_name,
                                       uint32_t draco_norm_mask,
                                       uint32_t bit,
                                       std::vector<float> &vals)
{
  if (vals.empty() || (draco_norm_mask & bit) != 0) return;
  if (!attrs.contains(attr_name) || !attrs[attr_name].is_number_integer()) return;
  int acc_idx = json_int(attrs, attr_name, -1);
  if (!doc_json.contains("accessors") || !doc_json["accessors"].is_array() ||
      acc_idx < 0 || size_t(acc_idx) >= doc_json["accessors"].size())
  {
    return;
  }
  const Json &acc = doc_json["accessors"][size_t(acc_idx)];
  if (!acc.is_object() || !json_bool(acc, "normalized", false)) return;
  int comp = json_int(acc, "componentType", 0);
  float scale = 1.0f;
  bool signed_clamp = false;
  switch (comp) {
    case COMP_UBYTE: scale = 1.0f / 255.0f; break;
    case COMP_BYTE: scale = 1.0f / 127.0f; signed_clamp = true; break;
    case COMP_USHORT: scale = 1.0f / 65535.0f; break;
    case COMP_SHORT: scale = 1.0f / 32767.0f; signed_clamp = true; break;
    default: return;
  }
  for (float &v : vals) {
    v *= scale;
    if (signed_clamp && v < -1.0f) v = -1.0f;
  }
}

static bool extract_model(const std::string &path,
                          ExtractedModel &out,
                          bool need_geometry,
                          bool need_skin_weights,
                          std::string &err)
{
  const DecoderHooks &hooks = native_decoder_hooks();
  if (!out.doc.load(path, &hooks)) {
    err = out.doc.error;
    return false;
  }
  out.notes = out.doc.notes;
  const Json &j = out.doc.json;

  if (j.contains("extensionsUsed") && j["extensionsUsed"].is_array()) {
    for (const auto &e : j["extensionsUsed"]) {
      if (e.is_string() && e.get<std::string>() == "KHR_mesh_quantization") {
        out.any_quantized = true;
      }
    }
  }

  /* Gather image headers (zero full decode!). */
  if (j.contains("images") && j["images"].is_array()) {
    const auto &jimgs = j["images"];
    out.images.resize(jimgs.size());
    for (size_t i = 0; i < jimgs.size(); ++i) {
      ImageMeta &im = out.images[i];
      im.idx = int(i);
      ByteSpan span{};
      std::vector<uint8_t> scratch;
      if (out.doc.get_image_bytes(int(i), span, scratch, im.mime, im.name)) {
        im.readable = true;
        im.raw_bytes = span.size;
        im.hdr = inspect_image_header(span.data, span.size);
        if (im.hdr.is_cmyk) {
          out.notes.push_back("image " + std::to_string(i) + ": CMYK JPEG not supported by most WebGL/glTF viewers");
        }
        if (im.hdr.format == "ktx2") {
          out.notes.push_back("image " + std::to_string(i) + ": KTX2/BasisU texture (" +
                              std::to_string(im.hdr.width) + "x" + std::to_string(im.hdr.height) + ", " +
                              std::to_string(im.hdr.mip_levels) + " mips)");
        }
      }
    }
  }

  out.total_materials = (j.contains("materials") && j["materials"].is_array()) ? int(j["materials"].size()) : 0;

  if (!need_geometry) return true;

  /* Traverse scene graph. */
  const size_t n_nodes = (j.contains("nodes") && j["nodes"].is_array()) ? j["nodes"].size() : 0;
  const size_t n_meshes = (j.contains("meshes") && j["meshes"].is_array()) ? j["meshes"].size() : 0;
  std::vector<int> roots;
  if (j.contains("scenes") && j["scenes"].is_array() && !j["scenes"].empty()) {
    int si = json_int(j, "scene", 0);
    if (si < 0 || size_t(si) >= j["scenes"].size()) si = 0;
    const auto &sc = j["scenes"][size_t(si)];
    if (sc.is_object() && sc.contains("nodes") && sc["nodes"].is_array()) {
      for (const auto &ni : sc["nodes"]) {
        if (ni.is_number_integer()) {
          if (ni.is_number_unsigned()) {
            uint64_t u = ni.get<uint64_t>();
            if (u < n_nodes) roots.push_back(int(u));
          }
          else {
            int64_t v = ni.get<int64_t>();
            if (v >= 0 && uint64_t(v) < n_nodes) roots.push_back(int(v));
          }
        }
      }
    }
  }
  if (roots.empty() && n_nodes > 0) {
    /* Fallback: unparented nodes. */
    std::vector<uint8_t> has_parent(n_nodes, 0);
    for (size_t i = 0; i < n_nodes; ++i) {
      const auto &jn = j["nodes"][i];
      if (jn.is_object() && jn.contains("children") && jn["children"].is_array()) {
        for (const auto &c : jn["children"]) {
          if (c.is_number_integer()) {
            int64_t ci = c.get<int64_t>();
            if (ci >= 0 && uint64_t(ci) < n_nodes) {
              has_parent[size_t(ci)] = 1;
            }
          }
        }
      }
    }
    for (size_t i = 0; i < n_nodes; ++i) {
      if (!has_parent[i]) roots.push_back(int(i));
    }
  }

  std::vector<uint8_t> visited(n_nodes, 0);
  std::unordered_map<std::string, size_t> part_by_name;

  auto extract_mesh_instance = [&](int mesh_idx, int skin_idx, const Mat4 &world, const std::string &eff_name) -> bool {
    if (mesh_idx < 0 || size_t(mesh_idx) >= n_meshes) return true;
    const Json &jm = j["meshes"][size_t(mesh_idx)];
    if (!jm.is_object() || !jm.contains("primitives") || !jm["primitives"].is_array()) return true;

    std::string pname = eff_name;
    if (pname.empty()) pname = json_str(jm, "name");
    if (pname.empty()) pname = "mesh_" + std::to_string(mesh_idx);

    const bool mirrored = (world.det3() < 0.0f);
    const bool is_id = world.is_identity();
    const bool has_mats_arr = j.contains("materials") && j["materials"].is_array();

    for (const auto &jp : jm["primitives"]) {
      if (!jp.is_object() || !jp.contains("attributes") || !jp["attributes"].is_object()) continue;
      const auto &attrs = jp["attributes"];
      if (!attrs.contains("POSITION") || !attrs["POSITION"].is_number_integer()) continue;
      int mode = json_int(jp, "mode", 4);
      if (mode != 4 && mode != 5 && mode != 6) continue;
      out.total_prims++;

      size_t pidx = 0;
      auto pit = part_by_name.find(pname);
      if (pit == part_by_name.end()) {
        pidx = out.parts.size();
        part_by_name[pname] = pidx;
        out.parts.push_back(PartInfo{});
        out.parts.back().name = pname;
      }
      else {
        pidx = pit->second;
      }
      PartInfo &part = out.parts[pidx];

      PrimGeom pg{};
      pg.mirrored = mirrored;
      pg.skin_idx = skin_idx;
      pg.has_skin = (skin_idx >= 0);
      pg.material = json_int(jp, "material", -1);

      const Json *base_tex_info = nullptr;
      if (pg.material >= 0 && has_mats_arr && size_t(pg.material) < j["materials"].size()) {
        const Json &jmat = j["materials"][size_t(pg.material)];
        if (jmat.is_object() && jmat.contains("pbrMetallicRoughness") && jmat["pbrMetallicRoughness"].is_object()) {
          const Json &pbr = jmat["pbrMetallicRoughness"];
          if (pbr.contains("baseColorTexture") && pbr["baseColorTexture"].is_object()) {
            base_tex_info = &pbr["baseColorTexture"];
            pg.has_base_tex = true;
            pg.base_img = mat_texture_image(j, *base_tex_info);
            if (part.first_base_img < 0 && pg.base_img >= 0) {
              part.first_base_img = pg.base_img;
            }
          }
        }
      }

      /* Decode Draco or regular accessors. */
      DecodedDracoPrimitive draco_data;
      bool is_draco = false;
      std::unordered_map<std::string, int> draco_attr_ids;
      if (jp.contains("extensions") && jp["extensions"].is_object() &&
          jp["extensions"].contains("KHR_draco_mesh_compression") &&
          jp["extensions"]["KHR_draco_mesh_compression"].is_object())
      {
        is_draco = true;
        const auto &dext = jp["extensions"]["KHR_draco_mesh_compression"];
        int dvi = json_int(dext, "bufferView", -1);
        ByteSpan dbv{};
        int dstride = 0;
        bool dexp = false;
        if (!out.doc.get_buffer_view(dvi, dbv, dstride, dexp, err)) return false;
        if (dext.contains("attributes") && dext["attributes"].is_object()) {
          for (auto it = dext["attributes"].begin(); it != dext["attributes"].end(); ++it) {
            if (it.value().is_number_integer()) {
              int64_t aid = it.value().get<int64_t>();
              if (aid >= 0 && aid <= std::numeric_limits<int>::max()) {
                draco_attr_ids[it.key()] = int(aid);
              }
            }
          }
        }
        if (!hooks.draco_decode(dbv.data, dbv.size, draco_attr_ids, draco_data)) {
          err = "Draco decode failed: " + draco_data.error;
          return false;
        }
      }

      const float *src_pos = nullptr;
      uint32_t nv = 0;
      std::vector<float> tmp_pos;
      std::vector<uint32_t> raw_idx;

      if (is_draco) {
        nv = draco_data.vertex_count;
        if (draco_data.positions.size() != size_t(nv) * 3) {
          err = "Draco decoded positions count mismatch";
          return false;
        }
        maybe_normalize_draco_attr(j, attrs, "POSITION", draco_data.draco_normalized_mask,
                                   DecodedDracoPrimitive::NORM_POSITION, draco_data.positions);
        src_pos = draco_data.positions.data();
        raw_idx = std::move(draco_data.indices);
      }
      else {
        int pos_acc = json_int(attrs, "POSITION", -1);
        src_pos = out.doc.try_view_f32_tight(pos_acc, 3, nv);
        if (!src_pos) {
          int w = 0;
          if (!out.doc.read_accessor_f32(pos_acc, tmp_pos, w, nv, err) || w != 3) return false;
          src_pos = tmp_pos.data();
        }
        if (jp.contains("indices") && jp["indices"].is_number_integer()) {
          if (!out.doc.read_accessor_u32(json_int(jp, "indices", -1), raw_idx, err)) return false;
        }
        else {
          raw_idx.resize(nv);
          std::iota(raw_idx.begin(), raw_idx.end(), 0U);
        }
      }

      /* Draco always outputs triangle-list faces; never re-expand as strip/fan. */
      expand_primitive_triangles(is_draco ? 4 : mode, raw_idx, pg.tris);
      /* Validate index range and flip triangle winding on mirrored nodes. */
      std::vector<uint8_t> v_used(nv, 0);
      uint32_t used_cnt = 0;
      for (size_t i = 0; i + 2 < pg.tris.size(); i += 3) {
        uint32_t a = pg.tris[i], b = pg.tris[i + 1], c = pg.tris[i + 2];
        if (a >= nv || b >= nv || c >= nv) {
          err = "triangle index out of range";
          return false;
        }
        if (mirrored) std::swap(pg.tris[i + 1], pg.tris[i + 2]);
        if (!v_used[a]) { v_used[a] = 1; used_cnt++; }
        if (!v_used[b]) { v_used[b] = 1; used_cnt++; }
        if (!v_used[c]) { v_used[c] = 1; used_cnt++; }
      }
      pg.loose_verts = (nv > used_cnt) ? (nv - used_cnt) : 0;

      /* Transform positions into world space & accumulate bounds. */
      pg.pos.resize(size_t(nv) * 3);
      float plo[3] = {1e30f, 1e30f, 1e30f};
      float phi[3] = {-1e30f, -1e30f, -1e30f};
      if (is_id) {
        if (nv > 0) {
          std::memcpy(pg.pos.data(), src_pos, size_t(nv) * 3 * sizeof(float));
        }
        for (uint32_t i = 0; i < nv; ++i) {
          if (!v_used[i]) continue;
          float x = pg.pos[size_t(i) * 3 + 0];
          float y = pg.pos[size_t(i) * 3 + 1];
          float z = pg.pos[size_t(i) * 3 + 2];
          if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) {
            pg.non_finite = true;
            out.any_non_finite = true;
            continue;
          }
          if (x < plo[0]) plo[0] = x; if (x > phi[0]) phi[0] = x;
          if (y < plo[1]) plo[1] = y; if (y > phi[1]) phi[1] = y;
          if (z < plo[2]) plo[2] = z; if (z > phi[2]) phi[2] = z;
        }
      }
      else {
        for (uint32_t i = 0; i < nv; ++i) {
          float ox, oy, oz;
          world.transform_point(src_pos[size_t(i) * 3 + 0],
                                src_pos[size_t(i) * 3 + 1],
                                src_pos[size_t(i) * 3 + 2],
                                ox, oy, oz);
          pg.pos[size_t(i) * 3 + 0] = ox;
          pg.pos[size_t(i) * 3 + 1] = oy;
          pg.pos[size_t(i) * 3 + 2] = oz;
          if (!v_used[i]) continue;
          if (!std::isfinite(ox) || !std::isfinite(oy) || !std::isfinite(oz)) {
            pg.non_finite = true;
            out.any_non_finite = true;
            continue;
          }
          if (ox < plo[0]) plo[0] = ox; if (ox > phi[0]) phi[0] = ox;
          if (oy < plo[1]) plo[1] = oy; if (oy > phi[1]) phi[1] = oy;
          if (oz < plo[2]) plo[2] = oz; if (oz > phi[2]) phi[2] = oz;
        }
      }

      /* UVs (TEXCOORD_n honoring KHR_texture_transform.texCoord override, default 0). */
      int tc_idx = base_tex_info ? resolve_tex_coord_index(*base_tex_info) : 0;
      std::string tc_key = "TEXCOORD_" + std::to_string(tc_idx);
      if (is_draco && tc_idx == 0 && draco_data.texcoord0.size() == size_t(nv) * 2) {
        maybe_normalize_draco_attr(j, attrs, tc_key, draco_data.draco_normalized_mask,
                                   DecodedDracoPrimitive::NORM_TEXCOORD0, draco_data.texcoord0);
        pg.uv = std::move(draco_data.texcoord0);
        pg.has_uv = true;
      }
      else if (is_draco && tc_idx == 1 && draco_data.texcoord1.size() == size_t(nv) * 2) {
        maybe_normalize_draco_attr(j, attrs, tc_key, draco_data.draco_normalized_mask,
                                   DecodedDracoPrimitive::NORM_TEXCOORD1, draco_data.texcoord1);
        pg.uv = std::move(draco_data.texcoord1);
        pg.has_uv = true;
      }
      else if (attrs.contains(tc_key) && attrs[tc_key].is_number_integer()) {
        int w = 0;
        uint32_t ucnt = 0;
        std::string uerr;
        if (out.doc.read_accessor_f32(json_int(attrs, tc_key, -1), pg.uv, w, ucnt, uerr) &&
            w == 2 && ucnt >= nv)
        {
          pg.has_uv = true;
        }
        else {
          pg.uv.clear();
        }
      }
      if (pg.has_uv && base_tex_info) {
        apply_texture_transform(*base_tex_info, pg.uv);
      }

      /* Skinning attributes if requested (with strict size/width checks). */
      if (need_skin_weights && (pg.has_skin || attrs.contains("JOINTS_0") || attrs.contains("WEIGHTS_0"))) {
        if (is_draco && draco_data.joints0.size() == size_t(nv) * 4) {
          pg.joints0 = std::move(draco_data.joints0);
        }
        else if (attrs.contains("JOINTS_0") && attrs["JOINTS_0"].is_number_integer()) {
          uint32_t jcnt = 0;
          std::string jerr;
          if (!out.doc.read_accessor_u16x4(json_int(attrs, "JOINTS_0", -1), pg.joints0, jcnt, jerr) || jcnt < nv) {
            pg.joints0.clear();
            pg.bad_skin_attr = true;
          }
        }
        if (is_draco && draco_data.weights0.size() == size_t(nv) * 4) {
          maybe_normalize_draco_attr(j, attrs, "WEIGHTS_0", draco_data.draco_normalized_mask,
                                     DecodedDracoPrimitive::NORM_WEIGHTS0, draco_data.weights0);
          pg.weights0 = std::move(draco_data.weights0);
        }
        else if (attrs.contains("WEIGHTS_0") && attrs["WEIGHTS_0"].is_number_integer()) {
          int w = 0;
          uint32_t wcnt = 0;
          std::string werr;
          if (!out.doc.read_accessor_f32(json_int(attrs, "WEIGHTS_0", -1), pg.weights0, w, wcnt, werr) ||
              w != 4 || wcnt < nv)
          {
            pg.weights0.clear();
            pg.bad_skin_attr = true;
          }
        }
        if (is_draco && draco_data.joints1.size() == size_t(nv) * 4 &&
            draco_data.weights1.size() == size_t(nv) * 4)
        {
          maybe_normalize_draco_attr(j, attrs, "WEIGHTS_1", draco_data.draco_normalized_mask,
                                     DecodedDracoPrimitive::NORM_WEIGHTS1, draco_data.weights1);
          pg.joints1 = std::move(draco_data.joints1);
          pg.weights1 = std::move(draco_data.weights1);
          pg.has_joints1 = true;
        }
        else if (attrs.contains("JOINTS_1") && attrs["JOINTS_1"].is_number_integer() &&
                 attrs.contains("WEIGHTS_1") && attrs["WEIGHTS_1"].is_number_integer())
        {
          uint32_t j1cnt = 0;
          int w = 0;
          uint32_t wcnt = 0;
          std::string j1err, werr;
          bool j1ok = out.doc.read_accessor_u16x4(json_int(attrs, "JOINTS_1", -1), pg.joints1, j1cnt, j1err) &&
                      j1cnt >= nv;
          bool w1ok = out.doc.read_accessor_f32(json_int(attrs, "WEIGHTS_1", -1), pg.weights1, w, wcnt, werr) &&
                      w == 4 && wcnt >= nv;
          if (j1ok && w1ok) {
            pg.has_joints1 = true;
          }
          else {
            pg.joints1.clear();
            pg.weights1.clear();
            pg.bad_skin_attr = true;
          }
        }
      }

      uint64_t ntris = pg.tris.size() / 3;
      part.tris += ntris;
      out.total_tris += ntris;
      out.total_verts += nv;
      if (pg.has_base_tex) {
        part.textured_tris += ntris;
        if (pg.has_uv) part.with_uv_tris += ntris;
      }
      if (ntris > 0 && plo[0] <= phi[0]) {
        for (int a = 0; a < 3; ++a) {
          part.lo[a] = std::min(part.lo[a], plo[a]);
          part.hi[a] = std::max(part.hi[a], phi[a]);
          out.lo[a] = std::min(out.lo[a], plo[a]);
          out.hi[a] = std::max(out.hi[a], phi[a]);
        }
      }
      part.prims.push_back(std::move(pg));
    }
    return true;
  };

  std::function<bool(int, const Mat4 &, const std::string &)> walk =
      [&](int node_idx, const Mat4 &parent_m, const std::string &anc_name) -> bool {
    if (node_idx < 0 || size_t(node_idx) >= n_nodes || visited[size_t(node_idx)]) return true;
    visited[size_t(node_idx)] = 1;
    const Json &jn = j["nodes"][size_t(node_idx)];
    if (!jn.is_object()) return true;

    Mat4 world = Mat4::mul(parent_m, Document::node_local_matrix(jn));
    std::string my_name = json_str(jn, "name");
    std::string eff_name = !my_name.empty() ? my_name : anc_name;

    int mesh_idx = (jn.contains("mesh") && jn["mesh"].is_number_integer()) ? json_int(jn, "mesh", -1) : -1;
    int skin_idx = (jn.contains("skin") && jn["skin"].is_number_integer()) ? json_int(jn, "skin", -1) : -1;

    if (mesh_idx >= 0 && !extract_mesh_instance(mesh_idx, skin_idx, world, eff_name)) {
      return false;
    }

    if (jn.contains("children") && jn["children"].is_array()) {
      for (const auto &ch : jn["children"]) {
        if (ch.is_number_integer()) {
          int64_t ci = ch.get<int64_t>();
          if (ci >= 0 && uint64_t(ci) < n_nodes) {
            if (!walk(int(ci), world, eff_name)) return false;
          }
        }
      }
    }
    return true;
  };

  if (n_nodes > 0) {
    for (int r : roots) {
      if (!walk(r, Mat4::identity(), "")) return false;
    }
  }
  else if (n_meshes > 0) {
    /* Node-less glTF fallback: inspect all meshes at identity transform. */
    for (size_t mi = 0; mi < n_meshes; ++mi) {
      if (!extract_mesh_instance(int(mi), -1, Mat4::identity(), "")) return false;
    }
  }

  /* Drop zero-triangle parts (e.g. POINTS/LINES-only meshes) so 1e30 sentinel bounds never leak. */
  out.parts.erase(
      std::remove_if(out.parts.begin(), out.parts.end(), [](const PartInfo &p) { return p.tris == 0; }),
      out.parts.end());

  /* Fix empty bounds cleanly. */
  if (out.lo[0] > out.hi[0]) {
    for (int a = 0; a < 3; ++a) { out.lo[a] = 0.0f; out.hi[a] = 0.0f; }
  }
  return true;
}

static void add_issue(Json &issues, const std::string &code, const std::string &detail)
{
  issues.push_back(Json{{"code", code}, {"detail", detail}});
}

static bool boxes_touch(const float a_lo[3], const float a_hi[3], const float b_lo[3], const float b_hi[3], float gap)
{
  for (int i = 0; i < 3; ++i) {
    if (a_lo[i] > b_hi[i] + gap || b_lo[i] > a_hi[i] + gap) return false;
  }
  return true;
}

/* -------------------------------------------------------------------- */
/* Mesh health check (NO 400k triangle cap! Ultra-fast FlatMap64)        */

static void check_part_mesh_health(const PartInfo &part,
                                   bool want_closed,
                                   Json &issues,
                                   std::vector<std::string> &notes)
{
  if (part.tris == 0) return;
  double dx = double(part.hi[0]) - double(part.lo[0]);
  double dy = double(part.hi[1]) - double(part.lo[1]);
  double dz = double(part.hi[2]) - double(part.lo[2]);
  double diag = std::sqrt(dx * dx + dy * dy + dz * dz);
  if (diag < 1e-9) diag = 1e-9;
  const double inv_grid = 1000000.0 / diag;
  const double area_eps = diag * diag * 1e-13;
  const double area2_eps_sq = (2.0 * area_eps) * (2.0 * area_eps);

  size_t part_verts = 0;
  for (const PrimGeom &pg : part.prims) part_verts += pg.pos.size() / 3;

  FlatMap64 pos_to_id;
  pos_to_id.reserve(size_t(std::min<uint64_t>(std::max<size_t>(part_verts, 16), 4'000'000ULL)));
  FlatMap64 dir_edges;
  dir_edges.reserve(size_t(std::min<uint64_t>(part.tris * 3, 6'000'000ULL)));
  FlatTriSet96 seen_tris;
  seen_tris.reserve(size_t(std::min<uint64_t>(part.tris, 4'000'000ULL)));

  uint32_t next_vid = 0;
  uint64_t flat_tris = 0;
  uint64_t repeated_tris = 0;
  uint64_t loose_verts = 0;
  double signed_vol = 0.0;
  const double lo0 = double(part.lo[0]), lo1 = double(part.lo[1]), lo2 = double(part.lo[2]);
  constexpr uint32_t kBadVert = ~uint32_t(0);

  auto quantize_axis = [&](double v, double lo) -> uint64_t {
    double q = (v - lo) * inv_grid;
    if (!std::isfinite(q)) return 0ULL;
    q = std::clamp(q, 0.0, 2097151.0);
    return static_cast<uint64_t>(std::llround(q)) & 0x1FFFFFULL;
  };

  for (const PrimGeom &pg : part.prims) {
    loose_verts += pg.loose_verts;
    const float *p = pg.pos.data();
    const size_t nv = pg.pos.size() / 3;

    /* Pre-map each unique vertex index ONCE into quantized welded vertex IDs (~6x fewer hash lookups). */
    std::vector<uint32_t> vmap(nv, kBadVert);
    for (size_t vi = 0; vi < nv; ++vi) {
      double vx = double(p[vi * 3 + 0]);
      double vy = double(p[vi * 3 + 1]);
      double vz = double(p[vi * 3 + 2]);
      if (!std::isfinite(vx) || !std::isfinite(vy) || !std::isfinite(vz)) {
        vmap[vi] = kBadVert;
        continue;
      }
      uint64_t ix = quantize_axis(vx, lo0);
      uint64_t iy = quantize_axis(vy, lo1);
      uint64_t iz = quantize_axis(vz, lo2);
      uint64_t key = (ix << 42) | (iy << 21) | iz;
      bool ins = false;
      uint32_t &id = pos_to_id.get_or_insert(key, next_vid, &ins);
      if (ins && next_vid < kBadVert - 1) next_vid++;
      vmap[vi] = id;
    }

    const size_t nidx = pg.tris.size();
    const uint32_t *tidx = pg.tris.data();
    for (size_t i = 0; i + 2 < nidx; i += 3) {
      uint32_t i0 = tidx[i + 0];
      uint32_t i1 = tidx[i + 1];
      uint32_t i2 = tidx[i + 2];
      uint32_t va = vmap[i0];
      uint32_t vb = vmap[i1];
      uint32_t vc = vmap[i2];
      if (va == kBadVert || vb == kBadVert || vc == kBadVert || va == vb || vb == vc || va == vc) {
        flat_tris++;
        continue;
      }

      double ax = double(p[size_t(i0) * 3 + 0]), ay = double(p[size_t(i0) * 3 + 1]), az = double(p[size_t(i0) * 3 + 2]);
      double bx = double(p[size_t(i1) * 3 + 0]), by = double(p[size_t(i1) * 3 + 1]), bz = double(p[size_t(i1) * 3 + 2]);
      double cx = double(p[size_t(i2) * 3 + 0]), cy = double(p[size_t(i2) * 3 + 1]), cz = double(p[size_t(i2) * 3 + 2]);

      double e1x = bx - ax, e1y = by - ay, e1z = bz - az;
      double e2x = cx - ax, e2y = cy - ay, e2z = cz - az;
      double nx = e1y * e2z - e1z * e2y;
      double ny = e1z * e2x - e1x * e2z;
      double nz = e1x * e2y - e1y * e2x;
      double n2 = nx * nx + ny * ny + nz * nz;
      if (!std::isfinite(n2) || n2 < area2_eps_sq) {
        flat_tris++;
        continue;
      }

      /* Canonical cyclic winding order for repeated-tri detection (keeps double-sided cards distinct). */
      uint32_t fa = va, fb = vb, fc = vc;
      if (vb < fa && vb <= vc) { fa = vb; fb = vc; fc = va; }
      else if (vc < fa && vc < vb) { fa = vc; fb = va; fc = vb; }
      if (!seen_tris.insert(fa, fb, fc)) repeated_tris++;

      dir_edges.get_or_insert((uint64_t(va) << 32) | uint64_t(vb), 0)++;
      dir_edges.get_or_insert((uint64_t(vb) << 32) | uint64_t(vc), 0)++;
      dir_edges.get_or_insert((uint64_t(vc) << 32) | uint64_t(va), 0)++;

      double rax = ax - lo0, ray = ay - lo1, raz = az - lo2;
      double rbx = bx - lo0, rby = by - lo1, rbz = bz - lo2;
      double rcx = cx - lo0, rcy = cy - lo1, rcz = cz - lo2;
      double dv = (rax * (rby * rcz - rbz * rcy) -
                   ray * (rbx * rcz - rbz * rcx) +
                   raz * (rbx * rcy - rby * rcx)) / 6.0;
      if (std::isfinite(dv)) signed_vol += dv;
    }
  }

  uint64_t open_edges = 0;
  uint64_t nonmanifold_edges = 0;
  uint64_t twisted_edges = 0;
  for (size_t i = 0; i < dir_edges.keys.size(); ++i) {
    uint64_t k = dir_edges.keys[i];
    if (k == FlatMap64::kEmpty) continue;
    uint32_t u = uint32_t(k >> 32);
    uint32_t v = uint32_t(k & 0xFFFFFFFFU);
    uint32_t c = dir_edges.vals[i];
    uint32_t r = dir_edges.find_or((uint64_t(v) << 32) | uint64_t(u), 0);
    if (c >= 2) twisted_edges++;
    if (u < v || r == 0) {
      uint32_t tot = c + r;
      if (tot == 1) open_edges++;
      else if (tot > 2) nonmanifold_edges++;
    }
  }

  bool solid = (open_edges == 0 && nonmanifold_edges == 0 && twisted_edges == 0);
  std::vector<std::string> what;
  if (open_edges > 0) what.push_back(std::to_string(open_edges) + " open edges");
  if (nonmanifold_edges > 0) what.push_back(std::to_string(nonmanifold_edges) + " edges shared by more than 2 triangles");
  if (twisted_edges > 0) what.push_back(std::to_string(twisted_edges) + " edges with inconsistent winding");
  if (flat_tris > 0) what.push_back(std::to_string(flat_tris) + " collapsed triangles");
  if (repeated_tris > 0) what.push_back(std::to_string(repeated_tris) + " repeated triangles");
  if (loose_verts > 0) what.push_back(std::to_string(loose_verts) + " loose vertices");
  if (!what.empty()) {
    std::string msg = part.name + ": ";
    for (size_t k = 0; k < what.size(); ++k) {
      if (k) msg += ", ";
      msg += what[k];
    }
    notes.push_back(msg);
  }
  if (want_closed && open_edges > 0) {
    add_issue(issues, "not_watertight", part.name + ": " + std::to_string(open_edges) + " open edges");
  }
  if (solid && signed_vol < -(diag * diag * diag * 1e-9)) {
    add_issue(issues, "inside_out", part.name + ": closed, and its triangles face inward");
  }
  if (flat_tris * 2 > part.tris) {
    add_issue(issues, "degenerate_tris", part.name + ": " + std::to_string(flat_tris) + " of " + std::to_string(part.tris) + " triangles have no area");
  }
  if (repeated_tris * 20 > part.tris) {
    add_issue(issues, "repeated_tris", part.name + ": " + std::to_string(repeated_tris) + " of " + std::to_string(part.tris) + " triangles are drawn twice");
  }
}

static void check_mesh_health(const ExtractedModel &m,
                              bool want_closed,
                              bool allow_parallel,
                              Json &issues,
                              std::vector<std::string> &notes)
{
  const size_t np = m.parts.size();
  if (allow_parallel && np > 1 && m.total_tris >= 16384) {
    unsigned hw = std::thread::hardware_concurrency();
    size_t nthreads = std::min<size_t>(np, std::clamp<size_t>(hw > 0 ? hw : 4, 1, 16));
    if (nthreads > 1) {
      std::vector<Json> p_issues(np, Json::array());
      std::vector<std::vector<std::string>> p_notes(np);
      std::atomic<size_t> next_p{0};
      std::vector<std::thread> pool;
      pool.reserve(nthreads);
      try {
        for (size_t t = 0; t < nthreads; ++t) {
          pool.emplace_back([&]() {
            while (true) {
              size_t idx = next_p.fetch_add(1);
              if (idx >= np) break;
              check_part_mesh_health(m.parts[idx], want_closed, p_issues[idx], p_notes[idx]);
            }
          });
        }
      }
      catch (...) {
        for (auto &th : pool) {
          if (th.joinable()) th.join();
        }
        throw;
      }
      for (auto &th : pool) th.join();
      for (size_t i = 0; i < np; ++i) {
        for (auto &iss : p_issues[i]) issues.push_back(std::move(iss));
        for (auto &n : p_notes[i]) notes.push_back(std::move(n));
      }
      return;
    }
  }
  for (const PartInfo &part : m.parts) {
    check_part_mesh_health(part, want_closed, issues, notes);
  }
}

/* -------------------------------------------------------------------- */
/* UV inspection & texel density                                         */

static void check_uvs(const ExtractedModel &m, Json &issues, std::vector<std::string> &notes)
{
  for (const PartInfo &part : m.parts) {
    if (part.textured_tris == 0) continue;
    if (part.with_uv_tris == 0) {
      add_issue(issues, "uv_missing", part.name + ": has a base colour texture but no texture coordinates");
      continue;
    }

    uint64_t collapsed = 0;
    uint64_t pos_wind = 0, neg_wind = 0;
    bool outside_tile = false;
    std::vector<std::pair<double, double>> ratios; /* (uv_area / world_area, world_area) */
    double total_world_area = 0.0;

    /* 64x64 fast UV overlap & island proximity grid (16x faster than 256x256, ~1.5% resolution). */
    static constexpr int kGrid = 64;
    uint8_t cover[kGrid * kGrid];
    std::memset(cover, 0, sizeof(cover));
    uint64_t uv_tris = 0;

    for (const PrimGeom &pg : part.prims) {
      if (!pg.has_base_tex || !pg.has_uv) continue;
      const float *p = pg.pos.data();
      const float *uv = pg.uv.data();
      for (size_t i = 0; i + 2 < pg.tris.size(); i += 3) {
        uv_tris++;
        uint32_t i0 = pg.tris[i], i1 = pg.tris[i + 1], i2 = pg.tris[i + 2];
        double u0 = uv[size_t(i0) * 2], v0 = uv[size_t(i0) * 2 + 1];
        double u1 = uv[size_t(i1) * 2], v1 = uv[size_t(i1) * 2 + 1];
        double u2 = uv[size_t(i2) * 2], v2 = uv[size_t(i2) * 2 + 1];
        if (!std::isfinite(u0) || !std::isfinite(v0) ||
            !std::isfinite(u1) || !std::isfinite(v1) ||
            !std::isfinite(u2) || !std::isfinite(v2))
        {
          outside_tile = true;
          collapsed++;
          continue;
        }
        if (u0 < -0.001 || u0 > 1.001 || v0 < -0.001 || v0 > 1.001 ||
            u1 < -0.001 || u1 > 1.001 || v1 < -0.001 || v1 > 1.001 ||
            u2 < -0.001 || u2 > 1.001 || v2 < -0.001 || v2 > 1.001)
        {
          outside_tile = true;
        }
        double cross_uv = (u1 - u0) * (v2 - v0) - (v1 - v0) * (u2 - u0);
        double uv_area = 0.5 * std::abs(cross_uv);
        if (!std::isfinite(uv_area) || uv_area < 1e-10) {
          collapsed++;
          continue;
        }
        if (cross_uv > 0.0) pos_wind++; else neg_wind++;

        double e1x = double(p[size_t(i1) * 3 + 0]) - double(p[size_t(i0) * 3 + 0]);
        double e1y = double(p[size_t(i1) * 3 + 1]) - double(p[size_t(i0) * 3 + 1]);
        double e1z = double(p[size_t(i1) * 3 + 2]) - double(p[size_t(i0) * 3 + 2]);
        double e2x = double(p[size_t(i2) * 3 + 0]) - double(p[size_t(i0) * 3 + 0]);
        double e2y = double(p[size_t(i2) * 3 + 1]) - double(p[size_t(i0) * 3 + 1]);
        double e2z = double(p[size_t(i2) * 3 + 2]) - double(p[size_t(i0) * 3 + 2]);
        double nx = e1y * e2z - e1z * e2y;
        double ny = e1z * e2x - e1x * e2z;
        double nz = e1x * e2y - e1y * e2x;
        double w_area = 0.5 * std::sqrt(nx * nx + ny * ny + nz * nz);
        if (std::isfinite(w_area) && w_area > 1e-10) {
          double ratio = std::sqrt(uv_area / w_area);
          if (std::isfinite(ratio)) {
            ratios.emplace_back(ratio, w_area);
            total_world_area += w_area;
          }
        }

        /* Rasterize UV triangle into 64x64 tile coverage using incremental float edge functions. */
        if (u0 >= 0 && u0 <= 1 && v0 >= 0 && v0 <= 1 &&
            u1 >= 0 && u1 <= 1 && v1 >= 0 && v1 <= 1 &&
            u2 >= 0 && u2 <= 1 && v2 >= 0 && v2 <= 1)
        {
          float fu0 = float(u0 * kGrid), fv0 = float(v0 * kGrid);
          float fu1 = float(u1 * kGrid), fv1 = float(v1 * kGrid);
          float fu2 = float(u2 * kGrid), fv2 = float(v2 * kGrid);
          int x0 = std::clamp(int(std::floor(std::min({fu0, fu1, fu2}))), 0, kGrid - 1);
          int x1 = std::clamp(int(std::ceil(std::max({fu0, fu1, fu2}))), 0, kGrid - 1);
          int y0 = std::clamp(int(std::floor(std::min({fv0, fv1, fv2}))), 0, kGrid - 1);
          int y1 = std::clamp(int(std::ceil(std::max({fv0, fv1, fv2}))), 0, kGrid - 1);
          float inv_c = float(1.0 / ((fu1 - fu0) * (fv2 - fv0) - (fv1 - fv0) * (fu2 - fu0)));
          float dl1_dx = (fv2 - fv0) * inv_c, dl1_dy = -(fu2 - fu0) * inv_c;
          float dl2_dx = -(fv1 - fv0) * inv_c, dl2_dy = (fu1 - fu0) * inv_c;
          float sx0 = float(x0) + 0.5f, sy0 = float(y0) + 0.5f;
          float l1_row = ((sx0 - fu0) * (fv2 - fv0) - (sy0 - fv0) * (fu2 - fu0)) * inv_c;
          float l2_row = ((fu1 - fu0) * (sy0 - fv0) - (fv1 - fv0) * (sx0 - fu0)) * inv_c;
          for (int gy = y0; gy <= y1; ++gy) {
            float l1 = l1_row, l2 = l2_row;
            uint8_t *row = cover + gy * kGrid;
            for (int gx = x0; gx <= x1; ++gx) {
              if (l1 >= 0.0f && l2 >= 0.0f && (l1 + l2) <= 1.0f) {
                if (row[gx] < 255) row[gx]++;
              }
              l1 += dl1_dx;
              l2 += dl2_dx;
            }
            l1_row += dl1_dy;
            l2_row += dl2_dy;
          }
        }
      }
    }

    if (uv_tris == 0) continue;
    if (collapsed * 100 >= uv_tris * 95) {
      add_issue(issues, "uv_degenerate", part.name + ": " + std::to_string(collapsed) + " of " + std::to_string(uv_tris) + " triangles have collapsed UVs");
    }
    else if (collapsed > 0) {
      notes.push_back(part.name + ": " + std::to_string(collapsed) + " collapsed UV triangles");
    }

    if (ratios.size() >= 4 && total_world_area > 0.0) {
      std::sort(ratios.begin(), ratios.end(), [](const auto &a, const auto &b) { return a.first < b.first; });
      double acc = 0.0, median = ratios[ratios.size() / 2].first;
      for (const auto &r : ratios) {
        acc += r.second;
        if (acc >= total_world_area * 0.5) {
          median = r.first;
          break;
        }
      }
      if (median > 1e-9) {
        double stretched_area = 0.0;
        for (const auto &r : ratios) {
          if (r.first > median * 4.0 || r.first < median * 0.25) {
            stretched_area += r.second;
          }
        }
        if (stretched_area > total_world_area * 0.10) {
          int pct = int(std::round(100.0 * stretched_area / total_world_area));
          add_issue(issues, "uv_stretch", part.name + ": " + std::to_string(pct) + "% of surface has UV scale >4x off median");
        }
      }
    }

    if (outside_tile) notes.push_back(part.name + ": UVs outside 0..1 tile");
    uint64_t cov_any = 0, cov_multi = 0;
    for (uint8_t c : cover) {
      if (c > 0) cov_any++;
      if (c > 1) cov_multi++;
    }
    if (cov_any > 0 && cov_multi * 20 > cov_any) {
      int pct = int(std::round(100.0 * double(cov_multi) / double(cov_any)));
      notes.push_back(part.name + ": " + std::to_string(pct) + "% UV overlap");
    }
    uint64_t minor_wind = std::min(pos_wind, neg_wind);
    uint64_t tot_wind = pos_wind + neg_wind;
    if (tot_wind > 0 && minor_wind > 0 && minor_wind * 4 < tot_wind) {
      notes.push_back(part.name + ": " + std::to_string(minor_wind) + " mirrored UV triangles");
    }
  }
}

/* -------------------------------------------------------------------- */
/* Texture sanity & engine budgets                                       */

static void check_textures_and_budgets(ExtractedModel &m,
                                       const CheckOptions &opts,
                                       Json &issues,
                                       std::vector<std::string> &notes)
{
  /* Determine effective limits from --profile + explicit overrides. */
  int max_tris = opts.max_tris;
  int max_tex = opts.max_texture;
  double max_mb = opts.max_texture_mb;
  int max_mats = opts.max_materials;
  int max_draws = opts.max_draw_calls;
  bool want_pow2 = opts.pow2;

  if (!opts.profile.empty()) {
    int pt = 0, px = 0, pm = 0, pd = 0;
    double pmb = 0.0;
    bool pp2 = false;
    if (opts.profile == "web") { pt = 50000; px = 1024; pmb = 16.0; pm = 8; pd = 16; pp2 = true; }
    else if (opts.profile == "mobile") { pt = 25000; px = 1024; pmb = 16.0; pm = 4; pd = 8; pp2 = true; }
    else if (opts.profile == "desktop") { pt = 150000; px = 2048; pmb = 64.0; pm = 16; pd = 32; pp2 = true; }
    else if (opts.profile == "unreal") { pt = 200000; px = 4096; pmb = 128.0; pm = 16; pd = 32; pp2 = true; }
    else if (opts.profile == "godot" || opts.profile == "unity") { pt = 100000; px = 2048; pmb = 64.0; pm = 12; pd = 24; pp2 = true; }
    else if (opts.profile == "roblox") { pt = 10000; px = 1024; pmb = 16.0; pm = 4; pd = 8; pp2 = true; }
    if (max_tris <= 0) max_tris = pt;
    if (max_tex <= 0) max_tex = px;
    if (max_mb <= 0.0) max_mb = pmb;
    if (max_mats <= 0) max_mats = pm;
    if (max_draws <= 0) max_draws = pd;
    if (!want_pow2) want_pow2 = pp2;
  }

  /* Collect normal-map and baseColor image indices from materials (flagging dangling/OOB texture refs). */
  std::unordered_set<int> normal_imgs, base_imgs, referenced_imgs;
  const Json &j = m.doc.json;
  int dangling_tex_refs = 0;
  auto record_tex = [&](const Json &tex_info, bool is_base, bool is_norm) {
    if (!tex_info.is_object()) return;
    int idx = mat_texture_image(j, tex_info);
    if (idx < 0) {
      dangling_tex_refs++;
      return;
    }
    referenced_imgs.insert(idx);
    if (is_base) base_imgs.insert(idx);
    if (is_norm) normal_imgs.insert(idx);
  };
  if (j.contains("materials") && j["materials"].is_array()) {
    for (const auto &jmat : j["materials"]) {
      if (!jmat.is_object()) continue;
      if (jmat.contains("pbrMetallicRoughness") && jmat["pbrMetallicRoughness"].is_object()) {
        const auto &pbr = jmat["pbrMetallicRoughness"];
        if (pbr.contains("baseColorTexture")) record_tex(pbr["baseColorTexture"], true, false);
        if (pbr.contains("metallicRoughnessTexture")) record_tex(pbr["metallicRoughnessTexture"], false, false);
      }
      if (jmat.contains("normalTexture")) record_tex(jmat["normalTexture"], false, true);
      if (jmat.contains("emissiveTexture")) record_tex(jmat["emissiveTexture"], false, false);
      if (jmat.contains("occlusionTexture")) record_tex(jmat["occlusionTexture"], false, false);
    }
  }
  if (dangling_tex_refs > 0) {
    add_issue(issues, "texture_missing", std::to_string(dangling_tex_refs) + " material texture reference(s) point to missing or out-of-range images");
  }

  double total_vram_mb = 0.0;
  for (size_t i = 0; i < m.images.size(); ++i) {
    ImageMeta &im = m.images[i];
    if (!im.readable || !im.hdr.valid) {
      if (referenced_imgs.count(int(i))) {
        add_issue(issues, "texture_missing", "image " + std::to_string(i) + ": unreadable or missing");
      }
      continue;
    }
    int w = im.hdr.width;
    int h = im.hdr.height;
    /* Uncompressed RGBA + mipchain (~1.33x) VRAM estimate (or BC/KTX2 ~1 byte/px). */
    double bpp = (im.hdr.format == "ktx2") ? 1.0 : 4.0;
    total_vram_mb += (double(w) * double(h) * bpp * 1.3333) / (1024.0 * 1024.0);

    if (max_tex > 0 && (w > max_tex || h > max_tex)) {
      add_issue(issues, "budget_texture", "image " + std::to_string(i) + ": " +
                std::to_string(w) + "x" + std::to_string(h) + " exceeds " + std::to_string(max_tex));
    }
    if (want_pow2 && (!is_pow2(w) || !is_pow2(h))) {
      add_issue(issues, "texture_not_pow2", "image " + std::to_string(i) + ": " +
                std::to_string(w) + "x" + std::to_string(h) + " is not power of two");
    }

    /* Decode capped at 256 px ONLY for referenced baseColor/normal sanity checks! */
    bool check_norm = normal_imgs.count(int(i)) > 0;
    bool check_base = base_imgs.count(int(i)) > 0;
    if ((check_norm || check_base) && im.hdr.format != "ktx2" && !im.hdr.is_cmyk) {
      ByteSpan span{};
      std::vector<uint8_t> scratch;
      std::string mime, name;
      if (m.doc.get_image_bytes(int(i), span, scratch, mime, name)) {
        ImageRGBA sample;
        std::string derr;
        if (decode_image(span.data, span.size, sample, derr, 256) && !sample.empty()) {
          uint64_t npix = uint64_t(sample.w) * uint64_t(sample.h);
          uint8_t rmin = 255, rmax = 0, gmin = 255, gmax = 0, bmin = 255, bmax = 0, amax = 0;
          uint64_t sum_b = 0;
          for (uint64_t k = 0; k < npix; ++k) {
            uint8_t r = sample.px[k * 4 + 0];
            uint8_t g = sample.px[k * 4 + 1];
            uint8_t b = sample.px[k * 4 + 2];
            uint8_t a = sample.px[k * 4 + 3];
            if (r < rmin) rmin = r; if (r > rmax) rmax = r;
            if (g < gmin) gmin = g; if (g > gmax) gmax = g;
            if (b < bmin) bmin = b; if (b > bmax) bmax = b;
            if (a > amax) amax = a;
            sum_b += b;
          }
          bool flat_rgb = (rmax - rmin <= 2 && gmax - gmin <= 2 && bmax - bmin <= 2);
          if (check_base && sample.has_alpha && amax == 0) {
            add_issue(issues, "texture_blank", "image " + std::to_string(i) + ": base colour texture is fully transparent");
          }
          else if (check_base && flat_rgb) {
            notes.push_back("image " + std::to_string(i) + ": solid-colour base texture");
          }
          if (check_norm) {
            double avg_b = double(sum_b) / double(npix);
            if (flat_rgb) {
              add_issue(issues, "texture_blank", "image " + std::to_string(i) + ": normal map is completely flat");
            }
            else if (avg_b < 140.0) {
              add_issue(issues, "normal_map_suspect", "image " + std::to_string(i) + ": normal map has low blue channel (mean " + std::to_string(int(avg_b)) + "), likely a colour map");
            }
          }
        }
      }
    }
  }

  if (max_tris > 0 && m.total_tris > uint64_t(max_tris)) {
    add_issue(issues, "budget_tris", std::to_string(m.total_tris) + " triangles exceeds budget " + std::to_string(max_tris));
  }
  if (max_mb > 0.0 && total_vram_mb > max_mb) {
    add_issue(issues, "budget_memory", "estimated texture memory " + std::to_string(r3(total_vram_mb)) + " MB exceeds " + std::to_string(r3(max_mb)) + " MB");
  }
  if (max_mats > 0 && m.total_materials > max_mats) {
    add_issue(issues, "budget_materials", std::to_string(m.total_materials) + " materials exceeds " + std::to_string(max_mats));
  }
  if (max_draws > 0 && m.total_prims > max_draws) {
    add_issue(issues, "budget_draw_calls", std::to_string(m.total_prims) + " draw calls exceeds " + std::to_string(max_draws));
  }
}

/* -------------------------------------------------------------------- */
/* Rig, humanoid bone mapping, ARKit 52 morphs & animation checks        */

static void check_rig_morphs_anim(const ExtractedModel &m,
                                  const CheckOptions &opts,
                                  Json &issues,
                                  std::vector<std::string> &notes)
{
  const Json &j = m.doc.json;
  const size_t n_nodes = (j.contains("nodes") && j["nodes"].is_array()) ? j["nodes"].size() : 0;
  const size_t n_skins = (j.contains("skins") && j["skins"].is_array()) ? j["skins"].size() : 0;

  auto json_elem_node_idx = [&](const Json &v) -> int {
    if (!v.is_number_integer()) return -1;
    if (v.is_number_unsigned()) {
      uint64_t u = v.get<uint64_t>();
      return (u < n_nodes) ? int(u) : -1;
    }
    int64_t s = v.get<int64_t>();
    return (s >= 0 && uint64_t(s) < n_nodes) ? int(s) : -1;
  };

  /* Parent map for joint connectivity. */
  std::vector<int> parent(n_nodes, -1);
  for (size_t i = 0; i < n_nodes; ++i) {
    const auto &jn = j["nodes"][i];
    if (jn.is_object() && jn.contains("children") && jn["children"].is_array()) {
      for (const auto &c : jn["children"]) {
        int ci = json_elem_node_idx(c);
        if (ci >= 0) {
          parent[size_t(ci)] = int(i);
        }
      }
    }
  }

  /* Check skins & joint hierarchies. */
  std::vector<std::vector<uint8_t>> skin_joint_used(n_skins);
  for (size_t si = 0; si < n_skins; ++si) {
    const auto &js = j["skins"][si];
    if (!js.is_object() || !js.contains("joints") || !js["joints"].is_array()) continue;
    const auto &joints = js["joints"];
    skin_joint_used[si].assign(joints.size(), 0);
    std::unordered_set<int> joint_set;
    int bad_joints = 0;
    for (const auto &jn : joints) {
      int jni = json_elem_node_idx(jn);
      if (jni < 0) {
        bad_joints++;
      }
      else {
        joint_set.insert(jni);
      }
    }
    if (bad_joints > 0) {
      add_issue(issues, "rig_bad_joint", "skin " + std::to_string(si) + ": " + std::to_string(bad_joints) + " invalid joint node indices");
    }
    /* Count root components among joints. */
    int roots = 0;
    for (int jnode : joint_set) {
      int p = parent[size_t(jnode)];
      bool anc_in_skin = false;
      int guard = 0;
      while (p >= 0 && guard++ < 512) {
        if (joint_set.count(p)) { anc_in_skin = true; break; }
        p = parent[size_t(p)];
      }
      if (!anc_in_skin) roots++;
    }
    if (roots > 1) {
      add_issue(issues, "rig_disconnected", "skin " + std::to_string(si) + ": " + std::to_string(roots) + " disconnected joint roots");
    }

    /* Optional humanoid skeleton check (Diavolo skips this; Angelo covers it!). */
    if (opts.check_humanoid) {
      static const char *kRequiredHumanoid[] = {
          "hips", "spine", "head", "leftupperarm", "leftlowerarm", "lefthand",
          "rightupperarm", "rightlowerarm", "righthand",
          "leftupperleg", "leftlowerleg", "leftfoot",
          "rightupperleg", "rightlowerleg", "rightfoot",
      };
      std::unordered_set<std::string> norm_names;
      for (int jnode : joint_set) {
        const auto &jnode_obj = j["nodes"][size_t(jnode)];
        std::string nm = jnode_obj.is_object() ? json_str(jnode_obj, "name") : std::string{};
        std::string clean;
        for (char c : nm) {
          if (std::isalnum(static_cast<unsigned char>(c))) {
            clean.push_back(char(std::tolower(static_cast<unsigned char>(c))));
          }
        }
        norm_names.insert(clean);
      }
      int missing = 0;
      for (const char *req : kRequiredHumanoid) {
        bool found = false;
        for (const auto &nm : norm_names) {
          if (nm.find(req) != std::string::npos) { found = true; break; }
        }
        if (!found) missing++;
      }
      if (missing > 0) {
        add_issue(issues, "rig_humanoid_incomplete", "skin " + std::to_string(si) + ": missing " + std::to_string(missing) + " standard humanoid bones");
      }
    }
  }

  /* Check per-primitive skinning weights. */
  for (const PartInfo &part : m.parts) {
    for (const PrimGeom &pg : part.prims) {
      size_t nv = pg.pos.size() / 3;
      if (pg.bad_skin_attr) {
        add_issue(issues, "rig_bad_weights", part.name + ": malformed or mismatched JOINTS/WEIGHTS accessor count/type");
        continue;
      }
      bool has_w = (nv > 0 && pg.weights0.size() >= nv * 4 && pg.joints0.size() >= nv * 4);
      if (has_w && !pg.has_skin) {
        add_issue(issues, "rig_no_skin", part.name + ": has skin weights but node references no skin");
        continue;
      }
      if (pg.has_skin && !has_w && nv > 0) {
        add_issue(issues, "rig_no_weights", part.name + ": references skin but primitive lacks valid JOINTS_0/WEIGHTS_0");
        continue;
      }
      if (!pg.has_skin || !has_w) continue;
      if (pg.skin_idx < 0 || size_t(pg.skin_idx) >= n_skins) {
        add_issue(issues, "rig_bad_joint", part.name + ": invalid skin index");
        continue;
      }
      size_t njoints = skin_joint_used[size_t(pg.skin_idx)].size();
      uint64_t bad_j = 0, unweighted = 0, unnorm = 0, over4 = 0, bad_w = 0;
      const bool valid_j1 = (pg.has_joints1 && pg.joints1.size() >= nv * 4 && pg.weights1.size() >= nv * 4);
      for (size_t v = 0; v < nv; ++v) {
        double sum = 0.0;
        int nz = 0;
        bool v_bad_w = false;
        for (int c = 0; c < 4; ++c) {
          float w = pg.weights0[v * 4 + size_t(c)];
          uint16_t ji = pg.joints0[v * 4 + size_t(c)];
          if (!std::isfinite(w) || w < -1e-4f) {
            v_bad_w = true;
            continue;
          }
          if (w > 1e-6f) {
            nz++;
            sum += w;
            if (size_t(ji) >= njoints) bad_j++;
            else skin_joint_used[size_t(pg.skin_idx)][ji] = 1;
          }
        }
        if (valid_j1) {
          for (int c = 0; c < 4; ++c) {
            float w = pg.weights1[v * 4 + size_t(c)];
            uint16_t ji = pg.joints1[v * 4 + size_t(c)];
            if (!std::isfinite(w) || w < -1e-4f) {
              v_bad_w = true;
              continue;
            }
            if (w > 1e-6f) {
              nz++;
              sum += w;
              if (size_t(ji) >= njoints) bad_j++;
              else skin_joint_used[size_t(pg.skin_idx)][ji] = 1;
            }
          }
        }
        if (v_bad_w) bad_w++;
        if (sum < 1e-4) unweighted++;
        else if (std::abs(sum - 1.0) > 0.02) unnorm++;
        if (nz > 4) over4++;
      }
      if (bad_j > 0) add_issue(issues, "rig_bad_joint", part.name + ": " + std::to_string(bad_j) + " vertex joint indices out of skin range");
      if (bad_w > 0) add_issue(issues, "rig_bad_weights", part.name + ": " + std::to_string(bad_w) + " vertices have negative or non-finite skin weights");
      if (unweighted > 0) add_issue(issues, "rig_unweighted", part.name + ": " + std::to_string(unweighted) + " unweighted vertices");
      if (unnorm > 0) add_issue(issues, "rig_weights_not_normalized", part.name + ": " + std::to_string(unnorm) + " vertices have weight sum != 1");
      if (over4 > 0) add_issue(issues, "rig_over_4_influences", part.name + ": " + std::to_string(over4) + " vertices have >4 bone influences");
    }
  }
  for (size_t si = 0; si < n_skins; ++si) {
    size_t unused = 0;
    for (uint8_t u : skin_joint_used[si]) if (!u) unused++;
    if (unused > 0) {
      notes.push_back("skin " + std::to_string(si) + ": " + std::to_string(unused) + " of " +
                      std::to_string(skin_joint_used[si].size()) + " joints move no vertex");
    }
  }

  /* Optional ARKit-52 morph target check (Diavolo skips this; Angelo covers it!). */
  if (opts.check_arkit) {
    static const char *kArkit52[] = {
        "browDownLeft","browDownRight","browInnerUp","browOuterUpLeft","browOuterUpRight",
        "cheekPuff","cheekSquintLeft","cheekSquintRight","eyeBlinkLeft","eyeBlinkRight",
        "eyeLookDownLeft","eyeLookDownRight","eyeLookInLeft","eyeLookInRight","eyeLookOutLeft",
        "eyeLookOutRight","eyeLookUpLeft","eyeLookUpRight","eyeSquintLeft","eyeSquintRight",
        "eyeWideLeft","eyeWideRight","jawForward","jawLeft","jawOpen","jawRight",
        "mouthClose","mouthDimpleLeft","mouthDimpleRight","mouthFrownLeft","mouthFrownRight",
        "mouthFunnel","mouthLeft","mouthLowerDownLeft","mouthLowerDownRight","mouthPressLeft",
        "mouthPressRight","mouthPucker","mouthRight","mouthRollLower","mouthRollUpper",
        "mouthShrugLower","mouthShrugUpper","mouthSmileLeft","mouthSmileRight","mouthStretchLeft",
        "mouthStretchRight","mouthUpperUpLeft","mouthUpperUpRight","noseSneerLeft","noseSneerRight","tongueOut"
    };
    std::unordered_set<std::string> targets;
    int max_prim_targets = 0;
    if (j.contains("meshes") && j["meshes"].is_array()) {
      for (const auto &jm : j["meshes"]) {
        if (!jm.is_object()) continue;
        if (jm.contains("extras") && jm["extras"].is_object() &&
            jm["extras"].contains("targetNames") && jm["extras"]["targetNames"].is_array())
        {
          for (const auto &tn : jm["extras"]["targetNames"]) {
            if (tn.is_string()) targets.insert(tn.get<std::string>());
          }
        }
        if (jm.contains("primitives") && jm["primitives"].is_array()) {
          for (const auto &jp : jm["primitives"]) {
            if (!jp.is_object()) continue;
            if (jp.contains("targets") && jp["targets"].is_array()) {
              max_prim_targets = std::max(max_prim_targets, int(jp["targets"].size()));
            }
            if (jp.contains("extras") && jp["extras"].is_object() &&
                jp["extras"].contains("targetNames") && jp["extras"]["targetNames"].is_array())
            {
              for (const auto &tn : jp["extras"]["targetNames"]) {
                if (tn.is_string()) targets.insert(tn.get<std::string>());
              }
            }
          }
        }
      }
    }
    int found = 0;
    for (const char *nm : kArkit52) {
      if (targets.count(nm)) found++;
    }
    if (found < 52 || max_prim_targets == 0) {
      add_issue(issues, "morphs_arkit_incomplete",
                std::to_string(found) + "/52 ARKit face blendshapes present (" +
                    std::to_string(max_prim_targets) + " mesh morph targets)");
    }
  }

  /* Optional animation clip checks (Diavolo skips this; Angelo covers it!). */
  if (opts.check_anim) {
    if (!j.contains("animations") || !j["animations"].is_array() || j["animations"].empty()) {
      add_issue(issues, "anim_missing", "model contains no animation clips");
    }
    else {
      for (size_t ai = 0; ai < j["animations"].size(); ++ai) {
        const auto &ja = j["animations"][ai];
        if (!ja.is_object() || !ja.contains("samplers") || !ja["samplers"].is_array()) continue;
        std::string aname = json_str(ja, "name", "anim_" + std::to_string(ai));
        const size_t n_samplers = ja["samplers"].size();
        for (const auto &sm : ja["samplers"]) {
          if (!sm.is_object() || !sm.contains("input") || !sm["input"].is_number_integer()) {
            add_issue(issues, "anim_bad_keys", aname + ": sampler missing input accessor");
            break;
          }
          std::vector<float> times;
          int w = 0;
          uint32_t cnt = 0;
          std::string aerr;
          if (!m.doc.read_accessor_f32(json_int(sm, "input", -1), times, w, cnt, aerr) || w != 1 || times.empty()) {
            add_issue(issues, "anim_bad_keys", aname + ": unreadable or empty keyframe timestamps");
            break;
          }
          bool bad = false;
          for (size_t k = 0; k < times.size(); ++k) {
            if (!std::isfinite(times[k]) || times[k] < 0.0f || (k > 0 && times[k] <= times[k - 1])) {
              bad = true;
              break;
            }
          }
          if (bad) {
            add_issue(issues, "anim_bad_keys", aname + ": negative, non-finite, or non-strictly-increasing keyframe timestamps");
            break;
          }
          if (!sm.contains("output") || !sm["output"].is_number_integer()) {
            add_issue(issues, "anim_bad_keys", aname + ": sampler missing output accessor");
            break;
          }
          std::vector<float> out_vals;
          int ow = 0;
          uint32_t ocnt = 0;
          if (!m.doc.read_accessor_f32(json_int(sm, "output", -1), out_vals, ow, ocnt, aerr)) {
            add_issue(issues, "anim_bad_keys", aname + ": unreadable sampler output accessor");
            break;
          }
          std::string interp = json_str(sm, "interpolation", "LINEAR");
          size_t expected_mult = (interp == "CUBICSPLINE") ? 3U : 1U;
          if (ocnt < times.size() * expected_mult || (ocnt % (times.size() * expected_mult)) != 0) {
            add_issue(issues, "anim_bad_keys", aname + ": sampler output count does not match keyframe count");
            break;
          }
          bool bad_out = false;
          for (float v : out_vals) {
            if (!std::isfinite(v)) { bad_out = true; break; }
          }
          if (bad_out) {
            add_issue(issues, "anim_bad_keys", aname + ": sampler output contains non-finite values");
            break;
          }
        }
        if (ja.contains("channels") && ja["channels"].is_array()) {
          for (const auto &ch : ja["channels"]) {
            if (!ch.is_object()) continue;
            int sidx = json_int(ch, "sampler", -1);
            if (sidx < 0 || size_t(sidx) >= n_samplers) {
              add_issue(issues, "anim_bad_channel", aname + ": channel references invalid sampler");
              break;
            }
            if (ch.contains("target") && ch["target"].is_object()) {
              const auto &tgt = ch["target"];
              if (tgt.contains("node")) {
                int nidx = json_int(tgt, "node", -1);
                if (nidx < 0 || size_t(nidx) >= n_nodes) {
                  add_issue(issues, "anim_bad_channel", aname + ": channel targets invalid node");
                  break;
                }
              }
            }
          }
        }
      }
    }
  }
}

/* -------------------------------------------------------------------- */
/* Check against reference model (--against)                             */

static void check_against(ExtractedModel &old_m, ExtractedModel &new_m, Json &issues)
{
  double max_dim = std::max({double(old_m.hi[0] - old_m.lo[0]),
                             double(old_m.hi[1] - old_m.lo[1]),
                             double(old_m.hi[2] - old_m.lo[2])});
  double tol = std::max(0.005 * max_dim, 1e-5);

  std::unordered_map<std::string, const PartInfo *> new_map;
  for (const auto &p : new_m.parts) new_map[p.name] = &p;
  std::unordered_set<std::string> seen;

  auto decode_part_tex = [](ExtractedModel &m, int img_idx) -> const ImageRGBA * {
    if (img_idx < 0 || size_t(img_idx) >= m.images.size()) return nullptr;
    ImageMeta &im = m.images[size_t(img_idx)];
    if (!im.decoded) {
      im.decoded = true;
      ByteSpan span{};
      std::vector<uint8_t> scratch;
      std::string mime, name;
      std::string derr;
      if (m.doc.get_image_bytes(img_idx, span, scratch, mime, name)) {
        decode_image(span.data, span.size, im.rgba, derr, 512);
      }
    }
    return im.rgba.empty() ? nullptr : &im.rgba;
  };

  std::unordered_set<uint64_t> compared_tex_pairs;
  for (const auto &a : old_m.parts) {
    auto it = new_map.find(a.name);
    if (it == new_map.end()) {
      add_issue(issues, "missing_part", a.name);
      continue;
    }
    seen.insert(a.name);
    const PartInfo &b = *it->second;

    double grew = 0.0, shifted = 0.0;
    if (a.tris > 0 && b.tris > 0 && a.lo[0] <= a.hi[0] && b.lo[0] <= b.hi[0]) {
      for (int r = 0; r < 3; ++r) {
        grew = std::max(grew, std::abs(double(b.hi[r] - b.lo[r]) - double(a.hi[r] - a.lo[r])));
        shifted = std::max(shifted, std::abs(double(b.hi[r] + b.lo[r]) - double(a.hi[r] + a.lo[r])) * 0.5);
      }
    }
    if (a.tris != b.tris || grew > tol || shifted > tol) {
      add_issue(issues, "part_changed", a.name + ": tris " + std::to_string(a.tris) + " -> " + std::to_string(b.tris));
    }

    if (a.first_base_img >= 0 && size_t(a.first_base_img) < old_m.images.size()) {
      if (b.first_base_img < 0 || size_t(b.first_base_img) >= new_m.images.size()) {
        add_issue(issues, "texture_lost", a.name + ": base colour texture removed");
      }
      else {
        uint64_t pair_key = (uint64_t(uint32_t(a.first_base_img)) << 32) | uint64_t(uint32_t(b.first_base_img));
        if (compared_tex_pairs.insert(pair_key).second) {
          const auto &ia = old_m.images[size_t(a.first_base_img)];
          const auto &ib = new_m.images[size_t(b.first_base_img)];
          if (ia.hdr.valid && ib.hdr.valid && (ia.hdr.width != ib.hdr.width || ia.hdr.height != ib.hdr.height)) {
            add_issue(issues, "texture_resized", a.name + ": " +
                      std::to_string(ia.hdr.width) + "x" + std::to_string(ia.hdr.height) + " -> " +
                      std::to_string(ib.hdr.width) + "x" + std::to_string(ib.hdr.height));
          }
          const ImageRGBA *ra = decode_part_tex(old_m, a.first_base_img);
          const ImageRGBA *rb = decode_part_tex(new_m, b.first_base_img);
          if (ra && rb) {
            double mean = 0.0, pct = 0.0;
            compare_textures_grid(*ra, *rb, mean, pct);
            if (mean > 5.0 || pct > 5.0) {
              add_issue(issues, "texture_changed", a.name + ": mean diff " + std::to_string(r3(mean)) + "/255, " + std::to_string(r3(pct)) + "% >32");
            }
          }
        }
      }
    }
  }
  for (const auto &b : new_m.parts) {
    if (!seen.count(b.name)) {
      add_issue(issues, "added_part", b.name);
    }
  }

  if (old_m.total_tris != new_m.total_tris) {
    add_issue(issues, "tris", std::to_string(old_m.total_tris) + " -> " + std::to_string(new_m.total_tris));
  }
  double grew = 0.0, shifted = 0.0;
  for (int r = 0; r < 3; ++r) {
    grew = std::max(grew, std::abs(double(new_m.hi[r] - new_m.lo[r]) - double(old_m.hi[r] - old_m.lo[r])));
    shifted = std::max(shifted, std::abs(double(new_m.hi[r] + new_m.lo[r]) - double(old_m.hi[r] + old_m.lo[r])) * 0.5);
  }
  if (grew > tol) add_issue(issues, "size", "overall dimensions changed by " + std::to_string(r3(grew)) + " m");
  if (shifted > tol) add_issue(issues, "moved", "model centre shifted by " + std::to_string(r3(shifted)) + " m");
  if (new_m.images.size() < old_m.images.size()) {
    add_issue(issues, "textures", std::to_string(old_m.images.size()) + " -> " + std::to_string(new_m.images.size()));
  }
}

}  // namespace

/* -------------------------------------------------------------------- */
/* Public commands                                                       */

CommandOutput run_inspect(const std::string &path)
try {
  CommandOutput out{};
  ExtractedModel m;
  std::string err;
  if (!extract_model(path, m, true, false, err)) {
    out.exit_code = 1;
    out.json = Json{{"error", err}, {"file", path}};
    return out;
  }
  const Json &j = m.doc.json;
  Json rep;
  rep["file"] = path;
  rep["format"] = m.doc.is_glb ? "glb" : "gltf";
  rep["bytes"] = m.doc.file.size;
  if (j.contains("asset") && j["asset"].is_object()) {
    rep["version"] = json_str(j["asset"], "version", "2.0");
    if (j["asset"].contains("generator") && j["asset"]["generator"].is_string()) {
      rep["generator"] = j["asset"]["generator"];
    }
  }
  rep["extensions_used"] =
      (j.contains("extensionsUsed") && j["extensionsUsed"].is_array()) ? j["extensionsUsed"] : Json::array();
  rep["extensions_required"] =
      (j.contains("extensionsRequired") && j["extensionsRequired"].is_array()) ? j["extensionsRequired"] : Json::array();
  rep["triangles"] = m.total_tris;
  rep["vertices"] = m.total_verts;
  rep["draw_calls"] = m.total_prims;
  rep["size_m"] = Json::array({r3(m.hi[0] - m.lo[0]), r3(m.hi[1] - m.lo[1]), r3(m.hi[2] - m.lo[2])});
  rep["bounds_min"] = Json::array({r3(m.lo[0]), r3(m.lo[1]), r3(m.lo[2])});
  rep["bounds_max"] = Json::array({r3(m.hi[0]), r3(m.hi[1]), r3(m.hi[2])});

  auto arr_size = [&](const char *k) -> size_t {
    return (j.contains(k) && j[k].is_array()) ? j[k].size() : 0;
  };
  rep["counts"] = Json{
      {"nodes", arr_size("nodes")},
      {"meshes", arr_size("meshes")},
      {"materials", arr_size("materials")},
      {"textures", arr_size("textures")},
      {"images", arr_size("images")},
      {"skins", arr_size("skins")},
      {"animations", arr_size("animations")},
  };

  Json meshes_arr = Json::array();
  if (j.contains("meshes") && j["meshes"].is_array()) {
    for (size_t i = 0; i < j["meshes"].size(); ++i) {
      const auto &jm = j["meshes"][i];
      if (!jm.is_object()) continue;
      Json mo;
      mo["name"] = json_str(jm, "name", "mesh_" + std::to_string(i));
      std::set<std::string> attrs;
      int morphs = 0;
      if (jm.contains("primitives") && jm["primitives"].is_array()) {
        mo["primitives"] = jm["primitives"].size();
        for (const auto &jp : jm["primitives"]) {
          if (!jp.is_object()) continue;
          if (jp.contains("attributes") && jp["attributes"].is_object()) {
            for (auto it = jp["attributes"].begin(); it != jp["attributes"].end(); ++it) attrs.insert(it.key());
          }
          if (jp.contains("targets") && jp["targets"].is_array()) {
            morphs = std::max(morphs, int(jp["targets"].size()));
          }
        }
      }
      mo["attributes"] = Json::array();
      for (const auto &a : attrs) mo["attributes"].push_back(a);
      mo["morph_targets"] = morphs;
      if (jm.contains("extras") && jm["extras"].is_object() &&
          jm["extras"].contains("targetNames") && jm["extras"]["targetNames"].is_array())
      {
        mo["morph_names"] = jm["extras"]["targetNames"];
      }
      meshes_arr.push_back(std::move(mo));
    }
  }
  rep["meshes"] = std::move(meshes_arr);

  Json mats_arr = Json::array();
  if (j.contains("materials") && j["materials"].is_array()) {
    for (size_t i = 0; i < j["materials"].size(); ++i) {
      const auto &jm = j["materials"][i];
      if (!jm.is_object()) continue;
      Json mo;
      mo["name"] = json_str(jm, "name", "material_" + std::to_string(i));
      mo["alpha_mode"] = json_str(jm, "alphaMode", "OPAQUE");
      mo["double_sided"] = json_bool(jm, "doubleSided", false);
      mo["unlit"] = (jm.contains("extensions") && jm["extensions"].is_object() &&
                     jm["extensions"].contains("KHR_materials_unlit"));
      Json maps = Json::array();
      if (jm.contains("pbrMetallicRoughness") && jm["pbrMetallicRoughness"].is_object()) {
        const auto &pbr = jm["pbrMetallicRoughness"];
        if (pbr.contains("baseColorFactor") && pbr["baseColorFactor"].is_array()) {
          mo["base_color"] = pbr["baseColorFactor"];
        }
        mo["metallic"] = json_f64(pbr, "metallicFactor", 1.0);
        mo["roughness"] = json_f64(pbr, "roughnessFactor", 1.0);
        if (pbr.contains("baseColorTexture")) maps.push_back("baseColor");
        if (pbr.contains("metallicRoughnessTexture")) maps.push_back("metallicRoughness");
      }
      if (jm.contains("normalTexture")) maps.push_back("normal");
      if (jm.contains("occlusionTexture")) maps.push_back("occlusion");
      if (jm.contains("emissiveTexture")) maps.push_back("emissive");
      mo["maps"] = std::move(maps);
      mats_arr.push_back(std::move(mo));
    }
  }
  rep["materials"] = std::move(mats_arr);

  Json imgs_arr = Json::array();
  for (const auto &im : m.images) {
    Json io;
    io["index"] = im.idx;
    if (!im.name.empty()) io["name"] = im.name;
    io["format"] = im.hdr.valid ? im.hdr.format : im.mime;
    io["width"] = im.hdr.width;
    io["height"] = im.hdr.height;
    io["has_alpha"] = im.hdr.has_alpha;
    io["bytes"] = im.raw_bytes;
    imgs_arr.push_back(std::move(io));
  }
  rep["images"] = std::move(imgs_arr);

  Json skins_arr = Json::array();
  if (j.contains("skins") && j["skins"].is_array()) {
    for (size_t i = 0; i < j["skins"].size(); ++i) {
      const auto &js = j["skins"][i];
      if (!js.is_object()) continue;
      skins_arr.push_back(Json{
          {"name", json_str(js, "name", "skin_" + std::to_string(i))},
          {"joints", js.contains("joints") && js["joints"].is_array() ? js["joints"].size() : 0},
      });
    }
  }
  rep["skins"] = std::move(skins_arr);

  Json anims_arr = Json::array();
  if (j.contains("animations") && j["animations"].is_array()) {
    const bool has_accs = j.contains("accessors") && j["accessors"].is_array();
    for (size_t i = 0; i < j["animations"].size(); ++i) {
      const auto &ja = j["animations"][i];
      if (!ja.is_object()) continue;
      double dur = 0.0;
      if (has_accs && ja.contains("samplers") && ja["samplers"].is_array()) {
        for (const auto &sm : ja["samplers"]) {
          if (!sm.is_object()) continue;
          int inp = json_int(sm, "input", -1);
          if (inp >= 0 && size_t(inp) < j["accessors"].size()) {
            const auto &acc = j["accessors"][size_t(inp)];
            if (acc.is_object() && acc.contains("max") && acc["max"].is_array() &&
                !acc["max"].empty() && acc["max"][0].is_number())
            {
              double v = acc["max"][0].get<double>();
              if (std::isfinite(v)) dur = std::max(dur, v);
            }
          }
        }
      }
      anims_arr.push_back(Json{
          {"name", json_str(ja, "name", "anim_" + std::to_string(i))},
          {"channels", ja.contains("channels") && ja["channels"].is_array() ? ja["channels"].size() : 0},
          {"duration_s", r3(dur)},
      });
    }
  }
  rep["animations"] = std::move(anims_arr);
  if (!m.notes.empty()) rep["notes"] = m.notes;

  out.exit_code = 0;
  out.json = std::move(rep);
  return out;
}
catch (const std::exception &ex) {
  CommandOutput err_out{};
  err_out.exit_code = 1;
  err_out.json = Json{{"file", path}, {"error", std::string("malformed input: ") + ex.what()}};
  return err_out;
}

static CommandOutput run_check_single_impl(const std::string &path,
                                           const CheckOptions &opts,
                                           bool allow_parallel_parts)
try {
  CommandOutput out{};
  ExtractedModel m;
  std::string err;
  if (!extract_model(path, m, true, true, err)) {
    out.exit_code = 1;
    out.json = Json{{"error", err}, {"file", path}};
    return out;
  }

  Json issues = Json::array();
  std::vector<std::string> notes = m.notes;

  if (!opts.against_path.empty()) {
    ExtractedModel ref;
    std::string rerr;
    if (!extract_model(opts.against_path, ref, true, false, rerr)) {
      out.exit_code = 1;
      out.json = Json{{"error", "reference unreadable: " + rerr}, {"file", opts.against_path}};
      return out;
    }
    check_against(ref, m, issues);
  }
  else {
    if (m.any_non_finite) {
      add_issue(issues, "non_finite", "mesh contains NaN or infinite coordinates");
    }
    if (!opts.no_ground && m.total_tris > 0) {
      if (m.lo[1] > 0.05f) {
        add_issue(issues, "floating", "lowest point is " + std::to_string(r3(m.lo[1])) + " m above ground");
      }
      if (m.lo[1] < -0.05f) {
        add_issue(issues, "below_ground", "lowest point is " + std::to_string(r3(-m.lo[1])) + " m below ground");
      }
    }

    /* Detached parts BFS from largest part. */
    if (m.parts.size() >= 2) {
      size_t big = 0;
      for (size_t i = 1; i < m.parts.size(); ++i) {
        if (m.parts[i].tris > m.parts[big].tris) big = i;
      }
      std::vector<uint8_t> seen(m.parts.size(), 0);
      std::queue<size_t> q;
      seen[big] = 1;
      q.push(big);
      while (!q.empty()) {
        size_t cur = q.front();
        q.pop();
        for (size_t j = 0; j < m.parts.size(); ++j) {
          if (!seen[j] && m.parts[cur].lo[0] <= m.parts[cur].hi[0] &&
              m.parts[j].lo[0] <= m.parts[j].hi[0] &&
              boxes_touch(m.parts[cur].lo, m.parts[cur].hi, m.parts[j].lo, m.parts[j].hi, 0.05f))
          {
            seen[j] = 1;
            q.push(j);
          }
        }
      }
      std::vector<std::string> det;
      for (size_t i = 0; i < m.parts.size(); ++i) {
        if (!seen[i]) det.push_back(m.parts[i].name);
      }
      if (!det.empty()) {
        std::string s;
        for (size_t i = 0; i < det.size(); ++i) { if (i) s += ", "; s += det[i]; }
        add_issue(issues, "detached_parts", s);
      }
    }

    if (!opts.no_texture) {
      bool any_tex = false;
      for (const auto &p : m.parts) {
        if (p.textured_tris > 0) { any_tex = true; break; }
      }
      if (!any_tex && m.images.empty()) {
        add_issue(issues, "no_texture", "model has no textures");
      }
    }

    /* Caller expectations. */
    auto off = [](double got, double want, double tol) {
      return got > want * (1.0 + tol) || got < want * (1.0 - tol);
    };
    const double model_h = double(m.hi[1] - m.lo[1]);
    if (opts.want_height > 0.0 && off(model_h, opts.want_height, 0.15)) {
      add_issue(issues, "height", "height " + std::to_string(r3(model_h)) + " m vs expected " + std::to_string(r3(opts.want_height)) + " m");
    }
    const double sw = double(m.hi[0] - m.lo[0]);
    const double sd = double(m.hi[2] - m.lo[2]);
    if (opts.want_width > 0.0 && opts.want_depth > 0.0) {
      if (sw > opts.want_width + 0.25 || sw < opts.want_width * 0.6 ||
          sd > opts.want_depth + 0.25 || sd < opts.want_depth * 0.6)
      {
        add_issue(issues, "footprint", std::to_string(r3(sw)) + "x" + std::to_string(r3(sd)) + " m vs " +
                  std::to_string(r3(opts.want_width)) + "x" + std::to_string(r3(opts.want_depth)) + " m");
      }
    }
    else {
      if (opts.want_width > 0.0 && (sw > opts.want_width + 0.25 || sw < opts.want_width * 0.6)) {
        add_issue(issues, "width", "width " + std::to_string(r3(sw)) + " m vs expected " + std::to_string(r3(opts.want_width)) + " m");
      }
      if (opts.want_depth > 0.0 && (sd > opts.want_depth + 0.25 || sd < opts.want_depth * 0.6)) {
        add_issue(issues, "depth", "depth " + std::to_string(r3(sd)) + " m vs expected " + std::to_string(r3(opts.want_depth)) + " m");
      }
    }
    if (!opts.want_parts.empty()) {
      std::unordered_set<std::string> have;
      for (const auto &p : m.parts) have.insert(p.name);
      if (m.doc.json.contains("nodes") && m.doc.json["nodes"].is_array()) {
        for (const auto &jn : m.doc.json["nodes"]) {
          if (jn.is_object() && jn.contains("name") && jn["name"].is_string()) {
            have.insert(jn["name"].get<std::string>());
          }
        }
      }
      for (const auto &wp : opts.want_parts) {
        if (!have.count(wp)) add_issue(issues, "missing_part", wp);
      }
    }
    if (opts.want_tris > 0 && off(double(m.total_tris), double(opts.want_tris), 0.10)) {
      add_issue(issues, "tris", std::to_string(m.total_tris) + " vs expected " + std::to_string(opts.want_tris));
    }

    check_mesh_health(m, opts.closed, allow_parallel_parts, issues, notes);
    check_uvs(m, issues, notes);
    check_textures_and_budgets(m, opts, issues, notes);
    check_rig_morphs_anim(m, opts, issues, notes);
  }

  Json parts_arr = Json::array();
  for (const auto &p : m.parts) parts_arr.push_back(p.name);
  Json tex_sizes = Json::array();
  for (const auto &im : m.images) {
    if (im.hdr.valid) {
      tex_sizes.push_back(std::to_string(im.hdr.width) + "x" + std::to_string(im.hdr.height));
    }
  }

  Json rep;
  rep["file"] = path;
  rep["triangles"] = m.total_tris;
  rep["size_m"] = Json::array({r3(m.hi[0] - m.lo[0]), r3(m.hi[1] - m.lo[1]), r3(m.hi[2] - m.lo[2])});
  rep["lowest_y_m"] = r3(m.lo[1]);
  rep["parts"] = std::move(parts_arr);
  rep["textures"] = std::move(tex_sizes);
  rep["materials"] = m.total_materials;
  rep["draw_calls"] = m.total_prims;
  rep["issues"] = std::move(issues);
  if (!notes.empty()) rep["notes"] = std::move(notes);

  out.exit_code = rep["issues"].empty() ? 0 : 2;
  out.json = std::move(rep);
  return out;
}
catch (const std::exception &ex) {
  CommandOutput err_out{};
  err_out.exit_code = 1;
  err_out.json = Json{{"file", path}, {"error", std::string("malformed input: ") + ex.what()}};
  return err_out;
}

CommandOutput run_check_single(const std::string &path, const CheckOptions &opts)
{
  return run_check_single_impl(path, opts, true);
}

CommandOutput run_check_many(const std::vector<std::string> &inputs, const CheckOptions &opts)
try {
  std::vector<std::string> files;
  for (const auto &inp : inputs) {
    std::error_code ec;
    fs::path inp_p = path_from_utf8(inp);
    if (fs::is_directory(inp_p, ec) && !ec) {
      fs::recursive_directory_iterator it(inp_p, fs::directory_options::skip_permission_denied, ec);
      fs::recursive_directory_iterator end;
      while (!ec && it != end) {
        std::error_code eec;
        if (it->is_regular_file(eec) && !eec) {
          std::string ext = utf8_from_path(it->path().extension());
          std::transform(ext.begin(), ext.end(), ext.begin(), [](unsigned char c) { return char(std::tolower(c)); });
          if (ext == ".glb" || ext == ".gltf") {
            files.push_back(utf8_from_path(it->path()));
          }
        }
        it.increment(ec);
      }
    }
    else {
      files.push_back(inp);
    }
  }
  std::sort(files.begin(), files.end());

  {
    std::error_code ec;
    if (files.size() == 1 && !inputs.empty() && !fs::is_directory(path_from_utf8(inputs[0]), ec)) {
      return run_check_single_impl(files[0], opts, true);
    }
  }

  const size_t n = files.size();
  std::vector<CommandOutput> results(n);
  int jobs = opts.jobs;
  if (jobs <= 0) {
    int hw = int(std::thread::hardware_concurrency());
    jobs = std::clamp(hw > 0 ? hw : 4, 1, 8);
  }
  else {
    jobs = std::clamp(jobs, 1, 64);
  }
  jobs = std::min(jobs, std::max(1, int(n)));

  if (jobs <= 1 || n <= 1) {
    for (size_t i = 0; i < n; ++i) {
      results[i] = run_check_single_impl(files[i], opts, true);
    }
  }
  else {
    std::atomic<size_t> cursor{0};
    std::vector<std::thread> workers;
    workers.reserve(size_t(jobs));
    try {
      for (int t = 0; t < jobs; ++t) {
        workers.emplace_back([&]() {
          while (true) {
            size_t idx = cursor.fetch_add(1, std::memory_order_relaxed);
            if (idx >= n) break;
            /* Disable nested per-part threads while checking files in parallel to prevent oversubscription. */
            results[idx] = run_check_single_impl(files[idx], opts, false);
          }
        });
      }
    }
    catch (...) {
      for (auto &w : workers) {
        if (w.joinable()) w.join();
      }
      throw;
    }
    for (auto &w : workers) w.join();
  }

  size_t clean = 0, problems = 0, unreadable = 0;
  std::map<std::string, uint64_t> issue_counts;
  Json reports = Json::array();
  for (size_t i = 0; i < n; ++i) {
    if (results[i].exit_code == 0) {
      clean++;
    }
    else if (results[i].exit_code == 1) {
      unreadable++;
      reports.push_back(std::move(results[i].json));
    }
    else {
      problems++;
      if (results[i].json.contains("issues") && results[i].json["issues"].is_array()) {
        for (const auto &iss : results[i].json["issues"]) {
          issue_counts[json_str(iss, "code", "unknown")]++;
        }
      }
      reports.push_back(std::move(results[i].json));
    }
  }

  Json counts_obj = Json::object();
  for (const auto &[k, v] : issue_counts) counts_obj[k] = v;

  CommandOutput out{};
  out.exit_code = (problems > 0) ? 2 : (unreadable > 0 ? 1 : 0);
  out.json = Json{
      {"files", n},
      {"clean", clean},
      {"problems", problems},
      {"unreadable", unreadable},
      {"issues", std::move(counts_obj)},
      {"reports", std::move(reports)},
  };
  return out;
}
catch (const std::exception &ex) {
  CommandOutput err_out{};
  err_out.exit_code = 1;
  err_out.json = Json{{"error", std::string("check failed: ") + ex.what()}};
  return err_out;
}

CommandOutput run_gap(const std::string &path,
                      const std::string &part_a,
                      const std::string &part_b,
                      double max_gap,
                      double max_overlap)
try {
  CommandOutput out{};
  ExtractedModel m;
  std::string err;
  if (!extract_model(path, m, true, false, err)) {
    out.exit_code = 1;
    out.json = Json{{"error", err}, {"file", path}};
    return out;
  }
  const PartInfo *pa = nullptr, *pb = nullptr;
  for (const auto &p : m.parts) {
    if (p.name == part_a) pa = &p;
    if (p.name == part_b) pb = &p;
  }
  if (!pa || !pb || pa->lo[0] > pa->hi[0] || pb->lo[0] > pb->hi[0]) {
    out.exit_code = 1;
    out.json = Json{{"error", "part not found"}, {"a", part_a}, {"b", part_b}};
    return out;
  }
  double sep2 = 0.0;
  double min_overlap = 1e30;
  bool overlapping = true;
  for (int i = 0; i < 3; ++i) {
    double d1 = double(pa->lo[i]) - double(pb->hi[i]);
    double d2 = double(pb->lo[i]) - double(pa->hi[i]);
    double g = std::max({0.0, d1, d2});
    if (g > 0.0) {
      overlapping = false;
      sep2 += g * g;
    }
    else {
      double ov = std::min(double(pa->hi[i]), double(pb->hi[i])) - std::max(double(pa->lo[i]), double(pb->lo[i]));
      min_overlap = std::min(min_overlap, ov);
    }
  }
  double gap_m = overlapping ? 0.0 : std::sqrt(sep2);
  double overlap_m = overlapping ? std::max(0.0, min_overlap) : 0.0;

  Json issues = Json::array();
  if (max_gap >= 0.0 && gap_m > max_gap) {
    add_issue(issues, "parts_gap", part_a + " and " + part_b + " separated by " + std::to_string(r3(gap_m)) + " m");
  }
  if (max_overlap >= 0.0 && overlap_m > max_overlap) {
    add_issue(issues, "parts_overlap", part_a + " and " + part_b + " overlap by " + std::to_string(r3(overlap_m)) + " m");
  }

  out.exit_code = issues.empty() ? 0 : 2;
  out.json = Json{
      {"file", path},
      {"a", part_a},
      {"b", part_b},
      {"gap_m", r3(gap_m)},
      {"overlap_m", r3(overlap_m)},
      {"issues", std::move(issues)},
  };
  return out;
}
catch (const std::exception &ex) {
  CommandOutput err_out{};
  err_out.exit_code = 1;
  err_out.json = Json{{"file", path}, {"error", std::string("malformed input: ") + ex.what()}};
  return err_out;
}

CommandOutput run_density(const std::string &path, double tolerance)
try {
  CommandOutput out{};
  if (!std::isfinite(tolerance) || tolerance <= 0.0) {
    out.exit_code = 80;
    out.json = Json{{"error", "tolerance must be a finite positive number"}, {"file", path}};
    return out;
  }
  ExtractedModel m;
  std::string err;
  if (!extract_model(path, m, true, false, err)) {
    out.exit_code = 1;
    out.json = Json{{"error", err}, {"file", path}};
    return out;
  }

  struct PartDens {
    std::string name;
    double world_area = 0.0;
    double texels_per_m = 0.0;
  };
  std::vector<PartDens> pds;
  double total_area = 0.0;
  for (const auto &part : m.parts) {
    double wa = 0.0, ta = 0.0;
    for (const auto &pg : part.prims) {
      if (!pg.has_base_tex || !pg.has_uv || pg.base_img < 0 || size_t(pg.base_img) >= m.images.size()) continue;
      const auto &im = m.images[size_t(pg.base_img)];
      if (!im.hdr.valid || im.hdr.width <= 0 || im.hdr.height <= 0) continue;
      double tw = double(im.hdr.width), th = double(im.hdr.height);
      const float *p = pg.pos.data();
      const float *uv = pg.uv.data();
      for (size_t i = 0; i + 2 < pg.tris.size(); i += 3) {
        uint32_t i0 = pg.tris[i], i1 = pg.tris[i + 1], i2 = pg.tris[i + 2];
        double e1x = double(p[size_t(i1) * 3]) - double(p[size_t(i0) * 3]);
        double e1y = double(p[size_t(i1) * 3 + 1]) - double(p[size_t(i0) * 3 + 1]);
        double e1z = double(p[size_t(i1) * 3 + 2]) - double(p[size_t(i0) * 3 + 2]);
        double e2x = double(p[size_t(i2) * 3]) - double(p[size_t(i0) * 3]);
        double e2y = double(p[size_t(i2) * 3 + 1]) - double(p[size_t(i0) * 3 + 1]);
        double e2z = double(p[size_t(i2) * 3 + 2]) - double(p[size_t(i0) * 3 + 2]);
        double nx = e1y * e2z - e1z * e2y, ny = e1z * e2x - e1x * e2z, nz = e1x * e2y - e1y * e2x;
        double a3 = 0.5 * std::sqrt(nx * nx + ny * ny + nz * nz);
        double du1 = (double(uv[size_t(i1) * 2]) - double(uv[size_t(i0) * 2])) * tw;
        double dv1 = (double(uv[size_t(i1) * 2 + 1]) - double(uv[size_t(i0) * 2 + 1])) * th;
        double du2 = (double(uv[size_t(i2) * 2]) - double(uv[size_t(i0) * 2])) * tw;
        double dv2 = (double(uv[size_t(i2) * 2 + 1]) - double(uv[size_t(i0) * 2 + 1])) * th;
        double at = 0.5 * std::abs(du1 * dv2 - dv1 * du2);
        if (std::isfinite(a3) && std::isfinite(at)) {
          wa += a3;
          ta += at;
        }
      }
    }
    if (std::isfinite(wa) && std::isfinite(ta) && wa > 1e-9 && ta > 0.0) {
      double dens = std::sqrt(ta / wa);
      if (std::isfinite(dens)) {
        pds.push_back({part.name, wa, dens});
        total_area += wa;
      }
    }
  }

  double median = 0.0;
  if (!pds.empty()) {
    auto sorted = pds;
    std::sort(sorted.begin(), sorted.end(), [](const auto &a, const auto &b) { return a.texels_per_m < b.texels_per_m; });
    double acc = 0.0;
    median = sorted[sorted.size() / 2].texels_per_m;
    for (const auto &pd : sorted) {
      acc += pd.world_area;
      if (acc >= total_area * 0.5) { median = pd.texels_per_m; break; }
    }
  }

  Json issues = Json::array();
  Json arr = Json::array();
  for (const auto &pd : pds) {
    double ratio = (median > 1e-9) ? (pd.texels_per_m / median) : 1.0;
    arr.push_back(Json{{"part", pd.name}, {"texels_per_m", r3(pd.texels_per_m)}, {"ratio", r3(ratio)}, {"area_m2", r3(pd.world_area)}});
    if (pd.world_area >= total_area * 0.05 && (ratio > tolerance || ratio < 1.0 / tolerance)) {
      add_issue(issues, "density_mismatch", pd.name + ": " + std::to_string(r3(pd.texels_per_m)) + " px/m vs model " + std::to_string(r3(median)) + " px/m");
    }
  }

  out.exit_code = issues.empty() ? 0 : 2;
  out.json = Json{{"file", path}, {"median_texels_per_m", r3(median)}, {"parts", std::move(arr)}, {"issues", std::move(issues)}};
  return out;
}
catch (const std::exception &ex) {
  CommandOutput err_out{};
  err_out.exit_code = 1;
  err_out.json = Json{{"file", path}, {"error", std::string("malformed input: ") + ex.what()}};
  return err_out;
}

CommandOutput run_lods(const std::vector<std::string> &paths, double tolerance)
try {
  CommandOutput out{};
  if (paths.size() < 2) {
    out.exit_code = 80;
    out.json = Json{{"error", "lods requires at least 2 files"}};
    return out;
  }
  if (!std::isfinite(tolerance) || tolerance <= 0.0) {
    out.exit_code = 80;
    out.json = Json{{"error", "lods tolerance must be a finite positive number"}};
    return out;
  }
  std::vector<ExtractedModel> ms(paths.size());
  for (size_t i = 0; i < paths.size(); ++i) {
    std::string err;
    if (!extract_model(paths[i], ms[i], true, false, err)) {
      out.exit_code = 1;
      out.json = Json{{"error", err}, {"file", paths[i]}};
      return out;
    }
  }

  /* Collect up to 1024 sampled used finite vertices for fast symmetric Hausdorff approximation. */
  auto sample_pts = [](const ExtractedModel &m, size_t max_pts) {
    std::vector<std::array<float, 3>> all;
    for (const auto &p : m.parts) {
      for (const auto &pg : p.prims) {
        const size_t nv = pg.pos.size() / 3;
        if (nv == 0 || pg.tris.empty()) continue;
        std::vector<uint8_t> used(nv, 0);
        for (uint32_t idx : pg.tris) {
          if (idx < nv) used[idx] = 1;
        }
        size_t step = std::max<size_t>(1, nv / std::max<size_t>(1, max_pts));
        for (size_t i = 0; i < nv; i += step) {
          if (!used[i]) continue;
          float x = pg.pos[i * 3], y = pg.pos[i * 3 + 1], z = pg.pos[i * 3 + 2];
          if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) continue;
          all.push_back({x, y, z});
        }
      }
    }
    if (all.size() > max_pts) {
      std::vector<std::array<float, 3>> sub;
      sub.reserve(max_pts);
      for (size_t i = 0; i < max_pts; ++i) sub.push_back(all[(i * all.size()) / max_pts]);
      return sub;
    }
    return all;
  };
  auto pts0 = sample_pts(ms[0], 1024);

  double diag0 = std::sqrt(std::pow(double(ms[0].hi[0]) - double(ms[0].lo[0]), 2) +
                           std::pow(double(ms[0].hi[1]) - double(ms[0].lo[1]), 2) +
                           std::pow(double(ms[0].hi[2]) - double(ms[0].lo[2]), 2));
  double tol = std::max(tolerance * diag0, 0.01);

  Json issues = Json::array();
  Json levels = Json::array();
  for (size_t i = 0; i < paths.size(); ++i) {
    double haus = 0.0;
    if (i > 0 && !pts0.empty()) {
      auto ptsi = sample_pts(ms[i], 1024);
      auto one_way = [](const std::vector<std::array<float, 3>> &a, const std::vector<std::array<float, 3>> &b) {
        double worst = 0.0;
        for (const auto &p : a) {
          double best = 1e30;
          for (const auto &q : b) {
            double dx = double(p[0]) - double(q[0]);
            double dy = double(p[1]) - double(q[1]);
            double dz = double(p[2]) - double(q[2]);
            double d2 = dx * dx + dy * dy + dz * dz;
            if (d2 < best) best = d2;
          }
          if (best > worst) worst = best;
        }
        return std::sqrt(worst);
      };
      if (!ptsi.empty()) haus = std::max(one_way(pts0, ptsi), one_way(ptsi, pts0));
    }

    levels.push_back(Json{
        {"level", i},
        {"file", paths[i]},
        {"triangles", ms[i].total_tris},
        {"size_m", Json::array({r3(ms[i].hi[0] - ms[i].lo[0]), r3(ms[i].hi[1] - ms[i].lo[1]), r3(ms[i].hi[2] - ms[i].lo[2])})},
        {"hausdorff_m", r3(haus)},
    });
    if (i > 0) {
      if (ms[i].total_tris >= ms[i - 1].total_tris) {
        add_issue(issues, "lod_not_smaller", "LOD" + std::to_string(i) + " (" + std::to_string(ms[i].total_tris) +
                  ") is not smaller than LOD" + std::to_string(i - 1) + " (" + std::to_string(ms[i - 1].total_tris) + ")");
      }
      double max_diff = 0.0;
      for (int r = 0; r < 3; ++r) {
        max_diff = std::max(max_diff, std::abs(double(ms[i].hi[r] - ms[i].lo[r]) - double(ms[0].hi[r] - ms[0].lo[r])));
      }
      if (max_diff > tol) {
        add_issue(issues, "lod_size_changed", "LOD" + std::to_string(i) + " dimensions drift by " + std::to_string(r3(max_diff)) + " m");
      }
      if (haus > tol) {
        add_issue(issues, "lod_surface_drift", "LOD" + std::to_string(i) + " Hausdorff surface drift " +
                  std::to_string(r3(haus)) + " m exceeds " + std::to_string(r3(tol)) + " m");
      }
    }
  }

  out.exit_code = issues.empty() ? 0 : 2;
  out.json = Json{{"levels", std::move(levels)}, {"issues", std::move(issues)}};
  return out;
}
catch (const std::exception &ex) {
  CommandOutput err_out{};
  err_out.exit_code = 1;
  err_out.json = Json{{"error", std::string("lods check failed: ") + ex.what()}};
  return err_out;
}

/* 2D rotated rectangle SAT overlap for scene layout checks. */
struct OBB2D {
  std::string name;
  double cx, cy, hx, hy, ux, uy, vx, vy;
};

static bool obb_overlap(const OBB2D &a, const OBB2D &b)
{
  double axes[4][2] = {{a.ux, a.uy}, {a.vx, a.vy}, {b.ux, b.uy}, {b.vx, b.vy}};
  double dx = b.cx - a.cx, dy = b.cy - a.cy;
  for (int i = 0; i < 4; ++i) {
    double ax = axes[i][0], ay = axes[i][1];
    double dist = std::abs(dx * ax + dy * ay);
    double ra = a.hx * std::abs(a.ux * ax + a.uy * ay) + a.hy * std::abs(a.vx * ax + a.vy * ay);
    double rb = b.hx * std::abs(b.ux * ax + b.uy * ay) + b.hy * std::abs(b.vx * ax + b.vy * ay);
    if (dist >= ra + rb - 1e-4) return false;
  }
  return true;
}

CommandOutput run_scene_check(const std::string &layout_path, const std::string &models_dir)
try {
  CommandOutput out{};
  std::ifstream ifs(path_from_utf8(layout_path));
  if (!ifs) {
    out.exit_code = 1;
    out.json = Json{{"error", "cannot open layout: " + layout_path}};
    return out;
  }
  Json doc;
  try {
    doc = Json::parse(ifs);
  }
  catch (const std::exception &ex) {
    out.exit_code = 1;
    out.json = Json{{"error", std::string("invalid JSON: ") + ex.what()}};
    return out;
  }
  if (!doc.is_object()) {
    out.exit_code = 1;
    out.json = Json{{"error", "layout JSON root must be an object"}};
    return out;
  }

  /* Determine confined models base directory (explicit CLI/MCP models_dir is trusted; layout JSON models_dir is confined). */
  std::string base_anchor = layout_path;
  if (!models_dir.empty()) {
    base_anchor = utf8_from_path(path_from_utf8(models_dir) / "__anchor__");
  }
  else {
    std::string layout_mdir = json_str(doc, "models_dir");
    if (!layout_mdir.empty()) {
      std::string resolved_dir;
      if (resolve_confined_uri(layout_path, layout_mdir, resolved_dir)) {
        base_anchor = utf8_from_path(path_from_utf8(resolved_dir) / "__anchor__");
      }
    }
  }

  struct ModelFootprint {
    bool ok = false;
    double w = 0.0;
    double d = 0.0;
  };
  std::unordered_map<std::string, ModelFootprint> model_cache;
  auto lookup_model_size = [&](const std::string &mfile, double &out_w, double &out_d) -> bool {
    if (mfile.empty()) return false;
    std::string resolved;
    if (!resolve_confined_uri(base_anchor, mfile, resolved)) return false;
    auto it = model_cache.find(resolved);
    if (it == model_cache.end()) {
      ModelFootprint fp{};
      ExtractedModel em;
      std::string merr;
      if (extract_model(resolved, em, true, false, merr) && em.total_tris > 0) {
        double mw = double(em.hi[0]) - double(em.lo[0]);
        double md = double(em.hi[2]) - double(em.lo[2]);
        if (std::isfinite(mw) && std::isfinite(md) && mw > 0.0 && md > 0.0) {
          fp.ok = true;
          fp.w = mw;
          fp.d = md;
        }
      }
      it = model_cache.emplace(resolved, fp).first;
    }
    if (!it->second.ok) return false;
    out_w = it->second.w;
    out_d = it->second.d;
    return true;
  };

  const Json *items = nullptr;
  if (doc.contains("objects") && doc["objects"].is_array()) items = &doc["objects"];
  else if (doc.contains("placements") && doc["placements"].is_array()) items = &doc["placements"];
  else if (doc.contains("items") && doc["items"].is_array()) items = &doc["items"];

  std::vector<OBB2D> objs;
  if (items != nullptr) {
    for (size_t i = 0; i < items->size(); ++i) {
      const auto &o = (*items)[i];
      if (!o.is_object()) continue;

      double w = 0.0, d = 0.0;
      bool has_size = false;
      if (o.contains("size") && o["size"].is_array() && o["size"].size() >= 2 &&
          o["size"][0].is_number() && o["size"][1].is_number())
      {
        w = o["size"][0].get<double>();
        d = o["size"][1].get<double>();
        has_size = (std::isfinite(w) && std::isfinite(d) && w > 0.0 && d > 0.0);
      }
      if (!has_size) {
        std::string mfile = json_str(o, "model");
        if (mfile.empty()) mfile = json_str(o, "file");
        double sc = std::abs(json_f64(o, "scale", 1.0));
        if (sc > 0.0 && lookup_model_size(mfile, w, d)) {
          w *= sc;
          d *= sc;
          has_size = (w > 0.0 && d > 0.0);
        }
      }
      if (!has_size) continue;

      double cx = 0.0, cy = 0.0;
      bool has_pos = false;
      if (o.contains("at") && o["at"].is_array() && o["at"].size() >= 2 &&
          o["at"][0].is_number() && o["at"][1].is_number())
      {
        double x = o["at"][0].get<double>();
        double y = o["at"][1].get<double>();
        if (std::isfinite(x) && std::isfinite(y)) {
          cx = x + w * 0.5;
          cy = y + d * 0.5;
          has_pos = true;
        }
      }
      else if (o.contains("position") && o["position"].is_array() && o["position"].size() >= 3 &&
               o["position"][0].is_number() && o["position"][2].is_number())
      {
        double x = o["position"][0].get<double>();
        double z = o["position"][2].get<double>();
        if (std::isfinite(x) && std::isfinite(z)) {
          cx = x;
          cy = z;
          has_pos = true;
        }
      }
      else if (o.contains("x") && (o.contains("z") || o.contains("y"))) {
        cx = json_f64(o, "x", 0.0);
        cy = o.contains("z") ? json_f64(o, "z", 0.0) : json_f64(o, "y", 0.0);
        has_pos = true;
      }
      if (!has_pos) continue;

      double yaw_deg = o.contains("yaw") ? json_f64(o, "yaw", 0.0) : json_f64(o, "rotation", 0.0);
      double yaw = yaw_deg * 3.14159265358979323846 / 180.0;
      double c = std::cos(yaw), s = std::sin(yaw);
      std::string oname = json_str(o, "name");
      if (oname.empty()) oname = json_str(o, "id");
      if (oname.empty()) oname = "obj_" + std::to_string(i);
      /* Match 3D Y-up rotation (Mat4::from_trs) & diavolo yaw convention: +X -> (cos, -sin), +Z -> (sin, cos). */
      objs.push_back({std::move(oname), cx, cy, w * 0.5, d * 0.5, c, -s, s, c});
    }
  }

  Json issues = Json::array();
  for (size_t i = 0; i < objs.size(); ++i) {
    for (size_t j = i + 1; j < objs.size(); ++j) {
      if (obb_overlap(objs[i], objs[j])) {
        add_issue(issues, "object_overlap", objs[i].name + " overlaps " + objs[j].name);
      }
    }
  }

  if (doc.contains("roads") && doc["roads"].is_array()) {
    for (size_t ri = 0; ri < doc["roads"].size(); ++ri) {
      const auto &road = doc["roads"][ri];
      if (!road.is_object() || !road.contains("path") || !road["path"].is_array()) continue;
      double half_w = json_f64(road, "width", 4.0) * 0.5;
      if (!(half_w > 0.0)) continue;
      const auto &pts = road["path"];
      std::vector<uint8_t> hit_obj(objs.size(), 0);
      for (size_t k = 0; k + 1 < pts.size(); ++k) {
        if (!pts[k].is_array() || pts[k].size() < 2 || !pts[k + 1].is_array() || pts[k + 1].size() < 2) continue;
        if (!pts[k][0].is_number() || !pts[k][1].is_number() ||
            !pts[k + 1][0].is_number() || !pts[k + 1][1].is_number())
        {
          continue;
        }
        double x0 = pts[k][0].get<double>(), y0 = pts[k][1].get<double>();
        double x1 = pts[k + 1][0].get<double>(), y1 = pts[k + 1][1].get<double>();
        if (!std::isfinite(x0) || !std::isfinite(y0) || !std::isfinite(x1) || !std::isfinite(y1)) continue;
        double dx = x1 - x0, dy = y1 - y0;
        double len = std::hypot(dx, dy);
        if (len < 1e-6) continue;
        OBB2D seg{"road", (x0 + x1) * 0.5, (y0 + y1) * 0.5, len * 0.5, half_w, dx / len, dy / len, -dy / len, dx / len};
        for (size_t oi = 0; oi < objs.size(); ++oi) {
          if (!hit_obj[oi] && obb_overlap(objs[oi], seg)) {
            hit_obj[oi] = 1;
            add_issue(issues, "object_on_road", objs[oi].name + " overlaps road");
          }
        }
      }
    }
  }

  out.exit_code = issues.empty() ? 0 : 2;
  out.json = Json{{"file", layout_path}, {"objects", objs.size()}, {"issues", std::move(issues)}};
  return out;
}
catch (const std::exception &ex) {
  CommandOutput err_out{};
  err_out.exit_code = 1;
  err_out.json = Json{{"file", layout_path}, {"error", std::string("scene check failed: ") + ex.what()}};
  return err_out;
}

}  // namespace angelo::lite
