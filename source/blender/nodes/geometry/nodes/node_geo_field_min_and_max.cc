/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <cmath>
#include <limits>

#include "BKE_attribute_math.hh"

#include "BLI_array.hh"
#include "BLI_array_utils.hh"
#include "BLI_generic_virtual_array.hh"
#include "BLI_task.hh"
#include "BLI_virtual_array.hh"

#include "NOD_rna_define.hh"
#include "NOD_socket_search_link.hh"

#include "RNA_enum_types.hh"

#include "node_geometry_util.hh"

#include "UI_interface_layout.hh"
#include "UI_resources.hh"

namespace blender::nodes::node_geo_field_min_and_max_cc {

static void node_declare(NodeDeclarationBuilder &b)
{
  const bNode *node = b.node_or_null();

  if (node != nullptr) {
    const eCustomDataType data_type = eCustomDataType(node->custom1);
    b.add_input(data_type, "Value"_ustr)
        .structure_type(StructureType::Field)
        .description("The values the minimum and maximum will be calculated from");
  }

  b.add_input<decl::Int>("Group ID"_ustr, "Group Index"_ustr)
      .structure_type(StructureType::Field)
      .hide_value()
      .description("An index used to group values together for multiple separate operations");

  if (node != nullptr) {
    const eCustomDataType data_type = eCustomDataType(node->custom1);
    b.add_output(data_type, "Min"_ustr)
        .structure_type(StructureType::Field)
        .propagate_references()
        .description("The lowest value in each group");
    b.add_output(data_type, "Max"_ustr)
        .structure_type(StructureType::Field)
        .propagate_references()
        .description("The highest value in each group");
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

enum class Operation { Min = 0, Max = 1 };

static std::optional<eCustomDataType> node_type_from_other_socket(const bNodeSocket &socket)
{
  switch (socket.type) {
    case SOCK_FLOAT:
      return CD_PROP_FLOAT;
    case SOCK_BOOLEAN:
    case SOCK_INT:
      return CD_PROP_INT32;
    case SOCK_VECTOR:
    case SOCK_RGBA:
    case SOCK_ROTATION:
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
        IFACE_("Min"),
        [type](LinkSearchOpParams &params) {
          bNode &node = params.add_node("GeometryNodeFieldMinAndMax"_ustr);
          node.custom1 = *type;
          params.update_and_connect_available_socket(node, "Min"_ustr);
        },
        0);
    params.add_item(
        IFACE_("Max"),
        [type](LinkSearchOpParams &params) {
          bNode &node = params.add_node("GeometryNodeFieldMinAndMax"_ustr);
          node.custom1 = *type;
          params.update_and_connect_available_socket(node, "Max"_ustr);
        },
        -1);
  }
  else {
    params.add_item(
        IFACE_("Value"),
        [type](LinkSearchOpParams &params) {
          bNode &node = params.add_node("GeometryNodeFieldMinAndMax"_ustr);
          node.custom1 = *type;
          params.update_and_connect_available_socket(node, "Value"_ustr);
        },
        0);
  }
}

template<typename T, Operation Op> struct MinMaxAcc {
  T value;
  bool has_value = false;

  static MinMaxAcc identity()
  {
    if constexpr (std::is_same_v<T, int>) {
      return {Op == Operation::Min ? std::numeric_limits<int>::max() :
                                     std::numeric_limits<int>::lowest(),
              false};
    }
    else if constexpr (std::is_same_v<T, float>) {
      return {Op == Operation::Min ? std::numeric_limits<float>::infinity() :
                                     -std::numeric_limits<float>::infinity(),
              false};
    }
  }

  static MinMaxAcc add_value(const MinMaxAcc &acc, const T &v)
  {
    if constexpr (std::is_same_v<T, int>) {
      if (!acc.has_value) {
        return {v, true};
      }
      if constexpr (Op == Operation::Min) {
        return {v < acc.value ? v : acc.value, true};
      }
      else {
        return {v > acc.value ? v : acc.value, true};
      }
    }
    else {
      if (std::isnan(v)) {
        return acc;
      }
      if (!acc.has_value) {
        return {v, true};
      }
      /* Strict `<` / `>` preserves the first-in-domain-order value on ties (e.g. +0.0 vs -0.0). */
      if constexpr (Op == Operation::Min) {
        return {v < acc.value ? v : acc.value, true};
      }
      else {
        return {v > acc.value ? v : acc.value, true};
      }
    }
  }

  static MinMaxAcc combine(const MinMaxAcc &left, const MinMaxAcc &right)
  {
    if (!right.has_value) {
      return left;
    }
    if (!left.has_value) {
      return right;
    }
    if constexpr (Op == Operation::Min) {
      return {right.value < left.value ? right.value : left.value, true};
    }
    else {
      return {right.value > left.value ? right.value : left.value, true};
    }
  }

  T finalize() const
  {
    if constexpr (std::is_same_v<T, float>) {
      return this->has_value ? this->value : std::numeric_limits<float>::quiet_NaN();
    }
    else {
      return this->value;
    }
  }
};

template<Operation Op> struct MinMaxAcc<float3, Op> {
  float3 value;
  bool has_value[3] = {false, false, false};

  static MinMaxAcc identity()
  {
    const float init = Op == Operation::Min ? std::numeric_limits<float>::infinity() :
                                              -std::numeric_limits<float>::infinity();
    return {float3(init), {false, false, false}};
  }

  static MinMaxAcc add_value(MinMaxAcc acc, const float3 &v)
  {
    for (int axis = 0; axis < 3; axis++) {
      const float c = v[axis];
      if (std::isnan(c)) {
        continue;
      }
      if (!acc.has_value[axis]) {
        acc.value[axis] = c;
        acc.has_value[axis] = true;
      }
      else if constexpr (Op == Operation::Min) {
        if (c < acc.value[axis]) {
          acc.value[axis] = c;
        }
      }
      else {
        if (c > acc.value[axis]) {
          acc.value[axis] = c;
        }
      }
    }
    return acc;
  }

  static MinMaxAcc combine(const MinMaxAcc &left, const MinMaxAcc &right)
  {
    MinMaxAcc out = left;
    for (int axis = 0; axis < 3; axis++) {
      if (!right.has_value[axis]) {
        continue;
      }
      if (!out.has_value[axis]) {
        out.value[axis] = right.value[axis];
        out.has_value[axis] = true;
      }
      else if constexpr (Op == Operation::Min) {
        if (right.value[axis] < out.value[axis]) {
          out.value[axis] = right.value[axis];
        }
      }
      else {
        if (right.value[axis] > out.value[axis]) {
          out.value[axis] = right.value[axis];
        }
      }
    }
    return out;
  }

  float3 finalize() const
  {
    float3 out = this->value;
    for (int axis = 0; axis < 3; axis++) {
      if (!this->has_value[axis]) {
        out[axis] = std::numeric_limits<float>::quiet_NaN();
      }
    }
    return out;
  }
};

/**
 * One operation's evaluation for #FieldMinMaxInput, over one value type. A function template rather than a templated
 * lambda nested in the type dispatch: MSVC 19.44 resolves #Acc inside the nested lambdas of the second instantiation
 * of such a lambda to the first instantiation's type (C2664 for every #Operation::Max value type), so the Windows
 * build with cl.exe failed. Same steps and results as before; only the shape changed.
 */
template<typename T, Operation Op>
static GVArray evaluate_min_max(const VArray<T> &values_varray,
                                const VArray<int> &group_indices,
                                const int64_t domain_size)
{
  using Acc = MinMaxAcc<T, Op>;
  /* Avoid materializing a domain-sized buffer for constant (Single) fields. */
  if (values_varray.is_single()) {
    const T single = values_varray.get_internal_single();
    const T result = Acc::add_value(Acc::identity(), single).finalize();
    return VArray<T>::from_single(result, domain_size);
  }

  const VArraySpan<T> values(values_varray);
  if (group_indices.is_single()) {
    const Acc reduced = threading::parallel_deterministic_reduce(
        values.index_range(),
        4096,
        Acc::identity(),
        [&](const IndexRange range, Acc acc) {
          for (const int64_t i : range) {
            acc = Acc::add_value(acc, values[i]);
          }
          return acc;
        },
        [](const Acc &a, const Acc &b) { return Acc::combine(a, b); });
    return VArray<T>::from_single(reduced.finalize(), domain_size);
  }

  const VArraySpan<int> group_ids_span(group_indices);
  Array<int> dense_groups(domain_size, NoInitialization());
  const int groups_num = array_utils::group_ids_to_indices(
      group_ids_span, IndexMask(domain_size), dense_groups);

  Array<Acc> acc_results(groups_num, Acc::identity());
  if (groups_num <= 1024 && domain_size >= 16384) {
    /* Partition into fixed deterministic domain-order chunks so combining chunks in
     * ascending index order preserves bit-exact signed zeros and NaN handling regardless
     * of worker scheduling. */
    const int64_t chunk_size = std::max<int64_t>(4096, (domain_size + 63) / 64);
    const int64_t num_chunks = (domain_size + chunk_size - 1) / chunk_size;
    Array<Array<Acc>> chunk_results(num_chunks);
    threading::parallel_for(IndexRange(num_chunks), 1, [&](const IndexRange chunk_range) {
      for (const int64_t c : chunk_range) {
        Array<Acc> local(groups_num, Acc::identity());
        const int64_t begin = c * chunk_size;
        const int64_t end = std::min(domain_size, begin + chunk_size);
        for (int64_t i = begin; i < end; i++) {
          const int group = dense_groups[i];
          local[group] = Acc::add_value(local[group], values[i]);
        }
        chunk_results[c] = std::move(local);
      }
    });
    for (const int64_t c : IndexRange(num_chunks)) {
      const Span<Acc> local = chunk_results[c];
      for (const int64_t g : IndexRange(groups_num)) {
        acc_results[g] = Acc::combine(acc_results[g], local[g]);
      }
    }
  }
  else {
    for (const int64_t i : values.index_range()) {
      const int group = dense_groups[i];
      acc_results[group] = Acc::add_value(acc_results[group], values[i]);
    }
  }

  Array<T> results(groups_num, NoInitialization());
  for (const int64_t g : IndexRange(groups_num)) {
    results[g] = acc_results[g].finalize();
  }

  Array<T> outputs(domain_size, NoInitialization());
  threading::parallel_for(IndexRange(domain_size), 4096, [&](const IndexRange range) {
    for (const int64_t i : range) {
      outputs[i] = results[dense_groups[i]];
    }
  });
  return VArray<T>::from_container(std::move(outputs));
}

class FieldMinMaxInput final : public bke::GeometryFieldInput {
 private:
  GField input_;
  Field<int> group_index_;
  AttrDomain source_domain_;
  Operation operation_;

 public:
  FieldMinMaxInput(const AttrDomain source_domain,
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

      g_outputs = operation_ == Operation::Min ?
                      evaluate_min_max<T, Operation::Min>(values_varray, group_indices, domain_size) :
                      evaluate_min_max<T, Operation::Max>(values_varray, group_indices, domain_size);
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
  if (params.output_is_required("Min"_ustr)) {
    params.set_output<GField>("Min"_ustr,
                              GField::from_input<FieldMinMaxInput>(
                                  source_domain, input_field, group_index_field, Operation::Min));
  }
  if (params.output_is_required("Max"_ustr)) {
    params.set_output<GField>("Max"_ustr,
                              GField::from_input<FieldMinMaxInput>(
                                  source_domain, input_field, group_index_field, Operation::Max));
  }
}

static void node_rna(StructRNA *srna)
{
  static EnumPropertyItem items[] = {
      {CD_PROP_FLOAT, "FLOAT", ICON_NODE_SOCKET_FLOAT, "Float", "Floating-point value"},
      {CD_PROP_INT32, "INT", ICON_NODE_SOCKET_INT, "Integer", "32-bit integer"},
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

  geo_node_type_base(&ntype, "GeometryNodeFieldMinAndMax"_ustr);
  ntype.ui_name = "Field Min & Max";
  ntype.ui_description = "Calculate the minimum and maximum of a given field";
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

}  // namespace blender::nodes::node_geo_field_min_and_max_cc
