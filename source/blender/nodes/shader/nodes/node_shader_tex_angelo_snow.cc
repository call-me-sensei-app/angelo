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

namespace nodes::node_shader_tex_angelo_snow_cc {

NODE_STORAGE_FUNCS(NodeTexAngeloSnow)

static void sh_node_tex_angelo_snow_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Vector>("Vector"_ustr).default_input_type(NODE_DEFAULT_INPUT_POSITION_FIELD);
  b.add_input<decl::Vector>("Normal"_ustr).min(-1.0f).max(1.0f).hide_value();
  b.add_input<decl::Color>("Under Color"_ustr).default_value({0.22f, 0.19f, 0.16f, 1.0f});
  b.add_input<decl::Float>("Scale"_ustr).default_value(1.0f).min(0.001f).max(1000.0f);
  b.add_input<decl::Float>("Density"_ustr).default_value(180.0f).min(40.0f).max(917.0f);
  b.add_input<decl::Float>("Grain Size"_ustr).default_value(0.00025f).min(0.00002f).max(0.005f);
  b.add_input<decl::Float>("Broken"_ustr).default_value(0.0f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Groomed"_ustr).default_value(0.0f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Wind"_ustr).default_value(0.25f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Wind Angle"_ustr).default_value(0.0f).subtype(PROP_ANGLE);
  b.add_input<decl::Float>("Wetness"_ustr).default_value(0.0f).min(0.0f).max(1.0f).subtype(PROP_FACTOR);
  b.add_input<decl::Float>("Thickness"_ustr).default_value(0.35f).min(0.0f).max(5.0f);
  b.add_input<decl::Float>("Glint Scale"_ustr).default_value(1.0f).min(0.05f).max(20.0f);
  b.add_input<decl::Float>("Min Footprint"_ustr).default_value(0.00025f).min(0.00001f).max(0.1f);

  b.add_output<decl::Color>("Color"_ustr);
  b.add_output<decl::Vector>("Normal"_ustr);
  b.add_output<decl::Float>("Roughness"_ustr);
  b.add_output<decl::Float>("Height"_ustr);
  b.add_output<decl::Vector>("Subsurface Reach"_ustr);
  b.add_output<decl::Vector>("Glint Normal"_ustr);
  b.add_output<decl::Float>("Glint Mask"_ustr);
  b.add_output<decl::Color>("Glint Color"_ustr);
  b.add_output<decl::Float>("Glint Roughness"_ustr);
}

static void node_shader_buts_tex_angelo_snow(ui::Layout &layout, bContext * /*C*/, PointerRNA *ptr)
{
  layout.prop(ptr, "snow_preset", ui::ITEM_R_SPLIT_EMPTY_NAME, "", ICON_NONE);
}

static void node_shader_init_tex_angelo_snow(bNodeTree * /*ntree*/, bNode *node)
{
  NodeTexAngeloSnow *storage = MEM_new<NodeTexAngeloSnow>(__func__);
  BKE_texture_mapping_default(&storage->base.tex_mapping, TEXMAP_TYPE_POINT);
  BKE_texture_colormapping_default(&storage->base.color_mapping);
  storage->snow_preset = 0;
  node->storage = storage;
}

static int node_shader_gpu_tex_angelo_snow(GPUMaterial *mat,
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

  const float preset = float(node_storage(*node).snow_preset);
  return GPU_stack_link(mat,
                        node,
                        "node_tex_angelo_snow",
                        in,
                        out,
                        GPU_constant(&preset),
                        GPU_kernel_globals(),
                        GPU_shading_data());
}

}  // namespace nodes::node_shader_tex_angelo_snow_cc

void register_node_type_sh_tex_angelo_snow()
{
  namespace file_ns = nodes::node_shader_tex_angelo_snow_cc;

  static bke::bNodeType ntype;

  sh_node_type_base(&ntype, "ShaderNodeTexAngeloSnow"_ustr, SH_NODE_TEX_ANGELO_SNOW);
  ntype.ui_name = "Angelo Snow PBR";
  ntype.ui_description =
      "Infinite-resolution optical snow & glacial ice PBR shader with radiative subsurface reach, "
      "sastrugi/corduroy/lumps & rest-space multi-facet chromatic crystal glints";
  ntype.enum_name_legacy = "TEX_ANGELO_SNOW";
  ntype.nclass = NODE_CLASS_TEXTURE;
  ntype.declare = file_ns::sh_node_tex_angelo_snow_declare;
  ntype.draw_buttons = file_ns::node_shader_buts_tex_angelo_snow;
  ntype.initfunc = file_ns::node_shader_init_tex_angelo_snow;
  bke::node_type_storage(
      ntype, "NodeTexAngeloSnow", node_free_standard_storage, node_copy_standard_storage);
  ntype.gpu_fn = file_ns::node_shader_gpu_tex_angelo_snow;

  bke::node_register_type(ntype);
}

}  // namespace blender
