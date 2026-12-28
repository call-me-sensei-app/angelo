/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The record of what scripts changed (`bpy_angelo_guard_confine_changes`): files, never ancestry; a folder only
 * moved, linked or filled past `COMPACT_CHILDREN`; a rename or copy elsewhere still the script's; a record whose
 * volume is away kept; forgetting a folder; failing closed.
 */

#include "testing/testing.h"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>
#include <thread>

#include "BLI_fileops.hh"
#include "BLI_tempfile.hh"

#include "bpy_angelo_guard_confine_changes.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_test_names.hh"

namespace blender::angelo_guard::tests {

class ConfinementChangesTest : public testing::Test {
 protected:
  std::string root_, secret_, plain_, trusted_, record_;
  Folders folders_;

  void SetUp() override
  {
    char temp[1024];
    BLI_temp_directory_path_get(temp, sizeof(temp));
    std::string base(temp);
    if (!base.empty() && base.back() != '/' && base.back() != '\\') {
      base += '/';
    }
    root_ = *resolve(base) + "/angelo-confine-changes-" + unique_test_name();
    secret_ = root_ + "/State Folder";
    plain_ = root_ + "/plain";
    trusted_ = root_ + "/installed";
    BLI_dir_create_recursive(secret_.c_str());
    BLI_dir_create_recursive(plain_.c_str());
    BLI_dir_create_recursive(trusted_.c_str());
    folders_.private_roots.add(secret_);
    folders_.trusted_roots.add(trusted_);
    record_ = secret_ + "/angelo_agent_changed.txt";
    changes_record_set(record_);
  }

  void TearDown() override
  {
    changes_record_set("");
    changes_reset();
    BLI_delete(root_.c_str(), true, true);
  }

  /** A confined write of `text` to `path`, as the hook judges it and the file is then written. */
  void script_writes(const std::string &path, const std::string &text)
  {
    ASSERT_EQ(folders_.judge(path, true), Refusal::None);
    std::ofstream(path, std::ios::binary) << text;
  }
  void script_makes_folder(const std::string &path)
  {
    ASSERT_EQ(folders_.judge(path, true, -1, false, Change::Metadata), Refusal::None);
    BLI_dir_create_recursive(path.c_str());
  }
  static void person_writes(const std::string &path, const std::string &text)
  {
    std::ofstream(path, std::ios::binary) << text;
  }
  /** A path as C writes it in the record: the platform's own separator (a record line is never rewritten). */
  static std::string native(std::string path)
  {
#ifdef _WIN32
    for (char &c : path) {
      c = c == '/' ? '\\' : c;
    }
#endif
    return path;
  }
  bool made(const std::string &path)
  {
    return folders_.agent_made(path);
  }
  std::string record_text()
  {
    std::ifstream in(record_, std::ios::binary);
    return std::string(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
  }
};

TEST_F(ConfinementChangesTest, files_not_ancestry)
{
  const std::string project = plain_ + "/project";
  script_makes_folder(project + "/addon");
  ASSERT_EQ(folders_.judge(project, true, -1, false, Change::Metadata), Refusal::None); /* chmod, utime */
  script_writes(project + "/agent_tool.py", "x = 1");
  changes_settle();
  person_writes(project + "/addon/__init__.py", "y = 22");
  person_writes(project + "/mine.py", "z = 333");
  EXPECT_TRUE(made(project + "/agent_tool.py"));
  EXPECT_FALSE(made(project + "/addon/__init__.py")); /* The person's add-on in a folder a script made. */
  EXPECT_FALSE(made(project + "/mine.py"));
  EXPECT_EQ(record_text().find(project + "/addon\n"), std::string::npos);
}

TEST_F(ConfinementChangesTest, moved_or_linked_folder_counts)
{
  const std::string from = plain_ + "/person-folder", to = plain_ + "/moved-folder";
  BLI_dir_create_recursive(from.c_str());
  person_writes(from + "/m.py", "q = 1");
  ASSERT_EQ(folders_.judge(to, true, -1, false, Change::Moved), Refusal::None);
  ASSERT_EQ(std::rename(from.c_str(), to.c_str()), 0);
  changes_settle();
  EXPECT_TRUE(made(to + "/m.py"));
  EXPECT_FALSE(made(plain_ + "/other.py"));
}

TEST_F(ConfinementChangesTest, compaction_bounds_the_record)
{
  const std::string many = plain_ + "/many";
  script_makes_folder(many);
  for (int i = 0; i < int(COMPACT_CHILDREN) + 44; i++) {
    script_writes(many + "/f" + std::to_string(i) + ".txt", "data " + std::to_string(i));
  }
  changes_settle();
  EXPECT_LE(changes_paths_count(), size_t(2));
  EXPECT_EQ(record_text().find(many + "/f0.txt"), std::string::npos); /* The file holds the compaction too. */
  person_writes(many + "/later.py", "w = 1");
  EXPECT_TRUE(made(many + "/later.py")); /* The folder a script filled is recorded whole. */
  /* A folder that holds one of Angelo's roots is never recorded whole. */
  for (int i = 0; i < int(COMPACT_CHILDREN) + 10; i++) {
    script_writes(root_ + "/top" + std::to_string(i) + ".txt", "t" + std::to_string(i));
  }
  changes_settle();
  person_writes(root_ + "/person.py", "p = 1");
  EXPECT_FALSE(made(root_ + "/person.py"));
}

TEST_F(ConfinementChangesTest, rename_and_copy_stay_the_scripts)
{
  const std::string written = plain_ + "/agent.py", big = plain_ + "/big.py";
  script_writes(written, "print('agent')\n");
  std::string bulk(3 * EDGE_BYTES + 17, 'a');
  bulk.back() = 'z';
  script_writes(big, bulk);
  changes_settle();
  const std::string elsewhere = root_ + "/elsewhere";
  BLI_dir_create_recursive(elsewhere.c_str());
  ASSERT_EQ(std::rename(written.c_str(), (elsewhere + "/renamed.py").c_str()), 0); /* Unconfined: unrecorded. */
  EXPECT_TRUE(made(elsewhere + "/renamed.py"));                                     /* By identity. */
  person_writes(elsewhere + "/copy.py", "print('agent')\n");
  EXPECT_TRUE(made(elsewhere + "/copy.py")); /* By content. */
  person_writes(elsewhere + "/same_size.py", "print('human')\n");
  EXPECT_FALSE(made(elsewhere + "/same_size.py"));
  person_writes(elsewhere + "/big_copy.py", bulk);
  EXPECT_TRUE(made(elsewhere + "/big_copy.py"));
  std::string other = bulk;
  other.back() = 'y';
  person_writes(elsewhere + "/big_other.py", other);
  EXPECT_FALSE(made(elsewhere + "/big_other.py"));
  person_writes(trusted_ + "/copy.py", "print('agent')\n"); /* Installed code is installed, whatever its bytes. */
  EXPECT_FALSE(made(trusted_ + "/copy.py"));
  /* A later session still knows the content of a file renamed away. */
  changes_record_set(record_);
  EXPECT_TRUE(made(elsewhere + "/copy.py"));
}

TEST_F(ConfinementChangesTest, pruning_keeps_a_missing_volume)
{
  const std::optional<Identity> here = entry_identity(plain_);
  ASSERT_TRUE(here.has_value());
  /* A record line of the current format holds the key C writes (resolved; on Windows and macOS lowercased, with the
   * platform's separator): the test writes those lines by hand below. The earlier format is re-keyed on load. */
  const auto recorded = [](const std::string &path) { return key(*resolve(path)); };
  const std::string away = recorded(plain_ + "/away/x.py"), gone = recorded(plain_ + "/gone.py");
  const std::string kept = native(plain_ + "/kept.py"), folder = native(plain_ + "/legacy-folder");
  person_writes(kept, "k = 1");
  BLI_dir_create_recursive(folder.c_str());
  {
    std::ofstream out(record_, std::ios::binary);
    out << "F\t" << (here->first + 1) << "\t" << away << "\n"; /* Its volume is not here now. */
    out << "F\t" << here->first << "\t" << gone << "\n";      /* Gone from a volume that is here. */
    out << kept << "\n" << folder << "\n";                      /* The earlier format. */
  }
  changes_record_set(record_);
  EXPECT_TRUE(made(away));
  EXPECT_FALSE(made(gone));
  EXPECT_TRUE(made(kept));
  EXPECT_FALSE(made(folder + "/person.py")); /* A folder the earlier format recorded is no file. */
  const std::string text = record_text();
  EXPECT_NE(text.find(away), std::string::npos);
  EXPECT_EQ(text.find(gone), std::string::npos);
  EXPECT_NE(text.find("C\t"), std::string::npos); /* The kept file's identity and digest, taken now. */
}

TEST_F(ConfinementChangesTest, odd_names_survive_the_record)
{
#ifdef _WIN32
  /* Windows names hold no tab or line break: the escape itself (`%41` is never read back as `A`) still counts. */
  const std::string odd = plain_ + "/a%41b%25c.py", decoded = plain_ + "/aAb%c.py";
#else
  const std::string odd = plain_ + "/a\tb%41\nc.py", decoded = plain_ + "/a";
#endif
  script_writes(odd, "o = 1");
  changes_settle();
  changes_record_set(record_); /* A later session reads it back. */
  EXPECT_TRUE(made(odd));
  EXPECT_FALSE(made(decoded));
}

TEST_F(ConfinementChangesTest, forget_a_folder)
{
  const std::string project = plain_ + "/forget-me";
  script_makes_folder(project);
  script_writes(project + "/tool.py", "t = 'tool'");
  changes_settle();
  EXPECT_TRUE(made(project + "/tool.py"));
  EXPECT_GT(changes_forget(key(project)), 0);
  EXPECT_FALSE(made(project + "/tool.py"));
  person_writes(plain_ + "/copy.py", "t = 'tool'");
  EXPECT_TRUE(made(plain_ + "/copy.py")); /* A copy elsewhere is not forgotten: only that folder's files are. */
  changes_record_set(record_);
  EXPECT_FALSE(made(project + "/tool.py")); /* And stays forgotten. */
  EXPECT_TRUE(made(plain_ + "/copy.py"));
}

TEST_F(ConfinementChangesTest, a_later_write_through_a_kept_handle_is_recorded)
{
  const std::string kept = plain_ + "/kept.py";
  script_writes(kept, "k = 1");
  changes_settle(); /* The region that opened it ends: its content then is recorded. */
  person_writes(kept, "k = 'written later'"); /* Through the handle the script kept open: no event. */
  changes_settle(); /* A later step's region ends. */
  person_writes(plain_ + "/copy-of-kept.py", "k = 'written later'");
  EXPECT_TRUE(made(plain_ + "/copy-of-kept.py")); /* The content the script left is the script's wherever it goes. */
}

#ifndef _WIN32
TEST_F(ConfinementChangesTest, forget_follows_no_link)
{
  const std::string elsewhere = plain_ + "/elsewhere.py";
  script_writes(elsewhere, "e = 'elsewhere'");
  changes_settle();
  const std::string project = plain_ + "/forget-links";
  std::filesystem::create_directories(project);
  std::filesystem::create_symlink(elsewhere, project + "/link.py"); /* The person's folder holds only a link. */
  changes_forget(key(project));
  EXPECT_TRUE(made(elsewhere)); /* Forgetting a folder never reaches a file a link in it names. */
}

TEST_F(ConfinementChangesTest, a_link_a_script_put_on_the_way_is_known_by_its_name)
{
  /* What `register_writable` asks of each folder on the way (bpy_angelo_guard_confine_writable.cc): the record knows a
   * link by its own name, and resolving it would follow it to a target nobody recorded (the review of 9533c52a698,
   * NIT-1). */
  const std::string target = plain_ + "/persons-folder";
  std::filesystem::create_directories(target);
  const std::string link = plain_ + "/library";
  ASSERT_EQ(folders_.judge(link, true, -1, false, Change::Linked), Refusal::None);
  std::filesystem::create_directory_symlink(target, link);
  changes_settle();
  EXPECT_TRUE(folders_.script_changed(link));
  EXPECT_FALSE(folders_.script_changed(target));            /* The person's folder it names stays theirs. */
  EXPECT_FALSE(folders_.script_changed(plain_));
}
#endif

TEST_F(ConfinementChangesTest, first_read_and_updates_require_exclusive_record_access)
{
  const std::string lock = record_ + ".lock";
  ASSERT_TRUE(BLI_dir_create_recursive(lock.c_str()));
  EXPECT_TRUE(changes_unreadable());
  EXPECT_EQ(changes_made(plain_, [] { return false; }), Made::Unknown);
  EXPECT_FALSE(changes_note(plain_, Change::Named, {}));
  EXPECT_FALSE(std::filesystem::exists(record_));

  ASSERT_EQ(BLI_delete(lock.c_str(), true, false), 0);
  EXPECT_FALSE(changes_unreadable());
  ASSERT_TRUE(changes_note(plain_ + "/sample", Change::Named, {}));
  const std::string saved = record_text();
  EXPECT_FALSE(saved.empty());

  ASSERT_EQ(BLI_delete(lock.c_str(), false, false), 0);
  ASSERT_TRUE(BLI_dir_create_recursive(lock.c_str()));
  EXPECT_FALSE(changes_note(plain_ + "/other", Change::Named, {}));
  EXPECT_EQ(changes_forget(plain_), -1);
  EXPECT_EQ(record_text(), saved);
}

TEST_F(ConfinementChangesTest, failed_settle_retries_when_the_lock_is_available)
{
  const std::string sample = plain_ + "/sample";
  const std::string lock = record_ + ".lock";
  ASSERT_TRUE(changes_note(sample, Change::Content, {}));
  std::ofstream(sample, std::ios::binary) << "sample bytes";
  const std::string before = record_text();
  ASSERT_EQ(BLI_delete(lock.c_str(), false, false), 0);
  ASSERT_TRUE(BLI_dir_create_recursive(lock.c_str()));
  changes_settle();
  EXPECT_TRUE(changes_unreadable());
  EXPECT_EQ(changes_wrote(sample), Made::Unknown);
  EXPECT_FALSE(changes_note(sample + "2", Change::Named, {}));
  EXPECT_EQ(record_text(), before);

  ASSERT_EQ(BLI_delete(lock.c_str(), true, false), 0);
  changes_settle();
  EXPECT_FALSE(changes_unreadable());
  EXPECT_EQ(changes_content_count(), 1u);
  EXPECT_EQ(changes_wrote(sample), Made::Yes);
  EXPECT_NE(record_text(), before);
  changes_record_set(record_);
  EXPECT_EQ(changes_wrote(sample), Made::Yes);
  EXPECT_EQ(changes_content_count(), 1u);
}

TEST_F(ConfinementChangesTest, exclusive_lock_blocks_contention_and_handoffs_cleanly)
{
  const std::string lock_path = record_ + ".lock";
  RecordFileLock holder;
  ASSERT_TRUE(holder.acquire(lock_path, 500));

  /* A second handle refuses promptly after its bounded timeout (verifies non-blocking LockFileEx/flock). */
  RecordFileLock contender;
  const auto t0 = std::chrono::steady_clock::now();
  EXPECT_FALSE(contender.acquire(lock_path, 120));
  const auto elapsed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                              std::chrono::steady_clock::now() - t0)
                              .count();
  EXPECT_GE(elapsed_ms, 80);
  EXPECT_LT(elapsed_ms, 1500);

  /* A waiting writer proceeds cleanly as soon as the holder releases the lock. */
  std::thread releaser([&] {
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    holder.release();
  });
  EXPECT_TRUE(changes_note(plain_ + "/after_release", Change::Named, {}));
  releaser.join();
  EXPECT_EQ(changes_made(plain_ + "/after_release", [] { return false; }), Made::Yes);
}

TEST_F(ConfinementChangesTest, same_second_same_size_external_rewrite_is_detected)
{
  const std::string first = plain_ + "/alpha.py";
  const std::string second = plain_ + "/bravo.py";
  person_writes(first, "x = 1");
  person_writes(second, "x = 2");
  ASSERT_TRUE(changes_note(first, Change::Named, {}));
  EXPECT_EQ(changes_made(first, [] { return false; }), Made::Yes);
  EXPECT_EQ(changes_made(second, [] { return false; }), Made::No);

  /* Replace the record atomically with an equal-length entry for `second` within the same second. */
  const std::string original = record_text();
  std::string replaced = original;
  const size_t pos = replaced.find("alpha.py");
  ASSERT_NE(pos, std::string::npos);
  replaced.replace(pos, 8, "bravo.py");
  ASSERT_EQ(replaced.size(), original.size());
  {
    RecordFileLock lock;
    ASSERT_TRUE(lock.acquire(record_ + ".lock", 500));
    const std::string tmp = record_ + ".ext";
    std::ofstream(tmp, std::ios::binary) << replaced;
    ASSERT_TRUE(replace_ungated(tmp, record_));
  }
  EXPECT_EQ(changes_wrote(second), Made::No);
  EXPECT_EQ(changes_made(second, [] { return false; }), Made::Yes);
  EXPECT_EQ(changes_made(first, [] { return false; }), Made::No);
}

TEST_F(ConfinementChangesTest, settle_restores_in_flight_write_pruned_by_concurrent_startup)
{
  const std::string in_flight = plain_ + "/in_flight.py";
  ASSERT_TRUE(changes_note(in_flight, Change::Content, {}));
  /* Simulate a second Angelo process starting up in the window before `in_flight.py` exists on disk,
   * pruning the not-yet-created path and rewriting the shared record cleanly without it. */
  {
    RecordFileLock lock;
    ASSERT_TRUE(lock.acquire(record_ + ".lock", 500));
    const std::string tmp = record_ + ".pruned";
    std::ofstream(tmp, std::ios::binary) << "";
    ASSERT_TRUE(replace_ungated(tmp, record_));
  }
  /* Now the confined script writes the file and settles: both path and content digest must be restored. */
  std::ofstream(in_flight, std::ios::binary) << "in_flight = 42\n";
  changes_settle();
  EXPECT_FALSE(changes_unreadable());
  EXPECT_EQ(changes_made(in_flight, [] { return false; }), Made::Yes);
  EXPECT_EQ(changes_wrote(in_flight), Made::Yes);

  changes_record_set(record_);
  EXPECT_EQ(changes_made(in_flight, [] { return false; }), Made::Yes);
  EXPECT_EQ(changes_wrote(in_flight), Made::Yes);
}

TEST_F(ConfinementChangesTest, fails_closed_and_recovers)
{
  /* A folder at the record's path: unreadable and unwritable whoever runs the test (root ignores modes). */
  script_writes(plain_ + "/a.py", "a = 1");
  changes_settle();
  const std::string aside = record_ + ".aside";
  ASSERT_EQ(std::rename(record_.c_str(), aside.c_str()), 0);
  ASSERT_TRUE(BLI_dir_create_recursive(record_.c_str()));
  person_writes(plain_ + "/person.py", "p = 1");
  person_writes(trusted_ + "/installed.py", "i = 1");
  EXPECT_EQ(folders_.judge(plain_ + "/b.py", true), Refusal::Private); /* Unrecordable: refused. */
  EXPECT_TRUE(judged_unrecorded);
  EXPECT_TRUE(made(plain_ + "/person.py")); /* Unreadable: only installed code loads. */
  EXPECT_FALSE(made(trusted_ + "/installed.py"));
  changes_record_set(record_); /* A later session that finds it so. */
  EXPECT_TRUE(made(plain_ + "/person.py"));
  BLI_delete(record_.c_str(), true, false);
  ASSERT_EQ(std::rename(aside.c_str(), record_.c_str()), 0);
  std::this_thread::sleep_for(std::chrono::milliseconds(FRESH_MS + 50)); /* A load looks again after this. */
  EXPECT_FALSE(made(plain_ + "/person.py")); /* Readable again: recovered. */
  EXPECT_TRUE(made(plain_ + "/a.py"));
}

TEST_F(ConfinementChangesTest, script_wrote_ignores_byte_equal_persons_file)
{
  const std::string persons = plain_ + "/persons_doc.blend";
  const std::string scripts = plain_ + "/scripts_backup.blend";
  const std::string payload = "BLENDER-v503 identical document bytes";
  person_writes(persons, payload);
  script_writes(scripts, payload);
  changes_settle();
  /* `agent_made` matches by bytes (so copied script code stays confined), whereas `script_wrote`
   * judges document authorship by file identity and path only: the person's original stays theirs. */
  EXPECT_TRUE(made(scripts));
  EXPECT_TRUE(made(persons));
  EXPECT_TRUE(folders_.script_wrote(scripts));
  EXPECT_FALSE(folders_.script_wrote(persons));
}

}  // namespace blender::angelo_guard::tests
