/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <cmath>

#include "BKE_attribute_math.hh"

#include "BLI_array.hh"
#include "BLI_array_utils.hh"
#include "BLI_generic_virtual_array.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_offset_indices.hh"
#include "BLI_task.hh"
#include "BLI_vector.hh"
#include "BLI_virtual_array.hh"

#include "NOD_rna_define.hh"
#include "NOD_socket_search_link.hh"

#include "RNA_enum_types.hh"

#include "node_geometry_util.hh"

#include "UI_interface_layout.hh"
#include "UI_resources.hh"

namespace blender::nodes::node_geo_field_average_cc {

static void node_declare(NodeDeclarationBuilder &b)
{
  const bNode *node = b.node_or_null();

  if (node != nullptr) {
    const eCustomDataType data_type = eCustomDataType(node->custom1);
    b.add_input(data_type, "Value"_ustr)
        .structure_type(StructureType::Field)
        .description("The values the mean and median will be calculated from");
  }

  b.add_input<decl::Int>("Group ID"_ustr, "Group Index"_ustr)
      .structure_type(StructureType::Field)
      .hide_value()
      .description("An index used to group values together for multiple separate operations");

  if (node != nullptr) {
    const eCustomDataType data_type = eCustomDataType(node->custom1);
    b.add_output(data_type, "Mean"_ustr)
        .structure_type(StructureType::Field)
        .propagate_references()
        .description("The sum of all values in each group divided by the size of said group");
    b.add_output(data_type, "Median"_ustr)
        .translation_context(BLT_I18NCONTEXT_ID_NODETREE)
        .structure_type(StructureType::Field)
        .propagate_references()
        .description(
            "The middle value in each group when all values are sorted from lowest to highest");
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

enum class Operation { Mean = 0, Median = 1 };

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
        IFACE_("Mean"),
        [type](LinkSearchOpParams &params) {
          bNode &node = params.add_node("GeometryNodeFieldAverage"_ustr);
          node.custom1 = *type;
          params.update_and_connect_available_socket(node, "Mean"_ustr);
        },
        0);
    params.add_item(
        CTX_IFACE_(BLT_I18NCONTEXT_ID_NODETREE, "Median"),
        [type](LinkSearchOpParams &params) {
          bNode &node = params.add_node("GeometryNodeFieldAverage"_ustr);
          node.custom1 = *type;
          params.update_and_connect_available_socket(node, "Median"_ustr);
        },
        -1);
  }
  else {
    params.add_item(
        IFACE_("Value"),
        [type](LinkSearchOpParams &params) {
          bNode &node = params.add_node("GeometryNodeFieldAverage"_ustr);
          node.custom1 = *type;
          params.update_and_connect_available_socket(node, "Value"_ustr);
        },
        0);
  }
}

template<typename T> static T calculate_median(MutableSpan<T> values)
{
  if constexpr (std::is_same<T, float3>::value) {
    Array<float> x_vals(values.size()), y_vals(values.size()), z_vals(values.size());

    for (const int i : values.index_range()) {
      float3 value = values[i];
      x_vals[i] = value.x;
      y_vals[i] = value.y;
      z_vals[i] = value.z;
    }

    return float3(calculate_median<float>(x_vals),
                  calculate_median<float>(y_vals),
                  calculate_median<float>(z_vals));
  }
  else {
    if constexpr (std::is_floating_point_v<T>) {
      /* Propagate NaN explicitly before calling std::nth_element, which requires a strict weak
       * ordering and exhibits undefined behavior if NaNs are present in the input range. */
      for (const T &v : values) {
        if (std::isnan(v)) {
          return v;
        }
      }
    }
    const auto middle_itr = values.begin() + values.size() / 2;
    std::nth_element(values.begin(), middle_itr, values.end());
    if (values.size() % 2 == 0) {
      auto *const left_middle_itr = std::max_element(values.begin(), middle_itr);
      if constexpr (std::is_same_v<T, float>) {
        return float(0.5 * (double(*left_middle_itr) + double(*middle_itr)));
      }
      return math::midpoint<T>(*left_middle_itr, *middle_itr);
    }
    return *middle_itr;
  }
}

class FieldAverageInput final : public bke::GeometryFieldInput {
 private:
  GField input_;
  Field<int> group_index_;
  AttrDomain source_domain_;
  Operation operation_;

 public:
  FieldAverageInput(const AttrDomain source_domain,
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
        g_outputs = VArray<T>::from_single(values_varray.get_internal_single(), domain_size);
        return;
      }

      const VArraySpan<T> values(values_varray);

      if (operation_ == Operation::Mean) {
        using AccumType = std::conditional_t<
            std::is_same_v<T, float>,
            double,
            std::conditional_t<std::is_same_v<T, float3>, double3, int64_t>>;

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
          const T mean = [&]() {
            if constexpr (std::is_same_v<T, int>) {
              return int(sum / domain_size);
            }
            else {
              return T(sum / double(domain_size));
            }
          }();
          g_outputs = VArray<T>::from_single(mean, domain_size);
        }
        else {
          const VArraySpan<int> group_ids_span(group_indices);
          Array<int> dense_groups(domain_size, NoInitialization());
          const int groups_num = array_utils::group_ids_to_indices(
              group_ids_span, IndexMask(domain_size), dense_groups);

          Array<AccumType> sums(groups_num, AccumType(0));
          Array<int> counts(groups_num, 0);
          for (const int64_t i : values.index_range()) {
            const int group = dense_groups[i];
            sums[group] = sums[group] + AccumType(values[i]);
            counts[group]++;
          }

          Array<T> means(groups_num, NoInitialization());
          threading::parallel_for(IndexRange(groups_num), 4096, [&](const IndexRange range) {
            for (const int64_t group : range) {
              if constexpr (std::is_same_v<T, int>) {
                means[group] = int(sums[group] / counts[group]);
              }
              else {
                means[group] = T(sums[group] / double(counts[group]));
              }
            }
          });

          Array<T> outputs(domain_size, NoInitialization());
          threading::parallel_for(IndexRange(domain_size), 4096, [&](const IndexRange range) {
            for (const int64_t i : range) {
              outputs[i] = means[dense_groups[i]];
            }
          });
          g_outputs = VArray<T>::from_container(std::move(outputs));
        }
      }
      else {
        if (group_indices.is_single()) {
          Array<T> sorted_values(values);
          T median = calculate_median<T>(sorted_values);
          g_outputs = VArray<T>::from_single(median, domain_size);
        }
        else {
          const VArraySpan<int> group_ids_span(group_indices);
          Array<int> dense_groups(domain_size, NoInitialization());
          const int groups_num = array_utils::group_ids_to_indices(
              group_ids_span, IndexMask(domain_size), dense_groups);

          Array<int> offset_data;
          Array<int> index_data;
          const GroupedSpan<int> indices_by_group = offset_indices::build_groups_from_indices(
              dense_groups, groups_num, offset_data, index_data);

          Array<T> medians(groups_num, NoInitialization());
          threading::parallel_for(
              IndexRange(groups_num),
              64,
              [&](const IndexRange range) {
                Vector<T> group_values;
                for (const int64_t group : range) {
                  const Span<int> group_elems = indices_by_group[group];
                  group_values.resize(group_elems.size());
                  for (const int64_t k : group_elems.index_range()) {
                    group_values[k] = values[group_elems[k]];
                  }
                  medians[group] = calculate_median<T>(group_values);
                }
              },
              threading::accumulated_task_sizes(
                  [&](const IndexRange range) { return indices_by_group.offsets[range].size(); }));

          Array<T> outputs(domain_size, NoInitialization());
          threading::parallel_for(IndexRange(domain_size), 4096, [&](const IndexRange range) {
            for (const int64_t i : range) {
              outputs[i] = medians[dense_groups[i]];
            }
          });
          g_outputs = VArray<T>::from_container(std::move(outputs));
        }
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
  if (params.output_is_required("Mean"_ustr)) {
    params.set_output<GField>("Mean"_ustr,
                              GField::from_input<FieldAverageInput>(
                                  source_domain, input_field, group_index_field, Operation::Mean));
  }
  if (params.output_is_required("Median"_ustr)) {
    params.set_output<GField>(
        "Median"_ustr,
        GField::from_input<FieldAverageInput>(
            source_domain, input_field, group_index_field, Operation::Median));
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

  geo_node_type_base(&ntype, "GeometryNodeFieldAverage"_ustr);
  ntype.ui_name = "Field Average";
  ntype.ui_description = "Calculate the mean and median of a given field";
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

}  // namespace blender::nodes::node_geo_field_average_cc
