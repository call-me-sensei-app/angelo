/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup edmesh
 *
 * Shared by the Edit Bevels operator files (`doc/angelo/bevel_edit.rst`):
 * `editmesh_bevel_edit.cc` (the operator and its properties), `editmesh_bevel_edit_run.cc` (one
 * edit on one mesh and its facts), `editmesh_bevel_edit_modal.cc` (the Edit Mode drag) and
 * `editmesh_bevel_edit_select.cc` (Select Bevels).
 */

#include "BLI_kdopbvh.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

#include "WM_types.hh"

#include "tools/bmesh_bevel_edit.hh"

namespace blender {

struct BMesh;
struct Main;
struct Object;
struct ReportList;
struct bContext;
struct wmOperator;
struct wmOperatorType;

namespace be = bmesh::bevel_edit;

enum { BEVEL_EDIT_REBUILD = 0, BEVEL_EDIT_REMOVE = 1, BEVEL_EDIT_MEASURE = 2, BEVEL_EDIT_SOFTEN = 3 };

/** The surface's triangles before an edit, for measuring how far the result moved from it. */
struct SurfaceBefore {
  Vector<float3> triangles; /* Three corners each. */
  BVHTree *tree = nullptr;
  float diagonal = 0.0f;

  explicit SurfaceBefore(BMesh *bm);
  ~SurfaceBefore();
  SurfaceBefore(const SurfaceBefore &) = delete;
  SurfaceBefore &operator=(const SurfaceBefore &) = delete;

  /** Largest distance from a vertex on a face of `bm` to this surface, over the surface's size. */
  float max_deviation_of_size(BMesh *bm) const;
};

struct EditFacts {
  int action = BEVEL_EDIT_REBUILD;
  int softened_edges = 0;
  /** Bevel groups left out because they would change hidden geometry (Edit Mode). */
  int groups_hidden = 0;
  be::RebevelResult rebevel;
  /** Over the strips found: mean width, median segments and profile, and each one's range (the
   * bevels of one mesh may differ). */
  float mean_width = 0.0f;
  float width_min = 0.0f;
  float width_max = 0.0f;
  int segments = 0;
  int segments_min = 0;
  int segments_max = 0;
  float profile = -1.0f;
  float profile_min = -1.0f;
  float profile_max = -1.0f;
  float deviation_of_size = 0.0f;
  /** The mesh's bounding-box diagonal before the edit. */
  float size = 0.0f;
  double milliseconds = 0.0;

  bool changed() const
  {
    return action == BEVEL_EDIT_SOFTEN ? softened_edges > 0 :
           action == BEVEL_EDIT_REBUILD ? rebevel.bevel_calls > 0 :
           action == BEVEL_EDIT_REMOVE && rebevel.unbevel.groups > 0;
  }
};

be::DetectParams detect_params_from(wmOperator *op, bool only_selected, bool skip_hidden);
be::RebevelParams rebevel_params_from(wmOperator *op);

/**
 * Detect, then remove or rebuild (or soften, or measure on a copy) on `bm`. Selects the result's
 * faces (rebuild, soften) or the restored edges (remove) when `select` is set.
 *
 * `before`: the surface before the edit when the caller keeps it (the drag, which applies many
 * times from one start); the deviation is then left for the caller to measure once. Without it,
 * the surface is read here and the deviation measured.
 */
EditFacts run_edit(BMesh *bm,
                   const be::DetectParams &detect,
                   int action,
                   const be::RebevelParams &rebevel,
                   bool mark_sharp,
                   bool select,
                   float soften_angle = 0.523599f,
                   const SurfaceBefore *before = nullptr);

void store_facts(Object &ob, const EditFacts &facts, bool tag_for_undo = true);
void report_facts(ReportList *reports, const EditFacts &facts, const char *object_name = nullptr);

void update_edit_mesh(Object *ob);
/** Edit Mode scope, active first, one object per mesh. If any mesh has a selection, only meshes
 * with selections participate. */
Vector<Object *> bevel_edit_objects(bContext *C, Object *active, bool &r_only_selected);
Vector<int> bevel_edit_parent_vertices(const Main &bmain, const Object &mesh_user);
bool bevel_edit_preflight(wmOperator *op, Span<Object *> objects, int action);
wmOperatorStatus bevel_edit_exec(bContext *C, wmOperator *op);
void bevel_edit_common_props(wmOperatorType *ot);

/** Temporarily store explicit loop normals as object-space directions through topology edits. */
bool bevel_edit_store_normals(BMesh *bm);
void bevel_edit_restore_normals(BMesh *bm, bool changed);

/* `editmesh_bevel_edit_modal.cc` */

wmOperatorStatus bevel_edit_invoke(bContext *C, wmOperator *op, const wmEvent *event);
wmOperatorStatus bevel_edit_modal(bContext *C, wmOperator *op, const wmEvent *event);
void bevel_edit_modal_cancel(bContext *C, wmOperator *op);

}  // namespace blender
