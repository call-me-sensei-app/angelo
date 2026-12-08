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
#include <utility>

#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"
#include "BLI_function_ref.hh"
#include "BLI_set.hh"

#include "DNA_ID.h"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"
#include "RNA_types.hh"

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
std::unordered_map<uint32_t, RawSet<std::string>> set_on_owner;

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

}  // namespace blender
