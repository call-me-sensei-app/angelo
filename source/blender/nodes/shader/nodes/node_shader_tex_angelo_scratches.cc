/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup shdnodes
 */

#include "BKE_texture.h"

#include "node_shader_util.hh"
#include "node_util.hh"

#include "UI_interface_layout.hh"
#include "UI_resources.hh"

namespace blender {

namespace nodes::node_shader_tex_angelo_scratches_cc {

NODE_STORAGE_FUNCS(NodeTexAngeloScratches)

static void sh_node_tex_angelo_scratches_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Vector>("Vector"_ustr).default_input_type(NODE_DEFAULT_INPUT_POSITION_FIELD);
  b.add_input<decl::Vector>("Normal"_ustr).min(-1.0f).max(1.0f).hide_value();
  b.add_input<decl::Vector>("Reference Tangent"_ustr).min(-1.0f).max(1.0f).hide_value();
  b.add_input<decl::Float>("Scale"_ustr).default_value(1.0f).min(0.001f).max(1000.0f);
  b.add_input<decl::Float>("Density"_ustr).default_value(0.55f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Width"_ustr).default_value(0.00045f).min(0.00001f).max(0.05f);
  b.add_input<decl::Float>("Length"_ustr).default_value(0.045f).min(0.0005f).max(2.0f);
  b.add_input<decl::Float>("Direction"_ustr).default_value(0.0f).min(-6.2832f).max(6.2832f).subtype(PROP_ANGLE);
  b.add_input<decl::Float>("Spread"_ustr).default_value(0.35f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Curvature"_ustr).default_value(0.25f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Roughness"_ustr).default_value(0.22f).min(0.01f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Anisotropy"_ustr).default_value(0.88f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Relief"_ustr).default_value(0.15f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Seed"_ustr).default_value(1.0f).min(0.0f).max(10000.0f);
  b.add_input<decl::Float>("Min Footprint"_ustr).default_value(0.00005f).min(0.00001f).max(0.1f);

  b.add_output<decl::Float>("Mask"_ustr);
  b.add_output<decl::Float>("Anisotropic"_ustr);
  b.add_output<decl::Vector>("Tangent"_ustr);
  b.add_output<decl::Float>("Anisotropic Rotation"_ustr);
  b.add_output<decl::Float>("Roughness"_ustr);
  b.add_output<decl::Float>("Depth Order"_ustr);
  b.add_output<decl::Vector>("Normal"_ustr);
  b.add_output<decl::Vector>("Scratch Direction"_ustr);
}

static void node_shader_buts_tex_angelo_scratches(ui::Layout &layout,
                                                  bContext * /*C*/,
                                                  PointerRNA *ptr)
{
  layout.prop(ptr, "pattern", ui::ITEM_R_SPLIT_EMPTY_NAME, "", ICON_NONE);
}

static void node_shader_init_tex_angelo_scratches(bNodeTree * /*ntree*/, bNode *node)
{
  NodeTexAngeloScratches *storage = MEM_new<NodeTexAngeloScratches>(__func__);
  BKE_texture_mapping_default(&storage->base.tex_mapping, TEXMAP_TYPE_POINT);
  BKE_texture_colormapping_default(&storage->base.color_mapping);
  storage->pattern = 0; /* FINE_WIPE default */
  node->storage = storage;
}

static int node_shader_gpu_tex_angelo_scratches(GPUMaterial *mat,
                                                bNode *node,
                                                bNodeExecData * /*execdata*/,
                                                GPUNodeStack *in,
                                                GPUNodeStack *out)
{
  if (!in[0].link) {
    GPU_link(mat, "world_position_get", GPU_shading_data(), &in[0].link);
  }
  if (!in[1].link) {
    GPU_link(mat, "world_normals_get", GPU_shading_data(), &in[1].link);
  }
  node_shader_gpu_tex_mapping(mat, node, in, out);

  const NodeTexAngeloScratches &storage = node_storage(*node);
  const int pat_i = (storage.pattern >= 0 && storage.pattern <= 4) ? storage.pattern : 0;
  const float pat = float(pat_i);
  return GPU_stack_link(mat,
                        node,
                        "node_tex_angelo_scratches",
                        in,
                        out,
                        GPU_constant(&pat),
                        GPU_kernel_globals(),
                        GPU_shading_data());
}

}  // namespace nodes::node_shader_tex_angelo_scratches_cc

void register_node_type_sh_tex_angelo_scratches()
{
  namespace file_ns = nodes::node_shader_tex_angelo_scratches_cc;

  static bke::bNodeType ntype;

  sh_node_type_base(&ntype, "ShaderNodeTexAngeloScratches"_ustr, SH_NODE_TEX_ANGELO_SCRATCHES);
  ntype.ui_name = "Angelo Scratches";
  ntype.ui_description =
      "Infinite-resolution procedural anisotropic micro-scratches with correlated crossings, "
      "pixel-footprint anti-aliasing, and canonical highlight-spread tangent (N x S)";
  ntype.enum_name_legacy = "TEX_ANGELO_SCRATCHES";
  ntype.nclass = NODE_CLASS_TEXTURE;
  ntype.declare = file_ns::sh_node_tex_angelo_scratches_declare;
  ntype.draw_buttons = file_ns::node_shader_buts_tex_angelo_scratches;
  ntype.initfunc = file_ns::node_shader_init_tex_angelo_scratches;
  bke::node_type_storage(
      ntype, "NodeTexAngeloScratches", node_free_standard_storage, node_copy_standard_storage);
  ntype.gpu_fn = file_ns::node_shader_gpu_tex_angelo_scratches;

  bke::node_register_type(ntype);
}

}  // namespace blender
