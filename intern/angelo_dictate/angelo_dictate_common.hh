// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Shared CLI parser & line-delimited JSON (NDJSON) IPC helpers for `angelo_dictate`
// across Windows and Linux, matching `scripts/angelo/macos/angelo_dictate.swift` exactly.

#pragma once

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

namespace angelo_dictate {

inline constexpr const char *kHelperVersion = "3.2.0";

struct Config {
  bool show_version = false;
  bool probe_only = false;
  std::string locale;
  bool require_on_device = true;
  bool allow_cloud_fallback = false;
  int max_seconds = 120;
};

inline Config parse_args(int argc, char **argv) {
  Config cfg;
  for (int i = 1; i < argc; ++i) {
    const std::string arg(argv[i] ? argv[i] : "");
    if (arg == "--version") {
      cfg.show_version = true;
    } else if (arg == "--check" || arg == "--probe") {
      cfg.probe_only = true;
    } else if (arg == "--on-device-only") {
      cfg.require_on_device = true;
      cfg.allow_cloud_fallback = false;
    } else if (arg == "--allow-cloud-fallback") {
      cfg.require_on_device = false;
      cfg.allow_cloud_fallback = true;
    } else if (arg == "--locale" && i + 1 < argc) {
      cfg.locale = argv[++i] ? argv[i] : "";
    } else if (arg == "--max-seconds" && i + 1 < argc) {
      int parsed = std::atoi(argv[++i] ? argv[i] : "120");
      cfg.max_seconds = std::max(1, std::min(600, parsed));
    }
  }
  return cfg;
}

inline std::string json_escape(const std::string &s) {
  std::string out;
  out.reserve(s.size() + 8);
  for (unsigned char c : s) {
    switch (c) {
      case '"':  out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\b': out += "\\b"; break;
      case '\f': out += "\\f"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if (c < 0x20) {
          char buf[8];
          std::snprintf(buf, sizeof(buf), "\\u%04x", static_cast<unsigned>(c));
          out += buf;
        } else {
          out.push_back(static_cast<char>(c));
        }
        break;
    }
  }
  return out;
}

inline void emit_line(const std::string &json_obj) {
  std::fwrite(json_obj.data(), 1, json_obj.size(), stdout);
  std::fputc('\n', stdout);
  std::fflush(stdout);
}

inline void emit_probe(const std::string &platform,
                       const std::string &engine,
                       const std::string &locale,
                       bool available,
                       bool on_device,
                       bool authorized,
                       const std::string &authorization,
                       const std::string &model_path = "",
                       const std::string &detail = "") {
  std::string line = "{";
  line += "\"authorization\":\"" + json_escape(authorization) + "\",";
  line += "\"authorized\":" + std::string(authorized ? "true" : "false") + ",";
  line += "\"available\":" + std::string(available ? "true" : "false") + ",";
  if (!detail.empty()) {
    line += "\"detail\":\"" + json_escape(detail) + "\",";
  }
  line += "\"engine\":\"" + json_escape(engine) + "\",";
  line += "\"event\":\"probe\",";
  line += "\"locale\":\"" + json_escape(locale) + "\",";
  if (!model_path.empty()) {
    line += "\"model_path\":\"" + json_escape(model_path) + "\",";
  }
  line += "\"on_device\":" + std::string(on_device ? "true" : "false") + ",";
  line += "\"platform\":\"" + json_escape(platform) + "\",";
  line += "\"version\":\"" + std::string(kHelperVersion) + "\"";
  line += "}";
  emit_line(line);
}

inline void emit_ready(const std::string &locale, bool on_device, const std::string &engine) {
  std::string line = "{\"engine\":\"" + json_escape(engine) +
                     "\",\"event\":\"ready\",\"locale\":\"" + json_escape(locale) +
                     "\",\"on_device\":" + std::string(on_device ? "true" : "false") + "}";
  emit_line(line);
}

inline void emit_partial(const std::string &text) {
  emit_line("{\"event\":\"partial\",\"text\":\"" + json_escape(text) + "\"}");
}

inline void emit_final(const std::string &text, bool on_device = true) {
  emit_line("{\"event\":\"final\",\"on_device\":" + std::string(on_device ? "true" : "false") +
            ",\"text\":\"" + json_escape(text) + "\"}");
}

inline void emit_error(const std::string &code, const std::string &message) {
  emit_line("{\"code\":\"" + json_escape(code) + "\",\"event\":\"error\",\"message\":\"" +
            json_escape(message) + "\"}");
}

}  // namespace angelo_dictate
