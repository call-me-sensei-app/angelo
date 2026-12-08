# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's attach step for an attachment case in the app (``eval_live_agent_session`` only): the paperclip's
snapshot or a Folder as context... pick, made before they type, and the chat's attached folders as their send gives them.

Its own module because picking a folder stands in for the person (``grant_guard.harness``): every suite that imports
this module needs --enable-event-simulate (``native_suite_harness``), and the case list (``eval_attachment_tasks``),
which the task suites import, stays free of it.
"""


def attach(controller, attached):
    """The person's attachment, as they make it before typing: the paperclip's private snapshot of the file
    (``attach``), or the Folder as context… pick of its folder (``folder``); ``attached`` is ``prepare``'s."""
    if attached["attach"] is not None:
        controller.attachments.extend(controller.references.import_images([str(attached["attach"])],
                                                                          controller.attachments))
    if attached["folder"] is not None:
        from angelo_agent import context_folder_host, grant_guard
        grant_guard.harness(context_folder_host.attach, controller, attached["folder"])


def attached_folders(controller, wait_s=10.0):
    """The chat's ``context_folders`` field as the person's send gives it (``console.submit``): each folder's manifest,
    built on its own thread when the folder was attached; waited for here (the person attaches before typing)."""
    from angelo_agent import context_folder_host
    context_folder_host.observation(controller)   # Starts each manifest's build.
    with context_folder_host._lock:
        events = [entry["ready"] for entry in context_folder_host._manifests.values() if "ready" in entry]
    for event in events:
        event.wait(wait_s)
    return context_folder_host.observation(controller)
