/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Main-thread validate-on-use live verifier for Derived and Library write roots.
 *
 * A write decision on the main thread never trusts a cached snapshot or generation counter:
 * before accepting a Derived or Library root, `live_source_confirms_root()` verifies directly
 * against CURRENT live Blender data (`G_MAIN` and `U`) that at least one live, person-authored
 * source still names that folder. Pure C++ (no Python calls, no GIL / re-entrancy), short-circuits
 * on the first matching live source, and deduplicates raw folder candidates so repeated paths across
 * many images or strips cost at most one stat.
 */

#define DNA_DEPRECATED_ALLOW

#include <algorithm>
#include <atomic>
#include <cctype>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <unordered_set>
#include <utility>

#include "BLI_listbase.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"

#include "DNA_ID.h"
#include "DNA_cachefile_types.h"
#include "DNA_collection_types.h"
#include "DNA_dynamicpaint_types.h"
#include "DNA_fluid_types.h"
#include "DNA_image_types.h"
#include "DNA_modifier_types.h"
#include "DNA_movieclip_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_pointcache_types.h"
#include "DNA_rigidbody_types.h"
#include "DNA_scene_types.h"
#include "DNA_sequence_types.h"
#include "DNA_sound_types.h"
#include "DNA_userdef_types.h"
#include "DNA_volume_types.h"

#include "BKE_global.hh"
#include "BKE_idprop.hh"
#include "BKE_main.hh"
#include "BKE_node_legacy_types.hh"
#include "BKE_pointcache.h"

#include "SEQ_sequencer.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

namespace blender::angelo_guard {
namespace {

constexpr int MAX_NODE_GROUP_DEPTH = 16;

std::mutex test_verifier_lock;
std::function<bool(const WriteRoot &)> test_verifier;
std::atomic<bool> has_test_verifier{false};

std::string_view trim_ascii(std::string_view text)
{
  while (!text.empty() && std::isspace(static_cast<unsigned char>(text.front()))) {
    text.remove_prefix(1);
  }
  while (!text.empty() && std::isspace(static_cast<unsigned char>(text.back()))) {
    text.remove_suffix(1);
  }
  return text;
}

bool has_url_scheme(const std::string_view text)
{
  const size_t colon = text.find("://");
  if (colon == std::string_view::npos || colon < 2) {
    return false;
  }
  if (!std::isalpha(static_cast<unsigned char>(text[0]))) {
    return false;
  }
  for (size_t i = 1; i < colon; ++i) {
    const unsigned char c = static_cast<unsigned char>(text[i]);
    if (!std::isalnum(c) && c != '+' && c != '-' && c != '.') {
      return false;
    }
  }
  return true;
}

std::string user_home_dir()
{
#ifdef _WIN32
  const char *home = std::getenv("USERPROFILE");
#else
  const char *home = std::getenv("HOME");
#endif
  return (home != nullptr && home[0] != '\0') ? std::string(home) : std::string();
}

std::string current_base_filepath()
{
  if (document_replaced_by_agent()) {
    return {};
  }
  const std::string doc = person_document_filepath();
  if (!doc.empty()) {
    return doc;
  }
  if (G_MAIN != nullptr) {
    const char *main_path = BKE_main_blendfile_path(G_MAIN);
    if (main_path != nullptr && main_path[0] != '\0' && !folders().agent_made(main_path)) {
      return std::string(main_path);
    }
  }
  return {};
}

class LiveRootMatcher {
 public:
  LiveRootMatcher(const WriteRoot &target, std::string base_filepath)
      : target_(target), base_filepath_(std::move(base_filepath)), home_(user_home_dir())
  {
  }

  bool check_raw(const char *raw, const bool is_dir)
  {
    return check_raw_with_base(raw, is_dir, base_filepath_, !base_filepath_.empty());
  }

  bool check_raw_for_id(const ID *id, const char *raw, const bool is_dir)
  {
    if (id != nullptr && id->lib != nullptr) {
      if (BPY_angelo_guard_derived_ineligible(&id->lib->id)) {
        return check_raw_with_base(raw, is_dir, {}, false);
      }
      const char *lib_blend = BKE_main_blendfile_path_from_library(*id->lib);
      if (lib_blend == nullptr || lib_blend[0] == '\0' || folders().agent_made(lib_blend)) {
        return check_raw_with_base(raw, is_dir, {}, false);
      }
      return check_raw_with_base(raw, is_dir, lib_blend, true);
    }
    return check_raw_with_base(raw, is_dir, base_filepath_, !base_filepath_.empty());
  }

 private:
  bool check_raw_with_base(const char *raw,
                           const bool is_dir,
                           const std::string_view base_filepath,
                           const bool has_base)
  {
    if (raw == nullptr || raw[0] == '\0') {
      return false;
    }
    const std::string_view text = trim_ascii(raw);
    if (text.empty() || text.find('\0') != std::string_view::npos || has_url_scheme(text) ||
        text.starts_with("\\\\"))
    {
      return false;
    }
    const bool trailing_sep = text.back() == '/' || text.back() == '\\';
    std::string candidate;
    if (text.starts_with("//")) {
      const std::string_view rest = text.substr(2);
      if (!has_base || base_filepath.empty() ||
          (!rest.empty() && (rest.front() == '/' || rest.front() == '\\')))
      {
        return false;
      }
      const std::string_view base_dir = git_config::parent(base_filepath);
      if (base_dir.empty()) {
        return false;
      }
      candidate = rest.empty() ? std::string(base_dir) : git_config::join(base_dir, rest);
    }
    else if (text == "~" || text.starts_with("~/") || text.starts_with("~\\")) {
      if (home_.empty()) {
        return false;
      }
      candidate = text.size() == 1 ? home_ : git_config::join(home_, text.substr(2));
    }
    else if (absolute_write_root(text)) {
      candidate.assign(text);
    }
    else {
      return false;
    }

    char normalized[FILE_MAX];
    STRNCPY(normalized, candidate.c_str());
    BLI_path_normalize_native(normalized);
    std::string norm = move_source_spelling(normalized);
#ifdef _WIN32
    std::ranges::replace(norm, '/', '\\');
#endif
    if (norm.empty()) {
      return false;
    }

    /* Non-dir RNA path: if the path itself names an existing directory it names ONLY that folder
     * (never falling through to certify its parent directory, matching write_roots_scan.py). */
    if (is_dir || trailing_sep || folder_identity(norm).has_value()) {
      return check_folder(norm);
    }
    const std::string_view parent = git_config::parent(norm);
    if (parent.empty() || parent == norm) {
      return false;
    }
    return check_folder(std::string(parent));
  }

  bool check_folder(const std::string &folder)
  {
    if (!seen_folders_.insert(key(folder)).second) {
      return false;
    }
    if (hidden_write_path(folder)) {
      return false;
    }
    const std::optional<Identity> id = folder_identity(folder);
    if (!id || *id != target_.identity) {
      return false;
    }
    const auto resolved = resolve(folder, -1, nullptr, true);
    return resolved && !hidden_write_path(*resolved) && key(*resolved) == key(target_.resolved);
  }

  const WriteRoot &target_;
  std::string base_filepath_;
  std::string home_;
  std::unordered_set<std::string> seen_folders_;
};

bool check_node_tree(LiveRootMatcher &matcher,
                     const bNodeTree *tree,
                     std::unordered_set<const bNodeTree *> &seen_trees,
                     const int depth)
{
  if (tree == nullptr || depth > MAX_NODE_GROUP_DEPTH || !seen_trees.insert(tree).second) {
    return false;
  }
  const ID *owner = tree->owner_id != nullptr ? tree->owner_id : &tree->id;
  const bool owner_originated = BPY_angelo_guard_derived_ineligible(owner) ||
                                BPY_angelo_guard_derived_ineligible(&tree->id);
  for (const bNode &node : tree->nodes) {
    if (!owner_originated && node.type_legacy == CMP_NODE_OUTPUT_FILE && node.storage != nullptr) {
      const auto *file_out = static_cast<const NodeCompositorFileOutput *>(node.storage);
      if (file_out->directory[0] != '\0' &&
          !BPY_angelo_guard_script_set(owner, "CompositorNodeOutputFile", "directory") &&
          !BPY_angelo_guard_script_set(owner, "CompositorNodeOutputFile", "base_path") &&
          matcher.check_raw_for_id(owner, file_out->directory, true))
      {
        return true;
      }
    }
    if (node.id != nullptr && GS(node.id->name) == ID_NT) {
      const auto *nested = reinterpret_cast<const bNodeTree *>(node.id);
      if (check_node_tree(matcher, nested, seen_trees, depth + 1)) {
        return true;
      }
    }
  }
  return false;
}

bool check_strips(LiveRootMatcher &matcher, const Scene &scene, const ListBaseT<Strip> &seqbase)
{
  for (const Strip &strip : seqbase) {
    const uint64_t uid = strip.runtime != nullptr ? strip.runtime->session_uid.hash() : 0;
    if (strip.data != nullptr) {
      if (strip.data->dirpath[0] != '\0') {
        if (strip.type == STRIP_TYPE_IMAGE) {
          if (!BPY_angelo_guard_strip_script_set(&scene.id, uid, "directory") &&
              matcher.check_raw_for_id(&scene.id, strip.data->dirpath, true))
          {
            return true;
          }
        }
        else if (strip.type == STRIP_TYPE_MOVIE) {
          if (!BPY_angelo_guard_strip_script_set(&scene.id, uid, "filepath") &&
              matcher.check_raw_for_id(&scene.id, strip.data->dirpath, true))
          {
            return true;
          }
        }
        else if (strip.type != STRIP_TYPE_SOUND) {
          if (!BPY_angelo_guard_strip_script_set(&scene.id, uid, "filepath") &&
              !BPY_angelo_guard_strip_script_set(&scene.id, uid, "directory") &&
              matcher.check_raw_for_id(&scene.id, strip.data->dirpath, true))
          {
            return true;
          }
        }
      }
      if (const StripProxy *proxy = strip.data->proxy) {
        if (proxy->dirpath[0] != '\0' &&
            !BPY_angelo_guard_strip_script_set(&scene.id, uid, "proxy.directory") &&
            matcher.check_raw_for_id(&scene.id, proxy->dirpath, true))
        {
          return true;
        }
        if (proxy->filename[0] != '\0' &&
            !BPY_angelo_guard_strip_script_set(&scene.id, uid, "proxy.filepath") &&
            !BPY_angelo_guard_strip_script_set(&scene.id, uid, "proxy.directory"))
        {
          char joined[FILE_MAX];
          BLI_path_join(joined, sizeof(joined), proxy->dirpath, proxy->filename);
          if (matcher.check_raw_for_id(&scene.id, joined, false)) {
            return true;
          }
        }
      }
    }
    if (strip.type == STRIP_TYPE_META && !BLI_listbase_is_empty(&strip.seqbase)) {
      if (check_strips(matcher, scene, strip.seqbase)) {
        return true;
      }
    }
  }
  return false;
}

bool check_pointcache(LiveRootMatcher &matcher, const ID *owner, const PointCache *pc)
{
  if (pc == nullptr || pc->path[0] == '\0') {
    return false;
  }
  if (BPY_angelo_guard_derived_ineligible(owner) ||
      BPY_angelo_guard_script_set(owner, "PointCache", "filepath"))
  {
    return false;
  }
  return matcher.check_raw_for_id(owner, pc->path, true);
}

bool check_live_libraries(const WriteRoot &root)
{
  LiveRootMatcher matcher(root, current_base_filepath());
  for (const bUserAssetLibrary &lib : U.asset_libraries) {
    if (BPY_angelo_guard_asset_library_script_set(&lib)) {
      continue;
    }
    if (lib.resolved_dirpath[0] != '\0' && matcher.check_raw(lib.resolved_dirpath, true)) {
      return true;
    }
    if (lib.dirpath[0] != '\0' && matcher.check_raw(lib.dirpath, true)) {
      return true;
    }
  }
  return false;
}

bool check_live_derived(const WriteRoot &root)
{
  LiveRootMatcher matcher(root, current_base_filepath());

  /* 1. Preferences File Paths (cheap: 4 strings). */
  for (const char *pref_dir : {U.renderdir, U.render_cachedir, U.textudir, U.sounddir}) {
    if (matcher.check_raw(pref_dir, true)) {
      return true;
    }
  }

  Main *bmain = G_MAIN;
  if (bmain == nullptr) {
    return false;
  }

  /* 2. Scenes: render output, bake output, compositor File Output nodes, Sequencer (per-strip!), rigidbody caches. */
  std::unordered_set<const bNodeTree *> seen_trees;
  for (const Scene &scene : bmain->scenes) {
    if (BPY_angelo_guard_derived_ineligible(&scene.id)) {
      continue;
    }
    if (scene.r.pic[0] != '\0' &&
        !BPY_angelo_guard_script_set(&scene.id, "RenderSettings", "filepath") &&
        matcher.check_raw_for_id(&scene.id, scene.r.pic, false))
    {
      return true;
    }
    if (scene.r.bake.filepath[0] != '\0' &&
        !BPY_angelo_guard_script_set(&scene.id, "BakeSettings", "filepath") &&
        matcher.check_raw_for_id(&scene.id, scene.r.bake.filepath, false))
    {
      return true;
    }
    for (const SceneCompositorEffect &effect : scene.compositor_effects) {
      if (check_node_tree(matcher, effect.node_group, seen_trees, 0)) {
        return true;
      }
    }
    if (check_node_tree(matcher, scene.compositing_node_group, seen_trees, 0) ||
        check_node_tree(matcher, scene.nodetree, seen_trees, 0))
    {
      return true;
    }
    if (const Editing *ed = scene.ed) {
      if (ed->proxy_dir[0] != '\0' &&
          !BPY_angelo_guard_script_set(&scene.id, "SequenceEditor", "proxy_dir") &&
          matcher.check_raw_for_id(&scene.id, ed->proxy_dir, true))
      {
        return true;
      }
      if (check_strips(matcher, scene, ed->seqbase)) {
        return true;
      }
    }
    if (const RigidBodyWorld *rbw = scene.rigidbody_world) {
      if (rbw->shared != nullptr) {
        if (check_pointcache(matcher, &scene.id, rbw->shared->pointcache)) {
          return true;
        }
        for (const PointCache &pc : rbw->shared->ptcaches) {
          if (check_pointcache(matcher, &scene.id, &pc)) {
            return true;
          }
        }
      }
      if (check_pointcache(matcher, &scene.id, rbw->pointcache)) {
        return true;
      }
      for (const PointCache &pc : rbw->ptcaches) {
        if (check_pointcache(matcher, &scene.id, &pc)) {
          return true;
        }
      }
    }
  }

  /* 3. Simple external file data-blocks (Images, Libraries, Sounds, MovieClips, CacheFiles, Volumes). */
  for (const Image &image : bmain->images) {
    if (!BPY_angelo_guard_derived_ineligible(&image.id) && image.filepath[0] != '\0' &&
        !BPY_angelo_guard_script_set(&image.id, "Image", "filepath") &&
        !BPY_angelo_guard_script_set(&image.id, "Image", "filepath_raw") &&
        matcher.check_raw_for_id(&image.id, image.filepath, false))
    {
      return true;
    }
  }
  for (const Library &lib : bmain->libraries) {
    if (!BPY_angelo_guard_derived_ineligible(&lib.id) && lib.filepath[0] != '\0' &&
        !BPY_angelo_guard_script_set(&lib.id, "Library", "filepath") &&
        matcher.check_raw_for_id(&lib.id, lib.filepath, false))
    {
      return true;
    }
  }
  for (const bSound &sound : bmain->sounds) {
    if (!BPY_angelo_guard_derived_ineligible(&sound.id) && sound.filepath[0] != '\0' &&
        !BPY_angelo_guard_script_set(&sound.id, "Sound", "filepath") &&
        matcher.check_raw_for_id(&sound.id, sound.filepath, false))
    {
      return true;
    }
  }
  for (const MovieClip &clip : bmain->movieclips) {
    if (!BPY_angelo_guard_derived_ineligible(&clip.id) && clip.filepath[0] != '\0' &&
        !BPY_angelo_guard_script_set(&clip.id, "MovieClip", "filepath") &&
        matcher.check_raw_for_id(&clip.id, clip.filepath, false))
    {
      return true;
    }
  }
  for (const CacheFile &cf : bmain->cachefiles) {
    if (!BPY_angelo_guard_derived_ineligible(&cf.id) && cf.filepath[0] != '\0' &&
        !BPY_angelo_guard_script_set(&cf.id, "CacheFile", "filepath") &&
        matcher.check_raw_for_id(&cf.id, cf.filepath, false))
    {
      return true;
    }
  }
  for (const Volume &vol : bmain->volumes) {
    if (!BPY_angelo_guard_derived_ineligible(&vol.id) && vol.filepath[0] != '\0' &&
        !BPY_angelo_guard_script_set(&vol.id, "Volume", "filepath") &&
        matcher.check_raw_for_id(&vol.id, vol.filepath, false))
    {
      return true;
    }
  }

  /* 4. Standalone node groups containing Compositor File Output nodes. */
  for (const bNodeTree &group : bmain->nodetrees) {
    if (check_node_tree(matcher, &group, seen_trees, 0)) {
      return true;
    }
  }

  /* 5. Object modifiers & point caches. */
  for (Object &ob : bmain->objects) {
    if (BPY_angelo_guard_derived_ineligible(&ob.id)) {
      continue;
    }
    for (const ModifierData &md : ob.modifiers) {
      if (md.type == eModifierType_Fluid) {
        const auto &fmd = reinterpret_cast<const FluidModifierData &>(md);
        if (fmd.domain != nullptr && fmd.domain->cache_directory[0] != '\0' &&
            !BPY_angelo_guard_script_set(&ob.id, "FluidDomainSettings", "cache_directory") &&
            matcher.check_raw_for_id(&ob.id, fmd.domain->cache_directory, true))
        {
          return true;
        }
      }
      else if (md.type == eModifierType_MeshCache) {
        const auto &mcmd = reinterpret_cast<const MeshCacheModifierData &>(md);
        if (mcmd.filepath[0] != '\0' &&
            !BPY_angelo_guard_script_set(&ob.id, "MeshCacheModifier", "filepath") &&
            matcher.check_raw_for_id(&ob.id, mcmd.filepath, false))
        {
          return true;
        }
      }
      else if (md.type == eModifierType_MeshSequenceCache) {
        const auto &mscmd = reinterpret_cast<const MeshSeqCacheModifierData &>(md);
        if (const CacheFile *cf = mscmd.cache_file) {
          if (!BPY_angelo_guard_derived_ineligible(&cf->id) && cf->filepath[0] != '\0' &&
              !BPY_angelo_guard_script_set(&cf->id, "CacheFile", "filepath") &&
              matcher.check_raw_for_id(&cf->id, cf->filepath, false))
          {
            return true;
          }
        }
      }
      else if (md.type == eModifierType_Ocean) {
        const auto &omd = reinterpret_cast<const OceanModifierData &>(md);
        if (omd.cachepath[0] != '\0' &&
            !BPY_angelo_guard_script_set(&ob.id, "OceanModifier", "filepath") &&
            matcher.check_raw_for_id(&ob.id, omd.cachepath, true))
        {
          return true;
        }
      }
      else if (md.type == eModifierType_Nodes) {
        const auto &nmd = reinterpret_cast<const NodesModifierData &>(md);
        if (nmd.bake_directory != nullptr && nmd.bake_directory[0] != '\0' &&
            !BPY_angelo_guard_script_set(&ob.id, "NodesModifier", "bake_directory") &&
            matcher.check_raw_for_id(&ob.id, nmd.bake_directory, true))
        {
          return true;
        }
        for (int i = 0; i < nmd.bakes_num; ++i) {
          const char *dir = nmd.bakes[i].directory;
          if (dir != nullptr && dir[0] != '\0' &&
              !BPY_angelo_guard_script_set(&ob.id, "NodesModifierBake", "directory") &&
              matcher.check_raw_for_id(&ob.id, dir, true))
          {
            return true;
          }
        }
      }
      else if (md.type == eModifierType_DynamicPaint) {
        const auto &dpmd = reinterpret_cast<const DynamicPaintModifierData &>(md);
        if (dpmd.canvas != nullptr) {
          for (const DynamicPaintSurface &surface : dpmd.canvas->surfaces) {
            if (surface.image_output_path[0] != '\0' &&
                !BPY_angelo_guard_script_set(&ob.id, "DynamicPaintSurface", "image_output_path") &&
                matcher.check_raw_for_id(&ob.id, surface.image_output_path, true))
            {
              return true;
            }
          }
        }
      }
    }
    ListBaseT<PTCacheID> pidlist = {nullptr, nullptr};
    BKE_ptcache_ids_from_object(&pidlist, &ob, nullptr, 0);
    bool pc_hit = false;
    for (const PTCacheID &pid : pidlist) {
      if (check_pointcache(matcher, &ob.id, pid.cache)) {
        pc_hit = true;
        break;
      }
      if (pid.ptcaches != nullptr) {
        for (const PointCache &pc : *pid.ptcaches) {
          if (check_pointcache(matcher, &ob.id, &pc)) {
            pc_hit = true;
            break;
          }
        }
        if (pc_hit) {
          break;
        }
      }
    }
    BLI_freelistN(&pidlist);
    if (pc_hit) {
      return true;
    }
  }

  /* 6. Collection exporters. */
  for (const Collection &col : bmain->collections) {
    if (BPY_angelo_guard_derived_ineligible(&col.id)) {
      continue;
    }
    for (const CollectionExport &exporter : col.exporters) {
      if (exporter.export_properties == nullptr) {
        continue;
      }
      for (const auto &[prop_name, is_dir] :
           {std::pair<const char *, bool>{"filepath", false}, {"directory", true}})
      {
        const IDProperty *prop = IDP_GetPropertyFromGroup(exporter.export_properties, prop_name);
        if (prop != nullptr && prop->type == IDP_STRING) {
          const char *val = IDP_string_get(prop);
          if (val != nullptr && val[0] != '\0' &&
              !BPY_angelo_guard_script_set(&col.id, "CollectionExport", prop_name) &&
              !BPY_angelo_guard_script_set(&col.id, "PropertyGroup", prop_name) &&
              !BPY_angelo_guard_script_set(&col.id, "OperatorProperties", prop_name) &&
              !BPY_angelo_guard_script_set(&col.id, "IDPropertyWrapPtr", prop_name) &&
              matcher.check_raw_for_id(&col.id, val, is_dir))
          {
            return true;
          }
        }
      }
    }
  }

  return false;
}

}  // namespace

void set_write_root_live_verifier_for_test(std::function<bool(const WriteRoot &)> verifier)
{
  const std::lock_guard lock(test_verifier_lock);
  test_verifier = std::move(verifier);
  has_test_verifier.store(static_cast<bool>(test_verifier), std::memory_order_release);
}

bool live_source_confirms_root(const WriteRoot &root)
{
  if (has_test_verifier.load(std::memory_order_acquire)) {
    std::function<bool(const WriteRoot &)> fn;
    {
      const std::lock_guard lock(test_verifier_lock);
      fn = test_verifier;
    }
    if (fn) {
      return fn(root);
    }
  }
  if (!live_validation_active()) {
    return true;
  }
  if (root.kind == WriteRootKind::Library) {
    return check_live_libraries(root);
  }
  if (root.kind == WriteRootKind::Derived) {
    return check_live_derived(root);
  }
  return true;
}

}  // namespace blender::angelo_guard
