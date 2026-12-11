/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "BLI_threads.hh"

#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

namespace blender::angelo_guard {
namespace {

using Snapshot = std::shared_ptr<const WriteRootsSnapshot>;
using Slot = WriteRootsPublication;

std::mutex publication;
uint64_t version = 0;
Slot shared;
Slot vouches;
std::map<std::string, Slot, std::less<>> chats;
std::vector<std::weak_ptr<WriteRun>> runs;
thread_local WritePin current;
std::mutex job_pins_lock;
std::map<const void *, WritePin> job_pins;
Slot every_chat; /* Every chat's roots, the shared ones and the vouches: the person's own writer (PersonWriterScope). */
thread_local bool person_writer = false;

bool below(const std::string_view path, const std::string_view directory)
{
  const std::string p = key(path);
  const std::string d = key(directory);
  return p.size() > d.size() && p.starts_with(d) &&
         (git_config::is_separator(d.back()) || git_config::is_separator(p[d.size()]));
}

bool same_root(const WriteRoot &a, const WriteRoot &b)
{
  return a.identity == b.identity && key(a.spelling) == key(b.spelling) &&
         key(a.resolved) == key(b.resolved) && key(a.exact_path) == key(b.exact_path) &&
         a.property == b.property && a.folder_vouch == b.folder_vouch;
}

bool still_at(const WriteRoot &root)
{
  const auto resolved = resolve(root.spelling, -1, nullptr, true);
  return resolved && key(*resolved) == key(root.resolved) && folder_identity(*resolved) == root.identity;
}

void order(WriteRootsSnapshot &snapshot)
{
  auto &roots = snapshot.roots;
  std::stable_sort(roots.begin(), roots.end(), [](const WriteRoot &a, const WriteRoot &b) {
    return a.kind < b.kind;
  });
  for (size_t i = 0; i < roots.size(); ++i) {
    snapshot.by_directory[roots[i].identity].push_back(i);
  }
}

Snapshot available(const std::string &chat,
                   const Slot *changed = nullptr,
                   const Snapshot &replacement = nullptr)
{
  auto combined = std::make_shared<WriteRootsSnapshot>();
  combined->version = replacement ? replacement->version : version;
  const auto read = [&](const Slot &slot) { return &slot == changed ? replacement : slot.load(); };
  const auto append = [&combined](const Snapshot &snapshot) {
    if (snapshot) {
      combined->roots.insert(combined->roots.end(), snapshot->roots.begin(), snapshot->roots.end());
    }
  };
  append(read(shared));
  if (const auto own = chats.find(chat); own != chats.end()) {
    if (const Snapshot snapshot = read(own->second)) {
      append(snapshot);
      append(read(vouches));
    }
  }
  order(*combined);
  return combined;
}

void keep_root(std::vector<WriteRoot> &roots, const WriteRoot &root, const bool recursive)
{
  const auto old = std::ranges::find_if(roots, [&](const WriteRoot &entry) {
    return same_root(entry, root) && entry.kind == root.kind;
  });
  if (old == roots.end()) {
    roots.push_back(root);
    roots.back().recursive = recursive;
  }
  else {
    old->recursive |= recursive;
  }
}

bool covers_root(const WriteRoot &outer, const WriteRoot &inner)
{
  if (!outer.recursive) {
    return false;
  }
  if ((outer.kind == WriteRootKind::Library || outer.kind == WriteRootKind::Derived) &&
      (!BLI_thread_is_main() || !live_source_confirms_root(outer)))
  {
    return false;
  }
  return (outer.identity == inner.identity && key(outer.spelling) == key(inner.spelling)) ||
         (below(inner.resolved, outer.resolved) &&
          std::ranges::find(inner.ancestors, outer.identity) != inner.ancestors.end() &&
          still_at(outer));
}

/** Intersect authority on publication, never on the write path. A recursive root may be narrowed to a
 * descendant that was already inside it. Exact vouches and non-recursive folders cannot authorize a new tree. */
Snapshot narrowed(const Snapshot &pinned, const Snapshot &next)
{
  auto kept = std::make_shared<WriteRootsSnapshot>();
  kept->version = next->version;
  for (const WriteRoot &offered : next->roots) {
    for (const WriteRoot &old : pinned->roots) {
      if (same_root(old, offered)) {
        if ((old.kind == WriteRootKind::Library || old.kind == WriteRootKind::Derived) &&
            offered.kind != old.kind && (!BLI_thread_is_main() || !live_source_confirms_root(old)))
        {
          continue;
        }
        keep_root(kept->roots, offered, old.recursive && offered.recursive);
      }
      else if (covers_root(old, offered)) {
        keep_root(kept->roots, offered, offered.recursive);
        break;
      }
      else if (covers_root(offered, old)) {
        /* The broader new folder can keep the old folder but cannot extend the running pin. */
        keep_root(kept->roots, old, old.recursive);
      }
    }
  }
  order(*kept);
  return kept;
}

void publish(Slot &slot, const Snapshot &replacement, const std::string *chat)
{
  std::map<const WriteRun *, Snapshot> prepared;
  std::vector<WritePin> live;
  for (const std::weak_ptr<WriteRun> &weak : runs) {
    const WritePin run = weak.lock();
    if (!run) {
      continue;
    }
    if (run->outer) {
      /* Parents were registered first and have already seen this publication. */
      const auto after = [&](const WritePin &pin) {
        const auto found = prepared.find(pin.get());
        return found == prepared.end() ? pin->snapshot.load() : found->second;
      };
      prepared.emplace(run.get(), narrowed(after(run->outer), after(run->callback)));
    }
    else if (chat == nullptr || run->chat == *chat) {
      prepared.emplace(run.get(), narrowed(run->snapshot.load(), available(run->chat, &slot, replacement)));
    }
    live.push_back(run);
  }
  /* Allocate every replacement before publishing any. Readers take just one immutable pointer per write. */
  for (const WritePin &run : live) {
    if (const auto ready = prepared.find(run.get()); ready != prepared.end()) {
      run->snapshot.store(std::move(ready->second));
    }
  }
  slot.store(replacement);
  version = replacement->version;
  auto everything = std::make_shared<WriteRootsSnapshot>();
  everything->version = version;
  for (const Slot *published : {&shared, &vouches}) {
    if (const Snapshot snapshot = published->load()) {
      everything->roots.insert(everything->roots.end(), snapshot->roots.begin(), snapshot->roots.end());
    }
  }
  for (const auto &[name, published] : chats) {
    if (const Snapshot snapshot = published.load()) {
      everything->roots.insert(everything->roots.end(), snapshot->roots.begin(), snapshot->roots.end());
    }
  }
  order(*everything);
  every_chat.store(std::move(everything));
  std::erase_if(runs, [](const std::weak_ptr<WriteRun> &weak) { return weak.expired(); });
}

std::optional<WriteRoot> admit_root(const WriteRootRequest &request, const std::vector<WriteBase> &bases)
{
  /* Angelo's own roots (a chat workspace, temp) are made by Angelo, often below a hidden or config folder
   * (~/.config on Linux, ~/Library on macOS): the base exclusions guard roots derived from what a person or a document
   * names, never these. The inner rules still apply below every root (write_allowed). */
  const bool own = request.kind == WriteRootKind::Workspace || request.kind == WriteRootKind::Temp;
  if (!request.identity || !absolute_write_root(request.path) || (!own && hidden_write_path(request.path))) {
    return std::nullopt;
  }
  std::string spelling = move_source_spelling(request.path);
#ifdef _WIN32
  std::ranges::replace(spelling, '/', '\\');
#endif
  WritePathInfo info;
  ResolveTrace trace;
  trace.write_info = &info;
  const auto resolved = resolve(spelling, -1, &trace, true);
  if (!resolved || (!own && hidden_write_path(*resolved)) || protected_write_name(startup_leaf_key(*resolved))) {
    return std::nullopt;
  }
  for (const UnfollowedEntry &link : trace.links) {
    if (!own && hidden_write_path(link.path)) {
      return std::nullopt;
    }
  }
  std::optional<Identity> entry;
  std::vector<Identity> chain;
  if (trace.resolved_ancestors) {
    entry = trace.resolved_ancestors->entry;
    chain = std::move(trace.resolved_ancestors->chain);
  }
  else {
    chain = ancestors(*resolved, &entry, nullptr, nullptr, &info);
  }
  if (entry != request.identity || !info.directory || (!own && (info.hidden || info.hidden_length > 0)) ||
      info.unreadable)
  {
    return std::nullopt;
  }
  const auto base = classify_write_base(*resolved, bases, entry, chain);
  const auto spelled_base = classify_write_base(spelling, bases);
  if (!own && (base.config || spelled_base.config)) {
    return std::nullopt;
  }
  return WriteRoot{request.kind,
                   spelling,
                   *resolved,
                   *entry,
                   /* Own roots skip the config exclusion only: a temp folder at or above home (TMPDIR=$HOME)
                    * or a filesystem root stays non-recursive, as every root does. */
                   request.recursive && base.recursive && spelled_base.recursive,
                   std::move(chain),
                   {},
                   {}};
}

}  // namespace

uint64_t publish_write_roots(const std::string &chat,
                             const std::vector<WriteRootRequest> &requests,
                             const std::vector<WriteBase> &bases)
{
  auto snapshot = std::make_shared<WriteRootsSnapshot>();
  for (const WriteRootRequest &request : requests) {
    if (auto root = admit_root(request, bases)) {
      keep_root(snapshot->roots, *root, root->recursive);
    }
  }
  order(*snapshot);
  const std::lock_guard lock(publication);
  snapshot->version = version + 1;
  publish(chat.empty() ? shared : chats[chat], snapshot, chat.empty() ? nullptr : &chat);
  return snapshot->version;
}

uint64_t clear_write_roots()
{
  auto empty = std::make_shared<WriteRootsSnapshot>();
  const std::lock_guard lock(publication);
  const uint64_t next_version = version + 1;
  empty->version = next_version;
  for (const std::weak_ptr<WriteRun> &weak : runs) {
    if (const WritePin run = weak.lock()) {
      run->snapshot.store(empty);
    }
  }
  shared.store(empty);
  for (auto &[name, published] : chats) {
    published.store(empty);
  }
  chats.clear();
  auto everything = std::make_shared<WriteRootsSnapshot>();
  everything->version = next_version;
  if (const Snapshot vouched = vouches.load()) {
    everything->roots.insert(everything->roots.end(), vouched->roots.begin(), vouched->roots.end());
  }
  order(*everything);
  every_chat.store(std::move(everything));
  version = next_version;
  std::erase_if(runs, [](const std::weak_ptr<WriteRun> &weak) { return weak.expired(); });
  return next_version;
}

void publish_write_vouches(std::vector<WriteRoot> roots)
{
  auto snapshot = std::make_shared<WriteRootsSnapshot>();
  snapshot->roots = std::move(roots);
  order(*snapshot);
  const std::lock_guard lock(publication);
  snapshot->version = version + 1;
  publish(vouches, snapshot, nullptr);
}

std::optional<WriteRoot> make_write_vouch(const std::string &path,
                                          const std::string &property,
                                          const bool folder)
{
  if (folder && !property.empty()) {
    if (auto root = admit_root({WriteRootKind::Vouched, path, false, folder_identity(path)}, write_bases())) {
      root->exact_path = root->resolved;
      root->property = property;
      root->folder_vouch = true;
      return root;
    }
  }
  const auto directory = git_config::parent(path);
  const std::string anchor(directory);
  if (anchor.empty()) {
    return std::nullopt;
  }
  auto root = admit_root({WriteRootKind::Vouched, anchor, false, folder_identity(anchor)}, write_bases());
  if (root) {
    const auto exact_path = resolve(path, -1, nullptr, true);
    if (!exact_path) {
      return std::nullopt;
    }
    root->exact_path = *exact_path;
    root->property = property;
    root->folder_vouch = folder && !property.empty();
  }
  return root;
}

WritePin pin_write_roots(const std::string_view call_key)
{
  const size_t separator = call_key.find('/');
  const std::string chat = separator == std::string_view::npos ? std::string() :
                                                                 std::string(call_key.substr(0, separator));
  const std::lock_guard lock(publication);
  auto run = std::make_shared<WriteRun>(std::string(call_key), chat, available(chat));
  std::erase_if(runs, [](const std::weak_ptr<WriteRun> &weak) { return weak.expired(); });
  runs.push_back(run);
  return run;
}

const WritePin &current_write_pin()
{
  return current;
}

WritePin inherit_write_pin()
{
  return current ? current : pin_write_roots({});
}

WritePin freeze_job_write_pin(const WritePin &pin)
{
  if (pin && pin->job_scoped) {
    return pin;
  }
  const bool is_person = !pin || pin->person_job;
  const Snapshot base = pin ? pin->snapshot.load() : every_chat.load();
  auto frozen = std::make_shared<WriteRootsSnapshot>();
  if (base) {
    frozen->version = base->version;
    const bool on_main = BLI_thread_is_main();
    frozen->roots.reserve(base->roots.size());
    for (const WriteRoot &root : base->roots) {
      /* Derived and Library roots require live main-thread verification before freezing; fail
       * closed if a non-main thread ever asks to freeze a job pin. */
      if ((root.kind == WriteRootKind::Derived || root.kind == WriteRootKind::Library) &&
          (!on_main || !live_source_confirms_root(root)))
      {
        continue;
      }
      frozen->roots.push_back(root);
    }
    order(*frozen);
  }
  /* Intentionally NOT registered in `runs`: the main thread published this verified root set for
   * the job when it started, and unrelated main-thread edits never invalidate or block the job.
   * Mid-job revocations apply at the next main-thread decision or next job start. */
  return std::make_shared<WriteRun>(pin ? pin->call_key : std::string(),
                                    pin ? pin->chat : std::string(),
                                    std::move(frozen),
                                    true,
                                    is_person);
}

std::shared_ptr<const WriteRootsSnapshot> write_roots_for_current_run()
{
  if (current) {
    return current->snapshot.load();
  }
  if (person_writer) {
    if (Snapshot everything = every_chat.load()) {
      return everything;
    }
  }
  return shared.load();
}

bool person_writer_active()
{
  return person_writer;
}

PersonWriterScope::PersonWriterScope(const bool active) : previous_(person_writer)
{
  person_writer = previous_ || active;
}

PersonWriterScope::~PersonWriterScope()
{
  person_writer = previous_;
}

WritePinScope::WritePinScope(WritePin pin) : previous_(current)
{
  if (pin && current && pin != current) {
    /* A callback keeps its originating authority, but cannot lend it to an enclosing script. A
     * synchronous job (OwnJob) started by the same run preserves its main-thread frozen job_scoped
     * status while remaining bounded by the enclosing run's narrowed snapshot. */
    const bool keep_job_frozen = pin->job_scoped && !pin->person_job &&
                                 current->call_key == pin->call_key && current->chat == pin->chat;
    const std::lock_guard lock(publication);
    auto nested = std::make_shared<WriteRun>(pin->call_key,
                                             pin->chat,
                                             narrowed(current->snapshot.load(), pin->snapshot.load()),
                                             keep_job_frozen,
                                             false);
    if (!keep_job_frozen) {
      nested->outer = current;
      nested->callback = std::move(pin);
      runs.push_back(nested);
    }
    current = std::move(nested);
  }
  else {
    current = std::move(pin);
  }
}

WritePinScope::~WritePinScope()
{
  current = std::move(previous_);
}

void bind_job_write_pin(const void *job, WritePin pin)
{
  const std::lock_guard lock(job_pins_lock);
  if (pin) {
    job_pins.insert_or_assign(job, std::move(pin));
  }
  else {
    job_pins.erase(job);
  }
}

WritePin job_write_pin(const void *job)
{
  const std::lock_guard lock(job_pins_lock);
  const auto found = job_pins.find(job);
  return found == job_pins.end() ? nullptr : found->second;
}

}  // namespace blender::angelo_guard
