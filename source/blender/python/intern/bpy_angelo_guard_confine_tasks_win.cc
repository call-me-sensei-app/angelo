/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "bpy_angelo_guard_confine_tasks_win.hh"

#include <algorithm>
#include <cstddef>
#include <cstring>
#include <map>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "BLI_winstuff_com.hh"

#include <sddl.h>
#include <taskschd.h>
#include <wrl.h>

namespace blender::angelo_guard {
namespace {

using Microsoft::WRL::ComPtr;

/* Count attempts, including items the service refuses to return. The COM collection methods themselves have no
 * page size or timeout. */
constexpr LONG folder_limit = 64;
constexpr LONG task_limit = 256;
constexpr LONG action_limit = 256;
constexpr size_t account_limit = 1024;
constexpr size_t path_limit = 32767;

class TaskString {
  BSTR text_ = nullptr;

 public:
  explicit TaskString(BSTR text = nullptr) : text_(text) {}
  TaskString(const TaskString &) = delete;
  TaskString &operator=(const TaskString &) = delete;
  ~TaskString()
  {
    SysFreeString(text_);
  }

  BSTR get() const
  {
    return text_;
  }
  BSTR *receive()
  {
    return &text_;
  }
  std::wstring_view view() const
  {
    return text_ ? std::wstring_view(text_, SysStringLen(text_)) : std::wstring_view();
  }
};

struct TokenUserBuffer {
  TOKEN_USER token_user;
  alignas(SID) BYTE sid[SECURITY_MAX_SID_SIZE];
};

bool read_process_user(TokenUserBuffer &buffer)
{
  HANDLE token;
  if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) {
    return false;
  }
  DWORD length;
  const bool read = GetTokenInformation(token, TokenUser, &buffer, DWORD(sizeof(buffer)), &length) != 0;
  CloseHandle(token);
  return read;
}

}  // namespace

std::optional<bool> scheduled_task_user_matches(const std::wstring &account, void *user)
{
  PSID sid = nullptr;
  if (ConvertStringSidToSidW(account.c_str(), &sid)) {
    const bool matches = EqualSid(user, sid) != 0;
    LocalFree(sid);
    return matches;
  }
  alignas(SID) BYTE resolved[SECURITY_MAX_SID_SIZE];
  wchar_t domain[256];
  DWORD sid_length = sizeof(resolved), domain_length = 256;
  SID_NAME_USE use;
  std::wstring name = account;
  if (name.starts_with(L".\\")) {
    wchar_t machine[MAX_COMPUTERNAME_LENGTH + 1];
    DWORD length = MAX_COMPUTERNAME_LENGTH + 1;
    if (!GetComputerNameW(machine, &length)) {
      return std::nullopt;
    }
    name.replace(0, 1, machine, length);
  }
  if (!LookupAccountNameW(nullptr, name.c_str(), resolved, &sid_length, domain, &domain_length, &use)) {
    return std::nullopt;
  }
  return EqualSid(user, resolved) != 0;
}

bool ScheduledTaskScan::accept_principal(const std::optional<bool> matches)
{
  if (!matches) {
    errors++;
    status = "partial";
  }
  return matches.value_or(false);
}

namespace {

VARIANT collection_index(const LONG index)
{
  VARIANT value{};
  value.vt = VT_I4;
  value.lVal = index;
  return value;
}

class TaskScan {
  PSID user_;
  std::wstring sid_text_;
  std::map<std::wstring, std::optional<bool>> account_matches_;
  LONG tasks_left_ = task_limit;
  LONG actions_left_ = action_limit;
  ScheduledTaskScan result_;

  bool has_budget() const
  {
    return tasks_left_ > 0 && actions_left_ > 0;
  }

  bool runs_as_user(ITaskDefinition &definition)
  {
    ComPtr<IPrincipal> principal;
    TASK_LOGON_TYPE logon;
    if (FAILED(definition.get_Principal(principal.GetAddressOf())) ||
        FAILED(principal->get_LogonType(&logon)))
    {
      result_.errors++;
      return false;
    }
    switch (logon) {
      case TASK_LOGON_PASSWORD:
      case TASK_LOGON_S4U:
      case TASK_LOGON_INTERACTIVE_TOKEN:
      case TASK_LOGON_INTERACTIVE_TOKEN_OR_PASSWORD:
        break;
      default:
        return false; /* A group, service or unspecified principal does not name an individual task user. */
    }
    TaskString id;
    if (FAILED(principal->get_UserId(id.receive()))) {
      result_.errors++;
      return false;
    }
    const std::wstring_view name = id.view();
    if (name.empty() || name.size() > account_limit || name.find(L'\0') != name.npos) {
      return result_.accept_principal(std::nullopt);
    }
    if (!sid_text_.empty() &&
        CompareStringOrdinal(name.data(), int(name.size()), sid_text_.data(), int(sid_text_.size()), TRUE) ==
            CSTR_EQUAL)
    {
      return true; /* The common stored form needs no account lookup. */
    }
    const auto [account, first] = account_matches_.try_emplace(std::wstring(name), std::nullopt);
    if (first) {
      account->second = scheduled_task_user_matches(account->first, user_);
    }
    return result_.accept_principal(account->second);
  }

  void scan_actions(ITaskDefinition &definition)
  {
    ComPtr<IActionCollection> actions;
    LONG count = 0;
    if (FAILED(definition.get_Actions(actions.GetAddressOf())) || FAILED(actions->get_Count(&count))) {
      result_.errors++;
      return;
    }
    result_.cap_hit |= count > actions_left_;
    for (LONG i = 1; i <= count && actions_left_ > 0; i++, actions_left_--) {
      result_.actions++;
      ComPtr<IAction> action;
      ComPtr<IExecAction> exec;
      TaskString path;
      if (FAILED(actions->get_Item(i, action.GetAddressOf()))) {
        result_.errors++;
      }
      else if (SUCCEEDED(action.As(&exec))) {
        if (FAILED(exec->get_Path(path.receive()))) {
          result_.errors++;
          continue;
        }
        const std::wstring_view name = path.view();
        if (!name.empty() && name.size() <= path_limit && name.find(L'\0') == name.npos) {
          result_.programs.emplace_back(name);
        }
      }
    }
  }

  void scan_tasks(ITaskFolder &folder)
  {
    ComPtr<IRegisteredTaskCollection> tasks;
    LONG count = 0;
    if (FAILED(folder.GetTasks(TASK_ENUM_HIDDEN, tasks.GetAddressOf())) || FAILED(tasks->get_Count(&count))) {
      result_.errors++;
      return;
    }
    result_.cap_hit |= count > tasks_left_;
    for (LONG i = 1; i <= count && has_budget(); i++, tasks_left_--) {
      result_.tasks++;
      ComPtr<IRegisteredTask> task;
      ComPtr<ITaskDefinition> definition;
      if (FAILED(tasks->get_Item(collection_index(i), task.GetAddressOf())) ||
          FAILED(task->get_Definition(definition.GetAddressOf()))) {
        result_.errors++;
      }
      else if (runs_as_user(*definition.Get())) {
        scan_actions(*definition.Get());
      }
    }
  }

 public:
  explicit TaskScan(PSID user) : user_(user)
  {
    LPWSTR sid = nullptr;
    if (ConvertSidToStringSidW(user, &sid)) {
      sid_text_ = sid;
      LocalFree(sid);
    }
  }

  ScheduledTaskScan scan(ComPtr<ITaskFolder> root)
  {
    result_.status = "complete";
    result_.folders = 1;
    std::vector<ComPtr<ITaskFolder>> folders;
    folders.push_back(std::move(root));
    LONG folders_left = folder_limit - 1;
    for (size_t index = 0; index < folders.size() && has_budget(); index++) {
      ComPtr<ITaskFolder> folder = std::move(folders[index]);
      scan_tasks(*folder.Get());
      ComPtr<ITaskFolderCollection> children;
      LONG count = 0;
      if (!has_budget()) {
        result_.cap_hit = true;
        break;
      }
      if (FAILED(folder->GetFolders(0, children.GetAddressOf())) || FAILED(children->get_Count(&count))) {
        result_.errors++;
        continue;
      }
      result_.cap_hit |= count > folders_left;
      for (LONG i = 1; i <= count && folders_left > 0; i++, folders_left--) {
        result_.folders++;
        ComPtr<ITaskFolder> child;
        if (SUCCEEDED(children->get_Item(collection_index(i), child.GetAddressOf()))) {
          folders.push_back(std::move(child));
        }
        else {
          result_.errors++;
        }
      }
    }
    if (result_.errors || result_.cap_hit) {
      result_.status = "partial";
    }
    return std::move(result_);
  }
};

}  // namespace

void ScheduledTaskInputs::update(const ScheduledTaskScan &scan)
{
  if (std::strcmp(scan.status, "complete") == 0 && !scan.errors && !scan.cap_hit) {
    programs_ = complete_ = scan.programs;
  }
  else if (!scan.programs.empty()) {
    programs_ = scan.programs;
    for (const auto &previous : complete_) {
      if (std::find(programs_.begin(), programs_.end(), previous) == programs_.end()) {
        programs_.push_back(previous);
      }
    }
  }
}

ScheduledTaskScan scheduled_task_programs()
{
  TokenUserBuffer user;
  if (!read_process_user(user)) {
    return {};
  }
  CoInitializeWrapper apartment(COINIT_MULTITHREADED);
  if (FAILED(apartment) && HRESULT(apartment) != RPC_E_CHANGED_MODE) {
    return {"apartment"}; /* RPC_E_CHANGED_MODE means Blender already initialized this thread in another apartment. */
  }
  ComPtr<ITaskService> service;
  ComPtr<ITaskFolder> root;
  const VARIANT empty{};
  const TaskString root_name(SysAllocString(L"\\"));
  if (FAILED(CoCreateInstance(CLSID_TaskScheduler, nullptr, CLSCTX_INPROC_SERVER,
                              IID_PPV_ARGS(service.GetAddressOf()))) ||
      FAILED(service->Connect(empty, empty, empty, empty)))
  {
    return {"connect"};
  }
  if (!root_name.get() || FAILED(service->GetFolder(root_name.get(), root.GetAddressOf()))) {
    return {"root"};
  }
  return TaskScan(user.token_user.User.Sid).scan(std::move(root));
}

}  // namespace blender::angelo_guard
