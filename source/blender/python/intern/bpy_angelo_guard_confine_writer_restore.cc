/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <cstdint>
#include <list>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>

#include "MEM_lifetime.hh"

#include "BLI_threads.hh"

#include "BKE_global.hh"
#include "BKE_main.hh"

#include "DNA_ID.h"

#include "RNA_types.hh"

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_value_history.hh"
#include "bpy_angelo_guard_confine_writer_restore.hh"

namespace blender::angelo_guard {
namespace {

class WriterSnapshot {
 public:
  WriterSnapshot() = default;
  WriterSnapshot(const WriterSnapshot &) = delete;
  WriterSnapshot &operator=(const WriterSnapshot &) = delete;

  ~WriterSnapshot()
  {
    mem_lifetime::clear(data_lifetime_);
    mem_lifetime::clear(owner_lifetime_);
  }

  void capture(const Main &main,
               const std::string_view blend_path,
               const PointerRNA &ptr,
               PropertyRNA *property,
               const WriterValueDigest &value)
  {
    mem_lifetime::set(owner_lifetime_, ptr.owner_id);
    if (ptr.data != ptr.owner_id) {
      mem_lifetime::set(data_lifetime_, ptr.data);
    }
    owner_uid_ = ptr.owner_id->session_uid;
    ptr_ = ptr;
    property_ = property;
    entry_value_ = value;
    blend_path_ = blend_path;
    context_ = writer_path_context(main, ptr_, property);
  }

  void remember_vote(const ValueHistory *history, const WriterValueDigest &value)
  {
    entry_fingerprint_ = value_fingerprint(value);
    if (history) {
      entry_vote_ = history->entry_vote(entry_fingerprint_);
      revision_ = history->revision();
    }
  }

  void follow_store(const uint64_t next_revision, const std::optional<uint64_t> voted_value)
  {
    /* History written elsewhere cannot be split back into its individual chat votes. */
    uninterrupted_ &= next_revision == revision_ + 1 && voted_value.has_value();
    /* There is nothing to withdraw unless a store voted for the entry's history key. */
    entry_voted_ |= voted_value == entry_fingerprint_;
    revision_ = next_revision;
  }

  bool matches(const Main &main, const std::string_view blend_path, const std::string &instance)
  {
    if (!entry_voted_ || !uninterrupted_ || !context_ || blend_path != blend_path_ ||
        mem_lifetime::expired(owner_lifetime_) || mem_lifetime::expired(data_lifetime_))
    {
      return false;
    }
    /* The stored address is read only after the watch has proved the allocation is still live.
     * In particular, removing a File Output item frees its array even if the next add reuses it. */
    return ptr_.owner_id->session_uid == owner_uid_ && writer_instance_still_owned(ptr_) &&
           writer_instance_key(ptr_) == instance && writer_property_value(ptr_, property_) == entry_value_ &&
           writer_path_context(main, ptr_, property_) == context_;
  }

  bool restore(ValueHistory &history) const
  {
    return history.revision() == revision_ &&
           history.restore_entry_vote(entry_fingerprint_, entry_vote_);
  }

  bool ready_to_restore = false;

 private:
  mem_lifetime::Watch owner_lifetime_{};
  mem_lifetime::Watch data_lifetime_{};
  uint32_t owner_uid_ = 0;
  uint64_t revision_ = 0;
  PointerRNA ptr_;
  PropertyRNA *property_ = nullptr;
  std::string_view blend_path_;
  WriterValueDigest entry_value_{};
  uint64_t entry_fingerprint_ = 0;
  std::optional<int> entry_vote_;
  std::optional<WriterValueDigest> context_;
  bool entry_voted_ = false;
  bool uninterrupted_ = true;
};

struct SubdataSnapshots {
  std::unordered_map<std::string, WriterSnapshot> entries;
  std::unordered_set<const void *> seen_data;
};

struct DeclarationSnapshots {
  /* ID-level properties have just the empty key and no subdata containers to initialize. */
  std::optional<WriterSnapshot> id;
  std::optional<SubdataSnapshots> subdata;

  WriterSnapshot *first_edit(const std::string &key, const void *data)
  {
    if (key.empty()) {
      return id ? nullptr : &id.emplace();
    }
    if (!subdata) {
      subdata.emplace();
    }
    if (!subdata->seen_data.insert(data).second) {
      return nullptr;
    }
    auto [entry, inserted] = subdata->entries.try_emplace(key);
    /* The old snapshot owns this key even if its allocation has been replaced. */
    return inserted ? &entry->second : nullptr;
  }

  WriterSnapshot *find(const std::string &key)
  {
    if (key.empty()) {
      return id ? &*id : nullptr;
    }
    if (!subdata) {
      return nullptr;
    }
    const auto entry = subdata->entries.find(key);
    return entry == subdata->entries.end() ? nullptr : &entry->second;
  }

  template<typename Visit> void for_each(Visit visit)
  {
    if (id) {
      visit(std::string{}, *id);
    }
    if (subdata) {
      for (auto &[key, snapshot] : subdata->entries) {
        visit(key, snapshot);
      }
    }
  }
};

}  // namespace

struct WriterRestoreScope::State {
  State(std::mutex &mutex, const Main &main) : mutex(mutex), main(&main)
  {
    mem_lifetime::set(main_lifetime, &main);
  }

  ~State()
  {
    mem_lifetime::clear(main_lifetime);
  }

  bool main_is_live() const
  {
    return G_MAIN == main && !mem_lifetime::expired(main_lifetime);
  }

  std::string_view remember_blend_path()
  {
    const std::string_view path = BKE_main_blendfile_path(main);
    if (path.empty()) {
      return {};
    }
    /* Usually every edit sees the same path. Keep the old strings alive across Save As. */
    if (blend_paths.empty() || std::string_view(blend_paths.back()) != path) {
      blend_paths.emplace_back(path);
    }
    return blend_paths.back();
  }

  std::mutex &mutex;
  const Main *const main;
  mem_lifetime::Watch main_lifetime{};
  std::list<std::string> blend_paths;
  std::unordered_map<WriterPropertySetters *, DeclarationSnapshots> declarations;
};

thread_local WriterRestoreScope *WriterRestoreScope::current_ = nullptr;

WriterRestoreScope::WriterRestoreScope(const int chat_handle) : chat_(chat_identity_of(chat_handle))
{
  /* Only the call that owns the Main thread can read live original RNA at exit. A job's chat
   * context alone never creates a restore scope. */
  if (chat_ > 0 && current_ == nullptr && BLI_thread_is_main()) {
    current_ = this;
  }
}

WriterRestoreScope::~WriterRestoreScope()
{
  finish();
}

void WriterRestoreScope::store_started(WriterPropertySetters &setters,
                                      const int chat,
                                      const PointerRNA &ptr,
                                      PropertyRNA *property,
                                      const std::string &instance,
                                      const std::optional<WriterValueDigest> &value,
                                      std::unique_lock<std::mutex> lock)
{
  if (current_ == nullptr || current_->chat_ != chat || !value ||
      instance == unidentified_writer_instance || !G_MAIN || !ptr)
  {
    return;
  }
  if (!current_->state_) {
    current_->state_ = std::make_unique<State>(*lock.mutex(), *G_MAIN);
  }
  State &state = *current_->state_;
  if (!state.main_is_live()) {
    return;
  }
  WriterSnapshot *snapshot = state.declarations[&setters].first_edit(instance, ptr.data);
  if (!snapshot) {
    return;
  }
  const ValueHistory *history = setters.instances.lookup_ptr(instance);
  if (setters.pending != 1 || (history && history->unresolved())) {
    return; /* In-flight and indeterminate stores cannot provide an exact entry vote. */
  }
  snapshot->remember_vote(history, *value);

  lock.unlock();
  if (writer_instance_still_owned(ptr)) {
    snapshot->capture(*state.main, state.remember_blend_path(), ptr, property, *value);
  }
}

void WriterRestoreScope::store_committed(WriterPropertySetters &setters,
                                        const std::string &instance,
                                        const ValueHistory &history,
                                        const int chat,
                                        const std::optional<uint64_t> voted_value)
{
  if (current_ && current_->chat_ == chat && current_->state_ && current_->state_->main_is_live()) {
    auto &declarations = current_->state_->declarations;
    const auto found = declarations.find(&setters);
    if (found != declarations.end()) {
      if (WriterSnapshot *snapshot = found->second.find(instance)) {
        snapshot->follow_store(history.revision(), voted_value);
      }
    }
  }
}

void WriterRestoreScope::finish()
{
  if (current_ != this) {
    return;
  }
  finish_pending_writer_store();
  current_ = nullptr;
  if (!state_) {
    return;
  }
  if (!state_->main_is_live()) {
    state_.reset();
    return;
  }
  const Main &main = *state_->main;
  const std::string_view blend_path = BKE_main_blendfile_path(&main);
  for (auto &[setters, declaration] : state_->declarations) {
    bool any_match = false;
    declaration.for_each([&](const std::string &key, WriterSnapshot &snapshot) {
      snapshot.ready_to_restore = snapshot.matches(main, blend_path, key);
      any_match |= snapshot.ready_to_restore;
    });
    if (!any_match) {
      continue;
    }
    std::lock_guard guard(state_->mutex);
    /* The per-instance revision also catches stores made while RNA was being read above. */
    if (setters->pending) {
      continue;
    }
    bool changed = false;
    declaration.for_each([&](const std::string &key, const WriterSnapshot &snapshot) {
      if (snapshot.ready_to_restore) {
        if (ValueHistory *history = setters->instances.lookup_ptr(key)) {
          changed |= snapshot.restore(*history);
        }
      }
    });
    if (changed) {
      ++setters->revision;
    }
  }
  state_.reset();
}

}  // namespace blender::angelo_guard
