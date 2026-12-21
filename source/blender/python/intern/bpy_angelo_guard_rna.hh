/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * Write-time RNA guardrails for confined agent scripts (v3.2.0):
 * - [RNA_LINKED]: refuses default_value writes on linked NodeSocket inputs
 * - [RNA_DRIVEN]: refuses direct writes to properties controlled by active drivers
 * - [RNA_VALUE]: refuses NaN / +/-Inf float assignments (scalars, arrays, mathutils, custom props)
 * - [RNA_RANGE]: refuses float/int writes strictly outside RNA hard bounds (+ factor/percentage sockets)
 * - [RNA_TYPO]: enriches AttributeError on unknown RNA attributes with closest-match suggestion
 *
 * Active ONLY while a thread is confined (`BPY_angelo_guard_confined()`) and strict RNA checking
 * is enabled (default ON inside confined runs). Zero hot-path overhead outside confined scripts
 * (callers gate on `BLI_fileops_confine_possible()` first).
 */

#include <Python.h>

namespace blender {

struct PointerRNA;
struct PropertyRNA;
struct StructRNA;

/** Whether strict RNA write guardrails are active on this thread right now. Needs the GIL. */
bool BPY_angelo_guard_rna_active();

/** Check [RNA_LINKED] and [RNA_DRIVEN] before mutating `ptr.prop` (`array_index == -1` for whole
 * scalar/array writes, `>= 0` for indexed writes). Sets ValueError and returns true on refusal. */
bool BPY_angelo_guard_rna_write_target_refused(const PointerRNA *ptr,
                                               PropertyRNA *prop,
                                               int array_index = -1);

/** Fetch effective float hard range (including ui_range for PROP_FACTOR/PROP_PERCENTAGE sockets). */
void BPY_angelo_guard_rna_effective_float_range(const PointerRNA *ptr,
                                                PropertyRNA *prop,
                                                float *r_min,
                                                float *r_max);

/** Fetch effective int hard range (including ui_range for PROP_FACTOR/PROP_PERCENTAGE sockets). */
void BPY_angelo_guard_rna_effective_int_range(const PointerRNA *ptr,
                                              PropertyRNA *prop,
                                              int *r_min,
                                              int *r_max);

/** Fast check using precomputed `[hardmin, hardmax]` (caller already checked `rna_active()`). */
bool BPY_angelo_guard_rna_check_float_precomputed(const PointerRNA *ptr,
                                                  PropertyRNA *prop,
                                                  double value,
                                                  float hardmin,
                                                  float hardmax,
                                                  bool check_range);

/** Fast check using precomputed `[hardmin, hardmax]` (caller already checked `rna_active()`). */
bool BPY_angelo_guard_rna_check_int_precomputed(const PointerRNA *ptr,
                                                PropertyRNA *prop,
                                                int value,
                                                int hardmin,
                                                int hardmax,
                                                bool check_range);

/** Check [RNA_VALUE] (NaN/Inf) and optional [RNA_RANGE] on a single float write. */
bool BPY_angelo_guard_rna_float_refused(const PointerRNA *ptr,
                                        PropertyRNA *prop,
                                        double value,
                                        bool check_range);

/** Check optional [RNA_RANGE] on a single integer write. */
bool BPY_angelo_guard_rna_int_refused(const PointerRNA *ptr,
                                      PropertyRNA *prop,
                                      int value,
                                      bool check_range);

/** Check [RNA_VALUE] + optional [RNA_RANGE] across a float array (checks active & range ONCE). */
bool BPY_angelo_guard_rna_float_array_refused(const PointerRNA *ptr,
                                              PropertyRNA *prop,
                                              const float *values,
                                              int len,
                                              bool check_range);

/** Check optional [RNA_RANGE] across an int array (checks active & range ONCE). */
bool BPY_angelo_guard_rna_int_array_refused(const PointerRNA *ptr,
                                            PropertyRNA *prop,
                                            const int *values,
                                            int len,
                                            bool check_range);

/** Check [RNA_VALUE] + optional [RNA_RANGE] across a collection ``foreach_set`` raw buffer. */
bool BPY_angelo_guard_rna_collection_raw_set_refused(const PointerRNA *ptr,
                                                     PropertyRNA *prop,
                                                     const char *attr,
                                                     const void *data,
                                                     int raw_type,
                                                     int tot);

/** Check [RNA_VALUE] on custom ID property writes (`obj['key'] = val`). */
bool BPY_angelo_guard_rna_custom_value_refused(const PointerRNA *ptr,
                                               const char *key,
                                               PyObject *value);

/** Enrich a pending AttributeError from `pyrna_struct_setattro` with [RNA_TYPO] + Levenshtein
 * suggestion when confined, matching `self_obj`/`name`, and not already handled by renamed API. */
void BPY_angelo_guard_rna_typo_attribute_error(StructRNA *type,
                                               PyObject *self_obj,
                                               const char *name);

namespace angelo_guard {
extern PyMethodDef rna_guard_methods[];
}  // namespace angelo_guard

}  // namespace blender
