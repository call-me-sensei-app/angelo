/* SPDX-FileCopyrightText: 2005 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup gpu
 *
 * Convert material node-trees to GLSL.
 */

#include "MEM_guardedalloc.h"

#include "DNA_material_types.h"

#include "BLI_span.hh"
#include "BLI_string.hh"
#include "BLI_utildefines.hh"
#include "BLI_vector.hh"

#include "BKE_cryptomatte.hh"

#include "IMB_colormanagement.hh"

#include "GPU_capabilities.hh"
#include "GPU_shader.hh"
#include "GPU_uniform_buffer.hh"
#include "GPU_vertex_format.hh"

#include "gpu_codegen.hh"
#include "gpu_material_library.hh"
#include "gpu_shader_dependency_private.hh"

#include <cstdarg>
#include <cstring>

namespace blender {

using namespace blender::gpu::shader;

/* -------------------------------------------------------------------- */
/** \name Type > string conversion
 * \{ */

static std::ostream &operator<<(std::ostream &stream, const GPUInput *input)
{
  switch (input->source) {
    case GPU_SOURCE_FUNCTION_CALL:
    case GPU_SOURCE_OUTPUT:
      return stream << (input->is_zone_io ? "zone" : "tmp") << input->id;
    case GPU_SOURCE_CONSTANT:
      return stream << (input->is_zone_io ? "zone" : "cons") << input->id;
    case GPU_SOURCE_UNIFORM:
      return stream << "node_tree.u" << input->id << (input->is_duplicate ? "b" : "");
    case GPU_SOURCE_ATTR:
      return stream << "var_attrs.v" << input->attr->id;
    case GPU_SOURCE_UNIFORM_ATTR:
      return stream << "UNI_ATTR(unf_attrs[resource_id].attr" << input->uniform_attr->id << ")";
    case GPU_SOURCE_LAYER_ATTR:
      return stream << "attr_load_layer(kg, " << input->layer_attr->hash_code << ")";
    case GPU_SOURCE_STRUCT:
      return stream << (input->is_zone_io ? "zone" : "strct") << input->id;
    case GPU_SOURCE_SHADING_DATA:
      return stream << "sd";
    case GPU_SOURCE_KERNEL_GLOBALS:
      return stream << "kg";
    case GPU_SOURCE_TEX:
      return stream << input->texture->sampler_name;
    case GPU_SOURCE_TEX_TILED_MAPPING:
      return stream << input->texture->tiled_mapping_name;
    default:
      BLI_assert(0);
      return stream;
  }
}

static std::ostream &operator<<(std::ostream &stream, const GPUOutput *output)
{
  return stream << (output->is_zone_io ? "zone" : "tmp") << output->id;
}

/* Print data constructor (i.e: vec2(1.0f, 1.0f)). */
static std::ostream &operator<<(std::ostream &stream, const Span<float> &span)
{
  stream << gpu_float_type_from_element_count(span.size()) << "(";
  /* Use uint representation to allow exact same bit pattern even if NaN. This is
   * because we can pass UINTs as floats for constants. */
  const Span<uint32_t> uint_span = span.cast<uint32_t>();
  for (const uint32_t &element : uint_span) {
    char formatted_float[32];
    SNPRINTF(formatted_float, "uintBitsToFloat(%uu)", element);
    stream << formatted_float;
    if (&element != &uint_span.last()) {
      stream << ", ";
    }
  }
  stream << ")";
  return stream;
}

/* Print data constructor (i.e: int2(1, 1)). */
static std::ostream &operator<<(std::ostream &stream, const Span<int> &span)
{
  stream << gpu_int_type_from_element_count(span.size()) << "(";
  for (const int &element : span) {
    stream << element;
    if (&element != &span.last()) {
      stream << ", ";
    }
  }
  stream << ")";
  return stream;
}

/* Trick type to change overload and keep a somewhat nice syntax. */
struct GPUConstant : public GPUInput {};

static std::ostream &operator<<(std::ostream &stream, const GPUConstant *input)
{
  switch (input->type) {
    case GPU_FLOAT:
    case GPU_VEC2:
    case GPU_VEC3:
    case GPU_VEC4:
    case GPU_MAT3:
    case GPU_MAT4:
      return stream << gpu_constant_to_float_span(input->constant_data, input->type);
    case GPU_INT:
    case GPU_INT2:
    case GPU_INT3:
    case GPU_INT4:
      return stream << gpu_constant_to_int_span(input->constant_data, input->type);
    case GPU_BOOL:
      return stream << "bool(" << (gpu_constant_to_bool(input->constant_data) ? "true" : "false")
                    << ")";
    default:
      break;
  }

  BLI_assert_unreachable();
  return stream;
}

namespace gpu::shader {
/* Needed to use the << operators from nested namespaces. :(
 * https://stackoverflow.com/questions/5195512/namespaces-and-operator-resolution */
using blender::operator<<;
}  // namespace gpu::shader

/** \} */

/* -------------------------------------------------------------------- */
/** \name GLSL code generation
 * \{ */

const char *GPUCodegenCreateInfo::NameBuffer::append_sampler_name(const char name[32])
{
  auto index = sampler_names.size();
  sampler_names.append(std::make_unique<NameEntry>());
  char *name_buffer = sampler_names[index]->data();
  memcpy(name_buffer, name, 32);
  return name_buffer;
}

GPUCodegen::GPUCodegen(GPUMaterial *mat_, GPUNodeGraph *graph_, const char *debug_name)
    : mat(*mat_), graph(*graph_)
{
  BLI_hash_mm2a_init(&hm2a_, GPU_material_uuid_get(&mat));
  BLI_hash_mm2a_add_int(&hm2a_, GPU_material_flag(&mat));
  create_info = MEM_new<GPUCodegenCreateInfo>(__func__, debug_name);
  output.create_info = reinterpret_cast<GPUShaderCreateInfo *>(
      static_cast<ShaderCreateInfo *>(create_info));
}

GPUCodegen::~GPUCodegen()
{
  MEM_SAFE_DELETE(cryptomatte_input_);
  MEM_SAFE_DELETE(thickness_input_);
  MEM_delete(create_info);
  ubo_inputs_.free_no_destruct();
};

bool GPUCodegen::should_optimize_heuristic() const
{
  /* If each of the maximal attributes are exceeded, we can optimize, but we should also ensure
   * the baseline is met. */
  bool do_optimize = (nodes_total_ >= 60 || textures_total_ >= 4 || uniforms_total_ >= 64) &&
                     (textures_total_ >= 1 && uniforms_total_ >= 8 && nodes_total_ >= 4);
  return do_optimize;
}

void GPUCodegen::generate_attribs()
{
  if (graph.attributes.is_empty()) {
    output.attr_load.clear();
    return;
  }

  GPUCodegenCreateInfo &info = *create_info;

  info.interface_generated = MEM_new<StageInterfaceInfo>(__func__, "codegen_iface", "var_attrs");
  StageInterfaceInfo &iface = *info.interface_generated;
  info.vertex_out(iface);

  /* Input declaration, loading / assignment to interface and geometry shader passthrough. */
  std::stringstream load_ss;

  /* Index of the attribute as ordered in graph.attributes. */
  int attr_n = 0;
  int slot = 15;
  for (GPUMaterialAttribute &attr : graph.attributes) {
    if (slot == -1) {
      BLI_assert_msg(0, "Too many attributes");
      break;
    }
    STRNCPY(info.name_buffer.attr_names[slot], attr.input_name);
    SNPRINTF(info.name_buffer.var_names[slot], "v%d", attr.id);

    StringRefNull attr_name = info.name_buffer.attr_names[slot];
    StringRefNull var_name = info.name_buffer.var_names[slot];

    GPUType input_type, iface_type;

    load_ss << "var_attrs." << var_name;
    if (attr.is_hair_length || attr.is_hair_intercept) {
      iface_type = input_type = GPU_FLOAT;
      load_ss << " = attr_load_" << input_type << "(domain, " << attr_name << ", " << attr_n
              << ");\n";
    }
    else {
      switch (attr.type) {
        case CD_ORCO:
          /* Need vec4 to detect usage of default attribute. */
          input_type = GPU_VEC4;
          iface_type = GPU_VEC3;
          load_ss << " = attr_load_orco(domain, " << attr_name << ", " << attr_n << ");\n";
          break;
        case CD_TANGENT:
          iface_type = input_type = GPU_VEC4;
          load_ss << " = attr_load_tangent(domain, " << attr_name << ", " << attr_n << ");\n";
          break;
        default:
          iface_type = input_type = GPU_VEC4;
          load_ss << " = attr_load_" << input_type << "(domain, " << attr_name << ", " << attr_n
                  << ");\n";
          break;
      }
    }
    attr_n++;

    info.vertex_in(slot--, to_type(input_type), attr_name);
    iface.smooth(to_type(iface_type), var_name);
  }

  output.attr_load = load_ss.str();
}

void GPUCodegen::generate_resources()
{
  GPUCodegenCreateInfo &info = *create_info;

  std::stringstream ss;
  /* Improve error logging. */
  ss << "#line 1 \"" __FILE__ "\"\n";
  ss << "#line " STRINGIFY(__LINE__) "\n";

  /* Textures. */
  int slot = 0;
  for (GPUMaterialTexture &tex : graph.textures) {
    if (tex.colorband) {
      const char *name = info.name_buffer.append_sampler_name(tex.sampler_name);
      info.sampler(slot++, ImageType::Float1DArray, name, Frequency::BATCH);
    }
    else if (tex.sky) {
      const char *name = info.name_buffer.append_sampler_name(tex.sampler_name);
      info.sampler(0, ImageType::Float2DArray, name, Frequency::BATCH);
    }
    else if (tex.tiled_mapping_name[0] != '\0') {
      const char *name = info.name_buffer.append_sampler_name(tex.sampler_name);
      info.sampler(slot++, ImageType::Float2DArray, name, Frequency::BATCH);

      const char *name_mapping = info.name_buffer.append_sampler_name(tex.tiled_mapping_name);
      info.sampler(slot++, ImageType::Float1DArray, name_mapping, Frequency::BATCH);
    }
    else {
      const char *name = info.name_buffer.append_sampler_name(tex.sampler_name);
      info.sampler(slot++, ImageType::Float2D, name, Frequency::BATCH);
    }
  }

  /* Increment heuristic. */
  textures_total_ = slot;

  if (!ubo_inputs_.is_empty()) {
    const char *linted_struct_suffix = "_host_shared_";
    /* NOTE: generate_uniform_buffer() should have sorted the inputs before this. */
    ss << "struct NodeTree {\n";
    for (LinkData &link : ubo_inputs_) {
      GPUInput *input = static_cast<GPUInput *>(link.data);
      if (input->source == GPU_SOURCE_THICKNESS_MODE) {
        ss << "bool32_t thickness_mode;\n";
      }
      else if (input->source == GPU_SOURCE_CRYPTOMATTE) {
        ss << input->type << " crypto_hash;\n";
      }
      else {
        /* MSL does not pad bool to 4 bytes; use bool32_t so UBO layout matches correctly. */
        if (input->type == GPU_BOOL) {
          ss << "bool32_t";
        }
        else {
          ss << input->type;
        }
        ss << " u" << input->id << (input->is_duplicate ? "b" : "") << ";\n";
      }
    }
    ss << "};\n";
    ss << "#define NodeTree" << linted_struct_suffix << " NodeTree\n";
    ss << "#define NodeTree" << linted_struct_suffix << "uniform_ NodeTree\n";
    ss << "\n";

    info.uniform_buf(GPU_NODE_TREE_UBO_SLOT, "NodeTree", GPU_UBO_BLOCK_NAME, Frequency::BATCH);
  }

  if (!graph.uniform_attrs.list.is_empty()) {
    ss << "struct UniformAttrs {\n";
    for (GPUUniformAttr &attr : graph.uniform_attrs.list) {
      ss << "vec4 attr" << attr.id << ";\n";
    }
    ss << "};\n\n";

    /* TODO(fclem): Use the macro for length. Currently not working for EEVEE. */
    /* DRW_RESOURCE_CHUNK_LEN = 512 */
    info.uniform_buf(2, "UniformAttrs", GPU_ATTRIBUTE_UBO_BLOCK_NAME "[512]", Frequency::BATCH);
  }

  info.typedef_source_generated = ss.str();
}

void GPUCodegen::node_serialize(Set<StringRefNull> &used_libraries,
                                std::stringstream &eval_ss,
                                const GPUNode *node,
                                const Set<const GPUOutput *> *live_outputs,
                                bool use_fused_df)
{
  gpu_material_library_use_function(used_libraries, node->name);

  auto source_reference = [&](GPUInput *input) {
    BLI_assert(ELEM(input->source, GPU_SOURCE_OUTPUT, GPU_SOURCE_ATTR));
    /* These inputs can have non matching types. Do conversion. */
    GPUType to = input->type;
    GPUType from = (input->source == GPU_SOURCE_ATTR) ? input->attr->gputype :
                                                        input->link->output->type;
    if (from != to) {
      /* Use defines declared inside codegen_lib (e.g. vec4_from_float). */
      eval_ss << to << "_from_" << from << "(";
    }

    if (input->source == GPU_SOURCE_ATTR) {
      eval_ss << input;
    }
    else {
      eval_ss << input->link->output;
    }

    if (from != to) {
      /* Special case that needs luminance coefficients as argument. */
      if (from == GPU_VEC4 && ELEM(to, GPU_FLOAT, GPU_INT, GPU_BOOL)) {
        float coefficients[3];
        IMB_colormanagement_get_luminance_coefficients(coefficients);
        eval_ss << ", " << Span<float>(coefficients, 3);
      }
      eval_ss << ")";
    }
  };

  /* Declare constants. */
  for (GPUInput &input : node->inputs) {
    auto type = [&]() {
      /* Don't declare zone io variables twice. */
      std::stringstream ss;
      if (!input.is_duplicate) {
        ss << input.type;
      }
      return ss.str();
    };
    switch (input.source) {
      case GPU_SOURCE_FUNCTION_CALL:
        if (use_fused_df && fused_df_input_map_.contains(&input)) {
          static constexpr char comp_chars[4] = {'x', 'y', 'z', 'w'};
          const FusedDFSlot slot = fused_df_input_map_.lookup(&input);
          if (slot.component < 0) {
            eval_ss << type() << " " << &input << " = float2(df_grp" << slot.group_id << "_x, "
                    << "df_grp" << slot.group_id << "_y);\n";
          }
          else {
            const char c = comp_chars[slot.component];
            eval_ss << type() << " " << &input << " = float2(df_grp" << slot.group_id << "_x." << c
                    << ", df_grp" << slot.group_id << "_y." << c << ");\n";
          }
        }
        else {
          eval_ss << type() << " " << &input << "; " << input.function_call.call << &input
                  << ");\n";
        }
        break;
      case GPU_SOURCE_SHADING_DATA:
      case GPU_SOURCE_KERNEL_GLOBALS:
        /* Defined as inputs to the node-tree eval function. */
        break;
      case GPU_SOURCE_STRUCT:
        eval_ss << input.type << " " << &input << " = CLOSURE_DEFAULT;\n";
        break;
      case GPU_SOURCE_CONSTANT:
        if (!input.is_duplicate) {
          eval_ss << type() << " " << &input << " = " << static_cast<GPUConstant *>(&input)
                  << ";\n";
        }
        break;
      case GPU_SOURCE_OUTPUT:
      case GPU_SOURCE_ATTR:
        if (input.is_zone_io) {
          eval_ss << type() << " " << &input << " = ";
          source_reference(&input);
          eval_ss << ";\n";
        }
        break;
      default:
        if (input.is_zone_io && (!input.is_duplicate || !input.link)) {
          eval_ss << type() << " zone" << input.id << " = " << &input << ";\n";
        }
        break;
    }
  }
  /* Declare temporary variables for node output storage. */
  for (GPUOutput &output : node->outputs) {
    if (output.is_zone_io) {
      break;
    }
    switch (output.type) {
      case GPU_SHADING_DATA:
      case GPU_KERNEL_GLOBALS:
        /* Defined as inputs to the node-tree eval function. */
        break;
      default:
        eval_ss << output.type << " " << &output << ";\n";
        break;
    }
  }

  /* When a `node_noise_tex_*` node's Color output (output 1) is dead in the serialized subgraph
   * (e.g. inside a bump height derivative function that only reads Fac), pass `0.0f` for
   * `compute_color` (the last input argument) so the GPU skips evaluating 2 unused fractal noise
   * channels. */
  const GPUInput *dead_noise_color_flag_input = nullptr;
  if (live_outputs != nullptr && STRPREFIX(node->name, "node_noise_tex_")) {
    const GPUOutput *color_output = node->outputs.last();
    const GPUInput *last_input = node->inputs.last();
    if (color_output != nullptr && color_output != node->outputs.first() &&
        color_output->type == GPU_VEC4 && !live_outputs->contains(color_output) &&
        last_input != nullptr && last_input->type == GPU_FLOAT && !last_input->is_zone_io)
    {
      dead_noise_color_flag_input = last_input;
    }
  }

  /* Function call. */
  eval_ss << node->name << "(";
  /* Input arguments. */
  for (GPUInput &input : node->inputs) {
    if (input.is_zone_io) {
      break;
    }
    if (&input == dead_noise_color_flag_input) {
      eval_ss << "0.0f";
    }
    else {
      switch (input.source) {
        case GPU_SOURCE_OUTPUT:
        case GPU_SOURCE_ATTR: {
          source_reference(&input);
          break;
        }
        default:
          eval_ss << &input;
          break;
      }
    }
    GPUOutput *output = node->outputs.first();
    if ((input.next && !input.next->is_zone_io) || (output && !output->is_zone_io)) {
      eval_ss << ", ";
    }
  }
  /* Output arguments. */
  for (GPUOutput &output : node->outputs) {
    if (output.is_zone_io) {
      break;
    }
    switch (output.type) {
      case GPU_KERNEL_GLOBALS:
        eval_ss << "kg";
        break;
      case GPU_SHADING_DATA:
        eval_ss << "sd";
        break;
      default:
        eval_ss << &output;
        break;
    }
    if (output.next && !output.next->is_zone_io) {
      eval_ss << ", ";
    }
  }
  eval_ss << ");\n\n";

  /* Increment heuristic. */
  nodes_total_++;
}

static Vector<StringRefNull> set_to_vector_stable(Set<StringRefNull> &set)
{
  Vector<StringRefNull> source_files;
  for (const StringRefNull &str : set) {
    source_files.append(str);
  }
  /* Sort dependencies to avoid random order causing shader caching to fail (see #108289). */
  std::ranges::sort(source_files);
  return source_files;
}

Set<const GPUOutput *> GPUCodegen::collect_live_outputs(
    GPUNodeTag tree_tag, Span<GPUNodeLink *> extra_outlinks) const
{
  Set<const GPUOutput *> live;
  for (GPUNodeLink *link : extra_outlinks) {
    if (link != nullptr && link->output != nullptr) {
      live.add(link->output);
    }
  }
  for (const GPUNode &node : graph.nodes) {
    if ((node.tag & tree_tag) == 0) {
      continue;
    }
    for (const GPUInput &input : node.inputs) {
      if (input.source == GPU_SOURCE_OUTPUT && input.link != nullptr &&
          input.link->output != nullptr)
      {
        live.add(input.link->output);
      }
    }
  }
  return live;
}

void GPUCodegen::prepare_fused_df_groups()
{
  fused_df_groups_.clear();
  fused_df_input_map_.clear();
  fused_df_suppressed_funcs_.clear();

  if (graph.material_functions.is_empty() || graph.outlink_surface == nullptr) {
    return;
  }

  Map<StringRef, GPUNodeGraphFunctionLink *> func_by_name;
  for (GPUNodeGraphFunctionLink &func_link : graph.material_functions) {
    func_by_name.add(func_link.name, &func_link);
  }

  const GPUNodeTag surface_tag = GPU_NODE_TAG_SURFACE | GPU_NODE_TAG_AOV;

  struct Candidate {
    const GPUNode *owner_node;
    const GPUInput *input;
    GPUNodeGraphFunctionLink *func;
    float filter_width;
    int closure_epoch;
  };
  Vector<Candidate> candidates;
  Set<const GPUNodeGraphFunctionLink *> used_unfused;

  int closure_epoch = 0;
  for (const GPUNode &node : graph.nodes) {
    const bool in_surface = (node.tag & surface_tag) != 0;
    const bool in_other = (node.tag & ~surface_tag) != 0;
    if (in_surface && node.zone_index != -1) {
      closure_epoch++;
    }
    for (const GPUInput &input : node.inputs) {
      if (input.source != GPU_SOURCE_FUNCTION_CALL) {
        continue;
      }
      GPUNodeGraphFunctionLink *func = func_by_name.lookup_default(
          input.function_call.func_name, nullptr);
      if (func == nullptr) {
        continue;
      }
      if (in_other || !in_surface || node.zone_index != -1 || input.type != GPU_VEC2) {
        used_unfused.add(func);
      }
      if (in_surface && node.zone_index == -1 && input.type == GPU_VEC2) {
        candidates.append({&node, &input, func, input.function_call.filter_width, closure_epoch});
      }
    }
    if (in_surface) {
      bool mutates_shading_state = (StringRef(node.name) == "node_shader_to_rgba");
      if (!mutates_shading_state) {
        for (const GPUInput &inp : node.inputs) {
          if (inp.type == GPU_CLOSURE) {
            mutates_shading_state = true;
            break;
          }
        }
      }
      if (!mutates_shading_state) {
        for (const GPUOutput &out : node.outputs) {
          if (out.type == GPU_CLOSURE) {
            mutates_shading_state = true;
            break;
          }
        }
      }
      if (mutates_shading_state) {
        closure_epoch++;
      }
    }
  }

  if (candidates.size() < 2) {
    return;
  }

  /* Partition candidates by (closure_epoch, filter_width) preserving graph order BEFORE traversing
   * ancestor subgraphs so singleton buckets incur no traversal cost or temporary set memory. */
  Vector<bool> consumed(candidates.size(), false);
  Map<const GPUNodeGraphFunctionLink *, bool> func_eligible_cache;
  bool touched_function_tags = false;

  for (int i = 0; i < candidates.size(); i++) {
    if (consumed[i]) {
      continue;
    }
    Vector<int> bucket;
    for (int j = i; j < candidates.size(); j++) {
      if (consumed[j]) {
        continue;
      }
      if (candidates[j].closure_epoch == candidates[i].closure_epoch &&
          candidates[j].filter_width == candidates[i].filter_width)
      {
        bucket.append(j);
      }
    }
    for (int idx : bucket) {
      consumed[idx] = true;
    }
    if (bucket.size() < 2) {
      continue;
    }

    /* Evaluate subgraph eligibility and node overlap one bucket at a time (O(N) temporary memory
     * instead of retaining ancestor sets across all candidates). Reject subgraphs containing zones,
     * nested derivative calls, closures, or ShaderToRGB/output nodes that mutate ShadingData. */
    Map<const GPUNode *, int> node_use_count;
    Vector<int> eligible_bucket;
    bool has_shared_node = false;
    for (int idx : bucket) {
      const GPUNodeGraphFunctionLink *func = candidates[idx].func;
      if (const bool *cached = func_eligible_cache.lookup_ptr(func); cached && !*cached) {
        continue;
      }

      touched_function_tags = true;
      for (GPUNode &n : graph.nodes) {
        n.tag &= ~GPU_NODE_TAG_FUNCTION;
      }
      gpu_nodes_tag(&graph, func->outlink, GPU_NODE_TAG_FUNCTION);

      bool eligible = (func->outlink != nullptr && func->outlink->output != nullptr);
      bool has_any_node = false;
      for (const GPUNode &n : graph.nodes) {
        if ((n.tag & GPU_NODE_TAG_FUNCTION) == 0) {
          continue;
        }
        has_any_node = true;
        const StringRef node_name(n.name);
        if (n.zone_index != -1 || node_name == "node_shader_to_rgba" ||
            node_name.startswith("node_output_"))
        {
          eligible = false;
          break;
        }
        for (const GPUInput &inp : n.inputs) {
          if (inp.source == GPU_SOURCE_FUNCTION_CALL || inp.type == GPU_CLOSURE) {
            eligible = false;
            break;
          }
        }
        if (!eligible) {
          break;
        }
        for (const GPUOutput &out : n.outputs) {
          if (out.type == GPU_CLOSURE) {
            eligible = false;
            break;
          }
        }
        if (!eligible) {
          break;
        }
      }

      eligible = eligible && has_any_node;
      func_eligible_cache.add_overwrite(func, eligible);
      if (!eligible) {
        continue;
      }

      eligible_bucket.append(idx);
      for (const GPUNode &n : graph.nodes) {
        if ((n.tag & GPU_NODE_TAG_FUNCTION) == 0) {
          continue;
        }
        int &cnt = node_use_count.lookup_or_add(&n, 0);
        cnt++;
        if (cnt >= 2) {
          has_shared_node = true;
        }
      }
    }

    if (eligible_bucket.size() < 2 || !has_shared_node) {
      continue;
    }

    /* Pack unique functions into fused groups of up to 4 components (float2/float3/float4). */
    Vector<GPUNodeGraphFunctionLink *> unique_funcs;
    for (int idx : eligible_bucket) {
      unique_funcs.append_non_duplicates(candidates[idx].func);
    }

    for (int base = 0; base < unique_funcs.size(); base += 4) {
      int count = std::min(4, int(unique_funcs.size()) - base);
      /* Skip a leftover singleton unless its function is called multiple times. */
      if (count == 1) {
        int call_count = 0;
        for (int idx : eligible_bucket) {
          if (candidates[idx].func == unique_funcs[base]) {
            call_count++;
          }
        }
        if (call_count < 2) {
          continue;
        }
      }

      FusedDFGroup group;
      group.group_id = int(fused_df_groups_.size());
      group.filter_width = candidates[i].filter_width;
      for (int c = 0; c < count; c++) {
        group.funcs.append(unique_funcs[base + c]);
      }

      for (int idx : eligible_bucket) {
        const Candidate &cand = candidates[idx];
        for (int c = 0; c < count; c++) {
          if (cand.func == group.funcs[c]) {
            if (group.emit_before_node == nullptr) {
              group.emit_before_node = cand.owner_node;
            }
            fused_df_input_map_.add(cand.input, {group.group_id, (count == 1) ? -1 : c});
            break;
          }
        }
      }

      fused_df_groups_.append(std::move(group));
    }
  }

  /* Restore GPU_NODE_TAG_FUNCTION tags if we modified them. */
  if (touched_function_tags) {
    for (GPUNode &n : graph.nodes) {
      n.tag &= ~GPU_NODE_TAG_FUNCTION;
    }
    for (GPUNodeGraphFunctionLink &fl : graph.material_functions) {
      gpu_nodes_tag(&graph, fl.outlink, GPU_NODE_TAG_FUNCTION);
    }
  }

  /* Any candidate input that was not mapped into a fused group still emits a standalone call. */
  for (const Candidate &cand : candidates) {
    if (!fused_df_input_map_.contains(cand.input)) {
      used_unfused.add(cand.func);
    }
  }

  /* Any function only referenced through fused groups no longer needs its standalone copy. */
  for (const FusedDFGroup &group : fused_df_groups_) {
    for (GPUNodeGraphFunctionLink *func : group.funcs) {
      if (!used_unfused.contains(func)) {
        fused_df_suppressed_funcs_.add(func);
      }
    }
  }
}

GPUGraphOutput GPUCodegen::graph_serialize(GPUNodeTag tree_tag,
                                           GPUNodeLink *output_link,
                                           const char *output_default)
{
  if (output_link == nullptr && output_default == nullptr) {
    return {};
  }

  const bool is_surface_tree = (tree_tag == (GPU_NODE_TAG_SURFACE | GPU_NODE_TAG_AOV)) &&
                               !fused_df_groups_.is_empty();
  Vector<GPUNodeLink *> extra_links;
  if (output_link != nullptr) {
    extra_links.append(output_link);
  }
  const Set<const GPUOutput *> live_outputs = collect_live_outputs(tree_tag, extra_links);

  Set<StringRefNull> used_libraries;
  std::stringstream eval_ss;
  bool has_nodes = false;
  /* NOTE: The node order is already top to bottom (or left to right in node editor)
   * because of the evaluation order inside ntreeExecGPUNodes(). */
  for (GPUNode &node : graph.nodes) {
    if ((node.tag & tree_tag) == 0) {
      continue;
    }
    if (is_surface_tree) {
      for (const FusedDFGroup &group : fused_df_groups_) {
        if (group.emit_before_node != &node) {
          continue;
        }
        static constexpr const char *vec_types[4] = {"float", "float2", "float3", "float4"};
        const int n = int(group.funcs.size());
        const char *vt = vec_types[n - 1];
        char fw_str[32];
        SNPRINTF(fw_str, "%g", group.filter_width);
        eval_ss << vt << " df_grp" << group.group_id << "_x = " << vt << "(0.0f);\n";
        eval_ss << vt << " df_grp" << group.group_id << "_y = " << vt << "(0.0f);\n";
        eval_ss << "#if defined(GPU_FRAGMENT_SHADER) && !defined(GPU_FAST_DERIVATIVE)\n";
        eval_ss << "if (true) {\n";
        eval_ss << "  g_derivative_filter_width = float(" << fw_str
                << ") * derivative_scale_get(kg);\n";
        eval_ss << "  g_derivative_flag = 1;\n";
        eval_ss << "  df_grp" << group.group_id << "_x = ntree_df_group" << group.group_id
                << "(kg, sd);\n";
        eval_ss << "  g_derivative_flag = -1;\n";
        eval_ss << "  df_grp" << group.group_id << "_y = ntree_df_group" << group.group_id
                << "(kg, sd);\n";
        eval_ss << "  g_derivative_flag = 0;\n";
        eval_ss << "}\n";
        eval_ss << "#elif defined(GPU_FRAGMENT_SHADER) && defined(GPU_FAST_DERIVATIVE)\n";
        eval_ss << "if (true) {\n";
        eval_ss << "  " << vt << " df_grp" << group.group_id << "_c = ntree_df_group"
                << group.group_id << "(kg, sd);\n";
        eval_ss << "  df_grp" << group.group_id << "_x = gpu_dfdx(df_grp" << group.group_id
                << "_c) * (float(" << fw_str << ") * derivative_scale_get(kg)) + df_grp"
                << group.group_id << "_c;\n";
        eval_ss << "  df_grp" << group.group_id << "_y = gpu_dfdy(df_grp" << group.group_id
                << "_c) * (float(" << fw_str << ") * derivative_scale_get(kg)) + df_grp"
                << group.group_id << "_c;\n";
        eval_ss << "}\n";
        eval_ss << "#endif\n";
      }
    }
    node_serialize(used_libraries, eval_ss, &node, &live_outputs, is_surface_tree);
    has_nodes = true;
  }

  if (!has_nodes) {
    return {};
  }

  if (output_link) {
    eval_ss << "return " << output_link->output << ";\n";
  }
  else {
    /* Default output in case there are only AOVs. */
    eval_ss << "return " << output_default << ";\n";
  }

  std::string str = eval_ss.str();
  BLI_hash_mm2a_add(&hm2a_, reinterpret_cast<const uchar *>(str.c_str()), str.size());
  return {str, set_to_vector_stable(used_libraries)};
}

GPUGraphOutput GPUCodegen::graph_serialize_fused_df(Span<GPUNodeGraphFunctionLink *> funcs)
{
  Vector<GPUNodeLink *> outlinks;
  for (GPUNodeGraphFunctionLink *fl : funcs) {
    outlinks.append(fl->outlink);
  }
  const Set<const GPUOutput *> live_outputs = collect_live_outputs(GPU_NODE_TAG_FUNCTION,
                                                                   outlinks);

  Set<StringRefNull> used_libraries;
  std::stringstream eval_ss;
  for (GPUNode &node : graph.nodes) {
    if ((node.tag & GPU_NODE_TAG_FUNCTION) == 0) {
      continue;
    }
    node_serialize(used_libraries, eval_ss, &node, &live_outputs, false);
  }

  static constexpr const char *vec_types[4] = {"float", "float2", "float3", "float4"};
  const int n = int(funcs.size());
  if (n == 1) {
    eval_ss << "return " << funcs[0]->outlink->output << ";\n";
  }
  else {
    eval_ss << "return " << vec_types[n - 1] << "(";
    for (int i = 0; i < n; i++) {
      if (i > 0) {
        eval_ss << ", ";
      }
      eval_ss << funcs[i]->outlink->output;
    }
    eval_ss << ");\n";
  }

  std::string str = eval_ss.str();
  BLI_hash_mm2a_add(&hm2a_, reinterpret_cast<const uchar *>(str.c_str()), str.size());
  return {str, set_to_vector_stable(used_libraries)};
}

GPUGraphOutput GPUCodegen::graph_serialize(GPUNodeTag tree_tag)
{
  const Set<const GPUOutput *> live_outputs = collect_live_outputs(tree_tag, {});
  std::stringstream eval_ss;
  Set<StringRefNull> used_libraries;
  for (GPUNode &node : graph.nodes) {
    if (node.tag & tree_tag) {
      node_serialize(used_libraries, eval_ss, &node, &live_outputs, false);
    }
  }
  std::string str = eval_ss.str();
  BLI_hash_mm2a_add(&hm2a_, reinterpret_cast<const uchar *>(str.c_str()), str.size());
  return {str, set_to_vector_stable(used_libraries)};
}

void GPUCodegen::generate_material_props()
{
  {
    cryptomatte_input_ = MEM_new<GPUInput>(__func__);
    cryptomatte_input_->type = GPU_FLOAT;
    cryptomatte_input_->source = GPU_SOURCE_CRYPTOMATTE;

    float material_hash = 0.0f;
    Material *material = GPU_material_get_material(&mat);
    if (material) {
      bke::cryptomatte::CryptomatteHash hash(material->id.name + 2,
                                             BLI_strnlen(material->id.name + 2, MAX_NAME - 2));
      material_hash = hash.float_encoded();
    }
    cryptomatte_input_->constant_data = material_hash;

    BLI_addtail(&ubo_inputs_, BLI_genericNodeN(cryptomatte_input_));
  }
  {
    thickness_input_ = MEM_new<GPUInput>(__func__);
    thickness_input_->type = GPU_BOOL;
    thickness_input_->source = GPU_SOURCE_THICKNESS_MODE;

    int thickness_mode = MA_THICKNESS_SPHERE;
    Material *material = GPU_material_get_material(&mat);
    if (material) {
      thickness_mode = material->thickness_mode;
    }
    thickness_input_->constant_data = bool(thickness_mode);

    BLI_addtail(&ubo_inputs_, BLI_genericNodeN(thickness_input_));
  }
}

void GPUCodegen::extract_uniform_list()
{
  /* Extract uniform inputs. */
  for (GPUNode &node : graph.nodes) {
    for (GPUInput &input : node.inputs) {
      if (input.source == GPU_SOURCE_UNIFORM && !input.link) {
        /* We handle the UBO uniforms separately. */
        BLI_addtail(&ubo_inputs_, BLI_genericNodeN(&input));
        uniforms_total_++;
      }
    }
  }
}

void GPUCodegen::generate_uniform_buffer()
{
  if (!ubo_inputs_.is_empty()) {
    /* This sorts the inputs based on size. */
    GPU_material_uniform_buffer_create(&mat, &ubo_inputs_);
  }
}

void GPUCodegen::sort_uniform_inputs()
{
  if (!ubo_inputs_.is_empty()) {
    /* This sorts the inputs based on size. */
    GPU_uniformbuf_inputs_sort(&ubo_inputs_);
  }
}

/* Sets id for unique names for all inputs, resources and temp variables. */
void GPUCodegen::set_unique_ids()
{
  Map<int, GPUNode *> zone_starts;
  Map<int, GPUNode *> zone_ends;

  int id = 1;
  for (GPUNode &node : graph.nodes) {
    for (GPUInput &input : node.inputs) {
      input.id = id++;
    }
    for (GPUOutput &output : node.outputs) {
      output.id = id++;
    }
    if (node.zone_index != -1) {
      auto &map = node.is_zone_end ? zone_ends : zone_starts;
      map.add(node.zone_index, &node);
    }
  }

  auto find_zone_io = [](auto first) {
    while (first && !first->is_zone_io && first->next) {
      first = first->next;
    }
    return first;
  };

  /* Assign the same id to inputs and outputs of start and end zones. */
  for (GPUNode *end : zone_ends.values()) {

    GPUInput *end_input = find_zone_io(end->inputs.first());
    GPUOutput *end_output = find_zone_io(end->outputs.first());

    GPUNode *start = zone_starts.lookup(end->zone_index);

    GPUInput *start_input = find_zone_io(start->inputs.first());
    GPUOutput *start_output = find_zone_io(start->outputs.first());

    for (; start_input; start_input = start_input->next,
                        start_output = start_output->next,
                        end_input = end_input->next,
                        end_output = end_output->next)
    {
      start_output->id = start_input->id;
      end_input->id = start_input->id;
      end_output->id = start_input->id;
    }
  }
}

void GPUCodegen::generate_graphs()
{
  set_unique_ids();
  prepare_fused_df_groups();

  output.surface = graph_serialize(
      GPU_NODE_TAG_SURFACE | GPU_NODE_TAG_AOV, graph.outlink_surface, "CLOSURE_DEFAULT");
  output.volume = graph_serialize(GPU_NODE_TAG_VOLUME, graph.outlink_volume, "CLOSURE_DEFAULT");
  output.displacement = graph_serialize(
      GPU_NODE_TAG_DISPLACEMENT, graph.outlink_displacement, nullptr);
  output.thickness = graph_serialize(GPU_NODE_TAG_THICKNESS, graph.outlink_thickness, nullptr);
  if (!graph.outlink_compositor.is_empty()) {
    output.composite = graph_serialize(GPU_NODE_TAG_COMPOSITOR);
  }

  if (!graph.material_functions.is_empty()) {
    for (const FusedDFGroup &group : fused_df_groups_) {
      static constexpr const char *vec_types[4] = {"float", "float2", "float3", "float4"};
      const char *vt = vec_types[group.funcs.size() - 1];
      for (GPUNode &node : graph.nodes) {
        node.tag &= ~GPU_NODE_TAG_FUNCTION;
      }
      for (GPUNodeGraphFunctionLink *fl : group.funcs) {
        gpu_nodes_tag(&graph, fl->outlink, GPU_NODE_TAG_FUNCTION);
      }
      GPUGraphOutput fn_graph = graph_serialize_fused_df(group.funcs);
      std::stringstream eval_ss;
      eval_ss << vt << " ntree_df_group" << group.group_id
              << "(KernelGlobals kg, ShadingData sd) {\n"
              << fn_graph.serialized << "}\n\n";
      output.material_functions.append({eval_ss.str(), fn_graph.dependencies});
    }

    for (GPUNodeGraphFunctionLink &func_link : graph.material_functions) {
      if (fused_df_suppressed_funcs_.contains(&func_link)) {
        continue;
      }
      std::stringstream eval_ss;
      /* Untag every node in the graph to avoid serializing nodes from other functions */
      for (GPUNode &node : graph.nodes) {
        node.tag &= ~GPU_NODE_TAG_FUNCTION;
      }
      /* Tag only the nodes needed for the current function */
      gpu_nodes_tag(&graph, func_link.outlink, GPU_NODE_TAG_FUNCTION);
      GPUGraphOutput fn_graph = graph_serialize(GPU_NODE_TAG_FUNCTION, func_link.outlink);
      eval_ss << "float " << func_link.name << "(KernelGlobals kg, ShadingData sd) {\n"
              << fn_graph.serialized << "}\n\n";
      output.material_functions.append({eval_ss.str(), fn_graph.dependencies});
    }
    /* Leave the function tags as they were before serialization */
    for (GPUNodeGraphFunctionLink &funclink : graph.material_functions) {
      gpu_nodes_tag(&graph, funclink.outlink, GPU_NODE_TAG_FUNCTION);
    }
  }

  for (GPUMaterialAttribute &attr : graph.attributes) {
    BLI_hash_mm2a_add(&hm2a_, reinterpret_cast<uchar *>(attr.name), strlen(attr.name));
  }

  hash_ = BLI_hash_mm2a_end(&hm2a_);
}

/** \} */

}  // namespace blender
