/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The record of paths the person named for Angelo's own writers (bpy_angelo_guard_confine_vouches.cc), against the
 * piece-10 review's rulings: a named file is that very file (a replacement or a hard link put at its name is not), a
 * folder named for a pick or a typed path covers what lies directly in it unless named whole, a property's typed
 * value is forgotten when the property changes, and a pick ends with its operator's run.
 */

#include "testing/testing.h"

#include <cstdlib>
#include <fstream>
#include <string>

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>

#  include <winioctl.h>

#  include <algorithm>
#  include <cstddef>
#  include <vector>
#else
#  include <unistd.h>
#endif

#include "BLI_fileops.hh"
#include "BLI_tempfile.hh"

#include "bpy_angelo_guard_confine_links.hh"
#include "bpy_angelo_guard_confine_vouches.hh"
#include "bpy_angelo_guard_confine_test_names.hh"

namespace blender::angelo_guard::vouches::tests {

class ConfinementVouchesTest : public testing::Test {
 protected:
  std::string root_;

  void SetUp() override
  {
    char temp[1024];
    BLI_temp_directory_path_get(temp, sizeof(temp));
    std::string base(temp);
    if (!base.empty() && base.back() != '/' && base.back() != '\\') {
      base += '/';
    }
    root_ = native(base + "angelo-vouches-" + unique_test_name());
    BLI_dir_create_recursive((root_ + "/folder/inner").c_str());
    BLI_dir_create_recursive((root_ + "/versions").c_str());
    forget_scope(Scope::Session);
    forget_scope(Scope::Call);
    forget_scope(Scope::Pick);
    forget_scope(Scope::Typed);
    forget_scope(Scope::Run);
    forget_scope(Scope::Root);
  }

  void TearDown() override
  {
    BLI_delete(root_.c_str(), true, true);
  }

  /** A key as C spells one (writable.cc's `key_of`): the platform's own separator. The vouches compare keys as
   * given, so a key joined with `/` would never lie inside a Windows folder's key. */
  static std::string native(std::string path)
  {
#ifdef _WIN32
    for (char &c : path) {
      c = c == '/' ? '\\' : c;
    }
#endif
    return path;
  }

  std::string make(const std::string &name, const char *text)
  {
    const std::string path = native(root_ + "/" + name);
    std::ofstream(path) << text;
    return path;
  }
};

TEST_F(ConfinementVouchesTest, a_named_file_is_its_name_and_its_identity_is_kept)
{
  const std::string file = make("folder/thesis.txt", "the person's");
  ASSERT_TRUE(add(file, facts_of(file), false, false, Scope::Session, ""));
  EXPECT_TRUE(matches(file, facts_of(file)));
  EXPECT_TRUE(identity_named(facts_of(file)));
  EXPECT_FALSE(matches(native(root_ + "/folder/other.txt"), Facts())) << "only that name";
  /* Rewritten (a temporary renamed onto it): still the name named; the new file is not the identity named. */
  BLI_delete(file.c_str(), false, false);
  make("folder/thesis.txt", "rewritten");
  EXPECT_TRUE(matches(file, facts_of(file)));
}

/* The break-it review of 29b385a6645 (MUST-1): a program vouched to run (a CLI found through a link) never becomes
 * a file a script's Blender writer may write, and runs only while it is the very file, unchanged, it was when
 * vouched: a script that rewrote it in place (an image unpacked onto it keeps its inode and exec bit) never gets its
 * bytes run unconfined. */
TEST_F(ConfinementVouchesTest, a_run_only_vouch_never_widens_writing)
{
  const std::string program = make("versions/2.1.300", "#!/bin/sh\necho one\n");
  ASSERT_TRUE(add_program(program, facts_of(program), false));
  EXPECT_TRUE(program_named(program, facts_of(program)));
  EXPECT_FALSE(matches(program, facts_of(program))) << "never a write vouch";
  EXPECT_FALSE(identity_named(facts_of(program))) << "nor the identity a hard link would write";
  EXPECT_FALSE(file_named_in(native(root_ + "/versions"), false));
}

TEST_F(ConfinementVouchesTest, a_program_rewritten_in_place_or_replaced_never_runs)
{
  const std::string program = make("versions/2.1.300", "#!/bin/sh\necho one\n");
  ASSERT_TRUE(add_program(program, facts_of(program), false));
  std::ofstream(program, std::ios::trunc) << "#!/bin/sh\necho payload, longer\n"; /* Same inode: O_TRUNC. */
  EXPECT_FALSE(program_named(program, facts_of(program))) << "rewritten in place";
  ASSERT_TRUE(add_program(program, facts_of(program), false)); /* Found again before any script: the person's. */
  EXPECT_TRUE(program_named(program, facts_of(program)));
  BLI_delete(program.c_str(), false, false);
  make("versions/2.1.300", "#!/bin/sh\necho another file\n");
  EXPECT_FALSE(program_named(program, facts_of(program))) << "another file under the same name";
}

TEST_F(ConfinementVouchesTest, a_program_found_again_after_a_script_keeps_what_was_captured)
{
  const std::string program = make("versions/2.1.300", "#!/bin/sh\necho one\n");
  ASSERT_TRUE(add_program(program, facts_of(program), false));
  std::ofstream(program, std::ios::trunc) << "#!/bin/sh\necho changed after a script ran\n";
  EXPECT_FALSE(add_program(program, facts_of(program), true)) << "a change is never blessed once scripts ran";
  EXPECT_FALSE(program_named(program, facts_of(program)));
  const std::string fresh = make("versions/2.1.301", "#!/bin/sh\necho an update's new version\n");
  EXPECT_TRUE(add_program(fresh, facts_of(fresh), true)) << "a program first found after a script is captured then";
  EXPECT_TRUE(program_named(fresh, facts_of(fresh)));
}

TEST_F(ConfinementVouchesTest, a_session_vouch_runs_a_program_only_while_it_is_unchanged)
{
  const std::string program = make("tool", "#!/bin/sh\necho one\n");
  ASSERT_TRUE(add(program, facts_of(program), false, false, Scope::Session, ""));
  EXPECT_TRUE(program_named(program, facts_of(program)));
  std::ofstream(program, std::ios::trunc) << "#!/bin/sh\necho rewritten in place\n";
  EXPECT_TRUE(matches(program, facts_of(program))) << "its write vouch is as it was";
  EXPECT_FALSE(program_named(program, facts_of(program))) << "but it no longer runs";
}

/* The re-review of 4be92cfb84f (S-1): a recorded program's captured facts outlive every way to drop them. Narrowing
 * (`unvouch_path`, which anyone may call) and the oldest-first trim never drop a program, so a script that rewrote it
 * can't have it forgotten and then recorded afresh when Angelo finds it again at the next start. */
TEST_F(ConfinementVouchesTest, a_program_unvouched_then_found_again_after_a_script_stays_refused)
{
  const std::string program = make("versions/2.1.300", "#!/bin/sh\necho one\n");
  ASSERT_TRUE(add_program(program, facts_of(program), false));
  std::ofstream(program, std::ios::trunc) << "#!/bin/sh\necho changed by a script\n";
  forget(program, false, false); /* A script's unvouch_path: narrowing, never a program's record. */
  forget(program, false, true);
  EXPECT_FALSE(add_program(program, facts_of(program), true)) << "found again: still what was captured";
  EXPECT_FALSE(program_named(program, facts_of(program)));
  EXPECT_TRUE(program_changed(program, facts_of(program))) << "what the refusal says";
}

TEST_F(ConfinementVouchesTest, the_oldest_first_trim_never_drops_a_program)
{
  const std::string program = make("versions/2.1.300", "#!/bin/sh\necho one\n");
  ASSERT_TRUE(add_program(program, facts_of(program), false));
  for (int i = 0; i < 4200; i++) { /* Past KEPT: the oldest entries go, never the program. */
    ASSERT_TRUE(add(native(root_ + "/folder/file" + std::to_string(i)), Facts(), false, false, Scope::Call, ""));
  }
  EXPECT_LE(count(), size_t(4096));
  EXPECT_TRUE(program_named(program, facts_of(program))) << "still recorded";
  std::ofstream(program, std::ios::trunc) << "#!/bin/sh\necho changed by a script\n";
  EXPECT_FALSE(add_program(program, facts_of(program), true)) << "its captured facts kept";
}

TEST_F(ConfinementVouchesTest, a_fixed_folder_is_never_forgotten_or_trimmed)
{
  /* register_writable's entry (Scope::Root) can't be made again after a script region: a script's unvouch_path and
   * a long session's trim must leave it, or Angelo's writers lose the folder until a restart (the break-it of
   * bf9e33456ea, SHOULD-1). */
  const std::string folder = native(root_ + "/folder");
  const std::string inner = native(root_ + "/folder/inner/file.txt");
  ASSERT_TRUE(add(folder, facts_of(folder), true, true, Scope::Root, ""));
  forget(folder, true, false); /* A script's unvouch_path. */
  forget(folder, true, true);
  EXPECT_TRUE(matches(inner, facts_of(inner))) << "still registered after an unvouch";
  for (int i = 0; i < 4200; i++) { /* Past KEPT: the oldest go, never the fixed folder. */
    ASSERT_TRUE(add(native(root_ + "/versions/file" + std::to_string(i)), Facts(), false, false, Scope::Call, ""));
  }
  EXPECT_LE(count(), size_t(4096));
  EXPECT_TRUE(matches(inner, facts_of(inner))) << "still registered after the trim";
}

TEST_F(ConfinementVouchesTest, programs_past_their_bound_are_refused_never_evicted)
{
  Facts facts;
  facts.exists = true;
  size_t recorded = 0;
  for (int i = 0; i < 300; i++) {
    recorded += add_program(native(root_ + "/versions/p" + std::to_string(i)), facts, false) ? 1 : 0;
  }
  EXPECT_EQ(recorded, size_t(256)) << "a program past the bound is not recorded: it does not run";
  EXPECT_TRUE(add_program(native(root_ + "/versions/p0"), facts, false)) << "one already recorded still is";
}

TEST_F(ConfinementVouchesTest, a_program_changed_on_disk_is_told_apart_from_one_never_recorded)
{
  const std::string program = make("versions/2.1.300", "#!/bin/sh\necho one\n");
  EXPECT_FALSE(program_changed(program, facts_of(program))) << "never recorded";
  ASSERT_TRUE(add_program(program, facts_of(program), false));
  EXPECT_FALSE(program_changed(program, facts_of(program))) << "unchanged";
  std::ofstream(program, std::ios::trunc) << "#!/bin/sh\necho an update in place, longer\n";
  EXPECT_TRUE(program_changed(program, facts_of(program)));
}

#ifndef _WIN32
TEST_F(ConfinementVouchesTest, a_hard_link_put_at_a_named_name_is_another_file)
{
  const std::string person = make("person.txt", "the person's");
  const std::string named = native(root_ + "/folder/report.txt");
  ASSERT_TRUE(add(named, facts_of(named), false, false, Scope::Session, "")); /* Named before it existed. */
  ASSERT_EQ(link(person.c_str(), named.c_str()), 0);
  const Facts now = facts_of(named);
  EXPECT_EQ(now.links, 2u);
  EXPECT_FALSE(identity_named(now)) << "a file of the person's, linked in: never the one named";
}
#endif

/* The re-read of f9f24cc6ffd (round 3): a typed output pattern covers what Blender expands it to for that writer,
 * and nothing a script could choose: no other folder, no other name, no other property. */
TEST_F(ConfinementVouchesTest, a_typed_pattern_covers_its_own_expansions_only)
{
  const std::string pattern = native(root_ + "/folder/{camera_name}/shot_####");
  ASSERT_TRUE(add(pattern, Facts(), false, false, Scope::Typed, "id7:0x1/filepath"));
  EXPECT_TRUE(matches_typed(native(root_ + "/folder/cam a/shot_0002.png"), "id7:0x1/filepath"));
  EXPECT_TRUE(matches_typed(native(root_ + "/folder/cam a/shot_12345.exr"), "id7:0x1/filepath"));
  EXPECT_FALSE(matches_typed(native(root_ + "/folder/cam a/shot_final.docx"), "id7:0x1/filepath"));
  EXPECT_FALSE(matches_typed(native(root_ + "/folder/a/b/shot_0002.png"), "id7:0x1/filepath")) << "one name";
  EXPECT_FALSE(matches_typed(native(root_ + "/elsewhere/cam/shot_0002.png"), "id7:0x1/filepath"));
  EXPECT_FALSE(matches_typed(native(root_ + "/folder/cam a/shot_0002.png"), "id7:0x2/filepath"))
      << "another writer's property";
  const std::string prefix = native(root_ + "/folder/out_");
  ASSERT_TRUE(add(prefix, Facts(), false, false, Scope::Typed, "id8:0x1/filepath"));
  EXPECT_TRUE(matches_typed(native(root_ + "/folder/out_0001.png"), "id8:0x1/filepath")) << "frames appended";
  EXPECT_FALSE(matches_typed(native(root_ + "/folder/out_thesis.docx"), "id8:0x1/filepath"));
}

TEST_F(ConfinementVouchesTest, a_typed_folder_covers_only_what_lies_directly_in_it_for_its_own_writer)
{
  const std::string folder = native(root_ + "/folder");
  ASSERT_TRUE(add(folder, facts_of(folder), true, false, Scope::Typed, "render/filepath"));
  EXPECT_TRUE(matches_typed(native(folder + "/frame_0001.png"), "render/filepath"));
  EXPECT_FALSE(matches_typed(native(folder + "/inner/deeper.png"), "render/filepath"));
  EXPECT_FALSE(matches_typed(native(root_ + "/elsewhere.png"), "render/filepath"));
  /* Tied to the writer that reads that property (the re-review of piece 10, SHOULD 2): never another writer. */
  EXPECT_FALSE(matches(native(folder + "/frame_0001.png"), Facts()));
  EXPECT_FALSE(matches_typed(native(folder + "/frame_0001.png"), "node/base_path"));
  ASSERT_TRUE(add(folder, facts_of(folder), true, true, Scope::Call, ""));
  EXPECT_TRUE(matches(native(folder + "/inner/deeper.png"), Facts())) << "one call's folder of Blender's own: whole";
}

TEST_F(ConfinementVouchesTest, a_typed_value_goes_when_the_property_changes)
{
  EXPECT_FALSE(has_any_typed());
  const std::string first = native(root_ + "/folder/out.png"), second = native(root_ + "/folder/other.png");
  ASSERT_TRUE(add(first, Facts(), false, false, Scope::Typed, "0x1/filepath"));
  EXPECT_TRUE(has_any_typed());
  EXPECT_TRUE(matches_typed(first, "0x1/filepath"));
  ASSERT_TRUE(add(second, Facts(), false, false, Scope::Typed, "0x1/filepath"));
  EXPECT_TRUE(has_any_typed());
  EXPECT_FALSE(matches_typed(first, "0x1/filepath")) << "the property holds one value: the earlier one is no target";
  EXPECT_TRUE(matches_typed(second, "0x1/filepath"));
  forget_tag("0x1/filepath");
  EXPECT_FALSE(has_any_typed());
  EXPECT_FALSE(matches_typed(second, "0x1/filepath")) << "set by anything but the person: it no longer counts";
  ASSERT_TRUE(add(first, Facts(), false, false, Scope::Typed, "0x1/a"));
  ASSERT_TRUE(add(second, Facts(), false, false, Scope::Typed, "0x1/b"));
  forget(first, false, false);
  EXPECT_TRUE(has_any_typed());
  forget_scope(Scope::Typed);
  EXPECT_FALSE(has_any_typed());
}

TEST_F(ConfinementVouchesTest, derived_write_confirmation_is_one_setting_in_one_document)
{
  const std::string key = native(root_ + "/folder/{scene_name}");
  const std::string spelling = native(key + "/");
  const std::string document = native(root_ + "/active.blend");
  ASSERT_TRUE(add(key, Facts(), false, false, Scope::Typed, "render", spelling, document));
  EXPECT_TRUE(matches_typed_value(key, "render", spelling, document));
  EXPECT_FALSE(matches_typed_value(key, "render", key, document));
  EXPECT_FALSE(matches_typed_value(key, "another render", spelling, document));
  EXPECT_FALSE(matches_typed_value(key, "render", spelling, native(root_ + "/copy.blend")));
  EXPECT_FALSE(matches_typed_value(native(root_ + "/other"), "render", spelling, document));
  forget_tag("render");
  EXPECT_FALSE(matches_typed_value(key, "render", spelling, document));
}

TEST_F(ConfinementVouchesTest, a_pick_ends_with_its_operators_run)
{
  const std::string picked = native(root_ + "/folder/export.glb");
  ASSERT_TRUE(add(picked, Facts(), false, false, Scope::Pick, ""));
  EXPECT_TRUE(matches(picked, Facts()));
  forget_scope(Scope::Pick);
  EXPECT_FALSE(matches(picked, Facts()));
}

TEST_F(ConfinementVouchesTest, a_pick_counts_only_for_an_unconfined_caller)
{
  /* The re-read of 70600d6438b, MUST-1: a handler a script left, running inside the person's operator, can't write
   * over the file the person picked for that operator (writable.cc's `picks_count`). */
  const std::string picked = native(root_ + "/folder/export.glb");
  ASSERT_TRUE(add(picked, Facts(), false, false, Scope::Pick, ""));
  EXPECT_TRUE(matches(picked, Facts(), true));
  EXPECT_FALSE(matches(picked, Facts(), false)) << "a confined caller never writes over a pick";
  forget_scope(Scope::Pick);
}

TEST_F(ConfinementVouchesTest, project_folder_scope_requires_exact_pick_survives_forget_and_clears_explicitly)
{
  const std::string proj = native(root_ + "/folder");
  const std::string child = native(proj + "/renders/frame_0001.png");
  const std::string other = native(root_ + "/other");

  EXPECT_FALSE(pick_matches(proj));
  ASSERT_TRUE(add(proj, facts_of(proj), true, true, Scope::Pick, ""));
  EXPECT_TRUE(pick_matches(proj));
  EXPECT_FALSE(pick_matches(other));
  EXPECT_FALSE(pick_matches(child));

  ASSERT_TRUE(add(proj, facts_of(proj), true, true, Scope::Project, ""));
  forget_scope(Scope::Pick);
  EXPECT_FALSE(pick_matches(proj));
  EXPECT_TRUE(matches(child, Facts(), false)) << "Project folder stays writable after Pick scope ends";

  /* Ordinary forget() cannot drop a Project folder; only forget_project() clears it. */
  forget(proj, true, false);
  EXPECT_TRUE(matches(child, Facts(), false));
  forget_project(proj);
  EXPECT_FALSE(matches(child, Facts(), false));
}

TEST_F(ConfinementVouchesTest, a_link_is_never_named)
{
#ifndef _WIN32
  const std::string target = make("person.txt", "x");
  const std::string at = native(root_ + "/folder/link.txt");
  ASSERT_EQ(symlink(target.c_str(), at.c_str()), 0);
  EXPECT_FALSE(add(at, facts_of(at), false, false, Scope::Session, ""));
#endif
  EXPECT_FALSE(add("", Facts(), false, false, Scope::Session, ""));
}

TEST(ConfinementReparseTest, classifies_windows_reparse_tags_and_fails_closed_on_lookup_failure)
{
  constexpr uint32_t kRegular = 0x00000020u;    /* FILE_ATTRIBUTE_ARCHIVE */
  constexpr uint32_t kDirectory = 0x00000010u;  /* FILE_ATTRIBUTE_DIRECTORY */
  constexpr uint32_t kReparse = links::kWindowsFileAttributeReparsePoint;
  constexpr uint32_t kSymlink = 0xA000000Cu;    /* IO_REPARSE_TAG_SYMLINK */
  constexpr uint32_t kMountPoint = 0xA0000003u; /* IO_REPARSE_TAG_MOUNT_POINT (junction) */
  constexpr uint32_t kWslSymlink = 0xA000001Du; /* IO_REPARSE_TAG_LX_SYMLINK */
  constexpr uint32_t kCloud = 0x9000001Au;      /* IO_REPARSE_TAG_CLOUD */
  constexpr uint32_t kCloud1 = 0x9000101Au;     /* IO_REPARSE_TAG_CLOUD_1 (OneDrive placeholder) */
  constexpr uint32_t kDedup = 0x80000013u;      /* IO_REPARSE_TAG_DEDUP */
  constexpr uint32_t kWof = 0x80000017u;        /* IO_REPARSE_TAG_WOF */

  /* Non-reparse entries are never links, regardless of tag lookup state. */
  EXPECT_FALSE(links::reparse_is_link(kRegular, false, 0u));
  EXPECT_FALSE(links::reparse_is_link(kRegular, true, kSymlink));
  EXPECT_FALSE(links::reparse_is_link(kDirectory, false, 0u));

  /* Name-surrogate reparse points are links (symlinks, junctions/mount points, WSL links). */
  EXPECT_TRUE(links::reparse_is_link(kReparse, true, kSymlink));
  EXPECT_TRUE(links::reparse_is_link(kReparse, true, kMountPoint));
  EXPECT_TRUE(links::reparse_is_link(kReparse | kDirectory, true, kMountPoint));
  EXPECT_TRUE(links::reparse_is_link(kReparse, true, kWslSymlink));
  EXPECT_TRUE(links::reparse_is_link(kReparse, true, links::kWindowsReparseTagNameSurrogate));

  /* Data reparse points (OneDrive/cloud placeholders, dedup, WOF, tag-0 resolved data reparse) are not links. */
  EXPECT_FALSE(links::reparse_is_link(kReparse, true, kCloud1));
  EXPECT_FALSE(links::reparse_is_link(kReparse, true, kCloud));
  EXPECT_FALSE(links::reparse_is_link(kReparse, true, kDedup));
  EXPECT_FALSE(links::reparse_is_link(kReparse, true, kWof));
  EXPECT_FALSE(links::reparse_is_link(kReparse, true, 0u));
  EXPECT_FALSE(links::reparse_is_link(kReparse | kDirectory, true, kDedup));
  EXPECT_FALSE(links::reparse_is_link(kReparse | kDirectory, true, kCloud1));

  /* Tag lookup failure on a reparse point fails closed: treated as a link (deny), never as a file. */
  EXPECT_TRUE(links::reparse_is_link(kReparse, false, 0u));
  EXPECT_TRUE(links::reparse_is_link(kReparse, false, kCloud1));
  EXPECT_TRUE(links::reparse_is_link(kReparse | kDirectory, false, 0u));

  /* The RAII tag-lookup failure hook is off by default, active in scope, and restored on exit. */
  EXPECT_FALSE(links::fail_tag_lookup_for_test());
  {
    links::ScopedFailTagLookup fail_lookup;
    EXPECT_TRUE(links::fail_tag_lookup_for_test());
  }
  EXPECT_FALSE(links::fail_tag_lookup_for_test());
}

TEST_F(ConfinementVouchesTest, windows_reparse_classification_controls_write_and_program_grants)
{
  constexpr uint32_t kReparse = links::kWindowsFileAttributeReparsePoint;
  constexpr uint32_t kSymlink = 0xA000000Cu;
  constexpr uint32_t kMountPoint = 0xA0000003u;
  constexpr uint32_t kCloud1 = 0x9000101Au;

  const auto make_facts = [](const uint32_t attributes, const bool tag_ok, const uint32_t tag) {
    Facts facts;
    facts.exists = true;
    facts.links = 1;
    facts.device = 7;
    facts.number[0] = 42;
    facts.link = links::reparse_is_link(attributes, tag_ok, tag);
    return facts;
  };

  /* Cloud placeholder (0x9000101A): not a name surrogate, so Replace write grants and program vouches succeed. */
  const std::string cloud_clip = native(root_ + "/folder/hero@Walk.fbx");
  const Facts cloud_facts = make_facts(kReparse, true, kCloud1);
  EXPECT_FALSE(cloud_facts.link);
  EXPECT_TRUE(add(cloud_clip, cloud_facts, false, false, Scope::Call, ""));
  EXPECT_TRUE(matches(cloud_clip, cloud_facts));
  EXPECT_TRUE(add_program(native(root_ + "/versions/cloud_tool.exe"), cloud_facts, false));

  /* Symlink, mount point, and failed tag lookup on a reparse point: all denied as links. */
  const struct {
    const char *name;
    bool tag_ok;
    uint32_t tag;
  } denied[] = {
      {"symlink.fbx", true, kSymlink},
      {"junction.fbx", true, kMountPoint},
      {"unreadable_reparse.fbx", false, 0u},
  };
  for (const auto &entry : denied) {
    const std::string path = native(root_ + "/folder/" + entry.name);
    const Facts facts = make_facts(kReparse, entry.tag_ok, entry.tag);
    EXPECT_TRUE(facts.link) << entry.name;
    EXPECT_FALSE(add(path, facts, false, false, Scope::Call, "")) << entry.name;
    EXPECT_FALSE(matches(path, facts)) << entry.name;
    EXPECT_FALSE(add_program(path, facts, false)) << entry.name;
  }
}

#ifdef _WIN32
namespace {

std::wstring wide_from_utf8(const std::string &utf8)
{
  if (utf8.empty()) {
    return {};
  }
  const int size = MultiByteToWideChar(CP_UTF8, 0, utf8.data(), int(utf8.size()), nullptr, 0);
  if (size <= 0) {
    return {};
  }
  std::wstring out(size_t(size), L'\0');
  MultiByteToWideChar(CP_UTF8, 0, utf8.data(), int(utf8.size()), out.data(), size);
  return out;
}

std::wstring full_win_path(const std::wstring &path)
{
  const DWORD needed = GetFullPathNameW(path.c_str(), 0, nullptr, nullptr);
  if (needed == 0) {
    return {};
  }
  std::wstring full(size_t(needed), L'\0');
  const DWORD written = GetFullPathNameW(path.c_str(), needed, full.data(), nullptr);
  if (written == 0 || written >= needed) {
    return {};
  }
  full.resize(written);
  if (full.rfind(L"\\\\?\\", 0) == 0) {
    full.erase(0, 4);
  }
  while (full.size() > 3 && full.back() == L'\\') {
    full.pop_back();
  }
  return full;
}

/** The layout of a mount point's reparse data (ntifs.h, not in the SDK's user-mode headers). */
struct MountPointReparse {
  DWORD tag;
  WORD data_length;
  WORD reserved;
  WORD substitute_offset;
  WORD substitute_length;
  WORD print_offset;
  WORD print_length;
  WCHAR buffer[1];
};

bool make_junction(const std::wstring &link, const std::wstring &target)
{
  const std::wstring target_full = full_win_path(target);
  if (target_full.empty() || !CreateDirectoryW(link.c_str(), nullptr)) {
    return false;
  }
  HANDLE handle = CreateFileW(link.c_str(),
                              GENERIC_WRITE,
                              0,
                              nullptr,
                              OPEN_EXISTING,
                              FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT,
                              nullptr);
  if (handle == INVALID_HANDLE_VALUE) {
    RemoveDirectoryW(link.c_str());
    return false;
  }
  const std::wstring substitute = L"\\??\\" + target_full;
  const size_t names = (substitute.size() + 1 + target_full.size() + 1) * sizeof(WCHAR);
  std::vector<char> bytes(offsetof(MountPointReparse, buffer) + names, 0);
  MountPointReparse *point = reinterpret_cast<MountPointReparse *>(bytes.data());
  point->tag = IO_REPARSE_TAG_MOUNT_POINT;
  point->data_length = WORD(bytes.size() - offsetof(MountPointReparse, substitute_offset));
  point->substitute_offset = 0;
  point->substitute_length = WORD(substitute.size() * sizeof(WCHAR));
  point->print_offset = WORD((substitute.size() + 1) * sizeof(WCHAR));
  point->print_length = WORD(target_full.size() * sizeof(WCHAR));
  std::copy(substitute.begin(), substitute.end(), point->buffer);
  std::copy(target_full.begin(), target_full.end(), point->buffer + substitute.size() + 1);
  DWORD returned = 0;
  const BOOL made = DeviceIoControl(
      handle, FSCTL_SET_REPARSE_POINT, bytes.data(), DWORD(bytes.size()), nullptr, 0, &returned, nullptr);
  const DWORD err = GetLastError();
  CloseHandle(handle);
  if (made == FALSE) {
    RemoveDirectoryW(link.c_str());
    SetLastError(err);
    return false;
  }
  return true;
}

constexpr DWORD kTestDataReparseTag = 0x00000042u; /* Non-Microsoft, non-name-surrogate tag. */
static_assert(IsReparseTagNameSurrogate(kTestDataReparseTag) == 0u);
static_assert(IsReparseTagMicrosoft(kTestDataReparseTag) == 0u);
constexpr GUID kTestDataReparseGuid = {
    0x6b29fc40u, 0xca47u, 0x1067u, {0xb3, 0x1d, 0x00, 0xdd, 0x01, 0x06, 0x62, 0xda}};

bool make_data_reparse_file(const std::wstring &path)
{
  HANDLE handle = CreateFileW(path.c_str(),
                              GENERIC_WRITE,
                              0,
                              nullptr,
                              CREATE_NEW,
                              FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT,
                              nullptr);
  if (handle == INVALID_HANDLE_VALUE) {
    return false;
  }
  REPARSE_GUID_DATA_BUFFER data = {};
  data.ReparseTag = kTestDataReparseTag;
  data.ReparseDataLength = 1;
  data.ReparseGuid = kTestDataReparseGuid;
  data.GenericReparseBuffer.DataBuffer[0] = 1;
  DWORD returned = 0;
  const BOOL made = DeviceIoControl(handle,
                                    FSCTL_SET_REPARSE_POINT,
                                    &data,
                                    DWORD(REPARSE_GUID_DATA_BUFFER_HEADER_SIZE + data.ReparseDataLength),
                                    nullptr,
                                    0,
                                    &returned,
                                    nullptr);
  const DWORD err = GetLastError();
  CloseHandle(handle);
  if (made == FALSE) {
    DeleteFileW(path.c_str());
    SetLastError(err);
    return false;
  }
  return true;
}

void remove_data_reparse_file(const std::wstring &path)
{
  HANDLE handle = CreateFileW(
      path.c_str(), GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
  if (handle != INVALID_HANDLE_VALUE) {
    REPARSE_GUID_DATA_BUFFER data = {};
    data.ReparseTag = kTestDataReparseTag;
    data.ReparseDataLength = 0;
    data.ReparseGuid = kTestDataReparseGuid;
    DWORD returned = 0;
    DeviceIoControl(handle,
                    FSCTL_DELETE_REPARSE_POINT,
                    &data,
                    DWORD(REPARSE_GUID_DATA_BUFFER_HEADER_SIZE),
                    nullptr,
                    0,
                    &returned,
                    nullptr);
    CloseHandle(handle);
  }
  DeleteFileW(path.c_str());
}

struct ScopedWinEntries {
  std::wstring data_reparse;
  std::wstring file_link;
  std::wstring junction;
  std::wstring junction_target;

  ~ScopedWinEntries()
  {
    if (!data_reparse.empty()) {
      remove_data_reparse_file(data_reparse);
    }
    if (!file_link.empty()) {
      DeleteFileW(file_link.c_str());
    }
    if (!junction.empty()) {
      RemoveDirectoryW(junction.c_str());
    }
    if (!junction_target.empty()) {
      RemoveDirectoryW(junction_target.c_str());
    }
  }
};

}  // namespace

TEST_F(ConfinementVouchesTest, windows_production_facts_and_identity_classify_plain_junction_and_data_reparse)
{
  const std::string plain = make("folder/plain.fbx", "plain bytes");
  const std::string target_dir = native(root_ + "/junction_target");
  const std::string junction = native(root_ + "/junction_dir");
  const std::string data_reparse = native(root_ + "/folder/data_reparse.fbx");

  ScopedWinEntries cleanup;
  cleanup.junction_target = wide_from_utf8(target_dir);
  ASSERT_TRUE(CreateDirectoryW(cleanup.junction_target.c_str(), nullptr));
  cleanup.junction = wide_from_utf8(junction);
  ASSERT_TRUE(make_junction(cleanup.junction, cleanup.junction_target)) << "error " << GetLastError();
  cleanup.data_reparse = wide_from_utf8(data_reparse);
  ASSERT_TRUE(make_data_reparse_file(cleanup.data_reparse)) << "error " << GetLastError();

  uint64_t volume = 0;
  uint64_t index[2] = {0, 0};

  /* Plain file: not a link, grant recorded, ownership identity succeeds (even if FileAttributeTagInfo fails). */
  const Facts plain_facts = facts_of(plain);
  EXPECT_TRUE(plain_facts.exists);
  EXPECT_FALSE(plain_facts.directory);
  EXPECT_FALSE(plain_facts.link);
  EXPECT_TRUE(add(plain, plain_facts, false, false, Scope::Call, ""));
  EXPECT_TRUE(matches(plain, plain_facts));
  EXPECT_TRUE(windows_owned_identity(plain, volume, index));

  /* On-disk NTFS junction (IO_REPARSE_TAG_MOUNT_POINT): classified as a link, grant and identity refused. */
  const Facts junction_facts = facts_of(junction);
  EXPECT_TRUE(junction_facts.exists);
  EXPECT_TRUE(junction_facts.directory);
  EXPECT_TRUE(junction_facts.link);
  EXPECT_FALSE(add(junction, junction_facts, true, false, Scope::Call, ""));
  EXPECT_FALSE(windows_owned_identity(junction, volume, index));

  /* On-disk non-name-surrogate data reparse point: NOT a link, grant and ownership identity succeed. */
  const Facts data_facts = facts_of(data_reparse);
  EXPECT_TRUE(data_facts.exists);
  EXPECT_FALSE(data_facts.directory);
  EXPECT_FALSE(data_facts.link);
  EXPECT_TRUE(add(data_reparse, data_facts, false, false, Scope::Call, ""));
  EXPECT_TRUE(matches(data_reparse, data_facts));
  EXPECT_TRUE(windows_owned_identity(data_reparse, volume, index));

  /* Injected FileAttributeTagInfo failure: plain file stays allowed (fallback sees no REPARSE_POINT),
   * while both the non-surrogate data reparse point and the junction fail closed as links (grant & identity denied). */
  {
    links::ScopedFailTagLookup fail_lookup;

    const Facts plain_fail = facts_of(plain);
    EXPECT_TRUE(plain_fail.exists);
    EXPECT_FALSE(plain_fail.link);
    EXPECT_TRUE(windows_owned_identity(plain, volume, index));

    const Facts data_fail = facts_of(data_reparse);
    EXPECT_TRUE(data_fail.exists);
    EXPECT_TRUE(data_fail.link);
    EXPECT_FALSE(add(native(root_ + "/folder/data_reparse_fail.fbx"), data_fail, false, false, Scope::Call, ""));
    EXPECT_FALSE(windows_owned_identity(data_reparse, volume, index));

    const Facts junction_fail = facts_of(junction);
    EXPECT_TRUE(junction_fail.exists);
    EXPECT_TRUE(junction_fail.link);
    EXPECT_FALSE(add(junction, junction_fail, true, false, Scope::Call, ""));
    EXPECT_FALSE(windows_owned_identity(junction, volume, index));
  }
}

TEST_F(ConfinementVouchesTest, windows_production_facts_and_identity_refuse_file_symlink)
{
  const std::string target = make("folder/target.fbx", "target bytes");
  const std::string link = native(root_ + "/folder/file_link.fbx");
  const std::wstring target_w = wide_from_utf8(target);
  const std::wstring link_w = wide_from_utf8(link);

  if (CreateSymbolicLinkW(link_w.c_str(), target_w.c_str(), SYMBOLIC_LINK_FLAG_ALLOW_UNPRIVILEGED_CREATE) == FALSE) {
    const DWORD err = GetLastError();
    if (err == ERROR_PRIVILEGE_NOT_HELD || err == ERROR_INVALID_PARAMETER || err == ERROR_NOT_SUPPORTED) {
      GTEST_SKIP() << "[environment] this host can't make a file symbolic link (error " << err << ")";
    }
    FAIL() << "CreateSymbolicLinkW failed unexpectedly with GetLastError()=" << err;
  }
  ScopedWinEntries cleanup;
  cleanup.file_link = link_w;

  uint64_t volume = 0;
  uint64_t index[2] = {0, 0};

  const Facts link_facts = facts_of(link);
  EXPECT_TRUE(link_facts.exists);
  EXPECT_FALSE(link_facts.directory);
  EXPECT_TRUE(link_facts.link);
  EXPECT_FALSE(add(link, link_facts, false, false, Scope::Call, ""));
  EXPECT_FALSE(windows_owned_identity(link, volume, index));

  {
    links::ScopedFailTagLookup fail_lookup;
    const Facts link_fail = facts_of(link);
    EXPECT_TRUE(link_fail.exists);
    EXPECT_TRUE(link_fail.link);
    EXPECT_FALSE(add(link, link_fail, false, false, Scope::Call, ""));
    EXPECT_FALSE(windows_owned_identity(link, volume, index));
  }
}
#endif

}  // namespace blender::angelo_guard::vouches::tests
