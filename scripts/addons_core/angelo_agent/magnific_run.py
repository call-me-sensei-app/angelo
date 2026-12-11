# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""End-to-end execution, auto-delivery, and Blender menu hooks for ``angelo.magnific_finish``.

Split from ``magnific_ops.py`` (strict 320-line cap) so ``ANGELO_OT_magnific_finish`` can capture a
live viewport, render result, material texture, or Media Studio image, submit a real async Magnific
job through ``studio_ops.start_job`` with credential-scope binding, and auto-deliver the finished
packed image back to the chosen Blender target when ``studio.pump`` sees the job become ready.
"""

from pathlib import Path
import uuid

from . import dialog_disclosure, magnific_models, owned_paths
from .ui_text import iface_, n_, rpt_

_pending = {}   # asset_id -> {"target", "node_name", "object_name", "name"}
_menu_hooks = []


def ready_model(model_id):
    """Return the first ready Magnific ``model_options`` entry matching ``model_id``, or raise."""
    from . import studio_state, ui
    entries = studio_state.model_options("IMAGE", ui.generation_connections(), ui.generation_health())
    found = next((m for m in entries if m.get("mode") == "magnific_api" and m["id"] == model_id and m.get("ready")),
                 None)
    if found is None:
        raise ValueError(n_("Connect a Magnific / Freepik account in AI Providers"))
    return found


def prepare_invoke(op, context):
    """Validate operator properties and capture the credential scope shown in the dialog."""
    magnific_models.spec(op.model)
    magnific_models.valid_source(op.source)
    magnific_models.valid_target(op.target)
    if getattr(op, "image_path", ""):
        op._model, op._scope = None, None
        return
    from . import studio_ops
    model = ready_model(op.model)
    op._model = dict(model)
    op._scope = studio_ops.binding_scope(model)


def draw_fields(op, context):
    """Draw editable finishing options above the billing disclosure in ``ANGELO_OT_magnific_finish``."""
    layout = op.layout
    info = magnific_models.spec(op.model)
    layout.prop(op, "model")
    if not getattr(op, "image_path", "") and not getattr(op, "asset_id", ""):
        layout.prop(op, "source")
    layout.prop(op, "target")
    if op.target == "MATERIAL" or op.source == "MATERIAL_TEXTURE":
        layout.prop(op, "node_name")
    if info.get("prompt_supported"):
        layout.prop(op, "prompt")
    if info.get("max_images", 1) >= 2 and not getattr(op, "image_path", ""):
        layout.prop(op, "reference_path")


def disclosure_lines(op):
    """Return ``[(sentence, icon)]`` for ``dialog_disclosure.Dialog`` in ``ANGELO_OT_magnific_finish``."""
    from . import media_disclosure
    info = magnific_models.spec(op.model)
    model = getattr(op, "_model", None)
    if model:
        ref_count = 2 if getattr(op, "reference_path", "").strip() else 1
        _price, price_line = media_disclosure.image_price(model, {})
        return media_disclosure.confirmation(model, "IMAGE", ref_count, price_line)
    return [
        (iface_("{model} · Freepik / Magnific", model=info["name"]), 'NONE'),
        (iface_("Uses this Freepik / Magnific account, not your coding subscription."), 'NONE'),
        (iface_("Sends the captured image to Freepik / Magnific inside the request."), 'NONE'),
    ]


def _capture_references(op, bpy_mod, context):
    from . import magnific_ops, studio
    studio.library()
    if op.source == "STUDIO_ASSET" and getattr(op, "asset_id", ""):
        asset = studio.library().assets.get(op.asset_id)
        if not asset or asset.get("kind") != "IMAGE" or asset.get("status") != "ready" or not asset.get("files"):
            raise ValueError(n_("Choose a ready Media Studio image to finish with Magnific"))
        source_path = studio.library().checked_file(asset, asset["files"][0])
    else:
        store = owned_paths.require_writable(studio._references.directory)
        store.mkdir(parents=True, exist_ok=True, mode=0o700)
        capture_path = store / (str(uuid.uuid4()) + ".png")
        source_path = Path(magnific_ops.capture_source_image(
            bpy_mod, context, op.source, capture_path, node_name=op.node_name))
    references = [{"id": source_path.stem, "path": str(source_path), "name": source_path.name}]
    extra = getattr(op, "reference_path", "").strip()
    if extra:
        extra_path = Path(extra)
        if not extra_path.is_file() or extra_path.is_symlink():
            raise ValueError(n_("Second Magnific reference image is missing"))
        references.append({"id": extra_path.stem, "path": str(extra_path), "name": extra_path.name})
    return references


def start_finish(op, bpy_mod, context):
    """Execute a confirmed ``ANGELO_OT_magnific_finish``: deliver direct path OR capture + submit async job."""
    from . import magnific_ops
    if not dialog_disclosure.still_fits(context, getattr(op, "_offered", False)):
        raise ValueError(dialog_disclosure.WITHHELD)
    if getattr(op, "image_path", ""):
        magnific_ops.deliver_result(bpy_mod, context, op.target, op.image_path, node_name=op.node_name)
        return {"delivered": True}
    from . import studio_ops
    model = getattr(op, "_model", None) or ready_model(op.model)
    scope = getattr(op, "_scope", None)
    references = _capture_references(op, bpy_mod, context)
    magnific_models.validate(op.model, op.prompt, None, references)
    asset = studio_ops.start_job("IMAGE", op.prompt.strip(), model, "", {}, references, scope=scope)
    if op.target != "STUDIO_LIBRARY":
        active_obj = getattr(context, "active_object", None) or getattr(context, "object", None)
        _pending[asset["id"]] = {
            "target": op.target, "node_name": op.node_name,
            "object_name": getattr(active_obj, "name", "") if active_obj is not None else "",
            "name": magnific_models.spec(op.model)["name"],
        }
    if callable(report := getattr(op, "report", None)):
        report({'INFO'}, rpt_("Magnific job started; the finished image will appear automatically when ready."))
    return {"asset_id": asset["id"]}


def tick(lib, bpy_mod=None):
    """Deliver any finished Magnific jobs whose target is Image Editor, Material, or Compositor."""
    if not _pending or lib is None:
        return False
    from . import grant_gestures, magnific_ops
    if bpy_mod is None:
        import bpy as bpy_mod
    delivered = False
    for asset_id in list(_pending):
        asset = lib.assets.get(asset_id)
        if asset is None or asset.get("status") in {"failed", "stopped"}:
            _pending.pop(asset_id, None)
            continue
        if asset.get("status") != "ready" or not asset.get("files"):
            continue
        spec = _pending.pop(asset_id)
        try:
            path = lib.checked_file(asset, asset["files"][0])
            obj = (bpy_mod.data.objects.get(spec["object_name"])
                   if spec["target"] == "MATERIAL" and spec.get("object_name") else None)
            magnific_ops.deliver_result(
                bpy_mod, bpy_mod.context, spec["target"], str(path),
                obj=obj, node_name=spec["node_name"], name=spec["name"],
            )
            grant_gestures.landed()
            delivered = True
        except (OSError, ValueError, RuntimeError) as error:
            print("Angelo: Magnific auto-delivery failed:", error)
    return delivered


def _render_menu(self, context):
    self.layout.separator()
    op = self.layout.operator("angelo.magnific_finish", text=iface_("Finish Render with Magnific…"),
                              translate=False, icon='SHADERFX')
    op.source, op.target = "RENDER_RESULT", "IMAGE_EDITOR"


def _image_menu(self, context):
    self.layout.separator()
    op = self.layout.operator("angelo.magnific_finish", text=iface_("Finish with Magnific…"),
                              translate=False, icon='SHADERFX')
    op.source, op.target = "RENDER_RESULT", "IMAGE_EDITOR"


def register_menus():
    import bpy
    for menu_name, draw_fn in (("TOPBAR_MT_render", _render_menu), ("IMAGE_MT_image", _image_menu)):
        menu = getattr(bpy.types, menu_name, None)
        if menu is not None and (menu_name, draw_fn) not in _menu_hooks:
            menu.append(draw_fn)
            _menu_hooks.append((menu_name, draw_fn))


def unregister_menus():
    _pending.clear()
    try:
        import bpy
    except ImportError:
        _menu_hooks.clear()
        return
    for menu_name, draw_fn in reversed(_menu_hooks):
        menu = getattr(bpy.types, menu_name, None)
        if menu is not None:
            try:
                menu.remove(draw_fn)
            except ValueError:
                pass
    _menu_hooks.clear()
