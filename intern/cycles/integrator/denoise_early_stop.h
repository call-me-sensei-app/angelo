/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "util/unique_ptr_vector.h"

CCL_NAMESPACE_BEGIN

class AdaptiveSampling;
class DenoiseParams;
class Pass;

/* Angelo's opt-in "Stop Sooner When Denoising" (Integrator::use_denoise_early_stop, off by default,
 * so a default render samples exactly as Blender's Cycles does; doc/angelo/render_engines.rst,
 * "Cycles renders like Blender"). When a denoiser cleans a final offline render, convergence checks
 * may start from 30 samples and the noise threshold in use is raised four times (to at most
 * max(threshold, 1.0)), leaving that noise to the denoiser: faster, with a measurable loss of fine
 * detail. Decided in two steps, settings first, so a render the settings rule out never looks at
 * its passes; the session asks per pass and stops at the first that rules it out. */

/* The person's settings and the kind of render, as the policy reads them. */
struct DenoiseEarlyStopRender {
  /* A final (F12 or background) render, not the viewport. */
  bool final_render = false;
  bool baking = false;
  /* The render's sample count. */
  int samples = 0;
  /* The person's Min Samples (0 = automatic) and Noise Threshold (0 = automatic). */
  int min_samples = 0;
  float threshold = 0.0f;
};

/* Step 1: true when the settings allow the early stop (the checkbox itself is the caller's). */
bool denoise_early_stop_settings_allow(const AdaptiveSampling &adaptive_sampling,
                                       const DenoiseParams &denoise_params,
                                       const DenoiseEarlyStopRender &render);

/* Step 2, per pass: true for a pass the person reads undenoised, which rules the early stop out: a
 * light group, or a noisy pass they asked for whose denoised counterpart is not written (Blender
 * registers "Noisy Image" and "Noisy Shadow Catcher" beside their denoised passes whenever denoising
 * is on; those do not count). */
bool denoise_early_stop_pass_reads_undenoised(const Pass &pass, const unique_ptr_vector<Pass> &passes);

/* The adjustment itself: min samples at most 30, threshold x4 capped at max(threshold, 1.0). */
void denoise_early_stop_adjust(AdaptiveSampling &adaptive_sampling);

CCL_NAMESPACE_END
