/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup pythonintern
 *
 * `_bpy._angelo_id_ownership_begin/read/end/sizes`: the span of BKE_angelo_id_ownership.hh, for the wrapped-operations
 * runner (`wrapped_op_guards.claim`). `begin` returns the span's owner (a capsule whose destructor closes it);
 * `read`, `end` and `sizes` take it. All four refuse agent code (a confined thread).
 */

struct _object;

_object *BPY_angelo_id_ownership_begin(_object *self, _object *ignored);
_object *BPY_angelo_id_ownership_read(_object *self, _object *args);
_object *BPY_angelo_id_ownership_end(_object *self, _object *token);
_object *BPY_angelo_id_ownership_sizes(_object *self, _object *token);
extern const char BPY_angelo_id_ownership_begin_doc[];
extern const char BPY_angelo_id_ownership_read_doc[];
extern const char BPY_angelo_id_ownership_end_doc[];
extern const char BPY_angelo_id_ownership_sizes_doc[];
