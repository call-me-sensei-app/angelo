/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "bpy_angelo_guard_rna.hh"

#include <algorithm>
#include <atomic>
#include <cfloat>
#include <climits>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <optional>
#include <string>

#include "BKE_anim_data.hh"
#include "BLI_fileops.hh"
#include "BLI_listbase.hh"
#include "BLI_string.hh"
#include "BLI_utildefines.hh"
#include "DNA_anim_types.h"
#include "RNA_access.hh"
#include "RNA_path.hh"
#include "RNA_prototypes.hh"
#include "RNA_types.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_renamed_api.hh"

namespace blender {

namespace {

/* Default ON inside confined agent scripts; toggleable from unconfined host code only. */
std::atomic<bool> g_strict_rna_enabled{true};

/** Stack-allocated Damerau-Levenshtein edit distance (zero heap allocation, supports transpositions). */
int damerau_levenshtein(const char *a, const size_t la, const char *b, const size_t lb)
{
  if (la == 0) {
    return int(lb);
  }
  if (lb == 0) {
    return int(la);
  }
  if (la > 64 || lb > 64) {
    return 999;
  }
  uint8_t dp[65][65];
  for (size_t i = 0; i <= la; ++i) {
    dp[i][0] = uint8_t(i);
  }
  for (size_t j = 0; j <= lb; ++j) {
    dp[0][j] = uint8_t(j);
  }
  for (size_t i = 1; i <= la; ++i) {
    for (size_t j = 1; j <= lb; ++j) {
      const uint8_t cost = (a[i - 1] == b[j - 1]) ? 0 : 1;
      uint8_t best = std::min<uint8_t>(
          {uint8_t(dp[i - 1][j] + 1), uint8_t(dp[i][j - 1] + 1), uint8_t(dp[i - 1][j - 1] + cost)});
      if (i > 1 && j > 1 && a[i - 1] == b[j - 2] && a[i - 2] == b[j - 1]) {
        best = std::min<uint8_t>(best, uint8_t(dp[i - 2][j - 2] + 1));
      }
      dp[i][j] = best;
    }
  }
  return int(dp[la][lb]);
}

/** True if `rna_path` equals `prop_id` or ends with `.prop_id`. */
bool path_ends_with_prop(const char *rna_path, const char *prop_id, const size_t prop_len)
{
  if (rna_path == nullptr) {
    return false;
  }
  const size_t plen = std::strlen(rna_path);
  if (plen < prop_len) {
    return false;
  }
  if (std::memcmp(rna_path + (plen - prop_len), prop_id, prop_len) != 0) {
    return false;
  }
  return plen == prop_len || rna_path[plen - prop_len - 1] == '.';
}

bool is_factor_or_percentage(PropertyRNA *prop)
{
  const PropertySubType sub = RNA_property_subtype(prop);
  return sub == PROP_FACTOR || sub == PROP_PERCENTAGE;
}

}  // namespace

bool BPY_angelo_guard_rna_active()
{
  if (!BLI_fileops_confine_possible()) {
    return false;
  }
  if (!g_strict_rna_enabled.load(std::memory_order_relaxed)) {
    return false;
  }
  return BPY_angelo_guard_confined();
}

void BPY_angelo_guard_rna_effective_float_range(const PointerRNA *ptr,
                                                PropertyRNA *prop,
                                                float *r_min,
                                                float *r_max)
{
  float hardmin = -FLT_MAX;
  float hardmax = FLT_MAX;
  PointerRNA mutable_ptr = *ptr;
  RNA_property_float_range(&mutable_ptr, prop, &hardmin, &hardmax);
  /* NodeSocketFloatFactor / NodeSocketFloatPercentage report [0, 1] / [0, 100] bounds via
   * ui_range in rna_NodeSocketStandard_float_range while hard range stays unbounded; enforce
   * ui_range for PROP_FACTOR / PROP_PERCENTAGE sockets without restricting HDR sockets. */
  if (hardmin <= -1e30f && hardmax >= 1e30f && is_factor_or_percentage(prop) &&
      ptr->type != nullptr && RNA_struct_is_a(ptr->type, RNA_NodeSocket))
  {
    float step = 0.0f;
    float precision = 0.0f;
    RNA_property_float_ui_range(&mutable_ptr, prop, &hardmin, &hardmax, &step, &precision);
  }
  *r_min = hardmin;
  *r_max = hardmax;
}

void BPY_angelo_guard_rna_effective_int_range(const PointerRNA *ptr,
                                              PropertyRNA *prop,
                                              int *r_min,
                                              int *r_max)
{
  int hardmin = INT_MIN;
  int hardmax = INT_MAX;
  PointerRNA mutable_ptr = *ptr;
  RNA_property_int_range(&mutable_ptr, prop, &hardmin, &hardmax);
  if (hardmin <= (INT_MIN / 2) && hardmax >= (INT_MAX / 2) && is_factor_or_percentage(prop) &&
      ptr->type != nullptr && RNA_struct_is_a(ptr->type, RNA_NodeSocket))
  {
    int step = 0;
    RNA_property_int_ui_range(&mutable_ptr, prop, &hardmin, &hardmax, &step);
  }
  *r_min = hardmin;
  *r_max = hardmax;
}

bool BPY_angelo_guard_rna_write_target_refused(const PointerRNA *ptr,
                                               PropertyRNA *prop,
                                               const int array_index)
{
  if (ptr == nullptr || prop == nullptr || !BPY_angelo_guard_rna_active()) {
    return false;
  }
  if (PyErr_Occurred()) {
    return true;
  }

  const char *prop_id = RNA_property_identifier(prop);
  if (prop_id == nullptr) {
    return false;
  }

  /* 1. [RNA_LINKED]: Fast 1-byte check (`prop_id[0] == 'd'`) before struct-hierarchy check! */
  if (prop_id[0] == 'd' && STREQ(prop_id, "default_value") && ptr->type != nullptr &&
      ptr->data != nullptr && RNA_struct_is_a(ptr->type, RNA_NodeSocket))
  {
    PointerRNA mutable_ptr = *ptr;
    if (!RNA_boolean_get(&mutable_ptr, "is_output") &&
        RNA_boolean_get(&mutable_ptr, "is_linked"))
    {
      char sock_name[128] = "";
      RNA_string_get(&mutable_ptr, "name", sock_name);
      PyErr_Format(
          PyExc_ValueError,
          "[RNA_LINKED] NodeSocket '%s' has an incoming link; writing default_value has no "
          "effect while linked. Remove the link or modify the upstream node instead.",
          sock_name[0] ? sock_name : "input");
      return true;
    }
  }

  /* 2. [RNA_DRIVEN]: Scan drivers with zero heap allocations first; only compute
   * `RNA_path_from_ID_to_property` if at least one active driver targets this property name. */
  if (ptr->owner_id != nullptr) {
    AnimData *adt = BKE_animdata_from_id(ptr->owner_id);
    if (adt != nullptr && !BLI_listbase_is_empty(&adt->drivers)) {
      const size_t prop_len = std::strlen(prop_id);
      bool candidate_exists = false;
      for (FCurve &fcu : adt->drivers) {
        const StringRefNull fcu_path = fcu.rna_path();
        if (fcu_path.is_empty() || (fcu.flag & (FCURVE_MUTED | FCURVE_DISABLED)) != 0) {
          continue;
        }
        if (array_index >= 0 && fcu.array_index != array_index) {
          continue;
        }
        if (path_ends_with_prop(fcu_path.c_str(), prop_id, prop_len)) {
          candidate_exists = true;
          break;
        }
      }
      if (candidate_exists) {
        /* Direct ID property fast-path: zero allocations when ptr->data == ptr->owner_id! */
        const bool is_direct_id = (ptr->data == ptr->owner_id);
        std::optional<std::string> full_path;
        if (!is_direct_id) {
          full_path = RNA_path_from_ID_to_property(ptr, prop);
        }
        const char *target_path = is_direct_id ? prop_id : (full_path ? full_path->c_str() : nullptr);
        PointerRNA id_ptr = RNA_id_pointer_create(ptr->owner_id);

        for (FCurve &fcu : adt->drivers) {
          const StringRefNull fcu_path = fcu.rna_path();
          if (fcu_path.is_empty() || (fcu.flag & (FCURVE_MUTED | FCURVE_DISABLED)) != 0) {
            continue;
          }
          if (array_index >= 0 && fcu.array_index != array_index) {
            continue;
          }
          if (!path_ends_with_prop(fcu_path.c_str(), prop_id, prop_len)) {
            continue;
          }
          bool matched = (target_path != nullptr && STREQ(target_path, fcu_path.c_str()));
          if (!matched && !is_direct_id) {
            /* Fallback for single-quoted PoseBone paths or name-vs-index NodeSocket paths. */
            PointerRNA res_ptr{};
            PropertyRNA *res_prop = nullptr;
            if (RNA_path_resolve_property(&id_ptr, fcu_path.c_str(), &res_ptr, &res_prop) &&
                res_ptr.data == ptr->data && res_prop == prop)
            {
              matched = true;
            }
          }
          if (matched) {
            PyErr_Format(
                PyExc_ValueError,
                "[RNA_DRIVEN] Property '%s.%s' is controlled by an active driver; direct writes "
                "are overwritten on evaluation. Edit or remove the driver instead.",
                RNA_struct_identifier(ptr->type),
                fcu_path.c_str());
            return true;
          }
        }
      }
    }
  }

  return false;
}

bool BPY_angelo_guard_rna_check_float_precomputed(const PointerRNA *ptr,
                                                  PropertyRNA *prop,
                                                  const double value,
                                                  const float hardmin,
                                                  const float hardmax,
                                                  const bool check_range)
{
  if (PyErr_Occurred()) {
    return true;
  }
  if (!std::isfinite(value)) {
    char val_buf[48];
    std::snprintf(val_buf, sizeof(val_buf), "%.6g", value);
    PyErr_Format(PyExc_ValueError,
                 "[RNA_VALUE] Non-finite float (%s) assigned to '%s.%s'.",
                 val_buf,
                 RNA_struct_identifier(ptr->type),
                 RNA_property_identifier(prop));
    return true;
  }
  if (check_range) {
    const bool has_min = std::isfinite(hardmin) && hardmin > -1e30f;
    const bool has_max = std::isfinite(hardmax) && hardmax < 1e30f;
    const double tol_min = std::max(1e-5, 1e-5 * std::abs(double(hardmin)));
    const double tol_max = std::max(1e-5, 1e-5 * std::abs(double(hardmax)));
    if ((has_min && value < double(hardmin) - tol_min) ||
        (has_max && value > double(hardmax) + tol_max))
    {
      char val_buf[48], min_buf[48], max_buf[48];
      std::snprintf(val_buf, sizeof(val_buf), "%.6g", value);
      std::snprintf(min_buf, sizeof(min_buf), "%.6g", double(hardmin));
      std::snprintf(max_buf, sizeof(max_buf), "%.6g", double(hardmax));
      PyErr_Format(
          PyExc_ValueError,
          "[RNA_RANGE] Float value %s for '%s.%s' is outside allowed hard range [%s, %s].",
          val_buf,
          RNA_struct_identifier(ptr->type),
          RNA_property_identifier(prop),
          min_buf,
          max_buf);
      return true;
    }
  }
  return false;
}

bool BPY_angelo_guard_rna_check_int_precomputed(const PointerRNA *ptr,
                                                PropertyRNA *prop,
                                                const int value,
                                                const int hardmin,
                                                const int hardmax,
                                                const bool check_range)
{
  if (!check_range) {
    return false;
  }
  if (PyErr_Occurred()) {
    return true;
  }
  const bool has_min = hardmin > (INT_MIN / 2);
  const bool has_max = hardmax < (INT_MAX / 2);
  if ((has_min && value < hardmin) || (has_max && value > hardmax)) {
    PyErr_Format(
        PyExc_ValueError,
        "[RNA_RANGE] Integer value %d for '%s.%s' is outside allowed hard range [%d, %d].",
        value,
        RNA_struct_identifier(ptr->type),
        RNA_property_identifier(prop),
        hardmin,
        hardmax);
    return true;
  }
  return false;
}

bool BPY_angelo_guard_rna_float_refused(const PointerRNA *ptr,
                                        PropertyRNA *prop,
                                        const double value,
                                        const bool check_range)
{
  if (ptr == nullptr || prop == nullptr || !BPY_angelo_guard_rna_active()) {
    return false;
  }
  float hardmin = -FLT_MAX;
  float hardmax = FLT_MAX;
  if (check_range && std::isfinite(value)) {
    BPY_angelo_guard_rna_effective_float_range(ptr, prop, &hardmin, &hardmax);
  }
  return BPY_angelo_guard_rna_check_float_precomputed(
      ptr, prop, value, hardmin, hardmax, check_range);
}

bool BPY_angelo_guard_rna_int_refused(const PointerRNA *ptr,
                                      PropertyRNA *prop,
                                      const int value,
                                      const bool check_range)
{
  if (!check_range || ptr == nullptr || prop == nullptr || !BPY_angelo_guard_rna_active()) {
    return false;
  }
  int hardmin = INT_MIN;
  int hardmax = INT_MAX;
  BPY_angelo_guard_rna_effective_int_range(ptr, prop, &hardmin, &hardmax);
  return BPY_angelo_guard_rna_check_int_precomputed(
      ptr, prop, value, hardmin, hardmax, check_range);
}

bool BPY_angelo_guard_rna_float_array_refused(const PointerRNA *ptr,
                                              PropertyRNA *prop,
                                              const float *values,
                                              const int len,
                                              const bool check_range)
{
  if (ptr == nullptr || prop == nullptr || values == nullptr || len <= 0 ||
      !BPY_angelo_guard_rna_active())
  {
    return false;
  }
  float hardmin = -FLT_MAX;
  float hardmax = FLT_MAX;
  if (check_range) {
    BPY_angelo_guard_rna_effective_float_range(ptr, prop, &hardmin, &hardmax);
  }
  for (int i = 0; i < len; ++i) {
    if (BPY_angelo_guard_rna_check_float_precomputed(
            ptr, prop, double(values[i]), hardmin, hardmax, check_range))
    {
      return true;
    }
  }
  return false;
}

bool BPY_angelo_guard_rna_int_array_refused(const PointerRNA *ptr,
                                            PropertyRNA *prop,
                                            const int *values,
                                            const int len,
                                            const bool check_range)
{
  if (!check_range || ptr == nullptr || prop == nullptr || values == nullptr || len <= 0 ||
      !BPY_angelo_guard_rna_active())
  {
    return false;
  }
  int hardmin = INT_MIN;
  int hardmax = INT_MAX;
  BPY_angelo_guard_rna_effective_int_range(ptr, prop, &hardmin, &hardmax);
  for (int i = 0; i < len; ++i) {
    if (BPY_angelo_guard_rna_check_int_precomputed(
            ptr, prop, values[i], hardmin, hardmax, check_range))
    {
      return true;
    }
  }
  return false;
}

bool BPY_angelo_guard_rna_collection_raw_set_refused(const PointerRNA *ptr,
                                                     PropertyRNA *prop,
                                                     const char *attr,
                                                     const void *data,
                                                     const int raw_type,
                                                     const int tot)
{
  if (ptr == nullptr || prop == nullptr || data == nullptr || tot <= 0 ||
      !BPY_angelo_guard_rna_active())
  {
    return false;
  }
  if (raw_type == PROP_RAW_FLOAT || raw_type == PROP_RAW_DOUBLE) {
    StructRNA *item_srna = RNA_property_pointer_type(const_cast<PointerRNA *>(ptr), prop);
    PointerRNA item_ptr = item_srna ? PointerRNA{ptr->owner_id, item_srna, nullptr} : *ptr;
    PropertyRNA *item_prop = (item_srna && attr) ? RNA_struct_find_property(&item_ptr, attr) :
                                                   nullptr;
    float hardmin = -FLT_MAX;
    float hardmax = FLT_MAX;
    const bool check_range = (item_prop != nullptr && RNA_property_type(item_prop) == PROP_FLOAT);
    if (check_range) {
      BPY_angelo_guard_rna_effective_float_range(&item_ptr, item_prop, &hardmin, &hardmax);
    }
    const bool bounded = check_range && (hardmin > -1e30f || hardmax < 1e30f);
    if (raw_type == PROP_RAW_FLOAT) {
      const float *vals = static_cast<const float *>(data);
      for (int i = 0; i < tot; ++i) {
        const float v = vals[i];
        if (!std::isfinite(v) || (bounded && (v < hardmin || v > hardmax))) {
          return BPY_angelo_guard_rna_check_float_precomputed(
              item_prop ? &item_ptr : ptr,
              item_prop ? item_prop : prop,
              double(v),
              hardmin,
              hardmax,
              check_range);
        }
      }
    }
    else {
      const double *vals = static_cast<const double *>(data);
      for (int i = 0; i < tot; ++i) {
        const double v = vals[i];
        if (!std::isfinite(v) || (bounded && (v < double(hardmin) || v > double(hardmax)))) {
          return BPY_angelo_guard_rna_check_float_precomputed(
              item_prop ? &item_ptr : ptr,
              item_prop ? item_prop : prop,
              v,
              hardmin,
              hardmax,
              check_range);
        }
      }
    }
  }
  return false;
}

bool BPY_angelo_guard_rna_custom_value_refused(const PointerRNA *ptr,
                                               const char *key,
                                               PyObject *value)
{
  if (ptr == nullptr || value == nullptr || !BPY_angelo_guard_rna_active()) {
    return false;
  }
  if (PyFloat_Check(value)) {
    const double d = PyFloat_AS_DOUBLE(value);
    if (!std::isfinite(d)) {
      char val_buf[48];
      std::snprintf(val_buf, sizeof(val_buf), "%.6g", d);
      PyErr_Format(PyExc_ValueError,
                   "[RNA_VALUE] Non-finite float (%s) assigned to custom property '%s[\"%s\"]'.",
                   val_buf,
                   ptr->type ? RNA_struct_identifier(ptr->type) : "ID",
                   key ? key : "");
      return true;
    }
  }
  return false;
}

void BPY_angelo_guard_rna_typo_attribute_error(StructRNA *type,
                                               PyObject *self_obj,
                                               const char *name)
{
  if (type == nullptr || name == nullptr || !BPY_angelo_guard_rna_active()) {
    return;
  }
  if (!PyErr_ExceptionMatches(PyExc_AttributeError)) {
    return;
  }
  /* Do not collide with renamed Blender 4->5 API hints. */
  if (BPY_angelo_renamed_api_hint(BPyRenamedUse::Attribute, type, nullptr, name) != nullptr) {
    return;
  }

  PyObject *error = PyErr_GetRaisedException();
  if (error == nullptr) {
    return;
  }

  /* Verify the AttributeError actually came from missing `name` on `self_obj` (never rewrite
   * unrelated AttributeErrors raised inside a subclass @property setter!). */
  bool matches_attr = true;
  if (PyObject *err_name = PyObject_GetAttrString(error, "name")) {
    if (PyUnicode_Check(err_name)) {
      const char *en = PyUnicode_AsUTF8(err_name);
      if (en != nullptr && !STREQ(en, name)) {
        matches_attr = false;
      }
    }
    Py_DECREF(err_name);
  }
  else {
    PyErr_Clear();
  }
  if (matches_attr && self_obj != nullptr) {
    if (PyObject *err_obj = PyObject_GetAttrString(error, "obj")) {
      if (err_obj != Py_None && err_obj != self_obj) {
        matches_attr = false;
      }
      Py_DECREF(err_obj);
    }
    else {
      PyErr_Clear();
    }
  }
  if (!matches_attr) {
    PyErr_SetRaisedException(error);
    return;
  }

  const size_t name_len = std::strlen(name);
  const char *best_name = nullptr;
  int best_dist = 3; /* Only suggest matches within edit distance <= 2. */
  if (name_len >= 3) {
    for (StructRNA *cur = type; cur != nullptr; cur = RNA_struct_base(cur)) {
      const ListBaseT<PropertyRNA> *props = RNA_struct_type_properties(cur);
      if (props == nullptr) {
        continue;
      }
      for (PropertyRNA &prop : *props) {
        const char *pid = RNA_property_identifier(&prop);
        if (pid == nullptr || pid[0] == '\0' || STREQ(pid, "rna_type")) {
          continue;
        }
        const size_t plen = std::strlen(pid);
        const int len_diff = int(name_len > plen ? (name_len - plen) : (plen - name_len));
        if (len_diff >= best_dist) {
          continue;
        }
        const int d = damerau_levenshtein(name, name_len, pid, plen);
        if (d < best_dist && d <= int(name_len / 2)) {
          best_dist = d;
          best_name = pid;
        }
      }
    }
  }

  bool rewritten = false;
  if (PyObject *text = PyObject_Str(error)) {
    PyObject *message = nullptr;
    if (best_name != nullptr) {
      message = PyUnicode_FromFormat(
          "[RNA_TYPO] %U. Did you mean '%s'? (Use obj['%s'] for custom properties.)",
          text,
          best_name,
          name);
    }
    else {
      message = PyUnicode_FromFormat(
          "[RNA_TYPO] %U. (Use obj['%s'] for custom properties.)", text, name);
    }
    if (message != nullptr) {
      if (PyObject *args = PyTuple_Pack(1, message)) {
        rewritten = PyObject_SetAttrString(error, "args", args) == 0 &&
                    PyObject_SetAttrString(error, "obj", Py_None) == 0;
        Py_DECREF(args);
      }
      Py_DECREF(message);
    }
    Py_DECREF(text);
  }
  if (!rewritten) {
    PyErr_Clear();
  }
  PyErr_SetRaisedException(error);
}

namespace angelo_guard {

static PyObject *guard_strict_rna(PyObject * /*self*/, PyObject * /*args*/)
{
  return PyBool_FromLong(g_strict_rna_enabled.load(std::memory_order_relaxed) ? 1 : 0);
}

static PyObject *guard_set_strict_rna(PyObject * /*self*/, PyObject *arg)
{
  if (refuse_if_confined("set_strict_rna")) {
    return nullptr;
  }
  const int truth = PyObject_IsTrue(arg);
  if (truth < 0) {
    return nullptr;
  }
  g_strict_rna_enabled.store(truth != 0, std::memory_order_relaxed);
  Py_RETURN_NONE;
}

PyMethodDef rna_guard_methods[] = {
    {"strict_rna", guard_strict_rna, METH_NOARGS, "Whether write-time RNA guardrails are enabled."},
    {"set_strict_rna",
     guard_set_strict_rna,
     METH_O,
     "Enable or disable write-time RNA guardrails (unconfined callers only)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace angelo_guard

}  // namespace blender
