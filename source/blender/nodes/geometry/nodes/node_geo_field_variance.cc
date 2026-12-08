/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <cmath>
#include <numeric>

#include "BKE_attribute_math.hh"

#include "BLI_array.hh"
#include "BLI_array_utils.hh"
#include "BLI_generic_virtual_array.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_task.hh"
#include "BLI_virtual_array.hh"

#include "NOD_rna_define.hh"
#include "NOD_socket_search_link.hh"

#include "RNA_enum_types.hh"

#include "node_geometry_util.hh"

#include "UI_interface_layout.hh"
#include "UI_resources.hh"

namespace blender::nodes::node_geo_field_variance_cc {

static void node_declare(NodeDeclarationBuilder &b)
{
  const bNode *node = b.node_or_null();

  if (node != nullptr) {
    const eCustomDataType data_type = eCustomDataType(node->custom1);
    b.add_input(data_type, "Value"_ustr)
        .structure_type(StructureType::Field)
        .description("The values the standard deviation and variance will be calculated from");
  }

  b.add_input<decl::Int>("Group ID"_ustr, "Group Index"_ustr)
      .structure_type(StructureType::Field)
      .hide_value()
      .description("An index used to group values together for multiple separate operations");

  if (node != nullptr) {
    const eCustomDataType data_type = eCustomDataType(node->custom1);
    b.add_output(data_type, "Standard Deviation"_ustr)
        .structure_type(StructureType::Field)
        .propagate_references()
        .description("The square root of the variance for each group");
    b.add_output(data_type, "Variance"_ustr)
        .structure_type(StructureType::Field)
        .propagate_references()
        .description("The expected squared deviation from the mean for each group");
  }
}

static void node_layout(ui::Layout &layout, bContext * /*C*/, PointerRNA *ptr)
{
  layout.prop(ptr, "data_type", UI_ITEM_NONE, "", ICON_NONE);
  layout.prop(ptr, "domain", UI_ITEM_NONE, "", ICON_NONE);
}

static void node_init(bNodeTree * /*tree*/, bNode *node)
{
  node->custom1 = CD_PROP_FLOAT;
  node->custom2 = int16_t(AttrDomain::Point);
}

enum class Operation { StdDev = 0, Variance = 1 };

static std::optional<eCustomDataType> node_type_from_other_socket(const bNodeSocket &socket)
{
  switch (socket.type) {
    case SOCK_FLOAT:
    case SOCK_BOOLEAN:
    case SOCK_INT:
      return CD_PROP_FLOAT;
    case SOCK_VECTOR:
    case SOCK_RGBA:
      return CD_PROP_FLOAT3;
    default:
      return std::nullopt;
  }
}

static void node_gather_link_searches(GatherLinkSearchOpParams &params)
{
  const NodeDeclaration &declaration = *params.node_type().static_declaration;
  search_link_ops_for_declarations(params, declaration.inputs);

  const std::optional<eCustomDataType> type = node_type_from_other_socket(params.other_socket());
  if (!type) {
    return;
  }
  if (params.in_out() == SOCK_OUT) {
    params.add_item(
        IFACE_("Standard Deviation"),
        [type](LinkSearchOpParams &params) {
          bNode &node = params.add_node("GeometryNodeFieldVariance"_ustr);
          node.custom1 = *type;
          params.update_and_connect_available_socket(node, "Standard Deviation"_ustr);
        },
        0);
    params.add_item(
        IFACE_("Variance"),
        [type](LinkSearchOpParams &params) {
          bNode &node = params.add_node("GeometryNodeFieldVariance"_ustr);
          node.custom1 = *type;
          params.update_and_connect_available_socket(node, "Variance"_ustr);
        },
        -1);
  }
  else {
    params.add_item(
        IFACE_("Value"),
        [type](LinkSearchOpParams &params) {
          bNode &node = params.add_node("GeometryNodeFieldVariance"_ustr);
          node.custom1 = *type;
          params.update_and_connect_available_socket(node, "Value"_ustr);
        },
        0);
  }
}

class FieldVarianceInput final : public bke::GeometryFieldInput {
 private:
  GField input_;
  Field<int> group_index_;
  AttrDomain source_domain_;
  Operation operation_;

 public:
  FieldVarianceInput(const AttrDomain source_domain,
                     GField input,
                     Field<int> group_index,
                     Operation operation)
      : bke::GeometryFieldInput(input.cpp_type(), "Calculation"),
        input_(std::move(input)),
        group_index_(std::move(group_index)),
        source_domain_(source_domain),
        operation_(operation)
  {
  }

  GVArray get_varray_for_context(const bke::GeometryFieldContext &context,
                                 const IndexMask & /*mask*/) const final
  {
    const AttributeAccessor attributes = *context.attributes();
    const int64_t domain_size = attributes.domain_size(source_domain_);
    if (domain_size == 0) {
      return {};
    }

    const bke::GeometryFieldContext source_context{context, source_domain_};
    fn::FieldEvaluator evaluator{source_context, domain_size};
    evaluator.add(input_);
    evaluator.add(group_index_);
    evaluator.evaluate();
    const GVArray g_values = evaluator.get_evaluated(0);
    const VArray<int> group_indices = evaluator.get_evaluated<int>(1);

    GVArray g_outputs;

    g_values.type().to_static_type<int, float, float3>([&]<typename T>() {
      const VArray<T> values_varray = g_values.typed<T>();
      /* Avoid materializing a domain-sized buffer for constant (Single) fields. */
      if (values_varray.is_single()) {
        const T single = values_varray.get_internal_single();
        const T diff = single - single;
        const T var = diff * diff;
        g_outputs = VArray<T>::from_single(
            operation_ == Operation::StdDev ? math::sqrt(var) : var, domain_size);
        return;
      }

      const VArraySpan<T> values(values_varray);
      using AccumType = std::conditional_t<std::is_same_v<T, float3>, double3, double>;

      if (group_indices.is_single()) {
        const AccumType sum = threading::parallel_deterministic_reduce(
            values.index_range(),
            4096,
            AccumType(0),
            [&](const IndexRange range, AccumType acc) {
              for (const int64_t i : range) {
                acc = acc + AccumType(values[i]);
              }
              return acc;
            },
            [](const AccumType &a, const AccumType &b) { return a + b; });
        const AccumType mean = sum / double(domain_size);
        const AccumType sum_of_squared_diffs = threading::parallel_deterministic_reduce(
            values.index_range(),
            4096,
            AccumType(0),
            [&](const IndexRange range, AccumType acc) {
              for (const int64_t i : range) {
                const AccumType difference = mean - AccumType(values[i]);
                acc = acc + difference * difference;
              }
              return acc;
            },
            [](const AccumType &a, const AccumType &b) { return a + b; });
        const AccumType variance = sum_of_squared_diffs / double(domain_size);
        const AccumType result = operation_ == Operation::StdDev ? math::sqrt(variance) : variance;
        g_outputs = VArray<T>::from_single(T(result), domain_size);
      }
      else {
        const VArraySpan<int> group_ids_span(group_indices);
        Array<int> dense_groups(domain_size, NoInitialization());
        const int groups_num = array_utils::group_ids_to_indices(
            group_ids_span, IndexMask(domain_size), dense_groups);

        Array<AccumType> means(groups_num, AccumType(0));
        Array<int> counts(groups_num, 0);
        for (const int64_t i : values.index_range()) {
          const int group = dense_groups[i];
          means[group] = means[group] + AccumType(values[i]);
          counts[group]++;
        }

        threading::parallel_for(IndexRange(groups_num), 4096, [&](const IndexRange range) {
          for (const int64_t group : range) {
            means[group] = means[group] / double(counts[group]);
          }
        });

        Array<AccumType> deviations(groups_num, AccumType(0));
        for (const int64_t i : values.index_range()) {
          const int group = dense_groups[i];
          const AccumType difference = means[group] - AccumType(values[i]);
          deviations[group] = deviations[group] + difference * difference;
        }

        Array<T> results(groups_num, NoInitialization());
        threading::parallel_for(IndexRange(groups_num), 4096, [&](const IndexRange range) {
          if (operation_ == Operation::StdDev) {
            for (const int64_t group : range) {
              results[group] = T(math::sqrt(deviations[group] / double(counts[group])));
            }
          }
          else {
            for (const int64_t group : range) {
              results[group] = T(deviations[group] / double(counts[group]));
            }
          }
        });

        Array<T> outputs(domain_size, NoInitialization());
        threading::parallel_for(IndexRange(domain_size), 4096, [&](const IndexRange range) {
          for (const int64_t i : range) {
            outputs[i] = results[dense_groups[i]];
          }
        });
        g_outputs = VArray<T>::from_container(std::move(outputs));
      }
    });

    return attributes.adapt_domain(std::move(g_outputs), source_domain_, context.domain());
  }

  void foreach_recursive_field(FunctionRef<void(const GField &)> fn) const final
  {
    fn(input_);
    fn(group_index_);
  }

  void hash_unique(UniqueHashBytes &hash, fn::FieldHashDeep &deep_hash_cache) const override
  {
    static constexpr int8_t id = 0;
    hash.add(&id);
    hash.add(deep_hash_cache.ensure(input_));
    hash.add(deep_hash_cache.ensure(group_index_));
    hash.add(source_domain_);
    hash.add(operation_);
  }

  std::optional<AttrDomain> preferred_domain(
      const GeometryComponent & /*component*/) const override
  {
    return source_domain_;
  }
};

static void node_geo_exec(GeoNodeExecParams params)
{
  const AttrDomain source_domain = AttrDomain(params.node().custom2);

  const Field<int> group_index_field = params.extract_input<Field<int>>("Group Index"_ustr);
  const GField input_field = params.extract_input<GField>("Value"_ustr);
  if (params.output_is_required("Standard Deviation"_ustr)) {
    params.set_output<GField>(
        "Standard Deviation"_ustr,
        GField::from_input<FieldVarianceInput>(
            source_domain, input_field, group_index_field, Operation::StdDev));
  }
  if (params.output_is_required("Variance"_ustr)) {
    params.set_output<GField>(
        "Variance"_ustr,
        GField::from_input<FieldVarianceInput>(
            source_domain, input_field, group_index_field, Operation::Variance));
  }
}

static void node_rna(StructRNA *srna)
{
  static EnumPropertyItem items[] = {
      {CD_PROP_FLOAT, "FLOAT", ICON_NODE_SOCKET_FLOAT, "Float", "Floating-point value"},
      {CD_PROP_FLOAT3,
       "FLOAT_VECTOR",
       ICON_NODE_SOCKET_VECTOR,
       "Vector",
       "3D vector with floating-point values"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  RNA_def_node_enum(srna,
                    "data_type",
                    "Data Type",
                    "Type of data the outputs are calculated from",
                    items,
                    NOD_inline_enum_accessors(custom1),
                    CD_PROP_FLOAT);

  RNA_def_node_enum(srna,
                    "domain",
                    "Domain",
                    "",
                    rna_enum_attribute_domain_items,
                    NOD_inline_enum_accessors(custom2),
                    int(AttrDomain::Point),
                    nullptr,
                    true);
}

static void node_register()
{
  static bke::bNodeType ntype;

  geo_node_type_base(&ntype, "GeometryNodeFieldVariance"_ustr);
  ntype.ui_name = "Field Variance";
  ntype.ui_description = "Calculate the standard deviation and variance of a given field";
  ntype.nclass = NODE_CLASS_CONVERTER;
  ntype.geometry_node_execute = node_geo_exec;
  ntype.initfunc = node_init;
  ntype.draw_buttons = node_layout;
  ntype.declare = node_declare;
  ntype.gather_link_search_ops = node_gather_link_searches;
  bke::node_register_type(ntype);
  node_rna(ntype.rna_ext.srna);
}
NOD_REGISTER_NODE(node_register)

}  // namespace blender::nodes::node_geo_field_variance_cc
