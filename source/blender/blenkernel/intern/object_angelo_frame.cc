/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Angelo: the Detail Kit's panels frame kept by Blender's own operations (doc/angelo/detail_kit.rst,
 * "Native frame"). A panels modifier holds its object's world axes at enrollment in its Axis X/Y/Z inputs and
 * reads no live transform. Apply Transform and Affect Only Origins move a matrix into the mesh, so every frame on
 * that mesh changes by its inverse (F' = F D^-1), planned for every user of the mesh and admitted by one rule before
 * anything is written, and the add-on's record changes with it (object_angelo_frame_record.cc). Copies, duplicates,
 * group assignment and removal are in object_angelo_frame_enroll.cc.
 */

#include <cfloat>
#include <cmath>
#include <optional>

#include "BLI_index_mask.hh"
#include "BLI_listbase.hh"
#include "BLI_math_matrix.hh"
#include "BLI_math_vector.hh"
#include "BLI_string_ref.hh"

#include "MEM_guardedalloc.h"

#include "BKE_idprop.hh"
#include "BKE_main.hh"
#include "BKE_mesh.hh"
#include "BKE_node_runtime.hh"
#include "BKE_object.hh"
#include "BKE_object_angelo_frame.hh"

#include "DNA_ID.h"
#include "DNA_mesh_types.h"
#include "DNA_modifier_types.h"
#include "DNA_node_tree_interface_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"

#include "NOD_geometry_nodes_srna.hh"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "object_angelo_frame_record.hh"

namespace blender {

namespace bke::angelo_frame {

/* The frame's inputs, by name (detail_nodes.FRAME); the first input of each name, as detail_frame reads them. */
static const char *const FRAME_INPUTS[3] = {"Axis X", "Axis Y", "Axis Z"};

/** The group's tag set to a true int or boolean, as detail_frame tests it. */
static bool frame_tagged(const bNodeTree &tree)
{
  const IDProperty *tag = tree.id.properties ?
                              IDP_GetPropertyFromGroup(tree.id.properties, BKE_OBJECT_ANGELO_FRAME_TAG) :
                              nullptr;
  if (tag == nullptr) {
    return false;
  }
  if (tag->type == IDP_INT) {
    return IDP_int_get(tag) != 0;
  }
  if (tag->type == IDP_BOOLEAN) {
    return IDP_bool_get(tag);
  }
  return false;
}

/** Whether a generated modifier input reads its stored value (not an attribute or layer). */
static bool input_is_constant(PointerRNA &input)
{
  PropertyRNA *type = RNA_struct_find_property(&input, "type");
  if (type == nullptr || RNA_property_type(type) != PROP_ENUM) {
    return false; /* Geometry Nodes reads no stored value for it (its effective type is the fallback). */
  }
  const int value = RNA_property_enum_get(&input, type);
  return ELEM(value, int(nodes::GeometryNodesInputType::Fallback), int(nodes::GeometryNodesInputType::Value));
}

InputState frame_inputs(Object &ob, ModifierData &md, PointerRNA r_inputs[3])
{
  if (md.type != eModifierType_Nodes) {
    return InputState::None;
  }
  NodesModifierData &nmd = reinterpret_cast<NodesModifierData &>(md);
  const bNodeTree *tree = nmd.node_group;
  if (tree == nullptr || !frame_tagged(*tree)) {
    return InputState::None;
  }
  if (md.system_properties == nullptr) {
    return InputState::Unusable;
  }
  tree->ensure_interface_cache();
  PointerRNA properties = RNA_pointer_create_discrete(&ob.id, RNA_NodesModifierProperties, &nmd);
  PointerRNA inputs = RNA_pointer_get(&properties, "inputs");
  if (inputs.data == nullptr || inputs.type == nullptr) {
    return InputState::Unusable; /* No generated inputs for this group (yet). */
  }
  for (int axis = 0; axis < 3; axis++) {
    const bNodeTreeInterfaceSocket *found = nullptr;
    for (const bNodeTreeInterfaceSocket *socket : tree->interface_inputs()) {
      if (socket->name() == FRAME_INPUTS[axis]) {
        found = socket;
        break;
      }
    }
    if (found == nullptr || found->socket_type == nullptr || found->identifier == nullptr ||
        !StringRef(found->socket_type).startswith("NodeSocketVector"))
    {
      return InputState::Unusable;
    }
    r_inputs[axis] = RNA_pointer_get(&inputs, found->identifier);
    if (r_inputs[axis].data == nullptr || r_inputs[axis].type == nullptr) {
      return InputState::Unusable;
    }
    PropertyRNA *value = RNA_struct_find_property(&r_inputs[axis], "value");
    if (value == nullptr || RNA_property_type(value) != PROP_FLOAT ||
        RNA_property_array_length(&r_inputs[axis], value) != 3 || !input_is_constant(r_inputs[axis]))
    {
      return InputState::Unusable;
    }
  }
  return InputState::Usable;
}

float3x3 frame_get(PointerRNA inputs[3])
{
  float3x3 frame;
  for (int axis = 0; axis < 3; axis++) {
    RNA_float_get_array(&inputs[axis], "value", frame[axis]);
  }
  return frame;
}

void frame_set(PointerRNA inputs[3], const float3x3 &frame)
{
  for (int axis = 0; axis < 3; axis++) {
    RNA_float_set_array(&inputs[axis], "value", frame[axis]);
  }
}

}  // namespace bke::angelo_frame

using namespace bke::angelo_frame;

bool BKE_object_angelo_frame_group_tagged(const bNodeTree *tree)
{
  return tree != nullptr && frame_tagged(*tree);
}

bool BKE_object_angelo_frame_eligible(const Object &ob)
{
  return ob.type == OB_MESH && ob.data != nullptr && !ID_IS_LINKED(&ob.id) && !ID_IS_OVERRIDE_LIBRARY(&ob.id);
}

bool BKE_object_angelo_frame_is_panels(Object &ob, ModifierData &md)
{
  PointerRNA inputs[3];
  return frame_inputs(ob, md, inputs) != InputState::None;
}

bool BKE_object_angelo_frame_is_usable(Object &ob, ModifierData &md)
{
  PointerRNA inputs[3];
  return frame_inputs(ob, md, inputs) == InputState::Usable;
}

bool BKE_object_angelo_frame_holds_panels(Object &ob)
{
  for (ModifierData &md : ob.modifiers) {
    if (BKE_object_angelo_frame_is_panels(ob, md)) {
      return true;
    }
  }
  return false;
}

bool BKE_object_angelo_frame_admissible(const float3x3 &axes)
{
  double lengths = 1.0;
  double3x3 d;
  for (int c = 0; c < 3; c++) {
    d[c] = double3(axes[c]);
    const double length = math::length(d[c]);
    if (!(length >= 1e-8 && length <= 1e8)) { /* NaN fails too. */
      return false;
    }
    lengths *= length;
  }
  const double det = math::determinant(d);
  return std::isfinite(det) && std::abs(det) > 1e-6 * lengths;
}

bool BKE_object_angelo_frame_world_admissible(const float4x4 &world)
{
  return BKE_object_angelo_frame_admissible(float3x3(world));
}

/** The exact double inverse of \a change's linear part (it must give the identity back within 1e-6), or nullopt:
 * a strongly unequal but independent matrix such as (1000, 1, 0.0005) or S^-1 R S has one, a lost axis does not. */
static std::optional<double3x3> linear_inverse(const float4x4 &change)
{
  const double3x3 linear = double3x3(float3x3(change));
  const double det = math::determinant(linear);
  if (!(std::abs(det) > 0.0) || !std::isfinite(det)) {
    return std::nullopt;
  }
  const double3x3 inverse = math::invert(linear);
  const double3x3 residual = linear * inverse;
  for (int c = 0; c < 3; c++) {
    for (int r = 0; r < 3; r++) {
      if (!std::isfinite(inverse[c][r]) || std::abs(residual[c][r] - (c == r ? 1.0 : 0.0)) > 1e-6) {
        return std::nullopt;
      }
    }
  }
  return inverse;
}

/** \a frame times \a inverse as floats, or nullopt when the result is not admissible. */
static std::optional<float3x3> corrected(const float3x3 &frame, const double3x3 &inverse)
{
  const double3x3 result = double3x3(frame) * inverse;
  float3x3 stored;
  for (int c = 0; c < 3; c++) {
    for (int r = 0; r < 3; r++) {
      if (!std::isfinite(result[c][r]) || std::abs(result[c][r]) > double(FLT_MAX)) {
        return std::nullopt;
      }
      stored[c][r] = float(result[c][r]);
    }
  }
  if (!BKE_object_angelo_frame_admissible(stored)) {
    return std::nullopt;
  }
  return stored;
}

/** One object's planned (or started) frames by modifier uid, and whether its record described the mesh before. */
struct FrameUser {
  Object *ob = nullptr;
  Vector<std::pair<int, float3x3>> frames;
  bool settled = false;
  Snapshot snapshot;
};

/** \a ob's usable frames now; false when \a ob holds panels but is not local (Blender keeps no frame there). */
static bool capture(Object &ob, FrameUser &r_user)
{
  r_user.ob = &ob;
  const bool eligible = BKE_object_angelo_frame_eligible(ob);
  for (ModifierData &md : ob.modifiers) {
    PointerRNA inputs[3];
    const InputState state = frame_inputs(ob, md, inputs);
    if (state != InputState::None && !eligible) {
      return false;
    }
    if (state == InputState::Usable) {
      r_user.frames.append({md.persistent_uid, frame_get(inputs)});
    }
  }
  r_user.settled = eligible && record_settled(ob);
  return true;
}

/** \a user's frames corrected by \a inverse, or nullopt when one is not admissible. */
static std::optional<Vector<std::pair<int, float3x3>>> plan(const FrameUser &user, const double3x3 &inverse)
{
  Vector<std::pair<int, float3x3>> result;
  for (const std::pair<int, float3x3> &start : user.frames) {
    const std::optional<float3x3> frame = corrected(start.second, inverse);
    if (!frame) {
      return std::nullopt;
    }
    result.append({start.first, *frame});
  }
  return result;
}

static void write_frames(Object &ob, const Span<std::pair<int, float3x3>> frames)
{
  for (ModifierData &md : ob.modifiers) {
    PointerRNA inputs[3];
    if (frame_inputs(ob, md, inputs) != InputState::Usable) {
      continue;
    }
    for (const std::pair<int, float3x3> &frame : frames) {
      if (frame.first == md.persistent_uid) {
        frame_set(inputs, frame.second);
      }
    }
  }
}

struct AngeloFrameBake {
  Vector<FrameUser> users;
  float4x4 transform;
};

AngeloFrameBake *BKE_object_angelo_frame_bake_plan(const Span<Object *> users,
                                                   const float4x4 &transform,
                                                   AngeloFrameRefusal &r_refusal)
{
  r_refusal = AngeloFrameRefusal::None;
  auto *bake = MEM_new<AngeloFrameBake>(__func__);
  bake->transform = transform;
  const std::optional<double3x3> inverse = linear_inverse(transform);
  for (Object *ob : users) {
    FrameUser user;
    if (!capture(*ob, user)) {
      r_refusal = AngeloFrameRefusal::NotLocal;
      break;
    }
    if (user.frames.is_empty() && !BKE_object_angelo_frame_eligible(*ob)) {
      continue;
    }
    if (!user.frames.is_empty()) {
      std::optional<Vector<std::pair<int, float3x3>>> planned = inverse ? plan(user, *inverse) :
                                                                          std::nullopt;
      if (!planned) {
        /* A lost axis or a frame floats cannot hold: refused before the mesh moves. */
        r_refusal = AngeloFrameRefusal::Inadmissible;
        break;
      }
      user.frames = std::move(*planned);
    }
    bake->users.append(std::move(user));
  }
  if (r_refusal != AngeloFrameRefusal::None) {
    MEM_delete(bake);
    return nullptr;
  }
  return bake;
}

void BKE_object_angelo_frame_bake_commit(AngeloFrameBake *bake, const Span<Object *> completed)
{
  if (bake == nullptr) {
    return;
  }
  const double4x4 change = double4x4(bake->transform);
  for (FrameUser &user : bake->users) {
    if (!completed.contains(user.ob)) {
      continue;
    }
    write_frames(*user.ob, user.frames);
    if (BKE_object_angelo_frame_eligible(*user.ob)) {
      /* The record follows the same change (a location-only Apply included), so the check finds it consistent. */
      record_transform(*user.ob, change, user.settled, user.frames);
    }
  }
  MEM_delete(bake);
}

void BKE_object_angelo_frame_bake_free(AngeloFrameBake *bake)
{
  MEM_delete(bake);
}

struct AngeloFrameXform {
  Mesh *mesh = nullptr;
  Vector<FrameUser> users;
  bool flipped = false;
};

AngeloFrameXform *BKE_object_angelo_frame_xform_begin(Main &bmain, Object &ob, bool &r_blocked)
{
  r_blocked = false;
  if (ob.type != OB_MESH || ob.data == nullptr) {
    return nullptr;
  }
  Mesh *mesh = id_cast<Mesh *>(ob.data);
  Vector<Object *> users = {&ob};
  if (ID_REAL_USERS(&mesh->id) > 1) {
    for (Object &other : bmain.objects) {
      if (&other != &ob && other.data == &mesh->id) {
        users.append(&other);
      }
    }
  }
  auto *xform = MEM_new<AngeloFrameXform>(__func__);
  xform->mesh = mesh;
  bool any = false;
  for (Object *user_ob : users) {
    FrameUser user;
    if (!capture(*user_ob, user)) {
      r_blocked = true;
      break;
    }
    if (user.frames.is_empty()) {
      continue;
    }
    user.snapshot = record_snapshot(*user_ob);
    xform->users.append(std::move(user));
    any = true;
  }
  if (r_blocked || !any) {
    MEM_delete(xform);
    return nullptr;
  }
  return xform;
}

bool BKE_object_angelo_frame_xform_is_start(const float4x4 &transform)
{
  for (int c = 0; c < 4; c++) {
    for (int r = 0; r < 4; r++) {
      if (!(std::abs(transform[c][r] - (c == r ? 1.0f : 0.0f)) <= 1e-7f)) {
        return false; /* NaN is never the start. */
      }
    }
  }
  return true;
}

/** Every user's frames corrected by \a transform's inverse, or nullopt when one would not be admissible. */
static std::optional<Vector<Vector<std::pair<int, float3x3>>>> plan_all(const AngeloFrameXform &xform,
                                                                        const float4x4 &transform)
{
  for (int c = 0; c < 4; c++) {
    for (int r = 0; r < 4; r++) {
      if (!std::isfinite(transform[c][r])) {
        return std::nullopt; /* A translation that overflowed is no step either. */
      }
    }
  }
  const std::optional<double3x3> inverse = linear_inverse(transform);
  if (!inverse) {
    return std::nullopt;
  }
  Vector<Vector<std::pair<int, float3x3>>> planned;
  for (const FrameUser &user : xform.users) {
    std::optional<Vector<std::pair<int, float3x3>>> frames = plan(user, *inverse);
    if (!frames) {
      return std::nullopt;
    }
    planned.append(std::move(*frames));
  }
  return planned;
}

bool BKE_object_angelo_frame_xform_admits(const AngeloFrameXform &xform, const float4x4 &transform)
{
  return BKE_object_angelo_frame_xform_is_start(transform) || plan_all(xform, transform).has_value();
}

void BKE_object_angelo_frame_xform_step(AngeloFrameXform &xform, const float4x4 &transform)
{
  /* Each admitted step moves the data from its state at the start by \a transform: the frames and records follow
   * from theirs. The start (a cancel) gives back the saved properties and frames exactly, never recomputed. */
  const bool start = BKE_object_angelo_frame_xform_is_start(transform);
  const std::optional<Vector<Vector<std::pair<int, float3x3>>>> planned = start ? std::nullopt :
                                                                                  plan_all(xform, transform);
  if (!start && !planned) {
    return; /* Not admitted: the caller keeps the data, and so the frames, at the last admitted step. */
  }
  const double4x4 change = double4x4(transform);
  for (const int i : xform.users.index_range()) {
    FrameUser &user = xform.users[i];
    record_restore(*user.ob, user.snapshot);
    write_frames(*user.ob, planned ? (*planned)[i].as_span() : user.frames.as_span());
    if (planned) {
      record_transform(*user.ob, change, user.settled, (*planned)[i]);
    }
  }
  /* A reflection moved into the mesh turns its faces' winding inward; flipping it back keeps each face's side, as
   * Apply's corrective flip does, so the panels' facing choice and relief side are unchanged. */
  const bool reflect = !start && math::determinant(float3x3(transform)) < 0.0f;
  if (reflect != xform.flipped) {
    bke::mesh_flip_faces(*xform.mesh, IndexMask(xform.mesh->faces_num));
    xform.flipped = reflect;
  }
}

void BKE_object_angelo_frame_xform_end(AngeloFrameXform *xform)
{
  MEM_delete(xform);
}

}  // namespace blender
