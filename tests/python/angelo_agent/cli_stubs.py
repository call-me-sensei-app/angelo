# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every provider CLI a suite can discover is the suite's own: never the machine's install.

Angelo finds a provider's CLI by fixed rules (``cli_runtime.find_executable``): PATH first, then fixed folders (a
Homebrew prefix, the ChatGPT app's Codex) and the login shell's PATH. The suites' stub folders named only the CLIs they
played (claude, codex), so a provider registered later was found where the machine installed it: on Mac 1 Google's
Antigravity CLI in ``~/.local/bin`` made start-up run ``codesign`` on it and the welcome offer a third CLI
(``test_blender_signin_reconnect``, ``test_blender_change_chip_details``, ``test_blender_first_run``, the 2.2.0 restamp
of d6c1755433d, 2026-12-02), and every window suite there ran the person's real Claude Code at start-up; the Linux VMs
have neither, so the same suites passed there. A folder a suite adds once it runs is also too late: the add-on
registers, and starts its discovery threads, before the suite's script.

So the runner (``run_native_suites.build_environment``) puts a folder of ABSENT files, one per name in
``cli_runtime.RUNTIMES``, first on every non-LIVE suite's PATH before Angelo starts; a suite that plays a CLI puts its
own folder before that one (``fake_provider_cli.install``, ``hosted_codex_stand_in.install``, ``inert``), completed the
same way. ``test_native_cli_stub_registry`` fails when a registered provider has no stub, when a stub would start a
program, or when a test sets PATH without keeping the runner's folder or building its own here.

An ABSENT file is found where the machine's install would be, and reads as "not installed" without any program
starting: it is group-writable, so the provenance rule a provider applies before trusting a find
(``antigravity_cli.require_provenance``) refuses it before any signature check, and it has no ``#!`` line, so a
provider that starts what it found (``authentication``'s status check) gets ``Exec format error`` and reports
"Native runtime unavailable", as for a CLI that is not installed. It is written without following a link at its name
(never through to the person's install). macOS and Linux only: Windows' search has its own rules
(``cli_windows``, a saved registry PATH, Authenticode) and is not covered yet; a Windows run with a provider CLI
installed can still find it.
"""

import ast
import os
import stat
from pathlib import Path

HERE = Path(__file__).resolve().parent
REGISTRY_SOURCE = HERE.parents[2] / "scripts/addons_core/angelo_agent/cli_runtime.py"
ABSENT_TEXT = "Absent provider CLI (tests/python/angelo_agent/cli_stubs.py): never the machine's own.\n"   # No #!.
ABSENT_MODE = 0o770   # Group-writable: the provenance rule refuses it before any signature check or start.
FOLDER = "cli-absent"   # The runner's folder of ABSENT files, in each suite's profile folder.
ENV = "ANGELO_QA_CLI_ABSENT"   # Its path, for a suite that builds a child's environment (``child_folder``).


def registered():
    """The provider CLIs Angelo can discover, in registry order (``cli_runtime.RUNTIMES``): the running add-on's own
    when it is loaded (a window suite), else read from the checkout's source without importing anything (the runner,
    which must not import the add-on)."""
    import sys
    module = sys.modules.get("angelo_agent.cli_runtime")
    return tuple(module.RUNTIMES) if module is not None else registered_in_source()


def registered_in_source(source=REGISTRY_SOURCE):
    """``RUNTIMES``' keys read from ``cli_runtime.py`` by ``ast`` (no import, no Blender)."""
    tree = ast.parse(Path(source).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "RUNTIMES" for t in node.targets):
            return tuple(_check_name(ast.literal_eval(key)) for key in node.value.keys)
    raise LookupError("cli_runtime.RUNTIMES not found in %s" % source)


def _scratch_base():
    """The temporary folder this process was given and the folders above it, as named (``TMPDIR`` may itself be a
    link the person set up): links there are the environment's own, never planted in a suite's folders. Read only:
    ``tempfile``'s own choice when it has made one, else the variables it reads; never ``gettempdir()``, which writes
    a probe file the first time."""
    import tempfile
    if tempfile.tempdir:
        chosen = os.fsdecode(tempfile.tempdir)
    else:   # The first one set, in tempfile's own order: never a later candidate Python would skip.
        chosen = next((os.environ[key] for key in ("TMPDIR", "TEMP", "TMP") if os.environ.get(key)), "")
    if not chosen:
        return set()
    base = Path(os.path.abspath(chosen))
    return {base, *base.parents}


def _check_folder(directory):
    """A stub folder must be one PATH entry, must not itself be a link, and no folder on its way may be a link other
    than the system's own (owned by root, such as macOS's /tmp and /var) or the temporary folder's own
    (``_scratch_base``): a link anywhere else could take the writes to the person's install."""
    directory = Path(os.path.abspath(directory))
    if os.pathsep in str(directory):
        raise ValueError("stub folder %s would be split on PATH (%r): refused" % (directory, os.pathsep))
    if directory.is_symlink():
        raise ValueError("stub folder %s is a link: refused" % directory)
    trusted = None   # Read only when a link needs it (_scratch_base).
    for part in directory.parents:
        try:
            info = os.lstat(part)
        except FileNotFoundError:
            continue
        if not stat.S_ISLNK(info.st_mode) or info.st_uid == 0:
            continue
        trusted = _scratch_base() if trusted is None else trusted
        if part not in trusted:
            raise ValueError("stub folder %s goes through the link %s: refused" % (directory, part))
    return directory


def _check_name(name):
    """A CLI's name is one plain file name: never a path (an absolute one would escape ``dir_fd``), never . or .."""
    if not isinstance(name, str) or not name or name in (".", "..") or "/" in name or "\\" in name or "\0" in name:
        raise ValueError("not a plain CLI name: %r" % (name,))
    return name


def _open_folder(directory):
    """``directory`` (checked by ``_check_folder``, made if missing) opened without following a link at its own name:
    every entry is then made and removed relative to it (``dir_fd``)."""
    directory = _check_folder(directory)
    directory.mkdir(parents=True, exist_ok=True)
    _check_folder(directory)   # Again once made: nothing on the way became a link meanwhile.
    return os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))


def _write(folder, name, text, mode):
    """Write ``_check_name(name)`` in the opened ``folder`` as a new file of the suite's: an existing entry (a file, or a link to the
    person's install) is removed, never followed, and the new one is created exclusively without following a link."""
    _check_name(name)
    try:
        os.unlink(name, dir_fd=folder)
    except FileNotFoundError:
        pass
    descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600,
                         dir_fd=folder)
    try:
        os.write(descriptor, text.encode("utf-8"))
        os.fchmod(descriptor, mode)
    finally:
        os.close(descriptor)


def write_program(directory, name, text, mode=0o755):
    """A played CLI (a stand-in's wrapper) written the same safe way; returns its path. On Windows (no ``dir_fd``) a
    POSIX wrapper a host test asks for is written plainly: Windows is outside this module's guarantee."""
    _check_name(name)
    if os.name == "nt":
        path = Path(directory) / name
        Path(directory).mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
        return path
    folder = _open_folder(directory)
    try:
        _write(folder, name, text, mode)
    finally:
        os.close(folder)
    return Path(directory) / name


def _check_names(names, provided):
    for name in (*names, *provided):
        _check_name(name)
    unknown = sorted(set(provided) - set(names))
    if unknown:
        raise ValueError("not registered provider CLIs: %s" % ", ".join(unknown))


def complete(directory, provided, names=None):
    """Give ``directory`` an ABSENT file for every registered CLI (``names``, else ``registered()``) not in
    ``provided`` (the names the suite wrote there itself: each a regular executable file of the suite's, not a link);
    return ``directory`` for PATH. A provided name the registry doesn't know, or one that isn't such a file, is a
    mistake: refused before anything is written."""
    directory, provided = Path(directory), frozenset(provided)
    names = tuple(names) if names is not None else registered()
    _check_names(names, provided)
    if os.name == "nt":
        return directory
    for name in sorted(provided):
        try:
            info = os.lstat(directory / name)
        except OSError:
            info = None
        if info is None or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or not info.st_mode & 0o100:
            raise ValueError("provided CLI %s is not an executable file of the suite's" % (directory / name))
    folder = _open_folder(directory)
    try:
        for name in names:
            if name not in provided:
                _write(folder, name, ABSENT_TEXT, ABSENT_MODE)
    finally:
        os.close(folder)
    return directory


def inert(directory, names):
    """An offline fixture's folder: an owned ``exit 1`` file for each of ``names`` (the suite denies or attributes its
    launches), and the rest of the registry ABSENT; return ``directory`` for PATH."""
    directory, names = Path(directory), tuple(names)
    _check_names(registered(), names)
    for name in names:
        write_program(directory, name, "#!/bin/sh\nexit 1\n", 0o700)
    return complete(directory, names)


def bundle_sources(binary):
    """``cli_runtime.py`` of the add-on bundled with ``binary`` (Linux ``bin/<version>/scripts``, macOS
    ``Contents/Resources/<version>/scripts``): the registry the launched app searches with."""
    if not binary:
        return []
    binary = Path(binary).resolve()
    relative = "scripts/addons_core/angelo_agent/cli_runtime.py"
    # Portable Linux and Windows (bin/<version>), macOS (Contents/Resources/<version>), a Linux system install
    # (<prefix>/bin/blender with <prefix>/share/blender/<version>).
    roots = [binary.parent, binary.parent.parent / "Resources", binary.parent.parent / "share/blender"]
    return sorted({path for root in roots if root.is_dir() for path in root.glob("*/" + relative)})


def runner_folder(profile, binary=None, require_bundle=False):
    """The runner's folder for one suite: every CLI registered in the checkout's add-on OR the launched app's bundle
    (``bundle_sources``; a bundle registry that can't be read refuses the run) ABSENT. Its path is one PATH entry: a
    profile whose path holds the separator gets a fresh folder under the system's temporary folder instead."""
    import tempfile
    names = list(registered_in_source())
    sources = bundle_sources(binary)
    if require_bundle and not sources:   # The suites import the app's add-on: its registry must be read.
        raise ValueError("the launched app's provider registry (cli_runtime.py) was not found beside %s" % binary)
    for source in sources:
        names += [name for name in registered_in_source(source) if name not in names]
    folder = Path(profile) / FOLDER
    if os.pathsep in str(folder):
        folder = Path(tempfile.mkdtemp(prefix="angelo-cli-absent-"))
        if os.pathsep in str(folder):
            raise ValueError("no folder for the ABSENT CLIs can be one PATH entry: %s" % folder)
    return complete(folder, (), names)


def child_folder(fallback):
    """The ABSENT folder for a child's environment a suite builds itself: the runner's (``ENV``: it covers the launched
    app's registry too), else one made in ``fallback`` from the checkout's registry (a suite started by hand)."""
    given = os.environ.get(ENV, "")
    if given and os.path.isabs(given) and Path(given).is_dir():
        missing = [name for name in registered() if not (Path(given) / name).is_file()]
        if not missing:
            return Path(_check_folder(given))
    return complete(Path(fallback) / FOLDER, ())
