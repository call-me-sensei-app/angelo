/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Cases for #BLI_vsnprintf_positional, compiled on its own by test_native_positional_printf.py:
 * numbered directives read by number and type, unnumbered formats through the C library, and every
 * format it refuses written out unread. Prints "OK" or each failure. */

#include "BLI_string_positional.hh"

#include <cstdio>
#include <cstring>
#include <string>

static int format(char *dst, size_t size, const char *fmt, ...)
{
  va_list args;
  va_start(args, fmt);
  const int n = BLI_vsnprintf_positional(dst, size, fmt, args);
  va_end(args);
  return n;
}

static int failures = 0;

static void expect(const char *got, const char *want, int line)
{
  if (strcmp(got, want) != 0) {
    printf("FAIL line %d: got [%s] want [%s]\n", line, got, want);
    failures++;
  }
}

int main()
{
  char b[256];
  /* The Arabic retopology report: an int, a double, an int, a double, read where each stands. */
  format(b, sizeof(b), "%4$.2f%% D, %3$d C, %2$.0f%% B, %1$d A", 12, 99.6, 3, 1.234);
  expect(b, "1.23% D, 3 C, 100% B, 12 A", __LINE__);
  format(b, sizeof(b), "%2$d / %1$d", 7, 9);
  expect(b, "9 / 7", __LINE__);
  format(b, sizeof(b), "%2$s-%1$s-%2$s", "a", "b");
  expect(b, "b-a-b", __LINE__);
  format(b, sizeof(b), "%2$i|%1$-5s|%3$+.1e|%4$05.1f|%5$G", "ab", -4, 1500.0, 2.5, 0.5);
  expect(b, "-4|ab   |+1.5e+03|002.5|0.5", __LINE__);
  format(b, sizeof(b), "%2$.s|%01$ 4d|%3$.f%%", 7, "Camera", 18.125);
  expect(b, "|   7|18%", __LINE__);
  format(b, sizeof(b), "%%1$d: %d", 12);
  expect(b, "%1$d: 12", __LINE__);

  std::string percents;
  for (int i = 0; i < 63; i++) {
    percents += "%%";
  }
  format(b, sizeof(b), (percents + "%1$d").c_str(), 6);
  expect(b, (std::string(63, '%') + "6").c_str(), __LINE__);
  const std::string too_many = percents + "%%%1$d";
  format(b, sizeof(b), too_many.c_str(), 6);
  expect(b, too_many.c_str(), __LINE__);
  /* Outside the release subset, each written out unread: a length modifier ("%zd" is a signed size,
   * "%ju" an unsigned intmax, "%ls" a wide string: each another variadic type), "%u", "%c", "%p". */
  format(b, sizeof(b), "%1$zd", (long)-1);
  expect(b, "%1$zd", __LINE__);
  format(b, sizeof(b), "%1$ju", (unsigned long)1);
  expect(b, "%1$ju", __LINE__);
  format(b, sizeof(b), "%1$ls", L"w");
  expect(b, "%1$ls", __LINE__);
  format(b, sizeof(b), "%1$Lf", 1.5);
  expect(b, "%1$Lf", __LINE__);
  format(b, sizeof(b), "%1$u %2$c %3$p", 1u, 'c', (void *)nullptr);
  expect(b, "%1$u %2$c %3$p", __LINE__);
  format(b, sizeof(b), "%1$d % d", 1, 2);
  expect(b, "%1$d % d", __LINE__);
  /* No numbered directive: the C library's own reading, a "$" in the text included. */
  format(b, sizeof(b), "Price: $%d, %s", 5, "ok");
  expect(b, "Price: $5, ok", __LINE__);
  format(b, sizeof(b), "100%% $%1d", 5);
  expect(b, "100% $5", __LINE__);
  /* Refused, written out unread: mixed forms, a gap, two types for one argument, "*", "%n". */
  format(b, sizeof(b), "%1$d %s", 5, "x");
  expect(b, "%1$d %s", __LINE__);
  format(b, sizeof(b), "%3$d %1$d", 1, 2, 3);
  expect(b, "%3$d %1$d", __LINE__);
  format(b, sizeof(b), "%1$d %1$s", 1);
  expect(b, "%1$d %1$s", __LINE__);
  format(b, sizeof(b), "%1$*d", 3, 4);
  expect(b, "%1$*d", __LINE__);
  format(b, sizeof(b), "%1$n");
  expect(b, "%1$n", __LINE__);
  /* vsnprintf's contract: the whole length returned, the buffer cut and terminated. */
  const int n = format(b, 4, "%2$s%1$s", "abc", "def");
  expect(b, "def", __LINE__);
  if (n != 6) {
    printf("FAIL line %d: length %d\n", __LINE__, n);
    failures++;
  }
  char big[2000], text[1500] = {};
  memset(text, 'x', sizeof(text) - 1);
  const char *report_text = text;
  const std::string expected = "<" + std::string(report_text) + ">";
  const int long_length = format(big, sizeof(big), "<%1$s>", report_text);
  expect(big, expected.c_str(), __LINE__);
  const int truncated_length = format(b, 4, "<%1$s>", report_text);
  expect(b, "<xx", __LINE__);
  if (long_length != int(expected.size()) || truncated_length != long_length) {
    printf("FAIL line %d: a value longer than one directive's buffer\n", __LINE__);
    failures++;
  }
  printf(failures ? "FAILED %d\n" : "OK\n", failures);
  return failures != 0;
}
