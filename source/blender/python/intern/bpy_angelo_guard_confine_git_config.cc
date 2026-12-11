/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Read the pathname directives in Git's local configuration without invoking Git. */

#include <charconv>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_git_config.hh"

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>
#else
#  include <fcntl.h>
#  include <sys/stat.h>
#  include <unistd.h>
#endif

namespace blender::angelo_guard::git_config {

#ifdef _WIN32
static std::string environment(const wchar_t *name)
{
  /* BLI_getenv uses shared temporary storage on Windows. Write checks can run on more than one thread. */
  const DWORD size = GetEnvironmentVariableW(name, nullptr, 0);
  if (size <= 1) {
    return {};
  }
  std::wstring value(size, L'\0');
  const DWORD length = GetEnvironmentVariableW(name, value.data(), size);
  if (length == 0 || length >= size) {
    return {};
  }
  value.resize(length);
  return windows_utf8_from_wide(value);
}
#else
static std::string environment(const char *name)
{
  const char *value = std::getenv(name);
  return value ? value : "";
}
#endif

bool is_separator(const char character)
{
#ifdef _WIN32
  return character == '\\' || character == '/';
#else
  return character == '/';
#endif
}

std::string_view parent(const std::string_view path)
{
#ifdef _WIN32
  const size_t cut = path.find_last_of("/\\");
#else
  const size_t cut = path.find_last_of('/');
#endif
  if (cut == std::string_view::npos) {
    return {};
  }
  const bool root = cut == 0 || (separator == '\\' && cut == 2 && path[1] == ':');
  return path.substr(0, cut + root);
}

std::string join(const std::string_view directory, const std::string_view name)
{
  std::string path(directory);
  if (!path.empty() && !is_separator(path.back())) {
    path += separator;
  }
  path += name;
  return path;
}

std::optional<std::string> absolute_name(const std::string_view directory, const std::string_view name)
{
  if (name.empty() || name.find('\0') != std::string_view::npos) {
    return std::nullopt;
  }
#ifdef _WIN32
  if (name.size() > 1 && name[1] == ':') {
    return name.size() > 2 && is_separator(name[2]) ? std::optional(std::string(name)) : std::nullopt;
  }
  if (is_separator(name.front()) && (name.size() == 1 || !is_separator(name[1])) &&
      directory.size() >= 2 && directory[1] == ':')
  {
    return std::string(directory.substr(0, 2)) + std::string(name);
  }
#endif
  if (is_separator(name.front())) {
    return std::string(name);
  }
  return directory.empty() ? std::nullopt : std::optional(join(directory, name));
}

std::optional<std::string> path_value(const std::string_view directory,
                                      const std::string_view value,
                                      const std::string_view home)
{
  if (value.starts_with("%(prefix)/")) {
    return std::nullopt; /* The prefix belongs to the Git executable that consumes this config. */
  }
  if (!value.starts_with('~')) {
    return absolute_name(directory, value);
  }
  size_t end = 1;
  while (end < value.size() && !is_separator(value[end])) {
    end++;
  }
  if (value.find('\0') != std::string_view::npos) {
    return std::nullopt;
  }
#ifdef _WIN32
  const std::string user = end > 1 ? environment(L"USERNAME") : std::string();
#else
  const std::string user = end > 1 ? environment("USER") : std::string();
#endif
  /* Foreign accounts may require a network directory service. */
  if (home.empty() || (end > 1 && value.substr(1, end - 1) != user)) {
    return std::nullopt;
  }
  return end == value.size() ? std::string(home) : join(home, value.substr(end + 1));
}

std::optional<std::string> read_text(const std::string &path, const PathStamp &stamp)
{
  constexpr size_t max_file_bytes = 256 * 1024;
  if (stamp.size > max_file_bytes) {
    return std::nullopt;
  }
#ifdef _WIN32
  std::wstring wide;
  if (!utf8_to_wide(path, wide)) {
    return std::nullopt;
  }
  const HANDLE entry = HANDLE(open_for_lookup(wide, false));
  if (entry == INVALID_HANDLE_VALUE) {
    return std::nullopt;
  }
  const auto locally_available = [&](const HANDLE handle) {
    const PathInfo info = path_info_from_handle(handle, false);
    return info.kind == EntryKind::File && !info.offline && info.stamp == stamp;
  };
  HANDLE input = INVALID_HANDLE_VALUE;
  if (locally_available(entry)) {
    input = ReOpenFile(entry, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                       FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_OPEN_NO_RECALL);
  }
  CloseHandle(entry);
  if (input == INVALID_HANDLE_VALUE) {
    return std::nullopt;
  }
  std::string text(size_t(stamp.size) + 1, '\0');
  DWORD bytes = 0;
  const bool complete = locally_available(input) &&
                        ReadFile(input, text.data(), DWORD(text.size()), &bytes, nullptr) &&
                        bytes == stamp.size && locally_available(input);
  CloseHandle(input);
#else
  /* Even a file swapped for a FIFO or a link between the metadata query and open cannot block this read. */
  const int fd = open(path.c_str(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
  if (fd < 0) {
    return std::nullopt;
  }
  struct stat info;
  if (fstat(fd, &info) != 0 || !S_ISREG(info.st_mode) || path_info_from_stat(info).stamp != stamp) {
    close(fd);
    return std::nullopt;
  }
  FILE *input = fdopen(fd, "rb");
  if (!input) {
    close(fd);
  }
  if (!input) {
    return std::nullopt;
  }
  std::string text(size_t(stamp.size) + 1, '\0');
  const size_t bytes = std::fread(text.data(), 1, text.size(), input);
  const bool complete = !std::ferror(input) && bytes == stamp.size;
  std::fclose(input);
#endif
  const PathInfo after = path_info(path, false);
  if (!complete || after.kind != EntryKind::File || after.offline || after.stamp != stamp) {
    return std::nullopt;
  }
  text.resize(bytes);
  return text;
}

namespace {

enum class Section { Unknown, Core, Include, Init, Extensions, Credential };

bool space(const char character)
{
  return character == ' ' || character == '\t' || character == '\r' || character == '\v' || character == '\f';
}

std::string_view skip_space(std::string_view text)
{
  while (!text.empty() && space(text.front())) {
    text.remove_prefix(1);
  }
  return text;
}

bool equal_folded(const std::string_view text, const std::string_view lower)
{
  if (text.size() != lower.size()) {
    return false;
  }
  for (size_t i = 0; i < text.size(); i++) {
    const char c = text[i];
    if ((c >= 'A' && c <= 'Z' ? c + ('a' - 'A') : c) != lower[i]) {
      return false;
    }
  }
  return true;
}

std::optional<std::string> first_absolute_program(std::string_view value)
{
  value = skip_space(value);
  if (value.starts_with('!')) {
    value = skip_space(value.substr(1));
  }
  std::string program;
  char quote = '\0';
  for (size_t index = 0; index < value.size(); index++) {
    const char c = value[index];
    if (c == quote) {
      quote = '\0';
    }
    else if (!quote && (c == '\'' || c == '"')) {
      quote = c;
    }
    else if (!quote && space(c)) {
      break;
    }
    else if (c == '\\' && quote != '\'' && index + 1 < value.size() &&
             (space(value[index + 1]) || value[index + 1] == '"'))
    {
      program += value[++index];
    }
    else {
      program += c;
    }
  }
  return quote ? std::nullopt : absolute_name({}, program);
}

bool comment(const char character)
{
  return character == '#' || character == ';';
}

/* Physical lines end in a continuation only when the last backslash is unescaped and outside a comment. */
bool continues(const std::string_view line, bool &quoted)
{
  for (size_t i = 0; i < line.size(); i++) {
    const char c = line[i];
    if (c == '\\') {
      if (++i == line.size()) {
        return true;
      }
    }
    else if (c == '"') {
      quoted = !quoted;
    }
    else if (!quoted && comment(c)) {
      return false;
    }
  }
  return false;
}

std::optional<std::string> decode_value(const std::string_view value)
{
  std::string decoded;
  size_t kept = 0;
  bool quoted = false;
  for (size_t i = 0; i < value.size(); i++) {
    const char c = value[i];
    if (c == '"') {
      quoted = !quoted;
      continue;
    }
    if (!quoted && comment(c)) {
      break;
    }
    if (c == '\\') {
      if (++i == value.size()) {
        return std::nullopt;
      }
      switch (value[i]) {
        case '\\':
        case '"': decoded += value[i]; break;
        case 'n': decoded += '\n'; break;
        case 't': decoded += '\t'; break;
        case 'b': decoded += '\b'; break;
        default: return std::nullopt;
      }
      kept = decoded.size();
      continue;
    }
    decoded += c;
    if (quoted || !space(c)) {
      kept = decoded.size();
    }
  }
  if (quoted) {
    return std::nullopt;
  }
  decoded.resize(kept);
  return decoded;
}

std::string_view read_section(std::string_view line, Section &section)
{
  section = Section::Unknown;
  bool quoted = false;
  for (size_t i = 1; i < line.size(); i++) {
    if (quoted && line[i] == '\\') {
      i++;
    }
    else if (line[i] == '"') {
      quoted = !quoted;
    }
    else if (!quoted && line[i] == ']') {
      const std::string_view name = line.substr(1, i - 1);
      if (equal_folded(name, "core")) {
        section = Section::Core;
      }
      else if (equal_folded(name, "include")) {
        section = Section::Include;
      }
      else if (equal_folded(name, "init")) {
        section = Section::Init;
      }
      else if (equal_folded(name, "extensions")) {
        section = Section::Extensions;
      }
      else if (equal_folded(name, "credential") ||
               (name.size() > 10 && equal_folded(name.substr(0, 10), "credential") &&
                (space(name[10]) || name[10] == '.')))
      {
        section = Section::Credential;
      }
      else if (name.size() > 9 && equal_folded(name.substr(0, 9), "includeif")) {
        const auto condition = skip_space(name.substr(9));
        if (condition.size() >= 2 &&
            ((space(name[9]) && condition.front() == '"' && condition.back() == '"') || name[9] == '.'))
        {
          /* All declared conditional targets are held. Branch changes or Git's invocation can select any of them. */
          section = Section::Include;
        }
      }
      return skip_space(line.substr(i + 1));
    }
  }
  return {};
}

}  // namespace

std::optional<bool> boolean_value(const std::string_view value)
{
  for (const std::string_view yes : {"true", "yes", "on"}) {
    if (equal_folded(value, yes)) {
      return true;
    }
  }
  for (const std::string_view no : {"false", "no", "off", ""}) {
    if (equal_folded(value, no)) {
      return false;
    }
  }
  int number;
  const auto parsed = std::from_chars(value.data(), value.data() + value.size(), number);
  return parsed.ec == std::errc() && parsed.ptr == value.data() + value.size() ? std::optional(number != 0) :
                                                                                std::nullopt;
}

std::vector<PathDirective> read_directives(std::string_view text, const size_t limit)
{
  if (text.starts_with("\xef\xbb\xbf")) {
    text.remove_prefix(3);
  }
  Section section = Section::Unknown;
  std::vector<PathDirective> directives;
  std::string continued;
  bool quoted = false;
  while (!text.empty() && directives.size() < limit) {
    const size_t end = text.find('\n');
    std::string_view line = text.substr(0, end);
    text = end == std::string_view::npos ? std::string_view() : text.substr(end + 1);
    if (line.ends_with('\r')) {
      line.remove_suffix(1);
    }
    if (line.ends_with('\\') && continues(line, quoted)) {
      continued += line.substr(0, line.size() - 1);
      continue;
    }
    quoted = false;
    if (!continued.empty()) {
      continued += line;
      line = continued;
    }
    line = skip_space(line);
    if (line.starts_with('[')) {
      line = read_section(line, section);
    }
    const size_t equals = line.find('=');
    std::string_view name = line.substr(0, equals);
    while (!name.empty() && space(name.back())) {
      name.remove_suffix(1);
    }
    std::optional<Directive> directive;
    if (section == Section::Core && equal_folded(name, "hookspath")) {
      directive = Directive::Hooks;
    }
    else if (section == Section::Core && equal_folded(name, "fsmonitor")) {
      directive = Directive::Fsmonitor;
    }
    else if (section == Section::Include && equal_folded(name, "path")) {
      directive = Directive::Include;
    }
    else if (section == Section::Init && equal_folded(name, "templatedir")) {
      directive = Directive::Template;
    }
    else if (section == Section::Extensions && equal_folded(name, "worktreeconfig")) {
      directive = Directive::WorktreeConfig;
    }
    else if (section == Section::Core && equal_folded(name, "askpass")) {
      directive = Directive::AskPass;
    }
    else if ((section == Section::Core && equal_folded(name, "sshcommand")) ||
             (section == Section::Credential && equal_folded(name, "helper")))
    {
      directive = Directive::Program;
    }
    if (directive) {
      auto value = equals == std::string_view::npos ? std::optional(std::string("true")) :
                                                       decode_value(skip_space(line.substr(equals + 1)));
      if (value && !(equals == std::string_view::npos && *directive != Directive::Fsmonitor &&
                     *directive != Directive::WorktreeConfig))
      {
        if (*directive == Directive::Program) {
          value = first_absolute_program(*value);
        }
        else if (*directive == Directive::AskPass) {
          value = absolute_name({}, *value);
        }
        if (value) {
          directives.emplace_back(*directive, std::move(*value));
        }
      }
    }
    continued.clear();
  }
  return directives;
}

}  // namespace blender::angelo_guard::git_config
