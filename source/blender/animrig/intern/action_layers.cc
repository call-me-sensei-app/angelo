/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup animrig
 *
 * Animation layers: evaluation order and blending, keying into one layer of the stack, merging a
 * layer down. The blend formulas and their inverses are upstream's NLA ones (`anim_sys.cc`:
 * `nla_blend_value`, `nla_combine_value`, `nla_combine_quaternion` and the inverted variants),
 * restated here for the layer mix modes: Replace, Add, Subtract and Multiply are the NLA blend
 * modes of the same names and Offset is the NLA's Combine.
 */

#include <algorithm>
#include <cfloat>
#include <cmath>
#include <limits>

#include <fmt/format.h>

#include "MEM_guardedalloc.h"

#include "BLI_array.hh"
#include "BLI_map.hh"
#include "BLI_math_rotation_c.hh"
#include "BLI_set.hh"
#include "BLI_string.hh"
#include "BLI_string_utils.hh"
#include "BLI_vector.hh"

#include "BLT_translation.hh"

#include "BKE_animsys.hh"
#include "BKE_fcurve.hh"

#include "RNA_access.hh"
#include "RNA_path.hh"
#include "RNA_prototypes.hh"

#include "ANIM_action_layers.hh"
#include "ANIM_fcurve.hh"

#include "evaluation_internal.hh"

namespace blender::animrig {

using MixMode = Layer::MixMode;

/* -------------------------------------------------------------------- */
/** \name Which layers play
 * \{ */

static bool action_has_solo_layer(const Action &action)
{
  for (const Layer *layer : action.layers()) {
    if (layer->is_solo() && !layer->is_muted()) {
      return true;
    }
  }
  return false;
}

bool layer_is_evaluated(const Action &action, const Layer &layer)
{
  if (layer.is_muted()) {
    return false;
  }
  return !layer.is_solo() ? !action_has_solo_layer(action) : true;
}

Vector<Layer *> evaluated_layers(Action &action)
{
  const bool any_solo = action_has_solo_layer(action);
  Vector<Layer *> layers;
  for (Layer *layer : action.layers()) {
    if (layer->is_muted() || (any_solo && !layer->is_solo())) {
      continue;
    }
    layers.append(layer);
  }
  return layers;
}

bool action_plays_one_layer(const Action &action)
{
  if (action.layers().size() > 1) {
    return false;
  }
  if (action.layers().is_empty()) {
    return true;
  }
  const Layer &layer = *action.layer(0);
  return !layer.is_muted() && layer.influence > 0.0f;
}

Vector<const FCurve *> fcurves_of_playing_layers(const Action &action,
                                                 const slot_handle_t slot_handle)
{
  Vector<const FCurve *> fcurves;
  const bool any_solo = action_has_solo_layer(action);
  for (const Layer *layer : action.layers()) {
    if (layer->is_muted() || (any_solo && !layer->is_solo()) || layer->influence <= 0.0f ||
        layer->strips().is_empty())
    {
      continue;
    }
    const Channelbag *bag = layer->strip(0)->data<StripKeyframeData>(action).channelbag_for_slot(
        slot_handle);
    if (bag) {
      fcurves.extend(bag->fcurves());
    }
  }
  return fcurves;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Per-channel blend math
 * \{ */

/** How a channel combines in Offset mode; the NLA's `NEC_MIX_*`. */
enum class ChannelMix { Add, Multiply, Quaternion, AxisAngle };

static ChannelMix channel_mix(PointerRNA ptr, PropertyRNA *prop)
{
  const int length = RNA_property_array_check(prop) ? RNA_property_array_length(&ptr, prop) : 1;
  const PropertySubType subtype = RNA_property_subtype(prop);
  if (subtype == PROP_QUATERNION && length == 4) {
    return ChannelMix::Quaternion;
  }
  if (subtype == PROP_AXISANGLE && length == 4) {
    return ChannelMix::AxisAngle;
  }
  if (RNA_property_flag(prop) & PROP_PROPORTIONAL) {
    return ChannelMix::Multiply;
  }
  return ChannelMix::Add;
}

/** The value a channel blends onto when no lower layer animates it; the NLA's defaults. */
static float channel_default(PointerRNA ptr, PropertyRNA *prop, const int index, ChannelMix mix)
{
  if (mix == ChannelMix::Quaternion) {
    return index == 0 ? 1.0f : 0.0f;
  }
  if (mix == ChannelMix::AxisAngle) {
    return 0.0f;
  }
  float value = 0.0f;
  const bool is_array = RNA_property_array_check(prop);
  switch (RNA_property_type(prop)) {
    case PROP_BOOLEAN:
      value = float(is_array ? RNA_property_boolean_get_default_index(&ptr, prop, index) :
                               RNA_property_boolean_get_default(&ptr, prop));
      break;
    case PROP_INT:
      value = float(is_array ? RNA_property_int_get_default_index(&ptr, prop, index) :
                               RNA_property_int_get_default(&ptr, prop));
      break;
    case PROP_FLOAT:
      value = is_array ? RNA_property_float_get_default_index(&ptr, prop, index) :
                         RNA_property_float_get_default(&ptr, prop);
      break;
    case PROP_ENUM:
      value = float(RNA_property_enum_get_default(&ptr, prop));
      break;
    default:
      break;
  }
  if (mix == ChannelMix::Multiply && value == 0.0f) {
    value = 1.0f;
  }
  return value;
}

static float proportional_base(const float base)
{
  return base == 0.0f ? 1.0f : base;
}

/** `lower` blended with the layer's `value` (NLA `nla_blend_value` / `nla_combine_value`). */
static float blend_value(const MixMode mode,
                         const ChannelMix mix,
                         const float base,
                         const float lower,
                         const float value,
                         const float influence)
{
  if (influence == 0.0f) {
    return lower;
  }
  switch (mode) {
    case MixMode::Replace:
      return lower * (1.0f - influence) + value * influence;
    case MixMode::Add:
      return lower + value * influence;
    case MixMode::Subtract:
      return lower - value * influence;
    case MixMode::Multiply:
      return influence * (lower * value) + (1.0f - influence) * lower;
    case MixMode::Offset:
      if (mix == ChannelMix::Multiply) {
        const float ratio = value / proportional_base(base);
        if (ratio <= 0.0f) {
          /* powf has no real result; fall back to the ratio's linear blend. */
          return lower * (1.0f + (ratio - 1.0f) * influence);
        }
        return lower * powf(ratio, influence);
      }
      return lower + (value - base) * influence;
  }
  return lower;
}

/** The layer value that gives `blended` over `lower`; false when none does. */
static bool solve_value(const MixMode mode,
                        const ChannelMix mix,
                        const float base,
                        const float lower,
                        const float blended,
                        const float influence,
                        float &r_value)
{
  if (influence == 0.0f) {
    return false;
  }
  switch (mode) {
    case MixMode::Replace:
      r_value = (blended - lower * (1.0f - influence)) / influence;
      return true;
    case MixMode::Add:
      r_value = (blended - lower) / influence;
      return true;
    case MixMode::Subtract:
      r_value = (lower - blended) / influence;
      return true;
    case MixMode::Multiply:
      if (lower == 0.0f) {
        r_value = 1.0f;
        return blended == 0.0f;
      }
      r_value = (blended - lower) / (influence * lower) + 1.0f;
      return true;
    case MixMode::Offset:
      if (mix == ChannelMix::Multiply) {
        const float b = proportional_base(base);
        if (lower == 0.0f) {
          r_value = b;
          return blended == 0.0f;
        }
        const float ratio = blended / lower;
        if (ratio <= 0.0f) {
          /* The forward blend's linear branch (a non-positive layer ratio, a mirrored scale):
           * `lower * (1 + (r - 1) * influence)`, whose r is non-positive for any such ratio. */
          const float r = 1.0f + (ratio - 1.0f) / influence;
          if (r > 0.0f) {
            return false;
          }
          r_value = b * r;
          return true;
        }
        r_value = b * powf(ratio, 1.0f / influence);
        /* The power branch's candidate can underflow (0.25 at 1% needs 0.25^100), which the
         * forward blend then plays through its linear branch: replayed, and if it misses, the
         * linear branch's own non-positive candidate is tried (about -74 there). */
        /* Relative to the value itself: at 0.00005 an absolute tolerance would accept the wrong
         * branch's 0.0000995. */
        const float replay = blend_value(mode, mix, base, lower, r_value, influence);
        if (fabsf(replay - blended) <= 1e-5f * fabsf(blended)) {
          return true;
        }
        const float r = 1.0f + (ratio - 1.0f) / influence;
        if (r > 0.0f) {
          return false;
        }
        r_value = b * r;
        return fabsf(blend_value(mode, mix, base, lower, r_value, influence) - blended) <=
               1e-5f * fabsf(blended);
      }
      r_value = base + (blended - lower) / influence;
      return true;
  }
  return false;
}

/** The lower value that gives `blended` under the layer's `value`; false when none does. */
static bool solve_lower(const MixMode mode,
                        const ChannelMix mix,
                        const float base,
                        const float value,
                        const float blended,
                        const float influence,
                        float &r_lower)
{
  switch (mode) {
    case MixMode::Replace:
      if (influence >= 1.0f) {
        /* Nothing below shows through: any lower value gives `blended` when the layer does. */
        r_lower = blended;
        return fabsf(value - blended) <= 1e-5f * std::max(1.0f, fabsf(blended));
      }
      r_lower = (blended - value * influence) / (1.0f - influence);
      return true;
    case MixMode::Add:
      r_lower = blended - value * influence;
      return true;
    case MixMode::Subtract:
      r_lower = blended + value * influence;
      return true;
    case MixMode::Multiply: {
      const float factor = 1.0f - influence + influence * value;
      if (factor == 0.0f) {
        return false;
      }
      r_lower = blended / factor;
      return true;
    }
    case MixMode::Offset:
      if (mix == ChannelMix::Multiply) {
        const float ratio = value / proportional_base(base);
        if (ratio <= 0.0f) {
          const float factor = 1.0f + (ratio - 1.0f) * influence;
          if (factor == 0.0f) {
            return false;
          }
          r_lower = blended / factor;
          return true;
        }
        r_lower = blended / powf(ratio, influence);
        return true;
      }
      r_lower = blended - (value - base) * influence;
      return true;
  }
  return false;
}

/* Quaternions in Offset mode: `blended = lower @ value^influence` (NLA `nla_combine_quaternion`). */

static void quat_blend(const float lower[4],
                       const float value[4],
                       const float influence,
                       float r_blended[4])
{
  float l[4], v[4];
  normalize_qt_qt(l, lower);
  normalize_qt_qt(v, value);
  pow_qt_fl_normalized(v, influence);
  mul_qt_qtqt(r_blended, l, v);
}

/** `q` normalized in double precision, a zero quaternion as #normalize_qt makes it. */
static void quat_normalized_d(const float q[4], double r[4])
{
  const double length = std::sqrt(double(q[0]) * q[0] + double(q[1]) * q[1] +
                                  double(q[2]) * q[2] + double(q[3]) * q[3]);
  for (int i = 0; i < 4; i++) {
    /* A zero quaternion (a 50% Replace between q and -q) becomes (0, 1, 0, 0), a half turn about X,
     * as #normalize_qt makes it: the forward blend plays that, not the identity. */
    r[i] = length > 0.0 ? q[i] / length : (i == 1 ? 1.0 : 0.0);
  }
}

/** The largest angle, in radians, by which a solved quaternion may replay away from the wanted
 * rotation: float precision of the stored value, far below any visible difference. The replay
 * runs through the float blend playback uses and the error is measured in double (a float dot
 * product's precision is half a degree), which also checks the forward power's reach. */
static constexpr double QUAT_SOLVE_TOLERANCE = 1e-5;

static bool quat_solve_value(const float lower[4],
                             const float blended[4],
                             const float influence,
                             float r_value[4])
{
  if (influence == 0.0f) {
    return false;
  }
  /* Solved in double precision: near no rotation, a float `w` (0.99999962 for 0.1 degrees) puts
   * its arccosine 8% off, which the power by 1 / influence carries into the stored value. The
   * difference `lower^-1 * blended`, then its power, with the half angle from atan2 (exact near
   * zero), in the forward blend's own domain: the stored value's sign included. */
  double l[4], want[4];
  quat_normalized_d(lower, l);
  quat_normalized_d(blended, want);
  const double inverse[4] = {l[0], -l[1], -l[2], -l[3]};
  const double delta[4] = {
      inverse[0] * want[0] - inverse[1] * want[1] - inverse[2] * want[2] - inverse[3] * want[3],
      inverse[0] * want[1] + inverse[1] * want[0] + inverse[2] * want[3] - inverse[3] * want[2],
      inverse[0] * want[2] + inverse[2] * want[0] + inverse[3] * want[1] - inverse[1] * want[3],
      inverse[0] * want[3] + inverse[3] * want[0] + inverse[1] * want[2] - inverse[2] * want[1]};
  /* A candidate is replayed through that blend (in float, as playback blends; the error measured in
   * double precision): a rotation past the layer's
   * reach (a full turn times its influence, so 0.18 degrees at 0.05%) wraps and plays another
   * one, which no key gives. Both signs are tried, and one that replays the components
   * themselves wins over one that replays only the rotation (-q): an NLA blend of the Action,
   * or a layer above, reads the components. */
  float candidates[2][4];
  double errors[2][2]; /* [sign][signed match, rotation match] */
  for (const int s : {0, 1}) {
    const double sign = s == 0 ? 1.0 : -1.0;
    const double axis = std::sqrt(delta[1] * delta[1] + delta[2] * delta[2] + delta[3] * delta[3]);
    const double half = std::atan2(axis, sign * delta[0]) / double(influence);
    const double scale = axis > 0.0 ? sign * std::sin(half) / axis : 0.0;
    candidates[s][0] = float(std::cos(half));
    for (int i = 1; i < 4; i++) {
      candidates[s][i] = float(delta[i] * scale);
    }
    /* Replayed as playback plays it (#quat_blend, in float: a tiny rotation whose normalized
     * scalar rounds to 1 plays none) and measured against the wanted rotation in double. */
    float played[4];
    quat_blend(lower, candidates[s], influence, played);
    double replay[4];
    quat_normalized_d(played, replay);
    const double dot = replay[0] * want[0] + replay[1] * want[1] + replay[2] * want[2] +
                       replay[3] * want[3];
    errors[s][0] = dot > 0.0 ? 2.0 * std::acos(std::min(1.0, dot)) :
                               std::numeric_limits<double>::infinity();
    errors[s][1] = 2.0 * std::acos(std::min(1.0, std::fabs(dot)));
  }
  for (const int kind : {0, 1}) {
    for (const int s : {0, 1}) {
      if (errors[s][kind] <= QUAT_SOLVE_TOLERANCE) {
        copy_qt_qt(r_value, candidates[s]);
        return true;
      }
    }
  }
  return false;
}

static void quat_solve_lower(const float value[4],
                             const float blended[4],
                             const float influence,
                             float r_lower[4])
{
  float v[4], b[4];
  normalize_qt_qt(v, value);
  normalize_qt_qt(b, blended);
  pow_qt_fl_normalized(v, influence);
  invert_qt_normalized(v);
  mul_qt_qtqt(r_lower, b, v);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Blending evaluation results
 * \{ */

static bool lookup_value(const EvaluationResult &result,
                         const ParsedRNAPathRef rna_path,
                         const int index,
                         float &r_value)
{
  const AnimatedProperty *prop = result.lookup_ptr(PropIdentifier(rna_path, index));
  if (prop == nullptr) {
    return false;
  }
  r_value = prop->value;
  return true;
}

static void store_value(EvaluationResult &result,
                        const ParsedRNAPathRef rna_path,
                        const int index,
                        const float value,
                        const PathResolvedRNA &prop_rna)
{
  if (AnimatedProperty *existing = result.lookup_ptr(PropIdentifier(rna_path, index))) {
    existing->value = value;
    return;
  }
  PathResolvedRNA element = prop_rna;
  /* A scalar property keeps its -1 index (the RNA getters and setters branch on it: an array
   * index on a scalar asserts); only an array's element takes the curve's index. */
  element.prop_index = RNA_property_array_check(prop_rna.prop) ? index : -1;
  result.store(rna_path, index, value, element);
}

void blend_layer_result(EvaluationResult &lower,
                        const EvaluationResult &layer_result,
                        const Layer &layer)
{
  const MixMode mode = layer.mix_mode();
  const float influence = layer.influence;
  Set<ParsedRNAPathRef> quaternions_done;

  for (const auto &item : layer_result.items()) {
    const PropIdentifier &ident = item.key;
    const AnimatedProperty &anim_prop = item.value;
    const PathResolvedRNA &rna = anim_prop.prop_rna;
    const ChannelMix mix = channel_mix(rna.ptr, rna.prop);

    if (mode == MixMode::Offset && mix == ChannelMix::Quaternion) {
      /* The four elements combine as one rotation. */
      if (!quaternions_done.add(ident.rna_path)) {
        continue;
      }
      float value[4] = {1.0f, 0.0f, 0.0f, 0.0f}, below[4] = {1.0f, 0.0f, 0.0f, 0.0f};
      for (int i = 0; i < 4; i++) {
        lookup_value(layer_result, ident.rna_path, i, value[i]);
        lookup_value(lower, ident.rna_path, i, below[i]);
      }
      float blended[4];
      quat_blend(below, value, influence, blended);
      for (int i = 0; i < 4; i++) {
        store_value(lower, ident.rna_path, i, blended[i], rna);
      }
      continue;
    }

    const float base = channel_default(rna.ptr, rna.prop, ident.array_index, mix);
    float below = base;
    lookup_value(lower, ident.rna_path, ident.array_index, below);
    store_value(lower,
                ident.rna_path,
                ident.array_index,
                blend_value(mode, mix, base, below, anim_prop.value, influence),
                rna);
  }
}

namespace internal {

EvaluationResult evaluate_layer_stack(PointerRNA &animated_id_ptr,
                                      Action &action,
                                      const Span<Layer *> layers,
                                      const slot_handle_t slot_handle,
                                      const AnimationEvalContext &anim_eval_context)
{
  EvaluationResult result;
  for (Layer *layer : layers) {
    if (layer->influence <= 0.0f) {
      /* Don't bother evaluating layers without influence. */
      continue;
    }
    EvaluationResult layer_result = evaluate_layer(
        animated_id_ptr, action, *layer, slot_handle, anim_eval_context);
    if (!layer_result) {
      continue;
    }
    if (!result && layer == action.layer(0)) {
      /* The Action's bottom layer is taken as-is, its influence and mix mode aside (upstream's
       * rule). Any other layer blends over what is below it, or over the channel defaults when
       * nothing below plays: a muted or empty bottom layer never makes the next one's influence
       * and mix mode moot. */
      result = std::move(layer_result);
      continue;
    }
    blend_layer_result(result, layer_result, *layer);
  }
  return result;
}

}  // namespace internal

/** \} */

/* -------------------------------------------------------------------- */
/** \name Solving for one layer's values
 * \{ */

namespace {

/** The property one keyed or merged channel set belongs to. */
struct LayerProperty {
  PointerRNA ptr;
  PropertyRNA *prop = nullptr;
  ParsedRNAPath<> path;
  ChannelMix mix = ChannelMix::Add;
  Vector<float, 4> base;

  int size() const
  {
    return int(base.size());
  }
};

}  // namespace

static std::optional<LayerProperty> layer_property(PointerRNA &animated_id_ptr,
                                                   const StringRefNull rna_path,
                                                   const int size)
{
  LayerProperty property;
  if (!RNA_path_resolve_property(&animated_id_ptr, rna_path.c_str(), &property.ptr, &property.prop))
  {
    return std::nullopt;
  }
  std::optional<ParsedRNAPath<>> parsed = ParsedRNAPath<>::from_string(rna_path);
  if (!parsed) {
    return std::nullopt;
  }
  property.path = std::move(*parsed);
  property.mix = channel_mix(property.ptr, property.prop);
  for (int i = 0; i < size; i++) {
    property.base.append(channel_default(property.ptr, property.prop, i, property.mix));
  }
  return property;
}

/**
 * Turn the stack's wanted result into what the layers below `layers[key_index]` must hand up and
 * then into the key layer's own values. `results[i]` is `layers[i]`'s own evaluation result.
 * `values` holds the wanted result on entry and the key layer's values on return.
 */
static void solve_key_layer_values(Action &action,
                                   const Span<Layer *> layers,
                                   const Span<EvaluationResult> results,
                                   const int key_index,
                                   const LayerProperty &property,
                                   const EvaluationResult &below,
                                   MutableSpan<float> values,
                                   bool *r_unsolved = nullptr,
                                   MutableSpan<bool> r_unsolved_elements = {})
{
  /* A value no key in the layer can give (Multiply over 0, a signed scale's sign flip): the
   * posed value is kept, and a caller that must be exact (a merge) is told, element by element
   * (-1: every element, a quaternion solved as one). */
  const auto unsolved = [&](const int element) {
    if (r_unsolved) {
      *r_unsolved = true;
    }
    for (const int i : r_unsolved_elements.index_range()) {
      if (element < 0 || i == element) {
        r_unsolved_elements[i] = true;
      }
    }
  };
  const int size = property.size();
  /* Only the Action's bottom layer is taken as-is (#internal::evaluate_layer_stack). */
  const auto is_bottom_layer = [&](const int layer_index) {
    return layers[layer_index] == action.layer(0);
  };

  /* Through the layers above the key layer, top first. */
  for (int j = int(layers.size()) - 1; j > key_index; j--) {
    const Layer &layer = *layers[j];
    if (layer.influence <= 0.0f || !results[j]) {
      continue;
    }
    if (is_bottom_layer(j)) {
      /* Taken as-is: nothing under it shows through. */
      return;
    }
    const MixMode mode = layer.mix_mode();
    if (mode == MixMode::Offset && property.mix == ChannelMix::Quaternion) {
      float value[4] = {1.0f, 0.0f, 0.0f, 0.0f};
      bool animated = false;
      for (int i = 0; i < 4; i++) {
        animated |= lookup_value(results[j], property.path, i, value[i]);
      }
      if (animated && size == 4) {
        float lower[4];
        quat_solve_lower(value, values.data(), layer.influence, lower);
        values.copy_from(Span<float>(lower, 4));
      }
      continue;
    }
    for (int i = 0; i < size; i++) {
      float value;
      if (!lookup_value(results[j], property.path, i, value)) {
        continue;
      }
      float lower;
      if (solve_lower(mode, property.mix, property.base[i], value, values[i], layer.influence, lower))
      {
        values[i] = lower;
      }
      else {
        unsolved(i);
      }
    }
  }

  /* The key layer's own blend over the layers below it. */
  const Layer &key_layer = *layers[key_index];
  if (key_layer.influence <= 0.0f || is_bottom_layer(key_index)) {
    return;
  }
  const MixMode mode = key_layer.mix_mode();
  if (mode == MixMode::Offset && property.mix == ChannelMix::Quaternion && size == 4) {
    float lower[4] = {1.0f, 0.0f, 0.0f, 0.0f}, value[4];
    for (int i = 0; i < 4; i++) {
      lookup_value(below, property.path, i, lower[i]);
    }
    if (quat_solve_value(lower, values.data(), key_layer.influence, value)) {
      values.copy_from(Span<float>(value, 4));
    }
    else {
      unsolved(-1);
    }
    return;
  }
  for (int i = 0; i < size; i++) {
    float lower = property.base[i];
    lookup_value(below, property.path, i, lower);
    float value;
    if (solve_value(
            mode, property.mix, property.base[i], lower, values[i], key_layer.influence, value))
    {
      values[i] = value;
    }
    else {
      unsolved(i);
    }
  }
}

/** Steps a candidate may move from the solved value: the float inverse of a blend lands within
 * a few steps of the value its forward blend replays exactly. */
static constexpr int REPLAY_NEIGHBOURS = 4;

/** What a curve keeping whole numbers plays for a stored `value` (fcurve.cc: `floorf(v + 0.5f)`,
 * itself rounded to float, so 8388609 + 0.5 plays 8388610). */
static float curve_rounded(const float value)
{
  return floorf(value + 0.5f);
}

/**
 * Set `value` to the first candidate `replays` accepts and return true, or leave it and return
 * false: a curve keeping whole numbers tries the value rounded as it evaluates it, then the whole
 * numbers below and above, each replayed as the curve plays it and stored only if it plays itself;
 * a curve holding fractions tries the value, then `existing` (the destination's own value there,
 * which can lie further than a few steps), then its float neighbours, nearest first.
 */
template<typename ReplayFn>
static bool exact_replay_candidate(float &value,
                                   const bool rounds,
                                   const ReplayFn &replays,
                                   const std::optional<float> existing = std::nullopt)
{
  if (!std::isfinite(value)) {
    return false;
  }
  if (rounds) {
    for (const float candidate : {curve_rounded(value), floorf(value), ceilf(value)}) {
      if (curve_rounded(candidate) == candidate && replays(candidate)) {
        value = candidate;
        return true;
      }
    }
    return false;
  }
  if (replays(value)) {
    return true;
  }
  if (existing && std::isfinite(*existing) && replays(*existing)) {
    value = *existing;
    return true;
  }
  float up = value, down = value;
  for (int step = 0; step < REPLAY_NEIGHBOURS; step++) {
    up = nextafterf(up, std::numeric_limits<float>::infinity());
    down = nextafterf(down, -std::numeric_limits<float>::infinity());
    for (const float candidate : {up, down}) {
      if (replays(candidate)) {
        value = candidate;
        return true;
      }
    }
  }
  return false;
}

Vector<float> layer_keying_values(PointerRNA &animated_id_ptr,
                                  Action &action,
                                  Layer &key_layer,
                                  const slot_handle_t slot_handle,
                                  const float frame,
                                  const StringRefNull rna_path,
                                  PropertyRNA *prop,
                                  const Span<float> desired,
                                  bool *r_unsolved,
                                  MutableSpan<bool> r_unsolved_elements,
                                  const bool new_curve_rounds)
{
  Vector<float> values(desired);
  if (key_layer.influence <= 0.0f) {
    /* Plays nothing of its keys: the layers above are not inverted for it either. */
    return values;
  }
  const Vector<Layer *> layers = evaluated_layers(action);
  const int key_index = int(layers.first_index_of_try(&key_layer));
  /* Only the Action's bottom layer plays its values as they are; any other layer, even the only
   * one playing (a muted bottom below it), blends over the channel defaults. */
  if (key_index < 0 || (layers.size() == 1 && &key_layer == action.layer(0))) {
    return values;
  }
  const std::optional<LayerProperty> property = layer_property(
      animated_id_ptr, rna_path, int(desired.size()));
  if (!property) {
    return values;
  }

  const AnimationEvalContext context = BKE_animsys_eval_context_construct(nullptr, frame);
  Array<EvaluationResult> results(layers.size());
  for (const int i : layers.index_range()) {
    results[i] = internal::evaluate_layer(
        animated_id_ptr, action, *layers[i], slot_handle, context);
  }
  const EvaluationResult below = internal::evaluate_layer_stack(
      animated_id_ptr, action, layers.as_span().take_front(key_index), slot_handle, context);
  solve_key_layer_values(
      action, layers, results, key_index, *property, below, values, r_unsolved, r_unsolved_elements);
  /* A discrete element (an integer, boolean or enum property's, or any element whose curve keeps
   * whole numbers) is replayed through the key layer's blend over the layers below and each playing
   * layer above, as the stack composes it, and kept only if it gives the wanted raw value exactly:
   * a curve keeping whole numbers is tried with its rounding (a neutral re-key at 10% recovers
   * 1.0000038 and 1 gives 10.1 again; 100000.5 under a x2 layer would play 200002 for 200001, so it
   * is no solution), a whole number the inverse returned included (a full Replace above playing
   * 200002 passes the inverse's tolerance for 200001 and is no solution either). A curve that holds
   * fractions is tried with the solved value and its float neighbours (the inverse can land one
   * float step from the value that replays). A curve the caller makes rounds as `new_curve_rounds`
   * says. */
  const Channelbag *bag = key_layer.strips().is_empty() ?
                              nullptr :
                              key_layer.strip(0)->data<StripKeyframeData>(action).channelbag_for_slot(
                                  slot_handle);
  const auto is_bottom = [&](const Layer &layer) { return &layer == action.layer(0); };
  const bool discrete = prop != nullptr &&
                        ELEM(RNA_property_type(prop), PROP_BOOLEAN, PROP_INT, PROP_ENUM);
  for (const int i : values.index_range()) {
    if (property->mix == ChannelMix::Quaternion) {
      break;
    }
    const FCurve *fcurve = bag ? bag->fcurve_find({rna_path, i}) : nullptr;
    const bool rounds = fcurve ? (fcurve->flag & FCURVE_INT_VALUES) != 0 :
                                 (new_curve_rounds && discrete);
    if (!rounds && !discrete) {
      continue;
    }
    const auto replay = [&](const float candidate) {
      float level = candidate;
      if (!is_bottom(key_layer)) {
        float lower = property->base[i];
        lookup_value(below, property->path, i, lower);
        level = blend_value(key_layer.mix_mode(),
                            property->mix,
                            property->base[i],
                            lower,
                            candidate,
                            key_layer.influence);
      }
      for (int j = key_index + 1; j < int(layers.size()); j++) {
        const Layer &above = *layers[j];
        float value;
        if (above.influence <= 0.0f || !results[j] ||
            !lookup_value(results[j], property->path, i, value))
        {
          continue;
        }
        level = is_bottom(above) ? value :
                                   blend_value(above.mix_mode(),
                                               property->mix,
                                               property->base[i],
                                               level,
                                               value,
                                               above.influence);
      }
      return level == desired[i];
    };
    if (exact_replay_candidate(values[i], rounds, replay)) {
      continue;
    }
    if (r_unsolved) {
      *r_unsolved = true;
    }
    if (i < r_unsolved_elements.size()) {
      r_unsolved_elements[i] = true;
    }
  }
  return values;
}

/** The layers that contribute to playback: evaluated, and with an influence above 0 (the stack
 * skips a layer at 0, #internal::evaluate_layer_stack). */
static Vector<Layer *> contributing_layers(Action &action)
{
  Vector<Layer *> layers = evaluated_layers(action);
  layers.remove_if([](const Layer *layer) { return layer->influence <= 0.0f; });
  return layers;
}

Layer *layer_anchor_for_keying(Action &action, Layer &key_layer)
{
  const Vector<Layer *> layers = contributing_layers(action);
  if (layers.is_empty() || layers.first() == &key_layer || !layers.contains(&key_layer)) {
    return nullptr;
  }
  return layers.first();
}

Layer *layer_keying_anchor(Action &action,
                           Layer &key_layer,
                           const slot_handle_t slot_handle,
                           const StringRefNull rna_path,
                           const int index)
{
  Layer *anchor = layer_anchor_for_keying(action, key_layer);
  /* The requested element itself is looked up, so an array of any length (a custom property's
   * included) anchors every element, and a large index costs one lookup per layer. */
  if (anchor == nullptr || index < 0 ||
      layer_animated_below(action, key_layer, slot_handle, rna_path, index))
  {
    return nullptr;
  }
  /* Hidden: the key layer, or one above it, is a full-strength Replace layer whose curve plays the
   * element at every frame, so nothing below ever shows. An anchor there would only add a key
   * the bottom layer never owned (seen once that layer is muted). */
  bool above = false;
  for (Layer *layer : contributing_layers(action)) {
    above |= layer == &key_layer;
    if (!above || layer->mix_mode() != Layer::MixMode::Replace || layer->influence < 1.0f) {
      continue;
    }
    for (Strip *strip : layer->strips()) {
      const Channelbag *bag = strip->data<StripKeyframeData>(action).channelbag_for_slot(
          slot_handle);
      const FCurve *fcurve = bag ? bag->fcurve_find({rna_path, index}) : nullptr;
      if (fcurve != nullptr && !(fcurve->flag & FCURVE_MUTED) && !BKE_fcurve_is_empty(fcurve)) {
        return nullptr;
      }
    }
  }
  /* A curve the person muted in the anchor layer is theirs: the anchor key would overwrite its
   * keys and, muted, still not play. No anchor then (the element blends onto its default). */
  for (Strip *strip : anchor->strips()) {
    const Channelbag *bag = strip->data<StripKeyframeData>(action).channelbag_for_slot(
        slot_handle);
    const FCurve *fcurve = bag ? bag->fcurve_find({rna_path, index}) : nullptr;
    if (fcurve != nullptr && (fcurve->flag & FCURVE_MUTED)) {
      return nullptr;
    }
  }
  return anchor;
}

void layer_name_ensure_unique(Action &action, Layer &layer)
{
  BLI_uniquename_cb(
      [&](const StringRefNull name) {
        for (const Layer *other : action.layers()) {
          if (other != &layer && name == other->name) {
            return true;
          }
        }
        return false;
      },
      DATA_("Layer"),
      '.',
      layer.name,
      sizeof(layer.name));
}

bool layer_animated_below(Action &action,
                          const Layer &key_layer,
                          const slot_handle_t slot_handle,
                          const StringRefNull rna_path,
                          const int index)
{
  /* Only a curve that plays supplies the element: on a contributing layer, not muted, not empty
   * (as #evaluate_layer reads curves). */
  for (Layer *layer : contributing_layers(action)) {
    if (layer == &key_layer) {
      break;
    }
    for (Strip *strip : layer->strips()) {
      const Channelbag *bag = strip->data<StripKeyframeData>(action).channelbag_for_slot(
          slot_handle);
      const FCurve *fcurve = bag ? bag->fcurve_find({rna_path, index}) : nullptr;
      if (fcurve != nullptr && !(fcurve->flag & FCURVE_MUTED) && !BKE_fcurve_is_empty(fcurve)) {
        return true;
      }
    }
  }
  return false;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Merge down
 * \{ */

namespace {

/** One channel of the upper layer being merged, with its samples. */
struct MergedChannel {
  std::string rna_path;
  int array_index = 0;
  std::string group;
  /** Whether the upper layer animates this element (quaternions in Offset mode write all four). */
  bool written = false;
  PropertyType prop_type = PROP_FLOAT;
  PropertySubType prop_subtype = PROP_NONE;
  /** Whether the destination curve keeps whole numbers (#destination_rounds). */
  bool rounds = false;
  Vector<float2> samples;
};

}  // namespace

/** Maximum samples per channel a merge writes (100 minutes at 24 fps, every frame). */
static constexpr int64_t MERGE_MAX_SAMPLES = 144000;

/**
 * The frames from `start` to `end` inclusive, `step` apart, `end` sampled unless the grid's last
 * frame is within 1e-4 of it: how many, without making them. In doubles, one operation per
 * statement (no contracted multiply-add), so the agent's pre-check (anim_layer_rules.sample_count)
 * counts the same. Past #MERGE_MAX_SAMPLES intervals it answers #MERGE_MAX_SAMPLES + 1.
 */
static int64_t sample_count(const LayerMergeSettings &settings)
{
  const double start = settings.frame_start;
  const double end = settings.frame_end;
  const double step = settings.step;
  const double intervals = (end - start) / step;
  if (!(intervals <= double(MERGE_MAX_SAMPLES))) {
    return MERGE_MAX_SAMPLES + 1;
  }
  const int64_t count = int64_t(std::floor(intervals + 1e-4));
  const double offset = double(count) * step;
  const double last = start + offset;
  return count + 1 + (last < end - 1e-4 ? 1 : 0);
}

/** The frames #sample_count counts. */
static Vector<float> sample_frames(const LayerMergeSettings &settings)
{
  Vector<float> frames;
  const int64_t total = sample_count(settings);
  const double start = settings.frame_start;
  const double step = settings.step;
  for (int64_t i = 0; i < total; i++) {
    const double offset = double(i) * step;
    const double frame = start + offset;
    frames.append(float(std::min(frame, double(settings.frame_end))));
  }
  return frames;
}

/**
 * The stack's result from each layer's own result, already evaluated, blended as
 * #internal::evaluate_layer_stack blends them: a merge samples every layer once per frame and
 * reuses the results for the stack below the lower layer and for the whole stack.
 */
static EvaluationResult stack_result(const Layer *bottom,
                                     const Span<Layer *> layers,
                                     const Span<EvaluationResult> results)
{
  EvaluationResult result;
  for (const int i : layers.index_range()) {
    if (layers[i]->influence <= 0.0f || !results[i]) {
      continue;
    }
    if (!result && layers[i] == bottom) {   /* As #internal::evaluate_layer_stack. */
      result = results[i];
      continue;
    }
    blend_layer_result(result, results[i], *layers[i]);
  }
  return result;
}

/** The value RNA receives for `value` (anim_sys.cc `BKE_animsys_write_to_rna_path`): a boolean
 * is true above `1 - FLT_EPSILON`, an integer truncates and clamps to the property's hard range,
 * an enum truncates; a float is itself. */
static float rna_written_value(PointerRNA &prop_ptr, PropertyRNA *prop, const float value)
{
  switch (RNA_property_type(prop)) {
    case PROP_BOOLEAN:
      return value > (1.0f - FLT_EPSILON) ? 1.0f : 0.0f;
    case PROP_INT: {
      /* A value past the integer range (two curves can compose to one before an NLA blend brings
       * it back) is no integer RNA could receive: returned as it is, so it matches none. */
      if (!(value > -2147483648.0f && value < 2147483648.0f)) {
        return value;
      }
      int clamped = int(value);
      RNA_property_int_clamp(&prop_ptr, prop, &clamped);
      return float(clamped);
    }
    case PROP_ENUM:
      if (!(value > -2147483648.0f && value < 2147483648.0f)) {
        return value;
      }
      return float(int(value));
    default:
      return value;
  }
}

/** Whether the curve a merge writes `path[index]` into keeps whole numbers: an F-Curve flagged
 * FCURVE_INT_VALUES rounds what it evaluates (the flags Blender gives an integer, boolean or enum
 * property's curve), one without the flag (a script's curve) holds a fraction as it is. The
 * existing curve in `bag` decides, or else the one a merge would make for a property of `type`. */
static bool destination_rounds(const Channelbag *bag,
                               const StringRefNull path,
                               const int index,
                               const PropertyType type)
{
  if (bag != nullptr) {
    if (const FCurve *fcurve = bag->fcurve_find({path, index})) {
      return (fcurve->flag & FCURVE_INT_VALUES) != 0;
    }
  }
  return (fcurve_flags_for_property_type(type) & FCURVE_INT_VALUES) != 0;
}

Vector<float> layer_stack_values(PointerRNA &animated_id_ptr,
                                 Action &action,
                                 const slot_handle_t slot_handle,
                                 const float frame,
                                 const StringRefNull rna_path,
                                 const int size,
                                 MutableSpan<bool> r_animated)
{
  Vector<float> values(size, 0.0f);
  const Vector<Layer *> layers = evaluated_layers(action);
  const std::optional<ParsedRNAPath<>> path = ParsedRNAPath<>::from_string(rna_path);
  if (layers.is_empty() || !path) {
    return values;
  }
  const AnimationEvalContext context = BKE_animsys_eval_context_construct(nullptr, frame);
  const EvaluationResult played = internal::evaluate_layer_stack(
      animated_id_ptr, action, layers, slot_handle, context);
  for (const int i : values.index_range()) {
    const bool found = lookup_value(played, *path, i, values[i]);
    if (i < r_animated.size()) {
      r_animated[i] = found;
    }
  }
  return values;
}

void layer_keying_targets(PointerRNA &animated_id_ptr,
                          Action &action,
                          const slot_handle_t slot_handle,
                          const float frame,
                          const StringRefNull rna_path,
                          PointerRNA &prop_ptr,
                          PropertyRNA *prop,
                          MutableSpan<float> values,
                          NlaKeyframingContext *nla_context,
                          const AnimationEvalContext *anim_eval_context,
                          const Span<float> posed)
{
  const PropertyType type = RNA_property_type(prop);
  if (!ELEM(type, PROP_BOOLEAN, PROP_INT, PROP_ENUM)) {
    return;
  }
  const Vector<Layer *> layers = evaluated_layers(action);
  const std::optional<ParsedRNAPath<>> path = ParsedRNAPath<>::from_string(rna_path);
  if (layers.is_empty() || !path) {
    return;
  }
  const AnimationEvalContext context = BKE_animsys_eval_context_construct(nullptr, frame);
  const EvaluationResult played = internal::evaluate_layer_stack(
      animated_id_ptr, action, layers, slot_handle, context);
  const int count = int(values.size());
  Vector<float> raw(count, 0.0f);
  Vector<bool> animated(count, false);
  bool any_animated = false;
  for (int i = 0; i < count; i++) {
    animated[i] = lookup_value(played, *path, i, raw[i]);
    any_animated |= animated[i];
  }
  if (!any_animated) {
    return;
  }
  const bool nla_remapped = !BKE_animsys_nla_remap_is_identity(nla_context);
  Vector<float> displayed = raw;
  if (nla_remapped) {
    if (anim_eval_context == nullptr || int(posed.size()) != count) {
      return;
    }
    if (!BKE_animsys_nla_eval_keyframe_values(
            nla_context, &prop_ptr, prop, raw, animated, anim_eval_context, displayed))
    {
      return;
    }
  }
  const Span<float> target_shown = nla_remapped ? posed : Span<float>(values);
  for (int i = 0; i < count; i++) {
    if (animated[i] && rna_written_value(prop_ptr, prop, displayed[i]) == target_shown[i]) {
      values[i] = raw[i];
    }
  }
}

/**
 * Whether the lower layer, keyed with `solved`, plays `wanted` again: its curves evaluated as an
 * F-Curve evaluates them (whole numbers rounded for integer, boolean and enum properties) and
 * blended over `below` as the stack blends it. A solve can succeed and still not replay: a
 * quaternion past the layer's reach (a full turn times its influence) wraps, a rounded value
 * blends to another.
 */
static bool merge_sample_replays(const Layer &lower,
                                 const bool lower_is_bottom,
                                 const LayerProperty &property,
                                 const EvaluationResult &below,
                                 const Span<float> solved,
                                 const Span<float> wanted,
                                 const Span<bool> animated,
                                 const Span<bool> rounds)
{
  const int size = property.size();
  Vector<float, 4> value(solved);
  const PropertyType type = RNA_property_type(property.prop);
  for (const int i : value.index_range()) {
    if (rounds[i]) {
      value[i] = curve_rounded(value[i]); /* As the destination curve evaluates it. */
    }
  }
  Vector<float, 4> played(value);
  const MixMode mode = lower.mix_mode();
  if (lower_is_bottom) {
    /* Taken whole. */
  }
  else if (mode == MixMode::Offset && property.mix == ChannelMix::Quaternion && size == 4) {
    float l[4] = {1.0f, 0.0f, 0.0f, 0.0f}, out[4];
    for (int i = 0; i < 4; i++) {
      lookup_value(below, property.path, i, l[i]);
    }
    quat_blend(l, value.data(), lower.influence, out);
    played = Vector<float, 4>(Span<float>(out, 4));
  }
  else {
    for (int i = 0; i < size; i++) {
      float l = property.base[i];
      lookup_value(below, property.path, i, l);
      played[i] = blend_value(mode, property.mix, property.base[i], l, value[i], lower.influence);
    }
  }
  /* Every element as it is, a quaternion's too (q and -q are one rotation, not one output): a
   * layer above, or an NLA blend of this Action (a strip playing it, the Action's own blend),
   * consumes the components before RNA receives them. */
  for (int i = 0; i < size; i++) {
    if (!animated[i]) {
      continue;
    }
    if (rounds[i] || ELEM(type, PROP_BOOLEAN, PROP_INT, PROP_ENUM)) {
      /* The raw value, exactly: a layer above, or an NLA blend of this Action, consumes it before
       * RNA rounds it (4096.25 rounded to 4096 under a 0.75 above would truncate to 4096; any gap,
       * however small next to the value, can cross an integer there). */
      if (played[i] != wanted[i]) {
        return false;
      }
    }
    else if (!(fabsf(played[i] - wanted[i]) <= 1e-4f * std::max(1.0f, fabsf(wanted[i])))) {
      return false;
    }
  }
  return true;
}

/** Replace the keys of `fcurve` inside the merge range with `samples` (sorted, all inside the
 * range) in one pass: the keys before and after the range stay, and each sample is a new key as
 * #insert_vert_fcurve makes one (its interpolation follows a neighbouring key's). One array is
 * built rather than a key deleted or inserted at a time, which reallocates the array per key. */
static void write_merged_keys(FCurve &fcurve,
                              const Span<float2> samples,
                              const LayerMergeSettings &settings,
                              const KeyframeSettings &key_settings)
{
  Vector<BezTriple> before;
  Vector<BezTriple> after;
  for (const int k : IndexRange(fcurve.totvert)) {
    const BezTriple &bezt = fcurve.bezt[k];
    if (bezt.vec[1][0] < settings.frame_start - 1e-4f) {
      before.append(bezt);
    }
    else if (bezt.vec[1][0] > settings.frame_end + 1e-4f) {
      after.append(bezt);
    }
  }
  const int64_t total = before.size() + samples.size() + after.size();
  BezTriple *bezts = MEM_new_array_zeroed<BezTriple>(size_t(total), "merged keys");
  std::copy(before.begin(), before.end(), bezts);
  const bool neighbour = total > 2 && (!before.is_empty() || !after.is_empty());
  eBezTriple_Interpolation ipo = BEZT_IPO_BEZ;
  if (!before.is_empty()) {
    ipo = before.last().ipo;
  }
  else if (!after.is_empty()) {
    ipo = after.first().ipo;
  }
  for (const int64_t i : samples.index_range()) {
    BezTriple &bezt = bezts[before.size() + i];
    initialize_bezt(&bezt, samples[i], key_settings, eFCurve_Flags(fcurve.flag));
    if (neighbour) {
      bezt.ipo = ipo;
    }
  }
  std::copy(after.begin(), after.end(), bezts + before.size() + samples.size());
  MEM_SAFE_DELETE(fcurve.bezt);
  fcurve.bezt = bezts;
  fcurve.totvert = int(total);
  if (!samples.is_empty()) {
    BKE_fcurve_active_keyframe_set(&fcurve, &fcurve.bezt[before.size() + samples.size() - 1]);
  }
}

LayerMergeResult layer_merge_down(Main &bmain,
                                  Action &action,
                                  Layer &upper,
                                  const LayerMergeSettings &settings)
{
  LayerMergeResult result;
  const int64_t upper_index = action.layer_index(upper);
  if (upper_index < 0) {
    result.error = RPT_("The layer is not in this Action");
    return result;
  }
  if (upper_index == 0) {
    result.error = RPT_("The bottom layer has no layer below it to merge into");
    return result;
  }
  if (!(settings.step > 0.0f) || !(settings.frame_end >= settings.frame_start)) {
    result.error = RPT_("The frame range runs from its start to its end, with a step above zero");
    return result;
  }
  if (sample_count(settings) > MERGE_MAX_SAMPLES) {
    result.error = RPT_(
        "The frame range has too many samples; use a larger step or a shorter range");
    return result;
  }
  if (upper.influence <= 0.0f) {
    result.error = RPT_(
        "This layer has no influence, so merging it would only delete its keys: raise its "
        "influence first, or remove it");
    return result;
  }
  Layer &lower = *action.layer(upper_index - 1);
  if (lower.influence <= 0.0f) {
    result.error = RPT_("The layer below has no influence, so nothing merged into it would play");
    return result;
  }

  /* The upper layer's channelbags, and an animated ID for each slot (to resolve its channels). */
  Vector<std::pair<Channelbag *, ID *>> bags;
  if (!upper.strips().is_empty()) {
    StripKeyframeData &upper_data = upper.strip(0)->data<StripKeyframeData>(action);
    for (Channelbag *bag : upper_data.channelbags()) {
      if (std::none_of(bag->fcurves().begin(), bag->fcurves().end(), [](const FCurve *f) {
            return !BKE_fcurve_is_empty(f);
          }))
      {
        continue; /* Nothing in it plays: it writes nothing and its slot is left alone. */
      }
      Slot *slot = action.slot_for_handle(bag->slot_handle);
      const Span<ID *> users = slot ? slot->users(bmain) : Span<ID *>();
      if (users.is_empty()) {
        result.error = fmt::format(
            fmt::runtime(RPT_("Slot \"{slot}\" has no user to merge its channels on")),
            fmt::arg("slot",
                     slot ? std::string(slot->identifier_without_prefix()) : std::string("?")));
        return result;
      }
      bags.append({bag, users[0]});
    }
  }

  /* A curve baked to samples (Graph Editor: Keys to Samples) has no keyframe array to replace
   * keys in. The lower layer's channelbag of any slot the merge writes must hold none: the whole
   * bag, so no component footprint (quaternions of any RNA subtype, Merge All's carried
   * channels) can reach one. Refused before anything changes. */
  if (!lower.strips().is_empty()) {
    StripKeyframeData &lower_data = lower.strip(0)->data<StripKeyframeData>(action);
    for (const auto &[bag, id] : bags) {
      const Channelbag *lower_bag = lower_data.channelbag_for_slot(bag->slot_handle);
      const Span<const FCurve *> lower_fcurves = lower_bag ? lower_bag->fcurves() :
                                                             Span<const FCurve *>();
      for (const FCurve *lower_fcurve : lower_fcurves) {
        if (lower_fcurve->fpt != nullptr) {
          result.error = fmt::format(
              fmt::runtime(RPT_(
                  "\"{path}\" in the layer below is baked to samples; convert it to keys first")),
              fmt::arg("path", lower_fcurve->rna_path()));
          return result;
        }
      }
    }
  }

  /* Layers below the lower one keep their mute; solo is ignored while merging. */
  Vector<Layer *> stack;
  for (const int64_t i : IndexRange(upper_index - 1)) {
    if (!action.layer(i)->is_muted()) {
      stack.append(action.layer(i));
    }
  }
  const int64_t below_count = stack.size();
  stack.append(&lower);
  stack.append(&upper);

  /* Every slot is sampled and checked before anything is written: a refusal (a path that does
   * not resolve, a value the lower layer cannot hold, a destination curve muted or protected)
   * leaves the Action as it was, never one slot merged and the next refused. */
  struct SlotMerge {
    slot_handle_t slot_handle;
    Map<std::string, Vector<MergedChannel>> channels;
  };
  Vector<SlotMerge> merges;
  const Vector<float> frames = sample_frames(settings);
  for (const auto &[bag, id] : bags) {
    PointerRNA id_ptr = RNA_id_pointer_create(id);
    const slot_handle_t slot_handle = bag->slot_handle;
    merges.append_as();
    SlotMerge &merge = merges.last();
    merge.slot_handle = slot_handle;
    Map<std::string, Vector<MergedChannel>> &channels = merge.channels;

    /* The upper layer's properties, by RNA path. */
    Map<std::string, LayerProperty> properties;
    for (const FCurve *fcurve : bag->fcurves()) {
      if (BKE_fcurve_is_empty(fcurve)) {
        continue; /* Plays nothing and writes nothing: neither resolved nor checked. */
      }
      const std::string path = fcurve->rna_path();
      if (properties.contains(path)) {
        continue;
      }
      PointerRNA ptr;
      PropertyRNA *prop;
      const int size = RNA_path_resolve_property(&id_ptr, path.c_str(), &ptr, &prop) ?
                           (RNA_property_array_check(prop) ? RNA_property_array_length(&ptr, prop) :
                                                             1) :
                           0;
      std::optional<LayerProperty> property = size ? layer_property(id_ptr, path, size) :
                                                     std::nullopt;
      if (!property) {
        /* Its keys would be lost with the upper layer: refused. */
        result.error = fmt::format(
            fmt::runtime(RPT_("\"{path}\" does not resolve on {name}, so its keys would be lost; "
                              "fix or remove the curve first")),
            fmt::arg("path", path),
            fmt::arg("name", id->name + 2));
        return result;
      }
      Vector<MergedChannel> elements;
      for (int i = 0; i < size; i++) {
        MergedChannel channel;
        channel.rna_path = path;
        channel.array_index = i;
        channel.prop_type = RNA_property_type(prop);
        channel.prop_subtype = RNA_property_subtype(prop);
        if (fcurve->grp) {
          channel.group = fcurve->grp->name;
        }
        elements.append(std::move(channel));
      }
      channels.add(path, std::move(elements));
      properties.add(path, std::move(*property));
    }
    /* The upper layer's every curve plays into the merge, or its keys would go with the layer: one
     * past its property's elements (an array that shrank) or muted is refused. */
    for (const FCurve *fcurve : bag->fcurves()) {
      if (BKE_fcurve_is_empty(fcurve)) {
        continue;
      }
      const LayerProperty &property = properties.lookup(fcurve->rna_path());
      if (fcurve->array_index < 0 || fcurve->array_index >= property.size()) {
        result.error = fmt::format(
            fmt::runtime(RPT_("\"{path}\" does not resolve on {name}, so its keys would be lost; "
                              "fix or remove the curve first")),
            fmt::arg("path", fmt::format("{}[{}]", fcurve->rna_path(), fcurve->array_index)),
            fmt::arg("name", id->name + 2));
        return result;
      }
      if (fcurve->flag & FCURVE_MUTED) {
        result.error = fmt::format(
            fmt::runtime(RPT_("\"{path}\"[{index}] is muted in the layer being merged, so its keys "
                              "would be lost; unmute or remove it first")),
            fmt::arg("path", fcurve->rna_path()),
            fmt::arg("index", fcurve->array_index));
        return result;
      }
    }
    /* A quaternion either layer offsets is written whole: its solved components move together. */
    /* The blend that applies: the Action's bottom layer plays whole, whatever its mix mode. */
    const bool offset = upper.mix_mode() == MixMode::Offset ||
                        (lower.mix_mode() == MixMode::Offset && &lower != action.layer(0));
    for (const FCurve *fcurve : bag->fcurves()) {
      if (BKE_fcurve_is_empty(fcurve)) {
        continue; /* Plays nothing (no keys, samples or generating modifier): writes nothing. */
      }
      Vector<MergedChannel> &elements = channels.lookup(fcurve->rna_path());
      const LayerProperty &property = properties.lookup(fcurve->rna_path());
      for (MergedChannel &channel : elements) {
        if (channel.array_index == fcurve->array_index ||
            (property.mix == ChannelMix::Quaternion && offset))
        {
          channel.written = true;
        }
      }
    }

    /* Which elements the lower layer's curves keep as whole numbers. */
    const Channelbag *lower_bag = lower.strips().is_empty() ?
                                      nullptr :
                                      lower.strip(0)->data<StripKeyframeData>(action).channelbag_for_slot(
                                          slot_handle);
    Map<std::string, Vector<bool, 4>> rounding;
    for (auto item : properties.items()) {
      Vector<bool, 4> rounds;
      for (const int i : IndexRange(item.value.size())) {
        rounds.append(destination_rounds(lower_bag, item.key, i, RNA_property_type(item.value.prop)));
      }
      rounding.add(item.key, std::move(rounds));
    }

    /* Sample: what the stack through the upper layer gives, solved for the lower layer alone. */
    for (const float frame : frames) {
      const AnimationEvalContext context = BKE_animsys_eval_context_construct(nullptr, frame);
      Array<EvaluationResult> results(stack.size());
      for (const int i : stack.index_range()) {
        results[i] = internal::evaluate_layer(id_ptr, action, *stack[i], slot_handle, context);
      }
      const EvaluationResult below = stack_result(action.layer(0),
                                                  stack.as_span().take_front(below_count),
                                                  results.as_span().take_front(below_count));
      const EvaluationResult merged = stack_result(action.layer(0), stack, results);
      for (auto item : properties.items()) {
        const LayerProperty &property = item.value;
        Vector<MergedChannel> &elements = channels.lookup(item.key);
        Vector<float, 4> values(property.size());
        Vector<bool, 4> animated(property.size(), false);
        for (const int i : IndexRange(property.size())) {
          values[i] = property.base[i];
          animated[i] = lookup_value(merged, property.path, i, values[i]);
        }
        const Vector<float, 4> wanted(values);
        /* Only the elements the merge writes are solved for and replayed: one it leaves (an
         * integer array's sibling of the element the upper layer keys, a mirrored scale the
         * upper layer does not key) keeps its curve and plays as it did. */
        /* A quaternion either layer offsets is solved, replayed and written whole: the solve gives
         * all four elements, and writing only those the stack animated would leave the default W. */
        const bool whole = property.mix == ChannelMix::Quaternion && property.size() == 4 && offset;
        Vector<bool, 4> checked(animated);
        bool partial = false;
        if (whole) {
          /* Written whole, so the stack must give all four: a component it leaves to the object
           * (a Replace layer keying X alone) would be keyed from the identity default and change
           * the pose. Refused. */
          for (const bool element : animated) {
            partial |= !element;
          }
          checked.fill(true);
        }
        for (const MergedChannel &channel : elements) {
          if (channel.array_index >= 0 && channel.array_index < checked.size()) {
            checked[channel.array_index] &= channel.written;
          }
        }
        /* Solved for the lower layer alone: the stack is cut so that it is the top. */
        Vector<bool, 4> unsolved_elements(property.size(), false);
        solve_key_layer_values(action,
                               stack.as_span().take_front(below_count + 1),
                               results.as_span().take_front(below_count + 1),
                               int(below_count),
                               property,
                               below,
                               values,
                               nullptr,
                               unsolved_elements);
        bool unsolved = partial;
        for (const int i : checked.index_range()) {
          unsolved |= checked[i] && unsolved_elements[i];
        }
        if (!unsolved) {
          const Span<bool> rounds = rounding.lookup(item.key);
          const bool lower_is_bottom = &lower == action.layer(0);
          unsolved = !merge_sample_replays(
              lower, lower_is_bottom, property, below, values, wanted, checked, rounds);
          if (unsolved && property.mix != ChannelMix::Quaternion) {
            /* Element by element (no other mix couples them), the solved value's float neighbours
             * or whole numbers: the inverse can land one float step from the value the destination
             * replays exactly (a scripted curve's existing key). */
            unsolved = false;
            for (const int i : checked.index_range()) {
              if (!checked[i]) {
                continue;
              }
              Vector<bool, 4> only(checked.size(), false);
              only[i] = true;
              float own;
              const std::optional<float> existing =
                  lookup_value(results[below_count], property.path, i, own) ?
                      std::optional<float>(own) :
                      std::nullopt;
              unsolved |= !exact_replay_candidate(
                  values[i],
                  rounds[i],
                  [&](const float candidate) {
                    Vector<float, 4> trial(values);
                    trial[i] = candidate;
                    return merge_sample_replays(
                        lower, lower_is_bottom, property, below, trial, wanted, only, rounds);
                  },
                  existing);
            }
          }
        }
        if (unsolved) {
          result.error = fmt::format(
              fmt::runtime(RPT_("\"{path}\" at frame {frame} has no value in the layer below "
                                "that plays the same (its mix mode cannot reach it); merge into a "
                                "layer with another mix mode")),
              fmt::arg("path", item.key),
              fmt::arg("frame", frame));
          return result;
        }
        for (const int i : IndexRange(property.size())) {
          if ((animated[i] || whole) && elements[i].written) {
            elements[i].samples.append({frame, values[i]});
          }
        }
      }
    }

    /* The lower layer's curves the merge would replace keys in must take them. */
    for (const Vector<MergedChannel> &elements : channels.values()) {
      for (const MergedChannel &channel : elements) {
        const FCurve *existing = (lower_bag && !channel.samples.is_empty()) ?
                                     lower_bag->fcurve_find({channel.rna_path, channel.array_index}) :
                                     nullptr;
        if (existing && ((existing->flag & (FCURVE_MUTED | FCURVE_PROTECTED)) ||
                         (existing->grp && (existing->grp->flag & AGRP_PROTECTED))))
        {
          result.error = fmt::format(
              fmt::runtime(RPT_("\"{path}\"[{index}] in the layer below is muted or locked; "
                                "unmute or unlock it first")),
              fmt::arg("path", channel.rna_path),
              fmt::arg("index", channel.array_index));
          return result;
        }
      }
    }
  }

  /* Write into the lower layer. */
  if (lower.strips().is_empty()) {
    lower.strip_add(action, Strip::Type::Keyframe);
  }
  const KeyframeSettings key_settings = get_keyframe_settings(true);
  for (const SlotMerge &merge : merges) {
    Slot *slot = action.slot_for_handle(merge.slot_handle);
    Channelbag &lower_bag = lower.strip(0)->data<StripKeyframeData>(action).channelbag_for_slot_ensure(
        *slot);
    for (const Vector<MergedChannel> &elements : merge.channels.values()) {
      for (const MergedChannel &channel : elements) {
        if (channel.samples.is_empty()) {
          continue;
        }
        FCurve &fcurve = lower_bag.fcurve_ensure(
            &bmain,
            {channel.rna_path,
             channel.array_index,
             channel.prop_type,
             channel.prop_subtype,
             channel.group.empty() ? std::nullopt : std::optional<StringRefNull>(channel.group)});
        free_fmodifiers(&fcurve.modifiers);
        write_merged_keys(fcurve, channel.samples, settings, key_settings);
        result.keys += channel.samples.size();
        BKE_fcurve_handles_recalc(fcurve);
        result.channels++;
      }
    }
  }

  action.layer_remove(upper);
  action.layer_active_set(lower);
  result.ok = true;
  return result;
}

LayerMergeResult layer_flatten(Main &bmain, Action &action, const LayerMergeSettings &settings)
{
  LayerMergeResult result;
  if (!(settings.step > 0.0f) || !(settings.frame_end >= settings.frame_start)) {
    result.error = RPT_("The frame range runs from its start to its end, with a step above zero");
    return result;
  }
  if (sample_count(settings) > MERGE_MAX_SAMPLES) {
    result.error = RPT_(
        "The frame range has too many samples; use a larger step or a shorter range");
    return result;
  }
  if (action_has_solo_layer(action)) {
    result.error = RPT_("Clear solo first, so that every playing layer is merged");
    return result;
  }
  Vector<Layer *> playing;
  for (Layer *layer : action.layers()) {
    if (!layer->is_muted()) {
      playing.append(layer);
    }
  }
  if (playing.size() < 2) {
    result.error = RPT_("Only one layer plays, so there is nothing to merge");
    return result;
  }
  for (const Layer *layer : playing) {
    if (layer->influence <= 0.0f) {
      result.error = RPT_(
          "A playing layer has no influence, so nothing merged into it would play: raise it or "
          "mute it");
      return result;
    }
  }
  Layer &target = *playing.first();
  const Span<Layer *> merged_layers = playing.as_span().drop_front(1);

  /* Every slot a merged layer animates (and, when the target is promoted over a muted bottom, the
   * target's too: its curves are rewritten), with a user to resolve its channels on. Slots only the
   * staying bottom layer animates are left as they are. */
  const bool promoted = &target != action.layer(0);
  Vector<std::pair<slot_handle_t, ID *>> slots;
  for (Layer *layer : playing) {
    if (layer == &target && !promoted) {
      continue;
    }
    if (layer->strips().is_empty()) {
      continue;
    }
    for (Channelbag *bag : layer->strip(0)->data<StripKeyframeData>(action).channelbags()) {
      /* A promoted target's slot counts only when one of its curves plays (is rewritten). */
      const bool plays = std::any_of(bag->fcurves().begin(), bag->fcurves().end(), [&](FCurve *f) {
        return !BKE_fcurve_is_empty(f) && (layer != &target || !(f->flag & FCURVE_MUTED));
      });
      if (bag->fcurves().is_empty() || !plays ||
          std::any_of(slots.begin(), slots.end(), [&](const auto &s) {
            return s.first == bag->slot_handle;
          }))
      {
        continue;
      }
      Slot *slot = action.slot_for_handle(bag->slot_handle);
      const Span<ID *> users = slot ? slot->users(bmain) : Span<ID *>();
      if (users.is_empty()) {
        result.error = fmt::format(
            fmt::runtime(RPT_("Slot \"{slot}\" has no user to merge its channels on")),
            fmt::arg("slot",
                     slot ? std::string(slot->identifier_without_prefix()) : std::string("?")));
        return result;
      }
      slots.append({bag->slot_handle, users[0]});
    }
  }
  const auto bag_of = [&](Layer &layer, const slot_handle_t handle) -> Channelbag * {
    return layer.strips().is_empty() ?
               nullptr :
               layer.strip(0)->data<StripKeyframeData>(action).channelbag_for_slot(handle);
  };

  /* Everything is sampled and checked before anything is written, as Merge Down does. The stack
   * is sampled as it plays (the Action's bottom layer taken whole, even when it is muted and the
   * lowest playing layer blends over the defaults); that layer then becomes the bottom one, so it
   * plays the samples whole. */
  struct SlotMerge {
    slot_handle_t slot_handle;
    Map<std::string, Vector<MergedChannel>> channels;
  };
  Vector<SlotMerge> merges;
  const Vector<float> frames = sample_frames(settings);
  for (const auto &[slot_handle, id] : slots) {
    PointerRNA id_ptr = RNA_id_pointer_create(id);
    merges.append_as();
    SlotMerge &merge = merges.last();
    merge.slot_handle = slot_handle;
    Map<std::string, LayerProperty> properties;
    for (Layer *layer : playing) {
      const Channelbag *bag = bag_of(*layer, slot_handle);
      if (!bag) {
        continue;
      }
      for (const FCurve *fcurve : bag->fcurves()) {
        if (BKE_fcurve_is_empty(fcurve)) {
          /* Plays nothing (no keys, samples or generating modifier) and writes nothing: neither
           * resolved nor checked, as Merge Down and the Python preflight skip it. */
          continue;
        }
        const std::string path = fcurve->rna_path();
        if (!properties.contains(path)) {
          PointerRNA ptr;
          PropertyRNA *prop;
          const int size = RNA_path_resolve_property(&id_ptr, path.c_str(), &ptr, &prop) ?
                               (RNA_property_array_check(prop) ?
                                    RNA_property_array_length(&ptr, prop) :
                                    1) :
                               0;
          std::optional<LayerProperty> property = size ? layer_property(id_ptr, path, size) :
                                                         std::nullopt;
          if (property) {
            Vector<MergedChannel> elements;
            for (int i = 0; i < size; i++) {
              MergedChannel channel;
              channel.rna_path = path;
              channel.array_index = i;
              channel.prop_type = RNA_property_type(prop);
              channel.prop_subtype = RNA_property_subtype(prop);
              if (fcurve->grp) {
                channel.group = fcurve->grp->name;
              }
              elements.append(std::move(channel));
            }
            merge.channels.add(path, std::move(elements));
            properties.add(path, std::move(*property));
          }
        }
        const LayerProperty *property = properties.lookup_ptr(path);
        const bool resolves = property && fcurve->array_index >= 0 &&
                              fcurve->array_index < property->size();
        if (layer == &target) {
          /* The target keeps its own curves, unless it played over a muted bottom layer: taken
           * whole once it is the bottom, each one that plays is rewritten with what it played (a
           * quaternion as all four elements its blend gives). A muted or unresolved one stays. */
          if (resolves && promoted && !(fcurve->flag & FCURVE_MUTED)) {
            for (MergedChannel &channel : merge.channels.lookup(path)) {
              if (channel.array_index == fcurve->array_index ||
                  (property->mix == ChannelMix::Quaternion && target.mix_mode() == MixMode::Offset))
              {
                channel.written = true;
              }
            }
          }
          continue;
        }
        /* A merged layer's every curve plays into the result, or its keys would go with it. */
        if (!resolves) {
          result.error = fmt::format(
              fmt::runtime(RPT_("\"{path}\" does not resolve on {name}, so its keys would be "
                                "lost; fix or remove the curve first")),
              fmt::arg("path", fmt::format("{}[{}]", path, fcurve->array_index)),
              fmt::arg("name", id->name + 2));
          return result;
        }
        if (fcurve->flag & FCURVE_MUTED) {
          result.error = fmt::format(
              fmt::runtime(RPT_("\"{path}\"[{index}] is muted in the layer being merged, so its "
                                "keys would be lost; unmute or remove it first")),
              fmt::arg("path", path),
              fmt::arg("index", fcurve->array_index));
          return result;
        }
        /* An Offset layer blends a quaternion as one rotation: all four elements are written;
         * another mode supplies only the elements it keys. */
        for (MergedChannel &channel : merge.channels.lookup(path)) {
          if (channel.array_index == fcurve->array_index ||
              (property->mix == ChannelMix::Quaternion && layer->mix_mode() == MixMode::Offset))
          {
            channel.written = true;
          }
        }
      }
    }
    /* A curve baked to samples in the target, for a slot it is written in, has no keys. */
    if (const Channelbag *target_bag = bag_of(target, slot_handle)) {
      for (const FCurve *fcurve : target_bag->fcurves()) {
        if (fcurve->fpt != nullptr) {
          result.error = fmt::format(
              fmt::runtime(RPT_(
                  "\"{path}\" in the layer below is baked to samples; convert it to keys first")),
              fmt::arg("path", fcurve->rna_path()));
          return result;
        }
      }
    }

    /* Which elements the target's curves keep as whole numbers. */
    for (Vector<MergedChannel> &elements : merge.channels.values()) {
      for (MergedChannel &channel : elements) {
        channel.rounds = destination_rounds(
            bag_of(target, slot_handle), channel.rna_path, channel.array_index, channel.prop_type);
      }
    }

    for (const float frame : frames) {
      const AnimationEvalContext context = BKE_animsys_eval_context_construct(nullptr, frame);
      Array<EvaluationResult> results(playing.size());
      for (const int i : playing.index_range()) {
        results[i] = internal::evaluate_layer(id_ptr, action, *playing[i], slot_handle, context);
      }
      const EvaluationResult played = stack_result(action.layer(0), playing, results);
      for (auto item : properties.items()) {
        Vector<MergedChannel> &elements = merge.channels.lookup(item.key);
        for (MergedChannel &channel : elements) {
          float value;
          if (channel.written &&
              lookup_value(played, item.value.path, channel.array_index, value))
          {
            /* The raw output is kept as it is, a discrete one too (a boolean summed to 2 stays 2,
             * for an NLA blend of the Action to read). A destination curve that keeps whole
             * numbers cannot hold a fraction (a boolean blended to 0.75, an integer summed to
             * 4096.0039), and rounding it would change what plays or what such a blend reads:
             * the merge is refused. A curve without that flag (a script's) holds it raw. */
            if (channel.rounds && floorf(value + 0.5f) != value) {
              result.error = fmt::format(
                  fmt::runtime(RPT_("\"{path}\"[{index}] plays {value} at frame {frame}, which "
                                    "its curve cannot hold (it keeps whole numbers), so "
                                    "merging would change it; nothing was merged")),
                  fmt::arg("path", channel.rna_path),
                  fmt::arg("index", channel.array_index),
                  fmt::arg("value", value),
                  fmt::arg("frame", frame));
              return result;
            }
            channel.samples.append({frame, value});
          }
        }
      }
    }

    const Channelbag *target_bag = bag_of(target, slot_handle);
    for (const Vector<MergedChannel> &elements : merge.channels.values()) {
      for (const MergedChannel &channel : elements) {
        const FCurve *existing = (target_bag && !channel.samples.is_empty()) ?
                                     target_bag->fcurve_find({channel.rna_path, channel.array_index}) :
                                     nullptr;
        if (existing && ((existing->flag & (FCURVE_MUTED | FCURVE_PROTECTED)) ||
                         (existing->grp && (existing->grp->flag & AGRP_PROTECTED))))
        {
          result.error = fmt::format(
              fmt::runtime(RPT_("\"{path}\"[{index}] in the layer below is muted or locked; "
                                "unmute or unlock it first")),
              fmt::arg("path", channel.rna_path),
              fmt::arg("index", channel.array_index));
          return result;
        }
      }
    }
  }

  /* Write the target, remove the merged layers, and make the target the bottom layer (muted
   * layers keep their order above it). */
  if (target.strips().is_empty()) {
    target.strip_add(action, Strip::Type::Keyframe);
  }
  const KeyframeSettings key_settings = get_keyframe_settings(true);
  for (const SlotMerge &merge : merges) {
    Slot *slot = action.slot_for_handle(merge.slot_handle);
    Channelbag &bag = target.strip(0)->data<StripKeyframeData>(action).channelbag_for_slot_ensure(
        *slot);
    for (const Vector<MergedChannel> &elements : merge.channels.values()) {
      for (const MergedChannel &channel : elements) {
        if (channel.samples.is_empty()) {
          continue;
        }
        FCurve &fcurve = bag.fcurve_ensure(
            &bmain,
            {channel.rna_path,
             channel.array_index,
             channel.prop_type,
             channel.prop_subtype,
             channel.group.empty() ? std::nullopt : std::optional<StringRefNull>(channel.group)});
        free_fmodifiers(&fcurve.modifiers);
        write_merged_keys(fcurve, channel.samples, settings, key_settings);
        result.keys += channel.samples.size();
        BKE_fcurve_handles_recalc(fcurve);
        result.channels++;
      }
    }
  }
  for (Layer *layer : Vector<Layer *>(merged_layers)) {
    action.layer_remove(*layer);
  }
  action.layer_move(target, 0);
  action.layer_active_set(target);
  result.ok = true;
  return result;
}

/** \} */

}  // namespace blender::animrig
