/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "angelo_gltf_core.hh"

namespace angelo::lite {

/* Returns DecoderHooks wired directly to statically/linked libdraco + meshoptimizer. */
const angelo::gltf::DecoderHooks &native_decoder_hooks();

}  // namespace angelo::lite
