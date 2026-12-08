/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "integrator/denoise_early_stop.h"

#include "device/denoise.h"
#include "integrator/adaptive_sampling.h"
#include "scene/pass.h"

#include "util/math_base.h"

CCL_NAMESPACE_BEGIN

bool denoise_early_stop_settings_allow(const AdaptiveSampling &adaptive_sampling,
                                       const DenoiseParams &denoise_params,
                                       const DenoiseEarlyStopRender &render)
{
  return adaptive_sampling.use && render.final_render && !render.baking && denoise_params.use &&
         denoise_params.type != DENOISER_NONE && render.samples > 0 &&
         denoise_params.start_sample < render.samples && render.min_samples == 0 &&
         (render.threshold == 0.0f || render.threshold >= 0.01f);
}

bool denoise_early_stop_pass_reads_undenoised(const Pass &pass, const unique_ptr_vector<Pass> &passes)
{
  if (!pass.get_lightgroup().empty()) {
    return true;
  }
  if (pass.is_auto() || pass.get_mode() != PassMode::NOISY) {
    return false;
  }
  const PassType type = pass.get_type();
  const bool has_denoised_pair = (type == PASS_COMBINED || type == PASS_SHADOW_CATCHER) &&
                                 Pass::find(passes, type, PassMode::DENOISED) != nullptr;
  return !has_denoised_pair;
}

void denoise_early_stop_adjust(AdaptiveSampling &adaptive_sampling)
{
  adaptive_sampling.min_samples = min(adaptive_sampling.min_samples, 30);
  const float threshold = adaptive_sampling.threshold;
  adaptive_sampling.threshold = min(threshold * 4.0f, max(threshold, 1.0f));
}

CCL_NAMESPACE_END
