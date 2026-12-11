/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * What confined scripts changed in Angelo's folder sets, and which folder records can be compacted.
 */

#include "bpy_angelo_guard_confine_changes.hh"
#include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard {

#ifdef _WIN32
static const char SEP = '\\';
#else
static const char SEP = '/';
#endif

std::string trimmed_key(const std::string &resolved)
{
  std::string result = key(resolved);
  while (result.size() > 1 && result.back() == SEP && !(result.size() == 3 && result[1] == ':')) {
    result.pop_back();
  }
  return result;
}

bool Folders::compactable(const std::string &folder_key) const
{
  /* A folder recorded whole must hold none of Angelo's roots (a home folder holds the state folder, the chat's
   * workspace is a root itself): everything below it would count as a script's. */
  for (const Roots *roots :
       {&private_roots, &startup_roots, &os_startup_roots, &tool_roots, &chat_parents, &trusted_roots})
  {
    if (roots->above(folder_key)) {
      return false;
    }
  }
  return !chat_parents.parent_of(folder_key); /* A chat's own folder is a root itself. */
}

bool Folders::script_wrote(const std::string &path) const
{
  const std::optional<std::string> resolved = resolve(path);
  if (!resolved) {
    return true; /* Fail closed: what can't be resolved is not the person's. */
  }
  return changes_wrote(trimmed_key(*resolved)) != Made::No;
}

bool Folders::script_changed(const std::string &path) const
{
  /* Path records only (a folder or a link is known by its path; no file content to match). Asked by where `path`
   * resolves and by its own name below its resolved parent: a link a script put here is recorded at its own name, and
   * resolving would follow it to a target nobody recorded (the review of 9533c52a698, NIT-1). */
  const auto recorded = [](const std::string &resolved) {
    return changes_made(trimmed_key(resolved), [] { return false; }) != Made::No;
  };
  if (const std::optional<std::string> resolved = resolve(path); resolved && recorded(*resolved)) {
    return true;
  }
  const size_t cut = path.find_last_of("/\\");
  if (cut == std::string::npos || cut == 0 || cut + 1 >= path.size()) {
    return false;
  }
  const std::optional<std::string> parent = resolve(path.substr(0, cut));
  return parent && recorded(*parent + (parent->back() == SEP ? "" : std::string(1, SEP)) + path.substr(cut + 1));
}

bool Folders::agent_made(const std::string &path) const
{
  const std::optional<std::string> resolved = resolve(path);
  if (!resolved) {
    return false;
  }
  if (tool_roots.holds(*resolved, ancestors(*resolved))) {
    return true;
  }
  /* By path everywhere; by identity and content outside installed folders, which scripts can't write: a file
   * there arrived by an install, and installed code is installed whatever its bytes. */
  const auto outside_installed = [&]() { return !trusted_roots.holds(*resolved, {}); };
  switch (changes_made(trimmed_key(*resolved), outside_installed)) {
    case Made::Yes:
      return true;
    case Made::Unknown:
      return outside_installed(); /* Fail closed: only installed code loads. */
    case Made::No:
      break;
  }
  return false;
}

int Folders::forget(const std::string &folder) const
{
  const std::optional<std::string> resolved = resolve(folder);
  if (!resolved || !folder_identity(*resolved)) {
    return -2;
  }
  return changes_forget(trimmed_key(*resolved));
}

}  // namespace blender::angelo_guard
