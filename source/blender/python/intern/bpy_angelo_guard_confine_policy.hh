/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Deny-read rules of a person's or organization's file policy (policy_deny_read.py; doc/angelo/
 * script_confinement.rst, "Deny-read policies"): the glob patterns a confined access may not reach. Literal folders
 * and files are `Folders::policy_roots`; patterns are here. The matcher is policy_globs.py's, rule for rule
 * (tests/python/angelo_agent/policy_glob_cases.json, checked against both).
 */

#pragma once

#include <mutex>
#include <string>
#include <vector>

namespace blender::angelo_guard {

/** Whether the folded, brace-free absolute `pattern` (`/`-separated) matches the folded absolute `path` or a folder
 * above it: `*` and `?` within one component (`?` is one character, not one byte), `**` as a whole component any
 * number of components (last: at least one), `[...]` one character of a class (`!`/`^` negates; unclosed: literal),
 * `\` escapes the next character when `escapes` (POSIX). */
bool policy_glob_matches(const std::string &pattern, const std::string &path, bool escapes);

/** The patterns, folded by Python (`policy_globs.fold`). Add-only. Thread-safe. */
class PolicyGlobs {
 public:
  void add(const std::string &pattern);
  /** Whether `resolved` (as `resolve` gives it) or a folder above it matches one of the patterns. */
  bool holds(const std::string &resolved) const;
  /** Whether `resolved` is or lies above any pattern's literal folder prefix (e.g. parent-folder moves). */
  bool above(const std::string &resolved) const;
  size_t size() const;

 private:
  mutable std::mutex lock_;
  std::vector<std::string> patterns_;
  std::vector<std::string> prefixes_;
};

}  // namespace blender::angelo_guard
