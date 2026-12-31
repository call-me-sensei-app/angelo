# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""v3.2.0 chat receipts, approval summaries, and plain-language guardrail error text.

No ``bpy``: host-testable and safe to import in background/headless mode.
"""

import os
import re

from .ui_text import iface_, join, n_, plural_

# Specific guardrail / compute error codes checked BEFORE generic Python exception names
# (e.g. "ValueError: [RNA_LINKED] ..." must explain the linked-asset guardrail, not generic ValueError).
PRIORITY_CODES = {
    "RNA_LINKED": n_("That setting belongs to a linked library asset"),
    "RNA_DRIVEN": n_("That setting is controlled by a driver"),
    "RNA_VALUE": n_("The script tried to write an invalid number"),
    "RNA_RANGE": n_("The script passed a number outside the allowed range"),
    "RNA_TYPO": n_("The script used a misspelled property name"),
    "GPU_WORKER_FAILED": n_("The remote GPU render worker stopped unexpectedly"),
}

_PRIORITY_RE = re.compile(r"\b(" + "|".join(PRIORITY_CODES) + r")\b")


def priority_error(text):
    """Return a plain-language headline for a v3.2.0 guardrail/compute error, or None."""
    match = _PRIORITY_RE.search(str(text or ""))
    return iface_(PRIORITY_CODES[match.group(1)]) if match else None


def post_items_summary(post):
    """Compact artist-facing list of post-commit actions (save / preview / log)."""
    if not isinstance(post, dict):
        return []
    parts = []
    save = post.get("save")
    save_path = save if isinstance(save, str) else (save.get("path") if isinstance(save, dict) else None)
    if save_path:
        parts.append(iface_("save “{name}”", name=os.path.basename(str(save_path)) or str(save_path)))
    preview = post.get("preview")
    if isinstance(preview, dict):
        target = preview.get("out") or preview.get("path")
        if target:
            parts.append(iface_("render preview “{name}”", name=os.path.basename(str(target)) or str(target)))
        else:
            parts.append(iface_("capture preview"))
    log = post.get("log")
    if isinstance(log, dict) and log.get("path"):
        parts.append(iface_("append log “{name}”", name=os.path.basename(str(log["path"])) or str(log["path"])))
    return parts


def decorate_program_approval(args, message):
    """Add dry-run probe framing and post-commit output summary to a scene-program approval card."""
    if not isinstance(args, dict):
        return message
    title, body, warning = message["title"], message["body"], message["warning"]
    if args.get("rollback"):
        title = iface_("Dry-run probe · {summary}", summary=title)
        warning = iface_(
            "Dry-run probe: Angelo runs on a copy and rolls back automatically. Nothing changes in your scene."
        )
    items = post_items_summary(args.get("post"))
    if items:
        body = body + "\n" + iface_("After commit: {items}", items=join(items))
        if (args.get("post") or {}).get("save"):
            warning = (warning + "\n" if warning else "") + iface_(
                "Saves the scene file listed above after the edit commits."
            )
    return {"title": title, "body": body, "warning": warning}


def decorate_script_approval(args, message):
    """Add dry-run probe framing and post-action summary to a Python-script approval card."""
    if not isinstance(args, dict):
        return message
    title, body, warning = message["title"], message["body"], message["warning"]
    if args.get("rollback"):
        title = iface_("Dry-run probe · {summary}", summary=title)
        warning = iface_(
            "Dry-run probe: Angelo restores scene data and modified workspace files automatically when the script finishes."
        )
    items = post_items_summary(args.get("post"))
    if items:
        body = body + "\n" + iface_("After script: {items}", items=join(items))
    return {"title": title, "body": body, "warning": warning}


def _file_rollback_phrase(rb):
    if not isinstance(rb, dict):
        return ""
    restored = len(rb.get("restored") or ())
    removed = len(rb.get("removed_created") or ())
    outside = len(rb.get("changed_outside") or ())
    failed = len(rb.get("failed") or ())
    parts = []
    if restored:
        parts.append(plural_(restored, "{count} file restored", "{count} files restored"))
    if removed:
        parts.append(plural_(removed, "{count} new file removed", "{count} new files removed"))
    if outside:
        parts.append(plural_(outside, "{count} file changed outside", "{count} files changed outside"))
    if failed:
        parts.append(plural_(failed, "{count} file could not be restored", "{count} files could not be restored"))
    return join(parts)


def _post_receipt(post):
    """Return ``(parts, thumb_path)`` summarizing a committed ``post`` receipt."""
    if not isinstance(post, dict):
        return [], None
    parts = []
    thumb = None
    save = post.get("save")
    if isinstance(save, dict) and save.get("path"):
        parts.append(iface_("Saved “{name}”", name=os.path.basename(str(save["path"])) or str(save["path"])))
    preview = post.get("preview")
    if isinstance(preview, dict):
        path = preview.get("path")
        if path:
            parts.append(iface_("Preview “{name}”", name=os.path.basename(str(path)) or str(path)))
            if isinstance(path, str) and os.path.isfile(path):
                thumb = path
        else:
            views = preview.get("views") or ()
            if views:
                first = views[0] if isinstance(views[0], dict) else {}
                if first.get("sheet"):
                    n_tiles = len(first.get("tiles") or ()) or (first.get("grid") or [1, 1])[0] * (first.get("grid") or [1, 1])[1]
                    parts.append(plural_(n_tiles, "Contact sheet ({count} view)", "Contact sheet ({count} views)"))
                else:
                    parts.append(plural_(len(views), "Captured {count} preview", "Captured {count} previews"))
                diff = first.get("diff")
                if isinstance(diff, dict) and isinstance(diff.get("changed_pct"), (int, float)):
                    parts.append(iface_("Diff {pct:.1f}%", pct=float(diff["changed_pct"])))
                cand = first.get("path")
                if isinstance(cand, str) and os.path.isfile(cand):
                    thumb = cand
        ref = preview.get("reference")
        guide = ref.get("guide") if isinstance(ref, dict) and isinstance(ref.get("guide"), dict) else preview.get("reference_guide")
        if isinstance(guide, dict):
            align = guide.get("alignment")
            if align in ("aligned", "offset"):
                parts.append(iface_("Aligned") if align == "aligned" else iface_("Offset"))
            ev = guide.get("ev_approx")
            if isinstance(ev, (int, float)) and abs(float(ev)) >= 0.25:
                parts.append(iface_("EV {ev:+.1f}", ev=float(ev)))
    log = post.get("log")
    if isinstance(log, dict) and log.get("path"):
        parts.append(iface_("Logged “{name}”", name=os.path.basename(str(log["path"])) or str(log["path"])))
    if post.get("ok") is False:
        parts.append(iface_("Post-action warning"))
    return parts, thumb


def _auto_qa_phrase(qa):
    if not isinstance(qa, dict):
        return ""
    bdiff = qa.get("baseline_diff") if isinstance(qa.get("baseline_diff"), dict) else {}
    suppressed = int(
        qa.get("suppressed_count")
        or (int(bdiff.get("unchanged_suppressed") or 0) + int(bdiff.get("allowlisted_suppressed") or 0))
    )
    if qa.get("ok") is False:
        issues = bdiff.get("regressions") if isinstance(bdiff.get("regressions"), (list, tuple)) else qa.get("issues") or ()
        count = len(issues) if isinstance(issues, (list, tuple)) else int(qa.get("issue_count") or 0)
        if count:
            return plural_(count, "Scene QA: {count} issue", "Scene QA: {count} issues")
        return iface_("Scene QA found issues")
    if suppressed > 0:
        return plural_(suppressed, "Scene QA clean · {count} baseline issue suppressed",
                       "Scene QA clean · {count} baseline issues suppressed")
    return ""


def activity_receipt(result):
    """Build a compact under-row payload ``{"text", "thumb"?}`` for v3.2.0 receipts, or None."""
    if not isinstance(result, dict):
        return None
    parts = []
    thumb = None
    if result.get("dry_run") or result.get("status") == "rolled_back":
        parts.append(iface_("Dry-run rolled back · scene unchanged"))
    rb_phrase = _file_rollback_phrase(result.get("file_rollback"))
    if rb_phrase:
        parts.append(rb_phrase)
    post_parts, thumb = _post_receipt(result.get("post"))
    parts.extend(post_parts)
    qa_phrase = _auto_qa_phrase(result.get("auto_qa"))
    if qa_phrase:
        parts.append(qa_phrase)
    if not parts:
        return None
    payload = {"text": join(parts)}
    if thumb:
        payload["thumb"] = thumb
    return payload


def notice_view(text, reason):
    """Plain-language notice card for v3.2.0 file-rollback script notices, or None."""
    if text.startswith("The script stopped with an error. Scene data and modified files were restored"):
        return {
            "tone": "coral",
            "headline": iface_("The script hit a problem, so your scene and modified files were put back"),
            "body": iface_("{reason}.", reason=reason),
        }
    if text.startswith("The script stopped with an error.") and "changed outside or could not be restored" in text:
        return {
            "tone": "amber",
            "headline": iface_("The script hit a problem; some files couldn't be put back"),
            "body": iface_(
                "{reason}. Check workspace files modified outside the script before continuing.",
                reason=reason,
            ),
        }
    return None
