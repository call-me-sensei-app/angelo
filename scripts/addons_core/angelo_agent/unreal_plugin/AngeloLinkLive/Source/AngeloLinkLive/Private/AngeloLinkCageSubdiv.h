// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT

#pragma once

#include "AngeloLinkCage.h"

namespace AngeloLink
{
	/** Build or rebuild cached Loop subdivision template mesh and linear vertex stencil for (TopoCrc, EffectiveSubdiv). */
	void BuildCageSubdivStencil(
		const UE::Geometry::FDynamicMesh3& SourceBase,
		int32 EffectiveSubdiv,
		uint32 TopoCrc,
		FCageCache& Cache);
}
