/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * `_bpy._angelo_gltf.try_export`: Native C++20 direct binary GLB 2.0 fast-path exporter for static
 * PBR mesh scenes (CAD, hard-surface, TreeGen foliage/bark, textured PBR, instanced props).
 * Bypasses Python `io_scene_gltf2` object-graph & NumPy overhead when eligible, returning False
 * immediately for armatures, animations, shape keys, procedural/custom shader graphs, or custom
 * extensions so `io_scene_gltf2` handles full-feature exports seamlessly.
 *
 * Runtime env flag `ANGELO_P1_CPP_TEXTURED_GLB` (default ON; set `0`/`false`/`no`/`off` to
 * revert to untextured-only mode for A/B testing):
 * - Image-textured Principled BSDF (Base Color, Alpha MASK/BLEND, Normal Map, ORM SeparateColor
 *   or direct Roughness/Metallic/Occlusion, Emission Color) with zero-copy PackedFile PNG/JPEG
 *   embedding and in-memory `IMB_save_image_to_buffer` PNG fallback + image/texture deduplication.
 * - Active/referenced mesh vertex colors (`COLOR_0`, Point/Corner, ColorGeometry4f/ColorGeometry4b).
 * - Shared `Mesh*` datablock deduplication (zero-copy glTF mesh instancing across nodes).
 */

#include <Python.h>

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <memory>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

#include "BLI_color.hh"
#include "BLI_fileops.hh"
#include "BLI_hash.hh"
#include "BLI_listbase.hh"
#include "BLI_map.hh"
#include "BLI_math_base_c.hh"
#include "BLI_math_matrix.hh"
#include "BLI_math_matrix_types.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

#include "BKE_attribute.hh"
#include "BKE_context.hh"
#include "BKE_image.hh"
#include "BKE_material.hh"
#include "BKE_mesh.hh"
#include "BKE_node.hh"
#include "BKE_node_legacy_types.hh"
#include "BKE_node_runtime.hh"
#include "BKE_object.hh"

#include "DNA_image_types.h"
#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_packedFile_types.h"
#include "DNA_scene_types.h"
#include "DNA_texture_types.h"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

#include "IMB_colormanagement.hh"
#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "bpy_angelo_gltf.hh"
#include "bpy_angelo_guard_confine.hh"
#include "bpy_rna.hh"

#include "angelo_gltf_core.hh"

namespace blender {
namespace {

using angelo::gltf::Json;

static bool cpp_textured_glb_enabled()
{
  const char *val = std::getenv("ANGELO_P1_CPP_TEXTURED_GLB");
  if (val == nullptr || val[0] == '\0') {
    return true;
  }
  std::string lowered(val);
  for (char &ch : lowered) {
    ch = char(std::tolower(static_cast<unsigned char>(ch)));
  }
  if (lowered == "0" || lowered == "false" || lowered == "no" || lowered == "off") {
    return false;
  }
  return true;
}

inline uint32_t fbits(float v)
{
  const float clean = (v == 0.0f) ? 0.0f : v;
  uint32_t b = 0;
  std::memcpy(&b, &clean, sizeof(b));
  return b;
}

struct FastVertKey {
  int32_t v = 0;
  uint32_t n[3] = {0, 0, 0};
  uint32_t uv[2] = {0, 0};
  uint32_t col[4] = {0, 0, 0, 0};

  uint64_t hash() const
  {
    const uint64_t h1 = get_default_hash(v, n[0], n[1], n[2], uv[0], uv[1]);
    return get_default_hash(h1, col[0], col[1], col[2], col[3]);
  }
  bool operator==(const FastVertKey &o) const
  {
    return v == o.v && n[0] == o.n[0] && n[1] == o.n[1] && n[2] == o.n[2] && uv[0] == o.uv[0] &&
           uv[1] == o.uv[1] && col[0] == o.col[0] && col[1] == o.col[1] && col[2] == o.col[2] &&
           col[3] == o.col[3];
  }
};

enum class AlphaMode : uint8_t {
  Opaque = 0,
  Mask = 1,
  Blend = 2,
};

struct SamplerSpec {
  int mag_filter = 9729; /* LINEAR */
  int min_filter = 9987; /* LINEAR_MIPMAP_LINEAR */
  int wrap_s = 10497;    /* REPEAT */
  int wrap_t = 10497;    /* REPEAT */

  bool operator==(const SamplerSpec &o) const
  {
    return mag_filter == o.mag_filter && min_filter == o.min_filter && wrap_s == o.wrap_s &&
           wrap_t == o.wrap_t;
  }
};

struct SamplerSpecHash {
  size_t operator()(const SamplerSpec &s) const
  {
    return size_t(get_default_hash(s.mag_filter, s.min_filter, s.wrap_s, s.wrap_t));
  }
};

struct TexImageRef {
  Image *image = nullptr;
  SamplerSpec sampler;
  std::string uv_map_name;
};

struct ChannelSource {
  Image *image = nullptr;
  SamplerSpec sampler;
  std::string uv_map_name;
  /* 0=R, 1=G, 2=B, 3=A, -1=RGB2BW luminance. */
  int channel = -1;
};

struct SimplePbrMat {
  std::string name;
  double base_color[4] = {0.8, 0.8, 0.8, 1.0};
  double metallic = 0.0;
  double roughness = 0.5;
  double emissive[3] = {0.0, 0.0, 0.0};
  bool has_emissive = false;
  bool double_sided = true;
  AlphaMode alpha_mode = AlphaMode::Opaque;
  double alpha_cutoff = 0.5;

  bool has_base_color_tex = false;
  TexImageRef base_color_tex;
  bool has_alpha_tex = false;
  ChannelSource alpha_src;

  bool has_normal_tex = false;
  TexImageRef normal_tex;
  double normal_scale = 1.0;

  bool has_roughness_tex = false;
  ChannelSource roughness_src;
  bool has_metallic_tex = false;
  ChannelSource metallic_src;
  bool has_occlusion_tex = false;
  ChannelSource occlusion_src;
  double occlusion_strength = 1.0;

  bool has_emissive_tex = false;
  TexImageRef emissive_tex;

  bool uses_vertex_color = false;
  std::string vertex_color_name;
};

static const bNodeSocket *find_input_socket(const bNode &node, const char *sname)
{
  for (const bNodeSocket *s : node.input_sockets()) {
    if (std::strcmp(s->identifier, sname) == 0) {
      return s;
    }
  }
  for (const bNodeSocket *s : node.input_sockets()) {
    if (std::strcmp(s->name, sname) == 0) {
      return s;
    }
  }
  return nullptr;
}

static bool single_link_source(const bNodeSocket *sock,
                               const bNode *&r_node,
                               const bNodeSocket *&r_from_sock)
{
  if (sock == nullptr || !sock->is_directly_linked()) {
    return false;
  }
  const auto links = sock->directly_linked_links();
  if (links.size() != 1 || links[0]->fromnode == nullptr || links[0]->fromsock == nullptr) {
    return false;
  }
  if ((links[0]->fromnode->flag & NODE_MUTED) != 0) {
    return false;
  }
  r_node = links[0]->fromnode;
  r_from_sock = links[0]->fromsock;
  return true;
}

static double read_socket_float(const bNode &node, const char *sname, double def)
{
  const bNodeSocket *s = find_input_socket(node, sname);
  if (!s || s->default_value == nullptr) {
    return def;
  }
  return double(static_cast<const bNodeSocketValueFloat *>(s->default_value)->value);
}

static bool read_socket_rgba(const bNode &node, const char *sname, double dst[4])
{
  const bNodeSocket *s = find_input_socket(node, sname);
  if (!s || s->default_value == nullptr) {
    return false;
  }
  const auto *v = static_cast<const bNodeSocketValueRGBA *>(s->default_value);
  dst[0] = v->value[0];
  dst[1] = v->value[1];
  dst[2] = v->value[2];
  dst[3] = v->value[3];
  return true;
}

static bool read_socket_vec3(const bNode &node, const char *sname, float dst[3])
{
  const bNodeSocket *s = find_input_socket(node, sname);
  if (!s || s->default_value == nullptr) {
    return false;
  }
  const auto *v = static_cast<const bNodeSocketValueVector *>(s->default_value);
  dst[0] = v->value[0];
  dst[1] = v->value[1];
  dst[2] = v->value[2];
  return true;
}

static bool validate_uv_vector_input(const bNodeSocket *vec_sock, std::string &r_uv_map_name)
{
  if (vec_sock == nullptr || !vec_sock->is_directly_linked()) {
    return true;
  }
  const bNode *src_node = nullptr;
  const bNodeSocket *src_sock = nullptr;
  if (!single_link_source(vec_sock, src_node, src_sock)) {
    return false;
  }

  /* Allow identity `ShaderNodeMapping` chained from `TexCoord.UV` or `UVMap` (e.g. material_pbr_setup). */
  if (src_node->type_legacy == SH_NODE_MAPPING) {
    const bNodeSocket *loc_s = find_input_socket(*src_node, "Location");
    const bNodeSocket *rot_s = find_input_socket(*src_node, "Rotation");
    const bNodeSocket *sca_s = find_input_socket(*src_node, "Scale");
    if ((loc_s && loc_s->is_directly_linked()) || (rot_s && rot_s->is_directly_linked()) ||
        (sca_s && sca_s->is_directly_linked()))
    {
      return false;
    }
    float loc[3] = {0, 0, 0};
    float rot[3] = {0, 0, 0};
    float sca[3] = {1, 1, 1};
    read_socket_vec3(*src_node, "Location", loc);
    read_socket_vec3(*src_node, "Rotation", rot);
    read_socket_vec3(*src_node, "Scale", sca);
    for (int i = 0; i < 3; ++i) {
      if (std::abs(loc[i]) > 1e-5f || std::abs(rot[i]) > 1e-5f || std::abs(sca[i] - 1.0f) > 1e-5f)
      {
        return false;
      }
    }
    const bNodeSocket *inner_vec = find_input_socket(*src_node, "Vector");
    return validate_uv_vector_input(inner_vec, r_uv_map_name);
  }

  if (src_node->type_legacy == SH_NODE_TEX_COORD) {
    return std::strcmp(src_sock->name, "UV") == 0 || std::strcmp(src_sock->identifier, "UV") == 0;
  }
  if (src_node->type_legacy == SH_NODE_UVMAP) {
    const auto *uv_storage = static_cast<const NodeShaderUVMap *>(src_node->storage);
    if (uv_storage != nullptr && uv_storage->uv_map[0] != '\0') {
      r_uv_map_name = uv_storage->uv_map;
    }
    return true;
  }
  return false;
}

static bool extract_tex_image_node(const bNode *node, TexImageRef &out)
{
  if (node == nullptr || node->type_legacy != SH_NODE_TEX_IMAGE || (node->flag & NODE_MUTED) != 0) {
    return false;
  }
  Image *img = reinterpret_cast<Image *>(node->id);
  if (img == nullptr) {
    return false;
  }
  if (img->type == IMA_TYPE_R_RESULT || img->type == IMA_TYPE_COMPOSITE ||
      ELEM(img->source, IMA_SRC_VIEWER, IMA_SRC_TILED, IMA_SRC_MOVIE) ||
      BKE_image_is_multiview(img))
  {
    return false;
  }

  const auto *tex_storage = static_cast<const NodeTexImage *>(node->storage);
  if (tex_storage == nullptr || tex_storage->projection != SHD_PROJ_FLAT) {
    return false;
  }

  std::string uv_name;
  const bNodeSocket *vec_sock = find_input_socket(*node, "Vector");
  if (!validate_uv_vector_input(vec_sock, uv_name)) {
    return false;
  }

  SamplerSpec sampler;
  if (tex_storage->interpolation == SHD_INTERP_CLOSEST) {
    sampler.mag_filter = 9728; /* NEAREST */
    sampler.min_filter = 9984; /* NEAREST_MIPMAP_NEAREST */
  }
  else {
    sampler.mag_filter = 9729; /* LINEAR */
    sampler.min_filter = 9987; /* LINEAR_MIPMAP_LINEAR */
  }
  switch (tex_storage->extension) {
    case SHD_IMAGE_EXTENSION_EXTEND:
    case SHD_IMAGE_EXTENSION_CLIP:
      sampler.wrap_s = 33071; /* CLAMP_TO_EDGE */
      sampler.wrap_t = 33071;
      break;
    case SHD_IMAGE_EXTENSION_MIRROR:
      sampler.wrap_s = 33648; /* MIRRORED_REPEAT */
      sampler.wrap_t = 33648;
      break;
    case SHD_IMAGE_EXTENSION_REPEAT:
    default:
      sampler.wrap_s = 10497; /* REPEAT */
      sampler.wrap_t = 10497;
      break;
  }

  out.image = img;
  out.sampler = sampler;
  out.uv_map_name = std::move(uv_name);
  return true;
}

static bool extract_vertex_color_node(const bNode *node,
                                      const bNodeSocket *from_sock,
                                      std::string &r_attr_name)
{
  if (node == nullptr || from_sock == nullptr || (node->flag & NODE_MUTED) != 0) {
    return false;
  }
  if (std::strcmp(from_sock->name, "Color") != 0 && std::strcmp(from_sock->identifier, "Color") != 0)
  {
    return false;
  }
  if (node->type_legacy == SH_NODE_VERTEX_COLOR) {
    const auto *vc = static_cast<const NodeShaderVertexColor *>(node->storage);
    r_attr_name = (vc != nullptr) ? std::string(vc->layer_name) : std::string();
    return true;
  }
  if (node->type_legacy == SH_NODE_ATTRIBUTE) {
    const auto *at = static_cast<const NodeShaderAttribute *>(node->storage);
    if (at == nullptr || at->type != SHD_ATTRIBUTE_GEOMETRY) {
      return false;
    }
    r_attr_name = std::string(at->name);
    return true;
  }
  return false;
}

static bool extract_scalar_channel_source(const bNodeSocket *sock, ChannelSource &out)
{
  const bNode *src_node = nullptr;
  const bNodeSocket *src_sock = nullptr;
  if (!single_link_source(sock, src_node, src_sock)) {
    return false;
  }

  if (src_node->type_legacy == SH_NODE_SEPARATE_COLOR ||
      src_node->type_legacy == SH_NODE_SEPRGB_LEGACY)
  {
    if (src_node->type_legacy == SH_NODE_SEPARATE_COLOR) {
      const auto *sep = static_cast<const NodeCombSepColor *>(src_node->storage);
      if (sep == nullptr || sep->mode != NODE_COMBSEP_COLOR_RGB) {
        return false;
      }
    }
    int chan = -1;
    if (std::strcmp(src_sock->name, "Red") == 0 || std::strcmp(src_sock->identifier, "Red") == 0 ||
        std::strcmp(src_sock->name, "R") == 0)
    {
      chan = 0;
    }
    else if (std::strcmp(src_sock->name, "Green") == 0 ||
             std::strcmp(src_sock->identifier, "Green") == 0 ||
             std::strcmp(src_sock->name, "G") == 0)
    {
      chan = 1;
    }
    else if (std::strcmp(src_sock->name, "Blue") == 0 ||
             std::strcmp(src_sock->identifier, "Blue") == 0 ||
             std::strcmp(src_sock->name, "B") == 0)
    {
      chan = 2;
    }
    else {
      return false;
    }

    const bNodeSocket *col_in = find_input_socket(*src_node, "Color");
    if (col_in == nullptr) {
      col_in = find_input_socket(*src_node, "Image");
    }
    const bNode *tex_node = nullptr;
    const bNodeSocket *tex_sock = nullptr;
    if (!single_link_source(col_in, tex_node, tex_sock)) {
      return false;
    }
    if (std::strcmp(tex_sock->name, "Color") != 0 &&
        std::strcmp(tex_sock->identifier, "Color") != 0)
    {
      return false;
    }
    TexImageRef ref;
    if (!extract_tex_image_node(tex_node, ref)) {
      return false;
    }
    out.image = ref.image;
    out.sampler = ref.sampler;
    out.uv_map_name = std::move(ref.uv_map_name);
    out.channel = chan;
    return true;
  }

  if (src_node->type_legacy == SH_NODE_TEX_IMAGE) {
    TexImageRef ref;
    if (!extract_tex_image_node(src_node, ref)) {
      return false;
    }
    int chan = -1;
    if (std::strcmp(src_sock->name, "Alpha") == 0 ||
        std::strcmp(src_sock->identifier, "Alpha") == 0)
    {
      chan = 3;
    }
    else if (std::strcmp(src_sock->name, "Color") == 0 ||
             std::strcmp(src_sock->identifier, "Color") == 0)
    {
      chan = -1; /* RGB2BW */
    }
    else {
      return false;
    }
    out.image = ref.image;
    out.sampler = ref.sampler;
    out.uv_map_name = std::move(ref.uv_map_name);
    out.channel = chan;
    return true;
  }

  return false;
}

/* Unwrap TreeGen's crisp alpha cutout wrapper:
 *   MixShader(Fac=Math(ROUND, tex.Alpha), Shader1=Transparent, Shader2=Principled or MixShader(Principled, Translucent))
 * ONLY when bsdf.Alpha is linked to the same Math(ROUND) node. Any other MixShader returns nullptr. */
static const bNode *unwrap_treegen_leaf_surface(const bNode *surf_node)
{
  if (surf_node == nullptr || surf_node->type_legacy != SH_NODE_MIX_SHADER ||
      (surf_node->flag & NODE_MUTED) != 0)
  {
    return nullptr;
  }
  const auto in_socks = surf_node->input_sockets();
  if (in_socks.size() < 3) {
    return nullptr;
  }
  const bNode *fac_node = nullptr;
  const bNodeSocket *fac_sock = nullptr;
  if (!single_link_source(in_socks[0], fac_node, fac_sock) ||
      fac_node->type_legacy != SH_NODE_MATH || fac_node->custom1 != NODE_MATH_ROUND)
  {
    return nullptr;
  }
  const bNode *sh1_node = nullptr;
  const bNodeSocket *sh1_sock = nullptr;
  if (!single_link_source(in_socks[1], sh1_node, sh1_sock) ||
      sh1_node->type_legacy != SH_NODE_BSDF_TRANSPARENT)
  {
    return nullptr;
  }
  const bNodeSocket *transp_col = find_input_socket(*sh1_node, "Color");
  if (transp_col != nullptr && transp_col->is_directly_linked()) {
    return nullptr;
  }

  const bNode *sh2_node = nullptr;
  const bNodeSocket *sh2_sock = nullptr;
  if (!single_link_source(in_socks[2], sh2_node, sh2_sock)) {
    return nullptr;
  }
  const bNode *bsdf = nullptr;
  if (sh2_node->type_legacy == SH_NODE_BSDF_PRINCIPLED) {
    bsdf = sh2_node;
  }
  else if (sh2_node->type_legacy == SH_NODE_MIX_SHADER) {
    const auto inner_socks = sh2_node->input_sockets();
    if (inner_socks.size() < 3) {
      return nullptr;
    }
    const bNode *inner_a = nullptr;
    const bNodeSocket *inner_as = nullptr;
    const bNode *inner_b = nullptr;
    const bNodeSocket *inner_bs = nullptr;
    if (!single_link_source(inner_socks[1], inner_a, inner_as) ||
        !single_link_source(inner_socks[2], inner_b, inner_bs))
    {
      return nullptr;
    }
    if (inner_a->type_legacy == SH_NODE_BSDF_PRINCIPLED &&
        inner_b->type_legacy == SH_NODE_BSDF_TRANSLUCENT)
    {
      bsdf = inner_a;
    }
    else if (inner_b->type_legacy == SH_NODE_BSDF_PRINCIPLED &&
             inner_a->type_legacy == SH_NODE_BSDF_TRANSLUCENT)
    {
      bsdf = inner_b;
    }
  }
  if (bsdf == nullptr) {
    return nullptr;
  }
  const bNodeSocket *bsdf_alpha = find_input_socket(*bsdf, "Alpha");
  const bNode *bsdf_alpha_src = nullptr;
  const bNodeSocket *bsdf_alpha_sock = nullptr;
  if (!single_link_source(bsdf_alpha, bsdf_alpha_src, bsdf_alpha_sock) ||
      bsdf_alpha_src != fac_node)
  {
    return nullptr;
  }
  return bsdf;
}

static bool extract_material(const Material *mat, bool allow_textured, SimplePbrMat &out)
{
  if (mat == nullptr) return false;
  if (mat->adt != nullptr) return false;
  if (!allow_textured && mat->id.properties != nullptr) return false;

  out = SimplePbrMat{};
  out.name = std::string(mat->id.name + 2);
  out.double_sided = (mat->blend_flag & MA_BL_CULL_BACKFACE) == 0;

  if (mat->nodetree == nullptr) {
    out.base_color[0] = mat->r;
    out.base_color[1] = mat->g;
    out.base_color[2] = mat->b;
    out.base_color[3] = mat->a;
    out.metallic = mat->metallic;
    out.roughness = mat->roughness;
    if (out.base_color[3] < 0.9999) {
      out.alpha_mode = AlphaMode::Blend;
    }
    return true;
  }

  const bNodeTree &ntree = *mat->nodetree;
  ntree.ensure_topology_cache();
  const bNode *output_node = nullptr;
  for (const bNode *n : ntree.all_nodes()) {
    if (n->type_legacy == SH_NODE_OUTPUT_MATERIAL && (n->flag & NODE_DO_OUTPUT)) {
      output_node = n;
      break;
    }
  }
  if (output_node == nullptr) {
    for (const bNode *n : ntree.all_nodes()) {
      if (n->type_legacy == SH_NODE_OUTPUT_MATERIAL) {
        output_node = n;
        break;
      }
    }
  }
  if (output_node == nullptr) return false;

  /* Volume or Displacement connected -> defer to full Python exporter. */
  const bNodeSocket *surf_sock = find_input_socket(*output_node, "Surface");
  const bNodeSocket *vol_sock = find_input_socket(*output_node, "Volume");
  const bNodeSocket *disp_sock = find_input_socket(*output_node, "Displacement");
  if ((vol_sock && vol_sock->is_directly_linked()) ||
      (disp_sock && disp_sock->is_directly_linked()))
  {
    return false;
  }
  const bNode *surf_node = nullptr;
  const bNodeSocket *surf_from_sock = nullptr;
  if (!single_link_source(surf_sock, surf_node, surf_from_sock)) {
    return false;
  }

  const bNode *bsdf = nullptr;
  if (surf_node->type_legacy == SH_NODE_BSDF_PRINCIPLED) {
    bsdf = surf_node;
  }
  else if (allow_textured) {
    bsdf = unwrap_treegen_leaf_surface(surf_node);
  }
  if (bsdf == nullptr) {
    return false;
  }

  if (!allow_textured) {
    /* Legacy A/B mode (`ANGELO_P1_CPP_TEXTURED_GLB=0`): reject ANY linked input on Principled BSDF. */
    for (const bNodeSocket *in_s : bsdf->input_sockets()) {
      if (in_s->is_directly_linked()) return false;
    }
  }
  else {
    /* Strict whitelist of supported linked Principled BSDF sockets so nothing is ever silently dropped. */
    for (const bNodeSocket *in_s : bsdf->input_sockets()) {
      if (!in_s->is_directly_linked()) {
        continue;
      }
      const std::string_view sname(in_s->name);
      if (sname != "Base Color" && sname != "Alpha" && sname != "Normal" &&
          sname != "Roughness" && sname != "Metallic" && sname != "Emission Color")
      {
        return false;
      }
    }
  }

  /* Defer glTF KHR material extensions (transmission, coat, sheen, subsurface, non-default IOR). */
  if (read_socket_float(*bsdf, "Transmission Weight", 0.0) > 1e-5 ||
      read_socket_float(*bsdf, "Coat Weight", 0.0) > 1e-5 ||
      read_socket_float(*bsdf, "Sheen Weight", 0.0) > 1e-5 ||
      read_socket_float(*bsdf, "Subsurface Weight", 0.0) > 1e-5 ||
      std::abs(read_socket_float(*bsdf, "IOR", 1.5) - 1.5) > 1e-4)
  {
    return false;
  }

  read_socket_rgba(*bsdf, "Base Color", out.base_color);
  out.metallic = std::clamp(read_socket_float(*bsdf, "Metallic", 0.0), 0.0, 1.0);
  out.roughness = std::clamp(read_socket_float(*bsdf, "Roughness", 0.5), 0.0, 1.0);

  /* --- Base Color --- */
  const bNodeSocket *base_sock = find_input_socket(*bsdf, "Base Color");
  if (base_sock != nullptr && base_sock->is_directly_linked()) {
    const bNode *src = nullptr;
    const bNodeSocket *src_s = nullptr;
    if (!single_link_source(base_sock, src, src_s)) {
      return false;
    }
    std::string vc_name;
    if (src->type_legacy == SH_NODE_TEX_IMAGE &&
        (std::strcmp(src_s->name, "Color") == 0 || std::strcmp(src_s->identifier, "Color") == 0))
    {
      if (!extract_tex_image_node(src, out.base_color_tex)) {
        return false;
      }
      out.has_base_color_tex = true;
      out.base_color[0] = 1.0;
      out.base_color[1] = 1.0;
      out.base_color[2] = 1.0;
    }
    else if (extract_vertex_color_node(src, src_s, vc_name)) {
      out.uses_vertex_color = true;
      out.vertex_color_name = std::move(vc_name);
      out.base_color[0] = 1.0;
      out.base_color[1] = 1.0;
      out.base_color[2] = 1.0;
    }
    else if (src->type_legacy == SH_NODE_MIX || src->type_legacy == SH_NODE_MIX_RGB_LEGACY) {
      bool is_rgba_mult = false;
      const bNodeSocket *fac_in = nullptr;
      const bNodeSocket *a_in = nullptr;
      const bNodeSocket *b_in = nullptr;
      if (src->type_legacy == SH_NODE_MIX) {
        const auto *mix = static_cast<const NodeShaderMix *>(src->storage);
        if (mix != nullptr && mix->data_type == SOCK_RGBA && mix->blend_type == MA_RAMP_MULT) {
          is_rgba_mult = true;
          fac_in = find_input_socket(*src, "Factor_Float");
          if (fac_in == nullptr) fac_in = find_input_socket(*src, "Factor");
          a_in = find_input_socket(*src, "A_Color");
          b_in = find_input_socket(*src, "B_Color");
        }
      }
      else {
        if (src->custom1 == MA_RAMP_MULT) {
          is_rgba_mult = true;
          fac_in = find_input_socket(*src, "Fac");
          a_in = find_input_socket(*src, "Color1");
          b_in = find_input_socket(*src, "Color2");
        }
      }
      if (!is_rgba_mult || fac_in == nullptr || a_in == nullptr || b_in == nullptr ||
          fac_in->is_directly_linked())
      {
        return false;
      }
      const double fac = (fac_in->default_value != nullptr) ?
                             double(static_cast<const bNodeSocketValueFloat *>(fac_in->default_value)->value) :
                             0.0;
      if (fac < 0.999) {
        return false;
      }

      /* Inspect both inputs of the MULTIPLY node: allow {TexImage, VertexColor}, {TexImage, Const},
       * or {VertexColor, Const}. Reject everything else (e.g., two textures or procedural inputs). */
      enum class MixSide : uint8_t { Const, Tex, VCol };
      struct SideInfo {
        MixSide kind = MixSide::Const;
        TexImageRef tex;
        std::string vcol_name;
        double rgba[4] = {1.0, 1.0, 1.0, 1.0};
      };
      auto parse_side = [&](const bNodeSocket *s, SideInfo &si) -> bool {
        if (!s->is_directly_linked()) {
          si.kind = MixSide::Const;
          if (s->default_value != nullptr) {
            const auto *v = static_cast<const bNodeSocketValueRGBA *>(s->default_value);
            si.rgba[0] = v->value[0];
            si.rgba[1] = v->value[1];
            si.rgba[2] = v->value[2];
            si.rgba[3] = v->value[3];
          }
          return true;
        }
        const bNode *sn = nullptr;
        const bNodeSocket *ss = nullptr;
        if (!single_link_source(s, sn, ss)) {
          return false;
        }
        if (sn->type_legacy == SH_NODE_TEX_IMAGE &&
            (std::strcmp(ss->name, "Color") == 0 || std::strcmp(ss->identifier, "Color") == 0))
        {
          if (!extract_tex_image_node(sn, si.tex)) {
            return false;
          }
          si.kind = MixSide::Tex;
          return true;
        }
        if (extract_vertex_color_node(sn, ss, si.vcol_name)) {
          si.kind = MixSide::VCol;
          return true;
        }
        return false;
      };

      SideInfo sa, sb;
      if (!parse_side(a_in, sa) || !parse_side(b_in, sb)) {
        return false;
      }
      if (sa.kind == MixSide::Tex && sb.kind == MixSide::VCol) {
        out.has_base_color_tex = true;
        out.base_color_tex = std::move(sa.tex);
        out.uses_vertex_color = true;
        out.vertex_color_name = std::move(sb.vcol_name);
        out.base_color[0] = out.base_color[1] = out.base_color[2] = 1.0;
      }
      else if (sa.kind == MixSide::VCol && sb.kind == MixSide::Tex) {
        out.has_base_color_tex = true;
        out.base_color_tex = std::move(sb.tex);
        out.uses_vertex_color = true;
        out.vertex_color_name = std::move(sa.vcol_name);
        out.base_color[0] = out.base_color[1] = out.base_color[2] = 1.0;
      }
      else if (sa.kind == MixSide::Tex && sb.kind == MixSide::Const) {
        out.has_base_color_tex = true;
        out.base_color_tex = std::move(sa.tex);
        out.base_color[0] = std::clamp(sb.rgba[0], 0.0, 1.0);
        out.base_color[1] = std::clamp(sb.rgba[1], 0.0, 1.0);
        out.base_color[2] = std::clamp(sb.rgba[2], 0.0, 1.0);
      }
      else if (sa.kind == MixSide::Const && sb.kind == MixSide::Tex) {
        out.has_base_color_tex = true;
        out.base_color_tex = std::move(sb.tex);
        out.base_color[0] = std::clamp(sa.rgba[0], 0.0, 1.0);
        out.base_color[1] = std::clamp(sa.rgba[1], 0.0, 1.0);
        out.base_color[2] = std::clamp(sa.rgba[2], 0.0, 1.0);
      }
      else if (sa.kind == MixSide::VCol && sb.kind == MixSide::Const) {
        out.uses_vertex_color = true;
        out.vertex_color_name = std::move(sa.vcol_name);
        out.base_color[0] = std::clamp(sb.rgba[0], 0.0, 1.0);
        out.base_color[1] = std::clamp(sb.rgba[1], 0.0, 1.0);
        out.base_color[2] = std::clamp(sb.rgba[2], 0.0, 1.0);
      }
      else if (sa.kind == MixSide::Const && sb.kind == MixSide::VCol) {
        out.uses_vertex_color = true;
        out.vertex_color_name = std::move(sb.vcol_name);
        out.base_color[0] = std::clamp(sa.rgba[0], 0.0, 1.0);
        out.base_color[1] = std::clamp(sa.rgba[1], 0.0, 1.0);
        out.base_color[2] = std::clamp(sa.rgba[2], 0.0, 1.0);
      }
      else {
        return false;
      }
    }
    else {
      return false;
    }
  }

  /* --- Alpha --- */
  const bNodeSocket *alpha_sock = find_input_socket(*bsdf, "Alpha");
  if (alpha_sock != nullptr && alpha_sock->is_directly_linked()) {
    const bNodeSocket *trace_sock = alpha_sock;
    bool alpha_clipped = false;
    double clip_cutoff = 0.5;

    const bNode *an = nullptr;
    const bNodeSocket *as = nullptr;
    if (!single_link_source(trace_sock, an, as)) {
      return false;
    }
    if (an->type_legacy == SH_NODE_MATH) {
      const auto m_inputs = an->input_sockets();
      if (an->custom1 == NODE_MATH_ROUND && m_inputs.size() >= 1) {
        alpha_clipped = true;
        clip_cutoff = 0.5;
        trace_sock = m_inputs[0];
      }
      else if (an->custom1 == NODE_MATH_GREATER_THAN && m_inputs.size() >= 2 &&
               !m_inputs[1]->is_directly_linked() && m_inputs[1]->default_value != nullptr)
      {
        alpha_clipped = true;
        clip_cutoff = std::clamp(
            double(static_cast<const bNodeSocketValueFloat *>(m_inputs[1]->default_value)->value),
            0.0,
            1.0);
        trace_sock = m_inputs[0];
      }
      else if (an->custom1 == NODE_MATH_SUBTRACT && m_inputs.size() >= 2 &&
               !m_inputs[0]->is_directly_linked() && m_inputs[0]->default_value != nullptr &&
               std::abs(double(static_cast<const bNodeSocketValueFloat *>(m_inputs[0]->default_value)->value) -
                        1.0) < 1e-5)
      {
        const bNode *lt_n = nullptr;
        const bNodeSocket *lt_s = nullptr;
        if (single_link_source(m_inputs[1], lt_n, lt_s) && lt_n->type_legacy == SH_NODE_MATH &&
            lt_n->custom1 == NODE_MATH_LESS_THAN && lt_n->input_sockets().size() >= 2 &&
            !lt_n->input_sockets()[1]->is_directly_linked() &&
            lt_n->input_sockets()[1]->default_value != nullptr)
        {
          alpha_clipped = true;
          clip_cutoff = std::clamp(
              double(static_cast<const bNodeSocketValueFloat *>(
                         lt_n->input_sockets()[1]->default_value)
                         ->value),
              0.0,
              1.0);
          trace_sock = lt_n->input_sockets()[0];
        }
        else {
          return false;
        }
      }
      else {
        return false;
      }
    }

    if (!extract_scalar_channel_source(trace_sock, out.alpha_src)) {
      return false;
    }
    out.has_alpha_tex = true;
    out.base_color[3] = 1.0;
    if (alpha_clipped) {
      out.alpha_mode = AlphaMode::Mask;
      out.alpha_cutoff = clip_cutoff;
    }
    else if (mat->blend_method == MA_BM_CLIP || mat->blend_method == MA_BM_HASHED) {
      out.alpha_mode = AlphaMode::Mask;
      out.alpha_cutoff = std::clamp(double(mat->alpha_threshold), 0.0, 1.0);
    }
    else {
      out.alpha_mode = AlphaMode::Blend;
    }
  }
  else {
    const double alpha = std::clamp(read_socket_float(*bsdf, "Alpha", 1.0), 0.0, 1.0);
    out.base_color[3] = std::clamp(out.base_color[3] * alpha, 0.0, 1.0);
    if (out.base_color[3] < 0.9999) {
      if (allow_textured && (mat->blend_method == MA_BM_CLIP || mat->blend_method == MA_BM_HASHED))
      {
        out.alpha_mode = AlphaMode::Mask;
        out.alpha_cutoff = std::clamp(double(mat->alpha_threshold), 0.0, 1.0);
      }
      else {
        out.alpha_mode = AlphaMode::Blend;
      }
    }
    else {
      out.alpha_mode = AlphaMode::Opaque;
    }
  }

  /* --- Normal Map --- */
  const bNodeSocket *nrm_sock = find_input_socket(*bsdf, "Normal");
  if (nrm_sock != nullptr && nrm_sock->is_directly_linked()) {
    const bNode *nm_node = nullptr;
    const bNodeSocket *nm_from = nullptr;
    if (!single_link_source(nrm_sock, nm_node, nm_from) ||
        nm_node->type_legacy != SH_NODE_NORMAL_MAP)
    {
      return false;
    }
    const auto *nm_storage = static_cast<const NodeShaderNormalMap *>(nm_node->storage);
    if (nm_storage == nullptr || nm_storage->space != SHD_SPACE_TANGENT ||
        nm_storage->convention != SHD_NORMAL_MAP_CONVENTION_OPENGL)
    {
      return false;
    }
    const bNodeSocket *str_s = find_input_socket(*nm_node, "Strength");
    if (str_s != nullptr && str_s->is_directly_linked()) {
      return false;
    }
    out.normal_scale = std::max(0.0, read_socket_float(*nm_node, "Strength", 1.0));

    const bNodeSocket *col_s = find_input_socket(*nm_node, "Color");
    const bNode *tex_node = nullptr;
    const bNodeSocket *tex_from = nullptr;
    if (!single_link_source(col_s, tex_node, tex_from)) {
      return false;
    }
    if (std::strcmp(tex_from->name, "Color") != 0 &&
        std::strcmp(tex_from->identifier, "Color") != 0)
    {
      return false;
    }
    if (!extract_tex_image_node(tex_node, out.normal_tex)) {
      return false;
    }
    if (nm_storage->uv_map[0] != '\0') {
      if (!out.normal_tex.uv_map_name.empty() &&
          out.normal_tex.uv_map_name != std::string_view(nm_storage->uv_map))
      {
        return false;
      }
      out.normal_tex.uv_map_name = nm_storage->uv_map;
    }
    out.has_normal_tex = true;
  }

  /* --- Roughness & Metallic --- */
  const bNodeSocket *rough_sock = find_input_socket(*bsdf, "Roughness");
  if (rough_sock != nullptr && rough_sock->is_directly_linked()) {
    if (!extract_scalar_channel_source(rough_sock, out.roughness_src)) {
      return false;
    }
    out.has_roughness_tex = true;
    out.roughness = 1.0;
  }

  const bNodeSocket *metal_sock = find_input_socket(*bsdf, "Metallic");
  if (metal_sock != nullptr && metal_sock->is_directly_linked()) {
    if (!extract_scalar_channel_source(metal_sock, out.metallic_src)) {
      return false;
    }
    out.has_metallic_tex = true;
    out.metallic = 1.0;
  }

  /* --- Optional glTF Material Output (Occlusion) --- */
  if (allow_textured) {
    for (const bNode *n : ntree.all_nodes()) {
      if (n->type_legacy == NODE_GROUP && (n->flag & NODE_MUTED) == 0 && n->id != nullptr) {
        const std::string_view gname(n->id->name + 2);
        if (gname.starts_with("glTF Material Output")) {
          const bNodeSocket *ao_sock = find_input_socket(*n, "Occlusion");
          if (ao_sock != nullptr && ao_sock->is_directly_linked()) {
            if (!extract_scalar_channel_source(ao_sock, out.occlusion_src)) {
              return false;
            }
            out.has_occlusion_tex = true;
            out.occlusion_strength = 1.0;
          }
          break;
        }
      }
    }
  }

  /* --- Emission --- */
  const bNodeSocket *em_col_sock = find_input_socket(*bsdf, "Emission Color");
  const double em_str = std::max(0.0, read_socket_float(*bsdf, "Emission Strength", 0.0));
  if (em_col_sock != nullptr && em_col_sock->is_directly_linked()) {
    const bNode *em_node = nullptr;
    const bNodeSocket *em_from = nullptr;
    if (!single_link_source(em_col_sock, em_node, em_from) ||
        (std::strcmp(em_from->name, "Color") != 0 &&
         std::strcmp(em_from->identifier, "Color") != 0) ||
        !extract_tex_image_node(em_node, out.emissive_tex))
    {
      return false;
    }
    if (em_str > 1.0 + 1e-5) {
      /* KHR_materials_emissive_strength -> defer to full Python exporter. */
      return false;
    }
    if (em_str > 1e-5) {
      out.has_emissive_tex = true;
      out.has_emissive = true;
      out.emissive[0] = em_str;
      out.emissive[1] = em_str;
      out.emissive[2] = em_str;
    }
  }
  else {
    double em_col[4] = {0.0, 0.0, 0.0, 1.0};
    if (em_str > 1e-5 && read_socket_rgba(*bsdf, "Emission Color", em_col)) {
      const double r = em_col[0] * em_str;
      const double g = em_col[1] * em_str;
      const double b = em_col[2] * em_str;
      if (r > 1.0 || g > 1.0 || b > 1.0) {
        /* KHR_materials_emissive_strength -> defer to full Python exporter. */
        return false;
      }
      if (r > 1e-5 || g > 1e-5 || b > 1e-5) {
        out.has_emissive = true;
        out.emissive[0] = r;
        out.emissive[1] = g;
        out.emissive[2] = b;
      }
    }
  }

  return true;
}

/* -------------------------------------------------------------------- */
/* Image Encoding & Deduplication Helpers                               */
/* -------------------------------------------------------------------- */

struct ImBufDeleter {
  void operator()(ImBuf *ibuf) const
  {
    if (ibuf != nullptr) {
      IMB_freeImBuf(ibuf);
    }
  }
};
using ScopedImBuf = std::unique_ptr<ImBuf, ImBufDeleter>;

struct AcquiredImBuf {
  Image *img = nullptr;
  ImBuf *ibuf = nullptr;
  void *lock = nullptr;

  explicit AcquiredImBuf(Image *im) : img(im)
  {
    if (img != nullptr) {
      ibuf = BKE_image_acquire_ibuf(img, nullptr, &lock);
    }
  }
  ~AcquiredImBuf()
  {
    if (img != nullptr) {
      BKE_image_release_ibuf(img, ibuf, lock);
    }
  }
  AcquiredImBuf(const AcquiredImBuf &) = delete;
  AcquiredImBuf &operator=(const AcquiredImBuf &) = delete;
};

static bool byte_pixels_opaque(const ImBuf &ibuf)
{
  const uint8_t *pixels = ibuf.byte_data();
  if (pixels == nullptr) {
    return true;
  }
  const size_t count = size_t(ibuf.x) * size_t(ibuf.y);
  for (size_t i = 0; i < count; ++i) {
    if (pixels[i * 4 + 3] != 255) {
      return false;
    }
  }
  return true;
}

static bool ensure_byte_pixels(ImBuf *dup, const Image *img)
{
  if (dup == nullptr) {
    return false;
  }
  if (dup->byte_data() == nullptr) {
    const bool is_data = (img != nullptr &&
                          IMB_colormanagement_space_name_is_data(img->colorspace_settings.name));
    dup->byte_buffer.colorspace = colormanage_colorspace_get_roled(
        is_data ? COLOR_ROLE_DATA : COLOR_ROLE_DEFAULT_BYTE);
    IMB_byte_from_float(dup);
  }
  return dup->byte_data() != nullptr;
}

static bool encode_direct_image(Image *img,
                                std::vector<uint8_t> &out_bytes,
                                std::string &out_mime)
{
  if (img == nullptr) {
    return false;
  }

  /* Fast Path 1: Zero-copy embedded PackedFile when already PNG or JPEG and unmodified. */
  if (!BKE_image_is_dirty(img) && img->packedfiles.is_single()) {
    const ImagePackedFile *imapf = img->packedfiles.first();
    const PackedFile *pf = (imapf != nullptr) ? imapf->packedfile : nullptr;
    if (pf != nullptr && pf->data != nullptr && pf->size >= 8) {
      const auto *raw = static_cast<const uint8_t *>(pf->data);
      const size_t n = size_t(pf->size);
      if (std::memcmp(raw, "\x89PNG\r\n\x1a\n", 8) == 0) {
        out_bytes.assign(raw, raw + n);
        out_mime = "image/png";
        return true;
      }
      if (raw[0] == 0xFFu && raw[1] == 0xD8u && raw[2] == 0xFFu) {
        out_bytes.assign(raw, raw + n);
        out_mime = "image/jpeg";
        return true;
      }
    }
  }

  /* Fast Path 2: Acquire ImBuf and encode PNG in memory via IMB_save_image_to_buffer
   * (OIIO writes bottom-up ImBuf as top-down PNG matching our `1.0f - uv.y` V-flip). */
  AcquiredImBuf acq(img);
  if (acq.ibuf == nullptr || acq.ibuf->x <= 0 || acq.ibuf->y <= 0 ||
      (acq.ibuf->byte_data() == nullptr && acq.ibuf->float_data() == nullptr))
  {
    return false;
  }
  ScopedImBuf dup(IMB_dupImBuf(acq.ibuf));
  if (!ensure_byte_pixels(dup.get(), img)) {
    return false;
  }
  dup->ftype = IMB_FTYPE_PNG;
  dup->foptions = ImbFormatOptions{};
  dup->foptions.compress = 15;
  dup->color_mode = byte_pixels_opaque(*dup) ? ImColorMode::RGB : ImColorMode::RGBA;
  Vector<uint8_t> encoded = IMB_save_image_to_buffer(dup.get(), ImBufFlags::ByteData);
  if (encoded.size() < 8 || std::memcmp(encoded.data(), "\x89PNG\r\n\x1a\n", 8) != 0) {
    return false;
  }
  out_bytes.assign(encoded.begin(), encoded.end());
  out_mime = "image/png";
  return true;
}

struct PackedChannelSpec {
  const Image *img = nullptr;
  /* 0=R, 1=G, 2=B, 3=A, -1=RGB2BW luminance, -2=constant value */
  int chan = -2;
  uint8_t const_val = 255;

  bool operator==(const PackedChannelSpec &o) const
  {
    return img == o.img && chan == o.chan && const_val == o.const_val;
  }
};

struct PackedImageKey {
  PackedChannelSpec ch[4];
  bool want_alpha = false;

  bool operator==(const PackedImageKey &o) const
  {
    return want_alpha == o.want_alpha && ch[0] == o.ch[0] && ch[1] == o.ch[1] &&
           ch[2] == o.ch[2] && ch[3] == o.ch[3];
  }
};

struct PackedImageKeyHash {
  size_t operator()(const PackedImageKey &k) const
  {
    uint64_t h = k.want_alpha ? 1u : 0u;
    for (int i = 0; i < 4; ++i) {
      h = get_default_hash(h, k.ch[i].img, k.ch[i].chan, k.ch[i].const_val);
    }
    return size_t(h);
  }
};

static bool encode_packed_image(const PackedImageKey &key, std::vector<uint8_t> &out_bytes)
{
  /* Collect unique source images and acquire their byte pixel buffers. */
  std::vector<Image *> uniq_imgs;
  for (int c = 0; c < 4; ++c) {
    if (key.ch[c].img != nullptr) {
      Image *im = const_cast<Image *>(key.ch[c].img);
      if (std::find(uniq_imgs.begin(), uniq_imgs.end(), im) == uniq_imgs.end()) {
        uniq_imgs.push_back(im);
      }
    }
  }
  if (uniq_imgs.empty()) {
    return false;
  }

  std::vector<ScopedImBuf> src_bufs;
  src_bufs.reserve(uniq_imgs.size());
  int width = 0;
  int height = 0;
  for (Image *im : uniq_imgs) {
    AcquiredImBuf acq(im);
    if (acq.ibuf == nullptr || acq.ibuf->x <= 0 || acq.ibuf->y <= 0 ||
        (acq.ibuf->byte_data() == nullptr && acq.ibuf->float_data() == nullptr))
    {
      return false;
    }
    if (width == 0) {
      width = acq.ibuf->x;
      height = acq.ibuf->y;
    }
    else if (acq.ibuf->x != width || acq.ibuf->y != height) {
      /* Mismatched texture sizes -> defer to io_scene_gltf2 for resampling. */
      return false;
    }
    ScopedImBuf dup(IMB_dupImBuf(acq.ibuf));
    if (!ensure_byte_pixels(dup.get(), im)) {
      return false;
    }
    src_bufs.push_back(std::move(dup));
  }

  const uint8_t *src_ptrs[4] = {nullptr, nullptr, nullptr, nullptr};
  for (int c = 0; c < 4; ++c) {
    if (key.ch[c].img != nullptr) {
      for (size_t i = 0; i < uniq_imgs.size(); ++i) {
        if (uniq_imgs[i] == key.ch[c].img) {
          src_ptrs[c] = src_bufs[i]->byte_data();
          break;
        }
      }
      if (src_ptrs[c] == nullptr) {
        return false;
      }
    }
  }

  ScopedImBuf out(
      IMB_allocImBuf(width, height, ImBufFlags::ByteData | ImBufFlags::UninitializedPixels));
  if (!out) {
    return false;
  }
  out->channels = 4;
  out->byte_buffer.colorspace = colormanage_colorspace_get_roled(COLOR_ROLE_DEFAULT_BYTE);
  uint8_t *dst = out->byte_data_for_write();
  const int64_t num_pixels = int64_t(width) * int64_t(height);

  for (int64_t p = 0; p < num_pixels; ++p) {
    const int64_t off = p * 4;
    for (int c = 0; c < 4; ++c) {
      const uint8_t *sp = src_ptrs[c];
      if (sp == nullptr) {
        dst[off + c] = key.ch[c].const_val;
      }
      else if (key.ch[c].chan >= 0 && key.ch[c].chan <= 3) {
        dst[off + c] = sp[off + key.ch[c].chan];
      }
      else {
        /* RGB2BW luminance matching io_scene_gltf2 (0.2989 R + 0.5870 G + 0.1140 B). */
        const float bw = (sp[off + 0] * 0.2989f + sp[off + 1] * 0.5870f + sp[off + 2] * 0.1140f) *
                         (1.0f / 255.0f);
        dst[off + c] = unit_float_to_uchar_clamp(bw);
      }
    }
  }

  out->ftype = IMB_FTYPE_PNG;
  out->foptions = ImbFormatOptions{};
  out->foptions.compress = 15;
  out->color_mode = (key.want_alpha && !byte_pixels_opaque(*out)) ? ImColorMode::RGBA :
                                                                    ImColorMode::RGB;
  Vector<uint8_t> encoded = IMB_save_image_to_buffer(out.get(), ImBufFlags::ByteData);
  if (encoded.size() < 8 || std::memcmp(encoded.data(), "\x89PNG\r\n\x1a\n", 8) != 0) {
    return false;
  }
  out_bytes.assign(encoded.begin(), encoded.end());
  return true;
}

static size_t append_bin_aligned(std::vector<uint8_t> &bin, const void *src, size_t nbytes)
{
  while ((bin.size() & 3u) != 0) bin.push_back(0);
  const size_t off = bin.size();
  const auto *p = static_cast<const uint8_t *>(src);
  bin.insert(bin.end(), p, p + nbytes);
  while ((bin.size() & 3u) != 0) bin.push_back(0);
  return off;
}

struct GltfTextureRegistry {
  std::vector<uint8_t> &bin;
  Json &buffer_views;
  Json images = Json::array();
  Json samplers = Json::array();
  Json textures = Json::array();

  std::unordered_map<const Image *, int> direct_image_map;
  std::unordered_map<PackedImageKey, int, PackedImageKeyHash> packed_image_map;
  std::unordered_map<SamplerSpec, int, SamplerSpecHash> sampler_map;
  std::unordered_map<uint64_t, int> texture_map;

  int get_or_add_sampler(const SamplerSpec &spec)
  {
    auto it = sampler_map.find(spec);
    if (it != sampler_map.end()) {
      return it->second;
    }
    const int idx = int(samplers.size());
    samplers.push_back({
        {"magFilter", spec.mag_filter},
        {"minFilter", spec.min_filter},
        {"wrapS", spec.wrap_s},
        {"wrapT", spec.wrap_t},
    });
    sampler_map[spec] = idx;
    return idx;
  }

  int get_or_add_texture(int image_idx, const SamplerSpec &spec)
  {
    if (image_idx < 0) {
      return -1;
    }
    const int samp_idx = get_or_add_sampler(spec);
    const uint64_t tkey = (uint64_t(uint32_t(image_idx)) << 32) | uint64_t(uint32_t(samp_idx));
    auto it = texture_map.find(tkey);
    if (it != texture_map.end()) {
      return it->second;
    }
    const int tidx = int(textures.size());
    textures.push_back({{"source", image_idx}, {"sampler", samp_idx}});
    texture_map[tkey] = tidx;
    return tidx;
  }

  int get_or_add_direct_image(Image *img)
  {
    if (img == nullptr) {
      return -1;
    }
    auto it = direct_image_map.find(img);
    if (it != direct_image_map.end()) {
      return it->second;
    }
    std::vector<uint8_t> bytes;
    std::string mime;
    if (!encode_direct_image(img, bytes, mime) || bytes.empty()) {
      return -1;
    }
    const size_t off = append_bin_aligned(bin, bytes.data(), bytes.size());
    const int bv_idx = int(buffer_views.size());
    /* Per glTF 2.0 spec, bufferViews referenced by images must NOT specify target. */
    buffer_views.push_back({{"buffer", 0}, {"byteOffset", off}, {"byteLength", bytes.size()}});
    const int img_idx = int(images.size());
    images.push_back({
        {"name", std::string(img->id.name + 2)},
        {"bufferView", bv_idx},
        {"mimeType", mime},
    });
    direct_image_map[img] = img_idx;
    return img_idx;
  }

  int get_or_add_packed_image(const PackedImageKey &key, const std::string &name)
  {
    auto it = packed_image_map.find(key);
    if (it != packed_image_map.end()) {
      return it->second;
    }
    std::vector<uint8_t> bytes;
    if (!encode_packed_image(key, bytes) || bytes.empty()) {
      return -1;
    }
    const size_t off = append_bin_aligned(bin, bytes.data(), bytes.size());
    const int bv_idx = int(buffer_views.size());
    buffer_views.push_back({{"buffer", 0}, {"byteOffset", off}, {"byteLength", bytes.size()}});
    const int img_idx = int(images.size());
    images.push_back({
        {"name", name},
        {"bufferView", bv_idx},
        {"mimeType", "image/png"},
    });
    packed_image_map[key] = img_idx;
    return img_idx;
  }
};

static bool build_material_json(const SimplePbrMat &pbr,
                                GltfTextureRegistry &tex_reg,
                                Json &r_mat_json)
{
  Json pbr_json = {
      {"baseColorFactor",
       {pbr.base_color[0], pbr.base_color[1], pbr.base_color[2], pbr.base_color[3]}},
      {"metallicFactor", pbr.metallic},
      {"roughnessFactor", pbr.roughness},
  };

  /* Base Color + Alpha texture */
  if (pbr.has_base_color_tex || pbr.has_alpha_tex) {
    int base_tex_idx = -1;
    if (pbr.has_base_color_tex &&
        (!pbr.has_alpha_tex ||
         (pbr.alpha_src.image == pbr.base_color_tex.image && pbr.alpha_src.channel == 3)))
    {
      /* Zero-copy direct RGBA/RGB image path (standard textured albedo and TreeGen leaf cutout). */
      const int img_idx = tex_reg.get_or_add_direct_image(pbr.base_color_tex.image);
      base_tex_idx = tex_reg.get_or_add_texture(img_idx, pbr.base_color_tex.sampler);
    }
    else {
      /* Pack Base Color RGB + separate Alpha texture into one RGBA PNG. */
      PackedImageKey pkey;
      pkey.want_alpha = true;
      if (pbr.has_base_color_tex) {
        pkey.ch[0] = {pbr.base_color_tex.image, 0, 255};
        pkey.ch[1] = {pbr.base_color_tex.image, 1, 255};
        pkey.ch[2] = {pbr.base_color_tex.image, 2, 255};
      }
      else {
        pkey.ch[0] = {nullptr, -2, 255};
        pkey.ch[1] = {nullptr, -2, 255};
        pkey.ch[2] = {nullptr, -2, 255};
      }
      pkey.ch[3] = {pbr.alpha_src.image, pbr.alpha_src.channel, 255};
      const SamplerSpec &samp = pbr.has_base_color_tex ? pbr.base_color_tex.sampler :
                                                         pbr.alpha_src.sampler;
      const int img_idx = tex_reg.get_or_add_packed_image(pkey, pbr.name + "_BaseColorAlpha");
      base_tex_idx = tex_reg.get_or_add_texture(img_idx, samp);
    }
    if (base_tex_idx < 0) {
      return false;
    }
    pbr_json["baseColorTexture"] = {{"index", base_tex_idx}};
  }

  /* Metallic-Roughness + Occlusion (ORM) textures */
  int mr_tex_idx = -1;
  int ao_tex_idx = -1;
  const bool need_mr = pbr.has_roughness_tex || pbr.has_metallic_tex;
  if (need_mr) {
    /* Zero-copy ORM fast path when channels already lie on glTF G (roughness) / B (metallic). */
    const bool rough_is_g = !pbr.has_roughness_tex || (pbr.roughness_src.channel == 1);
    const bool metal_is_b = !pbr.has_metallic_tex || (pbr.metallic_src.channel == 2);
    const bool same_mr_img = (!pbr.has_roughness_tex || !pbr.has_metallic_tex ||
                              pbr.roughness_src.image == pbr.metallic_src.image);
    const bool zero_unlinked_partner =
        (pbr.has_roughness_tex && pbr.has_metallic_tex) ||
        (pbr.has_roughness_tex && !pbr.has_metallic_tex && pbr.metallic <= 1e-6) ||
        (!pbr.has_roughness_tex && pbr.has_metallic_tex && pbr.roughness <= 1e-6);

    if (rough_is_g && metal_is_b && same_mr_img && zero_unlinked_partner) {
      Image *orm_img = pbr.has_roughness_tex ? pbr.roughness_src.image : pbr.metallic_src.image;
      const SamplerSpec &samp = pbr.has_roughness_tex ? pbr.roughness_src.sampler :
                                                        pbr.metallic_src.sampler;
      const int img_idx = tex_reg.get_or_add_direct_image(orm_img);
      mr_tex_idx = tex_reg.get_or_add_texture(img_idx, samp);
      if (mr_tex_idx < 0) {
        return false;
      }
      if (pbr.has_occlusion_tex && pbr.occlusion_src.image == orm_img &&
          pbr.occlusion_src.channel == 0)
      {
        /* Share exact same texture index for packed ORM Occlusion (zero extra bytes!). */
        ao_tex_idx = mr_tex_idx;
      }
    }
    else {
      /* Pack synthetic ORM PNG (R=Occlusion or 255, G=Roughness or 255, B=Metallic or 255). */
      PackedImageKey pkey;
      pkey.want_alpha = false;
      if (pbr.has_occlusion_tex) {
        pkey.ch[0] = {pbr.occlusion_src.image, pbr.occlusion_src.channel, 255};
      }
      else {
        pkey.ch[0] = {nullptr, -2, 255};
      }
      if (pbr.has_roughness_tex) {
        pkey.ch[1] = {pbr.roughness_src.image, pbr.roughness_src.channel, 255};
      }
      else {
        pkey.ch[1] = {nullptr, -2, 255};
      }
      if (pbr.has_metallic_tex) {
        pkey.ch[2] = {pbr.metallic_src.image, pbr.metallic_src.channel, 255};
      }
      else {
        pkey.ch[2] = {nullptr, -2, 255};
      }
      pkey.ch[3] = {nullptr, -2, 255};
      const SamplerSpec &samp = pbr.has_roughness_tex ? pbr.roughness_src.sampler :
                                                        pbr.metallic_src.sampler;
      const int img_idx = tex_reg.get_or_add_packed_image(pkey, pbr.name + "_ORM");
      mr_tex_idx = tex_reg.get_or_add_texture(img_idx, samp);
      if (mr_tex_idx < 0) {
        return false;
      }
      if (pbr.has_occlusion_tex) {
        ao_tex_idx = mr_tex_idx;
      }
    }
    pbr_json["metallicRoughnessTexture"] = {{"index", mr_tex_idx}};
  }

  /* Standalone Occlusion texture (when not already shared with ORM above) */
  if (pbr.has_occlusion_tex && ao_tex_idx < 0) {
    if (pbr.occlusion_src.channel == 0) {
      const int img_idx = tex_reg.get_or_add_direct_image(pbr.occlusion_src.image);
      ao_tex_idx = tex_reg.get_or_add_texture(img_idx, pbr.occlusion_src.sampler);
    }
    else {
      PackedImageKey pkey;
      pkey.want_alpha = false;
      pkey.ch[0] = {pbr.occlusion_src.image, pbr.occlusion_src.channel, 255};
      pkey.ch[1] = {nullptr, -2, 255};
      pkey.ch[2] = {nullptr, -2, 255};
      pkey.ch[3] = {nullptr, -2, 255};
      const int img_idx = tex_reg.get_or_add_packed_image(pkey, pbr.name + "_Occlusion");
      ao_tex_idx = tex_reg.get_or_add_texture(img_idx, pbr.occlusion_src.sampler);
    }
    if (ao_tex_idx < 0) {
      return false;
    }
  }

  Json mj = {
      {"name", pbr.name},
      {"doubleSided", pbr.double_sided},
      {"pbrMetallicRoughness", std::move(pbr_json)},
  };

  if (pbr.alpha_mode == AlphaMode::Mask) {
    mj["alphaMode"] = "MASK";
    mj["alphaCutoff"] = pbr.alpha_cutoff;
  }
  else if (pbr.alpha_mode == AlphaMode::Blend) {
    mj["alphaMode"] = "BLEND";
  }

  if (pbr.has_normal_tex) {
    const int img_idx = tex_reg.get_or_add_direct_image(pbr.normal_tex.image);
    const int nrm_tex_idx = tex_reg.get_or_add_texture(img_idx, pbr.normal_tex.sampler);
    if (nrm_tex_idx < 0) {
      return false;
    }
    Json nrm_json = {{"index", nrm_tex_idx}};
    if (std::abs(pbr.normal_scale - 1.0) > 1e-5) {
      nrm_json["scale"] = pbr.normal_scale;
    }
    mj["normalTexture"] = std::move(nrm_json);
  }

  if (ao_tex_idx >= 0) {
    Json ao_json = {{"index", ao_tex_idx}};
    if (std::abs(pbr.occlusion_strength - 1.0) > 1e-5) {
      ao_json["strength"] = pbr.occlusion_strength;
    }
    mj["occlusionTexture"] = std::move(ao_json);
  }

  if (pbr.has_emissive) {
    mj["emissiveFactor"] = {pbr.emissive[0], pbr.emissive[1], pbr.emissive[2]};
    if (pbr.has_emissive_tex) {
      const int img_idx = tex_reg.get_or_add_direct_image(pbr.emissive_tex.image);
      const int em_tex_idx = tex_reg.get_or_add_texture(img_idx, pbr.emissive_tex.sampler);
      if (em_tex_idx < 0) {
        return false;
      }
      mj["emissiveTexture"] = {{"index", em_tex_idx}};
    }
  }

  r_mat_json = std::move(mj);
  return true;
}

static bool check_mat_uv_compatibility(const SimplePbrMat &pbr,
                                       const StringRef active_uv_name,
                                       const bool use_uv)
{
  auto check_uv_name = [&](const std::string &req_name) -> bool {
    if (!use_uv) {
      return false;
    }
    if (!req_name.empty() && StringRef(req_name) != active_uv_name) {
      return false;
    }
    return true;
  };
  if (pbr.has_base_color_tex && !check_uv_name(pbr.base_color_tex.uv_map_name)) return false;
  if (pbr.has_alpha_tex && !check_uv_name(pbr.alpha_src.uv_map_name)) return false;
  if (pbr.has_normal_tex && !check_uv_name(pbr.normal_tex.uv_map_name)) return false;
  if (pbr.has_roughness_tex && !check_uv_name(pbr.roughness_src.uv_map_name)) return false;
  if (pbr.has_metallic_tex && !check_uv_name(pbr.metallic_src.uv_map_name)) return false;
  if (pbr.has_occlusion_tex && !check_uv_name(pbr.occlusion_src.uv_map_name)) return false;
  if (pbr.has_emissive_tex && !check_uv_name(pbr.emissive_tex.uv_map_name)) return false;
  return true;
}

struct SharedMeshKey {
  const Mesh *mesh = nullptr;
  std::vector<const Material *> slot_mats;

  bool operator==(const SharedMeshKey &o) const
  {
    return mesh == o.mesh && slot_mats == o.slot_mats;
  }
};

struct SharedMeshKeyHash {
  size_t operator()(const SharedMeshKey &k) const
  {
    uint64_t h = get_default_hash(k.mesh, k.slot_mats.size());
    for (const Material *m : k.slot_mats) {
      h = get_default_hash(h, m);
    }
    return size_t(h);
  }
};

static inline float3 to_gltf_pos(const float3 &p, bool yup)
{
  return yup ? float3(p.x, p.z, -p.y) : p;
}

static inline float3 to_gltf_nrm(const float3 &n, bool yup)
{
  float x = n.x, y = n.y, z = n.z;
  const float len = std::sqrt(x * x + y * y + z * z);
  if (len > 1e-12f) {
    x /= len;
    y /= len;
    z /= len;
  }
  else {
    x = 0.0f;
    y = 0.0f;
    z = 1.0f;
  }
  return yup ? float3(x, z, -y) : float3(x, y, z);
}

static bool is_identity_mat4(const float4x4 &m)
{
  for (int c = 0; c < 4; ++c) {
    for (int r = 0; r < 4; ++r) {
      const float exp = (c == r) ? 1.0f : 0.0f;
      if (std::abs(m[c][r] - exp) > 1e-6f) return false;
    }
  }
  return true;
}

/* Convert Blender Z-up column-major 4x4 matrix M to glTF Y-up: C * M * C^-1 where C(x,y,z)=(x,z,-y). */
static float4x4 mat4_zup_to_yup(const float4x4 &m)
{
  float4x4 c = float4x4::identity();
  c[1][1] = 0.0f;
  c[1][2] = -1.0f;
  c[2][1] = 1.0f;
  c[2][2] = 0.0f;
  float4x4 cinv = float4x4::identity();
  cinv[1][1] = 0.0f;
  cinv[1][2] = 1.0f;
  cinv[2][1] = -1.0f;
  cinv[2][2] = 0.0f;
  return c * m * cinv;
}

}  // namespace

PyObject *BPY_angelo_gltf_try_export(PyObject * /*self*/, PyObject *args, PyObject *kwds)
{
  static const char *kwlist[] = {
      "filepath",
      "objects",
      "depsgraph",
      "apply_modifiers",
      "export_materials",
      "export_yup",
      "export_normals",
      "export_texcoords",
      nullptr,
  };
  const char *filepath = nullptr;
  PyObject *py_objects = nullptr;
  PyObject *py_depsgraph = Py_None;
  int apply_modifiers = 1;
  const char *export_materials = "EXPORT";
  int export_yup = 1;
  int export_normals = 1;
  int export_texcoords = 1;

  if (!PyArg_ParseTupleAndKeywords(args,
                                   kwds,
                                   "sO|Opsppp:try_export",
                                   const_cast<char **>(kwlist),
                                   &filepath,
                                   &py_objects,
                                   &py_depsgraph,
                                   &apply_modifiers,
                                   &export_materials,
                                   &export_yup,
                                   &export_normals,
                                   &export_texcoords))
  {
    return nullptr;
  }

  /* Confined (agent) scripts always take Python's audited file & RNA gates. */
  if (BPY_angelo_guard_confined()) {
    Py_RETURN_FALSE;
  }
  if (!filepath || filepath[0] == '\0') {
    Py_RETURN_FALSE;
  }

  const bool mats_export = (std::strcmp(export_materials, "EXPORT") == 0);
  const bool mats_none = (std::strcmp(export_materials, "NONE") == 0);
  if (!mats_export && !mats_none) {
    Py_RETURN_FALSE;
  }

  const bool p1_enabled = cpp_textured_glb_enabled();

  Depsgraph *depsgraph = nullptr;
  if (py_depsgraph != Py_None) {
    if (!BPy_StructRNA_Check(py_depsgraph)) Py_RETURN_FALSE;
    auto *pyrna = reinterpret_cast<BPy_StructRNA *>(py_depsgraph);
    if (pyrna_struct_validity_check(pyrna) == -1) {
      PyErr_Clear();
      Py_RETURN_FALSE;
    }
    if (!pyrna->ptr.has_value()) Py_RETURN_FALSE;
    const PointerRNA &ptr = *pyrna->ptr;
    if (ptr.type == nullptr || ptr.data == nullptr || !RNA_struct_is_a(ptr.type, RNA_Depsgraph)) {
      Py_RETURN_FALSE;
    }
    depsgraph = static_cast<Depsgraph *>(ptr.data);
  }

  PyObject *seq = PySequence_Fast(py_objects, "objects must be a sequence");
  if (!seq) return nullptr;
  const Py_ssize_t n_objs = PySequence_Fast_GET_SIZE(seq);
  if (n_objs <= 0) {
    Py_DECREF(seq);
    Py_RETURN_FALSE;
  }

  std::vector<Object *> objs;
  objs.reserve(size_t(n_objs));
  for (Py_ssize_t i = 0; i < n_objs; ++i) {
    PyObject *item = PySequence_Fast_GET_ITEM(seq, i);
    if (!BPy_StructRNA_Check(item)) {
      Py_DECREF(seq);
      Py_RETURN_FALSE;
    }
    auto *pyrna = reinterpret_cast<BPy_StructRNA *>(item);
    if (pyrna_struct_validity_check(pyrna) == -1) {
      PyErr_Clear();
      Py_DECREF(seq);
      Py_RETURN_FALSE;
    }
    if (!pyrna->ptr.has_value()) {
      Py_DECREF(seq);
      Py_RETURN_FALSE;
    }
    const PointerRNA &ptr = *pyrna->ptr;
    if (ptr.type == nullptr || ptr.data == nullptr || !RNA_struct_is_a(ptr.type, RNA_Object)) {
      Py_DECREF(seq);
      Py_RETURN_FALSE;
    }
    Object *ob = static_cast<Object *>(ptr.data);
    if (ob == nullptr || ob->type != OB_MESH) {
      Py_DECREF(seq);
      Py_RETURN_FALSE;
    }
    if (ob->adt != nullptr || ob->rigidbody_object != nullptr ||
        ob->rigidbody_constraint != nullptr || ob->instance_collection != nullptr ||
        (ob->transflag & OB_DUPLI) != 0 || !BLI_listbase_is_empty(&ob->particlesystem) ||
        (!p1_enabled && ob->id.properties != nullptr))
    {
      Py_DECREF(seq);
      Py_RETURN_FALSE;
    }
    for (const ModifierData &md : ob->modifiers) {
      if (md.type == eModifierType_Armature) {
        Py_DECREF(seq);
        Py_RETURN_FALSE;
      }
    }
    objs.push_back(ob);
  }
  Py_DECREF(seq);

  try {
    std::vector<uint8_t> bin;
    Json buffer_views = Json::array();
    Json accessors = Json::array();
    Json materials_json = Json::array();
    Json meshes_json = Json::array();
    Json nodes_json = Json::array();
    Json scene_nodes = Json::array();

    GltfTextureRegistry tex_reg{bin, buffer_views};
    struct CachedMatEntry {
      int gltf_idx = -1;
      SimplePbrMat pbr;
    };
    std::unordered_map<const Material *, CachedMatEntry> mat_cache_map;
    std::unordered_map<SharedMeshKey, int, SharedMeshKeyHash> shared_mesh_map;

    for (Object *ob_orig : objs) {
      Object *ob = (apply_modifiers && depsgraph != nullptr) ? DEG_get_evaluated(depsgraph, ob_orig) :
                                                               ob_orig;
      if (ob == nullptr) Py_RETURN_FALSE;
      const Mesh *mesh = (apply_modifiers && depsgraph != nullptr) ?
                             BKE_object_get_evaluated_mesh(ob) :
                             id_cast<const Mesh *>(ob_orig->data);
      if (mesh == nullptr) {
        mesh = id_cast<const Mesh *>(ob_orig->data);
      }
      if (mesh == nullptr || mesh->key != nullptr || mesh->adt != nullptr ||
          (!p1_enabled && mesh->id.properties != nullptr))
      {
        Py_RETURN_FALSE;
      }

      /* Shared Mesh* datablock deduplication (zero-copy glTF instancing). */
      SharedMeshKey mesh_key;
      if (p1_enabled) {
        mesh_key.mesh = mesh;
        if (mats_export) {
          const int slot_count = std::max(int(ob->totcol), int(mesh->totcol));
          mesh_key.slot_mats.reserve(size_t(slot_count));
          for (int s = 0; s < slot_count; ++s) {
            mesh_key.slot_mats.push_back(BKE_object_material_get(ob, short(s + 1)));
          }
          while (!mesh_key.slot_mats.empty() && mesh_key.slot_mats.back() == nullptr) {
            mesh_key.slot_mats.pop_back();
          }
        }
        auto mesh_it = shared_mesh_map.find(mesh_key);
        if (mesh_it != shared_mesh_map.end()) {
          Json node = {{"name", std::string(ob_orig->id.name + 2)}, {"mesh", mesh_it->second}};
          const float4x4 world_m = ob->object_to_world();
          const float4x4 gltf_m = export_yup ? mat4_zup_to_yup(world_m) : world_m;
          if (!is_identity_mat4(gltf_m)) {
            Json mat_arr = Json::array();
            for (int c = 0; c < 4; ++c) {
              for (int r = 0; r < 4; ++r) {
                mat_arr.push_back(double(gltf_m[c][r]));
              }
            }
            node["matrix"] = std::move(mat_arr);
          }
          const int node_idx = int(nodes_json.size());
          nodes_json.push_back(std::move(node));
          scene_nodes.push_back(node_idx);
          continue;
        }
      }

      const Span<float3> vert_pos = mesh->vert_positions();
      const Span<int> corner_verts = mesh->corner_verts();
      const Span<int3> corner_tris = mesh->corner_tris();
      const Span<int> tri_faces = mesh->corner_tri_faces();
      if (corner_tris.is_empty() || vert_pos.is_empty()) {
        Py_RETURN_FALSE;
      }

      const Span<float3> corner_nrms = export_normals ? mesh->corner_normals() : Span<float3>{};
      const bool use_nrms = (export_normals != 0 && corner_nrms.size() == corner_verts.size());

      const bke::AttributeAccessor attrs = mesh->attributes();

      VArraySpan<float2> uv_span;
      bool use_uv = false;
      const StringRef active_uv_name = mesh->active_uv_map_name();
      if (export_texcoords && !active_uv_name.is_empty()) {
        if (const auto uv_attr = attrs.lookup<float2>(active_uv_name, bke::AttrDomain::Corner)) {
          uv_span = VArraySpan<float2>(*uv_attr);
          if (uv_span.size() == corner_verts.size()) {
            use_uv = true;
          }
        }
      }

      const VArray<int> mat_indices = *attrs.lookup_or_default<int>(
          "material_index", bke::AttrDomain::Face, 0);

      /* Group triangles by material slot index (skip hash-map bucketing when single-material). */
      const bool single_mat = mat_indices.is_single();
      std::unordered_map<int, std::vector<int64_t>> tri_buckets;
      std::vector<int> bucket_order;
      if (single_mat) {
        bucket_order.push_back(std::max(0, mat_indices.get_internal_single()));
      }
      else {
        for (int64_t t = 0; t < corner_tris.size(); ++t) {
          const int f = tri_faces[t];
          const int mi = std::max(0, mat_indices[f]);
          auto &b = tri_buckets[mi];
          if (b.empty()) bucket_order.push_back(mi);
          b.push_back(t);
        }
        std::sort(bucket_order.begin(), bucket_order.end());
      }

      /* Pre-resolve all materials for this mesh so unsupported shaders/UV/VC mismatches fail fast
       * before allocating vertex buffers, and so we know which color attribute (if any) is needed. */
      std::vector<int> bucket_gltf_mats(bucket_order.size(), -1);
      bool mat_requires_vc = false;
      std::string requested_vc_name;
      if (mats_export) {
        for (size_t bi = 0; bi < bucket_order.size(); ++bi) {
          const int mi = bucket_order[bi];
          Material *mat = BKE_object_material_get(ob, short(mi + 1));
          if (mat == nullptr) {
            continue;
          }
          auto it = mat_cache_map.find(mat);
          if (it == mat_cache_map.end()) {
            SimplePbrMat pbr;
            if (!extract_material(mat, p1_enabled, pbr)) {
              Py_RETURN_FALSE;
            }
            if (p1_enabled && !check_mat_uv_compatibility(pbr, active_uv_name, use_uv)) {
              Py_RETURN_FALSE;
            }
            Json mj;
            if (!build_material_json(pbr, tex_reg, mj)) {
              Py_RETURN_FALSE;
            }
            const int gltf_mat_idx = int(materials_json.size());
            materials_json.push_back(std::move(mj));
            auto inserted = mat_cache_map.emplace(mat, CachedMatEntry{gltf_mat_idx, std::move(pbr)});
            it = inserted.first;
          }
          else if (p1_enabled && !check_mat_uv_compatibility(it->second.pbr, active_uv_name, use_uv))
          {
            Py_RETURN_FALSE;
          }
          bucket_gltf_mats[bi] = it->second.gltf_idx;
          if (it->second.pbr.uses_vertex_color) {
            if (mat_requires_vc && !it->second.pbr.vertex_color_name.empty() &&
                !requested_vc_name.empty() &&
                it->second.pbr.vertex_color_name != requested_vc_name)
            {
              /* Multiple distinct vertex-color layers across slots -> defer to io_scene_gltf2. */
              Py_RETURN_FALSE;
            }
            mat_requires_vc = true;
            if (!it->second.pbr.vertex_color_name.empty()) {
              requested_vc_name = it->second.pbr.vertex_color_name;
            }
          }
        }
      }

      /* Resolve COLOR_0 vertex color attribute when P1 is enabled. */
      bool use_color = false;
      bool color_is_corner = false;
      bool color_is_byte = false;
      VArraySpan<ColorGeometry4f> col_f_span;
      VArraySpan<ColorGeometry4b> col_b_span;
      if (p1_enabled) {
        std::string col_name;
        if (!requested_vc_name.empty()) {
          col_name = requested_vc_name;
        }
        else if (mesh->default_color_attribute != nullptr &&
                 mesh->default_color_attribute[0] != '\0')
        {
          col_name = mesh->default_color_attribute;
        }
        else if (mesh->active_color_attribute != nullptr &&
                 mesh->active_color_attribute[0] != '\0')
        {
          col_name = mesh->active_color_attribute;
        }

        if (!col_name.empty()) {
          const std::optional<bke::AttributeMetaData> meta = attrs.lookup_meta_data(col_name);
          if (meta.has_value() &&
              (meta->domain == bke::AttrDomain::Point || meta->domain == bke::AttrDomain::Corner))
          {
            const int64_t expected_size = (meta->domain == bke::AttrDomain::Corner) ?
                                              corner_verts.size() :
                                              vert_pos.size();
            if (meta->data_type == bke::AttrType::ColorFloat) {
              if (const auto attr = attrs.lookup<ColorGeometry4f>(col_name, meta->domain)) {
                col_f_span = VArraySpan<ColorGeometry4f>(*attr);
                if (col_f_span.size() == expected_size) {
                  use_color = true;
                  color_is_corner = (meta->domain == bke::AttrDomain::Corner);
                  color_is_byte = false;
                }
              }
            }
            else if (meta->data_type == bke::AttrType::ColorByte) {
              if (const auto attr = attrs.lookup<ColorGeometry4b>(col_name, meta->domain)) {
                col_b_span = VArraySpan<ColorGeometry4b>(*attr);
                if (col_b_span.size() == expected_size) {
                  use_color = true;
                  color_is_corner = (meta->domain == bke::AttrDomain::Corner);
                  color_is_byte = true;
                }
              }
            }
          }
        }
        if (mat_requires_vc && !use_color) {
          /* Material referenced a missing/unsupported color attribute -> defer to io_scene_gltf2. */
          Py_RETURN_FALSE;
        }
      }

      auto read_linear_color = [&](int v, int c, float out_rgba[4]) -> bool {
        const int idx = color_is_corner ? c : v;
        if (color_is_byte) {
          const ColorGeometry4f dec = color::decode(col_b_span[idx]);
          out_rgba[0] = std::clamp(dec.r, 0.0f, 1.0f);
          out_rgba[1] = std::clamp(dec.g, 0.0f, 1.0f);
          out_rgba[2] = std::clamp(dec.b, 0.0f, 1.0f);
          out_rgba[3] = std::clamp(dec.a, 0.0f, 1.0f);
          return true;
        }
        const ColorGeometry4f &cf = col_f_span[idx];
        if (!std::isfinite(cf.r) || !std::isfinite(cf.g) || !std::isfinite(cf.b) ||
            !std::isfinite(cf.a))
        {
          return false;
        }
        out_rgba[0] = std::clamp(cf.r, 0.0f, 1.0f);
        out_rgba[1] = std::clamp(cf.g, 0.0f, 1.0f);
        out_rgba[2] = std::clamp(cf.b, 0.0f, 1.0f);
        out_rgba[3] = std::clamp(cf.a, 0.0f, 1.0f);
        return true;
      };

      const bool smooth_point_nrms = (use_nrms &&
                                      mesh->normals_domain() == bke::MeshNormalDomain::Point);
      const Span<float3> vert_nrms = smooth_point_nrms ? mesh->vert_normals() : Span<float3>{};
      const bool direct_vert_fast_path =
          (bucket_order.size() == 1 && !use_uv && (!use_color || !color_is_corner) &&
           (!use_nrms || (smooth_point_nrms && vert_nrms.size() == vert_pos.size())));

      Json prims_json = Json::array();
      for (size_t bi = 0; bi < bucket_order.size(); ++bi) {
        const int mi = bucket_order[bi];
        const int gltf_mat_idx = bucket_gltf_mats[bi];

        std::vector<float> out_pos;
        std::vector<float> out_nrm;
        std::vector<float> out_uv;
        std::vector<float> out_col;
        std::vector<uint32_t> out_idx;
        float mn[3] = {std::numeric_limits<float>::infinity(),
                       std::numeric_limits<float>::infinity(),
                       std::numeric_limits<float>::infinity()};
        float mx[3] = {-std::numeric_limits<float>::infinity(),
                       -std::numeric_limits<float>::infinity(),
                       -std::numeric_limits<float>::infinity()};

        if (direct_vert_fast_path) {
          /* Zero-hash linear fast path for single-material smooth/no-UV meshes (10x+ faster on high-poly). */
          const int64_t nv = vert_pos.size();
          out_pos.resize(size_t(nv) * 3);
          if (use_nrms) out_nrm.resize(size_t(nv) * 3);
          if (use_color) out_col.resize(size_t(nv) * 4);
          for (int64_t v = 0; v < nv; ++v) {
            const float3 p_raw = vert_pos[v];
            if (!std::isfinite(p_raw.x) || !std::isfinite(p_raw.y) || !std::isfinite(p_raw.z)) {
              Py_RETURN_FALSE;
            }
            const float3 p = to_gltf_pos(p_raw, export_yup != 0);
            out_pos[size_t(v) * 3 + 0] = p.x;
            out_pos[size_t(v) * 3 + 1] = p.y;
            out_pos[size_t(v) * 3 + 2] = p.z;
            mn[0] = std::min(mn[0], p.x);
            mn[1] = std::min(mn[1], p.y);
            mn[2] = std::min(mn[2], p.z);
            mx[0] = std::max(mx[0], p.x);
            mx[1] = std::max(mx[1], p.y);
            mx[2] = std::max(mx[2], p.z);
            if (use_nrms) {
              const float3 n = to_gltf_nrm(vert_nrms[v], export_yup != 0);
              out_nrm[size_t(v) * 3 + 0] = n.x;
              out_nrm[size_t(v) * 3 + 1] = n.y;
              out_nrm[size_t(v) * 3 + 2] = n.z;
            }
            if (use_color) {
              float rgba[4];
              if (!read_linear_color(int(v), 0, rgba)) {
                Py_RETURN_FALSE;
              }
              out_col[size_t(v) * 4 + 0] = rgba[0];
              out_col[size_t(v) * 4 + 1] = rgba[1];
              out_col[size_t(v) * 4 + 2] = rgba[2];
              out_col[size_t(v) * 4 + 3] = rgba[3];
            }
          }
          const int64_t nt = corner_tris.size();
          out_idx.resize(size_t(nt) * 3);
          for (int64_t t = 0; t < nt; ++t) {
            const int3 &ct = corner_tris[t];
            out_idx[size_t(t) * 3 + 0] = uint32_t(corner_verts[ct[0]]);
            out_idx[size_t(t) * 3 + 1] = uint32_t(corner_verts[ct[1]]);
            out_idx[size_t(t) * 3 + 2] = uint32_t(corner_verts[ct[2]]);
          }
        }
        else {
          const int64_t tri_count = single_mat ? corner_tris.size() :
                                                 int64_t(tri_buckets[mi].size());
          const int64_t est_verts = std::min<int64_t>(tri_count * 3, vert_pos.size() * 2 + 16);
          Map<FastVertKey, uint32_t> dedup;
          dedup.reserve(est_verts);
          out_pos.reserve(size_t(est_verts) * 3);
          if (use_nrms) out_nrm.reserve(size_t(est_verts) * 3);
          if (use_uv) out_uv.reserve(size_t(est_verts) * 2);
          if (use_color) out_col.reserve(size_t(est_verts) * 4);
          out_idx.reserve(size_t(tri_count) * 3);

          auto emit_tri = [&](int64_t ti) -> bool {
            const int3 &ct = corner_tris[ti];
            for (int k = 0; k < 3; ++k) {
              const int c = ct[k];
              const int v = corner_verts[c];
              const float3 p_raw = vert_pos[v];
              if (!std::isfinite(p_raw.x) || !std::isfinite(p_raw.y) || !std::isfinite(p_raw.z)) {
                return false;
              }
              const float3 p = to_gltf_pos(p_raw, export_yup != 0);
              const float3 n = use_nrms ? to_gltf_nrm(corner_nrms[c], export_yup != 0) :
                                          float3(0, 0, 1);
              const float2 uv = use_uv ? float2(uv_span[c].x, 1.0f - uv_span[c].y) : float2(0, 0);
              float rgba[4] = {1.0f, 1.0f, 1.0f, 1.0f};
              if (use_color && !read_linear_color(v, c, rgba)) {
                return false;
              }

              FastVertKey key;
              key.v = v;
              if (use_nrms) {
                key.n[0] = fbits(n.x);
                key.n[1] = fbits(n.y);
                key.n[2] = fbits(n.z);
              }
              if (use_uv) {
                key.uv[0] = fbits(uv.x);
                key.uv[1] = fbits(uv.y);
              }
              if (use_color) {
                key.col[0] = fbits(rgba[0]);
                key.col[1] = fbits(rgba[1]);
                key.col[2] = fbits(rgba[2]);
                key.col[3] = fbits(rgba[3]);
              }

              uint32_t vi = 0;
              if (const uint32_t *found = dedup.lookup_ptr(key)) {
                vi = *found;
              }
              else {
                vi = uint32_t(out_pos.size() / 3);
                dedup.add_new(key, vi);
                out_pos.push_back(p.x);
                out_pos.push_back(p.y);
                out_pos.push_back(p.z);
                mn[0] = std::min(mn[0], p.x);
                mn[1] = std::min(mn[1], p.y);
                mn[2] = std::min(mn[2], p.z);
                mx[0] = std::max(mx[0], p.x);
                mx[1] = std::max(mx[1], p.y);
                mx[2] = std::max(mx[2], p.z);
                if (use_nrms) {
                  out_nrm.push_back(n.x);
                  out_nrm.push_back(n.y);
                  out_nrm.push_back(n.z);
                }
                if (use_uv) {
                  out_uv.push_back(uv.x);
                  out_uv.push_back(uv.y);
                }
                if (use_color) {
                  out_col.push_back(rgba[0]);
                  out_col.push_back(rgba[1]);
                  out_col.push_back(rgba[2]);
                  out_col.push_back(rgba[3]);
                }
              }
              out_idx.push_back(vi);
            }
            return true;
          };

          if (single_mat) {
            for (int64_t ti = 0; ti < corner_tris.size(); ++ti) {
              if (!emit_tri(ti)) Py_RETURN_FALSE;
            }
          }
          else {
            for (int64_t ti : tri_buckets[mi]) {
              if (!emit_tri(ti)) Py_RETURN_FALSE;
            }
          }
        }

        const size_t nverts = out_pos.size() / 3;
        Json attrs_json = Json::object();

        const size_t pos_off = append_bin_aligned(bin, out_pos.data(), out_pos.size() * sizeof(float));
        const int pos_bv = int(buffer_views.size());
        buffer_views.push_back({{"buffer", 0},
                                {"byteOffset", pos_off},
                                {"byteLength", out_pos.size() * sizeof(float)},
                                {"target", 34962}});
        attrs_json["POSITION"] = int(accessors.size());
        accessors.push_back({
            {"bufferView", pos_bv},
            {"componentType", 5126},
            {"count", nverts},
            {"type", "VEC3"},
            {"min", {mn[0], mn[1], mn[2]}},
            {"max", {mx[0], mx[1], mx[2]}},
        });

        if (use_nrms) {
          const size_t nrm_off = append_bin_aligned(
              bin, out_nrm.data(), out_nrm.size() * sizeof(float));
          const int nrm_bv = int(buffer_views.size());
          buffer_views.push_back({{"buffer", 0},
                                  {"byteOffset", nrm_off},
                                  {"byteLength", out_nrm.size() * sizeof(float)},
                                  {"target", 34962}});
          attrs_json["NORMAL"] = int(accessors.size());
          accessors.push_back(
              {{"bufferView", nrm_bv}, {"componentType", 5126}, {"count", nverts}, {"type", "VEC3"}});
        }

        if (use_uv) {
          const size_t uv_off = append_bin_aligned(
              bin, out_uv.data(), out_uv.size() * sizeof(float));
          const int uv_bv = int(buffer_views.size());
          buffer_views.push_back({{"buffer", 0},
                                  {"byteOffset", uv_off},
                                  {"byteLength", out_uv.size() * sizeof(float)},
                                  {"target", 34962}});
          attrs_json["TEXCOORD_0"] = int(accessors.size());
          accessors.push_back(
              {{"bufferView", uv_bv}, {"componentType", 5126}, {"count", nverts}, {"type", "VEC2"}});
        }

        if (use_color) {
          const size_t col_off = append_bin_aligned(
              bin, out_col.data(), out_col.size() * sizeof(float));
          const int col_bv = int(buffer_views.size());
          buffer_views.push_back({{"buffer", 0},
                                  {"byteOffset", col_off},
                                  {"byteLength", out_col.size() * sizeof(float)},
                                  {"target", 34962}});
          attrs_json["COLOR_0"] = int(accessors.size());
          accessors.push_back(
              {{"bufferView", col_bv}, {"componentType", 5126}, {"count", nverts}, {"type", "VEC4"}});
        }

        int idx_acc = -1;
        if (nverts < 65535) {
          std::vector<uint16_t> idx16(out_idx.size());
          for (size_t k = 0; k < out_idx.size(); ++k) idx16[k] = uint16_t(out_idx[k]);
          const size_t idx_off = append_bin_aligned(
              bin, idx16.data(), idx16.size() * sizeof(uint16_t));
          const int idx_bv = int(buffer_views.size());
          buffer_views.push_back({{"buffer", 0},
                                  {"byteOffset", idx_off},
                                  {"byteLength", idx16.size() * sizeof(uint16_t)},
                                  {"target", 34963}});
          idx_acc = int(accessors.size());
          accessors.push_back({{"bufferView", idx_bv},
                               {"componentType", 5123},
                               {"count", idx16.size()},
                               {"type", "SCALAR"}});
        }
        else {
          const size_t idx_off = append_bin_aligned(
              bin, out_idx.data(), out_idx.size() * sizeof(uint32_t));
          const int idx_bv = int(buffer_views.size());
          buffer_views.push_back({{"buffer", 0},
                                  {"byteOffset", idx_off},
                                  {"byteLength", out_idx.size() * sizeof(uint32_t)},
                                  {"target", 34963}});
          idx_acc = int(accessors.size());
          accessors.push_back({{"bufferView", idx_bv},
                               {"componentType", 5125},
                               {"count", out_idx.size()},
                               {"type", "SCALAR"}});
        }

        Json prim = {{"attributes", std::move(attrs_json)}, {"indices", idx_acc}, {"mode", 4}};
        if (gltf_mat_idx >= 0) prim["material"] = gltf_mat_idx;
        prims_json.push_back(std::move(prim));
      }

      const int mesh_idx = int(meshes_json.size());
      meshes_json.push_back(
          {{"name", std::string(mesh->id.name + 2)}, {"primitives", std::move(prims_json)}});
      if (p1_enabled) {
        shared_mesh_map.emplace(std::move(mesh_key), mesh_idx);
      }

      Json node = {{"name", std::string(ob_orig->id.name + 2)}, {"mesh", mesh_idx}};
      const float4x4 world_m = ob->object_to_world();
      const float4x4 gltf_m = export_yup ? mat4_zup_to_yup(world_m) : world_m;
      if (!is_identity_mat4(gltf_m)) {
        Json mat_arr = Json::array();
        for (int c = 0; c < 4; ++c) {
          for (int r = 0; r < 4; ++r) {
            mat_arr.push_back(double(gltf_m[c][r]));
          }
        }
        node["matrix"] = std::move(mat_arr);
      }
      const int node_idx = int(nodes_json.size());
      nodes_json.push_back(std::move(node));
      scene_nodes.push_back(node_idx);
    }

    Json gltf = {
        {"asset", {{"version", "2.0"}, {"generator", "Angelo 4.0.0 Native Fast GLB Exporter"}}},
        {"scene", 0},
        {"scenes", Json::array({{{"name", "Scene"}, {"nodes", std::move(scene_nodes)}}})},
        {"nodes", std::move(nodes_json)},
        {"meshes", std::move(meshes_json)},
        {"accessors", std::move(accessors)},
        {"bufferViews", std::move(buffer_views)},
        {"buffers", Json::array({{{"byteLength", bin.size()}}})},
    };
    if (!materials_json.empty()) gltf["materials"] = std::move(materials_json);
    if (!tex_reg.textures.empty()) gltf["textures"] = std::move(tex_reg.textures);
    if (!tex_reg.images.empty()) gltf["images"] = std::move(tex_reg.images);
    if (!tex_reg.samplers.empty()) gltf["samplers"] = std::move(tex_reg.samplers);

    std::string json_str = gltf.dump(-1, ' ', false, Json::error_handler_t::replace);
    while ((json_str.size() & 3u) != 0) json_str.push_back(' ');
    while ((bin.size() & 3u) != 0) bin.push_back(0);

    const uint32_t json_len = uint32_t(json_str.size());
    const uint32_t bin_len = uint32_t(bin.size());
    const uint32_t total_len = 12u + 8u + json_len + 8u + bin_len;

    FILE *fp = BLI_fopen(filepath, "wb");
    if (fp == nullptr) {
      Py_RETURN_FALSE;
    }
    auto write_u32 = [&](uint32_t v) -> bool {
      uint8_t b[4] = {uint8_t(v & 0xFFu),
                      uint8_t((v >> 8) & 0xFFu),
                      uint8_t((v >> 16) & 0xFFu),
                      uint8_t((v >> 24) & 0xFFu)};
      return std::fwrite(b, 1, 4, fp) == 4;
    };
    bool ok = write_u32(0x46546C67u) && write_u32(2u) && write_u32(total_len) &&
              write_u32(json_len) && write_u32(0x4E4F534Au) &&
              (std::fwrite(json_str.data(), 1, json_len, fp) == json_len) &&
              write_u32(bin_len) && write_u32(0x004E4942u) &&
              (bin_len == 0 || std::fwrite(bin.data(), 1, bin_len, fp) == bin_len);
    if (std::fclose(fp) != 0) ok = false;
    if (!ok) {
      BLI_delete(filepath, false, false);
      Py_RETURN_FALSE;
    }
    Py_RETURN_TRUE;
  }
  catch (...) {
    Py_RETURN_FALSE;
  }
}

}  // namespace blender
