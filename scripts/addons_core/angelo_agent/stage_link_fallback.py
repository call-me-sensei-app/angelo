# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The stage-link check without native relinking (an older binary), split from ``stage_links``."""

from .program_dependencies import _bpy
from .program_jobs import ProgramError
from .stage_links import ALIASING


def refuse_open(stage, router=None):
    """Without native relinking (an older binary): a stage with a link that needs a copy is refused before it
    evaluates, as before; so is a scene, any collection (its closure cannot be walked) or UI data."""
    from . import stage_routes
    from .program_sync_commit import _python_stored_links
    from .stage_borrowing import _animated
    bpy = _bpy()
    preparing = router is None
    router = stage_routes.Router(stage) if preparing else router
    embedded = stage_routes.owned_embedded_uids(router.blocks)
    links = _python_stored_links()
    pending, visited = list(router.blocks), set()
    while pending:
        block = pending.pop()
        block_uid = int(block.session_uid)
        if block_uid in visited:
            continue
        visited.add(block_uid)
        for _holder, prop, dependency in links(block):
            if dependency is None:
                continue
            uid = int(dependency.session_uid)
            if preparing and isinstance(dependency, bpy.types.Object) and uid in router.bound and prop is not None:
                continue  # finish_stage maps declared object pointers before the first evaluation.
            if uid in embedded:
                pending.append(dependency)
                continue
            if isinstance(dependency, bpy.types.Collection) and uid not in router.owned:
                raise ProgramError(ALIASING, code='INTERNAL_ERROR')
            route, refusal = router.route(dependency, walk=False)
            if route == "private_copy":
                raise ProgramError(ALIASING, code='INTERNAL_ERROR')
            if route == "refused":
                raise ProgramError(refusal, code='UNSUPPORTED')
            if route == "live" and uid not in router.admitted:
                # Without the native reach walk, only a still resource with
                # no outgoing dependency can serve as an inventory boundary.
                if (not isinstance(dependency, stage_routes.live_types()) or _animated(dependency)
                        or any(target != dependency for _owner, _property, target in links(dependency))):
                    raise ProgramError(ALIASING, code='INTERNAL_ERROR')
                router.admitted.add(uid)
                router.allowed.add(uid)
