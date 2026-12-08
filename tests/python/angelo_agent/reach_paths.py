# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The chat bar's + menu as drawn, and a checker for the paths Angelo gives through it, held as data. No Blender.

``Menu`` reads the menu from the add-on's source (``plus_menu_features``) and the product's own row builders, each row
with the first surface its click reaches as its registry entry declares it (``chat_destinations.OPENS``); a group
shows its page. Paths are never parsed out of prose:
* the agent's feature guide holds each as a tuple of labels (``Guide.paths``; a tuple of labels at one step:
  alternatives), rendered into its text;
* a document writes each as one role, :menuselection:`+ --> Create --> Render --> Camera Look`, whose steps are the
  role's own " --> " parts.
``check`` walks one path, each alternative on its own: every step a drawn label exactly, a heading only over the grid
tiles drawn under it, a group's page as the next level; nothing follows a row (whatever it opens is not the menu); and
a path never ends on a heading. ``document_problems`` and ``guide_problems`` refuse the menu named any other way around
those forms (a lead, a path continued after its role or rendering, a row of that level named beside it) and
``table_problems`` and the role boundary rule keep the documents' RST well formed where paths sit.

Known limit of the prose rules (review of reach (b), constructed): a route in prose is caught only when it leads into
the menu with an arrow or names one of its drawn rows in bold. A sentence that mentions the + menu and then gives its
rows without an arrow or an exact bold label (r8's New Flow and Godot directions, "the + menu, then New Flow") passes
the check; the shipped documents write each such route as a role.
"""

import itertools
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import chat_destinations as cd  # noqa: E402
from plus_menu_features import group_rows, runtime_rows, shipped_features  # noqa: E402

# Any :menuselection: role (another menu's too); a + menu path is one whose first step is "+" alone.
ROLE = re.compile(r":menuselection:`([^`]*)`")
# Leads into the + menu written any other way: the bold "+" or "+ menu" followed by an arrow (directly, inside a bold
# run, or within 40 characters of a comma or colon on its line), the chat bar's "+" or "(+" followed by an arrow.
OTHER_LEADS = re.compile(r"\*\*\+\*\*\s*(?:>|→|▸)|\+ menu\s*(?:\*\*[^*]*?)?(?:>|→|▸)"
                         r"|\+ menu[,:][^.;\n]{0,40}?(?:>|→|▸)"
                         r"|chat bar(?:'s|’s)?\s+\+\s*(?:>|→|▸)|\(\+\s*(?:>|→|▸)", re.IGNORECASE)
# Any mention of the + menu. In the guide it is named only by its paths' renderings, so any other mention is refused.
MENTION = re.compile(r"\*\*\+\*\*|\+ menu|chat bar(?:'s|’s)? ?\+|\(\+ ?[>→▸]", re.IGNORECASE)
CONTINUES = re.compile(r"\s*(?:-->|>|→|▸)")   # A path continued past its role or rendering.
BOLD = re.compile(r"\*\*([^*]+?)\*\*")   # A bold run, a line break inside it included.
SENTENCE_END = re.compile(r"\.(?:\s|$)|\n\s*\n|$")   # A semicolon does not end it.
# Inline markup boundaries (docutils): what may sit right before a role's start and right after its closing backtick.
BEFORE, AFTER = set(" \t\n'\"([{<-/:"), set(" \t\n.,;:!?)]}'\"-/\\")
TABLE_BORDER = re.compile(r"^( *)(=+(?: +=+)+) *$")


class Menu:
    """``root``: {label: {node}} at the menu's top; a node is ("heading", name) or ("row", feature id) or
    ("leaf", group id, title). ``kind(node)``: "heading", "group" or "row"; ``declared(node)``: the set of first
    surfaces a row declares."""

    def __init__(self, features=None):
        saved = dict(cd._features)
        try:
            for item in features if features is not None else shipped_features(strict=True):
                cd.register(item)
            entries = cd.entries()
            self.features = {item.id: item for item in cd._features.values()}
            self.groups = {item.id: [member.id for member in cd.members(item.id)]
                           for item in cd.features() if item.children is not None}
        finally:
            cd._features.clear()
            cd._features.update(saved)
        self.rows = {group: {title: opens for title, opens in rows.items() if isinstance(title, str)}
                     for group, rows in group_rows(strict=True).items()}
        for group, rows in runtime_rows().items():
            for title, opens in rows.items():
                self.rows.setdefault(group, {}).setdefault(title, set()).update(opens)
        self.root, self.headings = {}, {}
        for entry in entries:
            self.root.setdefault(entry["label"], set()).add(("row", entry["feature"]))
            if entry.get("placement", "grid") == "grid" and entry.get("section"):   # chat_add_layout draws these.
                self.root.setdefault(entry["section"], set()).add(("heading", entry["section"]))
                self.headings.setdefault(entry["section"], []).append(entry["feature"])

    def title(self, feature_id):
        return self.features[feature_id].title

    def kind(self, node):
        if node[0] == "heading":
            return "heading"
        return "group" if node[0] == "row" and node[1] in self.groups else "row"

    def declared(self, node):
        if node[0] == "leaf":
            return set(self.rows[node[1]][node[2]])
        return {self.features[node[1]].opens} if node[0] == "row" else set()

    def next(self, nodes):
        found = {}
        for node in nodes:
            if node[0] == "heading":
                for feature_id in self.headings[node[1]]:
                    found.setdefault(self.title(feature_id), set()).add(("row", feature_id))
            elif self.kind(node) == "group":
                for member in self.groups[node[1]]:
                    found.setdefault(self.title(member), set()).add(("row", member))
                for title in self.rows.get(node[1], ()):
                    found.setdefault(title, set()).add(("leaf", node[1], title))
        return found

    def labels(self):
        """Every label the menu draws for a row or group, at any level (headings excluded)."""
        found, seen = set(), set()
        queue = [(label, node) for label, nodes in self.root.items() for node in nodes]
        while queue:
            label, node = queue.pop()
            if node in seen:
                continue
            seen.add(node)
            if node[0] != "heading":
                found.add(label)
            queue += [(child, item) for child, items in self.next({node}).items() for item in items]
        return found

    def levels(self, path):
        """(the labels drawn at the last step's level, the labels on the page its last step opens) for a single-label
        path the menu draws, or None."""
        options, nodes = self.root, None
        for step in path:
            if step not in options:
                return None
            nodes, before = options[step], options
            options = self.next(nodes)
        return (set(before), set(options)) if nodes is not None else None

    def check(self, path):
        """(problems, feature ids reached) for one path: a tuple of steps, each a label or a tuple of labels
        (alternatives). Each alternative is walked on its own, to the end of the path."""
        if not path:
            return ["an empty path"], set()
        malformed = [step for step in path if not (step if isinstance(step, str) else len(step) > 1
                                                    and all(isinstance(label, str) and label for label in step))]
        if malformed:   # An empty label, or an alternative of fewer than two labels, renders as no step.
            return ["a step is an empty label or an alternative of fewer than two labels: %r" % (malformed,)], set()
        problems, reached = [], set()
        for single in itertools.product(*((step,) if isinstance(step, str) else step for step in path)):
            found, ids = self._walk(single)
            reached |= ids
            problems += [("%s: %s" % (" > ".join(single), problem)) if single != path else problem
                         for problem in found]
        return problems, reached

    def _walk(self, path):
        problems, reached, options = [], set(), self.root
        for index, step in enumerate(path):
            where = " > ".join(path[:index]) or "+"
            if step not in options:
                problems.append("after %s: %r is none of %s" % (where, step, sorted(options)))
                return problems, reached
            nodes = options[step]
            reached.update(node[1] for node in nodes if node[0] == "row")
            kinds = {self.kind(node) for node in nodes}
            if index == len(path) - 1:
                if kinds == {"heading"}:
                    problems.append("%s ends on a heading: name the row under it" % " > ".join(path))
            elif "row" in kinds:
                problems.append("after %s: %s opens %s, not a page: nothing follows it in the menu"
                                % (where, step, sorted(map(str, set().union(*map(self.declared, nodes))))))
                return problems, reached
            else:
                options = self.next(nodes)
        return problems, reached


def _text(step):
    return " / ".join(step) if isinstance(step, tuple) else step


def line_of(text, offset):
    return text.count("\n", 0, offset) + 1


def _plus_steps(body):
    """A role's steps (whitespace inside a step collapsed), or None when it is no + menu path."""
    steps = [re.sub(r"\s+", " ", part).strip() for part in body.split("-->")]
    return steps if steps and steps[0] == "+" else None


def document_paths(text):
    """(offset, steps) for every + menu path a document writes as its role."""
    return [(match.start(), tuple(steps[1:])) for match in ROLE.finditer(text)
            if (steps := _plus_steps(match.group(1))) is not None]


def other_leads(text):
    """Every lead into the + menu written outside a + menu role: (offset, the text around it). A role that names the
    + menu any other way than "+" alone is no + menu role, so it is scanned like the prose around it."""
    outside = ROLE.sub(lambda match: " " * len(match.group(0)) if _plus_steps(match.group(1)) else match.group(0),
                       text)
    return [(match.start(), text[max(0, match.start() - 20):match.end() + 30])
            for match in OTHER_LEADS.finditer(outside)]


def _named_beside(menu, path, tail, finder):
    """Rows of the path's last level, or of the page it opens, that ``tail`` (the rest of its sentence) names:
    ``finder(tail, candidates)`` says which."""
    levels = menu.levels(path)
    if levels is None:
        return []
    siblings, children = levels
    return finder(tail, (siblings | children) - {path[-1]})


def _bold_labels(tail, candidates):
    return [label for label in (" ".join(m.group(1).split()) for m in BOLD.finditer(tail)) if label in candidates]


def _listed_labels(tail, candidates):
    """The candidates a guide sentence lists after a path, each as a whole item: after ", ", " or ", " and " or " / "
    (a "then" may follow), and before the next of those or the end (a parenthetical note dropped first)."""
    tail = re.sub(r"\([^)]*\)", " ", tail)
    return [label for label in sorted(candidates)
            if re.search(r"(?:^|,\s*|\s+or\s+|\s+and\s+|\s+/\s+)(?:then\s+)?" + re.escape(label)
                         + r"(?=$|\s*[,;.]|\s+or\b|\s+and\b|\s+/)", tail)]


def document_problems(text, menu):
    """(line, problem) for every way a document leads into the + menu outside its one form, or breaks it."""
    problems = []
    for match in ROLE.finditer(text):
        line, body = line_of(text, match.start()), match.group(1)
        before = text[match.start() - 1] if match.start() else " "
        after = text[match.end()] if match.end() < len(text) else " "
        if before not in BEFORE or after not in AFTER:
            around = text[max(0, match.start() - 10):match.end() + 10]
            problems.append((line, "the role must stand apart from the words around it (a space or punctuation on "
                                   "each side), or RST does not read it: %r" % around))
        steps = [re.sub(r"\s+", " ", part).strip() for part in body.split("-->")]
        if "+" in steps[0] and steps[0] != "+":
            problems.append((line, "a + menu role starts with \"+\" alone: %r" % match.group(0)))
            continue
        if steps[0] != "+":
            continue
        path = tuple(steps[1:])
        problems += [(line, problem) for problem in menu.check(path)[0]]
        if CONTINUES.match(text, match.end()):
            problems.append((line, "the path goes on past its role: put every step in it: %r"
                                   % text[match.start():match.end() + 30]))
        # Its sentence, before the role and after it (a row named before a role that stops at its group, too).
        begin = max((m.end() for m in re.finditer(r"\.\s|\n\s*\n", text[:match.start()])), default=0)
        around = text[begin:match.start()] + " " + text[match.end():SENTENCE_END.search(text, match.end()).start()]
        for label in _named_beside(menu, path, around, _bold_labels):
            problems.append((line, "%r is a row of the menu named beside the role: give it its own role" % label))
    problems += [(line_of(text, offset), "a lead into the + menu outside the role: %r" % around)
                 for offset, around in other_leads(text)]
    # A mention of the + menu outside a role, in a sentence that names a row it draws in bold: a route in prose.
    outside = ROLE.sub(lambda match: " " * len(match.group(0)) if _plus_steps(match.group(1)) else match.group(0),
                       text)
    drawn = menu.labels()
    for match in MENTION.finditer(outside):
        begin = max((m.end() for m in re.finditer(r"\.\s|\n\s*\n", outside[:match.start()])), default=0)
        sentence = outside[begin:SENTENCE_END.search(outside, match.end()).start()]
        named = _bold_labels(sentence, drawn)
        if named:
            problems.append((line_of(text, match.start()), "the + menu and its row %s in prose: write the route as "
                                                            "a role" % named))
    return problems


def table_problems(text):
    """(line, problem) for every simple table row with text in a column margin (docutils refuses the table)."""
    problems, lines, index = [], text.split("\n"), 0
    while index < len(lines):
        border = TABLE_BORDER.match(lines[index])
        if not border:
            index += 1
            continue
        indent = len(border.group(1))
        spans = [(indent + m.start(), indent + m.end()) for m in re.finditer(r"=+", border.group(2))]
        gaps = [(end, start) for (_, end), (start, _) in zip(spans, spans[1:])]
        index, borders = index + 1, 1
        while index < len(lines):
            row = lines[index]
            if TABLE_BORDER.match(row):
                borders += 1
                if borders == 3 or index + 1 >= len(lines) or not lines[index + 1].strip():
                    break   # Its bottom border: a blank line after it, or the third (top, header, bottom).
            elif row.strip():
                for end, start in gaps:
                    if row[end:start].strip():
                        problems.append((index + 1, "text in a column margin (columns %d-%d): %r"
                                         % (end, start, row.rstrip())))
                        break
            index += 1
        index += 1
    return problems


def guide_problems(guide, menu):
    """Every way a guide entry names the + menu other than through its paths' renderings, by a fixed token (MENTION,
    OTHER_LEADS) in one of five fields (name, what, reach, agent, suggest; examples are not scanned), and every row of
    a path's level or of the page it opens listed after its rendering in its sentence, as a whole item
    (``_listed_labels``: after ", ", " or ", " and " or " / ", parenthetical notes dropped first)."""
    problems, spans, blanked = [], [], guide.reach
    # Each path's rendering where substitution put it (Guide.path_spans), never searched for: a short path's text may
    # sit inside a longer one's. Every rendering is blanked first, so one path's tail never reads another's labels.
    for path, (at, end) in zip(guide.paths, guide.path_spans):
        spans.append((path, at, end))
        blanked = blanked[:at] + " " * (end - at) + blanked[end:]
    for path, at, end in spans:
        if CONTINUES.match(blanked, end):
            problems.append("its path goes on past its rendering: %r" % guide.reach[at:end + 30])
        tail = blanked[end:SENTENCE_END.search(blanked, end).start()]
        for single in itertools.product(*((step,) if isinstance(step, str) else step for step in path)):
            for label in _named_beside(menu, single, tail, _listed_labels):
                problems.append("%r is a row of the menu named beside its path: add it to the path" % label)
    reach = blanked
    for field, text in (("name", guide.name), ("what", guide.what), ("reach", reach), ("agent", guide.agent),
                        ("suggest", guide.suggest)):
        for match in itertools.chain(MENTION.finditer(text), OTHER_LEADS.finditer(text)):
            problems.append("%s names the + menu outside its paths: %r" % (field, text[max(0, match.start() - 30):
                                                                                      match.end() + 30]))
    return problems
