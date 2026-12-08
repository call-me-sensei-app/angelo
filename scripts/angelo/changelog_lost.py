#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Did a merge drop release-note lines? (``python3 scripts/angelo/changelog.py lost MERGE [MERGE ...]``)

A merge that resolves CHANGELOG.md by taking one side's text loses the bullets the other side added, with their
exported strings, and nothing fails: the notes stay valid, only shorter. Worse, the lost commits are now ancestors, so
merging that branch's newer head never brings them back (Angelo 2.3.0's integration lost five lanes' lines this way,
12-04). This check names every such line.

Units. A unit is (release, section, text): the CHANGELOG.md summary, Highlights and section items of each release as
the changelog's own parser reads them (``changelog.parse``; the release is its X.Y.Z only, so dating an Unreleased
entry keeps its identity), and the same fields of the exported ``release_notes.json`` (``summary``, ``Highlights``,
``heading`` or a section's heading for its items). Keeping a line in New never hides the loss of the same line from
Highlights, and an older release's copy never counts as the newer one. A merge that renumbers a release names it
(``--release-map OLD=>NEW``, applied to the parents and bases, never to the result); a map whose new number a commit
already has is ambiguous and an error. Stated limit: two sources mapped onto one unused destination in the same commit
are not detected; map one source version per destination within each commit.

Merges. Every parent of a merge (two or more) is checked against a baseline: the units present in EVERY best common
ancestor of all the parents (``git merge-base --all --octopus``), so a line counts as pre-existing only when no best
base lacks it; unrelated histories have an empty baseline. A unit is LOST when a parent has it, the baseline does not,
and the merge result does not. A root or single-parent commit has nothing to check. A shallow repository is refused:
its boundary commits look like roots and its missing ancestors like unrelated histories.

Files. A release-note file absent from a commit reads as empty (a base or parent may predate it). Everything else that
cannot be read as release notes is an error, never "nothing lost": a path that is not a regular file (a symlink or a
submodule), a blob that is not UTF-8, a CHANGELOG.md that ``changelog.py check`` would refuse (a duplicated release
heading kept from both sides of a conflict, a release without its summary or Highlights), an export whose shape,
release rules (changelog.validate) or derived titles are wrong (the shape the app's loader reads; whether the export
equals the regenerated one is ``changelog.py check``'s job, not this one's), a file that a parent has and the merge result
lacks (deleted or moved: renames are not followed), and a git that fails. Paths are read from the repository root
whatever folder ``--repo`` names.

Rewordings. A line rewritten on purpose shows as lost unless the merge's author names its new wording
(``--reworded OLD=>NEW``, or a JSON object {old: new} with ``--reworded-file``), each as the line's exact text, without
a Markdown "- "; the old line then passes only while the named new line is in the merge result in the same release
and section. A line named twice with different new wordings is refused.

Standard library, git and changelog.py only. ``lost`` exits 0 when nothing was lost, 1 when a merge lost a unit, 2 on an error.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import changelog  # noqa: E402  The notes' own grammar: parse() and the exporter's document() shape.

FILES = ("CHANGELOG.md", "scripts/addons_core/angelo_agent/assets/release_notes.json")
# Repository and configuration overrides an ambient environment could inject into the guard's git calls.
_GIT_OVERRIDES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                  "GIT_NAMESPACE", "GIT_COMMON_DIR", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
                  "GIT_REPLACE_REF_BASE", "GIT_GRAFT_FILE", "GIT_SHALLOW_FILE")
_REGULAR = ("100644", "100755")


class LostCheckError(RuntimeError):
    """The check could not read what it needs; never reported as 'nothing lost'."""


def git_env(base=None):
    """The environment of every git call: ambient repository and config overrides removed, replace refs off."""
    env = dict(os.environ if base is None else base)
    for key in list(env):
        if key in _GIT_OVERRIDES or key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")):
            del env[key]
    env.update(GIT_PAGER="cat", PAGER="cat", GIT_TERMINAL_PROMPT="0", LC_ALL="C", GIT_NO_REPLACE_OBJECTS="1")
    return env


def _git(repo, *args, check=True):
    try:
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=git_env())
    except OSError as error:
        raise LostCheckError(f"git could not start: {error}") from error
    if check and done.returncode != 0:
        raise LostCheckError("git %s: %s" % (" ".join(args), done.stderr.decode("utf-8", "replace").strip()))
    return done


def read(repo, rev, path):
    """The file's text at ``rev``, or None when the commit has no such path; LostCheckError when it is not a readable
    regular UTF-8 file."""
    listed = _git(repo, "ls-tree", "--full-tree", "-z", rev, "--", path).stdout
    if not listed:
        return None
    mode, kind = listed.split(b" ", 2)[:2]
    if kind != b"blob" or mode.decode() not in _REGULAR:
        raise LostCheckError(f"{rev[:11]}:{path} is not a regular file (mode {mode.decode()}, {kind.decode()})")
    data = _git(repo, "cat-file", "blob", f"{rev}:{path}").stdout
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise LostCheckError(f"{rev[:11]}:{path} is not UTF-8: {error}") from error


_RELEASE_KEYS = ("version", "date", "title", "blender", "summary", "highlights", "sections")
_VERSION = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,3}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _release_units(releases):
    found = set()
    for release in releases:
        version = release["version"]
        if release["summary"]:
            found.add((version, "summary", release["summary"]))
        found |= {(version, "Highlights", line) for line in release["highlights"]}
        for section in release["sections"]:
            found.add((version, "heading", section["heading"]))
            found |= {(version, section["heading"], line) for line in section["items"]}
    return found


def _check_export(data, where):
    """The export's shape (what the app's loader reads), the shared release rules (changelog.validate) and its derived
    titles. A hand-edited export can still pass, for example with an empty highlight appended within the allowed
    count; whether the export equals the regenerated one is ``changelog.py check``'s job."""
    def bad(why):
        raise LostCheckError(f"{where}: {why}")
    if not isinstance(data, dict) or set(data) != {"schema", "product", "releases"}:
        bad("is not a release-notes export (schema, product, releases)")
    if data["schema"] != 1 or not isinstance(data["product"], str):
        bad("has an unknown schema or product")
    releases = data["releases"]
    if not isinstance(releases, list) or not releases:
        bad("has no releases")
    seen = set()
    for number, release in enumerate(releases):
        at = f"releases[{number}]"
        if not isinstance(release, dict) or set(release) != set(_RELEASE_KEYS):
            bad(f"{at} must have exactly {', '.join(_RELEASE_KEYS)}")
        if not isinstance(release["version"], str) or not _VERSION.fullmatch(release["version"]):
            bad(f"{at} has no X.Y.Z version")
        if release["version"] in seen:
            bad(f"{at} repeats version {release['version']}")
        seen.add(release["version"])
        if release["date"] is not None and not (isinstance(release["date"], str) and _DATE.fullmatch(release["date"])):
            bad(f"{at} date must be null or YYYY-MM-DD")
        for key in ("title", "blender", "summary"):
            if not isinstance(release[key], str) or (key != "summary" and not release[key]):
                bad(f"{at} {key} must be a string")
        if not isinstance(release["highlights"], list) or not all(isinstance(h, str) for h in release["highlights"]):
            bad(f"{at} highlights must be a list of strings")
        if not isinstance(release["sections"], list):
            bad(f"{at} sections must be a list")
        headings = []
        for section in release["sections"]:
            if (not isinstance(section, dict) or set(section) != {"heading", "items"}
                    or section["heading"] not in changelog.SECTIONS or not isinstance(section["items"], list)
                    or not all(isinstance(i, str) for i in section["items"])):
                bad(f"{at} has a section that is not {{heading in {', '.join(changelog.SECTIONS)}, items}}")
            headings.append(section["heading"])
        if len(set(headings)) != len(headings):
            bad(f"{at} repeats a section")
    payload = [{key: release[key] for key in _RELEASE_KEYS if key != "title"} for release in releases]
    try:
        changelog.validate(payload)
    except changelog.ChangelogError as error:
        bad(str(error))
    for release, derived in zip(releases, changelog.document(payload)["releases"]):
        if release["title"] != derived["title"]:
            bad(f"{release['version']} title must be {derived['title']!r}")
    return releases


def units(path, text, where=None):
    """{(release, section, text)} of one file's text; set() for an absent file (None). The Markdown is read by the
    changelog's own parser (changelog.parse) and the export checked against the exporter's shape, so text either
    would refuse is an error here too."""
    if text is None:
        return set()
    where = where or path
    if path.endswith(".json"):
        try:
            data = json.loads(text)
        except ValueError as error:
            raise LostCheckError(f"{where} is not valid JSON: {error}") from error
        return _release_units(_check_export(data, where))
    try:
        return _release_units(changelog.validate(changelog.parse(text)))
    except changelog.ChangelogError as error:
        raise LostCheckError(f"{where}: {error}") from error


def renumber(found, release_map, where="a commit"):
    """Units with each release a merge renumbered (``release_map`` {old: new}) under its new number. A map that would
    merge two releases of one commit (its destination already present there) is ambiguous: an error."""
    if not release_map:
        return set(found)
    releases = {release for release, _, _ in found}
    for old, new in release_map.items():
        if old in releases and new in releases:
            raise LostCheckError(f"{where}: --release-map {old}=>{new} is ambiguous: it already has {new}")
    return {(release_map.get(release, release), section, text) for release, section, text in found}


def lost_units(base, side, result):
    """Units ``side`` has that neither ``base`` nor ``result`` has."""
    return (side - base) - result


def _named(text, reworded):
    """The named new wording of ``text`` ({old: new}, already normalized by parse_reworded), or None."""
    return reworded.get(text)


def _accepted(unit, reworded, result_units):
    """A lost unit passes only when the merge named its new wording AND that wording is in the result's same release
    and section."""
    new = _named(unit[2], reworded)
    return new is not None and (unit[0], unit[1], new) in result_units


def merge_bases(repo, parents):
    done = _git(repo, "merge-base", "--all", "--octopus", *parents, check=False)
    if done.returncode == 1 and not done.stdout.strip():
        return []   # unrelated histories: no common ancestor (a shallow repository is refused before this)
    if done.returncode != 0:
        raise LostCheckError("git merge-base: " + done.stderr.decode("utf-8", "replace").strip())
    return done.stdout.decode().split()


def baseline_of(base_sets):
    """Units every best base has (none for unrelated histories): a line some best base lacks counts as added."""
    return set.intersection(*base_sets) if base_sets else set()


def ensure_complete_history(repo):
    shallow = _git(repo, "rev-parse", "--is-shallow-repository").stdout.decode().strip()
    if shallow == "true":
        raise LostCheckError("the repository is shallow: its boundary commits look like roots and missing ancestors "
                             "like unrelated histories; run `git fetch --unshallow` first")


def check_merge(repo, merge, files=FILES, reworded=None, release_map=None):
    """[(path, parent number, release, section, text)] that ``merge`` lost; [] for a merge that kept every unit or a
    non-merge."""
    reworded, release_map = reworded or {}, release_map or {}
    ensure_complete_history(repo)
    parents = _git(repo, "rev-list", "--parents", "-n1", merge).stdout.decode().split()[1:]
    if len(parents) < 2:
        return []
    bases = merge_bases(repo, parents)
    found = []
    for path in files:
        result_text = read(repo, merge, path)
        parent_texts = [read(repo, parent, path) for parent in parents]
        if result_text is None and any(text is not None for text in parent_texts):
            raise LostCheckError(f"{merge[:11]}: {path} is in a parent but not in the merge (deleted or moved)")
        result_units = units(path, result_text, f"{merge[:11]}:{path}")
        base_sets = [renumber(units(path, read(repo, base, path), f"{base[:11]}:{path}"), release_map,
                              f"{base[:11]}:{path}") for base in bases]
        baseline = baseline_of(base_sets)
        for number, (parent, text) in enumerate(zip(parents, parent_texts), start=1):
            side = renumber(units(path, text, f"{parent[:11]}:{path}"), release_map, f"{parent[:11]}:{path}")
            for unit in sorted(lost_units(baseline, side, result_units)):
                if not _accepted(unit, reworded, result_units):
                    found.append((path, number, *unit))
    return found


def _add(mapping, old, new, what):
    if not old or not new or old != old.strip() or new != new.strip():
        raise ValueError(f"{what}: old and new must be the lines' exact, non-empty text")
    if mapping.get(old, new) != new:
        raise ValueError(f"{what}: {old!r} is named with two different new wordings")
    mapping[old] = new


def _pairs_once(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen and seen[key] != value:
            raise ValueError(f"{key!r} is named twice with different new wordings")
        seen[key] = value
    return seen


def parse_reworded(pairs=(), file=None):
    """{old: new} from OLD=>NEW strings and an optional JSON object file, each line's exact text as the notes and the
    export carry it (no "- " bullet marker). A CLI pair is trimmed around "=>"; JSON keys and values are taken exactly
    and must not carry surrounding spaces. The same pair named twice is accepted; one old line with two different new
    wordings (twice in the file, or in the file and a pair) is refused with ValueError, as is anything malformed."""
    reworded = {}
    if file:
        with open(file, encoding="utf-8") as handle:
            try:
                data = json.load(handle, object_pairs_hook=_pairs_once)
            except ValueError as error:
                raise ValueError(f"--reworded-file {file}: {error}") from error
        if not isinstance(data, dict):
            raise ValueError(f"--reworded-file {file} must be a JSON object of {{old line: new line}}")
        for old, new in data.items():
            if not (isinstance(old, str) and isinstance(new, str)):
                raise ValueError(f"--reworded-file {file}: every key and value must be a string ({old!r})")
            _add(reworded, old, new, f"--reworded-file {file}")
    for pair in pairs:
        old, sep, new = pair.partition("=>")
        if not sep:
            raise ValueError("--reworded takes OLD=>NEW, got %r" % pair)
        _add(reworded, old.strip(), new.strip(), "--reworded")
    return reworded


def parse_release_map(pairs=()):
    """{old version: new version} from OLD=>NEW strings; ValueError on anything else."""
    mapping = {}
    for pair in pairs:
        old, sep, new = (part.strip() for part in pair.partition("=>"))
        if not sep or not re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", old) or not re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", new):
            raise ValueError("--release-map takes OLD=>NEW versions such as 2.2.0=>2.3.0, got %r" % pair)
        if mapping.get(old, new) != new:
            raise ValueError(f"--release-map names two new versions for {old}")
        mapping[old] = new
    return mapping


def main(repo, merges, out=print, reworded=None, release_map=None):
    total = 0
    try:
        for name in merges:
            merge = _git(repo, "rev-parse", "--verify", name + "^{commit}").stdout.decode().strip()
            found = check_merge(repo, merge, reworded=reworded, release_map=release_map)
            for path, number, release, section, text in found:
                out(f"LOST {merge[:11]} parent {number} {path} [{release or '-'} / {section or '-'}]: {text[:200]}")
            out(f"{merge[:11]}: {'lost %d line(s)' % len(found) if found else 'no line lost'}")
            total += len(found)
    except LostCheckError as error:
        out(f"ERROR {error}")
        return 2
    return 1 if total else 0
