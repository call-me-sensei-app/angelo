#ifndef MESH_TO_GROOM_FACIAL_HAIR_HPP
#define MESH_TO_GROOM_FACIAL_HAIR_HPP

#include "groom_internal.hpp"

namespace mtg {

// Views have already been checked by the C boundary. Results own every buffer.
[[nodiscard]] GroomStorage solve_facial_hair(const MeshView& source,
    const MtgFacialGroomConfig& options, const ExplicitScalpInput* base,
    const MeshView* collider, CanonicalFrame& frame, MtgSolveStats& stats);

} // namespace mtg
#endif
