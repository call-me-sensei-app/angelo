#pragma once

#include "groom_internal.hpp"

#include <cstdint>
#include <memory>
#include <span>
#include <vector>

namespace mtg {
namespace precision_detail { struct FitPass1Point; }

inline constexpr std::uint32_t gpu_traversal_overflow = 1u << 31;
inline constexpr std::uint32_t gpu_ray_ambiguous = 1u << 30;
inline constexpr std::uint32_t gpu_replay_mask = gpu_traversal_overflow | gpu_ray_ambiguous;

struct GpuNearestQuery {
    float x{}, y{}, z{}, reach{};
};

struct GpuNearestHit {
    float hx{}, hy{}, hz{}, distance{};
    float nx{}, ny{}, nz{};
    std::int32_t face{-1};
    std::uint32_t flags{};
};

struct GpuCurveDesc {
    std::uint32_t offset{};
    std::uint32_t count{};
    std::uint32_t join{};
    std::uint32_t flags{}; // bit0 = raised
};

struct GpuCurveResult {
    float initial_error{};
    float after_error{};
    float peak_turn{};
    // bits 0..15: passes executed
    // bit 16: modified (initial_error > 0 and ran relaxation)
    // bit 17: needs_cpu (fallback to exact CPU fit_envelope)
    // bit 18: valid_geom (passed length + cavity checks)
    std::uint32_t packed{};
};

struct GpuFitPass1Desc {
    std::uint32_t offset{};
    std::uint32_t count{};
    std::uint32_t pre{};
    std::uint32_t flags{}; // bit0 = ribbon, bit1 = preserve return support
};

struct GpuFitPass1Result {
    std::uint32_t packed{}; // Nonzero requests CPU replay, including traversal flags.
};

struct GpuReseatSpanDesc {
    float from_x{}, from_y{}, from_z{}, reach{};
    float to_x{}, to_y{}, to_z{};
    std::int32_t component{-1};
};

struct GpuReseatSpanResult {
    static constexpr std::uint32_t supported = 1u;
    std::uint32_t packed{}; // Only source span support. Barrier checks stay on the CPU.
};

struct GpuSettleTrialDesc {
    std::uint32_t segment_offset{};
    std::uint32_t segment_count{};
    float shell_reach{}, bed_reach{};
};

struct GpuSettleSegmentDesc {
    float from_x{}, from_y{}, from_z{};
    std::uint32_t extra{}; // Zero for midpoint only, otherwise also check quarters.
    float to_x{}, to_y{}, to_z{}, pad{};
};

struct GpuSettleTrialResult {
    std::uint32_t packed{}; // Bit 0 certifies support. Traversal flags require exact CPU replay.
};

struct GpuUndercoatQuery {
    float origin_x{}, origin_y{}, origin_z{}, tmax{};
    float dir_x{}, dir_y{}, dir_z{};
    float pad0{};
    float root_x{}, root_y{}, root_z{}, pad1{};
};

struct GpuUndercoatResult {
    float hx{}, hy{}, hz{}, distance{};
    float nx{}, ny{}, nz{};
    std::int32_t face{-1};
    std::uint32_t packed{}; // bit0 hit, bit1 cavity root->hit, high bits require CPU replay
    float u{}, v{}, pad{};
};

static_assert(sizeof(GpuNearestQuery) == 16 && alignof(GpuNearestQuery) == 4);
static_assert(sizeof(GpuNearestHit) == 36 && alignof(GpuNearestHit) == 4);
static_assert(sizeof(GpuCurveDesc) == 16 && alignof(GpuCurveDesc) == 4);
static_assert(sizeof(GpuCurveResult) == 16 && alignof(GpuCurveResult) == 4);
static_assert(sizeof(GpuFitPass1Desc) == 16 && alignof(GpuFitPass1Desc) == 4);
static_assert(sizeof(GpuFitPass1Result) == 4 && alignof(GpuFitPass1Result) == 4);
static_assert(sizeof(GpuReseatSpanDesc) == 32 && alignof(GpuReseatSpanDesc) == 4);
static_assert(sizeof(GpuReseatSpanResult) == 4 && alignof(GpuReseatSpanResult) == 4);
static_assert(sizeof(GpuSettleTrialDesc) == 16 && alignof(GpuSettleTrialDesc) == 4);
static_assert(sizeof(GpuSettleSegmentDesc) == 32 && alignof(GpuSettleSegmentDesc) == 4);
static_assert(sizeof(GpuSettleTrialResult) == 4 && alignof(GpuSettleTrialResult) == 4);
static_assert(sizeof(GpuUndercoatQuery) == 48 && alignof(GpuUndercoatQuery) == 4);
static_assert(sizeof(GpuUndercoatResult) == 48 && alignof(GpuUndercoatResult) == 4);

// Optional GPU BVH4 nearest-surface & GPU-resident curve relaxation accelerator.
// Uses Windows D3D11 Compute Shaders (dynamically loaded, zero external runtime
// dependencies) when available and enabled; transparently unavailable on other
// platforms, WASM, headless systems without a D3D11 device, or MTG_DISABLE_GPU=1.
class GpuSurfaceAccel {
public:
    virtual ~GpuSurfaceAccel() = default;

    // Upload immutable exterior + cavity BVH4 once for batched/resident GPU compute.
    // Returns nullptr if GPU acceleration is disabled, unavailable, or upload fails.
    [[nodiscard]] static std::unique_ptr<GpuSurfaceAccel> create(const SourceAnalysis &a, GpuAccelStats &attempt);

    // Evaluate unfiltered nearest_exterior(a, pos, reach, {}) for every query in batch.
    [[nodiscard]] virtual bool nearest_exterior_batch(std::span<const GpuNearestQuery> queries,
                                                      std::vector<GpuNearestHit> &out) = 0;

    // Run full GPU-resident silhouette precheck + iterative relaxation (1 warp per curve)
    // across all passes with zero intermediate CPU/GPU PCIe round-trips.
    [[nodiscard]] virtual bool fit_envelope_resident(std::span<const GpuCurveDesc> curves,
                                                     std::span<Vec3f> positions,
                                                     std::vector<GpuCurveResult> &out_results) = 0;

    // Offsets index packed points. Only use positions for results without replay flags.
    [[nodiscard]] virtual bool refine_fit_pass1_batch(
        std::span<const GpuFitPass1Desc> curves,
        std::span<const precision_detail::FitPass1Point> points,
        std::span<Vec3f> positions,
        std::vector<GpuFitPass1Result> &out_results) = 0;

    [[nodiscard]] virtual GpuAccelStats stats() const = 0;

    // Attribute a single global root-stream phase without exposing mutable
    // backend telemetry to the CPU staging code.
    virtual void note_root_streams(double elapsed_ms, std::uint32_t dispatches) = 0;

    [[nodiscard]] virtual bool undercoat_follicle_batch(
        std::span<const GpuUndercoatQuery> queries, std::vector<GpuUndercoatResult> &out) = 0;

    [[nodiscard]] virtual bool validate_reseat_spans_batch(
        std::span<const GpuReseatSpanDesc> spans,
        std::vector<GpuReseatSpanResult> &out) = 0;

    virtual void note_reseat_pack(double elapsed_ms, std::uint32_t dispatches) = 0;

    [[nodiscard]] virtual bool supports_curve_fit() const noexcept = 0;

    [[nodiscard]] virtual bool validate_settle_launch_trials(
        std::span<const GpuSettleTrialDesc> trials,
        std::span<const GpuSettleSegmentDesc> segments,
        std::vector<GpuSettleTrialResult> &out) = 0;

    virtual void note_settle_launches(double elapsed_ms, std::uint32_t dispatches) = 0;
};

} // namespace mtg
