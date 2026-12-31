# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The background-job card in the chat transcript, below the call that started the job.

``card_layout`` is pure: it returns drawing operations and hit rectangles, so
its geometry is testable without a GPU (``chat_cards`` executes them with the
chat renderer's primitives). The card shows the job's state, a progress bar with
frames and an ETA while it runs, and its receipt once it ends. Its buttons are
ordinary canvas hits, so hover, pressed, keyboard focus (Tab, Return or Space,
Escape) and the disabled look with its reason come from ``canvas_controls``, in
the same visual language as every other chat control, mirrored in Arabic with
the rest of the canvas. All text is translated at display time; records keep
English reasons and notes (the model reads them), and the fixed ones are marked
with ``n_`` where they are written.
"""

from collections.abc import Mapping

from .canvas_controls import DISABLED as DISABLED_ACTION
from . import job_failure_reports as failure_reports
from . import rtl_text, ui_tokens as tk
from .job_store import output_name
from .ui_text import _fill_plain, iface_, join, n_, notice, plural_, stored_recipe

PAD, GAP, BAR = 12, 8, 6
BUTTON_HEIGHT = 28
STOPPING_REASON = n_("The job stops at its next safe point")
MOVED_REASON = n_("The job's output was moved or deleted")
_STATE_ROLES = {"queued": "MUTED", "starting": "RUNNING", "running": "RUNNING", "stopping": "AMBER",
                "done": "TEAL", "cancelled": "MUTED", "failed": "CORAL", "interrupted": "AMBER"}


class _StateColors(Mapping):
    def __getitem__(self, key):
        return getattr(tk, _STATE_ROLES[key])

    def __iter__(self):
        return iter(_STATE_ROLES)

    def __len__(self):
        return len(_STATE_ROLES)


STATE_COLORS = _StateColors()
__getattr__ = tk.forward({
    "TEXT": "TEXT", "MUTED": "MUTED", "BG": "CANVAS", "PANEL": "PANEL", "LINE": "HIGHLIGHT",
    "BUTTON": "LINE", "DISABLED": "DISABLED_FILL", "PRIMARY": "TEXT", "ACTIVE": "RUNNING",
}, __name__)
BAKE_LABELS = {"COMBINED": n_("Combined"), "AO": n_("Ambient Occlusion"), "SHADOW": n_("Shadow"),
               "POSITION": n_("Position"), "NORMAL": n_("Normal"), "UV": n_("UV"), "ROUGHNESS": n_("Roughness"),
               "EMIT": n_("Emit"), "ENVIRONMENT": n_("Environment"), "DIFFUSE": n_("Diffuse"), "GLOSSY": n_("Glossy"),
               "TRANSMISSION": n_("Transmission")}
TITLES = {"RENDER_STILL": n_("Rendering a still"), "RENDER_ANIMATION": n_("Rendering an animation"),
          "RENDER_REGION": n_("Rendering a region over the last render"),
          "BAKE_TEXTURE": n_("Baking textures"), "BAKE_MAPS": n_("Baking a texture set"),
          "BAKE_PHYSICS": n_("Baking physics"),
          "BAKE_SIMULATION": n_("Baking a simulation"), "EXPORT_USD": n_("Exporting USD"),
          "EXPORT_ALEMBIC": n_("Exporting Alembic"),
          "UV_LAYOUT": n_("Laying out UVs"),
          "MOTION": n_("Making motion from words"),
          "MOTION_COMBO": n_("Pose Connector"),
          "MOTION_BETWEEN": n_("Making an in-between"),   # A MOTION job with ``between`` (heading()).
          "MOCAP_VIDEO": n_("Capturing motion from video"),
          # angelo_view's RENDERED shading (job_spec.PREVIEW): the agent's look at the scene camera.
          "RENDER_PREVIEW": n_("Rendering a preview for the agent")}
# Product names, shown as Blender shows them (not translated); any other engine shows its identifier.
ENGINE_NAMES = {"CYCLES": "Cycles", "BLENDER_EEVEE": "EEVEE", "BLENDER_EEVEE_NEXT": "EEVEE",
                "BLENDER_WORKBENCH": "Workbench", "ANGELO_UNREAL": "Unreal 5.9"}
# Cycles' compute backends by their product names (not translated), and why a render used the CPU
# (render_device.shown): the person's or the command line's choice is said plainly, anything else as a warning.
BACKEND_NAMES = {"OPTIX": "OptiX", "CUDA": "CUDA", "HIP": "HIP", "METAL": "Metal", "ONEAPI": "oneAPI"}
CPU_REASONS = {"scene": n_("the scene is set to render on the CPU"),
               "none": n_("Cycles Render Devices in Preferences is set to None"),
               "override": n_("chosen on the command line"),
               "listing": n_("Angelo was still finding the GPUs when it started"),
               "not_set_up": n_("Angelo had not set up the GPU yet"),
               "no_gpu": n_("no GPU that Cycles supports was found"),
               "failed": n_("finding the GPUs failed"),
               "unavailable": n_("Cycles is not enabled"),
               "not_enabled": n_("no {backend} device is enabled in Preferences"),
               "unknown": n_("the device could not be read")}
CHOSEN_CPU = {"scene", "none", "override"}
STATUS_LABELS = {"queued": n_("Queued"), "starting": n_("Starting"), "running": n_("Running"),
                 "stopping": n_("Stopping…"), "done": n_("Done"), "cancelled": n_("Cancelled"), "failed": n_("Failed"),
                 "interrupted": n_("Interrupted")}


# A job a feature started for the person, with its own heading (``label_job``): job id -> an ``n_`` sentence. Display
# only: the record, and what the agent reads of it, never change.
_LABELS = {}


def label_job(job_id, label):
    """Head ``job_id``'s card with ``label`` (marked with ``n_``) instead of its kind's title."""
    if len(_LABELS) > 256:   # A session's few labelled jobs; the oldest go first.
        _LABELS.pop(next(iter(_LABELS)))
    _LABELS[job_id] = label


def heading(record):
    """What the job does, untranslated (an ``n_`` template, or the kind of one Angelo has no title for)."""
    kind = record["kind"]
    if kind == "MOTION" and "between" in (record.get("request") or {}):
        kind = "MOTION_BETWEEN"
    elif kind == "MOTION" and "combo" in (record.get("request") or {}):
        kind = "MOTION_COMBO"
    return _LABELS.get(record.get("id")) or TITLES.get(kind, kind)


def title(record):
    """What the job does, translated (the card's and status bar's heading)."""
    return iface_(heading(record))


def duration(seconds):
    """A short, translated duration: "45 s", "3 min", "1 h 5 min"."""
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return iface_("{seconds} s", seconds=seconds)
    minutes = seconds // 60
    if minutes < 60:
        return iface_("{minutes} min {seconds} s", minutes=minutes, seconds=seconds % 60) if minutes < 10 \
            else iface_("{minutes} min", minutes=minutes)
    return iface_("{hours} h {minutes} min", hours=minutes // 60, minutes=minutes % 60)


def facts_text(record):
    detail, request = record["detail"], record["request"]
    parts = []
    frames = detail.get("frames")
    if isinstance(frames, list) and len(frames) == 2:
        parts.append(iface_("Frame {frame}", frame=frames[0]) if frames[0] == frames[1]
                     else iface_("Frames {start}–{end}", start=frames[0], end=frames[1]))
    if isinstance(detail.get("resolution"), list):
        parts.append("%d×%d" % tuple(detail["resolution"]))
    if detail.get("samples") and detail.get("engine") in {"CYCLES", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"}:
        parts.append(plural_(detail["samples"], "{count} sample", "{count} samples"))
    if record["kind"] == "BAKE_TEXTURE":
        parts.append(iface_("{kind} into {images}", kind=iface_(BAKE_LABELS[request.get("bake_type", "COMBINED")]),
                            images=", ".join(detail.get("images", []))))
    if record["kind"] == "BAKE_MAPS":
        from .bake_maps_text import facts_line
        parts += facts_line(record)
    if detail.get("caches"):
        parts.append(plural_(detail["caches"], "{count} cache", "{count} caches"))
    if detail.get("objects"):
        parts.append(", ".join(detail["objects"]))
    if request.get("format") and record["kind"].startswith("RENDER"):   # The scene's own one for SCENE.
        image = detail.get("format")
        parts.append(image["file_format"] if isinstance(image, dict) and image.get("file_format") else request["format"])
    if type(detail.get("frame_step")) is int and detail["frame_step"] > 1:
        parts.append(plural_(detail["frame_step"], "every {count} frame", "every {count} frames"))
    return join(parts)


def device_text(record):
    """``(text, colour)``: the device its Cycles session used, as the session began; or None."""
    shown = record["detail"].get("device_shown")
    if not isinstance(shown, dict):
        return None
    backend = BACKEND_NAMES.get(shown.get("backend"), shown.get("backend") or "")
    if shown.get("gpu"):
        names = list(shown.get("names") or [])[:4] + (["CPU"] if shown.get("cpu") else [])  # i18n: as Cycles names it
        if not names:
            return iface_("On the GPU ({backend})", backend=backend), tk.MUTED
        return iface_("On the GPU: {device} ({backend})", device=" + ".join(names), backend=backend), tk.MUTED
    reason = shown.get("reason") if shown.get("reason") in CPU_REASONS else "unknown"
    text = iface_(CPU_REASONS[reason], backend=backend) if reason == "not_enabled" else iface_(CPU_REASONS[reason])
    return iface_("On the CPU: {reason}", reason=text), tk.MUTED if reason in CHOSEN_CPU else STATE_COLORS["stopping"]


def kept_text(receipt, sentence=False):
    """The finished frames a stopped or interrupted animation kept, counted in the interface language."""
    # Frames, not files: a render with File Output items or several views writes several files a frame. A record
    # written before ``frames_kept`` was stored counted files, which was the frame count for a plain render.
    done = receipt.get("frames_kept", receipt.get("files"))
    if type(done) is not int or type(receipt.get("frames_total")) is not int:
        return receipt["kept"]  # A record written before the counts were stored.
    if sentence:
        return plural_(receipt["frames_total"], "Kept {done} of {count} frame.", "Kept {done} of {count} frames.",
                       done=done)
    return plural_(receipt["frames_total"], "kept {done} of {count} frame", "kept {done} of {count} frames",
                   done=done)


def rendered_text(receipt):
    """How much of an interrupted render exists: "12 of 120 frames rendered"."""
    done = receipt.get("frames_kept", receipt.get("files"))
    if type(done) is not int or type(receipt.get("frames_total")) is not int:
        return receipt["kept"]
    return plural_(receipt["frames_total"], "{done} of {count} frame rendered", "{done} of {count} frames rendered",
                   done=done)


def progress_text(record):
    """What the job is doing now, or how it ended (translated)."""
    status, detail, receipt = record["status"], record["detail"], record["receipt"]
    if status == "queued":
        return iface_("Waiting for the running job")
    if status == "starting":
        return iface_("Starting…")
    if status == "stopping":
        return iface_("Stopping at the next safe point…")
    percent = int(100 * float(record.get("progress") or 0))
    if status == "running" and detail.get("encoding"):
        return iface_("Making the MP4 from {count} frames…", count=detail.get("frames_total", 0))
    if status == "running" and detail.get("kernels_loading"):   # A one-time compile (job_deadline.observe_kernels).
        return iface_("Preparing Cycles' render kernels: once after an update, it can take a few minutes")
    if status == "running":
        parts = []
        if detail.get("frames_total", 0) > 1:
            parts.append(plural_(detail["frames_total"], "{done} of {count} frame", "{done} of {count} frames",
                                 done=detail.get("frames_done", 0)))
        parts.append(iface_("{percent}%", percent=percent))
        if record.get("eta_s") is not None:
            parts.append(iface_("about {time} left", time=duration(record["eta_s"])))
        return join(parts)
    elapsed = (record["ended"] or 0) - (record["started"] or record["ended"] or 0)
    if status == "done":
        text = iface_("Finished in {time}", time=duration(elapsed))
        if receipt.get("files", 0) > 1:
            text = join([text, plural_(receipt["files"], "{count} file", "{count} files")])
        return text
    if status == "cancelled":
        by = {"time_budget": iface_("Stopped at its time budget"), "agent": iface_("Cancelled by the agent"),
              # Planning started in its chat: queued changes never wait for a press (plan_mode.rst, "Safety").
              "planning": iface_("Cancelled: its chat started planning")}.get(
            record["reason"], iface_("Cancelled"))
        text = join([by, duration(elapsed)]) if record.get("started") else by
        if receipt.get("kept"):
            text = join([text, kept_text(receipt)])
        return text
    if status == "interrupted" and receipt.get("kept"):
        from .job_recovery import NOT_YET
        if receipt.get("note") == NOT_YET:   # Kept in staging until the next start can publish them.
            return iface_(NOT_YET)
        closed = (iface_("The document closed during the render") if record["reason"] == "file_closed"
                  else iface_("Angelo closed during the render"))
        return join([closed, rendered_text(receipt)])
    if status == "failed" and record["reason"]:
        # A fixed reason has a translation; Blender's own text stays as it is, then its report as the person read it.
        return join([part for part in (iface_(record["reason"]), failure_reports.for_person(receipt)) if part])
    return iface_(receipt["note"]) if receipt.get("note") else iface_(STATUS_LABELS.get(status, status))


def _notice_output(record):
    output = output_name(record)
    return (output if output and record["status"] in {"done", "cancelled", "interrupted"}
            and record["receipt"].get("files") else "")


def notice_text(record):
    """The host-only chat row of a job that ended, translated (shown, never stored)."""
    text = iface_("Job {job} · {title}: {state}", job=record["id"], title=title(record), state=progress_text(record))
    output = _notice_output(record)
    return _display_output(text, output) if output else text


_STORED_JOB = "Job {job} ({kind}) {status}"  # i18n: durable English transcript text and the base of its stored recipe
_STORED_OUTPUT = _STORED_JOB + " · {output}"


def stored_notice(record):
    """The plain English text written in the transcript."""
    return stored_notice_row(record)["text"]


def stored_notice_row(record):
    """The durable English row and, with output, the recipe that identifies the literal path."""
    fields = dict(job=record["id"], kind=record["kind"], status=record["status"])
    output = _notice_output(record)
    return notice(_STORED_OUTPUT, **fields, output=str(output)) if output else {"text": _STORED_JOB.format(**fields)}


def _display_output(text, output):
    path = rtl_text.literal(output, path=True)
    if rtl_text.is_visual(text):
        return join((text, path))
    return _fill_plain("{text} · {output}", {"text": text, "output": path})  # i18n: joins formatted text and a literal path


def notice_display(message):
    """A stored job notice as shown: from the live record when Angelo still has it, else as stored."""
    from .job_manager import shared
    jobs = shared()
    record = jobs.record(message["job"]) if jobs is not None else None
    if record is not None:
        return notice_text(record)
    recipe = stored_recipe(message)
    if recipe is not None and recipe[0] == _STORED_OUTPUT:
        fields = recipe[1]
        return _display_output(_STORED_JOB.format(**fields), str(fields["output"]))
    return message["text"]


def _button(ops, rect, label, action, value, reason=None, *, primary=False):
    """A card button; ``reason`` (a message id) makes it disabled. Hover, pressed and focus are ``canvas_controls``'."""
    if reason is not None:
        fill, color = tk.DISABLED_FILL, tk.MUTED
    else:
        fill, color = (tk.TEXT, tk.CANVAS) if primary else (tk.LINE, tk.TEXT)
    ops.append(("rect", *rect, fill, 8))
    ops.append(("text", label, rect[0] + 12, rect[1] + 9, 12, color, rect[2] - 16))
    # A disabled button still answers the pointer: the not-allowed cursor and its reason (canvas_controls).
    ops.append(("hit", rect, action, value) if reason is None else ("hit", rect, DISABLED_ACTION, reason))


def buttons(record, has_output, resume=None):
    """``[(label, action, primary, disabled reason or None)]`` for a record (pure). ``resume``: ``(count, reason)``
    when the render's folder lacks ``count`` of its frames (``job_ui.resume_state``)."""
    status = record["status"]
    rows = []
    if status in {"queued", "starting", "running", "stopping"}:
        rows.append((iface_("Stopping…"), "job_cancel", False, STOPPING_REASON) if status == "stopping"
                    else (iface_("Cancel"), "job_cancel", False, None))
    elif record["receipt"].get("files"):
        rows.append((iface_("Open", "Angelo"), "job_open", True, None if has_output else MOVED_REASON))  # The verb.
    if resume is not None and status not in {"queued", "starting", "running", "stopping"}:
        count, reason = resume
        rows.append((plural_(count, "Render the missing frame", "Render the {count} missing frames"), "job_resume",
                     False, reason))
    rows.append((iface_("Details"), "job_details", False, None))
    return rows


def details_text(record):
    request, detail = record["request"], record["detail"]
    lines = [iface_("Job {job}", job=record["id"]),
             iface_("Time budget: {time}", time=duration(60 * request.get("minutes", 0)))]
    if detail.get("engine"):
        lines.append(iface_("Engine: {engine}", engine=ENGINE_NAMES.get(detail["engine"], detail["engine"])))
    for layer in detail.get("layer_samples", []):
        lines.append(join((layer["name"], plural_(layer["samples"], "{count} sample", "{count} samples"))))
    receipt = record["receipt"]
    if receipt.get("files"):
        lines.append(iface_("Files written: {count}", count=receipt["files"]))
    if receipt.get("kept"):
        lines.append(kept_text(receipt, sentence=True))
    if receipt.get("kept_folder"):   # A publication that failed: what the job wrote, kept (job_manager.kept_outputs).
        lines.append(iface_("Kept in: {folder}", folder=receipt["kept_folder"]))
    if receipt.get("left_published"):   # Moved files a failed publication couldn't move back (Staging.unpublish).
        lines.append(iface_("Left published: {files}", files=", ".join(receipt["left_published"])))
    if receipt.get("images"):
        lines.append(iface_("Images baked: {names}", names=", ".join(receipt["images"])))
    if receipt.get("caches"):
        lines.append(iface_("Caches baked: {count}", count=receipt["caches"]))
    if record.get("kind") == "BAKE_MAPS":
        from .bake_maps_text import receipt_lines
        lines += receipt_lines(receipt)
    if receipt.get("bytes"):
        lines.append(iface_("Size: {megabytes} MB", megabytes="%.1f" % (receipt["bytes"] / 1e6)))
    if receipt.get("missing"):
        lines.append(iface_("Missing: {names}", names=", ".join(receipt["missing"])))
    if receipt.get("unrestored"):
        lines.append(iface_("Angelo did not take back these settings: {names}", names=", ".join(receipt["unrestored"])))
    if receipt.get("note"):
        lines.append(iface_(receipt["note"]))
    lines.append(iface_("Undo does not remove files a job wrote."))
    return "\n".join(lines)


def card_layout(record, x, top, width, wrap, line_height, ui, *, has_output=False, measure=None, resume=None):
    """(ops, height) of one job card. ``ui``: the chat view's ``expanded`` flag for this card.

    ``measure(label, size)`` gives a label's width for its button (longer translations get wider buttons).
    """
    measure = measure or (lambda label, size: len(label) * size * 0.55)
    inner = max(40, width - 2 * PAD)
    ops, y = [], top - PAD - 14
    status = record["status"]
    label = iface_(STATUS_LABELS.get(status, status))
    label_width = measure(label, 12) + 18
    ops.append(("rect", x + PAD, y + 3, 8, 8, STATE_COLORS.get(status, tk.MUTED), 4))
    ops.append(("text", title(record), x + PAD + 16, y, 13, tk.TEXT, inner - label_width - 20))
    ops.append(("text", label, x + width - PAD - label_width + 8, y, 12, STATE_COLORS.get(status, tk.MUTED), label_width))
    facts = facts_text(record)
    if facts:
        y -= line_height
        ops.append(("text", facts, x + PAD, y, 11, tk.MUTED, inner))
    device = device_text(record)
    if device:
        for value, _ in wrap(device[0], inner, 11):
            y -= line_height - 2
            ops.append(("text", value.rstrip(), x + PAD, y, 11, device[1], inner))
    if status in {"queued", "starting", "running", "stopping"}:
        y -= BAR + GAP + 2
        ops.append(("rect", x + PAD, y, inner, BAR, tk.HIGHLIGHT, BAR / 2))
        filled = inner * min(1.0, max(0.0, float(record.get("progress") or 0)))
        if filled >= 1:
            ops.append(("rect", x + PAD, y, max(BAR, filled), BAR, STATE_COLORS[status], BAR / 2))
    for value, _ in wrap(progress_text(record), inner, 12):
        y -= line_height
        ops.append(("text", value.rstrip(), x + PAD, y, 12, tk.TEXT, inner))
    refused = record["detail"].get("resume_refused")
    if isinstance(refused, str):   # Why rendering the rest did not start (a fixed reason is translated).
        for value, _ in wrap(iface_(refused), inner, 11):
            y -= line_height - 2
            ops.append(("text", value.rstrip(), x + PAD, y, 11, STATE_COLORS["failed"], inner))
    output = output_name(record)
    if output:
        y -= line_height - 2
        ops.append(("text", "→ " + output, x + PAD, y, 11, tk.MUTED, inner))
    if ui.get("expanded"):
        for value, _ in wrap(details_text(record), inner, 11):
            y -= line_height - 4
            ops.append(("text", value.rstrip(), x + PAD, y, 11, tk.MUTED, inner))
    y -= GAP + BUTTON_HEIGHT
    bx = x + PAD
    for text, action, primary, reason in buttons(record, has_output, resume):
        button_width = min(inner, max(84, measure(text, 12) + 26))
        if bx > x + PAD and bx + button_width > x + PAD + inner:   # A long translation goes to the next row.
            y -= GAP + BUTTON_HEIGHT
            bx = x + PAD
        _button(ops, (bx, y, button_width, BUTTON_HEIGHT), text, action, record["id"], reason, primary=primary)
        bx += button_width + GAP
    height = top - y + PAD
    return [("rect", x, top - height, width, height, tk.PANEL, 10)] + ops, height
