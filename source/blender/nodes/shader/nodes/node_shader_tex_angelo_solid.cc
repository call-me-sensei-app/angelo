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

namespace nodes::node_shader_tex_angelo_solid_cc {

NODE_STORAGE_FUNCS(NodeTexAngeloSolid)

static void sh_node_tex_angelo_solid_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Vector>("Vector"_ustr).default_input_type(NODE_DEFAULT_INPUT_POSITION_FIELD);
  b.add_input<decl::Vector>("Normal"_ustr).min(-1.0f).max(1.0f).hide_value();
  b.add_input<decl::Color>("Tint"_ustr).default_value({0.62f, 0.34f, 0.24f, 1.0f});
  b.add_input<decl::Vector>("Half Size"_ustr).default_value({0.25f, 0.25f, 0.05f});
  b.add_input<decl::Float>("Scale"_ustr).default_value(1.0f).min(0.001f).max(1000.0f);
  b.add_input<decl::Float>("Seed"_ustr).default_value(1.0f).min(0.0f).max(10000.0f);
  b.add_input<decl::Float>("Burn"_ustr).default_value(0.0f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Wet"_ustr).default_value(0.0f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Wear"_ustr).default_value(0.0f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Min Footprint"_ustr).default_value(0.00012f).min(0.00001f).max(0.1f);

  b.add_output<decl::Color>("Color"_ustr);
  b.add_output<decl::Vector>("Normal"_ustr);
  b.add_output<decl::Float>("Roughness"_ustr);
  b.add_output<decl::Float>("Height"_ustr);
  b.add_output<decl::Float>("Metallic"_ustr);
}

static void node_shader_buts_tex_angelo_solid(ui::Layout &layout, bContext * /*C*/, PointerRNA *ptr)
{
  layout.prop(ptr, "matter", ui::ITEM_R_SPLIT_EMPTY_NAME, "", ICON_NONE);
  layout.prop(ptr, "face_mode", ui::ITEM_R_SPLIT_EMPTY_NAME, "", ICON_NONE);
}

static void node_shader_init_tex_angelo_solid(bNodeTree * /*ntree*/, bNode *node)
{
  NodeTexAngeloSolid *storage = MEM_new<NodeTexAngeloSolid>(__func__);
  BKE_texture_mapping_default(&storage->base.tex_mapping, TEXMAP_TYPE_POINT);
  BKE_texture_colormapping_default(&storage->base.color_mapping);
  storage->matter = 0;
  storage->face_mode = 0;
  node->storage = storage;
}

static int node_shader_gpu_tex_angelo_solid(GPUMaterial *mat,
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

  const NodeTexAngeloSolid &storage = node_storage(*node);
  const float matter = float(storage.matter);
  const float face_mode = float(storage.face_mode);
  return GPU_stack_link(mat,
                        node,
                        "node_tex_angelo_solid",
                        in,
                        out,
                        GPU_constant(&matter),
                        GPU_constant(&face_mode),
                        GPU_kernel_globals(),
                        GPU_shading_data());
}

}  // namespace nodes::node_shader_tex_angelo_solid_cc

void register_node_type_sh_tex_angelo_solid()
{
  namespace file_ns = nodes::node_shader_tex_angelo_solid_cc;

  static bke::bNodeType ntype;

  sh_node_type_base(&ntype, "ShaderNodeTexAngeloSolid"_ustr, SH_NODE_TEX_ANGELO_SOLID);
  ntype.ui_name = "Angelo Solid PBR";
  ntype.ui_description =
      "Infinite-resolution 3D procedural solid PBR material (27 woods, masonry, stone, metals & "
      "fittings with Finished/Sawn/Broken faces and live burn/wet/wear)";
  ntype.enum_name_legacy = "TEX_ANGELO_SOLID";
  ntype.nclass = NODE_CLASS_TEXTURE;
  ntype.declare = file_ns::sh_node_tex_angelo_solid_declare;
  ntype.draw_buttons = file_ns::node_shader_buts_tex_angelo_solid;
  ntype.initfunc = file_ns::node_shader_init_tex_angelo_solid;
  bke::node_type_storage(
      ntype, "NodeTexAngeloSolid", node_free_standard_storage, node_copy_standard_storage);
  ntype.gpu_fn = file_ns::node_shader_gpu_tex_angelo_solid;

  bke::node_register_type(ntype);
}

}  // namespace blender
