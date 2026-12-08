/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * What a confined script may set in a string on data (doc/angelo/script_confinement.rst, "Output paths in data";
 * the re-read of f9f24cc6ffd, round 3: the data decides, not the place).
 *
 * Every string a confined thread sets is tagged as the script's where it is set (`RNA_property_string_set`,
 * tagged.cc), and a writer that builds an output path from tagged data judges what it writes
 * (`BPY_angelo_guard_output_allowed`). So a path property is set as asked (relinking a texture, pointing a render at
 * a folder) and nothing is refused here. Any other string (a name, a view's suffix, a cache's name) a writer may
 * join into a path, so it may only lead down from where it is joined: never a `..` part, a leading separator, a
 * drive (`C:`) or a share (`\\server`). A `/` inside a name stays allowed: joined after a folder it can only go
 * down, and the write is judged anyway, its name being the script's.
 */

#include <map>

#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"
#include "BLI_utildefines.hh"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_intern.hh"

namespace blender::angelo_guard {

/**
 * RNA strings that name a place Angelo's own process reads, scans or fetches later, but whose type is no path
 * subtype, so `path_subtype` can't see them (doc/angelo/script_confinement.rst, "Strings that name a place"):
 *
 * - an address (`url`): any value a confined script gives is the network, refused; an asset library or extension
 *   repository is fetched from it later, unconfined;
 * - the file browser's folder, a byte string the browser lists later: judged as a path;
 * - an initial or replacement name passed to a writer's RNA function: judged like a property set.
 *
 * test_native_rna_path_parameters.py inventories path and address strings. The writer registry gtest
 * inventories function arguments that can supply declared name parts.
 */
struct PlaceString {
  const char *type;
  const char *function; /* nullptr: a property of `type`; else a parameter of that function. */
  const char *name;
  RNAPlace kind;
};
static constexpr PlaceString PLACE_STRINGS[] = {
    {"UserAssetLibrary", nullptr, "remote_url", RNAPlace::Network},
    {"UserExtensionRepo", nullptr, "remote_url", RNAPlace::Network},
    {"ProjectAssetLibraryCollection", "new", "remote_url", RNAPlace::Network},
    {"AssetLibraryCollection", "new", "remote_url", RNAPlace::Network},
    {"UserExtensionRepoCollection", "new", "remote_url", RNAPlace::Network},
    {"FileSelectParams", nullptr, "directory", RNAPlace::Folder},
    {"ID", "rename", "name", RNAPlace::NamePart},
    {"NodeCompositorFileOutputItems", "new", "name", RNAPlace::NamePart},
    {"StripElements", "append", "filename", RNAPlace::NamePart},
};

/** Match the actual property or parameter, including functions called on a refined type. */
RNAPlace rna_place_kind(PropertyRNA *prop)
{
  static const std::map<const PropertyRNA *, RNAPlace> kinds = [] {
    std::map<const PropertyRNA *, RNAPlace> found;
    for (const PlaceString &entry : PLACE_STRINGS) {
      StructRNA *type = RNA_struct_find(entry.type);
      if (type == nullptr) {
        continue; /* Not in this build (a disabled feature): nothing to judge. */
      }
      if (entry.function == nullptr) {
        if (PropertyRNA *property = RNA_struct_type_find_property(type, entry.name)) {
          found[property] = entry.kind;
        }
        continue;
      }
      FunctionRNA *function = RNA_struct_find_function(type, entry.function);
      if (function != nullptr) {
        if (PropertyRNA *parameter = RNA_function_find_parameter(nullptr, function, entry.name)) {
          found[parameter] = entry.kind;
        }
      }
    }
    return found;
  }();
  const auto kind = kinds.find(prop);
  return kind == kinds.end() ? RNAPlace::None : kind->second;
}

}  // namespace blender::angelo_guard

namespace blender {

using namespace angelo_guard;

const char *BPY_angelo_guard_output_path_refusal(const PointerRNA *ptr, PropertyRNA *prop, const char *value)
{
  /* No thread confined (an atomic load) first, the type tests next, the thread last: every string an RNA call is given
   * asks here (the Head 21 read's IC-1, Ruling 17). */
  if (!BLI_fileops_confine_possible() || ptr == nullptr || value == nullptr || value[0] == '\0') {
    return nullptr;
  }
  if (ptr->type != nullptr &&
      (RNA_struct_is_a(ptr->type, RNA_OperatorProperties) || RNA_struct_is_a(ptr->type, RNA_Operator) ||
       RNA_struct_is_a(ptr->type, RNA_GizmoProperties)))
  {
    return nullptr; /* An operator's own arguments: judged by what the operator does (an import reads them). */
  }
  if (ELEM(RNA_property_subtype(prop), PROP_FILEPATH, PROP_DIRPATH)) {
    return nullptr; /* A path: tagged as the script's; writers judge what they write from it. */
  }
  return angelo_writers::leaves_its_folder(value) && confined_now() ? WRITE : nullptr;
}

}  // namespace blender
