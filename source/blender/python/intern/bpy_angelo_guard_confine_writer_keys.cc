/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** Stable instance identities and value digests for data read by Angelo's writer gate. */

#include <bit>
#include <cstdint>
#include <cstring>
#include <optional>
#include <string>
#include <string_view>
#include <type_traits>
#include <variant>

#include "BLI_angelo_writers.hh"
#include "BLI_listbase.hh"
#include "BLI_span.hh"

#include "BKE_lib_id.hh"
#include "BKE_node_legacy_types.hh"
#include "BKE_node_runtime.hh" /* bNodeTree::node_by_id is defined inline there. */

#include "DNA_ID.h"
#include "DNA_image_types.h"
#include "DNA_dynamicpaint_types.h"
#include "DNA_fluid_types.h"
#include "DNA_modifier_types.h"
#include "DNA_movieclip_types.h"
#include "DNA_node_types.h"
#include "DNA_object_force_types.h"
#include "DNA_object_types.h"
#include "DNA_particle_types.h"
#include "DNA_pointcache_types.h"
#include "DNA_rigidbody_types.h"
#include "DNA_scene_types.h"
#include "DNA_sequence_types.h"

#include "RNA_access.hh"
#include "RNA_path.hh"
#include "RNA_prototypes.hh"
#include "RNA_types.hh"

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_sha256.hh"
#include "bpy_angelo_guard_confine_writer_restore.hh"

namespace blender::angelo_guard {
namespace {

std::string modifier_key(const ModifierData &modifier)
{
  return "modifier/" + std::to_string(modifier.persistent_uid);
}

std::string node_key(const bNode &node)
{
  return "node/" + std::to_string(node.identifier);
}

/* Match ownership only while deriving the key. Array addresses may be replaced by interface edits. */
std::string bake_key(const PointerRNA &ptr)
{
  const NodesModifierBake *bake = ptr.data_as<NodesModifierBake>();
  const auto contains_bake = [bake](const NodesModifierData &modifier) {
    return Span<NodesModifierBake>(modifier.bakes, modifier.bakes_num).contains_ptr(bake);
  };
  if (const auto parent = RNA_struct_search_closest_ancestor_by_type(&ptr, RNA_NodesModifier)) {
    const auto &modifier = *static_cast<const NodesModifierData *>(parent->data);
    if (contains_bake(modifier)) {
      return modifier_key(modifier.modifier) + "/bake/" + std::to_string(bake->id);
    }
  }
  for (const ModifierData &md : id_cast<Object *>(ptr.owner_id)->modifiers) {
    if (md.type == eModifierType_Nodes && contains_bake(reinterpret_cast<const NodesModifierData &>(md))) {
      return modifier_key(md) + "/bake/" + std::to_string(bake->id);
    }
  }
  return unidentified_writer_instance;
}

std::string surface_key(const DynamicPaintSurface &surface)
{
  return modifier_key(surface.canvas->pmd->modifier) + "/surface/" + surface.name;
}

/* Cache indices in filenames can be assigned by the first write. Use the position within its owning
 * cache list, which also identifies inactive PointCacheItem instances. */
std::optional<std::string> point_cache_key(const PointerRNA &ptr)
{
  const auto cache_slot = [&ptr](const ListBaseT<PointCache> &caches,
                                const PointCache *active) -> std::optional<int> {
    const int index = BLI_findindex(&caches, ptr.data);
    if (index >= 0 || ptr.data == active) {
      return index;
    }
    return std::nullopt;
  };
  if (ptr.owner_id->id_type() == ID_SCE) {
    const Scene *scene = id_cast<Scene *>(ptr.owner_id);
    if (scene->rigidbody_world && scene->rigidbody_world->shared) {
      const RigidBodyWorld_Shared &world = *scene->rigidbody_world->shared;
      if (const auto slot = cache_slot(world.ptcaches, world.pointcache)) {
        return "rigidbody_world/point_cache/" + std::to_string(*slot);
      }
    }
    return std::nullopt;
  }
  if (ptr.owner_id->id_type() != ID_OB) {
    return std::nullopt;
  }
  const Object *object = id_cast<Object *>(ptr.owner_id);
  for (const ModifierData &md : object->modifiers) {
    std::optional<int> slot;
    switch (md.type) {
      case eModifierType_Cloth: {
        const auto &cloth = reinterpret_cast<const ClothModifierData &>(md);
        slot = cache_slot(cloth.ptcaches, cloth.point_cache);
        break;
      }
      case eModifierType_ParticleSystem: {
        const auto &particle = reinterpret_cast<const ParticleSystemModifierData &>(md);
        if (particle.psys) {
          slot = cache_slot(particle.psys->ptcaches, particle.psys->pointcache);
        }
        break;
      }
      case eModifierType_Softbody:
        if (object->soft && object->soft->shared) {
          slot = cache_slot(object->soft->shared->ptcaches, object->soft->shared->pointcache);
        }
        break;
      case eModifierType_DynamicPaint: {
        const auto &paint = reinterpret_cast<const DynamicPaintModifierData &>(md);
        if (paint.canvas) {
          for (const DynamicPaintSurface &surface : paint.canvas->surfaces) {
            if (const auto index = cache_slot(surface.ptcaches, surface.pointcache)) {
              return surface_key(surface) + "/point_cache/" + std::to_string(*index);
            }
          }
        }
        break;
      }
      default:
        break;
    }
    if (slot) {
      return modifier_key(md) + "/point_cache/" + std::to_string(*slot);
    }
  }
  return std::nullopt;
}

std::optional<FileOutputWriterInstance> file_output_instance(const PointerRNA &ptr, const bNode &node)
{
  if (node.type_legacy != CMP_NODE_OUTPUT_FILE || !node.storage) {
    return std::nullopt;
  }
  const auto &storage = *static_cast<const NodeCompositorFileOutput *>(node.storage);
  if (ptr.data == &storage.format) {
    return FileOutputWriterInstance{&node, nullptr};
  }
  for (const NodeCompositorFileOutputItem &item : Span(storage.items, storage.items_count)) {
    if (ptr.data == &item || ptr.data == &item.format) {
      return FileOutputWriterInstance{&node, &item};
    }
  }
  return std::nullopt;
}

std::optional<FileOutputWriterInstance> file_output_subdata(const PointerRNA &ptr)
{
  if (const auto node = RNA_struct_search_closest_ancestor_by_type(&ptr, RNA_CompositorNodeOutputFile)) {
    const auto *data = static_cast<const bNode *>(node->data);
    if (const auto instance = file_output_instance(ptr, *data)) {
      return instance;
    }
  }
  for (const bNode &node : id_cast<bNodeTree *>(ptr.owner_id)->nodes) {
    if (const auto instance = file_output_instance(ptr, node)) {
      return instance;
    }
  }
  return std::nullopt;
}

/* StripProxy and StripElement have no RNA path callback. Form their paths below the owning strip. */
std::optional<std::string> strip_data_path(const PointerRNA &ptr, const ListBaseT<Strip> &strips)
{
  for (const Strip &strip : strips) {
    if (strip.data) {
      const Span<StripElem> elements(strip.data->stripdata, strip.data->stripdata_num);
      const StripElem *element = ptr.type == RNA_StripElement ? ptr.data_as<StripElem>() : nullptr;
      const bool is_element = element && elements.contains_ptr(element);
      if (is_element || ptr.data == strip.data->proxy) {
        const PointerRNA parent(ptr.owner_id, RNA_Strip, const_cast<Strip *>(&strip));
        if (auto path = RNA_path_from_ID_to_struct(&parent)) {
          *path += is_element ? ".elements[" + std::to_string(element - elements.data()) + "]" : ".proxy";
          return path;
        }
      }
    }
    if (auto path = strip_data_path(ptr, strip.seqbase)) {
      return path;
    }
  }
  return std::nullopt;
}

}  // namespace

static WriterValueDigest scalar_digest(const uint64_t value)
{
  WriterValueDigest digest{};
  /* Scalar values and ID session UIDs fit in the record without hash collisions. */
  std::memcpy(digest.data(), &value, sizeof(value));
  return digest;
}

static WriterValueDigest string_digest(const std::string_view value)
{
  WriterValueDigest digest{};
  sha256(value.data(), value.size(), digest.data());
  return digest;
}

static std::optional<WriterValueDigest> pointer_digest(const PointerRNA &value)
{
  if (value.data == nullptr) {
    return scalar_digest(0);
  }
  if (!RNA_struct_is_ID(value.type)) {
    return std::nullopt;
  }
  return scalar_digest(value.data_as<ID>()->session_uid);
}

std::optional<WriterValueDigest> writer_requested_value(const angelo_writers::PropertyValue &requested)
{
  return std::visit(
      [](const auto value) -> std::optional<WriterValueDigest> {
        using Value = std::remove_cv_t<decltype(value)>;
        if constexpr (std::is_same_v<Value, std::string_view>) {
          return string_digest(value);
        }
        else if constexpr (std::is_same_v<Value, const PointerRNA *>) {
          return pointer_digest(*value);
        }
        else if constexpr (std::is_same_v<Value, float>) {
          return scalar_digest(std::bit_cast<uint32_t>(value));
        }
        else {
          return scalar_digest(uint64_t(value));
        }
      },
      requested.value);
}

std::optional<WriterValueDigest> writer_property_value(PointerRNA &ptr, PropertyRNA *prop)
{
  if (prop == nullptr || RNA_property_array_check(prop)) {
    return std::nullopt;
  }
  switch (RNA_property_type(prop)) {
    case PROP_STRING:
      return string_digest(RNA_property_string_get(&ptr, prop));
    case PROP_BOOLEAN:
      return scalar_digest(RNA_property_boolean_get(&ptr, prop));
    case PROP_INT:
      return scalar_digest(uint64_t(RNA_property_int_get(&ptr, prop)));
    case PROP_FLOAT:
      return scalar_digest(std::bit_cast<uint32_t>(RNA_property_float_get(&ptr, prop)));
    case PROP_ENUM:
      return scalar_digest(uint64_t(RNA_property_enum_get(&ptr, prop)));
    case PROP_POINTER:
      return pointer_digest(RNA_property_pointer_get_never_create(&ptr, prop));
    default:
      return std::nullopt;
  }
}

std::string writer_instance_key(const PointerRNA &ptr)
{
  if (ptr.data == ptr.owner_id) {
    return {};
  }
  if (RNA_struct_is_a(ptr.type, RNA_Modifier)) {
    return modifier_key(*ptr.data_as<ModifierData>());
  }
  if (ptr.type == RNA_NodesModifierBake && ptr.owner_id->id_type() == ID_OB) {
    return bake_key(ptr);
  }
  if (ptr.type == RNA_FluidDomainSettings) {
    const auto *modifier = ptr.data_as<FluidDomainSettings>()->fmd;
    return modifier ? modifier_key(modifier->modifier) + "/domain" : unidentified_writer_instance;
  }
  if (ptr.type == RNA_DynamicPaintSurface) {
    const auto &surface = *ptr.data_as<DynamicPaintSurface>();
    return surface.canvas && surface.canvas->pmd ? surface_key(surface) : unidentified_writer_instance;
  }
  if (RNA_struct_is_a(ptr.type, RNA_Node)) {
    return node_key(*ptr.data_as<bNode>());
  }
  if ((ptr.type == RNA_NodeCompositorFileOutputItem || ptr.type == RNA_ImageFormatSettings) &&
      ptr.owner_id->id_type() == ID_NT)
  {
    if (const auto instance = file_output_subdata(ptr)) {
      if (instance->item) {
        const NodeCompositorFileOutputItem &item = *instance->item;
        return node_key(*instance->node) + "/item/" + std::to_string(item.identifier) +
               (ptr.type == RNA_ImageFormatSettings ? "/format" : "");
      }
      return node_key(*instance->node) + "/format";
    }
    return unidentified_writer_instance;
  }
  if (ptr.type == RNA_PointCache || ptr.type == RNA_PointCacheItem) {
    return point_cache_key(ptr).value_or(unidentified_writer_instance);
  }
  if (ptr.type == RNA_TimelineMarker && ptr.owner_id->id_type() == ID_SCE) {
    const Scene &scene = *id_cast<Scene *>(ptr.owner_id);
    const int index = BLI_findindex(&scene.markers, ptr.data);
    return index >= 0 ? "marker/" + std::to_string(index) : unidentified_writer_instance;
  }
  if (ptr.type == RNA_UDIMTile) {
    return "tile/" + std::to_string(ptr.data_as<ImageTile>()->tile_number);
  }
  if (ptr.type == RNA_MovieClipProxy) {
    return "rna/proxy"; /* The clip has one embedded proxy. */
  }
  if ((ptr.type == RNA_StripProxy || ptr.type == RNA_StripElement) && ptr.owner_id->id_type() == ID_SCE) {
    const Scene *scene = id_cast<Scene *>(ptr.owner_id);
    if (scene->ed) {
      if (auto path = strip_data_path(ptr, scene->ed->seqbase)) {
        return "rna/" + *path;
      }
    }
    return unidentified_writer_instance;
  }
  if (const auto path = RNA_path_from_ID_to_struct(&ptr)) {
    return "rna/" + *path;
  }
  return unidentified_writer_instance;
}

std::optional<FileOutputWriterInstance> writer_file_output_instance(const PointerRNA &ptr)
{
  if (ptr.owner_id->id_type() != ID_NT) {
    return std::nullopt;
  }
  if (RNA_struct_is_a(ptr.type, RNA_Node)) {
    const bNode *node = ptr.data_as<bNode>();
    if (node->type_legacy == CMP_NODE_OUTPUT_FILE && node->storage) {
      return FileOutputWriterInstance{node, nullptr};
    }
  }
  if (ptr.type == RNA_NodeCompositorFileOutputItem || ptr.type == RNA_ImageFormatSettings) {
    return file_output_subdata(ptr);
  }
  return std::nullopt;
}

bool writer_instance_still_owned(const PointerRNA &ptr)
{
  if (!ptr.owner_id || !ptr) {
    return false;
  }
  const ID &owner = *ptr.owner_id;
  if (owner.session_uid == MAIN_ID_SESSION_UID_UNSET ||
      (owner.tag & (ID_TAG_COPIED_ON_EVAL | ID_TAG_NOT_ALLOCATED | ID_TAG_TEMP_MAIN)) ||
      ((owner.tag & ID_TAG_NO_MAIN) && !(owner.flag & ID_FLAG_EMBEDDED_DATA)))
  {
    return false;
  }
  /* These keys identify the instance by a field on the data itself. Check the owner's current
   * collection as well, in case Blender transferred the still-allocated data to another owner. */
  if (RNA_struct_is_a(ptr.type, RNA_Modifier)) {
    if (owner.id_type() != ID_OB) {
      return false;
    }
    const Object &object = *id_cast<const Object *>(&owner);
    if (ptr.type == RNA_MultiresModifier && !object.data) {
      return false;
    }
    return BLI_findindex(&object.modifiers, ptr.data) >= 0;
  }
  if (RNA_struct_is_a(ptr.type, RNA_Node)) {
    return owner.id_type() == ID_NT &&
           id_cast<const bNodeTree *>(&owner)->node_by_id(ptr.data_as<bNode>()->identifier) == ptr.data;
  }
  if (ptr.type == RNA_UDIMTile) {
    return owner.id_type() == ID_IM &&
           BLI_findindex(&id_cast<const Image *>(&owner)->tiles, ptr.data) >= 0;
  }
  if (ptr.type == RNA_SceneRenderView) {
    return owner.id_type() == ID_SCE &&
           BLI_findindex(&id_cast<const Scene *>(&owner)->r.views, ptr.data) >= 0;
  }
  if (ptr.type == RNA_MovieClipProxy) {
    return owner.id_type() == ID_MC && &id_cast<const MovieClip *>(&owner)->proxy == ptr.data;
  }
  return true;
}

}  // namespace blender::angelo_guard
