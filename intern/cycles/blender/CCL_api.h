/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include <functional>
#include <string>

namespace blender {

struct Image;

/* Create python module _cycles used by addon. */
void *CCL_python_module_init();
/* Angelo: the `PyModuleDef` that `_cycles` is made from (its method table is gated in place by the script
 * confinement, whatever module object is made from it). */
void *CCL_python_module_def();

void CCL_log_init();
void CCL_implicit_sharing_init();

/* Texture cache generation. */

bool CCL_resolve_texture_cache(const Image *image,
                               const char *filepath,
                               const char *texture_cache_directory,
                               std::string &r_tx_filepath);

bool CCL_generate_texture_cache(const Image *image,
                                const char *filepath,
                                const char *texture_cache_directory = "",
                                const std::function<bool()> &cancel = nullptr);

}  // namespace blender
