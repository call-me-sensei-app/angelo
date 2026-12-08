/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */
/** Private synchronous checkpoint capability. A Python dictionary never certifies bytes. */
#include <Python.h>
#include <algorithm>
#include <array>
#include <cerrno>
#include <climits>
#include <cstdint>
#include <cstring>
#include <memory>
#include <new>
#include <optional>
#include <limits>
#include <string>
#include <utility>
#include <fcntl.h> /* O_* / _O_* flags, F_DUPFD_CLOEXEC. */
#include <sys/stat.h>
#ifdef WIN32
#  include <io.h>
#  include <windows.h>
#else
#  include <unistd.h>
#endif
#include "MEM_guardedalloc.h"
#include "BLI_threads.hh"
#include "BLI_memory_utils.hh"
#include "BLI_vector.hh"
#include "BLI_fileops.hh"
#include "BLI_function_ref.hh"
#include "BKE_context.hh"
#include "BKE_callbacks.hh"
#include "BKE_global.hh"
#include "BKE_report.hh"
#include "BKE_main.hh"
#include "BLO_readfile.hh"
#include "DNA_windowmanager_types.h"
#include "ED_undo.hh"
#include "WM_api.hh"
#include "bpy_capi_utils.hh"
#include "bpy_app_handlers.hh"
#include "bpy_angelo_checkpoint.hh"
#include "bpy_angelo_checkpoint_binding.hh"
#include "bpy_angelo_undo.hh"
#include "../../windowmanager/intern/wm_checkpoint.hh"

namespace blender {
/* Registered on `_bpy` during module init (implemented in `bpy_angelo_wake.cc`). */
int BPY_angelo_wake_register_extra(PyObject *bpy_mod);

namespace {
constexpr const char *capture_name = "angelo.native_checkpoint_capture";
struct FileStamp {
  uint64_t device = 0;
  std::array<uint8_t, 16> inode{};
  uint64_t bytes = 0, modified = 0, changed = 0;
  uint32_t modified_ns = 0, changed_ns = 0;
  bool operator==(const FileStamp &other) const = default;
};
static bool file_stamp(const int fd, FileStamp &stamp)
{
  /* A number Python chose: never the C runtime's to judge (on Windows it ends the process). */
  if (!BLI_file_descriptor_is_open(fd)) {
    return false;
  }
#ifdef WIN32
  const HANDLE handle = reinterpret_cast<HANDLE>(_get_osfhandle(fd));
  FILE_ID_INFO identity{};
  FILE_STANDARD_INFO standard{};
  FILE_BASIC_INFO basic{};
  if (handle == INVALID_HANDLE_VALUE ||
      !GetFileInformationByHandleEx(handle, FileIdInfo, &identity, sizeof(identity)) ||
      !GetFileInformationByHandleEx(handle, FileStandardInfo, &standard, sizeof(standard)) ||
      !GetFileInformationByHandleEx(handle, FileBasicInfo, &basic, sizeof(basic)) ||
      standard.Directory || standard.NumberOfLinks != 1 || standard.EndOfFile.QuadPart < 0)
  {
    return false;
  }
  stamp.device = identity.VolumeSerialNumber;
  std::memcpy(stamp.inode.data(), identity.FileId.Identifier, stamp.inode.size());
  stamp.bytes = uint64_t(standard.EndOfFile.QuadPart);
  stamp.modified = uint64_t(basic.LastWriteTime.QuadPart);
  stamp.changed = uint64_t(basic.ChangeTime.QuadPart);
#else
  struct stat info;
  if (fstat(fd, &info) != 0 || !S_ISREG(info.st_mode) || info.st_nlink != 1 || info.st_size < 0) {
    return false;
  }
  stamp.device = uint64_t(info.st_dev);
  const uint64_t inode = uint64_t(info.st_ino);
  std::memcpy(stamp.inode.data(), &inode, sizeof(inode));
  stamp.bytes = uint64_t(info.st_size);
#  ifdef __APPLE__
  stamp.modified = uint64_t(info.st_mtimespec.tv_sec);
  stamp.modified_ns = info.st_mtimespec.tv_nsec;
  stamp.changed = uint64_t(info.st_ctimespec.tv_sec);
  stamp.changed_ns = info.st_ctimespec.tv_nsec;
#  else
  stamp.modified = uint64_t(info.st_mtim.tv_sec);
  stamp.modified_ns = info.st_mtim.tv_nsec;
  stamp.changed = uint64_t(info.st_ctim.tv_sec);
  stamp.changed_ns = info.st_ctim.tv_nsec;
#  endif
#endif
  return true;
}
static bool same_identity(const FileStamp &a, const FileStamp &b)
{
  return a.device == b.device && a.inode == b.inode;
}
struct NativeCapture {
  WMCheckpointCapture *capture = nullptr;
  Main *source_main = nullptr;
  PyObject *owner = nullptr;
  std::string capture_id;
  int base = -1, runtime = -1;
  FileStamp base_stamp, runtime_stamp;
  bool complete = false, post_attempted = false, post_failed = false, active = false;
  bool terminal_safety = false;
  bool safety_consumed = false;
  /** Content binding (capture_bind): ``bind_required`` is the owner's answer before the BASE
   * write (a safety capture, or a coarse-clock volume); a capture with Sculpt owners always binds.
   * The bindings are the writer's own and never leave native code. */
  bool bind_required = false, bind_attempted = false, content_bound = false;
  uint64_t owner_count = 0;
  WMCheckpointContentBinding base_binding, runtime_binding;
  bool resources_released = false;
  bool consuming = false;
  WMCheckpointContent *content = nullptr;
};
/** One synchronous main-thread consumer owns every borrowed native pointer until callbacks and
 * their witnesses unwind. A strong reference also prevents capsule destruction during dispatch. */
class NativeCapsuleLease {
  bool *consuming_ = nullptr;
  PyObject *capsule_ = nullptr;
 public:
  NativeCapsuleLease(PyObject *capsule, bool &consuming)
  {
    if (consuming) {
      PyErr_SetString(PyExc_RuntimeError, "The native checkpoint capsule is currently in use");
      return;
    }
    consuming = true;
    consuming_ = &consuming;
    capsule_ = Py_NewRef(capsule);
  }
  NativeCapsuleLease(const NativeCapsuleLease &) = delete;
  NativeCapsuleLease &operator=(const NativeCapsuleLease &) = delete;
  ~NativeCapsuleLease()
  {
    if (consuming_) {
      *consuming_ = false;
      Py_DECREF(capsule_);
    }
  }
  explicit operator bool() const { return consuming_ != nullptr; }
};
/** Raise ``summary`` with the native refusal reasons ``reports`` collected, while the scoped
 * list still lives. Each reason is one recorded refusal; nothing is inferred from its text. */
static void raise_with_reports(PyObject *type, const char *summary, ReportList &reports,
                               const char *detail = nullptr)
{
  char *native = BKE_reports_string(&reports, RPT_ERROR);
  std::string reasons;
  for (const char *c = native; c && *c; c++) {
    if (*c == '\n') {
      if (c[1]) { reasons += "; "; }
    }
    else {
      reasons += *c;
    }
  }
  if (native) { MEM_delete(native); }
  std::string message = summary;
  if (detail && detail[0]) { message += std::string(": ") + detail; }
  if (!reasons.empty()) { message += " (" + reasons + ")"; }
  PyErr_SetString(type, message.c_str());
}
static bool require_main_thread()
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "Checkpoint capture requires Blender's main thread");
    return false;
  }
  return true;
}
static bool exact_owner(PyObject *owner)
{
  PyObject *module = PyImport_ImportModule("angelo_agent.checkpoint_capture");
  if (!module) {
    return false;
  }
  PyObject *type = PyObject_GetAttrString(module, "CaptureOwner");
  Py_DECREF(module);
  if (!type) {
    return false;
  }
  const bool exact = reinterpret_cast<PyObject *>(Py_TYPE(owner)) == type;
  Py_DECREF(type);
  if (!exact) {
    PyErr_SetString(PyExc_TypeError, "An exact live checkpoint CaptureOwner is required");
  }
  return exact;
}
static bool parse_capture_id(const char *text, ed::sculpt_paint::checkpoint::CaptureID &id)
{
  if (std::strlen(text) != 36) {
    return false;
  }
  int nibble = 0;
  for (int i = 0; i < 36; i++) {
    if (i == 8 || i == 13 || i == 18 || i == 23) {
      if (text[i] != '-') {
        return false;
      }
      continue;
    }
    const int value = text[i] >= '0' && text[i] <= '9' ? text[i] - '0' :
                      text[i] >= 'a' && text[i] <= 'f' ? text[i] - 'a' + 10 : -1;
    if (value < 0) {
      return false;
    }
    if (nibble % 2 == 0) {
      id[nibble / 2] = uint8_t(value << 4);
    }
    else {
      id[nibble / 2] |= uint8_t(value);
    }
    nibble++;
  }
  return nibble == 32;
}
static void release(NativeCapture &capture)
{
  PyObject *prior_type, *prior_value, *prior_traceback;
  PyErr_Fetch(&prior_type, &prior_value, &prior_traceback);
  WM_checkpoint_capture_close(capture.capture);
  capture.capture = nullptr;
  if (capture.active) {
    capture.active = false;
    PyObject *result = PyObject_CallMethod(capture.owner, "_native_end", nullptr);
    Py_XDECREF(result);
  }
  if (prior_type) {
    if (PyErr_Occurred()) {
      PyObject *cleanup_type, *cleanup_value, *cleanup_traceback;
      PyErr_Fetch(&cleanup_type, &cleanup_value, &cleanup_traceback);
      PyErr_NormalizeException(&cleanup_type, &cleanup_value, &cleanup_traceback);
      PyErr_NormalizeException(&prior_type, &prior_value, &prior_traceback);
      PyException_SetContext(cleanup_value, prior_value);
      Py_XDECREF(prior_type);
      Py_XDECREF(prior_traceback);
      PyErr_Restore(cleanup_type, cleanup_value, cleanup_traceback);
    }
    else {
      PyErr_Restore(prior_type, prior_value, prior_traceback);
    }
  }
}
static void capsule_free(PyObject *capsule)
{
  auto *capture = static_cast<NativeCapture *>(PyCapsule_GetPointer(capsule, capture_name));
  if (!capture) {
    PyErr_Clear();
    return;
  }
  PyObject *type, *value, *traceback;
  PyErr_Fetch(&type, &value, &traceback);
  release(*capture);
  WM_checkpoint_content_free(capture->content);
  capture->content = nullptr;
  if (!capture->resources_released) {
    capture->resources_released = true;
    PyObject *result = PyObject_CallMethod(capture->owner, "abandon", nullptr);
    Py_XDECREF(result);
  }
  if (PyErr_Occurred()) {
    PyErr_WriteUnraisable(capsule);
  }
  Py_DECREF(capture->owner);
  delete capture;
  PyErr_Restore(type, value, traceback);
}
static NativeCapture *admit(PyObject *capsule, PyObject *owner, bool require_complete)
{
  if (!require_main_thread() || !PyCapsule_CheckExact(capsule)) {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_TypeError, "An opaque native capture result is required");
    }
    return nullptr;
  }
  auto *capture = static_cast<NativeCapture *>(PyCapsule_GetPointer(capsule, capture_name));
  if (!capture) {
    return nullptr;
  }
  if (capture->owner != owner || !capture->active || !capture->capture ||
      !WM_checkpoint_capture_validate(*capture->capture) ||
      (require_complete && !capture->complete))
  {
    PyErr_SetString(PyExc_ValueError, "The native capture result has no matching live owner");
    return nullptr;
  }
  FileStamp base, runtime;
  if (!file_stamp(capture->base, base) || !same_identity(base, capture->base_stamp) ||
      base.bytes != capture->base_stamp.bytes || base.modified != capture->base_stamp.modified ||
      base.modified_ns != capture->base_stamp.modified_ns ||
      (capture->runtime >= 0 &&
       (!file_stamp(capture->runtime, runtime) || !same_identity(runtime, capture->runtime_stamp) ||
        runtime.bytes != capture->runtime_stamp.bytes ||
        runtime.modified != capture->runtime_stamp.modified ||
        runtime.modified_ns != capture->runtime_stamp.modified_ns)))
  {
    /* Link-based no-overwrite publication changes ctime, but never content mtime/size/identity. */
    PyErr_SetString(PyExc_ValueError, "The retained native checkpoint output changed");
    return nullptr;
  }
  return capture;
}
static bool borrow_output(NativeCapture &capture, const char *role, int &fd, FileStamp &stamp)
{
  PyObject *result = PyObject_CallMethod(capture.owner, "_native_output", "s", role);
  if (!result) {
    return false;
  }
  if (!PyLong_CheckExact(result)) {
    Py_DECREF(result);
    PyErr_SetString(PyExc_TypeError, "The capture owner did not lend an exact descriptor");
    return false;
  }
  const long descriptor = PyLong_AsLong(result);
  Py_DECREF(result);
  if (PyErr_Occurred() || descriptor < 0 || descriptor > INT_MAX) {
    return false;
  }
  fd = int(descriptor);
  if (!file_stamp(fd, stamp) || stamp.bytes != 0) {
    PyErr_SetString(PyExc_ValueError, "The native output is not a fresh owned regular file");
    return false;
  }
  return true;
}
constexpr const char *admission_name = "angelo.native_restore_admission";
/** A Restore's memory admission (``restore_admission``), taken before its safety capture. Restore
 * prepares its Sculpt target inside that capture (checkpoint_readback); before the two overlapped
 * it prepared the target first, so the capture's admissions read the RAM with the target decoded
 * and the target's without the capture's buffers. The admission keeps both sides reading the RAM
 * that way: the capture admits under ``debit`` (the most the admitted target keeps once prepared)
 * and the preparation under a credit of what the capture took (``safety_footprint``). Each side
 * measures what it took; Restore (checkpoint_restore_ui) reverts to the earlier order whenever the
 * capture failed under the debit or the target took more than it (``restore_admission_state``). */
struct RestoreAdmission {
  /** How a side ended: ``Budget`` when a step handed a budget refused (#WM_checkpoint_budget_refused),
   * the only refusal another order of the two could change; ``Refused`` for any other failure. */
  enum class Outcome { Unused, Budget, Refused, Done };
  uint64_t base_bytes = 0;
  int64_t debit = 0;
  /** The OS-available RAM each side took: across the capture, and across the whole target
   * preparation (``restore_admission_begin_target`` to ``restore_admission_end_target``). */
  uint64_t safety_footprint = 0, target_footprint = 0, target_start = 0;
  /** What Restore holds beside the target's preparation that the earlier order did not (the
   * safety capture's read buffer), credited to the preparation's admissions with the footprint. */
  uint64_t held_bytes = 0;
  Outcome capture = Outcome::Unused, prepare = Outcome::Unused;
  bool consumed = false, target_begun = false, target_ended = false;
};
static const char *outcome_name(const RestoreAdmission::Outcome outcome)
{
  switch (outcome) {
    case RestoreAdmission::Outcome::Budget:
      return "budget";
    case RestoreAdmission::Outcome::Refused:
      return "refused";
    case RestoreAdmission::Outcome::Done:
      return "done";
    case RestoreAdmission::Outcome::Unused:
      break;
  }
  return "unused";
}
/** Records how ``outcome`` ended when the scope exits: ``Done`` if the caller set it, else
 * ``Budget`` or ``Refused`` by whether a budget refusal was counted meanwhile. */
class AdmissionOutcome {
  RestoreAdmission::Outcome *outcome_;
  uint64_t refusals_;

 public:
  explicit AdmissionOutcome(RestoreAdmission::Outcome *outcome)
      : outcome_(outcome), refusals_(WM_checkpoint_budget_refusals())
  {
    if (outcome_) {
      *outcome_ = RestoreAdmission::Outcome::Refused;
    }
  }
  ~AdmissionOutcome()
  {
    if (outcome_ && *outcome_ != RestoreAdmission::Outcome::Done) {
      *outcome_ = WM_checkpoint_budget_refusals() != refusals_ ? RestoreAdmission::Outcome::Budget :
                                                                 RestoreAdmission::Outcome::Refused;
    }
  }
  AdmissionOutcome(const AdmissionOutcome &) = delete;
  AdmissionOutcome &operator=(const AdmissionOutcome &) = delete;
};
static void admission_capsule_free(PyObject *capsule)
{
  delete static_cast<RestoreAdmission *>(PyCapsule_GetPointer(capsule, admission_name));
}
/** The admission behind ``capsule`` (a Python error and nullptr when it is not one). */
static RestoreAdmission *restore_admission_of(PyObject *capsule)
{
  return static_cast<RestoreAdmission *>(PyCapsule_GetPointer(capsule, admission_name));
}
/** What the OS-available RAM fell by between two readings (0 if it rose). */
static uint64_t memory_taken(const uint64_t before, const uint64_t after)
{
  return before > after ? before - after : 0;
}
/** ``capture(owner, admission=None)``. With a Restore's memory admission (``restore_admission``),
 * every admission this capture makes reads the RAM less the admission's debit, as if the target the
 * Restore prepares inside this capture were already decoded, and the RAM it takes is recorded. */
static PyObject *capture_call(PyObject *, PyObject *args)
{
  PyObject *owner, *admission_capsule = Py_None;
  if (!require_main_thread() || !PyArg_ParseTuple(args, "O|O", &owner, &admission_capsule) ||
      !exact_owner(owner))
  {
    return nullptr;
  }
  RestoreAdmission *admission = nullptr;
  if (admission_capsule != Py_None) {
    admission = restore_admission_of(admission_capsule);
    if (!admission) { return nullptr; }
    if (admission->capture != RestoreAdmission::Outcome::Unused) {
      PyErr_SetString(PyExc_ValueError, "The Restore's memory admission already admitted a safety capture");
      return nullptr;
    }
  }
  /* Refused until it returns; ``Budget`` when a budget refusal under the debit ended it, which the
   * earlier order (no debit, the target decoded) may admit. */
  std::optional<WMCheckpointMemoryOffset> debit;
  uint64_t available_before = 0;
  if (admission) {
    available_before = WM_checkpoint_available_memory();
    debit.emplace(-admission->debit);
  }
  AdmissionOutcome outcome(admission ? &admission->capture : nullptr);
  auto capture = std::make_unique<NativeCapture>();
  capture->owner = Py_NewRef(owner);
  PyObject *binding = PyObject_CallMethod(owner, "_native_begin", nullptr);
  if (!binding) {
    Py_DECREF(capture->owner);
    return nullptr;
  }
  capture->active = true;
  const char *capture_id, *logical_path;
  ed::sculpt_paint::checkpoint::CaptureID id;
  bool success = PyArg_ParseTuple(binding, "ss", &capture_id, &logical_path) &&
                 parse_capture_id(capture_id, id);
  if (success) {
    capture->capture_id = capture_id;
    capture->capture = WM_checkpoint_capture_begin(BPY_context_get(), id);
    if (capture->capture) {
      capture->source_main = CTX_data_main(BPY_context_get());
    }
    success = capture->capture && borrow_output(*capture, "BASE", capture->base, capture->base_stamp);
  }
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  BLI_SCOPED_DEFER([&]() { BKE_reports_free(&reports); });
  /* An add-on handler that raises is reported (printed) like an ordinary save, never a failure. */
  FileStamp encoded_base, encoded_runtime;
  const char *failure_stage = "native owner admission";
  if (success) {
    /* Decided before the BASE write, from the fresh empty output: whether the owner will compare
     * the published BASE with what is written. Fail closed on an owner without the method. */
    failure_stage = "content binding admission";
    PyObject *bind = PyObject_CallMethod(owner, "_native_binding", nullptr);
    success = bind && PyBool_Check(bind);
    if (bind && !success) {
      PyErr_SetString(PyExc_TypeError, "The capture owner did not decide its content binding");
    }
    capture->bind_required = success && bind == Py_True;
    Py_XDECREF(bind);
  }
  if (success) {
    failure_stage = "BASE capture/serialization";
    success = WM_checkpoint_capture_write(*capture->capture, logical_path, capture->base,
                                          capture->bind_required, &reports);
    if (success) {
      failure_stage = "BASE descriptor identity/bytes";
      success = file_stamp(capture->base, encoded_base) && encoded_base.bytes &&
                same_identity(encoded_base, capture->base_stamp);
    }
    if (success && WM_checkpoint_capture_owner_count(*capture->capture) &&
        !WM_checkpoint_capture_binding(*capture->capture, WMCheckpointRole::Base).present)
    {
      failure_stage = "unbound runtime owner";
      success = false;
    }
    if (success && WM_checkpoint_capture_owner_count(*capture->capture)) {
      failure_stage = "RUNTIME descriptor admission";
      success = borrow_output(*capture, "RUNTIME", capture->runtime, capture->runtime_stamp);
      if (success) {
        failure_stage = "RUNTIME capture/verification";
        success = WM_checkpoint_capture_runtime_write(*capture->capture, capture->runtime, &reports,
                    [&]() { return file_stamp(capture->runtime, encoded_runtime) && encoded_runtime.bytes &&
                                   same_identity(encoded_runtime, capture->runtime_stamp); });
      }
    }
    if (success) {
      failure_stage = "capture purpose admission";
      PyObject *purpose = PyObject_CallMethod(owner, "_native_purpose", nullptr);
      success = purpose && PyUnicode_CheckExact(purpose);
      if (success && PyUnicode_CompareWithASCIIString(purpose, "safety") == 0 && !capture->bind_required) {
        failure_stage = "unbound safety capture";
        success = false;
      }
      if (success && PyUnicode_CompareWithASCIIString(purpose, "safety") == 0) {
        failure_stage = "safety content witness";
        capture->content = WM_checkpoint_capture_content(*capture->capture, &reports);
        success = capture->content != nullptr;
      }
      Py_XDECREF(purpose);
    }
  }
  Py_DECREF(binding);
  FileStamp base, runtime;
  if (success) {
    failure_stage = "final output identity/bytes";
    success = file_stamp(capture->base, base) && base == encoded_base && base.bytes &&
              (capture->runtime < 0 ||
               (file_stamp(capture->runtime, runtime) && runtime == encoded_runtime && runtime.bytes));
  }
  if (success) {
    /* A binding covers exactly the bytes its writer accepted: the final stamps' sizes. */
    failure_stage = "final content binding";
    const WMCheckpointContentBinding &base_binding = WM_checkpoint_capture_binding(
        *capture->capture, WMCheckpointRole::Base);
    const WMCheckpointContentBinding &runtime_binding = WM_checkpoint_capture_binding(
        *capture->capture, WMCheckpointRole::Runtime);
    capture->owner_count = WM_checkpoint_capture_owner_count(*capture->capture);
    success = (!base_binding.present || base_binding.bytes == base.bytes) &&
              (!(capture->owner_count || capture->bind_required) || base_binding.present) &&
              (capture->runtime < 0 ? !runtime_binding.present :
                                      runtime_binding.present && runtime_binding.bytes == runtime.bytes);
    if (success) {
      capture->base_binding = base_binding;
      capture->runtime_binding = runtime_binding;
      capture->base_stamp = base;
      capture->runtime_stamp = runtime;
      capture->complete = true;
    }
  }
  if (!success) {
    PyObject *type, *value, *traceback;
    PyErr_Fetch(&type, &value, &traceback);
    if (capture->capture) {
      WM_checkpoint_capture_post(*capture->capture, false);
    }
    release(*capture);
    WM_checkpoint_content_free(capture->content);
    capture->content = nullptr;
    PyErr_Clear();
    Py_DECREF(capture->owner);
    if (type) {
      PyErr_Restore(type, value, traceback);
    }
    else {
      /* Preserve the actual native refusal before the scoped ReportList is freed. This does
       * not change capture admission or certify any partial output. Existing Python exceptions
       * still take precedence and are restored above without stringifying their payload. */
      char *native_error = BKE_reports_string(&reports, RPT_ERROR);
      PyErr_Format(PyExc_RuntimeError,
                   "Checkpoint capture failed before anything was published (stage: %s)%s%s",
                   failure_stage,
                   native_error ? ": " : "",
                   native_error ? native_error : "");
      MEM_delete(native_error);
    }
    return nullptr;
  }
  PyObject *capsule = PyCapsule_New(capture.get(), capture_name, capsule_free);
  if (!capsule) {
    release(*capture);
    WM_checkpoint_content_free(capture->content);
    capture->content = nullptr;
    Py_DECREF(capture->owner);
    return nullptr;
  }
  capture.release();
  if (admission) {
    admission->safety_footprint = memory_taken(available_before, WM_checkpoint_available_memory());
    admission->capture = RestoreAdmission::Outcome::Done;
  }
  return capsule;
}
static PyObject *facts_call(PyObject *, PyObject *args)
{
  PyObject *capsule, *owner;
  if (!PyArg_ParseTuple(args, "OO", &capsule, &owner)) {
    return nullptr;
  }
  NativeCapture *capture = admit(capsule, owner, true);
  if (!capture) {
    return nullptr;
  }
  const uint64_t owners = WM_checkpoint_capture_owner_count(*capture->capture);
  return Py_BuildValue("{s:s,s:K,s:K,s:K,s:i,s:s}",
                       "capture_id", capture->capture_id.c_str(),
                       "scene_bytes", capture->base_stamp.bytes,
                       "runtime_bytes", capture->runtime < 0 ? uint64_t(0) : capture->runtime_stamp.bytes,
                       "owner_count", owners, "format_version", owners ? 1 : 0,
                       "post_state", !capture->post_attempted ? "pending" : capture->post_failed ? "failed" : "complete");
}
static void post_admission_failed(NativeCapture &capture)
{
  PyObject *type, *value, *traceback;
  PyErr_Fetch(&type, &value, &traceback);
  capture.post_attempted = capture.post_failed = true;
  WM_checkpoint_capture_post(*capture.capture, false);
  PyErr_Clear();
  PyErr_Restore(type, value, traceback);
}
static PyObject *post_call(PyObject *, PyObject *args)
{
  PyObject *capsule, *owner;
  if (!PyArg_ParseTuple(args, "OO", &capsule, &owner)) {
    return nullptr;
  }
  if (!require_main_thread()) { return nullptr; }
  auto *pending = static_cast<NativeCapture *>(PyCapsule_GetPointer(capsule, capture_name));
  if (!pending) { return nullptr; }
  NativeCapsuleLease lease(capsule, pending->consuming);
  if (!lease) { return nullptr; }
  NativeCapture *capture = admit(capsule, owner, true);
  if (!capture) {
    if (pending->owner == owner && pending->active && pending->capture &&
        !pending->post_attempted && WM_checkpoint_capture_validate(*pending->capture)) {
      post_admission_failed(*pending);
    }
    return nullptr;
  }
  if (capture->post_attempted) {
    PyErr_SetString(PyExc_ValueError, "Checkpoint POST was already attempted");
    return nullptr;
  }
  if ((capture->owner_count || capture->bind_required) && !capture->content_bound) {
    /* Published bytes that were never compared with the writer's are not this capture's. */
    PyErr_SetString(PyExc_ValueError,
                    "The retained native checkpoint output was not bound to its published content");
    post_admission_failed(*capture);
    return nullptr;
  }
  PyObject *publication = PyObject_CallMethod(owner, "_native_publication", nullptr);
  if (!publication) {
    post_admission_failed(*capture);
    return nullptr;
  }
  Py_DECREF(publication);
  capture->post_attempted = true;
  /* Like an ordinary save, a SAVE_POST handler that raises is reported, never a POST failure. */
  capture->post_failed = !WM_checkpoint_capture_post(*capture->capture, true);
  if (capture->post_failed) {
    PyErr_SetString(PyExc_RuntimeError, "Checkpoint was published but SAVE_POST failed");
    return nullptr;
  }
  Py_RETURN_NONE;
}
static bool capture_role(const char *name, WMCheckpointRole &role)
{
  if (std::strcmp(name, "BASE") == 0) {
    role = WMCheckpointRole::Base;
    return true;
  }
  if (std::strcmp(name, "RUNTIME") == 0) {
    role = WMCheckpointRole::Runtime;
    return true;
  }
  PyErr_SetString(PyExc_ValueError, "A checkpoint component role is BASE or RUNTIME");
  return false;
}
/** ``capture_hasher(capsule, owner, role)``: a native hasher for one bound component, which the
 * owner feeds the bytes it reads and hands to ``capture_bind``. It exposes no digest. */
static PyObject *capture_hasher_call(PyObject *, PyObject *args)
{
  PyObject *capsule, *owner;
  const char *name;
  if (!PyArg_ParseTuple(args, "OOs", &capsule, &owner, &name)) {
    return nullptr;
  }
  WMCheckpointRole role;
  if (!capture_role(name, role)) {
    return nullptr;
  }
  NativeCapture *capture = admit(capsule, owner, true);
  if (!capture) {
    return nullptr;
  }
  const WMCheckpointContentBinding &binding = role == WMCheckpointRole::Base ? capture->base_binding :
                                                                             capture->runtime_binding;
  if (capture->bind_attempted || capture->post_attempted || !binding.present) {
    PyErr_SetString(PyExc_ValueError, "The native checkpoint component has no pending content binding");
    return nullptr;
  }
  return BPY_checkpoint_hasher_new(capsule, role);
}
/** ``capture_bind(capsule, owner, base_hasher, runtime_hasher=None)``: compare the bytes the owner
 * read from its published components with what the capture wrote, inside native, once. Every
 * component the capture bound needs its hasher. Required before POST for a pair and for every
 * capture whose owner asked for binding; any difference refuses the capture. */
static PyObject *capture_bind_call(PyObject *, PyObject *args)
{
  PyObject *capsule, *owner, *base_hasher, *runtime_hasher = Py_None;
  if (!PyArg_ParseTuple(args, "OOO|O", &capsule, &owner, &base_hasher, &runtime_hasher) ||
      !require_main_thread())
  {
    return nullptr;
  }
  auto *pending = static_cast<NativeCapture *>(PyCapsule_GetPointer(capsule, capture_name));
  if (!pending) { return nullptr; }
  NativeCapsuleLease lease(capsule, pending->consuming);
  if (!lease) { return nullptr; }
  NativeCapture *capture = admit(capsule, owner, true);
  if (!capture) {
    return nullptr;
  }
  if (capture->bind_attempted || capture->post_attempted) {
    PyErr_SetString(PyExc_ValueError, "The native checkpoint content binding was already attempted");
    return nullptr;
  }
  capture->bind_attempted = true;
  const char *failure = BPY_checkpoint_hasher_bind(base_hasher, capsule, WMCheckpointRole::Base,
                                                   capture->base_binding);
  if (!failure && capture->runtime_binding.present) {
    failure = runtime_hasher == Py_None ?
                  "no RUNTIME hasher" :
                  BPY_checkpoint_hasher_bind(runtime_hasher, capsule, WMCheckpointRole::Runtime,
                                             capture->runtime_binding);
  }
  else if (!failure && runtime_hasher != Py_None) {
    failure = "a RUNTIME hasher for a capture without RUNTIME";
  }
  if (failure) {
    PyErr_Format(PyExc_ValueError, "The retained native checkpoint output changed (%s)", failure);
    return nullptr;
  }
  capture->content_bound = true;
  Py_RETURN_NONE;
}
static PyObject *abort_call(PyObject *, PyObject *args)
{
  PyObject *capsule, *owner;
  if (!require_main_thread() || !PyArg_ParseTuple(args, "OO", &capsule, &owner)) {
    return nullptr;
  }
  auto *capture = static_cast<NativeCapture *>(PyCapsule_GetPointer(capsule, capture_name));
  if (!capture) { return nullptr; }
  NativeCapsuleLease lease(capsule, capture->consuming);
  if (!lease) { return nullptr; }
  if (!capture || capture->owner != owner || !capture->active || !capture->capture ||
      !WM_checkpoint_capture_validate(*capture->capture) || capture->post_attempted)
  {
    if (!PyErr_Occurred()) {
      PyErr_SetString(PyExc_ValueError, "There is no pending matching native capture to abort");
    }
    return nullptr;
  }
  /* Failed publication may have ambiguous links/metadata; output readability must not prevent
   * delivery of the one owed FAIL callback while the exact live Main owner is still valid. */
  capture->post_attempted = capture->post_failed = true;
  if (!WM_checkpoint_capture_post(*capture->capture, false)) {
    PyErr_SetString(PyExc_RuntimeError, "Checkpoint SAVE_POST_FAIL owner changed");
    return nullptr;
  }
  Py_RETURN_NONE;
}
static PyObject *close_call(PyObject *, PyObject *capsule)
{
  if (!require_main_thread()) {
    return nullptr;
  }
  auto *capture = static_cast<NativeCapture *>(PyCapsule_GetPointer(capsule, capture_name));
  if (!capture) {
    return nullptr;
  }
  NativeCapsuleLease lease(capsule, capture->consuming);
  if (!lease) { return nullptr; }
  bool safety_checked = false;
  WMCheckpointContentMatch safety_match = WMCheckpointContentMatch::Unverified;
  if (capture->active && capture->complete && capture->post_attempted && !capture->post_failed) {
    PyObject *terminal = PyObject_CallMethod(capture->owner, "_native_terminal", nullptr);
    if (terminal && PyDict_CheckExact(terminal)) {
      PyObject *identity = PyDict_GetItemString(terminal, "id");
      PyObject *purpose = PyDict_GetItemString(terminal, "purpose");
      PyObject *state = PyDict_GetItemString(terminal, "state");
      capture->terminal_safety = identity && purpose && state &&
          PyUnicode_CheckExact(identity) && PyUnicode_CheckExact(purpose) && PyUnicode_CheckExact(state) &&
          PyUnicode_CompareWithASCIIString(identity, capture->capture_id.c_str()) == 0 &&
          PyUnicode_CompareWithASCIIString(purpose, "safety") == 0 &&
          PyUnicode_CompareWithASCIIString(state, "READY") == 0 &&
          PyDict_GetItemString(terminal, "protected") == Py_True;
    }
    Py_XDECREF(terminal);
    safety_checked = capture->terminal_safety;
    if (capture->terminal_safety && capture->content && capture->capture &&
        WM_checkpoint_capture_validate(*capture->capture)) {
      ReportList reports;
      BKE_reports_init(&reports, RPT_STORE);
      BLI_SCOPED_DEFER([&]() { BKE_reports_free(&reports); });
      safety_match = WM_checkpoint_content_matches(*capture->source_main, *capture->content, &reports);
      capture->terminal_safety = safety_match == WMCheckpointContentMatch::Match;
    }
    else {
      capture->terminal_safety = false;
    }
  }
  release(*capture);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (safety_checked && safety_match != WMCheckpointContentMatch::Match) {
    PyErr_SetString(safety_match == WMCheckpointContentMatch::Different ? PyExc_ValueError : PyExc_RuntimeError,
        safety_match == WMCheckpointContentMatch::Different ?
            "SAVE_POST changed current contents; complete a fresh safety capture" :
            "Current safety contents could not be verified within available resources/runtime");
    return nullptr;
  }
  Py_RETURN_NONE;
}
constexpr const char *restore_name = "angelo.native_checkpoint_restore";
struct NativeRestore {
  PyObject *resource = nullptr;
  bool active = false, attempted = false, consuming = false;
  bool one_file_replaced = false;
  std::string identity, logical_path, one_file_session;
  int base = -1, runtime = -1;
  FileStamp base_stamp, runtime_stamp;
  std::unique_ptr<ed::sculpt_paint::checkpoint::DecodePlan> plan;
  Vector<BLOCheckpointIDToken> ids;
  Vector<BLOCheckpointLayerToken> layers;
  BlendFileData *base_data = nullptr;
  WMCheckpointColdInstall *cold = nullptr;
};
static void release_restore(NativeRestore &restore)
{
  WM_checkpoint_cold_free(restore.cold);
  restore.cold = nullptr;
  if (restore.base_data) {
    BLO_blendfiledata_free(restore.base_data);
    restore.base_data = nullptr;
  }
  restore.plan.reset();
  if (restore.active) {
    restore.active = false;
    PyObject *result = PyObject_CallMethod(restore.resource, "_native_end", nullptr);
    Py_XDECREF(result);
  }
}
static void restore_capsule_free(PyObject *capsule)
{
  auto *restore = static_cast<NativeRestore *>(PyCapsule_GetPointer(capsule, restore_name));
  if (!restore) { PyErr_Clear(); return; }
  PyObject *type, *value, *traceback;
  PyErr_Fetch(&type, &value, &traceback);
  release_restore(*restore);
  if (PyErr_Occurred()) { PyErr_WriteUnraisable(capsule); }
  Py_DECREF(restore->resource);
  delete restore;
  PyErr_Restore(type, value, traceback);
}
static bool exact_recovery(PyObject *resource)
{
  PyObject *module = PyImport_ImportModule("angelo_agent.checkpoint_recovery");
  if (!module) { return false; }
  PyObject *type = PyObject_GetAttrString(module, "CheckpointRecovery");
  Py_DECREF(module);
  if (!type) { return false; }
  const bool exact = reinterpret_cast<PyObject *>(Py_TYPE(resource)) == type;
  Py_DECREF(type);
  if (!exact) { PyErr_SetString(PyExc_TypeError, "An exact anchored CheckpointRecovery is required"); }
  return exact;
}
/** ``restore_admission(base_bytes, cache_bytes)``: a Restore's memory admission, taken before its
 * safety capture. ``base_bytes``: a Sculpt pair's BASE size, which native decodes (refused here,
 * with ``prepare_restore``'s message, when the RAM does not admit it), or 0 for a target native
 * never decodes (a version 3 copy). ``cache_bytes``: what the target's preparation can add to the
 * file cache, the bytes it reads and writes (checkpoint_restore_ui). The debit, under which the
 * safety capture admits, is the most the target takes once prepared: that cache bound plus, for a
 * pair, its BASE backing and the codec backing of its decoded companion and of its install
 * controls (#WM_checkpoint_memory_limits), from this same reading. */
static PyObject *restore_admission_call(PyObject *, PyObject *args)
{
  unsigned long long base_bytes = 0, cache_bytes = 0;
  if (!require_main_thread() || !PyArg_ParseTuple(args, "KK", &base_bytes, &cache_bytes)) {
    return nullptr;
  }
  int64_t debit = WM_checkpoint_memory_offset_of(uint64_t(cache_bytes));
  if (base_bytes) {
    ReportList reports;
    BKE_reports_init(&reports, RPT_STORE);
    BLI_SCOPED_DEFER([&]() { BKE_reports_free(&reports); });
    ed::sculpt_paint::checkpoint::CodecLimits limits{};
    size_t base_backing_bytes = 0;
    if (!WM_checkpoint_memory_limits(limits, base_bytes, &reports, &base_backing_bytes)) {
      raise_with_reports(PyExc_ValueError, "The complete checkpoint pair failed native preparation", reports);
      return nullptr;
    }
    debit = WM_checkpoint_memory_offset_add(
        debit, WM_checkpoint_memory_offset_add(
                   WM_checkpoint_memory_offset_of(base_backing_bytes),
                   WM_checkpoint_memory_offset_add(WM_checkpoint_memory_offset_of(limits.max_backing_bytes),
                                                   WM_checkpoint_memory_offset_of(limits.max_backing_bytes))));
  }
  auto admission = std::make_unique<RestoreAdmission>();
  admission->base_bytes = base_bytes;
  admission->debit = debit;
  PyObject *capsule = PyCapsule_New(admission.get(), admission_name, admission_capsule_free);
  if (capsule) { admission.release(); }
  return capsule;
}
/** ``restore_admission_state(admission)``: ``{"debit", "safety", "target": bytes, "capture",
 * "prepare": "unused" | "budget" | "refused" | "done", "measured": bool}``: what each side was
 * admitted under, what it took, and how it ended; ``measured`` once the target's whole preparation
 * was measured (``restore_admission_end_target``). */
static PyObject *restore_admission_state_call(PyObject *, PyObject *capsule)
{
  if (!require_main_thread()) { return nullptr; }
  const RestoreAdmission *admission = restore_admission_of(capsule);
  if (!admission) { return nullptr; }
  return Py_BuildValue("{s:L,s:K,s:K,s:s,s:s,s:O}", "debit", static_cast<long long>(admission->debit),
                       "safety", static_cast<unsigned long long>(admission->safety_footprint), "target",
                       static_cast<unsigned long long>(admission->target_footprint), "capture",
                       outcome_name(admission->capture), "prepare", outcome_name(admission->prepare),
                       "measured", admission->target_ended ? Py_True : Py_False);
}
/** ``restore_admission_begin_target(admission, held_bytes=0)``: the target's preparation starts (its
 * working copy, hashes, decode and binding): the RAM it takes is measured from here, as the earlier
 * order ran all of it before the safety capture's admissions read the RAM. ``held_bytes``: what
 * Restore holds meanwhile that the earlier order did not (the read-back's buffer), credited to the
 * preparation's admissions. Once. */
static PyObject *restore_admission_begin_target_call(PyObject *, PyObject *args)
{
  PyObject *capsule;
  unsigned long long held_bytes = 0;
  if (!require_main_thread() || !PyArg_ParseTuple(args, "O|K", &capsule, &held_bytes)) { return nullptr; }
  RestoreAdmission *admission = restore_admission_of(capsule);
  if (!admission) { return nullptr; }
  if (admission->target_begun) {
    PyErr_SetString(PyExc_ValueError, "The Restore's target preparation was already measured");
    return nullptr;
  }
  admission->target_begun = true;
  admission->held_bytes = uint64_t(held_bytes);
  admission->target_start = WM_checkpoint_available_memory();
  Py_RETURN_NONE;
}
/** ``restore_admission_end_target(admission)``: the target's preparation ended; records what it took. */
static PyObject *restore_admission_end_target_call(PyObject *, PyObject *capsule)
{
  if (!require_main_thread()) { return nullptr; }
  RestoreAdmission *admission = restore_admission_of(capsule);
  if (!admission) { return nullptr; }
  if (!admission->target_begun || admission->target_ended) {
    PyErr_SetString(PyExc_ValueError, "The Restore's target preparation was not being measured");
    return nullptr;
  }
  admission->target_ended = true;
  admission->target_footprint = memory_taken(admission->target_start, WM_checkpoint_available_memory());
  Py_RETURN_NONE;
}
/** ``prepare_restore(recovery, admission=None)``: decode and read the prepared pair. With an
 * admission (``restore_admission``), every admission here reads the RAM plus what that Restore's
 * safety capture took, and how it ended is recorded in it (``restore_admission_state``). */
static PyObject *prepare_restore(PyObject *resource, PyObject *admission_capsule, const bool one_file)
{
  using namespace ed::sculpt_paint::checkpoint;
  if (!require_main_thread() || !exact_recovery(resource)) { return nullptr; }
  auto restore = std::make_unique<NativeRestore>();
  if (one_file) {
    PyObject *session = PyObject_CallMethod(resource, "_native_one_file_session", nullptr);
    if (!session) { return nullptr; }
    const char *value = PyUnicode_CheckExact(session) ? PyUnicode_AsUTF8(session) : nullptr;
    CaptureID session_id;
    if (value && parse_capture_id(value, session_id)) {
      restore->one_file_session = value;
    }
    Py_DECREF(session);
    if (restore->one_file_session.empty()) {
      PyErr_SetString(PyExc_ValueError, "One-file recovery requires a verified request checkpoint");
      return nullptr;
    }
  }
  RestoreAdmission *admission = nullptr;
  if (admission_capsule != Py_None) {
    admission = restore_admission_of(admission_capsule);
    if (!admission) { return nullptr; }
    if (admission->consumed || !admission->base_bytes) {
      PyErr_SetString(PyExc_ValueError, admission->consumed ?
          "The Restore's memory admission was already used" :
          "The Restore's memory admission was not for a Sculpt pair");
      return nullptr;
    }
    admission->consumed = true;
  }
  AdmissionOutcome outcome(admission ? &admission->prepare : nullptr);
  restore->resource = Py_NewRef(resource);
  PyObject *binding = PyObject_CallMethod(resource, "_native_begin", nullptr);
  if (!binding) { Py_DECREF(restore->resource); return nullptr; }
  restore->active = true;
  const char *identity, *logical_path;
  CaptureID capture_id;
  bool success = PyArg_ParseTuple(binding, "ssii", &identity, &logical_path,
                                   &restore->base, &restore->runtime) &&
                 parse_capture_id(identity, capture_id);
  const bool has_runtime = restore->runtime != -1;
  if (success) {
    restore->identity = identity;
    restore->logical_path = logical_path;
    success = file_stamp(restore->base, restore->base_stamp) && restore->base_stamp.bytes &&
              (has_runtime ? (file_stamp(restore->runtime, restore->runtime_stamp) &&
                              restore->runtime_stamp.bytes) : one_file);
  }
  Py_DECREF(binding);
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  BLI_SCOPED_DEFER([&]() { BKE_reports_free(&reports); });
  std::optional<WMCheckpointMemoryOffset> credit;
  if (success && admission) {
    if (admission->base_bytes != restore->base_stamp.bytes) {
      BKE_report(&reports, RPT_ERROR, "The Restore's memory admission was for another BASE size");
      success = false;
    }
    else {
      /* The test model charges guarded allocations only: a Python buffer it never charged is not credited. */
      const uint64_t held = WM_checkpoint_memory_model_active() ? 0 : admission->held_bytes;
      credit.emplace(WM_checkpoint_memory_offset_add(WM_checkpoint_memory_offset_of(admission->safety_footprint),
                                                     WM_checkpoint_memory_offset_of(held)));
    }
  }
  CodecLimits limits{};
  size_t base_backing_bytes = 0;
  success = success && WM_checkpoint_memory_limits(limits, restore->base_stamp.bytes, &reports, &base_backing_bytes);
  const char *error = nullptr;
  if (success && has_runtime) {
    restore->plan = companion_decode_prepare(restore->runtime_stamp.bytes, capture_id, limits,
        [&](const uint64_t offset, MutableSpan<std::byte> bytes) {
          if (offset > uint64_t(INT64_MAX) || BLI_lseek(restore->runtime, int64_t(offset), SEEK_SET) < 0) {
            return false;
          }
          while (!bytes.is_empty()) {
            const int64_t count = BLI_read(restore->runtime, bytes.data(), size_t(bytes.size()));
            if (count <= 0) { return false; }
            bytes = bytes.drop_front(count);
          }
          return true;
        }, &error);
    success = bool(restore->plan) && companion_decode_geometry(*restore->plan, &error);
  }
  else if (success) {
    /* A sealed version-3 capture had no companion. Read only its BASE descriptor. */
    restore->plan = std::make_unique<DecodePlan>();
    restore->plan->capture_id = capture_id;
  }
  if (success) {
    auto add_id = [&](const uint64_t token, const short code) {
      if (!token) { return; }
      for (const auto &row : restore->ids) {
        if (row.token == token && row.id_code == code) { return; }
      }
      restore->ids.append({token, code, nullptr});
    };
    for (const auto &object : restore->plan->objects) {
      add_id(object.binding.object_token, ID_OB);
      add_id(object.binding.mesh_token, ID_ME);
      add_id(object.binding.key_token, ID_KE);
    }
    for (const auto &grid : restore->plan->grids) {
      add_id(grid.scene_token, ID_SCE);
      restore->layers.append({grid.scene_token, grid.view_layer_token, nullptr, nullptr});
    }
    BLOCheckpointReadTokens tokens{restore->ids.as_mutable_span(), restore->layers.as_mutable_span()};
    tokens.max_data_bytes = base_backing_bytes;
    BlendFileReadReport read_report{};
    read_report.reports = &reports;
    restore->base_data = BLO_read_checkpoint_from_descriptor(restore->logical_path.c_str(),
                                                            restore->base, &read_report, tokens);
    success = bool(restore->base_data) && tokens.complete;   /* Its data budget counts its own refusal. */
    if (success && has_runtime) {
      restore->cold = WM_checkpoint_cold_prepare(*restore->base_data->main, *restore->plan, tokens, &reports);
      success = restore->cold != nullptr;
    }
  }
  FileStamp base, runtime;
  success = success && file_stamp(restore->base, base) && base == restore->base_stamp &&
            (!has_runtime || (file_stamp(restore->runtime, runtime) && runtime == restore->runtime_stamp));
  if (!success) {
    PyObject *type, *value, *traceback;
    PyErr_Fetch(&type, &value, &traceback);
    release_restore(*restore);
    PyErr_Clear();
    Py_DECREF(restore->resource);
    if (type) { PyErr_Restore(type, value, traceback); }
    else { raise_with_reports(PyExc_ValueError, "The complete checkpoint pair failed native preparation", reports, error); }
    return nullptr;
  }
  PyObject *capsule = PyCapsule_New(restore.get(), restore_name, restore_capsule_free);
  if (!capsule) {
    release_restore(*restore);
    Py_DECREF(restore->resource);
    return nullptr;
  }
  restore.release();
  if (admission) {
    admission->prepare = RestoreAdmission::Outcome::Done;
  }
  return capsule;
}

static PyObject *prepare_restore_call(PyObject *, PyObject *args)
{
  PyObject *resource, *admission = Py_None;
  if (!PyArg_ParseTuple(args, "O|O", &resource, &admission)) { return nullptr; }
  return prepare_restore(resource, admission, false);
}

static PyObject *prepare_one_file_restore_call(PyObject *, PyObject *resource)
{
  return prepare_restore(resource, Py_None, true);
}
static bool safety_content_valid(NativeCapture &safety, Main &main,
                                 const WMCheckpointContentScope scope = WMCheckpointContentScope::Full)
{
  PyObject *safety_valid = PyObject_CallMethod(safety.owner, "_native_safety", nullptr);
  if (!safety_valid) { return false; }
  Py_DECREF(safety_valid);
  if (CTX_data_main(BPY_context_get()) != &main || G_MAIN != &main) { return false; }
  ReportList content_reports;
  BKE_reports_init(&content_reports, RPT_STORE);
  BLI_SCOPED_DEFER([&]() { BKE_reports_free(&content_reports); });
  const WMCheckpointContentMatch match = WM_checkpoint_content_matches(main, *safety.content, &content_reports, scope);
  if (match == WMCheckpointContentMatch::Unverified) {
    PyErr_SetString(PyExc_RuntimeError, "Current safety contents could not be verified within available resources/runtime");
    return false;
  }
  FileStamp safety_base, safety_runtime;
  if (match != WMCheckpointContentMatch::Match || !file_stamp(safety.base, safety_base) ||
      !same_identity(safety_base, safety.base_stamp) || safety_base.bytes != safety.base_stamp.bytes ||
      safety_base.modified != safety.base_stamp.modified || safety_base.modified_ns != safety.base_stamp.modified_ns ||
      (safety.runtime >= 0 && (!file_stamp(safety.runtime, safety_runtime) ||
       !same_identity(safety_runtime, safety.runtime_stamp) || safety_runtime.bytes != safety.runtime_stamp.bytes ||
       safety_runtime.modified != safety.runtime_stamp.modified || safety_runtime.modified_ns != safety.runtime_stamp.modified_ns))) {
    PyErr_SetString(PyExc_ValueError, "Safety contents or durable resources changed; complete a fresh safety capture");
    return false;
  }
  return true;
}
/** A Restore that failed after replacing the document: the failed document and the identity
 * of the safety capture that may be reloaded into it. Valid only within one Restore operator. */
struct FailedRestore {
  Main *main = nullptr;
  std::string safety_id;
};
static FailedRestore failed_restore;
/** Add-on handler errors (load_pre, load_post, ...) raised during the latest Restore or reload. Like
 * File > Open, they are printed and reported, never a Restore failure: the callback observer
 * still validates every effect a handler had on the restored data. */
static uint64_t restore_handler_errors = 0;
/** One native Restore of ``restore``'s prepared pair, consuming its detached BASE.
 * ``validate_source`` admits the current document for replacement; ``r_replaced`` reports
 * whether the previous document was freed. */
static bool run_native_restore(NativeRestore &restore, ReportList &reports,
                               FunctionRef<bool(Main &, WMCheckpointContentScope)> validate_source,
                               bool &r_replaced,
                               const UndoCaptureScope *one_file_guard = nullptr,
                               FunctionRef<void()> *one_file_replacing = nullptr)
{
  const uint64_t errors_before = BPY_app_handlers_error_count();
  BLI_SCOPED_DEFER([&]() { restore_handler_errors = BPY_app_handlers_error_count() - errors_before; });
  BlendFileData *base_data = std::exchange(restore.base_data, nullptr);
  if (!restore.cold) {
    BLI_assert(one_file_guard && restore.runtime == -1);
    /* No Sculpt companion needs installing. The existing protected publisher establishes
     * the new document's initial Undo boundary after normal load callbacks. */
    return WM_checkpoint_restore(BPY_context_get(), base_data, restore.logical_path.c_str(),
        validate_source,
        [](Main &) { return true; },
        [](Main &, CheckpointCaptureOwner *) { return true; },
        [&](Main &, CheckpointCaptureOwner *owner) {
          const char *error = nullptr;
          if (ED_angelo_undo_checkpoint_initial(BPY_context_get(), owner, &error)) { return true; }
          BKE_report(&reports, RPT_ERROR, error ? error : "Could not publish the request checkpoint Undo boundary");
          return false;
        },
        [](Main &, CheckpointCaptureOwner *) { return true; },
        []() {}, &reports, &r_replaced, one_file_guard, one_file_replacing);
  }
  struct CallbackBridge { NativeRestore *restore; ReportList *reports; } callback_bridge{&restore, &reports};
  ScopedCheckpointCallbackObserver callback_observer(base_data->main, &callback_bridge,
      [](void *data, Main *main) -> void * {
        auto &bridge = *static_cast<CallbackBridge *>(data);
        return WM_checkpoint_cold_callback_begin(*main, *bridge.restore->cold, bridge.reports);
      },
      [](void *data, void *witness, Main *main) -> bool {
        auto &bridge = *static_cast<CallbackBridge *>(data);
        return WM_checkpoint_cold_callback_end(main, *bridge.restore->cold,
            static_cast<WMCheckpointColdCallback *>(witness), bridge.reports);
      });
  const bool success = WM_checkpoint_restore(BPY_context_get(), base_data, restore.logical_path.c_str(),
      validate_source,
      [&](Main &main) {
        return callback_observer.valid() && WM_checkpoint_cold_validate(main, *restore.cold, true, &reports);
      },
      [&](Main &main, CheckpointCaptureOwner *owner) {
        return callback_observer.valid() &&
               WM_checkpoint_cold_runtime_begin(main, *restore.cold, owner, &reports);
      },
      [&](Main &main, CheckpointCaptureOwner *owner) {
        return callback_observer.valid() &&
               WM_checkpoint_cold_install(BPY_context_get(), main, *restore.cold, owner, &reports);
      },
      [&](Main &main, CheckpointCaptureOwner *owner) {
        return WM_checkpoint_cold_preserve_callback_edits(main, *restore.cold, owner, &reports);
      },
      [&]() { WM_checkpoint_cold_runtime_end(*restore.cold); }, &reports, &r_replaced,
      one_file_guard, one_file_replacing);
  return success && callback_observer.valid();
}
static PyObject *restore_call(PyObject *, PyObject *args)
{
  PyObject *capsule, *safety_capsule;
  if (!require_main_thread() || !PyArg_ParseTuple(args, "OO", &capsule, &safety_capsule)) { return nullptr; }
  auto *restore = static_cast<NativeRestore *>(PyCapsule_GetPointer(capsule, restore_name));
  if (!restore) { return nullptr; }
  auto *safety = static_cast<NativeCapture *>(PyCapsule_GetPointer(safety_capsule, capture_name));
  if (!safety) { return nullptr; }
  /* Acquire both before any Python resource validation. Keep these outside the callback
   * observer so its tokens are disposed before either public close can become admissible. */
  NativeCapsuleLease restore_lease(capsule, restore->consuming);
  if (!restore_lease) { return nullptr; }
  NativeCapsuleLease safety_lease(safety_capsule, safety->consuming);
  if (!safety_lease) { return nullptr; }
  if (!restore->one_file_session.empty() || !restore->active || restore->attempted ||
      !restore->cold || !restore->base_data ||
      !safety->complete || !safety->post_attempted || safety->post_failed || safety->active ||
      !safety->terminal_safety || safety->safety_consumed ||
      safety->resources_released || !safety->content ||
      safety->source_main != CTX_data_main(BPY_context_get()))
  {
    PyErr_SetString(PyExc_ValueError, "Restore needs its prepared pair and completed protected native safety capture");
    return nullptr;
  }
  if (!safety->content_bound) {
    /* A second layer, unreachable by design: this safety capture completed a successful POST
     * (checked above), and post_call refuses an unbound capture. Stated here because Restore
     * replaces the document. */
    PyErr_SetString(PyExc_ValueError, "The safety capture was not bound to the content it wrote");
    return nullptr;
  }
  if (!safety_content_valid(*safety, *safety->source_main)) { return nullptr; }
  PyObject *validation = PyObject_CallMethod(restore->resource, "_validate", nullptr);
  if (!validation) { return nullptr; }
  Py_DECREF(validation);
  FileStamp base, runtime;
  if (!file_stamp(restore->base, base) || !(base == restore->base_stamp) ||
      !file_stamp(restore->runtime, runtime) || !(runtime == restore->runtime_stamp))
  {
    PyErr_SetString(PyExc_ValueError, "The prepared checkpoint recovery files changed during safety capture");
    return nullptr;
  }
  restore->attempted = true;
  safety->safety_consumed = true;
  failed_restore = {};
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  BLI_SCOPED_DEFER([&]() { BKE_reports_free(&reports); });
  PyObject *source_error = nullptr;
  bool replaced = false;
  const bool success = run_native_restore(*restore, reports,
      [&](Main &main, const WMCheckpointContentScope scope) {
        const bool valid = safety_content_valid(*safety, main, scope);
        /* Refusal repairs still-live screen runtime, whose ordinary region polls may call
         * Python. Preserve the primary safety exception without running them under it. */
        if (!valid && scope == WMCheckpointContentScope::RetainedUI) {
          source_error = PyErr_GetRaisedException();
        }
        return valid;
      },
      replaced);
  if (source_error) { PyErr_SetRaisedException(source_error); }
  if (!success) {
    if (replaced) {
      /* The previous document is already freed. Admit one reload of exactly this Restore's
       * protected safety capture into the failed document (reload_failed_restore). */
      failed_restore = {CTX_data_main(BPY_context_get()), safety->capture_id};
    }
    if (!PyErr_Occurred()) {
      raise_with_reports(PyExc_RuntimeError,
                         replaced ? "Checkpoint Restore failed after replacing the document; reload its "
                                    "protected safety checkpoint" :
                                    "Checkpoint Restore was refused before replacing the document",
                         reports);
    }
    return nullptr;
  }
  Py_RETURN_TRUE;
}

/** The terminal import can transfer its guard only to its already verified request pair. */
static PyObject *restore_one_file_call(PyObject *, PyObject *args)
{
  if (!require_main_thread()) { return nullptr; }
  PyObject *capsule;
  const char *transaction;
  if (!PyArg_ParseTuple(args, "Os:restore_one_file", &capsule, &transaction)) { return nullptr; }
  auto *restore = static_cast<NativeRestore *>(PyCapsule_GetPointer(capsule, restore_name));
  if (!restore) { return nullptr; }
  NativeCapsuleLease lease(capsule, restore->consuming);
  if (!lease) { return nullptr; }
  if (restore->one_file_session.empty() || !restore->active || restore->attempted ||
      (!restore->cold && restore->runtime != -1) ||
      !restore->base_data) {
    PyErr_SetString(PyExc_ValueError, "One-file recovery requires the prepared request checkpoint");
    return nullptr;
  }
  PyObject *validation = PyObject_CallMethod(restore->resource, "_validate", nullptr);
  if (!validation) { return nullptr; }
  Py_DECREF(validation);
  FileStamp base, runtime;
  if (!file_stamp(restore->base, base) || !(base == restore->base_stamp) ||
      (restore->runtime != -1 &&
       (!file_stamp(restore->runtime, runtime) || !(runtime == restore->runtime_stamp)))) {
    PyErr_SetString(PyExc_ValueError, "The prepared request checkpoint files changed");
    return nullptr;
  }
  const UndoCaptureScope *guard = BPY_angelo_one_file_checkpoint_guard(
      restore->one_file_session.c_str(), restore->identity.c_str(), transaction);
  if (!guard) {
    PyErr_SetString(PyExc_ValueError, "Only the terminal import's request checkpoint is admitted");
    return nullptr;
  }
  restore->attempted = true;
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  BLI_SCOPED_DEFER([&]() { BKE_reports_free(&reports); });
  Main *source = CTX_data_main(BPY_context_get());
  auto retire_import = []() { BPY_angelo_one_file_checkpoint_replacing(); };
  FunctionRef<void()> replacing = retire_import;
  const bool success = run_native_restore(*restore, reports,
      [&](Main &main, const WMCheckpointContentScope) { return &main == source && G_MAIN == source; },
      restore->one_file_replaced, guard, &replacing);
  if (!success) {
    if (!PyErr_Occurred()) {
      raise_with_reports(PyExc_RuntimeError,
                         restore->one_file_replaced ?
                             "Request checkpoint Restore failed after replacing the document" :
                             "Request checkpoint Restore was refused before replacing the document",
                         reports);
    }
    return nullptr;
  }
  Py_RETURN_TRUE;
}

static PyObject *one_file_restore_replaced_call(PyObject *, PyObject *capsule)
{
  if (!require_main_thread()) { return nullptr; }
  const auto *restore = static_cast<NativeRestore *>(PyCapsule_GetPointer(capsule, restore_name));
  if (!restore) { return nullptr; }
  return PyBool_FromLong(restore->one_file_replaced);
}
/** The safety capture identity whose reload the current failed document admits, or None. */
static PyObject *failed_restore_safety_call(PyObject *, PyObject *)
{
  if (!require_main_thread()) { return nullptr; }
  Main *main = CTX_data_main(BPY_context_get());
  if (!failed_restore.main || failed_restore.main != main || G_MAIN != main) { Py_RETURN_NONE; }
  return PyUnicode_FromString(failed_restore.safety_id.c_str());
}
/** Stop every window-manager job (icon and material previews, renders) before a Restore's safety
 * capture, with the GIL released: a job writing ID previews into Main between the capture and the
 * replacement would make the document differ from its safety capture, and an ending job thread can
 * need the GIL this Python call holds. Reading the file stops them anyway (File > Open does too). */
static PyObject *quiesce_jobs_call(PyObject *, PyObject *)
{
  if (!require_main_thread()) { return nullptr; }
  Main *main = CTX_data_main(BPY_context_get());
  Py_BEGIN_ALLOW_THREADS;
  for (wmWindowManager &wm : main->wm) {
    WM_jobs_kill_all(&wm);
  }
  Py_END_ALLOW_THREADS;
  Py_RETURN_NONE;
}
/** ``begin_restore()``: remember the document open now, just before a Restore (or Undo restore)
 * replaces it: its path, relative paths and compression (#WM_angelo_restore_begin). */
static PyObject *begin_restore_call(PyObject *, PyObject *)
{
  if (!require_main_thread()) { return nullptr; }
  WM_angelo_restore_begin(CTX_data_main(BPY_context_get()));
  Py_RETURN_NONE;
}
/** ``adopt_restored_document()``: after a Restore (or Undo restore, or a safety reload) opened its
 * private working copy, make the document remembered by ``begin_restore()`` the document the
 * person sees and saves (#WM_angelo_adopt_restored_document). It takes no path: nothing a snapshot
 * recorded can reach it. Raises ``ValueError`` when the open document is not a working copy or
 * the remembered document is not a project file. */
static PyObject *adopt_restored_document_call(PyObject *, PyObject *)
{
  if (!require_main_thread()) { return nullptr; }
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  BLI_SCOPED_DEFER([&]() { BKE_reports_free(&reports); });
  if (!WM_angelo_adopt_restored_document(BPY_context_get(), &reports)) {
    raise_with_reports(PyExc_ValueError, "The restored document kept its working copy's path", reports);
    return nullptr;
  }
  Py_RETURN_TRUE;
}
/** ``is_recovery_copy(path)``: whether ``path`` is a Restore's private working copy. */
static PyObject *is_recovery_copy_call(PyObject *, PyObject *args)
{
  PyObject *bytes = nullptr;
  if (!require_main_thread() || !PyArg_ParseTuple(args, "O&", PyUnicode_FSConverter, &bytes)) {
    return nullptr;
  }
  const bool copy = WM_angelo_recovery_copy(PyBytes_AS_STRING(bytes));
  Py_DECREF(bytes);
  return PyBool_FromLong(copy);
}
/** ``set_state_root(path)``: Angelo's state folder, whose ``checkpoints`` hold Restore's working
 * copies (#WM_angelo_recovery_copy); only a file there is ever treated as one. */
static PyObject *set_state_root_call(PyObject *, PyObject *args)
{
  const char *root;
  if (!require_main_thread() || !PyArg_ParseTuple(args, "s", &root)) { return nullptr; }
  WM_angelo_state_root_set(root);
  Py_RETURN_NONE;
}
/** Whether the open document is a restored one whose first Save over its original still asks. */
static PyObject *restored_save_pending_call(PyObject *, PyObject *)
{
  if (!require_main_thread()) { return nullptr; }
  return PyBool_FromLong(WM_angelo_restored_save_pending(CTX_data_main(BPY_context_get())));
}
/** How many add-on handler errors the latest Restore or reload printed (reported, not a failure). */
static PyObject *restore_handler_errors_call(PyObject *, PyObject *)
{
  if (!require_main_thread()) { return nullptr; }
  return PyLong_FromUnsignedLongLong(restore_handler_errors);
}
/** The Restore operator ends: a later document never inherits the reload admission. */
static PyObject *clear_failed_restore_call(PyObject *, PyObject *)
{
  if (!require_main_thread()) { return nullptr; }
  failed_restore = {};
  Py_RETURN_NONE;
}
/** Reload the protected safety pair of a Restore that failed after replacing the document.
 *
 * The failed document holds nothing of the person's: it is this Restore's own partial install.
 * So no new safety capture of it is required, but only that exact safety capture may be
 * reloaded, into that exact failed document, once. Everything else is ordinary native Restore:
 * the same verified working copies, decoding, install and initial Undo. */
static PyObject *reload_failed_restore_call(PyObject *, PyObject *capsule)
{
  if (!require_main_thread()) { return nullptr; }
  auto *restore = static_cast<NativeRestore *>(PyCapsule_GetPointer(capsule, restore_name));
  if (!restore) { return nullptr; }
  NativeCapsuleLease lease(capsule, restore->consuming);
  if (!lease) { return nullptr; }
  Main *main = CTX_data_main(BPY_context_get());
  const FailedRestore admitted = std::exchange(failed_restore, {});
  if (!restore->one_file_session.empty() || !admitted.main || admitted.main != main || G_MAIN != main ||
      restore->identity != admitted.safety_id ||
      !restore->active || restore->attempted || !restore->cold || !restore->base_data)
  {
    PyErr_SetString(PyExc_ValueError,
                    "Only the protected safety checkpoint of a Restore that failed after replacing the "
                    "document can be reloaded into it");
    return nullptr;
  }
  PyObject *validation = PyObject_CallMethod(restore->resource, "_validate", nullptr);
  if (!validation) { return nullptr; }
  Py_DECREF(validation);
  FileStamp base, runtime;
  if (!file_stamp(restore->base, base) || !(base == restore->base_stamp) ||
      !file_stamp(restore->runtime, runtime) || !(runtime == restore->runtime_stamp))
  {
    PyErr_SetString(PyExc_ValueError, "The prepared safety recovery files changed");
    return nullptr;
  }
  restore->attempted = true;
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  BLI_SCOPED_DEFER([&]() { BKE_reports_free(&reports); });
  bool replaced = false;
  const bool success = run_native_restore(*restore, reports,
      [&](Main &source, const WMCheckpointContentScope) { return &source == main && G_MAIN == main; },
      replaced);
  if (!success) {
    if (replaced) {
      failed_restore = {CTX_data_main(BPY_context_get()), restore->identity};
    }
    if (!PyErr_Occurred()) {
      raise_with_reports(PyExc_RuntimeError,
                         replaced ? "Reloading the safety checkpoint failed after replacing the document" :
                                    "Reloading the safety checkpoint was refused",
                         reports);
    }
    return nullptr;
  }
  Py_RETURN_TRUE;
}
static PyObject *close_restore_call(PyObject *, PyObject *capsule)
{
  if (!require_main_thread()) { return nullptr; }
  auto *restore = static_cast<NativeRestore *>(PyCapsule_GetPointer(capsule, restore_name));
  if (!restore) { return nullptr; }
  NativeCapsuleLease lease(capsule, restore->consuming);
  if (!lease) { return nullptr; }
  release_restore(*restore);
  if (PyErr_Occurred()) { return nullptr; }
  Py_RETURN_NONE;
}
static PyObject *capture_release_call(PyObject *, PyObject *capsule)
{
  if (!require_main_thread()) { return nullptr; }
  auto *capture = static_cast<NativeCapture *>(PyCapsule_GetPointer(capsule, capture_name));
  if (!capture) { return nullptr; }
  NativeCapsuleLease lease(capsule, capture->consuming);
  if (!lease) { return nullptr; }
  if (capture->active) {
    PyErr_SetString(PyExc_ValueError, "Close native ownership before releasing safety resources");
    return nullptr;
  }
  WM_checkpoint_content_free(capture->content);
  capture->content = nullptr;
  capture->terminal_safety = false;
  if (!capture->resources_released) {
    capture->resources_released = true;
    PyObject *result = PyObject_CallMethod(capture->owner, "abandon", nullptr);
    if (!result) { return nullptr; }
    Py_DECREF(result);
  }
  Py_RETURN_NONE;
}
#ifdef WITH_GTESTS
/** Test seam (WITH_GTESTS builds): ``bytes`` as the available RAM, less what Blender allocates from
 * now on (#WM_checkpoint_test_available_memory); ``None`` reads the OS again. */
static PyObject *test_available_memory_call(PyObject *, PyObject *bytes)
{
  if (!require_main_thread()) { return nullptr; }
  if (bytes == Py_None) {
    WM_checkpoint_test_available_memory(std::nullopt);
    Py_RETURN_NONE;
  }
  const unsigned long long available = PyLong_AsUnsignedLongLong(bytes);
  if (PyErr_Occurred()) { return nullptr; }
  WM_checkpoint_test_available_memory(uint64_t(available));
  Py_RETURN_NONE;
}
/** Test seam (WITH_GTESTS builds): the next capture's BASE binding gate ignores Sculpt sessions. */
static PyObject *test_skip_next_sculpt_gate_call(PyObject *, PyObject *)
{
  if (!require_main_thread()) { return nullptr; }
  WM_checkpoint_test_skip_next_sculpt_gate();
  Py_RETURN_NONE;
}
#endif

/* -------------------------------------------------------------------- */
/** \name GIL-Free Blend File Segmenter & RFC 7693 BLAKE2b-256
 *
 * Mirrors `angelo_agent/snapshot_blocks.py:BlendSegmenter` bit-for-bit so
 * background snapshot ingest cuts and hashes large `.blend` files in C++
 * without holding the GIL or allocating intermediate Python bytes objects
 * for already-deduplicated chunks.
 * \{ */

class Blake2b256 {
  static constexpr uint64_t IV[8] = {
      0x6a09e667f3bcc908ULL,
      0xbb67ae8584caa73bULL,
      0x3c6ef372fe94f82bULL,
      0xa54ff53a5f1d36f1ULL,
      0x510e527fade682d1ULL,
      0x9b05688c2b3e6c1fULL,
      0x1f83d9abfb41bd6bULL,
      0x5be0cd19137e2179ULL,
  };
  static constexpr uint8_t SIGMA[10][16] = {
      {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15},
      {14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3},
      {11, 8, 12, 0, 5, 2, 15, 13, 10, 14, 3, 6, 7, 1, 9, 4},
      {7, 9, 3, 1, 13, 12, 11, 14, 2, 6, 5, 10, 4, 0, 15, 8},
      {9, 0, 5, 7, 2, 4, 10, 15, 14, 1, 11, 12, 6, 8, 3, 13},
      {2, 12, 6, 10, 0, 11, 8, 3, 4, 13, 7, 5, 15, 14, 1, 9},
      {12, 5, 1, 15, 14, 13, 4, 10, 0, 7, 6, 3, 9, 2, 8, 11},
      {13, 11, 7, 14, 12, 1, 3, 9, 5, 0, 15, 4, 8, 6, 2, 10},
      {6, 15, 14, 9, 11, 3, 0, 8, 12, 2, 13, 7, 1, 4, 10, 5},
      {10, 2, 8, 4, 7, 6, 1, 5, 15, 11, 9, 14, 3, 12, 13, 0},
  };

  uint64_t h_[8];
  uint64_t t0_ = 0;
  uint64_t t1_ = 0;
  uint8_t buf_[128];
  size_t buflen_ = 0;

  static inline uint64_t rotr64(const uint64_t x, const unsigned n)
  {
    return (x >> n) | (x << (64U - n));
  }

  static inline uint64_t load_u64_le(const uint8_t *p)
  {
    return uint64_t(p[0]) | (uint64_t(p[1]) << 8) | (uint64_t(p[2]) << 16) |
           (uint64_t(p[3]) << 24) | (uint64_t(p[4]) << 32) | (uint64_t(p[5]) << 40) |
           (uint64_t(p[6]) << 48) | (uint64_t(p[7]) << 56);
  }

  static inline void store_u64_le(uint8_t *p, const uint64_t v)
  {
    p[0] = uint8_t(v & 0xffU);
    p[1] = uint8_t((v >> 8) & 0xffU);
    p[2] = uint8_t((v >> 16) & 0xffU);
    p[3] = uint8_t((v >> 24) & 0xffU);
    p[4] = uint8_t((v >> 32) & 0xffU);
    p[5] = uint8_t((v >> 40) & 0xffU);
    p[6] = uint8_t((v >> 48) & 0xffU);
    p[7] = uint8_t((v >> 56) & 0xffU);
  }

  static inline void mix(uint64_t v[16],
                         const int a,
                         const int b,
                         const int c,
                         const int d,
                         const uint64_t x,
                         const uint64_t y)
  {
    v[a] = v[a] + v[b] + x;
    v[d] = rotr64(v[d] ^ v[a], 32);
    v[c] = v[c] + v[d];
    v[b] = rotr64(v[b] ^ v[c], 24);
    v[a] = v[a] + v[b] + y;
    v[d] = rotr64(v[d] ^ v[a], 16);
    v[c] = v[c] + v[d];
    v[b] = rotr64(v[b] ^ v[c], 63);
  }

  void add_counter(const uint64_t inc)
  {
    t0_ += inc;
    if (t0_ < inc) {
      t1_++;
    }
  }

  void compress(const uint8_t block[128], const bool last)
  {
    uint64_t m[16];
    for (int i = 0; i < 16; i++) {
      m[i] = load_u64_le(block + i * 8);
    }
    uint64_t v[16];
    for (int i = 0; i < 8; i++) {
      v[i] = h_[i];
      v[i + 8] = IV[i];
    }
    v[12] ^= t0_;
    v[13] ^= t1_;
    if (last) {
      v[14] = ~v[14];
    }
    for (int r = 0; r < 12; r++) {
      const uint8_t *s = SIGMA[r % 10];
      mix(v, 0, 4, 8, 12, m[s[0]], m[s[1]]);
      mix(v, 1, 5, 9, 13, m[s[2]], m[s[3]]);
      mix(v, 2, 6, 10, 14, m[s[4]], m[s[5]]);
      mix(v, 3, 7, 11, 15, m[s[6]], m[s[7]]);
      mix(v, 0, 5, 10, 15, m[s[8]], m[s[9]]);
      mix(v, 1, 6, 11, 12, m[s[10]], m[s[11]]);
      mix(v, 2, 7, 8, 13, m[s[12]], m[s[13]]);
      mix(v, 3, 4, 9, 14, m[s[14]], m[s[15]]);
    }
    for (int i = 0; i < 8; i++) {
      h_[i] ^= v[i] ^ v[i + 8];
    }
  }

 public:
  Blake2b256() { reset(); }

  void reset()
  {
    for (int i = 0; i < 8; i++) {
      h_[i] = IV[i];
    }
    h_[0] ^= 0x01010020ULL; /* unkeyed, fanout=1, depth=1, digest_size=32 */
    t0_ = 0;
    t1_ = 0;
    buflen_ = 0;
  }

  void update(const uint8_t *data, size_t len)
  {
    while (len > 0) {
      if (buflen_ == 128) {
        add_counter(128);
        compress(buf_, false);
        buflen_ = 0;
      }
      if (buflen_ == 0 && len > 128) {
        add_counter(128);
        compress(data, false);
        data += 128;
        len -= 128;
        continue;
      }
      const size_t take = std::min(len, size_t(128) - buflen_);
      std::memcpy(buf_ + buflen_, data, take);
      buflen_ += take;
      data += take;
      len -= take;
    }
  }

  std::array<uint8_t, 32> finalize()
  {
    add_counter(uint64_t(buflen_));
    std::memset(buf_ + buflen_, 0, size_t(128) - buflen_);
    compress(buf_, true);
    std::array<uint8_t, 32> out{};
    for (int i = 0; i < 4; i++) {
      store_u64_le(out.data() + i * 8, h_[i]);
    }
    return out;
  }
};

struct BlendSegmentEntry {
  uint64_t offset = 0;
  uint64_t length = 0;
  std::array<uint8_t, 32> digest{};
};

struct BlendSegmentResult {
  Vector<BlendSegmentEntry> segments;
  std::array<uint8_t, 32> file_digest{};
  const char *format = "fixed";
  uint64_t blocks = 0;
  const char *fallback = "";
  uint64_t read_bytes = 0;
  int io_error = 0;
};

static bool fd_seek_zero(const int fd)
{
  /* On Windows the C runtime ends the process for a descriptor that is not open. */
  if (!BLI_file_descriptor_is_open(fd)) {
    errno = EBADF;
    return false;
  }
#ifdef WIN32
  return _lseeki64(fd, 0, SEEK_SET) == 0;
#else
  return lseek(fd, 0, SEEK_SET) == 0;
#endif
}

static ptrdiff_t fd_read_some(const int fd, uint8_t *dst, const size_t max_bytes)
{
#ifdef WIN32
  const unsigned int to_read = static_cast<unsigned int>(
      std::min<size_t>(max_bytes, size_t(INT_MAX)));
  return _read(fd, dst, to_read);
#else
  while (true) {
    const ssize_t n = read(fd, dst, max_bytes);
    if (n < 0 && errno == EINTR) {
      continue;
    }
    return n;
  }
#endif
}

class BlendFdStream {
  static constexpr size_t BUF_SIZE = 256 * 1024;
  /* How much is read between two asks of `stop_`: a whole scene file is read with the GIL released,
   * so this is where a cancelled snapshot ingest is noticed (2.3.0 Windows audit, AUD-W4-04). */
  static constexpr uint64_t STOP_CHECK_BYTES = 64ULL * 1024ULL * 1024ULL;
  int fd_ = -1;
  FunctionRef<bool()> stop_;
  uint64_t unchecked_ = 0;
  std::unique_ptr<uint8_t[]> buf_;
  size_t pos_ = 0;
  size_t len_ = 0;
  uint8_t pushback_[64]{};
  size_t pushback_pos_ = 0;
  size_t pushback_len_ = 0;
  bool eof_ = false;

  bool refill()
  {
    if (eof_ || io_error != 0) {
      return false;
    }
    if (stop_ && unchecked_ >= STOP_CHECK_BYTES) {
      unchecked_ = 0;
      if (stop_()) {
        io_error = ECANCELED;
        eof_ = true;
        return false;
      }
    }
    const ptrdiff_t n = fd_read_some(fd_, buf_.get(), BUF_SIZE);
    if (n < 0) {
      io_error = errno ? errno : EIO;
      eof_ = true;
      return false;
    }
    if (n == 0) {
      eof_ = true;
      return false;
    }
    pos_ = 0;
    len_ = size_t(n);
    unchecked_ += uint64_t(n);
    return true;
  }

 public:
  int io_error = 0;

  /* `fd` was checked by `segment_blend_fd` (`fd_seek_zero`); `stop` (may be empty) is asked every
   * `STOP_CHECK_BYTES` read, and a true answer ends the stream with `ECANCELED`. */
  explicit BlendFdStream(const int fd, const FunctionRef<bool()> stop = {})
      : fd_(fd), stop_(stop), buf_(std::make_unique<uint8_t[]>(BUF_SIZE))
  {
  }

  void unread(const uint8_t *data, const size_t count)
  {
    if (count == 0) {
      return;
    }
    const size_t remaining = pushback_len_ - pushback_pos_;
    BLI_assert(count + remaining <= sizeof(pushback_));
    if (remaining > 0) {
      std::memmove(pushback_ + count, pushback_ + pushback_pos_, remaining);
    }
    std::memcpy(pushback_, data, count);
    pushback_pos_ = 0;
    pushback_len_ = count + remaining;
  }

  size_t read_exact(uint8_t *dst, const size_t count)
  {
    size_t done = 0;
    while (done < count) {
      if (pushback_pos_ < pushback_len_) {
        const size_t take = std::min(count - done, pushback_len_ - pushback_pos_);
        std::memcpy(dst + done, pushback_ + pushback_pos_, take);
        pushback_pos_ += take;
        done += take;
        continue;
      }
      if (pos_ < len_) {
        const size_t take = std::min(count - done, len_ - pos_);
        std::memcpy(dst + done, buf_.get() + pos_, take);
        pos_ += take;
        done += take;
        continue;
      }
      if (!refill()) {
        break;
      }
    }
    return done;
  }

  uint64_t hash_up_to(const uint64_t count, Blake2b256 &seg_hasher, Blake2b256 &whole_hasher)
  {
    uint64_t done = 0;
    while (done < count) {
      if (pushback_pos_ < pushback_len_) {
        const size_t take = size_t(std::min<uint64_t>(count - done, pushback_len_ - pushback_pos_));
        const uint8_t *ptr = pushback_ + pushback_pos_;
        seg_hasher.update(ptr, take);
        whole_hasher.update(ptr, take);
        pushback_pos_ += take;
        done += take;
        continue;
      }
      if (pos_ < len_) {
        const size_t take = size_t(std::min<uint64_t>(count - done, len_ - pos_));
        const uint8_t *ptr = buf_.get() + pos_;
        seg_hasher.update(ptr, take);
        whole_hasher.update(ptr, take);
        pos_ += take;
        done += take;
        continue;
      }
      if (!refill()) {
        break;
      }
    }
    return done;
  }
};

static inline bool is_ascii_digit(const uint8_t c)
{
  return c >= '0' && c <= '9';
}

static inline int32_t read_i32_le(const uint8_t *p)
{
  const uint32_t v = uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) |
                     (uint32_t(p[3]) << 24);
  return static_cast<int32_t>(v);
}

static inline int32_t read_i32_be(const uint8_t *p)
{
  const uint32_t v = (uint32_t(p[0]) << 24) | (uint32_t(p[1]) << 16) | (uint32_t(p[2]) << 8) |
                     uint32_t(p[3]);
  return static_cast<int32_t>(v);
}

static inline int64_t read_i64_le(const uint8_t *p)
{
  const uint64_t v = uint64_t(p[0]) | (uint64_t(p[1]) << 8) | (uint64_t(p[2]) << 16) |
                     (uint64_t(p[3]) << 24) | (uint64_t(p[4]) << 32) | (uint64_t(p[5]) << 40) |
                     (uint64_t(p[6]) << 48) | (uint64_t(p[7]) << 56);
  return static_cast<int64_t>(v);
}

static void segment_blend_fd(const int fd,
                             const int64_t expected_size,
                             BlendSegmentResult &out,
                             const FunctionRef<bool()> stop)
{
  constexpr uint64_t MAX_SEGMENT_BYTES = 1024ULL * 1024ULL;
  constexpr uint64_t STANDALONE_BLOCK_BYTES = 64ULL * 1024ULL;
  constexpr uint64_t GROUP_TARGET_BYTES = 16ULL * 1024ULL;
  constexpr size_t V1_HEADER_BYTES = 17;

  if (!fd_seek_zero(fd)) {
    out.io_error = errno ? errno : EIO;
    return;
  }

  BlendFdStream stream(fd, stop);
  Blake2b256 whole_hasher;
  uint64_t position = 0;

  auto emit_fixed_tail = [&]() {
    while (true) {
      Blake2b256 seg_hasher;
      const uint64_t seg_offset = position;
      const uint64_t got = stream.hash_up_to(MAX_SEGMENT_BYTES, seg_hasher, whole_hasher);
      if (got == 0) {
        break;
      }
      position += got;
      out.segments.append({seg_offset, got, seg_hasher.finalize()});
    }
  };

  uint8_t header[V1_HEADER_BYTES];
  const size_t header_read = stream.read_exact(header, V1_HEADER_BYTES);
  if (stream.io_error != 0) {
    out.io_error = stream.io_error;
    return;
  }

  enum class Layout { Fixed, V1, V0 };
  Layout layout = Layout::Fixed;
  size_t header_size = 0;
  size_t bhead_size = 0;
  bool big_endian = false;

  if (header_read >= 7 && std::memcmp(header, "BLENDER", 7) == 0) {
    if (header_read >= V1_HEADER_BYTES && header[7] == '1' && header[8] == '7' &&
        header[9] == '-' && header[10] == '0' && header[11] == '1' && header[12] == 'v' &&
        is_ascii_digit(header[13]) && is_ascii_digit(header[14]) && is_ascii_digit(header[15]) &&
        is_ascii_digit(header[16]))
    {
      layout = Layout::V1;
      header_size = V1_HEADER_BYTES;
      bhead_size = 32;
      out.format = "blocks-v1";
    }
    else if (header_read >= 12 && (header[7] == '_' || header[7] == '-') &&
             (header[8] == 'v' || header[8] == 'V') && is_ascii_digit(header[9]) &&
             is_ascii_digit(header[10]) && is_ascii_digit(header[11]))
    {
      layout = Layout::V0;
      header_size = 12;
      bhead_size = (header[7] == '_') ? 20 : 24;
      big_endian = (header[8] == 'V');
      out.format = "blocks-v0";
    }
  }

  if (layout == Layout::Fixed) {
    out.format = "fixed";
    out.fallback = "unrecognized or compressed file header";
    stream.unread(header, header_read);
    emit_fixed_tail();
    out.io_error = stream.io_error;
    out.read_bytes = position;
    out.file_digest = whole_hasher.finalize();
    return;
  }

  /* Emit header segment and push back any excess bytes read past header_size. */
  {
    Blake2b256 hdr_hasher;
    hdr_hasher.update(header, header_size);
    whole_hasher.update(header, header_size);
    out.segments.append({0, uint64_t(header_size), hdr_hasher.finalize()});
    position = uint64_t(header_size);
    if (header_read > header_size) {
      stream.unread(header + header_size, header_read - header_size);
    }
  }

  bool group_open = false;
  uint64_t group_offset = 0;
  uint64_t group_size = 0;
  Blake2b256 group_hasher;

  auto flush_group = [&]() {
    if (group_open) {
      out.segments.append({group_offset, group_size, group_hasher.finalize()});
      group_open = false;
      group_size = 0;
    }
  };

  uint8_t head[32];
  while (true) {
    const size_t got_head = stream.read_exact(head, bhead_size);
    if (stream.io_error != 0) {
      out.io_error = stream.io_error;
      return;
    }
    if (got_head == 0) {
      break;
    }
    if (got_head < bhead_size) {
      out.fallback = "truncated block header";
      stream.unread(head, got_head);
      break;
    }
    const int64_t length = (layout == Layout::V1) ?
                               read_i64_le(head + 16) :
                               int64_t(big_endian ? read_i32_be(head + 4) : read_i32_le(head + 4));
    if (length < 0 || int64_t(position) > expected_size - int64_t(bhead_size) ||
        length > expected_size - int64_t(position) - int64_t(bhead_size))
    {
      out.fallback = "block length outside the file";
      stream.unread(head, bhead_size);
      break;
    }
    out.blocks++;
    const uint64_t total = uint64_t(bhead_size) + uint64_t(length);
    const bool is_endb = (std::memcmp(head, "ENDB", 4) == 0);
    if (total >= STANDALONE_BLOCK_BYTES) {
      flush_group();
      Blake2b256 seg_hasher;
      const uint64_t first_offset = position;
      seg_hasher.update(head, bhead_size);
      whole_hasher.update(head, bhead_size);
      const uint64_t first_target = std::min<uint64_t>(uint64_t(length),
                                                       MAX_SEGMENT_BYTES - uint64_t(bhead_size));
      const uint64_t first_got = stream.hash_up_to(first_target, seg_hasher, whole_hasher);
      if (stream.io_error != 0) {
        out.io_error = stream.io_error;
        return;
      }
      position += uint64_t(bhead_size) + first_got;
      out.segments.append({first_offset, uint64_t(bhead_size) + first_got, seg_hasher.finalize()});
      uint64_t remaining = uint64_t(length) - first_got;
      while (remaining > 0) {
        Blake2b256 piece_hasher;
        const uint64_t piece_offset = position;
        const uint64_t piece_target = std::min<uint64_t>(MAX_SEGMENT_BYTES, remaining);
        const uint64_t piece_got = stream.hash_up_to(piece_target, piece_hasher, whole_hasher);
        if (stream.io_error != 0) {
          out.io_error = stream.io_error;
          return;
        }
        if (piece_got == 0) {
          out.fallback = "truncated block data";
          break;
        }
        position += piece_got;
        remaining -= piece_got;
        out.segments.append({piece_offset, piece_got, piece_hasher.finalize()});
      }
    }
    else {
      const bool is_data = (std::memcmp(head, "DATA", 4) == 0);
      if (group_open && (!is_data || group_size >= GROUP_TARGET_BYTES)) {
        flush_group();
      }
      if (!group_open) {
        group_open = true;
        group_offset = position;
        group_size = 0;
        group_hasher.reset();
      }
      group_hasher.update(head, bhead_size);
      whole_hasher.update(head, bhead_size);
      group_size += uint64_t(bhead_size);
      position += uint64_t(bhead_size);
      const uint64_t data_got = stream.hash_up_to(uint64_t(length), group_hasher, whole_hasher);
      if (stream.io_error != 0) {
        out.io_error = stream.io_error;
        return;
      }
      group_size += data_got;
      position += data_got;
      if (data_got < uint64_t(length)) {
        out.fallback = "truncated block data";
        break;
      }
    }
    if (is_endb) {
      break;
    }
  }

  flush_group();
  emit_fixed_tail();
  out.io_error = stream.io_error;
  out.read_bytes = position;
  out.file_digest = whole_hasher.finalize();
}

static PyObject *segment_blend_file_call(PyObject *, PyObject *args)
{
  int fd = -1;
  long long expected_size = 0;
  PyObject *cancelled = Py_None;
  if (!PyArg_ParseTuple(args, "iL|O", &fd, &expected_size, &cancelled)) {
    return nullptr;
  }
  if (fd < 0 || expected_size < 0 || !BLI_file_descriptor_is_open(fd)) {
    PyErr_SetString(
        PyExc_ValueError, "A valid open file descriptor and non-negative size are required");
    return nullptr;
  }
  if (cancelled != Py_None && !PyCallable_Check(cancelled)) {
    PyErr_SetString(PyExc_TypeError, "cancelled must be a callable or None");
    return nullptr;
  }
  /* The file is read with the GIL released: read a duplicate of its descriptor, which no other
   * thread can close meanwhile (a closed one ends the process in Windows' C runtime), and which no
   * program started meanwhile inherits. The caller keeps the one it gave open through this call;
   * the two share a file position, which only this call moves while it runs. */
#ifdef WIN32
  /* Made non-inheritable in one step (`_dup` makes an inheritable handle first). */
  HANDLE duplicate = nullptr;
  if (!DuplicateHandle(GetCurrentProcess(),
                       reinterpret_cast<HANDLE>(_get_osfhandle(fd)),
                       GetCurrentProcess(),
                       &duplicate,
                       0,
                       FALSE,
                       DUPLICATE_SAME_ACCESS))
  {
    PyErr_SetFromWindowsErr(0);
    return nullptr;
  }
  const int own = _open_osfhandle(reinterpret_cast<intptr_t>(duplicate),
                                  _O_RDONLY | _O_BINARY | _O_NOINHERIT);
  if (own < 0) {
    CloseHandle(duplicate);
    PyErr_SetString(PyExc_OSError, "The snapshot's file could not be opened again");
    return nullptr;
  }
#else
  const int own = fcntl(fd, F_DUPFD_CLOEXEC, 0);
  if (own < 0) {
    PyErr_SetFromErrno(PyExc_OSError);
    return nullptr;
  }
#endif
  /* Closed on every way out, an exception's included. */
  struct OwnedDescriptor {
    int descriptor;
    ~OwnedDescriptor()
    {
#ifdef WIN32
      _close(this->descriptor);
#else
      close(this->descriptor);
#endif
    }
  } owned{own};

  BlendSegmentResult result;
  bool stopped = false;
  bool stop_failed = false;
  try {
    /* The GIL is released for the read and held again on every way out of this block. */
    struct ReleasedGIL {
      PyThreadState *state = PyEval_SaveThread();
      ~ReleasedGIL()
      {
        if (state != nullptr) {
          PyEval_RestoreThread(state);
        }
      }
    } released;
    /* `cancelled()`, asked with the GIL held again: true (or an error, which is raised) stops,
     * and it is never asked again after. */
    auto stop = [&]() -> bool {
      if (cancelled == Py_None || stopped) {
        return stopped;
      }
      PyEval_RestoreThread(released.state);
      released.state = nullptr;
      PyObject *answer = PyObject_CallNoArgs(cancelled);
      const int truth = answer ? PyObject_IsTrue(answer) : -1;
      Py_XDECREF(answer);
      released.state = PyEval_SaveThread();
      stop_failed = truth < 0;
      stopped = truth != 0;
      return stopped;
    };
    segment_blend_fd(owned.descriptor, int64_t(expected_size), result, stop);
  }
  catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
  catch (...) {
    PyErr_SetString(PyExc_RuntimeError, "The snapshot's file could not be segmented");
    return nullptr;
  }

  if (stop_failed) {
    return nullptr; /* The error `cancelled()` raised. */
  }
  if (stopped) {
    Py_RETURN_NONE; /* Cancelled: nothing segmented (`snapshot_blocks.CANCELLED`). */
  }
  if (result.io_error != 0) {
    errno = result.io_error;
    PyErr_SetFromErrno(PyExc_OSError);
    return nullptr;
  }

  PyObject *py_segments = PyList_New(Py_ssize_t(result.segments.size()));
  if (!py_segments) {
    return nullptr;
  }
  for (int64_t i = 0; i < result.segments.size(); i++) {
    const BlendSegmentEntry &seg = result.segments[i];
    PyObject *item = Py_BuildValue("(KKy#)",
                                   static_cast<unsigned long long>(seg.offset),
                                   static_cast<unsigned long long>(seg.length),
                                   reinterpret_cast<const char *>(seg.digest.data()),
                                   Py_ssize_t(32));
    if (!item) {
      Py_DECREF(py_segments);
      return nullptr;
    }
    PyList_SET_ITEM(py_segments, Py_ssize_t(i), item);
  }

  PyObject *ret = Py_BuildValue("(Oy#sKsK)",
                                py_segments,
                                reinterpret_cast<const char *>(result.file_digest.data()),
                                Py_ssize_t(32),
                                result.format,
                                static_cast<unsigned long long>(result.blocks),
                                result.fallback,
                                static_cast<unsigned long long>(result.read_bytes));
  Py_DECREF(py_segments);
  return ret;
}

/** \} */

static PyMethodDef methods[] = {
    {"capture", capture_call, METH_VARARGS, nullptr},
    {"capture_facts", facts_call, METH_VARARGS, nullptr},
    {"capture_post", post_call, METH_VARARGS, nullptr},
    {"capture_hasher", capture_hasher_call, METH_VARARGS, nullptr},
    {"capture_bind", capture_bind_call, METH_VARARGS, nullptr},
    {"capture_close", close_call, METH_O, nullptr},
    {"capture_abort", abort_call, METH_VARARGS, nullptr},
    {"capture_release", capture_release_call, METH_O, nullptr},
    {"restore_admission", restore_admission_call, METH_VARARGS, nullptr},
    {"restore_admission_state", restore_admission_state_call, METH_O, nullptr},
    {"restore_admission_begin_target", restore_admission_begin_target_call, METH_VARARGS, nullptr},
    {"restore_admission_end_target", restore_admission_end_target_call, METH_O, nullptr},
    {"prepare_restore", prepare_restore_call, METH_VARARGS, nullptr},
    {"prepare_one_file_restore", prepare_one_file_restore_call, METH_O, nullptr},
    {"restore_one_file", restore_one_file_call, METH_VARARGS, nullptr},
    {"one_file_restore_replaced", one_file_restore_replaced_call, METH_O, nullptr},
    {"restore", restore_call, METH_VARARGS, nullptr},
    {"close_restore", close_restore_call, METH_O, nullptr},
    {"failed_restore_safety", failed_restore_safety_call, METH_NOARGS, nullptr},
    {"clear_failed_restore", clear_failed_restore_call, METH_NOARGS, nullptr},
    {"reload_failed_restore", reload_failed_restore_call, METH_O, nullptr},
    {"restore_handler_errors", restore_handler_errors_call, METH_NOARGS, nullptr},
    {"quiesce_jobs", quiesce_jobs_call, METH_NOARGS, nullptr},
    {"begin_restore", begin_restore_call, METH_NOARGS, nullptr},
    {"adopt_restored_document", adopt_restored_document_call, METH_NOARGS, nullptr},
    {"is_recovery_copy", is_recovery_copy_call, METH_VARARGS, nullptr},
    {"restored_save_pending", restored_save_pending_call, METH_NOARGS, nullptr},
    {"set_state_root", set_state_root_call, METH_VARARGS, nullptr},
    {"_segment_blend_file", segment_blend_file_call, METH_VARARGS, nullptr},
#ifdef WITH_GTESTS
    {"_test_skip_next_sculpt_gate", test_skip_next_sculpt_gate_call, METH_NOARGS, nullptr},
    {"_test_available_memory", test_available_memory_call, METH_O, nullptr},
#endif
    {nullptr, nullptr, 0, nullptr},
};
static PyModuleDef module = {PyModuleDef_HEAD_INIT, "_angelo_checkpoint", nullptr, -1, methods};
}  // namespace
PyObject *BPY_angelo_checkpoint_module()
{
  PyObject *mod = PyModule_Create(&module);
  /* WM_checkpoint_capture_write never packs external files into the live document, so the
   * add-on need not hold Automatically Pack Resources off around a capture
   * (checkpoint_images.capture_packs), and the snapshot keeps the artist's setting. */
  if (mod && PyModule_AddObjectRef(mod, "capture_never_packs", Py_True) < 0) {
    Py_DECREF(mod);
    return nullptr;
  }
  if (mod) {
    PyObject *modules = PyImport_GetModuleDict();
    PyObject *bpy_mod = modules ? PyDict_GetItemString(modules, "_bpy") : nullptr;
    if (bpy_mod && BPY_angelo_wake_register_extra(bpy_mod) < 0) {
      Py_DECREF(mod);
      return nullptr;
    }
  }
  return mod;
}
}  // namespace blender
