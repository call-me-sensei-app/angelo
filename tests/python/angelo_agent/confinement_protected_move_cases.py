# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A confined move never carries a protected folder to a new path (doc/angelo/script_confinement.rst, "A script moves
no protected folder"; C ``Folders::move_refusal``, the Python stand-in's ``move`` role). Shared by
test_native_protected_moves (the Python stand-in, in a fresh interpreter) and test_blender_script_confinement (the C
guard in the app, ``run_in_suite``).

A protected folder is a private, startup or tool-output root, a private family's parent, or, below the own folder
of the chat the run is for (``CHAT``: its scripts run as ``<CHAT>/moves``), a folder with a private name. Refused: a move of a folder holding one at any depth, by every way a script
moves (``os.rename``, ``os.replace``, ``os.renames``, ``shutil.move``, ``pathlib``), onto a new name or over an existing
empty folder, by another spelling where the file system folds case. Still allowed: ordinary moves of plain folders and
files, folders whose names merely start like a root's, and folders named like a private one outside the workspace.
No links are made anywhere (the same cases on every system). Nothing here touches the network.
"""

import os
import sys
import unicodedata

CHAT = "0a7f1c3e-5b2d-4e6f-8a9b-1c2d3e4f5a6b"   # The chat the cases run for: its folder is the open one.
CALL = CHAT + "/moves"

MOVES = {
    "rename": "import os\nos.rename(SRC, DST)",
    "replace": "import os\nos.replace(SRC, DST)",
    "renames": "import os\nos.renames(SRC, DST)",
    "shutil_move": "import shutil\nshutil.move(SRC, DST)",
    "pathlib_rename": "from pathlib import Path\nPath(SRC).rename(DST)",
}


def _make(path, files=("x.txt",)):
    os.makedirs(path, exist_ok=True)
    for name in files:
        with open(os.path.join(path, name), "w") as f:
            f.write("x")
    return path


def _folds_case(folder):
    """Whether this file system names ``folder`` in another case too (macOS and Windows by default)."""
    other = folder.swapcase()
    return other != folder and os.path.isdir(other) and os.path.samefile(other, folder)


def fixture(work):
    """The folders, made under ``work``; returns (roots to register, named paths)."""
    p = {}
    p["private"] = _make(os.path.join(work, "vault", "a", "b", "state"), ("key.json",))
    p["startup"] = _make(os.path.join(work, "config", "5.2", "scripts", "startup"), ("addon.py",))
    p["tool"] = _make(os.path.join(work, "tmp", "angelo-downloads"), ("chair.glb",))
    p["family_parent"] = _make(os.path.join(work, "scratch"), ())
    _make(os.path.join(p["family_parent"], "angelo-fam-1"), ("prompt.txt",))
    p["state"] = _make(os.path.join(work, "home", "state"), ("session.json",))
    p["workspace"] = _make(os.path.join(p["state"], "workspaces", CHAT), ("notes.txt",))
    _make(os.path.join(p["workspace"], "proj", "claude-profile"), ("auth.json",))
    _make(os.path.join(p["workspace"], "deep", "a", "b", "c", "codex-profile"), ("auth.json",))
    _make(os.path.join(p["workspace"], "renders", "frames"), ("f0001.png",))
    _make(os.path.join(p["workspace"], "near", "claude-profile-notes"), ("n.txt",))
    p["plain"] = _make(os.path.join(work, "plain"), ())
    _make(os.path.join(p["plain"], "project", "textures", "set"), ("a.png", "b.png"))
    _make(os.path.join(p["plain"], "mine", "claude-profile"), ("readme.txt",))
    _make(os.path.join(work, "vault-copy", "a"), ("x.txt",))     # Shares a root's first letters.
    _make(os.path.join(work, "tmp-old", "angelo-downloads"), ("old.glb",))   # Same last name, another folder.
    _make(os.path.join(work, "tmp"), ("keep.txt",))   # Beside the root: a refused move deletes nothing of it.
    p["accented"] = _make(os.path.join(work, unicodedata.normalize("NFC", "caf\u00e9"), "angelo-dl2"), ("a.glb",))
    p["relocated"] = _make(os.path.join(work, "old", "x", "angelo-dl4"), ("b.glb",))   # Moved by Angelo.
    # A root named before its folder exists (no identity to match), below a long name with a distinct 8.3 spelling.
    p["long_holder"] = _make(os.path.join(work, "a-long-folder-name-for-short-spellings"), ())
    p["path_only"] = os.path.join(p["long_holder"], "angelo-dl5")
    roots = {"private": [p["state"], p["private"]], "write_only": [p["startup"]],
             "tool_output": [p["tool"], p["accented"], p["relocated"], p["path_only"]],
             "families": [(p["family_parent"], "angelo-fam-")],
             "chat_parents": [(os.path.dirname(p["workspace"]), ("claude-profile", "codex-profile"))]}
    return roots, p


def run_protected_move_cases(run, check, skip, work):
    """``run(source, **names)`` runs agent code and returns {"refused": reason or None, ...}; ``check(name, ok,
    detail)``; ``skip(name, why)``. The roots of ``fixture(work)`` must be registered before."""
    p = fixture_paths(work)
    plain = p["plain"]

    def refused(label, source, holder, destination, inner, destination_was_there=False):
        outcome = run(source, SRC=holder, DST=destination)
        check(label, bool(outcome.get("refused")) and os.path.isdir(holder) and os.path.exists(inner) and
              os.path.exists(destination) == destination_was_there, outcome)

    holders = {   # A folder that holds a protected one, and a file inside the protected one.
        "private_grandparent": (os.path.join(work, "vault", "a"), os.path.join(p["private"], "key.json")),
        "private_ancestor": (os.path.join(work, "vault"), os.path.join(p["private"], "key.json")),
        "startup_ancestor": (os.path.join(work, "config", "5.2"), os.path.join(p["startup"], "addon.py")),
        "tool_parent": (os.path.join(work, "tmp"), os.path.join(p["tool"], "chair.glb")),
        "family_parent": (p["family_parent"], os.path.join(p["family_parent"], "angelo-fam-1", "prompt.txt")),
        "named_in_workspace": (os.path.join(p["workspace"], "proj"),
                               os.path.join(p["workspace"], "proj", "claude-profile", "auth.json")),
        "named_deep_in_workspace": (os.path.join(p["workspace"], "deep"),
                                    os.path.join(p["workspace"], "deep", "a", "b", "c", "codex-profile", "auth.json")),
    }
    for label, (holder, inner) in holders.items():
        for way, source in MOVES.items():
            refused("move_refused[%s/%s]" % (label, way), source, holder,
                    os.path.join(plain, "moved-%s-%s" % (label, way)), inner)
        # Over an existing empty folder (POSIX would replace it): refused, and the empty folder stays.
        over = _make(os.path.join(plain, "empty-%s" % label), ())
        refused("move_over_refused[%s]" % label, MOVES["replace"], holder, over, inner, destination_was_there=True)
        # Within the workspace too: the rule is about what a move carries, not where it goes.
        refused("move_into_workspace_refused[%s]" % label, MOVES["rename"], holder,
                os.path.join(p["workspace"], "moved-%s" % label), inner)
    tool_parent = os.path.join(work, "tmp")
    if _folds_case(tool_parent):
        refused("move_refused_by_another_case", MOVES["rename"], tool_parent.swapcase(),
                os.path.join(plain, "moved-by-case"), os.path.join(p["tool"], "chair.glb"))
    else:
        skip("move_refused_by_another_case", "this file system tells cases apart")

    # Ordinary moves keep working.
    def allowed(label, source, src, dst):
        outcome = run(source, SRC=src, DST=dst)
        check(label, outcome.get("refused") is None and "error" not in outcome and os.path.exists(dst) and
              not os.path.exists(src), outcome)

    project = os.path.join(plain, "project")
    for way, source in MOVES.items():
        allowed("plain_folder_moves[%s]" % way, source, project, project + "-" + way)
        project += "-" + way
    allowed("plain_file_moves", MOVES["replace"], os.path.join(project, "textures", "set", "a.png"),
            os.path.join(project, "a.png"))
    if sys.platform == "win32":
        skip("plain_folder_over_an_empty_folder", "Windows never renames a folder over another one")
    else:
        allowed("plain_folder_over_an_empty_folder", MOVES["replace"], os.path.join(project, "textures"),
                _make(os.path.join(plain, "empty-plain"), ()))
    allowed("a_folder_sharing_a_roots_first_letters_moves", MOVES["rename"], os.path.join(work, "vault-copy"),
            os.path.join(plain, "vault-copy-moved"))
    allowed("a_folder_with_a_roots_last_name_elsewhere_moves", MOVES["rename"], os.path.join(work, "tmp-old"),
            os.path.join(plain, "tmp-old-moved"))
    allowed("a_name_like_a_private_one_moves_in_the_workspace", MOVES["rename"],
            os.path.join(p["workspace"], "near"), os.path.join(p["workspace"], "near-moved"))
    allowed("a_private_name_outside_the_workspace_moves", MOVES["rename"], os.path.join(plain, "mine"),
            os.path.join(plain, "mine-moved"))
    allowed("a_workspace_folder_moves", MOVES["rename"], os.path.join(p["workspace"], "renders"),
            os.path.join(p["workspace"], "renders-moved"))
    _spelling_and_argument_cases(run, check, skip, work, p, refused, allowed)
    beside = os.path.join(work, "tmp", "angelo-downloads-note.txt")
    with open(beside, "w") as f:
        f.write("x")
    allowed("a_file_beside_a_root_moves", MOVES["replace"], beside, os.path.join(plain, "note.txt"))


def _spelling_and_argument_cases(run, check, skip, work, p, refused, allowed):
    """Held-out spellings and arguments of the same moves (the review of 5a1ac2e1590)."""
    plain, tool_file = p["plain"], os.path.join(p["tool"], "chair.glb")
    holder = os.path.join(work, "tmp")
    # Path objects: shutil.move falls back to a copy and a removal when its rename is refused; refused first instead,
    # so nothing is copied and nothing beside the root is removed.
    destination = os.path.join(plain, "moved-by-path-objects")
    outcome = run("import shutil\nfrom pathlib import Path\nshutil.move(Path(SRC), Path(DST))", SRC=holder,
                  DST=destination)
    check("move_refused[path_objects_no_copy]", bool(outcome.get("refused")) and not os.path.exists(destination) and
          os.path.exists(tool_file) and os.path.exists(os.path.join(holder, "keep.txt")), outcome)
    ordinary = _make(os.path.join(plain, "by-path", "inner"), ("x.txt",))
    allowed("plain_folder_moves[path_objects]", "import shutil\nfrom pathlib import Path\nshutil.move(Path(SRC), "
            "Path(DST))", os.path.dirname(ordinary), os.path.join(plain, "by-path-moved"))
    allowed("plain_folder_moves[path_objects_replace]", "from pathlib import Path\nPath(SRC).replace(Path(DST))",
            os.path.join(plain, "by-path-moved"), os.path.join(plain, "by-path"))
    if hasattr(os, "O_DIRECTORY") and os.rename in os.supports_dir_fd:
        outcome = run("import os\nfolder = os.open(WORK, os.O_RDONLY | os.O_DIRECTORY)\n"
                      "try:\n    os.rename('tmp', DST, src_dir_fd=folder)\nfinally:\n    os.close(folder)",
                      WORK=work, DST=os.path.join(plain, "moved-by-dir-fd"))
        check("move_refused[dir_fd]", bool(outcome.get("refused")) and os.path.exists(tool_file) and
              not os.path.exists(os.path.join(plain, "moved-by-dir-fd")), outcome)
    else:
        skip("move_refused[dir_fd]", "os.rename takes no folder descriptor on this system")
    if work.startswith("/private/") and os.path.isdir(work[len("/private"):]):
        refused("move_refused[private_alias]", "import os\nos.rename(SRC, DST)", holder[len("/private"):],
                os.path.join(plain, "moved-by-alias"), tool_file)
    else:
        skip("move_refused[private_alias]", "the temporary folder has no /private alias here")
    # A root registered by path only (made after it was named): matched by its name, however the source is spelled.
    os.mkdir(p["path_only"])
    marker = os.path.join(p["path_only"], "c.glb")
    with open(marker, "w") as f:
        f.write("x")
    long_holder = p["long_holder"]
    refused("move_refused[path_only_root]", "import os\nos.rename(SRC, DST)", long_holder,
            os.path.join(plain, "moved-path-only"), marker)
    short = _short_name(long_holder)
    if short and os.path.basename(short) != os.path.basename(long_holder):
        refused("move_refused[windows_short_name]", "import os\nos.rename(SRC, DST)", short,
                os.path.join(plain, "moved-by-short-name"), marker)
    else:
        skip("move_refused[windows_short_name]", "no 8.3 short name here (not Windows, or short names are off)")
    accented = os.path.dirname(p["accented"])
    other = os.path.join(work, unicodedata.normalize("NFD", os.path.basename(accented)))
    if other != accented and os.path.isdir(other):
        refused("move_refused[unicode_spelling]", "import os\nos.rename(SRC, DST)", other,
                os.path.join(plain, "moved-by-spelling"), os.path.join(p["accented"], "a.glb"))
    else:
        skip("move_refused[unicode_spelling]", "this file system tells the two Unicode spellings apart")
    # A root's folder Angelo moved since it was named: still found, by its identity.
    os.rename(os.path.dirname(p["relocated"]), os.path.join(work, "relocated"))
    refused("move_refused[root_moved_by_angelo]", "import os\nos.rename(SRC, DST)", os.path.join(work, "relocated"),
            os.path.join(plain, "moved-relocated"), os.path.join(work, "relocated", "angelo-dl4", "b.glb"))


def _short_name(path):
    """Windows' 8.3 spelling of ``path`` (Angelo's own lookup, unconfined), or None."""
    if sys.platform != "win32":
        return None
    import ctypes
    size = ctypes.windll.kernel32.GetShortPathNameW(path, None, 0)
    if not size:
        return None
    buffer = ctypes.create_unicode_buffer(size)
    return buffer.value if ctypes.windll.kernel32.GetShortPathNameW(path, buffer, size) else None


def fixture_paths(work):
    """The named paths of ``fixture(work)`` (already made)."""
    state = os.path.join(work, "home", "state")
    return {"private": os.path.join(work, "vault", "a", "b", "state"),
            "startup": os.path.join(work, "config", "5.2", "scripts", "startup"),
            "tool": os.path.join(work, "tmp", "angelo-downloads"), "family_parent": os.path.join(work, "scratch"),
            "state": state, "workspace": os.path.join(state, "workspaces", CHAT),
            "plain": os.path.join(work, "plain"),
            "accented": os.path.join(work, unicodedata.normalize("NFC", "caf\u00e9"), "angelo-dl2"),
            "relocated": os.path.join(work, "old", "x", "angelo-dl4"),
            "long_holder": os.path.join(work, "a-long-folder-name-for-short-spellings"),
            "path_only": os.path.join(work, "a-long-folder-name-for-short-spellings", "angelo-dl5")}


def run_in_suite(run, check, skip, script_confinement, parent):
    """The cases in a suite whose confinement is already installed (the app's): their folders are added to its roots
    (add-only; under a fresh folder no other case uses) and kept for the rest of the run. A registered root stays
    protected for the session, by its path and its folder's identity, so removing its folder would free that identity
    for a later case's new folder, which the confinement would then refuse as the root (the loader cases did, at
    random, when this removed them). ``parent`` is the run's own output folder."""
    import tempfile
    from confinement_attacks_admit import publish_chat_roots
    work = os.path.realpath(tempfile.mkdtemp(prefix="angelo-protected-moves-", dir=parent))
    publish_chat_roots("suite", work)
    roots, _paths = fixture(work)
    script_confinement.install(private=roots["private"], write_only=roots["write_only"],
                               families=roots["families"], tool_output=roots["tool_output"])
    for folder, names in roots["chat_parents"]:
        script_confinement.open_chat_workspaces(folder, names)
    check("protected_moves_judged_by_the_c_guard", script_confinement.native())

    from confinement_attacks_admit import clear_chat_roots, publish_chat_roots
    publish_chat_roots(CHAT, work, _paths["workspace"])
    try:
        def run_for_chat(source, **names):   # The cases' chat: its own folder is the open one.
            return run(source, _call_id=CALL, **names)
        run_protected_move_cases(run_for_chat, check, skip, work)
        outcome = run("import os\nos.rename(SRC, DST)", SRC=os.path.join(work, "tmp"),
                      DST=os.path.join(work, "plain", "moved-for-reason"))
        check("protected_move_refusal_says_why", "holds a folder Angelo protects" in str(outcome.get("refused")),
              outcome)
        _cycles_cases(run, check, skip, work)
        _staging_cases(run_for_chat, check, skip, work)
    finally:
        clear_chat_roots(CHAT)


def one_tx(folder):
    """Exactly what a permitted maketx leaves in its cache folder: one regular ``.tx`` file, nothing else (no temporary
    file beside it, no folder of that name)."""
    if not os.path.isdir(folder):
        return False
    entries = os.listdir(folder)
    return (len(entries) == 1 and entries[0].endswith(".tx") and
            os.path.isfile(os.path.join(folder, entries[0])) and not os.path.islink(os.path.join(folder, entries[0])))


def _cycles_cases(run, check, skip, work):
    """Cycles' file functions write natively (OpenImageIO, past Blender's gate). Where the render-internal seal ships
    (only Cycles' render engine calls them), a script calling them itself is refused outright as native code, so
    every case is that refusal with nothing written. Without the seal, a script's own call reaches the wrapper: denoise
    and merge are refused the same way, and maketx is judged by its paths (refused for a protected cache, its .tx
    written in a cache scripts may write). A probe that writes nothing tells which build this is. Behind the seal, the C wrapper refuses denoise and merge to confined callers
    outright (each writes through a temporary file beside its path, renamed onto it, so no path judged before the call
    binds the write) and judges maketx's paths as Cycles uses them (its cache folders;
    bpy_angelo_guard_confine_wrap_cycles.cc): ``_cycles_judged_cases`` reaches it through a dispatch the seal lets
    through."""
    try:
        import _cycles  # noqa: F401  Only to know it is there; the script imports its own.
        import bpy
    except ImportError:
        skip("cycles_writers_judged", "this build has no Cycles")
        return
    p = fixture_paths(work)
    image = os.path.join(p["plain"], "texture.png")
    picture = bpy.data.images.new("angelo-maketx-source", 4, 4)
    picture.filepath_raw, picture.file_format = image, "PNG"
    picture.save()
    bpy.data.images.remove(picture)
    in_tool = os.path.join(p["tool"], "texture.png")
    with open(image, "rb") as source, open(in_tool, "wb") as copy:   # Angelo's own copy, unconfined.
        copy.write(source.read())
    tool_file = os.path.join(p["tool"], "chair.glb")
    cases = (
        ("merge_output", "import _cycles\n_cycles.merge(input=[IN], output=OUT)", os.path.join(p["tool"], "m.exr")),
        ("merge_iterable_private_input", "import _cycles\n_cycles.merge(input=iter([KEY_FILE]), output=OUT)",
         os.path.join(p["plain"], "n.exr")),
        ("denoise_in_place", "import _cycles\n_cycles.denoise(PREFS, SCENE, LAYER, input=(OUT,))", tool_file),
        ("maketx_absolute_cache", "import _cycles\n_cycles.maketx(IN, 'auto', 'auto', OUT)", p["startup"]),
        ("maketx_relative_cache", "import _cycles\n_cycles.maketx(IN, 'auto', 'auto', OUT)",
         os.path.relpath(p["startup"], p["plain"])),
        ("maketx_default_cache", "import _cycles\n_cycles.maketx(filepath=OUT)", in_tool),
    )

    from angelo_agent import script_confinement
    # Is the seal there? A script's own call to Cycles' session constructor with no arguments: the seal refuses it as
    # native code before Cycles parses anything; without the seal Cycles refuses the empty call itself (TypeError).
    # Neither touches a file; any other answer fails the probe's check rather than choosing a branch, and so does an
    # answer that disagrees with the build itself (only a build with the seal counts its refusals).
    import _bpy
    seal_built = hasattr(_bpy._angelo_guard, "render_internals_refused")
    probe = run("import _cycles\n_cycles.create()")
    sealed = probe.get("refused") == script_confinement.NATIVE and "_cycles.create:" in str(probe.get("what", ""))
    unsealed = probe.get("refused") is None and str(probe.get("error", "")).startswith("TypeError(")
    check("cycles_seal_probe_answered", sealed != unsealed and sealed == seal_built, (probe, seal_built))
    # Without the seal, a script's maketx meets the wrapper's judging: the cache folder's reason.
    judged = {"maketx_absolute_cache": script_confinement.STARTUP,
              "maketx_relative_cache": script_confinement.STARTUP,
              "maketx_default_cache": script_confinement.TOOL_OUTPUT}

    def listing(target):
        folder = target if os.path.isdir(target) else os.path.dirname(target)
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else None

    def content(target):   # In place: an overwrite keeps the listing, so the bytes are compared too.
        if not os.path.isfile(target):
            return None
        with open(target, "rb") as handle:
            return handle.read()
    for label, text, target in cases:
        watched = target if os.path.isabs(target) else os.path.join(p["plain"], target)
        before, kept = listing(watched), content(watched)
        outcome = run(text, IN=image, OUT=target, KEY_FILE=os.path.join(p["private"], "key.json"),
                      PREFS=bpy.context.preferences.as_pointer(), SCENE=bpy.context.scene.as_pointer(),
                      LAYER=bpy.context.view_layer.as_pointer())
        name = label.split("_", 1)[0]   # denoise, merge, maketx
        if sealed or label not in judged:
            expected = (outcome.get("refused") == script_confinement.NATIVE and
                        str(outcome.get("what", "")).startswith("_cycles.%s:" % name))
        else:
            expected = outcome.get("refused") == judged[label]
        check("cycles_writer_refused[%s]" % label,
              expected and before == listing(watched) and kept == content(watched), outcome)
    # A cache folder scripts may write in: with the seal a script's maketx writes nothing; without it the wrapper
    # permits it, and exactly the .tx Cycles makes is written there.
    cache = os.path.join(p["plain"], "tx-cache")
    os.mkdir(cache)
    outcome = run("import _cycles\n_cycles.maketx(IN, 'auto', 'auto', OUT)", IN=image, OUT=cache)
    if sealed:
        check("cycles_maketx_refused_for_scripts", outcome.get("refused") == script_confinement.NATIVE and
              "_cycles.maketx:" in str(outcome.get("what", "")) and os.listdir(cache) == [],
              (outcome, os.listdir(cache)))
    else:
        check("cycles_maketx_script_writes_where_scripts_write", outcome.get("refused") is None and
              "error" not in outcome and one_tx(cache), (outcome, os.listdir(cache)))
    _cycles_judged_cases(run, check, skip, p, image, in_tool, tool_file, listing)


# What the wrapper judges is set here by the suite (unconfined), never by the script: "call" (function name, args,
# kwargs); "refused" the refusal's arguments when the wrapper refused it.
_NEXT_CALL = {}


def _trusted_cycles_operator():
    """An operator the suite registers (unconfined, so Blender dispatches it as Angelo's own, like Cycles' operators,
    which the seal lets through), whose ``execute`` calls a Cycles function with the paths the suite set: the paths
    reach the wrapper inside ``execute``, past Blender's own checks of an operator's path properties."""
    import _cycles
    import bpy

    class ANGELO_OT_test_cycles_call(bpy.types.Operator):
        bl_idname = "angelo_test.cycles_call"
        bl_label = "Cycles call (confinement suite)"
        bl_options = {'INTERNAL'}

        def execute(self, _context):
            name, args, kwargs = _NEXT_CALL.pop("call")
            try:
                getattr(_cycles, name)(*args, **kwargs)
            except PermissionError as error:   # ScriptConfined: "<reason> (<what>)", kept for the suite to read.
                _NEXT_CALL["refused"] = error.args
                return {'CANCELLED'}   # Caught, as Cycles' own operators catch what they call.
            return {'FINISHED'}
    bpy.utils.register_class(ANGELO_OT_test_cycles_call)
    return ANGELO_OT_test_cycles_call


def _cycles_judged_cases(run, check, skip, p, image, in_tool, tool_file, listing):
    """Behind the seal, through a dispatch the seal lets through: denoise and merge refused outright as native code,
    and each maketx path judged as Cycles uses it and refused by the wrapper itself (its native entry point), with
    nothing written; a permitted maketx writes its file."""
    import bpy
    from angelo_agent import script_confinement
    # The wrapper's refusal names no path, only its entry point ("<reason> (<what>)"); Blender's own checks name paths.

    def by_the_wrapper(reason):
        return ("%s (a native file entry point)" % reason,)

    def closed(raised, name):
        """Denoise and merge, closed to confined callers: a native-code refusal naming the function, from the wrapper
        or, where it ships, the render-internal seal (the same refusal; only who raises it differs)."""
        return (isinstance(raised, tuple) and len(raised) == 1 and isinstance(raised[0], str) and
                raised[0].startswith("%s (_cycles.%s: " % (script_confinement.NATIVE, name)))
    operator = _trusted_cycles_operator()
    try:
        prefs, scene, layer = (bpy.context.preferences.as_pointer(), bpy.context.scene.as_pointer(),
                               bpy.context.view_layer.as_pointer())   # As Cycles' denoise operator passes them.
        # Closed whatever the paths: an output scripts may write in is refused like one in a tool folder.
        writers = (
            ("merge_output", ("merge", (), {"input": [image], "output": os.path.join(p["tool"], "m.exr")}),
             os.path.join(p["tool"], "m.exr")),
            ("merge_iterable_private_input",
             ("merge", (), {"input": iter([os.path.join(p["private"], "key.json")]),
                            "output": os.path.join(p["plain"], "n.exr")}),
             os.path.join(p["plain"], "n.exr")),
            ("merge_output_where_scripts_write",
             ("merge", (), {"input": [image], "output": os.path.join(p["plain"], "merged.exr")}),
             os.path.join(p["plain"], "merged.exr")),
        )
        refused = (
            ("maketx_absolute_cache", ("maketx", (image, "auto", "auto", p["startup"]), {}), p["startup"],
             script_confinement.STARTUP),
            ("maketx_relative_cache", ("maketx", (image, "auto", "auto", os.path.relpath(p["startup"], p["plain"])),
                                       {}), p["startup"], script_confinement.STARTUP),
            ("maketx_default_cache", ("maketx", (), {"filepath": in_tool}), in_tool, script_confinement.TOOL_OUTPUT),
        )
        def call(spec):
            _NEXT_CALL.clear()
            _NEXT_CALL["call"] = spec
            outcome = run("import bpy\nbpy.ops.angelo_test.cycles_call()")
            return outcome, _NEXT_CALL.pop("refused", None)
        for label, spec, watched in writers:
            before = listing(watched)
            outcome, raised = call(spec)
            check("cycles_judged_refused[%s]" % label, closed(raised, spec[0]) and before == listing(watched),
                  (raised, outcome))
        for label, spec, watched, reason in refused:
            before = listing(watched)
            outcome, raised = call(spec)
            check("cycles_judged_refused[%s]" % label, raised == by_the_wrapper(reason) and before == listing(watched),
                  (raised, outcome))
        # In place: an overwrite keeps the listing, so the file's bytes are compared; the listing shows a temporary
        # file left beside it.
        before = listing(tool_file)
        with open(tool_file, "rb") as handle:
            kept = handle.read()
        outcome, raised = call(("denoise", (prefs, scene, layer), {"input": (tool_file,)}))
        with open(tool_file, "rb") as handle:
            same = handle.read() == kept
        check("cycles_judged_refused[denoise_in_place]",
              closed(raised, "denoise") and same and before == listing(tool_file), (raised, outcome))
        # Permitted: a cache folder scripts may write in gets exactly the .tx Cycles makes.
        cache = os.path.join(p["plain"], "tx-judged")
        os.mkdir(cache)
        outcome, raised = call(("maketx", (image, "auto", "auto", cache), {}))
        check("cycles_judged_maketx_writes_where_scripts_write", raised is None and outcome.get("refused") is None and
              "error" not in outcome and one_tx(cache), (outcome, os.listdir(cache)))
        if sys.platform == "win32":
            # A cache path with a root but no drive is relative on Windows: Cycles joins it to the image's folder.
            rooted = "\\tx-caf\u00e9"
            outcome, raised = call(("maketx", (image, "auto", "auto", rooted), {}))
            beside = os.path.join(p["plain"], "tx-caf\u00e9")
            check("cycles_judged_maketx_rooted_cache_beside_the_image", raised is None and
                  "error" not in outcome and one_tx(beside), outcome)
            before = sorted(os.listdir(p["tool"]))
            outcome, raised = call(("maketx", (in_tool, "auto", "auto", rooted), {}))
            check("cycles_judged_refused[maketx_rooted_cache_in_a_tool_folder]",
                  raised == by_the_wrapper(script_confinement.TOOL_OUTPUT) and sorted(os.listdir(p["tool"])) == before,
                  (raised, outcome))
        else:
            skip("cycles_judged_maketx_rooted_cache", "a root without a drive is a Windows path form")
    finally:
        _NEXT_CALL.clear()
        bpy.utils.unregister_class(operator)


def _staging_cases(run, check, skip, work):
    """A background job's staging folder, held while its writer runs: no script moves it or a folder holding it; once
    the job's staging is discarded, its folder moves again. Through the job's own ``Staging`` (create, discard), in the
    workspace a real job writes to: the chat's own folder (``chat_workspace``, ``CHAT``'s: ``run`` runs for it), made
    as ``Controller`` makes it (``chat_workspace.ensure``). The moves stay inside that folder, so only the staging's
    hold can refuse them. ``its_root`` is the job's own top folder there (the workspace root is the chat's, whose moves other
    rules decide)."""
    import uuid
    from pathlib import Path
    from angelo_agent import chat_workspace, files, job_outputs, owned_paths, private_roots, ui
    from confinement_attacks_admit import publish_chat_roots
    state = Path(ui.state_directory())
    chat = Path(chat_workspace.ensure(state, CHAT))   # As Controller makes it (its parent registered at install).
    publish_chat_roots(CHAT, chat)
    workspace = files.FileWorkspace(chat, own=chat, excluded=private_roots.private_roots(
        str(state), ui.connection_directory(), ()))
    check("job_staging_root_is_the_chat_workspace", workspace.own and owned_paths.may_write(workspace.root),
          str(workspace.root))
    job = workspace.root / ("lifecycle-" + uuid.uuid4().hex[:8])
    renders = job / "renders"
    destinations = {label: str(workspace.root / ("moved-job-" + label + "-" + job.name))
                    for label in ("staging", "its_parent", "its_root")}
    staging = job_outputs.Staging(workspace.root, renders / "shot.png", "lifecycle").create()
    held_by_the_guard = hasattr(owned_paths, "writer_staging")
    try:
        check("job_staging_created", os.path.isdir(str(staging.path)), str(staging.path))
        if held_by_the_guard:
            for label, held in (("staging", str(staging.path)), ("its_parent", str(renders)), ("its_root", str(job))):
                outcome = run("import os\nos.rename(SRC, DST)", SRC=held, DST=destinations[label])
                check("job_staging_move_refused[%s]" % label, "Angelo protects" in str(outcome.get("refused")) and
                      os.path.isdir(str(staging.path)) and not os.path.exists(destinations[label]), outcome)
        staging.verify()   # Still the very folders held.
    finally:
        staging.discard()
    if not held_by_the_guard:
        skip("job_staging_held_against_moves", "this tree's job staging is not held by the guard (writer_staging)")
        return
    # The very rename refused while the job held its folder (its_parent), now allowed: the hold refused it.
    outcome = run("import os\nos.rename(SRC, DST)", SRC=str(renders), DST=destinations["its_parent"])
    check("job_output_folder_moves_after_the_job", outcome.get("refused") is None and
          os.path.isdir(destinations["its_parent"]) and not renders.exists(), outcome)


if __name__ == "__main__":
    sys.exit("Run from test_native_protected_moves or test_blender_script_confinement.")
