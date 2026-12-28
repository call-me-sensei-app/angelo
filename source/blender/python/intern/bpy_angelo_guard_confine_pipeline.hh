/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * The pipeline libraries' path gates (doc/angelo/script_confinement_pipeline.rst), shared by the gate machinery
 * (bpy_angelo_guard_confine_wrap_pipeline.cc), its table (bpy_angelo_guard_confine_pipeline_table.cc) and the
 * libraries' special cases (bpy_angelo_guard_confine_pipeline_special.cc).
 */

#include <Python.h>

#include <cstdint>
#include <deque>
#include <string>
#include <vector>

namespace blender::angelo_guard {

/** The colour libraries' refusals (bpy_angelo_guard_confine.cc's reasons; script_confinement.py mirrors them). */
extern const char *const COLOR_LIBRARY;
extern const char *const COLOR_UNCHECKED;
extern const char *const UNREADABLE_PATH;
extern const char *const LIBRARY_CRASH;
extern const char *const LIBRARY_SUBCLASS;
/** The refusal for a check recorded as not installed (`pipeline_install_failed`, as `module:name`): the colour
 * libraries' own, else NATIVE (every other such check guards native code); and its detail, naming the check. */
const char *install_failure_reason(const std::string &failure);
std::string install_failure_detail(const std::string &failure);
/** Whether the C environment differs from what this outermost region began with (pipeline_ocio.cc), noted at
 * its start (`environment_note`). */
bool environment_changed();
void environment_note();

/** How an entry point is held: where the gate goes and how it calls the original. */
enum class Kind : char {
  Function,    /* A module-level function. */
  Method,      /* An instance method: `self` comes first. */
  Static,      /* A static method. */
  ClassMethod, /* A class method: the class comes first. */
  Init,        /* `__init__` (a heap type's attribute, or a static type's `tp_init` slot). */
  New,         /* A static type's `tp_new` slot (`aud.Sound(filename)`). */
};

/** What an argument is. */
enum class Role : char {
  None,
  Read,        /* A file read. */
  Write,       /* A file written or made. */
  Folders,     /* Folders read: a sequence, or a string separated by `:` or `;`. */
  Native,      /* A plugin search path: refused when not empty (native code from a folder). */
  AnyRead,     /* Every string argument, read (signatures the library does not publish). */
  AnyWrite,    /* Every string argument, written. */
};

/** An argument: its position after `self` or the class (-1: none) and its keyword (null: none). */
struct Arg {
  signed char position;
  const char *keyword;
  Role role;
};

/** Library-specific handling, run before the arguments are judged (pipeline_special.cc). */
enum class Special : char {
  None,
  Refuse,           /* Refused outright while confined (native code: `Plug.Registry.RegisterPlugins`). */
  RefuseGlobal,     /* Refused outright while confined (a process-wide setting outliving the script). */
  RefuseProgram,    /* Refused outright while confined (opening it can start a program: a sound server). */
  RefuseProcess,    /* Refused outright while confined (the process's environment or hooks: OCIO's `SetEnvVariable`). */
  RefuseUnchecked,  /* Refused outright while confined (what it reads or keeps can't be told: a script's IO proxy). */
  RefuseUnclassified, /* Not audited (pipeline_unclassified.cc): refused while confined (a missed call fails
                       * closed). */
  SearchName,       /* arg 0 a name searched for in arg 1's folders (oslquery: `name`, `name.oso`). */
  MxRead,           /* MaterialX readers: arg 0/1 judged against the search path; XIncludes judged. */
  MxXInclude,       /* MaterialX: the read options' XInclude reader judged (readOptions position in args[1]). */
  MxSelf,           /* MaterialX `FilePath` methods: the path itself (`self`). */
  OiioAttribute,    /* OpenImageIO's global `attribute(name, value)`. */
  OiioCacheAttribute, /* `ImageCache`/`TextureSystem.attribute(name, value)`. */
  OiioCacheName,    /* A file name searched in `self`'s search path. */
  OiioSharedName,   /* A file name searched in the shared ImageCache's search path. */
  OiioColorConfig,  /* `ColorConfig(name)`: a configuration of the script's own (a file) is refused. */
  OiioDefaultConfig, /* OpenImageIO's default configuration, made natively: `default_config_check`. */
  RefuseCrash,       /* A call that crashes the bundled library: refused while confined (LIBRARY_CRASH). */
  OiioCrashAttribute, /* A cache's `getattribute` of a name the bundled binding crashes reading (LIBRARY_CRASH). */
  OiioColorOp,      /* A color operation: the script's own configuration or context refused (`args[0].position`:
                     * the names after its ImageBufs). */
  OiioLut,          /* `ociofiletransform`: as OiioColorOp, and its LUT judged as OpenColorIO resolves it. */
  OiioMakeTexture,  /* `make_texture`: the input named in the shared cache's search path, and the `config` spec's
                     * files (`maketx:colorconfig` refused, `maketx:mipimages` judged). */
  OcioFile,         /* `Config.CreateFromFile`: a built-in URI (`ocio://`) reads no file; any other is judged. */
  RefuseColor,      /* Refused outright while confined: a library collects or merges files it finds by itself. */
  OcioEnv,          /* `$OCIO`: the configuration a call reads from the environment. */
  OcioProcessor,    /* Configurations whose processors read LUTs: judged through an IO proxy. */
  OcioSetCurrent,   /* `SetCurrentConfig`: the process-wide configuration reads LUTs through the proxy. */
};

struct Gate {
  const char *module;   /* The extension module that defines it (its spec name). */
  const char *owner;    /* A class (dotted for nested ones), "*" for every class that defines `name`, or null. */
  const char *name;
  Kind kind;
  Arg args[3];
  Special special;
  /* Filled at install. */
  PyObject *original;   /* What is called: unbound for methods. */
  PyObject *raw;        /* The class dict's entry (a class method's descriptor, to bind it to the class). */
  void *slot;           /* A static type's original `tp_init`/`tp_new`. */
  PyObject *installed_in; /* The module object the gate was installed for (strong reference). */
  PyObject *object;       /* A module function's gate object (strong reference). */
  PyMethodDef def;        /* A class entry's builtin function (pipeline_entries.cc). */
};

/** The table (pipeline_table.cc). */
extern Gate gates[];
extern const size_t gate_count;

/** Calling a gate (wrap_pipeline.cc): `args` with `self` or the class first for methods. */
PyObject *gate_call(Gate &gate, PyObject *args, PyObject *kwargs);

/** An argument (after `self` for methods: `shift` 1), or null (borrowed). */
PyObject *gate_argument(PyObject *args, PyObject *kwargs, Py_ssize_t shift, const Arg &arg);
/** A path-like argument's text (str, bytes, os.PathLike, a MaterialX `FilePath`), or empty when it is none. */
std::string path_text(PyObject *value);
/** A file argument's text: true with it (empty for None, or for a value that is no path, as an ImageSpec where an
 * overload takes one); false for a value a binding may read as a path that Angelo can't (a bytearray, text holding a
 * null character, an os.PathLike that fails, a MaterialX path whose text a Python override gives): never taken as
 * naming nothing. */
bool gate_text(PyObject *value, std::string &text);
/** Where `arg` is given (positionally or by keyword), `value` instead, in a new tuple or dict published only when
 * complete; `insert_keyword`: as that keyword when the call gives it neither way (MaterialX's read options). -1 (an
 * exception set) when it can't be made: the call is refused (pipeline_arguments.cc). */
int put_argument(PyObject **args, PyObject **kwargs, Py_ssize_t shift, const Arg &arg, PyObject *value,
                 bool insert_keyword);
/** As above, and `recognised`: whether the value was read as a path (text, bytes, an `os.PathLike`'s answer, a
 * MaterialX path's own `asString`), empty or not, as distinct from a value that names no path (None, an ImageSpec where
 * an overload takes one). The binding gets the text read here in place of any object recognised as a path. */
bool gate_text(PyObject *value, std::string &text, bool &recognised);
/** Folders in a sequence, a separated string or a MaterialX `FileSearchPath`: false when any can't be read as a
 * path (`gate_text`), the value is neither text nor iterable, or its iteration raised (never taken as naming none). */
bool folder_list_checked(PyObject *value, std::vector<std::string> &folders);
/** The last refusal judged on this thread (a library may wrap the exception in its own). */
extern thread_local const char *pending_refusal;
/** -1 with ScriptConfined set when `path` is refused (an empty path names nothing); `what` names the entry point. */
int judge_text(const std::string &path, bool write, const char *what);
/** `name`, and a relative one in each folder, judged for reading; -1 when refused. */
int judge_search(const std::string &name, const std::vector<std::string> &folders, const char *what);
/** The text of a str or bytes object (borrowed object; empty when it is neither). */
std::string text_of(PyObject *value);

/** The special cases (pipeline_special.cc): -1 with an exception set when refused; may replace `*args`/`*kwargs`
 * (new references) with what the original is called with. */
int special_before(Gate &gate, PyObject **args, PyObject **kwargs);
/** OpenImageIO's special cases (pipeline_oiio.cc), as `special_before`; `self` and `shift` as the gate's kind. */
int oiio_before(Gate &gate, PyObject **args, PyObject **kwargs, PyObject *self, Py_ssize_t shift);
/** OpenImageIO ImageInput/ImageOutput open-state crash guard (runs both confined and unconfined): prevents
 * null-pointer segfaults inside bundled OIIO when write, read, seek_subimage, copy_image, or close methods are
 * called on an unopened or already-closed handle. Returns true when `*r_short_circuit` (new ref) should be
 * returned directly. */
bool oiio_io_before(const Gate &gate, PyObject *args, PyObject *kwargs, PyObject **r_short_circuit);
void oiio_io_after(const Gate &gate, PyObject *args, PyObject *result);
/** OpenColorIO (pipeline_ocio.cc): every OpenColorIO `Config` among the arguments (and `self`) replaced by a copy
 * whose LUTs are read through the judging proxy; a LUT OpenImageIO names, made as a FileTransform in the default
 * configuration (`$OCIO` or the built-in one) through the proxy, so the path OpenColorIO resolves is judged; `$OCIO`;
 * a built-in URI. */
int judge_configs(const Gate &gate, PyObject **args, PyObject **kwargs);
int judge_default_lut(const Gate &gate, const char *lut);
/** Whether OpenImageIO's own default configuration is a script's to use now: the environment is as the regions found
 * it (no native code changed `$OCIO` or a context variable meanwhile), and `$OCIO` (unless built in) names a file no
 * script may write, outside every private folder, whose search folders are outside them too. -1 refused if not. */
int default_config_check(const Gate &gate);
std::string environment_config();
bool builtin_config(const std::string &config);
/** A confined OpenColorIO call failed: its "missing file" error naming a refused path becomes the refusal. */
void ocio_missing_refusal(const Gate &gate);

/** What the special cases prepare at install, before any script (the judging proxy's methods). */
void special_prepare();
/** Patch a library's types once its module exists (MaterialX's `readXIncludeFunction` property). */
void special_install(PyObject *module, const char *module_name);
/** Before a module's gates are installed: what the confinement's own judges of it call, held in C as the module made
 * it (pipeline_ocio.cc), so a script's change to the module or its classes never steers a judge. */
void special_capture(PyObject *module, const char *module_name);
/** What the OpenColorIO judges call, as its module made it (pipeline_ocio_originals.cc); `ready` false: they refuse. */
struct OcioOriginals {
  PyObject *config = nullptr, *baker = nullptr, *proxy_base = nullptr, *file_transform = nullptr, *missing = nullptr;
  PyObject *context = nullptr; /* Context: one a script made holds no IO proxy, so OpenColorIO reads natively. */
  PyObject *proxy_init = nullptr; /* The IO proxy base's own `__init__` (the judging proxy calls it). */
  PyObject *deepcopy = nullptr, *get_proxy = nullptr, *set_proxy = nullptr;
  PyObject *baker_get_config = nullptr, *baker_deepcopy = nullptr, *baker_set_config = nullptr;
  PyObject *from_file = nullptr, *from_builtin = nullptr, *file_transform_init = nullptr;
  newfunc file_transform_new = nullptr;
  PyObject *get_processor = nullptr, *forward = nullptr; /* `Config.getProcessor`, TRANSFORM_DIR_FORWARD. */
  PyObject *get_search_path = nullptr, *get_working_dir = nullptr; /* `Config.getSearchPath`, `getWorkingDir`. */
  bool ready = false;
};
extern OcioOriginals ocio_originals;
/** What the OpenImageIO judges call, as its module made it (pipeline_ocio_originals.cc); `ready` false: they refuse. */
struct OiioOriginals {
  PyObject *color_config = nullptr, *configname = nullptr;          /* ColorConfig and its own configname. */
  PyObject *image_cache = nullptr, *texture_system = nullptr;       /* The classes, */
  PyObject *cache_attribute = nullptr, *texture_attribute = nullptr; /* and their own getattribute. */
  PyObject *image_buf = nullptr;                                    /* ImageBuf (a color operation's buffers). */
  PyObject *image_spec = nullptr, *spec_string = nullptr;           /* ImageSpec and its get_string_attribute. */
  PyObject *image_input = nullptr, *image_output = nullptr;         /* ImageInput and ImageOutput (open-state guard). */
  bool ready = false;
};
/** What the MaterialX judges call, as its module made it (pipeline_ocio_originals.cc): its path classes, their own
 * `asString`, and its read options' class. */
struct MxOriginals {
  PyObject *file_path = nullptr, *file_path_text = nullptr;
  PyObject *search_path = nullptr, *search_path_text = nullptr;
  PyObject *read_options = nullptr;
  bool ready = false;
};
extern MxOriginals mx_originals;
/** `type(*args)` made with the type's own `tp_new` and `tp_init` (a new reference, or null): never through its
 * metaclass's `__call__`, which a script may have changed before the module's classes were sealed. */
PyObject *construct(PyObject *type, PyObject *args);
extern OiioOriginals oiio_originals;
/** `FileTransform(src=lut)` made with OpenColorIO's own constructor: a new reference, or null. */
PyObject *ocio_file_transform(PyObject *lut);
/** A confined write to a class of a gated module (sealed when its gates were installed), other than that package's own
 * import-time definition: refused here (true, with the exception set). The judges call those classes' methods. */
bool sealed_class_refused(PyObject *type);
/** Seal the classes `module` defines (its package's; pipeline_sealed.cc), as its gates are installed. */
void seal_module_classes(PyObject *module, const char *module_name);

/** The gate type and its objects (wrap_pipeline.cc). */
extern PyTypeObject gate_type;
int gate_type_ready();
PyObject *gate_object_new(Gate &gate);
/** Gates made at install beyond the table (stable addresses), and installing one in `module` (pipeline_install.cc):
 * whether it is there now. */
std::deque<Gate> &made_gates();
/** A made gate copying `gate`'s row (what it judges), holding none of its references: installing it takes its own
 * (pipeline_unclassified.cc). A struct copy would share the original's, and release it twice. */
Gate &made_copy(const Gate &gate);
/** Whether the gate is on `type` now (put there, or there already), and on the subclasses that define its name. */
bool install_on_type(Gate &gate, PyTypeObject *type);
/** A static type's `__init__` or `__new__` row: its slot (and its own `__init__` descriptor) gated; the slot is called
 * with exactly the arguments `gate_check` judged (pipeline_slots.cc). */
bool install_slot(Gate &gate, PyTypeObject *type);
/** A gate as a class dict holds it: a builtin function inside an instance, static or class method (pipeline_entries.cc),
 * and whether a class dict entry is one. */
PyObject *class_entry(Gate &gate, PyObject *original);
bool gated_entry(PyObject *raw);
/** A judge's own accessor in a class dict (the XInclude reader property's: pipeline_special.cc): gated, never walked,
 * and whether it is in place. */
bool special_entry(PyObject *value);
bool special_xinclude_installed();
/** The audit's digest of a class or module entry (its callable's `__doc__`, addresses left out), and a colour
 * module's version (pipeline_entries.cc). */
std::string entry_digest(PyObject *raw);
std::string module_version(PyObject *module, const std::string &module_name);
bool install_gate(Gate &gate, PyObject *module);
/** Every callable of a colour library's module (PyOpenColorIO, OpenImageIO, OpenEXR, MaterialX) that no row judges
 * and the audit (`pipeline_audited`) doesn't allow gets a gate that refuses it while confined
 * (pipeline_unclassified.cc): a call no one classified fails closed. */
void refuse_unclassified(PyObject *module, const char *module_name);
PyObject *guard_pipeline_audited(PyObject *self, PyObject *ids);
/** `(module, owner, name)` of every gate installed (`_angelo_guard.pipeline_gates()`, for the suites). */
PyObject *guard_pipeline_gates(PyObject *self, PyObject *args);
/** Before a region: modules gated while the audit was not given yet are judged now (an empty audit: fail closed). */
void unclassified_settle();
/** How many outermost regions have begun (a check kept for one region is made again in the next). */
uint64_t regions_begun();
/** While the confinement installs a module's gates (pipeline_install.cc): its own changes, which the seal lets pass. */
extern thread_local bool pipeline_installing;
/** Whether `module_name` is one of the colour libraries' extension modules (walked, default-deny). */
bool colour_module_name(const char *module_name);
/** A callable of theirs that could not be gated (`id`s): every confined run is refused then (fail closed). */
const std::vector<std::string> &colour_install_failures();
/** Records `module_name:owner.name` as a callable left open (false): while any is, no confined run starts
 * (pipeline_unclassified.cc's `installed_or_failed`, bpy_angelo_guard_confine_run.cc). */
bool pipeline_install_failed(const std::string &module_name, const std::string &owner, const std::string &name);
/** Whether a class dict entry is a gate already (directly, or inside a static or class method). */
bool gated(PyObject *raw);
/** The special case, then every argument the table names, each judged and put in place of the script's object: -1
 * with an exception set when the call must not go on (ScriptConfined when refused; a failed allocation or keyword
 * insertion keeps its own). `*args` and `*kwargs` may then be new objects the caller owns. */
int gate_check(Gate &gate, PyObject **args, PyObject **kwargs);
/** Whether USD's primary resolver is the confined one (set at install). */
extern bool usd_confined;

/** Installing (pipeline_install.cc): `_imp`'s module makers wrapped, and modules loaded already gated. */
void install_hooks();
void gate_loaded_modules();

/** The confined USD resolver's judge (any thread, no GIL). */
const char *usd_judge(const char *path, bool write);

}  // namespace blender::angelo_guard
