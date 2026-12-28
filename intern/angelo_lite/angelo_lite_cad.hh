/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <string>

#include "angelo_lite_check.hh"

namespace angelo::lite {

/**
 * Evaluate a parametric + Manifold CSG JSON specification and write a valid binary glTF 2.0 (.glb)
 * directly in C++20 with zero Blender/Python/GPU overhead.
 */
CommandOutput run_cad_json(const angelo::gltf::Json &spec, const std::string &out_path_override = "");

/** Load a JSON spec from `spec_path` (or "-" for stdin) and run `run_cad_json`. */
CommandOutput run_cad_file(const std::string &spec_path, const std::string &out_path_override = "");

}  // namespace angelo::lite
