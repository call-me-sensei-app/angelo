/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 * \brief The confinement's gate at Blender's writers (Angelo, doc/angelo/script_confinement.rst, "Writers that read
 * their path from data").
 *
 * Blender's writers build the path they write from data: the render output and its view suffixes, extension and
 * template values; a File Output node's folder, file name and items; a cache's folder and name; a bake's folder and
 * the names of what it bakes; an image's or a text's file. A confined agent script can set that data (a timer it
 * left, a handler, before or while a job runs), and the writer, unconfined, would then write where the script chose.
 *
 * The data decides, not the place (the re-read of f9f24cc6ffd): every such writer declares the inputs its path is
 * built from (`Input`: a property of data in a data-block). A write is judged when any input was set by a confined
 * script or a script supplied its location data, or when its job began inside a script region (`job_begin`).
 * Location inputs determine which chat, if any, chose the destination. Refinements can require a judgement
 * without choosing a chat. The Python layer installs the gate; without it nothing is refused.
 */

#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <optional>
#include <string>
#include <type_traits>
#include <string_view>
#include <variant>

#include "BLI_function_ref.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

namespace blender {
struct BLI_FileGate; /* BLI_fileops.hh: how a job captures and binds its confined run. */
struct PointerRNA;
}  // namespace blender

namespace blender::angelo_writers {

/** No location input came from a confined script. Zero means steered with no single known chat. */
constexpr int NOT_STEERED = -1;

/** A malformed input declaration must require a judgement regardless of its kind. */
constexpr int INVALID_INPUT = -2;

enum class InputKind : uint8_t {
  Location,   /* A file path or directory. */
  NamePart,   /* A string joined to the path. Maker provenance applies only if it can leave its folder. */
  Refinement, /* A format, switch, number, or other setting that does not choose a location. */
};

/* A writer must use one of these pairs. The confined setter indexes the same list, so properties
 * that no writer reads need no instance record. Use the RNA type that defines the property. */
#define ANGELO_WRITER_PROPERTIES(X, NAME_PART) \
  X(BakeSettings, filepath) \
  X(BakeSettings, use_automatic_name) \
  X(BakeSettings, use_split_materials) \
  X(CompositorNodeOutputFile, directory) \
  NAME_PART(CompositorNodeOutputFile, file_name) \
  X(CompositorNodeOutputFile, use_file_extension) \
  X(DynamicPaintSurface, image_fileformat) \
  X(DynamicPaintSurface, image_output_path) \
  NAME_PART(DynamicPaintSurface, output_name_a) \
  NAME_PART(DynamicPaintSurface, output_name_b) \
  X(FFmpegSettings, format) \
  X(FluidDomainSettings, cache_data_format) \
  X(FluidDomainSettings, cache_directory) \
  X(FluidDomainSettings, cache_mesh_format) \
  X(FluidDomainSettings, cache_noise_format) \
  X(FluidDomainSettings, cache_particle_format) \
  NAME_PART(ID, name) \
  X(Image, filepath) \
  X(Image, source) \
  X(ImageFormatSettings, file_format) \
  X(ImageFormatSettings, media_type) \
  X(ImageFormatSettings, views_format) \
  X(ImageStrip, directory) \
  X(Library, filepath) \
  NAME_PART(Modifier, name) \
  X(MovieClip, filepath) \
  X(MovieClip, use_proxy_custom_directory) \
  X(MovieClipProxy, directory) \
  X(MovieStrip, filepath) \
  X(MultiresModifier, filepath) \
  NAME_PART(Node, name) \
  NAME_PART(NodeCompositorFileOutputItem, name) \
  X(NodesModifier, bake_directory) \
  X(NodesModifier, bake_target) \
  X(NodesModifierBake, bake_target) \
  X(NodesModifierBake, directory) \
  X(NodesModifierBake, use_custom_path) \
  X(OceanModifier, filepath) \
  X(PointCache, filepath) \
  X(PointCache, index) \
  NAME_PART(PointCache, name) \
  X(PointCache, use_disk_cache) \
  X(PointCache, use_external) \
  X(PointCache, use_library_path) \
  X(RenderSettings, filepath) \
  X(RenderSettings, fps) \
  X(RenderSettings, fps_base) \
  X(RenderSettings, resolution_percentage) \
  X(RenderSettings, resolution_x) \
  X(RenderSettings, resolution_y) \
  X(RenderSettings, use_file_extension) \
  X(RenderSettings, use_multiview) \
  X(RenderSettings, views_format) \
  X(Scene, camera) \
  NAME_PART(SceneRenderView, file_suffix) \
  X(SequenceEditor, proxy_dir) \
  X(SequenceEditor, proxy_storage) \
  X(Sound, filepath) \
  NAME_PART(Strip, name) \
  NAME_PART(StripElement, filename) \
  X(StripProxy, directory) \
  X(StripProxy, filepath) \
  X(StripProxy, use_proxy_custom_directory) \
  X(StripProxy, use_proxy_custom_file) \
  X(Text, filepath) \
  X(TimelineMarker, camera) \
  X(UDIMTile, number) \
  X(VectorFont, filepath) \
  X(Volume, filepath)

enum class Property : uint8_t {
  None,
  UnknownPath, /* The writer has a path but no known RNA property. Always ask the judge. */
#define WRITER_PROPERTY(type, name) type##_##name,
  ANGELO_WRITER_PROPERTIES(WRITER_PROPERTY, WRITER_PROPERTY)
#undef WRITER_PROPERTY
  Count,
};

struct PropertyName {
  const char *type;
  const char *prop;
};

inline constexpr PropertyName property_names[] = {
    {nullptr, nullptr},
    {nullptr, nullptr},
#define WRITER_PROPERTY(type, name) {#type, #name},
    ANGELO_WRITER_PROPERTIES(WRITER_PROPERTY, WRITER_PROPERTY)
#undef WRITER_PROPERTY
};

/** A property can supply a name part even if some writers use it only as a refinement. */
inline constexpr Property name_part_properties[] = {
#define OTHER_PROPERTY(type, name)
#define NAME_PART_PROPERTY(type, name) Property::type##_##name,
    ANGELO_WRITER_PROPERTIES(OTHER_PROPERTY, NAME_PART_PROPERTY)
#undef NAME_PART_PROPERTY
#undef OTHER_PROPERTY
};
#undef ANGELO_WRITER_PROPERTIES

constexpr PropertyName property_name(Property property)
{
  return property_names[size_t(property)];
}

/** Whether a name joined after a folder can leave that folder. */
bool leaves_its_folder(std::string_view text);

/** One input of an output path: the property `prop` (its RNA identifier) of `data`, of the RNA type `type` (the most
 * specific type that defines it: `RenderSettings`, `NodeCompositorFileOutputItem`, `ID` for a data-block's name), in
 * the data-block `owner` (an `ID *`). Property::None asks for the data-block's maker. The first input is the tag,
 * the property the path itself is read from. Every declaration supplies a kind. */
struct Input {
  InputKind kind;
  Property property;
  /* For name parts concatenated by the writer, use the answer for the whole name. */
  std::optional<bool> joined_name_leaves_folder;
  const void *owner;
  const void *data;
  const char *type;
  const char *prop;

  constexpr Input(InputKind kind, const void *owner, const void *data, Property property)
      : kind(kind), property(property), owner(owner), data(data), type(property_name(property).type),
        prop(property_name(property).prop)
  {
  }
};

/** A StoreWithUpdate and its matching Update must be adjacent among declared edits on this
 * thread. A second store settles the pending one at the value captured by its setter. */
enum class PropertyEditKind { Store, StoreWithUpdate, Update };

/** Used to recognize a store that silently left a different requested value unchanged. */
struct PropertyValue {
  std::variant<bool, int, float, std::string_view, const PointerRNA *> value;
};

/** Evidence from a native path builder. The caller supplies only the paths its writer built from
 * this setting. File derivations stay beside the anchor filename. Directory derivations stay
 * inside the anchor directory (or operate on the anchor itself). */
struct DerivedPath {
  const char *setting;
  std::string_view anchor;
  bool directory;
  bool confirmed_by_operator = false;
};

enum class PathAccess { Allowed, Refused, ChatWorkspace, OwnedJob, Unconfirmable };

struct Gate {
  /** How many script regions run now (any thread). */
  int (*regions)();
  /** Whether this thread runs agent code now. */
  bool (*inside)();
  /** The chat that set this instance's property, or supplied the owner's location data. An unset refinement
   * or a folder-local name returns NOT_STEERED. For an evaluated input, original_data can resolve the original
   * instance lazily when a property was recorded for its owner. */
  int (*input_setter)(const Input &input, FunctionRef<const void *()> original_data);
  /** Whether Angelo may write the expanded path read from `tag`. When `create` is true, may create the file or
   * folder it accepts, so the writer asks just before writing; when false, checks without creating on disk. A
   * positive steering value is a stable chat identity. */
  PathAccess (*path_access)(const char *path, const Input &tag, int steering, bool folder,
                            const DerivedPath *derived, bool create);
  /** The refusal's English text (the person's interface translates it). */
  const char *refusal;
  /** The folders and files this thread's own Angelo writer named, if it runs one now (an `angelo_writes(root, ...)`
   * scope, never a confined thread): a handle the confinement resolves, 0 for none. Null: none ever does. */
  int (*own)();
  /** The chat the agent code on this thread runs for (the confinement's handle; 0: none). Null: none. */
  int (*chat)();
  /** Restrict an explicitly owned job's writes even when neither the inputs nor a confined starting scope
   * require the ordinary path judge. Null: no such restriction. */
  bool (*unsteered_owned_job_allowed)(const char *path, int own) = nullptr;
  /** Called only in confinement. A token holds a declared input pending until the store or update returns. */
  void *(*property_edit_begin)(const PointerRNA &ptr, const char *identifier, PropertyEditKind kind) = nullptr;
  /** Consume the token. True leaves the store pending for its matching RNA update. */
  bool (*property_edit_end)(void *edit, const PointerRNA &ptr, bool accepted, const PropertyValue *requested) = nullptr;
  /** The refusal of the person's own write (no agent code on the thread, no agent job) whose path an agent chose:
   * says how to write there anyway. Null: `refusal`. */
  const char *steered_refusal = nullptr;
  /** Report a refusal from a synchronous kernel or the owning WM job's thread. */
  void (*report_refusal)(const char *message, const char *path) = nullptr;
  /** Choosing the same path again does not open a chat workspace to a person's writer. */
  const char *workspace_refusal = nullptr;
};

void gate_set(const Gate *gate);
const Gate *gate_get();

class RefusalScope;

/** What the confinement knew when a writer job began. Trivially copyable (kept in C structs). */
struct Job {
  /** Began on a thread that ran agent code, or while a script region ran. */
  bool inside;
  /** Recorded by `job_begin`; a zeroed job (never begun) counts as begun inside: fail closed. */
  bool begun;
  /** Began inside one of Angelo's own writers (`Gate::own`): the handle of the folders and files Angelo's code named
   * for it. Only a path under one of them is Angelo's own; everything else the job writes is judged as any job's.
   * A zeroed job: none (fail closed). */
  int own;
  /** The chat whose agent code began it (`Gate::chat`; 0: none): a path its script set may lead into that chat's
   * own folder, from any of the job's threads, and never another's. */
  int chat;
  /** The scope collecting this job's first refused write (`RefusalScope`); zeroed or aggregate-initialized: none.
   * No default member initializers here: `wmJob` holds a Job and is zero-allocated (`MEM_new_zeroed`), which
   * needs a trivial type. */
  RefusalScope *refusals;
  /** Owning job whose address holds the frozen write pin when `RefusalScope` wraps an outer job; null for the
   * owning job itself. */
  const Job *pin_owner;
};
static_assert(std::is_trivial_v<Job>, "wmJob is zero-allocated: keep Job trivial");

/** The job a writer starts now (on the thread that starts it). Without a gate: never judged. */
Job job_begin();

/** This thread writes for `job` while the scope lives (a WM job's thread, a modal writer's step). A task a thread
 * pushes to a task pool runs under the pusher's job (task_pool.cc), so the depsgraph's evaluation during a bake and
 * a render's write pool write for the job that made them; a write whose job is unknown is judged by its inputs. */
class JobScope {
  const Job *previous_;

 public:
  explicit JobScope(const Job *job);
  ~JobScope();
  JobScope(const JobScope &) = delete;
  JobScope &operator=(const JobScope &) = delete;
};

/** A writer's own synchronous run on a thread with no job yet (a render or bake called from Python, the command
 * line): begins one for its lifetime; on a thread that has one already (a WM job's), uses that. */
class OwnJob {
  Job job_;
  bool active_;
  const Job *previous_;
  /* The confined run this job began in (BLI_FileGate::capture_job), bound to `job_` so its task-pool writes are
   * judged against that run's work folders; released when the job ends. */
  const BLI_FileGate *pin_gate_ = nullptr;
  void *pin_ = nullptr;

 public:
  OwnJob();
  ~OwnJob();
  OwnJob(const OwnJob &) = delete;
  OwnJob &operator=(const OwnJob &) = delete;
};

/** A writer that runs across several steps (a modal operator's): begun when the object is made (a member of the
 * writer's own state); its steps put it on their thread with a `JobScope`. */
class HeldJob {
  Job job_;
  /* As OwnJob's: the run this writer began in, bound to `job_` for the writer's life. */
  const BLI_FileGate *pin_gate_ = nullptr;
  void *pin_ = nullptr;

 public:
  HeldJob();
  ~HeldJob();
  HeldJob(const HeldJob &) = delete;
  HeldJob &operator=(const HeldJob &) = delete;
  const Job *get() const
  {
    return &job_;
  }
};

/** The job this thread writes for, or null. */
const Job *current_job();

/** Collect the first refused write on this job, including writes in its evaluation tasks. The caller
 * owns the scope until those tasks join and checks it before publishing the bake's completion. */
class RefusalScope {
  std::atomic<const char *> message_{nullptr};
  std::mutex mutex_;
  std::string path_;
  OwnJob own_;
  Job job_;
  JobScope scope_;

 public:
  RefusalScope();
  void record(const char *message, const char *path);
  const char *message() const;
  /** Available after #message returns a refusal. */
  const char *path() const;
  void report() const;
};

/** Record a failed filesystem operation after a writer's path check succeeded. */
void record_failure(const char *message, const char *path);

/** A caller supplied a file argument already checked by the file gate. Identify its write by the address of
 * its options, so a nested save using different options cannot inherit this choice. */
class ArgumentPath {
  const void *previous_;

 public:
  explicit ArgumentPath(const void *options);
  ~ArgumentPath();
  ArgumentPath(const ArgumentPath &) = delete;
  ArgumentPath &operator=(const ArgumentPath &) = delete;

  static bool is_for(const void *options);
};

/** The inputs this thread's next writes are built from, while the scope lives: for a writer that calls deeper code
 * which writes (the render pipeline around a frame's files or a movie's open, an image's save). A nested scope
 * replaces the outer one. Set argument_path when the file gate takes the caller's explicit path. */
class InputScope {
  Vector<Input, 16> inputs_;
  const InputScope *previous_;
  bool argument_path_;
  const DerivedPath *derived_;

 public:
  explicit InputScope(Span<Input> inputs, bool argument_path = false, const DerivedPath *derived = nullptr);
  template<size_t N>
  explicit InputScope(const Input (&inputs)[N], bool argument_path = false,
                      const DerivedPath *derived = nullptr)
      : InputScope(Span<Input>(inputs, N), argument_path, derived)
  {
  }
  ~InputScope();
  InputScope(const InputScope &) = delete;
  InputScope &operator=(const InputScope &) = delete;
  Span<Input> inputs() const
  {
    return inputs_;
  }
  bool argument_path() const
  {
    return argument_path_;
  }
  const DerivedPath *derived() const
  {
    return derived_;
  }
};

/** The refusal (English) for writing, replacing or removing the file at `path` (absolute, expanded) now, built from
 * `inputs` (the first is the tag), or null. `path` null or empty: null. `original_data`, for a writer that runs on an
 * evaluated copy: resolves the tag's original instance for a recorded property or a judged write. */
const char *refusal_for(const char *path,
                        Span<Input> inputs,
                        FunctionRef<const void *()> original_data = nullptr,
                        const DerivedPath *derived = nullptr);
template<size_t N> const char *refusal_for(const char *path, const Input (&inputs)[N])
{
  return refusal_for(path, Span<Input>(inputs, N));
}
/** As `refusal_for`, with this thread's `InputScope` (none: only the job decides). */
const char *refusal(const char *path, const DerivedPath *derived = nullptr);
/** As `refusal_for`, for a folder the writer makes, writes files in without asking for each, or removes. */
const char *refusal_folder(const char *path,
                           Span<Input> inputs,
                           FunctionRef<const void *()> original_data = nullptr,
                           const DerivedPath *derived = nullptr);
template<size_t N> const char *refusal_folder(const char *path, const Input (&inputs)[N])
{
  return refusal_folder(path, Span<Input>(inputs, N));
}
/** As `refusal_folder`, with this thread's `InputScope`. */
const char *refusal_folder(const char *path, const DerivedPath *derived = nullptr);
/** As `refusal_folder`, without creating a new folder on disk (for pre-flight batch validation). */
const char *refusal_folder_check(const char *path,
                                 Span<Input> inputs,
                                 FunctionRef<const void *()> original_data = nullptr,
                                 const DerivedPath *derived = nullptr);

}  // namespace blender::angelo_writers
