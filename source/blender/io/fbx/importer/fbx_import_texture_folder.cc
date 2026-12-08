/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup fbx
 */

#include <algorithm>
#include <cinttypes>
#include <cstdio>
#include <cstdint>
#include <filesystem>
#include <iterator>
#include <optional>
#include <utility>

#ifdef WIN32
#  include <fcntl.h>
#  include <io.h>
#  include <windows.h>
#  include <winternl.h>
#else
#  include <fcntl.h>
#  include <sys/stat.h>
#  include <unistd.h>
#endif

#include "BKE_image.hh"
#include "BKE_packedFile.hh"

#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_string_utf8.hh"
#ifdef WIN32
#  include "BLI_winstuff.hh"
#endif

#include "DNA_image_types.h"

#include "MEM_guardedalloc.h"

#include "fbx_import_texture_folder.hh"

namespace blender::io::fbx {

namespace fs = std::filesystem;

static bool usable_component(std::string_view part)
{
  if (part.empty() || part == ".") {
    return true;
  }
  if (part == ".." || part.back() == ' ' || part.back() == '.') {
    return false;
  }
  std::string stem(part.substr(0, part.find('.')));
  while (!stem.empty() && stem.back() == ' ') {
    stem.pop_back();
  }
  for (char &c : stem) {
    if (c >= 'A' && c <= 'Z') {
      c += 'a' - 'A';
    }
  }
  if (STR_ELEM(stem.c_str(), "con", "prn", "aux", "nul", "conin$", "conout$", "clock$")) {
    return false;
  }
  if (stem.starts_with("com") || stem.starts_with("lpt")) {
    const std::string_view suffix = std::string_view(stem).substr(3);
    return !((suffix.size() == 1 && suffix[0] >= '0' && suffix[0] <= '9') ||
             suffix == "\xc2\xb9" || suffix == "\xc2\xb2" || suffix == "\xc2\xb3");
  }
  return true;
}

static std::string texture_path_text(std::string_view text, bool allow_foreign)
{
  if (text.empty() || text.size() >= FILE_MAX ||
      BLI_str_utf8_invalid_byte(text.data(), text.size()) != -1)
  {
    return {};
  }
  std::string local(text);
  std::ranges::replace(local, '\\', '/');
  if (local.find_first_of("<>\"|?*") != std::string::npos ||
      std::ranges::any_of(local, [](unsigned char c) { return c < 32 || c == 127; }))
  {
    return {};
  }
  const bool drive_absolute = local.size() >= 3 && local[1] == ':' && local[2] == '/' &&
                              ((local[0] >= 'A' && local[0] <= 'Z') ||
                               (local[0] >= 'a' && local[0] <= 'z'));
  const bool unc = local.starts_with("//");
  if (unc) {
    /* A UNC spelling is useful only as text, and server/share is the root of that spelling. */
    const std::string_view path(local);
    const size_t server_end = path.find('/', 2);
    if (!allow_foreign || server_end == path.npos || server_end == 2 ||
        path.substr(2, server_end - 2) == ".")
    {
      return {};
    }
    const size_t share_end = path.find('/', server_end + 1);
    if (share_end == path.npos || share_end == server_end + 1 ||
        path.substr(server_end + 1, share_end - server_end - 1) == ".")
    {
      return {};
    }
  }
  else if (text.front() == '\\') {
    return {};
  }
#ifdef WIN32
  if (!allow_foreign && local.front() == '/') {
    return {};
  }
#else
  if (!allow_foreign && drive_absolute) {
    return {};
  }
#endif
  const size_t first_component = (drive_absolute || unc) ? 2 : 0;
  if (local.find(':', first_component) != std::string::npos) {
    return {};
  }
  for (size_t pos = first_component; pos < local.size();) {
    const size_t slash = local.find('/', pos);
    if (!usable_component(std::string_view(local).substr(pos, slash - pos))) {
      return {};
    }
    if (slash == std::string::npos) {
      break;
    }
    pos = slash + 1;
  }
  return local;
}

static fs::path local_texture_path(std::string_view text)
{
  return fs::u8path(texture_path_text(text, false)).lexically_normal();
}

#ifdef WIN32
using FileHandle = HANDLE;
static const FileHandle invalid_handle = INVALID_HANDLE_VALUE;
static void close_handle(FileHandle handle)
{
  CloseHandle(handle);
}
#else
using FileHandle = int;
static constexpr FileHandle invalid_handle = -1;
static void close_handle(FileHandle handle)
{
  close(handle);
}
#endif

class ReadHandle {
  FileHandle handle_;

 public:
  explicit ReadHandle(FileHandle handle = invalid_handle) : handle_(handle) {}
  ReadHandle(ReadHandle &&other) noexcept : handle_(std::exchange(other.handle_, invalid_handle)) {}
  ReadHandle &operator=(ReadHandle &&other) noexcept
  {
    std::swap(handle_, other.handle_);
    return *this;
  }
  ~ReadHandle()
  {
    if (*this) {
      close_handle(handle_);
    }
  }
  explicit operator bool() const
  {
    return handle_ != invalid_handle;
  }
  FileHandle get() const
  {
    return handle_;
  }
  FileHandle release()
  {
    return std::exchange(handle_, invalid_handle);
  }
};

#ifdef WIN32
static constexpr DWORD share_all = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE;
static constexpr DWORD directory_access = FILE_TRAVERSE | FILE_READ_ATTRIBUTES | SYNCHRONIZE;

static bool ordinary_entry(FileHandle handle, bool directory)
{
  BY_HANDLE_FILE_INFORMATION info;
  return GetFileType(handle) == FILE_TYPE_DISK && GetFileInformationByHandle(handle, &info) &&
         !(info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) &&
         bool(info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) == directory &&
         (directory || info.nNumberOfLinks == 1);
}

static ReadHandle open_anchor(const fs::path &path)
{
  ReadHandle root(CreateFileW(path.c_str(),
                             directory_access,
                             share_all,
                             nullptr,
                             OPEN_EXISTING,
                             FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT,
                             nullptr));
  if (!root || !ordinary_entry(root.get(), true)) {
    return ReadHandle();
  }
  return root;
}

static ReadHandle open_child(FileHandle parent, const fs::path &name, bool directory)
{
  using NtOpenFileFn = LONG(NTAPI *)(
      HANDLE *, ACCESS_MASK, OBJECT_ATTRIBUTES *, IO_STATUS_BLOCK *, ULONG, ULONG);
  static const auto nt_open = reinterpret_cast<NtOpenFileFn>(
      GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "NtOpenFile"));
  if (!nt_open) {
    return ReadHandle();
  }

  /* A single name relative to the checked parent. Open the entry itself, including when the
   * filesystem implements it as a reparse point. Inspect it before using the handle. */
  constexpr ULONG case_insensitive = 0x40, dont_reparse = 0x1000;
  constexpr ULONG directory_file = 0x1, synchronous = 0x20, non_directory_file = 0x40;
  constexpr ULONG open_reparse_point = 0x00200000;
  const auto length = USHORT(name.native().size() * sizeof(wchar_t));
  UNICODE_STRING text = {length, length, const_cast<wchar_t *>(name.c_str())};
  OBJECT_ATTRIBUTES attributes = {
      sizeof(OBJECT_ATTRIBUTES), parent, &text, case_insensitive | dont_reparse, nullptr, nullptr};
  IO_STATUS_BLOCK status;
  HANDLE raw;
  const ACCESS_MASK access = directory ? directory_access : FILE_GENERIC_READ;
  const ULONG options = synchronous | open_reparse_point |
                        (directory ? directory_file : non_directory_file);
  LONG result = nt_open(&raw, access, &attributes, &status, share_all, options);
  if (result == LONG(0xc000000d)) { /* STATUS_INVALID_PARAMETER on systems without OBJ_DONT_REPARSE. */
    /* FILE_OPEN_REPARSE_POINT still applies to the only component. */
    attributes.Attributes = case_insensitive;
    result = nt_open(&raw, access, &attributes, &status, share_all, options);
  }
  if (result < 0) {
    return ReadHandle();
  }
  ReadHandle child(raw);
  if (!ordinary_entry(child.get(), directory)) {
    return ReadHandle();
  }
  return child;
}

static FILE *open_stream(ReadHandle file)
{
  const int fd = _open_osfhandle(reinterpret_cast<intptr_t>(file.get()),
                                 _O_RDONLY | _O_BINARY | _O_NOINHERIT);
  if (fd < 0) {
    return nullptr;
  }
  file.release(); /* The CRT descriptor owns the handle now. */
  FILE *stream = _fdopen(fd, "rb");
  if (!stream) {
    _close(fd);
  }
  return stream;
}
#else
#  ifndef __APPLE__ /* macOS opens the whole root in one lookup (TextureFolder). */
static ReadHandle open_anchor(const fs::path &path)
{
  return ReadHandle(open(path.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
}
#  endif

static ReadHandle open_child(FileHandle parent, const fs::path &name, bool directory)
{
  const int flags = O_RDONLY | O_NOFOLLOW | O_CLOEXEC |
                    (directory ? O_DIRECTORY : O_NONBLOCK | O_NOCTTY);
  return ReadHandle(openat(parent, name.c_str(), flags));
}

static FILE *open_stream(ReadHandle file)
{
  FILE *stream = fdopen(file.get(), "rb");
  if (stream) {
    file.release();
  }
  return stream;
}

static std::optional<uint64_t> mount_identity(FileHandle fd)
{
#  ifdef __linux__
  /* A Linux bind mount can share the root's device. Ask about the held descriptor, so a
   * change to the mount table or the spelling of the path cannot affect the comparison. */
#    if defined(STATX_MNT_ID) && defined(AT_EMPTY_PATH)
  struct statx info;
  if (statx(fd, "", AT_EMPTY_PATH, STATX_MNT_ID, &info) == 0 && (info.stx_mask & STATX_MNT_ID)) {
    return info.stx_mnt_id;
  }
#    endif
  char path[64];
  std::snprintf(path, sizeof(path), "/proc/self/fdinfo/%d", fd);
  ReadHandle metadata(open(path, O_RDONLY | O_CLOEXEC));
  if (metadata) {
    std::unique_ptr<FILE, decltype(&fclose)> stream(open_stream(std::move(metadata)), fclose);
    char line[128];
    uint64_t id;
    while (stream && std::fgets(line, sizeof(line), stream.get())) {
      if (std::sscanf(line, "mnt_id: %" SCNu64, &id) == 1) {
        return id;
      }
    }
  }
#  else
  struct stat info;
  if (fstat(fd, &info) == 0) {
    return uint64_t(info.st_dev);
  }
#  endif
  return std::nullopt;
}
#endif

struct TextureFolder::Root {
  fs::path basedir;
  fs::path path;
  ReadHandle directory;
  std::optional<uint64_t> mount;

  ReadHandle open_entry(FileHandle parent, const fs::path &name, bool is_directory) const
  {
    ReadHandle entry = open_child(parent, name, is_directory);
#ifndef WIN32
    if (entry && mount_identity(entry.get()) != mount) {
      return ReadHandle();
    }
#endif
    return entry;
  }

  Image *load(Main *bmain, const fs::path &candidate) const;
};

static fs::path absolute_local_path(const fs::path &path)
{
  if (path.empty()) {
    return {};
  }
  std::error_code error;
  fs::path absolute = fs::absolute(path, error).lexically_normal();
  if (error) {
    return {};
  }
  if (absolute.has_relative_path() && !absolute.has_filename()) {
    absolute = absolute.parent_path();
  }
  return absolute;
}

/** Angelo: the identity of an opened file or folder (a duplicate of a Windows handle is wrapped in a
 * descriptor of its own, so the held handle stays open). */
static std::optional<FileIdentity> handle_identity(FileHandle handle)
{
  FileIdentity identity;
#ifdef WIN32
  HANDLE duplicate = nullptr;
  if (!DuplicateHandle(GetCurrentProcess(),
                       handle,
                       GetCurrentProcess(),
                       &duplicate,
                       0,
                       FALSE,
                       DUPLICATE_SAME_ACCESS))
  {
    return std::nullopt;
  }
  const int descriptor = _open_osfhandle(intptr_t(duplicate), _O_RDONLY);
  if (descriptor == -1) {
    CloseHandle(duplicate);
    return std::nullopt;
  }
  const bool found = BLI_file_identity_descriptor(descriptor, &identity);
  _close(descriptor);
#else
  const bool found = BLI_file_identity_descriptor(handle, &identity);
#endif
  if (!found || (identity.index_low == 0 && identity.index_high == 0)) {
    return std::nullopt;
  }
  return identity;
}

/** Angelo: "device:low:high" (decimal), as the engine link writes it; nothing when malformed. */
static std::optional<FileIdentity> parse_identity(std::string_view text)
{
  unsigned long long device = 0, low = 0, high = 0;
  char tail = 0;
  const std::string owned(text);
  if (std::sscanf(owned.c_str(), "%llu:%llu:%llu%c", &device, &low, &high, &tail) != 3) {
    return std::nullopt;
  }
  FileIdentity identity;
  identity.device = device;
  identity.index_low = low;
  identity.index_high = high;
  return identity;
}

TextureFolder::TextureFolder(std::string_view basedir,
                             std::string_view root,
                             std::string_view expected_identity)
    : refused_(!expected_identity.empty()) /* Until the root is held and is the folder expected. */
{
  /* Descriptor-relative reads cannot consult the confinement's pathname gate. FOLDER disk
   * textures are available to the import host, outside a confined script. */
  const BLI_FileGate *gate = BLI_fileops_gate_get();
  if (gate && gate->confined && gate->confined()) {
    return;
  }
  fs::path directory = absolute_local_path(local_texture_path(basedir.empty() ? "." : basedir));
  fs::path root_path = root.empty() ? directory : absolute_local_path(local_texture_path(root));
  if (directory.empty() || root_path.empty()) {
    return;
  }
#ifdef __APPLE__
  /* One lookup that refuses a symbolic link in any component (macOS 11 and later): the walk's
   * guarantee without opening each ancestor for reading, which the Fab converter's sandbox denies
   * (it may only look them up), so the walk left every FOLDER texture out there. */
  ReadHandle held(open(root_path.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW_ANY | O_CLOEXEC));
#else
  ReadHandle held = open_anchor(root_path.root_path());
  for (const fs::path &part : root_path.relative_path()) {
    if (!held) {
      return;
    }
    held = open_child(held.get(), part, true);
  }
#endif
  if (!held) {
    return;
  }
  if (!expected_identity.empty()) {
    /* Angelo: the folder a check found, never another a rename put at its path since. */
    const std::optional<FileIdentity> expected = parse_identity(expected_identity);
    const std::optional<FileIdentity> found = handle_identity(held.get());
    if (!expected || !found || (expected->index_low == 0 && expected->index_high == 0) ||
        !BLI_file_identity_same_file(*found, *expected))
    {
      return;
    }
  }
  std::optional<uint64_t> mount;
#ifndef WIN32
  mount = mount_identity(held.get());
  if (!mount) {
    return;
  }
#endif
  root_ = std::make_unique<Root>(
      Root{std::move(directory), std::move(root_path), std::move(held), mount});
  refused_ = false;
}

TextureFolder::~TextureFolder() = default;

Image *TextureFolder::Root::load(Main *bmain, const fs::path &candidate) const
{
  auto [root_end, part] = std::mismatch(path.begin(), path.end(), candidate.begin(), candidate.end());
  if (root_end != path.end() || part == candidate.end() || !candidate.has_filename()) {
    return nullptr;
  }

  ReadHandle child;
  FileHandle folder = directory.get();
  /* libc++ tags `fs::path::iterator` as an input iterator, so `std::prev` on it does not compile
   * (Xcode 27.2): the folders before the leaf are counted forward instead. */
  for (auto rest = std::distance(part, candidate.end()); rest > 1; rest--, ++part) {
    child = open_entry(folder, *part, true);
    if (!child) {
      return nullptr;
    }
    folder = child.get();
  }
  const auto leaf = part;
  ReadHandle file = open_entry(folder, *leaf, false);
  if (!file) {
    return nullptr;
  }
  std::unique_ptr<FILE, decltype(&fclose)> stream(open_stream(std::move(file)), fclose);
  BLI_stat_t info;
  if (!stream || BLI_fstat(fileno(stream.get()), &info) != 0 || !S_ISREG(info.st_mode) ||
      info.st_nlink != 1 || info.st_size <= 0 || info.st_size > PACKED_FILE_MAX_SIZE)
  {
    return nullptr;
  }
  const size_t size = size_t(info.st_size);
  std::unique_ptr<char, decltype(&MEM_delete<char>)> data(
      MEM_new_array_uninitialized<char>(size, __func__), MEM_delete<char>);
  if (fread(data.get(), 1, size, stream.get()) != size || fgetc(stream.get()) != EOF ||
      ferror(stream.get()))
  {
    return nullptr;
  }

  const auto utf8 = leaf->u8string();
  const std::string name(utf8.begin(), utf8.end());
  const float color[4] = {};
  Image *image = BKE_image_add_generated(
      bmain, 1, 1, name.c_str(), 32, false, IMA_GENTYPE_BLANK, color, false, false, false);
  BKE_image_free_buffers(image);
  BKE_image_packfiles_from_mem(nullptr, image, data.release(), size);
  image->source = IMA_SRC_FILE;
  image->type = IMA_TYPE_IMAGE;
  return image;
}

Image *TextureFolder::load(Main *bmain, std::string_view reference, bool search_suffixes) const
{
  if (!root_) {
    return nullptr;
  }
  const fs::path path = local_texture_path(reference);
  if (path.empty()) {
    const std::string foreign = texture_path_text(reference, true);
    const size_t slash = foreign.rfind('/');
    if (slash == std::string::npos) {
      return nullptr;
    }
    const std::string_view name = std::string_view(foreign).substr(slash + 1);
    if (name.empty() || name == ".") {
      return nullptr;
    }
    return root_->load(bmain, root_->basedir / fs::u8path(name));
  }
  if (!path.has_filename()) {
    return nullptr;
  }
  if (Image *image = root_->load(bmain, root_->basedir / path)) {
    return image;
  }
  if (search_suffixes && path.is_absolute()) {
    /* An author path may also name an ordinary file beside the FBX by its trailing components. */
    const fs::path relative = path.relative_path();
    fs::path suffix;
    for (auto part = relative.end(); part != relative.begin();) {
      --part;
      suffix = suffix.empty() ? *part : *part / suffix;
      if (Image *image = root_->load(bmain, root_->basedir / suffix)) {
        return image;
      }
    }
  }
  return nullptr;
}

}  // namespace blender::io::fbx
