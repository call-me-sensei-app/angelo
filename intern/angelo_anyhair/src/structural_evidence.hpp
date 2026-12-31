#pragma once

#include "groom_internal.hpp"

#include <algorithm>
#include <cmath>

namespace mtg {

// Thin, borrowed view over one eligible Stage 2 lane. The lock set and analysis
// must outlive it. Distances and directions are canonical, and the rail starts
// at the shell departure rather than at the internal scalp pin.
struct StructuralGuideView {
    StructuralLockId structural_lock_id;
    ComponentId component, attachment_component;
    FeatureId feature_id;
    FeatureKind feature;
    std::int32_t foreground_tier, updo_region, raised_region;
    bool posterior, stem_routed;
    const ScalpRoute &scalp_route; // pin, measured shell entry, proximal-to-distal gather
    std::span<const PathSample> points;
    std::span<const StreamSection> frames;
    std::span<const RaisedSectionEvidence> raised_cuts;
    const StructuralHem *hem; // Owned evidence for this rail if it is a representative.
};

#if defined(MTG_BUILD_CARDS_V2)
struct CardFlowRail {
    StructuralLane lane;
    ScalpRoute route;
    std::vector<StreamSection> frames;
    std::vector<RaisedSectionEvidence> cuts;
    bool stem{};
    [[nodiscard]] StructuralGuideView view(const StructuralAnalysis&, StructuralLockId) const;
};

[[nodiscard]] StructuralGuideView structural_guide(const StructuralAnalysis&, const StructuralLockSet&, std::size_t);
[[nodiscard]] Vec3f card_root_underlap(const SourceAnalysis&, const StructuralGuideView&, float mm);
[[nodiscard]] bool route_card_rail(const StructuralAnalysis&, CardFlowRail&);
void extend_card_flow_potential(StructuralAnalysis&);
struct SculptedCardTip {
    SurfaceRef apex;
    Vec3f direction;
    float score;
    bool braid_lobe;
};

[[nodiscard]] std::vector<SculptedCardTip> sculpted_card_tips(const StructuralAnalysis&, std::span<const Vec3f>);
[[nodiscard]] std::optional<CardFlowRail> trace_sculpted_card_tip(const StructuralAnalysis&,
    std::span<const Vec3f>, const SculptedCardTip&, std::span<const FaceId> raised_faces);
[[nodiscard]] std::vector<Vec3f> card_directed_field(const StructuralAnalysis&, const SolveOptions&);
[[nodiscard]] std::optional<CardFlowRail> trace_card_flow(const StructuralAnalysis&, std::span<const Vec3f>,
                                                         SurfaceRef, bool origin, std::span<const FaceId> raised_faces);
#endif

struct StructuralStation {
    Vec3f pos, tangent, outward_normal, lateral_axis;
    // lateral_axis x tangent = outward_normal. The normal is transported from
    // the proximal outward direction. sheet_normal is the local source witness.
    Vec3f sheet_normal;
    SurfaceRef support;
    std::int32_t braid_section{invalid_id};
    const RaisedSectionEvidence *raised_cut{};
};

struct StructuralSectionProbe {
    // Signed offsets from station.pos along lateral_axis and outward_normal.
    // Lateral is a continuous supported interval, which may stop at the caller's
    // search limit. Depth is absent unless a separate back wall was observed.
    std::optional<Vec2f> lateral;
    std::optional<Vec2f> depth;
};

[[nodiscard]] StructuralStation structural_station(const StructuralAnalysis&, const StructuralGuideView&,
                                                   std::size_t station_index);
[[nodiscard]] StructuralSectionProbe probe_structural_section(const StructuralAnalysis&, const StructuralGuideView&,
    const StructuralStation&, float lateral_limit, float depth_limit);
[[nodiscard]] StructuralHem probe_structural_hem(const StructuralAnalysis&, const StructuralGuideView&);

namespace structural_math {
constexpr Vec3f operator+(Vec3f a, Vec3f b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
constexpr Vec3f operator-(Vec3f a, Vec3f b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
constexpr Vec3f operator*(Vec3f a, float t) { return {a.x * t, a.y * t, a.z * t}; }
constexpr float dot(Vec3f a, Vec3f b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
constexpr Vec3f cross(Vec3f a, Vec3f b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline float length(Vec3f p) { return std::sqrt(dot(p, p)); }
inline Vec3f unit(Vec3f p) { return p * (1.f / std::max(length(p), 1e-20f)); }
}

} // namespace mtg
