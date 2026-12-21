/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/**
 * Shared zero-copy C++20 glTF 2.0 / GLB parser, accessor decoder, and image header inspector.
 *
 * Used by both:
 *  - `_bpy._angelo_gltf` (native C++ glTF fast-path importer inside full Angelo), and
 *  - `angelo-lite` (standalone Tier-3 edge CLI & MCP binary).
 *
 * Security & performance guarantees:
 *  - Strict bounds checking on all chunk lengths, bufferView/accessor ranges, and indices.
 *  - Path confinement matching `angelo_agent/gltf_checks.py` (no traversal outside model folder).
 *  - Zero-copy `mmap` file reading on POSIX; direct `memcpy`/typed reads for IEEE-754 floats.
 *  - Supports sparse accessors, KHR_mesh_quantization, KHR_texture_transform,
 *    EXT/KHR_meshopt_compression, KHR_draco_mesh_compression, and PNG/JPEG/WebP/KTX2 headers.
 */

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#endif

#include <algorithm>
#include <array>
#include <cerrno>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <functional>
#include <limits>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <unordered_map>
#include <utility>
#include <vector>

#ifndef _WIN32
#  include <fcntl.h>
#  include <sys/mman.h>
#  include <sys/stat.h>
#  include <unistd.h>
#endif

#include <json.hpp>

namespace angelo::gltf {

using Json = nlohmann::json;

inline constexpr size_t kMaxJsonBytes = 64ULL * 1024ULL * 1024ULL;
inline constexpr size_t kMaxDecodedBytes = 1024ULL * 1024ULL * 1024ULL;
inline constexpr uint32_t kMaxAccessorCount = 50'000'000U;

/* UTF-8 safe filesystem path conversion (critical on Windows C++20). */
inline std::filesystem::path path_from_utf8(std::string_view s)
{
  return std::filesystem::path(
      std::u8string_view(reinterpret_cast<const char8_t *>(s.data()), s.size()));
}

inline std::string utf8_from_path(const std::filesystem::path &p)
{
  auto u8 = p.u8string();
  return std::string(reinterpret_cast<const char *>(u8.data()), u8.size());
}

/* Non-throwing typed JSON helpers (safe against wrong-typed fields in untrusted JSON). */
inline std::string json_str(const Json &obj, std::string_view key, const std::string &def = {})
{
  if (!obj.is_object()) return def;
  auto it = obj.find(std::string(key));
  if (it != obj.end() && it->is_string()) return it->get<std::string>();
  return def;
}

inline int json_int(const Json &obj, std::string_view key, int def = 0)
{
  if (!obj.is_object()) return def;
  auto it = obj.find(std::string(key));
  if (it != obj.end() && it->is_number_integer()) {
    if (it->is_number_unsigned()) {
      uint64_t u = it->get<uint64_t>();
      if (u <= static_cast<uint64_t>(std::numeric_limits<int>::max())) {
        return static_cast<int>(u);
      }
      return def;
    }
    int64_t v = it->get<int64_t>();
    if (v >= std::numeric_limits<int>::min() && v <= std::numeric_limits<int>::max()) {
      return static_cast<int>(v);
    }
  }
  return def;
}

inline int64_t json_i64(const Json &obj, std::string_view key, int64_t def = 0)
{
  if (!obj.is_object()) return def;
  auto it = obj.find(std::string(key));
  if (it != obj.end() && it->is_number_integer()) {
    if (it->is_number_unsigned()) {
      uint64_t u = it->get<uint64_t>();
      if (u <= static_cast<uint64_t>(std::numeric_limits<int64_t>::max())) {
        return static_cast<int64_t>(u);
      }
      return def;
    }
    return it->get<int64_t>();
  }
  return def;
}

inline float json_f32(const Json &obj, std::string_view key, float def = 0.0f)
{
  if (!obj.is_object()) return def;
  auto it = obj.find(std::string(key));
  if (it != obj.end() && it->is_number()) {
    double v = it->get<double>();
    if (std::isfinite(v)) return static_cast<float>(v);
  }
  return def;
}

inline double json_f64(const Json &obj, std::string_view key, double def = 0.0)
{
  if (!obj.is_object()) return def;
  auto it = obj.find(std::string(key));
  if (it != obj.end() && it->is_number()) {
    double v = it->get<double>();
    if (std::isfinite(v)) return v;
  }
  return def;
}

inline bool json_bool(const Json &obj, std::string_view key, bool def = false)
{
  if (!obj.is_object()) return def;
  auto it = obj.find(std::string(key));
  if (it != obj.end() && it->is_boolean()) return it->get<bool>();
  return def;
}

/* Validate EXT/KHR_meshopt_compression parameters against the spec before invoking native decoders. */
inline bool validate_meshopt_params(size_t count,
                                    size_t stride,
                                    std::string_view mode,
                                    std::string_view filter,
                                    std::string &err)
{
  if (stride == 0 || stride > 256 || count > kMaxAccessorCount ||
      count > kMaxDecodedBytes / stride)
  {
    err = "meshopt count or byteStride out of bounds";
    return false;
  }
  if (mode == "ATTRIBUTES") {
    if ((stride % 4) != 0) {
      err = "meshopt ATTRIBUTES byteStride must be a multiple of 4";
      return false;
    }
  }
  else if (mode == "TRIANGLES") {
    if ((stride != 2 && stride != 4) || (count % 3) != 0) {
      err = "meshopt TRIANGLES requires byteStride 2 or 4 and count divisible by 3";
      return false;
    }
  }
  else if (mode == "INDICES") {
    if (stride != 2 && stride != 4) {
      err = "meshopt INDICES requires byteStride 2 or 4";
      return false;
    }
  }
  else {
    err = "unknown meshopt mode";
    return false;
  }
  if (!filter.empty() && filter != "NONE") {
    if (mode != "ATTRIBUTES") {
      err = "meshopt filter only allowed for ATTRIBUTES mode";
      return false;
    }
    if (filter == "OCTAHEDRAL") {
      if (stride != 4 && stride != 8) {
        err = "meshopt OCTAHEDRAL filter requires byteStride 4 or 8";
        return false;
      }
    }
    else if (filter == "QUATERNION") {
      if (stride != 8) {
        err = "meshopt QUATERNION filter requires byteStride 8";
        return false;
      }
    }
    else if (filter == "EXPONENTIAL") {
      if ((stride % 4) != 0) {
        err = "meshopt EXPONENTIAL filter requires byteStride divisible by 4";
        return false;
      }
    }
    else {
      err = "unsupported meshopt filter";
      return false;
    }
  }
  return true;
}

enum ComponentType : int {
  COMP_BYTE = 5120,
  COMP_UBYTE = 5121,
  COMP_SHORT = 5122,
  COMP_USHORT = 5123,
  COMP_UINT = 5125,
  COMP_FLOAT = 5126,
};

inline int component_byte_size(int comp_type)
{
  switch (comp_type) {
    case COMP_BYTE:
    case COMP_UBYTE:
      return 1;
    case COMP_SHORT:
    case COMP_USHORT:
      return 2;
    case COMP_UINT:
    case COMP_FLOAT:
      return 4;
    default:
      return 0;
  }
}

inline int accessor_type_width(std::string_view type)
{
  if (type == "SCALAR") return 1;
  if (type == "VEC2") return 2;
  if (type == "VEC3") return 3;
  if (type == "VEC4") return 4;
  if (type == "MAT2") return 4;
  if (type == "MAT3") return 9;
  if (type == "MAT4") return 16;
  return 0;
}

/* -------------------------------------------------------------------- */
/* Little-endian helpers                                                 */

inline uint16_t read_u16_le(const uint8_t *p)
{
  uint16_t v;
  std::memcpy(&v, p, sizeof(v));
  return v;
}

inline int16_t read_i16_le(const uint8_t *p)
{
  int16_t v;
  std::memcpy(&v, p, sizeof(v));
  return v;
}

inline uint32_t read_u32_le(const uint8_t *p)
{
  uint32_t v;
  std::memcpy(&v, p, sizeof(v));
  return v;
}

inline uint32_t read_u32_be(const uint8_t *p)
{
  return (uint32_t(p[0]) << 24) | (uint32_t(p[1]) << 16) | (uint32_t(p[2]) << 8) | uint32_t(p[3]);
}

inline uint16_t read_u16_be(const uint8_t *p)
{
  return uint16_t((uint16_t(p[0]) << 8) | uint16_t(p[1]));
}

inline float read_f32_le(const uint8_t *p)
{
  float v;
  std::memcpy(&v, p, sizeof(v));
  return v;
}

/* -------------------------------------------------------------------- */
/* Zero-copy mapped file                                                 */

struct MappedFile {
  const uint8_t *data = nullptr;
  size_t size = 0;
  bool mapped = false;
  std::vector<uint8_t> owned;

  MappedFile() = default;
  ~MappedFile() { close(); }

  MappedFile(const MappedFile &) = delete;
  MappedFile &operator=(const MappedFile &) = delete;

  MappedFile(MappedFile &&other) noexcept
      : data(other.data), size(other.size), mapped(other.mapped), owned(std::move(other.owned))
  {
    other.data = nullptr;
    other.size = 0;
    other.mapped = false;
    if (!owned.empty()) {
      data = owned.data();
    }
  }

  MappedFile &operator=(MappedFile &&other) noexcept
  {
    if (this != &other) {
      close();
      data = other.data;
      size = other.size;
      mapped = other.mapped;
      owned = std::move(other.owned);
      other.data = nullptr;
      other.size = 0;
      other.mapped = false;
      if (!owned.empty()) {
        data = owned.data();
      }
    }
    return *this;
  }

  void close()
  {
#ifndef _WIN32
    if (mapped && data != nullptr && size > 0) {
      ::munmap(const_cast<uint8_t *>(data), size);
    }
#endif
    data = nullptr;
    size = 0;
    mapped = false;
    owned.clear();
  }

  bool open(const std::string &path, std::string &err)
  {
    close();
#ifndef _WIN32
    int fd = ::open(path.c_str(), O_RDONLY);
    if (fd < 0) {
      err = "cannot open file: " + path;
      return false;
    }
    struct stat st{};
    if (::fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) {
      ::close(fd);
      err = "not a regular file: " + path;
      return false;
    }
    if (st.st_size <= 0) {
      ::close(fd);
      err = "empty file: " + path;
      return false;
    }
    size_t sz = static_cast<size_t>(st.st_size);
    /* For small files (< 16 KiB), a single read() beats mmap+munmap TLB teardown overhead. */
    if (sz < 16384) {
      owned.resize(sz);
      size_t got = 0;
      while (got < sz) {
        ssize_t n = ::read(fd, owned.data() + got, sz - got);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) {
          ::close(fd);
          err = "read failed: " + path;
          return false;
        }
        got += static_cast<size_t>(n);
      }
      ::close(fd);
      data = owned.data();
      size = sz;
      mapped = false;
      return true;
    }
    void *ptr = ::mmap(nullptr, sz, PROT_READ, MAP_PRIVATE, fd, 0);
    ::close(fd);
    if (ptr == MAP_FAILED) {
      err = "mmap failed: " + path;
      return false;
    }
    data = static_cast<const uint8_t *>(ptr);
    size = sz;
    mapped = true;
    return true;
#else
    namespace fs = std::filesystem;
    std::error_code ec;
    fs::path fpath = path_from_utf8(path);
    if (!fs::is_regular_file(fpath, ec) || ec) {
      err = "not a regular file: " + path;
      return false;
    }
    std::ifstream ifs(fpath, std::ios::binary | std::ios::ate);
    if (!ifs) {
      err = "cannot open file: " + path;
      return false;
    }
    auto end_pos = ifs.tellg();
    if (end_pos <= 0 || static_cast<uint64_t>(end_pos) > 4ULL * 1024ULL * 1024ULL * 1024ULL) {
      err = "empty or oversized file: " + path;
      return false;
    }
    owned.resize(static_cast<size_t>(end_pos));
    ifs.seekg(0, std::ios::beg);
    if (!ifs.read(reinterpret_cast<char *>(owned.data()), end_pos)) {
      err = "read failed: " + path;
      return false;
    }
    data = owned.data();
    size = owned.size();
    mapped = false;
    return true;
#endif
  }
};

/* -------------------------------------------------------------------- */
/* ByteSpan (points into MappedFile or owned buffer)                     */

struct ByteSpan {
  const uint8_t *data = nullptr;
  size_t size = 0;
  bool empty() const { return data == nullptr || size == 0; }
};

/* -------------------------------------------------------------------- */
/* Base64 & URI helpers                                                  */

inline bool decode_base64(std::string_view input, std::vector<uint8_t> &out)
{
  static const int8_t kTable[256] = {
      -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
      -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
      -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,62,-1,-1,-1,63,
      52,53,54,55,56,57,58,59,60,61,-1,-1,-1,-1,-1,-1,
      -1, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9,10,11,12,13,14,
      15,16,17,18,19,20,21,22,23,24,25,-1,-1,-1,-1,-1,
      -1,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,
      41,42,43,44,45,46,47,48,49,50,51,-1,-1,-1,-1,-1,
      -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
      -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
      -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
      -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
      -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
      -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
      -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
      -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
  };
  out.clear();
  out.reserve((input.size() * 3) / 4 + 4);
  uint32_t val = 0;
  int valb = -8;
  for (unsigned char c : input) {
    if (c == '=') break;
    int8_t d = kTable[c];
    if (d == -1) continue;
    val = (val << 6) | uint32_t(d);
    valb += 6;
    if (valb >= 0) {
      out.push_back(uint8_t((val >> valb) & 0xFF));
      valb -= 8;
    }
  }
  return true;
}

inline std::string url_unquote(std::string_view uri)
{
  std::string out;
  out.reserve(uri.size());
  for (size_t i = 0; i < uri.size(); ++i) {
    if (uri[i] == '%' && i + 2 < uri.size()) {
      auto hex = [](char ch) -> int {
        if (ch >= '0' && ch <= '9') return ch - '0';
        if (ch >= 'a' && ch <= 'f') return 10 + (ch - 'a');
        if (ch >= 'A' && ch <= 'F') return 10 + (ch - 'A');
        return -1;
      };
      int hi = hex(uri[i + 1]);
      int lo = hex(uri[i + 2]);
      if (hi >= 0 && lo >= 0) {
        out.push_back(char((hi << 4) | lo));
        i += 2;
        continue;
      }
    }
    out.push_back(uri[i]);
  }
  return out;
}

inline bool resolve_confined_uri(const std::string &model_path,
                                 const std::string &uri,
                                 std::string &out_path)
{
  if (uri.empty() || uri.find('\0') != std::string::npos) return false;
  if (uri.find("://") != std::string::npos) return false;
  std::string rel = url_unquote(uri);
  if (rel.empty() || rel.find('\0') != std::string::npos) return false;
  for (char &c : rel) {
    if (c == '\\') c = '/';
  }
  if (rel[0] == '/') return false;
  /* Reject Windows drive-letter prefixes (e.g. C:/foo or C:foo) on all platforms. */
  if (rel.size() >= 2 &&
      ((rel[0] >= 'A' && rel[0] <= 'Z') || (rel[0] >= 'a' && rel[0] <= 'z')) &&
      rel[1] == ':')
  {
    return false;
  }

  namespace fs = std::filesystem;
  fs::path rel_p = path_from_utf8(rel);
  if (rel_p.is_absolute() || rel_p.has_root_name() || rel_p.has_root_directory()) {
    return false;
  }

  std::error_code ec;
  fs::path parent = path_from_utf8(model_path).parent_path();
  fs::path base_dir;
  if (!parent.empty()) {
    base_dir = fs::weakly_canonical(parent, ec);
  }
  else {
    fs::path cwd = fs::current_path(ec);
    if (!ec && !cwd.empty()) {
      base_dir = fs::weakly_canonical(cwd, ec);
    }
  }
  if (ec || base_dir.empty()) return false;

  auto is_strictly_inside = [](const fs::path &base, const fs::path &cand) -> bool {
    auto bi = base.begin();
    auto ti = cand.begin();
    for (; bi != base.end(); ++bi) {
      if (bi->empty()) continue;
      if (ti == cand.end() || *bi != *ti) return false;
      ++ti;
    }
    while (ti != cand.end() && (ti->empty() || *ti == ".")) ++ti;
    return ti != cand.end();
  };

  /* Lexical confinement check first: never touch paths outside base_dir on disk/SMB. */
  fs::path lex_target = (base_dir / rel_p).lexically_normal();
  if (!is_strictly_inside(base_dir, lex_target)) return false;

  /* Resolve symlinks and verify canonical target remains strictly inside base_dir. */
  fs::path target = fs::weakly_canonical(lex_target, ec);
  if (ec || target.empty()) return false;
  if (!is_strictly_inside(base_dir, target)) return false;

  out_path = utf8_from_path(target);
  return true;
}

/* -------------------------------------------------------------------- */
/* Fast header-only image info (PNG / JPEG / WebP / KTX2)                */

struct ImageHeaderInfo {
  bool valid = false;
  std::string format; /* "png", "jpeg", "webp", "ktx2", "" */
  int width = 0;
  int height = 0;
  int channels = 0;
  int bit_depth = 8;
  bool has_alpha = false;
  bool is_cmyk = false;
  int mip_levels = 1;
  uint32_t ktx2_vk_format = 0;
  uint32_t ktx2_supercompression = 0;
};

inline ImageHeaderInfo inspect_image_header(const uint8_t *data, size_t size)
{
  ImageHeaderInfo info{};
  if (data == nullptr || size < 12) return info;

  /* PNG */
  static const uint8_t kPngSig[8] = {0x89, 'P', 'N', 'G', 0x0D, 0x0A, 0x1A, 0x0A};
  if (size >= 26 && std::memcmp(data, kPngSig, 8) == 0 &&
      std::memcmp(data + 12, "IHDR", 4) == 0)
  {
    uint32_t pw = read_u32_be(data + 16);
    uint32_t ph = read_u32_be(data + 20);
    if (pw == 0 || ph == 0 || pw > 65536U || ph > 65536U) return info;
    info.valid = true;
    info.format = "png";
    info.width = int(pw);
    info.height = int(ph);
    info.bit_depth = data[24];
    uint8_t color_type = data[25];
    switch (color_type) {
      case 0: info.channels = 1; info.has_alpha = false; break;
      case 2: info.channels = 3; info.has_alpha = false; break;
      case 3: info.channels = 3; info.has_alpha = false; break;
      case 4: info.channels = 2; info.has_alpha = true; break;
      case 6: info.channels = 4; info.has_alpha = true; break;
      default: info.channels = 3; break;
    }
    /* Scan early chunks for tRNS (palette/grayscale/RGB transparency). */
    if (!info.has_alpha) {
      size_t off = 8;
      int chunks = 0;
      while (off + 12 <= size && chunks < 128) {
        uint32_t clen = read_u32_be(data + off);
        if (std::memcmp(data + off + 4, "tRNS", 4) == 0) {
          info.has_alpha = true;
          info.channels = (info.channels == 1) ? 2 : 4;
          break;
        }
        if (std::memcmp(data + off + 4, "IDAT", 4) == 0 ||
            std::memcmp(data + off + 4, "IEND", 4) == 0)
        {
          break;
        }
        if (clen > size - off - 12) break;
        off += 12 + size_t(clen);
        chunks++;
      }
    }
    return info;
  }

  /* JPEG */
  if (data[0] == 0xFF && data[1] == 0xD8) {
    size_t pos = 2;
    while (pos + 4 <= size) {
      while (pos < size && data[pos] != 0xFF) pos++;
      while (pos < size && data[pos] == 0xFF) pos++;
      if (pos >= size) break;
      uint8_t marker = data[pos++];
      if (marker == 0xD9 || marker == 0xDA) break;
      if (marker == 0x01 || (marker >= 0xD0 && marker <= 0xD7)) continue;
      if (pos + 2 > size) break;
      uint16_t seg_len = read_u16_be(data + pos);
      if (seg_len < 2 || pos + seg_len > size) break;
      bool is_sof = ((marker >= 0xC0 && marker <= 0xC3) ||
                     (marker >= 0xC5 && marker <= 0xC7) ||
                     (marker >= 0xC9 && marker <= 0xCB) ||
                     (marker >= 0xCD && marker <= 0xCF));
      if (is_sof && seg_len >= 8) {
        uint16_t jh = read_u16_be(data + pos + 3);
        uint16_t jw = read_u16_be(data + pos + 5);
        if (jw == 0 || jh == 0) return info;
        info.valid = true;
        info.format = "jpeg";
        info.bit_depth = data[pos + 2];
        info.height = int(jh);
        info.width = int(jw);
        info.channels = data[pos + 7];
        info.has_alpha = false;
        info.is_cmyk = (info.channels == 4);
        return info;
      }
      pos += seg_len;
    }
    return info;
  }

  /* WebP */
  if (size >= 30 && std::memcmp(data, "RIFF", 4) == 0 && std::memcmp(data + 8, "WEBP", 4) == 0) {
    if (std::memcmp(data + 12, "VP8X", 4) == 0) {
      uint32_t ww = 1U + (uint32_t(data[24]) | (uint32_t(data[25]) << 8) | (uint32_t(data[26]) << 16));
      uint32_t wh = 1U + (uint32_t(data[27]) | (uint32_t(data[28]) << 8) | (uint32_t(data[29]) << 16));
      if (ww == 0 || wh == 0 || ww > 65536U || wh > 65536U) return info;
      info.valid = true;
      info.format = "webp";
      info.has_alpha = (data[20] & 0x10) != 0;
      info.width = int(ww);
      info.height = int(wh);
      info.channels = info.has_alpha ? 4 : 3;
      return info;
    }
    if (std::memcmp(data + 12, "VP8 ", 4) == 0 && data[23] == 0x9D && data[24] == 0x01 && data[25] == 0x2A) {
      uint32_t ww = read_u16_le(data + 26) & 0x3FFFU;
      uint32_t wh = read_u16_le(data + 28) & 0x3FFFU;
      if (ww == 0 || wh == 0) return info;
      info.valid = true;
      info.format = "webp";
      info.width = int(ww);
      info.height = int(wh);
      info.channels = 3;
      info.has_alpha = false;
      return info;
    }
    if (std::memcmp(data + 12, "VP8L", 4) == 0 && size >= 25 && data[20] == 0x2F) {
      uint32_t bits = read_u32_le(data + 21);
      info.valid = true;
      info.format = "webp";
      info.width = int((bits & 0x3FFFU) + 1U);
      info.height = int(((bits >> 14) & 0x3FFFU) + 1U);
      info.has_alpha = ((bits >> 28) & 1U) != 0;
      info.channels = info.has_alpha ? 4 : 3;
      return info;
    }
  }

  /* KTX2 / BasisU */
  static const uint8_t kKtx2Sig[12] = {0xAB, 'K', 'T', 'X', ' ', '2', '0', 0xBB, 0x0D, 0x0A, 0x1A, 0x0A};
  if (size >= 48 && std::memcmp(data, kKtx2Sig, 12) == 0) {
    uint32_t kw = read_u32_le(data + 20);
    uint32_t kh = read_u32_le(data + 24);
    if (kw == 0 || kh == 0 || kw > 65536U || kh > 65536U) return info;
    info.valid = true;
    info.format = "ktx2";
    info.ktx2_vk_format = read_u32_le(data + 12);
    info.width = int(kw);
    info.height = int(kh);
    uint32_t ml = read_u32_le(data + 40);
    info.mip_levels = (ml == 0) ? 1 : int(std::min<uint32_t>(ml, 32U));
    info.ktx2_supercompression = read_u32_le(data + 44);
    info.channels = 4;
    info.has_alpha = true;
    return info;
  }

  return info;
}

/* -------------------------------------------------------------------- */
/* Matrix 4x4 (column-major, glTF convention)                            */

struct Mat4 {
  float m[16] = {
      1, 0, 0, 0,
      0, 1, 0, 0,
      0, 0, 1, 0,
      0, 0, 0, 1,
  };

  static Mat4 identity() { return Mat4{}; }

  static Mat4 mul(const Mat4 &a, const Mat4 &b)
  {
    Mat4 r{};
    for (int col = 0; col < 4; ++col) {
      for (int row = 0; row < 4; ++row) {
        r.m[col * 4 + row] =
            a.m[0 * 4 + row] * b.m[col * 4 + 0] +
            a.m[1 * 4 + row] * b.m[col * 4 + 1] +
            a.m[2 * 4 + row] * b.m[col * 4 + 2] +
            a.m[3 * 4 + row] * b.m[col * 4 + 3];
      }
    }
    return r;
  }

  static Mat4 from_trs(const float t[3], const float q[4], const float s[3])
  {
    float x = q[0], y = q[1], z = q[2], w = q[3];
    float len = std::sqrt(x * x + y * y + z * z + w * w);
    if (len > 1e-12f) {
      x /= len; y /= len; z /= len; w /= len;
    }
    else {
      x = y = z = 0.0f; w = 1.0f;
    }
    float xx = x * x, yy = y * y, zz = z * z;
    float xy = x * y, xz = x * z, yz = y * z;
    float wx = w * x, wy = w * y, wz = w * z;

    Mat4 r{};
    r.m[0] = (1.0f - 2.0f * (yy + zz)) * s[0];
    r.m[1] = (2.0f * (xy + wz)) * s[0];
    r.m[2] = (2.0f * (xz - wy)) * s[0];
    r.m[3] = 0.0f;

    r.m[4] = (2.0f * (xy - wz)) * s[1];
    r.m[5] = (1.0f - 2.0f * (xx + zz)) * s[1];
    r.m[6] = (2.0f * (yz + wx)) * s[1];
    r.m[7] = 0.0f;

    r.m[8] = (2.0f * (xz + wy)) * s[2];
    r.m[9] = (2.0f * (yz - wx)) * s[2];
    r.m[10] = (1.0f - 2.0f * (xx + yy)) * s[2];
    r.m[11] = 0.0f;

    r.m[12] = t[0];
    r.m[13] = t[1];
    r.m[14] = t[2];
    r.m[15] = 1.0f;
    return r;
  }

  float det3() const
  {
    return m[0] * (m[5] * m[10] - m[6] * m[9]) -
           m[4] * (m[1] * m[10] - m[2] * m[9]) +
           m[8] * (m[1] * m[6] - m[2] * m[5]);
  }

  inline void transform_point(float x, float y, float z, float &ox, float &oy, float &oz) const
  {
    ox = m[0] * x + m[4] * y + m[8] * z + m[12];
    oy = m[1] * x + m[5] * y + m[9] * z + m[13];
    oz = m[2] * x + m[6] * y + m[10] * z + m[14];
  }

  inline bool is_identity() const
  {
    return m[0] == 1.0f && m[1] == 0.0f && m[2] == 0.0f && m[3] == 0.0f &&
           m[4] == 0.0f && m[5] == 1.0f && m[6] == 0.0f && m[7] == 0.0f &&
           m[8] == 0.0f && m[9] == 0.0f && m[10] == 1.0f && m[11] == 0.0f &&
           m[12] == 0.0f && m[13] == 0.0f && m[14] == 0.0f && m[15] == 1.0f;
  }
};

/* -------------------------------------------------------------------- */
/* Pluggable Draco & Meshopt decoder callbacks                           */

struct DecodedDracoPrimitive {
  enum NormalizedBit : uint32_t {
    NORM_POSITION = 1u << 0,
    NORM_NORMAL = 1u << 1,
    NORM_TEXCOORD0 = 1u << 2,
    NORM_TEXCOORD1 = 1u << 3,
    NORM_COLOR0 = 1u << 4,
    NORM_WEIGHTS0 = 1u << 5,
    NORM_TANGENT = 1u << 6,
    NORM_WEIGHTS1 = 1u << 7,
  };

  bool ok = false;
  uint32_t vertex_count = 0;
  std::vector<uint32_t> indices;
  std::vector<float> positions;      /* 3 * vertex_count */
  std::vector<float> normals;        /* 3 * vertex_count (optional) */
  std::vector<float> texcoord0;      /* 2 * vertex_count (optional) */
  std::vector<float> texcoord1;      /* 2 * vertex_count (optional) */
  std::vector<float> color0;         /* 4 * vertex_count (optional) */
  std::vector<uint16_t> joints0;     /* 4 * vertex_count (optional) */
  std::vector<float> weights0;       /* 4 * vertex_count (optional) */
  std::vector<float> tangents;       /* 4 * vertex_count (optional) */
  std::vector<uint16_t> joints1;     /* 4 * vertex_count (optional) */
  std::vector<float> weights1;       /* 4 * vertex_count (optional) */
  uint32_t draco_normalized_mask = 0;
  std::string error;
};

struct DecoderHooks {
  /* Decode EXT_meshopt_compression bufferView into `out` (`count * stride` bytes). */
  std::function<bool(const uint8_t *src,
                     size_t src_len,
                     size_t count,
                     size_t stride,
                     std::string_view mode,
                     std::string_view filter,
                     std::vector<uint8_t> &out,
                     std::string &err)>
      meshopt_decode;

  /* Decode KHR_draco_mesh_compression payload using primitive's `attributes` attr_name -> draco_id map. */
  std::function<bool(const uint8_t *src,
                     size_t src_len,
                     const std::unordered_map<std::string, int> &attr_ids,
                     DecodedDracoPrimitive &out)>
      draco_decode;
};

/* -------------------------------------------------------------------- */
/* Parsed Document                                                       */

struct Document {
  std::string filepath;
  bool is_glb = false;
  MappedFile file;
  Json json;
  ByteSpan glb_bin;

  /* Resolved buffer byte spans (indices match json["buffers"]). */
  std::vector<ByteSpan> buffers;
  std::vector<std::vector<uint8_t>> owned_buffers;
  std::vector<MappedFile> external_files;

  /* Unpacked EXT_meshopt_compression bufferViews (indexed by bufferView index). */
  std::vector<std::vector<uint8_t>> unpacked_views;
  std::vector<uint8_t> unpacked_view_ready; /* 0 = none, 1 = ok, 2 = failed */
  std::vector<uint8_t> unpacked_view_is_exp;

  std::string error;
  std::vector<std::string> notes;

  bool load(const std::string &path, const DecoderHooks *hooks = nullptr)
  try {
    filepath = path;
    is_glb = false;
    glb_bin = {};
    json = Json{};
    buffers.clear();
    owned_buffers.clear();
    external_files.clear();
    unpacked_views.clear();
    unpacked_view_ready.clear();
    unpacked_view_is_exp.clear();
    error.clear();
    notes.clear();
    if (!file.open(path, error)) {
      return false;
    }
    const uint8_t *p = file.data;
    size_t sz = file.size;

    const char *json_ptr = nullptr;
    size_t json_len = 0;

    if (sz >= 20 && std::memcmp(p, "glTF", 4) == 0) {
      is_glb = true;
      uint32_t ver = read_u32_le(p + 4);
      uint32_t total = read_u32_le(p + 8);
      if (ver != 2) {
        error = "unsupported GLB version";
        return false;
      }
      if (total > sz || total < 20) {
        error = "truncated GLB header";
        return false;
      }
      uint32_t c0_len = read_u32_le(p + 12);
      if (std::memcmp(p + 16, "JSON", 4) != 0) {
        error = "GLB first chunk is not JSON";
        return false;
      }
      if (c0_len > kMaxJsonBytes || 20ULL + c0_len > total) {
        error = "truncated or oversized GLB JSON chunk";
        return false;
      }
      json_ptr = reinterpret_cast<const char *>(p + 20);
      json_len = c0_len;
      size_t off = 20ULL + c0_len;
      if (off + 8 <= total) {
        uint32_t c1_len = read_u32_le(p + off);
        if (std::memcmp(p + off + 4, "BIN\0", 4) == 0) {
          if (off + 8ULL + c1_len > total) {
            error = "truncated GLB BIN chunk";
            return false;
          }
          glb_bin = ByteSpan{p + off + 8, c1_len};
        }
      }
    }
    else {
      is_glb = false;
      if (sz > kMaxJsonBytes) {
        error = "glTF JSON exceeds 64 MiB limit";
        return false;
      }
      size_t start = 0;
      if (sz >= 3 && p[0] == 0xEF && p[1] == 0xBB && p[2] == 0xBF) start = 3;
      json_ptr = reinterpret_cast<const char *>(p + start);
      json_len = sz - start;
    }

    try {
      json = Json::parse(json_ptr, json_ptr + json_len);
    }
    catch (const std::exception &ex) {
      error = std::string("invalid JSON: ") + ex.what();
      return false;
    }

    if (!json.is_object() || !json.contains("asset") || !json["asset"].is_object()) {
      error = "not a glTF 2.0 file (missing asset)";
      return false;
    }
    std::string ver = json_str(json["asset"], "version");
    if (ver != "2.0") {
      error = "unsupported glTF version: " + ver;
      return false;
    }

    /* Resolve buffers. */
    if (json.contains("buffers") && json["buffers"].is_array()) {
      const auto &jbufs = json["buffers"];
      buffers.resize(jbufs.size());
      owned_buffers.resize(jbufs.size());
      external_files.resize(jbufs.size());
      for (size_t i = 0; i < jbufs.size(); ++i) {
        const auto &jb = jbufs[i];
        if (!jb.is_object()) continue;
        if (!jb.contains("uri")) {
          if (i == 0 && !glb_bin.empty()) {
            buffers[i] = glb_bin;
          }
        }
        else if (jb["uri"].is_string()) {
          const std::string uri = jb["uri"].get<std::string>();
          if (uri.rfind("data:", 0) == 0) {
            size_t sep = uri.find(";base64,");
            if (sep == std::string::npos) {
              error = "malformed data: URI in buffer " + std::to_string(i);
              return false;
            }
            decode_base64(std::string_view(uri).substr(sep + 8), owned_buffers[i]);
            buffers[i] = ByteSpan{owned_buffers[i].data(), owned_buffers[i].size()};
          }
          else {
            std::string resolved;
            if (!resolve_confined_uri(filepath, uri, resolved)) {
              error = "buffer URI escapes model folder: " + uri;
              return false;
            }
            std::string ferr;
            if (!external_files[i].open(resolved, ferr)) {
              error = "cannot read external buffer: " + uri;
              return false;
            }
            buffers[i] = ByteSpan{external_files[i].data, external_files[i].size};
          }
        }
        /* Clamp loaded buffer span to declared byteLength (strips trailing GLB BIN padding). */
        int64_t decl_len = json_i64(jb, "byteLength", -1);
        if (!buffers[i].empty() && decl_len >= 0 && uint64_t(decl_len) < buffers[i].size) {
          buffers[i].size = static_cast<size_t>(decl_len);
        }
      }
    }

    /* Decode EXT_meshopt_compression / KHR_meshopt_compression bufferViews if present. */
    if (json.contains("bufferViews") && json["bufferViews"].is_array()) {
      const auto &jviews = json["bufferViews"];
      unpacked_views.resize(jviews.size());
      unpacked_view_ready.assign(jviews.size(), 0);
      unpacked_view_is_exp.assign(jviews.size(), 0);
      size_t total_decoded = 0;
      for (size_t vi = 0; vi < jviews.size(); ++vi) {
        const auto &jv = jviews[vi];
        if (!jv.is_object() || !jv.contains("extensions") || !jv["extensions"].is_object()) continue;
        const auto &exts = jv["extensions"];
        const Json *mo = nullptr;
        if (exts.contains("EXT_meshopt_compression") && exts["EXT_meshopt_compression"].is_object()) {
          mo = &exts["EXT_meshopt_compression"];
        }
        else if (exts.contains("KHR_meshopt_compression") && exts["KHR_meshopt_compression"].is_object()) {
          mo = &exts["KHR_meshopt_compression"];
        }
        if (mo == nullptr) continue;
        if (!hooks || !hooks->meshopt_decode) {
          unpacked_view_ready[vi] = 2;
          continue;
        }
        int bi = json_int(*mo, "buffer", -1);
        int64_t boff = json_i64(*mo, "byteOffset", 0);
        int64_t blen = json_i64(*mo, "byteLength", 0);
        int64_t stride = json_i64(*mo, "byteStride", 0);
        int64_t count = json_i64(*mo, "count", -1);
        std::string mode = json_str(*mo, "mode");
        std::string filter = json_str(*mo, "filter", "NONE");
        if (bi < 0 || size_t(bi) >= buffers.size() || boff < 0 || blen <= 0 || stride <= 0 ||
            count < 0)
        {
          unpacked_view_ready[vi] = 2;
          continue;
        }
        std::string verr;
        if (!validate_meshopt_params(size_t(count), size_t(stride), mode, filter, verr)) {
          unpacked_view_ready[vi] = 2;
          notes.push_back("meshopt view " + std::to_string(vi) + ": " + verr);
          continue;
        }
        size_t decoded_sz = size_t(count) * size_t(stride);
        if (decoded_sz > kMaxDecodedBytes || decoded_sz > kMaxDecodedBytes - total_decoded) {
          error = "meshopt decoded size exceeds safety cap";
          return false;
        }
        const ByteSpan &buf = buffers[size_t(bi)];
        if (uint64_t(boff) > buf.size || uint64_t(blen) > buf.size - uint64_t(boff)) {
          unpacked_view_ready[vi] = 2;
          continue;
        }
        std::string merr;
        if (hooks->meshopt_decode(buf.data + size_t(boff),
                                  size_t(blen),
                                  size_t(count),
                                  size_t(stride),
                                  mode,
                                  filter,
                                  unpacked_views[vi],
                                  merr))
        {
          unpacked_view_ready[vi] = 1;
          unpacked_view_is_exp[vi] = (filter == "EXPONENTIAL") ? 1 : 0;
          total_decoded += decoded_sz;
        }
        else {
          unpacked_view_ready[vi] = 2;
          notes.push_back("meshopt view " + std::to_string(vi) + ": " + merr);
        }
      }
    }

    return true;
  }
  catch (const std::exception &ex) {
    error = std::string("failed to load glTF: ") + ex.what();
    return false;
  }

  /* Resolve a bufferView's raw byte span and byteStride. */
  bool get_buffer_view(int view_idx, ByteSpan &span, int &byte_stride, bool &is_exp, std::string &err) const
  {
    is_exp = false;
    byte_stride = 0;
    if (!json.contains("bufferViews") || !json["bufferViews"].is_array() ||
        view_idx < 0 || size_t(view_idx) >= json["bufferViews"].size())
    {
      err = "bufferView index out of range";
      return false;
    }
    const auto &jv = json["bufferViews"][size_t(view_idx)];
    if (!jv.is_object()) {
      err = "malformed bufferView";
      return false;
    }
    if (size_t(view_idx) < unpacked_view_ready.size() && unpacked_view_ready[size_t(view_idx)] != 0) {
      if (unpacked_view_ready[size_t(view_idx)] != 1) {
        err = "meshopt bufferView failed to decode";
        return false;
      }
      const auto &uv = unpacked_views[size_t(view_idx)];
      span = ByteSpan{uv.data(), uv.size()};
      if (jv.contains("extensions") && jv["extensions"].is_object()) {
        const auto &exts = jv["extensions"];
        const Json *mo = nullptr;
        if (exts.contains("EXT_meshopt_compression") && exts["EXT_meshopt_compression"].is_object()) {
          mo = &exts["EXT_meshopt_compression"];
        }
        else if (exts.contains("KHR_meshopt_compression") && exts["KHR_meshopt_compression"].is_object()) {
          mo = &exts["KHR_meshopt_compression"];
        }
        if (mo != nullptr) {
          byte_stride = json_int(*mo, "byteStride", 0);
        }
      }
      is_exp = (unpacked_view_is_exp[size_t(view_idx)] != 0);
      return true;
    }
    int bi = json_int(jv, "buffer", -1);
    int64_t off = json_i64(jv, "byteOffset", 0);
    int64_t len = json_i64(jv, "byteLength", 0);
    byte_stride = json_int(jv, "byteStride", 0);
    if (bi < 0 || size_t(bi) >= buffers.size() || off < 0 || len < 0 || byte_stride < 0 || byte_stride > 4096) {
      err = "bad bufferView parameters";
      return false;
    }
    const ByteSpan &buf = buffers[size_t(bi)];
    if (uint64_t(off) > buf.size || uint64_t(len) > buf.size - uint64_t(off)) {
      err = "bufferView out of buffer bounds";
      return false;
    }
    span = ByteSpan{(len > 0) ? (buf.data + size_t(off)) : nullptr, size_t(len)};
    return true;
  }

  /* Read raw image bytes (GLB bufferView, data: URI, or confined external file). */
  bool get_image_bytes(int image_idx,
                       ByteSpan &out_span,
                       std::vector<uint8_t> &scratch,
                       std::string &out_mime,
                       std::string &out_name) const
  {
    out_span = {};
    out_mime.clear();
    out_name.clear();
    if (!json.contains("images") || !json["images"].is_array() ||
        image_idx < 0 || size_t(image_idx) >= json["images"].size())
    {
      return false;
    }
    const auto &ji = json["images"][size_t(image_idx)];
    if (!ji.is_object()) return false;
    out_mime = json_str(ji, "mimeType");
    out_name = json_str(ji, "name");
    if (ji.contains("bufferView") && ji["bufferView"].is_number_integer()) {
      int vi = json_int(ji, "bufferView", -1);
      int stride = 0;
      bool is_exp = false;
      std::string err;
      if (!get_buffer_view(vi, out_span, stride, is_exp, err)) {
        return false;
      }
      return !out_span.empty();
    }
    if (ji.contains("uri") && ji["uri"].is_string()) {
      const std::string uri = ji["uri"].get<std::string>();
      if (out_name.empty() && uri.rfind("data:", 0) != 0) {
        out_name = utf8_from_path(path_from_utf8(uri).filename());
      }
      if (uri.rfind("data:", 0) == 0) {
        size_t sep = uri.find(";base64,");
        if (sep == std::string::npos) return false;
        if (out_mime.empty() && sep > 5) {
          out_mime = uri.substr(5, sep - 5);
        }
        decode_base64(std::string_view(uri).substr(sep + 8), scratch);
        out_span = ByteSpan{scratch.data(), scratch.size()};
        return !out_span.empty();
      }
      std::string resolved;
      if (!resolve_confined_uri(filepath, uri, resolved)) {
        return false;
      }
      namespace fs = std::filesystem;
      std::error_code ec;
      fs::path fpath = path_from_utf8(resolved);
      if (!fs::is_regular_file(fpath, ec) || ec) return false;
      std::ifstream ifs(fpath, std::ios::binary | std::ios::ate);
      if (!ifs) return false;
      auto sz = ifs.tellg();
      if (sz <= 0 || uint64_t(sz) > 256ULL * 1024ULL * 1024ULL) return false;
      scratch.resize(size_t(sz));
      ifs.seekg(0, std::ios::beg);
      if (!ifs.read(reinterpret_cast<char *>(scratch.data()), sz)) return false;
      out_span = ByteSpan{scratch.data(), scratch.size()};
      return true;
    }
    return false;
  }

  /* Decode component to float (handles FLOAT, normalized & unnormalized ints). */
  static inline float decode_component_f32(const uint8_t *p, int comp_type, bool norm)
  {
    switch (comp_type) {
      case COMP_FLOAT:
        return read_f32_le(p);
      case COMP_UBYTE: {
        uint8_t v = *p;
        return norm ? float(v) * (1.0f / 255.0f) : float(v);
      }
      case COMP_BYTE: {
        int8_t v = static_cast<int8_t>(*p);
        return norm ? std::max(float(v) * (1.0f / 127.0f), -1.0f) : float(v);
      }
      case COMP_USHORT: {
        uint16_t v = read_u16_le(p);
        return norm ? float(v) * (1.0f / 65535.0f) : float(v);
      }
      case COMP_SHORT: {
        int16_t v = read_i16_le(p);
        return norm ? std::max(float(v) * (1.0f / 32767.0f), -1.0f) : float(v);
      }
      case COMP_UINT:
        return float(read_u32_le(p));
      default:
        return 0.0f;
    }
  }

  /* Read accessor as flat float32 array (`count * width`), supporting sparse accessors & direct memcpy fast path. */
  bool read_accessor_f32(int acc_idx, std::vector<float> &out, int &out_width, uint32_t &out_count, std::string &err) const
  {
    out.clear();
    out_width = 0;
    out_count = 0;
    if (!json.contains("accessors") || !json["accessors"].is_array() ||
        acc_idx < 0 || size_t(acc_idx) >= json["accessors"].size())
    {
      err = "accessor index out of range";
      return false;
    }
    const auto &ja = json["accessors"][size_t(acc_idx)];
    if (!ja.is_object()) {
      err = "malformed accessor";
      return false;
    }
    int64_t count = json_i64(ja, "count", -1);
    int comp_type = json_int(ja, "componentType", 0);
    std::string type_str = json_str(ja, "type");
    bool norm = json_bool(ja, "normalized", false);
    int width = accessor_type_width(type_str);
    int comp_sz = component_byte_size(comp_type);
    if (count < 0 || count > int64_t(kMaxAccessorCount) || width <= 0 || comp_sz <= 0) {
      err = "invalid accessor metadata";
      return false;
    }
    out_width = width;
    out_count = uint32_t(count);

    /* glTF 2.0 §3.6.2.4: MAT2/MAT3 columns narrower than 4 bytes are padded to 4-byte boundaries. */
    int mat_cols = 0;
    int mat_rows = 0;
    size_t mat_col_stride = 0;
    size_t elem_bytes = size_t(width * comp_sz);
    if (type_str == "MAT2" && comp_sz == 1) {
      mat_cols = 2; mat_rows = 2; mat_col_stride = 4; elem_bytes = 8;
    }
    else if (type_str == "MAT3" && comp_sz < 4) {
      mat_cols = 3; mat_rows = 3; mat_col_stride = (size_t(3 * comp_sz) + 3U) & ~size_t(3);
      elem_bytes = 3 * mat_col_stride;
    }

    size_t total_floats = size_t(count) * size_t(width);
    if (total_floats > kMaxDecodedBytes / sizeof(float)) {
      err = "accessor decoded size exceeds cap";
      return false;
    }

    if (ja.contains("bufferView") && ja["bufferView"].is_number_integer()) {
      int vi = json_int(ja, "bufferView", -1);
      int64_t acc_off = json_i64(ja, "byteOffset", 0);
      if (acc_off < 0) {
        err = "negative accessor byteOffset";
        return false;
      }
      ByteSpan bv{};
      int bv_stride = 0;
      bool is_exp = false;
      if (!get_buffer_view(vi, bv, bv_stride, is_exp, err)) return false;
      /* EXT_meshopt_compression EXPONENTIAL filter outputs IEEE-754 float32 (4 bytes/component). */
      if (is_exp && comp_type != COMP_FLOAT) {
        err = "meshopt EXPONENTIAL filter requires FLOAT accessor";
        return false;
      }
      size_t stride = (bv_stride > 0) ? size_t(bv_stride) : elem_bytes;
      if (stride < elem_bytes) {
        err = "bufferView byteStride smaller than element size";
        return false;
      }
      if (count > 0) {
        size_t span_need = size_t(count - 1) * stride + elem_bytes;
        if (uint64_t(acc_off) > bv.size || span_need > bv.size - size_t(acc_off)) {
          err = "accessor reads past bufferView";
          return false;
        }
      }
      const uint8_t *base = (count > 0) ? (bv.data + size_t(acc_off)) : nullptr;
      out.resize(total_floats);
      const int effective_comp = comp_type;
      const bool effective_norm = is_exp ? false : norm;
      if (effective_comp == COMP_FLOAT && stride == elem_bytes && mat_cols == 0) {
        if (total_floats > 0) {
          std::memcpy(out.data(), base, total_floats * sizeof(float));
        }
      }
      else if (mat_cols > 0) {
        for (size_t i = 0; i < size_t(count); ++i) {
          const uint8_t *ep = base + i * stride;
          float *dst = out.data() + i * size_t(width);
          for (int col = 0; col < mat_cols; ++col) {
            const uint8_t *cp = ep + size_t(col) * mat_col_stride;
            for (int row = 0; row < mat_rows; ++row) {
              dst[col * mat_rows + row] =
                  decode_component_f32(cp + size_t(row * comp_sz), effective_comp, effective_norm);
            }
          }
        }
      }
      else {
        for (size_t i = 0; i < size_t(count); ++i) {
          const uint8_t *ep = base + i * stride;
          float *dst = out.data() + i * size_t(width);
          for (int k = 0; k < width; ++k) {
            dst[k] = decode_component_f32(ep + size_t(k * comp_sz), effective_comp, effective_norm);
          }
        }
      }
    }
    else {
      /* glTF 2.0 spec: accessor without bufferView is zero-initialized (commonly with sparse). */
      out.assign(total_floats, 0.0f);
    }

    /* Apply sparse override if present (Diavolo refuses sparse accessors; Angelo supports them!). */
    if (ja.contains("sparse") && ja["sparse"].is_object()) {
      const auto &sp = ja["sparse"];
      int64_t scount = json_i64(sp, "count", -1);
      if (scount < 0 || scount > count || !sp.contains("indices") || !sp.contains("values") ||
          !sp["indices"].is_object() || !sp["values"].is_object())
      {
        err = "malformed sparse accessor";
        return false;
      }
      if (scount > 0) {
        const auto &si = sp["indices"];
        const auto &sv = sp["values"];
        int i_vi = json_int(si, "bufferView", -1);
        int64_t i_off = json_i64(si, "byteOffset", 0);
        int i_comp = json_int(si, "componentType", 0);
        int i_sz = component_byte_size(i_comp);
        int v_vi = json_int(sv, "bufferView", -1);
        int64_t v_off = json_i64(sv, "byteOffset", 0);
        if (i_off < 0 || v_off < 0 || (i_comp != COMP_UBYTE && i_comp != COMP_USHORT && i_comp != COMP_UINT)) {
          err = "invalid sparse indices";
          return false;
        }
        ByteSpan ibv{}, vbv{};
        int istride = 0, vstride = 0;
        bool iexp = false, vexp = false;
        if (!get_buffer_view(i_vi, ibv, istride, iexp, err)) return false;
        if (!get_buffer_view(v_vi, vbv, vstride, vexp, err)) return false;
        if (vexp && comp_type != COMP_FLOAT) {
          err = "sparse meshopt EXPONENTIAL filter requires FLOAT accessor";
          return false;
        }
        size_t i_step = (istride > 0) ? size_t(istride) : size_t(i_sz);
        size_t v_step = (vstride > 0) ? size_t(vstride) : elem_bytes;
        if (i_step < size_t(i_sz) || v_step < elem_bytes) {
          err = "sparse bufferView stride smaller than element size";
          return false;
        }
        size_t i_need = size_t(scount - 1) * i_step + size_t(i_sz);
        size_t v_need = size_t(scount - 1) * v_step + elem_bytes;
        if (uint64_t(i_off) > ibv.size || i_need > ibv.size - size_t(i_off) ||
            uint64_t(v_off) > vbv.size || v_need > vbv.size - size_t(v_off))
        {
          err = "sparse accessor out of bounds";
          return false;
        }
        for (size_t k = 0; k < size_t(scount); ++k) {
          const uint8_t *ip = ibv.data + size_t(i_off) + k * i_step;
          uint32_t idx = 0;
          if (i_comp == COMP_UBYTE) idx = *ip;
          else if (i_comp == COMP_USHORT) idx = read_u16_le(ip);
          else idx = read_u32_le(ip);
          if (idx >= uint32_t(count)) {
            err = "sparse index out of range";
            return false;
          }
          const uint8_t *vp = vbv.data + size_t(v_off) + k * v_step;
          float *dst = out.data() + size_t(idx) * size_t(width);
          if (mat_cols > 0) {
            for (int col = 0; col < mat_cols; ++col) {
              const uint8_t *cp = vp + size_t(col) * mat_col_stride;
              for (int row = 0; row < mat_rows; ++row) {
                dst[col * mat_rows + row] =
                    decode_component_f32(cp + size_t(row * comp_sz), comp_type, vexp ? false : norm);
              }
            }
          }
          else {
            for (int c = 0; c < width; ++c) {
              dst[c] = decode_component_f32(vp + size_t(c * comp_sz), comp_type, vexp ? false : norm);
            }
          }
        }
      }
    }
    return true;
  }

  /* Zero-copy view for tightly packed float32 accessors without sparse overrides; returns nullptr if decode needed. */
  const float *try_view_f32_tight(int acc_idx, int want_width, uint32_t &out_count) const
  {
    out_count = 0;
    if (!json.contains("accessors") || !json["accessors"].is_array() ||
        acc_idx < 0 || size_t(acc_idx) >= json["accessors"].size())
    {
      return nullptr;
    }
    const auto &ja = json["accessors"][size_t(acc_idx)];
    if (!ja.is_object() || ja.contains("sparse") || !ja.contains("bufferView") ||
        !ja["bufferView"].is_number_integer())
    {
      return nullptr;
    }
    int comp_type = json_int(ja, "componentType", 0);
    if (comp_type != COMP_FLOAT) return nullptr;
    if (accessor_type_width(json_str(ja, "type")) != want_width) return nullptr;
    int64_t count = json_i64(ja, "count", -1);
    if (count <= 0 || count > int64_t(kMaxAccessorCount)) return nullptr;
    int vi = json_int(ja, "bufferView", -1);
    int64_t acc_off = json_i64(ja, "byteOffset", 0);
    if (acc_off < 0) return nullptr;
    ByteSpan bv{};
    int bv_stride = 0;
    bool is_exp = false;
    std::string err;
    if (!get_buffer_view(vi, bv, bv_stride, is_exp, err)) return nullptr;
    size_t elem_bytes = size_t(want_width) * sizeof(float);
    if (bv_stride != 0 && size_t(bv_stride) != elem_bytes) return nullptr;
    size_t span_need = size_t(count) * elem_bytes;
    if (uint64_t(acc_off) > bv.size || span_need > bv.size - size_t(acc_off)) return nullptr;
    const uint8_t *ptr = bv.data + size_t(acc_off);
    if ((reinterpret_cast<uintptr_t>(ptr) & (alignof(float) - 1)) != 0) return nullptr;
    out_count = uint32_t(count);
    return reinterpret_cast<const float *>(ptr);
  }

  /* Read SCALAR integer accessor as uint32_t indices. */
  bool read_accessor_u32(int acc_idx, std::vector<uint32_t> &out, std::string &err) const
  {
    out.clear();
    if (!json.contains("accessors") || !json["accessors"].is_array() ||
        acc_idx < 0 || size_t(acc_idx) >= json["accessors"].size())
    {
      err = "index accessor out of range";
      return false;
    }
    const auto &ja = json["accessors"][size_t(acc_idx)];
    if (!ja.is_object()) {
      err = "malformed index accessor";
      return false;
    }
    if (ja.contains("sparse")) {
      err = "sparse index accessor is not supported";
      return false;
    }
    int64_t count = json_i64(ja, "count", -1);
    int comp_type = json_int(ja, "componentType", 0);
    if (count < 0 || count > int64_t(kMaxAccessorCount) ||
        json_str(ja, "type") != "SCALAR" ||
        (comp_type != COMP_UBYTE && comp_type != COMP_USHORT && comp_type != COMP_UINT))
    {
      err = "invalid index accessor metadata";
      return false;
    }
    if (!ja.contains("bufferView") || !ja["bufferView"].is_number_integer()) {
      out.assign(size_t(count), 0);
      return true;
    }
    int vi = json_int(ja, "bufferView", -1);
    int64_t acc_off = json_i64(ja, "byteOffset", 0);
    if (acc_off < 0) {
      err = "negative index byteOffset";
      return false;
    }
    ByteSpan bv{};
    int bv_stride = 0;
    bool is_exp = false;
    if (!get_buffer_view(vi, bv, bv_stride, is_exp, err)) return false;
    size_t comp_sz = size_t(component_byte_size(comp_type));
    size_t stride = (bv_stride > 0) ? size_t(bv_stride) : comp_sz;
    if (stride < comp_sz) {
      err = "bad index stride";
      return false;
    }
    if (count > 0) {
      size_t span_need = size_t(count - 1) * stride + comp_sz;
      if (uint64_t(acc_off) > bv.size || span_need > bv.size - size_t(acc_off)) {
        err = "index accessor out of bounds";
        return false;
      }
    }
    const uint8_t *base = (count > 0) ? (bv.data + size_t(acc_off)) : nullptr;
    out.resize(size_t(count));
    if (comp_type == COMP_UINT && stride == 4) {
      if (count > 0) std::memcpy(out.data(), base, size_t(count) * 4);
    }
    else if (comp_type == COMP_USHORT && stride == 2) {
      for (size_t i = 0; i < size_t(count); ++i) {
        out[i] = read_u16_le(base + i * 2);
      }
    }
    else if (comp_type == COMP_UBYTE && stride == 1) {
      for (size_t i = 0; i < size_t(count); ++i) {
        out[i] = base[i];
      }
    }
    else {
      for (size_t i = 0; i < size_t(count); ++i) {
        const uint8_t *p = base + i * stride;
        if (comp_type == COMP_UBYTE) out[i] = *p;
        else if (comp_type == COMP_USHORT) out[i] = read_u16_le(p);
        else out[i] = read_u32_le(p);
      }
    }
    return true;
  }

  /* Read JOINTS_n accessor (VEC4 of UBYTE or USHORT) as flat uint16_t array (4 * count). */
  bool read_accessor_u16x4(int acc_idx, std::vector<uint16_t> &out, uint32_t &out_count, std::string &err) const
  {
    out.clear();
    out_count = 0;
    if (!json.contains("accessors") || !json["accessors"].is_array() ||
        acc_idx < 0 || size_t(acc_idx) >= json["accessors"].size())
    {
      err = "joints accessor out of range";
      return false;
    }
    const auto &ja = json["accessors"][size_t(acc_idx)];
    if (!ja.is_object()) {
      err = "malformed joints accessor";
      return false;
    }
    int64_t count = json_i64(ja, "count", -1);
    int comp_type = json_int(ja, "componentType", 0);
    if (count < 0 || count > int64_t(kMaxAccessorCount) ||
        json_str(ja, "type") != "VEC4" ||
        (comp_type != COMP_UBYTE && comp_type != COMP_USHORT))
    {
      err = "invalid joints accessor";
      return false;
    }
    out_count = uint32_t(count);
    size_t comp_sz = size_t(component_byte_size(comp_type));
    size_t elem_sz = 4 * comp_sz;
    if (ja.contains("bufferView") && ja["bufferView"].is_number_integer()) {
      int vi = json_int(ja, "bufferView", -1);
      int64_t acc_off = json_i64(ja, "byteOffset", 0);
      ByteSpan bv{};
      int bv_stride = 0;
      bool is_exp = false;
      if (!get_buffer_view(vi, bv, bv_stride, is_exp, err)) return false;
      size_t stride = (bv_stride > 0) ? size_t(bv_stride) : elem_sz;
      if (acc_off < 0 || stride < elem_sz) {
        err = "bad joints accessor offset or stride";
        return false;
      }
      if (count > 0) {
        size_t span_need = size_t(count - 1) * stride + elem_sz;
        if (uint64_t(acc_off) > bv.size || span_need > bv.size - size_t(acc_off)) {
          err = "joints accessor out of bounds";
          return false;
        }
      }
      const uint8_t *base = (count > 0) ? (bv.data + size_t(acc_off)) : nullptr;
      out.resize(size_t(count) * 4);
      for (size_t i = 0; i < size_t(count); ++i) {
        const uint8_t *p = base + i * stride;
        if (comp_type == COMP_UBYTE) {
          out[i * 4 + 0] = p[0];
          out[i * 4 + 1] = p[1];
          out[i * 4 + 2] = p[2];
          out[i * 4 + 3] = p[3];
        }
        else {
          out[i * 4 + 0] = read_u16_le(p + 0);
          out[i * 4 + 1] = read_u16_le(p + 2);
          out[i * 4 + 2] = read_u16_le(p + 4);
          out[i * 4 + 3] = read_u16_le(p + 6);
        }
      }
    }
    else {
      out.assign(size_t(count) * 4, 0);
    }

    if (ja.contains("sparse") && ja["sparse"].is_object()) {
      const auto &sp = ja["sparse"];
      int64_t scount = json_i64(sp, "count", -1);
      if (scount < 0 || scount > count || !sp.contains("indices") || !sp.contains("values") ||
          !sp["indices"].is_object() || !sp["values"].is_object())
      {
        err = "malformed sparse joints accessor";
        return false;
      }
      if (scount > 0) {
        const auto &si = sp["indices"];
        const auto &sv = sp["values"];
        int i_vi = json_int(si, "bufferView", -1);
        int64_t i_off = json_i64(si, "byteOffset", 0);
        int i_comp = json_int(si, "componentType", 0);
        int i_sz = component_byte_size(i_comp);
        int v_vi = json_int(sv, "bufferView", -1);
        int64_t v_off = json_i64(sv, "byteOffset", 0);
        if (i_off < 0 || v_off < 0 || (i_comp != COMP_UBYTE && i_comp != COMP_USHORT && i_comp != COMP_UINT)) {
          err = "invalid sparse joints indices";
          return false;
        }
        ByteSpan ibv{}, vbv{};
        int istride = 0, vstride = 0;
        bool iexp = false, vexp = false;
        if (!get_buffer_view(i_vi, ibv, istride, iexp, err)) return false;
        if (!get_buffer_view(v_vi, vbv, vstride, vexp, err)) return false;
        size_t i_step = (istride > 0) ? size_t(istride) : size_t(i_sz);
        size_t v_step = (vstride > 0) ? size_t(vstride) : elem_sz;
        if (i_step < size_t(i_sz) || v_step < elem_sz) {
          err = "bad sparse joints stride";
          return false;
        }
        size_t i_need = size_t(scount - 1) * i_step + size_t(i_sz);
        size_t v_need = size_t(scount - 1) * v_step + elem_sz;
        if (uint64_t(i_off) > ibv.size || i_need > ibv.size - size_t(i_off) ||
            uint64_t(v_off) > vbv.size || v_need > vbv.size - size_t(v_off))
        {
          err = "sparse joints accessor out of bounds";
          return false;
        }
        for (size_t k = 0; k < size_t(scount); ++k) {
          const uint8_t *ip = ibv.data + size_t(i_off) + k * i_step;
          uint32_t idx = (i_comp == COMP_UBYTE) ? uint32_t(*ip) :
                         (i_comp == COMP_USHORT) ? uint32_t(read_u16_le(ip)) :
                                                   read_u32_le(ip);
          if (idx >= uint32_t(count)) {
            err = "sparse joints index out of range";
            return false;
          }
          const uint8_t *vp = vbv.data + size_t(v_off) + k * v_step;
          if (comp_type == COMP_UBYTE) {
            out[size_t(idx) * 4 + 0] = vp[0];
            out[size_t(idx) * 4 + 1] = vp[1];
            out[size_t(idx) * 4 + 2] = vp[2];
            out[size_t(idx) * 4 + 3] = vp[3];
          }
          else {
            out[size_t(idx) * 4 + 0] = read_u16_le(vp + 0);
            out[size_t(idx) * 4 + 1] = read_u16_le(vp + 2);
            out[size_t(idx) * 4 + 2] = read_u16_le(vp + 4);
            out[size_t(idx) * 4 + 3] = read_u16_le(vp + 6);
          }
        }
      }
    }
    return true;
  }

  /* Compute local matrix for a glTF node. */
  static Mat4 node_local_matrix(const Json &node)
  {
    if (!node.is_object()) return Mat4::identity();
    if (node.contains("matrix") && node["matrix"].is_array() && node["matrix"].size() == 16) {
      Mat4 m{};
      for (int i = 0; i < 16; ++i) {
        const auto &el = node["matrix"][size_t(i)];
        m.m[i] = el.is_number() ? static_cast<float>(el.get<double>()) : 0.0f;
      }
      return m;
    }
    float t[3] = {0, 0, 0};
    float q[4] = {0, 0, 0, 1};
    float s[3] = {1, 1, 1};
    if (node.contains("translation") && node["translation"].is_array() && node["translation"].size() == 3) {
      for (int i = 0; i < 3; ++i) {
        const auto &el = node["translation"][size_t(i)];
        if (el.is_number()) t[i] = static_cast<float>(el.get<double>());
      }
    }
    if (node.contains("rotation") && node["rotation"].is_array() && node["rotation"].size() == 4) {
      for (int i = 0; i < 4; ++i) {
        const auto &el = node["rotation"][size_t(i)];
        if (el.is_number()) q[i] = static_cast<float>(el.get<double>());
      }
    }
    if (node.contains("scale") && node["scale"].is_array() && node["scale"].size() == 3) {
      for (int i = 0; i < 3; ++i) {
        const auto &el = node["scale"][size_t(i)];
        if (el.is_number()) s[i] = static_cast<float>(el.get<double>());
      }
    }
    return Mat4::from_trs(t, q, s);
  }
};

/* Expand triangle strip / fan into triangle list indices (glTF primitive modes 4, 5, 6). */
inline bool expand_primitive_triangles(int mode, const std::vector<uint32_t> &raw, std::vector<uint32_t> &tris)
{
  tris.clear();
  if (mode == 4) {
    size_t n = (raw.size() / 3) * 3;
    tris.assign(raw.begin(), raw.begin() + ptrdiff_t(n));
    return true;
  }
  if (mode == 5) {
    if (raw.size() < 3) return true;
    tris.reserve((raw.size() - 2) * 3);
    for (size_t i = 0; i + 2 < raw.size(); ++i) {
      if ((i & 1) == 0) {
        tris.push_back(raw[i]);
        tris.push_back(raw[i + 1]);
        tris.push_back(raw[i + 2]);
      }
      else {
        tris.push_back(raw[i + 1]);
        tris.push_back(raw[i]);
        tris.push_back(raw[i + 2]);
      }
    }
    return true;
  }
  if (mode == 6) {
    if (raw.size() < 3) return true;
    tris.reserve((raw.size() - 2) * 3);
    for (size_t i = 1; i + 1 < raw.size(); ++i) {
      tris.push_back(raw[0]);
      tris.push_back(raw[i]);
      tris.push_back(raw[i + 1]);
    }
    return true;
  }
  return false;
}

}  // namespace angelo::gltf
