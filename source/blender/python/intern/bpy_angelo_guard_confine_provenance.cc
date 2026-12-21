/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Where code comes from (doc/angelo/script_confinement.rst, "Agent code"). Agent code is what a confined thread
 * compiled or ran, never what a file name says: so a confined thread cannot make code that looks installed.
 *
 * - `compile` under a `<frozen …>` name is refused (frozen modules are never compiled at run time), and under an
 *   installed file's name only when the source is that file's bytes (the import system loading it);
 * - a code object made by `code.replace`/`CodeType` keeps an agent name, or is made by installed code from an
 *   installed name (`types.coroutine`); otherwise it is refused;
 * - `marshal.loads` runs only in importlib's own bytecode loader (its code object, held here), on an installed
 *   `.pyc`'s exact bytes, or a `.pyc` beside a module that is not installed (whose code then carries that module's
 *   name and is the agent's); `_imp._fix_co_filename` likewise (bpy_angelo_guard_confine_wrap_io.cc).
 * - Code `builtins.compile` makes while confined is tainted by object (bpy_angelo_guard_confine_wrap_io.cc), and so
 *   is code `exec` runs (the hook).
 */

#include <Python.h>

#include <algorithm>
#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <optional>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include <zlib.h>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard {

static const char *text_of(PyObject *name)
{
  if (name == nullptr || !PyUnicode_Check(name)) {
    return nullptr;
  }
  const char *text = PyUnicode_AsUTF8(name);
  PyErr_Clear();
  return text;
}

/* The code objects of the installed bytecode loaders: importlib's `_compile_bytecode` and Angelo's own shipped-file
 * loader (sitecustomize's `get_code`), registered at install (`add_bytecode_loaders`). */
static PyObject *bytecode_loaders = nullptr; /* list */

/* -------------------------------------------------------------------- */
/** \name An installed function's closure: not read while confined
 *
 * Installed code keeps what a script must not call directly in closures (a grant entry's original, a wrapped
 * operator). `function.__closure__` is replaced by a getter that refuses a confined thread an installed function's
 * cells, whoever reads them (`inspect.getclosurevars` too); a script's own functions stay readable. Defaults and
 * globals stay readable (`inspect.signature`, `typing` need them).
 * \{ */

static PyObject *original_closure = nullptr; /* The member descriptor. */

static PyObject *guarded_closure(PyObject *function, void * /*closure*/)
{
  if (PyFunction_Check(function) && confined_now() &&
      !agent_code((PyCodeObject *)PyFunction_GET_CODE(function)))
  {
    refuse(GUARD, "an installed function's __closure__");
    return nullptr;
  }
  return Py_TYPE(original_closure)->tp_descr_get(original_closure, function, (PyObject *)Py_TYPE(function));
}

static PyGetSetDef closure_getset = {"__closure__", guarded_closure, nullptr, nullptr, nullptr};

static void closure_guard_install()
{
  /* A static built-in type's dict lives with the interpreter since 3.12: `tp_dict` may be null. */
  PyObject *names = PyType_GetDict(&PyFunction_Type); /* New reference. */
  PyObject *member = names ? PyDict_GetItemString(names, "__closure__") : nullptr; /* Borrowed. */
  if (member == nullptr || original_closure != nullptr || Py_TYPE(member)->tp_descr_get == nullptr) {
    Py_XDECREF(names);
    PyErr_Clear();
    return;
  }
  PyObject *getter = PyDescr_NewGetSet(&PyFunction_Type, &closure_getset);
  if (getter != nullptr) {
    original_closure = Py_NewRef(member);
    PyDict_SetItemString(names, "__closure__", getter);
    PyType_Modified(&PyFunction_Type);
    Py_DECREF(getter);
  }
  Py_DECREF(names);
  PyErr_Clear();
}

/** \} */

void provenance_install()
{
  if (bytecode_loaders != nullptr) {
    return;
  }
  import_frames_install();
  closure_guard_install();
  bytecode_loaders = PyList_New(0);
  PyObject *module = PyImport_ImportModule("importlib._bootstrap_external");
  PyObject *function = module ? PyObject_GetAttrString(module, "_compile_bytecode") : nullptr;
  PyObject *code = function ? PyObject_GetAttrString(function, "__code__") : nullptr;
  if (code != nullptr && bytecode_loaders != nullptr) {
    PyList_Append(bytecode_loaders, code);
  }
  Py_XDECREF(code);
  Py_XDECREF(function);
  Py_XDECREF(module);
  PyErr_Clear();
}

PyObject *guard_add_bytecode_loaders(PyObject * /*self*/, PyObject *codes)
{
  if (confined_now()) {
    refuse(GUARD, "add_bytecode_loaders");
    return nullptr;
  }
  provenance_install();
  PyObject *iterator = PyObject_GetIter(codes);
  while (PyObject *item = iterator ? PyIter_Next(iterator) : nullptr) {
    const char *file = PyCode_Check(item) ? text_of(((PyCodeObject *)item)->co_filename) : nullptr;
    if (file != nullptr && folders().trusted(file) && !agent_code((PyCodeObject *)item) &&
        PySequence_Contains(bytecode_loaders, item) == 0)
    {
      PyList_Append(bytecode_loaders, item);
    }
    Py_DECREF(item);
  }
  Py_XDECREF(iterator);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  Py_RETURN_NONE;
}

bool in_bytecode_loader()
{
  PyFrameObject *frame = PyEval_GetFrame(); /* Borrowed. */
  if (frame == nullptr || bytecode_loaders == nullptr) {
    return false;
  }
  PyCodeObject *code = PyFrame_GetCode(frame);
  bool inside = false;
  for (Py_ssize_t i = 0; i < PyList_GET_SIZE(bytecode_loaders); i++) {
    inside = inside || PyList_GET_ITEM(bytecode_loaders, i) == (PyObject *)code;
  }
  Py_DECREF(code);
  return inside;
}

#ifdef _WIN32
static const char *const SEP_TEXT = "\\";
#else
static const char *const SEP_TEXT = "/";
#endif

static bool frozen_name(const char *text)
{
  return strncmp(text, "<frozen", 7) == 0;
}

static bool generic(const char *text)
{
  return text[0] == '<';
}

static std::optional<std::string> file_bytes(const char *path)
{
  FILE *file = lookup_fopen_read(path);
  if (file == nullptr) {
    return std::nullopt;
  }
  std::string data;
  char buffer[65536];
  size_t got;
  while ((got = fread(buffer, 1, sizeof(buffer), file)) > 0) {
    data.append(buffer, got);
  }
  fclose(file);
  return data;
}

/** Whether `source` (str, bytes or a buffer) is exactly the file at `path` from byte `skip` on. */
static bool same_as_file(PyObject *source, const char *path, size_t skip = 0)
{
  const std::optional<std::string> data = file_bytes(path);
  if (!data || data->size() < skip) {
    return false;
  }
  if (PyUnicode_Check(source)) {
    Py_ssize_t size = 0;
    const char *text = PyUnicode_AsUTF8AndSize(source, &size);
    PyErr_Clear();
    return text != nullptr && data->compare(skip, std::string::npos, text, size_t(size)) == 0;
  }
  Py_buffer view;
  if (PyObject_GetBuffer(source, &view, PyBUF_SIMPLE) != 0) {
    PyErr_Clear();
    return false;
  }
  const bool same = data->compare(skip, std::string::npos, (const char *)view.buf, size_t(view.len)) == 0;
  PyBuffer_Release(&view);
  return same;
}

namespace {

constexpr size_t PAK_HEADER_SIZE = 24;
constexpr size_t PAK_MAX_COMP_BYTES = 16u * 1024u * 1024u;
constexpr size_t PAK_MAX_INFLATE_BYTES = 32u * 1024u * 1024u;
constexpr uint32_t PAK_MAX_CHUNKS = 65536u;
constexpr uint32_t PAK_MAX_ENTRIES = 262144u;
constexpr size_t PAK_CHUNK_LRU_CAP = 8u;

struct PakChunkMeta {
  uint64_t offset = 0;
  uint32_t comp_len = 0;
  uint8_t codec = 0;
};

struct PakEntry {
  uint16_t cid = 0;
  uint32_t off = 0;
  uint32_t len = 0;
};

struct LoadedBytecodePak {
  std::string root_key_prefix;
  std::string resolved_path;
  std::string cache_tag;
  std::optional<Identity> identity;
  uint64_t file_size = 0;
  std::vector<PakChunkMeta> chunks;
  std::unordered_map<std::string, PakEntry> entries;
  std::vector<std::pair<uint16_t, std::string>> chunk_lru;
};

static uint16_t read_u16_le(const uint8_t *p)
{
  return uint16_t(p[0]) | (uint16_t(p[1]) << 8);
}

static uint32_t read_u32_le(const uint8_t *p)
{
  return uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}

static uint64_t read_u64_le(const uint8_t *p)
{
  return uint64_t(read_u32_le(p)) | (uint64_t(read_u32_le(p + 4)) << 32);
}

static std::string pak_norm_rel(std::string rel)
{
  for (char &ch : rel) {
    if (ch == '\\') {
      ch = '/';
    }
#if defined(_WIN32) || defined(__APPLE__)
    ch = char(std::tolower(static_cast<unsigned char>(ch)));
#endif
  }
  return rel;
}

static bool pak_seek_read(FILE *file, const uint64_t offset, const size_t length, std::string &out)
{
#ifdef _WIN32
  if (_fseeki64(file, __int64(offset), SEEK_SET) != 0) {
    return false;
  }
#else
  if (fseeko(file, off_t(offset), SEEK_SET) != 0) {
    return false;
  }
#endif
  out.resize(length);
  return length == 0 || fread(out.data(), 1, length, file) == length;
}

static bool inflate_zlib_bounded(const uint8_t *src, const size_t src_len, std::string &out, const size_t max_out)
{
  if (src_len > PAK_MAX_COMP_BYTES) {
    return false;
  }
  z_stream strm{};
  if (inflateInit(&strm) != Z_OK) {
    return false;
  }
  strm.next_in = const_cast<Bytef *>(reinterpret_cast<const Bytef *>(src));
  strm.avail_in = static_cast<uInt>(src_len);
  out.clear();
  unsigned char buf[65536];
  int ret = Z_OK;
  while (ret == Z_OK) {
    strm.next_out = buf;
    strm.avail_out = static_cast<uInt>(sizeof(buf));
    ret = inflate(&strm, Z_NO_FLUSH);
    if (ret != Z_OK && ret != Z_STREAM_END) {
      inflateEnd(&strm);
      out.clear();
      return false;
    }
    const size_t have = sizeof(buf) - size_t(strm.avail_out);
    if (out.size() + have > max_out) {
      inflateEnd(&strm);
      out.clear();
      return false;
    }
    out.append(reinterpret_cast<const char *>(buf), have);
  }
  inflateEnd(&strm);
  return ret == Z_STREAM_END;
}

static bool load_bytecode_pak(const std::string &root_dir,
                              const std::string &resolved_pak,
                              const std::string &cache_tag,
                              LoadedBytecodePak &pak)
{
  BLI_stat_t st{};
  if (lookup_stat(resolved_pak, &st) != 0 || st.st_size < int64_t(PAK_HEADER_SIZE)) {
    return false;
  }
  FILE *file = lookup_fopen_read(resolved_pak);
  if (file == nullptr) {
    return false;
  }
  std::string header;
  std::string index_comp;
  bool read_ok = pak_seek_read(file, 0, PAK_HEADER_SIZE, header);
  uint64_t index_offset = 0;
  uint32_t index_comp_len = 0;
  uint32_t chunk_count = 0;
  if (read_ok) {
    const auto *h = reinterpret_cast<const uint8_t *>(header.data());
    if (memcmp(h, "ANGBC01\0", 8) != 0) {
      read_ok = false;
    }
    else {
      index_offset = read_u64_le(h + 8);
      index_comp_len = read_u32_le(h + 16);
      chunk_count = read_u32_le(h + 20);
      if (index_comp_len == 0 || index_comp_len > PAK_MAX_COMP_BYTES || chunk_count > PAK_MAX_CHUNKS ||
          index_offset > uint64_t(st.st_size) || uint64_t(index_comp_len) > uint64_t(st.st_size) - index_offset)
      {
        read_ok = false;
      }
      else {
        read_ok = pak_seek_read(file, index_offset, index_comp_len, index_comp);
      }
    }
  }
  fclose(file);
  if (!read_ok) {
    return false;
  }

  std::string index_raw;
  if (!inflate_zlib_bounded(reinterpret_cast<const uint8_t *>(index_comp.data()),
                            index_comp.size(),
                            index_raw,
                            PAK_MAX_INFLATE_BYTES))
  {
    return false;
  }

  const auto *p = reinterpret_cast<const uint8_t *>(index_raw.data());
  const size_t n = index_raw.size();
  size_t pos = 0;
  if (pos + 2 > n) {
    return false;
  }
  const uint16_t tag_len = read_u16_le(p + pos);
  pos += 2;
  if (pos + tag_len + 4 > n) {
    return false;
  }
  const std::string pak_tag(reinterpret_cast<const char *>(p + pos), tag_len);
  pos += tag_len;
  if (pak_tag != cache_tag) {
    return false;
  }
  const uint32_t idx_chunks = read_u32_le(p + pos);
  pos += 4;
  if (idx_chunks != chunk_count || pos + size_t(chunk_count) * 13u + 4u > n) {
    return false;
  }

  pak = LoadedBytecodePak{};
  pak.root_key_prefix = trimmed_key(root_dir) + SEP_TEXT;
  pak.resolved_path = resolved_pak;
  pak.cache_tag = cache_tag;
  pak.identity = entry_identity(resolved_pak);
  pak.file_size = uint64_t(st.st_size);
  pak.chunks.reserve(chunk_count);
  for (uint32_t i = 0; i < chunk_count; i++) {
    PakChunkMeta meta{};
    meta.offset = read_u64_le(p + pos);
    meta.comp_len = read_u32_le(p + pos + 8);
    meta.codec = p[pos + 12];
    pos += 13;
    if (meta.offset > pak.file_size || uint64_t(meta.comp_len) > pak.file_size - meta.offset) {
      return false;
    }
    pak.chunks.push_back(meta);
  }

  const uint32_t entry_count = read_u32_le(p + pos);
  pos += 4;
  if (entry_count > PAK_MAX_ENTRIES) {
    return false;
  }
  pak.entries.reserve(entry_count);
  for (uint32_t i = 0; i < entry_count; i++) {
    if (pos + 2 > n) {
      return false;
    }
    const uint16_t plen = read_u16_le(p + pos);
    pos += 2;
    if (pos + plen + 10 > n) {
      return false;
    }
    std::string rel(reinterpret_cast<const char *>(p + pos), plen);
    pos += plen;
    PakEntry entry{};
    entry.cid = read_u16_le(p + pos);
    entry.off = read_u32_le(p + pos + 2);
    entry.len = read_u32_le(p + pos + 6);
    pos += 10;
    if (entry.cid >= pak.chunks.size()) {
      return false;
    }
    pak.entries.emplace(pak_norm_rel(std::move(rel)), entry);
  }
  return true;
}

static const std::string *pak_get_chunk(LoadedBytecodePak &pak, const uint16_t cid)
{
  for (const auto &item : pak.chunk_lru) {
    if (item.first == cid) {
      return &item.second;
    }
  }
  if (cid >= pak.chunks.size()) {
    return nullptr;
  }
  const PakChunkMeta &meta = pak.chunks[cid];
  if ((meta.codec != 0 && meta.codec != 1) || meta.comp_len > PAK_MAX_COMP_BYTES) {
    return nullptr;
  }
  FILE *file = lookup_fopen_read(pak.resolved_path);
  if (file == nullptr) {
    return nullptr;
  }
  std::string raw;
  const bool ok = pak_seek_read(file, meta.offset, meta.comp_len, raw);
  fclose(file);
  if (!ok) {
    return nullptr;
  }
  std::string decoded;
  if (meta.codec == 0) {
    decoded = std::move(raw);
  }
  else {
    if (!inflate_zlib_bounded(reinterpret_cast<const uint8_t *>(raw.data()),
                              raw.size(),
                              decoded,
                              PAK_MAX_INFLATE_BYTES))
    {
      return nullptr;
    }
  }
  if (pak.chunk_lru.size() >= PAK_CHUNK_LRU_CAP) {
    pak.chunk_lru.erase(pak.chunk_lru.begin());
  }
  pak.chunk_lru.emplace_back(cid, std::move(decoded));
  return &pak.chunk_lru.back().second;
}

static bool pak_still_fresh(const LoadedBytecodePak &pak)
{
  BLI_stat_t st{};
  if (lookup_stat(pak.resolved_path, &st) != 0 || uint64_t(st.st_size) != pak.file_size) {
    return false;
  }
  return entry_identity(pak.resolved_path) == pak.identity;
}

}  // namespace

/** Whether `source` (bytes or a buffer) is exactly the packed `.pyc` entry for `source_path` inside the
 * trusted `<version>/.angelo_bytecode.pak` archive, from byte `skip` on. Independently reads and
 * decompresses the trusted archive on disk without trusting any Python state. */
static bool same_as_bytecode_pak(PyObject *source,
                                 const char *source_path,
                                 const char *cache_tag,
                                 const size_t skip = 0)
{
  if (source == nullptr || source_path == nullptr || cache_tag == nullptr) {
    return false;
  }
  const std::optional<std::string> resolved_source = resolve(source_path);
  if (!resolved_source || !folders().trusted(*resolved_source) || folders().agent_made(*resolved_source)) {
    return false;
  }
  const std::string source_key = key(*resolved_source);

  Py_buffer view{};
  if (PyObject_GetBuffer(source, &view, PyBUF_SIMPLE) != 0) {
    PyErr_Clear();
    return false;
  }

  static std::mutex pak_mutex;
  static std::vector<LoadedBytecodePak> pak_cache;

  bool matched = false;
  {
    std::lock_guard<std::mutex> lock(pak_mutex);
    LoadedBytecodePak *found_pak = nullptr;
    for (auto it = pak_cache.begin(); it != pak_cache.end();) {
      if (it->cache_tag == cache_tag && source_key.size() > it->root_key_prefix.size() &&
          source_key.compare(0, it->root_key_prefix.size(), it->root_key_prefix) == 0)
      {
        if (folders().trusted(it->resolved_path) && !folders().agent_made(it->resolved_path) &&
            pak_still_fresh(*it))
        {
          found_pak = &(*it);
          break;
        }
        it = pak_cache.erase(it);
        continue;
      }
      ++it;
    }

    if (found_pak == nullptr) {
      std::string dir = *resolved_source;
      for (int depth_up = 0; depth_up < 16; depth_up++) {
        const size_t slash = dir.find_last_of("/\\");
        if (slash == std::string::npos || slash == 0) {
          break;
        }
        dir.resize(slash);
        if (!folders().trusted(dir)) {
          break;
        }
        const std::string candidate = dir + SEP_TEXT + ".angelo_bytecode.pak";
        if (!lookup_is_file(candidate)) {
          continue;
        }
        const std::optional<std::string> resolved_pak = resolve(candidate);
        if (!resolved_pak || !folders().trusted(*resolved_pak) || folders().agent_made(*resolved_pak)) {
          break;
        }
        LoadedBytecodePak loaded;
        if (load_bytecode_pak(dir, *resolved_pak, cache_tag, loaded)) {
          if (pak_cache.size() >= 4) {
            pak_cache.erase(pak_cache.begin());
          }
          pak_cache.push_back(std::move(loaded));
          found_pak = &pak_cache.back();
        }
        break;
      }
    }

    if (found_pak != nullptr && source_key.size() > found_pak->root_key_prefix.size()) {
      const std::string rel = pak_norm_rel(source_key.substr(found_pak->root_key_prefix.size()));
      const auto it = found_pak->entries.find(rel);
      if (it != found_pak->entries.end()) {
        const PakEntry &entry = it->second;
        if (entry.len >= skip && size_t(view.len) == size_t(entry.len) - skip) {
          if (const std::string *chunk = pak_get_chunk(*found_pak, entry.cid)) {
            if (entry.off <= chunk->size() && entry.len <= chunk->size() - entry.off) {
              matched = (view.len == 0) ||
                        memcmp(chunk->data() + entry.off + skip, view.buf, size_t(view.len)) == 0;
            }
          }
        }
      }
    }
  }

  PyBuffer_Release(&view);
  return matched;
}


int provenance_compile(PyObject *args)
{
  PyObject *source = PyTuple_GET_SIZE(args) > 0 ? PyTuple_GET_ITEM(args, 0) : nullptr;
  const char *name = text_of(PyTuple_GET_SIZE(args) > 1 ? PyTuple_GET_ITEM(args, 1) : nullptr);
  if (name == nullptr || source == nullptr) {
    return 0;
  }
  if (frozen_name(name)) {
    return refuse(GUARD, "compile under a <frozen> name");
  }
  if (!generic(name) && folders().trusted(name)) {
    if (!same_as_file(source, name)) {
      return refuse(GUARD, name); /* Only an installed file's own source compiles under its name. */
    }
    installed_bytes_verified = true; /* That file's own source: what it compiles to is that file's. */
  }
  return 0;
}

/** Whether the innermost Python frame runs installed code (not the agent's). */
static bool innermost_installed()
{
  PyFrameObject *frame = PyEval_GetFrame(); /* Borrowed. */
  if (frame == nullptr) {
    return false;
  }
  PyCodeObject *code = PyFrame_GetCode(frame);
  bool installed = !agent_code(code);
  if (installed) {
    const char *file = text_of(code->co_filename);
    installed = file != nullptr && folders().trusted(file);
  }
  Py_DECREF(code);
  return installed;
}

int provenance_code_new(PyObject *args)
{
  PyObject *name = PyTuple_GET_SIZE(args) > 1 ? PyTuple_GET_ITEM(args, 1) : nullptr;
  const char *text = text_of(name);
  if (text == nullptr) {
    return refuse(GUARD, "code.__new__");
  }
  if (agent_name(name)) {
    return 0; /* Still the agent's by its name. */
  }
  if (frozen_name(text) || generic(text)) {
    return refuse(GUARD, "code.__new__");
  }
  if (folders().trusted(text)) {
    /* An installed helper changing installed code's flags (`types.coroutine`); never the agent's own frame. */
    return innermost_installed() ? 0 : refuse(GUARD, "code.__new__");
  }
  taint_name(name); /* Any other name: whatever carries it is the agent's from now on. */
  return 0;
}

/** A local of the innermost frame as text (the bytecode loader's own arguments). */
static std::optional<std::string> frame_local(const char *key)
{
  PyFrameObject *frame = PyEval_GetFrame(); /* Borrowed. */
  PyObject *locals = frame ? PyFrame_GetLocals(frame) : nullptr;
  PyObject *value = nullptr;
  if (locals != nullptr) {
    PyMapping_GetOptionalItemString(locals, key, &value);
  }
  Py_XDECREF(locals);
  std::optional<std::string> result;
  if (const char *text = text_of(value)) {
    result = text;
  }
  Py_XDECREF(value);
  PyErr_Clear();
  return result;
}

int provenance_marshal(const char *event, PyObject *args)
{
  if (loading_frozen > 0) {
    installed_bytes_verified = true;
    return 0; /* A frozen module's own bytes, compiled into the binary (bpy_angelo_guard_confine_wrap.cc). */
  }
  if (strcmp(event, "marshal.loads") != 0 || !in_bytecode_loader()) {
    return refuse(GUARD, event);
  }
  PyObject *data = PyTuple_GET_SIZE(args) > 0 ? PyTuple_GET_ITEM(args, 0) : nullptr;
  std::optional<std::string> bytecode = frame_local("bytecode_path");
  const std::optional<std::string> source = frame_local("source_path");
  const std::optional<std::string> tag = frame_local("cache_tag");
  if (!bytecode) {
    /* The shipped-file loader names its .pyc as importlib does: <folder>/__pycache__/<name>.<cache tag>.pyc. */
    const std::optional<std::string> folder = frame_local("folder"), name = frame_local("name");
    if (folder && name && tag && name->size() > 3) {
      bytecode = *folder + SEP_TEXT + "__pycache__" + SEP_TEXT + name->substr(0, name->size() - 3) + "." + *tag +
                 ".pyc";
    }
  }
  if (data != nullptr && bytecode && folders().trusted(bytecode->c_str())) {
    /* An installed .pyc: only its own bytes (after the 16-byte header), either loose on disk or
     * inside the trusted `<version>/.angelo_bytecode.pak` archive shipped with the app. */
    const bool ok = same_as_file(data, bytecode->c_str(), 16) ||
                    (source && tag && folders().trusted(source->c_str()) &&
                     !folders().agent_made(source->c_str()) &&
                     same_as_bytecode_pak(data, source->c_str(), tag->c_str(), 16));
    if (!ok) {
      return refuse(GUARD, bytecode->c_str());
    }
    installed_bytes_verified = true; /* That .pyc's own bytes: what they unmarshal to is that file's. */
    return 0;
  }
  if (source && !folders().trusted(source->c_str())) {
    return 0; /* Beside a module that is not installed: its code gets that module's name and is the agent's. */
  }
  return refuse(GUARD, bytecode ? bytecode->c_str() : event);
}

}  // namespace blender::angelo_guard
