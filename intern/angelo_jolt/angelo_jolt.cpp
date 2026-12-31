/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "angelo_jolt_api.h"

#include <Jolt/Jolt.h>

#include <Jolt/ConfigurationString.h>
#include <Jolt/Core/Core.h>
#include <Jolt/Core/Factory.h>
#include <Jolt/Core/JobSystemThreadPool.h>
#include <Jolt/Core/TempAllocator.h>
#include <Jolt/Physics/Body/AllowedDOFs.h>
#include <Jolt/Physics/Body/BodyCreationSettings.h>
#include <Jolt/Physics/Body/BodyInterface.h>
#include <Jolt/Physics/Body/BodyLock.h>
#include <Jolt/Physics/Collision/BroadPhase/BroadPhaseLayer.h>
#include <Jolt/Physics/Collision/ContactListener.h>
#include <Jolt/Physics/Collision/ObjectLayer.h>
#include <Jolt/Physics/Collision/Shape/BoxShape.h>
#include <Jolt/Physics/Collision/Shape/CapsuleShape.h>
#include <Jolt/Physics/Collision/Shape/ConvexHullShape.h>
#include <Jolt/Physics/Collision/Shape/CylinderShape.h>
#include <Jolt/Physics/Collision/Shape/MeshShape.h>
#include <Jolt/Physics/Collision/Shape/RotatedTranslatedShape.h>
#include <Jolt/Physics/Collision/Shape/SphereShape.h>
#include <Jolt/Physics/Collision/Shape/StaticCompoundShape.h>
#include <Jolt/Physics/Constraints/FixedConstraint.h>
#include <Jolt/Physics/Constraints/HingeConstraint.h>
#include <Jolt/Physics/Constraints/PointConstraint.h>
#include <Jolt/Physics/Constraints/SixDOFConstraint.h>
#include <Jolt/Physics/Constraints/SliderConstraint.h>
#include <Jolt/Physics/PhysicsSettings.h>
#include <Jolt/Physics/PhysicsSystem.h>
#include <Jolt/RegisterTypes.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <thread>
#include <utility>
#include <vector>

namespace {

constexpr float kPi = 3.14159265358979323846f;
constexpr float kMinDim = 1.0e-3f;

namespace Layers {
static constexpr JPH::ObjectLayer NON_MOVING = 0;
static constexpr JPH::ObjectLayer MOVING = 1;
}  // namespace Layers

namespace BroadPhaseLayers {
static constexpr JPH::BroadPhaseLayer NON_MOVING(0);
static constexpr JPH::BroadPhaseLayer MOVING(1);
static constexpr JPH::uint NUM_LAYERS = 2;
}  // namespace BroadPhaseLayers

static std::mutex g_jolt_init_mutex;

static void ensure_jolt_initialized()
{
  std::lock_guard<std::mutex> lock(g_jolt_init_mutex);
  if (JPH::Allocate == nullptr) {
    JPH::RegisterDefaultAllocator();
  }
  if (JPH::Factory::sInstance == nullptr) {
    JPH::Factory::sInstance = new JPH::Factory();
    JPH::RegisterTypes();
  }
}

static inline uint64_t pack_body_pair(uint32_t a, uint32_t b)
{
  if (a > b) {
    std::swap(a, b);
  }
  return (static_cast<uint64_t>(a) << 32) | static_cast<uint64_t>(b);
}

static inline JPH::Quat jolt_quat_from_wxyz(const float q[4])
{
  if (!q) {
    return JPH::Quat::sIdentity();
  }
  const double w = std::isfinite(q[0]) ? static_cast<double>(q[0]) : 1.0;
  const double x = std::isfinite(q[1]) ? static_cast<double>(q[1]) : 0.0;
  const double y = std::isfinite(q[2]) ? static_cast<double>(q[2]) : 0.0;
  const double z = std::isfinite(q[3]) ? static_cast<double>(q[3]) : 0.0;
  const double mx = std::max({std::abs(w), std::abs(x), std::abs(y), std::abs(z)});
  if (!std::isfinite(mx) || mx < 1.0e-12) {
    return JPH::Quat::sIdentity();
  }
  const double sw = w / mx;
  const double sx = x / mx;
  const double sy = y / mx;
  const double sz = z / mx;
  const double inv = 1.0 / std::sqrt(sw * sw + sx * sx + sy * sy + sz * sz);
  return JPH::Quat(static_cast<float>(sx * inv),
                   static_cast<float>(sy * inv),
                   static_cast<float>(sz * inv),
                   static_cast<float>(sw * inv));
}

static inline void jolt_quat_to_wxyz(const JPH::Quat &q, float out[4])
{
  out[0] = q.GetW();
  out[1] = q.GetX();
  out[2] = q.GetY();
  out[3] = q.GetZ();
}

static inline bool is_valid_quat(const JPH::Quat &q)
{
  const float w = q.GetW();
  const float x = q.GetX();
  const float y = q.GetY();
  const float z = q.GetZ();
  if (!std::isfinite(w) || !std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) {
    return false;
  }
  const float len2 = w * w + x * x + y * y + z * z;
  return std::isfinite(len2) && len2 > 0.25f && len2 < 4.0f;
}

static inline JPH::Vec3 safe_unit_vec(const float v[3], JPH::Vec3 fallback)
{
  if (!v) {
    return fallback;
  }
  const double x = std::isfinite(v[0]) ? static_cast<double>(v[0]) : 0.0;
  const double y = std::isfinite(v[1]) ? static_cast<double>(v[1]) : 0.0;
  const double z = std::isfinite(v[2]) ? static_cast<double>(v[2]) : 0.0;
  const double mx = std::max({std::abs(x), std::abs(y), std::abs(z)});
  if (!std::isfinite(mx) || mx < 1.0e-12) {
    return fallback;
  }
  const double sx = x / mx;
  const double sy = y / mx;
  const double sz = z / mx;
  const double inv = 1.0 / std::sqrt(sx * sx + sy * sy + sz * sz);
  return JPH::Vec3(static_cast<float>(sx * inv),
                   static_cast<float>(sy * inv),
                   static_cast<float>(sz * inv));
}

static inline JPH::RVec3 make_rvec3(double x, double y, double z)
{
  return JPH::RVec3(
      static_cast<JPH::Real>(std::isfinite(x) ? x : 0.0),
      static_cast<JPH::Real>(std::isfinite(y) ? y : 0.0),
      static_cast<JPH::Real>(std::isfinite(z) ? z : 0.0));
}

static inline JPH::EAllowedDOFs map_allowed_dofs(uint32_t mask)
{
  if (mask == 0u || (mask & ANGELO_JOLT_DOF_ALL) == ANGELO_JOLT_DOF_ALL) {
    return JPH::EAllowedDOFs::All;
  }
  JPH::EAllowedDOFs dofs = JPH::EAllowedDOFs::None;
  if (mask & ANGELO_JOLT_DOF_TX) {
    dofs |= JPH::EAllowedDOFs::TranslationX;
  }
  if (mask & ANGELO_JOLT_DOF_TY) {
    dofs |= JPH::EAllowedDOFs::TranslationY;
  }
  if (mask & ANGELO_JOLT_DOF_TZ) {
    dofs |= JPH::EAllowedDOFs::TranslationZ;
  }
  if (mask & ANGELO_JOLT_DOF_RX) {
    dofs |= JPH::EAllowedDOFs::RotationX;
  }
  if (mask & ANGELO_JOLT_DOF_RY) {
    dofs |= JPH::EAllowedDOFs::RotationY;
  }
  if (mask & ANGELO_JOLT_DOF_RZ) {
    dofs |= JPH::EAllowedDOFs::RotationZ;
  }
  return (dofs == JPH::EAllowedDOFs::None) ? JPH::EAllowedDOFs::All : dofs;
}

class AngeloBPLayerInterface final : public JPH::BroadPhaseLayerInterface {
 public:
  JPH::uint GetNumBroadPhaseLayers() const override { return BroadPhaseLayers::NUM_LAYERS; }
  JPH::BroadPhaseLayer GetBroadPhaseLayer(JPH::ObjectLayer inLayer) const override
  {
    return (inLayer == Layers::NON_MOVING) ? BroadPhaseLayers::NON_MOVING
                                           : BroadPhaseLayers::MOVING;
  }
#if defined(JPH_EXTERNAL_PROFILE) || defined(JPH_PROFILE_ENABLED)
  const char *GetBroadPhaseLayerName(JPH::BroadPhaseLayer inLayer) const override
  {
    return (inLayer == Layers::NON_MOVING) ? "NON_MOVING" : "MOVING";
  }
#endif
};

class AngeloObjectVsBPLayerFilter final : public JPH::ObjectVsBroadPhaseLayerFilter {
 public:
  bool ShouldCollide(JPH::ObjectLayer inLayer1, JPH::BroadPhaseLayer inLayer2) const override
  {
    if (inLayer1 == Layers::NON_MOVING) {
      return inLayer2 == BroadPhaseLayers::MOVING;
    }
    return true;
  }
};

class AngeloObjectLayerPairFilter final : public JPH::ObjectLayerPairFilter {
 public:
  bool ShouldCollide(JPH::ObjectLayer inObject1, JPH::ObjectLayer inObject2) const override
  {
    if (inObject1 == Layers::NON_MOVING) {
      return inObject2 == Layers::MOVING;
    }
    return true;
  }
};

struct ConstraintRecord {
  JPH::Ref<JPH::TwoBodyConstraint> constraint;
  int32_t type = ANGELO_JOLT_CON_FIXED;
  int32_t body1_idx = -1;
  int32_t body2_idx = -1;
  uint64_t pair_key = 0;
  bool disable_collisions = false;
  bool is_bond = false;
  bool broken = false;
  int32_t break_frame = -1;
  float breaking_impulse_ns = 0.0f;
  float breaking_force_n = 0.0f;
  float breaking_torque_nm = 0.0f;
  /* Motor parameters scaled dynamically by 1 / sub_dt when stepping. */
  bool motor_lin_enabled = false;
  bool motor_ang_enabled = false;
  int32_t motor_ang_sixdof_axis = static_cast<int32_t>(JPH::SixDOFConstraintSettings::RotationX);
  float motor_lin_max_impulse = 0.0f;
  float motor_ang_max_impulse = 0.0f;
  /* Per-frame accumulated world-space constraint impulses for substep-invariant breaking. */
  JPH::Vec3 frame_lin_imp = JPH::Vec3::sZero();
  JPH::Vec3 frame_ang_imp = JPH::Vec3::sZero();
};

struct BodyRecord {
  JPH::BodyID id;
  int32_t shape_id = -1;
  int32_t motion_type = ANGELO_JOLT_MOTION_STATIC;
  uint32_t collision_mask = 1u;
  float mass = 1.0f;
};

struct GracePair {
  uint64_t key = 0;
  int32_t substeps_left = 0;
};

class AngeloContactListener final : public JPH::ContactListener {
 public:
  const std::vector<uint32_t> *body_masks = nullptr;
  const std::vector<uint64_t> *disabled_pairs = nullptr;
  std::atomic<uint64_t> contact_events{0};
  std::atomic<float> max_impulse_est{0.0f};

  JPH::ValidateResult OnContactValidate(const JPH::Body &inBody1,
                                        const JPH::Body &inBody2,
                                        JPH::RVec3Arg /*inBaseOffset*/,
                                        const JPH::CollideShapeResult & /*inCollisionResult*/) override
  {
    const uint32_t idx1 = static_cast<uint32_t>(inBody1.GetUserData());
    const uint32_t idx2 = static_cast<uint32_t>(inBody2.GetUserData());
    if (body_masks && idx1 < body_masks->size() && idx2 < body_masks->size()) {
      if (((*body_masks)[idx1] & (*body_masks)[idx2]) == 0u) {
        return JPH::ValidateResult::RejectAllContactsForThisBodyPair;
      }
    }
    if (disabled_pairs && !disabled_pairs->empty()) {
      const uint64_t key = pack_body_pair(idx1, idx2);
      if (std::binary_search(disabled_pairs->begin(), disabled_pairs->end(), key)) {
        return JPH::ValidateResult::RejectAllContactsForThisBodyPair;
      }
    }
    return JPH::ValidateResult::AcceptAllContactsForThisBodyPair;
  }

  void OnContactAdded(const JPH::Body &inBody1,
                      const JPH::Body &inBody2,
                      const JPH::ContactManifold &inManifold,
                      JPH::ContactSettings &ioSettings) override
  {
    contact_events.fetch_add(1, std::memory_order_relaxed);
    const JPH::Vec3 rel_v = inBody1.GetLinearVelocity() - inBody2.GetLinearVelocity();
    const float vn = std::abs(rel_v.Dot(inManifold.mWorldSpaceNormal));
    const float inv_m1 = inBody1.IsDynamic() ? inBody1.GetMotionProperties()->GetInverseMass() : 0.0f;
    const float inv_m2 = inBody2.IsDynamic() ? inBody2.GetMotionProperties()->GetInverseMass() : 0.0f;
    const float inv_sum = inv_m1 + inv_m2;
    const float e = std::clamp(ioSettings.mCombinedRestitution, 0.0f, 1.0f);
    const float imp = (inv_sum > 1.0e-8f) ? ((1.0f + e) * vn / inv_sum) : 0.0f;
    float cur = max_impulse_est.load(std::memory_order_relaxed);
    while (imp > cur && !max_impulse_est.compare_exchange_weak(cur, imp, std::memory_order_relaxed)) {
    }
  }
};

static JPH::RefConst<JPH::Shape> build_fallback_box_from_verts(const float *verts_xyz,
                                                               int32_t num_verts,
                                                               float convex_radius)
{
  float mn[3] = {1.0e30f, 1.0e30f, 1.0e30f};
  float mx[3] = {-1.0e30f, -1.0e30f, -1.0e30f};
  int valid = 0;
  for (int32_t i = 0; i < num_verts; ++i) {
    const float x = verts_xyz[i * 3 + 0];
    const float y = verts_xyz[i * 3 + 1];
    const float z = verts_xyz[i * 3 + 2];
    if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) {
      continue;
    }
    mn[0] = std::min(mn[0], x);
    mn[1] = std::min(mn[1], y);
    mn[2] = std::min(mn[2], z);
    mx[0] = std::max(mx[0], x);
    mx[1] = std::max(mx[1], y);
    mx[2] = std::max(mx[2], z);
    ++valid;
  }
  if (valid == 0) {
    JPH::BoxShapeSettings bs(JPH::Vec3(0.05f, 0.05f, 0.05f), 0.005f);
    auto br = bs.Create();
    return br.HasError() ? nullptr : br.Get();
  }
  const float hx = std::max(kMinDim, 0.5f * (mx[0] - mn[0]));
  const float hy = std::max(kMinDim, 0.5f * (mx[1] - mn[1]));
  const float hz = std::max(kMinDim, 0.5f * (mx[2] - mn[2]));
  const float cx = 0.5f * (mn[0] + mx[0]);
  const float cy = 0.5f * (mn[1] + mx[1]);
  const float cz = 0.5f * (mn[2] + mx[2]);
  const float cr = std::min(std::max(0.0f, convex_radius), 0.25f * std::min({hx, hy, hz}));
  JPH::BoxShapeSettings bs(JPH::Vec3(hx, hy, hz), cr);
  auto br = bs.Create();
  if (br.HasError()) {
    return nullptr;
  }
  if (std::abs(cx) > 1.0e-6f || std::abs(cy) > 1.0e-6f || std::abs(cz) > 1.0e-6f) {
    JPH::RotatedTranslatedShapeSettings rt(JPH::Vec3(cx, cy, cz), JPH::Quat::sIdentity(), br.Get());
    auto rtr = rt.Create();
    return rtr.HasError() ? br.Get() : rtr.Get();
  }
  return br.Get();
}

/* Extract world-space linear & angular constraint impulses + shared world anchor point. */
static void extract_constraint_lambdas(const ConstraintRecord &rec,
                                       const JPH::Body *b1,
                                       const JPH::Body *b2,
                                       JPH::Vec3 &out_lin_vec_w,
                                       JPH::Vec3 &out_ang_vec_w,
                                       JPH::RVec3 &out_anchor_w)
{
  out_lin_vec_w = JPH::Vec3::sZero();
  out_ang_vec_w = JPH::Vec3::sZero();
  out_anchor_w = b1 ? b1->GetCenterOfMassPosition() : JPH::RVec3::sZero();
  const JPH::TwoBodyConstraint *c = rec.constraint.GetPtr();
  if (!c || !b1 || !b2) {
    return;
  }

  const JPH::Mat44 c2b1 = c->GetConstraintToBody1Matrix();
  const JPH::Mat44 c2b2 = c->GetConstraintToBody2Matrix();
  const JPH::RVec3 p1_w = b1->GetCenterOfMassTransform() * c2b1.GetTranslation();
  const JPH::RVec3 p2_w = b2->GetCenterOfMassTransform() * c2b2.GetTranslation();
  out_anchor_w = (p1_w + p2_w) * static_cast<JPH::Real>(0.5);

  const JPH::Quat q1 = b1->GetRotation();
  const JPH::Quat q2 = b2->GetRotation();

  switch (c->GetSubType()) {
    case JPH::EConstraintSubType::Fixed: {
      const auto *fc = static_cast<const JPH::FixedConstraint *>(c);
      /* PointConstraintPart & RotationEulerConstraintPart both store world-space lambda. */
      out_lin_vec_w = fc->GetTotalLambdaPosition();
      out_ang_vec_w = fc->GetTotalLambdaRotation();
      break;
    }
    case JPH::EConstraintSubType::Point: {
      const auto *pc = static_cast<const JPH::PointConstraint *>(c);
      out_lin_vec_w = pc->GetTotalLambdaPosition();
      break;
    }
    case JPH::EConstraintSubType::Hinge: {
      const auto *hc = static_cast<const JPH::HingeConstraint *>(c);
      out_lin_vec_w = hc->GetTotalLambdaPosition();
      const JPH::Vec3 h_w = (q1 * hc->GetLocalSpaceHingeAxis1()).Normalized();
      const JPH::Vec3 n_w = (q1 * hc->GetLocalSpaceNormalAxis1()).Normalized();
      const JPH::Vec3 b_w = h_w.Cross(n_w).Normalized();
      const auto lr = hc->GetTotalLambdaRotation();
      const float hinge_l = hc->GetTotalLambdaRotationLimits() + hc->GetTotalLambdaMotor();
      out_ang_vec_w = n_w * lr[0] + b_w * lr[1] + h_w * hinge_l;
      break;
    }
    case JPH::EConstraintSubType::Slider: {
      const auto *sc = static_cast<const JPH::SliderConstraint *>(c);
      /* Column 0 of c2b1 is slider axis; columns 1 & 2 are perpendicular constraint normals. */
      const JPH::Vec3 s_w = (q1 * c2b1.GetAxisX()).Normalized();
      const JPH::Vec3 n1_w = (q1 * c2b1.GetAxisY()).Normalized();
      const JPH::Vec3 n2_w = (q1 * c2b1.GetAxisZ()).Normalized();
      const auto lp = sc->GetTotalLambdaPosition();
      const float slide_l = sc->GetTotalLambdaPositionLimits() + sc->GetTotalLambdaMotor();
      out_lin_vec_w = n1_w * lp[0] + n2_w * lp[1] + s_w * slide_l;
      out_ang_vec_w = sc->GetTotalLambdaRotation();
      break;
    }
    case JPH::EConstraintSubType::SixDOF: {
      const auto *sd = static_cast<const JPH::SixDOFConstraint *>(c);
      const JPH::Quat q_cs1 = q1 * c2b1.GetQuaternion();
      const JPH::Quat q_cs2 = q2 * c2b2.GetQuaternion();
      const bool tx_locked = sd->IsFixedAxis(JPH::SixDOFConstraintSettings::TranslationX) &&
                             sd->IsFixedAxis(JPH::SixDOFConstraintSettings::TranslationY) &&
                             sd->IsFixedAxis(JPH::SixDOFConstraintSettings::TranslationZ);
      const JPH::Vec3 pos_l = sd->GetTotalLambdaPosition();
      const JPH::Vec3 mot_t_w = q_cs1 * sd->GetTotalLambdaMotorTranslation();
      out_lin_vec_w = (tx_locked ? pos_l : (q_cs1 * pos_l)) + mot_t_w;

      const bool rx_locked = sd->IsFixedAxis(JPH::SixDOFConstraintSettings::RotationX) &&
                             sd->IsFixedAxis(JPH::SixDOFConstraintSettings::RotationY) &&
                             sd->IsFixedAxis(JPH::SixDOFConstraintSettings::RotationZ);
      const JPH::Vec3 rot_l = sd->GetTotalLambdaRotation();
      const JPH::Vec3 mot_r_w = q_cs2 * sd->GetTotalLambdaMotorRotation();
      out_ang_vec_w = (rx_locked ? rot_l : (q_cs1 * rot_l)) + mot_r_w;
      break;
    }
    default:
      break;
  }
}

static void sync_constraint_motor_limits(ConstraintRecord &cr, float sub_dt)
{
  if (!cr.constraint || (!cr.motor_lin_enabled && !cr.motor_ang_enabled)) {
    return;
  }
  const float inv_dt = 1.0f / std::max(1.0e-6f, sub_dt);
  JPH::TwoBodyConstraint *c = cr.constraint.GetPtr();
  switch (c->GetSubType()) {
    case JPH::EConstraintSubType::Hinge: {
      auto *hc = static_cast<JPH::HingeConstraint *>(c);
      if (cr.motor_ang_enabled) {
        const float max_t = std::max(0.0f, cr.motor_ang_max_impulse) * inv_dt;
        hc->GetMotorSettings().SetTorqueLimit(max_t);
        hc->SetMotorState(max_t > 0.0f ? JPH::EMotorState::Velocity : JPH::EMotorState::Off);
      }
      break;
    }
    case JPH::EConstraintSubType::Slider: {
      auto *sc = static_cast<JPH::SliderConstraint *>(c);
      if (cr.motor_lin_enabled) {
        const float max_f = std::max(0.0f, cr.motor_lin_max_impulse) * inv_dt;
        sc->GetMotorSettings().SetForceLimit(max_f);
        sc->SetMotorState(max_f > 0.0f ? JPH::EMotorState::Velocity : JPH::EMotorState::Off);
      }
      break;
    }
    case JPH::EConstraintSubType::SixDOF: {
      auto *sd = static_cast<JPH::SixDOFConstraint *>(c);
      if (cr.motor_lin_enabled) {
        const float max_f = std::max(0.0f, cr.motor_lin_max_impulse) * inv_dt;
        sd->GetMotorSettings(JPH::SixDOFConstraintSettings::TranslationX).SetForceLimit(max_f);
        sd->SetMotorState(JPH::SixDOFConstraintSettings::TranslationX,
                          max_f > 0.0f ? JPH::EMotorState::Velocity : JPH::EMotorState::Off);
      }
      if (cr.motor_ang_enabled) {
        const auto ax = static_cast<JPH::SixDOFConstraintSettings::EAxis>(cr.motor_ang_sixdof_axis);
        const float max_t = std::max(0.0f, cr.motor_ang_max_impulse) * inv_dt;
        sd->GetMotorSettings(ax).SetTorqueLimit(max_t);
        sd->SetMotorState(ax, max_t > 0.0f ? JPH::EMotorState::Velocity : JPH::EMotorState::Off);
      }
      break;
    }
    default:
      break;
  }
}

}  // namespace

struct AngeloJoltWorld {
  std::mutex world_mutex;
  AngeloBPLayerInterface bp_layer_iface;
  AngeloObjectVsBPLayerFilter obj_vs_bp_filter;
  AngeloObjectLayerPairFilter obj_pair_filter;
  AngeloContactListener contact_listener;

  std::unique_ptr<JPH::TempAllocatorImplWithMallocFallback> temp_allocator;
  std::unique_ptr<JPH::JobSystemThreadPool> job_system;
  std::unique_ptr<JPH::PhysicsSystem> physics_system;

  std::vector<JPH::RefConst<JPH::Shape>> shapes;
  std::vector<int32_t> shape_types;
  std::vector<uint8_t> shape_fallbacks;
  std::vector<BodyRecord> bodies;
  std::vector<uint32_t> body_masks;
  std::vector<ConstraintRecord> constraints;
  std::vector<uint64_t> disabled_pairs;
  std::vector<GracePair> grace_pairs;
  bool disabled_pairs_dirty = false;
  bool broadphase_optimized = false;
  int32_t num_threads = 1;
  int32_t max_body_pairs = 0;
  int32_t max_contact_constraints = 0;

  void rebuild_disabled_pairs()
  {
    disabled_pairs.clear();
    for (const auto &c : constraints) {
      if (c.disable_collisions && !c.broken && c.pair_key != 0) {
        disabled_pairs.push_back(c.pair_key);
      }
    }
    for (const auto &gp : grace_pairs) {
      if (gp.substeps_left > 0 && gp.key != 0) {
        disabled_pairs.push_back(gp.key);
      }
    }
    std::sort(disabled_pairs.begin(), disabled_pairs.end());
    disabled_pairs.erase(std::unique(disabled_pairs.begin(), disabled_pairs.end()),
                         disabled_pairs.end());
    disabled_pairs_dirty = false;
  }
};

extern "C" {

ANGELO_JOLT_API int32_t angelo_jolt_query_backend(AngeloJoltBackendInfo *out_info)
{
  try {
    if (!out_info) {
      return -1;
    }
    ensure_jolt_initialized();
    std::memset(out_info, 0, sizeof(*out_info));
    out_info->available = 1;
    out_info->abi_version = ANGELO_JOLT_ABI_VERSION;
    out_info->version_major = JPH_VERSION_MAJOR;
    out_info->version_minor = JPH_VERSION_MINOR;
    out_info->version_patch = JPH_VERSION_PATCH;
#ifdef JPH_DOUBLE_PRECISION
    out_info->double_precision = 1;
#else
    out_info->double_precision = 0;
#endif
#ifdef JPH_CROSS_PLATFORM_DETERMINISTIC
    out_info->deterministic = 1;
#else
    out_info->deterministic = 0;
#endif
    const unsigned hw = std::thread::hardware_concurrency();
    out_info->cpu_threads = static_cast<int32_t>(std::max(1u, hw));
    out_info->max_bodies_supported = 65536;
    out_info->world_desc_size = static_cast<int32_t>(sizeof(AngeloJoltWorldDesc));
    out_info->body_desc_size = static_cast<int32_t>(sizeof(AngeloJoltBodyDesc));
    out_info->constraint_desc_size = static_cast<int32_t>(sizeof(AngeloJoltConstraintDesc));
    out_info->step_stats_size = static_cast<int32_t>(sizeof(AngeloJoltStepStats));
    const char *cfg = JPH::GetConfigurationString();
    if (cfg) {
      std::snprintf(out_info->config_string, sizeof(out_info->config_string), "%s", cfg);
    }
    return 0;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API AngeloJoltWorld *angelo_jolt_world_create(const AngeloJoltWorldDesc *desc)
{
  try {
    ensure_jolt_initialized();
    auto w = std::make_unique<AngeloJoltWorld>();

    const int32_t max_bodies = std::clamp(
        (desc && desc->max_bodies > 0) ? desc->max_bodies : 16384, 64, 65536);
    const int32_t max_pairs = std::clamp(
        (desc && desc->max_body_pairs > 0) ? desc->max_body_pairs : std::max(2048, max_bodies * 8),
        1024,
        524288);
    const int32_t max_contacts = std::clamp(
        (desc && desc->max_contact_constraints > 0) ? desc->max_contact_constraints
                                                    : std::max(1024, max_bodies * 4),
        1024,
        262144);
    w->max_body_pairs = max_pairs;
    w->max_contact_constraints = max_contacts;

    const unsigned hw = std::max(1u, std::thread::hardware_concurrency());
    const int32_t requested_threads = (desc && desc->num_threads > 0)
                                          ? desc->num_threads
                                          : static_cast<int32_t>(hw);
    const int32_t worker_threads = std::clamp(requested_threads - 1, 0, 63);
    w->num_threads = worker_threads + 1;

    w->temp_allocator = std::make_unique<JPH::TempAllocatorImplWithMallocFallback>(32u * 1024u * 1024u);
    w->job_system = std::make_unique<JPH::JobSystemThreadPool>(
        JPH::cMaxPhysicsJobs, JPH::cMaxPhysicsBarriers, worker_threads);
    w->physics_system = std::make_unique<JPH::PhysicsSystem>();
    w->physics_system->Init(static_cast<JPH::uint>(max_bodies),
                            0,
                            static_cast<JPH::uint>(max_pairs),
                            static_cast<JPH::uint>(max_contacts),
                            w->bp_layer_iface,
                            w->obj_vs_bp_filter,
                            w->obj_pair_filter);

    JPH::PhysicsSettings ps = w->physics_system->GetPhysicsSettings();
    if (desc) {
      if (desc->num_velocity_steps > 0) {
        ps.mNumVelocitySteps = static_cast<JPH::uint>(std::clamp(desc->num_velocity_steps, 1, 64));
      }
      if (desc->num_position_steps > 0) {
        ps.mNumPositionSteps = static_cast<JPH::uint>(std::clamp(desc->num_position_steps, 1, 32));
      }
      ps.mAllowSleeping = (desc->allow_sleeping != 0);
      if (desc->baumgarte > 0.0f && std::isfinite(desc->baumgarte)) {
        ps.mBaumgarte = std::clamp(desc->baumgarte, 0.01f, 0.8f);
      }
      if (desc->speculative_contact_distance > 0.0f &&
          std::isfinite(desc->speculative_contact_distance))
      {
        ps.mSpeculativeContactDistance = std::clamp(desc->speculative_contact_distance, 1.0e-4f, 0.25f);
      }
      if (desc->min_velocity_for_restitution >= 0.0f &&
          std::isfinite(desc->min_velocity_for_restitution))
      {
        ps.mMinVelocityForRestitution = desc->min_velocity_for_restitution;
      }
      if (desc->sleep_velocity_threshold > 0.0f && std::isfinite(desc->sleep_velocity_threshold)) {
        ps.mPointVelocitySleepThreshold = std::clamp(desc->sleep_velocity_threshold, 1.0e-4f, 5.0f);
      }
    }
    w->physics_system->SetPhysicsSettings(ps);

    if (desc) {
      w->physics_system->SetGravity(JPH::Vec3(
          std::isfinite(desc->gravity[0]) ? desc->gravity[0] : 0.0f,
          std::isfinite(desc->gravity[1]) ? desc->gravity[1] : 0.0f,
          std::isfinite(desc->gravity[2]) ? desc->gravity[2] : -9.80665f));
    }
    else {
      w->physics_system->SetGravity(JPH::Vec3(0.0f, 0.0f, -9.80665f));
    }

    w->contact_listener.body_masks = &w->body_masks;
    w->contact_listener.disabled_pairs = &w->disabled_pairs;
    w->physics_system->SetContactListener(&w->contact_listener);

    return w.release();
  }
  catch (...) {
    return nullptr;
  }
}

ANGELO_JOLT_API void angelo_jolt_world_destroy(AngeloJoltWorld *world)
{
  if (!world) {
    return;
  }
  try {
    {
      std::lock_guard<std::mutex> lock(world->world_mutex);
      if (world->physics_system) {
        world->physics_system->SetContactListener(nullptr);
        for (auto &c : world->constraints) {
          if (c.constraint) {
            world->physics_system->RemoveConstraint(c.constraint.GetPtr());
            c.constraint = nullptr;
          }
        }
        JPH::BodyInterface &bi = world->physics_system->GetBodyInterfaceNoLock();
        for (const auto &b : world->bodies) {
          if (!b.id.IsInvalid()) {
            bi.RemoveBody(b.id);
            bi.DestroyBody(b.id);
          }
        }
      }
      world->constraints.clear();
      world->bodies.clear();
      world->shapes.clear();
    }
    delete world;
  }
  catch (...) {
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_shape_create_box(
    AngeloJoltWorld *world, float hx, float hy, float hz, float convex_radius)
{
  try {
    if (!world) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    hx = std::max(kMinDim, std::isfinite(hx) ? std::abs(hx) : kMinDim);
    hy = std::max(kMinDim, std::isfinite(hy) ? std::abs(hy) : kMinDim);
    hz = std::max(kMinDim, std::isfinite(hz) ? std::abs(hz) : kMinDim);
    const float cr = std::min(
        std::max(0.0f, std::isfinite(convex_radius) ? convex_radius : 0.0f),
        0.25f * std::min({hx, hy, hz}));
    JPH::BoxShapeSettings settings(JPH::Vec3(hx, hy, hz), cr);
    auto res = settings.Create();
    if (res.HasError()) {
      return -2;
    }
    const int32_t id = static_cast<int32_t>(world->shapes.size());
    world->shapes.push_back(res.Get());
    world->shape_types.push_back(ANGELO_JOLT_SHAPE_BOX);
    world->shape_fallbacks.push_back(0);
    return id;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_shape_create_sphere(AngeloJoltWorld *world, float radius)
{
  try {
    if (!world) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    radius = std::max(kMinDim, std::isfinite(radius) ? std::abs(radius) : kMinDim);
    JPH::SphereShapeSettings settings(radius);
    auto res = settings.Create();
    if (res.HasError()) {
      return -2;
    }
    const int32_t id = static_cast<int32_t>(world->shapes.size());
    world->shapes.push_back(res.Get());
    world->shape_types.push_back(ANGELO_JOLT_SHAPE_SPHERE);
    world->shape_fallbacks.push_back(0);
    return id;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_shape_create_capsule(
    AngeloJoltWorld *world, float radius, float half_cylinder_height)
{
  try {
    if (!world) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    radius = std::max(kMinDim, std::isfinite(radius) ? std::abs(radius) : kMinDim);
    half_cylinder_height = std::max(
        0.0f, std::isfinite(half_cylinder_height) ? std::abs(half_cylinder_height) : 0.0f);
    if (half_cylinder_height < 1.0e-5f) {
      JPH::SphereShapeSettings ss(radius);
      auto sr = ss.Create();
      if (sr.HasError()) {
        return -2;
      }
      const int32_t id = static_cast<int32_t>(world->shapes.size());
      world->shapes.push_back(sr.Get());
      world->shape_types.push_back(ANGELO_JOLT_SHAPE_SPHERE);
      world->shape_fallbacks.push_back(0);
      return id;
    }
    /* Jolt capsules are Y-up; rotate +90 deg around X to align with Blender Z-up. */
    JPH::CapsuleShapeSettings inner(half_cylinder_height, radius);
    auto ir = inner.Create();
    if (ir.HasError()) {
      return -2;
    }
    JPH::RotatedTranslatedShapeSettings rt(
        JPH::Vec3::sZero(), JPH::Quat::sRotation(JPH::Vec3::sAxisX(), 0.5f * kPi), ir.Get());
    auto res = rt.Create();
    if (res.HasError()) {
      return -3;
    }
    const int32_t id = static_cast<int32_t>(world->shapes.size());
    world->shapes.push_back(res.Get());
    world->shape_types.push_back(ANGELO_JOLT_SHAPE_CAPSULE);
    world->shape_fallbacks.push_back(0);
    return id;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_shape_create_cylinder(
    AngeloJoltWorld *world, float radius, float half_height, float convex_radius)
{
  try {
    if (!world) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    radius = std::max(kMinDim, std::isfinite(radius) ? std::abs(radius) : kMinDim);
    half_height = std::max(kMinDim, std::isfinite(half_height) ? std::abs(half_height) : kMinDim);
    const float cr = std::min(
        std::max(0.0f, std::isfinite(convex_radius) ? convex_radius : 0.0f),
        0.25f * std::min(radius, half_height));
    JPH::CylinderShapeSettings inner(half_height, radius, cr);
    auto ir = inner.Create();
    if (ir.HasError()) {
      return -2;
    }
    JPH::RotatedTranslatedShapeSettings rt(
        JPH::Vec3::sZero(), JPH::Quat::sRotation(JPH::Vec3::sAxisX(), 0.5f * kPi), ir.Get());
    auto res = rt.Create();
    if (res.HasError()) {
      return -3;
    }
    const int32_t id = static_cast<int32_t>(world->shapes.size());
    world->shapes.push_back(res.Get());
    world->shape_types.push_back(ANGELO_JOLT_SHAPE_CYLINDER);
    world->shape_fallbacks.push_back(0);
    return id;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_shape_create_cone(
    AngeloJoltWorld *world, float radius, float height, float convex_radius)
{
  try {
    if (!world) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    radius = std::max(kMinDim, std::isfinite(radius) ? std::abs(radius) : kMinDim);
    height = std::max(2.0f * kMinDim, std::isfinite(height) ? std::abs(height) : 2.0f * kMinDim);
    constexpr int kSegs = 24;
    JPH::Array<JPH::Vec3> pts;
    pts.reserve(kSegs + 1);
    const float hz = 0.5f * height;
    pts.push_back(JPH::Vec3(0.0f, 0.0f, hz));
    for (int i = 0; i < kSegs; ++i) {
      const float a = (2.0f * kPi * static_cast<float>(i)) / static_cast<float>(kSegs);
      pts.push_back(JPH::Vec3(radius * std::cos(a), radius * std::sin(a), -hz));
    }
    const float cr = std::min(
        std::max(0.0f, std::isfinite(convex_radius) ? convex_radius : 0.0f),
        0.2f * std::min(radius, hz));
    JPH::ConvexHullShapeSettings settings(pts, cr);
    auto res = settings.Create();
    uint8_t fallback = 0;
    JPH::RefConst<JPH::Shape> shape = nullptr;
    if (!res.HasError()) {
      shape = res.Get();
    }
    else {
      fallback = 1;
      JPH::CylinderShapeSettings inner(hz, radius, cr);
      auto ir = inner.Create();
      if (!ir.HasError()) {
        JPH::RotatedTranslatedShapeSettings rt(
            JPH::Vec3::sZero(), JPH::Quat::sRotation(JPH::Vec3::sAxisX(), 0.5f * kPi), ir.Get());
        auto rtr = rt.Create();
        if (!rtr.HasError()) {
          shape = rtr.Get();
        }
      }
    }
    if (!shape) {
      return -2;
    }
    const int32_t id = static_cast<int32_t>(world->shapes.size());
    world->shapes.push_back(shape);
    world->shape_types.push_back(ANGELO_JOLT_SHAPE_CONE);
    world->shape_fallbacks.push_back(fallback);
    return id;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_shape_create_convex_hull(
    AngeloJoltWorld *world, const float *verts_xyz, int32_t num_verts, float convex_radius)
{
  try {
    if (!world || !verts_xyz || num_verts <= 0) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    JPH::Array<JPH::Vec3> pts;
    pts.reserve(static_cast<size_t>(num_verts));
    float mn[3] = {1.0e30f, 1.0e30f, 1.0e30f};
    float mx[3] = {-1.0e30f, -1.0e30f, -1.0e30f};
    for (int32_t i = 0; i < num_verts; ++i) {
      const float x = verts_xyz[i * 3 + 0];
      const float y = verts_xyz[i * 3 + 1];
      const float z = verts_xyz[i * 3 + 2];
      if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) {
        continue;
      }
      pts.push_back(JPH::Vec3(x, y, z));
      mn[0] = std::min(mn[0], x);
      mn[1] = std::min(mn[1], y);
      mn[2] = std::min(mn[2], z);
      mx[0] = std::max(mx[0], x);
      mx[1] = std::max(mx[1], y);
      mx[2] = std::max(mx[2], z);
    }
    JPH::RefConst<JPH::Shape> shape = nullptr;
    uint8_t fallback = 0;
    if (pts.size() >= 4) {
      const float min_span = std::min({mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2]});
      const float cr = std::min(
          std::max(0.0f, std::isfinite(convex_radius) ? convex_radius : 0.0f),
          std::max(0.0f, 0.2f * min_span));
      if (min_span >= 1.0e-4f) {
        JPH::ConvexHullShapeSettings settings(pts, cr);
        settings.mHullTolerance = 1.0e-4f;
        auto res = settings.Create();
        if (!res.HasError()) {
          shape = res.Get();
        }
      }
    }
    if (!shape) {
      fallback = 1;
      shape = build_fallback_box_from_verts(verts_xyz, num_verts, convex_radius);
    }
    if (!shape) {
      return -2;
    }
    const int32_t id = static_cast<int32_t>(world->shapes.size());
    world->shapes.push_back(shape);
    world->shape_types.push_back(ANGELO_JOLT_SHAPE_CONVEX_HULL);
    world->shape_fallbacks.push_back(fallback);
    return id;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_shape_create_static_mesh(
    AngeloJoltWorld *world,
    const float *verts_xyz,
    int32_t num_verts,
    const int32_t *tris_idx,
    int32_t num_tris)
{
  try {
    if (!world || !verts_xyz || num_verts <= 0 || !tris_idx || num_tris <= 0) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    JPH::VertexList vlist;
    vlist.reserve(static_cast<size_t>(num_verts));
    for (int32_t i = 0; i < num_verts; ++i) {
      const float x = std::isfinite(verts_xyz[i * 3 + 0]) ? verts_xyz[i * 3 + 0] : 0.0f;
      const float y = std::isfinite(verts_xyz[i * 3 + 1]) ? verts_xyz[i * 3 + 1] : 0.0f;
      const float z = std::isfinite(verts_xyz[i * 3 + 2]) ? verts_xyz[i * 3 + 2] : 0.0f;
      vlist.push_back(JPH::Float3(x, y, z));
    }
    JPH::IndexedTriangleList tlist;
    tlist.reserve(static_cast<size_t>(num_tris));
    for (int32_t t = 0; t < num_tris; ++t) {
      const int32_t i0 = tris_idx[t * 3 + 0];
      const int32_t i1 = tris_idx[t * 3 + 1];
      const int32_t i2 = tris_idx[t * 3 + 2];
      if (i0 < 0 || i1 < 0 || i2 < 0 || i0 >= num_verts || i1 >= num_verts || i2 >= num_verts) {
        continue;
      }
      if (i0 == i1 || i1 == i2 || i2 == i0) {
        continue;
      }
      const JPH::Vec3 p0(vlist[i0].x, vlist[i0].y, vlist[i0].z);
      const JPH::Vec3 p1(vlist[i1].x, vlist[i1].y, vlist[i1].z);
      const JPH::Vec3 p2(vlist[i2].x, vlist[i2].y, vlist[i2].z);
      if ((p1 - p0).Cross(p2 - p0).LengthSq() < 1.0e-12f) {
        continue;
      }
      tlist.push_back(JPH::IndexedTriangle(
          static_cast<JPH::uint32>(i0),
          static_cast<JPH::uint32>(i1),
          static_cast<JPH::uint32>(i2)));
    }
    JPH::RefConst<JPH::Shape> shape = nullptr;
    uint8_t fallback = 0;
    if (!tlist.empty()) {
      JPH::MeshShapeSettings settings(std::move(vlist), std::move(tlist));
      auto res = settings.Create();
      if (!res.HasError()) {
        shape = res.Get();
      }
    }
    if (!shape) {
      fallback = 1;
      shape = build_fallback_box_from_verts(verts_xyz, num_verts, 0.005f);
    }
    if (!shape) {
      return -2;
    }
    const int32_t id = static_cast<int32_t>(world->shapes.size());
    world->shapes.push_back(shape);
    world->shape_types.push_back(ANGELO_JOLT_SHAPE_STATIC_MESH);
    world->shape_fallbacks.push_back(fallback);
    return id;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_shape_create_compound(
    AngeloJoltWorld *world,
    const int32_t *sub_shape_ids,
    const float *sub_pos_xyz,
    const float *sub_rot_wxyz,
    int32_t num_subs)
{
  try {
    if (!world || !sub_shape_ids || num_subs <= 0) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    JPH::StaticCompoundShapeSettings settings;
    int added = 0;
    uint8_t any_fallback = 0;
    for (int32_t i = 0; i < num_subs; ++i) {
      const int32_t sid = sub_shape_ids[i];
      if (sid < 0 || sid >= static_cast<int32_t>(world->shapes.size())) {
        continue;
      }
      const JPH::Vec3 pos = sub_pos_xyz
                                ? JPH::Vec3(std::isfinite(sub_pos_xyz[i * 3 + 0]) ? sub_pos_xyz[i * 3 + 0] : 0.0f,
                                            std::isfinite(sub_pos_xyz[i * 3 + 1]) ? sub_pos_xyz[i * 3 + 1] : 0.0f,
                                            std::isfinite(sub_pos_xyz[i * 3 + 2]) ? sub_pos_xyz[i * 3 + 2] : 0.0f)
                                : JPH::Vec3::sZero();
      const JPH::Quat rot = sub_rot_wxyz ? jolt_quat_from_wxyz(&sub_rot_wxyz[i * 4])
                                         : JPH::Quat::sIdentity();
      settings.AddShape(pos, rot, world->shapes[sid].GetPtr());
      if (sid < static_cast<int32_t>(world->shape_fallbacks.size()) && world->shape_fallbacks[sid]) {
        any_fallback = 1;
      }
      ++added;
    }
    if (added == 0) {
      return -2;
    }
    auto res = settings.Create(*world->temp_allocator);
    if (res.HasError()) {
      return -3;
    }
    const int32_t id = static_cast<int32_t>(world->shapes.size());
    world->shapes.push_back(res.Get());
    world->shape_types.push_back(ANGELO_JOLT_SHAPE_COMPOUND);
    world->shape_fallbacks.push_back(any_fallback);
    return id;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_shape_was_fallback(AngeloJoltWorld *world, int32_t shape_id)
{
  try {
    if (!world || shape_id < 0) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    if (shape_id >= static_cast<int32_t>(world->shape_fallbacks.size())) {
      return -1;
    }
    return static_cast<int32_t>(world->shape_fallbacks[shape_id]);
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_add_body(
    AngeloJoltWorld *world, const AngeloJoltBodyDesc *desc)
{
  try {
    if (!world || !desc) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    if (desc->shape_id < 0 || desc->shape_id >= static_cast<int32_t>(world->shapes.size())) {
      return -2;
    }
    JPH::RefConst<JPH::Shape> shape = world->shapes[desc->shape_id];
    if (!shape) {
      return -3;
    }

    JPH::EMotionType mt = JPH::EMotionType::Static;
    JPH::ObjectLayer layer = Layers::NON_MOVING;
    if (desc->motion_type == ANGELO_JOLT_MOTION_DYNAMIC) {
      mt = JPH::EMotionType::Dynamic;
      layer = Layers::MOVING;
      if (shape->MustBeStatic()) {
        const JPH::AABox b = shape->GetLocalBounds();
        const JPH::Vec3 he = JPH::Vec3::sMax(b.GetExtent(), JPH::Vec3::sReplicate(kMinDim));
        const JPH::Vec3 c = b.GetCenter();
        const float cr = std::min(0.005f, 0.25f * std::min({he.GetX(), he.GetY(), he.GetZ()}));
        JPH::BoxShapeSettings bs(he, cr);
        auto br = bs.Create();
        if (!br.HasError()) {
          if (c.LengthSq() > 1.0e-10f) {
            JPH::RotatedTranslatedShapeSettings rt(c, JPH::Quat::sIdentity(), br.Get());
            auto rtr = rt.Create();
            shape = rtr.HasError() ? br.Get() : rtr.Get();
          }
          else {
            shape = br.Get();
          }
        }
      }
    }
    else if (desc->motion_type == ANGELO_JOLT_MOTION_KINEMATIC) {
      mt = JPH::EMotionType::Kinematic;
      layer = Layers::MOVING;
    }

    const JPH::RVec3 pos = make_rvec3(desc->pos[0], desc->pos[1], desc->pos[2]);
    const JPH::Quat rot = jolt_quat_from_wxyz(desc->rot_wxyz);

    JPH::BodyCreationSettings bcs(shape, pos, rot, mt, layer);
    bcs.mMotionQuality = (desc->use_ccd && mt == JPH::EMotionType::Dynamic)
                             ? JPH::EMotionQuality::LinearCast
                             : JPH::EMotionQuality::Discrete;
    bcs.mAllowSleeping = (desc->allow_sleeping != 0);
    bcs.mAllowedDOFs = map_allowed_dofs(desc->allowed_dofs);
    bcs.mFriction = std::clamp(std::isfinite(desc->friction) ? desc->friction : 0.5f, 0.0f, 10.0f);
    bcs.mRestitution = std::clamp(
        std::isfinite(desc->restitution) ? desc->restitution : 0.0f, 0.0f, 1.0f);
    bcs.mLinearDamping = std::clamp(
        std::isfinite(desc->linear_damping) ? desc->linear_damping : 0.04f, 0.0f, 1.0f);
    bcs.mAngularDamping = std::clamp(
        std::isfinite(desc->angular_damping) ? desc->angular_damping : 0.1f, 0.0f, 1.0f);
    bcs.mGravityFactor = std::isfinite(desc->gravity_factor) ? desc->gravity_factor : 1.0f;
    bcs.mLinearVelocity = JPH::Vec3(
        std::isfinite(desc->lin_vel[0]) ? desc->lin_vel[0] : 0.0f,
        std::isfinite(desc->lin_vel[1]) ? desc->lin_vel[1] : 0.0f,
        std::isfinite(desc->lin_vel[2]) ? desc->lin_vel[2] : 0.0f);
    bcs.mAngularVelocity = JPH::Vec3(
        std::isfinite(desc->ang_vel[0]) ? desc->ang_vel[0] : 0.0f,
        std::isfinite(desc->ang_vel[1]) ? desc->ang_vel[1] : 0.0f,
        std::isfinite(desc->ang_vel[2]) ? desc->ang_vel[2] : 0.0f);

    float eff_mass = 0.0f;
    if (mt == JPH::EMotionType::Dynamic) {
      eff_mass = std::max(1.0e-4f, std::isfinite(desc->mass) ? desc->mass : 1.0f);
      bcs.mOverrideMassProperties = JPH::EOverrideMassProperties::CalculateInertia;
      bcs.mMassPropertiesOverride.mMass = eff_mass;
    }
    else if (mt == JPH::EMotionType::Kinematic) {
      /* Allow kinematic->dynamic transitions (rbo.kinematic keyframes) and kinematic MeshShape safely. */
      bcs.mAllowDynamicOrKinematic = true;
      if (shape->MustBeStatic()) {
        bcs.mOverrideMassProperties = JPH::EOverrideMassProperties::MassAndInertiaProvided;
        bcs.mMassPropertiesOverride.mMass = std::max(1.0e-4f, std::isfinite(desc->mass) ? desc->mass : 1.0f);
        bcs.mMassPropertiesOverride.mInertia = JPH::Mat44::sIdentity();
      }
      else {
        eff_mass = std::max(1.0e-4f, std::isfinite(desc->mass) ? desc->mass : 1.0f);
        bcs.mOverrideMassProperties = JPH::EOverrideMassProperties::CalculateInertia;
        bcs.mMassPropertiesOverride.mMass = eff_mass;
      }
    }

    const int32_t body_idx = static_cast<int32_t>(world->bodies.size());
    bcs.mUserData = static_cast<uint64_t>(body_idx);

    JPH::BodyInterface &bi = world->physics_system->GetBodyInterfaceNoLock();
    const JPH::EActivation act = (mt == JPH::EMotionType::Static || desc->start_asleep)
                                     ? JPH::EActivation::DontActivate
                                     : JPH::EActivation::Activate;
    const JPH::BodyID bid = bi.CreateAndAddBody(bcs, act);
    if (bid.IsInvalid()) {
      return -4;
    }

    BodyRecord rec;
    rec.id = bid;
    rec.shape_id = desc->shape_id;
    rec.motion_type = desc->motion_type;
    /* Preserve explicit 0 collision mask (all 20 Blender collision layers unchecked). */
    rec.collision_mask = desc->collision_mask;
    rec.mass = eff_mass;
    world->bodies.push_back(rec);
    world->body_masks.push_back(rec.collision_mask);
    world->broadphase_optimized = false;
    return body_idx;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_add_constraint(
    AngeloJoltWorld *world, const AngeloJoltConstraintDesc *desc)
{
  try {
    if (!world || !desc) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    const int32_t nb = static_cast<int32_t>(world->bodies.size());
    if (desc->body1_idx < 0 || desc->body1_idx >= nb || desc->body2_idx < 0 ||
        desc->body2_idx >= nb || desc->body1_idx == desc->body2_idx)
    {
      return -2;
    }

    const JPH::BodyLockInterfaceNoLock &bli = world->physics_system->GetBodyLockInterfaceNoLock();
    JPH::Body *b1 = bli.TryGetBody(world->bodies[desc->body1_idx].id);
    JPH::Body *b2 = bli.TryGetBody(world->bodies[desc->body2_idx].id);
    if (!b1 || !b2) {
      return -3;
    }
    if (!b1->IsDynamic() && !b2->IsDynamic()) {
      return -4;
    }

    const JPH::RVec3 pivot = make_rvec3(desc->pivot[0], desc->pivot[1], desc->pivot[2]);
    const JPH::Vec3 ax = safe_unit_vec(desc->axis_x, JPH::Vec3::sAxisX());
    /* Gram-Schmidt orthonormalization guarantees right-handed (ax, ay, az) even for parallel inputs. */
    JPH::Vec3 az_raw = safe_unit_vec(desc->axis_z, ax.GetNormalizedPerpendicular());
    JPH::Vec3 az = az_raw - ax * az_raw.Dot(ax);
    if (az.LengthSq() < 1.0e-8f) {
      az = ax.GetNormalizedPerpendicular();
    }
    else {
      az = az.Normalized();
    }
    JPH::Vec3 ay = az.Cross(ax);
    if (ay.LengthSq() < 1.0e-8f) {
      ay = ax.GetNormalizedPerpendicular();
      az = ax.Cross(ay).Normalized();
    }
    else {
      ay = ay.Normalized();
    }

    JPH::Ref<JPH::TwoBodyConstraint> con = nullptr;
    int32_t motor_ang_axis = static_cast<int32_t>(JPH::SixDOFConstraintSettings::RotationX);

    switch (desc->type) {
      case ANGELO_JOLT_CON_FIXED: {
        JPH::FixedConstraintSettings s;
        s.mSpace = JPH::EConstraintSpace::WorldSpace;
        s.mAutoDetectPoint = (desc->auto_detect_point != 0);
        s.mPoint1 = pivot;
        s.mPoint2 = pivot;
        s.mAxisX1 = ax;
        s.mAxisY1 = ay;
        s.mAxisX2 = ax;
        s.mAxisY2 = ay;
        con = s.Create(*b1, *b2);
        break;
      }
      case ANGELO_JOLT_CON_POINT: {
        JPH::PointConstraintSettings s;
        s.mSpace = JPH::EConstraintSpace::WorldSpace;
        s.mPoint1 = pivot;
        s.mPoint2 = pivot;
        con = s.Create(*b1, *b2);
        break;
      }
      case ANGELO_JOLT_CON_HINGE: {
        const bool is_lim = (desc->limit_mode[5] == 2);
        float lo = is_lim ? std::clamp(desc->limit_min[5], -kPi, kPi) : -kPi;
        float hi = is_lim ? std::clamp(desc->limit_max[5], -kPi, kPi) : kPi;
        if (hi < lo) {
          std::swap(lo, hi);
        }
        /* Jolt HingeConstraint requires lo <= 0 <= hi; route one-sided ranges to SixDOFConstraint. */
        if (is_lim && (lo > 0.0f || hi < 0.0f)) {
          JPH::SixDOFConstraintSettings s;
          s.mSpace = JPH::EConstraintSpace::WorldSpace;
          s.mPosition1 = pivot;
          s.mPosition2 = pivot;
          s.mAxisX1 = ax;
          s.mAxisY1 = ay;
          s.mAxisX2 = ax;
          s.mAxisY2 = ay;
          s.mSwingType = JPH::ESwingType::Pyramid;
          s.MakeFixedAxis(JPH::SixDOFConstraintSettings::TranslationX);
          s.MakeFixedAxis(JPH::SixDOFConstraintSettings::TranslationY);
          s.MakeFixedAxis(JPH::SixDOFConstraintSettings::TranslationZ);
          s.MakeFixedAxis(JPH::SixDOFConstraintSettings::RotationX);
          s.MakeFixedAxis(JPH::SixDOFConstraintSettings::RotationY);
          s.SetLimitedAxis(JPH::SixDOFConstraintSettings::RotationZ, lo, hi);
          motor_ang_axis = static_cast<int32_t>(JPH::SixDOFConstraintSettings::RotationZ);
          if (desc->motor_ang_enabled) {
            const float max_t = std::max(0.0f, desc->motor_ang_max_impulse) * 60.0f;
            s.mMotorSettings[JPH::SixDOFConstraintSettings::RotationZ].SetTorqueLimit(max_t);
          }
          auto *sd = static_cast<JPH::SixDOFConstraint *>(s.Create(*b1, *b2));
          if (sd && desc->motor_ang_enabled) {
            sd->SetMotorState(JPH::SixDOFConstraintSettings::RotationZ,
                              desc->motor_ang_max_impulse > 0.0f ? JPH::EMotorState::Velocity
                                                                 : JPH::EMotorState::Off);
            sd->SetTargetAngularVelocityCS(JPH::Vec3(0.0f, 0.0f, desc->motor_ang_target_vel));
          }
          con = sd;
          break;
        }
        JPH::HingeConstraintSettings s;
        s.mSpace = JPH::EConstraintSpace::WorldSpace;
        s.mPoint1 = pivot;
        s.mPoint2 = pivot;
        /* Blender hinge rotates around local Z axis. */
        s.mHingeAxis1 = az;
        s.mNormalAxis1 = ax;
        s.mHingeAxis2 = az;
        s.mNormalAxis2 = ax;
        if (is_lim) {
          s.mLimitsMin = lo;
          s.mLimitsMax = hi;
        }
        else if (desc->limit_mode[5] == 1) {
          s.mLimitsMin = 0.0f;
          s.mLimitsMax = 0.0f;
        }
        if (desc->motor_ang_enabled) {
          const float max_t = std::max(0.0f, desc->motor_ang_max_impulse) * 60.0f;
          s.mMotorSettings = JPH::MotorSettings(0.0f, 0.0f, 0.0f, max_t);
        }
        auto *hc = static_cast<JPH::HingeConstraint *>(s.Create(*b1, *b2));
        if (hc && desc->motor_ang_enabled) {
          hc->SetMotorState(desc->motor_ang_max_impulse > 0.0f ? JPH::EMotorState::Velocity
                                                               : JPH::EMotorState::Off);
          hc->SetTargetAngularVelocity(desc->motor_ang_target_vel);
        }
        con = hc;
        break;
      }
      case ANGELO_JOLT_CON_SLIDER: {
        const bool is_lim = (desc->limit_mode[0] == 2);
        float lo = is_lim ? desc->limit_min[0] : -FLT_MAX;
        float hi = is_lim ? desc->limit_max[0] : FLT_MAX;
        if (hi < lo) {
          std::swap(lo, hi);
        }
        /* Jolt SliderConstraint requires lo <= 0 <= hi; route one-sided ranges to SixDOFConstraint. */
        if (is_lim && (lo > 0.0f || hi < 0.0f)) {
          JPH::SixDOFConstraintSettings s;
          s.mSpace = JPH::EConstraintSpace::WorldSpace;
          s.mPosition1 = pivot;
          s.mPosition2 = pivot;
          s.mAxisX1 = ax;
          s.mAxisY1 = ay;
          s.mAxisX2 = ax;
          s.mAxisY2 = ay;
          s.mSwingType = JPH::ESwingType::Pyramid;
          s.SetLimitedAxis(JPH::SixDOFConstraintSettings::TranslationX, lo, hi);
          s.MakeFixedAxis(JPH::SixDOFConstraintSettings::TranslationY);
          s.MakeFixedAxis(JPH::SixDOFConstraintSettings::TranslationZ);
          s.MakeFixedAxis(JPH::SixDOFConstraintSettings::RotationX);
          s.MakeFixedAxis(JPH::SixDOFConstraintSettings::RotationY);
          s.MakeFixedAxis(JPH::SixDOFConstraintSettings::RotationZ);
          if (desc->motor_lin_enabled) {
            const float max_f = std::max(0.0f, desc->motor_lin_max_impulse) * 60.0f;
            s.mMotorSettings[JPH::SixDOFConstraintSettings::TranslationX].SetForceLimit(max_f);
          }
          auto *sd = static_cast<JPH::SixDOFConstraint *>(s.Create(*b1, *b2));
          if (sd && desc->motor_lin_enabled) {
            sd->SetMotorState(JPH::SixDOFConstraintSettings::TranslationX,
                              desc->motor_lin_max_impulse > 0.0f ? JPH::EMotorState::Velocity
                                                                 : JPH::EMotorState::Off);
            sd->SetTargetVelocityCS(JPH::Vec3(desc->motor_lin_target_vel, 0.0f, 0.0f));
          }
          con = sd;
          break;
        }
        JPH::SliderConstraintSettings s;
        s.mSpace = JPH::EConstraintSpace::WorldSpace;
        s.mAutoDetectPoint = (desc->auto_detect_point != 0);
        s.mPoint1 = pivot;
        s.mPoint2 = pivot;
        /* Blender slider moves along local X axis. */
        s.mSliderAxis1 = ax;
        s.mNormalAxis1 = ay;
        s.mSliderAxis2 = ax;
        s.mNormalAxis2 = ay;
        if (is_lim) {
          s.mLimitsMin = lo;
          s.mLimitsMax = hi;
        }
        else if (desc->limit_mode[0] == 1) {
          s.mLimitsMin = 0.0f;
          s.mLimitsMax = 0.0f;
        }
        if (desc->motor_lin_enabled) {
          const float max_f = std::max(0.0f, desc->motor_lin_max_impulse) * 60.0f;
          s.mMotorSettings = JPH::MotorSettings(0.0f, 0.0f, max_f, 0.0f);
        }
        auto *sc = static_cast<JPH::SliderConstraint *>(s.Create(*b1, *b2));
        if (sc && desc->motor_lin_enabled) {
          sc->SetMotorState(desc->motor_lin_max_impulse > 0.0f ? JPH::EMotorState::Velocity
                                                               : JPH::EMotorState::Off);
          sc->SetTargetVelocity(desc->motor_lin_target_vel);
        }
        con = sc;
        break;
      }
      case ANGELO_JOLT_CON_PISTON:
      case ANGELO_JOLT_CON_GENERIC:
      case ANGELO_JOLT_CON_GENERIC_SPRING:
      case ANGELO_JOLT_CON_MOTOR:
      default: {
        JPH::SixDOFConstraintSettings s;
        s.mSpace = JPH::EConstraintSpace::WorldSpace;
        s.mPosition1 = pivot;
        s.mPosition2 = pivot;
        s.mAxisX1 = ax;
        s.mAxisY1 = ay;
        s.mAxisX2 = ax;
        s.mAxisY2 = ay;
        s.mSwingType = JPH::ESwingType::Pyramid;

        for (int a = 0; a < 6; ++a) {
          const auto axis = static_cast<JPH::SixDOFConstraintSettings::EAxis>(a);
          const int mode = desc->limit_mode[a];
          if (mode == 1) {
            s.MakeFixedAxis(axis);
          }
          else if (mode == 2) {
            float lo = desc->limit_min[a];
            float hi = desc->limit_max[a];
            if (a >= 3) {
              lo = std::clamp(lo, -kPi, kPi);
              hi = std::clamp(hi, -kPi, kPi);
            }
            if (hi < lo) {
              std::swap(lo, hi);
            }
            s.SetLimitedAxis(axis, lo, hi);
          }
          else {
            s.MakeFreeAxis(axis);
          }
        }

        const bool is_spring = (desc->type == ANGELO_JOLT_CON_GENERIC_SPRING);
        if (is_spring) {
          for (int a = 0; a < 6; ++a) {
            if (desc->spring_enabled[a] && desc->spring_stiffness[a] > 0.0f) {
              const float k = desc->spring_stiffness[a];
              const float c = std::max(0.0f, desc->spring_damping[a]);
              s.mMotorSettings[a].mSpringSettings.mMode = JPH::ESpringMode::StiffnessAndDamping;
              s.mMotorSettings[a].mSpringSettings.mStiffness = k;
              s.mMotorSettings[a].mSpringSettings.mDamping = c;
              if (a < 3) {
                s.mMotorSettings[a].SetForceLimit(FLT_MAX);
              }
              else {
                s.mMotorSettings[a].SetTorqueLimit(FLT_MAX);
              }
            }
          }
        }

        if (desc->motor_lin_enabled) {
          const float max_f = std::max(0.0f, desc->motor_lin_max_impulse) * 60.0f;
          s.mMotorSettings[JPH::SixDOFConstraintSettings::TranslationX].SetForceLimit(max_f);
        }
        if (desc->motor_ang_enabled) {
          const float max_t = std::max(0.0f, desc->motor_ang_max_impulse) * 60.0f;
          s.mMotorSettings[JPH::SixDOFConstraintSettings::RotationX].SetTorqueLimit(max_t);
        }

        auto *sd = static_cast<JPH::SixDOFConstraint *>(s.Create(*b1, *b2));
        if (sd) {
          if (is_spring) {
            for (int a = 0; a < 6; ++a) {
              if (desc->spring_enabled[a] && desc->spring_stiffness[a] > 0.0f) {
                sd->SetMotorState(static_cast<JPH::SixDOFConstraintSettings::EAxis>(a),
                                  JPH::EMotorState::Position);
              }
            }
            sd->SetTargetPositionCS(JPH::Vec3::sZero());
            sd->SetTargetOrientationCS(JPH::Quat::sIdentity());
          }
          if (desc->motor_lin_enabled) {
            sd->SetMotorState(JPH::SixDOFConstraintSettings::TranslationX,
                              desc->motor_lin_max_impulse > 0.0f ? JPH::EMotorState::Velocity
                                                                 : JPH::EMotorState::Off);
            sd->SetTargetVelocityCS(JPH::Vec3(desc->motor_lin_target_vel, 0.0f, 0.0f));
          }
          if (desc->motor_ang_enabled) {
            sd->SetMotorState(JPH::SixDOFConstraintSettings::RotationX,
                              desc->motor_ang_max_impulse > 0.0f ? JPH::EMotorState::Velocity
                                                                 : JPH::EMotorState::Off);
            sd->SetTargetAngularVelocityCS(JPH::Vec3(desc->motor_ang_target_vel, 0.0f, 0.0f));
          }
        }
        con = sd;
        break;
      }
    }

    if (!con) {
      return -5;
    }

    world->physics_system->AddConstraint(con.GetPtr());

    ConstraintRecord rec;
    rec.constraint = con;
    rec.type = desc->type;
    rec.body1_idx = desc->body1_idx;
    rec.body2_idx = desc->body2_idx;
    rec.pair_key = pack_body_pair(static_cast<uint32_t>(desc->body1_idx),
                                  static_cast<uint32_t>(desc->body2_idx));
    rec.disable_collisions = (desc->disable_collisions != 0) || (desc->is_bond != 0);
    rec.is_bond = (desc->is_bond != 0);
    rec.breaking_impulse_ns = std::max(0.0f, std::isfinite(desc->breaking_impulse_ns) ? desc->breaking_impulse_ns : 0.0f);
    rec.breaking_force_n = std::max(0.0f, std::isfinite(desc->breaking_force_n) ? desc->breaking_force_n : 0.0f);
    rec.breaking_torque_nm = std::max(0.0f, std::isfinite(desc->breaking_torque_nm) ? desc->breaking_torque_nm : 0.0f);
    rec.motor_lin_enabled = (desc->motor_lin_enabled != 0);
    rec.motor_ang_enabled = (desc->motor_ang_enabled != 0);
    rec.motor_ang_sixdof_axis = motor_ang_axis;
    rec.motor_lin_max_impulse = std::max(0.0f, std::isfinite(desc->motor_lin_max_impulse) ? desc->motor_lin_max_impulse : 0.0f);
    rec.motor_ang_max_impulse = std::max(0.0f, std::isfinite(desc->motor_ang_max_impulse) ? desc->motor_ang_max_impulse : 0.0f);

    const int32_t con_idx = static_cast<int32_t>(world->constraints.size());
    world->constraints.push_back(std::move(rec));
    if (world->constraints.back().disable_collisions) {
      world->disabled_pairs_dirty = true;
    }
    return con_idx;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_optimize_broadphase(AngeloJoltWorld *world)
{
  try {
    if (!world || !world->physics_system) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    world->physics_system->OptimizeBroadPhase();
    world->broadphase_optimized = true;
    return 0;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_apply_body_impulse(
    AngeloJoltWorld *world,
    int32_t body_idx,
    const float impulse_xyz[3],
    const double *world_point_xyz_or_null)
{
  try {
    if (!world || !impulse_xyz) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    if (body_idx < 0 || body_idx >= static_cast<int32_t>(world->bodies.size())) {
      return -1;
    }
    const BodyRecord &rec = world->bodies[body_idx];
    if (rec.motion_type != ANGELO_JOLT_MOTION_DYNAMIC) {
      return 0;
    }
    const JPH::Vec3 imp(
        std::isfinite(impulse_xyz[0]) ? impulse_xyz[0] : 0.0f,
        std::isfinite(impulse_xyz[1]) ? impulse_xyz[1] : 0.0f,
        std::isfinite(impulse_xyz[2]) ? impulse_xyz[2] : 0.0f);
    if (imp.LengthSq() < 1.0e-12f) {
      return 0;
    }
    JPH::BodyInterface &bi = world->physics_system->GetBodyInterfaceNoLock();
    bi.ActivateBody(rec.id);
    if (world_point_xyz_or_null) {
      bi.AddImpulse(rec.id,
                    imp,
                    make_rvec3(world_point_xyz_or_null[0],
                               world_point_xyz_or_null[1],
                               world_point_xyz_or_null[2]));
    }
    else {
      bi.AddImpulse(rec.id, imp);
    }
    return 0;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_apply_radial_impulse(
    AngeloJoltWorld *world,
    const double center_xyz[3],
    float radius,
    float total_impulse_ns,
    float upward_lift)
{
  try {
    if (!world || !center_xyz || !std::isfinite(total_impulse_ns) ||
        std::abs(total_impulse_ns) < 1.0e-12f)
    {
      return 0;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    const float r_max = std::max(0.05f, std::isfinite(radius) ? radius : 1.0f);
    const JPH::RVec3 ctr = make_rvec3(center_xyz[0], center_xyz[1], center_xyz[2]);
    JPH::BodyInterface &bi = world->physics_system->GetBodyInterfaceNoLock();
    const JPH::BodyLockInterfaceNoLock &bli = world->physics_system->GetBodyLockInterfaceNoLock();

    std::vector<float> weights(world->bodies.size(), 0.0f);
    std::vector<float> radii(world->bodies.size(), 0.1f);
    std::vector<JPH::Vec3> dirs(world->bodies.size(), JPH::Vec3::sZero());
    std::vector<JPH::RVec3> coms(world->bodies.size(), JPH::RVec3::sZero());
    float w_sum = 0.0f;
    for (size_t i = 0; i < world->bodies.size(); ++i) {
      if (world->bodies[i].motion_type != ANGELO_JOLT_MOTION_DYNAMIC) {
        continue;
      }
      const JPH::RVec3 com = bi.GetCenterOfMassPosition(world->bodies[i].id);
      coms[i] = com;
      const JPH::Vec3 dv = JPH::Vec3(com - ctr);
      const float dist = dv.Length();
      const float fall = std::max(0.0f, 1.0f - dist / r_max);
      if (fall <= 0.0f) {
        continue;
      }
      JPH::Vec3 d = (dist > 1.0e-5f) ? (dv / dist) : JPH::Vec3(0.0f, 0.0f, 1.0f);
      if (std::isfinite(upward_lift) && std::abs(upward_lift) > 1.0e-6f) {
        const JPH::Vec3 lifted = d + JPH::Vec3(0.0f, 0.0f, upward_lift);
        if (lifted.LengthSq() > 1.0e-8f) {
          d = lifted.Normalized();
        }
      }
      float body_r = 0.1f;
      if (const JPH::Body *b = bli.TryGetBody(world->bodies[i].id)) {
        body_r = std::clamp(b->GetWorldSpaceBounds().GetExtent().Length() * 0.5f, 0.02f, 1.0f);
      }
      weights[i] = fall;
      radii[i] = body_r;
      dirs[i] = d;
      w_sum += fall;
    }
    if (w_sum <= 1.0e-8f) {
      return 0;
    }

    for (size_t i = 0; i < world->bodies.size(); ++i) {
      if (weights[i] <= 0.0f) {
        continue;
      }
      const float j_mag = total_impulse_ns * (weights[i] / w_sum);
      const JPH::Vec3 j_vec = dirs[i] * j_mag;
      bi.ActivateBody(world->bodies[i].id);
      /* Apply with an orthogonal lever arm scaled to body size so blasts induce realistic tumble. */
      JPH::Vec3 ref_down(0.0f, 0.0f, -1.0f);
      JPH::Vec3 perp = ref_down - dirs[i] * ref_down.Dot(dirs[i]);
      if (perp.LengthSq() < 1.0e-6f) {
        perp = dirs[i].GetNormalizedPerpendicular();
      }
      else {
        perp = perp.Normalized();
      }
      const JPH::RVec3 app_pt = coms[i] + JPH::RVec3(perp * (0.2f * radii[i]));
      bi.AddImpulse(world->bodies[i].id, j_vec, app_pt);
    }
    return 0;
  }
  catch (...) {
    return -99;
  }
}

ANGELO_JOLT_API int32_t angelo_jolt_step_frames(
    AngeloJoltWorld *world,
    int32_t frames,
    float frame_dt,
    int32_t substeps_per_frame,
    int32_t expected_num_bodies,
    int32_t expected_num_constraints,
    const int32_t *kin_indices,
    int32_t num_kin,
    const double *kin_pos_xyz,
    const float *kin_rot_wxyz,
    const int8_t *kin_active_flags,
    double *out_pos_xyz,
    float *out_rot_wxyz,
    int32_t *out_con_break_frame,
    AngeloJoltProgressFn progress_cb,
    void *progress_user_data,
    AngeloJoltStepStats *out_stats)
{
  try {
    if (!world || !world->physics_system || frames <= 0) {
      return -1;
    }
    std::lock_guard<std::mutex> lock(world->world_mutex);
    const int32_t nb = static_cast<int32_t>(world->bodies.size());
    const int32_t nc = static_cast<int32_t>(world->constraints.size());
    if ((expected_num_bodies >= 0 && expected_num_bodies != nb) ||
        (expected_num_constraints >= 0 && expected_num_constraints != nc))
    {
      return -2;
    }

    const auto t0 = std::chrono::steady_clock::now();

    if (!world->broadphase_optimized) {
      world->physics_system->OptimizeBroadPhase();
      world->broadphase_optimized = true;
    }
    if (world->disabled_pairs_dirty) {
      world->rebuild_disabled_pairs();
    }

    const float fdt = std::clamp(std::isfinite(frame_dt) ? frame_dt : (1.0f / 24.0f), 1.0e-4f, 0.25f);
    const int32_t substeps = std::clamp(substeps_per_frame, 1, 64);
    const float sub_dt = fdt / static_cast<float>(substeps);

    for (auto &cr : world->constraints) {
      sync_constraint_motor_limits(cr, sub_dt);
    }

    JPH::BodyInterface &bi = world->physics_system->GetBodyInterfaceNoLock();
    const JPH::BodyLockInterfaceNoLock &bli = world->physics_system->GetBodyLockInterfaceNoLock();

    bool has_breakable = false;
    for (const auto &c : world->constraints) {
      if (!c.broken &&
          (c.breaking_impulse_ns > 0.0f || c.breaking_force_n > 0.0f || c.breaking_torque_nm > 0.0f))
      {
        has_breakable = true;
        break;
      }
    }

    float max_speed = 0.0f;
    int32_t err_code = 0;
    int32_t failed_frame = -1;
    int32_t failed_substep = -1;
    int32_t frames_done = 0;
    int32_t total_substeps_done = 0;
    int32_t first_break = -1;
    int32_t last_break = -1;
    int32_t settled_frame = -1;
    int32_t cancelled = 0;
    int32_t rc = 0;

    for (int32_t f = 0; f < frames; ++f) {
      if (progress_cb && progress_cb(f, frames, progress_user_data) != 0) {
        cancelled = 1;
        rc = -20;
        break;
      }

      if (f > 0) {
        /* Reset per-frame accumulated impulses for substep-invariant breaking. */
        if (has_breakable) {
          for (auto &cr : world->constraints) {
            cr.frame_lin_imp = JPH::Vec3::sZero();
            cr.frame_ang_imp = JPH::Vec3::sZero();
          }
        }

        /* Handle animated rbo.kinematic transitions (kinematic <-> dynamic handoff). */
        if (num_kin > 0 && kin_indices && kin_active_flags) {
          const size_t frame_base = static_cast<size_t>(f) * static_cast<size_t>(num_kin);
          for (int32_t k = 0; k < num_kin; ++k) {
            const int32_t bi_idx = kin_indices[k];
            if (bi_idx < 0 || bi_idx >= nb) {
              continue;
            }
            const bool want_kin = (kin_active_flags[frame_base + static_cast<size_t>(k)] != 0);
            BodyRecord &brec = world->bodies[bi_idx];
            if (want_kin && brec.motion_type == ANGELO_JOLT_MOTION_DYNAMIC) {
              bi.SetMotionType(brec.id, JPH::EMotionType::Kinematic, JPH::EActivation::Activate);
              brec.motion_type = ANGELO_JOLT_MOTION_KINEMATIC;
            }
            else if (!want_kin && brec.motion_type == ANGELO_JOLT_MOTION_KINEMATIC) {
              /* Jolt preserves the body's kinematic velocity when switching back to Dynamic! */
              bi.SetMotionType(brec.id, JPH::EMotionType::Dynamic, JPH::EActivation::Activate);
              brec.motion_type = ANGELO_JOLT_MOTION_DYNAMIC;
            }
          }
        }

        /* Interpolate kinematic targets across substeps for smooth momentum transfer. */
        std::vector<JPH::RVec3> kin_prev_p;
        std::vector<JPH::Quat> kin_prev_q;
        if (num_kin > 0 && kin_indices && kin_pos_xyz && kin_rot_wxyz) {
          kin_prev_p.resize(static_cast<size_t>(num_kin));
          kin_prev_q.resize(static_cast<size_t>(num_kin));
          for (int32_t k = 0; k < num_kin; ++k) {
            const int32_t bi_idx = kin_indices[k];
            if (bi_idx >= 0 && bi_idx < nb) {
              bi.GetPositionAndRotation(world->bodies[bi_idx].id, kin_prev_p[k], kin_prev_q[k]);
            }
          }
        }

        for (int32_t s = 0; s < substeps; ++s) {
          if (num_kin > 0 && kin_indices && kin_pos_xyz && kin_rot_wxyz) {
            const float alpha = static_cast<float>(s + 1) / static_cast<float>(substeps);
            const size_t frame_base = static_cast<size_t>(f) * static_cast<size_t>(num_kin);
            for (int32_t k = 0; k < num_kin; ++k) {
              const int32_t bi_idx = kin_indices[k];
              if (bi_idx < 0 || bi_idx >= nb ||
                  world->bodies[bi_idx].motion_type != ANGELO_JOLT_MOTION_KINEMATIC)
              {
                continue;
              }
              const size_t off = frame_base + static_cast<size_t>(k);
              const JPH::RVec3 tgt_p = make_rvec3(
                  kin_pos_xyz[off * 3 + 0], kin_pos_xyz[off * 3 + 1], kin_pos_xyz[off * 3 + 2]);
              const JPH::Quat tgt_q = jolt_quat_from_wxyz(&kin_rot_wxyz[off * 4]);
              const JPH::RVec3 p_sub = kin_prev_p[k] + (tgt_p - kin_prev_p[k]) *
                                                           static_cast<JPH::Real>(alpha);
              JPH::Quat q_end = tgt_q;
              if (kin_prev_q[k].Dot(q_end) < 0.0f) {
                q_end = -q_end;
              }
              const JPH::Quat q_sub = kin_prev_q[k].SLERP(q_end, alpha);
              bi.MoveKinematic(world->bodies[bi_idx].id, p_sub, q_sub, sub_dt);
            }
          }

          /* Expire any post-snap grace pairs whose 1-substep separation window finished. */
          if (!world->grace_pairs.empty()) {
            bool expired = false;
            for (auto &gp : world->grace_pairs) {
              --gp.substeps_left;
              if (gp.substeps_left <= 0) {
                expired = true;
              }
            }
            if (expired) {
              world->grace_pairs.erase(
                  std::remove_if(world->grace_pairs.begin(),
                                 world->grace_pairs.end(),
                                 [](const GracePair &gp) { return gp.substeps_left <= 0; }),
                  world->grace_pairs.end());
              world->rebuild_disabled_pairs();
            }
          }

          const JPH::EPhysicsUpdateError uerr = world->physics_system->Update(
              sub_dt, 1, world->temp_allocator.get(), world->job_system.get());
          ++total_substeps_done;
          if (uerr != JPH::EPhysicsUpdateError::None) {
            err_code = static_cast<int32_t>(uerr);
            failed_frame = f;
            failed_substep = s;
            rc = -10;
            break;
          }

          if (has_breakable) {
            bool any_pair_changed = false;
            for (int32_t ci = 0; ci < nc; ++ci) {
              ConstraintRecord &cr = world->constraints[ci];
              if (cr.broken || !cr.constraint) {
                continue;
              }
              if (cr.breaking_impulse_ns <= 0.0f && cr.breaking_force_n <= 0.0f &&
                  cr.breaking_torque_nm <= 0.0f)
              {
                continue;
              }
              const JPH::Body *b1 = (cr.body1_idx >= 0 && cr.body1_idx < nb)
                                        ? bli.TryGetBody(world->bodies[cr.body1_idx].id)
                                        : nullptr;
              const JPH::Body *b2 = (cr.body2_idx >= 0 && cr.body2_idx < nb)
                                        ? bli.TryGetBody(world->bodies[cr.body2_idx].id)
                                        : nullptr;
              JPH::Vec3 lam_lin_w = JPH::Vec3::sZero();
              JPH::Vec3 lam_ang_w = JPH::Vec3::sZero();
              JPH::RVec3 anchor_w = JPH::RVec3::sZero();
              extract_constraint_lambdas(cr, b1, b2, lam_lin_w, lam_ang_w, anchor_w);

              const float prev_lin_mag = cr.frame_lin_imp.Length();
              const float prev_ang_mag = cr.frame_ang_imp.Length();
              cr.frame_lin_imp += lam_lin_w;
              cr.frame_ang_imp += lam_ang_w;
              const float acc_lin_mag = cr.frame_lin_imp.Length();
              const float acc_ang_mag = cr.frame_ang_imp.Length();

              /* Substep-invariant checks: per-frame impulse & frame-averaged force/torque. */
              const float frame_force_n = acc_lin_mag / fdt;
              const float frame_torque_nm = acc_ang_mag / fdt;
              const bool over_imp = (cr.breaking_impulse_ns > 0.0f &&
                                     (acc_lin_mag > cr.breaking_impulse_ns ||
                                      acc_ang_mag > cr.breaking_impulse_ns));
              const bool over_f = (cr.breaking_force_n > 0.0f && frame_force_n > cr.breaking_force_n);
              const bool over_t = (cr.breaking_torque_nm > 0.0f && frame_torque_nm > cr.breaking_torque_nm);
              if (over_imp || over_f || over_t) {
                cr.broken = true;
                cr.break_frame = f;
                cr.constraint->SetEnabled(false);
                if (first_break < 0) {
                  first_break = f;
                }
                last_break = f;

                /* Release excess linear & angular impulse at the shared world anchor so
                 * total linear AND angular momentum are conserved (dP = 0, dL = 0). */
                const float lam_p = lam_lin_w.Length();
                float lin_frame_cap = acc_lin_mag;
                if (cr.breaking_impulse_ns > 0.0f) {
                  lin_frame_cap = std::min(lin_frame_cap, cr.breaking_impulse_ns);
                }
                if (cr.breaking_force_n > 0.0f) {
                  lin_frame_cap = std::min(lin_frame_cap, cr.breaking_force_n * fdt);
                }
                const float lin_sub_cap = std::max(0.0f, lin_frame_cap - prev_lin_mag);
                const JPH::Vec3 j_excess =
                    (lam_p > 1.0e-6f && lin_sub_cap < lam_p)
                        ? (lam_lin_w * (1.0f - lin_sub_cap / lam_p))
                        : JPH::Vec3::sZero();

                const float lam_r = lam_ang_w.Length();
                float ang_frame_cap = acc_ang_mag;
                if (cr.breaking_impulse_ns > 0.0f) {
                  ang_frame_cap = std::min(ang_frame_cap, cr.breaking_impulse_ns);
                }
                if (cr.breaking_torque_nm > 0.0f) {
                  ang_frame_cap = std::min(ang_frame_cap, cr.breaking_torque_nm * fdt);
                }
                const float ang_sub_cap = std::max(0.0f, ang_frame_cap - prev_ang_mag);
                const JPH::Vec3 t_excess =
                    (lam_r > 1.0e-6f && ang_sub_cap < lam_r)
                        ? (lam_ang_w * (1.0f - ang_sub_cap / lam_r))
                        : JPH::Vec3::sZero();

                if (cr.body1_idx >= 0 && cr.body1_idx < nb &&
                    world->bodies[cr.body1_idx].motion_type == ANGELO_JOLT_MOTION_DYNAMIC)
                {
                  const JPH::BodyID id1 = world->bodies[cr.body1_idx].id;
                  bi.ActivateBody(id1);
                  if (j_excess.LengthSq() > 1.0e-12f) {
                    bi.AddImpulse(id1, j_excess, anchor_w);
                  }
                  if (t_excess.LengthSq() > 1.0e-12f) {
                    bi.AddAngularImpulse(id1, t_excess);
                  }
                }
                if (cr.body2_idx >= 0 && cr.body2_idx < nb &&
                    world->bodies[cr.body2_idx].motion_type == ANGELO_JOLT_MOTION_DYNAMIC)
                {
                  const JPH::BodyID id2 = world->bodies[cr.body2_idx].id;
                  bi.ActivateBody(id2);
                  if (j_excess.LengthSq() > 1.0e-12f) {
                    bi.AddImpulse(id2, -j_excess, anchor_w);
                  }
                  if (t_excess.LengthSq() > 1.0e-12f) {
                    bi.AddAngularImpulse(id2, -t_excess);
                  }
                }
                if (cr.disable_collisions) {
                  if (cr.is_bond && cr.pair_key != 0) {
                    /* 1-substep separation grace prevents coplanar Voronoi Baumgarte pop on snap. */
                    world->grace_pairs.push_back(GracePair{cr.pair_key, 1});
                  }
                  any_pair_changed = true;
                }
              }
            }
            if (any_pair_changed) {
              world->rebuild_disabled_pairs();
            }
          }
        }
        if (rc != 0) {
          break;
        }
      }

      /* Read out exact world origin transforms and validate finiteness for all bodies at frame f. */
      const size_t row_base = static_cast<size_t>(f) * static_cast<size_t>(nb);
      bool all_dyn_sleeping = true;
      bool has_dyn = false;
      for (int32_t i = 0; i < nb; ++i) {
        JPH::RVec3 p;
        JPH::Quat q;
        bi.GetPositionAndRotation(world->bodies[i].id, p, q);
        const double px = static_cast<double>(p.GetX());
        const double py = static_cast<double>(p.GetY());
        const double pz = static_cast<double>(p.GetZ());
        if (!std::isfinite(px) || !std::isfinite(py) || !std::isfinite(pz) || !is_valid_quat(q)) {
          err_code = -11;
          failed_frame = f;
          failed_substep = -1;
          rc = -11;
          break;
        }
        if (out_pos_xyz) {
          out_pos_xyz[(row_base + static_cast<size_t>(i)) * 3 + 0] = px;
          out_pos_xyz[(row_base + static_cast<size_t>(i)) * 3 + 1] = py;
          out_pos_xyz[(row_base + static_cast<size_t>(i)) * 3 + 2] = pz;
        }
        if (out_rot_wxyz) {
          jolt_quat_to_wxyz(q, &out_rot_wxyz[(row_base + static_cast<size_t>(i)) * 4]);
        }
        if (world->bodies[i].motion_type == ANGELO_JOLT_MOTION_DYNAMIC) {
          has_dyn = true;
          const JPH::Vec3 v = bi.GetLinearVelocity(world->bodies[i].id);
          const float spd = v.Length();
          if (!std::isfinite(spd)) {
            err_code = -11;
            failed_frame = f;
            rc = -11;
            break;
          }
          if (spd > max_speed) {
            max_speed = spd;
          }
          if (bi.IsActive(world->bodies[i].id) && spd > 0.03f) {
            all_dyn_sleeping = false;
          }
        }
      }
      if (rc != 0) {
        break;
      }
      ++frames_done;
      if (f > 0 && has_dyn && all_dyn_sleeping && settled_frame < 0) {
        settled_frame = f;
      }
      else if (has_dyn && !all_dyn_sleeping) {
        settled_frame = -1;
      }
    }

    int32_t broken_all = 0;
    int32_t broken_bonds = 0;
    int32_t intact_bonds = 0;
    for (int32_t ci = 0; ci < nc; ++ci) {
      const ConstraintRecord &cr = world->constraints[ci];
      if (out_con_break_frame) {
        out_con_break_frame[ci] = cr.broken ? cr.break_frame : -1;
      }
      if (cr.broken) {
        ++broken_all;
        if (cr.is_bond) {
          ++broken_bonds;
        }
      }
      else if (cr.is_bond) {
        ++intact_bonds;
      }
    }

    int32_t active_final = 0;
    int32_t sleeping_final = 0;
    for (int32_t i = 0; i < nb; ++i) {
      if (world->bodies[i].motion_type == ANGELO_JOLT_MOTION_DYNAMIC) {
        if (bi.IsActive(world->bodies[i].id)) {
          ++active_final;
        }
        else {
          ++sleeping_final;
        }
      }
    }

    if (out_stats) {
      const auto t1 = std::chrono::steady_clock::now();
      out_stats->frames_completed = frames_done;
      out_stats->total_substeps = total_substeps_done;
      out_stats->active_bodies_final = active_final;
      out_stats->sleeping_bodies_final = sleeping_final;
      out_stats->broken_constraints_total = broken_all;
      out_stats->broken_bonds_total = broken_bonds;
      out_stats->intact_bonds_final = intact_bonds;
      out_stats->first_break_frame = first_break;
      out_stats->last_break_frame = last_break;
      out_stats->settled_frame = settled_frame;
      out_stats->contact_events_total = static_cast<int32_t>(
          std::min<uint64_t>(world->contact_listener.contact_events.load(std::memory_order_relaxed),
                             static_cast<uint64_t>(INT32_MAX)));
      out_stats->max_linear_speed = max_speed;
      out_stats->max_contact_impulse =
          world->contact_listener.max_impulse_est.load(std::memory_order_relaxed);
      out_stats->solve_ms =
          std::chrono::duration<float, std::milli>(t1 - t0).count();
      out_stats->error_code = err_code;
      out_stats->failed_frame = failed_frame;
      out_stats->failed_substep = failed_substep;
      out_stats->max_body_pairs = world->max_body_pairs;
      out_stats->max_contact_constraints = world->max_contact_constraints;
      out_stats->cancelled = cancelled;
    }

    return rc;
  }
  catch (...) {
    return -99;
  }
}

}  // extern "C"
