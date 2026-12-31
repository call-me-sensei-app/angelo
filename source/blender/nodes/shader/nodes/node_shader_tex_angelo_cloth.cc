/* SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: MPL-2.0 */

/** \file
 * \ingroup shdnodes
 */

#include "BKE_texture.h"

#include "node_shader_util.hh"
#include "node_util.hh"

#include "UI_interface_layout.hh"
#include "UI_resources.hh"

namespace blender {

namespace nodes::node_shader_tex_angelo_cloth_cc {

NODE_STORAGE_FUNCS(NodeTexAngeloCloth)

static void sh_node_tex_angelo_cloth_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Vector>("Vector"_ustr).default_input_type(NODE_DEFAULT_INPUT_POSITION_FIELD);
  b.add_input<decl::Vector>("Normal"_ustr).min(-1.0f).max(1.0f).hide_value();
  b.add_input<decl::Color>("Tint"_ustr).default_value({1.0f, 1.0f, 1.0f, 1.0f});
  b.add_input<decl::Float>("Tint Strength"_ustr).default_value(0.0f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Scale"_ustr).default_value(1.0f).min(0.001f).max(1000.0f);
  b.add_input<decl::Float>("Seed"_ustr).default_value(1.0f).min(0.0f).max(10000.0f);
  b.add_input<decl::Float>("Width"_ustr).default_value(0.65f).min(0.05f).max(10.0f);
  b.add_input<decl::Float>("Wear"_ustr).default_value(0.0f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Rip"_ustr).default_value(0.0f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Min Footprint"_ustr).default_value(0.00005f).min(0.00001f).max(0.1f);

  b.add_output<decl::Color>("Color"_ustr);
  b.add_output<decl::Vector>("Normal"_ustr);
  b.add_output<decl::Float>("Roughness"_ustr);
  b.add_output<decl::Float>("Height"_ustr);
  b.add_output<decl::Float>("Metallic"_ustr);
  b.add_output<decl::Float>("Alpha"_ustr);
  b.add_output<decl::Vector>("Tangent"_ustr);
}

static void node_shader_buts_tex_angelo_cloth(ui::Layout &layout, bContext * /*C*/, PointerRNA *ptr)
{
  layout.prop(ptr, "cloth_family", ui::ITEM_R_SPLIT_EMPTY_NAME, "", ICON_NONE);
  layout.prop(ptr, "cloth_preset", ui::ITEM_R_SPLIT_EMPTY_NAME, "", ICON_NONE);
}

static void node_shader_init_tex_angelo_cloth(bNodeTree * /*ntree*/, bNode *node)
{
  NodeTexAngeloCloth *storage = MEM_new<NodeTexAngeloCloth>(__func__);
  BKE_texture_mapping_default(&storage->base.tex_mapping, TEXMAP_TYPE_POINT);
  BKE_texture_colormapping_default(&storage->base.color_mapping);
  storage->cloth_family = 0;
  storage->cloth_preset = 3; /* Linen default */
  node->storage = storage;
}

static int node_shader_gpu_tex_angelo_cloth(GPUMaterial *mat,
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

  const NodeTexAngeloCloth &storage = node_storage(*node);
  const int fam_i = (storage.cloth_family >= 0 && storage.cloth_family <= 2) ? storage.cloth_family : 0;
  const int max_pre = (fam_i == 1) ? 4 : ((fam_i == 2) ? 3 : 27);
  const int pre_i = (storage.cloth_preset < 0) ? 0 : ((storage.cloth_preset > max_pre) ? max_pre : storage.cloth_preset);
  const float fam = float(fam_i);
  const float pre = float(pre_i);
  return GPU_stack_link(mat,
                        node,
                        "node_tex_angelo_cloth",
                        in,
                        out,
                        GPU_constant(&fam),
                        GPU_constant(&pre),
                        GPU_kernel_globals(),
                        GPU_shading_data());
}

}  // namespace nodes::node_shader_tex_angelo_cloth_cc

void register_node_type_sh_tex_angelo_cloth()
{
  namespace file_ns = nodes::node_shader_tex_angelo_cloth_cc;

  static bke::bNodeType ntype;

  sh_node_type_base(&ntype, "ShaderNodeTexAngeloCloth"_ustr, SH_NODE_TEX_ANGELO_CLOTH);
  ntype.ui_name = "Angelo Cloth PBR";
  ntype.ui_description =
      "Infinite-resolution procedural fabric, knitwear, velvet/plush pile & leather/vinyl hide "
      "PBR material (28 cloths/knits, 5 piles, 4 hides)";
  ntype.enum_name_legacy = "TEX_ANGELO_CLOTH";
  ntype.nclass = NODE_CLASS_TEXTURE;
  ntype.declare = file_ns::sh_node_tex_angelo_cloth_declare;
  ntype.draw_buttons = file_ns::node_shader_buts_tex_angelo_cloth;
  ntype.initfunc = file_ns::node_shader_init_tex_angelo_cloth;
  bke::node_type_storage(
      ntype, "NodeTexAngeloCloth", node_free_standard_storage, node_copy_standard_storage);
  ntype.gpu_fn = file_ns::node_shader_gpu_tex_angelo_cloth;

  bke::node_register_type(ntype);
}

}  // namespace blender
