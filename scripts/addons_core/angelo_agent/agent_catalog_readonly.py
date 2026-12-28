# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only scene-program direct executor (no stage, no approval cards, no Undo; NO_NUMPY_OK)."""


class _ReadOnlySceneContext:
    """Minimal live-scene read-only context for non-mutating inspection operations (no stage, no Undo)."""

    def __init__(self, window):
        self.window = window
        self.scene = window.scene
        self.view_layer = getattr(window, "view_layer", None)
        objs_prop = getattr(self.view_layer, "objects", None)
        self.active_object = getattr(objs_prop, "active", None)
        self.selected_objects = [o for o in (getattr(self.scene, "objects", ()) or ()) if hasattr(o, "select_get") and o.select_get()]
        self.is_live_card = True
        self.is_read_only = True
        self.extras = {}

    def resolve(self, handle):
        if handle is None:
            return None
        from . import scene_queries
        return scene_queries.resolve_object(self.window, handle)

    def assert_staged(self, obj):
        if obj is None:
            from .refusal_codes import RefusalError
            raise RefusalError("Read-only target object was not found", code="VALIDATION")
        return obj

    def require_owned(self, block):
        return block

    def require_private(self, _block):
        from .refusal_codes import RefusalError
        raise RefusalError("Read-only context forbids scene mutation", code="READ_ONLY")


def execute_read_only_program(window, arguments):
    """Run a strictly read-only ``angelo_scene_program`` directly without staging, approval cards, or Undo."""
    from .agent_catalog_examples import (
        _catalog_summary_pointer,
        is_pure_catalog_program,
        is_read_only_program,
        run_pure_catalog_program,
    )
    if not is_read_only_program(arguments):
        return None
    if is_pure_catalog_program(arguments):
        return run_pure_catalog_program(arguments)
    if window is None or getattr(window, "scene", None) is None:
        return None
    from .action_catalog import validate_operation
    from .action_v400_registry import (
        V400_SCHEMAS,
        _raise_if_failed,
        dispatch_v400_live,
        resolve_v400_operation_refs,
    )
    from .agent_catalog_ux import search_action_catalog
    scene = window.scene
    ro_ctx = _ReadOnlySceneContext(window)
    op_results = []
    for idx, raw_op in enumerate(arguments.get("operations") or ()):
        op = validate_operation(raw_op) if raw_op.get("kind") != "action_catalog_search" else raw_op
        kind, p = op["kind"], op.get("parameters") or {}
        if kind == "action_catalog_search":
            res = search_action_catalog(
                query=p.get("query", ""), category=p.get("category"),
                limit=max(1, min(25, int(p.get("limit", 6)))), compact=p.get("compact"),
                include_schema=bool(p.get("include_schema", False)))
        elif kind in V400_SCHEMAS:
            from .refusal_codes import RefusalError as _RefusalErr
            def _ro_resolve(ref):
                try:
                    return ro_ctx.resolve(ref)
                except _RefusalErr:
                    if isinstance(ref, str) and ref.startswith(("obj:", "doc:")):
                        raise
                    return scene.objects.get(ref) if hasattr(scene, "objects") else None
                except Exception:
                    return scene.objects.get(ref) if hasattr(scene, "objects") else None
            op_resolved = resolve_v400_operation_refs(op, _ro_resolve)
            res = _raise_if_failed(kind, op_resolved, dispatch_v400_live(ro_ctx, op_resolved), context=ro_ctx)
        elif kind == "scene_checkpoint" and str(p.get("operation", "")).upper() in {"LIST", "DIFF"}:
            from .scene_checkpoint_ops import execute_scene_checkpoint
            res = execute_scene_checkpoint(scene, p)
        elif kind == "scene_verify_snapshot" and not p.get("contact_sheet_path"):
            from .agent_verify_ux import run_scene_verify
            res = run_scene_verify(scene, p, is_staged=False)
        elif kind == "char_measure":
            from .char_studio_ops import run_char_measure
            tgt = ro_ctx.assert_staged(ro_ctx.resolve(op.get("target")))
            arm = ro_ctx.resolve(p["armature"]) if p.get("armature") else None
            res = run_char_measure(
                tgt, armature=arm, space=p.get("space", "WORLD"), facing_axis=p.get("facing_axis", "AUTO"),
                include_extremities=p.get("include_extremities", True), include_cameras=p.get("include_cameras", True),
                camera_lens_mm=p.get("camera_lens_mm", 50.0),
                audit_pose_overlap=bool(p.get("audit_pose_overlap", False)),
                include_csv=bool(p.get("include_csv", False)),
                view_layer=ro_ctx.view_layer,
            )
        elif kind == "hand_motion_catalog":
            from .hand_motion_ops import run_hand_motion_catalog
            res = run_hand_motion_catalog(p)
        elif kind == "gltf_conformance_check" and not p.get("sanitize"):
            from .gltf_sanitize import apply_gltf_conformance_check
            res = apply_gltf_conformance_check(ro_ctx, op)
        elif kind == "inspect_hair_cards":
            from .hair_card_studio_ops import run_inspect_hair_cards
            res = run_inspect_hair_cards(ro_ctx, op)
        elif kind in ("motion_backend_inspect", "motion_prompt_timeline"):
            from .motion_studio_v330_ops import execute_read_only_motion_op
            res = execute_read_only_motion_op(ro_ctx, kind, op)
        elif kind == "char_foot_contact" and str(p.get("operation", "")).upper() == "INSPECT":
            from .studios.foot_contact.ops import apply_char_foot_contact
            res = apply_char_foot_contact(ro_ctx, op)
        elif kind == "hair_dynamics_sim" and str(p.get("operation", "")).upper() == "INSPECT":
            from .studios.hair_dynamics.ops import apply_hair_dynamics_sim
            res = apply_hair_dynamics_sim(ro_ctx, op)
        else:
            from .action_kernels import apply_operation
            res = apply_operation(ro_ctx, op)
        op_results.append({"index": idx, "kind": kind, "result": res})
    out = {"success": True, "status": "completed", "read_only": True, "scene_changed": False, "operation_results": op_results}
    if len(op_results) == 1 and op_results[0]["kind"] == "action_catalog_search":
        out["catalog"] = _catalog_summary_pointer(op_results[0]["result"])
    return out
