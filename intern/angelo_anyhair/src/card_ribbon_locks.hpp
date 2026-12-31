#pragma once

#if defined(MTG_BUILD_CARDS_V2)

#include "groom_internal.hpp"

namespace mtg {

struct RibbonLockStation {
    Vec3f position;
    Vec3f tangent, normal, binormal; // Outward normal, B = T x N.
    double arc_s{};                // Physical arc in metres, from emergence.
    double arc_u{};                // Exact 0 and 1 at the ends, independent of atlas V.
    // Nonnegative extents along -B, +B, +N and -N respectively, in canonical units.
    float half_width_left{}, half_width_right{}, thickness_out{}, thickness_in{};
    float curvature{};             // Inverse canonical units.
    float roll{};                  // Unwrapped radians about +T from parallel transport.
    // Canonical outer rails (left, crest, right). Optional for legacy ribbon
    // paths; direct VRoid emission never reconstructs these from the frame.
    std::array<Vec3f, 3> outer_rails{};
    float raw_section_width{};
    bool has_outer_rails{};
    SurfaceRef surface;            // Source witness on the section, including a clipped shared stem.
};

enum class RibbonTerminal : std::uint8_t { rounded, pointed, blunt };

// Semantic roles distinguish the two short-lock exemptions, while the model
// shares their fifth class. Values 0..3 match the training tensor verbatim.
enum class LockRole : std::uint8_t { MainLock, BluntFringe, BackBaseCurtain, Twintail, BraidBead, Ahoge };

struct LockFacePrior {
    Vec3f flow{};  // canonical unit tangent, root -> tip (zero if unobserved)
    float confidence{}, abs_u{}, v_progress{};
    std::array<float, 5> role_probs{1.f, 0.f, 0.f, 0.f, 0.f};
};

struct LockEdgePrior {
    std::array<VertexId, 2> vertices; // ordered welded vertex IDs; not half-edge slots
    float lock_seam_prob{}, cut_edge{};
};

// Internal AoS, not an ABI or a tensor memory view. A model adapter must
// rotate world-space flow into the canonical frame and remap/deduplicate
// edge rows by welded endpoint key (ML traversal order is not this order).
struct LockFieldPrior {
    std::vector<LockFacePrior> faces; // input face order (welding never reorders faces)
    std::vector<LockEdgePrior> edges; // lexicographic undirected welded edges
};

struct LockIR {
    std::vector<RibbonLockStation> spine_pts;
    std::vector<FaceId> owner_faces; // Sorted input face indices, disjoint between locks.
    ScalpPin root_pin;
    // Signed side, absolute value: 1 spiral tail, 2 braided plait.
    int motion_bundle{};
    bool recessed_base{}; // Generated coverage, never claims a source face.
    LockRole role{LockRole::MainLock};
    float measured_width{}, spine_error{}, max_turn_degrees{};
    bool has_terminal_apex{};
    RibbonTerminal terminal{};
    double lock_area{};            // Canonical square units.
};

using ParsedRibbonLock = LockIR;

struct RibbonLockParseResult {
    bool accepted{};
    double coverage_ratio{}, confidence{};
    std::uint32_t accepted_lock_count{}, split_junction_count{}, valley_cut_count{};
    std::uint32_t watershed_count{}, projection_rejected_count{};
    std::uint32_t winding_repair_count{}, reconnected_edge_count{};
    LockFieldPrior prior;
    std::vector<ParsedRibbonLock> locks;
    std::vector<std::int32_t> face_owner; // Final input-face owner, -1 when unresolved.
};

// Requires a completed analyze_source result. The mesh preserves input corner order and
// indices, including distinct UV-seam vertices. The parser borrows only during this call.
[[nodiscard]] RibbonLockParseResult parse_ribbon_locks(const SourceAnalysis&, bool vroid,
                                                      const LockFieldPrior* supplied_prior = nullptr);

} // namespace mtg
#endif
