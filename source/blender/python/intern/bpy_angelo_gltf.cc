/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Native fast path for `io_scene_gltf2`'s importer. It only imports what it reproduces exactly as the Python
 * importer would (same IDs, names, node trees, collections and selection) and returns False for anything else,
 * before touching `Main`, so Python imports it instead. Every input is untrusted: JSON is read through
 * non-throwing typed accessors, the whole entry runs inside `try`, and IDs created before a late failure are
 * deleted again.
 */

#include <Python.h>

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#ifdef _WIN32
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>
#else
#  include <dlfcn.h>
#endif

#include "BLI_fileops.hh"
#include "BLI_math_vector.hh"
#include "BLI_path_utils.hh"
#include "BLI_span.hh"
#include "BLI_string.hh"
#include "BLI_threads.hh"

#include "BKE_appdir.hh"
#include "BKE_attribute.h"
#include "BKE_attribute.hh"
#include "BKE_collection.hh"
#include "BKE_context.hh"
#include "BKE_image.hh"
#include "BKE_layer.hh"
#include "BKE_library.hh"
#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_material.hh"
#include "BKE_mesh.hh"
#include "BKE_node.hh"
#include "BKE_node_legacy_types.hh"
#include "BKE_node_runtime.hh"
#include "BKE_node_tree_update.hh"
#include "BKE_object.hh"
#include "BKE_scene.hh"

#include "DNA_action_types.h"
#include "DNA_collection_types.h"
#include "DNA_image_types.h"
#include "DNA_layer_types.h"
#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_userdef_types.h"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"

#include "IMB_colormanagement.hh"

#include "MEM_guardedalloc.h"

#include "WM_api.hh"
#include "WM_types.hh"

#include "bpy_angelo_gltf.hh"
#include "bpy_angelo_guard_confine.hh"
#include "bpy_capi_utils.hh"

#include "angelo_gltf_core.hh"

namespace blender {

namespace {

using angelo::gltf::ByteSpan;
using angelo::gltf::DecodedDracoPrimitive;
using angelo::gltf::DecoderHooks;
using angelo::gltf::Document;
using angelo::gltf::Json;

/** Per-mesh caps: keep every count well inside `int` (Blender's mesh sizes). */
constexpr size_t kMaxMeshElements = size_t(INT32_MAX) / 4;
/** Meshopt decoded bytes per bufferView (matches the core's per-view cap). */
constexpr size_t kMaxMeshoptBytes = 1024ULL * 1024ULL * 1024ULL;

/* -------------------------------------------------------------------- */
/** \name Non-throwing JSON accessors
 *
 * nlohmann throws `type_error` from `.value()`/`.get<>()` on a wrong type. A C++ exception must never cross
 * the CPython entry point, so everything here checks types first.
 * \{ */

static const Json *jfind(const Json &obj, const char *key)
{
  if (!obj.is_object()) {
    return nullptr;
  }
  const auto it = obj.find(key);
  return (it == obj.end()) ? nullptr : &(*it);
}

/** Present with a non-null value. */
static bool jpresent(const Json &obj, const char *key)
{
  const Json *v = jfind(obj, key);
  return v != nullptr && !v->is_null();
}

static bool jint(const Json *v, int64_t &r_value)
{
  if (v == nullptr || !v->is_number_integer()) {
    return false;
  }
  r_value = v->get<int64_t>();
  return true;
}

static bool jnum(const Json *v, double &r_value)
{
  if (v == nullptr || !v->is_number()) {
    return false;
  }
  r_value = v->get<double>();
  return std::isfinite(r_value);
}

/** A valid index into an array of `size` elements. */
static bool jindex(const Json *v, const size_t size, int &r_index)
{
  int64_t i = 0;
  if (!jint(v, i) || i < 0 || uint64_t(i) >= uint64_t(size)) {
    return false;
  }
  r_index = int(i);
  return true;
}

/** Optional number: absent/null keeps the default, a non-number fails. */
static bool jopt_num(const Json &obj, const char *key, double &r_value)
{
  const Json *v = jfind(obj, key);
  if (v == nullptr || v->is_null()) {
    return true;
  }
  return jnum(v, r_value);
}

/** Optional numeric array of exactly `n` finite numbers. */
static bool jopt_num_array(const Json &obj, const char *key, const size_t n, float *r_values)
{
  const Json *v = jfind(obj, key);
  if (v == nullptr || v->is_null()) {
    return true;
  }
  if (!v->is_array() || v->size() != n) {
    return false;
  }
  for (size_t i = 0; i < n; i++) {
    double d = 0.0;
    if (!jnum(&(*v)[i], d)) {
      return false;
    }
    r_values[i] = float(d);
  }
  return true;
}

/** Optional string (`name`, `uri`, ...): absent/null gives "", a non-string fails. */
static bool jopt_str(const Json &obj, const char *key, std::string &r_value)
{
  r_value.clear();
  const Json *v = jfind(obj, key);
  if (v == nullptr || v->is_null()) {
    return true;
  }
  if (!v->is_string()) {
    return false;
  }
  r_value = v->get<std::string>();
  return true;
}

static bool jopt_bool(const Json &obj, const char *key, bool &r_value)
{
  const Json *v = jfind(obj, key);
  if (v == nullptr || v->is_null()) {
    return true;
  }
  if (!v->is_boolean()) {
    return false;
  }
  r_value = v->get<bool>();
  return true;
}

/** Size of a top-level array (0 when absent); false when present but not an array. */
static bool jarray_size(const Json &root, const char *key, size_t &r_size)
{
  r_size = 0;
  const Json *v = jfind(root, key);
  if (v == nullptr || v->is_null()) {
    return true;
  }
  if (!v->is_array()) {
    return false;
  }
  r_size = v->size();
  return true;
}

/** An `extensions` object whose keys are all in `allowed` (absent/empty passes). */
static bool extensions_only(const Json &obj, std::initializer_list<std::string_view> allowed)
{
  const Json *ext = jfind(obj, "extensions");
  if (ext == nullptr || ext->is_null()) {
    return true;
  }
  if (!ext->is_object()) {
    return false;
  }
  for (auto it = ext->begin(); it != ext->end(); ++it) {
    if (std::find(allowed.begin(), allowed.end(), std::string_view(it.key())) == allowed.end()) {
      return false;
    }
  }
  return true;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Lazy dynamic bridge loaders for Draco & Meshopt
 * \{ */

#ifdef _WIN32
using LibHandle = HMODULE;
static LibHandle open_lib(const std::string &path)
{
  const int n = MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, nullptr, 0);
  if (n <= 0) {
    return nullptr;
  }
  std::wstring w(size_t(n), L'\0');
  MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, w.data(), n);
  return LoadLibraryExW(
      w.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
}
static void *sym_lib(LibHandle h, const char *name)
{
  return reinterpret_cast<void *>(GetProcAddress(h, name));
}
#else
using LibHandle = void *;
static LibHandle open_lib(const std::string &path)
{
  return dlopen(path.c_str(), RTLD_NOW | RTLD_LOCAL);
}
static void *sym_lib(LibHandle h, const char *name)
{
  return dlsym(h, name);
}
#endif

/** The same locations `io_scene_gltf2/io/com/library.py` looks in, then the bundle-relative ones. */
static std::vector<std::string> bridge_lib_candidates(const char *stem)
{
  std::vector<std::string> out;
#if defined(__APPLE__)
  const std::string fname = std::string("lib") + stem + ".dylib";
#elif defined(_WIN32)
  const std::string fname = std::string(stem) + ".dll";
#else
  const std::string fname = std::string("lib") + stem + ".so";
#endif
  /* System installs place the bridges beside the add-on, under the system-libs path. */
  if (const std::optional<std::string> system_libs = BKE_appdir_resource_path_id(
          BLENDER_RESOURCE_PATH_SYSTEM_LIBS, true))
  {
    out.push_back(*system_libs + SEP_STR "scripts" SEP_STR "addons_core" SEP_STR
                                 "io_scene_gltf2" SEP_STR + fname);
  }
  const std::string dir = BKE_appdir_program_dir();
#if defined(__APPLE__)
  out.push_back(dir + "/../Resources/lib/" + fname);
  out.push_back(dir + "/lib/" + fname);
  out.push_back(dir + "/" + fname);
#elif defined(_WIN32)
  out.push_back(dir + "\\blender.shared\\" + fname);
  out.push_back(dir + "\\" + fname);
#else
  out.push_back(dir + "/lib/" + fname);
  out.push_back(dir + "/" + fname);
#endif
  return out;
}

struct MeshoptBridge {
  bool loaded = false;
  bool attempted = false;
  int (*decodeVertexBuffer)(void *, size_t, size_t, const unsigned char *, size_t) = nullptr;
  int (*decodeIndexBuffer)(void *, size_t, size_t, const unsigned char *, size_t) = nullptr;
  int (*decodeIndexSequence)(void *, size_t, size_t, const unsigned char *, size_t) = nullptr;
  void (*decodeFilterOct)(void *, size_t, size_t) = nullptr;
  void (*decodeFilterQuat)(void *, size_t, size_t) = nullptr;
  void (*decodeFilterExp)(void *, size_t, size_t) = nullptr;
};

static const MeshoptBridge &get_meshopt_bridge()
{
  static std::mutex mu;
  static MeshoptBridge bridge;
  std::scoped_lock lock(mu);
  if (bridge.attempted) {
    return bridge;
  }
  bridge.attempted = true;
  for (const std::string &path : bridge_lib_candidates("bf_intern_meshopt_bridge")) {
    LibHandle h = open_lib(path);
    if (!h) {
      continue;
    }
    MeshoptBridge b;
    b.decodeVertexBuffer = reinterpret_cast<decltype(b.decodeVertexBuffer)>(
        sym_lib(h, "decodeVertexBuffer"));
    b.decodeIndexBuffer = reinterpret_cast<decltype(b.decodeIndexBuffer)>(
        sym_lib(h, "decodeIndexBuffer"));
    b.decodeIndexSequence = reinterpret_cast<decltype(b.decodeIndexSequence)>(
        sym_lib(h, "decodeIndexSequence"));
    b.decodeFilterOct = reinterpret_cast<decltype(b.decodeFilterOct)>(sym_lib(h, "decodeFilterOct"));
    b.decodeFilterQuat = reinterpret_cast<decltype(b.decodeFilterQuat)>(
        sym_lib(h, "decodeFilterQuat"));
    b.decodeFilterExp = reinterpret_cast<decltype(b.decodeFilterExp)>(sym_lib(h, "decodeFilterExp"));
    if (b.decodeVertexBuffer && b.decodeIndexBuffer && b.decodeIndexSequence && b.decodeFilterOct &&
        b.decodeFilterQuat && b.decodeFilterExp)
    {
      b.attempted = true;
      b.loaded = true;
      bridge = b;
      break;
    }
  }
  return bridge;
}

struct DracoBridge {
  bool loaded = false;
  bool attempted = false;
  void *(*decoderCreate)() = nullptr;
  void (*decoderRelease)(void *) = nullptr;
  bool (*decoderDecode)(void *, void *, size_t) = nullptr;
  uint32_t (*decoderGetVertexCount)(void *) = nullptr;
  uint32_t (*decoderGetIndexCount)(void *) = nullptr;
  bool (*decoderReadAttribute)(void *, uint32_t, size_t, char *) = nullptr;
  size_t (*decoderGetAttributeByteLength)(void *, size_t) = nullptr;
  void (*decoderCopyAttribute)(void *, size_t, void *) = nullptr;
  bool (*decoderReadIndices)(void *, size_t) = nullptr;
  size_t (*decoderGetIndicesByteLength)(void *) = nullptr;
  void (*decoderCopyIndices)(void *, void *) = nullptr;
};

static const DracoBridge &get_draco_bridge()
{
  static std::mutex mu;
  static DracoBridge bridge;
  std::scoped_lock lock(mu);
  if (bridge.attempted) {
    return bridge;
  }
  bridge.attempted = true;
  for (const std::string &path : bridge_lib_candidates("bf_intern_draco_bridge")) {
    LibHandle h = open_lib(path);
    if (!h) {
      continue;
    }
    DracoBridge b;
    b.decoderCreate = reinterpret_cast<decltype(b.decoderCreate)>(sym_lib(h, "decoderCreate"));
    b.decoderRelease = reinterpret_cast<decltype(b.decoderRelease)>(sym_lib(h, "decoderRelease"));
    b.decoderDecode = reinterpret_cast<decltype(b.decoderDecode)>(sym_lib(h, "decoderDecode"));
    b.decoderGetVertexCount = reinterpret_cast<decltype(b.decoderGetVertexCount)>(
        sym_lib(h, "decoderGetVertexCount"));
    b.decoderGetIndexCount = reinterpret_cast<decltype(b.decoderGetIndexCount)>(
        sym_lib(h, "decoderGetIndexCount"));
    b.decoderReadAttribute = reinterpret_cast<decltype(b.decoderReadAttribute)>(
        sym_lib(h, "decoderReadAttribute"));
    b.decoderGetAttributeByteLength = reinterpret_cast<decltype(b.decoderGetAttributeByteLength)>(
        sym_lib(h, "decoderGetAttributeByteLength"));
    b.decoderCopyAttribute = reinterpret_cast<decltype(b.decoderCopyAttribute)>(
        sym_lib(h, "decoderCopyAttribute"));
    b.decoderReadIndices = reinterpret_cast<decltype(b.decoderReadIndices)>(
        sym_lib(h, "decoderReadIndices"));
    b.decoderGetIndicesByteLength = reinterpret_cast<decltype(b.decoderGetIndicesByteLength)>(
        sym_lib(h, "decoderGetIndicesByteLength"));
    b.decoderCopyIndices = reinterpret_cast<decltype(b.decoderCopyIndices)>(
        sym_lib(h, "decoderCopyIndices"));
    if (b.decoderCreate && b.decoderRelease && b.decoderDecode && b.decoderGetVertexCount &&
        b.decoderGetIndexCount && b.decoderReadAttribute && b.decoderGetAttributeByteLength &&
        b.decoderCopyAttribute && b.decoderReadIndices && b.decoderGetIndicesByteLength &&
        b.decoderCopyIndices)
    {
      b.attempted = true;
      b.loaded = true;
      bridge = b;
      break;
    }
  }
  return bridge;
}

/**
 * The EXT/KHR_meshopt_compression preconditions meshoptimizer only `assert`s (compiled out in release): a stride
 * or count it does not support makes its decoders write past `count * stride` bytes.
 */
static bool meshopt_params_valid(const size_t count,
                                 const size_t stride,
                                 const std::string_view mode,
                                 const std::string_view filter)
{
  if (stride == 0 || stride > 256 || count > size_t(angelo::gltf::kMaxAccessorCount)) {
    return false;
  }
  if (count > kMaxMeshoptBytes / stride) {
    return false;
  }
  const bool no_filter = filter.empty() || filter == "NONE";
  if (mode == "ATTRIBUTES") {
    if (stride % 4 != 0) {
      return false;
    }
    if (no_filter) {
      return true;
    }
    if (filter == "OCTAHEDRAL") {
      return stride == 4 || stride == 8;
    }
    if (filter == "QUATERNION") {
      return stride == 8;
    }
    if (filter == "EXPONENTIAL") {
      return true; /* `stride % 4 == 0` above. */
    }
    return false; /* Unknown filter (e.g. a newer revision's): never use undecoded bytes. */
  }
  if (mode == "TRIANGLES") {
    return no_filter && count % 3 == 0 && (stride == 2 || stride == 4);
  }
  if (mode == "INDICES") {
    return no_filter && (stride == 2 || stride == 4);
  }
  return false;
}

/** Releases a Draco decoder on every path out of the hook (including exceptions). */
struct DracoDecoderHandle {
  const DracoBridge &bridge;
  void *decoder = nullptr;
  ~DracoDecoderHandle()
  {
    if (decoder != nullptr) {
      bridge.decoderRelease(decoder);
    }
  }
};

static DecoderHooks make_blender_decoder_hooks()
{
  DecoderHooks hooks;
  hooks.meshopt_decode = [](const uint8_t *src,
                            size_t src_len,
                            size_t count,
                            size_t stride,
                            std::string_view mode,
                            std::string_view filter,
                            std::vector<uint8_t> &out,
                            std::string &err) -> bool {
    if (!meshopt_params_valid(count, stride, mode, filter)) {
      err = "meshopt parameters not supported";
      return false;
    }
    const MeshoptBridge &b = get_meshopt_bridge();
    if (!b.loaded) {
      err = "meshopt bridge unavailable";
      return false;
    }
    out.assign(count * stride, 0);
    if (count == 0) {
      return true;
    }
    int rc = -1;
    if (mode == "ATTRIBUTES") {
      rc = b.decodeVertexBuffer(out.data(), count, stride, src, src_len);
    }
    else if (mode == "TRIANGLES") {
      rc = b.decodeIndexBuffer(out.data(), count, stride, src, src_len);
    }
    else if (mode == "INDICES") {
      rc = b.decodeIndexSequence(out.data(), count, stride, src, src_len);
    }
    if (rc != 0) {
      err = "meshopt decode failed";
      return false;
    }
    if (filter == "OCTAHEDRAL") {
      b.decodeFilterOct(out.data(), count, stride);
    }
    else if (filter == "QUATERNION") {
      b.decodeFilterQuat(out.data(), count, stride);
    }
    else if (filter == "EXPONENTIAL") {
      b.decodeFilterExp(out.data(), count, stride);
    }
    return true;
  };

  hooks.draco_decode = [](const uint8_t *src,
                          size_t src_len,
                          const std::unordered_map<std::string, int> &attr_ids,
                          DecodedDracoPrimitive &out) -> bool {
    const DracoBridge &b = get_draco_bridge();
    if (!b.loaded) {
      out.error = "draco bridge unavailable";
      return false;
    }
    DracoDecoderHandle handle{b, b.decoderCreate()};
    if (handle.decoder == nullptr) {
      out.error = "draco decoder unavailable";
      return false;
    }
    void *dec = handle.decoder;
    if (!b.decoderDecode(dec, const_cast<uint8_t *>(src), src_len)) {
      out.error = "draco decode failed";
      return false;
    }
    const uint32_t nv = b.decoderGetVertexCount(dec);
    const uint32_t ni = b.decoderGetIndexCount(dec);
    if (nv == 0 || nv > angelo::gltf::kMaxAccessorCount || ni == 0 || ni % 3 != 0 ||
        ni > angelo::gltf::kMaxAccessorCount)
    {
      out.error = "draco counts not supported";
      return false;
    }
    out.vertex_count = nv;
    if (!b.decoderReadIndices(dec, angelo::gltf::COMP_UINT) ||
        b.decoderGetIndicesByteLength(dec) != size_t(ni) * sizeof(uint32_t))
    {
      out.error = "draco indices failed";
      return false;
    }
    out.indices.resize(ni);
    b.decoderCopyIndices(dec, out.indices.data());

    /* Reads a float attribute of exactly `width` components; absent attributes are fine. */
    auto read_f32_attr =
        [&](const char *name, const char *dtype, const int width, std::vector<float> &dst) -> bool {
      const auto it = attr_ids.find(name);
      if (it == attr_ids.end()) {
        return true;
      }
      if (it->second < 0) {
        return false;
      }
      char dt_buf[8];
      STRNCPY(dt_buf, dtype);
      if (!b.decoderReadAttribute(dec, uint32_t(it->second), angelo::gltf::COMP_FLOAT, dt_buf)) {
        return false;
      }
      const size_t want = size_t(nv) * size_t(width);
      if (b.decoderGetAttributeByteLength(dec, size_t(it->second)) != want * sizeof(float)) {
        return false;
      }
      dst.resize(want);
      b.decoderCopyAttribute(dec, size_t(it->second), dst.data());
      return true;
    };
    if (!read_f32_attr("POSITION", "VEC3", 3, out.positions) || out.positions.empty() ||
        !read_f32_attr("NORMAL", "VEC3", 3, out.normals) ||
        !read_f32_attr("TEXCOORD_0", "VEC2", 2, out.texcoord0) ||
        !read_f32_attr("TEXCOORD_1", "VEC2", 2, out.texcoord1))
    {
      out.error = "draco attribute failed";
      return false;
    }
    out.ok = true;
    return true;
  };
  return hooks;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Import plan (decided entirely before `Main` is touched)
 * \{ */

enum class Shading { Normals, Flat, Smooth };

struct Options {
  bool pack_images = true;
  bool scene_extras = true;
  bool scene_as_collection = true;
  bool webp_texture = false;
  bool select_created = true;
  Shading shading = Shading::Normals;
};

/** `KHR_texture_transform`-free texture reference of a material slot. */
struct TexRef {
  int image = -1;
  bool closest = false;
  int extension = SHD_IMAGE_EXTENSION_REPEAT;
};

struct MaterialPlan {
  std::string name;
  float base_color[4] = {1.0f, 1.0f, 1.0f, 1.0f};
  float metallic = 1.0f;
  float roughness = 1.0f;
  float emissive[3] = {0.0f, 0.0f, 0.0f};
  float emissive_strength = 1.0f;
  float normal_scale = 1.0f;
  bool double_sided = false;
  TexRef base_tex;
  TexRef mr_tex;
  TexRef normal_tex;
};

struct ImagePlan {
  bool is_file = false;
  std::string path;           /* `is_file`: the path the Python importer would load. */
  std::vector<uint8_t> bytes; /* Otherwise: the encoded image (GLB bufferView or `data:` URI). */
  std::string name;
};

struct DecodedMesh {
  std::string name;
  std::vector<float3> verts;
  std::vector<float3> normals; /* `has_normals`: one per vert (zero = automatic, like Python). */
  bool has_normals = false;
  std::vector<int> corner_verts;
  std::vector<std::vector<float2>> uvs;
  std::vector<int> face_slot;
  std::vector<bool> face_sharp;
  std::vector<int> slot_materials; /* glTF material per slot. */
};

struct NodeItem {
  int node = -1;
  int parent = -1;
};

static bool texture_info_ok(const Json &root,
                            const Json *info,
                            const Options &opts,
                            const size_t num_textures,
                            const size_t num_images,
                            TexRef &r_ref)
{
  if (info == nullptr || info->is_null()) {
    return true; /* No texture. */
  }
  if (!info->is_object() || !extensions_only(*info, {})) {
    return false; /* `KHR_texture_transform` etc. need Python's mapping nodes. */
  }
  int tex = -1;
  if (!jindex(jfind(*info, "index"), num_textures, tex)) {
    return false;
  }
  int64_t tex_coord = 0;
  if (jpresent(*info, "texCoord") && (!jint(jfind(*info, "texCoord"), tex_coord) || tex_coord != 0)) {
    return false; /* Python adds a UV Map node. */
  }
  const Json &jt = root["textures"][size_t(tex)];
  if (!jt.is_object() || !extensions_only(jt, {"EXT_texture_webp"})) {
    return false;
  }
  /* Image choice of `texture.py:get_source`. */
  int src = -1;
  int webp_src = -1;
  const bool has_src = jpresent(jt, "source");
  if (has_src && !jindex(jfind(jt, "source"), num_images, src)) {
    return false;
  }
  if (const Json *ext = jfind(jt, "extensions")) {
    if (const Json *webp = jfind(*ext, "EXT_texture_webp")) {
      if (!webp->is_object() || !jindex(jfind(*webp, "source"), num_images, webp_src)) {
        return false;
      }
    }
  }
  if (opts.webp_texture) {
    if (webp_src < 0) {
      return false; /* Python's selection gives no image here (its operator-precedence quirk). */
    }
    r_ref.image = webp_src;
  }
  else {
    r_ref.image = (src >= 0) ? src : webp_src;
  }
  if (r_ref.image < 0) {
    return false;
  }
  /* Sampler: wrap & filter of `texture.py`. */
  if (jpresent(jt, "sampler")) {
    size_t num_samplers = 0;
    int si = -1;
    if (!jarray_size(root, "samplers", num_samplers) ||
        !jindex(jfind(jt, "sampler"), num_samplers, si))
    {
      return false;
    }
    const Json &js = root["samplers"][size_t(si)];
    if (!js.is_object() || !extensions_only(js, {})) {
      return false;
    }
    int64_t wrap_s = 10497, wrap_t = 10497, min_f = -1, mag_f = -1;
    if ((jpresent(js, "wrapS") && !jint(jfind(js, "wrapS"), wrap_s)) ||
        (jpresent(js, "wrapT") && !jint(jfind(js, "wrapT"), wrap_t)) ||
        (jpresent(js, "minFilter") && !jint(jfind(js, "minFilter"), min_f)) ||
        (jpresent(js, "magFilter") && !jint(jfind(js, "magFilter"), mag_f)))
    {
      return false;
    }
    if (wrap_s != wrap_t) {
      return false; /* Python builds per-axis UV math nodes. */
    }
    if (wrap_s == 10497) {
      r_ref.extension = SHD_IMAGE_EXTENSION_REPEAT;
    }
    else if (wrap_s == 33071) {
      r_ref.extension = SHD_IMAGE_EXTENSION_EXTEND;
    }
    else if (wrap_s == 33648) {
      r_ref.extension = SHD_IMAGE_EXTENSION_MIRROR;
    }
    else {
      return false;
    }
    if (min_f == 9984 || min_f == 9986) {
      min_f = 9728;
    }
    else if (min_f == 9985 || min_f == 9987) {
      min_f = 9729;
    }
    r_ref.closest = (min_f == 9728 && mag_f == 9728) || (min_f == 9728 && mag_f == -1) ||
                    (min_f == -1 && mag_f == 9728);
  }
  return true;
}

/** Python's `base_color`/`metallic_roughness`/`normal`/`emission` for the subset reproduced exactly. */
static bool material_plan(const Json &root,
                          const int mat_idx,
                          const Options &opts,
                          const size_t num_textures,
                          const size_t num_images,
                          MaterialPlan &r_plan)
{
  const Json &jm = root["materials"][size_t(mat_idx)];
  if (!jm.is_object() || jpresent(jm, "extras") ||
      !extensions_only(jm, {"KHR_materials_emissive_strength"}))
  {
    return false;
  }
  if (!jopt_str(jm, "name", r_plan.name)) {
    return false;
  }
  if (r_plan.name.empty()) {
    r_plan.name = "Material_" + std::to_string(mat_idx);
  }
  std::string alpha_mode;
  if (!jopt_str(jm, "alphaMode", alpha_mode) || (!alpha_mode.empty() && alpha_mode != "OPAQUE")) {
    return false; /* MASK clip / BLEND render method & alpha factor nodes: Python. */
  }
  if (jpresent(jm, "occlusionTexture") || jpresent(jm, "emissiveTexture")) {
    return false; /* glTF Settings group / emissive factor x texture: Python. */
  }
  if (!jopt_bool(jm, "doubleSided", r_plan.double_sided) ||
      !jopt_num_array(jm, "emissiveFactor", 3, r_plan.emissive))
  {
    return false;
  }
  if (const Json *ext = jfind(jm, "extensions")) {
    if (const Json *es = jfind(*ext, "KHR_materials_emissive_strength")) {
      double s = 1.0;
      if (!es->is_object() || !jopt_num(*es, "emissiveStrength", s)) {
        return false;
      }
      r_plan.emissive_strength = float(s);
    }
  }
  if (const Json *pbr = jfind(jm, "pbrMetallicRoughness")) {
    if (!pbr->is_null()) {
      if (!pbr->is_object() || jpresent(*pbr, "extras") || !extensions_only(*pbr, {})) {
        return false;
      }
      double metallic = 1.0, roughness = 1.0;
      if (!jopt_num_array(*pbr, "baseColorFactor", 4, r_plan.base_color) ||
          !jopt_num(*pbr, "metallicFactor", metallic) || !jopt_num(*pbr, "roughnessFactor", roughness))
      {
        return false;
      }
      r_plan.metallic = float(metallic);
      r_plan.roughness = float(roughness);
      if (!texture_info_ok(root, jfind(*pbr, "baseColorTexture"), opts, num_textures, num_images, r_plan.base_tex) ||
          !texture_info_ok(root,
                           jfind(*pbr, "metallicRoughnessTexture"),
                           opts,
                           num_textures,
                           num_images,
                           r_plan.mr_tex))
      {
        return false;
      }
      /* A factor with a texture needs Python's multiply nodes. */
      if (r_plan.base_tex.image >= 0 &&
          (r_plan.base_color[0] != 1.0f || r_plan.base_color[1] != 1.0f || r_plan.base_color[2] != 1.0f))
      {
        return false;
      }
      if (r_plan.mr_tex.image >= 0 && (r_plan.metallic != 1.0f || r_plan.roughness != 1.0f)) {
        return false;
      }
    }
  }
  if (const Json *nt = jfind(jm, "normalTexture")) {
    if (!nt->is_null()) {
      if (!texture_info_ok(root, nt, opts, num_textures, num_images, r_plan.normal_tex)) {
        return false;
      }
      double scale = 1.0;
      if (!jopt_num(*nt, "scale", scale)) {
        return false;
      }
      r_plan.normal_scale = float(scale);
    }
  }
  return true;
}

/** File-name part of a path (either separator). */
static std::string path_basename(const std::string &path)
{
  const size_t slash = path.find_last_of("/\\");
  return (slash == std::string::npos) ? path : path.substr(slash + 1);
}

static bool ends_with_ci(const std::string &s, const char *suffix)
{
  const size_t n = std::strlen(suffix);
  if (s.size() < n) {
    return false;
  }
  for (size_t i = 0; i < n; i++) {
    if (std::tolower(static_cast<unsigned char>(s[s.size() - n + i])) !=
        std::tolower(static_cast<unsigned char>(suffix[i])))
    {
      return false;
    }
  }
  return true;
}

/** Resolves an image exactly as `image.py` would load it; false when Python must handle it. */
static bool image_plan(const Main *bmain, const Document &doc, const int img_idx, ImagePlan &r_plan)
{
  const Json &ji = doc.json["images"][size_t(img_idx)];
  if (!ji.is_object() || !extensions_only(ji, {})) {
    return false;
  }
  std::string gltf_name, uri, mime;
  if (!jopt_str(ji, "name", gltf_name) || !jopt_str(ji, "uri", uri) || !jopt_str(ji, "mimeType", mime)) {
    return false;
  }
  if (mime == "image/ktx2" || ends_with_ci(uri, ".ktx2")) {
    return false; /* KTX loader: Python. */
  }
  if (!uri.empty() && uri.rfind("data:", 0) != 0) {
    /* External file: must stay inside the model's folder (else Python loads it or makes its placeholder). */
    std::string confined;
    if (!angelo::gltf::resolve_confined_uri(doc.filepath, uri, confined) ||
        confined.size() >= FILE_MAX || !BLI_is_file(confined.c_str()))
    {
      return false;
    }
    char path[FILE_MAX];
    STRNCPY(path, confined.c_str());
    if (BKE_main_blendfile_path(bmain)[0] != '\0' && (U.flag & USER_RELPATHS)) {
      BLI_path_rel(path, BKE_main_blendfile_path(bmain));
    }
    std::string rel = angelo::gltf::url_unquote(uri);
    r_plan.is_file = true;
    r_plan.path = path;
    r_plan.name = gltf_name.empty() ? path_basename(rel) : gltf_name;
    return true;
  }
  ByteSpan span{};
  std::vector<uint8_t> scratch;
  std::string out_mime, out_name;
  if (!doc.get_image_bytes(img_idx, span, scratch, out_mime, out_name) || span.empty() ||
      span.size > 256ULL * 1024ULL * 1024ULL)
  {
    return false;
  }
  r_plan.bytes.assign(span.data, span.data + span.size);
  r_plan.name = gltf_name.empty() ? ("Image_" + std::to_string(img_idx)) : gltf_name;
  return true;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Mesh decoding (CPU only)
 * \{ */

static float3 gltf_to_blender(const float *p, const float scale)
{
  return float3(p[0] * scale, -p[2] * scale, p[1] * scale);
}

/** A float accessor of `width` components with at least `min_count` elements (nullptr: unreadable). */
static const float *read_floats(const Document &doc,
                                const int acc,
                                const int width,
                                const uint32_t min_count,
                                std::vector<float> &buf)
{
  uint32_t count = 0;
  const float *ptr = doc.try_view_f32_tight(acc, width, count);
  if (ptr == nullptr) {
    int w = 0;
    std::string err;
    if (!doc.read_accessor_f32(acc, buf, w, count, err) || w != width) {
      return nullptr;
    }
    ptr = buf.data();
  }
  return (count >= min_count) ? ptr : nullptr;
}

/**
 * Mirror of Angelo's `draco_compression_extension.py:check_header`: inspect the Draco 2.2 stream
 * header BEFORE invoking the native decoder so a tiny stream cannot allocate millions of faces or
 * exceed what its glTF accessors declare.
 */
static bool draco_read_varint(const uint8_t *data, size_t size, size_t &at, uint64_t &r_value)
{
  uint64_t value = 0;
  unsigned shift = 0;
  while (true) {
    if (at >= size || shift > 28) {
      return false;
    }
    const uint8_t byte = data[at++];
    value |= uint64_t(byte & 0x7FU) << shift;
    if ((byte & 0x80U) == 0) {
      r_value = value;
      return true;
    }
    shift += 7;
  }
}

static bool draco_check_header(const uint8_t *data,
                               const size_t size,
                               const uint64_t index_count,
                               const uint64_t vertex_count,
                               uint64_t &r_point_limit)
{
  constexpr uint64_t kMaxDracoFaces = 16'000'000ULL;
  if (size < 12 || std::memcmp(data, "DRACO", 5) != 0 || data[5] != 2 || data[6] != 2) {
    return false;
  }
  const uint8_t encoder_type = data[7];
  const uint8_t method = data[8];
  const uint16_t flags = uint16_t(data[9]) | (uint16_t(data[10]) << 8);
  if (encoder_type != 1 || (flags & 0x8000U) != 0) {
    return false;
  }
  uint64_t faces = 0;
  uint64_t vertices = 0;
  if (method == 0) {
    size_t at = 11;
    if (!draco_read_varint(data, size, at, faces) || !draco_read_varint(data, size, at, vertices)) {
      return false;
    }
  }
  else if (method == 1) {
    size_t at = 12; /* After traversal type byte. */
    if (!draco_read_varint(data, size, at, vertices) || !draco_read_varint(data, size, at, faces)) {
      return false;
    }
  }
  else {
    return false;
  }
  const uint64_t limit = std::max<uint64_t>(vertex_count, faces * uint64_t(3));
  if (faces > kMaxDracoFaces || faces * uint64_t(3) > index_count || vertices > limit) {
    return false;
  }
  r_point_limit = limit;
  return true;
}

static bool decode_mesh(const Document &doc,
                        const DecoderHooks &hooks,
                        const int mesh_idx,
                        const float unit_scale,
                        const Shading shading,
                        DecodedMesh &out)
{
  const Json &jm = doc.json["meshes"][size_t(mesh_idx)];
  const Json &prims = jm["primitives"];
  const size_t num_accessors = doc.json.contains("accessors") && doc.json["accessors"].is_array() ?
                                   doc.json["accessors"].size() :
                                   0;

  if (!jopt_str(jm, "name", out.name)) {
    return false;
  }
  if (out.name.empty()) {
    out.name = "Mesh_" + std::to_string(mesh_idx);
  }

  int num_uvs = 0;
  for (const Json &jp : prims) {
    const Json &attrs = jp["attributes"];
    if (shading == Shading::Normals && attrs.contains("NORMAL")) {
      out.has_normals = true;
    }
    int u = 0;
    while (u < 8 && attrs.contains("TEXCOORD_" + std::to_string(u))) {
      u++;
    }
    num_uvs = std::max(num_uvs, u);
  }
  out.uvs.resize(size_t(num_uvs));
  std::unordered_map<int, int> mat_slot;

  for (const Json &jp : prims) {
    const Json &attrs = jp["attributes"];
    const bool prim_has_normal = attrs.contains("NORMAL");

    /* Material slot (also for primitives without faces, like `manage_materials`). */
    int slot = 0;
    int pmat = -1;
    if (jpresent(jp, "material")) {
      int64_t m = -1;
      jint(jfind(jp, "material"), m); /* Validated by the gate. */
      pmat = int(m);
      const auto it = mat_slot.find(pmat);
      if (it == mat_slot.end()) {
        slot = int(out.slot_materials.size());
        out.slot_materials.push_back(pmat);
        mat_slot.emplace(pmat, slot);
      }
      else {
        slot = it->second;
      }
    }

    /* Positions, normals, UVs & indices: Draco or plain accessors. */
    DecodedDracoPrimitive draco;
    const Json *dext = nullptr;
    if (const Json *ext = jfind(jp, "extensions")) {
      dext = jfind(*ext, "KHR_draco_mesh_compression");
    }
    const float *pos = nullptr;
    uint32_t pos_count = 0;
    std::vector<float> pos_buf, nrm_buf;
    std::vector<uint32_t> indices;
    const float *nrm = nullptr;
    std::vector<std::vector<float>> uv_bufs(static_cast<size_t>(num_uvs));
    std::vector<const float *> uv_ptrs(size_t(num_uvs), nullptr);

    if (dext != nullptr) {
      int dvi = -1;
      int64_t v = -1;
      jint(jfind(*dext, "bufferView"), v);
      dvi = int(v);
      ByteSpan dbv{};
      int dstride = 0;
      bool dexp = false;
      std::string err;
      if (!doc.get_buffer_view(dvi, dbv, dstride, dexp, err) || dbv.empty()) {
        return false;
      }
      int idx_acc = -1, pos_acc = -1;
      int64_t decl_index_count = 0, decl_vertex_count = 0;
      if (!jindex(jfind(jp, "indices"), num_accessors, idx_acc) ||
          !jindex(jfind(attrs, "POSITION"), num_accessors, pos_acc) ||
          !jint(jfind(doc.json["accessors"][size_t(idx_acc)], "count"), decl_index_count) ||
          !jint(jfind(doc.json["accessors"][size_t(pos_acc)], "count"), decl_vertex_count) ||
          decl_index_count < 0 || decl_vertex_count < 0)
      {
        return false;
      }
      uint64_t point_limit = 0;
      if (!draco_check_header(dbv.data,
                              dbv.size,
                              uint64_t(decl_index_count),
                              uint64_t(decl_vertex_count),
                              point_limit))
      {
        return false;
      }
      std::unordered_map<std::string, int> attr_ids;
      const Json &da = (*dext)["attributes"];
      for (auto it = da.begin(); it != da.end(); ++it) {
        int64_t id = -1;
        jint(&it.value(), id);
        attr_ids[it.key()] = int(id);
      }
      if (!hooks.draco_decode || !hooks.draco_decode(dbv.data, dbv.size, attr_ids, draco) || !draco.ok) {
        return false;
      }
      if (uint64_t(draco.indices.size()) > uint64_t(decl_index_count) ||
          uint64_t(draco.vertex_count) > point_limit)
      {
        return false;
      }
      pos = draco.positions.data();
      pos_count = draco.vertex_count;
      indices = std::move(draco.indices);
      if (prim_has_normal) {
        if (draco.normals.size() != size_t(pos_count) * 3) {
          return false;
        }
        nrm = draco.normals.data();
      }
      for (int u = 0; u < num_uvs; u++) {
        if (!attrs.contains("TEXCOORD_" + std::to_string(u))) {
          continue;
        }
        const std::vector<float> &t = (u == 0) ? draco.texcoord0 : draco.texcoord1;
        if (u > 1 || t.size() != size_t(pos_count) * 2) {
          return false;
        }
        uv_ptrs[size_t(u)] = t.data();
      }
    }
    else {
      int pos_acc = -1;
      jindex(jfind(attrs, "POSITION"), num_accessors, pos_acc);
      {
        std::string err;
        uint32_t count = 0;
        pos = doc.try_view_f32_tight(pos_acc, 3, count);
        if (pos == nullptr) {
          int w = 0;
          if (!doc.read_accessor_f32(pos_acc, pos_buf, w, count, err) || w != 3) {
            return false;
          }
          pos = pos_buf.data();
        }
        pos_count = count;
      }
      if (jpresent(jp, "indices")) {
        int idx_acc = -1;
        std::string err;
        if (!jindex(jfind(jp, "indices"), num_accessors, idx_acc) ||
            !doc.read_accessor_u32(idx_acc, indices, err))
        {
          return false;
        }
      }
      else {
        indices.resize(pos_count);
        for (uint32_t i = 0; i < pos_count; i++) {
          indices[i] = i;
        }
      }
      if (prim_has_normal && shading == Shading::Normals) {
        int nacc = -1;
        if (!jindex(jfind(attrs, "NORMAL"), num_accessors, nacc) ||
            (nrm = read_floats(doc, nacc, 3, pos_count, nrm_buf)) == nullptr)
        {
          return false; /* Python fails on an unreadable NORMAL too: let it report. */
        }
      }
      for (int u = 0; u < num_uvs; u++) {
        const Json *ua = jfind(attrs, ("TEXCOORD_" + std::to_string(u)).c_str());
        if (ua == nullptr) {
          continue;
        }
        int uacc = -1;
        if (!jindex(ua, num_accessors, uacc) ||
            (uv_ptrs[size_t(u)] = read_floats(doc, uacc, 2, pos_count, uv_bufs[size_t(u)])) == nullptr)
        {
          return false;
        }
      }
    }

    if (indices.size() % 3 != 0) {
      return false; /* Python's loop/face counts disagree for these: let it handle them. */
    }
    if (indices.empty() || pos_count == 0) {
      continue;
    }

    /* Bounds check & used-vertex remap: O(V + M), same order as `np.unique`. */
    std::vector<uint8_t> used(pos_count, 0);
    size_t used_count = 0;
    for (const uint32_t idx : indices) {
      if (idx >= pos_count) {
        return false;
      }
      if (!used[idx]) {
        used[idx] = 1;
        used_count++;
      }
    }
    const size_t vert_base = out.verts.size();
    if (vert_base + used_count > kMaxMeshElements ||
        out.corner_verts.size() + indices.size() > kMaxMeshElements)
    {
      return false;
    }
    std::vector<uint32_t> remap(pos_count, 0);
    out.verts.reserve(vert_base + used_count);
    for (uint32_t i = 0; i < pos_count; i++) {
      if (used[i]) {
        remap[i] = uint32_t(out.verts.size() - vert_base);
        out.verts.push_back(gltf_to_blender(pos + size_t(i) * 3, unit_scale));
      }
    }
    if (out.has_normals) {
      out.normals.resize(out.verts.size(), float3(0.0f));
      if (nrm != nullptr) {
        for (uint32_t i = 0; i < pos_count; i++) {
          if (used[i]) {
            out.normals[vert_base + remap[i]] = gltf_to_blender(nrm + size_t(i) * 3, 1.0f);
          }
        }
      }
    }

    /* Triangles; degenerate ones (a repeated vertex) are what `mesh.validate()` removes. */
    const bool prim_smooth_source = out.has_normals && nrm != nullptr;
    for (size_t t = 0; t + 2 < indices.size(); t += 3) {
      const uint32_t a = indices[t], b = indices[t + 1], c = indices[t + 2];
      if (a == b || b == c || a == c) {
        continue;
      }
      const int va = int(vert_base + remap[a]);
      const int vb = int(vert_base + remap[b]);
      const int vc = int(vert_base + remap[c]);
      out.corner_verts.push_back(va);
      out.corner_verts.push_back(vb);
      out.corner_verts.push_back(vc);
      for (int u = 0; u < num_uvs; u++) {
        std::vector<float2> &dst = out.uvs[size_t(u)];
        const float *uv = uv_ptrs[size_t(u)];
        for (const uint32_t vi : {a, b, c}) {
          dst.push_back(uv ? float2(uv[size_t(vi) * 2], 1.0f - uv[size_t(vi) * 2 + 1]) :
                             float2(0.0f, 0.0f));
        }
      }
      out.face_slot.push_back(slot);
      bool sharp = false;
      switch (shading) {
        case Shading::Flat:
          sharp = true;
          break;
        case Shading::Smooth:
          sharp = !prim_has_normal;
          break;
        case Shading::Normals: {
          if (!prim_smooth_source) {
            sharp = true;
            break;
          }
          /* `set_poly_smoothing`: flat when every corner normal equals the face normal. */
          const float3 &p0 = out.verts[size_t(va)], &p1 = out.verts[size_t(vb)], &p2 = out.verts[size_t(vc)];
          float3 fn = math::cross(p1 - p0, p2 - p0);
          const float len = math::length(fn);
          fn = (len > 0.0f) ? fn / len : float3(0.0f);
          bool smooth = false;
          for (const int vi : {va, vb, vc}) {
            smooth |= math::dot(out.normals[size_t(vi)], fn) <= 0.9999999f;
          }
          sharp = !smooth;
          break;
        }
      }
      out.face_sharp.push_back(sharp);
    }
  }
  return true;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Blender ID builders
 * \{ */

static bNode *sh_add_node(bNodeTree *ntree, int type, float x, float y)
{
  bNode *node = bke::node_add_static_node(nullptr, *ntree, type);
  node->location[0] = x;
  node->location[1] = y;
  return node;
}

static void sh_link(bNodeTree *ntree, bNode *from, const char *from_id, bNode *to, const char *to_id)
{
  bNodeSocket *fs = bke::node_find_socket(*from, SOCK_OUT, UString(from_id));
  bNodeSocket *ts = bke::node_find_socket(*to, SOCK_IN, UString(to_id));
  if (fs && ts) {
    bke::node_add_link(*ntree, *from, *fs, *to, *ts);
  }
}

static void sh_set_float(bNode *node, const char *id, float val)
{
  if (bNodeSocket *s = bke::node_find_socket(*node, SOCK_IN, UString(id))) {
    if (s->type == SOCK_FLOAT) {
      s->default_value_typed<bNodeSocketValueFloat>()->value = val;
    }
  }
}

static void sh_set_rgba(bNode *node, const char *id, float r, float g, float b, float a = 1.0f)
{
  if (bNodeSocket *s = bke::node_find_socket(*node, SOCK_IN, UString(id))) {
    if (s->type == SOCK_RGBA) {
      auto *v = s->default_value_typed<bNodeSocketValueRGBA>();
      v->value[0] = r;
      v->value[1] = g;
      v->value[2] = b;
      v->value[3] = a;
    }
  }
}

class NativeImporter {
 public:
  NativeImporter(Main *bmain, Scene *scene, ViewLayer *view_layer, const Document &doc, const Options &opts)
      : bmain_(bmain), scene_(scene), view_layer_(view_layer), doc_(doc), opts_(opts)
  {
  }

  ~NativeImporter()
  {
    if (!committed_) {
      delete_created();
    }
  }

  /** Decides & decodes everything; false = fall back to Python (nothing in `Main` changed). */
  bool plan(const DecoderHooks &hooks);
  /** Creates the IDs. Exceptions leave cleanup to the destructor. */
  void build(Collection *target);

 private:
  bool plan_scene();
  Image *ensure_image(int img_idx);
  void add_texture(bNodeTree *ntree,
                   bNode *to,
                   const char *to_socket,
                   const TexRef &ref,
                   bool is_data,
                   float y,
                   bNode **r_node);
  Material *ensure_material(int mat_idx);
  Mesh *ensure_mesh(int mesh_idx);
  void delete_created();

  Main *bmain_;
  Scene *scene_;
  ViewLayer *view_layer_;
  const Document &doc_;
  Options opts_;
  float unit_scale_ = 1.0f;
  bool committed_ = false;

  std::vector<NodeItem> order_; /* Python's creation order: roots by node index, depth-first. */
  int active_root_ = -1;
  std::unordered_map<int, DecodedMesh> meshes_;
  std::unordered_map<int, MaterialPlan> materials_;
  std::unordered_map<int, ImagePlan> images_;

  std::unordered_map<int, Mesh *> mesh_ids_;
  std::unordered_map<int, Material *> material_ids_;
  std::unordered_map<int, Image *> image_ids_;
  std::vector<ID *> created_;
  std::vector<Object *> objects_;
};

bool NativeImporter::plan_scene()
{
  const Json &root = doc_.json;
  if (!root.is_object() || !extensions_only(root, {}) ) {
    return false; /* Root-level extension data (lights, physics shapes, ...): Python. */
  }
  for (const char *key : {"animations", "skins", "cameras"}) {
    size_t n = 0;
    if (!jarray_size(root, key, n) || n != 0) {
      return false;
    }
  }
  static const std::unordered_set<std::string_view> kSupportedExts = {
      "KHR_draco_mesh_compression",
      "EXT_meshopt_compression",
      "KHR_meshopt_compression",
      "KHR_mesh_quantization",
      "KHR_materials_emissive_strength",
      "EXT_texture_webp",
  };
  for (const char *key : {"extensionsRequired", "extensionsUsed"}) {
    const Json *list = jfind(root, key);
    if (list == nullptr || list->is_null()) {
      continue;
    }
    if (!list->is_array()) {
      return false;
    }
    for (const Json &ext : *list) {
      if (!ext.is_string() || !kSupportedExts.count(ext.get_ref<const std::string &>())) {
        return false;
      }
    }
  }

  /* Exactly one scene, every node reachable from it once (Python adds scenes / "Orphan Nodes" otherwise). */
  size_t num_scenes = 0, num_nodes = 0;
  if (!jarray_size(root, "scenes", num_scenes) || num_scenes != 1 || !jarray_size(root, "nodes", num_nodes)) {
    return false;
  }
  if (jpresent(root, "scene")) {
    int64_t s = -1;
    if (!jint(jfind(root, "scene"), s) || s != 0) {
      return false;
    }
  }
  const Json &sc = root["scenes"][0];
  if (!sc.is_object() || !extensions_only(sc, {}) || (opts_.scene_extras && jpresent(sc, "extras"))) {
    return false;
  }
  std::vector<int> scene_roots;
  if (const Json *sn = jfind(sc, "nodes")) {
    if (!sn->is_null()) {
      if (!sn->is_array()) {
        return false;
      }
      for (const Json &n : *sn) {
        int ni = -1;
        if (!jindex(&n, num_nodes, ni)) {
          return false;
        }
        scene_roots.push_back(ni);
      }
    }
  }
  std::vector<int> parent(num_nodes, -1);
  std::vector<std::vector<int>> children(num_nodes);
  for (size_t i = 0; i < num_nodes; i++) {
    const Json &jn = root["nodes"][i];
    if (!jn.is_object() || jpresent(jn, "extras") || !extensions_only(jn, {}) || jpresent(jn, "camera") ||
        jpresent(jn, "skin"))
    {
      return false;
    }
    std::string name;
    float tmp[16];
    if (!jopt_str(jn, "name", name) || !jopt_num_array(jn, "matrix", 16, tmp) ||
        !jopt_num_array(jn, "translation", 3, tmp) || !jopt_num_array(jn, "rotation", 4, tmp) ||
        !jopt_num_array(jn, "scale", 3, tmp))
    {
      return false;
    }
    if (const Json *ch = jfind(jn, "children")) {
      if (!ch->is_null()) {
        if (!ch->is_array()) {
          return false;
        }
        for (const Json &c : *ch) {
          int ci = -1;
          if (!jindex(&c, num_nodes, ci) || parent[size_t(ci)] != -1 || size_t(ci) == i) {
            return false; /* Two parents or self-parent: invalid glTF. */
          }
          parent[size_t(ci)] = int(i);
          children[i].push_back(ci);
        }
      }
    }
  }
  /* Roots of the scene must be parentless; every node must be reached exactly once (no cycles/orphans). */
  std::vector<uint8_t> in_scene_root(num_nodes, 0);
  for (const int r : scene_roots) {
    if (parent[size_t(r)] != -1 || in_scene_root[size_t(r)]) {
      return false;
    }
    in_scene_root[size_t(r)] = 1;
  }
  std::vector<uint8_t> visited(num_nodes, 0);
  for (size_t r = 0; r < num_nodes; r++) {
    if (parent[r] != -1) {
      continue;
    }
    if (!in_scene_root[r]) {
      return false; /* Orphan root: Python's "Orphan Nodes" collection. */
    }
    /* Iterative pre-order DFS, children in listed order (Python's `create_vnode` recursion). */
    std::vector<int> stack = {int(r)};
    while (!stack.empty()) {
      const int n = stack.back();
      stack.pop_back();
      if (visited[size_t(n)]) {
        return false;
      }
      visited[size_t(n)] = 1;
      order_.push_back({n, parent[size_t(n)]});
      for (auto it = children[size_t(n)].rbegin(); it != children[size_t(n)].rend(); ++it) {
        stack.push_back(*it);
      }
    }
  }
  if (order_.size() != num_nodes) {
    return false; /* A cycle never reaches a root. */
  }
  active_root_ = scene_roots.empty() ? -1 : scene_roots.front();
  return true;
}

bool NativeImporter::plan(const DecoderHooks &hooks)
{
  const Json &root = doc_.json;
  if (!(scene_->unit.scale_length > 0.0f)) {
    return false;
  }
  unit_scale_ = 1.0f / scene_->unit.scale_length;

  if (!plan_scene()) {
    return false;
  }

  size_t num_meshes = 0, num_materials = 0, num_textures = 0, num_images = 0, num_accessors = 0;
  if (!jarray_size(root, "meshes", num_meshes) || !jarray_size(root, "materials", num_materials) ||
      !jarray_size(root, "textures", num_textures) || !jarray_size(root, "images", num_images) ||
      !jarray_size(root, "accessors", num_accessors))
  {
    return false;
  }
  /* Any meshopt view that failed to decode: Python reports it. */
  for (const uint8_t st : doc_.unpacked_view_ready) {
    if (st == 2) {
      return false;
    }
  }

  /* Meshes referenced by nodes, and their primitives. */
  std::vector<int> mesh_order;
  for (const NodeItem &item : order_) {
    const Json &jn = root["nodes"][size_t(item.node)];
    if (!jpresent(jn, "mesh")) {
      continue;
    }
    int mi = -1;
    if (!jindex(jfind(jn, "mesh"), num_meshes, mi)) {
      return false; /* Python makes an "Invalid Mesh Index" empty. */
    }
    if (std::find(mesh_order.begin(), mesh_order.end(), mi) == mesh_order.end()) {
      mesh_order.push_back(mi);
    }
  }
  std::vector<int> material_order;
  for (const int mi : mesh_order) {
    const Json &jm = root["meshes"][size_t(mi)];
    std::string name;
    if (!jm.is_object() || jpresent(jm, "extras") || !extensions_only(jm, {}) || !jopt_str(jm, "name", name)) {
      return false;
    }
    const Json *prims = jfind(jm, "primitives");
    if (prims == nullptr || !prims->is_array() || prims->empty()) {
      return false;
    }
    int with_material = 0;
    for (const Json &jp : *prims) {
      if (!jp.is_object() || jpresent(jp, "extras") || !extensions_only(jp, {"KHR_draco_mesh_compression"})) {
        return false;
      }
      if (const Json *tg = jfind(jp, "targets")) {
        if (!tg->is_null() && (!tg->is_array() || !tg->empty())) {
          return false;
        }
      }
      if (jpresent(jp, "mode")) {
        int64_t mode = -1;
        if (!jint(jfind(jp, "mode"), mode) || mode != 4) {
          return false;
        }
      }
      const Json *attrs = jfind(jp, "attributes");
      if (attrs == nullptr || !attrs->is_object()) {
        return false;
      }
      int dummy = -1;
      for (auto it = attrs->begin(); it != attrs->end(); ++it) {
        const std::string &k = it.key();
        if (k.empty() || k[0] == '_' || k.rfind("KHR_", 0) == 0 || k.rfind("COLOR_", 0) == 0 ||
            !jindex(&it.value(), num_accessors, dummy))
        {
          return false; /* Custom attributes & vertex colours (material multiply): Python. */
        }
      }
      if (!attrs->contains("POSITION")) {
        return false;
      }
      if (jpresent(jp, "indices") && !jindex(jfind(jp, "indices"), num_accessors, dummy)) {
        return false;
      }
      if (jpresent(jp, "material")) {
        int pm = -1;
        if (!jindex(jfind(jp, "material"), num_materials, pm)) {
          return false;
        }
        with_material++;
        if (std::find(material_order.begin(), material_order.end(), pm) == material_order.end()) {
          material_order.push_back(pm);
        }
      }
      if (const Json *ext = jfind(jp, "extensions")) {
        if (const Json *d = jfind(*ext, "KHR_draco_mesh_compression")) {
          size_t num_views = 0;
          int view = -1;
          if (!d->is_object() || !jarray_size(root, "bufferViews", num_views) ||
              !jindex(jfind(*d, "bufferView"), num_views, view))
          {
            return false;
          }
          const Json *da = jfind(*d, "attributes");
          if (da == nullptr || !da->is_object()) {
            return false;
          }
          for (auto it = da->begin(); it != da->end(); ++it) {
            int64_t id = -1;
            const std::string &k = it.key();
            const bool decoded = k == "POSITION" || k == "NORMAL" || k == "TEXCOORD_0" || k == "TEXCOORD_1";
            const bool ignored = k == "TANGENT" || k.rfind("JOINTS_", 0) == 0 || k.rfind("WEIGHTS_", 0) == 0;
            if (!jint(&it.value(), id) || id < 0 || id > INT32_MAX || !(decoded || ignored)) {
              return false;
            }
          }
          /* Python's Draco path requires `indices` and reads each attribute in its declared accessor
           * componentType (normalizing integers afterward). Bail on non-float/normalized Draco attrs. */
          if (!jpresent(jp, "indices")) {
            return false;
          }
          for (auto it = attrs->begin(); it != attrs->end(); ++it) {
            const std::string &k = it.key();
            if (k == "POSITION" || k == "NORMAL" || k.rfind("TEXCOORD_", 0) == 0) {
              if (!da->contains(k)) {
                return false;
              }
              int aidx = -1;
              if (!jindex(&it.value(), num_accessors, aidx)) {
                return false;
              }
              const Json &ja = root["accessors"][size_t(aidx)];
              int64_t ctype = 0;
              bool norm = false;
              if (!ja.is_object() || !jint(jfind(ja, "componentType"), ctype) ||
                  ctype != angelo::gltf::COMP_FLOAT || !jopt_bool(ja, "normalized", norm) || norm)
              {
                return false;
              }
            }
          }
        }
      }
    }
    if (with_material != 0 && size_t(with_material) != prims->size()) {
      return false; /* Python gives material-less primitives their own empty slot. */
    }
  }

  /* Materials and the images they use. */
  std::vector<int> image_order;
  for (const int mat : material_order) {
    MaterialPlan mp;
    if (!material_plan(root, mat, opts_, num_textures, num_images, mp)) {
      return false;
    }
    for (const TexRef *t : {&mp.base_tex, &mp.mr_tex, &mp.normal_tex}) {
      if (t->image >= 0 && std::find(image_order.begin(), image_order.end(), t->image) == image_order.end()) {
        image_order.push_back(t->image);
      }
    }
    materials_.emplace(mat, std::move(mp));
  }
  for (const int img : image_order) {
    ImagePlan ip;
    if (!image_plan(bmain_, doc_, img, ip)) {
      return false; /* No silent texture loss: Python loads it or makes its placeholder. */
    }
    images_.emplace(img, std::move(ip));
  }

  /* Decode all geometry now, so nothing can fail once IDs exist. */
  for (const int mi : mesh_order) {
    DecodedMesh dm;
    if (!decode_mesh(doc_, hooks, mi, unit_scale_, opts_.shading, dm)) {
      return false;
    }
    meshes_.emplace(mi, std::move(dm));
  }
  return true;
}

Image *NativeImporter::ensure_image(const int img_idx)
{
  if (const auto it = image_ids_.find(img_idx); it != image_ids_.end()) {
    return it->second;
  }
  ImagePlan &ip = images_.at(img_idx);
  Image *ima = nullptr;
  if (ip.is_file) {
    /* `bpy.data.images.load(path, check_existing=True)` [+ `pack()`]. */
    bool exists = false;
    ima = BKE_image_load_exists(bmain_, ip.path.c_str(), true, &exists);
    if (ima == nullptr) {
      throw std::runtime_error("image load failed");
    }
    id_us_min(&ima->id); /* `load_exists` adds a user for its caller, as RNA's `load` compensates. */
    if (!exists) {
      created_.push_back(&ima->id);
      if (!ip.name.empty()) {
        BKE_libblock_rename(*bmain_, ima->id, ip.name);
      }
    }
    if (opts_.pack_images && !BKE_image_has_packedfile(ima)) {
      BKE_image_packfiles(nullptr, ima, ID_BLEND_PATH(bmain_, &ima->id));
    }
  }
  else {
    /* `bpy.data.images.new(name)` + `pack(data=...)` + `source = 'FILE'`. */
    ima = BKE_id_new<Image>(bmain_, ip.name.c_str());
    created_.push_back(&ima->id);
    id_us_min(&ima->id);
    IMB_colormanagement_colorspace_settings_set(
        &ima->colorspace_settings, IMB_colormanagement_role_colorspace_name_get(COLOR_ROLE_DEFAULT_BYTE));
    char *buf = static_cast<char *>(MEM_new_array_uninitialized(ip.bytes.size(), 1, __func__));
    std::memcpy(buf, ip.bytes.data(), ip.bytes.size());
    BKE_image_packfiles_from_mem(nullptr, ima, buf, ip.bytes.size());
    ima->source = IMA_SRC_FILE;
    ima->type = IMA_TYPE_IMAGE;
  }
  ima->alpha_mode = IMA_ALPHA_CHANNEL_PACKED;
  image_ids_.emplace(img_idx, ima);
  return ima;
}

void NativeImporter::add_texture(bNodeTree *ntree,
                                 bNode *to,
                                 const char *to_socket,
                                 const TexRef &ref,
                                 const bool is_data,
                                 const float y,
                                 bNode **r_node)
{
  Image *ima = ensure_image(ref.image);
  if (is_data) {
    IMB_colormanagement_colorspace_settings_set(
        &ima->colorspace_settings,
        IMB_colormanagement_role_colorspace_name_get(COLOR_ROLE_DATA));
  }
  bNode *tn = sh_add_node(ntree, SH_NODE_TEX_IMAGE, -480.0f, y);
  tn->id = &ima->id;
  id_us_plus(&ima->id);
  if (auto *tex = static_cast<NodeTexImage *>(tn->storage)) {
    tex->interpolation = ref.closest ? SHD_INTERP_CLOSEST : SHD_INTERP_LINEAR;
    tex->extension = ref.extension;
  }
  if (to != nullptr) {
    sh_link(ntree, tn, "Color", to, to_socket);
  }
  if (r_node) {
    *r_node = tn;
  }
}

Material *NativeImporter::ensure_material(const int mat_idx)
{
  if (const auto it = material_ids_.find(mat_idx); it != material_ids_.end()) {
    return it->second;
  }
  const MaterialPlan &mp = materials_.at(mat_idx);
  Material *mat = BKE_material_add(bmain_, mp.name.c_str());
  created_.push_back(&mat->id);
  id_us_min(&mat->id);
  material_ids_.emplace(mat_idx, mat);

  if (!mp.double_sided) {
    mat->blend_flag |= MA_BL_CULL_BACKFACE;
  }
  if (mp.base_tex.image < 0) {
    /* `set_viewport_color`: base colour factor for the Solid view when untextured. */
    mat->r = mp.base_color[0];
    mat->g = mp.base_color[1];
    mat->b = mp.base_color[2];
    mat->a = mp.base_color[3];
  }

  bNodeTree *ntree = mat->nodetree;
  bNode *bsdf = sh_add_node(ntree, SH_NODE_BSDF_PRINCIPLED, 10.0f, 300.0f);
  bNode *output = sh_add_node(ntree, SH_NODE_OUTPUT_MATERIAL, 300.0f, 300.0f);
  sh_link(ntree, bsdf, "BSDF", output, "Surface");
  bke::node_set_active(*ntree, *output);

  /* `emission`: a grey factor folds into the strength. */
  float em[3] = {mp.emissive[0], mp.emissive[1], mp.emissive[2]};
  float em_strength = mp.emissive_strength;
  if (em[0] == em[1] && em[1] == em[2]) {
    em_strength *= em[0];
    em[0] = em[1] = em[2] = 1.0f;
  }
  sh_set_rgba(bsdf, "Emission Color", em[0], em[1], em[2], 1.0f);
  sh_set_float(bsdf, "Emission Strength", em_strength);

  /* `base_color`: OPAQUE ignores alpha. */
  float tex_y = 300.0f;
  if (mp.base_tex.image >= 0) {
    add_texture(ntree, bsdf, "Base Color", mp.base_tex, false, tex_y, nullptr);
    tex_y -= 300.0f;
  }
  else {
    sh_set_rgba(bsdf, "Base Color", mp.base_color[0], mp.base_color[1], mp.base_color[2], 1.0f);
  }
  sh_set_float(bsdf, "Alpha", 1.0f);

  /* `metallic_roughness`. */
  if (mp.mr_tex.image >= 0) {
    bNode *sep = sh_add_node(ntree, SH_NODE_SEPARATE_COLOR, -220.0f, tex_y);
    sh_link(ntree, sep, "Green", bsdf, "Roughness");
    sh_link(ntree, sep, "Blue", bsdf, "Metallic");
    add_texture(ntree, sep, "Color", mp.mr_tex, true, tex_y, nullptr);
    tex_y -= 300.0f;
  }
  else {
    sh_set_float(bsdf, "Metallic", mp.metallic);
    sh_set_float(bsdf, "Roughness", mp.roughness);
  }

  /* `normal`. */
  if (mp.normal_tex.image >= 0) {
    bNode *nm = sh_add_node(ntree, SH_NODE_NORMAL_MAP, -220.0f, tex_y);
    if (auto *storage = static_cast<NodeShaderNormalMap *>(nm->storage)) {
      STRNCPY(storage->uv_map, "UVMap");
    }
    sh_set_float(nm, "Strength", mp.normal_scale);
    sh_link(ntree, nm, "Normal", bsdf, "Normal");
    add_texture(ntree, nm, "Color", mp.normal_tex, true, tex_y, nullptr);
  }

  BKE_ntree_update_after_single_tree_change(*bmain_, *ntree);
  return mat;
}

Mesh *NativeImporter::ensure_mesh(const int mesh_idx)
{
  if (const auto it = mesh_ids_.find(mesh_idx); it != mesh_ids_.end()) {
    return it->second;
  }
  DecodedMesh &dm = meshes_.at(mesh_idx);
  /* Materials first, in primitive order (Python creates them while building the mesh). */
  std::vector<Material *> slots;
  for (const int m : dm.slot_materials) {
    slots.push_back(ensure_material(m));
  }

  const int num_verts = int(dm.verts.size());
  const int num_loops = int(dm.corner_verts.size());
  const int num_faces = num_loops / 3;

  struct NoMainMesh {
    Mesh *mesh;
    ~NoMainMesh()
    {
      if (mesh) {
        BKE_id_free(nullptr, mesh);
      }
    }
  } nomain{BKE_mesh_new_nomain(num_verts, 0, num_faces, num_loops)};
  Mesh *mesh = nomain.mesh;
  if (num_verts > 0) {
    mesh->vert_positions_for_write().copy_from(Span<float3>(dm.verts.data(), num_verts));
  }
  if (num_faces > 0) {
    MutableSpan<int> offsets = mesh->face_offsets_for_write();
    for (const int64_t i : offsets.index_range()) {
      offsets[i] = int(i) * 3;
    }
    mesh->corner_verts_for_write().copy_from(Span<int>(dm.corner_verts.data(), num_loops));
  }

  bke::MutableAttributeAccessor attributes = mesh->attributes_for_write();
  for (size_t u = 0; u < dm.uvs.size(); u++) {
    char uv_name_buf[32];
    if (u == 0) {
      STRNCPY(uv_name_buf, "UVMap");
    }
    else {
      SNPRINTF(uv_name_buf, "UVMap.%03d", int(u));
    }
    const std::string uv_name = uv_name_buf;
    bke::SpanAttributeWriter<float2> uv_attr = attributes.lookup_or_add_for_write_only_span<float2>(
        uv_name, bke::AttrDomain::Corner);
    if (uv_attr && num_loops > 0) {
      uv_attr.span.copy_from(Span<float2>(dm.uvs[u].data(), num_loops));
    }
    uv_attr.finish();
    if (u == 0) {
      mesh->uv_maps_active_set(uv_name);
      mesh->uv_maps_default_set(uv_name);
    }
  }
  if (!dm.slot_materials.empty()) {
    bke::SpanAttributeWriter<int> mat_attr = attributes.lookup_or_add_for_write_only_span<int>(
        "material_index", bke::AttrDomain::Face);
    if (mat_attr && num_faces > 0) {
      mat_attr.span.copy_from(Span<int>(dm.face_slot.data(), num_faces));
    }
    mat_attr.finish();
  }
  {
    bke::SpanAttributeWriter<bool> sharp = attributes.lookup_or_add_for_write_only_span<bool>(
        "sharp_face", bke::AttrDomain::Face);
    if (sharp) {
      for (int f = 0; f < num_faces; f++) {
        sharp.span[f] = dm.face_sharp[size_t(f)];
      }
    }
    sharp.finish();
  }
  bke::mesh_calc_edges(*mesh, false, false);

  Mesh *mesh_in_main = BKE_mesh_add(bmain_, dm.name.c_str());
  created_.push_back(&mesh_in_main->id);
  BKE_mesh_nomain_to_mesh(mesh, mesh_in_main, nullptr);
  nomain.mesh = nullptr; /* Freed by `BKE_mesh_nomain_to_mesh`. */
  id_us_min(&mesh_in_main->id);
  mesh_ids_.emplace(mesh_idx, mesh_in_main);

  /* `mesh.validate()` then `normals_split_custom_set_from_vertices`, as Python orders them. */
  bke::mesh_validate(*mesh_in_main, false);
  if (dm.has_normals && mesh_in_main->faces_num > 0 && mesh_in_main->verts_num == num_verts) {
    bke::mesh_set_custom_normals_from_verts(*mesh_in_main,
                                            MutableSpan<float3>(dm.normals.data(), num_verts));
  }

  /* `mesh.materials.append(...)` in slot order. */
  for (Material *ma : slots) {
    BKE_id_material_append(bmain_, &mesh_in_main->id, ma);
  }
  return mesh_in_main;
}

void NativeImporter::build(Collection *target)
{
  const Json &root = doc_.json;
  std::unordered_map<int, Object *> node_objects;
  for (const NodeItem &item : order_) {
    const Json &jn = root["nodes"][size_t(item.node)];
    std::string name;
    jopt_str(jn, "name", name);

    Object *obj = nullptr;
    if (jpresent(jn, "mesh")) {
      int64_t mi = -1;
      jint(jfind(jn, "mesh"), mi);
      Mesh *mesh = ensure_mesh(int(mi));
      /* `vnode.name or mesh.name`. */
      obj = BKE_object_add_only_object(bmain_, OB_MESH, name.empty() ? mesh->id.name + 2 : name.c_str());
      created_.push_back(&obj->id);
      obj->data = &mesh->id;
      id_us_plus(&mesh->id);
      BKE_object_materials_sync_length(bmain_, obj, &mesh->id);
    }
    else {
      obj = BKE_object_add_only_object(
          bmain_, OB_EMPTY, name.empty() ? ("Node_" + std::to_string(item.node)).c_str() : name.c_str());
      created_.push_back(&obj->id);
    }
    objects_.push_back(obj);
    node_objects.emplace(item.node, obj);

    /* Transform (`node.py`): TRS as given, a matrix decomposed, rotation mode quaternion. */
    obj->rotmode = ROT_MODE_QUAT;
    const float u = unit_scale_;
    float m[16];
    if (jpresent(jn, "matrix")) {
      jopt_num_array(jn, "matrix", 16, m);
      float bmat[4][4] = {
          {m[0], -m[2], m[1], m[3] / u},
          {-m[8], m[10], -m[9], -m[11] / u},
          {m[4], -m[6], m[5], m[7] / u},
          {m[12] * u, -m[14] * u, m[13] * u, m[15]},
      };
      BKE_object_apply_mat4(obj, bmat, false, false);
    }
    else {
      float t[3] = {0.0f, 0.0f, 0.0f}, q[4] = {0.0f, 0.0f, 0.0f, 1.0f}, s[3] = {1.0f, 1.0f, 1.0f};
      jopt_num_array(jn, "translation", 3, t);
      jopt_num_array(jn, "rotation", 4, q);
      jopt_num_array(jn, "scale", 3, s);
      obj->loc[0] = t[0] * u;
      obj->loc[1] = -t[2] * u;
      obj->loc[2] = t[1] * u;
      obj->quat[0] = q[3];
      obj->quat[1] = q[0];
      obj->quat[2] = -q[2];
      obj->quat[3] = q[1];
      obj->scale[0] = s[0];
      obj->scale[1] = s[2];
      obj->scale[2] = s[1];
    }
    if (item.parent >= 0) {
      obj->parent = node_objects.at(item.parent);
    }
    BKE_collection_object_add(bmain_, target, obj);
  }

  /* Empties: `calc_empty_display_size` (0.4 x the shortest own/child translation, at least 0.001). */
  auto translation_length = [&](const int node) -> float {
    const Json &jn = root["nodes"][size_t(node)];
    float v[16] = {0.0f};
    float t[3] = {0.0f, 0.0f, 0.0f};
    if (jpresent(jn, "matrix")) {
      jopt_num_array(jn, "matrix", 16, v);
      t[0] = v[12];
      t[1] = v[13];
      t[2] = v[14];
    }
    else {
      jopt_num_array(jn, "translation", 3, t);
    }
    return std::sqrt(t[0] * t[0] + t[1] * t[1] + t[2] * t[2]) * unit_scale_;
  };
  for (const NodeItem &item : order_) {
    Object *obj = node_objects.at(item.node);
    if (obj->type != OB_EMPTY) {
      continue;
    }
    float size = translation_length(item.node) * 0.4f;
    for (const NodeItem &other : order_) {
      if (other.parent == item.node) {
        size = std::min(size, translation_length(other.node) * 0.4f);
      }
    }
    obj->empty_drawsize = std::max(size, 0.001f);
  }

  BKE_view_layer_synced_ensure(*bmain_, scene_, view_layer_);
  /* Selection only where Python makes it (`scene.py`: both options), the first scene root active. */
  if (opts_.select_created && opts_.scene_as_collection) {
    BKE_view_layer_base_deselect_all(*bmain_, scene_, view_layer_);
    for (Object *obj : objects_) {
      if (Base *base = BKE_view_layer_base_find(view_layer_, obj)) {
        if (base->flag & BASE_SELECTABLE) {
          base->flag |= BASE_SELECTED;
          BKE_scene_object_base_flag_sync_from_base(base);
        }
      }
    }
    if (active_root_ >= 0) {
      if (Base *base = BKE_view_layer_base_find(view_layer_, node_objects.at(active_root_))) {
        view_layer_->basact = base;
      }
    }
  }
  for (Object *obj : objects_) {
    DEG_id_tag_update_ex(bmain_, &obj->id, ID_RECALC_TRANSFORM | ID_RECALC_GEOMETRY | ID_RECALC_BASE_FLAGS);
  }
  DEG_id_tag_update(&target->id, ID_RECALC_SYNC_TO_EVAL);
  DEG_id_tag_update(&scene_->id, ID_RECALC_BASE_FLAGS | ID_RECALC_SELECT);
  DEG_relations_tag_update(bmain_);
  WM_main_add_notifier(NC_ID | NA_ADDED, nullptr);
  WM_main_add_notifier(NC_SCENE | ND_LAYER_CONTENT, scene_);
  WM_main_add_notifier(NC_SCENE | ND_OB_ACTIVE, scene_);
  committed_ = true;
}

void NativeImporter::delete_created()
{
  if (created_.empty()) {
    return;
  }
  BKE_main_id_tag_all(bmain_, ID_TAG_DOIT, false);
  for (ID *id : created_) {
    id->tag |= ID_TAG_DOIT;
  }
  BKE_id_multi_tagged_delete(bmain_);
  created_.clear();
  DEG_relations_tag_update(bmain_);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Python entry point: `_bpy._angelo_gltf.try_import(...)`
 * \{ */

/** Context the fast path can import into exactly as Python would, or null. */
static Collection *target_collection(
    bContext *C, Main *bmain, Scene *scene, ViewLayer *view_layer, const Options &opts)
{
  /* Python leaves edit/sculpt/... modes first (`scene.py`): let it. */
  if (CTX_data_edit_object(C) != nullptr) {
    return nullptr;
  }
  BKE_view_layer_synced_ensure(*bmain, scene, view_layer);
  if (const Object *active = BKE_view_layer_active_object_get(view_layer)) {
    if (active->mode != OB_MODE_OBJECT) {
      return nullptr;
    }
  }
  /* `import_scene_as_collection`: the active collection (one glTF scene), else the scene's own collection. */
  Collection *col = opts.scene_as_collection ? CTX_data_collection(C) : scene->master_collection;
  if (col == nullptr || !ID_IS_EDITABLE(&col->id) || ID_IS_OVERRIDE_LIBRARY(&col->id)) {
    return nullptr;
  }
  return col;
}

static bool try_import_impl(const char *filepath, const Options &opts)
{
  bContext *C = BPY_context_get();
  if (!C) {
    return false;
  }
  Main *bmain = CTX_data_main(C);
  Scene *scene = CTX_data_scene(C);
  ViewLayer *view_layer = CTX_data_view_layer(C);
  if (!bmain || !scene || !view_layer) {
    return false;
  }
  Collection *target = target_collection(C, bmain, scene, view_layer, opts);
  if (target == nullptr) {
    return false;
  }

  const DecoderHooks hooks = make_blender_decoder_hooks();
  Document doc;
  if (!doc.load(filepath, &hooks)) {
    return false; /* Python reports the error. */
  }
  NativeImporter importer(bmain, scene, view_layer, doc, opts);
  if (!importer.plan(hooks)) {
    return false;
  }
  importer.build(target); /* Throws -> the importer's destructor deletes what it created. */
  return true;
}

static PyObject *py_try_import(PyObject * /*self*/, PyObject *args, PyObject *kwds)
{
  const char *filepath = nullptr;
  int merge_vertices = 0;
  int import_pack_images = 1;
  int import_scene_extras = 1;
  int import_scene_as_collection = 1;
  const char *import_shading = "NORMALS";
  int import_webp_texture = 0;
  int import_merge_material_slots = 1;
  int import_select_created_objects = 1;

  static const char *kwlist[] = {
      "filepath",
      "merge_vertices",
      "import_pack_images",
      "import_scene_extras",
      "import_scene_as_collection",
      "import_shading",
      "import_webp_texture",
      "import_merge_material_slots",
      "import_select_created_objects",
      nullptr,
  };
  if (!PyArg_ParseTupleAndKeywords(args,
                                   kwds,
                                   "s|ppppsppp",
                                   const_cast<char **>(kwlist),
                                   &filepath,
                                   &merge_vertices,
                                   &import_pack_images,
                                   &import_scene_extras,
                                   &import_scene_as_collection,
                                   &import_shading,
                                   &import_webp_texture,
                                   &import_merge_material_slots,
                                   &import_select_created_objects))
  {
    return nullptr;
  }

  if (merge_vertices || !import_merge_material_slots || !BLI_thread_is_main()) {
    Py_RETURN_FALSE;
  }
  /* Confined (agent) code always takes Python's audited file & RNA gates. */
  if (BPY_angelo_guard_confined()) {
    Py_RETURN_FALSE;
  }

  Options opts;
  opts.pack_images = import_pack_images != 0;
  opts.scene_extras = import_scene_extras != 0;
  opts.scene_as_collection = import_scene_as_collection != 0;
  opts.webp_texture = import_webp_texture != 0;
  opts.select_created = import_select_created_objects != 0;
  if (STREQ(import_shading, "NORMALS")) {
    opts.shading = Shading::Normals;
  }
  else if (STREQ(import_shading, "FLAT")) {
    opts.shading = Shading::Flat;
  }
  else if (STREQ(import_shading, "SMOOTH")) {
    opts.shading = Shading::Smooth;
  }
  else {
    Py_RETURN_FALSE;
  }

  bool imported = false;
  try {
    imported = try_import_impl(filepath, opts);
  }
  catch (...) {
    /* Malformed input or allocation failure: the importer already deleted what it created. */
    imported = false;
  }
  if (imported) {
    Py_RETURN_TRUE;
  }
  Py_RETURN_FALSE;
}

static PyMethodDef angelo_gltf_methods[] = {
    {"try_import",
     reinterpret_cast<PyCFunction>(py_try_import),
     METH_VARARGS | METH_KEYWORDS,
     "Native fast-path glTF/GLB importer. Returns True if imported, False to fall back."},
    {"try_export",
     reinterpret_cast<PyCFunction>(BPY_angelo_gltf_try_export),
     METH_VARARGS | METH_KEYWORDS,
     "Native fast-path GLB 2.0 exporter for static PBR meshes. Returns True if exported, False to fall back."},
    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef angelo_gltf_module_def = {
    PyModuleDef_HEAD_INIT,
    "_bpy._angelo_gltf",
    "Native fast-path glTF 2.0 importer",
    -1,
    angelo_gltf_methods,
};

/** \} */

}  // namespace

PyObject *BPY_angelo_gltf_module()
{
  return PyModule_Create(&angelo_gltf_module_def);
}

}  // namespace blender
