/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The authority's ledger, scopes and digests, with the clock in the test's hands. Split from the
 * core's tests (500-line rule) in 2.2.0.
 */

#include "testing/testing.h"

#include <limits>
#include <thread>

#include "bpy_angelo_guard_authority_core.hh"
#include "bpy_angelo_guard_authority_test_fixture.hh"

namespace blender::angelo_guard::tests {

TEST_F(AuthorityTest, TheLedgerWidensOnlyInsideAGrantScopeAndAlwaysNarrows)
{
  EXPECT_TRUE(a.define("always_allow", Value(false)));
  EXPECT_FALSE(a.define("always_allow", Value(true))) << "defined once; its narrow value is fixed";
  EXPECT_EQ(a.set("always_allow", "on", Value(true), false), SetResult::Refused);
  EXPECT_FALSE(a.get("always_allow", "on").has_value());
  EXPECT_EQ(a.set("always_allow", "on", Value(true), true), SetResult::Set);
  EXPECT_EQ(std::get<bool>(*a.get("always_allow", "on")), true);
  EXPECT_EQ(a.set("always_allow", "on", Value(true), false), SetResult::Unchanged);
  EXPECT_EQ(a.set("always_allow", "on", Value(false), false), SetResult::Set) << "narrowing";
  EXPECT_EQ(a.set("missing", "on", Value(true), true), SetResult::UnknownNamespace);
}

TEST_F(AuthorityTest, RemovingAKeyAlwaysNarrows)
{
  a.define("approved_calls", Value());
  ASSERT_EQ(a.set("approved_calls", "chat/1", Value(std::string("digest")), true), SetResult::Set);
  EXPECT_TRUE(a.remove("approved_calls", "chat/1"));
  EXPECT_FALSE(a.get("approved_calls", "chat/1").has_value());
  EXPECT_FALSE(a.remove("approved_calls", "chat/1"));
}

TEST_F(AuthorityTest, AValueOfAnotherTypeThanTheNarrowOneIsWidening)
{
  a.define("approval", Value(std::string("ASK")));
  EXPECT_EQ(a.set("approval", "chat", Value(std::string("ASK")), false), SetResult::Set);
  EXPECT_EQ(a.set("approval", "chat", Value(std::string("AUTO_BOUNDED")), false),
            SetResult::Refused);
  EXPECT_EQ(a.set("approval", "chat", Value(int64_t(0)), false), SetResult::Refused);
}

TEST_F(AuthorityTest, TheLedgerIsBounded)
{
  a.define("many", Value(false));
  for (int i = 0; i < MAX_LEDGER_KEYS; i++) {
    ASSERT_EQ(a.set("many", std::to_string(i), Value(false), false), SetResult::Set);
  }
  EXPECT_EQ(a.set("many", "one more", Value(false), false), SetResult::Full);
  EXPECT_EQ(a.set("many", "0", Value(true), true), SetResult::Set) << "an existing key changes";
  EXPECT_EQ(a.set("many", std::string(MAX_TEXT + 1, 'k'), Value(false), false), SetResult::Full);
}

TEST_F(AuthorityTest, ItemsAreSortedByKey)
{
  a.define("trust", Value(false));
  a.set("trust", "b", Value(true), true);
  a.set("trust", "a", Value(true), true);
  const auto items = a.items("trust");
  ASSERT_EQ(items.size(), 2);
  EXPECT_EQ(items[0].first, "a");
  EXPECT_EQ(items[1].first, "b");
}

class AdmitTest : public AuthorityTest {
 protected:
  void SetUp() override
  {
    a.define_standard();
  }
};

TEST_F(AdmitTest, NothingIsAdmittedByDefault)
{
  EXPECT_FALSE(a.admits("chat1/call1", "aa"));
  EXPECT_FALSE(a.admits("", "aa"));
  EXPECT_FALSE(a.admits("chat1/call1", ""));
}

TEST_F(AdmitTest, AnApprovedScriptRunsOnceAndOnlyItsExactText)
{
  a.set(APPROVED_SCRIPTS, "chat1/call1", Value(std::string("aa")), true);
  EXPECT_FALSE(a.admits("chat1/call1", "bb")) << "another text";
  EXPECT_FALSE(a.admits("chat1/call2", "aa")) << "another call";
  EXPECT_TRUE(a.admits("chat1/call1", "aa"));
  EXPECT_FALSE(a.admits("chat1/call1", "aa")) << "consumed";
}

TEST_F(AdmitTest, AStandingConsentAloneAdmitsNothing)
{
  /* Angelo reads them and writes the approval when they cover a script; a script one must not
   * cover (it touches preferences or Angelo itself) still asks. */
  a.set(TRUSTED_CHATS, "chat1", Value(true), true);
  a.set(ALWAYS_ALLOW, "on", Value(true), true);
  a.set(CHAT_CLIENTS, "chat1", Value(std::string("cursor")), true);
  a.set(REVIEWED_SCRIPTS, "project/aa", Value(true), true);
  EXPECT_FALSE(a.admits("chat1/call1", "aa"));
}

TEST_F(AdmitTest, AContextFolderIsAttachedOnlyInAScope)
{
  /* Folder as context (2.1.0): chat id -> the digest of the folder's real path, narrowing to none.
   */
  EXPECT_FALSE(a.define(CONTEXT_FOLDERS, Value(std::string("aa")))) << "defined once, by C";
  EXPECT_EQ(a.set(CONTEXT_FOLDERS, "chat1", Value(std::string("aa")), false), SetResult::Refused);
  EXPECT_EQ(a.set(CONTEXT_FOLDERS, "chat1", Value(std::string("aa")), true), SetResult::Set);
  EXPECT_FALSE(a.admits("chat1/call1", "aa"));
  EXPECT_TRUE(a.remove(CONTEXT_FOLDERS, "chat1")) << "narrowing";
}

TEST_F(AdmitTest, AReviewedScriptIsRememberedOnlyInAScope)
{
  /* Always run this exact script in this project (2.1.0): a standard namespace, so it narrows to
   * false from start-up, before any add-on or script could define it otherwise. */
  EXPECT_FALSE(a.define(REVIEWED_SCRIPTS, Value(true))) << "defined once, by C";
  EXPECT_EQ(a.set(REVIEWED_SCRIPTS, "project/aa", Value(true), false), SetResult::Refused);
  EXPECT_EQ(a.set(REVIEWED_SCRIPTS, "project/aa", Value(true), true), SetResult::Set);
  EXPECT_EQ(a.set(REVIEWED_SCRIPTS, "project/aa", Value(false), false), SetResult::Set)
      << "narrowing";
}

TEST_F(AdmitTest, TheRulesAreDecidedOnlyInAScope)
{
  /* Standing rules (2.1.0): a text's digest -> Use (true) or Don't use (false), and the All
   * projects text's digest; Use and a text are set only in a scope, while Don't use and clearing
   * narrow. */
  EXPECT_FALSE(a.define(RULE_DECISIONS, Value(true))) << "defined once, by C";
  EXPECT_FALSE(a.define(GLOBAL_RULES, Value(std::string("aa")))) << "defined once, by C";
  EXPECT_EQ(a.set(RULE_DECISIONS, "aa", Value(true), false), SetResult::Refused);
  EXPECT_EQ(a.set(RULE_DECISIONS, "aa", Value(true), true), SetResult::Set);
  EXPECT_EQ(a.set(RULE_DECISIONS, "aa", Value(false), false), SetResult::Set) << "narrowing";
  EXPECT_EQ(a.set(GLOBAL_RULES, "text", Value(std::string("aa")), false), SetResult::Refused);
  EXPECT_EQ(a.set(GLOBAL_RULES, "text", Value(std::string("aa")), true), SetResult::Set);
  EXPECT_FALSE(a.admits("chat1/call1", "aa"));
  EXPECT_TRUE(a.remove(GLOBAL_RULES, "text")) << "narrowing";
}

TEST_F(AdmitTest, NoneOfItIsWrittenWithoutAScope)
{
  EXPECT_EQ(a.set(TRUSTED_CHATS, "chat1", Value(true), false), SetResult::Refused);
  EXPECT_EQ(a.set(APPROVED_SCRIPTS, "chat1/c", Value(std::string("aa")), false),
            SetResult::Refused);
  EXPECT_EQ(a.set(ALWAYS_ALLOW, "on", Value(true), false), SetResult::Refused);
  EXPECT_FALSE(a.admits("chat1/c", "aa"));
}

TEST_F(AuthorityTest, ADialogCarriesThePressToItsConfirmAndOnlyThatInstance)
{
  EXPECT_FALSE(a.carry("angelo.connection_signin", "ui", "dialog:1", 1.0)) << "no press";
  a.mint("angelo.connection_signin", "ui", 1.0);
  EXPECT_TRUE(a.carry("angelo.connection_signin", "ui", "dialog:1", 1.1));
  EXPECT_FALSE(a.take("angelo.connection_signin", "ui", 1.2)) << "the press ticket moved";
  const double later = 1.1 + DIALOG_SECONDS - 1.0; /* The person reads it, then confirms. */
  EXPECT_FALSE(a.take("angelo.connection_signin", "dialog:2", later)) << "another instance";
  EXPECT_TRUE(a.take("angelo.connection_signin", "dialog:1", later))
      << "the person confirms later";
  a.mint("angelo.connection_signin", "ui", 300.0);
  a.carry("angelo.connection_signin", "ui", "dialog:3", 300.0);
  EXPECT_FALSE(a.take("angelo.connection_signin", "dialog:3", 300.0 + DIALOG_SECONDS + 1.0));
}

TEST_F(AuthorityTest, PeekLeavesTheTicket)
{
  a.mint("angelo.approve", "ui", 1.0);
  EXPECT_TRUE(a.peek("angelo.approve", "ui", 1.1));
  EXPECT_FALSE(a.peek("angelo.approve", "x", 1.1));
  EXPECT_TRUE(a.take("angelo.approve", "ui", 1.1));
  EXPECT_FALSE(a.peek("angelo.approve", "ui", 1.1));
}

TEST(AuthorityScope, AnAutomaticScopeAdmitsOnlyItsListedOperators)
{
  Authority a;
  a.allow_automatic("angelo.approve");
  EXPECT_FALSE(Scope::admits_operator(a, "angelo.approve")) << "no scope";
  {
    Scope automatic(Scope::AUTOMATIC);
    EXPECT_TRUE(Scope::admits_operator(a, "angelo.approve"));
    EXPECT_FALSE(Scope::admits_operator(a, "angelo.external_app_connect"));
    {
      Scope person(Scope::PERSON);
      EXPECT_TRUE(Scope::admits_operator(a, "angelo.external_app_connect"));
    }
    EXPECT_FALSE(Scope::admits_operator(a, "angelo.external_app_connect"));
  }
  {
    Scope harness(Scope::HARNESS);
    EXPECT_TRUE(Scope::admits_operator(a, "angelo.external_app_connect"));
  }
}

TEST(AuthorityScope, AScopeIsThisThreadsAndNests)
{
  EXPECT_FALSE(Scope::active());
  {
    Scope outer;
    EXPECT_TRUE(Scope::active());
    {
      Scope inner;
      EXPECT_TRUE(Scope::active());
    }
    EXPECT_TRUE(Scope::active());
    bool other = true;
    std::thread([&]() { other = Scope::active(); }).join();
    EXPECT_FALSE(other) << "a thread a scope starts is not inside it";
  }
  EXPECT_FALSE(Scope::active());
}

TEST(AuthorityDigest, HexIsLowerCaseAndComplete)
{
  uint8_t digest[32];
  for (int i = 0; i < 32; i++) {
    digest[i] = uint8_t(i * 8 + 7);
  }
  EXPECT_EQ(to_hex(digest), "070f171f272f373f474f575f676f777f878f979fa7afb7bfc7cfd7dfe7eff7ff");
}

TEST(AuthoritySingleton, OneAuthorityPerProcess)
{
  EXPECT_EQ(&authority(), &authority());
}

}  // namespace blender::angelo_guard::tests
