# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Launch and tool pins for the candidate Darwin bound publisher."""

import ctypes
import hashlib
import os
import re
import stat
import sys
from contextlib import ExitStack
from pathlib import Path

import publisher_darwin_custody as darwin
import release_toolchain_macos
from published_files import PublishError

SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
SYSTEM_TOOLS = {"codesign": "/usr/bin/codesign", "spctl": "/usr/sbin/spctl", "hdiutil": "/usr/bin/hdiutil",
                "security": "/usr/bin/security"}
LAUNCH_KEYS = {"PATH", "HOME", "LC_ALL", "USER", "LOGNAME", "DEVELOPER_DIR", "ANGELO_XCODE_PIN",
               "ANGELO_PUBLISH_PYTHON", "ANGELO_PUBLISH_PYTHON_SHA256", "ANGELO_PUBLISH_STAPLER_SHA256",
               "ANGELO_KEYCHAIN_SERVICE"}


def _executing_path():
    query = darwin._libc()._NSGetExecutablePath
    query.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint32)]
    query.restype = ctypes.c_int
    path = ctypes.create_string_buffer(4096)
    size = ctypes.c_uint32(len(path))
    if query(path, ctypes.byref(size)) != 0:
        raise PublishError("cannot determine the Darwin publisher's running executable")
    return os.fsdecode(path.value)


def _tool_binding(path, digest=None, *, executable=False):
    with ExitStack() as stack:
        parent, ancestry = darwin._directory(stack, path.parent)
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        stack.callback(os.close, fd)
        entry = os.fstat(fd)
        if (not stat.S_ISREG(entry.st_mode) or entry.st_uid != 0 or entry.st_mode & 0o022
                or (executable and not entry.st_mode & stat.S_IXOTH) or not darwin._no_acl(fd)
                or darwin.mount_identity(fd) != ancestry[-1][1]):
            raise PublishError("untrusted Darwin publisher toolchain file: %s" % path)
        if digest is not None:
            with os.fdopen(fd, "rb", closefd=False) as stream:
                sha256 = hashlib.sha256()
                for block in iter(lambda: stream.read(1 << 20), b""):
                    sha256.update(block)
            if sha256.hexdigest() != digest:
                raise PublishError("Darwin publisher tool digest differs from its pin: %s" % path)
        current = os.stat(path, follow_symlinks=False)
        if _file_binding(current) != _file_binding(entry) or _file_binding(os.fstat(fd)) != _file_binding(entry):
            raise PublishError("Darwin publisher toolchain file changed: %s" % path)
        return ancestry, _file_binding(entry)


def _file_binding(entry):
    return (darwin.identity(entry), entry.st_uid, entry.st_mode, entry.st_nlink, entry.st_size,
            entry.st_ctime_ns, entry.st_mtime_ns)


class Launch:
    def __init__(self):
        darwin.require_native_arm64()
        import pwd

        if not (sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.no_site):
            raise PublishError("Darwin publisher requires the pinned interpreter launched with -I -B -S")
        try:
            account = pwd.getpwuid(darwin.publisher_uid())
        except KeyError:
            raise PublishError("Darwin publisher UID has no local account record") from None
        self.launch_env = dict(os.environ)
        env = self.launch_env
        if (env.keys() - LAUNCH_KEYS or env.get("PATH") != SYSTEM_PATH or env.get("LC_ALL") != "C"
                or env.get("HOME") != account.pw_dir or env.get("USER", account.pw_name) != account.pw_name
                or env.get("LOGNAME", account.pw_name) != account.pw_name):
            raise PublishError("Darwin publisher requires the controlled launch environment")
        self.cwd = Path(__file__).resolve().parent
        if Path.cwd() != self.cwd:
            raise PublishError("Darwin publisher must launch from its pinned script directory")
        self.python = darwin._absolute_directory(env.get("ANGELO_PUBLISH_PYTHON"))
        if {sys.executable, sys._base_executable, _executing_path()} != {str(self.python)}:
            raise PublishError("Darwin publisher is not running the pinned absolute Python executable")
        self.developer = darwin._absolute_directory(env.get("DEVELOPER_DIR"))
        self.stapler = self.developer / "usr/bin/stapler"
        self.xcode_version = self.developer.parent / "version.plist"
        self.pins = ((self.python, env.get("ANGELO_PUBLISH_PYTHON_SHA256", "")),
                     (self.stapler, env.get("ANGELO_PUBLISH_STAPLER_SHA256", "")))
        if any(not re.fullmatch(r"[0-9a-f]{64}", digest) for _, digest in self.pins):
            raise PublishError("Darwin publisher requires exact Python and stapler SHA-256 pins")
        self.bound_tools = {path: _tool_binding(path, digest, executable=True) for path, digest in self.pins}
        self.bound_xcode_version = _tool_binding(self.xcode_version)
        self._check_xcode()
        self.environment = {name: env[name] for name in ("PATH", "HOME", "LC_ALL", "DEVELOPER_DIR")}

    def _check_xcode(self):
        try:
            version, build = release_toolchain_macos.xcode(self.developer)
        except AttributeError:
            raise PublishError("Darwin publisher Xcode version record is invalid") from None
        if not version or not build or self.launch_env.get("ANGELO_XCODE_PIN") != "%s %s" % (version, build):
            raise PublishError("Darwin publisher requires the exact pinned Xcode version and build")

    def check(self):
        if dict(os.environ) != self.launch_env or Path.cwd() != self.cwd:
            raise PublishError("Darwin publisher launch environment or working directory changed")
        for path, binding in self.bound_tools.items():
            if _tool_binding(path, executable=True) != binding:
                raise PublishError("Darwin publisher tool identity changed: %s" % path)
        if _tool_binding(self.xcode_version) != self.bound_xcode_version:
            raise PublishError("Darwin publisher Xcode version record changed")
        self._check_xcode()
