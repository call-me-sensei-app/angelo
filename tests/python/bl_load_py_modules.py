# SPDX-FileCopyrightText: 2011-2022 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

# simple script to enable all addons, and disable

"""
./blender.bin --background --factory-startup --python tests/python/bl_load_py_modules.py
"""

import bpy
import addon_utils

import sys
import os

# Modules to exclude relative to their location in `sys.path`.
# The trailing components of the path are used instead of the module name.
# Both script files & directories are supported which prevents searching inside the directory.
EXCLUDE_MODULE_PATHS = {
    "_bl_i18n_utils",
    "_bl_previews_utils",
    "cycles",

    # These tests which run stand-alone and aren't imported as modules.
    os.path.join("bl_pkg", "tests"),

    # Angelo: the Unreal Editor plugin the add-on installs into an Unreal project. Its Python runs inside Unreal
    # (`import unreal`), never in Blender, so it is a payload, not a module.
    os.path.join("angelo_agent", "unreal_plugin"),
}

# Angelo: add-on modules that are deliberately another module under the add-on's name (each replaces its own
# `sys.modules` entry with the shared helper: one module object for code that must not import the add-on package).
# Only these may resolve to another file; the target must be loaded from its own file by this test.
ALIAS_MODULES = {
    "angelo_agent.app_launch": "angelo_app_launch",
    "angelo_agent.change_clock": "angelo_change_clock",
    "angelo_agent.live_windows": "angelo_live_windows",
    "angelo_agent.render_device": "angelo_render_device.device",
    "angelo_agent.render_device_facts": "angelo_render_device.facts",
    "angelo_agent.render_device_session": "angelo_render_device.session",
}

# Some modules need to add to the `sys.path`.
MODULE_SYS_PATHS = {
    # Runs in a Python subprocess, so its expected its basedir can be imported.
    "io_blend_utils.blendfile_pack": ".",
}

if not bpy.app.build_options.freestyle:
    EXCLUDE_MODULE_PATHS.add("render_freestyle_svg")

if not bpy.app.build_options.xr_openxr:
    EXCLUDE_MODULE_PATHS.add("viewport_vr_preview")

EXCLUDE_MODULE_DIRS = (
    os.path.join(bpy.utils.user_resource('SCRIPTS')),
) + tuple(addon_utils.paths()[1:])


def module_names_recursive(mod_dir, *, parent=None):
    """
    a version of bpy.path.module_names that includes non-packages
    """

    is_package = os.path.exists(os.path.join(mod_dir, "__init__.py"))

    for n in os.listdir(mod_dir):
        if not n.startswith((".", "_")):
            submod_full = os.path.join(mod_dir, n)
            if os.path.isdir(submod_full):
                if not parent:
                    subparent = n
                else:
                    subparent = parent + "." + n
                yield from module_names_recursive(submod_full, parent=subparent)
            elif n.endswith(".py") and is_package is False:
                submod = n[:-3]
                if parent:
                    submod = parent + "." + submod
                yield submod, submod_full


def module_names_all(mod_dir):
    yield from bpy.path.module_names(mod_dir)
    yield from module_names_recursive(mod_dir)


def source_list(path, filename_check=None):
    from os.path import join
    for dirpath, dirnames, filenames in os.walk(path):
        # skip '.git'
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]

        for filename in filenames:
            filepath = join(dirpath, filename)
            if filename_check is None or filename_check(filepath):
                yield filepath


def load_modules():
    VERBOSE = os.environ.get("BLENDER_VERBOSE") is not None

    modules = []
    module_paths = []
    # Angelo: `(file, name, module)` of the listed alias modules (ALIAS_MODULES), and the file this scan found for
    # every module name, so an alias's target is checked against its own discovered file.
    aliases = []
    discovered_files = {}

    # paths blender stores scripts in.
    paths = bpy.utils.script_paths()

    print("Paths:")
    for script_path in paths:
        print("\t'%s'" % script_path)

    #
    # find all sys.path we added
    for script_path in paths:
        for mod_dir in sys.path:
            if mod_dir.startswith(script_path):
                if not mod_dir.startswith(EXCLUDE_MODULE_DIRS):
                    if mod_dir not in module_paths:
                        if os.path.exists(mod_dir):
                            module_paths.append(mod_dir)

    #
    # collect modules from our paths.
    module_names = {}
    for mod_dir in module_paths:
        # print("mod_dir", mod_dir)
        for mod, mod_full in bpy.path.module_names(mod_dir):
            if mod in EXCLUDE_MODULE_PATHS:
                continue
            if mod in module_names:
                mod_dir_prev, mod_full_prev = module_names[mod]
                raise Exception("Module found twice %r.\n    (%r -> %r, %r -> %r)" %
                                (mod, mod_dir, mod_full, mod_dir_prev, mod_full_prev))

            modules.append(__import__(mod))
            discovered_files[mod] = mod_full

            module_names[mod] = mod_dir, mod_full
    del module_names

    #
    # test we tested all files except for presets and templates
    ignore_paths = [
        os.sep + "presets" + os.sep,
        os.sep + "templates_osl" + os.sep,
        os.sep + "templates_py" + os.sep,
        os.sep + "bl_app_templates_system" + os.sep,
    ]
    # Angelo: the excluded paths alone, also skipped before import (below).
    exclude_paths = ([(os.sep + f + os.sep) for f in EXCLUDE_MODULE_PATHS] +
                     [(os.sep + f + ".py") for f in EXCLUDE_MODULE_PATHS])
    ignore_paths += exclude_paths

    #
    # now submodules
    for m in modules:
        filepath = m.__file__
        if os.path.basename(filepath).startswith("__init__."):
            mod_dir = os.path.dirname(filepath)
            for submod, submod_full in module_names_all(mod_dir):
                # fromlist is ignored, ugh.
                mod_name_full = m.__name__ + "." + submod

                # Angelo: an excluded path is never imported (not only excused afterwards): a payload for another
                # program would run up to its first import of that program.
                if any(excluded in submod_full for excluded in exclude_paths):
                    continue

                sys_path_back = sys.path[:]

                sys.path.extend([
                    os.path.normpath(os.path.join(mod_dir, f))
                    for f in MODULE_SYS_PATHS.get(mod_name_full, ())
                ])

                try:
                    __import__(mod_name_full)
                    mod_imp = sys.modules[mod_name_full]

                    sys.path[:] = sys_path_back
                    discovered_files[mod_name_full] = submod_full

                    # check we load what we ask for.
                    # Angelo: or one of the listed alias modules (ALIAS_MODULES), which is its target module; the
                    # target is checked against its own discovered file below.
                    if not os.path.samefile(mod_imp.__file__, submod_full):
                        assert ALIAS_MODULES.get(mod_name_full) == mod_imp.__name__
                        aliases.append((submod_full, mod_name_full, mod_imp))
                        continue

                    modules.append(mod_imp)
                except Exception:
                    import traceback
                    # Module might fail to import, but we don't want whole test to fail here.
                    # Reasoning:
                    # - This module might be in ignored list (for example, preset or template),
                    #   so failing here will cause false-positive test failure.
                    # - If this is module which should not be ignored, it is not added to list
                    #   of successfully loaded modules, meaning the test will catch this
                    #   import failure.
                    # - We want to catch all failures of this script instead of stopping on
                    #   a first big failure.
                    do_print = True
                    if not VERBOSE:
                        for ignore in ignore_paths:
                            if ignore in submod_full:
                                do_print = False
                                break
                    if do_print:
                        traceback.print_exc()

    #
    # check which filepaths we didn't load
    source_files = []
    for mod_dir in module_paths:
        source_files.extend(source_list(mod_dir, filename_check=lambda f: f.endswith(".py")))

    source_files = list(set(source_files))
    source_files.sort()

    #
    # remove loaded files
    loaded_files = list({m.__file__ for m in modules})
    loaded_files.sort()

    for alias_file, alias_name, target in aliases:
        # The alias is exactly the module this test imported under the target's name, from the file the scan found.
        target_name = ALIAS_MODULES[alias_name]
        target_file = discovered_files.get(target_name)
        if (target_file is None or sys.modules.get(target_name) is not target or
                not any(m is target for m in modules) or not os.path.samefile(target.__file__, target_file)):
            raise Exception("Alias %r (%s) is not %s loaded from its own file %r" %
                            (alias_file, alias_name, target_name, target_file))
    loaded_files.extend(alias_file for alias_file, _name, _target in aliases if alias_file not in loaded_files)

    for f in loaded_files:
        source_files.remove(f)

    for f in source_files:
        for ignore in ignore_paths:
            if ignore in f:
                break
        else:
            raise Exception("Source file %r not loaded in test" % f)

    print("loaded %d modules" % len(loaded_files))


def main():
    load_modules()


if __name__ == "__main__":
    main()
