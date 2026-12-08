/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The settings-storage digest's canonical form of Object and data owners: a copy without
 * simulation caches and without the active depsgraph's write-backs (see the digest's use). */

#pragma once

#include <cstring>

#include "BKE_anim_data.hh"
#include "BKE_bpath.hh"
#include "BKE_global.hh"
#include "BKE_main.hh"
#include "BKE_lib_id.hh"
#include "BKE_pointcache.h"

#include "BLI_math_matrix_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"

#include "DNA_action_types.h"
#include "DNA_anim_types.h"
#include "DNA_constraint_types.h"
#include "DNA_curve_types.h"
#include "DNA_mesh_types.h"
#include "DNA_modifier_types.h"
#include "DNA_object_types.h"
#include "DNA_object_force_types.h"
#include "DNA_particle_types.h"
#include "DNA_pointcache_types.h"
#include "DNA_scene_types.h"

namespace blender::angelo::settings_storage {

/* The stage's owners are `ID.copy()` copies, which drop simulation caches (#ptcache_copy without
 * `LIB_ID_COPY_CACHES`). Digesting both sides through the same copy makes "what a copy without
 * caches holds" the compared state by construction, for every cache-carrying type. */
constexpr int digest_copy_flags = LIB_ID_CREATE_NO_MAIN | LIB_ID_CREATE_NO_USER_REFCOUNT |
                                  LIB_ID_CREATE_NO_DEG_TAG | LIB_ID_COPY_NO_PREVIEW;

/* Fields the active depsgraph writes back into original IDs: #BKE_object_sync_to_original, the
 * pose-channel flush, the particle-system sync, auto texture space and driver read-outs. A stage
 * copy is never evaluated by the active depsgraph, so these differ from the live owner without
 * any document change. `tests/test_native_settings_write_backs.py` scans the evaluation sources
 * and fails when a write-back into an original is neither listed here nor exempted there. */
inline constexpr const char *write_back_fields[] = {
    "Object.base_flag",
    "Object.base_local_view_bits",
    "Object.constinv",
    "Object.transflag",
    "Object.flag",
    "ParticleSystem.imat",
    "ParticleSystem.cfra",
    "ParticleSystem.recalc",
    "ParticleSystem.flag",
    "bPoseChannel.pose_mat",
    "bPoseChannel.chan_mat",
    "bPoseChannel.pose_head",
    "bPoseChannel.pose_tail",
    "bPoseChannel.constinv",
    "bPoseChannel.constflag",
    "Mesh.texspace_flag",
    "Mesh.texspace_location",
    "Mesh.texspace_size",
    "Curve.texspace_flag",
    "Curve.texspace_location",
    "Curve.texspace_size",
    "ChannelDriver.curval",
    "ChannelDriver.flag",
    "DriverVar.curval",
    "DriverVar.flag",
    "DriverTarget.flag",
    "DecimateModifierData.face_count",
    "SubsurfModifierData.gpu_subdivision_status",
    "ParticleSystemModifierData.flag",
    "SoftBody.last_frame",
};

/* The simulation's own bookkeeping in every #PointCache, which the evaluation writes into the
 * cache it shares with the original (a timeline step, the Cache panel's info refresh) without any
 * document change. A copy without caches already keeps only #PTCACHE_FLAGS_COPY of `flag`, no
 * frames and no `simframe`; these complete the projection to the user's own cache settings (name,
 * frame range, step, compression, disk/external path and index). `tests/
 * test_native_settings_write_backs.py` classifies every #PointCache field as one or the other. */
inline constexpr const char *point_cache_bookkeeping[] = {
    "PointCache.flag",
    "PointCache.simframe",
    "PointCache.editframe",
    "PointCache.last_exact",
    "PointCache.last_valid",
    "PointCache.totpoint",
    "PointCache.prev_name",
    "PointCache.info",
};

/** Project one cache to its user-owned settings (see #point_cache_bookkeeping). */
static void clear_point_cache_bookkeeping(PointCache &cache)
{
  cache.flag &= PTCACHE_FLAGS_COPY;
  cache.simframe = 0;
  cache.editframe = 0;
  cache.last_exact = 0;
  cache.last_valid = 0;
  cache.totpoint = 0;
  /* Whole buffers: a refreshed string leaves the bytes after its terminator, which a digest reads. */
  std::memset(cache.prev_name, 0, sizeof(cache.prev_name));
  std::memset(cache.info, 0, sizeof(cache.info));
}

/** Every cache of an Object, through the one enumeration Blender's cache operators use, so each
 * cache-carrying type (cloth, soft body, particles, dynamic paint, fluid) is projected alike. */
static void clear_point_caches(Object &object)
{
  ListBaseT<PTCacheID> caches;
  BKE_ptcache_ids_from_object(&caches, &object, nullptr, 0);
  for (PTCacheID &id : caches) {
    if (id.ptcaches) {
      for (PointCache &cache : *id.ptcaches) {
        clear_point_cache_bookkeeping(cache);
      }
    }
    else if (id.cache) {
      clear_point_cache_bookkeeping(*id.cache);
    }
  }
  caches.free_no_destruct();
}

static void clear_driver_write_backs(ID &id)
{
  AnimData *adt = BKE_animdata_from_id(&id);
  if (!adt) {
    return;
  }
  for (FCurve &fcurve : adt->drivers) {
    ChannelDriver *driver = fcurve.driver;
    if (!driver) {
      continue;
    }
    driver->curval = 0.0f;
    driver->flag &= ~(DRIVER_FLAG_INVALID | DRIVER_FLAG_DEPRECATED | DRIVER_FLAG_RECOMPILE |
                      DRIVER_FLAG_RENAMEVAR | DRIVER_FLAG_PYTHON_BLOCKED);
    for (DriverVar &variable : driver->variables) {
      variable.curval = 0.0f;
      variable.flag = eDriverVar_Flags(0); /* Every DVAR_FLAG is an evaluation status. */
      for (DriverTarget &target : variable.targets) {
        target.flag &= ~(DTAR_FLAG_INVALID | DTAR_FLAG_FALLBACK_USED);
      }
    }
  }
}

/** Clear the evaluation write-backs on a digest copy (never on a live owner). */
static void clear_write_backs(ID &id)
{
  clear_driver_write_backs(id);
  switch (id.id_type()) {
    case ID_OB: {
      Object &object = reinterpret_cast<Object &>(id);
      object.base_flag = 0;
      object.base_local_view_bits = 0;
      object.flag &= ~(OB_SELECT | OB_DONE);
      object.transflag &= ~OB_NEG_SCALE;
      zero_m4(object.constinv);
      /* Library-override bookkeeping, not settings: programs refuse override inputs, and the copy
       * paths disagree on it (a new modifier is marked local; the stage's isolated copy drops it). */
      for (ModifierData &modifier : object.modifiers) {
        modifier.flag &= ~eModifierFlag_OverrideLibrary_Local;
      }
      for (bConstraint &constraint : object.constraints) {
        constraint.flag &= ~CONSTRAINT_OVERRIDE_LIBRARY_LOCAL;
      }
      if (object.soft) {
        object.soft->last_frame = 0;
      }
      clear_point_caches(object);
      for (ModifierData &modifier : object.modifiers) {
        if (modifier.type == eModifierType_Decimate) {
          reinterpret_cast<DecimateModifierData &>(modifier).face_count = 0;
        }
        else if (modifier.type == eModifierType_Subsurf) {
          reinterpret_cast<SubsurfModifierData &>(modifier).gpu_subdivision_status =
              SUBSURF_GPU_STATUS_NOT_EVALUATED;
        }
        else if (modifier.type == eModifierType_ParticleSystem) {
          reinterpret_cast<ParticleSystemModifierData &>(modifier).flag = ParticleSystemModifierFlag(0);
        }
      }
      for (ParticleSystem &psys : object.particlesystem) {
        zero_m4(psys.imat);
        psys.cfra = 0.0f;
        psys.recalc = 0;
        psys.flag &= ~(PSYS_HAIR_UPDATED | PSYS_OB_ANIM_RESTORE | PSYS_SHARED_CACHES |
                       PSYS_DISABLED);
      }
      if (object.pose) {
        for (bPoseChannel &channel : object.pose->chanbase) {
          zero_m4(channel.pose_mat);
          zero_m4(channel.chan_mat);
          zero_m4(channel.constinv);
          zero_v3(channel.pose_head);
          zero_v3(channel.pose_tail);
          channel.constflag = ePchan_ConstFlag(0);
        }
      }
      break;
    }
    case ID_ME: {
      Mesh &mesh = reinterpret_cast<Mesh &>(id);
      if (mesh.texspace_flag & ME_TEXSPACE_FLAG_AUTO) {
        mesh.texspace_flag &= char(~int(ME_TEXSPACE_FLAG_AUTO_EVALUATED));
        zero_v3(mesh.texspace_location);
        zero_v3(mesh.texspace_size);
      }
      break;
    }
    case ID_CU_LEGACY: {
      Curve &curve = reinterpret_cast<Curve &>(id);
      if (curve.texspace_flag & CU_TEXSPACE_FLAG_AUTO) {
        curve.texspace_flag &= char(~int(CU_TEXSPACE_FLAG_AUTO_EVALUATED));
        zero_v3(curve.texspace_location);
        zero_v3(curve.texspace_size);
      }
      break;
    }
    default:
      break;
  }
}

/* -------------------------------------------------------------------- */
/** File paths: the file a path names, not how it is spelled.
 *
 * A retained preview's bundle is written with every path made absolute (`path_remap="ABSOLUTE"`,
 * program_stage_bundle.py), while the live owner keeps the artist's `//` path. Both digest sides
 * therefore read a relative path as absolute against the file that owns it, the base the bundle
 * writer used. The live owner's stored path is never changed. An unsaved file has no base: its
 * relative paths stay relative on every side.
 * \{ */

static const char *owning_file_base(const ID &owner)
{
  return owner.lib ? BKE_main_blendfile_path_from_library(*owner.lib) :
                     BKE_main_blendfile_path(G_MAIN);
}

static bool digest_absolute_path(BPathForeachPathData *data,
                                 char *path_dst,
                                 const size_t path_dst_maxncpy,
                                 const char *path_src)
{
  if (data->is_readonly || data->is_expanded || !BLI_path_is_rel(path_src)) {
    return false;
  }
  char path[FILE_MAX];
  STRNCPY(path, path_src);
  BLI_path_abs(path, static_cast<const char *>(data->user_data));
  if (BLI_path_is_rel(path)) {
    return false;
  }
  BLI_strncpy(path_dst, path, path_dst_maxncpy);
  return true;
}

/** Every relative path of a digest copy (never a live owner), made absolute against `owner`'s file. */
static void absolute_paths(ID &copy, const ID &owner)
{
  const char *base = owning_file_base(owner);
  if (!base || !base[0]) {
    return;
  }
  BPathForeachPathData data{};
  data.bmain = G_MAIN;
  data.callback_function = digest_absolute_path;
  data.flag = eBPathForeachFlag(0);
  data.user_data = const_cast<char *>(base);
  data.is_checkpoint_temporary = true; /* A detached copy: never tag it for evaluation. */
  BKE_bpath_foreach_path_id(&data, &copy);
}

/** The Scene's projected paths (its render output), on the projection's shallow copy only. Its
 * other path holders (sequencer strips) are outside the projection, and refused. */
static void absolute_scene_paths(Scene &copy, const ID &owner)
{
  const char *base = owning_file_base(owner);
  if (base && base[0] && BLI_path_is_rel(copy.r.pic)) {
    char path[FILE_MAX];
    STRNCPY(path, copy.r.pic);
    BLI_path_abs(path, base);
    if (!BLI_path_is_rel(path)) {
      STRNCPY(copy.r.pic, path);
    }
  }
}

/** \} */

}  // namespace blender::angelo::settings_storage
