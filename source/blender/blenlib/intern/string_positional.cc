/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 *
 * Numbered printf directives on every platform (#BLI_vsnprintf_positional). Self-contained (the C
 * and C++ standard libraries only), so the host tests compile it on its own and compare it with
 * the C library's own reading where that has one.
 */

#include "BLI_string_positional.hh"

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>

namespace {

enum class ArgType {
  None,
  Int,
  Double,
  String,
};

constexpr int MAX_ARGS = 32;

struct Directive {
  const char *start; /* The '%'. */
  const char *end;   /* After the conversion. */
  int arg;           /* 0 for "%%". */
  std::string spec;  /* The directive without its number: "%.2f". */
};

union Value {
  int i;
  double d;
  const char *s;
};

bool parse_directive(const char *p, Directive &out, ArgType &type)
{
  const char *start = p++;
  if (*p == '%') {
    out = {start, p + 1, 0, "%"};
    return true;
  }
  int arg = 0;
  while (*p >= '0' && *p <= '9') {
    arg = arg * 10 + (*p++ - '0');
    if (arg > MAX_ARGS) {
      return false;
    }
  }
  if (*p != '$' || arg < 1) {
    return false; /* Unnumbered, or "%0$": a numbered format numbers every directive. */
  }
  p++;
  std::string spec = "%";
  while (*p && strchr("-+ #0", *p)) {
    spec += *p++;
  }
  while (*p >= '0' && *p <= '9') {
    spec += *p++;
  }
  if (*p == '.') {
    spec += *p++;
    while (*p >= '0' && *p <= '9') {
      spec += *p++;
    }
  }
  /* The subset the shipped translations use, each read as its exact variadic type: "d" and "i"
   * (int), "s" (string), "f F e E g G" (double). No length modifier: "%zd" (signed size), "%ju"
   * and "%ls" would each need a type of their own, and no translation needs them. */
  const char conversion = *p;
  if (!conversion || !strchr("disfFeEgG", conversion)) {
    return false; /* A length, "*", "%n", "%u", "%c", "%p", anything else. */
  }
  p++;
  type = strchr("di", conversion) ? ArgType::Int : conversion == 's' ? ArgType::String : ArgType::Double;
  out = {start, p, arg, spec + conversion};
  return true;
}

int format_one(std::string &out, const Directive &directive, ArgType type, const Value &value)
{
  char buffer[512];
  const char *spec = directive.spec.c_str();
  int n = -1;
  /* The format is built from a parsed directive only. */
#if defined(__GNUC__) || defined(__clang__)
#  pragma GCC diagnostic push
#  pragma GCC diagnostic ignored "-Wformat-nonliteral"
#endif
#define FORMAT_ONE(VALUE) \
  n = snprintf(buffer, sizeof(buffer), spec, VALUE); \
  if (n >= int(sizeof(buffer))) { \
    std::string big(size_t(n) + 1, '\0'); \
    if (snprintf(big.data(), big.size(), spec, VALUE) != n) { \
      return -1; \
    } \
    out.append(big.data(), size_t(n)); \
    return n; \
  }
  switch (type) {
    case ArgType::Int:
      FORMAT_ONE(value.i);
      break;
    case ArgType::Double:
      FORMAT_ONE(value.d);
      break;
    case ArgType::String:
      FORMAT_ONE(value.s ? value.s : "(null)");
      break;
    case ArgType::None:
      break;
  }
#undef FORMAT_ONE
#if defined(__GNUC__) || defined(__clang__)
#  pragma GCC diagnostic pop
#endif
  if (n > 0) {
    out.append(buffer, size_t(n));
  }
  return n;
}

/** A directive written "%n$": only then is the format read here ("Price: $%d" goes to the C library). */
bool has_numbered(const char *format)
{
  for (const char *p = strchr(format, '%'); p; p = strchr(p, '%')) {
    p++;
    if (*p == '%') {
      p++;
      continue;
    }
    const char *digits = p;
    while (*p >= '0' && *p <= '9') {
      p++;
    }
    if (p != digits && *p == '$') {
      return true;
    }
  }
  return false;
}

int write_out(char *dst, size_t dst_maxncpy, const char *text, size_t len)
{
  if (dst_maxncpy) {
    const size_t copy = len < dst_maxncpy ? len : dst_maxncpy - 1;
    memcpy(dst, text, copy);
    dst[copy] = '\0';
  }
  return int(len);
}

}  // namespace

int BLI_vsnprintf_positional(char *dst, size_t dst_maxncpy, const char *format, va_list args)
{
  if (!has_numbered(format)) {
    return vsnprintf(dst, dst_maxncpy, format, args);
  }
  Directive directives[MAX_ARGS * 2];
  ArgType types[MAX_ARGS + 1] = {};
  int count = 0, highest = 0;
  for (const char *p = format; *p;) {
    if (*p != '%') {
      p++;
      continue;
    }
    Directive directive;
    ArgType type = ArgType::None;
    if (count == MAX_ARGS * 2 || !parse_directive(p, directive, type)) {
      return write_out(dst, dst_maxncpy, format, strlen(format)); /* Never read: see the header. */
    }
    if (directive.arg) {
      if (types[directive.arg] != ArgType::None && types[directive.arg] != type) {
        return write_out(dst, dst_maxncpy, format, strlen(format));
      }
      types[directive.arg] = type;
      highest = directive.arg > highest ? directive.arg : highest;
    }
    directives[count++] = directive;
    p = directive.end;
  }
  for (int arg = 1; arg <= highest; arg++) {
    if (types[arg] == ArgType::None) {
      return write_out(dst, dst_maxncpy, format, strlen(format)); /* A gap: its type is unknown. */
    }
  }
  Value values[MAX_ARGS + 1] = {};
  for (int arg = 1; arg <= highest; arg++) {
    Value &value = values[arg];
    switch (types[arg]) {
      case ArgType::Int:
        value.i = va_arg(args, int);
        break;
      case ArgType::Double:
        value.d = va_arg(args, double);
        break;
      case ArgType::String:
        value.s = va_arg(args, const char *);
        break;
      case ArgType::None:
        break;
    }
  }
  std::string out;
  const char *last = format;
  for (int index = 0; index < count; index++) {
    const Directive &directive = directives[index];
    out.append(last, size_t(directive.start - last));
    if (!directive.arg) {
      out += '%';
    }
    else if (format_one(out, directive, types[directive.arg], values[directive.arg]) < 0) {
      /* Callers with fixed buffers read them without checking the result: never leave one unset. */
      write_out(dst, dst_maxncpy, format, strlen(format));
      return -1;
    }
    last = directive.end;
  }
  out.append(last);
  return write_out(dst, dst_maxncpy, out.data(), out.size());
}
