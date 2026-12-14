/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** Same native write fixture on R2 and on builds with Git startup policy. */

#include "testing/testing.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "BLI_fileops.hh"
#include "BLI_tempfile.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_paths.hh"

#if __has_include("bpy_angelo_guard_confine_git_policy.hh")
#  define WITH_GIT_STARTUP_FIXTURE
#  include "bpy_angelo_guard_confine_startup.hh"
#endif
#if __has_include("bpy_angelo_guard_confine_git_watch.hh")
#  define WITH_WRITE_INTENT_FIXTURE
#endif
#if __has_include("bpy_angelo_guard_confine_write_roots.hh")
#  define WITH_WRITE_ROOTS_FIXTURE
#  include "bpy_angelo_guard_confine_write_roots.hh"
#endif

#ifdef _WIN32
#  include <process.h>
#  include <windows.h>
#  include <winioctl.h>
#else
#  include <unistd.h>
#endif

namespace blender::angelo_guard::tests {
namespace {

namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;

/* Keep this fixture self-contained when copied into the R2 source tree. */
std::string timing_directory_name()
{
  static std::atomic<uint64_t> count{0};
#ifdef _WIN32
  const auto process = _getpid();
#else
  const auto process = getpid();
#endif
  return "angelo-startup-cost-" + std::to_string(process) + "-" + std::to_string(++count) + "-" +
         std::to_string(Clock::now().time_since_epoch().count());
}

std::string name_of(const fs::path &path)
{
  const auto utf8 = path.generic_u8string();
  return {utf8.begin(), utf8.end()};
}

void sample_file(const fs::path &name, const std::string_view text)
{
  std::ofstream output(name, std::ios::binary);
  output << text;
  ASSERT_TRUE(output);
}

struct InstalledFileGate {
  BLI_FileGate file{};
  InstalledFileGate()
  {
#ifdef WITH_WRITE_INTENT_FIXTURE
    file.path_refused = BPY_angelo_guard_path_refused;
#else
    file.refused = BPY_angelo_guard_path_refused;
#endif
    file.confined = BPY_angelo_guard_thread_confined;
    BLI_fileops_gate_set(&file);
  }
  ~InstalledFileGate()
  {
    BLI_fileops_gate_set(nullptr);
  }
};

bool rename_allowed(Folders &gate, const std::string &from, const std::string &to)
{
#ifdef WITH_WRITE_INTENT_FIXTURE
  WriteIntent intent = WriteIntent::Unknown;
  return gate.move_refusal(from, -1, to, -1, &intent) == nullptr && gate.judge(from, true) == Refusal::None &&
         gate.judge(to, true, -1, false, Change::Moved, PathUse::Script, intent) == Refusal::None;
#elif defined(WITH_GIT_STARTUP_FIXTURE)
  return gate.move_refusal(from, -1, to) == nullptr && gate.judge(from, true) == Refusal::None &&
         gate.judge(to, true, -1, false, Change::Moved) == Refusal::None;
#else
  return gate.move_refusal(from) == nullptr && gate.judge(from, true) == Refusal::None &&
         gate.judge(to, true, -1, false, Change::Metadata) == Refusal::None;
#endif
}

#ifdef _WIN32
/** A junction (mount point) at the empty folder `at` to `nt_target` (`\??\C:\x` or `\??\Volume{G}\x`). */
bool junction(const std::wstring &at, const std::wstring &nt_target)
{
  if (!CreateDirectoryW(at.c_str(), nullptr)) {
    return false;
  }
  HANDLE handle = CreateFileW(at.c_str(), GENERIC_WRITE, 0, nullptr, OPEN_EXISTING,
                              FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
  if (handle == INVALID_HANDLE_VALUE) {
    return false;
  }
  const size_t names = (nt_target.size() + 1 + 1) * sizeof(wchar_t); /* Substitute, NUL, empty print name, NUL. */
  std::vector<unsigned char> data(8 + 8 + names, 0);
  auto put16 = [&](size_t at_byte, size_t value) {
    data[at_byte] = uint8_t(value);
    data[at_byte + 1] = uint8_t(value >> 8);
  };
  put16(0, IO_REPARSE_TAG_MOUNT_POINT & 0xFFFF);
  put16(2, IO_REPARSE_TAG_MOUNT_POINT >> 16);
  put16(4, data.size() - 8);
  put16(8, 0);                                      /* SubstituteNameOffset */
  put16(10, nt_target.size() * sizeof(wchar_t));    /* SubstituteNameLength */
  put16(12, (nt_target.size() + 1) * sizeof(wchar_t)); /* PrintNameOffset */
  put16(14, 0);                                     /* PrintNameLength */
  for (size_t i = 0; i < nt_target.size(); i++) {
    put16(16 + i * 2, nt_target[i]);
  }
  DWORD returned = 0;
  const bool made = DeviceIoControl(handle, FSCTL_SET_REPARSE_POINT, data.data(), DWORD(data.size()), nullptr, 0,
                                    &returned, nullptr) != 0;
  CloseHandle(handle);
  return made;
}


#endif

class ConfinementStartupTiming : public testing::Test {
 protected:
  fs::path root_, own_, external_, linked_;
  std::vector<std::string> owners_;
#ifdef WITH_WRITE_ROOTS_FIXTURE
  std::optional<WritePinScope> scope_;
#endif

  void SetUp() override
  {
    char temp[1024];
    BLI_temp_directory_path_get(temp, sizeof(temp));
    const char *visible = std::getenv("ANGELO_WRITE_TEST_DIR");
    root_ = fs::u8path(visible ? visible : temp) / timing_directory_name();
    ASSERT_TRUE(fs::create_directory(root_));
    root_ = fs::canonical(root_);
    external_ = root_ / "output";
    own_ = root_ / "linked worktree";
    linked_ = root_ / "checkout";
    const auto gitdir = linked_ / ".git/worktrees/art";
    ASSERT_TRUE(fs::create_directories(gitdir));
    ASSERT_TRUE(fs::create_directory(own_));
    ASSERT_TRUE(fs::create_directory(external_));
    ASSERT_TRUE(fs::create_directory(root_ / "home"));
    sample_file(own_ / ".git", "gitdir: " + name_of(gitdir) + "\n");
    sample_file(gitdir / "commondir", "../..\n");
    sample_file(root_ / "home/.gitconfig", "[include]\npath = shared.inc\n");
    sample_file(root_ / "home/shared.inc", "[core]\nhooksPath = .project-hooks\n");
    owners_ = {name_of(own_), name_of(linked_)};
    for (int number = 0; number < 5; number++) {
      const auto other = root_ / ("studio-" + std::to_string(number));
      ASSERT_TRUE(fs::create_directories(other / ".git"));
      owners_.push_back(name_of(other));
      sample_file(other / ".git/config", "[include]\npath = " +
                      name_of(root_ / ("project-" + std::to_string(number) + ".inc")) + "\n");
    }
    sample_file(fs::u8path(owners_[2]) / ".git/config", "[core]\nhooksPath = .husky/_\n");
#ifdef WITH_WRITE_ROOTS_FIXTURE
    const std::string directory = name_of(root_);
    const auto id = folder_identity(directory);
    ASSERT_TRUE(id);
    publish_write_roots("startup-timing", {{WriteRootKind::Workspace, directory, true, id}});
    scope_.emplace(pin_write_roots("startup-timing/write"));
#endif
    changes_reset();
  }

  void TearDown() override
  {
#ifdef WITH_WRITE_ROOTS_FIXTURE
    scope_.reset();
    publish_write_roots("startup-timing", {});
#endif
    fs::remove_all(root_);
    changes_reset();
  }

  void configure(Folders &gate, size_t owners)
  {
#ifdef WITH_GIT_STARTUP_FIXTURE
    gate.configure_git_startup({name_of(root_ / "home/.gitconfig"), name_of(root_ / "home/missing.gitconfig")},
                               name_of(root_ / "home"), {});
    gate.register_git_roots(std::vector<std::string>(owners_.begin(), owners_.begin() + owners));
#else
    (void)gate;
    (void)owners;
#endif
  }

  void report(const std::string &label, std::vector<int64_t> samples)
  {
    std::sort(samples.begin(), samples.end());
    const int64_t median = samples[samples.size() / 2];
    const int64_t p95 = samples[(samples.size() * 95 + 99) / 100 - 1];
    RecordProperty(label + "_median_ns", std::to_string(median));
    RecordProperty(label + "_p95_ns", std::to_string(p95));
    std::printf("%s: %lld / %lld ns (median / p95)\n",
                label.c_str(), static_cast<long long>(median), static_cast<long long>(p95));
  }

  void sample(Folders &gate, const fs::path &dir, const std::string &label, const std::string_view operation)
  {
    const auto file = dir / "frame";
    const auto temporary = dir / "frame.tmp";
    sample_file(file, "fixture");
    const std::string path = name_of(file);
    const std::string from = name_of(temporary);
    std::vector<int64_t> elapsed;
    for (int number = 0; number < 260; number++) {
      if (operation == "create") {
        ASSERT_TRUE(fs::remove(file));
      }
      if (operation == "rename") {
        sample_file(temporary, "fixture");
      }
      const auto start = Clock::now();
      const bool allowed = operation == "rename" ? rename_allowed(gate, from, path) :
                                                   gate.judge(path, true) == Refusal::None;
      const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
      ASSERT_TRUE(allowed);
      if (operation == "rename") {
        fs::rename(temporary, file);
      }
      else {
        sample_file(file, "written");
      }
      if (number >= 4) {
        elapsed.push_back(ns);
      }
    }
    report(label + "_" + std::string(operation), std::move(elapsed));
  }

  void workload(const fs::path &inside, const fs::path &outside, const std::string &kind)
  {
    for (const size_t owners : {size_t(0), size_t(1), owners_.size()}) {
#ifdef WITH_WRITE_ROOTS_FIXTURE
      Folders gate(true);
#else
      Folders gate;
#endif
      configure(gate, owners);
      const std::string tag = kind + "_" + std::to_string(owners);
      for (const std::string_view operation : {"create", "write", "rename"}) {
        sample(gate, outside, tag + "_outside", operation);
        sample(gate, inside, tag + "_inside", operation);
      }
    }
  }
};

TEST_F(ConfinementStartupTiming, plain_and_linked)
{
  workload(own_, external_, "linked");
  workload(linked_, external_, "plain");
}

TEST_F(ConfinementStartupTiming, unconfined_file_write)
{
#ifdef WITH_WRITE_ROOTS_FIXTURE
  scope_.reset();
#endif
  ASSERT_EQ(BLI_fileops_gate_get(), nullptr);
  InstalledFileGate gate;
  const std::string target = name_of(external_ / "frame");
  std::vector<int64_t> elapsed;
  for (int number = 0; number < 260; number++) {
    const auto start = Clock::now();
    FILE *file = BLI_fopen(target.c_str(), "wb");
    ASSERT_NE(file, nullptr);
    const int written = std::fputc('x', file);
    const int closed = std::fclose(file);
    const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
    ASSERT_NE(written, EOF);
    ASSERT_EQ(closed, 0);
    if (number >= 4) {
      elapsed.push_back(ns);
    }
  }
  EXPECT_EQ(fs::file_size(external_ / "frame"), 1u);
  report("unconfined_file_write", std::move(elapsed));
}

#ifndef _WIN32
TEST_F(ConfinementStartupTiming, recursive_copy)
{
  const auto source = root_ / "textures";
  const std::string pixels(4096, 'p');
  for (int folder = 0; folder < 12; folder++) {
    const auto tile = source / std::to_string(folder);
    ASSERT_TRUE(fs::create_directories(tile));
    for (int file = 0; file < 24; file++) {
      sample_file(tile / (std::to_string(file) + ".bin"), pixels);
    }
  }
  ASSERT_EQ(BLI_fileops_gate_get(), nullptr);
  InstalledFileGate gate;
  const std::string from = name_of(source);
  std::vector<int64_t> elapsed;
  for (int attempt = 0; attempt < 36; attempt++) {
    const auto destination = root_ / "copy";
    const std::string to = name_of(destination);
    const auto start = Clock::now();
    const int status = BLI_copy(from.c_str(), to.c_str());
    const auto time = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
    ASSERT_EQ(status, 0);
    ASSERT_EQ(fs::file_size(destination / "11" / "23.bin"), pixels.size());
    fs::remove_all(destination);
    if (attempt >= 4) {
      elapsed.push_back(time);
    }
  }
  report("recursive_copy", std::move(elapsed));
}
#endif

#ifdef _WIN32
TEST_F(ConfinementStartupTiming, windows_junctions)
{
  const auto inside = root_ / "inside-junction";
  const auto outside = root_ / "outside-junction";
  ASSERT_TRUE(junction(inside.wstring(), L"\\??\\" + own_.wstring()));
  ASSERT_TRUE(junction(outside.wstring(), L"\\??\\" + external_.wstring()));
  workload(inside, outside, "junction");
}
#endif

#ifdef WITH_GIT_STARTUP_FIXTURE
TEST_F(ConfinementStartupTiming, registration)
{
  const auto commands = root_ / "commands";
  ASSERT_TRUE(fs::create_directory(commands));
  for (int index = 0; index < 128; index++) {
    sample_file(commands / std::to_string(index), "fixture");
  }
  Folders gate;
  const auto once = [&](const std::string &label) {
    const auto start = Clock::now();
    StartupRegistration registration;
    registration.add(gate.os_startup_roots, name_of(commands), true);
    registration.add(gate.os_startup_roots, name_of(commands / "."), true);
    const auto alias_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
    const auto git_start = Clock::now();
    configure(gate, owners_.size());
    const auto git_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - git_start).count();
    ASSERT_EQ(registration.walk_stats().size(), 1u);
    EXPECT_EQ(registration.walk_stats().front().entries, 128u);
    RecordProperty(label + "_aliases_ns", std::to_string(alias_ns));
    RecordProperty(label + "_git_ns", std::to_string(git_ns));
  };
  once("first");
  once("repeat");
}
#endif

}  // namespace
}  // namespace blender::angelo_guard::tests
