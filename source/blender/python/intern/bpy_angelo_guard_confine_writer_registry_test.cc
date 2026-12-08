/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <initializer_list>
#include <iterator>
#include <map>
#include <optional>
#include <regex>
#include <string>
#include <string_view>
#include <type_traits>
#include <utility>
#include <vector>

#include "BLI_angelo_writers.hh"
#include "BLI_listbase_iterator.hh"
#include "BLI_utildefines.hh"

#include "RNA_access.hh"
#include "intern/rna_internal_types.hh"

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_writer_history_test.hh"

namespace blender::angelo_guard::tests {
namespace {

using namespace angelo_writers;

/* InputKind declarations can only take a registry entry, including the loops and unpack dispatch. */
static_assert(!std::is_constructible_v<Input, InputKind, void *, void *, const char *, const char *>);
static_assert(std::size(property_names) == size_t(Property::Count));

/** A declared input whose RNA property this build compiles out, under makesrna's own condition: nothing can set it
 * here, and every build with the feature still checks it. */
static bool compiled_out(const Property property)
{
#ifndef WITH_FFMPEG
  if (property == Property::FFmpegSettings_format) {
    return true;
  }
#endif
  UNUSED_VARS(property);
  return false;
}

TEST_F(ConfinementWriterRegistryTest, EveryDeclarationCanRecordItsScalarValue)
{
  for (int i = int(Property::UnknownPath) + 1; i < int(Property::Count); i++) {
    const Property property = Property(i);
    if (compiled_out(property)) {
      continue;
    }
    const auto [type, name] = property_name(property);
    SCOPED_TRACE(std::string(type) + "." + name);
    EXPECT_EQ(writer_property_for_set(type, name), property);
    StructRNA *srna = RNA_struct_find(type);
    ASSERT_NE(srna, nullptr);
    PropertyRNA *prop = RNA_struct_type_find_property(srna, name);
    ASSERT_NE(prop, nullptr);
    EXPECT_FALSE(RNA_property_array_check(prop));
    EXPECT_TRUE(ELEM(RNA_property_type(prop), PROP_BOOLEAN, PROP_INT, PROP_FLOAT, PROP_ENUM, PROP_STRING, PROP_POINTER));
  }
  EXPECT_EQ(writer_property_for_set("MeshVertex", "co"), Property::None);
  EXPECT_EQ(writer_property_for_set("Image", "filepath_raw"), Property::Image_filepath);
  EXPECT_EQ(writer_property_for_set("SceneRenderView", "camera_suffix"), Property::SceneRenderView_file_suffix);
  for (const Property property : {Property::PointCache_filepath,
                                  Property::PointCache_name,
                                  Property::PointCache_index,
                                  Property::PointCache_use_disk_cache,
                                  Property::PointCache_use_external,
                                  Property::PointCache_use_library_path})
  {
    EXPECT_EQ(writer_property_for_set("PointCacheItem", property_name(property).prop), property);
  }
}

static Property declared_name_part(StructRNA *type, const char *name)
{
  for (; type; type = RNA_struct_base(type)) {
    const Property property = writer_property_for_set(RNA_struct_identifier(type), name);
    if (std::find(std::begin(name_part_properties), std::end(name_part_properties), property) !=
        std::end(name_part_properties))
    {
      return property;
    }
  }
  return Property::None;
}

TEST_F(ConfinementWriterRegistryTest, FunctionStringsSupplyingDeclaredNamePartsAreJudged)
{
  int judged = 0;
  for (const auto &type : RNA_blender_rna_get().structs) {
    const std::string_view receiver = RNA_struct_identifier(type.get());
    for (const auto &function : RNA_struct_type_functions(type.get())) {
      FunctionRNA *func = function.get();
      if (!RNA_function_defined(func)) {
        continue;
      }
      const std::string_view method = RNA_function_identifier(func);
      const auto &params = *RNA_function_defined_parameters(func);
      for (PropertyRNA &param : params) {
        if (RNA_property_type(&param) != PROP_STRING || (RNA_parameter_flag(&param) & PARM_OUTPUT)) {
          continue;
        }
        const char *name = RNA_property_identifier(&param);
        const Property on_receiver = declared_name_part(type.get(), name);
        Property on_result = Property::None;
        for (PropertyRNA &result : params) {
          if (RNA_property_type(&result) == PROP_POINTER && (RNA_parameter_flag(&result) & PARM_OUTPUT)) {
            PointerRNA unused;
            on_result = declared_name_part(RNA_property_pointer_type(&unused, &result), name);
            if (on_result != Property::None) {
              break;
            }
          }
        }
        const auto gate_kind = rna_place_kind(&param);
        if (on_receiver == Property::None && on_result == Property::None) {
          EXPECT_NE(gate_kind, RNAPlace::NamePart) << receiver << '.' << method << ": " << name;
          continue;
        }
        /* BlendData collection constructors make a new ID whose maker is recorded. The GN baker
         * escapes modifier names, and strip constructors name the strip label, not its proxy files.
         * Object.shape_key_add names the key block, not the receiving ID. */
        if ((on_result == Property::ID_name && receiver.starts_with("BlendData") && method == "new") ||
            (on_result == Property::Modifier_name && receiver == "ObjectModifiers" && method == "new") ||
            (on_result == Property::Strip_name && (receiver == "StripsTopLevel" || receiver == "StripsMeta") &&
             method.starts_with("new_")) ||
            (on_receiver == Property::ID_name && receiver == "Object" && method == "shape_key_add"))
        {
          continue;
        }
        EXPECT_EQ(gate_kind, RNAPlace::NamePart) << receiver << '.' << method << ": " << name;
        judged += gate_kind == RNAPlace::NamePart;
      }
    }
  }
  EXPECT_GT(judged, 0) << "The inventory must discover the guarded RNA functions";
}

struct Storage {
  std::string field;
  uint64_t mask = UINT64_MAX;
};

/* Read makesrna's emitted field and bit mask. The runtime RNA descriptor only exposes raw offsets for
 * certain bulk-access types, so it cannot detect string aliases such as filepath_raw. */
class GeneratedStorage {
  std::map<std::string, std::string> sources_;

 public:
  std::optional<Storage> read(const char *type, const char *name, PropertyRNA *prop)
  {
    const auto role = RNA_property_array_check(prop) ? RNAReadCallbackRole::GET_ARRAY :
                                                     RNAReadCallbackRole::GET;
    const auto source = RNA_property_read_callback_source(prop, role);
    if (source.origin == RNAReadCallbackOrigin::MANUAL && source.source_file && source.source_identifier) {
      /* Map verified direct getters to their field. Names alone cannot identify which fields
       * different manual callbacks read, especially callbacks that join or route to other data. */
      static const std::map<std::string_view, std::string_view> manual_field = {
          {"rna_ID_name_get", "ID.name"},
          {"rna_Text_filepath_get", "Text.filepath"},
      };
      const auto field = manual_field.find(source.source_identifier);
      return Storage{field != manual_field.end() ? std::string(field->second) :
                                                   std::string("callback:") + source.source_file + ':' +
                                                       source.source_identifier};
    }
    if (source.origin != RNAReadCallbackOrigin::GENERATED_DNA || source.source_file == nullptr) {
      return std::nullopt;
    }
    const auto [file, inserted] = sources_.try_emplace(source.source_file);
    if (inserted) {
      const auto source_name = std::filesystem::path(source.source_file).stem().string();
      std::ifstream input(std::filesystem::path(ANGELO_RNA_GENERATED_DIR) / (source_name + "_gen.cc"));
      EXPECT_TRUE(input.good()) << source_name;
      file->second.assign(std::istreambuf_iterator<char>(input), {});
    }
    const std::string &text = file->second;
    const size_t getter = text.find(std::string(" ") + type + "_" + name + "_get(PointerRNA *ptr");
    if (getter == std::string::npos) {
      return std::nullopt;
    }
    const size_t end = text.find("\n}\n", getter);
    const std::string body = text.substr(getter, end - getter);
    static const std::regex dna_type(R"((\w+) \*data = )");
    static const std::regex dna_field(R"(data->(\w+(?:(?:\.|->)\w+)*(?:\[[0-9]+\])?))");
    static const std::regex bit_mask(R"(uint64_t\(data->[^)]+\) & (-?\d+))");
    std::smatch data, field, mask;
    if (!std::regex_search(body, data, dna_type) || !std::regex_search(body, field, dna_field)) {
      return std::nullopt;
    }
    return Storage{data[1].str() + "." + field[1].str(),
                   std::regex_search(body, mask, bit_mask) ? uint64_t(std::stoll(mask[1])) : UINT64_MAX};
  }
};

TEST_F(ConfinementWriterRegistryTest, GeneratedStorageFindsTheKnownStringAliases)
{
  GeneratedStorage storage;
  for (const auto &[property, alias] : {std::pair(Property::Image_filepath, "filepath_raw"),
                                       std::pair(Property::SceneRenderView_file_suffix, "camera_suffix")})
  {
    const auto [type, name] = property_name(property);
    StructRNA *srna = RNA_struct_find(type);
    ASSERT_NE(srna, nullptr);
    const auto field = storage.read(type, name, RNA_struct_type_find_property(srna, name));
    const auto duplicate = storage.read(type, alias, RNA_struct_type_find_property(srna, alias));
    ASSERT_TRUE(field);
    ASSERT_TRUE(duplicate);
    EXPECT_EQ(field->field, duplicate->field);
  }
}

TEST_F(ConfinementWriterRegistryTest, WritableAliasesOfDeclaredStorageAreRegisteredAcrossStructs)
{
  struct DeclaredField {
    Property property;
    uint64_t mask;
  };
  GeneratedStorage storage;
  std::map<std::string, std::vector<DeclaredField>> declarations;
  for (int i = int(Property::UnknownPath) + 1; i < int(Property::Count); i++) {
    const Property property = Property(i);
    if (compiled_out(property)) {
      continue;
    }
    const auto [type, name] = property_name(property);
    SCOPED_TRACE(std::string(type) + "." + name);
    StructRNA *srna = RNA_struct_find(type);
    ASSERT_NE(srna, nullptr);
    PropertyRNA *prop = RNA_struct_type_find_property(srna, name);
    ASSERT_NE(prop, nullptr);
    const auto field = storage.read(type, name, prop);
    ASSERT_TRUE(field) << "Add storage evidence for this writer input";
    declarations[field->field].push_back({property, field->mask});
  }
  int cross_struct_aliases = 0;
  for (const auto &srna : RNA_blender_rna_get().structs) {
    const char *type = RNA_struct_identifier(srna.get());
    for (PropertyRNA &prop : *RNA_struct_type_properties(srna.get())) {
      if (!(RNA_property_flag(&prop) & PROP_EDITABLE) ||
          !ELEM(RNA_property_type(&prop), PROP_BOOLEAN, PROP_INT, PROP_FLOAT, PROP_ENUM, PROP_STRING, PROP_POINTER))
      {
        continue;
      }
      const char *name = RNA_property_identifier(&prop);
      const auto field = storage.read(type, name, &prop);
      if (!field) {
        continue;
      }
      const auto peers = declarations.find(field->field);
      if (peers == declarations.end()) {
        continue;
      }
      for (const DeclaredField &peer : peers->second) {
        if ((field->mask & peer.mask) == 0) {
          continue;
        }
        const auto [declared_type, declared_name] = property_name(peer.property);
        cross_struct_aliases += std::string_view(type) != declared_type;
        EXPECT_EQ(writer_property_for_set(type, name), peer.property)
            << type << '.' << name << " shares " << field->field << " with " << declared_type << '.' << declared_name;
      }
    }
  }
  EXPECT_GT(cross_struct_aliases, 0) << "The audit must see the PointCache aliases on the other RNA struct";
}

}  // namespace
}  // namespace blender::angelo_guard::tests
