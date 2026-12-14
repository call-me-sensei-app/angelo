/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <optional>
#include <set>
#include <string>
#include <string_view>

namespace blender::angelo_guard::root_keys {

using Names = std::set<std::string, std::less<>>;

inline bool inside(const std::string_view path, const std::string_view root, const char sep)
{
  return path == root ||
         (path.size() > root.size() && path.starts_with(root) &&
          ((!root.empty() && root.back() == sep) || path[root.size()] == sep));
}

/** Find the nearest named ancestor without scanning the set or allocating a prefix string. */
template<typename Keys>
inline std::optional<std::string_view> deepest(const Keys &keys, std::string_view path, const char sep)
{
  while (!path.empty()) {
    if (keys.contains(path)) {
      return path;
    }
    const size_t cut = path.rfind(sep);
    if (cut == std::string_view::npos) {
      break;
    }
    const bool root_separator = cut == 0 || (sep == '\\' && cut == 2 && path[1] == ':');
    const size_t length = cut + (root_separator ? 1 : 0);
    if (length == path.size()) {
      break;
    }
    path = path.substr(0, length);
  }
  return std::nullopt;
}

/** Equality or a descendant of the already trimmed path. */
inline bool above(const Names &keys, const std::string_view path, const std::string_view prefix)
{
  if (keys.contains(path)) {
    return true;
  }
  const auto first = keys.lower_bound(prefix);
  return first != keys.end() && first->starts_with(prefix);
}

}  // namespace blender::angelo_guard::root_keys
