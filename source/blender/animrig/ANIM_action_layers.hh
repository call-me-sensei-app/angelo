/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup animrig
 * \brief Animation layers on layered Actions: which layers play, how a layer blends onto the
 * layers below it, keying a pose into one layer of the stack, and merging a layer down.
 *
 * Angelo early adoption of upstream's layered animation (Project Baklava): the data model is
 * upstream's (`ActionLayer` influence, mix mode and flags, `bAction::layer_active_index`), and
 * the blend math is upstream's own NLA math (`nla_blend_value`, `nla_combine_value` and the
 * quaternion combine in `anim_sys.cc`), so a layered Action plays the way the same strips would
 * play stacked in the NLA. Contract: doc/angelo/animation_layers.rst.
 */

#pragma once

#include <string>

#include "BLI_span.hh"
#include "BLI_string_ref.hh"
#include "BLI_vector.hh"

#include "ANIM_action.hh"
#include "ANIM_evaluation.hh"

namespace blender {

struct AnimationEvalContext;
struct Main;
struct NlaKeyframingContext;
struct PointerRNA;
struct PropertyRNA;

}  // namespace blender

namespace blender::animrig {

/**
 * Whether the layer contributes to evaluation: not muted, and soloed when any layer of the Action
 * is soloed. The layer list order is the blend order (index 0 at the bottom).
 */
bool layer_is_evaluated(const Action &action, const Layer &layer);

/** The layers that contribute to evaluation, bottom first. */
Vector<Layer *> evaluated_layers(Action &action);

/**
 * Blend one layer's own evaluation result onto `lower` (the result of the layers below it), in
 * place, by the layer's mix mode and influence. A channel the lower layers do not animate blends
 * onto the property's default value (unit quaternion, zero axis-angle, one for proportional
 * properties such as scale), as the NLA does, so a layer never reads a value animation wrote.
 */
void blend_layer_result(EvaluationResult &lower,
                        const EvaluationResult &layer_result,
                        const Layer &layer);

/**
 * The values to key into `key_layer` at `frame` so that the whole layer stack produces
 * `desired` (every array element of the property, as keyframe insertion passes them). The layers
 * below are inverted through the key layer's own blend, the layers above it through theirs. When the
 * key layer is the Action's bottom layer and the only one playing, or does not play (muted, or
 * left out by solo), `desired` is returned unchanged; any other layer blends over the defaults.
 *
 * \param animated_id_ptr: the animated ID (the original, as keying uses).
 * \param prop: the property `rna_path` resolves to on the ID.
 * \param r_unsolved: set when an element has no solution (the desired value is then returned for
 * it; viewport keying refuses such a key);
 * \param r_unsolved_elements: the same, element by element (a quaternion solved as one marks all
 * four).
 * \param new_curve_rounds: whether a curve the caller will make for an element keeps whole numbers
 * (viewport keying flags an integer, boolean or enum property's new curve so); an existing curve
 * decides for itself. A discrete property's value (integer, boolean, enum) is replayed through the
 * stack and kept only if it gives the desired raw value exactly.
 * \return the values to key; where no solution exists (an Override layer at full influence above
 * the key layer), the element keeps its desired value. A key layer at influence 0 plays nothing of
 * its keys: `desired` is returned unchanged.
 */
Vector<float> layer_keying_values(PointerRNA &animated_id_ptr,
                                  Action &action,
                                  Layer &key_layer,
                                  slot_handle_t slot_handle,
                                  float frame,
                                  StringRefNull rna_path,
                                  PropertyRNA *prop,
                                  Span<float> desired,
                                  bool *r_unsolved = nullptr,
                                  MutableSpan<bool> r_unsolved_elements = {},
                                  bool new_curve_rounds = false);

/**
 * What the Action's layer stack plays for each element of `rna_path` at `frame` (the raw output,
 * before RNA receives it); `r_animated` marks the elements the stack writes. Viewport keying
 * checks its key against it.
 */
Vector<float> layer_stack_values(PointerRNA &animated_id_ptr,
                                 Action &action,
                                 slot_handle_t slot_handle,
                                 float frame,
                                 StringRefNull rna_path,
                                 int size,
                                 MutableSpan<bool> r_animated);

/**
 * The stack's raw value for each discrete element (boolean, integer, enum) of `values` that
 * already displays as posed: RNA truncates and clamps what playback writes (a 0.75 shows as 0,
 * a -1 on an unsigned integer clamps to 0, a summed 2 as true), so a key of the shown value
 * solved as that value would move every other frame the layers play; solved as the raw value, a
 * key of what is shown keeps what plays. When `nla_context` is non-identity, the stack's raw
 * output is blended forward through the NLA context (#BKE_animsys_nla_eval_keyframe_values) and
 * compared as written to RNA against `posed`. `values` holds the posed values (or NLA-remapped
 * values when `nla_context` is non-identity) on entry; an element the stack does not animate, or
 * displays otherwise, is left as it is (a changed value is keyed as given).
 */
void layer_keying_targets(PointerRNA &animated_id_ptr,
                          Action &action,
                          slot_handle_t slot_handle,
                          float frame,
                          StringRefNull rna_path,
                          PointerRNA &prop_ptr,
                          PropertyRNA *prop,
                          MutableSpan<float> values,
                          NlaKeyframingContext *nla_context = nullptr,
                          const AnimationEvalContext *anim_eval_context = nullptr,
                          Span<float> posed = {});

/**
 * The layer that anchors a channel keyed into `key_layer` when no layer below it animates the
 * channel: the bottom evaluated layer, or nullptr when `key_layer` is that layer (or not
 * evaluated). Without the anchor, the channel would blend onto its default value (as in the NLA)
 * and the object would jump; with it, the bottom layer holds the value the channel had.
 */
Layer *layer_anchor_for_keying(Action &action, Layer &key_layer);

/**
 * Whether an evaluated layer below `key_layer` has an F-Curve for element `index` of `rna_path`, in
 * the slot. Looks the element up directly: any array length, no allocation.
 */
bool layer_animated_below(Action &action,
                          const Layer &key_layer,
                          slot_handle_t slot_handle,
                          StringRefNull rna_path,
                          int index);

/**
 * The layer that a key of element `index` of `rna_path` in `key_layer` anchors, at the element's
 * current value, before it is keyed: #layer_anchor_for_keying when no evaluated layer below
 * `key_layer` animates the element (#layer_animated_below), else nullptr (also for a negative
 * index). The one anchor rule, for viewport keying and for callers that write keys themselves.
 */
Layer *layer_keying_anchor(Action &action,
                           Layer &key_layer,
                           slot_handle_t slot_handle,
                           StringRefNull rna_path,
                           int index);

/**
 * Give `layer` a name no other layer of `action` has (a numeric suffix, as for other data
 * names): layer names identify layers to people and scripts. An empty name becomes the default.
 */
void layer_name_ensure_unique(Action &action, Layer &layer);

/**
 * Whether `action` plays as upstream's single-layer Action does: one layer (or none), and that
 * layer plays (not muted, influence above 0). Anything else plays through the layer stack
 * (#evaluate_action), which leaves out what does not play.
 */
bool action_plays_one_layer(const Action &action);

/** The curves of `slot_handle` on every layer that contributes to playback (evaluated, influence
 * above 0), bottom first: what the stack can write, for the NLA's channel domain. */
Vector<const FCurve *> fcurves_of_playing_layers(const Action &action, slot_handle_t slot_handle);

/** Settings for #layer_merge_down. */
struct LayerMergeSettings {
  /** The frames to sample, inclusive. */
  float frame_start = 1.0f;
  float frame_end = 250.0f;
  /** Frames between samples (above zero). */
  float step = 1.0f;
};

/** What #layer_merge_down did, or why it refused. */
struct LayerMergeResult {
  bool ok = false;
  /** Set when refused: translated (its template, then the names filled in). */
  std::string error;
  /** Channels written into the lower layer. */
  int channels = 0;
  /** Keys written into the lower layer. */
  int keys = 0;
};

/**
 * Merge `upper` into the layer directly below it: for every slot `upper` animates, sample the
 * stack through `upper` over the frame range and key the lower layer so that it alone (with its
 * own blend) produces what both did, then remove `upper`. Channels only the lower layer animates
 * keep their keys. On the merged channels the lower layer's keys inside the range are replaced and
 * its F-Curve modifiers removed: their effect is kept inside the range only, as the upper layer's
 * is, so callers sample every frame that plays (Angelo's merges refuse a range shorter than the
 * scene's, `anim_layers.py`). Both layers are treated as
 * playing, whatever their mute and solo; layers above `upper` are not involved.
 *
 * Refused (nothing changed) when `upper` is the bottom layer, or a slot it animates has no user
 * to resolve its channels on.
 */
LayerMergeResult layer_merge_down(Main &bmain,
                                  Action &action,
                                  Layer &upper,
                                  const LayerMergeSettings &settings);

/**
 * Merge All: merge every playing layer into one in a single pass. The stack is sampled as it
 * plays over the frame range and the lowest playing layer keyed with the samples; the other playing
 * layers are removed and that layer becomes the Action's bottom layer (taken whole), muted layers
 * staying above it in their order. Everything is checked before anything is written, so a refusal
 * (solo set, fewer than two playing layers, a playing layer at influence 0, a merged curve that
 * does not resolve or is muted, a target curve baked to samples, muted or locked, a slot without
 * a user) changes nothing. Channels only the target animates keep their keys.
 */
LayerMergeResult layer_flatten(Main &bmain, Action &action, const LayerMergeSettings &settings);

namespace internal {

/**
 * Evaluate the given layers for the slot and blend them bottom to top; the bottom layer is taken
 * as is (its influence does not apply), as upstream's evaluation does.
 */
EvaluationResult evaluate_layer_stack(PointerRNA &animated_id_ptr,
                                      Action &action,
                                      Span<Layer *> layers,
                                      slot_handle_t slot_handle,
                                      const AnimationEvalContext &anim_eval_context);

}  // namespace internal

}  // namespace blender::animrig
