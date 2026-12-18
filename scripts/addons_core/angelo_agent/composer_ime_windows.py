# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only TSF composition fallback for the calling Windows GUI thread.

Some IMEs compose outside Blender's IMM event stream. In that case the window
can report is_ime_composing=False while TSF still owns Backspace/Return.
TF_GetThreadMgr obtains the *existing* thread manager: never activate COM/TSF,
change focus, read text, inject keys, or cache apartment-bound COM pointers.
ABI: Windows SDK msctf.h (ITfContextComposition / IEnumITfCompositionView).
"""
import ctypes
import sys
import uuid

_HRESULT = ctypes.c_int32
_ULONG = ctypes.c_uint32
_PTR = ctypes.c_void_p
_PP = ctypes.POINTER(_PTR)
_STDCALL = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
_IID = (ctypes.c_ubyte * 16).from_buffer_copy(
    uuid.UUID("D40C8AAE-AC92-4FC7-9A11-0EE0E23AA39B").bytes_le)
_dll = None


def _call(pointer, slot, result_type, arg_types, *args):
    vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(_PTR))).contents
    method = _STDCALL(result_type, _PTR, *arg_types)(vtable[slot])
    return method(pointer, *args)


def _release(pointer):
    if pointer.value:
        _call(pointer, 2, _ULONG, ())  # IUnknown::Release


def _get_manager(output):
    global _dll
    if _dll is None:
        dll = ctypes.WinDLL("msctf", use_last_error=True)
        dll.TF_GetThreadMgr.argtypes = [_PP]
        dll.TF_GetThreadMgr.restype = _HRESULT
        _dll = dll
    return _dll.TF_GetThreadMgr(ctypes.byref(output))


def _query(get_manager=None):
    """True/False when observable; None on an unavailable manager or failed call.

    Must run on the window's GUI thread. Each acquired interface is released
    in reverse order, including non-null outputs returned alongside failures.
    """
    manager, document, context, composition, enumerator, view = [_PTR() for _ in range(6)]
    owned = (manager, document, context, composition, enumerator, view)
    try:
        hr = (get_manager or _get_manager)(manager)
        if hr < 0 or not manager.value:
            return None
        # ITfThreadMgr::GetFocus, ITfDocumentMgr::GetTop.
        hr = _call(manager, 7, _HRESULT, (_PP,), ctypes.byref(document))
        if hr < 0 or not document.value:
            return None
        hr = _call(document, 6, _HRESULT, (_PP,), ctypes.byref(context))
        if hr < 0 or not context.value:
            return None
        # IUnknown::QueryInterface(IID_ITfContextComposition).
        hr = _call(context, 0, _HRESULT, (_PTR, _PP),
                   ctypes.cast(ctypes.byref(_IID), _PTR), ctypes.byref(composition))
        if hr < 0 or not composition.value:
            return None
        hr = _call(composition, 4, _HRESULT, (_PP,), ctypes.byref(enumerator))
        if hr < 0 or not enumerator.value:
            return None
        # IEnumITfCompositionView::Next: ask only whether a composition exists.
        fetched = _ULONG()
        hr = _call(enumerator, 4, _HRESULT, (_ULONG, _PP, ctypes.POINTER(_ULONG)),
                   1, ctypes.byref(view), ctypes.byref(fetched))
        if hr == 0 and fetched.value == 1 and view.value:
            return True
        if hr == 1 and fetched.value == 0 and not view.value:
            return False
        return None  # Unexpected HRESULT/count/pointer combinations are not a signal.
    finally:
        failed = False
        for pointer in reversed(owned):
            try:
                _release(pointer)
            except Exception:
                failed = True  # Still release every other acquired interface.
        if failed:
            raise RuntimeError("TSF interface cleanup failed")


def composing():
    """Only a confirmed active composition may suppress normal draft editing."""
    if sys.platform != "win32":
        return False
    try:
        return _query() is True
    except Exception:  # A failed OS query must not break the chat's input handler.
        return False
