/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <cstddef>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_git.hh"

namespace blender::angelo_guard::git_config {

#ifdef _WIN32
constexpr char separator = '\\';
#else
constexpr char separator = '/';
#endif

bool is_separator(char character);
std::string_view parent(std::string_view path);
std::string join(std::string_view directory, std::string_view name);
std::optional<std::string> absolute_name(std::string_view directory, std::string_view name);
std::optional<std::string> path_value(std::string_view directory,
                                      std::string_view value,
                                      std::string_view home);

/** Bounded read of a regular, already resolved local file. The result belongs to the supplied stamp. */
std::optional<std::string> read_text(const std::string &path, const PathStamp &stamp);

enum class Directive { Hooks, Include, Template, Fsmonitor, WorktreeConfig, Program, AskPass };
using PathDirective = std::pair<Directive, std::string>;
/** Git config's file syntax, restricted to settings that select startup paths. */
std::vector<PathDirective> read_directives(std::string_view text, size_t limit);
std::optional<bool> boolean_value(std::string_view value);

}  // namespace blender::angelo_guard::git_config
