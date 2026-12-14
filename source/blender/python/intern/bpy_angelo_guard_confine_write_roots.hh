/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard {

enum class WriteRootKind { Workspace, Document, Grant, Temp, Named, Derived, Library, Vouched };

struct WriteRootRequest {
  WriteRootKind kind;
  std::string path;
  bool recursive;
  std::optional<Identity> identity;
};

struct WriteBase {
  std::string path;
  bool config;
  std::optional<Identity> identity = std::nullopt;
  std::vector<Identity> ancestors = {};
  bool exempt_below = false;       /* Proper descendants below this path are exempt from an enclosing config base. */
  bool exempt_at_or_below = false; /* This path and its descendants are exempt from a shallower enclosing config base. */
};

struct WriteRoot {
  WriteRootKind kind;
  std::string spelling;
  std::string resolved;
  Identity identity;
  bool recursive;
  std::vector<Identity> ancestors;
  /* Vouches authorize the named entry under this verified directory, never its siblings. */
  std::string exact_path;
  std::string property;
  /* Typed directory vouch: covers exact_path and direct child entries for the matching writer property only. */
  bool folder_vouch = false;
};

struct WriteRootsSnapshot {
  uint64_t version = 0;
  std::vector<WriteRoot> roots;
  std::map<Identity, std::vector<size_t>> by_directory;
};

/** Atomically publish immutable snapshots on the older libc++ versions used by the macOS builders too. */
class WriteRootsPublication {
 public:
  std::shared_ptr<const WriteRootsSnapshot> load() const
  {
    return std::atomic_load_explicit(&snapshot_, std::memory_order_acquire);
  }
  void store(std::shared_ptr<const WriteRootsSnapshot> snapshot)
  {
    std::atomic_store_explicit(&snapshot_, std::move(snapshot), std::memory_order_release);
  }

 private:
  std::shared_ptr<const WriteRootsSnapshot> snapshot_;
};

struct WriteRun {
  const std::string call_key;
  const std::string chat;
  WriteRootsPublication snapshot;
  std::shared_ptr<WriteRun> outer, callback;
  bool job_scoped = false;
  bool person_job = false;

  WriteRun(std::string call_key,
           std::string chat,
           std::shared_ptr<const WriteRootsSnapshot> snapshot,
           bool job_scoped = false,
           bool person_job = false)
      : call_key(std::move(call_key)),
        chat(std::move(chat)),
        job_scoped(job_scoped),
        person_job(person_job)
  {
    this->snapshot.store(std::move(snapshot));
  }
};

using WritePin = std::shared_ptr<WriteRun>;

const std::vector<WriteBase> &write_bases();
/** Build macOS base exclusions and canonical sync-container exemptions for `home` (also used by tests). */
std::vector<WriteBase> macos_write_bases(const std::string &home);

/** Publish checked folders for this chat (empty: shared). An unidentified folder conveys no authority. */
uint64_t publish_write_roots(const std::string &chat,
                             const std::vector<WriteRootRequest> &requests,
                             const std::vector<WriteBase> &bases = write_bases());
/** Unconditionally drop every published chat and shared write-root snapshot and narrow all live pins to empty. */
uint64_t clear_write_roots();
/** Rebuild and publish live write roots on the main thread when unconfined (calls the registered observer). */
void refresh_live_write_roots();
/** True when live write-root validation against Blender's current data is active (observer registered). */
bool live_validation_active();
/** Verify from CURRENT live Blender sources (G_MAIN / U) that a live person-authored source still names `root`. */
bool live_source_confirms_root(const WriteRoot &root);
/** Override live-source verification for C++ tests (nullptr restores real live Blender scan). */
void set_write_root_live_verifier_for_test(std::function<bool(const WriteRoot &)> verifier);
/** Snapshot a job-scoped verified root set when a background job starts.
 * Unrelated edits on the main thread do not invalidate or block the running job; mid-job revocation
 * applies at the next main-thread decision. A null `pin` freezes every chat's verified roots for a
 * person-started job (`person_job = true`). */
WritePin freeze_job_write_pin(const WritePin &pin);
/** Replace the exact person-vouched entries. Called by the existing vouch ledger under its lock. */
void publish_write_vouches(std::vector<WriteRoot> roots);
std::optional<WriteRoot> make_write_vouch(const std::string &path,
                                          const std::string &property,
                                          bool folder = false);

WritePin pin_write_roots(std::string_view call_key);
const WritePin &current_write_pin();
WritePin inherit_write_pin();

class WritePinScope {
 public:
  explicit WritePinScope(WritePin pin);
  ~WritePinScope();
  WritePinScope(const WritePinScope &) = delete;
  WritePinScope &operator=(const WritePinScope &) = delete;

 private:
  WritePin previous_;
};

/** A WM job's address is also carried by Blender's writer task pools. */
/** While it lives on this thread, a writer working for the person (no confined run on the thread, over data a script
 * set: the person renders or bakes to a path an agent chose) is judged against every chat's work folders, the shared
 * ones and the person's vouches, never the shared ones alone (S1 review MUST-3). Inactive: no effect. */
/** Whether this thread's writer works for the person now (a live PersonWriterScope). */
bool person_writer_active();

class PersonWriterScope {
  bool previous_;

 public:
  explicit PersonWriterScope(bool active);
  ~PersonWriterScope();
  PersonWriterScope(const PersonWriterScope &) = delete;
  PersonWriterScope &operator=(const PersonWriterScope &) = delete;
};
void bind_job_write_pin(const void *job, WritePin pin);
WritePin job_write_pin(const void *job);

/** True only for an absolute filesystem path, independent of the process's working directory. */
bool absolute_write_root(std::string_view path);
struct WriteBaseVerdict {
  bool recursive;
  bool config;
};
WriteBaseVerdict classify_write_base(std::string_view path,
                                     const std::vector<WriteBase> &bases,
                                     std::optional<Identity> identity = std::nullopt,
                                     std::span<const Identity> chain = {});

struct WriteRefusal {
  uint64_t serial = 0;
  std::string call_key;
  std::string folder;
  Identity identity;
  bool grantable;
  bool recursive;
};

void record_write_refusal(WriteRefusal refusal);
std::vector<WriteRefusal> write_refusals();
bool protected_write_entry(const PathInfo &info);

/** The single allow-list verdict, after the existing private/startup/tool-output checks. Uses the identity chain
 * the caller has already walked. The exact vouch for a tagged writer must belong to its own property. */
bool write_allowed(const std::string &path,
                   WriteIntent operation,
                   Change change,
                   PathUse use,
                   const ResolveTrace &trace,
                   const std::vector<Identity> &chain,
                   bool existing_entry,
                   const std::string *property);

/* The current pin can be empty even when confined, for example code loaded from a file or a guard-only test.
 * In that case the judge consults only shared folders. */
std::shared_ptr<const WriteRootsSnapshot> write_roots_for_current_run();

inline constexpr char OUTSIDE[] =
    "An agent script can write only in this chat's work folders. Write in its workspace or ask the person.";
const char *path_refusal_reason(Refusal verdict);

}  // namespace blender::angelo_guard
