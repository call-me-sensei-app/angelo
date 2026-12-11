/* SPDX-FileCopyrightText: 2017 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#include "intern/eval/deg_eval_stats.h"

#include "intern/depsgraph.hh"

#include "intern/node/deg_node.hh"
#include "intern/node/deg_node_component.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_operation.hh"

namespace blender::deg {

void deg_eval_stats_aggregate(Depsgraph *graph)
{
  if (!graph->node_eval_times) {
    return;
  }
  Map<const Node *, double> &times = *graph->node_eval_times;
  /* Reset current evaluation stats for ID and component nodes. */
  for (IDNode *id_node : graph->id_nodes) {
    for (ComponentNode *comp_node : id_node->components.values()) {
      times.remove(comp_node);
    }
    times.remove(id_node);
  }
  /* Now accumulate operation timings to components and IDs. */
  for (OperationNode *op_node : graph->operations) {
    const double op_time = times.lookup_default(op_node, 0.0);
    if (op_time == 0.0) {
      continue;
    }
    ComponentNode *comp_node = op_node->owner;
    IDNode *id_node = comp_node->owner;
    times.lookup_or_add(id_node, 0.0) += op_time;
    times.lookup_or_add(comp_node, 0.0) += op_time;
  }
}

}  // namespace blender::deg
