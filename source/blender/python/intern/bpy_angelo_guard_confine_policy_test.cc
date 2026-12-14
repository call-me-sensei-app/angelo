/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The deny-read glob matcher (bpy_angelo_guard_confine_policy.hh) on the rows of
 * tests/python/angelo_agent/policy_glob_cases.json, which policy_globs.py matches too
 * (test_native_policy_deny_read checks these rows are that file's).
 */

#include "testing/testing.h"

#include "bpy_angelo_guard_confine_policy.hh"

namespace blender::angelo_guard::tests {

struct GlobCase {
  const char *pattern;
  const char *path;
  bool escapes;
  bool match;
};

/* BEGIN CASES (policy_glob_cases.json) */
static const GlobCase CASES[] = {
    {"/home/a/secret", "/home/a/secret", true, true},
    {"/home/a/secret", "/home/a/secret/x/y.txt", true, true},
    {"/home/a/secret", "/home/a/secrets", true, false},
    {"/home/*/secret", "/home/bob/secret/k.pem", true, true},
    {"/home/*/secret", "/home/bob/x/secret", true, false},
    {"/data/**/*.pem", "/data/k.pem", true, true},
    {"/data/**/*.pem", "/data/a/b/c/k.pem", true, true},
    {"/data/**/*.pem", "/data/a/b/c/k.pem.txt", true, false},
    {"/data/**", "/data", true, false},
    {"/data/**", "/data/x", true, true},
    {"/data/**", "/data/x/y", true, true},
    {"/w/**/.env", "/w/.env", true, true},
    {"/w/**/.env", "/w/a/.env/inner", true, true},
    {"/w/**/.env", "/w/a/.envrc", true, false},
    {"/w/a**b", "/w/axxb", true, true},
    {"/w/a**b", "/w/ax/xb", true, false},
    {"/w/?.txt", "/w/a.txt", true, true},
    {"/w/?.txt", "/w/ab.txt", true, false},
    {"/w/?.txt", "/w/\xc3\xa9" ".txt", true, true},
    {"/w/?.txt", "/w/\xe6\xbc\xa2" ".txt", true, true},
    {"/w/[ab].txt", "/w/b.txt", true, true},
    {"/w/[ab].txt", "/w/c.txt", true, false},
    {"/w/[!ab].txt", "/w/c.txt", true, true},
    {"/w/[^ab].txt", "/w/a.txt", true, false},
    {"/w/[a-c]x", "/w/bx", true, true},
    {"/w/[a-c]x", "/w/dx", true, false},
    {"/w/[]]x", "/w/]x", true, true},
    {"/w/[a-]x", "/w/-x", true, true},
    {"/w/[abc", "/w/[abc", true, true},
    {"/w/[abc", "/w/a", true, false},
    {"/w/\\*.txt", "/w/*.txt", true, true},
    {"/w/\\*.txt", "/w/a.txt", true, false},
    {"c:/w/\\*.txt", "c:/w/\\x.txt", false, true},
    {"c:/users/*/.ssh", "c:/users/kim/.ssh/id_rsa", false, true},
    {"c:/users/*/.ssh", "d:/users/kim/.ssh/id_rsa", false, false},
    {"//server/share/*/private", "//server/share/team/private/a", false, true},
    {"/w/*", "/w", true, false},
    {"/w/*", "/w/anything/below", true, true},
    {"/w/*.key", "/w/.key", true, true},
    {"/**/id_rsa", "/home/a/.ssh/id_rsa", true, true},
    {"/**/id_rsa", "/id_rsa", true, true},
    {"c:/**/*.env", "c:/app/prod/.env", false, true},
    {"c:/**/*.env", "c:/.env", false, true},
    {"c:/**/*.env", "d:/app/prod/.env", false, false},
    {"c:/*.pem", "c:/root.pem", false, true},
    {"c:/*.pem", "c:/sub/root.pem", false, false},
    {"/a/*b*b*b*b*b*b*b*b*b*b*c", "/a/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", true, false},
    {"/a/**/**/**/**/**/z", "/a/x/x/x/x/x/x/x/x/x/y", true, false},
};
/* END CASES */

TEST(ConfinementPolicyGlobs, MatchesTheSharedCases)
{
  for (const GlobCase &item : CASES) {
    EXPECT_EQ(policy_glob_matches(item.pattern, item.path, item.escapes), item.match)
        << item.pattern << " vs " << item.path;
  }
}

TEST(ConfinementPolicyGlobs, EmptyHoldsNothing)
{
  PolicyGlobs globs;
  EXPECT_FALSE(globs.holds("/anything"));
  EXPECT_FALSE(globs.above("/anything"));
  EXPECT_EQ(globs.size(), 0u);
  globs.add("/a/*");
  globs.add("/a/*");
  EXPECT_EQ(globs.size(), 1u);
}

TEST(ConfinementPolicyGlobs, AboveProtectsLiteralPrefixes)
{
  PolicyGlobs globs;
  globs.add("/ws/secrets/*.pem");
  EXPECT_TRUE(globs.above("/ws"));
  EXPECT_TRUE(globs.above("/ws/secrets"));
  EXPECT_FALSE(globs.above("/ws/other"));
  EXPECT_FALSE(globs.above("/ws/secrets2"));
  PolicyGlobs root_glob;
  root_glob.add("/**/id_rsa");
  EXPECT_TRUE(root_glob.above("/"));
  EXPECT_FALSE(root_glob.above("/ws/other"));
}

}  // namespace blender::angelo_guard::tests
