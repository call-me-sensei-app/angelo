/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "angelo_lite_decoders.hh"

#include <algorithm>
#include <cstring>

#include <draco/compression/decode.h>
#include <draco/core/decoder_buffer.h>
#include <draco/mesh/mesh.h>
#include <meshoptimizer.h>

namespace angelo::lite {

using namespace angelo::gltf;

namespace {

static bool decode_meshopt_native(const uint8_t *src,
                                  size_t src_len,
                                  size_t count,
                                  size_t stride,
                                  std::string_view mode,
                                  std::string_view filter,
                                  std::vector<uint8_t> &out,
                                  std::string &err)
{
  if (src == nullptr && src_len > 0) {
    err = "null meshopt input buffer";
    return false;
  }
  if (!validate_meshopt_params(count, stride, mode, filter, err)) {
    return false;
  }
  out.resize(count * stride);
  int rc = -1;
  if (mode == "ATTRIBUTES") {
    rc = meshopt_decodeVertexBuffer(out.data(), count, stride, src, src_len);
  }
  else if (mode == "TRIANGLES") {
    rc = meshopt_decodeIndexBuffer(out.data(), count, stride, src, src_len);
  }
  else if (mode == "INDICES") {
    rc = meshopt_decodeIndexSequence(out.data(), count, stride, src, src_len);
  }
  else {
    err = "unknown meshopt mode";
    return false;
  }
  if (rc != 0) {
    out.clear();
    err = "meshopt decode error";
    return false;
  }
  if (mode == "ATTRIBUTES") {
    if (filter == "OCTAHEDRAL") {
      meshopt_decodeFilterOct(out.data(), count, stride);
    }
    else if (filter == "QUATERNION") {
      meshopt_decodeFilterQuat(out.data(), count, stride);
    }
    else if (filter == "EXPONENTIAL") {
      meshopt_decodeFilterExp(out.data(), count, stride);
    }
  }
  return true;
}

static bool draco_read_varint(const uint8_t *data, size_t len, size_t &at, uint32_t &out_val)
{
  uint32_t value = 0;
  int shift = 0;
  while (true) {
    if (at >= len || shift > 28) return false;
    uint8_t b = data[at++];
    value |= uint32_t(b & 0x7Fu) << shift;
    if ((b & 0x80u) == 0) {
      out_val = value;
      return true;
    }
    shift += 7;
  }
}

/* Pre-decode Draco header bound check (matches draco_compression_extension.py) to block OOM bombs. */
static bool check_draco_header_bounds(const uint8_t *src, size_t src_len, std::string &err)
{
  static constexpr uint32_t kMaxDracoFaces = 16'000'000U;
  if (src == nullptr || src_len < 11 || std::memcmp(src, "DRACO", 5) != 0) {
    err = "malformed Draco header";
    return false;
  }
  uint8_t ver_major = src[5];
  uint8_t ver_minor = src[6];
  uint8_t encoder_type = src[7];
  uint8_t method = src[8];
  uint16_t flags = read_u16_le(src + 9);
  /* When bitstream is Draco 2.2 triangle mesh without leading metadata, check declared counts up front. */
  if (ver_major == 2 && ver_minor == 2 && encoder_type == 1 && (flags & 0x8000u) == 0) {
    uint32_t faces = 0;
    uint32_t verts = 0;
    if (method == 0) {
      size_t at = 11;
      if (!draco_read_varint(src, src_len, at, faces) || !draco_read_varint(src, src_len, at, verts)) {
        err = "truncated Draco sequential header";
        return false;
      }
    }
    else if (method == 1) {
      size_t at = 12; /* skip traversal type byte */
      if (!draco_read_varint(src, src_len, at, verts) || !draco_read_varint(src, src_len, at, faces)) {
        err = "truncated Draco edgebreaker header";
        return false;
      }
    }
    if (faces > kMaxDracoFaces || verts > kMaxAccessorCount) {
      err = "Draco stream declares geometry exceeding safety cap";
      return false;
    }
  }
  return true;
}

static bool read_draco_attr_f32(const draco::PointAttribute *attr,
                                uint32_t nv,
                                int out_width,
                                float default_last,
                                std::vector<float> &out,
                                bool *out_draco_normalized = nullptr)
{
  if (!attr) return false;
  if (nv == 0) {
    out.clear();
    return true;
  }
  const int nc = int(attr->num_components());
  if (nc <= 0 || nc > 64) return false;
  if (size_t(nv) > kMaxDecodedBytes / (size_t(out_width) * sizeof(float))) return false;
  out.resize(size_t(nv) * size_t(out_width));
  const bool norm = attr->normalized();
  if (out_draco_normalized) *out_draco_normalized = norm;
  const auto dt = attr->data_type();
  float scale = 1.0f;
  if (norm) {
    switch (dt) {
      case draco::DT_UINT8: scale = 1.0f / 255.0f; break;
      case draco::DT_INT8: scale = 1.0f / 127.0f; break;
      case draco::DT_UINT16: scale = 1.0f / 65535.0f; break;
      case draco::DT_INT16: scale = 1.0f / 32767.0f; break;
      default: break;
    }
  }
  std::vector<float> tmp(size_t(nc), 0.0f);
  for (uint32_t i = 0; i < nv; ++i) {
    auto val_idx = attr->mapped_index(draco::PointIndex(i));
    std::fill(tmp.begin(), tmp.end(), 0.0f);
    attr->ConvertValue(val_idx, tmp.data());
    float *dst = out.data() + size_t(i) * size_t(out_width);
    for (int c = 0; c < out_width; ++c) {
      if (c < nc) {
        float v = tmp[size_t(c)] * scale;
        if (norm && (dt == draco::DT_INT8 || dt == draco::DT_INT16) && v < -1.0f) v = -1.0f;
        dst[c] = v;
      }
      else {
        dst[c] = (c == out_width - 1) ? default_last : 0.0f;
      }
    }
  }
  return true;
}

static bool read_draco_joints_u16x4(const draco::PointAttribute *ja,
                                    uint32_t nv,
                                    std::vector<uint16_t> &out)
{
  if (!ja) return false;
  if (nv == 0) {
    out.clear();
    return true;
  }
  const int nc = int(ja->num_components());
  if (nc <= 0 || nc > 16) return false;
  if (size_t(nv) > kMaxDecodedBytes / (4 * sizeof(uint16_t))) return false;
  out.assign(size_t(nv) * 4, 0);
  std::vector<uint32_t> tmp(size_t(nc), 0);
  const int copy_c = std::min(4, nc);
  for (uint32_t i = 0; i < nv; ++i) {
    auto vi = ja->mapped_index(draco::PointIndex(i));
    std::fill(tmp.begin(), tmp.end(), 0U);
    ja->ConvertValue(vi, tmp.data());
    for (int c = 0; c < copy_c; ++c) {
      out[size_t(i) * 4 + size_t(c)] = uint16_t(tmp[size_t(c)]);
    }
  }
  return true;
}

static bool decode_draco_native(const uint8_t *src,
                                size_t src_len,
                                const std::unordered_map<std::string, int> &attr_ids,
                                DecodedDracoPrimitive &out)
{
  out = DecodedDracoPrimitive{};
  if (!check_draco_header_bounds(src, src_len, out.error)) {
    return false;
  }
  draco::Decoder decoder;
  draco::DecoderBuffer buf;
  buf.Init(reinterpret_cast<const char *>(src), src_len);
  auto status_or = decoder.DecodeMeshFromBuffer(&buf);
  if (!status_or.ok()) {
    out.error = status_or.status().error_msg();
    return false;
  }
  std::unique_ptr<draco::Mesh> mesh = std::move(status_or).value();
  uint32_t nv = mesh->num_points();
  uint32_t nf = mesh->num_faces();
  if (nv > kMaxAccessorCount || size_t(nf) > kMaxAccessorCount / 3 ||
      (size_t(nv) * 3 * sizeof(float) + size_t(nf) * 3 * sizeof(uint32_t)) > kMaxDecodedBytes)
  {
    out.error = "Draco decoded mesh exceeds safety cap";
    return false;
  }
  out.vertex_count = nv;
  out.indices.resize(size_t(nf) * 3);
  for (uint32_t f = 0; f < nf; ++f) {
    const auto &face = mesh->face(draco::FaceIndex(f));
    out.indices[size_t(f) * 3 + 0] = face[0].value();
    out.indices[size_t(f) * 3 + 1] = face[1].value();
    out.indices[size_t(f) * 3 + 2] = face[2].value();
  }

  auto find_attr = [&](const std::string &name, draco::GeometryAttribute::Type fallback_type) -> const draco::PointAttribute * {
    auto it = attr_ids.find(name);
    if (it != attr_ids.end() && it->second >= 0) {
      const auto *a = mesh->GetAttributeByUniqueId(uint32_t(it->second));
      if (a) return a;
    }
    if (fallback_type != draco::GeometryAttribute::INVALID) {
      return mesh->GetNamedAttribute(fallback_type);
    }
    return nullptr;
  };

  auto find_exact_attr = [&](const std::string &name) -> const draco::PointAttribute * {
    auto it = attr_ids.find(name);
    if (it != attr_ids.end() && it->second >= 0) {
      return mesh->GetAttributeByUniqueId(uint32_t(it->second));
    }
    return nullptr;
  };

  const auto *pos_attr = find_attr("POSITION", draco::GeometryAttribute::POSITION);
  bool norm_flag = false;
  if (!pos_attr || !read_draco_attr_f32(pos_attr, nv, 3, 0.0f, out.positions, &norm_flag) ||
      out.positions.size() != size_t(nv) * 3)
  {
    out.error = "Draco mesh missing or invalid POSITION";
    return false;
  }
  if (norm_flag) out.draco_normalized_mask |= DecodedDracoPrimitive::NORM_POSITION;

  if (const auto *norm_attr = find_attr("NORMAL", draco::GeometryAttribute::NORMAL)) {
    norm_flag = false;
    if (read_draco_attr_f32(norm_attr, nv, 3, 0.0f, out.normals, &norm_flag) && norm_flag) {
      out.draco_normalized_mask |= DecodedDracoPrimitive::NORM_NORMAL;
    }
  }
  if (const auto *tan_attr = find_exact_attr("TANGENT")) {
    norm_flag = false;
    if (read_draco_attr_f32(tan_attr, nv, 4, 1.0f, out.tangents, &norm_flag) && norm_flag) {
      out.draco_normalized_mask |= DecodedDracoPrimitive::NORM_TANGENT;
    }
  }
  if (const auto *uv0 = find_attr("TEXCOORD_0", draco::GeometryAttribute::TEX_COORD)) {
    norm_flag = false;
    if (read_draco_attr_f32(uv0, nv, 2, 0.0f, out.texcoord0, &norm_flag) && norm_flag) {
      out.draco_normalized_mask |= DecodedDracoPrimitive::NORM_TEXCOORD0;
    }
  }
  if (const auto *uv1 = find_exact_attr("TEXCOORD_1")) {
    norm_flag = false;
    if (read_draco_attr_f32(uv1, nv, 2, 0.0f, out.texcoord1, &norm_flag) && norm_flag) {
      out.draco_normalized_mask |= DecodedDracoPrimitive::NORM_TEXCOORD1;
    }
  }
  if (const auto *col = find_attr("COLOR_0", draco::GeometryAttribute::COLOR)) {
    norm_flag = false;
    if (read_draco_attr_f32(col, nv, 4, 1.0f, out.color0, &norm_flag) && norm_flag) {
      out.draco_normalized_mask |= DecodedDracoPrimitive::NORM_COLOR0;
    }
  }
  if (const auto *ja = find_exact_attr("JOINTS_0")) {
    read_draco_joints_u16x4(ja, nv, out.joints0);
  }
  if (const auto *wa = find_exact_attr("WEIGHTS_0")) {
    norm_flag = false;
    if (read_draco_attr_f32(wa, nv, 4, 0.0f, out.weights0, &norm_flag) && norm_flag) {
      out.draco_normalized_mask |= DecodedDracoPrimitive::NORM_WEIGHTS0;
    }
  }
  if (const auto *ja1 = find_exact_attr("JOINTS_1")) {
    read_draco_joints_u16x4(ja1, nv, out.joints1);
  }
  if (const auto *wa1 = find_exact_attr("WEIGHTS_1")) {
    norm_flag = false;
    if (read_draco_attr_f32(wa1, nv, 4, 0.0f, out.weights1, &norm_flag) && norm_flag) {
      out.draco_normalized_mask |= DecodedDracoPrimitive::NORM_WEIGHTS1;
    }
  }

  out.ok = true;
  return true;
}

}  // namespace

const DecoderHooks &native_decoder_hooks()
{
  static const DecoderHooks hooks = []() {
    DecoderHooks h;
    h.meshopt_decode = decode_meshopt_native;
    h.draco_decode = decode_draco_native;
    return h;
  }();
  return hooks;
}

}  // namespace angelo::lite
