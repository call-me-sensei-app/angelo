# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Media Studio's operators: references and imports (files, a URL, a drop), folders, the prompt editor, Generate and Enhance.

Split from ``studio.py`` (its 500-line limit); ``studio`` owns the state and re-exports these names."""

import threading
from pathlib import Path

import bpy
from bpy.props import CollectionProperty, EnumProperty, StringProperty
from bpy.types import FileHandler, Operator, OperatorFileListElement

from . import grant_guard  # noqa: E402  (only the person grants: grant_guard.grant)
from . import dialog_disclosure
from . import studio as core   # Rebound state (_jobs) is read through the module.
from .provider_registry import is_coding
from .studio_generation import GenerationError, enhance_gemini, public_url
from .display_text import describe_error
from .studio_state import error_text
from .ui_kit import paragraph   # Dialog sentences wrap, so a longer translation is never clipped.
from .ui_text import iface_, n_
from .studio_input import state_for
from .studio import (  # noqa: E402 (studio imports this module after defining these)
    _enhancement_connections, _enhancement_events, _enhancements, attach, is_studio, library, redraw, selected)

ENHANCE_FAILED = n_("Enhancement failed; original prompt unchanged")


class ANGELO_OT_studio_files(Operator):
    bl_idname = "angelo.studio_files"
    bl_label = "Add Images"
    purpose: EnumProperty(items=[("REFERENCE", "References", ""), ("IMPORT", "Import to library", ""),
                                 ("FRAME_FIRST", "First frame", ""), ("FRAME_LAST", "Last frame", "")])
    area_pointer: StringProperty(options={'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH')
    filepath: StringProperty(subtype='FILE_PATH')
    files: CollectionProperty(type=OperatorFileListElement)
    filter_glob: StringProperty(default="*.png;*.jpg;*.jpeg;*.webp", options={'HIDDEN'})

    def invoke(self, context, event):
        if not self.area_pointer:
            self.area_pointer = str(context.area.session_uid)
        state_for(self.area_pointer)
        if self.filepath or self.files:
            return self.execute(context)  # Native OS/FileHandler drop.
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        try:
            state = state_for(self.area_pointer)
            paths = [str(Path(self.directory) / f.name) for f in self.files] or [self.filepath]
            if self.purpose == "REFERENCE":
                attach(state, paths)
            elif self.purpose.startswith("FRAME_"):
                from . import studio_video_ui
                studio_video_ui.set_frame(state, "video_" + self.purpose.removeprefix("FRAME_").lower(), paths)
            else:
                folder = "" if state["folder"] in {"ALL", "UNFILED"} else state["folder"]
                for path in paths:
                    library().import_image(path, folder)
                state["notice"] = n_("Images imported to the local library. No provider was called.")
            redraw()
            return {'FINISHED'}
        except (OSError, ValueError) as error:
            self.report({'ERROR'}, error_text(error))
            return {'CANCELLED'}


class ANGELO_FH_studio(FileHandler):
    bl_idname = "ANGELO_FH_studio"
    bl_label = "Media Studio References"
    bl_import_operator = "angelo.studio_files"
    bl_file_extensions = ".png;.jpg;.jpeg;.webp"  # i18n: file extension filter, not text

    @classmethod
    def poll_drop(cls, context):
        return is_studio(context.area)


class ANGELO_OT_studio_url(Operator):
    bl_idname = "angelo.studio_url"
    bl_label = "Add Image URL"
    area_pointer: StringProperty(options={'SKIP_SAVE'})
    url: StringProperty(name="Image URL")

    def invoke(self, context, event):
        state_for(self.area_pointer)
        return context.window_manager.invoke_props_dialog(self, width=450)

    def draw(self, context):
        self.layout.prop(self, "url", text="")
        paragraph(self.layout, iface_("Public HTTPS image link. Downloaded only when you generate."), 390)

    def execute(self, context):
        try:
            parsed = public_url(self.url.strip())
            state = state_for(self.area_pointer)
            if len(state["references"]) >= 4:
                raise ValueError(n_("Use up to four references"))
            import uuid
            state["references"].append({"id": str(uuid.uuid4()), "url": self.url.strip(), "name": parsed.hostname + parsed.path[:50]})
            redraw()
            return {'FINISHED'}
        except (ValueError, GenerationError) as error:
            self.report({'ERROR'}, error_text(error))
            return {'CANCELLED'}


class ANGELO_OT_studio_folder(Operator):
    bl_idname = "angelo.studio_folder"
    bl_label = "New Folder"
    area_pointer: StringProperty(options={'SKIP_SAVE'})
    name: StringProperty(name="Folder name")

    def invoke(self, context, event):
        state_for(self.area_pointer)
        return context.window_manager.invoke_props_dialog(self, width=320)

    def execute(self, context):
        try:
            folder = library().folder(self.name)
            state_for(self.area_pointer).update(folder=folder["id"], grid_scroll=0)
            redraw()
            return {'FINISHED'}
        except ValueError as error:
            self.report({'ERROR'}, error_text(error))
            return {'CANCELLED'}


class ANGELO_OT_studio_prompt(Operator):
    bl_idname = "angelo.studio_prompt"
    bl_label = "Prompt Editor"
    area_pointer: StringProperty(options={'SKIP_SAVE'})
    prompt: StringProperty(name="Prompt", translation_context="Angelo")
    enhanced: bpy.props.BoolProperty(options={'SKIP_SAVE'})

    def invoke(self, context, event):
        state = state_for(self.area_pointer)
        state.update(prompt_dialog={"enhanced": self.enhanced}, expanded_prompt=self.prompt,
                     field_focus="expanded_prompt", caret=len(self.prompt), selection=None)
        redraw()
        return {'FINISHED'}

    def draw(self, context):
        self.layout.label(text="Improved prompt · original kept for Undo" if self.enhanced else "Generation prompt")
        self.layout.prop(self, "prompt", text="")
        paragraph_lines = self.prompt.splitlines() or [""]
        for line in paragraph_lines[:14]:
            self.layout.label(text=line[:85])

    def execute(self, context):
        state = state_for(self.area_pointer)
        if self.enhanced:
            state["original_prompt"] = state["prompt"]
            state["enhanced"] = None
        state["prompt"] = self.prompt[:16000]
        redraw()
        return {'FINISHED'}


class ANGELO_OT_studio_generate(Operator):
    bl_idname = "angelo.studio_generate"
    bl_label = "Generate with API Credits"
    area_pointer: StringProperty(options={'SKIP_SAVE'})

    def consent_target(self, context):
        """Nothing beyond the request snapshot it takes at invoke, which is what it starts."""
        return None

    def invoke(self, context, event):
        from . import ui
        try:
            state = state_for(self.area_pointer)
            model = selected(state)
            if not model or not model["ready"]:
                raise ValueError(n_("Connect this model's API account in AI Providers"))
            if state["kind"] == "VIDEO":
                return self._invoke_video(context, state, model)
            from . import studio_provider_ui
            if not state["prompt"].strip() and (
                    state["kind"] == "IMAGE" and not studio_provider_ui.prompt_optional(state, model)
                    or state["kind"] != "IMAGE" and not state["references"]):
                raise ValueError(n_("Describe what you want to generate"))
            self._scope = binding_scope(model)   # The key this dialog shows and bills (start_job).
            opts = studio_provider_ui.collect_options(state, model)
            from .studio_generation import validate_generation
            validate_generation(model["mode"], model["id"], state["prompt"], opts, state["references"])
            self._snapshot = {k: state[k] for k in ("kind", "prompt", "aspect", "resolution", "quality", "background", "size", "polycount", "texture", "folder")}
            self._snapshot["options"] = opts
            self._snapshot["references"] = [dict(r) for r in state["references"]]
            if state["kind"] == "3D":   # Its price and what is sent, as shown under Generate (studio_3d_price).
                from . import studio_3d_price
                self._snapshot.update(price=studio_3d_price.estimate(state, model),
                                      price_line=studio_3d_price.price_line(state, model),
                                      prompt_unused=studio_3d_price.prompt_unused(state, model))
            else:   # An image's price, from the same row Flows use (flow_prices): unknown says so, never $0.
                from . import media_disclosure
                price, line = media_disclosure.image_price(model, state)
                self._snapshot.update(price=price, price_line=line)
            self._model = dict(model)
            return context.window_manager.invoke_props_dialog(self, width=440, confirm_text=iface_("Generate"))
        except (ValueError, GenerationError) as error:
            self.report({'ERROR'}, error_text(error))
            return {'CANCELLED'}

    def _invoke_video(self, context, state, model):
        """A video's confirmation: everything checked first (fal_video.validate), with its price."""
        from . import fal_video, flow_prices, studio_video_ui
        from .ui import generation_binding
        self._scope = binding_scope(model)   # The key this dialog shows and bills (start_job).
        options, inputs = studio_video_ui.options(state, model), studio_video_ui.inputs(state)
        fal_video.validate_any(model["id"], state["prompt"], options, inputs)
        price = flow_prices.estimate(model["mode"], model["id"], studio_video_ui.price_options(state, model),
                                     len(inputs["references"]))
        self._snapshot = {"kind": "VIDEO", "prompt": state["prompt"], "folder": state["folder"], "options": options,
                          "inputs": inputs, "price": price, "price_line": studio_video_ui.price_line(state, model),
                          "references": [r for r in (inputs["first"], inputs["last"], *inputs["references"],
                                                     *inputs["videos"]) if r]}
        self._model = dict(model)
        return context.window_manager.invoke_props_dialog(self, width=460, confirm_text=iface_("Generate video"))

    def _draw_video(self, model, state, context):
        # Every sentence names the provider the job actually goes to (2.2.0 audit of F5final16: a BytePlus Seedance
        # job's dialog said fal, which neither bills it, receives its images nor can cancel it), and Generate video
        # runs only after a pass that drew all of it whole in a dialog its window can hold (dialog_disclosure).
        from . import media_disclosure
        inputs = state["inputs"]
        images = sum(1 for key in ("first", "last") if inputs.get(key)) + len(inputs.get("references") or ())
        dialog = dialog_disclosure.Dialog('studio_generate_video', 460)
        for text, icon in media_disclosure.confirmation(model, "VIDEO", images, state["price_line"],
                                                        len(inputs.get("videos") or ())):
            dialog.add(text, icon)
        if not model["verified"] and not model.get("team"):
            dialog.add(iface_("Key/model access has not been verified yet."), 'ERROR')
        self._offered = dialog.draw(self.layout, context)

    def draw(self, context):
        model, state = self._model, self._snapshot
        if state["kind"] == "VIDEO":
            return self._draw_video(model, state, context)
        # Its price, who bills it and who receives its images, from the binding it resolved to (media_disclosure).
        from . import media_disclosure
        dialog = dialog_disclosure.Dialog('studio_generate', 440)   # Every sentence whole, as the video's.
        for text, icon in media_disclosure.confirmation(model, state["kind"], len(state["references"]), state["price_line"]):
            dialog.add(text, icon)
        if state.get("prompt_unused"):
            dialog.add(iface_("Only the image is sent: this model takes no prompt with an image."), 'INFO')
        dialog.add(iface_(media_disclosure.ONE_OUTPUT))
        if model["mode"] == "meshy_api" and not str(model["id"]).startswith("meshy-t3") and state["texture"] and not state["references"]:
            dialog.add(iface_("Two billable stages: geometry preview + textured refine."), 'INFO')
        if not model["verified"] and not model.get("team"):
            dialog.add(iface_("Key/model access has not been verified yet."), 'ERROR')
        dialog.add(iface_("Nothing is inserted into the scene automatically."))
        self._offered = dialog.draw(self.layout, context)

    def execute(self, context):
        try:
            if not hasattr(self, "_snapshot"):
                raise ValueError(n_("Generate must be confirmed in Media Studio"))
            if not dialog_disclosure.still_fits(context, getattr(self, "_offered", False)):   # Its dialog never drew all it commits to (disclosure_gate).
                raise ValueError(dialog_disclosure.WITHHELD)
            state, model = self._snapshot, self._model
            folder = state["folder"] if state["folder"] not in {"ALL", "UNFILED"} else ""
            if state["kind"] == "VIDEO":
                start_job("VIDEO", state["prompt"].strip(), model, folder, state["options"], state["references"], scope=self._scope,
                          inputs=state["inputs"], price=state["price"])
                state_for(self.area_pointer)["notice"] = ""   # "Frame added…" is done; the card shows the job.
                redraw()
                return {'FINISHED'}
            start_job(state["kind"], state["prompt"].strip(), model, folder,
                      state.get("options") or {k: state[k] for k in ("aspect", "resolution", "quality", "background", "size", "polycount", "texture")},
                      state["references"], price=state.get("price"), scope=self._scope)
            return {'FINISHED'}
        except (OSError, ValueError, GenerationError) as error:
            self.report({'ERROR'}, error_text(error))
            return {'CANCELLED'}


KEY_CHANGED = n_("This account's key changed after you opened Generate; nothing was sent. Generate again to review it")


def binding_scope(model):
    """The credential scope of ``model``'s account now, kept by each surface when it shows its paid action (Generate,
    Photo Drop's card, Markup's question), or None with no usable binding: ``start_job`` sends only on it."""
    from . import ui
    from .connection_access import scope_of
    return scope_of(model, ui.generation_binding)   # The resolver start_job uses.


_UNSHOWN = object()
UNSHOWN = n_("Nothing was sent: this request didn't say which account key its confirmation showed")


def start_job(kind, prompt, model, folder, options, references, inputs=None, price=None, *, scope=_UNSHOWN):
    """A confirmed generation: a library record and its job, billed to ``model``'s exact account (a ``model_options``
    entry). Generate and the viewport's photo drop (``photo_drop``) both start here. Returns the record. A video
    passes its ``inputs`` (frames, references, reference video: ``studio_video_ui.inputs``); a video or a 3D model
    passes its estimated ``price`` (None when unknown), kept on the record. ``scope``: the binding's credential scope
    when the surface showed its paid action (``binding_scope``): a key replaced since then, in another window or by a
    team change, sends nothing (Codex r2 MUST 4, as studio_agent.precondition); a caller that passes none sends nothing
    either, with a reason the person sees (``UNSHOWN``), never an exception they can't read."""
    from . import ui
    # Recheck the exact account/model after confirmation. Don't use the
    # stale key cached in a dialog if the user removed/replaced it.
    if scope is _UNSHOWN:
        raise ValueError(UNSHOWN)
    binding = ui.generation_binding(model["connection"])
    if binding.scope_digest() != scope:
        raise ValueError(KEY_CHANGED)
    library()
    if len(core._jobs.active) >= 4:
        raise ValueError(n_("Four generations are already running"))
    asset = library().add(kind, prompt, model["name"], model["connection"], folder, mode=binding.mode,
                          model_id=model["id"], options=dict(options), reference_names=[r["name"] for r in references],
                          **({"price": price} if price is not None or kind in {"VIDEO", "3D"} else {}))
    core._jobs.start(asset, binding, asset["options"], references if inputs is None else inputs)
    redraw()
    return asset


start_job = grant_guard.entry(start_job)


def enhancement_binding():
    from . import ui
    config = library().enhancer
    identity = config["connection"]
    if identity == "AUTO_GEMINI":
        records = [r for r in ui.generation_connections() if ui.gemini_text_ready(r)]
        if len(records) != 1:
            raise ValueError(n_("Add a Gemini API key in AI Providers") if not records else n_("Choose which Gemini account AI Enhance should use in AI Providers"))
        record = records[0]
    else:
        record = ui.find_connection(identity)
        if not record:
            raise ValueError(n_("The selected enhancer connection is missing. Open AI Providers."))
    if not is_coding(record):
        if not ui.gemini_text_ready(record):
            raise ValueError(n_("Choose Gemini or a connected coding model for AI Enhance"))
    elif not ui.connection_ready(record):
        raise ValueError(n_("Reconnect the selected enhancer in AI Providers"))
    return record, dict(config)


class ANGELO_OT_studio_enhance(Operator):
    bl_idname = "angelo.studio_enhance"
    bl_label = "Enhance Media Studio Prompt"
    area_pointer: StringProperty(options={'SKIP_SAVE'})

    def consent_target(self, context):
        """The prompt, kind and model of its Media Studio area, and the connection that enhances it."""
        try:
            binding = enhancement_binding()[0].get("id")
        except ValueError:   # No enhancer set (enhancement_binding's refusal): absent at invoke and confirm alike.
            binding = None
        from .studio_input import _views   # Read only: ``state_for`` clears the area's field focus.
        state = _views.get(int(self.area_pointer or 0))
        return [state.get("prompt"), state.get("kind"), selected(state), binding] if state is not None else None

    def invoke(self, context, event):
        try:
            record, config = enhancement_binding()
            self._name = iface_("{account} · {model}", account=record["name"], model=config["model"])
            self._binding = (record.get("id"), config.get("model"))   # What the dialog shows; execute sends to it only.
            state_for(self.area_pointer)
            return context.window_manager.invoke_props_dialog(self, width=420, confirm_text=iface_("Enhance prompt"))
        except ValueError as error:
            state_for(self.area_pointer)["notice"] = describe_error(error)
            redraw()
            self.report({'ERROR'}, error_text(error))
            return {'CANCELLED'}

    def draw(self, context):
        dialog = dialog_disclosure.Dialog('studio_enhance', 420)   # Enhance prompt only after a pass that drew it all.
        dialog.add(self._name)
        dialog.add(iface_("Uses this account's credits or subscription allowance."))
        dialog.add(iface_("Text only. Original prompt preserved; review before applying."))
        self._offered = dialog.draw(self.layout, context)

    def execute(self, context):
        from . import ui
        from .studio_enhance import enhance_native
        try:
            state = state_for(self.area_pointer)
            if state.get("enhancing") or not state["prompt"].strip():
                raise ValueError(n_("Enter a prompt and wait for any running enhancement"))
            if not dialog_disclosure.still_fits(context, getattr(self, "_offered", False)):   # Its dialog never drew all it commits to (disclosure_gate).
                raise ValueError(dialog_disclosure.WITHHELD)
            record, config = enhancement_binding()
            if (record.get("id"), config.get("model")) != getattr(self, "_binding", None):
                raise ValueError(dialog_disclosure.CHANGED)
            model = selected(state)
            prompt, kind = state["prompt"], state["kind"]
            generation_model = model["name"] if model else kind
            key = ui._memory_keys.get(record["id"], "")
            access = None if is_coding(record) else ui.gemini_text_binding(record)
            settings, models = (ui.connection_settings(record["mode"], record=record), ui.catalogs().entries.get(record["id"], [])) if is_coding(record) else ({}, [])
            cancel = threading.Event()
            _enhancements[self.area_pointer] = cancel
            _enhancement_connections[self.area_pointer] = record["id"]
            state["enhancing"] = True
            pointer, directory, transport = str(self.area_pointer), library().directory, core._jobs.transport

            def run():
                try:
                    reply = (enhance_native(directory, record, settings, key, config["model"], models, prompt, kind, generation_model, cancel)
                        if is_coding(record) else enhance_gemini(access, config["model"], prompt, kind, generation_model, transport))
                    result = {"enhanced": reply, "notice": n_("Enhanced prompt ready. Review & apply to replace your draft.")}
                except Exception as error:
                    def redact(text):
                        return access.redact(text) if access is not None else text.replace(key, "[REDACTED]") if key else text
                    result = {"notice": describe_error(error, ENHANCE_FAILED, redact)}
                if not cancel.is_set():
                    _enhancement_events.put((pointer, result))
            try:
                threading.Thread(target=run, daemon=True, name="AngeloPromptEnhance").start()
            except RuntimeError:   # No thread to enhance on (``thread_start``): it ends now, as one that failed.
                _enhancement_events.put((pointer, {"notice": ENHANCE_FAILED}))
            redraw()
            return {'FINISHED'}
        except ValueError as error:
            self.report({'ERROR'}, error_text(error))
            return {'CANCELLED'}


grant_guard.guard(ANGELO_OT_studio_generate, ANGELO_OT_studio_enhance)   # Only the person's click grants (grant_guard).
