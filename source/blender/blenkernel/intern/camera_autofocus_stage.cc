/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Angelo camera autofocus: Bake's staged keys, held natively outside Main under a handle from
 * their making to their publication or their freeing, so a bake refused at any step leaves no
 * trace on the person's data or graphs, and no script can reach the staged storage itself
 * (BKE_camera_autofocus.hh, doc/angelo/camera_look.rst "Bake Autofocus").
 */

#include <algorithm>
#include <optional>

#include "DNA_ID.h"
#include "DNA_anim_types.h"
#include "DNA_camera_types.h"
#include "DNA_node_types.h"

#include "BLI_hash_mm2a.hh"
#include "BLI_listbase.hh"
#include "BLI_map.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_string.hh"

#include "ANIM_action.hh"
#include "ANIM_action_layers.hh"
#include "ANIM_fcurve.hh"

#include "BKE_anim_data.hh"
#include "BKE_camera_autofocus.hh"
#include "BKE_fcurve.hh"
#include "BKE_lib_id.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"
#include "BKE_node.hh"

#include "MEM_guardedalloc.h"

namespace blender::bke::camera_autofocus {

/** Staged keys: a curve of its own, for one camera data-block and the action it had assigned. */
struct Scratch {
  uint32_t camera = 0;
  const bAction *own = nullptr;
  int32_t own_slot = 0;
  /** The camera's own Focus Distance curve when staged (or none), and a digest of its keys and
   * flags then: the keys are published over it only while it is as it was. */
  const FCurve *own_curve = nullptr;
  uint32_t own_keys = 0;
  FCurve *curve = nullptr;
};

/** Every staged handle not yet published or freed. Main thread only. */
static Map<int, Scratch> &scratches()
{
  static Map<int, Scratch> map;
  return map;
}

static constexpr const char *FOCUS_PATH = "dof.focus_distance";

static bool keyframed(const FCurve &fcu)
{
  return fcu.fpt == nullptr && fcu.driver == nullptr && (fcu.totvert == 0 || fcu.bezt != nullptr);
}

FCurve &own_curve_ensure(animrig::Action &action, const animrig::Slot &slot)
{
  /* A layer named "Layer" whatever the interface language, then a keyframe strip, as
   * bpy_extras.anim_utils.action_ensure_channelbag_for_slot makes them; no tag. */
  if (action.layers().is_empty()) {
    action.layer_add("Layer");
  }
  animrig::Layer &layer = *action.layer(0);
  if (layer.strips().is_empty()) {
    layer.strip_add(action, animrig::Strip::Type::Keyframe);
  }
  animrig::StripKeyframeData &data = layer.strip(0)->data<animrig::StripKeyframeData>(action);
  return data.channelbag_for_slot_ensure(slot).fcurve_ensure(nullptr, {FOCUS_PATH, 0});
}

/** The curve holds the kept keys outside [first, last] and a fresh key (made as an ordinary
 * insertion makes one, from the person's preferences, on a zeroed key) at each time; then sorted,
 * merged and its handles recalculated, as an update of the curve does. The time of the first key
 * that differs from what was asked, if any. */
static std::optional<float> write_keys(FCurve &fcu,
                                       const Span<float> times,
                                       const Span<float> values)
{
  const float first = times.first(), last = times.last();
  Vector<BezTriple> keys;
  for (const int i : IndexRange(fcu.totvert)) {
    if (fcu.bezt[i].vec[1][0] < first) {
      keys.append(fcu.bezt[i]);
    }
  }
  const animrig::KeyframeSettings settings = animrig::get_keyframe_settings(true);
  for (const int i : times.index_range()) {
    /* Zeroed first, as insert_vert_fcurve's key is: initialize_bezt leaves fields (easing) as
     * they are. */
    BezTriple key = {};
    animrig::initialize_bezt(&key, float2(times[i], values[i]), settings, eFCurve_Flags(fcu.flag));
    keys.append(key);
  }
  for (const int i : IndexRange(fcu.totvert)) {
    if (fcu.bezt[i].vec[1][0] > last) {
      keys.append(fcu.bezt[i]);
    }
  }
  MEM_SAFE_DELETE(fcu.bezt);
  fcu.bezt = MEM_new_array_zeroed<BezTriple>(size_t(keys.size()), __func__);
  std::copy(keys.begin(), keys.end(), fcu.bezt);
  fcu.totvert = int(keys.size());
  sort_time_fcurve(fcu);
  BKE_fcurve_deduplicate_keys(&fcu);
  BKE_fcurve_handles_recalc(fcu);
  for (const int i : keys.index_range()) {
    if (i >= fcu.totvert || fcu.bezt[i].vec[1][0] != keys[i].vec[1][0] ||
        fcu.bezt[i].vec[1][1] != keys[i].vec[1][1])
    {
      return keys[i].vec[1][0];
    }
  }
  if (fcu.totvert != keys.size()) {
    return fcu.bezt[keys.size()].vec[1][0];
  }
  return std::nullopt;
}

static void free_scratch(Scratch &scratch)
{
  if (scratch.curve != nullptr) {
    BKE_fcurve_free(scratch.curve);
  }
  scratch = {};
}

/** Whether `action` has one place for Bake's keys and plays them exactly as keyed: no layer yet
 * (Bake makes one, which plays), or a single layer that evaluates (not muted, influence above
 * zero: #animrig::evaluate_action skips it otherwise) holding at most one keyframe strip that
 * covers every frame with no time offset. With Animation Layers an action can hold several layers,
 * and the active one (what #animrig::channelbag_for_action_slot reads) need not be the first
 * (where keys are made); a layer that does not play would take keys that never show. */
static bool plays_as_keyed(const animrig::Action &action)
{
  if (action.layers().is_empty()) {
    return true;
  }
  if (action.layers().size() != 1) {
    return false;
  }
  const animrig::Layer &layer = *action.layer(0);
  if (layer.strips().size() > 1 || layer.influence <= 0.0f ||
      !animrig::layer_is_evaluated(action, layer))
  {
    return false;
  }
  if (layer.strips().is_empty()) {
    return true;
  }
  const animrig::Strip &strip = *layer.strip(0);
  return strip.type() == animrig::Strip::Type::Keyframe && strip.is_infinite() &&
         strip.frame_offset == 0.0f;
}

FCurve *own_curve_find(const AnimData &adt)
{
  /* The one place #own_curve_ensure writes: the first layer's first (keyframe) strip, whatever
   * the active layer, so finding, binding, sampling and publication always agree. */
  if (adt.action == nullptr || adt.slot_handle == animrig::Slot::unassigned) {
    return nullptr;
  }
  animrig::Action &action = adt.action->wrap();
  if (!plays_as_keyed(action) || action.layers().is_empty() ||
      action.layer(0)->strips().is_empty() ||
      action.layer(0)->strip(0)->type() != animrig::Strip::Type::Keyframe)
  {
    return nullptr;
  }
  animrig::Channelbag *bag = action.layer(0)->strip(0)->data<animrig::StripKeyframeData>(action)
                                 .channelbag_for_slot(adt.slot_handle);
  return bag != nullptr ? bag->fcurve_find({FOCUS_PATH, 0}) : nullptr;
}

/** The camera's own Focus Distance curve in its assigned slot, if any (#own_curve_find). */
static FCurve *own_curve(const AnimData &adt)
{
  return own_curve_find(adt);
}

/** A digest of everything of a curve that playback reads: its keys (every field, as stored), its
 * flags, extrapolation, smoothing and index, and each modifier's settings and data. */
static uint32_t curve_digest(const FCurve *fcu)
{
  if (fcu == nullptr) {
    return 0;
  }
  auto mix = [](uint32_t digest, const void *data, const size_t size) {
    return size == 0 ? digest : BLI_hash_mm2(static_cast<const uchar *>(data), size, digest);
  };
  const int32_t fields[] = {
      fcu->flag, fcu->extend, fcu->auto_smoothing, fcu->array_index, int32_t(fcu->totvert)};
  uint32_t digest = mix(1, fields, sizeof(fields));
  if (fcu->bezt != nullptr) {
    digest = mix(digest, fcu->bezt, sizeof(BezTriple) * size_t(fcu->totvert));
  }
  for (const FModifier &fcm : fcu->modifiers) {
    const int32_t modifier[] = {fcm.type, fcm.flag};
    const float range[] = {fcm.influence, fcm.sfra, fcm.efra, fcm.blendin, fcm.blendout};
    digest = mix(digest, modifier, sizeof(modifier));
    digest = mix(digest, range, sizeof(range));
    const FModifierTypeInfo *info = get_fmodifier_typeinfo(fcm.type);
    if (info != nullptr && fcm.data != nullptr) {
      digest = mix(digest, fcm.data, size_t(info->size));
    }
    if (fcm.type == FMODIFIER_TYPE_ENVELOPE && fcm.data != nullptr) {
      const FMod_Envelope &envelope = *static_cast<const FMod_Envelope *>(fcm.data);
      digest = mix(digest, envelope.data, sizeof(FCM_EnvelopeData) * size_t(envelope.totvert));
    }
    if (fcm.type == FMODIFIER_TYPE_GENERATOR && fcm.data != nullptr) {
      const FMod_Generator &generator = *static_cast<const FMod_Generator *>(fcm.data);
      digest = mix(digest, generator.coefficients, sizeof(float) * size_t(generator.arraysize));
    }
  }
  return digest;
}

/** Whether `strips` (meta strips' own included) use `action`'s slot `handle`. */
static bool strips_use(const ListBaseT<NlaStrip> &strips,
                       const bAction *action,
                       const int32_t handle)
{
  for (const NlaStrip &strip : strips) {
    if ((strip.act == action && strip.action_slot_handle == handle) ||
        strips_use(strip.strips, action, handle))
    {
      return true;
    }
  }
  return false;
}

void foreach_animation_data(Main &bmain, const FunctionRef<void(ID &, AnimData &)> fn)
{
  /* Every data-block of the file and its embedded node tree (the dependency graph evaluates the
   * animation of every animatable type; a fixed list of types would miss some). */
  ID *id;
  FOREACH_MAIN_ID_BEGIN (&bmain, id) {
    if (AnimData *adt = BKE_animdata_from_id(id)) {
      fn(*id, *adt);
    }
    if (bNodeTree *ntree = bke::node_tree_from_id(id)) {
      if (AnimData *adt = BKE_animdata_from_id(&ntree->id)) {
        fn(ntree->id, *adt);
      }
    }
  }
  FOREACH_MAIN_ID_END;
}

/** Whether anything but `data`'s active assignment uses `action`'s slot `handle`: another
 * data-block's assignment, an assignment NLA Tweak Mode parked (it comes back when Tweak Mode
 * ends), or an NLA strip, embedded data-blocks included. The slot-user cache skips parked
 * assignments, so every animation data of the file is walked. */
static bool slot_used_elsewhere(Main &bmain,
                                const Camera &data,
                                const bAction *action,
                                const int32_t handle)
{
  bool used = false;
  foreach_animation_data(bmain, [&](ID &id, AnimData &adt) {
    if (used) {
      return;
    }
    const bool active = adt.action == action && adt.slot_handle == handle;
    used = (active && &id != &data.id) || (adt.tmpact == action && adt.tmp_slot_handle == handle);
    for (const NlaTrack &track : adt.nla_tracks) {
      used = used || strips_use(track.strips, action, handle);
    }
  });
  return used;
}

/** Why the camera data cannot take Bake's keys now, beyond its own animation: it must be original
 * data of the file (not an evaluated copy), editable, and its assigned slot (if any) must exist
 * in an editable action and animate nothing else. */
static StageRefusal destination_refusal(Main &bmain, const Camera &data)
{
  if ((data.id.tag & (ID_TAG_COPIED_ON_EVAL | ID_TAG_NO_MAIN)) != 0 || !ID_IS_EDITABLE(&data.id) ||
      ID_IS_OVERRIDE_LIBRARY(&data.id))
  {
    return StageRefusal::NotOriginal;
  }
  if (ID_REAL_USERS(&data.id) > 1) {
    return StageRefusal::SharedData; /* Other objects use it: its keys would play in their shots.
                                      */
  }
  const AnimData *adt = BKE_animdata_from_id(&data.id);
  if (adt == nullptr || adt->action == nullptr) {
    return StageRefusal::NoAction;
  }
  if (!ID_IS_EDITABLE(&adt->action->id) || ID_IS_OVERRIDE_LIBRARY(&adt->action->id)) {
    return StageRefusal::NotOriginal;
  }
  const animrig::Slot *slot = adt->action->wrap().slot_for_handle(adt->slot_handle);
  if (slot == nullptr) {
    return StageRefusal::NoSlot;
  }
  if (slot_used_elsewhere(bmain, data, adt->action, adt->slot_handle)) {
    return StageRefusal::SharedSlot;
  }
  if (!plays_as_keyed(adt->action->wrap())) {
    return StageRefusal::DestinationLayer;
  }
  const FCurve *own = own_curve(*adt);
  if (own != nullptr && !keyframed(*own)) {
    return StageRefusal::NotKeyframed;
  }
  return StageRefusal::None;
}

Staged stage(Main &bmain, Camera &data, const Span<float> times, const Span<float> values)
{
  BLI_assert(times.size() == values.size() && !times.is_empty());
  Staged staged;
  staged.refusal = destination_refusal(bmain, data);
  if (staged.refusal != StageRefusal::None) {
    return staged;
  }
  Scratch scratch;
  scratch.camera = data.id.session_uid;
  const AnimData &adt = *BKE_animdata_from_id(&data.id); /* An action: #destination_refusal. */
  const FCurve *own = own_curve(adt);
  scratch.own = adt.action;
  scratch.own_slot = adt.slot_handle;
  scratch.own_curve = own;
  scratch.own_keys = curve_digest(own);
  /* The curve alone: a copy of the action would count users of whatever it references. */
  scratch.curve = own != nullptr ? BKE_fcurve_copy(own) :
                                   animrig::create_fcurve_for_channel({FOCUS_PATH, 0});
  staged.failed_time = write_keys(*scratch.curve, times, values);
  static int last_handle = 0;
  staged.handle = ++last_handle;
  scratches().add_new(staged.handle, scratch);
  return staged;
}

/** Whether `data` is as `scratch` was staged against: the same original, editable camera data,
 * the same assigned action and slot (still there, animating nothing else), and its own Focus
 * Distance curve the same one (or still none) with everything playback reads of it the same. */
static bool unchanged(Main &bmain, const Camera &data, const Scratch &scratch)
{
  if (destination_refusal(bmain, data) != StageRefusal::None) {
    return false;
  }
  const AnimData *adt = BKE_animdata_from_id(&data.id);
  const bAction *assigned = adt != nullptr ? adt->action : nullptr;
  if (assigned != scratch.own || (assigned != nullptr && adt->slot_handle != scratch.own_slot)) {
    return false;
  }
  const FCurve *own = own_curve(*adt);
  return own == scratch.own_curve && curve_digest(own) == scratch.own_keys;
}

/** `handle`'s staged keys when `data` staged them and is as it was then. A handle whose camera
 * changed since is retired (its storage freed), so it is refused from then on. */
static Scratch *lookup(Main &bmain, const Camera &data, const int handle)
{
  Scratch *scratch = scratches().lookup_ptr(handle);
  if (scratch == nullptr || scratch->camera != data.id.session_uid) {
    return nullptr;
  }
  if (!unchanged(bmain, data, *scratch)) {
    free_scratch(*scratch);
    scratches().remove(handle);
    return nullptr;
  }
  return scratch;
}

std::optional<BoundAction> bound(Main &bmain, Camera &data, const int handle)
{
  const Scratch *scratch = lookup(bmain, data, handle);
  if (scratch == nullptr) {
    return std::nullopt;
  }
  BoundAction binding;
  binding.curve = own_curve(*BKE_animdata_from_id(&data.id));
  binding.staged = scratch->curve;
  return binding;
}

bool evaluate(Main &bmain,
              Camera &data,
              const int handle,
              const Span<float> times,
              MutableSpan<float> r_values)
{
  const Scratch *scratch = lookup(bmain, data, handle);
  if (scratch == nullptr) {
    return false;
  }
  for (const int i : times.index_range()) {
    r_values[i] = evaluate_fcurve(scratch->curve, times[i]);
  }
  return true;
}

Published publish(Main &bmain, Camera &data, const int handle)
{
  Scratch *scratch = lookup(bmain, data, handle);
  if (scratch == nullptr) {
    return Published::Refused;
  }
  /* Still none if there was none (checked above): made here, in the publication's one step, as
   * the check made it (a layer named "Layer", a keyframe strip, a channelbag). */
  const AnimData &adt = *BKE_animdata_from_id(&data.id);
  FCurve *own = own_curve(adt);
  const bool made = own == nullptr;
  if (made) {
    animrig::Action &action = adt.action->wrap();
    own = &own_curve_ensure(action, *action.slot_for_handle(adt.slot_handle));
  }
  std::swap(own->bezt, scratch->curve->bezt);
  std::swap(own->totvert, scratch->curve->totvert);
  free_scratch(*scratch);
  scratches().remove(handle);
  return made ? Published::SwappedIntoNewCurve : Published::Swapped;
}

bool discard(const Camera &data, const int handle)
{
  Scratch *scratch = scratches().lookup_ptr(handle);
  if (scratch == nullptr || scratch->camera != data.id.session_uid) {
    return false; /* Another camera's staged keys stay staged. */
  }
  free_scratch(*scratch);
  scratches().remove(handle);
  return true;
}

void discard_all()
{
  for (Scratch &scratch : scratches().values()) {
    free_scratch(scratch);
  }
  scratches().clear();
}

}  // namespace blender::bke::camera_autofocus
