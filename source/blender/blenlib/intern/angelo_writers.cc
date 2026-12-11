/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 * The confinement's gate at Blender's writers (BLI_angelo_writers.hh, doc/angelo/script_confinement.rst).
 */

#include <atomic>
#include <cctype>

#include "BLI_angelo_writers.hh"
#include "BLI_fileops.hh"

namespace blender::angelo_writers {

static std::atomic<const Gate *> installed{nullptr};

static thread_local const Job *thread_job = nullptr;
static thread_local const InputScope *thread_inputs = nullptr;
static thread_local const void *thread_argument_options = nullptr;

void gate_set(const Gate *gate)
{
  installed.store(gate);
}

const Gate *gate_get()
{
  return installed.load();
}

bool leaves_its_folder(const std::string_view text)
{
  if (text.empty()) {
    return false;
  }
  if (text[0] == '/' || text[0] == '\\' ||
      (text.size() >= 2 && std::isalpha(static_cast<unsigned char>(text[0])) && text[1] == ':'))
  {
    return true; /* Absolute, root-relative, a share, or a drive's current folder. */
  }
  size_t start = 0;
  while (start <= text.size()) {
    const size_t separator = text.find_first_of("/\\", start);
    const size_t end = separator == std::string_view::npos ? text.size() : separator;
    if (text.compare(start, end - start, "..") == 0) {
      return true;
    }
    start = end + 1;
  }
  return false;
}

Job job_begin()
{
  Job job{false, true, 0, 0, nullptr, nullptr};
  if (const Gate *gate = gate_get()) {
    job.inside = gate->inside() || gate->regions() > 0;
    job.own = gate->own != nullptr ? gate->own() : 0;
    job.chat = gate->chat != nullptr ? gate->chat() : 0;
  }
  return job;
}

JobScope::JobScope(const Job *job) : previous_(thread_job)
{
  thread_job = job;
}

JobScope::~JobScope()
{
  thread_job = previous_;
}

/** A job begun inside a confined run carries that run's frozen verified pin; a person-started job
 * captures a verified job-scoped root set on the main thread when it starts so unrelated main-thread
 * edits never touch or block it. */
static void *bind_run_pin(const Job &job, const BLI_FileGate *&bound_gate)
{
  const BLI_FileGate *gate = BLI_fileops_gate_get();
  if (gate == nullptr || gate->bind_job == nullptr) {
    return nullptr;
  }
  if (!job.inside) {
    if (gate->bind_person_job != nullptr) {
      gate->bind_person_job(&job);
      bound_gate = gate;
    }
    return nullptr;
  }
  if (gate->capture_job == nullptr) {
    return nullptr;
  }
  void *pin = gate->capture_job();
  if (pin != nullptr) {
    gate->bind_job(&job, pin);
    bound_gate = gate;
  }
  return pin;
}

static void unbind_run_pin(const Job &job, const BLI_FileGate *gate, void *pin)
{
  if (gate == nullptr) {
    return;
  }
  if (gate->bind_job != nullptr) {
    gate->bind_job(&job, nullptr);
  }
  if (pin != nullptr && gate->release_job != nullptr) {
    gate->release_job(pin);
  }
}

OwnJob::OwnJob() : job_(job_begin()), active_(thread_job == nullptr), previous_(thread_job)
{
  if (active_) {
    pin_ = bind_run_pin(job_, pin_gate_);
    thread_job = &job_;
  }
}

OwnJob::~OwnJob()
{
  if (active_) {
    thread_job = previous_;
    unbind_run_pin(job_, pin_gate_, pin_);
  }
}

HeldJob::HeldJob() : job_(job_begin())
{
  pin_ = bind_run_pin(job_, pin_gate_);
}

HeldJob::~HeldJob()
{
  unbind_run_pin(job_, pin_gate_, pin_);
}

const Job *current_job()
{
  return thread_job;
}

static Job refusal_job(const Job *outer)
{
  Job job = outer ? *outer : job_begin();
  if (outer != nullptr && job.pin_owner == nullptr) {
    job.pin_owner = outer;
  }
  return job;
}

RefusalScope::RefusalScope() : job_(refusal_job(thread_job)), scope_(&job_)
{
  job_.refusals = this;
}

void RefusalScope::record(const char *message, const char *path)
{
  std::lock_guard lock(mutex_);
  if (message_.load(std::memory_order_relaxed) == nullptr) {
    path_ = path;
    message_.store(message, std::memory_order_release);
  }
}

const char *RefusalScope::message() const
{
  return message_.load(std::memory_order_acquire);
}

const char *RefusalScope::path() const
{
  return path_.c_str();
}

void RefusalScope::report() const
{
  if (const char *reason = message()) {
    const Gate *gate = gate_get();
    if (gate && gate->report_refusal) {
      gate->report_refusal(reason, path());
    }
  }
}

static const char *record_refusal(const Job *job, const char *message, const char *path)
{
  if (job && job->refusals) {
    job->refusals->record(message, path);
  }
  return message;
}

void record_failure(const char *message, const char *path)
{
  record_refusal(thread_job, message, path);
}

ArgumentPath::ArgumentPath(const void *options) : previous_(thread_argument_options)
{
  thread_argument_options = options;
}

ArgumentPath::~ArgumentPath()
{
  thread_argument_options = previous_;
}

bool ArgumentPath::is_for(const void *options)
{
  return options != nullptr && options == thread_argument_options;
}

InputScope::InputScope(Span<Input> inputs, const bool argument_path, const DerivedPath *derived)
    : inputs_(inputs), previous_(thread_inputs), argument_path_(argument_path), derived_(derived)
{
  thread_inputs = this;
}

InputScope::~InputScope()
{
  thread_inputs = previous_;
}

/** Collect location votes and note any explicitly set refinement in the same input scan. */
static int input_steering(const Gate &gate,
                         Span<Input> inputs,
                         FunctionRef<const void *()> original_data,
                         bool &refinement_set)
{
  int steering = NOT_STEERED;
  for (const Input &input : inputs) {
    if (input.owner == nullptr) {
      continue;
    }
    const auto resolve = input.data == inputs.first().data ? original_data : nullptr;
    const int setter = gate.input_setter(input, resolve);
    if (setter == INVALID_INPUT) {
      return 0;
    }
    if (setter == NOT_STEERED) {
      continue;
    }
    if (input.kind == InputKind::Refinement) {
      refinement_set = true;
      continue;
    }
    if (setter == 0 || (steering != NOT_STEERED && steering != setter)) {
      return 0;
    }
    steering = setter;
  }
  return steering;
}

static const char *refusal_for_path(const char *path,
                                   Span<Input> inputs,
                                   FunctionRef<const void *()> original_data,
                                   const bool folder,
                                   const bool argument_path,
                                   const DerivedPath *derived,
                                   const bool create = true)
{
  const Gate *gate = gate_get();
  if (gate == nullptr || path == nullptr || path[0] == '\0') {
    return nullptr;
  }
  /* Evaluated cache writers can resolve the tag for both provenance and the typed-path check. Keep that
   * work lazy, and resolve just once even if several properties use the same data. */
  const bool has_original = bool(original_data);
  const void *original = nullptr;
  bool resolved = false;
  auto resolve_original = [&]() {
    if (!resolved) {
      original = original_data();
      resolved = true;
    }
    return original;
  };
  bool refinement_set = false;
  int steering = input_steering(
      *gate, inputs, has_original ? FunctionRef<const void *()>(resolve_original) : nullptr, refinement_set);
  if (steering == NOT_STEERED && refinement_set && !argument_path) {
    /* A changed format can still select a file to overwrite. Judge the destination with
     * no chat authority. An argument path already has the file gate's check. */
    steering = 0;
  }
  const Job *job = thread_job;
  const bool outside_job = job == nullptr || (job->begun && !job->inside);
  if (steering == NOT_STEERED && outside_job) {
    if (job != nullptr && job->own != 0 && gate->unsteered_owned_job_allowed != nullptr &&
        !gate->unsteered_owned_job_allowed(path, job->own))
    {
      return record_refusal(job, gate->refusal, path);
    }
    return nullptr;
  }
  Input tag = inputs.is_empty() ? Input{InputKind::Location, nullptr, nullptr, Property::None} :
                                  inputs.first();
  if (has_original) {
    tag.data = resolve_original();
  }
  /* Asked only now, right before the write: the judge may create the file or folder it accepts. */
  const PathAccess access = gate->path_access(path, tag, steering, folder, derived, create);
  if (access == PathAccess::Allowed) {
    return nullptr;
  }
  const bool persons_write = outside_job && !gate->inside();
  const char *message = gate->refusal;
  if (persons_write && access == PathAccess::ChatWorkspace && gate->workspace_refusal) {
    message = gate->workspace_refusal;
  }
  else if (persons_write && access == PathAccess::Refused && steering > 0 && gate->steered_refusal) {
    /* A positive vote identifies a known path choice. Zero also represents unknown or mixed
     * provenance and refinement-only judgment, so it cannot tell the person who chose the path. */
    message = gate->steered_refusal;
  }
  return record_refusal(job, message, path);
}

const char *refusal_for(const char *path,
                        Span<Input> inputs,
                        FunctionRef<const void *()> original_data,
                        const DerivedPath *derived)
{
  return refusal_for_path(path, inputs, original_data, false, false, derived);
}

const char *refusal(const char *path, const DerivedPath *derived)
{
  const InputScope *scope = thread_inputs;
  return refusal_for_path(path,
                          scope ? scope->inputs() : Span<Input>(),
                          nullptr,
                          false,
                          scope && scope->argument_path(),
                          derived ? derived : (scope ? scope->derived() : nullptr));
}

const char *refusal_folder(const char *path,
                           Span<Input> inputs,
                           FunctionRef<const void *()> original_data,
                           const DerivedPath *derived)
{
  return refusal_for_path(path, inputs, original_data, true, false, derived);
}

const char *refusal_folder(const char *path, const DerivedPath *derived)
{
  const InputScope *scope = thread_inputs;
  return refusal_for_path(path,
                          scope ? scope->inputs() : Span<Input>(),
                          nullptr,
                          true,
                          scope && scope->argument_path(),
                          derived ? derived : (scope ? scope->derived() : nullptr));
}

const char *refusal_folder_check(const char *path,
                                 Span<Input> inputs,
                                 FunctionRef<const void *()> original_data,
                                 const DerivedPath *derived)
{
  return refusal_for_path(path, inputs, original_data, true, false, derived, false);
}

}  // namespace blender::angelo_writers
