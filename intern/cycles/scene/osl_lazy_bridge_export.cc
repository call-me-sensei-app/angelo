/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "scene/osl_lazy_bridge_api.hh"

#include <utility>

CCL_NAMESPACE_BEGIN

namespace {

void bridge_manager_destroy_state(OSLManager *mgr)
{
  mgr->destroy_state();
}
void bridge_manager_reset(OSLManager *mgr, Scene *scene)
{
  mgr->reset(scene);
}
void bridge_manager_device_update_pre(OSLManager *mgr, Device *device, Scene *scene)
{
  mgr->device_update_pre(device, scene);
}
void bridge_manager_device_update_post(
    OSLManager *mgr, Device *device, Scene *scene, Progress &progress, bool reload_kernels)
{
  mgr->device_update_post(device, scene, progress, reload_kernels);
}
void bridge_manager_device_free(OSLManager *mgr, Device *device, DeviceScene *dscene, Scene *scene)
{
  mgr->device_free(device, dscene, scene);
}
const char *bridge_manager_shader_test_loaded(OSLManager *mgr, const string &hash)
{
  return mgr->shader_test_loaded(hash);
}
const char *bridge_manager_shader_load_bytecode(OSLManager *mgr,
                                                const string &hash,
                                                const string &bytecode)
{
  return mgr->shader_load_bytecode(hash, bytecode);
}
const char *bridge_manager_shader_load_filepath(OSLManager *mgr, string filepath)
{
  return mgr->shader_load_filepath(std::move(filepath));
}
OSLShaderInfo *bridge_manager_shader_loaded_info(OSLManager *mgr, const string &hash)
{
  return mgr->shader_loaded_info(hash);
}
void bridge_manager_shading_system_init(OSLManager *mgr, const string &colorspace_interop_id)
{
  mgr->shading_system_init(colorspace_interop_id);
}
OSL::ShadingSystem *bridge_manager_get_shading_system(OSLManager *mgr, Device *sub_device)
{
  return mgr->get_shading_system(sub_device);
}
OSL::TextureSystem *bridge_manager_get_texture_system(OSLManager *mgr)
{
  return mgr->get_texture_system();
}
bool bridge_manager_shading_system_getattribute_global(OSL::ShadingSystem *ss,
                                                       string_view name,
                                                       OSL::TypeDesc type,
                                                       void *val)
{
  return OSLManager::shading_system_getattribute(ss, name, type, val);
}
bool bridge_manager_shading_system_getattribute_group(OSL::ShadingSystem *ss,
                                                      OSL::ShaderGroup *group,
                                                      string_view name,
                                                      OSL::TypeDesc type,
                                                      void *val)
{
  return OSLManager::shading_system_getattribute(ss, group, name, type, val);
}

ShaderManager *bridge_shader_manager_create()
{
  return new OSLShaderManager();
}

void bridge_compiler_add(OSLCompiler *c, ShaderNode *node, const char *name, bool isfilepath)
{
  c->add(node, name, isfilepath);
}
void bridge_compiler_add_output_converter(OSLCompiler *c,
                                          const ShaderNode *node,
                                          string_view converter_name,
                                          string_view node_output_parameter,
                                          string_view converter_input_parameter,
                                          string_view converter_output_parameter,
                                          string_view shader_output_parameter)
{
  c->add_output_converter(node,
                          converter_name,
                          node_output_parameter,
                          converter_input_parameter,
                          converter_output_parameter,
                          shader_output_parameter);
}
void bridge_compiler_param_node(OSLCompiler *c, ShaderNode *node, const char *name)
{
  c->parameter(node, name);
}
void bridge_compiler_param_float(OSLCompiler *c, const char *name, float f)
{
  c->parameter(name, f);
}
void bridge_compiler_param_color(OSLCompiler *c, const char *name, float3 f)
{
  c->parameter_color(name, f);
}
void bridge_compiler_param_vector(OSLCompiler *c, const char *name, float3 f)
{
  c->parameter_vector(name, f);
}
void bridge_compiler_param_normal(OSLCompiler *c, const char *name, float3 f)
{
  c->parameter_normal(name, f);
}
void bridge_compiler_param_point(OSLCompiler *c, const char *name, float3 f)
{
  c->parameter_point(name, f);
}
void bridge_compiler_param_int(OSLCompiler *c, const char *name, int f)
{
  c->parameter(name, f);
}
void bridge_compiler_param_cstr(OSLCompiler *c, const char *name, const char *s)
{
  c->parameter(name, s);
}
void bridge_compiler_param_ustring(OSLCompiler *c, const char *name, ustring str)
{
  c->parameter(name, str);
}
void bridge_compiler_param_tfm(OSLCompiler *c, const char *name, const Transform &tfm)
{
  c->parameter(name, tfm);
}
void bridge_compiler_param_array(OSLCompiler *c, const char *name, const float f[], int arraylen)
{
  c->parameter_array(name, f, arraylen);
}
void bridge_compiler_param_color_array(OSLCompiler *c,
                                       const char *name,
                                       const array<packed_float3> &f)
{
  c->parameter_color_array(name, f);
}
void bridge_compiler_param_string_array(OSLCompiler *c,
                                        const char *name,
                                        const array<ustring> &a)
{
  c->parameter_string_array(name, a);
}
void bridge_compiler_param_attribute(OSLCompiler *c, const char *name, ustring s)
{
  c->parameter_attribute(name, s);
}
void bridge_compiler_param_texture(OSLCompiler *c, const char *name, const ImageHandle &handle)
{
  c->parameter_texture(name, handle);
}
void bridge_compiler_param_texture_ies(OSLCompiler *c, const char *name, int svm_slot)
{
  c->parameter_texture_ies(name, svm_slot);
}

void bridge_thread_data_init(OSLThreadData *td, OSLGlobals *globals, int thread_index)
{
  new (td) OSLThreadData(globals, thread_index);
}
void bridge_thread_data_destroy(OSLThreadData *td)
{
  td->~OSLThreadData();
  td->context = nullptr;
  td->osl_thread_info = nullptr;
}

}  // namespace

CCL_NAMESPACE_END

extern "C" __attribute__((visibility("default")))
const ccl::AngeloOSLBridgeAPI *angelo_osl_bridge_get_api()
{
  using namespace ccl;
  static const AngeloOSLBridgeAPI api = {
      ANGELO_OSL_BRIDGE_ABI_VERSION,
      bridge_manager_destroy_state,
      OSLManager::free_memory,
      bridge_manager_reset,
      bridge_manager_device_update_pre,
      bridge_manager_device_update_post,
      bridge_manager_device_free,
      OSLManager::osl_compile,
      OSLManager::osl_query,
      bridge_manager_shader_test_loaded,
      bridge_manager_shader_load_bytecode,
      bridge_manager_shader_load_filepath,
      bridge_manager_shader_loaded_info,
      bridge_manager_shading_system_init,
      bridge_manager_get_shading_system,
      bridge_manager_get_texture_system,
      bridge_manager_shading_system_getattribute_global,
      bridge_manager_shading_system_getattribute_group,
      OSLManager::foreach_osl_device,
      bridge_shader_manager_create,
      OSLShaderManager::osl_node,
      OSLShaderManager::osl_image_handles,
      bridge_compiler_add,
      bridge_compiler_add_output_converter,
      bridge_compiler_param_node,
      bridge_compiler_param_float,
      bridge_compiler_param_color,
      bridge_compiler_param_vector,
      bridge_compiler_param_normal,
      bridge_compiler_param_point,
      bridge_compiler_param_int,
      bridge_compiler_param_cstr,
      bridge_compiler_param_ustring,
      bridge_compiler_param_tfm,
      bridge_compiler_param_array,
      bridge_compiler_param_color_array,
      bridge_compiler_param_string_array,
      bridge_compiler_param_attribute,
      bridge_compiler_param_texture,
      bridge_compiler_param_texture_ies,
      bridge_thread_data_init,
      bridge_thread_data_destroy,
      osl_eval_nodes<SHADER_TYPE_SURFACE, IntegratorShadowState>,
      osl_eval_nodes<SHADER_TYPE_SURFACE, IntegratorState>,
      osl_eval_nodes<SHADER_TYPE_SURFACE, IntegratorBakeState>,
      osl_eval_nodes<SHADER_TYPE_VOLUME, IntegratorShadowState>,
      osl_eval_nodes<SHADER_TYPE_VOLUME, IntegratorState>,
      osl_eval_nodes<SHADER_TYPE_VOLUME, IntegratorBakeState>,
      osl_eval_nodes<SHADER_TYPE_DISPLACEMENT, IntegratorShadowState>,
      osl_eval_nodes<SHADER_TYPE_DISPLACEMENT, IntegratorState>,
      osl_eval_nodes<SHADER_TYPE_DISPLACEMENT, IntegratorBakeState>,
      osl_eval_camera,
  };
  return &api;
}
