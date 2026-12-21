# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Plain-language text for agent progress in the chat: step titles, kinds, states, groups and notices.

No ``bpy``: host-testable. Everything here is display text, read at draw time and never sent to a model.
Internal names (tool ids, error codes, exception classes, ids) never reach a headline: an unknown tool or
code falls back to a generic friendly title, and the exact technical text stays under the row's Details.
Every phrase is marked with ``n_`` and translated here (``ui_text``).

API:
    step_kind(message) -> str          one of KINDS: picks the row's stroke icon (chat_rows)
    step_title(message) -> str         the row's title, without a state suffix
    step_status(message) -> str        one of STATUSES: picks the row's chip
    status_label(status) -> str        the chip's text
    status_tone(status) -> str         "teal" | "coral" | "amber" | "neutral"
    friendly_error(text) -> str        a headline for an error text, from its code or exception class
    group_title(messages, live) -> str a turn's work group: live progress, or a summary when done
    group_status(messages, live) -> str
    notice_view(message) -> dict|None  {"tone", "headline", "body"} for host-verified, recovery, script and
                                       plan notices; None leaves the notice as it is drawn today
"""

import re

from . import call_ended
from .chat_titles import (NATIVE, NOT_RUN_STATES, OTHER, delegate_title, happened, in_progress, not_run, studio_title,
                          title_form)
from .legacy_names import current_tool_name
from .ui_text import iface_, join, n_, plural_

KINDS = ("read", "look", "search", "create", "edit", "delete", "material", "render", "script", "generate",
         "file", "job", "consult", "memory", "sculpt", "check", "plan", "work")
STATUSES = ("running", "queued", "needs_you", "failed", "declined", "stopped", "stopped_watching", "reverted",
            "preview", "dry_run", "done", "problems", "warnings", "expired")
# A finished step whose report found something: its chip says so, never a plain "Done" (2.2.0 UI/UX audit FX-1: an
# engine export "Done" while its report said "Written, with problems the engine can't take"). The report's own verdict
# words: engine export and preflight ("errors", "warnings"), rig checks ("fail", "warn").
VERDICT_STATUS = {"errors": "problems", "fail": "problems", "warnings": "warnings", "warn": "warnings",
                  "unverified": "warnings"}
FINISHED = frozenset({"done", "problems", "warnings"})   # The step ran to its end.

_KIND = {
    "angelo_inspect_scene": "read", "angelo_read_data": "read", "angelo_blend_file": "read",
    "angelo_scene_object": "read", "angelo_scene_settings": "read", "angelo_scene_relationships": "read",
    "angelo_scene_delta": "read", "angelo_vertex_group_weights": "read", "angelo_agent_capabilities": "read",
    "angelo_agent_metrics": "read", "angelo_blender_api": "search", "angelo_scene_search": "search",
    "web_search": "search", "WebSearch": "search", "WebFetch": "read", "angelo_view": "look",
    "angelo_sculpt_view": "look", "angelo_inspect_preview": "look", "angelo_create_cube": "create",
    "angelo_scene_program": "edit", "angelo_apply_recipe": "edit", "angelo_expand_recipe": "edit",
    "angelo_apply_batch": "edit", "angelo_set_transform": "edit", "angelo_accept_preview": "edit",
    "angelo_set_workspace_mode": "edit", "angelo_discard_preview": "delete", "angelo_delete_file": "delete",
    "angelo_execute_python": "script", "angelo_script": "script", "angelo_read_reference": "file", "angelo_list_files": "file",
    "angelo_read_file": "file", "angelo_write_file": "file", "angelo_context_folder_write": "file",
    "angelo_attachment_file": "create",   # It adds a picture or a model to the scene (2.2.0 audit RA-3).
    "angelo_context_folder": "file", "angelo_job_start": "job", "angelo_web_check": "check",
    "angelo_game_ready_check": "check",
    "angelo_web_export": "file", "angelo_web_preview": "look", "angelo_app_feature": "edit",
    "angelo_engine_link_status": "check", "angelo_engine_link": "edit", "angelo_download": "edit",
    "angelo_engine_check": "check", "angelo_engine_fix": "edit", "angelo_engine_export": "file",
    "angelo_skeleton_check": "check",
    "angelo_job_cancel": "job", "angelo_delegate": "consult", "angelo_memory_update": "memory",
    "angelo_memory_read": "memory", "angelo_scene_verify": "check", "angelo_genai": "generate",
    "angelo_flow_run": "generate", "angelo_team_library_import": "file", "angelo_team_library_save": "file",
    "angelo_library_search": "search", "angelo_library_import": "create",
    "StructuredOutput": "plan",
}
_PREFIX_KIND = (("angelo_sculpt", "sculpt"), ("angelo_prepare_sculpt", "sculpt"), ("angelo_inspect_sculpt", "sculpt"),
                ("angelo_studio_generate", "generate"), ("angelo_studio_enhance", "generate"),
                ("angelo_studio_import", "create"), ("angelo_studio", "file"), ("angelo_flow", "generate"),
                ("angelo_team", "file"), ("angelo_job", "job"), ("angelo_material", "material"),
                ("angelo_render", "render"), ("angelo_bake", "render"))
# Titles for tools chat_titles does not name, as (done, in progress, not done) like its tables (``title_form``);
# anything else falls back to a generic phrase by its kind, never its id.
# app-name: names the Blender API and manual the lookup tool reads
EXTRA = {"angelo_blender_api": (n_("Looked up how Blender works"), n_("Looking up how Blender works"),
                                n_("Look up how Blender works")),
         "StructuredOutput": (n_("Planned the changes"), n_("Planning the changes"),
                              n_("Plan the changes")),  # The Claude runtime's plan call (claude_stream).
         "angelo_agent_capabilities": (n_("Checked what Angelo can do here"), n_("Checking what Angelo can do here"),
                                       n_("Check what Angelo can do here")),
         "angelo_scene_verify": (n_("Checked the result"), n_("Checking the result"), n_("Check the result")),
         "angelo_scene_search": (n_("Searched the scene"), n_("Searching the scene"), n_("Search the scene")),
         "angelo_scene_object": (n_("Looked at an object"), n_("Looking at an object"), n_("Look at an object")),
         "angelo_scene_settings": (n_("Read scene settings"), n_("Reading scene settings"),
                                   n_("Inspect scene settings")),
         "angelo_scene_relationships": (n_("Read how objects connect"), n_("Reading how objects connect"),
                                        n_("Inspect how objects connect")),
         "angelo_scene_delta": (n_("Read recent scene changes"), n_("Reading recent scene changes"),
                                n_("Inspect recent scene changes")),
         "angelo_vertex_group_weights": (n_("Read vertex weights"), n_("Reading vertex weights"),
                                         n_("Inspect vertex weights")),
         "angelo_set_workspace_mode": (n_("Switched the workspace"), n_("Switching the workspace"),
                                       n_("Switch the workspace")),
         "angelo_genai": (n_("Generated with AI"), n_("Generating with AI"), n_("Generate with AI")),
         "angelo_flow_run": (n_("Ran a generation flow"), n_("Running a generation flow"),
                             n_("Run a generation flow")),
         "angelo_flow_build": (n_("Built a generation flow"), n_("Building a generation flow"),
                               n_("Build a generation flow")),
         "angelo_flow_choose": (n_("Chose a generation flow"), n_("Choosing a generation flow"),
                                n_("Choose a generation flow")),
         "angelo_flow_inspect": (n_("Looked at a generation flow"), n_("Looking at a generation flow"),
                                 n_("Look at a generation flow")),
         "angelo_team_library_import": (n_("Brought in from the team library"),
                                        n_("Bringing in from the team library"),
                                        n_("Bring in from the team library")),
         "angelo_team_library_save": (n_("Saved to the team library"), n_("Saving to the team library"),
                                      n_("Save to the team library")),
         "angelo_library_search": (n_("Searched the Angelo Library"), n_("Searching the Angelo Library"),
                                   n_("Search the Angelo Library")),
         "angelo_library_import": (n_("Added from the Angelo Library"), n_("Adding from the Angelo Library"),
                                   n_("Add from the Angelo Library"))}
_GENERIC = {"read": (n_("Looked at the scene"), n_("Looking at the scene"), n_("Look at the scene")),
            "look": (n_("Looked at the scene"), n_("Looking at the scene"), n_("Look at the scene")),
            "search": (n_("Searched"), n_("Searching"), n_("Run a search")),
            "create": (n_("Added to the scene"), n_("Adding to the scene"), n_("Add to the scene")),
            "edit": (n_("Edited the scene"), n_("Editing the scene"), n_("Edit the scene")),
            "delete": (n_("Removed something"), n_("Removing something"), n_("Remove something")),
            "material": (n_("Worked on materials"), n_("Working on materials"), n_("Work on materials")),
            "render": (n_("Rendered"), n_("Rendering"), n_("Run a render")),
            "script": (n_("Ran a script"), n_("Running a script"), n_("Run a script")),
            "generate": (n_("Generated with AI"), n_("Generating with AI"), n_("Generate with AI")),
            "file": (n_("Worked with files"), n_("Working with files"), n_("Work with files")),
            "job": (n_("Ran a background job"), n_("Running a background job"), n_("Run a background job")),
            "consult": (n_("Asked another model"), n_("Asking another model"), n_("Ask another model")),
            "memory": (n_("Used the Project Brief"), n_("Using the Project Brief"), n_("Use the Project Brief")),
            "sculpt": (n_("Sculpted"), n_("Sculpting the mesh"), n_("Sculpt the mesh")),
            "check": (n_("Checked the result"), n_("Checking the result"), n_("Check the result")),
            "plan": (n_("Planned the changes"), n_("Planning the changes"), n_("Plan the changes")),
            "work": (n_("Worked on the scene"), n_("Working on the scene"), n_("Work on the scene"))}
_STATUS_LABELS = {"running": n_("Running"), "queued": n_("Queued"), "needs_you": n_("Needs you"),
                  "failed": n_("Failed"), "declined": n_("Declined"), "stopped": n_("Stopped"),
                  "stopped_watching": n_("Stopped watching"), "reverted": n_("Reverted"), "preview": n_("Preview"),
                  "dry_run": n_("Dry-run"), "done": n_("Done"), "problems": n_("Done, with problems"),
                  "warnings": n_("Done, with warnings"), "expired": n_("Expired · nothing ran")}
_TONES = {"running": "teal", "queued": "neutral", "needs_you": "amber", "failed": "coral", "declined": "neutral",
          "stopped": "neutral", "stopped_watching": "amber", "reverted": "amber", "preview": "amber",
          "dry_run": "neutral", "done": "teal", "expired": "neutral", "problems": "coral", "warnings": "amber"}
CHIP = {"running": ("running", None), "queued": ("preview", n_("Queued")), "planned": ("preview", n_("Planned")),
        "needs_you": ("needs_you", None), "declined": ("preview", n_("Declined")), "stopped": ("preview", n_("Stopped")),
        "failed": ("failed", None), "reverted": ("needs_you", n_("Reverted")), "preview": ("preview", None),
        "dry_run": ("preview", n_("Dry-run")), "done": ("done", None),
        "stopped_watching": ("needs_you", n_("Stopped watching")), "expired": ("preview", _STATUS_LABELS["expired"]),
        "problems": ("failed", _STATUS_LABELS["problems"]), "warnings": ("needs_you", _STATUS_LABELS["warnings"])}
_NOT_RUN = NOT_RUN_STATES   # A step stopped or declined, including watching submitted paid work.
_EDITS = {"create", "edit", "delete", "material", "script", "sculpt", "generate"}
_JOBS = {"job", "render"}
_LOOKS = {"read", "look", "search", "check", "file", "memory", "consult"}

# Error codes and exception classes as a 3D artist reads them. Unknown ones read as SOMETHING_WRONG.
_CODES = {"OBJECT_IN_USE": n_("Another object still depends on it"),
          "NOT_FOUND": n_("Angelo couldn't find what it needed"),
          "OBJECT_NOT_FOUND": n_("Angelo couldn't find that object"),
          "STALE": n_("The scene changed while Angelo was working"),
          "STALE_HANDLE": n_("The scene changed while Angelo was working"),
          "VALIDATION": n_("Some of the settings weren't valid"), "INVALID": n_("Some of the settings weren't valid"),
          "DENIED": n_("That wasn't allowed"), "PERMISSION": n_("That wasn't allowed"),
          "TIMEOUT": n_("It took too long"), "CANCELLED": n_("It was stopped"),
          "IndexError": n_("The script reached past the end of a list"),
          "KeyError": n_("The script asked for something that doesn't exist"),
          "AttributeError": n_("The script used a setting Angelo doesn't have"),
          "NameError": n_("The script used a name it never defined"),
          "SyntaxError": n_("The script had a typing mistake"),
          "TypeError": n_("The script passed the wrong kind of value"),
          "ValueError": n_("The script used a value Angelo can't accept"),
          "RuntimeError": n_("Angelo couldn't do what the script asked"),
          "ZeroDivisionError": n_("The script divided by zero")}
SOMETHING_WRONG = n_("Something went wrong")
_CODE = re.compile(r"\b([A-Z][A-Za-z]*Error|[A-Z]{2,}(?:_[A-Z]+)+|[A-Z]{4,})\b")


def tool_name(message):
    return current_tool_name(message.get("tool", "") or "")


def step_kind(message):
    """The kind of work a step did, for its icon: from the tool, never from free text."""
    name = tool_name(message)
    if name in _KIND:
        return _KIND[name]
    for prefix, kind in _PREFIX_KIND:
        if name.startswith(prefix):
            return kind
    return "work"


def title_forms(message):
    """The (done, in progress, not done) title of a step that is neither a consultation nor Media Studio's: its
    tool's own, else the generic phrase of its kind (never its id)."""
    name = tool_name(message)
    for table in (NATIVE, OTHER, EXTRA):
        if name in table:
            return table[name]
    return _GENERIC[step_kind(message)]


def step_title(message):
    """The step's title for a 3D artist, without its state (the chip shows that). Past tense only for a step that
    happened (``chat_titles.happened``), progressive while it runs (``in_progress``); a queued, waiting, declined,
    stopped or failed step names its action."""
    name, status = tool_name(message), message.get("status")
    result = message.get("result") if isinstance(message.get("result"), dict) else {}
    if name == "angelo_delegate":
        return delegate_title(message)
    if name == "angelo_context_folder_write":   # The file's own name, never a path (context_folder_write).
        from . import context_folder_write as written
        forms = written.TITLES
        title = iface_(forms[0 if happened(message) else 1 if in_progress(message) else 2],
                       name=written.file_name(message.get("arguments")))
    elif name == "angelo_engine_fix" and (happened(message) or (
            status == "failed" and result.get("applied") and result.get("failed"))) and (applied := _fixes_applied(message)):
        title = applied
    elif name == "angelo_attachment_file":   # "Brought in “front.png”" once it is in the scene (chat_titles).
        from .chat_titles import attachment_title
        title = attachment_title(message)
    elif name.startswith("angelo_studio_"):
        title = studio_title(name, message)
        if status == "running" and isinstance(result.get("progress"), (int, float)):
            title = iface_("{action} · {percent}%", action=title, percent=result["progress"])
    else:
        title = title_form(title_forms(message), message)
    if message.get("collaborator"):
        title = iface_("{collaborator} · {action}", collaborator=message["collaborator"], action=title)
    return title


def _fixes_applied(message):
    from .engine_fix_approvals import done_title   # What the finished fix step applied (FX-5).
    return done_title(message)


def step_status(message):
    result = message.get("result") if isinstance(message.get("result"), dict) else {}
    status = message.get("status")
    if call_ended.status(message):   # The host ended it (call_ended): never "failed", nor a live state it left.
        return call_ended.status(message)
    if status == "approval" or message.get("awaiting"):   # Its card waits for the person (chat_blocks, approval_wait):
        return "needs_you"                                # never "Queued" above a card that says it needs you.
    if status in {"queued", "running"}:
        return status
    ended = not_run(message)   # A billed step whose provider may still finish: "stopped_watching" (chat_titles).
    if ended:
        return ended
    if result.get("published") is True and result.get("phase") and tool_name(message) == "angelo_engine_export":
        return "problems"   # The publication receipt can still open its report.
    if status == "failed" or result.get("error") or result.get("script_error"):
        return "failed"
    if message.get("reverted"):
        return "reverted"
    if result.get("dry_run") or result.get("status") == "rolled_back":
        return "dry_run"
    if result.get("status") == "preview":
        return "preview"
    if ((isinstance(result.get("post"), dict) and result["post"].get("ok") is False)
            or (isinstance(result.get("auto_qa"), dict) and result["auto_qa"].get("ok") is False)):
        return "warnings"
    return VERDICT_STATUS.get(result.get("verdict") if isinstance(result.get("verdict"), str) else None, "done")


def status_label(status):
    return iface_(_STATUS_LABELS.get(status, n_("Done")))


def status_tone(status):
    return _TONES.get(status, "neutral")


_RAISED = re.compile(r"^(?:[A-Za-z_][\w.]*: )+")   # An exception's class names before its message.


def _raised(text):
    """An error's message from its start, without the exception's class name (``ScriptConfined: ``; a script's error is
    ``Type: message (line n)``, script_errors.describe). Never a later line: a refused path may hold a newline."""
    return _RAISED.sub("", str(text or "").lstrip(), count=1)


def refusal(text):
    """The person's sentence for an error that is a confinement refusal (``friendly_error``'s rule: the reason at the
    start of the message), translated; None for any other error. The failed step's row shows it (chat_rows_under)."""
    from .script_confinement import REASONS, STARTUP_MESSAGE
    from . import attachment_refusal
    from . import engine_export_errors
    from .job_manager import KEPT_PARTLY, LEFT_PARTLY
    raised = _raised(text)
    if raised.startswith((attachment_refusal.LEAD, attachment_refusal.FOLDER_LEAD)):
        return iface_(attachment_refusal.PERSON)   # An attachment's copy, not settings or keys.
    if raised in engine_export_errors.DISPLAY_REASONS or raised in (KEPT_PARTLY, LEFT_PARTLY, STARTUP_MESSAGE):
        return iface_(raised)
    for reason in REASONS:
        if raised.startswith(reason):
            return iface_(reason)
    return None


def friendly_error(text):
    """A one-line headline for an error: its code or exception class, translated; never the code itself. A script
    the confinement refused shows the refusal itself (script_confinement.REASONS), read only from the start of its
    message: the refused path comes after the reason and is the script's choice, so a file named like another
    refusal never relabels it (round-1 review item 8)."""
    found = refusal(text)
    if found:
        return found
    from . import chat_rows_v320
    if (priority := chat_rows_v320.priority_error(text)):
        return priority
    for match in _CODE.finditer(str(text or "")):
        if match.group(1) in _CODES:
            return iface_(_CODES[match.group(1)])
    return iface_(SOMETHING_WRONG)


def group_status(messages, live):
    statuses = [step_status(message) for message in messages]
    for status in ("needs_you", "running", "queued"):
        if status in statuses:
            return status
    if live:
        return "running"
    if statuses and statuses[-1] == "failed":
        return "failed"
    return next((status for status in ("problems", "warnings") if status in statuses), "done")


def group_title(messages, live):
    """``Working · 6 steps`` while it runs (what its steps change is not known yet: a search, a download or a web
    export changes no scene; each step row names its own work); ``Made 2 changes · checked 3 things`` when done."""
    count = len(messages)
    if live or group_status(messages, False) in {"running", "queued", "needs_you"}:
        return plural_(count, "Working · {count} step", "Working · {count} steps")
    statuses = [step_status(message) for message in messages]
    ran = [(step_kind(message), status) for message, status in zip(messages, statuses)
           if status not in _NOT_RUN and status != "expired"]
    failed, declined, stopped, watching, expired = (statuses.count(status) for status in ("failed", "declined", "stopped",
                                                                                           "stopped_watching", "expired"))
    edits = sum(kind in _EDITS and status not in {"failed", "dry_run"} for kind, status in ran)
    looks = sum(kind in _LOOKS or (kind in _EDITS and status == "dry_run") for kind, status in ran)
    jobs = sum(kind in _JOBS for kind, _status in ran)
    parts = []
    if edits:
        parts.append(plural_(edits, "Made {count} change", "Made {count} changes"))
    if jobs:
        parts.append(plural_(jobs, "Ran {count} background job", "Ran {count} background jobs"))
    if looks:
        parts.append(plural_(looks, "Checked {count} thing", "Checked {count} things") if parts
                     else plural_(looks, "Looked at {count} thing", "Looked at {count} things"))
    if failed:
        parts.append(plural_(failed, "{count} step failed", "{count} steps failed"))
    if declined:
        parts.append(plural_(declined, "{count} step declined", "{count} steps declined"))
    if stopped:
        parts.append(plural_(stopped, "{count} step stopped", "{count} steps stopped"))
    if expired:
        parts.append(plural_(expired, "{count} step expired", "{count} steps expired"))
    if watching:   # The provider may still finish and charge for these (chat_titles.BILLED_TOOLS).
        parts.append(plural_(watching, "Stopped watching {count} step", "Stopped watching {count} steps"))
    return join(parts) if parts else plural_(count, "Finished {count} step", "Finished {count} steps")


def _problem(message):
    fields = message.get("i18n", [None, {}])[1] if isinstance(message.get("i18n"), list) else {}
    fields = fields if isinstance(fields, dict) else {}
    return fields.get("problem") or fields.get("error") or message.get("text", "")


_JOB_ENDED = {"done": n_("Background job finished"), "failed": n_("Background job failed"),
              "cancelled": n_("Background job stopped"), "interrupted": n_("Background job stopped")}
_STORED_JOB = re.compile(r"^Job \S+ \((\w+)\) (\w+)")


def job_view(message, title=None, state=None, status=None):
    """A finished background job's row: its title and outcome, never its id (``Job j3``).

    ``title``, ``state`` and ``status`` come from the job's live record (``job_chat``) when Angelo still has it;
    without it, the stored English row gives only the outcome.
    """
    if status is None:
        match = _STORED_JOB.match(message.get("text") or "")
        status = match.group(2) if match else ""
    tone = {"done": "teal", "failed": "coral"}.get(status, "amber")
    headline = (iface_("{title}: {state}", title=title, state=state) if title and state
                else iface_(_JOB_ENDED.get(status, n_("Background job ended"))))
    return {"tone": tone, "headline": headline, "body": "", "quiet": True}  # Its card above already shows it.


# A notice's ``open_studio`` (a Media Studio tab, studio_toggle.TABS) -> the button that opens it (chat_view).
OPEN_LABELS = {"video": n_("Open Video tab")}

def notice_details(view_text, message):
    """A notice's Details: what its view says (None: it has none), else the row's own text; left out where it would
    only repeat the sentence. A view that words its Details for the person never falls back to the host's text
    (``stopped_request``: that text is copied, not shown)."""
    if "details" in view_text:
        details = view_text["details"] or ""
    else:
        from .console import display_text
        details = display_text(message)
    return "" if details.strip() == str(view_text.get("body") or "").strip() else details


def notice_view(message):
    """How a host notice reads: a tone, a friendly headline and one suggested fix. None: not one of ours.

    Matches the stored English text (stored notices are never translated); the full text, with every id and
    exception, stays available under the notice's Details.
    """
    text = message.get("text") or ""
    if message.get("notice") and message.get("job"):
        return job_view(message)
    from .request_rows import drawn_as_notice
    if drawn_as_notice(message) and message.get("checkpoint"):
        # Angelo's own request drawn as a notice (``chat_blocks``): its snapshot's Restore, as the person's bubble
        # has (R2-L-1: an unrequested turn, which also runs in Ask, was undone only through Blender Undo).
        from .console import display_text
        label = iface_("Restore")   # The bubble's own label (chat_view): no new interface text.
        return {"tone": "neutral", "headline": display_text(message), "body": "",
                "actions": (("restore", message["checkpoint"], label, "secondary"),)}
    if message.get("open_studio"):   # A result waiting in Media Studio (camera to video): a card that opens it.
        from .console import display_text
        return {"tone": "teal", "headline": iface_("Your shot is ready"), "body": display_text(message),
                "actions": (("open_studio", message["open_studio"], iface_(OPEN_LABELS[message["open_studio"]]),
                             "primary"),) if message["open_studio"] in OPEN_LABELS else ()}
    if message.get("recovery_check") is True:   # After a relaunch: a restore that did not finish (session_validation).
        return {"tone": "amber", "headline": iface_("A restore in this chat didn't fully finish"),
                "body": iface_("Check the scene and your files before you continue. Undo restore brings back the "
                               "scene from before.")}
    if message.get("restore_state") or message.get("restore_checkpoint"):
        return _restore_view(message)
    if text.startswith("Host-verified result"):
        checks = sum(line.lstrip().startswith("- ") for line in text.splitlines())
        body = (plural_(checks, "Angelo checked {count} thing directly in the scene, so no extra model round was needed.",
                        "Angelo checked {count} things directly in the scene, so no extra model round was needed.")
                if checks else iface_("Angelo checked the result directly in the scene, so no extra model round was needed."))
        return {"tone": "teal", "headline": iface_("Done and checked in your scene"), "body": body}
    if text.startswith("Standalone verification passed"):
        return {"tone": "teal", "headline": iface_("Checked: everything matches"), "body": "", "quiet": True}
    # What the plan's operations said they did (plan_notice): "applied" only when one changed the scene. Details are
    # the notice's CURRENT words, never the stored text: a saved notice from before 2.2.0 said scene edits have Undo
    # (review 9 of 8c77be0322c), and a script's pixels are outside it.
    if text.startswith(("Native plan completed without changing the scene", "Native plan finished",
                        "Native plan completed")):
        from .codex_plan import NOT_CERTIFIED
        from .plan_notice import FINISHED, NOTHING_CHANGED
        if text.startswith("Native plan completed without changing the scene"):
            return {"tone": "teal", "headline": iface_("Done, scene unchanged"), "quiet": True,
                    "body": iface_("None of its steps changed the scene."), "details": iface_(NOTHING_CHANGED)}
        # Only the current "changed" wording proves an operation changed the scene (plan_notice.completed). Any other
        # "completed" text is a saved notice from before 2.2.0, when every plan that certification declined ended
        # with it, a verification-only plan too (review 10 of 21b0c4ee01b): it reads as finished, never as applied.
        # "Done" says nothing of changes, in its row or Details (review 11 of 1ca9cd9ff1f: "Done · ... show what it
        # changed" still claimed one, and a run with no read-backs has none above).
        changed = text == NOT_CERTIFIED
        return {"tone": "teal", "headline": iface_("Changes applied") if changed else iface_("Done"),
                "quiet": True,   # No Undo claim (reviews 8 and 9).
                "body": iface_("The step results above show what it changed.") if changed else "",
                "details": iface_(NOT_CERTIFIED if changed else FINISHED)}
    if text.startswith("The plan stopped before changing the scene"):
        return {"tone": "amber", "headline": iface_("That step couldn't be done, so nothing changed"),
                "body": iface_("{reason}. Angelo is trying another way.", reason=friendly_error(_problem(message)))}
    if text.startswith("The plan stopped at operations"):
        return {"tone": "amber", "headline": iface_("Part of the plan couldn't be done"),
                "body": iface_("{reason}. Angelo is finishing the remaining edits another way.",
                               reason=friendly_error(_problem(message)))}
    from . import chat_rows_v320
    if (v320_notice := chat_rows_v320.notice_view(text, friendly_error(_problem(message)))):
        return v320_notice
    if text.startswith(("The script stopped with an error. Scene data was restored",
                        "The script stopped with an error. Blender data was restored")):  # Rows stored before 1.0.6.
        return {"tone": "coral", "headline": iface_("The script hit a problem, so your scene was put back"),
                "body": iface_("{reason}. Images and anything outside Angelo weren't checked.",
                               reason=friendly_error(_problem(message)))}
    stopped = message.get("stopped_request")
    if isinstance(stopped, dict):   # A request the host ended at a failure (plan_recovery.ended_row).
        from .stopped_request import view
        return view(message, stopped, friendly_error(_problem(message)))
    if text.startswith("The script stopped with an error"):
        return {"tone": "coral", "headline": iface_("The script hit a problem partway through"),
                "body": iface_("{reason}. Some changes may remain: check the scene before you continue.",
                               reason=friendly_error(_problem(message)))}
    return None


def _restore_view(message):
    state = message.get("restore_state")
    if message.get("recovery_copy_open"):   # Its path could not become the document's (checkpoint_restore_ui).
        return {"tone": "amber", "headline": iface_("Your scene is open as a recovery copy"),
                "body": iface_("It isn't your file: File > Save asks where to save it. Undo restore brings back the "
                               "scene from before.")}
    if state == "pending":
        return {"tone": "neutral", "headline": iface_("Restoring your scene…"),
                "body": iface_("If it's interrupted, Undo restore brings back the scene from before.")}
    if state == "not_applied":
        return {"tone": "coral", "headline": iface_("Restore wasn't applied, and nothing was lost"),
                "body": iface_("Your scene is as it was. Undo restore keeps the earlier state available.")}
    if state == "partial" or "recovery is incomplete" in (message.get("text") or ""):
        return {"tone": "amber", "headline": iface_("Your scene was restored, but not everything came back"),
                "body": iface_("Check the scene and your files before you continue. Undo restore brings back the "
                               "scene from before.")}
    return {"tone": "teal", "headline": iface_("Your scene was restored"),
            "body": iface_("Chat history was kept. Undo restore brings back the scene from before.")}
