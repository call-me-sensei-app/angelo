# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic zero-token turn complexity classifier for adaptive reasoning effort.

Pure Python, no Blender dependency, no model call and no I/O. Classifies one turn's
request into three complexity tiers:

* ``COMPLEXITY_SIMPLE`` ("simple"): read-only queries, lookup-only turns, or simple
  single-object transforms, visibility toggles, renames, deletions, or single
  material color/finish tweaks.
* ``COMPLEXITY_STANDARD`` ("standard"): standard multi-step edits, modifiers,
  recipes, camera/lighting setups, and PBR material adjustments.
* ``COMPLEXITY_COMPLEX`` ("complex"): open-ended generation, complex Python
  scripts, node graphs, rigging/animation/simulation, multi-object architectural
  builds, reference image matching, planning turns, or auto-escalation retries.

Effort-level names themselves live solely in ``chat_settings`` so there is only
one authoritative resolver across the add-on (``test_native_default_effort.py``).
"""

from dataclasses import dataclass
import re

COMPLEXITY_SIMPLE = "simple"
COMPLEXITY_STANDARD = "standard"
COMPLEXITY_COMPLEX = "complex"
COMPLEXITIES = (COMPLEXITY_SIMPLE, COMPLEXITY_STANDARD, COMPLEXITY_COMPLEX)

_LONG_PROMPT_CHARS = 240
_SIMPLE_MAX_CHARS = 140

_COMPLEX_PHRASES = (
    "from scratch",
    "full scene",
    "entire scene",
    "complete scene",
    "geometry node",
    "geometry nodes",
    "geonode",
    "shader node",
    "shader graph",
    "node graph",
    "node tree",
    "python script",
    "write a script",
    "write script",
    "run python",
    "bpy.",
    "import bpy",
    "bmesh",
    "procedural",
    "weight paint",
    "inverse kinematics",
    "shape key",
    "shape keys",
    "cloth sim",
    "fluid sim",
    "rigid body",
    "soft body",
    "particle system",
    "uv unwrap",
    "match the reference",
    "match reference",
    "like the reference",
    "based on the reference",
    "architectural",
    "floor plan",
    "multi-story",
    "multi story",
)

_COMPLEX_ACTION_WORDS = re.compile(
    r"\b("
    r"python|script|scripting|bpy|bmesh|armature|rig|rigging|skinning|ik|fk|"
    r"simulate|simulation|physics|cloth|fluid|smoke|fire|particles|sculpt|sculpting|"
    r"generate|design|compose|reconstruct|photorealistic|cinematic"
    r")\b",
    re.IGNORECASE,
)

_COMPLEX_WORDS = re.compile(
    r"\b("
    r"python|script|scripting|bpy|bmesh|armature|rig|rigging|skinning|ik|fk|"
    r"simulate|simulation|physics|cloth|fluid|smoke|fire|particles|sculpt|sculpting|"
    r"castle|cathedral|mansion|city|village|town|neighborhood|street|kitchen|bedroom|"
    r"living\s+room|bathroom|office|interior|exterior|landscape|terrain|forest|garden|"
    r"character|creature|humanoid|robot|mech|spaceship|aircraft|vehicle|car|ship|bridge|"
    r"architecture|building|skyscraper|temple|palace|dungeon|diorama|environment|"
    r"generate|design|compose|reconstruct|photorealistic|cinematic"
    r")\b",
    re.IGNORECASE,
)

_BUILD_OPEN_ENDED = re.compile(
    r"\b(build|create|make|model)\s+(a|an|the|me\s+a|me\s+an)\s+"
    r"(detailed|complex|complete|full|entire|realistic|stylized|medieval|modern|futuristic|sci-fi|fantasy|"
    r"multi[\s-]?\w+)\b",
    re.IGNORECASE,
)

_STANDARD_STRUCTURAL = re.compile(
    r"\b("
    r"modifier|modifiers|bevel|subsurf|subdivision|array|mirror|solidify|boolean|"
    r"remesh|decimate|triangulate|wireframe|lattice|shrinkwrap|displace|screw|skin|"
    r"wave|cast|hook|simple\s+deform|bend|twist|taper|stretch|weld|weighted\s+normal|"
    r"lighting|three[\s-]?point|3[\s-]?point|key\s+light|rim\s+light|fill\s+light|"
    r"area\s+light|spot\s+light|sun\s+light|point\s+light|hdri|atmosphere|volumetric|"
    r"fog|dof|depth\s+of\s+field|focal\s+length|cycles|eevee|render|exposure|bloom|"
    r"compositor|recipe|pbr|texture|textures|bump|normal\s+map|displacement|emission|"
    r"extrude|inset|loop\s+cut|loft|revolve|join|separate|parent|constraint|"
    r"track\s+to|copy\s+location|follow\s+path|keyframe|animate"
    r")\b",
    re.IGNORECASE,
)

_STANDARD_BUILD_NOUNS = re.compile(
    r"\b(add|create|make|build|model|set\s+up|setup)\b.*\b("
    r"light|lights|camera|world|sky|glass|metal|wood|brick|stone|fabric|"
    r"table|chair|desk|lamp|mug|cup|bottle|bowl|vase|shelf|bookshelf|stairs|"
    r"staircase|fence|wall|door|window|arch|pillar|column|planter|crate|barrel|"
    r"bench|sofa|couch|bed|cabinet|stool|frame|pedestal|sign|lantern|torch"
    r")\b",
    re.IGNORECASE,
)

_MULTI_STEP = re.compile(
    r"(\band\s+then\b|\bthen\b|\balso\b|\bfirst\b.*\bthen\b|\bstep\s+\d|\b1\.\s|\b2\.\s|;\s*\w)",
    re.IGNORECASE,
)

_READ_ONLY_PREFIX = re.compile(
    r"^\s*("
    r"what(\s|'s|\s+is|\s+are)|how\s+(many|much|big|tall|wide|far|old)|"
    r"list|show\s+me|show\s+all|inspect|where\s+(is|are)|which|count|check|"
    r"tell\s+me|describe|explain|summarize|report|measure|dimensions?\s+of|"
    r"size\s+of|position\s+of|location\s+of|rotation\s+of|scale\s+of|is\s+there|are\s+there"
    r")\b",
    re.IGNORECASE,
)

_MUTATION_VERBS = re.compile(
    r"\b("
    r"add|create|make|build|move|translate|rotate|spin|turn|scale|resize|"
    r"hide|unhide|rename|delete|remove|duplicate|copy|paint|recolor|tint|"
    r"apply|set|change|edit|modify|update|assign|replace|adjust|fix|align|"
    r"snap|center|centre|lift|drop|shift|raise|lower|flip|invert|reset|"
    r"sculpt|rig|simulate|design|generate|write|unwrap|extrude|bevel|"
    r"render|animate|bake|retopologize|model"
    r")\b",
    re.IGNORECASE,
)

_TARGETED_SIMPLE_PREFIX = re.compile(
    r"^\s*(?:(?:please|can\s+you|could\s+you|would\s+you)\s+)?"
    r"(hide|unhide|show(?!\s+(?:me|all)\b)|delete|remove|rename|select|deselect|"
    r"move|translate|rotate|spin|turn|scale|resize|lift|drop|shift|raise|lower|center|centre|reset)\b",
    re.IGNORECASE,
)

_SIMPLE_OPS = re.compile(
    r"\b("
    r"move|translate|rotate|spin|turn|scale|resize|lift|drop|shift|raise|lower|"
    r"center|centre|reset|place|position|hide|unhide|toggle|visibility|visible|"
    r"invisible|rename|delete|remove|duplicate|copy|select|deselect|"
    r"color|colour|paint|recolor|tint|roughness|metallic|opacity|alpha|"
    r"red|blue|green|yellow|orange|purple|violet|pink|white|black|gray|grey|brown|cyan|magenta|gold|silver"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Classification:
    """Pure complexity classification of one user turn."""

    complexity: str
    reason: str


def _has_image_attachment(attachments):
    for item in attachments or ():
        if isinstance(item, dict):
            mime = str(item.get("mime") or item.get("media_type") or "")
            if mime.startswith("image/"):
                return True
        elif isinstance(item, str) and item.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".exr")):
            return True
    return False


def _sentence_count(text):
    # Split on ?, !, newlines, or sentence-ending periods (never decimal points like 1.5 or attribute dots like bpy.ops).
    parts = [part.strip() for part in re.split(r"(?:[?!\n]+|\.(?=\s|$))+", text) if part.strip()]
    return len(parts)


def _is_targeted_simple_edit(cleaned, lowered):
    """Short single-target command like ``Hide Car`` or ``Move Ship to 1.5, 2.0, 3.5`` (object name != complex build)."""
    if len(cleaned) > _SIMPLE_MAX_CHARS or not _TARGETED_SIMPLE_PREFIX.match(cleaned):
        return False
    if any(phrase in lowered for phrase in _COMPLEX_PHRASES) or _COMPLEX_ACTION_WORDS.search(cleaned):
        return False
    if _STANDARD_STRUCTURAL.search(cleaned) or _MULTI_STEP.search(cleaned) or _sentence_count(cleaned) >= 3:
        return False
    verbs = {m.group(1).lower() for m in _MUTATION_VERBS.finditer(cleaned)}
    if len(verbs) > 1 or " and " in lowered:
        return False
    if cleaned.count(",") <= 1:
        return True
    return len(cleaned) <= 80 and bool(re.search(r"-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?", cleaned))


def classify_turn(text, *, approval="AUTO_BOUNDED", attachments=(), escalated=False, planning=False,
                  observation=None):
    """Classify a turn's complexity deterministically with zero tokens.

    Parameters:
    * ``text``: the user's request text.
    * ``approval``: effective approval mode (``"READ_ONLY"``, ``"ASK"``, ``"AUTO_BOUNDED"``).
    * ``attachments``: turn attachments (images trigger ``COMPLEXITY_COMPLEX``).
    * ``escalated``: True on an auto-escalation retry (always ``COMPLEXITY_COMPLEX``).
    * ``planning``: True when in plan mode (always ``COMPLEXITY_COMPLEX``).
    * ``observation``: optional scene observation dict (reserved for structural hints).
    """
    if escalated:
        return Classification(COMPLEXITY_COMPLEX, "escalation retry")
    if _has_image_attachment(attachments):
        return Classification(COMPLEXITY_COMPLEX, "reference image matching")
    if planning:
        return Classification(COMPLEXITY_COMPLEX, "plan mode")

    cleaned = " ".join(str(text or "").strip().split())
    lowered = cleaned.lower()

    if not cleaned:
        return Classification(COMPLEXITY_SIMPLE, "empty prompt")

    if approval == "READ_ONLY":
        if any(phrase in lowered for phrase in ("python script", "architecture", "full plan", "design a")):
            return Classification(COMPLEXITY_STANDARD, "read-only design analysis")
        return Classification(COMPLEXITY_SIMPLE, "read-only query")

    # Pure read-only questions / scene lookups even when followed by reply-formatting instructions.
    stripped_negated = re.sub(
        r"\b(?:do\s+not|don't|never)\s+(?:(?:change|modify|edit|mutate|alter)(?:[\s,]+(?:(?:or|and)\b[\s,]*)?)?)+",
        "", cleaned, flags=re.IGNORECASE)
    if _READ_ONLY_PREFIX.match(cleaned) and not _MUTATION_VERBS.search(stripped_negated):
        return Classification(COMPLEXITY_SIMPLE, "scene lookup query")

    # Simple targeted-edit verbs ("Hide Car", "Delete Castle", "Move Ship to 1.5, 2.0, 3.5") beat incidental nouns.
    if _is_targeted_simple_edit(cleaned, lowered):
        return Classification(COMPLEXITY_SIMPLE, "simple targeted edit")

    # Complex indicators BEFORE the bare '?' heuristic so polite complex requests ("Could you rig this character?")
    # never downgrade to SIMPLE.
    for phrase in _COMPLEX_PHRASES:
        if phrase in lowered:
            return Classification(COMPLEXITY_COMPLEX, f"complex phrase: {phrase}")
    match = _COMPLEX_WORDS.search(cleaned)
    if match:
        return Classification(COMPLEXITY_COMPLEX, f"complex domain: {match.group(1).lower()}")
    if _BUILD_OPEN_ENDED.search(cleaned):
        return Classification(COMPLEXITY_COMPLEX, "open-ended build")
    if len(cleaned) >= _LONG_PROMPT_CHARS:
        return Classification(COMPLEXITY_COMPLEX, "long multi-part specification")
    if _sentence_count(cleaned) >= 3 and _MUTATION_VERBS.search(cleaned):
        return Classification(COMPLEXITY_COMPLEX, "multi-sentence edit sequence")

    if cleaned.endswith("?") and not _MUTATION_VERBS.search(stripped_negated):
        return Classification(COMPLEXITY_SIMPLE, "question without mutation")

    # Standard indicators: modifiers, lighting setups, recipes, object creation, multi-step edits.
    std_match = _STANDARD_STRUCTURAL.search(cleaned)
    if std_match:
        return Classification(COMPLEXITY_STANDARD, f"standard edit: {std_match.group(1).lower()}")
    if _STANDARD_BUILD_NOUNS.search(cleaned):
        return Classification(COMPLEXITY_STANDARD, "standard asset/setup creation")
    if _MULTI_STEP.search(cleaned):
        return Classification(COMPLEXITY_STANDARD, "multi-step edit")

    # Simple single-object transforms, visibility toggles, renames, deletions, color changes.
    if len(cleaned) <= _SIMPLE_MAX_CHARS and _SIMPLE_OPS.search(cleaned):
        verbs = {m.group(1).lower() for m in _MUTATION_VERBS.finditer(cleaned)}
        if len(verbs) <= 1 and cleaned.count(",") <= 1 and " and " not in lowered:
            return Classification(COMPLEXITY_SIMPLE, "simple single-object operation")
        if len(verbs) <= 1 and len(cleaned) <= 80 and re.search(r"-?\d+\s*,\s*-?\d+", cleaned):
            return Classification(COMPLEXITY_SIMPLE, "simple coordinate transform")
        return Classification(COMPLEXITY_STANDARD, "multi-part simple operation")

    return Classification(COMPLEXITY_STANDARD, "default standard edit")
