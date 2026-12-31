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

namespace nodes::node_shader_tex_angelo_earth_cc {

NODE_STORAGE_FUNCS(NodeTexAngeloEarth)

static void sh_node_tex_angelo_earth_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Vector>("Vector"_ustr).default_input_type(NODE_DEFAULT_INPUT_POSITION_FIELD);
  b.add_input<decl::Vector>("Normal"_ustr).min(-1.0f).max(1.0f).hide_value();
  b.add_input<decl::Float>("Scale"_ustr).default_value(1.0f).min(0.001f).max(1000.0f);
  b.add_input<decl::Float>("Depth"_ustr).default_value(0.0f).min(0.0f).max(5.0f);
  b.add_input<decl::Float>("Loose"_ustr).default_value(0.0f).min(0.0f).max(10.0f);
  b.add_input<decl::Float>("Saturation"_ustr).default_value(0.15f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Water Film"_ustr).default_value(0.0f).min(0.0f).max(0.2f);
  b.add_input<decl::Float>("Wear"_ustr).default_value(0.0f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Cover"_ustr).default_value(0.25f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Min Footprint"_ustr).default_value(0.00025f).min(0.00001f).max(0.1f);

  b.add_output<decl::Color>("Color"_ustr);
  b.add_output<decl::Vector>("Normal"_ustr);
  b.add_output<decl::Float>("Roughness"_ustr);
  b.add_output<decl::Float>("Height"_ustr);
}

static void node_shader_buts_tex_angelo_earth(ui::Layout &layout, bContext * /*C*/, PointerRNA *ptr)
{
  layout.prop(ptr, "earth_type", ui::ITEM_R_SPLIT_EMPTY_NAME, "", ICON_NONE);
}

static void node_shader_init_tex_angelo_earth(bNodeTree * /*ntree*/, bNode *node)
{
  NodeTexAngeloEarth *storage = MEM_new<NodeTexAngeloEarth>(__func__);
  BKE_texture_mapping_default(&storage->base.tex_mapping, TEXMAP_TYPE_POINT);
  BKE_texture_colormapping_default(&storage->base.color_mapping);
  storage->earth_type = 0;
  node->storage = storage;
}

static int node_shader_gpu_tex_angelo_earth(GPUMaterial *mat,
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

  const float earth_type = float(node_storage(*node).earth_type);
  return GPU_stack_link(mat,
                        node,
                        "node_tex_angelo_earth",
                        in,
                        out,
                        GPU_constant(&earth_type),
                        GPU_kernel_globals(),
                        GPU_shading_data());
}

}  // namespace nodes::node_shader_tex_angelo_earth_cc

void register_node_type_sh_tex_angelo_earth()
{
  namespace file_ns = nodes::node_shader_tex_angelo_earth_cc;

  static bke::bNodeType ntype;

  sh_node_type_base(&ntype, "ShaderNodeTexAngeloEarth"_ustr, SH_NODE_TEX_ANGELO_EARTH);
  ntype.ui_name = "Angelo Earth PBR";
  ntype.ui_description =
      "Infinite-resolution 3D procedural soil & earth PBR material (Forest, Loam, Garden, Clay, "
      "Sandy, Chalk with pebbles, mud cracks, roots, moss & water film)";
  ntype.enum_name_legacy = "TEX_ANGELO_EARTH";
  ntype.nclass = NODE_CLASS_TEXTURE;
  ntype.declare = file_ns::sh_node_tex_angelo_earth_declare;
  ntype.draw_buttons = file_ns::node_shader_buts_tex_angelo_earth;
  ntype.initfunc = file_ns::node_shader_init_tex_angelo_earth;
  bke::node_type_storage(
      ntype, "NodeTexAngeloEarth", node_free_standard_storage, node_copy_standard_storage);
  ntype.gpu_fn = file_ns::node_shader_gpu_tex_angelo_earth;

  bke::node_register_type(ntype);
}

}  // namespace blender
