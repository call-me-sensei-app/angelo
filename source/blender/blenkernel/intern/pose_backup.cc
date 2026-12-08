/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include "BKE_pose_backup.h"

#include <cstring>

#include "BLI_listbase.hh"
#include "BLI_vector.hh"

#include "MEM_guardedalloc.h"

#include "DNA_action_types.h"
#include "DNA_armature_types.h"
#include "DNA_object_types.h"

#include "BKE_action.hh"
#include "BKE_armature.hh"
#include "BKE_idprop.hh"
#include "BKE_object_types.hh"

#include "ANIM_action.hh"
#include "ANIM_pose.hh"

namespace blender {

using namespace blender::bke;

/* simple struct for storing backup info for one pose channel */
struct PoseChannelBackup {
  PoseChannelBackup *next, *prev;

  bPoseChannel *pchan; /* Pose channel this backup is for. */

  bPoseChannel olddata; /* Backup of pose channel. */
  IDProperty *oldprops; /* Backup copy (needs freeing) of pose channel's ID properties. */
  /* Backup copy (needs freeing) of pose channel's system IDProperties. */
  IDProperty *old_system_properties;
  const Object *owner; /* The object to which this pose channel belongs. */
};

struct PoseBackup {
  bool is_bone_selection_relevant;
  ListBaseT<PoseChannelBackup> backups;
};

/**
 * Create a backup of the pose, for only those bones that are animated in the
 * given Action. If `selected_bone_names` is not empty, the set of bones to back
 * up is intersected with these bone names such that only the selected subset is
 * backed up.
 *
 * The returned pointer is owned by the caller.
 */
static void pose_backup_create(const Object *ob,
                               bAction *action,
                               const BoneNameSet &selected_bone_names,
                               PoseBackup &pose_backup)
{
  BoneNameSet backed_up_bone_names;
  const bool is_bone_selection_relevant = pose_backup.is_bone_selection_relevant;
  /* Make a backup of the given pose channel. */
  auto store_animated_pchans = [&](const FCurve * /*unused*/, const char *bone_name) {
    if (backed_up_bone_names.contains(bone_name)) {
      /* Only backup each bone once. */
      return;
    }

    bPoseChannel *pchan = BKE_pose_channel_find_name(ob->pose, bone_name);
    if (pchan == nullptr) {
      /* FCurve targets non-existent bone. */
      return;
    }

    if (is_bone_selection_relevant && !selected_bone_names.contains(bone_name)) {
      return;
    }

    PoseChannelBackup *chan_bak = MEM_new<PoseChannelBackup>("PoseChannelBackup");
    chan_bak->pchan = pchan;
    chan_bak->olddata = dna::shallow_copy(*chan_bak->pchan);
    chan_bak->owner = ob;

    if (pchan->prop) {
      chan_bak->oldprops = IDP_CopyProperty(pchan->prop);
    }
    if (pchan->system_properties) {
      chan_bak->old_system_properties = IDP_CopyProperty(pchan->system_properties);
    }

    BLI_addtail(&pose_backup.backups, chan_bak);
    backed_up_bone_names.add_new(bone_name);
  };

  animrig::Slot &slot = animrig::get_best_pose_slot_for_id(ob->id, action->wrap());
  /* Call `store_animated_pchans()` for each FCurve that targets a bone. */
  BKE_action_find_fcurves_with_bones(action, slot.handle, store_animated_pchans);
}

static Set<bPoseChannel *> armature_find_selected_pose_bones(Span<Object *> objects)
{
  Set<bPoseChannel *> selected_bones;
  bool all_bones_selected = true;

  for (Object *obj : objects) {
    /* Iterate over the selected bones to fill the set of bone names. */
    for (bPoseChannel &pose_bone : obj->pose->chanbase) {
      if (pose_bone.flag & POSE_SELECTED) {
        selected_bones.add(&pose_bone);
      }
      else {
        all_bones_selected = false;
      }
    }
  }

  /* If all bones are selected, act as if none are. */
  if (all_bones_selected) {
    return {};
  }

  return selected_bones;
}

PoseBackup *BKE_pose_backup_create_all_bones(Span<Object *> objects, const bAction *action)
{
  PoseBackup *pose_backup = MEM_new_zeroed<PoseBackup>(__func__);
  pose_backup->backups = {nullptr, nullptr};
  pose_backup->is_bone_selection_relevant = false;
  for (Object *ob : objects) {
    pose_backup_create(ob, const_cast<bAction *>(action), BoneNameSet(), *pose_backup);
  }
  return pose_backup;
}

PoseBackup *BKE_pose_backup_create_selected_bones(Span<Object *> objects, const bAction *action)
{
  PoseBackup *pose_backup = MEM_new_zeroed<PoseBackup>(__func__);
  pose_backup->backups = {nullptr, nullptr};
  Set<bPoseChannel *> selected_bones = armature_find_selected_pose_bones(objects);
  pose_backup->is_bone_selection_relevant = !selected_bones.is_empty();

  for (Object *ob : objects) {
    const BoneNameSet selected_bone_names = BKE_pose_channel_find_selected_names(ob);
    pose_backup_create(ob, const_cast<bAction *>(action), selected_bone_names, *pose_backup);
  }

  return pose_backup;
}

bool BKE_pose_backup_is_selection_relevant(const PoseBackup *pose_backup)
{
  return pose_backup->is_bone_selection_relevant;
}

/**
 * Angelo: a group's entries put back exactly as backed up, at every depth: entries added since
 * are removed, entries removed since come back, an entry whose type changed is replaced, existing
 * direct `IDP_GROUP`s (such as an add-on's `PointerProperty` groups) are restored in place so RNA
 * pointers to them stay valid, and other container/value types (including `IDP_IDPARRAY`, i.e.
 * `CollectionProperty` backing storage, matching `IDP_SyncGroupValues`) are replaced from the
 * backup copy — callers holding `CollectionProperty` item references must reacquire them after
 * restore. Before, the shallow copy dropped a group made since (leaked), and entries added since
 * (at the top or inside an existing nested group) kept their new values: an add-on property a
 * pose blend set survived Cancel and leaked into the next partial preview.
 */
static void pose_backup_restore_entries(IDProperty *live, const IDProperty *backup)
{
  live->subtype = backup->subtype;
  live->flag = backup->flag;

  Vector<IDProperty *> added;
  for (IDProperty &prop : live->data.group) {
    if (IDP_GetPropertyFromGroup(backup, prop.name) == nullptr) {
      added.append(&prop);
    }
  }
  for (IDProperty *prop : added) {
    IDP_FreeFromGroup(live, prop);
  }
  for (const IDProperty &old : backup->data.group) {
    IDProperty *prop = IDP_GetPropertyFromGroup(live, old.name);
    if (prop == nullptr) {
      IDP_AddToGroup(live, IDP_CopyProperty(&old));
      continue;
    }
    if (prop->type != old.type) {
      IDP_ReplaceInGroup_ex(live, IDP_CopyProperty(&old), prop, 0);
      continue;
    }
    switch (old.type) {
      case IDP_INT:
      case IDP_FLOAT:
      case IDP_DOUBLE:
      case IDP_BOOLEAN:
        prop->data = old.data;
        prop->subtype = old.subtype;
        prop->flag = old.flag;
        break;
      case IDP_GROUP:
        pose_backup_restore_entries(prop, &old);
        break;
      default:
        /* Replaces arrays, strings, IDs, and `IDP_IDPARRAY` (`CollectionProperty` storage) from
         * the backup copy; callers must reacquire any retained collection items after restore. */
        IDP_ReplaceInGroup_ex(live, IDP_CopyProperty(&old), prop, 0);
        break;
    }
  }
}

/** A bone's property group put back as backed up: freed if made since, else restored in place. */
static IDProperty *pose_backup_restore_group(IDProperty *live, const IDProperty *backup)
{
  if (backup == nullptr) {
    if (live) {
      IDP_FreeProperty(live);
    }
    return nullptr;
  }
  if (live == nullptr) {
    return IDP_CopyProperty(backup);
  }
  pose_backup_restore_entries(live, backup);
  return live;
}

void BKE_pose_backup_restore(const PoseBackup *pbd)
{
  for (PoseChannelBackup &chan_bak : pbd->backups) {
    IDProperty *live_props = chan_bak.pchan->prop;
    IDProperty *live_system_properties = chan_bak.pchan->system_properties;
    *chan_bak.pchan = dna::shallow_copy(chan_bak.olddata);

    chan_bak.pchan->prop = pose_backup_restore_group(live_props, chan_bak.oldprops);
    chan_bak.pchan->system_properties = pose_backup_restore_group(
        live_system_properties, chan_bak.old_system_properties);

    /* TODO: constraints settings aren't restored yet,
     * even though these could change (though not that likely) */
  }
}

void BKE_pose_backup_free(PoseBackup *pbd)
{
  if (!pbd) {
    /* Can happen if initialization was aborted. */
    return;
  }
  for (PoseChannelBackup &chan_bak : pbd->backups.items_mutable()) {
    if (chan_bak.oldprops) {
      IDP_FreeProperty(chan_bak.oldprops);
    }
    if (chan_bak.old_system_properties) {
      IDP_FreeProperty(chan_bak.old_system_properties);
    }
    BLI_freelinkN(&pbd->backups, &chan_bak);
  }
  MEM_delete(pbd);
}

void BKE_pose_backup_create_on_object(Object *ob, const bAction *action)
{
  BKE_pose_backup_clear(ob);
  PoseBackup *pose_backup = BKE_pose_backup_create_all_bones({ob}, action);
  ob->runtime->pose_backup = pose_backup;
}

bool BKE_pose_backup_restore_on_object(Object *ob)
{
  if (ob->runtime->pose_backup == nullptr) {
    return false;
  }
  BKE_pose_backup_restore(ob->runtime->pose_backup);
  return true;
}

void BKE_pose_backup_clear(Object *ob)
{
  if (ob->runtime->pose_backup == nullptr) {
    return;
  }

  BKE_pose_backup_free(ob->runtime->pose_backup);
  ob->runtime->pose_backup = nullptr;
}

}  // namespace blender
