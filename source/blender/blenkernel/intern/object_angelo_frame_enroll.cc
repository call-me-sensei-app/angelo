/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Angelo: a panels modifier's frame across modifier lifetime (doc/angelo/detail_kit.rst, "Native frame").
 * Enrollment gives a panels modifier its object's world axes, as Add does: a copy onto another object (placed by
 * the caller from its scene), and a tagged group assigned to a modifier (placed here when the world matrix needs no
 * evaluation, otherwise left pending for whoever has a scene). Removal and group replacement end a modifier's
 * entry, so a later modifier that Blender gives the same uid starts afresh instead of inheriting it.
 */

#include <cstring>
#include <optional>
#include <tuple>

#include "BLI_listbase.hh"
#include "BLI_string_ref.hh"
#include "BLI_vector.hh"

#include "MEM_guardedalloc.h"

#include "BKE_attribute.hh"
#include "BKE_node_runtime.hh"
#include "BKE_object.hh"
#include "BKE_object_angelo_frame.hh"

#include "DNA_curve_types.h"
#include "DNA_mesh_types.h"
#include "DNA_modifier_types.h"
#include "DNA_node_tree_interface_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "object_angelo_frame_record.hh"

namespace blender {

using namespace bke::angelo_frame;

/** The kit's private per-mesh face attributes (detail_spec.FACE_ATTRIBUTE): the Selected choice's mask. */
static constexpr StringRef PRIVATE_FACES = "angelo_detail_faces_";

bool BKE_object_angelo_frame_world_static(const Object &ob, float4x4 &r_world)
{
  const Object *chain = &ob;
  float4x4 world = float4x4::identity();
  Vector<const Object *> objects;
  for (int depth = 0; chain != nullptr; depth++, chain = chain->parent) {
    if (depth > 1000 || chain->adt != nullptr || !chain->constraints.is_empty() ||
        chain->rigidbody_object != nullptr)
    {
      return false;
    }
    if (chain->parent != nullptr) {
      if ((chain->partype & PARTYPE) != PAROBJECT) {
        return false;
      }
      if (chain->parent->type == OB_CURVES_LEGACY && chain->parent->data != nullptr &&
          (id_cast<const Curve *>(chain->parent->data)->flag & CU_PATH))
      {
        return false;
      }
    }
    objects.append(chain);
  }
  for (int i = int(objects.size()) - 1; i >= 0; i--) {
    const Object &link = *objects[i];
    float basis[4][4];
    BKE_object_to_mat4(&link, basis);
    world = (link.parent ? world * float4x4(link.parentinv) : world) * float4x4(basis);
  }
  r_world = world;
  return true;
}

void BKE_object_angelo_frame_enroll(Object &ob, ModifierData &md, const float4x4 &world)
{
  PointerRNA inputs[3];
  if (!BKE_object_angelo_frame_eligible(ob) || frame_inputs(ob, md, inputs) != InputState::Usable) {
    return;
  }
  const float3x3 axes = float3x3(world);
  frame_set(inputs, axes);
  record_set_entry(ob, md.persistent_uid, axes);
}

void BKE_object_angelo_frame_duplicated(Object &ob, const ModifierData &source, ModifierData &copy)
{
  if (BKE_object_angelo_frame_eligible(ob) && BKE_object_angelo_frame_is_panels(ob, copy)) {
    record_copy_entry(ob, source.persistent_uid, copy.persistent_uid);
  }
}

void BKE_object_angelo_frame_removed(Object &ob, const ModifierData &md)
{
  if (md.type == eModifierType_Nodes && BKE_object_angelo_frame_eligible(ob)) {
    record_drop_entry(ob, md.persistent_uid);
  }
}

/** Frames kept aside between a group's replacement (setter) and its inputs' regeneration (update), main thread
 * only: (object, modifier uid, axes). A handful at most; an entry is consumed or dropped by the same assignment. */
static Vector<std::tuple<const Object *, int, float3x3>> &kept_aside()
{
  static Vector<std::tuple<const Object *, int, float3x3>> frames;
  return frames;
}

static std::optional<float3x3> take_kept(const Object &ob, const int uid)
{
  Vector<std::tuple<const Object *, int, float3x3>> &frames = kept_aside();
  for (const int i : frames.index_range()) {
    if (std::get<0>(frames[i]) == &ob && std::get<1>(frames[i]) == uid) {
      const float3x3 axes = std::get<2>(frames[i]);
      frames.remove_and_reorder(i);
      return axes;
    }
  }
  return std::nullopt;
}

void BKE_object_angelo_frame_group_changing(Object &ob, ModifierData &md)
{
  take_kept(ob, md.persistent_uid);
  PointerRNA inputs[3];
  if (BKE_object_angelo_frame_eligible(ob) && frame_inputs(ob, md, inputs) == InputState::Usable) {
    kept_aside().append({&ob, md.persistent_uid, frame_get(inputs)});
  }
}

void BKE_object_angelo_frame_group_changed(Object &ob, ModifierData &md, const bool was_panels)
{
  if (!BKE_object_angelo_frame_eligible(ob)) {
    take_kept(ob, md.persistent_uid);
    return;
  }
  const bool is_panels = BKE_object_angelo_frame_is_panels(ob, md);
  if (was_panels && is_panels) {
    return; /* The same frame in another panels group: given back by name once its inputs exist (assigned). */
  }
  take_kept(ob, md.persistent_uid);
  record_drop_entry(ob, md.persistent_uid);
  if (is_panels) {
    record_set_pending(ob, md.persistent_uid);
  }
}

void BKE_object_angelo_frame_group_assigned(Object &ob, ModifierData &md)
{
  if (const std::optional<float3x3> axes = take_kept(ob, md.persistent_uid)) {
    /* Panels to panels: the frame the modifier had, by the Axis inputs' names, whatever their identifiers. */
    PointerRNA inputs[3];
    if (frame_inputs(ob, md, inputs) == InputState::Usable) {
      frame_set(inputs, *axes);
    }
    return;
  }
  if (!BKE_object_angelo_frame_eligible(ob) || !record_entry_pending(ob, md.persistent_uid)) {
    return;
  }
  float4x4 world;
  if (BKE_object_angelo_frame_world_static(ob, world) && BKE_object_angelo_frame_world_admissible(world)) {
    BKE_object_angelo_frame_enroll(ob, md, world);
  }
}

struct AngeloFrameRestore {
  Object *ob = nullptr;
  int uid = 0;
  std::optional<float3x3> axes;
  Snapshot snapshot;
};

AngeloFrameRestore *BKE_object_angelo_frame_restore_point(Object &ob, ModifierData &md)
{
  if (!BKE_object_angelo_frame_pending(ob, md)) {
    return nullptr;
  }
  auto *point = MEM_new<AngeloFrameRestore>(__func__);
  point->ob = &ob;
  point->uid = md.persistent_uid;
  PointerRNA inputs[3];
  if (frame_inputs(ob, md, inputs) == InputState::Usable) {
    point->axes = frame_get(inputs);
  }
  point->snapshot = record_snapshot(ob);
  return point;
}

void BKE_object_angelo_frame_restore(AngeloFrameRestore *point)
{
  if (point == nullptr) {
    return;
  }
  record_restore(*point->ob, point->snapshot);
  for (ModifierData &md : point->ob->modifiers) {
    PointerRNA inputs[3];
    if (md.persistent_uid == point->uid && point->axes &&
        frame_inputs(*point->ob, md, inputs) == InputState::Usable)
    {
      frame_set(inputs, *point->axes);
    }
  }
  MEM_delete(point);
}

void BKE_object_angelo_frame_restore_free(AngeloFrameRestore *point)
{
  MEM_delete(point);
}

bool BKE_object_angelo_frame_pending(Object &ob, ModifierData &md)
{
  return BKE_object_angelo_frame_eligible(ob) && BKE_object_angelo_frame_is_panels(ob, md) &&
         record_entry_pending(ob, md.persistent_uid);
}

/** \a md's named input's string value, or nullopt. */
static std::optional<std::string> input_string(Object &ob, ModifierData &md, const StringRef name)
{
  NodesModifierData &nmd = reinterpret_cast<NodesModifierData &>(md);
  PointerRNA properties = RNA_pointer_create_discrete(&ob.id, RNA_NodesModifierProperties, &nmd);
  PointerRNA inputs = RNA_pointer_get(&properties, "inputs");
  if (inputs.data == nullptr || nmd.node_group == nullptr) {
    return std::nullopt;
  }
  for (const bNodeTreeInterfaceSocket *socket : nmd.node_group->interface_inputs()) {
    if (socket->name() != name || socket->identifier == nullptr) {
      continue;
    }
    PointerRNA input = RNA_pointer_get(&inputs, socket->identifier);
    PropertyRNA *value = input.data ? RNA_struct_find_property(&input, "value") : nullptr;
    if (value == nullptr) {
      return std::nullopt;
    }
    if (RNA_property_type(value) == PROP_STRING) {
      return RNA_property_string_get(&input, value);
    }
    if (RNA_property_type(value) == PROP_ENUM) {
      const char *identifier = nullptr;
      if (RNA_property_enum_identifier(
              nullptr, &input, value, RNA_property_enum_get(&input, value), &identifier) &&
          identifier != nullptr)
      {
        return std::string(identifier);
      }
    }
    return std::nullopt;
  }
  return std::nullopt;
}

bool BKE_object_angelo_frame_mask_transfers(Object &ob_src, ModifierData &md, const Object &ob_dst)
{
  if (!BKE_object_angelo_frame_is_panels(ob_src, md) || ob_dst.type != OB_MESH || ob_dst.data == nullptr ||
      ob_dst.data == ob_src.data)
  {
    return true;
  }
  const std::optional<std::string> faces = input_string(ob_src, md, "Faces");
  if (faces && *faces != "Attribute") {
    return true; /* All or Facing: chosen from the recipient's own faces. */
  }
  const std::optional<std::string> attribute = input_string(ob_src, md, "Attribute");
  if (!attribute || !StringRef(*attribute).startswith(PRIVATE_FACES)) {
    return true; /* A person's named attribute: bound to the recipient's data of that name. */
  }
  /* The mask must be there as the kit writes it: a boolean face attribute of that name. */
  const Mesh &mesh = *id_cast<const Mesh *>(ob_dst.data);
  const std::optional<bke::AttributeMetaData> meta = mesh.attributes().lookup_meta_data(*attribute);
  return meta && meta->domain == bke::AttrDomain::Face && meta->data_type == bke::AttrType::Bool;
}

}  // namespace blender
