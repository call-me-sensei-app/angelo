/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <array>
#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <optional>
#include <string>
#include <system_error>
#include <thread>
#include <vector>

#include "testing/testing.h"

#include "BLI_tempfile.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_changes.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_writable_intern.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

#include "DNA_ID.h"

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>
#endif

namespace blender::angelo_guard::tests {
namespace {

namespace fs = std::filesystem;

std::string path_of(const fs::path &path)
{
  const auto utf8 = path.u8string();
  return std::string(utf8.begin(), utf8.end());
}

class ConfinementWriteRoots : public testing::Test {
 protected:
  fs::path root_;
  Folders folders_{true};

  void SetUp() override
  {
    char temporary[1024];
    BLI_temp_directory_path_get(temporary, sizeof(temporary));
    static std::atomic<uint64_t> count{0};
    const auto now = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto directory = fs::u8path(temporary); /* Below AppData on Windows (hidden): MUST-1. */
    root_ = directory / ("angelo-write-policy-" + std::to_string(now) + "-" + std::to_string(++count));
    ASSERT_TRUE(fs::create_directory(root_));
    root_ = fs::canonical(root_);
    changes_reset();
  }

  void TearDown() override
  {
    set_write_root_live_verifier_for_test(nullptr);
    publish_write_roots("", {});
    publish_write_roots("layout", {});
    publish_write_roots("other", {});
    publish_write_vouches({});
    fs::remove_all(root_);
    changes_reset();
  }

  WriteRootRequest root(const WriteRootKind kind, const fs::path &path, const bool recursive = true)
  {
    const auto spelling = path_of(path);
    return {kind, spelling, recursive, folder_identity(spelling)};
  }

  bool write(const fs::path &path,
             const WriteIntent mode = WriteIntent::NonExecutable,
             const PathUse use = PathUse::Script,
             const std::string *property = nullptr)
  {
    WritePathInfo info;
    ResolveTrace trace;
    trace.write_info = &info;
    const auto resolved = resolve(path_of(path), -1, &trace, true);
    if (!resolved) {
      ADD_FAILURE() << path;
      return false;
    }
    std::optional<Identity> entry;
    std::vector<Identity> chain;
    if (trace.resolved_ancestors) {
      entry = trace.resolved_ancestors->entry;
      chain = trace.resolved_ancestors->chain;
    }
    else {
      chain = ancestors(*resolved, &entry, nullptr, &trace.parent, &info);
    }
    return write_allowed(*resolved, mode, Change::Content, use, trace, chain, entry.has_value(), property);
  }
};

TEST_F(ConfinementWriteRoots, seven_folder_kinds_allow_work_and_exclude_siblings)
{
  constexpr std::array kinds{WriteRootKind::Workspace,
                             WriteRootKind::Document,
                             WriteRootKind::Grant,
                             WriteRootKind::Temp,
                             WriteRootKind::Named,
                             WriteRootKind::Derived,
                             WriteRootKind::Library};
  std::vector<WriteRootRequest> roots;
  for (size_t i = 0; i < kinds.size(); i++) {
    const fs::path dir = root_ / std::to_string(i);
    ASSERT_TRUE(fs::create_directory(dir));
    const bool recursive = kinds[i] != WriteRootKind::Named && kinds[i] != WriteRootKind::Derived;
    roots.push_back(root(kinds[i], dir, recursive));
  }
  const auto version = publish_write_roots("layout", roots);
  const WritePinScope scope(pin_write_roots("layout/call"));
  EXPECT_EQ(write_roots_for_current_run()->version, version);
  for (const WriteRootRequest &entry : roots) {
    EXPECT_TRUE(write(fs::u8path(entry.path) / "out.png")) << entry.path;
    EXPECT_EQ(write(fs::u8path(entry.path) / "new" / "out.png"), entry.recursive) << entry.path;
  }
  EXPECT_FALSE(write(root_ / "out.png"));
}

TEST_F(ConfinementWriteRoots, replaced_or_relocated_directory_cannot_reuse_a_root)
{
  const auto work = root_ / "work";
  const auto relocated = root_ / "relocated";
  ASSERT_TRUE(fs::create_directory(work));
  const auto request = root(WriteRootKind::Grant, work);
  publish_write_roots("layout", {request});
  const WritePinScope scope(pin_write_roots("layout/replace"));
  EXPECT_TRUE(write(work / "out.glb"));
  fs::rename(work, relocated);
  ASSERT_TRUE(fs::create_directory(work));
  fs::rename(relocated, work / "former");
  EXPECT_FALSE(write(work / "out.glb"));
  EXPECT_FALSE(write(work / "former" / "out.glb"));
  publish_write_roots("layout", {request});
  const WritePinScope after(pin_write_roots("layout/recheck"));
  EXPECT_FALSE(write(work / "out.glb"));
}

TEST_F(ConfinementWriteRoots, home_user_folders_and_config_bases_are_nonrecursive)
{
  const auto home = root_ / "home";
  const auto documents = home / "redirected documents";
  const auto config = home / "settings";
  for (const auto &path : {documents, config}) {
    ASSERT_TRUE(fs::create_directories(path / "child"));
  }
  const std::vector<WriteBase> bases{{key(path_of(home)), false},
                                    {key(path_of(documents)), false},
                                    {key(path_of(config)), true}};
  publish_write_roots("layout",
                      {root(WriteRootKind::Document, home),
                       root(WriteRootKind::Named, documents),
                       root(WriteRootKind::Grant, config)},
                      bases);
  const WritePinScope scope(pin_write_roots("layout/bases"));
  EXPECT_FALSE(classify_write_base(path_of(root_), bases).recursive);
  EXPECT_TRUE(classify_write_base(path_of(config), bases).config);
  for (const auto &path : {home, documents}) {
    EXPECT_TRUE(write(path / "out.png"));
    EXPECT_FALSE(write(path / "child" / "out.png"));
  }
  /* OP1-10: Config/program bases are refused at admission (never admitted even non-recursively). */
  EXPECT_FALSE(write(config / "out.png"));
  EXPECT_FALSE(write(config / "child" / "out.png"));
}

TEST_F(ConfinementWriteRoots, hidden_folders_are_never_roots)
{
  const auto hidden = root_ / ".settings" / "work";
  const auto visible = root_ / "work";
  ASSERT_TRUE(fs::create_directories(hidden));
  ASSERT_TRUE(fs::create_directory(visible));
  publish_write_roots("layout", {root(WriteRootKind::Grant, hidden),
                                 root(WriteRootKind::Grant, visible)});
  const WritePinScope scope(pin_write_roots("layout/hidden-root"));
  EXPECT_FALSE(write(hidden / "frame.png"));
  EXPECT_TRUE(write(visible / "frame.png"));
}

/* Angelo's own roots live where Angelo puts them: Linux keeps the chat workspace below ~/.config, macOS below
 * ~/Library (a config base). They stay recursive there, while a grant at the same places is never a root and the
 * inner rules still hold below every root. */
TEST_F(ConfinementWriteRoots, own_roots_below_hidden_or_config_folders_stay_recursive)
{
  const auto hidden_parent = root_ / ".config" / "angelo" / "workspace";
  const auto config_base = root_ / "Library";
  const auto config_workspace = config_base / "Application Support" / "Angelo" / "workspace";
  for (const auto &path : {hidden_parent, config_workspace}) {
    ASSERT_TRUE(fs::create_directories(path / "renders"));
  }
  const std::vector<WriteBase> bases{{key(path_of(config_base)), true}};
  publish_write_roots("layout",
                      {root(WriteRootKind::Workspace, hidden_parent),
                       root(WriteRootKind::Temp, config_workspace),
                       root(WriteRootKind::Grant, root_ / ".config")},
                      bases);
  const WritePinScope scope(pin_write_roots("layout/own"));
  for (const auto &path : {hidden_parent, config_workspace}) {
    EXPECT_TRUE(write(path / "out.png")) << path;
    EXPECT_TRUE(write(path / "renders" / "frame_0001.png")) << path;
    EXPECT_FALSE(write(path / ".hidden" / "frame.png")) << path;
    EXPECT_FALSE(write(path / "renders" / "tool.py")) << path;
  }
  EXPECT_FALSE(write(root_ / ".config" / "autostart.desktop"));
  EXPECT_FALSE(write(root_ / ".config" / "angelo" / "settings.json"));
}

/* S1 review MUST-3: the person renders or bakes to an output path an agent set, so the writer judges it, but no
 * confined run is behind the job. Any chat's work folders (and the shared ones) take it; elsewhere stays refused. */
TEST_F(ConfinementWriteRoots, the_persons_writer_reaches_every_chats_work_folders)
{
  const auto first = root_ / "first chat";
  const auto second = root_ / "second chat";
  const auto elsewhere = root_ / "elsewhere";
  for (const auto &path : {first, second, elsewhere}) {
    ASSERT_TRUE(fs::create_directory(path));
  }
  publish_write_roots("layout", {root(WriteRootKind::Document, first)});
  publish_write_roots("other", {root(WriteRootKind::Workspace, second)});
  EXPECT_FALSE(write(first / "frame.png")); /* No run, not the person's writer: the shared roots only. */
  {
    const PersonWriterScope person(true);
    const auto latest = [] {
      const auto refusals = write_refusals();
      return refusals.empty() ? uint64_t(0) : refusals.back().serial;
    };
    const uint64_t before = latest();
    EXPECT_TRUE(write(first / "renders" / "frame_0001.png"));
    EXPECT_TRUE(write(second / "frame.png"));
    EXPECT_FALSE(write(elsewhere / "frame.png"));
    EXPECT_FALSE(write(first / "tool.py"));
    /* The person's own refusal is its job's to report: no agent card, no grant for a chat (r2 SHOULD-1). */
    EXPECT_EQ(latest(), before);
  }
  {
    const PersonWriterScope inactive(false);
    EXPECT_FALSE(write(second / "frame.png"));
  }
  const WritePinScope run(pin_write_roots("layout/call"));
  const PersonWriterScope person(true);
  EXPECT_FALSE(write(second / "frame.png")); /* A run's own pin always decides: never widened. */
}

/* S1 review SHOULD-2: temp set to the home folder (TMPDIR=$HOME) is direct entries only, like any root there. */
TEST_F(ConfinementWriteRoots, an_own_root_at_a_home_base_is_not_recursive)
{
  const auto home = root_ / "home";
  ASSERT_TRUE(fs::create_directories(home / "Library" / "LaunchAgents"));
  const std::vector<WriteBase> bases{{key(path_of(home)), false}};
  publish_write_roots("layout", {root(WriteRootKind::Temp, home)}, bases);
  const WritePinScope scope(pin_write_roots("layout/tmpdir-home"));
  EXPECT_TRUE(write(home / "scratch.txt"));
  EXPECT_FALSE(write(home / "Library" / "LaunchAgents" / "agent.txt"));
}

TEST_F(ConfinementWriteRoots, missing_root_conveys_no_independent_authority)
{
  const auto missing = root_ / "missing";
  const auto pending = root(WriteRootKind::Grant, missing);
  ASSERT_FALSE(pending.identity);
  publish_write_roots("layout", {pending});
  ASSERT_TRUE(fs::create_directory(missing));
  {
    const WritePinScope scope(pin_write_roots("layout/missing"));
    EXPECT_FALSE(write(missing / "result.txt"));
  }
  publish_write_roots("layout", {pending, root(WriteRootKind::Workspace, root_)});
  const WritePinScope scope(pin_write_roots("layout/parent"));
  EXPECT_TRUE(write(missing / "result.txt"));
}

TEST_F(ConfinementWriteRoots, inner_names_modes_and_links_are_refused_with_writable_siblings)
{
  const auto work = root_ / "work";
  const auto nested = work / "nested";
  ASSERT_TRUE(fs::create_directories(nested));
  publish_write_roots("layout", {root(WriteRootKind::Workspace, work)});
  const WritePinScope scope(pin_write_roots("layout/inner"));
  for (const auto &name : {".env", ".settings/camera.png", ".GiT/objects/blob",
                          "pre-commit/hook.txt", "POST-CHECKOUT", "Plugin.PY",
                          "profile.fish", "packs/Viewer.app/model.blend"})
  {
    EXPECT_FALSE(write(nested / name)) << name;
    EXPECT_TRUE(write(nested / "frame.exr")) << name;
  }
  EXPECT_FALSE(write(nested / "program", WriteIntent::Executable));
  EXPECT_TRUE(write(nested / "program", WriteIntent::NonExecutable));
#ifndef _WIN32
  std::ofstream(nested / "program") << "fixture";
  fs::permissions(nested / "program", fs::perms::owner_exec, fs::perm_options::add);
  EXPECT_FALSE(write(nested / "program"));
  EXPECT_TRUE(write(nested / "frame.exr"));
#endif
  const auto original = root_ / "original.png";
  std::ofstream(original) << "pixels";
  std::error_code error;
  fs::create_hard_link(original, nested / "linked.png", error);
  ASSERT_FALSE(error) << error.message();
  EXPECT_FALSE(write(nested / "linked.png"));
  EXPECT_TRUE(write(nested / "frame.exr"));
  EXPECT_FALSE(write(nested, WriteIntent::Directory, PathUse::WriterFolder));
  const auto events = write_refusals();
  ASSERT_FALSE(events.empty());
  EXPECT_EQ(events.back().call_key, "layout/inner");
  EXPECT_FALSE(events.back().grantable);
}

TEST_F(ConfinementWriteRoots, only_narrowing_changes_a_live_pin)
{
  const auto work = root_ / "work";
  const auto kept = work / "kept";
  const auto added = root_ / "added";
  ASSERT_TRUE(fs::create_directories(kept));
  ASSERT_TRUE(fs::create_directory(added));
  const auto original = root(WriteRootKind::Document, work);
  const auto narrow = root(WriteRootKind::Grant, kept, false);
  const auto extra = root(WriteRootKind::Grant, added);
  auto running = pin_write_roots("layout/no-roots-yet");
  publish_write_roots("layout", {original});
  {
    const WritePinScope scope(running);
    EXPECT_FALSE(write(work / "preview.png"));
  }
  running = pin_write_roots("layout/long-run");
  publish_write_roots("layout", {narrow, extra});
  {
    const WritePinScope scope(running);
    EXPECT_FALSE(write(work / "preview.png"));
    EXPECT_TRUE(write(kept / "preview.png"));
    EXPECT_FALSE(write(kept / "nested" / "preview.png"));
    EXPECT_FALSE(write(added / "preview.png"));
  }
  const WritePinScope scope(pin_write_roots("layout/next-run"));
  EXPECT_TRUE(write(added / "preview.png"));
}

TEST_F(ConfinementWriteRoots, shared_roots_are_all_an_unknown_chat_gets)
{
  const auto shared = root_ / "shared";
  const auto work = root_ / "work";
  ASSERT_TRUE(fs::create_directory(shared));
  ASSERT_TRUE(fs::create_directory(work));
  publish_write_roots("", {root(WriteRootKind::Temp, shared)});
  publish_write_roots("layout", {root(WriteRootKind::Workspace, work)});
  const WritePinScope scope(pin_write_roots("unknown/call"));
  EXPECT_TRUE(write(shared / "image.png"));
  EXPECT_FALSE(write(work / "image.png"));
  publish_write_roots("", {});
  EXPECT_FALSE(write(shared / "image.png"));
}

TEST_F(ConfinementWriteRoots, nested_callback_uses_both_pins_and_keeps_its_call_key)
{
  const auto shared = root_ / "shared";
  const auto first = root_ / "first";
  const auto second = root_ / "second";
  for (const auto &path : {shared, first, second}) {
    ASSERT_TRUE(fs::create_directory(path));
  }
  publish_write_roots("", {root(WriteRootKind::Temp, shared)});
  publish_write_roots("layout", {root(WriteRootKind::Workspace, first)});
  publish_write_roots("other", {root(WriteRootKind::Workspace, second)});
  const auto callback = pin_write_roots("other/callback");
  const WritePinScope outer(pin_write_roots("layout/outer"));
  {
    const WritePinScope nested(callback);
    EXPECT_TRUE(write(shared / "output.png"));
    EXPECT_FALSE(write(first / "output.png"));
    EXPECT_FALSE(write(second / "output.png"));
    EXPECT_EQ(write_refusals().back().call_key, "other/callback");
    publish_write_roots("", {});
    EXPECT_FALSE(write(shared / "output.png"));
  }
  EXPECT_TRUE(write(first / "output.png"));
}

TEST_F(ConfinementWriteRoots, moves_carry_protected_children_only_by_rename)
{
  const auto work = root_ / "work";
  const auto source = work / "model";
  const auto target = work / "renamed";
  ASSERT_TRUE(fs::create_directories(source));
  std::ofstream(source / ".settings") << "fixture";
  ASSERT_TRUE(fs::create_directory(source / ".git")); /* What a tree removal may never take (removable_hidden). */
  publish_write_roots("layout", {root(WriteRootKind::Workspace, work)});
  const WritePinScope scope(pin_write_roots("layout/move"));
  bool rename_only = false;
  EXPECT_EQ(folders_.move_refusal(path_of(source), -1, path_of(target), -1, nullptr, &rename_only), nullptr);
  EXPECT_TRUE(rename_only);
  EXPECT_EQ(folders_.judge(path_of(source), true), Refusal::None);
  EXPECT_EQ(folders_.judge(path_of(target), true, -1, false, Change::Moved), Refusal::None);
  EXPECT_EQ(folders_.judge(path_of(root_ / "renamed"), true, -1, false, Change::Moved), Refusal::Outside);
  EXPECT_EQ(folders_.judge(path_of(source), true, -1, false, Change::Metadata,
                           PathUse::Script, WriteIntent::RemoveTree), Refusal::Outside);
}

/* A folder the person opened in Finder holds `.DS_Store`: a script may still clear the folder and remove that file,
 * since removing data plants nothing, while `.git` and hidden code-suffix files (`.env`, `.hidden.py`) are never
 * taken and no hidden entry is created or changed. */
TEST_F(ConfinementWriteRoots, hidden_data_files_may_be_removed_but_never_created)
{
  const auto work = root_ / "work";
  const auto renders = work / "renders";
  const auto checkout = work / "checkout";
  const auto scripts_dir = work / "hidden_code";
  ASSERT_TRUE(fs::create_directories(renders));
  ASSERT_TRUE(fs::create_directories(checkout / ".git"));
  ASSERT_TRUE(fs::create_directories(scripts_dir));
  std::ofstream(renders / "frame_0001.png") << "frame";
  std::ofstream(renders / ".DS_Store") << "finder";
  std::ofstream(checkout / "notes.txt") << "notes";
  std::ofstream(scripts_dir / ".env") << "SECRET=1";
  std::ofstream(scripts_dir / ".hidden.py") << "print(1)";
  std::ofstream(scripts_dir / ".hidden.sh") << "echo hi";
  publish_write_roots("layout", {root(WriteRootKind::Workspace, work)});
  const WritePinScope scope(pin_write_roots("layout/hidden-data"));
  EXPECT_TRUE(write(renders / ".DS_Store", WriteIntent::Remove));
  EXPECT_TRUE(write(renders, WriteIntent::RemoveTree));
  EXPECT_TRUE(write(renders, WriteIntent::Directory, PathUse::WriterFolder));
  EXPECT_FALSE(write(renders / ".DS_Store"));               /* Changing it. */
  EXPECT_FALSE(write(renders / ".settings"));               /* Creating one. */
  EXPECT_FALSE(write(checkout / ".git", WriteIntent::Remove));
  EXPECT_FALSE(write(checkout, WriteIntent::RemoveTree));
  EXPECT_TRUE(write(checkout / "notes.txt", WriteIntent::Remove));
  /* S1 r3 SHOULD-1: hidden code-suffix files stay protected from removal and tree removal. */
  EXPECT_FALSE(write(scripts_dir / ".env", WriteIntent::Remove));
  EXPECT_FALSE(write(scripts_dir / ".hidden.py", WriteIntent::Remove));
  EXPECT_FALSE(write(scripts_dir / ".hidden.sh", WriteIntent::Remove));
  EXPECT_FALSE(write(scripts_dir, WriteIntent::RemoveTree));
}

TEST_F(ConfinementWriteRoots, macos_sync_folders_exempt_only_canonical_descendants_under_library)
{
  const auto home = root_ / "home";
  const auto library = home / "Library";
  const auto launch_agents = library / "LaunchAgents";
  const auto app_support = library / "Application Support" / "Blender";
  const auto mobile_docs = library / "Mobile Documents";
  const auto icloud_drive = mobile_docs / "com~apple~CloudDocs";
  const auto icloud_docs = icloud_drive / "Documents";
  const auto icloud_proj = icloud_drive / "Proj";
  const auto icloud_docs_proj = icloud_docs / "Game";
  const auto cloud_storage = library / "CloudStorage";
  const auto onedrive_proj = cloud_storage / "OneDrive-Personal" / "Shot01";
  for (const auto &path : {launch_agents, app_support, icloud_proj, icloud_docs_proj, onedrive_proj}) {
    ASSERT_TRUE(fs::create_directories(path / "sub"));
  }
  const auto make_base = [](const fs::path &dir, const bool config, const bool exempt_below = false) {
    const std::string text = path_of(dir);
    return WriteBase{key(text), config, folder_identity(text), ancestors(text), exempt_below};
  };
  const std::vector<WriteBase> bases{
      make_base(home, false),
      make_base(library, true),
      make_base(mobile_docs, false, true),
      make_base(icloud_drive, false),
      make_base(icloud_docs, false),
      make_base(cloud_storage, false, true),
  };

  const auto classify_dir = [&](const fs::path &dir) {
    const std::string text = path_of(dir);
    const auto chain = ancestors(text);
    return classify_write_base(text, bases, folder_identity(text), chain);
  };

  /* Synced project folders are non-config and recursive; iCloud Drive root/Documents are non-config but broad. */
  const auto proj_v = classify_dir(icloud_proj);
  EXPECT_FALSE(proj_v.config);
  EXPECT_TRUE(proj_v.recursive);

  const auto docs_proj_v = classify_dir(icloud_docs_proj);
  EXPECT_FALSE(docs_proj_v.config);
  EXPECT_TRUE(docs_proj_v.recursive);

  const auto onedrive_v = classify_dir(onedrive_proj);
  EXPECT_FALSE(onedrive_v.config);
  EXPECT_TRUE(onedrive_v.recursive);

  const auto drive_root_v = classify_dir(icloud_drive);
  EXPECT_FALSE(drive_root_v.config);
  EXPECT_FALSE(drive_root_v.recursive);

  const auto icloud_docs_v = classify_dir(icloud_docs);
  EXPECT_FALSE(icloud_docs_v.config);
  EXPECT_FALSE(icloud_docs_v.recursive);

  /* Container roots themselves and actual ~/Library config/startup folders stay excluded (config=true). */
  for (const auto &excluded : {library, launch_agents, app_support, mobile_docs, cloud_storage}) {
    const auto v = classify_dir(excluded);
    EXPECT_TRUE(v.config) << excluded;
  }

#ifndef _WIN32
  /* Symlink inside Mobile Documents pointing to LaunchAgents resolves to LaunchAgents (config=true). */
  const auto escape_link = mobile_docs / "escape_to_launch_agents";
  fs::create_directory_symlink(launch_agents, escape_link);
  const auto resolved_escape = resolve(path_of(escape_link), -1, nullptr, true);
  ASSERT_TRUE(resolved_escape);
  const auto escape_chain = ancestors(*resolved_escape);
  EXPECT_TRUE(classify_write_base(*resolved_escape, bases, folder_identity(*resolved_escape), escape_chain).config);
#endif

  /* Published document roots under iCloud Drive and CloudStorage stay recursive. */
  publish_write_roots("layout",
                      {root(WriteRootKind::Document, icloud_proj),
                       root(WriteRootKind::Document, onedrive_proj),
                       root(WriteRootKind::Document, icloud_drive)},
                      bases);
  const WritePinScope scope(pin_write_roots("layout/macos-sync"));
  EXPECT_TRUE(write(icloud_proj / "sub" / "render.png"));
  EXPECT_TRUE(write(onedrive_proj / "sub" / "render.png"));
  EXPECT_TRUE(write(icloud_drive / "direct.png"));
  EXPECT_FALSE(write(icloud_drive / "sub" / "nested.png"));

#ifdef __APPLE__
  /* Verify real macOS platform write_bases() classifies canonical synced project paths vs ~/Library config. */
  const char *real_home = std::getenv("HOME");
  if (real_home != nullptr && real_home[0] == '/') {
    const std::string h(real_home);
    const auto icloud_real = classify_write_base(
        h + "/Library/Mobile Documents/com~apple~CloudDocs/Proj", write_bases());
    EXPECT_FALSE(icloud_real.config);
    EXPECT_TRUE(icloud_real.recursive);
    const auto cloud_real = classify_write_base(
        h + "/Library/CloudStorage/OneDrive-Personal/Proj", write_bases());
    EXPECT_FALSE(cloud_real.config);
    EXPECT_TRUE(cloud_real.recursive);
    const auto drive_real = classify_write_base(
        h + "/Library/Mobile Documents/com~apple~CloudDocs", write_bases());
    EXPECT_FALSE(drive_real.config);
    EXPECT_FALSE(drive_real.recursive);
    EXPECT_TRUE(classify_write_base(h + "/Library/LaunchAgents", write_bases()).config);
    EXPECT_TRUE(classify_write_base(h + "/Library/Application Support/Blender", write_bases()).config);
    EXPECT_TRUE(classify_write_base(h + "/Library/Mobile Documents", write_bases()).config);
    EXPECT_TRUE(classify_write_base(h + "/Library/CloudStorage", write_bases()).config);
  }
#endif
}

#ifdef _WIN32
TEST_F(ConfinementWriteRoots, hidden_and_system_attributes_apply_to_roots_and_entries)
{
  const auto work = root_ / "work";
  const auto hidden = work / "hidden";
  const auto system = work / "system.png";
  ASSERT_TRUE(fs::create_directories(hidden));
  std::ofstream(system) << "fixture";
  ASSERT_TRUE(SetFileAttributesW(hidden.c_str(), FILE_ATTRIBUTE_HIDDEN));
  ASSERT_TRUE(SetFileAttributesW(system.c_str(), FILE_ATTRIBUTE_SYSTEM));
  publish_write_roots("layout", {root(WriteRootKind::Workspace, work),
                                 root(WriteRootKind::Grant, hidden)});
  const WritePinScope scope(pin_write_roots("layout/attributes"));
  ASSERT_EQ(write_roots_for_current_run()->roots.size(), 1u);
  EXPECT_FALSE(write(hidden / "render.png"));
  EXPECT_FALSE(write(system));
  EXPECT_TRUE(write(work / "ordinary.png"));
}
#endif

#ifdef _WIN32
/* Windows hides AppData, where the chat workspace and temp live: an ancestor's attribute above a root is not the
 * script's, one below it is. A grant there is still never admitted, and a volume root's own attributes never count. */
TEST_F(ConfinementWriteRoots, windows_hidden_ancestors_count_only_below_the_root)
{
  const auto app_data = root_ / "AppData";
  const auto workspace = app_data / "Roaming" / "Angelo" / "workspace";
  const auto grant = app_data / "Local" / "project";
  ASSERT_TRUE(fs::create_directories(workspace / "renders"));
  ASSERT_TRUE(fs::create_directories(workspace / "kept"));
  ASSERT_TRUE(fs::create_directories(grant));
  ASSERT_TRUE(SetFileAttributesW(app_data.c_str(), FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_DIRECTORY));
  ASSERT_TRUE(SetFileAttributesW((workspace / "kept").c_str(), FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_DIRECTORY));
  publish_write_roots("layout", {root(WriteRootKind::Workspace, workspace), root(WriteRootKind::Grant, grant)});
  const WritePinScope scope(pin_write_roots("layout/appdata"));
  ASSERT_EQ(write_roots_for_current_run()->roots.size(), 1u);
  EXPECT_TRUE(write(workspace / "frame.png"));
  EXPECT_TRUE(write(workspace / "renders" / "frame_0001.png"));
  EXPECT_FALSE(write(workspace / "kept" / "frame.png"));
  EXPECT_FALSE(write(grant / "frame.png"));
  SetFileAttributesW(app_data.c_str(), FILE_ATTRIBUTE_DIRECTORY);
}
#endif

TEST_F(ConfinementWriteRoots, typed_and_picked_vouches_are_exact_and_revoke_live)
{
  const auto work = root_ / "work";
  ASSERT_TRUE(fs::create_directory(work));
  const std::string property = "scene/filepath";
  const std::string different = "other/filepath";
  const auto typed = make_write_vouch(path_of(work / "render.png"), property);
  const auto picked = make_write_vouch(path_of(work / "pick.blend"), "");
  ASSERT_TRUE(typed);
  ASSERT_TRUE(picked);
  publish_write_roots("layout", {});
  publish_write_vouches({*typed, *picked});
  const WritePinScope scope(pin_write_roots("layout/vouched"));
  EXPECT_TRUE(write(work / "render.png", WriteIntent::NonExecutable, PathUse::WriterFile, &property));
  EXPECT_FALSE(write(work / "render.png", WriteIntent::NonExecutable, PathUse::WriterFile, &different));
  EXPECT_TRUE(write(work / "pick.blend"));
  EXPECT_FALSE(write(work / "render_0001.png"));
  EXPECT_FALSE(write(work / "another.blend"));
  publish_write_vouches({*picked});
  EXPECT_FALSE(write(work / "render.png"));
  EXPECT_TRUE(write(work / "pick.blend"));
}

TEST_F(ConfinementWriteRoots, typed_folder_vouch_covers_self_and_direct_children_for_matching_property_only)
{
  const auto cache = root_ / "fluid-cache";
  ASSERT_TRUE(fs::create_directory(cache));
  const std::string prop = "id7:0x1/cache_directory";
  const std::string other = "id7:0x2/cache_directory";
  const auto folder_vouch = make_write_vouch(path_of(cache), prop, true);
  ASSERT_TRUE(folder_vouch);
  publish_write_roots("layout", {});
  publish_write_vouches({*folder_vouch});
  const WritePinScope scope(pin_write_roots("layout/fluid"));
  EXPECT_TRUE(write(cache, WriteIntent::Directory, PathUse::WriterFolder, &prop));
  EXPECT_TRUE(write(cache / "data", WriteIntent::Directory, PathUse::WriterFolder, &prop));
  EXPECT_TRUE(write(cache / "frame_0001.bphys", WriteIntent::NonExecutable, PathUse::WriterFile, &prop));
  EXPECT_FALSE(write(cache / "data" / "nested", WriteIntent::Directory, PathUse::WriterFolder, &prop));
  EXPECT_FALSE(write(cache / "data", WriteIntent::Directory, PathUse::WriterFolder, &other));
  EXPECT_FALSE(write(cache / "script.txt", WriteIntent::NonExecutable, PathUse::Script, nullptr));
  EXPECT_FALSE(write(cache / "script.txt", WriteIntent::NonExecutable, PathUse::Script, &prop));
  EXPECT_FALSE(write(root_ / "sibling", WriteIntent::Directory, PathUse::WriterFolder, &prop));
}

TEST_F(ConfinementWriteRoots, startup_holds_and_s1_both_gate_the_same_judge)
{
  const auto work = root_ / "work";
  const auto held = work / "startup";
  ASSERT_TRUE(fs::create_directories(held));
  folders_.startup_roots.add(path_of(held), true);
  publish_write_roots("layout", {root(WriteRootKind::Workspace, work)});
  const WritePinScope scope(pin_write_roots("layout/compose"));
  EXPECT_EQ(folders_.judge(path_of(held / "data.png"), true), Refusal::Startup);
  EXPECT_EQ(folders_.judge(path_of(work / "data.png"), true), Refusal::None);
  EXPECT_EQ(folders_.judge(path_of(root_ / "data.png"), true), Refusal::Outside);
  EXPECT_EQ(folders_.judge(path_of(root_ / "data.png"), false), Refusal::None);
}

TEST_F(ConfinementWriteRoots, clear_write_roots_drops_all_chats_shared_and_live_pins)
{
  const auto work_a = root_ / "work_a";
  const auto work_b = root_ / "work_b";
  const auto shared_lib = root_ / "shared_lib";
  const auto new_lib = root_ / "new_lib";
  for (const auto &dir : {work_a, work_b, shared_lib, new_lib}) {
    ASSERT_TRUE(fs::create_directory(dir));
  }
  publish_write_roots("", {root(WriteRootKind::Library, shared_lib)});
  publish_write_roots("chat_a", {root(WriteRootKind::Workspace, work_a)});
  publish_write_roots("chat_b", {root(WriteRootKind::Workspace, work_b)});

  const auto pin_a = pin_write_roots("chat_a/deferred");
  const auto pin_b = pin_write_roots("chat_b/deferred");
  {
    const WritePinScope scope(pin_a);
    EXPECT_TRUE(write(work_a / "before.txt"));
    EXPECT_TRUE(write(shared_lib / "before.txt"));
  }
  {
    const WritePinScope scope(pin_b);
    EXPECT_TRUE(write(work_b / "before.txt"));
  }

  /* Unconditional add-on teardown: drop every published chat & shared snapshot and narrow live pins. */
  clear_write_roots();
  {
    const WritePinScope scope(pin_a);
    EXPECT_FALSE(write(work_a / "after_clear.txt"));
    EXPECT_FALSE(write(shared_lib / "after_clear.txt"));
  }
  {
    const WritePinScope scope(pin_b);
    EXPECT_FALSE(write(work_b / "after_clear.txt"));
    EXPECT_FALSE(write(shared_lib / "after_clear.txt"));
  }
  {
    const WritePinScope fresh_a(pin_write_roots("chat_a/after_clear"));
    EXPECT_FALSE(write(work_a / "fresh.txt"));
    EXPECT_FALSE(write(shared_lib / "fresh.txt"));
  }

  /* Re-enabling publishes new shared roots for a new session, but a surviving pin from a closed chat
   * remains permanently empty and cannot write to old or new roots. */
  publish_write_roots("", {root(WriteRootKind::Library, new_lib)});
  {
    const WritePinScope scope(pin_a);
    EXPECT_FALSE(write(work_a / "after_reenable.txt"));
    EXPECT_FALSE(write(shared_lib / "after_reenable.txt"));
    EXPECT_FALSE(write(new_lib / "after_reenable.txt"));
  }
  {
    const WritePinScope fresh_c(pin_write_roots("chat_c/after_reenable"));
    EXPECT_TRUE(write(new_lib / "allowed.txt"));
    EXPECT_FALSE(write(work_a / "old_chat.txt"));
  }
}

#ifndef _WIN32
TEST_F(ConfinementWriteRoots, macos_redirected_sync_container_symlink_never_exempts_config_subtree)
{
  const auto home = root_ / "mac_redirect_home";
  const auto library = home / "Library";
  const auto app_support = library / "Application Support" / "MyApp" / "Sub";
  const auto launch_agents = library / "LaunchAgents" / "Sub";
  ASSERT_TRUE(fs::create_directories(app_support));
  ASSERT_TRUE(fs::create_directories(launch_agents));
  const auto cloud_storage = library / "CloudStorage";
  const auto mobile_docs = library / "Mobile Documents";
  fs::create_directory_symlink(library / "Application Support" / "MyApp", cloud_storage);
  fs::create_directory_symlink(library / "LaunchAgents", mobile_docs);

  const std::vector<WriteBase> bases = macos_write_bases(path_of(home));

  const auto classify_dir = [&](const fs::path &dir) {
    const auto resolved = resolve(path_of(dir), -1, nullptr, true);
    EXPECT_TRUE(resolved.has_value()) << dir;
    const std::string text = resolved ? *resolved : path_of(dir);
    const auto chain = ancestors(text);
    return classify_write_base(text, bases, folder_identity(text), chain);
  };

  /* Redirected CloudStorage -> Application Support/MyApp must NEVER exempt Application Support. */
  EXPECT_TRUE(classify_dir(cloud_storage / "Sub").config);
  EXPECT_TRUE(classify_dir(app_support).config);
  EXPECT_TRUE(classify_write_base(path_of(cloud_storage / "Sub"), bases).config);

  /* Redirected Mobile Documents -> LaunchAgents must NEVER exempt LaunchAgents. */
  EXPECT_TRUE(classify_dir(mobile_docs / "Sub").config);
  EXPECT_TRUE(classify_dir(launch_agents).config);
  EXPECT_TRUE(classify_write_base(path_of(mobile_docs / "Sub"), bases).config);

  /* Even if offered directly as a document root, a redirected sync container never becomes recursive. */
  ASSERT_TRUE(fs::create_directories(app_support / "nested"));
  publish_write_roots("layout", {root(WriteRootKind::Document, cloud_storage / "Sub")}, bases);
  const WritePinScope scope(pin_write_roots("layout/redirected-sync"));
  EXPECT_FALSE(write(cloud_storage / "Sub" / "nested" / "out.txt"));
  EXPECT_FALSE(write(app_support / "nested" / "out.txt"));
}
#endif

TEST_F(ConfinementWriteRoots, main_thread_live_validation_rejects_stale_derived_and_library_immediately)
{
  const auto work = root_ / "work";
  const auto derived_dir = root_ / "derived_node";
  const auto library_dir = root_ / "asset_lib";
  for (const auto &dir : {work, derived_dir, library_dir}) {
    ASSERT_TRUE(fs::create_directory(dir));
  }
  const auto derived_id = folder_identity(path_of(derived_dir));
  const auto library_id = folder_identity(path_of(library_dir));
  ASSERT_TRUE(derived_id);
  ASSERT_TRUE(library_id);

  bool derived_alive = true;
  bool library_alive = true;
  set_write_root_live_verifier_for_test([&](const WriteRoot &r) {
    if (r.kind == WriteRootKind::Derived && r.identity == *derived_id) {
      return derived_alive;
    }
    if (r.kind == WriteRootKind::Library && r.identity == *library_id) {
      return library_alive;
    }
    return true;
  });

  publish_write_roots("", {root(WriteRootKind::Library, library_dir)});
  publish_write_roots("layout",
                      {root(WriteRootKind::Workspace, work),
                       root(WriteRootKind::Derived, derived_dir, false)});
  const WritePinScope scope(pin_write_roots("layout/live-check"));

  EXPECT_TRUE(write(work / "ok.png"));
  EXPECT_TRUE(write(derived_dir / "node_out.png"));
  EXPECT_TRUE(write(library_dir / "asset.blend"));

  /* Node / Outliner deletion or Find Missing Files redirect without any republish or gen bump:
   * main-thread write decision validates live and refuses immediately. */
  derived_alive = false;
  EXPECT_FALSE(write(derived_dir / "stale.png"));
  EXPECT_TRUE(write(library_dir / "still_ok.blend"));
  EXPECT_TRUE(write(work / "still_ok.png"));

  library_alive = false;
  EXPECT_FALSE(write(library_dir / "stale_lib.blend"));
  EXPECT_TRUE(write(work / "still_ok_2.png"));
}

TEST_F(ConfinementWriteRoots, background_job_pin_ignores_unrelated_edits_and_revokes_on_next_main_decision)
{
  const auto work = root_ / "bg_work";
  const auto derived_dir = root_ / "bg_derived";
  const auto other_dir = root_ / "bg_other";
  for (const auto &dir : {work, derived_dir, other_dir}) {
    ASSERT_TRUE(fs::create_directory(dir));
  }
  const auto derived_id = folder_identity(path_of(derived_dir));
  ASSERT_TRUE(derived_id);

  bool derived_alive = true;
  set_write_root_live_verifier_for_test([&](const WriteRoot &r) {
    if (r.kind == WriteRootKind::Derived && r.identity == *derived_id) {
      return derived_alive;
    }
    return true;
  });

  publish_write_roots("layout",
                      {root(WriteRootKind::Workspace, work),
                       root(WriteRootKind::Derived, derived_dir, false)});
  const WritePin live_pin = pin_write_roots("layout/render-start");
  const WritePin job_pin = freeze_job_write_pin(live_pin);
  ASSERT_TRUE(job_pin);
  EXPECT_TRUE(job_pin->job_scoped);
  EXPECT_FALSE(job_pin->person_job);

  /* Unrelated main-thread edit + mid-job revocation of derived_dir. */
  publish_write_roots("layout",
                      {root(WriteRootKind::Workspace, work),
                       root(WriteRootKind::Derived, other_dir, false)});
  derived_alive = false;

  /* Background job on worker thread keeps its verified job-scoped root set for its lifetime,
   * and writes ONLY inside those roots (never into other_dir added later). */
  bool worker_allowed_derived = false;
  bool worker_allowed_other = true;
  bool worker_allowed_outside = true;
  std::thread worker([&]() {
    const WritePinScope job_scope(job_pin);
    worker_allowed_derived = write(derived_dir / "frame_0001.png");
    worker_allowed_other = write(other_dir / "frame_0001.png");
    worker_allowed_outside = write(root_ / "outside.png");
  });
  worker.join();
  EXPECT_TRUE(worker_allowed_derived);
  EXPECT_FALSE(worker_allowed_other);
  EXPECT_FALSE(worker_allowed_outside);

  /* Next main-thread decision and next job start immediately enforce the revocation. */
  {
    const WritePinScope main_scope(live_pin);
    EXPECT_FALSE(write(derived_dir / "frame_0002.png"));
  }
  const WritePin next_job = freeze_job_write_pin(pin_write_roots("layout/next-job"));
  {
    const WritePinScope next_scope(next_job);
    EXPECT_FALSE(write(derived_dir / "frame_0003.png"));
    EXPECT_TRUE(write(other_dir / "frame_0003.png"));
  }

  /* Person-started job freezes every chat's live-verified roots and records no agent refusal cards. */
  const WritePin person_job = freeze_job_write_pin(nullptr);
  ASSERT_TRUE(person_job);
  EXPECT_TRUE(person_job->job_scoped);
  EXPECT_TRUE(person_job->person_job);
  const auto latest_serial = [] {
    const auto list = write_refusals();
    return list.empty() ? uint64_t(0) : list.back().serial;
  };
  const uint64_t before = latest_serial();
  {
    const PersonWriterScope person(true);
    const WritePinScope pscope(person_job);
    EXPECT_TRUE(write(work / "person_render.png"));
    EXPECT_FALSE(write(derived_dir / "stale_at_start.png"));
    EXPECT_FALSE(write(root_ / "elsewhere.png"));
  }
  EXPECT_EQ(latest_serial(), before);
}

TEST_F(ConfinementWriteRoots, per_strip_provenance_isolates_strips_and_propagates_on_duplicate)
{
  const uint64_t strip_a = 9001001ULL;
  const uint64_t strip_b = 9001002ULL;
  const uint64_t strip_c = 9001003ULL;
  const uint64_t strip_d = 9001004ULL;

  /* Agent modifies Strip B (or confirms an agent-opened file picker on Strip B): Strip A is unaffected. */
  strip_provenance_set(strip_b, "directory", true);
  EXPECT_TRUE(BPY_angelo_guard_strip_script_set(nullptr, strip_b, "directory"));
  EXPECT_FALSE(BPY_angelo_guard_strip_script_set(nullptr, strip_b, "filepath"));
  EXPECT_FALSE(BPY_angelo_guard_strip_script_set(nullptr, strip_a, "directory"));

  /* Agent creates Strip C: all path properties on Strip C are agent-originated until the person edits one. */
  strip_provenance_set(strip_c, nullptr, true);
  EXPECT_TRUE(BPY_angelo_guard_strip_script_set(nullptr, strip_c, "directory"));
  EXPECT_TRUE(BPY_angelo_guard_strip_script_set(nullptr, strip_c, "filepath"));
  strip_provenance_set(strip_c, "directory", false);
  EXPECT_FALSE(BPY_angelo_guard_strip_script_set(nullptr, strip_c, "directory"));
  EXPECT_TRUE(BPY_angelo_guard_strip_script_set(nullptr, strip_c, "filepath"));

  /* Duplicating Strip B -> Strip D carries Strip B's taint without touching Strip A. */
  strip_provenance_copy(strip_b, strip_d);
  EXPECT_TRUE(BPY_angelo_guard_strip_script_set(nullptr, strip_d, "directory"));
  EXPECT_FALSE(BPY_angelo_guard_strip_script_set(nullptr, strip_a, "directory"));
}

TEST_F(ConfinementWriteRoots, null_device_content_write_allowed_while_remove_and_metadata_refused)
{
  const auto work = root_ / "null_work";
  ASSERT_TRUE(fs::create_directory(work));
  publish_write_roots("layout", {root(WriteRootKind::Workspace, work)});
  const WritePinScope scope(pin_write_roots("layout/devnull"));

#ifdef _WIN32
  const std::string devnull = "NUL";
#else
  const std::string devnull = "/dev/null";
#endif
  EXPECT_EQ(folders_.judge(devnull, true, -1, false, Change::Content, PathUse::Script, WriteIntent::UnchangedMode),
            Refusal::None);
  EXPECT_EQ(folders_.judge(devnull, true, -1, false, Change::Content, PathUse::Script, WriteIntent::NonExecutable),
            Refusal::None);
  EXPECT_EQ(folders_.judge(devnull, true, -1, false, Change::Content, PathUse::Script, WriteIntent::Remove),
            Refusal::Outside);
  EXPECT_EQ(folders_.judge(devnull, true, -1, false, Change::Metadata, PathUse::Script, WriteIntent::UnchangedMode),
            Refusal::Outside);
  EXPECT_EQ(folders_.judge(devnull, true, -1, false, Change::Moved, PathUse::Script, WriteIntent::UnchangedMode),
            Refusal::Outside);
#ifndef _WIN32
  const auto link = work / "null_link";
  fs::create_symlink("/dev/null", link);
  EXPECT_EQ(folders_.judge(path_of(link), true, -1, false, Change::Content, PathUse::Script,
                           WriteIntent::UnchangedMode),
            Refusal::Outside);
#endif
}

TEST_F(ConfinementWriteRoots, trusted_startup_folder_inside_private_root_reads_and_refuses_startup_on_write)
{
  /* macOS layout: storage.data_directory() (~/Library/Application Support/Angelo) holds both private
   * state (connections/, 5.3/config/angelo-agent/) and Blender's own read-only user resource folders
   * (5.3/scripts, 5.3/config). */
  const auto app_data = root_ / "Application Support" / "Angelo";
  const auto connections = app_data / "connections";
  const auto old_state = app_data / "5.2" / "config" / "angelo-agent";
  const auto user_config = app_data / "5.3" / "config";
  const auto state_dir = user_config / "angelo-agent";
  const auto user_scripts = app_data / "5.3" / "scripts";
  const auto startup_scripts = user_scripts / "startup";
  const auto modules_dir = user_scripts / "modules";
  for (const auto &dir : {connections, old_state, state_dir, startup_scripts, modules_dir}) {
    ASSERT_TRUE(fs::create_directories(dir));
  }
  std::ofstream(connections / "connections.json") << "{}";
  std::ofstream(old_state / "old.key") << "secret";
  std::ofstream(state_dir / "provider.key") << "secret";
  std::ofstream(modules_dir / "addon.py") << "VALUE = 42\n";

  folders_.private_roots.add(path_of(app_data), true);
  folders_.private_roots.add(path_of(connections), true);
  folders_.private_roots.add(path_of(state_dir), true);
  folders_.startup_roots.add(path_of(user_scripts), true);
  folders_.startup_roots.add(path_of(user_config), true);
  folders_.trusted_roots.add(path_of(user_scripts), false);
  folders_.trusted_roots.add(path_of(user_config), false);

  /* Reading installed user modules succeeds; writing startup scripts reports Startup (not Private). */
  EXPECT_EQ(folders_.judge(path_of(modules_dir / "addon.py"), false), Refusal::None);
  EXPECT_EQ(folders_.judge(path_of(startup_scripts / "evil.py"), true), Refusal::Startup);
  EXPECT_EQ(folders_.judge(path_of(user_config / "userpref.blend"), true), Refusal::Startup);

  /* Private subfolders inside or beside 5.3 remain strictly Private on both read and write. */
  EXPECT_EQ(folders_.judge(path_of(state_dir / "provider.key"), false), Refusal::Private);
  EXPECT_EQ(folders_.judge(path_of(state_dir / "provider.key"), true), Refusal::Private);
  EXPECT_EQ(folders_.judge(path_of(connections / "connections.json"), false), Refusal::Private);
  EXPECT_EQ(folders_.judge(path_of(old_state / "old.key"), false), Refusal::Private);
}

TEST_F(ConfinementWriteRoots, open_directory_for_opener_allowed_inside_work_root_while_remove_and_rename_refused)
{
  /* Python 3.13's tempfile.NamedTemporaryFile calls _io.open(dir, "w+b", opener=opener), firing the
   * "open" audit event on the work directory itself (existing directory, Change::Content). Allowing
   * that open at index 0 must NOT allow removing, renaming, or chmodding the work root directory. */
  const auto work = root_ / "opener_work";
  const auto outside = root_ / "opener_outside";
  ASSERT_TRUE(fs::create_directory(work));
  ASSERT_TRUE(fs::create_directory(outside));
  publish_write_roots("layout", {root(WriteRootKind::Workspace, work)});
  const WritePinScope scope(pin_write_roots("layout/opener"));

  EXPECT_EQ(folders_.judge(path_of(work), true, -1, false, Change::Content, PathUse::Script,
                           WriteIntent::NonExecutable),
            Refusal::None);
  EXPECT_EQ(folders_.judge(path_of(outside), true, -1, false, Change::Content, PathUse::Script,
                           WriteIntent::NonExecutable),
            Refusal::Outside);
  EXPECT_EQ(folders_.judge(path_of(work), true, -1, false, Change::Content, PathUse::Script,
                           WriteIntent::Remove),
            Refusal::Outside);
  EXPECT_EQ(folders_.judge(path_of(work), true, -1, false, Change::Moved, PathUse::Script,
                           WriteIntent::UnchangedMode),
            Refusal::Outside);
  EXPECT_EQ(folders_.judge(path_of(work), true, -1, false, Change::Metadata, PathUse::Script,
                           WriteIntent::UnchangedMode),
            Refusal::Outside);
}

TEST_F(ConfinementWriteRoots, sqlite_file_uri_rfc3986_parsing)
{
  /* OP1-02: Strict RFC 3986 / SQLite file: URI parsing & percent-decoding. */
  std::string decoded;
  EXPECT_EQ(parse_sqlite_file_uri("file:/tmp/ok.db?mode=ro#frag", decoded), SqliteUriStatus::Ok);
  EXPECT_EQ(decoded, "/tmp/ok.db");

  EXPECT_EQ(parse_sqlite_file_uri("FILE://LocalHost/tmp/a.db", decoded), SqliteUriStatus::Ok);
  EXPECT_EQ(decoded, "/tmp/a.db");

  EXPECT_EQ(parse_sqlite_file_uri("file:%2e%2e/secret.db", decoded), SqliteUriStatus::Ok);
  EXPECT_EQ(decoded, "../secret.db");

  EXPECT_EQ(parse_sqlite_file_uri("file:/tmp/%2ehidden/a.db", decoded), SqliteUriStatus::Ok);
  EXPECT_EQ(decoded, "/tmp/.hidden/a.db");

  EXPECT_EQ(parse_sqlite_file_uri("file://evil.example/share/a.db", decoded),
            SqliteUriStatus::RemoteAuthority);
  EXPECT_EQ(parse_sqlite_file_uri("file:/tmp/a.db?VFS=unix-none", decoded), SqliteUriStatus::Vfs);
  EXPECT_EQ(parse_sqlite_file_uri("file:/tmp/a.db?mode=ro&%76fs=custom", decoded),
            SqliteUriStatus::Vfs);
  EXPECT_EQ(parse_sqlite_file_uri("file:/tmp/a%00b.db", decoded), SqliteUriStatus::Invalid);
  EXPECT_EQ(parse_sqlite_file_uri("file:/tmp/%ff.db", decoded), SqliteUriStatus::Invalid);
  EXPECT_EQ(parse_sqlite_file_uri("file:/tmp/%2.db", decoded), SqliteUriStatus::Invalid);
}

TEST_F(ConfinementWriteRoots, nonrecursive_root_refuses_directory_mkdir_move_and_remove)
{
  /* OP1-03: Non-recursive roots allow direct file writes, refuse subdirectory creates/moves/removes. */
  const auto broad = root_ / "broad";
  const auto existing_sub = broad / "existing_sub";
  ASSERT_TRUE(fs::create_directories(existing_sub));
  const std::vector<WriteBase> bases{{key(path_of(broad)), false}};
  publish_write_roots("layout", {root(WriteRootKind::Document, broad, false)}, bases);
  const WritePinScope scope(pin_write_roots("layout/nonrec-dir"));

  EXPECT_TRUE(write(broad / "note.txt", WriteIntent::NonExecutable));
  EXPECT_FALSE(write(broad / "new_sub", WriteIntent::Directory));
  EXPECT_FALSE(write(existing_sub, WriteIntent::Remove));
  EXPECT_EQ(folders_.judge(path_of(broad / "moved_sub"),
                           true,
                           -1,
                           false,
                           Change::Moved,
                           PathUse::Script,
                           WriteIntent::Directory),
            Refusal::Outside);
  EXPECT_EQ(folders_.judge(path_of(broad),
                           true,
                           -1,
                           false,
                           Change::Moved,
                           PathUse::Script,
                           WriteIntent::UnchangedMode),
            Refusal::Outside);
  /* BLI_dir_create_recursive checks the existing root directory itself with Change::Content, and
   * Python 3.13's tempfile.NamedTemporaryFile(dir=broad) opens the existing root with opener=... */
  EXPECT_TRUE(write(broad, WriteIntent::Directory));
  EXPECT_EQ(folders_.judge(path_of(broad),
                           true,
                           -1,
                           false,
                           Change::Content,
                           PathUse::Script,
                           WriteIntent::NonExecutable),
            Refusal::None);
  /* Opening a subdirectory below a non-recursive root with opener=... remains refused. */
  EXPECT_EQ(folders_.judge(path_of(existing_sub),
                           true,
                           -1,
                           false,
                           Change::Content,
                           PathUse::Script,
                           WriteIntent::NonExecutable),
            Refusal::Outside);
}

TEST_F(ConfinementWriteRoots, strip_provenance_snapshot_restore_and_prune)
{
  /* OP1-07 & OP1-29: Per-strip provenance snapshot/restore across alternating-author Undo + prune. */
  const uint64_t strip_uid = 9009001ULL;
  const uint64_t stale_uid = 9009002ULL;

  strip_provenance_set(strip_uid, nullptr, true);
  strip_provenance_set(stale_uid, "filepath", true);
  const uint64_t snap_u1 = strip_provenance_snapshot(strip_uid);
  EXPECT_NE(snap_u1, uint64_t(0));
  EXPECT_TRUE(BPY_angelo_guard_strip_script_set(nullptr, strip_uid, "directory"));

  /* Person edits directory -> Undo step U2 records person override. */
  strip_provenance_set(strip_uid, "directory", false);
  const uint64_t snap_u2 = strip_provenance_snapshot(strip_uid);
  EXPECT_FALSE(BPY_angelo_guard_strip_script_set(nullptr, strip_uid, "directory"));

  /* Undo back to U1 restores agent-authored directory (prevents laundering). */
  strip_provenance_restore(strip_uid, snap_u1);
  EXPECT_TRUE(BPY_angelo_guard_strip_script_set(nullptr, strip_uid, "directory"));

  /* Redo to U2 restores person override. */
  strip_provenance_restore(strip_uid, snap_u2);
  EXPECT_FALSE(BPY_angelo_guard_strip_script_set(nullptr, strip_uid, "directory"));

  /* Prune drops stale_uid while retaining strip_uid. */
  const uint64_t keep[] = {strip_uid};
  strip_provenance_prune(keep, 1);
  EXPECT_FALSE(BPY_angelo_guard_strip_script_set(nullptr, stale_uid, "filepath"));
  EXPECT_TRUE(BPY_angelo_guard_strip_script_set(nullptr, strip_uid, "filepath"));
}

TEST_F(ConfinementWriteRoots, startup_names_unicode_ignorables_git_shortname_and_pathext)
{
  /* OP1-13: 29 Unicode default-ignorable code points, Windows GIT~1 shortname, dot-only, PATHEXT. */
  EXPECT_TRUE(protected_write_name(".\xE2\x80\x8B" "git"));
  EXPECT_TRUE(protected_write_name("evil.\xEF\xBB\xBF" "py"));
  EXPECT_TRUE(protected_write_name(".\xC2\xAD" "bashrc"));
  EXPECT_TRUE(protected_write_name("script.\xE2\x81\xA0" "sh"));
  EXPECT_TRUE(protected_write_name("GIT~1"));
  EXPECT_TRUE(protected_write_name("git~12"));
  EXPECT_FALSE(protected_write_name("guitar.txt"));
  EXPECT_TRUE(hidden_write_path("/tmp/..."));
  EXPECT_TRUE(hidden_write_path("/tmp/ . . "));

  set_pathext_for_test(".CUSTOMEXE;.MYBAT");
  EXPECT_TRUE(protected_write_name("tool.customexe"));
  EXPECT_TRUE(protected_write_name("tool.MYBAT"));
  set_pathext_for_test(std::nullopt);
}

TEST_F(ConfinementWriteRoots, removing_hidden_leaf_via_symlinked_spelling_succeeds)
{
  /* OP1-14: Removing .DS_Store works through symlinked ancestor spelling (like macOS /var -> /private/var). */
#ifndef _WIN32
  const auto real_work = root_ / "real_hidden_rm";
  const auto alias_work = root_ / "alias_hidden_rm";
  ASSERT_TRUE(fs::create_directory(real_work));
  fs::create_symlink(real_work, alias_work);
  std::ofstream(real_work / ".DS_Store") << "junk";
  std::ofstream(real_work / ".git") << "gitdir: ../x";

  publish_write_roots("layout", {root(WriteRootKind::Workspace, real_work)});
  const WritePinScope scope(pin_write_roots("layout/hidden-rm"));

  EXPECT_EQ(folders_.judge(path_of(alias_work / ".DS_Store"),
                           true,
                           -1,
                           false,
                           Change::Content,
                           PathUse::Script,
                           WriteIntent::Remove),
            Refusal::None);
  EXPECT_TRUE(is_startup_refusal(folders_.judge(path_of(alias_work / ".git"),
                                                true,
                                                -1,
                                                false,
                                                Change::Content,
                                                PathUse::Script,
                                                WriteIntent::Remove)));
#endif
}

TEST_F(ConfinementWriteRoots, identity_128bit_and_case_insensitive_vouch_matching)
{
  /* OP1-15: 128-bit Identity equality/ordering. */
  const Identity id_a{1, 2, 0};
  const Identity id_b{1, 2, 3};
  const Identity id_c{1, 2, 3};
  EXPECT_NE(id_a, id_b);
  EXPECT_EQ(id_b, id_c);
  EXPECT_LT(id_a, id_b);

#if defined(__APPLE__) || defined(_WIN32)
  /* OP1-15 / OP1-22: Case-insensitive exact_path vouch matching. */
  const auto work = root_ / "vouch_case";
  ASSERT_TRUE(fs::create_directory(work));
  const auto target = work / "Out.png";
  const auto alt_case = work / "OUT.PNG";
  const std::string tag = "test/tag";
  auto vouch = make_write_vouch(path_of(target), tag);
  ASSERT_TRUE(vouch.has_value());
  publish_write_vouches({*vouch});
  const WritePinScope scope(pin_write_roots("layout/vouch-case"));
  EXPECT_TRUE(write(alt_case, WriteIntent::NonExecutable, PathUse::WriterFile, &tag));
#endif
}

TEST_F(ConfinementWriteRoots, revoked_library_root_cannot_cover_and_multihop_work_symlink_protected)
{
  /* OP1-26: A revoked Library root must NOT cover a replacement Grant root during live narrowing
   * of an already-pinned run. */
  const auto lib_dir = root_ / "asset_lib";
  ASSERT_TRUE(fs::create_directory(lib_dir));
  set_write_root_live_verifier_for_test([](const WriteRoot &) { return true; });
  publish_write_roots("", {root(WriteRootKind::Library, lib_dir)});
  const WritePinScope scope(pin_write_roots("layout/revoked-lib"));
  EXPECT_TRUE(write(lib_dir / "before.png"));

  /* Simulate removing the asset library from Preferences, then adding a Grant for the same dir. */
  set_write_root_live_verifier_for_test([](const WriteRoot &) { return false; });
  EXPECT_FALSE(write(lib_dir / "revoked.png"));
  publish_write_roots("", {root(WriteRootKind::Grant, lib_dir)});
  /* Already-pinned run must NOT adopt the new Grant via the revoked Library root. */
  EXPECT_FALSE(write(lib_dir / "laundered.png"));
  set_write_root_live_verifier_for_test(nullptr);

#ifndef _WIN32
  /* OP1-26: Multi-hop ancestor symlinks to work folder are ALL protected. */
  const auto real_parent = root_ / "real_parent";
  const auto work = real_parent / "proj";
  ASSERT_TRUE(fs::create_directories(work));
  const auto hop1 = root_ / "hop1";
  const auto hop2 = root_ / "hop2";
  fs::create_symlink(real_parent, hop1);
  fs::create_symlink(hop1, hop2);
  StartupRegistration reg;
  reg.add_work_folder(path_of(hop2 / "proj"));
  EXPECT_TRUE(reg.work_ancestor_link_for_test(path_of(hop2)));
  EXPECT_TRUE(reg.work_ancestor_link_for_test(path_of(hop1)));
#endif
}

TEST_F(ConfinementWriteRoots, asset_library_provenance_and_derived_ineligible)
{
  /* OP1-01: bUserAssetLibrary provenance tracking. */
  int fake_lib = 0;
  EXPECT_FALSE(BPY_angelo_guard_asset_library_script_set(&fake_lib));
  asset_library_origin_set(&fake_lib, true);
  EXPECT_TRUE(BPY_angelo_guard_asset_library_script_set(&fake_lib));
  asset_library_origin_set(&fake_lib, false);
  EXPECT_FALSE(BPY_angelo_guard_asset_library_script_set(&fake_lib));
  asset_library_origin_set(&fake_lib, true);
  asset_library_origin_forget(&fake_lib);
  EXPECT_FALSE(BPY_angelo_guard_asset_library_script_set(&fake_lib));

  /* OP1-06: IDs read from a person's .blend during agent origin stay non-originated for writers,
   * while becoming derived-ineligible for S1 write roots. */
  const auto private_dir = root_ / "angelo_private_state";
  ASSERT_TRUE(fs::create_directory(private_dir));
  const bool prev_any_region = writable::any_region.exchange(true, std::memory_order_relaxed);
  if (folders().private_roots.size() == 0) {
    folders().private_roots.add(path_of(private_dir), true);
  }
  struct RestoreRegion {
    bool prev;
    ~RestoreRegion()
    {
      writable::any_region.store(prev, std::memory_order_relaxed);
    }
  } restore_region{prev_any_region};
  const auto person_blend = root_ / "person_scene.blend";
  std::ofstream(person_blend) << "BLENDER";
  ID loaded_id = {};
  loaded_id.session_uid = 0x7f100001u;
  script_id_made(loaded_id.session_uid, path_of(person_blend).c_str());
  EXPECT_FALSE(BPY_angelo_guard_script_originated(&loaded_id));
  EXPECT_TRUE(BPY_angelo_guard_derived_ineligible(&loaded_id));
}

}  // namespace
}  // namespace blender::angelo_guard::tests
