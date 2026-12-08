/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The grant authority's constants and plain types (`bpy_angelo_guard_authority_core.hh`). Split
 * from the core's header (500-line rule) in 2.2.0.
 */

#pragma once

#include <cstdint>
#include <map>
#include <mutex>
#include <optional>
#include <string>
#include <variant>
#include <vector>

namespace blender::angelo_guard {

/** As `approval_wait.SHIELD_SECONDS`: Blender's longest double-click time. */
inline constexpr double SHIELD_SECONDS = 1.0;
/** Any other grant control mints only for a press after a real pointer move inside it at least
 * this long after it was drawn there (the coordinator's ruling on the review of d3024be). */
inline constexpr double ARM_SECONDS = 0.3;
/** The press that brings a window forward arrives with its activation: at most this long after it,
 * with nothing between but the activation's own synthetic move (the re-review of acd0d465ee9). */
inline constexpr double ACTIVATION_PRESS_SECONDS = 0.5;
/** How long a ticket waits for the release that runs its control (a press may be held a while). */
inline constexpr double TICKET_SECONDS = 5.0;
/** Bounds on what Python may register or store (a misbehaving caller cannot exhaust memory). */
inline constexpr int MAX_REGIONS_PER_SURFACE = 256;
inline constexpr int MAX_SURFACES = 64;
inline constexpr int MAX_TEXT = 256;
inline constexpr int MAX_LEDGER_KEYS = 4096;
inline constexpr int MAX_TICKETS = 16;
/** How soon after a real Tab (or a press inside the control) a focus report counts as the
 * person's. */
inline constexpr double FOCUS_SECONDS = 0.5;
/** How long a dialog an operator opened for the person may wait for its confirm: what reading it
 * and pressing OK takes, a slow reader's too (the reviewer's reads of f5604750e18 and
 * 927cd1a81a4). Any agent change (a script's run, a typed tool, a native job) ends it sooner, so
 * this bounds only a dialog left idle. */
inline constexpr double DIALOG_SECONDS = 180.0;
/** The same for a file browser an operator opened: the person browses to a folder or file. */
inline constexpr double BROWSE_SECONDS = 300.0;
/** How long the person's press on a control not yet armed stays recorded for the guard to answer
 * it quietly with a hint on the control (the coordinator's ruling on the 0.3 s arm, (a)). */
inline constexpr double UNARMED_SECONDS = 1.0;
/** Presented frames a window remembers: older ones were on screen longer than any arm waits. */
inline constexpr int PRESENTS_KEPT = 32;

/** Keys that activate a focused control, and the keys that move focus (window manager event
 * types). `move`: the arrows, Home and End, which move focus (and change a slider) inside a
 * popover or list the person opened (`open_surface`). */
struct KeyTypes {
  int tab = 0, activate[3] = {0, 0, 0}, move[6] = {0, 0, 0, 0, 0, 0};
};

using WindowKey = uintptr_t;

struct RegionSpec {
  int x = 0, y = 0, width = 0, height = 0; /* Window pixels, origin bottom left (wmEvent.xy). */
  std::string idname;                      /* "angelo.approve" */
  std::string digest;                      /* Of the arguments the press grants (hex). */
  /** An approval's control (Approve, Always allow, Accept): armed only after the shield and a move
   * into it. Without it (a menu's choice, a sign-in row) a press inside it is enough. */
  bool shield = true;
};

/** A ledger value: nothing, a flag, a whole number, a number or text. */
using Value = std::variant<std::monostate, bool, int64_t, double, std::string>;

enum class SetResult { Set, Unchanged, Refused, UnknownNamespace, Full };

/**
 * The ledger's standard namespaces, defined at start-up by `define_standard`. Only
 * APPROVED_SCRIPTS admits a script (`Authority::admits`); the others are the standing consents
 * Angelo reads when it decides to approve one. A call id is "<chat id>/<call>"; a chat id never
 * holds a "/".
 */
inline constexpr const char *APPROVED_SCRIPTS = "approved_scripts"; /* call id -> digest (hex). */
inline constexpr const char *TRUSTED_CHATS = "trusted_scripts";     /* chat id -> true. */
inline constexpr const char *ALWAYS_ALLOW = "always_allow";         /* "on" -> true. */
inline constexpr const char *CHAT_CLIENTS = "chat_clients";     /* chat id -> external client. */
inline constexpr const char *APPROVED_CALLS = "approved_calls"; /* call id -> invocation digest. */
inline constexpr const char *APPROVAL_MODES = "approval_modes"; /* chat id -> "AUTO_BOUNDED". */
/** Always run this exact script in this project (2.1.0): "project/digest" -> true. */
inline constexpr const char *REVIEWED_SCRIPTS = "reviewed_scripts";
/** Folder as context (2.1.0): chat id -> the digest of the folder's real path (hex). */
inline constexpr const char *CONTEXT_FOLDERS = "context_folders";
/** Standing rules (2.1.0): a text's digest -> Use (true) or Don't use (false). */
inline constexpr const char *RULE_DECISIONS = "rule_decisions";
/** Standing rules (2.1.0): "text" -> the digest of the All projects text (hex). */
inline constexpr const char *GLOBAL_RULES = "global_rules";

}  // namespace blender::angelo_guard
