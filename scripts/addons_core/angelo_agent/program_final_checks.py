# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A program commit's final checks (``ProgramVerificationMixin.final_checks``) and the guard before its first live
write (``require_proof_current``): the last evaluation of the stage and of the live scene, then every pre-write check
in one exact fence (doc/angelo/agent_execution.rst, "Exact fences")."""

from .program_jobs import ProgramError

# Stage evaluations final_checks makes while the live settle keeps changing the stage it proved (new work tagged on
# the stage's depsgraph, or a new evaluation generation of it: a handler changed it and evaluated it there).
SETTLE_PASSES = 3


def final_checks(self, stage, before_apply=None):
    """Every check commit makes before its first live write, after the last evaluation of the stage and of the
    live scene.

    Order: evaluate the stage (with its evaluation proofs: modifier budgets, evaluated geometry), then settle the
    live window (drivers and depsgraph handlers can run in both); a settle that changed the stage it proved
    (``program_context.stage_unchanged``: its depsgraph has work of its own, or a new evaluation generation because a
    handler changed and evaluated it) is followed by another evaluation and proof of the stage, until the stage stays
    as proved (bounded: ``SETTLE_PASSES``, else a stale refusal with nothing written). Then, reading only, in one
    exact fence paired with that last settle (``program_context.paired_fence``): stage isolation and validity, the
    controller's preparation fence (a fresh exact precondition of every input, whose own settle asks only about the
    graph's own work and finds nothing to evaluate), fresh revisions and
    fingerprints against the binding (with the bound settings storage), the World a settings write isolates, and
    planned collection creations and
    memberships. Nothing between them can change the
    document, so each input's closure, fingerprint, custom-link admission and revision is read once and serves
    every check (exact_fence). ``final_proof_ends`` records the callback-capable steps begun before the proofs:
    commit writes nothing unless it is unchanged at its first write (``require_proof_current``), so a callback
    step that ever runs inside the span refuses loudly instead of leaving a stale proof (AUD-W4-12 r3).
    """
    from . import exact_fence, program_context, program_preimages
    self.final_proof_ends = None
    window = getattr(self, "window", None)
    for _ in range(SETTLE_PASSES):
        self._update_stage(stage)
        generation = program_context.stage_generation(stage)
        if not program_context.settle(window) or program_context.stage_unchanged(stage, generation):
            break   # Nothing live ran after the stage's evaluation, or it left the stage as proved.
    else:
        raise ProgramError("The scene kept changing while the commit's final checks ran; nothing was written",
                           code="STALE_REVISION")
    proof = exact_fence.ends()
    with program_context.paired_fence(window, settled=proof):   # Paired with the loop's last settle, just made.
        program_preimages.verify_stage(self, stage)   # The stage's stored settings still match their seal.
        if not program_context.stage_proof_holds(stage, getattr(self, "stage_proof", None)):
            self.check_stage(stage)   # Else unchanged since the poll validated it (stage_proof_holds): proved.
        if before_apply is not None:
            before_apply()
        self.verify(stage.binding)
        program_preimages.check_world(self, stage)  # The bound World's identity and sharing before replay.
        from . import stage_time_map
        stage_time_map.check(getattr(self, "scene", None), stage.extras,  # Staged keys still play at their frames,
                             getattr(stage, "scene", None))   # and measured geometry is still what shows.
        from .program_memberships import validate_planned_collections
        validate_planned_collections(self, stage)
    self.final_proof_ends = proof


def require_proof_current(self):
    """Before commit's first live write: no callback-capable step began since final_checks took its proofs."""
    from . import exact_fence
    if getattr(self, "final_proof_ends", None) != exact_fence.ends():
        raise ProgramError("A step that can run scene callbacks ran after the commit's final checks; nothing was "
                           "written", code="INTERNAL_ERROR")
