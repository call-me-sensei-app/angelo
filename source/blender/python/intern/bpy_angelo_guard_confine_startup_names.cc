/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>
#include <cctype>
#include <cstddef>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include "BLI_path_utils.hh"

#include "bpy_angelo_guard_confine_startup.hh"

namespace blender::angelo_guard {

namespace {

#ifdef _WIN32
constexpr std::string_view separators = "/\\";
#else
constexpr std::string_view separators = "/";
#endif

char ascii_lower(const char ch)
{
  return (ch >= 'A' && ch <= 'Z') ? char(ch + ('a' - 'A')) : ch;
}

bool starts_with_folded(const std::string_view name, const std::string_view prefix)
{
  if (name.size() < prefix.size()) {
    return false;
  }
  for (size_t i = 0; i < prefix.size(); ++i) {
    if (ascii_lower(name[i]) != prefix[i]) {
      return false;
    }
  }
  return true;
}

bool equals_folded(const std::string_view name, const std::string_view literal)
{
  return name.size() == literal.size() && starts_with_folded(name, literal);
}

/** Strip the 29 HFS+ / Unicode default-ignorable format characters (CVE-2014-9390; matches
 * `write_roots_policy._IGNORABLE_CHARS`): U+00AD, U+180E, U+200B..U+200F, U+202A..U+202E,
 * U+2060..U+206F, U+FEFF. Fast-paths pure ASCII without allocation. */
bool has_non_ascii(const std::string_view s)
{
  for (const unsigned char ch : s) {
    if (ch >= 0x80) {
      return true;
    }
  }
  return false;
}

std::string strip_ignorables(const std::string_view input)
{
  std::string out;
  out.reserve(input.size());
  size_t i = 0;
  const size_t n = input.size();
  while (i < n) {
    const unsigned char b0 = static_cast<unsigned char>(input[i]);
    if (b0 < 0x80) {
      out.push_back(char(b0));
      ++i;
      continue;
    }
    /* U+00AD: C2 AD */
    if (b0 == 0xC2 && i + 1 < n && static_cast<unsigned char>(input[i + 1]) == 0xAD) {
      i += 2;
      continue;
    }
    if (i + 2 < n) {
      const unsigned char b1 = static_cast<unsigned char>(input[i + 1]);
      const unsigned char b2 = static_cast<unsigned char>(input[i + 2]);
      /* U+180E: E1 A0 8E */
      if (b0 == 0xE1 && b1 == 0xA0 && b2 == 0x8E) {
        i += 3;
        continue;
      }
      /* U+200B..U+200F (E2 80 8B..8F) and U+202A..U+202E (E2 80 AA..AE) */
      if (b0 == 0xE2 && b1 == 0x80 &&
          ((b2 >= 0x8B && b2 <= 0x8F) || (b2 >= 0xAA && b2 <= 0xAE)))
      {
        i += 3;
        continue;
      }
      /* U+2060..U+206F: E2 81 A0..AF */
      if (b0 == 0xE2 && b1 == 0x81 && b2 >= 0xA0 && b2 <= 0xAF) {
        i += 3;
        continue;
      }
      /* U+FEFF: EF BB BF */
      if (b0 == 0xEF && b1 == 0xBB && b2 == 0xBF) {
        i += 3;
        continue;
      }
    }
    out.push_back(char(b0));
    ++i;
  }
  return out;
}

std::string_view next_raw_component(std::string_view &path)
{
  const size_t cut = path.find_first_of(separators);
  const std::string_view component = path.substr(0, cut);
  path = cut == std::string_view::npos ? std::string_view() : path.substr(cut + 1);
  return component;
}

std::string_view trim_win_ads(std::string_view component)
{
#ifdef _WIN32
  if (component == "." || component == "..") {
    return component;
  }
  const size_t colon = component.find(':');
  if (colon != std::string_view::npos) {
    component = component.substr(0, colon);
  }
#endif
  return component;
}

std::string_view trim_trailing_dots_spaces(std::string_view s)
{
  if (s == "." || s == "..") {
    return s;
  }
  const size_t last = s.find_last_not_of(" .");
  if (last == std::string_view::npos) {
    return std::string_view();
  }
  return s.substr(0, last + 1);
}

/** Normalize a single component for git/code matching: strip Win32 ADS, HFS+/Unicode ignorables,
 * and trailing dots/spaces (safely handling all-dot/space names without npos wrap). */
std::string fold_component(std::string_view component, const bool strip_trailing, std::string &scratch)
{
  component = trim_win_ads(component);
  std::string_view view = component;
  if (has_non_ascii(component)) {
    scratch = strip_ignorables(component);
    view = scratch;
  }
  if (strip_trailing) {
    view = trim_trailing_dots_spaces(view);
  }
  return std::string(view);
}

bool is_hidden_component(const std::string_view raw)
{
  if (raw.empty() || raw == "." || raw == "..") {
    return false;
  }
  const std::string_view no_ads = trim_win_ads(raw);
  std::string scratch;
  const std::string_view cleaned = has_non_ascii(no_ads) ? (scratch = strip_ignorables(no_ads),
                                                            std::string_view(scratch)) :
                                                           no_ads;
  if (cleaned.empty()) {
    return false;
  }
  /* Catches leading-dot files, "...", ". .", " . . ", "\u200c.git", "\u200c.env", and ignorable-padded "."/"..". */
  return cleaned.starts_with('.') || cleaned.find_last_not_of(" .") == std::string_view::npos;
}

bool is_git_short_name(const std::string_view name)
{
  if (name.size() < 5 || !starts_with_folded(name, "git~")) {
    return false;
  }
  for (size_t i = 4; i < name.size(); ++i) {
    if (name[i] < '0' || name[i] > '9') {
      return false;
    }
  }
  return true;
}

bool is_git_dir_name(const std::string_view name)
{
  return equals_folded(name, ".git") || is_git_short_name(name);
}

bool config_or_selector(const std::string_view name)
{
  return equals_folded(name, "config") || equals_folded(name, "config.lock") ||
         equals_folded(name, "config.worktree") || equals_folded(name, "config.worktree.lock") ||
         equals_folded(name, "commondir");
}

std::vector<std::string> parse_pathext_list(const std::string_view raw)
{
  std::vector<std::string> out;
  size_t pos = 0;
  while (pos < raw.size()) {
    const size_t sep = raw.find(';', pos);
    std::string_view item = raw.substr(pos, sep == std::string_view::npos ? sep : sep - pos);
    pos = (sep == std::string_view::npos) ? raw.size() : sep + 1;
    while (!item.empty() && std::isspace(static_cast<unsigned char>(item.front()))) {
      item.remove_prefix(1);
    }
    while (!item.empty() && std::isspace(static_cast<unsigned char>(item.back()))) {
      item.remove_suffix(1);
    }
    std::string scratch;
    std::string folded = fold_component(item, true, scratch);
    for (char &ch : folded) {
      ch = ascii_lower(ch);
    }
    if (folded.size() > 1 && folded.front() == '.' &&
        std::ranges::find(out, folded) == out.end())
    {
      out.push_back(std::move(folded));
    }
  }
  return out;
}

std::mutex pathext_test_lock;
std::optional<std::vector<std::string>> pathext_test_override;

const std::vector<std::string> &startup_pathext()
{
  static const std::vector<std::string> captured = [] {
    const char *env = BLI_getenv("PATHEXT");
    return env ? parse_pathext_list(env) : std::vector<std::string>{};
  }();
  return captured;
}

int hex_nibble(const char c)
{
  if (c >= '0' && c <= '9') {
    return c - '0';
  }
  if (c >= 'a' && c <= 'f') {
    return 10 + (c - 'a');
  }
  if (c >= 'A' && c <= 'F') {
    return 10 + (c - 'A');
  }
  return -1;
}

bool is_valid_utf8_no_nul(const std::string_view s)
{
  size_t i = 0;
  const size_t n = s.size();
  while (i < n) {
    const unsigned char b0 = static_cast<unsigned char>(s[i]);
    if (b0 == 0) {
      return false;
    }
    if (b0 < 0x80) {
      ++i;
      continue;
    }
    if (b0 >= 0xC2 && b0 <= 0xDF) {
      if (i + 1 >= n || (static_cast<unsigned char>(s[i + 1]) & 0xC0) != 0x80) {
        return false;
      }
      i += 2;
      continue;
    }
    if (b0 >= 0xE0 && b0 <= 0xEF) {
      if (i + 2 >= n) {
        return false;
      }
      const unsigned char b1 = static_cast<unsigned char>(s[i + 1]);
      const unsigned char b2 = static_cast<unsigned char>(s[i + 2]);
      if ((b1 & 0xC0) != 0x80 || (b2 & 0xC0) != 0x80) {
        return false;
      }
      if (b0 == 0xE0 && b1 < 0xA0) {
        return false;
      }
      if (b0 == 0xED && b1 >= 0xA0) {
        return false;
      }
      i += 3;
      continue;
    }
    if (b0 >= 0xF0 && b0 <= 0xF4) {
      if (i + 3 >= n) {
        return false;
      }
      const unsigned char b1 = static_cast<unsigned char>(s[i + 1]);
      const unsigned char b2 = static_cast<unsigned char>(s[i + 2]);
      const unsigned char b3 = static_cast<unsigned char>(s[i + 3]);
      if ((b1 & 0xC0) != 0x80 || (b2 & 0xC0) != 0x80 || (b3 & 0xC0) != 0x80) {
        return false;
      }
      if (b0 == 0xF0 && b1 < 0x90) {
        return false;
      }
      if (b0 == 0xF4 && b1 >= 0x90) {
        return false;
      }
      i += 4;
      continue;
    }
    return false;
  }
  return true;
}

std::optional<std::string> percent_decode_strict(const std::string_view input)
{
  std::string out;
  out.reserve(input.size());
  for (size_t i = 0; i < input.size(); ++i) {
    const char ch = input[i];
    if (ch == '\0') {
      return std::nullopt;
    }
    if (ch == '%') {
      if (i + 2 >= input.size()) {
        return std::nullopt;
      }
      const int hi = hex_nibble(input[i + 1]);
      const int lo = hex_nibble(input[i + 2]);
      if (hi < 0 || lo < 0) {
        return std::nullopt;
      }
      const unsigned char byte = static_cast<unsigned char>((hi << 4) | lo);
      if (byte == 0) {
        return std::nullopt;
      }
      out.push_back(char(byte));
      i += 2;
    }
    else {
      out.push_back(ch);
    }
  }
  if (!is_valid_utf8_no_nul(out)) {
    return std::nullopt;
  }
  return out;
}

}  // namespace

void capture_startup_pathext()
{
  (void)startup_pathext();
}

void set_pathext_for_test(const std::optional<std::string_view> pathext)
{
  const std::lock_guard lock(pathext_test_lock);
  if (pathext) {
    pathext_test_override = parse_pathext_list(*pathext);
  }
  else {
    pathext_test_override.reset();
  }
}

bool hidden_write_path(std::string_view path)
{
  while (!path.empty()) {
    const auto name = next_raw_component(path);
    if (is_hidden_component(name)) {
      return true;
    }
  }
  return false;
}

bool native_loader_suffix(const std::string_view name)
{
  std::string scratch;
  const std::string folded = fold_component(name, true, scratch);
  const auto dot = folded.rfind('.');
  if (dot == std::string::npos) {
    return false;
  }
  const std::string_view suffix = std::string_view(folded).substr(dot);
  constexpr std::string_view suffixes[] = {".so", ".pyd", ".dylib", ".dll"};
  return std::ranges::any_of(suffixes, [&](const auto ext) { return equals_folded(suffix, ext); });
}

bool windows_command_suffix(const std::string_view suffix)
{
  constexpr std::string_view commands[] = {".exe", ".com", ".cmd", ".bat", ".ps1"};
  if (std::ranges::any_of(commands, [&](const auto command) { return equals_folded(suffix, command); })) {
    return true;
  }
  {
    const std::lock_guard lock(pathext_test_lock);
    if (pathext_test_override) {
      return std::ranges::any_of(*pathext_test_override,
                                 [&](const std::string &ext) { return equals_folded(suffix, ext); });
    }
  }
  const auto &captured = startup_pathext();
  return std::ranges::any_of(captured,
                             [&](const std::string &ext) { return equals_folded(suffix, ext); });
}

bool protected_code_or_git_name(std::string_view name)
{
  name = next_raw_component(name);
  std::string scratch;
  const std::string folded = fold_component(name, true, scratch);
  if (folded.empty() || folded == "." || folded == "..") {
    return false;
  }
  if (is_git_dir_name(folded)) {
    return true;
  }
  if (std::ranges::any_of(git_hook_names, [&](const auto hook) { return equals_folded(folded, hook); })) {
    return true;
  }
  const auto dot = folded.rfind('.');
  if (dot == std::string::npos) {
    return false;
  }
  const std::string_view suffix = std::string_view(folded).substr(dot);
  constexpr std::string_view code[] = {
      ".py", ".pyc", ".pyw", ".pth", ".sh", ".command", ".app", ".psm1", ".psd1",
      ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msc", ".lnk", ".desktop", ".env",
      ".fish", ".zsh", ".nu", ".xsh", ".elv", ".el", ".elc", ".vim", ".lua",
      ".cjs", ".mjs", ".mel", ".jsx", ".cs", ".gd",
      /* The same list as write_roots_policy.CODE_SUFFIXES and _BUNDLE_SUFFIXES (the Python stand-in), so neither
       * side holds less than the other: Windows launchers and installers, shells, Java, AppleScript, property
       * lists a launcher reads, macro-enabled documents and macOS plug-in bundles. */
      ".msi", ".scr", ".hta", ".reg", ".inf", ".url", ".pif", ".jar", ".bash", ".csh", ".tcsh", ".ksh",
      ".plist", ".scpt", ".applescript", ".docm", ".dotm", ".xlsm", ".xltm", ".xlam", ".pptm", ".potm",
      ".ppam", ".ppsm", ".sldm", ".bundle", ".kext", ".plugin", ".prefpane", ".saver", ".qlgenerator",
      ".mdimporter", ".action", ".workflow", ".scptd",
  };
  return native_loader_suffix(folded) || windows_command_suffix(suffix) ||
         std::ranges::any_of(code, [&](const auto ext) { return equals_folded(suffix, ext); });
}

bool protected_write_name(std::string_view name)
{
  name = next_raw_component(name);
  if (is_hidden_component(name)) {
    return true; /* This holds all of .git, wherever it is in the tree. */
  }
  return protected_code_or_git_name(name);
}

std::string_view startup_leaf_key(const std::string_view path)
{
  const size_t cut = path.find_last_of(separators);
  std::string_view name = path.substr(cut == std::string_view::npos ? 0 : cut + 1);
  name = trim_win_ads(name);
#ifdef _WIN32
  if (name != "." && name != "..") {
    const size_t last = name.find_last_not_of(" .");
    if (last != std::string_view::npos) {
      name = name.substr(0, last + 1);
    }
  }
#endif
  return name;
}

/** Git and the package managers consume these paths by convention. No configuration lookup is needed. */
bool startup_name(std::string_view path)
{
  const size_t cut = path.find_last_of(separators);
  const std::string_view tail = path.substr(cut == std::string_view::npos ? 0 : cut + 1);
  std::string scratch;
  const std::string leaf = fold_component(tail, true, scratch);
  if (leaf.starts_with('.') &&
      (equals_folded(leaf, ".npmrc") || equals_folded(leaf, ".yarnrc") ||
       equals_folded(leaf, ".yarnrc.yml") || equals_folded(leaf, ".pnpmfile.cjs")))
  {
    return true;
  }
  while (!path.empty()) {
    const std::string name = fold_component(next_raw_component(path), true, scratch);
    if (!is_git_dir_name(name)) {
      continue;
    }
    std::string_view rest = path;
    const std::string entry = fold_component(next_raw_component(rest), true, scratch);
    if (entry.empty() || equals_folded(entry, "hooks") ||
        (rest.empty() && config_or_selector(entry)))
    {
      return true;
    }
    if (equals_folded(entry, "worktrees") && !fold_component(next_raw_component(rest), true, scratch).empty()) {
      const std::string file = fold_component(next_raw_component(rest), true, scratch);
      if (rest.empty() && (starts_with_folded(file, "config") || equals_folded(file, "commondir"))) {
        return true;
      }
    }
    if (equals_folded(entry, "modules") && !fold_component(next_raw_component(rest), true, scratch).empty()) {
      /* Absorbed submodules can have slash-separated names and contain more modules directories. */
      while (!rest.empty()) {
        const std::string part = fold_component(next_raw_component(rest), true, scratch);
        if (equals_folded(part, "hooks") || (rest.empty() && config_or_selector(part))) {
          return true;
        }
      }
    }
  }
  return false;
}

SqliteUriStatus parse_sqlite_file_uri(const std::string_view uri, std::string &r_path)
{
  if (uri.size() < 5 || !starts_with_folded(uri, "file:")) {
    return SqliteUriStatus::Invalid;
  }
  /* Guard against uri=False opening a literal filename with a protected suffix (e.g. "file:ok.txt?x=.py"). */
  if (protected_write_name(startup_leaf_key(uri))) {
    return SqliteUriStatus::ProtectedRawLeaf;
  }
  std::string_view rest = uri.substr(5);
  /* Strip #fragment first per RFC 3986 / sqlite3ParseUri. */
  if (const size_t hash = rest.find('#'); hash != std::string_view::npos) {
    rest = rest.substr(0, hash);
  }
  std::string_view query;
  if (const size_t q = rest.find('?'); q != std::string_view::npos) {
    query = rest.substr(q + 1);
    rest = rest.substr(0, q);
  }
  /* Decode and inspect every query parameter; reject vfs= case-insensitively after percent-decoding. */
  size_t qpos = 0;
  while (qpos < query.size()) {
    const size_t amp = query.find('&', qpos);
    const std::string_view param = query.substr(qpos, amp == std::string_view::npos ? amp : amp - qpos);
    qpos = (amp == std::string_view::npos) ? query.size() : amp + 1;
    if (param.empty()) {
      continue;
    }
    const size_t eq = param.find('=');
    const std::string_view raw_key = param.substr(0, eq);
    const auto decoded_key = percent_decode_strict(raw_key);
    if (!decoded_key) {
      return SqliteUriStatus::Invalid;
    }
    if (eq != std::string_view::npos) {
      const auto decoded_val = percent_decode_strict(param.substr(eq + 1));
      if (!decoded_val) {
        return SqliteUriStatus::Invalid;
      }
    }
    if (equals_folded(*decoded_key, "vfs")) {
      return SqliteUriStatus::Vfs;
    }
  }
  /* Authority: SQLite permits only empty authority or "localhost". */
  if (rest.starts_with("//")) {
    const size_t slash = rest.find('/', 2);
    if (slash == std::string_view::npos) {
      return SqliteUriStatus::Invalid;
    }
    const std::string_view authority = rest.substr(2, slash - 2);
    if (!authority.empty() && !equals_folded(authority, "localhost")) {
      return SqliteUriStatus::RemoteAuthority;
    }
    rest = rest.substr(slash);
  }
  const auto decoded_path = percent_decode_strict(rest);
  if (!decoded_path || decoded_path->empty()) {
    return SqliteUriStatus::Invalid;
  }
  std::string result = *decoded_path;
#ifdef _WIN32
  /* Match sqlite3ParseUri: strip leading '/' before Windows drive letter (file:///C:/dir/db). */
  if (result.size() >= 3 && result[0] == '/' &&
      std::isalpha(static_cast<unsigned char>(result[1])) && result[2] == ':')
  {
    result.erase(0, 1);
  }
#endif
  r_path = std::move(result);
  return SqliteUriStatus::Ok;
}

}  // namespace blender::angelo_guard
