/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#ifdef _WIN32

#  include "testing/testing.h"

#  include <algorithm>
#  include <memory>
#  include <string>
#  include <string_view>
#  include <vector>

#  include "BLI_winstuff_com.hh"
#  include <sddl.h>
#  include <taskschd.h>
#  include <wrl.h>

#  include "../bpy_angelo_guard_confine_tasks_win.hh"

namespace blender::angelo_guard::tests {
namespace {

using Microsoft::WRL::ComPtr;

TEST(ConfinementScheduledTasks, failed_and_partial_scans_retain_the_last_complete_targets)
{
  ScheduledTaskInputs inputs;
  inputs.update({"complete", {L"C:\\Tools\\first.exe"}});
  inputs.update({"connect"});
  EXPECT_EQ(inputs.programs(), (std::vector<std::wstring>{L"C:\\Tools\\first.exe"}));
  ScheduledTaskScan partial{"complete", {L"C:\\Tools\\partial.exe"}};
  partial.errors = 1;
  inputs.update(partial);
  EXPECT_EQ(inputs.programs(), (std::vector<std::wstring>{L"C:\\Tools\\partial.exe", L"C:\\Tools\\first.exe"}));
  inputs.update({"complete"});
  EXPECT_TRUE(inputs.programs().empty());
}

struct Text {
  BSTR value;
  explicit Text(const wchar_t *text) : value(SysAllocString(text)) {}
  ~Text() { SysFreeString(value); }
};

struct DisabledTask {
  ITaskFolder &folder;
  BSTR name;
  ~DisabledTask() { folder.DeleteTask(name, 0); }
};

std::wstring process_sid()
{
  HANDLE token;
  if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) {
    return {};
  }
  struct {
    TOKEN_USER user;
    alignas(SID) BYTE sid[SECURITY_MAX_SID_SIZE];
  } buffer;
  DWORD bytes;
  const bool read = GetTokenInformation(token, TokenUser, &buffer, sizeof(buffer), &bytes) != FALSE;
  CloseHandle(token);
  LPWSTR text = nullptr;
  if (!read || !ConvertSidToStringSidW(buffer.user.User.Sid, &text)) {
    return {};
  }
  std::wstring name(text);
  LocalFree(text);
  return name;
}

TEST(ConfinementScheduledTasks, an_unresolved_account_keeps_the_last_complete_target)
{
  const auto sid = process_sid();
  PSID raw = nullptr;
  ASSERT_TRUE(ConvertStringSidToSidW(sid.c_str(), &raw));
  const std::unique_ptr<void, decltype(&LocalFree)> user(raw, LocalFree);
  ScheduledTaskInputs inputs;
  ScheduledTaskScan scan{"complete"};
  const std::wstring target = L"C:\\Tools\\fixture.exe";
  ASSERT_TRUE(scan.accept_principal(scheduled_task_user_matches(sid, user.get())));
  scan.programs.push_back(target);
  inputs.update(scan);

  ScheduledTaskScan next{"complete"};
  const std::wstring unknown = L".\\Angelo-Missing-" + std::to_wstring(GetTickCount64());
  EXPECT_FALSE(next.accept_principal(scheduled_task_user_matches(unknown, user.get())));
  EXPECT_STREQ(next.status, "partial");
  EXPECT_GT(next.errors, 0u);
  inputs.update(next);
  EXPECT_EQ(inputs.programs(), (std::vector<std::wstring>{target}));

  ScheduledTaskScan mismatch{"complete"};
  EXPECT_FALSE(mismatch.accept_principal(scheduled_task_user_matches(L"S-1-5-32-545", user.get())));
  EXPECT_STREQ(mismatch.status, "complete");
  inputs.update(mismatch);
  EXPECT_TRUE(inputs.programs().empty());
}

TEST(ConfinementScheduledTasks, a_disabled_same_user_exec_is_discovered_through_com)
{
  CoInitializeWrapper apartment(COINIT_MULTITHREADED);
  if (FAILED(apartment) && HRESULT(apartment) != RPC_E_CHANGED_MODE) {
    GTEST_SKIP() << "COM apartment is unavailable.";
  }
  ComPtr<ITaskService> service;
  ComPtr<ITaskFolder> root;
  const VARIANT empty{};
  const Text root_name(L"\\");
  if (FAILED(CoCreateInstance(CLSID_TaskScheduler, nullptr, CLSCTX_INPROC_SERVER,
                              IID_PPV_ARGS(service.GetAddressOf()))) ||
      FAILED(service->Connect(empty, empty, empty, empty)) ||
      FAILED(service->GetFolder(root_name.value, root.GetAddressOf())))
  {
    GTEST_SKIP() << "The local task scheduler is unavailable.";
  }
  const auto sid = process_sid();
  ASSERT_FALSE(sid.empty());
  const Text user(sid.c_str());
  ComPtr<ITaskDefinition> definition;
  ASSERT_TRUE(SUCCEEDED(service->NewTask(0, definition.GetAddressOf())));
  ComPtr<IPrincipal> principal;
  ComPtr<ITaskSettings> settings;
  ComPtr<IActionCollection> actions;
  ComPtr<IAction> action;
  ComPtr<IExecAction> exec;
  ASSERT_TRUE(SUCCEEDED(definition->get_Principal(principal.GetAddressOf())));
  ASSERT_TRUE(SUCCEEDED(principal->put_UserId(user.value)));
  ASSERT_TRUE(SUCCEEDED(principal->put_LogonType(TASK_LOGON_INTERACTIVE_TOKEN)));
  ASSERT_TRUE(SUCCEEDED(definition->get_Settings(settings.GetAddressOf())));
  ASSERT_TRUE(SUCCEEDED(settings->put_Enabled(VARIANT_FALSE)));
  ASSERT_TRUE(SUCCEEDED(definition->get_Actions(actions.GetAddressOf())));
  ASSERT_TRUE(SUCCEEDED(actions->Create(TASK_ACTION_EXEC, action.GetAddressOf())));
  ASSERT_TRUE(SUCCEEDED(action.As(&exec)));
  const auto unique = std::to_wstring(GetCurrentProcessId()) + L"-" + std::to_wstring(GetTickCount64());
  /* No triggers, disabled at definition and registration, and a nonexistent target. */
  const std::wstring program = L"C:\\AngeloSchedulerFixture-" + unique + L".exe";
  const Text path(program.c_str()), name((L"Angelo-read-test-" + unique).c_str());
  ASSERT_TRUE(SUCCEEDED(exec->put_Path(path.value)));
  VARIANT account{};
  account.vt = VT_BSTR;
  account.bstrVal = user.value;
  ComPtr<IRegisteredTask> task;
  const HRESULT registered = root->RegisterTaskDefinition(name.value, definition.Get(), TASK_CREATE | TASK_DISABLE,
                                                           account, empty, TASK_LOGON_INTERACTIVE_TOKEN, empty,
                                                           task.GetAddressOf());
  if (FAILED(registered)) {
    GTEST_SKIP() << "The test account cannot register a disabled task: " << registered;
  }
  const DisabledTask cleanup{*root.Get(), name.value};
  const auto result = scheduled_task_programs();
  ASSERT_TRUE(std::string_view(result.status) == "complete" || std::string_view(result.status) == "partial");
  EXPECT_GT(result.folders, 0u);
  EXPECT_GT(result.tasks, 0u);
  EXPECT_GT(result.actions, 0u);
  EXPECT_TRUE(std::find(result.programs.begin(), result.programs.end(), program) != result.programs.end());
}

}  // namespace
}  // namespace blender::angelo_guard::tests

#endif
