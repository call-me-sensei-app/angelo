/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The deny-read glob matcher (bpy_angelo_guard_confine_policy.hh): policy_globs.py's `matches`, `_components`,
 * `component` and `_class`, in the same order, on Unicode code points.
 */

#include "bpy_angelo_guard_confine_policy.hh"

#include <algorithm>

#include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard {

namespace {

/** UTF-8 to code points; an invalid byte stands for itself (never dropped: dropping could make a name match). */
std::u32string code_points(const std::string &text)
{
  std::u32string out;
  for (size_t i = 0; i < text.size();) {
    const unsigned char c = text[i];
    int extra = c >= 0xF0 ? 3 : c >= 0xE0 ? 2 : c >= 0xC0 ? 1 : 0;
    char32_t value = extra == 3 ? (c & 0x07) : extra == 2 ? (c & 0x0F) : extra == 1 ? (c & 0x1F) : c;
    bool valid = c < 0x80 || extra > 0;
    for (int k = 1; valid && k <= extra; k++) {
      if (i + k >= text.size() || (static_cast<unsigned char>(text[i + k]) & 0xC0) != 0x80) {
        valid = false;
        break;
      }
      value = (value << 6) | (static_cast<unsigned char>(text[i + k]) & 0x3F);
    }
    if (!valid) {
      out.push_back(char32_t(c));
      i++;
      continue;
    }
    out.push_back(value);
    i += size_t(extra) + 1;
  }
  return out;
}

std::vector<std::u32string> split(const std::u32string &text)
{
  std::vector<std::u32string> parts(1);
  for (const char32_t c : text) {
    if (c == U'/') {
      parts.emplace_back();
    }
    else {
      parts.back().push_back(c);
    }
  }
  return parts;
}

/** `_class`: whether `c` is in the class at `pattern[p]` (`[`), and the index after its `]` (npos: never closes). */
bool in_class(const std::u32string &pattern, size_t p, char32_t c, size_t &after)
{
  size_t cursor = p + 1;
  const bool negated = cursor < pattern.size() && (pattern[cursor] == U'!' || pattern[cursor] == U'^');
  if (negated) {
    cursor++;
  }
  const size_t first = cursor;
  bool found = false;
  while (cursor < pattern.size() && (pattern[cursor] != U']' || cursor == first)) {
    const char32_t low = pattern[cursor];
    if (cursor + 2 < pattern.size() && pattern[cursor + 1] == U'-' && pattern[cursor + 2] != U']') {
      found = found || (low <= c && c <= pattern[cursor + 2]);
      cursor += 3;
    }
    else {
      found = found || low == c;
      cursor++;
    }
  }
  if (cursor >= pattern.size()) {
    after = std::u32string::npos;
    return false;
  }
  after = cursor + 1;
  return found != negated;
}

/** Iterative two-pointer `_component` (polynomial worst-case; no exponential `*` backtracking). */
bool component(const std::u32string &pattern, const std::u32string &name, const bool escapes)
{
  size_t p = 0;
  size_t n = 0;
  const size_t plen = pattern.size();
  const size_t nlen = name.size();
  size_t star_p = std::u32string::npos;
  size_t star_n = 0;
  while (n < nlen) {
    if (p < plen && pattern[p] == U'*') {
      while (p < plen && pattern[p] == U'*') {
        p++;
      }
      if (p == plen) {
        return true;
      }
      star_p = p;
      star_n = n;
      continue;
    }
    if (p < plen) {
      char32_t c = pattern[p];
      if (c == U'?') {
        p++;
        n++;
        continue;
      }
      if (c == U'[') {
        size_t after;
        const bool matched = in_class(pattern, p, name[n], after);
        if (after != std::u32string::npos) {
          if (matched) {
            p = after;
            n++;
            continue;
          }
        }
        else if (name[n] == U'[') {
          /* Unclosed: a literal "[". */
          p++;
          n++;
          continue;
        }
      }
      else {
        size_t next_p = p;
        if (escapes && c == U'\\' && next_p + 1 < plen) {
          next_p++;
          c = pattern[next_p];
        }
        if (name[n] == c) {
          p = next_p + 1;
          n++;
          continue;
        }
      }
    }
    if (star_p != std::u32string::npos) {
      star_n++;
      p = star_p;
      n = star_n;
      continue;
    }
    return false;
  }
  while (p < plen && pattern[p] == U'*') {
    p++;
  }
  return p == plen;
}

/** Iterative two-pointer `_components` (polynomial worst-case; no exponential `**` backtracking). */
bool components(const std::vector<std::u32string> &wanted,
                const std::vector<std::u32string> &parts,
                const size_t count,
                const bool escapes)
{
  size_t i = 0;
  size_t j = 0;
  const size_t wlen = wanted.size();
  size_t star_i = std::string::npos;
  size_t star_j = 0;
  while (j < count) {
    if (i < wlen && wanted[i] == U"**") {
      while (i < wlen && wanted[i] == U"**") {
        i++;
      }
      if (i == wlen) {
        return true; /* j < count: trailing "**" matches at least one component. */
      }
      star_i = i;
      star_j = j;
      continue;
    }
    if (i < wlen && component(wanted[i], parts[j], escapes)) {
      i++;
      j++;
      continue;
    }
    if (star_i != std::string::npos) {
      star_j++;
      i = star_i;
      j = star_j;
      continue;
    }
    return false;
  }
  return i == wlen;
}

bool is_win_drive_root(const std::string &text, const size_t len)
{
  return len == 2 && ((text[0] >= 'a' && text[0] <= 'z') || (text[0] >= 'A' && text[0] <= 'Z')) && text[1] == ':';
}

std::string trim_folded(std::string text)
{
  while (text.size() > 1 && text.back() == '/') {
    if (text.size() == 3 && is_win_drive_root(text, 2)) {
      break;
    }
    text.pop_back();
  }
  return text;
}

std::string glob_literal_prefix(const std::string &pattern, const bool escapes)
{
  size_t index = 0;
  const size_t end = pattern.size();
  while (index < end) {
    const char c = pattern[index];
    if (escapes && c == '\\') {
      index += 2;
      continue;
    }
    if (c == '*' || c == '?' || c == '[' || c == '{') {
      break;
    }
    index++;
  }
  if (index >= end) {
    return trim_folded(pattern);
  }
  if (index == 0) {
    return {};
  }
  const size_t cut = pattern.rfind('/', index - 1);
  if (cut == std::string::npos) {
    return {};
  }
  if (cut == 0 || is_win_drive_root(pattern, cut)) {
    return pattern.substr(0, cut + 1);
  }
  return trim_folded(pattern.substr(0, cut));
}

}  // namespace

bool policy_glob_matches(const std::string &pattern, const std::string &path, const bool escapes)
{
  const std::vector<std::u32string> wanted = split(code_points(pattern));
  const std::vector<std::u32string> parts = split(code_points(path));
  for (size_t count = 1; count <= parts.size(); count++) {
    if (components(wanted, parts, count, escapes)) {
      return true;
    }
  }
  return false;
}

void PolicyGlobs::add(const std::string &pattern)
{
  std::lock_guard guard(lock_);
  if (std::find(patterns_.begin(), patterns_.end(), pattern) == patterns_.end()) {
    patterns_.push_back(pattern);
#ifdef _WIN32
    const bool escapes = false;
#else
    const bool escapes = true;
#endif
    const std::string prefix = glob_literal_prefix(pattern, escapes);
    if (!prefix.empty() && std::find(prefixes_.begin(), prefixes_.end(), prefix) == prefixes_.end()) {
      prefixes_.push_back(prefix);
    }
  }
}

bool PolicyGlobs::holds(const std::string &resolved) const
{
  std::lock_guard guard(lock_);
  if (patterns_.empty()) {
    return false;
  }
  /* `key` folds case where the file system ignores it and spells Windows' separator; patterns use `/`. */
  std::string folded = key(resolved);
#ifdef _WIN32
  std::replace(folded.begin(), folded.end(), '\\', '/');
  const bool escapes = false;
#else
  const bool escapes = true;
#endif
  for (const std::string &pattern : patterns_) {
    if (policy_glob_matches(pattern, folded, escapes)) {
      return true;
    }
  }
  return false;
}

bool PolicyGlobs::above(const std::string &resolved) const
{
  std::lock_guard guard(lock_);
  if (prefixes_.empty()) {
    return false;
  }
  std::string folded = key(resolved);
#ifdef _WIN32
  std::replace(folded.begin(), folded.end(), '\\', '/');
#endif
  folded = trim_folded(std::move(folded));
  if (folded.empty()) {
    return false;
  }
  const std::string slash = folded.back() == '/' ? folded : folded + '/';
  for (const std::string &prefix : prefixes_) {
    if (prefix == folded || prefix.starts_with(slash)) {
      return true;
    }
  }
  return false;
}

size_t PolicyGlobs::size() const
{
  std::lock_guard guard(lock_);
  return patterns_.size();
}

}  // namespace blender::angelo_guard
