/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The record of paths Angelo's own code may write because the person (or a program they connected) named them
 * (doc/angelo/script_confinement.rst, "Angelo's own I/O"). Nothing here outlives the process, and nothing is wider
 * than what was named:
 *
 * - SESSION: a file Angelo's code vouched for where it entered (a settings file Connect found, an engine asset the
 *   editor named, a worker's part). A file, never a folder.
 * - CALL: one call of Angelo's (`vouched_during`): a file, or a folder of Blender's own the call writes into (a
 *   settings import), whole; forgotten when the call ends.
 * - PICK: the person's confirm in a file browser an Angelo operator opened: what was chosen, for that operator's own
 *   run only (the window manager ends it when the operator's execute returns).
 * - TYPED: a path the person typed into a file or folder property (a render's output): that exact file, or files
 *   directly in that folder, for the writer that reads that very property only (`matches_typed`, by the property's
 *   tag); forgotten as soon as anything else sets the property.
 * - ROOT: a folder of Blender's own or the environment's named before any script region began (the cache's updates
 *   folder, a library folder the environment names): no script could have chosen it.
 *
 * An existing file's identity (device and file number) is kept: a file at a named name that has other names too (a
 * hard link a script made to a file of the person's) is written only when it is that very file (writable_access.cc).
 */

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <optional>
#include <regex>
#include <string>
#include <utility>
#include <vector>

#ifdef _WIN32
#  include <windows.h>
#else
#  include <sys/stat.h>
#endif

#include "BLI_file_time.hh"

#include "bpy_angelo_guard_confine_vouches.hh"
#include "bpy_angelo_guard_confine_links.hh"
#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

#ifdef _WIN32
static_assert(blender::angelo_guard::links::kWindowsFileAttributeReparsePoint ==
              uint32_t(FILE_ATTRIBUTE_REPARSE_POINT));
static_assert(IsReparseTagNameSurrogate(blender::angelo_guard::links::kWindowsReparseTagNameSurrogate) != 0u);
static_assert(IsReparseTagNameSurrogate(uint32_t(IO_REPARSE_TAG_SYMLINK)) != 0u);
static_assert(IsReparseTagNameSurrogate(uint32_t(IO_REPARSE_TAG_MOUNT_POINT)) != 0u);
static_assert(IsReparseTagNameSurrogate(0x9000101Au) == 0u);
#endif

namespace blender::angelo_guard::vouches {

namespace {

#ifdef _WIN32
constexpr char SEP = '\\';
#else
constexpr char SEP = '/';
#endif

constexpr size_t KEPT = 4096;         /* Entries kept in one session (the oldest go first, never a program). */
constexpr size_t PROGRAMS_KEPT = 256; /* Programs recorded to run (Scope::Run): past it, a new one is refused. */

struct Entry {
  std::string key;
  bool folder = false;
  bool recursive = false;
  Scope scope = Scope::Session;
  std::string tag; /* TYPED: the property it came from. */
  Facts facts;     /* An existing file's identity when it was named. */
  std::string setting;  /* Typed spelling, including a render pattern's trailing slash. */
  std::string document; /* A template's document path context. */
  bool changed = false; /* True when this typed edit changed the property from a different destination. */
  std::optional<WriteRoot> write_root;
};

std::mutex lock;
std::vector<Entry> entries;
std::atomic<size_t> typed_count{0};

std::vector<Entry>::iterator erase_entry(std::vector<Entry>::iterator it)
{
  if (it->scope == Scope::Typed) {
    typed_count.fetch_sub(1, std::memory_order_release);
  }
  return entries.erase(it);
}

void publish_exact_paths()
{
  std::vector<WriteRoot> roots;
  for (const Entry &entry : entries) {
    if (entry.write_root) {
      roots.push_back(*entry.write_root);
    }
  }
  publish_write_vouches(std::move(roots));
}

std::string parent_of(const std::string &key)
{
  const size_t cut = key.find_last_of(SEP);
  if (cut == std::string::npos || cut == 0) {
    return std::string(1, SEP);
  }
  return key.substr(0, cut);
}

/** Entries made only before any script region, which nothing can make again in this process: a program's record
 * (Scope::Run: its captured facts are what refuses a program changed since, and one dropped would be recorded afresh
 * when Angelo finds it again, the re-review of 4be92cfb84f, S-1) and a fixed folder Angelo's writers use
 * (Scope::Root, `register_writable`: dropped, its writers would be refused until a restart, the break-it of
 * bf9e33456ea, SHOULD-1). Neither is forgotten or trimmed. Programs are bounded on their own (PROGRAMS_KEPT); fixed
 * folders by being registered at startup only. */
bool kept_for_the_process(const Entry &entry)
{
  return entry.scope == Scope::Run || entry.scope == Scope::Root || entry.scope == Scope::Project;
}

/** The oldest entries past KEPT go, never one kept for the process (`kept_for_the_process`). */
bool trim()
{
  bool removed_vouch = false;
  for (auto it = entries.begin(); entries.size() > KEPT && it != entries.end();) {
    if (kept_for_the_process(*it)) {
      ++it;
    }
    else {
      removed_vouch |= it->write_root.has_value();
      it = erase_entry(it);
    }
  }
  return removed_vouch;
}

bool inside(const std::string &key, const std::string &folder)
{
  return key.size() > folder.size() && key.compare(0, folder.size(), folder) == 0 &&
         (key[folder.size()] == SEP || folder.back() == SEP);
}

bool same_file(const Facts &a, const Facts &b)
{
  return a.exists && b.exists && a.device == b.device && a.number[0] == b.number[0] && a.number[1] == b.number[1];
}

/** The very file, unchanged: an in-place rewrite (O_TRUNC keeps the inode) changes its change time. */
bool same_content(const Facts &a, const Facts &b)
{
  return same_file(a, b) && !a.directory && a.size == b.size && a.modified == b.modified && a.changed == b.changed;
}

/** One part of a typed output pattern against one part of a path a writer expanded it to: `#` runs are frame digits,
 * `{name}` one name (template string values never hold a separator), and the last part may gain only what Blender
 * appends (frame digits, an extension). */
bool part_matches(const std::string &pattern, const std::string &part, const bool last)
{
  std::string expression = "^";
  for (size_t i = 0; i < pattern.size(); i++) {
    const char c = pattern[i];
    if ((c == '{' || c == '}') && i + 1 < pattern.size() && pattern[i + 1] == c) {
      expression += std::string("\\") + c; /* `{{`, `}}`: a literal brace. */
      i++;
      continue;
    }
    if (c == '#') {
      while (i + 1 < pattern.size() && pattern[i + 1] == '#') {
        i++;
      }
      expression += "[0-9]+";
      continue;
    }
    if (c == '{') {
      const size_t end = pattern.find('}', i);
      if (end != std::string::npos) {
        expression += "[^/\\\\]*";
        i = end;
        continue;
      }
    }
    if (std::strchr(".^$|()[]*+?\\{}", c) != nullptr) {
      expression += '\\';
    }
    expression += c;
  }
  if (last) {
    expression += "[0-9]*(\\.[A-Za-z0-9]{1,8})?";
  }
  expression += "$";
  try {
    return std::regex_match(part, std::regex(expression));
  }
  catch (const std::regex_error &) {
    return false;
  }
}

/** Whether `key` is what the typed output pattern `pattern` (a resolved key) expands to: the same folders part by
 * part (a part holding `#` or `{name}` by its pattern), and a last part as above. */
bool pattern_matches(const std::string &pattern, const std::string &key)
{
  const auto split = [](const std::string &text) {
    std::vector<std::string> parts;
    size_t start = 0;
    while (start <= text.size()) {
      size_t end = text.find(SEP, start);
      end = end == std::string::npos ? text.size() : end;
      parts.push_back(text.substr(start, end - start));
      start = end + 1;
    }
    return parts;
  };
  const std::vector<std::string> wanted = split(pattern), have = split(key);
  if (wanted.size() != have.size()) {
    return false;
  }
  for (size_t i = 0; i < wanted.size(); i++) {
    const bool last = i + 1 == wanted.size();
    if (wanted[i] != have[i] && !part_matches(wanted[i], have[i], last)) {
      return false;
    }
  }
  return true;
}

bool entry_matches(const Entry &entry, const std::string &key, const Facts & /*now*/)
{
  if (!entry.folder) {
    /* By its resolved name. Its identity decides only whether a file with other names (hard links) may be written
     * (`identity_named`, writable_access.cc): a single-linked file at the name names nothing else, and Angelo's own
     * rewrites (a temporary renamed onto it, an editor's save) give it a new identity legitimately. */
    return key == entry.key;
  }
  if (key == entry.key) {
    return true;
  }
  return entry.recursive ? inside(key, entry.key) : parent_of(key) == entry.key;
}

}  // namespace

Facts facts_of(const std::string &path)
{
  Facts facts;
#ifdef _WIN32
  std::wstring wide;
  if (!utf8_to_wide(path, wide)) {
    return facts;
  }
  HANDLE handle = HANDLE(open_for_lookup(wide, false));
  if (handle == INVALID_HANDLE_VALUE) {
    return facts;
  }
  BY_HANDLE_FILE_INFORMATION info;
  if (GetFileInformationByHandle(handle, &info)) {
    facts.exists = true;
    facts.directory = (info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) != 0;
    uint32_t file_attributes = info.dwFileAttributes;
    bool tag_lookup_ok = false;
    uint32_t reparse_tag = 0;
    if ((file_attributes & FILE_ATTRIBUTE_REPARSE_POINT) != 0) {
      FILE_ATTRIBUTE_TAG_INFO tag = {};
      if (!links::fail_tag_lookup_for_test() &&
          GetFileInformationByHandleEx(handle, FileAttributeTagInfo, &tag, sizeof(tag)))
      {
        file_attributes = tag.FileAttributes;
        reparse_tag = tag.ReparseTag;
        tag_lookup_ok = true;
      }
    }
    facts.link = links::reparse_is_link(file_attributes, tag_lookup_ok, reparse_tag);
    facts.links = info.nNumberOfLinks;
    facts.device = info.dwVolumeSerialNumber;
    facts.number[0] = (uint64_t(info.nFileIndexHigh) << 32) | info.nFileIndexLow;
    facts.size = (uint64_t(info.nFileSizeHigh) << 32) | info.nFileSizeLow;
    const uint64_t written = (uint64_t(info.ftLastWriteTime.dwHighDateTime) << 32) | info.ftLastWriteTime.dwLowDateTime;
    facts.modified = blender::file_time::nanoseconds_from_filetime(written);
    FILE_BASIC_INFO basic;
    if (GetFileInformationByHandleEx(handle, FileBasicInfo, &basic, sizeof(basic))) {
      facts.changed = blender::file_time::nanoseconds_from_filetime(uint64_t(basic.ChangeTime.QuadPart));
    }
  }
  CloseHandle(handle);
#else
  struct stat info;
  if (lstat(path.c_str(), &info) == 0) {
    facts.exists = true;
    facts.directory = S_ISDIR(info.st_mode);
    facts.link = S_ISLNK(info.st_mode);
    facts.links = uint64_t(info.st_nlink);
    facts.device = uint64_t(info.st_dev);
    facts.number[0] = uint64_t(info.st_ino);
    facts.size = uint64_t(info.st_size);
#  ifdef __APPLE__
    facts.modified = blender::file_time::nanoseconds_saturated(info.st_mtimespec.tv_sec, info.st_mtimespec.tv_nsec);
    facts.changed = blender::file_time::nanoseconds_saturated(info.st_ctimespec.tv_sec, info.st_ctimespec.tv_nsec);
#  else
    facts.modified = blender::file_time::nanoseconds_saturated(info.st_mtim.tv_sec, info.st_mtim.tv_nsec);
    facts.changed = blender::file_time::nanoseconds_saturated(info.st_ctim.tv_sec, info.st_ctim.tv_nsec);
#  endif
  }
#endif
  return facts;
}

bool add(const std::string &key,
         const Facts &facts,
         bool folder,
         bool recursive,
         Scope scope,
         const std::string &tag,
         const std::string &setting,
         const std::string &document,
         bool changed,
         const std::string &previous_key,
         const std::string &previous_setting,
         const std::string &previous_document)
{
  if (key.empty() || facts.link) {
    return false;
  }
  const bool exact = scope == Scope::Pick || scope == Scope::Typed;
  auto write_root = exact ? make_write_vouch(key, tag, scope == Scope::Typed && folder) : std::nullopt;
  std::lock_guard<std::mutex> guard(lock);
  if (scope == Scope::Typed) { /* A property holds one value: what was typed before is no longer the target. */
    for (auto it = entries.begin(); it != entries.end();) {
      if (it->scope == Scope::Typed && it->tag == tag) {
        const bool matches_new = it->key == key && it->setting == setting && it->document == document;
        const bool matches_previous = !previous_key.empty() && it->key == previous_key &&
                                      it->setting == previous_setting &&
                                      it->document == previous_document;
        if (it->changed && (matches_new || matches_previous)) {
          changed = true;
        }
        it = erase_entry(it);
      }
      else {
        ++it;
      }
    }
  }
  for (auto it = entries.begin(); it != entries.end(); ++it) {
    if (it->key == key && it->folder == folder && it->scope == scope && it->tag == tag) {
      it->recursive = it->recursive || recursive;
      it->facts = facts;
      if (exact) {
        it->write_root = std::move(write_root);
        publish_exact_paths();
      }
      return true;
    }
  }
  entries.push_back(Entry{key, folder, recursive, scope, tag, facts, setting, document, changed, std::move(write_root)});
  if (scope == Scope::Typed) {
    typed_count.fetch_add(1, std::memory_order_release);
  }
  if (trim() || exact) {
    publish_exact_paths();
  }
  return true;
}

bool matches(const std::string &key, const Facts &now, const bool picks)
{
  std::lock_guard<std::mutex> guard(lock);
  for (const Entry &entry : entries) {
    if (entry.scope != Scope::Typed && entry.scope != Scope::Run && (picks || entry.scope != Scope::Pick) &&
        entry_matches(entry, key, now))
    {
      return true;
    }
  }
  return false;
}

bool matches_typed(const std::string &key, const std::string &tag)
{
  if (!has_any_typed()) {
    return false;
  }
  std::lock_guard<std::mutex> guard(lock);
  for (const Entry &entry : entries) {
    if (entry.scope == Scope::Typed && entry.tag == tag &&
        typed_path_covers(key, entry.key, entry.folder))
    {
      return true;
    }
  }
  return false;
}

bool has_any_typed()
{
  return typed_count.load(std::memory_order_acquire) != 0;
}

bool typed_path_covers(const std::string &key, const std::string &setting, const bool folder)
{
  return !key.empty() && !setting.empty() &&
         (key == setting || (folder ? parent_of(key) == setting : pattern_matches(setting, key)));
}

bool matches_typed_value(const std::string &key,
                         const std::string &tag,
                         const std::string &setting,
                         const std::string &document,
                         const bool require_change)
{
  if (!has_any_typed()) {
    return false;
  }
  std::lock_guard guard(lock);
  for (const Entry &entry : entries) {
    if (entry.scope == Scope::Typed && entry.tag == tag && entry.key == key &&
        entry.setting == setting && entry.document == document &&
        (!require_change || entry.changed))
    {
      return true;
    }
  }
  return false;
}

bool file_named_in(const std::string &folder, const bool at_any_depth)
{
  std::lock_guard<std::mutex> guard(lock);
  for (const Entry &entry : entries) {
    if (entry.scope == Scope::Session && !entry.folder &&
        (at_any_depth ? inside(entry.key, folder) : parent_of(entry.key) == folder))
    {
      return true;
    }
  }
  return false;
}

bool identity_named(const Facts &now)
{
  std::lock_guard<std::mutex> guard(lock);
  for (const Entry &entry : entries) {
    if (!entry.folder && entry.scope != Scope::Run && same_file(entry.facts, now)) {
      return true;
    }
  }
  return false;
}

bool program_named(const std::string &key, const Facts &now)
{
  std::lock_guard<std::mutex> guard(lock);
  for (const Entry &entry : entries) {
    if (!entry.folder && entry_matches(entry, key, now) && same_content(entry.facts, now)) {
      return true;
    }
  }
  return false;
}

bool add_program(const std::string &key, const Facts &facts, const bool keep_captured)
{
  if (key.empty() || facts.link || !facts.exists || facts.directory) {
    return false;
  }
  std::lock_guard<std::mutex> guard(lock);
  for (Entry &entry : entries) {
    if (entry.key == key && entry.scope == Scope::Run) {
      if (keep_captured && !same_content(entry.facts, facts)) {
        return false; /* Changed since it was captured, after a script ran: never blessed by finding it again. */
      }
      entry.facts = facts;
      return true;
    }
  }
  size_t programs = 0;
  for (const Entry &entry : entries) {
    programs += entry.scope == Scope::Run ? 1 : 0;
  }
  if (programs >= PROGRAMS_KEPT) {
    return false; /* Never evicted to make room: a program past the bound is not recorded, so it does not run. */
  }
  entries.push_back(Entry{key, false, false, Scope::Run, "", facts, {}, {}, false, std::nullopt});
  if (trim()) {
    publish_exact_paths();
  }
  return true;
}

bool program_changed(const std::string &key, const Facts &now)
{
  std::lock_guard<std::mutex> guard(lock);
  for (const Entry &entry : entries) {
    if (entry.scope == Scope::Run && entry.key == key) {
      return !same_content(entry.facts, now);
    }
  }
  return false;
}

bool pick_matches(const std::string &key)
{
  if (key.empty()) {
    return false;
  }
  std::lock_guard<std::mutex> guard(lock);
  for (const Entry &entry : entries) {
    if (entry.scope == Scope::Pick && entry.folder && entry.key == key) {
      return true;
    }
  }
  return false;
}

void forget_project(const std::string &key)
{
  if (key.empty()) {
    return;
  }
  std::lock_guard<std::mutex> guard(lock);
  for (auto it = entries.begin(); it != entries.end();) {
    if (it->scope == Scope::Project && it->folder && it->key == key) {
      it = erase_entry(it);
    }
    else {
      ++it;
    }
  }
}

void forget(const std::string &key, bool folder, bool calls_only)
{
  std::lock_guard<std::mutex> guard(lock);
  bool removed_vouch = false;
  for (auto it = entries.begin(); it != entries.end();) {
    /* Never one kept for the process (a program's record, a fixed folder: `kept_for_the_process`): narrowing is
     * anyone's (a script's unvouch_path), and neither could be made again after a script region. */
    const bool match = it->key == key && it->folder == folder && !kept_for_the_process(*it) &&
                       (!calls_only || it->scope == Scope::Call);
    removed_vouch |= match && it->write_root.has_value();
    it = match ? erase_entry(it) : it + 1;
  }
  if (removed_vouch) {
    publish_exact_paths();
  }
}

void forget_scope(Scope scope)
{
  std::lock_guard<std::mutex> guard(lock);
  bool removed = false;
  for (auto it = entries.begin(); it != entries.end();) {
    if (it->scope == scope) {
      removed = true;
      it = erase_entry(it);
    }
    else {
      ++it;
    }
  }
  if (removed && (scope == Scope::Pick || scope == Scope::Typed)) {
    publish_exact_paths();
  }
}

void forget_tag(const std::string &tag)
{
  if (!has_any_typed()) {
    return;
  }
  std::lock_guard<std::mutex> guard(lock);
  bool removed = false;
  for (auto it = entries.begin(); it != entries.end();) {
    if (it->scope == Scope::Typed && it->tag == tag) {
      removed = true;
      it = erase_entry(it);
    }
    else {
      ++it;
    }
  }
  if (removed) {
    publish_exact_paths();
  }
}

size_t count()
{
  std::lock_guard<std::mutex> guard(lock);
  return entries.size();
}

}  // namespace blender::angelo_guard::vouches
