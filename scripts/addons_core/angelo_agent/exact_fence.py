# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One synchronous span of exact reads: what it computes once, it never computes again.

An edit used to run nine full exact checks of each written object, and each
check walked the object's whole dependency closure several times (the
fingerprint, the undeclared-dependency search, the evaluation preflight, stage
validation), reading every material and node tree again each time.

A *fence* is a span of main-thread code that only reads Blender data: no stage
evaluation (``view_layer.update`` runs drivers and depsgraph handlers), kernel,
operator, hydration or suspension, ID creation, deletion or write, and no
event processing, runs inside it. Nothing in the document can change between
two reads in one fence, so inside it a datablock's dependency links, an
object's mutable closure, its fingerprint, its custom-link admission and its
object revision are computed once and reused: a repeated check compares the
same exact content it would have read again. The memo belongs to the fence and
dies with it; it is never a cache across time, and nothing is ever reused
because a pointer, a count or a depsgraph flag looks unchanged
(``doc/angelo/agent_execution.rst``, "Exact fences").

Fences are opened only around audited read-only spans (bind, verify, stage
validation reads, and the two commit fences: the fresh precondition with the
verify after it, and the preparation fence with the commit's own checks).
A span never contains a callback-capable step: the live window is settled
before each commit fence opens, so the settle inside it finds nothing to
evaluate. An RNA read that rebuilds the view-layer cache drops the memo first
while keeping the native callback guard. Every callback-capable entry point
still calls ``end`` first, so a memo cannot outlive a step that could change
data even if a span were drawn too wide, and commit refuses to write when one
ran after its proofs.
Blender's Python API is single-threaded: a fence trusts that no other thread
writes Blender data while the main thread holds the interpreter, as every
exact check does.
"""

import contextlib
import functools
import threading
from types import BuiltinFunctionType

try:
    from _bpy import _rna_declaration_generation as _read_generation
except ImportError:  # Host tests have no native declaration generation.
    _read_generation = None

_current = None
_ends = 0   # How many callback-capable steps began (``end``): a proof taken at one count is stale once it moves.
_MAIN = threading.main_thread().ident


class Fence:
    """The memo of one fence: links per datablock, closures, and full per-object checks."""

    __slots__ = ("links", "closures", "checks", "tables", "native_scope")

    def __init__(self, native_scope):
        self.native_scope = native_scope
        self.clear_memo()

    def clear_memo(self):
        """Drop reads and direct-commit markers while keeping the callback guard active."""
        self.links = {}  # Original ID UID -> [(holder, property, ID)].
        self.closures = {}  # Original object UID -> its mutable dependency closure.
        self.checks = {}  # (check name, *identity) -> the check's complete result.
        self.tables = {}  # (table name, generation, compiled type) -> the declarations a walker reads.


try:
    from bpy.types import _AngeloExactReadRefused as _CallbackRefused
except ImportError:
    _CallbackRefused = None

if not isinstance(_CallbackRefused, type) or not issubclass(_CallbackRefused, BaseException):
    class _CallbackRefused(BaseException):
        """Host stand-in for a refusal that crosses optional-value fallbacks."""


def _native_scope():
    try:
        from bpy.types import _angelo_exact_read_scope
    except ImportError:  # Host tests do not have RNA dispatch.
        return None
    return _angelo_exact_read_scope if isinstance(_angelo_exact_read_scope, BuiltinFunctionType) else None


def declaration_generation():
    return _read_generation() if isinstance(_read_generation, BuiltinFunctionType) else None


def _main_thread():
    return threading.get_ident() == _MAIN


def _callback_refusal(error):
    """Keep the innermost Angelo frame in structured results without serializing the traceback."""
    from .rna_fields import python_read_refusal
    refusal = python_read_refusal(*error.args)
    site = error.__traceback__
    while site is not None:
        frame = site.tb_frame
        module = frame.f_globals.get("__name__", "")
        if type(module) is str and module.startswith(__package__ + "."):
            refusal.details["read_site"] = {"module": module, "function": frame.f_code.co_name, "line": site.tb_lineno}
        site = site.tb_next
    return refusal


@contextlib.contextmanager
def fence():
    """Share exact reads until this block ends or a callback-capable step calls ``end``.

    A nested fence joins the open one. Off the main thread nothing is shared.
    RNA reads of stored dynamic enums return the stored integer (or the declared default).
    Code inside a fence must compare those values with enum numbers.
    """
    global _current
    owned = None
    try:
        if _current is None and _main_thread():
            owned = _current = Fence(_native_scope())
            if owned.native_scope is not None:
                owned.native_scope(True)
        yield
    except _CallbackRefused as error:
        raise _callback_refusal(error) from error
    finally:
        if owned is not None and _current is owned:
            _close()   # The span ends; no callback-capable step began, so ``ends`` keeps its count.


def reads_only(function):
    """Run a function that only reads Blender data in one exact fence, or the caller's."""
    @functools.wraps(function)
    def fenced(*args, **kwargs):
        with fence():
            return function(*args, **kwargs)
    return fenced


def _program_scope():
    try:
        from bpy.types import _angelo_program_read_scope as scope
    except ImportError:  # Host tests have no native RNA dispatch.
        return None
    return scope if isinstance(scope, BuiltinFunctionType) else None


@contextlib.contextmanager
def program_reads():
    """Block Python getters during a staged operation, even when its writes end the read-only memo."""
    scope = _program_scope()
    if scope is None:
        yield
        return
    previous = scope(None)
    try:
        scope(True)
        yield
    except _CallbackRefused as error:
        raise _callback_refusal(error) from error
    finally:
        scope(previous)


def end():
    """A callback-capable step begins: nothing read before it may be reused after it. Main thread only, as every
    caller is (fences exist only there); an extra end only drops sharing, the safe direction."""
    global _ends
    if not _main_thread():
        return
    _close()
    _ends += 1


def _close():
    """Drop the open fence's memo and release its native callback guard (``end``, or the fence's own exit)."""
    global _current
    if _current is not None and _current.native_scope is not None:
        _current.native_scope(False)
    _current = None


def ends():
    """The count of callback-capable steps begun so far: a proof taken at one count holds only while it is unchanged
    (``program_verification.require_proof_current``, before commit's first live write)."""
    return _ends


def current():
    """The open fence's memo, or None (off the main thread there is never one)."""
    return _current if _current is not None and _main_thread() else None


def table(name, rna, build, *, registered=False):
    """``build(rna)`` once per RNA struct type per fence: the property declarations a walker reads.

    Compiled types have unique names in each native declaration generation.
    Registered groups use their declaration address within that generation.
    Other runtime types can have transient declarations. Values are read fresh.
    """
    memo = current()
    if memo is None or (not registered and getattr(rna, "is_runtime", True) is not False):
        return build(rna)
    identity = rna.as_pointer() if registered else (getattr(rna, "identifier", None) or id(rna))
    key = (name, declaration_generation(), identity)
    found = memo.tables.get(key)
    if found is None:
        found = memo.tables[key] = build(rna)
    return found


def check(name, key, compute, *, replay=None):
    """``compute()`` once per open fence for (name, key); the stored result after that.

    ``replay(result)`` runs on every reuse, for checks that charge a caller's
    budget (the fingerprint): it charges exactly what computing it again
    would, or returns False when that would exhaust the budget, and the check
    is then computed again so that it fails exactly as it always did. Without
    a fence ``compute()`` simply runs. Failures are never stored: a refused
    check raises again when repeated.
    """
    memo = current()
    if memo is None:
        return compute()
    checks = memo.checks
    entry = (name,) + tuple(key)
    if entry in checks:
        result = checks[entry]
        if replay is None or replay(result):
            return result
        return compute()
    result = compute()
    if current() is memo and memo.checks is checks:
        checks[entry] = result
    return result


class HandOff:
    """A fenced step one caller hands to another: ProgramJob.commit's preparation fence, which a fencing
    backend's commit runs in its final checks. It records that it ran, so a skipped one is caught."""

    __slots__ = ("function", "ran")

    def __init__(self, function):
        self.function, self.ran = function, False

    def __call__(self):
        result = self.function()
        self.ran = True
        return result


def require_ran(handed, error):
    """Before a first live write: a received HandOff ran, or ``error`` (INTERNAL_ERROR) is raised."""
    if not getattr(handed, "ran", True):
        raise error("Commit reached its first live write without the controller's preparation fence",
                    code="INTERNAL_ERROR")


def require_declared(cls, method, flag, base):
    """At class creation: the class ``cls.<method>`` resolves to, or one before it in the MRO, declares ``flag``.

    ``base``'s own method needs none. Resolving across the whole MRO also
    catches a mixin listed before ``base`` whose method replaces it.
    """
    mro = cls.__mro__
    owner = next(index for index, klass in enumerate(mro) if method in vars(klass))
    if mro[owner] is not base and not any(flag in vars(klass) for klass in mro[:owner + 1]):
        raise TypeError("%s resolves %s to %s: declare %s there (and run pending_before_apply)"
                        % (cls.__name__, method, mro[owner].__name__, flag))
