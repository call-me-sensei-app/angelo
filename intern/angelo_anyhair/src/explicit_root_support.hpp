#pragma once

#include <cmath>
#include "groom_internal.hpp"

namespace mtg {

// Private to strand fitting and final clearance. The scalp BVH always
// describes the full selected sheet, including non-follicular colliders.
[[nodiscard]] bool cranial_follicle(const SourceAnalysis &, Vec3f root);
[[nodiscard]] bool supported_lower_launch(const SourceAnalysis &, std::span<const DraftPoint> prefix);

} // namespace mtg
