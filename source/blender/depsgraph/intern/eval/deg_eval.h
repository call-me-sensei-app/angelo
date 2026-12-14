/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 *
 * Evaluation engine entry-points for Depsgraph Engine.
 */

#pragma once

#include <cstdint>

namespace blender::deg {

struct Depsgraph;

/**
 * Return the next globally unique evaluation update count shared between standard evaluation and
 * the transform fast-lane (see #135635).
 */
uint64_t deg_next_update_count();

/**
 * Evaluate all nodes tagged for updating,
 * \warning This is usually done as part of main loop, but may also be
 * called from frame-change update.
 *
 * \note Time sources should be all valid!
 */
void deg_evaluate_on_refresh(Depsgraph *graph);

}  // namespace blender::deg
