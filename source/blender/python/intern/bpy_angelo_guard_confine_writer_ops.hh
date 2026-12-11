/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <string>

namespace blender {

struct bContext;
struct PointerRNA;
struct Scene;
struct wmOperatorType;

namespace angelo_guard {

std::string operator_absolute_path(const char *value);
Scene *render_target_scene(bContext *C, const wmOperatorType *ot, PointerRNA *ptr);
const char *writer_refusal(PointerRNA *ptr);
const char *render_writer_refusal(bContext *C, wmOperatorType *ot, PointerRNA *ptr);

}  // namespace angelo_guard
}  // namespace blender
