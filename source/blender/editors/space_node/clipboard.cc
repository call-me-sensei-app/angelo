/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup spnode
 */

#include <mutex>
#include <string>

#include "DNA_space_types.h"

#include "BLI_fileops.hh"
#include "BLI_listbase.hh"
#include "BLI_string_utf8.hh"
#include "BLI_vector_set.hh"

#include "BKE_appdir.hh"
#include "BKE_blender_copybuffer.hh"
#include "BKE_blendfile.hh"
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_query.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"
#include "BKE_main_idmap.hh"
#include "BKE_main_invariants.hh"
#include "BKE_node.hh"
#include "BKE_node_legacy_types.hh"
#include "BKE_node_runtime.hh"
#include "BKE_report.hh"

#include "BLO_readfile.hh"

#include "BLI_path_utils.hh"

#include "ED_node.hh"
#include "ED_render.hh"
#include "ED_screen.hh"

#include "RNA_access.hh"
#include "RNA_define.hh"

#include "DEG_depsgraph_build.hh"

#include "node_intern.hh"

namespace blender::ed::space_node {

/* -------------------------------------------------------------------- */
/** \name Local Utilities
 * \{ */

static void node_copybuffer_filepath_get(char filepath[FILE_MAX], size_t filepath_maxncpy)
{
  BLI_path_join(filepath, filepath_maxncpy, BKE_tempdir_base(), "copybuffer_nodes.blend");
}

struct NodeClipboardProvenance {
  std::string path;
  uint64_t dev = 0;
  uint64_t ino = 0;
  int64_t mtime = 0;
  int64_t size = 0;
  uint32_t src_owner_uid = 0;
  bool valid = false;
  bool copied_by_agent = false;
};

static std::mutex g_node_clipboard_provenance_lock;
static NodeClipboardProvenance g_node_clipboard_provenance;

static bool node_clipboard_stat_match(const char *filepath,
                                      const NodeClipboardProvenance &record)
{
  if (!record.valid || record.path != filepath) {
    return false;
  }
  BLI_stat_t st = {};
  if (BLI_stat(filepath, &st) != 0) {
    return false;
  }
  return uint64_t(st.st_dev) == record.dev && uint64_t(st.st_ino) == record.ino &&
         int64_t(st.st_mtime) == record.mtime && int64_t(st.st_size) == record.size;
}

static ID *node_tree_owner_id(bNodeTree &tree)
{
  if (tree.owner_id != nullptr) {
    return tree.owner_id;
  }
  if (tree.id.flag & ID_FLAG_EMBEDDED_DATA) {
    if (ID *owner = BKE_id_owner_get(&tree.id)) {
      return owner;
    }
  }
  return &tree.id;
}

static bool node_can_copy(const bNode &node, const bNodeTree &tree, const char **disabled_hint)
{
  return !node.typeinfo->poll_instance || node.typeinfo->poll_instance(&node, &tree, disabled_hint);
}

/** Returns the number of nodes copied. */
static int node_copy_local(bNodeTree &from_tree,
                           bNodeTree &to_tree,
                           const bool allow_duplicate_names,
                           const bool do_user_count,
                           const float2 offset,
                           const bool snap_to_grid,
                           ReportList *reports)
{
  node_select_paired(from_tree);

  Map<const bNode *, bNode *> node_map;
  Map<const bNodeSocket *, bNodeSocket *> socket_map;
  const char *disabled_hint = nullptr;

  for (bNode *node : get_selected_nodes(from_tree)) {
    if (node_can_copy(*node, to_tree, &disabled_hint)) {
      int flags = LIB_ID_COPY_DEFAULT;
      if (!do_user_count) {
        flags |= LIB_ID_CREATE_NO_USER_REFCOUNT;
      }

      bNode *new_node = bke::node_copy_with_mapping(
          &to_tree, *node, flags, std::nullopt, std::nullopt, socket_map, allow_duplicate_names);
      node_map.add_new(node, new_node);
      new_node->location[0] += offset.x;
      new_node->location[1] += offset.y;
      if (snap_to_grid) {
        new_node->location[0] = nearest_node_grid_coord(new_node->location[0]);
        new_node->location[1] = nearest_node_grid_coord(new_node->location[1]);
      }
    }
    else {
      if (disabled_hint) {
        BKE_reportf(reports,
                    RPT_ERROR,
                    "Cannot add node %s into node tree %s: %s",
                    node->name,
                    to_tree.id.name + 2,
                    disabled_hint);
      }
      else {
        BKE_reportf(reports,
                    RPT_ERROR,
                    "Cannot add node %s into node tree %s",
                    node->name,
                    to_tree.id.name + 2);
      }
    }
  }

  if (node_map.is_empty()) {
    return 0;
  }

  for (bNode *new_node : node_map.values()) {
    /* Parent pointer must be redirected to new node or detached if parent is not copied. */
    if (new_node->parent) {
      if (node_map.contains(new_node->parent)) {
        new_node->parent = node_map.lookup(new_node->parent);
      }
      else {
        bke::node_detach_node(to_tree, *new_node);
      }
    }
  }

  remap_node_pairing(to_tree, node_map);

  /* Copy links between selected nodes. */
  for (bNodeLink &link : from_tree.links) {
    BLI_assert(link.tonode);
    BLI_assert(link.fromnode);
    if (link.tonode->is_selected() && link.fromnode->is_selected()) {
      if (!node_map.contains(link.tonode) || !node_map.contains(link.fromnode)) {
        /* If copying a node fails, skip copying their links. */
        continue;
      };
      bNode *from_node = node_map.lookup(link.fromnode);
      bNode *to_node = node_map.lookup(link.tonode);

      bNodeSocket *from = bke::node_find_socket(
          *from_node, SOCK_OUT, link.fromsock->identifier_ustr());
      bNodeSocket *to = bke::node_find_socket(*to_node, SOCK_IN, link.tosock->identifier_ustr());
      if (!from || !to) {
        continue;
      }

      bNodeLink &new_link = bke::node_add_link(to_tree, *from_node, *from, *to_node, *to);
      new_link.multi_input_sort_id = link.multi_input_sort_id;
    }
  }

  to_tree.ensure_topology_cache();
  for (bNode *new_node : node_map.values()) {
    /* Update multi input socket indices in case all connected nodes weren't copied. */
    update_multi_input_indices_for_removed_links(*new_node);
  }

  /* OP1-05: Propagate CompositorNodeOutputFile directory provenance across node copies. */
  const ID *from_owner = node_tree_owner_id(from_tree);
  const ID *to_owner = node_tree_owner_id(to_tree);
  if (from_owner != nullptr && to_owner != nullptr) {
    for (bNode *new_node : node_map.values()) {
      if (new_node->type_legacy == CMP_NODE_OUTPUT_FILE && new_node->storage != nullptr) {
        const auto *file_out = static_cast<const NodeCompositorFileOutput *>(new_node->storage);
        BLI_angelo_propagate_property_provenance(from_owner->session_uid,
                                                 to_owner->session_uid,
                                                 "CompositorNodeOutputFile",
                                                 "directory",
                                                 file_out->directory);
        BLI_angelo_propagate_property_provenance(from_owner->session_uid,
                                                 to_owner->session_uid,
                                                 "CompositorNodeOutputFile",
                                                 "base_path",
                                                 file_out->directory);
      }
    }
  }

  return node_map.size();
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Copy
 * \{ */

using bke::blendfile::PartialWriteContext;

static ID *node_clipboard_link(const LibraryIDLinkCallbackData &link)
{
  if (link.cb_flag &
      (IDWALK_CB_EMBEDDED | IDWALK_CB_EMBEDDED_NOT_OWNING | IDWALK_CB_INTERNAL | IDWALK_CB_LOOPBACK))
  {
    return nullptr;
  }
  return *link.id_pointer;
}

static PartialWriteContext::IDAddOperations node_clipboard_dependency(
    LibraryIDLinkCallbackData *link, PartialWriteContext::IDAddOptions)
{
  /* A Render Layers scene is a name reference. Paste uses the destination's scene if present. */
  return (*link->id_pointer)->id_type() == ID_SCE ? PartialWriteContext::CLEAR_DEPENDENCIES :
                                                   PartialWriteContext::ADD_DEPENDENCIES;
}

static auto node_clipboard_options(const ID &id) -> PartialWriteContext::IDAddOptions
{
  return {id.id_type() == ID_SCE && !ID_IS_PACKED(&id) ? PartialWriteContext::CLEAR_DEPENDENCIES :
                                                       PartialWriteContext::NOP};
}

static void node_clipboard_visit_sources(bNodeTree &source,
                                         const bNodeTree &destination,
                                         const bke::id::BakeExportVisitor &visit)
{
  ID *owner = (source.id.flag & ID_FLAG_EMBEDDED_DATA) ? BKE_id_owner_get(&source.id) : nullptr;
  if (!owner) {
    owner = &source.id;
  }
  VectorSet<const ID *> pending;
  node_select_paired(source);
  const VectorSet<bNode *> nodes = get_selected_nodes(source);
  BKE_library_foreach_subdata_id(
      nullptr,
      owner,
      &source.id,
      [&](LibraryForeachIDData *data) {
        bool copies_nodes = false;
        for (bNode *node : nodes) {
          const char *disabled_hint = nullptr;
          if (node_can_copy(*node, destination, &disabled_hint)) {
            visit.node(*owner, node->identifier);
            bke::node_node_foreach_id(node, data);
            copies_nodes = true;
          }
        }
        if (copies_nodes) {
          source.tree_interface.foreach_id(data);
        }
      },
      [&](LibraryIDLinkCallbackData *link) {
        if (ID *id = node_clipboard_link(*link)) {
          pending.add(id);
        }
        return IDWALK_RET_NOP;
      },
      nullptr,
      IDWALK_READONLY);
  for (int64_t i = 0; i < pending.size(); i++) {
    const ID &id = *pending[i];
    visit.id(id);
    const auto options = node_clipboard_options(id);
    if (options.operations & PartialWriteContext::CLEAR_DEPENDENCIES) {
      continue;
    }
    bke::id::bake_foreach_export_dependency(id, [&](LibraryIDLinkCallbackData *link) {
      const ID *dependency = *link->id_pointer;
      if ((node_clipboard_dependency(link, options) & PartialWriteContext::ADD_DEPENDENCIES) ||
          bke::id::partial_write_keeps_packed_links(*dependency, false))
      {
        pending.add(dependency);
      }
    });
  }
}

static wmOperatorStatus node_clipboard_copy_exec(bContext *C, wmOperator *op)
{
  using namespace blender::bke::blendfile;

  Main *bmain = CTX_data_main(C);
  SpaceNode *snode = CTX_wm_space_node(C);
  bNodeTree *node_tree = snode->edittree;

  if (!node_tree) {
    return OPERATOR_CANCELLED;
  }
  PartialWriteContext copy_buffer{*bmain};
  bNodeTree *copy_tree = reinterpret_cast<bNodeTree *>(
      copy_buffer.id_create(ID_NT,
                            "Copy Tree",
                            nullptr,
                            {(PartialWriteContext::IDAddOperations::SET_FAKE_USER |
                              PartialWriteContext::IDAddOperations::SET_CLIPBOARD_MARK)}));

  STRNCPY_UTF8(copy_tree->idname, node_tree->typeinfo->idname.c_str());
  bke::node_tree_set_type(*copy_tree);
  if (!bke::id::bake_before_export([&](const bke::id::BakeExportVisitor &visit) {
        if (snode->edittree) {
          node_clipboard_visit_sources(*snode->edittree, *copy_tree, visit);
        }
      }))
  {
    return OPERATOR_CANCELLED;
  }
  node_tree = snode->edittree;
  if (!node_tree) {
    return OPERATOR_CANCELLED;
  }

  /* Copy node interface to avoid losing links to Group Input and Group Output nodes.
   * Note: this doesn't create new interface items if they don't exist. */
  /* #bNodeTreeInterface::copy_data() allocates runtime memory, so we need to free it to avoid
   * memory leak. */
  copy_tree->tree_interface.free_data();
  copy_tree->tree_interface.copy_data(node_tree->tree_interface, LIB_ID_COPY_DEFAULT);

  const int num_copied = node_copy_local(
      *node_tree, *copy_tree, true, false, float2(0), false, op->reports);
  if (num_copied == 0) {
    return OPERATOR_CANCELLED;
  }

  bool dependency_failed = false;
  auto add_tree_ids_dependencies_cb = [&](LibraryIDLinkCallbackData *cb_data) -> int {
    ID *id_src = node_clipboard_link(*cb_data);
    if (!id_src || id_src == &copy_tree->id) {
      return IDWALK_RET_NOP;
    }
    const auto options = node_clipboard_options(*id_src);
    ID *id_dst = options.operations & PartialWriteContext::CLEAR_DEPENDENCIES ?
                     copy_buffer.id_add(id_src, options) :
                     copy_buffer.id_add(id_src, options, node_clipboard_dependency);
    *cb_data->id_pointer = id_dst;
    dependency_failed = id_dst == nullptr;
    return dependency_failed ? IDWALK_RET_STOP_ITER : IDWALK_RET_NOP;
  };

  BKE_library_foreach_ID_link(
      nullptr, &copy_tree->id, add_tree_ids_dependencies_cb, nullptr, IDWALK_NOP);
  if (dependency_failed) {
    BKE_report(op->reports, RPT_ERROR, "Unable to write to copy buffer on disk.");
    return OPERATOR_CANCELLED;
  }

  char filepath[FILE_MAX];
  node_copybuffer_filepath_get(filepath, sizeof(filepath));
  if (!copy_buffer.write_as_copypaste_buffer(filepath, *op->reports)) {
    BLI_assert_unreachable();
    BKE_report(op->reports, RPT_ERROR, "Unable to write to copy buffer on disk.");
    return OPERATOR_CANCELLED;
  };

  /* OP1-05: Record source owner and agent-origin state for copybuffer_nodes.blend so
   * clipboard paste cannot launder CompositorNodeOutputFile paths into a person-owned tree. */
  const ID *src_owner = node_tree_owner_id(*node_tree);
  const uint32_t src_owner_uid = src_owner != nullptr ? src_owner->session_uid : 0;
  {
    BLI_stat_t st = {};
    const bool stat_ok = BLI_stat(filepath, &st) == 0;
    std::lock_guard<std::mutex> guard(g_node_clipboard_provenance_lock);
    g_node_clipboard_provenance.path = filepath;
    g_node_clipboard_provenance.dev = stat_ok ? uint64_t(st.st_dev) : 0;
    g_node_clipboard_provenance.ino = stat_ok ? uint64_t(st.st_ino) : 0;
    g_node_clipboard_provenance.mtime = stat_ok ? int64_t(st.st_mtime) : 0;
    g_node_clipboard_provenance.size = stat_ok ? int64_t(st.st_size) : 0;
    g_node_clipboard_provenance.src_owner_uid = src_owner_uid;
    g_node_clipboard_provenance.valid = stat_ok;
    g_node_clipboard_provenance.copied_by_agent = BLI_angelo_agent_origin_active();
  }

  BKE_reportf(op->reports, RPT_INFO, "Copied %d selected node(s)", num_copied);
  return OPERATOR_FINISHED;
}

void NODE_OT_clipboard_copy(wmOperatorType *ot)
{
  ot->name = "Copy to Clipboard";
  ot->description = "Copy the selected nodes to the internal clipboard";
  ot->idname = "NODE_OT_clipboard_copy";

  ot->exec = node_clipboard_copy_exec;
  ot->poll = ED_operator_node_active;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Paste
 * \{ */

static StringRef scene_lib_filepath(const Scene &scene)
{
  if (scene.id.lib && scene.id.lib->runtime) {
    return scene.id.lib->runtime->filepath_abs;
  }
  return "";
}

static wmOperatorStatus node_clipboard_paste_exec(bContext *C, wmOperator *op)
{
  SpaceNode *snode = CTX_wm_space_node(C);
  Main *bmain_dst = CTX_data_main(C);

  char filepath[FILE_MAX];
  node_copybuffer_filepath_get(filepath, sizeof(filepath));
  Main *bmain_src = BKE_copybuffer_read(*bmain_dst, filepath, op->reports, FILTER_ID_NT);
  if (!bmain_src) {
    BKE_report(op->reports, RPT_ERROR, "No data to paste");
    return OPERATOR_CANCELLED;
  }

  ED_preview_kill_jobs(CTX_wm_manager(C), CTX_data_main(C));

  /* We don't want to paste scenes referenced by the Render Layers node if they don't exist in the
   * destination bmain. */
  Set<std::pair<StringRef, StringRef>> dst_scenes;
  for (Scene &scene : bmain_dst->scenes) {
    /* Packed scenes are currently not needed so they are skipped.
     * TODO: Support packed scenes. */
    if (ID_IS_PACKED(&scene.id)) {
      continue;
    }
    dst_scenes.add({scene.id.name, scene_lib_filepath(scene)});
  }

  for (Scene &scene : bmain_src->scenes.items_mutable()) {
    if (ID_IS_PACKED(&scene.id)) {
      continue;
    }
    StringRef src_lib = scene_lib_filepath(scene);
    if (!src_lib.is_empty() && bmain_dst->filepath[0] != '\0' && src_lib == bmain_dst->filepath) {
      /* A scene linked from `bmain_dst` matches a local scene in `bmain_dst` during merge. */
      src_lib = "";
    }
    /* All scenes that will be added through merging the two bmains are removed. */
    if (!dst_scenes.contains({scene.id.name, src_lib})) {
      BKE_id_delete(bmain_src, &scene.id);
    }
  }

  bNodeTree *from_tree = nullptr;
  FOREACH_NODETREE_BEGIN (bmain_src, node_tree, id) {
    if (node_tree->id.flag & ID_FLAG_CLIPBOARD_MARK) {
      from_tree = node_tree;
      break;
    }
  }
  FOREACH_NODETREE_END;
  if (from_tree == nullptr) {
    BKE_report(op->reports, RPT_ERROR, "No data to paste");
    BKE_main_free(bmain_src);
    return OPERATOR_CANCELLED;
  }

  MainMergeReport merge_reports = {};
  /* We need to ensure that the source 'clipboard marked' main NodeTree is always merged into
   * destination Main, even in case there would be a name collision with an existing ID (see also
   * #158049). */
  Set<ID *> force_merge_ids = {id_cast<ID *>(from_tree)};
  /* Frees bmain_src. */
  BKE_main_merge(bmain_dst, &force_merge_ids, &bmain_src, merge_reports);

  bNodeTree *to_tree = snode->edittree;
  node_deselect_all(*to_tree);

  float2 offset(0);
  PropertyRNA *offset_prop = RNA_struct_find_property(op->ptr, "offset");
  if (RNA_property_is_set(op->ptr, offset_prop)) {
    rctf bbox;
    float2 center;
    BLI_rctf_init_minmax(&bbox);
    for (bNode *node : from_tree->all_nodes()) {
      bbox.xmin = math::min(node->location[0], bbox.xmin);
      bbox.ymin = math::min(node->location[1], bbox.ymin);

      bbox.xmax = math::max(node->location[0] + node->width, bbox.xmax);
      bbox.ymax = math::max(node->location[1] - node->height / 2, bbox.ymax);
    }
    center.x = BLI_rctf_cent_x(&bbox);
    center.y = BLI_rctf_cent_y(&bbox);

    float2 mouse_location;
    RNA_property_float_get_array(op->ptr, offset_prop, mouse_location);
    offset = mouse_location / UI_SCALE_FAC - center;
  }

  const bool snap_to_grid = CTX_data_scene(C)->toolsettings->snap_flag_node & SCE_SNAP;
  const int num_copied = node_copy_local(
      *from_tree, *snode->edittree, false, true, offset, snap_to_grid, op->reports);
  if (num_copied > 0) {
    uint32_t src_owner_uid = 0;
    bool force_taint = BLI_angelo_agent_origin_active() || BLI_angelo_file_script_wrote(filepath);
    {
      std::lock_guard<std::mutex> guard(g_node_clipboard_provenance_lock);
      if (node_clipboard_stat_match(filepath, g_node_clipboard_provenance)) {
        src_owner_uid = g_node_clipboard_provenance.src_owner_uid;
        force_taint = force_taint || g_node_clipboard_provenance.copied_by_agent;
      }
    }
    if (force_taint || src_owner_uid != 0) {
      if (const ID *to_owner = node_tree_owner_id(*snode->edittree)) {
        for (const bNode &node : from_tree->nodes) {
          if (node.type_legacy == CMP_NODE_OUTPUT_FILE && node.storage != nullptr) {
            const auto *file_out = static_cast<const NodeCompositorFileOutput *>(node.storage);
            BLI_angelo_propagate_property_provenance(src_owner_uid,
                                                     to_owner->session_uid,
                                                     "CompositorNodeOutputFile",
                                                     "directory",
                                                     file_out->directory,
                                                     force_taint);
            BLI_angelo_propagate_property_provenance(src_owner_uid,
                                                     to_owner->session_uid,
                                                     "CompositorNodeOutputFile",
                                                     "base_path",
                                                     file_out->directory,
                                                     force_taint);
          }
        }
      }
    }
  }
  BKE_id_delete(bmain_dst, &from_tree->id);

  BKE_main_ensure_invariants(*bmain_dst);
  /* Pasting nodes can create arbitrary new relations because nodes can reference IDs. */
  DEG_relations_tag_update(bmain_dst);

  return OPERATOR_FINISHED;
}

static wmOperatorStatus node_clipboard_paste_invoke(bContext *C,
                                                    wmOperator *op,
                                                    const wmEvent *event)
{
  const ARegion *region = CTX_wm_region(C);
  float2 cursor;
  ui::view2d_region_to_view(&region->v2d, event->mval[0], event->mval[1], &cursor.x, &cursor.y);
  RNA_float_set_array(op->ptr, "offset", cursor);
  return node_clipboard_paste_exec(C, op);
}

void NODE_OT_clipboard_paste(wmOperatorType *ot)
{
  ot->name = "Paste from Clipboard";
  ot->description = "Paste nodes from the internal clipboard to the active node tree";
  ot->idname = "NODE_OT_clipboard_paste";

  ot->invoke = node_clipboard_paste_invoke;
  ot->exec = node_clipboard_paste_exec;
  ot->poll = ED_operator_node_editable;

  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;

  PropertyRNA *prop = RNA_def_float_array(
      ot->srna,
      "offset",
      2,
      nullptr,
      -FLT_MAX,
      FLT_MAX,
      "Location",
      "The 2D view location for the center of the new nodes, or unchanged if not set",
      -FLT_MAX,
      FLT_MAX);
  RNA_def_property_flag(prop, PROP_SKIP_SAVE);
  RNA_def_property_flag(prop, PROP_HIDDEN);
}

/** \} */

}  // namespace blender::ed::space_node
