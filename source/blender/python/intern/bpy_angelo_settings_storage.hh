/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <algorithm>
#include <cstring>
#include <memory>
#include <optional>

#include "BLI_memory_utils.hh"
#include "BLI_utildefines.hh"

#include "BKE_colortools.hh"
#include "BKE_idprop.hh"
#include "BKE_idtype.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_query.hh"
#include "BLO_read_write.hh"
#include "DNA_genfile.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "../../blenloader/intern/writefile.hh"
#include "../../blenloader/intern/writefile_compression.hh"
#include "../../blenloader_core/BLO_core_bhead.hh"

#include "bpy_angelo_settings_write_backs.hh"

namespace blender::angelo::settings_storage {

struct Block {
  int type;
  int64_t count;
  const void *address;
  Array<char> bytes;
};

/** Receive one ID's DNA writes in memory. A null WriteData buffer delivers each header and
 * payload separately. Reuse the regular ID writer, including its typed/raw arrays, embedded IDs
 * and owned list items. This sink never starts a save, follows an ID link, or opens a file. */
class StorageSink final : public WriteWrap {
  MemFileWriteBudget &budget_;
  std::optional<BHead> header_;

 public:
  Vector<Block> blocks;

  explicit StorageSink(MemFileWriteBudget &budget) : budget_(budget) {}
  bool open(const char * /*filepath*/) override { return false; }
  bool close() override { return !header_.has_value(); }

  bool write(const void *buffer, const size_t size) override
  {
    if (header_) {
      if (size != size_t(header_->len) || !budget_.charge(size) ||
          !budget_.charge(sizeof(Block) * 2))
      {
        return false;
      }
      blocks.append({header_->SDNAnr,
                     header_->nr,
                     header_->old,
                     Array<char>(Span(static_cast<const char *>(buffer), int64_t(size)))});
      header_.reset();
      return true;
    }
    if (size == sizeof(LargeBHead8)) {
      LargeBHead8 head;
      std::memcpy(&head, buffer, size);
      header_ = BHead{head.code, head.SDNAnr, reinterpret_cast<const void *>(head.old), head.len, head.nr};
    }
    else if (size == sizeof(SmallBHead8)) {
      SmallBHead8 head;
      std::memcpy(&head, buffer, size);
      header_ = BHead{head.code, head.SDNAnr, reinterpret_cast<const void *>(head.old), head.len, head.nr};
    }
    else if (size == sizeof(BHead4)) {
      BHead4 head;
      std::memcpy(&head, buffer, size);
      header_ = BHead{head.code, head.SDNAnr, reinterpret_cast<const void *>(uintptr_t(head.old)), head.len, head.nr};
    }
    return header_ && header_->len > 0 && header_->nr > 0 && header_->old;
  }
};

static void write_scene_settings(BlendWriter &writer, const Scene &scene, const bool include_frame)
{
  /* Match the independent stage scene's settings projection. Its collection, tool settings,
   * view layers and timeline markers have separate commit owners. Addresses are used only to
   * associate the stored records, never as digest input. The Scene's two object links are
   * compared by the executor's binding because undeclared objects cannot enter the stage. */
  RenderData render = dna::shallow_copy(scene.r);
  render.layers.clear_no_delete();
  render.bake.cage_object = nullptr;
  /* DNA structs delete copy assignment; clear the copied curve so its addresses never reach the digest. */
  std::memset(&render.mblur_shutter_curve, 0, sizeof(render.mblur_shutter_curve));
  if (!include_frame) {
    render.cfra = 0;
    render.subframe = 0;
  }
  writer.write_struct(&render);
  writer.write_struct_list(&render.views);
  BKE_curvemapping_blend_write(&writer, &scene.r.mblur_shutter_curve);
  for (const ColorManagedViewSettings *view : {&scene.view_settings,
                                              &scene.r.im_format.view_settings,
                                              &scene.r.bake.im_format.view_settings})
  {
    if (view->curve_mapping) {
      BKE_curvemapping_blend_write(&writer, view->curve_mapping);
    }
  }
  writer.write_struct(&scene.view_settings);
  writer.write_struct(&scene.display_settings);
  writer.write_struct(&scene.sequencer_colorspace_settings);
  writer.write_struct(&scene.safe_areas);
  writer.write_struct(&scene.audio);
  writer.write_struct(&scene.unit);
  writer.write_struct(&scene.physics_settings);
  writer.write_struct(&scene.eevee);
  writer.write_struct(&scene.grease_pencil_settings);
  writer.write_struct(&scene.hydra);
  /* The individual scalars alongside owned settings in Scene. */
  writer.write_raw(sizeof(scene.flag), &scene.flag);
  writer.write_raw(sizeof(scene.playback_loop_mode), &scene.playback_loop_mode);
  writer.write_raw(sizeof(scene.simulation_frame_start), &scene.simulation_frame_start);
  writer.write_raw(sizeof(scene.simulation_frame_end), &scene.simulation_frame_end);
}

static bool has_external_mesh_storage(const ID &id)
{
  if (id.id_type() != ID_ME) {
    return false;
  }
  const Mesh &mesh = reinterpret_cast<const Mesh &>(id);
  /* A mesh with external Multires backing would enter CustomData_external_write in a regular
   * file writer. The fingerprint must perform no I/O, even for an unusual input .blend. */
  return mesh.vert_data.external || mesh.edge_data.external || mesh.face_data.external ||
         mesh.corner_data.external;
}

static bool supported_owner(const ID_Type type)
{
  switch (type) { /* More owners than ELEM takes. */
    case ID_SCE:
    case ID_OB:
    case ID_MA:
    case ID_WO:
    case ID_ME:
    case ID_CU_LEGACY:
    case ID_MB:
    case ID_GP:
    case ID_CV:
    case ID_PT:
    case ID_VO:
    case ID_LT:
    case ID_AR:
    case ID_CA:
    case ID_LA:
    case ID_LP:
    case ID_SPK:
      return true;
    default:
      return false;
  }
}

static bool property_storage_fits(ID &owner, MemFileWriteBudget &budget)
{
  /* The blend writer truncates deeply nested IDProperties. Refuse such a digest instead
   * of treating a shortened serialization as evidence about the complete owner's state. */
  BKE_library_foreach_ID_link_bounded(
      &owner,
      [](LibraryIDLinkCallbackData * /*link*/) { return IDWALK_RET_NOP; },
      [&](const int depth, const int64_t items) {
        if (depth > 16) {  /* The same depth admitted by the exact stage inventory. */
          budget.failed = true;
          return false;
        }
        return budget.charge_product(size_t(items), sizeof(IDProperty));
      });
  return !budget.failed;
}

/** Canonicalise addresses using the writer's block order and the caller's ID correspondence.
 * RNA wrappers and native addresses may change when a retained scene is loaded. */
template<typename Hasher> class StoredBlocks {
  const dna::pointers::PointersInDNA &pointers_;
  const Map<const void *, uint64_t> &encoded_;
  Map<const void *, uint64_t> owned_;
  Map<const void *, uint64_t> ids_;
  Vector<uintptr_t> id_slots_;

  void hash_pointer(Hasher &hasher, const char *bytes) const
  {
    const void *address;
    std::memcpy(&address, bytes, sizeof(address));
    if (const uint64_t *owned = owned_.lookup_ptr(address)) {
      hasher.update_pod(uint8_t(1));
      hasher.update_pod(*owned);
    }
    else if (const uint64_t *id = ids_.lookup_ptr(address)) {
      hasher.update_pod(uint8_t(2));
      hasher.update_pod(*id);
    }
    else {
      /* The file reader clears pointers for which the writer emitted no data. */
      hasher.update_pod(uint8_t(0));
    }
  }

  void hash_typed(Hasher &hasher, const Block &block) const
  {
    const auto &layout = pointers_.get_for_struct(block.type);
    if (layout.pointers.is_empty()) {
      hasher.update(block.bytes.data(), size_t(block.bytes.size()));
      return;
    }
    for (const int64_t index : IndexRange(block.count)) {
      const char *bytes = block.bytes.data() + index * layout.size_in_bytes;
      int64_t offset = 0;
      for (const auto &pointer : layout.pointers) {
        hasher.update(bytes + offset, size_t(pointer.offset - offset));
        hash_pointer(hasher, bytes + pointer.offset);
        offset = pointer.offset + sizeof(void *);
      }
      hasher.update(bytes + offset, size_t(layout.size_in_bytes - offset));
    }
  }

  void hash_raw(Hasher &hasher, const Block &block, const void *original_address) const
  {
    /* Pointer arrays (material slots, for example) are written as raw blocks. Use the actual
     * BKE ID edge's location. Looking for address-shaped values would also rewrite numeric data. */
    const uintptr_t start = reinterpret_cast<uintptr_t>(original_address);
    const auto first = std::lower_bound(id_slots_.begin(), id_slots_.end(), start);
    size_t offset = 0;
    for (auto slot = first; slot != id_slots_.end() && *slot - start < size_t(block.bytes.size()); slot++) {
      const size_t position = *slot - start;
      if (position < offset || position + sizeof(void *) > size_t(block.bytes.size())) {
        continue;
      }
      hasher.update(block.bytes.data() + offset, position - offset);
      hash_pointer(hasher, block.bytes.data() + position);
      offset = position + sizeof(void *);
    }
    hasher.update(block.bytes.data() + offset, size_t(block.bytes.size()) - offset);
  }

 public:
  StoredBlocks(const dna::pointers::PointersInDNA &pointers, const WriteData &data)
      : pointers_(pointers), encoded_(data.stable_address_ids.pointer_map)
  {
  }

  void add_id_links(ID &owner, const Map<uint32_t, uint64_t> &identity)
  {
    BKE_library_foreach_ID_link(
        nullptr, &owner,
        [&](LibraryIDLinkCallbackData *link) {
          id_slots_.append(reinterpret_cast<uintptr_t>(link->id_pointer));
          if (const ID *target = *link->id_pointer) {
            const uint64_t address = encoded_.lookup_default(target, 0);
            if (address) {
              ids_.add_overwrite(reinterpret_cast<const void *>(address),
                                 identity.lookup_default(target->session_uid, target->session_uid));
            }
          }
          return IDWALK_RET_NOP;
        },
        nullptr, IDWALK_READONLY | IDWALK_INCLUDE_UI);
    std::sort(id_slots_.begin(), id_slots_.end());
  }

  bool hash(Hasher &hasher, const SDNA &dna, const Span<Block> blocks)
  {
    if (blocks.is_empty()) {
      return false;
    }
    Map<const void *, const void *> by_address;
    for (const auto &pair : encoded_.items()) {
      by_address.add(reinterpret_cast<const void *>(pair.value), pair.key);
    }
    for (const int64_t index : blocks.index_range()) {
      if (!owned_.add(blocks[index].address, uint64_t(index))) {
        return false;
      }
    }
    for (const Block &block : blocks) {
      hasher.update_pod(block.type);
      hasher.update_pod(block.count);
      hasher.update_pod(block.bytes.size());
      if (block.type == SDNA_RAW_DATA_STRUCT_INDEX) {
        hash_raw(hasher, block, by_address.lookup_default(block.address, nullptr));
      }
      else if (block.type > 0 && block.type < dna.structs.size() && block.count > 0 &&
               block.bytes.size() % block.count == 0 &&
               block.bytes.size() / block.count == DNA_struct_size(&dna, block.type))
      {
        hash_typed(hasher, block);
      }
      else {
        return false;
      }
    }
    return true;
  }
};

template<typename Hasher>
static bool digest(Hasher &hasher,
                   ID &owner,
                   const Map<uint32_t, uint64_t> &identity,
                   const Span<std::string> private_keys,
                   const bool include_frame,
                   MemFileWriteBudget &budget)
{
  const IDTypeInfo *info = BKE_idtype_get_info_from_id(&owner);
  if (!supported_owner(owner.id_type()) || !info || !info->blend_write || has_external_mesh_storage(owner) ||
      !budget.charge(info->struct_size) || !property_storage_fits(owner, budget))
  {
    return false;
  }
  static const SDNA *dna = DNA_sdna_current_get();
  /* Object and data owners are digested through a copy without caches, then without the
   * evaluation write-backs. The Scene keeps its own settings projection. */
  ID *temporary = nullptr;
  if (owner.id_type() != ID_SCE) {
    temporary = BKE_id_copy_ex(nullptr, &owner, nullptr, digest_copy_flags);
    if (!temporary) {
      return false;
    }
    clear_write_backs(*temporary);
    absolute_paths(*temporary, owner);
  }
  BLI_SCOPED_DEFER([&]() {
    if (temporary) {
      BKE_id_free_ex(nullptr,
                     temporary,
                     LIB_ID_FREE_NO_MAIN | LIB_ID_FREE_NO_USER_REFCOUNT |
                         LIB_ID_FREE_NO_DEG_TAG | LIB_ID_FREE_NO_UI_USER,
                     false);
    }
  });
  ID &source = temporary ? *temporary : owner;
  /* A link from the copy to itself (a constraint targeting its own Object, an embedded tree's
   * owner) names the owner's identity. */
  Map<uint32_t, uint64_t> links = identity;
  if (temporary) {
    links.add_overwrite(temporary->session_uid,
                        identity.lookup_default(owner.session_uid, owner.session_uid));
  }
  StorageSink sink(budget);
  WriteData data{};
  data.sdna = dna;
  data.ww = &sink;
  data.mem.budget = &budget;
  data.is_writing_id = true;
  data.stable_address_ids.bounded_sdna_pointers = std::make_unique<dna::pointers::PointersInDNA>(*dna);
  BlendWriter writer{&data};
  BLO_Write_IDBuffer buffer{source, false, false};
  ID &copy = *buffer.get();
  std::memset(copy.name + 2, 0, sizeof(copy.name) - 2);
  copy.asset_data = nullptr;
  copy.library_weak_reference = nullptr;
  copy.override_library = nullptr;
  copy.lib = nullptr;
  copy.session_uid = 0;
  if (copy.properties && !private_keys.is_empty()) {
    copy.properties = IDP_CopyProperty_ex(copy.properties, LIB_ID_CREATE_NO_USER_REFCOUNT);
    for (const std::string &key : private_keys) {
      if (IDProperty *property = IDP_GetPropertyFromGroup(copy.properties, key)) {
        IDP_RemoveFromGroup(copy.properties, property);
        IDP_FreeProperty_ex(property, false);
      }
    }
    if (copy.properties->len == 0) {
      IDP_FreeProperty_ex(copy.properties, false);
      copy.properties = nullptr;
    }
  }
  BLI_SCOPED_DEFER([&]() {
    if (copy.properties && copy.properties != source.properties) {
      IDP_FreeProperty_ex(copy.properties, false);
    }
  });
  if (owner.id_type() == ID_SCE) {
    absolute_scene_paths(reinterpret_cast<Scene &>(copy), owner);
    write_scene_settings(writer, reinterpret_cast<Scene &>(copy), include_frame);
    if (copy.properties) {
      IDP_BlendWrite(&writer, copy.properties);
    }
    if (include_frame && copy.system_properties) {
      IDP_BlendWrite(&writer, copy.system_properties);
    }
  }
  else {
    info->blend_write(&writer, &copy, &source);
  }
  if (data.validation_data.critical_error || budget.failed || !sink.close()) {
    return false;
  }
  StoredBlocks<Hasher> stored(*data.stable_address_ids.bounded_sdna_pointers, data);
  stored.add_id_links(source, links);
  return stored.hash(hasher, *dna, sink.blocks);
}

}  // namespace blender::angelo::settings_storage
