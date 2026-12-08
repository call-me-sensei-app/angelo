/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: Apache-2.0 */

/* The opt-in "Stop Sooner When Denoising" policy (integrator/denoise_early_stop.h): every setting it
 * needs (each guard on its own), the passes that rule it out (real Pass nodes, as the session hands
 * them over), and the adjustment. Off by default is pinned on the Python side
 * (test_native_cycles_render_parity.py); this pins what turning it on does. */

#include <gtest/gtest.h>

#include "device/denoise.h"
#include "integrator/adaptive_sampling.h"
#include "integrator/denoise_early_stop.h"
#include "scene/pass.h"

CCL_NAMESPACE_BEGIN

namespace {

AdaptiveSampling adaptive(const float threshold = 0.01f, const int min_samples = 64)
{
  AdaptiveSampling adaptive_sampling;
  adaptive_sampling.use = true;
  adaptive_sampling.adaptive_step = 4;
  adaptive_sampling.min_samples = min_samples;
  adaptive_sampling.threshold = threshold;
  return adaptive_sampling;
}

DenoiseParams denoising()
{
  DenoiseParams params;
  params.use = true;
  params.type = DENOISER_OPENIMAGEDENOISE;
  params.start_sample = 0;
  return params;
}

/* Angelo's Final preset as a background render: 1024 samples, threshold 0.01, automatic min. */
DenoiseEarlyStopRender final_render()
{
  DenoiseEarlyStopRender render;
  render.final_render = true;
  render.samples = 1024;
  render.min_samples = 0;
  render.threshold = 0.01f;
  return render;
}

void add_pass(unique_ptr_vector<Pass> &passes,
              const PassType type,
              const PassMode mode,
              const char *lightgroup = nullptr)
{
  unique_ptr<Pass> pass = make_unique<Pass>();
  pass->set_type(type);
  pass->set_mode(mode);
  /* A pass outside any light group keeps the default (empty) ustring, as Blender's sync leaves it. */
  if (lightgroup) {
    pass->set_lightgroup(ustring(lightgroup));
  }
  passes.push_back(std::move(pass));
}

/* A pass Cycles adds for its own needs (Film::add_auto_pass), such as adaptive sampling's buffer. */
struct AutoPass : public Pass {
  AutoPass(const PassType type, const PassMode mode)
  {
    set_type(type);
    set_mode(mode);
    is_auto_ = true;
  }
};

/* True when some pass of the list rules the early stop out (the session's loop). */
bool any_reads_undenoised(const unique_ptr_vector<Pass> &passes)
{
  for (const Pass *pass : passes) {
    if (denoise_early_stop_pass_reads_undenoised(*pass, passes)) {
      return true;
    }
  }
  return false;
}

}  // namespace

TEST(integrator_denoise_early_stop, settings_allow_a_denoised_final_render_with_automatic_values)
{
  EXPECT_TRUE(denoise_early_stop_settings_allow(adaptive(), denoising(), final_render()));

  DenoiseEarlyStopRender automatic_threshold = final_render();
  automatic_threshold.threshold = 0.0f;
  EXPECT_TRUE(denoise_early_stop_settings_allow(adaptive(0.03125f), denoising(), automatic_threshold));
}

TEST(integrator_denoise_early_stop, every_setting_is_required_on_its_own)
{
  AdaptiveSampling no_adaptive = adaptive();
  no_adaptive.use = false;
  EXPECT_FALSE(denoise_early_stop_settings_allow(no_adaptive, denoising(), final_render()));

  DenoiseParams no_denoise = denoising();
  no_denoise.use = false;
  EXPECT_FALSE(denoise_early_stop_settings_allow(adaptive(), no_denoise, final_render()));

  DenoiseParams no_denoiser = denoising();
  no_denoiser.type = DENOISER_NONE;
  EXPECT_FALSE(denoise_early_stop_settings_allow(adaptive(), no_denoiser, final_render()));

  DenoiseParams denoise_after_the_end = denoising();
  denoise_after_the_end.start_sample = 1024;
  EXPECT_FALSE(denoise_early_stop_settings_allow(adaptive(), denoise_after_the_end, final_render()));

  DenoiseEarlyStopRender viewport = final_render();
  viewport.final_render = false;
  EXPECT_FALSE(denoise_early_stop_settings_allow(adaptive(), denoising(), viewport));

  DenoiseEarlyStopRender bake = final_render();
  bake.baking = true;
  EXPECT_FALSE(denoise_early_stop_settings_allow(adaptive(), denoising(), bake));

  /* The sample-count guard on its own: a denoise start below zero keeps the start-sample guard
   * from deciding it (a supported start sample is never negative, so the two overlap in use). */
  DenoiseParams start_before_zero = denoising();
  start_before_zero.start_sample = -1;
  DenoiseEarlyStopRender no_samples = final_render();
  no_samples.samples = 0;
  EXPECT_FALSE(denoise_early_stop_settings_allow(adaptive(), start_before_zero, no_samples));
  EXPECT_TRUE(denoise_early_stop_settings_allow(adaptive(), start_before_zero, final_render()));

  DenoiseEarlyStopRender explicit_min = final_render();
  explicit_min.min_samples = 64;
  EXPECT_FALSE(denoise_early_stop_settings_allow(adaptive(), denoising(), explicit_min));

  DenoiseEarlyStopRender tight_threshold = final_render();
  tight_threshold.threshold = 0.005f;
  EXPECT_FALSE(denoise_early_stop_settings_allow(adaptive(0.005f), denoising(), tight_threshold));
}

TEST(integrator_denoise_early_stop, passes_a_person_reads_undenoised)
{
  unique_ptr_vector<Pass> none;
  EXPECT_FALSE(any_reads_undenoised(none));

  /* What Blender registers with denoising on: Combined + Noisy Image, Shadow Catcher + its noisy. */
  unique_ptr_vector<Pass> paired;
  add_pass(paired, PASS_COMBINED, PassMode::DENOISED);
  add_pass(paired, PASS_COMBINED, PassMode::NOISY);
  add_pass(paired, PASS_SHADOW_CATCHER, PassMode::DENOISED);
  add_pass(paired, PASS_SHADOW_CATCHER, PassMode::NOISY);
  EXPECT_FALSE(any_reads_undenoised(paired));

  /* A pass written denoised (such as Volume Scatter with denoising data) is read clean. */
  add_pass(paired, PASS_VOLUME_SCATTER, PassMode::DENOISED);
  EXPECT_FALSE(any_reads_undenoised(paired));

  /* A noisy Shadow Catcher whose denoised pass is not written: read raw. */
  unique_ptr_vector<Pass> catcher_alone;
  add_pass(catcher_alone, PASS_COMBINED, PassMode::DENOISED);
  add_pass(catcher_alone, PASS_COMBINED, PassMode::NOISY);
  add_pass(catcher_alone, PASS_SHADOW_CATCHER, PassMode::NOISY);
  EXPECT_TRUE(any_reads_undenoised(catcher_alone));

  /* A noisy Combined with no denoised Combined. */
  unique_ptr_vector<Pass> combined_alone;
  add_pass(combined_alone, PASS_COMBINED, PassMode::NOISY);
  EXPECT_TRUE(any_reads_undenoised(combined_alone));

  /* A light pass such as Diffuse Direct, and an AOV. */
  unique_ptr_vector<Pass> light_pass;
  add_pass(light_pass, PASS_COMBINED, PassMode::DENOISED);
  add_pass(light_pass, PASS_COMBINED, PassMode::NOISY);
  add_pass(light_pass, PASS_DIFFUSE_DIRECT, PassMode::NOISY);
  EXPECT_TRUE(any_reads_undenoised(light_pass));
  unique_ptr_vector<Pass> aov;
  add_pass(aov, PASS_AOV_COLOR, PassMode::NOISY);
  EXPECT_TRUE(any_reads_undenoised(aov));

  /* A pass Cycles adds automatically is never read by a person, noisy or not (review r3). */
  unique_ptr_vector<Pass> with_auto;
  add_pass(with_auto, PASS_COMBINED, PassMode::DENOISED);
  add_pass(with_auto, PASS_COMBINED, PassMode::NOISY);
  with_auto.push_back(make_unique<AutoPass>(PASS_ADAPTIVE_AUX_BUFFER, PassMode::NOISY));
  EXPECT_FALSE(any_reads_undenoised(with_auto));

  /* Only Combined and Shadow Catcher have a noisy pass that pairs with a denoised one: a noisy
   * Volume Scatter is read raw even beside a denoised Volume Scatter (review r3). */
  unique_ptr_vector<Pass> volume_pair;
  add_pass(volume_pair, PASS_COMBINED, PassMode::DENOISED);
  add_pass(volume_pair, PASS_COMBINED, PassMode::NOISY);
  add_pass(volume_pair, PASS_VOLUME_SCATTER, PassMode::DENOISED);
  add_pass(volume_pair, PASS_VOLUME_SCATTER, PassMode::NOISY);
  EXPECT_TRUE(any_reads_undenoised(volume_pair));

  /* Any light group, even one written denoised. */
  unique_ptr_vector<Pass> lightgroup;
  add_pass(lightgroup, PASS_COMBINED, PassMode::DENOISED, "key_light");
  EXPECT_TRUE(any_reads_undenoised(lightgroup));
}

TEST(integrator_denoise_early_stop, adjusts_min_samples_and_threshold)
{
  AdaptiveSampling at_default = adaptive(0.01f, 64);
  denoise_early_stop_adjust(at_default);
  EXPECT_EQ(at_default.min_samples, 30);
  EXPECT_FLOAT_EQ(at_default.threshold, 0.04f);
  EXPECT_TRUE(at_default.use);
  EXPECT_EQ(at_default.adaptive_step, 4);

  AdaptiveSampling low_min = adaptive(0.1f, 16);
  denoise_early_stop_adjust(low_min);
  EXPECT_EQ(low_min.min_samples, 16);
  EXPECT_FLOAT_EQ(low_min.threshold, 0.4f);

  /* Capped at max(threshold, 1.0): never above 1.0 from below it, never below the threshold in use
   * (an automatic threshold can exceed 1.0, where the adjustment leaves it as it is). */
  AdaptiveSampling high = adaptive(0.5f, 64);
  denoise_early_stop_adjust(high);
  EXPECT_FLOAT_EQ(high.threshold, 1.0f);
  AdaptiveSampling above_one = adaptive(2.0f, 64);
  denoise_early_stop_adjust(above_one);
  EXPECT_FLOAT_EQ(above_one.threshold, 2.0f);
}

CCL_NAMESPACE_END
