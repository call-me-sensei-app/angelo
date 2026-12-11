/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * What an agent script set (doc/angelo/script_confinement.rst, "Output paths in data"; the re-read of f9f24cc6ffd,
 * round 3: the data decides, not the place).
 *
 * Blender's writers build an output path from data (a render's pattern and its views' suffixes, a bake's and a
 * cache's names, a node's folder and file name) and run unconfined, later. So the data is tagged where it is set:
 * - every property a confined thread sets, by data-block and property for diagnostics. Only writer inputs
 *   also record an instance and every value stored there with the chat that stored it;
 * - every data-block that gets its session uid on a confined thread when made or copied, or read (an open, append
 *   or link) from a .blend that is script-made (`BKE_lib_libblock_session_uid_ensure`): everything it holds is the
 *   script's. A person's own project a script opens stays the person's.
 * Marked inputs are checked in the writer gate. Records live for the process. Writers ask from job threads.
 */

#include <Python.h>

#include <cstdint>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"
#include "BLI_function_ref.hh"
#include "BLI_listbase.hh"
#include "BLI_set.hh"

#include "DNA_ID.h"
#include "DNA_scene_types.h"
#include "DNA_sequence_types.h"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"
#include "RNA_types.hh"

#include "SEQ_sequencer.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_value_history.hh"
#include "bpy_angelo_guard_confine_writer_restore.hh"
#include "bpy_rna.hh"

namespace blender::angelo_guard {

namespace {

using angelo_writers::Property;
using angelo_writers::PropertyEditKind;

std::mutex tagged_lock;
std::unordered_map<uint32_t, int> originated;
std::unordered_set<uint32_t> agent_loaded_ids; /* IDs loaded from any .blend while agent origin was active (OP1-06). */
std::unordered_set<const void *> tainted_asset_libraries; /* bUserAssetLibrary * added/edited by agent (OP1-01). */
std::unordered_map<uint32_t, RawSet<std::string>> set_on_owner;
std::unordered_map<uint64_t, int> strip_originated; /* Strip session uid -> chat identity (0 for modal/restored). */
std::unordered_map<uint64_t, std::unordered_map<std::string, int>>
    strip_prop_origin; /* strip session uid -> (prop -> chat identity, or NOT_STEERED for person), O(1) lookup/copy (OP1-29). */

constexpr uint64_t STRIP_PROV_MAGIC = uint64_t(1) << 63;
constexpr uint64_t STRIP_PROV_ORIGINATED = uint64_t(1) << 0;
constexpr const char *STRIP_PROV_PROPS[] = {
    "directory",
    "filepath",
    "sound",
    "proxy.directory",
    "proxy.filepath",
};

/* Owner session uid -> declared property -> stable instance key. */
std::unordered_map<uint32_t, std::unordered_map<Property, WriterPropertySetters>> properties_set;

struct PropertyEdit {
  WriterPropertySetters *setters = nullptr;
  PropertyRNA *rna_property;
  Property property;
  PropertyEditKind kind;
  int chat;
  std::string before_instance;
  std::optional<WriterValueDigest> before_store;
  std::optional<WriterValueDigest> before_update = std::nullopt;
  bool accepted_store = true;
};

/* The setter and its RNA update are separate calls. Keep the declaration pending across the handoff. */
struct PendingStore {
  std::unique_ptr<PropertyEdit> edit;
  const void *data; /* Identity for matching only. It may already have been freed when the store is settled. */
  uint32_t uid;
  std::string instance;
  std::optional<WriterValueDigest> observed;
  bool accepted;
};
thread_local std::optional<PendingStore> pending_store;

auto canonical_name(std::string_view type, std::string_view identifier)
{
  /* Each alias writes the same DNA field as the writer's declaration. */
  if (identifier == "filepath_raw" && type == "Image") {
    identifier = "filepath";
  }
  else if (identifier == "camera_suffix" && type == "SceneRenderView") {
    identifier = "file_suffix";
  }
  if (type == "PointCacheItem") {
    type = "PointCache";
  }
  return std::pair(type, identifier);
}

std::string property_key(const char *type, const char *identifier)
{
  const auto [name, prop] = canonical_name(type, identifier);
  std::string key(name);
  key += '/';
  key += prop;
  return key;
}

static const Strip *find_strip_owning_proxy(const ListBaseT<Strip> &seqbase,
                                            const StripProxy *proxy)
{
  for (const Strip &strip : seqbase) {
    if (strip.data != nullptr && strip.data->proxy == proxy) {
      return &strip;
    }
    if (strip.type == STRIP_TYPE_META && !BLI_listbase_is_empty(&strip.seqbase)) {
      if (const Strip *nested = find_strip_owning_proxy(strip.seqbase, proxy)) {
        return nested;
      }
    }
  }
  return nullptr;
}

static int strip_script_chat_locked(const ID *scene, const uint64_t strip_uid, const char *prop)
{
  if (scene != nullptr) {
    if (const auto made = originated.find(scene->session_uid); made != originated.end()) {
      return made->second;
    }
  }
  if (strip_uid == 0) {
    return angelo_writers::NOT_STEERED;
  }
  if (prop != nullptr && prop[0] != '\0') {
    if (const auto strip_it = strip_prop_origin.find(strip_uid);
        strip_it != strip_prop_origin.end())
    {
      if (const auto prop_it = strip_it->second.find(prop); prop_it != strip_it->second.end()) {
        return prop_it->second;
      }
    }
  }
  if (const auto orig_it = strip_originated.find(strip_uid); orig_it != strip_originated.end()) {
    return orig_it->second;
  }
  return angelo_writers::NOT_STEERED;
}

static bool strip_script_set_locked(const ID *scene, const uint64_t strip_uid, const char *prop)
{
  return strip_script_chat_locked(scene, strip_uid, prop) != angelo_writers::NOT_STEERED;
}

}  // namespace

Property writer_property_for_set(const std::string_view type, const std::string_view identifier)
{
  using PropertyMap = std::unordered_map<std::string_view, Property>;
  static const auto registry = [] {
    std::unordered_map<std::string_view, PropertyMap> by_type;
    for (int i = int(Property::UnknownPath) + 1; i < int(Property::Count); i++) {
      const Property property = Property(i);
      const auto [type, prop] = angelo_writers::property_name(property);
      by_type[type].emplace(prop, property);
    }
    return by_type;
  }();
  const auto [name, prop] = canonical_name(type, identifier);
  const auto group = registry.find(name);
  if (group != registry.end()) {
    const auto found = group->second.find(prop);
    if (found != group->second.end()) {
      return found->second;
    }
  }
  return Property::None;
}

/** Whether the .blend `source` is script-made: a confined region authored this very file (C's change record, by
 * identity and path, never by its bytes: a script's backup copy leaves the person's original theirs), or it lies
 * where Angelo's own writers may write (staging, downloads, Angelo's folders: `may_write`). A file elsewhere
 * is the person's: data a script opened, appended or linked from it is the person's, as if they had opened it (the
 * coordinator's ruling on the re-read of f9f24cc6ffd). Answered once per file a thread reads. */
bool source_is_scripts(const char *source)
{
  if (source == nullptr) {
    return true; /* Made or copied, not read: the script's own. */
  }
  /* Cached per file and its identity (a script can rewrite or move a file onto a name read before). */
  BLI_stat_t info = {};
  const bool exists = source[0] != '\0' && lookup_stat(source, &info) == 0;
  const std::string identity = std::string(source) + "|" + std::to_string(uint64_t(info.st_dev)) + "|" +
                               std::to_string(uint64_t(info.st_ino)) + "|" + std::to_string(int64_t(info.st_mtime)) +
                               "|" + std::to_string(int64_t(info.st_size));
  static thread_local std::string last_identity;
  static thread_local bool last_answer = false;
  if (exists && last_identity == identity) {
    return last_answer;
  }
  last_identity = exists ? identity : std::string();
  last_answer = source[0] != '\0' && (folders().script_wrote(source) || may_write(source));
  return last_answer;
}

void script_id_made(const unsigned int session_uid, const char *source_file)
{
  if (!source_is_scripts(source_file)) {
    /* OP1-06: IDs read from a person's .blend during an agent-originated open/append/link keep
     * person authorship for native writers, but are ineligible to derive new S1 write roots. */
    std::lock_guard<std::mutex> guard(tagged_lock);
    agent_loaded_ids.insert(uint32_t(session_uid));
    return;
  }
  const int chat = chat_identity_of(code_run_chat());
  std::lock_guard<std::mutex> guard(tagged_lock);
  originated.emplace(uint32_t(session_uid), chat); /* Made once: its maker's. */
}

static Property note_property(const PointerRNA &ptr, const char *identifier, const bool updating)
{
  std::lock_guard guard(tagged_lock);
  auto *history = updating ? nullptr : &set_on_owner[ptr.owner_id->session_uid];
  Property property = Property::None;
  for (StructRNA *type = ptr.type; type != nullptr; type = RNA_struct_base(type)) {
    const char *name = RNA_struct_identifier(type);
    if (history) {
      history->add(property_key(name, identifier));
    }
    if (property == Property::None) {
      property = writer_property_for_set(name, identifier);
    }
  }
  return property;
}

void script_property_set(const PointerRNA &ptr, const char *identifier)
{
  if (ptr && ptr.owner_id && identifier) {
    note_property(ptr, identifier, false);
  }
}

void script_native_property_set(const unsigned int owner_session_uid,
                                const void *struct_type,
                                const char *identifier)
{
  if (owner_session_uid == 0 || struct_type == nullptr || identifier == nullptr) {
    return;
  }
  std::lock_guard guard(tagged_lock);
  auto &history = set_on_owner[uint32_t(owner_session_uid)];
  for (StructRNA *type = static_cast<StructRNA *>(const_cast<void *>(struct_type));
       type != nullptr;
       type = RNA_struct_base(type))
  {
    history.add(property_key(RNA_struct_identifier(type), identifier));
  }
}

static void commit_property_edit(const PropertyEdit &edit,
                                 const std::string &instance,
                                 const std::optional<WriterValueDigest> &observed,
                                 const bool accepted)
{
  std::lock_guard guard(tagged_lock);
  const bool same_instance = instance == edit.before_instance;
  const bool unchanged = same_instance && observed && observed == edit.before_store;
  if (accepted || !unchanged) {
    ValueHistory &history = edit.setters->instances.lookup_or_add_default(instance);
    std::optional<uint64_t> voted_value;
    if (accepted && observed) {
      /* Every accepted value votes during the call. Only its runner can explicitly restore an entry vote. */
      voted_value = value_fingerprint(*observed);
      history.record_vote(*voted_value, edit.chat);
    }
    else {
      history.record_rejection(observed);
    }
    WriterRestoreScope::store_committed(*edit.setters, instance, history, edit.chat, voted_value);
  }
  --edit.setters->pending;
  ++edit.setters->revision;
}

void finish_pending_writer_store()
{
  /* A native caller may omit the update. Commit the value captured by the setter without reading Blender data. */
  if (pending_store) {
    const auto store = std::exchange(pending_store, std::nullopt);
    commit_property_edit(*store->edit, store->instance, store->observed, store->accepted);
  }
}

void *script_property_edit_begin(const PointerRNA &ptr, const char *identifier, const PropertyEditKind kind)
{
  if (!ptr || !ptr.owner_id || !identifier) {
    return nullptr;
  }
  const bool updating = kind == PropertyEditKind::Update;
  const Property property = note_property(ptr, identifier, updating);
  if (property == Property::None) {
    return nullptr;
  }
  const uint32_t uid = ptr.owner_id->session_uid;
  const int chat = chat_identity_of(code_run_chat());
  if (updating) {
    if (pending_store && pending_store->data == ptr.data && pending_store->uid == uid &&
        pending_store->edit->property == property && pending_store->edit->chat == chat)
    {
      PointerRNA current = ptr;
      if (writer_property_value(current, pending_store->edit->rna_property) == pending_store->observed &&
          writer_instance_key(ptr) == pending_store->instance)
      {
        auto edit = std::move(pending_store->edit);
        edit->kind = kind;
        edit->before_update = pending_store->observed;
        edit->accepted_store = pending_store->accepted;
        pending_store.reset();
        return edit.release();
      }
    }
    finish_pending_writer_store();
    return nullptr;
  }

  finish_pending_writer_store();
  const auto [type, prop] = angelo_writers::property_name(property);
  StructRNA *rna_type = RNA_struct_find(type);
  PropertyRNA *rna_prop = rna_type ? RNA_struct_type_find_property(rna_type, prop) : nullptr;
  PointerRNA current = ptr;
  auto edit = std::make_unique<PropertyEdit>(PropertyEdit{
      .rna_property = rna_prop,
      .property = property,
      .kind = kind,
      .chat = chat,
      .before_instance = writer_instance_key(ptr),
      .before_store = writer_property_value(current, rna_prop),
  });
  /* The store can change the instance key. Withhold authority on the declaration for this owner. */
  std::unique_lock guard(tagged_lock);
  edit->setters = &properties_set[uid][property];
  ++edit->setters->pending;
  ++edit->setters->revision;
  const PointerRNA declared(ptr.owner_id, rna_type, ptr.data);
  WriterRestoreScope::store_started(
      *edit->setters, chat, declared, rna_prop, edit->before_instance, edit->before_store, std::move(guard));
  return edit.release();
}

bool script_property_edit_end(void *token,
                              const PointerRNA &ptr,
                              const bool accepted,
                              const angelo_writers::PropertyValue *requested)
{
  std::unique_ptr<PropertyEdit> edit(static_cast<PropertyEdit *>(token));
  PointerRNA current = ptr;
  const auto observed = writer_property_value(current, edit->rna_property);
  std::string instance = writer_instance_key(ptr);
  const bool reverted = edit->kind == PropertyEditKind::Update && instance == edit->before_instance &&
                        observed == edit->before_store && observed != edit->before_update;
  const bool declined = accepted && requested && observed && observed == edit->before_store &&
                        writer_requested_value(*requested) != observed;
  const bool effective = accepted && edit->accepted_store && !reverted && !declined;
  if (edit->kind == PropertyEditKind::StoreWithUpdate) {
    finish_pending_writer_store();
    pending_store.emplace(PendingStore{std::move(edit),
                                       ptr.data,
                                       ptr.owner_id->session_uid,
                                       std::move(instance),
                                       observed,
                                       effective});
    return true;
  }
  commit_property_edit(*edit, instance, observed, effective);
  return false;
}

static const ID *owner_from_arg(PyObject *object)
{
  const PointerRNA *ptr = pyrna_struct_as_ptr(object, RNA_ID);
  if (ptr == nullptr) {
    return nullptr;
  }
  if (ptr->data == nullptr) {
    PyErr_SetString(PyExc_ValueError, "The owner is missing its Blender ID data");
  }
  return static_cast<const ID *>(ptr->data);
}

PyObject *guard_script_set(PyObject * /*self*/, PyObject *args)
{
  PyObject *owner_arg;
  const char *type = nullptr;
  const char *identifier = nullptr;
  if (!PyArg_ParseTuple(args, "Oss:script_set", &owner_arg, &type, &identifier)) {
    return nullptr;
  }
  const ID *owner = owner_from_arg(owner_arg);
  if (owner == nullptr) {
    return nullptr;
  }
  return PyBool_FromLong(BPY_angelo_guard_script_set(owner, type, identifier));
}

PyObject *guard_script_originated(PyObject * /*self*/, PyObject *arg)
{
  const ID *owner = owner_from_arg(arg);
  if (owner == nullptr) {
    return nullptr;
  }
  return PyBool_FromLong(BPY_angelo_guard_script_originated(owner));
}

PyObject *guard_derived_ineligible(PyObject * /*self*/, PyObject *arg)
{
  const ID *owner = owner_from_arg(arg);
  if (owner == nullptr) {
    return nullptr;
  }
  return PyBool_FromLong(BPY_angelo_guard_derived_ineligible(owner));
}

PyObject *guard_asset_library_script_set(PyObject * /*self*/, PyObject *arg)
{
  const PointerRNA *ptr = pyrna_struct_as_ptr(arg, RNA_UserAssetLibrary);
  if (ptr == nullptr) {
    return nullptr;
  }
  return PyBool_FromLong(BPY_angelo_guard_asset_library_script_set(ptr->data));
}

void asset_library_origin_set(const void *library, const bool is_agent)
{
  if (library == nullptr) {
    return;
  }
  std::lock_guard<std::mutex> guard(tagged_lock);
  if (is_agent) {
    tainted_asset_libraries.insert(library);
  }
  else {
    tainted_asset_libraries.erase(library);
  }
}

void asset_library_origin_forget(const void *library)
{
  if (library == nullptr) {
    return;
  }
  std::lock_guard<std::mutex> guard(tagged_lock);
  tainted_asset_libraries.erase(library);
}

bool id_script_originated(const unsigned int session_uid)
{
  if (session_uid == 0) {
    return false;
  }
  std::lock_guard<std::mutex> guard(tagged_lock);
  return originated.count(uint32_t(session_uid)) != 0;
}

void script_owner_property_propagate(const unsigned int src_uid,
                                     const unsigned int dst_uid,
                                     const char *struct_name,
                                     const char *identifier,
                                     const char *value_str,
                                     const bool force_taint)
{
  if (dst_uid == 0 || struct_name == nullptr || identifier == nullptr) {
    return;
  }
  const bool active = BLI_angelo_agent_origin_active();
  const Property prop = writer_property_for_set(struct_name, identifier);
  const std::string key = property_key(struct_name, identifier);
  std::optional<WriterValueDigest> value_digest;
  if (value_str != nullptr && value_str[0] != '\0') {
    value_digest = writer_requested_value(
        angelo_writers::PropertyValue{std::string_view(value_str)});
  }
  StructRNA *base_type = RNA_struct_find(struct_name);
  const int chat = active ? chat_identity_of(code_run_chat()) : 0;

  std::lock_guard<std::mutex> guard(tagged_lock);
  bool should_propagate = active || force_taint;
  if (!should_propagate && src_uid != 0) {
    if (originated.count(uint32_t(src_uid)) != 0 ||
        agent_loaded_ids.count(uint32_t(src_uid)) != 0)
    {
      should_propagate = true;
    }
    else if (const auto hist = set_on_owner.find(uint32_t(src_uid));
             hist != set_on_owner.end() && hist->second.contains(key))
    {
      should_propagate = true;
    }
    else if (prop != Property::None) {
      if (const auto props = properties_set.find(uint32_t(src_uid));
          props != properties_set.end() && props->second.find(prop) != props->second.end())
      {
        should_propagate = true;
      }
    }
  }
  if (!should_propagate) {
    return;
  }
  auto &dst_history = set_on_owner[uint32_t(dst_uid)];
  if (base_type != nullptr) {
    for (StructRNA *type = base_type; type != nullptr; type = RNA_struct_base(type)) {
      dst_history.add(property_key(RNA_struct_identifier(type), identifier));
    }
  }
  else {
    dst_history.add(key);
  }
  if (prop != Property::None) {
    WriterPropertySetters &dst_setters = properties_set[uint32_t(dst_uid)][prop];
    ValueHistory &dst_val_history = dst_setters.instances.lookup_or_add_default(
        unidentified_writer_instance);
    if (value_digest) {
      dst_val_history.record_vote(value_fingerprint(*value_digest), chat);
    }
    else {
      dst_val_history.record_rejection(std::nullopt);
    }
    ++dst_setters.revision;
  }
}

bool file_script_wrote(const char *filepath)
{
  return filepath != nullptr && filepath[0] != '\0' && folders().script_wrote(filepath);
}

void strip_provenance_set(const uint64_t strip_uid, const char *prop, const bool is_agent)
{
  if (strip_uid == 0) {
    return;
  }
  const int chat = is_agent ? (confined_now() ? chat_identity_of(code_run_chat()) : 0) :
                              angelo_writers::NOT_STEERED;
  std::lock_guard<std::mutex> guard(tagged_lock);
  if (prop == nullptr || prop[0] == '\0') {
    if (is_agent) {
      strip_originated[strip_uid] = chat;
    }
    else {
      strip_originated.erase(strip_uid);
    }
    return;
  }
  strip_prop_origin[strip_uid][prop] = chat;
}

void strip_provenance_copy(const uint64_t src_uid, const uint64_t dst_uid)
{
  if (src_uid == 0 || dst_uid == 0 || src_uid == dst_uid) {
    return;
  }
  std::lock_guard<std::mutex> guard(tagged_lock);
  if (const auto orig_it = strip_originated.find(src_uid); orig_it != strip_originated.end()) {
    strip_originated[dst_uid] = orig_it->second;
  }
  if (const auto found = strip_prop_origin.find(src_uid); found != strip_prop_origin.end()) {
    auto &dst_map = strip_prop_origin[dst_uid];
    for (const auto &[prop, val] : found->second) {
      dst_map[prop] = val;
    }
  }
}

uint64_t strip_provenance_snapshot(const uint64_t strip_uid)
{
  if (strip_uid == 0) {
    return 0;
  }
  std::lock_guard<std::mutex> guard(tagged_lock);
  uint64_t bits = STRIP_PROV_MAGIC;
  if (strip_originated.count(strip_uid) != 0) {
    bits |= STRIP_PROV_ORIGINATED;
  }
  if (const auto found = strip_prop_origin.find(strip_uid); found != strip_prop_origin.end()) {
    for (size_t i = 0; i < std::size(STRIP_PROV_PROPS); ++i) {
      if (const auto prop_it = found->second.find(STRIP_PROV_PROPS[i]);
          prop_it != found->second.end())
      {
        bits |= uint64_t(1) << (1 + 2 * i);
        if (prop_it->second != angelo_writers::NOT_STEERED) {
          bits |= uint64_t(1) << (2 + 2 * i);
        }
      }
    }
  }
  return bits;
}

void strip_provenance_restore(const uint64_t strip_uid, const uint64_t bits)
{
  if (strip_uid == 0 || (bits & STRIP_PROV_MAGIC) == 0) {
    return;
  }
  std::lock_guard<std::mutex> guard(tagged_lock);
  if ((bits & STRIP_PROV_ORIGINATED) != 0) {
    strip_originated[strip_uid] = 0;
    BLI_fileops_strip_taint_any.store(true, std::memory_order_relaxed);
  }
  else {
    strip_originated.erase(strip_uid);
  }
  std::unordered_map<std::string, int> restored;
  for (size_t i = 0; i < std::size(STRIP_PROV_PROPS); ++i) {
    if ((bits & (uint64_t(1) << (1 + 2 * i))) != 0) {
      const bool is_agent = (bits & (uint64_t(1) << (2 + 2 * i))) != 0;
      restored[STRIP_PROV_PROPS[i]] = is_agent ? 0 : angelo_writers::NOT_STEERED;
      if (is_agent) {
        BLI_fileops_strip_taint_any.store(true, std::memory_order_relaxed);
      }
    }
  }
  if (restored.empty()) {
    strip_prop_origin.erase(strip_uid);
  }
  else {
    strip_prop_origin[strip_uid] = std::move(restored);
  }
}

void strip_provenance_prune(const uint64_t *keep_uids, const size_t keep_count)
{
  std::unordered_set<uint64_t> keep;
  keep.reserve(keep_count);
  for (size_t i = 0; i < keep_count; ++i) {
    if (keep_uids[i] != 0) {
      keep.insert(keep_uids[i]);
    }
  }
  std::lock_guard<std::mutex> guard(tagged_lock);
  std::erase_if(strip_originated,
                [&](const auto &entry) { return keep.count(entry.first) == 0; });
  std::erase_if(strip_prop_origin,
                [&](const auto &entry) { return keep.count(entry.first) == 0; });
}

PyObject *guard_strip_script_set(PyObject * /*self*/, PyObject *args)
{
  PyObject *strip_arg = nullptr;
  const char *prop = nullptr;
  if (!PyArg_ParseTuple(args, "O|z:strip_script_set", &strip_arg, &prop)) {
    return nullptr;
  }
  const PointerRNA *ptr = pyrna_struct_as_ptr(strip_arg, RNA_Strip);
  if (ptr == nullptr) {
    return nullptr;
  }
  if (ptr->data == nullptr) {
    PyErr_SetString(PyExc_ValueError, "The strip is missing its Blender Strip data");
    return nullptr;
  }
  const Strip *strip = static_cast<const Strip *>(ptr->data);
  const uint64_t uid = strip->runtime != nullptr ? strip->runtime->session_uid.hash() : 0;
  return PyBool_FromLong(BPY_angelo_guard_strip_script_set(ptr->owner_id, uid, prop));
}

}  // namespace blender::angelo_guard

namespace blender {

using namespace angelo_guard;

bool BPY_angelo_guard_script_originated(const ID *id)
{
  if (id == nullptr) {
    return false;
  }
  std::lock_guard<std::mutex> guard(tagged_lock);
  return originated.count(id->session_uid) != 0;
}

bool BPY_angelo_guard_derived_ineligible(const ID *id)
{
  if (id == nullptr) {
    return false;
  }
  std::lock_guard<std::mutex> guard(tagged_lock);
  return originated.count(id->session_uid) != 0 ||
         agent_loaded_ids.count(id->session_uid) != 0;
}

bool BPY_angelo_guard_asset_library_script_set(const void *library)
{
  if (library == nullptr) {
    return false;
  }
  std::lock_guard<std::mutex> guard(tagged_lock);
  return tainted_asset_libraries.count(library) != 0;
}

static int script_value_vote(const ID *owner,
                             const angelo_writers::Input &input,
                             FunctionRef<const void *()> original_data,
                             std::unique_lock<std::mutex> &guard)
{
  using namespace angelo_writers;
  if (input.data == nullptr || input.property == Property::None) {
    return NOT_STEERED;
  }
  const auto properties = properties_set.find(owner->session_uid);
  if (properties == properties_set.end()) {
    return NOT_STEERED;
  }
  const auto property = properties->second.find(input.property);
  if (property == properties->second.end()) {
    return NOT_STEERED;
  }
  const WriterPropertySetters &setters = property->second;
  if (setters.pending) {
    return 0;
  }
  const uint64_t revision = setters.revision;
  /* Resolve RNA ownership outside the lock. Records are never erased, so map rehashing
   * during the walk cannot invalidate the reference to this property's setters. */
  guard.unlock();
  StructRNA *type = RNA_struct_find(input.type);
  if (type == nullptr) {
    guard.lock();
    return INVALID_INPUT;
  }
  PointerRNA ptr(const_cast<ID *>(owner), type, const_cast<void *>(input.data));
  /* The evaluated copy may already hold an expanded or normalized version of the RNA value. */
  if (original_data) {
    if (const void *data = original_data()) {
      ptr = PointerRNA(const_cast<ID *>(owner), type, const_cast<void *>(data));
    }
  }
  const std::string instance = writer_instance_key(ptr);
  if (instance == unidentified_writer_instance) {
    guard.lock();
    return 0; /* The writer cannot confirm that the original instance is still available. */
  }
  const auto value = writer_property_value(ptr, RNA_struct_type_find_property(type, input.prop));
  guard.lock();
  if (setters.pending || setters.revision != revision) {
    return 0;
  }
  if (!value) {
    return INVALID_INPUT;
  }
  const ValueHistory *unknown = setters.instances.lookup_ptr(unidentified_writer_instance);
  if (unknown && unknown->vote(*value) != NOT_STEERED) {
    return 0;
  }
  if (const ValueHistory *history = setters.instances.lookup_ptr(instance)) {
    if (const int chat = history->vote(*value); chat != NOT_STEERED) {
      return chat;
    }
  }
  return NOT_STEERED;
}

bool BPY_angelo_guard_current_value_is_agent_chosen(const ID *owner,
                                                    const angelo_writers::Input &input)
{
  using namespace angelo_writers;
  if (owner == nullptr) {
    return false;
  }
  std::unique_lock<std::mutex> guard(tagged_lock);
  return script_value_vote(owner, input, nullptr, guard) != NOT_STEERED;
}

int BPY_angelo_guard_script_setter(const ID *owner,
                                  const angelo_writers::Input &input,
                                  FunctionRef<const void *()> original_data)
{
  using namespace angelo_writers;
  if (owner == nullptr) {
    return NOT_STEERED;
  }
  std::unique_lock<std::mutex> guard(tagged_lock);
  if (const int vote = script_value_vote(owner, input, original_data, guard); vote != NOT_STEERED) {
    return vote;
  }
  /* OP1-08: Native C strip path setters (new_image, new_movie, image_strip_add, movie_strip_add,
   * change_path, find_missing_files) record per-strip provenance rather than RNA properties_set.
   * Consult per-strip provenance here so proxy rebuilds are judged when a strip/proxy path was
   * authored by an agent or agent-opened file-picker. */
  if (owner->id_type() == ID_SCE &&
      (input.property == Property::MovieStrip_filepath ||
       input.property == Property::ImageStrip_directory ||
       input.property == Property::StripProxy_directory ||
       input.property == Property::StripProxy_filepath))
  {
    guard.unlock();
    const void *data = original_data ? original_data() : nullptr;
    if (data == nullptr) {
      data = input.data;
    }
    const Strip *strip = nullptr;
    const char *strip_prop = nullptr;
    if (data != nullptr) {
      switch (input.property) {
        case Property::MovieStrip_filepath:
          strip = static_cast<const Strip *>(data);
          strip_prop = "filepath";
          break;
        case Property::ImageStrip_directory:
          strip = static_cast<const Strip *>(data);
          strip_prop = "directory";
          break;
        case Property::StripProxy_directory:
        case Property::StripProxy_filepath: {
          const Scene *scene = reinterpret_cast<const Scene *>(owner);
          if (scene->ed != nullptr) {
            strip = find_strip_owning_proxy(scene->ed->seqbase,
                                            static_cast<const StripProxy *>(data));
          }
          strip_prop = input.property == Property::StripProxy_directory ? "proxy.directory" :
                                                                          "proxy.filepath";
          break;
        }
        default:
          break;
      }
    }
    guard.lock();
    if (strip != nullptr && strip->runtime != nullptr) {
      if (const int chat = strip_script_chat_locked(
              owner, strip->runtime->session_uid.hash(), strip_prop);
          chat != NOT_STEERED)
      {
        return chat;
      }
    }
  }
  if (input.kind == InputKind::Refinement) {
    return NOT_STEERED;
  }
  const auto made = originated.find(owner->session_uid);
  if (made == originated.end()) {
    return NOT_STEERED;
  }
  const int maker = made->second;
  guard.unlock();
  if (input.kind == InputKind::NamePart && input.joined_name_leaves_folder) {
    return *input.joined_name_leaves_folder ? maker : NOT_STEERED;
  }
  if (input.kind == InputKind::NamePart && input.data != nullptr && input.type && input.prop) {
    PointerRNA ptr(const_cast<ID *>(static_cast<const ID *>(input.owner)),
                   RNA_struct_find(input.type),
                   const_cast<void *>(input.data));
    PropertyRNA *property = ptr.type ? RNA_struct_type_find_property(ptr.type, input.prop) : nullptr;
    if (property && RNA_property_type(property) == PROP_STRING &&
        !leaves_its_folder(RNA_property_string_get(&ptr, property)))
    {
      return NOT_STEERED;
    }
  }
  return maker;
}

bool BPY_angelo_guard_script_set(const ID *owner, const char *type, const char *prop)
{
  if (owner == nullptr) {
    return false;
  }
  /* The diagnostic reports history. Only a native writer asks whether an instance still holds a value. */
  std::lock_guard guard(tagged_lock);
  const auto history = set_on_owner.find(owner->session_uid);
  return originated.count(owner->session_uid) != 0 ||
         (type && prop && history != set_on_owner.end() && history->second.contains(property_key(type, prop)));
}

bool BPY_angelo_guard_strip_script_set(const ID *scene, const uint64_t strip_uid, const char *prop)
{
  std::lock_guard<std::mutex> guard(tagged_lock);
  return strip_script_set_locked(scene, strip_uid, prop);
}

}  // namespace blender
