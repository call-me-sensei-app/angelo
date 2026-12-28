/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup pythonintern
 *
 * `_bpy._angelo_gltf`: native C++20 fast-path glTF 2.0 / GLB importer used by
 * `io_scene_gltf2` for standard static scenes (avoiding `numpy` import and
 * pure-Python JSON/mesh churn while falling back seamlessly for animations,
 * skins, morph targets, and exotic extensions).
 */

struct _object;

namespace blender {

_object *BPY_angelo_gltf_module();
_object *BPY_angelo_gltf_try_export(_object *self, _object *args, _object *kwds);

}  // namespace blender
