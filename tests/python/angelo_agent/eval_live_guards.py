# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's run guards: which connections a billed run may use, and the per-task outcome counts.

Re-exported by ``eval_live_tasks`` (``live.refusal_reasons``, ``live.TEAM_MODES``, ``live.task_outcomes``), so the
launchers and host tests keep their names. Dependency-free like it: nothing here starts a provider or touches Blender.
"""


TEAM_MODES = ("claude_team", "codex_team")
TEAM_PREFIX = "team:"  # --team-mode: the connection is the signed-in team's, resolved in the trial.


def refusal_reasons(authorized, connection_id):
    """Why a run must not start; empty means both explicit guards are present."""
    import uuid
    reasons = []
    if authorized is not True:
        reasons.append("pass --authorize-billed-runs to confirm that every planned message is billed")
    if str(connection_id).startswith(TEAM_PREFIX):
        if connection_id[len(TEAM_PREFIX):] not in TEAM_MODES:
            reasons.append("--team-mode must be one of %s" % ", ".join(TEAM_MODES))
    elif not connection_id:
        reasons.append("pass --connection-id with the one existing connection to use")
    else:
        try:
            if str(uuid.UUID(connection_id)) != connection_id:
                raise ValueError
        except (ValueError, AttributeError, TypeError):
            reasons.append("--connection-id must be a connection UUID in its lowercase canonical form")
    return reasons


def task_outcomes(records, tasks=None):
    """Completion, host-check and grade counts per task id (``eval_grading.task_outcomes``)."""
    import eval_grading
    return eval_grading.task_outcomes(records, tasks)
