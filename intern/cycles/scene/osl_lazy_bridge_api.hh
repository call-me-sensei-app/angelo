/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include <memory>
#include <string>

#include "kernel/types.h"
#include "kernel/globals.h"
#include "kernel/integrator/state.h"
#include "kernel/osl/camera.h"
#include "kernel/osl/globals.h"
#include "kernel/osl/osl.h"
#include "scene/osl.h"

CCL_NAMESPACE_BEGIN

struct AngeloOSLBridgeAPI {
  int abi_version;

  /* OSLManager */
  void (*manager_destroy_state)(OSLManager *mgr);
  void (*manager_free_memory)();
  void (*manager_reset)(OSLManager *mgr, Scene *scene);
  void (*manager_device_update_pre)(OSLManager *mgr, Device *device, Scene *scene);
  void (*manager_device_update_post)(
      OSLManager *mgr, Device *device, Scene *scene, Progress &progress, bool reload_kernels);
  void (*manager_device_free)(OSLManager *mgr, Device *device, DeviceScene *dscene, Scene *scene);
  bool (*manager_osl_compile)(const string &inputfile, const string &outputfile);
  bool (*manager_osl_query)(OSL::OSLQuery &query, const string &filepath);
  const char *(*manager_shader_test_loaded)(OSLManager *mgr, const string &hash);
  const char *(*manager_shader_load_bytecode)(OSLManager *mgr,
                                              const string &hash,
                                              const string &bytecode);
  const char *(*manager_shader_load_filepath)(OSLManager *mgr, string filepath);
  OSLShaderInfo *(*manager_shader_loaded_info)(OSLManager *mgr, const string &hash);
  void (*manager_shading_system_init)(OSLManager *mgr, const string &colorspace_interop_id);
  OSL::ShadingSystem *(*manager_get_shading_system)(OSLManager *mgr, Device *sub_device);
  OSL::TextureSystem *(*manager_get_texture_system)(OSLManager *mgr);
  bool (*manager_shading_system_getattribute_global)(OSL::ShadingSystem *ss,
                                                     string_view name,
                                                     OSL::TypeDesc type,
                                                     void *val);
  bool (*manager_shading_system_getattribute_group)(OSL::ShadingSystem *ss,
                                                    OSL::ShaderGroup *group,
                                                    string_view name,
                                                    OSL::TypeDesc type,
                                                    void *val);
  void (*manager_foreach_osl_device)(
      Device *device, const std::function<void(Device *, OSLGlobals *)> &callback);

  /* OSLShaderManager */
  ShaderManager *(*shader_manager_create)();
  OSLNode *(*shader_manager_osl_node)(ShaderGraph *graph,
                                      Scene *scene,
                                      const std::string &filepath,
                                      const std::string &bytecode_hash,
                                      const std::string &bytecode);
  void (*shader_manager_osl_image_handles)(Device *device,
                                           ImageManager *image_manager,
                                           set<const ImageSingle *> &image_handles);

  /* OSLCompiler */
  void (*compiler_add)(OSLCompiler *c, ShaderNode *node, const char *name, bool isfilepath);
  void (*compiler_add_output_converter)(OSLCompiler *c,
                                        const ShaderNode *node,
                                        string_view converter_name,
                                        string_view node_output_parameter,
                                        string_view converter_input_parameter,
                                        string_view converter_output_parameter,
                                        string_view shader_output_parameter);
  void (*compiler_param_node)(OSLCompiler *c, ShaderNode *node, const char *name);
  void (*compiler_param_float)(OSLCompiler *c, const char *name, float f);
  void (*compiler_param_color)(OSLCompiler *c, const char *name, float3 f);
  void (*compiler_param_vector)(OSLCompiler *c, const char *name, float3 f);
  void (*compiler_param_normal)(OSLCompiler *c, const char *name, float3 f);
  void (*compiler_param_point)(OSLCompiler *c, const char *name, float3 f);
  void (*compiler_param_int)(OSLCompiler *c, const char *name, int f);
  void (*compiler_param_cstr)(OSLCompiler *c, const char *name, const char *s);
  void (*compiler_param_ustring)(OSLCompiler *c, const char *name, ustring str);
  void (*compiler_param_tfm)(OSLCompiler *c, const char *name, const Transform &tfm);
  void (*compiler_param_array)(OSLCompiler *c, const char *name, const float f[], int arraylen);
  void (*compiler_param_color_array)(OSLCompiler *c,
                                     const char *name,
                                     const array<packed_float3> &f);
  void (*compiler_param_string_array)(OSLCompiler *c, const char *name, const array<ustring> &a);
  void (*compiler_param_attribute)(OSLCompiler *c, const char *name, ustring s);
  void (*compiler_param_texture)(OSLCompiler *c, const char *name, const ImageHandle &handle);
  void (*compiler_param_texture_ies)(OSLCompiler *c, const char *name, int svm_slot);

  /* OSLThreadData */
  void (*thread_data_init)(OSLThreadData *td, OSLGlobals *globals, int thread_index);
  void (*thread_data_destroy)(OSLThreadData *td);

  /* OSL kernel evaluation */
  void (*eval_surface_shadow)(const ThreadKernelGlobalsCPU *kg,
                              IntegratorShadowState state,
                              ShaderData *sd,
                              PathRayVisibility path_visibility,
                              uint32_t path_flag);
  void (*eval_surface_state)(const ThreadKernelGlobalsCPU *kg,
                             IntegratorState state,
                             ShaderData *sd,
                             PathRayVisibility path_visibility,
                             uint32_t path_flag);
  void (*eval_surface_bake)(const ThreadKernelGlobalsCPU *kg,
                            IntegratorBakeState state,
                            ShaderData *sd,
                            PathRayVisibility path_visibility,
                            uint32_t path_flag);
  void (*eval_volume_shadow)(const ThreadKernelGlobalsCPU *kg,
                             IntegratorShadowState state,
                             ShaderData *sd,
                             PathRayVisibility path_visibility,
                             uint32_t path_flag);
  void (*eval_volume_state)(const ThreadKernelGlobalsCPU *kg,
                            IntegratorState state,
                            ShaderData *sd,
                            PathRayVisibility path_visibility,
                            uint32_t path_flag);
  void (*eval_volume_bake)(const ThreadKernelGlobalsCPU *kg,
                           IntegratorBakeState state,
                           ShaderData *sd,
                           PathRayVisibility path_visibility,
                           uint32_t path_flag);
  void (*eval_disp_shadow)(const ThreadKernelGlobalsCPU *kg,
                           IntegratorShadowState state,
                           ShaderData *sd,
                           PathRayVisibility path_visibility,
                           uint32_t path_flag);
  void (*eval_disp_state)(const ThreadKernelGlobalsCPU *kg,
                          IntegratorState state,
                          ShaderData *sd,
                          PathRayVisibility path_visibility,
                          uint32_t path_flag);
  void (*eval_disp_bake)(const ThreadKernelGlobalsCPU *kg,
                         IntegratorBakeState state,
                         ShaderData *sd,
                         PathRayVisibility path_visibility,
                         uint32_t path_flag);
  packed_float3 (*eval_camera)(const ThreadKernelGlobalsCPU *kg,
                               ShaderData *sd,
                               packed_float3 sensor,
                               packed_float3 dSdx,
                               packed_float3 dSdy,
                               float2 rand_lens,
                               packed_float3 &P,
                               packed_float3 &dPdx,
                               packed_float3 &dPdy,
                               packed_float3 &D,
                               packed_float3 &dDdx,
                               packed_float3 &dDdy);
};

constexpr int ANGELO_OSL_BRIDGE_ABI_VERSION = 1;

CCL_NAMESPACE_END

extern "C" {
const ccl::AngeloOSLBridgeAPI *angelo_osl_bridge_get_api();
}
