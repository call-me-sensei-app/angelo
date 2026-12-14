/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <cstddef>
#include <optional>
#include <string>
#include <vector>

namespace blender::angelo_guard {

struct ScheduledTaskScan {
  const char *status = "token";
  std::vector<std::wstring> programs{};
  size_t folders = 0;
  size_t tasks = 0;
  size_t actions = 0;
  size_t errors = 0;
  bool cap_hit = false;

  bool accept_principal(std::optional<bool> matches);
};

/** An unresolved name or SID lookup is distinct from a verified mismatch. */
std::optional<bool> scheduled_task_user_matches(const std::wstring &account, void *user);

/** Replace the last complete declarations only after a complete, readable scan. */
class ScheduledTaskInputs {
 public:
  void update(const ScheduledTaskScan &scan);
  const std::vector<std::wstring> &programs() const { return programs_; }

 private:
  std::vector<std::wstring> complete_;
  std::vector<std::wstring> programs_;
};

/** Direct Exec paths of readable local tasks registered to this process's user. Registration only. */
ScheduledTaskScan scheduled_task_programs();

}  // namespace blender::angelo_guard
