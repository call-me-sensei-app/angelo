# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Human-readable Studio approvals, with explicit account billing disclosure.

Card text is translated where it is drawn; prompts, options and account labels
are the person's or the provider's own words and fill placeholders untranslated.
"""

import json

from .provider_registry import SPECS
from .ui_text import iface_, n_

# The agent's fal video: a chat turn's Stop leaves it running (StudioJobs.stop(remote=False)); Media Studio's Cancel
# at fal asks fal to cancel it. Any other paid generation, once sent, may still finish and bill (Codex r2 SHOULD: the
# card said Stop "only ends local monitoring", and for fal that Stop asks fal to cancel).
AGENT_FAL_STOP = n_("Stopping the chat turn leaves the video running into your library; Cancel at fal in Media Studio "
                    "asks fal to cancel it, and a video already started may still be billed.")
ONCE_SENT = n_("Once sent, it may still finish and be billed even if you stop it.")


ROUTE_AWARE = True


def route_from_precondition(precondition):
    """Extract structured ``(mode, is_team)`` from an ``angelo_studio_generate`` precondition tuple, or None."""
    if not isinstance(precondition, (tuple, list)) or len(precondition) < 10:
        return None
    mode, team = precondition[1], precondition[9]
    if isinstance(mode, str) and mode in SPECS and isinstance(team, bool):
        return mode, team
    return None


def _resolve_route(model_id, account, usage_route, provider_mode, is_team):
    from . import media_disclosure
    from .provider_registry import TEAM_BILLING, USAGE_SEPARATOR, is_team as is_team_mode, service_mode
    if usage_route is not None and len(usage_route) == 2:
        route_mode, route_team = usage_route
        if provider_mode is None:
            provider_mode = route_mode
        if is_team is None:
            is_team = route_team
    if provider_mode is not None:
        mode = service_mode(provider_mode) if provider_mode in SPECS else None
        team = bool(is_team) if is_team is not None else (is_team_mode(provider_mode) if provider_mode in SPECS else None)
        return mode, team
    mode = media_disclosure.mode_of(model_id, account)
    team = TEAM_BILLING in account.split(USAGE_SEPARATOR)[2:] if account else None
    return mode, team


def message(name, args, account="", usage_route=None, *, provider_mode=None, is_team=None):
    action = name.removeprefix("angelo_studio_")
    if action == "generate":
        # Structured (provider_mode, is_team) from the bound request always wins over display-string parsing.
        from . import media_disclosure
        from .provider_registry import model_kind
        mode, team = _resolve_route(args["model"], account, usage_route, provider_mode, is_team)
        kind = model_kind(mode, args["model"]) if mode else None
        images = len(args.get("references", [])) + (len(args.get("frames", [])) if kind == "VIDEO" else 0)
        # Stop's provider note stays with Stop's own copy below (the chat's Stop is not the Studio card's).
        body = account or iface_("Account {account} · {model}", account=args["connection_id"], model=args["model"])
        body += "".join("\n" + text for text, _icon in media_disclosure.transfer(mode, images))
        body += "\n" + iface_(media_disclosure.ONE_OUTPUT) + "\n"
        prompt = args["prompt"][:600]
        if len(args["prompt"]) > 600:
            prompt = iface_("{prompt}… Open Details for the full prompt.", prompt=prompt)
        options = args.get("options", {})  # Settings as "Name: value" rows, never raw JSON (Details keep the exact call).
        body += "".join(iface_("{label}: {value}", label=str(key).replace("_", " ").capitalize(), value=value) + "\n"
                        for key, value in options.items()) + prompt
        if mode == "meshy_api" and args["model"] in {"meshy-7", "meshy-7.1"} and not args.get("references") and args.get("options", {}).get("texture", True):
            body += "\n" + iface_("Two billable stages: geometry preview + textured refine.")
        from .studio_3d_price import is_3d_model, sends_prompt   # A 3D model from an image alone: the prompt is shown
        if (args["prompt"].strip() and is_3d_model(args["model"])   # above, so say it is not sent (Studio says it too).
                and not sends_prompt(args["model"], args.get("references", []))):
            body += "\n" + iface_("Only the image is sent: this model takes no prompt with an image.")
        is_fal_video = bool(mode and kind == "VIDEO" and SPECS[mode]["provider"] == "FAL")
        return {"title": iface_("Generate media with API credits"), "body": body,
            "warning": " ".join((media_disclosure.billing(mode, team), iface_("Nothing is inserted into the scene automatically."),
                                 iface_(AGENT_FAL_STOP if is_fal_video else ONCE_SENT),
                                 iface_("No automatic retries.")))}
    if action == "enhance":
        return {"title": iface_("Enhance prompt"), "body": (account or iface_("Configured AI Enhance account")) + "\n" + args["prompt"][:600],
            "warning": iface_("Uses this account's API credits or subscription allowance. Text only; original unchanged. "
                              "Review the suggestion before generating.")}
    titles = {"create_folder": iface_("Create library folder “{name}”", name=args.get("name", "")),
        "move_asset": iface_("Move library asset"), "import_image": iface_("Import attached image into the library"),
        "import_3d": iface_("Import library model into the scene"),
        "export": iface_("Export library output to {path}", path=args.get("path", "")), "stop": iface_("Stop local generation monitoring")}
    warning = (iface_("Native scene import. Undo is available.") if action == "import_3d" else
        iface_("Provider work may continue and be billed. This is not a guaranteed remote cancellation.") if action == "stop" else
        iface_("Library and exported files are not reverted by Undo or scene-snapshot restore. "
               "Existing output files are never overwritten."))
    return {"title": titles.get(action) or iface_("Media Studio action"), "body": json.dumps(args, ensure_ascii=False), "warning": warning}
