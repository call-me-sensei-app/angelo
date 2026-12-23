/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0 */

/** \file
 * Lazy dlopen trampoline for Cycles OSL (`WITH_OSL_LAZY_DLOPEN`).
 * Keeps `liboslexec.dylib`, `liboslcomp.dylib`, `liboslquery.dylib`, and `liboslnoise.dylib`
 * (512 static initializers, ~23 ms / ~14 MiB boot cost) completely unloaded until a scene
 * actually enables OSL shading, uses an OSL camera, or compiles an `.osl` script.
 */

#include "scene/osl_lazy_bridge_api.hh"

#include "scene/camera.h"
#include "scene/scene.h"

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <limits.h>
#ifdef __APPLE__
#  include <mach-o/dyld.h>
#else
#  include <unistd.h>
#endif
#include <mutex>
#include <string>
#include <sys/stat.h>

CCL_NAMESPACE_BEGIN

namespace {

std::atomic<bool> g_osl_loaded{false};
const AngeloOSLBridgeAPI *g_osl_api = nullptr;
std::once_flag g_osl_once;

std::string executable_dir()
{
  std::string buf;
#ifdef __APPLE__
  uint32_t size = 0;
  _NSGetExecutablePath(nullptr, &size);
  buf.assign(size, '\0');
  if (_NSGetExecutablePath(buf.data(), &size) != 0) {
    return "";
  }
  const size_t nul = buf.find('\0');
  if (nul != std::string::npos) {
    buf.resize(nul);
  }
#else
  char link_buf[PATH_MAX];
  const ssize_t len = readlink("/proc/self/exe", link_buf, sizeof(link_buf) - 1);
  if (len <= 0) {
    return "";
  }
  link_buf[len] = '\0';
  buf.assign(link_buf, size_t(len));
#endif
  char resolved[PATH_MAX];
  if (realpath(buf.c_str(), resolved) != nullptr) {
    buf = resolved;
  }
  const size_t slash = buf.find_last_of('/');
  return slash == std::string::npos ? "" : buf.substr(0, slash);
}

bool file_exists(const std::string &path)
{
  struct stat st;
  return stat(path.c_str(), &st) == 0;
}

std::string find_osl_bridge_path()
{
  const std::string exe_dir = executable_dir();
#ifdef __APPLE__
  if (!exe_dir.empty()) {
    const std::string bundled = exe_dir + "/../Resources/lib/libangelo_osl_bridge.dylib";
    if (file_exists(bundled)) {
      return bundled;
    }
    const std::string sibling = exe_dir + "/libangelo_osl_bridge.dylib";
    if (file_exists(sibling)) {
      return sibling;
    }
  }
  return "@rpath/libangelo_osl_bridge.dylib";
#else
  if (!exe_dir.empty()) {
    const std::string installed = exe_dir + "/lib/libangelo_osl_bridge.so";
    if (file_exists(installed)) {
      return installed;
    }
    const std::string build_lib = exe_dir + "/../lib/libangelo_osl_bridge.so";
    if (file_exists(build_lib)) {
      return build_lib;
    }
    const std::string sibling = exe_dir + "/libangelo_osl_bridge.so";
    if (file_exists(sibling)) {
      return sibling;
    }
  }
  return "libangelo_osl_bridge.so";
#endif
}

void load_osl_bridge_impl()
{
  const std::string path = find_osl_bridge_path();
  void *handle = dlopen(path.c_str(), RTLD_NOW | RTLD_LOCAL);
  if (handle == nullptr) {
    fprintf(stderr, "Angelo OSL lazy bridge dlopen failed (%s): %s\n", path.c_str(), dlerror());
    return;
  }
  using GetApiFn = const AngeloOSLBridgeAPI *(*)();
  auto fn = reinterpret_cast<GetApiFn>(dlsym(handle, "angelo_osl_bridge_get_api"));
  if (fn == nullptr) {
    fprintf(stderr, "Angelo OSL lazy bridge missing entry symbol: %s\n", dlerror());
    return;
  }
  const AngeloOSLBridgeAPI *api = fn();
  if (api != nullptr && api->abi_version == ANGELO_OSL_BRIDGE_ABI_VERSION) {
    g_osl_api = api;
    g_osl_loaded.store(true, std::memory_order_release);
  }
}

const AngeloOSLBridgeAPI *ensure_osl_bridge()
{
  std::call_once(g_osl_once, load_osl_bridge_impl);
  return g_osl_api;
}

bool scene_uses_osl(const Scene *scene)
{
  if (scene == nullptr) {
    return false;
  }
  if (scene->shader_manager && scene->shader_manager->use_osl()) {
    return true;
  }
  if (scene->camera && !scene->camera->script_name.empty()) {
    return true;
  }
  return false;
}

}  // namespace

/* --- OSLManager --- */

OSLManager::OSLManager(Device *device) : device_(device), state_(nullptr), need_update_(true) {}

OSLManager::~OSLManager()
{
  if (state_ != nullptr && g_osl_loaded.load(std::memory_order_acquire) && g_osl_api != nullptr) {
    g_osl_api->manager_destroy_state(this);
  }
}

void OSLManager::free_memory()
{
  if (g_osl_loaded.load(std::memory_order_acquire) && g_osl_api != nullptr) {
    g_osl_api->manager_free_memory();
  }
}

void OSLManager::reset(Scene *scene)
{
  if (state_ != nullptr && g_osl_loaded.load(std::memory_order_acquire) && g_osl_api != nullptr) {
    g_osl_api->manager_reset(this, scene);
  }
  else {
    need_update_ = true;
  }
}

void OSLManager::device_update_pre(Device *device, Scene *scene)
{
  if (state_ == nullptr && !scene_uses_osl(scene)) {
    return;
  }
  if (const AngeloOSLBridgeAPI *api = ensure_osl_bridge()) {
    api->manager_device_update_pre(this, device, scene);
  }
}

void OSLManager::device_update_post(Device *device,
                                    Scene *scene,
                                    Progress &progress,
                                    const bool reload_kernels)
{
  if (state_ == nullptr && !scene_uses_osl(scene)) {
    need_update_ = false;
    return;
  }
  if (const AngeloOSLBridgeAPI *api = ensure_osl_bridge()) {
    api->manager_device_update_post(this, device, scene, progress, reload_kernels);
  }
}

void OSLManager::device_free(Device *device, DeviceScene *dscene, Scene *scene)
{
  if (state_ == nullptr && !g_osl_loaded.load(std::memory_order_acquire)) {
    return;
  }
  if (g_osl_api != nullptr) {
    g_osl_api->manager_device_free(this, device, dscene, scene);
  }
}

bool OSLManager::osl_compile(const string &inputfile, const string &outputfile)
{
  const AngeloOSLBridgeAPI *api = ensure_osl_bridge();
  return api ? api->manager_osl_compile(inputfile, outputfile) : false;
}

bool OSLManager::osl_query(OSL::OSLQuery &query, const string &filepath)
{
  const AngeloOSLBridgeAPI *api = ensure_osl_bridge();
  return api ? api->manager_osl_query(query, filepath) : false;
}

const char *OSLManager::shader_test_loaded(const string &hash)
{
  if (state_ == nullptr || !g_osl_loaded.load(std::memory_order_acquire) || g_osl_api == nullptr) {
    return nullptr;
  }
  return g_osl_api->manager_shader_test_loaded(this, hash);
}

const char *OSLManager::shader_load_bytecode(const string &hash, const string &bytecode)
{
  const AngeloOSLBridgeAPI *api = ensure_osl_bridge();
  return api ? api->manager_shader_load_bytecode(this, hash, bytecode) : nullptr;
}

const char *OSLManager::shader_load_filepath(string filepath)
{
  const AngeloOSLBridgeAPI *api = ensure_osl_bridge();
  return api ? api->manager_shader_load_filepath(this, std::move(filepath)) : nullptr;
}

OSLShaderInfo *OSLManager::shader_loaded_info(const string &hash)
{
  if (state_ == nullptr || !g_osl_loaded.load(std::memory_order_acquire) || g_osl_api == nullptr) {
    return nullptr;
  }
  return g_osl_api->manager_shader_loaded_info(this, hash);
}

void OSLManager::shading_system_init(const string &colorspace_interop_id)
{
  if (const AngeloOSLBridgeAPI *api = ensure_osl_bridge()) {
    api->manager_shading_system_init(this, colorspace_interop_id);
  }
}

OSL::ShadingSystem *OSLManager::get_shading_system(Device *sub_device)
{
  const AngeloOSLBridgeAPI *api = ensure_osl_bridge();
  return api ? api->manager_get_shading_system(this, sub_device) : nullptr;
}

OSL::TextureSystem *OSLManager::get_texture_system()
{
  const AngeloOSLBridgeAPI *api = ensure_osl_bridge();
  return api ? api->manager_get_texture_system(this) : nullptr;
}

bool OSLManager::shading_system_getattribute(OSL::ShadingSystem *ss,
                                             string_view name,
                                             OSL::TypeDesc type,
                                             void *val)
{
  const AngeloOSLBridgeAPI *api = ensure_osl_bridge();
  return api ? api->manager_shading_system_getattribute_global(ss, name, type, val) : false;
}

bool OSLManager::shading_system_getattribute(OSL::ShadingSystem *ss,
                                             OSL::ShaderGroup *group,
                                             string_view name,
                                             OSL::TypeDesc type,
                                             void *val)
{
  const AngeloOSLBridgeAPI *api = ensure_osl_bridge();
  return api ? api->manager_shading_system_getattribute_group(ss, group, name, type, val) : false;
}

void OSLManager::foreach_osl_device(Device *device,
                                    const std::function<void(Device *, OSLGlobals *)> &callback)
{
  device->foreach_device([&callback](Device *sub_device) {
    OSLGlobals *og = sub_device->get_cpu_osl_memory();
    if (og != nullptr) {
      callback(sub_device, og);
    }
  });
}

void OSLManager::tag_update()
{
  need_update_ = true;
}

bool OSLManager::need_update() const
{
  return need_update_;
}

/* --- OSLShaderManager --- */

unique_ptr<ShaderManager> OSLShaderManager::create_instance()
{
  const AngeloOSLBridgeAPI *api = ensure_osl_bridge();
  return unique_ptr<ShaderManager>(api ? api->shader_manager_create() : nullptr);
}

OSLNode *OSLShaderManager::osl_node(ShaderGraph *graph,
                                    Scene *scene,
                                    const std::string &filepath,
                                    const std::string &bytecode_hash,
                                    const std::string &bytecode)
{
  const AngeloOSLBridgeAPI *api = ensure_osl_bridge();
  return api ? api->shader_manager_osl_node(graph, scene, filepath, bytecode_hash, bytecode) :
               nullptr;
}

void OSLShaderManager::osl_image_handles(Device *device,
                                         ImageManager *image_manager,
                                         set<const ImageSingle *> &image_handles)
{
  if (!g_osl_loaded.load(std::memory_order_acquire) || g_osl_api == nullptr) {
    return;
  }
  g_osl_api->shader_manager_osl_image_handles(device, image_manager, image_handles);
}

/* --- OSLCompiler --- */

void OSLCompiler::add(ShaderNode *node, const char *name, bool isfilepath)
{
  ensure_osl_bridge()->compiler_add(this, node, name, isfilepath);
}
void OSLCompiler::add_output_converter(const ShaderNode *node,
                                       string_view converter_name,
                                       string_view node_output_parameter,
                                       string_view converter_input_parameter,
                                       string_view converter_output_parameter,
                                       string_view shader_output_parameter)
{
  ensure_osl_bridge()->compiler_add_output_converter(this,
                                                     node,
                                                     converter_name,
                                                     node_output_parameter,
                                                     converter_input_parameter,
                                                     converter_output_parameter,
                                                     shader_output_parameter);
}
void OSLCompiler::parameter(ShaderNode *node, const char *name)
{
  ensure_osl_bridge()->compiler_param_node(this, node, name);
}
void OSLCompiler::parameter(const char *name, const float f)
{
  ensure_osl_bridge()->compiler_param_float(this, name, f);
}
void OSLCompiler::parameter_color(const char *name, const float3 f)
{
  ensure_osl_bridge()->compiler_param_color(this, name, f);
}
void OSLCompiler::parameter_vector(const char *name, const float3 f)
{
  ensure_osl_bridge()->compiler_param_vector(this, name, f);
}
void OSLCompiler::parameter_normal(const char *name, const float3 f)
{
  ensure_osl_bridge()->compiler_param_normal(this, name, f);
}
void OSLCompiler::parameter_point(const char *name, const float3 f)
{
  ensure_osl_bridge()->compiler_param_point(this, name, f);
}
void OSLCompiler::parameter(const char *name, const int f)
{
  ensure_osl_bridge()->compiler_param_int(this, name, f);
}
void OSLCompiler::parameter(const char *name, const char *s)
{
  ensure_osl_bridge()->compiler_param_cstr(this, name, s);
}
void OSLCompiler::parameter(const char *name, ustring str)
{
  ensure_osl_bridge()->compiler_param_ustring(this, name, str);
}
void OSLCompiler::parameter(const char *name, const Transform &tfm)
{
  ensure_osl_bridge()->compiler_param_tfm(this, name, tfm);
}
void OSLCompiler::parameter_array(const char *name, const float f[], int arraylen)
{
  ensure_osl_bridge()->compiler_param_array(this, name, f, arraylen);
}
void OSLCompiler::parameter_color_array(const char *name, const array<packed_float3> &f)
{
  ensure_osl_bridge()->compiler_param_color_array(this, name, f);
}
void OSLCompiler::parameter_string_array(const char *name, const array<ustring> &a)
{
  ensure_osl_bridge()->compiler_param_string_array(this, name, a);
}
void OSLCompiler::parameter_attribute(const char *name, ustring s)
{
  ensure_osl_bridge()->compiler_param_attribute(this, name, s);
}
void OSLCompiler::parameter_texture(const char *name, const ImageHandle &handle)
{
  ensure_osl_bridge()->compiler_param_texture(this, name, handle);
}
void OSLCompiler::parameter_texture_ies(const char *name, const int svm_slot)
{
  ensure_osl_bridge()->compiler_param_texture_ies(this, name, svm_slot);
}

/* --- OSLThreadData --- */

OSLThreadData::OSLThreadData(OSLGlobals *osl_globals, const int thread_index)
    : globals(osl_globals), thread_index(thread_index)
{
  if (globals == nullptr || !(globals->use_shading || globals->use_camera)) {
    return;
  }
  if (const AngeloOSLBridgeAPI *api = ensure_osl_bridge()) {
    api->thread_data_init(this, osl_globals, thread_index);
  }
}

OSLThreadData::~OSLThreadData()
{
  if ((context != nullptr || osl_thread_info != nullptr) &&
      g_osl_loaded.load(std::memory_order_acquire) && g_osl_api != nullptr)
  {
    g_osl_api->thread_data_destroy(this);
  }
}

OSLThreadData::OSLThreadData(OSLThreadData &&other) noexcept
    : globals(other.globals),
      ss(other.ss),
      thread_index(other.thread_index),
      shader_globals(other.shader_globals),
      tracedata(other.tracedata),
      osl_thread_info(other.osl_thread_info),
      context(other.context)
{
  shader_globals.tracedata = &tracedata;
  memset((void *)&other.shader_globals, 0, sizeof(other.shader_globals));
  memset((void *)&other.tracedata, 0, sizeof(other.tracedata));
  other.thread_index = -1;
  other.context = nullptr;
  other.osl_thread_info = nullptr;
}

/* --- OSL Kernel Evaluation Trampolines --- */

template<>
void osl_eval_nodes<SHADER_TYPE_SURFACE, IntegratorShadowState>(
    const ThreadKernelGlobalsCPU *kg,
    IntegratorShadowState state,
    ShaderData *sd,
    const PathRayVisibility path_visibility,
    const uint32_t path_flag)
{
  g_osl_api->eval_surface_shadow(kg, state, sd, path_visibility, path_flag);
}

template<>
void osl_eval_nodes<SHADER_TYPE_SURFACE, IntegratorState>(
    const ThreadKernelGlobalsCPU *kg,
    IntegratorState state,
    ShaderData *sd,
    const PathRayVisibility path_visibility,
    const uint32_t path_flag)
{
  g_osl_api->eval_surface_state(kg, state, sd, path_visibility, path_flag);
}

template<>
void osl_eval_nodes<SHADER_TYPE_SURFACE, IntegratorBakeState>(
    const ThreadKernelGlobalsCPU *kg,
    IntegratorBakeState state,
    ShaderData *sd,
    const PathRayVisibility path_visibility,
    const uint32_t path_flag)
{
  g_osl_api->eval_surface_bake(kg, state, sd, path_visibility, path_flag);
}

template<>
void osl_eval_nodes<SHADER_TYPE_VOLUME, IntegratorShadowState>(
    const ThreadKernelGlobalsCPU *kg,
    IntegratorShadowState state,
    ShaderData *sd,
    const PathRayVisibility path_visibility,
    const uint32_t path_flag)
{
  g_osl_api->eval_volume_shadow(kg, state, sd, path_visibility, path_flag);
}

template<>
void osl_eval_nodes<SHADER_TYPE_VOLUME, IntegratorState>(
    const ThreadKernelGlobalsCPU *kg,
    IntegratorState state,
    ShaderData *sd,
    const PathRayVisibility path_visibility,
    const uint32_t path_flag)
{
  g_osl_api->eval_volume_state(kg, state, sd, path_visibility, path_flag);
}

template<>
void osl_eval_nodes<SHADER_TYPE_VOLUME, IntegratorBakeState>(
    const ThreadKernelGlobalsCPU *kg,
    IntegratorBakeState state,
    ShaderData *sd,
    const PathRayVisibility path_visibility,
    const uint32_t path_flag)
{
  g_osl_api->eval_volume_bake(kg, state, sd, path_visibility, path_flag);
}

template<>
void osl_eval_nodes<SHADER_TYPE_DISPLACEMENT, IntegratorShadowState>(
    const ThreadKernelGlobalsCPU *kg,
    IntegratorShadowState state,
    ShaderData *sd,
    const PathRayVisibility path_visibility,
    const uint32_t path_flag)
{
  g_osl_api->eval_disp_shadow(kg, state, sd, path_visibility, path_flag);
}

template<>
void osl_eval_nodes<SHADER_TYPE_DISPLACEMENT, IntegratorState>(
    const ThreadKernelGlobalsCPU *kg,
    IntegratorState state,
    ShaderData *sd,
    const PathRayVisibility path_visibility,
    const uint32_t path_flag)
{
  g_osl_api->eval_disp_state(kg, state, sd, path_visibility, path_flag);
}

template<>
void osl_eval_nodes<SHADER_TYPE_DISPLACEMENT, IntegratorBakeState>(
    const ThreadKernelGlobalsCPU *kg,
    IntegratorBakeState state,
    ShaderData *sd,
    const PathRayVisibility path_visibility,
    const uint32_t path_flag)
{
  g_osl_api->eval_disp_bake(kg, state, sd, path_visibility, path_flag);
}

packed_float3 osl_eval_camera(const ThreadKernelGlobalsCPU *kg,
                              ShaderData *sd,
                              const packed_float3 sensor,
                              const packed_float3 dSdx,
                              const packed_float3 dSdy,
                              const float2 rand_lens,
                              packed_float3 &P,
                              packed_float3 &dPdx,
                              packed_float3 &dPdy,
                              packed_float3 &D,
                              packed_float3 &dDdx,
                              packed_float3 &dDdy)
{
  return g_osl_api->eval_camera(kg, sd, sensor, dSdx, dSdy, rand_lens, P, dPdx, dPdy, D, dDdx, dDdy);
}

CCL_NAMESPACE_END
