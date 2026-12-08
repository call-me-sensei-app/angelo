/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup animrig
 */

#include <fmt/format.h>

#include "ANIM_rna.hh"

#include "BLI_listbase.hh"
#include "BLI_math_base_c.hh"
#include "BLI_string.hh"
#include "BLI_vector.hh"

#include "BKE_idprop.hh"

#include "DNA_object_types.h"

#include "RNA_access.hh"
#include "RNA_path.hh"
#include "RNA_prototypes.hh"

namespace blender::animrig {

Vector<float> get_rna_values(PointerRNA *ptr, PropertyRNA *prop)
{
  Vector<float> values;
  if (RNA_property_array_check(prop)) {
    const int length = RNA_property_array_length(ptr, prop);

    switch (RNA_property_type(prop)) {
      case PROP_BOOLEAN: {
        bool *tmp_bool = MEM_new_array_uninitialized<bool>(length, __func__);
        RNA_property_boolean_get_array(ptr, prop, tmp_bool);
        for (int i = 0; i < length; i++) {
          values.append(float(tmp_bool[i]));
        }
        MEM_delete(tmp_bool);
        break;
      }
      case PROP_INT: {
        int *tmp_int = MEM_new_array_uninitialized<int>(length, __func__);
        RNA_property_int_get_array(ptr, prop, tmp_int);
        for (int i = 0; i < length; i++) {
          values.append(float(tmp_int[i]));
        }
        MEM_delete(tmp_int);
        break;
      }
      case PROP_FLOAT: {
        values.reinitialize(length);
        RNA_property_float_get_array(ptr, prop, values.data());
        break;
      }
      default:
        values.reinitialize(length);
        break;
    }
  }
  else {
    switch (RNA_property_type(prop)) {
      case PROP_BOOLEAN:
        values.append(float(RNA_property_boolean_get(ptr, prop)));
        break;
      case PROP_INT:
        values.append(float(RNA_property_int_get(ptr, prop)));
        break;
      case PROP_FLOAT:
        values.append(RNA_property_float_get(ptr, prop));
        break;
      case PROP_ENUM:
        values.append(float(RNA_property_enum_get(ptr, prop)));
        break;
      default:
        values.append(0.0f);
    }
  }

  return values;
}

constexpr const char *pose_bone_path_prefix = "pose.bones[\"";

std::string get_pose_bone_rna_path(const bPoseChannel &pose_bone)
{
  char name_esc[sizeof(pose_bone.name) * 2];
  BLI_str_escape(name_esc, pose_bone.name, sizeof(name_esc));
  return fmt::format("{}{}\"]", pose_bone_path_prefix, name_esc);
}

std::optional<std::string> pose_bone_name_from_rna_path(const ParsedRNAPathRef rna_path)
{
  /* The path should have at least three elements, "pose", "bones" and a bone name. */
  if (rna_path.size() < 3) {
    return std::nullopt;
  }
  const rna_path::Member *pose = std::get_if<rna_path::Member>(&rna_path.first());
  const rna_path::Member *bones = std::get_if<rna_path::Member>(&rna_path[1]);
  const rna_path::LookupKey *bone_name = std::get_if<rna_path::LookupKey>(&rna_path[2]);
  if (!pose || pose->identifier != "pose"_ustr || !bones || bones->identifier != "bones"_ustr ||
      !bone_name || bone_name->key.size() >= MAXBONENAME)
  {
    return std::nullopt;
  }
  return bone_name->key.string();
}

StringRefNull get_rotation_mode_path(const eRotationModes rotation_mode)
{
  switch (rotation_mode) {
    case ROT_MODE_QUAT:
      return "rotation_quaternion";
    case ROT_MODE_AXISANGLE:
      return "rotation_axis_angle";
    default:
      return "rotation_euler";
  }
}

std::optional<eRotationModes> get_rotation_mode_from_path(const ParsedRNAPathRef rna_path)
{
  /* Accounting for the difference between objects and bones where the latter is e.g.
   * `pose.bones["foo"].rotation_euler`: the property name is always the last item of the
   * path, regardless of what precedes it. */
  if (rna_path.is_empty()) {
    return std::nullopt;
  }
  const rna_path::Member *property = std::get_if<rna_path::Member>(&rna_path.last());
  if (!property) {
    return std::nullopt;
  }
  const StringRefNull propname = property->identifier.ref();
  if (!propname.startswith("rotation_")) {
    return std::nullopt;
  }
  /* We already know that "rotation_" is in the property name, we can skip the full check for
   * "rotation_quaternion", "rotation_euler" or "rotation_axis_angle". */
  if (propname.endswith("quaternion")) {
    return ROT_MODE_QUAT;
  }
  if (propname.endswith("euler")) {
    /* Cannot determine the rotation order from the path alone. */
    return ROT_MODE_EUL;
  }
  if (propname.endswith("axis_angle")) {
    return ROT_MODE_AXISANGLE;
  }
  return std::nullopt;
}

std::optional<eRotationModes> get_rotation_mode_from_rna_pointer(const PointerRNA &ptr)
{
  if (ptr.type == RNA_PoseBone) {
    bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr.data);
    return eRotationModes(pchan->rotmode);
  }
  if (ptr.type == RNA_Object) {
    Object *ob = static_cast<Object *>(ptr.data);
    return eRotationModes(ob->rotmode);
  }
  return std::nullopt;
}

bool is_rotation_path(const ParsedRNAPathRef rna_path)
{
  return get_rotation_mode_from_path(rna_path).has_value();
}

bool is_builtin_rotation_property(const PointerRNA &ptr, const PropertyRNA *prop)
{
  if (prop == nullptr || !ELEM(ptr.type, RNA_PoseBone, RNA_Object)) {
    return false;
  }
  for (const char *identifier : {"rotation_euler", "rotation_quaternion", "rotation_axis_angle"}) {
    if (prop == RNA_struct_type_find_property(ptr.type, identifier)) {
      return true;
    }
  }
  return false;
}

bool rna_property_writes_component(PointerRNA &ptr, PropertyRNA *prop, const int array_index)
{
  if (prop == nullptr) {
    return false;
  }
  if (ptr.owner_id != nullptr && !RNA_property_animateable(&ptr, prop)) {
    return false;
  }
  if (RNA_property_array_check(prop)) {
    const int array_len = RNA_property_array_length(&ptr, prop);
    if (array_index < 0 || array_index >= array_len) {
      return false;
    }
  }
  return true;
}

bool rna_path_writes_component_write_free(PointerRNA root_ptr,
                                          const ParsedRNAPathRef subpath,
                                          const int array_index)
{
  if (subpath.is_empty()) {
    return false;
  }

  PointerRNA curptr = root_ptr;
  bool is_virtual_group = false;
  PropertyRNA *prop = nullptr;

  const rna_path::Item *item_iter = subpath.begin();
  while (item_iter != subpath.end()) {
    if (curptr.type == nullptr || (!is_virtual_group && curptr.data == nullptr)) {
      return false;
    }

    prop = nullptr;
    if (const auto *member = std::get_if<rna_path::Member>(item_iter)) {
      prop = RNA_struct_find_property(&curptr, member->identifier);
    }
    else if (const auto *lookup_key = std::get_if<rna_path::LookupKey>(item_iter)) {
      if (is_virtual_group) {
        return false;
      }
      IDProperty *group = RNA_struct_idprops(&curptr, false);
      if (group != nullptr) {
        prop = reinterpret_cast<PropertyRNA *>(
            IDP_GetPropertyFromGroup(group, lookup_key->key.c_str()));
      }
    }
    else {
      return false;
    }

    if (prop == nullptr) {
      return false;
    }

    item_iter++;

    switch (RNA_property_type(prop)) {
      case PROP_POINTER: {
        if (item_iter == subpath.end()) {
          break;
        }
        /* Angelo: known 2.3.0 limits documented in ANIM_rna.hh:
         * (1) `RNA_property_pointer_get_never_create` calls `rna_idproperty_check`, which frees an
         * incompatible stale IDProperty if a stored scalar was re-registered as a PointerProperty
         * and probed before evaluation repaired its backing;
         * (2) traversing >= 3 instantiated nested groups exceeds `PointerRNA::ancestors`' two
         * inline slots and allocates a temporary buffer (unset groups stay unmaterialized below). */
        PointerRNA nextptr;
        if (!is_virtual_group) {
          nextptr = RNA_property_pointer_get_never_create(&curptr, prop);
        }
        if (nextptr) {
          curptr = nextptr;
          is_virtual_group = false;
        }
        else if (!RNA_property_is_idprop(prop) && RNA_property_is_runtime(prop) &&
                 (RNA_property_flag(prop) & PROP_IDPROPERTY) != 0 &&
                 RNA_struct_system_idprops_check(curptr.type))
        {
          StructRNA *child_type = RNA_property_pointer_type(&curptr, prop);
          if (child_type == nullptr || child_type == RNA_UnknownType ||
              RNA_struct_is_ID(child_type))
          {
            return false;
          }
          ID *owner_id = curptr.owner_id;
          curptr = PointerRNA{};
          curptr.owner_id = owner_id;
          curptr.type = child_type;
          curptr.data = nullptr;
          is_virtual_group = true;
        }
        else {
          return false;
        }
        prop = nullptr;
        break;
      }
      case PROP_COLLECTION: {
        if (item_iter == subpath.end()) {
          break;
        }
        if (is_virtual_group) {
          return false;
        }
        PointerRNA nextptr;
        if (const auto *lookup_key = std::get_if<rna_path::LookupKey>(item_iter)) {
          if (!RNA_property_collection_lookup_string(
                  &curptr, prop, lookup_key->key.c_str(), &nextptr))
          {
            return false;
          }
          item_iter++;
        }
        else if (const auto *lookup_index = std::get_if<rna_path::LookupIndex>(item_iter)) {
          if (!RNA_property_collection_lookup_int(
                  &curptr, prop, int(lookup_index->index), &nextptr))
          {
            return false;
          }
          item_iter++;
        }
        else {
          std::optional<PointerRNA> type_ptr = RNA_property_collection_type_get(&curptr, prop);
          if (!type_ptr.has_value()) {
            return false;
          }
          nextptr = *type_ptr;
        }
        curptr = nextptr;
        prop = nullptr;
        break;
      }
      default: {
        if (item_iter != subpath.end()) {
          return false;
        }
        break;
      }
    }
  }

  if (prop == nullptr || curptr.type == nullptr ||
      (!is_virtual_group && curptr.data == nullptr))
  {
    return false;
  }

  return rna_property_writes_component(curptr, prop, array_index);
}

static bool is_idproperty_keyable(const IDProperty *id_prop, PointerRNA *ptr, PropertyRNA *prop)
{
  /* While you can cast the IDProperty* to a PropertyRNA* and pass it to the RNA_* functions, this
   * does not work because it will not have the right flags set. Instead the resolved
   * PointerRNA and PropertyRNA need to be passed. */
  if (!RNA_property_anim_editable(ptr, prop)) {
    return false;
  }

  if (ELEM(id_prop->type,
           eIDPropertyType::IDP_BOOLEAN,
           eIDPropertyType::IDP_INT,
           eIDPropertyType::IDP_FLOAT,
           eIDPropertyType::IDP_DOUBLE))
  {
    return true;
  }

  if (id_prop->type == eIDPropertyType::IDP_ARRAY) {
    if (ELEM(id_prop->subtype,
             eIDPropertyType::IDP_BOOLEAN,
             eIDPropertyType::IDP_INT,
             eIDPropertyType::IDP_FLOAT,
             eIDPropertyType::IDP_DOUBLE))
    {
      return true;
    }
  }

  return false;
}

Vector<RNAPath> get_keyable_id_property_paths(const PointerRNA &ptr)
{
  IDProperty *properties;

  if (ptr.type == RNA_PoseBone) {
    const bPoseChannel *pchan = static_cast<bPoseChannel *>(ptr.data);
    properties = pchan->prop;
  }
  else if (ptr.type == RNA_Object) {
    const Object *ob = static_cast<Object *>(ptr.data);
    properties = ob->id.properties;
  }
  else {
    /* Pointer type not supported. */
    return {};
  }

  if (!properties) {
    return {};
  }

  Vector<RNAPath> paths;
  for (const IDProperty &id_prop : properties->data.group) {
    PointerRNA resolved_ptr;
    PropertyRNA *resolved_prop;
    std::string path = id_prop.name;
    /* Resolving the path twice, once as RNA property (without brackets, `"propname"`),
     * and once as ID property (with brackets, `["propname"]`).
     * This is required to support IDProperties that have been defined as part of an add-on.
     * Those need to be animated through an RNA path without the brackets. */
    bool is_resolved = RNA_path_resolve_property(
        &ptr, path.c_str(), &resolved_ptr, &resolved_prop);
    /* ID properties can be named the same as internal properties, for example `scale`. In that
     * case they would resolve, but it wouldn't be the correct property. `RNA_property_is_runtime`
     * catches that case. */
    if (!is_resolved || !RNA_property_is_runtime(resolved_prop)) {
      char name_escaped[MAX_IDPROP_NAME * 2];
      BLI_str_escape(name_escaped, id_prop.name, sizeof(name_escaped));
      path = fmt::format("[\"{}\"]", name_escaped);
      is_resolved = RNA_path_resolve_property(&ptr, path.c_str(), &resolved_ptr, &resolved_prop);
    }
    if (!is_resolved) {
      continue;
    }
    if (is_idproperty_keyable(&id_prop, &resolved_ptr, resolved_prop)) {
      paths.append({path});
    }
  }
  return paths;
}

Array<float> rna_property_get_as_float(PointerRNA &ptr, PropertyRNA &prop)
{
  const bool is_array = RNA_property_array_check(&prop);
  Array<float> values;
  if (is_array) {
    values.reinitialize(RNA_property_array_length(&ptr, &prop));
  }
  else {
    values.reinitialize(1);
  }
  switch (RNA_property_type(&prop)) {
    case PROP_BOOLEAN:
      if (is_array) {
        for (const int i : values.index_range()) {
          values[i] = RNA_property_boolean_get_index(&ptr, &prop, i);
        }
      }
      else {
        values[0] = RNA_property_boolean_get(&ptr, &prop);
      }
      break;

    case PROP_INT:
      if (is_array) {
        for (const int i : values.index_range()) {
          values[i] = RNA_property_int_get_index(&ptr, &prop, i);
        }
      }
      else {
        values[0] = RNA_property_int_get(&ptr, &prop);
      }
      break;

    case PROP_FLOAT:
      if (is_array) {
        RNA_property_float_get_array(&ptr, &prop, values.data());
      }
      else {
        values[0] = RNA_property_float_get(&ptr, &prop);
      }
      break;
    default:
      /* Unsupported property type. */
      return {};
  }
  return values;
}

void rna_property_set_as_float(PointerRNA &ptr, PropertyRNA &prop, const Span<float> values)
{
  const bool is_array = RNA_property_array_check(&prop);
  if (is_array && RNA_property_array_length(&ptr, &prop) != values.size()) {
    /* Array length has to match. */
    BLI_assert_unreachable();
    return;
  }

  switch (RNA_property_type(&prop)) {
    case PROP_BOOLEAN:
      if (is_array) {
        for (const int i : values.index_range()) {
          RNA_property_boolean_set_index(&ptr, &prop, i, values[i]);
        }
      }
      else {
        RNA_property_boolean_set(&ptr, &prop, values[0]);
      }
      break;
    case PROP_INT:
      if (is_array) {
        for (const int i : values.index_range()) {
          RNA_property_int_set_index(&ptr, &prop, i, values[i]);
        }
      }
      else {
        RNA_property_int_set(&ptr, &prop, values[0]);
      }
      break;
    case PROP_FLOAT:
      if (is_array) {
        RNA_property_float_set_array(&ptr, &prop, values.data());
      }
      else {
        RNA_property_float_set(&ptr, &prop, values[0]);
      }
      break;
    default:
      /* Unsupported property type. */
      BLI_assert_unreachable();
      return;
  }
}

}  // namespace blender::animrig
