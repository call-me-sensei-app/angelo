/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "angelo_lite_write.hh"

#include <algorithm>
#include <chrono>
#include <climits>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <exception>
#include <filesystem>
#include <fstream>
#include <limits>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#include <meshoptimizer.h>

#include "angelo_lite_decoders.hh"
#include "angelo_lite_image.hh"

namespace angelo::lite {
namespace {

using namespace angelo::gltf;
namespace fs = std::filesystem;

/* -------------------------------------------------------------------- */
/* Non-throwing JSON readers (malformed assets must never throw).         */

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

static int64_t jv_i64(const Json &j, const char *key, int64_t def)
{
  if (!j.is_object()) return def;
  auto it = j.find(key);
  if (it == j.end()) return def;
  if (it->is_number_unsigned()) {
    const uint64_t u = it->get<uint64_t>();
    return (u > uint64_t(INT64_MAX)) ? def : int64_t(u);
  }
  if (it->is_number_integer()) return it->get<int64_t>();
  return def;
}

static std::string jv_str(const Json &j, const char *key, const std::string &def)
{
  if (!j.is_object()) return def;
  auto it = j.find(key);
  if (it == j.end() || !it->is_string()) return def;
  return it->get<std::string>();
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

static Json *jv_obj_mut(Json &j, const char *key)
{
  if (!j.is_object()) return nullptr;
  auto it = j.find(key);
  return (it != j.end() && it->is_object()) ? &*it : nullptr;
}

static Json *jv_arr_mut(Json &j, const char *key)
{
  if (!j.is_object()) return nullptr;
  auto it = j.find(key);
  return (it != j.end() && it->is_array()) ? &*it : nullptr;
}

/* -------------------------------------------------------------------- */
/* UTF-8 safe paths & atomic file output                                 */

static uint64_t file_size_u8(const std::string &path)
{
  std::error_code ec;
  const uintmax_t sz = fs::file_size(path_from_utf8(path), ec);
  return ec ? 0 : uint64_t(sz);
}

static std::string to_lower_ext(const std::string &path)
{
  std::string ext = utf8_from_path(path_from_utf8(path).extension());
  for (char &c : ext) {
    if (c >= 'A' && c <= 'Z') c = char(c - 'A' + 'a');
  }
  return ext;
}

/* Write to a sibling temp file, verify flush/close, then atomically rename over the destination,
 * so a failed write never destroys an existing (possibly the input) file. */
static bool write_bytes_atomic(const fs::path &dst, const void *data, size_t len, std::string &err)
{
  fs::path tmp = dst;
  tmp += ".angelo-tmp-" +
         std::to_string(uint64_t(std::chrono::steady_clock::now().time_since_epoch().count()));
  {
    std::ofstream ofs(tmp, std::ios::binary | std::ios::trunc);
    if (!ofs) {
      err = "cannot open for writing: " + utf8_from_path(tmp);
      return false;
    }
    if (len > 0) ofs.write(static_cast<const char *>(data), std::streamsize(len));
    ofs.flush();
    const bool write_ok = bool(ofs);
    ofs.close();
    if (!write_ok || ofs.fail()) {
      std::error_code rec;
      fs::remove(tmp, rec);
      err = "I/O error writing " + utf8_from_path(dst);
      return false;
    }
  }
  std::error_code ec;
  fs::rename(tmp, dst, ec);
  if (ec) {
    std::error_code rec;
    fs::remove(tmp, rec);
    err = "cannot replace output " + utf8_from_path(dst) + ": " + ec.message();
    return false;
  }
  return true;
}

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
  if (!json_bool(acc, "normalized", false)) return;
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

/* RFC 3986 percent-encoding for a relative file-name URI. */
static std::string uri_encode_filename(const std::string &name)
{
  static const char kHex[] = "0123456789ABCDEF";
  std::string out;
  out.reserve(name.size());
  for (unsigned char c : name) {
    const bool unreserved = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
                            c == '-' || c == '_' || c == '.' || c == '~';
    if (unreserved) {
      out.push_back(char(c));
    }
    else {
      out.push_back('%');
      out.push_back(kHex[c >> 4]);
      out.push_back(kHex[c & 15]);
    }
  }
  return out;
}

static std::string encode_base64(const uint8_t *data, size_t len)
{
  static const char kTab[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  std::string out;
  out.reserve(((len + 2) / 3) * 4);
  for (size_t i = 0; i < len; i += 3) {
    uint32_t v = uint32_t(data[i]) << 16;
    if (i + 1 < len) v |= uint32_t(data[i + 1]) << 8;
    if (i + 2 < len) v |= uint32_t(data[i + 2]);
    out.push_back(kTab[(v >> 18) & 63]);
    out.push_back(kTab[(v >> 12) & 63]);
    out.push_back((i + 1 < len) ? kTab[(v >> 6) & 63] : '=');
    out.push_back((i + 2 < len) ? kTab[v & 63] : '=');
  }
  return out;
}

static std::string mime_from_bytes(const uint8_t *p, size_t n)
{
  const ImageHeaderInfo hi = inspect_image_header(p, n);
  if (hi.format == "png") return "image/png";
  if (hi.format == "jpeg") return "image/jpeg";
  if (hi.format == "webp") return "image/webp";
  if (hi.format == "ktx2") return "image/ktx2";
  return {};
}

/* Writes `.gltf` (+ sibling `.bin` or embedded data URI) or GLB 2.0.
 * buffers[0] is always the packed BIN; `extra_buffers` (data-less meshopt fallback buffers) follow as 1..N. */
static bool write_glb_or_gltf(const std::string &out_path,
                              Json j,
                              const std::vector<uint8_t> &bin_in,
                              bool embed_gltf,
                              const std::vector<Json> &extra_buffers,
                              std::string &err)
{
  const fs::path p = path_from_utf8(out_path);
  if (p.has_parent_path()) {
    std::error_code ec;
    fs::create_directories(p.parent_path(), ec);
  }

  /* buffers[0] must exist (byteLength >= 1) whenever data-less buffers 1..N are kept. */
  std::vector<uint8_t> holder;
  const std::vector<uint8_t> *bin = &bin_in;
  if (bin_in.empty() && !extra_buffers.empty()) {
    holder.assign(4, 0);
    bin = &holder;
  }
  const std::vector<uint8_t> &bin_raw = *bin;

  const std::string ext = to_lower_ext(out_path);
  if (ext == ".gltf") {
    if (!bin_raw.empty()) {
      j["buffers"] = Json::array();
      if (embed_gltf) {
        j["buffers"].push_back({
            {"byteLength", bin_raw.size()},
            {"uri", "data:application/octet-stream;base64," + encode_base64(bin_raw.data(), bin_raw.size())},
        });
      }
      else {
        const std::string bin_name = utf8_from_path(p.stem()) + ".bin";
        const fs::path bin_path = p.parent_path() / path_from_utf8(bin_name);
        if (!write_bytes_atomic(bin_path, bin_raw.data(), bin_raw.size(), err)) {
          return false;
        }
        j["buffers"].push_back({
            {"byteLength", bin_raw.size()},
            {"uri", uri_encode_filename(bin_name)},
        });
      }
      for (const Json &eb : extra_buffers) j["buffers"].push_back(eb);
    }
    else {
      j.erase("buffers");
    }
    const std::string jstr = j.dump(2, ' ', false, Json::error_handler_t::replace);
    return write_bytes_atomic(p, jstr.data(), jstr.size(), err);
  }

  /* Default: GLB 2.0 (single allocation). */
  const size_t bin_pad = (4 - (bin_raw.size() & 3)) & 3;
  const size_t bin_padded = bin_raw.size() + bin_pad;
  if (!bin_raw.empty()) {
    j["buffers"] = Json::array({{{"byteLength", bin_raw.size()}}});
    for (const Json &eb : extra_buffers) j["buffers"].push_back(eb);
  }
  else {
    j.erase("buffers");
  }

  const std::string jstr = j.dump(-1, ' ', false, Json::error_handler_t::replace);
  const size_t jpad = (4 - (jstr.size() & 3)) & 3;
  const size_t jpadded = jstr.size() + jpad;

  const uint64_t total_len = 12ULL + 8ULL + jpadded + (bin_raw.empty() ? 0ULL : (8ULL + bin_padded));
  if (total_len > 0xFFFFFFFFULL) {
    err = "GLB exceeds 4 GiB format limit";
    return false;
  }

  std::vector<uint8_t> glb(size_t(total_len), 0);
  uint8_t *w = glb.data();
  auto put_u32 = [&](uint32_t v) {
    std::memcpy(w, &v, 4);
    w += 4;
  };
  put_u32(0x46546C67U); /* "glTF" */
  put_u32(2U);
  put_u32(uint32_t(total_len));

  put_u32(uint32_t(jpadded));
  put_u32(0x4E4F534AU); /* "JSON" */
  std::memcpy(w, jstr.data(), jstr.size());
  w += jstr.size();
  for (size_t i = 0; i < jpad; ++i) *w++ = 0x20; /* space pad per spec */

  if (!bin_raw.empty()) {
    put_u32(uint32_t(bin_padded));
    put_u32(0x004E4942U); /* "BIN\0" */
    std::memcpy(w, bin_raw.data(), bin_raw.size());
    w += bin_raw.size();
    for (size_t i = 0; i < bin_pad; ++i) *w++ = 0x00;
  }
  return write_bytes_atomic(p, glb.data(), glb.size(), err);
}

/* -------------------------------------------------------------------- */
/* Fresh binary buffer builder                                           */

struct BinBuilder {
  std::vector<uint8_t> data;
  Json buffer_views = Json::array();
  Json accessors = Json::array();

  int add_view(const void *ptr, size_t nbytes, int target = 0, int byte_stride = 0)
  {
    /* Align to 4-byte boundary per glTF 2.0 spec. */
    const size_t pad = (4 - (data.size() & 3)) & 3;
    if (pad > 0) data.insert(data.end(), pad, 0);
    const size_t off = data.size();
    const auto *b = static_cast<const uint8_t *>(ptr);
    if (nbytes > 0) data.insert(data.end(), b, b + nbytes);
    Json bv = {
        {"buffer", 0},
        {"byteOffset", off},
        {"byteLength", nbytes},
    };
    if (byte_stride > 0) bv["byteStride"] = byte_stride;
    if (target != 0) bv["target"] = target;
    const int idx = int(buffer_views.size());
    buffer_views.push_back(std::move(bv));
    return idx;
  }

  int add_accessor_f32(const float *ptr, size_t count, int width, const char *type_str, bool compute_minmax, int target = 34962)
  {
    const int vi = add_view(ptr, count * size_t(width) * sizeof(float), target);
    Json acc = {
        {"bufferView", vi},
        {"componentType", int(COMP_FLOAT)},
        {"count", count},
        {"type", type_str},
    };
    if (compute_minmax && count > 0) {
      std::vector<float> mn(size_t(width), std::numeric_limits<float>::infinity());
      std::vector<float> mx(size_t(width), -std::numeric_limits<float>::infinity());
      for (size_t i = 0; i < count; ++i) {
        for (int k = 0; k < width; ++k) {
          const float v = ptr[i * size_t(width) + size_t(k)];
          if (!std::isfinite(v)) continue;
          mn[size_t(k)] = std::min(mn[size_t(k)], v);
          mx[size_t(k)] = std::max(mx[size_t(k)], v);
        }
      }
      for (int k = 0; k < width; ++k) {
        if (!std::isfinite(mn[size_t(k)])) mn[size_t(k)] = 0.0f;
        if (!std::isfinite(mx[size_t(k)])) mx[size_t(k)] = 0.0f;
      }
      acc["min"] = mn;
      acc["max"] = mx;
    }
    const int idx = int(accessors.size());
    accessors.push_back(std::move(acc));
    return idx;
  }

  int add_accessor_u16x4(const uint16_t *ptr, size_t count, int target = 34962)
  {
    const int vi = add_view(ptr, count * 4 * sizeof(uint16_t), target);
    Json acc = {
        {"bufferView", vi},
        {"componentType", int(COMP_USHORT)},
        {"count", count},
        {"type", "VEC4"},
    };
    const int idx = int(accessors.size());
    accessors.push_back(std::move(acc));
    return idx;
  }

  /* 65535 is never emitted as a u16 index (primitive-restart value on some APIs). */
  int add_accessor_indices(const std::vector<uint32_t> &indices)
  {
    uint32_t max_i = 0;
    for (uint32_t v : indices) max_i = std::max(max_i, v);
    if (max_i <= 65534U) {
      std::vector<uint16_t> u16(indices.size());
      for (size_t i = 0; i < indices.size(); ++i) u16[i] = uint16_t(indices[i]);
      const int vi = add_view(u16.data(), u16.size() * sizeof(uint16_t), 34963);
      Json acc = {
          {"bufferView", vi},
          {"componentType", int(COMP_USHORT)},
          {"count", indices.size()},
          {"type", "SCALAR"},
      };
      const int idx = int(accessors.size());
      accessors.push_back(std::move(acc));
      return idx;
    }
    const int vi = add_view(indices.data(), indices.size() * sizeof(uint32_t), 34963);
    Json acc = {
        {"bufferView", vi},
        {"componentType", int(COMP_UINT)},
        {"count", indices.size()},
        {"type", "SCALAR"},
    };
    const int idx = int(accessors.size());
    accessors.push_back(std::move(acc));
    return idx;
  }
};

/* -------------------------------------------------------------------- */
/* Extension bookkeeping                                                 */

/* Extensions whose accessor/bufferView references are fully understood by the writers below. */
static bool extension_is_known(const std::string &e)
{
  static const char *const kKnown[] = {
      "KHR_draco_mesh_compression",
      "EXT_meshopt_compression",
      "KHR_meshopt_compression",
      "KHR_mesh_quantization",
      "KHR_texture_transform",
      "KHR_texture_basisu",
      "EXT_texture_webp",
      "EXT_texture_avif",
      "MSFT_texture_dds",
      "KHR_lights_punctual",
      "EXT_lights_image_based",
      "KHR_animation_pointer",
      "KHR_xmp_json_ld",
      "KHR_xmp",
      "EXT_mesh_gpu_instancing",
      "KHR_materials_variants",
  };
  if (e.rfind("KHR_materials_", 0) == 0) return true;
  for (const char *k : kKnown) {
    if (e == k) return true;
  }
  return false;
}

static bool first_unknown_extension(const Json &j, std::string &out)
{
  for (const char *key : {"extensionsUsed", "extensionsRequired"}) {
    const Json *arr = jv_arr(j, key);
    if (!arr) continue;
    for (const auto &v : *arr) {
      if (v.is_string() && !extension_is_known(v.get<std::string>())) {
        out = v.get<std::string>();
        return true;
      }
    }
  }
  return false;
}

static void remove_extension_names(Json &j, const std::vector<std::string> &names)
{
  for (const char *key : {"extensionsUsed", "extensionsRequired"}) {
    Json *arr = jv_arr_mut(j, key);
    if (!arr) continue;
    Json kept = Json::array();
    for (const auto &v : *arr) {
      if (!v.is_string()) continue;
      const std::string s = v.get<std::string>();
      if (std::find(names.begin(), names.end(), s) == names.end()) kept.push_back(s);
    }
    if (kept.empty()) j.erase(key);
    else j[key] = std::move(kept);
  }
}

/* True when a vertex/instancing attribute still stores non-float data (needs KHR_mesh_quantization). */
static bool uses_quantized_vertex_data(const Json &j)
{
  const Json *accs = jv_arr(j, "accessors");
  if (!accs) return false;
  auto quantized = [&](const std::string &name, const Json &v) -> bool {
    int a = -1;
    if (!jv_index_value(v, a) || a < 0 || size_t(a) >= accs->size()) return false;
    const bool relevant = name == "POSITION" || name == "NORMAL" || name == "TANGENT" ||
                          name.rfind("TEXCOORD_", 0) == 0 || name == "TRANSLATION" || name == "ROTATION" ||
                          name == "SCALE";
    return relevant && jv_int((*accs)[size_t(a)], "componentType", COMP_FLOAT) != COMP_FLOAT;
  };
  if (const Json *meshes = jv_arr(j, "meshes")) {
    for (const auto &jm : *meshes) {
      const Json *prims = jv_arr(jm, "primitives");
      if (!prims) continue;
      for (const auto &jp : *prims) {
        if (const Json *at = jv_obj(jp, "attributes")) {
          for (auto it = at->begin(); it != at->end(); ++it) {
            if (quantized(it.key(), it.value())) return true;
          }
        }
        if (const Json *tg = jv_arr(jp, "targets")) {
          for (const auto &t : *tg) {
            if (!t.is_object()) continue;
            for (auto it = t.begin(); it != t.end(); ++it) {
              if (quantized(it.key(), it.value())) return true;
            }
          }
        }
      }
    }
  }
  if (const Json *nodes = jv_arr(j, "nodes")) {
    for (const auto &n : *nodes) {
      const Json *exts = jv_obj(n, "extensions");
      const Json *inst = exts ? jv_obj(*exts, "EXT_mesh_gpu_instancing") : nullptr;
      const Json *at = inst ? jv_obj(*inst, "attributes") : nullptr;
      if (!at) continue;
      for (auto it = at->begin(); it != at->end(); ++it) {
        if (quantized(it.key(), it.value())) return true;
      }
    }
  }
  return false;
}

static bool any_texture_uses_extension(const Json &j, const char *ext_name)
{
  const Json *texs = jv_arr(j, "textures");
  if (!texs) return false;
  for (const auto &t : *texs) {
    const Json *exts = jv_obj(t, "extensions");
    if (exts && exts->contains(ext_name)) return true;
  }
  return false;
}

/* Visit every `"bufferView": <index>` reference (accessors, sparse, images, Draco, ...), iteratively. */
template<typename F> static void walk_buffer_view_refs(Json &root, F &&fn)
{
  std::vector<Json *> stack;
  stack.push_back(&root);
  while (!stack.empty()) {
    Json *cur = stack.back();
    stack.pop_back();
    if (cur->is_object()) {
      for (auto it = cur->begin(); it != cur->end(); ++it) {
        const std::string &k = it.key();
        if (cur == &root && (k == "bufferViews" || k == "buffers")) continue;
        if (k == "extras") continue;
        if (k == "bufferView") {
          fn(it.value());
          continue;
        }
        if (it.value().is_structured()) stack.push_back(&it.value());
      }
    }
    else if (cur->is_array()) {
      for (auto &e : *cur) {
        if (e.is_structured()) stack.push_back(&e);
      }
    }
  }
}

static bool range_ok(size_t span, size_t off, size_t count, size_t step, size_t elem)
{
  if (count == 0) return off <= span;
  if (step == 0 || off > span || span - off < elem) return false;
  return (count - 1) <= (span - off - elem) / step;
}

/* -------------------------------------------------------------------- */
/* Scene graph helpers (iterative; every node expanded at most once)      */

static std::vector<int> scene_root_nodes(const Json &j)
{
  std::vector<int> roots;
  const Json *nodes = jv_arr(j, "nodes");
  if (!nodes) return roots;
  const Json *scenes = jv_arr(j, "scenes");
  if (scenes && !scenes->empty()) {
    int sidx = jv_int(j, "scene", 0);
    if (sidx < 0 || size_t(sidx) >= scenes->size()) sidx = 0;
    if (const Json *sn = jv_arr((*scenes)[size_t(sidx)], "nodes")) {
      for (const auto &ni : *sn) {
        int v = -1;
        if (jv_index_value(ni, v) && v >= 0 && size_t(v) < nodes->size()) roots.push_back(v);
      }
    }
    if (!roots.empty()) return roots;
  }
  /* No scene: roots are nodes that are nobody's child. */
  std::vector<uint8_t> is_child(nodes->size(), 0);
  for (const auto &jn : *nodes) {
    if (const Json *ch = jv_arr(jn, "children")) {
      for (const auto &c : *ch) {
        int v = -1;
        if (jv_index_value(c, v) && v >= 0 && size_t(v) < is_child.size()) is_child[size_t(v)] = 1;
      }
    }
  }
  for (size_t i = 0; i < is_child.size(); ++i) {
    if (!is_child[i]) roots.push_back(int(i));
  }
  return roots;
}

static void collect_mesh_instances(const Json &j, std::vector<std::pair<int, Mat4>> &out)
{
  const Json *meshes = jv_arr(j, "meshes");
  if (!meshes) return;
  const Json *nodes = jv_arr(j, "nodes");
  if (!nodes || nodes->empty()) {
    for (size_t i = 0; i < meshes->size(); ++i) out.push_back({int(i), Mat4::identity()});
    return;
  }
  const std::vector<int> roots = scene_root_nodes(j);
  std::vector<uint8_t> visited(nodes->size(), 0);
  std::vector<std::pair<int, Mat4>> stack;
  for (auto it = roots.rbegin(); it != roots.rend(); ++it) stack.push_back({*it, Mat4::identity()});
  while (!stack.empty()) {
    const auto [ni, pm] = stack.back();
    stack.pop_back();
    if (ni < 0 || size_t(ni) >= nodes->size() || visited[size_t(ni)]) continue;
    visited[size_t(ni)] = 1;
    const Json &jn = (*nodes)[size_t(ni)];
    if (!jn.is_object()) continue;
    const Mat4 wm = Mat4::mul(pm, Document::node_local_matrix(jn));
    const int mi = jv_int(jn, "mesh", -1);
    if (mi >= 0) out.push_back({mi, wm});
    if (const Json *ch = jv_arr(jn, "children")) {
      for (auto c = ch->rbegin(); c != ch->rend(); ++c) {
        int v = -1;
        if (jv_index_value(*c, v)) stack.push_back({v, wm});
      }
    }
  }
}

/* -------------------------------------------------------------------- */
/* Structure-preserving repack (convert / fix / shrink)                   */

using ImageOverrides = std::unordered_map<int, std::pair<std::vector<uint8_t>, std::string>>;

/* Packs all data-backed buffers & embeddable images into one BIN while keeping every live bufferView's
 * bytes intact. Data-less buffers (EXT/KHR_meshopt_compression fallbacks) are kept as separate buffers
 * 1..N (returned in `extra_buffers`). When every extension is understood, only bufferViews that are still
 * referenced are copied, so replaced images (shrink) and orphaned bytes do not bloat the output. */
static bool repack_preserving_structure(const Document &doc,
                                        const ImageOverrides *overrides,
                                        Json &out_json,
                                        std::vector<uint8_t> &out_bin,
                                        std::vector<Json> &extra_buffers,
                                        Json &notes,
                                        std::string &err)
{
  out_json = doc.json;
  out_bin.clear();
  extra_buffers.clear();
  if (!out_json.is_object()) {
    err = "glTF root is not an object";
    return false;
  }
  if (!jv_arr(out_json, "bufferViews")) out_json["bufferViews"] = Json::array();
  const Json old_views = out_json["bufferViews"];
  const size_t nviews = old_views.size();

  /* 1. Classify buffers: data-backed (packed into BIN) vs data-less (kept as separate buffers). */
  const Json *jbufs = jv_arr(doc.json, "buffers");
  const size_t nbufs = jbufs ? jbufs->size() : 0;
  std::vector<int> dataless_index(nbufs, -1);
  for (size_t bi = 0; bi < nbufs; ++bi) {
    const bool has_data = bi < doc.buffers.size() && !doc.buffers[bi].empty();
    if (!has_data) {
      Json nb = (*jbufs)[bi].is_object() ? (*jbufs)[bi] : Json::object();
      nb.erase("uri");
      if (jv_i64(nb, "byteLength", 0) < 1) nb["byteLength"] = 1;
      extra_buffers.push_back(std::move(nb));
      dataless_index[bi] = int(extra_buffers.size()); /* buffers[0] is the packed BIN */
    }
  }
  auto buffer_span = [&](int bi, ByteSpan &sp) -> bool {
    if (bi < 0 || size_t(bi) >= nbufs || size_t(bi) >= doc.buffers.size()) return false;
    sp = doc.buffers[size_t(bi)];
    return !sp.empty();
  };
  auto append_aligned = [&](const uint8_t *ptr, size_t n) -> size_t {
    const size_t pad = (4 - (out_bin.size() & 3)) & 3;
    if (pad > 0) out_bin.insert(out_bin.end(), pad, 0);
    const size_t off = out_bin.size();
    if (n > 0) out_bin.insert(out_bin.end(), ptr, ptr + n);
    return off;
  };

  /* 2. Images: overrides & external/data-URI images become pending views (negative sentinel indices). */
  std::vector<std::vector<uint8_t>> pending;
  if (Json *imgs = jv_arr_mut(out_json, "images")) {
    for (size_t ii = 0; ii < imgs->size(); ++ii) {
      Json &ji = (*imgs)[ii];
      if (!ji.is_object()) continue;
      std::vector<uint8_t> bytes;
      std::string mime;
      bool have = false;
      if (overrides != nullptr) {
        auto oit = overrides->find(int(ii));
        if (oit != overrides->end()) {
          bytes = oit->second.first;
          mime = oit->second.second;
          have = true;
        }
      }
      if (!have && ji.contains("uri") && ji["uri"].is_string()) {
        ByteSpan sp{};
        std::vector<uint8_t> scratch;
        std::string m, name;
        if (doc.get_image_bytes(int(ii), sp, scratch, m, name) && !sp.empty()) {
          bytes.assign(sp.data, sp.data + sp.size);
          mime = m;
          have = true;
        }
        else {
          const std::string uri = ji["uri"].get<std::string>();
          notes.push_back("image " + std::to_string(ii) + ": could not read '" +
                          (uri.rfind("data:", 0) == 0 ? std::string("data: URI") : uri) +
                          "'; left as an external URI");
        }
      }
      if (!have || bytes.empty()) continue;
      if (mime.empty()) mime = mime_from_bytes(bytes.data(), bytes.size());
      ji.erase("uri");
      ji["bufferView"] = -2 - int(pending.size());
      if (!mime.empty()) ji["mimeType"] = mime;
      pending.push_back(std::move(bytes));
    }
  }

  /* 3. Choose compaction (only when every extension's references are understood). */
  std::string unknown_ext;
  const bool compact = !first_unknown_extension(doc.json, unknown_ext);
  if (!compact) {
    notes.push_back("extension '" + unknown_ext + "' present: all buffer bytes preserved verbatim (no compaction)");
  }

  std::vector<size_t> base(nbufs, 0);
  if (!compact) {
    for (size_t bi = 0; bi < nbufs; ++bi) {
      if (dataless_index[bi] > 0) continue;
      ByteSpan sp{};
      if (buffer_span(int(bi), sp)) base[bi] = append_aligned(sp.data, sp.size);
    }
  }

  /* Relocate the compressed stream of an EXT/KHR_meshopt_compression bufferView. */
  auto relocate_meshopt = [&](Json &nv, size_t vi) -> bool {
    Json *exts = jv_obj_mut(nv, "extensions");
    if (!exts) return true;
    for (const char *ename : {"EXT_meshopt_compression", "KHR_meshopt_compression"}) {
      Json *mo = jv_obj_mut(*exts, ename);
      if (!mo) continue;
      const int ebi = jv_int(*mo, "buffer", -1);
      const int64_t eoff = jv_i64(*mo, "byteOffset", 0);
      const int64_t elen = jv_i64(*mo, "byteLength", -1);
      const std::string where = "bufferView " + std::to_string(vi) + " " + ename;
      if (ebi < 0 || size_t(ebi) >= nbufs || eoff < 0 || elen < 1) {
        err = where + ": invalid buffer/byteOffset/byteLength";
        return false;
      }
      if (dataless_index[size_t(ebi)] > 0) {
        err = where + ": compressed stream lives in a data-less buffer";
        return false;
      }
      ByteSpan sp{};
      if (!buffer_span(ebi, sp) || uint64_t(eoff) > sp.size || uint64_t(elen) > sp.size - size_t(eoff)) {
        err = where + ": compressed stream out of buffer bounds";
        return false;
      }
      (*mo)["buffer"] = 0;
      (*mo)["byteOffset"] = compact ? append_aligned(sp.data + size_t(eoff), size_t(elen)) :
                                      size_t(base[size_t(ebi)] + size_t(eoff));
    }
    return true;
  };

  /* 4. Rebuild the bufferView table. */
  std::vector<int> view_map(nviews, -1);
  Json new_views = Json::array();
  std::vector<uint8_t> live(nviews, compact ? 0 : 1);
  if (compact) {
    walk_buffer_view_refs(out_json, [&](Json &v) {
      int vi = -1;
      if (jv_index_value(v, vi) && vi >= 0 && size_t(vi) < nviews) live[size_t(vi)] = 1;
    });
  }
  for (size_t vi = 0; vi < nviews; ++vi) {
    if (!live[vi]) continue;
    Json nv = old_views[vi];
    if (nv.is_object()) {
      const int bi = jv_int(nv, "buffer", -1);
      const int64_t off = jv_i64(nv, "byteOffset", 0);
      const int64_t len = jv_i64(nv, "byteLength", -1);
      if (bi >= 0 && size_t(bi) < nbufs && dataless_index[size_t(bi)] > 0) {
        nv["buffer"] = dataless_index[size_t(bi)];
      }
      else if (compact) {
        ByteSpan sp{};
        if (bi < 0 || off < 0 || len < 1 || !buffer_span(bi, sp) || uint64_t(off) > sp.size ||
            uint64_t(len) > sp.size - size_t(off))
        {
          err = "bufferView " + std::to_string(vi) + " is out of its buffer bounds";
          return false;
        }
        nv["buffer"] = 0;
        nv["byteOffset"] = append_aligned(sp.data + size_t(off), size_t(len));
      }
      else if (bi >= 0 && size_t(bi) < nbufs && off >= 0) {
        nv["buffer"] = 0;
        nv["byteOffset"] = size_t(off) + base[size_t(bi)];
      }
      if (!relocate_meshopt(nv, vi)) return false;
    }
    else if (compact) {
      err = "bufferView " + std::to_string(vi) + " is malformed";
      return false;
    }
    view_map[vi] = int(new_views.size());
    new_views.push_back(std::move(nv));
  }

  /* 5. Pending image views. */
  std::vector<int> pending_map(pending.size(), -1);
  for (size_t k = 0; k < pending.size(); ++k) {
    const size_t off = append_aligned(pending[k].data(), pending[k].size());
    pending_map[k] = int(new_views.size());
    new_views.push_back({{"buffer", 0}, {"byteOffset", off}, {"byteLength", pending[k].size()}});
  }

  /* 6. Remap every bufferView reference. */
  walk_buffer_view_refs(out_json, [&](Json &v) {
    int vi = 0;
    if (!jv_index_value(v, vi)) return;
    if (vi <= -2) {
      const size_t k = size_t(-2 - int64_t(vi));
      if (k < pending_map.size()) v = pending_map[k];
      return;
    }
    if (vi >= 0 && size_t(vi) < nviews && view_map[size_t(vi)] >= 0) v = view_map[size_t(vi)];
  });
  if (new_views.empty()) out_json.erase("bufferViews");
  else out_json["bufferViews"] = std::move(new_views);
  return true;
}

/* -------------------------------------------------------------------- */
/* World bounds                                                          */

static bool compute_world_bounds(const Document &doc, double out_min[3], double out_max[3])
{
  for (int k = 0; k < 3; ++k) {
    out_min[k] = std::numeric_limits<double>::infinity();
    out_max[k] = -std::numeric_limits<double>::infinity();
  }
  const Json *meshes = jv_arr(doc.json, "meshes");
  if (!meshes) return false;

  std::vector<std::pair<int, Mat4>> insts;
  collect_mesh_instances(doc.json, insts);

  const auto &hooks = native_decoder_hooks();
  bool any = false;
  std::unordered_map<int, std::vector<float>> mesh_pos_cache;
  for (const auto &[mi, wm] : insts) {
    auto it = mesh_pos_cache.find(mi);
    if (it == mesh_pos_cache.end()) {
      std::vector<float> all_p;
      if (mi >= 0 && size_t(mi) < meshes->size()) {
        const Json *prims = jv_arr((*meshes)[size_t(mi)], "primitives");
        if (prims) {
          for (const auto &jp : *prims) {
            const Json *attrs = jv_obj(jp, "attributes");
            if (!attrs) continue;
            const int pos_acc = jv_int(*attrs, "POSITION", -1);
            if (pos_acc < 0) continue;
            bool got_draco = false;
            const Json *pe = jv_obj(jp, "extensions");
            const Json *dext = pe ? jv_obj(*pe, "KHR_draco_mesh_compression") : nullptr;
            if (dext && hooks.draco_decode) {
              ByteSpan dbv{};
              int ds = 0;
              bool de = false;
              std::string derr;
              if (doc.get_buffer_view(jv_int(*dext, "bufferView", -1), dbv, ds, de, derr)) {
                std::unordered_map<std::string, int> attr_ids;
                if (const Json *da = jv_obj(*dext, "attributes")) {
                  for (auto ait = da->begin(); ait != da->end(); ++ait) {
                    int id = -1;
                    if (jv_index_value(ait.value(), id)) attr_ids[ait.key()] = id;
                  }
                }
                DecodedDracoPrimitive dp;
                if (hooks.draco_decode(dbv.data, dbv.size, attr_ids, dp) && !dp.positions.empty() &&
                    dp.positions.size() % 3 == 0)
                {
                  maybe_normalize_draco_attr(doc.json, *attrs, "POSITION", dp.draco_normalized_mask,
                                             DecodedDracoPrimitive::NORM_POSITION, 3, dp.positions);
                  all_p.insert(all_p.end(), dp.positions.begin(), dp.positions.end());
                  got_draco = true;
                }
              }
            }
            if (!got_draco) {
              std::vector<float> p;
              int w = 0;
              uint32_t cnt = 0;
              std::string aerr;
              if (doc.read_accessor_f32(pos_acc, p, w, cnt, aerr) && w == 3) {
                all_p.insert(all_p.end(), p.begin(), p.end());
              }
            }
          }
        }
      }
      it = mesh_pos_cache.emplace(mi, std::move(all_p)).first;
    }
    const auto &pts = it->second;
    for (size_t i = 0; i + 2 < pts.size(); i += 3) {
      float tp[3];
      wm.transform_point(pts[i], pts[i + 1], pts[i + 2], tp[0], tp[1], tp[2]);
      if (!std::isfinite(tp[0]) || !std::isfinite(tp[1]) || !std::isfinite(tp[2])) continue;
      for (int k = 0; k < 3; ++k) {
        out_min[k] = std::min(out_min[k], double(tp[k]));
        out_max[k] = std::max(out_max[k], double(tp[k]));
      }
      any = true;
    }
  }
  return any;
}

/* -------------------------------------------------------------------- */
/* Geometry rebuild pipeline (weld / optimize)                            */

struct RebuildStats {
  uint64_t verts_before = 0;
  uint64_t verts_after = 0;
  uint64_t tris_before = 0;
  uint64_t tris_after = 0;
  float max_error = 0.0f;
  uint64_t prims_dropped = 0;
  uint64_t morph_prims_not_simplified = 0;
};

struct FloatStream {
  std::string name;
  int width = 0;
  std::vector<float> data;
};

static const char *type_for_width(int w)
{
  switch (w) {
    case 1:
      return "SCALAR";
    case 2:
      return "VEC2";
    case 3:
      return "VEC3";
    default:
      return "VEC4";
  }
}

/* Validated raw copy of an accessor into the new BIN (sparse applied, strides packed). */
struct RawAccessorCopier {
  const Document &doc;
  BinBuilder &bb;
  std::unordered_map<int64_t, int> cache;

  RawAccessorCopier(const Document &d, BinBuilder &b) : doc(d), bb(b) {}

  bool apply_sparse(const Json &sp,
                    size_t count,
                    size_t elem,
                    size_t out_stride,
                    std::vector<uint8_t> &packed,
                    const std::string &where,
                    std::string &err) const
  {
    const int64_t scount = jv_i64(sp, "count", -1);
    const Json *si = jv_obj(sp, "indices");
    const Json *sv = jv_obj(sp, "values");
    if (scount < 1 || uint64_t(scount) > uint64_t(count) || !si || !sv) {
      err = where + ": malformed sparse block";
      return false;
    }
    const int i_comp = jv_int(*si, "componentType", 0);
    const int i_sz = component_byte_size(i_comp);
    if (i_comp != COMP_UBYTE && i_comp != COMP_USHORT && i_comp != COMP_UINT) {
      err = where + ": invalid sparse index componentType";
      return false;
    }
    const int64_t i_off = jv_i64(*si, "byteOffset", 0);
    const int64_t v_off = jv_i64(*sv, "byteOffset", 0);
    if (i_off < 0 || v_off < 0) {
      err = where + ": negative sparse byteOffset";
      return false;
    }
    ByteSpan ib{}, vb{};
    int istride = 0, vstride = 0;
    bool iexp = false, vexp = false;
    std::string berr;
    if (!doc.get_buffer_view(jv_int(*si, "bufferView", -1), ib, istride, iexp, berr) ||
        !doc.get_buffer_view(jv_int(*sv, "bufferView", -1), vb, vstride, vexp, berr))
    {
      err = where + " sparse: " + berr;
      return false;
    }
    const size_t i_step = istride > 0 ? size_t(istride) : size_t(i_sz);
    const size_t v_step = vstride > 0 ? size_t(vstride) : elem;
    if (i_step < size_t(i_sz) || v_step < elem ||
        !range_ok(ib.size, size_t(i_off), size_t(scount), i_step, size_t(i_sz)) ||
        !range_ok(vb.size, size_t(v_off), size_t(scount), v_step, elem))
    {
      err = where + ": sparse data out of bounds";
      return false;
    }
    for (size_t k = 0; k < size_t(scount); ++k) {
      const uint8_t *ip = ib.data + size_t(i_off) + k * i_step;
      uint32_t idx = 0;
      if (i_comp == COMP_UBYTE) idx = *ip;
      else if (i_comp == COMP_USHORT) idx = read_u16_le(ip);
      else idx = read_u32_le(ip);
      if (size_t(idx) >= count) {
        err = where + ": sparse index out of range";
        return false;
      }
      std::memcpy(packed.data() + size_t(idx) * out_stride, vb.data + size_t(v_off) + k * v_step, elem);
    }
    return true;
  }

  /* usage: 0 = generic (animation / skin / instancing), 1 = vertex attribute, 2 = index buffer.
   * Returns the new accessor index, or -1 with `err` set. */
  int copy(int old_acc, int usage, std::string &err)
  {
    const Json *accs = jv_arr(doc.json, "accessors");
    if (!accs || old_acc < 0 || size_t(old_acc) >= accs->size()) {
      err = "accessor index out of range: " + std::to_string(old_acc);
      return -1;
    }
    const int64_t key = int64_t(old_acc) * 4 + usage;
    if (auto it = cache.find(key); it != cache.end()) return it->second;

    const Json &ja = (*accs)[size_t(old_acc)];
    const std::string where = "accessor " + std::to_string(old_acc);
    if (!ja.is_object()) {
      err = where + " is malformed";
      return -1;
    }
    const int comp_type = jv_int(ja, "componentType", 0);
    const int comp_sz = component_byte_size(comp_type);
    const int width = accessor_type_width(jv_str(ja, "type", std::string{}));
    const int64_t count = jv_i64(ja, "count", -1);
    if (comp_sz <= 0 || width <= 0 || count < 1 || count > int64_t(kMaxAccessorCount)) {
      err = where + ": invalid componentType/type/count";
      return -1;
    }
    const size_t elem = size_t(comp_sz) * size_t(width);
    const size_t out_stride = (usage == 1) ? ((elem + 3) & ~size_t(3)) : elem;
    const size_t total = size_t(count) * out_stride;
    if (total > kMaxDecodedBytes) {
      err = where + " exceeds the decoded size cap";
      return -1;
    }
    std::vector<uint8_t> packed(total, 0);

    if (ja.contains("bufferView")) {
      int vi = -1;
      if (!jv_index_value(ja.at("bufferView"), vi)) {
        err = where + ": bufferView is not an integer";
        return -1;
      }
      const int64_t off = jv_i64(ja, "byteOffset", 0);
      if (off < 0) {
        err = where + ": negative byteOffset";
        return -1;
      }
      ByteSpan bv{};
      int stride = 0;
      bool is_exp = false;
      std::string berr;
      if (!doc.get_buffer_view(vi, bv, stride, is_exp, berr)) {
        err = where + ": " + berr;
        return -1;
      }
      if (is_exp && comp_type != COMP_FLOAT) {
        err = where + ": meshopt EXPONENTIAL filter on a non-FLOAT accessor";
        return -1;
      }
      const size_t step = stride > 0 ? size_t(stride) : elem;
      if (step < elem || !range_ok(bv.size, size_t(off), size_t(count), step, elem)) {
        err = where + " reads past its bufferView";
        return -1;
      }
      for (size_t i = 0; i < size_t(count); ++i) {
        std::memcpy(packed.data() + i * out_stride, bv.data + size_t(off) + i * step, elem);
      }
    }
    if (const Json *sp = jv_obj(ja, "sparse")) {
      if (!apply_sparse(*sp, size_t(count), elem, out_stride, packed, where, err)) return -1;
    }

    Json na = ja;
    na.erase("byteOffset");
    na.erase("sparse");
    const int target = (usage == 1) ? 34962 : (usage == 2) ? 34963 : 0;
    na["bufferView"] = bb.add_view(packed.data(), packed.size(), target, (out_stride != elem) ? int(out_stride) : 0);
    const int new_acc = int(bb.accessors.size());
    bb.accessors.push_back(std::move(na));
    cache[key] = new_acc;
    return new_acc;
  }
};

static uint64_t estimate_triangles(const Json &j)
{
  uint64_t t = 0;
  const Json *meshes = jv_arr(j, "meshes");
  const Json *accs = jv_arr(j, "accessors");
  if (!meshes || !accs) return 0;
  for (const auto &jm : *meshes) {
    const Json *prims = jv_arr(jm, "primitives");
    if (!prims) continue;
    for (const auto &jp : *prims) {
      const int mode = jv_int(jp, "mode", 4);
      if (mode < 4 || mode > 6) continue;
      int64_t c = 0;
      const int ii = jv_int(jp, "indices", -1);
      if (ii >= 0 && size_t(ii) < accs->size()) {
        c = jv_i64((*accs)[size_t(ii)], "count", 0);
      }
      else if (const Json *at = jv_obj(jp, "attributes")) {
        const int pi = jv_int(*at, "POSITION", -1);
        if (pi >= 0 && size_t(pi) < accs->size()) c = jv_i64((*accs)[size_t(pi)], "count", 0);
      }
      if (c <= 0) continue;
      t += (mode == 4) ? uint64_t(c) / 3 : (c >= 3 ? uint64_t(c - 2) : 0);
    }
  }
  return t;
}

/* Rebuilds all meshes into a fresh single BIN with optional welding, simplification (meshoptimizer),
 * vertex-cache / overdraw / vertex-fetch optimization, preserving skins, animations, instancing,
 * morph targets, images and materials. */
static bool rebuild_geometry_pipeline(const Document &doc,
                                      bool do_weld,
                                      const OptimizeOptions *opt,
                                      Json &out_json,
                                      std::vector<uint8_t> &out_bin,
                                      RebuildStats &stats,
                                      Json &notes,
                                      std::string &err)
{
  std::string unknown;
  if (first_unknown_extension(doc.json, unknown)) {
    err = "extension '" + unknown +
          "' is not supported by weld/optimize (it may reference accessors or bufferViews); use convert/fix instead";
    return false;
  }
  if (!doc.json.is_object()) {
    err = "glTF root is not an object";
    return false;
  }

  out_json = doc.json;
  BinBuilder bb;
  RawAccessorCopier raw(doc, bb);

  auto remap_acc_field = [&](Json &obj, const char *key, int usage) -> bool {
    if (!obj.is_object() || !obj.contains(key)) return true;
    int old = -1;
    if (!jv_index_value(obj[key], old)) {
      err = std::string("non-integer accessor reference '") + key + "'";
      return false;
    }
    const int n = raw.copy(old, usage, err);
    if (n < 0) return false;
    obj[key] = n;
    return true;
  };
  auto remap_acc_map = [&](Json &obj, int usage, const std::string &where) -> bool {
    if (!obj.is_object()) return true;
    for (auto it = obj.begin(); it != obj.end(); ++it) {
      int old = -1;
      if (!jv_index_value(it.value(), old)) {
        err = where + ": attribute " + it.key() + " is not an accessor index";
        return false;
      }
      const int n = raw.copy(old, usage, err);
      if (n < 0) {
        err = where + ": " + err;
        return false;
      }
      it.value() = n;
    }
    return true;
  };

  /* 1. Skins, animations, and GPU-instancing attributes (verbatim, validated, sparse-applied). */
  if (Json *skins = jv_arr_mut(out_json, "skins")) {
    for (auto &sk : *skins) {
      if (!remap_acc_field(sk, "inverseBindMatrices", 0)) return false;
    }
  }
  if (Json *anims = jv_arr_mut(out_json, "animations")) {
    for (auto &an : *anims) {
      Json *samps = jv_arr_mut(an, "samplers");
      if (!samps) continue;
      for (auto &s : *samps) {
        if (!remap_acc_field(s, "input", 0) || !remap_acc_field(s, "output", 0)) return false;
      }
    }
  }
  if (Json *nodes = jv_arr_mut(out_json, "nodes")) {
    for (size_t ni = 0; ni < nodes->size(); ++ni) {
      Json *exts = jv_obj_mut((*nodes)[ni], "extensions");
      Json *inst = exts ? jv_obj_mut(*exts, "EXT_mesh_gpu_instancing") : nullptr;
      Json *attrs = inst ? jv_obj_mut(*inst, "attributes") : nullptr;
      if (attrs && !remap_acc_map(*attrs, 0, "node " + std::to_string(ni) + " EXT_mesh_gpu_instancing")) return false;
    }
  }

  /* 2. Embed all images into the new buffer. */
  if (Json *imgs = jv_arr_mut(out_json, "images")) {
    for (size_t ii = 0; ii < imgs->size(); ++ii) {
      Json &ji = (*imgs)[ii];
      if (!ji.is_object()) continue;
      ByteSpan sp{};
      std::vector<uint8_t> scratch;
      std::string mime, name;
      if (doc.get_image_bytes(int(ii), sp, scratch, mime, name) && !sp.empty()) {
        const int vi = bb.add_view(sp.data, sp.size, 0);
        ji.erase("uri");
        ji["bufferView"] = vi;
        if (mime.empty()) mime = mime_from_bytes(sp.data, sp.size);
        if (!mime.empty()) ji["mimeType"] = mime;
      }
      else if (ji.contains("bufferView")) {
        err = "image " + std::to_string(ii) + " could not be read from its bufferView";
        return false;
      }
      else if (ji.contains("uri")) {
        notes.push_back("image " + std::to_string(ii) + ": could not read its URI; left as an external reference");
      }
    }
  }

  /* 3. Global simplification ratio. */
  double effective_ratio = 1.0;
  if (opt != nullptr) {
    effective_ratio = std::isfinite(opt->ratio) ? std::clamp(opt->ratio, 0.01, 1.0) : 1.0;
    if (opt->target_tris > 0) {
      const uint64_t total_t = estimate_triangles(doc.json);
      if (total_t > 0) effective_ratio = std::clamp(double(opt->target_tris) / double(total_t), 0.01, 1.0);
    }
  }
  const float max_err = (opt != nullptr && std::isfinite(opt->max_error)) ? std::max(0.0f, opt->max_error) : 0.02f;

  const auto &hooks = native_decoder_hooks();

  /* 4. Every mesh primitive (Draco, meshopt, sparse, quantized). */
  if (Json *meshes = jv_arr_mut(out_json, "meshes")) {
    for (size_t mi = 0; mi < meshes->size(); ++mi) {
      Json &jm = (*meshes)[mi];
      Json *prims = jv_arr_mut(jm, "primitives");
      if (!prims) continue;
      Json kept = Json::array();
      for (size_t pi = 0; pi < prims->size(); ++pi) {
        Json &jp = (*prims)[pi];
        const std::string where = "mesh " + std::to_string(mi) + " primitive " + std::to_string(pi);
        Json *attrs_p = jv_obj_mut(jp, "attributes");
        if (!attrs_p) {
          err = where + ": missing attributes";
          return false;
        }
        const Json attrs = *attrs_p;
        const int mode = jv_int(jp, "mode", 4);
        Json dext;
        bool has_draco = false;
        if (const Json *pe = jv_obj(jp, "extensions")) {
          if (const Json *d = jv_obj(*pe, "KHR_draco_mesh_compression")) {
            dext = *d;
            has_draco = true;
          }
        }

        /* Non-triangle (or POSITION-less) primitive: validated raw copy of everything it references. */
        if ((mode != 4 && mode != 5 && mode != 6) || !attrs.contains("POSITION")) {
          if (has_draco) {
            err = where + ": Draco-compressed non-triangle primitives are not supported";
            return false;
          }
          if (!remap_acc_map(*attrs_p, 1, where)) return false;
          if (!remap_acc_field(jp, "indices", 2)) return false;
          if (Json *tg = jv_arr_mut(jp, "targets")) {
            for (auto &t : *tg) {
              if (!remap_acc_map(t, 1, where + " morph target")) return false;
            }
          }
          kept.push_back(std::move(jp));
          continue;
        }

        std::vector<FloatStream> fstreams;
        std::vector<std::pair<std::string, std::vector<uint16_t>>> jstreams;
        std::vector<uint32_t> indices;
        size_t vcount = 0;

        auto read_plain_attr = [&](const std::string &key, const Json &val, size_t want_count) -> bool {
          int acc_i = -1;
          if (!jv_index_value(val, acc_i)) {
            err = where + ": attribute " + key + " is not an accessor index";
            return false;
          }
          if (key.rfind("JOINTS_", 0) == 0) {
            std::vector<uint16_t> jb;
            uint32_t jc = 0;
            std::string jerr;
            if (!doc.read_accessor_u16x4(acc_i, jb, jc, jerr) || jc != want_count) {
              err = where + ": cannot read " + key + (jerr.empty() ? std::string{} : ": " + jerr);
              return false;
            }
            jstreams.push_back({key, std::move(jb)});
            return true;
          }
          std::vector<float> fb;
          int fw = 0;
          uint32_t fc = 0;
          std::string ferr;
          if (!doc.read_accessor_f32(acc_i, fb, fw, fc, ferr) || fc != want_count || fw < 1 || fw > 4) {
            err = where + ": cannot read " + key + (ferr.empty() ? std::string{} : ": " + ferr);
            return false;
          }
          fstreams.push_back({key, fw, std::move(fb)});
          return true;
        };

        if (has_draco) {
          ByteSpan dbv{};
          int ds = 0;
          bool de = false;
          std::string derr;
          if (!hooks.draco_decode || !doc.get_buffer_view(jv_int(dext, "bufferView", -1), dbv, ds, de, derr)) {
            err = where + ": cannot read Draco payload" + (derr.empty() ? std::string{} : ": " + derr);
            return false;
          }
          std::unordered_map<std::string, int> attr_ids;
          if (const Json *da = jv_obj(dext, "attributes")) {
            for (auto it = da->begin(); it != da->end(); ++it) {
              int id = -1;
              if (jv_index_value(it.value(), id)) attr_ids[it.key()] = id;
            }
          }
          DecodedDracoPrimitive dp;
          if (!hooks.draco_decode(dbv.data, dbv.size, attr_ids, dp) || dp.positions.empty() ||
              dp.positions.size() % 3 != 0)
          {
            err = where + ": Draco decode error: " + dp.error;
            return false;
          }
          vcount = dp.positions.size() / 3;
          maybe_normalize_draco_attr(doc.json, attrs, "POSITION", dp.draco_normalized_mask,
                                     DecodedDracoPrimitive::NORM_POSITION, 3, dp.positions);
          maybe_normalize_draco_attr(doc.json, attrs, "NORMAL", dp.draco_normalized_mask,
                                     DecodedDracoPrimitive::NORM_NORMAL, 3, dp.normals);
          maybe_normalize_draco_attr(doc.json, attrs, "TANGENT", dp.draco_normalized_mask,
                                     DecodedDracoPrimitive::NORM_TANGENT, 4, dp.tangents);
          maybe_normalize_draco_attr(doc.json, attrs, "TEXCOORD_0", dp.draco_normalized_mask,
                                     DecodedDracoPrimitive::NORM_TEXCOORD0, 2, dp.texcoord0);
          maybe_normalize_draco_attr(doc.json, attrs, "TEXCOORD_1", dp.draco_normalized_mask,
                                     DecodedDracoPrimitive::NORM_TEXCOORD1, 2, dp.texcoord1);
          maybe_normalize_draco_attr(doc.json, attrs, "COLOR_0", dp.draco_normalized_mask,
                                     DecodedDracoPrimitive::NORM_COLOR0, 4, dp.color0);
          maybe_normalize_draco_attr(doc.json, attrs, "WEIGHTS_0", dp.draco_normalized_mask,
                                     DecodedDracoPrimitive::NORM_WEIGHTS0, 4, dp.weights0);
          maybe_normalize_draco_attr(doc.json, attrs, "WEIGHTS_1", dp.draco_normalized_mask,
                                     DecodedDracoPrimitive::NORM_WEIGHTS1, 4, dp.weights1);
          std::unordered_set<std::string> have;
          fstreams.push_back({"POSITION", 3, std::move(dp.positions)});
          have.insert("POSITION");
          auto take_f = [&](const char *name, int w, std::vector<float> &src) {
            if (attr_ids.count(name) && !have.count(name) && !src.empty() && src.size() == vcount * size_t(w)) {
              fstreams.push_back({name, w, std::move(src)});
              have.insert(name);
            }
          };
          auto take_j = [&](const char *name, std::vector<uint16_t> &src) {
            if (attr_ids.count(name) && !have.count(name) && src.size() == vcount * 4) {
              jstreams.push_back({name, std::move(src)});
              have.insert(name);
            }
          };
          take_f("NORMAL", 3, dp.normals);
          take_f("TEXCOORD_0", 2, dp.texcoord0);
          take_f("TEXCOORD_1", 2, dp.texcoord1);
          take_f("COLOR_0", 4, dp.color0);
          take_f("WEIGHTS_0", 4, dp.weights0);
          take_f("WEIGHTS_1", 4, dp.weights1);
          take_f("TANGENT", 4, dp.tangents);
          take_j("JOINTS_0", dp.joints0);
          take_j("JOINTS_1", dp.joints1);
          for (auto it = attrs.begin(); it != attrs.end(); ++it) {
            if (have.count(it.key())) continue;
            if (attr_ids.count(it.key())) {
              err = where + ": Draco attribute " + it.key() + " could not be decoded; refusing to drop it";
              return false;
            }
            /* Uncompressed attribute alongside Draco: processed as usual (KHR_draco_mesh_compression). */
            if (!read_plain_attr(it.key(), it.value(), vcount)) return false;
          }
          /* Draco always decodes to a triangle list. */
          expand_primitive_triangles(4, dp.indices, indices);
        }
        else {
          int pacc = -1;
          if (!jv_index_value(attrs.at("POSITION"), pacc)) {
            err = where + ": POSITION is not an accessor index";
            return false;
          }
          std::vector<float> pos;
          int pw = 0;
          uint32_t pcnt = 0;
          std::string perr;
          if (!doc.read_accessor_f32(pacc, pos, pw, pcnt, perr) || pw != 3 || pcnt == 0) {
            err = where + ": cannot read POSITION" + (perr.empty() ? std::string{} : ": " + perr);
            return false;
          }
          vcount = pcnt;
          fstreams.push_back({"POSITION", 3, std::move(pos)});
          for (auto it = attrs.begin(); it != attrs.end(); ++it) {
            if (it.key() == "POSITION") continue;
            if (!read_plain_attr(it.key(), it.value(), vcount)) return false;
          }
          std::vector<uint32_t> raw_idx;
          if (jp.contains("indices")) {
            int ia = -1;
            std::string ierr;
            if (!jv_index_value(jp["indices"], ia) || !doc.read_accessor_u32(ia, raw_idx, ierr)) {
              err = where + ": cannot read indices" + (ierr.empty() ? std::string{} : ": " + ierr);
              return false;
            }
          }
          else {
            raw_idx.resize(vcount);
            for (size_t i = 0; i < vcount; ++i) raw_idx[i] = uint32_t(i);
          }
          expand_primitive_triangles(mode, raw_idx, indices);
        }

        /* Morph targets are always decoded (never left with stale accessor indices). */
        struct MorphTarget {
          std::vector<FloatStream> attrs;
        };
        std::vector<MorphTarget> morphs;
        if (jp.contains("targets") && !jp["targets"].is_array()) {
          err = where + ": targets is not an array";
          return false;
        }
        const Json *tg = jv_arr(jp, "targets");
        const bool has_morphs = tg != nullptr && !tg->empty();
        if (has_morphs) {
          for (size_t ti = 0; ti < tg->size(); ++ti) {
            const Json &jt = (*tg)[ti];
            if (!jt.is_object() || jt.empty()) {
              err = where + ": malformed morph target " + std::to_string(ti);
              return false;
            }
            MorphTarget mt;
            for (auto it = jt.begin(); it != jt.end(); ++it) {
              int acc = -1;
              std::vector<float> fb;
              int fw = 0;
              uint32_t fc = 0;
              std::string ferr;
              if (!jv_index_value(it.value(), acc) || !doc.read_accessor_f32(acc, fb, fw, fc, ferr) ||
                  fc != vcount || fw < 1 || fw > 4)
              {
                err = where + ": cannot read morph target " + std::to_string(ti) + " " + it.key() +
                      (ferr.empty() ? std::string{} : ": " + ferr);
                return false;
              }
              mt.attrs.push_back({it.key(), fw, std::move(fb)});
            }
            morphs.push_back(std::move(mt));
          }
        }

        /* Filter out-of-range triangles defensively. */
        size_t clean_idx = 0;
        for (size_t i = 0; i + 2 < indices.size(); i += 3) {
          if (indices[i] < vcount && indices[i + 1] < vcount && indices[i + 2] < vcount) {
            indices[clean_idx++] = indices[i];
            indices[clean_idx++] = indices[i + 1];
            indices[clean_idx++] = indices[i + 2];
          }
        }
        indices.resize(clean_idx);

        stats.verts_before += vcount;
        stats.tris_before += indices.size() / 3;
        if (indices.empty() || vcount == 0) {
          stats.prims_dropped++;
          notes.push_back(where + ": no valid triangles; primitive dropped");
          continue;
        }

        auto apply_remap = [&](const std::vector<unsigned int> &remap, size_t new_vcount) {
          for (auto &fs_ : fstreams) {
            std::vector<float> dst(new_vcount * size_t(fs_.width));
            meshopt_remapVertexBuffer(dst.data(), fs_.data.data(), vcount, size_t(fs_.width) * sizeof(float), remap.data());
            fs_.data = std::move(dst);
          }
          for (auto &js : jstreams) {
            std::vector<uint16_t> dst(new_vcount * 4);
            meshopt_remapVertexBuffer(dst.data(), js.second.data(), vcount, 4 * sizeof(uint16_t), remap.data());
            js.second = std::move(dst);
          }
          for (auto &mt : morphs) {
            for (auto &ma : mt.attrs) {
              std::vector<float> dst(new_vcount * size_t(ma.width));
              meshopt_remapVertexBuffer(dst.data(), ma.data.data(), vcount, size_t(ma.width) * sizeof(float), remap.data());
              ma.data = std::move(dst);
            }
          }
          std::vector<uint32_t> new_idx(indices.size());
          meshopt_remapIndexBuffer(new_idx.data(), indices.data(), indices.size(), remap.data());
          indices = std::move(new_idx);
          vcount = new_vcount;
        };

        /* Step A: byte-exact multi-stream vertex welding (morph deltas included). */
        if (do_weld) {
          std::vector<meshopt_Stream> streams;
          for (const auto &fs_ : fstreams) {
            streams.push_back({fs_.data.data(), size_t(fs_.width) * sizeof(float), size_t(fs_.width) * sizeof(float)});
          }
          for (const auto &js : jstreams) {
            streams.push_back({js.second.data(), 4 * sizeof(uint16_t), 4 * sizeof(uint16_t)});
          }
          for (const auto &mt : morphs) {
            for (const auto &ma : mt.attrs) {
              streams.push_back({ma.data.data(), size_t(ma.width) * sizeof(float), size_t(ma.width) * sizeof(float)});
            }
          }
          std::vector<unsigned int> remap(vcount);
          const size_t unique_v = meshopt_generateVertexRemapMulti(
              remap.data(), indices.data(), indices.size(), vcount, streams.data(), streams.size());
          if (unique_v > 0 && unique_v <= vcount) apply_remap(remap, unique_v);
        }

        /* Step B: optional simplification (never on morph-target primitives: topology must match targets). */
        if (opt != nullptr && effective_ratio < 0.999) {
          if (has_morphs) {
            stats.morph_prims_not_simplified++;
            notes.push_back(where + ": has morph targets; simplification skipped to keep blend shapes valid");
          }
          else if (indices.size() >= 12 && vcount > 3) {
            const size_t target_idx = std::max<size_t>(3, size_t(double(indices.size() / 3) * effective_ratio) * 3);
            std::vector<unsigned int> simp(indices.size());
            float reached_err = 0.0f;
            const unsigned int sflags = opt->lock_borders ? meshopt_SimplifyLockBorder : 0U;
            size_t out_idx_cnt = 0;
            if (opt->sloppy) {
              out_idx_cnt = meshopt_simplifySloppy(simp.data(), indices.data(), indices.size(), fstreams[0].data.data(),
                                                   vcount, 3 * sizeof(float), target_idx, max_err, &reached_err);
            }
            else {
              out_idx_cnt = meshopt_simplify(simp.data(), indices.data(), indices.size(), fstreams[0].data.data(), vcount,
                                             3 * sizeof(float), target_idx, max_err, sflags, &reached_err);
            }
            if (out_idx_cnt >= 3) {
              simp.resize(out_idx_cnt);
              indices = std::move(simp);
              stats.max_error = std::max(stats.max_error, reached_err);
            }
          }
        }

        /* Step C: vertex cache, overdraw, and vertex fetch (also drops unreferenced vertices). */
        const bool do_cache = (opt != nullptr) ? opt->optimize_cache : true;
        const bool do_overdraw = (opt != nullptr) ? opt->optimize_overdraw : false;
        if (do_cache && indices.size() >= 3 && vcount > 0) {
          meshopt_optimizeVertexCache(indices.data(), indices.data(), indices.size(), vcount);
          if (do_overdraw) {
            meshopt_optimizeOverdraw(indices.data(), indices.data(), indices.size(), fstreams[0].data.data(), vcount,
                                     3 * sizeof(float), 1.05f);
          }
          std::vector<unsigned int> fremap(vcount);
          const size_t compact_v = meshopt_optimizeVertexFetchRemap(fremap.data(), indices.data(), indices.size(), vcount);
          if (compact_v > 0) apply_remap(fremap, compact_v);
        }

        stats.verts_after += vcount;
        stats.tris_after += indices.size() / 3;

        /* Write rebuilt primitive accessors. */
        Json new_attrs = Json::object();
        for (const auto &fs_ : fstreams) {
          new_attrs[fs_.name] = bb.add_accessor_f32(fs_.data.data(), vcount, fs_.width, type_for_width(fs_.width),
                                                    fs_.name == "POSITION");
        }
        for (const auto &js : jstreams) {
          new_attrs[js.first] = bb.add_accessor_u16x4(js.second.data(), vcount);
        }
        jp["attributes"] = std::move(new_attrs);
        jp["indices"] = bb.add_accessor_indices(indices);
        jp["mode"] = 4;
        if (has_morphs) {
          Json new_targets = Json::array();
          for (const auto &mt : morphs) {
            Json jt = Json::object();
            for (const auto &ma : mt.attrs) {
              jt[ma.name] = bb.add_accessor_f32(ma.data.data(), vcount, ma.width, type_for_width(ma.width),
                                                ma.name == "POSITION");
            }
            new_targets.push_back(std::move(jt));
          }
          jp["targets"] = std::move(new_targets);
        }
        if (Json *pe = jv_obj_mut(jp, "extensions")) {
          pe->erase("KHR_draco_mesh_compression");
          if (pe->empty()) jp.erase("extensions");
        }
        kept.push_back(std::move(jp));
      }
      if (kept.empty() && !prims->empty()) {
        err = "mesh " + std::to_string(mi) + " has no valid primitives left";
        return false;
      }
      jm["primitives"] = std::move(kept);
    }
  }

  if (bb.buffer_views.empty()) out_json.erase("bufferViews");
  else out_json["bufferViews"] = std::move(bb.buffer_views);
  if (bb.accessors.empty()) out_json.erase("accessors");
  else out_json["accessors"] = std::move(bb.accessors);
  out_json.erase("buffers");
  remove_extension_names(out_json, {"KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_meshopt_compression"});
  if (!uses_quantized_vertex_data(out_json)) remove_extension_names(out_json, {"KHR_mesh_quantization"});
  out_bin = std::move(bb.data);
  return true;
}

static CommandOutput error_output(int code, const std::string &msg, const char *key, const std::string &val)
{
  CommandOutput res;
  res.exit_code = code;
  res.json = {{"ok", false}, {"error", msg}, {key, val}};
  return res;
}

}  // namespace

/* -------------------------------------------------------------------- */
/* Public commands                                                       */

CommandOutput run_convert(const std::string &in_path, const std::string &out_path, const ConvertOptions &opts)
try {
  CommandOutput res;
  Document doc;
  if (!doc.load(in_path, &native_decoder_hooks())) {
    return error_output(1, doc.error, "file", in_path);
  }

  const uint64_t in_sz = file_size_u8(in_path);
  Json out_json;
  std::vector<uint8_t> out_bin;
  std::vector<Json> extra_buffers;
  Json notes = Json::array();
  std::string err;
  if (!repack_preserving_structure(doc, nullptr, out_json, out_bin, extra_buffers, notes, err)) {
    return error_output(1, err, "file", in_path);
  }
  if (!write_glb_or_gltf(out_path, std::move(out_json), out_bin, opts.embed, extra_buffers, err)) {
    return error_output(1, err, "out", out_path);
  }

  res.exit_code = 0;
  res.json = {
      {"ok", true},
      {"in", in_path},
      {"out", out_path},
      {"bytes_before", in_sz},
      {"bytes_after", file_size_u8(out_path)},
  };
  if (!notes.empty()) res.json["notes"] = notes;
  return res;
}
catch (const std::exception &ex) {
  return error_output(1, std::string("convert failed: ") + ex.what(), "file", in_path);
}

CommandOutput run_fix(const std::string &in_path, const std::string &out_path, const FixOptions &opts)
try {
  CommandOutput res;
  if (opts.origin != "base" && opts.origin != "center" && opts.origin != "none") {
    return error_output(80, "invalid --origin '" + opts.origin + "' (expected base, center, or none)", "file", in_path);
  }
  if (!std::isfinite(opts.scale) || !std::isfinite(opts.target_height) || opts.scale < 0.0 || opts.target_height < 0.0) {
    return error_output(80, "--scale and --height must be finite and >= 0", "file", in_path);
  }

  Document doc;
  if (!doc.load(in_path, &native_decoder_hooks())) {
    return error_output(1, doc.error, "file", in_path);
  }

  double bmin[3], bmax[3];
  if (!compute_world_bounds(doc, bmin, bmax)) {
    return error_output(1, "model contains no measurable geometry", "file", in_path);
  }

  const double size_y = bmax[1] - bmin[1];
  double scale = 1.0;
  if (opts.scale > 0.0) {
    scale = opts.scale;
  }
  else if (opts.target_height > 0.0) {
    if (size_y <= 1e-9) {
      return error_output(1, "cannot scale zero-height model to target height", "file", in_path);
    }
    scale = opts.target_height / size_y;
  }

  double tx = 0.0, ty = 0.0, tz = 0.0;
  if (opts.origin == "base") {
    tx = -0.5 * (bmin[0] + bmax[0]) * scale;
    ty = -bmin[1] * scale;
    tz = -0.5 * (bmin[2] + bmax[2]) * scale;
  }
  else if (opts.origin == "center") {
    tx = -0.5 * (bmin[0] + bmax[0]) * scale;
    ty = -0.5 * (bmin[1] + bmax[1]) * scale;
    tz = -0.5 * (bmin[2] + bmax[2]) * scale;
  }

  Json out_json;
  std::vector<uint8_t> out_bin;
  std::vector<Json> extra_buffers;
  Json notes = Json::array();
  std::string err;
  if (!repack_preserving_structure(doc, nullptr, out_json, out_bin, extra_buffers, notes, err)) {
    return error_output(1, err, "file", in_path);
  }

  /* Wrap the default scene's root nodes under a clean transform root so rigs/skins/animations remain intact. */
  const bool need_xform = (std::fabs(scale - 1.0) > 1e-7 || std::fabs(tx) > 1e-7 || std::fabs(ty) > 1e-7 ||
                           std::fabs(tz) > 1e-7);
  if (need_xform) {
    if (!jv_arr(out_json, "nodes")) {
      out_json["nodes"] = Json::array();
      if (const Json *meshes = jv_arr(out_json, "meshes")) {
        for (size_t i = 0; i < meshes->size(); ++i) out_json["nodes"].push_back({{"mesh", int(i)}});
      }
    }
    const Json *scenes_c = jv_arr(out_json, "scenes");
    if (!scenes_c || scenes_c->empty()) {
      /* Only true roots (nodes nobody parents) may be listed in a scene. */
      Json root_ids = Json::array();
      for (int r : scene_root_nodes(out_json)) root_ids.push_back(r);
      out_json["scenes"] = Json::array({{{"nodes", root_ids}}});
      out_json["scene"] = 0;
    }
    int sidx = jv_int(out_json, "scene", 0);
    if (sidx < 0 || size_t(sidx) >= out_json["scenes"].size()) sidx = 0;
    if (!out_json["scenes"][size_t(sidx)].is_object()) out_json["scenes"][size_t(sidx)] = Json::object();
    Json &sc = out_json["scenes"][size_t(sidx)];
    const Json old_roots = jv_arr(sc, "nodes") ? sc["nodes"] : Json::array();

    /* A node may have only one parent: refuse if another scene shares a root we are about to re-parent. */
    std::unordered_set<int> wrapped;
    for (const auto &r : old_roots) {
      int v = -1;
      if (jv_index_value(r, v)) wrapped.insert(v);
    }
    const Json &scenes = out_json["scenes"];
    for (size_t s = 0; s < scenes.size(); ++s) {
      if (int(s) == sidx) continue;
      if (const Json *sn = jv_arr(scenes[s], "nodes")) {
        for (const auto &r : *sn) {
          int v = -1;
          if (jv_index_value(r, v) && wrapped.count(v)) {
            return error_output(1,
                                "scene " + std::to_string(s) + " shares root node " + std::to_string(v) +
                                    " with the default scene; cannot re-parent it without breaking that scene",
                                "file",
                                in_path);
          }
        }
      }
    }

    const int wrap_idx = int(out_json["nodes"].size());
    Json wrap_node = {
        {"name", "angelo_fix_root"},
        {"translation", {tx, ty, tz}},
        {"scale", {scale, scale, scale}},
    };
    if (!old_roots.empty()) wrap_node["children"] = old_roots;
    out_json["nodes"].push_back(std::move(wrap_node));
    sc["nodes"] = Json::array({wrap_idx});
  }

  if (!write_glb_or_gltf(out_path, std::move(out_json), out_bin, false, extra_buffers, err)) {
    return error_output(1, err, "out", out_path);
  }

  Json verified_bounds = nullptr;
  bool verified_ok = true;
  if (opts.verify) {
    Document vdoc;
    double vmin[3], vmax[3];
    if (vdoc.load(out_path, &native_decoder_hooks()) && compute_world_bounds(vdoc, vmin, vmax)) {
      verified_bounds = {
          {"min", {vmin[0], vmin[1], vmin[2]}},
          {"max", {vmax[0], vmax[1], vmax[2]}},
          {"size", {vmax[0] - vmin[0], vmax[1] - vmin[1], vmax[2] - vmin[2]}},
      };
      const double tol = 1e-3 * std::max(1.0, std::fabs(vmax[1] - vmin[1]));
      if (opts.origin == "base" && std::fabs(vmin[1]) > tol) verified_ok = false;
      if (opts.origin == "center" && std::fabs(0.5 * (vmin[1] + vmax[1])) > tol) verified_ok = false;
      if (opts.target_height > 0.0 && opts.scale <= 0.0 &&
          std::fabs((vmax[1] - vmin[1]) - opts.target_height) > 1e-3 * std::max(1.0, opts.target_height))
      {
        verified_ok = false;
      }
    }
    else {
      verified_ok = false;
    }
  }

  res.exit_code = verified_ok ? 0 : 2;
  res.json = {
      {"ok", verified_ok},
      {"in", in_path},
      {"out", out_path},
      {"origin", opts.origin},
      {"scale_applied", scale},
      {"translation_applied", {tx, ty, tz}},
      {"bounds_before", {{"min", {bmin[0], bmin[1], bmin[2]}}, {"max", {bmax[0], bmax[1], bmax[2]}}}},
      {"bounds_after", verified_bounds},
      {"verified", verified_ok},
  };
  if (!notes.empty()) res.json["notes"] = notes;
  return res;
}
catch (const std::exception &ex) {
  return error_output(1, std::string("fix failed: ") + ex.what(), "file", in_path);
}

static CommandOutput run_rebuild_command(const std::string &in_path,
                                         const std::string &out_path,
                                         const OptimizeOptions &o,
                                         bool is_optimize)
{
  CommandOutput res;
  Document doc;
  if (!doc.load(in_path, &native_decoder_hooks())) {
    return error_output(1, doc.error, "file", in_path);
  }

  const uint64_t in_sz = file_size_u8(in_path);
  Json out_json;
  std::vector<uint8_t> out_bin;
  RebuildStats st;
  Json notes = Json::array();
  std::string err;
  if (!rebuild_geometry_pipeline(doc, true, &o, out_json, out_bin, st, notes, err)) {
    return error_output(1, err, "file", in_path);
  }
  if (!write_glb_or_gltf(out_path, std::move(out_json), out_bin, false, {}, err)) {
    return error_output(1, err, "out", out_path);
  }

  const uint64_t out_sz = file_size_u8(out_path);
  res.exit_code = 0;
  res.json = {
      {"ok", true},
      {"in", in_path},
      {"out", out_path},
      {"verts_before", st.verts_before},
      {"verts_after", st.verts_after},
      {"tris_before", st.tris_before},
      {"tris_after", st.tris_after},
      {"primitives_dropped", st.prims_dropped},
      {"bytes_before", in_sz},
      {"bytes_after", out_sz},
  };
  if (is_optimize) {
    res.json["ratio_requested"] = o.ratio;
    res.json["max_error_reached"] = st.max_error;
    res.json["morph_primitives_not_simplified"] = st.morph_prims_not_simplified;
  }
  else {
    res.json["saved_pct"] = (in_sz > 0) ? (100.0 * (double(in_sz) - double(out_sz)) / double(in_sz)) : 0.0;
  }
  if (!notes.empty()) res.json["notes"] = notes;
  return res;
}

CommandOutput run_weld(const std::string &in_path, const std::string &out_path, const WeldOptions &opts)
try {
  OptimizeOptions o;
  o.ratio = 1.0;
  o.target_tris = 0;
  o.optimize_cache = opts.optimize_cache;
  o.optimize_overdraw = false;
  return run_rebuild_command(in_path, out_path, o, false);
}
catch (const std::exception &ex) {
  return error_output(1, std::string("weld failed: ") + ex.what(), "file", in_path);
}

CommandOutput run_optimize(const std::string &in_path, const std::string &out_path, const OptimizeOptions &opts)
try {
  return run_rebuild_command(in_path, out_path, opts, true);
}
catch (const std::exception &ex) {
  return error_output(1, std::string("optimize failed: ") + ex.what(), "file", in_path);
}

CommandOutput run_shrink(const std::string &in_path, const std::string &out_path, const ShrinkOptions &opts)
try {
  CommandOutput res;
  if (opts.filter != "box" && opts.filter != "bilinear" && opts.filter != "nearest") {
    return error_output(80, "invalid --filter '" + opts.filter + "' (expected box, bilinear, or nearest)", "file", in_path);
  }
  Document doc;
  if (!doc.load(in_path, &native_decoder_hooks())) {
    return error_output(1, doc.error, "file", in_path);
  }

  const uint64_t in_sz = file_size_u8(in_path);
  const int max_tex = std::max(16, opts.max_texture);
  ImageOverrides overrides;
  Json resized_list = Json::array();
  Json skipped_list = Json::array();

  if (const Json *imgs = jv_arr(doc.json, "images")) {
    for (size_t ii = 0; ii < imgs->size(); ++ii) {
      ByteSpan sp{};
      std::vector<uint8_t> scratch;
      std::string mime, name;
      if (!doc.get_image_bytes(int(ii), sp, scratch, mime, name) || sp.empty()) continue;
      const ImageHeaderInfo hi = inspect_image_header(sp.data, sp.size);
      if (hi.format == "ktx2") continue; /* leave GPU-compressed KTX2 intact */
      if (hi.valid && hi.width > 0 && hi.height > 0 && hi.width <= max_tex && hi.height <= max_tex) continue;

      ImageRGBA im;
      std::string ierr;
      if (!decode_image(sp.data, sp.size, im, ierr, 0) || im.empty()) {
        skipped_list.push_back({{"image", int(ii)}, {"name", name}, {"reason", "decode failed: " + ierr}});
        continue;
      }
      if (im.w <= max_tex && im.h <= max_tex) continue;

      int dst_w = im.w, dst_h = im.h;
      if (im.w >= im.h) {
        dst_w = max_tex;
        dst_h = std::max(1, int(std::llround(double(im.h) * double(max_tex) / double(im.w))));
      }
      else {
        dst_h = max_tex;
        dst_w = std::max(1, int(std::llround(double(im.w) * double(max_tex) / double(im.h))));
      }

      const ImageRGBA scaled = resize_image(im, dst_w, dst_h, opts.filter);
      const bool keep_alpha = opts.preserve_alpha && scaled.has_alpha;
      const bool lossy_source = (hi.format == "jpeg" || hi.format == "webp");
      std::vector<uint8_t> enc;
      std::string enc_mime;
      bool encoded = false;
      if (lossy_source && !keep_alpha) {
        encoded = encode_jpeg_bytes(scaled, 90, enc, ierr);
        enc_mime = "image/jpeg";
      }
      if (!encoded) {
        encoded = encode_png_bytes(scaled, enc, ierr, keep_alpha);
        enc_mime = "image/png";
      }
      if (!encoded || enc.empty()) {
        skipped_list.push_back({{"image", int(ii)}, {"name", name}, {"reason", "encode failed: " + ierr}});
        continue;
      }
      if (enc.size() >= sp.size) {
        skipped_list.push_back({
            {"image", int(ii)},
            {"name", name},
            {"reason", "re-encoded image is not smaller than the original"},
            {"from", {im.w, im.h}},
            {"bytes_before", sp.size},
            {"bytes_reencoded", enc.size()},
        });
        continue;
      }

      resized_list.push_back({
          {"image", int(ii)},
          {"name", name},
          {"from", {im.w, im.h}},
          {"to", {dst_w, dst_h}},
          {"has_alpha", scaled.has_alpha},
          {"mime", enc_mime},
          {"bytes_before", sp.size},
          {"bytes_after", enc.size()},
      });
      overrides[int(ii)] = {std::move(enc), enc_mime};
    }
  }

  Json out_json;
  std::vector<uint8_t> out_bin;
  std::vector<Json> extra_buffers;
  Json notes = Json::array();
  std::string err;
  if (!repack_preserving_structure(doc, &overrides, out_json, out_bin, extra_buffers, notes, err)) {
    return error_output(1, err, "file", in_path);
  }

  /* WebP sources re-encoded to PNG/JPEG: point textures at them directly and drop stale EXT_texture_webp. */
  const bool had_webp_ext = any_texture_uses_extension(doc.json, "EXT_texture_webp");
  if (!overrides.empty()) {
    if (Json *texs = jv_arr_mut(out_json, "textures")) {
      for (auto &jt : *texs) {
        Json *exts = jv_obj_mut(jt, "extensions");
        if (!exts) continue;
        const Json *wext = jv_obj(*exts, "EXT_texture_webp");
        if (!wext) continue;
        const int s = jv_int(*wext, "source", -1);
        if (s >= 0 && overrides.count(s)) {
          jt["source"] = s;
          exts->erase("EXT_texture_webp");
          if (exts->empty()) jt.erase("extensions");
        }
      }
    }
  }
  if (had_webp_ext && !any_texture_uses_extension(out_json, "EXT_texture_webp")) {
    remove_extension_names(out_json, {"EXT_texture_webp"});
  }

  if (!write_glb_or_gltf(out_path, std::move(out_json), out_bin, false, extra_buffers, err)) {
    return error_output(1, err, "out", out_path);
  }

  res.exit_code = 0;
  res.json = {
      {"ok", true},
      {"in", in_path},
      {"out", out_path},
      {"max_texture", max_tex},
      {"filter", opts.filter},
      {"textures_resized", resized_list.size()},
      {"resized", resized_list},
      {"skipped", skipped_list},
      {"bytes_before", in_sz},
      {"bytes_after", file_size_u8(out_path)},
  };
  if (!notes.empty()) res.json["notes"] = notes;
  return res;
}
catch (const std::exception &ex) {
  return error_output(1, std::string("shrink failed: ") + ex.what(), "file", in_path);
}

}  // namespace angelo::lite
